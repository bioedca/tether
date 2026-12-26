# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""A focused push button keeps Space and Enter (#832), and a check box keeps Space (#1884).

The application-wide :class:`~tether.gui.curation.CurationEventFilter` consumes the
bare curation keys on every non-text surface of the shell window (PRD §7.3). Before
#832 that included a focused ``QPushButton``: Space dispatched ACCEPT and Enter
dispatched JUMP, so the start-page buttons and **Un-reject selected** never
activated from the keyboard. These tests press the keys with real key events (not
``.click()``) and check that the button activates and that no curation command is
dispatched, and that the molecule list, the movie switcher and the trace dock
still curate on the same keys. A focused check box, such as **File order**, keeps only
Space: the other curation keys still curate. The lists **Condition** and **Source** of the
Factor review dock keep the keys they use themselves (#2364). Enter that chooses an entry of
an open list runs no curation command (#2273).

All ``@pytest.mark.gui`` and headless, on a real :class:`TetherShell`.
"""

from __future__ import annotations

import importlib.util

import numpy as np
import pytest

pytest.importorskip("h5py")

_HAS_QT = all(importlib.util.find_spec(m) is not None for m in ("pyqtgraph", "PySide6"))
_needs_qt = pytest.mark.skipif(not _HAS_QT, reason="pyqtgraph/PySide6 not installed")

pytestmark = [pytest.mark.gui, _needs_qt]

_KEYS = ("Key_Space", "Key_Return", "Key_Enter")


@pytest.fixture
def shell(qapp, qtbot):
    from tether.gui.shell import TetherShell

    s = TetherShell()
    qtbot.addWidget(s.window)
    yield s
    s.close()


def _store(tmp_path, *, n=3, t=12):
    from _analysis_store import build_store_with_channels

    rng = np.random.default_rng(1)
    donor = rng.uniform(400.0, 800.0, size=(n, t))
    acceptor = rng.uniform(200.0, 600.0, size=(n, t))
    project, keys = build_store_with_channels(tmp_path, donor, acceptor, name="keys.tether")
    return project, keys


def _key(name):
    from pyqtgraph.Qt import QtCore

    return getattr(QtCore.Qt.Key, name)


def _press(qtbot, widget, name):
    """Give ``widget`` focus and press + release ``name`` with real key events."""
    widget.setFocus()
    qtbot.keyClick(widget, _key(name))


@pytest.mark.parametrize("key", _KEYS)
@pytest.mark.parametrize("button", ["open_button", "tutorial_button"])
def test_a_focused_start_page_button_activates_on_its_key(
    shell, qtbot, monkeypatch, button, key
) -> None:
    from tether.gui.curation import CurationController

    pressed: list[str] = []
    widget = getattr(shell.start_page, button)
    widget.clicked.connect(lambda: pressed.append(button))
    # The real slots open a file dialog or a browser; neither may leave the test.
    shell._open_project_dialog = lambda: None
    monkeypatch.setattr("tether.gui.about.open_external", lambda url: True)
    dispatched: list[object] = []
    monkeypatch.setattr(
        CurationController, "dispatch", lambda self, command: dispatched.append(command)
    )
    assert shell.start_page_visible

    _press(qtbot, widget, key)

    assert pressed == [button]
    assert dispatched == []


@pytest.mark.parametrize("key", _KEYS)
def test_a_focused_unreject_button_unrejects_instead_of_curating(
    shell, qtbot, tmp_path, key
) -> None:
    from tether.gui.curation import Command, CurationAction
    from tether.project.labels import read_labels

    project, keys = _store(tmp_path)
    assert shell.load_project(project.path) is not None
    shell.molecule_list.setCurrentRow(1)
    _press(qtbot, shell.molecule_list, "Key_Backspace")
    assert project.curation_label(keys[1]) == -1
    # The reject showed the next molecule (#631); go back to the rejected one.
    shell.molecule_list.setCurrentRow(1)
    assert shell.unreject_button.isEnabled()

    _press(qtbot, shell.unreject_button, key)

    # The button's own action ran: the reversal is persisted, and the last command
    # is UNREJECT (from the button), not ACCEPT (Space) or JUMP (Enter).
    assert shell.controller.last == Command(CurationAction.UNREJECT)
    assert project.curation_label(keys[1]) == 0
    assert [int(v) for v in read_labels(project.path)["label_value"]] == [-1, 0]
    assert "Un-rejected" in shell.status_message


@pytest.mark.parametrize(
    ("key", "action"),
    [
        ("Key_Space", "ACCEPT"),
        ("Key_Backspace", "REJECT"),
        ("Key_Delete", "REJECT"),
        ("Key_Return", "JUMP"),
        ("Key_Enter", "JUMP"),
    ],
)
@pytest.mark.parametrize("surface", ["molecule_list", "movie_switcher", "trace_dock"])
def test_the_curation_surfaces_still_curate_on_the_same_keys(
    shell, qtbot, tmp_path, monkeypatch, surface, key, action
) -> None:
    from tether.gui.curation import CurationAction, CurationController

    project, _keys = _store(tmp_path)
    assert shell.load_project(project.path) is not None
    shell.molecule_list.setCurrentRow(1)
    dispatched: list[object] = []
    monkeypatch.setattr(
        CurationController, "dispatch", lambda self, command: dispatched.append(command)
    )
    widget = shell.trace_dock.widget if surface == "trace_dock" else getattr(shell, surface)

    _press(qtbot, widget, key)

    assert [c.action for c in dispatched] == [CurationAction[action]]


def test_other_curation_keys_still_curate_with_a_button_focused(
    shell, qtbot, tmp_path, monkeypatch
) -> None:
    """Only the keys a push button owns natively are left to it."""
    from tether.gui.curation import CurationAction, CurationController

    project, _keys = _store(tmp_path)
    assert shell.load_project(project.path) is not None
    shell.molecule_list.setCurrentRow(1)
    dispatched: list[object] = []
    monkeypatch.setattr(
        CurationController, "dispatch", lambda self, command: dispatched.append(command)
    )

    _press(qtbot, shell.unreject_button, "Key_Right")

    assert [c.action for c in dispatched] == [CurationAction.NEXT]


@pytest.mark.parametrize(
    ("key", "action"),
    [
        ("Key_Right", "NEXT"),
        ("Key_Backspace", "REJECT"),
        ("Key_Delete", "REJECT"),
        ("Key_Return", "JUMP"),
        ("Key_Enter", "JUMP"),
        ("Key_1", "ASSIGN_CATEGORY"),
    ],
)
def test_other_curation_keys_still_curate_with_a_check_box_focused(
    shell, qtbot, tmp_path, monkeypatch, key, action
) -> None:
    """A check box owns Space alone (#1884); it is not toggled by the other keys."""
    from tether.gui.curation import CurationAction, CurationController

    project, _keys = _store(tmp_path)
    assert shell.load_project(project.path) is not None
    shell.molecule_list.setCurrentRow(1)
    dispatched: list[object] = []
    monkeypatch.setattr(
        CurationController, "dispatch", lambda self, command: dispatched.append(command)
    )
    box = shell.file_order_box
    # This store has no ranker, so the shell disables the box; the keys are under test here.
    box.setEnabled(True)
    before = box.isChecked()

    _press(qtbot, box, key)

    assert [c.action for c in dispatched] == [CurationAction[action]]
    assert box.isChecked() is before


@pytest.mark.parametrize("name", ["_bt_condition", "_bt_source"])
def test_a_list_of_the_bleedthrough_page_keeps_its_own_keys(shell, qtbot, tmp_path, name) -> None:
    """Up and Down choose its entry and Space opens it; the molecule and its label stay (#2364)."""
    from test_correction_versions import _conditions
    from test_shell_basics import _activate

    project, keys = _store(tmp_path)
    _conditions(project.path, ["cond-a", "cond-b", "cond-b"])
    assert shell.load_project(project.path) is not None
    _activate(shell, qtbot)
    shell.show_factor_review()
    shell.factor_review.show_page("bleedthrough")
    shell.molecule_list.setCurrentRow(1)
    box, before = getattr(shell.factor_review, name), len(shell.controller.history)
    assert box.count() >= 2
    box.setCurrentIndex(0)

    _press(qtbot, box, "Key_Down")
    assert box.currentIndex() == 1
    _press(qtbot, box, "Key_Up")
    assert box.currentIndex() == 0
    _press(qtbot, box, "Key_Space")
    assert box.view().isVisible()
    box.hidePopup()

    assert shell.molecule_list.currentRow() == 1
    assert len(shell.controller.history) == before  # no curation command ran
    assert project.curation_label(keys[1]) == 0


@pytest.mark.parametrize("key", ["Key_Return", "Key_Enter"])
def test_an_auto_default_button_is_clicked_once_on_enter(shell, qtbot, monkeypatch, key) -> None:
    """Qt clicks an auto-default button itself; the filter must not click it again."""
    from tether.gui.curation import CurationController

    pressed: list[bool] = []
    widget = shell.start_page.open_button
    widget.setAutoDefault(True)
    widget.clicked.connect(lambda: pressed.append(True))
    shell._open_project_dialog = lambda: None
    dispatched: list[object] = []
    monkeypatch.setattr(
        CurationController, "dispatch", lambda self, command: dispatched.append(command)
    )

    _press(qtbot, widget, key)

    assert pressed == [True]
    assert dispatched == []


# --- Enter in Go to molecule (#2141) --------------------------------------------------


def _enter_in_go_to(shell, qtbot, text: str, key: str) -> None:
    """Type ``text`` in **Go to molecule** of the active window and press ``key`` there."""
    from pyqtgraph.Qt import QtWidgets

    from test_shell_basics import _activate

    _activate(shell, qtbot)
    field = shell.molecule_view.go_to_field
    field.setFocus()
    assert QtWidgets.QApplication.focusWidget() is field
    qtbot.keyClicks(field, text)
    qtbot.keyClick(field, _key(key))


@pytest.mark.parametrize("key", ["Key_Return", "Key_Enter"])
def test_enter_in_go_to_molecule_only_selects_the_molecule(shell, qtbot, tmp_path, key) -> None:
    from pyqtgraph.Qt import QtCore, QtGui, QtWidgets

    project, _keys = _store(tmp_path)
    assert shell.load_project(project.path) is not None

    _enter_in_go_to(shell, qtbot, "2", key)

    assert shell.molecule_list.currentRow() == 2
    assert shell.controller.history == []
    assert shell.status_message == "Molecule mol-2 (3/3)"

    # The key goes on repeating while it is held, and the list has the focus now.
    table = QtWidgets.QApplication.focusWidget()
    assert table is shell.molecule_list
    held = QtGui.QKeyEvent(
        QtCore.QEvent.Type.KeyPress,
        int(_key(key)),
        QtCore.Qt.KeyboardModifier.NoModifier,
        "\r",
        True,
    )
    QtWidgets.QApplication.sendEvent(table, held)
    assert shell.controller.history == []
    assert shell.status_message == "Molecule mol-2 (3/3)"

    # A new press on the list still jumps.
    _press(qtbot, table, key)
    assert [c.action.value for c in shell.controller.history] == ["jump"]


@pytest.mark.parametrize("key", ["Key_Return", "Key_Enter"])
def test_enter_in_go_to_molecule_with_no_match_only_searches(shell, qtbot, tmp_path, key) -> None:
    from pyqtgraph.Qt import QtWidgets

    project, _keys = _store(tmp_path)
    assert shell.load_project(project.path) is not None
    row = shell.molecule_list.currentRow()

    _enter_in_go_to(shell, qtbot, "nothing", key)

    assert shell.molecule_list.currentRow() == row
    assert shell.controller.history == []
    assert shell.status_message == "Go to molecule: no molecule has the name or id 'nothing'"
    assert QtWidgets.QApplication.focusWidget() is shell.molecule_view.go_to_field


# --- Enter in an open list (#2273) ----------------------------------------------------


@pytest.mark.parametrize("key", ["Key_Return", "Key_Enter"])
@pytest.mark.parametrize("name", ["Movie", "Show molecules", "Factor review page"])
def test_enter_in_an_open_list_only_chooses_the_entry(shell, qtbot, tmp_path, name, key) -> None:
    """The keys go to the main window's handle, as Wayland sends them while a list is open.

    Qt sends the ``ShortcutOverride`` of Enter to the open list, which closes on it. The
    ``KeyPress`` then reaches the list's box in the main window. ``qtbot.keyClick`` on the open
    list sends both to the list, so it does not show the fault.
    """
    from pyqtgraph.Qt import QtTest, QtWidgets

    from test_shell_basics import _activate

    project, _keys = _store(tmp_path)
    assert shell.load_project(project.path) is not None
    _activate(shell, qtbot)
    shell.show_factor_review()
    (box,) = (
        b for b in shell.window.findChildren(QtWidgets.QComboBox) if b.accessibleName() == name
    )
    if name == "Movie":
        # No viewer is built here, and the movie without a file cannot be chosen.
        box.addItems(["movie 2", "movie 3"])
        box.setCurrentIndex(1)
    row = box.currentIndex()
    handle = shell.window.windowHandle()
    box.setFocus()

    box.showPopup()
    assert box.view().isVisible()
    QtTest.QTest.keyClick(handle, _key("Key_Down"))
    QtTest.QTest.keyClick(handle, _key(key))

    assert not box.view().isVisible()
    assert box.currentIndex() == row + 1
    assert shell.controller.history == []
    assert "Jump to movie spot" not in shell.status_message
    # Ask the window, not the application: offscreen on macOS, the application has no focus
    # widget after the list closes.
    assert shell.window.focusWidget() is box

    if name == "Movie":  # a new press on the closed list jumps, as before
        QtTest.QTest.keyClick(handle, _key(key))
        assert [c.action.value for c in shell.controller.history] == ["jump"]
