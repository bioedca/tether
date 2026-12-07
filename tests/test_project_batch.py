# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""Headless batch runner — per-movie isolation, per-stage checkpoint, log/summary.

Locks :mod:`tether.project.batch` (M3 PR7-A, FR-BATCH §7.11): the extract → correct
→ idealize queue must isolate each movie (continue-on-error), checkpoint per stage
from the provenance each stage writes (a resume re-runs only the incomplete stages),
emit a structured log + an end-of-run summary that names failures, honor the
warn-vs-fail over-gate policy (§11.2), and stamp additive ``/settings/batch``
provenance (schema-guard green). Most tests drive injected stage runners that write
the real checkpoint groups; one integration test drives the real
:func:`~tether.project.batch.run_correct_stage` on a synthetic store (the
withheld-α → apparent-E path), and the real-extract tests run the default
:func:`~tether.project.extract.extract_movie` and correct stages on a synthetic movie, so
each job's ``.tmap``, ``.tdat`` and the extract options must reach the extraction (#730).
Headless; runs in the base CI matrix.
"""

from __future__ import annotations

import json
import threading
from pathlib import Path
from types import SimpleNamespace

import pytest

pytest.importorskip("numpy")
pytest.importorskip("h5py")

import h5py  # noqa: E402
import numpy as np  # noqa: E402

from tether.idealize.driver import SidecarError  # noqa: E402
from tether.idealize.supervisor import ProbeResult, SidecarSupervision  # noqa: E402
from tether.io.schema import SCHEMA_VERSION, create_project  # noqa: E402
from tether.project import batch as batch_module  # noqa: E402
from tether.project import lock  # noqa: E402
from tether.project.batch import (  # noqa: E402
    POLICY_FAIL,
    POLICY_WARN,
    STAGE_CORRECT,
    STAGE_EXTRACT,
    STAGE_IDEALIZE,
    STATUS_BLOCKED,
    STATUS_DEFERRED,
    STATUS_DONE,
    STATUS_FAILED,
    STATUS_NOT_REQUESTED,
    STATUS_SKIPPED,
    STATUS_WARNING,
    BatchLog,
    MovieJob,
    run_batch,
    run_correct_stage,
)
from tether.project.core import Project  # noqa: E402

# --- Marker-writing stub stage runners ---------------------------------------
#
# Each stub writes the *real* provenance group its real counterpart writes, so the
# batch runner's checkpoint probes (which open the .tether) are exercised for real.


def _add_group(path: Path, group_path: str) -> None:
    with h5py.File(path, "r+") as f:
        f.require_group(group_path)


def _extract_stub(
    *,
    fail: frozenset[str] = frozenset(),
    low_conf: frozenset[str] = frozenset(),
    calls: list[dict[str, object]] | None = None,
):
    """A marker-writing extract stage; with ``calls`` it also records every call's inputs."""

    def run(
        movie_path,
        output_path,
        *,
        options=None,
        tmap=None,
        tdat=None,
        overwrite=False,
        publish_guard=None,
    ):
        if calls is not None:
            calls.append(
                {
                    "movie_path": movie_path,
                    "output_path": output_path,
                    "options": options,
                    "tmap": tmap,
                    "tdat": tdat,
                    "overwrite": overwrite,
                }
            )
        stem = Path(output_path).stem
        if stem in fail:
            raise RuntimeError(f"extract boom: {stem}")
        create_project(output_path, overwrite=True)
        path = Path(output_path)
        _add_group(path, "settings/extraction")
        with h5py.File(path, "r+") as f:
            f["settings/extraction"].attrs["profile_json"] = json.dumps(
                {
                    "registration_rms_px": 0.75 if stem in low_conf else 0.25,
                    "rms_gate": 0.5,
                }
            )
        if publish_guard is not None:
            publish_guard()
        return SimpleNamespace(n_molecules=3, low_confidence_registration=stem in low_conf)

    return run


def _raising_extract(movie_path, output_path, **kwargs):  # must never be called
    raise AssertionError(f"extract runner was invoked for {output_path!r} (expected skip)")


def _correct_stub(*, fail: frozenset[str] = frozenset()):
    def run(output_path, **kwargs):
        stem = Path(output_path).stem
        if stem in fail:
            raise RuntimeError(f"correct boom: {stem}")
        write_guard = kwargs.get("write_guard")
        if write_guard is not None:
            write_guard()
        _add_group(Path(output_path), "settings/correction")
        return "α withheld; apparent-E fallback (3 mol)"

    return run


def _raising_correct(output_path):  # must never be called
    raise AssertionError(f"correct runner was invoked for {output_path!r} (expected skip)")


def _idealize_stub(*, fail: frozenset[str] = frozenset()):
    def run(output_path, **kwargs):
        stem = Path(output_path).stem
        if stem in fail:
            raise RuntimeError(f"idealize boom: {stem}")
        write_guard = kwargs.get("write_guard")
        if write_guard is not None:
            write_guard()
        _add_group(Path(output_path), "idealization/vbconhmm")
        return SimpleNamespace(model_name="vbconhmm", nstates=2, molecule_keys=["m1", "m2"])

    return run


def _raising_idealize(output_path, **kwargs):  # must never be called
    raise AssertionError(f"idealize runner was invoked for {output_path!r} (expected skip)")


def _jobs(tmp_path: Path, *stems: str) -> list[MovieJob]:
    return [
        MovieJob(movie_path=tmp_path / f"{s}.tif", output_path=tmp_path / f"{s}.tether")
        for s in stems
    ]


def _run(jobs, **kw):
    kw.setdefault("_extract", _extract_stub())
    kw.setdefault("_correct", _correct_stub())
    kw.setdefault("_idealize", _idealize_stub())
    return run_batch(jobs, **kw)


def _replace_sidecar_as_external(
    project_path: Path,
    identity: lock.LockIdentity,
) -> tuple[lock.LockInfo, lock.LockInfo]:
    """Simulate a different process replacing the sidecar outside this registry."""
    prior = lock.read_lock(project_path)
    assert prior is not None
    successor = lock.LockInfo(
        host=identity.host,
        user=identity.user,
        pid=identity.pid,
        timestamp=prior.timestamp,
        nonce=f"external-successor-{identity.pid}",
    )
    lock.lock_path(project_path).write_text(
        json.dumps(successor.to_dict()),
        encoding="utf-8",
    )
    return successor, prior


def _assert_reservation_available_from_new_thread(project_path: Path) -> None:
    errors: list[BaseException] = []

    def claim_and_release() -> None:
        try:
            reservation = lock.acquire_process_reservation(project_path)
            lock.release_process_reservation(project_path, reservation)
        except BaseException as exc:  # pragma: no cover - asserted below
            errors.append(exc)

    contender = threading.Thread(target=claim_and_release)
    contender.start()
    contender.join(timeout=5)
    assert not contender.is_alive()
    assert not errors


# --- Policy validation -------------------------------------------------------


def test_invalid_policy_raises(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="policy must be one of"):
        run_batch(_jobs(tmp_path, "a"), policy="bogus", _extract=_extract_stub())


# --- Isolation (continue-on-error) -------------------------------------------


def test_extract_failure_is_isolated(tmp_path: Path) -> None:
    jobs = _jobs(tmp_path, "a", "b", "c")
    summary = _run(jobs, _extract=_extract_stub(fail=frozenset({"b"})))

    by_stem = {r.job.output_path.stem: r for r in summary.results}
    for good in ("a", "c"):
        assert by_stem[good].stages[STAGE_EXTRACT].status == STATUS_DONE
        assert by_stem[good].stages[STAGE_CORRECT].status == STATUS_DONE
        assert by_stem[good].stages[STAGE_IDEALIZE].status == STATUS_DONE
        assert by_stem[good].ok

    bad = by_stem["b"]
    assert bad.stages[STAGE_EXTRACT].status == STATUS_FAILED
    assert "extract boom" in bad.stages[STAGE_EXTRACT].error
    assert bad.stages[STAGE_CORRECT].status == STATUS_BLOCKED
    assert bad.stages[STAGE_IDEALIZE].status == STATUS_BLOCKED
    assert not bad.ok

    assert summary.n_movies == 3
    assert summary.n_ok == 2
    assert summary.n_failed == 1


def test_idealize_failure_isolated_then_resumable(tmp_path: Path) -> None:
    jobs = _jobs(tmp_path, "x")
    first = _run(jobs, _idealize=_idealize_stub(fail=frozenset({"x"})))
    r = first.results[0]
    assert r.stages[STAGE_EXTRACT].status == STATUS_DONE
    assert r.stages[STAGE_CORRECT].status == STATUS_DONE
    assert r.stages[STAGE_IDEALIZE].status == STATUS_FAILED
    assert not r.ok

    # Resume: extract + correct are checkpointed (must not re-run); idealize retries.
    second = run_batch(
        jobs,
        _extract=_raising_extract,
        _correct=_raising_correct,
        _idealize=_idealize_stub(),
    )
    r2 = second.results[0]
    assert r2.stages[STAGE_EXTRACT].status == STATUS_SKIPPED
    assert r2.stages[STAGE_CORRECT].status == STATUS_SKIPPED
    assert r2.stages[STAGE_IDEALIZE].status == STATUS_DONE
    assert r2.ok


# --- The extract stage gets each movie's inputs (#730) -----------------------
#
# A batch that dropped the registration map, the detection file or the options on the
# way to the extractor would extract every movie with a native registration fit and
# default options, and give no message. The stub test pins the hand-off per job; the
# real-extract tests run the default `extract_movie` on the synthetic movie of
# test_extract_cli (the movie test_project_perf mirrors) and read back what it applied.


def test_extract_stage_receives_each_jobs_tmap_tdat_and_the_options(tmp_path: Path) -> None:
    calls: list[dict[str, object]] = []
    options = object()  # run_batch must hand the caller's object through unchanged
    # Each job with a map has its own map path (#809). With one shared path, a batch that
    # gave every job the map of the first job would still pass.
    jobs = [
        MovieJob(
            tmp_path / "a.tif",
            tmp_path / "a.tether",
            tmap=tmp_path / "a.tmap",
            tdat=tmp_path / "a.tdat",
        ),
        MovieJob(tmp_path / "b.tif", tmp_path / "b.tether", tmap=tmp_path / "b.tmap"),
        MovieJob(tmp_path / "c.tif", tmp_path / "c.tether", tdat=tmp_path / "c.tdat"),
    ]

    summary = _run(
        jobs, extract_options=options, overwrite=True, _extract=_extract_stub(calls=calls)
    )

    assert summary.n_failed == 0
    assert [(c["movie_path"], c["output_path"], c["tmap"], c["tdat"]) for c in calls] == [
        (j.movie_path, j.output_path, j.tmap, j.tdat) for j in jobs
    ]
    # The map of each call, one by one, so a failure names the job that got the wrong map.
    assert calls[0]["tmap"] == tmp_path / "a.tmap"
    assert calls[1]["tmap"] == tmp_path / "b.tmap"
    assert calls[2]["tmap"] is None
    assert all(c["options"] is options for c in calls)
    assert all(c["overwrite"] is True for c in calls)


def _real_extract_helpers():
    """The synthetic-movie helpers of test_extract_cli (skips without the imaging stack)."""
    for module in ("scipy", "skimage", "tifffile"):
        pytest.importorskip(module)
    import test_extract_cli  # noqa: PLC0415

    return test_extract_cli


def _extraction_profile(path: Path) -> dict[str, object]:
    with h5py.File(path, "r") as f:
        return json.loads(f["/settings/extraction"].attrs["profile_json"])


def test_real_extract_stage_applies_each_jobs_tmap_tdat_and_the_options(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    helpers = _real_extract_helpers()
    import tether.project.extract as extract_module  # noqa: PLC0415
    from tether.project.extract import ExtractOptions  # noqa: PLC0415

    # No .tmap is committed (MCOS); decode to the in-memory map of the synthetic movie,
    # as test_extract_cli does. The .tdat is a real minimal file (mode 2 = intensity).
    monkeypatch.setattr(
        extract_module, "read_tmap", lambda _path: helpers._synthetic_tmap_channels()
    )
    tmap = tmp_path / "map.tmap"
    tmap.write_bytes(b"stub .tmap; read_tmap is monkeypatched")
    tdat = helpers._write_tdat(tmp_path / "data.tdat", mode_code=2.0)
    imported = helpers._make_movie(tmp_path, name="imported_010.tif")
    native = helpers._make_movie(tmp_path, name="native_010.tif")
    jobs = [
        MovieJob(imported, tmp_path / "imported.tether", tmap=tmap, tdat=tdat),
        MovieJob(native, tmp_path / "native.tether"),
    ]

    # The default (real) extract and correct stages; idealization needs the sidecar.
    summary = run_batch(jobs, extract_options=ExtractOptions(window=19), idealize=False)

    for result in summary.results:
        assert result.stages[STAGE_EXTRACT].status == STATUS_DONE
        assert result.stages[STAGE_EXTRACT].detail == "3 molecule(s)"
        assert result.stages[STAGE_CORRECT].status == STATUS_DONE
    got = _extraction_profile(tmp_path / "imported.tether")
    assert got["registration_source"] == "imported"
    assert got["tmap_source"] == "map.tmap"
    assert got["tdat_source"] == "data.tdat"
    assert got["detection_mode"] == "intensity"
    assert got["window"] == 19  # the caller's option, not the default 21
    got = _extraction_profile(tmp_path / "native.tether")
    assert got["registration_source"] == "native"
    assert got.get("tmap_source") is None
    assert got.get("tdat_source") is None
    assert got["detection_mode"] == "wavelet"
    assert got["window"] == 19


@pytest.mark.parametrize(
    ("policy", "status", "correct_status"),
    [(POLICY_WARN, STATUS_DONE, STATUS_DONE), (POLICY_FAIL, STATUS_FAILED, STATUS_BLOCKED)],
)
def test_real_extract_over_gate_registration_follows_the_policy(
    tmp_path: Path, policy: str, status: str, correct_status: str
) -> None:
    # The over-gate movie of test_extract_cli has a ~0.34 px residual: over the
    # caller's 0.2 px gate, under the default 0.5 px one. The verdict comes from the
    # real ExtractionSummary, so the policy gate reads the field extract_movie returns.
    helpers = _real_extract_helpers()
    from tether.project.extract import ExtractOptions  # noqa: PLC0415

    movie = helpers._make_movie(
        tmp_path, acceptor_centers=helpers._OVER_GATE_ACCEPTOR, name="warp_010.tif"
    )
    jobs = [MovieJob(movie, tmp_path / "warp.tether")]

    summary = run_batch(
        jobs, policy=policy, extract_options=ExtractOptions(rms_gate=0.2), idealize=False
    )

    stages = summary.results[0].stages
    assert stages[STAGE_EXTRACT].status == status
    assert stages[STAGE_CORRECT].status == correct_status
    if policy == POLICY_FAIL:
        assert stages[STAGE_EXTRACT].error == "registration residual exceeds the gate (policy=fail)"
    else:
        assert (
            stages[STAGE_EXTRACT].detail == "3 molecule(s); low-confidence registration (flagged)"
        )


# --- Per-stage checkpoint / resume -------------------------------------------


def test_resume_reruns_only_the_failed_stage(tmp_path: Path) -> None:
    jobs = _jobs(tmp_path, "x")
    first = _run(jobs, _correct=_correct_stub(fail=frozenset({"x"})))
    r = first.results[0]
    assert r.stages[STAGE_EXTRACT].status == STATUS_DONE
    assert r.stages[STAGE_CORRECT].status == STATUS_FAILED
    assert r.stages[STAGE_IDEALIZE].status == STATUS_BLOCKED

    # Resume: extract already done → must be skipped (raising stub proves it); the
    # failed correct stage re-runs and idealize then proceeds.
    second = run_batch(
        jobs,
        _extract=_raising_extract,
        _correct=_correct_stub(),
        _idealize=_idealize_stub(),
    )
    r2 = second.results[0]
    assert r2.stages[STAGE_EXTRACT].status == STATUS_SKIPPED
    assert r2.stages[STAGE_CORRECT].status == STATUS_DONE
    assert r2.stages[STAGE_IDEALIZE].status == STATUS_DONE


def test_full_rerun_skips_every_stage(tmp_path: Path) -> None:
    jobs = _jobs(tmp_path, "x")
    _run(jobs)  # everything completes
    # Second pass: every runner would raise if invoked — all must be skipped.
    summary = run_batch(
        jobs,
        _extract=_raising_extract,
        _correct=_raising_correct,
        _idealize=_raising_idealize,
    )
    r = summary.results[0]
    assert r.stages[STAGE_EXTRACT].status == STATUS_SKIPPED
    assert r.stages[STAGE_CORRECT].status == STATUS_SKIPPED
    assert r.stages[STAGE_IDEALIZE].status == STATUS_SKIPPED
    assert r.ok


# --- Forward-compatibility guard on resume (PRD §5.4) ------------------------


def _stamp_future_schema(path: Path) -> None:
    """Make an existing project look like it came from a newer Tether."""
    with h5py.File(path, "r+") as f:
        f.attrs["schema_version"] = SCHEMA_VERSION + 1


def test_resume_refuses_a_future_schema_output_and_isolates_it(tmp_path: Path) -> None:
    """A colleague's newer ``.tether`` fails ITS movie on resume; the queue continues.

    The regression this locks (#203) only appears when the extract stage is *skipped*:
    the guard inside ``write_extraction`` never runs, so before the fix the correct
    stage happily opened the newer file ``r+`` and wrote to it.
    """
    jobs = _jobs(tmp_path, "future", "fine")
    first = _run(jobs)
    assert all(r.ok for r in first.results)
    _stamp_future_schema(tmp_path / "future.tether")

    # Every runner raises if invoked: "fine" must still skip all three stages, and
    # "future" must be refused before any runner is reached.
    summary = run_batch(
        jobs,
        _extract=_raising_extract,
        _correct=_raising_correct,
        _idealize=_raising_idealize,
    )
    future, fine = summary.results

    assert future.stages[STAGE_EXTRACT].status == STATUS_FAILED
    assert "newer than this app's" in (future.stages[STAGE_EXTRACT].error or "")
    assert "refusing to open" in (future.stages[STAGE_EXTRACT].error or "")
    # Downstream stages are blocked, not attempted.
    assert future.stages[STAGE_CORRECT].status == STATUS_BLOCKED
    assert future.stages[STAGE_IDEALIZE].status == STATUS_BLOCKED
    assert not future.ok

    # Isolation: the healthy movie is untouched by its neighbour's refusal.
    assert fine.ok
    assert fine.stages[STAGE_EXTRACT].status == STATUS_SKIPPED
    assert summary.n_failed == 1 and summary.n_ok == 1


def test_future_schema_output_is_never_written_to(tmp_path: Path) -> None:
    """The refusal must PREVENT the write, not merely report it.

    ``/settings/batch`` provenance is stamped at the end of every job — including a
    failed one — so it is the last thing that would still open the newer file ``r+``.
    """
    jobs = _jobs(tmp_path, "future")
    _run(jobs)
    path = tmp_path / "future.tether"
    # Plant a sentinel INSIDE the group the stamp deletes and recreates. Comparing
    # `settings` key sets would not catch this: the stamp replaces `/settings/batch`,
    # leaving the names identical.
    with h5py.File(path, "r+") as f:
        f["settings/batch"].attrs["sentinel"] = "untouched"
    _stamp_future_schema(path)

    run_batch(jobs, _extract=_raising_extract, _correct=_raising_correct)

    with h5py.File(path, "r") as f:
        assert str(f["settings/batch"].attrs["sentinel"]) == "untouched"
        assert int(f.attrs["schema_version"]) == SCHEMA_VERSION + 1


def test_resume_still_reattempts_an_unreadable_or_incomplete_output(tmp_path: Path) -> None:
    """The guard must not turn a crashed run into a permanent failure.

    It refuses only a file that *declares* a newer schema. A half-written or corrupt
    store keeps the checkpoint probes' "(re-)attempt rather than falsely skip"
    behaviour, so a crashed run is still resumable.
    """
    jobs = _jobs(tmp_path, "corrupt")
    (tmp_path / "corrupt.tether").write_bytes(b"not an HDF5 file at all")

    summary = _run(jobs)  # the real extract stub re-creates the project

    r = summary.results[0]
    assert r.stages[STAGE_EXTRACT].status == STATUS_DONE
    assert r.ok


def test_overwrite_does_not_reclaim_a_newer_schema_output(tmp_path: Path) -> None:
    """``overwrite=True`` does not license destroying a newer Tether's project.

    A deliberate behaviour change, pinned here because it is one: before this guard,
    ``overwrite=True`` would have re-created the store. ``--overwrite`` means "redo my
    extraction", not "discard whatever a newer Tether wrote" — and re-creating would
    silently destroy a colleague's work. The movie fails in isolation; the queue runs on.
    """
    jobs = _jobs(tmp_path, "future", "fine")
    _run(jobs)
    _stamp_future_schema(tmp_path / "future.tether")

    summary = _run(jobs, overwrite=True)

    by_stem = {r.job.output_path.stem: r for r in summary.results}
    assert by_stem["future"].stages[STAGE_EXTRACT].status == STATUS_FAILED
    assert "newer than this app's" in (by_stem["future"].stages[STAGE_EXTRACT].error or "")
    assert by_stem["fine"].ok
    # Still the newer file: `create_project` would have reset the stamp to ours.
    with h5py.File(tmp_path / "future.tether", "r") as f:
        assert int(f.attrs["schema_version"]) == SCHEMA_VERSION + 1


def test_foreign_hdf5_with_a_version_attr_is_not_treated_as_a_future_project(
    tmp_path: Path,
) -> None:
    """A stranger's HDF5 is not a future Tether project, whatever attrs it carries.

    Without the ``format``-marker check the guard would refuse any readable HDF5 whose
    ``schema_version`` happened to be large, breaking the documented ``--overwrite``
    re-extract path and blaming the wrong thing.
    """
    jobs = _jobs(tmp_path, "foreign")
    with h5py.File(tmp_path / "foreign.tether", "w") as f:
        f.attrs["schema_version"] = SCHEMA_VERSION + 50
        f.attrs["format"] = "somebody-elses-format"
        f.create_group("unrelated")

    summary = _run(jobs, overwrite=True)  # the real extract stub re-creates the project

    r = summary.results[0]
    assert r.stages[STAGE_EXTRACT].status == STATUS_DONE
    assert r.ok


def test_foreign_hdf5_with_array_valued_attrs_falls_through(tmp_path: Path) -> None:
    """An array-valued ``format`` attribute must not blow up the guard.

    h5py hands back a numpy array for an array-valued attribute, and ``array != str``
    is an elementwise array whose truthiness raises. That ``ValueError`` would escape
    the guard, be caught by ``_do_extract`` as an extract failure, and block the very
    re-attempt/overwrite path the format check exists to preserve.
    """
    jobs = _jobs(tmp_path, "arrayattrs")
    with h5py.File(tmp_path / "arrayattrs.tether", "w") as f:
        f.attrs["format"] = ["tether-project", "tether-project"]
        f.attrs["schema_version"] = np.array([SCHEMA_VERSION + 7, SCHEMA_VERSION + 8])
        f.create_group("unrelated")

    summary = _run(jobs, overwrite=True)

    r = summary.results[0]
    assert r.stages[STAGE_EXTRACT].status == STATUS_DONE
    assert r.ok


def test_correct_stage_refuses_a_future_schema_project(tmp_path: Path) -> None:
    """``run_correct_stage`` guards itself — each correction opens the store ``r+``."""
    path = tmp_path / "x.tether"
    create_project(path)
    _stamp_future_schema(path)
    with pytest.raises(ValueError, match="newer than this app's"):
        run_correct_stage(path)


# --- Over-gate policy --------------------------------------------------------


def test_policy_warn_keeps_low_confidence_movie(tmp_path: Path) -> None:
    jobs = _jobs(tmp_path, "x")
    summary = _run(jobs, policy=POLICY_WARN, _extract=_extract_stub(low_conf=frozenset({"x"})))
    r = summary.results[0]
    assert r.stages[STAGE_EXTRACT].status == STATUS_DONE
    assert "low-confidence" in r.stages[STAGE_EXTRACT].detail
    assert r.stages[STAGE_CORRECT].status == STATUS_DONE
    assert r.ok


def test_policy_fail_fails_low_confidence_movie(tmp_path: Path) -> None:
    jobs = _jobs(tmp_path, "x")
    summary = _run(jobs, policy=POLICY_FAIL, _extract=_extract_stub(low_conf=frozenset({"x"})))
    r = summary.results[0]
    assert r.stages[STAGE_EXTRACT].status == STATUS_FAILED
    assert r.stages[STAGE_CORRECT].status == STATUS_BLOCKED
    assert r.stages[STAGE_IDEALIZE].status == STATUS_BLOCKED
    assert not r.ok


def test_policy_fail_rejection_survives_resume(tmp_path: Path) -> None:
    jobs = _jobs(tmp_path, "x")
    first = _run(
        jobs,
        policy=POLICY_FAIL,
        _extract=_extract_stub(low_conf=frozenset({"x"})),
    )
    assert first.results[0].stages[STAGE_EXTRACT].status == STATUS_FAILED

    second = run_batch(
        jobs,
        policy=POLICY_FAIL,
        _extract=_raising_extract,
        _correct=_raising_correct,
        _idealize=_raising_idealize,
    )
    r = second.results[0]
    assert r.stages[STAGE_EXTRACT].status == STATUS_FAILED
    assert r.stages[STAGE_CORRECT].status == STATUS_BLOCKED
    assert r.stages[STAGE_IDEALIZE].status == STATUS_BLOCKED
    assert second.n_failed == 1


def test_policy_warn_may_resume_a_policy_fail_rejection(tmp_path: Path) -> None:
    jobs = _jobs(tmp_path, "x")
    first = _run(
        jobs,
        policy=POLICY_FAIL,
        _extract=_extract_stub(low_conf=frozenset({"x"})),
    )
    assert first.n_failed == 1

    second = run_batch(
        jobs,
        policy=POLICY_WARN,
        _extract=_raising_extract,
        _correct=_correct_stub(),
        _idealize=_idealize_stub(),
    )
    r = second.results[0]
    assert r.stages[STAGE_EXTRACT].status == STATUS_SKIPPED
    assert r.stages[STAGE_CORRECT].status == STATUS_DONE
    assert r.stages[STAGE_IDEALIZE].status == STATUS_DONE
    assert r.ok


@pytest.mark.parametrize(
    ("saved_residual", "saved_gate"),
    [
        pytest.param(True, 0.5, id="boolean-residual"),
        pytest.param(0.75, False, id="boolean-gate"),
        pytest.param("0.75", 0.5, id="numeric-string-residual"),
        pytest.param(10**400, 0.5, id="overflowing-integer-residual"),
    ],
)
def test_malformed_saved_profile_does_not_invent_policy_rejection(
    tmp_path: Path,
    saved_residual: object,
    saved_gate: object,
) -> None:
    jobs = _jobs(tmp_path, "x")
    first = _run(jobs, policy=POLICY_FAIL)
    assert first.results[0].ok
    with h5py.File(jobs[0].output_path, "r+") as store:
        store["settings/extraction"].attrs["profile_json"] = json.dumps(
            {
                "registration_rms_px": saved_residual,
                "rms_gate": saved_gate,
            }
        )

    second = run_batch(
        jobs,
        policy=POLICY_FAIL,
        overwrite=True,
        _extract=_raising_extract,
        _correct=_raising_correct,
        _idealize=_raising_idealize,
    )
    r = second.results[0]
    assert r.stages[STAGE_EXTRACT].status == STATUS_SKIPPED
    assert r.stages[STAGE_CORRECT].status == STATUS_SKIPPED
    assert r.stages[STAGE_IDEALIZE].status == STATUS_SKIPPED
    assert r.ok


def test_deeply_nested_saved_profile_uses_malformed_checkpoint_fallback(
    tmp_path: Path,
) -> None:
    jobs = _jobs(tmp_path, "x")
    first = _run(jobs, policy=POLICY_FAIL)
    assert first.results[0].ok
    deeply_nested_json = "[" * 10_000 + "0" + "]" * 10_000
    with pytest.raises(RecursionError):
        json.loads(deeply_nested_json)
    with h5py.File(jobs[0].output_path, "r+") as store:
        store["settings/extraction"].attrs["profile_json"] = deeply_nested_json

    second = run_batch(
        jobs,
        policy=POLICY_FAIL,
        overwrite=True,
        _extract=_raising_extract,
        _correct=_raising_correct,
        _idealize=_raising_idealize,
    )
    r = second.results[0]
    assert r.stages[STAGE_EXTRACT].status == STATUS_SKIPPED
    assert r.stages[STAGE_CORRECT].status == STATUS_SKIPPED
    assert r.stages[STAGE_IDEALIZE].status == STATUS_SKIPPED
    assert r.ok


@pytest.mark.parametrize(
    ("new_low_confidence", "expected_extract"),
    [(False, STATUS_DONE), (True, STATUS_FAILED)],
)
def test_overwrite_reextracts_a_rejected_checkpoint_and_regates(
    tmp_path: Path,
    new_low_confidence: bool,
    expected_extract: str,
) -> None:
    jobs = _jobs(tmp_path, "x")
    first = _run(
        jobs,
        policy=POLICY_FAIL,
        _extract=_extract_stub(low_conf=frozenset({"x"})),
    )
    assert first.n_failed == 1

    calls = 0
    low_conf = frozenset({"x"}) if new_low_confidence else frozenset()
    replacement = _extract_stub(low_conf=low_conf)

    def counted_extract(*args, **kwargs):
        nonlocal calls
        calls += 1
        return replacement(*args, **kwargs)

    second = _run(
        jobs,
        policy=POLICY_FAIL,
        overwrite=True,
        _extract=counted_extract,
    )
    r = second.results[0]
    assert calls == 1
    assert r.stages[STAGE_EXTRACT].status == expected_extract
    if new_low_confidence:
        assert r.stages[STAGE_CORRECT].status == STATUS_BLOCKED
        assert r.stages[STAGE_IDEALIZE].status == STATUS_BLOCKED
        assert not r.ok
    else:
        assert r.stages[STAGE_CORRECT].status == STATUS_DONE
        assert r.stages[STAGE_IDEALIZE].status == STATUS_DONE
        assert r.ok


def test_overwrite_rejected_checkpoint_refuses_a_foreign_lock(tmp_path: Path) -> None:
    jobs = _jobs(tmp_path, "x")
    first = _run(
        jobs,
        policy=POLICY_FAIL,
        _extract=_extract_stub(low_conf=frozenset({"x"})),
    )
    assert first.n_failed == 1
    held = lock.acquire(
        jobs[0].output_path,
        identity=lock.LockIdentity(host="OTHER", user="owner", pid=999),
    )
    try:
        second = run_batch(
            jobs,
            policy=POLICY_FAIL,
            overwrite=True,
            _extract=_raising_extract,
            _correct=_raising_correct,
            _idealize=_raising_idealize,
        )
    finally:
        assert lock.release(jobs[0].output_path, held)

    r = second.results[0]
    assert r.stages[STAGE_EXTRACT].status == STATUS_FAILED
    assert "is locked" in r.stages[STAGE_EXTRACT].error
    assert r.stages[STAGE_CORRECT].status == STATUS_BLOCKED
    assert r.stages[STAGE_IDEALIZE].status == STATUS_BLOCKED
    assert not r.ok


def test_fail_overwrite_refuses_foreign_lock_before_output_exists(tmp_path: Path) -> None:
    jobs = _jobs(tmp_path, "x")
    assert not jobs[0].output_path.exists()
    held = lock.acquire(
        jobs[0].output_path,
        identity=lock.LockIdentity(host="OTHER", user="owner", pid=999),
    )
    try:
        result = run_batch(
            jobs,
            policy=POLICY_FAIL,
            overwrite=True,
            _extract=_raising_extract,
            _correct=_raising_correct,
            _idealize=_raising_idealize,
        )
        assert lock.read_lock(jobs[0].output_path) == held
    finally:
        assert lock.release(jobs[0].output_path, held)

    r = result.results[0]
    assert not jobs[0].output_path.exists()
    assert r.stages[STAGE_EXTRACT].status == STATUS_FAILED
    assert "is locked" in r.stages[STAGE_EXTRACT].error
    assert r.stages[STAGE_CORRECT].status == STATUS_BLOCKED
    assert r.stages[STAGE_IDEALIZE].status == STATUS_BLOCKED
    assert not r.ok
    _assert_reservation_available_from_new_thread(jobs[0].output_path)


def test_fail_overwrite_refuses_same_process_lock_before_output_exists(tmp_path: Path) -> None:
    jobs = _jobs(tmp_path, "x")
    assert not jobs[0].output_path.exists()
    held = lock.acquire(jobs[0].output_path)
    try:
        result = run_batch(
            jobs,
            policy=POLICY_FAIL,
            overwrite=True,
            _extract=_raising_extract,
            _correct=_raising_correct,
            _idealize=_raising_idealize,
        )
        assert lock.read_lock(jobs[0].output_path) == held
    finally:
        assert lock.release(jobs[0].output_path, held)

    r = result.results[0]
    assert not jobs[0].output_path.exists()
    assert r.stages[STAGE_EXTRACT].status == STATUS_FAILED
    assert "is locked" in r.stages[STAGE_EXTRACT].error
    assert r.stages[STAGE_CORRECT].status == STATUS_BLOCKED
    assert r.stages[STAGE_IDEALIZE].status == STATUS_BLOCKED
    assert not r.ok


def test_caller_release_during_batch_reservation_preflight_leaves_no_residue(
    tmp_path: Path,
    monkeypatch,
) -> None:
    jobs = _jobs(tmp_path, "x")
    caller_owner = lock.acquire(jobs[0].output_path)
    real_reserve = lock.acquire_process_reservation
    reservation_ready = threading.Event()
    continue_preflight = threading.Event()
    summaries = []
    errors: list[BaseException] = []

    def pause_after_reservation(project_path):
        reservation = real_reserve(project_path)
        reservation_ready.set()
        assert continue_preflight.wait(timeout=5)
        return reservation

    def run_batch_in_thread() -> None:
        try:
            summaries.append(
                _run(
                    jobs,
                    policy=POLICY_FAIL,
                    overwrite=True,
                )
            )
        except BaseException as exc:  # pragma: no cover - asserted below
            errors.append(exc)

    monkeypatch.setattr(lock, "acquire_process_reservation", pause_after_reservation)
    batch_thread = threading.Thread(target=run_batch_in_thread)
    batch_thread.start()
    assert reservation_ready.wait(timeout=5)
    try:
        assert lock.release(jobs[0].output_path, caller_owner)
    finally:
        continue_preflight.set()
    batch_thread.join(timeout=10)

    assert not batch_thread.is_alive()
    assert not errors
    assert len(summaries) == 1
    assert summaries[0].results[0].ok
    assert lock.read_lock(jobs[0].output_path) is None
    _assert_reservation_available_from_new_thread(jobs[0].output_path)


def test_fail_overwrite_guards_absent_output_through_extract(tmp_path: Path) -> None:
    jobs = _jobs(tmp_path, "x")
    assert not jobs[0].output_path.exists()
    replacement = _extract_stub()
    observed_nonce = None

    def guarded_extract(*args, **kwargs):
        nonlocal observed_nonce
        publish_guard = kwargs.get("publish_guard")
        assert publish_guard is not None
        owner = lock.read_lock(jobs[0].output_path)
        assert owner is not None
        assert owner.identity == lock.local_identity()
        observed_nonce = owner.nonce
        with pytest.raises(lock.LockedError):
            lock.acquire(jobs[0].output_path)
        with pytest.raises(lock.LockedError):
            lock.acquire_process_reservation(jobs[0].output_path)
        lock.assert_writable(jobs[0].output_path)
        publish_guard()
        summary = replacement(*args, **kwargs)
        assert lock.read_lock(jobs[0].output_path) == owner
        lock.assert_writable(jobs[0].output_path)
        publish_guard()
        return summary

    result = _run(
        jobs,
        policy=POLICY_FAIL,
        overwrite=True,
        _extract=guarded_extract,
    )

    assert observed_nonce is not None
    assert result.results[0].stages[STAGE_EXTRACT].status == STATUS_DONE
    assert result.results[0].ok
    assert lock.read_lock(jobs[0].output_path) is None
    _assert_reservation_available_from_new_thread(jobs[0].output_path)


def test_fail_overwrite_releases_reservation_after_runner_exception(tmp_path: Path) -> None:
    jobs = _jobs(tmp_path, "x")

    def fail_after_claim(*args, **kwargs):
        publish_guard = kwargs.get("publish_guard")
        assert publish_guard is not None
        publish_guard()
        raise RuntimeError("extract failed after destination claim")

    result = run_batch(
        jobs,
        policy=POLICY_FAIL,
        overwrite=True,
        _extract=fail_after_claim,
        _correct=_raising_correct,
        _idealize=_raising_idealize,
    )

    assert result.results[0].stages[STAGE_EXTRACT].status == STATUS_FAILED
    assert lock.read_lock(jobs[0].output_path) is None
    _assert_reservation_available_from_new_thread(jobs[0].output_path)


def test_batch_reservation_blocks_same_process_thread_acquire_and_write(
    tmp_path: Path,
) -> None:
    jobs = _jobs(tmp_path, "x")
    first = _run(
        jobs,
        policy=POLICY_FAIL,
        _extract=_extract_stub(low_conf=frozenset({"x"})),
    )
    assert first.n_failed == 1
    with h5py.File(jobs[0].output_path, "r+") as store:
        store.attrs["reservation_sentinel"] = "unchanged"
    replacement = _extract_stub()
    failures: dict[str, BaseException] = {}

    def guarded_extract(*args, **kwargs):
        publish_guard = kwargs.get("publish_guard")
        assert publish_guard is not None

        def contend() -> None:
            project = Project(jobs[0].output_path)
            try:
                publish_guard()
            except BaseException as exc:
                failures["guard"] = exc
            try:
                project.acquire_lock()
            except BaseException as exc:
                failures["acquire"] = exc
            try:
                Project.create(jobs[0].output_path, overwrite=True)
            except BaseException as exc:
                failures["write"] = exc

        contender = threading.Thread(target=contend)
        contender.start()
        contender.join(timeout=5)
        assert not contender.is_alive()
        assert isinstance(failures.get("guard"), lock.LockError)
        assert isinstance(failures.get("acquire"), lock.LockedError)
        assert isinstance(failures.get("write"), lock.LockedError)
        with h5py.File(jobs[0].output_path, "r") as store:
            assert store.attrs["reservation_sentinel"] == "unchanged"
        publish_guard()
        return replacement(*args, **kwargs)

    result = _run(
        jobs,
        policy=POLICY_FAIL,
        overwrite=True,
        _extract=guarded_extract,
    )

    assert result.results[0].ok
    assert lock.read_lock(jobs[0].output_path) is None
    _assert_reservation_available_from_new_thread(jobs[0].output_path)


def test_overwrite_rejected_checkpoint_checks_lock_before_unreadable_probe(
    tmp_path: Path,
    monkeypatch,
) -> None:
    jobs = _jobs(tmp_path, "x")
    first = _run(
        jobs,
        policy=POLICY_FAIL,
        _extract=_extract_stub(low_conf=frozenset({"x"})),
    )
    assert first.n_failed == 1
    held = lock.acquire(
        jobs[0].output_path,
        identity=lock.LockIdentity(host="OTHER", user="owner", pid=999),
    )
    extract_called = False

    def destructive_extract(*args, **kwargs):
        nonlocal extract_called
        extract_called = True
        raise AssertionError("destructive extract ran after the unreadable checkpoint probe")

    # Simulate the existing HDF5 project being unreadable while the foreign writer
    # owns it. The historical probe deliberately collapses that open failure to False.
    monkeypatch.setattr(batch_module, "_is_extracted", lambda _path: False)
    try:
        second = run_batch(
            jobs,
            policy=POLICY_FAIL,
            overwrite=True,
            _extract=destructive_extract,
            _correct=_raising_correct,
            _idealize=_raising_idealize,
        )
    finally:
        assert lock.release(jobs[0].output_path, held)

    r = second.results[0]
    assert not extract_called
    assert r.stages[STAGE_EXTRACT].status == STATUS_FAILED
    assert "is locked" in r.stages[STAGE_EXTRACT].error
    assert r.stages[STAGE_CORRECT].status == STATUS_BLOCKED
    assert r.stages[STAGE_IDEALIZE].status == STATUS_BLOCKED
    assert not r.ok


def test_overwrite_rejected_checkpoint_refuses_caller_owned_lock(tmp_path: Path) -> None:
    jobs = _jobs(tmp_path, "x")
    first = _run(
        jobs,
        policy=POLICY_FAIL,
        _extract=_extract_stub(low_conf=frozenset({"x"})),
    )
    assert first.n_failed == 1
    caller_owner = lock.acquire(jobs[0].output_path)

    try:
        second = run_batch(
            jobs,
            policy=POLICY_FAIL,
            overwrite=True,
            _extract=_raising_extract,
            _correct=_raising_correct,
            _idealize=_raising_idealize,
        )
        current_owner = lock.read_lock(jobs[0].output_path)
        assert current_owner is not None
        assert current_owner.nonce == caller_owner.nonce
    finally:
        assert lock.release(jobs[0].output_path, caller_owner)

    r = second.results[0]
    assert r.stages[STAGE_EXTRACT].status == STATUS_FAILED
    assert "is locked" in r.stages[STAGE_EXTRACT].error
    assert r.stages[STAGE_CORRECT].status == STATUS_BLOCKED
    assert r.stages[STAGE_IDEALIZE].status == STATUS_BLOCKED
    assert not r.ok


def test_fail_overwrite_holds_lock_through_incomplete_checkpoint_extract(
    tmp_path: Path,
    monkeypatch,
) -> None:
    jobs = _jobs(tmp_path, "x")
    create_project(jobs[0].output_path)
    replacement = _extract_stub()
    real_release = lock.release
    release_seen = False
    extract_called = False

    def track_release(project_path, info, **kwargs):
        nonlocal release_seen
        release_seen = True
        return real_release(project_path, info, **kwargs)

    def guarded_extract(*args, **kwargs):
        nonlocal extract_called
        extract_called = True
        assert not release_seen
        publish_guard = kwargs.get("publish_guard")
        assert publish_guard is not None
        owner = lock.read_lock(jobs[0].output_path)
        assert owner is not None
        assert owner.identity == lock.local_identity()
        publish_guard()
        return replacement(*args, **kwargs)

    monkeypatch.setattr(lock, "release", track_release)
    result = run_batch(
        jobs,
        policy=POLICY_FAIL,
        overwrite=True,
        _extract=guarded_extract,
        _correct=_correct_stub(),
        _idealize=_idealize_stub(),
    )

    assert extract_called
    assert release_seen
    assert result.results[0].stages[STAGE_EXTRACT].status == STATUS_DONE
    assert result.results[0].ok


def test_lock_release_failure_isolated_to_one_movie(tmp_path: Path, monkeypatch) -> None:
    jobs = _jobs(tmp_path, "x", "y")
    first = _run(
        jobs,
        policy=POLICY_FAIL,
        _extract=_extract_stub(low_conf=frozenset({"x", "y"})),
    )
    assert first.n_failed == 2
    real_release = lock.release

    def release_with_one_share_failure(project_path, info, **kwargs):
        if Path(project_path) == jobs[0].output_path:
            raise OSError("share refused lock cleanup")
        return real_release(project_path, info, **kwargs)

    monkeypatch.setattr(lock, "release", release_with_one_share_failure)
    with BatchLog() as log:
        second = _run(
            jobs,
            policy=POLICY_FAIL,
            overwrite=True,
            log=log,
        )
        records = list(log.records)

    stranded_owner = lock.read_lock(jobs[0].output_path)
    assert stranded_owner is not None
    _assert_reservation_available_from_new_thread(jobs[0].output_path)
    assert real_release(jobs[0].output_path, stranded_owner)

    assert len(second.results) == 2
    assert all(result.ok for result in second.results)
    assert lock.read_lock(jobs[1].output_path) is None
    assert any(
        record["movie"] == "x"
        and record["stage"] == "lock-release"
        and record["status"] == STATUS_WARNING
        and "share refused lock cleanup" in record["error"]
        for record in records
    )


def test_lock_release_false_warns_preserves_successor_and_continues(
    tmp_path: Path,
    monkeypatch,
) -> None:
    jobs = _jobs(tmp_path, "x", "y")
    first = _run(
        jobs,
        policy=POLICY_FAIL,
        _extract=_extract_stub(low_conf=frozenset({"x", "y"})),
    )
    assert first.n_failed == 2
    real_release = lock.release
    successor = None

    def release_after_successor_claim(project_path, info, **kwargs):
        nonlocal successor
        if Path(project_path) == jobs[0].output_path:
            successor, _prior = _replace_sidecar_as_external(
                project_path,
                lock.LockIdentity(host="OTHER", user="successor", pid=321),
            )
        return real_release(project_path, info, **kwargs)

    monkeypatch.setattr(lock, "release", release_after_successor_claim)
    with BatchLog() as log:
        second = _run(
            jobs,
            policy=POLICY_FAIL,
            overwrite=True,
            log=log,
        )
        records = list(log.records)

    assert successor is not None
    assert lock.read_lock(jobs[0].output_path) == successor
    _assert_reservation_available_from_new_thread(jobs[0].output_path)
    assert real_release(jobs[0].output_path, successor)
    assert len(second.results) == 2
    assert all(result.ok for result in second.results)
    assert lock.read_lock(jobs[1].output_path) is None
    assert any(
        record["movie"] == "x"
        and record["stage"] == "lock-release"
        and record["status"] == STATUS_WARNING
        and "successor lock preserved" in record["error"]
        for record in records
    )


def test_overwrite_rejected_checkpoint_holds_lock_through_all_writes(
    tmp_path: Path,
    monkeypatch,
) -> None:
    jobs = _jobs(tmp_path, "x")
    first = _run(
        jobs,
        policy=POLICY_FAIL,
        _extract=_extract_stub(low_conf=frozenset({"x"})),
    )
    assert first.n_failed == 1
    replacement = _extract_stub()
    correction = _correct_stub()
    idealization = _idealize_stub()
    observed_writes: list[str] = []

    def assert_owned(write_name: str) -> None:
        owner = lock.read_lock(jobs[0].output_path)
        assert owner is not None
        assert owner.identity == lock.local_identity()
        with pytest.raises(lock.LockedError):
            lock.assert_writable(
                jobs[0].output_path,
                identity=lock.LockIdentity(host="OTHER", user="contender", pid=123),
            )
        observed_writes.append(write_name)

    def guarded_extract(*args, **kwargs):
        assert_owned("extract")
        return replacement(*args, **kwargs)

    def guarded_correct(*args, **kwargs):
        assert_owned("correct")
        return correction(*args, **kwargs)

    def guarded_idealize(*args, **kwargs):
        assert_owned("idealize")
        return idealization(*args, **kwargs)

    stamp_batch_settings = batch_module._stamp_batch_settings

    def guarded_stamp(*args, **kwargs):
        assert_owned("provenance")
        return stamp_batch_settings(*args, **kwargs)

    monkeypatch.setattr(batch_module, "_stamp_batch_settings", guarded_stamp)

    second = _run(
        jobs,
        policy=POLICY_FAIL,
        overwrite=True,
        _extract=guarded_extract,
        _correct=guarded_correct,
        _idealize=guarded_idealize,
    )

    assert observed_writes == ["extract", "correct", "idealize", "provenance"]
    assert second.results[0].ok
    assert lock.read_lock(jobs[0].output_path) is None


def test_overwrite_rejected_checkpoint_aborts_if_lock_is_stolen_before_publish(
    tmp_path: Path,
) -> None:
    jobs = _jobs(tmp_path, "x")
    first = _run(
        jobs,
        policy=POLICY_FAIL,
        _extract=_extract_stub(low_conf=frozenset({"x"})),
    )
    assert first.n_failed == 1
    with h5py.File(jobs[0].output_path, "r+") as store:
        store["settings/batch"].attrs["sentinel"] = "successor must keep this"
    contender = lock.LockIdentity(host="OTHER", user="contender", pid=123)
    stolen = None

    def stolen_before_publish(
        movie_path,
        output_path,
        *,
        options=None,
        tmap=None,
        tdat=None,
        overwrite=False,
        publish_guard=None,
    ):
        nonlocal stolen
        assert publish_guard is not None
        stolen, prior = _replace_sidecar_as_external(Path(output_path), contender)
        assert prior.identity == lock.local_identity()
        publish_guard()
        raise AssertionError("publish guard returned after lock ownership changed")

    try:
        second = run_batch(
            jobs,
            policy=POLICY_FAIL,
            overwrite=True,
            _extract=stolen_before_publish,
            _correct=_raising_correct,
            _idealize=_raising_idealize,
        )
    finally:
        if stolen is not None:
            assert lock.release(jobs[0].output_path, stolen)

    r = second.results[0]
    assert r.stages[STAGE_EXTRACT].status == STATUS_FAILED
    assert "lock ownership changed during rejected-checkpoint replacement" in (
        r.stages[STAGE_EXTRACT].error
    )
    assert r.stages[STAGE_CORRECT].status == STATUS_BLOCKED
    assert r.stages[STAGE_IDEALIZE].status == STATUS_BLOCKED
    with h5py.File(jobs[0].output_path, "r") as store:
        profile = json.loads(store["settings/extraction"].attrs["profile_json"])
        assert store["settings/batch"].attrs["sentinel"] == "successor must keep this"
    assert profile["registration_rms_px"] == 0.75
    assert not r.ok


def test_overwrite_rejected_checkpoint_guards_idealization_persistence(
    tmp_path: Path,
) -> None:
    jobs = _jobs(tmp_path, "x")
    first = _run(
        jobs,
        policy=POLICY_FAIL,
        _extract=_extract_stub(low_conf=frozenset({"x"})),
    )
    assert first.n_failed == 1
    contender = lock.LockIdentity(host="OTHER", user="successor", pid=456)
    stolen = None

    def stolen_before_persistence(output_path, *, write_guard=None, **kwargs):
        nonlocal stolen
        assert write_guard is not None
        stolen, prior = _replace_sidecar_as_external(Path(output_path), contender)
        assert prior.identity == lock.local_identity()
        with h5py.File(output_path, "r+") as store:
            store.require_group("settings/batch").attrs["sentinel"] = "successor must keep this"
        write_guard()
        raise AssertionError("write guard returned after lock ownership changed")

    try:
        second = _run(
            jobs,
            policy=POLICY_FAIL,
            overwrite=True,
            _idealize=stolen_before_persistence,
        )
    finally:
        if stolen is not None:
            assert lock.release(jobs[0].output_path, stolen)

    r = second.results[0]
    assert r.stages[STAGE_EXTRACT].status == STATUS_DONE
    assert r.stages[STAGE_CORRECT].status == STATUS_DONE
    assert r.stages[STAGE_IDEALIZE].status == STATUS_FAILED
    assert "lock ownership changed during rejected-checkpoint replacement" in (
        r.stages[STAGE_IDEALIZE].error
    )
    with h5py.File(jobs[0].output_path, "r") as store:
        assert "vbconhmm" not in store["idealization"]
        assert store["settings/batch"].attrs["sentinel"] == "successor must keep this"
    assert not r.ok


def test_overwrite_rejected_checkpoint_guards_correction_persistence(
    tmp_path: Path,
) -> None:
    jobs = _jobs(tmp_path, "x")
    first = _run(
        jobs,
        policy=POLICY_FAIL,
        _extract=_extract_stub(low_conf=frozenset({"x"})),
    )
    assert first.n_failed == 1
    contender = lock.LockIdentity(host="OTHER", user="successor", pid=789)
    stolen = None

    def stolen_before_persistence(output_path, *, write_guard=None):
        nonlocal stolen
        assert write_guard is not None
        stolen, prior = _replace_sidecar_as_external(Path(output_path), contender)
        assert prior.identity == lock.local_identity()
        with h5py.File(output_path, "r+") as store:
            store.require_group("settings/batch").attrs["sentinel"] = "successor must keep this"
        write_guard()
        raise AssertionError("write guard returned after lock ownership changed")

    try:
        second = _run(
            jobs,
            policy=POLICY_FAIL,
            overwrite=True,
            _correct=stolen_before_persistence,
        )
    finally:
        if stolen is not None:
            assert lock.release(jobs[0].output_path, stolen)

    r = second.results[0]
    assert r.stages[STAGE_EXTRACT].status == STATUS_DONE
    assert r.stages[STAGE_CORRECT].status == STATUS_FAILED
    assert "lock ownership changed during rejected-checkpoint replacement" in (
        r.stages[STAGE_CORRECT].error
    )
    assert r.stages[STAGE_IDEALIZE].status == STATUS_BLOCKED
    with h5py.File(jobs[0].output_path, "r") as store:
        assert "correction" not in store["settings"]
        assert store["settings/batch"].attrs["sentinel"] == "successor must keep this"
    assert not r.ok


def test_overwrite_rejected_checkpoint_guards_batch_provenance_persistence(
    tmp_path: Path,
    monkeypatch,
) -> None:
    jobs = _jobs(tmp_path, "x")
    first = _run(
        jobs,
        policy=POLICY_FAIL,
        _extract=_extract_stub(low_conf=frozenset({"x"})),
    )
    assert first.n_failed == 1
    contender = lock.LockIdentity(host="OTHER", user="successor", pid=987)
    stolen = None
    real_stamp = batch_module._stamp_batch_settings

    def stolen_before_provenance(path, *, write_guard=None, **kwargs):
        nonlocal stolen
        assert write_guard is not None
        stolen, prior = _replace_sidecar_as_external(Path(path), contender)
        assert prior.identity == lock.local_identity()
        with h5py.File(path, "r+") as store:
            store.require_group("settings/batch").attrs["sentinel"] = "successor must keep this"
        return real_stamp(path, write_guard=write_guard, **kwargs)

    monkeypatch.setattr(batch_module, "_stamp_batch_settings", stolen_before_provenance)
    try:
        with BatchLog() as log:
            second = _run(
                jobs,
                policy=POLICY_FAIL,
                overwrite=True,
                log=log,
            )
            records = list(log.records)
    finally:
        if stolen is not None:
            assert lock.release(jobs[0].output_path, stolen)

    r = second.results[0]
    assert r.stages[STAGE_EXTRACT].status == STATUS_DONE
    assert r.stages[STAGE_CORRECT].status == STATUS_DONE
    assert r.stages[STAGE_IDEALIZE].status == STATUS_DONE
    assert r.ok
    with h5py.File(jobs[0].output_path, "r") as store:
        assert store["settings/batch"].attrs["sentinel"] == "successor must keep this"
    assert any(
        record["movie"] == "x"
        and record["stage"] == "provenance"
        and record["status"] == STATUS_WARNING
        and "lock ownership changed during rejected-checkpoint replacement" in record["error"]
        for record in records
    )


def test_overwrite_rechecks_replaced_checkpoint_under_lock(tmp_path: Path, monkeypatch) -> None:
    jobs = _jobs(tmp_path, "x")
    first = _run(
        jobs,
        policy=POLICY_FAIL,
        _extract=_extract_stub(low_conf=frozenset({"x"})),
    )
    assert first.n_failed == 1
    real_acquire = lock.acquire

    def replace_with_accepted_checkpoint(project_path, *args, **kwargs):
        owner = real_acquire(project_path, *args, **kwargs)
        with h5py.File(project_path, "r+") as store:
            store["settings/extraction"].attrs["profile_json"] = json.dumps(
                {
                    "registration_rms_px": 0.25,
                    "rms_gate": 0.5,
                }
            )
        return owner

    monkeypatch.setattr(lock, "acquire", replace_with_accepted_checkpoint)
    second = _run(
        jobs,
        policy=POLICY_FAIL,
        overwrite=True,
        _extract=_raising_extract,
    )

    r = second.results[0]
    assert r.stages[STAGE_EXTRACT].status == STATUS_SKIPPED
    assert r.stages[STAGE_CORRECT].status == STATUS_DONE
    assert r.stages[STAGE_IDEALIZE].status == STATUS_DONE
    assert r.ok
    assert lock.read_lock(jobs[0].output_path) is None


def test_overwrite_rechecks_future_schema_under_lock(tmp_path: Path, monkeypatch) -> None:
    jobs = _jobs(tmp_path, "x")
    first = _run(
        jobs,
        policy=POLICY_FAIL,
        _extract=_extract_stub(low_conf=frozenset({"x"})),
    )
    assert first.n_failed == 1
    real_acquire = lock.acquire

    def replace_with_future_project(project_path, *args, **kwargs):
        owner = real_acquire(project_path, *args, **kwargs)
        _stamp_future_schema(Path(project_path))
        return owner

    monkeypatch.setattr(lock, "acquire", replace_with_future_project)
    second = run_batch(
        jobs,
        policy=POLICY_FAIL,
        overwrite=True,
        _extract=_raising_extract,
        _correct=_raising_correct,
        _idealize=_raising_idealize,
    )

    r = second.results[0]
    assert r.stages[STAGE_EXTRACT].status == STATUS_FAILED
    assert "newer than this app's" in r.stages[STAGE_EXTRACT].error
    assert r.stages[STAGE_CORRECT].status == STATUS_BLOCKED
    assert r.stages[STAGE_IDEALIZE].status == STATUS_BLOCKED
    assert not r.ok
    assert lock.read_lock(jobs[0].output_path) is None


def test_overwrite_still_skips_an_in_gate_completed_checkpoint(tmp_path: Path) -> None:
    jobs = _jobs(tmp_path, "x")
    first = _run(jobs, policy=POLICY_FAIL)
    assert first.results[0].stages[STAGE_EXTRACT].status == STATUS_DONE

    second = run_batch(
        jobs,
        policy=POLICY_FAIL,
        overwrite=True,
        _extract=_raising_extract,
        _correct=_raising_correct,
        _idealize=_raising_idealize,
    )
    r = second.results[0]
    assert r.stages[STAGE_EXTRACT].status == STATUS_SKIPPED
    assert r.stages[STAGE_CORRECT].status == STATUS_SKIPPED
    assert r.stages[STAGE_IDEALIZE].status == STATUS_SKIPPED
    assert r.ok


# --- idealize=False ----------------------------------------------------------


def test_idealize_not_requested(tmp_path: Path) -> None:
    jobs = _jobs(tmp_path, "x")
    summary = _run(jobs, idealize=False, _idealize=_raising_idealize)
    r = summary.results[0]
    assert r.stages[STAGE_EXTRACT].status == STATUS_DONE
    assert r.stages[STAGE_CORRECT].status == STATUS_DONE
    assert r.stages[STAGE_IDEALIZE].status == STATUS_NOT_REQUESTED
    assert r.ok  # not-requested is not a failure


# --- Structured log ----------------------------------------------------------


def test_structured_log_records_and_jsonl(tmp_path: Path) -> None:
    import json

    log_path = tmp_path / "batch-log.jsonl"
    jobs = _jobs(tmp_path, "x")
    with BatchLog(path=log_path) as log:
        _run(jobs, log=log)
        records = list(log.records)

    triples = [(r["movie"], r["stage"], r["status"]) for r in records]
    assert ("x", STAGE_EXTRACT, STATUS_DONE) in triples  # label = output .tether stem
    assert ("x", STAGE_CORRECT, STATUS_DONE) in triples
    assert ("x", STAGE_IDEALIZE, STATUS_DONE) in triples

    on_disk = [json.loads(line) for line in log_path.read_text(encoding="utf-8").splitlines()]
    assert on_disk == records


def test_a_finished_idealization_records_its_analysis_mode(tmp_path: Path) -> None:
    # #933: the fit reads apparent E, and the JSON log says so on the idealization that
    # ran. No other record carries the key: they fitted nothing.
    import json

    from tether.project.batch import ANALYSIS_MODE_APPARENT

    log_path = tmp_path / "batch-log.jsonl"
    jobs = _jobs(tmp_path, "x")
    with BatchLog(path=log_path) as log:
        _run(jobs, log=log)
    on_disk = [json.loads(line) for line in log_path.read_text(encoding="utf-8").splitlines()]
    moded = [r for r in on_disk if "analysis_mode" in r]
    assert ANALYSIS_MODE_APPARENT == "apparent"
    assert [(r["stage"], r["status"], r["analysis_mode"]) for r in moded] == [
        (STAGE_IDEALIZE, STATUS_DONE, "apparent")
    ]
    # A resumed run skips the idealization as done before: it fitted nothing this time.
    with BatchLog(path=log_path) as log:
        _run(jobs, log=log)
        assert all("analysis_mode" not in r for r in log.records)


def test_log_appends_across_runs_preserving_prior_records(tmp_path: Path) -> None:
    # A resumed batch reuses the same log path; prior records must survive (append,
    # not truncate) — the append-only audit trail (§7.11).
    import json

    log_path = tmp_path / "batch-log.jsonl"
    jobs = _jobs(tmp_path, "x")
    with BatchLog(path=log_path) as log:
        _run(jobs, log=log)
    n_first = len(log_path.read_text(encoding="utf-8").splitlines())
    # Resume: every stage is now checkpointed, so this pass records skips — but the
    # earlier records must remain in the file.
    with BatchLog(path=log_path) as log:
        run_batch(
            jobs,
            _extract=_raising_extract,
            _correct=_raising_correct,
            _idealize=_raising_idealize,
            log=log,
        )
    lines = log_path.read_text(encoding="utf-8").splitlines()
    assert len(lines) > n_first  # prior records preserved + new ones appended
    assert all(json.loads(line) for line in lines)  # every line is valid JSON


def test_queue_survives_a_failing_log_sink(tmp_path: Path) -> None:
    # If the log sink itself raises (disk full, permission change) the queue must not
    # abort — every movie still gets a result (§7.11 "isolate each movie").
    class _ExplodingLog(BatchLog):
        def event(self, **kwargs):  # type: ignore[override]
            raise OSError("log sink dead")

    jobs = _jobs(tmp_path, "a", "b", "c")
    summary = _run(jobs, log=_ExplodingLog())
    assert summary.n_movies == 3  # loop completed despite every log write raising
    for r in summary.results:
        assert STAGE_EXTRACT in r.stages  # the stage result was still recorded


def test_log_captures_failure_error(tmp_path: Path) -> None:
    jobs = _jobs(tmp_path, "x")
    with BatchLog() as log:
        _run(jobs, log=log, _correct=_correct_stub(fail=frozenset({"x"})))
        failed = [r for r in log.records if r["status"] == STATUS_FAILED]
    assert len(failed) == 1
    assert failed[0]["stage"] == STAGE_CORRECT
    assert "correct boom" in failed[0]["error"]


# --- End-of-run summary ------------------------------------------------------


def test_report_enumerates_movies_and_names_failures(tmp_path: Path) -> None:
    jobs = _jobs(tmp_path, "movie_a", "movie_b", "movie_c")
    summary = _run(jobs, _correct=_correct_stub(fail=frozenset({"movie_b"})))
    report = summary.format_report()

    for stem in ("movie_a", "movie_b", "movie_c"):
        assert stem in report  # every movie enumerated (label = output stem)
    assert "3 movie(s), 2 ok, 1 failed" in report
    assert "correct boom: movie_b" in report  # the failure is named
    assert "policy=warn" in report


# --- /settings/batch provenance (additive; NFR-REPRO) ------------------------


def test_settings_batch_provenance_stamped(tmp_path: Path) -> None:
    jobs = _jobs(tmp_path, "x")
    _run(jobs, policy=POLICY_WARN)
    with h5py.File(jobs[0].output_path, "r") as f:
        assert "/settings/batch" in f
        grp = f["/settings/batch"]
        assert grp.attrs["source"] == "batch-runner"
        assert grp.attrs["policy"] == "warn"
        assert bool(grp.attrs["idealize_requested"]) is True
        assert grp.attrs["extract_status"] == STATUS_DONE
        assert grp.attrs["correct_status"] == STATUS_DONE
        assert grp.attrs["idealize_status"] == STATUS_DONE
        assert "created_utc" in grp.attrs
        assert "app_version" in grp.attrs
        # Additive only: the frozen §5 skeleton groups are untouched.
        for frozen in ("molecules", "movies", "traces", "idealization", "settings"):
            assert frozen in f


def test_provenance_can_be_disabled(tmp_path: Path) -> None:
    jobs = _jobs(tmp_path, "x")
    _run(jobs, stamp_provenance=False)
    with h5py.File(jobs[0].output_path, "r") as f:
        assert "/settings/batch" not in f


def test_settings_batch_records_idealize_false(tmp_path: Path) -> None:
    jobs = _jobs(tmp_path, "x")
    _run(jobs, idealize=False, _idealize=_raising_idealize)
    with h5py.File(jobs[0].output_path, "r") as f:
        grp = f["/settings/batch"]
        assert bool(grp.attrs["idealize_requested"]) is False
        assert grp.attrs["idealize_status"] == STATUS_NOT_REQUESTED


def test_idealize_checkpoint_ignores_crashed_staging_group(tmp_path: Path) -> None:
    # idealize_molecules stages a model under `{model}.__writing__` before its atomic
    # swap; a crash mid-swap can leave only that staging group. It must NOT read as
    # "already idealized" — the stage must re-run on resume, not be falsely skipped.
    jobs = _jobs(tmp_path, "x")

    def staging_only(output_path, **kwargs):
        _add_group(Path(output_path), "idealization/vbconhmm.__writing__")
        raise RuntimeError("sidecar crashed before the atomic swap")

    first = _run(jobs, _idealize=staging_only)
    assert first.results[0].stages[STAGE_IDEALIZE].status == STATUS_FAILED

    # Resume: extract + correct are checkpointed; idealize must RE-RUN (a staging-only
    # /idealization is not a completed model), not skip.
    second = run_batch(
        jobs,
        _extract=_raising_extract,
        _correct=_raising_correct,
        _idealize=_idealize_stub(),
    )
    assert second.results[0].stages[STAGE_IDEALIZE].status == STATUS_DONE
    with h5py.File(jobs[0].output_path, "r") as f:
        keys = set(f["/idealization"].keys())
    assert "vbconhmm" in keys  # the real model now exists


# --- MovieJob path coercion --------------------------------------------------


def test_moviejob_coerces_paths_and_label() -> None:
    job = MovieJob(movie_path="a/b/movie_010.tif", output_path="out/movie_010.tether")
    assert isinstance(job.movie_path, Path)
    assert isinstance(job.output_path, Path)
    assert job.tmap is None
    assert job.label == "movie_010"  # per-job-unique: the output .tether stem


def test_label_disambiguates_same_named_movies_in_different_folders() -> None:
    a = MovieJob(movie_path="condA/movie.tif", output_path="out/condA_movie.tether")
    b = MovieJob(movie_path="condB/movie.tif", output_path="out/condB_movie.tether")
    assert a.label != b.label  # same movie basename, distinct output → distinct labels


# --- Integration: the REAL correct stage on a synthetic store -----------------
#
# Drives the default run_correct_stage (photobleach → leakage → corrected-E) against
# a real .tether whose few molecules make leakage withhold the dataset α, so γ is
# skipped and corrected-FRET falls to apparent E — the whole withheld-α path, no
# movie extraction and no sidecar needed.

from tether.imaging.aperture import IntegratedTraces  # noqa: E402
from tether.imaging.calibrate import RegistrationMap  # noqa: E402
from tether.imaging.coloc import ColocalizedMolecules  # noqa: E402
from tether.imaging.extract import MoleculeTraces, MovieMetadata, write_extraction  # noqa: E402
from tether.imaging.register import PolyTransform2D  # noqa: E402
from tether.imaging.split import ChannelGeometry  # noqa: E402
from tether.io.filename import parse_filename  # noqa: E402

_WINDOW = 21


def _integrated(intensity: np.ndarray) -> IntegratedTraces:
    intensity = np.asarray(intensity, dtype="float64")
    n = intensity.shape[0]
    background = np.full_like(intensity, 100.0)
    return IntegratedTraces(
        intensity=intensity,
        total=intensity + background,
        background=background,
        valid=np.ones(n, dtype=bool),
    )


def _reg_map() -> RegistrationMap:
    poly = PolyTransform2D(
        a=np.array([0.0, 1.0, 0.0, 0.0, 0.0, 0.0]),
        b=np.array([0.0, 0.0, 1.0, 0.0, 0.0, 0.0]),
        norm_xy=np.eye(3),
        norm_uv=np.eye(3),
    )
    return RegistrationMap(
        reference_channel=1,
        moving_channel=2,
        ref_to_moving=poly,
        moving_to_ref=poly,
        rms_residual=0.1,
        n_control_points=100,
    )


def _build_real_store(path: Path, *, n_mol: int = 3, n_frames: int = 200) -> None:
    """A real extracted .tether with a clear per-channel bleach in every molecule."""
    rng = np.random.default_rng(0)
    donor = np.empty((n_mol, n_frames), dtype="float64")
    acceptor = np.empty((n_mol, n_frames), dtype="float64")
    acceptor_pb, donor_pb = 100, 150
    for i in range(n_mol):
        d = rng.normal(1000.0, 4.0, n_frames)
        d[donor_pb:] = rng.normal(0.0, 4.0, n_frames - donor_pb)
        a = np.empty(n_frames, dtype="float64")
        a[:acceptor_pb] = rng.normal(600.0, 4.0, acceptor_pb)
        a[acceptor_pb:donor_pb] = 0.09 * d[acceptor_pb:donor_pb] + rng.normal(
            0.0, 4.0, donor_pb - acceptor_pb
        )
        a[donor_pb:] = rng.normal(0.0, 4.0, n_frames - donor_pb)
        donor[i], acceptor[i] = d, a

    coords = np.array([[12.0 + 1.7 * i, 14.0 + 2.3 * i] for i in range(n_mol)], dtype="float64")
    mols = ColocalizedMolecules(
        donor_xy=coords,
        acceptor_xy=coords,
        acceptor_detected=np.zeros(n_mol, dtype=bool),
        donor_index=np.arange(n_mol, dtype=np.intp),
        acceptor_index=np.full(n_mol, -1, dtype=np.intp),
    )
    traces = MoleculeTraces(
        donor=_integrated(donor),
        acceptor=_integrated(acceptor),
        donor_patches=np.zeros((n_mol, _WINDOW, _WINDOW), dtype="float32"),
        acceptor_patches=np.zeros((n_mol, _WINDOW, _WINDOW), dtype="float32"),
        window=_WINDOW,
        disk_radius=3.0,
        ring_inner=6.0,
        ring_outer=8.0,
        bg_window=10,
    )
    movie = MovieMetadata(
        movie_id="mov-1",
        sha256="a" * 64,
        n_frames=n_frames,
        height=64,
        width=64,
        donor_geometry=ChannelGeometry(crop=(1, 1, 64, 64)),
        acceptor_geometry=ChannelGeometry(crop=(1, 65, 64, 128)),
    )
    create_project(path, overwrite=True)
    write_extraction(
        path,
        movie=movie,
        molecules=mols,
        traces=traces,
        parsed=parse_filename("Bla_UCKOPSB_T-box_35pM_tRNA_600nM_010.tif"),
        registration_map=_reg_map(),
    )


def test_run_correct_stage_carries_guard_into_every_writer(tmp_path: Path, monkeypatch) -> None:
    from tether.project import correct as correct_module
    from tether.project import gamma as gamma_module
    from tether.project import leakage as leakage_module
    from tether.project import photobleach as photobleach_module

    path = tmp_path / "guarded.tether"
    create_project(path)

    def guard() -> None:
        pass

    observed: list[tuple[str, object]] = []

    def photobleach_stub(project_path, *, write_guard=None):
        observed.append(("photobleach", write_guard))
        return SimpleNamespace(n_donor_bleached=1, n_acceptor_bleached=1)

    def leakage_stub(project_path, *, write_guard=None):
        observed.append(("leakage", write_guard))
        return SimpleNamespace(applied=True, alpha=0.1)

    def gamma_stub(project_path, *, write_guard=None):
        observed.append(("gamma", write_guard))
        return SimpleNamespace(applied=True, gamma=1.2, few_clean_steps=False)

    def corrected_stub(project_path, *, write_guard=None):
        observed.append(("corrected", write_guard))
        return SimpleNamespace(
            total_failure=False,
            apparent_e_only=False,
            n_corrected=3,
        )

    monkeypatch.setattr(photobleach_module, "compute_photobleach", photobleach_stub)
    monkeypatch.setattr(leakage_module, "compute_leakage_alpha", leakage_stub)
    monkeypatch.setattr(gamma_module, "compute_gamma", gamma_stub)
    monkeypatch.setattr(correct_module, "compute_corrected_fret", corrected_stub)

    detail = run_correct_stage(path, write_guard=guard)

    assert observed == [
        ("photobleach", guard),
        ("leakage", guard),
        ("gamma", guard),
        ("corrected", guard),
    ]
    assert "3 corrected" in detail


@pytest.mark.parametrize("few", [True, False])
def test_correct_stage_detail_flags_a_gamma_from_few_clean_steps(
    tmp_path: Path, monkeypatch, few: bool
) -> None:
    """A γ resting on few clean steps is named in the stage detail and flagged (ADR-0134)."""
    from tether.project import correct as correct_module
    from tether.project import gamma as gamma_module
    from tether.project import leakage as leakage_module
    from tether.project import photobleach as photobleach_module

    path = tmp_path / "shape.tether"
    create_project(path)
    monkeypatch.setattr(
        photobleach_module,
        "compute_photobleach",
        lambda p, **kw: SimpleNamespace(n_donor_bleached=1, n_acceptor_bleached=1),
    )
    monkeypatch.setattr(
        leakage_module,
        "compute_leakage_alpha",
        lambda p, **kw: SimpleNamespace(applied=True, alpha=0.1),
    )
    monkeypatch.setattr(
        gamma_module,
        "compute_gamma",
        lambda p, **kw: SimpleNamespace(
            applied=True, gamma=1.873, few_clean_steps=few, n_step_clean=20, n_step_evaluated=45
        ),
    )
    monkeypatch.setattr(
        correct_module,
        "compute_corrected_fret",
        lambda p, **kw: SimpleNamespace(total_failure=False, apparent_e_only=False, n_corrected=3),
    )
    detail = run_correct_stage(path)
    assert "γ=1.873" in detail
    if few:
        assert "γ from few clean steps: 20 of 45 (flagged)" in detail
    else:
        assert "clean steps" not in detail
        assert "(flagged)" not in detail


def test_integration_real_correct_stage_withheld_alpha(tmp_path: Path) -> None:
    out = tmp_path / "video_010.tether"

    def build_store_extract(movie_path, output_path, **kwargs):
        _build_real_store(Path(output_path))
        return SimpleNamespace(n_molecules=3, low_confidence_registration=False)

    jobs = [MovieJob(movie_path=tmp_path / "video_010.tif", output_path=out)]
    # _correct is left as the default (run_correct_stage — the real ordered pass).
    summary = run_batch(
        jobs,
        idealize=False,
        _extract=build_store_extract,
        _idealize=_raising_idealize,
    )

    r = summary.results[0]
    assert r.stages[STAGE_EXTRACT].status == STATUS_DONE
    assert r.stages[STAGE_CORRECT].status == STATUS_DONE
    # Fewer than min_qualifying_traces molecules → α withheld → apparent-E fallback.
    detail = r.stages[STAGE_CORRECT].detail
    assert "withheld" in detail
    assert "apparent-E" in detail

    # The real corrected-FRET pass wrote its provenance, and no NaN factor was stamped.
    with h5py.File(out, "r") as f:
        assert "/settings/correction" in f
        assert "/settings/batch" in f
        table = f["molecules/table"][:]
        assert np.all(np.isnan(table["alpha"]))  # withheld → NaN sentinel, never fabricated


# --- Sidecar supervision (PR7-B, ADR-0031) -----------------------------------
#
# All supervision is driven through injected seams (a fake startup `_probe` and idealize
# runners that raise SidecarError with a chosen `transient` flag) — no real sidecar env.


def _probe_available(supervision):
    return ProbeResult(available=True, detail="ready")


def _probe_unavailable(supervision):
    return ProbeResult(available=False, detail="no sidecar interpreter")


def _idealize_flaky(*, transient_fails: int = 0, deterministic: bool = False):
    """Idealize stub that raises before writing, then succeeds; counts calls per movie."""
    calls: dict[str, int] = {}

    def run(output_path, **kwargs):
        stem = Path(output_path).stem
        calls[stem] = calls.get(stem, 0) + 1
        if deterministic:
            raise SidecarError(f"bad fit: {stem}", transient=False)
        if calls[stem] <= transient_fails:
            raise SidecarError(f"sidecar crash {calls[stem]}: {stem}", transient=True)
        _add_group(Path(output_path), "idealization/vbconhmm")
        return SimpleNamespace(model_name="vbconhmm", nstates=2, molecule_keys=["m1"])

    run.calls = calls  # type: ignore[attr-defined]
    return run


def test_sidecar_unavailable_defers_idealization(tmp_path: Path) -> None:
    jobs = _jobs(tmp_path, "a", "b")
    # A failed startup probe defers idealization: the idealize runner is never invoked
    # (the raising stub proves it), yet extract + correct complete and the run is clean.
    summary = _run(
        jobs,
        supervision=SidecarSupervision(),
        _probe=_probe_unavailable,
        _idealize=_raising_idealize,
    )
    for r in summary.results:
        assert r.stages[STAGE_EXTRACT].status == STATUS_DONE
        assert r.stages[STAGE_CORRECT].status == STATUS_DONE
        assert r.stages[STAGE_IDEALIZE].status == STATUS_DEFERRED
        assert r.ok  # deferred is not a movie failure
        assert r.deferred == [STAGE_IDEALIZE]
    assert summary.n_failed == 0
    assert summary.n_deferred == 2  # #647: the count `tether batch` exits 3 on
    assert summary.deferred_by_stage() == {STAGE_IDEALIZE: 2}
    report = summary.format_report()
    assert "idealize=deferred" in report
    assert "Deferred: idealize in 2 of 2 movie(s)" in report
    assert "FAIL" not in report


def test_idealize_not_requested_is_never_counted_deferred(tmp_path: Path) -> None:
    """A stage the user did not ask for is ``not-requested``, not ``deferred`` (#647)."""
    summary = _run(
        _jobs(tmp_path, "a"),
        idealize=False,
        supervision=SidecarSupervision(),
        _probe=_probe_unavailable,
        _idealize=_raising_idealize,
    )
    assert summary.n_deferred == 0
    assert summary.deferred_by_stage() == {}
    assert "Deferred:" not in summary.format_report()


def test_deferred_idealization_resumes_when_sidecar_returns(tmp_path: Path) -> None:
    jobs = _jobs(tmp_path, "x")
    first = _run(
        jobs,
        supervision=SidecarSupervision(),
        _probe=_probe_unavailable,
        _idealize=_raising_idealize,
    )
    assert first.results[0].stages[STAGE_IDEALIZE].status == STATUS_DEFERRED

    # Resume with a live sidecar: extract + correct are skipped via checkpoint (the
    # raising stubs prove it), and only the deferred idealize stage runs.
    second = _run(
        jobs,
        supervision=SidecarSupervision(),
        _probe=_probe_available,
        _extract=_raising_extract,
        _correct=_raising_correct,
        _idealize=_idealize_stub(),
    )
    r = second.results[0]
    assert r.stages[STAGE_EXTRACT].status == STATUS_SKIPPED
    assert r.stages[STAGE_CORRECT].status == STATUS_SKIPPED
    assert r.stages[STAGE_IDEALIZE].status == STATUS_DONE


def test_transient_sidecar_failure_is_restarted(tmp_path: Path) -> None:
    jobs = _jobs(tmp_path, "x")
    stub = _idealize_flaky(transient_fails=2)
    log = BatchLog()
    summary = _run(
        jobs, supervision=SidecarSupervision(), _probe=_probe_available, _idealize=stub, log=log
    )
    r = summary.results[0]
    assert r.stages[STAGE_IDEALIZE].status == STATUS_DONE
    assert stub.calls["x"] == 3  # 1 initial attempt + 2 restarts, then success
    warns = [
        rec
        for rec in log.records
        if rec["stage"] == STAGE_IDEALIZE and rec["status"] == STATUS_WARNING
    ]
    assert len(warns) == 2
    assert "restart 1/3" in warns[0]["detail"]
    assert "restart 2/3" in warns[1]["detail"]


def test_restart_exhaustion_fails_only_that_movie(tmp_path: Path) -> None:
    jobs = _jobs(tmp_path, "bad", "good")

    def _idealize(output_path, **kwargs):
        stem = Path(output_path).stem
        if stem == "bad":
            raise SidecarError(f"sidecar crash: {stem}", transient=True)
        _add_group(Path(output_path), "idealization/vbconhmm")
        return SimpleNamespace(model_name="vbconhmm", nstates=2, molecule_keys=["m1"])

    summary = _run(
        jobs,
        supervision=SidecarSupervision(max_restarts=2),
        _probe=_probe_available,
        _idealize=_idealize,
    )
    by = {r.job.label: r for r in summary.results}
    assert by["bad"].stages[STAGE_IDEALIZE].status == STATUS_FAILED
    assert "after 2 restart(s)" in by["bad"].stages[STAGE_IDEALIZE].error
    # The failing movie is isolated: the other movie idealizes fine and the queue survives.
    assert by["good"].stages[STAGE_IDEALIZE].status == STATUS_DONE
    assert by["good"].ok
    assert summary.n_failed == 1


def test_deterministic_sidecar_error_not_restarted(tmp_path: Path) -> None:
    jobs = _jobs(tmp_path, "x")
    stub = _idealize_flaky(deterministic=True)
    summary = _run(
        jobs,
        supervision=SidecarSupervision(max_restarts=3),
        _probe=_probe_available,
        _idealize=stub,
    )
    r = summary.results[0]
    assert r.stages[STAGE_IDEALIZE].status == STATUS_FAILED
    assert stub.calls["x"] == 1  # a sidecar-reported fit error is not retried
    assert "bad fit" in r.stages[STAGE_IDEALIZE].error


def test_available_sidecar_runs_idealize_normally(tmp_path: Path) -> None:
    summary = _run(_jobs(tmp_path, "x"), supervision=SidecarSupervision(), _probe=_probe_available)
    assert summary.results[0].stages[STAGE_IDEALIZE].status == STATUS_DONE


def test_supervision_owns_timeout_and_sidecar_python(tmp_path: Path) -> None:
    seen: dict[str, object] = {}

    def _idealize(output_path, **kwargs):
        seen.update(kwargs)
        _add_group(Path(output_path), "idealization/vbconhmm")
        return SimpleNamespace(model_name="vbconhmm", nstates=2, molecule_keys=["m1"])

    _run(
        _jobs(tmp_path, "x"),
        supervision=SidecarSupervision(timeout=42.0, sidecar_python="/x/py"),
        _probe=_probe_available,
        _idealize=_idealize,
        idealize_kwargs={"timeout": 999, "sidecar_python": "/other", "model_type": "vbconhmm"},
    )
    # Supervision wins for the two keys it owns; unrelated kwargs pass through untouched.
    assert seen["timeout"] == 42.0
    assert seen["sidecar_python"] == "/x/py"
    assert seen["model_type"] == "vbconhmm"


def test_no_defer_skips_probe_and_runs_idealize(tmp_path: Path) -> None:
    probed = {"called": False}

    def _probe(supervision):
        probed["called"] = True
        return ProbeResult(available=False, detail="unused")

    summary = _run(
        _jobs(tmp_path, "x"),
        supervision=SidecarSupervision(defer_if_unavailable=False),
        _probe=_probe,
        _idealize=_idealize_stub(),
    )
    assert probed["called"] is False  # no probe when deferral is disabled
    assert summary.results[0].stages[STAGE_IDEALIZE].status == STATUS_DONE


# --- Replacing an existing output holds its writer lock (#346, ADR-0112) -----


def test_overwrite_of_an_unextracted_output_publishes_under_its_lock(tmp_path: Path) -> None:
    jobs = _jobs(tmp_path, "a")
    create_project(jobs[0].output_path)  # exists, but holds no extraction
    seen: list[object] = []
    stub = _extract_stub()

    def runner(movie_path, output_path, **kwargs):
        seen.append(kwargs.get("publish_guard"))
        assert lock.read_lock(output_path) is not None
        return stub(movie_path, output_path, **kwargs)

    summary = _run(jobs, overwrite=True, _extract=runner)

    assert summary.results[0].stages[STAGE_EXTRACT].status == STATUS_DONE
    assert len(seen) == 1
    assert callable(seen[0])
    assert lock.read_lock(jobs[0].output_path) is None


def test_overwrite_of_an_output_another_writer_holds_fails_that_movie(tmp_path: Path) -> None:
    jobs = _jobs(tmp_path, "a")
    create_project(jobs[0].output_path)
    foreign = lock.acquire(
        jobs[0].output_path, identity=lock.LockIdentity(host="OTHER", user="bob", pid=999)
    )

    summary = _run(jobs, overwrite=True, _extract=_raising_extract)

    r = summary.results[0]
    assert r.stages[STAGE_EXTRACT].status == STATUS_FAILED
    assert "locked" in (r.stages[STAGE_EXTRACT].error or "")
    assert lock.read_lock(jobs[0].output_path) == foreign
    # The refused job never owned the project, so it stamped no provenance into it.
    with h5py.File(jobs[0].output_path, "r") as f:
        assert "batch" not in f["settings"]


def test_a_fresh_extract_that_loses_the_output_race_stamps_nothing(tmp_path: Path) -> None:
    """Another writer's project at the output path never gets this job's provenance."""
    jobs = _jobs(tmp_path, "a")

    def runner(movie_path, output_path, **kwargs):
        create_project(output_path)  # another writer published here first
        raise RuntimeError(f"{Path(output_path).name} exists; replacing it needs its writer lock")

    summary = _run(jobs, _extract=runner)

    assert summary.results[0].stages[STAGE_EXTRACT].status == STATUS_FAILED
    with h5py.File(jobs[0].output_path, "r") as f:
        assert "batch" not in f["settings"]


def test_the_provenance_stamp_holds_the_writer_lock(tmp_path: Path) -> None:
    """A writer that opens the project after this job published it stops the stamp."""
    jobs = _jobs(tmp_path, "a")
    stub = _extract_stub()
    foreign: list[lock.LockInfo] = []

    def runner(movie_path, output_path, **kwargs):
        result = stub(movie_path, output_path, **kwargs)
        foreign.append(
            lock.acquire(output_path, identity=lock.LockIdentity(host="OTHER", user="bob", pid=9))
        )
        return result

    summary = _run(jobs, _extract=runner)

    assert summary.results[0].stages[STAGE_EXTRACT].status == STATUS_DONE
    assert lock.read_lock(jobs[0].output_path) == foreign[0]
    with h5py.File(jobs[0].output_path, "r") as f:
        assert "batch" not in f["settings"]


def test_the_provenance_stamp_releases_its_writer_lock(tmp_path: Path) -> None:
    jobs = _jobs(tmp_path, "a")

    _run(jobs)

    assert lock.read_lock(jobs[0].output_path) is None
    with h5py.File(jobs[0].output_path, "r") as f:
        assert "batch" in f["settings"]
