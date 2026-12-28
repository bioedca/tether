# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""Single-writer ``<file>.lock`` lifecycle + shared-storage hygiene (PRD §5.4, §7.10).

FR-CONCURRENCY. A ``.tether`` project commonly lives on OneDrive or a network
share where several lab members can open the same file. HDF5 is not multi-writer
safe, so Tether enforces a **one-owner-at-a-time** posture (PRD §5.4): a sidecar
``<file>.lock`` marks the current writer, non-owners are refused canonical writes
(the GUI shows a read-only banner, M2 S9 PR-B), and a **steal-lock** hands the
file over with a typed confirmation. This module is the Qt-free, headless core of
that lifecycle (PRD §7.11 — the GUI is a thin layer over the scriptable core).

Why wall-clock staleness, not PID-liveness (PRD §5.4)
-----------------------------------------------------
OneDrive is eventually-consistent and a **remote** PID cannot be probed across
machines, so liveness is judged by a **wall-clock staleness timeout** (default
≈ 30 min, PRD §11.2 "Lock staleness timeout") rather than by checking whether the
recorded PID is alive. A lock older than the timeout is *stale* — reclaimable, but
still only via an explicit steal (the timeout enables the steal; it does not
silently auto-acquire). Ownership is judged by the full ``(host, user, pid)``
identity: a different machine, process, or login is a foreign writer refused until
it steals. Comparing the login too keeps the guard safe against PID reuse — a
recycled PID owned by a *different* user is treated as foreign, never silently
granted write access.

The one place a PID is probed is a lock whose host is *this* computer
([`lock_recovery`][], #626): there the probe is local and reliable enough to tell a
crashed session (offered a one-click recovery) from a running one (never taken).
Every other holder is still judged by the wall clock alone.

The ``.lock`` sidecar is a JSON file (``<file>.tether.lock``) carrying
``host`` / ``user`` / ``pid`` / ``timestamp`` (PRD §5.1) plus a per-acquisition
``nonce`` so a holder can prove ownership for release even after PID reuse. It is
**not** part of the M0-frozen HDF5 schema (the schema module says so explicitly),
so nothing here touches ``schema-guard``. "Last-write-wins with version stamping"
(§5.4) is the HDF5 ``r+`` semantics plus the file's monotonic ``schema_version``;
a steal *surfaces* the prior owner ([`steal_lock`][] returns them) so the GUI can
warn the stealer — the prior owner's unsaved work is never silently merged back.

Hard-link names: the identity lock (ADR-0112)
---------------------------------------------
``<file>.lock`` is named after the path, so two hard-link names of one file have two
sidecars. A second, per-user lock joins them: a record in [`user_lock_dir`][] named by
[`file_identity`][] says which name's ``<file>.lock`` owns the file. While that lock
still carries the record's nonce, a claim through any other name is refused, and a
steal through another name takes over the owner's name too. Another user's names and
files with no usable identity keep only ``<file>.lock``.

Concurrent curation without blocking (PRD §7.10)
------------------------------------------------
Curation is the central daily workflow and must never be blocked while a file is
locked, so a locked-out non-owner can still **browse the canonical file read-only
and curate into their own split/subset ``.tether``** — writing provenance-tagged
``/labels`` keyed by the stable ``molecule_key`` (§5.1/§7.10) via
[`create_split_curation`][]. That split is the *producer* side of the M5
owner-pull merge (the owner's retrain later joins every split's ``/labels`` on
``molecule_key``); the merge itself is M5, not here.

OneDrive is also **detected, not prevented** (§5.4): [`conflict_copies`][]
surfaces the sync-conflict duplicates OneDrive/SharePoint leave beside the
project so the user can reconcile them.
"""

from __future__ import annotations

import errno
import getpass
import glob as _glob
import hashlib
import json
import logging
import os
import socket
import stat
import sys
import threading
import time
from contextlib import ExitStack, contextmanager, suppress
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from enum import StrEnum
from pathlib import Path
from threading import Lock
from typing import TYPE_CHECKING
from uuid import uuid4

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable, Iterator

    from tether.project.core import Project

__all__ = [
    "DEFAULT_STALENESS_TIMEOUT_S",
    "LOCK_SUFFIX",
    "CorruptLockError",
    "FileIdentity",
    "LockError",
    "LockIdentity",
    "LockInfo",
    "LockRecovery",
    "LockedError",
    "ProcessReservation",
    "PublishGuardRequiredError",
    "RecoveryAction",
    "acquire",
    "acquire_process_reservation",
    "assert_writable",
    "assert_process_reservation",
    "conflict_copies",
    "create_split_curation",
    "file_identity",
    "held_lock",
    "holding",
    "local_identity",
    "lock_path",
    "lock_recovery",
    "publish_lock",
    "read_lock",
    "recover_lock",
    "refresh",
    "release",
    "release_process_reservation",
    "replacement_identity",
    "steal_lock",
    "user_lock_dir",
]

#: Default wall-clock staleness timeout in seconds (PRD §11.2: "Lock staleness
#: timeout ≈ 30 min (wall-clock), then steal-confirm"). Configurable per call.
DEFAULT_STALENESS_TIMEOUT_S: float = 30.0 * 60.0

#: Suffix appended to the project file name to form the sidecar lock path
#: (``exp.tether`` -> ``exp.tether.lock``), so it never collides with a sibling
#: project sharing the stem but a different extension.
LOCK_SUFFIX = ".lock"

#: Stable same-path sidecar used only as an OS advisory serialization inode.
#: Lifecycle operations request ``0666`` (subject to the site's umask), then the
#: guard's owner adds read/write for every permission class that can write the
#: project directory, so a shared project keeps one cross-user ``O_RDWR`` guard
#: even under ``umask 022`` (#257, ADR-0096). Tether never unlinks or replaces it.
_GUARD_SUFFIX = ".guard"
_GUARD_ACQUIRE_TIMEOUT_S = 5.0
_GUARD_RETRY_INTERVAL_S = 0.01
# How long a thread waits for the lock check of another thread of this process. A check only
# reads a few small files, so this limit is for a file system that does not answer. It is the
# limit of the lifecycle guard, because a thread can check the lock while it holds that guard.
_GATE_ACQUIRE_TIMEOUT_S = 5.0
_GATE_RETRY_INTERVAL_S = 0.01
_ATOMIC_REPLACE_TIMEOUT_S = 5.0
_ATOMIC_REPLACE_RETRY_INTERVAL_S = 0.01
_WINDOWS_SHARING_WINERRORS = {5, 32, 33}
#: Only Windows refuses to replace a file because another program has it open.
_RETRY_SHARING_REFUSALS = os.name == "nt"
_ACTIVE_GUARD_FDS: set[int] = set()
_GUARD_REGISTRY_LOCK = Lock()

# A strict claim that repeatedly loses O_EXCL to a writer whose sidecar vanishes
# must fail closed rather than busy-spin the whole batch queue forever.
_STRICT_CLAIM_ATTEMPTS = 5

#: Every recovery or takeover is reported on this logger at WARNING (#626).
_LOG = logging.getLogger("tether.project.lock")


class _ProcessReservationState:
    """One ref-counted per-destination gate in this Python process."""

    __slots__ = ("claiming", "gate", "tokens", "users")

    def __init__(self) -> None:
        self.gate = threading.Lock()
        self.claiming = False  # the gate is held by a claim of the lock, not by a check
        self.tokens: set[str] = set()
        self.users = 0


_PROCESS_RESERVATIONS_GUARD = threading.Lock()
_PROCESS_RESERVATIONS: dict[str, _ProcessReservationState] = {}
_PROCESS_RESERVATIONS_CONTEXT = threading.local()
_PROCESS_RESERVATIONS_PID = os.getpid()


def _reset_process_reservations() -> None:
    """Drop inherited in-process gates after fork; sidecar locks remain authoritative."""
    global _PROCESS_RESERVATIONS_GUARD
    global _PROCESS_RESERVATIONS
    global _PROCESS_RESERVATIONS_CONTEXT
    global _PROCESS_RESERVATIONS_PID

    _PROCESS_RESERVATIONS_GUARD = threading.Lock()
    _PROCESS_RESERVATIONS = {}
    _PROCESS_RESERVATIONS_CONTEXT = threading.local()
    _PROCESS_RESERVATIONS_PID = os.getpid()


def _ensure_process_reservations_current() -> None:
    """Reset a registry inherited from a parent PID before consulting its locks."""
    if os.getpid() != _PROCESS_RESERVATIONS_PID:
        _reset_process_reservations()


if hasattr(os, "register_at_fork"):  # pragma: no branch - platform capability
    os.register_at_fork(after_in_child=_reset_process_reservations)


# --- errors ------------------------------------------------------------------


class LockError(RuntimeError):
    """Base class for single-writer lock failures."""


class CorruptLockError(LockError):
    """A ``.lock`` sidecar exists but is not readable/parseable JSON.

    Surfaced rather than silently ignored: an unparseable lock has an unknown
    owner, so a write is refused (via [`LockedError`][]) until the lock is
    explicitly stolen (which overwrites it once no process-local reservation blocks
    that execution context).
    """


class LockedError(LockError):
    """Raised when a canonical write/acquire is refused by a lock or reservation.

    Attributes
    ----------
    owner:
        The current sidecar holder, or ``None`` when a process-local reservation
        blocks access or the sidecar is corrupt.
    stale:
        Whether the held lock is older than the staleness timeout (PRD §5.4) — the
        GUI uses this to offer a one-click steal ("owner idle > 30 min").
    corrupt:
        Whether the refusal is due to an unparseable lock rather than a live owner.
    path:
        The ``.lock`` sidecar path, for the message/diagnostics.
    """

    def __init__(
        self,
        owner: LockInfo | None,
        *,
        stale: bool = False,
        corrupt: bool = False,
        path: Path | None = None,
    ) -> None:
        self.owner = owner
        self.stale = stale
        self.corrupt = corrupt
        self.path = path
        if corrupt:
            detail = "the lock file is corrupt (unknown owner)"
        elif owner is not None:
            detail = (
                f"held by {owner.user}@{owner.host} (pid {owner.pid}, "
                f"acquired {owner.timestamp}{'; stale' if stale else ''})"
            )
        else:
            detail = "held by another writer"
        super().__init__(f"{path if path is not None else 'project'} is locked: {detail}")


class PublishGuardRequiredError(LockError):
    """An atomic publish would replace an existing project without its writer lock.

    Every writer that publishes a complete project with ``os.replace`` must hold the
    destination's writer lock and pass the check [`publish_lock`][] yields as its
    ``publish_guard`` (#346, ADR-0112). Without one, the replacement could land on a
    project another writer holds open, whose later writes would then go to the
    replaced, orphaned file.
    """


# --- identity + lock record --------------------------------------------------

#: The canonical identity of one existing file: ``(st_dev, st_ino)`` (ADR-0112).
FileIdentity = tuple[int, int]


def _stat_identity(st: os.stat_result) -> FileIdentity | None:
    """Return ``(st_dev, st_ino)`` for ``st``, or ``None`` with no inode number."""
    if not st.st_ino:
        return None
    return (int(st.st_dev), int(st.st_ino))


def file_identity(path: str | Path) -> FileIdentity | None:
    """The canonical identity of the existing file at ``path`` (#346, ADR-0112).

    Identity is ``(st_dev, st_ino)``, so every hard-link spelling of one file has
    the same identity, in every process. This is the one place Tether builds that
    pair: the lock lifecycle, the guarded publish, and the GUI writer registry all
    call it. Symbolic links are followed. Returns ``None`` when ``path`` does not
    exist or cannot be read, and when the filesystem reports no inode number
    (``st_ino == 0``), because such a filesystem cannot prove that two names are
    one file.
    """
    try:
        return _stat_identity(os.stat(path))
    except OSError:
        return None


@dataclass(frozen=True)
class LockIdentity:
    """The writer identity that owns (or contends for) a lock: ``(host, user, pid)``.

    Ownership is the **full** ``(host, user, pid)`` identity (this dataclass's value
    equality). A single live process is one owner; a different machine, process, or
    login is a foreign writer refused until it steals (PRD §5.4). Comparing ``user``
    too is deliberate — it keeps the guard safe against PID reuse by a *different*
    login (a recycled PID is never silently granted write access).
    """

    host: str
    user: str
    pid: int


@dataclass(frozen=True)
class LockInfo:
    """A parsed ``<file>.lock`` record (PRD §5.1: host/user/PID/timestamp + nonce)."""

    host: str
    user: str
    pid: int
    #: Offset-aware ISO-8601 acquisition instant (UTC).
    timestamp: str
    #: Per-acquisition token proving ownership for release across PID reuse.
    nonce: str

    @property
    def identity(self) -> LockIdentity:
        """The ``(host, user, pid)`` writer identity of this lock."""
        return LockIdentity(self.host, self.user, self.pid)

    def acquired_at(self) -> datetime:
        """Parse [`timestamp`][] into an offset-aware `datetime`."""
        parsed = datetime.fromisoformat(self.timestamp)
        if parsed.tzinfo is None:  # defensive: we only ever write offset-aware stamps
            parsed = parsed.replace(tzinfo=UTC)
        return parsed

    def age_seconds(self, *, now: datetime | None = None) -> float:
        """Wall-clock age of the lock in seconds (may be negative under clock skew)."""
        ref = now if now is not None else _utc_now()
        return (ref - self.acquired_at()).total_seconds()

    def is_stale(
        self, *, timeout_s: float = DEFAULT_STALENESS_TIMEOUT_S, now: datetime | None = None
    ) -> bool:
        """Whether the lock is older than ``timeout_s`` (the §5.4 liveness judgment)."""
        return self.age_seconds(now=now) > timeout_s

    def to_dict(self) -> dict[str, object]:
        """A JSON-serializable mapping of the record."""
        return {
            "host": self.host,
            "user": self.user,
            "pid": self.pid,
            "timestamp": self.timestamp,
            "nonce": self.nonce,
        }

    @classmethod
    def from_dict(cls, data: dict[str, object]) -> LockInfo:
        """Reconstruct from a parsed JSON mapping.

        Raises `KeyError` on a missing field, ``TypeError`` on an ill-typed
        one, and ``ValueError`` on an unparseable ``timestamp`` — callers map all of
        these to [`CorruptLockError`][], so a malformed record is treated as a
        corrupt lock up front rather than escaping as a valid-looking foreign lock or
        crashing a later staleness check. Fields are **type-checked**, not coerced:
        ``str(None)`` / ``str([...])`` would otherwise smuggle a ``null`` or array
        into a valid-looking string.
        """
        host, user, timestamp, nonce = (
            data["host"],
            data["user"],
            data["timestamp"],
            data["nonce"],
        )
        pid = data["pid"]
        if not all(isinstance(v, str) for v in (host, user, timestamp, nonce)):
            raise TypeError("lock fields host/user/timestamp/nonce must be strings")
        # bool is an int subclass but is not a valid PID.
        if not isinstance(pid, int) or isinstance(pid, bool):
            raise TypeError("lock field pid must be an integer")
        info = cls(
            host=host,  # type: ignore[arg-type]
            user=user,  # type: ignore[arg-type]
            pid=pid,
            timestamp=timestamp,  # type: ignore[arg-type]
            nonce=nonce,  # type: ignore[arg-type]
        )
        info.acquired_at()  # validate the timestamp is offset-parseable now, not later
        return info


@dataclass(frozen=True)
class ProcessReservation:
    """Opaque ownership token for one in-process destination critical section."""

    path_key: str
    nonce: str
    owner_pid: int
    owner_thread: int


# --- helpers -----------------------------------------------------------------


def _utc_now() -> datetime:
    """Offset-aware current UTC instant."""
    return datetime.now(UTC)


def _decode(value: object) -> str:
    """Decode an h5py variable-length string field (``bytes`` or ``str``)."""
    if isinstance(value, bytes):
        return value.decode("utf-8")
    return str(value)


def local_identity() -> LockIdentity:
    """The identity of the current process: ``(hostname, login, pid)``.

    Best-effort for host/user (falls back to ``"unknown"``), so a lock can always
    be written even on a stripped-down environment.
    """
    try:
        host = socket.gethostname() or "unknown"
    except Exception:  # pragma: no cover - env without a resolvable hostname
        host = "unknown"
    try:
        user = getpass.getuser() or "unknown"
    except Exception:  # pragma: no cover - env without a resolvable login
        user = "unknown"
    return LockIdentity(host=host, user=user, pid=os.getpid())


def lock_path(project_path: str | Path) -> Path:
    """The sidecar ``<file>.lock`` path for a project (``exp.tether`` -> ``exp.tether.lock``)."""
    p = Path(project_path)
    return p.with_name(p.name + LOCK_SUFFIX)


def _new_info(identity: LockIdentity, *, now: datetime | None = None) -> LockInfo:
    """Build a fresh lock record for ``identity`` stamped at ``now`` (default: now)."""
    ts = (now if now is not None else _utc_now()).isoformat()
    return LockInfo(
        host=identity.host, user=identity.user, pid=identity.pid, timestamp=ts, nonce=uuid4().hex
    )


def _atomic_write(lp: Path, info: LockInfo) -> None:
    """Write the lock JSON via a temp file + atomic ``os.replace`` (crash/torn-write safe)."""
    _atomic_write_json(lp, info.to_dict(), tag=info.nonce)


def _is_sharing_refusal(exc: OSError) -> bool:
    """Whether ``exc`` is Windows refusing a file that another handle has open."""
    return _RETRY_SHARING_REFUSALS and (
        isinstance(exc, PermissionError)
        or getattr(exc, "winerror", None) in _WINDOWS_SHARING_WINERRORS
    )


def _replace_with_retry(
    source: str | Path,
    destination: str | Path,
    *,
    deadline: float,
    check: Callable[[], None] | None = None,
) -> None:
    """Run ``check`` and ``os.replace``, again while Windows refuses the replace (#2370).

    ``check`` runs directly before each try, and an exception from it ends the tries. The
    first try is always made. No further one starts after ``deadline`` (a
    ``time.monotonic`` value), also when ``check`` itself took that long, and the last
    refusal is then raised. Any other error, and any error on macOS or Linux, is raised at
    the first try.
    """
    refusal: OSError | None = None
    while True:
        if check is not None:
            check()
        if refusal is not None and time.monotonic() > deadline:
            raise refusal
        try:
            os.replace(source, destination)
            return
        except OSError as exc:
            if not _is_sharing_refusal(exc) or time.monotonic() >= deadline:
                raise
            refusal = exc
        time.sleep(_ATOMIC_REPLACE_RETRY_INTERVAL_S)


def _atomic_write_json(lp: Path, data: dict[str, object], *, tag: str) -> None:
    """Write ``data`` as JSON to ``lp`` via a temp file and an atomic ``os.replace``."""
    tmp = lp.with_name(f"{lp.name}.tmp-{tag}")
    deadline = time.monotonic() + _ATOMIC_REPLACE_TIMEOUT_S
    try:
        tmp.write_text(json.dumps(data, indent=2), encoding="utf-8")
        _replace_with_retry(tmp, lp, deadline=deadline)
    finally:
        with suppress(FileNotFoundError):
            tmp.unlink()


def _guard_path(lp: Path) -> Path:
    """Return the stable advisory file for this exact lock-sidecar spelling."""
    return lp.with_name(lp.name + _GUARD_SUFFIX)


def _guard_registry_before_fork() -> None:
    """Prevent fork from landing between guard descriptor open/register or close."""
    _GUARD_REGISTRY_LOCK.acquire()


def _guard_registry_after_fork_parent() -> None:
    """Release the descriptor registry in the parent after ``fork()``."""
    _GUARD_REGISTRY_LOCK.release()


def _guard_registry_after_fork_child() -> None:
    """Close every inherited guard descriptor and reset the child registry mutex."""
    global _GUARD_REGISTRY_LOCK

    for fd in tuple(_ACTIVE_GUARD_FDS):
        with suppress(OSError):
            os.close(fd)
    _ACTIVE_GUARD_FDS.clear()
    # The pre-fork mutex is inherited locked by a thread that no longer exists in
    # the child. Replace it rather than attempting to release that inherited state.
    _GUARD_REGISTRY_LOCK = Lock()


def _ensure_windows_guard_byte(fd: int, gp: Path, *, deadline: float) -> None:
    """Create the byte-range-lock target despite a concurrent first opener.

    A peer may observe the zero-length guard just before another process writes
    and locks byte zero. Its own stale first-use write then receives a Windows
    sharing violation. Retry the size check/write within the same bounded guard
    deadline; once the winner's byte is visible, ordinary lock acquisition below
    serializes the contenders.
    """
    while True:
        try:
            if os.fstat(fd).st_size >= 1:
                return
            os.lseek(fd, 0, os.SEEK_SET)
            if os.write(fd, b"\0") != 1:  # pragma: no cover - defensive short write
                raise OSError("short write while initializing lock lifecycle guard")
            os.fsync(fd)
            return
        except OSError as exc:
            if time.monotonic() >= deadline:
                raise TimeoutError(f"timed out initializing lock lifecycle guard: {gp}") from exc
            time.sleep(_GUARD_RETRY_INTERVAL_S)


def _share_guard_with_directory_writers(fd: int, gp: Path) -> None:
    """Give the guard read/write for each class that can write its directory (#257).

    Anyone who can write the project directory can already create, replace, or
    remove the lock sidecar, so the guard grants them nothing new; without it, a
    guard created ``0644`` under ``umask 022`` admits only its first creator to
    ``O_RDWR``. Bits are only added, never removed, and only the guard's owner can
    change them, so the repair of a guard an earlier release created is attempted
    the next time its owner runs a lifecycle operation. Where the directory is
    group-writable, the guard also takes the directory's group: without a setgid
    directory Linux gives a new file its creator's primary group, which need not
    be the group that shares the project.

    Nothing is changed unless the descriptor is an empty regular file with one
    link that the guard path itself names. An entry another directory writer
    planted — a hard link to a file the caller owns elsewhere, or such a file
    renamed onto the guard path — is left alone whenever it holds any data: a
    POSIX guard never holds data, so sharing the guard can never disclose the
    contents of an unrelated file. Best effort: a filesystem that refuses
    ``fchmod`` still has the read-only fallback in `_open_guard`.
    """
    try:
        current = os.fstat(fd)
        if current.st_uid != os.geteuid():
            return
        if not stat.S_ISREG(current.st_mode) or current.st_nlink != 1:
            return
        if current.st_size != 0:
            return
        identity = _stat_identity(current)
        if identity is None or _stat_identity(os.lstat(gp)) != identity:
            return
        directory = os.stat(gp.parent)
        wanted = 0
        if directory.st_mode & stat.S_IWGRP:
            wanted |= stat.S_IRGRP | stat.S_IWGRP
            if current.st_gid != directory.st_gid:
                with suppress(OSError):
                    os.fchown(fd, -1, directory.st_gid)
        if directory.st_mode & stat.S_IWOTH:
            wanted |= stat.S_IROTH | stat.S_IWOTH
        mode = stat.S_IMODE(current.st_mode)
        if mode & wanted != wanted:
            os.fchmod(fd, mode | wanted)
    except OSError:
        return


def _open_guard(gp: Path) -> tuple[int, bool]:
    """Open (creating if needed) the lifecycle guard; return ``(fd, read_only)``.

    The guard is never opened through a symbolic link (``O_NOFOLLOW``): a symlink
    a directory writer planted at the guard path fails the operation closed
    rather than locking, or changing the permissions of, the file it points to.

    On POSIX a guard another user created without group write (an earlier release,
    or a strict site umask) is opened read-only instead of failing: ``flock()``
    takes an exclusive lock regardless of the descriptor's access mode, so a
    second user can still serialize with the owner and run an explicit steal.

    On POSIX both opens are non-blocking and the result must be a regular file. A
    FIFO a directory writer planted at the guard path would otherwise block a
    read-only open indefinitely while the process-wide guard registry lock is
    held; any non-regular guard fails the operation closed instead.
    """
    no_follow = getattr(os, "O_NOFOLLOW", 0)
    posix_flags = 0 if os.name == "nt" else no_follow | getattr(os, "O_NONBLOCK", 0)
    read_only = False
    try:
        fd = os.open(gp, os.O_CREAT | os.O_RDWR | posix_flags, 0o666)
    except PermissionError as exc:
        if os.name == "nt":
            raise
        try:
            fd = os.open(gp, os.O_RDONLY | posix_flags)
        except OSError:
            raise exc from None
        read_only = True
    if os.name == "nt":
        return fd, False
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise OSError(errno.EINVAL, "lock lifecycle guard is not a regular file", str(gp))
    except BaseException:
        os.close(fd)
        raise
    if not read_only:
        _share_guard_with_directory_writers(fd, gp)
    return fd, read_only


_register_at_fork = getattr(os, "register_at_fork", None)
if _register_at_fork is not None:  # pragma: no branch - platform capability
    _register_at_fork(
        before=_guard_registry_before_fork,
        after_in_parent=_guard_registry_after_fork_parent,
        after_in_child=_guard_registry_after_fork_child,
    )


@contextmanager
def _lifecycle_guard(lp: Path) -> Iterator[None]:
    """Serialize same-path sidecar mutations across processes with a stable OS lock.

    The descriptor exists only for this operation; no process-local mutex is
    retained. Acquisition is non-blocking with a bounded retry so an inherited or
    misbehaving holder fails closed instead of deadlocking. The guard inode is
    persistent: Tether never unlinks or path-replaces it. A distinct hard-link
    spelling has a distinct sidecar and guard; callers requiring cross-process
    coordination must use the same canonical lock-sidecar path.
    """
    gp = _guard_path(lp)
    with _GUARD_REGISTRY_LOCK:
        fd, read_only = _open_guard(gp)
        try:
            os.set_inheritable(fd, False)
            _ACTIVE_GUARD_FDS.add(fd)
        except BaseException:
            os.close(fd)
            raise
    acquired = False
    deadline = time.monotonic() + _GUARD_ACQUIRE_TIMEOUT_S
    try:
        if os.name == "nt":
            import msvcrt

            # msvcrt.locking requires a real byte range. Multiple first openers
            # can retain a stale zero-size observation after a peer writes and locks
            # byte zero, so initialization shares this operation's bounded retry.
            _ensure_windows_guard_byte(fd, gp, deadline=deadline)
            while True:
                os.lseek(fd, 0, os.SEEK_SET)
                try:
                    msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
                    acquired = True
                    break
                except OSError as exc:
                    if time.monotonic() >= deadline:
                        raise TimeoutError(
                            f"timed out acquiring lock lifecycle guard: {gp}"
                        ) from exc
                    time.sleep(_GUARD_RETRY_INTERVAL_S)
        else:
            import fcntl

            while True:
                try:
                    fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    acquired = True
                    break
                except OSError as exc:
                    if read_only and exc.errno == errno.EBADF:
                        # Some network filesystems emulate flock() with byte-range
                        # locks, which need a writable descriptor.
                        raise PermissionError(
                            errno.EACCES,
                            "lock lifecycle guard is not writable by this user and this "
                            "filesystem cannot lock it read-only; ask its owner to give "
                            "it the project directory's group and make it group-writable "
                            "(chgrp <group> and chmod g+rw); its owner running Tether "
                            "on the project once attempts both",
                            str(gp),
                        ) from exc
                    if exc.errno not in {errno.EACCES, errno.EAGAIN}:
                        raise
                    if time.monotonic() >= deadline:
                        raise TimeoutError(
                            f"timed out acquiring lock lifecycle guard: {gp}"
                        ) from exc
                    time.sleep(_GUARD_RETRY_INTERVAL_S)
        yield
    finally:
        with _GUARD_REGISTRY_LOCK:
            try:
                if acquired and fd in _ACTIVE_GUARD_FDS:
                    if os.name == "nt":
                        import msvcrt

                        os.lseek(fd, 0, os.SEEK_SET)
                        msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)
                    else:
                        import fcntl

                        fcntl.flock(fd, fcntl.LOCK_UN)
            finally:
                if fd in _ACTIVE_GUARD_FDS:
                    _ACTIVE_GUARD_FDS.remove(fd)
                    os.close(fd)


def _publish_refresh(lp: Path, info: LockInfo) -> None:
    """Atomically publish a refresh while the caller holds ``_lifecycle_guard``."""
    _atomic_write(lp, info)


def _exclusive_create(lp: Path, info: LockInfo) -> bool:
    """Atomically claim an *unlocked* path via ``O_CREAT | O_EXCL``.

    Returns ``True`` if we created the lock (won the claim), ``False`` if the file
    already existed (a concurrent local writer beat us). ``O_EXCL`` closes the
    first-writer TOCTOU on a single host, where two Tether processes could otherwise
    both observe the path unlocked and both write. Cross-machine on an
    eventually-consistent share this is not atomic — that is exactly why liveness is
    judged by the wall-clock staleness timeout, not by racing the file (PRD §5.4).
    """
    try:
        fd = os.open(lp, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o644)
    except FileExistsError:
        return False
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(json.dumps(info.to_dict(), indent=2))
    except BaseException:
        # The caller still holds the lifecycle guard, so the failed claim is ours.
        lp.unlink(missing_ok=True)
        raise
    return True


def _read_tolerant(lp: Path) -> tuple[LockInfo | None, bool]:
    """Read a lock file, returning ``(info | None, corrupt)`` without raising.

    ``(None, False)`` — no lock present; ``(info, False)`` — a valid record;
    ``(None, True)`` — present but unparseable.
    """
    try:
        text = lp.read_text(encoding="utf-8")
    except FileNotFoundError:
        return None, False
    except (OSError, UnicodeDecodeError):  # unreadable, or bytes that are not text
        return None, True
    try:
        return LockInfo.from_dict(json.loads(text)), False
    except (ValueError, TypeError, KeyError):
        return None, True


def _read_settled(
    lp: Path, *, attempts: int = 5, delay: float = 0.01
) -> tuple[LockInfo | None, bool]:
    """`_read_tolerant`, but retry a *corrupt* read a few times first.

    Used only right after losing an `_exclusive_create` race: the winner has
    created the file but may not have finished writing its JSON, so a single read
    could see a transient partial file and misclassify it as corrupt. A genuinely
    corrupt lock simply fails every attempt and is reported corrupt as before.
    """
    info, corrupt = _read_tolerant(lp)
    for _ in range(attempts - 1):
        if not corrupt:
            break
        time.sleep(delay)
        info, corrupt = _read_tolerant(lp)
    return info, corrupt


def _reservation_key(project_path: str | Path) -> str:
    """Stable normalized absolute key for the destination's lexical sidecar path."""
    return os.path.normcase(os.path.abspath(os.fspath(lock_path(project_path))))


def _context_reservations() -> dict[str, ProcessReservation]:
    reservations = getattr(_PROCESS_RESERVATIONS_CONTEXT, "reservations", None)
    if reservations is None:
        reservations = {}
        _PROCESS_RESERVATIONS_CONTEXT.reservations = reservations
    return reservations


def _checkout_reservation_state(key: str) -> _ProcessReservationState:
    _ensure_process_reservations_current()
    with _PROCESS_RESERVATIONS_GUARD:
        state = _PROCESS_RESERVATIONS.get(key)
        if state is None:
            state = _ProcessReservationState()
            _PROCESS_RESERVATIONS[key] = state
        state.users += 1
        return state


def _return_reservation_state(key: str, state: _ProcessReservationState) -> None:
    with _PROCESS_RESERVATIONS_GUARD:
        state.users -= 1
        if state.users == 0 and not state.tokens and _PROCESS_RESERVATIONS.get(key) is state:
            del _PROCESS_RESERVATIONS[key]


def _reservation_locked_error(project_path: str | Path) -> LockedError:
    lp = lock_path(project_path)
    owner, corrupt = _read_tolerant(lp)
    return LockedError(owner, corrupt=corrupt, path=lp)


def acquire_process_reservation(project_path: str | Path) -> ProcessReservation:
    """Fail-fast claim of one normalized destination inside this Python process.

    The returned token is also installed as this thread's active execution context,
    allowing owning-path canonical writers to re-enter [`assert_writable`][].
    Recursive reservation claims remain untransferred and are refused.
    """
    key = _reservation_key(project_path)
    state = _checkout_reservation_state(key)
    acquired = False
    token: ProcessReservation | None = None
    try:
        with _PROCESS_RESERVATIONS_GUARD:
            already_reserved = bool(state.tokens)
        if already_reserved or not state.gate.acquire(blocking=False):
            raise _reservation_locked_error(project_path)
        acquired = True
        token = ProcessReservation(
            path_key=key,
            nonce=uuid4().hex,
            owner_pid=os.getpid(),
            owner_thread=threading.get_ident(),
        )
        with _PROCESS_RESERVATIONS_GUARD:
            state.tokens.add(token.nonce)
        contexts = _context_reservations()
        if key in contexts:
            raise LockError(f"process reservation context already active for {project_path}")
        contexts[key] = token
        return token
    except Exception:
        if acquired:
            with _PROCESS_RESERVATIONS_GUARD:
                if token is not None:
                    state.tokens.discard(token.nonce)
            state.gate.release()
        _return_reservation_state(key, state)
        raise


def assert_process_reservation(
    project_path: str | Path,
    reservation: ProcessReservation,
) -> None:
    """Verify that ``reservation`` still owns this process-local destination."""
    _ensure_process_reservations_current()
    key = _reservation_key(project_path)
    with _PROCESS_RESERVATIONS_GUARD:
        state = _PROCESS_RESERVATIONS.get(key)
        valid = (
            reservation.path_key == key
            and reservation.owner_pid == os.getpid()
            and reservation.owner_thread == threading.get_ident()
            and state is not None
            and reservation.nonce in state.tokens
        )
    if not valid:
        raise LockError(f"process reservation ownership changed for {project_path}")


def release_process_reservation(
    project_path: str | Path,
    reservation: ProcessReservation,
) -> None:
    """Release an owning reservation token; never release another context's gate."""
    _ensure_process_reservations_current()
    key = _reservation_key(project_path)
    if reservation.owner_pid != os.getpid() or reservation.owner_thread != threading.get_ident():
        raise LockError(f"process reservation belongs to another execution context: {project_path}")
    with _PROCESS_RESERVATIONS_GUARD:
        state = _PROCESS_RESERVATIONS.get(key)
        if reservation.path_key != key or state is None or reservation.nonce not in state.tokens:
            raise LockError(f"process reservation ownership changed for {project_path}")
        state.tokens.remove(reservation.nonce)
        contexts = _context_reservations()
        if contexts.get(key) != reservation:
            state.tokens.add(reservation.nonce)
            raise LockError(f"process reservation context changed for {project_path}")
        del contexts[key]
        state.gate.release()
    _return_reservation_state(key, state)


@contextmanager
def _process_local_access(
    project_path: str | Path,
    *,
    reservation: ProcessReservation | None = None,
    allow_context: bool = False,
    checking: bool = False,
) -> Iterator[None]:
    """Serialize ordinary access or recognize an explicitly transferred owner.

    ``checking`` marks an access that only reads the lock and waits for nothing. Only a check
    waits, and only for the check of another thread. A check does not wait for a claim, because
    a claim can wait for the lifecycle guard that the checking thread holds, as in
    [`holding`][], and not for a reservation, because that can last for a whole run. A claim
    waits for nothing: when the other thread goes on, it relies on the lock that this claim
    would replace.
    """
    key = _reservation_key(project_path)
    state = _checkout_reservation_state(key)
    gate_acquired = False
    try:
        candidate = reservation
        if candidate is None and allow_context:
            candidate = _context_reservations().get(key)
        with _PROCESS_RESERVATIONS_GUARD:
            token_active = (
                candidate is not None
                and candidate.path_key == key
                and candidate.owner_pid == os.getpid()
                and candidate.owner_thread == threading.get_ident()
                and candidate.nonce in state.tokens
            )
            reserved = bool(state.tokens)
        if reservation is not None and not token_active:
            raise _reservation_locked_error(project_path)
        if reserved and not token_active:
            raise _reservation_locked_error(project_path)
        if not token_active:
            deadline = time.monotonic() + _GATE_ACQUIRE_TIMEOUT_S
            gate_acquired = state.gate.acquire(blocking=False)
            while not gate_acquired:
                refused = not checking or state.claiming or state.tokens
                if refused or time.monotonic() >= deadline:
                    raise _reservation_locked_error(project_path)
                gate_acquired = state.gate.acquire(timeout=_GATE_RETRY_INTERVAL_S)
            state.claiming = not checking
        yield
    finally:
        if gate_acquired:
            state.claiming = False
            state.gate.release()
        _return_reservation_state(key, state)


# --- hard-link aliases: the per-user identity lock (#249, ADR-0112) -----------

#: Directory-wide lifecycle guard for the identity locks; one per user lock dir.
_IDENTITY_GUARD_NAME = "identity.lock"
_IDENTITY_SUFFIX = ".identity.json"


def user_lock_dir() -> Path:
    r"""The per-user directory that holds the identity locks (ADR-0112).

    ``%LOCALAPPDATA%\tether\locks`` on Windows; elsewhere
    ``$XDG_STATE_HOME/tether/locks`` when ``XDG_STATE_HOME`` is set, else
    ``~/Library/Caches/tether/locks`` on macOS and ``~/.local/state/tether/locks``
    on other systems.
    """
    if os.name == "nt":
        base = os.environ.get("LOCALAPPDATA") or os.path.join(Path.home(), "AppData", "Local")
        return Path(base) / "tether" / "locks"
    state = os.environ.get("XDG_STATE_HOME")
    if state:
        return Path(state) / "tether" / "locks"
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Caches" / "tether" / "locks"
    return Path.home() / ".local" / "state" / "tether" / "locks"


@dataclass(frozen=True)
class _IdentityRecord:
    """Which project spelling's ``<file>.lock`` owns one file identity, and its nonce.

    ``also`` lists other spellings whose ``<file>.lock`` a steal through an alias
    took over with the same nonce, so release and refresh reach them too.
    """

    project: str
    info: LockInfo
    also: tuple[str, ...] = ()

    def to_dict(self) -> dict[str, object]:
        data = self.info.to_dict()
        data["project"] = self.project
        data["also"] = list(self.also)
        return data

    @classmethod
    def from_dict(cls, data: dict[str, object]) -> _IdentityRecord:
        project, also = data["project"], data.get("also", [])
        if not isinstance(project, str) or not isinstance(also, list):
            raise TypeError("identity lock fields project/also are ill-typed")
        if not all(isinstance(p, str) for p in also):
            raise TypeError("identity lock field also must list strings")
        fields = {k: v for k, v in data.items() if k not in ("project", "also")}
        return cls(project=project, info=LockInfo.from_dict(fields), also=tuple(also))


def _identity_record_path(identity: FileIdentity) -> Path:
    digest = hashlib.sha256(f"{identity[0]}:{identity[1]}".encode()).hexdigest()
    return user_lock_dir() / f"{digest}{_IDENTITY_SUFFIX}"


def _read_identity_record(rp: Path) -> _IdentityRecord | None:
    """Read an identity record; a missing or unparseable one reads as ``None``."""
    try:
        return _IdentityRecord.from_dict(json.loads(rp.read_text(encoding="utf-8")))
    except (OSError, ValueError, TypeError, KeyError, AttributeError):
        return None


def _same_spelling(a: str | Path, b: str | Path) -> bool:
    return _reservation_key(a) == _reservation_key(b)


def _identity_record_is_live(record: _IdentityRecord) -> bool:
    """The recorded spelling's ``<file>.lock`` still carries the record's nonce.

    A corrupt ``<file>.lock`` counts as live, because its owner is unknown.
    """
    current, corrupt = _read_tolerant(lock_path(record.project))
    return corrupt or (current is not None and current.nonce == record.info.nonce)


def _identity_locked_error(
    record: _IdentityRecord, *, timeout_s: float, now: datetime | None
) -> LockedError:
    """The [`LockedError`][] for a file another spelling holds, from that spelling's lock."""
    holder_lp = lock_path(record.project)
    current, corrupt = _read_tolerant(holder_lp)
    if corrupt or current is None:
        return LockedError(None, corrupt=corrupt, path=holder_lp)
    stale = current.is_stale(timeout_s=timeout_s, now=now)
    return LockedError(current, stale=stale, path=holder_lp)


def _take_over_spellings(
    record: _IdentityRecord, info: LockInfo, *, replace_corrupt: bool
) -> tuple[str, ...]:
    """Write ``info`` into every ``<file>.lock`` that carries the record's nonce.

    A corrupt ``<file>.lock`` names no owner, so only a steal or a recovery replaces it
    (``replace_corrupt=True``). An ordinary renewal leaves it, and its name, alone.
    """
    taken = []
    for spelling in (record.project, *record.also):
        lp = lock_path(spelling)
        with _lifecycle_guard(lp):
            current, corrupt = _read_tolerant(lp)
            ours = current is not None and current.nonce == record.info.nonce
            if ours or (corrupt and replace_corrupt):
                _atomic_write(lp, info)
                taken.append(spelling)
    return tuple(taken)


def _release_spellings(spellings: Iterable[str], nonce: str) -> None:
    """Remove each ``<file>.lock`` that still carries ``nonce``."""
    for spelling in spellings:
        lp = lock_path(spelling)
        with _lifecycle_guard(lp):
            current, corrupt = _read_tolerant(lp)
            if not corrupt and current is not None and current.nonce == nonce:
                lp.unlink(missing_ok=True)


def _blocking_identity_record(project_path: str | Path) -> _IdentityRecord | None:
    """The live identity record that another spelling of this file holds, if any."""
    identity = file_identity(project_path)
    if identity is None:
        return None
    record = _read_identity_record(_identity_record_path(identity))
    if record is None or _same_spelling(record.project, project_path):
        return None
    return record if _identity_record_is_live(record) else None


class _FileReplacedError(Exception):
    """The file a claim resolved was replaced while the claim waited for its guard (#1722)."""


def _check_not_replaced(project_path: str | Path, rp: Path | None) -> None:
    """Raise `_FileReplacedError` unless ``project_path`` still names the file of ``rp``.

    A claim resolves the file's identity when it takes the identity guard, before it
    waits for the ``<file>.lock`` guard. A guarded publish replaces the file while it
    holds that guard ([`holding`][]), so a claim that waited there would record the
    old inode, and the new one could be claimed through a hard link. The caller holds
    the ``<file>.lock`` guard, so no guarded publish can replace the file after this.
    """
    identity = file_identity(project_path)
    if (None if identity is None else _identity_record_path(identity)) != rp:
        raise _FileReplacedError(os.fspath(project_path))


#: How many times a claim starts again because the file was replaced while it waited.
_REPLACED_CLAIM_ATTEMPTS = 5


@contextmanager
def _identity_guard(project_path: str | Path, *, claim: bool) -> Iterator[Path | None]:
    """Hold the per-user identity guard; yield this file's record path, or ``None``.

    ``None`` means the file has no usable identity (it does not exist yet, or its
    filesystem reports no inode number), so only ``<file>.lock`` protects it; cleanup
    still holds the guard then, so it can reap records. The guard is taken before
    any ``<file>.lock`` guard, always in that order. A claim fails closed with
    `OSError` when the per-user directory cannot be made; cleanup
    (``claim=False``) then goes on with ``<file>.lock`` alone.
    """
    identity = file_identity(project_path)
    if identity is None and claim:
        yield None
        return
    directory = user_lock_dir()
    try:
        if claim:
            directory.mkdir(parents=True, exist_ok=True, mode=0o700)
        elif not directory.is_dir():
            yield None
            return
    except OSError as exc:
        raise OSError(
            exc.errno, f"cannot create the per-user lock directory: {exc.strerror}", str(directory)
        ) from exc
    with _lifecycle_guard(directory / _IDENTITY_GUARD_NAME):
        yield None if identity is None else _identity_record_path(identity)


def _write_identity_record(rp: Path, record: _IdentityRecord) -> None:
    _atomic_write_json(rp, record.to_dict(), tag=record.info.nonce)


def _records_with_nonce(nonce: str) -> list[_IdentityRecord]:
    """Every identity record that carries ``nonce``; the caller holds the identity guard."""
    found: list[_IdentityRecord] = []
    with suppress(OSError):
        for rp in user_lock_dir().glob(f"*{_IDENTITY_SUFFIX}"):
            record = _read_identity_record(rp)
            if record is not None and record.info.nonce == nonce:
                found.append(record)
    return found


@contextmanager
def replacement_identity(stage: str | Path, destination: str | Path) -> Iterator[None]:
    """Record ``stage`` as ``destination``'s file across a guarded ``os.replace`` (ADR-0112).

    ``os.replace(stage, destination)`` keeps the stage's inode, so the identity lock
    the destination's writer holds would be left on the old inode, and a hard link
    made to the new file could be claimed. Wrap the replace in this context, after
    the publish guard has passed: on entry the stage's identity is recorded under the
    nonce that ``<destination>.lock`` carries, with every name that nonce holds; on a
    failed replace that record is removed again; on success a record left on the old
    inode is removed when no other name still points there.

    Nothing is recorded when ``destination`` has no ``<file>.lock`` (an unguarded
    publish of a new path), when the stage has no identity, or when the per-user
    directory cannot be made; then only ``<file>.lock`` protects the file, as for
    any file without an identity.
    """
    identity = file_identity(stage)
    directory = user_lock_dir()
    if identity is None:
        yield
        return
    try:
        directory.mkdir(parents=True, exist_ok=True, mode=0o700)
    except OSError:
        yield
        return
    rp = _identity_record_path(identity)
    with _lifecycle_guard(directory / _IDENTITY_GUARD_NAME):
        current, corrupt = _read_tolerant(lock_path(destination))
        if corrupt or current is None:
            held: LockInfo | None = None
        else:
            held = current
            replaced = _records_with_nonce(current.nonce)
            names = (name for record in replaced for name in (record.project, *record.also))
            also = tuple(
                dict.fromkeys(name for name in names if not _same_spelling(name, destination))
            )
            _write_identity_record(
                rp, _IdentityRecord(project=os.path.abspath(destination), info=current, also=also)
            )
    try:
        yield
    except BaseException:
        if held is not None:
            with _lifecycle_guard(directory / _IDENTITY_GUARD_NAME):
                record = _read_identity_record(rp)
                if record is not None and record.info.nonce == held.nonce:
                    rp.unlink(missing_ok=True)
        raise
    if held is None:
        return
    with _lifecycle_guard(directory / _IDENTITY_GUARD_NAME), suppress(OSError):
        # The old inode keeps a record only while another name still points there.
        for old in user_lock_dir().glob(f"*{_IDENTITY_SUFFIX}"):
            if old == rp:
                continue
            record = _read_identity_record(old)
            if (
                record is not None
                and record.info.nonce == held.nonce
                and _same_spelling(record.project, destination)
                and not record.also
            ):
                old.unlink(missing_ok=True)


def _release_identity_records(nonce: str) -> None:
    """Release every record that carries ``nonce``, then reap every dead record.

    Records are found by nonce, not by the file's current identity: a staged publish
    gives the file a new inode, and the record (with any names a steal took over)
    stays under the old one. The caller holds the identity guard.
    """
    with suppress(OSError):
        for rp in user_lock_dir().glob(f"*{_IDENTITY_SUFFIX}"):
            record = _read_identity_record(rp)
            if record is not None and record.info.nonce == nonce:
                _release_spellings(record.also, nonce)
                rp.unlink(missing_ok=True)
            elif record is None or not _identity_record_is_live(record):
                rp.unlink(missing_ok=True)


# --- public lifecycle --------------------------------------------------------


def read_lock(project_path: str | Path) -> LockInfo | None:
    """Read the current lock holder, or ``None`` if unlocked.

    Raises
    ------
    CorruptLockError
        If the ``.lock`` sidecar exists but cannot be parsed, or is not UTF-8 text
        (unknown owner).
    """
    info, corrupt = _read_tolerant(lock_path(project_path))
    if corrupt:
        raise CorruptLockError(f"unparseable lock file: {lock_path(project_path)}")
    if info is None:
        # Unlocked by this name; another hard-link name of the same file may hold it.
        record = _blocking_identity_record(project_path)
        if record is not None:
            holder, holder_corrupt = _read_tolerant(lock_path(record.project))
            if holder_corrupt:
                raise CorruptLockError(f"unparseable lock file: {lock_path(record.project)}")
            return holder
    return info


def assert_writable(
    project_path: str | Path,
    *,
    identity: LockIdentity | None = None,
    timeout_s: float = DEFAULT_STALENESS_TIMEOUT_S,
    process_reservation: ProcessReservation | None = None,
    now: datetime | None = None,
) -> None:
    """Refuse a canonical write if another writer context owns the destination.

    First refuses a reservation held by another local execution context, and a claim that
    another thread makes at this moment. It waits for the check of another thread. Otherwise
    passes when the sidecar is unlocked or ours (a full ``(host, user, pid)`` identity
    match). A foreign lock — live *or* stale — raises [`LockedError`][] (carrying
    ``stale`` so the GUI can offer a steal); a corrupt lock raises too (unknown owner).
    This is the boundary the [`Project`][tether.project.core.Project] writers consult
    before mutating the canonical file.
    """
    with _process_local_access(
        project_path,
        reservation=process_reservation,
        allow_context=True,
        checking=True,
    ):
        identity = identity if identity is not None else local_identity()
        lp = lock_path(project_path)
        info, corrupt = _read_tolerant(lp)
        if corrupt:
            raise LockedError(None, corrupt=True, path=lp)
        if info is not None and info.identity != identity:
            raise LockedError(info, stale=info.is_stale(timeout_s=timeout_s, now=now), path=lp)
        record = _blocking_identity_record(project_path)
        if record is not None and record.info.identity != identity:
            raise _identity_locked_error(record, timeout_s=timeout_s, now=now)


def _acquire_sidecar(
    project_path: str | Path,
    *,
    identity: LockIdentity | None,
    timeout_s: float,
    steal: bool,
    allow_existing_owner: bool,
    now: datetime | None,
) -> LockInfo:
    """Claim the sidecar under the OS lifecycle guard.

    Two independent exclusions compose here, outermost first: [`acquire`][] holds
    the process-local reservation gate, this frame holds the cross-process
    ``_lifecycle_guard`` inode, and `_acquire_without_guard` performs the
    sidecar I/O. Neither guard subsumes the other — the reservation orders writers
    inside one interpreter, the guard orders them across processes.
    """
    info, _prior = _claim(
        project_path,
        identity=identity if identity is not None else local_identity(),
        timeout_s=timeout_s,
        steal=steal,
        allow_existing_owner=allow_existing_owner,
        now=now,
    )
    return info


def _claim(
    project_path: str | Path,
    *,
    identity: LockIdentity,
    timeout_s: float,
    steal: bool,
    allow_existing_owner: bool,
    now: datetime | None,
) -> tuple[LockInfo, LockInfo | None]:
    """Claim ``<file>.lock`` and this file's identity lock; return ``(info, prior)``.

    A live identity record from another spelling of the same file refuses the claim
    unless it is an explicit steal, which then takes over that spelling's lock too
    (ADR-0112). A record from this spelling hands its taken-over names on to the new
    claim, so a renewed claim still releases them. ``prior`` is the ousted owner, for
    [`steal_lock`][].

    A claim that waited for ``<file>.lock`` across a guarded replace starts again, so
    the record names the file the path points to now (#1722); a file replaced on every
    attempt is refused with [`LockedError`][].
    """
    for _attempt in range(_REPLACED_CLAIM_ATTEMPTS):
        with suppress(_FileReplacedError):
            return _claim_once(
                project_path,
                identity=identity,
                timeout_s=timeout_s,
                steal=steal,
                allow_existing_owner=allow_existing_owner,
                now=now,
            )
    raise LockedError(None, path=lock_path(project_path))


def _claim_once(
    project_path: str | Path,
    *,
    identity: LockIdentity,
    timeout_s: float,
    steal: bool,
    allow_existing_owner: bool,
    now: datetime | None,
) -> tuple[LockInfo, LockInfo | None]:
    """One attempt of `_claim`; raises `_FileReplacedError` before any write."""
    lp = lock_path(project_path)
    with _identity_guard(project_path, claim=True) as rp:
        record = _read_identity_record(rp) if rp is not None else None
        blocking = (
            record is not None
            and not _same_spelling(record.project, project_path)
            and _identity_record_is_live(record)
        )
        explicit_steal = steal and allow_existing_owner
        if blocking and not explicit_steal:
            assert record is not None
            raise _identity_locked_error(record, timeout_s=timeout_s, now=now)
        with _lifecycle_guard(lp):
            _check_not_replaced(project_path, rp)
            prior, _corrupt = _read_tolerant(lp)
            info = _acquire_without_guard(
                lp,
                identity=identity,
                timeout_s=timeout_s,
                steal=steal,
                allow_existing_owner=allow_existing_owner,
                now=now,
            )
        # An explicit steal takes over every name the record's owner holds; a
        # claim through the record's own spelling carries those names forward,
        # or the new nonce would leave them locked under the old one. When the
        # file was replaced since (a new inode, so no record here), the names
        # are found by the nonce the replaced ``<file>.lock`` carried.
        sources: list[_IdentityRecord] = []
        if record is not None and (explicit_steal or _same_spelling(record.project, project_path)):
            sources = [record]
        elif prior is not None:
            sources = _records_with_nonce(prior.nonce)
        also: tuple[str, ...] = ()
        taken_over = tuple(
            spelling for source in sources for spelling in (source.project, *source.also)
        )
        try:
            if blocking and prior is None:
                assert record is not None
                prior, _corrupt = _read_tolerant(lock_path(record.project))
            also = tuple(
                dict.fromkeys(
                    spelling
                    for source in sources
                    for spelling in _take_over_spellings(
                        source, info, replace_corrupt=explicit_steal
                    )
                    if not _same_spelling(spelling, project_path)
                )
            )
            if rp is not None:
                _write_identity_record(
                    rp,
                    _IdentityRecord(project=os.path.abspath(project_path), info=info, also=also),
                )
        except BaseException:
            # The caller never gets ``info``, so it could never release this claim.
            _release_sidecar(lp, info)
            _release_spellings(taken_over, info.nonce)
            raise
        return info, prior


def _acquire_without_guard(
    lp: Path,
    *,
    identity: LockIdentity,
    timeout_s: float,
    steal: bool,
    allow_existing_owner: bool,
    now: datetime | None,
) -> LockInfo:
    """Implement [`acquire`][] while its caller holds ``_lifecycle_guard``.

    ``allow_existing_owner=False`` is the strict batch claim: it refuses any
    already-present lock, including this process's own, and takes precedence over
    ``steal``.
    """
    info = _new_info(identity, now=now)
    if steal and allow_existing_owner:
        _atomic_write(lp, info)
        return info

    if not allow_existing_owner:
        for _attempt in range(_STRICT_CLAIM_ATTEMPTS):
            existing, corrupt = _read_tolerant(lp)
            if corrupt:
                raise LockedError(None, corrupt=True, path=lp)
            if existing is not None:
                raise LockedError(
                    existing,
                    stale=existing.is_stale(timeout_s=timeout_s, now=now),
                    path=lp,
                )
            if _exclusive_create(lp, info):
                return info
            existing, corrupt = _read_settled(lp)
            if corrupt:
                raise LockedError(None, corrupt=True, path=lp)
            if existing is not None:
                raise LockedError(
                    existing,
                    stale=existing.is_stale(timeout_s=timeout_s, now=now),
                    path=lp,
                )
            # The writer that won O_EXCL disappeared before its record settled.
            # Retry only through O_EXCL; never fall through to os.replace, because
            # a successor could appear between this observation and replacement.
        raise LockedError(None, path=lp)

    existing, corrupt = _read_tolerant(lp)
    if corrupt:
        raise LockedError(None, corrupt=True, path=lp)
    if existing is None:
        # Atomically claim the unlocked path; if a local writer beats us, fall
        # through to re-evaluate their now-present lock. Settle-read the winner's
        # file so an unfinished write is not misread as a corrupt lock.
        if _exclusive_create(lp, info):
            return info
        existing, corrupt = _read_settled(lp)
        if corrupt:
            raise LockedError(None, corrupt=True, path=lp)
    if existing is not None and existing.identity != identity:
        raise LockedError(
            existing,
            stale=existing.is_stale(timeout_s=timeout_s, now=now),
            path=lp,
        )
    # Unlocked again (raced away) or already ours: (re)write and refresh.
    _atomic_write(lp, info)
    return info


def refresh(
    project_path: str | Path,
    held: LockInfo,
    *,
    now: datetime | None = None,
) -> LockInfo:
    """Refresh one retained session without changing or recreating its nonce.

    Unlike [`acquire`][], this operation never claims an unlocked path and never
    treats a matching process identity as sufficient. The current sidecar must carry
    ``held.nonce``; a vanished, corrupt, or replacement record raises
    [`LockedError`][]. A successful refresh advances only the timestamp, preserving
    the ownership epoch that long-running writers validate before persistence.
    """
    lp = lock_path(project_path)
    with _identity_guard(project_path, claim=False) as rp:
        current = _refresh_sidecar(lp, held, now=now)
        if rp is not None:
            _refresh_identity_record(rp, project_path, current, now=now)
        return current


def _refresh_identity_record(
    rp: Path, project_path: str | Path, current: LockInfo, *, now: datetime | None
) -> None:
    """Advance this file's identity record with a refreshed ``<file>.lock``.

    A record under another live owner means a second writer claimed this file by
    another name while this one was unrecorded (a file that did not exist or was
    replaced at claim time); the refresh then refuses rather than share the file.
    """
    record = _read_identity_record(rp)
    also: tuple[str, ...] = ()
    if record is not None and record.info.nonce == current.nonce:
        also = record.also
        for spelling in also:
            with suppress(LockError):
                _refresh_sidecar(lock_path(spelling), current, now=current.acquired_at())
    elif (
        record is not None
        and not _same_spelling(record.project, project_path)
        and _identity_record_is_live(record)
    ):
        raise _identity_locked_error(record, timeout_s=DEFAULT_STALENESS_TIMEOUT_S, now=now)
    project = record.project if record is not None and record.info.nonce == current.nonce else None
    _write_identity_record(
        rp,
        _IdentityRecord(project=project or os.path.abspath(project_path), info=current, also=also),
    )


def _refresh_sidecar(lp: Path, held: LockInfo, *, now: datetime | None) -> LockInfo:
    """Refresh one ``<file>.lock`` that must carry ``held.nonce``."""
    with _lifecycle_guard(lp):
        current, corrupt = _read_tolerant(lp)
        if corrupt:
            raise LockedError(None, corrupt=True, path=lp)
        if current is None or current.nonce != held.nonce:
            raise LockedError(current, path=lp)
        refreshed = LockInfo(
            host=held.host,
            user=held.user,
            pid=held.pid,
            timestamp=(now if now is not None else _utc_now()).isoformat(),
            nonce=held.nonce,
        )
        # Keep lock-free readers on the established all-old-or-all-new invariant:
        # publish by same-directory atomic replace, but only while every
        # cooperating lifecycle mutation is excluded by the stable OS guard.
        _publish_refresh(lp, refreshed)
        current, corrupt = _read_tolerant(lp)
        if corrupt:
            raise LockedError(None, corrupt=True, path=lp)
        if current is None or current.nonce != held.nonce:
            raise LockedError(current, path=lp)
        return current


def acquire(
    project_path: str | Path,
    *,
    identity: LockIdentity | None = None,
    timeout_s: float = DEFAULT_STALENESS_TIMEOUT_S,
    steal: bool = False,
    allow_existing_owner: bool = True,
    process_reservation: ProcessReservation | None = None,
    now: datetime | None = None,
) -> LockInfo:
    """Acquire the single-writer lock, returning the written [`LockInfo`][].

    With ``steal=False`` (default) a foreign lock — live or stale — raises
    [`LockedError`][] (a stale lock still requires an explicit steal, PRD §5.4);
    an unlocked file, or one already held by this same ``(host, user, pid)``
    identity, is (re)written and refreshed. With ``steal=True`` an existing sidecar
    is overwritten when no process-local reservation blocks access (prefer
    [`steal_lock`][], which also returns the ousted owner so the caller can warn).
    With ``allow_existing_owner=False``, any already-present lock is refused, including
    one with this process's identity; strict mode takes precedence over ``steal=True``
    and never replaces a lock. This mode is for destructive jobs that have not
    received an explicit transfer of another same-process writer's critical section.

    A fresh claim on an unlocked path uses an atomic ``O_CREAT | O_EXCL`` create
    (`_exclusive_create`) so two concurrent local writers cannot both claim it;
    if the race is lost, the winner's lock is re-evaluated as a foreign lock. An active
    process reservation refuses ordinary recursive/competing acquisition;
    ``process_reservation`` is the explicit owning token used by the strict batch path.
    """
    with _process_local_access(project_path, reservation=process_reservation):
        return _acquire_sidecar(
            project_path,
            identity=identity,
            timeout_s=timeout_s,
            steal=steal,
            allow_existing_owner=allow_existing_owner,
            now=now,
        )


def steal_lock(
    project_path: str | Path,
    *,
    identity: LockIdentity | None = None,
    now: datetime | None = None,
) -> tuple[LockInfo, LockInfo | None]:
    """Replace the sidecar lock, returning ``(new_lock, ousted_owner_or_None)``.

    The typed-confirmation UX is a GUI concern (M2 S9 PR-B); this is its headless
    engine. The returned prior owner is what the GUI surfaces to *warn the stealer*
    (PRD §5.4): last-write-wins, and the prior owner's unsaved work is not merged.
    A corrupt prior lock is reported as ``None`` (unknown owner) and overwritten.
    A process-local reservation held by another execution context is never stolen;
    it raises [`LockedError`][] before the sidecar is inspected or replaced.
    """
    with _process_local_access(project_path):
        return _claim(
            project_path,
            identity=identity if identity is not None else local_identity(),
            timeout_s=DEFAULT_STALENESS_TIMEOUT_S,
            steal=True,
            # An explicit steal is precisely the "replace whatever is there" path,
            # so it must not take the strict no-replacement branch.
            allow_existing_owner=True,
            now=now,
        )


# --- recovery of a lock the application cannot acquire (#626) ---------------


class RecoveryAction(StrEnum):
    """What the application may offer for a lock it could not acquire (#626)."""

    #: The holder was a Tether process of this user on this computer, and that
    #: process no longer runs (the crash case). One click takes the lock.
    RECOVER = "recover"
    #: The holder is on another computer, is another user, or is unknown (a corrupt
    #: lock), and the lock is stale by the wall-clock timeout. A typed confirmation
    #: takes the lock; the holder's unsaved work can be lost.
    TAKE_OVER = "take_over"
    #: Nothing may be offered now: the holder runs on this computer, or a foreign
    #: lock is not yet stale ([`LockRecovery.available_at`][] says when it will be).
    NONE = "none"


@dataclass(frozen=True)
class LockRecovery:
    """The recovery verdict for one lock, from [`lock_recovery`][].

    Attributes
    ----------
    action:
        What may be offered now.
    owner:
        The holder's record, or ``None`` for a corrupt lock (unknown owner).
    same_host:
        Whether the holder's host is this computer. Always ``False`` when corrupt.
    holder_running:
        For a same-host holder, whether its recorded process still runs
        (unknown is reported as running). ``None`` when the host differs or the
        lock is corrupt, because a remote process cannot be probed (PRD §5.4).
    available_at:
        For a lock that is not yet stale, the UTC instant at which a takeover
        becomes possible if the holder does not refresh first. ``None`` otherwise,
        and ``None`` for a same-host holder that still runs, because that lock is
        never taken.
    """

    action: RecoveryAction
    owner: LockInfo | None
    same_host: bool
    holder_running: bool | None
    available_at: datetime | None

    @property
    def corrupt(self) -> bool:
        """Whether the lock file could not be parsed (unknown owner)."""
        return self.owner is None


def _pid_alive(pid: int) -> bool:
    """Whether process ``pid`` runs on this computer; unknown is reported as running.

    Used only to judge a lock whose host is this computer (#626). The answer fails
    closed: when the probe itself fails, the process is reported as running so its
    lock is never taken. A reused PID also reads as running, which is the same safe
    side. Windows needs ``OpenProcess`` because ``os.kill`` there terminates the
    target instead of probing it.
    """
    if pid <= 0:
        return True  # 0 and negatives address process groups on POSIX, never one PID
    if sys.platform == "win32":
        return _pid_alive_windows(pid)
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True  # it exists, under another user
    except OverflowError:
        return False  # no process can carry this PID
    except OSError:
        return True
    return True


def _pid_alive_windows(pid: int) -> bool:  # pragma: no cover - exercised on Windows CI
    """``OpenProcess`` + ``GetExitCodeProcess`` probe for [`_pid_alive`][]."""
    import ctypes
    from ctypes import wintypes

    process_query_limited_information = 0x1000
    error_invalid_parameter = 87
    still_active = 259
    if pid > 0xFFFFFFFF:
        return False
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.OpenProcess.restype = wintypes.HANDLE
    kernel32.OpenProcess.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
    kernel32.GetExitCodeProcess.restype = wintypes.BOOL
    kernel32.GetExitCodeProcess.argtypes = (wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD))
    kernel32.CloseHandle.argtypes = (wintypes.HANDLE,)
    handle = kernel32.OpenProcess(process_query_limited_information, False, pid)
    if not handle:
        # No such process -> ERROR_INVALID_PARAMETER; access denied means it exists.
        return ctypes.get_last_error() != error_invalid_parameter
    try:
        code = wintypes.DWORD()
        if not kernel32.GetExitCodeProcess(handle, ctypes.byref(code)):
            return True
        return code.value == still_active
    finally:
        kernel32.CloseHandle(handle)


def _classify_recovery(
    lp: Path,
    info: LockInfo | None,
    corrupt: bool,
    *,
    identity: LockIdentity,
    timeout_s: float,
    now: datetime,
) -> LockRecovery | None:
    """Judge one read of the sidecar; ``None`` when it is absent or ours."""
    if not corrupt and (info is None or info.identity == identity):
        return None
    if info is None:
        # Corrupt: no owner to judge, so the file's own age is the wall clock.
        try:
            written = datetime.fromtimestamp(lp.stat().st_mtime, UTC)
        except OSError:
            written = now
        due = written + timedelta(seconds=timeout_s)
        if now > due:
            return LockRecovery(RecoveryAction.TAKE_OVER, None, False, None, None)
        return LockRecovery(RecoveryAction.NONE, None, False, None, due)
    if info.host == identity.host:
        running = _pid_alive(info.pid)
        if running:
            return LockRecovery(RecoveryAction.NONE, info, True, True, None)
        if info.user == identity.user:
            return LockRecovery(RecoveryAction.RECOVER, info, True, False, None)
        same_host, holder_running = True, False
    else:
        same_host, holder_running = False, None
    if info.is_stale(timeout_s=timeout_s, now=now):
        return LockRecovery(RecoveryAction.TAKE_OVER, info, same_host, holder_running, None)
    due = info.acquired_at() + timedelta(seconds=timeout_s)
    return LockRecovery(RecoveryAction.NONE, info, same_host, holder_running, due)


def lock_recovery(
    project_path: str | Path,
    *,
    identity: LockIdentity | None = None,
    timeout_s: float = DEFAULT_STALENESS_TIMEOUT_S,
    now: datetime | None = None,
) -> LockRecovery | None:
    """What may be offered for a lock this identity does not hold (#626, PRD §7.10).

    Returns ``None`` when the project is unlocked or the lock is already ours.
    Otherwise:

    * **Same computer, same user, recorded process gone** (a crash):
      [`RecoveryAction.RECOVER`][], one click.
    * **Same computer, recorded process running**: [`RecoveryAction.NONE`][], always.
      A lock held by a live process on this computer is never taken.
    * **Another computer, another user, or a corrupt lock**:
      [`RecoveryAction.TAKE_OVER`][] once stale by the wall-clock ``timeout_s``
      (PRD §11.2), else [`RecoveryAction.NONE`][] with the instant it becomes stale.
      A corrupt lock is judged by its file's modification time.

    A process-liveness probe is used only for a holder on this computer; across
    computers liveness stays a wall-clock judgment (PRD §5.4). This function reads
    and never writes; [`recover_lock`][] acts on its verdict.

    When this name has no ``<file>.lock`` but another hard-link name of the same
    file holds it (ADR-0112), the verdict is for that name's lock, whose holder is
    the ``owner``: that is the lock that refuses the open (#1124).
    """
    identity = identity if identity is not None else local_identity()
    lp = lock_path(project_path)
    info, corrupt = _read_tolerant(lp)
    if not corrupt and info is None:
        record = _blocking_identity_record(project_path)
        if record is not None:
            lp = lock_path(record.project)
            info, corrupt = _read_tolerant(lp)
    return _classify_recovery(
        lp,
        info,
        corrupt,
        identity=identity,
        timeout_s=timeout_s,
        now=now if now is not None else _utc_now(),
    )


def recover_lock(
    project_path: str | Path,
    expected: LockRecovery,
    *,
    identity: LockIdentity | None = None,
    timeout_s: float = DEFAULT_STALENESS_TIMEOUT_S,
    now: datetime | None = None,
) -> tuple[LockInfo, LockInfo | None]:
    """Take a lock that [`lock_recovery`][] judged recoverable, returning ``(new, ousted)``.

    ``expected`` is the verdict the user acted on. Under the lifecycle guard the
    sidecar is read and judged again, and the steal happens only when the verdict
    still allows it, names the same action, and the sidecar still holds the same
    record (the same nonce and timestamp, or still corrupt). A holder that refreshed,
    released or was replaced since the user looked therefore raises
    [`LockedError`][] and nothing is written. A process-local reservation held by
    another execution context also raises it. The file's identity record moves to
    the new lock, as for any claim (ADR-0112), so no other name can claim the file
    while the recovered lock is held.

    When another hard-link name of the same file holds it, the lock judged and
    re-checked is that name's, as [`lock_recovery`][] judged it (#1124). The
    takeover then writes the new lock into every name the identity record holds and
    into this one, as a steal through an alias does, so all of them carry the new
    nonce. It raises [`LockedError`][] instead when this name has a lock of its own
    that the record does not account for. Both names' lifecycle guards are held from
    that check to the writes, so a claim of this name by another user cannot land in
    between.

    Each successful call is reported at WARNING on the ``tether.project.lock``
    logger with the ousted holder, the new holder and the action. The durable record
    in the project is the caller's next step, once it has reopened the project
    writable under the returned lock:
    [`Project.record_lock_takeover`][tether.project.core.Project.record_lock_takeover]
    (#1099, ADR-0121). This function never writes the ``.tether`` itself.

    A recovery that waited for ``<file>.lock`` across a guarded replace starts again,
    as a claim does, so the identity record names the file the path points to now
    (#1722); a file replaced on every attempt raises [`LockedError`][].
    """
    if expected.action is RecoveryAction.NONE:
        raise LockedError(expected.owner, corrupt=expected.corrupt, path=lock_path(project_path))
    identity = identity if identity is not None else local_identity()
    for _attempt in range(_REPLACED_CLAIM_ATTEMPTS):
        with suppress(_FileReplacedError):
            return _recover_once(
                project_path, expected, identity=identity, timeout_s=timeout_s, now=now
            )
    raise LockedError(None, path=lock_path(project_path))


def _recover_once(
    project_path: str | Path,
    expected: LockRecovery,
    *,
    identity: LockIdentity,
    timeout_s: float,
    now: datetime | None,
) -> tuple[LockInfo, LockInfo | None]:
    """One attempt of `recover_lock`; raises `_FileReplacedError` before any write."""
    lp = lock_path(project_path)
    # The identity guard comes before the sidecar guard, as in every claim (ADR-0112).
    with (
        _process_local_access(project_path),
        _identity_guard(project_path, claim=True) as rp,
    ):
        record = _read_identity_record(rp) if rp is not None else None
        alias = (
            record is not None
            and not _same_spelling(record.project, project_path)
            and _identity_record_is_live(record)
        )
        judged = lock_path(record.project) if alias and record is not None else lp
        with ExitStack() as guards:
            # Through an alias both sidecar guards are held from the check to the
            # writes: another OS user's claim of this name takes only its own
            # identity guard, so this name's guard is what keeps that claim out.
            # A fixed order means two recoveries cannot wait on each other.
            order = {os.path.normcase(os.path.abspath(path)): path for path in (lp, judged)}
            for key in sorted(order):
                guards.enter_context(_lifecycle_guard(order[key]))
            _check_not_replaced(project_path, rp)
            if alias:
                assert record is not None
                # Judge the holder's lock, unless this name carries a lock of its
                # own outside the record.
                own, own_corrupt = _read_tolerant(lp)
                if own_corrupt or (own is not None and own.nonce != record.info.nonce):
                    raise _identity_locked_error(record, timeout_s=timeout_s, now=now)
            current, corrupt = _read_tolerant(judged)
            verdict = _classify_recovery(
                judged,
                current,
                corrupt,
                identity=identity,
                timeout_s=timeout_s,
                now=now if now is not None else _utc_now(),
            )
            if (
                verdict is None
                or verdict.action is not expected.action
                or verdict.owner != expected.owner
            ):
                stale = current is not None and current.is_stale(timeout_s=timeout_s, now=now)
                raise LockedError(current, stale=stale, corrupt=corrupt, path=judged)
            info = _new_info(identity, now=now)
            _atomic_write(judged, info)
            if alias:
                try:
                    _atomic_write(lp, info)
                except BaseException:
                    _release_sidecar_unguarded(judged, info)
                    raise
        # Carry the file's identity record over to the new nonce, as a claim does,
        # so a hard-link alias cannot claim the file while this lock is held.
        sources: list[_IdentityRecord] = []
        if record is not None and (alias or _same_spelling(record.project, project_path)):
            sources = [record]
        elif current is not None:
            sources = _records_with_nonce(current.nonce)
        taken_over = tuple(
            spelling for source in sources for spelling in (source.project, *source.also)
        )
        try:
            # Through an alias the holder's name and this one were both written
            # above; the record names the holder's name beside the others.
            taken: list[str] = []
            if alias:
                assert record is not None
                taken.append(record.project)
            for source in sources:
                taken.extend(_take_over_spellings(source, info, replace_corrupt=True))
            also = tuple(
                dict.fromkeys(
                    spelling for spelling in taken if not _same_spelling(spelling, project_path)
                )
            )
            if rp is not None:
                _write_identity_record(
                    rp,
                    _IdentityRecord(project=os.path.abspath(project_path), info=info, also=also),
                )
        except BaseException:
            # The caller never gets ``info``, so it could never release this lock.
            _release_sidecar(lp, info)
            _release_spellings(taken_over, info.nonce)
            raise
    ousted = (
        "an unknown holder (corrupt lock)"
        if current is None
        else f"{current.user}@{current.host} (pid {current.pid}, acquired {current.timestamp})"
    )
    _LOG.warning(
        "lock %s on %s: took it from %s for %s@%s (pid %s)",
        expected.action.value,
        project_path,
        ousted,
        info.user,
        info.host,
        info.pid,
    )
    return info, current


def release(project_path: str | Path, info: LockInfo) -> bool:
    """Release a lock we hold; a no-op (returns ``False``) if we no longer own it.

    Only removes the sidecar when the on-disk ``nonce`` still matches ``info`` — so
    a holder never deletes a lock that was stolen from them in the meantime, and a
    double release is harmless. Release remains available during a process reservation:
    it is cleanup, not a canonical write, and can remove only its supplied exact nonce.

    Acquire, explicit steal, retained refresh, and release all hold the same stable
    per-project OS advisory guard. The nonce check and unlink are therefore one
    serialized lifecycle operation and cannot delete a cooperating successor.
    """
    lp = lock_path(project_path)
    with ExitStack() as stack:
        try:
            stack.enter_context(_identity_guard(project_path, claim=False))
        except OSError:
            return _release_sidecar(lp, info)  # cleanup goes on with <file>.lock alone
        released = _release_sidecar(lp, info)
        _release_identity_records(info.nonce)
        return released


def _release_sidecar(lp: Path, info: LockInfo) -> bool:
    with _lifecycle_guard(lp):
        return _release_sidecar_unguarded(lp, info)


def _release_sidecar_unguarded(lp: Path, info: LockInfo) -> bool:
    """Remove ``lp`` when it carries ``info.nonce``; the caller holds its guard."""
    current, corrupt = _read_tolerant(lp)
    if corrupt or current is None or current.nonce != info.nonce:
        return False
    try:
        lp.unlink()
    except FileNotFoundError:  # pragma: no cover - defensive; guard serializes peers
        return False
    return True


@contextmanager
def holding(project_path: str | Path, held: LockInfo) -> Iterator[LockInfo]:
    """Run a block while ``held`` is proven to be the current lock (PRD §5.4; #561).

    Takes the same per-path OS lifecycle guard as [`acquire`][], [`steal_lock`][],
    [`refresh`][] and [`release`][], then checks that the sidecar still carries
    ``held.nonce``. The block runs inside the guard, so no cooperating steal can land
    between that check and the write the block makes: a steal waits for the block to
    end, and a block that starts after a steal is refused. A vanished, corrupt or
    replacement record raises [`LockedError`][] before the block runs.

    Keep the block short. The guard waits for at most a few seconds, so another
    process's lifecycle call that waits longer than that fails with
    ``TimeoutError`` instead of blocking. A single file write fits; a model fit does
    not, and belongs before the block.

    Yields
    ------
    LockInfo
        The current record, which carries ``held.nonce``.
    """
    lp = lock_path(project_path)
    with _lifecycle_guard(lp):
        current, corrupt = _read_tolerant(lp)
        if corrupt:
            raise LockedError(None, corrupt=True, path=lp)
        if current is None or current.nonce != held.nonce:
            raise LockedError(current, path=lp)
        yield current


@contextmanager
def writing(
    project_path: str | Path,
    *,
    identity: LockIdentity | None = None,
    timeout_s: float = DEFAULT_STALENESS_TIMEOUT_S,
    now: datetime | None = None,
) -> Iterator[None]:
    """Run a short canonical write that no cooperating acquire or steal can overtake (#561).

    [`assert_writable`][] only checks: a writer that takes the lock after the check and
    before the write would find the file changed under its lock. This context manager
    takes the per-user identity guard and the path's OS lifecycle guard, in the order
    [`acquire`][] and [`steal_lock`][] take them, makes the same check inside them, and
    runs the block there. An acquire or steal of this file, through this spelling or a
    hard link that this user opens, waits for the block to end, and a block that starts
    after one is refused with [`LockedError`][]. A hard link that *another user* opens is
    not covered, as for [`acquire`][]: that user's identity record lives in their own
    per-user directory (ADR-0112). It holds no lock of its own, so it neither needs nor
    changes ownership: an unlocked file stays unlocked and a writer's own lock stays its
    own.

    The per-user directory is created first if it is missing, as a claim does, so that a
    claim through a hard link that creates it meanwhile still waits for the identity guard.
    If it cannot be created for a file that has an identity, the write fails closed with
    `OSError` before the block runs, as a claim does.

    Keep the block short, as for [`holding`][]: another process's lifecycle call waits
    for the guard for at most a few seconds before it fails with ``TimeoutError``.
    """
    lp = lock_path(project_path)
    with _identity_guard(project_path, claim=True), _lifecycle_guard(lp):
        assert_writable(project_path, identity=identity, timeout_s=timeout_s, now=now)
        yield


@contextmanager
def held_lock(
    project_path: str | Path,
    *,
    identity: LockIdentity | None = None,
    timeout_s: float = DEFAULT_STALENESS_TIMEOUT_S,
    steal: bool = False,
    now: datetime | None = None,
) -> Iterator[LockInfo]:
    """Context manager that acquires the lock on entry and releases it on exit.

    Raises [`LockedError`][] on entry if a process-local reservation blocks
    acquisition, or if a foreign sidecar blocks it and ``steal=False``. A local
    reservation is never overridden by ``steal=True``. Release is nonce-checked,
    so a lock stolen mid-session is not clobbered on exit.
    """
    info = acquire(project_path, identity=identity, timeout_s=timeout_s, steal=steal, now=now)
    try:
        yield info
    finally:
        release(project_path, info)


@contextmanager
def publish_lock(
    project_path: str | Path,
    *,
    identity: LockIdentity | None = None,
) -> Iterator[Callable[[], None]]:
    """Hold ``project_path``'s writer lock for one atomic publish (#346, ADR-0112).

    The claim is strict: any lock already present is refused, including one this
    process holds, because a same-process writer (an open GUI session) has not
    transferred its critical section to this publish. A process-local reservation
    is held for the same span, so no other writer in this interpreter can claim the
    destination either.

    Yields the check to pass as ``publish_guard`` to
    [`extract_movie`][tether.project.extract.extract_movie],
    [`reconstruct_project`][tether.project.reconstruct.reconstruct_project] or
    [`import_analysis_only_project`][tether.project.analysis_import.import_analysis_only_project].
    It raises [`LockError`][] unless the sidecar still carries this claim's nonce,
    so a steal during a long build stops the publish. The lock is released on exit,
    nonce-checked, so a lock stolen in the meantime is never removed.

    Raises
    ------
    LockedError
        If another writer, in this process or any other, holds the destination.
    """
    reservation = acquire_process_reservation(project_path)
    try:
        held = acquire(
            project_path,
            identity=identity,
            allow_existing_owner=False,
            process_reservation=reservation,
        )
        try:

            def guard() -> None:
                assert_process_reservation(project_path, reservation)
                current, corrupt = _read_tolerant(lock_path(project_path))
                if corrupt or current is None or current.nonce != held.nonce:
                    raise LockError(
                        f"{lock_path(project_path)} lock ownership changed before publish"
                    )

            yield guard
        finally:
            release(project_path, held)
    finally:
        release_process_reservation(project_path, reservation)


# --- OneDrive / SharePoint sync-conflict detection (PRD §5.4 detect-and-surface)


def conflict_copies(project_path: str | Path) -> list[Path]:
    """Sibling files that look like sync-conflict duplicates of ``project_path``.

    OneDrive/SharePoint **detect-and-surface** policy (PRD §5.4): rather than
    prevent conflict copies, Tether finds and reports them so the user reconciles.
    Two documented naming conventions are matched in the project's directory:

    * ``<stem>-<COMPUTERNAME><suffix>`` — the modern OneDrive form, where a second
      device that saved a conflicting change appends ``-COMPUTERNAME`` (e.g.
      ``exp.tether`` -> ``exp-DESKTOP-AB12.tether``).
    * ``<stem> (<...>)<suffix>`` — the parenthetical form used for
      ``(conflicted copy ...)`` and numbered ``(1)`` duplicates.

    This is a **heuristic surface**, not a guarantee: a legitimately-named sibling
    (``exp-donoronly.tether``) can match, so the caller/GUI presents the results as
    *candidates* to review. The canonical file and its ``.lock`` sidecar are never
    reported. Returns a sorted, de-duplicated list of existing paths.
    """
    p = Path(project_path)
    parent = p.parent
    stem, suffix = _glob.escape(p.stem), _glob.escape(p.suffix)
    patterns = (f"{stem}-*{suffix}", f"{stem} (*){suffix}")
    matches: set[Path] = set()
    for pattern in patterns:
        for candidate in parent.glob(pattern):
            # Defensive invariant: never report the project itself or its own lock.
            # The separator-bearing patterns above ("-*" / " (*)") structurally
            # cannot match "<stem><suffix>" or the ".lock" sidecar today, so this is
            # a belt-and-braces guard that keeps holding if a future, separatorless
            # pattern is ever added.
            if candidate.name == p.name or candidate.name == lock_path(p).name:
                continue
            if candidate.is_file():
                matches.add(candidate)
    return sorted(matches)


# --- split-file curation (PRD §7.10 producer side; M5 owner-pull consumer) ----


def create_split_curation(
    canonical_path: str | Path,
    split_path: str | Path,
    molecule_keys: Iterable[str] | None = None,
    *,
    overwrite: bool = False,
    identity: LockIdentity | None = None,
) -> Project:
    """Open a locked-out non-owner's own split ``.tether`` for curation (PRD §7.10).

    Curation must never be blocked while a file is locked (§7.10), so a non-owner
    **browses the canonical file read-only** (this reads its ``/molecules`` without
    ever writing it) and gets back a fresh, fully-owned ``.tether`` holding just the
    curated subset's molecule rows — enough for ``molecule_key`` to resolve — into
    which they log their own provenance-tagged ``/labels`` ([`Project.accept`][]
    / [`Project.reject`][]). That split is the **producer** side of the M5
    owner-pull merge, which later joins every split's ``/labels`` on the stable
    ``molecule_key`` (§5.1/§7.10); the merge itself is M5, not here.

    Parameters
    ----------
    canonical_path:
        The locked canonical project to browse read-only.
    split_path:
        Destination for the new split ``.tether`` (this non-owner's own file).
    molecule_keys:
        Restrict the copied ``/molecules`` rows to these keys; ``None`` copies all.
    overwrite:
        Passed to [`create_project`][tether.io.schema.create_project] for ``split_path``; an
        overwrite is refused (``LockedError``) if the split is locked by another
        writer.
    identity:
        The split's writer identity (defaults to the local process); the returned
        handle owns the split, so its writes are never lock-guarded against the
        canonical.

    Returns
    -------
    tether.project.core.Project
        A handle on the split, ready to curate.
    """
    import h5py  # noqa: PLC0415
    import numpy as np  # noqa: PLC0415

    from tether.io.schema import TABLE, create_project  # noqa: PLC0415
    from tether.project.core import Project  # noqa: PLC0415

    canonical_path = Path(canonical_path)
    split_path = Path(split_path)

    # Respect the destination split's own single-writer lock before a destructive
    # overwrite: never clobber a split another writer holds (§5.4). A fresh path has
    # no lock, so this is a no-op for the common case.
    if overwrite:
        assert_writable(split_path, identity=identity)

    # Browse the canonical /molecules read-only (never opened for write).
    with h5py.File(canonical_path, "r") as f:
        rows = f["molecules"][TABLE][:]
    if molecule_keys is not None:
        wanted = {str(k) for k in molecule_keys}
        keep = np.array([_decode(k) in wanted for k in rows["molecule_key"]], dtype=bool)
        rows = rows[keep]

    create_project(split_path, overwrite=overwrite)
    with h5py.File(split_path, "r+") as f:
        table = f["molecules"][TABLE]
        table.resize((rows.shape[0],))
        if rows.shape[0]:
            table[:] = rows
    return Project(split_path, identity=identity)
