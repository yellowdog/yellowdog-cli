"""
The Usage Explorer (commander/usage_explorer.py): its runner (a child process
per view, the latest request's result emitted, an older one dropped, Stop) and
its window, built directly. The child is replaced by a Python script, as
test_commander_commands.py does; for the window, one answering with a fixture
document chosen by the '--by' and '--where' it was given.
"""

import csv
import json
import os
import re
import sys
import time
from dataclasses import replace

import gui_harness
import pytest
import qt_guard

qt_guard.require_qt()

from PyQt6 import sip
from PyQt6.QtCore import (
    QDate,
    QItemSelectionModel,
    QObject,
    QPoint,
    QProcess,
    QRect,
    QSize,
    Qt,
)
from PyQt6.QtGui import QColor, QFont, QFontMetrics, QPalette
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import (
    QApplication,
    QMenu,
    QStyle,
    QStyleFactory,
    QStyleOptionHeader,
)

import yellowdog_cli.commander.usage_explorer as usage_explorer
from yellowdog_cli._version import __version__
from yellowdog_cli.commander import commander, usage_explorer
from yellowdog_cli.commander.branding import BRANDING_IMAGE_SIZE
from yellowdog_cli.commander.commander import YellowDogApp
from yellowdog_cli.commander.output_model import EXECUTING
from yellowdog_cli.commander.output_pane import (
    TABLE_OUTLINE_RGB_DARK,
    TABLE_OUTLINE_RGB_LIGHT,
)
from yellowdog_cli.commander.usage_breadcrumb import (
    CRUMB_LABEL_CHARS,
    CRUMB_MIN_CHARS,
)
from yellowdog_cli.commander.usage_explorer import (
    CRUMB_SEPARATOR,
    DARK_SEPARATOR_STYLE,
    EXPORTED_PDF_LOG,
    KEPT_FAILED_TOOLTIP,
    KEPT_SEPARATOR,
    NAMESPACE_BOX_CHARS,
    NOT_COSTED_NOTE,
    SETTING_EXPLORER_COST,
    SETTING_EXPLORER_EXPORT_TOTAL,
    SETTING_EXPLORER_FONT_SIZE,
    SETTING_EXPLORER_GEOMETRY,
    SETTING_EXPLORER_HIDDEN_COLUMNS,
    SETTING_EXPLORER_PRESET,
    TABLE_INDENT,
    RunResult,
    UsageExplorer,
    UsageRunner,
    grid_colour,
    namespace_of,
)
from yellowdog_cli.commander.usage_table import (
    DURATION_HEADING,
    HIDEABLE_COLUMNS,
    STATUS_COLUMNS,
    figure_heading,
)
from yellowdog_cli.commander.usage_views import (
    KEY_VALUE_SEPARATOR,
    USAGE_GROUP_KEYS,
    Level,
    Scope,
    StartView,
    heading,
    statuses_text,
    view_args,
)

TIMEOUT = 10.0


@pytest.fixture
def children(monkeypatch):
    """
    Each child runs the next script in 'scripts' (the last repeating), and
    what it would have been is recorded in 'started'.
    """

    class Children:
        def __init__(self) -> None:
            self.scripts: list[str] = []
            self.started: list[tuple[str, list[str]]] = []
            # (command, args) -> (stdout, stderr, exit code, seconds to wait);
            # used in place of 'scripts' where set
            self.answer = None

    holder = Children()

    def program(command, args):
        holder.started.append((command, args))
        if holder.answer is not None:
            out, err, code, delay = holder.answer(command, args)
            return sys.executable, [
                "-c",
                f"import sys, time; time.sleep({delay}); sys.stdout.write({out!r});"
                f" sys.stderr.write({err!r}); sys.exit({code})",
            ]
        index = min(len(holder.started), len(holder.scripts)) - 1
        return sys.executable, ["-c", holder.scripts[index]]

    monkeypatch.setattr(usage_explorer, "cli_program", program)
    return holder


PROGRESS_SCRIPT = """
import json, os, sys, time
def say(line):
    sys.stderr.write(line + "\\n")
    sys.stderr.flush()
    time.sleep(0.3)
say("yd-usage-progress: waiting")
say("yd-usage-progress: received 23400000")
sys.stderr.write("WARNING: kept\\n")
print(json.dumps({"asked": os.environ.get("YD_USAGE_PROGRESS_LINES")}))
"""


@pytest.fixture
def runner(qapp, tmp_path):
    parent = QObject()
    runner = UsageRunner(parent, lambda: str(tmp_path), lambda: ["--nf", "-q"])
    yield runner
    runner.stop_all()
    parent.deleteLater()


def wait_until(qapp, condition) -> None:
    deadline = time.monotonic() + TIMEOUT
    while not condition():
        assert time.monotonic() < deadline, "timed out"
        qapp.processEvents()
        time.sleep(0.01)


def collect(runner) -> list[RunResult]:
    results: list[RunResult] = []
    runner.finished.connect(results.append)
    return results


def test_a_run_emits_its_document(qapp, runner, children):
    children.scripts = ["print('{\"groups\": []}')"]
    results = collect(runner)
    request = runner.run(["--by", "namespace"])
    assert runner.running()
    wait_until(qapp, lambda: results)
    [result] = results
    assert (result.request, result.document, result.exit_code, result.error) == (
        request,
        {"groups": []},
        0,
        "",
    )
    assert result.arguments == ["--by", "namespace"]
    assert not runner.running()


def test_a_json_array_is_a_document(qapp, runner, children):
    children.scripts = ['print(\'["a", "b"]\')']
    results = collect(runner)
    runner.run([])
    wait_until(qapp, lambda: results)
    assert results[0].document == ["a", "b"]


def test_a_failure_carries_stderr_and_exit_code(qapp, runner, children):
    children.scripts = [
        "import sys; print('no permission', file=sys.stderr); sys.exit(5)"
    ]
    results = collect(runner)
    runner.run([])
    wait_until(qapp, lambda: results)
    [result] = results
    assert (result.document, result.exit_code, result.error) == (
        None,
        5,
        "no permission",
    )


def test_output_that_is_not_json_is_a_failure(qapp, runner, children):
    children.scripts = ["print('hello')"]
    results = collect(runner)
    runner.run([])
    wait_until(qapp, lambda: results)
    [result] = results
    assert result.document is None
    assert result.exit_code != 0
    assert result.error == "yd usage did not print a JSON document"


def test_another_command_is_named_in_its_error(qapp, tmp_path, children):
    children.scripts = ["print('x')"]
    parent = QObject()
    runner = UsageRunner(parent, lambda: str(tmp_path), list, command="yd list")
    results = collect(runner)
    runner.run([])
    wait_until(qapp, lambda: results)
    assert results[0].error == "yd list did not print a JSON document"
    runner.stop_all()


def test_an_older_result_is_dropped(qapp, runner, children):
    children.scripts = [
        "import time; time.sleep(0.5); print('{\"n\": 1}')",
        "print('{\"n\": 2}')",
    ]
    results = collect(runner)
    runner.run(["one"])
    second = runner.run(["two"])
    wait_until(qapp, lambda: results)
    # Give the older child time to finish; its result must not arrive
    end = time.monotonic() + 1.0
    while time.monotonic() < end:
        qapp.processEvents()
        time.sleep(0.01)
    [result] = results
    assert (result.request, result.document) == (second, {"n": 2})


def test_stop_ends_the_latest_run(qapp, runner, children):
    children.scripts = ["import time; time.sleep(30)"]
    results = collect(runner)
    runner.run([])
    runner.stop()
    wait_until(qapp, lambda: results)
    [result] = results
    assert (result.document, result.exit_code, result.error) == (None, -1, "Stopped")
    assert not runner.running()


def test_stop_all_kills_every_child_and_emits_nothing(qapp, runner, children):
    children.scripts = ["import time; time.sleep(30)"]
    results = collect(runner)
    runner.run([])
    runner.run([])
    runner.stop_all()
    end = time.monotonic() + 0.5
    while time.monotonic() < end:
        qapp.processEvents()
        time.sleep(0.01)
    assert results == []
    assert not runner.running()


def test_started_waiting_fires_after_the_delay(qapp, runner, children):
    children.scripts = ["import time; time.sleep(3); print('{}')"]
    results = collect(runner)
    waits: list[bool] = []
    runner.started_waiting.connect(lambda: waits.append(True))
    runner.run([])
    assert waits == []
    wait_until(qapp, lambda: waits)
    assert runner.running() and runner.elapsed_seconds() >= 0.25
    wait_until(qapp, lambda: results)


def test_a_quick_run_never_waits(qapp, runner, children):
    children.scripts = ["print('{}')"]
    runner.WAIT_DELAY_MS = 5000
    results = collect(runner)
    waits: list[bool] = []
    runner.started_waiting.connect(lambda: waits.append(True))
    runner.run([])
    wait_until(qapp, lambda: results)
    end = time.monotonic() + 0.5
    while time.monotonic() < end:
        qapp.processEvents()
        time.sleep(0.01)
    assert waits == []


def test_base_arguments_come_first(qapp, runner, children):
    children.scripts = ["print('{}')"]
    results = collect(runner)
    runner.run(["--by", "tag"])
    wait_until(qapp, lambda: results)
    assert children.started == [("yd usage", ["--nf", "-q", "--by", "tag"])]


def test_stderr_on_success_is_not_an_error(qapp, runner, children):
    children.scripts = [
        "import sys; print('a warning', file=sys.stderr); print('{\"a\": 1}')"
    ]
    results = collect(runner)
    runner.run([])
    wait_until(qapp, lambda: results)
    assert (results[0].document, results[0].exit_code, results[0].error) == (
        {"a": 1},
        0,
        "",
    )


def test_stderr_lines_on_success_are_carried_as_warnings(qapp, runner, children):
    children.scripts = [
        "import sys; print('WARNING : Could not read the Applications',"
        " file=sys.stderr); print('{\"a\": 1}')"
    ]
    results = collect(runner)
    runner.run([])
    wait_until(qapp, lambda: results)
    assert results[0].warnings == ["Could not read the Applications"]
    assert results[0].error == ""


def test_destroying_the_parent_mid_run_is_safe(qapp, tmp_path, children):
    children.scripts = ["import time; time.sleep(30)"]
    parent = QObject()
    runner = UsageRunner(parent, lambda: str(tmp_path), list)
    results = collect(runner)
    runner.run([])
    process = runner._runs[1].process
    wait_until(qapp, lambda: process.state() != process.ProcessState.NotRunning)
    sip.delete(parent)
    end = time.monotonic() + 0.6
    while time.monotonic() < end:
        qapp.processEvents()
        time.sleep(0.01)
    assert results == []
    assert sip.isdeleted(runner)


# The window ---------------------------------------------------------------

FROM_ISO = "2026-11-18T15:02:00Z"
UNTIL_ISO = "2026-11-25T15:02:00Z"
# The same window as a pinned view passes it (window_time())
FROM_TEXT = "2026-11-18 15:02 UTC"
UNTIL_TEXT = "2026-11-25 15:02 UTC"
BASE_ARGS = ["-c", "config.toml", "--nf", "-q", "--json"]
STATES = ("pending", "running", "stopping", "stopped", "terminating", "unknown")


def group(
    keys: dict,
    instances: int,
    running: float,
    stopped: float = 0.0,
    cost: float | None = None,
    unpriced: float = 0.0,
) -> dict:
    """
    A group as `yd usage --json` writes it, its times given in hours.
    """
    seconds = dict.fromkeys(STATES, 0.0)
    seconds.update(running=running * 3600, stopped=stopped * 3600)
    seconds["total"] = (running + stopped) * 3600
    return {
        **keys,
        "instances": instances,
        "hours": {key: value / 3600 for key, value in seconds.items()},
        "seconds": seconds,
        "estimatedCost": cost,
        "unpricedRunningHours": unpriced,
    }


def document(
    by: list[str],
    groups: list[dict],
    reused: bool = True,
    unpriced: tuple = (),
    where: dict | None = None,
) -> dict:
    """
    A `yd usage --cost --json` document over the groups, with their total.
    """
    total = group({}, sum(g["instances"] for g in groups), 0.0)
    for key in (*STATES, "total"):
        total["seconds"][key] = sum(g["seconds"][key] for g in groups)
    costs = [g["estimatedCost"] for g in groups if g["estimatedCost"] is not None]
    total["estimatedCost"] = round(sum(costs), 2) if costs else None
    total["unpricedRunningHours"] = sum(g["unpricedRunningHours"] for g in groups)
    total["groups"] = len(groups)
    # Each group's share of the total, as yd usage writes it
    for each in (*groups, total):
        each.setdefault(
            "share",
            {
                "hours": round(each["seconds"]["total"] / total["seconds"]["total"], 4)
                if total["seconds"]["total"]
                else None,
                "cost": round(each["estimatedCost"] / total["estimatedCost"], 4)
                if each["estimatedCost"] is not None and total["estimatedCost"]
                else None,
            },
        )
    return {
        "from": FROM_ISO,
        "until": UNTIL_ISO,
        "namespace": None,
        "namespaces": ["team-render", "team-sim"],
        "by": by,
        "where": where or {},
        "fetched": "2026-11-25T15:02:30Z",
        "reused": reused,
        "reportFile": "/tmp/report.zip",
        "groups": groups,
        "total": total,
        "currency": "USD",
        "unpriced": list(unpriced),
        "unreadablePrices": [],
        "pricesRefused": False,
    }


NAMESPACES = [
    {"id": "ydid:ns:1", "namespace": "team-render", "deletable": False},
    {"id": "ydid:ns:2", "namespace": "team-sim", "deletable": False},
]
UNPRICED = {
    "provider": "aws",
    "region": "eu-west-2",
    "instanceType": "g4dn.xlarge",
    "pricing": "spot",
    "runningHours": 0.7,
}


def value_of(args: list[str], option: str) -> str | None:
    return args[args.index(option) + 1] if option in args else None


def wheres(args: list[str]) -> list[str]:
    return [args[i + 1] for i, arg in enumerate(args) if arg == "--where"]


# Two reports kept, as yd usage --reports --json lists them (the first with
# the fractions of a second a window resolved at fetch time has)
KEPT = [
    {
        "from": "2026-10-01T00:00:00.559218Z",
        "until": "2026-11-01T00:00:00.601337Z",
        "namespace": "team-render",
        "namespaces": ["team-render"],
        "fetched": "2026-11-20T09:00:00Z",
        "lastUsed": "2026-11-24T09:00:00Z",
        "bytes": 12345,
        "reportFile": "/tmp/a/report.zip",
        "command": "yd usage --from 2026-10-01T00:00:00Z --until"
        " 2026-11-01T00:00:00Z -n team-render",
    },
    {
        "from": FROM_ISO,
        "until": UNTIL_ISO,
        "namespace": None,
        "namespaces": None,
        "fetched": "2026-11-25T15:02:30Z",
        "lastUsed": "2026-11-25T15:02:30Z",
        "bytes": 23456,
        "reportFile": "/tmp/b/report.zip",
        "command": f"yd usage --from {FROM_ISO} --until {UNTIL_ISO}",
    },
]


# The window of the report 'yd usage --import' imports in the fake CLI
IMPORTED_FROM = "2026-12-01T00:00:00Z"
IMPORTED_UNTIL = "2026-12-08T09:31:15.276Z"


def is_view(command: str, args: list[str]) -> bool:
    """
    Whether a child is a view's yd usage run, not the kept reports' listing.
    """
    return (
        command == "yd usage"
        and "--reports" not in args
        and "--csv" not in args
        and "--import" not in args
    )


# What the fake 'yd usage --csv' prints, a quoted comma and all
CSV_OUTPUT = 'namespace,instances\n"team,render",17\nteam-sim,3\n'


def usage_answer(command: str, args: list[str]):
    """
    The fake CLI: namespaces for 'yd list', else a document by '--by' and
    '--where'. A view of a window as typed fetches the report; one pinned to
    the report's own window reuses it.
    """
    if command == "yd list":
        return json.dumps(NAMESPACES), "", 0, 0
    if "--reports" in args:
        return json.dumps(KEPT), "", 0, 0
    if "--import" in args:
        imported = document([], [group({}, 20, 53.2, 12.0, 279.80, 0.7)], False)
        imported.update(
            {"from": IMPORTED_FROM, "until": IMPORTED_UNTIL, "imported": "file.zip"}
        )
        return json.dumps(imported), "", 0, 0
    if "--csv" in args:
        return CSV_OUTPUT, "WARNING: a note on stderr\n", 0, 0
    by = value_of(args, "--by") or "namespace"
    reused = value_of(args, "--from") == FROM_TEXT and "--refresh" not in args
    if by == "namespace":
        groups = [
            group({"namespace": "team-render"}, 17, 47.2, 12.0, 248.10, 0.7),
            group({"namespace": "team-sim"}, 3, 6.0, 0.0, 31.70),
        ]
        return json.dumps(document(["namespace"], groups, reused)), "", 0, 0
    if by == "cr" and "namespace==team-render" in wheres(args):
        groups = [
            group({"cr": "render-nightly"}, 14, 41.2, 0.0, 216.40, 0.7),
            group({"cr": "render-adhoc"}, 3, 6.0, 12.0, 31.70),
        ]
        body = document(["cr"], groups, reused, unpriced=(UNPRICED,))
        return json.dumps(body), "", 0, 0
    if by == "none":
        # Every Instance as one group
        groups = [group({}, 20, 53.2, 12.0, 279.80, 0.7)]
        return json.dumps(document([], groups, reused)), "", 0, 0
    keys = by.split(",")
    groups = [group(dict.fromkeys(keys, "x"), 1, 1.0, 0.0, 1.0)]
    return json.dumps(document(keys, groups, reused)), "", 0, 0


def usage_args(children) -> list[str]:
    """
    The view's own arguments of the latest 'yd usage' child.
    """
    [args] = [a for c, a in children.started if is_view(c, a)][-1:]
    assert args[: len(BASE_ARGS)] == BASE_ARGS
    return args[len(BASE_ARGS) :]


def fetch(explorer) -> None:
    """
    Click Fetch Report, which is up, and let the run finish.
    """
    assert explorer._fetch_overlay.isVisible()
    explorer._fetch.click()
    settle(explorer)
    assert not explorer._fetch_overlay.isVisible()


def settle(explorer) -> None:
    wait_for(
        lambda: (
            not any(
                runner.running()
                for runner in (
                    explorer._runner,
                    explorer._namespace_runner,
                    explorer._reports_runner,
                    explorer._csv_runner,
                    explorer._import_runner,
                )
            )
        )
    )


def wait_for(condition, timeout: float = TIMEOUT) -> None:
    deadline = time.monotonic() + timeout
    while not condition():
        assert time.monotonic() < deadline, "timed out"
        QApplication.processEvents()
        time.sleep(0.01)


def cells(explorer, row: int) -> list[str]:
    model = explorer._model
    return [
        model.data(model.index(row, column)) for column in range(model.columnCount())
    ]


def column_of(explorer, name: str) -> int:
    """
    The column headed name, a time column's by its name alone ('Running' for
    'Running (h:mm)').
    """
    model = explorer._model
    headings = [model.heading(c) for c in range(model.columnCount())]
    return next(
        c
        for c, h in enumerate(headings)
        if h in (name, DURATION_HEADING.format(heading=name))
    )


def click_heading(explorer, name: str, shift: bool = False) -> None:
    header = explorer._table.horizontalHeader()
    column = column_of(explorer, name)
    x = header.sectionViewportPosition(column) + header.sectionSize(column) // 2
    QTest.mouseClick(
        header.viewport(),
        Qt.MouseButton.LeftButton,
        Qt.KeyboardModifier.ShiftModifier if shift else Qt.KeyboardModifier.NoModifier,
        QPoint(x, header.height() // 2),
    )


def double_click_row(explorer, row: int) -> None:
    table = explorer._table
    rect = table.visualRect(explorer._model.index(row, 0))
    QTest.mouseClick(table.viewport(), Qt.MouseButton.LeftButton, pos=rect.center())
    QTest.mouseDClick(table.viewport(), Qt.MouseButton.LeftButton, pos=rect.center())


@pytest.fixture
def explorer(qapp, children, tmp_path):
    children.answer = usage_answer
    logged: list[str] = []
    window = UsageExplorer(
        "Usage Explorer — config.toml",
        lambda: str(tmp_path),
        lambda: list(BASE_ARGS),
        QFont(),
        False,
    )
    window.logged.connect(logged.append)
    window.log_lines = logged  # type: ignore[attr-defined]
    window.resize(1000, 640)
    window.show()
    settle(window)
    fetch(window)
    yield window
    if not sip.isdeleted(window):
        window.shut_down()
    QApplication.processEvents()


def test_the_top_level_shows_namespaces_and_the_total(explorer, children):
    assert explorer.isVisible() and not explorer.isModal()
    assert explorer.windowTitle() == "Usage Explorer — config.toml"
    assert children.started[0] == ("yd list", [*BASE_ARGS, "namespaces"])
    assert usage_args(children) == [
        "--from",
        "7 days ago",
        "--until",
        "now",
        "--by",
        "namespace",
        "--top",
        "500",
        "--cost",
    ]
    assert explorer._model.rowCount() == 3
    assert cells(explorer, 0)[:4] == ["team-render", "17", "47:12", "12:00"]
    by_heading = dict(zip(headings_shown(explorer), cells(explorer, 0)))
    assert by_heading["Total (h:mm)"] == "59:12"
    assert by_heading["Est. cost (USD)"] == "248.10+"
    assert cells(explorer, 1)[0] == "team-sim"
    assert cells(explorer, 2)[:2] == ["Total", "20"]
    assert all(
        explorer._model.data(
            explorer._model.index(2, column), Qt.ItemDataRole.FontRole
        ).bold()
        for column in range(explorer._model.columnCount())
    )
    assert (
        explorer._model.data(explorer._model.index(0, 0), Qt.ItemDataRole.FontRole)
        is None
    )
    combo = explorer._namespace
    assert [combo.itemText(i) for i in range(combo.count())] == [
        "All namespaces",
        "team-render",
        "team-sim",
    ]
    assert explorer.breadcrumb_text() == "All"
    # The status columns are hidden until asked for
    table = explorer._table
    assert table.isColumnHidden(column_of(explorer, "Pending"))
    assert not table.isColumnHidden(column_of(explorer, "Running"))
    cost = column_of(explorer, "Est. cost (USD)")
    assert explorer._model.headerData(
        cost, Qt.Orientation.Horizontal, Qt.ItemDataRole.ToolTipRole
    ) == (
        "today's Linux list prices, not those when the Instances ran; spot"
        " Instances at the region's mean spot price; no discounts, savings"
        " plans, licences or disks; running time only"
    )


def test_double_clicking_a_row_drills_and_pins_the_window(explorer, children):
    double_click_row(explorer, 0)
    settle(explorer)
    args = usage_args(children)
    assert value_of(args, "--from") == FROM_TEXT
    assert value_of(args, "--until") == UNTIL_TEXT
    assert wheres(args) == ["namespace==team-render"]
    assert value_of(args, "--by") == "cr"
    assert explorer.breadcrumb_text() == f"All{CRUMB_SEPARATOR}team-render"
    assert cells(explorer, 0)[0] == "render-nightly"
    # The Total row is no group, and drills nowhere
    started = len(children.started)
    double_click_row(explorer, 2)
    QApplication.processEvents()
    assert len(children.started) == started


def test_the_breadcrumb_steps_back_to_the_same_view(explorer, children):
    click_heading(explorer, "Running")
    settle(explorer)
    double_click_row(explorer, 0)
    settle(explorer)
    assert explorer.breadcrumb_text() == f"All{CRUMB_SEPARATOR}team-render"
    assert explorer._back.isEnabled()
    explorer._breadcrumb.buttons[0].click()
    settle(explorer)
    args = usage_args(children)
    assert wheres(args) == []
    assert value_of(args, "--by") == "namespace"
    assert value_of(args, "--sort") == "running"
    assert explorer.breadcrumb_text() == "All"
    assert not explorer._back.isEnabled()
    assert cells(explorer, 0)[0] == "team-render"


def test_a_column_heading_sorts_through_the_cli(explorer, children):
    click_heading(explorer, "Running")
    settle(explorer)
    args = usage_args(children)
    assert value_of(args, "--sort") == "running" and "--reverse" not in args
    click_heading(explorer, "Running")
    settle(explorer)
    args = usage_args(children)
    assert value_of(args, "--sort") == "running" and "--reverse" in args
    click_heading(explorer, "Namespace")
    settle(explorer)
    args = usage_args(children)
    assert value_of(args, "--sort") == "namespace" and "--reverse" not in args
    # A status column is not one the CLI sorts by
    explorer._show_column("pending", True)
    started = len(children.started)
    click_heading(explorer, "Pending")
    QApplication.processEvents()
    assert len(children.started) == started


def test_changing_the_window_resets_the_breadcrumb(explorer, children):
    double_click_row(explorer, 0)
    settle(explorer)
    started = len(children.started)
    explorer._preset.setCurrentText("Last 30 days")
    QApplication.processEvents()
    # Nothing runs until Fetch Report
    assert len(children.started) == started
    assert explorer.breadcrumb_text() == f"All{CRUMB_SEPARATOR}team-render"
    fetch(explorer)
    args = usage_args(children)
    assert args[:4] == ["--from", "30 days ago", "--until", "now"]
    assert wheres(args) == [] and "--refresh" not in args
    assert explorer.breadcrumb_text() == "All"
    # Typing a window makes it Custom, awaiting Fetch Report once typed
    explorer._from.setFocus()
    explorer._from.selectAll()
    QTest.keyClicks(explorer._from, "2 days ago")
    assert explorer._preset.currentText() == "Custom"
    explorer._from.editingFinished.emit()
    fetch(explorer)
    assert usage_args(children)[:2] == ["--from", "2 days ago"]
    # Choosing a namespace awaits it too, with no report kept covering it
    explorer._kept_items = []
    explorer._namespace.setCurrentText("team-sim")
    explorer._namespace.activated.emit(2)
    fetch(explorer)
    assert value_of(usage_args(children), "-n") == "team-sim"


def test_controls_put_back_to_the_report_shown_need_no_fetch(explorer, children):
    started = len(children.started)
    explorer._preset.setCurrentText("Last 30 days")
    QApplication.processEvents()
    assert explorer._fetch_overlay.isVisible()
    explorer._preset.setCurrentText("Last 7 days")
    QApplication.processEvents()
    assert not explorer._fetch_overlay.isVisible()
    assert len(children.started) == started
    # The view actions work again on the report shown
    double_click_row(explorer, 0)
    settle(explorer)
    assert wheres(usage_args(children)) == ["namespace==team-render"]


def test_cmd_r_fetches_a_report_awaited(explorer, children):
    explorer._preset.setCurrentText("Last 30 days")
    QApplication.processEvents()
    QTest.keyClick(explorer._table, Qt.Key.Key_R, Qt.KeyboardModifier.ControlModifier)
    settle(explorer)
    assert not explorer._fetch_overlay.isVisible()
    assert usage_args(children)[:2] == ["--from", "30 days ago"]


def test_fetch_report_is_the_default_button_that_return_presses(explorer, children):
    assert explorer._fetch.isDefault()
    explorer._from.setFocus()
    explorer._from.selectAll()
    QTest.keyClicks(explorer._from, "2 days ago")
    # The one Return ends the typing, which awaits Fetch Report, and presses it
    QTest.keyClick(explorer._from, Qt.Key.Key_Return)
    settle(explorer)
    assert not explorer._fetch_overlay.isVisible()
    assert usage_args(children)[:2] == ["--from", "2 days ago"]


def test_return_in_the_table_fetches_a_report_awaited(explorer, children):
    explorer._preset.setCurrentText("Last 30 days")
    QApplication.processEvents()
    assert explorer._fetch_overlay.isVisible()
    QTest.keyClick(explorer._table, Qt.Key.Key_Return)
    settle(explorer)
    assert not explorer._fetch_overlay.isVisible()
    assert usage_args(children)[:2] == ["--from", "30 days ago"]
    assert wheres(usage_args(children)) == []


def test_return_fetches_nothing_while_no_report_awaits(explorer, children):
    started = len(children.started)
    QTest.keyClick(explorer._from, Qt.Key.Key_Return)
    settle(explorer)
    assert len(children.started) == started


def test_an_empty_report_shows_an_empty_table(explorer, children):
    children.answer = lambda c, a: (json.dumps(document(["namespace"], [])), "", 0, 0)
    explorer._refresh.click()
    settle(explorer)
    assert explorer._model.rowCount() == 0
    assert "No Instances in this window" in explorer._notes.text()


def test_a_failed_run_keeps_the_previous_view(explorer, children):
    double_click_row(explorer, 0)
    settle(explorer)
    before = [cells(explorer, row) for row in range(explorer._model.rowCount())]
    children.answer = lambda c, a: (
        "",
        "ERROR : This Application may not read usage in 'team-render'\nmore\n",
        5,
        0,
    )
    click_heading(explorer, "Total")
    settle(explorer)
    assert [cells(explorer, row) for row in range(explorer._model.rowCount())] == (
        before
    )
    assert explorer.breadcrumb_text() == f"All{CRUMB_SEPARATOR}team-render"
    notes = explorer._notes.text()
    assert "This Application may not read usage in 'team-render'" in notes
    assert "This Application may not read usage there" in notes
    assert "ERROR" not in notes
    # Both lines are seen, the strip given the height they need
    end = time.monotonic() + 0.3
    while time.monotonic() < end:
        QApplication.processEvents()
        time.sleep(0.01)
    notes_view = explorer._notes
    assert notes_view.height() >= notes_view.document().size().height()
    assert explorer.log_lines[-1] == (
        "yd usage failed (exit 5): This Application may not read usage in 'team-render'"
    )
    # Exit code 8's meaning, and a usage error's message alone
    children.answer = lambda c, a: ("", "ERROR : Timed out\n", 8, 0)
    explorer._rerun()
    settle(explorer)
    assert (
        "a larger requestTimeout in [common] gives it longer" in explorer._notes.text()
    )
    children.answer = lambda c, a: ("", "ERROR : bad --from\n", 2, 0)
    explorer._rerun()
    settle(explorer)
    assert explorer._notes.text() == "bad --from"


def test_a_long_error_wraps_to_the_window(explorer, children):
    url = "https://api.example.com/api/" + "x" * 300 + "/namespaces/"
    children.answer = lambda c, a: (
        "",
        f"ERROR : 404 Client Error: Not Found for url: {url} Response Body:\n",
        6,
        0,
    )
    minimum = explorer.minimumSizeHint().width()
    one_line = explorer._notes.fontMetrics().lineSpacing()
    click_heading(explorer, "Total")
    settle(explorer)
    notes = explorer._notes
    assert url in notes.text()
    QApplication.processEvents()
    # Wrapped over several lines, the URL broken, within the window
    assert notes.height() > 3 * one_line
    assert notes.height() >= notes.document().size().height()
    assert notes.width() <= explorer.width()
    assert explorer.minimumSizeHint().width() == minimum
    # Wider, it takes fewer lines
    narrow = notes.height()
    explorer.resize(explorer.width() + 400, explorer.height())
    QApplication.processEvents()
    assert notes.height() < narrow


def test_cost_notes_and_partial_costs(explorer, children):
    double_click_row(explorer, 0)
    settle(explorer)
    cost = column_of(explorer, "Est. cost (USD)")
    assert cells(explorer, 0)[cost] == "216.40+"
    assert cells(explorer, 1)[cost] == "31.70"
    assert cells(explorer, 2)[cost] == "248.10+"
    assert "1 instance type had no list price (0:42 running)" in explorer._notes.text()
    assert explorer._details_button.isVisible()
    assert not explorer._details.isVisible()
    explorer._details_button.click()
    assert explorer._details.isVisible()
    assert "aws eu-west-2 g4dn.xlarge (spot): 0:42 running" in explorer._details.text()


def test_the_command_line_is_the_views_and_can_be_copied(explorer, children, qapp):
    started = [a for c, a in children.started if is_view(c, a)][-1]
    # Quoted for this platform's shell: double quotes on Windows
    quote = '"' if sys.platform == "win32" else "'"
    assert explorer._command_line.text() == (
        f"yd usage -c config.toml --from {quote}7 days ago{quote} --until now"
        " --by namespace --cost"
    )
    assert explorer._command_line.isReadOnly()
    assert started == BASE_ARGS + usage_args(children)
    explorer._copy_command.click()
    assert qapp.clipboard().text() == explorer._command_line.text()
    double_click_row(explorer, 0)
    settle(explorer)
    assert "--where namespace==team-render" in explorer._command_line.text()
    assert FROM_TEXT in explorer._command_line.text()


def test_every_view_is_logged_as_executed_and_a_fetch_too(explorer, children, tmp_path):
    # Quoted for this platform's shell: double quotes on Windows
    quote = '"' if sys.platform == "win32" else "'"
    line = (
        "yd usage -c config.toml"
        f" --from {quote}7 days ago{quote} --until now --by namespace --cost"
    )
    # The namespace and kept-report listings are not views: not logged
    # As Commander logs its own commands
    assert explorer.log_lines == [
        f"Executing: '{line}' in directory '{tmp_path}'",
        f"Fetched the usage report: {line}",
    ]
    assert "fetched" in explorer._report.text()
    double_click_row(explorer, 0)
    settle(explorer)
    # A regrouping of the report fetched: executed, nothing fetched
    assert len(explorer.log_lines) == 3
    assert "--where namespace==team-render" in explorer.log_lines[-1]
    assert explorer.log_lines[-1] == (
        f"Executing: '{explorer._command_line.text()}' in directory '{tmp_path}'"
    )
    assert "reused" in explorer._report.text()
    assert "2026-11-18 15:02 → 2026-11-25 15:02 UTC" in explorer._report.text()


def test_preferences_are_remembered(
    explorer, children, commander_dialog_settings, monkeypatch
):
    explorer._preset.setCurrentText("Last 30 days")
    fetch(explorer)
    explorer._cost.click()
    settle(explorer)
    explorer._show_column("pending", True)
    explorer._show_column("unknown", True)
    explorer._show_column("unknown", False)
    explorer.close()
    QApplication.processEvents()
    settings = commander_dialog_settings
    assert settings.value(SETTING_EXPLORER_PRESET) == "Last 30 days"
    assert settings.value(SETTING_EXPLORER_COST, type=bool) is False
    saved = settings.value(SETTING_EXPLORER_GEOMETRY)
    assert saved is not None
    # What is handed back to restoreGeometry(), not the size it gives: Qt
    # holds a restored window to its screen and its own minimum, which on
    # Windows is close to the test machine's screen width
    restored: list = []
    monkeypatch.setattr(
        UsageExplorer,
        "restoreGeometry",
        lambda self, geometry: restored.append(geometry) or True,
    )
    again = UsageExplorer(
        "Usage Explorer — config.toml",
        lambda: ".",
        lambda: list(BASE_ARGS),
        QFont(),
        False,
    )
    again.show()
    settle(again)
    try:
        fetch(again)
        assert again._preset.currentText() == "Last 30 days"
        assert (again._from.text(), again._until.text()) == ("30 days ago", "now")
        assert not again._cost.isChecked()
        assert "--cost" not in usage_args(children)
        assert not again._table.isColumnHidden(column_of(again, "Pending"))
        assert again._table.isColumnHidden(column_of(again, "Unknown"))
        assert restored == [saved]
    finally:
        again.shut_down()


def test_custom_dates_are_not_remembered(explorer, commander_dialog_settings):
    explorer._from.setText("2 days ago")
    explorer._from.textEdited.emit("2 days ago")
    explorer.close()
    assert commander_dialog_settings.value(SETTING_EXPLORER_PRESET) in (
        None,
        "Last 7 days",
    )


def tick(explorer, *keys: str) -> None:
    """
    Tick or untick keys in Total by's menu, then close it, which applies them.
    """
    menu = explorer._total_by.menu()
    for key in keys:
        [action] = [a for a in menu.actions() if a.text() == heading(key)]
        action.trigger()
    menu.aboutToHide.emit()


def ticked(explorer) -> list[str]:
    return [a.text() for a in explorer._total_by.menu().actions() if a.isChecked()]


def test_total_by_adds_and_removes_keys_and_keeps_the_filter(explorer, children):
    double_click_row(explorer, 0)
    settle(explorer)
    assert ticked(explorer) == [heading("cr")]
    tick(explorer, "region")
    settle(explorer)
    args = usage_args(children)
    assert value_of(args, "--by") == "cr,region"
    assert wheres(args) == ["namespace==team-render"]
    assert explorer.breadcrumb_text() == f"All{CRUMB_SEPARATOR}team-render"
    assert [
        explorer._model.headerData(c, Qt.Orientation.Horizontal) for c in (0, 1)
    ] == [heading("cr"), "Region"]
    assert explorer._total_by.text() == f"{heading('cr')}, Region"
    tick(explorer, "cr")
    settle(explorer)
    assert value_of(usage_args(children), "--by") == "region"
    assert explorer._model.headerData(0, Qt.Orientation.Horizontal) == "Region"
    # The last key unticked totals by nothing
    tick(explorer, "region")
    settle(explorer)
    assert value_of(usage_args(children), "--by") == "none"
    assert wheres(usage_args(children)) == ["namespace==team-render"]
    assert ticked(explorer) == []


def test_instance_id_combines_with_the_keys_ticked(explorer, children):
    double_click_row(explorer, 0)
    settle(explorer)
    tick(explorer, "instance-id")
    settle(explorer)
    # Exactly the keys ticked: nothing added unseen
    assert value_of(usage_args(children), "--by") == "cr,instance-id"
    assert sorted(ticked(explorer)) == sorted([heading("cr"), heading("instance-id")])
    # A sort by a key still ticked survives another key ticked
    tick(explorer, "region")
    settle(explorer)
    click_heading(explorer, "Region")
    settle(explorer)
    assert value_of(usage_args(children), "--sort") == "region"
    tick(explorer, "tag")
    settle(explorer)
    args = usage_args(children)
    assert value_of(args, "--sort") == "region"
    assert value_of(args, "--by") == "cr,instance-id,region,tag"


def shown_heading(explorer, name: str, role=Qt.ItemDataRole.DisplayRole):
    return explorer._model.headerData(
        column_of(explorer, name), Qt.Orientation.Horizontal, role
    )


def test_shift_click_adds_a_column_as_the_next_sort_key(explorer, children):
    double_click_row(explorer, 0)
    settle(explorer)
    click_heading(explorer, heading("cr"))
    settle(explorer)
    click_heading(explorer, "Running", shift=True)
    settle(explorer)
    args = usage_args(children)
    assert value_of(args, "--sort") == "cr,running" and "--reverse" not in args
    # The first key has the arrow, the next its number and a tooltip
    header = explorer._table.horizontalHeader()
    assert header.sortIndicatorSection() == column_of(explorer, heading("cr"))
    assert shown_heading(explorer, "Running").endswith(" ²")
    assert shown_heading(explorer, "Running", Qt.ItemDataRole.ToolTipRole) == (
        "Sorted second, most first"
    )
    assert shown_heading(explorer, heading("cr")) == heading("cr")
    # The command line shows the sort; an export's headings carry no number
    assert "--sort cr,running" in explorer._command_line.text()
    assert (
        "Running (h:mm)"
        in explorer._model.text_rows(list(range(explorer._model.columnCount())))[0]
    )


def test_shift_click_on_a_sort_key_drops_it(explorer, children):
    click_heading(explorer, "Namespace")
    settle(explorer)
    click_heading(explorer, "Running", shift=True)
    settle(explorer)
    click_heading(explorer, "Running", shift=True)
    settle(explorer)
    assert value_of(usage_args(children), "--sort") == "namespace"
    assert not shown_heading(explorer, "Running").endswith(" ²")


def test_shift_click_with_the_default_sort_adds_after_total(explorer, children):
    click_heading(explorer, "Namespace", shift=True)
    settle(explorer)
    assert value_of(usage_args(children), "--sort") == "total,namespace"


def test_clicking_the_first_key_reverses_every_key(explorer, children):
    click_heading(explorer, "Namespace")
    settle(explorer)
    click_heading(explorer, "Running", shift=True)
    settle(explorer)
    click_heading(explorer, "Namespace")
    settle(explorer)
    args = usage_args(children)
    assert value_of(args, "--sort") == "namespace,running" and "--reverse" in args
    assert shown_heading(explorer, "Running", Qt.ItemDataRole.ToolTipRole) == (
        "Sorted second, least first"
    )
    # Any other column, clicked alone, is the one sort
    click_heading(explorer, "Running")
    settle(explorer)
    args = usage_args(children)
    assert value_of(args, "--sort") == "running" and "--reverse" not in args


def test_a_key_no_longer_totalled_by_leaves_the_sort(explorer, children):
    double_click_row(explorer, 0)
    settle(explorer)
    tick(explorer, "region")
    settle(explorer)
    click_heading(explorer, "Region")
    settle(explorer)
    click_heading(explorer, heading("cr"), shift=True)
    settle(explorer)
    assert value_of(usage_args(children), "--sort") == "region,cr"
    tick(explorer, "region")
    settle(explorer)
    assert value_of(usage_args(children), "--sort") == "cr"


def test_the_pdf_states_several_sort_keys(explorer, children, tmp_path, monkeypatch):
    made = []
    real = usage_explorer.report_content

    def spy(*args, **kwargs):
        made.append(real(*args, **kwargs))
        return made[-1]

    monkeypatch.setattr(usage_explorer, "report_content", spy)
    monkeypatch.setattr(usage_explorer, "write_pdf", lambda *args, **kwargs: 1)
    click_heading(explorer, "Namespace")
    settle(explorer)
    click_heading(explorer, "Running", shift=True)
    settle(explorer)
    export_pdf_to(explorer, tmp_path / "usage.pdf", monkeypatch)
    assert (
        made[-1]
        .scope_lines[1]
        .endswith("sorted by Namespace, A to Z, then Running (h:mm), most first")
    )


def cut_document(top: bool) -> dict:
    """
    Three namespaces: with '--top', two of them and the third summed in
    'more', as yd usage --top 2 writes it.
    """
    groups = [
        group({"namespace": f"team-{n}"}, 3 - n, 3.0 - n, 0.0, 10.0 - n)
        for n in range(3)
    ]
    body = document(["namespace"], groups)
    if top:
        body["groups"] = groups[:2]
        more = group({}, 1, 1.0, 0.0, 8.0)
        body["more"] = {"groups": 1, **more}
    return body


def test_rows_past_the_first_are_summed_and_can_all_be_shown(explorer, children):
    children.answer = lambda c, a: (
        (json.dumps(NAMESPACES), "", 0, 0)
        if c == "yd list"
        else (json.dumps(KEPT), "", 0, 0)
        if "--reports" in a
        else (json.dumps(cut_document("--top" in a)), "", 0, 0)
    )
    explorer._refresh.click()
    settle(explorer)
    model = explorer._model
    # Two rows, the rest summed, then the Total
    assert model.rowCount() == 4
    assert cells(explorer, 2)[:2] == ["(1 more)", "1"]
    assert model.data(model.index(2, 0), Qt.ItemDataRole.FontRole).italic()
    assert cells(explorer, 3)[0] == "Total"
    assert explorer._row_count.text() == "2 of 3 rows"
    assert "rows" not in explorer._notes.text()
    # The summed row is no group to drill into
    started = len(children.started)
    double_click_row(explorer, 2)
    QApplication.processEvents()
    assert len(children.started) == started
    assert explorer._show_all.isVisible()
    explorer._show_all.click()
    settle(explorer)
    assert "--top" not in usage_args(children)
    assert model.rowCount() == 4
    assert cells(explorer, 2)[0] == "team-2"
    assert not explorer._show_all.isVisible()
    assert explorer._row_count.text() == "3 rows"


def row_menu(explorer, row: int, column: int = 0) -> dict:
    """
    The right-click menu of a cell, by its actions' texts.
    """
    menu = explorer._row_menu(explorer._model.index(row, column))
    return {a.text(): a for a in menu.actions() if not a.isSeparator()}


def test_a_rows_menu_drills_into_it(explorer, children):
    menu = row_menu(explorer, 0)
    assert list(menu)[:3] == [
        "Drill Into 'team-render'",
        "Copy 'team-render'",
        "Copy Selected Cells",
    ]
    menu["Drill Into 'team-render'"].trigger()
    settle(explorer)
    assert wheres(usage_args(children)) == ["namespace==team-render"]


def test_a_right_click_on_a_row_opens_its_menu(explorer):
    rect = explorer._table.visualRect(explorer._model.index(0, 0))
    explorer._table.customContextMenuRequested.emit(rect.center())
    menu = QApplication.activePopupWidget()
    try:
        assert isinstance(menu, QMenu)
        assert menu.actions()[0].text() == "Drill Into 'team-render'"
    finally:
        if menu is not None:
            menu.close()


def test_the_total_and_summed_rows_offer_no_drill(explorer):
    total = explorer._model.rowCount() - 1
    menu = row_menu(explorer, total)
    assert not any(text.startswith("Drill Into") for text in menu)
    assert "Copy 'Total'" in menu


def test_a_rows_menu_copies_the_cell_and_the_selection(explorer, qapp):
    row_menu(explorer, 0, 1)["Copy '17'"].trigger()
    assert qapp.clipboard().text() == "17"
    explorer._table.selectAll()
    row_menu(explorer, 0)["Copy Selected Cells"].trigger()
    assert qapp.clipboard().text().startswith("Namespace\tInstances\t")


def test_copied_headings_carry_no_sort_mark(explorer, children, qapp):
    click_heading(explorer, "Namespace")
    settle(explorer)
    click_heading(explorer, "Running", shift=True)
    settle(explorer)
    explorer._table.selectAll()
    explorer._copy_cells()
    assert "\tRunning (h:mm)\t" in qapp.clipboard().text().splitlines()[0]


def test_a_key_of_several_filters_to_its_value(explorer, children):
    tick(explorer, "region")
    settle(explorer)
    menu = row_menu(explorer, 0, 1)
    menu["Filter to 'x'"].trigger()
    settle(explorer)
    args = usage_args(children)
    assert value_of(args, "--by") == "namespace" and wheres(args) == ["region==x"]
    assert explorer.breadcrumb_text().endswith("x")
    # A key alone is drilled into instead
    assert not any(t.startswith("Filter to") for t in row_menu(explorer, 0, 0))


def test_rows_say_they_can_be_drilled_into(explorer):
    model = explorer._model
    tooltip = model.data(model.index(0, 0), Qt.ItemDataRole.ToolTipRole)
    assert tooltip == (
        f"Double-click to show it by {heading('cr')}; right-click for more"
    )
    total = model.rowCount() - 1
    assert model.data(model.index(total, 0), Qt.ItemDataRole.ToolTipRole) is None


def test_a_yellowdog_id_can_be_shown_in_commander(qapp, children, tmp_path):
    ydid = "ydid:compreq:000000:AAAAAA:00000000-0000-0000-0000-000000000001"
    children.answer = lambda c, a: (
        (json.dumps(NAMESPACES), "", 0, 0)
        if c == "yd list"
        else (json.dumps(KEPT), "", 0, 0)
        if "--reports" in a
        else (
            json.dumps(document(["cr-id"], [group({"cr-id": ydid}, 1, 1.0)])),
            "",
            0,
            0,
        )
    )
    shown: list[str] = []
    window = UsageExplorer(
        "Usage Explorer",
        lambda: str(tmp_path),
        lambda: list(BASE_ARGS),
        QFont(),
        False,
        show_ydid=shown.append,
    )
    try:
        window.show()
        settle(window)
        fetch(window)
        menu = row_menu(window, 0)
        [text] = [t for t in menu if t.endswith("in Commander")]
        menu[text].trigger()
        assert shown == [ydid]
    finally:
        window.shut_down()
        QApplication.processEvents()


def test_without_commander_no_show_is_offered(explorer):
    assert not any(t.endswith("in Commander") for t in row_menu(explorer, 0))


def find(explorer, text: str) -> None:
    explorer._find.clear()
    QTest.keyClicks(explorer._find, text)
    QTest.keyClick(explorer._find, Qt.Key.Key_Return)
    settle(explorer)


def test_find_filters_the_first_key_column(explorer, children):
    assert explorer._find.placeholderText() == "Find in Namespace…"
    find(explorer, "rend")
    assert wheres(usage_args(children)) == ["namespace=*rend*"]
    assert explorer._find.text() == "rend"


def test_find_runs_once_typing_stops(explorer, children):
    QTest.keyClicks(explorer._find, "sim")
    wait_for(lambda: "namespace=*sim*" in wheres(usage_args(children)))
    settle(explorer)


def test_escape_in_find_empties_it(explorer, children):
    find(explorer, "rend")
    QTest.keyClick(explorer._find, Qt.Key.Key_Escape)
    settle(explorer)
    assert explorer._find.text() == ""
    assert wheres(usage_args(children)) == []


def test_find_belongs_to_its_level(explorer, children):
    find(explorer, "team")
    # Another key after the first keeps it
    tick(explorer, "region")
    settle(explorer)
    assert wheres(usage_args(children)) == ["namespace=*team*"]
    tick(explorer, "region")
    settle(explorer)
    # Drilling starts the next level unfound, and Back finds it again
    double_click_row(explorer, 0)
    settle(explorer)
    assert explorer._find.text() == ""
    assert explorer._find.placeholderText() == f"Find in {heading('cr')}…"
    assert wheres(usage_args(children)) == ["namespace==team-render"]
    explorer._back.click()
    settle(explorer)
    assert explorer._find.text() == "team"


def test_another_configuration_empties_find(explorer, children):
    find(explorer, "rend")
    explorer.reset("Usage Explorer — other.toml")
    assert explorer._find.text() == ""
    assert explorer._find.placeholderText() == "Find in Namespace…"


def test_find_is_focused_by_its_shortcut(explorer):
    explorer._find_shortcut.activated.emit()
    assert explorer.focusWidget() is explorer._find


def test_the_share_column_follows_the_cost(explorer, children):
    model = explorer._model
    column = column_of(explorer, "Share of cost")
    # team-render's 248.10 of 279.80
    assert cells(explorer, 0)[column] == "88.7%"
    assert cells(explorer, model.rowCount() - 1)[column] == "100.0%"
    # Sorting by it is sorting by the cost
    click_heading(explorer, "Share of cost")
    settle(explorer)
    assert value_of(usage_args(children), "--sort") == "cost"
    # Without the cost, the share of the time
    explorer._cost.click()
    settle(explorer)
    assert "Share of time" in shown_headings(explorer)
    assert "Share of cost" not in shown_headings(explorer)


def test_each_figure_sorts_by_itself_with_no_instances_column(explorer, children):
    tick(explorer, "instance-id")
    settle(explorer)
    tick(explorer, "namespace")
    settle(explorer)
    assert "Instances" not in shown_headings(explorer)
    click_heading(explorer, "Running")
    settle(explorer)
    assert value_of(usage_args(children), "--sort") == "running"


def test_the_instance_level_is_drilled_into_with_its_keys_ticked(explorer, children):
    for _ in range(3):
        double_click_row(explorer, 0)
        settle(explorer)
    by = value_of(usage_args(children), "--by").split(",")
    assert by[0] == "instance-id" and "provider" in by
    assert len(ticked(explorer)) == len(by)
    # Each row is one Instance: no Instances column
    assert "Instances" not in shown_headings(explorer)


def test_total_by_changes_several_keys_in_one_run(explorer, children):
    double_click_row(explorer, 0)
    settle(explorer)
    started = len(children.started)
    menu = explorer._total_by.menu()
    for key in ("region", "tag", "cr"):
        [action] = [a for a in menu.actions() if a.text() == heading(key)]
        action.trigger()
    # Staged while the menu is open: nothing runs yet
    QApplication.processEvents()
    assert len(children.started) == started
    assert sorted(ticked(explorer)) == sorted(["Region", heading("tag")])
    menu.aboutToHide.emit()
    settle(explorer)
    views = [a for c, a in children.started[started:] if is_view(c, a)]
    assert len(views) == 1
    assert value_of(usage_args(children), "--by") == "region,tag"


def test_total_by_closed_unchanged_runs_nothing(explorer, children):
    started = len(children.started)
    tick(explorer, "region", "region")
    QApplication.processEvents()
    assert len(children.started) == started
    assert ticked(explorer) == ["Namespace"]


def test_the_total_by_menu_stays_open_while_ticking(explorer, children):
    menu = explorer._total_by.menu()
    menu.popup(explorer.mapToGlobal(explorer._total_by.geometry().bottomLeft()))
    QApplication.processEvents()
    assert menu.isVisible()
    started = len(children.started)
    [region] = [a for a in menu.actions() if a.text() == "Region"]
    QTest.mouseClick(
        menu, Qt.MouseButton.LeftButton, pos=menu.actionGeometry(region).center()
    )
    assert menu.isVisible()
    assert region.isChecked()
    menu.setActiveAction(region)
    QTest.keyClick(menu, Qt.Key.Key_Space)
    assert menu.isVisible()
    assert not region.isChecked()
    QTest.keyClick(menu, Qt.Key.Key_Return)
    assert menu.isVisible() and region.isChecked()
    QApplication.processEvents()
    assert len(children.started) == started
    menu.hide()
    settle(explorer)
    assert value_of(usage_args(children), "--by") == "namespace,region"


def test_total_by_offers_only_the_keys_left_open(explorer, children):
    offered = [a.text() for a in explorer._total_by.menu().actions()]
    assert offered == [heading(key) for key in USAGE_GROUP_KEYS]
    double_click_row(explorer, 0)
    settle(explorer)
    offered = [a.text() for a in explorer._total_by.menu().actions()]
    assert "Namespace" not in offered


def test_a_multi_key_row_drills_on_every_key(explorer, children):
    tick(explorer, "region")
    settle(explorer)
    double_click_row(explorer, 0)
    settle(explorer)
    args = usage_args(children)
    assert wheres(args) == ["namespace==x", "region==x"]
    assert value_of(args, "--by") == "cr"
    assert explorer.breadcrumb_text() == f"All{CRUMB_SEPARATOR}x{KEY_VALUE_SEPARATOR}x"


def test_the_cost_checkbox_keeps_the_pin(explorer, children):
    explorer._cost.click()
    settle(explorer)
    args = usage_args(children)
    assert "--cost" not in args
    assert (value_of(args, "--from"), value_of(args, "--until")) == (
        FROM_TEXT,
        UNTIL_TEXT,
    )
    assert "Est. cost (USD)" not in [
        explorer._model.headerData(c, Qt.Orientation.Horizontal)
        for c in range(explorer._model.columnCount())
    ]


def test_refresh_refetches_from_the_typed_window(explorer, children):
    double_click_row(explorer, 0)
    settle(explorer)
    explorer._refresh.click()
    settle(explorer)
    args = usage_args(children)
    assert "--refresh" in args
    assert args[:4] == ["--from", "7 days ago", "--until", "now"]
    assert wheres(args) == []
    assert explorer.breadcrumb_text() == "All"
    fetches = [line for line in explorer.log_lines if line.startswith("Fetched")]
    assert len(fetches) == 2


def test_keys_drill_back_and_copy(explorer, children, qapp):
    table = explorer._table
    table.setFocus()
    table.setCurrentIndex(explorer._model.index(0, 0))
    QTest.keyClick(table, Qt.Key.Key_Return)
    settle(explorer)
    assert explorer.breadcrumb_text() == f"All{CRUMB_SEPARATOR}team-render"
    QTest.keyClick(table, Qt.Key.Key_Left, Qt.KeyboardModifier.AltModifier)
    settle(explorer)
    assert explorer.breadcrumb_text() == "All"
    assert wheres(usage_args(children)) == []
    # Cmd/Ctrl+R runs the view again
    started = len(children.started)
    QTest.keyClick(table, Qt.Key.Key_R, Qt.KeyboardModifier.ControlModifier)
    settle(explorer)
    assert len(children.started) == started + 1
    # Cmd/Ctrl+C copies the selected cells, with their headings
    model = explorer._model
    selection = table.selectionModel()
    selection.clearSelection()
    for column in (0, 1):
        for row in (0, 1):
            selection.select(model.index(row, column), selection.SelectionFlag.Select)
    QTest.keyClick(table, Qt.Key.Key_C, Qt.KeyboardModifier.ControlModifier)
    assert qapp.clipboard().text() == (
        "Namespace\tInstances\nteam-render\t17\nteam-sim\t3"
    )
    # Esc leaves the window open
    QTest.keyClick(explorer, Qt.Key.Key_Escape)
    QApplication.processEvents()
    assert explorer.isVisible()


def test_a_slow_view_dims_the_table_and_stop_ends_it(explorer, children):
    children.answer = lambda c, a: ("{}", "", 0, 30)
    explorer._rerun()
    wait_for(lambda: explorer._overlay.isVisible())
    assert explorer._overlay.geometry() == explorer._table.rect()
    assert explorer._overlay_text.text().startswith("Running yd usage… 0:0")
    explorer._stop.click()
    settle(explorer)
    assert not explorer._overlay.isVisible()
    assert explorer._notes.text() == "Stopped"
    assert explorer._model.rowCount() == 3


def test_reset_starts_again_at_the_top(explorer, children):
    double_click_row(explorer, 0)
    settle(explorer)
    runs = len([c for c, a in children.started if is_view(c, a)])
    explorer.reset("Usage Explorer — other.toml")
    settle(explorer)
    assert explorer.windowTitle() == "Usage Explorer — other.toml"
    assert explorer.breadcrumb_text() == "All"
    assert explorer._model.rowCount() == 0
    assert len([c for c, a in children.started if is_view(c, a)]) == runs
    fetch(explorer)
    args = usage_args(children)
    assert args[:2] == ["--from", "7 days ago"] and wheres(args) == []
    assert children.started.count(("yd list", [*BASE_ARGS, "namespaces"])) == 2


def test_a_namespace_listing_failure_is_logged(qapp, children, tmp_path):
    def answer(command, args):
        if command == "yd list":
            return "", "ERROR : no permission\n", 4, 0
        return usage_answer(command, args)

    children.answer = answer
    logged: list[str] = []
    window = UsageExplorer(
        "t", lambda: str(tmp_path), lambda: list(BASE_ARGS), QFont(), False
    )
    window.logged.connect(logged.append)
    settle(window)
    try:
        assert window._namespace.count() == 1
        assert "yd list namespaces failed (exit 4): no permission" in logged
    finally:
        window.shut_down()


def test_a_kept_reports_listing_failure_is_said_not_taken_for_none(
    qapp, children, tmp_path
):
    def answer(command, args):
        if "--reports" in args:
            error = "ERROR : Invalid properties in 'config.toml': 'executable'\n"
            return "", error, 3, 0
        return usage_answer(command, args)

    children.answer = answer
    logged: list[str] = []
    window = UsageExplorer(
        "t", lambda: str(tmp_path), lambda: list(BASE_ARGS), QFont(), False
    )
    window.logged.connect(logged.append)
    window.show()
    settle(window)
    try:
        message = "Invalid properties in 'config.toml': 'executable'"
        assert not window._kept.isEnabled()
        assert window._kept.toolTip() == KEPT_FAILED_TOOLTIP.format(message=message)
        assert f"yd usage --reports failed (exit 3): {message}" in logged
        # Said beneath the table too, nothing being shown yet
        assert message in window._notes.toPlainText()
    finally:
        window.shut_down()


def test_view_actions_wait_for_a_new_scopes_first_run(explorer, children):
    double_click_row(explorer, 0)
    settle(explorer)

    def slow_new_window(command, args):
        out, err, code, _ = usage_answer(command, args)
        return out, err, code, 1.0 if "30 days ago" in args else 0

    children.answer = slow_new_window
    explorer._preset.setCurrentText("Last 30 days")
    QApplication.processEvents()

    def refused(drill_key: bool = True) -> None:
        started = len(children.started)
        explorer._table.setFocus()
        if drill_key:
            QTest.keyClick(explorer._table, Qt.Key.Key_Return)
        double_click_row(explorer, 0)
        explorer._back.click()
        before = ticked(explorer)
        tick(explorer, "region")
        QApplication.processEvents()
        assert len(children.started) == started
        assert ticked(explorer) == before

    # Awaiting Fetch Report (where Return fetches), then while its first run
    # is under way
    refused(drill_key=False)
    explorer._fetch.click()
    QApplication.processEvents()
    refused()
    settle(explorer)
    args = usage_args(children)
    assert args[:4] == ["--from", "30 days ago", "--until", "now"]
    assert explorer.breadcrumb_text() == "All"
    # The cost checkbox, awaiting Fetch Report, is taken by the fetch
    explorer._preset.setCurrentText("Last 7 days")
    started = len(children.started)
    explorer._cost.click()
    QApplication.processEvents()
    assert len(children.started) == started
    fetch(explorer)
    args = usage_args(children)
    assert args[:2] == ["--from", "7 days ago"] and "--cost" not in args
    assert explorer.breadcrumb_text() == "All"


def test_a_new_scopes_failed_first_run_puts_the_controls_back(explorer, children):
    def missing_namespace(command, args):
        if value_of(args, "-n") == "team-gone":
            return "", "ERROR : Namespace 'team-gone' does not exist\n", 6, 0
        return usage_answer(command, args)

    children.answer = missing_namespace
    # Covered by the report of every namespace kept, so run at once
    explorer._namespace.setCurrentText("team-gone")
    explorer._namespace.activated.emit(0)
    settle(explorer)
    assert "The namespace does not exist" in explorer._notes.text()
    assert explorer._namespace.currentText() == "All namespaces"
    assert explorer._preset.currentText() == "Last 7 days"
    assert cells(explorer, 0)[0] == "team-render"
    double_click_row(explorer, 0)
    settle(explorer)
    args = usage_args(children)
    assert "-n" not in args
    assert value_of(args, "--from") == FROM_TEXT
    assert wheres(args) == ["namespace==team-render"]
    # The failure was not rerun on leaving the field
    started = len(children.started)
    explorer._namespace.lineEdit().editingFinished.emit()
    QApplication.processEvents()
    assert len(children.started) == started


def test_a_stopped_regroup_puts_the_controls_back(explorer, children):
    double_click_row(explorer, 0)
    settle(explorer)
    tick(explorer, "region")
    settle(explorer)
    assert explorer._cost.isChecked()
    before = ticked(explorer)
    children.answer = lambda c, a: ("{}", "", 0, 30)
    explorer._cost.click()
    tick(explorer, "tag")
    wait_for(lambda: explorer._overlay.isVisible())
    explorer._stop.click()
    settle(explorer)
    assert explorer._cost.isChecked()
    assert ticked(explorer) == before
    children.answer = usage_answer
    double_click_row(explorer, 0)
    settle(explorer)
    assert "--cost" in usage_args(children)


def test_a_failed_regroup_puts_the_cost_checkbox_back(explorer, children):
    double_click_row(explorer, 0)
    settle(explorer)
    assert explorer._cost.isChecked()
    children.answer = lambda c, a: ("", "ERROR : Timed out\n", 8, 0)
    explorer._cost.click()
    settle(explorer)
    assert explorer._cost.isChecked()
    children.answer = usage_answer
    tick(explorer, "region")
    settle(explorer)
    assert "--cost" in usage_args(children)


def test_rerunning_a_failed_regroup_brings_the_controls_with_it(
    explorer, children, commander_dialog_settings
):
    double_click_row(explorer, 0)
    settle(explorer)
    children.answer = lambda c, a: ("", "ERROR : Timed out\n", 8, 0)
    explorer._cost.click()
    settle(explorer)
    assert explorer._cost.isChecked()
    assert commander_dialog_settings.value(SETTING_EXPLORER_COST, type=bool)
    children.answer = usage_answer
    QTest.keyClick(explorer._table, Qt.Key.Key_R, Qt.KeyboardModifier.ControlModifier)
    settle(explorer)
    assert "--cost" not in usage_args(children)
    assert not explorer._cost.isChecked()
    assert not commander_dialog_settings.value(SETTING_EXPLORER_COST, type=bool)


def test_turning_the_cost_off_and_on_again_shows_it(explorer, children):
    explorer._cost.click()
    settle(explorer)
    explorer._cost.click()
    settle(explorer)
    assert "--cost" in usage_args(children)
    column = column_of(explorer, "Est. cost (USD)")
    assert not explorer._table.isColumnHidden(column)
    assert cells(explorer, 0)[column] == "248.10+"
    for key in STATUS_COLUMNS:
        assert explorer._table.isColumnHidden(explorer._model.figure_column(key))


def test_the_table_has_grid_lines_at_its_left_and_top_and_no_space(explorer):
    table = explorer._table
    frame = table.parentWidget()
    # Inset by the one pixel the lines take, inside the frame's own edge
    inset = frame.frameWidth() + 1
    assert TABLE_INDENT == 1
    assert (table.x(), table.y()) == (inset, inset)
    grid = QColor.fromRgb(
        table.style().styleHint(QStyle.StyleHint.SH_Table_GridLineColor, None, table)
        & 0xFFFFFFFF
    )
    image = frame.grab().toImage()
    rows = table.viewport().mapTo(frame, QPoint(0, table.rowViewportPosition(0)))
    assert image.pixelColor(table.x() - 1, rows.y() + 2).rgb() == grid.rgb()
    below = rows.y() + table.rowViewportPosition(2) + table.rowHeight(2) + 10
    # The line along the top of the headings; the frame is the style's own
    assert image.pixelColor(frame.width() - 1, below).rgb() != grid.rgb()
    assert image.pixelColor(table.x() + 20, table.y() - 1).rgb() == grid.rgb()
    assert image.pixelColor(table.x() - 1, below).rgb() != grid.rgb()


def test_the_headings_are_bold_tinted_and_ruled_off(explorer):
    table = explorer._table
    header = table.horizontalHeader()
    image = header.grab().toImage()
    base = table.palette().color(QPalette.ColorRole.Base)
    middle = header.sectionViewportPosition(1) + 3
    assert image.pixelColor(middle, 2).rgb() != base.rgb()
    grid = QColor.fromRgb(
        table.style().styleHint(QStyle.StyleHint.SH_Table_GridLineColor, None, table)
        & 0xFFFFFFFF
    )
    assert image.pixelColor(middle, header.height() - 1).rgb() == grid.rgb()
    divider = header.sectionViewportPosition(1) + header.sectionSize(1) - 1
    assert image.pixelColor(divider, header.height() // 2).rgb() == grid.rgb()
    assert header.font().bold()


def test_the_grid_is_the_command_outputs_table_blue(explorer):
    assert grid_colour(explorer._table).getRgb()[:3] == TABLE_OUTLINE_RGB_LIGHT
    explorer.set_dark(True)
    assert grid_colour(explorer._table).getRgb()[:3] == TABLE_OUTLINE_RGB_DARK
    image = explorer._table.viewport().grab().toImage()
    rows = explorer._table
    y = rows.rowViewportPosition(0) + rows.rowHeight(0) - 1
    assert image.pixelColor(20, y).getRgb()[:3] == TABLE_OUTLINE_RGB_DARK


def test_a_rule_sets_the_scope_controls_apart(explorer):
    rule = explorer._separator.geometry()
    assert (
        rule.top()
        > explorer._namespace.mapTo(
            explorer, explorer._namespace.rect().bottomLeft()
        ).y()
    )
    assert (
        rule.bottom()
        < explorer._back.mapTo(explorer, explorer._back.rect().topLeft()).y()
    )
    assert explorer._separator.styleSheet() == ""
    explorer.set_dark(True)
    assert explorer._separator.styleSheet() == DARK_SEPARATOR_STYLE
    explorer.set_dark(False)
    assert explorer._separator.styleSheet() == ""


def test_the_window_can_be_maximised_and_minimised(explorer):
    flags = explorer.windowFlags()
    assert flags & Qt.WindowType.WindowMaximizeButtonHint
    assert flags & Qt.WindowType.WindowMinimizeButtonHint
    assert flags & Qt.WindowType.WindowCloseButtonHint


def test_the_dog_is_shown_at_the_top_right(explorer):
    branding = explorer._branding
    pixmap = branding.pixmap()
    assert pixmap is not None and not pixmap.isNull()
    assert branding.size() == QSize(BRANDING_IMAGE_SIZE, BRANDING_IMAGE_SIZE)
    assert branding.geometry().right() > explorer._refresh.geometry().right()
    assert branding.geometry().bottom() < explorer._table.mapTo(explorer, QPoint()).y()


def export_to(explorer, path, monkeypatch, raw: bool = False) -> list[dict]:
    """
    Choose Export CSV's As Shown (or yd usage --csv) with the save dialog
    answering 'path' (None: dismissed), returning what the dialog was asked.
    """
    asked: list[dict] = []

    def save_file(**kwargs):
        asked.append(kwargs)
        return None if path is None else str(path)

    monkeypatch.setattr(explorer._file_dialogs, "save_file", save_file)
    (explorer._export_raw if raw else explorer._export_shown).trigger()
    return asked


def read_csv(path) -> list[list[str]]:
    with open(path, encoding="utf-8", newline="") as file:
        return list(csv.reader(file))


def test_export_offers_the_table_as_shown_first_each_format_with_its_tick(explorer):
    assert explorer._export.text() == "Export"
    menu = explorer._export.menu()
    assert [action.text() for action in menu.actions()] == [
        "Save CSV (As Shown)…",
        "Save CSV (yd usage --csv)…",
        "Include Total Row",
        "",
        "Save PDF Report (Portrait)…",
        "Save PDF Report (Landscape)…",
        "",
        "Save Report Zip…",
    ]
    # The Total row included unless unticked
    assert explorer._export_total.isCheckable()
    assert explorer._export_total.isChecked()
    # Each orientation an action of its own, nothing to tick
    assert not explorer._export_pdf_portrait.isCheckable()
    assert not explorer._export_pdf_landscape.isCheckable()
    assert all(action.toolTip() for action in menu.actions() if action.text())


def export_pdf_to(explorer, path, monkeypatch, landscape: bool = False) -> list[dict]:
    """
    Choose Save PDF Report (Portrait)… (or Landscape) with the save dialog
    answering 'path' (None: dismissed), returning what the dialog was asked.
    """
    asked: list[dict] = []

    def save_file(**kwargs):
        asked.append(kwargs)
        return None if path is None else str(path)

    monkeypatch.setattr(explorer._file_dialogs, "save_file", save_file)
    (
        explorer._export_pdf_landscape if landscape else explorer._export_pdf_portrait
    ).trigger()
    return asked


def test_a_pdf_report_is_saved_and_logged(explorer, tmp_path, monkeypatch):
    target = tmp_path / "usage.pdf"
    asked = export_pdf_to(explorer, target, monkeypatch)
    assert target.read_bytes().startswith(b"%PDF")
    suggested = asked[0]["directory"]
    assert os.path.dirname(suggested) == str(tmp_path)
    assert re.fullmatch(r"usage-\d{8}-\d{6}\.pdf", os.path.basename(suggested))
    assert explorer.log_lines[-1] == EXPORTED_PDF_LOG.format(path=target)


def test_the_pdf_is_of_the_view_shown_not_the_controls(
    explorer, children, tmp_path, monkeypatch
):
    made: list[dict] = []
    real = usage_explorer.report_content

    def spy(document, *args, **kwargs):
        made.append(document)
        return real(document, *args, **kwargs)

    monkeypatch.setattr(usage_explorer, "report_content", spy)
    shown = explorer._shown_document
    explorer._kept_items = []
    explorer._namespace.setCurrentText("team-sim")
    explorer._namespace.activated.emit(0)
    QApplication.processEvents()
    assert explorer._fetch_overlay.isVisible()
    export_pdf_to(explorer, tmp_path / "usage.pdf", monkeypatch)
    assert made == [shown]
    assert made[0]["namespace"] is None


def test_the_pdf_states_the_sort_shown(explorer, children, tmp_path, monkeypatch):
    made = []
    real = usage_explorer.report_content

    def spy(*args, **kwargs):
        made.append(real(*args, **kwargs))
        return made[-1]

    monkeypatch.setattr(usage_explorer, "report_content", spy)
    monkeypatch.setattr(usage_explorer, "write_pdf", lambda *args, **kwargs: 1)

    def sorted_by() -> str:
        export_pdf_to(explorer, tmp_path / "usage.pdf", monkeypatch)
        return made[-1].scope_lines[1]

    assert sorted_by() == (
        f"Totalled by Namespace · sorted by {DURATION_HEADING.format(heading='Total')},"
        " most first"
    )
    click_heading(explorer, "Running")
    settle(explorer)
    click_heading(explorer, "Running")
    settle(explorer)
    assert sorted_by().endswith(
        f"sorted by {DURATION_HEADING.format(heading='Running')}, least first"
    )
    click_heading(explorer, "Namespace")
    settle(explorer)
    assert sorted_by().endswith("sorted by Namespace, A to Z")


def test_each_pdf_action_lays_out_its_own_orientation(
    explorer, tmp_path, monkeypatch, commander_dialog_settings
):
    written: list[bool] = []
    monkeypatch.setattr(
        usage_explorer,
        "write_pdf",
        lambda path, content, landscape: written.append(landscape) or 1,
    )
    export_pdf_to(explorer, tmp_path / "usage.pdf", monkeypatch, landscape=True)
    export_pdf_to(explorer, tmp_path / "usage.pdf", monkeypatch)
    export_pdf_to(explorer, tmp_path / "usage.pdf", monkeypatch, landscape=True)
    assert written == [True, False, True]
    # No orientation is kept between sessions
    assert commander_dialog_settings.value("usageExplorer/pdfLandscape") is None


def test_a_pdf_that_cannot_be_saved_is_said(explorer, tmp_path, monkeypatch):
    target = tmp_path / "missing" / "usage.pdf"
    export_pdf_to(explorer, target, monkeypatch)
    assert str(target) in explorer._notes.text()
    assert str(target) in explorer.log_lines[-1]
    assert not target.exists()


def test_an_empty_view_says_so_once_in_its_report(
    explorer, children, tmp_path, monkeypatch
):
    made = []
    real = usage_explorer.report_content

    def spy(*args, **kwargs):
        made.append(real(*args, **kwargs))
        return made[-1]

    monkeypatch.setattr(usage_explorer, "report_content", spy)
    children.answer = lambda c, a: (json.dumps(document(["namespace"], [])), "", 0, 0)
    explorer._refresh.click()
    settle(explorer)
    export_pdf_to(explorer, tmp_path / "usage.pdf", monkeypatch)
    [content] = made
    assert content.empty_text == "No Instances in this window"
    assert "No Instances in this window" not in content.notes
    assert (tmp_path / "usage.pdf").exists()


def test_a_dismissed_pdf_export_writes_nothing(explorer, tmp_path, monkeypatch):
    logged = len(explorer.log_lines)
    export_pdf_to(explorer, None, monkeypatch)
    assert len(explorer.log_lines) == logged
    assert not list(tmp_path.glob("*.pdf"))


def test_the_total_row_can_be_left_out_of_an_export(
    explorer, tmp_path, monkeypatch, commander_dialog_settings
):
    explorer._export_total.trigger()
    assert not explorer._export_total.isChecked()
    assert (
        commander_dialog_settings.value(SETTING_EXPLORER_EXPORT_TOTAL, type=bool)
        is False
    )
    target = tmp_path / "out.csv"
    export_to(explorer, target, monkeypatch)
    rows = read_csv(target)
    assert len(rows) == 1 + explorer._model.rowCount() - 1
    assert "Total" not in [row[0] for row in rows[1:]]
    # Ticked again, it is back
    explorer._export_total.trigger()
    export_to(explorer, target, monkeypatch)
    assert read_csv(target)[-1][0] == "Total"


def test_leaving_out_the_total_row_is_remembered(
    qapp, children, tmp_path, commander_dialog_settings
):
    children.answer = usage_answer
    commander_dialog_settings.setValue(SETTING_EXPLORER_EXPORT_TOTAL, False)
    window = UsageExplorer(
        "Usage Explorer", lambda: str(tmp_path), lambda: list(BASE_ARGS), QFont(), False
    )
    try:
        assert not window._export_total.isChecked()
    finally:
        window.shut_down()
        QApplication.processEvents()


def csv_args(children) -> list[str]:
    """
    The arguments of the latest 'yd usage --csv' child.
    """
    [args] = [a for c, a in children.started if c == "yd usage" and "--csv" in a][-1:]
    return args


def test_raw_numbers_are_what_yd_usage_csv_prints(
    explorer, children, tmp_path, monkeypatch
):
    target = tmp_path / "raw.csv"
    explorer._refresh.click()
    settle(explorer)
    [asked] = export_to(explorer, target, monkeypatch, raw=True)
    assert re.fullmatch(r"usage-\d{8}-\d{6}\.csv", os.path.basename(asked["directory"]))
    settle(explorer)
    # The view shown, pinned to its report's window and never refreshed, as
    # CSV in place of JSON, with the base arguments otherwise as they were
    args = csv_args(children)
    assert args[: len(BASE_ARGS)] == ["-c", "config.toml", "--nf", "-q", "--csv"]
    assert args[len(BASE_ARGS) :] == view_args(
        explorer._shown.scope, list(explorer._shown.levels)
    )
    assert value_of(args, "--from") == FROM_TEXT
    assert "--refresh" not in args
    # Written as printed, byte for byte: printed as text, as yd usage prints
    # it, each line ends as the platform ends one ('\r\n' on Windows)
    with open(target, encoding="utf-8", newline="") as file:
        assert file.read() == CSV_OUTPUT.replace("\n", os.linesep)
    assert explorer.log_lines[-2].startswith(f"{EXECUTING}'yd usage ")
    assert "--csv" in explorer.log_lines[-2]
    assert explorer.log_lines[-1] == f"Saved the Usage Explorer's table to '{target}'"


def test_raw_numbers_carry_the_columns_shown(explorer, children, tmp_path, monkeypatch):
    export_to(explorer, tmp_path / "default.csv", monkeypatch, raw=True)
    settle(explorer)
    # The default columns: no '--columns', as the command line shown has none
    assert "--columns" not in csv_args(children)
    explorer._show_column("pending", True)
    export_to(explorer, tmp_path / "pending.csv", monkeypatch, raw=True)
    settle(explorer)
    assert value_of(csv_args(children), "--columns") == (
        "instances,running,stopped,pending,total,cost,share"
    )


def test_a_dismissed_raw_export_runs_nothing(explorer, children, tmp_path, monkeypatch):
    started = len(children.started)
    export_to(explorer, None, monkeypatch, raw=True)
    settle(explorer)
    assert len(children.started) == started
    assert not list(tmp_path.glob("*.csv"))


def test_a_failed_raw_export_is_said_and_writes_nothing(
    explorer, children, tmp_path, monkeypatch
):
    children.answer = lambda c, a: (
        ("", "ERROR : no permission\n", 5, 0) if "--csv" in a else usage_answer(c, a)
    )
    target = tmp_path / "raw.csv"
    export_to(explorer, target, monkeypatch, raw=True)
    settle(explorer)
    assert not target.exists()
    assert explorer.log_lines[-1] == (
        f"Could not save the table to '{target}': ERROR : no permission"
    )
    assert explorer._notes.text().startswith("Could not save the table")


def test_a_raw_export_to_a_path_that_cannot_be_written_is_said(
    explorer, tmp_path, monkeypatch
):
    export_to(explorer, tmp_path, monkeypatch, raw=True)
    settle(explorer)
    assert explorer.log_lines[-1].startswith(
        f"Could not save the table to '{tmp_path}'"
    )


def test_export_saves_the_table_as_shown(explorer, tmp_path, monkeypatch):
    assert explorer._export.isEnabled()
    target = tmp_path / "out.csv"
    [asked] = export_to(explorer, target, monkeypatch)
    suggested = asked["directory"]
    assert os.path.dirname(suggested) == str(tmp_path)
    assert re.fullmatch(r"usage-\d{8}-\d{6}\.csv", os.path.basename(suggested))
    with open(target, encoding="utf-8", newline="") as file:
        rows = list(csv.reader(file))
    # The status columns are hidden, so not exported
    assert rows[0] == [
        "Namespace",
        "Instances",
        "Running (h:mm)",
        "Stopped (h:mm)",
        "Total (h:mm)",
        "Est. cost (USD)",
        "Share of cost",
    ]
    assert rows[1:] == [
        [
            cell
            for column, cell in enumerate(cells(explorer, row))
            if not explorer._table.isColumnHidden(column)
        ]
        for row in range(explorer._model.rowCount())
    ]
    assert rows[-1][0] == "Total"
    assert rows[1][-2:] == ["248.10+", "88.7%"]
    assert explorer.log_lines[-1] == f"Saved the Usage Explorer's table to '{target}'"


def test_export_includes_a_status_column_shown(explorer, tmp_path, monkeypatch):
    explorer._show_column("pending", True)
    target = tmp_path / "out.csv"
    export_to(explorer, target, monkeypatch)
    with open(target, encoding="utf-8", newline="") as file:
        header = next(csv.reader(file))
    assert header.index("Pending (h:mm)") < header.index("Total (h:mm)")


def test_a_dismissed_export_writes_nothing(explorer, tmp_path, monkeypatch):
    logged = len(explorer.log_lines)
    export_to(explorer, None, monkeypatch)
    assert not list(tmp_path.glob("*.csv"))
    assert len(explorer.log_lines) == logged


def test_a_failed_export_is_said_and_logged(explorer, tmp_path, monkeypatch):
    export_to(explorer, tmp_path, monkeypatch)
    assert explorer.log_lines[-1].startswith(
        f"Could not save the table to '{tmp_path}'"
    )
    assert explorer._notes.text().startswith("Could not save the table")


def test_export_waits_for_a_table(explorer):
    explorer.reset("Usage Explorer — other.toml")
    assert not explorer._export.isEnabled()
    settle(explorer)
    fetch(explorer)
    assert explorer._export.isEnabled()


def shown_headings(explorer) -> list[str]:
    model = explorer._model
    return [
        model.headerData(c, Qt.Orientation.Horizontal)
        for c in range(model.columnCount())
        if not explorer._table.isColumnHidden(c)
    ]


def test_the_column_menu_offers_every_figure_but_the_cost(explorer):
    menu = explorer._column_menu()
    assert [a.text() for a in menu.actions()] == [
        "Instances",
        "Running",
        "Stopped",
        "",
        "Pending",
        "Stopping",
        "Terminating",
        "Unknown",
        "",
        "Total",
        "Share",
    ]
    assert [a.isChecked() for a in menu.actions() if not a.isSeparator()] == [
        True,
        True,
        True,
        False,
        False,
        False,
        False,
        True,
        True,
    ]


def test_the_columns_button_offers_the_same_ticks(explorer):
    assert explorer._columns.text() == "Columns"
    menu = explorer._columns.menu()
    assert isinstance(menu, usage_explorer._TickMenu)
    menu.aboutToShow.emit()
    heading_menu = explorer._column_menu()
    assert [a.text() for a in menu.actions()] == [
        a.text() for a in heading_menu.actions()
    ]
    [running] = [a for a in menu.actions() if a.text() == "Running"]
    running.trigger()
    assert "Running (h:mm)" not in shown_headings(explorer)
    # Shown again, its ticks are the columns' as they are now
    menu.aboutToShow.emit()
    [running] = [a for a in menu.actions() if a.text() == "Running"]
    assert not running.isChecked()
    running.trigger()
    assert "Running (h:mm)" in shown_headings(explorer)


def test_the_headings_menu_stays_open_while_ticking(explorer):
    assert isinstance(explorer._column_menu(), usage_explorer._TickMenu)


def test_a_figure_column_can_be_hidden_and_stays_so(
    explorer, children, tmp_path, monkeypatch, commander_dialog_settings
):
    [stopped] = [a for a in explorer._column_menu().actions() if a.text() == "Stopped"]
    stopped.trigger()
    assert shown_headings(explorer) == [
        "Namespace",
        "Instances",
        "Running (h:mm)",
        "Total (h:mm)",
        "Est. cost (USD)",
        "Share of cost",
    ]
    assert commander_dialog_settings.value(SETTING_EXPLORER_HIDDEN_COLUMNS) == (
        "stopped,pending,stopping,terminating,unknown"
    )
    # Hidden at the next level, and with the cost column taken away
    double_click_row(explorer, 0)
    settle(explorer)
    assert "Stopped (h:mm)" not in shown_headings(explorer)
    explorer._cost.click()
    settle(explorer)
    assert shown_headings(explorer)[-2:] == ["Total (h:mm)", "Share of time"]
    target = tmp_path / "out.csv"
    export_to(explorer, target, monkeypatch, raw=True)
    settle(explorer)
    assert value_of(csv_args(children), "--columns") == "instances,running,total,share"


def reports_runs(children) -> int:
    return len([a for c, a in children.started if "--reports" in a])


def test_kept_reports_lists_them_the_last_fetched_first(explorer, children):
    assert explorer._kept.isEnabled()
    labels = [a.text() for a in explorer._kept.menu().actions()]
    assert labels == [
        f"2026-10-01 00:00 \u2192 2026-11-01 00:00 UTC{KEPT_SEPARATOR}team-render",
        f"2026-11-18 15:02 \u2192 2026-11-25 15:02 UTC{KEPT_SEPARATOR}All namespaces",
    ]
    [args] = [a for c, a in children.started if "--reports" in a][:1]
    assert args == [*BASE_ARGS, "--reports"]


def test_choosing_a_kept_report_shows_it_at_once(explorer, children):
    double_click_row(explorer, 0)
    settle(explorer)
    explorer._kept.menu().actions()[0].trigger()
    QApplication.processEvents()
    assert explorer._preset.currentText() == "Custom"
    # Written to the minute, as the report line shows times
    assert (explorer._from.text(), explorer._until.text()) == (
        "2026-10-01 00:00 UTC",
        "2026-11-01 00:00 UTC",
    )
    assert explorer._namespace.currentText() == "team-render"
    # No Fetch Report: it is used again, at the top level
    assert not explorer._fetch_overlay.isVisible()
    settle(explorer)
    assert explorer.breadcrumb_text() == "All"
    args = usage_args(children)
    assert args[:4] == [
        "--from",
        "2026-10-01 00:00 UTC",
        "--until",
        "2026-11-01 00:00 UTC",
    ]
    assert value_of(args, "-n") == "team-render"


def choose_namespace(explorer, namespace: str) -> None:
    explorer._namespace.setCurrentText(namespace)
    explorer._namespace.activated.emit(0)
    QApplication.processEvents()


def test_a_namespace_a_kept_report_covers_loads_at_once(explorer, children):
    # The report shown is every namespace's, kept with its window (KEPT)
    choose_namespace(explorer, "team-render")
    assert not explorer._fetch_overlay.isVisible()
    settle(explorer)
    args = usage_args(children)
    # In the shown report's own window, which yd usage matches to it
    assert args[:4] == ["--from", FROM_TEXT, "--until", UNTIL_TEXT]
    assert value_of(args, "-n") == "team-render"
    assert explorer.breadcrumb_text() == "All"
    # The controls keep what was typed, and name the report now shown
    assert explorer._preset.currentText() == "Last 7 days"
    assert not explorer._fetch_overlay.isVisible()
    # Back to every namespace, whose report is kept too
    choose_namespace(explorer, "All namespaces")
    settle(explorer)
    args = usage_args(children)
    assert "-n" not in args and args[:2] == ["--from", FROM_TEXT]


def test_a_namespace_no_kept_report_covers_awaits_fetch(explorer, children):
    explorer._kept_items = [
        {**KEPT[1], "namespaces": ["team-sim"]},
    ]
    started = len(children.started)
    choose_namespace(explorer, "team-render")
    assert explorer._fetch_overlay.isVisible()
    assert len(children.started) == started


def test_a_kept_report_of_another_window_does_not_cover_it(explorer, children):
    explorer._kept_items = [{**KEPT[1], "until": "2026-11-25T15:03:00Z"}]
    choose_namespace(explorer, "team-render")
    assert explorer._fetch_overlay.isVisible()


def test_a_changed_window_still_awaits_fetch(explorer, children):
    started = len(children.started)
    explorer._preset.setCurrentText("Last 30 days")
    QApplication.processEvents()
    choose_namespace(explorer, "team-render")
    assert explorer._fetch_overlay.isVisible()
    assert len(children.started) == started


def test_a_namespace_kept_on_its_own_loads_at_once(explorer, children):
    explorer._kept_items = [
        {**KEPT[1], "namespace": "team-sim", "namespaces": ["team-sim"]}
    ]
    choose_namespace(explorer, "team-sim")
    settle(explorer)
    assert value_of(usage_args(children), "-n") == "team-sim"
    assert not explorer._fetch_overlay.isVisible()


def test_kept_reports_is_listed_again_after_a_fetch_only(explorer, children):
    listed = reports_runs(children)
    # A regroup of the report shown reuses it: no new report kept
    double_click_row(explorer, 0)
    settle(explorer)
    assert reports_runs(children) == listed
    explorer._refresh.click()
    settle(explorer)
    assert reports_runs(children) == listed + 1


def test_with_none_kept_the_button_is_disabled(qapp, children, tmp_path):
    def none_kept(command, args):
        if "--reports" in args:
            return "[]", "", 0, 0
        return usage_answer(command, args)

    children.answer = none_kept
    window = UsageExplorer(
        "Usage Explorer", lambda: str(tmp_path), lambda: list(BASE_ARGS), QFont(), False
    )
    try:
        settle(window)
        assert not window._kept.isEnabled()
        assert window._kept.menu().actions() == []
    finally:
        window.shut_down()
        QApplication.processEvents()


def test_a_partial_account_report_says_which_namespaces(explorer, children):
    assert (
        "Reporting on the 2 namespaces this Application can read usage in:"
        " team-render, team-sim" in explorer._notes.text()
    )

    def named(command, args):
        out, err, code, delay = usage_answer(command, args)
        body = json.loads(out)
        body["namespace"] = value_of(args, "-n")
        return json.dumps(body), err, code, delay

    children.answer = named
    explorer._namespace.setCurrentText("team-render")
    explorer._namespace.activated.emit(0)
    settle(explorer)
    assert "Reporting on" not in explorer._notes.text()


def test_warnings_of_a_successful_run_are_shown(explorer, children):
    def warned(command, args):
        out, _, code, delay = usage_answer(command, args)
        return out, "WARNING : Creators are shown by ID\n", code, delay

    children.answer = warned
    explorer._rerun()
    settle(explorer)
    assert "Creators are shown by ID" in explorer._notes.text()
    assert "WARNING" not in explorer._notes.text()


def test_the_first_click_on_total_reverses_its_order(explorer, children):
    click_heading(explorer, "Total")
    settle(explorer)
    args = usage_args(children)
    assert value_of(args, "--sort") == "total" and "--reverse" in args


# Opened from the main window ----------------------------------------------


@pytest.fixture
def window(qapp, children):
    children.answer = usage_answer
    window = YellowDogApp()
    gui_harness.shown(window)
    # The deferred start-up selection of the configuration file runs first,
    # or it would replace the one a test selects
    QApplication.processEvents()
    yield window
    window.shutdown()
    window.close()


@pytest.fixture
def config(window, tmp_path):
    path = tmp_path / "config.toml"
    path.write_text("[common]\n", encoding="utf-8")
    window._set_config_file(str(path))
    return path


def usage_children(children) -> list[list[str]]:
    return [args for command, args in children.started if is_view(command, args)]


def test_the_button_needs_a_configuration(window):
    assert not window.show_usage_explorer.isEnabled()


def test_the_button_follows_the_configuration_selection(window, config):
    assert window.show_usage_explorer.isEnabled()
    window._deselect_config_file()
    assert not window.show_usage_explorer.isEnabled()


def test_the_button_opens_one_explorer_and_raises_it(window, config, children):
    window.show_usage_explorer.click()
    explorer = window._usage_explorer
    assert explorer is not None and explorer.isVisible()
    assert explorer.parent() is None
    # Named with the CLI's version, as Commander's own window is
    assert explorer.windowTitle() == (
        f"Usage Explorer (v{__version__}) \N{EM DASH} {config}"
    )
    settle(explorer)
    # No report until asked for
    assert usage_children(children) == []
    fetch(explorer)
    window.show_usage_explorer.click()
    assert window._usage_explorer is explorer
    settle(explorer)
    assert len(usage_children(children)) == 1
    # Closing it forgets it, so the button makes another
    explorer.close()
    assert window._usage_explorer is None
    window.show_usage_explorer.click()
    assert window._usage_explorer is not explorer
    settle(window._usage_explorer)


def test_the_explorer_ignores_commanders_namespace_override(window, config, children):
    window.namespace_override.setPlainText("team-override")
    window.tag_override.setPlainText("tag-override")
    window.user_variables.setPlainText("a=1 b=2")
    window.properties.setPlainText("common.requestTimeout=30")
    window.show_usage_explorer.click()
    settle(window._usage_explorer)
    fetch(window._usage_explorer)
    expected = [
        "-c",
        "config.toml",
        "--nf",
        "-q",
        "--json",
        # No '-v': yd usage takes none (a command is given what it offers)
        "--property=common.requestTimeout=30",
    ]
    for command, args in children.started:
        assert args[: len(expected)] == expected
        assert "team-override" not in args and "tag-override" not in args
        assert "a=1" not in args
    assert {command for command, _ in children.started} == {"yd list", "yd usage"}


def test_a_new_configuration_resets_the_explorer(window, config, children, tmp_path):
    window.show_usage_explorer.click()
    explorer = window._usage_explorer
    settle(explorer)
    fetch(explorer)
    double_click_row(explorer, 0)
    settle(explorer)
    assert explorer.breadcrumb_text() != "All"
    runs = len(usage_children(children))
    other = tmp_path / "other.toml"
    other.write_text("[common]\n", encoding="utf-8")
    window._set_config_file(str(other))
    settle(explorer)
    assert window._usage_explorer is explorer
    assert explorer.windowTitle() == (
        f"Usage Explorer (v{__version__}) \N{EM DASH} {other}"
    )
    assert explorer.breadcrumb_text() == "All"
    assert len(usage_children(children)) == runs
    fetch(explorer)
    assert len(usage_children(children)) == runs + 1
    assert usage_children(children)[-1][:2] == ["-c", "other.toml"]


def test_deselecting_the_configuration_closes_the_explorer(window, config):
    window.show_usage_explorer.click()
    settle(window._usage_explorer)
    window._deselect_config_file()
    assert window._usage_explorer is None
    assert not window.show_usage_explorer.isEnabled()


def test_the_button_refuses_an_unusable_properties_field(window, config, children):
    window.properties.setPlainText("'common.requestTimeout=30")
    window.show_usage_explorer.click()
    assert window._usage_explorer is None
    assert children.started == []


def test_a_later_unusable_properties_field_fails_the_run(window, config, children):
    window.show_usage_explorer.click()
    explorer = window._usage_explorer
    settle(explorer)
    runs = len(usage_children(children))
    logged: list[str] = []
    explorer.logged.connect(logged.append)
    window.properties.setPlainText("'common.requestTimeout=30")
    explorer._rerun()
    QApplication.processEvents()
    assert len(usage_children(children)) == runs
    assert explorer._notes.text().startswith("The Properties field cannot be split: ")
    assert explorer._error_showing
    assert any(
        "yd usage failed" in line and "The Properties field cannot be split" in line
        for line in logged
    )
    # A usable field runs again
    window.properties.setPlainText("")
    explorer._rerun()
    settle(explorer)
    assert len(usage_children(children)) == runs + 1
    assert not explorer._error_showing


def test_quitting_stops_a_running_view(window, config, children):
    children.answer = lambda command, args: (*usage_answer(command, args)[:3], 30)
    window.show_usage_explorer.click()
    explorer = window._usage_explorer
    explorer._fetch.click()
    wait_for(lambda: explorer._runner.running())
    processes = [
        run.process
        for runner in (explorer._runner, explorer._namespace_runner)
        for run in runner._runs.values()
    ]
    assert processes
    window.shutdown()
    QApplication.processEvents()
    assert sip.isdeleted(explorer) or not explorer.isVisible()
    assert all(
        sip.isdeleted(process) or process.state() == QProcess.ProcessState.NotRunning
        for process in processes
    )


def test_dark_mode_reaches_the_explorer_and_zoom_does_not(window, config, children):
    window.show_usage_explorer.click()
    explorer = window._usage_explorer
    settle(explorer)
    assert not explorer._dark
    before = window._output_font.pointSize()
    window.dark_mode.setChecked(True)
    window._dark_mode_action(Qt.CheckState.Checked)
    try:
        assert explorer._dark
    finally:
        window.dark_mode.setChecked(False)
        window._dark_mode_action(Qt.CheckState.Unchecked)
    assert not explorer._dark
    window._zoom_output(1)
    assert window._output_font.pointSize() == before + 1
    # The table's text has a size of its own
    assert explorer._table.font().pointSize() == commander.OUTPUT_FONT_SIZE


def test_the_explorers_text_size_is_its_own(
    window, config, children, commander_dialog_settings
):
    window.show_usage_explorer.click()
    explorer = window._usage_explorer
    settle(explorer)
    fetch(explorer)
    output = window._output_font.pointSize()
    table = explorer._table
    row = table.rowHeight(0)
    assert table.font().pointSize() == commander.OUTPUT_FONT_SIZE
    for key, size in (
        (Qt.Key.Key_Equal, commander.OUTPUT_FONT_SIZE + 1),
        (Qt.Key.Key_Equal, commander.OUTPUT_FONT_SIZE + 2),
        (Qt.Key.Key_Minus, commander.OUTPUT_FONT_SIZE + 1),
    ):
        QTest.keyClick(table, key, Qt.KeyboardModifier.ControlModifier)
        assert table.font().pointSize() == size
    assert table.rowHeight(0) > row
    assert window._output_font.pointSize() == output
    assert (
        commander_dialog_settings.value(SETTING_EXPLORER_FONT_SIZE, type=int)
        == commander.OUTPUT_FONT_SIZE + 1
    )
    for _ in range(commander.MAX_OUTPUT_FONT_SIZE):
        QTest.keyClick(table, Qt.Key.Key_Equal, Qt.KeyboardModifier.ControlModifier)
    assert table.font().pointSize() == commander.MAX_OUTPUT_FONT_SIZE
    QTest.keyClick(table, Qt.Key.Key_0, Qt.KeyboardModifier.ControlModifier)
    assert table.font().pointSize() == commander.OUTPUT_FONT_SIZE
    assert table.rowHeight(0) == row


def test_the_explorer_opens_at_its_remembered_text_size(
    qapp, children, tmp_path, commander_dialog_settings
):
    children.answer = usage_answer
    commander_dialog_settings.setValue(SETTING_EXPLORER_FONT_SIZE, 99)
    font = QFont()
    font.setPointSize(12)
    window = UsageExplorer(
        "Usage Explorer", lambda: str(tmp_path), lambda: list(BASE_ARGS), font, False
    )
    try:
        settle(window)
        assert window._table.font().pointSize() == commander.MAX_OUTPUT_FONT_SIZE
    finally:
        window.shut_down()
        QApplication.processEvents()


def test_an_older_runs_result_does_not_replace_the_unusable_failure(
    window, config, children
):
    window.show_usage_explorer.click()
    explorer = window._usage_explorer
    settle(explorer)
    rows = [cells(explorer, row) for row in range(explorer._model.rowCount())]
    crumbs = explorer.breadcrumb_text()
    # A slow run in flight, then the properties break and another is requested
    children.answer = lambda command, args: (*usage_answer(command, args)[:3], 1.0)
    explorer._rerun()
    wait_for(lambda: explorer._runner.running())
    window.properties.setPlainText("'common.requestTimeout=30")
    explorer._rerun()
    # Wait for the slow child to finish; its result is the older request's
    time.sleep(1.3)
    wait_for(lambda: not explorer._runner._runs)
    QApplication.processEvents()
    assert explorer._notes.text().startswith("The Properties field cannot be split: ")
    assert explorer._error_showing
    assert [cells(explorer, row) for row in range(explorer._model.rowCount())] == rows
    assert explorer.breadcrumb_text() == crumbs


def heading_option() -> QStyleOptionHeader:
    option = QStyleOptionHeader()
    option.rect = QRect(0, 0, 120, 30)
    option.text = "Total (h:mm)"
    option.fontMetrics = QFontMetrics(QFont())
    return option


def test_on_windows_a_heading_has_room_above_for_the_sort_chevron(qapp, monkeypatch):
    # The Windows styles ('windowsvista', 'windows11') draw it at the top,
    # centred; neither exists off Windows, so the plain one stands in
    base = QStyleFactory.create("Windows")
    monkeypatch.setattr(
        usage_explorer, "SORT_CHEVRON_ABOVE_STYLES", frozenset({"windows"})
    )
    style = usage_explorer._GridStyle(False, base_name="Windows")
    option = heading_option()
    content = QSize(80, 20)
    kind = QStyle.ContentsType.CT_HeaderSection
    room = usage_explorer.SORT_CHEVRON_ROOM
    assert (
        style.sizeFromContents(kind, option, content, None).height()
        == base.sizeFromContents(kind, option, content, None).height() + room
    )
    label = QStyle.SubElement.SE_HeaderLabel
    assert (
        style.subElementRect(label, option, None).top()
        == base.subElementRect(label, option, None).top() + room
    )


def test_other_styles_keep_their_headings(qapp, monkeypatch):
    base = QStyleFactory.create("Windows")
    monkeypatch.setattr(usage_explorer, "SORT_CHEVRON_ABOVE_STYLES", frozenset())
    style = usage_explorer._GridStyle(False, base_name="Windows")
    option = heading_option()
    kind = QStyle.ContentsType.CT_HeaderSection
    assert style.sizeFromContents(kind, option, QSize(80, 20), None) == (
        base.sizeFromContents(kind, option, QSize(80, 20), None)
    )


def test_the_heading_has_the_tables_style(explorer):
    header = explorer._table.horizontalHeader()
    assert header.style() is explorer._grid_style
    explorer.set_dark(True)
    assert header.style() is explorer._grid_style


def test_the_runner_reads_the_progress_as_it_arrives(runner, children):
    children.scripts = [PROGRESS_SCRIPT]
    progress: list = []
    results: list = []
    runner.progress.connect(progress.append)
    runner.finished.connect(results.append)
    runner.run([])
    wait_for(lambda: results)
    # The progress asked for, read line by line, and kept out of the warnings
    assert progress == [None, 23_400_000]
    [result] = results
    assert result.document == {"asked": "1"}
    assert result.warnings == ["WARNING: kept"]


def test_the_wait_says_how_far_the_fetch_has_got(explorer):
    explorer._runner.progress.emit(None)
    explorer._show_elapsed()
    assert explorer._overlay_text.text().startswith(
        "Waiting for the Platform to build the report…"
    )
    explorer._runner.progress.emit(23_400_000)
    explorer._show_elapsed()
    assert explorer._overlay_text.text().startswith("Downloading the report… 23.4 MB")
    # A new request starts again from yd usage running
    explorer._refresh.click()
    explorer._show_elapsed()
    assert explorer._overlay_text.text().startswith("Running yd usage…")
    settle(explorer)


def test_the_calendars_weekends_are_plain(explorer):
    explorer._from_pick.menu().aboutToShow.emit()
    calendar = explorer._from_calendar
    weekday = calendar.weekdayTextFormat(Qt.DayOfWeek.Monday)
    for day in (Qt.DayOfWeek.Saturday, Qt.DayOfWeek.Sunday):
        assert calendar.weekdayTextFormat(day) == weekday


def test_a_day_chosen_from_the_calendar_starts_the_window(explorer):
    explorer._from_calendar.clicked.emit(QDate(2026, 10, 1))
    assert explorer._from.text() == "2026-10-01 00:00 UTC"
    assert explorer._preset.currentText() == "Custom"
    assert explorer._fetch_overlay.isVisible()


def test_a_day_chosen_for_until_ends_the_window_at_its_end(explorer):
    explorer._until_calendar.clicked.emit(QDate(2026, 10, 31))
    assert explorer._until.text() == "2026-11-01 00:00 UTC"
    assert explorer._fetch_overlay.isVisible()


def test_the_calendar_opens_at_the_fields_day(explorer):
    explorer._from.setText("2026-10-05 00:00 UTC")
    explorer._from_pick.menu().aboutToShow.emit()
    assert explorer._from_calendar.selectedDate() == QDate(2026, 10, 5)
    explorer._until.setText("2026-11-01 00:00 UTC")
    explorer._until_pick.menu().aboutToShow.emit()
    assert explorer._until_calendar.selectedDate() == QDate(2026, 10, 31)
    # A field no day can be read from opens at today
    explorer._from.setText("7 days ago")
    explorer._from_pick.menu().aboutToShow.emit()
    assert explorer._from_calendar.selectedDate() == QDate.currentDate()


def test_forward_reenters_the_level_back_left(explorer, children):
    assert not explorer._forward.isEnabled()
    double_click_row(explorer, 0)
    settle(explorer)
    explorer._back.click()
    settle(explorer)
    assert explorer._forward.isEnabled()
    explorer._forward.click()
    settle(explorer)
    assert wheres(usage_args(children)) == ["namespace==team-render"]
    assert not explorer._forward.isEnabled()


def test_forward_reenters_the_levels_a_crumb_left_one_at_a_time(explorer, children):
    for _ in range(2):
        double_click_row(explorer, 0)
        settle(explorer)
    deepest = explorer.breadcrumb_text()
    explorer._breadcrumb.buttons[0].click()
    settle(explorer)
    explorer._forward.click()
    settle(explorer)
    assert wheres(usage_args(children)) == ["namespace==team-render"]
    assert explorer._forward.isEnabled()
    explorer._forward.click()
    settle(explorer)
    assert explorer.breadcrumb_text() == deepest
    assert not explorer._forward.isEnabled()


def test_another_step_clears_forward(explorer, children):
    double_click_row(explorer, 0)
    settle(explorer)
    explorer._back.click()
    settle(explorer)
    click_heading(explorer, "Running")
    settle(explorer)
    assert not explorer._forward.isEnabled()


def test_forward_has_its_keys(explorer, children):
    double_click_row(explorer, 0)
    settle(explorer)
    explorer._back.click()
    settle(explorer)
    explorer._forward_shortcut.activated.emit()
    settle(explorer)
    assert wheres(usage_args(children)) == ["namespace==team-render"]
    keys = {k.toString() for k in explorer._forward_shortcut.keys()}
    assert "Alt+Right" in keys


def test_another_configuration_clears_forward(explorer, children):
    double_click_row(explorer, 0)
    settle(explorer)
    explorer._back.click()
    settle(explorer)
    explorer.reset("Usage Explorer — other.toml")
    assert not explorer._forward.isEnabled()


def test_the_table_reads_in_the_windows_font_with_its_figures_aligned(explorer):
    def check(font: QFont) -> None:
        assert font.family() == QApplication.font().family()
        if hasattr(QFont, "setFeature"):
            assert font.isFeatureSet(QFont.Tag("tnum"))
            assert font.featureValue(QFont.Tag("tnum")) == 1

    check(explorer._table.font())
    # Zoomed, the same font larger
    size = explorer._table.font().pointSize()
    explorer._zoom(1)
    check(explorer._table.font())
    assert explorer._table.font().pointSize() == size + 1


def filled(explorer) -> bool:
    """
    Whether the visible columns are exactly as wide as the table's viewport,
    or, where their contents need more (wider fonts, more columns), each as
    wide as its contents: never squeezed.
    """
    table = explorer._table
    header = table.horizontalHeader()
    visible = [
        c for c in range(explorer._model.columnCount()) if not table.isColumnHidden(c)
    ]
    widths = sum(header.sectionSize(c) for c in visible)
    natural = sum(explorer._natural_widths[c] for c in visible)
    return widths == max(natural, table.viewport().width())


def test_the_columns_fill_the_tables_width(explorer, children):
    assert filled(explorer)
    # Narrow, every column keeps its contents' width
    explorer.resize(400, 640)
    QApplication.processEvents()
    assert filled(explorer)
    explorer.resize(1400, 640)
    QApplication.processEvents()
    assert filled(explorer)
    explorer._show_column("pending", True)
    QApplication.processEvents()
    assert filled(explorer)
    explorer._zoom(1)
    QApplication.processEvents()
    assert filled(explorer)
    double_click_row(explorer, 0)
    settle(explorer)
    assert filled(explorer)


def test_the_fields_calendar_icon_opens_its_calendar(explorer):
    assert explorer._from_pick in explorer._from.actions()
    explorer._from_pick.trigger()
    menu = QApplication.activePopupWidget()
    try:
        assert menu is explorer._from_pick.menu()
    finally:
        if menu is not None:
            menu.close()


def test_the_row_count_is_beneath_the_table(explorer):
    count = explorer._row_count
    assert count.isVisible() and count.text() == "2 rows"
    frame = explorer._table.parentWidget()
    below_table = frame.mapTo(explorer, frame.rect().bottomLeft()).y()
    above_notes = explorer._notes.mapTo(explorer, explorer._notes.rect().topLeft()).y()
    top = count.mapTo(explorer, count.rect().topLeft()).y()
    assert below_table <= top < above_notes
    # It follows the view: a level drilled into counts its own rows
    double_click_row(explorer, 0)
    settle(explorer)
    assert count.text() == "2 rows"


def test_an_empty_view_counts_no_rows(explorer, children):
    children.answer = lambda c, a: (json.dumps(document(["namespace"], [])), "", 0, 0)
    explorer._refresh.click()
    settle(explorer)
    assert not explorer._row_count.isVisible()


def _right_edge(explorer, widget) -> int:
    return widget.mapTo(explorer, QPoint(widget.width(), 0)).x()


def test_the_namespace_box_is_sized_for_a_namespace_not_the_row(explorer):
    box = explorer._namespace
    width = box.width()
    assert width >= box.fontMetrics().horizontalAdvance("x" * NAMESPACE_BOX_CHARS)

    # A wider window widens the gap after it, never the box
    explorer.resize(1600, 640)
    QApplication.processEvents()
    assert box.width() == width


def test_refresh_lines_up_under_kept_reports(explorer):
    assert _right_edge(explorer, explorer._refresh) == _right_edge(
        explorer, explorer._kept
    )


def test_the_namespace_list_opens_wide_enough_for_the_longest(explorer):
    longest = "n" * 60
    explorer._on_namespaces(
        RunResult(
            request=0,
            document=[{"namespace": "team-render"}, {"namespace": longest}],
            exit_code=0,
            error="",
            arguments=[],
        )
    )
    view = explorer._namespace.view()
    assert view.minimumWidth() >= view.fontMetrics().horizontalAdvance(longest)


def test_a_namespace_too_long_for_the_box_is_named_in_its_tooltip(explorer):
    box = explorer._namespace
    longest = "n" * 60
    box.setCurrentText(longest)
    assert longest in box.toolTip()
    box.setCurrentText("team-render")
    assert "team-render" not in box.toolTip()


def select_rows(explorer, rows: list[int]) -> None:
    selection = explorer._table.selectionModel()
    selection.clearSelection()
    for row in rows:
        selection.select(
            explorer._model.index(row, 0), QItemSelectionModel.SelectionFlag.Select
        )


def test_several_rows_selected_are_drilled_into_together(explorer, children):
    select_rows(explorer, [0, 1])
    row_menu(explorer, 0)["Drill Into 'team-render, team-sim'"].trigger()
    settle(explorer)
    args = usage_args(children)
    assert wheres(args) == ["namespace==team-render", "namespace==team-sim"]
    assert value_of(args, "--by") == "cr"
    assert explorer.breadcrumb_text() == f"All{CRUMB_SEPARATOR}team-render, team-sim"


def test_a_row_outside_the_selection_is_drilled_into_alone(explorer):
    select_rows(explorer, [1])
    assert "Drill Into 'team-render'" in row_menu(explorer, 0)


def test_the_total_row_selected_is_no_value_to_drill_into(explorer):
    select_rows(explorer, [0, explorer._model.rowCount() - 1])
    assert "Drill Into 'team-render'" in row_menu(explorer, 0)


def test_a_key_of_several_filters_to_the_selected_rows_values(explorer, children):
    def answer(command, args):
        if value_of(args, "--by") == "namespace,region" and not wheres(args):
            groups = [
                group({"namespace": "team-render", "region": "eu"}, 1, 1.0, 0.0, 1.0),
                group({"namespace": "team-sim", "region": "us"}, 1, 1.0, 0.0, 1.0),
            ]
            body = document(["namespace", "region"], groups)
            return json.dumps(body), "", 0, 0
        return usage_answer(command, args)

    children.answer = answer
    tick(explorer, "region")
    settle(explorer)
    select_rows(explorer, [0, 1])
    menu = row_menu(explorer, 0, 1)
    # Their keys' values matched key by key would take in rows not chosen
    assert not any(text.startswith("Drill Into") for text in menu)
    menu["Filter to 'eu, us'"].trigger()
    settle(explorer)
    args = usage_args(children)
    assert value_of(args, "--by") == "namespace"
    assert wheres(args) == ["region==eu", "region==us"]


def save_zip_to(explorer, path, monkeypatch) -> list[dict]:
    asked: list[dict] = []

    def save_file(**kwargs):
        asked.append(kwargs)
        return None if path is None else str(path)

    monkeypatch.setattr(explorer._file_dialogs, "save_file", save_file)
    explorer._export_zip_action.trigger()
    return asked


def test_export_saves_the_reports_zip(explorer, tmp_path, monkeypatch):
    kept = tmp_path / "kept" / "report.zip"
    kept.parent.mkdir()
    kept.write_bytes(b"the report")
    explorer._shown_document["reportFile"] = str(kept)
    target = tmp_path / "saved.zip"
    asked = save_zip_to(explorer, target, monkeypatch)
    assert target.read_bytes() == b"the report"
    # Named by the report's window
    assert os.path.basename(asked[0]["directory"]) == (
        "usage-report-20261118-1502-to-20261125-1502.zip"
    )
    assert explorer.log_lines[-1] == f"Saved the usage report's zip to '{target}'"


def test_a_reports_zip_that_cannot_be_saved_is_said(explorer, tmp_path, monkeypatch):
    explorer._shown_document["reportFile"] = str(tmp_path / "gone.zip")
    save_zip_to(explorer, tmp_path / "saved.zip", monkeypatch)
    assert not (tmp_path / "saved.zip").exists()
    assert "Could not save the usage report's zip" in explorer.log_lines[-1]
    assert "Could not save the usage report's zip" in explorer._notes.toPlainText()


LONG_TRAIL = (
    Level(("namespace",)),
    Level(("cr",), (("namespace", "x"),), "image-processing-production-eu-west"),
    Level(
        ("instance-type",),
        (("cr", "x"),),
        "thumbnails-nightly-render-batch-2026-11-28-overnight-run",
    ),
    Level(("instance-id",), (("instance-type", "x"),), "g4dn.xlarge, p3.2xlarge"),
)


def test_a_longer_breadcrumb_never_widens_the_window(explorer):
    # A trail asks for its first crumb, '…' and CRUMB_MIN_CHARS of the level
    # shown, however long its labels: three times as long asks for no more
    explorer._show_breadcrumb(LONG_TRAIL)
    QApplication.processEvents()
    width = explorer.minimumSizeHint().width()
    longer = (
        LONG_TRAIL[0],
        *(replace(level, label=level.label * 3) for level in LONG_TRAIL[1:]),
    )
    explorer._show_breadcrumb(longer)
    QApplication.processEvents()
    assert explorer.minimumSizeHint().width() == width


def test_the_level_shown_stays_in_sight_at_the_narrowest(explorer):
    explorer._show_breadcrumb(LONG_TRAIL)
    explorer.resize(explorer.minimumSizeHint().width(), 640)
    QApplication.processEvents()
    bar = explorer._breadcrumb
    assert bar.buttons[0].isVisible() and bar.more.isVisible()
    assert bar.current.isVisible()
    assert len(bar.current.text()) >= CRUMB_MIN_CHARS
    assert LONG_TRAIL[-1].label in bar.current.toolTip()


def test_a_long_crumb_is_shortened_and_named_whole_in_its_tooltip(explorer):
    explorer._show_breadcrumb(LONG_TRAIL)
    button = explorer._breadcrumb.buttons[2]
    assert len(button.text()) == CRUMB_LABEL_CHARS
    assert "…" in button.text()
    assert LONG_TRAIL[2].label in button.toolTip()


def test_a_breadcrumb_too_long_for_the_window_hides_its_middle(explorer, children):
    explorer.resize(600, 640)
    explorer._show_breadcrumb(LONG_TRAIL)
    QApplication.processEvents()
    bar = explorer._breadcrumb
    assert bar.buttons[0].isVisible()  # All
    assert bar.current.isVisible()  # where you are
    assert bar.more.isVisible()
    hidden = [b for b in bar.buttons if not b.isVisible()]
    assert hidden
    # The levels hidden are one click away, named whole, in order
    actions = bar.more.menu().actions()
    assert [a.text() for a in actions] == [
        LONG_TRAIL[bar.buttons.index(b)].label for b in hidden
    ]
    # Room for every crumb at its longest, in this platform's font (the
    # Windows runner's is far wider than macOS's)
    longest = bar.fontMetrics().horizontalAdvance("W" * CRUMB_LABEL_CHARS)
    explorer.resize(explorer.width() + len(LONG_TRAIL) * longest, 640)
    QApplication.processEvents()
    assert not bar.more.isVisible()
    assert all(b.isVisible() for b in bar.buttons)


def test_a_hidden_level_is_gone_back_to_from_the_more_menu(explorer):
    bar = explorer._breadcrumb
    clicked: list[int] = []
    bar.clicked.connect(clicked.append)
    explorer.resize(600, 640)
    bar.set_levels(["All", "a" * 40, "b" * 40, "c" * 40])
    QApplication.processEvents()
    actions = bar.more.menu().actions()
    assert actions[0].text() == "a" * 40
    actions[0].trigger()
    assert clicked == [1]


def test_refresh_says_what_it_refreshes(explorer):
    assert explorer._refresh.text() == "Refresh Report"


def test_estimated_cost_sits_beside_refresh_report(explorer):
    explorer.resize(1600, 640)
    QApplication.processEvents()
    cost, refresh = explorer._cost, explorer._refresh
    gap = refresh.mapTo(explorer, QPoint()).x() - _right_edge(explorer, cost)
    assert 0 <= gap <= 20


def test_a_crumb_of_several_values_names_every_one_in_its_tooltip(explorer):
    many = Level(
        ("cr",),
        tuple(("namespace", f"team-{n}") for n in "abcd"),
        "team-a, team-b and 2 more",
        full_label="team-a, team-b, team-c, team-d",
    )
    explorer._show_breadcrumb((Level(("namespace",)), many, LONG_TRAIL[-1]))
    assert "team-a, team-b, team-c, team-d" in explorer._breadcrumb.buttons[1].toolTip()


def test_a_key_drilled_into_with_several_values_may_be_totalled_by(explorer, children):
    select_rows(explorer, [0, 1])
    row_menu(explorer, 0)["Drill Into 'team-render, team-sim'"].trigger()
    settle(explorer)
    offered = [a.text() for a in explorer._total_by.menu().actions()]
    assert "Namespace" in offered


def counting_answer(command, args):
    """
    The fake CLI, '--status' honoured: the document names the statuses
    counted and its figures hold those alone.
    """
    out, err, code, delay = usage_answer(command, args)
    chosen = value_of(args, "--status")
    if command == "yd list" or "--reports" in args or not chosen:
        return out, err, code, delay
    body = json.loads(out)
    statuses = chosen.split(",")
    body["statuses"] = statuses
    for row in [*body["groups"], body["total"]]:
        for figures in (row["seconds"], row["hours"]):
            for key in list(figures):
                if key != "total" and key not in statuses:
                    del figures[key]
    return json.dumps(body), err, code, delay


def tick_statuses(explorer, *labels: str) -> None:
    menu = explorer._statuses.menu()
    for label in labels:
        [action] = [a for a in menu.actions() if a.text() == label]
        action.trigger()
    menu.aboutToHide.emit()


def headings_shown(explorer) -> list[str]:
    model = explorer._model
    return [
        model.headerData(c, Qt.Orientation.Horizontal)
        for c in range(model.columnCount())
    ]


def test_every_status_is_counted_at_first(explorer, children):
    assert "--status" not in usage_args(children)
    assert explorer._statuses.text() == "All statuses"
    assert all(a.isChecked() for a in explorer._statuses.menu().actions())


def test_unticking_statuses_counts_the_rest_on_the_same_report(explorer, children):
    children.answer = counting_answer
    tick_statuses(explorer, "Stopped", "Pending", "Stopping", "Terminating", "Unknown")
    settle(explorer)
    args = usage_args(children)
    assert value_of(args, "--status") == "running"
    # The report shown regrouped, not fetched again
    assert (value_of(args, "--from"), value_of(args, "--until")) == (
        FROM_TEXT,
        UNTIL_TEXT,
    )
    assert explorer._statuses.text() == "Running"
    shown = headings_shown(explorer)
    assert "Running (h:mm)" in shown and "Stopped (h:mm)" not in shown


def test_the_last_status_stays_ticked(explorer, children):
    labels = ["Pending", "Running", "Stopping", "Stopped", "Terminating", "Unknown"]
    tick_statuses(explorer, *labels)
    settle(explorer)
    ticked_now = [
        a.text() for a in explorer._statuses.menu().actions() if a.isChecked()
    ]
    assert ticked_now == ["Unknown"]


def test_a_sort_by_a_status_no_longer_counted_is_dropped(explorer, children):
    children.answer = counting_answer
    click_heading(explorer, "Stopped")
    settle(explorer)
    assert value_of(usage_args(children), "--sort") == "stopped"
    tick_statuses(explorer, "Stopped")
    settle(explorer)
    args = usage_args(children)
    assert "stopped" not in (value_of(args, "--sort") or "")


def test_a_status_not_counted_cannot_be_shown_as_a_column(explorer, children):
    children.answer = counting_answer
    tick_statuses(explorer, "Stopped")
    settle(explorer)
    menu = explorer._columns.menu()
    menu.aboutToShow.emit()
    [stopped] = [a for a in menu.actions() if a.text() == figure_heading("stopped")]
    assert not stopped.isEnabled()
    [running] = [a for a in menu.actions() if a.text() == figure_heading("running")]
    assert running.isEnabled()


def test_without_running_time_no_cost_is_asked_for_and_the_notes_say_why(
    explorer, children
):
    children.answer = counting_answer
    tick_statuses(explorer, "Running", "Stopped", "Stopping", "Terminating", "Unknown")
    settle(explorer)
    args = usage_args(children)
    assert value_of(args, "--status") == "pending"
    assert "--cost" not in args
    assert not any(h.startswith("Est. cost") for h in headings_shown(explorer))
    assert NOT_COSTED_NOTE in explorer._notes.toPlainText()
    # The checkbox keeps what was chosen, for when Running is counted again
    assert explorer._cost.isChecked()


def test_a_status_counted_alone_heads_the_total_column(explorer, children):
    children.answer = counting_answer
    tick_statuses(explorer, "Running", "Stopped", "Stopping", "Terminating", "Unknown")
    settle(explorer)
    shown = headings_shown(explorer)
    assert "Pending (h:mm)" in shown
    assert "Total (h:mm)" not in shown
    assert shown.count("Pending (h:mm)") == 1


def test_a_sort_by_the_status_counted_alone_is_dropped(explorer, children):
    children.answer = counting_answer
    click_heading(explorer, "Running")
    settle(explorer)
    assert value_of(usage_args(children), "--sort") == "running"
    tick_statuses(explorer, "Stopped", "Pending", "Stopping", "Terminating", "Unknown")
    settle(explorer)
    assert "running" not in (value_of(usage_args(children), "--sort") or "")


def test_the_total_column_follows_the_status_columns(explorer):
    for key in STATUS_COLUMNS:
        explorer._show_column(key, True)
    shown = headings_shown(explorer)
    total = shown.index("Total (h:mm)")
    assert all(shown.index(f"{heading(k)} (h:mm)") < total for k in STATUS_COLUMNS)
    assert shown.index("Stopped (h:mm)") < shown.index("Pending (h:mm)")
    labels = [a.text() for a in _column_menu_actions(explorer)]
    assert labels.index("Unknown") < labels.index("Total")


def _column_menu_actions(explorer):
    menu = explorer._columns.menu()
    menu.aboutToShow.emit()
    return [a for a in menu.actions() if not a.isSeparator()]


def heading_menu(explorer, name: str) -> dict:
    """
    The right-click menu of a heading, by its actions' texts.
    """
    menu = explorer._column_menu(column_of(explorer, name))
    return {a.text(): a for a in menu.actions() if not a.isSeparator()}


def visible_headings(explorer) -> list[str]:
    return [
        h
        for column, h in enumerate(headings_shown(explorer))
        if not explorer._table.isColumnHidden(column)
    ]


def test_a_figure_column_does_not_move_as_yd_usage_prints_them_in_order(explorer):
    menu = heading_menu(explorer, "Running (h:mm)")
    assert not any(text.startswith("Move") for text in menu)
    assert "Remove 'Running (h:mm)'" not in menu


def test_a_figure_column_is_hidden_from_its_headings_menu(explorer):
    heading_menu(explorer, "Stopped (h:mm)")["Hide 'Stopped (h:mm)'"].trigger()
    assert "Stopped (h:mm)" not in visible_headings(explorer)
    assert "stopped" in explorer._hidden
    # The cost column comes and goes with Estimated cost alone
    assert not heading_menu(explorer, "Est. cost (USD)")[
        "Hide 'Est. cost (USD)'"
    ].isEnabled()


def test_a_grouping_column_is_removed_by_regrouping(explorer, children):
    tick(explorer, "region")
    settle(explorer)
    heading_menu(explorer, "Namespace")["Remove 'Namespace'"].trigger()
    settle(explorer)
    assert value_of(usage_args(children), "--by") == "region"
    # The last key removed totals by nothing, as Total by does
    heading_menu(explorer, "Region")["Remove 'Region'"].trigger()
    settle(explorer)
    assert value_of(usage_args(children), "--by") == "none"


def total_alone(explorer, children) -> None:
    """
    The top level totalled by nothing: the last key unticked.
    """
    tick(explorer, "namespace")
    settle(explorer)
    assert value_of(usage_args(children), "--by") == "none"


def test_a_level_by_nothing_shows_the_total_row_alone(explorer, children):
    total_alone(explorer, children)
    model = explorer._model
    assert model.rowCount() == 1 and model.is_total(0)
    assert cells(explorer, 0)[:2] == ["Total", "20"]
    assert model.heading(0) == ""
    assert explorer._total_by.text() == "None"
    assert ticked(explorer) == []
    assert not explorer._row_count.isVisible()
    assert "--by none" in explorer._command_line.text()
    # Find has no key column to look in
    assert not explorer._find.isEnabled()
    # Nothing to drill into
    started = len(children.started)
    double_click_row(explorer, 0)
    QApplication.processEvents()
    assert len(children.started) == started
    # A key ticked subdivides it again
    tick(explorer, "region")
    settle(explorer)
    assert value_of(usage_args(children), "--by") == "region"
    assert explorer._total_by.text() == "Region"
    assert explorer._find.isEnabled()


def test_the_total_label_column_neither_moves_nor_is_removed(explorer, children):
    total_alone(explorer, children)
    menu = explorer._column_menu(0)
    texts = [a.text() for a in menu.actions() if not a.isSeparator()]
    assert not any(text.startswith(("Move", "Remove", "Hide")) for text in texts)
    # Its heading sorts by nothing
    assert explorer._model.sort_key(0) is None


def test_the_total_row_alone_is_exported_whatever_include_total_says(
    explorer, children, tmp_path, monkeypatch
):
    total_alone(explorer, children)
    explorer._export_total.setChecked(False)
    target = tmp_path / "usage.csv"
    export_to(explorer, target, monkeypatch)
    rows = read_csv(target)
    assert len(rows) == 2
    assert rows[0][0] == "" and rows[1][:2] == ["Total", "20"]


def test_a_pdf_of_the_total_row_alone(explorer, children, tmp_path, monkeypatch):
    total_alone(explorer, children)
    target = tmp_path / "usage.pdf"
    export_pdf_to(explorer, target, monkeypatch)
    assert target.read_bytes().startswith(b"%PDF")


def test_a_grouping_column_moves_by_regrouping(explorer, children):
    tick(explorer, "region")
    settle(explorer)
    heading_menu(explorer, "Region")["Move 'Region' Left"].trigger()
    settle(explorer)
    assert value_of(usage_args(children), "--by") == "region,namespace"
    menu = heading_menu(explorer, "Region")
    assert not menu["Move 'Region' Left"].isEnabled()
    # A grouping column never moves among the figures
    assert not heading_menu(explorer, "Namespace")["Move 'Namespace' Right"].isEnabled()


def columns_of(explorer) -> str | None:
    """
    The --columns value on the command line shown, None for none.
    """
    words = explorer._command_line.text().split()
    return words[words.index("--columns") + 1] if "--columns" in words else None


def test_the_default_columns_need_no_columns_option(explorer):
    assert columns_of(explorer) is None


def test_a_hidden_column_is_on_the_command_line(explorer, children):
    started = len(children.started)
    explorer._show_column("stopped", False)
    assert columns_of(explorer) == "instances,running,total,cost,share"
    # Shown again: the default once more
    explorer._show_column("stopped", True)
    assert columns_of(explorer) is None
    # The command line changes with nothing run
    assert len(children.started) == started


def test_a_status_column_shown_is_on_the_command_line(explorer):
    explorer._show_column("pending", True)
    assert columns_of(explorer) == "instances,running,stopped,pending,total,cost,share"


def test_statuses_counted_but_hidden_are_left_off_the_command_line(explorer, children):
    children.answer = counting_answer
    tick_statuses(explorer, "Stopped", "Stopping", "Terminating", "Unknown")
    settle(explorer)
    # yd usage --status pending,running shows Pending by default; the
    # explorer hides it, so says which columns it shows
    assert columns_of(explorer) == "instances,running,total,cost,share"


def test_the_last_figure_column_cannot_be_hidden(explorer, children):
    explorer._cost.click()
    settle(explorer)
    for key in ("instances", "running", "stopped", "share"):
        explorer._show_column(key, False)
    assert visible_headings(explorer)[-1] == "Total (h:mm)"
    explorer._show_column("total", False)
    assert "Total (h:mm)" in visible_headings(explorer)
    menu = heading_menu(explorer, "Total (h:mm)")
    assert not menu["Hide 'Total (h:mm)'"].isEnabled()
    assert not menu["Total"].isEnabled()


def test_a_reports_namespaces_the_listing_lacks_are_added_ad_hoc(
    qapp, children, tmp_path
):
    # The Platform lists team-render alone; the report names team-sim too
    def answer(command, args):
        if command == "yd list":
            return json.dumps(NAMESPACES[:1]), "", 0, 0
        out, err, code, delay = usage_answer(command, args)
        if is_view(command, args):
            body = json.loads(out)
            body["reportNamespaces"] = ["team-render", "team-sim"]
            out = json.dumps(body)
        return out, err, code, delay

    children.answer = answer
    window = UsageExplorer(
        "t", lambda: str(tmp_path), lambda: list(BASE_ARGS), QFont(), False
    )
    window.resize(1000, 640)
    window.show()
    settle(window)
    try:
        combo = window._namespace
        assert [combo.itemText(i) for i in range(combo.count())] == [
            "All namespaces",
            "team-render",
        ]
        fetch(window)
        assert [combo.itemText(i) for i in range(combo.count())] == [
            "All namespaces",
            "team-render",
            "team-sim (ad-hoc)",
        ]
        # Chosen, an ad-hoc namespace is asked for by its name alone
        window._kept_items = []
        combo.setCurrentIndex(2)
        combo.activated.emit(2)
        fetch(window)
        assert value_of(usage_args(children), "-n") == "team-sim"
        # A new configuration starts from its own listing again
        window.reset("u")
        settle(window)
        assert [combo.itemText(i) for i in range(combo.count())] == [
            "All namespaces",
            "team-render",
        ]
    finally:
        window.shut_down()


def test_namespace_of_drops_the_ad_hoc_suffix():
    assert namespace_of("team-sim (ad-hoc)") == "team-sim"
    assert namespace_of(" team-sim ") == "team-sim"


@pytest.fixture
def unfetched(qapp, children, tmp_path):
    """
    An explorer as `yd usage --explorer` opens it: nothing fetched yet.
    """
    children.answer = usage_answer
    window = UsageExplorer(
        "Usage Explorer — config.toml",
        lambda: str(tmp_path),
        lambda: list(BASE_ARGS),
        QFont(),
        False,
    )
    window.resize(1000, 640)
    window.show()
    settle(window)
    yield window
    if not sip.isdeleted(window):
        window.shut_down()
    QApplication.processEvents()


DRILLED_START = StartView(
    Scope("2 days ago", "now", None, True),
    (
        Level(("namespace",)),
        Level(
            ("cr",), (("namespace", "team-render"),), "team-render", sort=("running",)
        ),
    ),
    frozenset({"share"}),
    refresh=True,
)


def test_start_requests_the_view_given(unfetched, children):
    unfetched.start(DRILLED_START)
    settle(unfetched)
    assert usage_args(children) == view_args(
        DRILLED_START.scope, list(DRILLED_START.levels), refresh=True
    )
    assert not unfetched._fetch_overlay.isVisible()
    assert (unfetched._from.text(), unfetched._until.text()) == ("2 days ago", "now")
    assert unfetched._preset.currentText() == "Custom"
    assert unfetched._namespace.currentText() == "All namespaces"
    assert unfetched._cost.isChecked()
    assert unfetched.breadcrumb_text() == f"All{CRUMB_SEPARATOR}team-render"
    assert cells(unfetched, 0)[0] == "render-nightly"
    # Back goes up the crumbs the start made
    assert unfetched._back.isEnabled()


def test_start_names_a_preset_window_by_its_preset(unfetched, children):
    unfetched.start(
        StartView(Scope("30 days ago", "now", None, False), (Level(("namespace",)),))
    )
    settle(unfetched)
    assert unfetched._preset.currentText() == "Last 30 days"
    assert not unfetched._cost.isChecked()


def test_start_hides_columns_without_remembering(
    unfetched, children, commander_dialog_settings
):
    remembered = commander_dialog_settings.value(SETTING_EXPLORER_HIDDEN_COLUMNS)
    unfetched.start(DRILLED_START)
    settle(unfetched)
    assert unfetched._table.isColumnHidden(unfetched._model.figure_column("share"))
    assert not unfetched._table.isColumnHidden(column_of(unfetched, "Running"))
    assert (
        commander_dialog_settings.value(SETTING_EXPLORER_HIDDEN_COLUMNS) == remembered
    )


def test_start_ticks_the_statuses(unfetched, children):
    statuses = ("running", "stopped")
    unfetched.start(
        StartView(
            Scope("7 days ago", "now", None, False, statuses=statuses),
            (Level(("namespace",)),),
        )
    )
    settle(unfetched)
    assert value_of(usage_args(children), "--status") == "running,stopped"
    assert unfetched._statuses.text() == statuses_text(statuses)
    ticked = [
        action.data()
        for action in unfetched._statuses.menu().actions()
        if action.isChecked()
    ]
    assert ticked == list(statuses)


def test_a_column_shown_after_a_start_remembers_only_that_column(
    unfetched, children, commander_dialog_settings
):
    unfetched.start(DRILLED_START)
    settle(unfetched)
    unfetched._show_column("running", False)
    # The start's hidden Share stays out of what is remembered
    remembered = set(STATUS_COLUMNS) | {"running"}
    assert commander_dialog_settings.value(SETTING_EXPLORER_HIDDEN_COLUMNS) == (
        ",".join(key for key in HIDEABLE_COLUMNS if key in remembered)
    )
    assert unfetched._table.isColumnHidden(unfetched._model.figure_column("share"))


def test_select_puts_the_remembered_columns_back_after_a_start(unfetched, children):
    unfetched.start(DRILLED_START)
    settle(unfetched)
    unfetched.reset("Usage Explorer — other.toml")
    assert unfetched._hidden == set(STATUS_COLUMNS)


def test_a_start_leaves_the_remembered_cost(
    unfetched, children, commander_dialog_settings
):
    unfetched.start(
        StartView(Scope("7 days ago", "now", None, False), (Level(("namespace",)),))
    )
    settle(unfetched)
    assert not unfetched._cost.isChecked()
    assert commander_dialog_settings.value(SETTING_EXPLORER_COST, True, type=bool)
    # A cost the user ticks is remembered, as ever
    unfetched._cost.click()
    settle(unfetched)
    assert commander_dialog_settings.value(SETTING_EXPLORER_COST, type=bool)


def test_a_failed_start_is_fetched_again_as_given(unfetched, children):
    failed = []

    def answer(command, args):
        if is_view(command, args) and not failed:
            failed.append(args)
            return "", "ERROR: timed out", 1, 0
        return usage_answer(command, args)

    children.answer = answer
    unfetched.start(DRILLED_START)
    settle(unfetched)
    assert failed and unfetched._fetch_overlay.isVisible()
    fetch(unfetched)
    assert usage_args(children) == view_args(
        DRILLED_START.scope, list(DRILLED_START.levels)
    )
    assert unfetched.breadcrumb_text() == f"All{CRUMB_SEPARATOR}team-render"


# --- Import Report ----------------------------------------------------------


def choose_import(explorer, monkeypatch, path: str | None) -> list[dict]:
    """
    Click Import Report… with the dialog answering 'path' (None: dismissed),
    returning what the dialog was asked.
    """
    asked: list[dict] = []

    def select_file(**kwargs):
        asked.append(kwargs)
        return path

    monkeypatch.setattr(explorer._file_dialogs, "select_file", select_file)
    explorer._import.click()
    settle(explorer)
    return asked


def test_import_report_runs_the_import_and_shows_its_window(
    explorer, children, monkeypatch, tmp_path
):
    from yellowdog_cli.commander.usage_explorer import ALL_NAMESPACES
    from yellowdog_cli.utils.usage_text import window_time

    path = str(tmp_path / "downloads" / "file.zip")
    asked = choose_import(explorer, monkeypatch, path)
    assert asked[0]["file_pattern"] == "Zip files (*.zip)"
    [args] = [a for c, a in children.started if "--import" in a]
    assert args == [*BASE_ARGS, "--import", path, "--by", "none"]
    assert explorer._preset.currentText() == "Custom"
    assert explorer._from.text() == window_time(IMPORTED_FROM)
    assert explorer._until.text() == window_time(IMPORTED_UNTIL)
    assert explorer._namespace.currentText() == ALL_NAMESPACES
    # The view ran for the report's window, and Kept Reports was listed again
    assert value_of(usage_args(children), "--from") == window_time(IMPORTED_FROM)
    started = [a for _, a in children.started]
    imported_at = next(i for i, a in enumerate(started) if "--import" in a)
    assert any("--reports" in a for a in started[imported_at + 1 :])


def test_the_next_import_opens_where_the_last_was_chosen(
    explorer, children, monkeypatch, tmp_path
):
    downloads = tmp_path / "downloads"
    choose_import(explorer, monkeypatch, str(downloads / "file.zip"))
    asked = choose_import(explorer, monkeypatch, None)
    assert asked[0]["directory"] == str(downloads)


def test_a_dismissed_import_runs_nothing(explorer, children, monkeypatch):
    started = len(children.started)
    choose_import(explorer, monkeypatch, None)
    assert len(children.started) == started


def test_a_failed_import_is_said_and_logged(explorer, children, monkeypatch, tmp_path):
    def answer(command, args):
        if "--import" in args:
            return "", "ERROR : 'file.zip' is not a zip file\n", 1, 0
        return usage_answer(command, args)

    children.answer = answer
    shown = explorer._model.rowCount()
    choose_import(explorer, monkeypatch, str(tmp_path / "file.zip"))
    message = "'file.zip' is not a zip file"
    assert f"yd usage --import failed (exit 1): {message}" in explorer.log_lines
    assert message in explorer._notes.toPlainText()
    # The view shown stays
    assert explorer._model.rowCount() == shown


def test_an_imported_kept_report_says_so_in_its_tooltip(explorer):
    from yellowdog_cli.commander.usage_explorer import RunResult

    kept = [dict(KEPT[1], imported="file.zip")]
    explorer._on_reports(RunResult(0, kept, 0, "", ["--reports"]))
    [action] = explorer._kept.menu().actions()
    assert action.toolTip().startswith("Imported from file.zip 2026-11-25 15:02 UTC")


def test_import_report_has_a_tooltip(explorer):
    assert explorer._import.toolTip()


def test_a_filtered_import_says_what_it_was_downloaded_for():
    body = document(["namespace"], [group({"namespace": "yd-demo"}, 1, 1.0, 0.0, 1.0)])
    body.update(namespaces=["yd-demo"], imported="file2.zip")
    lines, _ = UsageExplorer._notes_of(body)
    assert (
        lines[0]
        == "Reporting on the 1 namespace the report was downloaded for: yd-demo"
    )


def test_the_hidden_buttons_beneath_the_table_take_no_room(explorer):
    """
    Show All and Details are laid out by their widget rects: on macOS a
    hidden push button still gives its row the style's 12px of layout
    margin, a blank band under the row count and above the report line.
    Offscreen the style has no such margin, so the attribute is what can
    be checked here; the band is measured on a real window.
    """
    for button in (explorer._show_all, explorer._details_button):
        assert button.testAttribute(Qt.WidgetAttribute.WA_LayoutUsesWidgetRect)
