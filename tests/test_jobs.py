# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""The job and dependency coordinator (#895, ADR-0126) and its stale marks (ADR-0103)."""

from __future__ import annotations

import ast
import json
import os
import re
import subprocess
import sys
import threading
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path

import h5py
import pytest

from tether.io import schema
from tether.project import dependency_graph as graph
from tether.project import jobs
from tether.project.core import Project
from tether.project.lock import LockedError, LockIdentity
from tether.services import ExtractRequest

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
JOBS_SOURCE = SRC / "tether" / "project" / "jobs.py"
FORMAT_PAGE = ROOT / "docs" / "reference" / "tether-format.md"
_QT = ("PySide6", "PySide2", "PyQt6", "PyQt5", "shiboken6", "qtpy", "pyqtgraph", "napari")
REQUEST = ExtractRequest(movie="m.tif", output="m.tether")
PARTS = ("a", "b", "c", "d", "e")


@pytest.fixture
def project(tmp_path: Path) -> Project:
    proj = Project.create(tmp_path / "p.tether")
    proj.acquire_lock()
    yield proj
    proj.release_lock()


def _write_part(path: Path, part: str) -> None:
    with h5py.File(path, "r+") as f:
        f["settings"].create_group(f"test_part_{part}")


def _parts_in_store(path: Path) -> set[str]:
    with h5py.File(path, "r") as f:
        return {k.removeprefix("test_part_") for k in f["settings"] if k.startswith("test_part_")}


# --- Qt-free --------------------------------------------------------------------------------


def _imports(path: Path) -> set[str]:
    names: set[str] = set()
    for n in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(n, ast.Import):
            names.update(a.name for a in n.names)
        elif isinstance(n, ast.ImportFrom) and n.module:
            names.add(n.module)
    return names


def test_the_coordinator_source_imports_no_qt_and_no_gui_module() -> None:
    bad = {m for m in _imports(JOBS_SOURCE) if m.split(".")[0] in _QT or m.startswith("tether.gui")}
    assert bad == set()


def test_importing_the_coordinator_loads_no_qt_module() -> None:
    code = (
        "import sys, tether.project.jobs\n"
        f"qt = {_QT!r}\n"
        "print([m for m in sys.modules if m.split('.')[0] in qt or m.startswith('tether.gui')])"
    )
    out = subprocess.run(
        [sys.executable, "-c", code], capture_output=True, text=True, check=True, cwd=ROOT
    )
    assert out.stdout.strip() == "[]"


# --- the job record -------------------------------------------------------------------------


def test_a_job_record_is_additive_data_with_every_field(project: Project) -> None:
    with h5py.File(project.path, "r") as f:
        assert "jobs" not in f["settings"]
    job = jobs.submit_job(project, REQUEST, PARTS, inputs={("trace_generation", "1"): "g1"})
    assert job.state is jobs.JobState.QUEUED
    assert (job.command, job.parts, job.completed) == ("extract", PARTS, ())
    assert json.loads(job.request)["fields"]["movie"] == "m.tif"
    assert job.inputs == {"trace_generation:1": "g1"}
    assert job.created_utc and not job.started_utc and not job.ended_utc and not job.error
    with h5py.File(project.path, "r") as f:
        names = set(f["settings"]["jobs"].dtype.names)
        assert {"job_id", "request", "state", "completed", "inputs", "error"} <= names
        manifest = schema.introspect(f)
    golden = json.loads((ROOT / "schema" / "schema_frozen.json").read_text(encoding="utf-8"))
    assert schema.diff_manifest(golden, manifest) == []


def test_a_job_refuses_a_bad_part_list_or_an_unknown_input_node(project: Project) -> None:
    with pytest.raises(ValueError, match="part"):
        jobs.submit_job(project, REQUEST, ("a", "a"))
    with pytest.raises(KeyError):
        jobs.submit_job(project, REQUEST, PARTS, inputs={("no_such_node", "1"): "x"})


def test_a_job_runs_its_parts_in_order_and_ends_done(project: Project) -> None:
    job = jobs.submit_job(project, REQUEST, PARTS)
    seen: list[tuple[int, int]] = []
    done = jobs.run_job(
        project,
        job.job_id,
        lambda part, _c: _write_part(project.path, part),
        progress=lambda n, m: seen.append((n, m)),
    )
    assert (done.state, done.completed, done.remaining) == (jobs.JobState.DONE, PARTS, ())
    assert seen == [(i, 5) for i in range(1, 6)]
    assert done.owner["nonce"] == project._held_lock.nonce
    with pytest.raises(jobs.JobError, match="only a queued job"):
        jobs.run_job(project, job.job_id, lambda *_: None)


# --- cancel, crash, retry -------------------------------------------------------------------


@pytest.mark.parametrize("inside_part", [True, False])
def test_a_cancel_in_the_middle_keeps_the_store_valid_and_the_complete_parts(
    project: Project, inside_part: bool
) -> None:
    job = jobs.submit_job(project, REQUEST, PARTS)
    token = jobs.CancelToken()

    def work(part: str, cancel: jobs.CancelToken) -> None:
        if part == "c":
            cancel.cancel()
            if inside_part:
                cancel.raise_if_cancelled()  # stops before part c writes anything
        _write_part(project.path, part)

    out = jobs.run_job(project, job.job_id, work, cancel=token)
    expected = ("a", "b") if inside_part else ("a", "b", "c")
    assert (out.state, out.completed) == (jobs.JobState.CANCELLED, expected)
    schema.assert_is_compatible_project(project.path)
    Project.open(project.path)
    assert _parts_in_store(project.path) == set(expected)


def _log(log: Path, part: str) -> None:
    with log.open("a") as fh:
        fh.write(part + "\n")


_CRASHING_CHILD = """
import os, sys
from pathlib import Path
from tether.project import jobs
from tether.project.core import Project

path, job_id, log = Path(sys.argv[1]), sys.argv[2], Path(sys.argv[3])
project = Project.open(path)
project.acquire_lock()

def work(part, cancel):
    with log.open("a") as fh:
        fh.write(part + "\\n")
    if part == "c":
        os._exit(3)  # the process stops in the middle of part c

jobs.run_job(project, job_id, work)
"""


def test_a_process_that_stops_mid_job_leaves_it_interrupted_and_retry_finishes_it(
    tmp_path: Path,
) -> None:
    project = Project.create(tmp_path / "p.tether")
    with project.write_lock():
        job = jobs.submit_job(project, REQUEST, PARTS)
    log = tmp_path / "calls.txt"
    child = subprocess.run(
        [sys.executable, "-c", _CRASHING_CHILD, str(project.path), job.job_id, str(log)],
        capture_output=True,
        text=True,
        cwd=ROOT,
    )
    assert child.returncode == 3, child.stderr

    seen = jobs.read_job(project.path, job.job_id)  # the next open: a read, no lock
    assert (seen.stored_state, seen.state) == (jobs.JobState.RUNNING, jobs.JobState.INTERRUPTED)
    assert seen.completed == ("a", "b")

    project.steal_lock()  # the crashed session's lock is left behind
    try:
        assert jobs.reconcile_jobs(project) == [job.job_id]
        assert jobs.read_job(project.path, job.job_id).stored_state is jobs.JobState.INTERRUPTED
        done = jobs.retry_job(
            project,
            job.job_id,
            lambda part, _c: _log(log, part),
        )
    finally:
        project.release_lock()
    assert (done.state, done.completed) == (jobs.JobState.DONE, PARTS)
    assert log.read_text().split() == ["a", "b", "c", "c", "d", "e"]


def test_a_retry_of_n_complete_parts_of_m_does_not_do_the_n_parts_again(
    project: Project,
) -> None:
    job = jobs.submit_job(project, REQUEST, PARTS)
    calls: list[str] = []

    def failing(part: str, _c: jobs.CancelToken) -> None:
        calls.append(part)
        if part == "d":
            raise RuntimeError("movie d is unreadable")

    failed = jobs.run_job(project, job.job_id, failing)
    assert (failed.state, failed.completed) == (jobs.JobState.FAILED, ("a", "b", "c"))
    assert failed.error == "RuntimeError: movie d is unreadable"
    calls.clear()
    done = jobs.retry_job(project, job.job_id, lambda part, _c: calls.append(part))
    assert calls == ["d", "e"]
    assert (done.state, done.completed, done.error) == (jobs.JobState.DONE, PARTS, "")
    with pytest.raises(jobs.JobError, match="retried"):
        jobs.retry_job(project, job.job_id, lambda *_: None)


def test_an_interrupt_stores_interrupted_and_is_raised_again(project: Project) -> None:
    job = jobs.submit_job(project, REQUEST, PARTS)

    def work(part: str, _c: jobs.CancelToken) -> None:
        if part == "b":
            raise KeyboardInterrupt

    with pytest.raises(KeyboardInterrupt):
        jobs.run_job(project, job.job_id, work)
    seen = jobs.read_job(project.path, job.job_id)
    assert (seen.stored_state, seen.completed) == (jobs.JobState.INTERRUPTED, ("a",))


# --- the write lock (PRD §7.10) -------------------------------------------------------------


_READER = """
import json, sys
from tether.project import jobs
job = jobs.read_job(sys.argv[1], sys.argv[2])
print(json.dumps([job.state.value, list(job.completed)]))
"""


def test_a_reader_in_another_process_never_blocks_on_a_running_job(project: Project) -> None:
    job = jobs.submit_job(project, REQUEST, PARTS)
    reads: list[list[object]] = []

    def work(part: str, _c: jobs.CancelToken) -> None:
        if part == "c":
            out = subprocess.run(
                [sys.executable, "-c", _READER, str(project.path), job.job_id],
                capture_output=True,
                text=True,
                cwd=ROOT,
                timeout=60,
                check=True,
            )
            reads.append(json.loads(out.stdout))
        _write_part(project.path, part)

    jobs.run_job(project, job.job_id, work)
    # The other process sees the job running (its owner is a live process here).
    assert reads == [["running", ["a", "b"]]]


def test_a_job_needs_the_writer_lock_and_stops_when_it_is_stolen(tmp_path: Path) -> None:
    project = Project.create(tmp_path / "p.tether")
    with project.write_lock():
        job = jobs.submit_job(project, REQUEST, PARTS)
    with pytest.raises(LockedError):
        jobs.run_job(project, job.job_id, lambda *_: None)

    project.acquire_lock()
    thief = Project(project.path, identity=LockIdentity("other-host", "someone", 4242))

    def work(part: str, _c: jobs.CancelToken) -> None:
        if part == "b":
            thief.steal_lock()

    with pytest.raises(LockedError):
        jobs.run_job(project, job.job_id, work)
    seen = jobs.read_job(project.path, job.job_id)
    assert seen.completed == ("a",)  # nothing was written after the steal
    assert seen.state is jobs.JobState.INTERRUPTED  # the lock no longer carries its nonce
    with pytest.raises(LockedError):
        jobs.set_stale_marks(project, "map", "m1", "new")


_HOLD_OPEN = """
import sys
from pathlib import Path
import h5py
with h5py.File(sys.argv[1], "r"):
    Path(sys.argv[2]).write_text("open")
    sys.stdin.read()
"""


@contextmanager
def _reader_until_refused(
    project: Project,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    then: Callable[[], object] = lambda: None,
) -> Iterator[list[str]]:
    """Hold the project file open in a second process until a writable open is refused.

    The first refusal runs ``then``, ends the reader and goes on to the caller, so no timer
    sets the order of these steps. The yielded list holds that refusal, and stays empty if no
    writable open met the reader.
    """
    ready = tmp_path / "ready"
    refused: list[str] = []
    real_file = h5py.File
    reader = subprocess.Popen(
        [sys.executable, "-c", _HOLD_OPEN, str(project.path), str(ready)],
        cwd=ROOT,
        stdin=subprocess.PIPE,
    )

    def open_file(name: object, mode: str = "r", *args: object, **kwargs: object) -> h5py.File:
        try:
            return real_file(name, mode, *args, **kwargs)
        except OSError as exc:
            if mode == "r+" and not refused:
                refused.append(str(exc))
                then()
                reader.stdin.close()
                reader.wait(timeout=60)
            raise

    try:
        limit = time.monotonic() + 60
        while not ready.exists() and reader.poll() is None and time.monotonic() < limit:
            time.sleep(0.025)
        assert ready.exists()
        with monkeypatch.context() as patch:
            patch.setattr(h5py, "File", open_file)
            yield refused
    finally:
        reader.stdin.close()
        reader.kill()
        reader.wait(timeout=60)


def test_a_checkpoint_write_waits_out_a_reader_that_holds_the_file(
    project: Project, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    job = jobs.submit_job(project, REQUEST, PARTS)
    # The reader holds the file while the job starts and writes its first checkpoint.
    with _reader_until_refused(project, tmp_path, monkeypatch) as refused:
        done = jobs.run_job(project, job.job_id, lambda *_: None)
    assert refused
    assert (done.state, done.completed, done.error) == (jobs.JobState.DONE, PARTS, "")


def test_two_starts_of_one_job_in_one_process_never_both_run(
    project: Project, monkeypatch: pytest.MonkeyPatch
) -> None:
    job = jobs.submit_job(project, REQUEST, PARTS)

    def fail_at_c(part: str, _c: jobs.CancelToken) -> None:
        if part == "c":
            raise RuntimeError("disk full")

    assert jobs.run_job(project, job.job_id, fail_at_c).state is jobs.JobState.FAILED

    # Hold the first retry between its state check and its first write.
    real_write = jobs._write_job
    at_start, go_on = threading.Event(), threading.Event()

    def held_write(path: Path, job_id: str, check: object = None, **fields: str) -> None:
        if fields.get("state") == "running" and not at_start.is_set():
            at_start.set()
            assert go_on.wait(30)
        real_write(path, job_id, check, **fields)

    monkeypatch.setattr(jobs, "_write_job", held_write)
    ran: list[str] = []
    first: dict[str, jobs.JobRecord] = {}

    def retry() -> None:
        first["job"] = jobs.retry_job(project, job.job_id, lambda part, _c: ran.append(part))

    thread = threading.Thread(target=retry)
    thread.start()
    try:
        assert at_start.wait(30)
        with pytest.raises(jobs.JobError, match="already running"):
            jobs.retry_job(project, job.job_id, lambda part, _c: ran.append(part))
        with pytest.raises(jobs.JobError, match="already running"):
            jobs.run_job(project, job.job_id, lambda part, _c: ran.append(part))
    finally:
        go_on.set()
        thread.join(30)
    assert ran == ["c", "d", "e"]
    assert (first["job"].state, first["job"].completed) == (jobs.JobState.DONE, PARTS)


def test_a_steal_while_a_write_waits_for_the_file_stops_the_write(
    project: Project, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    job = jobs.submit_job(project, REQUEST, PARTS)
    thief = Project(project.path, identity=LockIdentity("other-host", "someone", 4242))
    # The first write passes its lock check, then waits for the reader; the lock is
    # taken over while it waits.
    with (
        _reader_until_refused(project, tmp_path, monkeypatch, thief.steal_lock) as refused,
        pytest.raises(LockedError),
    ):
        jobs.run_job(project, job.job_id, lambda *_: None)
    assert refused
    seen = jobs.read_job(project.path, job.job_id)
    assert (seen.stored_state, seen.completed) == (jobs.JobState.QUEUED, ())


def test_a_steal_while_a_reconcile_waits_for_the_file_stops_its_write(
    project: Project, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    job = jobs.submit_job(project, REQUEST, PARTS)
    owner = json.dumps({"nonce": project._held_lock.nonce, "pid": os.getpid()})
    jobs._write_job(project.path, job.job_id, state="running", owner=owner, started_utc="t0")
    thief = Project(project.path, identity=LockIdentity("other-host", "someone", 4242))
    with (
        _reader_until_refused(project, tmp_path, monkeypatch, thief.steal_lock) as refused,
        pytest.raises(LockedError),
    ):
        jobs.reconcile_jobs(project)
    assert refused
    assert jobs.read_job(project.path, job.job_id).stored_state is jobs.JobState.RUNNING


def test_a_steal_and_release_while_a_reconcile_waits_for_the_file_stops_its_write(
    project: Project, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    job = jobs.submit_job(project, REQUEST, PARTS)
    owner = json.dumps({"nonce": project._held_lock.nonce, "pid": os.getpid()})
    jobs._write_job(project.path, job.job_id, state="running", owner=owner, started_utc="t0")
    thief = Project(project.path, identity=LockIdentity("other-host", "someone", 4242))

    def steal_and_release() -> None:
        thief.steal_lock()
        thief.release_lock()

    with (
        _reader_until_refused(project, tmp_path, monkeypatch, steal_and_release) as refused,
        pytest.raises(LockedError),
    ):
        jobs.reconcile_jobs(project)  # the lock is gone, not ours: no write
    assert refused
    assert jobs.read_job(project.path, job.job_id).stored_state is jobs.JobState.RUNNING


def test_a_reconcile_needs_a_lock_and_refuses_one_stolen_and_released_before_it(
    project: Project,
) -> None:
    job = jobs.submit_job(project, REQUEST, PARTS)
    owner = json.dumps({"nonce": project._held_lock.nonce, "pid": os.getpid()})
    jobs._write_job(project.path, job.job_id, state="running", owner=owner, started_utc="t0")
    thief = Project(project.path, identity=LockIdentity("other-host", "someone", 4242))
    thief.steal_lock()
    thief.release_lock()
    with pytest.raises(LockedError):
        jobs.reconcile_jobs(project)  # no lock at all: not a writer
    assert jobs.read_job(project.path, job.job_id).stored_state is jobs.JobState.RUNNING


def test_a_reconcile_refuses_a_lock_taken_by_another_handle_of_the_same_identity(
    project: Project,
) -> None:
    job = jobs.submit_job(project, REQUEST, PARTS)
    owner = json.dumps({"nonce": project._held_lock.nonce, "pid": os.getpid()})
    jobs._write_job(project.path, job.job_id, state="running", owner=owner, started_utc="t0")
    other = Project(project.path, identity=project._acting_identity())
    other.steal_lock()
    try:
        with pytest.raises(LockedError):
            jobs.reconcile_jobs(project)  # same identity, but not this handle's lock
    finally:
        other.release_lock()
    assert jobs.read_job(project.path, job.job_id).stored_state is jobs.JobState.RUNNING


def test_a_reconcile_never_stores_interrupted_over_a_run_that_started_after_it_looked(
    project: Project, monkeypatch: pytest.MonkeyPatch
) -> None:
    job = jobs.submit_job(project, REQUEST, PARTS)
    owner = json.dumps({"nonce": project._held_lock.nonce, "pid": os.getpid()})
    # A run in this process that died without storing its end: running, and not active.
    jobs._write_job(project.path, job.job_id, state="running", owner=owner, started_utc="t0")
    assert jobs.read_job(project.path, job.job_id).state is jobs.JobState.INTERRUPTED

    real_read_jobs = jobs.read_jobs
    looked, go_on = threading.Event(), threading.Event()

    def paused_read_jobs(path: str | Path) -> list[jobs.JobRecord]:
        out = real_read_jobs(path)
        if threading.current_thread().name == "late-reconcile" and not looked.is_set():
            looked.set()
            assert go_on.wait(30)
        return out

    monkeypatch.setattr(jobs, "read_jobs", paused_read_jobs)
    late = threading.Thread(target=jobs.reconcile_jobs, args=(project,), name="late-reconcile")
    late.start()
    assert looked.wait(30)

    in_part, finish = threading.Event(), threading.Event()

    def work(part: str, _c: jobs.CancelToken) -> None:
        if part == "a":
            in_part.set()
            assert finish.wait(30)

    retried: dict[str, jobs.JobRecord] = {}
    retry = threading.Thread(
        target=lambda: retried.update(job=jobs.retry_job(project, job.job_id, work))
    )
    retry.start()
    try:
        assert in_part.wait(30)
        go_on.set()
        late.join(30)
        # The late reconcile saw the dead run; the retry that started since is not touched.
        assert jobs.read_job(project.path, job.job_id).stored_state is jobs.JobState.RUNNING
    finally:
        go_on.set()
        finish.set()
        retry.join(30)
    assert retried["job"].state is jobs.JobState.DONE


# --- the no-live-owner rule (ADR-0126, decision 3) -----------------------------------------


def _store_running(project: Project, job_id: str, owner: dict[str, object] | None) -> None:
    """Write a stored *running* row whose owner is ``owner`` (``None``: an empty owner)."""
    text = "" if owner is None else json.dumps(owner, sort_keys=True)
    jobs._write_job(project.path, job_id, state="running", owner=text, started_utc="t0")


def _dead_pid() -> int:
    child = subprocess.run(
        [sys.executable, "-c", "import os; print(os.getpid())"],
        check=True,
        capture_output=True,
        text=True,
    )
    return int(child.stdout)


def _owner_case_empty(project: Project, job_id: str) -> None:
    _store_running(project, job_id, None)


def _owner_case_no_lock(project: Project, job_id: str) -> None:
    _store_running(project, job_id, {"nonce": project._held_lock.nonce, "pid": os.getpid()})
    project.release_lock()  # the lock file is gone


def _owner_case_this_pid_not_active(project: Project, job_id: str) -> None:
    _store_running(project, job_id, {"nonce": project._held_lock.nonce, "pid": os.getpid()})


def _owner_case_dead_process(project: Project, job_id: str) -> None:
    me = project._acting_identity()
    dead = Project(project.path, identity=LockIdentity(me.host, me.user, _dead_pid()))
    held, _ousted = dead.steal_lock()  # the dead process's lock is left behind
    _store_running(project, job_id, {"nonce": held.nonce, "pid": held.pid})


def _owner_case_other_host_took_the_lock(project: Project, job_id: str) -> None:
    _store_running(project, job_id, {"nonce": project._held_lock.nonce, "pid": os.getpid()})
    Project(project.path, identity=LockIdentity("other-host", "someone", 4242)).steal_lock()


_RECLAIMABLE = {
    "empty-owner": _owner_case_empty,
    "no-lock-file": _owner_case_no_lock,
    "this-pid-not-active": _owner_case_this_pid_not_active,
    "dead-process": _owner_case_dead_process,
    "other-host-took-the-lock": _owner_case_other_host_took_the_lock,
}


@pytest.mark.parametrize("case", list(_RECLAIMABLE), ids=list(_RECLAIMABLE))
def test_a_running_row_with_no_live_owner_is_read_and_stored_interrupted(
    project: Project, case: str
) -> None:
    job = jobs.submit_job(project, REQUEST, PARTS)
    _RECLAIMABLE[case](project, job.job_id)

    seen = jobs.read_job(project.path, job.job_id)  # a read, with whatever lock is there
    assert (seen.stored_state, seen.state) == (jobs.JobState.RUNNING, jobs.JobState.INTERRUPTED)

    project.acquire_lock(steal=True)  # the next writer
    assert jobs.reconcile_jobs(project) == [job.job_id]
    stored = jobs.read_job(project.path, job.job_id)
    assert (stored.stored_state, stored.state) == (jobs.JobState.INTERRUPTED,) * 2


def test_a_running_row_under_a_lock_of_another_host_is_left_running(project: Project) -> None:
    job = jobs.submit_job(project, REQUEST, PARTS)
    other = Project(project.path, identity=LockIdentity("other-host", "someone", 4242))
    held, _ousted = other.steal_lock()
    _store_running(project, job.job_id, {"nonce": held.nonce, "pid": held.pid})
    # Its process cannot be seen from here, so the nonce alone judges it: it is live.
    seen = jobs.read_job(project.path, job.job_id)
    assert (seen.stored_state, seen.state) == (jobs.JobState.RUNNING,) * 2
    other.release_lock()
    project.acquire_lock()


def test_a_live_job_in_this_process_stays_running(project: Project) -> None:
    job = jobs.submit_job(project, REQUEST, PARTS)
    during: list[object] = []

    def work(part: str, _c: jobs.CancelToken) -> None:
        if part == "b":
            during.append(jobs.read_job(project.path, job.job_id).state)
            during.append(jobs.reconcile_jobs(project))
            during.append(jobs.read_job(project.path, job.job_id).stored_state)

    done = jobs.run_job(project, job.job_id, work)
    assert during == [jobs.JobState.RUNNING, [], jobs.JobState.RUNNING]
    assert done.state is jobs.JobState.DONE


# --- the stale marks (ADR-0103) -------------------------------------------------------------


def _populate_others(project: Project) -> None:
    """One record of every node with an upstream, made from instances named ``other``."""
    for e in graph.EDGES:
        jobs.record_inputs(project, e.downstream, f"x{e.number}", {(e.upstream, "other"): "v1"})


@pytest.mark.parametrize("edge", graph.EDGES, ids=lambda e: f"edge{e.number}")
def test_each_edge_event_marks_the_downstream_record_and_no_other(
    project: Project, edge: graph.Edge
) -> None:
    _populate_others(project)
    jobs.record_inputs(project, edge.downstream, "d", {(edge.upstream, "u"): "v1"})
    guards = {edge.number} if edge.guarded else set()

    assert jobs.set_stale_marks(project, edge.upstream, "u", "v1", guards_hold=guards) == []
    if edge.guarded:  # the owner says the guard does not hold: nothing is marked
        assert jobs.set_stale_marks(project, edge.upstream, "u", "v2") == []
    marks = jobs.set_stale_marks(project, edge.upstream, "u", "v2", guards_hold=guards)

    assert [(m.node, m.instance, m.edge) for m in marks] == [(edge.downstream, "d", edge.number)]
    assert marks[0].event == edge.event
    stored = jobs.read_stale_marks(project.path)
    assert [(m.node, m.instance) for m in stored] == [(edge.downstream, "d")]


@pytest.mark.parametrize("node", graph.NODES, ids=lambda n: n.key)
def test_the_marks_of_an_edit_reach_exactly_the_nodes_marked_by_names(
    project: Project, node: graph.Node
) -> None:
    for n in graph.NODES:
        ups = {(e.upstream, "i"): "v1" for e in graph.EDGES if e.downstream == n.key}
        if ups:
            jobs.record_inputs(project, n.key, "i", ups)
    every_guard = {e.number for e in graph.EDGES if e.guarded}
    marks = jobs.set_stale_marks(project, node.key, "i", "v2", guards_hold=every_guard)
    assert {m.node for m in marks} == graph.marked_by(node.key)
    assert len(marks) == len({m.node for m in marks})  # a record is marked once
    assert jobs.set_stale_marks(project, node.key, "i", "v3", guards_hold=every_guard) == []


def test_a_label_edit_marks_the_factor_version_but_no_fit(project: Project) -> None:
    jobs.record_inputs(project, "factor_version", "f1", {("curation_labels", "L"): "h1"})
    jobs.record_inputs(project, "correction_version", "c1", {("factor_version", "f1"): "1"})
    jobs.record_inputs(project, "fit", "fit1", {("correction_version", "c1"): "1"})
    marks = jobs.set_stale_marks(project, "curation_labels", "L", "h2", guards_hold={11})
    assert [(m.node, m.edge) for m in marks] == [("factor_version", 11), ("correction_version", 19)]


def test_a_guard_is_judged_for_each_downstream_record(project: Project) -> None:
    for f in ("f1", "f2"):
        jobs.record_inputs(project, "factor_version", f, {("trace_generation", "t"): "v1"})
        jobs.record_inputs(project, "correction_version", f"c{f}", {("factor_version", f): "1"})
    asked: list[tuple[int, str, str]] = []

    def holds(edge: int, node: str, instance: str) -> bool:
        asked.append((edge, node, instance))
        return instance == "f1"  # the changed intensities touch a contributor of f1 only

    marks = jobs.set_stale_marks(project, "trace_generation", "t", "v2", guards_hold=holds)
    assert [(m.node, m.instance, m.edge) for m in marks] == [
        ("factor_version", "f1", 7),
        ("correction_version", "cf1", 19),
    ]
    assert sorted(asked) == [(7, "factor_version", "f1"), (7, "factor_version", "f2")]
    # A record already marked is not judged again; the other one is judged again.
    asked.clear()
    again = jobs.set_stale_marks(project, "trace_generation", "t", "v3", guards_hold=holds)
    assert (again, asked) == ([], [(7, "factor_version", "f2")])
    # The edge-number form still works and answers for every record of the edge.
    every = jobs.set_stale_marks(project, "trace_generation", "t", "v3", guards_hold={7})
    assert [(m.node, m.instance) for m in every] == [
        ("factor_version", "f2"),
        ("correction_version", "cf2"),
    ]


@pytest.mark.parametrize("release", [False, True], ids=["stolen", "stolen-and-released"])
def test_a_lock_that_moves_while_the_guards_are_asked_stores_no_mark(
    project: Project, release: bool
) -> None:
    jobs.record_inputs(project, "factor_version", "f1", {("trace_generation", "t"): "v1"})
    thief = Project(project.path, identity=LockIdentity("other-host", "someone", 4242))

    def holds(_edge: int, _node: str, _instance: str) -> bool:
        thief.steal_lock()
        if release:
            thief.release_lock()
        return True

    with pytest.raises(LockedError):
        jobs.set_stale_marks(project, "trace_generation", "t", "v2", guards_hold=holds)
    assert jobs.read_stale_marks(project.path) == []
    if not release:
        thief.release_lock()
    project.acquire_lock()


def test_recorded_inputs_need_an_edge_and_are_recorded_once(project: Project) -> None:
    with pytest.raises(ValueError, match="no edge"):
        jobs.record_inputs(project, "fit", "f", {("map", "m"): "x"})
    jobs.record_inputs(project, "fit", "f", {("trace_generation", "1"): "x"})
    with pytest.raises(ValueError, match="already recorded"):
        jobs.record_inputs(project, "fit", "f", {("trace_generation", "1"): "y"})
    assert [r.identity for r in jobs.read_recorded_inputs(project.path)] == ["x"]


# --- the reference page ---------------------------------------------------------------------


_JOBS_SECTION = "### Jobs, recorded inputs and stale marks"


def _jobs_section(page: str) -> str:
    """The section of the reference page on jobs, up to the next heading of any level."""
    start = page.index(_JOBS_SECTION) + len(_JOBS_SECTION)
    end = re.search(r"^#{1,6} ", page[start:], flags=re.MULTILINE)
    return page[start : start + end.start()] if end else page[start:]


def _undocumented(page: str) -> set[str]:
    """The job states and tables that the jobs section of ``page`` does not document."""
    section = _jobs_section(page)
    rows = set(re.findall(r"^\| `([a-z]+)` \|", section, flags=re.MULTILINE))
    missing = {s.value for s in jobs.JobState} - rows
    tables = ("`/settings/jobs`", "`/settings/recorded_inputs`", "`/settings/stale_marks`")
    return missing | {t for t in tables if t not in section}


def test_the_reference_page_documents_every_job_state_and_table() -> None:
    page = FORMAT_PAGE.read_text(encoding="utf-8")
    assert _undocumented(page) == set()
    # The state table is what is read: a removed row fails even though the state's word is
    # still on the page (here, in the row of another state and in the prose).
    row = next(line for line in page.splitlines() if line.startswith("| `cancelled` |"))
    assert _undocumented(page.replace(row + "\n", "", 1)) == {"cancelled"}
    # And only the jobs section is read: the fresh-store row above it does not count.
    assert "`/settings/jobs`" in page[: page.index(_JOBS_SECTION)]
    assert _undocumented(page.replace(_JOBS_SECTION, "### Elsewhere", 1) + _JOBS_SECTION) == {
        s.value for s in jobs.JobState
    } | {"`/settings/jobs`", "`/settings/recorded_inputs`", "`/settings/stale_marks`"}
