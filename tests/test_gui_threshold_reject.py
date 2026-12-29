# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""The opt-in threshold reject, the rejected bin and the rejected in analysis (#643, PRD §7.5).

PRD §7.5 ("Reject semantics", "never auto-drop"). The rules under test, one or more tests each:

1. No molecule is rejected by the model without the user's confirmed action: opening a
   project, the fit, the dialog and a cancelled confirmation write nothing.
2. The confirmation states the count, and the count equals the number of labels written.
3. Only undecided molecules below the threshold are candidates; a decided molecule never
   changes, and the service refuses one before any write.
4. A threshold reject can be told apart from a manual reject in the label log: the reason
   ``threshold``, the threshold in ``value`` and the model in ``note``; the ``/labels`` row
   is a human label at the full weight (ADR-0104, PRD §7.5).
5. One undo restores every molecule the action changed, and the log keeps both events.
6. The rejected filter is a bin that states its count, and un-reject works from it.
7. "Leave rejected molecules out of analysis" is on by default and changes the molecule set of
   the Analyze histogram and of the project fit, and nothing else. The plot service passes the
   choice through (``compose_plot(include_rejected=...)``, desk answer a3-fence-643-plots), and an
   export records it.

The GUI tests run headless over real ``.tether`` stores (``ranked_store`` of
``tests/test_services_ranking.py``).
"""

from __future__ import annotations

import importlib.util
import math

import numpy as np
import pytest

pytest.importorskip("h5py")
pytest.importorskip("sklearn")

from test_services_ranking import ranked_store  # noqa: E402

_HAS_QT = all(importlib.util.find_spec(m) is not None for m in ("pyqtgraph", "PySide6"))
_needs_qt = pytest.mark.skipif(not _HAS_QT, reason="pyqtgraph/PySide6 not installed")
_gui = [pytest.mark.gui, _needs_qt]


def _text(value: object) -> str:
    return value.decode() if isinstance(value, bytes) else str(value)


def _state(row, key, curation, movie="mov-1"):
    from tether.services.curation import MoleculeState

    return MoleculeState(row=row, molecule_key=key, movie_id=movie, curation=curation)


def _labels(path) -> np.ndarray:
    from tether.project.labels import read_labels

    return read_labels(path)


def _reject_log(path) -> np.ndarray:
    from tether.project.labels import read_reject_log

    return read_reject_log(path)


# --- the candidates and the writer (no Qt) -------------------------------------------------


def test_only_undecided_molecules_strictly_below_the_threshold_are_candidates() -> None:
    from tether.services.ranking_reject import threshold_candidates

    states = [
        _state(0, "a", "undecided"),
        _state(1, "b", "accepted"),
        _state(2, "c", "rejected"),
        _state(3, "d", "undecided"),
        _state(4, "e", "undecided"),
        _state(5, "f", "undecided"),
        _state(6, "d", "undecided"),  # a second row of key d
        _state(7, "g", "undecided"),
        _state(8, "a", "undecided"),  # a second row of key a, with a higher score
    ]
    scores = {0: 0.30, 1: 0.01, 2: 0.02, 3: 0.20, 4: 0.40, 5: float("nan"), 6: 0.10, 8: 0.35}
    found = threshold_candidates(states, scores, 0.40)
    # e is at the threshold, not below; f has no finite score; g has none; b and c are decided.
    # A key with two rows is one candidate, at its lowest score.
    assert [(c.molecule_key, c.row, c.score) for c in found] == [("d", 6, 0.10), ("a", 0, 0.30)]
    assert threshold_candidates(states, scores, 0.0) == ()


def test_the_writer_writes_human_threshold_rejects_with_their_value_and_model(tmp_path) -> None:
    from tether.project.labels import (
        HUMAN_WEIGHT,
        LABEL_SOURCE_HUMAN,
        REJECT_REASON_THRESHOLD,
        curation_label_of,
    )
    from tether.services.ranking_reject import threshold_reject_held

    project, keys = ranked_store(tmp_path, movies=1)
    undecided = keys[6:9]
    n_labels, n_log = len(_labels(project.path)), len(_reject_log(project.path))
    project.acquire_lock()
    try:
        result = threshold_reject_held(
            project, undecided, threshold=0.35, model="ranker X", by="curator-1"
        )
    finally:
        project.release_lock()
    assert result.rejected == tuple(undecided)
    labels, log = _labels(project.path), _reject_log(project.path)
    # The count written equals the count asked for: one label row and one reason row each.
    assert len(labels) - n_labels == len(undecided)
    assert len(log) - n_log == len(undecided)
    for row in labels[n_labels:]:
        assert _text(row["source"]) == LABEL_SOURCE_HUMAN
        assert row["weight"] == HUMAN_WEIGHT  # trains at the full human weight (§7.5)
        assert _text(row["labeler"]) == "curator-1"
        assert int(row["label_value"]) == -1
    for row, key in zip(log[n_log:], undecided, strict=True):
        assert _text(row["molecule_key"]) == key
        assert _text(row["reason"]) == REJECT_REASON_THRESHOLD
        assert row["value"] == 0.35
        assert _text(row["note"]) == "ranker X"
    assert all(curation_label_of(project.path, k) == -1 for k in undecided)


def test_the_writer_names_the_model_of_each_molecule(tmp_path) -> None:
    # #1920: more than one model can have scored the molecules of one reject.
    from tether.services import RequestRefused
    from tether.services.ranking_reject import threshold_reject_held

    project, keys = ranked_store(tmp_path, movies=1)
    n_log = len(_reject_log(project.path))
    models = {keys[6]: "ranker X", keys[7]: "ranker Y"}
    project.acquire_lock()
    try:
        with pytest.raises(RequestRefused, match="name the model"):  # keys[8] has no model
            threshold_reject_held(project, keys[6:9], threshold=0.4, model=models)
        assert len(_reject_log(project.path)) == n_log
        result = threshold_reject_held(project, keys[6:8], threshold=0.4, model=models)
    finally:
        project.release_lock()
    assert result.models == models
    log = _reject_log(project.path)[n_log:]
    assert {_text(r["molecule_key"]): _text(r["note"]) for r in log} == models


def test_a_threshold_reject_is_told_apart_from_a_manual_reject(tmp_path) -> None:
    from tether.services.ranking_reject import threshold_reject_held

    project, keys = ranked_store(tmp_path, movies=1)
    project.acquire_lock()
    try:
        project.reject(keys[6])  # a manual reject
        threshold_reject_held(project, [keys[7]], threshold=0.5, model="ranker X")
    finally:
        project.release_lock()
    log = {_text(r["molecule_key"]): r for r in _reject_log(project.path)}
    assert _text(log[keys[6]]["reason"]) == "unspecified" and math.isnan(log[keys[6]]["value"])
    assert _text(log[keys[7]]["reason"]) == "threshold" and log[keys[7]]["value"] == 0.5


@pytest.mark.parametrize(
    ("keys_of", "options", "message"),
    [
        (lambda k: [], {}, "at least one molecule"),
        (lambda k: [k[6], k[6]], {}, "each molecule once"),
        (lambda k: [k[6]], {"threshold": float("nan")}, "finite"),
        (lambda k: [k[6]], {"model": "  "}, "name the model"),
        (lambda k: [k[6]], {"model": "a\x00b"}, "cannot be stored"),
        (lambda k: [k[6]], {"by": "  "}, "name of the curator"),
        (lambda k: [k[6], "no-such-key"], {}, "no molecule"),
        (lambda k: [k[6], k[0]], {}, "decided already"),  # k[0] is accepted
        (lambda k: [k[6], k[1]], {}, "decided already"),  # k[1] is rejected
    ],
)
def test_the_writer_refuses_before_any_write(tmp_path, keys_of, options, message) -> None:
    from tether.services import RequestRefused
    from tether.services.ranking_reject import threshold_reject_held

    project, keys = ranked_store(tmp_path, movies=1)
    n_labels = len(_labels(project.path))
    project.acquire_lock()
    try:
        kwargs = {"threshold": 0.4, "model": "ranker X", **options}
        with pytest.raises(RequestRefused, match=message):
            threshold_reject_held(project, keys_of(keys), **kwargs)
    finally:
        project.release_lock()
    assert len(_labels(project.path)) == n_labels  # nothing written


def test_a_write_that_fails_part_way_names_what_it_wrote(tmp_path, monkeypatch) -> None:
    from tether.services.ranking_reject import ThresholdRejectIncomplete, threshold_reject_held

    project, keys = ranked_store(tmp_path, movies=1)
    real = type(project).reject
    calls = []

    def flaky(self, key, **kwargs):
        calls.append(key)
        if len(calls) == 2:
            raise OSError("disk full")
        return real(self, key, **kwargs)

    monkeypatch.setattr(type(project), "reject", flaky)
    project.acquire_lock()
    try:
        with pytest.raises(ThresholdRejectIncomplete) as caught:
            threshold_reject_held(project, keys[6:9], threshold=0.4, model="ranker X")
    finally:
        project.release_lock()
    assert caught.value.written == caught.value.logged == (keys[6],)


def _fail_reject_log(monkeypatch, *, after: int):
    """Let ``after`` reject-log rows through, then fail each one until the caller undoes it."""
    from tether.project import labels

    real, calls = labels._append_reject_log, []

    def flaky(*args, **kwargs):
        calls.append(args)
        if len(calls) > after:
            raise OSError("reject log write failed")
        return real(*args, **kwargs)

    monkeypatch.setattr(labels, "_append_reject_log", flaky)


def test_a_reject_whose_log_row_fails_is_named_as_written_but_not_logged(
    tmp_path, monkeypatch
) -> None:
    # #1895: the label is stored before its reason row, so the molecule is rejected.
    from tether.project.labels import curation_label_of
    from tether.services.ranking_reject import ThresholdRejectIncomplete, threshold_reject_held

    project, keys = ranked_store(tmp_path, movies=1)
    _fail_reject_log(monkeypatch, after=1)
    project.acquire_lock()
    try:
        with pytest.raises(ThresholdRejectIncomplete, match="failed after 1 of 3") as caught:
            threshold_reject_held(project, keys[6:9], threshold=0.4, model="ranker X")
    finally:
        project.release_lock()
    assert caught.value.written == tuple(keys[6:8])
    assert caught.value.logged == (keys[6],)
    assert [curation_label_of(project.path, k) for k in keys[6:9]] == [-1, -1, 0]


def test_a_store_unreadable_after_the_failure_claims_no_more_than_is_known(
    tmp_path, monkeypatch
) -> None:
    from tether.project import labels
    from tether.services.ranking_reject import ThresholdRejectIncomplete, threshold_reject_held

    project, keys = ranked_store(tmp_path, movies=1)

    def unreadable(_path, _key):
        raise OSError("bad block")

    def reject(_self, _key, **_kwargs):
        monkeypatch.setattr(labels, "curation_label_of", unreadable)
        raise OSError("disk full")

    monkeypatch.setattr(type(project), "reject", reject)
    project.acquire_lock()
    try:
        with pytest.raises(ThresholdRejectIncomplete, match="disk full") as caught:
            threshold_reject_held(project, [keys[6]], threshold=0.4, model="ranker X")
    finally:
        project.release_lock()
    assert caught.value.written == caught.value.logged == ()


def test_a_store_that_cannot_be_read_fails_before_any_write(tmp_path, monkeypatch) -> None:
    from tether.project import labels
    from tether.services import CommandFailed
    from tether.services.ranking_reject import threshold_reject_held

    project, keys = ranked_store(tmp_path, movies=1)
    n_labels = len(_labels(project.path))

    def unreadable(_path, _key):
        raise OSError("bad block")

    monkeypatch.setattr(labels, "curation_label_of", unreadable)
    project.acquire_lock()
    try:
        with pytest.raises(CommandFailed, match="cannot read .*bad block"):
            threshold_reject_held(project, [keys[6]], threshold=0.4, model="ranker X")
    finally:
        project.release_lock()
    assert len(_labels(project.path)) == n_labels


def test_the_texts_state_the_count() -> None:
    from tether.gui.threshold_reject import confirm_text, count_text, score_histogram

    assert count_text(1, 0.25, "m1") == "1 undecided molecule of movie m1 score below 0.25."
    assert confirm_text(3, 0.25, "m1").startswith(
        "Reject 3 undecided molecules of movie m1 whose ranker score is below 0.25?"
    )
    counts, edges = score_histogram([0.0, 0.04, 0.5, 1.0, float("nan")], n_bins=4)
    assert counts == [2, 0, 1, 1] and edges == [0.0, 0.25, 0.5, 0.75, 1.0]


# --- the window -----------------------------------------------------------------------------


@pytest.fixture
def shell(qapp, qtbot):
    from pyqtgraph.Qt import QtCore

    from tether.gui.shell import TetherShell

    qapp.sendPostedEvents(None, QtCore.QEvent.Type.DeferredDelete)
    s = TetherShell()
    qtbot.addWidget(s.window)
    yield s
    s.close()


@pytest.fixture
def answer(monkeypatch):
    """Answer the confirmation with ``answer["button"]`` and keep each question asked."""
    from pyqtgraph.Qt import QtWidgets

    state = {"button": QtWidgets.QMessageBox.StandardButton.Yes, "asked": []}

    def question(_parent, _title, text, *_args):
        state["asked"].append(text)
        return state["button"]

    monkeypatch.setattr(QtWidgets.QMessageBox, "question", staticmethod(question))
    return state


def _open(qtbot, shell, path) -> None:
    assert shell.load_project(path) is not None
    qtbot.waitUntil(lambda: not shell.ranker_busy, timeout=20000)
    assert shell._presort_fit is not None


def _select_movie(shell, movie: str) -> None:
    states = shell.molecule_view.states
    shell.molecule_list.setCurrentRow(next(i for i, s in enumerate(states) if s.movie_id == movie))


def _expected(shell, movie: str, threshold: float) -> list[str]:
    """The undecided keys of ``movie`` whose score is below ``threshold``, lowest first."""
    scores = shell._presort_fit.score_by_row
    rows = [
        (scores[s.row], s.row, s.molecule_key)
        for s in shell.molecule_view.states
        if s.movie_id == movie and s.curation == "undecided" and scores.get(s.row, 1.0) < threshold
    ]
    return [key for _, _, key in sorted(rows)]


def _threshold_for(shell, movie: str, n: int) -> float:
    """A threshold just above the ``n``-th lowest undecided score of ``movie``."""
    scores = sorted(
        shell._presort_fit.score_by_row[s.row]
        for s in shell.molecule_view.states
        if s.movie_id == movie and s.curation == "undecided"
    )
    return round(min(scores[n - 1] + 0.005, 1.0), 2)


@pytest.fixture
def theme_mode():
    """The ``theme`` module; the mode that a test selects goes back to what it was."""
    from tether.gui import theme

    before = theme.mode()
    yield theme
    theme.set_mode(before)


def _blend(theme, brush, background: str) -> str:
    """The ``#rrggbb`` seen where ``brush`` is painted over ``background``."""
    color = brush.color()
    pairs = zip(color.getRgb()[:3], theme.rgba(background)[:3], strict=True)
    mixed = (round(c * color.alphaF() + b * (1 - color.alphaF())) for c, b in pairs)
    return "#{:02x}{:02x}{:02x}".format(*mixed)


def _assert_histogram_colors(theme, dialog, name: str) -> None:
    """The plot of ``dialog`` has the colors of the theme ``name``, and its parts stand out."""
    active = theme.theme(name)
    background = active.color("plot-background")
    assert dialog.plot.backgroundBrush().color().name() == background
    for side in ("left", "bottom"):
        axis = dialog.plot.getPlotItem().getAxis(side)
        for pen in (axis.pen(), axis.textPen(), axis.tickPen()):
            assert pen.color().name() == active.color("plot-axis")
        assert axis.labelStyle["color"] == active.color("plot-axis")
    # WCAG 2.x asks 3 : 1 of a graphic: the outline of a bar and the line against the
    # background, and the line against a bar that it crosses.
    outline = dialog.histogram.opts["pen"].color()
    line = dialog.threshold_line
    assert outline.alpha() == line.pen.color().alpha() == 255
    fill = _blend(theme, dialog.histogram.opts["brush"], background)
    assert theme.contrast_ratio(outline.name(), background) >= 3
    for pen in (line.pen, line.hoverPen):
        assert theme.contrast_ratio(pen.color().name(), background) >= 3
        assert theme.contrast_ratio(pen.color().name(), fill) >= 3
    assert line.hoverPen.widthF() > line.pen.widthF()  # the line shows that it can be dragged


@pytest.mark.gui
@_needs_qt
def test_the_histogram_has_the_colors_of_the_theme(qtbot, theme_mode) -> None:
    # #2278: it kept the black background of pyqtgraph in the light theme.
    from tether.gui.threshold_reject import ThresholdRejectDialog

    states = [_state(row, key, "undecided") for row, key in enumerate("abc")]
    names = {state.row: state.molecule_key for state in states}
    for name in theme_mode.THEME_NAMES:
        theme_mode.set_mode(name)
        dialog = ThresholdRejectDialog("m1", states, names, {0: 0.1, 1: 0.12, 2: 0.8})
        qtbot.addWidget(dialog.dialog)
        _assert_histogram_colors(theme_mode, dialog, name)
    # An open dialog follows a change of the theme, for example of the system's; a closed
    # one is no longer called.
    dialog.dialog.open()
    for name in theme_mode.THEME_BASES:
        theme_mode.set_mode(name)
        _assert_histogram_colors(theme_mode, dialog, name)
    dialog.dialog.close()
    theme_mode.set_mode("light")
    _assert_histogram_colors(theme_mode, dialog, "dark")


@pytest.mark.gui
@_needs_qt
def test_nothing_is_rejected_without_a_confirmed_action(qtbot, shell, tmp_path, answer) -> None:
    from pyqtgraph.Qt import QtWidgets

    project, keys = ranked_store(tmp_path, movies=2)
    n_labels = len(_labels(project.path))
    _open(qtbot, shell, project.path)
    assert len(_labels(project.path)) == n_labels  # the fit and the sort write nothing
    _select_movie(shell, "mov-1")
    dialog = shell.show_threshold_reject()
    assert dialog is not None and dialog.dialog.isVisible()
    assert dialog.threshold == 0.0 and dialog.candidates() == ()
    assert not dialog.reject_button.isEnabled()
    dialog.set_threshold(1.0)
    assert len(_labels(project.path)) == n_labels  # the dialog writes nothing
    answer["button"] = QtWidgets.QMessageBox.StandardButton.Cancel
    n = len(dialog.candidates())
    assert n > 0
    dialog.reject_button.click()
    assert answer["asked"] and answer["asked"][0].startswith(f"Reject {n} undecided molecules")
    assert len(_labels(project.path)) == n_labels  # cancelled: nothing written
    assert shell.status_message == "Threshold-reject cancelled: nothing written"
    assert shell.undo_stack.undo_count == 0


@pytest.mark.gui
@_needs_qt
def test_the_confirmed_count_is_the_count_written_and_decided_ones_stay(
    qtbot, shell, tmp_path, answer
) -> None:
    project, keys = ranked_store(tmp_path, movies=2)
    _open(qtbot, shell, project.path)
    _select_movie(shell, "mov-2")
    from tether.project.labels import curation_labels

    decided = {k: v for k, v in curation_labels(project.path).items() if v != 0}
    threshold = _threshold_for(shell, "mov-2", 2)
    expected = _expected(shell, "mov-2", threshold)
    assert len(expected) >= 2

    dialog = shell.show_threshold_reject()
    dialog.set_threshold(threshold)
    assert [c.molecule_key for c in dialog.candidates()] == expected
    assert dialog.count_label.text() == (
        f"{len(expected)} undecided molecules of movie mov-2 score below {threshold:.2f}."
    )
    assert dialog.candidate_list.count() == len(expected)
    assert dialog.reject_button.text() == f"Reject {len(expected)}…"
    # The line on the histogram follows the box.
    assert dialog.threshold_line.value() == pytest.approx(threshold)
    assert sum(dialog.histogram.opts["height"]) == sum(
        1 for s in shell.molecule_view.states if s.movie_id == "mov-2"
    )

    n_labels, n_log = len(_labels(project.path)), len(_reject_log(project.path))
    dialog.reject_button.click()
    assert shell.threshold_reject_dialog is None
    assert answer["asked"][0].startswith(f"Reject {len(expected)} undecided molecules of movie")
    labels, log = _labels(project.path), _reject_log(project.path)
    assert len(labels) - n_labels == len(expected)  # the confirmed count
    assert [_text(r["molecule_key"]) for r in labels[n_labels:]] == expected
    new = log[n_log:]
    assert [_text(r["reason"]) for r in new] == ["threshold"] * len(expected)
    assert all(r["value"] == pytest.approx(threshold) for r in new)
    assert all(_text(r["note"]).startswith("ranker fitted when the project opened") for r in new)
    # A decided molecule never changes; the other movie is not touched.
    now = curation_labels(project.path)
    assert all(now[k] == v for k, v in decided.items())
    for state in shell.molecule_view.states:
        if state.molecule_key in expected:
            assert state.curation == "rejected"
    assert shell.status_message.startswith(
        f"Threshold-rejected {len(expected)} undecided molecules of movie mov-2"
    )


@pytest.mark.gui
@_needs_qt
def test_one_undo_restores_every_molecule_and_the_log_keeps_both(
    qtbot, shell, tmp_path, answer
) -> None:
    from tether.project.labels import curation_labels

    project, keys = ranked_store(tmp_path, movies=1)
    _open(qtbot, shell, project.path)
    threshold = _threshold_for(shell, "mov-1", 3)
    expected = _expected(shell, "mov-1", threshold)
    before = curation_labels(project.path)
    n_labels, n_log = len(_labels(project.path)), len(_reject_log(project.path))
    assert shell.threshold_reject(threshold) == len(expected)
    n = len(expected)
    assert shell.undo_stack.undo_count == 1  # one step for all of them
    assert shell.undo_action.text() == f"&Undo threshold-reject of {n} molecules"

    assert shell.undo()
    assert curation_labels(project.path) == before
    labels, log = _labels(project.path), _reject_log(project.path)
    # Both events stay: n rejects, then n restores, appended.
    assert len(labels) - n_labels == 2 * n
    assert [_text(r["event"]) for r in log[n_log:]] == ["reject"] * n + ["restore"] * n
    assert all(
        s.curation == "undecided" for s in shell.molecule_view.states if s.molecule_key in expected
    )

    assert shell.redo()
    log = _reject_log(project.path)
    assert all(curation_labels(project.path)[k] == -1 for k in expected)
    assert [_text(r["reason"]) for r in log[-n:]] == ["threshold"] * n
    assert all(r["value"] == pytest.approx(threshold) for r in log[-n:])


@pytest.mark.gui
@_needs_qt
def test_an_edit_of_one_molecule_after_it_drops_the_step(qtbot, shell, tmp_path, answer) -> None:
    project, keys = ranked_store(tmp_path, movies=1)
    _open(qtbot, shell, project.path)
    threshold = _threshold_for(shell, "mov-1", 2)
    expected = _expected(shell, "mov-1", threshold)
    shell.threshold_reject(threshold)
    project_handle = shell._curation_project
    project_handle.unreject(expected[0])  # an edit the undo list does not hold
    assert not shell.undo()
    assert "no longer on the lists" in shell.status_message
    assert shell.undo_stack.undo_count == 0


@pytest.mark.gui
@_needs_qt
def test_a_dropped_step_drops_every_molecule_s_earlier_steps(
    qtbot, shell, tmp_path, answer
) -> None:
    # CodeRabbit review of 3863684 (Major): when the bulk step no longer matches the store,
    # every molecule of it loses its earlier steps, so no later undo takes back an edit
    # that the lists do not hold.
    from tether.gui.curation import CurationAction
    from tether.project.labels import curation_labels

    project, keys = ranked_store(tmp_path, movies=1)
    _open(qtbot, shell, project.path)
    scores = shell._presort_fit.score_by_row
    states = shell.molecule_view.states
    # G: the undecided molecule with the highest score, so it is not the first of the step.
    g_row = max(
        (i for i, s in enumerate(states) if s.curation == "undecided"),
        key=lambda i: scores[states[i].row],
    )
    g = states[g_row].molecule_key
    for action in (CurationAction.REJECT, None):  # reject G, then un-reject it: two steps
        shell.molecule_list.setCurrentRow(g_row)
        if action is None:
            shell.unreject_button.click()
        else:
            shell._curate_current(action)
    assert curation_labels(project.path)[g] == 0
    assert shell.undo_stack.undo_count == 2
    n = shell.threshold_reject(1.5)  # every undecided molecule, G last
    assert n >= 2 and curation_labels(project.path)[g] == -1
    shell._curation_project.unreject(g)  # an edit the undo list does not hold
    assert not shell.undo()
    assert "no longer on the lists" in shell.status_message
    assert shell.undo_stack.undo_count == 0  # the two steps of G left the list too
    assert curation_labels(project.path)[g] == 0


def _names(shell, keys) -> str:
    return ", ".join(shell.molecule_name(key) for key in keys)


@pytest.mark.gui
@_needs_qt
def test_a_reject_that_fails_on_its_log_row_names_and_undoes_every_changed_molecule(
    qtbot, shell, tmp_path, answer, monkeypatch
) -> None:
    # #1895: the molecule whose reason row failed is rejected, so the count, the message and
    # the one undo step hold it too.
    from tether.project.labels import curation_labels

    project, _ = ranked_store(tmp_path, movies=1)
    _open(qtbot, shell, project.path)
    threshold = _threshold_for(shell, "mov-1", 3)
    expected = _expected(shell, "mov-1", threshold)
    assert len(expected) >= 3
    before = curation_labels(project.path)
    with monkeypatch.context() as patch:
        _fail_reject_log(patch, after=1)
        assert shell.threshold_reject(threshold) == 2
    now = curation_labels(project.path)
    assert [now[k] for k in expected] == [-1, -1] + [0] * (len(expected) - 2)
    assert shell.status_message == (
        "Threshold-reject of movie mov-1 failed: "
        f"1 rejected ({_names(shell, expected[:1])}); "
        f"1 rejected without a stored reason ({_names(shell, expected[1:2])}); "
        f"{len(expected) - 2} not rejected ({_names(shell, expected[2:])}). "
        "Cause: reject log write failed. Edit > Undo takes the rejects back"
    )
    message = shell.messages.history[-1]
    assert message.level.value == "error"
    assert len(message.details) == len(expected)
    assert all(key in line for key, line in zip(expected, message.details, strict=True))
    shown = {s.molecule_key: s.curation for s in shell.molecule_view.states}
    assert [shown[k] for k in expected[:3]] == ["rejected", "rejected", "undecided"]

    entry = shell.undo_stack.undo_entry
    assert entry is not None and entry.keys == tuple(expected[:2])
    assert shell.undo()
    assert curation_labels(project.path) == before


@pytest.mark.gui
@_needs_qt
def test_a_redo_stores_the_reason_that_the_failed_reject_did_not(
    qtbot, shell, tmp_path, answer, monkeypatch
) -> None:
    # #2305: the molecule rejected without a reason row reads "unspecified", a reason that
    # nobody gave. The redo stores the threshold and the model of the action for it too.
    from tether.project.labels import curation_labels
    from tether.services.ranking_reject import model_identity

    project, _ = ranked_store(tmp_path, movies=1)
    _open(qtbot, shell, project.path)
    threshold = _threshold_for(shell, "mov-1", 3)
    expected = _expected(shell, "mov-1", threshold)
    with monkeypatch.context() as patch:
        _fail_reject_log(patch, after=1)
        assert shell.threshold_reject(threshold) == 2
    logged = len(_reject_log(project.path))

    assert shell.undo(), shell.status_message
    assert shell.redo(), shell.status_message

    new = [row for row in _reject_log(project.path)[logged:] if _text(row["event"]) == "reject"]
    model = model_identity(shell._presort_fit, shell.molecule_view.states[0].row)
    assert [
        (_text(row["molecule_key"]), _text(row["reason"]), _text(row["note"]), float(row["value"]))
        for row in new
    ] == [(key, "threshold", model, threshold) for key in expected[:2]]
    log = [row for row in _reject_log(project.path) if _text(row["molecule_key"]) in expected]
    assert "unspecified" not in {_text(row["reason"]) for row in log}

    # The redone step is still one that an undo takes back, unless another edit came after it.
    assert shell.undo() and shell.redo()
    shell._curation_project.accept(expected[1])
    assert not shell.undo()
    assert "was changed since by an edit" in shell.status_message
    now = curation_labels(project.path)
    assert [now[k] for k in expected[:3]] == [-1, 1, 0]


@pytest.mark.gui
@_needs_qt
@pytest.mark.parametrize("redo", [False, True])
def test_a_part_way_undo_or_redo_names_what_it_wrote_and_overwrites_no_later_edit(
    qtbot, shell, tmp_path, answer, monkeypatch, redo
) -> None:
    from tether.project.labels import curation_labels

    project, _ = ranked_store(tmp_path, movies=1)
    _open(qtbot, shell, project.path)
    threshold = _threshold_for(shell, "mov-1", 3)
    expected = _expected(shell, "mov-1", threshold)
    n = len(expected)
    assert n >= 3 and shell.threshold_reject(threshold) == n
    if redo:
        assert shell.undo()
    with monkeypatch.context() as patch:
        _fail_reject_log(patch, after=1)
        assert not (shell.redo() if redo else shell.undo())
    # The second molecule has its new label, and only its log row is missing.
    new, old = (-1, 0) if redo else (0, -1)
    now = curation_labels(project.path)
    assert [now[k] for k in expected] == [new, new] + [old] * (n - 2)
    verb = "Redo" if redo else "Undo"
    if redo:  # its reason is part of a reject, so the message says that it is missing
        wrote = (
            f"1 written back ({_names(shell, expected[:1])}); "
            f"1 written back without a stored reason ({_names(shell, expected[1:2])}); "
        )
    else:
        wrote = f"2 written back ({_names(shell, expected[:2])}); "
    assert shell.status_message == (
        f"{verb} threshold-reject of {n} molecules failed: {wrote}"
        f"{n - 2} not written back ({_names(shell, expected[2:])}). "
        f"Cause: reject log write failed. The step is no longer on the {verb} list"
    )
    assert len(shell.messages.history[-1].details) == n
    shown = {s.molecule_key: s.curation for s in shell.molecule_view.states}
    assert [shown[k] for k in expected] == [
        {-1: "rejected", 0: "undecided"}[now[k]] for k in expected
    ]

    # An edit made after the failure stays: no step of these molecules is left to replay.
    shell._curation_project.accept(expected[0])
    assert shell.undo_stack.undo_count == shell.undo_stack.redo_count == 0
    assert not shell.undo() and not shell.redo()
    assert curation_labels(project.path)[expected[0]] == 1


@pytest.mark.gui
@_needs_qt
def test_a_lock_lost_part_way_through_a_bulk_undo_stops_its_writes(
    qtbot, shell, tmp_path, answer, monkeypatch
) -> None:
    # #1895: another writer can edit the project once the lock is gone, so each molecule's
    # write checks the lock first, as the window undo of a movie does (#1959).
    from tether.project.labels import curation_labels

    project, _ = ranked_store(tmp_path, movies=1)
    _open(qtbot, shell, project.path)
    threshold = _threshold_for(shell, "mov-1", 3)
    expected = _expected(shell, "mov-1", threshold)
    assert shell.threshold_reject(threshold) == len(expected)
    real, calls = shell._guard_session_write, []

    def guard(handle, nonce):
        calls.append(nonce)
        if len(calls) == 3:  # the step's own check, the first molecule, then the second
            raise OSError("the lock was lost")
        real(handle, nonce)

    monkeypatch.setattr(shell, "_guard_session_write", guard)
    assert not shell.undo()
    now = curation_labels(project.path)
    assert [now[k] for k in expected] == [0] + [-1] * (len(expected) - 1)
    assert f"1 written back ({_names(shell, expected[:1])}); " in shell.status_message
    assert f"{len(expected) - 1} not written back (" in shell.status_message


@pytest.mark.gui
@_needs_qt
def test_a_part_way_failure_names_ten_molecules_and_lists_every_one(shell) -> None:
    keys = [f"key-{i}" for i in range(12)]
    shell._post_part_way("Undo x", (("written", keys), ("not written", ())), OSError("full."))
    message = shell.messages.history[-1]
    assert message.text == (
        f"Undo x failed: 12 written ({', '.join(keys[:10])} and 2 more). Cause: full"
    )
    assert message.details == tuple(f"{key}: written (key {key})" for key in keys)


@pytest.mark.gui
@_needs_qt
def test_no_scores_means_no_threshold_reject(qtbot, shell, tmp_path) -> None:
    project, _ = ranked_store(tmp_path, movies=1, features=False)
    assert shell.load_project(project.path) is not None
    qtbot.waitUntil(lambda: not shell.ranker_busy, timeout=20000)
    assert not shell.threshold_reject_button.isEnabled()
    assert "ranker has no scores" in shell.threshold_reject_button.toolTip()
    assert shell.show_threshold_reject() is None
    assert shell.threshold_reject(0.9) == 0


@pytest.mark.gui
@_needs_qt
def test_the_rejected_bin_states_its_count_and_un_rejects_in_one_click(
    qtbot, shell, tmp_path, answer
) -> None:
    from tether.gui.molecule_list import rejected_bin_text

    project, _ = ranked_store(tmp_path, movies=1)
    _open(qtbot, shell, project.path)
    view = shell.molecule_view
    box = view.filter_box
    assert box.itemText(box.findData("rejected")) == rejected_bin_text(3) == "Rejected bin (3)"
    n = shell.threshold_reject(_threshold_for(shell, "mov-1", 2))
    assert n >= 2
    assert box.itemText(box.findData("rejected")) == f"Rejected bin ({3 + n})"
    view.set_filter("rejected")
    shown = [i for i in range(shell.molecule_list.count()) if view.shown(i)]
    assert len(shown) == 3 + n
    shell.molecule_list.setCurrentRow(shown[0])
    shell.unreject_button.click()
    assert box.itemText(box.findData("rejected")) == f"Rejected bin ({2 + n})"
    assert sum(1 for i in range(shell.molecule_list.count()) if view.shown(i)) == 2 + n


@pytest.mark.gui
@_needs_qt
def test_the_rejected_are_left_out_by_default_and_the_box_decides_the_project_fit(
    qtbot, shell, tmp_path, monkeypatch
) -> None:
    from tether.gui.idealize_project import ProjectFit

    project, keys = ranked_store(tmp_path, movies=1)
    _open(qtbot, shell, project.path)
    box = shell.analysis_section.rejected_box
    assert box.isChecked() and shell.exclude_rejected
    assert box.isVisibleTo(shell.analysis_section.widget)
    started = []
    monkeypatch.setattr(
        shell._tasks, "start", lambda _fn, fit, **_kw: started.append(fit) or object()
    )
    labels = len(_labels(project.path))
    states = shell.molecule_view.states

    dialog = shell.show_idealize_dialog()
    assert dialog.rejected == "Rejected molecules are left out."
    assert dialog.choice().include_rejected is False
    box.setChecked(False)  # while the dialog is open, it follows the box
    assert not shell.exclude_rejected
    assert dialog.rejected == "Rejected molecules are fitted too."
    assert dialog.choice().include_rejected is True
    dialog.dialog.reject()

    assert shell.idealize_project(ProjectFit())
    assert started[-1].include_rejected is True
    box.setChecked(True)
    assert shell.idealize_project(ProjectFit(include_rejected=True))
    assert started[-1].include_rejected is False  # the box decides, not the caller
    assert shell.idealize_project(ProjectFit(stale_only=True))
    assert started[-1].include_rejected is False  # a refit keeps its stored settings
    # Nothing else changes: no label, no list row, no filter.
    assert len(_labels(project.path)) == labels
    assert shell.molecule_view.states == states
    assert shell.molecule_view.filter_key == "all"


def _keys_of(project, request, accepted_only) -> list[str]:
    """The ``molecule_key`` of each molecule that the ``idealize`` command takes for *request*."""
    from tether.services.idealize import fit_scope

    scope = fit_scope(project, request.conditions)
    key_of = {row.molecule_id: row.molecule_key for row in scope.rows}
    taken = scope.taken(accepted_only=accepted_only, include_rejected=request.include_rejected)
    return [key_of[molecule_id] for molecule_id in taken]


def test_a_fit_with_rejected_molecules_takes_them_too(tmp_path, monkeypatch) -> None:
    from tether.gui.idealize_project import ProjectFit, fit_project
    from tether.services import idealize as service

    project, keys = ranked_store(tmp_path, movies=1)
    seen = {}

    def run_held(request, _project, *, accepted_only, **_kwargs):
        seen["keys"] = _keys_of(project, request, accepted_only)
        seen["include_rejected"] = request.include_rejected
        return service.IdealizeResult(project=project.path)

    monkeypatch.setattr(service, "run_held", run_held)
    fit_project(project, ProjectFit(nstates=2))
    assert seen == {"keys": [keys[0], keys[2], keys[4]], "include_rejected": False}
    fit_project(project, ProjectFit(nstates=2, include_rejected=True))
    assert seen == {
        "keys": [keys[0], keys[2], keys[4], keys[1], keys[3], keys[5]],
        "include_rejected": True,
    }


def test_the_plot_service_draws_rejected_molecules_only_when_asked(tmp_path) -> None:
    from tether.services.plots import PlotSeries, compose_plot

    project, keys = ranked_store(tmp_path, movies=1)
    series = [PlotSeries("all")]
    left_out = compose_plot(project.path, "population_apparent_e_histogram", series)
    drawn = compose_plot(
        project.path, "population_apparent_e_histogram", series, include_rejected=True
    )
    assert left_out.drawn and drawn.drawn
    (_, without), (_, with_rejected) = left_out.results[0], drawn.results[0]
    # ranked_store rejects 3 of the 10 molecules of its movie.
    assert (without.n_molecules, with_rejected.n_molecules) == (7, 10)
    assert "include_rejected" not in left_out.export_parameters()  # main's export, unchanged
    assert drawn.export_parameters()["include_rejected"] is True
    assert (
        compose_plot(
            project.path, "population_apparent_e_histogram", series, include_rejected=False
        ).export_parameters()
        == left_out.export_parameters()
    )


def test_the_plot_service_passes_the_choice_to_the_stale_count_and_the_movies(
    tmp_path, monkeypatch
) -> None:
    from tether.services import plots

    project, keys = ranked_store(tmp_path, movies=1)
    series = [plots.PlotSeries("all")]
    seen = []
    real = plots._series_movies

    def series_movies(*args, include_rejected=False, **kwargs):
        seen.append(include_rejected)
        return real(*args, include_rejected=include_rejected, **kwargs)

    monkeypatch.setattr(plots, "_series_movies", series_movies)
    for include in (False, True):
        plots.compose_plot(
            project.path,
            "population_raw_fret_cloud",
            series,
            frame_times={"mov-1": 0.1},
            include_rejected=include,
        )
    assert seen == [False, True]


@pytest.mark.gui
@_needs_qt
def test_the_rejected_box_decides_the_analyze_histogram(
    qtbot, shell, tmp_path, monkeypatch
) -> None:
    from tether.gui import analysis_section

    project, keys = ranked_store(tmp_path, movies=1)
    _open(qtbot, shell, project.path)
    section = shell._analysis_section
    assert section.include_rejected is False
    calls = []
    real = analysis_section.compose_plot

    def compose(*args, **kwargs):
        calls.append(kwargs.get("include_rejected"))
        return real(*args, **kwargs)

    monkeypatch.setattr(analysis_section, "compose_plot", compose)
    shell.analysis_section.rejected_box.setChecked(False)
    assert section.include_rejected is True
    assert calls and calls[-1] is True
    shell.analysis_section.rejected_box.setChecked(True)
    assert section.include_rejected is False
    assert calls[-1] is False


def test_a_fit_with_rejected_molecules_alone_starts_when_they_are_included(
    tmp_path, monkeypatch
) -> None:
    # Codex review of 44f46bc: with no accepted molecule, the fit must still take the
    # rejected ones when their box is off, and the dialog must allow it.
    from tether.gui.idealize_project import ProjectFit, fit_project, fit_refusal
    from tether.services import idealize as service
    from tether.services.ranking_reject import rejected_counts

    project, keys = ranked_store(tmp_path, movies=1)
    for key in (keys[0], keys[2], keys[4]):  # reject every accepted molecule
        project.reject(key)
    seen = {}

    def run_held(request, _project, *, accepted_only, **_kwargs):
        seen["keys"] = _keys_of(project, request, accepted_only)
        return service.IdealizeResult(project=project.path)

    monkeypatch.setattr(service, "run_held", run_held)
    with pytest.raises(ValueError, match="no molecule is accepted; accept"):
        fit_project(project, ProjectFit(nstates=2))
    fit_project(project, ProjectFit(nstates=2, include_rejected=True))
    assert seen["keys"] == keys[:6]

    monkeypatch.setattr(service, "sidecar_problem", lambda *_a: None)
    facts = service.read_fit_facts(project)
    counts = rejected_counts(project, facts.conditions)
    assert counts[None] == 6
    assert fit_refusal(ProjectFit(), facts, counts) == (
        "No molecule is accepted. Accept molecules first."
    )
    assert fit_refusal(ProjectFit(include_rejected=True), facts, counts) is None
    assert fit_refusal(ProjectFit(include_rejected=True), facts, {None: 0}) == (
        "No molecule is accepted or rejected. Curate molecules first."
    )
    for key in keys[:6]:
        project.unreject(key)
    with pytest.raises(ValueError, match="accepted or rejected; curate"):
        fit_project(project, ProjectFit(nstates=2, include_rejected=True))


def _set_conditions(path, conditions, *, same_key=()) -> None:
    """Put each row of ``/molecules`` in its condition; the rows ``same_key`` share one key."""
    import h5py

    with h5py.File(path, "r+") as f:
        table = f["molecules"]["table"]
        molecules = table[:]
        molecules["condition_id"] = conditions
        for row in same_key:
            molecules["molecule_key"][row] = molecules["molecule_key"][same_key[0]]
        table[:] = molecules


def test_rejected_counts_count_each_condition(tmp_path) -> None:
    from tether.services.ranking_reject import rejected_counts

    project, _keys = ranked_store(tmp_path, movies=1)
    # ranked_store rejects the bad ones of the first six rows: rows 1, 3 and 5.
    _set_conditions(project.path, ["A", "B", "A", "A", "A", "A", "B", "B", "B", "B"])
    assert rejected_counts(project, ("A", "B", "C")) == {None: 3, "A": 2, "B": 1, "C": 0}
    assert rejected_counts(project) == {None: 3}


def test_rejected_counts_judge_each_molecule_by_its_own_row(tmp_path) -> None:
    """A ``molecule_key`` can name several rows (PRD §7.10), also in two conditions (#2348)."""
    from tether.services.ranking_reject import rejected_counts

    project, _keys = ranked_store(tmp_path, movies=1)
    # Rows 1 and 3 are rejected, in A; row 6 is undecided, in B. The three share one key.
    _set_conditions(project.path, ["A"] * 6 + ["B"] * 4, same_key=(1, 3, 6))
    assert rejected_counts(project, ("A", "B")) == {None: 3, "A": 3, "B": 0}


@pytest.mark.gui
@_needs_qt
def test_the_fit_dialog_allows_rejected_molecules_alone_once_the_box_is_off(
    qtbot, shell, tmp_path, monkeypatch
) -> None:
    from tether.services import idealize as service

    monkeypatch.setattr(service, "sidecar_problem", lambda *_a: None)
    project, keys = ranked_store(tmp_path, movies=1)
    for key in (keys[0], keys[2], keys[4]):
        project.reject(key)
    assert shell.load_project(project.path) is not None  # no ranker: no accepted molecule
    dialog = shell.show_idealize_dialog()
    assert dialog.reason == "No molecule is accepted. Accept molecules first."
    shell.analysis_section.rejected_box.setChecked(False)
    assert dialog.reason == ""
    shell.analysis_section.rejected_box.setChecked(True)
    assert dialog.reason == "No molecule is accepted. Accept molecules first."
    dialog.dialog.reject()


@pytest.mark.gui
@_needs_qt
def test_the_fit_dialog_offers_no_run_for_a_rejected_molecule_of_another_condition(
    qtbot, shell, tmp_path, monkeypatch
) -> None:
    from tether.gui.idealize_project import ProjectFit
    from tether.services import idealize as service

    monkeypatch.setattr(service, "sidecar_problem", lambda *_a: None)
    project, _keys = ranked_store(tmp_path, movies=1)
    # Row 6 is undecided, in B, and has the key of row 1, which is rejected, in A (#2348).
    _set_conditions(project.path, ["A"] * 6 + ["B"] * 4, same_key=(1, 6))
    assert shell.load_project(project.path) is not None
    shell.analysis_section.rejected_box.setChecked(False)
    dialog = shell.show_idealize_dialog()
    dialog.set_choice(ProjectFit(condition="A"))
    assert dialog.ok_button.isEnabled()
    dialog.set_choice(ProjectFit(condition="B"))
    assert dialog.reason == (
        "No molecule is accepted or rejected in condition B. Curate molecules first."
    )
    assert not dialog.ok_button.isEnabled()
    dialog.dialog.reject()
