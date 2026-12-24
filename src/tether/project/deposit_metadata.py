# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""The deposit metadata record kept in the project, for the next deposit (#955, ADR-0166).

[`save_deposit_metadata`][] keeps a [`DepositMetadata`][tether.deposit.metadata.DepositMetadata]
in the project, and [`read_deposit_metadata`][] gives the last one saved, which the next
deposit proposes. A record is saved as it is, also with errors: the check
([`check_metadata`][tether.deposit.metadata.check_metadata]) runs before an upload.

**Where.** ``/settings/deposit_metadata`` is a lazily created compound dataset under the frozen
``/settings`` container (ADR-0126), so the skeleton and ``SCHEMA_VERSION`` do not change and a
project from before it has no record. Its one row holds the record as JSON (``record``), the
time it was saved (``saved_utc``, UTC, ISO 8601) and the version of the Tether that saved it
(``app_version``).

**Only the last record.** A save replaces the row, as ``/settings/jobs`` is changed in place, so
a project and the packages made from it do not keep an author whom the user removed (#1989).
HDF5 does not clear the space of a string that it replaces, so [`save_deposit_metadata`][] first
writes spaces over the old record. A project saved before this change can hold more rows. The
next save writes over each of them and keeps one.

**Names.** The record holds the names that the user enters as its authors, and no other. A copy
for sharing with ``curator_alias`` leaves the record out
([`export_subset_tether`][tether.project.export.export_subset_tether]).
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING

from tether.deposit.metadata import DepositMetadata

if TYPE_CHECKING:
    import numpy as np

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
    row = {
        name: raw[name].decode("utf-8") if isinstance(raw[name], bytes) else str(raw[name])
        for name in _FIELDS
    }
    # Spaces alone are what a save that was killed part way leaves.
    return row if row["record"].strip() else None


def _saved(row: dict[str, str]) -> SavedMetadata:
    try:
        record = DepositMetadata.from_dict(json.loads(row["record"]))
    except json.JSONDecodeError as exc:
        raise ValueError(f"{_DATASET}: the saved record is not JSON: {exc}") from exc
    return SavedMetadata(record=record, saved_utc=row["saved_utc"], app_version=row["app_version"])


def _block(row: dict[str, str]) -> np.ndarray:
    """``row`` as a one-row array of the dataset's type."""
    import h5py  # noqa: PLC0415
    import numpy as np  # noqa: PLC0415

    string = h5py.string_dtype(encoding="utf-8")
    block = np.zeros(1, dtype=np.dtype([(name, string) for name in _FIELDS]))
    for name in _FIELDS:
        block[name][0] = row[name]
    return block


def _write_over(path: Path, index: int) -> None:
    """Replace the record of row ``index`` with as many spaces, and put them on the disk.

    HDF5 frees a replaced string but does not clear its bytes. Spaces of the same length go into
    the space that the old string just left, and so cover all of it. Two conditions make that
    sure. The file is opened for this row alone, because HDF5 fills the free space of the
    string blocks that it used last. The spaces are on the disk before the next change, because
    HDF5 does not write a block that a later change empties.
    """
    import h5py  # noqa: PLC0415

    with h5py.File(path, "r+") as f:
        ds = f[_SETTINGS][_DATASET]
        size = len(ds.fields("record")[index])
        ds[index : index + 1] = _block({**dict.fromkeys(_FIELDS, ""), "record": " " * size})
        f.flush()


def _write_only_row(path: Path, row: dict[str, str]) -> None:
    """Make ``row`` the one row of the dataset, after the old rows were written over."""
    import h5py  # noqa: PLC0415

    with h5py.File(path, "r+") as f:
        ds = f[_SETTINGS][_DATASET]
        ds.resize((max(ds.shape[0], 1),))
        ds[0:1] = _block(row)
        ds.resize((1,))


def save_deposit_metadata(project: Project, record: DepositMetadata) -> SavedMetadata:
    """Keep ``record`` in ``project`` for the next deposit, and return it as saved.

    Needs a single-writer lock retained by ``project``. The record replaces the one saved
    before, and no text of an earlier record stays in the bytes of the project file. When the
    project holds only a record that is equal to ``record``, nothing is written and the saved
    one is returned. When a save fails, the last saved record is put back.

    Raises
    ------
    tether.project.lock.LockedError
        If ``project`` does not hold the writer lock.
    """
    import h5py  # noqa: PLC0415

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
            if _DATASET not in settings:
                dtype = _block(dict.fromkeys(_FIELDS, "")).dtype
                settings.create_dataset(_DATASET, shape=(0,), maxshape=(None,), dtype=dtype)
            n_rows = settings[_DATASET].shape[0]
        if last is not None and last["record"] == text:
            if n_rows == 1:
                return _saved(last)
            row = last  # rows from before #1989: keep this one, with its own time
        else:
            row = {
                "record": text,
                "saved_utc": datetime.now(UTC).isoformat(timespec="microseconds"),
                "app_version": _app_version(),
            }
        try:
            for index in range(n_rows):
                _write_over(project.path, index)
            _write_only_row(project.path, row)
        except BaseException:
            if last is not None:
                with h5py.File(project.path, "r+") as f:
                    f[_SETTINGS][_DATASET][n_rows - 1 : n_rows] = _block(last)
            raise
    return _saved(row)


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
