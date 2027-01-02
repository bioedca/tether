# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""The desktop application remembers the session on this computer (#628, ADR-0122).

These ``@pytest.mark.gui`` tests run headless on the pytest-qt ``QApplication``, with the
preferences file in a temporary folder. Each acceptance criterion of #628 is a test here:
File → Open recent, the molecule selected at close, the layout and **View → Reset layout**,
the curator name in new labels, and nothing written into the project file. A "next launch" is
a second shell over the same preferences file.
"""

from __future__ import annotations

import hashlib
import importlib.util
from pathlib import Path

import numpy as np
import pytest

pytest.importorskip("h5py")

from tether.gui import screens  # noqa: E402

_HAS_QT = all(importlib.util.find_spec(m) is not None for m in ("pyqtgraph", "PySide6"))
pytestmark = [
    pytest.mark.gui,
    pytest.mark.skipif(not _HAS_QT, reason="pyqtgraph/PySide6 not installed"),
]


@pytest.fixture
def prefs(tmp_path: Path) -> Path:
    return tmp_path / "user" / "preferences.json"


@pytest.fixture
def launch(qapp, qtbot, prefs):
    """Start a shell over ``prefs``; every shell started is closed at the end."""
    from tether.gui.shell import TetherShell

    shells: list[TetherShell] = []

    def _launch(preferences_file: Path | None = prefs) -> TetherShell:
        shell = TetherShell(preferences_file=preferences_file)
        qtbot.addWidget(shell.window)
        shells.append(shell)
        return shell

    yield _launch
    for shell in shells:
        shell.close()


def _store(tmp_path: Path, *, n: int = 4, name: str = "session.tether") -> Path:
    from _analysis_store import build_store_with_channels

    rng = np.random.default_rng(7)
    donor = rng.uniform(400.0, 800.0, size=(n, 10))
    acceptor = rng.uniform(200.0, 600.0, size=(n, 10))
    project, _keys = build_store_with_channels(tmp_path, donor, acceptor, name=name)
    return Path(project.path)


def _digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _recent_entries(shell) -> list[tuple[str, bool, str]]:
    shell.recent_menu.aboutToShow.emit()
    return [
        (action.text(), action.isEnabled(), action.data() or "")
        for action in shell.recent_menu.actions()
    ]


# --- File -> Open recent ------------------------------------------------------------------


def test_a_project_opened_once_is_in_open_recent_on_the_next_launch(launch, tmp_path) -> None:
    path = _store(tmp_path)
    first = launch()
    assert first.load_project(path) is not None
    first.close()

    second = launch()
    entries = _recent_entries(second)
    assert entries[0] == (path.name, True, str(path))
    # Choosing it opens it.
    second.recent_menu.actions()[0].trigger()
    assert second.project_path == path
    assert second.molecule_list.count() == 4


def test_open_recent_sits_between_open_and_close_in_the_file_menu(launch) -> None:
    shell = launch()
    actions = shell.file_menu.actions()
    menus = [a.menu() for a in actions]
    index = menus.index(shell.recent_menu)
    assert actions[index - 1].text() == "&Open project…"
    assert actions[index + 1].text() == "&Close project"


def test_a_project_whose_file_is_missing_shows_disabled_with_its_path(
    launch, prefs, tmp_path
) -> None:
    from tether.gui import preferences

    gone = tmp_path / "gone.tether"
    preferences.add_recent_project(gone, prefs)
    shell = launch()
    assert _recent_entries(shell) == [(f"{gone} (missing)", False, str(gone))]


def test_an_empty_list_says_so(launch) -> None:
    shell = launch()
    assert _recent_entries(shell) == [("No recent projects", False, "")]


# --- resume ---------------------------------------------------------------------------------


def test_reopening_a_project_selects_the_molecule_selected_at_close(launch, tmp_path) -> None:
    path = _store(tmp_path)
    first = launch()
    first.load_project(path)
    first.molecule_list.setCurrentRow(2)
    first.close()

    second = launch()
    second.load_project(path)
    assert second.molecule_list.currentRow() == 2
    # Close project and open it again in the same window: the same molecule.
    second.molecule_list.setCurrentRow(3)
    assert second.close_project()
    second.load_project(path)
    assert second.molecule_list.currentRow() == 3


def test_opening_another_project_keeps_the_position_of_the_one_replaced(launch, tmp_path) -> None:
    a = _store(tmp_path, name="a.tether")
    b = _store(tmp_path, name="b.tether")
    shell = launch()
    shell.load_project(a)
    shell.molecule_list.setCurrentRow(1)
    shell.load_project(b)
    assert shell.molecule_list.currentRow() == 0
    shell.load_project(a)
    assert shell.molecule_list.currentRow() == 1


def test_a_project_never_closed_here_opens_at_its_first_molecule(launch, tmp_path) -> None:
    shell = launch()
    shell.load_project(_store(tmp_path))
    assert shell.molecule_list.currentRow() == 0


# --- layout ---------------------------------------------------------------------------------


def test_the_layout_is_restored_and_reset_layout_returns_the_default(
    launch, prefs, tmp_path, qapp
) -> None:
    from pyqtgraph.Qt import QtCore, QtWidgets

    from tether.gui import preferences

    left = QtCore.Qt.DockWidgetArea.LeftDockWidgetArea
    right = QtCore.Qt.DockWidgetArea.RightDockWidgetArea

    first = launch()
    first.show()
    _settle(qapp)
    # The size a fresh launch shows, not the placeholder of a window never shown.
    default_size = first.window.size()
    assert first.window.dockWidgetArea(first.browser_dock) == left
    first.window.addDockWidget(right, first.browser_dock)
    # restoreGeometry shrinks a window that does not fit the screen with its frame, its
    # title bar and 2 px, so the new size must fit. The offscreen screen of CI is 800 px.
    title = first.window.style().pixelMetric(
        QtWidgets.QStyle.PixelMetric.PM_TitleBarHeight, None, first.window
    )
    frame = first.window.frameGeometry().size() - first.window.size()
    room = (
        screens.screen_of(first.window).availableGeometry().size()
        - frame
        - QtCore.QSize(3, 3 + title)
    )
    width = min(default_size.width() + 120, room.width())
    if width <= default_size.width():
        # The default window may already fill that screen, its docks widened (#1933).
        width = max(first.window.minimumSizeHint().width(), default_size.width() - 40)
    height = min(default_size.height() + 80, room.height())
    if height <= default_size.height():
        # The default window is as high as the start page needs on that screen (#1930).
        height = max(first.window.minimumSizeHint().height(), default_size.height() - 40)
    assert width != default_size.width() and height != default_size.height()
    first.window.resize(width, height)
    wanted = first.window.size()
    first.close()

    second = launch()
    second.show()
    assert second.window.dockWidgetArea(second.browser_dock) == right
    assert second.window.size() == wanted
    # No project is open, so the Browser is hidden in its place (#1931).
    assert second.browser_dock.isHidden()

    second.reset_layout_action.trigger()
    assert second.window.dockWidgetArea(second.browser_dock) == left
    assert second.window.size() == default_size
    assert second.browser_dock.isHidden()
    assert preferences.stored_layout(prefs) is None


@pytest.fixture
def screen_size(monkeypatch):
    """Give the shell a screen of a stated size: the offscreen one is 800 px square."""
    from pyqtgraph.Qt import QtCore

    from tether.gui.shell import TetherShell

    def _set(width: int, height: int) -> None:
        size = QtCore.QSize(width, height)
        monkeypatch.setattr(TetherShell, "_available_size", lambda _self: size)

    return _set


def _first_width(shell, screen_width: int) -> int:
    """The width of a first start: 80 % of the screen, at most the cap, and as much more as the
    section bar and the docks of Curate need, as far as the screen allows (#1930, #2144)."""
    from tether.gui.screens import FRAME_ROOM
    from tether.gui.shell import _FIRST_SIZE_CAP

    share = min(int(0.8 * screen_width), _FIRST_SIZE_CAP[0])
    need = max(share, shell.section_bar.sizeHint().width(), shell._curate_need)
    return max(min(need, screen_width - FRAME_ROOM[0]), shell.window.minimumSizeHint().width())


@pytest.mark.parametrize("screen", [(1280, 720), (1920, 1040), (3840, 2120)])
def test_the_first_window_is_sized_from_the_screen(launch, qapp, screen_size, screen) -> None:
    from tether.gui.shell import _FIRST_SIZE_CAP

    assert _FIRST_SIZE_CAP == (1600, 1000)
    screen_size(*screen)
    shell = launch()
    shell.show()
    _settle(qapp)
    assert shell.window.width() == _first_width(shell, screen[0])
    assert shell.window.height() >= int(min(0.8 * screen[1], _FIRST_SIZE_CAP[1]))
    assert shell.window.height() <= max(screen[1], shell.window.minimumSizeHint().height())
    # Every section button shows whole, none in the overflow menu of the bar.
    bar = shell.section_bar
    for spec in shell.sections.visible_sections():
        button = bar.widgetForAction(shell.section_actions[spec.id])
        assert button.isVisible(), spec.id
        assert button.width() >= button.sizeHint().width(), spec.id
        assert bar.rect().contains(button.geometry()), spec.id


def _curate_width(shell) -> int:
    """The width the window needs for the docks that Curate shows, read from the docks and not
    from the need the shell read at its start: those of each side whole, with the traces in
    half of the window (#2328)."""
    page = shell.window.centralWidget().geometry()
    docks = _shown_docks(shell)
    table = shell.molecule_list
    assert not table.verticalScrollBar().isVisible()
    # A whole row, the scroll bar of a longer list, and what the dock has around its rows.
    row = table.horizontalHeader().length() + table.verticalScrollBar().sizeHint().width()
    needs = {dock: _needed_width(shell, dock) for dock in docks}
    needs[shell.browser_dock] = row + shell.browser_dock.width() - table.viewport().width()
    needs[shell._ranker_dock] = shell._ranker_dock.sizeHint().width()
    left = [dock for dock in docks if dock.geometry().right() < page.left()]
    right = [dock for dock in docks if dock.geometry().left() > page.right()]
    assert shell.browser_dock in left and shell._ranker_dock in right
    assert len(left) + len(right) == len(docks)
    gaps = shell.window.width() - page.width() - left[0].width() - right[0].width()
    return 2 * (max(needs[dock] for dock in left) + max(needs[dock] for dock in right) + gaps)


def test_the_first_window_is_as_wide_as_the_shown_curate_docks_need(
    launch, tmp_path, qapp, screen_size
) -> None:
    """The need the shell reads at its start is of docks that do not show yet. The other width
    tests take that need as given, so a window 200 px too wide passed them (#2328)."""
    from pyqtgraph.Qt import QtWidgets

    screen_size(3840, 2120)
    shell = launch()
    shell.show()
    shell.load_project(_store(tmp_path))
    shell.set_section("curate")
    # Text that wraps needs no width of its own, but it asks for some: the Ranker names the
    # folder of the project, and the long one of a CI machine asked for 209 px more.
    for label in shell._ranker_dock.widget().findChildren(QtWidgets.QLabel):
        if label.wordWrap():
            label.clear()
    _settle(qapp)
    needed = _curate_width(shell)
    asked = {d.objectName(): (d.width(), d.sizeHint().width()) for d in _shown_docks(shell)}
    # The cap of #1930 holds where the docks need less.
    assert shell.window.width() >= 1600
    assert abs(shell.window.width() - max(1600, needed)) <= 4, (needed, asked)

    # On this screen 80 % is less than the docks need, and there is room for more.
    screen_size(needed + 250, 1040)
    first = launch(tmp_path / "second" / "preferences.json").window
    assert abs(first.width() - needed) <= 4, (needed, asked)


def test_reset_layout_sizes_the_window_for_the_screen_it_is_on_now(
    launch, qapp, screen_size
) -> None:
    screen_size(3840, 2120)
    shell = launch()
    shell.show()
    _settle(qapp)
    first = shell.window.width()
    assert first == _first_width(shell, 3840)
    # The window goes to a smaller screen, then back to the first one.
    screen_size(1280, 720)
    shell.reset_layout_action.trigger()
    assert shell.window.width() == _first_width(shell, 1280)
    screen_size(3840, 2120)
    shell.reset_layout_action.trigger()
    assert shell.window.width() == first


@pytest.fixture
def usable_area(monkeypatch):
    """A screen whose usable area starts below and right of its corner, as beside a taskbar."""
    from types import SimpleNamespace

    from pyqtgraph.Qt import QtCore

    area = QtCore.QRect(60, 57, 1920, 1023)
    screen = SimpleNamespace(availableGeometry=lambda: QtCore.QRect(area))
    monkeypatch.setattr(screens, "screen_of", lambda _window: screen)
    return area


def test_the_first_geometry_has_a_place_before_the_window_shows(launch, usable_area) -> None:
    """With no place given, Windows chose one, scaled the size for another screen and put the
    top of the window above the usable area (#2144)."""
    from pyqtgraph.Qt import QtCore

    window = launch().window
    assert not window.isVisible()
    assert window.testAttribute(QtCore.Qt.WidgetAttribute.WA_Moved)

    from tether.gui.screens import FRAME_ROOM

    frame = QtCore.QRect(window.pos(), window.size() + QtCore.QSize(*FRAME_ROOM))
    assert usable_area.contains(frame), (usable_area, frame)
    # In the middle, to a pixel.
    assert abs((frame.center() - usable_area.center()).x()) <= 1
    assert abs((frame.center() - usable_area.center()).y()) <= 1


def test_reset_layout_returns_the_window_to_its_first_place(launch, qapp, usable_area) -> None:
    window = (shell := launch()).window
    first = window.pos()
    shell.show()
    _settle(qapp)
    window.move(usable_area.left() + 200, usable_area.top() - 57)
    _settle(qapp)
    assert window.pos() != first
    shell.reset_layout_action.trigger()
    _settle(qapp)
    assert window.pos() == first


@pytest.fixture
def two_screens(monkeypatch, qapp):
    """Two screens side by side: ``large`` at scale 1 and ``small`` at 1.5, which a screen reports
    as 2. ``go_to`` has the desktop put a window on one of them, as Wayland tells it to Qt.

    The first window waits ten minutes for its screen, so that a slow computer does not end the
    wait before a test moves the window (#2556). ``real_wait`` gives it the wait of Tether."""
    from types import SimpleNamespace

    from pyqtgraph.Qt import QtCore, QtGui

    from tether.gui import shell as shell_module

    real_wait = shell_module._FIRST_SCREEN_MS
    monkeypatch.setattr(shell_module, "_FIRST_SCREEN_MS", 600_000)

    def _screen(area: tuple[int, int, int, int], scale: float) -> SimpleNamespace:
        return SimpleNamespace(
            availableGeometry=lambda: QtCore.QRect(*area), devicePixelRatio=lambda: scale
        )

    both = SimpleNamespace(
        large=_screen((0, 0, 1920, 1080), 1.0), small=_screen((1920, 0, 1366, 768), 2.0)
    )
    both.now = both.large
    monkeypatch.setattr(screens, "screen_of", lambda _window: both.now)

    def _go_to(window, screen) -> None:
        both.now = screen
        window.windowHandle().screenChanged.emit(QtGui.QGuiApplication.primaryScreen())
        _settle(qapp)

    both.go_to = _go_to
    both.real_wait = lambda: monkeypatch.setattr(shell_module, "_FIRST_SCREEN_MS", real_wait)
    return both


def _first_size_on(launch, two_screens, screen, folder: Path):
    """The size of a first start on ``screen``."""
    two_screens.now = screen
    size = launch(folder / "alone" / "preferences.json").window.size()
    two_screens.now = two_screens.large
    return size


@pytest.mark.parametrize("project", [False, True], ids=["no-project", "project"])
def test_the_first_window_gets_the_size_of_the_screen_it_shows_on(
    launch, tmp_path, qapp, two_screens, project
) -> None:
    """On Wayland the desktop chooses the screen, and Qt learns it after the window shows: the
    window kept the size for the other screen, higher than its own (#2290)."""
    wanted = _first_size_on(launch, two_screens, two_screens.small, tmp_path)
    shell = launch()
    first = shell.window.size()
    assert first.height() > 768 > wanted.height()
    if project:
        shell.load_project(_store(tmp_path))
        shell.set_section("curate")
    shell.show()
    _settle(qapp)
    assert shell.window.size() == first
    two_screens.go_to(shell.window, two_screens.small)
    assert shell.window.isVisible()
    assert shell.window.size() == wanted
    assert two_screens.small.availableGeometry().contains(shell.window.geometry())
    if project:
        # The docks fit the new size: the traces keep half of the window (#1954).
        assert 2 * shell.section_stack.width() >= shell.window.width()
    # Once: the window goes back and keeps its size.
    two_screens.go_to(shell.window, two_screens.large)
    assert shell.window.size() == wanted


def test_a_window_moved_to_another_screen_later_keeps_its_size(
    launch, qapp, qtbot, two_screens
) -> None:
    two_screens.real_wait()
    shell = launch()
    shell.show()
    _settle(qapp)
    first = shell.window.size()
    qtbot.waitUntil(lambda: not shell._first_screen_timer.isActive())
    two_screens.go_to(shell.window, two_screens.small)
    assert shell.window.size() == first


def test_a_window_that_the_desktop_gave_another_size_keeps_it(launch, qapp, two_screens) -> None:
    """A desktop that tiles its windows chooses their size as well (#2290)."""
    shell = launch()
    shell.show()
    _settle(qapp)
    shell.window.resize(1360, 740)
    assert shell._first_screen_timer.isActive()  # else any window would keep its size
    two_screens.go_to(shell.window, two_screens.small)
    assert (shell.window.width(), shell.window.height()) == (1360, 740)


def test_a_restored_window_keeps_its_size_on_another_screen(launch, qapp, two_screens) -> None:
    first = launch()
    first.show()
    _settle(qapp)
    # Smaller than the offscreen screen: restoreGeometry shrinks a window that fills it.
    first.window.resize(first.window.minimumSizeHint())
    stored = first.window.size()
    first.close()

    second = launch()
    second.show()
    _settle(qapp)
    assert second.window.size() == stored
    two_screens.go_to(second.window, two_screens.small)
    assert second.window.size() == stored


def test_a_first_window_wider_than_its_wayland_screen_gets_the_size_of_that_screen(
    launch, tmp_path, qapp, two_screens, monkeypatch
) -> None:
    """The window touched the screen beside its own, and Qt named that one. Only the scale that
    the desktop gave the window told the right one (#2290)."""
    from pyqtgraph.Qt import QtCore, QtGui, QtWidgets

    from tether.gui.shell import TetherShell

    wanted = _first_size_on(launch, two_screens, two_screens.small, tmp_path)
    scale = [1.0]
    monkeypatch.setattr(TetherShell, "_on_wayland", staticmethod(lambda: True))
    monkeypatch.setattr(QtWidgets.QMainWindow, "devicePixelRatioF", lambda _window: scale[0])
    monkeypatch.setattr(
        QtGui.QGuiApplication,
        "screens",
        staticmethod(lambda: [two_screens.large, two_screens.small]),
    )
    shell = launch()
    shell.show()
    _settle(qapp)
    first = shell.window.size()
    assert first.width() > two_screens.small.availableGeometry().width()
    scale[0] = 1.5
    qapp.sendEvent(shell.window, QtCore.QEvent(QtCore.QEvent.Type.DevicePixelRatioChange))
    _settle(qapp)
    assert two_screens.now is two_screens.large
    assert shell.window.isVisible()
    assert shell.window.size() == wanted != first

    # With QT_SCREEN_SCALE_FACTORS a screen can report 1.5 itself: the window is on that one.
    two_screens.large.devicePixelRatio = lambda: 1.5
    shell.reset_layout_action.trigger()
    assert shell.window.size() == first


@pytest.mark.parametrize("through", ["curate", "prepare", "analyze"])
@pytest.mark.parametrize("screen", [(1920, 1040), (1366, 728)])
def test_showing_the_curate_docks_keeps_the_window_width(
    launch, tmp_path, qapp, screen_size, screen, through
) -> None:
    """The fit of the docks widened the first window as a project opened (#2144)."""
    screen_size(*screen)
    shell = launch()
    shell.show()
    _settle(qapp)
    first = shell.window.width()
    shell.set_section(through)
    shell.load_project(_store(tmp_path))
    _settle(qapp)
    shell.set_section("curate")
    _settle(qapp)
    assert {"curate-browser", "curate-ranker"} <= {d.objectName() for d in _shown_docks(shell)}
    assert shell.window.width() == first


def test_the_docks_do_not_widen_a_window_the_user_made_narrower(
    launch, tmp_path, qapp, screen_size
) -> None:
    screen_size(1920, 1040)
    shell = launch()
    shell.show()
    _settle(qapp)
    # Narrower than the docks ask for, and wider than the least they take.
    width = int(0.85 * shell.window.width())
    shell.window.resize(width, shell.window.height())
    shell.load_project(_store(tmp_path))
    _settle(qapp)
    assert shell.window.minimumSizeHint().width() < width
    assert shell.window.width() == width
    assert 2 * shell.section_stack.width() >= width


#: Why a project is read-only, with the long path and computer name of a live check (#2144).
_LOCK_REASON = (
    "write lock unavailable: /private/tmp/user-501/s/622935351474/scratchpad/tmp.XGq1/"
    "m.tether.lock is locked: held by curator@dhcp-10-0-0-130.wireless.university.example.private "
    "(pid 38925, acquired 2026-12-24T13:48:46.115651+00:00); a running Tether process on this "
    "computer holds it (pid 38925); close that window to write here"
)


def _cut_labels(dock) -> list[str]:
    """The wrapped texts of ``dock`` that get less height than they need."""
    from pyqtgraph.Qt import QtWidgets

    return [
        label.text()
        for label in dock.findChildren(QtWidgets.QLabel)
        if label.isVisible()
        and label.wordWrap()
        and label.text()
        and label.height() < label.heightForWidth(label.width())
    ]


def _open_ranked(shell, path, qtbot, qapp) -> None:
    assert shell.load_project(path) is not None
    qtbot.waitUntil(lambda: not shell.ranker_busy, timeout=20000)
    _settle(qapp)


@pytest.mark.parametrize("screen", [(1920, 1040), (1366, 728)])
def test_a_read_only_window_keeps_its_width_and_shows_its_reason_whole(
    launch, qtbot, tmp_path, qapp, screen_size, monkeypatch, screen
) -> None:
    """The names of the user and the computer that hold the lock were one long word, which held
    the docks wide: the window grew, or the list and the banner were cut (#2144)."""
    from test_services_ranking import ranked_store
    from tether.gui.shell import TetherShell

    screen_size(*screen)
    path = ranked_store(tmp_path)[0].path
    writable = launch()
    writable.show()
    _open_ranked(writable, path, qtbot, qapp)

    set_reason = TetherShell._set_read_only_reason
    monkeypatch.setattr(
        TetherShell,
        "_set_read_only_reason",
        lambda shell, reason: set_reason(shell, reason and _LOCK_REASON),
    )
    second = launch(tmp_path / "second" / "preferences.json")
    second.show()
    _settle(qapp)
    first = second.window.width()
    _open_ranked(second, path, qtbot, qapp)
    assert second.read_only_banner.text() == f"Read-only project: {_LOCK_REASON}"
    assert second.window.width() == first
    assert second.browser_dock.width() == writable.browser_dock.width()
    if screen[0] == 1920:
        # The lower screen has no height for all of it, and there the Browser scrolls (#2332).
        assert second.browser_dock.widget().verticalScrollBar().maximum() == 0
        assert _cut_labels(second.browser_dock) == []
        table = second.molecule_list
        assert table.viewport().height() >= 3 * table.verticalHeader().defaultSectionSize()


def _browser_controls(shell) -> list:
    """The controls of the Browser that show and that can be used now."""
    from pyqtgraph.Qt import QtWidgets

    kinds = (QtWidgets.QAbstractButton, QtWidgets.QComboBox, QtWidgets.QLineEdit)
    content = shell.browser_dock.widget().widget()
    controls = [w for w in content.findChildren(QtWidgets.QWidget) if isinstance(w, kinds)]
    # The corner button of the table is a part of Qt's own.
    controls = [w for w in controls if not shell.molecule_list.isAncestorOf(w)]
    return [w for w in (*controls, shell.molecule_list) if w.isVisible() and w.isEnabled()]


def _whole(widget) -> bool:
    """Whether all of ``widget`` is in sight in the areas that scroll it."""
    return widget.visibleRegion().boundingRect().size() == widget.size()


@pytest.fixture
def small_gamma_window(launch, tmp_path, qapp, qtbot, screen_size, monkeypatch, request):
    """A window made 1350x688 px with a gamma project open, read-only if the test says so."""
    from test_gui_factor_review import _gamma_project
    from test_shell_basics import _activate
    from tether.gui.shell import TetherShell

    screen_size(1366, 728)
    path = _gamma_project(tmp_path, ["cond-a"] * 12)
    if request.param == "read-only":
        set_reason = TetherShell._set_read_only_reason
        monkeypatch.setattr(
            TetherShell,
            "_set_read_only_reason",
            lambda shell, reason: set_reason(shell, reason and _LOCK_REASON),
        )
        assert launch().load_project(path) is not None
    shell = launch(tmp_path / "small" / "preferences.json")
    _activate(shell, qtbot)
    assert shell.load_project(path) is not None
    _settle(qapp)
    assert bool(shell.read_only_banner.text()) == (request.param == "read-only")
    shell.window.resize(1350, 688)
    _settle(qapp)
    return shell


@pytest.mark.parametrize("small_gamma_window", ["writable", "read-only"], indirect=True)
def test_the_curate_window_fits_a_small_laptop_screen(small_gamma_window, qapp) -> None:
    """The Browser held the window 695 px high, and 757 px with a read-only project, on a
    1366x768 screen with about 688 px for it (#2332)."""
    shell = small_gamma_window
    assert (shell.window.width(), shell.window.height()) == (1350, 688)
    # The scroll bar brings each control whole into sight, and nothing is cut at the side.
    area, table = shell.browser_dock.widget(), shell.molecule_list
    bar = area.verticalScrollBar()
    controls = _browser_controls(shell)
    assert bar.isVisible() and table in controls and len(controls) > 5
    unseen = set(controls)
    for value in range(0, bar.maximum() + bar.singleStep(), bar.singleStep()):
        bar.setValue(value)
        unseen -= {control for control in unseen if _whole(control)}
    assert unseen == set()
    assert table.viewport().height() >= 3 * table.verticalHeader().defaultSectionSize()
    assert _cut_labels(shell.browser_dock) == []


@pytest.mark.parametrize("small_gamma_window", ["writable", "read-only"], indirect=True)
def test_the_browser_scrolls_to_each_control_that_the_keyboard_reaches(
    small_gamma_window, qtbot
) -> None:
    """Qt does not scroll as Shift+Tab comes in at the end, nor to more of a table than its
    current row (#2332)."""
    from pyqtgraph.Qt import QtCore, QtWidgets

    shell = small_gamma_window
    controls = set(_browser_controls(shell))
    bar = shell.browser_dock.widget().verticalScrollBar()
    # Each way starts with the Browser scrolled to its other end.
    ends = {QtCore.Qt.Key.Key_Tab: bar.maximum(), QtCore.Qt.Key.Key_Backtab: 0}
    for key, end in ends.items():
        shell._trace_dock.widget.setFocus()
        bar.setValue(end)
        stops, focus = [], QtWidgets.QApplication.focusWidget()
        assert focus not in controls
        while focus not in stops:
            stops.append(focus)
            qtbot.keyClick(focus, key)
            focus = QtWidgets.QApplication.focusWidget()
            if focus in controls:
                assert _whole(focus), (key, focus.accessibleName() or focus.text())
        assert controls <= set(stops)


@pytest.mark.parametrize("small_gamma_window", ["writable"], indirect=True)
def test_a_click_does_not_move_the_control_under_the_pointer(small_gamma_window, qapp) -> None:
    from pyqtgraph.Qt import QtCore, QtTest

    window = small_gamma_window.window
    area = small_gamma_window.browser_dock.widget()
    field = small_gamma_window._molecule_view.go_to_field
    window.resize(window.width(), 500)  # low enough to scroll the field away
    _settle(qapp)
    top = field.mapTo(area.widget(), QtCore.QPoint(0, 0)).y()
    # Only its lower half shows, at the top of the Browser.
    area.verticalScrollBar().setValue(top + field.height() // 2)
    _settle(qapp)
    value = area.verticalScrollBar().value()
    assert value == top + field.height() // 2
    place = field.mapTo(window, QtCore.QPoint(field.width() // 2, field.height() - 3))
    # Through the window, so that Qt knows which mouse button is down.
    QtTest.QTest.mouseClick(window.windowHandle(), QtCore.Qt.MouseButton.LeftButton, pos=place)
    assert field.hasFocus()
    assert area.verticalScrollBar().value() == value


@pytest.mark.parametrize("small_gamma_window", ["writable", "read-only"], indirect=True)
def test_a_return_from_another_window_leaves_the_browser_where_it_was(
    small_gamma_window, qtbot
) -> None:
    """Qt gives the focus back to the control that had it: the user moved nothing (#2452)."""
    from pyqtgraph.Qt import QtWidgets

    window, app = small_gamma_window.window, QtWidgets.QApplication
    bar = small_gamma_window.browser_dock.widget().verticalScrollBar()
    other = QtWidgets.QWidget()
    qtbot.addWidget(other)
    other.show()
    moved = []
    for control in _browser_controls(small_gamma_window):
        for value in (0, bar.maximum()):
            window.activateWindow()
            qtbot.waitUntil(lambda: app.activeWindow() is window)
            control.setFocus()
            bar.setValue(value)
            other.activateWindow()
            qtbot.waitUntil(lambda: app.activeWindow() is other)
            window.activateWindow()
            qtbot.waitUntil(lambda c=control: app.focusWidget() is c)
            if bar.value() != value:
                moved.append((control.accessibleName() or control.text(), value, bar.value()))
    assert moved == []


#: The header of a search in a live check, where many features had one value (#2144).
_SIMILAR_HEADER = (
    "Traces like mol-9 in its movie, the nearest first: 9 molecules.\n"
    "The distance reads these features, each scaled to the same spread: Total intensity, "
    "mean(D + A), Signal-to-noise, mean(D + A) / std(D + A), Mean apparent E, Variance of "
    "apparent E, Donor-acceptor correlation at lag 0, |Cross-correlation| at lag 1, Distance "
    "to the nearest spot.\n"
    "These have one value for every molecule, so they add nothing: Analysis window, Second "
    "molecule in the aperture, Lifetime of the acceptor in frames."
)


@pytest.mark.parametrize("screen", [(2560, 1480), (1366, 728)])
def test_find_similar_keeps_the_window_width_and_shows_its_text_whole(
    launch, qtbot, tmp_path, qapp, screen_size, monkeypatch, screen
) -> None:
    """The dock that Find similar adds asked for the width of its longest line, and in a window
    that kept its width its text was cut and its table showed one row (#2144)."""
    from test_services_ranking import ranked_store
    from tether.gui import similar_panel

    monkeypatch.setattr(similar_panel, "header_text", lambda *_args, **_options: _SIMILAR_HEADER)
    screen_size(*screen)
    shell = launch()
    shell.show()
    _settle(qapp)
    first = shell.window.width()
    _open_ranked(shell, ranked_store(tmp_path)[0].path, qtbot, qapp)
    _attach_wide_movie_dock(shell)
    # As high as the controls of the movie viewer.
    shell._movie_dock_widget.widget().setMinimumHeight(145)
    shell.molecule_list.setCurrentRow(0)
    assert shell.find_similar().results
    _settle(qapp)
    dock, panel = shell._similar_dock, shell._similar_panel
    assert dock.isVisible()
    assert shell.window.width() == first
    assert _cut_labels(dock) == []
    assert panel.table.viewport().height() >= 2 * panel.table.rowHeight(0)
    assert panel.table.horizontalScrollBar().maximum() == 0
    if screen[0] == 2560:
        # The lower screen has no height for all of it, and there the panel scrolls.
        assert panel.widget.verticalScrollBar().maximum() == 0


def test_a_long_computer_name_does_not_widen_a_dock(qapp) -> None:
    from tether.gui.ranker_panel import RankerPanel, _breakable, path_label

    panel = RankerPanel()
    least = panel.widget.minimumSizeHint().width()
    panel.set_offer(_LOCK_REASON)
    assert panel.widget.minimumSizeHint().width() == least
    assert panel.offer_text == _LOCK_REASON
    label = path_label()
    label.setText(_LOCK_REASON)
    assert label.minimumSizeHint().width() < least
    assert label.text() == _LOCK_REASON
    # A number stays on one line.
    assert _breakable("Score 0.870") == "Score 0.870"


def test_the_first_window_shows_the_start_page_whole_on_a_desktop_screen(
    launch, qapp, screen_size
) -> None:
    screen_size(1920, 1200)
    shell = launch()
    shell.show()
    _settle(qapp)
    assert shell.start_page_visible
    assert shell.start_page.widget.height() >= shell.start_page.whole_height()


def test_a_stored_size_wins_over_the_size_from_the_screen(launch, qapp, screen_size) -> None:
    first = launch()
    first.show()
    _settle(qapp)
    # Smaller than the screen: restoreGeometry shrinks a window that fills it.
    first.window.resize(first.window.width(), first.window.minimumSizeHint().height())
    stored = first.window.size()
    first.close()

    screen_size(1920, 1040)
    second = launch()
    second.show()
    _settle(qapp)
    assert second.window.size() == stored
    second.reset_layout_action.trigger()
    assert second.window.width() == _first_width(second, 1920)


def test_reset_layout_returns_a_dock_built_later_to_its_default_place(launch) -> None:
    from pyqtgraph.Qt import QtCore

    from tether.gui.overlap_dock import OverlapDock

    left = QtCore.Qt.DockWidgetArea.LeftDockWidgetArea
    right = QtCore.Qt.DockWidgetArea.RightDockWidgetArea

    shell = launch()
    # The Overlap dock is built on first use, after the default layout was captured.
    shell._overlap_dock = OverlapDock()
    shell._attach_overlap_dock()
    overlap = shell._overlap_dock_widget
    assert shell.window.dockWidgetArea(overlap) == right
    shell.window.addDockWidget(left, overlap)
    assert shell.window.dockWidgetArea(overlap) == left

    shell.reset_layout_action.trigger()
    assert shell.window.dockWidgetArea(overlap) == right
    assert not overlap.isHidden()


def test_a_dock_built_later_takes_its_stored_place_on_the_next_launch(launch) -> None:
    from pyqtgraph.Qt import QtCore

    from tether.gui.overlap_dock import OverlapDock

    left = QtCore.Qt.DockWidgetArea.LeftDockWidgetArea

    first = launch()
    first._overlap_dock = OverlapDock()
    first._attach_overlap_dock()
    first.window.addDockWidget(left, first._overlap_dock_widget)
    first.close()

    # Built again on first use in the next launch, after the stored layout was restored.
    second = launch()
    second._overlap_dock = OverlapDock()
    second._attach_overlap_dock()
    assert second.window.dockWidgetArea(second._overlap_dock_widget) == left
    assert not second._overlap_dock_widget.isHidden()


def test_a_dock_built_later_and_closed_by_the_user_stays_closed(launch) -> None:
    from tether.gui.overlap_dock import OverlapDock

    first = launch()
    first._overlap_dock = OverlapDock()
    first._attach_overlap_dock()
    first._overlap_dock_widget.close()
    first.close()

    second = launch()
    second._overlap_dock = OverlapDock()
    second._attach_overlap_dock()
    assert second._overlap_dock_widget.isHidden()


def test_a_dock_built_later_hidden_only_by_its_section_shows_with_it(launch) -> None:
    from tether.gui.overlap_dock import OverlapDock
    from tether.gui.shell import ANALYZE_SECTION, CURATE_SECTION

    first = launch()
    first._overlap_dock = OverlapDock()
    first._attach_overlap_dock()
    first.set_section(ANALYZE_SECTION)
    first.close()

    # Built while another section is current: it shows once its own section does.
    second = launch()
    second.set_section(ANALYZE_SECTION)
    second._overlap_dock = OverlapDock()
    second._attach_overlap_dock()
    assert second._overlap_dock_widget.isHidden()
    second.set_section(CURATE_SECTION)
    assert not second._overlap_dock_widget.isHidden()


def test_a_launch_that_never_builds_a_dock_keeps_its_section_answer(launch) -> None:
    from tether.gui.overlap_dock import OverlapDock
    from tether.gui.shell import ANALYZE_SECTION

    first = launch()
    first._overlap_dock = OverlapDock()
    first._attach_overlap_dock()
    first.set_section(ANALYZE_SECTION)
    first.close()

    # The second launch opens no project, so the Overlap dock is never built.
    launch().close()

    third = launch()
    third._overlap_dock = OverlapDock()
    third._attach_overlap_dock()
    assert not third._overlap_dock_widget.isHidden()


def test_a_dock_hidden_only_by_its_section_shows_on_the_next_launch(launch, tmp_path) -> None:
    from tether.gui.shell import ANALYZE_SECTION, CURATE_SECTION

    project = _store(tmp_path)
    first = launch()
    first.load_project(project)
    first.set_section(ANALYZE_SECTION)
    assert first.browser_dock.isHidden()
    first.close()

    second = launch()
    second.load_project(project)
    assert second.section == CURATE_SECTION
    assert not second.browser_dock.isHidden()


def test_a_window_made_low_with_no_project_open_keeps_its_size(launch, qapp) -> None:
    """The project docks are hidden before the stored size is restored (#1931): shown, they
    need a higher window, and Qt would enlarge it."""
    first = launch()
    first.show()
    _settle(qapp)
    first.window.resize(first.window.minimumSizeHint())
    _settle(qapp)
    stored = first.window.size()
    first.close()

    second = launch()
    second.show()
    _settle(qapp)
    assert second.window.size() == stored


@pytest.mark.parametrize("project_at_close", [True, False], ids=["open", "closed"])
def test_hiding_the_project_docks_does_not_change_the_stored_layout(
    launch, tmp_path, qapp, project_at_close
) -> None:
    """The arrangement of a project survives launches that open none (#1931): the Browser on
    the right at the user's width, and the Corrected review dock closed."""
    from pyqtgraph.Qt import QtCore

    right = QtCore.Qt.DockWidgetArea.RightDockWidgetArea
    horizontal = QtCore.Qt.Orientation.Horizontal
    project = _store(tmp_path)

    def corrected_review(shell):
        return next(
            d for d in shell.section_docks("curate") if d.objectName() == "curate-corrected-review"
        )

    first = launch()
    first.show()
    _settle(qapp)
    assert first.load_project(project) is not None
    _settle(qapp)
    first.window.addDockWidget(right, first.browser_dock)
    corrected_review(first).close()
    first.window.resizeDocks([first.browser_dock], [first.browser_dock.width() + 40], horizontal)
    _settle(qapp)
    width = first.browser_dock.width()
    if not project_at_close:
        assert first.close_project()
        _settle(qapp)
    first.close()

    # A launch with no project hides them all and stores the layout again.
    second = launch()
    second.show()
    _settle(qapp)
    assert _shown_docks(second) == []
    second.close()

    third = launch()
    third.show()
    _settle(qapp)
    assert third.load_project(project) is not None
    _settle(qapp)
    assert third.window.dockWidgetArea(third.browser_dock) == right
    assert not third.browser_dock.isHidden()
    assert third.browser_dock.width() == width
    assert corrected_review(third).isHidden()


@pytest.mark.parametrize("closed_from", ["curate", "analyze"])
def test_the_users_dock_widths_survive_close_project_in_the_default_layout(
    launch, tmp_path, qapp, desktop_screen, closed_from
) -> None:
    """With no stored layout the docks are fitted once: a project opened again gets the
    widths the user left, not a new fit (#1931)."""
    from pyqtgraph.Qt import QtCore

    project = _store(tmp_path)
    shell = launch()
    shell.show()
    _settle(qapp)
    # Leaving and showing the empty section first must not count as its fit.
    shell.set_section("prepare")
    shell.set_section("curate")
    assert shell.load_project(project) is not None
    _settle(qapp)
    fitted = shell.browser_dock.width()
    assert fitted >= _needed_width(shell, shell.browser_dock)
    shell.window.resizeDocks([shell.browser_dock], [fitted + 40], QtCore.Qt.Orientation.Horizontal)
    _settle(qapp)
    wanted = (shell.browser_dock.width(), shell._overlap_dock_widget.width())
    assert wanted[0] > fitted

    shell.set_section(closed_from)
    _settle(qapp)
    assert shell.close_project()
    _settle(qapp)
    shell.set_section("prepare")  # and the empty section again
    shell.set_section("curate")
    assert shell.load_project(project) is not None
    _settle(qapp)
    assert (shell.browser_dock.width(), shell._overlap_dock_widget.width()) == wanted


def test_a_dock_the_user_closed_stays_closed_on_the_next_launch(launch, tmp_path) -> None:
    from tether.gui.shell import ANALYZE_SECTION, CURATE_SECTION

    project = _store(tmp_path)
    first = launch()
    first.load_project(project)
    first.browser_dock.close()
    first.close()

    second = launch()
    second.load_project(project)
    assert second.browser_dock.isHidden()
    assert not second.factor_review_dock.isHidden()
    # And the section rule still applies on top of the restored state.
    second.set_section(ANALYZE_SECTION)
    second.set_section(CURATE_SECTION)
    assert second.browser_dock.isHidden()


# --- a stored layout that restores badly, and the default layout (#1933) -----------------------


def _settle(qapp) -> None:
    for _ in range(5):
        qapp.processEvents()


def _window_docks(shell) -> list:
    """The docks of the main window itself; the Movie dock's napari window holds its own."""
    from pyqtgraph.Qt import QtCore, QtWidgets

    return shell.window.findChildren(
        QtWidgets.QDockWidget, options=QtCore.Qt.FindChildOption.FindDirectChildrenOnly
    )


def _shown_docks(shell) -> list:
    """The docks in view: Qt keeps the tabs behind the front one of a group outside it."""
    return [
        d
        for d in _window_docks(shell)
        if d.isVisible() and not d.isFloating() and shell.window.rect().intersects(d.geometry())
    ]


def _layout_by_section(shell, qapp) -> dict[str, dict[str, tuple]]:
    """Each section's shown docks: area, place and width, and the window size."""
    seen: dict[str, dict[str, tuple]] = {}
    for section in [spec.id for spec in shell.sections.visible_sections()]:
        shell.set_section(section)
        _settle(qapp)
        seen[section] = {
            dock.objectName(): (
                shell.window.dockWidgetArea(dock),
                dock.geometry().topLeft(),
                dock.width(),
            )
            for dock in _shown_docks(shell)
        }
        seen[section]["window"] = (shell.window.size(),)
    return seen


def test_a_maximized_window_with_a_project_open_restores_no_dock_over_the_menu_bar(
    launch, prefs, tmp_path, qapp
) -> None:
    from pyqtgraph.Qt import QtWidgets

    from tether.gui import preferences
    from tether.gui.shell import CURATE_SECTION

    project = _store(tmp_path)
    first = launch()
    first.load_project(project)
    first.set_section(CURATE_SECTION)
    first.show()
    first.window.showMaximized()
    _settle(qapp)
    assert first.window.isMaximized()
    first.close()
    # A maximized window whose normal size is smaller than the maximized one, as on a
    # desktop screen: the offscreen screen of the tests is only 800 px, so the window of
    # the first launch cannot be made smaller than its maximized size there.
    probe = QtWidgets.QMainWindow()
    probe.resize(400, 300)
    probe.show()
    probe.showMaximized()
    _settle(qapp)
    small_normal = bytes(probe.saveGeometry().data())
    probe.close()
    stored = preferences.stored_layout(prefs)
    assert stored is not None
    preferences.record_layout(
        small_normal,
        stored.state,
        prefs,
        section_hidden=stored.section_hidden,
        docks=stored.docks,
    )

    # As tether-gui does: the project opens (building the Overlap and Ranker docks) before
    # the window shows.
    second = launch()
    second.load_project(project)
    second.set_section(CURATE_SECTION)
    second.show()
    _settle(qapp)
    assert second.window.isMaximized()
    menu_bar = second.window.menuBar().geometry()
    toolbar = second.section_bar.geometry()
    docks = _shown_docks(second)
    assert {"curate-browser", "curate-overlap", "curate-ranker"} <= {d.objectName() for d in docks}
    for dock in docks:
        assert not dock.geometry().intersects(menu_bar), dock.objectName()
        assert not dock.geometry().intersects(toolbar), dock.objectName()


def _assert_default_layout_with_one_line(shell, *, says: str) -> None:
    from pyqtgraph.Qt import QtCore

    left = QtCore.Qt.DockWidgetArea.LeftDockWidgetArea
    assert shell.window.dockWidgetArea(shell.browser_dock) == left
    assert not shell.window.isMaximized()
    lines = [m.text for m in shell.messages.history if "layout" in m.text.lower()]
    assert len(lines) == 1, lines
    assert says in lines[0]


def _move_browser_right_and_maximize(shell, qapp) -> None:
    from pyqtgraph.Qt import QtCore

    shell.show()
    shell.window.addDockWidget(QtCore.Qt.DockWidgetArea.RightDockWidgetArea, shell.browser_dock)
    shell.window.showMaximized()
    _settle(qapp)


def test_a_layout_of_another_version_falls_back_to_the_default(launch, prefs, qapp) -> None:
    from tether.gui import preferences

    first = launch()
    _move_browser_right_and_maximize(first, qapp)
    first.close()
    stored = preferences.stored_layout(prefs)
    assert stored is not None
    # The same layout as another version of the layout would have stored it.
    other = bytes(first.window.saveState(9999).data())
    preferences.record_layout(
        stored.geometry, other, prefs, section_hidden=stored.section_hidden, docks=stored.docks
    )

    second = launch()
    _assert_default_layout_with_one_line(second, says="another version")


def test_a_layout_naming_a_dock_that_no_longer_exists_falls_back_to_the_default(
    launch, qapp
) -> None:
    from pyqtgraph.Qt import QtCore, QtWidgets

    first = launch()
    # A dock of an older version, which this one no longer builds.
    gone = QtWidgets.QDockWidget("Gone", first.window)
    gone.setObjectName("curate-gone")
    first.window.addDockWidget(QtCore.Qt.DockWidgetArea.RightDockWidgetArea, gone)
    _move_browser_right_and_maximize(first, qapp)
    first.close()

    second = launch()
    _assert_default_layout_with_one_line(second, says="curate-gone")


def test_each_dock_built_on_first_use_is_one_the_layout_check_knows(launch, tmp_path) -> None:
    from tether.gui.shell import _LATER_DOCKS

    shell = launch()
    before = {d.objectName() for d in _window_docks(shell)}
    shell.load_project(_store(tmp_path))
    later = {d.objectName() for d in _window_docks(shell)} - before
    assert later
    assert later <= _LATER_DOCKS


def test_a_layout_off_every_screen_falls_back_to_the_default(launch, qapp) -> None:
    first = launch()
    _move_browser_right_and_maximize(first, qapp)
    first.window.showNormal()
    desktop = screens.screen_of(first.window).virtualGeometry()
    first.window.move(desktop.right() + 5000, desktop.bottom() + 5000)
    _settle(qapp)
    assert not first.window.frameGeometry().intersects(desktop)
    first.close()

    second = launch()
    _assert_default_layout_with_one_line(second, says="off every screen")


def test_a_stored_layout_that_restores_cleanly_writes_no_layout_line(launch, qapp) -> None:
    first = launch()
    _move_browser_right_and_maximize(first, qapp)
    first.close()

    second = launch()
    assert not [m.text for m in second.messages.history if "layout" in m.text.lower()]


@pytest.fixture
def desktop_screen(monkeypatch) -> None:
    """A 1920 px wide screen: the offscreen one of the tests is 800 px, too narrow to widen
    any dock of a window that already needs more than that."""
    from pyqtgraph.Qt import QtCore

    from tether.gui.shell import TetherShell

    monkeypatch.setattr(TetherShell, "_available_size", lambda _self: QtCore.QSize(1920, 1040))


def test_reset_layout_gives_the_first_start_layout_in_each_section(
    launch, tmp_path, qapp, desktop_screen
) -> None:
    from tether.gui.shell import CURATE_SECTION

    project = _store(tmp_path)
    fresh = launch(tmp_path / "fresh" / "preferences.json")
    fresh.load_project(project)
    fresh.show()
    _settle(qapp)
    wanted = _layout_by_section(fresh, qapp)
    fresh.close()

    first = launch()
    first.load_project(project)
    first.set_section(CURATE_SECTION)
    _move_browser_right_and_maximize(first, qapp)
    first.close()
    second = launch()
    second.load_project(project)
    second.show()
    _settle(qapp)
    second.reset_layout_action.trigger()
    _settle(qapp)
    assert _layout_by_section(second, qapp) == wanted


def _needed_width(shell, dock) -> int:
    """The width a dock's controls take unclipped, and the tabs of its group unelided."""
    from pyqtgraph.Qt import QtWidgets

    need = dock.sizeHint().width()
    if dock is shell._overlap_dock_widget:
        # Its image is no control: it is drawn whole at any width (#1954).
        need = max(label.sizeHint().width() for label in dock.findChildren(QtWidgets.QLabel))
    elif dock is shell._ranker_dock:
        # Its text wraps, and it shows whole in a narrower dock (the test of the Curate
        # layout below); its buttons do not, and Qt's minimum holds them (#1954).
        need = dock.minimumSizeHint().width()
    titles = {dock.windowTitle()} | {
        d.windowTitle() for d in shell.window.tabifiedDockWidgets(dock)
    }
    for bar in shell.window.findChildren(QtWidgets.QTabBar):
        if bar.isVisible() and titles & {bar.tabText(i) for i in range(bar.count())}:
            need = max(need, bar.sizeHint().width())
    return need


@pytest.mark.parametrize("narrowable", [False, True], ids=["as-built", "narrowable-overlap"])
def test_no_dock_of_the_default_layout_is_narrower_than_its_controls(
    launch, tmp_path, qapp, desktop_screen, monkeypatch, narrowable
) -> None:
    from tether.gui.shell import TetherShell

    if narrowable:
        # On Windows the Overlap dock's controls let Qt narrow it below what they ask
        # for, and a width another section left on the shared dock area took its room.
        attach = TetherShell._attach_overlap_dock

        def attach_narrowable(self) -> None:
            attach(self)
            self._overlap_dock_widget.widget().setMinimumWidth(100)

        monkeypatch.setattr(TetherShell, "_attach_overlap_dock", attach_narrowable)
    project = _store(tmp_path)
    shell = launch()
    shell.load_project(project)
    shell.show()
    _settle(qapp)
    # Each section twice: a section that shows again keeps its widths.
    for section in [spec.id for spec in shell.sections.visible_sections()] * 2:
        shell.set_section(section)
        _settle(qapp)
        page = shell.window.centralWidget()
        seen = {
            "window": shell.window.width(),
            "page": (page.width(), page.minimumSizeHint().width()),
            **{d.objectName(): (d.width(), _needed_width(shell, d)) for d in _shown_docks(shell)},
        }
        for dock in _shown_docks(shell):
            assert dock.width() >= _needed_width(shell, dock), (section, dock.objectName(), seen)


def _attach_wide_movie_dock(shell) -> None:
    """Dock a stand-in for the movie viewer that asks for a wide window, as napari's does."""
    from pyqtgraph.Qt import QtCore, QtWidgets

    from tether.gui.sections import DockArea
    from tether.gui.shell import CURATE_SECTION

    class Viewer(QtWidgets.QMainWindow):
        def sizeHint(self):  # noqa: N802 - the Qt name
            return QtCore.QSize(1100, 800)

    viewer = Viewer()
    viewer.setCentralWidget(QtWidgets.QWidget())
    shell._movie_dock_widget = shell._attach_section_dock(
        CURATE_SECTION, "Movie", viewer, DockArea.RIGHT
    )


def _assert_traces_get_the_most_room(shell) -> None:
    page = shell.trace_dock.widget
    widths = {d.objectName(): d.width() for d in _shown_docks(shell)}
    assert {"curate-browser", "curate-movie", "curate-overlap", "curate-ranker"} <= set(widths)
    seen = (shell.window.width(), page.width(), widths)
    assert page.isVisible() and 2 * page.width() >= shell.window.width(), seen
    assert page.width() > max(widths.values()), seen


def _assert_ranker_text_is_not_cut(panel) -> None:
    from pyqtgraph.Qt import QtWidgets

    labels = [
        label
        for label in panel.widget.findChildren(QtWidgets.QLabel)
        if label.isVisible() and label.text()
    ]
    assert labels
    for label in labels:
        assert label.height() >= label.heightForWidth(label.width()), label.text()


def _assert_the_list_row_and_the_ranker_text_show_whole(shell) -> None:
    table = shell.molecule_list
    assert table.viewport().width() >= table.horizontalHeader().length()
    _assert_ranker_text_is_not_cut(shell._ranker_panel)
    assert shell._ranker_panel.widget.verticalScrollBar().maximum() == 0


@pytest.mark.parametrize("shown_first", [False, True], ids=["project-first", "window-first"])
@pytest.mark.parametrize(("width", "height"), [(1920, 1080), (1366, 768)])
def test_the_default_curate_layout_gives_the_traces_half_of_the_window(
    launch, tmp_path, qapp, monkeypatch, width, height, shown_first
) -> None:
    from pyqtgraph.Qt import QtCore

    from tether.gui.shell import CURATE_SECTION, TetherShell

    monkeypatch.setattr(TetherShell, "_available_size", lambda _self: QtCore.QSize(width, height))
    shell = launch()
    shell.set_section(CURATE_SECTION)
    if shown_first:
        shell.show()
        _settle(qapp)
    shell.load_project(_store(tmp_path))
    _attach_wide_movie_dock(shell)
    shell.show()
    _settle(qapp)
    assert shell.window.width() <= width
    _assert_traces_get_the_most_room(shell)
    if width == 1920:
        # Only this screen has the room for both beside half a window of traces.
        _assert_the_list_row_and_the_ranker_text_show_whole(shell)
    first = _layout_by_section(shell, qapp)[CURATE_SECTION]

    # On the whole screen, then after View -> Reset layout from an arrangement of the user's.
    shell.set_section(CURATE_SECTION)
    shell.window.resize(width, height)
    _settle(qapp)
    _assert_traces_get_the_most_room(shell)
    _move_browser_right_and_maximize(shell, qapp)
    shell.reset_layout_action.trigger()
    _settle(qapp)
    _assert_traces_get_the_most_room(shell)
    assert _layout_by_section(shell, qapp)[CURATE_SECTION] == first


def test_a_windows_path_in_the_ranker_does_not_widen_its_dock(qapp) -> None:
    """The Ranker names the model file. Qt breaks no line at a backslash, so on Windows the
    path held the dock wider than half a window leaves beside the molecule list (#1954)."""
    from tether.gui.ranker_panel import RankerPanel

    panel = RankerPanel()
    least = panel.widget.minimumSizeHint().width()
    text = "The model is in C:\\Users\\someone\\AppData\\Local\\smFRET\\projects\\2026\\models."
    for write in (panel.set_model, panel.set_condition_model, panel.set_offer):
        write(text)
        assert panel.widget.minimumSizeHint().width() == least
    assert (panel.model_text, panel.condition_model_text, panel.offer_text) == (text,) * 3


def test_the_ranker_scrolls_when_its_text_needs_more_height(qtbot, qapp) -> None:
    """A retrain writes more lines than a narrow dock has the height for: they scroll and are
    not cut, the last one included, and nothing scrolls sideways (#1954)."""
    from tether.gui.ranker_panel import RankerPanel

    panel = RankerPanel()
    qtbot.addWidget(panel.widget)
    panel.widget.resize(panel.widget.minimumSizeHint())
    panel.widget.show()
    _settle(qapp)
    path = "C:\\Users\\someone\\smFRET\\projects\\a condition of the summer\\models\\ranker.json"
    panel.set_condition_model(f"Model loaded from {path}.\nLast trained on 12 human labels.")
    panel.set_offer(f"Model retrained and saved to {path}. The next movies are sorted by it.")
    _settle(qapp)
    _assert_ranker_text_is_not_cut(panel)
    area = panel.widget
    assert area.verticalScrollBar().maximum() > 0
    assert area.widget().width() <= area.viewport().width()


def test_a_text_written_just_before_the_docks_are_fitted_counts(
    launch, tmp_path, qapp, desktop_screen
) -> None:
    """The fit reads the sizes of the text a dock shows now, not of the text before it: on
    macOS the first start and Reset layout gave the Ranker two widths (#1954)."""
    shell = launch()
    shell.load_project(_store(tmp_path))
    _attach_wide_movie_dock(shell)
    shell.show()
    _settle(qapp)

    def fitted() -> tuple[int, int]:
        return shell._ranker_dock.width(), shell._ranker_dock.height()

    shell._ranker_panel.set_model("A longer line about the model of the ranker. " * 12)
    shell._fit_section_docks("curate")
    qapp.processEvents()
    at_once = fitted()
    _settle(qapp)
    shell._fit_section_docks("curate")
    _settle(qapp)
    assert at_once == fitted()


def test_a_project_opened_in_a_window_not_shown_leaves_no_fit_waiting(
    launch, tmp_path, qapp, monkeypatch
) -> None:
    """The docks are fitted when the window shows. A fit queued before that does nothing, but it
    is one more timer in the first event loop, which a waiting background task shares (#1954)."""
    from tether.gui.shell import CURATE_SECTION, TetherShell

    fits = []
    fit = TetherShell._fit_shown_section
    monkeypatch.setattr(
        TetherShell, "_fit_shown_section", lambda shell: (fits.append(shell), fit(shell))
    )
    shell = launch()
    shell.set_section(CURATE_SECTION)
    shell.load_project(_store(tmp_path))
    _settle(qapp)
    assert fits == []

    shell.show()
    _settle(qapp)
    assert fits == [shell]


def test_a_layout_stored_before_the_traces_got_half_is_restored_as_it_was(
    launch, tmp_path, qapp, desktop_screen, monkeypatch
) -> None:
    from pyqtgraph.Qt import QtCore, QtWidgets

    from tether.gui.shell import CURATE_SECTION

    project = _store(tmp_path)
    first = launch()
    first.load_project(project)
    first.show()
    _settle(qapp)
    # The arrangement of the default layout before #1954: a narrow list, a wide right side.
    first.window.resizeDocks(
        [first.browser_dock, first._overlap_dock_widget],
        [300, 640],
        QtCore.Qt.Orientation.Horizontal,
    )
    _settle(qapp)
    wanted = _layout_by_section(first, qapp)[CURATE_SECTION]
    assert wanted["curate-overlap"][2] > 600
    size = first.window.size()
    first.close()

    # Qt shrinks a restored window to the screen, and that of the tests is 800 px wide.
    def _restore_size(window, _geometry) -> bool:
        window.resize(size)
        return True

    monkeypatch.setattr(QtWidgets.QMainWindow, "restoreGeometry", _restore_size)
    second = launch()
    second.load_project(project)
    second.show()
    _settle(qapp)
    assert _layout_by_section(second, qapp)[CURATE_SECTION] == wanted


@pytest.fixture
def restart(launch, qapp, monkeypatch):
    """Close a shell and start the next one, whose window gets the size that the first had: Qt
    shrinks a restored window to the screen, and that of the tests is 800 px wide."""
    from pyqtgraph.Qt import QtWidgets

    def _restart(first, project: Path, section: str = "curate"):
        size = first.window.size()
        first.close()
        monkeypatch.setattr(
            QtWidgets.QMainWindow,
            "restoreGeometry",
            lambda window, _geometry: (window.resize(size), True)[1],
        )
        second = launch()
        second.set_section(section)
        second.show()
        _settle(qapp)
        assert second.load_project(project) is not None
        _settle(qapp)
        return second

    return _restart


def _set_width(qapp, shell, dock, width: int) -> int:
    """Give ``dock`` a width, as a drag of its border does; return the width it took."""
    from pyqtgraph.Qt import QtCore

    shell.window.resizeDocks([dock], [width], QtCore.Qt.Orientation.Horizontal)
    _settle(qapp)
    return dock.width()


@pytest.mark.parametrize("first_session", ["reset-in-prepare", "no-project"])
def test_the_traces_get_half_of_the_window_when_curate_first_shows_after_a_restart(
    launch, restart, tmp_path, qapp, desktop_screen, first_session
) -> None:
    """The layout that the first session stores says nothing of Curate, whose docks never showed
    after the reset, or at all: they are fitted now, as on a first start (#2289)."""
    project = _store(tmp_path)
    first = launch()
    first.show()
    _settle(qapp)
    if first_session == "reset-in-prepare":
        assert first.load_project(project) is not None
        first.set_section("prepare")
        _settle(qapp)
        first.reset_layout_action.trigger()
        _settle(qapp)

    second = restart(first, project)
    second.set_section("curate")
    _settle(qapp)
    traces = second.trace_dock.widget
    widths = {dock.objectName(): dock.width() for dock in _shown_docks(second)}
    assert {"curate-browser", "curate-overlap", "curate-ranker"} <= set(widths)
    assert traces.isVisible()
    assert 2 * traces.width() >= second.window.width(), (second.window.width(), widths)
    # The list has the room for a whole row too, as on a first start.
    table = second.molecule_list
    assert table.viewport().width() >= table.horizontalHeader().length(), widths


@pytest.mark.parametrize(
    ("import_dock", "closed_from"),
    [("not-shown", "curate"), ("shown", "curate"), ("dragged", "curate"), ("dragged", "prepare")],
)
def test_each_section_gets_its_own_dock_widths_back_after_a_restart(
    launch, restart, tmp_path, qapp, desktop_screen, import_dock, closed_from
) -> None:
    """Qt stores one width for the left side, that of the section that showed at the close, and
    the other section got it: an Import dock as narrow as the Browser (#2289)."""
    project = _store(tmp_path)
    first = launch()
    first.show()
    _settle(qapp)
    assert first.load_project(project) is not None
    _settle(qapp)
    browser = _set_width(qapp, first, first.browser_dock, first.browser_dock.width() // 2)
    wanted = None
    if import_dock != "not-shown":
        first.set_section("prepare")
        _settle(qapp)
        (dock,) = first.section_docks("prepare")
        wanted = dock.width()
        if import_dock == "dragged":
            wanted = _set_width(qapp, first, dock, wanted + 60)
        first.set_section(closed_from)
        _settle(qapp)

    second = restart(first, project)
    assert second.browser_dock.width() == browser
    second.set_section("prepare")
    _settle(qapp)
    (dock,) = second.section_docks("prepare")
    assert dock.width() >= _needed_width(second, dock) > browser
    assert wanted is None or dock.width() == wanted
    second.set_section("curate")
    _settle(qapp)
    assert second.browser_dock.width() == browser


@pytest.mark.parametrize("opens_in", ["curate", "prepare"])
def test_a_layout_stored_without_section_widths_keeps_those_of_curate(
    launch, restart, prefs, tmp_path, qapp, desktop_screen, opens_in
) -> None:
    """A version before #2289 stored the layout: Curate shows as it was, and the Import dock
    gets the width it needs, also when a start opens in Prepare."""
    import json

    from tether.gui.shell import TetherShell

    project = _store(tmp_path)
    first = launch()
    first.show()
    _settle(qapp)
    assert first.load_project(project) is not None
    _settle(qapp)
    browser = _set_width(qapp, first, first.browser_dock, first.browser_dock.width() // 2)
    save = TetherShell._save_layout

    def save_as_before(shell) -> None:
        save(shell)
        data = json.loads(prefs.read_text(encoding="utf-8"))
        del data["layout"]["side_widths"]
        prefs.write_text(json.dumps(data), encoding="utf-8")

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(TetherShell, "_save_layout", save_as_before)
        second = restart(first, project, opens_in)
    if opens_in == "curate":
        assert second.browser_dock.width() == browser
        second.set_section("prepare")
        _settle(qapp)
    (dock,) = second.section_docks("prepare")
    assert dock.width() >= _needed_width(second, dock) > browser
    # Closed from Prepare: the next start still has the width of Curate, seen before or not.
    third = restart(second, project)
    assert third.browser_dock.width() == browser


def test_a_dock_built_later_keeps_the_widths_of_a_restored_layout(
    launch, restart, tmp_path, qapp, desktop_screen
) -> None:
    """A dock that joins the section, as Similar traces does, does not undo a width that the
    user set after the restart (#2289)."""
    project = _store(tmp_path)
    first = launch()
    first.show()
    _settle(qapp)
    assert first.load_project(project) is not None
    _settle(qapp)
    second = restart(first, project)
    browser = _set_width(qapp, second, second.browser_dock, second.browser_dock.width() // 2)
    right = second._overlap_dock_widget.width()
    _attach_wide_movie_dock(second)
    _settle(qapp)
    assert (second.browser_dock.width(), second._overlap_dock_widget.width()) == (browser, right)


@pytest.mark.parametrize("comes_back", ["reopened", "after-prepare", "restarted"])
def test_the_movie_and_overlap_docks_keep_their_heights(
    launch, restart, tmp_path, qapp, desktop_screen, comes_back
) -> None:
    """Qt divides a side area anew when its docks come back: 213 and 213 px became 318 and 108
    (#2145)."""
    from pyqtgraph.Qt import QtCore

    project = _store(tmp_path)
    shell = launch()
    shell.show()
    _settle(qapp)

    def heights() -> list[int]:
        docks = (shell._movie_dock_widget, shell._overlap_dock_widget, shell._ranker_dock)
        return [dock.height() for dock in docks]

    assert shell.load_project(project) is not None
    _attach_wide_movie_dock(shell)
    _settle(qapp)
    images = [shell._movie_dock_widget, shell._overlap_dock_widget]
    shell.window.resizeDocks(images, [150, 260], QtCore.Qt.Orientation.Vertical)
    _settle(qapp)
    before = heights()
    assert before[0] < before[1]

    if comes_back == "after-prepare":
        shell.set_section("prepare")
        _settle(qapp)
        shell.set_section("curate")
    elif comes_back == "reopened":
        assert shell.close_project()
        _settle(qapp)
        assert shell.load_project(project) is not None
        _attach_wide_movie_dock(shell)
    else:
        shell = restart(shell, project)
        _attach_wide_movie_dock(shell)
    _settle(qapp)
    # A pixel is lost where the docks came back one after another.
    assert heights() == pytest.approx(before, abs=2)


def test_a_broken_height_a_floating_dock_and_reset_layout_do_no_harm(
    launch, restart, prefs, tmp_path, qapp, desktop_screen
) -> None:
    import json

    project = _store(tmp_path)
    first = launch()
    first.show()
    _settle(qapp)
    assert first.load_project(project) is not None
    _attach_wide_movie_dock(first)
    _settle(qapp)
    first._save_layout()
    kept = dict(first._section_heights["curate"])
    right = {"curate-movie", "curate-overlap", "curate-ranker"}
    assert right <= set(kept)
    # The floating dock keeps the height it had in the window, and the others their shares.
    movie = first._movie_dock_widget
    movie.setFloating(True)
    movie.resize(300, 77)
    _settle(qapp)
    first._save_layout()
    stored = json.loads(prefs.read_text(encoding="utf-8"))["layout"]["dock_heights"]["curate"]
    assert stored["curate-movie"] == kept["curate-movie"]
    assert abs(sum(stored[name] - kept[name] for name in right)) <= 2

    def edit_then_restart(shell, heights: object):
        """Close ``shell`` and start again from a layout that stores ``heights``."""
        from tether.gui.shell import TetherShell

        save = TetherShell._save_layout

        def save_edited(shell) -> None:
            save(shell)
            data = json.loads(prefs.read_text(encoding="utf-8"))
            data["layout"]["dock_heights"] = heights
            prefs.write_text(json.dumps(data), encoding="utf-8")

        with pytest.MonkeyPatch.context() as patch:
            patch.setattr(TetherShell, "_save_layout", save_edited)
            return restart(shell, project)

    def right_docks(shell) -> list:
        return [shell._overlap_dock_widget, shell._ranker_dock]

    # Heights far above the screen's are shares too: the docks stay in the window.
    shell = edit_then_restart(first, {"curate": {"curate-overlap": 10**6, "curate-ranker": 10**6}})
    overlap, ranker = right_docks(shell)
    assert abs(overlap.height() - ranker.height()) <= 2
    assert ranker.geometry().bottom() <= shell.window.height()
    # With a broken value the docks show at the heights that Qt gives.
    shell = edit_then_restart(shell, {"curate": {"curate-overlap": "213", "curate-ranker": -5}})
    assert all(dock.height() >= dock.minimumSizeHint().height() for dock in right_docks(shell))

    shell.reset_layout_action.trigger()
    assert shell._section_heights == {}


# --- curator name -----------------------------------------------------------------------------


def _labelers(path: Path) -> list[str]:
    from tether.project import labels as L
    from tether.project.core import Project

    rows = Project.open(path).read_labels()
    return [L._to_str(value) for value in rows["labeler"]]


def test_a_label_written_after_the_name_changes_carries_the_new_name(launch, tmp_path) -> None:
    from tether.project.labels import default_labeler

    path = _store(tmp_path)
    shell = launch()
    shell.load_project(path)
    assert shell.curator_name == default_labeler()
    assert shell.curator_label.text() == f"Curator: {default_labeler()}"

    from tether.gui.curation import Command, CurationAction

    shell.molecule_list.setCurrentRow(0)
    shell.controller.dispatch(Command(CurationAction.ACCEPT))
    assert shell.set_curator_name("Ana López")
    assert shell.curator_label.text() == "Curator: Ana López"
    shell.molecule_list.setCurrentRow(1)
    shell.controller.dispatch(Command(CurationAction.REJECT))

    assert _labelers(path)[-2:] == [default_labeler(), "Ana López"]


def test_the_curator_name_is_kept_for_the_next_launch_and_blank_returns_the_login(
    launch,
) -> None:
    from tether.project.labels import default_labeler

    first = launch()
    first.set_curator_name("Ana")
    first.close()

    second = launch()
    assert second.curator_name == "Ana"
    assert second.set_curator_name("  ")
    assert second.curator_name == default_labeler()
    assert launch().curator_name == default_labeler()


def test_a_bad_curator_name_changes_nothing_and_says_why(launch) -> None:
    shell = launch()
    before = shell.curator_name
    assert not shell.set_curator_name("a\x00b")
    assert shell.curator_name == before
    assert shell.status_message.startswith("Curator name not changed:")


def test_the_condition_dialog_writes_its_audit_entry_as_the_curator(launch, tmp_path) -> None:
    """The shell builds the real dialog and a correction made in it is audited as the curator.

    Nothing is stubbed (#1196): the shell's own menu slot builds the real
    ``ConditionValidationDialog`` and runs its modal loop, and a timer makes the correction
    inside that loop and closes it, so the test fails if the shell stops passing ``labeler``
    or the dialog stops forwarding it to the re-key.
    """
    from pyqtgraph.Qt import QtCore

    from tether.io.filename import ConditionKey
    from tether.project import conditions as C
    from tether.project.core import Project

    path = _store(tmp_path)
    shell = launch()
    shell.load_project(path)
    shell.set_curator_name("Ana")
    corrected = ConditionKey(construct_variant="Corrected", ligand="tRNA")
    seen: list[object] = []

    def _correct_then_close() -> None:
        dialog = shell._active_conditions_dialog
        seen.append(type(dialog).__name__)
        try:
            (from_id,) = dialog.row_condition_ids()
            seen.append(dialog.apply_correction(from_id, corrected))
        finally:
            # Close the modal loop on every path, so a regression fails the test, not hangs it.
            dialog.dialog.accept()

    QtCore.QTimer.singleShot(0, _correct_then_close)
    shell._validate_conditions_dialog()

    assert seen[0] == "ConditionValidationDialog"
    assert seen[1] is not None
    audit = Project.open(path).read_condition_audit()
    assert [C._to_str(v) for v in audit["labeler"]] == ["Ana"]
    assert C._to_str(audit["to_condition_id"][0]) == corrected.condition_id()


# --- nothing in the project file, and nothing without a preferences file --------------------


def test_the_calibration_band_choice_is_kept_for_the_next_launch(launch, prefs) -> None:
    # #1958: a click on the trace panel's Calibration band box is stored, and the next
    # launch shows the band as it was left.
    from tether.gui import preferences

    shell = launch()
    box = shell.trace_dock.calibration_band_checkbox
    assert box.isChecked() and preferences.calibration_band_shown(prefs) is True
    box.click()
    assert preferences.calibration_band_shown(prefs) is False
    shell.close()

    again = launch()
    assert not again.trace_dock.calibration_band_checkbox.isChecked()
    assert not again.trace_dock.calibration_band_shown
    again.trace_dock.calibration_band_checkbox.click()
    assert preferences.calibration_band_shown(prefs) is True


def test_a_shell_without_a_preferences_file_shows_the_band_and_stores_nothing(
    launch, prefs
) -> None:
    shell = launch(None)
    box = shell.trace_dock.calibration_band_checkbox
    assert box.isChecked()
    box.click()
    assert not shell.trace_dock.calibration_band_shown
    assert not prefs.exists()


def test_the_trace_panel_view_options_are_kept_for_the_next_launch(launch, prefs) -> None:
    # #1960: a click in the trace panel's View options is stored, and the next launch shows
    # the parts as they were left. A stored name this version does not know is ignored.
    from tether.gui import preferences

    shell = launch()
    dock = shell.trace_dock
    assert dock.hidden_parts == frozenset()
    dock.part_action("crosscorr").trigger()
    dock.part_action("fret_histogram").trigger()
    assert preferences.hidden_trace_parts(prefs) == {"crosscorr", "fret_histogram"}
    shell.close()

    again = launch()
    assert again.trace_dock.hidden_parts == {"crosscorr", "fret_histogram"}
    assert not again.trace_dock.part_action("crosscorr").isChecked()
    again.trace_dock.part_action("crosscorr").trigger()
    assert preferences.hidden_trace_parts(prefs) == {"fret_histogram"}
    again.close()

    preferences.set_hidden_trace_parts(["fret_histogram", "from_a_newer_version"], prefs)
    third = launch()
    assert third.trace_dock.hidden_parts == {"fret_histogram"}


def test_a_shell_without_a_preferences_file_shows_every_trace_part_and_stores_nothing(
    launch, prefs
) -> None:
    shell = launch(None)
    assert shell.trace_dock.hidden_parts == frozenset()
    shell.trace_dock.part_action("crosscorr").trigger()
    assert shell.trace_dock.hidden_parts == {"crosscorr"}
    assert not prefs.exists()


def test_nothing_is_written_into_the_project_file(launch, tmp_path) -> None:
    path = _store(tmp_path)
    before = _digest(path)
    first = launch()
    first.load_project(path)
    first.molecule_list.setCurrentRow(3)
    first.set_curator_name("Ana")
    first.close()
    second = launch()
    second.load_project(path)
    assert second.molecule_list.currentRow() == 3
    second.reset_layout()
    second.close()
    assert _digest(path) == before


def test_a_shell_without_a_preferences_file_remembers_nothing(launch, prefs, tmp_path) -> None:
    path = _store(tmp_path)
    shell = launch(None)
    shell.load_project(path)
    shell.molecule_list.setCurrentRow(2)
    shell.set_curator_name("Ana")
    shell.close()
    assert not prefs.exists()
    assert shell.recent_projects() == []
    assert not shell.recent_menu.isEnabled()


def test_a_write_another_window_holds_up_is_a_status_message_not_an_error(
    launch, monkeypatch
) -> None:
    from tether.gui import preferences

    shell = launch()
    # Another instance holds the lock for longer than a write waits (#1171).
    monkeypatch.setattr(preferences, "_try_lock", lambda _fd: False)
    monkeypatch.setattr(preferences, "_LOCK_TIMEOUT_S", 0.05)
    assert shell.set_curator_name("Ana")
    # The failed save stays in the status bar until dismissed (#627).
    sticky = shell.messages.sticky
    assert sticky is not None and "being written by another Tether window" in sticky.text


def test_a_failed_preferences_write_is_a_status_message_not_an_error(
    launch, tmp_path, monkeypatch
) -> None:
    from tether.gui import preferences
    from tether.gui.messages import Level

    def boom(*_args, **_kwargs):
        raise OSError("read-only home")

    path = _store(tmp_path)
    shell = launch()
    monkeypatch.setattr(preferences, "_write", boom)
    assert shell.load_project(path) is not None
    assert shell.project_path == path
    assert shell.set_curator_name("Ana")
    assert shell.curator_name == "Ana"
    # The success message of the same action does not lose the failed save: the error
    # stays held until dismissed (#627), and Show error opens it while the later line
    # covers it (#1925). The success line stays information rather than carrying the
    # error along.
    sticky = shell.messages.sticky
    assert sticky is not None and sticky.level is Level.ERROR
    assert sticky.text == "Could not save preferences: read-only home"
    assert "Could not save preferences" not in shell.status_message
    assert shell.messages.latest.level is Level.INFO
    shell.reset_layout()
    assert shell.messages.sticky is not None
    assert shell.window.statusBar().currentMessage() == shell.status_message
    assert "Could not save preferences" not in shell.status_message
    assert shell.messages.show_button.text().startswith("Show ")
    assert shell.messages.show_button.text().endswith(("error", "errors"))
    shell.close()  # the layout and position saves fail quietly too


def test_tether_gui_remembers_in_the_per_user_file(qtbot, monkeypatch, tmp_path) -> None:
    from tether.gui.app import create_shell
    from tether.gui.preferences import PREFERENCES_ENV

    monkeypatch.setenv(PREFERENCES_ENV, str(tmp_path / "p.json"))
    _app, shell = create_shell([], splash=False)
    qtbot.addWidget(shell.window)
    try:
        assert shell.preferences_file == tmp_path / "p.json"
    finally:
        shell.close()
