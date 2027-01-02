# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""Atomic project publication under the destination's writer lock (#346, ADR-0112)."""

from __future__ import annotations

import logging
import os
import stat
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager, suppress
from contextvars import ContextVar
from pathlib import Path
from shutil import copy2
from tempfile import mkstemp

from tether.project.lock import (
    CorruptLockError,
    LockError,
    PublishGuardRequiredError,
    RecoveryAction,
    _lifecycle_guard,  # noqa: PLC2701
    _read_tolerant,  # noqa: PLC2701
    _replace_with_retry,  # noqa: PLC2701
    file_identity,
    holding,
    lock_path,
    lock_recovery,
    publish_lock,
    read_lock,
    replacement_identity,
)

_LOG = logging.getLogger(__name__)

# How long a refused replace of a project is tried again on Windows (#2370). The tries hold
# the lock's lifecycle guard, and another process waits only 5 s for that guard
# (``lock._GUARD_ACQUIRE_TIMEOUT_S``), so this limit stays well below it.
_PROJECT_REPLACE_TIMEOUT_S = 3.0

# The staged siblings this context is writing into right now. A guarded writer asked to
# update one of them writes in place: the enclosing ``guarded_project_write`` already
# owns that sibling's copy and its publish (#258). A ContextVar, not a module global, so
# two threads staging two projects never see each other's siblings.
_ACTIVE_STAGES: ContextVar[frozenset[str]] = ContextVar(
    "tether_guarded_publish_active_stages", default=frozenset()
)


def _stage_key(path: Path) -> str:
    return os.path.normcase(os.path.abspath(path))


def is_guarded_stage(path: str | Path) -> bool:
    """Return whether ``path`` is a stage that a ``guarded_project_write`` has not yet published.

    True only inside the ``with`` block of the [`guarded_project_write`][] that staged
    ``path``, in the same thread or task, and for a nested write that the block yields
    the same stage. A writer that raises the ``schema_version`` of a file asks this
    first (#1868): the publish of a stage keeps the file as it was beside it (ADR-0136),
    and a write on the project file itself keeps nothing.
    """
    return _stage_key(Path(path)) in _ACTIVE_STAGES.get()


def require_publish_guard(
    destination: str | Path,
    publish_guard: Callable[[], None] | None,
) -> None:
    """Refuse an unguarded publish onto an existing ``destination`` (ADR-0112).

    Raises
    ------
    PublishGuardRequiredError
        If ``publish_guard`` is ``None`` and any entry exists at ``destination``.
    """
    if publish_guard is None and os.path.lexists(destination):
        raise PublishGuardRequiredError(
            f"{Path(destination).name} exists; replacing it needs its writer lock "
            "(hold tether.project.lock.publish_lock and pass its check as publish_guard)"
        )


def publish_staged_project(
    stage: str | Path,
    destination: str | Path,
    *,
    publish_guard: Callable[[], None] | None,
) -> None:
    """Publish a complete, closed ``stage`` project onto ``destination`` atomically.

    With a ``publish_guard`` the guard runs immediately before the ``os.replace``, and
    both run inside [`holding`][tether.project.lock.holding] on the lock record that
    ``<destination>.lock`` carries, so a steal by another process waits for the replace
    to end instead of landing between the check and the move (#1720, ADR-0112). When
    Windows refuses the replace because another program has the file open, the guard and
    the replace run again for at most 3 s (#2370).
    Without one the destination must not exist: the stage is hard-linked to the new
    name, which fails rather than replaces if another writer created it meanwhile,
    and is then unlinked. Where the filesystem has no hard links, the destination's
    writer lock is taken, an exclusive create reserves the name the same way, and
    ``os.replace`` fills it under the same order.

    A publish without hard links that is killed between its reservation and its
    replace leaves an empty file and a ``<destination>.lock`` that names the dead
    process. Without a ``publish_guard``, a later publish replaces that abandoned
    reservation (#1762): when the destination is an empty regular file and
    [`lock_recovery`][tether.project.lock.lock_recovery] judges its lock
    [`RECOVER`][tether.project.lock.RecoveryAction.RECOVER] (a process of this user on
    this computer that no longer runs), the file and then its lock are removed inside the
    lock's lifecycle guard, and the publish goes on as for an absent destination. Every
    other entry is refused as before: a file that is not empty, and an empty file with no
    lock, a corrupt lock, or a lock whose holder still runs, runs on another computer or
    is another user.

    That step can itself stop before its end, and a later publish still gets past what it
    leaves (#1881), because the dead process's lock is removed last. When the empty file
    cannot be removed, for example because it is in use, the error is raised and the file
    and its lock are unchanged, so the reservation is still an abandoned one. When the
    process is killed after it removed the file and before it removed the lock, no
    destination is left beside that lock. A later publish without a ``publish_guard``
    removes the lock first, and ``tether lock recover <destination>`` clears it without
    a publish.

    Raises
    ------
    PublishGuardRequiredError
        If ``publish_guard`` is ``None`` and ``destination`` exists, unless it is an
        abandoned reservation.
    LockError
        If ``publish_guard`` refuses, the lock record changed before the replace, or
        ``destination`` holds no lock record for the guard to prove.
    """
    if publish_guard is not None:
        _replace_while_held(stage, destination, publish_guard)
        return
    _clear_abandoned_reservation(destination)
    require_publish_guard(destination, None)
    try:
        os.link(stage, destination)
    except FileExistsError:
        require_publish_guard(destination, None)
        raise
    except OSError:
        # No hard links on this filesystem (FAT, some network shares). Under the
        # destination's lock, reserve the name with an exclusive create, which fails
        # rather than replaces if another writer created it, then fill the placeholder.
        _publish_over_reserved_name(stage, destination)
        return
    Path(stage).unlink()


def _publish_state(destination: str | Path) -> tuple[object, ...]:
    """Return what another writer changes: the file, its contents and its lock record."""
    try:
        entry = os.stat(destination)
    except OSError:
        contents = None
    else:
        contents = (entry.st_size, entry.st_mtime_ns)
    return file_identity(destination), contents, _read_tolerant(lock_path(destination))


def _replace_unchanged(
    stage: str | Path, destination: str | Path, check: Callable[[], None]
) -> None:
    """Run ``check`` and the ``os.replace``, again while Windows refuses it (#2370).

    The caller holds the lifecycle guard of ``destination``'s lock, so no cooperating
    process can claim that lock between two tries. A program that takes no guard, such as
    a sync client, still can change the project or the lock, and not every ``check`` sees
    that. So ``destination`` and its lock must be before each try what they were before
    the first one. ``check`` runs first when they are not, to report the loss in its own
    words.
    """
    deadline = time.monotonic() + _PROJECT_REPLACE_TIMEOUT_S
    before = _publish_state(destination)

    def check_unchanged() -> None:
        changed = _publish_state(destination) != before
        check()
        if changed:
            raise LockError(
                f"{Path(destination).name} or its lock was changed by another writer "
                "before the publish"
            )

    _replace_with_retry(stage, destination, deadline=deadline, check=check_unchanged)


def _replace_while_held(
    stage: str | Path, destination: str | Path, publish_guard: Callable[[], None]
) -> None:
    """Run ``publish_guard`` and the ``os.replace`` of ``stage`` onto ``destination`` while held.

    The order is the application's (``tether.services.exports._publish``): the identity
    record moves with the file outside the lock's lifecycle guard
    ([`replacement_identity`][tether.project.lock.replacement_identity]), and the check
    and the replace both run inside [`holding`][tether.project.lock.holding] on the record
    that ``<destination>.lock`` carries. Every acquire, steal, refresh and release takes
    that guard too, so a steal that starts after the check waits until the replace has
    ended (#1720, ADR-0112). A record that changed before ``holding`` is refused there;
    one that changed before it was read fails ``publish_guard`` inside it. A replace that
    Windows refuses for a moment is tried again inside the same ``holding``, each time
    directly after ``publish_guard`` (#2370).

    Raises
    ------
    LockError
        If ``publish_guard`` refuses, or the lock record changed before the replace.
        With no readable lock record on ``destination`` the guard still runs, so it
        reports the loss in its own words, and a guard that passes anyway is refused.
    """
    try:
        held = read_lock(destination)
    except CorruptLockError:
        held = None
    if held is None:
        publish_guard()
        raise LockError(f"{lock_path(destination)} lock ownership changed before publish")
    with replacement_identity(stage, destination), holding(destination, held):
        _replace_unchanged(stage, destination, publish_guard)


def _replace_project(stage: Path, project: Path, check_publish: Callable[[], None]) -> None:
    """Run the last ``check_publish`` of a staged write and its ``os.replace`` (#1744).

    With a ``<project>.lock``, both run inside ``holding`` as in ``publish_staged_project``,
    and a corrupt or vanished record is refused after the check runs. With none, the project
    has no lock to hold or to steal: an unlocked project passes ``assert_writable``. The
    check and the replace then run inside the lifecycle guard of the absent lock, so a
    claim waits for them to end. Either way, a replace that Windows refuses for a moment is
    tried again, each time directly after the check (#2370).
    """
    lp = lock_path(project)
    if os.path.lexists(lp):
        _replace_while_held(stage, project, check_publish)
        return
    with replacement_identity(stage, project), _lifecycle_guard(lp):
        _replace_unchanged(stage, project, check_publish)


def _publish_over_reserved_name(stage: str | Path, destination: str | Path) -> None:
    """Publish ``stage`` onto an absent ``destination`` without hard links.

    The destination's writer lock is held across the reservation and the replace,
    so no cooperating writer can publish into the reserved name in between.
    """
    with publish_lock(destination) as guard:
        try:
            fd = os.open(destination, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o666)
        except FileExistsError:
            require_publish_guard(destination, None)
            raise
        os.close(fd)
        placeholder = file_identity(destination)
        try:
            _replace_while_held(stage, destination, guard)
        except BaseException:
            # Remove only this call's own empty placeholder: after a lock steal the
            # name may already hold the successor's project.
            if _is_placeholder(destination, placeholder):
                Path(destination).unlink(missing_ok=True)
            raise


def _clear_abandoned_reservation(destination: str | Path) -> None:
    """Remove what a killed `_publish_over_reserved_name` left of ``destination`` (#1762).

    Two facts together tell that reservation from a file another writer made: the entry
    is an empty regular file, and its own ``<destination>.lock`` names a process of this
    user on this computer that no longer runs. An absent entry beside such a lock is what
    this step leaves when it is killed between its two removals (#1881). Anything else is
    left for the caller to refuse.

    Both facts are judged, and both files are removed, inside the lock's lifecycle guard,
    so no cooperating writer can claim the lock or fill the name in between. The dead
    record is never replaced with one of this process, and it goes last: whatever step
    fails, what stays is still recognised by a later publish. Only this name's lock is
    touched, so another hard-link name that the dead process held keeps its own.
    """
    lp = lock_path(destination)
    if not os.path.lexists(lp) or not _is_absent_or_empty(destination):
        return
    try:
        with _lifecycle_guard(lp):
            verdict = lock_recovery(destination)
            if verdict is None or verdict.action is not RecoveryAction.RECOVER:
                return
            if not _is_absent_or_empty(destination):
                return
            with suppress(FileNotFoundError):
                os.unlink(destination)
            lp.unlink(missing_ok=True)
    except OSError:
        # With no destination left, the publish goes on: hard links need no lock, and
        # without them ``publish_lock`` refuses the lock that stayed, by its holder.
        if os.path.lexists(destination):
            raise
        return
    owner = verdict.owner
    _LOG.warning(
        "removed the abandoned reservation of %s and its lock, left by pid %s",
        destination,
        "?" if owner is None else owner.pid,
    )


def is_abandoned_reservation(destination: str | Path) -> bool:
    """Whether ``destination`` is only what a killed publish without hard links left (#1874).

    True for an empty regular file whose own ``<destination>.lock`` names a process of
    this user on this computer that no longer runs. The writers of a new project ask this
    before they build, and treat such an entry as absent, because
    [`publish_staged_project`][tether.project._guarded_publish.publish_staged_project]
    without a guard replaces it. This function only reads: it takes and recovers no lock.
    The publish judges the entry again, so one that changed meanwhile is still refused.
    """
    if not os.path.lexists(destination) or not _is_absent_or_empty(destination):
        return False
    try:
        lock_entry = os.lstat(lock_path(destination))
    except OSError:
        return False
    if not stat.S_ISREG(lock_entry.st_mode):
        # No lock of Tether, and opening a named pipe to read it could wait for ever.
        return False
    verdict = lock_recovery(destination)
    return verdict is not None and verdict.action is RecoveryAction.RECOVER


def _is_absent_or_empty(destination: str | Path) -> bool:
    """Whether ``destination`` is no entry at all, or an empty regular file."""
    try:
        entry = os.lstat(destination)
    except FileNotFoundError:
        return True
    except OSError:
        return False
    return stat.S_ISREG(entry.st_mode) and entry.st_size == 0


def migration_backup_path(project_path: str | Path, version: int) -> Path:
    """Return the free name a project stamped ``version`` is backed up to before a migration.

    ``<stem>.v<version>-backup<suffix>`` beside the project (``experiment.v1-backup.tether``),
    or ``<stem>.v<version>-backup-<n><suffix>`` with the lowest free ``n`` from 2 when that
    name is taken, so an earlier backup is never overwritten (PRD §5.4, ADR-0136).
    """
    path = Path(project_path)
    candidate = path.with_name(f"{path.stem}.v{version}-backup{path.suffix}")
    n = 2
    while os.path.lexists(candidate):
        candidate = path.with_name(f"{path.stem}.v{version}-backup-{n}{path.suffix}")
        n += 1
    return candidate


def _back_up_before_migration(
    canonical: Path, staged: Path, *, check_publish: Callable[[], None]
) -> None:
    """Copy ``canonical`` beside itself when the staged copy raised its ``schema_version``.

    A same-directory temporary copy keeps a failed copy out of the backup name.
    Check the source after that copy and publish the backup without replacing an
    earlier one. An unreadable stamp prevents publication.
    """
    from tether.io.schema import read_schema_version  # noqa: PLC0415

    before, after = read_schema_version(canonical), read_schema_version(staged)
    if after <= before:
        return

    fd, raw_backup = mkstemp(
        prefix=f".{canonical.name}.", suffix=".backup.tmp", dir=canonical.parent
    )
    os.close(fd)
    backup_stage = Path(raw_backup)
    try:
        copy2(canonical, backup_stage)
        while True:
            backup = migration_backup_path(canonical, before)
            check_publish()
            try:
                publish_staged_project(backup_stage, backup, publish_guard=None)
            except (FileExistsError, PublishGuardRequiredError):
                continue
            break
    finally:
        backup_stage.unlink(missing_ok=True)


def _is_placeholder(path: str | Path, placeholder: tuple[int, int] | None) -> bool:
    try:
        st = os.stat(path)
    except OSError:
        return False
    if st.st_size != 0:
        return False
    return placeholder is None or file_identity(path) == placeholder


@contextmanager
def guarded_project_write(
    project_path: str | Path,
    *,
    write_guard: Callable[[], None] | None,
    label: str,
) -> Iterator[Path]:
    """Yield the canonical path or a guarded sibling copy and publish on success.

    Unguarded callers retain the established in-place write path. Guarded callers
    instead receive a complete same-directory project copy. After the caller closes
    that staged HDF5 file, ownership is checked once more and the entire dependent
    update is published with one atomic ``os.replace``. Any exception or ownership
    loss removes the sibling without changing canonical data.

    That last check and the replace both run inside
    [`holding`][tether.project.lock.holding] on the record that ``<project>.lock``
    carries, so a steal by another process that starts after the check waits until the
    replace has ended (#1744, ADR-0112). A corrupt record is refused there. A project
    with no ``<project>.lock`` has no lock to hold, and publishes on the check alone,
    inside the lifecycle guard that a claim of that lock takes. When Windows refuses the
    replace because another program has the project open, the check and the replace run
    again for at most 3 s before the write fails (#2370).

    The canonical file's identity ([`file_identity`][tether.project.lock.file_identity])
    is taken before the copy and checked again before the publish. If another writer
    replaced the canonical file meanwhile, the staged copy holds the old file's data,
    so the publish is refused with [`LockError`][tether.project.lock.LockError] rather
    than overwriting the newer file. A filesystem with no inode numbers gives no
    identity, and there only the caller's ``write_guard`` protects the publish.

    A publish that raises the project's ``schema_version`` (a migration, ADR-0136) first
    copies the canonical file, as it was, to ``migration_backup_path`` beside it.

    Stages nest. When ``project_path`` is a sibling an enclosing guarded write staged
    and has not yet published, the path is yielded as it is: the caller writes into
    that sibling in place, ``write_guard`` still runs on entry and on a clean exit, and
    the enclosing write keeps the only copy, the only identity check and the only
    publish. This lets one staged sibling span several dependent writers (the batch
    correct stage) instead of each writer copying and publishing the whole project on
    its own.

    A guarded write holds the transition lock of the project from before the copy until the
    publish has ended (#2482, ADR-0112). Another thread of this process can write a row
    under that lock, such as an approval. That row is then in the copy, or it comes after
    the publish.
    The lock is reentrant: a caller can hold it already. It is taken before
    ``WINDOW_WRITE_GUARD`` and before [`holding`][tether.project.lock.holding], so the caller
    holds neither of them. Compute a long result before the block, because the other thread
    waits for all of it.

    A block can stage a second project. It does not wait for a thread that writes to that
    project: the inner write is refused with [`LockError`][tether.project.lock.LockError].
    """
    canonical_path = Path(project_path)
    if write_guard is None:
        yield canonical_path
        return

    if is_guarded_stage(canonical_path):
        write_guard()
        yield canonical_path
        write_guard()
        return

    from tether.project.correction_states import _transition_lock  # noqa: PLC0415

    with (
        _transition_lock(canonical_path),
        _staged_copy(canonical_path, write_guard=write_guard, label=label) as stage,
    ):
        yield stage


@contextmanager
def _staged_copy(
    canonical_path: Path, *, write_guard: Callable[[], None], label: str
) -> Iterator[Path]:
    """Yield a guarded sibling copy of the project, and publish it on a clean exit.

    The copy and the publish of [`guarded_project_write`][], which holds the project's
    transition lock around them.
    """
    write_guard()
    source_identity = file_identity(canonical_path)
    fd, raw_stage = mkstemp(
        prefix=f".{canonical_path.name}.",
        suffix=f".{label}.tmp",
        dir=canonical_path.parent,
    )
    os.close(fd)
    guarded_stage: Path | None = Path(raw_stage)
    try:
        copy2(canonical_path, guarded_stage)
        write_guard()
        token = _ACTIVE_STAGES.set(_ACTIVE_STAGES.get() | {_stage_key(guarded_stage)})
        try:
            yield guarded_stage
        finally:
            _ACTIVE_STAGES.reset(token)

        def check_publish() -> None:
            write_guard()
            if source_identity is not None and file_identity(canonical_path) != source_identity:
                raise LockError(
                    f"{canonical_path.name} was replaced by another writer during the {label} write"
                )

        check_publish()
        _back_up_before_migration(canonical_path, guarded_stage, check_publish=check_publish)
        _replace_project(guarded_stage, canonical_path, check_publish)
        guarded_stage = None
    finally:
        if guarded_stage is not None:
            guarded_stage.unlink(missing_ok=True)
