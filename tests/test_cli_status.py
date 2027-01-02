# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""``tether status`` and :func:`tether.project.readiness.read_project_readiness` (#896).

The acceptance criteria of #896, one test or more each:

* one Qt-free function returns the readiness record, and ``tether status`` calls it (the
  application's call is in ``tests/test_shell_readiness.py``);
* the command opens the project read-only and takes no write lock, as ``tether info`` does;
* the text names each stage, its state, each stale item with its reason, and the next step;
* ``--json`` has a schema version, and its keys are the ones ``docs/cli.md`` documents;
* ``--require STAGE`` exits 3 when the stage is not ready;
* a stage that a later issue adds reads "not available in this version";
* a new project, a project with a stale fit and a project with an interrupted job.

Plus the item moved from #925: the correction state of G03 is shown by its name; from
#933: curated traces with no finished correction lead to the correction step; from
#929: the frozen correction versions are listed and the applied one is named; and from
#957: the deposit records are listed, and a sandbox record never reads as a publication. The stores
come from the shared test-only builder ``tests/_analysis_store.py``; nothing here is a
scientific oracle.
"""

from __future__ import annotations

import ast
import dataclasses
import hashlib
import json
import re
from pathlib import Path

import numpy as np
import pytest

pytest.importorskip("h5py")

import h5py  # noqa: E402

from _analysis_store import MEANS, build_store_with_model, reg_map  # noqa: E402
from tether import cli  # noqa: E402
from tether.cli import main  # noqa: E402
from tether.imaging.calibrate import write_calibration  # noqa: E402
from tether.project import Project, jobs, lock  # noqa: E402
from tether.project import correction_states as cs  # noqa: E402
from tether.project import readiness as rd  # noqa: E402
from tether.services import ExtractRequest  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
PAGE = ROOT / "docs" / "cli.md"
SOURCE = ROOT / "src" / "tether" / "project" / "readiness.py"
_FIXTURES = Path(__file__).parent / "fixtures"
_QT = ("PySide6", "PySide2", "PyQt6", "PyQt5", "shiboken6", "qtpy", "pyqtgraph", "napari")

_STATES = np.array([[0, 0, 1, 1, 2], [1, 1, 2, 2, 0], [0, 1, 1, 0, 0], [2, 2, 2, 1, 1]])


def _store(tmp_path: Path, *, stale: bool = False, mapped: bool = True) -> Path:
    """Four molecules, one movie with a map, one fit; the last molecule stale when asked."""
    project, _keys = build_store_with_model(
        tmp_path, _STATES, MEANS, stale=[False, False, False, stale]
    )
    if mapped:  # as tether extract stores it: /calibration/<id>, named by the movie row
        write_calibration(project.path, reg_map(), calibration_id="cal-1")
        with h5py.File(project.path, "r+") as f:
            movies = f["movies"]["table"]
            row = movies[0]
            row["calibration_id"] = "cal-1"
            movies[0] = row
    return project.path


def _states(r: rd.ProjectReadiness) -> dict[str, str]:
    return {s.key: s.state.value for s in r.stages}


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


# --- one Qt-free function ------------------------------------------------------------------


def test_the_readiness_module_imports_no_qt() -> None:
    names: set[str] = set()
    for node in ast.walk(ast.parse(SOURCE.read_text(encoding="utf-8"))):
        if isinstance(node, ast.Import):
            names.update(a.name for a in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            names.add(node.module)
    assert not {n for n in names if n.split(".")[0] in _QT}


def test_the_command_prints_what_the_function_returns(tmp_path: Path, monkeypatch, capsys) -> None:
    path = _store(tmp_path)
    calls: list[str] = []
    real = rd.read_project_readiness

    def spy(p):
        calls.append(str(p))
        return real(p)

    monkeypatch.setattr(rd, "read_project_readiness", spy)
    assert main(["status", "--json", str(path)]) == 0
    assert calls == [str(path)]
    document = json.loads(capsys.readouterr().out)
    expected = real(path).to_dict()
    assert {k: document[k] for k in expected} == expected


def test_the_command_reads_through_the_status_service(tmp_path: Path, monkeypatch) -> None:
    from tether.services import status

    seen: list[str] = []
    real = status.project_status
    monkeypatch.setattr(status, "project_status", lambda p: seen.append(str(p)) or real(p))
    path = _store(tmp_path)
    assert main(["status", str(path)]) == 0
    assert seen == [str(path)]


def test_the_require_choices_are_the_stages() -> None:
    assert tuple(key for key, *_ in rd.STAGES) == cli._STATUS_STAGES
    assert [s for s, _ in rd.SECTIONS] == ["prepare", "curate", "analyze", "deposit"]


# --- the three project states of the issue -----------------------------------------------


def test_a_new_project(tmp_path: Path, capsys) -> None:
    path = tmp_path / "new.tether"
    Project.create(path)
    r = rd.read_project_readiness(path)
    assert _states(r) == {
        "sources": "not_started",
        "map": "not_started",
        "traces": "not_started",
        "curation": "not_started",
        "corrections": "not_started",
        "analysis_sets": "not_started",
        "fits": "not_started",
        "results": "not_started",
        "deposit": "not_started",
    }
    assert r.stale == r.jobs == ()
    assert (r.next_step.stage, r.next_step.section) == ("sources", "prepare")

    assert main(["status", str(path)]) == 0
    out = capsys.readouterr().out
    assert "  Prepare\n    sources and geometry: not started (no movie)\n" in out
    assert "    corrections: not started (correction state APPARENT_REVIEW)\n" in out
    assert "  stale: none\n  jobs: none\n" in out
    assert out.rstrip().endswith("next step: " + r.next_step.action)


def test_a_project_with_a_stale_fit(tmp_path: Path, capsys) -> None:
    path = _store(tmp_path, stale=True)
    r = rd.read_project_readiness(path)
    states = _states(r)
    assert states["sources"] == states["map"] == states["traces"] == "ready"
    assert states["fits"] == "stale"
    assert r.stale == (
        rd.StaleItem(
            "fits",
            "fit vbconhmm",
            "1 of 4 molecules changed since the fit (their traces, window or correction factors)",
        ),
    )
    # A stale result comes before a stage that is only not started yet.
    assert r.next_step.stage == "fits"
    assert "--stale-only" in r.next_step.action

    assert main(["status", str(path)]) == 0
    out = capsys.readouterr().out
    assert "    fits: stale (1 model)\n" in out
    assert "  stale: 1\n    fit vbconhmm: 1 of 4 molecules changed since the fit" in out

    (tmp_path / "fresh").mkdir()
    fresh = rd.read_project_readiness(_store(tmp_path / "fresh"))
    assert fresh.stage("fits").state is rd.StageState.READY
    assert fresh.stale == ()


def test_a_stale_fit_imported_from_tmaven_is_handed_back_not_refit(tmp_path: Path) -> None:
    import h5py

    path = _store(tmp_path, stale=True)
    with h5py.File(path, "r+") as f:
        f["idealization"]["vbconhmm"].attrs["nstates_selected_by"] = "imported"
    r = rd.read_project_readiness(path)
    fits = r.stage("fits")
    assert fits.state is rd.StageState.STALE
    # ``--stale-only`` skips an imported fit, so it is never the step that finishes one.
    assert "--stale-only" not in fits.action.replace("--stale-only never", "")
    assert fits.action.startswith("hand the molecules of vbconhmm to tMAVEN again")
    assert r.next_step.action == fits.action


def test_a_project_with_an_interrupted_job(tmp_path: Path, capsys) -> None:
    path = _store(tmp_path)
    project = Project(path)
    project.acquire_lock()
    job = jobs.submit_job(project, ExtractRequest(movie="m.tif", output="m.tether"), ("a", "b"))

    def work(part: str, _cancel: jobs.CancelToken) -> None:
        if part == "b":
            raise KeyboardInterrupt

    with pytest.raises(KeyboardInterrupt):
        jobs.run_job(project, job.job_id, work)
    project.release_lock()

    r = rd.read_project_readiness(path)
    assert r.jobs == (rd.JobStatus(job.job_id, "extract", "traces", "interrupted", 2, 1, ""),)
    assert r.next_step == rd.NextStep(
        "traces",
        "prepare",
        f"retry the interrupted extract job {job.job_id[:8]} (1 of 2 parts are complete)",
    )
    assert main(["status", str(path)]) == 0
    out = capsys.readouterr().out
    assert f"  jobs: 1\n    {job.job_id[:8]} extract: interrupted, 1 of 2 parts complete\n" in out
    assert out.rstrip().endswith(r.next_step.action)


def test_a_success_clears_only_an_earlier_failed_attempt(tmp_path: Path, monkeypatch) -> None:
    path = _store(tmp_path)
    project = Project(path)
    request = ExtractRequest(movie="m.tif", output="m.tether")
    times = iter(f"2026-11-20T00:00:{second:02d}.000000+00:00" for second in range(10))
    monkeypatch.setattr(jobs, "_now", lambda: next(times))

    def fail(_part: str, _cancel: jobs.CancelToken) -> None:
        raise ValueError("boom")

    project.acquire_lock()
    try:
        first = jobs.submit_job(project, request, ("a",))
        jobs.run_job(project, first.job_id, fail)
        retry = f"retry the failed extract job {first.job_id[:8]} (0 of 1 parts are complete)"
        assert rd.read_project_readiness(path).next_step.action == retry

        second = jobs.submit_job(project, request, ("a",))
        jobs.run_job(project, second.job_id, lambda _part, _cancel: None)
        assert rd.read_project_readiness(path).next_step.action != retry

        jobs.retry_job(project, first.job_id, fail)
        assert rd.read_project_readiness(path).next_step.action == retry
    finally:
        project.release_lock()


# --- stale marks, the correction state, an analysis-only import ----------------------------


def test_a_movie_without_a_map_is_named(tmp_path: Path) -> None:
    r = rd.read_project_readiness(_store(tmp_path, mapped=False))
    assert r.stage("map").state is rd.StageState.IN_PROGRESS
    assert r.stage("map").detail == "1 of 1 movies have no map"


def test_a_stale_mark_names_the_record_and_the_reason(tmp_path: Path, capsys) -> None:
    path = _store(tmp_path)
    project = Project(path)
    with project.write_lock():
        jobs.record_inputs(project, "trace_generation", "g1", {("map", "m1"): "v1"})
        jobs.set_stale_marks(project, "map", "m1", "v2")
    r = rd.read_project_readiness(path)
    assert r.stage("traces").state is rd.StageState.STALE
    assert r.stale[0] == rd.StaleItem("traces", "Trace generation g1", "Map edit (Map m1 changed)")
    assert r.next_step.stage == "traces"
    assert main(["status", str(path)]) == 0
    assert "    Trace generation g1: Map edit (Map m1 changed)\n" in capsys.readouterr().out


def test_a_stale_record_made_again_is_no_longer_stale(tmp_path: Path) -> None:
    """Marks are kept for ever; a record made again from the edited input supersedes one."""
    path = _store(tmp_path)
    project = Project(path)
    with project.write_lock():
        jobs.record_inputs(project, "trace_generation", "g1", {("map", "m1"): "v1"})
        jobs.record_inputs(project, "correction_version", "c1", {("trace_generation", "g1"): "h1"})
        jobs.set_stale_marks(project, "map", "m1", "v2")
    r = rd.read_project_readiness(path)
    assert {s.stage for s in r.stale} == {"traces", "corrections"}

    with project.write_lock():  # a new trace generation from the edited map
        jobs.record_inputs(project, "trace_generation", "g2", {("map", "m1"): "v2"})
    r = rd.read_project_readiness(path)
    assert r.stage("traces").state is rd.StageState.READY
    assert [s.item for s in r.stale] == ["Correction version c1"]  # not made again yet
    assert main(["status", "--require", "traces", str(path)]) == 0

    with project.write_lock():  # and a new correction version from that generation
        jobs.record_inputs(project, "correction_version", "c2", {("trace_generation", "g2"): "h2"})
    assert rd.read_project_readiness(path).stale == ()


def test_a_record_made_again_for_one_movie_leaves_the_other_stale(tmp_path: Path) -> None:
    """Two generations share a map; remaking one after a map edit leaves the other stale."""
    path = _store(tmp_path)
    project = Project(path)
    with project.write_lock():
        for gen, movie in (("a1", "A"), ("b1", "B")):
            jobs.record_inputs(
                project,
                "trace_generation",
                gen,
                {("map", "m1"): "v1", ("source_movie", movie): f"s{movie}"},
            )
        jobs.set_stale_marks(project, "map", "m1", "v2")
        jobs.record_inputs(
            project,
            "trace_generation",
            "a2",
            {("map", "m1"): "v2", ("source_movie", "A"): "sA"},
        )
    r = rd.read_project_readiness(path)
    assert [s.item for s in r.stale] == ["Trace generation b1"]
    assert r.stage("traces").state is rd.StageState.STALE
    assert main(["status", "--require", "traces", str(path)]) == 3

    with project.write_lock():
        jobs.record_inputs(
            project,
            "trace_generation",
            "b2",
            {("map", "m1"): "v2", ("source_movie", "B"): "sB"},
        )
    assert rd.read_project_readiness(path).stale == ()


def test_a_record_made_again_from_fewer_inputs_leaves_the_mark(tmp_path: Path) -> None:
    """A correction version made from two generations is not replaced by one made from one."""
    path = _store(tmp_path)
    project = Project(path)
    ins = {("trace_generation", "gA"): "hA", ("trace_generation", "gB"): "hB"}
    with project.write_lock():
        jobs.record_inputs(project, "correction_version", "c1", ins)
        jobs.set_stale_marks(project, "trace_generation", "gA", "hA2")
        jobs.record_inputs(project, "correction_version", "c2", {("trace_generation", "gA"): "hA2"})
    assert [s.item for s in rd.read_project_readiness(path).stale] == ["Correction version c1"]

    with project.write_lock():
        jobs.record_inputs(
            project,
            "correction_version",
            "c3",
            {("trace_generation", "gA"): "hA2", ("trace_generation", "gB"): "hB"},
        )
    assert rd.read_project_readiness(path).stale == ()


def test_a_record_made_again_from_every_input_made_again_is_not_stale(tmp_path: Path) -> None:
    """A map edit stales two generations and the correction made from both; remake all three."""
    path = _store(tmp_path)
    project = Project(path)
    with project.write_lock():
        for gen, movie in (("a1", "A"), ("b1", "B")):
            jobs.record_inputs(
                project,
                "trace_generation",
                gen,
                {("map", "m1"): "v1", ("source_movie", movie): f"s{movie}"},
            )
        jobs.record_inputs(
            project,
            "correction_version",
            "c1",
            {("trace_generation", "a1"): "ha1", ("trace_generation", "b1"): "hb1"},
        )
        jobs.set_stale_marks(project, "map", "m1", "v2")
        jobs.record_inputs(
            project, "trace_generation", "a2", {("map", "m1"): "v2", ("source_movie", "A"): "sA"}
        )
        jobs.record_inputs(
            project,
            "correction_version",
            "c2",
            {("trace_generation", "a2"): "ha2", ("trace_generation", "b1"): "hb1"},
        )
    r = rd.read_project_readiness(path)
    assert {s.item for s in r.stale} == {"Trace generation b1", "Correction version c1"}

    with project.write_lock():
        jobs.record_inputs(
            project, "trace_generation", "b2", {("map", "m1"): "v2", ("source_movie", "B"): "sB"}
        )
        jobs.record_inputs(
            project,
            "correction_version",
            "c3",
            {("trace_generation", "a2"): "ha2", ("trace_generation", "b2"): "hb2"},
        )
    after = rd.read_project_readiness(path)
    assert after.stale == ()
    assert after.stage("corrections").state is not rd.StageState.STALE
    assert main(["status", "--require", "traces", str(path)]) == 0


def test_a_record_made_again_after_an_edit_is_undone_is_not_stale(tmp_path: Path) -> None:
    """An edited map put back as it was: a generation made from it then is current."""
    path = _store(tmp_path)
    project = Project(path)
    with project.write_lock():
        jobs.record_inputs(project, "trace_generation", "g1", {("map", "m1"): "v1"})
        jobs.set_stale_marks(project, "map", "m1", "v2")
        jobs.set_stale_marks(project, "map", "m1", "v1")  # the edit undone
        jobs.record_inputs(project, "trace_generation", "g2", {("map", "m1"): "v1"})
    r = rd.read_project_readiness(path)
    assert r.stale == ()
    assert r.stage("traces").state is rd.StageState.READY


# --- extraction records the inputs of each trace generation (#1503) --------------------------


def _extracted(tmp_path: Path) -> tuple[Path, Path]:
    """A project made by ``tether extract`` from the small movie of ``_generation_store``."""
    import _generation_store as gs  # noqa: PLC0415 - needs tifffile, gated with the store

    movie = gs.movie_file(tmp_path)
    project = tmp_path / "experiment.tether"
    args = ["extract", str(movie), "-o", str(project), "--detection-mode", "intensity"]
    assert main([*args, "--detection-threshold", str(gs.HIGH), "--window", "21"]) == 0
    return project, movie


def _movie_row(project: Path) -> tuple[str, str, str]:
    with h5py.File(project, "r") as f:
        row = f["movies"]["table"][0]
    return tuple(
        v.decode() if isinstance(v, bytes) else str(v)
        for v in (row["movie_id"], row["sha256"], row["calibration_id"])
    )  # type: ignore[return-value]


def _set_movie_field(project: Path, field: str, value: str) -> None:
    with h5py.File(project, "r+") as f:
        movies = f["movies"]["table"]
        row = movies[0]
        row[field] = value
        movies[0] = row


def _inputs_by_generation(project: Path) -> dict[str, dict[tuple[str, str], str]]:
    out: dict[str, dict[tuple[str, str], str]] = {}
    for r in jobs.read_recorded_inputs(project):
        assert r.node == "trace_generation"
        out.setdefault(r.instance, {})[(r.upstream_node, r.upstream_instance)] = r.identity
    return out


def test_tether_extract_records_the_inputs_of_the_new_generation_once(tmp_path: Path) -> None:
    from tether.io.generations import active_generation  # noqa: PLC0415

    project, movie = _extracted(tmp_path)
    movie_id, sha256, calibration_id = _movie_row(project)
    generation = active_generation(project, movie_id).generation_id
    assert sha256 == _sha256(movie)
    assert _inputs_by_generation(project) == {
        generation: {("source_movie", movie_id): sha256, ("map", movie_id): calibration_id}
    }
    r = rd.read_project_readiness(project)
    assert r.stale == ()
    assert r.stage("traces").state is rd.StageState.READY


def test_a_new_generation_records_its_own_inputs_and_the_old_one_is_not_stale(
    tmp_path: Path,
) -> None:
    import _generation_store as gs  # noqa: PLC0415
    from tether.io.generations import read_generations  # noqa: PLC0415

    project, movie = _extracted(tmp_path)
    gs.reextract(project, movie, gs.LOW)
    movie_id, sha256, calibration_id = _movie_row(project)
    old, new = read_generations(project, movie_id)
    recorded = _inputs_by_generation(project)
    assert set(recorded) == {old.generation_id, new.generation_id}
    assert recorded[new.generation_id] == {
        ("source_movie", movie_id): sha256,
        ("map", movie_id): calibration_id,
    }
    # The old generation recorded the map it was made with; it has been made again.
    assert recorded[old.generation_id][("map", movie_id)] != calibration_id
    assert rd.read_project_readiness(project).stale == ()


def test_an_appended_movie_records_the_inputs_of_its_generation(tmp_path: Path) -> None:
    import _generation_store as gs  # noqa: PLC0415
    from tether.project.extract import add_movie_to_project  # noqa: PLC0415

    project, _ = _extracted(tmp_path)
    other = tmp_path / "other"
    other.mkdir()
    second = gs.movie_file(other)
    second.write_bytes(second.read_bytes() + b"\0" * 16)  # other bytes, same frames
    with lock.publish_lock(project) as guard:
        summary = add_movie_to_project(
            project, second, options=gs.options(gs.HIGH), publish_guard=guard
        )
    by_movie = {
        upstream: identity
        for inputs in _inputs_by_generation(project).values()
        for (node, upstream), identity in inputs.items()
        if node == "source_movie"
    }
    assert by_movie[summary.movie_id] == summary.movie_sha256
    assert len(by_movie) == 2
    assert rd.read_project_readiness(project).stale == ()


@pytest.mark.parametrize(
    ("field", "upstream", "event"),
    [
        (
            "sha256",
            "Source movie",
            "Source change: the bytes no longer match the registered SHA-256",
        ),
        ("calibration_id", "Map", "Map edit"),
    ],
)
def test_a_changed_movie_checksum_or_map_makes_the_generation_stale(
    tmp_path: Path, capsys, field: str, upstream: str, event: str
) -> None:
    from tether.io.generations import active_generation  # noqa: PLC0415

    project, _ = _extracted(tmp_path)
    movie_id = _movie_row(project)[0]
    generation = active_generation(project, movie_id).generation_id
    _set_movie_field(project, field, "0" * 64 if field == "sha256" else "cal-edited")
    r = rd.read_project_readiness(project)
    reason = f"{event} ({upstream} {movie_id} changed since the generation was made)"
    assert r.stale == (rd.StaleItem("traces", f"Trace generation {generation}", reason),)
    assert r.stage("traces").state is rd.StageState.STALE
    assert jobs.read_stale_marks(project) == []  # the comparison, not a mark
    capsys.readouterr()
    assert main(["status", str(project)]) == 0
    assert f"    Trace generation {generation}: {reason}\n" in capsys.readouterr().out
    assert main(["status", "--require", "traces", str(project)]) == 3


def test_a_store_without_recorded_inputs_reads_as_before(tmp_path: Path) -> None:
    """A store written before #1503 has no recorded inputs, so nothing is compared."""
    project, _ = _extracted(tmp_path)
    with h5py.File(project, "r+") as f:
        del f["settings"]["recorded_inputs"]
    _set_movie_field(project, "calibration_id", "cal-edited")
    r = rd.read_project_readiness(project)
    assert r.stale == ()
    assert r.stage("traces").state is rd.StageState.READY


def test_a_running_job_is_waited_for_and_never_started_again(tmp_path: Path) -> None:
    path = tmp_path / "new.tether"
    project = Project.create(path)
    project.acquire_lock()
    job = jobs.submit_job(project, ExtractRequest(movie="m.tif", output="m.tether"), ("a",))
    seen: list[rd.ProjectReadiness] = []
    jobs.run_job(project, job.job_id, lambda *_: seen.append(rd.read_project_readiness(path)))
    project.release_lock()

    (during,) = seen
    wait = f"wait for the running extract job {job.job_id[:8]}"
    assert during.stage("traces").state is rd.StageState.RUNNING
    assert during.stage("traces").action == wait
    assert during.next_step == rd.NextStep("traces", "prepare", wait)
    # Done: the stage is read from the store again, and nothing is waited for.
    after = rd.read_project_readiness(path)
    assert after.stage("traces").state is rd.StageState.NOT_STARTED
    assert after.next_step.stage == "sources"


def test_the_correction_state_is_shown_by_its_name(tmp_path: Path, capsys) -> None:
    path = _store(tmp_path)
    project = Project(path)
    with project.write_lock():
        cs.send_event(project, cs.CorrectionEvent.FINISH_INITIAL_CURATION, cs.Actor.person("t"))
    r = rd.read_project_readiness(path)
    assert r.correction_state == "BLEEDTHROUGH_REQUIRED"
    assert r.stage("corrections").state is rd.StageState.IN_PROGRESS
    # The initial curation was finished, though some molecules are undecided.
    assert r.stage("curation").state is rd.StageState.READY
    assert r.next_step.stage == "corrections"
    assert main(["status", str(path)]) == 0
    out = capsys.readouterr().out
    assert "    corrections: in progress (correction state BLEEDTHROUGH_REQUIRED)\n" in out


def test_every_correction_state_has_a_next_action() -> None:
    assert set(rd._CORRECTION_ACTIONS) == {s.value for s in cs.CorrectionState}
    assert [s for s, a in rd._CORRECTION_ACTIONS.items() if not a] == ["ANALYSIS_READY"]


def test_an_analysis_only_import_starts_at_curation(tmp_path: Path) -> None:
    from tether.idealize import read_smd
    from tether.project.analysis_import import import_analysis_only_project

    out = tmp_path / "ao.tether"
    smd = read_smd(_FIXTURES / "smd_4mol.hdf5")
    import_analysis_only_project(out, source=smd, source_name="smd_4mol.hdf5")
    r = rd.read_project_readiness(out)
    assert r.stage("sources").state is r.stage("map").state is rd.StageState.NOT_NEEDED
    assert r.stage("traces").state is rd.StageState.READY
    assert r.next_step.section == "curate"


# --- curated traces lead to the correction steps (#933) -----------------------------------

#: The states before an approval is in force, and those after it, before the review ends.
_NOT_APPROVED = ("APPARENT_REVIEW", "BLEEDTHROUGH_REQUIRED", "GAMMA_REVIEW", "CALIBRATION_BLOCKED")
_APPROVED_UNREVIEWED = ("CALIBRATION_APPROVED", "CORRECTED_REVIEW", "CALIBRATION_STALE")


def _curated(tmp_path: Path, state: str = "APPARENT_REVIEW", *, stale: bool = False) -> Path:
    """The mapped store with every molecule accepted, its correction state driven to ``state``."""
    from test_correction_states import GOOD, PATH
    from tether.imaging.extract import read_molecules

    path = _store(tmp_path, stale=stale)
    keys = [k.decode() for k in read_molecules(path)["molecule_key"]]
    project = Project(path)
    with project.write_lock():
        for key in keys:
            project.accept(key)
        for event in PATH[cs.CorrectionState(state)]:
            cs.send_event(project, event, cs.Actor.person("t"), **GOOD.get(event, {}))
    return path


@pytest.mark.parametrize("state", _NOT_APPROVED + _APPROVED_UNREVIEWED)
def test_curated_traces_with_no_finished_correction_lead_to_the_correction_steps(
    tmp_path: Path, capsys, state: str
) -> None:
    # #933: with curated traces and no approved correction, the next step that tether
    # status and the guided mode give is the correction step, in Curate and correct.
    path = _curated(tmp_path, state)
    r = rd.read_project_readiness(path)
    assert r.correction_state == state
    assert r.stage("curation").state is rd.StageState.READY
    assert r.next_step == rd.NextStep("corrections", "curate", rd._CORRECTION_ACTIONS[state])
    assert main(["status", "--json", str(path)]) == 0
    assert json.loads(capsys.readouterr().out)["next_step"] == {
        "stage": "corrections",
        "section": "curate",
        "action": rd._CORRECTION_ACTIONS[state],
    }


@pytest.mark.parametrize("state", ["APPARENT_REVIEW", "CORRECTED_REVIEW", "CALIBRATION_STALE"])
def test_the_correction_step_comes_before_a_stale_fit(tmp_path: Path, state: str) -> None:
    # A refit made before the corrections apply goes stale again once they do, because a
    # fit's input hash folds the effective α and γ. So the corrections come first.
    r = rd.read_project_readiness(_curated(tmp_path, state, stale=True))
    assert r.stage("fits").state is rd.StageState.STALE
    assert r.next_step == rd.NextStep("corrections", "curate", rd._CORRECTION_ACTIONS[state])


def test_a_stale_fit_comes_first_once_the_corrections_are_done(tmp_path: Path) -> None:
    r = rd.read_project_readiness(_curated(tmp_path, "ANALYSIS_READY", stale=True))
    assert r.next_step.stage == "fits"
    assert r.next_step.action == rd._REFIT_ACTION


def test_a_stale_fit_comes_first_while_the_curation_is_open(tmp_path: Path) -> None:
    r = rd.read_project_readiness(_store(tmp_path, stale=True))
    assert r.stage("curation").state is not rd.StageState.READY
    assert r.next_step.stage == "fits"


def test_a_finished_correction_review_leaves_no_correction_step(tmp_path: Path) -> None:
    r = rd.read_project_readiness(_curated(tmp_path, "ANALYSIS_READY"))
    assert r.stage("corrections").state is rd.StageState.READY
    # A project with no result is complete (#944).
    assert r.stage("results").state is rd.StageState.NOT_STARTED
    done = "nothing: every stage that a project needs is ready"
    assert r.next_step == rd.NextStep(None, None, done)


# --- stages a later issue adds ------------------------------------------------------------


def test_each_stage_is_in_this_version(tmp_path: Path, capsys) -> None:
    path = _store(tmp_path)
    stages = rd.read_project_readiness(path).stages
    assert [s.key for s in stages if s.state is rd.StageState.NOT_AVAILABLE] == []
    assert main(["status", str(path)]) == 0
    assert "    deposit: not started (no deposit)\n" in capsys.readouterr().out


def test_a_stage_that_has_not_landed_reads_not_available_in_this_version(
    tmp_path: Path, capsys, monkeypatch
) -> None:
    # Every stage is in this version, so one is set back to the issue that added it.
    key, name, section, _issue = rd.STAGES[-1]
    monkeypatch.setattr(rd, "STAGES", (*rd.STAGES[:-1], (key, name, section, 956)))
    path = _store(tmp_path)
    r = rd.read_project_readiness(path)
    later = {s.key: s.issue for s in r.stages if s.state is rd.StageState.NOT_AVAILABLE}
    assert later == {"deposit": 956}
    assert rd.StageState.NOT_AVAILABLE.text == "not available in this version"
    assert main(["status", str(path)]) == 0
    out = capsys.readouterr().out
    assert "    deposit: not available in this version (#956)\n" in out
    # The next step never points at a stage that is not available.
    assert r.next_step.stage not in later


def test_the_deposit_stage_needs_a_record_that_is_no_test(tmp_path: Path) -> None:
    """#956: a draft and a sandbox record leave the stage open, and it is never the next step."""
    path = _store(tmp_path)
    project = Project(path)
    seen = []
    for deposit_id, site, publish in (
        (7, "sandbox", True),
        (8, "production", False),
        (9, "production", True),
    ):
        with project.write_lock():
            _deposit(project, deposit_id, site=site, publish=publish)
        r = rd.read_project_readiness(path)
        stage = r.stage("deposit")
        seen.append((stage.state.value, stage.detail))
        assert r.next_step.stage != "deposit"
    assert seen == [
        ("in_progress", "1 test record"),
        ("in_progress", "1 draft, 1 test record"),
        ("ready", "1 published record"),
    ]


# --- --require ----------------------------------------------------------------------------


def test_require_exits_3_when_a_stage_is_not_ready(tmp_path: Path, capsys) -> None:
    path = _store(tmp_path, stale=True)
    assert main(["status", "--require", "traces", str(path)]) == 0
    assert main(["status", "--require", "traces", "--require", "fits", str(path)]) == 3
    assert "tether status: fits is stale" in capsys.readouterr().err
    assert main(["status", "--json", "--require", "deposit", str(path)]) == 3
    captured = capsys.readouterr()
    assert json.loads(captured.out)["format"] == "tether-status"
    assert "tether status: deposit is not started" in captured.err


def test_require_refuses_a_name_that_is_not_a_stage(tmp_path: Path) -> None:
    with pytest.raises(SystemExit) as excinfo:
        main(["status", "--require", "nope", str(tmp_path / "x.tether")])
    assert excinfo.value.code == 2


# --- read-only, no lock -------------------------------------------------------------------


def test_status_changes_nothing_and_takes_no_lock(tmp_path: Path, monkeypatch) -> None:
    path = _store(tmp_path, stale=True)
    foreign = Project(path, identity=lock.LockIdentity("other-host", "someone", 4242))
    foreign.acquire_lock()
    lock_file = lock.lock_path(path)
    listing = sorted(p.name for p in tmp_path.iterdir())
    before = (_sha256(path), path.stat().st_mtime_ns, _sha256(lock_file))

    def refuse(*args, **kwargs):
        raise AssertionError("tether status reached a lock writer")

    for name in ("acquire", "assert_writable", "refresh", "steal_lock", "release"):
        monkeypatch.setattr(lock, name, refuse)
    assert main(["status", str(path)]) == 0
    assert main(["status", "--json", str(path)]) == 0

    assert (_sha256(path), path.stat().st_mtime_ns, _sha256(lock_file)) == before
    assert sorted(p.name for p in tmp_path.iterdir()) == listing


def test_a_file_that_is_not_a_project_exits_1_with_one_line(tmp_path: Path, capsys) -> None:
    bad = tmp_path / "bad.tether"
    bad.write_bytes(b"not hdf5")
    assert main(["status", str(bad)]) == 1
    captured = capsys.readouterr()
    assert captured.out == ""
    assert len(captured.err.strip().splitlines()) == 1
    assert captured.err.startswith("tether status: ")
    assert main(["status", str(tmp_path / "gone.tether")]) == 1


# --- the JSON layout is the documented one -----------------------------------------------


def _key_paths(value: object, prefix: str = "") -> set[str]:
    paths: set[str] = set()
    if isinstance(value, dict):
        for key, child in value.items():
            path = f"{prefix}.{key}" if prefix else key
            paths.add(path)
            paths |= _key_paths(child, path)
    elif isinstance(value, list):
        for child in value:
            paths |= _key_paths(child, f"{prefix}[]")
    return paths


def _documented_json_keys() -> set[str]:
    text = PAGE.read_text(encoding="utf-8")
    start = text.index("### Status JSON layout")
    section = text[start : text.index("\n## ", start)]
    return set(re.findall(r"^\| `([a-z0-9_\[\].]+)` \|", section, re.MULTILINE))


def _approve_a_version(path: Path, person: str = "A. Curator") -> None:
    """Give the molecules factors and a γ pass record, and approve them as a version (#929).

    Each condition's bleedthrough factor is set and confirmed first, since an approval is
    refused while one is missing (#1761).
    """
    from tether.io.schema import TABLE  # noqa: PLC0415
    from tether.project import correction_versions as cv  # noqa: PLC0415
    from tether.project import leakage_factors as lf  # noqa: PLC0415

    with h5py.File(path, "r+") as f:
        table = f["molecules"][TABLE][:]
        table["alpha"], table["gamma"] = 0.1, 1.2
        f["molecules"][TABLE][:] = table
        f["settings"].create_group("gamma").attrs["gamma"] = 1.2  # starts in GAMMA_REVIEW
    report = path.with_name("alpha.json")
    report.write_text(json.dumps({"alpha": 0.1}), encoding="utf-8")
    project = Project(path)
    curator = cs.Actor.person(person)
    project.acquire_lock()  # a factor write needs the retained lock
    try:
        for condition in lf.missing_leakage_factors(path):
            lf.set_leakage_factor(
                project,
                condition,
                alpha=0.1,
                source=lf.SOURCE_DONOR_ONLY,
                reference="donor-only sample",
                actor=curator,
                confirm=True,
                report=report,
            )
        cv.approve_correction_version(project, curator)
    finally:
        project.release_lock()


def test_the_correction_versions_are_listed_and_the_applied_one_named(
    tmp_path: Path, capsys
) -> None:
    from tether.project import correction_versions as cv  # noqa: PLC0415

    path = _store(tmp_path)
    assert rd.read_project_readiness(path).correction_versions == ()
    assert main(["status", str(path)]) == 0
    assert "  correction versions: none\n  deposits: none\n  stale:" in capsys.readouterr().out

    _approve_a_version(path)
    project = Project(path)
    curator = cs.Actor.person("A. Curator")
    with project.write_lock():
        cv.apply_correction_version(project, curator)
        cs.send_event(project, cs.CorrectionEvent.CALIBRATION_EVIDENCE_CHANGES, curator)
        cs.send_event(project, cs.CorrectionEvent.RECALCULATE, curator, alpha=0.1)
        cv.approve_correction_version(project, curator)
    r = rd.read_project_readiness(path)
    first, second = cv.read_correction_versions(path)
    assert r.applied_correction_version == 1
    assert r.correction_versions == (
        rd.VersionStatus(1, "person", "A. Curator", first.approved_at, True),
        rd.VersionStatus(2, "person", "A. Curator", second.approved_at, False),
    )
    assert main(["status", str(path)]) == 0
    out = capsys.readouterr().out
    assert (
        "  correction versions: 2 (version 1 applied)\n"
        f"    version 1: approved by A. Curator, {first.approved_at} (applied)\n"
        f"    version 2: approved by A. Curator, {second.approved_at}\n"
    ) in out
    assert main(["status", "--json", str(path)]) == 0
    document = json.loads(capsys.readouterr().out)
    assert document["applied_correction_version"] == 1
    assert [(v["version"], v["applied"]) for v in document["correction_versions"]] == [
        (1, True),
        (2, False),
    ]


def _two_versions_the_second_applied(path: Path) -> None:
    from tether.project import correction_versions as cv  # noqa: PLC0415

    _approve_a_version(path)
    project = Project(path)
    curator = cs.Actor.person("A. Curator")
    with project.write_lock():
        cv.apply_correction_version(project, curator)
        cs.send_event(project, cs.CorrectionEvent.CALIBRATION_EVIDENCE_CHANGES, curator)
        cs.send_event(project, cs.CorrectionEvent.RECALCULATE, curator, alpha=0.1)
        cv.approve_correction_version(project, curator)
        cv.apply_correction_version(project, curator)


def test_the_versions_and_the_applied_one_are_read_in_one_open(tmp_path: Path, monkeypatch) -> None:
    """A writer that approves and applies between two reads cannot split them (#1791)."""
    from tether.project import correction_versions as cv  # noqa: PLC0415

    path = _store(tmp_path)
    _two_versions_the_second_applied(path)
    for name in ("read_correction_versions", "applied_correction_version"):
        monkeypatch.setattr(cv, name, lambda *a, **k: pytest.fail("a second open"))
    opened: list[str] = []
    real = h5py.File

    def counting(name, *args, **kwargs):  # noqa: ANN001, ANN002, ANN003, ANN202
        opened.append(str(name))
        return real(name, *args, **kwargs)

    monkeypatch.setattr(h5py, "File", counting)
    listing, applied = cv._versions_and_applied(path)
    assert len(opened) == 1
    assert [number for number, _, _ in listing] == [1, 2] and applied == 2
    monkeypatch.setattr(h5py, "File", real)
    r = rd.read_project_readiness(path)
    assert r.applied_correction_version == 2
    assert [(v.version, v.applied) for v in r.correction_versions] == [(1, False), (2, True)]


def test_a_changed_row_of_a_superseded_version_leaves_status_readable(
    tmp_path: Path, capsys
) -> None:
    from tether.project import correction_versions as cv  # noqa: PLC0415

    path = _store(tmp_path)
    _two_versions_the_second_applied(path)
    with h5py.File(path, "r+") as f:  # version 1 is changed by hand
        rows = f["settings"]["correction_versions"][:]
        rows["factors_sha256"][0] = "0" * 64
        f["settings"]["correction_versions"][:] = rows
    with pytest.raises(ValueError, match="correction version 1 do not match"):
        cv.read_correction_versions(path)
    r = rd.read_project_readiness(path)
    assert r.applied_correction_version == 2
    assert [(v.version, v.applied) for v in r.correction_versions] == [(1, False), (2, True)]
    assert main(["status", str(path)]) == 0
    assert "  correction versions: 2 (version 2 applied)\n" in capsys.readouterr().out


_MANIFEST = hashlib.sha256(b"a package").hexdigest()


def _deposit(project: Project, deposit_id: int, *, site: str, publish: bool, **values: str) -> None:
    """Store a draft of the Zenodo client, and its publication when asked (#957).

    ``values`` replace fields of the publication.
    """
    from tether.deposit.zenodo import Draft, Publication  # noqa: PLC0415
    from tether.project import deposits  # noqa: PLC0415

    deposits.record_draft(project, Draft(site, deposit_id, "https://bucket", _MANIFEST))
    if publish:
        host = "sandbox.zenodo.org" if site == "sandbox" else "zenodo.org"
        publication = Publication(
            site=site,
            deposit_id=deposit_id,
            record_id=deposit_id,
            doi=f"10.5281/zenodo.{deposit_id}",
            concept_doi="10.5281/zenodo.1",
            record_url=f"https://{host}/records/{deposit_id}",
            version="1.0",
            manifest_sha256=_MANIFEST,
            checked_utc="2026-12-12T10:00:00+00:00",
        )
        deposits.record_publication(
            project,
            dataclasses.replace(publication, **values),
            title="A data set",
            creators=["Doe, Jane"],
            publication_date="2026-12-12",
        )


def test_the_deposit_records_are_listed_and_a_sandbox_one_is_no_publication(
    tmp_path: Path, capsys
) -> None:
    path = _store(tmp_path)
    assert rd.read_project_readiness(path).deposits == ()
    assert main(["status", str(path)]) == 0
    assert "  deposits: none\n  stale:" in capsys.readouterr().out

    project = Project(path)
    with project.write_lock():
        _deposit(project, 7, site="sandbox", publish=True)
        _deposit(project, 8, site="sandbox", publish=False)
        _deposit(project, 11, site="production", publish=True)
        _deposit(project, 12, site="production", publish=False)
    r = rd.read_project_readiness(path)
    assert [(d.site, d.deposit_id, d.state) for d in r.deposits] == [
        ("sandbox", 7, "published"),
        ("sandbox", 8, "draft"),
        ("production", 11, "published"),
        ("production", 12, "draft"),
    ]
    assert r.stage("deposit").state is rd.StageState.READY
    assert r.stage("deposit").detail == "1 published record"
    assert main(["status", str(path)]) == 0
    out = capsys.readouterr().out
    made = r.deposits[3].created_utc
    assert (
        "  deposits: 4 (1 published)\n"
        "    sandbox 7: test record on the sandbox, not a publication, "
        "https://sandbox.zenodo.org/records/7\n"
        "    sandbox 8: test draft on the sandbox, not a publication\n"
        "    production 11: published 2026-12-12, version 1.0, https://doi.org/10.5281/zenodo.11\n"
        f"    production 12: draft, made {made}\n"
    ) in out
    assert "sandbox 7: published" not in out

    assert main(["status", "--json", str(path)]) == 0
    listed = json.loads(capsys.readouterr().out)["deposits"]
    assert [(d["deposit_id"], d["publication"]) for d in listed] == [
        (7, False),
        (8, False),
        (11, True),
        (12, False),
    ]
    assert [d["citation"] for d in listed] == [
        None,
        None,
        "Doe, Jane (2026): A data set. Version 1.0. Zenodo. (Dataset). "
        "https://doi.org/10.5281/zenodo.11",
        None,
    ]


def test_a_control_character_of_a_deposit_value_is_shown_as_text(tmp_path: Path, capsys) -> None:
    """A project of another party cannot act on the terminal through its deposits (#1996)."""
    path = _store(tmp_path)
    project = Project(path)
    clear, line = "\x1b[2J", "\r\n  deposits: none"
    with project.write_lock():
        _deposit(project, 7, site="sandbox", publish=True, record_url=f"https://s/7{clear}")
        _deposit(project, 11, site="production", publish=True, version=f"1.0{clear}")
        _deposit(project, 12, site="production", publish=True, doi=f"10.5281/z.12{line}")
        _deposit(project, 13, site="production", publish=False)
        _deposit(project, 14, site="production", publish=True, version="µ 1.0")
    with h5py.File(path, "r+") as f:  # the dates, which no writer of Tether stores like this
        table = f["deposits"]["table"]
        for i, name in ((1, "publication_date"), (3, "created_utc")):
            row = table[i]
            row[name] = f"2026{clear}"
            table[i] = row
    assert main(["status", str(path)]) == 0
    out = capsys.readouterr().out
    assert "\x1b" not in out and "\r" not in out
    assert (
        "  deposits: 5 (3 published)\n"
        "    sandbox 7: test record on the sandbox, not a publication, https://s/7\\x1b[2J\n"
        "    production 11: published 2026\\x1b[2J, version 1.0\\x1b[2J, "
        "https://doi.org/10.5281/zenodo.11\n"
        "    production 12: published 2026-12-12, version 1.0, "
        "https://doi.org/10.5281/z.12\\r\\n  deposits: none\n"
        "    production 13: draft, made 2026\\x1b[2J\n"
        "    production 14: published 2026-12-12, version µ 1.0, "
        "https://doi.org/10.5281/zenodo.14\n"
    ) in out
    # The JSON document keeps each value as it is stored.
    assert main(["status", "--json", str(path)]) == 0
    listed = json.loads(capsys.readouterr().out)["deposits"]
    assert listed[0]["record_url"] == f"https://s/7{clear}"
    assert listed[1]["record_version"] == f"1.0{clear}"
    assert listed[2]["doi"] == f"10.5281/z.12{line}"


def test_a_control_character_of_an_approver_a_stale_item_or_a_job_is_shown_as_text(
    tmp_path: Path, capsys
) -> None:
    """#2454: no other stored value of the text output acts on the terminal."""
    path = _store(tmp_path)
    clear = "\x1b[2J\r\n  jobs: none"
    _approve_a_version(path, f"µ Curator{clear}")
    project = Project(path)

    def fail(_part: str, _cancel: jobs.CancelToken) -> None:
        raise ValueError(f"no µ movie{clear}")

    with project.write_lock():
        jobs.record_inputs(project, "trace_generation", f"g1{clear}", {("map", "m1"): "v1"})
        jobs.set_stale_marks(project, "map", "m1", "v2")
    project.acquire_lock()
    try:
        job = jobs.submit_job(project, ExtractRequest(movie="m.tif", output="m.tether"), ("a",))
        jobs.run_job(project, job.job_id, fail)
    finally:
        project.release_lock()
    assert main(["status", str(path)]) == 0
    lines = capsys.readouterr().out.removesuffix("\n").split("\n")
    assert all(line.isprintable() for line in lines)
    shown = "\\x1b[2J\\r\\n  jobs: none"
    starts = (
        f"    version 1: approved by µ Curator{shown}, ",
        f"    Trace generation g1{shown}: Map edit (Map m1 changed)",
        f"    {job.job_id[:8]} extract: failed, 0 of 1 parts complete; "
        f"ValueError: no µ movie{shown}",
    )
    for start in starts:
        assert any(line.startswith(start) for line in lines), start
    # The JSON document keeps each value as it is stored.
    assert main(["status", "--json", str(path)]) == 0
    document = json.loads(capsys.readouterr().out)
    assert document["correction_versions"][0]["approved_by"] == f"µ Curator{clear}"
    assert document["stale"][0]["item"] == f"Trace generation g1{clear}"
    assert document["jobs"][0]["error"] == f"ValueError: no µ movie{clear}"


def test_an_unreadable_deposit_table_makes_status_exit_1(tmp_path: Path, capsys) -> None:
    path = _store(tmp_path)
    with h5py.File(path, "r+") as f:  # a row whose names are not JSON
        table = f["deposits"]["table"]
        table.resize((1,))
        row = table[0]
        row["creators"] = "not json"
        table[0] = row
    with pytest.raises(rd.ProjectReadinessError, match="could not be read"):
        rd.read_project_readiness(path)
    assert main(["status", str(path)]) == 1
    assert "could not be read" in capsys.readouterr().err


def test_json_output_has_a_version_and_the_documented_keys(tmp_path: Path, capsys) -> None:
    path = _store(tmp_path, stale=True)
    _approve_a_version(path)
    project = Project(path)
    with project.write_lock():
        jobs.submit_job(project, ExtractRequest(movie="m.tif", output="m.tether"), ("a",))
        _deposit(project, 11, site="production", publish=True)
    assert main(["status", "--json", str(path)]) == 0
    document = json.loads(capsys.readouterr().out)
    assert document["format"] == "tether-status"
    assert document["format_version"] == rd.READINESS_FORMAT_VERSION == 1
    actual = _key_paths(document)
    documented = _documented_json_keys()
    assert actual - documented == set(), "keys printed but not documented in docs/cli.md"
    assert documented - actual == set(), "keys documented in docs/cli.md but never printed"
    states = {s["state"] for s in document["stages"]}
    assert states <= {s.value for s in rd.StageState}
