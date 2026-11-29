"""
The Usage Explorer's breadcrumb: a button for each level above the one
shown, which goes back to it, and the level shown as plain text. Each crumb
is shortened in the middle to CRUMB_LABEL_CHARS, named whole in its
tooltip, and a trail too long for its room hides its middle crumbs behind a
'…' button whose menu lists them (usage_views.shown_crumbs()). It never asks
for more width than its room, so a long trail never widens the window.
"""

from functools import partial

from PyQt6.QtCore import pyqtSignal
from PyQt6.QtGui import QResizeEvent
from PyQt6.QtWidgets import (
    QHBoxLayout,
    QLabel,
    QMenu,
    QSizePolicy,
    QToolButton,
    QWidget,
)

from yellowdog_cli.commander.elision import elide_middle
from yellowdog_cli.commander.usage_views import shown_crumbs

# The longest a crumb is shown, longer ones shortened in the middle, and
# the fewest characters of the level shown it keeps when room is short
CRUMB_LABEL_CHARS = 24
CRUMB_MIN_CHARS = 8
# Between the crumbs: the gap, and the separator (a spaced single angle
# quotation mark), as the breadcrumb is written out too
CRUMB_SPACING = 6
CRUMB_SEPARATOR = " \u203a "
MORE_CRUMBS_TEXT = "\u2026"
BACK_TO_LEVEL_TOOLTIP = "Back to this level: {label}"
MORE_CRUMBS_TOOLTIP = "Back to a level the breadcrumb has no room to show"


class Breadcrumb(QWidget):
    """
    The trail of levels, fitted to its width: clicked emits the depth of a
    level chosen, from its crumb or from the '…' menu.
    """

    clicked = pyqtSignal(int)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self._layout = QHBoxLayout(self)
        self._layout.setContentsMargins(0, 0, 0, 0)
        self._layout.setSpacing(CRUMB_SPACING)
        self._labels: list[str] = []
        self._descriptions: list[str] = []
        # Each crumb with the separator before it (None for the first)
        self._crumbs: list[tuple[QLabel | None, QWidget]] = []
        self.buttons: list[QToolButton] = []
        self.current = QLabel(self)
        self.more = QToolButton(self)
        self.more.setText(MORE_CRUMBS_TEXT)
        self.more.setAutoRaise(True)
        self.more.setToolTip(MORE_CRUMBS_TOOLTIP)
        self.more.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        self.more.setMenu(QMenu(self.more))
        # A button that is all menu: its arrow would only crowd the '…'
        self.more.setStyleSheet("QToolButton::menu-indicator { image: none; }")
        self._more_separator = QLabel(CRUMB_SEPARATOR.strip(), self)

    def set_levels(
        self, labels: list[str], descriptions: list[str] | None = None
    ) -> None:
        """
        A crumb for each level's label, the last the level shown, each named
        in its tooltip by its description (every value it is filtered to),
        else its label.
        """
        for separator, crumb in self._crumbs:
            for widget in (separator, crumb):
                if widget is not None and widget is not self.current:
                    widget.deleteLater()
        while self._layout.count():
            self._layout.takeAt(0)
        self._labels = list(labels)
        self._descriptions = list(descriptions or labels)
        self._crumbs = []
        self.buttons = []
        for depth, label in enumerate(labels):
            separator = QLabel(CRUMB_SEPARATOR.strip(), self) if depth else None
            shown = elide_middle(label, CRUMB_LABEL_CHARS)
            if depth == len(labels) - 1:
                crumb: QWidget = self.current
                self.current.setText(shown)
            else:
                button = QToolButton(self)
                button.setText(shown)
                button.setAutoRaise(True)
                button.setToolTip(
                    BACK_TO_LEVEL_TOOLTIP.format(label=self._descriptions[depth])
                )
                button.clicked.connect(partial(self._chosen, depth))
                self.buttons.append(button)
                crumb = button
            self._crumbs.append((separator, crumb))
            if depth == 1:
                self._layout.addWidget(self._more_separator)
                self._layout.addWidget(self.more)
            if separator is not None:
                self._layout.addWidget(separator)
            self._layout.addWidget(crumb)
        self._layout.addStretch(1)
        self._fit()

    def _chosen(self, depth: int, *_checked: bool) -> None:
        self.clicked.emit(depth)

    def resizeEvent(self, event: QResizeEvent | None) -> None:
        super().resizeEvent(event)
        self._fit()

    def _fit(self) -> None:
        """
        Show the crumbs there is room for (shown_crumbs()), the rest behind
        '…', its menu naming them whole, in order; where even the first and
        the last have no room at their length, the level shown shortened to
        what there is. Never narrower than the first crumb, '…' and
        CRUMB_MIN_CHARS of the level shown, so where you are always shows.
        """
        if not self._crumbs:
            return
        label = self._labels[-1]
        metrics = self.current.fontMetrics()
        # A label's width beyond its text's: its margins
        extra = self.current.sizeHint().width() - metrics.horizontalAdvance(
            self.current.text()
        )
        separator_width = self._more_separator.sizeHint().width() + 2 * CRUMB_SPACING

        def width(depth: int, text: str | None = None) -> int:
            separator, crumb = self._crumbs[depth]
            if text is not None:
                own = metrics.horizontalAdvance(text) + extra
            else:
                own = crumb.sizeHint().width()
            return own + (separator_width if separator is not None else 0)

        last = len(self._crumbs) - 1
        widths = [width(depth) for depth in range(last)]
        widths.append(width(last, elide_middle(label, CRUMB_LABEL_CHARS)))
        more = self.more.sizeHint().width() + separator_width
        # The gap before the stretch that ends the row
        room = self.width() - CRUMB_SPACING
        shown = set(shown_crumbs(widths, more, room))
        hidden = [depth for depth in range(len(self._crumbs)) if depth not in shown]
        for depth, (separator, crumb) in enumerate(self._crumbs):
            for widget in (separator, crumb):
                if widget is not None:
                    widget.setVisible(depth in shown)
        menu = self.more.menu()
        if menu is not None:
            menu.clear()
            for depth in hidden:
                action = menu.addAction(self._labels[depth])
                if action is not None:
                    action.triggered.connect(partial(self._chosen, depth))
        self.more.setVisible(bool(hidden))
        self._more_separator.setVisible(bool(hidden))
        # The level shown, in what room the others leave it
        others = sum(widths[depth] for depth in shown if depth != last)
        others += more if hidden else 0
        text_room = room - others - (separator_width if last else 0) - extra
        chars = CRUMB_LABEL_CHARS
        while (
            last
            and chars > CRUMB_MIN_CHARS
            and metrics.horizontalAdvance(elide_middle(label, chars)) > text_room
        ):
            chars -= 1
        text = elide_middle(label, chars)
        self.current.setText(text)
        # Named whole where shortened
        description = self._descriptions[-1]
        self.current.setToolTip(description if text != description else "")
        least = widths[0] + CRUMB_SPACING
        if last:
            least += (more if last > 1 else 0) + width(
                last, elide_middle(label, CRUMB_MIN_CHARS)
            )
        if self.minimumWidth() != least:
            self.setMinimumWidth(least)
