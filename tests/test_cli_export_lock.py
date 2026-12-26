# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""``tether export subset --overwrite`` publishes under the destination's writer lock (#1667).

A subset is a complete project, built at a temporary sibling and moved into place with one
``os.replace`` (ADR-0112). Before #1667 the command passed ``overwrite=True`` to
``export_subset_tether`` with no lock, so it replaced a project that another writer held,
exited 0 and left that writer's descriptor on an orphaned file. These tests pin the fix:

* a destination another writer holds is refused, exit 1, the holder named, the destination's
  bytes and inode unchanged, with a lock record written by hand and with a real second
  process that holds the lock;
* the command holds the destination's lock while the function runs and passes its check as
  ``publish_guard``, so a takeover during the build stops the publish;
* a destination no writer holds is replaced as before, and the lock is released after.

The read-only promise for the *source* project stays where it is pinned,
``tests/test_cli_export.py::test_the_source_and_its_lock_file_are_unchanged``.

Headless (no Qt); gated on ``h5py`` like the export tests it mirrors.
"""

from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys
from datetime import UTC, datetime

import pytest

pytest.importorskip("numpy")
pytest.importorskip("h5py")

import numpy as np  # noqa: E402

from _analysis_store import MEANS, build_store_with_model  # noqa: E402
from tether.cli import main  # noqa: E402
from tether.imaging.extract import read_molecules  # noqa: E402
from tether.project import export as export_module  # noqa: E402
from tether.project import lock  # noqa: E402

_SIDECAR = ".provenance.json"

#: A writer in another process holds the lock until it reads a line on stdin.
_HOLDER_SCRIPT = """
import sys
from tether.project import lock

held = lock.acquire(sys.argv[1])
print(held.nonce, flush=True)
sys.stdin.readline()
lock.release(sys.argv[1], held)
"""


def _states() -> np.ndarray:
    """Four molecules over twelve frames (three states), as ``tests/test_cli_export.py``."""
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
def projects(tmp_path):
    """``a/exp.tether`` (four molecules, the second rejected) and ``b/exp.tether`` (four)."""
    (tmp_path / "a").mkdir()
    (tmp_path / "b").mkdir()
    source, _ = build_store_with_model(
        tmp_path / "a", _states(), MEANS, rejected=[False, True, False, False]
    )
    destination, _ = build_store_with_model(tmp_path / "b", _states(), MEANS)
    return source.path, destination.path


def _digest(path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _state(path) -> tuple[str, int]:
    """The bytes and the inode of ``path``: a replace changes the inode, a write the bytes."""
    return _digest(path), os.stat(path).st_ino


def _another_writer() -> lock.LockInfo:
    """A live lock record of a writer on another computer (the issue's reproduction)."""
    return lock.LockInfo(
        host="another-host",
        user="another-user",
        pid=4242,
        timestamp=datetime.now(UTC).isoformat(),
        nonce="held-by-another-writer",
    )


def _hold_by_hand(destination, holder: lock.LockInfo):
    lock_file = lock.lock_path(destination)
    lock_file.write_text(json.dumps(holder.to_dict(), indent=2), encoding="utf-8")
    return lock_file


def _leftovers(destination) -> list[str]:
    """Staged siblings the export left beside ``destination``."""
    return sorted(p.name for p in destination.parent.glob(f"{destination.name}.*.tmp"))


def _subset(source, destination, *flags: str) -> int:
    return main(["export", "subset", str(source), "-o", str(destination), *flags])


# --------------------------------------------------------------------------- #
# A destination another writer holds is refused
# --------------------------------------------------------------------------- #


def test_overwrite_refuses_a_project_another_writer_holds(projects, capsys) -> None:
    """The issue's reproduction: exit 1, the holder named, the destination unchanged."""
    source, destination = projects
    holder = _another_writer()
    lock_file = _hold_by_hand(destination, holder)
    before = _state(destination)

    assert _subset(source, destination, "--overwrite") == 1

    err = capsys.readouterr().err
    assert err.startswith(f"tether export subset: {lock_file} is locked: ")
    assert "held by another-user@another-host (pid 4242, acquired " in err
    assert len(err.strip().splitlines()) == 1
    assert _state(destination) == before
    assert lock.read_lock(destination) == holder
    assert not destination.with_name(destination.name + _SIDECAR).exists()
    assert _leftovers(destination) == []


def test_overwrite_refuses_a_project_a_second_process_holds(projects, capsys) -> None:
    """A real writer in a second process: refused while it holds, replaced once it lets go."""
    source, destination = projects
    before = _state(destination)
    holder = subprocess.Popen(  # noqa: S603 - the test's own interpreter and script
        [sys.executable, "-c", _HOLDER_SCRIPT, str(destination)],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    try:
        assert holder.stdout is not None
        nonce = holder.stdout.readline().strip()
        assert nonce, holder.stderr.read() if holder.stderr else ""
        held = lock.read_lock(destination)
        assert held is not None
        assert held.nonce == nonce

        assert _subset(source, destination, "--overwrite") == 1

        err = capsys.readouterr().err
        assert "is locked: held by " in err
        assert f"{held.user}@{held.host} (pid {held.pid}, " in err
        assert _state(destination) == before
        assert lock.read_lock(destination) == held
        assert _leftovers(destination) == []
    finally:
        if holder.poll() is None:
            holder.communicate("\n", timeout=30)

    assert holder.returncode == 0
    assert lock.read_lock(destination) is None
    # Once the other writer lets go, the overwrite replaces the project and releases the lock.
    assert _subset(source, destination, "--overwrite") == 0
    assert _state(destination) != before
    assert read_molecules(destination).shape[0] == 3  # the rejected molecule is left out
    assert lock.read_lock(destination) is None


# --------------------------------------------------------------------------- #
# The command publishes under the destination's lock
# --------------------------------------------------------------------------- #


def test_overwrite_holds_the_destination_lock_and_passes_its_check(projects, monkeypatch) -> None:
    """The function runs while this process holds the lock, with the lock's check as guard."""
    source, destination = projects
    real = export_module.export_subset_tether
    seen: dict[str, object] = {}

    def spy(*args, publish_guard=None, **kwargs):
        seen["holder"] = lock.read_lock(destination)
        seen["guard"] = publish_guard
        return real(*args, publish_guard=publish_guard, **kwargs)

    monkeypatch.setattr(export_module, "export_subset_tether", spy)

    assert _subset(source, destination, "--overwrite") == 0

    holder, me = seen["holder"], lock.local_identity()
    assert isinstance(holder, lock.LockInfo)
    assert (holder.host, holder.user, holder.pid) == (me.host, me.user, me.pid)
    assert callable(seen["guard"])
    assert lock.read_lock(destination) is None  # released after the publish


def test_a_takeover_during_the_build_stops_the_publish(projects, monkeypatch, capsys) -> None:
    """The check runs just before the replace: a lock taken over meanwhile stops it."""
    source, destination = projects
    before = _state(destination)
    holder = _another_writer()
    real = export_module._copy_molecule_rows

    def taken_over(*args, **kwargs):
        real(*args, **kwargs)
        _hold_by_hand(destination, holder)  # another writer took the lock over meanwhile

    monkeypatch.setattr(export_module, "_copy_molecule_rows", taken_over)

    assert _subset(source, destination, "--overwrite") == 1

    err = capsys.readouterr().err
    assert err == (
        f"tether export subset: {lock.lock_path(destination)} lock ownership changed "
        "before publish\n"
    )
    assert _state(destination) == before
    assert lock.read_lock(destination) == holder  # the successor's lock is never removed
    assert not destination.with_name(destination.name + _SIDECAR).exists()
    assert _leftovers(destination) == []


def test_without_overwrite_no_lock_is_taken(projects, tmp_path, monkeypatch) -> None:
    """A new destination is written as before: the function gets no guard."""
    source, _ = projects
    out = tmp_path / "new.tether"
    real = export_module.export_subset_tether
    seen: dict[str, object] = {}

    def spy(*args, publish_guard=None, **kwargs):
        seen["holder"] = lock.read_lock(out)
        seen["guard"] = publish_guard
        return real(*args, publish_guard=publish_guard, **kwargs)

    monkeypatch.setattr(export_module, "export_subset_tether", spy)

    assert _subset(source, out) == 0
    assert seen == {"holder": None, "guard": None}
    assert read_molecules(out).shape[0] == 3


# --------------------------------------------------------------------------- #
# A destination nobody holds is replaced as before
# --------------------------------------------------------------------------- #


@pytest.mark.parametrize("holder", ["gone", "running"])
def test_without_overwrite_only_a_killed_publish_is_replaced(
    projects, tmp_path, capsys, holder
) -> None:
    """An empty file whose lock names a dead process here does not block the command (#1874)."""
    source, _destination = projects
    out = tmp_path / "new.tether"
    out.write_bytes(b"")
    child = subprocess.Popen([sys.executable, "-c", "input()"], stdin=subprocess.PIPE)  # noqa: S603
    try:
        if holder == "gone":
            child.communicate()
        me = lock.local_identity()
        lock.acquire(out, identity=lock.LockIdentity(host=me.host, user=me.user, pid=child.pid))

        code = _subset(source, out)
    finally:
        child.kill()
        child.communicate()

    if holder == "gone":
        assert code == 0, capsys.readouterr().err
        assert len(read_molecules(out)) > 0
        assert lock.read_lock(out) is None
    else:
        assert code == 1
        assert "already exists; pass --overwrite to replace it" in capsys.readouterr().err
        assert out.read_bytes() == b""


def test_overwrite_replaces_a_project_nobody_holds(projects, capsys) -> None:
    source, destination = projects
    before = _state(destination)

    assert _subset(source, destination, "--overwrite") == 0

    assert capsys.readouterr().out == f"Exported 3 molecule(s) -> {destination}\n"
    assert _state(destination) != before
    assert read_molecules(destination).shape[0] == 3
    stamp = json.loads(
        destination.with_name(destination.name + _SIDECAR).read_text(encoding="utf-8")
    )
    assert stamp["tether_export"] == "subset-tether"
    assert lock.read_lock(destination) is None
    assert _leftovers(destination) == []


def test_several_projects_each_publish_under_their_own_lock(projects, tmp_path, capsys) -> None:
    """One held destination fails alone; the other project's subset is still written."""
    source, other = projects
    folder = tmp_path / "exports"
    folder.mkdir()
    held = folder / "exp-subset.tether"
    held.write_bytes(b"a project another writer holds")
    _hold_by_hand(held, _another_writer())
    other = other.rename(tmp_path / "b" / "other.tether")

    argv = ["export", "subset", str(source), str(other), "-o", str(folder), "--overwrite"]
    assert main(argv) == 1

    captured = capsys.readouterr()
    assert captured.err.startswith(f"tether export subset: {source}: ")
    assert "is locked: held by another-user@another-host" in captured.err
    assert held.read_bytes() == b"a project another writer holds"
    assert captured.out == f"Exported 4 molecule(s) -> {folder / 'other-subset.tether'}\n"
    assert lock.read_lock(folder / "other-subset.tether") is None
