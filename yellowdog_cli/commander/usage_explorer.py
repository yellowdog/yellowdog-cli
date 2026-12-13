"""
The Usage Explorer: a modeless window over `yd usage --json` (UsageExplorer),
drilling down a breadcrumb of views, each one a `yd usage` child process, and
its asynchronous runner (UsageRunner; also used for `yd list namespaces`). Not
command_running's _capture_json_document(), which blocks in a nested event
loop and drops stderr: the explorer is modeless and shows the CLI's error.
Commander groups, sorts and adds up nothing: every figure shown is the CLI's.
"""

import codecs
import csv
import json
import os
import shutil
import time
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from datetime import date, datetime, timezone
from functools import partial
from math import ceil
from typing import Any, cast

from PyQt6.QtCore import (
    QByteArray,
    QDate,
    QEvent,
    QModelIndex,
    QObject,
    QPoint,
    QPointF,
    QProcess,
    QRect,
    QRectF,
    QSize,
    Qt,
    QTimer,
    pyqtSignal,
)
from PyQt6.QtGui import (
    QAction,
    QCloseEvent,
    QColor,
    QFont,
    QFontMetrics,
    QIcon,
    QKeyEvent,
    QKeySequence,
    QMouseEvent,
    QPainter,
    QPaintEvent,
    QPalette,
    QPen,
    QPixmap,
    QShortcut,
    QTextOption,
)
from PyQt6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QCalendarWidget,
    QCheckBox,
    QComboBox,
    QDialog,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMenu,
    QProxyStyle,
    QPushButton,
    QSizePolicy,
    QStyle,
    QStyleFactory,
    QTableView,
    QTextEdit,
    QToolButton,
    QVBoxLayout,
    QWidget,
    QWidgetAction,
)

from yellowdog_cli._version import __version__
from yellowdog_cli.commander import file_dialogs
from yellowdog_cli.commander.branding import BRANDING_IMAGE_SIZE, branding_pixmap
from yellowdog_cli.commander.host import MACOS, cli_program
from yellowdog_cli.commander.output_model import EXECUTING
from yellowdog_cli.commander.output_pane import (
    ERROR_RGB_DARK,
    ERROR_RGB_LIGHT,
    MAX_OUTPUT_FONT_SIZE,
    MIN_OUTPUT_FONT_SIZE,
    TABLE_OUTLINE_RGB_DARK,
    TABLE_OUTLINE_RGB_LIGHT,
    copy_to_clipboard,
)
from yellowdog_cli.commander.processes import child_process
from yellowdog_cli.commander.usage_breadcrumb import CRUMB_SEPARATOR, Breadcrumb
from yellowdog_cli.commander.usage_table import (
    HIDEABLE_COLUMNS,
    STATUS_COLUMNS,
    UsageTableModel,
    figure_heading,
)
from yellowdog_cli.commander.usage_views import (
    DEFAULT_PRESET,
    DRILL_PATH,
    INSTANCE_LEVEL,
    PRESETS,
    USAGE_SORT_VALUE_KEYS,
    USAGE_STATUSES,
    VIEW_TOP_ROWS,
    Level,
    Scope,
    StartView,
    command_line,
    csv_base_args,
    day_end_text,
    day_of,
    day_start_text,
    drill,
    drill_rows,
    eligible_keys,
    find_text,
    heading,
    moved_key,
    narrowed_rows,
    preset_window,
    row_count_text,
    sort_order,
    statuses_text,
    toggled_by,
    view_args,
    window_time,
    within_texts,
)
from yellowdog_cli.utils.elision import elide_middle
from yellowdog_cli.utils.output_style import ERROR_MARKER, WARNING_MARKER
from yellowdog_cli.utils.settings import USAGE_PROGRESS_LINES, USAGE_PROGRESS_PREFIX
from yellowdog_cli.utils.usage_pdf import write_pdf
from yellowdog_cli.utils.usage_report_layout import (
    NO_INSTANCES,
    NO_MATCHING_INSTANCES,
    report_content,
    sort_text,
)
from yellowdog_cli.utils.usage_text import (
    default_columns,
    duration_text,
    report_time,
    size_text,
)
from yellowdog_cli.utils.ydid_utils import YDID_HIGHLIGHT_RE

# How long Find waits after a key before running the view
FIND_DELAY_MS = 400
# Find's width beyond its placeholder's: its margins and the clear button
FIND_FIELD_ROOM = 40
# Find's placeholder at a level totalled by no key, which it has no column of
# to look in
FIND_NOTHING_TEXT = "Find"
# What Total by says while no key is ticked: every Instance in the Total row
TOTAL_BY_NONE_TEXT = "None"
# The calendar icon at the end of From and Until, in points (drawn at twice
# that for high-resolution screens), and its strokes' colour in each mode
CALENDAR_ICON_SIZE = 16
CALENDAR_ICON_LIGHT = "#5a5a5a"
CALENDAR_ICON_DARK = "#c8c8c8"

# Why a view with Estimated cost ticked has no cost
NOT_COSTED_NOTE = (
    "No cost is estimated: the cost is of running time, and Running is not"
    " ticked in Statuses"
)

# The Namespace box's width in characters, a typical namespace's (one may
# have 60): its list opens as wide as the longest, and the box scrolls
NAMESPACE_BOX_CHARS = 30
NAMESPACE_TOOLTIP = "The namespace to report on, or all of them"

# The longest a value is named in a row's right-click menu, longer ones
# shortened in the middle
MENU_VALUE_CHARS = 40

# The exit code and message of a run the user stopped
STOPPED_EXIT_CODE = -1
STOPPED_MESSAGE = "Stopped"


def namespace_of(text: str) -> str:
    """
    The namespace a Namespace box's text names: as typed, or as listed
    without its AD_HOC_SUFFIX.
    """
    return text.removesuffix(AD_HOC_SUFFIX).strip()


class UnusableArguments(Exception):
    """
    Raised by the base arguments' callable when Commander cannot build them
    (a Properties field that cannot be split); its text is shown as the
    failure, and nothing is run.
    """


@dataclass
class RunResult:
    request: int  # The request number it answers
    document: Any  # The parsed JSON object or array, None on failure
    exit_code: int
    error: str  # stderr, stripped; '' on success
    arguments: list[str]  # The view's arguments, as passed
    warnings: list[str] = field(default_factory=list)  # A success's stderr lines


@dataclass
class _Run:
    process: QProcess
    arguments: list[str]
    started: float
    timer: QTimer
    stopped: bool = False
    # Standard error read as it arrives: its lines but the progress, and
    # the text after the last line break, decoded across reads
    errors: list[str] = field(default_factory=list)
    unfinished: str = ""
    decoder: codecs.IncrementalDecoder = field(
        default_factory=lambda: codecs.getincrementaldecoder("utf-8")("replace")
    )


def _disconnect(process: QProcess) -> None:
    """
    Cut a child's finished and error signals from the runner. Not
    QObject.disconnect() with no argument, which Qt warns of for the proxies
    that partial slots make on the child's destroyed signal.
    """
    for signal in (process.finished, process.errorOccurred):
        try:
            signal.disconnect()
        except TypeError:
            pass


class UsageRunner(QObject):
    """
    One child process per requested view, started at once. Only the latest
    request's result is emitted: an older run is left to finish (it may be
    fetching the report the next view reuses) and its result dropped. Only
    stop() ends a run.
    """

    # A RunResult, for the latest request only
    finished = pyqtSignal(object)
    # The latest run has taken longer than WAIT_DELAY_MS
    started_waiting = pyqtSignal()
    # The latest run's fetch: None while the Platform builds the report,
    # then the bytes received (USAGE_PROGRESS_LINES)
    progress = pyqtSignal(object)

    WAIT_DELAY_MS = 300

    def __init__(
        self,
        parent: QObject,
        working_dir: Callable[[], str],
        base_args: Callable[[], list[str]],
        command: str = "yd usage",
        text: bool = False,
    ) -> None:
        super().__init__(parent)
        self._working_dir = working_dir
        self._base_args = base_args
        self._command = command
        # A success's standard output as its result's document, as printed,
        # where it is not a JSON document ('yd usage --csv')
        self._text = text
        self._runs: dict[int, _Run] = {}
        self._latest = 0
        # Children are killed before the parent's destruction takes the
        # runner's own C++ object, whose slots would otherwise emit into it
        parent.destroyed.connect(lambda *_: self.stop_all())

    def run(self, arguments: list[str]) -> int:
        """
        Start a child for a view now and return its request number.
        """
        self._latest += 1
        request = self._latest
        try:
            base = self._base_args()
        except UnusableArguments as error:
            # The failure is this request's result, so an older run's is
            # dropped as it is for any newer request; emitted once the caller
            # has the request number
            result = RunResult(request, None, 3, str(error), list(arguments))
            timer = QTimer(self)
            timer.setSingleShot(True)
            timer.timeout.connect(partial(self._emit_unusable, request, result))
            timer.timeout.connect(timer.deleteLater)
            timer.start(0)
            return request
        program, args = cli_program(self._command, [*base, *arguments])
        process = child_process(self._working_dir(), self)
        # The fetch's progress as plain lines on standard error, read as they
        # come (_on_errors())
        environment = process.processEnvironment()
        environment.insert(USAGE_PROGRESS_LINES, "1")
        process.setProcessEnvironment(environment)
        # Parented to the process, so it dies with it and never fires into
        # a destroyed runner (a bare QTimer.singleShot would)
        timer = QTimer(process)
        timer.setSingleShot(True)
        timer.timeout.connect(partial(self._on_wait_delay, request))
        run = _Run(process, list(arguments), time.monotonic(), timer)
        self._runs[request] = run
        process.finished.connect(partial(self._on_finished, request))
        process.errorOccurred.connect(partial(self._on_error, request))
        process.readyReadStandardError.connect(partial(self._on_errors, request))
        process.start(program, args)
        timer.start(self.WAIT_DELAY_MS)
        return request

    def _emit_unusable(self, request: int, result: RunResult) -> None:
        if request == self._latest and request not in self._runs:
            self.finished.emit(result)

    def stop(self) -> None:
        """
        Kill the latest run; its result is exit code -1, 'Stopped'.
        """
        run = self._runs.get(self._latest)
        if run is None:
            return
        run.stopped = True
        run.process.kill()

    def stop_all(self) -> None:
        """
        Kill every child, for shutdown, and emit nothing.
        """
        runs = list(self._runs.values())
        self._runs.clear()
        for run in runs:
            run.timer.stop()
            _disconnect(run.process)
            run.process.kill()
            run.process.waitForFinished(2000)
            run.process.deleteLater()

    def running(self) -> bool:
        """
        Whether the latest request's child is still running.
        """
        return self._latest in self._runs

    def elapsed_seconds(self) -> float:
        """
        Seconds the latest run has taken so far; 0 when none is running.
        """
        run = self._runs.get(self._latest)
        return 0.0 if run is None else time.monotonic() - run.started

    def _on_wait_delay(self, request: int) -> None:
        if request == self._latest and request in self._runs:
            self.started_waiting.emit()

    def _on_error(self, request: int, error: QProcess.ProcessError) -> None:
        # A child that never started sends no finished()
        if error == QProcess.ProcessError.FailedToStart:
            self._complete(request, 127, None, "", failed_to_start=True)

    def _on_finished(
        self, request: int, exit_code: int, _status: QProcess.ExitStatus
    ) -> None:
        run = self._runs.get(request)
        if run is None:
            return
        out = bytes(run.process.readAllStandardOutput().data()).decode(
            "utf-8", errors="replace"
        )
        self._on_errors(request, final=True)
        self._complete(request, exit_code, out, "\n".join(run.errors).strip())

    def _on_errors(self, request: int, final: bool = False) -> None:
        """
        A run's standard error as it arrives: each progress line emitted
        (for the latest request), every other line kept for its result;
        with 'final', the text after the last line break too.
        """
        run = self._runs.get(request)
        if run is None:
            return
        data = bytes(run.process.readAllStandardError().data())
        text = run.unfinished + run.decoder.decode(data, final=final)
        *lines, run.unfinished = text.split("\n")
        if final and run.unfinished:
            lines.append(run.unfinished)
            run.unfinished = ""
        for line in lines:
            line = line.rstrip("\r")
            if not line.startswith(USAGE_PROGRESS_PREFIX):
                run.errors.append(line)
                continue
            if request != self._latest:
                continue
            state = line[len(USAGE_PROGRESS_PREFIX) :].split()
            if state[:1] == ["waiting"]:
                self.progress.emit(None)
            elif state[:1] == ["received"] and len(state) > 1 and state[1].isdigit():
                self.progress.emit(int(state[1]))

    def _complete(
        self,
        request: int,
        exit_code: int,
        out: str | None,
        error: str,
        failed_to_start: bool = False,
    ) -> None:
        run = self._runs.pop(request, None)
        if run is None:
            return
        run.timer.stop()
        process = run.process
        _disconnect(process)
        process.deleteLater()
        if request != self._latest:
            return
        document: Any = None
        warnings: list[str] = []
        if run.stopped:
            exit_code, error = STOPPED_EXIT_CODE, STOPPED_MESSAGE
        elif failed_to_start:
            error = f"{self._command} could not be started: {process.errorString()}"
        elif exit_code == 0 and self._text:
            document = out or ""
            warnings = error_lines(error)
            error = ""
        elif exit_code == 0:
            document = self._parse(out or "")
            if document is not None:
                warnings = error_lines(error)
                error = ""
            else:
                exit_code = 1
                error = self._command + " did not print a JSON document"
        elif not error:
            error = f"{self._command} exited with code {exit_code}"
        self.finished.emit(
            RunResult(request, document, exit_code, error, run.arguments, warnings)
        )

    @staticmethod
    def _parse(text: str) -> Any:
        try:
            document = json.loads(text)
        except ValueError:
            return None
        return document if isinstance(document, (dict, list)) else None


# Commander's own settings (file_dialogs.dialog_settings()) for the explorer
# The Qt styles drawing a heading's sort indicator as a chevron at its top,
# over the text unless the heading has room for it (lower case), and the room
SORT_CHEVRON_ABOVE_STYLES = frozenset({"windowsvista", "windows11"})
SORT_CHEVRON_ROOM = 6
SETTING_EXPLORER_GEOMETRY = "usageExplorer/geometry"
SETTING_EXPLORER_PRESET = "usageExplorer/preset"
SETTING_EXPLORER_COST = "usageExplorer/cost"
SETTING_EXPLORER_HIDDEN_COLUMNS = "usageExplorer/hiddenColumns"
SETTING_EXPLORER_FONT_SIZE = "usageExplorer/fontSize"
SETTING_EXPLORER_EXPORT_TOTAL = "usageExplorer/exportTotal"
# The CSV export's suggested name (hyphenated, no colons, which Windows refuses
# in a file name) and the save dialog's filter
EXPORT_NAME_FORMAT = "usage-%Y%m%d-%H%M%S.csv"
EXPORT_FILTER = "CSV files (*.csv);;All files (*)"
EXPORTED_LOG = "Saved the Usage Explorer's table to '{path}'"
EXPORT_FAILED = "Could not save the table to '{path}': {error}"
EXPORT_PDF_NAME_FORMAT = "usage-%Y%m%d-%H%M%S.pdf"
EXPORT_PDF_FILTER = "PDF files (*.pdf);;All files (*)"
EXPORTED_PDF_LOG = "Saved the Usage Explorer's report to '{path}'"
EXPORT_PDF_FAILED = "Could not save the report to '{path}': {error}"
# The report's zip saved as the Platform sent it, named by its window
EXPORT_ZIP_NAME = "usage-report-{start:%Y%m%d-%H%M}-to-{end:%Y%m%d-%H%M}.zip"
EXPORT_ZIP_FALLBACK_NAME = "usage-report.zip"
EXPORT_ZIP_FILTER = "Zip files (*.zip);;All files (*)"
EXPORTED_ZIP_LOG = "Saved the usage report's zip to '{path}'"
EXPORT_ZIP_FAILED = "Could not save the usage report's zip to '{path}': {error}"

EXPLORER_SIZE = (1000, 640)
# A new scope's first level: every namespace, totalled by namespace
TOP_LEVEL = Level((DRILL_PATH[0],))
CUSTOM_PRESET = "Custom"
# A single left-pointing angle quotation mark, then Back
BACK_TEXT = "\u2039 Back"
FORWARD_TEXT = "Forward \u203a"
ALL_NAMESPACES = "All namespaces"
# A namespace the reports shown name that the Platform's listing does not:
# one in use without being created as a Namespace resource
AD_HOC_SUFFIX = " (ad-hoc)"
OVERLAY_TICK_MS = 1000
OVERLAY_ALPHA = 190
# The table's inset from its frame's left and top edges, in pixels: the one
# pixel the grid lines along its left and top take, and no space beside them
TABLE_INDENT = 1
# The scope rows set close together, and the window's margins narrowed: the
# style's own spacing (20px between rows on macOS) spreads the controls over
# twice the height they need
CONTROL_ROW_SPACING = 4
WINDOW_MARGINS = (16, 12, 16, 12)
# The main window's separator style in Dark Mode (commander.py)
DARK_SEPARATOR_STYLE = "background-color: #555555; border: none; max-height: 2px;"
# How much of the text colour tints the headings
HEADING_TINT = 0.15
RUNNING_TEXT = "Running yd usage… {elapsed}"
# A fetch's progress, as yd usage reports it (USAGE_PROGRESS_LINES)
WAITING_TEXT = "Waiting for the Platform to build the report… {elapsed}"
DOWNLOADING_TEXT = "Downloading the report… {size} · {elapsed}"
FETCH_BUTTON = "Fetch Report"
# Its width at least this, wider than its text needs
FETCH_BUTTON_MIN_WIDTH = 160
KEPT_SEPARATOR = " \u00b7 "
KEPT_TOOLTIP = (
    "The reports kept from earlier runs (yd usage --reports): choose one to"
    " see it again, without fetching it"
)
NO_KEPT_TOOLTIP = "No reports are kept for this configuration yet"
IMPORT_BUTTON = "Import Report\u2026"
IMPORT_TOOLTIP = (
    "Import a usage report zip downloaded from the YellowDog portal"
    " (yd usage --import), and show it"
)
IMPORT_CAPTION = "Import Usage Report"
IMPORT_FILTER = "Zip files (*.zip)"
# Kept Reports' tooltip, and the note beneath an empty table, when the kept
# reports could not be listed (a configuration yd usage refuses, say): never
# taken for none kept
KEPT_FAILED_TOOLTIP = "Could not list the kept reports: {message}"
FETCH_TEXT = "Fetch the usage report for this window and namespace"
FETCHED_LOG = "Fetched the usage report: {command}"
FAILED_LOG = "{command} failed (exit {code}): {message}"
PRICES_REFUSED = "This Application may not read cloud prices; no cost is estimated"

# What an exit code means, said beneath the CLI's message (exit codes 2, 3
# and 4, a usage, configuration or authentication error, need nothing more)
EXIT_CODE_MEANINGS = {
    5: "This Application may not read usage there",
    6: "The namespace does not exist",
    8: "The report took too long; a larger requestTimeout in [common] gives it longer",
}


@dataclass(frozen=True)
class _View:
    """
    What one `yd usage` run shows: the window and namespace, and the
    breadcrumb down to it.
    """

    scope: Scope
    levels: tuple[Level, ...]


def explorer_title(config_file: str) -> str:
    """
    The window's title: the CLI's version, as Commander's own window names
    it, and the configuration file explored.
    """
    return f"Usage Explorer (v{__version__}) \N{EM DASH} {config_file}"


def _minutes_and_seconds(seconds: float) -> str:
    whole = int(seconds)
    return f"{whole // 60}:{whole % 60:02}"


def _shown_time(iso: str) -> str:
    """
    A time from the document ('2026-11-25T15:02:30.1234Z') as the report
    line gives it, in UTC to the minute, or as it is if it cannot be read.
    """
    try:
        moment = report_time(str(iso))
    except ValueError:
        return str(iso)
    if moment.tzinfo is not None:
        moment = moment.astimezone(timezone.utc)
    return moment.strftime("%Y-%m-%d %H:%M")


def error_lines(error: str) -> list[str]:
    """
    The CLI's error message, line by line, less the markers '--nf' leaves
    (and anything before them on a line).
    """
    lines = []
    for line in error.splitlines():
        for marker in (ERROR_MARKER, WARNING_MARKER):
            _, found, rest = line.partition(marker)
            if found:
                line = rest
                break
        if line.strip():
            lines.append(line.strip())
    return lines


def _plural(count: int, noun: str) -> str:
    return f"{count:,} {noun}" + ("" if count == 1 else "s")


def _row_of(row: QHBoxLayout, parent: QWidget) -> QWidget:
    """
    A row of controls as a widget of its own, without margins.
    """
    widget = QWidget(parent)
    widget.setLayout(row)
    row.setContentsMargins(0, 0, 0, 0)
    return widget


def _with_aligned_figures(font: QFont) -> QFont:
    """
    The font with its figures each one width (OpenType 'tnum'), so that a
    column of numbers lines up, where this Qt can ask for it (6.7 on).
    """
    if hasattr(QFont, "setFeature"):
        font.setFeature(QFont.Tag("tnum"), 1)
    return font


def _calendar_icon(dark: bool) -> QIcon:
    """
    A small calendar, drawn: a page with its binding rings, a header band
    and three rows of days, in the text's grey for the mode.
    """
    scale = 2
    size = CALENDAR_ICON_SIZE * scale
    pixmap = QPixmap(size, size)
    pixmap.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    colour = QColor(CALENDAR_ICON_DARK if dark else CALENDAR_ICON_LIGHT)
    pen = QPen(colour)
    pen.setWidthF(1.2 * scale)
    painter.setPen(pen)
    page = QRectF(2.5 * scale, 3.5 * scale, 11 * scale, 10 * scale)
    painter.drawRoundedRect(page, 1.5 * scale, 1.5 * scale)
    painter.fillRect(QRectF(page.left(), page.top(), page.width(), 2.5 * scale), colour)
    for x in (5.5, 10.5):
        painter.drawLine(QPointF(x * scale, 2 * scale), QPointF(x * scale, 4.5 * scale))
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(colour)
    for row in range(3):
        for column in range(4):
            painter.drawRect(
                QRectF(
                    (4.4 + column * 2.2) * scale,
                    (7.4 + row * 1.9) * scale,
                    1.2 * scale,
                    1.1 * scale,
                )
            )
    painter.end()
    pixmap.setDevicePixelRatio(scale)
    return QIcon(pixmap)


def _menu_value(text: str) -> str:
    """
    A value as a menu names it, shortened in the middle past MENU_VALUE_CHARS.
    """
    return elide_middle(text, MENU_VALUE_CHARS)


def _menu_action(
    menu: QMenu, text: str, slot: Callable[[], object], enabled: bool = True
) -> QAction:
    """
    An action added to a menu, running 'slot' when chosen.
    """
    action = QAction(text, menu)
    action.setEnabled(enabled)
    action.triggered.connect(lambda _checked=False: slot())
    menu.addAction(action)
    return action


class _TickMenu(QMenu):
    """
    A menu of ticks that stays open while they are ticked and unticked, by
    click or by Return, Enter or Space, so that several can be changed in one
    pass; it closes as any menu does otherwise (Esc, a click outside it).
    """

    def _ticked(self, action: QAction | None) -> bool:
        if action is None or not action.isCheckable() or not action.isEnabled():
            return False
        action.trigger()
        return True

    def mouseReleaseEvent(self, event: QMouseEvent | None) -> None:
        if event is None or not self._ticked(self.actionAt(event.position().toPoint())):
            super().mouseReleaseEvent(event)

    def keyPressEvent(self, event: QKeyEvent | None) -> None:
        keys = (Qt.Key.Key_Return, Qt.Key.Key_Enter, Qt.Key.Key_Space)
        if (
            event is None
            or event.key() not in keys
            or not self._ticked(self.activeAction())
        ):
            super().keyPressEvent(event)


class _Notes(QTextEdit):
    """
    The notes beneath the table: read-only plain text with no frame or
    background, wrapped to the window's width (at spaces, else anywhere, so
    that a long URL in an error breaks rather than widening the window) and
    exactly as tall as its text, whatever its width.
    """

    def __init__(self, parent: QWidget) -> None:
        super().__init__(parent)
        self.setReadOnly(True)
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setLineWrapMode(QTextEdit.LineWrapMode.WidgetWidth)
        self.setWordWrapMode(QTextOption.WrapMode.WrapAtWordBoundaryOrAnywhere)
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        self.setStyleSheet("QTextEdit { background: transparent; }")
        document = self.document()
        if document is not None:
            document.setDocumentMargin(0)
        self.textChanged.connect(self._fit)

    def text(self) -> str:
        return self.toPlainText()

    def setText(self, text: str) -> None:
        self.setPlainText(text)

    def resizeEvent(self, e) -> None:
        super().resizeEvent(e)
        self._fit()

    def _fit(self) -> None:
        document = self.document()
        viewport = self.viewport()
        if document is None or viewport is None:
            return
        document.setTextWidth(viewport.width())
        height = ceil(document.size().height())
        margins = self.contentsMargins()
        self.setFixedHeight(height + margins.top() + margins.bottom())


class _TableOverlay(QWidget):
    """
    The table dimmed, with a line of text and a button at its centre: while
    a view takes a while (how long, and Stop), or until a new report is
    asked for (Fetch Report). It covers the table and follows its size.
    """

    def __init__(self, table: QWidget, button: str, tooltip: str) -> None:
        super().__init__(table)
        self.label = QLabel(self)
        self.button = QPushButton(button, self)
        self.button.setAutoDefault(False)
        self.button.setToolTip(tooltip)
        layout = QVBoxLayout(self)
        layout.addStretch(1)
        layout.addWidget(self.label, 0, Qt.AlignmentFlag.AlignHCenter)
        layout.addWidget(self.button, 0, Qt.AlignmentFlag.AlignHCenter)
        layout.addStretch(1)
        table.installEventFilter(self)
        self.hide()

    def eventFilter(self, a0: QObject | None, a1: QEvent | None) -> bool:
        if a0 is self.parent() and a1 is not None and a1.type() == QEvent.Type.Resize:
            self.setGeometry(cast(QWidget, a0).rect())
        return super().eventFilter(a0, a1)

    def show_over_table(self) -> None:
        self.setGeometry(cast(QWidget, self.parent()).rect())
        self.show()
        self.raise_()

    def paintEvent(self, a0: QPaintEvent | None) -> None:
        colour = QColor(self.palette().color(QPalette.ColorRole.Window))
        colour.setAlpha(OVERLAY_ALPHA)
        QPainter(self).fillRect(self.rect(), colour)


class _GridStyle(QProxyStyle):
    """
    The application's style with the table's grid in the command output's
    table-outline blue (TABLE_OUTLINE_RGB_*), one per appearance, for the
    table and its heading. Built over a fresh copy of the application's
    style ('base_name' another, for a test), since the proxy owns its base
    and the application's own must not be handed over; rebuilt as the
    appearance changes, which on Linux changes the application's style too.

    Under the Windows styles (SORT_CHEVRON_ABOVE_STYLES), which draw the
    sort indicator as a chevron at the top of the heading, the heading is
    SORT_CHEVRON_ROOM taller and its text that much lower, so that the
    chevron, drawn as Windows draws it, sits above the text, not over it.
    """

    def __init__(self, dark: bool, base_name: str | None = None) -> None:
        if base_name is None:
            application = cast(QApplication, QApplication.instance())
            base_name = cast(QStyle, application.style()).name()
        super().__init__(QStyleFactory.create(base_name))
        rgb = TABLE_OUTLINE_RGB_DARK if dark else TABLE_OUTLINE_RGB_LIGHT
        # styleHint() returns a signed int, so the colour's ARGB as one
        argb = QColor(*rgb).rgba()
        self._grid = argb - (1 << 32) if argb >= 1 << 31 else argb
        self._chevron_above = base_name.lower() in SORT_CHEVRON_ABOVE_STYLES

    def styleHint(self, hint, option=None, widget=None, returnData=None) -> int:
        if hint == QStyle.StyleHint.SH_Table_GridLineColor:
            return self._grid
        return super().styleHint(hint, option, widget, returnData)

    def sizeFromContents(self, type, option, size, widget=None) -> QSize:
        needed = super().sizeFromContents(type, option, size, widget)
        if self._chevron_above and type == QStyle.ContentsType.CT_HeaderSection:
            return QSize(needed.width(), needed.height() + SORT_CHEVRON_ROOM)
        return needed

    def subElementRect(self, element, option, widget=None) -> QRect:
        rect = super().subElementRect(element, option, widget)
        if self._chevron_above and element == QStyle.SubElement.SE_HeaderLabel:
            rect.setTop(rect.top() + SORT_CHEVRON_ROOM)
        return rect


def grid_colour(table: QTableView) -> QColor:
    """
    The colour the table's style draws its grid in.
    """
    style = table.style()
    grid = (
        style.styleHint(QStyle.StyleHint.SH_Table_GridLineColor, None, table)
        if style is not None
        else -1
    )
    if grid == -1:
        return table.palette().color(QPalette.ColorRole.Mid)
    return QColor.fromRgb(grid & 0xFFFFFFFF)


class _UsageHeader(QHeaderView):
    """
    The table's headings, set apart from the rows: bold, each section tinted
    with HEADING_TINT of the text colour (the palette has no role for it: on
    macOS the window, base and alternate colours can all be white), with
    lines in the grid's colour beneath it and after it.
    """

    def __init__(self, table: QTableView) -> None:
        super().__init__(Qt.Orientation.Horizontal, table)
        self._table = table
        font = self.font()
        font.setBold(True)
        self.setFont(font)

    def paintSection(self, painter: QPainter | None, rect, logicalIndex: int) -> None:
        if painter is None:
            return
        super().paintSection(painter, rect, logicalIndex)
        painter.save()
        # Over the section, since the macOS style paints it opaque; the text
        # beneath is the tint's own colour, so it is barely changed
        tint = QColor(self.palette().color(QPalette.ColorRole.Text))
        tint.setAlphaF(HEADING_TINT)
        painter.fillRect(rect, tint)
        painter.setPen(grid_colour(self._table))
        painter.drawLine(rect.left(), rect.bottom(), rect.right(), rect.bottom())
        # The divider after each heading, full height like the grid's lines,
        # over the style's own shorter one
        painter.drawLine(rect.right(), rect.top(), rect.right(), rect.bottom())
        painter.restore()


class _TableFrame(QFrame):
    """
    The table's frame, the style's own: the table inset TABLE_INDENT inside
    it, at the left and above, and lines in the grid's colour along the top
    of the headings and down the first column's left edge to the foot of
    the last row (the grid draws each cell's right and bottom edges, so none
    there).
    """

    def __init__(self, table: QTableView, parent: QWidget) -> None:
        super().__init__(parent)
        self._table = table
        self.setFrameShape(QFrame.Shape.StyledPanel)
        self.setBackgroundRole(QPalette.ColorRole.Base)
        self.setAutoFillBackground(True)
        table.setFrameShape(QFrame.Shape.NoFrame)
        layout = QVBoxLayout(self)
        # Within the contents, which the frame's own width is already outside
        layout.setContentsMargins(TABLE_INDENT, TABLE_INDENT, 0, 0)
        layout.addWidget(table)
        model = table.model()
        if model is not None:
            model.modelReset.connect(self.update)
        for bar in (table.verticalScrollBar(), table.horizontalScrollBar()):
            if bar is not None:
                bar.valueChanged.connect(self.update)
        header = table.horizontalHeader()
        if header is not None:
            header.sectionResized.connect(self.update)

    def paintEvent(self, a0: QPaintEvent | None) -> None:
        super().paintEvent(a0)
        table = self._table
        model = table.model()
        bar = table.horizontalScrollBar()
        viewport = table.viewport()
        if (
            model is None
            or viewport is None
            or not model.rowCount()
            or (bar is not None and bar.value())
        ):
            # Nothing shown, or the first column scrolled out of sight
            return
        rows = model.rowCount()
        bottom = (
            table.rowViewportPosition(rows - 1) + table.rowHeight(rows - 1)
            if rows
            else 0
        )
        foot = viewport.mapTo(self, QPoint(0, min(bottom, viewport.height())))
        painter = QPainter(self)
        painter.setPen(grid_colour(table))
        x = table.x() - 1
        painter.drawLine(x, table.y() - 1, x, foot.y() - 1)
        header = table.horizontalHeader()
        if header is not None and header.count():
            columns = min(header.length() - header.offset(), viewport.width())
            right = viewport.mapTo(self, QPoint(columns, 0)).x() - 1
            painter.drawLine(x, table.y() - 1, right, table.y() - 1)


def _remembered_hidden() -> set[str]:
    """
    The figure columns hidden as last left (usageExplorer/hiddenColumns),
    else the status columns hidden by default.
    """
    hidden = file_dialogs.dialog_settings().value(SETTING_EXPLORER_HIDDEN_COLUMNS)
    if hidden is None:
        return set(STATUS_COLUMNS)
    return {key for key in str(hidden).split(",") if key in HIDEABLE_COLUMNS}


class UsageExplorer(QDialog):
    """
    The Usage Explorer window: the window, namespace and cost controls, a
    breadcrumb with Back and Total by, the table, the notes strip, the report
    line and the view's command line. Every view is a `yd usage` run; the
    window is pinned to the report's own once a run of it has succeeded, so
    every later view regroups that one kept report. Modeless and parentless,
    as the file viewers are, deleted on close.
    """

    # A line for Commander's output window
    logged = pyqtSignal(str)
    # Select... beside the configuration, shown only when the explorer runs on
    # its own (show_configuration())
    select_configuration = pyqtSignal()
    # Dark Mode ticked or unticked, shown only when the explorer runs on its
    # own (offer_dark_mode()): in Commander the main window's checkbox sets it
    dark_mode_chosen = pyqtSignal(bool)

    def __init__(
        self,
        title: str,
        working_dir: Callable[[], str],
        base_args: Callable[[], list[str]],
        font: QFont,
        dark: bool,
        show_ydid: Callable[[str], None] | None = None,
    ) -> None:
        super().__init__(None)
        self.setWindowTitle(title)
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self.setModal(False)
        # A dialog on Windows has a close button alone: a window of this
        # size wants maximising and minimising as any other does
        self.setWindowFlag(Qt.WindowType.WindowMinMaxButtonsHint)
        self._base_args = base_args
        self._working_dir = working_dir
        # Commander's 'yd show' of a YellowDog ID; None run on its own
        self._show_ydid = show_ydid
        # The export's save dialog, Commander's own
        self._file_dialogs = file_dialogs.FileDialogs(self, font)
        self._dark = dark
        self._shown: _View | None = None
        self._requested: _View | None = None
        self._requested_line = ""
        # The arguments of the view requested and of the one shown, from
        # which the command line shown is written with the columns shown
        self._requested_args: list[str] | None = None
        self._shown_args: list[str] | None = None
        self._typed: tuple[str, str, str | None] | None = None
        # The shown report's own window, as the document gives it, and the
        # reports kept for this configuration as yd usage --reports lists
        # them: what a namespace chosen is loaded from at once, when one
        # kept covers it (_kept_report_covers())
        self._shown_window: tuple[str, str] | None = None
        # The shown view's document and its notes (the notes strip's lines,
        # the CLI's warnings and the Details), for the PDF report
        self._shown_document: dict | None = None
        self._shown_notes: list[str] = []
        self._kept_items: list[dict] = []
        # The namespaces 'yd list namespaces' gives, and those the reports
        # shown for this configuration name (their 'reportNamespaces'), the
        # Namespace list being both, the second's others marked ad hoc
        self._listed_namespaces: list[str] = []
        self._report_namespaces: set[str] = set()
        # Whether the latest request is a new scope's first run, still
        # running (the view actions wait for it), and with '--refresh'
        self._resolving = False
        self._resolving_refresh = False
        # Whether the controls name a report not yet asked for, awaiting
        # Fetch Report (_await_fetch())
        self._pending = False
        # The Window, From, Until and Namespace controls' text of the scope
        # requested last, and of the one shown, which a new scope's failed
        # first run puts back
        self._requested_inputs: tuple[str, str, str, str] | None = None
        self._shown_inputs: tuple[str, str, str, str] | None = None
        self._error_showing = False

        settings = file_dialogs.dialog_settings()
        preset = str(settings.value(SETTING_EXPLORER_PRESET, DEFAULT_PRESET))
        if preset not in PRESETS:
            preset = DEFAULT_PRESET
        self._hidden: set[str] = _remembered_hidden()
        # The view `yd usage --explorer` opened on and its controls' inputs,
        # until a view is shown: Fetch Report after a failed first run asks
        # for it again
        self._start: StartView | None = None
        self._start_typed: tuple[str, str, str | None] | None = None
        # Whether a view shown remembers its cost: not one a start gave,
        # until the box is clicked
        self._remember_cost = True

        self._build_controls(
            preset, bool(settings.value(SETTING_EXPLORER_COST, True, type=bool))
        )
        # The window's own font, its figures of one width so that a column of
        # them lines up, at Commander's text size by default, at the size
        # last left here
        self._default_font_size = font.pointSize()
        table_font = _with_aligned_figures(QFont(QApplication.font()))
        size = settings.value(SETTING_EXPLORER_FONT_SIZE, font.pointSize(), type=int)
        table_font.setPointSize(
            max(MIN_OUTPUT_FONT_SIZE, min(MAX_OUTPUT_FONT_SIZE, int(size)))
        )
        self._build_table(table_font)
        self._build_footer()
        self._build_configuration_row()
        self._lay_out()
        self._add_shortcuts()

        geometry = settings.value(SETTING_EXPLORER_GEOMETRY)
        if not (isinstance(geometry, QByteArray) and self.restoreGeometry(geometry)):
            self.resize(*EXPLORER_SIZE)

        self._runner = UsageRunner(self, working_dir, base_args)
        self._runner.finished.connect(self._on_result)
        self._runner.started_waiting.connect(self._on_waiting)
        self._runner.progress.connect(self._on_progress)
        # The latest run's fetch (_on_progress()): None while nothing is
        # heard, -1 while the Platform builds the report, then the bytes
        self._fetch_progress: int | None = None
        self._namespace_runner = UsageRunner(
            self, working_dir, base_args, command="yd list"
        )
        self._namespace_runner.finished.connect(self._on_namespaces)
        # The reports kept for this configuration (yd usage --reports), for
        # Kept Reports
        self._reports_runner = UsageRunner(self, working_dir, base_args)
        self._reports_runner.finished.connect(self._on_reports)
        # Import Report (yd usage --import), and the directory its dialog
        # opens in: the last import's, else the one commands run in
        self._import_runner = UsageRunner(self, working_dir, base_args)
        self._import_runner.finished.connect(self._on_imported)
        self._import_directory: str | None = None
        # Save CSV (yd usage --csv): the view shown as `yd usage --csv` prints it,
        # to the file the user named (_csv_target)
        self._csv_runner = UsageRunner(
            self, working_dir, lambda: csv_base_args(self._base_args()), text=True
        )
        self._csv_runner.finished.connect(self._on_csv)
        self._csv_target: str | None = None
        self._tick = QTimer(self)
        self._tick.setInterval(OVERLAY_TICK_MS)
        self._tick.timeout.connect(self._show_elapsed)

        self._list_namespaces()
        self._list_reports()
        self._await_fetch()

    # Construction -----------------------------------------------------------

    def _build_controls(self, preset: str, cost: bool) -> None:
        self._preset = QComboBox(self)
        self._preset.addItems([*PRESETS, CUSTOM_PRESET])
        self._preset.setCurrentText(preset)
        self._preset.setToolTip("The time window the usage report covers")
        self._from = QLineEdit(self)
        self._until = QLineEdit(self)
        self._from.setToolTip("When the window starts, as yd usage --from reads it")
        self._until.setToolTip("When the window ends, as yd usage --until reads it")
        self._fill_window(preset)
        self._preset.currentIndexChanged.connect(self._preset_chosen)
        self._kept = QPushButton("Kept Reports", self)
        self._kept.setAutoDefault(False)
        self._kept.setMenu(QMenu(self._kept))
        self._kept.setEnabled(False)
        self._kept.setToolTip(NO_KEPT_TOOLTIP)
        self._import = QPushButton(IMPORT_BUTTON, self)
        self._import.setAutoDefault(False)
        self._import.setToolTip(IMPORT_TOOLTIP)
        self._import.clicked.connect(self._choose_import)
        for field in (self._from, self._until):
            field.textEdited.connect(self._typed_window)
            field.editingFinished.connect(self._await_fetch)
        # A calendar beside each, for a day rather than a time typed
        self._from_pick, self._from_calendar = self._day_picker(self._from, until=False)
        self._until_pick, self._until_calendar = self._day_picker(
            self._until, until=True
        )

        self._namespace = QComboBox(self)
        self._namespace.setEditable(True)
        self._namespace.setInsertPolicy(QComboBox.InsertPolicy.NoInsert)
        self._namespace.addItem(ALL_NAMESPACES)
        self._namespace.setToolTip(NAMESPACE_TOOLTIP)
        self._namespace.currentTextChanged.connect(self._name_long_namespace)
        self._namespace.setMinimumContentsLength(NAMESPACE_BOX_CHARS)
        self._namespace.setSizeAdjustPolicy(
            QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon
        )
        self._namespace.setSizePolicy(
            QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed
        )
        self._namespace.activated.connect(lambda *_: self._namespace_chosen())
        line_edit = self._namespace.lineEdit()
        if line_edit is not None:
            line_edit.editingFinished.connect(self._namespace_chosen)

        # The statuses whose time is counted (--status): ticks staged while
        # the menu is open and applied as one run when it closes; none
        # chosen counts every status
        self._counted: tuple[str, ...] = ()
        self._staged_statuses: tuple[str, ...] = USAGE_STATUSES
        self._statuses = QPushButton(statuses_text(()), self)
        self._statuses.setAutoDefault(False)
        self._statuses.setToolTip(
            "The statuses whose time is counted (--status): an Instance with"
            " no time in any ticked is left out; applied when the menu closes"
        )
        statuses_menu = _TickMenu(self._statuses)
        for status in USAGE_STATUSES:
            action = cast(QAction, statuses_menu.addAction(status.capitalize()))
            action.setData(status)
            action.setCheckable(True)
            action.setChecked(True)
            action.triggered.connect(partial(self._stage_status, status))
        statuses_menu.aboutToHide.connect(self._apply_statuses)
        self._statuses.setMenu(statuses_menu)
        self._cost = QCheckBox("Estimated cost", self)
        self._cost.setChecked(cost)
        self._cost.setToolTip("Estimate each row's cost from list prices (--cost)")
        self._cost.clicked.connect(self._cost_toggled)
        self._refresh = QPushButton("Refresh Report", self)
        self._refresh.setToolTip(
            "Fetch the usage report again, bringing a window that ends now up to"
            " the present, and with Estimated cost search for list prices again"
            " (--refresh)"
        )
        self._refresh.setAutoDefault(False)
        self._refresh.clicked.connect(lambda: self._resolve(refresh=True))

        self._back = QToolButton(self)
        self._back.setText(BACK_TEXT)
        self._back.setAutoRaise(True)
        self._back.setToolTip("Back to the level above")
        self._back.clicked.connect(self._step_back)
        self._back.setEnabled(False)
        # The levels Back and the crumbs left, the next to re-enter first,
        # as the view shown has them; any other step clears them
        self._forward_levels: list[Level] = []
        self._requested_forward: list[Level] = []
        self._forward = QToolButton(self)
        self._forward.setText(FORWARD_TEXT)
        self._forward.setAutoRaise(True)
        self._forward.setToolTip("Forward to the level Back left")
        self._forward.clicked.connect(self._step_forward)
        self._forward.setEnabled(False)
        self._breadcrumb = Breadcrumb(self)
        self._breadcrumb.clicked.connect(self._crumb_clicked)
        # A menu of the keys this level may total by, each ticked or not;
        # Find: the level's rows whose first key holds the text (--where)
        self._find = QLineEdit(self)
        self._find.setClearButtonEnabled(True)
        self._find.setToolTip(
            "Show the rows whose first column holds this text, in any case"
            " (* and ? are wildcards); Esc empties it"
        )
        self._find_timer = QTimer(self)
        self._find_timer.setSingleShot(True)
        self._find_timer.setInterval(FIND_DELAY_MS)
        self._find_timer.timeout.connect(self._apply_find)
        self._find.textEdited.connect(lambda _text: self._find_timer.start())
        self._find.returnPressed.connect(self._apply_find)
        self._find.installEventFilter(self)
        self._show_find(TOP_LEVEL)
        # Columns: the figure columns to show, as the heading's right-click
        # menu offers them, filled as it opens
        self._columns = QPushButton("Columns", self)
        self._columns.setAutoDefault(False)
        self._columns.setToolTip(
            "Show or hide figure columns (also by right-clicking a heading)"
        )
        columns_menu = _TickMenu(self._columns)
        columns_menu.aboutToShow.connect(lambda: self._fill_column_menu(columns_menu))
        self._columns.setMenu(columns_menu)
        # _show_total_by() fills it for the view shown
        self._total_by = QPushButton(self)
        self._total_by.setAutoDefault(False)
        self._total_by.setMenu(_TickMenu(self._total_by))
        # The keys ticked while the menu is open, applied as one regrouping
        # when it closes
        self._staged_by: tuple[str, ...] = TOP_LEVEL.by
        cast(QMenu, self._total_by.menu()).aboutToHide.connect(self._apply_total_by)
        self._total_by.setToolTip(
            "What this level's rows total by (--by): tick keys to add columns,"
            " each row one combination; applied when the menu closes"
        )

    def _build_table(self, font: QFont) -> None:
        self._model = UsageTableModel(self)
        self._table = QTableView(self)
        # Each column's width for its contents (_fit_columns())
        self._natural_widths: dict[int, int] = {}
        self._table.setHorizontalHeader(_UsageHeader(self._table))
        self._grid_style = _GridStyle(self._dark)
        self._table.setStyle(self._grid_style)
        cast(QHeaderView, self._table.horizontalHeader()).setStyle(self._grid_style)
        self._table.setModel(self._model)
        self._table.setFont(font)
        vertical = self._table.verticalHeader()
        # The style's padding around a row's text at the default size (its
        # row height is the same for any font), kept as the size changes
        default = QFont(font)
        default.setPointSize(self._default_font_size)
        self._row_padding = (
            vertical.defaultSectionSize() - QFontMetrics(default).height()
            if vertical is not None
            else 0
        )
        self._fit_rows()
        self._table.setSelectionBehavior(
            QAbstractItemView.SelectionBehavior.SelectItems
        )
        self._table.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self._table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self._table.setWordWrap(False)
        if vertical is not None:
            vertical.hide()
        header = cast(QHeaderView, self._table.horizontalHeader())
        header.setSectionsClickable(True)
        header.setSortIndicatorShown(True)
        header.setHighlightSections(False)
        header.sectionClicked.connect(self._heading_clicked)
        header.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        header.customContextMenuRequested.connect(self._show_column_menu)
        self._table.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self._table.customContextMenuRequested.connect(self._show_row_menu)
        header.setToolTip(
            "Click a heading to sort by it; right-click to move a grouping column, or show or hide columns"
        )
        self._table.doubleClicked.connect(lambda index: self._drill(index.row()))
        # Return drills and Cmd/Ctrl+C copies: taken here, before the view's
        # own handling (which copies one cell) or the dialog's
        self._table.installEventFilter(self)
        viewport = self._table.viewport()
        if viewport is not None:
            # Its resizes refit the columns to its width (_fill_width())
            viewport.installEventFilter(self)
        self._overlay = _TableOverlay(
            self._table, "Stop", "Stop this yd usage run; the previous view stays"
        )
        self._overlay_text = self._overlay.label
        self._stop = self._overlay.button
        self._stop.clicked.connect(self._runner_stop)
        # Over the waiting overlay when both are up: a new report is asked
        # for only by its button (or Cmd/Ctrl+R), never by a control changed
        self._fetch_overlay = _TableOverlay(
            self._table,
            FETCH_BUTTON,
            "Run yd usage for this window and namespace",
        )
        self._fetch_overlay.label.setText(FETCH_TEXT)
        self._fetch = self._fetch_overlay.button
        # The window's one call to action while it is up: the default button,
        # which the style draws in the accent colour (and Return presses, a
        # hidden one never)
        self._fetch.setDefault(True)
        self._fetch.setMinimumWidth(FETCH_BUTTON_MIN_WIDTH)
        self._fetch.clicked.connect(lambda: self._resolve(refresh=False))

    def _build_footer(self) -> None:
        self._notes = _Notes(self)
        self._details_button = QPushButton("Details", self)
        self._details_button.setAutoDefault(False)
        self._details_button.setToolTip("List the instance types with no list price")
        self._details_button.clicked.connect(self._toggle_details)
        self._details_button.hide()
        # Laid out by its widget rect, as Show All is: on macOS a hidden push
        # button still gives its row the style's layout margin, 12px of
        # blank band
        self._details_button.setAttribute(Qt.WidgetAttribute.WA_LayoutUsesWidgetRect)
        # The view's rows, beneath the table: '4 rows', or '500 of 1,234 rows'
        # where the rest are summed, with Show All beside it
        self._row_count = QLabel(self)
        self._row_count.setTextFormat(Qt.TextFormat.PlainText)
        self._row_count.setForegroundRole(QPalette.ColorRole.PlaceholderText)
        self._row_count.hide()
        # Shown while the level's rows past the first VIEW_TOP_ROWS are summed
        self._show_all = QPushButton("Show All", self)
        self._show_all.setAutoDefault(False)
        self._show_all.setAttribute(Qt.WidgetAttribute.WA_LayoutUsesWidgetRect)
        self._show_all.setToolTip(
            "Show every row of this level, not the first"
            f" {VIEW_TOP_ROWS:,} and the rest summed"
        )
        self._show_all.clicked.connect(self._show_all_rows)
        self._show_all.hide()
        self._details = QLabel(self)
        self._details.setTextFormat(Qt.TextFormat.PlainText)
        self._details.setTextInteractionFlags(
            Qt.TextInteractionFlag.TextSelectableByMouse
        )
        self._details.hide()
        self._report = QLabel(self)
        self._report.setTextFormat(Qt.TextFormat.PlainText)
        self._command_line = QLineEdit(self)
        self._command_line.setReadOnly(True)
        self._command_line.setToolTip("The yd usage command of this view")
        self._copy_command = QPushButton("Copy", self)
        self._copy_command.setAutoDefault(False)
        self._copy_command.setToolTip("Copy the command line")
        self._copy_command.clicked.connect(
            lambda: copy_to_clipboard(self._command_line.text())
        )
        # Export: the two CSV forms, raw figures first, then the PDF report
        self._export = QPushButton("Export", self)
        self._export.setAutoDefault(False)
        self._export.setToolTip(
            "Save the table's visible columns and rows as a CSV file,"
            " the view as a PDF report, or the report's zip"
        )
        self._export.setEnabled(False)
        export_menu = QMenu(self._export)
        self._export_shown = QAction("Save CSV (As Shown)…", export_menu)
        export_menu.addAction(self._export_shown)
        self._export_shown.setToolTip("Every cell as the table shows it")
        self._export_shown.triggered.connect(partial(self._export_csv, False))
        self._export_raw = QAction("Save CSV (yd usage --csv)…", export_menu)
        export_menu.addAction(self._export_raw)
        self._export_raw.setToolTip(
            "The view as 'yd usage --csv' prints it: hours as decimals,"
            " the cost as a number"
        )
        self._export_raw.triggered.connect(partial(self._export_csv, True))
        self._export_pdf_portrait = QAction("Save PDF Report (Portrait)…", export_menu)
        self._export_pdf_portrait.setToolTip(
            "The view as a report for printing: the period, headline figures"
            " and the table, on as many portrait pages as it needs"
        )
        self._export_pdf_portrait.triggered.connect(partial(self._export_pdf, False))
        self._export_pdf_landscape = QAction(
            "Save PDF Report (Landscape)…", export_menu
        )
        self._export_pdf_landscape.setToolTip(
            "The PDF report on landscape pages, for a wide table"
        )
        self._export_pdf_landscape.triggered.connect(partial(self._export_pdf, True))
        self._export_total = QAction("Include Total Row", export_menu)
        self._export_total.setCheckable(True)
        self._export_total.setChecked(
            bool(
                file_dialogs.dialog_settings().value(
                    SETTING_EXPLORER_EXPORT_TOTAL, True, type=bool
                )
            )
        )
        self._export_total.setToolTip(
            "End an As Shown CSV file with the table's Total row; a PDF report always has it"
        )
        self._export_total.toggled.connect(
            lambda checked: file_dialogs.dialog_settings().setValue(
                SETTING_EXPLORER_EXPORT_TOTAL, checked
            )
        )
        # Each format's exports, then the tick that changes them
        export_menu.addAction(self._export_total)
        export_menu.addSeparator()
        # Each orientation an export of its own, as '--pdf' and
        # '--pdf-landscape' are, rather than a setting to check first
        export_menu.addAction(self._export_pdf_portrait)
        export_menu.addAction(self._export_pdf_landscape)
        export_menu.addSeparator()
        self._export_zip_action = QAction("Save Report Zip…", export_menu)
        self._export_zip_action.setToolTip(
            "The usage report as the Platform sent it: its summary, Compute"
            " Requirement and Instance CSV files"
        )
        self._export_zip_action.triggered.connect(self._export_zip)
        export_menu.addAction(self._export_zip_action)
        export_menu.setToolTipsVisible(True)
        self._export.setMenu(export_menu)

    def _build_configuration_row(self) -> None:
        """
        The configuration, Dark Mode and Select..., hidden until
        show_configuration(): in Commander the main window has them.
        """
        self._config_label = QLabel("Configuration:", self)
        self._config_path = QLabel(self)
        self._config_path.setTextFormat(Qt.TextFormat.PlainText)
        self._config_path.setTextInteractionFlags(
            Qt.TextInteractionFlag.TextSelectableByMouse
        )
        # Ignored, so that a long path cannot widen the window; its tooltip
        # holds the whole of it
        self._config_path.setSizePolicy(
            QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred
        )
        self._select_config = QPushButton("Select…", self)
        self._select_config.setAutoDefault(False)
        self._select_config.setToolTip("Choose another configuration file")
        self._select_config.clicked.connect(self.select_configuration.emit)
        self._dark_mode = QCheckBox("Dark Mode", self)
        self._dark_mode.setToolTip("Show the explorer in dark colours")
        self._dark_mode.hide()
        self._dark_mode.clicked.connect(self.dark_mode_chosen.emit)

    def _lay_out(self) -> None:
        window_row = QHBoxLayout()
        window_row.addWidget(QLabel("Window:", self))
        window_row.addWidget(self._preset)
        window_row.addWidget(QLabel("From", self))
        window_row.addWidget(self._from, 1)
        window_row.addWidget(QLabel("Until", self))
        window_row.addWidget(self._until, 1)
        # Import Report before Kept Reports, which Refresh Report lines up under
        window_row.addWidget(self._import)
        window_row.addWidget(self._kept)
        scope_row = QHBoxLayout()
        scope_row.addWidget(QLabel("Namespace:", self))
        scope_row.addWidget(self._namespace)
        # Estimated cost and Refresh Report at the right, beneath Kept Reports
        scope_row.addStretch(1)
        scope_row.addWidget(self._statuses)
        scope_row.addWidget(self._cost)
        scope_row.addWidget(self._refresh)
        crumb_row = QHBoxLayout()
        crumb_row.addWidget(self._back)
        crumb_row.addWidget(self._forward)
        # The breadcrumb takes the row's spare width, Find no more than it needs
        crumb_row.addWidget(self._breadcrumb, 1)
        crumb_row.addWidget(self._find)
        crumb_row.addWidget(QLabel("Total by:", self))
        crumb_row.addWidget(self._total_by)
        crumb_row.addWidget(self._columns)
        crumb_row.addWidget(self._export)
        notes_row = QHBoxLayout()
        notes_row.addWidget(self._notes, 1)
        notes_row.addWidget(self._details_button, 0, Qt.AlignmentFlag.AlignTop)
        count_row = QHBoxLayout()
        count_row.addWidget(self._row_count)
        count_row.addWidget(self._show_all)
        count_row.addStretch(1)
        command_row = QHBoxLayout()
        command_row.addWidget(self._command_line, 1)
        command_row.addWidget(self._copy_command)
        # The two rows of scope controls, with the dog beside them at the top
        # right, as in the main window
        config_row = QHBoxLayout()
        config_row.addWidget(self._config_label)
        config_row.addWidget(self._select_config)
        config_row.addWidget(self._config_path, 1)
        config_row.addWidget(self._dark_mode)
        # Each row in a widget of its own, so that the rows can be set close
        # together while each keeps the style's spacing between its controls
        # (a row's layout would otherwise take the column's spacing)
        self._config_row = _row_of(config_row, self)
        self._config_row.hide()
        controls = QVBoxLayout()
        controls.setSpacing(CONTROL_ROW_SPACING)
        controls.addWidget(self._config_row)
        controls.addWidget(_row_of(window_row, self))
        controls.addWidget(_row_of(scope_row, self))
        self._branding = QLabel(self)
        self._branding.setPixmap(branding_pixmap())
        self._branding.setFixedSize(BRANDING_IMAGE_SIZE, BRANDING_IMAGE_SIZE)
        top = QHBoxLayout()
        top.addLayout(controls, 1)
        top.addWidget(self._branding, 0, Qt.AlignmentFlag.AlignVCenter)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(*WINDOW_MARGINS)
        layout.addLayout(top)
        # A rule under the scope controls, as under the main window's
        # configuration row, setting them apart from the view below
        self._separator = QFrame(self)
        self._separator.setFrameShape(QFrame.Shape.HLine)
        self._separator.setFrameShadow(QFrame.Shadow.Sunken)
        self._style_separator()
        layout.addWidget(self._separator)
        layout.addLayout(crumb_row)
        layout.addWidget(_TableFrame(self._table, self), 1)
        layout.addLayout(count_row)
        layout.addLayout(notes_row)
        layout.addWidget(self._details)
        layout.addWidget(self._report)
        layout.addLayout(command_row)
        self._show_breadcrumb((TOP_LEVEL,))

    def _add_shortcuts(self) -> None:
        back_keys: list[QKeySequence] = [
            *QKeySequence.keyBindings(QKeySequence.StandardKey.Back),
            QKeySequence("Alt+Left"),
        ]
        if MACOS:
            back_keys.append(QKeySequence("Ctrl+["))
        unique = {key.toString(): key for key in back_keys if not key.isEmpty()}
        back = QShortcut(self)
        # One shortcut holding every key: two matching one press would be
        # ambiguous to Qt, and neither would fire
        back.setKeys(list(unique.values()))
        back.activated.connect(self._step_back)
        forward_keys: list[QKeySequence] = [
            *QKeySequence.keyBindings(QKeySequence.StandardKey.Forward),
            QKeySequence("Alt+Right"),
        ]
        if MACOS:
            forward_keys.append(QKeySequence("Ctrl+]"))
        unique = {key.toString(): key for key in forward_keys if not key.isEmpty()}
        self._forward_shortcut = QShortcut(self)
        self._forward_shortcut.setKeys(list(unique.values()))
        self._forward_shortcut.activated.connect(self._step_forward)
        QShortcut(QKeySequence("Ctrl+R"), self, self._rerun)
        self._find_shortcut = QShortcut(QKeySequence.StandardKey.Find, self)
        self._find_shortcut.activated.connect(self._focus_find)
        for keys, step in (
            (QKeySequence(QKeySequence.StandardKey.ZoomIn), 1),
            # Cmd/Ctrl+=, the unshifted key, which ZoomIn does not include
            (QKeySequence("Ctrl+="), 1),
            (QKeySequence(QKeySequence.StandardKey.ZoomOut), -1),
            (QKeySequence("Ctrl+0"), 0),
        ):
            QShortcut(keys, self).activated.connect(partial(self._zoom, step))

    # The window's interface -------------------------------------------------

    def reset(self, title: str) -> None:
        """
        A new configuration: retitled, its namespaces listed, and its
        report awaiting Fetch Report.
        """
        self.setWindowTitle(title)
        self._namespace.clear()
        self._namespace.addItem(ALL_NAMESPACES)
        self._listed_namespaces = []
        self._report_namespaces = set()
        self._shown = None
        self._start = None
        self._hidden = _remembered_hidden()
        self._shown_inputs = None
        self._shown_window = None
        self._shown_document = None
        self._shown_notes = []
        self._kept_items = []
        self._model.clear()
        self._export.setEnabled(False)
        self._forward_levels = []
        self._requested_forward = []
        self._show_breadcrumb((TOP_LEVEL,))
        self._show_find(TOP_LEVEL)
        self._show_all.hide()
        self._row_count.hide()
        self._say([])
        self._report.clear()
        self._command_line.clear()
        self._list_namespaces()
        self._list_reports()
        self._await_fetch()

    def show_configuration(self, path: str) -> None:
        """
        Show the configuration row, naming 'path', with Select...: for the
        explorer run on its own, which chooses its configuration itself.
        """
        self._config_path.setText(path)
        self._config_path.setToolTip(path)
        self._config_row.show()

    def offer_dark_mode(self, dark: bool) -> None:
        """
        Show Dark Mode in the configuration row, ticked if 'dark': for the
        explorer run on its own, which has no main window to set it from.
        """
        self._dark_mode.setChecked(dark)
        self._dark_mode.show()

    def set_namespace(self, namespace: str) -> None:
        """
        Start on a namespace, as `yd commander -n` gives it: in the Namespace
        control, awaiting Fetch Report.
        """
        self._namespace.setCurrentText(namespace)
        self._await_fetch()

    def start(self, view: StartView) -> None:
        """
        Open on a view, as `yd usage --explorer` gives it: the controls set
        to its scope (the window by its preset where one gives it, else
        Custom), its figure columns hidden for this window alone, and the
        view fetched at once, its levels the breadcrumb.
        """
        scope = view.scope
        now = datetime.now(timezone.utc)
        window = (scope.from_text, scope.until_text)
        preset = next(
            (p for p in PRESETS if preset_window(p, now) == window), CUSTOM_PRESET
        )
        widgets = (self._preset, self._from, self._until, self._namespace, self._cost)
        for widget in widgets:
            widget.blockSignals(True)
        self._preset.setCurrentText(preset)
        self._from.setText(scope.from_text)
        self._until.setText(scope.until_text)
        self._namespace.setCurrentText(scope.namespace or ALL_NAMESPACES)
        self._cost.setChecked(scope.cost)
        for widget in widgets:
            widget.blockSignals(False)
        self._counted = scope.statuses
        self._staged_statuses = scope.statuses or USAGE_STATUSES
        for action in cast(QMenu, self._statuses.menu()).actions():
            action.setChecked(action.data() in self._staged_statuses)
        self._statuses.setText(statuses_text(scope.statuses))
        self._hidden = set(view.hidden)
        self._remember_cost = False
        self._pending = False
        self._fetch_overlay.hide()
        self._typed = self._start_typed = self._typed_inputs()
        self._start = view
        self._requested_inputs = self._control_inputs()
        self._request(_View(scope, view.levels), refresh=view.refresh)

    def _zoom(self, step: int) -> None:
        """
        Make the table's text a point larger (1) or smaller (-1), within
        MIN_OUTPUT_FONT_SIZE and MAX_OUTPUT_FONT_SIZE, or put it back to the
        default size (0), and remember it for the next session.
        """
        size = (
            self._default_font_size
            if step == 0
            else self._table.font().pointSize() + step
        )
        size = max(MIN_OUTPUT_FONT_SIZE, min(MAX_OUTPUT_FONT_SIZE, size))
        font = QFont(self._table.font())
        font.setPointSize(size)
        self._table.setFont(font)
        self._fit_rows()
        self._fit_columns()
        file_dialogs.dialog_settings().setValue(SETTING_EXPLORER_FONT_SIZE, size)

    def _fit_rows(self) -> None:
        """
        The rows' height for the table's font, keeping the style's padding.
        """
        vertical = self._table.verticalHeader()
        if vertical is not None:
            height = QFontMetrics(self._table.font()).height()
            vertical.setDefaultSectionSize(height + self._row_padding)

    def set_dark(self, dark: bool) -> None:
        self._dark = dark
        for pick in (self._from_pick, self._until_pick):
            pick.setIcon(_calendar_icon(dark))
        self._colour_notes()
        self._style_separator()
        self._grid_style = _GridStyle(dark)
        self._table.setStyle(self._grid_style)
        header = self._table.horizontalHeader()
        if header is not None:
            header.setStyle(self._grid_style)
            header.update()
        frame = self._table.parentWidget()
        if frame is not None:
            frame.update()

    def _style_separator(self) -> None:
        """
        The rule under the scope controls painted by hand in Dark Mode, where
        the native sunken line all but disappears, as the main window's are.
        """
        self._separator.setStyleSheet(DARK_SEPARATOR_STYLE if self._dark else "")

    def shut_down(self) -> None:
        """
        Stop every child and close the window.
        """
        self._runner.stop_all()
        self._namespace_runner.stop_all()
        self._reports_runner.stop_all()
        self._csv_runner.stop_all()
        self._import_runner.stop_all()
        self._tick.stop()
        self.close()

    def breadcrumb_text(self) -> str:
        """
        The breadcrumb as shown: each level's label, joined by
        CRUMB_SEPARATOR ('All', then the value drilled into at each level).
        """
        levels = self._shown.levels if self._shown else (TOP_LEVEL,)
        return CRUMB_SEPARATOR.join(level.label for level in levels)

    # Events -----------------------------------------------------------------

    def keyPressEvent(self, a0: QKeyEvent | None) -> None:
        # Esc does nothing: the window is a workspace, closed by its close
        # button, not a dialog to dismiss
        if a0 is not None and a0.key() == Qt.Key.Key_Escape:
            a0.accept()
            return
        super().keyPressEvent(a0)

    def eventFilter(self, a0: QObject | None, a1: QEvent | None) -> bool:
        # Find's filter is installed before the table is built
        table = getattr(self, "_table", None)
        if a0 is not None and table is not None and a0 is table.viewport():
            if a1 is not None and a1.type() == QEvent.Type.Resize:
                self._fill_width()
            return super().eventFilter(a0, a1)
        if (
            a0 is self._find
            and isinstance(a1, QKeyEvent)
            and a1.type() == QEvent.Type.KeyPress
            and a1.key() == Qt.Key.Key_Escape
        ):
            self._find.clear()
            self._apply_find()
            return True
        if (
            a0 is self._table
            and isinstance(a1, QKeyEvent)
            and (a1.type() == QEvent.Type.KeyPress)
        ):
            if a1.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
                # Under Fetch Report, the default button, as from any control
                if self._fetch_overlay.isVisible():
                    self._fetch.click()
                else:
                    self._drill(self._table.currentIndex().row())
                return True
            if a1.matches(QKeySequence.StandardKey.Copy):
                self._copy_cells()
                return True
        return super().eventFilter(a0, a1)

    def closeEvent(self, a0: QCloseEvent | None) -> None:
        file_dialogs.dialog_settings().setValue(
            SETTING_EXPLORER_GEOMETRY, self.saveGeometry()
        )
        super().closeEvent(a0)

    # Requests ---------------------------------------------------------------

    def _list_reports(self) -> None:
        """
        Start listing the kept reports (yd usage --reports); with base
        arguments Commander cannot build, nothing.
        """
        try:
            self._base_args()
        except UnusableArguments:
            return
        self._reports_runner.run(["--reports"])

    def _on_reports(self, result: RunResult) -> None:
        """
        Kept Reports filled with the reports listed, the last fetched first;
        disabled with none, or when they could not be listed, which is
        logged and said on it, and beneath the table while it shows nothing.
        """
        document = result.document
        reports = (
            [item for item in document if isinstance(item, dict)]
            if result.exit_code == 0 and isinstance(document, list)
            else []
        )
        failure = None
        if result.exit_code not in (0, STOPPED_EXIT_CODE):
            lines = error_lines(result.error) or [result.error.strip()]
            failure = KEPT_FAILED_TOOLTIP.format(message=lines[0])
            self.logged.emit(
                FAILED_LOG.format(
                    command="yd usage --reports",
                    code=result.exit_code,
                    message=lines[0],
                )
            )
            if self._shown is None:
                self._say([failure], error=True)
        self._kept_items = reports
        menu = cast(QMenu, self._kept.menu())
        menu.clear()
        for item in reports:
            namespace = item.get("namespace")
            action = cast(
                QAction,
                menu.addAction(
                    f"{_shown_time(item.get('from', ''))} \u2192"
                    f" {_shown_time(item.get('until', ''))} UTC"
                    f"{KEPT_SEPARATOR}{namespace or ALL_NAMESPACES}"
                ),
            )
            imported = item.get("imported")
            action.setToolTip(
                (f"Imported from {imported}" if imported else "Fetched")
                + f" {_shown_time(item.get('fetched', ''))} UTC, last used"
                f" {_shown_time(item.get('lastUsed', ''))} UTC"
            )
            action.triggered.connect(partial(self._use_kept_report, item))
        self._kept.setEnabled(bool(reports))
        self._kept.setToolTip(failure or (KEPT_TOOLTIP if reports else NO_KEPT_TOOLTIP))

    def _choose_import(self) -> None:
        """
        Import Report: a zip chosen, imported by yd usage --import (the
        cheapest view of it, '--by none', its document giving the window),
        and then shown as a kept report is (_on_imported()).
        """
        try:
            self._base_args()
        except UnusableArguments as error:
            self._say([str(error)], error=True)
            return
        path = self._file_dialogs.select_file(
            caption=IMPORT_CAPTION,
            directory=self._import_directory or self._working_dir(),
            file_pattern=IMPORT_FILTER,
        )
        if path is None:
            return
        self._import_directory = os.path.dirname(path)
        self._import_runner.run(["--import", path, "--by", "none"])

    def _on_imported(self, result: RunResult) -> None:
        """
        An import done: its report shown at the top level for its own window
        and every namespace, as a kept report chosen is, and Kept Reports
        listed again; a failure said beneath the table and logged, the view
        shown left as it is.
        """
        if result.exit_code == STOPPED_EXIT_CODE:
            return
        document = result.document
        if result.exit_code != 0 or not isinstance(document, dict):
            lines = error_lines(result.error) or [result.error.strip()]
            self.logged.emit(
                FAILED_LOG.format(
                    command="yd usage --import",
                    code=result.exit_code,
                    message=lines[0],
                )
            )
            self._say(lines, error=True)
            return
        self._use_kept_report(
            {"from": document.get("from"), "until": document.get("until")}
        )
        self._list_reports()

    def _use_kept_report(self, item: dict) -> None:
        """
        A kept report chosen: the controls set to its window and namespace
        (the window as Custom), and the report shown at once, at the top
        level: it is used again, not fetched, so it waits for no Fetch Report.
        """
        self._preset.blockSignals(True)
        self._preset.setCurrentText(CUSTOM_PRESET)
        self._preset.blockSignals(False)
        self._from.setText(window_time(str(item.get("from", ""))))
        self._until.setText(window_time(str(item.get("until", ""))))
        self._namespace.setCurrentText(str(item.get("namespace") or ALL_NAMESPACES))
        self._resolve(refresh=False)

    def _list_namespaces(self) -> None:
        """
        Start the namespace listing; with base arguments Commander cannot
        build, nothing (the view's own request says why).
        """
        try:
            self._base_args()
        except UnusableArguments:
            return
        self._namespace_runner.run(["namespaces"])

    def _request(
        self,
        view: _View,
        refresh: bool = False,
        forward: list[Level] | None = None,
    ) -> None:
        """
        Run a view; 'forward' the levels Forward re-enters once it is shown
        (none: any step but Back, a crumb or Forward clears them).
        """
        arguments = view_args(view.scope, list(view.levels), refresh)
        self._requested_forward = list(forward or [])
        # Nothing heard of this run's fetch yet
        self._fetch_progress = None
        self._requested = view
        self._resolving = not view.scope.pinned
        self._resolving_refresh = refresh
        try:
            self._requested_args = [*self._base_args(), *arguments]
            self._requested_line = command_line(
                self._requested_args, directory=self._working_dir()
            )
        except UnusableArguments:
            # The runner reports it as that request's failure
            self._requested_args = None
            self._requested_line = ""
        if self._requested_line:
            # Every view's command, as Commander logs its own
            self.logged.emit(
                f"{EXECUTING}'{self._requested_line}'"
                f" in directory '{self._working_dir()}'"
            )
        self._runner.run(arguments)
        viewport = self._table.viewport()
        if viewport is not None:
            viewport.setCursor(Qt.CursorShape.BusyCursor)

    def _request_levels(
        self,
        levels: list[Level] | tuple[Level, ...],
        forward: list[Level] | None = None,
    ) -> None:
        if self._shown is not None:
            self._request(_View(self._shown.scope, tuple(levels)), forward=forward)

    def _control_inputs(self) -> tuple[str, str, str, str]:
        return (
            self._from.text(),
            self._until.text(),
            self._namespace.currentText(),
            self._preset.currentText(),
        )

    def _put_back_controls(self) -> None:
        """
        The Window, From, Until and Namespace controls as they were for the
        scope shown, without running anything.
        """
        if self._shown_inputs is None:
            return
        from_text, until_text, namespace, preset = self._shown_inputs
        for widget in (self._preset, self._from, self._until, self._namespace):
            widget.blockSignals(True)
        self._preset.setCurrentText(preset)
        self._from.setText(from_text)
        self._until.setText(until_text)
        self._namespace.setCurrentText(namespace)
        for widget in (self._preset, self._from, self._until, self._namespace):
            widget.blockSignals(False)
        self._typed = self._typed_inputs()

    def _typed_inputs(self) -> tuple[str, str, str | None]:
        namespace = self._namespace.currentText().strip()
        return (
            self._from.text().strip(),
            self._until.text().strip(),
            None if namespace in ("", ALL_NAMESPACES) else namespace_of(namespace),
        )

    def _resolve(self, refresh: bool, window: tuple[str, str] | None = None) -> None:
        """
        A new first run: the window as typed, or the one given, at the top
        level.
        """
        self._pending = False
        self._fetch_overlay.hide()
        self._typed = self._typed_inputs()
        self._requested_inputs = self._control_inputs()
        from_text, until_text, namespace = self._typed
        if window is not None:
            from_text, until_text = window
        scope = Scope(
            from_text,
            until_text,
            namespace,
            self._cost.isChecked(),
            statuses=self._counted,
        )
        # A start not yet shown, its window and namespace as they were: its
        # own levels again
        start = self._start
        levels = (
            start.levels
            if start is not None and window is None and self._typed == self._start_typed
            else (TOP_LEVEL,)
        )
        self._request(_View(scope, levels), refresh=refresh)

    def _namespace_chosen(self) -> None:
        """
        A namespace chosen: loaded at once, in the shown report's window, when
        a report kept for that window covers it, since yd usage then reads
        that report rather than fetching one; else awaiting Fetch Report, as
        any other control changed is.
        """
        typed = self._typed_inputs()
        if typed != self._typed and self._kept_report_covers(typed):
            shown = cast(_View, self._shown)
            self._resolve(
                refresh=False, window=(shown.scope.from_text, shown.scope.until_text)
            )
            return
        self._await_fetch()

    def _kept_report_covers(self, typed: tuple[str, str, str | None]) -> bool:
        """
        Whether, with From and Until as they were for the report shown, a
        report kept with exactly its window is the namespace's own (or every
        namespace's, for All namespaces), or every namespace's covering it:
        asked for every one, or naming it, a namespace refused being left out
        of the names. Exact windows, so that yd usage's own rules for which
        kept window matches stay its own.
        """
        if (
            self._shown is None
            or self._resolving
            or self._typed is None
            or self._shown_window is None
            or typed[:2] != self._typed[:2]
        ):
            return False
        namespace = typed[2]
        for item in self._kept_items:
            if (item.get("from"), item.get("until")) != self._shown_window:
                continue
            kept_namespace = item.get("namespace") or None
            if kept_namespace == namespace:
                return True
            covered = item.get("namespaces")
            if (
                namespace is not None
                and kept_namespace is None
                and (covered is None or namespace in covered)
            ):
                return True
        return False

    @property
    def _busy(self) -> bool:
        """
        Whether the view actions (drilling, sorting, Back, the crumbs, Total
        by) wait: a new report is being fetched, or awaits Fetch Report.
        """
        return self._resolving or self._pending

    def _await_fetch(self) -> None:
        """
        After the window or namespace controls change (or with nothing asked
        for yet): the table dimmed under Fetch Report while they name a report
        other than the one shown, and clear again once they name it.
        """
        self._pending = self._shown is None or self._typed_inputs() != self._typed
        if self._pending:
            self._fetch_overlay.show_over_table()
        else:
            self._fetch_overlay.hide()

    def _rerun(self) -> None:
        """
        Fetch the report the controls name, while one awaits Fetch Report;
        else run the latest view again (the one shown, or one that failed).
        """
        if self._pending:
            self._resolve(refresh=False)
        elif self._requested is not None:
            self._request(self._requested)

    def _runner_stop(self) -> None:
        self._runner.stop()

    # Controls ---------------------------------------------------------------

    def _fill_window(self, preset: str) -> None:
        from_text, until_text = preset_window(preset, datetime.now(timezone.utc))
        self._from.setText(from_text)
        self._until.setText(until_text)

    def _preset_chosen(self, _index: int) -> None:
        preset = self._preset.currentText()
        if preset == CUSTOM_PRESET:
            return
        self._fill_window(preset)
        file_dialogs.dialog_settings().setValue(SETTING_EXPLORER_PRESET, preset)
        self._await_fetch()

    def _day_picker(
        self, field: QLineEdit, until: bool
    ) -> tuple[QAction, QCalendarWidget]:
        """
        A calendar icon at the end of From or Until, opening a calendar: a
        day chosen is its start (From) or its end (Until), in UTC, as if
        typed.
        """
        action = field.addAction(
            _calendar_icon(self._dark), QLineEdit.ActionPosition.TrailingPosition
        )
        assert action is not None
        action.setToolTip(
            "Choose the last day of the window: it ends at the day's end (UTC)"
            if until
            else "Choose the first day of the window: it starts at midnight (UTC)"
        )
        menu = QMenu(field)
        calendar = QCalendarWidget(menu)
        widget = QWidgetAction(menu)
        widget.setDefaultWidget(calendar)
        menu.addAction(widget)
        menu.aboutToShow.connect(partial(self._open_calendar, field, calendar, until))
        calendar.clicked.connect(partial(self._day_chosen, field, menu, until))
        calendar.activated.connect(partial(self._day_chosen, field, menu, until))
        action.setMenu(menu)
        # Opened beneath the field, its right edge at the field's
        action.triggered.connect(
            lambda _checked=False: menu.popup(
                field.mapToGlobal(
                    QPoint(field.width() - menu.sizeHint().width(), field.height())
                )
            )
        )
        return action, calendar

    @staticmethod
    def _open_calendar(
        field: QLineEdit, calendar: QCalendarWidget, until: bool
    ) -> None:
        """
        A calendar opened at the day its field names, else at today, its
        weekends shown as every other day is (Qt makes them red): Monday's
        format, which sets no colour, so they follow the mode's palette.
        """
        day = day_of(field.text(), until) or date.today()
        calendar.setSelectedDate(QDate(day.year, day.month, day.day))
        weekday = calendar.weekdayTextFormat(Qt.DayOfWeek.Monday)
        for weekend in (Qt.DayOfWeek.Saturday, Qt.DayOfWeek.Sunday):
            calendar.setWeekdayTextFormat(weekend, weekday)

    def _day_chosen(
        self, field: QLineEdit, menu: QMenu, until: bool, chosen: QDate
    ) -> None:
        day = date(chosen.year(), chosen.month(), chosen.day())
        field.setText(day_end_text(day) if until else day_start_text(day))
        menu.close()
        self._typed_window()
        self._await_fetch()

    def _typed_window(self, *_args) -> None:
        self._preset.blockSignals(True)
        self._preset.setCurrentText(CUSTOM_PRESET)
        self._preset.blockSignals(False)

    def _cost_toggled(self, checked: bool) -> None:
        self._remember_cost = True
        file_dialogs.dialog_settings().setValue(SETTING_EXPLORER_COST, checked)
        shown = self._shown
        if self._pending:
            # Taken by the fetch to come
            return
        if shown is None or self._resolving:
            # A new scope's first run, again with the new cost
            self._resolve(refresh=self._resolving and self._resolving_refresh)
            return
        self._request(_View(replace(shown.scope, cost=checked), shown.levels))

    def _stage_status(self, status: str, *_checked: bool) -> None:
        """
        A status ticked or unticked in Statuses' menu, which stays open: the
        ticks staged, the last one unticked staying ticked.
        """
        staged = set(self._staged_statuses) ^ {status}
        if staged:
            self._staged_statuses = tuple(s for s in USAGE_STATUSES if s in staged)
        for action in cast(QMenu, self._statuses.menu()).actions():
            action.setChecked(action.data() in self._staged_statuses)

    def _apply_statuses(self) -> None:
        """
        Statuses' menu closed: the view shown counted again for the statuses
        then ticked, on the same report, if they differ from those counted; a
        sort by a status no longer counted dropped, as yd usage refuses it,
        or by one counted alone, whose column the total is.
        """
        staged = self._staged_statuses
        counted = () if len(staged) == len(USAGE_STATUSES) else staged
        if counted == self._counted:
            return
        self._counted = counted
        self._statuses.setText(statuses_text(counted))
        shown = self._shown
        if self._pending:
            # Taken by the fetch to come
            return
        if shown is None or self._resolving:
            # A new scope's first run, again with the new statuses
            self._resolve(refresh=self._resolving and self._resolving_refresh)
            return
        # A status keeps its column while counted with others; counted
        # alone, its time is the total column
        columned = counted if len(counted) != 1 else ()
        levels = []
        for level in shown.levels:
            sort = tuple(
                key
                for key in level.sort
                if key not in USAGE_STATUSES
                or key in (columned if counted else USAGE_STATUSES)
            )
            levels.append(
                replace(level, sort=sort, reverse=level.reverse if sort else False)
            )
        self._request(_View(replace(shown.scope, statuses=counted), tuple(levels)))

    def _stage_total_by(self, key: str) -> None:
        """
        A key ticked or unticked in Total by's menu, which stays open: the
        ticks staged (toggled_by()), none ticked totalling by nothing.
        """
        self._staged_by = toggled_by(self._staged_by, key)
        for action in cast(QMenu, self._total_by.menu()).actions():
            action.setChecked(action.data() in self._staged_by)

    def _apply_total_by(self) -> None:
        """
        Total by's menu closed: the level regrouped by the keys then ticked,
        in one run, if they differ from those shown.
        """
        current = self._shown
        level = current.levels[-1] if current is not None else None
        by = self._staged_by
        if current is None or level is None or by == level.by or self._busy:
            self._show_total_by()
            return
        # A sort key this level no longer shows is dropped
        sort = tuple(
            key for key in level.sort if key in USAGE_SORT_VALUE_KEYS or key in by
        )
        changed = replace(
            level,
            by=by,
            sort=sort,
            reverse=level.reverse if sort else False,
            # Find looks in the first key's column: another first key, another
            # column, so it is emptied
            match=level.match if by[:1] == level.by[:1] else "",
        )
        self._request_levels((*current.levels[:-1], changed))

    def _heading_clicked(self, column: int) -> None:
        """
        A heading clicked: the view sorted by its column alone, or by the
        same keys reversed where it is the first of them; with Shift, its
        column added as the next sort key, or dropped where it is one (the
        last key left reversed instead). One '--reverse' turns every key.
        """
        key = self._model.sort_key(column)
        current = self._shown
        if key is None or current is None or self._busy:
            self._show_sort_indicator()
            return
        level = current.levels[-1]
        keys: tuple[str, ...] = level.sort or ("total",)
        first = keys[0]
        reverse = level.reverse
        shift = bool(
            QApplication.keyboardModifiers() & Qt.KeyboardModifier.ShiftModifier
        )
        if shift and key not in keys:
            keys = (*keys, key)
        elif shift and len(keys) > 1:
            keys = tuple(k for k in keys if k != key)
        elif first == key:
            reverse = not reverse
        else:
            keys, reverse = (key,), False
        self._request_levels(
            (*current.levels[:-1], replace(level, sort=keys, reverse=reverse))
        )

    def _focus_find(self) -> None:
        self._find.setFocus()
        self._find.selectAll()

    def _apply_find(self) -> None:
        """
        Find's text applied to the level shown, unless it holds it already.
        """
        self._find_timer.stop()
        current = self._shown
        text = self._find.text()
        if current is None or self._busy or current.levels[-1].match == text:
            return
        level = current.levels[-1]
        if not level.by:
            return
        self._request_levels((*current.levels[:-1], replace(level, match=text)))

    def _show_find(self, level: Level) -> None:
        """
        Find as a level has it: its text, and the column it looks in; at a
        level totalled by no key, none, and Find greyed.
        """
        self._find_timer.stop()
        if self._find.text() != level.match:
            self._find.setText(level.match)
        placeholder = (
            f"Find in {heading(level.by[0])}…" if level.by else FIND_NOTHING_TEXT
        )
        self._find.setEnabled(bool(level.by))
        self._find.setPlaceholderText(placeholder)
        # Wide enough to read its placeholder, the clear button beside it
        self._find.setMinimumWidth(
            self._find.fontMetrics().horizontalAdvance(placeholder) + FIND_FIELD_ROOM
        )

    def _show_row_menu(self, position: QPoint) -> None:
        index = self._table.indexAt(position)
        viewport = self._table.viewport()
        if index.isValid() and viewport is not None:
            self._row_menu(index).popup(viewport.mapToGlobal(position))

    def _row_menu(self, index: QModelIndex) -> QMenu:
        """
        A cell's right-click menu: drill into its row, filter to its value
        (a key of several), copy it or the selection, and, inside Commander,
        show a YellowDog ID it holds; a row among several selected drills into
        or filters to all of their values together.
        """
        menu = QMenu(self)
        menu.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        row, column = index.row(), index.column()
        model = self._model
        groups = self._menu_groups(row)
        current = self._shown
        idle = current is not None and not self._busy
        if groups and current is not None:
            levels = drill_rows(list(current.levels), groups)
            if levels is not None:
                _menu_action(
                    menu,
                    f"Drill Into '{_menu_value(levels[-1].label)}'",
                    partial(self._request_levels, levels),
                    idle,
                )
            by = model.by
            if column < len(by) and len(by) > 1:
                narrower = narrowed_rows(list(current.levels), by[column], groups)
                _menu_action(
                    menu,
                    f"Filter to '{_menu_value(narrower[-1].label)}'",
                    partial(self._request_levels, narrower),
                    idle,
                )
        if not menu.isEmpty():
            menu.addSeparator()
        text = str(model.data(index) or "")
        _menu_action(
            menu,
            f"Copy '{_menu_value(text)}'",
            partial(copy_to_clipboard, text),
            bool(text),
        )
        _menu_action(menu, "Copy Selected Cells", self._copy_cells)
        if self._show_ydid is not None and YDID_HIGHLIGHT_RE.fullmatch(text):
            menu.addSeparator()
            _menu_action(
                menu,
                f"Show '{_menu_value(text)}' in Commander",
                partial(self._show_ydid, text),
            )
        return menu

    def _menu_groups(self, row: int) -> list[dict]:
        """
        The groups a row's menu acts on: those of every row selected, in the
        table's order, where the row is one of them, else its own; the Total
        and summed rows, no groups, left out.
        """
        model = self._model
        selection = self._table.selectionModel()
        rows = sorted(
            {index.row() for index in selection.selectedIndexes()}
            if selection is not None
            else set()
        )
        if row not in rows:
            rows = [row]
        return [group for r in rows if (group := model.group(r)) is not None]

    def _row_tooltip(self, levels: tuple[Level, ...]) -> str | None:
        """
        What a row of this level leads to, said on it: the key the next
        level totals by (the same for every row), nothing at the last.
        """
        group = self._model.group(0)
        deeper = drill(list(levels), group) if group is not None else None
        if deeper is None:
            return None
        return (
            f"Double-click to show it by {heading(deeper[-1].by[0])};"
            " right-click for more"
        )

    def _drill(self, row: int) -> None:
        group = self._model.group(row)
        if group is None or self._shown is None or self._busy:
            return
        levels = drill(list(self._shown.levels), group)
        if levels is not None:
            self._request_levels(levels)

    def _step_back(self) -> None:
        shown = self._shown
        if shown is not None and not self._busy and len(shown.levels) > 1:
            self._request_levels(
                shown.levels[:-1],
                forward=[shown.levels[-1], *self._forward_levels],
            )

    def _crumb_clicked(self, depth: int) -> None:
        shown = self._shown
        if shown is not None and not self._busy:
            self._request_levels(
                shown.levels[: depth + 1],
                forward=[*shown.levels[depth + 1 :], *self._forward_levels],
            )

    def _step_forward(self) -> None:
        """
        Forward: the next level Back or a crumb left, entered again.
        """
        shown = self._shown
        if shown is not None and not self._busy and self._forward_levels:
            following, *rest = self._forward_levels
            self._request_levels((*shown.levels, following), forward=rest)

    def _show_column_menu(self, position: QPoint) -> None:
        header = self._table.horizontalHeader()
        if header is not None:
            column = header.logicalIndexAt(position)
            self._column_menu(column).exec(header.mapToGlobal(position))

    def _column_menu(self, column: int = -1) -> QMenu:
        """
        The heading's right-click menu: for a grouping column, moving it a
        place left or right among the keys the level is totalled by, and
        removing it from them, a regrouping the command line shows as
        '--by'; for a figure column, hiding it; then Columns' ticks
        (_fill_column_menu()). A figure column does not move: yd usage
        prints them in its own order, which the table keeps; nor does the
        Total row's label column at a level totalled by no key.
        """
        menu = _TickMenu(self)
        model = self._model
        # The ticks first, since filling them clears the menu
        self._fill_column_menu(menu)
        if not 0 <= column < model.columnCount():
            return menu
        name = model.heading(column)
        figure = model.figure_at(column)
        actions: list[QAction] = []
        if figure is None and model.by:
            for text, step in (("Left", -1), ("Right", 1)):
                moved = self._key_move(column, step)
                action = QAction(f"Move '{name}' {text}", menu)
                action.setEnabled(not self._busy and moved is not None)
                action.triggered.connect(partial(self._regroup, moved))
                actions.append(action)
            removed = self._key_removed(column)
            remove = QAction(f"Remove '{name}'", menu)
            remove.setEnabled(not self._busy and removed is not None)
            remove.triggered.connect(partial(self._regroup, removed))
            actions.append(remove)
        elif figure is not None:
            hide = QAction(f"Hide '{name}'", menu)
            hide.setEnabled(
                figure in HIDEABLE_COLUMNS and self._visible_figures() != [figure]
            )
            hide.triggered.connect(partial(self._show_column, figure, False))
            actions.append(hide)
        first = menu.actions()[0] if menu.actions() else None
        for action in actions:
            menu.insertAction(first, action)
        menu.insertSeparator(first)
        return menu

    def _shown_by(self, column: int) -> tuple[tuple[str, ...], str] | None:
        """
        The keys the level shown totals by and the one a grouping column
        shows; None for another column or with nothing shown.
        """
        shown = self._shown
        if shown is None or self._model.figure_at(column) is not None:
            return None
        by = shown.levels[-1].by
        return (by, by[column]) if column < len(by) else None

    def _key_move(self, column: int, step: int) -> tuple[str, ...] | None:
        """
        The keys with a grouping column's moved a place left (-1) or right
        (1); None at that end of them.
        """
        found = self._shown_by(column)
        return moved_key(*found, step) if found is not None else None

    def _key_removed(self, column: int) -> tuple[str, ...] | None:
        """
        The keys without a grouping column's, none for the last: totalled by
        nothing, as Total by does.
        """
        found = self._shown_by(column)
        return toggled_by(*found) if found is not None else None

    def _regroup(self, by: tuple[str, ...] | None, *_checked: bool) -> None:
        """
        The level shown totalled by these keys, as Total by regroups it.
        """
        if by is not None and not self._busy:
            self._staged_by = by
            self._apply_total_by()

    def _fill_column_menu(self, menu: QMenu) -> None:
        """
        A tick for each figure column but the cost (which Estimated cost
        adds), the status columns after a separator, ticked as shown now:
        the heading's right-click menu and Columns' alike.
        """
        menu.clear()
        for key in HIDEABLE_COLUMNS:
            # The statuses hidden at first, apart, then the total and share
            if key in (STATUS_COLUMNS[0], "total"):
                menu.addSeparator()
            action = cast(QAction, menu.addAction(figure_heading(key)))
            action.setCheckable(True)
            action.setChecked(key not in self._hidden)
            if key in USAGE_STATUSES and key not in (self._counted or USAGE_STATUSES):
                # No column to show: its time is not counted
                action.setEnabled(False)
                action.setToolTip("Not counted: tick it in Statuses")
            elif self._counted == (key,):
                # Counted alone: its time is the total column
                action.setEnabled(False)
                action.setToolTip("Counted alone: the total column is its time")
            elif self._visible_figures() == [key]:
                # The last figure column shown stays shown
                action.setEnabled(False)
                action.setToolTip("The last column shown")
            action.toggled.connect(partial(self._show_column, key))

    def _show_column(self, key: str, shown: bool, *_checked: bool) -> None:
        if not shown and self._visible_figures() == [key]:
            # The last figure column stays: --columns cannot be empty
            return
        # The column remembered as the user left it; the rest as remembered,
        # not as a start hid them
        remembered = _remembered_hidden()
        if shown:
            self._hidden.discard(key)
            remembered.discard(key)
        else:
            self._hidden.add(key)
            remembered.add(key)
        file_dialogs.dialog_settings().setValue(
            SETTING_EXPLORER_HIDDEN_COLUMNS,
            ",".join(k for k in HIDEABLE_COLUMNS if k in remembered),
        )
        self._apply_hidden_columns()
        self._fit_columns()
        self._show_command_line()

    def _visible_figures(self) -> list[str]:
        """
        The figure columns shown, in their order.
        """
        model = self._model
        return [
            figure
            for column in range(model.key_columns, model.columnCount())
            if not self._table.isColumnHidden(column)
            and (figure := model.figure_at(column)) is not None
        ]

    def _show_command_line(self) -> None:
        """
        The command line of the view shown, with '--columns' where the figure
        columns shown are not those yd usage shows by default
        (default_columns()), so that it prints the table shown.
        """
        shown = self._shown
        if self._shown_args is None or shown is None:
            self._command_line.setText(self._requested_line)
        else:
            self._command_line.setText(
                command_line(
                    [*self._shown_args, *self._columns_args(shown)],
                    directory=self._working_dir(),
                )
            )
        self._command_line.setCursorPosition(0)

    def _columns_args(self, shown: "_View") -> list[str]:
        """
        '--columns' and the figure columns shown, where they are not those
        yd usage shows by default (default_columns()); else nothing.
        """
        visible = self._visible_figures()
        default = default_columns(
            shown.scope.costed,
            shown.scope.statuses or None,
            INSTANCE_LEVEL in self._model.by,
        )
        return (
            ["--columns", ",".join(visible)] if visible and visible != default else []
        )

    def _apply_hidden_columns(self) -> None:
        """
        Every column shown bar the figure columns hidden: the view keeps a
        column hidden by its place, which the cost column moves.
        """
        hidden = {self._model.figure_column(key) for key in self._hidden}
        for column in range(self._model.columnCount()):
            self._table.setColumnHidden(column, column in hidden)

    def _fit_columns(self) -> None:
        """
        The columns as wide as their contents, the spare width the table's
        given to its last key column (_fill_width()).
        """
        self._table.resizeColumnsToContents()
        header = self._table.horizontalHeader()
        if header is not None:
            self._natural_widths = {
                column: header.sectionSize(column)
                for column in range(self._model.columnCount())
            }
        self._fill_width()

    def _fill_width(self) -> None:
        """
        The last key column widened by the width the visible columns leave
        of the table's, so that they fill it; as wide as its contents where
        they leave none. Run again as the table changes width.
        """
        header = self._table.horizontalHeader()
        viewport = self._table.viewport()
        if header is None or viewport is None:
            return
        visible = [
            column
            for column in range(self._model.columnCount())
            if not self._table.isColumnHidden(column)
        ]
        keys = [column for column in visible if column < self._model.key_columns]
        if not keys:
            return
        natural = self._natural_widths
        spare = viewport.width() - sum(
            natural.get(column, header.sectionSize(column)) for column in visible
        )
        stretched = keys[-1]
        header.resizeSection(
            stretched,
            natural.get(stretched, header.sectionSize(stretched)) + max(0, spare),
        )

    def _toggle_details(self) -> None:
        self._details.setVisible(not self._details.isVisible())

    def _show_row_count(self, document: dict) -> None:
        """
        The view's row count beneath the table, every row counted, those
        '--top' summed included (the document's total says); none for a view
        with no rows, which its note says, and for the Total row alone (a
        level totalled by no key).
        """
        shown = len(document["groups"]) if document["by"] else 0
        total = document.get("total")
        every = total.get("groups") if isinstance(total, dict) else None
        every = every if isinstance(every, int) else shown
        self._row_count.setText(row_count_text(shown, every))
        self._row_count.setVisible(shown > 0)

    def _show_all_rows(self) -> None:
        """
        Show All: the level shown again with every row.
        """
        current = self._shown
        if current is None or self._busy:
            return
        level = current.levels[-1]
        self._request_levels((*current.levels[:-1], replace(level, all_rows=True)))

    def _export_csv(self, raw: bool) -> None:
        """
        The table saved to a CSV file the user names, in UTF-8: raw, as
        `yd usage --csv` prints the view (_export_raw_csv()), or the visible
        columns' cells as shown, the Total row left out unless Include Total
        Row is ticked or it is the only row (a level totalled by no key); the
        outcome logged, and a failure shown too.
        """
        if raw:
            self._export_raw_csv()
            return
        columns = [
            column
            for column in range(self._model.columnCount())
            if not self._table.isColumnHidden(column)
        ]
        if not columns:
            return
        rows = self._model.text_rows(columns)
        # The Total row alone is the view, whatever Include Total Row says
        if (
            self._model.has_total
            and not self._model.total_alone
            and not self._export_total.isChecked()
        ):
            rows = rows[:-1]
        name = datetime.now().strftime(EXPORT_NAME_FORMAT)
        path = self._file_dialogs.save_file(
            caption="Export CSV",
            directory=os.path.join(self._working_dir(), name),
            file_pattern=EXPORT_FILTER,
        )
        if path is None:
            return
        try:
            with open(path, "w", encoding="utf-8", newline="") as file:
                csv.writer(file).writerows(rows)
        except OSError as error:
            message = EXPORT_FAILED.format(path=path, error=error)
            self.logged.emit(message)
            self._say([message], error=True)
            return
        self.logged.emit(EXPORTED_LOG.format(path=path))

    def _export_raw_csv(self) -> None:
        """
        Save CSV (yd usage --csv): the view shown run as `yd usage --csv`, in its
        report's window (pinned, so the kept report is used again) and never
        refreshed, with the columns shown ('--columns' as the command line
        shown has it), its output written to the file the user names as it
        was printed (_on_csv()), so the file is the command's.
        """
        shown = self._shown
        if shown is None:
            return
        name = datetime.now().strftime(EXPORT_NAME_FORMAT)
        path = self._file_dialogs.save_file(
            caption="Export CSV",
            directory=os.path.join(self._working_dir(), name),
            file_pattern=EXPORT_FILTER,
        )
        if path is None:
            return
        arguments = [
            *view_args(shown.scope, list(shown.levels)),
            *self._columns_args(shown),
        ]
        try:
            line = command_line(
                [*csv_base_args(self._base_args()), *arguments],
                directory=self._working_dir(),
            )
        except UnusableArguments:
            # The runner reports it as the export's failure
            line = ""
        if line:
            self.logged.emit(
                f"{EXECUTING}'{line}' in directory '{self._working_dir()}'"
            )
        self._csv_target = path
        self._csv_runner.run(arguments)

    def _on_csv(self, result: RunResult) -> None:
        """
        The raw CSV export's run ended: its output written to the file named,
        as printed, or why not said and logged.
        """
        path, self._csv_target = self._csv_target, None
        if path is None:
            return
        if result.exit_code != 0 or not isinstance(result.document, str):
            message = EXPORT_FAILED.format(path=path, error=result.error)
            self.logged.emit(message)
            self._say([message], error=True)
            return
        try:
            with open(path, "w", encoding="utf-8", newline="") as file:
                file.write(result.document)
        except OSError as error:
            message = EXPORT_FAILED.format(path=path, error=error)
            self.logged.emit(message)
            self._say([message], error=True)
            return
        self.logged.emit(EXPORTED_LOG.format(path=path))

    def _export_pdf(self, landscape: bool) -> None:
        """
        The view shown, saved as a PDF report to a file the user names: its
        visible columns and rows with the Total row, the tiles from the Total
        row of every column, the scope and notes of the view shown (never of
        controls changed since), on landscape pages for 'landscape'; the
        outcome logged, and a failure shown too.
        """
        shown, document = self._shown, self._shown_document
        if shown is None or document is None:
            return
        model = self._model
        visible = [
            column
            for column in range(model.columnCount())
            if not self._table.isColumnHidden(column)
        ]
        if not visible:
            return
        every = list(range(model.columnCount()))
        rows = model.text_rows(visible)
        headings, body = rows[0], rows[1:]
        total = body.pop() if model.has_total else None
        total_by_heading = None
        if model.has_total:
            all_rows = model.text_rows(every)
            total_by_heading = dict(zip(all_rows[0], all_rows[-1], strict=True))
        key_columns = len([column for column in visible if column < model.key_columns])
        sort_keys = [
            (model.heading(column), key in USAGE_SORT_VALUE_KEYS, most_first)
            for key, most_first in sort_order(shown.levels[-1])
            if (column := model.column_of_sort_key(key)) is not None
        ]
        sort = sort_text(sort_keys) if sort_keys else None
        content = report_content(
            document,
            headings,
            key_columns,
            body,
            total,
            total_by_heading,
            shown.scope.costed,
            list(self._shown_notes),
            sort,
            within=within_texts(shown.levels),
            where=find_text(shown.levels),
        )
        name = datetime.now().strftime(EXPORT_PDF_NAME_FORMAT)
        path = self._file_dialogs.save_file(
            caption="Export PDF",
            directory=os.path.join(self._working_dir(), name),
            file_pattern=EXPORT_PDF_FILTER,
        )
        if path is None:
            return
        try:
            write_pdf(path, content, landscape=landscape)
        except OSError as error:
            message = EXPORT_PDF_FAILED.format(path=path, error=error)
            self.logged.emit(message)
            self._say([message], error=True)
            return
        self.logged.emit(EXPORTED_PDF_LOG.format(path=path))

    def _export_zip(self) -> None:
        """
        The shown view's report, the zip as the Platform sent it and yd usage
        keeps it (the document's 'reportFile'), copied to a file the user
        names; the outcome logged, and a failure shown too.
        """
        document = self._shown_document
        if document is None:
            return
        try:
            name = EXPORT_ZIP_NAME.format(
                start=report_time(str(document.get("from"))),
                end=report_time(str(document.get("until"))),
            )
        except ValueError:
            name = EXPORT_ZIP_FALLBACK_NAME
        path = self._file_dialogs.save_file(
            caption="Save Report Zip",
            directory=os.path.join(self._working_dir(), name),
            file_pattern=EXPORT_ZIP_FILTER,
        )
        if path is None:
            return
        try:
            shutil.copyfile(str(document.get("reportFile") or ""), path)
        except OSError as error:
            message = EXPORT_ZIP_FAILED.format(path=path, error=error)
            self.logged.emit(message)
            self._say([message], error=True)
            return
        self.logged.emit(EXPORTED_ZIP_LOG.format(path=path))

    def _copy_cells(self) -> None:
        """
        The selected cells as tab-separated text, their headings first.
        """
        selection = self._table.selectionModel()
        indexes = selection.selectedIndexes() if selection is not None else []
        if not indexes:
            return
        rows = sorted({index.row() for index in indexes})
        columns = sorted(
            {i.column() for i in indexes if not self._table.isColumnHidden(i.column())}
        )
        chosen = {(index.row(), index.column()) for index in indexes}
        # The headings as written, without the sort marks the header shows
        lines = ["\t".join(self._model.heading(c) for c in columns)]
        for row in rows:
            lines.append(
                "\t".join(
                    str(self._model.data(self._model.index(row, c)))
                    if (row, c) in chosen
                    else ""
                    for c in columns
                )
            )
        copy_to_clipboard("\n".join(lines))

    # Results ----------------------------------------------------------------

    def _on_waiting(self) -> None:
        self._show_elapsed()
        self._overlay.show_over_table()
        self._tick.start()

    def _on_progress(self, received: int | None) -> None:
        """
        The latest run's fetch: None while the Platform builds the report,
        then the bytes received.
        """
        self._fetch_progress = received if received is not None else -1
        if self._overlay.isVisible():
            self._show_elapsed()

    def _show_elapsed(self) -> None:
        elapsed = _minutes_and_seconds(self._runner.elapsed_seconds())
        progress = self._fetch_progress
        if progress is None:
            text = RUNNING_TEXT.format(elapsed=elapsed)
        elif progress < 0:
            text = WAITING_TEXT.format(elapsed=elapsed)
        else:
            text = DOWNLOADING_TEXT.format(size=size_text(progress), elapsed=elapsed)
        self._overlay_text.setText(text)

    def _idle(self) -> None:
        self._tick.stop()
        self._overlay.hide()
        viewport = self._table.viewport()
        if viewport is not None:
            viewport.unsetCursor()

    def _on_result(self, result: RunResult) -> None:
        self._idle()
        view = self._requested
        if view is None:
            return
        if result.exit_code == STOPPED_EXIT_CODE:
            self._first_run_failed()
            self._say([STOPPED_MESSAGE])
            self._sync_controls_to_shown()
            return
        document = result.document
        if result.exit_code == 0 and isinstance(document, dict):
            try:
                self._show_document(view, document, result.warnings)
                self._add_report_namespaces(document)
                return
            except (KeyError, TypeError, ValueError, AttributeError):
                result = replace(
                    result,
                    exit_code=1,
                    error="yd usage printed a document Commander cannot read",
                )
        self._show_failure(result)

    def _show_document(
        self, view: _View, document: dict, warnings: list[str] | None = None
    ) -> None:
        """
        A successful view: shown, its scope pinned to the report's window.
        Raises KeyError, TypeError or ValueError, before anything shown has
        changed, for a document not shaped as `yd usage --json` writes it.
        """
        notes, details = self._notes_of(document)
        notes.extend(warnings or [])
        more = document.get("more")
        # What the PDF report prints: the document and the notes of the view
        # shown, never of the controls; an empty view's line is the report's
        # in the table's place, so not a note too
        shown_notes = [
            note
            for note in (*notes, *details)
            if note not in (NO_INSTANCES, NO_MATCHING_INSTANCES)
        ]
        if view.scope.cost and not view.scope.costed:
            notes.append(NOT_COSTED_NOTE)
            shown_notes.append(NOT_COSTED_NOTE)
        self._model.set_document(document, view.scope.costed)
        self._export.setEnabled(True)
        scope = (
            view.scope
            if view.scope.pinned
            else view.scope.pinned_to(
                str(document.get("from", view.scope.from_text)),
                str(document.get("until", view.scope.until_text)),
            )
        )
        if self._resolving:
            self._shown_inputs = self._requested_inputs
            self._resolving = False
            self._start = None
        self._shown = self._requested = _View(scope, view.levels)
        self._shown_window = (
            str(document.get("from", "")),
            str(document.get("until", "")),
        )
        self._shown_document = document
        self._shown_notes = shown_notes
        self._forward_levels = self._requested_forward
        self._apply_hidden_columns()
        self._model.set_row_tooltip(self._row_tooltip(view.levels))
        self._fit_columns()
        self._show_breadcrumb(view.levels)
        self._sync_controls_to_shown()
        self._shown_args = self._requested_args
        self._show_command_line()
        self._say(notes)
        self._details.setText("\n".join(details))
        self._details_button.setVisible(bool(details))
        if not details:
            self._details.hide()
        self._show_all.setVisible(isinstance(more, dict))
        self._show_row_count(document)
        reused = bool(document.get("reused", True))
        self._report.setText(
            f"Report: {_shown_time(document.get('from', ''))} →"
            f" {_shown_time(document.get('until', ''))} UTC,"
            f" fetched {_shown_time(document.get('fetched', ''))} UTC"
            + (" (kept report reused)" if reused else " (fetched for this view)")
        )
        if not reused:
            self.logged.emit(FETCHED_LOG.format(command=self._requested_line))
            # A report fetched is kept: Kept Reports lists it
            self._list_reports()

    @staticmethod
    def _notes_of(document: dict) -> tuple[list[str], list[str]]:
        """
        The notes strip's lines for a document, and the Details lines: each
        instance type with no list price.
        """
        lines: list[str] = []
        covered = document.get("namespaces")
        if document.get("namespace") is None and isinstance(covered, list):
            # A download from the portal narrowed to some namespaces, or an
            # Application allowed to read usage in some namespaces only
            reason = (
                "the report was downloaded for"
                if document.get("imported")
                else "this Application can read usage in"
            )
            lines.append(
                f"Reporting on the {_plural(len(covered), 'namespace')} {reason}:"
                f" {', '.join(map(str, covered))}"
            )
        if not document["groups"]:
            lines.append(
                NO_MATCHING_INSTANCES if document.get("where") else NO_INSTANCES
            )
        if document.get("pricesRefused"):
            lines.append(PRICES_REFUSED)
        for place in document.get("unreadablePrices") or []:
            lines.append(
                f"Could not read the list prices in {place['provider']}"
                f" {place['region']}; its Instances are not costed"
            )
        unpriced = document.get("unpriced") or []
        details = [
            f"No list price for {item['provider']} {item['region']}"
            f" {item['instanceType']} ({item['pricing']}):"
            f" {duration_text(float(item['runningHours']) * 3600)} running not costed"
            for item in unpriced
        ]
        if unpriced:
            hours = sum(float(item["runningHours"]) for item in unpriced)
            lines.append(
                f"⚠ {_plural(len(unpriced), 'instance type')} had no list price"
                f" ({duration_text(hours * 3600)} running)"
            )
        return lines, details

    def _first_run_failed(self) -> None:
        """
        After a new scope's first run fails or is stopped: the controls put
        back to the scope shown, which later views start from again (with
        nothing shown, the controls keep what was typed, to run again).
        """
        if not self._resolving:
            return
        self._resolving = False
        if self._shown is not None:
            self._put_back_controls()
            self._requested = self._shown
        # With nothing shown, Fetch Report again, for the controls corrected
        # or as they are
        self._await_fetch()

    def _show_failure(self, result: RunResult) -> None:
        self._first_run_failed()
        lines = error_lines(result.error) or [result.error]
        self.logged.emit(
            FAILED_LOG.format(
                command="yd usage", code=result.exit_code, message=lines[0]
            )
        )
        meaning = EXIT_CODE_MEANINGS.get(result.exit_code)
        self._say([*lines, *([meaning] if meaning else [])], error=True)
        self._details_button.hide()
        self._details.hide()
        self._sync_controls_to_shown()

    def _sync_controls_to_shown(self) -> None:
        """
        Total by, Estimated cost (and the cost remembered) and the sort
        indicator as the view shown has them (Total by as the top level's,
        and the other two as they are, with none shown): after a view is
        shown, or a run is stopped or fails.
        """
        self._show_total_by()
        shown = self._shown
        if shown is not None:
            self._show_find(shown.levels[-1])
            cost = bool(shown.scope.cost)
            self._cost.blockSignals(True)
            self._cost.setChecked(cost)
            self._cost.blockSignals(False)
            if self._remember_cost:
                file_dialogs.dialog_settings().setValue(SETTING_EXPLORER_COST, cost)
        self._show_sort_indicator()

    def _show_total_by(self, levels: tuple[Level, ...] | None = None) -> None:
        """
        Total by as the levels given total (by default the view shown's, the
        top level's with none shown): its keys named on the button, and a
        tick for each in a menu of the keys the breadcrumb leaves open.
        """
        if levels is None:
            levels = self._shown.levels if self._shown else (TOP_LEVEL,)
        by = levels[-1].by
        self._total_by.setText(
            ", ".join(heading(key) for key in by) or TOTAL_BY_NONE_TEXT
        )
        self._staged_by = by
        menu = cast(QMenu, self._total_by.menu())
        menu.clear()
        for key in eligible_keys(levels):
            action = cast(QAction, menu.addAction(heading(key)))
            action.setData(key)
            action.setCheckable(True)
            action.setChecked(key in by)
            action.triggered.connect(partial(self._stage_total_by, key))

    def _on_namespaces(self, result: RunResult) -> None:
        document = result.document
        if result.exit_code != 0 or not isinstance(document, list):
            if result.exit_code != STOPPED_EXIT_CODE:
                lines = error_lines(result.error) or [result.error]
                self.logged.emit(
                    FAILED_LOG.format(
                        command="yd list namespaces",
                        code=result.exit_code,
                        message=lines[0],
                    )
                )
            return
        self._listed_namespaces = sorted(
            {
                str(item["namespace"])
                for item in document
                if isinstance(item, dict) and item.get("namespace")
            }
        )
        self._fill_namespaces()

    def _add_report_namespaces(self, document: dict) -> None:
        """
        Add the namespaces a report shown names to the Namespace list, where
        they are new: the Platform lists only namespaces created as Namespace
        resources, so one only in use is known from the report alone.
        """
        names = document.get("reportNamespaces")
        if not isinstance(names, list):
            return
        found = {name for name in names if isinstance(name, str) and name}
        if not found <= self._report_namespaces:
            self._report_namespaces |= found
            self._fill_namespaces()

    def _fill_namespaces(self) -> None:
        """
        The Namespace list: All namespaces, then the listed namespaces and
        the reports' others, marked AD_HOC_SUFFIX, in one order by name; the
        text in the box kept.
        """
        listed = set(self._listed_namespaces)
        names = sorted(listed | self._report_namespaces)
        text = self._namespace.currentText()
        self._namespace.blockSignals(True)
        self._namespace.clear()
        self._namespace.addItems(
            [
                ALL_NAMESPACES,
                *(name if name in listed else name + AD_HOC_SUFFIX for name in names),
            ]
        )
        self._namespace.setCurrentText(text)
        self._namespace.blockSignals(False)
        self._fit_namespace_list()

    def _name_long_namespace(self, text: str) -> None:
        """
        Name a namespace too long for the box in its tooltip, in full.
        """
        box = self._namespace
        line_edit = box.lineEdit()
        room = line_edit.width() if line_edit is not None else box.width()
        fits = box.fontMetrics().horizontalAdvance(text) <= room
        box.setToolTip(NAMESPACE_TOOLTIP if fits else f"{NAMESPACE_TOOLTIP}\n\n{text}")

    def _fit_namespace_list(self) -> None:
        """
        Open the Namespace list as wide as its longest namespace, which the
        box, a typical namespace's width (NAMESPACE_BOX_CHARS), may not show
        whole.
        """
        view = self._namespace.view()
        if view is None:
            return
        scroll_bar = view.verticalScrollBar()
        view.setMinimumWidth(
            view.sizeHintForColumn(0)
            + 2 * view.frameWidth()
            + (scroll_bar.sizeHint().width() if scroll_bar is not None else 0)
        )

    # Showing ----------------------------------------------------------------

    def _say(self, lines: list[str], error: bool = False) -> None:
        self._error_showing = error
        self._notes.setText("\n".join(lines))
        self._notes.setVisible(bool(lines))
        self._colour_notes()

    def _colour_notes(self) -> None:
        if self._error_showing:
            red, green, blue = ERROR_RGB_DARK if self._dark else ERROR_RGB_LIGHT
            self._notes.setStyleSheet(
                f"QTextEdit {{ color: rgb({red}, {green}, {blue});"
                " background: transparent; }"
            )
        else:
            self._notes.setStyleSheet("QTextEdit { background: transparent; }")

    def _show_breadcrumb(self, levels: tuple[Level, ...]) -> None:
        self._breadcrumb.set_levels(
            [level.label for level in levels],
            [level.description for level in levels],
        )
        self._back.setEnabled(len(levels) > 1)
        self._forward.setEnabled(bool(self._forward_levels))
        self._show_total_by(levels)

    def _show_sort_indicator(self) -> None:
        header = self._table.horizontalHeader()
        if header is None:
            return
        order = sort_order(self._shown.levels[-1] if self._shown else None)
        self._model.set_sort_order(order)
        key, most_first = order[0]
        column = self._model.column_of_sort_key(key)
        header.setSortIndicator(
            -1 if column is None else column,
            Qt.SortOrder.DescendingOrder if most_first else Qt.SortOrder.AscendingOrder,
        )
