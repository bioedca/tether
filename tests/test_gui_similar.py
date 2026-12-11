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
   stored for each, with one audit row for each molecule; a "No" writes nothing.
5. With no feature values, the dock and the status say why there is no result.

All tests run headless over real ``.tether`` stores (``ranked_store`` of
``tests/test_services_ranking.py``).
"""

from __future__ import annotations

import importlib.util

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


# --- 5. no result ------------------------------------------------------------------------------


def test_no_feature_values_says_why(qtbot, shell, tmp_path) -> None:
    project, _ = _store(tmp_path, features=False)
    _open(qtbot, shell, project.path)
    shell.molecule_list.setCurrentRow(0)
    result = shell.find_similar()
    assert result is not None and result.results == ()
    assert "no feature values" in shell.similar_panel.header
    assert shell.similar_panel.rows() == []
    assert shell.status_message.startswith("Find similar: no result: ")


def test_no_project_says_so(qtbot, shell) -> None:
    assert shell.find_similar() is None
    assert shell.status_message.startswith("Find similar unavailable")
