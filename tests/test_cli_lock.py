# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""``tether lock recover`` recovers a writer lock that a killed Tether left (#1721).

A process that is killed while it holds ``publish_lock`` leaves ``<name>.lock`` behind, and the
next ``tether extract --overwrite`` or ``tether export subset --overwrite`` to that name is
refused. These tests pin the command that recovers it:

* the refusal after a killed holder, with a real second process that is killed while it holds
  the lock (the reproduction of the issue), now names ``tether lock recover``, and after the
  command the next overwrite proceeds;
* on a project, the command records the takeover in the project (ADR-0121) before it releases
  the lock; on a name that holds no project, it only removes ``<name>.lock``;
* a live holder, a holder on another computer or of another user, a corrupt lock, no lock and a
  lock that changed after it was read are refused with exit 2, and nothing is written.

Headless (no Qt); gated on ``h5py`` like the export tests it uses.
"""

from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys
from datetime import UTC, datetime, timedelta

import pytest

pytest.importorskip("numpy")
pytest.importorskip("h5py")

import numpy as np  # noqa: E402

from _analysis_store import MEANS, build_store_with_model  # noqa: E402
from tether import cli_lock  # noqa: E402
from tether.cli import main  # noqa: E402
from tether.io.schema import create_project  # noqa: E402
from tether.project import lock, lock_takeovers  # noqa: E402
from tether.project.core import Project  # noqa: E402
from tether.project.lock import LockIdentity  # noqa: E402

#: A publisher in another process: it holds the destination's writer lock, says so and waits
#: to be killed, as the reproduction of #1721 does.
_PUBLISH_HOLDER = """
import sys
import time
from tether.project import lock

with lock.publish_lock(sys.argv[1]):
    print("held", flush=True)
    time.sleep(300)
"""


def _kill_while_publishing(path) -> int:
    """Run a publisher that holds ``path``'s lock, kill it, and return its PID."""
    child = subprocess.Popen(
        [sys.executable, "-c", _PUBLISH_HOLDER, str(path)],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    try:
        assert child.stdout is not None
        line = child.stdout.readline().strip()
        assert line == "held", child.stderr.read() if child.stderr else ""
    finally:
        child.kill()
        child.communicate(timeout=30)
    return child.pid


def _dead_pid() -> int:
    """The PID of a child that has exited (and been reaped)."""
    child = subprocess.Popen([sys.executable, "-c", "pass"])
    child.wait()
    return child.pid


@pytest.fixture
def me() -> LockIdentity:
    return lock.local_identity()


@pytest.fixture
def running_pid():
    """The PID of a child that runs until the test ends."""
    child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(120)"])
    try:
        yield child.pid
    finally:
        child.kill()
        child.wait()


def _states() -> np.ndarray:
    """Four molecules over twelve frames (three states), as ``tests/test_cli_export_lock.py``."""
    return np.array(
        [
            [0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0],
            [0, 0, 0, 0, 0, 0, 1, 1, 1, 1, 1, 1],
            [1, 1, 1, 2, 2, 2, 2, 1, 1, 1, 0, 0],
            [2, 2, 1, 1, 0, 0, 0, 1, 1, 2, 2, 2],
        ],
        dtype="int64",
    )


@pytest.fixture
def source(tmp_path):
    """A project with four molecules to export a subset from."""
    (tmp_path / "src").mkdir()
    project, _ = build_store_with_model(tmp_path / "src", _states(), MEANS)
    return project.path


@pytest.fixture
def project_path(tmp_path):
    path = tmp_path / "exp.tether"
    create_project(path)
    return path


def _text(value: object) -> str:
    """An HDF5 string field as text: h5py reads variable-length strings as bytes."""
    return value.decode() if isinstance(value, bytes) else str(value)


def _digest(path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _recover(path) -> int:
    return main(["lock", "recover", str(path)])


def _subset(source, destination) -> int:
    return main(["export", "subset", str(source), "-o", str(destination), "--overwrite"])


def _old(seconds_past_stale: float = 60.0) -> datetime:
    timeout = timedelta(seconds=lock.DEFAULT_STALENESS_TIMEOUT_S)
    return datetime.now(UTC) - timeout - timedelta(seconds=seconds_past_stale)


# --------------------------------------------------------------------------- #
# The reproduction: a killed publisher, then the next overwrite
# --------------------------------------------------------------------------- #


def test_a_killed_publish_refuses_the_next_overwrite_until_the_lock_is_recovered(
    tmp_path, source, capsys
) -> None:
    """The issue's reproduction, then its fix: the refusal names the command that recovers."""
    destination = tmp_path / "new.tether"
    pid = _kill_while_publishing(destination)
    assert not destination.exists()
    assert lock.lock_path(destination).exists()
    verdict = lock.lock_recovery(destination)
    assert verdict is not None
    assert verdict.action is lock.RecoveryAction.RECOVER
    assert verdict.owner is not None
    assert verdict.owner.pid == pid

    assert _subset(source, destination) == 1
    err = capsys.readouterr().err.strip().splitlines()
    assert err[0].startswith(f"tether export subset: {lock.lock_path(destination)} is locked: ")
    assert f"(pid {pid}, acquired " in err[0]
    assert err[1:] == [
        "  that Tether process no longer runs on this computer; to recover the lock: "
        + cli_lock._command_line_for(destination)
    ]
    assert not destination.exists()

    assert _recover(destination) == 0
    out = capsys.readouterr().out
    assert f"{destination}: removed the lock of " in out
    assert f"(pid {pid}, acquired " in out
    assert f"no takeover record: {destination} does not exist" in out
    assert not lock.lock_path(destination).exists()
    assert not destination.exists()

    assert _subset(source, destination) == 0
    assert "Exported 4 molecule(s)" in capsys.readouterr().out
    assert lock.lock_path(destination).exists() is False


def test_a_killed_publish_names_the_command_in_the_refusal_of_extract(tmp_path, capsys) -> None:
    """``tether extract --overwrite`` names it too; the lock is taken before the movie is read."""
    destination = tmp_path / "new.tether"
    _kill_while_publishing(destination)
    movie = tmp_path / "movie.tif"
    movie.write_bytes(b"not read: the lock refuses first")

    code = main(["extract", str(movie), "-o", str(destination), "--overwrite"])

    assert code == 1
    err = capsys.readouterr().err.strip().splitlines()
    assert err[0].startswith(f"tether extract: {lock.lock_path(destination)} is locked: ")
    assert err[1].endswith(f"to recover the lock: {cli_lock._command_line_for(destination)}")
    assert not destination.exists()

    assert _recover(destination) == 0
    assert not lock.lock_path(destination).exists()
    # The next overwrite now gets past the lock, to the movie it cannot read.
    assert main(["extract", str(movie), "-o", str(destination), "--overwrite"]) == 1
    err = capsys.readouterr().err
    assert "is locked" not in err
    assert "tether lock recover" not in err
    assert not lock.lock_path(destination).exists()


def test_the_refusal_names_no_command_for_a_lock_it_cannot_recover(
    tmp_path, source, capsys
) -> None:
    """A holder on another computer gets the plain refusal, one line, as before."""
    destination = tmp_path / "held.tether"
    holder = lock.acquire(destination, identity=LockIdentity("another-host", "another", 4242))

    assert _subset(source, destination) == 1

    err = capsys.readouterr().err
    assert len(err.strip().splitlines()) == 1
    assert "tether lock recover" not in err
    assert lock.read_lock(destination) == holder


# --------------------------------------------------------------------------- #
# A project: the takeover record, then the release
# --------------------------------------------------------------------------- #


def test_recover_on_a_project_records_the_takeover_and_releases_the_lock(
    project_path, me, capsys
) -> None:
    crashed = LockIdentity(host=me.host, user=me.user, pid=_dead_pid())
    prior = lock.acquire(project_path, identity=crashed)

    assert _recover(project_path) == 0

    out = capsys.readouterr().out.splitlines()
    assert out == [
        f"{project_path}: removed the lock of {me.user}@{me.host} (pid {crashed.pid}, acquired "
        f"{prior.timestamp}), a Tether process of yours on this computer that no longer runs",
        f"  recorded the takeover in {project_path}",
        f"  released the lock: {lock.lock_path(project_path)} is gone",
    ]
    rows = lock_takeovers.read_takeovers(project_path)
    assert len(rows) == 1
    row = rows[0]
    assert _text(row["action"]) == "recover"
    assert int(row["ousted_pid"]) == crashed.pid
    assert _text(row["ousted_timestamp"]) == prior.timestamp
    assert _text(row["holder_host"]) == me.host
    assert int(row["holder_pid"]) == os.getpid()
    assert not lock.lock_path(project_path).exists()
    # The project is free for the next writer.
    assert lock.lock_recovery(project_path) is None
    project = Project.open(project_path)
    project.acquire_lock()
    assert project.release_lock()


def test_recover_through_a_hard_link_removes_the_lock_of_both_names(tmp_path, me, capsys) -> None:
    first = tmp_path / "exp.tether"
    create_project(first)
    second = tmp_path / "alias.tether"
    try:
        os.link(first, second)
    except OSError as exc:  # pragma: no cover - filesystem without hard links
        pytest.skip(f"no hard links here: {exc}")
    if lock.file_identity(first) is None:  # pragma: no cover - no inode numbers
        pytest.skip("this filesystem reports no file identity")
    crashed = LockIdentity(host=me.host, user=me.user, pid=_dead_pid())
    lock.acquire(first, identity=crashed)

    assert _recover(second) == 0

    assert "  recorded the takeover in " in capsys.readouterr().out
    assert len(lock_takeovers.read_takeovers(first)) == 1
    assert not lock.lock_path(first).exists()
    assert not lock.lock_path(second).exists()
    rival = LockIdentity(host=f"{me.host}-OTHER", user="bob", pid=99)
    claimed = lock.acquire(first, identity=rival)
    assert lock.release(first, claimed)


def test_a_file_that_is_not_a_project_gets_no_record(tmp_path, me, capsys) -> None:
    """A map file, for example: its lock goes, and its bytes stay as they are."""
    path = tmp_path / "beads.npz"
    path.write_bytes(b"a map file, not a .tether project")
    before = _digest(path)
    lock.acquire(path, identity=LockIdentity(me.host, me.user, _dead_pid()))

    assert _recover(path) == 0

    out = capsys.readouterr().out
    assert f"  no takeover record: {path} is not a readable .tether HDF5 project" in out
    assert _digest(path) == before
    assert not lock.lock_path(path).exists()


def test_a_failed_record_exits_1_and_still_releases_the_lock(
    project_path, me, capsys, monkeypatch
) -> None:
    lock.acquire(project_path, identity=LockIdentity(me.host, me.user, _dead_pid()))

    def refuse(self, action, taken, ousted):
        raise OSError("the disk is full")

    monkeypatch.setattr(Project, "record_lock_takeover", refuse)

    assert _recover(project_path) == 1

    captured = capsys.readouterr()
    assert "tether lock recover: the takeover record was not written: the disk is full" in (
        captured.err
    )
    assert "  released the lock: " in captured.out
    assert not lock.lock_path(project_path).exists()
    assert len(lock_takeovers.read_takeovers(project_path)) == 0


# --------------------------------------------------------------------------- #
# Every other lock is refused, and nothing is written
# --------------------------------------------------------------------------- #


def _assert_refused(path, capsys, *, says: str) -> None:
    lock_file = lock.lock_path(path)
    before = lock_file.read_bytes() if lock_file.exists() else None
    project_before = _digest(path) if path.exists() else None

    assert _recover(path) == 2

    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err.startswith("tether lock recover: ")
    assert says in captured.err
    assert captured.err.rstrip().endswith("Nothing was written.")
    assert (lock_file.read_bytes() if lock_file.exists() else None) == before
    assert (_digest(path) if path.exists() else None) == project_before


def test_no_lock_is_refused(project_path, capsys) -> None:
    _assert_refused(project_path, capsys, says="has no lock of another process to recover")
    assert not lock.lock_path(project_path).exists()


def test_a_holder_that_still_runs_on_this_computer_is_refused(
    project_path, me, running_pid, capsys
) -> None:
    lock.acquire(project_path, identity=LockIdentity(me.host, me.user, running_pid), now=_old())
    _assert_refused(project_path, capsys, says="which still runs on this computer")
    assert len(lock_takeovers.read_takeovers(project_path)) == 0


@pytest.mark.parametrize("stale", [False, True], ids=["fresh", "stale"])
def test_a_holder_on_another_computer_is_refused(project_path, me, capsys, stale) -> None:
    remote = LockIdentity(host=f"{me.host}-OTHER", user=me.user, pid=1234)
    lock.acquire(project_path, identity=remote, now=_old() if stale else None)
    _assert_refused(project_path, capsys, says="of another computer")
    assert len(lock_takeovers.read_takeovers(project_path)) == 0


def test_a_stopped_holder_of_another_user_is_refused(project_path, me, capsys) -> None:
    other = LockIdentity(host=me.host, user=f"{me.user}-other", pid=_dead_pid())
    lock.acquire(project_path, identity=other, now=_old())
    _assert_refused(project_path, capsys, says="of another user")


def test_a_corrupt_lock_is_refused(project_path, capsys) -> None:
    lock.lock_path(project_path).write_text("{not json", encoding="utf-8")
    old = _old().timestamp()
    os.utime(lock.lock_path(project_path), (old, old))
    _assert_refused(project_path, capsys, says="is corrupt, so its holder is unknown")


def test_a_lock_that_changed_after_it_was_read_is_refused(
    project_path, me, capsys, monkeypatch
) -> None:
    """The holder's record is replaced between the read and the takeover: nothing is taken."""
    crashed = LockIdentity(host=me.host, user=me.user, pid=_dead_pid())
    lock.acquire(project_path, identity=crashed)
    replacement = lock.LockInfo(
        host=me.host,
        user=me.user,
        pid=crashed.pid,
        timestamp=datetime.now(UTC).isoformat(),
        nonce="a-later-record",
    )
    real = lock.lock_recovery

    def read_then_change(path, **kwargs):
        verdict = real(path, **kwargs)
        lock.lock_path(path).write_text(json.dumps(replacement.to_dict()), encoding="utf-8")
        return verdict

    monkeypatch.setattr(lock, "lock_recovery", read_then_change)

    assert _recover(project_path) == 2

    err = capsys.readouterr().err
    assert "the lock changed after it was read" in err
    assert err.rstrip().endswith("Nothing was written.")
    assert lock.read_lock(project_path) == replacement
    assert len(lock_takeovers.read_takeovers(project_path)) == 0


# --------------------------------------------------------------------------- #
# The hint
# --------------------------------------------------------------------------- #


def test_the_hint_is_only_for_a_locked_error_on_a_lock_to_recover(tmp_path, me) -> None:
    path = tmp_path / "with space.tether"
    held = lock.acquire(path, identity=LockIdentity(me.host, me.user, _dead_pid()))
    refusal = lock.LockedError(held, path=lock.lock_path(path))

    hint = cli_lock.recover_hint(path, refusal)
    assert hint is not None
    assert hint.endswith(cli_lock._command_line_for(path))
    assert cli_lock.recover_hint(path, OSError("not a lock")) is None
    assert cli_lock.recover_hint(path, None) is None
    assert cli_lock.recover_hint(tmp_path / "unlocked.tether", refusal) is None
