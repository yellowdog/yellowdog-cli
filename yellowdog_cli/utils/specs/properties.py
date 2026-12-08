"""
The typed registry of the CLI's own specification properties -- the ones no
SDK dataclass describes: the Work Requirement dictionary, and the shells the
Worker Pool, Compute Requirement, resource and Node Action files put around
their SDK models. utils/specs/schema.py builds the schemas from it;
tests/test_spec_properties.py holds it to the table in
docs/work-requirement-property-dictionary.md. A new Work Requirement
property is added here and given a dictionary row, or the tests fail; its
description is the row's, extracted by `make schema_descriptions` into
spec_data/descriptions.json.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from enum import Enum
from importlib.resources import files
from typing import Any


class Level(Enum):
    """
    Where a Work Requirement property may be set: the dictionary's columns.
    """

    TOML = "TOML"
    WORK_REQUIREMENT = "WR"
    TASK_GROUP = "TGrp"
    TASK = "Task"


@dataclass(frozen=True)
class SdkRef:
    """
    A fragment the generator resolves against the installed SDK.
    """

    model: str  # a dataclass name ("RetryPolicy") or an Enum name


@dataclass(frozen=True)
class Property:
    """
    One specification property. 'schema' is a JSON Schema fragment, or an
    SdkRef; nested fragments may contain SdkRef values and the marker
    {"$ref": "#/$defs/task"}. 'description' is None for a dictionary
    property, whose description comes from descriptions.json.
    """

    name: str
    schema: dict[str, Any] | SdkRef
    levels: frozenset[Level] = frozenset()
    description: str | None = None
    deprecated: bool = False
    required: bool = False
    # Whether a level without the property takes it from the level above
    # (Task from Task Group, from Work Requirement, from the configuration);
    # a 'name' or 'tag' is each level's own (utils/property_cascade.py)
    inherited: bool = True


T, W, G, K = Level.TOML, Level.WORK_REQUIREMENT, Level.TASK_GROUP, Level.TASK


def _levels(*levels: Level) -> frozenset[Level]:
    return frozenset(levels)


STR: dict[str, Any] = {"type": "string"}
BOOL: dict[str, Any] = {"type": "boolean"}
INT: dict[str, Any] = {"type": "integer"}
NUM: dict[str, Any] = {"type": "number"}
STRS: dict[str, Any] = {"type": "array", "items": STR}
# Arguments may be numbers or booleans as well as strings
SCALARS: dict[str, Any] = {
    "type": "array",
    "items": {"type": ["string", "number", "boolean"]},
}
STR_MAP: dict[str, Any] = {"type": "object", "additionalProperties": STR}
# A [minimum, maximum] range; either bound may be unset, as null or (which
# TOML needs, having no null) the string "none" or "null"
RANGE: dict[str, Any] = {
    "type": "array",
    "items": {
        "description": 'a number, or null or "none" for no limit',
        "anyOf": [
            {"type": ["number", "null"]},
            {
                "type": "string",
                "pattern": "^\\s*([Nn][Oo][Nn][Ee]|[Nn][Uu][Ll][Ll])\\s*$",
            },
        ],
    },
    "minItems": 2,
    "maxItems": 2,
}
TASK: dict[str, Any] = {"$ref": "#/$defs/task"}

TASK_DATA_INPUT: dict[str, Any] = {
    "type": "object",
    "additionalProperties": False,
    "required": ["source", "destination"],
    "properties": {
        "source": {
            **STR,
            "description": (
                "the object to download, as an rclone path: 'rclone:<remote>:<path>'"
            ),
        },
        "destination": {
            **STR,
            "description": (
                "where the object is placed on the Node, as 'local:<path>',"
                " relative to the Task's working directory"
            ),
        },
        "localPath": {
            **STR,
            "description": (
                "a local file yd workrequirement submit uploads to 'uploadPath' (or 'source')"
                " before the Work Requirement is submitted"
            ),
        },
        "uploadPath": {
            **STR,
            "description": (
                "the object path 'localPath' is uploaded to; defaults to 'source'"
            ),
        },
    },
}
TASK_DATA_OUTPUT: dict[str, Any] = {
    "type": "object",
    "additionalProperties": False,
    "required": ["source", "destination"],
    "properties": {
        "source": {
            **STR,
            "description": (
                "the file on the Node to upload, as 'local:<path>', relative to"
                " the Task's working directory"
            ),
        },
        "destination": {
            **STR,
            "description": (
                "where the file is uploaded to, as an rclone path:"
                " 'rclone:<remote>:<path>'"
            ),
        },
        "alwaysUpload": {
            **BOOL,
            "description": "upload the output even when the Task fails",
        },
    },
}

# What submit.py builds the SDK's TaskTemplate from, having read
# 'taskDataFile' or 'taskDataFiles' into 'taskData'; anything else raises
TASK_TEMPLATE: dict[str, Any] = {
    "type": "object",
    "additionalProperties": False,
    "properties": {
        "taskType": {**STR, "description": "the default Task Type of the Tasks"},
        "taskData": {**STR, "description": "the default Task data of the Tasks"},
        "taskDataFile": {
            **STR,
            "description": (
                "a file whose contents become the default Task data; one of"
                " taskData, taskDataFile, taskDataFiles"
            ),
        },
        "taskDataFiles": {
            **STRS,
            "description": (
                "files concatenated into the default Task data; one of taskData,"
                " taskDataFile, taskDataFiles"
            ),
        },
        "environment": {
            **STR_MAP,
            "description": "the default environment variables of the Tasks",
        },
    },
}

WORK_REQUIREMENT_PROPERTIES: tuple[Property, ...] = (
    Property("addEnvironment", STR_MAP, _levels(T, W, G)),
    Property("addYDEnvironment", BOOL, _levels(T, W, G, K)),
    Property("argumentsPostfix", SCALARS, _levels(T, W, G)),
    Property("argumentsPrefix", SCALARS, _levels(T, W, G)),
    Property("arguments", SCALARS, _levels(T, W, G, K)),
    Property("completedTaskTtl", NUM, _levels(T, W, G)),
    Property("csvFile", STR, _levels(T)),
    Property("csvFiles", STRS, _levels(T)),
    Property("dependencies", STRS, _levels(G)),
    Property("dependentOn", STR, _levels(G), deprecated=True),
    Property("disablePreallocation", BOOL, _levels(T, W, G)),
    Property("environment", STR_MAP, _levels(T, W, G, K)),
    Property("failurePolicy", SdkRef("FailurePolicy"), _levels(T, W, G)),
    Property("finishIfAllTasksFinished", BOOL, _levels(T, W, G)),
    Property("finishIfAnyTaskFailed", BOOL, _levels(T, W, G)),
    Property(
        "instancePricingPreference",
        SdkRef("InstancePricingPreference"),
        _levels(T, W, G),
    ),
    Property("instanceTypes", STRS, _levels(T, W, G)),
    Property("maxWorkers", INT, _levels(T, W, G)),
    Property("maximumTaskRetries", INT, _levels(T, W, G), deprecated=True),
    Property("minWorkers", INT, _levels(T, W, G)),
    Property("name", STR, _levels(T, W, G, K), inherited=False),
    Property("namespaces", STRS, _levels(T, W, G)),
    Property("parallelBatches", INT, _levels(T)),
    Property("priority", NUM, _levels(T, W, G)),
    Property(
        "providers",
        {"type": "array", "items": SdkRef("CloudProvider")},
        _levels(T, W, G),
    ),
    Property("ram", RANGE, _levels(T, W, G)),
    Property("regions", STRS, _levels(T, W, G)),
    Property("retryPolicy", SdkRef("RetryPolicy"), _levels(T, W, G)),
    Property(
        "retryableErrors",
        {"type": "array", "items": SdkRef("TaskErrorMatcher")},
        _levels(T, W, G),
        deprecated=True,
    ),
    Property("setTaskNames", BOOL, _levels(T, W, G, K)),
    Property("tag", STR, _levels(T, W, G, K), inherited=False),
    Property("taskBatchSize", INT, _levels(T)),
    Property("taskCount", INT, _levels(T, W, G)),
    Property("taskDataFile", STR, _levels(T, W, G, K)),
    Property("taskDataFiles", STRS, _levels(T, W, G, K)),
    Property(
        "taskDataInputs",
        {"type": "array", "items": TASK_DATA_INPUT},
        _levels(T, W, G, K),
    ),
    Property(
        "taskDataOutputs",
        {"type": "array", "items": TASK_DATA_OUTPUT},
        _levels(T, W, G, K),
    ),
    Property("taskData", STR, _levels(T, W, G, K)),
    Property("taskGroupCount", INT, _levels(T, W)),
    Property("taskGroupName", STR, _levels(T)),
    Property(
        "taskGroups",
        {"type": "array", "items": {"$ref": "#/$defs/taskGroup"}},
        _levels(W),
        required=True,
    ),
    Property("taskName", STR, _levels(T)),
    Property("taskTemplate", TASK_TEMPLATE, _levels(T, W, G)),
    Property("taskTimeout", NUM, _levels(T, W, G)),
    Property("taskType", STR, _levels(T, W, G, K)),
    Property("taskTypes", STRS, _levels(W, G)),
    Property("tasks", {"type": "array", "items": TASK}, _levels(G), required=True),
    Property("tasksPerWorker", INT, _levels(T, W, G)),
    Property("timeout", NUM, _levels(T, K)),
    Property("vcpus", RANGE, _levels(T, W, G)),
    Property("workRequirementData", STR, _levels(T)),
    Property("workerTag", STR, _levels(T)),
    Property("workerTags", STRS, _levels(T, W, G)),
)

# 'userDataFile' and 'userDataFiles' are not in the two shells below: in a
# Worker Pool or Compute Requirement specification only 'userData' is read,
# the file forms being inherited from the TOML file's [workerPool] section
WORKER_POOL_SHELL: tuple[Property, ...] = (
    Property(
        "requirementTemplateUsage",
        SdkRef("ComputeRequirementTemplateUsage"),
        description=(
            "the Compute Requirement the pool is provisioned on; 'templateId' may"
            " be a Compute Requirement Template name, and 'imagesId' an Image"
            " Family name"
        ),
        required=True,
    ),
    Property(
        "provisionedProperties",
        SdkRef("ProvisionedWorkerPoolProperties"),
        description="how the pool is sized, shut down and configured",
        required=True,
    ),
)
COMPUTE_REQUIREMENT_SHELL: tuple[Property, ...] = (
    Property(
        "requirementTemplateUsage",
        SdkRef("ComputeRequirementTemplateUsage"),
        description=(
            "the Compute Requirement to instantiate; 'templateId' may be a"
            " template name, 'imagesId' an Image Family name. The same properties"
            " may instead be given at the top level"
        ),
    ),
)

_USER_DATA_FILE = Property(
    "userDataFile",
    STR,
    description=(
        "a file whose contents become the instances' user data, after variable"
        " substitution; one of userData, userDataFile, userDataFiles"
    ),
)
_USER_DATA_FILES = Property(
    "userDataFiles",
    STRS,
    description=(
        "files concatenated into the instances' user data, after variable"
        " substitution; one of userData, userDataFile, userDataFiles"
    ),
)

# A scope is global, or names at least one namespace, as create.py demands;
# 'if'/'else' rather than an 'anyOf', so a violation keeps its path. A
# 'global' still a {{variable}} counts as global: it is not known yet
_ROLE_SCOPE: dict[str, Any] = {
    "type": "object",
    "additionalProperties": False,
    "if": {
        "properties": {
            "global": {"anyOf": [{"const": True}, {"$ref": "#/$defs/variable"}]}
        },
        "required": ["global"],
    },
    "else": {
        "required": ["namespaces"],
        "properties": {"namespaces": {"minItems": 1}},
    },
    "properties": {
        "global": {**BOOL, "description": "grant the Role in every namespace"},
        "namespaces": {
            "type": "array",
            "items": {
                "type": "object",
                "additionalProperties": False,
                "required": ["namespace"],
                "properties": {
                    "namespace": {**STR, "description": "the namespace's name"},
                },
            },
            "description": "the namespaces the Role is granted in, unless global",
        },
    },
}
_GROUP_ROLE: dict[str, Any] = {
    "type": "object",
    "additionalProperties": False,
    "required": ["role", "scope"],
    "properties": {
        "role": {
            "type": "object",
            "additionalProperties": False,
            "properties": {
                "id": {**STR, "description": "the Role's YDID"},
                "name": {**STR, "description": "the Role's name"},
            },
            "anyOf": [{"required": ["id"]}, {"required": ["name"]}],
            "description": "a Role, by id or by name",
        },
        "scope": {**_ROLE_SCOPE, "description": "where the Role is granted"},
    },
}

_IMAGE_NAMESPACE = Property(
    "namespace", STR, description="the namespace of the Image Family", required=True
)
_IMAGE_FAMILY_NAME = Property(
    "imageFamilyName",
    STR,
    description="the Image Family the Image Group belongs to, by name",
    required=True,
)

# The CLI-only keys each resource type takes beside its SDK model's
RESOURCE_SHELL: dict[str, tuple[Property, ...]] = {
    "Credential": (
        Property(
            "keyringName",
            STR,
            description="the Keyring to add the credential to",
            required=True,
        ),
        Property(
            "credential",
            {"type": "object", "required": ["type", "name"]},
            description=(
                "the Credential itself; 'type' names its kind, e.g."
                " 'co.yellowdog.platform.account.credentials.AwsCredential'"
            ),
            required=True,
        ),
    ),
    "Application": (
        Property(
            "groups", STRS, description="the Groups the Application belongs to, by name"
        ),
        Property(
            "keyrings",
            STRS,
            description="the Keyrings the Application may access, by name",
        ),
        Property(
            "apiKey",
            {
                "type": "object",
                "properties": {
                    "id": {**STR, "description": "the key's ID"},
                    "secret": {**STR, "description": "the key's secret"},
                },
                "required": ["id", "secret"],
                "additionalProperties": False,
            },
            description=(
                "the existing Application's current key, with which it is"
                " granted Keyrings in place of '--regenerate-app-keys'"
            ),
        ),
    ),
    "Group": (
        Property(
            "roles",
            {"type": "array", "items": _GROUP_ROLE},
            description="the Roles granted to the Group",
        ),
    ),
    "Keyring": (
        Property("name", STR, description="the Keyring's name", required=True),
        Property(
            "description", STR, description="the Keyring's description", required=True
        ),
    ),
    "Namespace": (
        Property("name", STR, description="the namespace to create", required=True),
    ),
    "InternalUser": (
        Property(
            "name", STR, description="the user's name (one of name, username, id)"
        ),
        Property(
            "username",
            STR,
            description="the user's username (one of name, username, id)",
        ),
        Property("id", STR, description="the user's YDID (one of name, username, id)"),
        Property("groups", STRS, description="the Groups to add the user to, by name"),
    ),
    "ExternalUser": (
        Property("name", STR, description="the user's name (one of name, id)"),
        Property("id", STR, description="the user's YDID (one of name, id)"),
        Property("groups", STRS, description="the Groups to add the user to, by name"),
    ),
    "ComputeRequirementTemplate": (_USER_DATA_FILE, _USER_DATA_FILES),
    # An Image Group or Image on its own names its parents, which its SDK
    # model does not carry; the namespace is its family's
    "MachineImageGroup": (_IMAGE_NAMESPACE, _IMAGE_FAMILY_NAME),
    "MachineImage": (
        _IMAGE_NAMESPACE,
        _IMAGE_FAMILY_NAME,
        Property(
            "imageGroupName",
            STR,
            description="the Image Group the Image belongs to, by name",
            required=True,
        ),
    ),
    # Not the new Allowance's ID, which the Platform assigns: the YDID of the
    # one it replaces (yd-create), or the one to remove (yd-remove)
    "Allowance": (
        Property(
            "id",
            STR,
            description="the YDID of an existing Allowance this one replaces",
        ),
    ),
}

# A Compute Source Template takes the same two inside its 'source', beside
# the compute source class's own properties (create.py resolves them there)
COMPUTE_SOURCE_SHELL: tuple[Property, ...] = (_USER_DATA_FILE, _USER_DATA_FILES)

# Resource types whose shell must carry at least one of these keys: the
# identity a user is found by. The schema generator expresses each as an
# 'anyOf' of single 'required' lists on the resource's object
ONE_OF_REQUIRED: dict[str, tuple[str, ...]] = {
    "InternalUser": ("name", "username", "id"),
    "ExternalUser": ("name", "id"),
}

NODE_ACTION_SHELL: tuple[Property, ...] = (
    Property(
        "type",
        {"enum": ["runCommand", "writeFile", "createWorkers"]},
        description="the kind of action",
        required=True,
    ),
    Property(
        "contentFile",
        STR,
        description=(
            "a file whose contents are written (writeFile), after variable"
            " substitution; one of content, contentFile, contentFiles"
        ),
    ),
    Property(
        "contentFiles",
        STRS,
        description=(
            "files concatenated into the content written (writeFile); one of"
            " content, contentFile, contentFiles"
        ),
    ),
)


def properties_at(level: Level) -> tuple[Property, ...]:
    """
    The Work Requirement properties that may be set at 'level'.
    """
    return tuple(p for p in WORK_REQUIREMENT_PROPERTIES if level in p.levels)


# The levels from the top: a property is inherited down this order
_INHERITANCE_ORDER = (T, W, G, K)

# Inherited properties that take no null: a Task must have a type, so a null
# 'taskType' is taken as no setting at all, and at the Work Requirement or
# Task Group level the property is a shorthand for 'taskTypes'
NULL_NOT_ACCEPTED = frozenset({"taskType"})


def null_stops_inheritance(prop: Property, level: Level) -> bool:
    """
    Whether the property may be set to null at 'level', which stops it being
    inherited from the levels above, giving it its default: so for an
    inherited property with a level above 'level' to inherit from
    (utils/property_cascade.py).
    """
    if not prop.inherited or prop.name in NULL_NOT_ACCEPTED:
        return False
    above = _INHERITANCE_ORDER[: _INHERITANCE_ORDER.index(level)]
    return any(upper in prop.levels for upper in above)


# --- the configuration file ------------------------------------------------
#
# The [common], [dataClient] and [workerPool] (or [computeRequirement])
# sections' own properties, typed from what utils/load_config.py reads;
# [workRequirement] is the dictionary's TOML level. tests/test_config_schema.py
# holds each to config-template.toml, the annotated reference for all of them.
# None is required: each has an environment variable, an option or a default.

# What an int() or a float() cast in load_config.py accepts: a number (int()
# truncates a float), a bool, or a string holding what the cast parses --
# digits with '_' separators, and for float() a fraction, an exponent, 'inf',
# 'infinity' or 'nan' in any case ('pattern' constrains only a string). Not
# an 'anyOf', which fastjsonschema reports as 'cannot be validated by any
# definition'; specs.validation.validate_config() words these failures itself
_DIGITS = r"\d+(_\d+)*"
INTEGER_PATTERN = rf"^\s*[+-]?{_DIGITS}\s*$"
NUMERIC_PATTERN = (
    rf"^\s*[+-]?(({_DIGITS}(\.({_DIGITS})?)?|\.{_DIGITS})([eE][+-]?{_DIGITS})?"
    r"|[Ii][Nn][Ff]([Ii][Nn][Ii][Tt][Yy])?|[Nn][Aa][Nn])\s*$"
)
_CAST_TYPES = ["number", "boolean", "string"]
INT_CAST: dict[str, Any] = {"type": _CAST_TYPES, "pattern": INTEGER_PATTERN}
FLOAT_CAST: dict[str, Any] = {"type": _CAST_TYPES, "pattern": NUMERIC_PATTERN}
# variable_syntax.VARIABLE_NAME_PATTERN, anchored (a test holds the two together)
_VARIABLE_NAMES: dict[str, Any] = {
    "type": "object",
    "propertyNames": {"pattern": r"^[A-Za-z0-9_][A-Za-z0-9_.-]*$"},
}

CONFIG_COMMON: tuple[Property, ...] = (
    Property("key", STR, description="the YellowDog Application key ID"),
    Property("secret", STR, description="the YellowDog Application key secret"),
    Property(
        "namespace",
        STR,
        description="the namespace YellowDog objects are created in; 'default' if unset",
    ),
    Property(
        "tag",
        STR,
        description="the tag that names and subdivides objects; '{{username}}' if unset",
    ),
    Property("url", STR, description="the YellowDog API endpoint"),
    Property("usePAC", BOOL, description="use Proxy Auto-Configuration for HTTPS"),
    Property(
        "requestTimeout",
        {**NUM, "minimum": 0},
        description=(
            "seconds to wait for a Platform response before failing;"
            " 0 for no limit; 90 if unset"
        ),
    ),
    Property(
        "certificates",
        STR,
        description="a CA certificates bundle, set as REQUESTS_CA_BUNDLE",
    ),
    Property(
        "importCommon",
        STR,
        description="a TOML file whose [common] section this one's properties override",
    ),
    Property(
        "variables",
        _VARIABLE_NAMES,
        description=(
            "variables for {{name}} substitution; a value that is not a string"
            " is held as its JSON text"
        ),
    ),
)

CONFIG_DATA_CLIENT: tuple[Property, ...] = (
    Property(
        "remote",
        STR,
        description="the rclone remote: a name, or an inline connection string",
    ),
    Property("bucket", STR, description="the bucket, container or root in the remote"),
    Property(
        "prefix",
        STR,
        description="prepended to every remote path; '{{namespace}}/{{tag}}' if unset",
    ),
)

CONFIG_WORKER_POOL: tuple[Property, ...] = (
    Property(
        "templateId", STR, description="the Compute Requirement Template, by ID or name"
    ),
    Property(
        "workerPoolData",
        STR,
        description="a Worker Pool specification file, relative to this file",
    ),
    Property(
        "computeRequirementData",
        STR,
        description="a Compute Requirement specification file, relative to this file",
    ),
    Property("targetInstanceCount", INT_CAST, description="the number of Instances"),
    Property("minNodes", INT_CAST, description="the pool's minimum node count"),
    Property("maxNodes", INT_CAST, description="the pool's maximum node count"),
    Property("workersPerNode", INT_CAST, description="Workers started per Node"),
    Property(
        "workersPerVCPU",
        FLOAT_CAST,
        description="Workers started per vCPU, in place of workersPerNode",
    ),
    Property("workerTag", STR, description="the tag the pool's Workers carry"),
    Property(
        "workersCustomCommand", STR, description="a command run to start the Workers"
    ),
    Property(
        "idleNodeTimeout",
        FLOAT_CAST,
        description="minutes an idle Node waits before shutting down; 0 never",
    ),
    Property(
        "idlePoolTimeout",
        FLOAT_CAST,
        description="minutes an idle pool waits before shutting down; 0 never",
    ),
    Property(
        "nodeBootTimeout", FLOAT_CAST, description="minutes a Node may take to boot"
    ),
    Property("imagesId", STR, description="the image, by ID or Image Family name"),
    Property("instanceTags", STR_MAP, description="cloud-provider Instance tags"),
    Property("userData", STR, description="the instances' user data"),
    Property(
        "userDataFile", STR, description="a file whose contents become the user data"
    ),
    Property(
        "userDataFiles", STRS, description="files concatenated into the user data"
    ),
    Property("name", STR, description="the Worker Pool or Compute Requirement name"),
    Property("requirementTag", STR, description="the Compute Requirement's tag"),
    Property("metricsEnabled", BOOL, description="collect platform metrics"),
    Property(
        "provisioningPriority",
        NUM,
        description=(
            "the order in which Worker Pools are scaled up for the same demand,"
            " highest first; set only when provisioned"
        ),
    ),
    Property(
        "computeRequirementBatchSize",
        INT_CAST,
        description="Instances per Compute Requirement when provisioning in batches",
    ),
    Property(
        "maintainInstanceCount",
        BOOL,
        description=(
            "replace Instances to keep the target number alive (PENDING, RUNNING,"
            " STOPPING or STOPPED) while the Compute Requirement is RUNNING (yd"
            " computerequirement instantiate only; a Worker Pool's is always false)"
        ),
    ),
    Property(
        "autoShutdownTimeout",
        FLOAT_CAST,
        description=(
            "minutes until the Compute Requirement is terminated; 0 never (yd"
            " computerequirement instantiate only)"
        ),
    ),
)

# Read from [workRequirement] as a one-tag 'workerTags' when that is absent
# (load_config_work_requirement()); not a dictionary property
_WORK_REQUIREMENT_WORKER_TAG = Property(
    "workerTag",
    STR,
    description="a single Worker Tag, used when 'workerTags' is not set",
)

CONFIG_SECTIONS: dict[str, tuple[Property, ...]] = {
    "common": CONFIG_COMMON,
    "workRequirement": (*properties_at(Level.TOML), _WORK_REQUIREMENT_WORKER_TAG),
    "dataClient": CONFIG_DATA_CLIENT,
    "workerPool": CONFIG_WORKER_POOL,
    "computeRequirement": CONFIG_WORKER_POOL,
}
ALL_CONFIG_SECTIONS: frozenset[str] = frozenset(CONFIG_SECTIONS)
# What a data client command reads, and so what it checks
DATA_CLIENT_CONFIG_SECTIONS: frozenset[str] = frozenset({"common", "dataClient"})
# What a command builds from with no specification file, and so what its
# '--validate' checks: yd-submit's Work Requirement, yd-provision's Worker Pool
# and yd-instantiate's Compute Requirement; [dataClient] with each, since every
# command on the main wrapper reads it, as the '{{dataClient.*}}' variables
# (load_config.register_dc_substitutions())
WORK_REQUIREMENT_CONFIG_SECTIONS: frozenset[str] = frozenset(
    {"common", "dataClient", "workRequirement"}
)
WORKER_POOL_CONFIG_SECTIONS: frozenset[str] = frozenset(
    {"common", "dataClient", "workerPool", "computeRequirement"}
)


def load_descriptions() -> dict[str, str]:
    """
    The dictionary properties' descriptions, extracted from
    docs/work-requirement-property-dictionary.md at build time.
    """
    text = (
        files("yellowdog_cli.spec_data")
        .joinpath("descriptions.json")
        .read_text(encoding="utf-8")
    )
    return json.loads(text)
