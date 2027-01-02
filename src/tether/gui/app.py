# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""The ``tether-gui`` desktop entry point (PRD §7.8, §9 M9).

The front door a shortcut or a shell command opens. It builds the
[`TetherShell`][tether.gui.shell.TetherShell] against a **real** store — either the
``.tether`` named on the command line, or none, in which case the shell opens empty
and the curator picks one through ``&File -> &Open project...``.

This is deliberately *not* [`tether.gui.shell.launch`][], which fabricates six
synthetic traces and a demo project as a hand-driven live-smoke helper. Wiring a
desktop shortcut to that entry would ship a demo rather than the application.

The Qt import is deferred into [`create_shell`][], after the arguments are parsed,
so that ``--version`` and ``--help`` answer without paying for PySide6/pyqtgraph,
matching the lazy-import discipline [`tether.cli`][] uses for the imaging stack.
The first Qt import is PySide6 itself, not ``pyqtgraph.Qt``: importing pyqtgraph loads
NumPy, and the splash must be on the screen before that. pyqtgraph then picks the
binding that is already loaded.

Between the ``QApplication`` and the slow import of the shell, [`create_shell`][]
shows the startup splash ([`tether.gui.splash`][], #676) on a platform with a screen.

A double-click on a ``.tether`` project (issue #664, ADR-0118) reaches this module in two
ways. On Windows and Linux the file type starts ``tether-gui PROJECT.tether``, so the
project is the command-line argument. On macOS the system starts ``Tether.app`` without
arguments and sends the file as a file-open event, or sends the event to the Tether that is
already running; [`create_shell`][] gives each such event to
[`load_project`][tether.gui.shell.TetherShell.load_project], the path of
``&File -> &Open project...``. An event that arrives before the shell exists waits for it,
and an event that arrives while a dialog is open waits until the dialog has closed. The event
filter that catches it is installed on macOS only (#1202): it sees every event of every object
in the process, and on Windows and Linux, where no file-open event comes, it would only cost
time. macOS also sends each command-line argument that is a file as a file-open event, the
``tether-gui`` start script included; the handler drops these (#2194).

The mouse wheel changes a value only in a control that has keyboard focus (#1943).
[`install_wheel_guard`][], which [`create_shell`][] installs before the shell is built, gives
the wheel over an unfocused combo box, spin box or slider to the area that scrolls around it.
Over an image inside a scrolling page (the frame view of the Import dock, the movie viewer of
the extraction page) the wheel scrolls the page and Ctrl+wheel zooms the image; an image that
is not inside a scrolling page, such as the Curate movie dock, keeps its zoom on the wheel.

Once the shell exists, [`create_shell`][] installs the opt-in update notice
([`tether.gui.update_notice`][], #248). It asks its first-run question, or starts one
check on a background thread when the user allowed it, after the event loop starts; it
makes no network request without that stored consent.
"""

from __future__ import annotations

import argparse
import os
import sys
from collections.abc import Sequence
from typing import TYPE_CHECKING, Any

from tether import __version__
from tether.gui.env_path import put_env_folders_first

if TYPE_CHECKING:  # pragma: no cover - typing only
    from tether.gui.shell import TetherShell

__all__ = [
    "WHEEL_ZOOM_HINT",
    "build_parser",
    "create_shell",
    "install_file_open_handler",
    "install_layout_guard",
    "install_wheel_guard",
    "main",
    "make_application",
]

_ORGANIZATION = "MondragonLab"

FILE_OPEN_RETRY_MS = 200
"""How often a file-open request that waits for a dialog to close looks again, in ms."""

_ZOOM_KEY = "Command" if sys.platform == "darwin" else "Ctrl"

WHEEL_ZOOM_HINT = (
    f"The wheel scrolls the page. Hold {_ZOOM_KEY} and turn the wheel to zoom the image."
)
"""The hint shown once near an image inside a scrolling page, the first time the wheel is
turned over it without the zoom key (#1943). Qt reads the Command key of macOS as Ctrl."""

_HINT_SHOWN = "tetherWheelHintShown"
_GUARD_NAME = "tetherWheelGuard"
_HINT_MS = 6000
_LAYOUT_GUARD = "tetherLayoutGuard"


def build_parser() -> argparse.ArgumentParser:
    """Construct the ``tether-gui`` argument parser."""
    parser = argparse.ArgumentParser(
        prog="tether-gui",
        description="Tether - a single-molecule FRET desktop suite (graphical shell).",
    )
    parser.add_argument(
        "--version",
        action="version",
        version=f"tether {__version__}",
        help="show the git-derived Tether version and exit",
    )
    parser.add_argument(
        "project",
        nargs="?",
        default=None,
        metavar="PROJECT.tether",
        help=(
            "optional .tether project to open on startup; omit to start empty and "
            "use File -> Open project..."
        ),
    )
    return parser


def _is_same_file(first: str, second: str) -> bool:
    """Whether two paths name one file, in any spelling; a missing file compares by its path.

    The file system decides for a file that exists: macOS can spell a letter with an accent in
    another Unicode form than the command line did.
    """
    try:
        return os.path.samefile(first, second)
    except OSError:
        return os.path.realpath(first) == os.path.realpath(second)


def install_file_open_handler(app: Any, *, filter_events: bool | None = None) -> Any:
    """Catch the file-open events of *app*; return the object that holds them.

    macOS sends a file-open event (``QEvent.FileOpen``) when the user opens a ``.tether``
    file that ``Tether.app`` declares, in place of a command-line argument. The returned
    object filters the events of *app* and keeps the path of each one until
    ``attach(open_project)`` is called. Then the newest waiting path goes to *open_project*
    (each open replaces the open project, so opening the older ones first would only open
    and close them), and from then on each new path goes to it as soon as the shell is idle.
    When the object is destroyed (it is given the shell window as its parent), the filter
    goes with it.

    At the start, macOS sends each command-line argument that is a file as a file-open event
    too (#2194). ``tether-gui`` is a script that Python runs, so its own path is one of them.
    An event for the start script (``sys.argv[0]``) is dropped at any time: the program never
    opens itself as a project. A caller that opens a project from the command line gives its
    path to ``set_named_project(path)``; an event for that file is dropped until the event loop
    runs after ``attach``. After that, it opens like any other file.

    The shell is not idle while a modal dialog, a popup menu or any other nested event loop
    runs: macOS delivers the event inside that loop, and the code that opened the dialog
    continues on the open project after the dialog returns (the tMAVEN reconciliation
    dialog, for one, applies the changes it showed). Then the path waits, and the object
    looks again every `FILE_OPEN_RETRY_MS` milliseconds until the loop has ended.

    The filter is installed on *app* only on macOS (#1202). An event filter on the
    application sees every event of every object in the process, and only macOS sends a
    file-open event; Windows and Linux give the project as the command-line argument. Off
    macOS the object is still returned, and ``attach`` still works, but it never receives a
    path. ``filter_events=None`` decides by the platform; ``True`` or ``False`` decides it
    explicitly, which is how the headless tests send a file-open event on Linux.
    """
    from PySide6 import QtCore, QtWidgets

    def busy() -> bool:
        return (
            QtWidgets.QApplication.activeModalWidget() is not None
            or QtWidgets.QApplication.activePopupWidget() is not None
            or QtCore.QThread.currentThread().loopLevel() > 1
        )

    class _FileOpenHandler(QtCore.QObject):
        def __init__(self) -> None:
            super().__init__()
            self.pending: list[str] = []
            self._open: Any = None
            self._retry = QtCore.QTimer(self)
            self._retry.setInterval(FILE_OPEN_RETRY_MS)
            self._retry.timeout.connect(self._flush)
            self._script = sys.argv[0] if sys.argv else ""
            self._named = ""
            self._started = QtCore.QTimer(self)
            self._started.setSingleShot(True)
            self._started.timeout.connect(self._forget_named)

        def set_named_project(self, path: str) -> None:
            # Absolute now, so that a later change of the working folder does not matter.
            self._named = os.path.abspath(path)

        def attach(self, open_project: Any) -> None:
            self._open = open_project
            self._started.start(0)
            self._flush()

        def _forget_named(self) -> None:
            self._named = ""

        def _is_own_argument(self, path: str) -> bool:
            own = (self._script, self._named)
            return any(name and _is_same_file(path, name) for name in own)

        def _flush(self) -> None:
            if self._open is None or not self.pending:
                self._retry.stop()
                return
            if busy():
                self._retry.start()
                return
            self._retry.stop()
            pending, self.pending = self.pending, []
            self._open(pending[-1])

        def eventFilter(self, watched: Any, event: Any) -> bool:  # noqa: N802 - Qt API
            if event.type() != QtCore.QEvent.Type.FileOpen:
                return False
            path = event.file() or event.url().toLocalFile()
            if not path:
                return False
            if self._is_own_argument(path):
                return True
            self.pending.append(path)
            self._flush()
            return True

    handler = _FileOpenHandler()
    if filter_events is None:
        filter_events = sys.platform == "darwin"
    if filter_events:
        app.installEventFilter(handler)
    return handler


def install_wheel_guard(app: Any) -> Any:
    """Install the one application-wide wheel filter on *app*; return the filter (#1943).

    **A wheel event over a combo box, a spin box or a slider that does not have keyboard
    focus** does not change its value. The filter gives the event to the nearest area around
    the control that can scroll in that direction, or drops it when none can. A control that
    has focus (after a click or Tab) keeps the wheel. The wheel no longer gives such a control
    focus either: its focus policy loses the wheel, so a click or Tab still focuses it. Scroll
    bars are not guarded.

    **A combo box gets the same focus policy on macOS.** There Qt gives it ``TabFocus`` alone,
    and with the default keyboard setting of a Mac, Tab passes over such a control (#2449).
    With ``StrongFocus``, Tab stops at it, as on Linux and Windows.

    **Tab also stops at the tool buttons and the rows of tabs on macOS** (#2512). Qt gives them
    ``TabFocus`` alone on every system, so that a click leaves the focus where it was and the
    curation keys still act (#1937). With the default keyboard setting of a Mac, Tab passes over
    them too. The filter gives them ``StrongFocus`` only while a press of Tab or Shift+Tab looks
    for its next control. Where Tab stops at all controls, the filter leaves the press alone.

    **Over an image inside a scrolling page**, the wheel scrolls the page and Ctrl+wheel
    zooms the image; [`WHEEL_ZOOM_HINT`][] says so once, near the image, the first time the
    wheel is turned there without Ctrl. An image is a ``pyqtgraph`` view that shows an
    ``ImageItem`` (the frame view of the Import dock) or an OpenGL canvas (the napari movie
    viewer of the extraction page); a scrolling page is any scroll area around it. The zoom
    gets the event without the Ctrl modifier, because napari ignores a wheel with a modifier
    for its zoom and steps the frames on Ctrl+wheel. The ``pyqtgraph`` trace plots show no
    image and are not changed, and an image outside a scroll area (the Curate movie dock)
    keeps its zoom on the plain wheel.

    An event filter on the application sees every event of every object in the process
    (#1202), so the filter reads only the type of each event, and does more only for a wheel
    event, a key press or a widget's first polish. It is installed once, before the widgets are
    built: the filter is a child of *app*, and a second call returns it rather than adding a
    second one, so each event still costs one filter however many shells a process builds.
    """
    from PySide6 import QtCore, QtGui, QtWidgets
    from PySide6.QtOpenGLWidgets import QOpenGLWidget
    from shiboken6 import isValid

    wheel_type = QtCore.QEvent.Type.Wheel
    polish_type = QtCore.QEvent.Type.Polish
    key_type = QtCore.QEvent.Type.KeyPress
    leaving_type = QtCore.QEvent.Type.FocusAboutToChange
    ctrl = QtCore.Qt.KeyboardModifier.ControlModifier
    alt = QtCore.Qt.KeyboardModifier.AltModifier
    tab_keys = (QtCore.Qt.Key.Key_Tab, QtCore.Qt.Key.Key_Backtab)
    all_controls = QtCore.Qt.TabFocusBehavior.TabFocusAllControls
    focus = QtCore.Qt.FocusPolicy
    guarded = (QtWidgets.QComboBox, QtWidgets.QAbstractSpinBox, QtWidgets.QAbstractSlider)

    def is_guarded(widget: Any) -> bool:
        return isinstance(widget, guarded) and not isinstance(widget, QtWidgets.QScrollBar)

    def moves_focus(event: Any) -> bool:
        """Whether Qt looks for the next control on this key press, and passes over some."""
        return (
            event.key() in tab_keys
            and not event.modifiers() & (ctrl | alt)
            and app.styleHints().tabFocusBehavior() != all_controls
        )

    def copy(event: Any, target: Any, modifiers: Any) -> Any:
        return QtGui.QWheelEvent(
            QtCore.QPointF(target.mapFromGlobal(event.globalPosition())),
            event.globalPosition(),
            event.pixelDelta(),
            event.angleDelta(),
            event.buttons(),
            modifiers,
            event.phase(),
            event.inverted(),
            event.source(),
            event.pointingDevice(),
        )

    def scroll_areas(widget: Any) -> list[Any]:
        """Return the areas around *widget* that scroll, nearest first; not graphics views."""
        areas = []
        parent = widget.parentWidget()
        while parent is not None:
            if isinstance(parent, QtWidgets.QAbstractScrollArea) and not isinstance(
                parent, QtWidgets.QGraphicsView
            ):
                areas.append(parent)
            if parent.isWindow():
                break
            parent = parent.parentWidget()
        return areas

    def image_view(widget: Any) -> Any:
        """Return the image view *widget* takes the wheel for, or ``None``."""
        import pyqtgraph as pg

        view = widget.parentWidget()
        if isinstance(view, QtWidgets.QGraphicsView) and widget is view.viewport():
            if any(isinstance(item, pg.ImageItem) for item in view.items()):
                return view
            return None
        if isinstance(widget, QOpenGLWidget):
            return widget
        return None

    class _WheelGuard(QtCore.QObject):
        def __init__(self, parent: Any) -> None:
            super().__init__(parent)
            self._resending = False
            self._tab_stops: list[Any] = []  # the controls that have StrongFocus for a moment

        def eventFilter(self, watched: Any, event: Any) -> bool:  # noqa: N802 - Qt API
            kind = event.type()
            if kind == polish_type:
                if is_guarded(watched):
                    policy = watched.focusPolicy()
                    if policy == focus.WheelFocus or (
                        policy == focus.TabFocus and isinstance(watched, QtWidgets.QComboBox)
                    ):
                        watched.setFocusPolicy(focus.StrongFocus)
                return False
            if kind == key_type:
                if self._tab_stops or not isinstance(watched, QtWidgets.QWidget):
                    return False
                return moves_focus(event) and self._tab(watched, event)
            if kind == leaving_type:
                self._end_tab()  # Qt has chosen the next control
                return False
            if kind != wheel_type or self._resending or not isinstance(watched, QtWidgets.QWidget):
                return False
            if is_guarded(watched):
                if watched.hasFocus():
                    return False
                self._to_page(watched, event)
                return True
            view = image_view(watched)
            if view is None:
                return False
            areas = scroll_areas(view)
            if not areas:
                return False  # not inside a scrolling page: the image keeps its zoom
            if event.modifiers() & ctrl:
                return self._zoom(watched, event)
            self._to_page(view, event, areas)
            self._hint(view)
            return True

        def _tab(self, watched: Any, event: Any) -> bool:
            """Handle a press of Tab with the tool buttons and the rows of tabs as stops."""
            for kind in (QtWidgets.QToolButton, QtWidgets.QTabBar):
                for control in watched.window().findChildren(kind):
                    if control.focusPolicy() == focus.TabFocus:
                        control.setFocusPolicy(focus.StrongFocus)
                        self._tab_stops.append(control)
            if not self._tab_stops:
                return False
            try:
                QtWidgets.QApplication.sendEvent(watched, event)
            finally:
                self._end_tab()
            event.accept()  # the parents of *watched* have had it, so Qt gives it to none again
            return True

        def _end_tab(self) -> None:
            """Take the click focus back from the controls that got it for a press of Tab."""
            controls, self._tab_stops = self._tab_stops, []
            for control in controls:
                if isValid(control) and control.focusPolicy() == focus.StrongFocus:
                    control.setFocusPolicy(focus.TabFocus)

        def _to_page(self, widget: Any, event: Any, areas: list[Any] | None = None) -> None:
            """Give *event* to the nearest area around *widget* that scrolls with it."""
            event.accept()
            for area in scroll_areas(widget) if areas is None else areas:
                target = area.viewport()
                forwarded = copy(event, target, event.modifiers())
                forwarded.ignore()
                self._resending = True
                try:
                    QtWidgets.QApplication.sendEvent(target, forwarded)
                finally:
                    self._resending = False
                if forwarded.isAccepted():
                    return

        def _zoom(self, widget: Any, event: Any) -> bool:
            """Give Ctrl+wheel to the image without the modifier, so the image zooms."""
            forwarded = copy(event, widget, event.modifiers() & ~ctrl)
            self._resending = True
            try:
                QtWidgets.QApplication.sendEvent(widget, forwarded)
            finally:
                self._resending = False
            event.setAccepted(forwarded.isAccepted())
            return True

        @staticmethod
        def _hint(view: Any) -> None:
            if view.property(_HINT_SHOWN):
                return
            view.setProperty(_HINT_SHOWN, True)
            QtWidgets.QToolTip.showText(
                view.mapToGlobal(QtCore.QPoint(12, 12)),
                WHEEL_ZOOM_HINT,
                view,
                view.rect(),
                _HINT_MS,
            )

    existing = app.findChild(QtCore.QObject, _GUARD_NAME)
    if existing is not None:
        return existing
    guard = _WheelGuard(app)
    guard.setObjectName(_GUARD_NAME)
    app.installEventFilter(guard)
    return guard


def install_layout_guard() -> None:
    """Keep the garbage collector from freeing a layout that Qt still uses (#2483).

    When the collector clears the Python object of a layout or of a layout item, PySide6
    6.11.1 deletes the C++ object too, also where a widget or a layout still points at it. Qt
    does not notice, because ``QSpacerItem`` and ``QGraphicsLayout`` are no ``QObject``. The
    next part of that widget that is deleted then reads freed memory, and Tether ends with a
    segmentation fault. It happens only when the collector comes to the layout before its
    owner, so it comes and goes. Each plot of pyqtgraph has one object of each kind.

    This gives the ``QtWidgets`` of ``pyqtgraph.Qt`` two subclasses that the collector cannot
    catch so. pyqtgraph and Tether make theirs from there. ``PySide6.QtWidgets`` is unchanged.

    * **The spacer** is held by one more reference for as long as the C++ spacer lives, and the
      collector clears only what nothing else refers to.
    * **The grid layout of a graphics widget** refers to the items in it, so a reference to it
      would keep each closed plot. Python calls every ``__del__`` of its garbage before it
      clears any of it, so there the widget lets go of its layout while both are whole.

    Call it before the first plot is made. A second call changes nothing.
    """
    from pyqtgraph.Qt import QtWidgets
    from shiboken6 import isValid

    if getattr(QtWidgets, _LAYOUT_GUARD, False):
        return
    held: list[Any] = []

    class QSpacerItem(QtWidgets.QSpacerItem):
        def __init__(self, *args: Any, **kwargs: Any) -> None:
            super().__init__(*args, **kwargs)
            held[:] = [spacer for spacer in held if isValid(spacer)]
            held.append(self)

    class QGraphicsGridLayout(QtWidgets.QGraphicsGridLayout):
        def __del__(self) -> None:
            if not isValid(self):  # Qt has deleted it with its widget
                return
            owner, widget = self.parentLayoutItem(), QtWidgets.QGraphicsWidget
            # pyqtgraph keeps the layout as an attribute with the name of the method of Qt.
            if isinstance(owner, widget) and widget.layout(owner) is self:
                owner.setLayout(None)

    QtWidgets.QSpacerItem = QSpacerItem
    QtWidgets.QGraphicsGridLayout = QGraphicsGridLayout
    setattr(QtWidgets, _LAYOUT_GUARD, True)


def make_application() -> Any:
    """Return the ``QApplication`` of this process; make it, with shared OpenGL contexts, if new.

    Qt destroys the OpenGL context of the movie canvas when its dock leaves the main window,
    and vispy, which napari draws with, goes on using what it made in that context. On macOS
    this ended the process (#2426). With ``AA_ShareOpenGLContexts``, the canvas keeps one
    context in every window. Qt reads the attribute only while it makes the application, so
    each start of Tether that makes one calls this function.
    """
    from PySide6 import QtCore, QtWidgets

    app = QtWidgets.QApplication.instance()
    if app is None:
        share = QtCore.Qt.ApplicationAttribute.AA_ShareOpenGLContexts
        QtCore.QCoreApplication.setAttribute(share)
        app = QtWidgets.QApplication([])
    return app


def create_shell(
    argv: Sequence[str] | None = None,
    *,
    splash: bool | None = None,
    file_open_events: bool | None = None,
) -> tuple[Any, TetherShell]:
    """Build the ``QApplication`` and shell **without** entering the event loop.

    Split out from [`main`][] so the startup path is exercisable headlessly: a test
    can assert that a named project is opened, or that a bad path leaves a usable empty
    shell, without blocking on ``app.exec()``.

    Reuses an existing ``QApplication`` when one is already running (``qtbot`` provides
    one under test), since Qt permits only a single instance per process
    ([`make_application`][]).

    A project that fails to open is reported on the status bar by
    [`load_project`][tether.gui.shell.TetherShell.load_project] and leaves the shell empty
    rather than raising — starting the application must not be fatal just because the
    path on the command line was wrong.

    The arguments are parsed first, so ``--version`` and ``--help`` exit before any Qt
    import and before any window. Then the application identity — the Tether icon, the
    Windows AppUserModelID and the Linux desktop file name (issue #673,
    [`tether.gui.identity`][]) — is set, before the splash: Windows reads the identity
    only before the first window, and the splash is a window. Then the startup splash
    shows, before the import of [`tether.gui.shell`][], which is the slow part; it
    closes when the shell window is shown, or before the error propagates when the start
    fails. ``splash=None`` shows it unless the Qt platform is headless; ``True`` or
    ``False`` decides it explicitly. Before the shell is built, the trace colors stored
    by **View → Trace colors** ([`tether.gui.app_settings`][]) and the theme stored by
    **View → Theme** ([`tether.gui.preferences`][]) are applied, so each choice survives a
    restart (#636, #1923).

    A file-open event (macOS, [`install_file_open_handler`][]) is caught from the moment the
    ``QApplication`` exists. It opens its project after the shell is built, and after the
    project on the command line, so the project the user opened last is the one shown. The
    events that macOS makes from the command line itself, for the start script and for that
    project, are dropped (#2194).
    ``file_open_events`` is passed to that function as ``filter_events``: ``None``, the
    default, catches the events on macOS only.

    The shell remembers the session in the per-user preferences file
    ([`preferences_path`][tether.gui.preferences.preferences_path], #628): recent projects,
    the molecule selected at close, the layout, the curator name, whether accept and reject
    show the next trace, and the detail level (**Edit → Preferences…**, #1923). With no
    project on the command line and no file-open event waiting, the newest recent project opens
    again in the section of its next step, unless **File → Reopen last project at start** is
    off ([`reopen_last_project`][tether.gui.shell.TetherShell.reopen_last_project], #1159).
    Last, the update notice is installed
    ([`tether.gui.update_notice.install_update_notice`][]); its start is queued for the event
    loop.
    """
    args = build_parser().parse_args(argv)

    from tether.gui import splash as startup
    from tether.gui.identity import APPLICATION_NAME, apply_application_identity

    # It imports PySide6 directly, not pyqtgraph.Qt: importing pyqtgraph loads NumPy, and the
    # splash must be on the screen before that. pyqtgraph then picks the same binding.
    app = make_application()
    app.setApplicationName(APPLICATION_NAME)
    app.setApplicationDisplayName(APPLICATION_NAME)
    app.setOrganizationName(_ORGANIZATION)
    app.setApplicationVersion(__version__)
    apply_application_identity(app)
    file_open = install_file_open_handler(app, filter_events=file_open_events)
    if args.project is not None:
        file_open.set_named_project(args.project)
    install_wheel_guard(app)

    wanted = not startup.is_headless(app) if splash is None else splash
    screen = startup.open_splash(app) if wanted else None
    try:
        from tether.gui import app_settings, theme
        from tether.gui.curation import default_keymap_path
        from tether.gui.messages import Level
        from tether.gui.preferences import preferences_path, theme_mode
        from tether.gui.shell import TetherShell

        # The stored View -> Trace colors choice (#636, ADR-0123); unset is the default.
        theme.set_trace_palette(app_settings.stored_trace_colors() or theme.DEFAULT_TRACE_PALETTE)
        # The stored View -> Theme choice (#1923); unset follows the operating system.
        theme.set_mode(theme_mode(preferences_path()) or "system")

        # The application remembers the session on this computer (#628, ADR-0122), and
        # starts with the keyboard shortcuts the user saved (#635).
        shell = TetherShell(
            preferences_file=preferences_path(),
            keymap_file=default_keymap_path(),
            first_use_hints=True,
        )
        if args.project is not None:
            shell.load_project(args.project)
        elif not file_open.pending:
            # No project named, and none waits from the file manager: the last one, in the
            # section of its next step (#1159). A waiting file-open request opens in its
            # place below, so the last project is not opened and closed first.
            shell.reopen_last_project()
        # The opt-in update notice (#248): the first-run question, or one check on a
        # background thread once the user allowed it. Queued for the event loop, so it
        # never delays the window, and it makes no request without the stored consent.
        # The Install update action (#1379) needs this copy's install folder and bundled
        # verifier; outside an installed copy there is none, and the notice keeps the link.
        from tether.gui.update_notice import install_update_notice
        from tether.services.updater import update_site

        site = update_site()
        install_update_notice(
            shell.window,
            help_menu=shell.help_menu,
            install_prefix=site.install_prefix,
            gh=site.gh,
            quit_app=shell.quit,
        )
    except BaseException:
        app.removeEventFilter(file_open)
        if screen is not None:
            screen.abort()
        raise
    file_open.setParent(shell.window)
    file_open.attach(shell.load_project)
    # A startup project can replace the keymap warning before the window is visible.
    keymap_error = shell.keymap_error
    message = shell.messages.latest
    if keymap_error is not None and message is not None and message.text != keymap_error:
        level = Level.ERROR if message.level is Level.ERROR else Level.WARNING
        shell.messages.post(f"{keymap_error} {message.text}", level)
    if screen is not None:
        screen.close_when_shown(shell.window)
    return app, shell


def main(argv: Sequence[str] | None = None) -> int:
    """Open the Tether shell and run until the window closes.

    First, on Windows, it puts the env's own DLL folders at the front of ``PATH``
    ([`tether.gui.env_path.put_env_folders_first`][], issue #579), before PySide6 or
    NumPy loads. That is the step ``launchers\\tether-gui.bat`` used to be needed for (issue
    #553), so the Start Menu shortcut can start the console-less ``tether-gui.exe``
    directly and no console window flashes (ADR-0076).

    Returns the Qt exit status, so ``tether-gui`` propagates a non-zero code the way a
    console entry point is expected to.
    """
    put_env_folders_first()
    app, shell = create_shell(argv)
    shell.show()
    return int(app.exec())


if __name__ == "__main__":  # pragma: no cover - module execution entry
    raise SystemExit(main())
