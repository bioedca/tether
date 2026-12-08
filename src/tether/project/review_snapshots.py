# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""The review snapshot that *finish review* stores: CORRECTED_REVIEW to ANALYSIS_READY (#931).

G03: in CORRECTED_REVIEW a person reviews the bleach boundaries, the analysis windows and the
traces in corrected E, then *finish review [all dependencies current]* gives ANALYSIS_READY,
"an approved correction and a review snapshot" (PRD §7.2). The analysis sets of G04 freeze
on that point (#934). This module stores it:

* [`finish_review`][] stores one review snapshot and sends *finish review* by its actor, a
  person or a recipe policy (ADR-0102 §4). The snapshot names the correction version that is
  applied and the version of the label set, of the analysis windows and of the bleach
  boundaries it was finished on, each the SHA-256 of a canonical list over the molecules, and
  who finished and when.
* [`finish_review_refusal`][] says, with no lock, why the review cannot be finished now (a
  disabled control says what is missing, #898): the state is not CORRECTED_REVIEW, no
  correction version is applied, or the approved factor version or the applied correction
  version has a stale mark (ADR-0103).
* [`review_snapshot_in_force`][] returns the snapshot of the present ANALYSIS_READY, or
  ``None``.

**The identity.** The ``review_snapshot`` node of ADR-0103 is a content hash: "SHA-256 of the
correction version and of the label, analysis window and bleach frames of each molecule". The
label set is the ``curation_label`` and ``category`` of each ``/molecules`` row (the identity of
the ``curation_labels`` node), the windows are its ``analysis_window`` and the boundaries its
``bleach_frames``, each listed by ``molecule_id`` in sorted order. A later edit of a window, a
label or a category in ANALYSIS_READY takes G03's *edit analysis windows or curation* back to
CORRECTED_REVIEW (#928 for the windows, [`curation_edited_in`][
tether.project.correction_states.curation_edited_in] for the labels), and the snapshot stays
stored as the record of the review that ended.

**Stored, never changed.** ``/settings/review_snapshots`` is a lazily created, append-only
compound dataset under the frozen ``/settings`` container (ADR-0126), so ``SCHEMA_VERSION``
does not change and a project without it has no snapshot. Its ``by`` and ``actor`` columns
are the ones an anonymized export aliases for a person. The snapshot row is written first and
the transition second, in the file itself, as the curation writers order an audit row before
its change: a failed transition leaves at worst a snapshot that no transition names, which is
never in force. The single-writer lock must be held through the
[`Project`][tether.project.core.Project] handle; a read takes no lock.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING

import numpy as np

if TYPE_CHECKING:
    from collections.abc import Callable

    from tether.project.core import Project
    from tether.project.correction_states import Actor

__all__ = [
    "SNAPSHOTS_DTYPE",
    "ReviewSnapshot",
    "finish_review",
    "finish_review_refusal",
    "read_review_snapshots",
    "review_snapshot_in_force",
]

_SETTINGS = "settings"
_MOLECULES = "molecules"
_DATASET = "review_snapshots"


def _str() -> object:
    import h5py  # noqa: PLC0415

    return h5py.string_dtype(encoding="utf-8")


#: The row layout of ``/settings/review_snapshots``.
SNAPSHOTS_DTYPE = np.dtype(
    [
        ("snapshot", "<i8"),
        ("scope", _str()),
        ("snapshot_sha256", _str()),
        ("correction_version", "<i8"),
        ("labels_sha256", _str()),
        ("windows_sha256", _str()),
        ("boundaries_sha256", _str()),
        ("n_molecules", "<i8"),
        ("by", _str()),
        ("actor", _str()),
        ("timestamp", _str()),
        ("app_version", _str()),
    ]
)


@dataclass(frozen=True)
class ReviewSnapshot:
    """One stored review snapshot."""

    #: The number of the snapshot in the project: 1, 2, …
    snapshot: int
    scope: str
    #: The identity of the ``review_snapshot`` node (ADR-0103).
    snapshot_sha256: str
    #: The correction version the review was finished on (#929).
    correction_version: int
    #: The version of the label set: curation label and category of each molecule.
    labels_sha256: str
    #: The version of the analysis windows of the molecules.
    windows_sha256: str
    #: The version of the bleach boundaries of the molecules.
    boundaries_sha256: str
    n_molecules: int
    #: Who finished: a person or a recipe policy (ADR-0102 §4).
    finished_by: Actor
    #: When, an ISO-8601 UTC time.
    finished_at: str
    app_version: str


def _text(value: object) -> str:
    return value.decode("utf-8") if isinstance(value, bytes) else str(value)


def _sha256(document: object) -> str:
    text = json.dumps(document, sort_keys=True, separators=(",", ":"), allow_nan=False)
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _identity(f: object, correction_version: int) -> dict[str, object]:
    """Return the versions of the labels, windows and boundaries in the open file ``f``."""
    from tether.io.schema import TABLE  # noqa: PLC0415

    table = f[_MOLECULES][TABLE][()]  # type: ignore[index]
    rows = sorted(
        (
            _text(r["molecule_id"]),
            int(r["curation_label"]),
            _text(r["category"]),
            [int(v) for v in r["analysis_window"]],
            [int(v) for v in r["bleach_frames"]],
        )
        for r in table
    )
    labels = _sha256([[m, label, category] for m, label, category, _, _ in rows])
    windows = _sha256([[m, window] for m, _, _, window, _ in rows])
    boundaries = _sha256([[m, bleach] for m, _, _, _, bleach in rows])
    identity = {
        "correction_version": int(correction_version),
        "labels_sha256": labels,
        "windows_sha256": windows,
        "boundaries_sha256": boundaries,
    }
    return identity | {"snapshot_sha256": _sha256(identity), "n_molecules": len(rows)}


def _snapshot(row: np.void) -> ReviewSnapshot:
    from tether.project.correction_states import Actor  # noqa: PLC0415

    return ReviewSnapshot(
        snapshot=int(row["snapshot"]),
        scope=_text(row["scope"]),
        snapshot_sha256=_text(row["snapshot_sha256"]),
        correction_version=int(row["correction_version"]),
        labels_sha256=_text(row["labels_sha256"]),
        windows_sha256=_text(row["windows_sha256"]),
        boundaries_sha256=_text(row["boundaries_sha256"]),
        n_molecules=int(row["n_molecules"]),
        finished_by=Actor(_text(row["by"]), _text(row["actor"])),
        finished_at=_text(row["timestamp"]),
        app_version=_text(row["app_version"]),
    )


def _rows(f: object) -> np.ndarray:
    settings = f.get(_SETTINGS)  # type: ignore[attr-defined]
    if settings is None or _DATASET not in settings:
        return np.zeros(0, dtype=SNAPSHOTS_DTYPE)
    return settings[_DATASET][()]


def read_review_snapshots(path: str | Path) -> list[ReviewSnapshot]:
    """Return every stored review snapshot of the project at ``path``, oldest first (a read)."""
    import h5py  # noqa: PLC0415

    with h5py.File(path, "r") as f:
        rows = _rows(f)
    return [_snapshot(r) for r in rows]


def review_snapshot_in_force(path: str | Path) -> ReviewSnapshot | None:
    """Return the snapshot of the present ANALYSIS_READY, or ``None`` (a read).

    It is the snapshot that the last *finish review* names, while the project is still in
    ANALYSIS_READY. In every other state no review snapshot is in force.
    """
    from tether.project import correction_states as cs  # noqa: PLC0415

    status = cs.read_correction_state(path)
    last = status.last
    if (
        status.state is not cs.CorrectionState.ANALYSIS_READY
        or last is None
        or last.event is not cs.CorrectionEvent.FINISH_REVIEW
    ):
        return None
    named = str(last.detail.get("review_snapshot", ""))
    for snapshot in read_review_snapshots(path):
        if str(snapshot.snapshot) == named:
            return snapshot
    return None


def _applied_version(rows: list[dict[str, str]]) -> str:
    from tether.project import correction_states as cs  # noqa: PLC0415

    return cs._approved_versions(rows).get("correction_version", "")


def finish_review_refusal(path: str | Path) -> str | None:
    """Return why the review cannot be finished now, else ``None`` (a read, no lock).

    *finish review* needs the correction state CORRECTED_REVIEW, a correction version applied
    by *apply correction version* that still made the corrected E
    ([`applied_correction_version`][tether.project.correction_versions.applied_correction_version]),
    and no stale mark on the factor version that the last
    approval froze or on the correction version applied since (G03 "all dependencies
    current", ADR-0103). The text completes "… because …".
    """
    from tether.project import correction_states as cs  # noqa: PLC0415

    status, rows = cs._snapshot(path, cs.PROJECT_SCOPE)
    if status.state is not cs.CorrectionState.CORRECTED_REVIEW:
        return (
            f"the correction state is {status.state.value}, and a review is finished in "
            f"{cs.CorrectionState.CORRECTED_REVIEW.value}"
        )
    recorded = _applied_version(rows)
    if not recorded:
        return "no correction version is applied"
    # The transition log records the last *apply correction version*; a correction pass run
    # since, or a γ or leakage pass that rewrote the molecules, leaves the log as it was. The
    # snapshot names the version that made the corrected E, so it must still make it.
    from tether.project.correction_versions import applied_correction_version  # noqa: PLC0415

    if str(applied_correction_version(path)) != recorded:
        return (
            f"correction version {recorded} no longer makes the corrected E (a correction "
            "pass ran since it was applied); apply a correction version again"
        )
    ok, why = cs._dependencies_current(Path(path), rows)
    if not ok:
        return f"a dependency of the review is stale: {why}"
    return None


def finish_review(
    project: Project,
    actor: Actor,
    *,
    note: str = "",
    write_guard: Callable[[], None] | None = None,
) -> ReviewSnapshot:
    """Finish the review of ``project``: store a review snapshot and send *finish review*.

    In CORRECTED_REVIEW, with every dependency current ([`finish_review_refusal`][]), this
    appends the next snapshot to ``/settings/review_snapshots`` and sends *finish review* by
    ``actor``, naming the snapshot, to ANALYSIS_READY. Sent again right after it succeeded,
    it changes nothing and returns the snapshot in force. ``write_guard`` is the caller's
    check of its lock, run before each write.

    Raises
    ------
    tether.project.correction_states.CorrectionTransitionError
        Outside CORRECTED_REVIEW, before anything is written.
    tether.project.correction_states.CorrectionGuardError
        When no correction version is applied or a dependency is stale: nothing is written.
    tether.project.lock.LockedError
        If ``project`` does not hold the writer lock.
    """
    import h5py  # noqa: PLC0415

    from tether.project import correction_states as cs  # noqa: PLC0415
    from tether.project import lock  # noqa: PLC0415

    event = cs.CorrectionEvent.FINISH_REVIEW
    with cs._transition_lock(project.path):
        status, rows = cs._snapshot(project.path, cs.PROJECT_SCOPE)
        if status.state is not cs.CorrectionState.CORRECTED_REVIEW:
            if status.state is cs.CorrectionState.ANALYSIS_READY:
                in_force = review_snapshot_in_force(project.path)
                if in_force is not None:
                    return in_force
            raise cs.CorrectionTransitionError(
                f"the event {event.value!r} is not possible in the state {status.state}"
            )
        refusal = finish_review_refusal(project.path)
        if refusal is not None:
            raise cs.CorrectionGuardError(
                f"the event {event.value!r} in the state {status.state} needs "
                f"[all dependencies current]: {refusal}"
            )
        version = int(_applied_version(rows))
        epoch = cs._held_nonce(project)
        if write_guard is not None:
            write_guard()
        timestamp = datetime.now(UTC).isoformat(timespec="microseconds")
        with h5py.File(project.path, "r+") as f:
            if cs._held_nonce(project) != epoch:
                raise lock.LockedError(lock.read_lock(project.path), path=project.lock_path)
            identity = _identity(f, version)
            number = len(_rows(f)) + 1
            row = {
                "snapshot": number,
                "scope": cs.PROJECT_SCOPE,
                **identity,
                "by": actor.by,
                "actor": actor.name,
                "timestamp": timestamp,
                "app_version": _app_version(),
            }
            _append(f, row)
        if write_guard is not None:
            write_guard()
        text = f"review snapshot {number} finished on correction version {version}"
        cs.send_event(
            project,
            event,
            actor,
            correction_version=str(version),
            review_snapshot=str(number),
            note=f"{text}; {note}" if note.strip() else text,
        )
    return _snapshot(_block(row)[0])


def _block(row: dict[str, object]) -> np.ndarray:
    block = np.zeros(1, dtype=SNAPSHOTS_DTYPE)
    for name in SNAPSHOTS_DTYPE.names or ():
        block[name][0] = row[name]
    return block


def _append(f: object, row: dict[str, object]) -> None:
    """Append one row to ``/settings/review_snapshots`` of the open file, created on first use."""
    block = _block(row)
    settings = f[_SETTINGS]  # type: ignore[index]
    if _DATASET not in settings:
        settings.create_dataset(_DATASET, shape=(0,), maxshape=(None,), dtype=SNAPSHOTS_DTYPE)
    ds = settings[_DATASET]
    n0 = ds.shape[0]
    ds.resize((n0 + 1,))
    try:
        ds[n0:] = block
    except BaseException:
        ds.resize((n0,))
        raise


def _app_version() -> str:
    from tether.io.schema import _app_version as version  # noqa: PLC0415

    return version()
