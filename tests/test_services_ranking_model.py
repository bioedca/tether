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
"""

from __future__ import annotations

import pickle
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
        session = ranking.ModelSession.open(cid, path)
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
    session = ranking.ModelSession.open("another", path)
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

    fit = ranking.combined_fit(read, None, scores)
    assert sorted(fit.rank_by_row.values()) == list(range(len(scores)))
    best = sorted(scores, key=fit.rank_by_row.__getitem__)
    assert [scores[r] for r in best] == sorted(scores.values(), reverse=True)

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
        _condition(project.path), path, writable=False, read_only_reason="opened for browsing"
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
    session = ranking.ModelSession.open(cid, path)
    assert "cannot be taken: read-only share" in session.unavailable
    assert session.model is not None  # loaded without the lock
    monkeypatch.undo()

    session = ranking.ModelSession.open(cid, path)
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


def test_a_file_changed_since_the_open_is_not_retrained(tmp_path) -> None:
    from tether.ml.persistence import save_model
    from tether.project.condition_model import train_condition_model

    project, _ = ranked_store(tmp_path)
    cid = _condition(project.path)
    path = tmp_path / "m.tethermodel"
    _saved_model(project, path)
    session = ranking.ModelSession.open(cid, path)
    try:
        save_model(train_condition_model(project.path, condition_id=cid), path)  # no lock
        read = ranking.read_retrain(session, _held(project), video_id=None)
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
    assert read.training is None and read.reason


def test_a_folder_is_not_a_model_file_and_bad_references_are_skipped(tmp_path) -> None:
    folder = tmp_path / "c.tethermodel"
    folder.mkdir()
    session = ranking.ModelSession.open("c", folder)
    assert session.model is None and "is not a file" in session.problem
    not_a_project = tmp_path / "p.tether"
    not_a_project.write_bytes(b"not hdf5")
    sessions = ranking.open_model_sessions(not_a_project, ["c"], writable=False)
    assert sessions["c"].path == folder and sessions["c"].model is None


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
    session = ranking.ModelSession.open(cid, path)
    try:
        read = ranking.read_retrain(session, _held(project), video_id=None)
    finally:
        session.close()
        project.release_lock()
    assert read.training is None and "does not exist" in read.reason
