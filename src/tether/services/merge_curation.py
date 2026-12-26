# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""A personal copy of a locked project, and the merge of its labels back (#637, PRD §7.10).

PRD §7.10 says that a lab member who cannot write a project, because another curator holds
its lock, can still curate into a split file of their own, and §7.5 says that the owner
merges the human labels of those files back. The application reaches both through these
functions. Like [`tether.services.curation`][], they are plain functions and not registered
service commands, and they import the core only when they run (ADR-0100).

- [`create_personal_copy`][] makes the split file. In one read of the locked project, which
  it never writes, it copies into a new file the molecules, as
  [`create_split_curation`][tether.project.lock.create_split_curation] does, and the traces,
  movies and records that the curation view reads, so the split opens like any project. The
  file takes its name only when it is complete (#1891), and in another folder it still
  names the movies and source files of the project (#1883). The copy does not take the
  ``/labels`` log, the ranker references of ``/models`` (the owner-curator saves the model,
  §7.5) or the lock takeover record of the locked project.
  [`suggested_copy_path`][] names a free file for it beside the project.
- [`preview`][] reports what a merge of one or more split files would write, before it
  writes: [`preview_merge`][tether.project.merge.preview_merge] classifies the files by the
  rules of the merge itself.
- [`curators_disagree`][] names the molecules where a curator's latest decision differs
  from the project's and the project has not decided again since: the molecules a merge
  left to the owner (PRD §7.5).
- [`merge_held`][] merges them with
  [`merge_labels`][tether.project.merge.merge_labels], under the lock that the application's
  session holds, from one read of each file: the read that it previewed. A merge that stops
  part of the way raises [`MergeStopped`][], which says what was written. It never retrains a
  model; it names each condition whose ranker model is referenced in ``/models`` and gained
  labels, so that the curator retrains it.

A file that is not a split of the open project is refused with the message of
[`check_split_source`][tether.project.merge.check_split_source].
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any
from uuid import uuid4

from tether.services.base import CommandFailed, RequestRefused

if TYPE_CHECKING:
    from collections.abc import Iterable, Sequence

    from tether.project.merge import MergePreview, MergeReport, SplitSnapshot

__all__ = [
    "MergeOutcome",
    "MergeStopped",
    "PersonalCopy",
    "create_personal_copy",
    "curators_disagree",
    "merge_held",
    "preview",
    "suggested_copy_path",
]

#: The top-level groups a personal copy does not take from the locked project.
_NOT_COPIED = frozenset({"labels", "models"})
#: Members of the copied groups that the copy does not take: the split already holds the
#: ``/molecules`` rows, a takeover of the locked project's lock is not this file's, and the
#: reviews of carried labels point into the ``/labels`` log that the copy does not take.
_MEMBERS_NOT_COPIED = {
    "molecules": frozenset({"table"}),
    "settings": frozenset({"lock_takeovers"}),
    "generations": frozenset({"label_reviews"}),
}
#: The characters a curator name keeps in a suggested file name.
_UNSAFE = re.compile(r"[^\w.-]+")


@dataclass(frozen=True)
class PersonalCopy:
    """A split file made by [`create_personal_copy`][].

    Attributes
    ----------
    path
        The new file.
    source
        The locked project it copies.
    molecules
        The number of molecules it holds.
    """

    path: Path
    source: Path
    molecules: int


@dataclass(frozen=True)
class MergeOutcome:
    """The result of [`merge_held`][].

    Attributes
    ----------
    reports
        One [`MergeReport`][tether.project.merge.MergeReport] for each split file, in order.
    retrain_conditions
        The conditions whose ranker model is referenced in ``/models`` and that gained
        ``/labels`` rows. Each model needs a retrain; the merge did not retrain it.
        ``None`` when the references could not be read after the merge.
    """

    reports: tuple[MergeReport, ...]
    retrain_conditions: tuple[str, ...] | None

    @property
    def appended(self) -> int:
        """The ``/labels`` rows the merge added, over all the files."""
        return sum(report.appended for report in self.reports)

    @property
    def skipped_duplicate(self) -> int:
        """The rows the project already held, over all the files."""
        return sum(report.skipped_duplicate for report in self.reports)

    @property
    def conflict_keys(self) -> tuple[str, ...]:
        """The molecules where a split file's decision differs from the project's, sorted."""
        return tuple(sorted({c.molecule_key for r in self.reports for c in r.conflicts}))


class MergeStopped(CommandFailed):
    """A merge stopped at one file, after the files before it had merged (#1891).

    The message names the file that failed, the files that merged before it, and the
    conditions whose ranker model now needs a retrain. A repeat of the merge finds nothing
    new in the merged files, so it would not name those conditions again. ``outcome`` is the
    [`MergeOutcome`][] of the files that merged, with those conditions.
    """

    def __init__(self, message: str, outcome: MergeOutcome) -> None:
        super().__init__(message)
        self.outcome = outcome


def suggested_copy_path(project_path: str | Path, curator: str) -> Path:
    """Return a free file beside ``project_path`` for the personal copy of ``curator``.

    ``rt.tether`` and the curator ``ana`` give ``rt.ana.tether``, then ``rt.ana-2.tether``
    and so on while a file of that name exists.
    """
    path = Path(project_path)
    name = _UNSAFE.sub("_", curator).strip("._") or "copy"
    candidate = path.with_name(f"{path.stem}.{name}{path.suffix}")
    number = 2
    while candidate.exists():
        candidate = path.with_name(f"{path.stem}.{name}-{number}{path.suffix}")
        number += 1
    return candidate


def _copy_records(src: Any, dst: Any) -> int:
    """Copy into the new file ``dst`` what the curation view reads of the open project ``src``.

    Returns the number of molecules. Their rows are written into the table that the new file
    has, as [`create_split_curation`][tether.project.lock.create_split_curation] writes them.
    """
    rows = src["molecules"]["table"][:]
    table = dst["molecules"]["table"]
    table.resize((rows.shape[0],))
    if rows.shape[0]:
        table[:] = rows
    for name in src:
        if name in _NOT_COPIED:
            continue
        skipped = _MEMBERS_NOT_COPIED.get(name)
        if skipped is None:
            if name in dst:
                del dst[name]
            src.copy(src[name], dst, name=name)
            continue
        group = dst.require_group(name)
        for key, value in src[name].attrs.items():
            group.attrs[key] = value
        for member in src[name]:
            if member in skipped:
                continue
            if member in group:
                del group[member]
            src.copy(src[name][member], group, name=member)
    _reset_label_reviews(src, dst)
    return int(rows.shape[0])


def _reset_label_reviews(src: Any, dst: Any) -> None:
    """Hold each reviewed carried label of the copy as waiting for its review again.

    A review row names its confirmation by its index in the project's ``/labels`` log. The
    copy starts with an empty log, so that index would name no row, or a later row of the
    copy, and would show the wrong curator. As an export of a subset does, the copy keeps
    the molecule and marks the review as waiting.
    """
    from tether.io import generations  # noqa: PLC0415

    if src.get("generations/label_reviews") is None:
        return
    generations.append_label_reviews(
        dst, dict.fromkeys(generations.label_reviews_in(src), generations.PENDING_LABEL_REVIEW)
    )


def _keep_paths(source: Path, target: Path, dst: Any) -> None:
    """Make each relative path of ``dst`` name the file it names in ``source`` (#1883).

    ``dst`` is the open copy that will be ``target``. The ``uri`` of ``/movies`` and the
    ``relative_path`` of ``/sources`` are read from the folder of the project file, so in
    another folder they would name other files. Each is found as the movie panel finds it and
    recorded again as an extraction into ``target`` would
    ([`project_movie_uri`][tether.project.sources.project_movie_uri]): absolute only where no
    relative path leads to the file. An absolute path stays as it is.
    """
    from tether.project.sources import (  # noqa: PLC0415
        _is_absolute,  # noqa: PLC2701
        project_movie_uri,
    )
    from tether.services.movies import _resolve  # noqa: PLC0415, PLC2701

    folder = source.absolute().parent
    if os.path.samefile(folder, target.absolute().parent):
        return
    for group, field in (("movies", "uri"), ("sources", "relative_path")):
        table = dst[group]["table"]
        rows = table[:]
        for row in rows:
            stored = _text(row[field])
            if not stored or _is_absolute(stored):
                continue
            if group == "movies":
                file = _resolve(stored, folder, int(row["file_size"]), float(row["mtime"]))
            else:
                file = folder / stored
            row[field] = project_movie_uri(target, file)
        if rows.shape[0]:
            table[:] = rows


def create_personal_copy(project_path: str | Path, destination: str | Path) -> PersonalCopy:
    """Make a split file of the locked ``project_path`` at ``destination`` to curate into.

    The locked project is only read, in one open, so the molecules and their traces are of
    one state of it, also when its owner extracts a movie again meanwhile. The copy is built
    in a temporary file beside ``destination`` and takes that name when it is complete, so
    a copy that fails or is interrupted leaves no file there. A copy in another folder names
    the same movies and source files as the project. ``destination`` must be a new file, and
    its file name must not be the project's: each label names the file it was made in, and
    the merge refuses labels that name the project's own file.

    Raises
    ------
    RequestRefused
        ``destination`` is the project, has its file name or exists already, or the project
        cannot be read.
    CommandFailed
        The copy could not be written.
    """
    import h5py  # noqa: PLC0415

    from tether.io.schema import create_project  # noqa: PLC0415
    from tether.project._guarded_publish import publish_staged_project  # noqa: PLC0415
    from tether.project.lock import LockError, PublishGuardRequiredError  # noqa: PLC0415

    source = Path(project_path)
    target = Path(destination)
    if target.exists():
        if target.resolve() == source.resolve():
            raise RequestRefused(f"{target.name} is the locked project; choose another file")
        raise RequestRefused(
            f"{target.name} exists already; open it to go on curating in it, or choose a new name"
        )
    if target.name == source.name:
        raise RequestRefused(
            f"a copy cannot have the project's own file name {source.name}, because its labels "
            "could not be merged back; choose another name"
        )
    try:
        src = h5py.File(source, "r")
    except OSError as exc:
        raise RequestRefused(f"cannot copy {source.name}: {exc}") from exc
    # Not ``mkstemp``: its private mode would stay on the copy, and the owner must read it.
    stage = target.with_name(f".{target.name}.{uuid4().hex}.tmp")
    try:
        with src:
            if "molecules/table" not in src:
                raise RequestRefused(f"cannot copy {source.name}: it has no /molecules table")
            create_project(stage)
            with h5py.File(stage, "r+") as dst:
                molecules = _copy_records(src, dst)
                _keep_paths(source, target, dst)
        publish_staged_project(stage, target, publish_guard=None)
    except (FileExistsError, PublishGuardRequiredError):
        # Made by someone else since the check above: it is kept.
        raise RequestRefused(f"{target.name} exists already; choose a new name") from None
    except (OSError, KeyError, ValueError, RuntimeError, LockError) as exc:
        raise CommandFailed(f"cannot write {target.name}: {exc}") from exc
    finally:
        stage.unlink(missing_ok=True)
    return PersonalCopy(path=target, source=source, molecules=molecules)


def preview(project_path: str | Path, sources: Sequence[str | Path]) -> tuple[MergePreview, ...]:
    """Report what a merge of ``sources`` into ``project_path`` would write; write nothing.

    Raises
    ------
    RequestRefused
        No file is given, a file is not a split of the project, or a file cannot be read.
    """
    return _read_and_preview(project_path, sources)[1]


def _read_and_preview(
    project_path: str | Path, sources: Sequence[str | Path]
) -> tuple[tuple[SplitSnapshot, ...], tuple[MergePreview, ...]]:
    """Read each file once; return the reads and the preview of a merge of them."""
    from tether.project.merge import (  # noqa: PLC0415
        SplitSourceError,
        preview_merge,
        read_split,
    )

    if not sources:
        raise RequestRefused("choose at least one split file")
    try:
        snapshots = tuple(read_split(source) for source in sources)
        return snapshots, preview_merge(project_path, snapshots)
    except SplitSourceError as exc:
        raise RequestRefused(str(exc)) from None
    except KeyError as exc:
        raise RequestRefused(f"not a Tether project: {exc.args[0]}") from None
    except OSError as exc:
        raise RequestRefused(f"cannot read: {exc}") from None


def _conditions_with_model(path: Path, conditions: Iterable[str]) -> tuple[str, ...]:
    from tether.project.model_artifact import read_model_references  # noqa: PLC0415

    referenced = read_model_references(path)
    return tuple(sorted({c for c in conditions if c in referenced}))


def merge_held(
    project: Any,
    sources: Sequence[str | Path],
    *,
    expected: Sequence[MergePreview] | None = None,
) -> MergeOutcome:
    """Merge the human labels of ``sources`` into ``project``, one file after another.

    ``project`` is the application's session handle: it must hold the project's lock. The
    writes of each file run inside that lock's own guard, so a takeover waits for them to
    end and stops the merge before the next file. Each file is read once, checked with
    [`check_split_source`][tether.project.merge.check_split_source] and previewed before any
    write, and the merge writes that read. ``expected`` is the preview that the person
    confirmed. When it is given, a file whose rows or preview changed since then (a curator
    went on curating in it, or the project changed) stops the merge before any write. A row
    that a curator writes later is not merged.

    Raises
    ------
    RequestRefused
        A file is not a split of the project or cannot be read, or the preview is no longer
        ``expected``; nothing is written.
    CommandFailed
        The lock is not held; nothing is written.
    MergeStopped
        The lock was taken over during the merge, or a write failed. The files merged
        before it stay merged: each merge is append-only and a repeat of it adds nothing.
        Its message names them and the conditions whose model needs a retrain.
    """
    from tether.project.labels import read_labels  # noqa: PLC0415
    from tether.project.lock import LockError  # noqa: PLC0415
    from tether.project.merge import merge_labels  # noqa: PLC0415

    path = Path(project.path)
    snapshots, fresh = _read_and_preview(path, sources)
    if expected is not None and fresh != tuple(expected):
        changed = ", ".join(
            Path(now.source).name for now, seen in zip(fresh, expected, strict=False) if now != seen
        )
        raise RequestRefused(
            f"{changed or 'the files'} changed since the preview; nothing was written. "
            "Preview the merge again"
        )
    try:
        project._assert_held_lock()  # the session's own writer lock, never another's
        held = project._held_lock
        before = read_labels(path).shape[0]
    except (LockError, OSError) as exc:
        raise CommandFailed(f"cannot merge into {path.name}: {exc}") from exc
    reports: list[MergeReport] = []
    for snapshot in snapshots:
        try:
            reports.append(merge_labels(path, snapshot, held=held))
        except (LockError, OSError, KeyError, ValueError, RuntimeError) as exc:
            raise _stopped(path, snapshots, exc, before, reports) from exc
    _, retrain = _added(path, before, None)
    return MergeOutcome(reports=tuple(reports), retrain_conditions=retrain)


def _added(path: Path, start: int, stop: int | None) -> tuple[int, tuple[str, ...] | None]:
    """Count the ``/labels`` rows from ``start`` to ``stop`` and name the models to retrain.

    The second value is ``None`` when the rows or the model references cannot be read.
    """
    from tether.project.labels import read_labels  # noqa: PLC0415

    count = 0
    try:
        added = read_labels(path)[start:stop]
        count = int(added.shape[0])
        if not count:
            return 0, ()
        return count, _conditions_with_model(path, {_text(c) for c in added["condition_id"]})
    except (OSError, KeyError, ValueError):
        return count, None


def _stopped(
    path: Path,
    snapshots: Sequence[SplitSnapshot],
    exc: Exception,
    before: int,
    reports: Sequence[MergeReport],
) -> MergeStopped:
    """Return the error of a merge that failed at the file after those of ``reports``."""
    from tether.project.lock import LockError  # noqa: PLC0415

    names = [snapshot.path.name for snapshot in snapshots]
    failed = names[len(reports)]
    merged = sum(report.appended for report in reports)
    # A lost lock is seen before a write, so the later rows are another session's. Any other
    # failure can come after rows of the failed file were written.
    count, retrain = _added(path, before, before + merged if isinstance(exc, LockError) else None)
    text = f"merge of {failed} failed: {exc}"
    if reports:
        text += f"; {', '.join(names[: len(reports)])} merged before it ({merged} label(s) added)"
    if count > merged:
        text += f"; {count - merged} label(s) of {failed} were added before the failure"
    if retrain is None:
        text += "; the ranker models could not be read, so check which need a retrain"
    elif retrain:
        text += (
            f"; the ranker model of {', '.join(retrain)} needs a retrain (the merge did not "
            "retrain it)"
        )
    return MergeStopped(text, MergeOutcome(reports=tuple(reports), retrain_conditions=retrain))


def curators_disagree(project_path: str | Path) -> frozenset[str]:
    """Return the molecules where a curator's decision waits for the owner's (PRD §7.5).

    A merge keeps the project's decision on a molecule where a split file decided otherwise,
    and appends the other decision to ``/labels`` (append-only). This reads that state back,
    so the list can show it in any later session. Each curator is a ``labeler`` in one
    ``source_file``. A molecule is listed when the latest human row of some curator is an
    accept or a reject other than the molecule's current ``curation_label``, and that row
    comes after the owner's latest human row that gave the current label. The owner's rows
    are those whose ``source_file`` is this project's file name, as the project writes them.
    An accept or a reject by the owner after the merge, also of the same decision again, is
    such a row, so it takes the molecule off the list. An agreement merged from another
    split file is not the owner's, so it never takes a disagreement off the list, and the
    order in which split files are merged does not change the result. A merge refuses a split
    file whose new rows name the project's own file name
    ([`merge_labels`][tether.project.merge.merge_labels], #1891), so no split file can write
    such a row; one that an earlier Tether merged still counts as the owner's. A curator who
    withdrew a decision (an un-reject) is not counted.
    """
    from tether.project.labels import (  # noqa: PLC0415
        LABEL_SOURCE_HUMAN,
        CurationLabel,
        curation_labels,
        read_labels,
    )

    owner_file = Path(project_path).name
    current = curation_labels(project_path)
    uncurated = int(CurationLabel.UNCURATED)
    rows = read_labels(project_path)
    anchor: dict[str, int] = {}
    latest: dict[tuple[str, str, str], tuple[int, int]] = {}
    for index, row in enumerate(rows):
        if _text(row["source"]) != LABEL_SOURCE_HUMAN:
            continue
        key = _text(row["molecule_key"])
        value = int(row["label_value"])
        source_file = _text(row["source_file"])
        if source_file == owner_file and key in current and value == current[key]:
            anchor[key] = index
        latest[(key, _text(row["labeler"]), source_file)] = (index, value)
    return frozenset(
        key
        for (key, _labeler, _file), (index, value) in latest.items()
        if key in current and value not in (uncurated, current[key]) and index > anchor.get(key, -1)
    )


def _text(value: object) -> str:
    return value.decode("utf-8") if isinstance(value, bytes) else str(value)
