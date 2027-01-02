# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""Tests for the condition-validation / confirm-correct / merge dialog (M4 PR-2b, §5.1/§7.6).

All ``@pytest.mark.gui``: they build a real :class:`~tether.gui.conditions.ConditionKeyEditor`
/ :class:`~tether.gui.conditions.ConditionValidationDialog` on the pytest-qt
``QApplication`` over a seeded on-disk ``.tether`` and assert the M4 gates (PRD §7 FR-ANNOTATE):
a mis-parsed id re-keys **all** affected molecules transactionally with an audit entry,
and a **merge is human-confirmed** (never silent). The key editor's round-trip and the
shell menu wiring are covered too. Pixel rendering is left to the live smoke.
"""

from __future__ import annotations

import importlib.util
from typing import TYPE_CHECKING

import pytest

pytest.importorskip("h5py")
pytest.importorskip("numpy")

import h5py  # noqa: E402
import numpy as np  # noqa: E402

from tether.io.filename import ConditionKey, parse_filename  # noqa: E402
from tether.io.schema import MOLECULES_DTYPE, TABLE, create_project  # noqa: E402
from tether.project import conditions as C  # noqa: E402
from tether.project.core import Project  # noqa: E402
from tether.project.lock import LockedError, LockIdentity  # noqa: E402

if TYPE_CHECKING:
    from pathlib import Path

_HAS_QT = all(importlib.util.find_spec(m) is not None for m in ("pyqtgraph", "PySide6"))
_needs_qt = pytest.mark.skipif(not _HAS_QT, reason="pyqtgraph/PySide6 not installed")

pytestmark = [pytest.mark.gui, _needs_qt]

# Two acquisitions of one condition (T-box) across two files + a near-miss (Tbox).
_FILE_A10 = "Bla_UCKOPSB_T-box_35pM_tRNA_600nM_010.tif"
_FILE_A11 = "Bla_UCKOPSB_T-box_35pM_tRNA_600nM_011.tif"
_FILE_NM = "Bla_UCKOPSB_Tbox_35pM_tRNA_600nM_010.tif"


def _seed(
    tmp_path: Path, specs: list[tuple[str, str, str]], *, name: str = "exp.tether"
) -> Project:
    """Create a ``.tether`` from ``(molecule_key, source_filename, condition_id)`` specs."""
    path = create_project(tmp_path / name)
    rows = np.zeros(len(specs), dtype=MOLECULES_DTYPE)
    for field in MOLECULES_DTYPE.names:
        if MOLECULES_DTYPE[field].kind == "O":
            rows[field] = ""
    rows["molecule_id"] = [f"mol-{i}" for i in range(len(specs))]
    rows["molecule_key"] = [k for k, _, _ in specs]
    rows["source_filename"] = [s for _, s, _ in specs]
    rows["condition_id"] = [c for _, _, c in specs]
    with h5py.File(path, "r+") as f:
        table = f["molecules"][TABLE]
        table.resize((len(specs),))
        table[:] = rows
    return Project(path)


def _faithful(tmp_path: Path, pairs: list[tuple[str, str]]) -> Project:
    """Seed with each molecule a faithful witness of its own condition (id from the parse)."""
    return _seed(tmp_path, [(k, s, parse_filename(s).condition_id) for k, s in pairs])


def _editor(qtbot, key=None):
    from tether.gui.conditions import ConditionKeyEditor

    ed = ConditionKeyEditor(key)
    qtbot.addWidget(ed.dialog)
    return ed


def _dialog(qtbot, project, *, confirm_merge=None):
    from tether.gui.conditions import ConditionValidationDialog

    dlg = ConditionValidationDialog(project, confirm_merge=confirm_merge)
    qtbot.addWidget(dlg.dialog)
    return dlg


# --- the key editor ----------------------------------------------------------


def test_key_editor_roundtrips(qtbot) -> None:
    key = ConditionKey(
        construct_variant="Bla UCKOPSB T-box",
        dye="Cy3",
        ligand="tRNA",
        ligand_concentration=600.0,
        ligand_concentration_unit="nM",
        buffer="T50",
        temperature_c=25.0,
        laser_power=2.0,
    )
    ed = _editor(qtbot, key)
    assert ed.key() == key


def test_key_editor_blank_numeric_is_none_and_bad_numeric_raises(qtbot) -> None:
    ed = _editor(qtbot, ConditionKey(construct_variant="X", temperature_c=25.0, laser_power=2.0))
    ed.field("temperature_c").setText("")  # blank -> absent
    assert ed.key().temperature_c is None
    ed.field("laser_power").setText("not-a-number")
    with pytest.raises(ValueError, match="number or blank"):
        ed.key()


def test_key_editor_edits_reach_the_key(qtbot) -> None:
    ed = _editor(qtbot)
    ed.field("construct_variant").setText("  Edited construct  ")
    ed.field("ligand_concentration").setText("35")
    key = ed.key()
    assert key.construct_variant == "Edited construct"  # stripped
    assert key.ligand_concentration == 35.0


def test_key_editor_preserves_high_precision_numeric(qtbot) -> None:
    # A high-precision numeric must round-trip exactly through the editor, or pressing
    # OK unchanged would rebuild a DIFFERENT condition_id and silently re-key molecules.
    key = ConditionKey(
        construct_variant="X",
        ligand="tRNA",
        ligand_concentration=1234567.0,
        temperature_c=3.1415926,
    )
    ed = _editor(qtbot, key)
    assert ed.key() == key
    assert ed.key().condition_id() == key.condition_id()  # id stable through the editor


# --- the validation table + materialize (confirm provisional ids) ------------


def test_materialize_confirms_provisional_ids(qtbot, tmp_path: Path) -> None:
    project = _faithful(tmp_path, [("k0", _FILE_A10), ("k1", _FILE_A11), ("k2", _FILE_NM)])
    cid_a = parse_filename(_FILE_A10).condition_id
    cid_nm = parse_filename(_FILE_NM).condition_id
    dlg = _dialog(qtbot, project)

    # Unsynced: every referenced condition is dangling (no /conditions row yet).
    assert set(dlg.row_condition_ids()) == {cid_a, cid_nm}
    assert dlg.status_of(cid_a) == "dangling"
    assert dlg.table.rowCount() == 2

    dlg.materialize()  # "Confirm provisional" -> sync_conditions materializes the rows

    assert dlg.status_of(cid_a) == "ok"
    assert dlg.status_of(cid_nm) == "ok"


def test_select_condition_raises_keyerror_when_absent(qtbot, tmp_path: Path) -> None:
    project = _faithful(tmp_path, [("k0", _FILE_A10)])
    dlg = _dialog(qtbot, project)
    cid = parse_filename(_FILE_A10).condition_id
    dlg.select_condition(cid)
    assert dlg.selected_condition_id() == cid
    with pytest.raises(KeyError):
        dlg.select_condition("cond-absent")


# --- the §9 M4 gate: mis-parsed id re-keys ALL affected molecules + audit ----


def test_misparsed_id_rekeys_all_affected_with_audit(qtbot, tmp_path: Path) -> None:
    # Two molecules share one WRONG (drifted) condition_id — a mis-parse.
    project = _seed(tmp_path, [("k0", _FILE_A10, "cond-wrong"), ("k1", _FILE_A11, "cond-wrong")])
    corrected = ConditionKey(construct_variant="Bla UCKOPSB T-box", ligand="tRNA")
    dlg = _dialog(qtbot, project)

    result = dlg.apply_correction("cond-wrong", corrected)

    assert result is not None
    assert result.n_molecules == 2
    assert result.event == "rekey"  # empty destination -> a plain correction, not a merge
    # ALL affected molecules moved together to the corrected id.
    members = project.molecules_by_condition()
    assert set(members[corrected.condition_id()]) == {"k0", "k1"}
    assert "cond-wrong" not in members
    # A single audit entry recorded the transactional re-key.
    audit = project.read_condition_audit()
    assert audit.shape[0] == 1
    assert C._to_str(audit["event"][0]) == "rekey"
    assert int(audit["n_molecules"][0]) == 2
    assert C._to_str(audit["to_condition_id"][0]) == corrected.condition_id()


def test_noop_correction_writes_nothing(qtbot, tmp_path: Path) -> None:
    key = ConditionKey(construct_variant="A")
    project = _seed(tmp_path, [("k0", _FILE_A10, key.condition_id())])
    dlg = _dialog(qtbot, project)
    # "Correcting" to the same key is a no-op — nothing to re-key, no audit.
    assert dlg.apply_correction(key.condition_id(), key) is None
    assert project.read_condition_audit().shape[0] == 0


# --- the §9 M4 gate: merge is human-confirmed (never silent) -----------------


def test_merge_is_human_confirmed(qtbot, tmp_path: Path) -> None:
    key_a = ConditionKey(construct_variant="A")
    key_b = ConditionKey(construct_variant="B")
    project = _seed(
        tmp_path,
        [("k0", _FILE_A10, key_a.condition_id()), ("k1", _FILE_A11, key_b.condition_id())],
    )

    # Correcting A's id into B (already populated) is a MERGE. Declined -> nothing written.
    declined = _dialog(qtbot, project, confirm_merge=lambda _preview: False)
    assert declined.apply_correction(key_a.condition_id(), key_b) is None
    assert project.read_condition_audit().shape[0] == 0
    assert set(project.molecules_by_condition()[key_a.condition_id()]) == {"k0"}

    # Confirmed -> the two conditions collapse into one, logged as a merge.
    confirmed = _dialog(qtbot, project, confirm_merge=lambda _preview: True)
    result = confirmed.apply_correction(key_a.condition_id(), key_b)
    assert result is not None
    assert result.is_merge
    assert result.event == "merge"
    assert set(project.molecules_by_condition()[key_b.condition_id()]) == {"k0", "k1"}
    audit = project.read_condition_audit()
    assert audit.shape[0] == 1
    assert C._to_str(audit["event"][0]) == "merge"


def test_confirm_merge_callback_receives_preview(qtbot, tmp_path: Path) -> None:
    key_a = ConditionKey(construct_variant="A")
    key_b = ConditionKey(construct_variant="B")
    project = _seed(
        tmp_path,
        [("k0", _FILE_A10, key_a.condition_id()), ("k1", _FILE_A11, key_b.condition_id())],
    )
    seen = {}

    def _confirm(preview):
        seen["is_merge"] = preview.is_merge
        seen["dest"] = tuple(preview.destination_molecule_keys)
        seen["moved"] = preview.molecule_keys
        return True

    dlg = _dialog(qtbot, project, confirm_merge=_confirm)
    dlg.apply_correction(key_a.condition_id(), key_b)
    assert seen["is_merge"] is True
    assert seen["dest"] == ("k1",)
    assert seen["moved"] == ("k0",)


# --- a refused write reports, never escapes the Qt slot (§5.4) ---------------


def test_locked_project_write_reports_error_not_escape(qtbot, tmp_path: Path, monkeypatch) -> None:
    path = _faithful(tmp_path, [("k0", _FILE_A10)]).path
    # A foreign writer holds the single-writer lock.
    holder = Project(path, identity=LockIdentity(host="H", user="u", pid=999))
    holder.acquire_lock()
    try:
        # The dialog acts as a different identity, so its write is refused (§5.4).
        dlg = _dialog(qtbot, Project(path, identity=LockIdentity(host="L", user="l", pid=1)))
        # The core honors the lock (raises)...
        with pytest.raises(LockedError):
            dlg.materialize()
        # ...and the guarded slot surfaces it instead of letting it escape the slot.
        captured: list[Exception] = []
        monkeypatch.setattr(dlg, "_report_error", captured.append)
        dlg._on_materialize()
        assert len(captured) == 1
        assert isinstance(captured[0], LockedError)
    finally:
        holder.release_lock()


def test_a_refused_new_name_gives_the_correction_state_in_words(
    qtbot, tmp_path: Path, monkeypatch
) -> None:
    """The refusal of a new name while the approved factors wait has no name of a state (#2471)."""
    from pyqtgraph.Qt import QtWidgets

    from tether.gui.conditions import ConditionKeyEditor
    from tether.gui.corrected_review import state_words
    from tether.project import correction_states as cs

    project = _faithful(tmp_path, [("k0", _FILE_A10)])
    approver = cs.Actor.person("tester")
    project.acquire_lock()
    try:
        project.sync_conditions()
        for event, values in (
            (cs.CorrectionEvent.FINISH_INITIAL_CURATION, {}),
            (cs.CorrectionEvent.CONFIRM_BLEEDTHROUGH, {"alpha": 0.07, "source": "donly.tether"}),
            (cs.CorrectionEvent.APPROVE, {"gamma": 0.9, "factor_version": "fv1"}),
        ):
            cs.send_event(project, event, approver, **values)
        approved = cs.CorrectionState.CALIBRATION_APPROVED
        assert cs.read_correction_state(project.path).state is approved
        dlg = _dialog(qtbot, project)
        messages: list[str] = []
        monkeypatch.setattr(
            ConditionKeyEditor, "exec", lambda _self: ConditionKey(construct_variant="corrected")
        )
        monkeypatch.setattr(
            QtWidgets.QMessageBox, "warning", lambda _parent, _title, text: messages.append(text)
        )
        before = project.path.read_bytes()

        dlg.table.selectRow(0)
        dlg.name_this_button.click()

        assert project.path.read_bytes() == before  # refused, and nothing is written
        assert len(messages) == 1
        assert f"are frozen in the state “{state_words(approved.value)}”, and" in messages[0]
        assert not [state.value for state in cs.CorrectionState if state.value in messages[0]]
    finally:
        project.release_lock()


def test_retained_dialog_guard_blocks_steal_release_before_each_write(
    qtbot, tmp_path: Path
) -> None:
    from tether.gui.conditions import ConditionValidationDialog
    from tether.project import lock

    project = _faithful(tmp_path, [("k0", _FILE_A10)])
    condition_id = parse_filename(_FILE_A10).condition_id
    project.acquire_lock()
    dlg = ConditionValidationDialog(
        project,
        writer_guard=project._assert_held_lock,
    )
    qtbot.addWidget(dlg.dialog)
    foreign = lock.acquire(
        project.path,
        identity=LockIdentity(host="OTHER-HOST", user="other", pid=999),
        steal=True,
    )
    assert lock.release(project.path, foreign)
    original_members = project.molecules_by_condition()

    with pytest.raises(LockedError):
        dlg.materialize()
    with pytest.raises(LockedError):
        dlg.apply_correction(
            condition_id,
            ConditionKey(construct_variant="corrected"),
        )

    assert project.read_condition_keys() == {}
    assert project.molecules_by_condition() == original_members
    assert project.read_condition_audit().shape[0] == 0


# --- shell wiring ------------------------------------------------------------


def test_shell_conditions_menu_wired_and_reports_no_project(qtbot) -> None:
    from tether.gui.shell import TetherShell

    shell = TetherShell()  # no conditions seam
    qtbot.addWidget(shell.window)
    actions = {a.text(): a for a in shell.conditions_menu.actions()}
    # Trigger the menu action itself, so a disconnected action fails here: with no
    # project the handler reports it (and opens no modal).
    actions["&Conditions…"].trigger()
    assert "load a project" in shell.window.statusBar().currentMessage().lower()


def test_shell_conditions_menu_opens_the_validation_dialog(qtbot, monkeypatch) -> None:
    import tether.gui.conditions as conditions_mod
    from tether.gui.shell import TetherShell

    opened = []

    class _Dialog:
        """Stands in for the modal editor; records what the menu handler passed."""

        def __init__(self, project, *, writer_guard, parent):
            opened.append((project, parent))

        def exec(self):
            return 0

    monkeypatch.setattr(conditions_mod, "ConditionValidationDialog", _Dialog)
    seam = object()
    shell = TetherShell(conditions=seam)
    qtbot.addWidget(shell.window)
    shell.conditions_menu.actions()[0].trigger()
    assert opened == [(seam, shell.window)]
    assert "Conditions validation closed" in shell.window.statusBar().currentMessage()
    shell.close()


@pytest.mark.parametrize("level", ["simple", "expert"])
def test_the_shell_opens_the_dialog_at_its_detail_level_and_the_dialog_follows(
    qtbot, tmp_path: Path, level: str
) -> None:
    """#2039: Conditions… shows the technical terms at Expert, and follows a change while open."""
    from pyqtgraph.Qt import QtCore

    from tether.gui.shell import TetherShell

    project, _named, unnamed, _edited = _with_every_status(tmp_path)
    other = "simple" if level == "expert" else "expert"
    shell = TetherShell(conditions=project)
    qtbot.addWidget(shell.window)
    seen: list[tuple[bool, bool, bool]] = []
    dialogs = []

    def _state(dialog) -> tuple[bool, bool, bool]:
        """Whether the terms show, whether they have text, and whether a row shows its id."""
        row = dialog.row_condition_ids().index(unnamed)
        return (
            dialog.details.isVisible(),
            "dangling" in dialog.details.text(),
            unnamed in dialog.table.item(row, 0).text(),
        )

    def _change_then_close() -> None:
        dialog = shell._active_conditions_dialog
        dialogs.append(dialog)
        try:
            for change in (None, other, level):
                if change is not None:
                    shell.set_detail_level(change)
                seen.append(_state(dialog))
        finally:
            dialog.dialog.reject()  # leave the modal loop on every path

    try:
        shell.set_detail_level(level)
        QtCore.QTimer.singleShot(0, _change_then_close)
        actions = {a.text(): a for a in shell.conditions_menu.actions()}
        actions["&Conditions…"].trigger()  # the real dialog and its modal loop
        at_open = level == "expert"
        assert seen == [(at_open,) * 3, (not at_open,) * 3, (at_open,) * 3]

        # A closed dialog no longer follows, so it does not read the project again.
        shell.set_detail_level(other)
        assert dialogs[0].expert is at_open
    finally:
        shell.close()


# --- plain words, units and pick-lists (#1968) ---------------------------------

#: The technical words that no label, button or message shows at the Simple level.
_TECHNICAL_WORDS = ("dangling", "materialize", "re-keyed", "provisional", "condition row")


def _shown_texts(widget) -> list[str]:
    """Every text a widget tree shows or reads out: labels, buttons, tooltips, table cells."""
    from pyqtgraph.Qt import QtWidgets

    texts = [widget.windowTitle(), widget.toolTip(), widget.accessibleName()]
    for child in widget.findChildren(QtWidgets.QWidget):
        texts += [child.toolTip(), child.accessibleName(), child.whatsThis()]
        if isinstance(child, (QtWidgets.QLabel, QtWidgets.QAbstractButton)):
            texts.append(child.text())
        if isinstance(child, QtWidgets.QLineEdit):
            texts.append(child.placeholderText())
        if isinstance(child, QtWidgets.QTableWidget):
            for column in range(child.columnCount()):
                header = child.horizontalHeaderItem(column)
                texts.append(header.text() if header is not None else "")
            for row in range(child.rowCount()):
                for column in range(child.columnCount()):
                    item = child.item(row, column)
                    texts += [item.text(), item.toolTip()] if item is not None else []
    return texts


def _technical(texts: list[str]) -> list[str]:
    return [t for t in texts if any(word in t.lower() for word in _TECHNICAL_WORDS)]


def _with_every_status(tmp_path: Path) -> tuple[Project, str, str, str]:
    """One named, one not-named-yet and one needs-checking condition."""
    named_file = _FILE_A10
    unnamed_file = "Bla_UCKOPSB_T-box_35pM_tRNA_900nM_010.tif"
    edited_file = _FILE_NM
    project = _faithful(tmp_path, [("k0", named_file), ("k2", edited_file)])
    project.sync_conditions()
    edited = parse_filename(edited_file).condition_id
    with h5py.File(project.path, "r+") as f:
        table = f["conditions"][TABLE]
        rows = table[:]
        index = [C._to_str(c) for c in rows["condition_id"]].index(edited)
        rows["buffer"][index] = "hand-edited"  # the fields no longer hash to the id
        table[:] = rows
    unnamed = parse_filename(unnamed_file).condition_id
    with h5py.File(project.path, "r+") as f:
        table = f["molecules"][TABLE]
        rows = table[:]
        table.resize((len(rows) + 1,))
        extra = rows[:1].copy()
        extra["molecule_id"] = "mol-x"
        extra["molecule_key"] = "kx"
        extra["source_filename"] = "no-witness.tif"  # so nothing can name it from files
        extra["condition_id"] = unnamed
        table[len(rows) :] = extra
    return project, parse_filename(named_file).condition_id, unnamed, edited


def test_simple_level_shows_no_technical_word(qtbot, tmp_path: Path, monkeypatch) -> None:
    """#1968: plain words for the states and the actions at the Simple level."""
    from pyqtgraph.Qt import QtWidgets

    import tether.gui.conditions as conditions_mod

    project, named, unnamed, edited = _with_every_status(tmp_path)
    dlg = _dialog(qtbot, project)
    assert not dlg.expert
    assert {dlg.status_of(named), dlg.status_of(unnamed), dlg.status_of(edited)} == {
        "ok",
        "dangling",
        "inconsistent",
    }
    statuses = {dlg.table.item(r, 2).text() for r in range(dlg.table.rowCount())}
    assert statuses == {"named", "not named yet", "needs checking"}
    row = dlg.row_condition_ids().index(unnamed)
    assert dlg.table.item(row, 0).text() == "Unnamed condition 1"
    assert unnamed not in dlg.table.item(row, 0).text()
    assert dlg.name_from_files_button.text() == "Use the names from the file names"
    assert dlg.name_this_button.text() == "Name this condition…"
    assert dlg.dialog.windowTitle() == "Conditions"
    assert not dlg.details.isVisibleTo(dlg.dialog)

    dlg.select_condition(unnamed)  # the tag row says why it is off, in plain words
    reason = dlg.tags.unavailable_reason()
    assert reason == "Not available: name the selected condition first."
    assert _technical([*_shown_texts(dlg.dialog), reason]) == []

    # The editor the naming button opens, and the messages the dialog can show.
    editors = []
    monkeypatch.setattr(
        conditions_mod.ConditionKeyEditor, "exec", lambda self: editors.append(self) or None
    )
    dlg.name_this_button.click()
    assert len(editors) == 1
    assert _technical(_shown_texts(editors[0].dialog)) == []

    messages: list[str] = []

    def _capture(_parent, title, text, *_args):
        messages.extend([title, text])
        return QtWidgets.QMessageBox.StandardButton.No

    monkeypatch.setattr(QtWidgets.QMessageBox, "information", _capture)
    monkeypatch.setattr(QtWidgets.QMessageBox, "warning", _capture)
    dlg.table.clearSelection()
    dlg.table.setCurrentCell(-1, -1)
    dlg.name_this_button.click()  # nothing selected
    preview = project.preview_rekey(named, project.read_condition_keys()[edited])
    dlg._default_confirm_merge(preview)
    assert len(messages) == 4
    assert _technical(messages) == []
    assert "Join two conditions?" in messages


def test_each_unnamed_condition_shows_a_stable_hint_of_its_files(qtbot, tmp_path: Path) -> None:
    """#2038: the Files column tells unnamed conditions apart, also after one is named."""
    specs = [
        ("k0", "slide_A_007.tif", "cond-a"),
        ("k1", "slide_B_001.tif", "cond-b"),
        ("k2", "slide_B_001.tif", "cond-b"),  # a second molecule of the same movie
        ("k3", "slide_C_003.tif", "cond-c"),
        ("k4", "slide_C_001.tif", "cond-c"),
        ("k5", "slide_C_002.tif", "cond-c"),
        ("k6", "", "cond-d"),
    ]
    dlg = _dialog(qtbot, _seed(tmp_path, specs))
    files = dlg._COLUMNS.index("Files")

    def shown() -> dict[str, tuple[str, str]]:
        table = dlg.table
        return {
            cid: (table.item(row, 0).text(), table.item(row, files).text())
            for row, cid in enumerate(dlg.row_condition_ids())
        }

    before = shown()
    assert before == {
        "cond-a": ("Unnamed condition 1", "slide_A_007.tif"),
        "cond-b": ("Unnamed condition 2", "slide_B_001.tif"),
        "cond-c": ("Unnamed condition 3", "slide_C_003.tif and 2 more"),
        "cond-d": ("Unnamed condition 4", "file name not recorded"),
    }
    assert not dlg.table.isColumnHidden(files)
    assert dlg.table.horizontalHeader().visualIndex(files) == 1  # beside the condition

    # Naming one condition moves the numbers of the others, and no hint.
    key = ConditionKey(construct_variant="A")
    dlg.apply_correction("cond-a", key)
    after = shown()
    assert after.pop(key.condition_id()) == ("A", "")
    assert after["cond-b"][0] == "Unnamed condition 1"
    assert {cid: hint for cid, (_, hint) in after.items()} == {
        cid: hint for cid, (_, hint) in before.items() if cid != "cond-a"
    }


def test_the_file_hint_counts_movies_that_share_a_file_name(qtbot, tmp_path: Path) -> None:
    """#2038: two movies of two folders can have one file name, and both count."""
    project = _seed(tmp_path, [("k0", "movie.tif", "cond-a"), ("k1", "movie.tif", "cond-a")])
    with h5py.File(project.path, "r+") as f:
        table = f["molecules"][TABLE]
        rows = table[:]
        rows["movie_id"] = ["mov-1", "mov-2"]
        table[:] = rows
    dlg = _dialog(qtbot, project)
    assert dlg.table.item(0, dlg._COLUMNS.index("Files")).text() == "movie.tif and 1 more"


def test_the_files_column_is_hidden_when_every_condition_has_a_name(qtbot, tmp_path: Path) -> None:
    """#2038: the hint is for a condition with no name, so the column goes with the last one."""
    dlg = _dialog(qtbot, _faithful(tmp_path, [("k0", _FILE_A10), ("k1", _FILE_NM)]))
    files = dlg._COLUMNS.index("Files")
    assert not dlg.table.isColumnHidden(files)
    dlg.materialize()
    assert dlg.table.isColumnHidden(files)


def test_expert_level_keeps_the_technical_terms_in_one_table(qtbot, tmp_path: Path) -> None:
    """#1968: the technical term is in the details at the Expert level."""
    from tether.gui.conditions import ConditionValidationDialog

    project, _named, unnamed, _edited = _with_every_status(tmp_path)
    dlg = ConditionValidationDialog(project, expert=True)
    qtbot.addWidget(dlg.dialog)
    assert dlg.details.isVisibleTo(dlg.dialog)
    details = dlg.details.text()
    for word in ("dangling", "materialize", "re-key", "inconsistent"):
        assert word in details
    row = dlg.row_condition_ids().index(unnamed)
    assert unnamed in dlg.table.item(row, 0).text()
    assert dlg.table.item(row, 2).text() == "not named yet (dangling)"

    dlg.set_expert(False)  # back to Simple, with no restart of the dialog
    assert not dlg.details.isVisibleTo(dlg.dialog)
    assert dlg.details.text() == ""
    assert dlg.table.item(row, 2).text() == "not named yet"


def test_each_field_shows_its_unit_and_offers_the_project_values(
    qtbot, tmp_path: Path, monkeypatch
) -> None:
    """#1968: units beside the fields, and pick-lists of the values already used."""
    from pyqtgraph.Qt import QtWidgets

    import tether.gui.conditions as conditions_mod

    project = _faithful(tmp_path, [("k0", _FILE_A10), ("k2", _FILE_NM)])
    project.sync_conditions()
    dlg = _dialog(qtbot, project)
    editors = []
    monkeypatch.setattr(
        conditions_mod.ConditionKeyEditor, "exec", lambda self: editors.append(self) or None
    )
    dlg.select_condition(parse_filename(_FILE_A10).condition_id)
    dlg.name_this_button.click()
    (ed,) = editors

    def items(attr: str) -> list[str]:
        combo = ed.pick_list(attr)
        return [combo.itemText(i) for i in range(combo.count())]

    assert items("construct_variant") == sorted(
        {parse_filename(f).key.construct_variant for f in (_FILE_A10, _FILE_NM)}, key=str.casefold
    )
    assert items("ligand") == ["tRNA"]
    assert items("ligand_concentration") == ["600"]
    assert items("ligand_concentration_unit") == ["nM"]
    assert items("buffer") == []  # nothing used yet: an empty list, never an invented value

    # The units, beside their fields; the concentration's unit is its own field.
    assert ed.unit_text("temperature_c") == "°C"
    assert ed.unit_text("laser_power") == "mW"
    assert ed.unit_text("ligand_concentration") == "nM"
    assert ed.unit_text("dye") == ""
    shown = {label.text() for label in ed.dialog.findChildren(QtWidgets.QLabel)}
    assert {"°C", "mW"} <= shown
    assert "Temperature (°C)" not in shown

    # Picking a value fills the field with exactly that text; the key reads it.
    ed.field("ligand_concentration_unit").setText("")
    ed.pick_list("ligand_concentration_unit").setCurrentIndex(0)
    assert ed.field("ligand_concentration_unit").text() == "nM"
    assert ed.key().ligand_concentration_unit == "nM"
    # Completion is a popup, never inline: inline would select the rest of "600" after "6".
    completer = ed.pick_list("ligand_concentration").completer()
    assert completer.completionMode() == QtWidgets.QCompleter.CompletionMode.PopupCompletion


def test_a_new_editor_starts_blank_even_with_values_to_offer(qtbot) -> None:
    """#1968: a pick-list does not fill its field by itself, so a blank stays absent."""
    from tether.gui.conditions import ConditionKeyEditor

    ed = ConditionKeyEditor(completions={"dye": ["Cy3"], "temperature_c": ["25"]})
    qtbot.addWidget(ed.dialog)
    assert ed.field("dye").text() == ""
    assert ed.key() == ConditionKey()


# --- the width of the window (#2271) -------------------------------------------


@pytest.fixture
def _screen_size(monkeypatch):
    """Give every screen an available size: the headless one is only 800 px wide."""
    from pyqtgraph.Qt import QtCore, QtGui

    def _set(width: int, height: int) -> None:
        size = QtCore.QSize(width, height)
        monkeypatch.setattr(QtGui.QScreen, "availableSize", lambda _screen: size)

    return _set


def _shown(qtbot, project, *, expert: bool):
    """The dialog on the screen, in the style that the application installs (#2491)."""
    from tether.gui import theme
    from tether.gui.conditions import ConditionValidationDialog

    theme.install()
    dlg = ConditionValidationDialog(project, expert=expert)
    qtbot.addWidget(dlg.dialog)
    with qtbot.waitExposed(dlg.dialog):
        dlg.dialog.show()
    return dlg


@pytest.mark.parametrize("rows", ["few", "many"])
@pytest.mark.parametrize("expert", [False, True])
def test_the_window_opens_wide_enough_for_its_table(
    qtbot, tmp_path: Path, _screen_size, expert: bool, rows: str
) -> None:
    """#2271: no column is cut at Simple or at Expert, also beside a vertical scroll bar."""
    _screen_size(1920, 1080)
    if rows == "few":
        project = _with_every_status(tmp_path)[0]
    else:
        files = [f"Bla_UCKOPSB_T-box_35pM_tRNA_{n}nM_010.tif" for n in range(100, 130)]
        project = _faithful(tmp_path, [(f"k{i}", name) for i, name in enumerate(files)])
        project.sync_conditions()
    dlg = _shown(qtbot, project, expert=expert)
    assert (dlg.table.verticalScrollBar().maximum() > 0) is (rows == "many")
    assert dlg.table.horizontalScrollBar().maximum() == 0
    assert dlg.table.horizontalHeader().length() <= dlg.table.viewport().width()


def test_a_very_long_name_keeps_the_window_on_its_screen(
    qtbot, tmp_path: Path, _screen_size
) -> None:
    """#2271: the window stops at the width of its screen, and the table scrolls to Status."""
    _screen_size(700, 600)
    project = _faithful(tmp_path, [("k0", _FILE_A10.replace("UCKOPSB", "U" * 300))])
    project.sync_conditions()
    dlg = _shown(qtbot, project, expert=False)
    assert dlg.dialog.width() == 700 - 16  # the borders of the window
    status = dlg.table.item(0, 2)
    assert status.text() == "named"
    assert not dlg.table.viewport().rect().contains(dlg.table.visualItemRect(status))
    bar = dlg.table.horizontalScrollBar()
    bar.setValue(bar.maximum())
    assert dlg.table.viewport().rect().contains(dlg.table.visualItemRect(status))


@pytest.mark.parametrize("width", [520, 900])
def test_a_width_the_user_sets_is_kept_while_the_window_is_open(
    qtbot, tmp_path: Path, _screen_size, width: int
) -> None:
    """#2271: an edit and a change of the detail level redraw the table, not the width."""
    _screen_size(1920, 1080)
    project, named, _unnamed, _edited = _with_every_status(tmp_path)
    dlg = _shown(qtbot, project, expert=False)
    dlg.dialog.resize(width, dlg.dialog.height())
    dlg.apply_correction(named, ConditionKey(construct_variant="A much longer name " * 8))
    assert dlg.dialog.width() == width
    dlg.set_expert(True)
    assert dlg.dialog.width() == width
