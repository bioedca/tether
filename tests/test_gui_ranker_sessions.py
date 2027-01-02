# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""The Ranker dock's model sessions follow a corrected condition and the project's lock.

In a project that another session holds, the dock gives the reason of the read-only banner, also
after the banner judged the lock again (#2416).

The dock keeps one model session for each condition of the open project (#640). **Process →
Conditions…** can give molecules another ``condition_id`` (#1892). The rules under test:

1. After a re-key, the dock shows the corrected condition and its model, the old condition's
   session is closed, and a retrain trains and saves the corrected condition's model.
2. After a merge, the model of the destination sorts the movies that came to it, and the open
   movie keeps its order and its scores.
3. A retrain that ends after its condition was corrected is not saved, and the dock says so.
   An offer to retrain that was made while the list was ranked is renewed when that ends.
4. With no change of a condition, every session stays as it is.
5. The offer to retrain names the movie and never says that it is finished: only **Finish
   curation…** records that (#2379).

A threshold reject (#643) follows the models of the sessions too (#1920):

6. Its reason row names the model that gave the score of the molecule: the condition's model
   after a load or a retrain, and the earlier one in the open movie, which keeps its scores.
7. **Threshold-reject…** turns on when a load or a first retrain gives the first scores.

The first text of the dock follows the scores too (#2440):

8. After a load or a retrain it names each model that gave a score of the list, and the movie
   that kept its order. With no score it claims no sort. It goes to the dock only.
   The status bar and the line of a retrain claim no sort either, and **File order** and **Go to
   recommended** stay off while no trace has a score (#2527).
   When the dock drops a condition's model whose file is gone, the text says that the scores are
   those of a model that is no longer loaded, and the order stays (#2455).

The controls and the records follow the sessions (#1897):

9. The buttons and the offer change with no new selection when another writer or the ranker starts
   or ends, and when the project's lock is lost.
10. **Retrain model** has the state of the condition that it retrains, and its tooltip names it.
11. An offer that is made during a retrain stands after it.
12. A refused **Load model…** leaves the model in use as it is, with its lock.
13. A takeover of the project's lock during the fit refuses the save.
14. A model lock that cannot be released is tried again, and the window still closes. **Load
    model…** of that file tries it too, so **Retrain model** is on after the first load that can
    release the lock. Before that, the dock says that Tether itself still has the lock, until the
    retry of the window releases it and the model in use takes it (#2529). The retry includes the
    lock of a file that **Load model…** refused, and a take that fails after the release (#2580).
    It includes the lock of a file that could not be read under it, and of a file that the open
    of a project refused (#2737).

All tests run headless over real ``.tether`` stores and the real Conditions window.
"""

from __future__ import annotations

import datetime as dt
import importlib.util
import threading
from collections.abc import Callable
from pathlib import Path

import pytest

pytest.importorskip("h5py")
pytest.importorskip("sklearn")

from test_services_ranking import ranked_store  # noqa: E402
from tether.io.filename import ConditionKey  # noqa: E402

_HAS_QT = all(importlib.util.find_spec(m) is not None for m in ("pyqtgraph", "PySide6"))
_needs_qt = pytest.mark.skipif(not _HAS_QT, reason="pyqtgraph/PySide6 not installed")
pytestmark = [pytest.mark.gui, _needs_qt]

_CORRECTED = ConditionKey(construct_variant="Corrected", ligand="tRNA")
_NEW = _CORRECTED.condition_id()


@pytest.fixture
def shell(qapp, qtbot):
    from tether.gui.shell import TetherShell

    s = TetherShell()
    qtbot.addWidget(s.window)
    yield s
    s.close()


def _idle(qtbot, shell) -> None:
    qtbot.waitUntil(lambda: not shell.ranker_busy, timeout=20000)


def _open(qtbot, shell, path) -> None:
    assert shell.load_project(path) is not None
    _idle(qtbot, shell)


def _column(path, name: str) -> list[str]:
    from tether.imaging.extract import read_molecules

    return [v.decode() if isinstance(v, bytes) else str(v) for v in read_molecules(path)[name]]


def _select(shell, store_row: int) -> None:
    shell.molecule_list.setCurrentRow(shell._list_row(store_row))


def _scores(shell) -> dict[int, float]:
    return dict(zip(shell.list_store_rows, shell.molecule_view.scores, strict=True))


def _in_conditions_window(shell, act: Callable[[object], object]) -> object:
    """Open **Process → Conditions…**, run ``act`` on the window, close it; return its result."""
    from pyqtgraph.Qt import QtCore

    done: list[object] = []

    def run() -> None:
        dialog = shell._active_conditions_dialog
        try:
            done.append(act(dialog))
        finally:  # close the modal loop on every path, so a regression fails and does not hang
            dialog.dialog.accept()

    QtCore.QTimer.singleShot(0, run)
    shell._validate_conditions_dialog()
    assert done, shell.status_message
    return done[0]


def _correct(shell, old: str, key: ConditionKey = _CORRECTED) -> None:
    def act(dialog):
        dialog.confirm_merge = lambda preview: True
        return dialog.apply_correction(old, key)

    result = _in_conditions_window(shell, act)
    assert result is not None and result.to_condition_id == key.condition_id()


def _retrain(qtbot, shell) -> None:
    assert shell.retrain_model(), shell.ranker_panel.offer_text
    _idle(qtbot, shell)
    assert "retrained and saved" in shell.ranker_panel.offer_text, shell.ranker_panel.offer_text


# --- 1. a re-key --------------------------------------------------------------------------


def test_a_rekey_gives_the_dock_and_the_retrain_the_corrected_condition(
    qtbot, shell, tmp_path
) -> None:
    from tether.ml.persistence import load_model
    from tether.project.model_artifact import artifact_sha256, model_writer, read_model_reference
    from tether.services.ranking import default_model_path

    project, _ = ranked_store(tmp_path)
    (old,) = set(_column(project.path, "condition_id"))
    movies = _column(project.path, "movie_id")
    old_path, new_path = (default_model_path(project.path, c) for c in (old, _NEW))
    _open(qtbot, shell, project.path)
    _select(shell, 0)
    _retrain(qtbot, shell)  # the old condition has a model, and this session holds its lock
    old_file = artifact_sha256(old_path)
    _select(shell, movies.index(movies[-1]))  # the next movie: the dock offers a retrain
    assert f"condition {old}" in shell.ranker_panel.offer_text
    order = shell.list_store_rows

    _correct(shell, old)

    text = shell.ranker_panel.condition_model_text
    assert _NEW in text and "No model loaded" in text and old not in text
    assert f"condition {_NEW}" in shell.ranker_panel.offer_text
    assert set(shell.model_sessions) == {_NEW}
    assert shell.list_store_rows == order
    with model_writer(old_path):  # the old model's lock is free
        pass

    _retrain(qtbot, shell)
    assert load_model(new_path).condition_id == _NEW
    assert read_model_reference(project.path, _NEW) is not None
    assert artifact_sha256(old_path) == old_file

    # Back to the old details: the model that this run saved for them is loaded again.
    back = ConditionKey(construct_variant="Back", ligand="tRNA")
    _correct(shell, _NEW, back)
    _correct(shell, back.condition_id())
    assert f"Model loaded from {new_path}" in shell.ranker_panel.condition_model_text


# --- 2. a merge ---------------------------------------------------------------------------


def test_a_merge_sorts_the_next_movies_by_the_model_and_keeps_the_open_one(
    qtbot, shell, tmp_path
) -> None:
    import h5py

    from tether.project.condition_model import train_condition_model
    from tether.project.conditions import register_condition
    from tether.project.model_artifact import model_writer
    from tether.services.ranking import default_model_path, model_scores

    project, _ = ranked_store(tmp_path, movies=3)
    movies = _column(project.path, "movie_id")
    names = list(dict.fromkeys(movies))
    rows = {m: [r for r, name in enumerate(movies) if name == m] for m in names}
    open_movie, moved, kept = names
    register_condition(project.path, _CORRECTED)
    with h5py.File(project.path, "r+") as f:  # the last movie is of the other condition
        table = f["molecules"]["table"]
        data = table[:]
        old = data["condition_id"][0].decode()
        data["condition_id"][rows[kept]] = _NEW
        table[:] = data
    path = default_model_path(project.path, _NEW)
    with model_writer(path) as writer:
        writer.save(train_condition_model(project.path, condition_id=_NEW))

    _open(qtbot, shell, project.path)
    assert set(shell.model_sessions) == {old, _NEW}
    _select(shell, rows[kept][0])
    assert shell.load_model_file(path)
    session = shell.model_sessions[_NEW]
    _select(shell, rows[open_movie][0])
    assert old in shell.ranker_panel.condition_model_text
    order, scores = shell.list_store_rows, _scores(shell)

    _correct(shell, old)

    assert f"Model loaded from {path}" in shell.ranker_panel.condition_model_text
    assert shell.model_sessions == {_NEW: session} and session.owner
    after, now = shell.list_store_rows, _scores(shell)
    own = [r for r in order if r in rows[open_movie]]
    assert [r for r in after if r in rows[open_movie]] == own
    assert [now[r] for r in own] == [scores[r] for r in own]
    by_model = model_scores(session.model, shell._presort_read)
    assert {r: now[r] for r in rows[moved]} == {r: by_model[r] for r in rows[moved]}
    listed = [now[r] for r in after if r in rows[moved]]
    assert listed == sorted(listed, reverse=True)
    assert any(now[r] != scores[r] for r in rows[moved])
    assert shell.molecule_list.currentRow() == shell._list_row(rows[open_movie][0])


# --- 3. a retrain that runs during the correction -----------------------------------------


@pytest.mark.parametrize("in_window", [True, False], ids=["window-open", "window-closed"])
def test_a_retrain_of_a_corrected_condition_is_not_saved(
    qtbot, shell, tmp_path, monkeypatch, in_window
) -> None:
    from tether.project import condition_model

    project, _ = ranked_store(tmp_path)
    (old,) = set(_column(project.path, "condition_id"))
    _open(qtbot, shell, project.path)
    _select(shell, 0)
    path = shell.model_sessions[old].path
    release = threading.Event()
    real = condition_model.fit_condition_training

    def held(*args, **kwargs):
        release.wait(20)
        return real(*args, **kwargs)

    monkeypatch.setattr(condition_model, "fit_condition_training", held)
    assert shell.retrain_model(), shell.ranker_panel.offer_text

    def act(dialog):
        result = dialog.apply_correction(old, _CORRECTED)
        if in_window:
            release.set()
            _idle(qtbot, shell)
        return result

    try:
        assert _in_conditions_window(shell, act) is not None
    finally:
        release.set()
    _idle(qtbot, shell)

    assert "was not saved: the project has no molecule" in shell.ranker_panel.offer_text
    assert not Path(path).exists()
    assert set(shell.model_sessions) == {_NEW}
    _retrain(qtbot, shell)


def test_a_correction_during_the_first_sort_renews_the_offer(
    qtbot, shell, tmp_path, monkeypatch
) -> None:
    from tether.services import ranking

    project, _ = ranked_store(tmp_path)
    (old,) = set(_column(project.path, "condition_id"))
    movies = _column(project.path, "movie_id")
    release = threading.Event()
    real = ranking.fit_presort

    def held(read):
        release.wait(20)
        return real(read)

    monkeypatch.setattr(ranking, "fit_presort", held)
    try:
        assert shell.load_project(project.path) is not None
        _select(shell, 0)
        _select(shell, movies.index(movies[-1]))  # the next movie, while the list is ranked
        assert "the ranker is busy" in shell.ranker_panel.offer_text
        _correct(shell, old)
    finally:
        release.set()
    _idle(qtbot, shell)

    offer = shell.ranker_panel.offer_text
    assert f"retrain the model of condition {_NEW}" in offer and "busy" not in offer
    assert shell.ranker_panel.button("retrain").isEnabled()
    assert all(score is not None for score in shell.molecule_view.scores)
    _retrain(qtbot, shell)


# --- a locked project ---------------------------------------------------------------------


def _locked(path):
    """Hold the lock of ``path`` as another user's session that was active 10 minutes ago."""
    from tether.project import lock

    kim = lock.LockIdentity(host="lab-2", user="kim", pid=1)
    return lock.acquire(path, identity=kim, now=_ago(minutes=10))


def _ago(**ago: float) -> dt.datetime:
    return dt.datetime.now(dt.UTC) - dt.timedelta(**ago)


def _assert_dock_gives(shell, reason: str) -> None:
    panel = shell.ranker_panel
    assert shell.read_only_banner.text() == f"Read-only project: {reason}"
    assert panel.condition_model_text.splitlines()[-1] == f"Retrain unavailable: {reason}."
    assert panel.offer_text.endswith(f"etrain unavailable: {reason}.")
    for key in ("retrain", "seed"):
        assert not panel.button(key).isEnabled()
        assert panel.button(key).toolTip() == f"Not available: {reason}"
    assert panel.button("load").isEnabled() and panel.button("finish").isEnabled()


def test_the_dock_gives_the_reason_of_the_banner_of_a_locked_project(
    qtbot, shell, tmp_path
) -> None:
    from tether.project import lock

    project, _ = ranked_store(tmp_path)
    held = _locked(project.path)
    try:
        _open(qtbot, shell, project.path)
        _select(shell, 0)
        assert shell.finish_movie()  # the line that offers a retrain gives the reason too
        reasons = [shell.read_only_reason]
        _assert_dock_gives(shell, reasons[-1])
        # A newer time, then a holder that is idle past the timeout.
        for now in (_ago(minutes=5), _ago(hours=1)):
            held = lock.refresh(project.path, held, now=now)
            shell._recheck_lock_recovery()
            reasons.append(shell.read_only_reason)
            _assert_dock_gives(shell, reasons[-1])
    finally:
        assert lock.release(project.path, held)
    said = shell.status_message
    shell._recheck_lock_recovery()
    reasons.append(shell.read_only_reason)
    _assert_dock_gives(shell, reasons[-1])
    assert len(set(reasons)) == 4, reasons
    assert "Take over… is available" in reasons[2]
    assert reasons[3] == "the lock was released; open the project again to write"
    assert shell.status_message == said  # a check in the background says nothing new


def test_a_condition_with_its_own_reason_keeps_it_when_the_lock_changes(
    qtbot, shell, tmp_path
) -> None:
    from tether.project import lock

    project, _ = ranked_store(tmp_path)
    held = _locked(project.path)
    try:
        _open(qtbot, shell, project.path)
        _select(shell, 0)
        (session,) = shell.model_sessions.values()
        session.unavailable = "the model is locked by ana@lab-3"
        shell._show_condition_model(shell.molecule_list.currentRow())
        text = shell.ranker_panel.condition_model_text
        assert text.endswith("Retrain unavailable: the model is locked by ana@lab-3.")
        before = shell.read_only_reason

        held = lock.refresh(project.path, held, now=_ago(minutes=5))
        shell._recheck_lock_recovery()

        assert shell.read_only_reason != before
        assert shell.ranker_panel.condition_model_text == text
        # The project's lock comes first in the tooltip, and it is the banner's reason.
        tip = shell.ranker_panel.button("retrain").toolTip()
        assert tip == f"Not available: {shell.read_only_reason}"
    finally:
        assert lock.release(project.path, held)


# --- 4. no correction ---------------------------------------------------------------------


def test_a_window_with_no_correction_changes_no_session(qtbot, shell, tmp_path) -> None:
    project, _ = ranked_store(tmp_path)
    _open(qtbot, shell, project.path)
    before, read = shell.model_sessions, shell._presort_read
    _in_conditions_window(shell, lambda dialog: dialog.materialize() or True)
    assert shell.model_sessions == before
    assert shell._presort_read is read
    assert shell.status_message == "Conditions validation closed"


# --- 5. the offer to retrain (#2379) ------------------------------------------------------


def _assert_offer(shell, line: str, since: int) -> list[str]:
    """The dock shows ``line``, and the status line gave it; return the messages since then."""
    said = [message.text for message in shell.messages.history[since:]]
    assert shell.ranker_panel.offer_text == line
    assert f"Ranker: {line}" in said
    assert not any("is finished" in text for text in said)
    return said


def test_the_offer_never_says_that_the_movie_is_finished(
    qtbot, shell, tmp_path, monkeypatch
) -> None:
    project, _ = ranked_store(tmp_path, labeled=0)  # every molecule is undecided
    (condition,) = set(_column(project.path, "condition_id"))
    movies = _column(project.path, "movie_id")
    second = movies.index("mov-2")
    offer = f"Movie {{}}: retrain the model of condition {condition} on the labels so far?"
    _open(qtbot, shell, project.path)
    _select(shell, 0)

    since = len(shell.messages.history)
    _select(shell, second)  # a step to another movie
    _assert_offer(shell, offer.format("mov-1"), since)

    since = len(shell.messages.history)
    assert shell.finish_movie()
    _assert_offer(shell, offer.format("mov-2"), since)

    monkeypatch.setattr(shell, "ask_undecided", lambda name, n: "keep")
    since = len(shell.messages.history)
    assert shell.finish_curation(), shell.status_message
    said = _assert_offer(shell, offer.format("mov-2"), since)
    assert any(text.startswith("Curation of mov-2 finished by ") for text in said)

    monkeypatch.setattr(shell, "_model_write_blocked", lambda: "Idealize in progress")
    since = len(shell.messages.history)
    _select(shell, 0)
    _assert_offer(shell, "Movie mov-2: retrain unavailable: Idealize in progress.", since)


@pytest.mark.parametrize(
    ("lost", "reason"),
    [
        ("condition", "the movie has no condition"),
        ("models", "the model of its condition cannot be read"),
    ],
)
def test_the_offer_of_a_movie_with_no_model_to_retrain_says_why(
    qtbot, shell, tmp_path, monkeypatch, lost, reason
) -> None:
    import h5py

    from tether.services import ranking

    project, _ = ranked_store(tmp_path)
    movies = _column(project.path, "movie_id")
    if lost == "condition":
        with h5py.File(project.path, "r+") as f:
            table = f["molecules"]["table"]
            data = table[:]
            data["condition_id"] = b""
            table[:] = data
    else:

        def unreadable(*args, **kwargs):
            raise OSError("no such device")

        monkeypatch.setattr(ranking, "open_model_sessions", unreadable)
    _open(qtbot, shell, project.path)
    _select(shell, 0)
    since = len(shell.messages.history)
    _select(shell, movies.index("mov-2"))
    _assert_offer(shell, f"Movie mov-1: retrain unavailable: {reason}.", since)


# --- 6. the model that a threshold reject names (#1920) ------------------------------------


def _undecided(shell, movie: str) -> list[tuple[float, str]]:
    """The score and the key of each undecided molecule of ``movie`` with a score, in order."""
    scores = shell._presort_fit.score_by_row
    return sorted(
        (scores[s.row], s.molecule_key)
        for s in shell.molecule_view.states
        if s.movie_id == movie and s.curation == "undecided" and s.row in scores
    )


def _reject_lowest(shell, monkeypatch, movie: str) -> set[str]:
    """Threshold-reject the molecules of ``movie`` at its lowest score; return their notes."""
    from tether.project.labels import read_reject_log

    monkeypatch.setattr(shell, "_confirm_threshold_reject", lambda *_args: True)
    before = len(read_reject_log(shell._project_path))
    lowest = _undecided(shell, movie)[0][0]
    n = shell.threshold_reject(lowest + 1e-9, movie_id=movie)
    assert n >= 1, shell.status_message
    new = read_reject_log(shell._project_path)[before:]
    assert len(new) == n
    return {v.decode() if isinstance(v, bytes) else str(v) for v in new["note"]}


def _names_model(notes: set[str], model) -> bool:
    from tether.ml.persistence import model_version

    (note,) = notes
    return f"condition {model.condition_id}" in note and model_version(model) in note


def test_a_threshold_reject_names_the_model_that_scored_the_molecule(
    qtbot, shell, tmp_path, monkeypatch
) -> None:
    from tether.project.labels import read_reject_log

    project, _ = ranked_store(tmp_path)
    (cid,) = set(_column(project.path, "condition_id"))
    movies = _column(project.path, "movie_id")
    first, second = dict.fromkeys(movies)
    _open(qtbot, shell, project.path)
    _select(shell, movies.index(first))
    _retrain(qtbot, shell)
    model_1 = shell.model_sessions[cid].model

    # The open movie keeps the scores of the fit made when the project opened.
    (note,) = _reject_lowest(shell, monkeypatch, first)
    assert note.startswith("ranker fitted when the project opened, on 12 labels")

    # The next movie has the scores of the retrained model, and keeps them through a retrain.
    _select(shell, movies.index(second))
    _retrain(qtbot, shell)
    model_2 = shell.model_sessions[cid].model
    assert model_2 is not model_1
    assert _names_model(_reject_lowest(shell, monkeypatch, second), model_1)
    assert _names_model(_reject_lowest(shell, monkeypatch, first), model_2)

    # An undo and a redo write the same model again.
    assert shell.undo() and shell.redo(), shell.status_message
    log = read_reject_log(project.path)
    assert log[-1]["reason"] == b"threshold"
    last = log[-1]["note"]
    assert _names_model({last.decode() if isinstance(last, bytes) else str(last)}, model_2)

    # Opened again, the project is sorted by the model from the start, the open movie too.
    assert shell.undo(), shell.status_message
    _open(qtbot, shell, project.path)
    _select(shell, movies.index(first))
    assert _names_model(_reject_lowest(shell, monkeypatch, first), model_2)


# --- 7. Threshold-reject turns on with the first scores (#1920) ----------------------------


def _threshold_controls(shell) -> set[bool]:
    return {shell.threshold_reject_button.isEnabled(), shell._act_threshold_reject.isEnabled()}


def _model_file(tmp_path) -> Path:
    """The model file of the stores' condition, trained in another project folder."""
    from tether.project.condition_model import train_condition_model
    from tether.project.model_artifact import model_writer

    folder = tmp_path / "other"
    folder.mkdir()
    other, _ = ranked_store(folder)
    (cid,) = set(_column(other.path, "condition_id"))
    path = folder / "chosen.tethermodel"
    with model_writer(path) as writer:
        writer.save(train_condition_model(other.path, condition_id=cid))
    return path


@pytest.mark.parametrize("how", ["load", "retrain"])
def test_threshold_reject_turns_on_with_the_first_scores(
    qtbot, shell, tmp_path, monkeypatch, how
) -> None:
    project, keys = ranked_store(tmp_path, one_class=True)  # too few labels to fit at open
    (cid,) = set(_column(project.path, "condition_id"))
    movies = _column(project.path, "movie_id")
    second = movies[-1]
    path = _model_file(tmp_path)
    _open(qtbot, shell, project.path)
    assert shell._presort_fit is None and _threshold_controls(shell) == {False}
    _select(shell, 0)
    if how == "load":
        assert shell.load_model_file(path), shell.status_message
    else:
        shell._curation_project.reject(keys[9])
        _retrain(qtbot, shell)

    assert _threshold_controls(shell) == {True}
    assert not _undecided(shell, movies[0])  # the open movie waits for its scores
    model = shell.model_sessions[cid].model
    assert _names_model(_reject_lowest(shell, monkeypatch, second), model)


def test_threshold_reject_stays_off_when_a_load_gives_no_score(qtbot, shell, tmp_path) -> None:
    project, _ = ranked_store(tmp_path, movies=1, one_class=True)
    path = _model_file(tmp_path)
    _open(qtbot, shell, project.path)
    _select(shell, 0)
    assert shell.load_model_file(path), shell.status_message
    # The only movie is the open one, which gets no score from the load.
    assert _threshold_controls(shell) == {False}
    assert "no scores for this list" in shell.threshold_reject_button.toolTip()
    assert shell.show_threshold_reject() is None and shell.threshold_reject(1.0) == 0


# --- 8. the first text of the dock (#2440) -------------------------------------------------


def _new_model(qtbot, shell, how: str, path: Path) -> None:
    """Load the model file at ``path``, or retrain; the status bar ends on the result."""
    since = len(shell.messages.history)
    if how == "load":
        assert shell.load_model_file(path), shell.status_message
        assert f"the model of condition {_loaded(shell)} is {path}" in shell.status_message
    else:
        _retrain(qtbot, shell)
        assert shell.status_message == f"Ranker: {shell.ranker_panel.offer_text}"
    text = shell.ranker_panel.model_text
    assert not any(text in message.text for message in shell.messages.history[since:])


_SORTED = "The next movies are sorted by it; the movie that is open keeps its order."
_NO_SCORE = "It has given no trace a score yet; the movie that is open keeps its order."


def _loaded(shell) -> str:
    (cid,) = [cid for cid, s in shell.model_sessions.items() if s.model is not None]
    return cid


@pytest.mark.parametrize("how", ["load", "retrain"])
def test_the_first_scores_replace_no_model_loaded(qtbot, shell, tmp_path, how) -> None:
    project, keys = ranked_store(tmp_path, one_class=True)  # too few labels to fit at open
    movies = _column(project.path, "movie_id")
    first, second = dict.fromkeys(movies)
    path = _model_file(tmp_path)
    _open(qtbot, shell, project.path)
    assert shell.ranker_panel.model_text.startswith("No model loaded")
    _select(shell, 0)
    if how == "retrain":
        shell._curation_project.reject(keys[9])

    _new_model(qtbot, shell, how, path)

    text = shell.ranker_panel.model_text
    assert text == (
        f"Pre-sorted by the model of condition {_loaded(shell)}. Movie {first} was open, so it "
        "keeps its earlier order. In each movie with scores, the traces are in the ranker's "
        "order, best first, for this pass."
    )
    assert _SORTED in shell.status_message and shell.file_order_box.isEnabled()

    # The text stays true in the next movie. The same model, loaded there, sorts the first one.
    _select(shell, movies.index(second))
    assert shell.ranker_panel.model_text == text
    assert shell.load_model_file(_loaded_path(shell)), shell.status_message
    assert "keeps its earlier order" not in shell.ranker_panel.model_text


def _loaded_path(shell) -> Path:
    return Path(shell.model_sessions[_loaded(shell)].path)


@pytest.mark.parametrize("how", ["load", "retrain"])
def test_a_new_model_beside_the_fit_at_opening_names_both(qtbot, shell, tmp_path, how) -> None:
    project, _ = ranked_store(tmp_path)
    movies = _column(project.path, "movie_id")
    first, second = dict.fromkeys(movies)
    path = _model_file(tmp_path)
    _open(qtbot, shell, project.path)
    fitted = "Model fitted on the 12 labeled molecules of this project (6 accepted) when it opened"
    assert shell.ranker_panel.model_text.startswith(f"{fitted}. Each movie's traces")
    _select(shell, 0)

    _new_model(qtbot, shell, how, path)

    model = f"Pre-sorted by the model of condition {_loaded(shell)}"
    kept = "Movie {} was open, so it keeps its earlier order."
    order = "Each movie's traces are in the ranker's order, best first, for this pass."
    text = shell.ranker_panel.model_text
    assert text == f"{model}. {fitted} scores the other molecules. {kept.format(first)} {order}"

    # A retrain in the next movie sorts the first one by the new model. The next movie keeps the
    # scores of the model before it, so no score of the fit is left.
    _select(shell, movies.index(second))
    _retrain(qtbot, shell)
    none = f"{fitted} gives no score now."
    text = shell.ranker_panel.model_text
    assert text == f"{model} and an earlier model. {none} {kept.format(second)} {order}"

    # Opened again, the project names both sources, and the model scores each molecule.
    _open(qtbot, shell, project.path)
    assert shell.ranker_panel.model_text == f"{model}. {none} {order}"


def test_the_first_text_follows_the_file_order_box(qtbot, shell, tmp_path) -> None:
    project, _ = ranked_store(tmp_path)
    path = _model_file(tmp_path)
    _open(qtbot, shell, project.path)
    _select(shell, 0)
    shell.file_order_box.setChecked(True)
    assert shell.ranker_panel.model_text.endswith("The list is in file order.")
    assert shell.load_model_file(path), shell.status_message
    assert shell.ranker_panel.model_text.endswith("The list is in file order.")

    shell.file_order_box.setChecked(False)
    text = shell.ranker_panel.model_text
    assert "file order" not in text and text.endswith("best first, for this pass."), text
    assert "in the ranker's order again" in shell.status_message


def test_a_load_that_gives_no_score_claims_no_sort(qtbot, shell, tmp_path) -> None:
    project, keys = ranked_store(tmp_path, movies=1, one_class=True)
    (movie,) = set(_column(project.path, "movie_id"))
    path = _model_file(tmp_path)
    _open(qtbot, shell, project.path)
    _select(shell, 0)

    _new_model(qtbot, shell, "load", path)

    # The only movie is the open one, which gets no score from the load.
    cid = _loaded(shell)
    none = f"The model of condition {cid} that is loaded now gave no score."
    kept = f"Movie {movie} was open, so it keeps its earlier order."
    text = shell.ranker_panel.model_text
    assert text == f"{none} {kept} The list is in file order."

    # Opened again, the model sorts the movie. The scores then stay through a retrain.
    _open(qtbot, shell, project.path)
    assert shell.ranker_panel.model_text.startswith(f"Pre-sorted by the model of condition {cid}.")
    _select(shell, 0)
    shell._curation_project.reject(keys[9])
    _new_model(qtbot, shell, "retrain", path)
    text = shell.ranker_panel.model_text
    assert text.startswith(f"Pre-sorted by an earlier model. {none} {kept}")
    assert _NO_SCORE in shell.status_message and _SORTED not in shell.status_message
    assert shell.file_order_box.isEnabled()  # the earlier scores still sort the list


def _refuse_changed_file(shell, path: Path) -> None:
    """Replace the model file by another version, and have a retrain refused for it (#2386)."""
    path.write_bytes(b"the version of another session")
    assert shell.finish_movie(), shell.status_message
    assert not shell.retrain_model()
    assert "changed after it was loaded" in shell.ranker_panel.condition_model_text


@pytest.mark.parametrize("how", ["load", "retrain"])
def test_the_scores_of_a_dropped_model_are_named(qtbot, shell, tmp_path, how) -> None:
    """The file changed, a retrain was refused, and the file is deleted (#2455)."""
    from tether.services.ranking import model_scores
    from tether.services.ranking_reject import model_identity

    project, _ = ranked_store(tmp_path)
    movies = _column(project.path, "movie_id")
    first, second = dict.fromkeys(movies)
    path = _model_file(tmp_path)
    chosen = path.read_bytes()
    _open(qtbot, shell, project.path)
    _select(shell, movies.index(first))
    assert shell.load_model_file(path), shell.status_message
    cid = _loaded(shell)
    _select(shell, movies.index(second))  # each of its scores is of the loaded model
    _refuse_changed_file(shell, path)
    loaded = f"the model of condition {cid}."
    assert loaded in shell.ranker_panel.model_text  # the file is there: the model is in use
    order, scores = shell.list_store_rows, _scores(shell)
    badges = shell.recommended_store_rows
    assert badges

    path.unlink()
    _select(shell, movies.index(second) + 1)

    assert shell.model_sessions[cid].model is None
    assert "No model loaded" in shell.ranker_panel.condition_model_text
    gone = f"a model that is no longer loaded (scores of condition {cid})"
    text = shell.ranker_panel.model_text
    assert text.startswith(f"Pre-sorted by {gone}. Model fitted on the 12"), text
    assert loaded not in text
    assert shell.list_store_rows == order and _scores(shell) == scores
    assert shell.recommended_store_rows == badges

    # The next model gives new scores, and the dock names it. A retrain makes a first model.
    _select(shell, movies.index(first))
    if how == "load":
        path.write_bytes(chosen)
    _new_model(qtbot, shell, how, path)
    text = shell.ranker_panel.model_text
    assert text.startswith(f"Pre-sorted by {loaded[:-1]}") and "no longer loaded" not in text, text
    row = movies.index(second)
    model = shell.model_sessions[cid].model
    assert _scores(shell)[row] == model_scores(model, shell._presort_read)[row]
    assert _names_model({model_identity(shell._presort_fit, row)}, model)


def test_the_dock_names_the_dropped_model_beside_a_loaded_one(qtbot, shell, tmp_path) -> None:
    """Only the condition whose file is gone is named as having no model loaded (#2455)."""
    project, one, other = _two_conditions(tmp_path)
    movies = _column(project.path, "movie_id")
    _open(qtbot, shell, project.path)
    for cid in (one, other):
        _select(shell, _column(project.path, "condition_id").index(cid))
        assert shell.finish_movie(), shell.status_message  # Retrain model is for this movie now
        _retrain(qtbot, shell)
    _open(qtbot, shell, project.path)  # each model scores its movie from the start
    _select(shell, movies.index("mov-2"))
    path = Path(shell.model_sessions[other].path)
    _refuse_changed_file(shell, path)
    both = f"Pre-sorted by the model of condition {one}, {other}."
    assert shell.ranker_panel.model_text.startswith(both), shell.ranker_panel.model_text
    path.unlink()
    _select(shell, movies.index("mov-2") + 1)
    assert shell.ranker_panel.model_text.startswith(
        f"Pre-sorted by the model of condition {one} and a model that is no longer loaded "
        f"(scores of condition {other})."
    ), shell.ranker_panel.model_text
    shell.file_order_box.setChecked(True)  # the other user of this text says it too
    assert "no longer loaded" in shell.ranker_panel.model_text


def _order_controls(shell) -> tuple[object, ...]:
    """What the window says about the order of the list and about the recommended rows."""
    box, action = shell.file_order_box, shell._act_go_recommended
    return (
        (box.isEnabled(), box.toolTip()),
        (action.isEnabled(), action.toolTip()),
        shell.molecule_view.order_text(),
    )


@pytest.mark.parametrize("how", ["load", "retrain"])
def test_a_model_that_gives_no_score_leaves_the_order_controls_off(
    qtbot, shell, tmp_path, how
) -> None:
    project, keys = ranked_store(tmp_path, movies=1, one_class=True)
    path = _model_file(tmp_path)
    _open(qtbot, shell, project.path)
    _select(shell, 0)
    before = _order_controls(shell)
    assert before[2] == "in file order" and not shell.file_order_box.isEnabled()
    if how == "retrain":
        shell._curation_project.reject(keys[9])

    _new_model(qtbot, shell, how, path)

    # The only movie is the open one, so the model gave no trace a score.
    assert _NO_SCORE in shell.status_message and _SORTED not in shell.status_message
    assert _order_controls(shell) == before
    assert shell.select_next_recommended() is None
    assert "no ranker model has scored this list" in shell.status_message


# --- 9. the controls follow the other writers and the lock (#1897) --------------------------


def _assert_model_buttons(shell, reason: str | None, *keys: str) -> None:
    """Each button of ``keys`` is on (``None``), or off with ``reason``."""
    for key in keys or ("load", "retrain", "seed"):
        button = shell.ranker_panel.button(key)
        assert button.isEnabled() is (reason is None), (key, button.toolTip())
        if reason is not None:
            assert button.toolTip() == f"Not available: {reason}"


def test_the_buttons_and_the_offer_follow_a_background_task(qtbot, shell, tmp_path) -> None:
    project, _ = ranked_store(tmp_path)
    _open(qtbot, shell, project.path)
    _select(shell, 0)
    assert shell.finish_movie()
    offer = shell.ranker_panel.offer_text
    assert offer.endswith("on the labels so far?")
    _assert_model_buttons(shell, None)
    release = threading.Event()
    try:
        # As every task of the window does: the controls are synchronized at its start and end.
        shell._tasks.start(
            lambda: release.wait(20), on_finished=lambda _: shell._sync_project_write_controls()
        )
        shell._sync_project_write_controls()
        reason = shell._model_write_blocked()
        assert reason is not None
        _assert_model_buttons(shell, reason)
        assert shell.ranker_panel.offer_text.endswith(f"retrain unavailable: {reason}.")
    finally:
        release.set()
    qtbot.waitUntil(lambda: not shell._tasks.busy, timeout=20000)
    _assert_model_buttons(shell, None)
    assert shell.ranker_panel.offer_text == offer


def test_the_buttons_follow_a_link_again(qtbot, shell, tmp_path, monkeypatch) -> None:
    from tether.gui import import_page
    from tether.services.base import RequestRefused

    project, _ = ranked_store(tmp_path)
    _open(qtbot, shell, project.path)
    _select(shell, 0)
    release = threading.Event()

    def held(*_args, **_kwargs):
        release.wait(20)
        raise RequestRefused("the checksum differs")

    monkeypatch.setattr(import_page.mi, "relink_source", held)
    retrain = shell.ranker_panel.button("retrain")
    try:
        assert shell.import_page.relink("movie:mov-1", tmp_path / "moved.tif")
        qtbot.waitUntil(lambda: not retrain.isEnabled(), timeout=5000)
        _assert_model_buttons(
            shell, "a source of the project is being linked again; wait for it to finish"
        )
    finally:
        release.set()
    qtbot.waitUntil(retrain.isEnabled, timeout=20000)
    _assert_model_buttons(shell, None)


def test_the_dock_gives_the_reason_of_a_lost_lock(qtbot, shell, tmp_path) -> None:
    from tether.project import lock

    project, _ = ranked_store(tmp_path)
    _open(qtbot, shell, project.path)
    _select(shell, 0)
    assert shell.finish_movie()
    kim = lock.LockIdentity(host="lab-2", user="kim", pid=1)
    taken, _ = lock.steal_lock(project.path, identity=kim)
    try:
        shell._refresh_project_lock()  # the timer's slot
        assert shell.read_only_reason.startswith("session lock lost")
        _assert_dock_gives(shell, shell.read_only_reason)
    finally:
        assert lock.release(project.path, taken)


def test_the_dock_says_that_a_models_lock_is_lost(qtbot, shell, tmp_path) -> None:
    from tether.project import lock

    project, _ = ranked_store(tmp_path)
    _open(qtbot, shell, project.path)
    _select(shell, 0)
    _retrain(qtbot, shell)
    (session,) = shell.model_sessions.values()
    kim = lock.LockIdentity(host="lab-2", user="kim", pid=1)
    taken, _ = lock.steal_lock(session.path, identity=kim)
    try:
        shell._refresh_project_lock()
        assert "lock was lost" in session.unavailable
        _assert_model_buttons(shell, session.unavailable, "retrain")
        assert session.unavailable in shell.ranker_panel.condition_model_text
    finally:
        assert lock.release(session.path, taken)


def test_the_buttons_come_back_after_a_first_sort_that_failed(
    qtbot, shell, tmp_path, monkeypatch
) -> None:
    from tether.services import ranking

    project, _ = ranked_store(tmp_path)
    release = threading.Event()

    def held(_read):
        release.wait(20)
        raise ValueError("no fit")

    monkeypatch.setattr(ranking, "fit_presort", held)
    try:
        assert shell.load_project(project.path) is not None
        _assert_model_buttons(shell, "the ranker is busy")
    finally:
        release.set()
    _idle(qtbot, shell)
    assert "the fit failed" in shell.ranker_panel.model_text
    _assert_model_buttons(shell, None)


# --- 10. and 11. the target of a retrain, and an offer during it (#1897) ----------------------


def _two_conditions(tmp_path):
    """A store whose second movie is of another condition: ``(project, first, second)``."""
    import h5py

    from tether.project.conditions import register_condition

    project, _ = ranked_store(tmp_path)
    register_condition(project.path, _CORRECTED)
    second = [movie == "mov-2" for movie in _column(project.path, "movie_id")]
    with h5py.File(project.path, "r+") as f:
        table = f["molecules"]["table"]
        data = table[:]
        first = data["condition_id"][0].decode()
        data["condition_id"][second] = _NEW
        table[:] = data
    return project, first, _NEW


def _hold_fit(monkeypatch) -> threading.Event:
    """Hold each fit of a condition's model until the returned event is set."""
    from tether.project import condition_model

    release = threading.Event()
    real = condition_model.fit_condition_training

    def held(*args, **kwargs):
        release.wait(20)
        return real(*args, **kwargs)

    monkeypatch.setattr(condition_model, "fit_condition_training", held)
    return release


def test_retrain_has_the_state_of_the_condition_that_it_retrains(qtbot, shell, tmp_path) -> None:
    project, first, second = _two_conditions(tmp_path)
    second_row = _column(project.path, "movie_id").index("mov-2")
    _open(qtbot, shell, project.path)
    _select(shell, 0)
    _select(shell, second_row)  # the first movie ends: the dock offers to retrain its condition
    button = shell.ranker_panel.button("retrain")
    of_first = f"condition {first}, the condition of movie mov-1"

    shell.model_sessions[second].unavailable = "ana@lab-3 holds the model's lock"
    _select(shell, second_row + 1)
    assert second in shell.ranker_panel.condition_model_text
    assert button.isEnabled() and of_first in button.toolTip()
    assert "ana@lab-3" in shell.ranker_panel.button("seed").toolTip()

    shell.model_sessions[second].unavailable = None
    shell.model_sessions[first].unavailable = "kim@lab-2 holds the model's lock"
    _select(shell, second_row)
    assert not button.isEnabled()
    assert button.toolTip() == f"Not available: for {of_first}: kim@lab-2 holds the model's lock"
    assert shell.ranker_panel.button("seed").isEnabled()

    shell.model_sessions[first].unavailable = None
    _select(shell, second_row + 1)
    assert button.isEnabled()
    _retrain(qtbot, shell)
    assert shell.model_sessions[first].model is not None
    assert shell.model_sessions[second].model is None
    # The offer is answered, so the button is for the open movie again.
    assert button.isEnabled() and first not in button.toolTip()


def test_an_offer_during_a_retrain_stands_after_it(qtbot, shell, tmp_path, monkeypatch) -> None:
    project, first, second = _two_conditions(tmp_path)
    second_row = _column(project.path, "movie_id").index("mov-2")
    _open(qtbot, shell, project.path)
    _select(shell, 0)
    release = _hold_fit(monkeypatch)
    try:
        assert shell.retrain_model(), shell.ranker_panel.offer_text
        _select(shell, second_row)
        assert shell.finish_movie()  # the second movie ends while the first one's model fits
        assert "Movie mov-2: retrain unavailable: the ranker is busy." in (
            shell.ranker_panel.offer_text
        )
    finally:
        release.set()
    _idle(qtbot, shell)

    result, offer = shell.ranker_panel.offer_text.splitlines()
    assert f"Model of condition {first} retrained and saved" in result
    assert offer == f"Movie mov-2: retrain the model of condition {second} on the labels so far?"
    assert shell.ranker_panel.button("retrain").isEnabled()
    _retrain(qtbot, shell)
    assert shell.model_sessions[second].model is not None
    assert "Movie " not in shell.ranker_panel.offer_text  # each offer is answered


# --- 12. a refused load (#1897) -------------------------------------------------------------


def test_a_refused_load_keeps_the_model_in_use_and_its_lock(qtbot, shell, tmp_path) -> None:
    project, _ = ranked_store(tmp_path)
    (cid,) = set(_column(project.path, "condition_id"))
    chosen = _model_file(tmp_path)
    _open(qtbot, shell, project.path)
    _select(shell, 0)
    assert shell.load_model_file(chosen)
    session, model = shell.model_sessions[cid], shell.model_sessions[cid].model
    order = shell.list_store_rows
    moved = chosen.rename(tmp_path / "moved.tethermodel")  # the file in use moves meanwhile
    wrong = tmp_path / "wrong.tethermodel"
    wrong.write_bytes(b"not a model")

    assert not shell.load_model_file(wrong)
    assert "Load model refused" in shell.status_message
    assert not shell.load_model_file(tmp_path / "none.tethermodel")
    assert "no model file" in shell.status_message
    assert shell.model_sessions[cid] is session
    assert session.model is model and session.owner and session.unavailable is None
    assert shell.list_store_rows == order

    moved.rename(chosen)
    _retrain(qtbot, shell)  # the session can still save


def test_the_file_in_use_can_be_loaded_again(qtbot, shell, tmp_path) -> None:
    from tether.ml.persistence import load_model
    from tether.project.model_artifact import artifact_sha256

    project, _ = ranked_store(tmp_path)
    (cid,) = set(_column(project.path, "condition_id"))
    chosen = _model_file(tmp_path)
    _open(qtbot, shell, project.path)
    _select(shell, 0)
    assert shell.load_model_file(chosen)
    chosen.write_bytes(b"not a model")  # another program wrote to it
    held = shell.model_sessions[cid]
    assert not shell.load_model_file(chosen)
    assert shell.model_sessions[cid] is held and held.owner

    folder = tmp_path / "newer"
    folder.mkdir()
    chosen.write_bytes(_model_file(folder).read_bytes())
    order = shell.list_store_rows
    assert shell.load_model_file(chosen), shell.status_message
    session = shell.model_sessions[cid]
    assert session is not held and session.owner and not held.owner
    assert session.sha256 == artifact_sha256(chosen)
    movie = _column(project.path, "movie_id")
    assert [r for r in shell.list_store_rows if movie[r] == movie[0]] == [
        r for r in order if movie[r] == movie[0]
    ]
    _retrain(qtbot, shell)
    assert load_model(chosen).n_retrains == 1


# --- 13. a takeover during the fit (#1897) ---------------------------------------------------


def test_a_takeover_during_the_fit_refuses_the_save(qtbot, shell, tmp_path, monkeypatch) -> None:
    from tether.project import lock
    from tether.project.model_artifact import read_model_reference

    project, _ = ranked_store(tmp_path)
    (cid,) = set(_column(project.path, "condition_id"))
    _open(qtbot, shell, project.path)
    _select(shell, 0)
    path, order = shell.model_sessions[cid].path, shell.list_store_rows
    release = _hold_fit(monkeypatch)
    try:
        assert shell.retrain_model(), shell.ranker_panel.offer_text
        kim = lock.LockIdentity(host="lab-2", user="kim", pid=1)
        taken, _ = lock.steal_lock(project.path, identity=kim)
        assert lock.release(project.path, taken)  # the other writer has left again
    finally:
        release.set()
    _idle(qtbot, shell)

    assert "was not saved" in shell.ranker_panel.offer_text
    assert not path.exists() and read_model_reference(project.path, cid) is None
    assert shell.read_only_reason.startswith("session lock lost")
    assert shell.list_store_rows == order


# --- 14. a lock that cannot be released (#1897) ----------------------------------------------


def test_a_model_lock_that_cannot_be_released_is_tried_again(
    qtbot, shell, tmp_path, monkeypatch
) -> None:
    from tether.project import lock

    project, _ = ranked_store(tmp_path)
    _open(qtbot, shell, project.path)
    _select(shell, 0)
    _retrain(qtbot, shell)
    (session,) = shell.model_sessions.values()
    away = {"on": True}
    real = lock.release

    def release(path, info):
        if away["on"] and Path(path) == session.path:
            raise OSError("the share is away")
        return real(path, info)

    monkeypatch.setattr(lock, "release", release)
    try:
        shell.close()
        assert shell.window.isHidden()  # the whole teardown ran
        assert lock.read_lock(project.path) is None
        assert lock.read_lock(session.path) is not None
        assert shell.lock_release_pending
        shell._retry_session_release()  # the timer's slot, while the share is still away
        assert shell.lock_release_pending
    finally:
        away["on"] = False
        shell._retry_session_release()
    assert lock.read_lock(session.path) is None
    assert not shell.lock_release_pending


@pytest.fixture
def share(shell, monkeypatch):
    """Switch the release of each lock off with ``share["away"]``; the retry timer never runs."""
    from tether.project import lock

    state = {"away": False}
    real = lock.release

    def release(path, info):
        if state["away"]:
            raise OSError("the share is away")
        return real(path, info)

    monkeypatch.setattr(lock, "release", release)
    shell._lock_release_timer.setInterval(10**8)
    yield state
    state["away"] = False
    shell._retry_session_release()


def _leave_a_lock(qtbot, shell, tmp_path, share, monkeypatch, how: str) -> tuple[str, Path]:
    """Retrain, then fail to release the lock of that model file; return its condition and path.

    The session that failed is the one in use (``lost``), or one that the load of a copy of the
    model closed (``closed``).
    """
    from tether.project.model_artifact import ModelWriter

    project, _ = ranked_store(tmp_path)
    (cid,) = set(_column(project.path, "condition_id"))
    _open(qtbot, shell, project.path)
    _select(shell, 0)
    _retrain(qtbot, shell)
    path = Path(shell.model_sessions[cid].path)
    share["away"] = True
    if how == "lost":

        def refresh(self):
            raise OSError("the share is away")

        with monkeypatch.context() as lost:
            lost.setattr(ModelWriter, "refresh", refresh)
            shell._refresh_project_lock()
        assert shell.model_sessions[cid].release_pending
    else:
        copy = tmp_path / "copy.tethermodel"
        copy.write_bytes(path.read_bytes())
        assert shell.load_model_file(copy)
    assert shell.lock_release_pending
    return cid, path


@pytest.mark.parametrize("how", ["lost", "closed"])
def test_the_first_load_after_a_failed_release_can_retrain(
    qtbot, shell, tmp_path, share, monkeypatch, how
) -> None:
    from tether.project import lock

    cid, path = _leave_a_lock(qtbot, shell, tmp_path, share, monkeypatch, how)
    share["away"] = False

    assert shell.load_model_file(path)  # before the timer tries the release again
    session = shell.model_sessions[cid]
    assert session.owner and session.unavailable is None
    _assert_model_buttons(shell, None, "retrain")

    shell._retry_session_release()  # the timer's slot: it leaves the new session its lock
    assert not shell.lock_release_pending
    assert session.owner and lock.read_lock(path) is not None
    _retrain(qtbot, shell)


@pytest.mark.parametrize("how", ["lost", "closed"])
def test_a_load_while_the_release_still_fails_names_no_other_session(
    qtbot, shell, tmp_path, share, monkeypatch, how
) -> None:

    cid, path = _leave_a_lock(qtbot, shell, tmp_path, share, monkeypatch, how)

    assert shell.load_model_file(path)
    session = shell.model_sessions[cid]
    assert session.model is not None and not session.owner
    assert "sorted by it" in shell.status_message
    assert session.unavailable.startswith("Tether itself still has the model's lock")
    assert session.unavailable in shell.ranker_panel.condition_model_text
    _assert_model_buttons(shell, session.unavailable, "retrain")

    shell._retry_session_release()  # the timer's slot, while the share is still away
    assert session.unavailable.startswith("Tether itself still has the model's lock")

    model = path.read_bytes()
    path.write_bytes(b"not a model")
    assert not shell.load_model_file(path)
    assert shell.model_sessions[cid] is session  # a refused load changes nothing
    path.write_bytes(model)

    share["away"] = False
    shell._retry_session_release()  # the share is back: the model in use takes the lock
    assert session.owner and session.unavailable is None
    assert "Retrain unavailable" not in shell.ranker_panel.condition_model_text
    _assert_model_buttons(shell, None, "retrain")
    assert not shell.lock_release_pending
    path.write_bytes(b"not a model")
    assert not shell.load_model_file(path)
    assert shell.model_sessions[cid] is session and session.owner
    path.write_bytes(model)
    _retrain(qtbot, shell)


@pytest.mark.parametrize("found_by", ["load", "retry"])
def test_another_session_that_took_the_waiting_lock_is_named(
    qtbot, shell, tmp_path, share, monkeypatch, found_by
) -> None:
    from tether.project import lock

    cid, path = _leave_a_lock(qtbot, shell, tmp_path, share, monkeypatch, "lost")
    assert shell.load_model_file(path)
    waits = shell.model_sessions[cid].unavailable
    kim = lock.LockIdentity(host="lab-2", user="kim", pid=1)
    taken, _ = lock.steal_lock(path, identity=kim)
    try:
        if found_by == "load":
            assert shell.load_model_file(path)
        else:
            shell._retry_session_release()
        session = shell.model_sessions[cid]
        assert waits.startswith("Tether itself still has the model's lock")
        assert session.unavailable.startswith("kim@lab-2 holds the model's lock")
        assert session.unavailable in shell.ranker_panel.condition_model_text
        _assert_model_buttons(shell, session.unavailable, "retrain")
    finally:
        share["away"] = False
        assert lock.release(path, taken)


def _refused_load_leaves_a_lock(qtbot, shell, tmp_path, share, monkeypatch, why: str) -> Path:
    """Retrain, then load another file that is refused while no lock can be released.

    ``why`` is the reason of the refusal. Returns the refused file, whose lock is left.
    """
    from dataclasses import replace

    from tether.project import lock
    from tether.services import ranking

    project, _ = ranked_store(tmp_path)
    (cid,) = set(_column(project.path, "condition_id"))
    _open(qtbot, shell, project.path)
    _select(shell, 0)
    _retrain(qtbot, shell)
    used = shell.model_sessions[cid]
    chosen = tmp_path / "chosen.tethermodel"
    chosen.write_bytes(used.path.read_bytes())
    with monkeypatch.context() as bad:
        if why == "cannot be read":
            chosen.write_bytes(b"not a model")
        elif why == "cannot score this project":

            def model_scores(model, read):
                raise ValueError("other features")

            bad.setattr(ranking, "model_scores", model_scores)
        else:  # the file is replaced after the window looked at its condition (#644)
            from tether.ml.persistence import load_model, save_model
            from tether.project.model_artifact import artifact_sha256

            model = load_model(chosen, expected_sha256=artifact_sha256(chosen))
            save_model(replace(model, condition_id="another"), chosen)
            bad.setattr(shell, "_foreign_model", lambda path, cid: False)
        share["away"] = True
        assert not shell.load_model_file(chosen)
    assert "Load model refused" in shell.status_message and why in shell.status_message
    assert shell.model_sessions[cid] is used  # the model in use stays, with its lock
    assert used.owner and used.unavailable is None
    _assert_model_buttons(shell, None, "retrain")
    assert lock.read_lock(chosen) is not None
    assert shell.lock_release_pending
    return chosen


@pytest.mark.parametrize(
    "why", ["cannot be read", "is the model of condition", "cannot score this project"]
)
def test_the_lock_of_a_refused_load_is_released_later(
    qtbot, shell, tmp_path, share, monkeypatch, why
) -> None:
    from tether.project import lock

    chosen = _refused_load_leaves_a_lock(qtbot, shell, tmp_path, share, monkeypatch, why)
    shell._retry_session_release()  # the timer's slot, while the share is still away
    assert shell.lock_release_pending

    share["away"] = False
    shell._retry_session_release()
    assert lock.read_lock(chosen) is None
    assert not shell.lock_release_pending
    (used,) = shell.model_sessions.values()
    assert used.owner


@pytest.mark.parametrize("then", ["load", "close"])
def test_a_refused_load_keeps_no_lock_from_a_load_or_after_the_window(
    qtbot, shell, tmp_path, share, monkeypatch, then
) -> None:
    from tether.project import lock

    chosen = _refused_load_leaves_a_lock(
        qtbot, shell, tmp_path, share, monkeypatch, "cannot be read"
    )
    (used,) = shell.model_sessions.values()
    share["away"] = False
    if then == "load":  # before the timer tries the release again
        chosen.write_bytes(used.path.read_bytes())
        assert shell.load_model_file(chosen), shell.status_message
        (session,) = shell.model_sessions.values()
        assert session is not used and session.owner and session.unavailable is None
        _assert_model_buttons(shell, None, "retrain")
        shell._retry_session_release()  # it leaves the new session its lock
        assert session.owner and lock.read_lock(chosen) is not None
    else:
        shell.close()
        assert lock.read_lock(chosen) is None and lock.read_lock(used.path) is None
    assert not shell.lock_release_pending


@pytest.mark.parametrize("found_by", ["load", "retry"])
@pytest.mark.parametrize("then", ["taken", "named"])
def test_a_lock_that_cannot_be_taken_after_its_release_is_tried_again(
    qtbot, shell, tmp_path, share, monkeypatch, found_by, then
) -> None:
    from tether.project import lock, model_artifact

    def refused(*args, **kwargs):
        raise OSError("the share is away again")

    cid, path = _leave_a_lock(qtbot, shell, tmp_path, share, monkeypatch, "lost")
    if found_by == "retry":
        assert shell.load_model_file(path)
    share["away"] = False
    with monkeypatch.context() as away:
        away.setattr(model_artifact, "model_writer", refused)
        if found_by == "load":
            assert shell.load_model_file(path)
        for _ in range(2):  # the timer's slot
            shell._retry_session_release()
            session = shell.model_sessions[cid]
            assert lock.read_lock(path) is None and not session.owner
            assert session.unavailable == (
                "the model's lock cannot be taken: the share is away again"
            )
            assert session.unavailable in shell.ranker_panel.condition_model_text
            _assert_model_buttons(shell, session.unavailable, "retrain")
            assert shell.lock_release_pending

    taken = None
    if then == "named":
        kim = lock.LockIdentity(host="lab-2", user="kim", pid=1)
        taken = lock.acquire(path, identity=kim)
    try:
        shell._retry_session_release()
        assert not shell.lock_release_pending
        assert session.owner is (then == "taken")
        if then == "taken":
            assert session.unavailable is None
            _assert_model_buttons(shell, None, "retrain")
        else:
            assert session.unavailable.startswith("kim@lab-2 holds the model's lock")
            assert session.unavailable in shell.ranker_panel.condition_model_text
            _assert_model_buttons(shell, session.unavailable, "retrain")
    finally:
        if taken is not None:
            assert lock.release(path, taken)


def test_a_refused_load_of_the_file_that_the_model_in_use_waits_for(
    qtbot, shell, tmp_path, share, monkeypatch
) -> None:
    from tether.project import lock, model_artifact

    def refused(*args, **kwargs):
        raise OSError("the share is away again")

    cid, path = _leave_a_lock(qtbot, shell, tmp_path, share, monkeypatch, "lost")
    share["away"] = False
    with monkeypatch.context() as away:
        away.setattr(model_artifact, "model_writer", refused)
        assert shell.load_model_file(path)
    session, model = shell.model_sessions[cid], path.read_bytes()
    assert session.take_pending

    path.write_bytes(b"not a model")
    share["away"] = True
    assert not shell.load_model_file(path)  # it took the lock, and cannot release it
    path.write_bytes(model)
    shell._retry_session_release()
    assert shell.model_sessions[cid] is session and not session.owner
    assert "holds the model's lock" not in session.unavailable  # not this window's own name

    share["away"] = False
    shell._retry_session_release()
    assert session.owner and session.unavailable is None
    assert lock.read_lock(path) is not None
    assert not shell.lock_release_pending


def _read_fails_under_the_lock(away, share) -> None:
    """Take the share away as soon as a model file has its new lock, until ``away`` ends."""
    from tether.project import lock, model_artifact

    real = model_artifact.artifact_sha256

    def sha256(path):
        if lock.read_lock(path) is not None:
            share["away"] = True
            raise OSError("the share is away")
        return real(path)

    away.setattr(model_artifact, "artifact_sha256", sha256)


@pytest.mark.parametrize("by", ["open", "load", "retrain"])
def test_a_lock_that_cannot_be_read_under_or_released_is_released_later(
    qtbot, shell, tmp_path, share, monkeypatch, by
) -> None:
    from tether.project import lock

    project, _ = ranked_store(tmp_path)
    (cid,) = set(_column(project.path, "condition_id"))
    _open(qtbot, shell, project.path)
    _select(shell, 0)
    _retrain(qtbot, shell)
    path = Path(shell.model_sessions[cid].path)
    with monkeypatch.context() as away:
        if by == "open":
            _read_fails_under_the_lock(away, share)
            _open(qtbot, shell, project.path)
            _select(shell, 0)
        else:
            shell.model_sessions[cid].close()
            _read_fails_under_the_lock(away, share)
            assert not shell.retrain_model() if by == "retrain" else shell.load_model_file(path)
        session = shell.model_sessions[cid]
        assert share["away"] and session.release_pending and not session.owner
        assert session.model is not None
        for _ in range(2):
            assert lock.read_lock(path) is not None
            assert shell.lock_release_pending
            assert session.unavailable == "the model's lock cannot be taken: the share is away"
            _assert_model_buttons(shell, session.unavailable, "retrain")
            shell._retry_session_release()  # the timer's slot, while the share is still away

    share["away"] = False
    shell._retry_session_release()
    assert session.owner and session.unavailable is None
    assert not shell.lock_release_pending
    _assert_model_buttons(shell, None, "retrain")
    _retrain(qtbot, shell)
    shell.close()
    assert lock.read_lock(path) is None


def test_the_lock_of_a_file_that_the_open_of_a_project_refused_is_released_later(
    qtbot, shell, tmp_path, share, monkeypatch
) -> None:
    from tether.project import lock
    from tether.project.model_artifact import ModelWriter

    project, _ = ranked_store(tmp_path)
    (cid,) = set(_column(project.path, "condition_id"))
    _open(qtbot, shell, project.path)
    _select(shell, 0)
    _retrain(qtbot, shell)
    path = Path(shell.model_sessions[cid].path)

    def load(self):
        share["away"] = True
        raise OSError("the share is away")

    with monkeypatch.context() as away:
        away.setattr(ModelWriter, "load", load)
        _open(qtbot, shell, project.path)
    session = shell.model_sessions[cid]
    assert "cannot be read: the share is away" in session.problem
    assert session.release_pending and lock.read_lock(path) is not None
    assert shell.lock_release_pending
    shell._retry_session_release()  # the timer's slot, while the share is still away
    assert shell.lock_release_pending

    share["away"] = False
    shell._retry_session_release()
    assert lock.read_lock(path) is None
    assert not shell.lock_release_pending
