# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""The record of each ranker seed until a saved model carries it (#1992, ADR-0182).

A seed from another condition writes its labels to ``/labels`` first, and the condition's
first model is fitted after that ([`tether.services.ranking_seed`][]). When that fit does not
finish, the labels stay in the project and the
[`SeedRecord`][tether.ml.persistence.SeedRecord] has no model to be in. This module keeps the
record in the project, so that the fit that uses the labels can record it, in this session or
in a later one.

``/settings/pending_seeds`` is a resizable compound dataset under the frozen ``/settings``
container, created by the first seed, with one row for each seed. That makes it additive
**data**: the frozen skeleton (ADR-0005) and ``SCHEMA_VERSION`` do not change, and a project
with no row reads as before. The ``state`` of a row is ``waiting`` until a saved model has the
record. Then it is ``recorded``, and each earlier waiting row of the same condition is
``replaced``, because a model has one seed record.

**Whose seed it is.** A row counts only while a label that this seed wrote is one that a fit
trains on. That is the latest provisional label of a molecule that has feature values, that
nobody has accepted or rejected, and that does not wait for a review after a re-extraction. The
row belongs to the condition that this molecule has **now**. So a row whose labels were never
written, or are not in this file, counts for no condition, and a corrected condition keeps its
seed. That is also so after a model of the old condition recorded it (#2464):
[`condition_seeds`][] reads the rows of every state, and [`pending_seeds`][] only those that
wait.

As for every module-level ``r+`` writer in this package, the single-writer ``.lock`` is the
caller's responsibility; [`holding_for_seed`][] holds it for a write.
"""

from __future__ import annotations

import json
from contextlib import contextmanager, nullcontext
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from collections.abc import Iterator

    import numpy as np

    from tether.ml.persistence import SeedRecord

__all__ = [
    "ConditionSeed",
    "add_pending_seed",
    "condition_seeds",
    "holding_for_seed",
    "pending_seeds",
    "settle_seed",
]

_SETTINGS = "settings"
_DATASET = "pending_seeds"

_WAITING = "waiting"
_RECORDED = "recorded"
_REPLACED = "replaced"

#: The stored code of [`SeedRecord.drifted`][tether.ml.persistence.SeedRecord]; ``None`` is a
#: drift check that could not run.
_DRIFTED_CODE: dict[bool | None, int] = {None: -1, False: 0, True: 1}


@dataclass(frozen=True)
class ConditionSeed:
    """A seed whose labels a fit of a condition would train on now ([`condition_seeds`][]).

    Attributes
    ----------
    record:
        The [`SeedRecord`][tether.ml.persistence.SeedRecord] of the seed.
    waiting:
        Whether no saved model has the record yet. ``False`` when a model has it, which can be
        the model of the condition before a correction (#2464), or when a newer seed of the
        same condition took its place.
    """

    record: SeedRecord
    waiting: bool


def _dtype() -> np.dtype:
    """Return the ``/settings/pending_seeds`` compound dtype (a ``/settings`` artifact)."""
    import h5py  # noqa: PLC0415
    import numpy as np  # noqa: PLC0415

    s = h5py.string_dtype(encoding="utf-8")
    return np.dtype(
        [
            ("condition_id", s),  # the condition that was seeded, as it was at the seed
            ("source_condition", s),
            ("source_path", s),
            ("source_sha256", s),
            ("n_labels", "<i8"),
            ("drifted", "i1"),  # 1 flagged, 0 not flagged, -1 the check could not run
            ("drifted_features", s),  # a JSON array of feature names
            ("alpha", "<f8"),
            ("override", "u1"),
            ("labeler", s),
            ("timestamp", s),  # the timestamp of the seed's /labels rows
            ("state", s),
            ("state_utc", s),  # when the state was set
            ("app_version", s),
        ]
    )


def _text(value: object) -> str:
    return value.decode("utf-8") if isinstance(value, bytes) else str(value)


def _rows(f: Any) -> np.ndarray | None:
    """Every stored row of the open file ``f``, or ``None`` when no seed left one."""
    settings = f.get(_SETTINGS)
    if settings is None or _DATASET not in settings:
        return None
    return settings[_DATASET][()]


@contextmanager
def holding_for_seed(project: Any) -> Iterator[None]:
    """Run a block of short writes while ``project`` provably holds its writer lock.

    The locks are those of a re-key, in its order: the transition lock of the file, then the
    lock's own guard ([`holding`][tether.project.lock.holding]). So a takeover waits until the
    block ends, and one that came first, also during the wait for the transition lock,
    refuses the block with [`LockedError`][tether.project.lock.LockedError] before it writes.
    """
    from tether.project import lock  # noqa: PLC0415
    from tether.project.correction_states import _transition_lock  # noqa: PLC0415

    with _transition_lock(project.path):
        project._assert_held_lock()
        with lock.holding(project.path, project._held_lock):
            yield


def add_pending_seed(path: str | Path, condition_id: str, record: SeedRecord) -> None:
    """Append ``record``, the seed of ``condition_id``, to the project at ``path`` as waiting.

    Call it before the seed's labels are written: a crash between the two leaves a row that
    counts for no condition, and never seed labels whose record is lost. A failed append gives
    the dataset back its length.
    """
    import h5py  # noqa: PLC0415
    import numpy as np  # noqa: PLC0415

    from tether import __version__  # noqa: PLC0415
    from tether.project.correction_states import _transition_lock  # noqa: PLC0415
    from tether.project.labels import _utc_now_iso  # noqa: PLC0415

    row = np.zeros(1, dtype=_dtype())
    row["condition_id"] = str(condition_id)
    row["source_condition"] = record.source_condition
    row["source_path"] = record.source_path
    row["source_sha256"] = record.source_sha256
    row["n_labels"] = record.n_labels
    row["drifted"] = _DRIFTED_CODE[record.drifted]
    row["drifted_features"] = json.dumps(list(record.drifted_features))
    row["alpha"] = record.alpha
    row["override"] = record.override
    row["labeler"] = record.labeler
    row["timestamp"] = record.timestamp
    row["state"] = _WAITING
    row["state_utc"] = _utc_now_iso()
    row["app_version"] = str(__version__)
    with _transition_lock(path), h5py.File(path, "r+") as f:
        settings = f[_SETTINGS]
        if _DATASET not in settings:
            settings.create_dataset(_DATASET, shape=(0,), maxshape=(None,), dtype=row.dtype)
        ds = settings[_DATASET]
        n0 = ds.shape[0]
        ds.resize((n0 + 1,))
        try:
            ds[n0:] = row
        except BaseException:
            ds.resize((n0,))  # never leave a blank row behind
            raise


def _record(row: np.void, project: Path) -> SeedRecord:
    from tether.ml.persistence import SeedRecord  # noqa: PLC0415

    code = int(row["drifted"])
    return SeedRecord(
        source_condition=_text(row["source_condition"]),
        source_path=_text(row["source_path"]),
        source_sha256=_text(row["source_sha256"]),
        project=str(project.absolute()),
        n_labels=int(row["n_labels"]),
        drifted=None if code < 0 else bool(code),
        drifted_features=tuple(json.loads(_text(row["drifted_features"]))),
        alpha=float(row["alpha"]),
        override=bool(row["override"]),
        labeler=_text(row["labeler"]),
        timestamp=_text(row["timestamp"]),
    )


def _seeded_conditions(f: Any, *, training: bool) -> dict[tuple[str, str] | None, set[str]]:
    """Return the conditions of the open file ``f`` that hold labels of each seed now.

    A seed is its timestamp and the condition that it seeded. A molecule counts for the seed
    that wrote its latest provisional label; with ``training``, only while a fit would train on
    that label, by the rule of [`tether.project.condition_model`][]: nobody has accepted or
    rejected the molecule, it does not wait for a review after a re-extraction, and it has
    feature values. A project with no feature table has no fit, so the last test is left out.
    """
    from tether.io.generations import pending_label_ids_in  # noqa: PLC0415
    from tether.io.schema import TABLE  # noqa: PLC0415
    from tether.project.labels import (  # noqa: PLC0415
        LABEL_SOURCE_CROSS_CONDITION,
        PROVISIONAL_LABEL_SOURCES,
        CurationLabel,
    )

    uncurated = int(CurationLabel.UNCURATED)
    # None is a clear, or a prior of another source.
    seed_of: dict[str, tuple[str, str] | None] = {}
    for row in f["labels"][TABLE][()]:
        source = _text(row["source"])
        if source in PROVISIONAL_LABEL_SOURCES:
            seeded = source == LABEL_SOURCE_CROSS_CONDITION and int(row["label_value"]) != uncurated
            seed_of[_text(row["molecule_key"])] = (
                (_text(row["timestamp"]), _text(row["condition_id"])) if seeded else None
            )
    held_out = pending_label_ids_in(f) if training else frozenset()
    features = f.get(f"features/{TABLE}") if training else None
    featured = None if features is None else {_text(mid) for mid in features["molecule_id"][:]}
    out: dict[tuple[str, str] | None, set[str]] = {}
    for row in f["molecules"][TABLE].fields(
        ["molecule_id", "molecule_key", "condition_id", "curation_label"]
    )[()]:
        mid = _text(row["molecule_id"])
        if training and (
            int(row["curation_label"]) != uncurated
            or mid in held_out
            or (featured is not None and mid not in featured)
        ):
            continue
        out.setdefault(seed_of.get(_text(row["molecule_key"])), set()).add(
            _text(row["condition_id"])
        )
    return out


def condition_seeds(path: str | Path, *, file: Any = None) -> dict[str, tuple[ConditionSeed, ...]]:
    """Return the seeds behind the labels of each condition at ``path`` (a read, no lock).

    The keys are the conditions that the seeded molecules have now, so a corrected condition has
    the seed of the old one, also after a model of the old condition recorded it (#2464). Only a
    seed with a label that a fit would train on counts. The first seed of a condition is the one
    that a model with no seed record takes: a waiting seed comes before one that a model has
    already, then a newer seed before an older one. ``project`` of each record is ``path``, the
    file that holds the labels, also when it was moved after the seed.

    ``file`` is the project at ``path`` when the caller has it open already: the seeds are then
    of the same state as what the caller reads from it (#2790). It stays open.
    """
    import h5py  # noqa: PLC0415

    with h5py.File(path, "r") if file is None else nullcontext(file) as f:
        rows = _rows(f)
        if rows is None:
            return {}
        conditions = _seeded_conditions(f, training=True)
    out: dict[str, list[ConditionSeed]] = {}
    for row in reversed(rows):  # the newest first
        seeded = (_text(row["timestamp"]), _text(row["condition_id"]))
        for cond in conditions.get(seeded, ()):
            seed = ConditionSeed(_record(row, Path(path)), _text(row["state"]) == _WAITING)
            out.setdefault(cond, []).append(seed)
    return {c: tuple(sorted(seeds, key=lambda s: not s.waiting)) for c, seeds in out.items()}


def pending_seeds(path: str | Path) -> dict[str, SeedRecord]:
    """Return the waiting seed of each condition of the project at ``path`` (a read, no lock).

    It is the first seed of [`condition_seeds`][] where no saved model has the record of that
    seed yet.
    """
    return {c: seeds[0].record for c, seeds in condition_seeds(path).items() if seeds[0].waiting}


def settle_seed(path: str | Path, condition_id: str, record: SeedRecord) -> bool:
    """Mark the waiting row of ``record`` as recorded, once a model of ``condition_id`` has it.

    The row is the one with the timestamp and the source model of ``record``. Each earlier
    waiting row of the same seeded condition becomes ``replaced``, unless a molecule of another
    condition than ``condition_id`` holds one of its labels now: a correction took that seed
    there, and it still waits. Returns whether a row changed; a project with no such row is not
    opened for writing.
    """
    import h5py  # noqa: PLC0415

    from tether.project.correction_states import _transition_lock  # noqa: PLC0415
    from tether.project.labels import _utc_now_iso  # noqa: PLC0415

    with _transition_lock(path):
        with h5py.File(path, "r") as f:
            rows = _rows(f)
            if rows is None:
                return False
            waiting = [i for i, row in enumerate(rows) if _text(row["state"]) == _WAITING]
            wanted = (record.timestamp, record.source_sha256)
            found = next(
                (
                    i
                    for i in waiting
                    if (_text(rows[i]["timestamp"]), _text(rows[i]["source_sha256"])) == wanted
                ),
                None,
            )
            if found is None:
                return False
            conditions = _seeded_conditions(f, training=False)
        now = _utc_now_iso()
        seeded = _text(rows[found]["condition_id"])
        for i in waiting:
            if i > found or _text(rows[i]["condition_id"]) != seeded:
                continue
            if i != found and conditions.get((_text(rows[i]["timestamp"]), seeded), set()) - {
                str(condition_id)
            }:
                continue
            rows[i]["state"] = _RECORDED if i == found else _REPLACED
            rows[i]["state_utc"] = now
        with h5py.File(path, "r+") as f:
            f[_SETTINGS][_DATASET][...] = rows
    return True
