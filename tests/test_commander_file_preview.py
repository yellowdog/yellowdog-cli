"""
Tests for the preview column in Commander's directory-browsing dialog, and for
what the dialog does with the file the user picks.

The preview stands in for what the platform's own file viewer provides (on
macOS, Finder and Quick Look), so the cases that matter are the ones a viewer
handles without being asked: an image, a log file, a binary, a directory, and a
file that has gone away. Each has its own branch here, because each of them
reaching the wrong branch shows the user either nothing or gibberish.

The dialog cases run the real exec() with the real Qt file dialog, and drive it
by highlighting a row in its actual listing rather than by emitting its
currentChanged signal — the signal connection is the thing most likely to be
wrong, so a test that emits it by hand proves nothing.
"""

import pytest
import qt_guard

qt_guard.require_qt()

# Every test here shows a Qt file dialog, which reads and writes the width
# Qt remembers for its sidebar in the user's own settings (a plist on macOS),
# which no test can redirect: on several pytest-xdist workers at once, one
# test's dialog would change the width another has just cleared to measure a
# stock dialog against. One worker for the whole file ('--dist loadgroup',
# set in pyproject.toml's addopts) keeps them from overlapping.
pytestmark = pytest.mark.xdist_group("qt_file_dialog_settings")

from os.path import normpath, realpath
from pathlib import Path
from time import monotonic

import gui_harness
from PyQt6.QtCore import QEventLoop, QLocale, QPoint, QRect, QSortFilterProxyModel
from PyQt6.QtGui import QColor, QFont, QImage
from PyQt6.QtWidgets import (
    QAbstractButton,
    QAbstractItemView,
    QApplication,
    QDialogButtonBox,
    QFileDialog,
    QLineEdit,
    QListView,
    QProxyStyle,
    QPushButton,
    QSplitter,
    QStyle,
    QTreeView,
    QWidget,
)

from yellowdog_cli.commander.commander import YellowDogApp
from yellowdog_cli.commander.file_dialogs import (
    NATIVE_VIEWER_BUTTON_TEXT,
    PREVIEW_ELIDED_BYTES,
    PREVIEW_ELIDED_LINES,
    PREVIEW_MAX_LINE_CHARS,
    PREVIEW_MAX_LINES,
    PREVIEW_MIN_WIDTH,
    PREVIEW_NO_SELECTION,
    PREVIEW_PANE_WIDTH,
    PREVIEW_READ_BYTES,
    SETTING_DIALOG_SIDEBAR_WIDTH,
    SETTING_DIALOG_VIEW_MODE,
    SIDEBAR_PANE_WIDTH,
    FilePreview,
    format_file_size,
    natural_sort_key,
)

# QFileSystemModel populates on its own thread, so a freshly opened dialog does
# not have the directory's rows yet. Generous for a slow CI node; a real failure
# to list the file still fails the test rather than hanging the suite.
LISTING_TIMEOUT_S = 5.0

# A pane taller than its own content, so that the layout has spare height to put
# somewhere: the point of the heading cases below is where that spare height goes.
TALL_PANE_HEIGHT = 400


@pytest.fixture
def window(qapp):
    return YellowDogApp()


@pytest.fixture
def preview(qapp):
    # Shown offscreen, so that isVisible() reports what the pane is actually
    # displaying: on a widget whose parent was never shown it is always False,
    # which would make every 'this body is hidden' assertion pass for free.
    pane = FilePreview(QFont())
    gui_harness.shown(pane)
    return pane


def write_image(path, width: int, height: int) -> str:
    """
    Write a real PNG of the given size and return its path as a string.
    """
    image = QImage(width, height, QImage.Format.Format_RGB32)
    image.fill(QColor("yellow"))
    assert image.save(str(path), "PNG"), f"could not write {path}"
    return str(path)


def listing_view(dialog) -> QAbstractItemView:
    """
    Whichever of the file dialog's two views is on show. It opens in Detail
    mode, so the list view is the hidden page — driving that one would not be
    the path a user takes, however well it happens to work.
    """
    for name in ("treeView", "listView"):
        view = dialog.findChild(QAbstractItemView, name)
        if view is not None and view.isVisible():
            return view
    raise AssertionError("neither of the file dialog's views is visible")


def _row_index(view: QAbstractItemView, name: str):
    """
    The model index of the named row in a file dialog's listing, or None.
    """
    model = view.model()
    assert model is not None, "the file dialog's listing has no model"
    root = view.rootIndex()
    for row in range(model.rowCount(root)):
        index = model.index(row, 0, root)
        if model.data(index) == name:
            return index
    return None


def highlight(dialog, name: str) -> None:
    """
    Highlight a row in the dialog's own listing, the way an arrow key does,
    waiting for the asynchronous listing to include it first.
    """
    view = listing_view(dialog)
    deadline = monotonic() + LISTING_TIMEOUT_S
    index = _row_index(view, name)
    while index is None and monotonic() < deadline:
        QApplication.processEvents(QEventLoop.ProcessEventsFlag.AllEvents, 50)
        index = _row_index(view, name)
    assert index is not None, f"{name!r} never appeared in the listing"
    view.setCurrentIndex(index)
    QApplication.processEvents()


def downloaded_results(root: Path) -> Path:
    """
    A results directory shaped the way yd data download leaves one — work requirement,
    task group, task, output file — and the path of the file at the bottom of it.
    """
    task = root / "pyex-bash-alice_260820-083723781" / "task_group_1" / "task_1"
    task.mkdir(parents=True)
    output = task / "taskoutput.txt"
    output.write_text("task output\n")
    (root / "pyex-bash-alice_260820-083723781" / "sleep_script.sh").write_text(
        "sleep 1\n"
    )
    (root / "pyex-bash-alice_260820-083725128").mkdir()
    return output


def model_index(view: QAbstractItemView, path: Path):
    """
    The index for 'path' in the listing's model, waiting for it: QFileSystemModel
    populates each directory on its own thread, so a level just expanded does not
    have its children yet.

    Resolving a path is QFileSystemModel's own index(str) overload, so a listing
    sorted through a proxy has to be asked of the source model and the answer
    mapped back. Stating the mapping rather than assuming either shape, because
    both are real: the save dialog and the sorted ones do not agree on it.
    """
    model = view.model()
    assert model is not None, "the file dialog's listing has no model"

    def resolve():
        if isinstance(model, QSortFilterProxyModel):
            source = model.sourceModel()
            return model.mapFromSource(source.index(str(path)))
        return model.index(str(path))

    deadline = monotonic() + LISTING_TIMEOUT_S
    index = resolve()
    while not index.isValid() and monotonic() < deadline:
        QApplication.processEvents(QEventLoop.ProcessEventsFlag.AllEvents, 50)
        index = resolve()
    assert index.isValid(), f"{path} never appeared in the listing's model"
    return index


def listed_names(view: QAbstractItemView, directory: Path, expected: int) -> list[str]:
    """
    The names in one level of the listing, in the order the view shows them,
    once the level holds 'expected' of them: QFileSystemModel delivers a
    directory's contents in batches on its own thread, so a level read too early
    is in order simply for being short.

    The parent index is resolved afresh on every pass rather than held, because
    sorting a level as its rows arrive moves them, and a QModelIndex is a
    position rather than a handle.

    Read once the order has stopped changing, not merely once the rows are all
    there. QFileSystemModel delivers a level unsorted and sorts it from a queued
    call afterwards, so the level the dialog opens at is briefly in filesystem
    order — read at that moment, every one of these cases passes or fails on
    timing rather than on ordering. Waiting for two identical reads costs one
    extra pass where the order is settled, and is what makes the level that is
    never sorted at all fail rather than flake.
    """
    model = view.model()
    assert model is not None, "the file dialog's listing has no model"

    def names() -> list[str]:
        parent = model_index(view, directory)
        return [
            model.index(row, 0, parent).data() for row in range(model.rowCount(parent))
        ]

    deadline = monotonic() + LISTING_TIMEOUT_S
    settled: list[str] | None = None
    while monotonic() < deadline:
        current = names()
        if len(current) == expected and current == settled:
            return current
        settled = current
        QApplication.processEvents(QEventLoop.ProcessEventsFlag.AllEvents, 50)
    raise AssertionError(
        f"{directory} never settled at {expected} rows; last saw {settled}"
    )


def expand_to(dialog, path: Path):
    """
    Expand every directory between the dialog's own directory and 'path', the way
    clicking each disclosure triangle does, and return the index of 'path' itself.
    """
    view = listing_view(dialog)
    root = Path(dialog.directory().absolutePath())
    branch = []
    current = path.parent
    while current != root:
        branch.append(current)
        current = current.parent
    for directory in reversed(branch):
        view.expand(model_index(view, directory))
        QApplication.processEvents(QEventLoop.ProcessEventsFlag.AllEvents, 50)
    return model_index(view, path)


def rect_in(widget: QWidget, ancestor: QWidget) -> QRect:
    """
    A widget's rectangle in an ancestor's coordinates. geometry() is relative to
    the immediate parent, and the file dialog's listing is nested inside a frame
    of its own, so two raw geometries cannot be compared with each other.
    """
    return QRect(widget.mapTo(ancestor, QPoint(0, 0)), widget.size())


def dialog_preview(dialog) -> FilePreview:
    """
    The dialog's preview pane; fails loudly when there is none.
    """
    found = dialog.findChild(FilePreview, "file_preview")
    assert found is not None, "the browse dialog has no preview pane"
    return found


class MacButtonLayout(QProxyStyle):
    """
    A style that lays a dialog's button box out the way macOS does: the accept and
    reject buttons in a vertical column, with an ActionRole button appended after
    them.

    Needed because the offscreen platform's own style puts an ActionRole button
    first whatever the code does, so without this the placement is untestable
    here — the assertion would pass whether or not Commander places the button
    itself, and 'on the Mac it sits below Open' would get past a green suite.
    """

    def styleHint(self, hint, option=None, widget=None, returnData=None):
        if hint == QStyle.StyleHint.SH_DialogButtonLayout:
            return QDialogButtonBox.ButtonLayout.MacLayout.value
        return super().styleHint(hint, option, widget, returnData)


@pytest.fixture
def mac_button_layout(qapp):
    """
    Lay dialog button boxes out as macOS does, for one test.

    Restored by name rather than by holding the old style object: setStyle takes
    ownership of what it is given and deletes the style it replaces, so keeping a
    reference to put back would leave a dangling one.
    """
    previous = qapp.style().objectName()
    qapp.setStyle(MacButtonLayout())
    yield
    qapp.setStyle(previous)


def press(dialog, label: str) -> None:
    """
    Click a file dialog's button by its label, ignoring the mnemonic Qt puts
    there — its accept button reads '&Open' or '&Save', which gui_harness's
    exact-label lookup would not match.
    """
    for button in dialog.findChildren(QPushButton):
        if button.text().replace("&", "") == label:
            button.click()
            return
    labels = sorted(b.text() for b in dialog.findChildren(QPushButton))
    raise AssertionError(f"no button labelled {label!r}; found {labels}")


def pane_splitter(dialog) -> tuple[QSplitter, int]:
    """
    The splitter holding the preview pane, and the pane's index in it.
    """
    splitter = dialog.findChild(QSplitter, "splitter")
    assert splitter is not None, "the file dialog has no splitter"
    index = splitter.indexOf(dialog_preview(dialog))
    assert index >= 0, "the preview pane is not in the splitter"
    return splitter, index


def drive_file_dialog(window, monkeypatch, interact) -> dict:
    """
    Arm whichever file dialog the next select_file / save_file call or browse
    (_open_file_viewer) builds, so 'interact' runs inside that dialog's real
    exec(), or, for the modeless browse dialog, once it is really shown, the
    call returning when it has closed. Returns a dict that the dialog is
    recorded in, for assertions after it has closed.
    """
    captured: dict = {}
    real_run = window._file_dialogs._run_file_dialog
    # The class's, not the instance's: a second call in one test would
    # otherwise take the first call's patch for the real thing, and run the
    # first interaction on the second dialog
    real_show = type(window._file_dialogs).show_browser

    def run(dialog):
        captured["dialog"] = dialog
        gui_harness.arm_modal(dialog, interact)
        return real_run(dialog)

    def show(dialog):
        captured["dialog"] = dialog
        real_show(dialog)
        gui_harness.run_modeless(dialog, interact)

    monkeypatch.setattr(window._file_dialogs, "_run_file_dialog", run)
    monkeypatch.setattr(window._file_dialogs, "show_browser", show)
    return captured


@pytest.mark.parametrize(
    "size, expected",
    [
        (0, "0 bytes"),
        (1, "1 byte"),
        (999, "999 bytes"),
        (1000, "1.0 kB"),
        (4200, "4.2 kB"),
        (999_949, "999.9 kB"),
        (1_500_000, "1.5 MB"),
        (2_500_000_000, "2.5 GB"),
        (3_500_000_000_000, "3.5 TB"),
        (9_000_000_000_000_000, "9,000.0 TB"),
    ],
)
def test_file_sizes_are_reported_in_the_units_a_file_viewer_uses(size, expected):
    assert format_file_size(size) == expected


def test_nothing_highlighted_shows_the_placeholder_and_no_body(preview):
    assert preview.name_label.text() == PREVIEW_NO_SELECTION
    assert not preview.text_view.isVisible()
    assert not preview.image_view.isVisible()


def test_a_text_file_is_previewed_as_its_first_lines(preview, tmp_path):
    target = tmp_path / "task_1.log"
    target.write_text("Task started\nFetching input\nDone in 4.1s\n")

    preview.show_path(str(target))

    assert preview.name_label.text() == "task_1.log"
    assert "text" in preview.meta_label.text()
    assert format_file_size(target.stat().st_size) in preview.meta_label.text()
    assert preview.text_view.toPlainText() == (
        "Task started\nFetching input\nDone in 4.1s"
    )
    assert preview.image_view.pixmap().isNull()


def test_a_file_with_no_extension_is_still_previewed_as_text(preview, tmp_path):
    # Task output arrives named whatever the task named it, so the decision
    # cannot be taken from the extension.
    target = tmp_path / "stdout"
    target.write_text("worker: done\n")

    preview.show_path(str(target))

    assert preview.text_view.toPlainText() == "worker: done"


def test_a_long_text_file_is_elided_rather_than_read_whole(preview, tmp_path):
    target = tmp_path / "big.log"
    target.write_text("".join(f"line {n}\n" for n in range(PREVIEW_MAX_LINES + 20)))

    preview.show_path(str(target))

    body = preview.text_view.toPlainText().splitlines()
    assert body[0] == "line 0"
    assert body[PREVIEW_MAX_LINES - 1] == f"line {PREVIEW_MAX_LINES - 1}"
    assert len(body) == PREVIEW_MAX_LINES + 1


def test_a_line_capped_preview_says_how_many_lines_it_is_showing(preview, tmp_path):
    # A bare ellipsis says only 'there is more', which for task output could mean
    # twenty more lines or twenty thousand. What is knowable without reading the
    # whole file is how much was shown, so that is what it says.
    target = tmp_path / "big.log"
    target.write_text("".join(f"line {n}\n" for n in range(PREVIEW_MAX_LINES + 20)))

    preview.show_path(str(target))

    body = preview.text_view.toPlainText().splitlines()
    assert body[-1] == PREVIEW_ELIDED_LINES.format(lines=f"{PREVIEW_MAX_LINES:,}")


def test_a_byte_capped_preview_says_how_much_of_the_file_it_read(preview, tmp_path):
    # Few lines, but long ones: the byte cap bites where the line cap does not, and
    # 'first 500 lines' would be a lie about a file with three of them.
    target = tmp_path / "one-long-record.json"
    target.write_text("".join("x" * 100_000 + "\n" for _ in range(3)))
    assert target.stat().st_size > PREVIEW_READ_BYTES

    preview.show_path(str(target))

    body = preview.text_view.toPlainText().splitlines()
    assert len(body) - 1 <= PREVIEW_MAX_LINES, "the line cap should not have bitten"
    assert body[-1] == PREVIEW_ELIDED_BYTES.format(
        size=format_file_size(PREVIEW_READ_BYTES)
    )


def test_a_very_long_line_is_cut_rather_than_laid_out_whole(preview, tmp_path):
    # Not cosmetic: QPlainTextEdit lays a single line out at superlinear cost, so
    # the head of a minified JSON file — one line, no newlines — takes 110ms to
    # show, and show_path runs on every arrow-key move through the listing. Cut to
    # PREVIEW_MAX_LINE_CHARS it is 1.4ms even when every line is at the cap.
    target = tmp_path / "minified.json"
    target.write_text("x" * (PREVIEW_MAX_LINE_CHARS * 4) + "\n")

    preview.show_path(str(target))

    body = preview.text_view.toPlainText().splitlines()
    assert body[0].startswith("xxx")
    assert body[0].endswith("…"), "a line that was cut must say so"
    assert all(len(line) <= PREVIEW_MAX_LINE_CHARS + 1 for line in body)


def test_a_whole_short_file_is_shown_without_an_elision_note(preview, tmp_path):
    target = tmp_path / "task_1.log"
    target.write_text("Task started\nDone in 4.1s\n")

    preview.show_path(str(target))

    assert preview.text_view.toPlainText() == "Task started\nDone in 4.1s"


def test_a_multibyte_character_across_the_read_cap_is_not_taken_for_binary(
    preview, tmp_path
):
    # The cap is a byte count, so it can fall inside a UTF-8 sequence. Decoding
    # that strictly in one go raises, which would report a text file as binary.
    target = tmp_path / "unicode.log"
    filler = "a" * (PREVIEW_READ_BYTES - 1)
    target.write_text(f"{filler}—more text", encoding="utf-8")

    preview.show_path(str(target))

    assert "text" in preview.meta_label.text()
    assert preview.text_view.toPlainText().startswith("aaa")
    assert preview.text_view.toPlainText().endswith(
        PREVIEW_ELIDED_BYTES.format(size=format_file_size(PREVIEW_READ_BYTES))
    )


def test_a_binary_file_is_not_previewed_as_text(preview, tmp_path):
    target = tmp_path / "core.bin"
    target.write_bytes(bytes(range(256)) * 8)

    preview.show_path(str(target))

    assert preview.name_label.text() == "core.bin"
    assert "no preview available" in preview.meta_label.text()
    assert format_file_size(target.stat().st_size) in preview.meta_label.text()
    assert not preview.text_view.isVisible()
    assert not preview.image_view.isVisible()


def test_a_utf16_file_is_not_previewed_as_text(preview, tmp_path):
    # UTF-16 ASCII decodes as UTF-8 without raising, so only the NUL check keeps
    # it out of the text branch — where it would show as interleaved NULs.
    target = tmp_path / "utf16.txt"
    target.write_text("Task started\nDone\n", encoding="utf-16")

    preview.show_path(str(target))

    assert "no preview available" in preview.meta_label.text()


def test_an_image_is_previewed_as_a_thumbnail_with_its_dimensions(preview, tmp_path):
    path = write_image(tmp_path / "plot.png", 40, 30)

    preview.show_path(path)

    assert preview.name_label.text() == "plot.png"
    assert "PNG image" in preview.meta_label.text()
    assert "40 x 30" in preview.meta_label.text()
    assert preview.image_view.isVisible()
    assert not preview.image_view.pixmap().isNull()
    assert not preview.text_view.isVisible()


def test_a_large_image_is_scaled_down_to_fit_the_pane(preview, tmp_path):
    path = write_image(tmp_path / "wide.png", 4000, 1000)

    preview.show_path(path)

    pixmap = preview.image_view.pixmap()
    # Bounded by the space the pane actually gives it, not by a pixel count:
    # the pane's width is the user's to set, so there is no fixed answer.
    assert pixmap.width() <= preview.image_view.width()
    assert pixmap.height() <= preview.image_view.height()
    # Scaled, not squashed: 4:1 in, 4:1 out, to within rounding.
    assert abs(pixmap.width() / pixmap.height() - 4.0) < 0.1


def test_widening_the_pane_rescales_the_thumbnail_from_the_original(preview, tmp_path):
    # Rescaling the thumbnail instead would magnify an already-shrunken image,
    # so a pane dragged wider would show a blurrier picture, not a bigger one.
    path = write_image(tmp_path / "wide.png", 4000, 1000)
    preview.resize(PREVIEW_MIN_WIDTH, preview.height())
    preview.show_path(path)
    narrow = preview.image_view.pixmap().width()

    preview.resize(PREVIEW_MIN_WIDTH * 3, preview.height())

    widened = preview.image_view.pixmap()
    assert widened.width() > narrow
    assert widened.width() <= preview.image_view.width()
    assert abs(widened.width() / widened.height() - 4.0) < 0.1


def test_narrowing_the_pane_rescales_the_thumbnail_back_down(preview, tmp_path):
    path = write_image(tmp_path / "wide.png", 4000, 1000)
    preview.resize(PREVIEW_MIN_WIDTH * 3, preview.height())
    preview.show_path(path)
    wide = preview.image_view.pixmap().width()

    preview.resize(PREVIEW_MIN_WIDTH, preview.height())

    assert preview.image_view.pixmap().width() < wide


def test_a_small_image_is_shown_at_its_own_size(preview, tmp_path):
    # Blowing a 16x16 icon up to the width of the pane makes it less
    # recognisable, not more.
    path = write_image(tmp_path / "icon.png", 16, 16)

    preview.show_path(path)

    pixmap = preview.image_view.pixmap()
    assert (pixmap.width(), pixmap.height()) == (16, 16)


def test_a_directory_is_named_as_one_with_no_body(preview, tmp_path):
    (tmp_path / "results").mkdir()

    preview.show_path(str(tmp_path / "results"))

    assert preview.name_label.text() == "results"
    assert preview.meta_label.text() == "Directory"
    assert not preview.text_view.isVisible()
    assert not preview.image_view.isVisible()


def test_the_headings_stay_at_the_top_when_there_is_no_body_to_show(preview, tmp_path):
    # A directory has no body, which leaves the two headings as the only things in
    # the layout — and Qt, with nothing able to grow, spreads the pane's spare
    # height evenly around them: the name a third of the way down, the kind
    # another third below it, and a hand's width of nothing in between.
    (tmp_path / "results").mkdir()
    preview.resize(PREVIEW_PANE_WIDTH, TALL_PANE_HEIGHT)

    preview.show_path(str(tmp_path / "results"))
    preview.layout().activate()

    name = preview.name_label.geometry()
    meta = preview.meta_label.geometry()
    assert name.top() < name.height(), "the headings do not start at the top"
    assert name.height() < preview.height() // 4, (
        "a heading holds more height than its text needs"
    )
    assert 0 <= meta.top() - name.bottom() <= name.height(), (
        "the two heading lines have drifted apart"
    )
    assert preview.height() - meta.bottom() > preview.height() // 2, (
        "the spare height is not below the headings"
    )


def test_the_body_still_runs_to_the_bottom_of_the_pane(preview, tmp_path):
    # The other half of grouping the headings at the top: whatever holds the spare
    # height down there must give all of it back once there is a body to show.
    log = tmp_path / "task_1.log"
    log.write_text("Task started\n")
    preview.resize(PREVIEW_PANE_WIDTH, TALL_PANE_HEIGHT)

    preview.show_path(str(log))
    preview.layout().activate()

    body = preview.text_view.geometry()
    meta = preview.meta_label.geometry()
    assert 0 <= body.top() - meta.bottom() <= meta.height(), (
        "the body does not follow the headings"
    )
    assert preview.height() - body.bottom() <= preview.layout().spacing(), (
        "the body has been robbed of the pane's spare height"
    )


def test_a_path_that_has_gone_away_falls_back_to_the_placeholder(preview, tmp_path):
    preview.show_path(str(tmp_path / "deleted.log"))

    assert preview.name_label.text() == PREVIEW_NO_SELECTION
    assert not preview.text_view.isVisible()


def test_moving_between_kinds_leaves_no_trace_of_the_previous_one(preview, tmp_path):
    # Both bodies live in the pane at once, so a branch that reveals one without
    # hiding the other shows the last file's contents beside this file's name.
    image = write_image(tmp_path / "plot.png", 40, 30)
    text = tmp_path / "task_1.log"
    text.write_text("Task started\n")

    preview.show_path(image)
    preview.show_path(str(text))
    assert preview.text_view.isVisible()
    assert not preview.image_view.isVisible()
    assert preview.image_view.pixmap().isNull()

    preview.show_path(image)
    assert preview.image_view.isVisible()
    assert not preview.text_view.isVisible()
    assert preview.text_view.toPlainText() == ""


def test_highlighting_a_file_in_the_real_dialog_fills_the_preview(window, tmp_path):
    (tmp_path / "task_1.log").write_text("Task started\nDone in 4.1s\n")
    dialog = window._file_dialogs.build_browse_dialog("Browse", str(tmp_path))
    seen = {}

    def interact(open_dialog):
        highlight(open_dialog, "task_1.log")
        pane = dialog_preview(open_dialog)
        seen["name"] = pane.name_label.text()
        seen["body"] = pane.text_view.toPlainText()
        seen["visible"] = pane.text_view.isVisible()
        gui_harness.button_labelled(open_dialog, "Close").click()

    gui_harness.run_modal(dialog, interact)

    assert seen["name"] == "task_1.log"
    assert seen["body"] == "Task started\nDone in 4.1s"
    assert seen["visible"], "the preview body was filled but never shown"


def test_the_preview_sits_beside_the_listing_rather_than_over_it(window, tmp_path):
    (tmp_path / "task_1.log").write_text("Task started\n")
    dialog = window._file_dialogs.build_browse_dialog("Browse", str(tmp_path))
    geometry = {}

    def interact(open_dialog):
        view = listing_view(open_dialog)
        pane = dialog_preview(open_dialog)
        geometry["view"] = rect_in(view, open_dialog)
        geometry["pane"] = rect_in(pane, open_dialog)
        geometry["pane_visible"] = pane.isVisible()
        gui_harness.button_labelled(open_dialog, "Close").click()

    gui_harness.run_modal(dialog, interact)

    view, pane = geometry["view"], geometry["pane"]
    assert geometry["pane_visible"]
    assert pane.left() >= view.right(), "the preview overlaps the file listing"
    assert pane.width() >= PREVIEW_MIN_WIDTH
    # It shares the splitter with the listing, so the two are the same height —
    # a relationship rather than a pixel count, which travels across fonts.
    assert pane.height() >= view.height()


def test_the_file_the_user_opens_is_handed_to_the_default_application(
    window, tmp_path, monkeypatch
):
    (tmp_path / "task_1.log").write_text("Task started\n")
    (tmp_path / "task_2.log").write_text("Task started\n")
    opened: list[str] = []
    monkeypatch.setattr(
        window._file_dialogs, "open_with_default_application", opened.append
    )

    seen = {}

    def interact(dialog):
        highlight(dialog, "task_2.log")
        press(dialog, "Open")
        QApplication.processEvents()
        seen["still_open"] = dialog.isVisible()
        press(dialog, "Close")

    drive_file_dialog(window, monkeypatch, interact)
    window._open_file_viewer(str(tmp_path))

    # Qt gives '/' separators, which Windows takes as well as its own
    assert [normpath(path) for path in opened] == [normpath(tmp_path / "task_2.log")]
    # Kept open, so the next result can be opened from it
    assert seen["still_open"]


def test_dismissing_the_dialog_opens_nothing(window, tmp_path, monkeypatch):
    (tmp_path / "task_1.log").write_text("Task started\n")
    opened: list[str] = []
    monkeypatch.setattr(
        window._file_dialogs, "open_with_default_application", opened.append
    )

    def interact(dialog):
        highlight(dialog, "task_1.log")
        press(dialog, "Close")

    drive_file_dialog(window, monkeypatch, interact)
    window._open_file_viewer(str(tmp_path))

    assert opened == []


# --- The browse dialog is modeless --------------------------------------------
# Shown, not exec'd: the main window stays usable while results are browsed, and
# the dialog stays open as each file is opened from it.


def test_browsing_leaves_the_main_window_usable(window, tmp_path):
    window._open_file_viewer(str(tmp_path))
    browser = window._browse_dialogs[str(tmp_path)]
    try:
        # _open_file_viewer has returned with the dialog still up: no nested
        # loop is holding the window, and the dialog blocks no other window
        assert browser.isVisible()
        assert not browser.isModal()
        assert browser.parent() is None
    finally:
        browser.close()


def test_browsing_a_directory_again_raises_the_dialog_open_on_it(
    window, tmp_path, monkeypatch
):
    window._open_file_viewer(str(tmp_path))
    browser = window._browse_dialogs[str(tmp_path)]

    def refuse(*_args, **_kwargs):
        raise AssertionError("a second browse dialog was built for one directory")

    monkeypatch.setattr(window._file_dialogs, "build_browse_dialog", refuse)
    try:
        window._open_file_viewer(str(tmp_path))
        assert window._browse_dialogs == {str(tmp_path): browser}
    finally:
        browser.close()


def test_a_closed_browse_dialog_is_forgotten(window, tmp_path):
    window._open_file_viewer(str(tmp_path))
    window._browse_dialogs[str(tmp_path)].close()

    assert window._browse_dialogs == {}


def test_quitting_closes_an_open_browse_dialog(window, tmp_path):
    window._open_file_viewer(str(tmp_path))
    browser = window._browse_dialogs[str(tmp_path)]
    closed: list[int] = []
    browser.finished.connect(closed.append)

    window.shutdown()

    # Parentless, so nothing else would close it, and it would keep the
    # application running after the main window had gone
    assert closed, "the browse dialog was left open at shutdown"


def test_open_on_a_directory_goes_into_it_and_opens_nothing(
    window, tmp_path, monkeypatch
):
    (tmp_path / "task_1").mkdir()
    opened: list[str] = []
    monkeypatch.setattr(
        window._file_dialogs, "open_with_default_application", opened.append
    )
    seen = {}

    def interact(dialog):
        highlight(dialog, "task_1")
        press(dialog, "Open")
        QApplication.processEvents()
        seen["directory"] = realpath(dialog.directory().absolutePath())
        seen["still_open"] = dialog.isVisible()
        press(dialog, "Close")

    drive_file_dialog(window, monkeypatch, interact)
    window._open_file_viewer(str(tmp_path))

    assert opened == []
    assert seen["directory"] == realpath(str(tmp_path / "task_1"))
    assert seen["still_open"]


def test_a_file_that_cannot_be_opened_is_logged_and_the_dialog_stays_open(
    window, tmp_path, monkeypatch
):
    # On Windows, a file with no application for its type raises OSError, which
    # escaping the slot would abort the application
    (tmp_path / "task_1.log").write_text("Task started\n")

    def no_application(path):
        raise OSError("No application is associated with the specified file")

    monkeypatch.setattr(
        window._file_dialogs, "open_with_default_application", no_application
    )
    seen = {}

    def interact(dialog):
        highlight(dialog, "task_1.log")
        press(dialog, "Open")
        QApplication.processEvents()
        seen["still_open"] = dialog.isVisible()
        press(dialog, "Close")

    drive_file_dialog(window, monkeypatch, interact)
    window._open_file_viewer(str(tmp_path))

    assert seen["still_open"]
    assert "Cannot open '" in window.log_output.toPlainText()
    assert "No application is associated" in window.log_output.toPlainText()


def test_a_directory_that_does_not_exist_is_reported_and_no_dialog_opens(
    window, tmp_path, monkeypatch
):
    def refuse(*_args, **_kwargs):
        raise AssertionError("a dialog was opened for a non-existent directory")

    monkeypatch.setattr(window._file_dialogs, "build_browse_dialog", refuse)
    missing = tmp_path / "results"

    window._open_file_viewer(str(missing))

    assert (
        f"Directory '{missing}' does not (yet) exist" in window.log_output.toPlainText()
    )


def test_the_browse_dialog_is_read_only_and_opens_only_existing_files(window, tmp_path):
    dialog = window._file_dialogs.build_browse_dialog("Browse", str(tmp_path))

    # Read-only because this is a viewer: Qt's dialog otherwise offers renaming,
    # deleting and creating folders inside the results directory.
    assert dialog.testOption(QFileDialog.Option.ReadOnly)
    assert dialog.testOption(QFileDialog.Option.DontUseNativeDialog)
    assert dialog.fileMode() == QFileDialog.FileMode.ExistingFile


def test_the_file_selector_previews_the_highlighted_file(window, tmp_path, monkeypatch):
    # The selector picks configuration and definition files, which is where a
    # preview does most work: several similarly named TOML files in one directory.
    (tmp_path / "config.toml").write_text('[common]\nnamespace = "pyex"\n')
    seen = {}

    def interact(dialog):
        highlight(dialog, "config.toml")
        pane = dialog_preview(dialog)
        seen["name"] = pane.name_label.text()
        seen["body"] = pane.text_view.toPlainText()
        press(dialog, "Cancel")

    drive_file_dialog(window, monkeypatch, interact)

    assert (
        window._file_dialogs.select_file(
            caption="Pick", directory=str(tmp_path), file_pattern="*.toml"
        )
        is None
    )
    assert seen["name"] == "config.toml"
    assert seen["body"] == '[common]\nnamespace = "pyex"'


def test_the_file_selector_returns_the_file_the_user_selected(
    window, tmp_path, monkeypatch
):
    (tmp_path / "wr.jsonnet").write_text("{ }\n")

    def interact(dialog):
        highlight(dialog, "wr.jsonnet")
        press(dialog, "Select")

    drive_file_dialog(window, monkeypatch, interact)

    chosen = window._file_dialogs.select_file(caption="Pick", directory=str(tmp_path))

    assert normpath(chosen) == normpath(tmp_path / "wr.jsonnet")


def test_the_file_selector_accepts_with_select_not_open(window, tmp_path, monkeypatch):
    # These dialogs nominate a file for a later command to read; nothing is opened
    # by pressing the button, unlike the browse dialog's 'Open'.
    labels: dict = {}

    def interact(dialog):
        labels["buttons"] = [
            button.text().replace("&", "")
            for button in dialog.findChildren(QPushButton)
        ]
        press(dialog, "Cancel")

    drive_file_dialog(window, monkeypatch, interact)
    window._file_dialogs.select_file(caption="Pick", directory=str(tmp_path))

    assert "Select" in labels["buttons"]
    assert "Open" not in labels["buttons"]


def test_the_browse_dialog_still_says_open(window, tmp_path, monkeypatch):
    # It really does open the file it is given, in the platform's default
    # application, so 'Open' is the honest label there.
    labels: dict = {}

    def interact(dialog):
        labels["buttons"] = [
            button.text().replace("&", "")
            for button in dialog.findChildren(QPushButton)
        ]
        press(dialog, "Close")

    drive_file_dialog(window, monkeypatch, interact)
    window._open_file_viewer(str(tmp_path))

    assert "Open" in labels["buttons"]


def test_the_save_dialog_has_no_preview_and_still_suggests_its_name(
    window, tmp_path, monkeypatch
):
    # The one dialog deliberately without a pane: it names a file that does not
    # exist yet, so a preview could only show one the user is not saving to. It
    # is built directly rather than through getSaveFileName, though, and must
    # still pre-fill the suggested timestamped filename as that helper would.
    suggested = tmp_path / "commander-output-20260818-120000.txt"
    seen = {}

    def interact(dialog):
        edit = dialog.findChild(QLineEdit, "fileNameEdit")
        assert edit is not None, "the save dialog has no filename field"
        seen["prefilled"] = edit.text()
        seen["pane"] = dialog.findChild(FilePreview, "file_preview")
        press(dialog, "Save")

    drive_file_dialog(window, monkeypatch, interact)

    chosen = window._file_dialogs.save_file(
        caption="Save Command Output",
        directory=str(suggested),
        file_pattern="Text files (*.txt);;All files (*)",
    )

    assert seen["pane"] is None, "the save dialog should carry no preview pane"
    assert seen["prefilled"] == suggested.name
    assert normpath(chosen) == normpath(suggested)


def _save(window, monkeypatch, suggested: Path, chosen: Path | None) -> dict:
    """
    Run the save dialog suggesting 'suggested', recording the directory and
    file name it opened with, and save as 'chosen' (None: cancel).
    """
    seen: dict = {}

    def interact(dialog):
        edit = dialog.findChild(QLineEdit, "fileNameEdit")
        seen["directory"] = dialog.directory().absolutePath()
        seen["name"] = edit.text()
        if chosen is None:
            press(dialog, "Cancel")
            return
        dialog.selectFile(str(chosen))
        press(dialog, "Save")

    drive_file_dialog(window, monkeypatch, interact)
    seen["path"] = window._file_dialogs.save_file(
        caption="Save", directory=str(suggested), file_pattern="All files (*)"
    )
    return seen


def test_a_save_offers_the_directory_last_saved_to(window, tmp_path, monkeypatch):
    elsewhere = tmp_path / "exports"
    elsewhere.mkdir()
    first = _save(window, monkeypatch, tmp_path / "a.csv", elsewhere / "kept.csv")
    assert realpath(first["directory"]) == realpath(tmp_path)
    second = _save(window, monkeypatch, tmp_path / "b.pdf", None)
    # Its own suggested name, in the directory the last save went to
    assert realpath(second["directory"]) == realpath(elsewhere)
    assert second["name"] == "b.pdf"


def test_a_cancelled_save_remembers_nothing(window, tmp_path, monkeypatch):
    elsewhere = tmp_path / "exports"
    elsewhere.mkdir()
    _save(window, monkeypatch, tmp_path / "a.csv", None)
    second = _save(window, monkeypatch, tmp_path / "b.csv", None)
    assert realpath(second["directory"]) == realpath(tmp_path)


def test_a_directory_saved_to_and_since_removed_is_not_offered(
    window, tmp_path, monkeypatch
):
    elsewhere = tmp_path / "exports"
    elsewhere.mkdir()
    _save(window, monkeypatch, tmp_path / "a.csv", elsewhere / "kept.csv")
    (elsewhere / "kept.csv").unlink(missing_ok=True)
    elsewhere.rmdir()
    second = _save(window, monkeypatch, tmp_path / "b.csv", None)
    assert realpath(second["directory"]) == realpath(tmp_path)


def test_the_pane_opens_at_its_default_width_and_cannot_be_dragged_shut(
    window, tmp_path, monkeypatch
):
    measured = {}

    def interact(dialog):
        splitter, index = pane_splitter(dialog)
        measured["width"] = splitter.sizes()[index]
        measured["collapsible"] = splitter.isCollapsible(index)
        press(dialog, "Cancel")

    drive_file_dialog(window, monkeypatch, interact)
    window._file_dialogs.select_file(caption="Pick", directory=str(tmp_path))

    assert measured["width"] == PREVIEW_PANE_WIDTH
    assert not measured["collapsible"], "a pane dragged shut cannot be found again"


def test_the_preview_is_added_beside_the_listing_not_out_of_it(
    window, tmp_path, monkeypatch
):
    # The dialog widens to make room for the pane. Taking the pane's width out of
    # the splitter instead would shrink the listing — the part the user came for.
    listing_widths = {}

    def measure(key):
        def interact(dialog):
            splitter = dialog.findChild(QSplitter, "splitter")
            assert splitter is not None, "the file dialog has no splitter"
            listing_widths[key] = splitter.sizes()[1]
            listing_widths["handle"] = splitter.handleWidth()
            press(dialog, "Cancel")

        return interact

    with monkeypatch.context() as no_preview:
        no_preview.setattr(
            window._file_dialogs, "_add_preview_pane", lambda dialog: None
        )
        drive_file_dialog(window, no_preview, measure("plain"))
        window._file_dialogs.select_file(caption="Pick", directory=str(tmp_path))

    drive_file_dialog(window, monkeypatch, measure("with_preview"))
    window._file_dialogs.select_file(caption="Pick", directory=str(tmp_path))

    # All the listing gives up is the new splitter handle itself, which has to
    # come from somewhere; the pane's own width comes from the wider dialog.
    lost = listing_widths["plain"] - listing_widths["with_preview"]
    assert 0 <= lost <= listing_widths["handle"]


def sidebar_width(dialog) -> int:
    """
    How wide the dialog's places sidebar — 'Computer', the home directory — has
    opened. It is the first pane of the same splitter the preview goes into.
    """
    splitter = dialog.findChild(QSplitter, "splitter")
    assert splitter is not None, "the file dialog has no splitter"
    return splitter.sizes()[0]


def plain_dialog_widths(directory) -> tuple[int, int]:
    """
    The sidebar and listing widths of a stock Qt file dialog over 'directory',
    built and shown the way Commander's are but with none of its additions.

    The baseline the sidebar cases measure against, rather than a Commander
    dialog with a method stubbed out: what matters is how this compares with
    the dialog Qt would have given the user unaided.
    """
    dialog = QFileDialog(None, "Plain", str(directory))
    dialog.setOption(QFileDialog.Option.DontUseNativeDialog, True)
    try:
        gui_harness.shown(dialog)
        return sidebar_width(dialog), dialog.findChild(QSplitter, "splitter").sizes()[1]
    finally:
        dialog.close()
        dialog.deleteLater()


def test_the_listing_shows_names_only_by_default(
    window, tmp_path, monkeypatch, commander_dialog_settings
):
    # Qt's Detail view spends most of the listing's width on size, kind and date,
    # and elides the one column that identifies the file. Same view, those columns
    # hidden and the name given the width instead.
    seen = {}

    def interact(dialog):
        view = listing_view(dialog)
        assert isinstance(view, QTreeView), "the hierarchy needs the tree view"
        header = view.header()
        seen["view"] = view.objectName()
        seen["header_hidden"] = header.isHidden()
        seen["visible_columns"] = [
            column
            for column in range(header.count())
            if not view.isColumnHidden(column)
        ]
        seen["name_width"] = header.sectionSize(0)
        seen["viewport"] = view.viewport().width()
        press(dialog, "Cancel")

    drive_file_dialog(window, monkeypatch, interact)
    window._file_dialogs.select_file(caption="Pick", directory=str(tmp_path))

    assert seen["view"] == "treeView"
    assert seen["visible_columns"] == [0], "only the name column should be shown"
    assert seen["header_hidden"], "a one-column listing needs no header"
    # The name takes the width the hidden columns leave; left at its
    # own width it elides with empty space beside it, which is the worst of both.
    assert seen["name_width"] == seen["viewport"]


def test_a_nested_file_is_reachable_without_leaving_the_directory(
    window, tmp_path, monkeypatch, commander_dialog_settings
):
    # The point of the hierarchy: task output sits three directories down, and
    # expanding to it beats navigating in and back out for every task.
    output = downloaded_results(tmp_path)
    seen = {}

    def interact(dialog):
        index = expand_to(dialog, output)
        view = listing_view(dialog)
        seen["row_height"] = view.visualRect(index).height()
        seen["directory"] = Path(dialog.directory().absolutePath())
        press(dialog, "Close")

    drive_file_dialog(window, monkeypatch, interact)
    window._open_file_viewer(str(tmp_path))

    assert seen["row_height"] > 0, "the nested file has no row on screen"
    assert seen["directory"] == tmp_path, "the dialog navigated instead of expanding"


# --- The order the listing puts a level in ------------------------------------
# With expansion on, levels below the dialog's own directory are visible, and
# QFileSystemModel sorts only the level it opens at: a directory expanded in
# place arrives in filesystem order, which on APFS and on ext4 is a hash order.
# So a task group would list its tasks as 005, 002, 003, 004, 010 — and no
# header click sorts it, the header being the one thing that could and this
# listing having none.

# Deliberately mixed padding, since it separates the two orderings a listing
# could plausibly be in: 'task_2' before 'task_10' is the natural order Qt's own
# file model and the platform's file viewer both use, and 'task_10' before
# 'task_2' is a plain string sort. A filesystem that happened to hand its entries
# over already sorted would therefore still fail this without the natural-order
# sort, rather than passing by luck.
NUMBERED_TASKS = ["task_1", "task_2", "task_3", "task_10", "task_20", "task_100"]
# Padded the way yd data download names them.
PADDED_TASKS = [f"task_{n:03d}" for n in range(1, 13)]


def task_group(root: Path, names: list[str]) -> Path:
    """
    A work requirement directory holding one task group of the named tasks.
    """
    group = root / "wr_260826-071540" / "task_group_1"
    group.mkdir(parents=True)
    for name in names:
        (group / name).mkdir()
    return group


def expanded_level(window, monkeypatch, root: Path, group: Path, names: list[str]):
    """
    Browse 'root', expand down to 'group', and report the names it lists.

    Expanded to by way of one of its children, since that is what expand_to
    takes; the child has to be one that exists, or the wait for it to appear is
    the only thing the test measures.
    """
    seen = {}

    def interact(dialog):
        view = listing_view(dialog)
        expand_to(dialog, group / names[0])
        seen["names"] = listed_names(view, group, len(names))
        press(dialog, "Close")

    drive_file_dialog(window, monkeypatch, interact)
    window._open_file_viewer(str(root))
    return seen["names"]


def test_an_expanded_directory_lists_its_contents_in_order(
    window, tmp_path, monkeypatch, commander_dialog_settings
):
    group = task_group(tmp_path, PADDED_TASKS)

    listed = expanded_level(window, monkeypatch, tmp_path, group, PADDED_TASKS)

    assert listed == PADDED_TASKS


@pytest.fixture(params=["default", "C"])
def collation_locale(request):
    """
    Run under the system's locale and under the C locale, which is what a Linux
    session with LANG unset gets and in which Qt's collator ignores numeric
    mode. Setting Qt's default locale reproduces that on any platform — macOS
    takes its locale from the system preferences rather than from LANG, so the
    environment alone would never show it here.
    """
    if request.param == "default":
        yield
        return
    previous = QLocale()
    QLocale.setDefault(QLocale.c())
    try:
        yield
    finally:
        QLocale.setDefault(previous)


def test_natural_sort_key_orders_numbers_by_value_and_ignores_case():
    names = ["Task_10", "task_2", "TASK_1", "task_1a", "task_", "task_100", "a"]

    assert sorted(names, key=natural_sort_key) == [
        "a",
        "task_",
        "TASK_1",
        "task_1a",
        "task_2",
        "Task_10",
        "task_100",
    ]


def test_an_expanded_directory_numbers_names_the_way_a_file_viewer_does(
    window, tmp_path, monkeypatch, commander_dialog_settings, collation_locale
):
    # Natural order, which is what Qt's own file model gives the level it opens
    # at, so the levels below it are not ordered differently from the one above.
    group = task_group(tmp_path, NUMBERED_TASKS)

    listed = expanded_level(window, monkeypatch, tmp_path, group, NUMBERED_TASKS)

    assert listed == NUMBERED_TASKS


def test_the_directory_the_dialog_opens_at_is_still_in_order(
    window, tmp_path, monkeypatch, commander_dialog_settings, collation_locale
):
    # The level Qt already ordered, and ordered naturally. Whatever orders the
    # expanded levels must not reorder this one — a plain string sort would list
    # 'task_10' before 'task_2' here, which would make it worse, not better.
    for name in NUMBERED_TASKS:
        (tmp_path / name).mkdir()
    seen = {}

    def interact(dialog):
        seen["names"] = listed_names(
            listing_view(dialog), tmp_path, len(NUMBERED_TASKS)
        )
        press(dialog, "Close")

    drive_file_dialog(window, monkeypatch, interact)
    window._open_file_viewer(str(tmp_path))

    assert seen["names"] == NUMBERED_TASKS


def test_a_file_inside_an_expanded_directory_is_opened_by_its_full_path(
    window, tmp_path, monkeypatch
):
    # A tree's selection is not relative to the directory the dialog is showing, so
    # this is the case that would hand a command the wrong path.
    output = downloaded_results(tmp_path)
    opened: list[str] = []
    monkeypatch.setattr(
        window._file_dialogs, "open_with_default_application", opened.append
    )

    def interact(dialog):
        index = expand_to(dialog, output)
        listing_view(dialog).setCurrentIndex(index)
        QApplication.processEvents()
        press(dialog, "Open")
        press(dialog, "Close")

    drive_file_dialog(window, monkeypatch, interact)
    window._open_file_viewer(str(tmp_path))

    assert [normpath(path) for path in opened] == [normpath(realpath(str(output)))]


def test_the_view_mode_the_user_switches_to_is_used_by_the_next_dialog(
    window, tmp_path, monkeypatch, commander_dialog_settings
):
    # Switched with the dialog's own toolbar button, so the switch travels the
    # same wiring a user's click does.
    reopened = {}

    def switch(dialog):
        button = dialog.findChild(QAbstractButton, "listModeButton")
        assert button is not None, "the dialog has no list-mode button"
        button.click()
        press(dialog, "Cancel")

    def reopen(dialog):
        reopened["mode"] = dialog.viewMode()
        reopened["view"] = listing_view(dialog).objectName()
        press(dialog, "Close")

    drive_file_dialog(window, monkeypatch, switch)
    window._file_dialogs.select_file(caption="Pick", directory=str(tmp_path))

    drive_file_dialog(window, monkeypatch, reopen)
    window._open_file_viewer(str(tmp_path))

    # Remembered across dialog *kinds*, and across sessions: it is the user's
    # choice, not a property of the button that opened a dialog.
    assert reopened["mode"] == QFileDialog.ViewMode.List
    assert reopened["view"] == "listView"
    assert commander_dialog_settings.value(SETTING_DIALOG_VIEW_MODE) == "List"


def test_the_places_sidebar_opens_wide_enough_to_read_its_entries(
    window, tmp_path, monkeypatch, qt_sidebar_width
):
    # Left to itself Qt opens it at the sidebar's size hint, which elides even
    # 'Computer' to 'Co...' — the one part of the dialog that says nothing.
    qt_sidebar_width(None)
    plain_sidebar, _ = plain_dialog_widths(tmp_path)
    measured = {}

    def interact(dialog):
        measured["sidebar"] = sidebar_width(dialog)
        press(dialog, "Cancel")

    drive_file_dialog(window, monkeypatch, interact)
    window._file_dialogs.select_file(caption="Pick", directory=str(tmp_path))

    assert plain_sidebar < SIDEBAR_PANE_WIDTH, (
        "Qt already opens the sidebar wide enough, so this proves nothing"
    )
    assert measured["sidebar"] >= SIDEBAR_PANE_WIDTH


def test_the_save_dialog_widens_its_sidebar_too(
    window, tmp_path, monkeypatch, qt_sidebar_width
):
    # It carries no preview pane, so it is the call site that a width set from
    # inside _add_preview_pane would quietly miss.
    qt_sidebar_width(None)
    measured = {}

    def interact(dialog):
        measured["sidebar"] = sidebar_width(dialog)
        press(dialog, "Cancel")

    drive_file_dialog(window, monkeypatch, interact)
    window._file_dialogs.save_file(
        caption="Save",
        directory=str(tmp_path / "output.txt"),
        file_pattern="All files (*)",
    )

    assert measured["sidebar"] >= SIDEBAR_PANE_WIDTH


@pytest.mark.parametrize(
    "remembered",
    [SIDEBAR_PANE_WIDTH - 60, SIDEBAR_PANE_WIDTH + 60],
    ids=["narrower", "wider"],
)
def test_a_sidebar_width_commander_remembers_is_used_as_it_stands(
    window, tmp_path, monkeypatch, commander_dialog_settings, remembered
):
    # Widening is a default, not a standing override: forced every time, a narrower
    # sidebar could never be kept, and a wider one would be clamped back.
    commander_dialog_settings.setValue(SETTING_DIALOG_SIDEBAR_WIDTH, remembered)
    measured = {}

    def interact(dialog):
        measured["sidebar"] = sidebar_width(dialog)
        sidebar = dialog.findChild(QListView, "sidebar")
        assert sidebar is not None, "the file dialog has no sidebar"
        measured["minimum"] = sidebar.minimumSizeHint().width()
        press(dialog, "Cancel")

    drive_file_dialog(window, monkeypatch, interact)
    window._file_dialogs.select_file(caption="Pick", directory=str(tmp_path))

    assert measured["sidebar"] == remembered
    # A width that happens to be the pane's minimum is the one width a squashed
    # sidebar also lands on, so it would prove nothing: with it this case would
    # pass against code that discarded the remembered width entirely.
    assert remembered != measured["minimum"]


def test_the_sidebar_width_the_user_drags_to_is_used_by_the_next_dialog(
    window, tmp_path, monkeypatch, commander_dialog_settings
):
    dragged_to = SIDEBAR_PANE_WIDTH + 40
    reopened = {}

    def drag(dialog):
        splitter = dialog.findChild(QSplitter, "splitter")
        assert splitter is not None, "the file dialog has no splitter"
        sizes = splitter.sizes()
        sizes[1] = max(1, sizes[1] - (dragged_to - sizes[0]))
        sizes[0] = dragged_to
        splitter.setSizes(sizes)
        press(dialog, "Cancel")

    def reopen(dialog):
        reopened["sidebar"] = sidebar_width(dialog)
        press(dialog, "Close")

    drive_file_dialog(window, monkeypatch, drag)
    window._file_dialogs.select_file(caption="Pick", directory=str(tmp_path))
    assert commander_dialog_settings.value(SETTING_DIALOG_SIDEBAR_WIDTH) is not None

    drive_file_dialog(window, monkeypatch, reopen)
    window._open_file_viewer(str(tmp_path))

    assert reopened["sidebar"] == dragged_to


def test_qts_own_remembered_sidebar_width_is_ignored(
    window, tmp_path, monkeypatch, commander_dialog_settings, qt_sidebar_width
):
    # Qt writes its own remembered width whenever one of these dialogs closes, so
    # every machine that has ever opened one carries a value — 90, say, for a
    # sidebar squashed to its minimum. Reading it would make the widening a
    # no-op everywhere except a brand-new profile.
    qt_sidebar_width(90)
    measured = {}

    def interact(dialog):
        measured["sidebar"] = sidebar_width(dialog)
        press(dialog, "Cancel")

    drive_file_dialog(window, monkeypatch, interact)
    window._file_dialogs.select_file(caption="Pick", directory=str(tmp_path))

    assert measured["sidebar"] == SIDEBAR_PANE_WIDTH


def test_the_wider_sidebar_is_not_taken_out_of_the_listing(
    window, tmp_path, monkeypatch, qt_sidebar_width
):
    # Same bargain as the preview pane: the dialog grows by what the sidebar
    # gains, rather than the listing shrinking by it.
    qt_sidebar_width(None)
    _, plain_listing = plain_dialog_widths(tmp_path)
    measured = {}

    def interact(dialog):
        splitter = dialog.findChild(QSplitter, "splitter")
        assert splitter is not None, "the file dialog has no splitter"
        measured["listing"] = splitter.sizes()[1]
        measured["handle"] = splitter.handleWidth()
        press(dialog, "Cancel")

    drive_file_dialog(window, monkeypatch, interact)
    window._file_dialogs.select_file(caption="Pick", directory=str(tmp_path))

    # All the listing gives up is the preview pane's own splitter handle, which
    # has to come from somewhere; both panes' widths come from the wider dialog.
    lost = plain_listing - measured["listing"]
    assert 0 <= lost <= measured["handle"]


def test_the_listing_keeps_its_width_when_the_sidebar_is_already_wide(
    window, tmp_path, monkeypatch, commander_dialog_settings, qt_sidebar_width
):
    # The dialog must make room for the sidebar whether Commander is setting the
    # width for the first time or applying a remembered one. Uncompensated, the
    # listing would be narrower from the second dialog of the session onwards.
    qt_sidebar_width(None)
    _, plain_listing = plain_dialog_widths(tmp_path)
    commander_dialog_settings.setValue(SETTING_DIALOG_SIDEBAR_WIDTH, SIDEBAR_PANE_WIDTH)
    measured = {}

    def interact(dialog):
        splitter = dialog.findChild(QSplitter, "splitter")
        assert splitter is not None, "the file dialog has no splitter"
        measured["listing"] = splitter.sizes()[1]
        measured["handle"] = splitter.handleWidth()
        press(dialog, "Cancel")

    drive_file_dialog(window, monkeypatch, interact)
    window._file_dialogs.select_file(caption="Pick", directory=str(tmp_path))

    assert plain_listing - measured["listing"] <= measured["handle"]


def test_the_width_the_user_drags_the_pane_to_is_used_by_the_next_dialog(
    window, tmp_path, monkeypatch
):
    dragged_to = PREVIEW_PANE_WIDTH + 180
    reopened = {}

    def drag(dialog):
        splitter, index = pane_splitter(dialog)
        sizes = splitter.sizes()
        sizes[index] = dragged_to
        sizes[index - 1] = max(PREVIEW_MIN_WIDTH, sizes[index - 1] - 180)
        splitter.setSizes(sizes)
        press(dialog, "Cancel")

    def reopen(dialog):
        splitter, index = pane_splitter(dialog)
        reopened["width"] = splitter.sizes()[index]
        press(dialog, "Close")

    drive_file_dialog(window, monkeypatch, drag)
    window._file_dialogs.select_file(caption="Pick", directory=str(tmp_path))
    assert window._file_dialogs._preview_width == dragged_to

    drive_file_dialog(window, monkeypatch, reopen)
    window._open_file_viewer(str(tmp_path))

    # Remembered across dialog *kinds*: the width is a property of the session,
    # not of the button that happened to open a dialog.
    assert reopened["width"] == dragged_to


# --- Switching to the platform's own file viewer ------------------------------
# Qt's dialog is read-only, so this button is the only way from here to delete or
# rename anything in the results directory.


def test_the_browse_dialog_offers_the_platform_file_viewer(
    window, tmp_path, monkeypatch
):
    handed: list[str] = []
    monkeypatch.setattr(
        window._file_dialogs, "open_with_default_application", handed.append
    )
    drive_file_dialog(
        window, monkeypatch, lambda dialog: press(dialog, NATIVE_VIEWER_BUTTON_TEXT)
    )

    window._open_file_viewer(str(tmp_path))

    # Switching hands over the directory alone; it does not also open a file
    assert [realpath(path) for path in handed] == [realpath(str(tmp_path))]


def test_the_platform_viewer_is_given_the_directory_on_screen(
    window, tmp_path, monkeypatch
):
    # Navigating first and then switching should hand over what is being looked
    # at, not wherever the dialog happened to open.
    (tmp_path / "task_1").mkdir()
    handed: list[str] = []
    monkeypatch.setattr(
        window._file_dialogs, "open_with_default_application", handed.append
    )

    def interact(dialog):
        dialog.setDirectory(str(tmp_path / "task_1"))
        press(dialog, NATIVE_VIEWER_BUTTON_TEXT)

    drive_file_dialog(window, monkeypatch, interact)
    window._open_file_viewer(str(tmp_path))

    assert [realpath(path) for path in handed] == [realpath(str(tmp_path / "task_1"))]


def test_the_platform_viewer_button_does_not_steal_the_default(
    window, tmp_path, monkeypatch
):
    # An autoDefault button that gains focus takes the default from the accept
    # button, which would make Return mean 'switch to Finder' instead of 'Open'.
    seen: dict = {}

    def interact(dialog):
        # With focus on it, an autoDefault button *becomes* the default — which is
        # the mechanism to guard against, so the check has to focus it first.
        for button in dialog.findChildren(QPushButton):
            if button.text().replace("&", "") == NATIVE_VIEWER_BUTTON_TEXT:
                button.setFocus()
        QApplication.processEvents()  # deliver the focus change before reading it
        assert dialog.focusWidget() is not None
        default = gui_harness.default_button(dialog)
        seen["default"] = None if default is None else default.text().replace("&", "")
        press(dialog, "Close")

    drive_file_dialog(window, monkeypatch, interact)
    window._open_file_viewer(str(tmp_path))

    assert seen["default"] == "Open"


def test_the_file_selector_has_no_platform_viewer_button(window, tmp_path, monkeypatch):
    # Deliberate: a selector is for feeding a file to a command, not for managing
    # the directory it sits in.
    labels: dict = {}

    def interact(dialog):
        labels["buttons"] = [
            button.text().replace("&", "")
            for button in dialog.findChildren(QPushButton)
        ]
        press(dialog, "Cancel")

    drive_file_dialog(window, monkeypatch, interact)
    window._file_dialogs.select_file(caption="Pick", directory=str(tmp_path))

    assert NATIVE_VIEWER_BUTTON_TEXT not in labels["buttons"]


def test_the_platform_viewer_button_comes_ahead_of_the_accept_button(
    window, tmp_path, monkeypatch, mac_button_layout
):
    # Under the macOS button layout, Qt appends an ActionRole button after Cancel,
    # so it would trail the dialog's own answers. Commander places it first
    # instead — above Open in a vertical column, leftmost in a horizontal row.
    corners: dict = {}

    def interact(dialog):
        box = dialog.findChild(QDialogButtonBox)
        assert box is not None, "the file dialog has no button box"
        for button in box.buttons():
            label = button.text().replace("&", "")
            corners[label] = button.mapTo(dialog, button.rect().topLeft())
        press(dialog, "Close")

    drive_file_dialog(window, monkeypatch, interact)
    window._open_file_viewer(str(tmp_path))

    finder, accept = corners[NATIVE_VIEWER_BUTTON_TEXT], corners["Open"]
    assert finder.y() < accept.y(), "the button trails the dialog's own answers"


def test_the_platform_viewer_button_is_first_in_the_button_box(
    window, tmp_path, monkeypatch
):
    # The layout-order counterpart of the geometric check above, which holds
    # whichever direction the platform's box runs in.
    order: dict = {}

    def interact(dialog):
        box = dialog.findChild(QDialogButtonBox)
        assert box is not None, "the file dialog has no button box"
        layout = box.layout()
        assert layout is not None, "the button box has no layout"
        button = next(
            b
            for b in box.buttons()
            if b.text().replace("&", "") == NATIVE_VIEWER_BUTTON_TEXT
        )
        order["index"] = layout.indexOf(button)
        # Still a proper member of the box, with its role: only its position moved.
        order["role"] = box.buttonRole(button)
        press(dialog, "Close")

    drive_file_dialog(window, monkeypatch, interact)
    window._open_file_viewer(str(tmp_path))

    assert order["index"] == 0
    assert order["role"] == QDialogButtonBox.ButtonRole.ActionRole
