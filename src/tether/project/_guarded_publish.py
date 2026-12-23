# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""Atomic project publication under the destination's writer lock (#346, ADR-0112)."""

from __future__ import annotations

import os
import stat
from collections.abc import Callable, Iterator
from contextlib import contextmanager, suppress
from contextvars import ContextVar
from pathlib import Path
from shutil import copy2
from tempfile import mkstemp

from tether.project.lock import (
    CorruptLockError,
    LockError,
    LockInfo,
    PublishGuardRequiredError,
    RecoveryAction,
    _atomic_write,  # noqa: PLC2701
    _lifecycle_guard,  # noqa: PLC2701
    _read_tolerant,  # noqa: PLC2701
    file_identity,
    holding,
    lock_path,
    lock_recovery,
    publish_lock,
    read_lock,
    recover_lock,
    release,
    replacement_identity,
)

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

    With a ``publish_guard`` the guard runs immediately before one ``os.replace``, and
    both run inside [`holding`][tether.project.lock.holding] on the lock record that
    ``<destination>.lock`` carries, so a steal by another process waits for the replace
    to end instead of landing between the check and the move (#1720, ADR-0112).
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
    this computer that no longer runs), the lock is recovered, the file is checked and
    removed under it, the lock is released, and the publish goes on as for an absent
    destination. Every other entry is refused as before: a file that is not empty, and
    an empty file with no lock, a corrupt lock, or a lock whose holder still runs, runs
    on another computer or is another user.

    That recovery can itself stop before its end, and a later publish still gets past
    what it leaves (#1881). When a step fails, for example because the empty file is in
    use, the error is raised with the dead holder's record back in ``<destination>.lock``,
    so the reservation is still an abandoned one. When the process is killed after it
    removed the file and before it released the lock, no destination is left, and the
    lock names the killed process. A later publish without a ``publish_guard`` recovers
    and releases that lock first, and ``tether lock recover <destination>`` clears it
    without a publish.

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


def _replace_while_held(
    stage: str | Path, destination: str | Path, publish_guard: Callable[[], None]
) -> None:
    """Run ``publish_guard`` and one ``os.replace`` of ``stage`` onto ``destination`` while held.

    The order is the application's (``tether.services.exports._publish``): the identity
    record moves with the file outside the lock's lifecycle guard
    ([`replacement_identity`][tether.project.lock.replacement_identity]), and the check
    and the replace both run inside [`holding`][tether.project.lock.holding] on the record
    that ``<destination>.lock`` carries. Every acquire, steal, refresh and release takes
    that guard too, so a steal that starts after the check waits until the replace has
    ended (#1720, ADR-0112). A record that changed before ``holding`` is refused there;
    one that changed before it was read fails ``publish_guard`` inside it.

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
        publish_guard()
        os.replace(stage, destination)


def _replace_project(stage: Path, project: Path, check_publish: Callable[[], None]) -> None:
    """Run the last ``check_publish`` of a staged write and its one ``os.replace`` (#1744).

    With a ``<project>.lock``, both run inside ``holding`` as in ``publish_staged_project``,
    and a corrupt or vanished record is refused after the check runs. With none, the project
    has no lock to hold or to steal: an unlocked project passes ``assert_writable``, so the
    check runs and the replace follows, as before.
    """
    if os.path.lexists(lock_path(project)):
        _replace_while_held(stage, project, check_publish)
        return
    check_publish()
    with replacement_identity(stage, project):
        os.replace(stage, project)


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
    user on this computer that no longer runs. The lock is then recovered, the same file
    is checked again and removed under it, and the lock is released. Anything else is
    left for the caller to refuse, and so is a recovery that another writer wins.

    An absent destination with such a lock is what this step leaves when it is killed
    after the removal, so that lock is recovered and released too (#1881). A step that
    fails puts the dead holder's record back before it raises, because the empty file is
    recognised by that record alone.
    """
    seen: os.stat_result | None
    try:
        seen = os.lstat(destination)
    except FileNotFoundError:
        seen = None
    except OSError:
        return
    if seen is not None and not _is_empty_regular(seen):
        return
    if not os.path.lexists(lock_path(destination)):
        return
    verdict = lock_recovery(destination)
    if verdict is None or verdict.owner is None or verdict.action is not RecoveryAction.RECOVER:
        return
    try:
        recovered, _ousted = recover_lock(destination, verdict)
    except LockError:
        return
    except BaseException:
        # A recovery that fails after it wrote its record has released that record.
        _restore_dead_holder(destination, seen, verdict.owner, held=None)
        raise
    try:
        if seen is not None:
            with suppress(LockError, FileNotFoundError), holding(destination, recovered):
                if _is_same_reservation(destination, seen):
                    os.unlink(destination)
    except BaseException:
        # If this fails too, the recovered lock stays: once this process has ended, it
        # names a dead process, so the reservation is an abandoned one again.
        _restore_dead_holder(destination, seen, verdict.owner, held=recovered)
        release(destination, recovered)
        raise
    release(destination, recovered)


def _restore_dead_holder(
    destination: str | Path,
    seen: os.stat_result | None,
    owner: LockInfo,
    *,
    held: LockInfo | None,
) -> None:
    """Put ``owner`` back into ``<destination>.lock`` after a recovery that failed (#1881).

    Only while the reservation ``seen`` is still there, and only over the record this
    recovery wrote (``held``) or, with ``held`` ``None``, where no lock is. The check and
    the write share the lock's lifecycle guard, so another writer's record is never replaced.
    """
    lp = lock_path(destination)
    with _lifecycle_guard(lp):
        current, corrupt = _read_tolerant(lp)
        ours = not corrupt and (
            current is None if held is None else current is not None and current.nonce == held.nonce
        )
        if ours and seen is not None and _is_same_reservation(destination, seen):
            _atomic_write(lp, owner)


def _is_same_reservation(destination: str | Path, seen: os.stat_result) -> bool:
    try:
        now = os.lstat(destination)
    except FileNotFoundError:
        return False
    return _is_empty_regular(now) and os.path.samestat(seen, now)


def _is_empty_regular(entry: os.stat_result) -> bool:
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
    with no ``<project>.lock`` has no lock to hold, and publishes on the check alone.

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
