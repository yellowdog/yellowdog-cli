#!/usr/bin/env python3

"""
yd usage: the hours Instances spent in each status over a time window
('--from', '--until'), totalled by namespace or the other keys '--by'
names ('--by none': every Instance as one group, the Total row alone),
from the Platform's compute usage report (utils/usage_report.py).
The report is kept as CSV files in a private temporary directory and used
again for the same window and namespace until '--refresh' fetches it
afresh; the window it covers, when it was fetched and where it is kept are
said above the table. '--json' prints one document holding the same.
"""

import csv
import os
import sys
from collections.abc import Callable
from datetime import datetime, timezone
from typing import TYPE_CHECKING, Any

from yellowdog_cli.utils.check_imports import check_usage_pdf_imports
from yellowdog_cli.utils.command_registry import USAGE_SORT_VALUE_KEYS
from yellowdog_cli.utils.context import RunContext
from yellowdog_cli.utils.exit_codes import NotFoundError
from yellowdog_cli.utils.limits import USAGE_REPORTS_MAX_BYTES
from yellowdog_cli.utils.output_style import UNPRICED_TYPES_SHOWN
from yellowdog_cli.utils.printing import (
    counted,
    print_info,
    print_json,
    print_warning,
)
from yellowdog_cli.utils.shell_command import shell_command
from yellowdog_cli.utils.tables import print_table
from yellowdog_cli.utils.usage_cost import (
    COST_CURRENCY,
    Costing,
    cost_text,
    estimated_cost,
    kept_prices,
    list_prices,
)
from yellowdog_cli.utils.usage_report import (
    STATUS_COLUMNS,
    CreatorNames,
    KeptReport,
    Report,
    UsageGroup,
    clear_reports,
    counted_places,
    creator_names,
    filter_of,
    grouped_usage,
    import_report,
    kept_space,
    namespace_exists,
    report_namespaces,
    reports_kept,
    shown_path,
    size_text,
    usage_report,
)
from yellowdog_cli.utils.usage_text import (
    FIGURE_COLUMNS,
    SHOWN_STATUS_ORDER,
    default_columns,
    duration_text,
    heading,
    report_time,
    share_heading,
    share_text_of,
)
from yellowdog_cli.utils.wrapper import main_wrapper

if TYPE_CHECKING:
    from yellowdog_cli.utils.usage_report_layout import ReportContent

_SECONDS_PER_HOUR = 3600
_DATEPARSER_SETTINGS = {
    "RETURN_AS_TIMEZONE_AWARE": True,
    "TO_TIMEZONE": "UTC",
    "PREFER_DATES_FROM": "past",
}


@main_wrapper
def main(ctx: RunContext):
    if ctx.args.usage_reports:
        show_reports(ctx)
    elif ctx.args.usage_clear_reports:
        clear_kept_reports(ctx)
    elif ctx.args.usage_explorer:
        open_explorer(ctx)
    else:
        show_usage(ctx)


def open_explorer(ctx: RunContext) -> None:
    """
    yd usage --explorer: the Usage Explorer on its own, opened on the view
    the command line describes and fetched at once, its runs given the
    configuration file read here (a file dialog asking where none was) and
    the '--property' values; nothing fetched here, but a zip '--import'
    names is imported first, and the explorer opened on its window. Returns
    when the window closes.
    """
    # Here rather than at the top: Qt and the commander package are the
    # 'commander' extra's, imported by this option alone
    from yellowdog_cli.utils import load_config
    from yellowdog_cli.utils.check_imports import check_commander_imports

    check_commander_imports()

    from yellowdog_cli.commander.arguments import quote_argument
    from yellowdog_cli.commander.startup import StartupSettings
    from yellowdog_cli.commander.usage_explorer_app import run_usage_explorer
    from yellowdog_cli.commander.usage_views import view_from_args

    args = ctx.args
    # An import kept first, then opened on its own window and every
    # namespace, where the explorer's first run finds it
    imported = import_report(ctx, args.usage_import) if args.usage_import else None
    # The window and keys as show_usage() reads them
    start = view_from_args(
        imported.from_time if imported else args.usage_from or "7 days ago",
        imported.until_time if imported else args.usage_until or "now",
        None if imported else args.namespace,
        ("namespace",) if args.usage_by is None else args.usage_by,
        args.usage_where,
        args.usage_sort,
        bool(args.reverse),
        bool(args.usage_cost),
        args.usage_status,
        args.usage_columns,
        bool(args.usage_refresh),
    )
    config_file = getattr(load_config, "CONFIG_FILE", None)
    settings = StartupSettings(
        config_file=(
            os.path.abspath(config_file)
            if config_file and os.path.isfile(config_file)
            else None
        ),
        properties=tuple(
            quote_argument(entry) for entry in args.property_overrides or ()
        ),
        usage_explorer=True,
    )
    run_usage_explorer(settings, start)


def reuse_command(kept: KeptReport) -> str:
    """
    The yd usage command that uses a kept report again: its own window, and
    its namespace if it was fetched for one, quoted for the platform's shell.
    """
    words = ["yd", "usage", "--from", kept.report.from_time]
    words += ["--until", kept.report.until_time]
    if kept.namespace:
        words += ["-n", kept.namespace]
    return shell_command(words)


def show_reports(ctx: RunContext) -> None:
    """
    yd usage --reports: the reports kept for this account and Application,
    the last fetched first, each with the command that uses it again.
    """
    kept = reports_kept(ctx)
    if ctx.args.json_output:
        print_json(
            [
                {
                    "from": item.report.from_time,
                    "until": item.report.until_time,
                    "namespace": item.namespace,
                    "namespaces": item.report.namespaces,
                    "fetched": _iso(item.report.fetched),
                    "lastUsed": _iso(item.last_used),
                    "bytes": item.report.fetched_bytes,
                    "reportFile": str(item.report.path),
                    "imported": item.report.imported,
                    "command": reuse_command(item),
                }
                for item in kept
            ]
        )
        return
    if not kept:
        print_info("No usage reports are kept for this account and Application")
        _say_kept_space()
        return
    print_info(
        f"{counted(len(kept), 'usage report')} kept for this account and"
        " Application, the last fetched first"
    )
    print_table(
        ["#", "From", "Until", "Namespace", "Fetched", "Last Used", "Size"],
        [
            [
                str(number),
                _shown_text(item.report.from_time),
                _shown_text(item.report.until_time),
                item.namespace or "(all)",
                _shown(item.report.fetched)
                + (" (imported)" if item.report.imported else ""),
                _shown(item.last_used),
                (
                    "-"
                    if item.report.fetched_bytes is None
                    else size_text(item.report.fetched_bytes)
                ),
            ]
            for number, item in enumerate(kept, start=1)
        ],
    )
    print_info("Each is used again by its window and namespace:")
    for number, item in enumerate(kept, start=1):
        print_info(f"{number}: {reuse_command(item)}")
    _say_kept_space()


def _say_kept_space() -> None:
    """
    Where the reports of every account are kept, and the space they take of
    the most they are allowed.
    """
    space = kept_space()
    if space is None:
        return
    print_info(
        f"Every account's kept reports ({counted(space.reports, 'report')}) take"
        f" {size_text(space.bytes)} of the {size_text(USAGE_REPORTS_MAX_BYTES)}"
        f" allowed, in '{shown_path(space.directory)}'; 'yd usage"
        " --clear-reports' removes them"
    )


def clear_kept_reports(ctx: RunContext) -> None:
    """
    yd usage --clear-reports: remove every report kept, of every account.
    """
    space = clear_reports()
    if ctx.args.json_output:
        print_json(
            {
                "directory": None if space is None else str(space.directory),
                "removed": 0 if space is None else space.reports,
                "bytes": 0 if space is None else space.bytes,
            }
        )
        return
    if space is None or (space.reports == 0 and space.bytes == 0):
        print_info("No usage reports are kept")
        return
    print_info(
        f"Removed {counted(space.reports, 'kept usage report')}"
        f" ({size_text(space.bytes)}) from '{shown_path(space.directory)}'"
    )


def show_usage(ctx: RunContext) -> None:
    """
    Fetch (or reuse) the report for the window and print its totals.
    """
    if ctx.args.usage_pdf:
        # Qt loads, and the file's directory takes it, before anything is
        # fetched (the option's own check found the extra installed)
        check_usage_pdf_imports()
        _check_pdf_directory(ctx.args.usage_pdf)
    if ctx.args.usage_csv_file:
        _check_directory(ctx.args.usage_csv_file, "the CSV")
    namespace = ctx.args.namespace or None
    # None of them for '--by none': every Instance counted is one group
    by = list(("namespace",) if ctx.args.usage_by is None else ctx.args.usage_by)
    # The statuses whose time is counted, in the report's order: every one
    # without '--status'
    chosen = ctx.args.usage_status or None
    statuses = tuple(s for s in STATUS_COLUMNS if chosen is None or s in chosen)

    report = (
        import_report(ctx, ctx.args.usage_import)
        if ctx.args.usage_import
        else _window_report(ctx, namespace)
    )
    # Where the report came from, said as soon as it is in hand, before
    # any lookups and price searches that follow
    print_info(_source_text(report))
    if namespace is None and report.namespaces is not None and report.imported:
        # The namespaces the portal's download was narrowed to
        print_info(
            f"Reporting on the {counted(len(report.namespaces), 'namespace')}"
            f" the report was downloaded for: {', '.join(report.namespaces)}"
        )
    elif namespace is None and report.namespaces is not None:
        # The Application may read usage only in these (usage_report._fetch())
        print_info(
            f"Reporting on the {counted(len(report.namespaces), 'namespace')}"
            f" this Application can read usage in: {', '.join(report.namespaces)}"
            + (
                f"; not on {', '.join(report.refused)}, where it cannot"
                if report.refused
                else ""
            )
        )
    if (
        namespace
        and not grouped_usage(report, [])
        and not namespace_exists(ctx, namespace)
    ):
        # Nothing ran in it: say whether that is because it does not exist
        raise NotFoundError(f"No namespace '{namespace}' exists")
    where = filter_of(ctx.args.usage_where)
    # The warnings, which the PDF report's notes repeat
    notes: list[str] = []
    # The creators' names, read only when asked for, and only once the
    # namespace is known to exist
    creators = None
    if "creator" in by or "creator" in where:
        creators = creator_names(ctx)
        if creators.unreadable:
            unreadable = (
                f"Could not read the account's {' or '.join(creators.unreadable)};"
                " their creators are shown by ID"
            )
            print_warning(unreadable)
            notes.append(unreadable)
    costing = (
        _costing(ctx, report, where, creators, chosen) if ctx.args.usage_cost else None
    )
    groups = sorted_groups(
        grouped_usage(report, by, where, creators, costing, chosen),
        ctx.args.usage_sort or ("total",),
        bool(ctx.args.reverse),
    )
    shown, rest = top_groups(groups, ctx.args.usage_top)
    whole = _total_group(groups, {})

    document = {
        "from": report.from_time,
        "until": report.until_time,
        "accountName": report.account_name,
        "url": ctx.config.url,
        "namespace": namespace,
        "namespaces": report.namespaces,
        "reportNamespaces": report_namespaces(report),
        "by": by,
        "where": where,
        "statuses": list(statuses),
        "fetched": report.fetched.isoformat().replace("+00:00", "Z"),
        "reused": report.from_cache,
        "reportFile": str(report.path),
        "imported": report.imported,
        "groups": [_group_json(group, costing, whole, statuses) for group in shown],
        "total": _total_json(whole, len(groups), costing, statuses),
        **(
            {
                "more": _more_json(
                    rest, len(groups) - len(shown), costing, whole, statuses
                )
            }
            if ctx.args.usage_top
            else {}
        ),
        **(_unpriced_json(costing) if costing is not None else {}),
    }
    pdf = ctx.args.usage_pdf
    wrote: list[str] = []
    if pdf:
        pdf = os.path.abspath(pdf)
        pages = write_usage_pdf(
            ctx,
            pdf,
            document,
            by,
            groups,
            shown,
            rest,
            costing is not None,
            chosen,
            where,
            notes + _unpriced_lines(costing),
        )
        document["pdfFile"] = pdf
        wrote.append(f"Wrote the PDF report ({counted(pages, 'page')}) to '{pdf}'")
    rows = csv_rows(
        by,
        shown,
        rest,
        costing is not None,
        statuses,
        whole,
        ctx.args.usage_columns,
    )
    csv_file = ctx.args.usage_csv_file
    if csv_file:
        csv_file = os.path.abspath(csv_file)
        # '\n' line endings on every platform, as '--csv' prints them
        with open(csv_file, "w", encoding="utf-8", newline="") as file:
            csv.writer(file, lineterminator="\n").writerows(rows)
        document["csvFile"] = csv_file
        wrote.append(f"Wrote the CSV to '{csv_file}'")

    if ctx.args.json_output:
        print_json(document)
        return

    if ctx.args.csv_output:
        csv.writer(sys.stdout, lineterminator="\n").writerows(rows)
        # A partial cost is the number alone in the CSV: what it leaves out
        # is warned of on standard error
        for line in _unpriced_lines(costing):
            print_warning(line)
        if not groups:
            print_warning(_nothing_counted(where, chosen))
        return

    if wrote:
        # The table is in the files: said where they went, with the warnings
        # it holds, rather than printed
        if not groups:
            print_warning(_nothing_counted(where, chosen))
        for line in _unpriced_lines(costing):
            print_warning(line)
        for line in wrote:
            print_info(line)
        return

    # The heading of the table beneath
    scope = f" in namespace '{namespace}'" if namespace else ""
    print_info(
        f"Instance usage{scope} from {_shown_text(report.from_time)} until"
        f" {_shown_text(report.until_time)}, "
        + (f"by {', '.join(by)}" if by else "in total")
        + (f", where {_filter_text(where)}" if where else "")
        + (f", counting {', '.join(statuses)}" if chosen else "")
    )
    if not groups:
        print_warning(_nothing_counted(where, chosen))
        return
    headers, rows = table_cells(
        ctx, by, groups, shown, rest, costing is not None, chosen
    )
    print_table(headers, rows, total=True)
    for line in _unpriced_lines(costing):
        print_warning(line)
    # The row count beneath, as the explorer says it; none for the Total row
    # alone
    if by:
        print_info(_rows_text(len(shown), len(groups)))


def _window_report(ctx: RunContext, namespace: str | None) -> Report:
    """
    The report for the window '--from' and '--until' give, kept or fetched.
    """
    from_time = _parsed("--from", ctx.args.usage_from or "7 days ago")
    until_time = _parsed("--until", ctx.args.usage_until or "now")
    if from_time >= until_time:
        raise ValueError(
            f"The window's start ({_shown(from_time)}) is not before its end"
            f" ({_shown(until_time)})"
        )
    return usage_report(
        ctx,
        from_time,
        until_time,
        namespace,
        refresh=bool(ctx.args.usage_refresh),
    )


def _source_text(report: Report) -> str:
    """
    Where the report came from: fetched now, kept from an earlier run, or
    imported (now, or by an earlier run), with when and its size, and where
    it is kept.
    """
    when = _shown(report.fetched)
    if report.fetched_bytes is not None:
        when += f", {size_text(report.fetched_bytes)}"
    where = f" ({when}), in '{shown_path(report.path)}'"
    if report.imported:
        imported = f"imported from '{report.imported}'"
        if not report.from_cache:
            return f"Report {imported}{where}"
        # A kept import of every namespace, read for the one asked for, too;
        # one narrowed to some namespaces may answer a window asked for
        # every namespace, which '--refresh' fetches whole
        return f"Reusing report {imported}{where}; '--refresh' fetches it again"
    if not report.from_cache:
        return f"Report fetched now{where}"
    # A kept report of every namespace, read for the one asked for
    reused = (
        "Reusing the report of every namespace"
        if report.only_namespace
        else "Reusing report"
    )
    return f"{reused} from an earlier run{where}; '--refresh' fetches it again"


def table_cells(
    ctx: RunContext,
    by: list[str],
    groups: list[UsageGroup],
    shown: list[UsageGroup],
    rest: UsageGroup | None,
    cost: bool,
    chosen: tuple[str, ...] | None,
    columns: list[str] | None = None,
) -> tuple[list[str], list[list[str]]]:
    """
    The table's headings and rows, the Total row last, as the Usage Explorer
    shows them: the '--by' keys (a blank heading for none, the Total row
    alone), then the figure columns, 'columns' or those the table shows
    (_table_columns()); '--top''s remainder before the Total row.
    """
    statuses = tuple(s for s in STATUS_COLUMNS if chosen is None or s in chosen)
    if columns is None:
        columns = _table_columns(ctx, by, cost, chosen)
    whole = _total_group(groups, {})
    # A status counted alone is the total, headed by its name
    total_heading = statuses[0].capitalize() if len(statuses) == 1 else "Total"
    # Totalled by no key, the one group is the Total row alone, its label in
    # a column of its own, as the explorer shows it
    headers = [heading(key) for key in by] or [""]
    headers += [_column_heading(column, cost, total_heading) for column in columns]
    total_keys = ["Total"] + [""] * (len(by) - 1)
    rows = [
        [*group.keys.values(), *(_column_cell(c, group, whole, cost) for c in columns)]
        for group in (shown + ([rest] if rest is not None else []) if by else [])
    ]
    rows.append([*total_keys, *(_column_cell(c, whole, whole, cost) for c in columns)])
    return headers, rows


def write_usage_pdf(
    ctx: RunContext,
    path: str,
    document: dict,
    by: list[str],
    groups: list[UsageGroup],
    shown: list[UsageGroup],
    rest: UsageGroup | None,
    cost: bool,
    chosen: tuple[str, ...] | None,
    where: dict[str, list[str]],
    notes: list[str],
) -> int:
    """
    The report written to 'path' as the Usage Explorer's Save PDF Report
    writes it, its page count returned: the table's columns and rows, the
    tiles from the Total row of every column, the sort, the '--where'
    filters and the warnings, drawn by _write_pdf_file().
    """
    from yellowdog_cli.utils.usage_report_layout import report_content, sort_text

    headings, rows = table_cells(ctx, by, groups, shown, rest, cost, chosen)
    # With no Instances counted, no Total row: the report says there are none
    total = rows.pop() if groups else None
    if not groups:
        rows = []
    # Every column's Total, which the tiles read, shown or not
    every_column = [
        "instances",
        *_shown_statuses(document["statuses"]),
        "total",
        *(["cost"] if cost else []),
        "share",
    ]
    every_heading, every_row = table_cells(
        ctx, by, groups, shown, rest, cost, chosen, every_column
    )
    total_by_heading = dict(
        zip(every_heading[len(by) or 1 :], every_row[-1][len(by) or 1 :], strict=True)
    )
    statuses = tuple(document["statuses"])
    total_heading = statuses[0].capitalize() if len(statuses) == 1 else "Total"
    sort = sort_text(
        [
            (
                _column_heading(key, cost, total_heading)
                if key in USAGE_SORT_VALUE_KEYS
                else heading(key),
                key in USAGE_SORT_VALUE_KEYS,
                (key in USAGE_SORT_VALUE_KEYS) != bool(ctx.args.reverse),
            )
            for key in ctx.args.usage_sort or ("total",)
        ]
    )
    content = report_content(
        document,
        headings,
        len(by) or 1,
        rows,
        total,
        total_by_heading if groups else None,
        cost,
        notes,
        sort,
        where=_filter_text(where) if where else None,
    )
    return _write_pdf_file(path, content, bool(ctx.args.usage_pdf_landscape))


def _write_pdf_file(path: str, content: "ReportContent", landscape: bool) -> int:
    """
    The report drawn to 'path' with Qt, imported here alone, its page count
    returned; a file that cannot be written said by name.
    """
    from yellowdog_cli.utils.usage_pdf import write_pdf_headless

    # Opened here first, so a failure is the system's reason, which Qt's
    # writer does not give
    try:
        with open(path, "wb"):
            pass
    except OSError as error:
        raise OSError(
            f"Cannot write the PDF report '{path}': {error.strerror or error}"
        ) from error
    return write_pdf_headless(path, content, landscape)


def _check_pdf_directory(path: str) -> None:
    """
    Refuse a PDF file whose directory does not exist or cannot be written,
    before the report is fetched; nothing is created.
    """
    _check_directory(path, "the PDF report")


def _check_directory(path: str, what: str) -> None:
    """
    Refuse a file to write ('what' it holds) whose directory does not exist
    or cannot be written, before the report is fetched; nothing is created.
    """
    directory = os.path.dirname(os.path.abspath(path))
    if not os.path.isdir(directory):
        raise FileNotFoundError(
            f"Cannot write {what} '{path}': no directory '{directory}'"
        )
    if not os.access(directory, os.W_OK):
        raise PermissionError(
            f"Cannot write {what} '{path}': '{directory}' is not writable"
        )


def _table_columns(
    ctx: RunContext, by: list[str], cost: bool, statuses: tuple[str, ...] | None
) -> list[str]:
    """
    The figure columns shown: those '--columns' gives, in the order shown,
    else the default (usage_text.default_columns()).
    """
    given = ctx.args.usage_columns
    if given:
        return [column for column in FIGURE_COLUMNS if column in given]
    return default_columns(cost, statuses, "instance-id" in by)


def _column_heading(column: str, cost: bool, total_heading: str = "Total") -> str:
    """
    A figure column's heading in the table, as the Usage Explorer heads it.
    """
    if column == "instances":
        return "Instances"
    if column == "total":
        return f"{total_heading} (h:mm)"
    if column == "cost":
        return f"Est. cost ({COST_CURRENCY})"
    if column == "share":
        return share_heading(cost)
    return f"{column.capitalize()} (h:mm)"


def _column_cell(column: str, group: UsageGroup, whole: UsageGroup, cost: bool) -> str:
    """
    A group's cell in a figure column of the table.
    """
    if column == "instances":
        return f"{group.instances:,}"
    if column == "total":
        return duration_text(group.total_seconds)
    if column == "cost":
        return cost_text(group)
    if column == "share":
        return share_text_of(_share(group, whole, cost))
    return duration_text(group.seconds[column])


def _rows_text(shown: int, total: int) -> str:
    """
    The total line's row count: '872 rows', or where '--top' summed some in
    the '(n more)' row, how many are shown of them all, '5 of 872 rows'.
    """
    rows = counted(total, "row")
    return f"{shown:,} of {rows}" if shown < total else rows


def _unpriced_lines(costing: Costing | None) -> list[str]:
    """
    A warning for each instance type '--cost' had no price for, with its
    running time, the most first; beyond UNPRICED_TYPES_SHOWN, one line for
    the rest.
    """
    if costing is None:
        return []
    ordered = sorted(costing.unpriced.items(), key=lambda item: (-item[1], item[0]))
    shown, rest = ordered[:UNPRICED_TYPES_SHOWN], ordered[UNPRICED_TYPES_SHOWN:]
    lines = [
        f"No list price for {provider} {region} {instance_type} ({pricing}):"
        f" {duration_text(seconds)} running not costed"
        for (provider, region, instance_type, pricing), seconds in shown
    ]
    if rest:
        lines.append(
            f"No list price for {len(rest):,} more instance types:"
            f" {duration_text(sum(seconds for _, seconds in rest))} running not"
            " costed; '--json' lists them all"
        )
    return lines


def _nothing_counted(
    where: dict[str, list[str]], statuses: tuple[str, ...] | None = None
) -> str:
    if statuses:
        return (
            "No Instances in the window match the filters"
            if where
            else "No Instances in the window"
        ) + f" spent time {' or '.join(statuses)}"
    return (
        "No Instances in the window match the filters"
        if where
        else "No Instances ran in the window"
    )


def csv_rows(
    by: list[str],
    groups: list[UsageGroup],
    rest: UsageGroup | None,
    cost: bool,
    statuses: tuple[str, ...] = tuple(STATUS_COLUMNS),
    whole: UsageGroup | None = None,
    columns: tuple[str, ...] | None = None,
) -> list[list[str]]:
    """
    '--csv''s rows, the header first: the '--by' keys as '--json' names
    them, the Instances, each status counted's hours (in the order the
    Usage Explorer shows them; none for a status counted alone, which is the
    total) and the total as decimal hours,
    and with '--cost' the estimate, a partial one as the number alone and
    one with nothing priced empty, then the share; or, with '--columns',
    those columns alone; '--top''s remainder last.
    """
    if columns:
        figures = [column for column in FIGURE_COLUMNS if column in columns]
    else:
        figures = [
            "instances",
            *_shown_statuses(statuses),
            "total",
            *(["cost"] if cost else []),
            "share",
        ]
    header = [
        # A creator's ID beside its name, as under '--json', since creators
        # sharing a name are separate rows
        *(
            k
            for key in by
            for k in ((key, "creatorId") if key == "creator" else (key,))
        ),
        *(_csv_heading(figure, cost) for figure in figures),
    ]
    whole = whole or _total_group(groups + ([rest] if rest is not None else []), {})
    rows = [header]
    for group in groups + ([rest] if rest is not None else []):
        rows.append(
            [
                *(
                    v
                    for key, value in group.keys.items()
                    for v in (
                        (value, group.creator_id or "")
                        if key == "creator"
                        else (value,)
                    )
                ),
                *(_csv_cell(figure, group, whole, cost) for figure in figures),
            ]
        )
    return rows


def _csv_heading(figure: str, cost: bool) -> str:
    if figure == "instances":
        return "instances"
    if figure == "cost":
        return "estimated_cost"
    if figure == "share":
        return f"share_of_{'cost' if cost else 'time'}"
    return f"{figure}_hours"


def _csv_cell(figure: str, group: UsageGroup, whole: UsageGroup, cost: bool) -> str:
    """
    A group's CSV cell: the Instances, hours as decimal hours, the cost as a
    plain number (empty with nothing priced), the share as a fraction.
    """
    if figure == "instances":
        return str(group.instances)
    if figure == "cost":
        estimate = estimated_cost(group)
        return "" if estimate is None else str(round(estimate, 2))
    if figure == "share":
        return _share_cell(_share(group, whole, cost))
    seconds = group.total_seconds if figure == "total" else group.seconds[figure]
    return str(round(seconds / _SECONDS_PER_HOUR, 3))


def _shown_statuses(statuses: tuple[str, ...]) -> list[str]:
    """
    The statuses counted that have a column, in the order shown
    (SHOWN_STATUS_ORDER); none for one counted alone, which is the total.
    """
    if len(statuses) <= 1:
        return []
    return [status for status in SHOWN_STATUS_ORDER if status in statuses]


def _share(group: UsageGroup, whole: UsageGroup, cost: bool) -> float | None:
    """
    A group's share of every group's total: of the estimated cost with
    '--cost' (None where either has none), else of the time.
    """
    if not cost:
        return share_of(group.total_seconds, whole.total_seconds)
    part, total = estimated_cost(group), estimated_cost(whole)
    return share_of(part, total) if part is not None and total is not None else None


def _share_cell(share: float | None) -> str:
    return "" if share is None else str(share)


# The '--sort' keys other than the '--by' keys, each a group's value, the
# most first; None for a group without one (a cost with nothing priced),
# which sorted_groups() puts last
_SORT_VALUES: dict[str, Callable[[UsageGroup], float | None]] = {
    "instances": lambda group: group.instances,
    "running": lambda group: group.seconds["running"],
    "stopped": lambda group: group.seconds["stopped"],
    "total": lambda group: group.total_seconds,
    "cost": estimated_cost,
}


def sorted_groups(
    groups: list[UsageGroup], sort: tuple[str, ...], reverse: bool
) -> list[UsageGroup]:
    """
    The groups ordered by each '--sort' key in turn, the first the most
    significant: a '--by' key's value alphabetically, any other key the
    most first, '--reverse' inverting both. A group without a value for a
    key goes after those with one whichever the direction, and ties keep
    grouped_usage()'s order: one stable sort per key, from the least
    significant to the most.
    """
    ordered = list(groups)
    for name in reversed(sort):
        value = _sort_value(name)
        present = [group for group in ordered if value(group) is not None]
        present.sort(key=value, reverse=(name in _SORT_VALUES) != reverse)
        ordered = present + [group for group in ordered if value(group) is None]
    return ordered


def _sort_value(name: str) -> Callable[[UsageGroup], Any]:
    """
    A '--sort' key's value for a group: a '--by' key's value, or one of
    _SORT_VALUES.
    """
    return _SORT_VALUES.get(name) or (lambda group: group.keys[name])


def top_groups(
    groups: list[UsageGroup], top: int | None
) -> tuple[list[UsageGroup], UsageGroup | None]:
    """
    The first 'top' groups, and the rest summed into one group whose first
    key reads '(<n> more)' and whose others are blank; None for the rest
    when nothing is cut.
    """
    if not top or len(groups) <= top:
        return groups, None
    shown, cut = groups[:top], groups[top:]
    first, *others = cut[0].keys
    rest = _total_group(
        cut, {first: f"({len(cut):,} more)", **dict.fromkeys(others, "")}
    )
    return shown, rest


def _total_group(groups: list[UsageGroup], keys: dict[str, str]) -> UsageGroup:
    """
    The groups summed into one, holding these keys: the figures of the
    '--top' remainder, the total line and the document's 'total'.
    """
    total = UsageGroup(keys=keys)
    for group in groups:
        total.instances += group.instances
        for status, seconds in group.seconds.items():
            total.seconds[status] += seconds
        total.cost += group.cost
        total.priced_seconds += group.priced_seconds
        total.unpriced_seconds += group.unpriced_seconds
    return total


def _total_json(
    total: UsageGroup,
    count: int,
    costing: Costing | None,
    statuses: tuple[str, ...] = tuple(STATUS_COLUMNS),
) -> dict:
    """
    The document's 'total': every group, those '--top' cut included.
    """
    return {"groups": count, **_group_json(total, costing, total, statuses)}


def _more_json(
    rest: UsageGroup | None,
    count: int,
    costing: Costing | None,
    whole: UsageGroup,
    statuses: tuple[str, ...] = tuple(STATUS_COLUMNS),
) -> dict | None:
    """
    '--top''s remainder in the document: the groups cut and their sums.
    """
    if rest is None:
        return None
    summed = _group_json(rest, costing, whole, statuses)
    for key in rest.keys:
        summed.pop(key, None)
    summed.pop("creatorId", None)
    return {"groups": count, **summed}


def _costing(
    ctx: RunContext,
    report: Report,
    where: dict[str, list[str]],
    creators: CreatorNames | None,
    statuses: tuple[str, ...] | None = None,
) -> Costing:
    """
    The prices '--cost' needs, for the places the Instances counted ran in,
    with a warning for each place whose prices could not be read, whose
    Instances go unpriced, or one warning when the Application may not read
    cloud prices at all, or when no region's could be read.
    """
    places = counted_places(report, where, creators, statuses)
    kept: dict = {}
    missing = places
    if not ctx.args.usage_refresh:
        kept, missing = kept_prices(ctx, places)
    if kept_places := places - missing:
        print_info(
            f"Reusing list prices for {_regions_text(kept_places)} from the last"
            " 24 hours; '--refresh' fetches them again"
        )
    if missing:
        # The searches take a second or so each: say what the pause is
        print_info(f"Fetching list prices for {_regions_text(missing)}")
    found = list_prices(ctx, missing)
    found.prices.update(kept)
    if found.refused:
        print_warning(
            "This Application may not read cloud prices; no cost is estimated"
        )
    elif len(found.unreadable) > 1 and not found.prices:
        # Every region failing, as where Cloud Info is not offered to the
        # account: one warning, with the reason where they all share it
        reasons = {found.reasons.get(place, "") for place in found.unreadable}
        reason = reasons.pop() if len(reasons) == 1 else ""
        print_warning(
            f"Could not read the list prices in any of the"
            f" {len(found.unreadable)} regions"
            + (f" ({reason})" if reason else "")
            + "; no cost is estimated"
        )
    else:
        for provider, region in found.unreadable:
            print_warning(
                f"Could not read the list prices in {provider} {region}; its"
                " Instances are not costed"
            )
    return Costing(found.prices, found.unreadable, found.refused)


def _regions_text(places: set[tuple[str, str]]) -> str:
    """
    '2 regions (AWS eu-west-2, OCI uk-london-1)'.
    """
    names = ", ".join(f"{provider} {region}" for provider, region in sorted(places))
    return f"{counted(len(places), 'region')} ({names})"


def _parsed(flag: str, text: str) -> datetime:
    from dateparser import parse as date_parse

    parsed = date_parse(text, settings=_DATEPARSER_SETTINGS)  # type: ignore[arg-type]
    if parsed is None:
        raise ValueError(f"Unable to read {flag} '{text}' as a date and time")
    return parsed


def _iso(when: datetime) -> str:
    return when.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


def _shown(when: datetime) -> str:
    return when.astimezone(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")


def _shown_text(iso: str) -> str:
    """
    A time from the report ('2026-11-12T07:46:44.428279Z') as the summary
    shows it, or as it is if it cannot be read.
    """
    try:
        return _shown(report_time(iso))
    except ValueError:
        return iso


def _filter_text(where: dict[str, list[str]]) -> str:
    """
    The filters as the summary says them: 'provider=aws or azure, pricing=spot'.
    """
    return ", ".join(
        f"{key}={' or '.join(patterns)}" for key, patterns in where.items()
    )


def _unpriced_json(costing: Costing) -> dict:
    """
    The document's cost keys: the currency, and what had no price.
    """
    return {
        "currency": COST_CURRENCY,
        "pricesRefused": costing.refused,
        "unreadablePrices": [
            {"provider": provider, "region": region}
            for provider, region in costing.unreadable
        ],
        "unpriced": [
            {
                "provider": provider,
                "region": region,
                "instanceType": instance_type,
                "pricing": pricing,
                "runningHours": round(seconds / _SECONDS_PER_HOUR, 3),
            }
            for (provider, region, instance_type, pricing), seconds in sorted(
                costing.unpriced.items()
            )
        ],
    }


def share_of(part: float, whole: float) -> float | None:
    """
    A part's share of a whole, a fraction to four places; None of nothing.
    """
    return round(part / whole, 4) if whole else None


def _share_json(group: UsageGroup, whole: UsageGroup, cost: bool) -> dict:
    """
    A group's share of every group's total: of the time, and with '--cost'
    of the estimated cost (None where either has no estimate).
    """
    share: dict = {"hours": _share(group, whole, False)}
    if cost:
        share["cost"] = _share(group, whole, True)
    return share


def _group_json(
    group: UsageGroup,
    costing: Costing | None = None,
    whole: UsageGroup | None = None,
    statuses: tuple[str, ...] = tuple(STATUS_COLUMNS),
) -> dict:
    keys: dict = {}
    for key, value in group.keys.items():
        keys[key] = value
        if key == "creator":
            # The ID too, for a script to join on: the name is for reading
            keys["creatorId"] = group.creator_id
    return {
        **keys,
        "instances": group.instances,
        "hours": {
            **{
                status: round(group.seconds[status] / _SECONDS_PER_HOUR, 3)
                for status in statuses
            },
            "total": round(group.total_seconds / _SECONDS_PER_HOUR, 3),
        },
        # Exact: the report's seconds, which 'hours' rounds
        "seconds": {
            **{status: round(group.seconds[status]) for status in statuses},
            "total": round(group.total_seconds),
        },
        **(_cost_json(group) if costing is not None else {}),
        **(
            {"share": _share_json(group, whole, costing is not None)}
            if whole is not None
            else {}
        ),
    }


def _cost_json(group: UsageGroup) -> dict:
    cost = estimated_cost(group)
    return {
        "estimatedCost": None if cost is None else round(cost, 2),
        "unpricedRunningHours": round(group.unpriced_seconds / _SECONDS_PER_HOUR, 3),
    }


if __name__ == "__main__":
    main()
