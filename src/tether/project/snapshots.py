# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""Result snapshots: what was exported, from which data and which fit (#943, PRD §7.7).

A result snapshot is the record of one exported figure. The project that owns the analysis
set stores it (ADR-0178). [`tether.services.snapshots.export_result`][] writes the files and
the snapshot together, and it is the one caller of [`save_result_snapshot`][].

* **Lineage.** A [`ResultSnapshot`][] names the version of the analysis set, the molecules
  read for each series, and each fit that the figure drew ([`DrawnFit`][]). So
  [`ResultSnapshot.molecules`][] gives the trace ids and the analysis windows, and
  [`ResultSnapshot.analysis_set`][] the correction version of each project.
* **Content.** It holds the plot recipe, the footer text, the data tables, and the name, the
  size and the SHA-256 of each file. The tables are in the project, so a result stays
  readable when its files are gone.
* **Versions.** The version is a counter of the project that is never reused (ADR-0103). A
  second export of the same recipe on the same set has the same ``snapshot_id`` and the next
  version.
* **Stale.** A snapshot records its analysis-set version and its fits as inputs
  ([`tether.project.jobs`][]). A new version of the set marks the snapshot stale (edge 24 of
  ADR-0103), and so does a new fit with the name of a drawn fit in the same project (edge 25).
  It stays readable, and [`ResultSnapshot.stale`][] has the mark.
* **Compared.** A mark is only a cache (ADR-0103). [`check_result_snapshots`][] compares the set
  version and the fits of a snapshot with the projects as they are now (#2657). So it also finds
  an edit that writes no mark, such as a new analysis window, and the undo of that edit.
* **Copies of some molecules.** [`export_subset_tether`][tether.project.export.export_subset_tether]
  copies each snapshot, but not the tables of a figure that read a molecule the copy does not
  have ([`tables_to_leave_out`][]).

**Stored, never changed.** ``/settings/result_snapshots`` is an append-only compound dataset,
and ``/settings/result_snapshot_tables`` has one group of tables for each snapshot. Both are
created on first use, so ``SCHEMA_VERSION`` does not change. A read checks each SHA-256.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Callable, Collection, Iterable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import TYPE_CHECKING, Any

import numpy as np

from tether.project.analysis_sets import (
    _UNREADABLE,
    OWNER,
    AnalysisSetVersion,
    FrozenMolecule,
    ProjectLink,
    _append,
    _canonical,
    _identity,
    _instance,
    _not_linked,
    _rows,
    _sha256,
    _text,
    read_analysis_set_version,
    read_analysis_set_versions,
    read_project_links,
)
from tether.project.correction_states import Actor

if TYPE_CHECKING:
    import h5py

    from tether.project.core import Project
    from tether.project.jobs import StaleMark

__all__ = [
    "DrawnFit",
    "ResultSnapshot",
    "SnapshotCheck",
    "SnapshotFile",
    "SnapshotSeries",
    "check_result_snapshots",
    "fit_identity",
    "read_drawn_fit",
    "read_result_snapshot",
    "read_result_snapshots",
    "result_instances",
    "save_result_snapshot",
    "tables_to_leave_out",
]

_NODE = "result_snapshot"
_SET_NODE = "analysis_set_version"
_FIT_NODE = "fit"
_SETTINGS = "settings"
_SNAPSHOTS = "result_snapshots"
_TABLES = "result_snapshot_tables"


def _dtype() -> np.dtype:
    import h5py  # noqa: PLC0415

    text = h5py.string_dtype(encoding="utf-8")
    texts = ("snapshot_id", "document", "document_sha256", "by", "actor", "timestamp")
    return np.dtype([("version", "<i8"), *((name, text) for name in (*texts, "app_version"))])


#: The row layout of ``/settings/result_snapshots``: one row for each snapshot.
SNAPSHOTS_DTYPE = _dtype()


@dataclass(frozen=True)
class DrawnFit:
    """A fit that a figure drew, as it was then."""

    #: The project that holds the fit, by its reference in the analysis set.
    project: str
    model_name: str
    model_type: str
    nstates: int
    intensity_quantity: str
    #: When the fit was made. A new fit with the same model name has another time.
    created_utc: str
    app_version: str
    #: SHA-256 of the ``[molecule_id, input_provenance_hash]`` pairs of the fit, sorted.
    inputs_sha256: str
    #: The identity of the ``fit`` node of ADR-0103: the inputs, the family, the number of
    #: states and how it was selected.
    sha256: str

    @property
    def instance(self) -> str:
        """The instance id of the fit in the dependency graph (ADR-0103)."""
        return self.model_name if self.project == OWNER else f"{self.project}/{self.model_name}"


@dataclass(frozen=True)
class SnapshotFile:
    """A file that the export wrote. ``file`` is its name, with no folder."""

    file: str
    size: int
    sha256: str

    @classmethod
    def of(cls, path: Path) -> SnapshotFile:
        """Describe the file at ``path``."""
        data = path.read_bytes()
        return cls(path.name, len(data), hashlib.sha256(data).hexdigest())


@dataclass(frozen=True)
class SnapshotSeries:
    """One series of the figure: its label and the ``molecule_id`` of each molecule read."""

    label: str
    molecule_ids: tuple[str, ...]


@dataclass(frozen=True)
class ResultSnapshot:
    """One stored result snapshot."""

    snapshot_id: str
    version: int
    set_id: str
    set_version: int
    set_sha256: str
    #: Each fit that the figure drew. Empty when the plot reads no fit.
    fits: tuple[DrawnFit, ...]
    #: What to draw: the plot, the project (by its reference in the analysis set), the series,
    #: the model, the states, the E and the settings that are not the defaults.
    recipe: Mapping[str, Any]
    #: The display settings that the figure was drawn with, the defaults included.
    settings: Mapping[str, Any]
    series: tuple[SnapshotSeries, ...]
    #: The data tables by name. [`table`][] returns the content of one.
    tables: Mapping[str, SnapshotFile]
    #: The figure files by format.
    figures: Mapping[str, SnapshotFile]
    #: The provenance file of the export.
    provenance: SnapshotFile
    #: The full default footer. The figure can show another text, ``settings["footer"]`` (#946).
    footer: str
    #: The time that the figure and its files carry.
    created_utc: str
    sha256: str
    saved_by: Actor
    saved_at: str
    app_version: str
    #: The stored stale mark, or ``None``. [`check_result_snapshots`][] also compares the data.
    stale: StaleMark | None
    owner_path: Path = field(repr=False)
    #: The stored JSON text of the snapshot, which ``sha256`` is the checksum of.
    document: str = field(repr=False)

    @property
    def instance(self) -> str:
        """The instance id of the snapshot in the dependency graph (ADR-0103)."""
        return _instance(self.snapshot_id, self.version)

    @property
    def identity(self) -> str:
        """The identity of the snapshot in the dependency graph: its version and SHA-256."""
        return _identity(self.version, self.sha256)

    def analysis_set(self) -> AnalysisSetVersion:
        """Return the version of the analysis set that the figure was made from (a read)."""
        return read_analysis_set_version(self.owner_path, self.set_id, self.set_version)

    def molecules(self) -> tuple[FrozenMolecule, ...]:
        """Return each molecule read for the figure, with its analysis window (a read)."""
        read = {i for s in self.series for i in s.molecule_ids}
        return tuple(
            m
            for m in self.analysis_set().molecules
            if m.project == self.recipe["project"] and m.molecule_id in read
        )

    def elsewhere(self) -> tuple[int | None, ...]:
        """Return how many molecules of each series the figure left out for their project (a read).

        A figure reads one project, and an analysis set can have molecules in others (#2623). The
        numbers come from the version of the set, in the order of [`ResultSnapshot.series`][], so
        a snapshot that was stored before Tether said this has them too.

        A snapshot names a series of the version by its label. In a version that was frozen before
        #2632, a group can have the label of a condition. The molecules that were read tell which
        of the two it was. When none was read and the two have different numbers, the number is
        not known, and it is ``None``.
        """
        version = self.analysis_set()
        counts: list[int | None] = []
        for drawn, series in zip(self.recipe["series"], self.series, strict=True):
            named = [version.molecules]
            if drawn["of"] is not None:
                named = [part.molecules for part in version.series() if part.label == drawn["of"]]
            read = set(series.molecule_ids)
            matches = []
            for rows in named:
                here = [m.molecule_id for m in rows if m.project == self.recipe["project"]]
                matches.append((len(read.intersection(here)), len(rows) - len(here)))
            best = {n for n_read, n in matches if n_read == max(matches)[0]}
            counts.append(best.pop() if len(best) == 1 else None)
        return tuple(counts)

    def table(self, name: str) -> str:
        """Return the content of the data table ``name``, as the CSV file has it (a read).

        Raises
        ------
        KeyError
            The snapshot has no table ``name``, or this project is a copy of some molecules
            that leaves the table out ([`tables_to_leave_out`][]).
        ValueError
            The stored table does not match its SHA-256.
        """
        import h5py  # noqa: PLC0415

        expected = self.tables[name].sha256
        with h5py.File(self.owner_path, "r") as f:
            stored = f[_SETTINGS][_TABLES].get(f"v{self.version}")
            if stored is None:
                raise KeyError(
                    f"the table {name!r} of result snapshot {self.version} is not in "
                    f"{self.owner_path.name}: the figure has molecules that this copy of the "
                    "project does not have"
                )
            data = stored[name][()].tobytes()
        if hashlib.sha256(data).hexdigest() != expected:
            raise ValueError(
                f"the table {name!r} of result snapshot {self.version} does not match its "
                "SHA-256: the stored table was changed"
            )
        return data.decode("utf-8")


@dataclass(frozen=True)
class SnapshotCheck:
    """What [`check_result_snapshots`][] found for one snapshot."""

    #: Each reason that the snapshot is stale. Empty for a current one.
    stale: tuple[str, ...] = ()
    #: Why a part of the lineage could not be compared, for example a project that is offline.
    not_checked: tuple[str, ...] = ()


def fit_identity(
    *,
    model_type: str,
    nstates: int,
    selected_by: str,
    intensity_quantity: str,
    molecule_ids: Sequence[str],
    input_hashes: Sequence[str],
) -> tuple[str, str]:
    """Return ``DrawnFit.inputs_sha256`` and ``DrawnFit.sha256`` of a fit with these values.

    The writer of a fit uses it for a fit that is not stored yet, and [`read_drawn_fit`][] for
    a stored one (#2323). ``molecule_ids`` and ``input_hashes`` have one entry for each
    molecule, in the same order.
    """
    pairs = sorted([i, h] for i, h in zip(molecule_ids, input_hashes, strict=True))
    inputs = _sha256(_canonical(pairs))
    identity = {
        "type": model_type,
        "nstates": int(nstates),
        "nstates_selected_by": selected_by,
        "intensity_quantity": intensity_quantity,
        "inputs_sha256": inputs,
    }
    return inputs, _sha256(_canonical(identity))


def read_drawn_fit(path: str | Path, model_name: str, *, project: str = OWNER) -> DrawnFit:
    """Describe the fit ``model_name`` of the project at ``path`` as it is now (a read).

    ``project`` is the reference of that project in the analysis set. Raises ``KeyError``
    when the project has no such fit.
    """
    import h5py  # noqa: PLC0415

    from tether.project.idealize import _model_group, _read_stamp  # noqa: PLC0415

    with h5py.File(path, "r") as f:
        group = _model_group(f, model_name, path)
        stamp = _read_stamp(group)
        attrs = {k: _text(group.attrs.get(k, "")) for k in ("type", "created_utc", "app_version")}
        selected_by = _text(group.attrs.get("nstates_selected_by", "fixed"))
        nstates = int(group.attrs["nstates"])
    inputs, sha256 = fit_identity(
        model_type=attrs["type"],
        nstates=nstates,
        selected_by=selected_by,
        intensity_quantity=stamp.intensity_quantity,
        molecule_ids=stamp.molecule_ids,
        input_hashes=stamp.input_hashes,
    )
    return DrawnFit(
        project=project,
        model_name=model_name,
        model_type=attrs["type"],
        nstates=nstates,
        intensity_quantity=stamp.intensity_quantity,
        created_utc=attrs["created_utc"],
        app_version=attrs["app_version"],
        inputs_sha256=inputs,
        sha256=sha256,
    )


def _snapshot(row: np.void, path: Path, marks: Mapping[str, StaleMark]) -> ResultSnapshot:
    text, sha256 = _text(row["document"]), _text(row["document_sha256"])
    snapshot_id, number = _text(row["snapshot_id"]), int(row["version"])
    if _sha256(text) != sha256:
        raise ValueError(
            f"result snapshot {number} does not match its SHA-256: the stored snapshot was changed"
        )
    doc = json.loads(text)
    return ResultSnapshot(
        snapshot_id=snapshot_id,
        version=number,
        set_id=doc["analysis_set"]["set_id"],
        set_version=doc["analysis_set"]["version"],
        set_sha256=doc["analysis_set"]["sha256"],
        fits=tuple(DrawnFit(**fit) for fit in doc["fits"]),
        recipe=doc["recipe"],
        settings=doc["settings"],
        series=tuple(SnapshotSeries(s["label"], tuple(s["molecule_ids"])) for s in doc["series"]),
        tables={name: SnapshotFile(**file) for name, file in doc["tables"].items()},
        figures={fmt: SnapshotFile(**file) for fmt, file in doc["figures"].items()},
        provenance=SnapshotFile(**doc["provenance"]),
        footer=doc["footer"],
        created_utc=doc["created_utc"],
        sha256=sha256,
        saved_by=Actor(_text(row["by"]), _text(row["actor"])),
        saved_at=_text(row["timestamp"]),
        app_version=_text(row["app_version"]),
        stale=marks.get(_instance(snapshot_id, number)),
        owner_path=path,
        document=text,
    )


def read_result_snapshots(path: str | Path) -> list[ResultSnapshot]:
    """Return each result snapshot of the project at ``path``, oldest first (a read).

    A stale snapshot is in the list too, with its mark. Raises ``ValueError`` when a snapshot
    does not match its stored SHA-256.
    """
    from tether.project.jobs import read_stale_marks  # noqa: PLC0415

    rows = _rows(path, _SNAPSHOTS, SNAPSHOTS_DTYPE)
    if not len(rows):
        return []
    marks: dict[str, StaleMark] = {}
    for mark in read_stale_marks(path):
        if mark.node == _NODE:
            marks.setdefault(mark.instance, mark)
    return [_snapshot(row, Path(path), marks) for row in rows]


def read_result_snapshot(path: str | Path, version: int) -> ResultSnapshot:
    """Return the result snapshot ``version``; raise ``KeyError`` when there is none (a read)."""
    for snapshot in read_result_snapshots(path):
        if snapshot.version == version:
            return snapshot
    raise KeyError(f"the project has no result snapshot {version}")


def check_result_snapshots(
    path: str | Path,
    snapshots: Iterable[ResultSnapshot],
    *,
    stale_molecules: Mapping[str, int] | None = None,
) -> dict[int, SnapshotCheck]:
    """Compare ``snapshots`` of the project at ``path`` with the data now, by version (a read).

    A snapshot with a stored mark is stale for the event of the mark, and is not compared. Any
    other one is stale when its set version does not describe the data of each project of the set
    (edge 24 of ADR-0103, with what makes the version stale), or when a fit that it drew is stale
    or is not there any more (edge 25). A project that cannot be read makes no snapshot stale:
    ``not_checked`` names it.

    ``stale_molecules`` gives the number of stale molecules of models of this project that the
    caller has counted, by name, so their traces are not read again.
    """
    path = Path(path)
    links = read_project_links(path)
    versions: dict[tuple[str, int], SnapshotCheck] = {}
    fits: dict[DrawnFit, SnapshotCheck] = {}
    out = {}
    for snapshot in snapshots:
        if snapshot.stale is not None:
            out[snapshot.version] = SnapshotCheck((snapshot.stale.event,))
            continue
        made_from = (snapshot.set_id, snapshot.set_version)
        if made_from not in versions:
            versions[made_from] = _compared_version(snapshot)
        for fit in snapshot.fits:
            if fit not in fits:
                fits[fit] = _compared_fit(path, fit, links, stale_molecules or {})
        found = [versions[made_from], *(fits[fit] for fit in snapshot.fits)]
        out[snapshot.version] = SnapshotCheck(
            tuple(dict.fromkeys(why for check in found for why in check.stale)),
            tuple(dict.fromkeys(why for check in found for why in check.not_checked)),
        )
    return out


def _compared_version(snapshot: ResultSnapshot) -> SnapshotCheck:
    """Compare the set version of ``snapshot`` with the data of each project of the set."""
    try:
        changed, unread = snapshot.analysis_set().compare()
    except _UNREADABLE as exc:  # a version that was changed by hand, or is not there
        return SnapshotCheck(not_checked=(str(exc.args[0] if exc.args else exc),))
    if not changed:
        return SnapshotCheck(not_checked=unread)
    since = f"the data changed after version {snapshot.set_version} of the analysis set was frozen"
    return SnapshotCheck((f"{since}: {'; '.join(changed)}",), unread)


def _compared_fit(
    owner: Path, fit: DrawnFit, links: Mapping[str, ProjectLink], counted: Mapping[str, int]
) -> SnapshotCheck:
    """Compare ``fit`` with the fit of its name now, and that one with the molecules it read."""
    from tether.project.idealize import read_staleness_stamp, stale_row_ids  # noqa: PLC0415
    from tether.project.scan_active import is_active_model_name  # noqa: PLC0415

    path, name, label = owner, "this project", f"the fit {fit.model_name}"
    try:
        if fit.project != OWNER:
            path = links[fit.project].path
            name = path.name
            label += f" of {name}"
            why = _not_linked(links[fit.project])
            if why is not None:
                return SnapshotCheck(not_checked=(f"{name} {why}",))
        try:
            now = read_drawn_fit(path, fit.model_name, project=fit.project)
        except KeyError:
            if _has_fit(path, fit.model_name):  # the fit is there, but a part of it is missing
                raise
            return SnapshotCheck((f"{label} is not there any more",))
        if now.sha256 != fit.sha256:
            # A new fit in a linked project is not shown: docs/reference/exports.md says so.
            return SnapshotCheck((f"{label} was replaced",) if fit.project == OWNER else ())
        if is_active_model_name(fit.model_name):
            changed, unread = _compared_candidate(path, fit.model_name, name)
        else:
            stamp = read_staleness_stamp(path, fit.model_name)
            n = counted.get(fit.model_name) if fit.project == OWNER else None
            n = len(stale_row_ids(path, stamp)) if n is None else n
            total = len(stamp.molecule_ids)
            changed = [f"{n} of {total} molecule(s) changed since the fit"] if n else []
            unread = []
    except _UNREADABLE as exc:
        return SnapshotCheck(not_checked=(f"{name} cannot be read ({exc})",))
    stale = (f"{label} is stale: {'; '.join(changed)}",) if changed else ()
    return SnapshotCheck(stale, tuple(unread))


def _has_fit(path: Path, model_name: str) -> bool:
    import h5py  # noqa: PLC0415

    from tether.project.idealize import IDEALIZATION_GROUP  # noqa: PLC0415
    from tether.project.scan_active import is_active_model_name  # noqa: PLC0415

    parent = _SETTINGS if is_active_model_name(model_name) else IDEALIZATION_GROUP
    with h5py.File(path, "r") as f:
        return f"{parent}/{model_name}" in f


def _compared_candidate(path: Path, instance: str, here: str) -> tuple[list[str], list[str]]:
    """Say what changed since a fit of a model scan, and why a project was not compared.

    The rules are those of [`tether.project.scan.stale_reasons`][]: a later version of the set of
    the candidate, a stale mark on it, or a molecule that changed. That function gives the two as
    one list, because such a candidate is refused for either. The molecules of one fit can be in
    several projects, and ``here`` names the one at ``path``.
    """
    from tether.project.jobs import read_stale_marks  # noqa: PLC0415
    from tether.project.scan import _changed, _open_store, read_scan_candidates  # noqa: PLC0415

    (candidate,) = (c for c in read_scan_candidates(path) if c.instance == instance)
    links = read_project_links(path)
    rows: dict[str, list[tuple[str, str]]] = {}
    for ref, molecule_id, input_hash in candidate.molecules:
        rows.setdefault(ref, []).append((molecule_id, input_hash))
    changed: list[str] = []
    unread: list[str] = []
    try:
        versions = read_analysis_set_versions(path, candidate.set_id)
        latest = versions[-1].version if versions else candidate.version
        marks = {m.instance: m.event for m in read_stale_marks(path) if m.node == _FIT_NODE}
        if latest != candidate.version:
            changed.append(f"its analysis set has version {latest}, not {candidate.version}")
        elif instance in marks:
            changed.append(marks[instance])
    except _UNREADABLE as exc:  # a damaged version does not hide a change of a molecule
        unread.append(f"the analysis set of the fit {instance} cannot be read ({exc})")
    for ref, pairs in rows.items():
        try:
            name, data = _open_store(path, ref, links, {i for i, _ in pairs})
            found = _changed((here if ref == OWNER else name, data), pairs)
            (unread if isinstance(data, str) else changed).extend(found)
        except _UNREADABLE as exc:  # a damaged project does not hide a change in another one
            name = links[ref].path.name if ref in links else here
            unread.append(f"{name} cannot be read ({exc})")
    return changed, unread


def result_instances(path: str | Path) -> tuple[str, ...]:
    """Return the instance id of each result snapshot, oldest first, with no check (a read)."""
    rows = _rows(path, _SNAPSHOTS, SNAPSHOTS_DTYPE)
    return tuple(_instance(_text(r["snapshot_id"]), int(r["version"])) for r in rows)


def tables_to_leave_out(f: h5py.File, molecule_ids: Collection[str]) -> frozenset[str]:
    """Name the tables of ``f`` that a copy with only ``molecule_ids`` does not get.

    A data table holds values of each molecule that its figure read. So a copy gets the tables
    of a snapshot only when it has all of them, and the snapshot itself says which they are.
    The tables of a snapshot that does not match its SHA-256 are left out too. Returns the
    HDF5 path of each group of tables.
    """
    settings = f.get(_SETTINGS, {})
    copied = set()
    for row in settings[_SNAPSHOTS][()] if _SNAPSHOTS in settings else ():
        text = _text(row["document"])
        if _sha256(text) == _text(row["document_sha256"]):
            read = {i for s in json.loads(text)["series"] for i in s["molecule_ids"]}
            if read and read.issubset(molecule_ids):
                copied.add(f"v{int(row['version'])}")
    return frozenset(
        f"/{_SETTINGS}/{_TABLES}/{group}"
        for group in settings.get(_TABLES, ())
        if group not in copied
    )


def save_result_snapshot(
    project: Project,
    version: AnalysisSetVersion,
    actor: Actor,
    *,
    fits: Sequence[DrawnFit],
    recipe: Mapping[str, Any],
    settings: Mapping[str, Any],
    series: Sequence[SnapshotSeries],
    tables: Mapping[str, Path],
    figures: Mapping[str, Path],
    provenance: Path,
    footer: str,
    created_utc: str,
    write_guard: Callable[[], None] | None = None,
) -> ResultSnapshot:
    """Store the next result snapshot of ``project``, the owner of ``version``.

    ``recipe`` names the drawn project under ``"project"``, by its reference. ``tables`` and
    ``figures`` are the files of the export, and the tables are copied into the project. The
    snapshot, its tables and its recorded inputs are published in one staged copy of the
    project, or not at all. A snapshot that is made from an earlier version of the set, or
    from a fit of ``project`` that was replaced since, is stale from the start.

    Raises
    ------
    KeyError, ValueError
        ``project`` does not hold ``version`` or one of its own ``fits``, or holds another
        version with its number.
    tether.project.lock.LockedError
        If ``project`` does not hold the writer lock.
    """
    import h5py  # noqa: PLC0415

    from tether.project import jobs  # noqa: PLC0415
    from tether.project._guarded_publish import guarded_project_write  # noqa: PLC0415
    from tether.project.correction_states import _transition_lock  # noqa: PLC0415
    from tether.project.correction_versions import _epoch_guard  # noqa: PLC0415

    content = {name: path.read_bytes() for name, path in tables.items()}
    recipe = json.loads(_canonical(recipe))
    snapshot_id = f"res-{_sha256(_canonical([version.set_id, recipe]))[:32]}"
    document = {
        "analysis_set": {
            "set_id": version.set_id,
            "version": version.version,
            "sha256": version.sha256,
        },
        "fits": [vars(fit) for fit in fits],
        "recipe": recipe,
        "settings": dict(settings),
        "series": [vars(s) for s in series],
        "tables": {name: vars(SnapshotFile.of(path)) for name, path in tables.items()},
        "figures": {fmt: vars(SnapshotFile.of(path)) for fmt, path in figures.items()},
        "provenance": vars(SnapshotFile.of(provenance)),
        "footer": footer,
        "created_utc": created_utc,
    }
    text = _canonical(document)
    inputs = {
        (_SET_NODE, version.instance): version.identity,
        **{("fit", fit.instance): fit.sha256 for fit in fits},
    }
    with _transition_lock(project.path):
        guard = _epoch_guard(project, write_guard)
        stored = read_analysis_set_version(project.path, version.set_id, version.version)
        if stored.sha256 != version.sha256:
            raise ValueError(f"{project.path.name} holds another version {version.instance}")
        latest = read_analysis_set_versions(project.path, version.set_id)[-1]
        number = len(_rows(project.path, _SNAPSHOTS, SNAPSHOTS_DTYPE)) + 1
        with guarded_project_write(project.path, write_guard=guard, label="snapshot") as staged:
            with h5py.File(staged, "r+") as f:
                group = f[_SETTINGS].require_group(_TABLES).create_group(f"v{number}")
                for name, data in content.items():
                    group.create_dataset(
                        name, data=np.frombuffer(data, dtype=np.uint8), compression="gzip"
                    )
                _append(
                    f,
                    _SNAPSHOTS,
                    SNAPSHOTS_DTYPE,
                    actor,
                    version=number,
                    snapshot_id=snapshot_id,
                    document=text,
                    document_sha256=_sha256(text),
                )
            instance = _instance(snapshot_id, number)
            jobs.record_inputs_in(staged, _NODE, instance, inputs, write_guard=guard)
            if latest.version != version.version:
                jobs.mark_stale_in(
                    staged, _SET_NODE, version.instance, latest.identity, write_guard=guard
                )
            for name in {fit.model_name for fit in fits if fit.project == OWNER}:
                # Another thread can replace the fit after the figure was drawn (#2323).
                now = read_drawn_fit(staged, name).sha256
                jobs.mark_stale_in(staged, "fit", name, now, write_guard=guard)
            saved = read_result_snapshot(staged, number)
    return replace(saved, owner_path=project.path)
