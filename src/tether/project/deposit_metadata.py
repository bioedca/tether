# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""The deposit metadata record kept in the project, for the next deposit (#955, ADR-0166).

[`save_deposit_metadata`][] keeps a [`DepositMetadata`][tether.deposit.metadata.DepositMetadata]
in the project, and [`read_deposit_metadata`][] gives the last one saved, which the next
deposit proposes. A record is saved as it is, also with errors: the check
([`check_metadata`][tether.deposit.metadata.check_metadata]) runs before an upload.

**Where.** ``/settings/deposit_metadata`` is a lazily created, append-only compound dataset
under the frozen ``/settings`` container, as ``/settings/approvals`` is (ADR-0126), so the
skeleton and ``SCHEMA_VERSION`` do not change and a project from before it has no record. Each
row holds the record as JSON (``record``), the time it was saved (``saved_utc``, UTC, ISO
8601) and the version of the Tether that saved it (``app_version``). A save of the record that
the last row already holds adds no row. No function changes or removes a row.

**Names.** The record holds the names that the user enters as its authors, and no other.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING

from tether.deposit.metadata import DepositMetadata

if TYPE_CHECKING:
    from tether.project.core import Project

__all__ = ["SavedMetadata", "read_deposit_metadata", "save_deposit_metadata"]

_SETTINGS = "settings"
_DATASET = "deposit_metadata"
_FIELDS = ("record", "saved_utc", "app_version")


@dataclass(frozen=True)
class SavedMetadata:
    """A record as the project keeps it: the record, when it was saved, and by which Tether."""

    record: DepositMetadata
    saved_utc: str
    app_version: str


def _text(record: DepositMetadata) -> str:
    return json.dumps(record.to_dict(), sort_keys=True, ensure_ascii=False)


def _app_version() -> str:
    from tether.io.schema import _app_version as version  # noqa: PLC0415

    return version()


def _last_row(settings: object) -> dict[str, str] | None:
    if settings is None or _DATASET not in settings:  # type: ignore[operator]
        return None
    ds = settings[_DATASET]  # type: ignore[index]
    if ds.shape[0] == 0:
        return None
    raw = ds[ds.shape[0] - 1]
    return {
        name: raw[name].decode("utf-8") if isinstance(raw[name], bytes) else str(raw[name])
        for name in _FIELDS
    }


def _saved(row: dict[str, str]) -> SavedMetadata:
    try:
        record = DepositMetadata.from_dict(json.loads(row["record"]))
    except json.JSONDecodeError as exc:
        raise ValueError(f"{_DATASET}: the saved record is not JSON: {exc}") from exc
    return SavedMetadata(record=record, saved_utc=row["saved_utc"], app_version=row["app_version"])


def save_deposit_metadata(project: Project, record: DepositMetadata) -> SavedMetadata:
    """Keep ``record`` in ``project`` for the next deposit, and return it as saved.

    Needs a single-writer lock retained by ``project``. When the last saved record is equal
    to ``record``, nothing is written and the last saved one is returned.

    Raises
    ------
    tether.project.lock.LockedError
        If ``project`` does not hold the writer lock.
    """
    import h5py  # noqa: PLC0415
    import numpy as np  # noqa: PLC0415

    from tether.project import lock  # noqa: PLC0415

    nonce = project._assert_held_lock()
    held = project._held_lock
    assert held is not None  # established by _assert_held_lock
    text = _text(record)
    with lock.holding(project.path, held):
        project._assert_writable()
        with h5py.File(project.path, "r+") as f:
            project._assert_held_lock(expected_nonce=nonce)
            settings = f[_SETTINGS]
            last = _last_row(settings)
            if last is not None and last["record"] == text:
                return _saved(last)
            row = {
                "record": text,
                "saved_utc": datetime.now(UTC).isoformat(timespec="microseconds"),
                "app_version": _app_version(),
            }
            string = h5py.string_dtype(encoding="utf-8")
            dtype = np.dtype([(name, string) for name in _FIELDS])
            block = np.zeros(1, dtype=dtype)
            for name in _FIELDS:
                block[name][0] = row[name]
            if _DATASET not in settings:
                settings.create_dataset(_DATASET, shape=(0,), maxshape=(None,), dtype=dtype)
            ds = settings[_DATASET]
            n0 = ds.shape[0]
            ds.resize((n0 + 1,))
            try:
                ds[n0:] = block
            except BaseException:
                ds.resize((n0,))
                raise
    return SavedMetadata(record=record, saved_utc=row["saved_utc"], app_version=row["app_version"])


def read_deposit_metadata(path: str | Path) -> SavedMetadata | None:
    """Return the last record saved in the project at ``path``, or ``None`` (a read).

    Raises
    ------
    ValueError
        If the saved record cannot be read, for example one that a newer Tether saved.
    """
    import h5py  # noqa: PLC0415

    with h5py.File(path, "r") as f:
        last = _last_row(f.get(_SETTINGS))
    return None if last is None else _saved(last)
