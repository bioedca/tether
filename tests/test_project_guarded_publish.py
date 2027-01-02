# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""The success path of the guarded stage-and-publish writers (#727).

With a ``write_guard``, the leakage, gamma, corrected-FRET and idealization writers
build their update in a sibling copy of the project and publish it with one
``os.replace`` after a last ownership check (``tether.project._guarded_publish`` and
``write_idealization_model``). ``run_batch`` takes this path when it overwrites under
``policy="fail"``. The older tests only make the guard refuse. These tests let the
guard pass and then read the result back from the canonical project, so a lost
publish step fails here (PRJ-F1, PRJ-F2). A guarded run must leave the canonical
file exactly as the in-place run does, so each test runs the same writer on a twin
store without a guard and compares the two.

The photobleach writer is not staged on its own: it writes its two columns in place,
after a second ownership check. Its tests check that a refusal at either check leaves
the canonical columns unchanged (PRJ-F3).

A guarded ``run_correct_stage`` stages once for all four passes (#258): one copy, one
publish, every writer's own ownership checks kept, and nothing published when a pass
or the last check fails.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import threading
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace

import pytest

pytest.importorskip("numpy")
pytest.importorskip("h5py")

import h5py  # noqa: E402
import numpy as np  # noqa: E402

from test_deposits import ApprovalBeside  # noqa: E402
from test_project_append import (  # noqa: E402, PLC2701
    _MAT,
    _movie_a,
    _movie_b,
    _options,
    _recon_movie,
)
from test_project_correct import _build_store as _correct_store  # noqa: E402, PLC2701
from test_project_correct import _set_factors  # noqa: E402, PLC2701
from test_project_gamma import _build_store as _gamma_traces_store  # noqa: E402, PLC2701
from test_project_gamma import _gamma_store  # noqa: E402, PLC2701
from test_project_gamma import _step_trace as _gamma_step_trace  # noqa: E402, PLC2701
from test_project_idealize import _build_store as _idealize_store  # noqa: E402, PLC2701
from test_project_idealize import _make_runner  # noqa: E402, PLC2701
from test_project_idealize import _step_trace as _idealize_step_trace  # noqa: E402, PLC2701
from test_project_leakage import _cohort_store  # noqa: E402, PLC2701
from test_project_photobleach import _build_store as _photobleach_store  # noqa: E402, PLC2701
from test_project_photobleach import _traces_with_known_bleach  # noqa: E402, PLC2701
from tether.imaging.extract import read_molecules  # noqa: E402
from tether.io.deeplasi import read_deeplasi_mat  # noqa: E402
from tether.io.tdat import TdatCorrections  # noqa: E402
from tether.project import (  # noqa: E402
    Project,
    _guarded_publish,
    correction_states,
    features,
    lock,
    sources,
)
from tether.project.batch import (  # noqa: E402
    POLICY_FAIL,
    STAGE_CORRECT,
    STAGE_EXTRACT,
    STAGE_IDEALIZE,
    STATUS_DONE,
    MovieJob,
    run_batch,
    run_correct_stage,
)
from tether.project.correct import METHOD_CORRECTED, compute_corrected_fret  # noqa: E402
from tether.project.extract import (  # noqa: E402
    add_movie_to_project,
    extract_movie,
    reextract_movie,
)
from tether.project.gamma import compute_gamma  # noqa: E402
from tether.project.idealize import (  # noqa: E402
    idealize_molecules,
    list_idealizations,
    read_idealization,
)
from tether.project.leakage import compute_leakage_alpha  # noqa: E402
from tether.project.photobleach import compute_photobleach  # noqa: E402
from tether.project.reconstruct import (  # noqa: E402
    add_reconstruction_to_project,
    reconstruct_project,
)

_CORRECTION_COLUMNS = (
    "bleach_frames",
    "analysis_window",
    "alpha",
    "gamma",
    "correction_method",
    "correction_confidence",
)


class _PassingGuard:
    """An ownership check that always passes and notes whether a staged sibling exists."""

    def __init__(self, project: Path, label: str) -> None:
        self._folder = project.parent
        self._pattern = f".{project.name}.*.{label}.tmp"
        self.calls = 0
        self.saw_stage = False

    def __call__(self) -> None:
        self.calls += 1
        if self.stages_left():
            self.saw_stage = True

    def stages_left(self) -> list[Path]:
        return list(self._folder.glob(self._pattern))


def _twin(tmp_path: Path, build: Callable[[Path], object]) -> tuple[Path, Path]:
    """Build the same store twice: one for the guarded run, one for the in-place run."""
    paths = []
    for name in ("guarded", "in_place"):
        folder = tmp_path / name
        folder.mkdir()
        path = folder / "x.tether"
        build(path)
        paths.append(path)
    return paths[0], paths[1]


def _column(path: Path, name: str) -> np.ndarray:
    return np.asarray(read_molecules(path)[name])


def _assert_same_columns(guarded: Path, in_place: Path, names: tuple[str, ...]) -> None:
    for name in names:
        np.testing.assert_array_equal(_column(guarded, name), _column(in_place, name), err_msg=name)


def _assert_same_stamp(guarded: Path, in_place: Path, group: str) -> None:
    """The guarded run published the same ``/settings/<group>`` as the in-place run."""
    with h5py.File(guarded, "r") as g, h5py.File(in_place, "r") as p:
        assert group in g["settings"], f"/settings/{group} was not published"
        published = dict(g["settings"][group].attrs)
        expected = dict(p["settings"][group].attrs)
    expected.pop("created_utc", None)
    published.pop("created_utc", None)
    assert sorted(published) == sorted(expected)
    for key, value in expected.items():
        np.testing.assert_array_equal(published[key], value, err_msg=key)


# --- PRJ-F1: leakage, gamma and corrected FRET ------------------------------


def test_guarded_leakage_publishes_alpha_and_stamp(tmp_path: Path) -> None:
    guarded, in_place = _twin(tmp_path, lambda p: _cohort_store(p, n_mol=12, alpha=0.1))
    guard = _PassingGuard(guarded, "leakage")

    summary = compute_leakage_alpha(guarded, write_guard=guard)
    expected = compute_leakage_alpha(in_place)

    assert summary.applied is True
    assert summary.alpha == expected.alpha
    assert guard.saw_stage
    assert not guard.stages_left()
    assert np.all(np.isfinite(_column(guarded, "alpha")))
    _assert_same_columns(guarded, in_place, ("alpha",))
    _assert_same_stamp(guarded, in_place, "leakage")


def test_guarded_gamma_publishes_gamma_and_stamp(tmp_path: Path) -> None:
    guarded, in_place = _twin(tmp_path, lambda p: _gamma_store(p, n_mol=12))
    guard = _PassingGuard(guarded, "gamma")

    summary = compute_gamma(guarded, write_guard=guard)
    expected = compute_gamma(in_place)

    assert summary.applied is True
    assert summary.gamma == expected.gamma
    assert guard.saw_stage
    assert not guard.stages_left()
    assert np.all(np.isfinite(_column(guarded, "gamma")))
    _assert_same_columns(guarded, in_place, ("gamma",))
    _assert_same_stamp(guarded, in_place, "gamma")


def test_guarded_correction_publishes_methods_and_stamp(tmp_path: Path) -> None:
    def build(path: Path) -> None:
        _correct_store(path, n_mol=6)
        _set_factors(path, alpha=0.09, gamma=1.2)

    guarded, in_place = _twin(tmp_path, build)
    guard = _PassingGuard(guarded, "correction")

    summary = compute_corrected_fret(guarded, write_guard=guard)
    compute_corrected_fret(in_place)

    assert summary.n_corrected == 6
    assert guard.saw_stage
    assert not guard.stages_left()
    assert [m.decode() for m in _column(guarded, "correction_method")] == [METHOD_CORRECTED] * 6
    _assert_same_columns(guarded, in_place, _CORRECTION_COLUMNS)
    _assert_same_stamp(guarded, in_place, "correction")


def _step_cohort_extract(movie_path, output_path, *, publish_guard=None, **_kwargs):
    """Stand in for extraction: 12 step traces that give alpha, gamma and corrected E."""
    rows = [
        _gamma_step_trace(
            n=120, acceptor_pb=40, donor_pb=100, gamma_true=1.2, alpha=0.1, seed=i + 1
        )
        for i in range(12)
    ]
    donor = np.stack([d for d, _ in rows])
    acceptor = np.stack([a for _, a in rows])
    _gamma_traces_store(Path(output_path), donor, acceptor)
    if publish_guard is not None:
        publish_guard()
    return SimpleNamespace(n_molecules=12, low_confidence_registration=False)


def test_batch_overwrite_publishes_every_guarded_stage(tmp_path: Path) -> None:
    # overwrite + policy="fail" is the batch path that owns the destination lock and
    # passes its nonce check into every writer. Run it with the real correct stage
    # and the real idealize writer (fake sidecar) and compare with in-place runs.
    (tmp_path / "guarded").mkdir()
    (tmp_path / "in_place").mkdir()
    out = tmp_path / "guarded" / "video_010.tether"
    in_place = tmp_path / "in_place" / "video_010.tether"
    jobs = [MovieJob(movie_path=tmp_path / "video_010.tif", output_path=out)]

    summary = run_batch(
        jobs,
        policy=POLICY_FAIL,
        overwrite=True,
        idealize_kwargs={"nstates": 2, "_runner": _make_runner({2: -1.0}, [])},
        _extract=_step_cohort_extract,
    )

    result = summary.results[0]
    statuses = [result.stages[s].status for s in (STAGE_EXTRACT, STAGE_CORRECT, STAGE_IDEALIZE)]
    assert statuses == [STATUS_DONE] * 3
    assert result.ok
    assert "α=0.100" in result.stages[STAGE_CORRECT].detail
    assert lock.read_lock(out) is None

    _step_cohort_extract(None, in_place)
    run_correct_stage(in_place)
    expected = idealize_molecules(in_place, nstates=2, _runner=_make_runner({2: -1.0}, []))

    assert [m.decode() for m in _column(out, "correction_method")] == [METHOD_CORRECTED] * 12
    _assert_same_columns(out, in_place, _CORRECTION_COLUMNS)
    for group in ("leakage", "gamma", "correction"):
        _assert_same_stamp(out, in_place, group)
    model = read_idealization(out, "vbconhmm")
    assert model.molecule_keys == expected.molecule_keys
    assert model.input_hashes == expected.input_hashes
    np.testing.assert_array_equal(model.state_paths, expected.state_paths)
    assert not [p.name for p in out.parent.iterdir() if p.name.endswith(".tmp")]


# --- PRJ-F2: the idealization model -----------------------------------------


def test_guarded_idealization_publishes_the_model(tmp_path: Path) -> None:
    path = tmp_path / "ideal.tether"
    proj, keys = _idealize_store(path, _idealize_step_trace(3, 30), _idealize_step_trace(3, 30))
    guard = _PassingGuard(path, "idealization")

    stored = idealize_molecules(
        proj, nstates=2, write_guard=guard, _runner=_make_runner({2: -1.0}, [])
    )

    assert guard.saw_stage
    assert not guard.stages_left()
    assert list_idealizations(proj) == ["vbconhmm"]
    back = read_idealization(proj, "vbconhmm")
    assert back.molecule_keys == keys == stored.molecule_keys
    assert back.input_hashes == stored.input_hashes
    assert back.nstates == 2
    np.testing.assert_allclose(back.means, stored.means)
    np.testing.assert_array_equal(back.state_paths, stored.state_paths)


def test_guard_refusal_at_publish_keeps_the_previous_model(tmp_path: Path) -> None:
    path = tmp_path / "ideal.tether"
    proj, _ = _idealize_store(path, _idealize_step_trace(3, 30), _idealize_step_trace(3, 30))
    before = idealize_molecules(proj, nstates=2, _runner=_make_runner({2: -1.0}, []))
    pattern = f".{path.name}.*.idealization.tmp"
    refused: list[Path] = []

    def refuse_when_stage_holds_new_model() -> None:
        # Ownership is lost after the new model is complete in the staged copy:
        # this is the last check before the os.replace.
        for stage in path.parent.glob(pattern):
            try:
                with h5py.File(stage, "r") as staged:
                    complete = int(staged["idealization/vbconhmm"].attrs["nstates"]) == 3
            except (OSError, KeyError):
                complete = False
            if complete:
                refused.append(stage)
                raise lock.LockError("destination ownership changed before publish")

    with pytest.raises(lock.LockError, match="before publish"):
        idealize_molecules(
            proj,
            nstates=3,
            overwrite=True,
            write_guard=refuse_when_stage_holds_new_model,
            _runner=_make_runner({3: -1.0}, []),
        )

    assert refused
    after = read_idealization(proj, "vbconhmm")
    assert after.nstates == 2
    np.testing.assert_allclose(after.means, before.means)
    np.testing.assert_array_equal(after.state_paths, before.state_paths)
    assert not list(path.parent.glob(pattern))


# --- PRJ-F3: the photobleach ownership checks --------------------------------


@pytest.mark.parametrize("refuse_on_call", [1, 2], ids=["before-open", "before-table-write"])
def test_photobleach_refusal_leaves_canonical_columns_unchanged(
    tmp_path: Path, refuse_on_call: int
) -> None:
    donor, acceptor, _, _ = _traces_with_known_bleach()
    path = tmp_path / "pb.tether"
    _photobleach_store(path, donor, acceptor)
    before = {name: _column(path, name) for name in ("bleach_frames", "analysis_window")}
    calls = 0

    def lose_ownership() -> None:
        nonlocal calls
        calls += 1
        if calls == refuse_on_call:
            raise lock.LockError("destination ownership changed")

    with pytest.raises(lock.LockError, match="ownership changed"):
        compute_photobleach(path, write_guard=lose_ownership)

    assert calls == refuse_on_call
    for name, value in before.items():
        np.testing.assert_array_equal(_column(path, name), value, err_msg=name)


def test_photobleach_guard_that_passes_writes_the_detector_result(tmp_path: Path) -> None:
    donor, acceptor, _, _ = _traces_with_known_bleach()
    guarded, in_place = _twin(tmp_path, lambda p: _photobleach_store(p, donor, acceptor))
    before = _column(guarded, "bleach_frames")
    calls: list[None] = []

    compute_photobleach(guarded, write_guard=lambda: calls.append(None))
    compute_photobleach(in_place)

    assert len(calls) == 2  # before the store is opened, and before the table write
    assert not np.array_equal(_column(guarded, "bleach_frames"), before)
    _assert_same_columns(guarded, in_place, ("bleach_frames", "analysis_window"))


def test_guarded_write_refuses_a_canonical_file_replaced_meanwhile(tmp_path: Path) -> None:
    """A staged copy of a replaced file is never published over the newer file (#346)."""
    from tether.project._guarded_publish import guarded_project_write
    from tether.project.lock import LockError

    canonical = tmp_path / "p.tether"
    canonical.write_bytes(b"old project")
    newer = tmp_path / "newer.tmp"
    newer.write_bytes(b"newer project")

    with (
        pytest.raises(LockError, match="replaced by another writer"),
        guarded_project_write(canonical, write_guard=lambda: None, label="test") as stage,
    ):
        stage.write_bytes(b"staged from old project")
        newer.replace(canonical)  # an unguarded publisher swaps the inode

    assert canonical.read_bytes() == b"newer project"
    assert list(tmp_path.glob(".p.tether.*.test.tmp")) == []


def _stamp_project(path: Path, version: int) -> None:
    with h5py.File(path, "a") as project:
        project.attrs["schema_version"] = version


def test_failed_migration_backup_does_not_publish_a_partial_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from tether.project import _guarded_publish

    canonical = tmp_path / "p.tether"
    _stamp_project(canonical, 1)
    original = canonical.read_bytes()
    real_copy = _guarded_publish.copy2

    def fail_backup(source: Path, target: Path) -> None:
        if "backup" in target.name:
            target.write_bytes(b"partial copy")
            raise OSError("backup interrupted")
        real_copy(source, target)

    monkeypatch.setattr(_guarded_publish, "copy2", fail_backup)
    with (
        pytest.raises(OSError, match="backup interrupted"),
        _guarded_publish.guarded_project_write(
            canonical, write_guard=lambda: None, label="test"
        ) as stage,
    ):
        _stamp_project(stage, 2)

    assert canonical.read_bytes() == original
    assert list(tmp_path.iterdir()) == [canonical]


@pytest.mark.parametrize("interruption", ["ownership", "canonical"])
def test_refuses_migration_if_the_source_changes_during_backup(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, interruption: str
) -> None:
    from tether.project import _guarded_publish

    canonical = tmp_path / "p.tether"
    _stamp_project(canonical, 1)
    original = canonical.read_bytes()
    real_copy = _guarded_publish.copy2
    ownership_lost = False
    replacement = tmp_path / "replacement.tmp"
    replacement_bytes = b"another writer's project"
    if interruption == "canonical":
        replacement.write_bytes(replacement_bytes)

    def interrupt_backup(source: Path, target: Path) -> None:
        nonlocal ownership_lost
        real_copy(source, target)
        if "backup" in target.name:
            if interruption == "ownership":
                ownership_lost = True
            else:
                replacement.replace(canonical)

    def guard() -> None:
        if ownership_lost:
            raise lock.LockError("lock ownership changed before publish")

    monkeypatch.setattr(_guarded_publish, "copy2", interrupt_backup)
    with (
        pytest.raises(lock.LockError, match="ownership changed|replaced by another writer"),
        _guarded_publish.guarded_project_write(canonical, write_guard=guard, label="test") as stage,
    ):
        _stamp_project(stage, 2)

    expected = original if interruption == "ownership" else replacement_bytes
    assert canonical.read_bytes() == expected
    assert list(tmp_path.iterdir()) == [canonical]


# --- #258: one staged sibling spans the whole correct stage -------------------


def _count_stage_io(monkeypatch: pytest.MonkeyPatch) -> dict[str, int]:
    """Count the copies and publishes ``guarded_project_write`` makes from here on."""
    from tether.project import _guarded_publish  # noqa: PLC0415

    counts = {"copies": 0, "publishes": 0}
    real_copy = _guarded_publish.copy2
    real_replace = _guarded_publish.os.replace

    def copy2(src, dst, *args, **kwargs):
        counts["copies"] += 1
        return real_copy(src, dst, *args, **kwargs)

    def replace(src, dst, *args, **kwargs):
        counts["publishes"] += 1
        return real_replace(src, dst, *args, **kwargs)

    monkeypatch.setattr(_guarded_publish, "copy2", copy2)
    monkeypatch.setattr(_guarded_publish.os, "replace", replace)
    return counts


def _sha256(path: Path) -> str:
    import hashlib  # noqa: PLC0415

    return hashlib.sha256(path.read_bytes()).hexdigest()


def _no_stage_left(path: Path) -> bool:
    return not [p.name for p in path.parent.iterdir() if p.name.endswith(".tmp")]


def test_guarded_correct_stage_copies_once_and_publishes_once(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    guarded, in_place = _twin(tmp_path, lambda p: _step_cohort_extract(None, p))
    guard = _PassingGuard(guarded, "correct-stage")
    counts = _count_stage_io(monkeypatch)

    detail = run_correct_stage(guarded, write_guard=guard)

    # Before #258 each of leakage, gamma and corrected FRET copied and published the
    # whole project on its own: three copies and three publishes.
    assert counts == {"copies": 1, "publishes": 1}
    assert guard.saw_stage
    assert not guard.stages_left()
    assert _no_stage_left(guarded)
    assert "α=0.100" in detail and "12 corrected" in detail

    assert run_correct_stage(in_place) == detail
    assert [m.decode() for m in _column(guarded, "correction_method")] == [METHOD_CORRECTED] * 12
    _assert_same_columns(guarded, in_place, _CORRECTION_COLUMNS)
    for group in ("leakage", "gamma", "correction"):
        _assert_same_stamp(guarded, in_place, group)


def test_guarded_correct_stage_keeps_every_writer_guard_check(tmp_path: Path) -> None:
    # The single stage must not drop any ownership check a writer makes on its own:
    # every pass still checks before it touches the file and before it persists.
    path = tmp_path / "x.tether"
    _step_cohort_extract(None, path)
    calls: list[None] = []

    run_correct_stage(path, write_guard=lambda: calls.append(None))

    # photobleach 2; leakage, gamma, corrected FRET 2 each in the sibling plus 2
    # nested-stage checks each; the enclosing stage 4 (before and after the
    # copy, and before and after reading the migration stamps).
    assert len(calls) == 18


def test_guarded_correct_stage_failure_publishes_no_pass(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # A pass that raises part-way through discards the whole stage: the canonical
    # project is byte-for-byte what it was, photobleach and leakage included. Before
    # #258 the photobleach columns (in place) and the leakage alpha (its own publish)
    # had already reached the canonical file when gamma failed.
    from tether.project import gamma as gamma_module  # noqa: PLC0415

    path = tmp_path / "x.tether"
    _step_cohort_extract(None, path)
    before = _sha256(path)

    def gamma_fails(*_args, **_kwargs):
        raise RuntimeError("gamma pass failed")

    monkeypatch.setattr(gamma_module, "compute_gamma", gamma_fails)
    with pytest.raises(RuntimeError, match="gamma pass failed"):
        run_correct_stage(path, write_guard=lambda: None)

    assert _sha256(path) == before
    assert _no_stage_left(path)


def test_guard_refusal_at_correct_stage_publish_keeps_canonical(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from tether.project import correct as correct_module  # noqa: PLC0415

    path = tmp_path / "x.tether"
    _step_cohort_extract(None, path)
    before = _sha256(path)
    counts = _count_stage_io(monkeypatch)
    lost = False
    real_corrected = correct_module.compute_corrected_fret

    def corrected_then_lose_ownership(*args, **kwargs):
        nonlocal lost
        result = real_corrected(*args, **kwargs)
        lost = True  # every pass is complete in the sibling; the publish is next
        return result

    def guard() -> None:
        if lost:
            raise lock.LockError("destination ownership changed before publish")

    monkeypatch.setattr(correct_module, "compute_corrected_fret", corrected_then_lose_ownership)
    with pytest.raises(lock.LockError, match="before publish"):
        run_correct_stage(path, write_guard=guard)

    assert counts == {"copies": 1, "publishes": 0}
    assert _sha256(path) == before
    assert _no_stage_left(path)


def test_nested_guarded_write_reuses_the_enclosing_stage(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from tether.io.schema import create_project  # noqa: PLC0415
    from tether.project import _guarded_publish  # noqa: PLC0415
    from tether.project._guarded_publish import guarded_project_write  # noqa: PLC0415

    path = create_project(tmp_path / "x.tether")
    other = create_project(tmp_path / "other.tether")
    original = path.read_bytes()
    counts = _count_stage_io(monkeypatch)
    calls: list[None] = []

    def guard() -> None:
        calls.append(None)

    with guarded_project_write(path, write_guard=guard, label="outer") as stage:
        assert stage != path
        with guarded_project_write(stage, write_guard=guard, label="inner") as inner:
            assert inner == stage  # in place: no second copy, no second publish
            with h5py.File(inner, "r+") as f:
                f.attrs["updated"] = True
        # A different project inside the same stage still gets a stage of its own.
        with guarded_project_write(other, write_guard=guard, label="inner") as own:
            assert own not in (other, stage)
        assert path.read_bytes() == original  # nothing published before the outer exit

    with h5py.File(path, "r") as f:
        assert bool(f.attrs["updated"])
    assert counts == {"copies": 2, "publishes": 2}
    assert len(calls) == 4 + 2 + 4
    # Once published, the old sibling path is not treated as staged any more.
    assert _guarded_publish._ACTIVE_STAGES.get() == frozenset()
    assert _no_stage_left(path)


@pytest.mark.parametrize("failure_target", ["canonical", "stage"])
def test_guarded_migration_requires_readable_schema_stamps(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, failure_target: str
) -> None:
    from tether.io.schema import create_project
    from tether.project._guarded_publish import guarded_project_write  # noqa: PLC2701

    project = create_project(tmp_path / "migration.tether")
    with h5py.File(project, "r+") as f:
        f.attrs["schema_version"] = 1
    original = project.read_bytes()
    open_file = h5py.File

    with (
        pytest.raises(OSError, match="stamp read failed"),
        guarded_project_write(project, write_guard=lambda: None, label="generation") as stage,
    ):
        with open_file(stage, "r+") as f:
            f.attrs["schema_version"] = 2
        target = project if failure_target == "canonical" else stage

        def fail_stamp(path, mode, *args, **kwargs):
            if mode == "r" and path == target:
                raise OSError("stamp read failed")
            return open_file(path, mode, *args, **kwargs)

        monkeypatch.setattr(h5py, "File", fail_stamp)

    assert project.read_bytes() == original
    assert not list(tmp_path.glob("*backup*"))


def test_guarded_publish_rechecks_ownership_after_same_version_stamp_reads(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from tether.io.schema import create_project
    from tether.project._guarded_publish import guarded_project_write  # noqa: PLC2701

    project = create_project(tmp_path / "replaced.tether")
    original = project.read_bytes()
    open_file = h5py.File
    lost_ownership = False

    def guard() -> None:
        if lost_ownership:
            raise lock.LockError("writer lock lost while reading the stamp")

    with (
        pytest.raises(lock.LockError, match="writer lock lost"),
        guarded_project_write(project, write_guard=guard, label="correction") as stage,
    ):
        with open_file(stage, "r+") as f:
            f.attrs["staged_change"] = True

        def note_stamp_read(path, mode, *args, **kwargs):
            nonlocal lost_ownership
            if mode == "r" and path == stage:
                lost_ownership = True
            return open_file(path, mode, *args, **kwargs)

        monkeypatch.setattr(h5py, "File", note_stamp_read)

    assert project.read_bytes() == original


def test_a_stage_is_a_guarded_stage_only_until_its_publish(tmp_path: Path) -> None:
    """#1868: the writers that raise a stamp ask this, so it must name only live stages."""
    from tether.io.schema import create_project  # noqa: PLC0415
    from tether.project._guarded_publish import (  # noqa: PLC0415
        guarded_project_write,
        is_guarded_stage,
    )

    project = create_project(tmp_path / "p.tether")
    assert not is_guarded_stage(project)
    with guarded_project_write(project, write_guard=None, label="unguarded") as in_place:
        assert in_place == project
        assert not is_guarded_stage(in_place)  # the in-place path keeps no copy
    with guarded_project_write(project, write_guard=lambda: None, label="outer") as stage:
        assert is_guarded_stage(stage)
        assert is_guarded_stage(str(stage))
        assert not is_guarded_stage(project)
        with guarded_project_write(stage, write_guard=lambda: None, label="inner") as inner:
            assert inner == stage
            assert is_guarded_stage(inner)
        assert is_guarded_stage(stage)  # the enclosing write still owns its publish
    assert not is_guarded_stage(stage)
    assert _no_stage_left(project)


# --- #1720: a steal started after the publish check waits for the replace ----

#: Another process that steals the lock on a line from stdin and prints its new nonce.
#: It prints ``stealing`` as its steal reaches the lifecycle guard of ``<file>.lock``, so the
#: test knows the steal is running before it watches whether the steal waits.
_THIEF_SCRIPT = """
import sys
from contextlib import contextmanager
from tether.project import lock

project = sys.argv[1]
real_guard = lock._lifecycle_guard
announced = []

@contextmanager
def announcing_guard(lp):
    if lp == lock.lock_path(project) and not announced:
        announced.append(True)
        print("stealing", flush=True)
    with real_guard(lp):
        yield

lock._lifecycle_guard = announcing_guard
print("ready", flush=True)
sys.stdin.readline()
new, _ = lock.steal_lock(project)
print(new.nonce, flush=True)
"""

_EXISTING = b"existing project"


class _Thief:
    """A second process that steals ``destination``'s lock once the publish check has passed.

    ``guard(check)`` wraps a lock check: after ``check`` passes, the thief is told to steal,
    the guard waits until the steal has reached the lock's lifecycle guard, and then pauses,
    so a steal that is free to run finishes before the replace. The ``os.replace`` onto
    ``destination`` notes whether the thief is still running (its steal waiting) and which
    nonce the lock carries at that moment.
    """

    def __init__(self, destination: Path) -> None:
        self.destination = destination
        self.at_replace: list[tuple[bool, str | None]] = []
        self.stolen = ""
        self.errors = ""
        self._signalled = False
        self._done = False
        self._process = subprocess.Popen(  # noqa: S603 - the test's own interpreter and script
            [sys.executable, "-c", _THIEF_SCRIPT, str(destination)],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        assert self._process.stdout is not None
        line = self._process.stdout.readline().strip()
        if line != "ready":
            self.kill()
            raise AssertionError(f"the thief did not start: {self.errors}")

    def guard(self, check: Callable[[], None], *, skip: int = 0) -> Callable[[], None]:
        """Wrap ``check`` so that the thief steals once it has passed ``skip`` + 1 times."""
        passes = 0

        def signalling_check() -> None:
            nonlocal passes
            check()
            passes += 1
            if passes > skip and not self._signalled:
                self._signalled = True
                assert self._process.stdin is not None
                self._process.stdin.write("\n")
                self._process.stdin.flush()
                stealing = self._read_line(timeout=30)
                assert stealing == "stealing", f"the steal did not start: {stealing!r}"
                # A steal that can run now has the time to finish before the replace.
                time.sleep(1.0)

        return signalling_check

    def watch_replace(self, monkeypatch: pytest.MonkeyPatch) -> None:
        real_replace = os.replace

        def replace(src, dst, *args, **kwargs):
            if Path(dst) == self.destination:
                current = lock.read_lock(self.destination)
                self.at_replace.append(
                    (self._process.poll() is None, None if current is None else current.nonce)
                )
            real_replace(src, dst, *args, **kwargs)

        monkeypatch.setattr(os, "replace", replace)

    def _read_line(self, *, timeout: float) -> str:
        """Read one line of the thief's output, waiting at most ``timeout`` seconds."""
        assert self._process.stdout is not None
        stdout = self._process.stdout
        lines: list[str] = []
        reader = threading.Thread(target=lambda: lines.append(stdout.readline()), daemon=True)
        reader.start()
        reader.join(timeout)
        return lines[0].strip() if lines else ""

    def finish(self) -> int:
        returncode = self._process.wait(timeout=30)
        assert self._process.stdout is not None
        self.stolen = self._process.stdout.read().strip()
        self._close()
        return returncode

    def kill(self) -> None:
        if self._done:
            return
        if self._process.poll() is None:
            self._process.kill()
        self._process.wait(timeout=30)
        self._close()

    def _close(self) -> None:
        if self._process.stderr is not None:
            self.errors += self._process.stderr.read()
        for stream in (self._process.stdin, self._process.stdout, self._process.stderr):
            if stream is not None:
                stream.close()
        self._done = True


def _publish_a_staged_project(tmp_path: Path, out: Path, guard: Callable[[], None]) -> None:
    from tether.io.schema import create_project
    from tether.project._guarded_publish import publish_staged_project

    stage = create_project(tmp_path / ".dest.tether.stage.tmp")
    publish_staged_project(stage, out, publish_guard=guard)


def _extract_a_movie(tmp_path: Path, out: Path, guard: Callable[[], None] | None) -> None:
    for module in ("scipy", "skimage", "tifffile"):
        pytest.importorskip(module)
    from test_extract_cli import _WINDOW, _make_movie  # noqa: PLC0415, PLC2701
    from tether.project.extract import ExtractOptions, extract_movie

    movie = _make_movie(tmp_path)
    options = ExtractOptions(window=_WINDOW)
    extract_movie(movie, out, options=options, overwrite=guard is not None, publish_guard=guard)


def _reconstruct_a_project(tmp_path: Path, out: Path, guard: Callable[[], None] | None) -> None:
    from test_reconstruct import _MAT, _movie_meta  # noqa: PLC0415, PLC2701
    from tether.io.deeplasi import read_deeplasi_mat
    from tether.project.reconstruct import reconstruct_project

    export = read_deeplasi_mat(_MAT)
    movie = _movie_meta(export.n_frames)
    reconstruct_project(
        out, export=export, movie=movie, overwrite=guard is not None, publish_guard=guard
    )


def _import_an_analysis_only_project(
    tmp_path: Path, out: Path, guard: Callable[[], None] | None
) -> None:
    from test_analysis_import import _SMD4  # noqa: PLC0415, PLC2701
    from tether.idealize import read_smd
    from tether.project.analysis_import import import_analysis_only_project

    import_analysis_only_project(
        out,
        source=read_smd(_SMD4),
        source_name=_SMD4.name,
        overwrite=guard is not None,
        publish_guard=guard,
    )


@pytest.mark.parametrize(
    "publish",
    [
        _publish_a_staged_project,
        _extract_a_movie,
        _reconstruct_a_project,
        _import_an_analysis_only_project,
    ],
    ids=["publish_staged_project", "extract_movie", "reconstruct_project", "analysis_import"],
)
def test_a_steal_started_after_the_publish_check_waits_for_the_replace(
    publish: Callable[[Path, Path, Callable[[], None]], None],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The check and the replace run inside the lock's lifecycle guard (#1720, ADR-0112).

    The thief is told to steal just after the check passed, and the guard then pauses.
    A publish that ran the check outside ``holding`` lets the steal finish in that pause,
    and the replace then lands on a project the thief holds.
    """
    out = tmp_path / "dest.tether"
    out.write_bytes(_EXISTING)
    lock_dir = lock.user_lock_dir()
    thief = _Thief(out)
    try:
        with lock.publish_lock(out) as check:
            held = lock.read_lock(out)
            assert held is not None
            with monkeypatch.context() as patches:
                thief.watch_replace(patches)
                publish(tmp_path, out, thief.guard(check))
            # The release that follows still runs in the test's own lock directory (#1759).
            assert lock.user_lock_dir() == lock_dir
        returncode = thief.finish()
    finally:
        thief.kill()

    assert thief.at_replace == [(True, held.nonce)], (
        f"the steal did not wait for the replace: {thief.errors}"
    )
    assert returncode == 0, thief.errors
    # The project was published while the lock was this publish's; the steal came after.
    assert out.read_bytes() != _EXISTING
    after = lock.read_lock(out)
    assert after is not None
    assert after.nonce == thief.stolen


def test_a_steal_waits_for_the_replace_of_a_reserved_name(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Without hard links, the new-path publish also checks and replaces inside ``holding``."""
    from tether.io.schema import create_project
    from tether.project import _guarded_publish

    out = tmp_path / "dest.tether"
    stage = create_project(tmp_path / ".dest.tether.stage.tmp")
    staged = stage.read_bytes()
    real_publish_lock = _guarded_publish.publish_lock

    def no_links(src, dst, *args, **kwargs):
        raise OSError(1, "Operation not permitted")

    thief = _Thief(out)
    held: list[str] = []

    @contextmanager
    def signalling_publish_lock(path, **kwargs):
        with real_publish_lock(path, **kwargs) as check:
            current = lock.read_lock(path)
            assert current is not None
            held.append(current.nonce)
            yield thief.guard(check)

    try:
        with monkeypatch.context() as patches:
            patches.setattr(os, "link", no_links)
            patches.setattr(_guarded_publish, "publish_lock", signalling_publish_lock)
            thief.watch_replace(patches)
            _guarded_publish.publish_staged_project(stage, out, publish_guard=None)
        returncode = thief.finish()
    finally:
        thief.kill()

    assert thief.at_replace == [(True, held[0])], (
        f"the steal did not wait for the replace: {thief.errors}"
    )
    assert returncode == 0, thief.errors
    assert out.read_bytes() == staged
    after = lock.read_lock(out)
    assert after is not None
    assert after.nonce == thief.stolen


@pytest.mark.parametrize("record", ["missing", "corrupt"])
def test_a_guard_without_a_readable_lock_record_runs_and_is_refused(
    record: str, tmp_path: Path
) -> None:
    """No record to hold: the guard still runs, and one that passes is refused (#1720)."""
    from tether.io.schema import create_project
    from tether.project._guarded_publish import publish_staged_project

    out = tmp_path / "dest.tether"
    out.write_bytes(_EXISTING)
    if record == "corrupt":
        lock.lock_path(out).write_text("{not json", encoding="utf-8")
    stage = create_project(tmp_path / ".dest.tether.stage.tmp")
    calls: list[str] = []

    with pytest.raises(lock.LockError, match="ownership changed before publish"):
        publish_staged_project(stage, out, publish_guard=lambda: calls.append("guard"))

    assert calls == ["guard"]
    assert out.read_bytes() == _EXISTING
    assert stage.exists()


def test_a_steal_before_the_publish_fails_the_guard_inside_holding(tmp_path: Path) -> None:
    """A steal that landed before the lock was read fails the check, not the replace (#1720)."""
    from tether.io.schema import create_project
    from tether.project._guarded_publish import publish_staged_project

    out = tmp_path / "dest.tether"
    out.write_bytes(_EXISTING)
    stage = create_project(tmp_path / ".dest.tether.stage.tmp")
    identity = lock.file_identity(stage)

    with lock.publish_lock(out) as check:
        thief = _Thief(out)
        try:
            thief.guard(lambda: None)()  # the steal runs now, before the publish
            returncode = thief.finish()
        finally:
            thief.kill()
        assert returncode == 0, thief.errors
        with pytest.raises(lock.LockError, match="ownership changed"):
            publish_staged_project(stage, out, publish_guard=check)

    assert out.read_bytes() == _EXISTING
    assert stage.exists()
    current = lock.read_lock(out)
    assert current is not None
    assert current.nonce == thief.stolen
    if identity is not None:
        # The record written for the stage under the thief's nonce is removed again.
        assert not lock._identity_record_path(identity).exists()


# --- #1744: the staged guarded write checks and replaces inside the lifecycle guard ---


def test_a_steal_after_the_last_check_of_a_staged_write_waits_for_the_replace(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The last check and the replace of ``guarded_project_write`` run inside ``holding`` (#1744).

    The guard passes on entry, after the copy and before the migration step; the thief is told
    to steal on its fourth pass, the last check before the replace. A write that ran that check
    outside ``holding`` lets the steal finish in the pause, and the staged copy then replaces a
    project that the thief holds.
    """
    from tether.io.schema import create_project
    from tether.project._guarded_publish import guarded_project_write

    out = create_project(tmp_path / "dest.tether")
    lock_dir = lock.user_lock_dir()
    thief = _Thief(out)
    try:
        with lock.publish_lock(out) as check:
            held = lock.read_lock(out)
            assert held is not None
            with monkeypatch.context() as patches:
                thief.watch_replace(patches)
                guard = thief.guard(check, skip=3)
                with (
                    guarded_project_write(out, write_guard=guard, label="steal") as stage,
                    h5py.File(stage, "r+") as f,
                ):
                    f.attrs["staged_change"] = True
            # The release that follows still runs in the test's own lock directory (#1759).
            assert lock.user_lock_dir() == lock_dir
        returncode = thief.finish()
    finally:
        thief.kill()

    assert thief.at_replace == [(True, held.nonce)], (
        f"the steal did not wait for the replace: {thief.errors}"
    )
    assert returncode == 0, thief.errors
    with h5py.File(out, "r") as f:
        assert bool(f.attrs["staged_change"])
    after = lock.read_lock(out)
    assert after is not None
    assert after.nonce == thief.stolen
    assert _no_stage_left(out)


def test_a_staged_write_with_no_lock_record_publishes_on_its_guard_alone(
    tmp_path: Path,
) -> None:
    """With no ``<file>.lock`` there is no lock to hold: the guard runs, then the replace."""
    from tether.io.schema import create_project
    from tether.project._guarded_publish import guarded_project_write

    out = create_project(tmp_path / "dest.tether")
    guard = _PassingGuard(out, "unlocked")

    with (
        guarded_project_write(out, write_guard=guard, label="unlocked") as stage,
        h5py.File(stage, "r+") as f,
    ):
        f.attrs["staged_change"] = True

    assert guard.calls == 4
    assert not lock.lock_path(out).exists()
    with h5py.File(out, "r") as f:
        assert bool(f.attrs["staged_change"])
    assert guard.stages_left() == []


def test_a_staged_write_over_a_corrupt_lock_record_is_refused(tmp_path: Path) -> None:
    """A corrupt record names no owner to hold: the guard runs, and one that passes is refused."""
    from tether.io.schema import create_project
    from tether.project._guarded_publish import guarded_project_write

    out = create_project(tmp_path / "dest.tether")
    lock.lock_path(out).write_text("{not json", encoding="utf-8")
    before = _sha256(out)
    guard = _PassingGuard(out, "corrupt")

    with (
        pytest.raises(lock.LockError, match="ownership changed before publish"),
        guarded_project_write(out, write_guard=guard, label="corrupt") as stage,
        h5py.File(stage, "r+") as f,
    ):
        f.attrs["staged_change"] = True

    assert guard.calls == 4
    assert _sha256(out) == before
    assert guard.stages_left() == []


# --- #1862: the idealization writer checks and replaces inside the lifecycle guard ---


def test_a_steal_after_the_last_check_of_the_idealization_write_waits_for_the_replace(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The last check and the replace of ``write_idealization_model`` run inside ``holding``.

    The guard passes on entry, after the copy, before the write and before the swap; the thief
    is told to steal on its fifth pass, the last check before the replace (#1862). A writer that
    ran that check outside ``holding`` lets the steal finish in the pause, and the staged copy
    then replaces a project that the thief holds.
    """
    path = tmp_path / "ideal.tether"
    proj, keys = _idealize_store(path, _idealize_step_trace(3, 30), _idealize_step_trace(3, 30))
    thief = _Thief(path)
    try:
        with lock.publish_lock(path) as check:
            held = lock.read_lock(path)
            assert held is not None
            thief.watch_replace(monkeypatch)
            idealize_molecules(
                proj,
                nstates=2,
                write_guard=thief.guard(check, skip=4),
                _runner=_make_runner({2: -1.0}, []),
            )
            monkeypatch.undo()
        returncode = thief.finish()
    finally:
        thief.kill()

    assert thief.at_replace == [(True, held.nonce)], (
        f"the steal did not wait for the replace: {thief.errors}"
    )
    assert returncode == 0, thief.errors
    assert read_idealization(proj, "vbconhmm").molecule_keys == keys
    after = lock.read_lock(path)
    assert after is not None
    assert after.nonce == thief.stolen
    assert _no_stage_left(path)


@pytest.mark.parametrize("record", ["missing", "corrupt"])
def test_a_guarded_idealization_write_without_a_readable_lock_record(
    record: str, tmp_path: Path
) -> None:
    """With no ``<file>.lock`` the guard runs and the model publishes; a corrupt one is refused.

    A corrupt record names no owner to hold, so a guard that passes anyway is refused (#1862).
    """
    from tether.io.schema import create_project
    from tether.project.idealize import write_idealization_model

    path = create_project(tmp_path / "ideal.tether")
    if record == "corrupt":
        lock.lock_path(path).write_text("{not json", encoding="utf-8")
    before = _sha256(path)
    guard = _PassingGuard(path, "idealization")

    def write() -> None:
        write_idealization_model(
            path,
            model_name="vbconhmm",
            model_type="vb",
            nstates=1,
            dtype="FRET",
            means=np.array([0.5]),
            variances=None,
            tmatrix=None,
            norm_tmatrix=None,
            elbo=None,
            idealized=np.full((1, 10), 0.5),
            state_paths=np.zeros((1, 10), dtype="int64"),
            molecule_keys=["k0"],
            molecule_ids=["i0"],
            input_hashes=["h0"],
            intensity_quantity="corrected",
            selected_by="fixed",
            elbo_by_nstates=None,
            app_version="0",
            created_utc="2026-01-01T00:00:00+00:00",
            overwrite=False,
            write_guard=guard,
        )

    if record == "missing":
        write()
        assert list_idealizations(path) == ["vbconhmm"]
    else:
        with pytest.raises(lock.LockError, match="ownership changed before publish"):
            write()
        assert _sha256(path) == before
    assert guard.calls == 5
    assert guard.stages_left() == []


# --- #1762: a killed publish without hard links leaves an abandoned reservation -----

#: A publish without hard links that is killed between its reservation and its replace:
#: ``os.replace`` onto the destination ends the process with ``os._exit(9)`` instead.
_KILLED_PUBLISH_SCRIPT = """
import os
import sys
from pathlib import Path
from tether.project._guarded_publish import publish_staged_project

stage, destination = Path(sys.argv[1]), Path(sys.argv[2])
real_replace = os.replace

def no_links(*args, **kwargs):
    raise PermissionError("hard links are not supported")

def killed_replace(src, dst, *args, **kwargs):
    if Path(dst) == destination:
        os._exit(9)
    real_replace(src, dst, *args, **kwargs)

os.link = no_links
os.replace = killed_replace
publish_staged_project(stage, destination, publish_guard=None)
"""


def _no_links(*_args, **_kwargs):
    raise PermissionError("hard links are not supported")


def _dead_pid() -> int:
    """The PID of a child that has exited and been reaped."""
    child = subprocess.Popen([sys.executable, "-c", "pass"])  # noqa: S603 - the test's interpreter
    child.wait()
    return child.pid


def _killed_publish(tmp_path: Path) -> Path:
    """The output of a publish without hard links that was killed before its replace."""
    from tether.io.schema import create_project

    out = tmp_path / "new.tether"
    killed = create_project(tmp_path / ".new.tether.killed.tmp")
    result = subprocess.run(  # noqa: S603 - the test's own interpreter and script
        [sys.executable, "-c", _KILLED_PUBLISH_SCRIPT, str(killed), str(out)],
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )
    assert result.returncode == 9, result.stderr
    assert out.stat().st_size == 0
    left = lock.read_lock(out)
    assert left is not None
    assert left.pid != os.getpid()
    return out


@pytest.mark.parametrize("route", ["links", "no links"])
def test_a_publish_replaces_the_reservation_a_killed_publish_left(
    route: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An empty file whose lock names a dead process of this user here is no project (#1762)."""
    from tether.io.schema import create_project
    from tether.project._guarded_publish import publish_staged_project

    out = _killed_publish(tmp_path)

    if route == "no links":
        monkeypatch.setattr(os, "link", _no_links)
    stage = create_project(tmp_path / ".new.tether.stage.tmp")
    staged = stage.read_bytes()
    publish_staged_project(stage, out, publish_guard=None)

    assert out.read_bytes() == staged
    assert not stage.exists()
    assert lock.read_lock(out) is None


_NOT_ABANDONED = [
    "not empty",
    "holder runs",
    "no lock",
    "another computer",
    "another user",
    "corrupt",
]


@contextmanager
def _not_an_abandoned_reservation(case: str, tmp_path: Path) -> Iterator[Path]:
    """An entry of the kind ``case``, which no publish may replace."""
    out = tmp_path / "new.tether"
    out.write_bytes(_EXISTING if case == "not empty" else b"")
    me = lock.local_identity()
    holder = lock.LockIdentity(host=me.host, user=me.user, pid=_dead_pid())
    running = None
    if case == "holder runs":
        running = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(120)"])  # noqa: S603
        holder = lock.LockIdentity(host=me.host, user=me.user, pid=running.pid)
    elif case == "another computer":
        holder = lock.LockIdentity(host=f"{me.host}-elsewhere", user=me.user, pid=holder.pid)
    elif case == "another user":
        holder = lock.LockIdentity(host=me.host, user=f"{me.user}-other", pid=holder.pid)
    try:
        if case == "corrupt":
            lock.lock_path(out).write_text("{not json", encoding="utf-8")
        elif case != "no lock":
            lock.acquire(out, identity=holder)
        yield out
    finally:
        if running is not None:
            running.kill()
            running.wait()


@pytest.mark.parametrize("case", _NOT_ABANDONED)
def test_a_publish_still_refuses_a_file_that_is_not_an_abandoned_reservation(
    case: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Only an empty file whose lock holder is gone from here is replaced (#1762)."""
    from tether.io.schema import create_project
    from tether.project._guarded_publish import publish_staged_project

    monkeypatch.setattr(os, "link", _no_links)
    stage = create_project(tmp_path / ".new.tether.stage.tmp")

    with _not_an_abandoned_reservation(case, tmp_path) as out:
        before = (out.read_bytes(), _lock_bytes(out))
        with pytest.raises(lock.PublishGuardRequiredError):
            publish_staged_project(stage, out, publish_guard=None)

        assert (out.read_bytes(), _lock_bytes(out)) == before
    assert stage.exists()


def _lock_bytes(path: Path) -> bytes | None:
    lp = lock.lock_path(path)
    return lp.read_bytes() if lp.exists() else None


# --- #1881: a recovery of an abandoned reservation that does not finish --------------

#: A publish that is killed while it clears an abandoned reservation, between the removal of
#: the empty file and the removal of the dead process's lock.
_KILLED_RECOVERY_SCRIPT = """
import os
import sys
from pathlib import Path
from tether.project._guarded_publish import publish_staged_project

stage, destination = Path(sys.argv[1]), Path(sys.argv[2])
real_unlink = os.unlink

def killed_unlink(path, *args, **kwargs):
    real_unlink(path, *args, **kwargs)
    if Path(path) == destination:
        os._exit(9)

os.unlink = killed_unlink
publish_staged_project(stage, destination, publish_guard=None)
"""


def _abandoned_reservation(tmp_path: Path) -> Path:
    """An empty file whose lock names a process of this user here that no longer runs."""
    out = tmp_path / "new.tether"
    out.write_bytes(b"")
    me = lock.local_identity()
    lock.acquire(out, identity=lock.LockIdentity(host=me.host, user=me.user, pid=_dead_pid()))
    return out


@pytest.mark.parametrize("route", ["links", "no links"])
def test_a_publish_clears_the_lock_that_a_killed_recovery_left(
    route: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A kill between the two removals leaves the dead lock and no file (#1881)."""
    from tether.io.schema import create_project
    from tether.project._guarded_publish import publish_staged_project

    out = _abandoned_reservation(tmp_path)
    before = _lock_bytes(out)
    stage = create_project(tmp_path / ".new.tether.stage.tmp")
    staged = stage.read_bytes()
    result = subprocess.run(  # noqa: S603 - the test's own interpreter and script
        [sys.executable, "-c", _KILLED_RECOVERY_SCRIPT, str(stage), str(out)],
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )
    assert result.returncode == 9, result.stderr
    assert not out.exists()
    assert _lock_bytes(out) == before

    if route == "no links":
        monkeypatch.setattr(os, "link", _no_links)
    publish_staged_project(stage, out, publish_guard=None)

    assert out.read_bytes() == staged
    assert not stage.exists()
    assert lock.read_lock(out) is None


@pytest.mark.parametrize("step", ["remove the file", "remove the lock"])
def test_a_recovery_that_fails_keeps_the_dead_lock_for_a_retry(
    step: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A removal that fails leaves the dead holder's record as it was, and a retry publishes."""
    from tether.io.schema import create_project
    from tether.project._guarded_publish import publish_staged_project

    out = _abandoned_reservation(tmp_path)
    before = _lock_bytes(out)
    monkeypatch.setattr(os, "link", _no_links)
    stage = create_project(tmp_path / ".new.tether.stage.tmp")
    staged = stage.read_bytes()
    real_unlink = os.unlink
    in_use = out if step == "remove the file" else lock.lock_path(out)

    def refused_unlink(path, *args, **kwargs):
        if Path(path) == in_use:
            raise PermissionError("the file is in use")
        real_unlink(path, *args, **kwargs)

    with monkeypatch.context() as fault:
        fault.setattr(os, "unlink", refused_unlink)
        # With the file gone, the lock that stayed refuses the publish in its own words.
        refusal = PermissionError if step == "remove the file" else lock.LockedError
        with pytest.raises(refusal):
            publish_staged_project(stage, out, publish_guard=None)

    assert out.exists() == (step == "remove the file")
    assert _lock_bytes(out) == before
    assert stage.exists()

    publish_staged_project(stage, out, publish_guard=None)
    assert out.read_bytes() == staged
    assert lock.read_lock(out) is None


@pytest.mark.parametrize("arrival", ["reservation", "project"])
def test_an_entry_that_appears_before_the_guard_is_judged_again(
    arrival: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A writer that fills an absent name and dies meanwhile keeps its project's lock (#1881)."""
    from tether.io.schema import create_project
    from tether.project import _guarded_publish

    out = _abandoned_reservation(tmp_path)
    out.unlink()
    before = _lock_bytes(out)
    stage = create_project(tmp_path / ".new.tether.stage.tmp")
    staged = stage.read_bytes()
    real_guard = lock._lifecycle_guard

    @contextmanager
    def late_guard(lp):
        out.write_bytes(b"" if arrival == "reservation" else _EXISTING)
        with real_guard(lp):
            yield

    monkeypatch.setattr(_guarded_publish, "_lifecycle_guard", late_guard)
    if arrival == "reservation":
        _guarded_publish.publish_staged_project(stage, out, publish_guard=None)
        assert out.read_bytes() == staged
        assert lock.read_lock(out) is None
        return
    with pytest.raises(lock.PublishGuardRequiredError):
        _guarded_publish.publish_staged_project(stage, out, publish_guard=None)
    assert out.read_bytes() == _EXISTING
    assert _lock_bytes(out) == before


def test_clearing_an_absent_name_leaves_the_lock_of_its_hard_link(tmp_path: Path) -> None:
    """A dead process that held two names of one file keeps the other name's lock (#1881)."""
    from tether.io.schema import create_project
    from tether.project._guarded_publish import publish_staged_project

    out, other = tmp_path / "a.tether", tmp_path / "b.tether"
    create_project(other)
    os.link(other, out)
    me = lock.local_identity()
    lock.acquire(other, identity=lock.LockIdentity(host="elsewhere", user=me.user, pid=1))
    dead = lock.LockIdentity(host=me.host, user=me.user, pid=_dead_pid())
    lock.steal_lock(out, identity=dead)
    before = _lock_bytes(other)
    assert before == _lock_bytes(out)
    out.unlink()
    stage = create_project(tmp_path / ".a.tether.stage.tmp")

    publish_staged_project(stage, out, publish_guard=None)

    assert _lock_bytes(out) is None
    assert _lock_bytes(other) == before
    verdict = lock.lock_recovery(other)
    assert verdict is not None
    assert verdict.action is lock.RecoveryAction.RECOVER


def test_a_lock_that_is_not_text_does_not_stop_a_publish_with_hard_links(tmp_path: Path) -> None:
    """Undecodable bytes are a corrupt lock, which hard links do not need (#1881)."""
    from tether.io.schema import create_project
    from tether.project._guarded_publish import publish_staged_project

    out = tmp_path / "new.tether"
    lock.lock_path(out).write_bytes(b"\xff\xfe")
    stage = create_project(tmp_path / ".new.tether.stage.tmp")
    staged = stage.read_bytes()

    publish_staged_project(stage, out, publish_guard=None)

    assert out.read_bytes() == staged
    assert _lock_bytes(out) == b"\xff\xfe"


def test_a_failed_recovery_leaves_the_lock_of_a_successor(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A lock that another writer took meanwhile is not overwritten or released (#1881)."""
    from tether.io.schema import create_project
    from tether.project._guarded_publish import publish_staged_project

    out = _abandoned_reservation(tmp_path)
    stage = create_project(tmp_path / ".new.tether.stage.tmp")
    real_unlink = os.unlink
    successor: list[bytes] = []

    def taken_then_refused(path, *args, **kwargs):
        if Path(path) != out:
            real_unlink(path, *args, **kwargs)
            return
        other = lock.LockIdentity(host="elsewhere", user="someone", pid=1)
        lock._atomic_write(lock.lock_path(out), lock._new_info(other))
        successor.append(lock.lock_path(out).read_bytes())
        raise PermissionError("the file is in use")

    monkeypatch.setattr(os, "unlink", taken_then_refused)
    with pytest.raises(PermissionError):
        publish_staged_project(stage, out, publish_guard=None)

    assert successor == [_lock_bytes(out)]
    assert out.read_bytes() == b""


@pytest.mark.parametrize("case", ["another computer", "corrupt"])
def test_a_publish_leaves_another_lock_of_an_absent_name(
    case: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Only the lock of a process that is gone from here is cleared (#1881)."""
    from tether.io.schema import create_project
    from tether.project._guarded_publish import publish_staged_project

    out = tmp_path / "new.tether"
    if case == "corrupt":
        lock.lock_path(out).write_text("{not json", encoding="utf-8")
    else:
        me = lock.local_identity()
        holder = lock.LockIdentity(host=f"{me.host}-elsewhere", user=me.user, pid=_dead_pid())
        lock.acquire(out, identity=holder)
    before = _lock_bytes(out)
    monkeypatch.setattr(os, "link", _no_links)
    stage = create_project(tmp_path / ".new.tether.stage.tmp")

    with pytest.raises(lock.LockedError):
        publish_staged_project(stage, out, publish_guard=None)

    assert not out.exists()
    assert _lock_bytes(out) == before
    assert stage.exists()


# --- #1874: the early check of the writers of a new project --------------------------


def _export_a_subset(tmp_path: Path, out: Path, guard: Callable[[], None] | None) -> None:
    from _analysis_store import build_store_with_model  # noqa: PLC0415, PLC2701
    from tether.project.export import export_subset_tether

    states = np.array([[0, 0, 1, 1], [1, 1, 0, 0]])
    source, _keys = build_store_with_model(tmp_path, states, np.array([0.2, 0.8]))
    export_subset_tether(source, out, overwrite=guard is not None, publish_guard=guard)


_NEW_PROJECT_WRITERS = pytest.mark.parametrize(
    "write",
    [
        _extract_a_movie,
        _reconstruct_a_project,
        _import_an_analysis_only_project,
        _export_a_subset,
    ],
    ids=["extract_movie", "reconstruct_project", "analysis_import", "export_subset_tether"],
)


@_NEW_PROJECT_WRITERS
def test_a_new_project_is_written_over_the_reservation_a_killed_publish_left(
    write: Callable[[Path, Path, Callable[[], None] | None], None],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The early check lets the reservation pass and leaves it as it is for the publish (#1874)."""
    from tether.io.schema import assert_is_compatible_project
    from tether.project import _guarded_publish

    out = _killed_publish(tmp_path)
    left = (out.read_bytes(), _lock_bytes(out))
    at_publish = []
    clear = _guarded_publish._clear_abandoned_reservation

    def watched_clear(destination):
        at_publish.append((Path(destination).read_bytes(), _lock_bytes(Path(destination))))
        clear(destination)

    monkeypatch.setattr(_guarded_publish, "_clear_abandoned_reservation", watched_clear)
    write(tmp_path, out, None)

    assert at_publish == [left]
    assert_is_compatible_project(out)
    assert lock.read_lock(out) is None


@_NEW_PROJECT_WRITERS
def test_a_new_project_refuses_an_empty_file_whose_lock_is_no_regular_file(
    write: Callable[[Path, Path, Callable[[], None] | None], None],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The early check never opens such a lock: a named pipe would block it for ever (#1874)."""
    from tether.project import _guarded_publish
    from tether.project.extract import ExtractionError

    def no_read(*_args, **_kwargs):
        pytest.fail("the early check read the lock")

    out = tmp_path / "new.tether"
    out.write_bytes(b"")
    make = getattr(os, "mkfifo", os.mkdir)  # Windows has no named pipe in a folder
    make(lock.lock_path(out))
    monkeypatch.setattr(_guarded_publish, "lock_recovery", no_read)

    with pytest.raises((FileExistsError, ExtractionError), match="exists"):
        write(tmp_path, out, None)

    assert out.read_bytes() == b""


@_NEW_PROJECT_WRITERS
@pytest.mark.parametrize("case", _NOT_ABANDONED)
def test_a_new_project_still_refuses_any_other_entry_before_it_builds(
    case: str,
    write: Callable[[Path, Path, Callable[[], None] | None], None],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Only an empty file whose lock holder is gone from here passes the early check (#1874)."""
    from tether.project import _guarded_publish
    from tether.project.extract import ExtractionError

    def no_publish(*_args, **_kwargs):
        pytest.fail("the writer reached its publish")

    monkeypatch.setattr(_guarded_publish, "_clear_abandoned_reservation", no_publish)
    with _not_an_abandoned_reservation(case, tmp_path) as out:
        before = (out.read_bytes(), _lock_bytes(out))
        with pytest.raises((FileExistsError, ExtractionError), match="exists"):
            write(tmp_path, out, None)

        assert (out.read_bytes(), _lock_bytes(out)) == before


# --- #2370: Windows refuses a replace while another program has the project open ---


def _winerror(code: int) -> OSError:
    refusal = OSError(22, "the file is in use")
    refusal.winerror = code
    return refusal


class _RefusedReplace:
    """Refuse the first ``times`` replaces of ``project``, and note every check and try."""

    def __init__(
        self,
        monkeypatch: pytest.MonkeyPatch,
        project: Path,
        *,
        times: float = 1,
        error: OSError | None = None,
        windows: bool = True,
        then: Callable[[], None] | None = None,
    ) -> None:
        from tether.project import _guarded_publish

        self.now = 0.0
        self.events: list[str] = []
        self.tries: list[tuple[float, bool]] = []
        real_replace = os.replace

        def replace(src, dst, *args, **kwargs):
            if Path(dst) != project:
                return real_replace(src, dst, *args, **kwargs)
            self.tries.append((self.now, bool(lock._ACTIVE_GUARD_FDS)))
            if len(self.tries) > times:
                self.events.append("replaced")
                return real_replace(src, dst, *args, **kwargs)
            self.events.append("refused")
            if then is not None:
                then()
            raise PermissionError("the file is in use") if error is None else error

        def sleep(seconds: float) -> None:
            self.now += seconds

        clock = SimpleNamespace(monotonic=lambda: self.now, sleep=sleep)
        monkeypatch.setattr(lock, "time", clock)
        monkeypatch.setattr(_guarded_publish, "time", clock)
        monkeypatch.setattr(lock, "_RETRY_SHARING_REFUSALS", windows)
        monkeypatch.setattr(os, "replace", replace)

    def noting(self, check: Callable[[], None]) -> Callable[[], None]:
        def noting_check() -> None:
            self.events.append("check")
            check()

        return noting_check


@contextmanager
def _writer_of(project: Path, locked: bool) -> Iterator[Callable[[], None]]:
    """The ownership check of a writer that holds the lock, or of an unlocked project."""
    if locked:
        with lock.publish_lock(project) as check:
            yield check
    else:
        yield lambda: lock.assert_writable(project)


def _write_an_attribute(project: Path, check: Callable[[], None]) -> None:
    from tether.project._guarded_publish import guarded_project_write

    with (
        guarded_project_write(project, write_guard=check, label="refused") as stage,
        h5py.File(stage, "r+") as f,
    ):
        f.attrs["staged_change"] = True


def _has_the_attribute(project: Path) -> bool:
    with h5py.File(project, "r") as f:
        return "staged_change" in f.attrs


_LOCKED = pytest.mark.parametrize("locked", [True, False], ids=["held lock", "no lock"])


@_LOCKED
@pytest.mark.parametrize(
    "error",
    [PermissionError("the file is in use"), _winerror(5), _winerror(32), _winerror(33)],
    ids=["PermissionError", "5", "32", "33"],
)
def test_a_refusal_that_ends_does_not_lose_the_write(
    error: OSError, locked: bool, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Each try follows its own check directly, inside the lock's lifecycle guard (#2370)."""
    from tether.io.schema import create_project

    out = create_project(tmp_path / "dest.tether")
    with _writer_of(out, locked) as check, monkeypatch.context() as patches:
        refused = _RefusedReplace(patches, out, times=2, error=error)
        _write_an_attribute(out, refused.noting(check))

    assert refused.events[-6:] == ["check", "refused"] * 2 + ["check", "replaced"]
    assert [guarded for _, guarded in refused.tries] == [True] * 3
    assert _has_the_attribute(out)
    assert _no_stage_left(out)


@_LOCKED
def test_a_refusal_that_lasts_fails_the_write_after_3_s(
    locked: bool, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from tether.io.schema import create_project

    out = create_project(tmp_path / "dest.tether")
    before = _sha256(out)
    with _writer_of(out, locked) as check, monkeypatch.context() as patches:
        refused = _RefusedReplace(patches, out, times=float("inf"))
        with pytest.raises(PermissionError, match="in use"):
            _write_an_attribute(out, check)

    assert 2.9 < refused.tries[-1][0] <= 3.0
    assert _sha256(out) == before
    assert _no_stage_left(out)


@_LOCKED
@pytest.mark.parametrize("loss", ["lock", "project"])
def test_a_loss_between_two_tries_stops_the_write(
    loss: str, locked: bool, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A lock that another writer took, or a project it replaced, gives the present error."""
    from tether.io.schema import create_project

    out = create_project(tmp_path / "dest.tether")
    other = create_project(tmp_path / "other.tether")
    owner = lock.LockIdentity(host="OTHER", user="bob", pid=9)
    real_replace = os.replace
    expected = out if loss == "lock" else other
    left = _sha256(expected)

    def lose() -> None:
        if loss == "project":
            real_replace(other, out)
        else:
            # Straight into the file, as a synced folder does: no guard stops that.
            record = lock._new_info(owner)
            lock.lock_path(out).write_text(json.dumps(record.to_dict()), encoding="utf-8")

    with _writer_of(out, locked) as check, monkeypatch.context() as patches:
        refused = _RefusedReplace(patches, out, then=lose)
        message = "was replaced by another writer" if loss == "project" else "lock"
        with pytest.raises(lock.LockError, match=message):
            _write_an_attribute(out, refused.noting(check))

    assert refused.events[-3:] == ["check", "refused", "check"]
    assert _sha256(out) == left
    assert _no_stage_left(out)


@pytest.mark.parametrize("change", ["an edit", "a removed lock"])
def test_a_change_that_the_check_does_not_see_stops_the_write(
    change: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """``assert_writable`` passes on both, so the project and its lock are compared (#2370)."""
    from tether.io.schema import create_project

    out = create_project(tmp_path / "dest.tether")
    held = lock.acquire(out) if change == "a removed lock" else None

    def edit() -> None:
        with h5py.File(out, "r+") as f:
            f.attrs["edited"] = True

    then = edit if held is None else lock.lock_path(out).unlink
    with monkeypatch.context() as patches:
        refused = _RefusedReplace(patches, out, then=then)
        with pytest.raises(lock.LockError, match="changed by another writer"):
            _write_an_attribute(out, lambda: lock.assert_writable(out))

    assert len(refused.tries) == 1
    with h5py.File(out, "r") as f:
        assert ("edited" in f.attrs) == (held is None)
    assert not _has_the_attribute(out)
    assert _no_stage_left(out)
    if held is not None:
        lock.release(out, held)


def test_a_fit_does_not_replace_a_newer_project_between_two_tries(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The check of a fit compares only the lock, which a sync client leaves alone (#2370)."""
    path = tmp_path / "ideal.tether"
    traces = (_idealize_step_trace(3, 30), _idealize_step_trace(3, 30))
    proj, _ = _idealize_store(path, *traces)
    newer = tmp_path / "newer.tether"
    _idealize_store(newer, *traces)
    left = _sha256(newer)
    real_replace = os.replace

    with lock.publish_lock(path) as check, monkeypatch.context() as patches:
        refused = _RefusedReplace(patches, path, then=lambda: real_replace(newer, path))
        with pytest.raises(lock.LockError, match="changed by another writer"):
            idealize_molecules(
                proj, nstates=2, write_guard=check, _runner=_make_runner({2: -1.0}, [])
            )

    assert len(refused.tries) == 1
    assert _sha256(path) == left
    assert _no_stage_left(path)


@_LOCKED
def test_a_check_that_uses_up_the_time_starts_no_further_try(
    locked: bool, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from tether.io.schema import create_project

    out = create_project(tmp_path / "dest.tether")
    before = _sha256(out)
    with _writer_of(out, locked) as check, monkeypatch.context() as patches:
        refused = _RefusedReplace(patches, out)

        def slow_check() -> None:
            check()
            if refused.tries:
                refused.now += 5.1

        with pytest.raises(PermissionError, match="in use"):
            _write_an_attribute(out, slow_check)

    assert len(refused.tries) == 1
    assert _sha256(out) == before


@_LOCKED
@pytest.mark.parametrize("case", ["macOS or Linux", "another error"])
def test_any_other_refusal_fails_at_the_first_try(
    case: str, locked: bool, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from tether.io.schema import create_project

    out = create_project(tmp_path / "dest.tether")
    before = _sha256(out)
    windows = case == "another error"
    error = OSError(28, "No space left on device") if windows else PermissionError("denied")
    with _writer_of(out, locked) as check, monkeypatch.context() as patches:
        refused = _RefusedReplace(patches, out, error=error, windows=windows)
        with pytest.raises(OSError, match="No space left" if windows else "denied"):
            _write_an_attribute(out, check)

    assert len(refused.tries) == 1
    assert _sha256(out) == before
    assert _no_stage_left(out)


@_LOCKED
def test_a_write_outlasts_a_program_that_has_the_project_open(
    locked: bool, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A real open handle: Windows itself refuses the first try, and no other system does."""
    from tether.io.schema import create_project

    out = create_project(tmp_path / "dest.tether")
    refusals: list[OSError] = []
    real_replace = os.replace
    with out.open("rb") as reader:

        def replace(src, dst, *args, **kwargs):
            try:
                real_replace(src, dst, *args, **kwargs)
            except OSError as exc:
                if Path(dst) == out:
                    refusals.append(exc)
                    reader.close()  # the other program lets go after the first refusal
                raise

        with _writer_of(out, locked) as check, monkeypatch.context() as patches:
            patches.setattr(os, "replace", replace)
            _write_an_attribute(out, check)

    assert [type(exc) for exc in refusals] == ([PermissionError] if os.name == "nt" else [])
    assert _has_the_attribute(out)
    assert _no_stage_left(out)


# --- #2482: a staged write holds the transition lock of the project -----------------


def _step_cohort_store(path: Path) -> None:
    _step_cohort_extract(None, path)


def _older_store(path: Path) -> None:
    from tether.io.schema import create_project

    create_project(path)
    with h5py.File(path, "r+") as f:  # as a Tether of schema version 2 wrote it
        del f["sources"]
        f.attrs["schema_version"] = 2


def _movie_store(path: Path) -> None:
    extract_movie(_movie_a(path.parent), path, options=_options())


def _reconstruct(path: Path, movie_id: str, publish: Callable[..., object], **kwargs) -> None:
    export = read_deeplasi_mat(_MAT)
    movie = _recon_movie(movie_id, movie_id[-1] * 64, export.n_frames)
    factors = TdatCorrections(0.0, 0.05, 1.2, 0.05, 0.0, 1.2)
    publish(path, export=export, movie=movie, corrections=factors, **kwargs)


@pytest.mark.parametrize(
    ("build", "write"),
    [
        (
            lambda p: _cohort_store(p, n_mol=12, alpha=0.1),
            lambda p: compute_leakage_alpha(p.path, write_guard=p._assert_held_lock),
        ),
        (
            lambda p: _gamma_store(p, n_mol=12),
            lambda p: compute_gamma(p.path, write_guard=p._assert_held_lock),
        ),
        (
            lambda p: _correct_store(p, n_mol=6),
            lambda p: compute_corrected_fret(p.path, write_guard=p._assert_held_lock),
        ),
        (
            _step_cohort_store,
            lambda p: run_correct_stage(p.path, write_guard=p._assert_held_lock),
        ),
        (_older_store, sources.ensure_registry),
        (
            _movie_store,
            lambda p: add_movie_to_project(
                p.path,
                _movie_b(p.path.parent),
                options=_options(),
                publish_guard=p._assert_held_lock,
            ),
        ),
        (
            _movie_store,
            lambda p: reextract_movie(
                p.path,
                _movie_a(p.path.parent),
                options=_options(),
                publish_guard=p._assert_held_lock,
            ),
        ),
        (
            lambda p: _reconstruct(p, "mov-a", reconstruct_project),
            lambda p: _reconstruct(
                p.path,
                "mov-b",
                add_reconstruction_to_project,
                publish_guard=p._assert_held_lock,
            ),
        ),
    ],
    ids=[
        "leakage",
        "gamma",
        "correction",
        "correct-stage",
        "sources",
        "append",
        "re-extract",
        "append-reconstruction",
    ],
)
def test_an_approval_that_another_thread_records_during_a_staged_write_stays(
    build: Callable[[Path], object],
    write: Callable[[Project], object],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    path = tmp_path / "x.tether"
    build(path)
    project = Project.open(path)
    beside = ApprovalBeside(project, monkeypatch)
    copy, copies = _guarded_publish.copy2, []

    def copy_then_approve(source: Path, stage: Path) -> None:
        copy(source, stage)
        copies.append(stage)
        if len(copies) == 1:  # the second copy is the backup before a migration
            beside.record()

    monkeypatch.setattr(_guarded_publish, "copy2", copy_then_approve)
    project.acquire_lock()
    try:
        write(project)
        beside.assert_kept()
    finally:
        project.release_lock()
    assert copies
    assert _no_stage_left(path)


@pytest.mark.parametrize("writer", ["guarded_project_write", "write_idealization_model"])
def test_a_staged_write_waits_for_the_transition_lock_with_no_other_lock(
    writer: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The order of the three locks: the transition lock comes first (#2482, ADR-0112).

    While the staged write waits for it, this thread takes the other two, and there is no
    copy yet. A write that held one of them, or copied first, could wait for a thread that
    waits for it, or publish a copy without the rows of that thread.
    """
    path = tmp_path / "ideal.tether"
    project, _ = _idealize_store(path, _idealize_step_trace(2, 12), _idealize_step_trace(2, 12))
    transition_lock = correction_states._transition_lock
    asked = threading.Event()

    def lock_and_tell(target: Path) -> correction_states._TransitionLock:
        if threading.current_thread() is other:
            asked.set()
        return transition_lock(target)

    def write() -> None:
        if writer == "guarded_project_write":
            _write_an_attribute(path, project._assert_held_lock)
        else:
            idealize_molecules(
                project,
                nstates=2,
                write_guard=project._assert_held_lock,
                _runner=_make_runner({2: -1.0}, []),
            )

    other = threading.Thread(target=write, daemon=True)
    monkeypatch.setattr(correction_states, "_transition_lock", lock_and_tell)
    held = project.acquire_lock()
    try:
        with transition_lock(path):
            other.start()
            assert asked.wait(timeout=30)
            other.join(timeout=0.3)
            assert other.is_alive()
            assert _no_stage_left(path)
            assert features.WINDOW_WRITE_GUARD.acquire(timeout=5)
            try:
                with lock.holding(path, held):  # it waits for at most 5 s
                    pass
            finally:
                features.WINDOW_WRITE_GUARD.release()
        other.join(timeout=30)
        assert not other.is_alive()
    finally:
        project.release_lock()
    if writer == "guarded_project_write":
        assert _has_the_attribute(path)
    else:
        assert list_idealizations(path) == ["vbconhmm"]


def test_a_staged_write_runs_in_a_thread_that_has_the_transition_lock(tmp_path: Path) -> None:
    """The lock is reentrant, so a caller that holds it, such as an override, still writes."""
    path = tmp_path / "x.tether"
    _correct_store(path, n_mol=2)

    def write() -> None:
        with correction_states._transition_lock(path):
            _write_an_attribute(path, lambda: None)

    other = threading.Thread(target=write, daemon=True)  # a test that hangs still ends
    other.start()
    other.join(timeout=30)
    assert not other.is_alive()
    assert _has_the_attribute(path)


def test_two_threads_that_nest_two_projects_in_opposite_orders_both_end(tmp_path: Path) -> None:
    """A write inside a write of another project is refused and does not wait (#2482, ADR-0112)."""
    from tether.io.schema import create_project
    from tether.project._guarded_publish import guarded_project_write

    paths = [create_project(tmp_path / name) for name in ("a.tether", "b.tether")]
    both_staged = threading.Barrier(2, timeout=30)
    ends: list[BaseException | None] = []

    def nest(outer: Path, inner: Path) -> None:
        try:
            with guarded_project_write(outer, write_guard=lambda: None, label="outer"):
                both_staged.wait()
                _write_an_attribute(inner, lambda: None)
        except BaseException as exc:  # noqa: BLE001 - examined below
            ends.append(exc)
        else:
            ends.append(None)

    threads = [
        threading.Thread(target=nest, args=order, daemon=True) for order in (paths, paths[::-1])
    ]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=30)
    assert not any(thread.is_alive() for thread in threads)
    refusals = [end for end in ends if end is not None]
    assert refusals and all(type(end) is lock.LockError for end in refusals)
    assert "in the middle of a write" in str(refusals[0])
    assert all(_no_stage_left(path) for path in paths)
    for path in paths:  # both locks are free again, and a thread with none of them waits
        _write_an_attribute(path, lambda: None)


def test_a_forked_child_can_take_a_transition_lock_that_a_thread_of_its_parent_has(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A real fork where the system has one; Windows has none, so the reset runs here alone."""
    path = tmp_path / "x.tether"
    held, release = threading.Event(), threading.Event()

    def hold() -> None:
        with correction_states._transition_lock(path):
            held.set()
            release.wait(timeout=30)

    def is_free() -> bool:
        return correction_states._transition_lock(path).acquire(blocking=False)

    holder = threading.Thread(target=hold, daemon=True)
    holder.start()
    assert held.wait(timeout=30)
    if hasattr(os, "fork"):
        pid = os.fork()
        if pid == 0:  # pragma: no cover - the exit status is the result
            os._exit(0 if is_free() else 1)
        _, status = os.waitpid(pid, 0)
        free_in_child = os.waitstatus_to_exitcode(status) == 0
    else:
        with monkeypatch.context() as child:
            for name in ("_TRANSITION_LOCKS", "_TRANSITION_LOCKS_GUARD"):
                child.setattr(correction_states, name, getattr(correction_states, name))
            correction_states._reset_transition_locks()
            free_in_child = is_free()
            correction_states._transition_lock(path).release()
    assert not is_free()  # the thread of this process still has it
    release.set()
    holder.join(timeout=30)
    assert free_in_child
