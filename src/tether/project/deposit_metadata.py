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
HDF5 does not clear the space of a string that it frees, so [`save_deposit_metadata`][] writes
spaces over each old record. The new record is stored before the old one goes, so a save that
stops part way leaves one of the two, and the next save ends the work. A project saved before
this change can hold more rows. The next save writes over each of them and keeps one.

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
    """Return the last row with a record. A row that a save wrote over holds only spaces."""
    if settings is None or _DATASET not in settings:  # type: ignore[operator]
        return None
    ds = settings[_DATASET]  # type: ignore[index]
    for index in reversed(range(ds.shape[0])):
        raw = ds[index]
        row = {
            name: raw[name].decode("utf-8") if isinstance(raw[name], bytes) else str(raw[name])
            for name in _FIELDS
        }
        if row["record"].strip():
            return row
    return None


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


def _write_row(path: Path, index: int, row: dict[str, str]) -> None:
    """Write ``row`` at ``index``, and add the row when the dataset ends there.

    The file is opened for this row alone. HDF5 keeps strings in blocks, and it puts a new
    string into a block that it used since the file was opened and that has the space. So a
    row that is added gets a block of its own, and a row that is replaced uses only the block
    of its old text.
    """
    import h5py  # noqa: PLC0415

    with h5py.File(path, "r+") as f:
        ds = f[_SETTINGS][_DATASET]
        ds.resize((max(ds.shape[0], index + 1),))
        ds[index : index + 1] = _block(row)


def _write_over(path: Path, index: int) -> None:
    """Replace each string of row ``index`` with as many spaces.

    HDF5 frees a replaced string and moves the later strings of its block down, but it does not
    clear the space at the end. Spaces of the same length fill exactly that space, so no part
    of the old text stays, and no part of a string that moved.
    """
    import h5py  # noqa: PLC0415

    with h5py.File(path, "r") as f:
        raw = f[_SETTINGS][_DATASET][index]
        sizes = {name: len(raw[name]) for name in _FIELDS}
    _write_row(path, index, {name: " " * size for name, size in sizes.items()})


def save_deposit_metadata(project: Project, record: DepositMetadata) -> SavedMetadata:
    """Keep ``record`` in ``project`` for the next deposit, and return it as saved.

    Needs a single-writer lock retained by ``project``. The record replaces the one saved
    before, and no text of an earlier record stays in the bytes of the project file. When the
    project holds only a record that is equal to ``record``, nothing is written and the saved
    one is returned. A save that fails, for example because a viewer opened the file, leaves
    ``record`` or the one saved before as the last record. The next save removes the rest.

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
            if _DATASET not in settings:
                dtype = _block(dict.fromkeys(_FIELDS, "")).dtype
                settings.create_dataset(_DATASET, shape=(0,), maxshape=(None,), dtype=dtype)
            n_rows = settings[_DATASET].shape[0]
            row = _last_row(settings)
        if row is None or row["record"] != text:
            row = {
                "record": text,
                "saved_utc": datetime.now(UTC).isoformat(timespec="microseconds"),
                "app_version": _app_version(),
            }
        elif n_rows == 1:
            return _saved(row)
        # First the record goes in a row of its own at the end. From then on, each step leaves
        # it as the last row with text, so a save that stops at any step loses nothing.
        _write_row(project.path, n_rows, row)
        for index in range(n_rows):
            _write_over(project.path, index)
        if n_rows:
            _write_row(project.path, 0, row)
            _write_over(project.path, n_rows)
            with h5py.File(project.path, "r+") as f:
                f[_SETTINGS][_DATASET].resize((1,))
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
