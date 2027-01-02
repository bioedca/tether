# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""The application pre-sorts each movie's traces by the ranker and shows its values (#639).

PRD §7.5 ("Curation order", "Feature values shall be shown next to each trace"). The rules
under test, one or more tests each:

1. With a model, each movie's rows are in ``ranker_ranking``'s order, the movies in file
   order, and each row shows its score.
2. The order does not change during the pass, whatever the curator labels, and no row is
   removed.
3. "File order" gives the extraction order back and keeps the scores; clearing it gives the
   ranker's order again.
4. With no model, the list is in file order and the status says that no model is loaded.
   After a write that read the open project again, the status bar keeps the result of the
   write (#2227), and the Messages panel has each line once (#2514).
5. The fit runs on a worker that holds no file: the list is usable, and a curation write
   is stored, before the scores arrive; then the list sorts once.
6. The Ranker dock shows the values ``compute_features`` returned for the selected molecule,
   with the score and the two flags. Each name shows whole, and the dock is no wider for it
   (#2345).
7. The rows still read their own store rows after the sort: a fresh read of the states,
   an undo and the stored windows land on the right molecule.
8. A selection stays inside the §11.2 per-trace budget with the dock open.
9. Whatever the Ranker dock cannot show, the selection and a switch to another project
   complete (#1885).
10. While carried labels wait and no other label can train, the dock names their number and
   where to confirm them. After a confirmation its text is right with no new open, and a
   carried label trains only after its confirmation (#2651).

All tests run headless over real ``.tether`` stores (``ranked_store`` of
``tests/test_services_ranking.py``).
"""

from __future__ import annotations

import importlib.util
import threading

import numpy as np
import pytest

pytest.importorskip("h5py")
pytest.importorskip("sklearn")

from test_services_ranking import ranked_store  # noqa: E402

_HAS_QT = all(importlib.util.find_spec(m) is not None for m in ("pyqtgraph", "PySide6"))
_needs_qt = pytest.mark.skipif(not _HAS_QT, reason="pyqtgraph/PySide6 not installed")
pytestmark = [pytest.mark.gui, _needs_qt]


def _text(value: object) -> str:
    return value.decode() if isinstance(value, bytes) else str(value)


@pytest.fixture
def shell(qapp, qtbot):
    from tether.gui.shell import TetherShell

    s = TetherShell()
    qtbot.addWidget(s.window)
    yield s
    s.close()


def _open(qtbot, shell, path) -> None:
    assert shell.load_project(path) is not None
    qtbot.waitUntil(lambda: not shell.ranker_busy, timeout=20000)


def _keys(shell) -> list[str]:
    return [t.molecule_key for t in shell._traces]


def _ids(path) -> list[str]:
    from tether.imaging.extract import read_molecules

    return [_text(m) for m in read_molecules(path)["molecule_id"]]


def _movies(path) -> list[str]:
    from tether.imaging.extract import read_molecules

    return [_text(m) for m in read_molecules(path)["movie_id"]]


def _expected_rows(path) -> list[int]:
    """The ``/molecules`` rows in the pre-sort order, from ``ranker_ranking`` alone."""
    from tether.project.gbranking import ranker_ranking

    ids, movies = _ids(path), _movies(path)
    ranked = ranker_ranking(path).molecule_ids
    out: list[int] = []
    for movie in dict.fromkeys(movies):
        out += [ids.index(mid) for mid in ranked if movies[ids.index(mid)] == movie]
    return out


# --- 1 and 2. the order -------------------------------------------------------------------


def test_each_movie_is_in_the_rankers_order_and_shows_its_score(qtbot, shell, tmp_path) -> None:
    project, keys = ranked_store(tmp_path, movies=2)
    _open(qtbot, shell, project.path)

    expected = _expected_rows(project.path)
    assert list(shell.list_store_rows) == expected
    assert expected != sorted(expected)  # the ranker did reorder
    assert _keys(shell) == [keys[r] for r in expected]
    texts = [shell.molecule_list.item(i).text() for i in range(shell.molecule_list.count())]
    assert all(" · score " in text for text in texts)
    scores = shell.molecule_view.scores
    movies = _movies(project.path)
    for movie in set(movies):  # best first, inside each movie
        own = [s for s, r in zip(scores, expected, strict=True) if movies[r] == movie]
        assert own == sorted(own, reverse=True)
    assert "Model fitted on the 12 labeled molecules" in shell.ranker_panel.model_text
    assert shell.file_order_box.isEnabled() and not shell.file_order_box.isChecked()


def test_the_order_holds_for_the_pass_whatever_is_labelled(qtbot, shell, tmp_path) -> None:
    from pyqtgraph.Qt import QtCore

    project, keys = ranked_store(tmp_path)
    _open(qtbot, shell, project.path)
    before = shell.list_store_rows
    for row in range(len(keys)):
        shell.molecule_list.setCurrentRow(row)
        key = QtCore.Qt.Key.Key_Space if row % 2 else QtCore.Qt.Key.Key_Backspace
        qtbot.keyClick(shell.molecule_list, key)
    # A burst of writes ends with a fresh read of the states; it must not re-sort either.
    shell._refresh_states_if_due()
    assert shell.list_store_rows == before
    assert shell.molecule_list.count() == len(keys)
    assert sorted(_keys(shell)) == sorted(keys)  # no row removed


# --- 3. file order ------------------------------------------------------------------------


def test_file_order_restores_extraction_order_and_keeps_the_scores(qtbot, shell, tmp_path) -> None:
    project, keys = ranked_store(tmp_path)
    _open(qtbot, shell, project.path)
    ranked = shell.list_store_rows
    shell.molecule_list.setCurrentRow(3)
    selected = shell._traces[3].molecule_key
    by_key = dict(zip(_keys(shell), shell.molecule_view.scores, strict=True))

    shell.file_order_box.setChecked(True)
    assert list(shell.list_store_rows) == list(range(len(keys)))
    assert _keys(shell) == keys
    assert dict(zip(_keys(shell), shell.molecule_view.scores, strict=True)) == by_key
    current = shell.molecule_list.currentRow()
    assert shell._traces[current].molecule_key == selected  # the selection follows

    shell.file_order_box.setChecked(False)
    assert shell.list_store_rows == ranked


def test_space_on_the_focused_file_order_box_toggles_it_and_writes_no_label(
    qtbot, shell, tmp_path, monkeypatch
) -> None:
    """#1884: Space accepted the selected trace and left the box as it was."""
    from pyqtgraph.Qt import QtCore

    from tether.gui.curation import CurationController
    from tether.project.labels import read_labels

    project, keys = ranked_store(tmp_path)
    _open(qtbot, shell, project.path)
    ranked = shell.list_store_rows
    shell.molecule_list.setCurrentRow(3)
    labels = len(read_labels(project.path))
    dispatched: list[object] = []
    real_dispatch = CurationController.dispatch
    monkeypatch.setattr(
        CurationController,
        "dispatch",
        lambda self, command: (dispatched.append(command), real_dispatch(self, command))[1],
    )
    box = shell.file_order_box
    box.setFocus()

    qtbot.keyClick(box, QtCore.Qt.Key.Key_Space)
    assert box.isChecked()
    assert list(shell.list_store_rows) == list(range(len(keys)))
    qtbot.keyClick(box, QtCore.Qt.Key.Key_Space)
    assert not box.isChecked()
    assert shell.list_store_rows == ranked

    assert dispatched == []
    assert len(read_labels(project.path)) == labels


# --- 4. no model --------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("kwargs", "words"),
    [({"features": False}, "no feature values"), ({"one_class": True}, "both")],
    ids=["no-features", "one-class"],
)
def test_with_no_model_the_list_is_in_file_order(qtbot, shell, tmp_path, kwargs, words) -> None:
    project, keys = ranked_store(tmp_path, **kwargs)
    _open(qtbot, shell, project.path)
    assert _keys(shell) == keys
    assert all(score is None for score in shell.molecule_view.scores)
    assert not shell.file_order_box.isEnabled()
    messages = [m.text for m in shell.messages.history]
    assert any(m.startswith("Ranker: No model loaded") and words in m for m in messages)
    assert shell.ranker_panel.model_text.startswith("No model loaded")


def _no_model_when_released(monkeypatch) -> threading.Event:
    """Hold each fit of the ranker until the event is set; it then ends with no model."""
    from tether.services import ranking

    release = threading.Event()

    def held(_read):
        assert release.wait(20)
        return ranking.PresortFit(reason="the labels are all of one class")

    monkeypatch.setattr(ranking, "fit_presort", held)
    return release


_NO_MODEL = "No model loaded: the labels are all of one class. The list is in file order."


def test_after_a_plain_open_the_status_bar_says_why_there_is_no_model(
    qtbot, shell, tmp_path, monkeypatch
) -> None:
    release = _no_model_when_released(monkeypatch)
    project, _ = ranked_store(tmp_path)
    for _again in range(2):  # the second time, the project is open already
        release.clear()
        assert shell.load_project(project.path) is not None
        assert shell.status_message.startswith("Opened ranked.tether")
        release.set()
        qtbot.waitUntil(lambda: not shell.ranker_busy, timeout=20000)
        assert shell.status_message == f"Ranker: {_NO_MODEL}"


@pytest.mark.parametrize(
    ("write", "meanwhile"),
    [
        ("add a movie", None),
        ("compute the feature values", None),
        ("add a movie", "accept a molecule"),
        ("add a movie", "a line with a button"),
        ("add a movie", "the fit fails"),
    ],
)
def test_the_status_bar_keeps_the_result_of_a_write_that_reads_the_project_again(
    qtbot, shell, tmp_path, monkeypatch, write, meanwhile
) -> None:
    """#2227: the ranker's line covered the result a few seconds after the write.

    #2514: the last line was then posted again. The panel had it twice, and a button that it
    offered was gone.
    """
    from types import SimpleNamespace

    from pyqtgraph.Qt import QtCore

    from tether.gui.messages import Level
    from tether.services import ranking

    release = _no_model_when_released(monkeypatch)
    project, _ = ranked_store(tmp_path)
    release.set()
    _open(qtbot, shell, project.path)
    release.clear()
    failed = meanwhile == "the fit fails"
    if failed:

        def fails(_read):
            assert release.wait(20)
            raise RuntimeError("boom")

        monkeypatch.setattr(ranking, "fit_presort", fails)
    if write == "add a movie":  # the write itself is a stand-in; the window reads again
        result = "Added c.tif to ranked.tether: 3 molecules"
        written = SimpleNamespace(reconciliation=None)

        def write_movie(_guard, **_run):  # the window also gives a cancel token and a report
            return written

        assert shell.publish_extraction("Extraction", write_movie, lambda _end: result)
    else:
        result = "Computed the feature values of 20 molecules"
        assert shell.compute_feature_values()
    qtbot.waitUntil(lambda: not shell.is_idealizing, timeout=20000)
    assert shell.ranker_busy
    assert shell.status_message == result
    center = shell.messages
    if meanwhile == "accept a molecule":
        shell.molecule_list.setCurrentRow(3)
        qtbot.keyClick(shell.molecule_list, QtCore.Qt.Key.Key_Space)
        result = shell.status_message
        assert result.startswith("Accepted")
    elif meanwhile == "a line with a button":
        result = "Exported a.csv"
        center.post(result, Level.INFO, action=("Open folder", lambda: None))
    before = len(center.history)

    release.set()
    qtbot.waitUntil(lambda: not shell.ranker_busy, timeout=20000)
    assert shell.status_message == result
    reason = "No model loaded: the fit failed: boom. The list is in file order."
    model = reason if failed else _NO_MODEL
    assert shell.ranker_panel.model_text == model
    assert [message.text for message in center.history[before:]] == [f"Ranker: {model}"]
    assert [message.text for message in center.history].count(result) == 1
    assert center.action_button.isHidden() == (meanwhile != "a line with a button")
    # A fit that failed is a warning: it is held, and Show warning opens it.
    assert [message.text for message in center.held] == ([f"Ranker: {model}"] if failed else [])
    assert center.show_button.isHidden() == (not failed)


@pytest.mark.parametrize("read_again", [True, False])
def test_an_added_movie_has_its_line_in_the_panel_once(
    qtbot, shell, tmp_path, monkeypatch, read_again
) -> None:
    """#2514: the page gives the line before the project is read again, and it came again after.

    When the project cannot be read again, the status bar ends on the reason.
    """
    from types import SimpleNamespace

    from tether.services import movies

    release = _no_model_when_released(monkeypatch)
    project, _ = ranked_store(tmp_path)
    release.set()
    _open(qtbot, shell, project.path)
    release.clear()
    result = "Added c.tif to ranked.tether: 3 molecules"
    written = SimpleNamespace(reconciliation=None)

    def done(_end) -> str:  # as the extraction page does
        shell.messages.post(result)
        return result

    def broken(_path):
        raise OSError("the disk is gone")

    if not read_again:
        monkeypatch.setattr(movies, "read_project_movies", broken)
    before = len(shell.messages.history)
    assert shell.publish_extraction("Extraction", lambda *_guard, **_task: written, done)
    qtbot.waitUntil(lambda: not shell.is_idealizing, timeout=20000)
    if read_again:
        assert shell.ranker_busy
        assert shell.status_message == result
    release.set()
    qtbot.waitUntil(lambda: not shell.ranker_busy, timeout=20000)
    later = [message.text for message in shell.messages.history[before:]]
    assert later.count(result) == 1
    if read_again:
        assert shell.status_message == result
        opened = next(i for i, text in enumerate(later) if text.startswith("Opened ranked"))
        assert later.index(result) < opened < later.index(f"Ranker: {_NO_MODEL}")
    else:
        refusal = "Open project failed: the disk is gone"
        assert shell.status_message == later[-1] == refusal
        assert shell.messages.sticky.text == refusal  # held until Dismiss, as always
        assert shell.messages.show_button.isHidden()  # the bar shows it itself


# --- 5. the worker ------------------------------------------------------------------------


def test_the_list_is_usable_and_writable_until_the_scores_arrive(
    qtbot, shell, tmp_path, monkeypatch
) -> None:
    from pyqtgraph.Qt import QtCore

    from tether.services import ranking
    from tether.services.curation import ACCEPTED, molecule_states

    gate = threading.Event()
    real_fit = ranking.fit_presort

    def held_fit(read):
        assert gate.wait(20)
        return real_fit(read)

    monkeypatch.setattr(ranking, "fit_presort", held_fit)
    project, keys = ranked_store(tmp_path)
    assert shell.load_project(project.path) is not None
    assert shell.ranker_busy
    assert _keys(shell) == keys  # file order meanwhile
    shell.molecule_list.setCurrentRow(len(keys) - 1)
    qtbot.keyClick(shell.molecule_list, QtCore.Qt.Key.Key_Space)  # accept, during the fit
    assert molecule_states(project.path)[len(keys) - 1].curation == ACCEPTED

    gate.set()
    qtbot.waitUntil(lambda: not shell.ranker_busy, timeout=20000)
    assert shell.list_store_rows != tuple(range(len(keys)))  # sorted once
    # The fit read the labels at open, before the accept; the order is the one it gave.
    assert shell.molecule_view.state(shell._list_row(len(keys) - 1)).curation == ACCEPTED


def test_a_closed_project_ignores_its_late_scores(qtbot, shell, tmp_path, monkeypatch) -> None:
    from tether.services import ranking

    gate = threading.Event()
    real_fit = ranking.fit_presort
    monkeypatch.setattr(ranking, "fit_presort", lambda read: (gate.wait(20), real_fit(read))[1])
    project, _ = ranked_store(tmp_path)
    assert shell.load_project(project.path) is not None
    assert shell.close_project()
    gate.set()
    qtbot.wait(200)
    assert shell.molecule_list.count() == 0
    assert not shell.ranker_busy


# --- 6. the Ranker dock -------------------------------------------------------------------


def test_the_dock_shows_the_values_compute_features_returned(qtbot, shell, tmp_path) -> None:
    from tether.project.features import compute_features
    from tether.services.ranking import FEATURE_DISPLAY, format_value

    project, _ = ranked_store(tmp_path)
    stored = compute_features(project)  # the same values again; the labels are kept
    _open(qtbot, shell, project.path)
    ids = _ids(project.path)
    shell.molecule_list.setCurrentRow(4)
    store_row = shell.list_store_rows[4]
    vector = stored.matrix[stored.molecule_ids.index(ids[store_row])]
    names = stored.feature_names
    assert shell.ranker_panel.rows() == [
        (FEATURE_DISPLAY[n][0], format_value(v, FEATURE_DISPLAY[n][1]), FEATURE_DISPLAY[n][1])
        for n, v in zip(names, vector, strict=True)
    ]
    score = shell.molecule_view.scores[4]
    assert shell.ranker_panel.score_text == f"Score {score:.3f} (P(good) from the ranker)"
    flags = shell.ranker_panel.flag_text
    assert "second molecule in the aperture" in flags
    assert "acceptor-then-donor bleach: not computed by this version" in flags


def _cut_names(table) -> list[str]:
    """The names of the table's first column that their cell is too narrow or too low for."""
    from pyqtgraph.Qt import QtCore, QtWidgets

    margin = table.style().pixelMetric(QtWidgets.QStyle.PixelMetric.PM_FocusFrameHMargin) + 1
    width = table.columnWidth(0) - 2 * margin
    wrap = int(QtCore.Qt.TextFlag.TextWordWrap)
    cut = []
    for row in range(table.rowCount()):
        name = table.item(row, 0).text()
        needs = table.fontMetrics().boundingRect(QtCore.QRect(0, 0, width, 10_000), wrap, name)
        if needs.width() > width or needs.height() > table.rowHeight(row):
            cut.append(name)
    return cut


def test_each_feature_name_shows_whole_in_the_default_dock(qtbot, shell, tmp_path) -> None:
    from tether.services.ranking import FEATURE_DISPLAY

    project, _ = ranked_store(tmp_path)
    shell.window.show()
    _open(qtbot, shell, project.path)
    table = shell.ranker_panel._table
    names = [label for label, _unit in FEATURE_DISPLAY.values()]
    for row in (1, 4):
        shell.molecule_list.setCurrentRow(row)
        shell.ranker_panel.widget.grab()  # lays the table out, as a paint does
        qtbot.waitUntil(lambda: not _cut_names(table))  # the rows grow in the event loop
        assert [name for name, _value, _unit in shell.ranker_panel.rows()] == names
        assert table.horizontalScrollBar().maximum() == 0  # every column is in view
    assert [table.item(r, 0).toolTip() for r in range(table.rowCount())] == names


def test_the_names_do_not_widen_the_dock_and_follow_its_width(qtbot) -> None:
    from tether.gui.ranker_panel import RankerPanel
    from tether.services.ranking import FEATURE_DISPLAY, FeatureValue

    panel = RankerPanel()
    qtbot.addWidget(panel.widget)
    table = panel._table
    empty = panel.widget.minimumSizeHint().width()
    values = [FeatureValue(n, *shown, -1.234e-05) for n, shown in FEATURE_DISPLAY.items()]
    panel.show_molecule(0.5, values)
    panel.widget.show()
    least = panel.widget.minimumSizeHint().width()
    assert least == empty
    for width in (least, 2 * least, least):
        panel.widget.resize(width, 700)
        panel.widget.grab()
        qtbot.waitUntil(lambda: not _cut_names(table))  # the rows grow in the event loop

    def each_line_is_reachable() -> bool:
        rows = sum(table.rowHeight(r) for r in range(table.rowCount()))
        return table.verticalScrollBar().maximum() >= rows - table.viewport().height() > 0

    panel.widget.resize(least, 200)  # a row can be higher than the table
    panel.widget.grab()
    qtbot.waitUntil(each_line_is_reachable)
    table.hide()  # the other parts of the dock ask for as much width as it has
    panel.widget.widget().layout().activate()
    assert panel.widget.minimumSizeHint().width() == least


# --- 7. each row keeps its own store row --------------------------------------------------


def test_rows_read_their_own_store_rows_after_the_sort(qtbot, shell, tmp_path) -> None:
    from pyqtgraph.Qt import QtCore

    from tether.services.curation import stored_molecule

    project, keys = ranked_store(tmp_path)
    _open(qtbot, shell, project.path)
    order = shell.list_store_rows
    row = next(i for i, r in enumerate(order) if r != i)

    # A fresh read of every state still marks each row with its own molecule.
    shell._states_refresh_due = True
    shell._refresh_states_if_due()
    states = shell.molecule_view.states
    assert [s.molecule_key for s in states] == _keys(shell)
    assert [s.row for s in states] == list(order)

    # A window nudge, then its undo, act on the selected molecule and select it again.
    shell.molecule_list.setCurrentRow(row)
    key = shell._traces[row].molecule_key
    start = stored_molecule(project.path, key).window[0]
    qtbot.keyClick(shell.molecule_list, QtCore.Qt.Key.Key_Equal)
    assert stored_molecule(project.path, key).window[0] == start + 1
    shell.molecule_list.setCurrentRow(0 if row else 1)
    assert shell.undo()
    assert stored_molecule(project.path, key).window[0] == start
    assert shell._traces[shell.molecule_list.currentRow()].molecule_key == key


def test_the_export_dialog_gets_the_store_row_of_the_selection(qtbot, shell, tmp_path) -> None:
    from tether.services.exports import ExportKind

    project, _keys_ = ranked_store(tmp_path)
    _open(qtbot, shell, project.path)
    order = shell.list_store_rows
    row = next(i for i, r in enumerate(order) if r != i)
    shell.molecule_list.setCurrentRow(row)
    dialog = shell.show_export_dialog(ExportKind.TRACES)
    assert dialog._molecule == (order[row], shell._traces[row].molecule_key)
    dialog.dialog.close()


# --- 8. the budget ------------------------------------------------------------------------


def test_a_selection_with_the_dock_open_stays_inside_the_budget(qtbot, shell, tmp_path) -> None:
    from tether.project.perf import PER_TRACE_LATENCY_BUDGET_S, min_runtime

    project, keys = ranked_store(tmp_path, per_movie=40, labeled=20)
    shell.window.show()
    _open(qtbot, shell, project.path)
    assert shell.ranker_panel.widget.isVisible()
    n = len(keys)
    cursor = {"row": 0}

    def step() -> None:
        cursor["row"] = (cursor["row"] + 1) % n
        shell.molecule_list.setCurrentRow(cursor["row"])
        shell.ranker_panel.widget.grab()

    per_step = min_runtime(step, repeats=12)
    assert per_step < PER_TRACE_LATENCY_BUDGET_S, f"one step took {per_step * 1000:.1f} ms"
    assert not np.isnan(shell.molecule_view.scores[cursor["row"]])


# --- 9. a dock that cannot show a molecule (#1885) ----------------------------------------


def _store_frame_counts(path, value: float) -> None:
    """Store ``value`` as the frame count of every molecule, as a damaged table can hold it."""
    import h5py

    with h5py.File(path, "r+") as f:
        old = f["features/table"]
        table, attrs = old[()], dict(old.attrs)
        dtype = np.dtype(
            [
                (n, "<f8" if n == "n_frames" else old.dtype.fields[n][0], old.dtype[n].shape)
                for n in old.dtype.names
            ]
        )
        new = np.empty(table.shape, dtype=dtype)
        for name in dtype.names:
            new[name] = table[name]
        new["n_frames"] = value
        del f["features/table"]
        f["features"].create_dataset("table", data=new).attrs.update(attrs)


def _assert_shown(shell, row: int) -> None:
    """The list, the trace dock and the shell are all on list row ``row``."""
    assert shell.molecule_list.currentRow() == row
    assert shell._current_index == row
    trace = shell._traces[row]
    np.testing.assert_array_equal(shell._trace_dock.donor_curve.getData()[1], trace.donor)


def test_the_dock_shows_an_infinite_frame_count_as_undefined(qtbot, shell, tmp_path) -> None:
    project, _ = ranked_store(tmp_path)
    _store_frame_counts(project.path, float("inf"))
    _open(qtbot, shell, project.path)
    for row in (1, 3):  # one of the two is a change, wherever the sort put the selection
        shell.molecule_list.setCurrentRow(row)
        _assert_shown(shell, row)
    assert ("Analysis window", "undefined", "frames") in shell.ranker_panel.rows()


def test_the_selection_completes_when_the_dock_cannot_show_the_molecule(
    qtbot, shell, tmp_path, monkeypatch
) -> None:
    from tether.gui.ranker_panel import RankerPanel

    project, _ = ranked_store(tmp_path)
    _open(qtbot, shell, project.path)
    shell.molecule_list.setCurrentRow(1)
    assert shell.ranker_panel.rows()

    def fail(self, score, values) -> None:
        raise RuntimeError("no text for this value")

    with monkeypatch.context() as patch:
        patch.setattr(RankerPanel, "show_molecule", fail)
        shell.molecule_list.setCurrentRow(3)
        _assert_shown(shell, 3)
        # The dock says so, and keeps nothing of the molecule before it.
        assert "no text for this value" in shell.ranker_panel.score_text
        assert shell.ranker_panel.rows() == [] and shell.ranker_panel.flag_text == ""
    shell.molecule_list.setCurrentRow(4)
    assert shell.ranker_panel.rows()
    assert shell.ranker_panel.score_text.startswith("Score ")


def test_the_selection_completes_when_the_dock_cannot_show_the_model(
    qtbot, shell, tmp_path, monkeypatch
) -> None:
    project, _ = ranked_store(tmp_path)
    _open(qtbot, shell, project.path)
    shell.molecule_list.setCurrentRow(1)
    assert shell.ranker_panel.button("load").isEnabled()

    def fail(session) -> str:
        raise RuntimeError("no text for this model")

    monkeypatch.setattr(shell, "_seed_text", fail)
    shell.molecule_list.setCurrentRow(3)
    _assert_shown(shell, 3)
    assert shell.ranker_panel.rows()  # the values do not depend on the model
    assert "no text for this model" in shell.ranker_panel.condition_model_text
    # No action stays on for the condition of the molecule before.
    for key in ("load", "finish", "retrain", "seed"):
        button = shell.ranker_panel.button(key)
        assert not button.isEnabled() and "cannot be shown" in button.toolTip()


@pytest.mark.parametrize("part", ["values", "model"])
def test_a_project_switch_completes_when_the_dock_cannot_show_its_first_molecule(
    qtbot, shell, tmp_path, monkeypatch, part
) -> None:
    from tether.gui import shell as shell_mod
    from tether.gui.ranker_panel import RankerPanel

    first, _ = ranked_store(tmp_path, movies=1, name="first.tether")
    second, _ = ranked_store(tmp_path, movies=1, name="second.tether")
    _open(qtbot, shell, first.path)
    before = shell_mod._project_owner_key(first.path)
    assert before in shell_mod._GUI_PROJECT_OWNERS

    def fail(*args) -> None:
        raise RuntimeError("no text")

    if part == "values":
        monkeypatch.setattr(RankerPanel, "show_molecule", fail)
    else:
        monkeypatch.setattr(shell, "_seed_text", fail)
    _open(qtbot, shell, second.path)
    assert set(shell_mod._GUI_PROJECT_OWNERS) == {shell_mod._project_owner_key(second.path)}
    row = shell.molecule_list.currentRow()  # the sort moved the first molecule
    assert shell.list_store_rows[row] == 0
    _assert_shown(shell, row)


@pytest.mark.parametrize(
    ("overlap", "words"),
    [
        (None, "second molecule in the aperture: undefined"),
        (float("nan"), "second molecule in the aperture: undefined"),
        (float("inf"), "second molecule in the aperture: undefined"),
        (1.0, "SET: second molecule in the aperture"),
        (0.0, "second molecule in the aperture: not set"),
    ],
    ids=["absent", "nan", "inf", "set", "not-set"],
)
def test_the_flags_line_says_which_flag_is_set(overlap, words) -> None:
    from tether.gui.ranker_panel import flag_text
    from tether.services.ranking import SECOND_MOLECULE_FEATURE, feature_values

    values = [] if overlap is None else feature_values((SECOND_MOLECULE_FEATURE,), (overlap,))
    text = flag_text(values)
    assert words in text
    assert "acceptor-then-donor bleach: not computed by this version" in text


# --- 10. carried labels that wait (#2651) -------------------------------------------------

_WAITS = (
    "No model loaded: carried.tether has {} for confirmation, and no other label can train the "
    "ranker. Confirm {} in Curation → Reconcile trace generations. The list is in file order."
)
_ALL_WAIT = _WAITS.format("3 carried labels that wait", "them")


@pytest.fixture
def carried(tmp_path):
    """A project with two accepts and one reject, each carried by a second extraction."""
    from _generation_store import LOW, movie_file, options, reextract
    from tether.imaging.extract import read_molecules
    from tether.project import Project
    from tether.project.extract import extract_movie
    from tether.project.features import compute_features

    movie, path = movie_file(tmp_path), tmp_path / "carried.tether"
    extract_movie(movie, path, options=options(LOW))
    project = Project.open(path)
    accepted, rejected, other = (_text(k) for k in read_molecules(path)["molecule_key"])
    project.accept(accepted)
    project.reject(rejected)
    project.accept(other)
    reextract(path, movie, LOW)
    compute_features(project)
    return path


def _press(qtbot, shell, row: int, key) -> None:
    shell.molecule_list.setCurrentRow(row)
    qtbot.keyClick(shell.molecule_list, key)
    shell.refresh_readiness()  # what the write's debounce timer runs


def test_the_dock_names_the_carried_labels_and_fits_after_their_confirmation(
    qtbot, shell, carried
) -> None:
    from tether.project.gbranking import weighted_training_set

    _open(qtbot, shell, carried)
    panel = shell.ranker_panel
    assert panel.model_text == _ALL_WAIT
    assert weighted_training_set(carried).n_train == 0
    page = shell.show_generation_reconcile()
    waiting = page.waiting_keys()
    assert len(waiting) == 3

    page.select_keys(waiting[:1])  # an accept: two labels wait still
    assert page.confirm_selected() is not None
    assert panel.model_text == (
        "No model loaded: quality ranker needs both accepted and rejected examples to learn a "
        "ranking; got only accepted labels. 2 carried labels wait for confirmation in Curation → "
        "Reconcile trace generations. The list is in file order."
    )
    assert weighted_training_set(carried).n_train == 1

    shell.molecule_list.setCurrentRow(1)
    selected = shell.list_store_rows[1]
    assert page.confirm_all() is not None
    qtbot.waitUntil(lambda: not shell.ranker_busy, timeout=20000)
    fitted = (
        "Model fitted on the 3 labeled molecules of this project (2 accepted) after you confirmed "
        "its carried labels. Each movie's traces are in the ranker's order, best first, for this "
        "pass."
    )
    assert panel.model_text == fitted
    assert shell.status_message == "Confirmed 2 carried molecule(s)"
    assert all(score is not None for score in shell.molecule_view.scores)
    assert list(shell.list_store_rows) == _expected_rows(carried)
    assert shell.list_store_rows[shell.molecule_list.currentRow()] == selected


def test_an_accept_or_a_reject_in_the_trace_view_keeps_the_order_and_corrects_the_text(
    qtbot, shell, carried
) -> None:
    from pyqtgraph.Qt import QtCore

    accept, reject = QtCore.Qt.Key.Key_Space, QtCore.Qt.Key.Key_Backspace
    _open(qtbot, shell, carried)
    panel, order = shell.ranker_panel, shell.list_store_rows
    _press(qtbot, shell, 0, accept)
    assert "got only accepted labels. 2 carried labels wait for" in panel.model_text
    _press(qtbot, shell, 1, reject)
    assert panel.model_text == _CAN_TRAIN.format(", and 1 carried label waits for confirmation")
    _press(qtbot, shell, 2, accept)
    assert panel.model_text == _CAN_TRAIN.format("")
    assert panel.button("retrain").isEnabled()
    # The pass keeps its order, and the status bar keeps the result of the key.
    assert shell.list_store_rows == order and not shell.ranker_busy
    assert all(score is None for score in shell.molecule_view.scores)
    assert shell.status_message.startswith("Accepted")


_CAN_TRAIN = (
    "No model loaded: the labels of this project can train the ranker now{}. Press Retrain model "
    "to sort the next movies, or open the project again. The list is in file order."
)


def _held_fit(monkeypatch) -> threading.Event:
    """Hold each fit of the ranker until the event is set; it then gives its real answer."""
    from tether.services import ranking

    release, real = threading.Event(), ranking.fit_presort

    def held(read):
        assert release.wait(20)
        return real(read)

    monkeypatch.setattr(ranking, "fit_presort", held)
    return release


@pytest.mark.parametrize("confirmed", [1, 2, 3])
def test_a_confirmation_during_the_first_fit_replaces_its_answer(
    qtbot, shell, carried, monkeypatch, confirmed
) -> None:
    release = _held_fit(monkeypatch)
    assert shell.load_project(carried) is not None
    assert shell.ranker_busy
    order = shell.list_store_rows
    page = shell.show_generation_reconcile()
    page.select_keys(page.waiting_keys()[:confirmed])
    assert page.confirm_selected() is not None
    assert shell.status_message == f"Confirmed {confirmed} carried molecule(s)"
    release.set()
    qtbot.waitUntil(lambda: not shell.ranker_busy, timeout=20000)
    text = shell.ranker_panel.model_text
    if confirmed == 3:
        assert "Model fitted on the 3" in text
        return
    if confirmed == 1:
        assert "got only accepted labels. 2 carried labels wait" in text
    else:
        assert text == _CAN_TRAIN.format(", and 1 carried label waits for confirmation")
    # The list sorts only after the last confirmation.
    assert shell.list_store_rows == order
    assert all(score is None for score in shell.molecule_view.scores)


def test_keys_during_the_first_fit_do_not_sort_the_list(qtbot, shell, carried, monkeypatch) -> None:
    from pyqtgraph.Qt import QtCore

    release = _held_fit(monkeypatch)
    assert shell.load_project(carried) is not None
    order = shell.list_store_rows
    _press(qtbot, shell, 0, QtCore.Qt.Key.Key_Space)
    _press(qtbot, shell, 1, QtCore.Qt.Key.Key_Backspace)
    _press(qtbot, shell, 2, QtCore.Qt.Key.Key_Space)
    assert shell.status_message.startswith("Accepted")
    release.set()
    qtbot.waitUntil(lambda: not shell.ranker_busy, timeout=20000)
    assert shell.ranker_panel.model_text == _CAN_TRAIN.format("")
    assert shell.list_store_rows == order
    assert all(score is None for score in shell.molecule_view.scores)


def test_a_loaded_model_still_gives_the_first_sort_after_a_key(
    qtbot, shell, carried, tmp_path, monkeypatch
) -> None:
    """The model of a condition scores the list also when a key ends the fit of the project."""
    from pyqtgraph.Qt import QtCore

    from _generation_store import LOW, reextract
    from tether.project.features import compute_features

    _open(qtbot, shell, carried)
    assert shell.show_generation_reconcile().confirm_all() is not None
    qtbot.waitUntil(lambda: not shell.ranker_busy, timeout=20000)
    assert shell.finish_movie() and shell.retrain_model()
    qtbot.waitUntil(lambda: not shell.ranker_busy, timeout=20000)
    assert shell.close_project()
    reextract(carried, next(tmp_path.glob("*.tif")), LOW)
    compute_features(carried)

    release = _held_fit(monkeypatch)
    assert shell.load_project(carried) is not None
    _press(qtbot, shell, 0, QtCore.Qt.Key.Key_Space)
    release.set()
    qtbot.waitUntil(lambda: not shell.ranker_busy, timeout=20000)
    assert "Pre-sorted by the model of condition" in shell.ranker_panel.model_text
    assert all(score is not None for score in shell.molecule_view.scores)


def test_a_project_with_no_label_keeps_its_text(qtbot, shell, tmp_path) -> None:
    project, _ = ranked_store(tmp_path, labeled=0)
    _open(qtbot, shell, project.path)
    assert shell.ranker_panel.model_text == (
        "No model loaded: ranked.tether has no labeled molecules (human or provisional seed); "
        "cannot train a quality ranker. The list is in file order."
    )
