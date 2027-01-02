# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""The help of each page, dock and dialog, and the first-use hint of each section (#1938).

The guides are web pages. This module links each part of the window to the place in a guide
that explains it.

* One table maps each section page ([`SECTION_TOPICS`][]), each dock ([`DOCK_TOPICS`][]) and
  each dialog ([`DIALOG_TOPICS`][]) to a [`HelpTopic`][]: a guide page and the anchor of one
  heading on it. [`HelpTopic.url`][] gives the address of that heading in the documentation of
  the running version ([`docs_page_url`][tether.gui.about.docs_page_url]).
* A small **?** button opens that address in the web browser ([`help_button`][]). The shell
  puts one on the section bar for each section, one in the title bar of each dock
  ([`dock_title_bar`][]) and one in each dialog ([`attach_dialog_help`][]). **F1** opens the
  guide of the dialog or of the dock that has the keyboard focus, and otherwise the guide of
  the section that shows.
* The first time a section shows, a short hint names its three main actions
  ([`SECTION_HINTS`][], [`hint_card`][]). The shell keeps which hints were shown in the
  preferences file, so each hint shows once on this computer until **Preferences** turns the
  hints on again.

**No network request.** Nothing here reads the network. An address is made only when a help
control is used, and the shell then passes it to the operating system's browser. Building the
controls, showing a dialog and showing a hint send nothing.

**Dialogs are found by their title.** The shell installs a [`HelpWatcher`][] on its window. When
a dialog of the window is polished, before it first shows, the watcher looks its title up in
[`DIALOG_TOPICS`][] and adds the **?** button to it. A dialog module therefore needs no change to
get its help. A message box and a file dialog of the operating system get no button: they are
not Tether's own dialogs. ``tests/test_gui_help_links.py`` fails when a dialog of
``tether.gui`` has a title that the table does not match, and when an anchor of the table is not
a heading of its guide.

Qt is imported only when a control is built, so importing this module costs no Qt, matching the
rest of [`tether.gui`][].
"""

from __future__ import annotations

import contextlib
import re
from dataclasses import dataclass
from functools import cache
from typing import TYPE_CHECKING, Any, Final

from tether import __version__
from tether.gui import theme

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator, Sequence

__all__ = [
    "DIALOG_TOPICS",
    "DOCK_TOPICS",
    "HELP_CONTROL_PROPERTY",
    "HELP_PROPERTY",
    "SECTION_HINTS",
    "SECTION_TOPICS",
    "HelpTopic",
    "HelpWatcher",
    "SectionHint",
    "all_topics",
    "attach_dialog_help",
    "dialog_topic",
    "dock_title_bar",
    "help_button",
    "hint_card",
    "place_hint_card",
]

#: The dynamic property that holds the topic key on a widget that got its help control.
HELP_PROPERTY: Final = "tetherHelpTopic"
#: The dynamic property on each tool button this module makes. The curation event filter
#: reads it, so a focused one keeps Space and Enter instead of curating the trace.
HELP_CONTROL_PROPERTY: Final = "tetherHelpControl"


@dataclass(frozen=True)
class HelpTopic:
    """One place in a guide: ``guide`` is the page's source file, ``anchor`` a heading's id.

    ``name`` is what the help control names, as in *Help for the Import dock*. ``key`` is unique
    in the table; the shell sets it on the widget that got the control ([`HELP_PROPERTY`][]).
    """

    key: str
    name: str
    guide: str
    anchor: str

    @property
    def accessible_name(self) -> str:
        """The accessible name of the help control: ``Help for <name>``."""
        return f"Help for {self.name}"

    def url(self, version: str = __version__) -> str:
        """Return the address of the heading in the documentation of ``version``."""
        from tether.gui.about import docs_page_url

        return f"{docs_page_url(self.guide, version)}#{self.anchor}"


_CURATE = "docs/how-to/curate-traces.md"
_CORRECT = "docs/how-to/apply-corrections.md"
_EXPORT = "docs/how-to/export-results.md"

# Each row: the id, the name the control gives, the guide's source file and the anchor.
_SECTIONS = (
    ("prepare", "Prepare", "docs/how-to/extract-traces.md", "extract-in-the-application"),
    ("curate", "Curate and correct", _CURATE, "2-move-from-trace-to-trace"),
    (
        "analyze",
        "Analyze",
        "docs/how-to/analyze.md",
        "1-look-at-the-plots-in-the-application-window",
    ),
    (
        "deposit",
        "Deposit",
        "docs/how-to/share-a-dataset.md",
        "deposit-on-zenodo-with-the-command-line",
    ),
)
_DOCKS = (
    ("prepare-import", "Import", "docs/how-to/import-movies.md", "1-add-the-movies"),
    ("curate-browser", "Browser", _CURATE, "see-the-state-of-each-molecule"),
    (
        "curate-factor-review",
        "Factor review",
        _CORRECT,
        "4-confirm-and-approve-the-factors-in-the-application",
    ),
    (
        "curate-corrected-review",
        "Corrected review",
        _CORRECT,
        "6-review-the-traces-in-corrected-e-and-finish-the-review",
    ),
    ("curate-ranker", "Ranker", _CURATE, "see-the-rankers-order-and-the-feature-values"),
    ("curate-similar-traces", "Similar traces", _CURATE, "find-the-traces-like-the-selected-one"),
    ("curate-overlap", "Overlap", _CURATE, "go-from-a-trace-to-its-spot"),
    ("curate-movie", "Movie", _CURATE, "move-through-the-trace-and-the-movie-together"),
    ("analyze-analysis-set", "Analysis set", "docs/how-to/analyze.md", "analysis-sets"),
    (
        "messages",
        "Messages",
        "docs/troubleshooting.md",
        "a-status-bar-message-went-away-before-you-read-it",
    ),
)
# Each row: the pattern of the whole title, the key, the guide and the anchor. The name the
# control gives is the title, or the text before a colon of a title that names a movie.
_DIALOGS = (
    ("Assign category", "assign-category", _CURATE, "set-a-category"),
    ("Keyboard shortcuts", "shortcuts", _CURATE, "3-accept-or-reject-each-molecule"),
    ("Edit keyboard shortcuts", "keymap-editor", _CURATE, "change-a-key"),
    ("Categories", "categories", _CURATE, "edit-the-categories-of-a-condition"),
    ("Conditions", "conditions", _CURATE, "name-the-conditions"),
    ("Name this condition", "name-condition", _CURATE, "name-the-conditions"),
    ("Seed from another condition", "seed", _CURATE, "seed-a-condition-from-another-condition"),
    ("Threshold-reject: movie .+", "threshold-reject", _CURATE, "reject-the-low-scores-of-a-movie"),
    ("Merge labels", "merge-labels", _CURATE, "merge-the-labels-of-a-copy-back"),
    ("Reconcile trace generations", "generations", _CURATE, "after-a-movie-is-extracted-again"),
    (
        "Correction pass",
        "correction-pass",
        _CORRECT,
        "1-run-the-correction-pass-in-the-application",
    ),
    (
        "Enter α and γ",
        "manual-factors",
        _CORRECT,
        "3-if-a-factor-was-withheld-or-you-measured-it-elsewhere",
    ),
    (
        "Idealize project",
        "idealize",
        "docs/how-to/idealize.md",
        "fit-the-whole-project-in-the-application",
    ),
    (
        "Reconcile tMAVEN return leg",
        "return-leg",
        "docs/idealize/standalone-tmaven-handoff.md",
        "categories-and-tmaven-classes",
    ),
    ("Export the molecule table", "export-table", _EXPORT, "export-the-molecule-table"),
    (
        "Export the traces for Deep-LASI",
        "export-traces",
        _EXPORT,
        "export-the-traces-for-deep-lasi",
    ),
    ("Export a subset project", "export-subset", _EXPORT, "export-a-subset-project"),
    ("Export figure", "export-figure", "docs/how-to/analyze.md", "export-the-figure"),
    (
        "Deep-LASI re-analysis",
        "deeplasi",
        "docs/io/legacy-import.md",
        "the-wizard-and-opening-a-project-live",
    ),
    (
        "Low-confidence registration",
        "low-confidence-registration",
        "docs/how-to/extract-traces.md",
        "when-the-registration-is-over-the-gate",
    ),
    (
        "Channel mapping",
        "channel-mapping",
        "docs/how-to/extract-traces.md",
        "make-a-channel-map-in-the-application",
    ),
    ("About Tether", "about", "docs/index.md", "cite-tether"),
    ("Jobs", "jobs", "docs/how-to/idealize.md", "see-the-fit-in-the-jobs-panel"),
    (
        "Preferences",
        "preferences",
        _CURATE,
        "what-the-application-remembers-on-this-computer",
    ),
)

#: The guide of each section page, by the section's id (``tether.gui.shell``).
SECTION_TOPICS: Final[dict[str, HelpTopic]] = {
    sid: HelpTopic(f"section:{sid}", f"the {name} section", guide, anchor)
    for sid, name, guide, anchor in _SECTIONS
}

#: The guide of each dock, by the dock's object name (``<section>-<title>``, or ``messages``).
DOCK_TOPICS: Final[dict[str, HelpTopic]] = {
    oid: HelpTopic(f"dock:{oid}", f"the {name} dock", guide, anchor)
    for oid, name, guide, anchor in _DOCKS
}

#: The guide of each dialog, by a pattern that its whole window title matches.
DIALOG_TOPICS: Final[tuple[tuple[re.Pattern[str], HelpTopic], ...]] = tuple(
    (
        re.compile(pattern),
        HelpTopic(f"dialog:{key}", f"the {pattern.split(':')[0]} dialog", guide, anchor),
    )
    for pattern, key, guide, anchor in _DIALOGS
)


def dialog_topic(title: str) -> HelpTopic | None:
    """Return the topic of the dialog whose window title is ``title``, or ``None``."""
    for pattern, topic in DIALOG_TOPICS:
        if pattern.fullmatch(title):
            return topic
    return None


def all_topics() -> Iterator[HelpTopic]:
    """Every topic of the three tables, sections first, then docks, then dialogs."""
    yield from SECTION_TOPICS.values()
    yield from DOCK_TOPICS.values()
    for _pattern, topic in DIALOG_TOPICS:
        yield topic


@dataclass(frozen=True)
class SectionHint:
    """The first-use hint of one section: a heading and its three main actions."""

    heading: str
    actions: tuple[str, str, str]

    @property
    def text(self) -> str:
        """The hint as plain text: the heading, then one action on each line."""
        return "\n".join((self.heading, *(f"• {action}" for action in self.actions)))


#: The first-use hint of each section, by the section's id.
SECTION_HINTS: Final[dict[str, SectionHint]] = {
    "prepare": SectionHint(
        "Prepare makes a project from a movie.",
        (
            "Add movies in the Import dock, then select Use in extraction.",
            "Click Preview to check each stage before the run.",
            "Click Extract… to write the project.",
        ),
    ),
    "curate": SectionHint(
        "Curate and correct decides which traces go into the analysis.",
        (
            # It shows first with no project open, when the docks are hidden and the
            # curation keys do nothing, so it names menus alone (#2151).
            "Open or make a project with the File menu.",
            "Accept or reject each trace with the Curation menu.",
            "Use the Process menu to correct for leakage and gamma.",
        ),
    ),
    "analyze": SectionHint(
        "Analyze draws the population plots of the project.",
        (
            "Choose a plot in Plot.",
            "Click Add selection to add the molecules to show.",
            "Click Save composition… to keep the plot and its layers.",
        ),
    ),
}


# --- Qt ------------------------------------------------------------------------------------


def help_button(
    topic: HelpTopic, open_topic: Callable[[HelpTopic], object], parent: Any = None
) -> Any:
    """Make a small **?** ``QToolButton`` that calls ``open_topic(topic)`` when clicked.

    The button has the accessible name of the topic and a tooltip. It is a tool button, not a
    push button, so it never becomes the default button of a dialog and Enter never presses it.
    """
    from pyqtgraph.Qt import QtWidgets

    button = QtWidgets.QToolButton(parent)
    button.setText("?")
    button.setAutoRaise(True)
    button.setAccessibleName(topic.accessible_name)
    button.setToolTip(f"Open the guide to {topic.name} in your web browser (F1)")
    button.setProperty(HELP_PROPERTY, topic.key)
    button.setProperty(HELP_CONTROL_PROPERTY, True)
    button.clicked.connect(lambda _checked=False: open_topic(topic))
    theme.show_focus(button)
    return button


def attach_dialog_help(
    dialog: Any, topic: HelpTopic, open_topic: Callable[[HelpTopic], object]
) -> Any | None:
    """Give ``dialog`` a **?** button and the **F1** key for ``topic``; return the button.

    The button goes into the dialog's button box, in the help place of the platform. A
    dialog without a button box gets it in a new row at the foot of its layout. A dialog that
    already has its help, or whose layout is neither of these, is left as it is (``None``).
    """
    from pyqtgraph.Qt import QtCore, QtGui, QtWidgets

    if dialog.property(HELP_PROPERTY):
        return None
    button = help_button(topic, open_topic)
    box = dialog.findChild(QtWidgets.QDialogButtonBox)
    layout = dialog.layout()
    if box is not None:
        box.addButton(button, QtWidgets.QDialogButtonBox.ButtonRole.HelpRole)
    elif isinstance(layout, QtWidgets.QBoxLayout):
        row = QtWidgets.QHBoxLayout()
        row.addWidget(button)
        row.addStretch(1)
        layout.addLayout(row)
    else:
        button.deleteLater()
        return None
    shortcut = QtGui.QShortcut(QtGui.QKeySequence(QtCore.Qt.Key.Key_F1), dialog)
    shortcut.setContext(QtCore.Qt.ShortcutContext.WindowShortcut)
    shortcut.activated.connect(lambda: open_topic(topic))
    dialog.setProperty(HELP_PROPERTY, topic.key)
    return button


def dock_title_bar(dock: Any, topic: HelpTopic, open_topic: Callable[[HelpTopic], object]) -> Any:
    """Give ``dock`` a title bar with its title, a **?** button, and Float and Close buttons.

    Qt's own title bar has no place for another button, so this one replaces it. The Float and
    Close buttons follow the dock's features, and the title follows the dock's title. A drag
    or a double click on the title still moves or floats the dock, as Qt's own bar does.
    """
    bar = _title_bar_class()(dock, topic, open_topic)
    dock.setTitleBarWidget(bar)
    dock.setProperty(HELP_PROPERTY, topic.key)
    return bar


@cache
def _title_bar_class() -> type:
    from pyqtgraph.Qt import QtCore, QtWidgets

    feature = QtWidgets.QDockWidget.DockWidgetFeature
    pixmap = QtWidgets.QStyle.StandardPixmap

    class _DockTitleBar(QtWidgets.QWidget):
        def __init__(self, dock: Any, topic: HelpTopic, open_topic: Callable[..., object]) -> None:
            super().__init__(dock)
            self._dock = dock
            row = QtWidgets.QHBoxLayout(self)
            row.setContentsMargins(6, 0, 1, 0)
            row.setSpacing(1)
            self.title = QtWidgets.QLabel(dock.windowTitle())
            self.title.setTextFormat(QtCore.Qt.TextFormat.PlainText)
            # The title gives way first, as Qt's own bar's does, so the bar never widens the
            # dock past what its contents need (#931).
            policy = QtWidgets.QSizePolicy.Policy
            self.title.setSizePolicy(policy.Ignored, policy.Preferred)
            self.title.setMinimumWidth(0)
            row.addWidget(self.title, 1)
            self.help = help_button(topic, open_topic, self)
            row.addWidget(self.help)
            self.float_button = self._tool(pixmap.SP_TitleBarNormalButton, "Float")
            self.float_button.clicked.connect(lambda: dock.setFloating(not dock.isFloating()))
            row.addWidget(self.float_button)
            self.close_button = self._tool(pixmap.SP_TitleBarCloseButton, "Close")
            self.close_button.clicked.connect(dock.close)
            row.addWidget(self.close_button)
            # As tall as Qt's own title bar, so the bar adds no height to a dock: two docks
            # stacked in one area would otherwise make the window taller than a small screen.
            side = self.fontMetrics().height() + 2
            for button in (self.help, self.float_button, self.close_button):
                button.setFixedSize(side, side)
                button.setIconSize(QtCore.QSize(side - 4, side - 4))
            dock.windowTitleChanged.connect(self._sync)
            dock.featuresChanged.connect(self._sync)
            self._sync()

        def _tool(self, icon: Any, verb: str) -> Any:
            button = QtWidgets.QToolButton(self)
            button.setAutoRaise(True)
            button.setIcon(self.style().standardIcon(icon, None, self))
            button.setProperty("tetherVerb", verb)
            button.setProperty(HELP_CONTROL_PROPERTY, True)
            theme.show_focus(button)
            return button

        def _sync(self, *_args: object) -> None:
            title = self._dock.windowTitle()
            self.title.setText(title)
            features = self._dock.features()
            for button, flag in (
                (self.float_button, feature.DockWidgetFloatable),
                (self.close_button, feature.DockWidgetClosable),
            ):
                verb = button.property("tetherVerb")
                button.setVisible(bool(features & flag))
                button.setAccessibleName(f"{verb} the {title} dock")
                button.setToolTip(f"{verb} the {title} dock")

    return _DockTitleBar


def hint_card(
    page: Any, section_title: str, hint: SectionHint, dismiss: Callable[[], object]
) -> Any:
    """Make the first-use hint of a section: a framed card over ``page``.

    It is a child of the page outside every layout, so it moves no dock and nothing on the
    page. It is not a child of the main window: Qt raises the central widget of a main window
    each time another tab of its docks is selected, and a card beside that widget would then
    lie under the page (#2189). It names the section's three main actions, and **Don't show
    again** hides it and calls ``dismiss``. The caller places it ([`place_hint_card`][]) and
    shows it.
    """
    from pyqtgraph.Qt import QtCore, QtWidgets

    card = QtWidgets.QFrame(page)
    card.setObjectName("first-use-hint")
    card.setAccessibleName(f"First-use hint: {section_title}")
    card.setFrameShape(QtWidgets.QFrame.Shape.StyledPanel)
    # The card has the color of the page, so its edge alone sets it apart. Fusion derives the
    # color of a frame from the window color, and in a dark theme the two are the same to the
    # eye (#2360). The edge has the theme's muted text color, and both follow the theme. A style
    # sheet with a border turns autoFillBackground off, so the background is named here too.
    card.setStyleSheet(
        f"#{card.objectName()} {{ border: 1px solid palette(placeholder-text); "
        "background: palette(window); }"
    )
    column = QtWidgets.QVBoxLayout(card)
    heading = QtWidgets.QLabel(section_title)
    heading.setFont(theme.heading_font())
    column.addWidget(heading)
    body = QtWidgets.QLabel(hint.text)
    body.setTextFormat(QtCore.Qt.TextFormat.PlainText)
    body.setWordWrap(True)
    column.addWidget(body)
    row = QtWidgets.QHBoxLayout()
    row.addStretch(1)
    close = QtWidgets.QPushButton("Don't show again")
    close.setAccessibleName(f"Don't show the {section_title} hint again")
    close.setAutoDefault(False)

    def _dismiss() -> None:
        card.hide()
        dismiss()

    close.clicked.connect(_dismiss)
    row.addWidget(close)
    column.addLayout(row)
    card.hide()
    return card


def place_hint_card(
    card: Any, page: Any, below: Any | None = None, foot: Any | None = None
) -> None:
    """Put ``card``, a child of ``page``, at the top right of it, over all else on it.

    With ``below``, a widget that shows on the page, the card starts no higher than the top of
    that widget, so it leaves what is above it free (#2211). With ``foot``, a widget that shows
    on the page, the card goes to the bottom right of that widget instead (#2649). It stays
    inside the page.
    """
    margin = 12
    width = max(200, min(380, page.width() - 2 * margin))
    card.setFixedWidth(width)
    # Not adjustSize: for a widget that is not a window it takes the height of the size hint,
    # which is for the text wrapped at the hint's own width, not at this one (#2108).
    card.resize(width, card.heightForWidth(width))
    top = margin
    if below is not None and below.isVisibleTo(page):
        lowest = page.height() - card.height() - margin
        top = max(margin, min(below.mapTo(page, below.rect().topLeft()).y(), lowest))
    right = page.rect().right()
    if foot is not None and foot.isVisibleTo(page):
        corner = foot.mapTo(page, foot.rect().bottomRight())
        right = max(width + margin, corner.x())
        top = max(margin, corner.y() - card.height() - margin)
    card.move(right - width - margin, top)
    card.raise_()


_STANDARD_DIALOGS: Final = (
    "QColorDialog",
    "QErrorMessage",
    "QFileDialog",
    "QFontDialog",
    "QInputDialog",
    "QMessageBox",
    "QProgressDialog",
)


def HelpWatcher(  # noqa: N802 - a lazy class constructor
    window: Any,
    open_topic: Callable[[HelpTopic], object],
    *,
    shown: Callable[[], object] = lambda: None,
    pages: Sequence[Any] = (),
    page_moved: Callable[[], object] = lambda: None,
) -> Any:
    """Make the event filter that gives each dialog of ``window`` its help (module text).

    It watches ``window`` and each dialog it handled, so a dialog opened from another dialog
    gets its help too. ``shown`` is called once, the first time ``window`` shows, and
    ``page_moved`` each time one of ``pages``, widgets inside it, changes its place or size.
    ``watch_page()`` adds a widget to them. ``remove()`` takes the filter off again.
    """
    return _watcher_class()(window, open_topic, shown, pages, page_moved)


@cache
def _watcher_class() -> type:
    from pyqtgraph.Qt import QtCore, QtWidgets

    event_type = QtCore.QEvent.Type
    standard = tuple(getattr(QtWidgets, name) for name in _STANDARD_DIALOGS)

    class _HelpWatcher(QtCore.QObject):
        def __init__(
            self,
            window: Any,
            open_topic: Callable[[HelpTopic], object],
            shown: Callable[[], object],
            pages: Sequence[Any],
            page_moved: Callable[[], object],
        ) -> None:
            super().__init__(window)
            self._open_topic = open_topic
            self._shown = shown
            self._pages: list[Any] = []
            self._page_moved = page_moved
            self._window = window
            self._first_show = True
            self._watched: list[Any] = [window]
            window.installEventFilter(self)
            for page in pages:
                self.watch_page(page)

        def watch_page(self, page: Any) -> None:
            """Watch ``page`` too, unless it is watched."""
            if page not in self._pages:
                self._pages.append(page)
                self._watched.append(page)
                page.installEventFilter(self)

        def eventFilter(self, watched: Any, event: Any) -> bool:  # noqa: N802 - Qt API
            kind = event.type()
            if kind == event_type.ChildPolished:
                child = event.child()
                if isinstance(child, QtWidgets.QDialog) and not isinstance(child, standard):
                    self._handle(child)
            elif watched is self._window and kind == event_type.Show and self._first_show:
                self._first_show = False
                self._shown()
            elif watched in self._pages and kind in (event_type.Resize, event_type.Move):
                self._page_moved()
            elif kind == event_type.Show and isinstance(watched, QtWidgets.QDialog):
                self._attach(watched)
            return False

        def _handle(self, dialog: Any) -> None:
            if dialog not in self._watched:
                self._watched.append(dialog)
                dialog.installEventFilter(self)
                dialog.destroyed.connect(lambda *_a, d=dialog: self._forget(d))
            self._attach(dialog)

        def _attach(self, dialog: Any) -> None:
            if dialog.property(HELP_PROPERTY):
                return
            topic = dialog_topic(dialog.windowTitle())
            if topic is not None:
                attach_dialog_help(dialog, topic, self._open_topic)

        def _forget(self, dialog: Any) -> None:
            if dialog in self._watched:
                self._watched.remove(dialog)

        def remove(self) -> None:
            """Take the filter off the window and off every dialog it watches."""
            for widget in self._watched:
                with contextlib.suppress(RuntimeError):  # the C++ object went first
                    widget.removeEventFilter(self)
            self._watched = []

    return _HelpWatcher
