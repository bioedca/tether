# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""Publish an extraction into a project that a session holds open (#352).

``publish_into_project`` writes under the caller's own writer lock:

* a new movie is appended with its condition and frame time, and the session keeps the lock
  epoch it had;
* a movie that the project holds gets a new trace generation with its reconciliation, and
  keeps its condition and its labels;
* a lock lost before or during the run refuses the publish and leaves the project as it was;
* the feature values are computed under the same lock, and a failure there is a note.
"""

from __future__ import annotations

from collections.abc import Callable, Iterator
from pathlib import Path

import pytest

pytest.importorskip("numpy")
pytest.importorskip("scipy")
pytest.importorskip("skimage")
pytest.importorskip("h5py")
pytest.importorskip("tifffile")

import h5py  # noqa: E402
import numpy as np  # noqa: E402

from test_project_append import (  # noqa: E402, PLC2701
    _LONG,
    _SHORT,
    _movie_a,
    _movie_b,
    _no_stage_left,
    _project_with_a,
    _read,
)
from tether.project import extract as project_extract  # noqa: E402
from tether.project import lock  # noqa: E402
from tether.project.conditions import read_condition_keys, validate_conditions  # noqa: E402
from tether.project.core import Project  # noqa: E402
from tether.project.movie_metadata import read_movie_metadata  # noqa: E402
from tether.services import CommandFailed, ExtractRequest, RequestRefused  # noqa: E402
from tether.services.extract import (  # noqa: E402
    held_movie_id,
    no_movie_reason,
    publish_into_project,
)
from tether.services.feature_values import feature_coverage  # noqa: E402

_WINDOW = 21
Guard = Callable[[], None]


def _text(value: object) -> str:
    return value.decode("utf-8") if isinstance(value, bytes) else str(value)


def _request(movie: Path, project: Path, **fields) -> ExtractRequest:
    return ExtractRequest(movie=str(movie), output=str(project), window=_WINDOW, **fields)


@pytest.fixture
def session(tmp_path: Path) -> Iterator[tuple[Project, Guard]]:
    """A project with movie A, held as an open window holds it, and its nonce-bound guard."""
    project = Project.open(_project_with_a(tmp_path))
    project.acquire_lock()
    nonce = project._assert_held_lock()

    def guard() -> None:
        project._assert_held_lock(expected_nonce=nonce)

    yield project, guard
    project.release_lock()


def _steal_and_release(project: Project) -> None:
    """Another writer takes the lock and is gone again: only the nonce tells."""
    other = lock.LockIdentity(user="other", host="elsewhere", pid=4242)
    taken, _ = lock.steal_lock(project.path, identity=other)
    lock.release(project.path, taken)


def test_a_new_movie_is_appended_under_the_lock_the_session_holds(session, tmp_path) -> None:
    project, guard = session
    before = _read(project.path)
    held = lock.read_lock(project.path)

    result = publish_into_project(
        _request(_movie_b(tmp_path), project.path, condition=" 600 nM tRNA ", frame_time=0.25),
        publish_guard=guard,
    )

    assert result.appended
    assert result.reconciliation is None
    assert result.n_feature_values is None
    after = _read(project.path)
    assert len(after["movies"]) == 2
    n_before = len(before["molecules"])
    assert len(after["molecules"]) == n_before + result.summary.n_molecules
    # repr: a correction factor not computed yet is NaN, which equals nothing.
    assert repr(after["molecules"][:n_before].tolist()) == repr(before["molecules"].tolist())
    for name in ("donor_corrected", "acceptor_corrected"):
        assert after[name].shape == (len(after["molecules"]), _LONG)
        np.testing.assert_array_equal(after[name][:n_before, :_SHORT], before[name])
    # The epoch of the session is the one it had: no second claim was taken or released.
    assert lock.read_lock(project.path).nonce == held.nonce
    guard()
    _no_stage_left(project.path)


def test_the_appended_movie_has_the_condition_and_frame_time_of_the_request(
    session, tmp_path
) -> None:
    project, guard = session

    summary = publish_into_project(
        _request(_movie_b(tmp_path), project.path, condition=" 600 nM tRNA ", frame_time=0.25),
        publish_guard=guard,
    ).summary

    assert summary.condition_name == "600 nM tRNA"
    assert (summary.frame_time, summary.frame_time_origin) == (0.25, "user")
    rows = _read(project.path)["molecules"]
    new = rows[[_text(m) == summary.movie_id for m in rows["movie_id"]]]
    assert {_text(c) for c in new["condition_id"]} == {summary.condition_id}
    named = read_condition_keys(project.path)
    assert named[summary.condition_id].construct_variant == "600 nM tRNA"
    assert summary.condition_id not in validate_conditions(project.path).dangling
    # The file name's condition stays as the provisional one, which movie A has too.
    old = rows[[_text(m) != summary.movie_id for m in rows["movie_id"]]]
    assert {_text(c) for c in new["condition_id_provisional"]} == {
        _text(c) for c in old["condition_id_provisional"]
    }
    record = read_movie_metadata(project.path)[summary.movie_id]
    assert (record.frame_time, record.frame_time_origin, record.frame_time_verified) == (
        0.25,
        "user",
        False,
    )


def test_a_movie_of_the_project_gets_a_new_generation_and_its_reconciliation(
    session, tmp_path
) -> None:
    project, guard = session
    before = _read(project.path)["molecules"]
    keys = [_text(k) for k in before["molecule_key"]]
    project.accept(keys[0])
    movie = tmp_path / "Bla_UCKOPSB_T-box_35pM_tRNA_600nM_010.tif"
    movie_id = held_movie_id(project.path, movie)
    assert movie_id is not None

    result = publish_into_project(
        _request(movie, project.path, condition="another name", frame_time=9.0),
        publish_guard=guard,
    )

    assert not result.appended
    assert result.summary.movie_id == movie_id
    counts = result.reconciliation.counts
    assert (counts.carried, counts.new, counts.lost) == (len(keys), 0, 0)
    after = _read(project.path)
    assert len(after["movies"]) == 1
    label = {_text(m["molecule_key"]): int(m["curation_label"]) for m in after["molecules"]}
    assert label == {key: int(key == keys[0]) for key in keys}
    # The condition and the frame time belong to the movie, so the request's are not used.
    assert set(after["molecules"]["condition_id"]) == set(before["condition_id"])
    assert read_movie_metadata(project.path)[movie_id].frame_time_origin == "unknown"


def test_a_lock_lost_during_the_run_leaves_the_project_as_it_was(
    session, tmp_path, monkeypatch
) -> None:
    project, guard = session
    before = project.path.read_bytes()
    real = project_extract._run_pipeline

    def pipeline(*args, **kwargs):  # noqa: ANN002, ANN003, ANN202 - mirrors the core's
        extracted = real(*args, **kwargs)
        _steal_and_release(project)
        return extracted

    monkeypatch.setattr(project_extract, "_run_pipeline", pipeline)
    with pytest.raises(CommandFailed, match="lock"):
        publish_into_project(_request(_movie_b(tmp_path), project.path), publish_guard=guard)

    assert project.path.read_bytes() == before
    _no_stage_left(project.path)


def test_a_lock_that_is_gone_refuses_before_the_movie_is_read(
    session, tmp_path, monkeypatch
) -> None:
    project, guard = session
    _steal_and_release(project)

    def pipeline(*_args, **_kwargs):  # noqa: ANN002, ANN003, ANN202
        raise AssertionError("the movie was read")

    monkeypatch.setattr(project_extract, "_run_pipeline", pipeline)
    with pytest.raises(CommandFailed, match="lock"):
        publish_into_project(_request(_movie_b(tmp_path), project.path), publish_guard=guard)


def test_the_feature_values_cover_every_molecule_of_the_grown_project(session, tmp_path) -> None:
    project, guard = session

    result = publish_into_project(
        _request(_movie_b(tmp_path), project.path), publish_guard=guard, compute_features=True
    )

    assert result.feature_error == ""
    assert result.n_feature_values == len(_read(project.path)["molecules"])
    assert feature_coverage(project.path).complete


def test_a_lock_lost_after_the_publish_keeps_the_movie_and_says_why(
    session, tmp_path, monkeypatch
) -> None:
    project, guard = session
    from tether.services import feature_values

    real = feature_values.compute_feature_values

    def compute(*args, **kwargs):  # noqa: ANN002, ANN003, ANN202
        _steal_and_release(project)
        return real(*args, **kwargs)

    monkeypatch.setattr(feature_values, "compute_feature_values", compute)
    result = publish_into_project(
        _request(_movie_b(tmp_path), project.path), publish_guard=guard, compute_features=True
    )

    assert result.n_feature_values is None
    assert "lock" in result.feature_error
    assert len(_read(project.path)["movies"]) == 2
    with h5py.File(project.path, "r") as f:
        assert "table" not in f.get("features", {})


@pytest.mark.parametrize("field", ["overwrite", "count_only"])
def test_a_request_that_is_no_publish_is_refused(session, tmp_path, field) -> None:
    project, guard = session
    before = project.path.read_bytes()
    with pytest.raises(RequestRefused):
        publish_into_project(
            _request(_movie_b(tmp_path), project.path, **{field: True}), publish_guard=guard
        )
    assert project.path.read_bytes() == before


def test_a_condition_name_that_cannot_be_recorded_appends_nothing(session, tmp_path) -> None:
    project, guard = session
    before = project.path.read_bytes()
    with pytest.raises(CommandFailed, match="condition must be a name"):
        publish_into_project(
            _request(_movie_b(tmp_path), project.path, condition="  "), publish_guard=guard
        )
    assert project.path.read_bytes() == before


def test_a_project_holds_a_movie_by_its_content_not_its_name(session, tmp_path) -> None:
    project, _guard = session
    copy = tmp_path / "copy.tif"
    copy.write_bytes(_movie_a(tmp_path).read_bytes())
    assert held_movie_id(project.path, copy) is not None
    assert held_movie_id(project.path, _movie_b(tmp_path)) is None
    assert held_movie_id(tmp_path / "absent.tether", copy) is None


def test_a_project_without_the_raw_layers_of_its_molecules_takes_no_movie(
    session, tmp_path
) -> None:
    project, _guard = session
    assert no_movie_reason(project.path) is None
    with h5py.File(project.path, "r+") as f:
        del f["traces/donor_raw"]
    reason = no_movie_reason(project.path)
    assert reason.startswith("experiment.tether does not hold the raw traces and image patches")
    # A file that cannot be read is no such project: the extraction says what is wrong with it.
    assert no_movie_reason(tmp_path / "missing.tether") is None
