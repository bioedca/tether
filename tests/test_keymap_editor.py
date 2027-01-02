# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""The saved keymap at start and the keyboard-shortcut editor (#635, PRD §7.3).

The first block is Qt-free: the rules a saved keymap file must keep ([`Keymap.from_dict`][]),
the defaults a file from an older version gains, and restoring one command. The rest are
``@pytest.mark.gui`` tests on the pytest-qt ``QApplication``, headless. They pin the acceptance
criteria of #635: a binding changed in the editor acts at once and after a restart, two
commands cannot share one key, ``C`` and ``V`` cannot be bound, an invalid keymap file starts
the shell with the defaults and one message and is left as it is, and the cheat-sheet shows
the current bindings.
"""

from __future__ import annotations

import importlib.util
import json
import sys

import pytest

from tether.gui import screens
from tether.gui.curation import Command, Keymap, KeymapError
from tether.gui.curation import CurationAction as A

_HAS_QT = all(importlib.util.find_spec(m) is not None for m in ("pyqtgraph", "PySide6"))
_needs_qt = pytest.mark.skipif(not _HAS_QT, reason="pyqtgraph/PySide6 not installed")

# Qt key codes, literal so the Qt-free tests need no Qt (a letter's code is its ASCII code).
_SPACE, _KEY_A, _KEY_C, _KEY_I, _KEY_V = 0x20, 0x41, 0x43, 0x49, 0x56
_SHIFT = 0x02000000


def _row(key, action, arg=None, modifiers=0):
    return {"key": key, "modifiers": modifiers, "action": action, "arg": arg}


# --- the rules a saved file keeps (Qt-free) ---------------------------------


@pytest.mark.parametrize(
    ("data", "reason"),
    [
        ([], "list of bindings"),
        ({"bindings": {}}, "list of bindings"),
        ({"bindings": ["accept"]}, "not an object"),
        ({"bindings": [_row(True, "accept")]}, "key code"),
        ({"bindings": [_row(-5, "accept")]}, "key code"),
        ({"bindings": [_row(2**40, "accept")]}, "key code"),  # QKeySequence would overflow
        ({"bindings": [_row(_SPACE, "accept", modifiers=0x01)]}, "key code"),  # not a modifier
        ({"bindings": [_row(_SPACE, "no-such-action")]}, "binding 1"),
        ({"bindings": [_row(_SPACE, "assign_category", 0)]}, "binding 1"),
        ({"bindings": [_row(_SPACE, "accept"), _row(_SPACE, "reject")]}, "already uses"),
        ({"bindings": [_row(_KEY_C, "accept")]}, "C and V"),
        ({"bindings": [_row(_KEY_V, "next", modifiers=_SHIFT)]}, "C and V"),
        ({"bindings": [_row(_SPACE, "reserved")]}, "C and V"),
    ],
)
def test_a_saved_keymap_breaking_a_rule_is_refused_whole(data, reason) -> None:
    with pytest.raises(KeymapError, match=reason):
        Keymap.from_dict(data)


def test_load_refuses_text_that_is_not_json_and_a_file_it_cannot_read(tmp_path) -> None:
    broken = tmp_path / "keymap.json"
    broken.write_text("{not json", encoding="utf-8")
    with pytest.raises(KeymapError, match="not valid JSON at line 1"):
        Keymap.load(broken)
    with pytest.raises(KeymapError, match="cannot be read"):
        Keymap.load(tmp_path)  # a folder: unreadable as a file on every OS


def test_a_file_from_an_older_version_gets_the_default_of_a_newer_command(tmp_path) -> None:
    defaults = Keymap()
    defaults.bind(_SPACE, Command(A.ACCEPT))
    defaults.bind(_KEY_I, Command(A.IDEALIZE))
    defaults.bind(_KEY_C, Command(A.RESERVED))
    # Saved before IDEALIZE existed: it has only accept, moved to A.
    path = tmp_path / "keymap.json"
    path.write_text(json.dumps({"bindings": [_row(_KEY_A, "accept")]}), encoding="utf-8")
    loaded = Keymap.load(path, defaults=defaults)
    assert loaded.command_for(_KEY_A) == Command(A.ACCEPT)
    assert loaded.command_for(_SPACE) is None  # the user's move is kept
    assert loaded.command_for(_KEY_I) == Command(A.IDEALIZE)
    assert loaded.command_for(_KEY_C) == Command(A.RESERVED)


def test_a_newer_commands_default_key_already_in_use_is_left_to_the_user() -> None:
    defaults = Keymap()
    defaults.bind(_KEY_I, Command(A.IDEALIZE))
    saved = Keymap()
    saved.bind(_KEY_I, Command(A.ACCEPT))
    assert saved.add_missing(defaults) == []
    assert saved.command_for(_KEY_I) == Command(A.ACCEPT)
    assert saved.chords_for(Command(A.IDEALIZE)) == []


def test_restore_default_names_the_command_in_the_way() -> None:
    defaults = Keymap()
    defaults.bind(_SPACE, Command(A.ACCEPT))
    km = Keymap()
    km.bind(_KEY_A, Command(A.ACCEPT))
    km.bind(_SPACE, Command(A.NEXT))
    assert km.restore_default(Command(A.ACCEPT), defaults) == Command(A.NEXT)
    assert km.command_for(_KEY_A) == Command(A.ACCEPT)  # nothing changed
    km.rebind(Command(A.NEXT), _KEY_V + 1)
    assert km.restore_default(Command(A.ACCEPT), defaults) is None
    assert km.chords_for(Command(A.ACCEPT)) == [(_SPACE, 0)]


def test_save_leaves_no_temporary_file(tmp_path) -> None:
    km = Keymap()
    km.bind(_SPACE, Command(A.ACCEPT))
    km.save(tmp_path / "keymap.json")
    km.save(tmp_path / "keymap.json")  # over an existing file too
    assert [p.name for p in tmp_path.iterdir()] == ["keymap.json"]
    assert Keymap.load(tmp_path / "keymap.json").bindings == km.bindings


# --- the shell and the editor (Qt) -------------------------------------------


@pytest.mark.gui
@_needs_qt
def test_a_keymap_saved_before_the_large_window_steps_gains_them(tmp_path) -> None:
    """A file without the Shift steps (#1956) gets them; a chord it already uses is kept."""
    from pyqtgraph.Qt import QtCore

    from tether.gui.keymap_editor import chord_label

    key = QtCore.Qt.Key
    large = {
        A.WINDOW_START_DEC_LARGE,
        A.WINDOW_START_INC_LARGE,
        A.WINDOW_END_DEC_LARGE,
        A.WINDOW_END_INC_LARGE,
    }
    defaults = Keymap.default()
    older = Keymap({c: cmd for c, cmd in defaults.bindings.items() if cmd.action not in large})
    plus = (int(key.Key_Plus), _SHIFT)
    older.bindings[plus] = Command(A.GRID)
    older.save(tmp_path / "keymap.json")

    loaded = Keymap.load(tmp_path / "keymap.json", defaults=defaults)

    assert loaded.bindings == {**defaults.bindings, plus: Command(A.GRID)}
    rows = dict(loaded.cheatsheet())
    # The rows hold the native text of a chord: "Shift+-", or "⇧-" on macOS.
    for minus in (key.Key_Minus, key.Key_Underscore):
        assert rows[chord_label(int(minus), _SHIFT)] == "Analysis-window start −10"
    assert rows[chord_label(int(key.Key_Equal), _SHIFT)] == "Analysis-window start +10"


@pytest.mark.gui
@_needs_qt
def test_the_plus_key_of_a_chord_is_named(tmp_path) -> None:
    """``Shift++`` is ``Shift+Plus`` (#2142); macOS shows ``⇧+``, with no joining ``+``."""
    from pyqtgraph.Qt import QtCore

    from tether.gui.keymap_editor import chord_label

    plus = int(QtCore.Qt.Key.Key_Plus)
    shown = chord_label(plus, _SHIFT)
    assert shown == ("⇧+" if sys.platform == "darwin" else "Shift+Plus")
    assert chord_label(plus) == "+"
    rows = dict(Keymap.default().cheatsheet())
    assert rows[shown] == "Analysis-window start +10"
    assert not [label for label in rows if label.endswith("++")]


@pytest.fixture
def launch(qapp, qtbot):
    from tether.gui.shell import TetherShell

    shells = []

    def _launch(keymap_file=None):
        shell = TetherShell(keymap_file=keymap_file)
        qtbot.addWidget(shell.window)
        shells.append(shell)
        return shell

    yield _launch
    for shell in shells:
        shell.close()


def _qt():
    from pyqtgraph.Qt import QtCore

    return QtCore.Qt.Key, QtCore.Qt.KeyboardModifier


def _label(key) -> str:
    from tether.gui.keymap_editor import chord_label

    return chord_label(int(key))


def _cheatsheet(shell) -> dict[str, str]:
    shell.cheatsheet.refresh()
    return dict(shell.cheatsheet.rows)


def _give_the_keyboard_to(shell, widget, qtbot) -> None:
    """Make the shell's window the active one, with the focus on ``widget``, as a click does.

    A curation key acts by where the focus is, so a key test says where that is and does not
    take it from what ran before.
    """
    from pyqtgraph.Qt import QtWidgets

    with qtbot.waitExposed(shell.window):
        shell.show()
    shell.window.activateWindow()
    widget.setFocus()
    qtbot.waitUntil(lambda: QtWidgets.QApplication.focusWidget() is widget)
    assert QtWidgets.QApplication.activeWindow() is shell.window


def _menu_action(shell, menu_title, action_text):
    from pyqtgraph.Qt import QtWidgets

    (menu,) = [m for m in shell.window.findChildren(QtWidgets.QMenu) if m.title() == menu_title]
    return {a.text(): a for a in menu.actions()}[action_text]


@pytest.mark.gui
@_needs_qt
def test_a_binding_changed_in_the_editor_acts_at_once_and_after_a_restart(
    launch, qtbot, tmp_path
) -> None:
    key, _ = _qt()
    path = tmp_path / "config" / "keymap.json"
    shell = launch(path)
    # The menu action itself, so a disconnected action fails.
    _menu_action(shell, "&Help", "&Edit keyboard shortcuts…").trigger()
    editor = shell._keymap_editor
    assert editor is not None and editor.dialog.isVisible()

    editor.select(Command(A.ACCEPT))
    qtbot.keyClick(editor.capture_field, key.Key_A)
    assert editor.pending_chord == (int(key.Key_A), 0)
    assert editor.assign_button.isEnabled()
    editor.assign_button.click()
    assert dict(editor.rows())["Accept trace"] == "A"
    # Nothing is in effect before Save.
    assert shell.keymap.command_for(key.Key_A) is None
    editor.save()
    assert path.exists()
    assert shell.status_message == f"Keyboard shortcuts saved to {path}"

    # In effect at once: A accepts, Space no longer does, and the cheat-sheet says so. The
    # editor is closed, so the user is back in the main window, with the focus on the list.
    assert not editor.dialog.isVisible()
    _give_the_keyboard_to(shell, shell.molecule_list, qtbot)
    qtbot.keyClick(shell.molecule_list, key.Key_A)
    assert shell.controller.history == [Command(A.ACCEPT)]
    qtbot.keyClick(shell.molecule_list, key.Key_Space)
    assert shell.controller.history == [Command(A.ACCEPT)]
    rows = _cheatsheet(shell)
    assert rows.get("A") == "Accept trace"
    assert _label(key.Key_Space) not in rows
    shell.close()

    # And after a restart.
    restarted = launch(path)
    assert restarted.keymap_error is None
    # No project is open yet, so the ready line names no curation key (#1931).
    assert restarted.status_message == "Ready — no project is open"
    assert _cheatsheet(restarted).get("A") == "Accept trace"
    _give_the_keyboard_to(restarted, restarted.molecule_list, qtbot)
    qtbot.keyClick(restarted.molecule_list, key.Key_A)
    assert restarted.controller.history == [Command(A.ACCEPT)]


@pytest.mark.gui
@_needs_qt
def test_a_loaded_command_without_a_default_can_be_rebound(launch, tmp_path) -> None:
    key, _ = _qt()
    path = tmp_path / "keymap.json"
    command = Command(A.UNREJECT)
    Keymap({(_KEY_A, 0): command}).save(path)
    shell = launch(path)
    editor = shell.show_keymap_editor()
    editor.select(command)
    assert editor.restore_selected() is False
    assert "has no default key" in editor.message
    assert editor.propose(key.Key_B) is None
    assert editor.assign()
    editor.save()
    assert Keymap.load(path).command_for(key.Key_B) == command


@pytest.mark.gui
@_needs_qt
def test_two_commands_cannot_share_one_key(launch) -> None:
    key, _ = _qt()
    shell = launch()
    editor = shell.show_keymap_editor()
    editor.select(Command(A.ACCEPT))
    problem = editor.propose(key.Key_Right)
    # The conflict shows before anything is accepted, and Assign stays off.
    assert problem is not None and "Next trace" in problem
    assert editor.message == problem
    assert not editor.assign_button.isEnabled()
    assert editor.assign() is False
    assert editor.keymap.command_for(key.Key_Right) == Command(A.NEXT)
    assert editor.keymap.command_for(key.Key_Space) == Command(A.ACCEPT)
    # A command may keep the key it already has.
    assert editor.propose(key.Key_Space) is None


@pytest.mark.gui
@_needs_qt
@pytest.mark.parametrize("letter", ["Key_C", "Key_V"])
@pytest.mark.parametrize("shift", [False, True])
def test_c_and_v_cannot_be_bound(launch, qtbot, letter, shift) -> None:
    key, mod = _qt()
    shell = launch()
    editor = shell.show_keymap_editor()
    editor.select(Command(A.GRID))
    modifier = mod.ShiftModifier if shift else mod.NoModifier
    qtbot.keyClick(editor.capture_field, getattr(key, letter), modifier)
    assert editor.message == "C and V are reserved and cannot be bound."
    assert not editor.assign_button.isEnabled()
    assert editor.assign() is False
    # They stay the reserved no-ops, and are not listed as editable actions.
    assert editor.keymap.command_for(getattr(key, letter)) == Command(A.RESERVED)
    assert Command(A.RESERVED) not in editor.commands


@pytest.mark.gui
@_needs_qt
def test_the_shortcut_sheet_leaves_out_c_and_v(launch) -> None:
    """The two reserved keys do nothing, so the sheet has no row for them (#2398)."""
    shell = launch()
    shell.set_section("curate")
    shell.cheatsheet.refresh()
    rows = shell.cheatsheet.rows
    assert not {_label(_KEY_C), _label(_KEY_V)} & {label for label, _ in rows}
    assert not [text for _, text in rows if "reserved" in text.lower()]
    # Every other key keeps its row, in the same order. An action with two keys has two rows.
    assert len(rows) == len(shell.keymap.bindings) - 2
    assert list(dict.fromkeys(text for _, text in rows)) == [
        "Accept trace",
        "Reject trace",
        "Jump to movie spot",
        "Idealize project…",
        "Previous trace",
        "Next trace",
        "Next undecided trace",
        "Find similar traces",
        *(f"Assign category {number}" for number in range(1, 10)),
        "Clear category (uncategorized)",
        "Analysis-window start −1",
        "Analysis-window start +1",
        "Analysis-window end −1",
        "Analysis-window end +1",
        "Analysis-window start −10",
        "Analysis-window start +10",
        "Analysis-window end −10",
        "Analysis-window end +10",
        "Reset analysis window",
        "Detect photobleach",
        "Toggle grid",
        "Reset trace view",
        "Show or hide the idealized path",
        "Go to recommended trace",
    ]


@pytest.mark.gui
@_needs_qt
def test_a_key_a_menu_command_owns_is_refused(launch, qtbot) -> None:
    key, mod = _qt()
    shell = launch()
    editor = shell.show_keymap_editor()
    editor.select(Command(A.GRID))
    qtbot.keyClick(editor.capture_field, key.Key_O, mod.ControlModifier)
    assert "Open project" in editor.message
    assert not editor.assign_button.isEnabled()


@pytest.mark.gui
@_needs_qt
def test_a_menu_titles_mnemonic_is_refused(launch) -> None:
    from pyqtgraph.Qt import QtGui

    from tether.gui.curation import _as_int

    shell = launch()
    editor = shell.show_keymap_editor()
    editor.select(Command(A.ACCEPT))
    mnemonic = QtGui.QKeySequence.mnemonic("&File")
    if mnemonic.count() == 0:
        # macOS has no menu mnemonics, so no menu title claims a key there.
        assert "File menu" not in shell._menu_chords().values()
        return
    chord = mnemonic[0]
    problem = editor.propose(_as_int(chord.key()), _as_int(chord.keyboardModifiers()))
    assert problem is not None and "File menu" in problem


@pytest.mark.gui
@_needs_qt
def test_tab_escape_and_a_bare_modifier_are_not_captured(launch, qtbot) -> None:
    key, _ = _qt()
    shell = launch()
    editor = shell.show_keymap_editor()
    for k in (key.Key_Tab, key.Key_Escape, key.Key_Shift):
        qtbot.keyClick(editor.capture_field, k)
        assert editor.pending_chord is None
    assert "cannot be a shortcut" in (editor.problem(Command(A.GRID), key.Key_Tab) or "")


@pytest.mark.gui
@_needs_qt
def test_restore_one_command_and_all(launch) -> None:
    key, _ = _qt()
    shell = launch()
    editor = shell.show_keymap_editor()
    editor.select(Command(A.REJECT))
    assert editor.propose(key.Key_X) is None and editor.assign()
    assert dict(editor.rows())["Reject trace"] == "X"
    assert editor.restore_selected()
    assert set(editor.keymap.chords_for(Command(A.REJECT))) == {
        (int(key.Key_Backspace), 0),
        (int(key.Key_Delete), 0),
    }

    # Move PREV off Left and Up, give Left to ACCEPT: PREV's default is now in the way.
    editor.select(Command(A.PREV))
    assert editor.propose(key.Key_Y) is None and editor.assign()
    editor.select(Command(A.ACCEPT))
    assert editor.propose(key.Key_Left) is None and editor.assign()
    editor.select(Command(A.PREV))
    assert editor.restore_selected() is False
    assert "Accept trace" in editor.message
    assert editor.keymap.chords_for(Command(A.PREV)) == [(int(key.Key_Y), 0)]

    editor.restore_all()
    assert editor.keymap.bindings == Keymap.default().bindings


@pytest.mark.gui
@_needs_qt
def test_cancel_drops_the_edits(launch, tmp_path) -> None:
    key, _ = _qt()
    path = tmp_path / "keymap.json"
    shell = launch(path)
    editor = shell.show_keymap_editor()
    editor.select(Command(A.ACCEPT))
    assert editor.propose(key.Key_A) is None and editor.assign()
    editor.dialog.reject()
    assert shell.keymap.command_for(key.Key_Space) == Command(A.ACCEPT)
    assert shell.keymap.command_for(key.Key_A) is None
    assert not path.exists()


@pytest.mark.gui
@_needs_qt
def test_a_rebound_bare_key_still_types_in_the_category_field(launch) -> None:
    from pyqtgraph.Qt import QtCore, QtGui

    from tether.gui.category_editor import CategoryEditor

    key, mod = _qt()
    shell = launch()
    editor = shell.show_keymap_editor()
    editor.select(Command(A.ACCEPT))
    assert editor.propose(key.Key_A) is None and editor.assign()
    editor.save()
    field = CategoryEditor(
        "c", [], usage=len, add=None, rename=None, remove=None, move=None, parent=shell.window
    ).name_field
    press = QtGui.QKeyEvent(QtCore.QEvent.Type.KeyPress, int(key.Key_A), mod.NoModifier, "a")
    # The text field keeps the key: the filter passes it through and nothing curates.
    assert shell.event_filter.filter_event(field, press, focus_widget=field) is False
    assert shell.controller.history == []
    surface = shell.molecule_list
    assert shell.event_filter.filter_event(surface, press, focus_widget=surface) is True
    assert shell.controller.history == [Command(A.ACCEPT)]


@pytest.mark.gui
@_needs_qt
@pytest.mark.parametrize(
    "content",
    [
        "{not json",
        pytest.param("[" * 10000 + "]" * 10000, id="nested-json"),
        json.dumps({"bindings": [_row(0x43, "accept")]}),
        json.dumps({"bindings": [_row(0x20, "accept"), _row(0x20, "next")]}),
    ],
)
def test_an_invalid_keymap_file_starts_with_the_defaults_and_one_message(
    launch, tmp_path, content
) -> None:
    path = tmp_path / "keymap.json"
    path.write_text(content, encoding="utf-8")
    before = path.read_bytes()
    shell = launch(path)
    assert shell.keymap.bindings == Keymap.default().bindings
    assert shell.keymap_error is not None
    assert str(path) in shell.keymap_error
    assert "default keys" in shell.keymap_error
    # The one message is the start-up status line.
    assert shell.status_message == shell.keymap_error
    shell.close()
    assert path.read_bytes() == before  # left as it is


@pytest.mark.gui
@_needs_qt
def test_an_inaccessible_keymap_path_starts_with_the_defaults(
    launch, tmp_path, monkeypatch
) -> None:
    path = tmp_path / "keymap.json"
    key, _ = _qt()
    saved = Keymap.default()
    saved.rebind(Command(A.ACCEPT), key.Key_A)
    saved.save(path)
    before = path.read_bytes()
    path_type = type(path)
    original_stat = path_type.stat

    def stat(candidate, *args, **kwargs):
        if candidate == path:
            raise PermissionError("keymap directory cannot be accessed")
        return original_stat(candidate, *args, **kwargs)

    monkeypatch.setattr(path_type, "stat", stat)
    shell = launch(path)
    assert shell.keymap.bindings == Keymap.default().bindings
    assert shell.status_message == shell.keymap_error
    assert str(path) in shell.status_message
    assert "keymap directory cannot be accessed" in shell.status_message
    assert path.read_bytes() == before


@pytest.mark.gui
@_needs_qt
def test_no_keymap_file_starts_with_the_defaults_silently(launch, tmp_path) -> None:
    shell = launch(tmp_path / "absent.json")
    assert shell.keymap_error is None
    assert shell.status_message == "Ready — no project is open"
    assert not (tmp_path / "absent.json").exists()


@pytest.mark.gui
@_needs_qt
def test_a_failed_save_keeps_the_keys_for_the_session(launch, tmp_path) -> None:
    key, _ = _qt()
    blocker = tmp_path / "a-file"
    blocker.write_text("", encoding="utf-8")
    shell = launch(blocker / "keymap.json")  # its folder is a file: the write fails
    editor = shell.show_keymap_editor()
    editor.select(Command(A.ACCEPT))
    assert editor.propose(key.Key_A) is None and editor.assign()
    editor.save()
    assert shell.keymap.command_for(key.Key_A) == Command(A.ACCEPT)
    assert "not saved" in shell.status_message


# --- the size the two shortcut dialogs open at (#1970) ------------------------


def _shortcut_dialog(shell, name):
    """Open one of the two dialogs; return its ``QDialog`` and its table."""
    from pyqtgraph.Qt import QtWidgets

    opened = shell.show_cheatsheet() if name == "sheet" else shell.show_keymap_editor()
    return opened.dialog, opened.dialog.findChild(QtWidgets.QTableWidget)


def _set_screen(monkeypatch, width, height) -> None:
    """Give every screen this free area: the offscreen one is 800 by 800."""
    from pyqtgraph.Qt import QtCore, QtGui

    monkeypatch.setattr(QtGui.QScreen, "availableSize", lambda self: QtCore.QSize(width, height))


@pytest.mark.gui
@_needs_qt
@pytest.mark.parametrize("name", ["sheet", "editor"])
def test_a_shortcut_dialog_opens_with_every_row_in_view(launch, qapp, monkeypatch, name) -> None:
    _set_screen(monkeypatch, 1920, 1080)
    dialog, table = _shortcut_dialog(launch(), name)
    qapp.processEvents()
    assert table.rowCount() >= 28  # the default keymap
    # Neither table scrolls, so no row and no column is cut.
    assert table.verticalScrollBar().maximum() == 0
    assert table.horizontalScrollBar().maximum() == 0
    assert dialog.size().expandedTo(dialog.sizeHint()) == dialog.size()
    # Resizable both ways: nothing pins the size it opened at.
    opened = dialog.size()
    for change in (60, -60):
        dialog.resize(opened.width() + 60, opened.height() + change)
        assert dialog.height() == opened.height() + change


@pytest.mark.gui
@_needs_qt
@pytest.mark.parametrize("name", ["sheet", "editor"])
def test_a_shortcut_dialog_stays_on_a_small_screen(launch, qapp, monkeypatch, name) -> None:
    _set_screen(monkeypatch, 700, 400)
    dialog, table = _shortcut_dialog(launch(), name)
    qapp.processEvents()
    assert dialog.height() < 400
    assert table.verticalScrollBar().maximum() > 0


@pytest.mark.gui
@_needs_qt
def test_the_key_fields_hint_is_whole_in_the_smallest_editor(launch, qapp) -> None:
    # #2146: how much room the field got came from the table, whose width differs by system.
    from pyqtgraph.Qt import QtWidgets

    editor = launch().show_keymap_editor()
    editor.dialog.resize(editor.dialog.minimumSizeHint())
    qapp.processEvents()
    field = editor.capture_field
    option = QtWidgets.QStyleOptionFrame()
    field.initStyleOption(option)
    element = QtWidgets.QStyle.SubElement.SE_LineEditContents
    room = field.style().subElementRect(element, option, field).width() - 4  # Qt's own margins
    hint = field.placeholderText()
    assert hint == "Click here, then press a key"
    assert field.fontMetrics().horizontalAdvance(hint) <= room


@pytest.mark.gui
@_needs_qt
def test_a_sheet_opened_again_stays_on_the_screen_of_the_window(launch, qapp, monkeypatch) -> None:
    from types import SimpleNamespace

    from pyqtgraph.Qt import QtCore

    _set_screen(monkeypatch, 1920, 1080)
    shell = launch()
    shell.set_section("analyze")
    dialog, table = _shortcut_dialog(shell, "sheet")
    dialog.close()
    # The user moves the window to a second, smaller screen. Qt puts the sheet over it again.
    small = SimpleNamespace(availableSize=lambda: QtCore.QSize(700, 400))
    real = screens.screen_of
    monkeypatch.setattr(screens, "screen_of", lambda w: small if w is shell.window else real(w))
    shell.set_section("curate")
    dialog, table = _shortcut_dialog(shell, "sheet")
    qapp.processEvents()
    assert dialog.height() < 400
    assert table.verticalScrollBar().maximum() > 0


@pytest.mark.gui
@_needs_qt
def test_the_sheet_keeps_only_a_size_the_user_gave_it(launch, qapp, monkeypatch) -> None:
    _set_screen(monkeypatch, 1920, 1080)
    shell = launch()
    shell.set_section("analyze")  # no key acts there, so the sheet opens without rows
    dialog, table = _shortcut_dialog(shell, "sheet")
    empty = dialog.size()
    dialog.close()
    shell.set_section("curate")
    dialog, table = _shortcut_dialog(shell, "sheet")
    qapp.processEvents()
    fitted = dialog.size()
    assert fitted.height() > empty.height()
    assert table.verticalScrollBar().maximum() == 0

    dialog.resize(fitted.width() + 40, 300)
    chosen = dialog.size()
    dialog.close()
    assert _shortcut_dialog(shell, "sheet")[0].size() == chosen
    # Another session starts from the content again.
    assert _shortcut_dialog(launch(), "sheet")[0].size() == fitted
