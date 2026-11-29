"""
The MCP tool catalogue, built from the command registry: one tool per
command whose ToolKind is not NONE -- each noun verb that replaces a
registry command (yd_workrequirement_submit, yd_instance_terminate), and
each registry command no noun replaces (yd_list, yd_show, yd_doctor) -- its
input schema from the command's options less those excluded
(mcp_excluded()), and the mapping from a call's arguments back to the
child's command line. Imports nothing from the 'mcp' package,
so the catalogue is testable without the extra, and nothing from the SDK,
wrapper.py, args.py or printing.py.
"""

from __future__ import annotations

import json
import math
import os
import tempfile
from dataclasses import dataclass, field
from functools import cache
from pathlib import Path
from typing import Any

from yellowdog_cli.utils.command_registry import (
    COMMANDS,
    ENTITY_TYPES,
    NAMESPACE,
    SORT_KEY_TYPES,
    TAG,
    USAGE_GROUP_KEYS,
    Command,
    Exclusive,
    Option,
    ToolKind,
    finite_float,
    mcp_excluded,
    non_negative_float,
    non_negative_int,
    positive_int,
    resolve_cloud_info_type,
    resolve_entity_type,
    resolve_resource_type,
    usage_filter,
)
from yellowdog_cli.utils.entity_names import CLOUD_INFO_TYPES
from yellowdog_cli.utils.limits import (
    MCP_FOLLOW_TIMEOUT_SECONDS,
    MCP_TOOL_TIMEOUT_SECONDS,
)
from yellowdog_cli.utils.noun_registry import (
    GENERIC_COMMANDS,
    NOUN_COMMANDS,
    REPLACED_BY_VERBS,
)
from yellowdog_cli.utils.top_level import yd_form

TIMEOUT_ARGUMENT = "timeout_seconds"

# The action commands whose targets may be left out, and the positional that
# holds them: given none, each acts on everything matching the namespace and
# tag (yd-delete, with --recursive, on the whole default prefix), and the
# server passes --yes, so a tool call leaving them out would do that by
# omission. It must say so with ALL_IN_SCOPE_ARGUMENT instead (_validate()).
SCOPE_TARGETS: dict[str, str] = {
    "yd-abort": "task_id_list",
    "yd-auto-shutdown": "compute_reqs_instances_or_nodes",
    "yd-cancel": "work_requirements",
    "yd-compute-reprovision": "compute_reqs_instances_or_nodes",
    "yd-compute-start": "compute_reqs_instances_or_nodes",
    "yd-compute-stop": "compute_reqs_instances_or_nodes",
    "yd-delete": "remote_paths",
    "yd-finish": "work_requirements",
    "yd-hold": "work_requirements",
    "yd-shutdown": "worker_pool_nodes_list",
    "yd-start": "work_requirements",
    "yd-terminate": "compute_reqs_instances_or_nodes",
}
ALL_IN_SCOPE_ARGUMENT = "all_in_scope"

# Minimums a tool call is held to above the option's own: yd-submit's
# '--pause-between-batches 0' waits for Enter, which no tool call can press
MCP_MINIMUMS: dict[tuple[str, str], int] = {
    ("yd-submit", "--pause-between-batches"): 1,
}

# The specification-taking commands: the argument that replaces their file
# option(s), and whether it takes several
SPECIFICATION_ARGUMENTS: dict[str, tuple[str, bool]] = {
    "yd-submit": ("specification", False),
    "yd-provision": ("specification", False),
    "yd-instantiate": ("specification", False),
    "yd-create": ("specifications", True),
    "yd-remove": ("specifications", True),
}
# The positional each replaces, which is where its value goes on the
# command line
SPECIFICATION_POSITIONALS: dict[str, str] = {
    "yd-submit": "work_requirement_file_positional",
    "yd-provision": "worker_pool_file_positional",
    "yd-instantiate": "compute_requirement_file_positional",
    "yd-create": "resource_specifications",
    "yd-remove": "resource_specifications",
}
SPECIFICATION_ITEM_SCHEMA: dict[str, Any] = {
    "oneOf": [{"type": "string"}, {"type": "object"}]
}
INLINE_SPECIFICATION_PREFIX = ".yd-mcp-"
# The entity_type description, in place of the argparse help, which offers
# prefixes and single-letter synonyms the schema's enum refuses
ENTITY_TYPE_DESCRIPTION = "the type of entity: one of the full names in the enum"

OUTPUT_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "result": {
            "description": "the command's --json document (see the CLI's docs/json-output.md)"
        },
        "exitCode": {"type": "integer"},
        "stopped": {
            "type": "boolean",
            "description": "true when the command was stopped at timeout_seconds",
        },
        "stderr": {
            "type": "string",
            "description": "the command's error output, on a failure",
        },
    },
    "required": ["exitCode"],
}


class ToolArgumentError(Exception):
    """
    A tool call's arguments cannot be turned into a command line.
    """


@dataclass(frozen=True)
class ServerSettings:
    """
    The server's launch options (launcher.py), read by every tool call.
    """

    config_file: str | None  # absolute, or None for '--nc'
    namespace: str | None
    tag: str | None
    variables: tuple[str, ...]
    transport: str = "stdio"

    @property
    def working_dir(self) -> str:
        # The config file's directory, as Commander runs its children, so
        # that the file's relative paths resolve as the CLI resolves them
        if self.config_file is not None:
            return os.path.dirname(self.config_file)
        return os.getcwd()


@dataclass(frozen=True)
class ToolSpec:
    name: str
    command: Command
    title: str
    description: str
    input_schema: dict[str, Any]
    annotations: dict[str, bool]
    specification_argument: str | None
    timeout_default: int
    # property name -> (option, item schema), for to_argv()
    properties: dict[str, tuple[Option | None, dict[str, Any]]] = field(
        default_factory=dict, repr=False
    )
    exclusive_pairs: tuple[tuple[str, ...], ...] = ()
    # The targets argument a call must give, or set ALL_IN_SCOPE_ARGUMENT
    # instead (SCOPE_TARGETS)
    scope_target: str | None = None

    @property
    def program(self) -> str:
        """
        The command run, as typed under 'yd' ('yd instance terminate', 'yd
        list'), so that its usage and errors name what the CLI is now.
        """
        name = self.command.name
        return name if name.startswith("yd ") else yd_form(name)


def tool_name(command: Command) -> str:
    return command.name.replace(" ", "_").replace("-", "_")


def property_name(option: Option) -> str:
    kwargs = option.kwargs
    if "dest" in kwargs:
        return kwargs["dest"]
    if option.positional:
        return option.flags[0]
    return option.name[2:].replace("-", "_")


def _item_schema(option: Option) -> dict[str, Any]:
    kwargs = option.kwargs
    schema: dict[str, Any] = {}
    kind = kwargs.get("type")
    if kind is int:
        schema["type"] = "integer"
    elif kind is positive_int:
        schema["type"] = "integer"
        schema["minimum"] = 1
    elif kind is non_negative_int:
        schema["type"] = "integer"
        schema["minimum"] = 0
    elif kind is finite_float:
        schema["type"] = "number"
    elif kind is non_negative_float:
        schema["type"] = "number"
        schema["minimum"] = 0
    elif kind is resolve_entity_type:
        schema["type"] = "string"
        schema["enum"] = list(ENTITY_TYPES)
    elif kind is resolve_cloud_info_type:
        schema["type"] = "string"
        schema["enum"] = list(CLOUD_INFO_TYPES)
    elif kind is resolve_resource_type:
        # A resource type in any case, offered as the option's choices
        schema["type"] = "string"
    elif kind is usage_filter:
        # 'key=pattern', the key one of yd-usage's grouping keys
        schema["type"] = "string"
        schema["pattern"] = f"^({'|'.join(USAGE_GROUP_KEYS)})=.+$"
    elif kind in (None, str):
        schema["type"] = "string"
    else:
        # A new type has to be mapped on purpose, not passed off as a string
        raise ValueError(
            f"option '{option.name}' has type {getattr(kind, '__name__', kind)!r},"
            " which the MCP tool catalogue does not map"
        )
    if "choices" in kwargs:
        schema["enum"] = list(kwargs["choices"])
    return schema


def _property_schema(option: Option) -> tuple[dict[str, Any], bool]:
    """
    The JSON Schema of one option, and whether it is required.
    """
    kwargs = option.kwargs
    schema: dict[str, Any] = {}
    action = kwargs.get("action")
    if action not in (None, "store_true", "append"):
        # 'store_false', 'store_const', 'count' and the rest would otherwise
        # be emitted as 'flag value'; a new kind has to be handled on purpose
        raise ValueError(
            f"option '{option.name}' has action {action!r},"
            " which the MCP tool catalogue does not map"
        )
    if not option.positional and kwargs.get("nargs") in ("*", "+"):
        # to_argv() gives a value as one '--long-flag=value' entry, which
        # could carry only one of such an option's values
        raise ValueError(
            f"option '{option.name}' has nargs {kwargs['nargs']!r},"
            " which the MCP tool catalogue does not map"
        )
    if action == "store_true":
        schema["type"] = "boolean"
    elif kwargs.get("type") in SORT_KEY_TYPES:
        # A '--sort' value is keys separated by commas: a list of them here,
        # which _to_argv() joins
        schema["type"] = "array"
        schema["items"] = {
            "type": "string",
            "enum": list(SORT_KEY_TYPES[kwargs["type"]]),
        }
        schema["minItems"] = 1
        schema["uniqueItems"] = True
        if "default" in kwargs:
            # None for '--status', every status counted without it
            schema["default"] = [kwargs["default"]]
    else:
        nargs = kwargs.get("nargs")
        item = _item_schema(option)
        if action == "append" or nargs in ("*", "+"):
            schema["type"] = "array"
            schema["items"] = item
        else:
            schema.update(item)
        default = kwargs.get("default")
        if default not in (None, "", []):
            schema["default"] = default
    if kwargs.get("type") is resolve_entity_type:
        schema["description"] = ENTITY_TYPE_DESCRIPTION
    elif kwargs.get("help"):
        schema["description"] = kwargs["help"]
    required = (
        bool(kwargs.get("required"))
        or option.tool_required
        or (option.positional and kwargs.get("nargs") in (None, "+"))
    )
    return schema, required


def _description(command: Command) -> str:
    if command.tool_description:
        return command.tool_description
    # A noun verb is named 'yd <noun> <verb>' already; a registry command
    # by its 'yd-*' name
    shown = command.name if command.name.startswith("yd ") else yd_form(command.name)
    return (
        f"{command.summary}. Runs `{shown}`; see the {shown} section"
        " of the CLI's Command List (docs/commands.md) for its options and its"
        " --json result."
    )


def _annotations(kind: ToolKind) -> dict[str, bool]:
    annotations: dict[str, bool] = {}
    if kind is ToolKind.READ_ONLY:
        annotations["readOnlyHint"] = True
    else:
        # The protocol's default is destructive, so an acting tool says no
        annotations["destructiveHint"] = kind is ToolKind.DESTRUCTIVE
    annotations["openWorldHint"] = True
    return annotations


def _build_tool(command: Command) -> ToolSpec:
    properties: dict[str, tuple[Option | None, dict[str, Any]]] = {}
    schema_properties: dict[str, Any] = {}
    required: list[str] = []
    exclusive_pairs: list[tuple[str, ...]] = []
    internal = command.internal_name
    spec_argument, spec_plural = SPECIFICATION_ARGUMENTS.get(internal, (None, False))

    for item in command.all_options():
        options = item.options if isinstance(item, Exclusive) else (item,)
        names: list[str] = []
        for option in options:
            if mcp_excluded(command, option):
                continue
            name = property_name(option)
            schema, is_required = _property_schema(option)
            if (internal, option.name) in MCP_MINIMUMS:
                schema = {
                    **schema,
                    "minimum": MCP_MINIMUMS[(internal, option.name)],
                }
            properties[name] = (option, schema)
            schema_properties[name] = schema
            if is_required:
                required.append(name)
            names.append(name)
        if isinstance(item, Exclusive) and len(names) > 1:
            exclusive_pairs.append(tuple(names))

    if spec_argument is not None:
        if spec_plural:
            schema = {
                "type": "array",
                "items": SPECIFICATION_ITEM_SCHEMA,
                "description": "resource specifications: each a file path, or the specification itself",
            }
            required.append(spec_argument)
        else:
            schema = {
                **SPECIFICATION_ITEM_SCHEMA,
                "description": "the specification: a file path (JSON, TOML or Jsonnet), or the specification itself",
            }
        properties[spec_argument] = (None, schema)
        schema_properties[spec_argument] = schema

    timeout_default = (
        MCP_FOLLOW_TIMEOUT_SECONDS
        if internal == "yd-follow"
        else MCP_TOOL_TIMEOUT_SECONDS
    )
    timeout_schema = {
        "type": "integer",
        "minimum": 1,
        "default": timeout_default,
        "description": "stop the command after this many seconds and return what it produced",
    }
    properties[TIMEOUT_ARGUMENT] = (None, timeout_schema)
    schema_properties[TIMEOUT_ARGUMENT] = timeout_schema

    description = _description(command)
    scope_target = None
    target_option = (
        command.option_named(SCOPE_TARGETS[internal])
        if internal in SCOPE_TARGETS
        else None
    )
    # A noun verb taking IDs alone needs one (nargs '+'), so it has no scope
    if target_option is not None and target_option.kwargs.get("nargs") == "*":
        scope_target = property_name(target_option)
        whole = (
            "the whole default prefix (with recursive)"
            if internal == "yd-delete"
            else "everything matching the namespace and tag"
        )
        scope_schema = {
            "type": "boolean",
            "description": (
                f"act on {whole}, as the command does when given no"
                f" {scope_target}; a call giving neither is refused"
            ),
        }
        properties[ALL_IN_SCOPE_ARGUMENT] = (None, scope_schema)
        schema_properties[ALL_IN_SCOPE_ARGUMENT] = scope_schema
        description += (
            f" Name its targets in '{scope_target}'; to act on {whole} instead,"
            f" set '{ALL_IN_SCOPE_ARGUMENT}' to true. A call doing neither is"
            " refused, so that leaving the targets out never acts on"
            " everything."
        )

    input_schema: dict[str, Any] = {
        "type": "object",
        "properties": schema_properties,
        "additionalProperties": False,
    }
    if required:
        input_schema["required"] = required
    if exclusive_pairs:
        input_schema["allOf"] = [
            {"not": {"required": list(pair)}} for pair in exclusive_pairs
        ]

    return ToolSpec(
        name=tool_name(command),
        command=command,
        title=command.summary,
        description=description,
        input_schema=input_schema,
        annotations=_annotations(command.tool),
        specification_argument=spec_argument,
        timeout_default=timeout_default,
        properties=properties,
        exclusive_pairs=tuple(exclusive_pairs),
        scope_target=scope_target,
    )


def tool_commands() -> list[Command]:
    """
    The commands offered as tools: each noun verb that replaces a registry
    command, and each registry command no noun replaces, bar those whose
    ToolKind is NONE. The noun verbs offering a generic command (yd-list,
    yd-show, yd-follow, yd-wait) restricted to their object are left to that
    command's own tool.
    """
    commands = [
        command for name, command in COMMANDS.items() if name not in REPLACED_BY_VERBS
    ] + [
        command
        for command in NOUN_COMMANDS.values()
        if command.internal_name not in GENERIC_COMMANDS
    ]
    return [command for command in commands if command.tool is not ToolKind.NONE]


@cache
def build_tools() -> tuple[ToolSpec, ...]:
    # Built once: the registry is fixed at import, and tool_named() hands out
    # the same ToolSpec objects every caller of build_tools() sees
    tools = [_build_tool(command) for command in tool_commands()]
    return tuple(sorted(tools, key=lambda t: t.name))


@cache
def _tools_by_name() -> dict[str, ToolSpec]:
    return {t.name: t for t in build_tools()}


def tool_named(name: str) -> ToolSpec | None:
    return _tools_by_name().get(name)


def fixed_args(command: Command, settings: ServerSettings) -> list[str]:
    """
    The arguments the server adds ahead of a tool's own, each only where
    the command has the option: the config source, no formatting, the JSON
    result, no prompts, a fresh usage report, and the
    launch-time namespace, tag and variables (first, so a tool's own come
    later and win).
    """

    args: list[str] = []
    if command.option_named("--config") is not None:
        args += (
            ["-c", os.path.basename(settings.config_file)]
            if settings.config_file is not None
            else ["--nc"]
        )
    if command.option_named("--no-format") is not None:
        args.append("--nf")
    if command.option_named("--json") is not None:
        args.append("--json")
    if command.option_named("--yes") is not None:
        args.append("--yes")
    # yd-usage's kept report suits a person, who is told its age, not an
    # agent asking for the last seven days, who would get yesterday's
    if command.option_named("--refresh") is not None:
        args.append("--refresh")
    # Joined, as a tool's own values are (see _joined()): a launch-time value
    # beginning with '-' is a value, never a flag. An option a noun verb hides
    # is refused if given
    if settings.namespace and command.offers(NAMESPACE):
        args.append(f"--namespace={settings.namespace}")
    if settings.tag and command.offers(TAG):
        args.append(f"--tag={settings.tag}")
    if command.option_named("--variable") is not None:
        args += [f"--variable={variable}" for variable in settings.variables]
    return args


def timeout_of(tool: ToolSpec, arguments: dict[str, Any]) -> int:
    value = arguments.get(TIMEOUT_ARGUMENT, tool.timeout_default)
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        raise ToolArgumentError(
            f"{TIMEOUT_ARGUMENT} must be a whole number of seconds, at least 1"
        )
    return value


def _check(name: str, value: Any, schema: dict[str, Any]) -> None:
    kind = schema.get("type")
    if "oneOf" in schema:
        if not isinstance(value, (str, dict)):
            raise ToolArgumentError(
                f"{name} must be a file path or a specification object"
            )
        return
    if kind == "boolean":
        if not isinstance(value, bool):
            raise ToolArgumentError(f"{name} must be true or false")
    elif kind in ("integer", "number"):
        # Unchecked, a list would become one '--flag=value' per item, and
        # a positional's items extra positionals: more targets, or the last
        # of several values winning
        whole = kind == "integer"
        if (
            isinstance(value, bool)
            or not isinstance(value, int if whole else (int, float))
            or not math.isfinite(value)
        ):
            raise ToolArgumentError(
                f"{name} must be {'an integer' if whole else 'a number'}"
            )
        if "minimum" in schema and value < schema["minimum"]:
            raise ToolArgumentError(f"{name} must be at least {schema['minimum']}")
    elif kind == "array":
        if not isinstance(value, list):
            raise ToolArgumentError(f"{name} must be a list")
        if len(value) < schema.get("minItems", 0):
            raise ToolArgumentError(
                f"{name} must have at least {schema['minItems']} item(s)"
            )
        if schema.get("uniqueItems") and len(set(map(repr, value))) < len(value):
            raise ToolArgumentError(f"{name} must not repeat an item")
        for item in value:
            _check(name, item, schema["items"])
    elif kind == "string":
        if not isinstance(value, str):
            raise ToolArgumentError(f"{name} must be a string")
    else:
        # A kind added to _property_schema() is checked here, or refused
        raise ToolArgumentError(f"{name} has a type this server cannot check")
    if "enum" in schema and value not in schema["enum"]:
        raise ToolArgumentError(f"{name} must be one of {', '.join(schema['enum'])}")


def _validate(tool: ToolSpec, arguments: dict[str, Any]) -> None:
    for name in arguments:
        if name not in tool.properties:
            raise ToolArgumentError(f"{tool.name} has no argument '{name}'")
    for name in tool.input_schema.get("required", ()):
        if name not in arguments:
            raise ToolArgumentError(f"{tool.name} needs '{name}'")
    for name, value in arguments.items():
        _check(name, value, tool.properties[name][1])
    for pair in tool.exclusive_pairs:
        given = [name for name in pair if name in arguments]
        if len(given) > 1:
            raise ToolArgumentError(f"give one of {' and '.join(pair)}, not both")
    if tool.scope_target is not None:
        targets = arguments.get(tool.scope_target)
        all_in_scope = arguments.get(ALL_IN_SCOPE_ARGUMENT, False)
        if targets and all_in_scope:
            raise ToolArgumentError(
                f"give {tool.scope_target} or {ALL_IN_SCOPE_ARGUMENT}, not both"
            )
        if not targets and not all_in_scope:
            raise ToolArgumentError(
                f"{tool.name} was given no {tool.scope_target}: name them, or set"
                f" {ALL_IN_SCOPE_ARGUMENT} to true to act on everything in scope"
            )


def _write_specification(specification: dict[str, Any], working_dir: str) -> Path:
    # A random name created exclusively (O_EXCL, so a symlink pre-placed at
    # the name is never followed) and readable by the owner only (0600):
    # concurrent calls never share a file, and nobody else reads it
    with tempfile.NamedTemporaryFile(
        mode="w",
        encoding="utf-8",
        dir=working_dir,
        prefix=INLINE_SPECIFICATION_PREFIX,
        suffix=".json",
        delete=False,
    ) as file:
        path = Path(file.name)
        try:
            file.write(json.dumps(specification, indent=2))
        except BaseException:
            file.close()
            path.unlink(missing_ok=True)
            raise
    return path


def _joined(option: Option, value: Any) -> str:
    """
    A value-taking option and its value as ONE argv entry, '--long-flag=value'.
    Load-bearing for security, not style: given as two entries, a value that
    looks like a flag ('--show-secrets', '--debug', '--yes') is taken by
    argparse as that flag wherever the option has nargs='?' ('--namespace',
    '--tag'), which would switch on exactly the options mcp_excluded()
    withholds. Joined, argparse can only read it as the value.
    """
    return f"{option.name}={value}"


def to_argv(
    tool: ToolSpec, arguments: dict[str, Any], working_dir: str
) -> tuple[list[str], list[Path]]:
    """
    A tool call's arguments as the child's own arguments: options in
    registry order (a true boolean as its flag, a value as one
    '--long-flag=value' entry (_joined(), which says why), a list as that
    entry repeated for 'append', or '--sort''s keys joined by commas), then
    '--' and the positionals in registry order, so that a positional
    starting with '-' (a glob, a remote path) is not read as an option. An
    inline specification is written to a uniquely named JSON file in the
    working directory, so that relative file references inside it resolve
    as from a file the user wrote there; the files written are returned for
    the caller to remove. Nothing is written unless every argument is
    acceptable, and if a write fails the files already written are removed
    before the error is raised.
    """
    _validate(tool, arguments)
    written: list[Path] = []
    try:
        return _to_argv(tool, arguments, working_dir, written), written
    except BaseException:
        for path in written:
            path.unlink(missing_ok=True)
        raise


def _to_argv(
    tool: ToolSpec, arguments: dict[str, Any], working_dir: str, written: list[Path]
) -> list[str]:
    options: list[str] = []
    positionals: list[str] = []
    spec_positional = SPECIFICATION_POSITIONALS.get(tool.command.internal_name)

    for option in tool.command.flat_options():
        if (
            option.positional
            and option.flags[0] == spec_positional
            and tool.specification_argument
        ):
            values = arguments.get(tool.specification_argument)
            if values is None:
                continue
            for item in values if isinstance(values, list) else [values]:
                if isinstance(item, dict):
                    written.append(_write_specification(item, working_dir))
                    positionals.append(written[-1].name)
                else:
                    positionals.append(item)
            continue
        if mcp_excluded(tool.command, option):
            continue
        name = property_name(option)
        if name not in arguments:
            continue
        value = arguments[name]
        if option.positional:
            positionals += (
                [str(v) for v in value] if isinstance(value, list) else [str(value)]
            )
            continue
        if option.kwargs.get("type") in SORT_KEY_TYPES:
            options.append(_joined(option, ",".join(value)))
        elif isinstance(value, bool):
            # The option's last flag: its short form, or its alias
            # (Option.flags lists the long flag first), or the long flag
            if value:
                options.append(option.flags[-1])
        elif isinstance(value, list):
            # An array is an 'append' option: the flag repeated, one entry per
            # item
            options += [_joined(option, item) for item in value]
        else:
            options.append(_joined(option, value))
    return [*options, "--", *positionals] if positionals else options
