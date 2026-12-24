# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""``tether lock recover``: recover a writer lock that a stopped Tether left (#1721).

A Tether process that is killed while it holds the writer lock of a path leaves
``<name>.lock`` behind. The next writer is then refused, for example ``tether extract
--overwrite`` or ``tether export subset --overwrite`` to that name. The application recovers
such a lock with one click when it opens the project (#626). This command gives the command
line the same recovery, also for a name that holds no project, which the application cannot
open.

The command acts only when [`lock_recovery`][tether.project.lock.lock_recovery] gives the
verdict [`RecoveryAction.RECOVER`][tether.project.lock.RecoveryAction]: the holder was a
Tether process of this user on this computer, and that process no longer runs. Then
[`recover_lock`][tether.project.lock.recover_lock] takes the lock, after it reads and judges
the lock again under its guard. When the path is a project that this Tether can write, the
command records the takeover in it under the new lock
([`Project.record_lock_takeover`][tether.project.core.Project.record_lock_takeover],
ADR-0121), as the application does. Then it releases the lock, so ``<name>.lock`` is gone.
The record goes with the project: a retry with ``--overwrite`` replaces both, and the output
says so. The WARNING line of [`recover_lock`][tether.project.lock.recover_lock] in the log stays.

When the command cannot read the path, or the path is a project that it cannot write, it still
releases the lock. But it says that no record was written, and it exits 1 (#1882). It exits 0
only when it wrote the record or knows that the path is not a project.

Every other verdict is refused, and nothing is written: no lock, a holder that still runs,
a holder on another computer or of another user, and a corrupt lock. The command never takes
a stale lock of another computer or user. Exit codes: 0 recovered, 1 failed, 2 refused.

[`recover_hint`][] is the line that ``tether extract --overwrite`` and ``tether export subset
--overwrite`` add to their refusal when the lock that refuses them is one this command
recovers.

Only `argparse` is imported at module level, so ``tether --version`` stays free of the
HDF5 stack.
"""

from __future__ import annotations

import argparse
import stat
import sys
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from tether.project.lock import LockInfo, LockRecovery

__all__ = [
    "RECOVER_FAILED_EXIT",
    "RECOVER_REFUSED_EXIT",
    "add_lock_parser",
    "recover_hint",
    "run_lock",
]

#: ``tether lock recover`` exits with this code when it took the lock but a later step failed
#: (for example, it could not read the project to record the takeover), or when it could not
#: read or take the lock.
RECOVER_FAILED_EXIT = 1

#: ``tether lock recover`` exits with this code when it refused the lock and wrote nothing.
RECOVER_REFUSED_EXIT = 2

_PROG = "tether lock recover"

#: The first bytes of an HDF5 file. They are at offset 0, or after a user block, at 512 bytes
#: or a doubling of that.
_HDF5_SIGNATURE = b"\x89HDF\r\n\x1a\n"


def add_lock_parser(subparsers: argparse._SubParsersAction) -> None:
    """Register the ``lock`` subcommand and its ``recover`` action."""
    lock = subparsers.add_parser(
        "lock",
        help="recover a writer lock that a stopped Tether left",
        description="The writer lock of a .tether project or of a path that a command writes.",
    )
    actions = lock.add_subparsers(dest="lock_action", metavar="<action>", required=True)
    recover = actions.add_parser(
        "recover",
        help="remove a writer lock that a stopped Tether of this user left on this computer",
        description=(
            "Remove the writer lock of path when a Tether process of this user on this "
            "computer held it and no longer runs. For a project, record the takeover in the "
            "project first. Every other lock is refused, and nothing is written. Exit codes: "
            f"0 recovered, {RECOVER_FAILED_EXIT} failed, {RECOVER_REFUSED_EXIT} refused."
        ),
    )
    recover.add_argument(
        "path",
        help="the .tether project, or the path that a command writes, whose lock to recover",
    )


def _holder(owner: LockInfo) -> str:
    return f"{owner.user}@{owner.host} (pid {owner.pid}, acquired {owner.timestamp})"


def _refusal(path: Path, verdict: LockRecovery | None) -> str | None:
    """Why the lock of ``path`` is not one to recover, or ``None`` when it is."""
    from tether.project.lock import RecoveryAction, lock_path

    if verdict is None:
        return f"{path} has no lock of another process to recover"
    if verdict.action is RecoveryAction.RECOVER and verdict.owner is not None:
        return None
    if verdict.owner is None:
        return (
            f"the lock file {lock_path(path)} is corrupt, so its holder is unknown; "
            "this command never takes it"
        )
    holder = _holder(verdict.owner)
    if verdict.holder_running:
        return (
            f"{path} is locked by {holder}, which still runs on this computer; "
            "close that Tether, or wait for it to finish"
        )
    where = "another user" if verdict.same_host else "another computer"
    return (
        f"{path} is locked by {holder}, of {where}; this command takes only a lock that a "
        "stopped Tether process of this user left on this computer"
    )


def _has_hdf5_signature(path: Path) -> bool:
    """Whether ``path`` holds the signature of an HDF5 file; ``OSError`` when it is unreadable."""
    offset = 0
    with path.open("rb") as file:
        while True:
            file.seek(offset)
            found = file.read(len(_HDF5_SIGNATURE))
            if found == _HDF5_SIGNATURE:
                return True
            if len(found) < len(_HDF5_SIGNATURE):
                return False
            offset = offset * 2 or 512


def _has_project_marker(path: Path) -> bool:
    """Whether the root of the HDF5 file ``path`` has the ``format`` marker of a project."""
    import h5py

    from tether.io.schema import FORMAT_TAG

    with h5py.File(path, "r") as store:
        marker = store.attrs.get("format")
    if isinstance(marker, bytes):
        marker = marker.decode("utf-8", "replace")
    return isinstance(marker, str) and marker == FORMAT_TAG


def _not_a_project(path: Path) -> str | None:
    """Why ``path`` is known to be no project, or ``None`` for a project this Tether can write.

    Raises ``OSError`` when the file cannot be read, so nobody knows what it is, and
    ``ValueError`` when it is a project that this Tether cannot write, for example one of a
    newer version (#1882). [`assert_is_compatible_project`][] gives one ``ValueError`` for
    these cases and for a file that is no project, so this function reads the file again to
    tell them apart.
    """
    from tether.io.schema import assert_is_compatible_project

    try:
        mode = path.stat().st_mode
    except FileNotFoundError:
        return f"{path} does not exist"
    if not stat.S_ISREG(mode):
        return f"{path} is not a file"
    try:
        assert_is_compatible_project(path)
    except ValueError as exc:
        cause = exc.__cause__
        if isinstance(cause, OSError):
            if _has_hdf5_signature(path):
                raise OSError(f"{path} is an HDF5 file that cannot be read: {cause}") from exc
        elif _has_project_marker(path):
            raise
        return str(exc)
    return None


def _record(path: Path, verdict: LockRecovery, taken: LockInfo, ousted: LockInfo | None) -> None:
    """Write the takeover row into the project under the recovered lock (ADR-0121).

    The row is written inside [`holding`][tether.project.lock.holding], so a steal by another
    process cannot land between the check of the lock and the write.
    """
    from tether.project import lock
    from tether.project.core import Project

    with lock.holding(path, taken):
        Project(path).record_lock_takeover(verdict.action, taken, ousted)


def _recover(path: Path) -> int:
    """Handle ``tether lock recover PATH``; return the exit code."""
    from tether.project import lock

    try:
        verdict = lock.lock_recovery(path)
    except OSError as exc:
        print(f"{_PROG}: {exc}", file=sys.stderr)
        return RECOVER_FAILED_EXIT
    refusal = _refusal(path, verdict)
    if refusal is not None:
        print(f"{_PROG}: {refusal}. Nothing was written.", file=sys.stderr)
        return RECOVER_REFUSED_EXIT
    assert verdict is not None
    try:
        taken, ousted = lock.recover_lock(path, verdict)
    except lock.LockedError as exc:
        print(
            f"{_PROG}: the lock changed after it was read ({exc}). Nothing was written.",
            file=sys.stderr,
        )
        return RECOVER_REFUSED_EXIT
    except OSError as exc:
        print(f"{_PROG}: {exc}", file=sys.stderr)
        return RECOVER_FAILED_EXIT
    assert ousted is not None  # a RECOVER verdict always names its holder
    code = 0
    lines = [
        f"{path}: removed the lock of {_holder(ousted)}, a Tether process of yours on this "
        "computer that no longer runs"
    ]
    # From here on this process holds the lock, so every path out of this block releases it.
    try:
        try:
            not_a_project = _not_a_project(path)
            if not_a_project is None:
                _record(path, verdict, taken, ousted)
        except (OSError, ValueError, KeyError, RuntimeError) as exc:
            # RuntimeError: a LockError, or an HDF5 error that h5py maps to no other type.
            message = exc.args[0] if isinstance(exc, KeyError) and exc.args else exc
            print(f"{_PROG}: the takeover record was not written: {message}", file=sys.stderr)
            code = RECOVER_FAILED_EXIT
        else:
            if not_a_project is None:
                lines.append(f"  recorded the takeover in {path}")
                lines.append(
                    "  a retry with --overwrite replaces the project together with this record; "
                    "the WARNING line of the tether.project.lock log stays"
                )
            else:
                lines.append(f"  no takeover record: {not_a_project}")
    finally:
        try:
            released = lock.release(path, taken)
        except OSError as exc:
            print(f"{_PROG}: the recovered lock was not released: {exc}", file=sys.stderr)
            released, code = None, RECOVER_FAILED_EXIT
    if released is False:
        # The release is nonce-checked: another writer took the lock after the recovery, and
        # that writer's lock stays.
        print(
            f"{_PROG}: another writer took the lock of {path} after the recovery; its lock stays",
            file=sys.stderr,
        )
        code = RECOVER_FAILED_EXIT
    if released:
        lines.append(f"  released the lock: {lock.lock_path(path)} is gone")
    print("\n".join(lines))
    return code


def run_lock(args: argparse.Namespace) -> int:
    """Handle ``tether lock <action>``; return the exit code."""
    if args.lock_action == "recover":
        return _recover(Path(args.path))
    raise AssertionError(f"unknown lock action: {args.lock_action}")  # pragma: no cover


def recover_hint(path: str | Path, error: BaseException | None) -> str | None:
    """Return the line that names ``tether lock recover`` for a refused overwrite, or ``None``.

    ``error`` is the error that refused the writer, or its cause. The line is given only when
    it is a [`LockedError`][tether.project.lock.LockedError] and the lock of ``path`` has the
    verdict [`RecoveryAction.RECOVER`][tether.project.lock.RecoveryAction] now: a Tether
    process of this user on this computer held it and no longer runs. The command in the line
    is quoted for the shell of this platform, so a person can copy it as printed. A path that
    starts with ``-`` comes after a ``--`` (#1882).
    """
    from tether.project.lock import LockedError, RecoveryAction, lock_recovery

    if not isinstance(error, LockedError):
        return None
    try:
        verdict = lock_recovery(path)
    except OSError:
        return None
    if verdict is None or verdict.action is not RecoveryAction.RECOVER:
        return None
    return (
        "  that Tether process no longer runs on this computer; to recover the lock: "
        + _command_line_for(path)
    )


def _command_line_for(path: str | Path) -> str:
    """``tether lock recover PATH``, quoted for the shell of this platform (#1310)."""
    from tether.cli import _command_line

    return _command_line("tether", "lock", "recover", path=str(path))
