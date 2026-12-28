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
