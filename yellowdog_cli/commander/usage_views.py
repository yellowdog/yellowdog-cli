"""
The Usage Explorer's logic that needs no Qt: the window a view covers, the
`yd usage` arguments of a view, drilling down the breadcrumb, and a row's cell
text. Commander groups and adds up nothing itself: every figure shown is the
CLI's, read from its `--json` document.
"""

import fnmatch
import os
import re
from dataclasses import dataclass, replace
from datetime import date, datetime, timedelta, timezone

from yellowdog_cli.utils.command_registry import (
    USAGE_BY_NONE,
    USAGE_GROUP_KEYS,
    USAGE_SORT_VALUE_KEYS,
    USAGE_STATUSES,
)
from yellowdog_cli.utils.paths import is_user_config_file
from yellowdog_cli.utils.shell_command import shell_command
from yellowdog_cli.utils.usage_text import (
    SHOWN_STATUS_ORDER,
    WINDOW_TIME_FORMAT,
    cost_text_of,
    default_columns,
    duration_text,
    heading,
    share_text_of,
    window_time,
)

__all__ = [
    "DEFAULT_PRESET",
    "DRILL_PATH",
    "INSTANCE_KEYS",
    "INSTANCE_LEVEL",
    "KEY_VALUE_SEPARATOR",
    "PRESETS",
    "USAGE_GROUP_KEYS",
    "USAGE_SORT_VALUE_KEYS",
    "USAGE_STATUSES",
    "VIEW_TOP_ROWS",
    "Level",
    "Scope",
    "StartView",
    "UnshownFilter",
    "command_line",
    "csv_base_args",
    "day_end_text",
    "day_of",
    "day_start_text",
    "drill",
    "drill_rows",
    "eligible_keys",
    "figure_keys",
    "find_text",
    "heading",
    "moved_key",
    "narrowed",
    "narrowed_rows",
    "preset_window",
    "row_cells",
    "row_count_text",
    "share_basis",
    "share_text",
    "shown_crumbs",
    "sort_order",
    "statuses_text",
    "toggled_by",
    "view_args",
    "view_from_args",
    "within_text",
    "within_texts",
]

# The default path down the breadcrumb, each level the next key to total by
DRILL_PATH: tuple[str, ...] = ("namespace", "cr", "instance-type", "instance-id")

# Between a multi-key row's values in its crumb (a spaced middle dot)
KEY_VALUE_SEPARATOR = " \u00b7 "

# What the Statuses button says while every status is counted
ALL_STATUSES_TEXT = "All statuses"

# A crumb of several values of a key names this many, and counts the rest
LABEL_VALUES_NAMED = 2

# The key that makes a level the Instance level, the last
INSTANCE_LEVEL = "instance-id"

# The Instance level's keys when drilled into, so that each row says what the
# Instance was; ticks like any others, which Total by may take away
INSTANCE_KEYS: tuple[str, ...] = (
    "instance-id",
    "instance-type",
    "provider",
    "region",
    "pricing",
    "cr",
)

PRESETS: tuple[str, ...] = (
    "Last 24 hours",
    "Last 7 days",
    "Last 30 days",
    "This week",
    "This month",
    "Last month",
)
DEFAULT_PRESET = "Last 7 days"

_RELATIVE_PRESETS = {
    "Last 24 hours": "24 hours ago",
    "Last 7 days": "7 days ago",
    "Last 30 days": "30 days ago",
}

# The statuses' columns in the order shown, yd usage's own
_STATUS_ORDER = SHOWN_STATUS_ORDER


def _month_start(year: int, month: int) -> str:
    """
    The first instant of a calendar month, as a window time.
    """
    return datetime(year, month, 1, tzinfo=timezone.utc).strftime(WINDOW_TIME_FORMAT)


# A day as From and Until are written: '2026-10-05', or with its time as
# WINDOW_TIME_FORMAT writes it, '2026-10-05 13:30 UTC'
_FIELD_DAY = re.compile(r"(\d{4})-(\d{2})-(\d{2})(?: (\d{2}):(\d{2}) UTC)?")


def day_start_text(day: date) -> str:
    """
    The start of a day, in UTC, as From takes it: '2026-10-01 00:00 UTC'.
    """
    return f"{day:%Y-%m-%d} 00:00 UTC"


def day_end_text(day: date) -> str:
    """
    The end of a day, in UTC, as Until takes it: the next day's start, so
    that the day chosen is in the window whole.
    """
    return day_start_text(day + timedelta(days=1))


def day_of(text: str, until: bool) -> date | None:
    """
    The day a From or Until field names, for its calendar to open at: its
    date, or for an Until at midnight the day before, whose end it is;
    None for a field naming no date ('7 days ago', 'now').
    """
    # Matched, not strptime()'d: strptime() reads the locale as it first
    # runs, and inside the application's event loop that raised, which a
    # slot turns into an abort
    match = _FIELD_DAY.fullmatch(text.strip())
    if match is None:
        return None
    year, month, day_of_month, hour, minute = match.groups()
    try:
        day = date(int(year), int(month), int(day_of_month))
    except ValueError:
        return None
    if hour is None:
        return day
    if int(hour) > 23 or int(minute) > 59:
        return None
    if until and (int(hour), int(minute)) == (0, 0):
        day -= timedelta(days=1)
    return day


def preset_window(preset: str, now: datetime) -> tuple[str, str]:
    """
    The `--from` and `--until` texts of a preset: relative for the last hours
    or days, the UTC week from Monday for this week, UTC calendar months for
    this and last month.
    """
    if preset in _RELATIVE_PRESETS:
        return _RELATIVE_PRESETS[preset], "now"
    now = now.astimezone(timezone.utc)
    if preset == "This week":
        monday = now.date() - timedelta(days=now.weekday())
        return day_start_text(monday), "now"
    if preset == "This month":
        return _month_start(now.year, now.month), "now"
    if preset == "Last month":
        year, month = (
            (now.year - 1, 12) if now.month == 1 else (now.year, now.month - 1)
        )
        return _month_start(year, month), _month_start(now.year, now.month)
    raise ValueError(f"Unknown preset: {preset}")


@dataclass(frozen=True)
class Scope:
    """
    What one fetched report covers. The window is as typed until a report has
    been fetched, then pinned to the report's own 'from' and 'until' (to the
    minute, window_time()), so that every later view regroups that same
    report.
    """

    from_text: str
    until_text: str
    namespace: str | None
    cost: bool
    pinned: bool = False
    # The statuses whose time is counted (--status); none: every status
    statuses: tuple[str, ...] = ()

    @property
    def costed(self) -> bool:
        """
        Whether the view has a cost: asked for, and running time counted,
        the cost being of running time (yd usage refuses '--cost' without).
        """
        return self.cost and (not self.statuses or "running" in self.statuses)

    def pinned_to(self, from_iso: str, until_iso: str) -> "Scope":
        """
        A copy pinned to the report's window.
        """
        return Scope(
            window_time(from_iso),
            window_time(until_iso),
            self.namespace,
            self.cost,
            pinned=True,
            statuses=self.statuses,
        )


# The rows a view asks for (--top), the rest summed in one row, so that a
# level of a great many groups (an account's every Instance) arrives as a
# table that can be shown; Show All asks for every row
VIEW_TOP_ROWS = 500


@dataclass(frozen=True)
class Level:
    """
    One breadcrumb level: the keys it totals by (columns, in this order), the
    exact filters the row drilled into gave it, how it sorts: the '--sort'
    keys, the first the most significant ('total' when none), and whether
    '--reverse' turns them all round; whether every row is shown, or the
    first VIEW_TOP_ROWS with the rest summed; the text Find looks for in
    its first key's values ('' for none); and, where the label names some
    of several values and counts the rest, every one (full_label).
    """

    by: tuple[str, ...]
    filters: tuple[tuple[str, str], ...] = ()
    label: str = "All"
    sort: tuple[str, ...] = ()
    reverse: bool = False
    all_rows: bool = False
    match: str = ""
    full_label: str = ""

    @property
    def description(self) -> str:
        """
        The level named with every value it is filtered to, as the PDF
        report's Within line states it; the label where that names them all.
        """
        return self.full_label or self.label

    @property
    def leaf(self) -> bool:
        """
        Whether this is the Instance level, the last.
        """
        return INSTANCE_LEVEL in self.by


def glob_literal(text: str) -> str:
    """
    Text in a '--where' pattern, a '[' matching itself rather than opening a
    class; a '*' or '?' typed is a wildcard still.
    """
    return text.replace("[", "[[]")


def sort_order(level: Level | None) -> list[tuple[str, bool]]:
    """
    Each key a level sorts by ('total' unless set), the most significant
    first, with whether the most, or for a key's value Z, comes first: the
    CLI's order is a figure the most first and a value A to Z, '--reverse'
    turning every key the other way.
    """
    keys = (level.sort if level else ()) or ("total",)
    reverse = bool(level and level.reverse)
    return [(key, (key in USAGE_SORT_VALUE_KEYS) != reverse) for key in keys]


def within_texts(levels: tuple[Level, ...]) -> list[str]:
    """
    The PDF report's Within line of a breadcrumb: each level below the top
    as within_text() names it.
    """
    return [within_text(level) for level in levels[1:]]


def find_text(levels: tuple[Level, ...]) -> str | None:
    """
    The PDF report's Where line of a breadcrumb: what Find looks for in the
    last level's first key ('Compute Requirement contains 'night''); None
    without a Find.
    """
    if not levels or not levels[-1].match:
        return None
    return f"{heading(levels[-1].by[0])} contains '{levels[-1].match}'"


def within_text(level: Level) -> str:
    """
    A level as the Within line names it: each key it is filtered on, by its
    heading, with its values ('Namespace team-render · Pricing spot'), a
    creator named for its key though its filter is its ID; the description
    alone where its keys and values do not pair.
    """
    keys: list[str] = []
    for key, _ in level.filters:
        named = "creator" if key == "creator-id" else key
        if named not in keys:
            keys.append(named)
    values = level.description.split(KEY_VALUE_SEPARATOR)
    if len(values) != len(keys):
        return level.description
    return KEY_VALUE_SEPARATOR.join(
        f"{heading(key)} {value}" for key, value in zip(keys, values, strict=True)
    )


def statuses_text(statuses: tuple[str, ...]) -> str:
    """
    The statuses counted, as the Statuses button names them: 'All statuses'
    for none chosen (every one), the names of one or two, else how many.
    """
    if not statuses:
        return ALL_STATUSES_TEXT
    if len(statuses) <= 2:
        return ", ".join(status.capitalize() for status in statuses)
    return f"{len(statuses)} statuses"


def view_args(scope: Scope, levels: list[Level], refresh: bool = False) -> list[str]:
    """
    The `yd usage` arguments of the view the last level describes (the
    runner adds '--json' and the configuration arguments).
    """
    current = levels[-1]
    args = ["--from", scope.from_text, "--until", scope.until_text]
    if scope.namespace:
        args += ["-n", scope.namespace]
    args += ["--by", ",".join(current.by) or USAGE_BY_NONE]
    values = _filter_values(levels)
    # Find looks in the first key's column: none without a key
    match_key = current.by[0] if current.match and current.by else None
    pattern = f"*{glob_literal(current.match)}*".casefold()
    if match_key in values:
        # Find among the values chosen, as yd usage would match them: a
        # pattern beside them would be matched instead of them, widening
        values[match_key] = [
            value
            for value in values[match_key]
            if fnmatch.fnmatchcase(value.casefold(), pattern)
        ]
    for key, chosen in values.items():
        # None left: '' is no Instance's value ('-' stands for none), so the
        # view is empty
        for value in chosen or [""]:
            args += ["--where", f"{key}=={value}"]
    if match_key is not None and match_key not in values:
        args += ["--where", f"{match_key}=*{glob_literal(current.match)}*"]
    if current.sort:
        args += ["--sort", ",".join(current.sort)]
        if current.reverse:
            args.append("--reverse")
    if not current.all_rows:
        args += ["--top", str(VIEW_TOP_ROWS)]
    if scope.costed:
        args.append("--cost")
    if scope.statuses:
        args += ["--status", ",".join(scope.statuses)]
    if refresh:
        args.append("--refresh")
    return args


@dataclass(frozen=True)
class StartView:
    """
    The view `yd usage --explorer` opens: its scope, its levels (the last the
    one shown), the figure columns '--columns' leaves out, and whether the
    first fetch is a refresh.
    """

    scope: Scope
    levels: tuple[Level, ...]
    hidden: frozenset[str] = frozenset()
    refresh: bool = False


class UnshownFilter(ValueError):
    """
    A '--where' the explorer has no place for: it shows a drilled-into value
    (key==value) and Find (the first --by key's *text*), and nothing else.
    """


def _unshown(key: str, pattern: str) -> UnshownFilter:
    return UnshownFilter(
        "--explorer takes '--where' as key==value, or as <first --by key>=*text*:"
        f" '{key}={pattern}' is neither"
    )


def _find_text(key: str, pattern: str, by: tuple[str, ...]) -> str:
    """
    The text Find looks for, from the pattern view_args() writes for it
    ('*text*', glob_literal() escaping '['), on the first '--by' key only.
    """
    inner = pattern[1:-1]
    if (
        not by
        or key != by[0]
        or len(pattern) < 3
        or not (pattern.startswith("*") and pattern.endswith("*"))
        or "[" in inner.replace("[[]", "")
    ):
        raise _unshown(key, pattern)
    return inner.replace("[[]", "[")


def view_from_args(
    from_text: str,
    until_text: str,
    namespace: str | None,
    by: tuple[str, ...],
    where: list[tuple[str, str]] | None,
    sort: tuple[str, ...] | None,
    reverse: bool,
    cost: bool,
    statuses: tuple[str, ...] | None,
    columns: tuple[str, ...] | None,
    refresh: bool,
) -> StartView:
    """
    The view a `yd usage` command line describes, as view_args() would write
    it: a crumb for each key a 'key==value' filter fixes, in the order given
    (several values of a key in one), as drilling would have made them; the
    last level totalled by '--by', sorted and found as given (Find on a key
    not also given exactly, which yd usage would match either way); and the
    figure columns '--columns' gives, else those yd usage shows by default.
    A sort by the total alone, not reversed, is the explorer's default, kept
    as none. Raises UnshownFilter for any other '--where'.
    """
    values: dict[str, list[str]] = {}
    match = ""
    find: tuple[str, str] | None = None
    for key, pattern in where or []:
        if pattern.startswith("="):
            values.setdefault(key, []).append(pattern[1:])
        elif match:
            raise _unshown(key, pattern)
        else:
            match = _find_text(key, pattern, by)
            find = (key, pattern)
    if find is not None and find[0] in values:
        # yd usage matches either; the explorer's Find narrows the values
        raise _unshown(*find)
    keys = list(values)
    # A parent crumb totalled by the filtered key, a creator by its name, as
    # drilling into one is (its rows filtered by creator-id)
    parents = ["creator" if key == "creator-id" else key for key in keys]
    totals = [*((key,) for key in parents[1:]), by] if keys else []
    levels = [Level((parents[0],) if keys else by)]
    for key, level_by in zip(keys, totals, strict=True):
        label = values_label(values[key])
        full = ", ".join(values[key])
        levels.append(
            Level(
                level_by,
                tuple((key, value) for value in values[key]),
                label,
                full_label=full if full != label else "",
            )
        )
    shown_sort = tuple(sort or ())
    if shown_sort == ("total",) and not reverse:
        shown_sort = ()
    levels[-1] = replace(
        levels[-1], sort=shown_sort, reverse=reverse and bool(shown_sort), match=match
    )
    # Without '--columns', those yd usage's table shows, as the explorer's
    # command line leaves '--columns' out for them
    shown = columns or default_columns(
        False, tuple(statuses or ()) or None, INSTANCE_LEVEL in by
    )
    hidden = frozenset(key for key in figure_keys(cost=False) if key not in shown)
    # '-n ""' is every namespace, as yd usage reads it
    scope = Scope(
        from_text, until_text, namespace or None, cost, statuses=tuple(statuses or ())
    )
    return StartView(scope, tuple(levels), hidden, refresh)


def _filter_values(levels: list[Level] | tuple[Level, ...]) -> dict[str, list[str]]:
    """
    Each filtered key's values, in the order first given: within a level
    any of its values (several rows drilled into together), across levels
    those every level allows, so that drilling into one of several values
    shows that one alone. yd usage matches any of a key's '--where'
    patterns, so the levels are combined here rather than by it.
    """
    values: dict[str, list[str]] = {}
    for level in levels:
        level_values: dict[str, list[str]] = {}
        for key, value in level.filters:
            level_values.setdefault(key, []).append(value)
        for key, chosen in level_values.items():
            values[key] = (
                [value for value in values[key] if value in chosen]
                if key in values
                else chosen
            )
    return values


def _fixed_keys(levels: list[Level] | tuple[Level, ...]) -> set[str]:
    """
    The keys the breadcrumb's filters decide, to one value (a creator by its
    ID deciding its name too); a key filtered to several values is not, so
    it may be totalled by, and shown at the Instance level.
    """
    fixed = {key for key, chosen in _filter_values(levels).items() if len(chosen) <= 1}
    if "creator-id" in fixed:
        fixed.add("creator")
    return fixed


def eligible_keys(levels: list[Level] | tuple[Level, ...]) -> tuple[str, ...]:
    """
    The keys the last level may total by: those no filter above fixes.
    """
    fixed = _fixed_keys(levels)
    return tuple(key for key in USAGE_GROUP_KEYS if key not in fixed)


def toggled_by(by: tuple[str, ...], key: str) -> tuple[str, ...]:
    """
    The keys to total by after ticking or unticking one: a key ticked is
    added after the others, Instance ID too; the last unticked leaves none,
    every Instance totalled as one row ('--by none').
    """
    if key in by:
        return tuple(k for k in by if k != key)
    return (*by, key)


def _exact_filter(key: str, row: dict) -> tuple[str, str]:
    """
    The '--where key==value' filter matching a row's value of a key: a
    creator by its ID, one with none (null) as shown, '-' or '(unknown)',
    as the CLI shows and matches its creator-id.
    """
    if key == "creator":
        return "creator-id", str(row.get("creatorId") or row.get("creator") or "-")
    return key, str(row.get(key, ""))


def values_label(values: list[str]) -> str:
    """
    A crumb naming several values of a key: each, or the first
    LABEL_VALUES_NAMED and how many more.
    """
    if len(values) <= LABEL_VALUES_NAMED + 1:
        return ", ".join(values)
    named = ", ".join(values[:LABEL_VALUES_NAMED])
    return f"{named} and {len(values) - LABEL_VALUES_NAMED} more"


def _key_filters(key: str, rows: list[dict]) -> tuple[list[tuple[str, str]], str, str]:
    """
    The exact filters matching the rows' values of a key, each value once in
    the rows' order (yd usage matching any of a key's), its crumb, and every
    value named.
    """
    filters: list[tuple[str, str]] = []
    shown: list[str] = []
    for row in rows:
        filter_ = _exact_filter(key, row)
        if filter_ not in filters:
            filters.append(filter_)
            shown.append(str(row.get(key, filter_[1])))
    return filters, values_label(shown), ", ".join(shown)


def narrowed(levels: list[Level], key: str, row: dict) -> list[Level]:
    """
    The levels after filtering to a row's value of one key of several.
    """
    return narrowed_rows(levels, key, [row])


def narrowed_rows(levels: list[Level], key: str, rows: list[dict]) -> list[Level]:
    """
    The levels after filtering to the rows' values of one key of several: a
    level totalled by the others, filtered to those values, sorted as
    before less that key.
    """
    current = levels[-1]
    filters, label, full = _key_filters(key, rows)
    sort = tuple(k for k in current.sort if k != key)
    return [
        *levels,
        Level(
            tuple(k for k in current.by if k != key),
            tuple(filters),
            label,
            sort=sort,
            reverse=current.reverse if sort else False,
            full_label=full if full != label else "",
        ),
    ]


def drill(levels: list[Level], row: dict) -> list[Level] | None:
    """
    The levels after drilling into a row.
    """
    return drill_rows(levels, [row])


def drill_rows(levels: list[Level], rows: list[dict]) -> list[Level] | None:
    """
    The levels after drilling into rows: each of their keys as exact
    filters, a key matching any of the rows' values, and the next key down
    the default path, after the rows' keys and not fixed above, to total
    by. None at the Instance level, which is a leaf, at a level totalled by
    no key, whose one row is every Instance, and for several rows of several
    keys, whose values matched key by key would take in rows not chosen. A
    creator is filtered by its ID.
    """
    current = levels[-1]
    if current.leaf or not current.by or (len(rows) > 1 and len(current.by) > 1):
        return None
    filters: list[tuple[str, str]] = []
    shown: list[str] = []
    named: list[str] = []
    for key in current.by:
        key_filters, label, full = _key_filters(key, rows)
        filters.extend(key_filters)
        shown.append(label)
        named.append(full)
    fixed = _fixed_keys([*levels, Level(current.by, tuple(filters))])
    # The next key down the path is never one of the rows' own keys, even
    # one of several values
    passed = fixed | set(current.by)
    places = [DRILL_PATH.index(key) for key in current.by if key in DRILL_PATH]
    after = max(places) + 1 if places else 0
    next_by = next((key for key in DRILL_PATH[after:] if key not in passed), None)
    # The path's end, the Instance level: ticked with the keys that say what
    # each Instance was, less those the filters fix
    by = (
        (next_by,)
        if next_by not in (None, INSTANCE_LEVEL)
        else tuple(
            key for key in INSTANCE_KEYS if key == INSTANCE_LEVEL or key not in fixed
        )
    )
    label = KEY_VALUE_SEPARATOR.join(shown)
    full = KEY_VALUE_SEPARATOR.join(named)
    return [
        *levels,
        Level(by, tuple(filters), label, full_label=full if full != label else ""),
    ]


# The options every run is given for the explorer to read its output, which
# the command line shown leaves out: typed in a terminal, the command prints
# its table
EXPLORER_OUTPUT_OPTIONS = frozenset({"--nf", "-q", "--json"})


# The options every view is given with a value, which the command line shown
# leaves out with it: the row limit (VIEW_TOP_ROWS), since typed in a
# terminal the command shows every row
EXPLORER_VALUE_OPTIONS = frozenset({"--top"})


def csv_base_args(arguments: list[str]) -> list[str]:
    """
    A view's base arguments for its CSV, as `yd usage --csv` prints it:
    '--csv' in place of '--json'.
    """
    return ["--csv" if argument == "--json" else argument for argument in arguments]


def command_line(
    arguments: list[str], windows: bool | None = None, directory: str | None = None
) -> str:
    """
    The command as typed in a shell, for display and copying, less
    EXPLORER_OUTPUT_OPTIONS and EXPLORER_VALUE_OPTIONS with their values:
    quoted for the platform's shell (shell_command(), 'windows' None for the
    platform this runs on). With 'directory', the directory the command is
    run in, the configuration file '-c' names is given by its path where it
    is the user's own (paths.is_user_config_file()), which a line pasted in
    any other directory would not find; any other is named as given, since
    it is found from its own directory alone either way.
    """
    shown: list[str] = []
    skip = False
    config = False
    for argument in arguments:
        if skip:
            skip = False
        elif config:
            config = False
            path = os.path.join(directory, argument) if directory else argument
            shown.append(path if is_user_config_file(path) else argument)
        elif argument in EXPLORER_VALUE_OPTIONS:
            skip = True
        elif argument not in EXPLORER_OUTPUT_OPTIONS:
            config = argument == "-c"
            shown.append(argument)
    return shell_command(["yd", "usage", *shown], windows)


def figure_keys(cost: bool, statuses: tuple[str, ...] | None = None) -> list[str]:
    """
    The figure columns in the order shown, every status before the total as
    yd usage prints them: the Instances, each status's time (running and
    stopped first), then the total, the cost when asked for and the share; of the statuses, only those
    'statuses' names where it is given (those the document counted), and
    none where it names one alone, whose time is the total.
    """
    counted = set(statuses) if statuses is not None else None
    if counted is not None and len(counted) == 1:
        counted = set()
    keys = ["instances"]
    keys += [key for key in _STATUS_ORDER if counted is None or key in counted]
    keys.append("total")
    if cost:
        keys.append("cost")
    keys.append("share")
    return keys


def moved_key(by: tuple[str, ...], key: str, step: int) -> tuple[str, ...] | None:
    """
    The keys a level totals by with 'key' moved one place left (-1) or right
    (1); None where it is at that end already.
    """
    at = by.index(key)
    to = at + step
    if not 0 <= to < len(by):
        return None
    keys = list(by)
    keys[at], keys[to] = keys[to], keys[at]
    return tuple(keys)


def row_cells(
    row: dict, by: list[str], cost: bool, statuses: tuple[str, ...] | None = None
) -> list[str]:
    """
    A row's cell texts, as `yd usage` writes them: the `--by` keys' values,
    then a cell per figure_keys(), the share as share_text() gives it.
    """
    seconds = row.get("seconds", {})
    cells = [str(row.get(key, "-")) for key in by]
    for key in figure_keys(cost, statuses):
        if key == "instances":
            cells.append(f"{row.get('instances', 0):,}")
        elif key == "cost":
            cells.append(
                cost_text_of(
                    row.get("estimatedCost"), row.get("unpricedRunningHours", 0) > 0
                )
            )
        elif key == "share":
            cells.append(share_text(row, cost))
        else:
            cells.append(duration_text(seconds.get(key, 0)))
    return cells


def row_count_text(shown: int, total: int) -> str:
    """
    How many rows a view has: '4 rows', or with rows '--top' summed in the
    '(n more)' row, '500 of 1,234 rows'.
    """
    noun = "row" if total == 1 else "rows"
    if shown < total:
        return f"{shown:,} of {total:,} {noun}"
    return f"{total:,} {noun}"


def share_basis(cost: bool) -> str:
    """
    What a share is of: the estimated cost where the view has it, else the
    time (the key under a group's 'share').
    """
    return "cost" if cost else "hours"


def share_text(row: dict, cost: bool) -> str:
    """
    A row's share of the total as a percentage to one place, '-' where it
    has none (nothing to share, or nothing priced).
    """
    return share_text_of((row.get("share") or {}).get(share_basis(cost)))


def shown_crumbs(widths: list[int], more: int, room: int) -> list[int]:
    """
    The crumbs a breadcrumb of these widths shows in the room it has: every
    one where they fit, else the first and the last, and as many before the
    last as fit beside a button 'more' wide standing for the rest.
    """
    if len(widths) <= 2 or sum(widths) <= room:
        return list(range(len(widths)))
    shown = {0, len(widths) - 1}
    used = widths[0] + widths[-1] + more
    for depth in range(len(widths) - 2, 0, -1):
        if used + widths[depth] > room:
            break
        used += widths[depth]
        shown.add(depth)
    return sorted(shown)
