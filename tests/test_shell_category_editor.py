# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""Headless tests for the category editor and the real category names (#633, PRD §7.6).

Each test reads the values back from a real ``.tether`` store after the change.
"""

from __future__ import annotations

import importlib.util

import numpy as np
import pytest

pytest.importorskip("h5py")

_HAS_QT = all(importlib.util.find_spec(m) is not None for m in ("pyqtgraph", "PySide6"))
_needs_qt = pytest.mark.skipif(not _HAS_QT, reason="pyqtgraph/PySide6 not installed")

pytestmark = [pytest.mark.gui, _needs_qt]

N_FRAMES = 40
#: Twelve names, so classes 10 to 12 need the overflow picker.
NAMES_A = [f"a{i}" for i in range(1, 13)]
#: The list of the second condition: different names, so a wrong list shows at once.
NAMES_B = ["bound", "free", "unclear"]


def _text(value: object) -> str:
    return value.decode() if isinstance(value, bytes) else str(value)


def _store(tmp_path, *, two_conditions: bool = False, name: str = "cats.tether"):
    """A real ``.tether`` with three molecules; with ``two_conditions`` the third differs.

    Condition A holds `NAMES_A`. With ``two_conditions`` molecule 2 is moved to a second
    registered condition B that holds `NAMES_B`. Returns the project, the molecule keys and
    the condition ids ``(a, b)`` (``b`` is ``None`` with one condition).
    """
    import h5py

    from _analysis_store import build_store_with_channels
    from tether.io.filename import ConditionKey
    from tether.project.conditions import register_condition

    rng = np.random.default_rng(7)
    donor = rng.normal(600.0, 15.0, size=(3, N_FRAMES))
    acceptor = rng.normal(400.0, 15.0, size=(3, N_FRAMES))
    project, keys = build_store_with_channels(tmp_path, donor, acceptor, name=name)
    project.sync_conditions()
    (cid_a,) = project.molecules_by_condition()
    project.set_category_list(cid_a, NAMES_A)
    cid_b = None
    if two_conditions:
        key_b = ConditionKey(construct_variant="Other", dye="Cy3Cy5", ligand="tRNA")
        register_condition(project.path, key_b)
        cid_b = key_b.condition_id()
        with h5py.File(project.path, "r+") as f:
            table = f["molecules"]["table"]
            row = table[2]
            row["condition_id"] = cid_b
            table[2] = row
        project.set_category_list(cid_b, NAMES_B)
    return project, keys, (cid_a, cid_b)


def _category(project, key) -> str:
    from tether.imaging.extract import read_molecules

    table = read_molecules(project.path)
    keys = [_text(k) for k in table["molecule_key"]]
    return _text(table[keys.index(key)]["category"])


def _names(path, condition_id) -> tuple[str, ...]:
    from tether.project.conditions import read_category_list

    return read_category_list(path, condition_id).categories


@pytest.fixture
def shell(qapp, qtbot):
    from tether.gui.shell import TetherShell

    s = TetherShell(advance_after_curation=False)
    qtbot.addWidget(s.window)
    yield s
    s.close()


def _loaded(shell, tmp_path, **kwargs):
    project, keys, cids = _store(tmp_path, **kwargs)
    assert shell.load_project(project.path) is not None
    shell.molecule_list.setCurrentRow(0)
    return project, keys, cids


def _press(qtbot, shell, key_name: str) -> None:
    from pyqtgraph.Qt import QtCore

    qtbot.keyClick(shell.molecule_list, getattr(QtCore.Qt.Key, key_name))


def _editor(shell, monkeypatch, *, answers=()):
    """Open the editor through the shell with the modal loop replaced; ``answers`` confirm."""
    from tether.gui import category_editor as editor_mod

    monkeypatch.setattr(editor_mod.CategoryEditor, "exec", lambda self: None)
    replies = list(answers)
    asked = []

    def confirm(title, text):
        asked.append(text)
        return replies.pop(0)

    editor = shell.show_category_editor()
    assert editor is not None
    editor._confirm = confirm
    return editor, asked


def _cheatsheet_rows(shell) -> dict[str, str]:
    shell.cheatsheet.refresh()
    return dict(shell.cheatsheet.rows)


# --- the real names ---------------------------------------------------------------


def test_no_placeholder_name_is_shown(shell, tmp_path) -> None:
    # A bare shell has no list at all; it never invents "category 1".
    assert shell._picker_categories() == []
    assert _cheatsheet_rows(shell)["1"] == "Assign category 1"

    _loaded(shell, tmp_path)

    rows = _cheatsheet_rows(shell)
    assert rows["1"] == "Assign category 1 (a1)"
    assert rows["9"] == "Assign category 9 (a9)"
    assert shell._picker_categories() == NAMES_A
    assert not any(text == "category 1" for text in shell._picker_categories())


def test_the_keys_follow_the_selected_molecules_condition(shell, qtbot, tmp_path) -> None:
    project, keys, (_cid_a, _cid_b) = _loaded(shell, tmp_path, two_conditions=True)

    shell.molecule_list.setCurrentRow(2)
    rows = _cheatsheet_rows(shell)
    assert rows["1"] == "Assign category 1 (bound)"
    assert rows["3"] == "Assign category 3 (unclear)"
    assert rows["4"] == "Assign category 4 (not in the list)"
    assert shell._picker_categories() == NAMES_B
    _press(qtbot, shell, "Key_2")
    assert _category(project, keys[2]) == "free"

    shell.molecule_list.setCurrentRow(0)
    assert _cheatsheet_rows(shell)["2"] == "Assign category 2 (a2)"
    _press(qtbot, shell, "Key_2")
    assert _category(project, keys[0]) == "a2"


def test_the_overflow_picker_lists_the_names_after_the_ninth(shell, tmp_path) -> None:
    from pyqtgraph.Qt import QtWidgets

    from tether.gui.shell import OverflowCategoryPicker

    _loaded(shell, tmp_path)
    picker = OverflowCategoryPicker(shell._picker_categories(), parent=shell.window)
    shown = picker.dialog.findChild(QtWidgets.QListWidget)
    assert [shown.item(i).text() for i in range(shown.count())] == ["10: a10", "11: a11", "12: a12"]


# --- the editor ---------------------------------------------------------------------


def test_the_editor_shows_the_selected_molecules_condition(shell, tmp_path, monkeypatch) -> None:
    _loaded(shell, tmp_path, two_conditions=True)
    shell.molecule_list.setCurrentRow(2)

    editor, _ = _editor(shell, monkeypatch)

    assert editor.names == tuple(NAMES_B)
    items = [editor.list_widget.item(i).text() for i in range(editor.list_widget.count())]
    assert items == ["1. bound", "2. free", "3. unclear"]
    assert shell.category_editor is editor


def test_editor_changes_give_the_library_functions_list(shell, tmp_path, monkeypatch) -> None:
    from tether.project import conditions as C

    project, _keys, (cid, _) = _loaded(shell, tmp_path)
    editor, _ = _editor(shell, monkeypatch)

    editor.name_field.setText("docked")
    assert editor.add().ok
    editor.select("a3")
    editor.name_field.setText("open")
    assert editor.rename().ok
    editor.select("a5")
    assert editor.remove().ok  # no molecule has a5, so nothing is asked
    editor.select("docked")
    assert editor.move(-1).ok
    editor.select("a1")
    assert editor.move(1).ok

    # The same four changes through the library functions on a second store.
    (tmp_path / "ref").mkdir()
    reference, _, (ref_cid, _) = _store(tmp_path / "ref", name="ref.tether")
    C.add_category(reference.path, ref_cid, "docked")
    C.rename_category(reference.path, ref_cid, "a3", "open")
    C.remove_category(reference.path, ref_cid, "a5")
    names = list(_names(reference.path, ref_cid))
    i = names.index("docked")
    names[i - 1], names[i] = names[i], names[i - 1]
    names[0], names[1] = names[1], names[0]
    C.set_category_list(reference.path, ref_cid, names)

    assert _names(project.path, cid) == _names(reference.path, ref_cid)
    assert editor.names == _names(project.path, cid)
    assert (
        C.read_class_lookup(project.path, cid).classes
        == C.read_class_lookup(reference.path, ref_cid).classes
    )


def test_a_new_name_is_on_the_next_number_key(shell, qtbot, tmp_path) -> None:
    project, keys, (cid, _) = _store(tmp_path)
    project.set_category_list(cid, ["one", "two"])
    assert shell.load_project(project.path) is not None
    shell.molecule_list.setCurrentRow(0)

    edit = shell.add_category("three")

    assert edit.ok and edit.names == ("one", "two", "three")
    assert shell.status_message == "Category 3 (three) added"
    assert _cheatsheet_rows(shell)["3"] == "Assign category 3 (three)"
    _press(qtbot, shell, "Key_3")
    assert _category(project, keys[0]) == "three"


def test_after_a_rename_every_molecule_keeps_its_category(
    shell, qtbot, tmp_path, monkeypatch
) -> None:
    from tether.project.molecule_edits import read_molecule_audit

    project, keys, (cid, _) = _loaded(shell, tmp_path)
    _press(qtbot, shell, "Key_2")
    shell.molecule_list.setCurrentRow(1)
    _press(qtbot, shell, "Key_2")
    shell.molecule_list.setCurrentRow(2)
    _press(qtbot, shell, "Key_4")
    editor, _ = _editor(shell, monkeypatch)

    editor.select("a2")
    editor.name_field.setText("docked")
    edit = editor.rename()

    assert edit.ok
    assert _names(project.path, cid)[1] == "docked"  # same place, so the same key
    assert [_category(project, k) for k in keys] == ["docked", "docked", "a4"]
    assert "2 molecules keep it" in editor.message
    assert "category docked" in shell.molecule_list.item(0).text()
    assert "category docked" in shell.molecule_list.item(1).text()
    audit = read_molecule_audit(project.path)
    reasons = {_text(r) for r in audit["reason"]}
    assert "category renamed from 'a2' to 'docked'" in reasons
    shell.molecule_list.setCurrentRow(0)
    assert _cheatsheet_rows(shell)["2"] == "Assign category 2 (docked)"


@pytest.mark.parametrize("redo", [False, True])
@pytest.mark.parametrize("written", [0, 1])
def test_a_part_way_undo_or_redo_of_a_rename_names_each_molecule(
    shell, qtbot, tmp_path, monkeypatch, redo, written
) -> None:
    # #2305: the list is written first, then each molecule that had the name.
    from tether.project.core import Project

    project, keys, (cid, _) = _loaded(shell, tmp_path)
    for row in range(3):
        shell.molecule_list.setCurrentRow(row)
        _press(qtbot, shell, "Key_2")
    assert shell.rename_category("a2", "docked").ok
    if redo:
        assert shell.undo()
    write = Project.restore_categories

    def refuse_one(self, key, *args, **kwargs):
        if key == keys[written]:
            raise OSError("the disk is full")
        return write(self, key, *args, **kwargs)

    monkeypatch.setattr(Project, "restore_categories", refuse_one)
    assert not (shell.redo() if redo else shell.undo())

    verb, old, new = ("Redo", "a2", "docked") if redo else ("Undo", "docked", "a2")
    assert _names(project.path, cid)[1] == new
    assert [_category(project, k) for k in keys] == [new] * written + [old] * (3 - written)
    names = [shell.molecule_name(k) for k in keys]
    done = f"1 written back ({names[0]}); " if written else ""
    assert shell.status_message == (
        f"{verb} rename of category “a2” to “docked” failed: {done}"
        f"{3 - written} not written back ({', '.join(names[written:])}). "
        "Cause: the disk is full. The category list is written back. "
        f"The step is no longer on the {verb} list"
    )
    details = shell.messages.history[-1].details
    assert len(details) == 3
    assert all(key in line for key, line in zip(keys, details, strict=True))
    assert shell.undo_stack.undo_count == shell.undo_stack.redo_count == 0


def test_a_rename_undo_that_changed_nothing_names_no_molecule(
    shell, qtbot, tmp_path, monkeypatch
) -> None:
    from tether.project.core import Project

    project, keys, (cid, _) = _loaded(shell, tmp_path)
    _press(qtbot, shell, "Key_2")
    assert shell.rename_category("a2", "docked").ok

    def refuse(self, *args, **kwargs):
        raise OSError("the disk is full")

    monkeypatch.setattr(Project, "set_category_list", refuse)
    assert not shell.undo()
    assert _names(project.path, cid)[1] == _category(project, keys[0]) == "docked"
    assert shell.status_message == (
        "Undo rename of category “a2” to “docked” failed: the disk is full; "
        "it is no longer on the Undo list"
    )


def test_reorder_keeps_each_molecules_category_and_moves_the_keys(
    shell, qtbot, tmp_path, monkeypatch
) -> None:
    project, keys, (cid, _) = _loaded(shell, tmp_path)
    _press(qtbot, shell, "Key_1")
    editor, _ = _editor(shell, monkeypatch)

    editor.select("a1")
    assert editor.move(1).ok
    assert editor.move(-1) is not None  # back up again
    assert editor.move(1).ok

    assert _names(project.path, cid)[:2] == ("a2", "a1")
    assert _category(project, keys[0]) == "a1"
    assert "is now category 2" in editor.message
    assert _cheatsheet_rows(shell)["1"] == "Assign category 1 (a2)"


def test_removing_a_used_category_asks_and_states_the_count(
    shell, qtbot, tmp_path, monkeypatch
) -> None:
    project, keys, (cid, _) = _loaded(shell, tmp_path)
    _press(qtbot, shell, "Key_3")
    shell.molecule_list.setCurrentRow(1)
    _press(qtbot, shell, "Key_3")
    editor, asked = _editor(shell, monkeypatch, answers=[False, True])

    editor.select("a3")
    assert editor.remove() is None  # declined: nothing written
    assert "a3" in _names(project.path, cid)
    assert asked[0].startswith("2 molecules of this condition have the category “a3”.")
    assert "keep “a3” as their category" in asked[0]
    assert "move up by one number key" in asked[0]

    edit = editor.remove()

    assert edit.ok
    assert "a3" not in _names(project.path, cid)
    # The library's rule: the molecules keep the name; it is no longer in the list.
    assert _category(project, keys[0]) == "a3"
    assert _category(project, keys[1]) == "a3"
    assert "2 molecules keep it as a name that is not in the list" in editor.message
    assert _cheatsheet_rows(shell)["3"] == "Assign category 3 (a4)"


def test_the_tmaven_class_mapping_is_unaffected(shell, tmp_path, monkeypatch) -> None:
    from tether.project.conditions import read_class_lookup

    project, _keys, (cid, _) = _loaded(shell, tmp_path)
    editor, _ = _editor(shell, monkeypatch)
    editor.select("a1")
    editor.name_field.setText("first")
    editor.rename()
    editor.select("a2")
    editor.remove()

    lookup = read_class_lookup(project.path, cid)
    assert lookup.category_of(0) == ""
    assert lookup.class_of("") == 0
    assert lookup.classes[1] == "first"
    assert lookup.classes[2] == "a3"
    assert 0 not in lookup.classes


def test_a_duplicate_name_is_refused_and_reported(shell, tmp_path, monkeypatch) -> None:
    project, _keys, (cid, _) = _loaded(shell, tmp_path)
    editor, _ = _editor(shell, monkeypatch)

    editor.name_field.setText("a4")
    assert not editor.button("add").isEnabled()
    edit = shell.add_category("a4")

    assert not edit.ok
    assert "already present" in edit.message
    assert _names(project.path, cid) == tuple(NAMES_A)


def test_without_a_writable_project_the_changes_are_unavailable(shell, tmp_path) -> None:
    edit = shell.add_category("x")
    assert not edit.ok
    assert edit.names == ()
    assert shell.show_category_editor() is None
    assert "select a molecule" in shell.status_message


def test_the_editor_keys_type_text(shell, tmp_path, monkeypatch) -> None:
    from pyqtgraph.Qt import QtCore, QtGui

    _loaded(shell, tmp_path)
    editor, _ = _editor(shell, monkeypatch)
    field = editor.name_field
    press = QtGui.QKeyEvent(
        QtCore.QEvent.Type.KeyPress, int(QtCore.Qt.Key.Key_1), QtCore.Qt.KeyboardModifier(0), "1"
    )
    before = list(shell.controller.history)

    assert shell.event_filter.filter_event(field, press, focus_widget=field) is False
    assert shell.controller.history == before


def test_the_button_and_the_menu_open_the_editor(shell, tmp_path, monkeypatch) -> None:
    from pyqtgraph.Qt import QtWidgets

    from tether.gui import category_editor as editor_mod

    opened = []
    monkeypatch.setattr(editor_mod.CategoryEditor, "exec", lambda self: opened.append(self))
    _loaded(shell, tmp_path)

    assert shell.categories_button.isEnabled()
    shell.categories_button.click()
    (menu,) = [m for m in shell.window.findChildren(QtWidgets.QMenu) if m.title() == "&Curation"]
    {a.text(): a for a in menu.actions()}["&Categories…"].trigger()

    assert len(opened) == 2
    assert all(editor.names == tuple(NAMES_A) for editor in opened)


def test_the_editor_stays_on_its_condition_when_the_selection_moves(
    shell, tmp_path, monkeypatch
) -> None:
    # Greptile P1 on #1420: an edit made after the selection moved to a molecule of
    # another condition (a rename that the filter hides, a click) must still change the
    # condition the editor was opened on.
    project, _keys, (cid_a, cid_b) = _loaded(shell, tmp_path, two_conditions=True)
    shell.molecule_list.setCurrentRow(2)
    editor, _ = _editor(shell, monkeypatch)
    shell.molecule_list.setCurrentRow(0)  # now a molecule of condition A is selected

    editor.name_field.setText("late")
    assert editor.add().ok
    editor.select("free")
    editor.name_field.setText("loose")
    assert editor.rename().ok
    editor.select("bound")
    assert editor.move(1).ok
    editor.select("unclear")
    assert editor.remove().ok

    assert _names(project.path, cid_b) == ("loose", "bound", "late")
    assert _names(project.path, cid_a) == tuple(NAMES_A)
    assert editor.names == ("loose", "bound", "late")


# --- start a list from a starter set or another condition (#1964) ------------------


def _empty_b(shell, tmp_path):
    """Two conditions; B's list is empty and its molecule keeps the stored name ``bound``.

    The name stays on the molecule after B's list is cleared (the library's rule for a
    removal), so a write that touched molecules would show at once. Molecule 2, of B, is
    selected. Returns the project, the keys and the condition ids.
    """
    project, keys, (cid_a, cid_b) = _store(tmp_path, two_conditions=True)
    project.set_category(keys[0], "a2", labeler="test")
    project.set_category(keys[2], "bound", labeler="test")
    project.set_category_list(cid_b, [])
    assert shell.load_project(project.path) is not None
    shell.molecule_list.setCurrentRow(2)
    return project, keys, (cid_a, cid_b)


def _categories_of(project, keys) -> list[str]:
    return [_category(project, key) for key in keys]


def test_a_starter_set_gives_keys_1_upward(shell, qtbot, tmp_path, monkeypatch) -> None:
    from tether.gui.category_editor import STARTER_SET
    from tether.project.conditions import read_class_lookup

    project, keys, (cid_a, cid_b) = _empty_b(shell, tmp_path)
    before = _categories_of(project, keys)
    editor, _ = _editor(shell, monkeypatch)
    assert editor.names == ()
    assert editor.button("starter").isEnabled()
    assert editor.button("copy").isEnabled()

    edit = editor.use_starter_set()

    assert edit is not None and edit.ok
    assert STARTER_SET == ("static", "dynamic", "aggregate", "other")
    assert _names(project.path, cid_b) == STARTER_SET
    assert read_class_lookup(project.path, cid_b).classes == dict(enumerate(STARTER_SET, start=1))
    assert editor.names == STARTER_SET
    assert editor.list_widget.item(0).text() == "1. static"
    assert shell.status_message == "Use a starter set: 4 categories added, keys 1 to 4"
    # Neither the other condition's list nor any molecule's category changed.
    assert _names(project.path, cid_a) == tuple(NAMES_A)
    assert _categories_of(project, keys) == before
    # The list is no longer empty, so neither button starts one again.
    assert not editor.button("starter").isEnabled()
    assert not editor.button("copy").isEnabled()
    # The number keys now give the new names.
    _press(qtbot, shell, "Key_2")
    assert _category(project, keys[2]) == "dynamic"


def test_a_number_key_on_an_empty_list_offers_add_categories(
    shell, qtbot, tmp_path, monkeypatch
) -> None:
    # The held warning of a missing category offers the way out (#1925).
    project, keys, (_cid_a, cid_b) = _empty_b(shell, tmp_path)
    before = _categories_of(project, keys)
    _press(qtbot, shell, "Key_1")
    center = shell.messages
    assert center.sticky.text == "Category 1 assignment unavailable: its condition has 0 categories"
    button = center.action_button
    assert not button.isHidden() and button.text() == "Add categories…"
    assert _categories_of(project, keys) == before
    # A later line covers the warning, and the button stays while it is held.
    shell._status("Molecule mol-2 (3/3)")
    assert not button.isHidden()

    # The button opens the list of the condition that gave the warning, even after the
    # selection moved to a molecule of another condition.
    shell.molecule_list.setCurrentRow(0)
    opened = []
    monkeypatch.setattr(shell, "show_category_editor", lambda **kw: opened.append(kw))
    button.click()
    assert opened == [{"condition_id": cid_b}]
    assert button.isHidden() and center.sticky is None


def test_add_categories_is_refused_once_its_project_is_closed(
    shell, qtbot, tmp_path, monkeypatch
) -> None:
    _empty_b(shell, tmp_path)
    _press(qtbot, shell, "Key_1")
    button = shell.messages.action_button
    assert not button.isHidden()
    monkeypatch.setattr(shell, "show_category_editor", lambda **kw: pytest.fail("opened"))
    shell.close_project()
    button.click()
    assert shell.status_message == (
        "Add categories unavailable: the project of that warning is closed"
    )


def test_copy_from_makes_the_list_equal_to_the_sources(shell, tmp_path, monkeypatch) -> None:
    from tether.project.conditions import read_class_lookup

    project, keys, (cid_a, cid_b) = _empty_b(shell, tmp_path)
    before = _categories_of(project, keys)
    editor, _ = _editor(shell, monkeypatch)
    offered = []

    def choose(title, label, items):
        offered.append(tuple(items))
        return items[0]

    editor._choose = choose

    edit = editor.copy_from()

    assert edit is not None and edit.ok
    # The only other condition with a list is offered, named as the title line names one.
    assert offered == [(shell._condition_text(cid_a),)]
    assert _names(project.path, cid_b) == _names(project.path, cid_a) == tuple(NAMES_A)
    assert (
        read_class_lookup(project.path, cid_b).classes
        == read_class_lookup(project.path, cid_a).classes
    )
    assert editor.names == tuple(NAMES_A)
    assert shell.status_message.endswith(": 12 categories added, keys 1 to 12")
    assert _categories_of(project, keys) == before


def test_copy_from_is_refused_when_the_target_has_a_category(shell, tmp_path, monkeypatch) -> None:
    project, keys, (cid_a, cid_b) = _loaded(shell, tmp_path, two_conditions=True)
    shell.molecule_list.setCurrentRow(2)
    before = _categories_of(project, keys)
    editor, _ = _editor(shell, monkeypatch)
    editor._choose = lambda *_args: pytest.fail("a refused copy asks nothing")
    assert not editor.button("copy").isEnabled()
    assert not editor.button("starter").isEnabled()

    assert editor.copy_from() is None
    assert editor.message == (
        "Copy from unavailable: this condition already has 3 categories. "
        "A list is started only for a condition with no category."
    )
    assert editor.use_starter_set() is None
    assert editor.message.startswith("Use a starter set unavailable: this condition already")

    # The shell refuses too, reading the list as stored: an editor opened on an empty
    # list cannot replace one that was written after it opened.
    edit = shell.start_category_list(["x"], "Copy from A", condition_id=cid_b)
    assert not edit.ok and edit.names == tuple(NAMES_B)
    assert shell.status_message == (
        "Copy from A unavailable: this condition already has 3 categories. "
        "A list is started only for a condition with no category."
    )
    assert _names(project.path, cid_b) == tuple(NAMES_B)
    assert _names(project.path, cid_a) == tuple(NAMES_A)
    assert _categories_of(project, keys) == before


def test_copy_from_without_another_list_says_why(shell, tmp_path, monkeypatch) -> None:
    project, keys, (cid, _) = _store(tmp_path)
    project.set_category_list(cid, [])
    assert shell.load_project(project.path) is not None
    shell.molecule_list.setCurrentRow(0)
    editor, _ = _editor(shell, monkeypatch)
    editor._choose = lambda *_args: pytest.fail("nothing to choose from")

    assert editor.copy_from() is None
    assert editor.message == (
        "Copy from unavailable: no other condition of this project has a category"
    )
    assert _names(project.path, cid) == ()


def test_a_cancelled_copy_writes_nothing(shell, tmp_path, monkeypatch) -> None:
    project, _keys, (_cid_a, cid_b) = _empty_b(shell, tmp_path)
    editor, _ = _editor(shell, monkeypatch)
    editor._choose = lambda *_args: None

    assert editor.copy_from() is None
    assert _names(project.path, cid_b) == ()
    assert editor.names == ()


def test_without_a_start_callable_the_buttons_stay_disabled(qapp, qtbot) -> None:
    from tether.gui.category_editor import CategoryEditor

    def unused(*_args: object):
        raise AssertionError("nothing is written")

    editor = CategoryEditor(
        "A", [], usage=lambda _n: 0, add=unused, rename=unused, remove=unused, move=unused
    )
    qtbot.addWidget(editor.dialog)

    assert not editor.button("starter").isEnabled()
    assert not editor.button("copy").isEnabled()
    assert editor.use_starter_set() is None
    assert editor.copy_from() is None


# --- a condition that is not named yet (#2143) ---------------------------------------


@pytest.mark.parametrize("change", ["add", "use_starter_set"])
def test_a_category_of_a_condition_not_named_yet_is_refused_in_plain_words(
    shell, tmp_path, monkeypatch, change
) -> None:
    from _analysis_store import build_store_with_channels

    # Extracted, and Process → Conditions… not used yet: no row for the condition.
    values = np.full((2, N_FRAMES), 500.0)
    project, _keys = build_store_with_channels(tmp_path, values, values, name="new.tether")
    assert shell.load_project(project.path) is not None
    shell.molecule_list.setCurrentRow(0)
    editor, _ = _editor(shell, monkeypatch)
    editor.name_field.setText("bound")

    edit = getattr(editor, change)()

    assert not edit.ok
    assert (
        editor.message
        == shell.status_message
        == (
            "No category added. This condition is not named yet. "
            "Close this window, then choose Process → Conditions… and name it."
        )
    )
    assert editor.names == ()
    assert editor.name_field.text() == "bound"  # kept, to add once the condition is named

    project.sync_conditions()
    assert getattr(editor, change)().ok
    assert editor.names


# --- Enter in a text field stays in the field (#1963) -------------------------------


def _show(qtbot, dialog):
    """Show ``dialog`` without its modal loop, so it picks its default button as a user sees it."""
    qtbot.addWidget(dialog)
    with qtbot.waitExposed(dialog):
        dialog.show()


def _enter(qtbot, dialog, field, text: str) -> list[str]:
    """Type ``text`` in ``field`` and press Enter; return what the dialog's buttons did."""
    from pyqtgraph.Qt import QtCore, QtWidgets

    pressed: list[str] = []
    for button in dialog.findChildren(QtWidgets.QAbstractButton):
        button.clicked.connect(lambda _checked=False, b=button: pressed.append(b.text()))
    dialog.finished.connect(lambda result: pressed.append(f"finished {result}"))
    field.setFocus()
    field.clear()
    qtbot.keyClicks(field, text)
    qtbot.keyClick(field, QtCore.Qt.Key.Key_Return)
    return pressed


def test_enter_in_the_name_field_adds_the_category_and_keeps_the_dialog(
    shell, qtbot, tmp_path, monkeypatch
) -> None:
    project, _keys, (cid, _) = _loaded(shell, tmp_path)
    editor, _ = _editor(shell, monkeypatch)
    _show(qtbot, editor.dialog)

    pressed = _enter(qtbot, editor.dialog, editor.name_field, "docked")

    assert pressed == []
    assert editor.dialog.isVisible()
    assert _names(project.path, cid) == (*NAMES_A, "docked")
    assert editor.name_field.text() == ""
    assert editor.dialog.focusWidget() is editor.name_field

    # The next name goes to the field too, and is added the same way.
    _enter(qtbot, editor.dialog, editor.name_field, "open")
    assert _names(project.path, cid) == (*NAMES_A, "docked", "open")
    assert editor.dialog.isVisible()

    # A name already in the list is refused and the window says why; it still stays open.
    assert _enter(qtbot, editor.dialog, editor.name_field, "a4") == []
    assert "already present" in editor.message
    assert _names(project.path, cid) == (*NAMES_A, "docked", "open")
    assert editor.dialog.isVisible()


def _host(widget):
    """A dialog with a default **Close**, as the Conditions dialog hosts the tag row."""
    from pyqtgraph.Qt import QtWidgets

    dialog = QtWidgets.QDialog()
    layout = QtWidgets.QVBoxLayout(dialog)
    layout.addWidget(widget)
    box = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.StandardButton.Close)
    box.rejected.connect(dialog.reject)
    layout.addWidget(box)
    return dialog


def _categories(tmp_path):
    from tether.gui.category_editor import CategoryEdit, CategoryEditor

    added: list[str] = []

    def add(name: str) -> CategoryEdit:
        added.append(name)
        return CategoryEdit(True, ("a1", *added), f"“{name}” added.")

    def unused(*_args: object) -> CategoryEdit:
        raise AssertionError("only Add is expected")

    editor = CategoryEditor(
        "A", ["a1"], usage=lambda _n: 0, add=add, rename=unused, remove=unused, move=unused
    )
    return editor, editor.dialog, editor.name_field, lambda: added


def _tags(tmp_path):
    from tether.gui.tags import TagPanel

    panel = TagPanel()
    added: list[str] = []
    panel.connect_add(added.append)
    panel.show_tags(())
    return panel, _host(panel.widget), panel.field, lambda: added


def _reject_reasons(tmp_path):
    from tether.gui.reject_reason import RejectReasonPanel

    panel = RejectReasonPanel()
    applied: list[str] = []
    panel.connect_apply(lambda reason, note: applied.append(note))
    panel.show_reason("unspecified")
    panel.reason_box.setCurrentIndex(panel.choices.index("other"))
    return panel, _host(panel.widget), panel.note_field, lambda: applied


def _conditions(tmp_path):
    from tether.gui.conditions import ConditionValidationDialog
    from tether.services.curation import condition_tags

    project, _keys, (cid, _) = _store(tmp_path)
    dialog = ConditionValidationDialog(project)
    dialog.select_condition(cid)
    return dialog, dialog.dialog, dialog.tags.field, lambda: list(condition_tags(project.path)[cid])


@pytest.mark.parametrize(
    "build", [_categories, _tags, _reject_reasons, _conditions], ids=lambda b: b.__name__[1:]
)
def test_enter_in_an_editors_text_field_presses_no_button(qapp, qtbot, tmp_path, build) -> None:
    # ``owner`` keeps the editor object, and so its slots, alive for the test's length.
    owner, dialog, field, written = build(tmp_path)
    _show(qtbot, dialog)
    assert field.isEnabled()

    pressed = _enter(qtbot, dialog, field, "pilot")

    assert pressed == []
    assert dialog.isVisible()
    assert written() == ["pilot"]
    del owner


# --- Enter on a focused button presses it (#2020) -------------------------------------


def _press_enter(qtbot, dialog, widget, key_name: str = "Key_Return") -> list[str]:
    """Focus ``widget``, press Enter on it, and return what the dialog's buttons did."""
    from pyqtgraph.Qt import QtCore, QtWidgets

    pressed: list[str] = []
    for button in dialog.findChildren(QtWidgets.QAbstractButton):
        button.clicked.connect(lambda _checked=False, b=button: pressed.append(b.text()))
    widget.setFocus()
    assert dialog.focusWidget() is widget
    qtbot.keyClick(widget, getattr(QtCore.Qt.Key, key_name))
    return pressed


def _close_button(dialog):
    """The **Close** button of ``dialog``'s button box."""
    from pyqtgraph.Qt import QtWidgets

    (box,) = dialog.findChildren(QtWidgets.QDialogButtonBox)
    return box.button(QtWidgets.QDialogButtonBox.StandardButton.Close)


@pytest.mark.parametrize("key_name", ["Key_Return", "Key_Enter"])
@pytest.mark.parametrize("build", [_categories, _conditions], ids=lambda b: b.__name__[1:])
def test_enter_on_close_closes_the_dialog(qapp, qtbot, tmp_path, build, key_name) -> None:
    owner, dialog, _field, written = build(tmp_path)
    _show(qtbot, dialog)
    close = _close_button(dialog)

    assert _press_enter(qtbot, dialog, close, key_name) == [close.text()]

    assert not dialog.isVisible()
    assert written() == []
    del owner


def test_enter_on_a_category_button_presses_only_that_button(qapp, qtbot, tmp_path) -> None:
    editor, dialog, field, written = _categories(tmp_path)
    _show(qtbot, dialog)
    field.setText("pilot")

    assert _press_enter(qtbot, dialog, editor.button("add")) == ["&Add"]

    assert written() == ["pilot"]
    assert dialog.isVisible()


@pytest.mark.parametrize("which", ["materialize", "correct"])
def test_enter_on_a_naming_button_of_conditions_presses_it(
    qapp, qtbot, tmp_path, monkeypatch, which
) -> None:
    from tether.gui.conditions import ConditionValidationDialog

    # Stand-ins: the real actions write to the project or open a second dialog.
    ran: list[str] = []
    monkeypatch.setattr(
        ConditionValidationDialog, "_on_materialize", lambda self: ran.append("materialize")
    )
    monkeypatch.setattr(
        ConditionValidationDialog, "_prompt_correction", lambda self: ran.append("correct")
    )
    owner, dialog, _field, _written = _conditions(tmp_path)
    _show(qtbot, dialog)
    button = {"materialize": owner.name_from_files_button, "correct": owner.name_this_button}[which]

    assert _press_enter(qtbot, dialog, button) == [button.text()]

    assert ran == [which]
    assert dialog.isVisible()


def _send_enter(widget, kind: str, *, repeat: bool = False) -> None:
    """Send one Enter event, ``KeyPress`` or ``KeyRelease``, as a keyboard sends it."""
    from pyqtgraph.Qt import QtCore, QtGui, QtWidgets

    event = QtGui.QKeyEvent(
        getattr(QtCore.QEvent.Type, kind),
        int(QtCore.Qt.Key.Key_Return),
        QtCore.Qt.KeyboardModifier(0),
        "\r",
        repeat,
    )
    QtWidgets.QApplication.sendEvent(widget, event)


def test_a_held_enter_presses_a_focused_button_once_when_it_is_released(
    qapp, qtbot, tmp_path, monkeypatch
) -> None:
    # The button opens the naming form, whose OK is a default button. A repeat of the key
    # that reached the form accepted it, and gave an unnamed condition an empty name.
    from tether.gui.conditions import ConditionValidationDialog

    opened: list[str] = []
    monkeypatch.setattr(
        ConditionValidationDialog, "_prompt_correction", lambda self: opened.append("form")
    )
    owner, dialog, _field, _written = _conditions(tmp_path)
    _show(qtbot, dialog)
    button = owner.name_this_button
    button.setFocus()

    _send_enter(button, "KeyPress")
    for _ in range(3):
        _send_enter(button, "KeyRelease", repeat=True)
        _send_enter(button, "KeyPress", repeat=True)
    assert opened == []  # the form opens only once no repeat can follow
    assert button.isDown()

    _send_enter(button, "KeyRelease")
    assert opened == ["form"]
    assert not button.isDown()


def test_a_release_of_enter_alone_presses_no_button(qapp, qtbot, tmp_path) -> None:
    # Enter went down in a window that closed, and comes up on the button behind it.
    editor, dialog, field, written = _categories(tmp_path)
    _show(qtbot, dialog)
    field.setText("pilot")
    button = editor.button("add")
    button.setFocus()

    _send_enter(button, "KeyPress", repeat=True)
    _send_enter(button, "KeyRelease")

    assert written() == []
    assert not button.isDown()


@pytest.mark.parametrize("build", [_categories, _conditions], ids=lambda b: b.__name__[1:])
def test_enter_on_the_list_or_the_table_presses_no_button(qapp, qtbot, tmp_path, build) -> None:
    owner, dialog, _field, written = build(tmp_path)
    _show(qtbot, dialog)
    view = owner.list_widget if build is _categories else owner.table

    assert _press_enter(qtbot, dialog, view) == []

    assert dialog.isVisible()
    assert written() == []
