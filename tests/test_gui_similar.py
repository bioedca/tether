# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""The application finds the traces like the selected one (#641, PRD §7.5).

"Find traces like these". The rules under test, one or more tests each, on the acceptance
criteria of #641:

1. The key ``F`` and **Curation → Find similar traces** list what ``similar_traces``, and so
   ``similar_molecules``, returns for the selected molecule and the scope, with each
   distance, curation state and category. The header names the features of the distance.
2. The scope box searches the molecule's condition in this project instead of its movie.
3. A click on a result shows its trace, and a curation key acts on it. **Back to the list**
   and closing the search select the molecule the curator left again, with its filter; the
   list's order is unchanged.
4. A category assigned to several results, after a confirmation that states the count, is
   stored for each, with one audit row for each molecule; a "No" writes nothing. A write
   that fails names its molecule and the category stored for it, and a molecule that has no
   undo step is named (#1898).
5. With no feature values, the dock and the status say why there is no result.

And the rules of #1967, which computes the feature values from the application:

6. On a project with no feature values, the Similar traces dock and the Ranker dock say so in
   plain words and offer **Compute now**, which fills them; **Find similar traces** then
   returns molecules (the tutorial movie, extracted as the tutorial does).
7. The values are equal to those of a direct call of ``compute_features``; the job reports
   its progress, and a stop or a **Cancel** writes nothing.
8. The ``compute-feature-values`` command is registered and has a command-line route.
9. No text the docks or the status show names a Python function.
10. When **Compute now** has written values, a shown search that had succeeded runs again on
    the new table; a cancel or a failure leaves it as it is (#2068).

All tests run headless over real ``.tether`` stores (``ranked_store`` of
``tests/test_services_ranking.py``, and the tutorial movie of ``docs/tutorial``).
"""

from __future__ import annotations

import importlib.util
import shutil
from pathlib import Path

import pytest

pytest.importorskip("h5py")
pytest.importorskip("sklearn")

from test_services_ranking import ranked_store  # noqa: E402

_HAS_QT = all(importlib.util.find_spec(m) is not None for m in ("pyqtgraph", "PySide6"))
_needs_qt = pytest.mark.skipif(not _HAS_QT, reason="pyqtgraph/PySide6 not installed")
pytestmark = [pytest.mark.gui, _needs_qt]

CATEGORIES = ["bound", "free"]


def _text(value: object) -> str:
    return value.decode() if isinstance(value, bytes) else str(value)


@pytest.fixture
def shell(qapp, qtbot):
    from tether.gui.shell import TetherShell

    s = TetherShell()
    qtbot.addWidget(s.window)
    yield s
    s.close()


def _store(tmp_path, **kwargs):
    project, keys = ranked_store(tmp_path, **kwargs)
    project.sync_conditions()
    for condition_id in project.molecules_by_condition():
        project.set_category_list(condition_id, CATEGORIES)
    return project, keys


def _open(qtbot, shell, path) -> None:
    assert shell.load_project(path) is not None
    qtbot.waitUntil(lambda: not shell.ranker_busy, timeout=20000)


def _press(qtbot, shell, key) -> None:
    shell.molecule_list.setFocus()
    qtbot.keyClick(shell.molecule_list, key)


def _ids(path) -> list[str]:
    from tether.imaging.extract import read_molecules

    return [_text(m) for m in read_molecules(path)["molecule_id"]]


def _column(path, name) -> list[str]:
    from tether.imaging.extract import read_molecules

    return [_text(m) for m in read_molecules(path)[name]]


# --- 1. the key, the menu and the result -----------------------------------------------------


def test_the_f_key_lists_similar_molecules_for_the_selected_molecule(
    qtbot, shell, tmp_path
) -> None:
    from pyqtgraph.Qt import QtCore

    from tether.project.features import similar_molecules

    project, _ = _store(tmp_path, movies=2)
    _open(qtbot, shell, project.path)
    shell.molecule_list.setCurrentRow(2)
    store_row = shell.list_store_rows[2]
    _press(qtbot, shell, QtCore.Qt.Key.Key_F)

    result = shell.similar_result
    assert result is not None and result.reason is None and result.row == store_row
    ids, movies = _ids(project.path), _column(project.path, "movie_id")
    expected = [
        n
        for n in similar_molecules(project.path, ids[store_row])
        if movies[ids.index(n.molecule_id)] == movies[store_row]
    ]
    assert [h.molecule_id for h in result.results] == [n.molecule_id for n in expected]

    panel = shell.similar_panel
    rows = panel.rows()
    assert len(rows) == len(expected)
    # Each result has the name its row shows in the list, which names an unnamed trace by
    # its /molecules row, not by its place in the ranker's order.
    listed = [shell.molecule_list.item(i).text().split(" · ")[0] for i in range(len(shell._traces))]
    assert shell.list_store_rows != tuple(sorted(shell.list_store_rows))  # the ranker reordered
    for cells, hit, n in zip(rows, result.results, expected, strict=True):
        assert cells[0] == listed[shell._list_row(hit.row)]
        assert cells[1] == f"{n.distance:.3f}"
        assert cells[2] in {"Accepted", "Rejected", "Undecided"}
    assert panel.scope == "movie"
    assert panel.header.startswith(f"Traces like {listed[2]} in its movie")
    assert "Mean apparent E" in panel.header  # the features of the distance are named
    assert shell.molecule_list.currentRow() == 2  # the search moves nothing


def test_the_menu_action_runs_the_same_search(qtbot, shell, tmp_path) -> None:
    project, _ = _store(tmp_path)
    _open(qtbot, shell, project.path)
    shell.molecule_list.setCurrentRow(1)
    shell._act_find_similar.trigger()
    assert shell.similar_result is not None
    assert shell.similar_result.row == shell.list_store_rows[1]
    assert shell.similar_panel.rows()
    assert "Find similar traces" in shell._act_find_similar.text().replace("&", "")


def test_the_search_shows_each_results_state_and_category(qtbot, shell, tmp_path) -> None:
    from pyqtgraph.Qt import QtCore

    from tether.gui.molecule_list import STATE_TEXT

    project, _ = _store(tmp_path)
    _open(qtbot, shell, project.path)
    shell.molecule_list.setCurrentRow(0)
    shell.find_similar()
    first = shell.similar_result.results[0]
    shell.open_similar(0)
    _press(qtbot, shell, QtCore.Qt.Key.Key_2)  # category 2 of the list: "free"
    _press(qtbot, shell, QtCore.Qt.Key.Key_Backspace)  # reject
    # The dock's row follows each write at once, with no new search.
    cells = shell.similar_panel.rows()[0]
    state = shell.molecule_view.state(shell._list_row(first.row))
    assert cells[3] == "free" == state.category
    assert cells[2] == STATE_TEXT[state.curation] == "Rejected"


# --- 2. the scope ------------------------------------------------------------------------------


def test_the_scope_box_searches_the_condition(qtbot, shell, tmp_path) -> None:
    project, _ = _store(tmp_path, movies=2)
    _open(qtbot, shell, project.path)
    shell.molecule_list.setCurrentRow(0)
    shell.find_similar()
    assert len(shell.similar_panel.rows()) == 9
    box = shell.similar_panel.scope_box
    box.setCurrentIndex(box.findData("condition"))
    box.activated.emit(box.currentIndex())
    assert shell.similar_result.scope == "condition"
    assert len(shell.similar_panel.rows()) == 19
    assert "its condition in this project" in shell.similar_panel.header
    assert shell.molecule_list.currentRow() == 0
    # The next search keeps the scope the dock shows.
    shell.find_similar()
    assert shell.similar_result.scope == "condition"


def test_the_header_counts_the_molecules_with_no_distance() -> None:
    from tether.gui.similar_panel import header_text

    def last_line(n: int) -> str:
        return header_text("mol-0", "movie", count=4, features=["SNR"], n_unsearchable=n).split(
            "\n"
        )[-1]

    end = "a missing or undefined feature value, so no distance, and"
    assert last_line(1) == f"1 molecule has {end} is not listed."
    assert last_line(2) == f"2 molecules have {end} are not listed."
    assert "distance, and" not in last_line(0)


def _pick_scope(shell, scope: str) -> None:
    """Choose ``scope`` in the scope box, as a click on its entry does."""
    box = shell.similar_panel.scope_box
    box.setCurrentIndex(box.findData(scope))
    box.activated.emit(box.currentIndex())


def test_the_scope_box_names_the_scope_of_the_result_after_a_failed_search(
    qtbot, shell, tmp_path, monkeypatch
) -> None:
    """The old result stays after a failed search, so its scope does too (#1898)."""
    from tether.services import ranking

    project, _ = _store(tmp_path, movies=2)
    _open(qtbot, shell, project.path)
    shell.molecule_list.setCurrentRow(0)
    shell.find_similar()
    panel = shell.similar_panel
    rows, header = panel.rows(), panel.header

    def unreadable(*_args, **_kwargs):
        raise OSError("the project cannot be read")

    with monkeypatch.context() as patch:
        patch.setattr(ranking, "similar_traces", unreadable)
        _pick_scope(shell, "condition")
    assert shell.status_message == "Find similar failed: the project cannot be read"
    assert panel.scope == shell.similar_result.scope == "movie"
    assert (panel.rows(), panel.header) == (rows, header)
    # The same choice searches again once the project can be read.
    _pick_scope(shell, "condition")
    assert panel.scope == shell.similar_result.scope == "condition"
    assert len(panel.rows()) == 19


# --- 3. open a result, curate it, and go back --------------------------------------------------


def test_a_result_shows_its_trace_takes_the_keys_and_back_returns(qtbot, shell, tmp_path) -> None:
    from pyqtgraph.Qt import QtCore

    from tether.services.curation import curation_snapshot

    project, _ = _store(tmp_path)
    _open(qtbot, shell, project.path)
    order = shell.list_store_rows
    shell.molecule_list.setCurrentRow(4)
    left = shell._traces[4].molecule_key
    shell.find_similar()
    hit = shell.similar_result.results[0]

    assert shell.open_similar(0)
    assert shell.molecule_list.currentRow() == shell._list_row(hit.row)
    assert shell._trace_dock is not None
    assert shell._traces[shell.molecule_list.currentRow()].molecule_key == hit.molecule_key
    _press(qtbot, shell, QtCore.Qt.Key.Key_Space)  # accept the result
    assert curation_snapshot(project.path, hit.molecule_key).label > 0
    assert shell.similar_panel.rows()  # the result stays

    shell.similar_panel.back_button.click()
    assert shell._traces[shell.molecule_list.currentRow()].molecule_key == left
    assert shell.list_store_rows == order


def test_closing_the_search_gives_the_list_its_place_and_filter_back(
    qtbot, shell, tmp_path
) -> None:
    from tether.gui.molecule_list import FILTER_ALL

    project, _ = _store(tmp_path)
    _open(qtbot, shell, project.path)
    order = shell.list_store_rows
    view = shell.molecule_view
    view.set_filter("undecided")
    row = next(i for i in range(len(shell._traces)) if view.shown(i))
    shell.molecule_list.setCurrentRow(row)
    shell.find_similar()
    result = shell.similar_result
    hidden = next(i for i, h in enumerate(result.results) if not view.shown(shell._list_row(h.row)))

    assert shell.open_similar(hidden)  # a hidden result: the list shows all first
    assert view.filter_key == FILTER_ALL
    shell.similar_panel.close_button.click()

    assert view.filter_key == "undecided"
    assert shell.molecule_list.currentRow() == row
    assert shell.list_store_rows == order
    assert shell.similar_result is None
    assert shell._similar_dock.isHidden()


def test_the_curation_keys_act_from_a_floating_dock(qtbot, shell, tmp_path) -> None:
    from pyqtgraph.Qt import QtCore, QtGui

    from tether.services.curation import curation_snapshot

    project, _ = _store(tmp_path)
    _open(qtbot, shell, project.path)
    shell.molecule_list.setCurrentRow(0)
    shell.find_similar()
    hit = shell.similar_result.results[0]
    shell.open_similar(0)
    dock = shell._similar_dock
    space = QtGui.QKeyEvent(
        QtCore.QEvent.Type.KeyPress, QtCore.Qt.Key.Key_Space, QtCore.Qt.KeyboardModifier.NoModifier
    )
    dock.setFloating(True)
    try:
        assert dock.window() is dock  # floated: its own top-level window
        table = shell.similar_panel.table
        consumed = shell._event_filter.filter_event(table, space, focus_widget=table)
    finally:
        dock.setFloating(False)
    assert consumed
    assert curation_snapshot(project.path, hit.molecule_key).label > 0


def test_a_search_from_a_result_keeps_the_first_place(qtbot, shell, tmp_path) -> None:
    project, _ = _store(tmp_path)
    _open(qtbot, shell, project.path)
    shell.molecule_list.setCurrentRow(5)
    left = shell._traces[5].molecule_key
    shell.find_similar()
    shell.open_similar(0)
    shell.find_similar()  # "like this one" from the result
    assert shell.similar_result.row == shell.list_store_rows[shell.molecule_list.currentRow()]
    shell.close_similar()
    assert shell._traces[shell.molecule_list.currentRow()].molecule_key == left


# --- 4. the bulk category ----------------------------------------------------------------------


def _answer(monkeypatch, answer: str) -> list[str]:
    from pyqtgraph.Qt import QtWidgets

    asked: list[str] = []

    def question(_parent, _title, text, *_args, **_kwargs):
        asked.append(text)
        return getattr(QtWidgets.QMessageBox.StandardButton, answer)

    monkeypatch.setattr(QtWidgets.QMessageBox, "question", staticmethod(question))
    return asked


def test_a_category_for_several_results_is_stored_with_one_audit_row_each(
    qtbot, shell, tmp_path, monkeypatch
) -> None:
    from tether.project.molecule_edits import read_molecule_audit
    from tether.services.curation import stored_molecules

    project, _ = _store(tmp_path)
    _open(qtbot, shell, project.path)
    shell.molecule_list.setCurrentRow(0)
    shell.find_similar()
    panel = shell.similar_panel
    assert [panel.category_box.itemText(i) for i in range(panel.category_box.count())] == (
        CATEGORIES
    )
    panel.select([0, 2, 3])
    assert panel.selected() == [0, 2, 3]
    picked = [shell.similar_result.results[i] for i in (0, 2, 3)]
    audit_before = read_molecule_audit(project.path).shape[0]
    asked = _answer(monkeypatch, "Yes")
    panel.category_box.setCurrentIndex(CATEGORIES.index("bound"))
    panel.assign_button.click()

    assert asked == ["Assign category bound to 3 molecules?"]
    for hit in picked:
        assert [m.category for m in stored_molecules(project.path, hit.molecule_key)] == ["bound"]
        assert shell.molecule_view.state(shell._list_row(hit.row)).category == "bound"
    audit = read_molecule_audit(project.path)[audit_before:]
    assert sorted(_text(k) for k in audit["molecule_key"]) == sorted(h.molecule_key for h in picked)
    assert [panel.rows()[i][3] for i in (0, 2, 3)] == ["bound"] * 3
    assert shell.status_message == "Category bound set for 3 molecules"
    # Each molecule is one step on the undo list.
    assert shell.undo()
    last = picked[-1]
    assert [m.category for m in stored_molecules(project.path, last.molecule_key)] == [""]


def test_no_to_the_confirmation_writes_nothing(qtbot, shell, tmp_path, monkeypatch) -> None:
    from tether.project.molecule_edits import read_molecule_audit

    project, _ = _store(tmp_path)
    _open(qtbot, shell, project.path)
    shell.molecule_list.setCurrentRow(0)
    shell.find_similar()
    before = read_molecule_audit(project.path).shape[0]
    asked = _answer(monkeypatch, "No")
    assert shell.assign_similar_category("free", [0, 1]) == 0
    assert asked == ["Assign category free to 2 molecules?"]
    assert read_molecule_audit(project.path).shape[0] == before
    assert shell.status_message == "Category assignment cancelled"


def _search_three(qtbot, shell, tmp_path):
    """A search with results 0, 2 and 3 picked -> ``(project, hits, their names)``."""
    project, _ = _store(tmp_path)
    _open(qtbot, shell, project.path)
    shell.molecule_list.setCurrentRow(0)
    shell.find_similar()
    shell.similar_panel.select([0, 2, 3])
    hits = [shell.similar_result.results[i] for i in (0, 2, 3)]
    return project, hits, [shell.similar_panel.rows()[i][0] for i in (0, 2, 3)]


def _stored_category(project, hit) -> str:
    from tether.services.curation import stored_molecules

    (stored,) = stored_molecules(project.path, hit.molecule_key)
    return stored.category


def _fail_category_write(monkeypatch, key: str, *, stores: bool) -> None:
    """The category write of ``key`` raises, after it stored the category if ``stores``."""
    from tether.project import Project

    real = Project.set_category

    def write(self, molecule_key, *args, **kwargs):
        if molecule_key != key:
            return real(self, molecule_key, *args, **kwargs)
        if stores:
            real(self, molecule_key, *args, **kwargs)
        raise OSError("the disk is full.")

    monkeypatch.setattr(Project, "set_category", write)


@pytest.mark.parametrize("stores", [False, True])
def test_a_bulk_category_that_stops_names_the_molecule_and_its_stored_category(
    qtbot, shell, tmp_path, monkeypatch, stores
) -> None:
    """The dock shows what is stored for the molecule whose write failed (#1898)."""
    from tether.gui.messages import Level

    project, hits, names = _search_three(qtbot, shell, tmp_path)
    project.set_category(hits[1].molecule_key, "free")  # not in the list's own state yet
    _fail_category_write(monkeypatch, hits[1].molecule_key, stores=stores)

    assert shell.assign_similar_category("bound", confirm=False) == 1
    now = "bound" if stores else "free"
    assert [_stored_category(project, hit) for hit in hits] == ["bound", now, ""]
    assert [shell.similar_panel.rows()[i][3] for i in (0, 2, 3)] == ["bound", now, ""]
    assert shell.molecule_view.state(shell._list_row(hits[1].row)).category == now
    # A write that stored the category and then failed is no step of the undo list.
    end = f". Edit > Undo cannot take the category back for {names[1]}" if stores else ""
    assert shell.status_message == (
        f"Category assignment stopped at {names[1]}, after 1 of 3 molecules. "
        f"Its stored category is {now}. Cause: the disk is full{end}"
    )
    assert shell.messages.latest.level is Level.ERROR
    monkeypatch.undo()
    assert shell.undo()  # the molecule before it still has its step
    assert [_stored_category(project, hit) for hit in hits] == ["", now, ""]


def test_a_bulk_category_that_stops_says_when_the_molecule_has_none(
    qtbot, shell, tmp_path, monkeypatch
) -> None:
    project, hits, names = _search_three(qtbot, shell, tmp_path)
    _fail_category_write(monkeypatch, hits[0].molecule_key, stores=False)
    assert shell.assign_similar_category("bound", confirm=False) == 0
    assert shell.status_message == (
        f"Category assignment stopped at {names[0]}, after 0 of 3 molecules. "
        "It has no category. Cause: the disk is full"
    )
    assert [_stored_category(project, hit) for hit in hits] == [""] * 3


def _fail_reads(monkeypatch, key: str, calls: set[int]) -> None:
    """The reads of the rows of ``key`` alone fail whose number, from 1, is in ``calls``."""
    from tether.gui import shell as shell_module

    real = shell_module.stored_rows
    count = 0

    def read(path, keys):
        nonlocal count
        if tuple(keys) == (key,):
            count += 1
            if count in calls:
                raise OSError("the project cannot be read")
        return real(path, keys)

    monkeypatch.setattr(shell_module, "stored_rows", read)


def test_a_bulk_category_that_stops_says_when_the_stored_one_cannot_be_read(
    qtbot, shell, tmp_path, monkeypatch
) -> None:
    project, hits, names = _search_three(qtbot, shell, tmp_path)
    _fail_category_write(monkeypatch, hits[0].molecule_key, stores=True)
    _fail_reads(monkeypatch, hits[0].molecule_key, {2, 3})  # both reads after the write
    assert shell.assign_similar_category("bound", confirm=False) == 0
    # The write can have stored the category, and it has no undo step then.
    assert shell.status_message == (
        f"Category assignment stopped at {names[0]}, after 0 of 3 molecules. "
        f"The stored category of {names[0]} cannot be read. Cause: the disk is full. "
        f"Edit > Undo cannot take the category back for {names[0]}"
    )
    # The list reads its states again once the project can be read, and the dock follows.
    qtbot.waitUntil(lambda: shell.similar_panel.rows()[0][3] == "bound", timeout=20000)


def test_a_bulk_category_that_stops_between_two_rows_of_one_key_says_so(
    qtbot, shell, tmp_path, monkeypatch
) -> None:
    """Rows can share a key, and a failed write can have changed only the first (#1898)."""
    import h5py

    from tether.project import Project

    project, _ = _store(tmp_path)

    def set_field(row: int, field: str, value: str) -> None:
        with h5py.File(project.path, "r+") as f:
            table = f["molecules"]["table"]
            record = table[row]
            record[field] = value
            table[row] = record

    set_field(4, "molecule_key", _column(project.path, "molecule_key")[2])
    _open(qtbot, shell, project.path)
    shell.molecule_list.setCurrentRow(shell._list_row(0))
    shell.find_similar()
    index = next(i for i, hit in enumerate(shell.similar_result.results) if hit.row == 4)
    first = next(i for i, hit in enumerate(shell.similar_result.results) if hit.row == 2)

    def write(self, *_args, **_kwargs):
        set_field(2, "category", "bound")
        raise OSError("the disk is full")

    monkeypatch.setattr(Project, "set_category", write)
    assert shell.assign_similar_category("bound", [index], confirm=False) == 0
    rows = shell.similar_panel.rows()
    assert (rows[first][3], rows[index][3]) == ("bound", "")  # each row as it is stored
    name = rows[index][0]
    assert shell.status_message == (
        f"Category assignment stopped at {name}, after 0 of 1 molecule. "
        "Its 2 stored rows have different categories (bound, none). Cause: the disk is full. "
        f"Edit > Undo cannot take the category back for {name}"
    )


@pytest.mark.parametrize("unread", [1, 2], ids=["before", "after"])
def test_a_bulk_category_names_the_molecules_with_no_undo_step(
    qtbot, shell, tmp_path, monkeypatch, unread
) -> None:
    """A state that cannot be read around the write leaves it with no undo step (#1898)."""
    from tether.gui.messages import Level

    project, hits, names = _search_three(qtbot, shell, tmp_path)
    _fail_reads(monkeypatch, hits[1].molecule_key, {unread})
    _fail_reads(monkeypatch, hits[2].molecule_key, {unread})
    assert shell.assign_similar_category("bound", confirm=False) == 3
    assert [_stored_category(project, hit) for hit in hits] == ["bound"] * 3
    assert shell.status_message == (
        "Category bound set for 3 molecules. "
        f"Edit > Undo cannot take the category back for {names[1]}, {names[2]}"
    )
    assert shell.messages.latest.level is Level.WARNING
    monkeypatch.undo()
    assert shell.undo()
    assert not shell.undo_action.isEnabled()
    assert [_stored_category(project, hit) for hit in hits] == ["", "bound", "bound"]


def test_the_assign_button_waits_for_a_selection(qtbot, shell, tmp_path) -> None:
    project, _ = _store(tmp_path)
    _open(qtbot, shell, project.path)
    shell.molecule_list.setCurrentRow(0)
    shell.find_similar()
    panel = shell.similar_panel
    assert not panel.assign_button.isEnabled()
    panel.select([1])
    assert panel.assign_button.isEnabled()
    assert shell.assign_similar_category("not-a-category", [1], confirm=False) == 0
    assert "not in the condition's list" in shell.status_message


def _offered(shell) -> list[str]:
    box = shell.similar_panel.category_box
    return [box.itemText(i) for i in range(box.count())]


def _editor(shell, monkeypatch):
    """Open the category editor of the selected molecule, its modal loop replaced."""
    from tether.gui.category_editor import CategoryEditor

    monkeypatch.setattr(CategoryEditor, "exec", lambda self: None)
    editor = shell.show_category_editor()
    assert editor is not None
    return editor


def test_the_category_box_follows_the_editor_and_undo(qtbot, shell, tmp_path, monkeypatch) -> None:
    """A list change keeps the selected results and the chosen category (#1893)."""
    project, _ = _store(tmp_path)
    _open(qtbot, shell, project.path)
    shell.molecule_list.setCurrentRow(0)
    shell.find_similar()
    panel = shell.similar_panel
    panel.select([1, 3])
    panel.category_box.setCurrentIndex(CATEGORIES.index("free"))
    editor = _editor(shell, monkeypatch)

    editor.name_field.setText("blinking")
    assert editor.add().ok
    assert _offered(shell) == ["bound", "free", "blinking"]
    assert panel.category_box.currentText() == "free"

    # The chosen category stays chosen under its new name, which can be assigned.
    editor.select("free")
    editor.name_field.setText("unbound")
    assert editor.rename().ok
    assert _offered(shell) == ["bound", "unbound", "blinking"]
    assert panel.category_box.currentText() == "unbound"
    assert panel.selected() == [1, 3]
    _answer(monkeypatch, "Yes")
    panel.assign_button.click()
    assert [panel.rows()[i][3] for i in (1, 3)] == ["unbound"] * 2
    assert shell.undo() and shell.undo()  # one step for each molecule

    editor.select("unbound")
    assert editor.move(-1).ok
    assert _offered(shell) == ["unbound", "bound", "blinking"]
    assert panel.category_box.currentText() == "unbound"

    editor.select("bound")
    assert editor.remove().ok
    assert _offered(shell) == ["unbound", "blinking"]

    assert shell.undo()  # the removal
    assert _offered(shell) == ["unbound", "bound", "blinking"]
    assert shell.redo()
    assert _offered(shell) == ["unbound", "blinking"]
    assert panel.category_box.currentText() == "unbound"
    assert panel.selected() == [1, 3]


def test_the_assign_button_follows_the_category_list(qtbot, shell, tmp_path, monkeypatch) -> None:
    """The button is on while the list has a name and results are selected (#1893)."""
    project, _ = _store(tmp_path)
    for condition_id in project.molecules_by_condition():
        project.set_category_list(condition_id, [])
    _open(qtbot, shell, project.path)
    shell.molecule_list.setCurrentRow(0)
    shell.find_similar()
    panel = shell.similar_panel
    panel.select([0, 2])
    assert _offered(shell) == [] and not panel.assign_button.isEnabled()
    editor = _editor(shell, monkeypatch)

    editor.name_field.setText("static")
    assert editor.add().ok
    assert _offered(shell) == ["static"] and panel.assign_button.isEnabled()
    panel.select([])
    assert not panel.assign_button.isEnabled()
    panel.select([0, 2])
    assert editor.remove().ok
    assert _offered(shell) == [] and not panel.assign_button.isEnabled()
    assert panel.selected() == [0, 2]


def test_a_category_edit_without_a_search_or_of_another_condition(
    qtbot, shell, tmp_path, monkeypatch
) -> None:
    """The box shows the searched condition's list, and nothing once the search closed."""
    project, _ = _store(tmp_path)
    _open(qtbot, shell, project.path)
    shell.molecule_list.setCurrentRow(0)
    editor = _editor(shell, monkeypatch)
    editor.name_field.setText("before")
    assert editor.add().ok  # no dock yet
    shell.find_similar()
    assert _offered(shell) == [*CATEGORIES, "before"]
    # An edit bound to a condition that was not searched leaves the box alone.
    shell._category_done(["other"], "Category 1 (other) added")
    assert _offered(shell) == [*CATEGORIES, "before"]
    shell.close_similar()
    editor.name_field.setText("after")
    assert editor.add().ok
    assert _offered(shell) == []


def test_a_rename_that_stops_part_way_still_shows_the_new_list(
    qtbot, shell, tmp_path, monkeypatch
) -> None:
    from tether.project import Project

    project, keys = _store(tmp_path)
    project.set_category(keys[0], "free")
    _open(qtbot, shell, project.path)
    shell.molecule_list.setCurrentRow(0)
    shell.find_similar()
    editor = _editor(shell, monkeypatch)

    def refuse(*_args, **_kwargs):
        raise OSError("the disk is full")

    monkeypatch.setattr(Project, "set_category", refuse)
    editor.select("free")
    editor.name_field.setText("unbound")
    edit = editor.rename()
    assert not edit.ok and "still have" in edit.message
    assert _offered(shell) == ["bound", "unbound"] == list(edit.names)


# --- 5. no result ------------------------------------------------------------------------------


def test_no_feature_values_says_why(qtbot, shell, tmp_path) -> None:
    project, _ = _store(tmp_path, features=False)
    _open(qtbot, shell, project.path)
    shell.molecule_list.setCurrentRow(0)
    result = shell.find_similar()
    assert result is not None and result.results == ()
    assert "no feature values" in shell.similar_panel.header
    assert shell.similar_panel.rows() == []
    # What happened, why, and what to do next (#1924), with the action that does it (#1967).
    what, why, todo = shell.similar_panel.header.splitlines()
    # No search was possible, so it does not say that there are no similar traces (#2142).
    assert what == "No search ran for mol-0."
    assert why == "Why: the project has no feature values."
    assert todo == "What to do: press Compute now to compute them."
    assert shell.status_message == (
        f"Find similar: {what} The project has no feature values. "
        "Press Compute now to compute them."
    )
    # The function's name is in the details of the message, for the log.
    assert "compute_features" in shell.messages.latest.details[0]
    assert "compute_features" not in shell.similar_panel.header
    assert "compute_features" not in shell.status_message
    assert "Compute now" in shell.similar_panel.header
    assert not shell.similar_panel.compute_button.isHidden()


def test_the_header_of_a_search_that_could_not_run_says_why() -> None:
    from tether.gui.similar_panel import header_text

    text = header_text("mol-0", "condition", count=0, features=(), reason="it has no condition")
    assert text == "No search ran for mol-0: it has no condition."


def test_no_project_says_so(qtbot, shell) -> None:
    assert shell.find_similar() is None
    assert shell.status_message.startswith("Find similar unavailable")


# --- 6 to 9. compute the feature values from the application (#1967) -------------------------

_ROOT = Path(__file__).resolve().parents[1]
TUTORIAL_MOVIE = _ROOT / "docs" / "tutorial" / "data" / "tutorial_movie.tif"


def _tutorial_project(tmp_path, monkeypatch) -> Path:
    """Extract the tutorial movie as ``docs/tutorial.md`` does: a project with no values."""
    from tether.cli import main

    shutil.copyfile(TUTORIAL_MOVIE, tmp_path / "tutorial_movie.tif")
    monkeypatch.chdir(tmp_path)
    assert main(["extract", "tutorial_movie.tif", "-o", "tutorial.tether"]) == 0
    return tmp_path / "tutorial.tether"


def _has_table(path) -> bool:
    import h5py

    with h5py.File(path, "r") as f:
        return "features" in f and "table" in f["features"]


def test_compute_now_fills_the_values_and_find_similar_then_returns_molecules(
    qtbot, shell, tmp_path, monkeypatch
) -> None:
    path = _tutorial_project(tmp_path, monkeypatch)
    _open(qtbot, shell, path)
    ranker = shell.ranker_panel
    # The first text gives the reason, so the text above Compute now does not repeat it (#2571).
    assert "Why: the project has no feature values." in ranker.model_text
    assert ranker.missing_text == "The ranker and Find similar traces read the feature values."
    assert ranker.button("compute").isVisibleTo(ranker.widget)
    assert "Compute now" in ranker.model_text
    assert "compute_features" not in ranker.model_text

    shell.molecule_list.setCurrentRow(0)
    assert shell.find_similar().results == ()
    panel = shell.similar_panel
    assert not panel.compute_button.isHidden()

    panel.compute_button.click()
    assert shell.feature_values_busy
    qtbot.waitUntil(lambda: not shell.feature_values_busy, timeout=60000)
    qtbot.waitUntil(lambda: not shell.ranker_busy, timeout=20000)

    assert _has_table(path)
    # The search that had no values ran again, from the same molecule, with molecules now.
    result = shell.similar_result
    assert result.reason is None and len(result.results) == 2
    assert panel.compute_button.isHidden()
    assert panel.header.startswith("Traces like ")
    assert ranker.missing_text is None
    assert not ranker.button("compute").isVisibleTo(ranker.widget)
    assert "compute_features" not in ranker.model_text
    texts = [m.text for m in shell.messages.history]
    assert "Computed the feature values of 3 molecules" in texts
    assert not any("compute_features" in text for text in texts)
    # And F finds them from the list again.
    assert len(shell.find_similar().results) == 2


def test_the_missing_values_show_while_the_first_text_gives_another_state(
    qtbot, shell, tmp_path
) -> None:
    """After an edit the first text still names the fit, so the line below says the gap (#2571)."""
    from test_services_ranking import ranked_store

    project, _ = ranked_store(tmp_path)
    _open(qtbot, shell, project.path)
    ranker = shell.ranker_panel
    assert ranker.missing_text is None
    shell._nudge_window(1, -1)  # takes the values away; the retrain finds that out
    assert shell.finish_movie()
    assert not shell.retrain_model()
    assert "no feature values" not in ranker.model_text
    said = "The project has no feature values. The ranker and Find similar traces read them."
    assert ranker.missing_text == said
    assert not ranker.button("compute").isHidden()


@pytest.mark.parametrize("lost", [False, True], ids=["opened-read-only", "lock-lost"])
def test_compute_now_is_off_in_a_read_only_project_and_says_why(
    qtbot, shell, tmp_path, lost
) -> None:
    """#2651: the button was on in both docks, and a click gave a refusal."""
    from tether.gui.ranker_panel import COMPUTE_TIP
    from tether.project import lock

    project, _ = _store(tmp_path, features=False)
    kim = lock.LockIdentity(host="lab-2", user="kim", pid=1)
    held = None if lost else lock.acquire(project.path, identity=kim)
    _open(qtbot, shell, project.path)
    shell.molecule_list.setCurrentRow(0)
    assert shell.find_similar().results == ()
    docks = (shell.ranker_panel.button("compute"), shell.similar_panel.compute_button)
    if lost:
        for button in docks:
            assert button.isEnabled() and button.toolTip() == COMPUTE_TIP
        mine = lock.read_lock(project.path)
        assert lock.release(project.path, mine)
        held = lock.acquire(project.path, identity=kim)
        shell._refresh_project_lock()
    try:
        assert shell.read_only_reason is not None
        for button in docks:
            assert not button.isHidden() and not button.isEnabled()
            assert button.toolTip() == (
                f"Not available: the project is read-only: {shell.read_only_reason}"
            )
        if not lost:  # no text says to press a button that is off
            todo = "What to do: open the project when Tether can write it, then press Compute now."
            assert shell.ranker_panel.model_text.endswith(todo)
            assert shell.similar_panel.header.endswith(todo)
    finally:
        assert lock.release(project.path, held)
    # Opened again with the lock free, the project takes the values.
    _open(qtbot, shell, project.path)
    button = shell.ranker_panel.button("compute")
    assert button.isEnabled() and button.toolTip() == COMPUTE_TIP


def test_the_missing_values_line_follows_the_first_text(qtbot) -> None:
    from tether.gui.ranker_panel import RankerPanel, values_refusal

    panel = RankerPanel()
    qtbot.addWidget(panel.widget)
    gap = "2 of 20 molecules have no feature values"
    whole = f"{gap}. The ranker and Find similar traces read them."
    short = "The ranker and Find similar traces read the feature values."
    panel.set_missing(gap)
    assert panel.missing_text == whole
    panel.set_model(values_refusal("No model loaded", gap).text)
    assert panel.missing_text == short
    # An older count is not the same reason, also when its text ends the same way.
    panel.set_model(values_refusal("No model loaded", f"1{gap}").text)
    assert panel.missing_text == whole
    panel.set_model("Fitting the ranker's model.")
    assert panel.missing_text == whole and not panel.button("compute").isHidden()
    panel.set_missing(None)
    panel.set_model("Pre-sorted by a fit.")
    assert panel.missing_text is None and panel.button("compute").isHidden()


def test_the_values_are_those_of_a_direct_call(tmp_path) -> None:
    from tether.project.features import compute_features, read_features
    from tether.services import run as run_service
    from tether.services.feature_values import ComputeFeatureValuesRequest, compute_feature_values

    project, _ = _store(tmp_path, features=False)
    seen: list[tuple[int, int]] = []
    result = compute_feature_values(
        project, progress=lambda done, total: seen.append((done, total))
    )
    ours = read_features(project.path)
    assert result.n_computed == len(ours) == 20 and result.n_missing_before == 20
    assert seen == [(i, 20) for i in range(1, 21)]

    compute_features(project)
    direct = read_features(project.path)
    _assert_same_table(ours, direct)
    # The registered command writes the same table.
    run_service(ComputeFeatureValuesRequest(project=str(project.path)))
    _assert_same_table(read_features(project.path), direct)


def _assert_same_table(ours, direct) -> None:
    """Every column equal, an undefined (NaN) value at the same places."""
    import numpy as np

    assert ours.dtype == direct.dtype
    for name in ours.dtype.names:
        if ours.dtype[name].kind in "fi":
            np.testing.assert_array_equal(ours[name], direct[name], err_msg=name)
        else:
            assert [_text(v) for v in ours[name]] == [_text(v) for v in direct[name]], name


def test_missing_only_writes_nothing_when_every_molecule_has_values(tmp_path) -> None:
    from tether.services import run as run_service
    from tether.services.feature_values import ComputeFeatureValuesRequest, feature_coverage

    project, _ = _store(tmp_path, features=False)
    assert feature_coverage(project.path).describe() == "the project has no feature values"
    request = ComputeFeatureValuesRequest(project=str(project.path), missing_only=True)
    first = run_service(request)
    assert first.written and first.n_computed == 20
    assert feature_coverage(project.path).complete
    second = run_service(request)
    assert not second.written and second.n_computed == 0


def test_a_stop_writes_nothing(tmp_path) -> None:
    from tether.services.feature_values import FeatureValuesStopped, compute_feature_values

    project, _ = _store(tmp_path, features=False)
    calls: list[int] = []

    def stop() -> bool:
        calls.append(1)
        return len(calls) > 5

    with pytest.raises(FeatureValuesStopped):
        compute_feature_values(project, stop=stop)
    assert not _has_table(project.path)


def test_cancel_in_the_application_writes_nothing(qtbot, shell, tmp_path, monkeypatch) -> None:
    import threading

    from tether.services import feature_values

    project, _ = _store(tmp_path, features=False)
    _open(qtbot, shell, project.path)
    started = threading.Event()

    def slow(project, *, stop, progress, **_kwargs):
        progress(1, 4)
        started.set()
        while not stop():
            threading.Event().wait(0.01)
        raise feature_values.FeatureValuesStopped("stopped; nothing was written")

    monkeypatch.setattr(feature_values, "compute_feature_values", slow)
    assert shell.compute_feature_values()
    assert started.wait(10)
    indicator = shell.busy_indicator
    qtbot.waitUntil(lambda: not indicator.progress_row.isHidden(), timeout=10000)
    assert indicator.progress_row.value() == 25
    assert not indicator.cancel_button.isHidden()
    indicator.cancel_button.click()
    qtbot.waitUntil(lambda: not shell.feature_values_busy, timeout=10000)
    assert shell.status_message == "Compute feature values: cancelled, nothing was written"
    assert not _has_table(project.path)


def _partial_search(qtbot, shell, tmp_path):
    """Open a project where 8 of 20 molecules have values and search from one of them.

    Returns the project and the result, which leaves out 2 of the other 9 molecules of the
    movie.
    """
    from tether.project.features import compute_features

    project, keys = _store(tmp_path, features=False)
    compute_features(project, molecule_keys=keys[:8])
    _open(qtbot, shell, project.path)
    assert "12 of 20 molecules" in shell.ranker_panel.model_text
    assert "12 of 20 molecules" not in shell.ranker_panel.missing_text  # said once (#2571)
    shell.molecule_list.setCurrentRow(shell._list_row(0))
    result = shell.find_similar()
    assert result.reason is None and {h.row for h in result.results} == set(range(1, 8))
    return project, result


def _compute_now(qtbot, shell) -> None:
    shell.ranker_panel.button("compute").click()
    qtbot.waitUntil(lambda: not shell.feature_values_busy, timeout=20000)
    qtbot.waitUntil(lambda: not shell.ranker_busy, timeout=20000)


def test_compute_now_runs_a_shown_search_again(qtbot, shell, tmp_path) -> None:
    from tether.services.ranking import similar_traces

    project, before = _partial_search(qtbot, shell, tmp_path)
    shown = shell.similar_panel.rows()
    _compute_now(qtbot, shell)

    after = shell.similar_result
    assert (after.row, after.scope, after.reason) == (before.row, before.scope, None)
    # The molecules that had no values are found now, and each distance is the one of a new
    # search: it is standardized against every molecule that has values.
    assert {h.row for h in after.results} == set(range(1, 10))
    direct = similar_traces(project.path, before.row, scope=before.scope)
    assert after.results == direct.results
    rows = shell.similar_panel.rows()
    assert [cells[1] for cells in rows] == [f"{h.distance:.3f}" for h in direct.results]
    assert rows != shown
    assert shell.molecule_list.currentRow() == shell._list_row(0)
    texts = [m.text for m in shell.messages.history]
    assert "Computed the feature values of 20 molecules" in texts


@pytest.mark.parametrize("ending", ["cancelled", "failed"])
def test_a_computation_that_writes_nothing_leaves_the_shown_search(
    qtbot, shell, tmp_path, monkeypatch, ending
) -> None:
    from tether.services import feature_values

    _project, before = _partial_search(qtbot, shell, tmp_path)
    shown = shell.similar_panel.rows()

    def stops(*_args, **_kwargs):
        if ending == "cancelled":
            raise feature_values.FeatureValuesStopped("stopped; nothing was written")
        raise feature_values.CommandFailed("cannot write")

    monkeypatch.setattr(feature_values, "compute_feature_values", stops)
    _compute_now(qtbot, shell)
    assert ending in shell.status_message
    assert shell.similar_result is before
    assert shell.similar_panel.rows() == shown


def test_compute_now_does_not_show_the_dock_in_another_section(qtbot, shell, tmp_path) -> None:
    from tether.gui.shell import CURATE_SECTION

    _partial_search(qtbot, shell, tmp_path)
    assert shell.compute_feature_values()
    shell.set_section("prepare")
    qtbot.waitUntil(lambda: not shell.feature_values_busy, timeout=20000)
    qtbot.waitUntil(lambda: not shell.ranker_busy, timeout=20000)
    assert len(shell.similar_result.results) == 9  # it ran again
    assert shell._similar_dock.isHidden()
    shell.set_section(CURATE_SECTION)
    assert not shell._similar_dock.isHidden()


@pytest.mark.parametrize("section", ["curate", "prepare"])
def test_a_search_that_cannot_run_again_is_closed(
    qtbot, shell, tmp_path, monkeypatch, section
) -> None:
    from tether.gui.shell import CURATE_SECTION
    from tether.services import ranking

    _partial_search(qtbot, shell, tmp_path)
    monkeypatch.setattr(ranking, "similar_traces", _raise(OSError("no read")))
    assert shell.compute_feature_values()
    shell.set_section(section)  # the section the curator is in when the job ends
    qtbot.waitUntil(lambda: not shell.feature_values_busy, timeout=20000)
    qtbot.waitUntil(lambda: not shell.ranker_busy, timeout=20000)
    shell.set_section(CURATE_SECTION)
    # Its distances are those of the old values, so they are not left on the screen.
    assert shell.similar_result is None
    assert shell.similar_panel.rows() == [] and shell._similar_dock.isHidden()
    texts = [m.text for m in shell.messages.history]
    assert "Find similar failed: no read" in texts
    assert any("the Similar traces search could not run again" in text for text in texts)


def test_compute_now_is_refused_with_no_project(shell) -> None:
    assert not shell.compute_feature_values()
    assert shell.status_message.startswith("Compute feature values unavailable: ")


def test_the_command_line_route_computes_the_values(tmp_path, capsys) -> None:
    from tether.cli import main
    from tether.services import command

    entry = command("compute-feature-values")
    assert entry.request_type.COMMAND == "compute-feature-values"
    project, _ = _store(tmp_path, features=False)
    assert main(["compute-feature-values", str(project.path)]) == 0
    assert capsys.readouterr().out.endswith("computed the feature values of 20 molecules\n")
    assert main(["compute-feature-values", str(project.path), "--missing-only"]) == 0
    assert "nothing written" in capsys.readouterr().out
    assert main(["compute-feature-values", str(tmp_path / "absent.tether")]) == 2


def test_a_recipe_can_name_the_command(tmp_path) -> None:
    from tether.services.feature_values import ComputeFeatureValuesRequest
    from tether.services.recipe import recipe_from_text, recipe_to_text

    request = ComputeFeatureValuesRequest(project=str(tmp_path / "p.tether"), missing_only=True)
    text = recipe_to_text([request], folder=tmp_path)
    assert '"command": "compute-feature-values"' in text
    (step,) = recipe_from_text(text, folder=tmp_path).steps
    assert step.request == request


def test_a_ranking_reason_names_no_python_function(tmp_path) -> None:
    """The services give the reason in plain words and the technical cause apart (#1924)."""
    import h5py

    from tether.services.ranking import read_presort, similar_traces

    project, _ = _store(tmp_path, features=False)
    for read in (read_presort(project.path), similar_traces(project.path, 0)):
        assert read.reason == "the project has no feature values" and read.needs_values
        assert "compute_features" in read.detail and not read.detail.startswith(("'", '"'))

    from tether.project.features import compute_features

    compute_features(project)
    assert similar_traces(project.path, 0).needs_values is False
    with h5py.File(project.path, "r+") as f:  # a feature row of a molecule that is gone
        table = f["features"]["table"]
        row = table[0]
        row["molecule_id"] = "gone"
        table[0] = row
    read = read_presort(project.path)
    assert read.reason == "the feature values do not match the molecules of the project"
    assert read.needs_values and "Run compute_features again" in read.detail
    gone = similar_traces(project.path, 0)
    assert gone.reason == "the molecule has no feature values" and gone.needs_values


def test_the_coverage_says_how_many_molecules_lack_values(tmp_path) -> None:
    import h5py

    from tether.services.feature_values import FeatureCoverage, feature_coverage

    assert FeatureCoverage(5, 1).describe() == "1 of 5 molecules has no feature values"
    assert FeatureCoverage(5, 2).describe() == "2 of 5 molecules have no feature values"
    empty = tmp_path / "empty.tether"
    h5py.File(empty, "w").close()
    assert feature_coverage(empty) == FeatureCoverage(0, 0)


def test_a_stop_before_the_write_writes_nothing(tmp_path) -> None:
    from tether.services.feature_values import FeatureValuesStopped, compute_feature_values

    project, _ = _store(tmp_path, features=False)
    calls: list[int] = []

    def stop() -> bool:  # True only at the last check, after the 20 molecules
        calls.append(1)
        return len(calls) > 20

    with pytest.raises(FeatureValuesStopped):
        compute_feature_values(project, stop=stop)
    assert not _has_table(project.path)


def test_a_molecule_with_no_spatial_row_gets_undefined_spatial_values(
    tmp_path, monkeypatch
) -> None:
    import math

    from tether.project import features as store
    from tether.project.features import read_features
    from tether.services.feature_values import compute_feature_values

    project, _ = _store(tmp_path, features=False)
    monkeypatch.setattr(store, "_spatial_features_by_id", lambda _path: {})
    compute_feature_values(project)
    table = read_features(project.path)
    assert all(math.isnan(v) for v in table["aperture_overlap"])


def _raise(error):
    def fail(*_args, **_kwargs):
        raise error

    return fail


@pytest.mark.parametrize(
    ("target", "error", "refusal", "words"),
    [
        ("feature_coverage", OSError("disk"), False, "cannot read"),
        ("feature_coverage", None, True, "has no molecules"),
        ("_windowed_rows_and_windows", ValueError("no layer"), True, "cannot compute"),
        ("_windowed_rows_and_windows", OSError("disk"), False, "cannot read"),
        ("_write_features_table", RuntimeError("window"), False, "analysis window changed"),
        ("_write_features_table", OSError("disk"), False, "cannot write"),
    ],
)
def test_a_read_or_write_problem_is_a_refusal_or_a_failure(
    tmp_path, monkeypatch, target, error, refusal, words
) -> None:
    from tether.project import features as store
    from tether.services import feature_values
    from tether.services.base import CommandFailed, RequestRefused

    project, _ = _store(tmp_path, features=False)
    if target == "feature_coverage":
        fake = (
            _raise(error)
            if error is not None
            else (lambda _path: feature_values.FeatureCoverage(0, 0))
        )
        monkeypatch.setattr(feature_values, target, fake)
    else:
        monkeypatch.setattr(store, target, _raise(error))
    expected = RequestRefused if refusal else CommandFailed
    with pytest.raises(expected, match=words):
        feature_values.compute_feature_values(project)
    assert not _has_table(project.path)


def test_a_lock_it_cannot_take_fails_the_command(tmp_path, monkeypatch, capsys) -> None:
    from tether.cli import main
    from tether.project.core import Project

    project, _ = _store(tmp_path, features=False)
    monkeypatch.setattr(Project, "acquire_lock", _raise(OSError("held by another writer")))
    assert main(["compute-feature-values", str(project.path)]) == 1
    assert "cannot take the lock" in capsys.readouterr().err
    assert not _has_table(project.path)


def test_a_lock_taken_over_during_the_computation_writes_nothing(
    tmp_path, monkeypatch, capsys
) -> None:
    from tether.cli import main
    from tether.project import lock
    from tether.project.core import Project

    project, _ = _store(tmp_path, features=False)
    held = Project._assert_held_lock

    def taken_over(self, *, expected_nonce=None):
        nonce = held(self)
        if expected_nonce is not None:  # the check just before the write: another owner now
            raise lock.LockedError(None, path=self.lock_path)
        return nonce

    monkeypatch.setattr(Project, "_assert_held_lock", taken_over)
    assert main(["compute-feature-values", str(project.path)]) == 1
    assert "lost the lock" in capsys.readouterr().err
    assert not _has_table(project.path)
