# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""The condition's model behind the application's Ranker dock (#640, PRD §7.5, UC3).

Qt-free. The rules under test:

1. ``read_retrain``, ``fit_retrain`` and ``save_retrain`` give the model of the library
   functions for the same labels and seeds, and record it in the project's ``/models``.
2. ``read_retrain`` rewrites the ``/labels`` weights by the decay law before it reads.
3. A retrain with too few labels says how many it needs, and fits nothing.
4. A session that does not hold the model's lock cannot save, and says who holds it.
5. ``model_scores`` scores only the model's condition, and ``combined_fit`` ranks every
   scored row and drops none.
6. ``default_model_path`` names a file beside the project that a file system can hold.
7. A reference names the version that the session loaded, a save is refused when the project's lock
   changed hands since the training rows were read, and a failed release is tried again (#1897).
8. A load of the file that the user chose first releases a lock that this window left on it. When
   that fails again, the reason names no other session (#2529). A refused load gives back a
   session whose release failed, and a take that fails after the release is tried again (#2580).
   The same holds for a lock that was taken and whose first read and release then failed (#2737).
"""

from __future__ import annotations

import pickle
from contextlib import contextmanager
from pathlib import Path

import numpy as np
import pytest

pytest.importorskip("h5py")
pytest.importorskip("sklearn")

from test_services_ranking import ranked_store  # noqa: E402
from tether.services import ranking  # noqa: E402


def _condition(path) -> str:
    from tether.imaging.extract import read_molecules

    value = read_molecules(path)["condition_id"][0]
    return value.decode() if isinstance(value, bytes) else str(value)


def _held(project):
    project.acquire_lock()
    return project


def test_the_three_parts_give_the_library_model(tmp_path) -> None:
    from tether.project.condition_model import train_condition_model
    from tether.project.model_artifact import read_model_reference

    project, _ = ranked_store(tmp_path)
    cid = _condition(project.path)
    session = ranking.ModelSession.open(cid, ranking.default_model_path(project.path, cid))
    try:
        read = ranking.read_retrain(session, _held(project), video_id="mov-1")
        assert read.reason is None and read.parent is None
        model = ranking.fit_retrain(read)
        ranking.save_retrain(session, model, project)
    finally:
        session.close()
        project.release_lock()
    library = train_condition_model(project.path, condition_id=cid, video_id="mov-1")
    assert pickle.dumps(model.ranker, protocol=5) == pickle.dumps(library.ranker, protocol=5)
    reference = read_model_reference(project.path, cid)
    assert reference is not None and reference.is_current()
    assert Path(reference.artifact_path) == session.path


def test_the_read_rewrites_the_label_weights(tmp_path, monkeypatch) -> None:
    from tether.project import weighting

    project, _ = ranked_store(tmp_path)
    cid = _condition(project.path)
    calls = []
    real = weighting.recompute_label_weights
    monkeypatch.setattr(
        weighting, "recompute_label_weights", lambda p, **kw: calls.append(p) or real(p, **kw)
    )
    session = ranking.ModelSession.open(cid, tmp_path / "m.tethermodel")
    try:
        assert ranking.read_retrain(session, _held(project), video_id=None).reason is None
    finally:
        session.close()
        project.release_lock()
    assert calls == [project]


def test_too_few_labels_fit_nothing_and_say_how_many(tmp_path) -> None:
    project, _ = ranked_store(tmp_path, one_class=True)
    cid = _condition(project.path)
    session = ranking.ModelSession.open(cid, tmp_path / "m.tethermodel")
    try:
        read = ranking.read_retrain(session, _held(project), video_id=None)
    finally:
        session.close()
        project.release_lock()
    assert read.training is None
    assert "at least 1 accepted and 1 rejected" in read.reason
    assert "12 accepted and 0 rejected" in read.reason
    with pytest.raises(ValueError, match="at least 1"):
        ranking.fit_retrain(read)
    assert not (tmp_path / "m.tethermodel").exists()


def test_a_session_without_the_lock_cannot_save(tmp_path) -> None:
    from tether.project.condition_model import train_condition_model
    from tether.project.lock import LockIdentity
    from tether.project.model_artifact import artifact_sha256, model_writer

    project, _ = ranked_store(tmp_path)
    cid = _condition(project.path)
    path = tmp_path / "m.tethermodel"
    model = train_condition_model(project.path, condition_id=cid)
    with model_writer(path) as writer:
        writer.save(model)
    saved = artifact_sha256(path)
    with model_writer(path, identity=LockIdentity(host="lab-2", user="other", pid=1)):
        session = ranking.ModelSession.open(cid, path, trust_file=True)
        try:
            assert session.model is not None and not session.owner
            assert "other@lab-2 holds the model's lock" in session.unavailable
            read = ranking.read_retrain(session, _held(project), video_id=None)
            assert "other@lab-2" in read.reason
            with pytest.raises(RuntimeError, match="other@lab-2"):
                ranking.save_retrain(session, model, project)
        finally:
            session.close()
            project.release_lock()
    assert artifact_sha256(path) == saved


def test_a_file_of_another_condition_is_not_used(tmp_path) -> None:
    from tether.project.condition_model import train_condition_model
    from tether.project.model_artifact import model_writer

    project, _ = ranked_store(tmp_path)
    cid = _condition(project.path)
    path = tmp_path / "m.tethermodel"
    with model_writer(path) as writer:
        writer.save(train_condition_model(project.path, condition_id=cid))
    session = ranking.ModelSession.open("another", path, trust_file=True)
    session.close()
    assert session.model is None
    assert "is the model of condition" in session.problem


def test_model_scores_and_the_combined_fit(tmp_path) -> None:
    from tether.project.condition_model import train_condition_model

    project, _ = ranked_store(tmp_path)
    cid = _condition(project.path)
    read = ranking.read_presort(project.path)
    model = train_condition_model(project.path, condition_id=cid)
    scores = ranking.model_scores(model, read)
    assert set(scores) == set(read.features_by_row)
    X = np.asarray([read.features_by_row[r] for r in sorted(scores)])
    np.testing.assert_array_equal([scores[r] for r in sorted(scores)], model.score(X))

    fit = ranking.combined_fit(read, None, scores, dict.fromkeys(scores, "model A"))
    assert sorted(fit.rank_by_row.values()) == list(range(len(scores)))
    best = sorted(scores, key=fit.rank_by_row.__getitem__)
    assert [scores[r] for r in best] == sorted(scores.values(), reverse=True)
    assert fit.model_by_row == dict.fromkeys(scores, "model A")
    # A row keeps the name of its model until another model scores it (#1920).
    again = ranking.combined_fit(read, fit, {0: 0.5}, {0: "model B"})
    assert again.model_by_row == {**fit.model_by_row, 0: "model B"}
    base = ranking.fit_presort(read)
    assert ranking.combined_fit(read, base, {0: 0.5}, {0: "model B"}).model_by_row == {0: "model B"}

    other = ranking.PresortRead(
        feature_names=read.feature_names,
        features_by_row=read.features_by_row,
        row_of_id=read.row_of_id,
        condition_of_row=dict.fromkeys(read.condition_of_row, "another"),
    )
    assert ranking.model_scores(model, other) == {}
    renamed = ranking.PresortRead(feature_names=("x",), features_by_row={0: (1.0,)})
    with pytest.raises(ValueError, match="trained on the features"):
        ranking.model_scores(model, renamed)


@pytest.mark.parametrize(
    ("condition", "name"),
    [
        ("cond-A", "cond-A.tethermodel"),
        ("a/b:c", "a_b_c.tethermodel"),
        ("..", "condition.tethermodel"),
    ],
)
def test_the_default_model_path_is_beside_the_project(tmp_path, condition, name) -> None:
    path = ranking.default_model_path(tmp_path / "p.tether", condition)
    assert path == tmp_path.absolute() / name


# --- 7. the refusals of a session say why --------------------------------------------------


def _saved_model(project, path: Path):
    from tether.project.condition_model import train_condition_model
    from tether.project.model_artifact import model_writer

    with model_writer(path) as writer:
        writer.save(train_condition_model(project.path, condition_id=_condition(project.path)))


def test_a_read_only_session_loads_and_cannot_save(tmp_path) -> None:
    project, _ = ranked_store(tmp_path)
    path = tmp_path / "m.tethermodel"
    _saved_model(project, path)
    session = ranking.ModelSession.open(
        _condition(project.path),
        path,
        writable=False,
        read_only_reason="opened for browsing",
        trust_file=True,
    )
    assert session.model is not None and not session.owner
    assert session.unavailable == "opened for browsing"
    assert "Retrain unavailable: opened for browsing." in session.summary()
    read = ranking.read_retrain(session, project, video_id=None)
    assert read.reason == "opened for browsing"
    with pytest.raises(ValueError, match="no model is loaded"):
        ranking.remember_model(
            ranking.ModelSession("c", tmp_path / "none", writable=False, read_only_reason=None),
            project,
        )


def test_a_lock_that_cannot_be_taken_or_kept_says_why(tmp_path, monkeypatch) -> None:
    from tether.project import lock, model_artifact

    project, _ = ranked_store(tmp_path)
    path = tmp_path / "m.tethermodel"
    _saved_model(project, path)
    cid = _condition(project.path)

    def refused(*args, **kwargs):
        raise OSError("read-only share")

    monkeypatch.setattr(model_artifact, "model_writer", refused)
    session = ranking.ModelSession.open(cid, path, trust_file=True)
    assert "cannot be taken: read-only share" in session.unavailable
    assert session.model is not None  # loaded without the lock
    monkeypatch.undo()

    session = ranking.ModelSession.open(cid, path, trust_file=True)
    try:
        assert session.owner

        def lost(*args, **kwargs):
            raise lock.LockedError(None, path=path)

        monkeypatch.setattr(lock, "refresh", lost)
        session.refresh()
        assert not session.owner and "the model's lock was lost" in session.unavailable
    finally:
        session.close()
    corrupt = lock.LockedError(None, corrupt=True)
    assert ranking._owner_text(corrupt) == "another session holds the model's lock"


@pytest.mark.parametrize(("minutes", "stale"), [(5, False), (45, True)])
def test_the_holder_of_the_model_lock_is_named_with_a_local_time(tmp_path, minutes, stale) -> None:
    """Who holds the lock and when it was last renewed, in this computer's time (#2374)."""
    import datetime as dt

    from tether.project import lock

    # As another time zone writes it, so a time that is not converted shows.
    zone = dt.timezone(dt.timedelta(hours=5, minutes=30))
    renewed = dt.datetime.now(zone) - dt.timedelta(minutes=minutes)
    path = tmp_path / "m.tethermodel"
    kim = lock.LockIdentity(host="lab-2", user="kim", pid=1)
    held = lock.acquire(path, identity=kim, now=renewed)
    try:
        with pytest.raises(lock.LockedError) as refused:
            lock.acquire(path)
    finally:
        assert lock.release(path, held)
    clock = renewed.astimezone().strftime("%Y-%m-%d %H:%M %Z")
    age = ", more than 30 minutes ago" if stale else ""
    assert ranking._owner_text(refused.value) == (
        f"kim@lab-2 holds the model's lock (last renewed {clock}{age}), "
        "and only that session can save the model"
    )


def test_a_lost_model_lock_names_who_took_it_with_a_local_time(tmp_path) -> None:
    """The holder and the time of its last renewal, in this computer's time (#2472)."""
    import datetime as dt

    from tether.project import lock

    project, _ = ranked_store(tmp_path)
    path = tmp_path / "m.tethermodel"
    _saved_model(project, path)
    # As another time zone writes it, so a time that is not converted shows.
    renewed = dt.datetime.now(dt.timezone(dt.timedelta(hours=5, minutes=30)))
    kim = lock.LockIdentity(host="lab-2", user="kim", pid=1)
    session = ranking.ModelSession.open(_condition(project.path), path, trust_file=True)
    try:
        assert session.owner
        held, _ = lock.steal_lock(path, identity=kim, now=renewed)
        session.refresh()
        assert not session.owner
        assert lock.read_lock(path) == held  # the lock of the other session stays
    finally:
        session.close()
    clock = renewed.astimezone().strftime("%Y-%m-%d %H:%M %Z")
    assert session.unavailable == (
        f"the model's lock was lost: kim@lab-2 holds the model's lock (last renewed {clock}), "
        "and only that session can save the model"
    )
    assert f"Retrain unavailable: {session.unavailable}." in session.summary()
    assert renewed.isoformat() not in session.summary()


@pytest.mark.parametrize(
    ("content", "reason"),
    [(None, "its lock file is gone"), ("not a lock", "its lock file cannot be read")],
)
def test_a_lost_model_lock_with_no_known_holder_names_nobody(tmp_path, content, reason) -> None:
    from tether.project import lock

    project, _ = ranked_store(tmp_path)
    path = tmp_path / "m.tethermodel"
    _saved_model(project, path)
    session = ranking.ModelSession.open(_condition(project.path), path, trust_file=True)
    try:
        assert session.owner
        if content is None:
            lock.lock_path(path).unlink()
        else:
            lock.lock_path(path).write_text(content, encoding="utf-8")
        session.refresh()
        assert not session.owner
        assert session.unavailable == f"the model's lock was lost: {reason}"
    finally:
        session.close()


@pytest.mark.parametrize(
    ("stored", "instant"),
    [
        ("2026-12-26T15:11:20.602824+00:00", "2026-12-26T15:11:20+00:00"),
        ("2026-12-26T20:41:20+05:30", "2026-12-26T15:11:20+00:00"),
        ("2026-12-26T15:11:20", "2026-12-26T15:11:20+00:00"),  # with no zone it is UTC
        ("last Tuesday", None),
    ],
)
def test_last_trained_is_a_local_time(tmp_path, stored, instant) -> None:
    """The dock gives this computer's time, and the file keeps its own text (#2472)."""
    import dataclasses
    import datetime as dt

    from tether.ml.persistence import load_model, save_model

    project, _ = ranked_store(tmp_path)
    path = tmp_path / "m.tethermodel"
    _saved_model(project, path)
    save_model(dataclasses.replace(load_model(path), updated_utc=stored), path)
    session = ranking.ModelSession.open(_condition(project.path), path, trust_file=True)
    try:
        assert session.model is not None
        text = session.summary()
    finally:
        session.close()
    shown = stored
    if instant is not None:
        shown = dt.datetime.fromisoformat(instant).astimezone().strftime("%Y-%m-%d %H:%M %Z")
        assert stored not in text
    assert f"\nLast trained {shown}, on " in text
    assert load_model(path).updated_utc == stored


@pytest.mark.parametrize("human", [False, True])
def test_last_trained_counts_one_in_the_singular(tmp_path, human) -> None:
    """Also for a model that records no source projects, which says "labels" only (#2513)."""
    import dataclasses

    from test_services_ranking_seed import _toy_fit
    from tether.ml.persistence import SourceProject

    model, _, _ = _toy_fit()
    session = ranking.ModelSession(
        "cond-b", tmp_path / "m.tethermodel", writable=False, read_only_reason=None
    )
    kind = "human label" if human else "label"
    for n, s in ((0, "s"), (1, ""), (2, "s")):
        source = SourceProject(str(tmp_path / "p.tether"), "0" * 64, n_rows=60, n_human=n)
        session.model = dataclasses.replace(
            model,
            ranker=dataclasses.replace(model.ranker, n_train=n),
            n_retrains=n,
            source_projects=(source,) if human else (),
        )
        counts = f", on {n} {kind}{s} ({n} training row{s}, {n} retrain{s})."
        assert counts in session.summary()


def test_a_file_changed_since_the_open_is_not_retrained(tmp_path) -> None:
    from tether.ml.persistence import save_model
    from tether.project.condition_model import train_condition_model
    from tether.project.model_artifact import artifact_sha256

    project, _ = ranked_store(tmp_path)
    cid = _condition(project.path)
    path = tmp_path / "m.tethermodel"
    _saved_model(project, path)
    session = ranking.ModelSession.open(cid, path, trust_file=True)
    try:
        save_model(train_condition_model(project.path, condition_id=cid), path)  # no lock
        read = ranking.read_retrain(session, _held(project), video_id=None)
        assert read.training is None and "Load model" in read.reason  # a version never chosen
        session._trusted.add(artifact_sha256(path))  # even a trusted version: the lock saw it
        read = ranking.read_retrain(session, project, video_id=None)
    finally:
        session.close()
        project.release_lock()
    assert read.training is None and "changed after this writer opened it" in read.reason


def test_a_project_with_no_features_is_not_retrained(tmp_path) -> None:
    project, _ = ranked_store(tmp_path, features=False)
    cid = _condition(project.path)
    session = ranking.ModelSession.open(cid, tmp_path / "m.tethermodel")
    try:
        read = ranking.read_retrain(session, _held(project), video_id=None)
    finally:
        session.close()
        project.release_lock()
    # The words of the docks, with the button that does it (#2142); the cause is for the log.
    assert read.training is None
    assert read.reason == ("the project has no feature values; press Compute now to compute them")
    assert "compute_features" in read.detail
    assert read.needs_values  # so the Ranker shows that button


@pytest.mark.parametrize("cached", ["none", "some", "other"])
def test_a_retrain_names_the_other_project_that_lacks_values(tmp_path, cached) -> None:
    """The model of day 1 is retrained in day 2, whose values are there (#2142)."""
    import h5py

    from tether.imaging.extract import read_molecules
    from tether.project.condition_model import train_condition_model
    from tether.project.features import compute_features
    from tether.project.model_artifact import model_writer

    first, _ = ranked_store(tmp_path, name="day1.tether")
    second, _ = ranked_store(tmp_path, name="day2.tether")
    cid = _condition(first.path)
    path = tmp_path / "m.tethermodel"
    with model_writer(path) as writer:
        writer.save(train_condition_model(first.path, condition_id=cid))
    if cached == "some":
        keys = [k.decode() for k in read_molecules(first.path)["molecule_key"]]
        compute_features(first, molecule_keys=keys[3:])
    else:
        with h5py.File(first.path, "r+") as f:
            if cached == "none":
                del f["features/table"]
            else:
                rows = f["features/table"][:]
                rows["molecule_id"][0] = b"another"
                f["features/table"][...] = rows
    session = ranking.ModelSession.open(cid, path, trust_file=True)
    try:
        read = ranking.read_retrain(session, _held(second), video_id=None)
    finally:
        session.close()
        second.release_lock()
    what = {
        "none": "day1.tether has no feature values",
        "some": "3 labeled molecule(s) of day1.tether have no feature values",
        "other": "the feature values of day1.tether do not match its molecules",
    }[cached]
    assert read.training is None
    assert read.reason == f"{what}; open that project and press Compute now"
    assert "compute_features" in read.detail
    assert not read.needs_values  # the open project has its values


def _broken_values(project, how: str) -> None:
    """Take the feature values of ``project`` away, or make them unusable."""
    import h5py

    with h5py.File(project.path, "r+") as f:
        if how == "mismatch":
            rows = f["features/table"][:]
            rows["molecule_id"][0] = b"another"
            f["features/table"][...] = rows
            return
        del f["features/table"]
        if how == "group":  # a file that no reader of the table can read
            f["features"].create_group("table")


@pytest.mark.parametrize("later", ["mismatch", "group"])
def test_a_refused_retrain_names_the_project_the_fit_stopped_at(tmp_path, later) -> None:
    """The fit reads day 1 first; the values of day 2 are broken too, and not named (#2142)."""
    from tether.project.condition_model import train_condition_model
    from tether.project.model_artifact import model_writer

    first, _ = ranked_store(tmp_path, name="day1.tether")
    second, _ = ranked_store(tmp_path, name="day2.tether")
    cid = _condition(first.path)
    path = tmp_path / "m.tethermodel"
    with model_writer(path) as writer:
        writer.save(train_condition_model(first.path, condition_id=cid))
    _broken_values(first, "none")
    _broken_values(second, later)
    session = ranking.ModelSession.open(cid, path, trust_file=True)
    try:
        read = ranking.read_retrain(session, _held(second), video_id=None)
    finally:
        session.close()
        second.release_lock()
    assert read.reason == (
        "day1.tether has no feature values; open that project and press Compute now"
    )
    assert "day1.tether" in read.detail and not read.needs_values


@pytest.mark.parametrize("values", ["none", "mismatch", "group"])
def test_a_refusal_with_another_cause_keeps_its_own_words(tmp_path, monkeypatch, values) -> None:
    """The feature values are broken as well, but they did not stop the fit (#2142)."""
    from tether.project import condition_model

    project, _ = ranked_store(tmp_path)
    cid = _condition(project.path)
    _broken_values(project, values)

    def refused(*args, **kwargs):
        raise ValueError("another cause")

    monkeypatch.setattr(condition_model, "condition_training_for", refused)
    session = ranking.ModelSession.open(cid, tmp_path / "m.tethermodel")
    try:
        read = ranking.read_retrain(session, _held(project), video_id=None)
    finally:
        session.close()
        project.release_lock()
    assert read.reason == read.detail == "another cause" and not read.needs_values


def test_a_model_with_no_recorded_projects_is_not_retrained(tmp_path) -> None:
    import dataclasses

    from tether.project.condition_model import train_condition_model
    from tether.project.model_artifact import model_writer

    project, _ = ranked_store(tmp_path)
    cid = _condition(project.path)
    path = tmp_path / "m.tethermodel"
    model = dataclasses.replace(
        train_condition_model(project.path, condition_id=cid), source_projects=()
    )
    with model_writer(path) as writer:
        writer.save(model)
    session = ranking.ModelSession.open(cid, path, trust_file=True)
    try:
        read = ranking.read_retrain(session, _held(project), video_id=None)
    finally:
        session.close()
        project.release_lock()
    assert read.reason is not None and "forget their labels" in read.reason
    assert "(" not in read.reason and "condition_training_set" in read.detail


def test_a_folder_is_not_a_model_file_and_bad_references_are_skipped(tmp_path) -> None:
    folder = tmp_path / "c.tethermodel"
    folder.mkdir()
    session = ranking.ModelSession.open("c", folder)
    assert session.model is None and "is not a file" in session.problem
    not_a_project = tmp_path / "p.tether"
    not_a_project.write_bytes(b"not hdf5")
    sessions = ranking.open_model_sessions(not_a_project, ["c"], writable=True)
    assert sessions["c"].path == folder and sessions["c"].model is None
    assert "model reference of condition c cannot be read" in sessions["c"].problem
    assert sessions["c"].unavailable == "the project's model reference cannot be read"


def test_a_missing_source_project_is_a_refusal(tmp_path) -> None:
    import shutil

    from tether.project import Project
    from tether.project.condition_model import train_condition_model
    from tether.project.model_artifact import model_writer

    first, _ = ranked_store(tmp_path, name="day1.tether")
    cid = _condition(first.path)
    path = tmp_path / "m.tethermodel"
    with model_writer(path) as writer:
        writer.save(train_condition_model(first.path, condition_id=cid))
    copy = tmp_path / "copy"
    copy.mkdir()
    moved = Path(shutil.copy(first.path, copy / "day1.tether"))
    Path(first.path).unlink()  # the model records day1.tether where it was
    project = Project.open(moved)
    session = ranking.ModelSession.open(cid, path, trust_file=True)
    try:
        read = ranking.read_retrain(session, _held(project), video_id=None)
    finally:
        session.close()
        project.release_lock()
    assert read.training is None and "does not exist" in read.reason


# --- 8. a model file is unpickled only when it is trusted (CodeRabbit, PR 1889) --------------


def test_an_untrusted_file_is_not_unpickled_and_takes_no_lock(tmp_path, monkeypatch) -> None:
    from tether.ml import persistence
    from tether.project.model_artifact import artifact_sha256

    project, _ = ranked_store(tmp_path)
    cid = _condition(project.path)
    path = tmp_path / "m.tethermodel"
    _saved_model(project, path)
    digest = artifact_sha256(path)

    def no_unpickle(payload):
        raise AssertionError("an untrusted model file was unpickled")

    real = persistence._unpickle_ranker
    monkeypatch.setattr(persistence, "_unpickle_ranker", no_unpickle)
    sessions = ranking.open_model_sessions(project.path, [cid], writable=True)
    session = ranking.ModelSession.open(cid, path)
    try:
        assert sessions[cid].model is None and sessions[cid].problem is None  # no file beside it
        assert session.model is None and session.sha256 is None and not session.owner
        assert "Load model" in session.problem and "can run code" in session.problem
        assert "Load model" in session.unavailable
        assert "is not loaded" in session.summary()
        read = ranking.read_retrain(session, _held(project), video_id=None)
        assert read.training is None and "Load model" in read.reason
    finally:
        session.close()
        project.release_lock()
    monkeypatch.setattr(persistence, "_unpickle_ranker", real)
    for trust in ({"trust_file": True}, {"trusted": {digest}}):
        opened = ranking.ModelSession.open(cid, path, **trust)
        try:
            assert opened.model is not None and opened.sha256 == digest and opened.owner
        finally:
            opened.close()


def test_load_model_unpickles_only_the_expected_version(tmp_path, monkeypatch) -> None:
    from tether.ml import persistence
    from tether.project.model_artifact import artifact_sha256

    project, _ = ranked_store(tmp_path)
    path = tmp_path / "m.tethermodel"
    _saved_model(project, path)
    digest = artifact_sha256(path)
    assert persistence.load_model(path, expected_sha256=digest).condition_id

    def no_unpickle(payload):
        raise AssertionError("a model of another version was unpickled")

    monkeypatch.setattr(persistence, "_unpickle_ranker", no_unpickle)
    with pytest.raises(persistence.ModelDigestMismatchError, match="nothing was unpickled") as err:
        persistence.load_model(path, expected_sha256="0" * 64)
    assert err.value.found_sha256 == digest
    with pytest.raises(FileNotFoundError):
        persistence.load_model(tmp_path / "gone.tethermodel", expected_sha256=digest)


def test_a_malformed_reference_hides_only_its_own_condition(tmp_path) -> None:
    import h5py

    from tether.project.model_artifact import artifact_sha256, read_model_reference

    project, _ = ranked_store(tmp_path)
    cid = _condition(project.path)
    path = tmp_path / "m.tethermodel"
    _saved_model(project, path)
    session = ranking.ModelSession.open(cid, path, trust_file=True)
    try:
        ranking.remember_model(session, _held(project))
    finally:
        session.close()
        project.release_lock()
    with h5py.File(project.path, "r+") as f:
        f["models"].create_group("other").attrs["condition_id"] = "other"  # no other field
    assert read_model_reference(project.path, cid) is not None
    with pytest.raises(ValueError, match="missing"):
        read_model_reference(project.path, "other")
    beside = ranking.default_model_path(project.path, "other")
    _saved_model(project, beside)  # a file beside the project must not take its place
    sessions = ranking.open_model_sessions(
        project.path, [cid, "other"], writable=True, trusted={artifact_sha256(path)}
    )
    try:
        assert sessions[cid].path == path and sessions[cid].model is not None
        other = sessions["other"]
        assert other.model is None and not other.owner
        assert "model reference of condition other cannot be read" in other.problem
        assert ranking.read_retrain(other, project, video_id=None).training is None
    finally:
        for opened in sessions.values():
            opened.close()


def test_the_retrain_needs_this_sessions_own_project_lock(tmp_path, monkeypatch) -> None:
    from tether.project import weighting

    project, _ = ranked_store(tmp_path)
    cid = _condition(project.path)
    calls = []
    monkeypatch.setattr(weighting, "recompute_label_weights", lambda p, **kw: calls.append(p))
    session = ranking.ModelSession.open(cid, tmp_path / "m.tethermodel")
    try:
        read = ranking.read_retrain(session, project, video_id=None)  # no lock held
    finally:
        session.close()
    assert read.training is None and read.reason
    assert calls == []  # the /labels weights were not rewritten


def test_a_saved_model_whose_record_failed_is_used_and_trusted(tmp_path, monkeypatch) -> None:
    from tether.project import lock, model_artifact
    from tether.project.model_artifact import artifact_sha256

    project, _ = ranked_store(tmp_path)
    cid = _condition(project.path)
    trusted: set[str] = set()
    session = ranking.ModelSession.open(cid, tmp_path / "m.tethermodel", trusted=trusted)
    try:
        read = ranking.read_retrain(session, _held(project), video_id=None)
        model = ranking.fit_retrain(read)

        def refused(*args, **kwargs):
            raise lock.LockedError(None, path=project.path)

        monkeypatch.setattr(model_artifact, "record_model_reference", refused)
        with pytest.raises(ranking.ModelNotRecordedError, match="does not record it") as err:
            ranking.save_retrain(session, model, project)
    finally:
        session.close()
        project.release_lock()
    digest = artifact_sha256(session.path)
    assert err.value.sha256 == digest == session.sha256
    assert session.model is model and digest in trusted


def _second_hash_differs(monkeypatch):
    """Make the second hash of a model file differ: the file "changed" between two reads."""
    from tether.project import model_artifact

    real = model_artifact.artifact_sha256
    calls = []

    def hashed(path):
        calls.append(path)
        return "0" * 64 if len(calls) == 2 else real(path)

    monkeypatch.setattr(model_artifact, "artifact_sha256", hashed)


def test_a_file_that_changes_or_cannot_be_hashed_is_not_loaded(tmp_path, monkeypatch) -> None:
    from tether.project import model_artifact

    project, _ = ranked_store(tmp_path)
    cid = _condition(project.path)
    path = tmp_path / "m.tethermodel"
    _saved_model(project, path)

    _second_hash_differs(monkeypatch)
    session = ranking.ModelSession.open(cid, path, trust_file=True)
    assert session.model is None and not session.owner
    assert "changed while it was opened" in session.problem
    monkeypatch.undo()

    def unreadable(path):
        raise OSError("share gone")

    monkeypatch.setattr(model_artifact, "artifact_sha256", unreadable)
    session = ranking.ModelSession.open(cid, path, trust_file=True)
    assert session.model is None and "share gone" in session.problem
    read = ranking.read_retrain(session, project, video_id=None)
    assert read.training is None and "share gone" in read.reason
    monkeypatch.setattr(model_artifact, "artifact_sha256", lambda path: None)  # gone since
    session = ranking.ModelSession.open(cid, path, trust_file=True)
    assert session.model is None and session.problem is None


def test_the_retrain_rechecks_the_version_under_the_lock(tmp_path, monkeypatch) -> None:
    from tether.project.lock import LockIdentity
    from tether.project.model_artifact import artifact_sha256, model_writer

    project, _ = ranked_store(tmp_path)
    cid = _condition(project.path)
    path = tmp_path / "m.tethermodel"
    _saved_model(project, path)
    digest = artifact_sha256(path)
    with model_writer(path, identity=LockIdentity(host="lab-2", user="other", pid=1)):
        session = ranking.ModelSession.open(cid, path, trusted={digest})
    assert session.model is not None and not session.owner  # the other session has left
    _second_hash_differs(monkeypatch)
    try:
        read = ranking.read_retrain(session, _held(project), video_id=None)
    finally:
        session.close()
        project.release_lock()
    assert read.training is None and "Load model" in read.reason

    other = ranking.ModelSession("another", path, writable=True, read_only_reason=None)
    other._trusted.add(digest)
    monkeypatch.undo()
    try:
        read = ranking.read_retrain(other, project, video_id=None)
    finally:
        other.close()
    assert "is the model of another condition" in read.reason


def test_a_save_refused_before_the_write_changes_nothing(tmp_path) -> None:
    from tether.project.lock import LockedError, LockIdentity, steal_lock

    project, _ = ranked_store(tmp_path)
    cid = _condition(project.path)
    session = ranking.ModelSession.open(cid, tmp_path / "m.tethermodel")
    try:
        read = ranking.read_retrain(session, _held(project), video_id=None)
        model = ranking.fit_retrain(read)
        steal_lock(session.path, identity=LockIdentity(host="lab-2", user="other", pid=1))
        with pytest.raises(LockedError):
            ranking.save_retrain(session, model, project)
    finally:
        session.close()
        project.release_lock()
    assert session.model is None and not session.path.exists()


# --- the records and the locks of a session (#1897) -----------------------------------------


def test_the_reference_names_the_version_that_the_session_loaded(tmp_path) -> None:
    from tether.ml.persistence import save_model
    from tether.project.condition_model import retrain_condition_model
    from tether.project.model_artifact import artifact_sha256, read_model_reference

    project, _ = ranked_store(tmp_path)
    cid = _condition(project.path)
    path = tmp_path / "m.tethermodel"
    _saved_model(project, path)
    loaded = artifact_sha256(path)
    session = ranking.ModelSession.open(cid, path, writable=False, trust_file=True)
    # The owner of the model saves a newer version before this session records its own.
    save_model(retrain_condition_model(session.model, project.path), path)
    try:
        ranking.remember_model(session, _held(project))
    finally:
        project.release_lock()
    reference = read_model_reference(project.path, cid)
    assert reference.artifact_sha256 == loaded == session.sha256 != artifact_sha256(path)
    assert reference.n_retrains == session.model.n_retrains
    assert not reference.is_current()


def test_a_save_is_bound_to_the_project_lock_of_its_training_rows(tmp_path) -> None:
    from tether.project.lock import LockedError
    from tether.project.model_artifact import read_model_reference

    project, _ = ranked_store(tmp_path)
    cid = _condition(project.path)
    session = ranking.ModelSession.open(cid, tmp_path / "m.tethermodel")
    try:
        read = ranking.read_retrain(session, _held(project), video_id=None)
        model = ranking.fit_retrain(read)
        project.release_lock()
        project.acquire_lock()  # held again, and another writer can have been here meanwhile
        with pytest.raises(LockedError):
            ranking.save_retrain(session, model, project, project_nonce=read.project_nonce)
        assert not session.path.exists() and session.model is None
        assert read_model_reference(project.path, cid) is None
        again = ranking.read_retrain(session, project, video_id=None)
        ranking.save_retrain(session, model, project, project_nonce=again.project_nonce)
    finally:
        session.close()
        project.release_lock()
    assert read_model_reference(project.path, cid).is_current()


def test_a_failed_release_is_kept_for_a_retry(tmp_path, monkeypatch) -> None:
    from tether.project import lock

    project, _ = ranked_store(tmp_path)
    cid = _condition(project.path)
    path = tmp_path / "m.tethermodel"
    _saved_model(project, path)
    session = ranking.ModelSession.open(cid, path, trust_file=True)
    assert session.owner and not session.release_pending

    def refused(*args, **kwargs):
        raise OSError("the share is away")

    with monkeypatch.context() as away:
        away.setattr(lock, "release", refused)
        session.close()
        assert session.release_pending and not session.owner
        session.close()
        assert session.release_pending
        assert lock.read_lock(path) is not None
    # The session takes the lock again: its own lock on the disk does not refuse it.
    parent, reason = session.take_parent()
    assert reason is None and parent is not None and session.owner
    assert not session.release_pending
    session.close()
    assert lock.read_lock(path) is None


@pytest.mark.parametrize("first", ["unreadable", "refused"])
def test_a_release_that_cannot_read_the_lock_file_is_tried_again(
    tmp_path, monkeypatch, first
) -> None:
    """``lock.release`` returns False for a lock file that it cannot read, and raises nothing."""
    from tether.project import lock

    def refused(*args, **kwargs):
        raise OSError("the share is away")

    project, _ = ranked_store(tmp_path)
    path = tmp_path / "m.tethermodel"
    _saved_model(project, path)
    session = ranking.ModelSession.open(_condition(project.path), path, trust_file=True)
    sidecar = lock.lock_path(path)
    record = sidecar.read_bytes()
    if first == "refused":
        with monkeypatch.context() as away:
            away.setattr(lock, "release", refused)
            session.close()
        assert session.release_pending
    sidecar.write_bytes(b"")
    session.close()
    assert session.release_pending and not session.owner
    sidecar.write_bytes(record)  # the share is back
    session.close()
    assert not session.release_pending and lock.read_lock(path) is None


@pytest.mark.parametrize("state", ["back", "refused", "unreadable"])
def test_a_load_first_releases_the_lock_that_the_old_session_left(
    tmp_path, monkeypatch, state
) -> None:
    from tether.project import lock

    def refused(*args, **kwargs):
        raise OSError("the share is away")

    project, _ = ranked_store(tmp_path)
    cid = _condition(project.path)
    path = tmp_path / "m.tethermodel"
    _saved_model(project, path)
    old = ranking.ModelSession.open(cid, path, trust_file=True)
    record = lock.lock_path(path).read_bytes()
    with monkeypatch.context() as away:
        away.setattr(lock, "release", refused)
        old.close()
        if state == "refused":
            new, problem = ranking.load_chosen_model(old, cid, path, None, writable=True)
    if state != "refused":
        if state == "unreadable":
            lock.lock_path(path).write_bytes(b"")
        new, problem = ranking.load_chosen_model(old, cid, path, None, writable=True)
    try:
        assert problem is None and new.model is not None
        assert new.owner is (state == "back")
        if state == "back":
            assert new.unavailable is None
        else:
            assert new.unavailable.startswith("Tether itself still has the model's lock")
            new.unavailable = "the project's lock was lost"  # a later reason stays
            lock.lock_path(path).write_bytes(record)
            old.close()
            assert not new.follow_release()
            assert not new.owner and new.unavailable == "the project's lock was lost"
    finally:
        new.close()
        old.close()
    assert lock.read_lock(path) is None


@contextmanager
def _share_away(monkeypatch, name: str):
    """Make ``tether.project.lock.<name>`` raise ``OSError`` inside the block."""
    from tether.project import lock

    def refused(*args, **kwargs):
        raise OSError("the share is away")

    with monkeypatch.context() as away:
        away.setattr(lock, name, refused)
        yield


@pytest.mark.parametrize("why", ["unreadable", "condition", "features"])
def test_a_refused_load_gives_back_the_lock_that_it_could_not_release(
    tmp_path, monkeypatch, why
) -> None:
    from types import SimpleNamespace

    from tether.project import lock

    project, _ = ranked_store(tmp_path)
    cid = "another" if why == "condition" else _condition(project.path)
    path = tmp_path / "m.tethermodel"
    _saved_model(project, path)
    if why == "unreadable":
        path.write_bytes(b"not a model")
    read = SimpleNamespace(feature_names=("x",)) if why == "features" else None
    reason = {
        "unreadable": "cannot be read",
        "condition": "is the model of condition",
        "features": "cannot score this project",
    }[why]

    refused, problem = ranking.load_chosen_model(None, cid, path, read, writable=True)
    assert refused is None and reason in problem  # nothing waits: the release worked
    assert lock.read_lock(path) is None

    with _share_away(monkeypatch, "release"):
        refused, problem = ranking.load_chosen_model(None, cid, path, read, writable=True)
    assert reason in problem
    assert refused.release_pending and not refused.owner
    assert lock.read_lock(path) is not None
    refused.close()
    assert not refused.release_pending and lock.read_lock(path) is None


@pytest.mark.parametrize("then", ["taken", "named"])
def test_a_take_that_fails_after_the_release_is_tried_again(tmp_path, monkeypatch, then) -> None:
    from tether.project import lock

    project, _ = ranked_store(tmp_path)
    cid = _condition(project.path)
    path = tmp_path / "m.tethermodel"
    _saved_model(project, path)
    old = ranking.ModelSession.open(cid, path, trust_file=True)
    with _share_away(monkeypatch, "release"):
        old.close()

    # The load releases the lock that `old` left, and the file system then fails.
    with _share_away(monkeypatch, "acquire"):
        first, problem = ranking.load_chosen_model(old, cid, path, None, writable=True)
        assert problem is None and not old.release_pending
        assert "cannot be taken: the share is away" in first.unavailable
        assert first.take_pending
        # The next load of the file goes on with it, and a further failure changes nothing.
        new, problem = ranking.load_chosen_model(first, cid, path, None, writable=True)
        assert problem is None and new.take_pending
        assert not new.follow_release() and new.take_pending and not new.owner

    taken = None
    if then == "named":
        kim = lock.LockIdentity(host="lab-2", user="kim", pid=1)
        taken = lock.acquire(path, identity=kim)
    try:
        assert new.follow_release() and not new.take_pending
        assert new.owner is (then == "taken")
        if then == "taken":
            assert new.unavailable is None
        else:
            assert new.unavailable.startswith("kim@lab-2 holds the model's lock")
        assert not new.follow_release()  # there is nothing left to do
    finally:
        new.close()
        if taken is not None:
            assert lock.release(path, taken)
    assert lock.read_lock(path) is None


@contextmanager
def _first_read_fails(monkeypatch):
    """Make the hash of a model file raise ``OSError`` while the file has a lock."""
    from tether.project import lock, model_artifact

    real = model_artifact.artifact_sha256

    def sha256(path):
        if lock.read_lock(path) is not None:
            raise OSError("the share is away")
        return real(path)

    with monkeypatch.context() as away:
        away.setattr(model_artifact, "artifact_sha256", sha256)
        yield


@pytest.mark.parametrize("then", ["close", "follow", "stolen"])
@pytest.mark.parametrize("by", ["open", "load"])
def test_a_lock_whose_first_read_and_release_failed_is_released_later(
    tmp_path, monkeypatch, by, then
) -> None:
    from tether.project import lock

    project, _ = ranked_store(tmp_path)
    cid = _condition(project.path)
    path = tmp_path / "m.tethermodel"
    _saved_model(project, path)
    with _first_read_fails(monkeypatch), _share_away(monkeypatch, "release"):
        if by == "open":
            session = ranking.ModelSession.open(cid, path, trust_file=True)
        else:
            session, problem = ranking.load_chosen_model(None, cid, path, None, writable=True)
            assert problem is None
        assert session.model is not None and not session.owner
        assert session.unavailable == "the model's lock cannot be taken: the share is away"
        assert session.release_pending and session.take_pending
        assert not session.follow_release() and session.release_pending
    left = lock.read_lock(path)
    assert left is not None

    if then == "close":
        session.close()
        assert not session.release_pending and lock.read_lock(path) is None
    elif then == "follow":
        # The release works, and the first read under the new lock fails again, with its release.
        with _first_read_fails(monkeypatch):
            real, calls = lock.release, []

            def release(path, info):
                calls.append(info.nonce)
                if info.nonce != left.nonce:
                    raise OSError("the share is away")
                return real(path, info)

            with monkeypatch.context() as away:
                away.setattr(lock, "release", release)
                assert not session.follow_release()
            assert len(set(calls)) == 2
        assert session.release_pending and session.take_pending
        assert session.follow_release() and session.owner and session.unavailable is None
        assert not session.release_pending and not session.take_pending
        session.close()
        assert lock.read_lock(path) is None
    else:
        kim = lock.LockIdentity(host="lab-2", user="kim", pid=1)
        taken, _ = lock.steal_lock(path, identity=kim)
        assert session.follow_release() and not session.release_pending
        assert session.unavailable.startswith("kim@lab-2 holds the model's lock")
        session.close()
        assert lock.read_lock(path).nonce == taken.nonce
        assert lock.release(path, taken)


def test_a_session_with_a_later_reason_does_not_take_the_lock(tmp_path, monkeypatch) -> None:
    from tether.project import lock

    project, _ = ranked_store(tmp_path)
    cid = _condition(project.path)
    path = tmp_path / "m.tethermodel"
    _saved_model(project, path)
    old = ranking.ModelSession.open(cid, path, trust_file=True)
    with _share_away(monkeypatch, "release"):
        old.close()
    with _share_away(monkeypatch, "acquire"):
        new, _ = ranking.load_chosen_model(old, cid, path, None, writable=True)
    assert new.take_pending
    new.unavailable = "the project's lock was lost"
    assert not new.take_pending and not new.follow_release()
    assert not new.owner and lock.read_lock(path) is None


def test_a_lock_that_another_session_took_is_not_released_again(tmp_path) -> None:
    from tether.project import lock

    project, _ = ranked_store(tmp_path)
    path = tmp_path / "m.tethermodel"
    _saved_model(project, path)
    session = ranking.ModelSession.open(_condition(project.path), path, trust_file=True)
    taken, _ = lock.steal_lock(path, identity=lock.LockIdentity(host="lab-2", user="kim", pid=1))
    session.close()
    assert not session.release_pending
    assert lock.read_lock(path).nonce == taken.nonce


@pytest.mark.parametrize(
    ("condition", "name"),
    [
        ("NUL", "_NUL"),
        ("con", "_con"),
        ("Com1.v2", "_Com1.v2"),
        ("LPT9", "_LPT9"),
        ("COM\u00b9", "_COM\u00b9"),
        ("NULL", "NULL"),
        ("COM10", "COM10"),
        ("x.NUL", "x.NUL"),
    ],
)
def test_the_default_model_path_is_no_windows_device(tmp_path, condition, name) -> None:
    path = ranking.default_model_path(tmp_path / "p.tether", condition)
    assert path == tmp_path / f"{name}.tethermodel"
