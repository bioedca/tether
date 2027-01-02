# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""The start page the shell shows while no project is open (#629, PRD §7.3).

An empty window used to give no hint of the first step. This page offers every way in
(#1929), each a button with one line under it that says what it does:

* **New project from a movie** shows Prepare and asks for the movies;
* **Import existing analysis** opens the Deep-LASI wizard of **Import** in Prepare;
* **Open project…** is the same action as **File → Open project…**, and below it
  the recent projects, the list **File → Open recent** has (one line says when it is
  empty);
* **Open sample data** shows only when the shell hands the page that action (#665),
  so the page never shows a dead control;
* **Read the tutorial** opens the tutorial for the installed version.

A line also says that a ``.tether`` file can be dropped on the window.

Above them sits the brand (#689): the start art and the tagline [`TAGLINE`][]. The
art is the brand kit's drawing (the surface dots, the wavefronts, the pixel grid and
the word mark TETHER, drawn from outlines and never typed again), and it follows the
active theme ([`tether.gui.theme`][]). The art is decoration, so it is painted on
the page itself and is no widget at all: assistive technology never meets it. The
page's accessible description gives the name and the tagline in words instead.

A composition wrapper like the other ``tether.gui`` surfaces: it *holds* a
``QWidget`` and imports Qt lazily.
"""

from __future__ import annotations

import itertools
from typing import TYPE_CHECKING, Any, Final

if TYPE_CHECKING:
    from collections.abc import Callable, Sequence
    from pathlib import Path

    from pyqtgraph.Qt import QtGui, QtWidgets

    from tether.gui.theme import Theme

__all__ = ["ART_WIDTH", "NO_RECENT", "TAGLINE", "StartPage"]

#: The brand tagline (maintainer decision Q11 on #671), also shown in the About box.
TAGLINE: Final = "Provenance-first single-molecule FRET analysis"
#: The start art's width in logical pixels; a narrower window draws it smaller.
ART_WIDTH: Final = 480
#: The line the recent list shows when it is empty.
NO_RECENT: Final = "No recent projects yet. A project you open is listed here."
_ART_TOP: Final = 24
_ART_GAP: Final = 16
_ART_SPACE: Final = _ART_TOP + ART_WIDTH // 2 + _ART_GAP


def _surface(
    parent: QtWidgets.QWidget | None, paint: Any, on_show: Callable[[], object]
) -> QtWidgets.QWidget:
    """A plain page widget that calls ``paint(widget, painter)`` before its children draw.

    It calls ``on_show()`` each time it becomes visible, as the window or its page shows.
    """
    from pyqtgraph.Qt import QtGui, QtWidgets

    class _Surface(QtWidgets.QWidget):
        def __init__(
            self, parent: QtWidgets.QWidget | None, paint: Any, on_show: Callable[[], object]
        ) -> None:
            super().__init__(parent)
            # On the instance: a class whose closure reaches its instance is never freed (#2095).
            self._paint = paint
            self._on_show = on_show

        def showEvent(self, event: QtGui.QShowEvent) -> None:  # noqa: N802 - Qt override
            self._on_show()
            super().showEvent(event)

        def paintEvent(self, event: QtGui.QPaintEvent) -> None:  # noqa: N802 - Qt override
            painter = QtGui.QPainter(self)
            try:
                self._paint(self, painter)
            finally:
                painter.end()
            super().paintEvent(event)

    return _Surface(parent, paint, on_show)


class StartPage:
    """The no-project page: the brand and every way into the application (#1929)."""

    def __init__(
        self,
        *,
        on_open: Callable[[], object],
        on_tutorial: Callable[[], object],
        on_new_from_movie: Callable[[], object],
        on_import: Callable[[], object],
        on_open_recent: Callable[[Path], object],
        recent_projects: Callable[[], Sequence[Path]] | None = None,
        on_sample_data: Callable[[], object] | None = None,
        parent: QtWidgets.QWidget | None = None,
    ) -> None:
        from pyqtgraph.Qt import QtCore, QtWidgets

        from tether.gui import theme

        self._art: QtGui.QPixmap | None = None
        self._art_key: tuple[str, float] | None = None
        self._on_open_recent = on_open_recent
        self._recent_projects: Callable[[], Sequence[Path]] | None = None  # set when built
        self._widget = _surface(parent, self._paint_art, self._refresh_recent)
        self._widget.setAccessibleName("Start page")
        self._widget.setAccessibleDescription(f"Tether. {TAGLINE}.")
        outer = QtWidgets.QVBoxLayout(self._widget)
        # The art is painted into this space (see _paint_art), not held by a widget.
        outer.addSpacing(_ART_SPACE)
        # The entries scroll under the art, so a long recent list never makes the window's
        # least height grow; the scroll area is see-through, so the page looks the same.
        scroll = QtWidgets.QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QtWidgets.QFrame.Shape.NoFrame)
        scroll.setFocusPolicy(QtCore.Qt.FocusPolicy.NoFocus)  # Tab goes to the entries
        scroll.viewport().setAutoFillBackground(False)
        body = QtWidgets.QWidget()
        body.setAutoFillBackground(False)
        scroll.setWidget(body)
        self._body = body
        column = QtWidgets.QVBoxLayout(body)
        column.setSpacing(12)

        self._tagline = QtWidgets.QLabel(TAGLINE)
        self._tagline.setAlignment(QtCore.Qt.AlignmentFlag.AlignHCenter)
        self._tagline.setWordWrap(True)
        column.addWidget(self._tagline)
        column.addSpacing(12)

        self._title = QtWidgets.QLabel("No project is open")
        self._title.setFont(theme.heading_font())
        self._title.setAlignment(QtCore.Qt.AlignmentFlag.AlignHCenter)
        column.addWidget(self._title)

        self._hint = QtWidgets.QLabel(
            "Start from your movies, bring in an earlier analysis, or open a project.\n"
            "You can also drop a .tether file on this window."
        )
        self._hint.setAlignment(QtCore.Qt.AlignmentFlag.AlignHCenter)
        self._hint.setWordWrap(True)
        column.addWidget(self._hint)

        # The entries, one under the other: each button with its line under it.
        self._entries = QtWidgets.QVBoxLayout()
        self._entries.setSpacing(2)
        self._entry_list: list[tuple[QtWidgets.QPushButton, str]] = []

        self._new_button = self._entry(
            "&New project from a movie",
            "Add your movies in Prepare, then extract their traces into a new project.",
            on_new_from_movie,
        )
        self._import_button = self._entry(
            "Import existing &analysis",
            "Turn a folder of Deep-LASI analysis files into a Tether project.",
            on_import,
        )
        self._open_button = self._entry(
            "&Open project…",
            "Open a Tether project (.tether) to curate and analyze its molecules.",
            on_open,
        )
        self._open_button.setDefault(True)

        # The recent projects sit under Open project…, in a box of their own that
        # set_recent_projects fills again.
        self._recent_heading = QtWidgets.QLabel("Recent projects")
        self._recent_heading.setFont(theme.heading_font())
        self._entries.addSpacing(10)
        self._entries.addWidget(self._recent_heading)
        self._recent_box = QtWidgets.QVBoxLayout()
        self._recent_box.setSpacing(2)
        self._entries.addLayout(self._recent_box)
        self._recent_buttons: list[QtWidgets.QPushButton] = []
        self._no_recent = QtWidgets.QLabel(NO_RECENT)
        self._no_recent.setWordWrap(True)
        self._recent_box.addWidget(self._no_recent)

        # Only a real action makes the entry: the page never shows a dead control (#665).
        self._sample_button: QtWidgets.QPushButton | None = None
        if on_sample_data is not None:
            self._sample_button = self._entry(
                "Open &sample data",
                "Open the tutorial movie that comes with Tether, to try each step on it.",
                on_sample_data,
            )

        self._tutorial_button = self._entry(
            "Read the &tutorial",
            "Learn each step, from a movie to results, in your web browser.",
            on_tutorial,
        )
        self._tutorial_button.setToolTip("Open the tutorial in your web browser")

        row = QtWidgets.QHBoxLayout()
        row.addStretch(1)
        row.addLayout(self._entries)
        row.addStretch(1)
        column.addLayout(row)
        column.addStretch(1)

        outer.addWidget(scroll, 1)

        # Read again each time the page shows, so the list follows File -> Open recent even
        # when another window opened a project or a missing one came back meanwhile.
        self._recent_projects = recent_projects

        self._apply_theme(theme.current())
        theme.subscribe(self._apply_theme)

    def _entry(
        self, label: str, description: str, action: Callable[[], object]
    ) -> QtWidgets.QPushButton:
        """Add one entry: its button and, under it, the line that says what it does."""
        from pyqtgraph.Qt import QtCore, QtWidgets

        from tether.gui import theme

        button = theme.focus_button_class()(label)  # the default button shows its focus too
        button.setAccessibleDescription(description)
        button.clicked.connect(lambda _checked=False: action())
        text = QtWidgets.QLabel(description)
        text.setWordWrap(True)
        if self._entry_list:
            self._entries.addSpacing(10)  # a gap above each entry but the first
        self._entries.addWidget(button, 0, QtCore.Qt.AlignmentFlag.AlignLeft)
        self._entries.addWidget(text)
        self._entry_list.append((button, description))
        return button

    def _refresh_recent(self) -> None:
        if self._recent_projects is not None:
            self.set_recent_projects(self._recent_projects())

    def set_recent_projects(self, paths: Sequence[Path]) -> None:
        """Show ``paths``, newest first, as the recent list: one button each (#1929).

        A project whose file is missing shows disabled with its path, as in **File → Open
        recent**. An empty list shows one line, [`NO_RECENT`][], instead.
        """
        from pyqtgraph.Qt import QtCore, QtWidgets

        from tether.gui import theme

        for button in self._recent_buttons:
            self._recent_box.removeWidget(button)
            button.deleteLater()
        self._recent_buttons = []
        for path in paths:
            exists = path.is_file()
            label = path.name if exists else f"{path} (missing)"
            button = theme.focus_button_class()(label.replace("&", "&&"))
            button.setFlat(True)
            button.setToolTip(str(path))
            button.setAccessibleName(f"Open recent project {path.name}")
            button.setAccessibleDescription(str(path))
            button.setEnabled(exists)
            button.clicked.connect(lambda _checked=False, p=path: self._on_open_recent(p))
            self._recent_box.addWidget(button, 0, QtCore.Qt.AlignmentFlag.AlignLeft)
            self._recent_buttons.append(button)
        self._no_recent.setVisible(not self._recent_buttons)
        # Buttons made now come last in the focus chain: put Tab back in the page's order.
        chain = [self._open_button, *self._recent_buttons]
        chain += [b for b in (self._sample_button, self._tutorial_button) if b is not None]
        for before, after in itertools.pairwise(chain):
            QtWidgets.QWidget.setTabOrder(before, after)

    def _apply_theme(self, _active: Theme) -> None:
        self._art_key = None  # drawn again, from the new theme, at the next paint
        self._widget.update()

    def art_pixmap(self) -> QtGui.QPixmap:
        """The start art for the active theme and this screen's density."""
        from tether.gui import theme

        active = theme.current()
        ratio = self._widget.devicePixelRatioF()
        key = (active.name, ratio)
        if self._art is None or self._art_key != key:
            self._art = theme.brand_pixmap("start-art", ART_WIDTH, active, device_pixel_ratio=ratio)
            self._art_key = key
        return self._art

    def art_rect(self) -> Any:
        """Where the art is painted: centred at the top, narrower in a narrow window."""
        from pyqtgraph.Qt import QtCore

        width = min(ART_WIDTH, max(0, self._widget.width() - 2 * _ART_TOP))
        left = (self._widget.width() - width) / 2
        return QtCore.QRectF(left, _ART_TOP, width, width / 2)

    def _paint_art(self, _widget: QtWidgets.QWidget, painter: QtGui.QPainter) -> None:
        from pyqtgraph.Qt import QtGui

        art = self.art_pixmap()
        if art.isNull():
            return
        painter.setRenderHint(QtGui.QPainter.RenderHint.SmoothPixmapTransform)
        painter.drawPixmap(self.art_rect(), art, art.rect().toRectF())

    def close(self) -> None:
        """Stop following the theme (the shell calls this when it closes)."""
        from tether.gui import theme

        theme.unsubscribe(self._apply_theme)

    @property
    def widget(self) -> QtWidgets.QWidget:
        """The wrapped page widget."""
        return self._widget

    def whole_height(self) -> int:
        """Return the height, in logical pixels, that shows every entry unscrolled (#1930)."""
        outer = self._widget.layout()
        margins = outer.contentsMargins()
        around = margins.top() + margins.bottom() + outer.spacing()
        return _ART_SPACE + around + self._body.sizeHint().height()

    @property
    def tagline(self) -> QtWidgets.QLabel:
        """The tagline, [`TAGLINE`][]."""
        return self._tagline

    @property
    def open_button(self) -> QtWidgets.QPushButton:
        """The **Open project…** button."""
        return self._open_button

    @property
    def tutorial_button(self) -> QtWidgets.QPushButton:
        """The **Read the tutorial** button."""
        return self._tutorial_button

    @property
    def new_button(self) -> QtWidgets.QPushButton:
        """The **New project from a movie** button."""
        return self._new_button

    @property
    def import_button(self) -> QtWidgets.QPushButton:
        """The **Import existing analysis** button."""
        return self._import_button

    @property
    def sample_button(self) -> QtWidgets.QPushButton | None:
        """The **Open sample data** button, or ``None`` when the shell has no such action."""
        return self._sample_button

    @property
    def recent_buttons(self) -> tuple[QtWidgets.QPushButton, ...]:
        """One button per recent project, newest first (empty when there is none)."""
        return tuple(self._recent_buttons)

    @property
    def no_recent_label(self) -> QtWidgets.QLabel:
        """The line shown instead of the recent list when it is empty."""
        return self._no_recent

    def entries(self) -> list[tuple[QtWidgets.QPushButton, str]]:
        """Each entry of the page, in order: its button and its one-line description."""
        return list(self._entry_list)
