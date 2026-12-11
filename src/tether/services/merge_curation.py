# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""A personal copy of a locked project, and the merge of its labels back (#637, PRD §7.10).

PRD §7.10 says that a lab member who cannot write a project, because another curator holds
its lock, can still curate into a split file of their own, and §7.5 says that the owner
merges the human labels of those files back. The application reaches both through these
functions. Like [`tether.services.curation`][], they are plain functions and not registered
service commands, and they import the core only when they run (ADR-0100).

- [`create_personal_copy`][] makes the split file. It calls
  [`create_split_curation`][tether.project.lock.create_split_curation], which reads the
  locked project and never writes it, and then copies into the split the traces, movies and
  records that the curation view reads, so the split opens like any project. The copy does
  not take the ``/labels`` log, the ranker references of ``/models`` (the owner-curator
  saves the model, §7.5) or the lock takeover record of the locked project.
  [`suggested_copy_path`][] names a free file for it beside the project.
- [`preview`][] reports what a merge of one or more split files would write, before it
  writes: [`preview_merge`][tether.project.merge.preview_merge] classifies the files by the
  rules of the merge itself.
- [`curators_disagree`][] names the molecules where a curator's latest decision differs
  from the project's and the project has not decided again since: the molecules a merge
  left to the owner (PRD §7.5).
- [`merge_held`][] merges them with
  [`merge_labels`][tether.project.merge.merge_labels], under the lock that the application's
  session holds. It never retrains a model; it names each condition whose ranker model is
  referenced in ``/models`` and gained labels, so that the curator retrains it.

A file that is not a split of the open project is refused with the message of
[`check_split_source`][tether.project.merge.check_split_source].
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any

from tether.services.base import CommandFailed, RequestRefused

if TYPE_CHECKING:
    from collections.abc import Iterable, Sequence

    from tether.project.merge import MergePreview, MergeReport

__all__ = [
    "MergeOutcome",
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


def _copy_records(source: Path, destination: Path) -> int:
    """Copy into the new split what the curation view reads; return its molecule count."""
    import h5py  # noqa: PLC0415

    with h5py.File(source, "r") as src, h5py.File(destination, "r+") as dst:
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
        return int(dst["molecules"]["table"].shape[0])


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


def create_personal_copy(project_path: str | Path, destination: str | Path) -> PersonalCopy:
    """Make a split file of the locked ``project_path`` at ``destination`` to curate into.

    The locked project is only read. ``destination`` must be a new file and not the project.
    A copy that fails part of the way is removed, so no half-made file is left.

    Raises
    ------
    RequestRefused
        ``destination`` is the project or exists already, or the project cannot be read.
    CommandFailed
        The copy could not be written.
    """
    from tether.project.lock import LockError, create_split_curation  # noqa: PLC0415

    source = Path(project_path)
    target = Path(destination)
    if target.exists():
        if target.resolve() == source.resolve():
            raise RequestRefused(f"{target.name} is the locked project; choose another file")
        raise RequestRefused(
            f"{target.name} exists already; open it to go on curating in it, or choose a new name"
        )
    try:
        create_split_curation(source, target)
    except (KeyError, LockError) as exc:
        raise RequestRefused(f"cannot copy {source.name}: {exc}") from exc
    except FileExistsError:
        # Made by someone else since the check above: it is not ours to remove.
        raise RequestRefused(f"{target.name} exists already; choose a new name") from None
    except OSError as exc:
        target.unlink(missing_ok=True)
        raise CommandFailed(f"cannot write {target.name}: {exc}") from exc
    try:
        molecules = _copy_records(source, target)
    except (OSError, KeyError, ValueError, RuntimeError) as exc:
        target.unlink(missing_ok=True)
        raise CommandFailed(f"cannot write {target.name}: {exc}") from exc
    return PersonalCopy(path=target, source=source, molecules=molecules)


def preview(project_path: str | Path, sources: Sequence[str | Path]) -> tuple[MergePreview, ...]:
    """Report what a merge of ``sources`` into ``project_path`` would write; write nothing.

    Raises
    ------
    RequestRefused
        No file is given, a file is not a split of the project, or a file cannot be read.
    """
    from tether.project.merge import SplitSourceError, preview_merge  # noqa: PLC0415

    if not sources:
        raise RequestRefused("choose at least one split file")
    try:
        return preview_merge(project_path, sources)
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

    ``project`` is the application's session handle: it must hold the project's lock, and
    the lock is checked again before each file, so a lock taken over during the merge stops
    it before the next file. Each file is checked with
    [`check_split_source`][tether.project.merge.check_split_source] before any write.
    ``expected`` is the preview that the person confirmed. When it is given, the merge is
    previewed again first, and a file whose preview changed since then (a curator went on
    curating in it, or the project changed) stops the merge before any write. This check
    reads each file once before the merge reads it again, so a row written in that short
    interval is not caught.

    Raises
    ------
    RequestRefused
        A file is not a split of the project or cannot be read, or the preview is no longer
        ``expected``; nothing is written.
    CommandFailed
        The lock is no longer held, or a write failed. The files merged before it stay
        merged: each merge is append-only and a repeat of it adds nothing.
    """
    from tether.project.labels import read_labels  # noqa: PLC0415
    from tether.project.lock import LockError  # noqa: PLC0415
    from tether.project.merge import merge_labels  # noqa: PLC0415

    path = Path(project.path)
    fresh = preview(path, sources)
    if expected is not None and fresh != tuple(expected):
        changed = ", ".join(
            Path(now.source).name for now, seen in zip(fresh, expected, strict=False) if now != seen
        )
        raise RequestRefused(
            f"{changed or 'the files'} changed since the preview; nothing was written. "
            "Preview the merge again"
        )
    try:
        nonce = project._assert_held_lock()  # the session's own writer lock, never another's
        before = read_labels(path).shape[0]
    except (LockError, OSError) as exc:
        raise CommandFailed(f"cannot merge into {path.name}: {exc}") from exc
    reports: list[MergeReport] = []
    for source in sources:
        try:
            project._assert_held_lock(expected_nonce=nonce)
            reports.append(merge_labels(path, source))
        except (LockError, OSError, KeyError, ValueError, RuntimeError) as exc:
            raise CommandFailed(f"merge of {Path(source).name} failed: {exc}") from exc
    try:
        added = read_labels(path)[before:]
        conditions = {_text(c) for c in added["condition_id"]}
        retrain = _conditions_with_model(path, conditions)
    except (OSError, KeyError, ValueError):
        retrain = None
    return MergeOutcome(reports=tuple(reports), retrain_conditions=retrain)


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
    order in which split files are merged does not change the result. A split file in
    another folder with the project's own file name cannot be told apart from the owner:
    its rows count as the owner's. A curator who withdrew a decision (an un-reject) is not
    counted.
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
