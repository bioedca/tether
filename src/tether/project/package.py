# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""The portable package: the files of a deposit and one manifest that lists them (#951).

A **package** is a folder (ADR-0166). It holds a copy of each project, the source files that
the projects record in their source registry (#912, ADR-0140), the map files that their
calibrations used, ``README.txt`` and ``manifest.json``. The manifest lists each file with
its path in the package, its kind, its size, its SHA-256 and its **links**: the source
record of each project that names the file, the ``.vsi`` file that a frame file belongs to,
or the calibration that used a map file. Tether adds no absolute path and no user name to
it; a recipe is copied as the registry records it (ADR-0166).

* **Plan, then write.** [`plan_package`][] reads the projects and lists the files of the
  package with what is missing: a file that is not at its path or cannot be read, a source
  whose checksum the project never recorded, a map file that the caller did not give. It
  copies nothing, so a check (#952) can read the plan first. [`write_package`][] writes a
  complete plan only. Each copy must have the checksum that its project records, or nothing
  is kept.
* **Fixed order.** Each file is at ``<folder>/<first 12 hex of its SHA-256>/<its name>``,
  the entries are in path order and the keys are sorted. Two packages of the same data
  have equal manifests apart from ``created_utc``.
* **Verify.** [`verify_package`][] reads a package again and returns each problem: a file
  that is missing, has another size or checksum or is not listed, and a link that does not
  agree with the project copy in the package. An empty result means the package is whole.
* **Analysis sets and results (#1853).** A package can also hold the record of a frozen
  analysis set (#934), and of a result snapshot (#943) with its data tables. The projects
  that take part in the set enter too. The file of a record is the JSON text that the
  project stores, so its SHA-256 is the one that the project and the other records name.
* **Figure files (#2432).** A project does not hold the figure files and the provenance file
  of an export, only their checksums. The caller gives the files, and the checksum decides
  which result each one belongs to.

A project is copied byte for byte. It can hold the path of a movie outside its folder and
the names of its curators, which the README of the package says.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
from contextlib import ExitStack
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from pathlib import Path, PurePosixPath, PureWindowsPath
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable, Mapping

    from tether.project.analysis_sets import AnalysisSetVersion, ProjectLink
    from tether.project.jobs import CancelToken
    from tether.project.snapshots import ResultSnapshot
    from tether.project.sources import SourceRecord

__all__ = [
    "ENTRY_KINDS",
    "MANIFEST_NAME",
    "PACKAGE_FORMAT",
    "PACKAGE_VERSION",
    "README_NAME",
    "Manifest",
    "ManifestEntry",
    "MissingSource",
    "PackageError",
    "PackagePlan",
    "PlannedFile",
    "plan_package",
    "read_manifest",
    "shared_bytes",
    "verify_package",
    "write_package",
]

PACKAGE_FORMAT = "tether-package"
#: The newest manifest version this Tether reads. It writes the lowest one that holds the
#: entries: 3 with a figure file or a provenance file, 2 with an analysis set or a result
#: snapshot, else 1 (ADR-0166).
PACKAGE_VERSION = 3
MANIFEST_NAME = "manifest.json"
_SHA256 = re.compile(r"[0-9a-f]{64}")
README_NAME = "README.txt"

#: Each entry kind and the folder of its files. ``movie_frame`` files stay beside their
#: ``.vsi`` movie. A ``result_table`` is a data table of a result snapshot (#1853), and a
#: ``result_figure`` and a ``result_provenance`` are files of its export (#2432).
_FOLDERS = {
    "project": "projects",
    "movie": "movies",
    "movie_frame": "movies",
    "bead_video": "map-sources",
    "map_image": "map-sources",
    "map": "maps",
    "analysis_set": "analysis-sets",
    "result_snapshot": "results",
    "result_table": "results",
    "result_figure": "results",
    "result_provenance": "results",
}
ENTRY_KINDS = tuple(_FOLDERS)
_RELS = ("source", "part_of", "calibration")
#: The files of an export that the caller gives, with the rels ``figure`` and ``provenance``.
#: A package can be whole without them (#2432).
_FIGURE_KINDS = ("result_figure", "result_provenance")
#: The kinds that the records of a project state (#1853). The links of the first three have the
#: rels ``record``, ``member``, ``movie``, ``analysis_set``, ``result`` and ``table``.
_RECORD_KINDS = ("analysis_set", "result_snapshot", "result_table", *_FIGURE_KINDS)
#: The kinds of a source registry file (#912); a ``.vsi`` one of each has frame files.
_SOURCE_KINDS = ("movie", "bead_video", "map_image")
_CHUNK = 1 << 20
#: What the read of a file that is not a whole Tether project can raise.
_PROJECT_ERRORS = (AttributeError, OSError, KeyError, RuntimeError, TypeError, ValueError)

_README_FOLDERS = {
    "projects": "The Tether project files (.tether). Each is an HDF5 file: h5py or any HDF5 "
    "reader opens it. A project file can hold the path of a movie outside its folder and "
    "the names of its curators.",
    "movies": "The raw movies that the projects were made from. A .vsi movie keeps the "
    "folder of its .ets frame files beside it.",
    "map-sources": "The bead videos and map images that the projects record as the sources "
    "of a channel map.",
    "maps": "The map files that the projects used to bring the two channels together.",
    "analysis-sets": "The frozen analysis sets, each a JSON file: the projects, the movies "
    "and the molecules that were analyzed together, with the frames of each molecule and the "
    "correction version of each project.",
    "results": "The result snapshots, each a JSON file: what one exported figure shows, the "
    "analysis set and the fits that it was made from, its settings, and the name, the size "
    "and the SHA-256 checksum of each file of the export. The data tables of the figure are "
    "CSV files here.",
}
_README_NO_FIGURES = " The figure files are not in the package."
_README_FIGURES = (
    " A file of the kind result_figure is a figure file of the export, and a file of the kind "
    "result_provenance is the JSON file that the export wrote beside the figure. A figure file "
    "of a result that is not here was not given to Tether."
)


class PackageError(ValueError):
    """A package cannot be written or read. ``problems`` names each cause."""

    def __init__(self, message: str, problems: Iterable[str] = ()) -> None:
        self.problems = tuple(problems)
        super().__init__("\n".join([message, *self.problems]))


@dataclass(frozen=True)
class PlannedFile:
    """One file of a [`PackagePlan`][]: where it is now and where it goes.

    ``identity`` is the checksum the copy must have: the one its project records, or for a
    ``.vsi`` movie its content checksum (ADR-0153). It is ``""`` for a frame file, which the
    content checksum of its movie covers. ``source`` is a local path and never enters the
    manifest. ``data`` is the content of a file that the project at ``source`` stores as a
    record (#1853), and ``None`` for a file to copy.
    """

    source: Path
    path: str
    kind: str
    size: int
    identity: str
    links: tuple[Mapping[str, str], ...] = ()
    data: bytes | None = field(default=None, repr=False)


@dataclass(frozen=True)
class MissingSource:
    """A source that is not at its path: what the link-again step needs to find it (#952).

    ``project`` is the local path of the project that records it, ``name`` its original
    file name and ``sha256`` the checksum a file must have to be it (``""`` when the project
    never recorded one).
    """

    project: Path
    source_id: str
    name: str
    sha256: str


@dataclass(frozen=True)
class PackagePlan:
    """The files of a package and the reasons it cannot be written yet ([`plan_package`][]).

    ``missing`` names each file that is not there or cannot be read, with the reason, and
    ``missing_sources`` holds one [`MissingSource`][] for each source in it.
    ``duplicates`` holds each other file whose entry in the package is a file of ``files``:
    two sources with one recorded checksum and one name enter the package once, and the
    check of [`tether.project.package_check`][] reads each of them all the same (#958).
    ``unverified_sources`` holds the file of each source in ``unverified``, with the frame
    files of a ``.vsi`` source, and the file of each source that cannot be read.
    ``placeholders`` names each project, map file and figure file that was not read because a cloud
    provider keeps its data (``download=False`` only, #1899), and ``source_placeholders``
    each source whose data, or the data of a frame file of it, the copy would download
    (``download=False`` only, #2204). ``notes`` says what changed in the projects since an
    analysis set was frozen or a result was exported, and which files of a result were not
    given (#2432): it does not stop the package (#1853).
    """

    files: tuple[PlannedFile, ...]
    missing: tuple[str, ...] = ()
    unverified: tuple[str, ...] = ()
    missing_sources: tuple[MissingSource, ...] = ()
    duplicates: tuple[PlannedFile, ...] = ()
    unverified_sources: tuple[Path, ...] = ()
    placeholders: tuple[str, ...] = ()
    source_placeholders: tuple[str, ...] = ()
    notes: tuple[str, ...] = ()

    @property
    def complete(self) -> bool:
        """Whether every file was found, every source has a checksum, and no placeholder is left."""
        return not (
            self.missing or self.unverified or self.placeholders or self.source_placeholders
        )


@dataclass(frozen=True)
class ManifestEntry:
    """One file of a package as ``manifest.json`` lists it."""

    path: str
    kind: str
    size: int
    sha256: str
    links: tuple[Mapping[str, str], ...] = ()

    def to_dict(self) -> dict[str, Any]:
        """Return the entry as the manifest writes it, with its links in a fixed order."""
        links = sorted((dict(link) for link in self.links), key=_link_key)
        named = {"kind": self.kind, "path": self.path, "sha256": self.sha256}
        return {**named, "links": links, "size": self.size}


@dataclass(frozen=True)
class Manifest:
    """The parsed ``manifest.json`` of a package ([`read_manifest`][])."""

    version: int
    created_utc: str
    tether_version: str
    readme: str
    entries: tuple[ManifestEntry, ...] = ()

    def to_json(self) -> str:
        """Return the manifest text: sorted keys, entries in path order, UTF-8 safe."""
        entries = [e.to_dict() for e in sorted(self.entries, key=lambda e: e.path)]
        data = {"format": PACKAGE_FORMAT, "version": self.version, "entries": entries}
        data |= {"created_utc": self.created_utc, "tether_version": self.tether_version}
        data["readme"] = self.readme
        return json.dumps(data, indent=2, sort_keys=True, ensure_ascii=False) + "\n"


def _link_key(link: Mapping[str, str]) -> str:
    return json.dumps(dict(link), sort_keys=True)


def _text(value: object) -> str:
    return value.decode("utf-8") if isinstance(value, bytes) else str(value)


def _sha256(
    path: Path,
    cancel: CancelToken | None = None,
    progress: Callable[[int], None] | None = None,
    copy_to: Path | None = None,
) -> tuple[int, str]:
    """Return the size and SHA-256 of ``path``; with ``copy_to``, also write a copy there."""
    digest = hashlib.sha256()
    size = 0
    with ExitStack() as stack:
        handle = stack.enter_context(open(path, "rb"))
        out = stack.enter_context(open(copy_to, "xb")) if copy_to is not None else None
        for block in iter(lambda: handle.read(_CHUNK), b""):
            if cancel is not None:
                cancel.raise_if_cancelled()
            digest.update(block)
            if out is not None:
                out.write(block)
            size += len(block)
            if progress is not None:
                progress(len(block))
    return size, digest.hexdigest()


def _place(kind: str, checksum: str, name: str) -> str:
    """Return the package path of a file: ``<folder>/<12 hex>/<name>``."""
    return f"{_FOLDERS[kind]}/{checksum[:12]}/{name}"


def placeholder_text(label: str, path: Path) -> str:
    """Name a cloud placeholder that was not read: its size and the reason (#1899)."""
    from tether.services.movie_locations import download_size  # noqa: PLC0415

    return (
        f"{label}: {path} was not read, because a cloud provider keeps its data and the read "
        f"downloads {download_size(path)} bytes"
    )


def _records(project_path: Path) -> list[tuple[SourceRecord, str]]:
    """Return each source record of a project with its identity checksum.

    The identity is the registry's checksum, or for a movie with none the ``/movies``
    checksum of its extraction (ADR-0140). ``""`` means the project never recorded one.
    """
    import h5py  # noqa: PLC0415

    from tether.project.sources import read_sources  # noqa: PLC0415

    records = read_sources(project_path)
    with h5py.File(project_path, "r") as f:
        movies = f.get("movies")
        rows = movies["table"][()] if movies is not None else ()
        by_movie = {_text(r["movie_id"]): _text(r["sha256"]).lower() for r in rows}
    found = []
    for record in records:
        identity = record.sha256.lower()
        if not identity and record.role == "movie" and record.movie_id:
            identity = by_movie.get(record.movie_id, "")
        found.append((record, identity))
    return found


@dataclass
class _Chosen:
    """The records of one project that go into a package (#1853)."""

    owner: Path
    sets: dict[str, AnalysisSetVersion] = field(default_factory=dict)
    results: dict[str, ResultSnapshot] = field(default_factory=dict)

    def add(self, record: AnalysisSetVersion | ResultSnapshot) -> None:
        """Add a frozen version, or a result snapshot with the version it was made from."""
        from tether.project.snapshots import ResultSnapshot  # noqa: PLC0415

        if isinstance(record, ResultSnapshot):
            self.results[record.instance] = record
            record = record.analysis_set()
        self.sets[record.instance] = record

    @property
    def references(self) -> list[str]:
        """Each project reference that the sets name."""
        return sorted({ref for version in self.sets.values() for ref in version.projects})


def _choose_records(
    paths: Iterable[Path], analysis_sets: Iterable[str], results: Iterable[str], download: bool
) -> tuple[list[_Chosen], dict[Path, str]]:
    """Find each named record in the projects; also return why a project was not read.

    Raises [`PackageError`][] for a name of no record or of several. The first is not known,
    and not raised, while a project was not read.
    """
    from tether.project.analysis_sets import (  # noqa: PLC0415
        _same_file,
        read_analysis_set_versions,
        read_analysis_sets,
    )
    from tether.project.snapshots import read_result_snapshots  # noqa: PLC0415
    from tether.services.movie_locations import is_placeholder  # noqa: PLC0415

    held: dict[str, list[tuple[Path, frozenset[str], Any]]] = {"analysis set": [], "result": []}
    unread: dict[Path, str] = {}
    files: list[Path] = []
    # One file at two paths is read one time, and not at a link to it: the paths of the other
    # projects that it stores start at its own folder.
    for path in sorted(paths, key=Path.is_symlink):
        if any(_same_file(path, p) for p in files):
            continue
        files.append(path)
        if not download and is_placeholder(path):
            unread[path] = "a cloud provider keeps its data"
            continue
        try:
            for set_id, latest in read_analysis_sets(path).items():
                for v in read_analysis_set_versions(path, set_id):
                    names = (set_id, v.definition.name, latest.definition.name)
                    known = frozenset(f"{name}/v{v.version}" for name in names)
                    held["analysis set"].append((path, known, v))
            for r in read_result_snapshots(path):
                held["result"].append((path, frozenset((str(r.version), r.instance)), r))
        except _PROJECT_ERRORS as exc:
            unread[path] = str(exc)
    chosen: dict[Path, _Chosen] = {}
    for what, wanted in (("analysis set", analysis_sets), ("result", results)):
        for name in dict.fromkeys(wanted):
            found = [(path, record) for path, known, record in held[what] if name in known]
            if len(found) == 1:
                ((path, record),) = found
                chosen.setdefault(path, _Chosen(path)).add(record)
            elif found:
                raise PackageError(
                    f"{name!r} names more than one {what}; give its id, and only one project "
                    "that holds it:",
                    (f"{record.instance} in {path}" for path, record in found),
                )
            elif not unread:
                every = [f"{' or '.join(sorted(k))} in {path}" for path, k, _ in held[what]]
                raise PackageError(
                    f"the projects have no {what} {name!r}. They have:", every or ["none"]
                )
    return list(chosen.values()), unread


def _member_path(link: ProjectLink, given: Iterable[Path], download: bool) -> Path | None:
    """Return the file of a linked project: at its stored path, or one of ``given``.

    A file that cannot be read, or that is a placeholder, is returned at the stored path only,
    and only when no other path has the project: the plan then lists it with the reason.
    """
    from tether.project.analysis_sets import _is_linked, _same_file  # noqa: PLC0415
    from tether.services.movie_locations import is_placeholder  # noqa: PLC0415

    given = list(given)
    stored = next((p for p in given if _same_file(p, link.path)), link.path)
    unread = None
    for path in dict.fromkeys((stored, *given)):
        if not path.is_file():
            continue
        unknown = not download and is_placeholder(path)
        try:
            if not unknown and _is_linked(path, link):
                return path
        except _PROJECT_ERRORS:
            unknown = True
        if unknown and path == stored:
            unread = path
    return unread


def _member_paths(
    chosen: _Chosen, given: Iterable[Path], download: bool
) -> tuple[dict[str, Path], list[str]]:
    """Return the file of each project of the sets, by reference, and each one not found."""
    from tether.project.analysis_sets import OWNER, read_project_links  # noqa: PLC0415

    links = read_project_links(chosen.owner)
    others = [path for path in given if path != chosen.owner]
    members = {OWNER: chosen.owner}
    missing = []
    for ref in chosen.references:
        if ref == OWNER:
            continue
        path = _member_path(links[ref], others, download)
        if path is not None:
            members[ref] = path
            continue
        missing.append(
            f"{chosen.owner.name}: the project {links[ref].path.name}, which takes part in the "
            f"analysis set, is not at {links[ref].path}; give its file as a project too"
        )
    return members, missing


def _movie_sources(records: Iterable[SourceRecord]) -> dict[str, tuple[str, ...]]:
    """Return the source ids of each movie, by ``movie_id``."""
    found: dict[str, tuple[str, ...]] = {}
    for r in records:
        if r.role == "movie" and r.movie_id:
            found[r.movie_id] = (*found.get(r.movie_id, ()), r.source_id)
    return found


def _molecule_ids(project_path: Path) -> set[str]:
    import h5py  # noqa: PLC0415

    with h5py.File(project_path, "r") as f:
        return {_text(i) for i in f["molecules"]["table"]["molecule_id"]}


def _record_files(
    chosen: _Chosen,
    members: Mapping[str, tuple[Path, str]],
    movies: Mapping[str, Mapping[str, tuple[str, ...]]],
) -> tuple[list[PlannedFile], list[str]]:
    """Return the file of each record with its links, and what the projects do not have.

    ``members`` gives, for each project reference, its file and its path in the package, and
    ``movies`` the [`_movie_sources`][] of each project by that path. The plan calls this with
    the projects, and the verify with their copies in the package, so the two agree. A file of
    ``_FIGURE_KINDS`` has the owner as its ``source``, because no project knows where it is.
    """
    from tether.project.analysis_sets import OWNER  # noqa: PLC0415

    owner = members[OWNER][1]
    problems: list[str] = []
    files: list[PlannedFile] = []

    def made_from(refs: Iterable[str], used: Iterable[tuple[str, str]]) -> list[dict[str, str]]:
        """Return the links to the projects ``refs`` and to the ``(ref, movie)`` pairs."""
        links = [
            {"rel": "member", "project": members[ref][1], "ref": ref, "owner": owner}
            for ref in refs
        ]
        for ref, movie in sorted(set(used)):
            path, place = members[ref]
            sources = movies[place].get(movie, ())
            if movie and not sources:  # traces imported with no movie have the id ""
                problems.append(f"{path.name} has no source record of the movie {movie}")
            links += [{"rel": "movie", "project": place, "source_id": s} for s in sources]
        return links

    def add(kind: str, name: str, data: bytes, sha256: str, links: list[dict[str, str]]) -> str:
        place = _place(kind, sha256, name)
        files.append(PlannedFile(chosen.owner, place, kind, len(data), sha256, tuple(links), data))
        return place

    names = {i: f"{v.set_id}-v{v.version}.json" for i, v in chosen.sets.items()}
    results_of: dict[str, list[dict[str, str]]] = {instance: [] for instance in chosen.sets}
    for result in chosen.results.values():
        instance = f"{result.set_id}/v{result.set_version}"
        version = chosen.sets[instance]
        if version.sha256 != result.set_sha256:
            problems.append(f"the result {result.version} names another version {instance}")
        drawn = result.recipe["project"]
        read = {i for series in result.series for i in series.molecule_ids}
        used = (
            (m.project, m.movie_id)
            for m in version.molecules
            if m.project == drawn and m.molecule_id in read
        )
        links = [
            {
                "rel": "record",
                "project": owner,
                "snapshot_id": result.snapshot_id,
                "snapshot_version": str(result.version),
            },
            {
                "rel": "analysis_set",
                "entry": _place("analysis_set", version.sha256, names[instance]),
            },
            *made_from([drawn], used),
        ]
        name = f"{result.snapshot_id}-v{result.version}.json"
        place = add("result_snapshot", name, result.document.encode(), result.sha256, links)
        results_of[instance].append({"rel": "result", "entry": place})
        for table, file in result.tables.items():
            try:
                data = result.table(table).encode()
            except KeyError:
                problems.append(
                    f"{chosen.owner.name} does not have the data table {table!r} of the result "
                    f"{result.version}: it is a copy of some molecules. Give the project that "
                    "the figure was exported from"
                )
                continue
            links = [{"rel": "table", "entry": place, "table": table}]
            add("result_table", file.file, data, file.sha256, links)
        exported = [
            ("result_figure", file, {"rel": "figure", "format": fmt})
            for fmt, file in result.figures.items()
        ]
        exported.append(("result_provenance", result.provenance, {"rel": "provenance"}))
        for kind, file, link in exported:
            path, links = _place(kind, file.sha256, file.file), (link | {"entry": place},)
            files.append(PlannedFile(chosen.owner, path, kind, file.size, file.sha256, links))
    for instance, version in chosen.sets.items():
        for ref in version.projects:
            path = members[ref][0]
            frozen = {m.molecule_id for m in version.molecules if m.project == ref}
            if gone := len(frozen - _molecule_ids(path)):
                problems.append(
                    f"{path.name} does not have {gone} molecule(s) of the analysis set "
                    f"{version.definition.name!r}, version {version.version}: it is a copy of "
                    "some molecules, or they were extracted again. Give the project that the "
                    "set was frozen in, or freeze a new version"
                )
        links = [
            {
                "rel": "record",
                "project": owner,
                "set_id": version.set_id,
                "set_version": str(version.version),
                "name": version.definition.name,
            },
            *made_from(version.projects, ((m.project, m.movie_id) for m in version.movies)),
            *results_of[instance],
        ]
        add("analysis_set", names[instance], version.document.encode(), version.sha256, links)
    return files, problems


def _changes_of(chosen: _Chosen, members: Mapping[str, Path]) -> list[str]:
    """Say what changed since each set was frozen and each result was exported.

    ``members`` gives the file of each project by reference, which can be at a new path.
    """
    notes = []
    for v in chosen.sets.values():
        if changes := v.changes(members):
            notes.append(
                f"the data changed after version {v.version} of the analysis set "
                f"{v.definition.name!r} was frozen: " + "; ".join(changes)
            )
    notes += [
        f"the result {r.version} is stale: its analysis set or its fit has a newer version"
        for r in chosen.results.values()
        if r.stale is not None
    ]
    return notes


def plan_package(
    projects: Iterable[str | os.PathLike[str]],
    *,
    map_files: Iterable[str | os.PathLike[str]] = (),
    analysis_sets: Iterable[str] = (),
    results: Iterable[str] = (),
    figure_files: Iterable[str | os.PathLike[str]] = (),
    located: Mapping[tuple[str | os.PathLike[str], str], str | os.PathLike[str]] | None = None,
    download: bool = True,
    cancel: CancelToken | None = None,
) -> PackagePlan:
    """Plan the package of ``projects``: each project, its sources and its map files.

    A read: nothing is copied or written. The SHA-256 of each project, each map file and each
    figure file is read now. A source enters with the checksum its project records.

    A map file is given in ``map_files``, because a project records only its name and its
    checksum (ADR-0146). Each one must be the map file of a calibration of a project.

    ``analysis_sets`` names each frozen version of an analysis set to put in the package, as
    ``<name or id of the set>/v<version>``, and ``results`` each result snapshot, by its
    version number or its id ``<snapshot id>/v<version>``. One of ``projects`` must hold it.
    A result enters with its data tables and with its analysis set, and each project that
    takes part in a set enters too, from the path that the owner of the set records or as one
    of ``projects`` (#1853). A project that no longer has a molecule, a movie or a data table
    of a record is listed in ``missing``. Data that changed since the record was made is in
    ``notes``, and does not stop the package.

    ``figure_files`` gives figure files and provenance files of the exports of ``results``,
    because a project records only their names and checksums (#2432). The checksum decides
    which result a file belongs to, and the file enters under the name that the result
    records. A file of a result that was not given is in ``notes``.

    ``located`` maps a project and a source id, the ``project`` and the ``source_id`` of a
    [`MissingSource`][], to the file to use in the place of the path that the project
    records: a source found again on this computer (#952). It is used for that project only,
    because two projects can record the same source id (#1899). The project is not changed,
    and nothing here shows that the file is the source; the check of
    [`tether.project.package_check`][] does, by its checksum.

    A project, a source, a map file or a figure file that cannot be read is listed in
    ``missing`` with the reason. With ``download=False``, a project, a map file or a figure
    file that a cloud provider keeps as a placeholder
    ([`is_placeholder`][tether.services.movie_locations.is_placeholder]) is not read and is
    listed in ``placeholders``. A source that is one, or that has a frame file that is one, is
    listed in ``source_placeholders``, once for each file. The plan never reads a source.

    ``cancel`` is asked between the blocks of each project, map file and figure file read.

    Raises
    ------
    PackageError
        If no project is given, a map file is the map of no calibration, a figure file is a
        file of no result of the package, or no project has a named analysis set or result,
        or several have it. A file or a record that no project has is not known, and not
        raised, while a project or a record was not read.
    """
    from tether.imaging.map_asset import project_map_links  # noqa: PLC0415
    from tether.io.movie_identity import frame_files  # noqa: PLC0415
    from tether.services.movie_locations import is_placeholder  # noqa: PLC0415

    paths = sorted({Path(p).absolute() for p in projects})
    if not paths:
        raise PackageError("a package needs at least one project")
    files: dict[str, PlannedFile] = {}
    missing: list[str] = []
    unverified: list[str] = []
    missing_sources: list[MissingSource] = []
    placeholders: list[str] = []
    source_placeholders: dict[str, str] = {}
    found_at = {
        (Path(project).absolute(), source_id): Path(value).absolute()
        for (project, source_id), value in (located or {}).items()
    }
    duplicates: list[PlannedFile] = []
    unverified_sources: list[Path] = []
    chosen: list[_Chosen] = []
    unread: dict[Path, str] = {}
    members: list[dict[str, Path]] = []
    projects_unread = False
    analysis_sets, results = tuple(analysis_sets), tuple(results)
    if analysis_sets or results:
        chosen, unread = _choose_records(paths, analysis_sets, results, download)
        given = tuple(paths)
        for records in chosen:
            found, gone = _member_paths(records, given, download)
            missing += gone
            projects_unread = projects_unread or bool(gone)
            members.append(found)
            paths = sorted({*paths, *found.values()})

    def add(planned: PlannedFile) -> None:
        held = files.get(planned.path)
        if held is not None and held.source != planned.source:
            # One entry stands for both files; the check reads the other one too (#958).
            duplicates.append(held)
        both = planned.links if held is None else (*held.links, *planned.links)
        links = tuple({_link_key(link): link for link in both}.values())
        files[planned.path] = PlannedFile(
            planned.source,
            planned.path,
            planned.kind,
            planned.size,
            planned.identity,
            links,
            planned.data,
        )

    def read_given(
        label: str, given: Iterable[str | os.PathLike[str]]
    ) -> tuple[dict[str, tuple[Path, int]], bool]:
        """Return the path and the size of each given file by checksum, and if one was not read."""
        held: dict[str, tuple[Path, int]] = {}
        unread = False
        # In path order, so that of two files with the same content the same one is kept.
        for path in sorted({Path(p).absolute() for p in given}):
            if not download and is_placeholder(path):
                placeholders.append(placeholder_text(label, path))
                unread = True
                continue
            try:
                size, checksum = _sha256(path, cancel)
            except (OSError, ValueError) as exc:
                missing.append(f"{label}: {path} cannot be read ({exc})")
                unread = True
                continue
            held.setdefault(checksum, (path, size))
        return held, unread

    maps, maps_unread = read_given("map file", map_files)
    figures, figures_unread = read_given("figure file", figure_files)
    used_maps: set[str] = set()
    places: dict[Path, str] = {}
    movies: dict[str, dict[str, tuple[str, ...]]] = {}
    for path in paths:
        if not download and is_placeholder(path):
            placeholders.append(placeholder_text(path.name, path))
            projects_unread = True
            continue
        try:
            size, checksum = _sha256(path, cancel)
            records, map_links = _records(path), project_map_links(path)
        except _PROJECT_ERRORS as exc:
            missing.append(f"{path.name}: {path} cannot be read ({exc})")
            projects_unread = True
            continue
        project = _place("project", checksum, path.name)
        add(PlannedFile(path, project, "project", size, checksum))
        places[path] = project
        movies[project] = _movie_sources(record for record, _ in records)
        for record, identity in records:
            local = found_at.get((path, record.source_id)) or record.resolve(path)
            label = f"{path.name}: {record.original_name} ({record.source_id})"
            relink = MissingSource(path, record.source_id, record.original_name, identity)
            try:
                if not local.is_file():
                    missing.append(f"{label} is not at {local}")
                    missing_sources.append(relink)
                    continue
                size = local.stat().st_size
                frames = [(frame, frame.stat().st_size) for frame in frame_files(local)]
            except OSError as exc:
                missing.append(f"{label}: {local} cannot be read ({exc})")
                missing_sources.append(relink)
                unverified_sources.append(local)
                continue
            # Two projects can record one file by other paths, such as ``../movies/a.tif``.
            real = os.path.realpath(local)
            if not download and real not in source_placeholders and is_placeholder(local):
                text = placeholder_text(label, local)
                offline = [frame.name for frame, _ in frames if is_placeholder(frame)]
                if offline:
                    text += f" (frame files not on this disk: {', '.join(offline)})"
                source_placeholders[real] = text
            if not _SHA256.fullmatch(identity):
                # The checksum names a folder of the package, so it must be one (CWE-22).
                why = "records a checksum that is not a SHA-256"
                if not identity:
                    why = "has no recorded checksum; calculate it first"
                unverified.append(f"{label} {why}")
                unverified_sources += (local, *(frame for frame, _ in frames))
                continue
            link = {"rel": "source", "project": project, "source_id": record.source_id}
            if record.derived_from:
                link |= {"derived_from": record.derived_from, "recipe": record.recipe}
            # The name of the file as it is now: a .vsi movie and its _<name>_ folder of
            # frame files must keep the same name (ADR-0153).
            movie = _place(record.role, identity, local.name)
            add(PlannedFile(local, movie, record.role, size, identity, (link,)))
            for frame, frame_size in frames:
                inside = frame.relative_to(local.parent).as_posix()
                part = f"{movie.rsplit('/', 1)[0]}/{inside}"
                parent = {"rel": "part_of", "entry": movie}
                add(PlannedFile(frame, part, "movie_frame", frame_size, "", (parent,)))
        for map_link in map_links:
            held_map = maps.get(map_link.sha256.lower())
            if held_map is None:
                missing.append(
                    f"{path.name}: the map file {map_link.name} of calibration "
                    f"{map_link.calibration_id} was not given"
                    + (", or is a map file that was not read" if maps_unread else "")
                )
                continue
            map_path, size = held_map
            used_maps.add(map_link.sha256.lower())
            link = {
                "rel": "calibration",
                "project": project,
                "calibration_id": map_link.calibration_id,
                "map_id": map_link.map_id,
            }
            place = _place("map", map_link.sha256.lower(), map_path.name)
            add(PlannedFile(map_path, place, "map", size, map_link.sha256.lower(), (link,)))
    for path in sorted(unread.keys() & places.keys()):
        missing.append(
            f"{path.name}: its analysis sets and results cannot be read ({unread[path]})"
        )
    notes: list[str] = []
    used_figures: set[str] = set()
    records_unread = projects_unread or bool(unread)
    for records, found in zip(chosen, members, strict=True):
        if set(found.values()) - places.keys() or set(records.references) - found.keys():
            continue  # a project of the set was not found or not read; the plan names it
        packed = {ref: (path, places[path]) for ref, path in found.items()}
        try:
            record_files, problems = _record_files(records, packed, movies)
            notes += _changes_of(records, found)
        except _PROJECT_ERRORS as exc:
            missing.append(f"{records.owner.name}: a record cannot be read ({exc})")
            records_unread = True
            continue
        missing += problems
        for planned in record_files:
            if planned.kind not in _FIGURE_KINDS:
                add(planned)
            elif held_figure := figures.get(planned.identity):
                used_figures.add(planned.identity)
                add(replace(planned, source=held_figure[0], size=held_figure[1]))
        for result in records.results.values():
            exported = (*result.figures.values(), result.provenance)
            if absent := [file.file for file in exported if file.sha256 not in figures]:
                notes.append(
                    f"these files of the result {result.version} are not in the package, because "
                    "they were not given"
                    + (" or not read" if figures_unread else "")
                    + f": {', '.join(absent)}"
                )
    unused = sorted(str(p) for sha, (p, _) in maps.items() if sha not in used_maps)
    if unused and not projects_unread:
        raise PackageError("these map files are the map of no calibration:", unused)
    unused = sorted(str(p) for sha, (p, _) in figures.items() if sha not in used_figures)
    if unused and not records_unread:
        raise PackageError(
            "no result of the package has a figure file or a provenance file with the SHA-256 "
            "of these files:",
            unused,
        )
    return PackagePlan(
        tuple(files[p] for p in sorted(files)),
        tuple(missing),
        tuple(dict.fromkeys(unverified)),
        tuple(missing_sources),
        tuple(duplicates),
        tuple(dict.fromkeys(unverified_sources)),
        tuple(placeholders),
        tuple(source_placeholders.values()),
        tuple(notes),
    )


def _manifest_version(kinds: Iterable[str]) -> int:
    """Return the lowest manifest version that holds entries of ``kinds`` (ADR-0166)."""
    found = set(kinds)
    if found.intersection(_FIGURE_KINDS):
        return 3
    return 2 if found.intersection(_RECORD_KINDS) else 1


def _readme(files: Iterable[PlannedFile], tether_version: str) -> str:
    kinds = {file.kind for file in files}
    figures = _README_FIGURES if kinds.intersection(_FIGURE_KINDS) else _README_NO_FIGURES
    texts = _README_FOLDERS | {"results": _README_FOLDERS["results"] + figures}
    lines = [
        f"This folder is a data package that Tether {tether_version} wrote.",
        "",
        "manifest.json lists each file of the package: its path, its kind, its size in",
        "bytes, its SHA-256 checksum and its links to the other files. Check a file with",
        "any SHA-256 tool, for example sha256sum. Each file is in a folder named by the",
        "first 12 characters of its SHA-256 checksum, under its file name.",
        "",
    ]
    lines += [f"{folder}/: {texts[folder]}" for folder in sorted({_FOLDERS[k] for k in kinds})]
    return "\n".join(lines) + "\n"


def shared_bytes(plan: PackagePlan) -> int:
    """Return the bytes of ``README.txt`` and ``manifest.json`` of the package of ``plan``.

    The manifest is built as [`write_package`][] builds it, with the time of now. Each file
    has its planned checksum; a frame file, whose checksum only the copy reads, counts as
    many characters, so the value is the size of the files that the write makes, or more by
    a few bytes of the time.
    """
    from tether import __version__  # noqa: PLC0415

    version = str(__version__)
    readme = _readme(plan.files, version)
    entries = tuple(
        ManifestEntry(f.path, f.kind, f.size, f.identity or "0" * 64, f.links) for f in plan.files
    )
    now = datetime.now(UTC).isoformat(timespec="microseconds")
    number = _manifest_version(f.kind for f in plan.files)
    manifest = Manifest(number, now, version, readme, entries)
    return len(readme.encode("utf-8")) + len(manifest.to_json().encode("utf-8"))


def write_package(
    plan: PackagePlan,
    output: str | os.PathLike[str],
    *,
    created_utc: str | None = None,
    cancel: CancelToken | None = None,
    progress: Callable[[int, int], None] | None = None,
) -> Manifest:
    """Write the package of a complete ``plan`` into the new folder ``output``.

    Each file is copied and its SHA-256 read in the same pass. A copy whose checksum is not
    the one its project records stops the write. ``manifest.json`` is written last and in
    one step, so a folder without it is not a package. On any error the folder is removed;
    if that fails, the error says so in a note. A folder that a killed process left has no
    manifest: remove it, then write again.

    ``cancel`` is asked between blocks; ``progress(read, total)`` is called after each
    block. ``created_utc`` defaults to now.

    Raises
    ------
    PackageError
        If the plan is not complete, a path of the plan is not a path inside the package,
        or a copy has another checksum than its source.
    FileExistsError
        If ``output`` exists.
    """
    from tether import __version__  # noqa: PLC0415
    from tether.io.movie_identity import content_sha256  # noqa: PLC0415

    if not plan.complete:
        problems = plan.missing + plan.unverified + plan.placeholders + plan.source_placeholders
        raise PackageError("the package is not complete:", problems)
    unsafe = [f.path for f in plan.files if not _safe_path(f.path)]
    if unsafe:
        raise PackageError("these paths are not paths inside a package:", unsafe)
    output = Path(output)
    os.mkdir(output)
    total = sum(f.size for f in plan.files)
    done = 0

    def advance(n: int) -> None:
        nonlocal done
        done += n
        if progress is not None:
            progress(done, total)

    try:
        entries = []
        for planned in plan.files:
            target = output / planned.path
            target.parent.mkdir(parents=True, exist_ok=True)
            if planned.data is None:
                size, checksum = _sha256(planned.source, cancel, advance, copy_to=target)
            else:
                target.write_bytes(planned.data)
                size, checksum = len(planned.data), hashlib.sha256(planned.data).hexdigest()
                advance(size)
            entries.append(ManifestEntry(planned.path, planned.kind, size, checksum, planned.links))

        def asked(_: int) -> None:
            if cancel is not None:
                cancel.raise_if_cancelled()

        # After every copy, so the frame files of a .vsi movie are in place (ADR-0153).
        changed = [
            f"{planned.path} is not the file its project records"
            for planned, entry in zip(plan.files, entries, strict=True)
            if planned.identity
            and content_sha256(output / entry.path, entry.sha256, on_block=asked)
            != planned.identity
        ]
        asked(0)
        if changed:
            raise PackageError("a source changed since its project recorded it:", changed)
        version = str(__version__)
        readme = _readme(plan.files, version)
        manifest = Manifest(
            _manifest_version(f.kind for f in plan.files),
            created_utc or datetime.now(UTC).isoformat(),
            version,
            readme,
            tuple(entries),
        )
        (output / README_NAME).write_text(readme, encoding="utf-8", newline="\n")
        partial = output / f"{MANIFEST_NAME}.partial"
        partial.write_text(manifest.to_json(), encoding="utf-8", newline="\n")
        os.replace(partial, output / MANIFEST_NAME)
    except BaseException as exc:
        try:
            shutil.rmtree(output)
        except OSError as error:
            if output.exists():
                exc.add_note(f"{output} was not removed ({error}); remove it, then write again")
        raise
    return manifest


def _safe_path(path: object) -> bool:
    """Whether ``path`` is a relative POSIX path inside the package."""
    if not isinstance(path, str) or not path or "\\" in path:
        return False
    parts = PurePosixPath(path).parts
    return not (
        PurePosixPath(path).is_absolute()
        or PureWindowsPath(path).drive
        or any(p in ("", ".", "..") for p in parts)
        or path in (MANIFEST_NAME, README_NAME)
    )


def read_manifest(package: str | os.PathLike[str], *, data: bytes | None = None) -> Manifest:
    """Read ``manifest.json`` of the package folder ``package``.

    A manifest of a newer version is refused, with both versions in the message: this
    Tether cannot know what a newer one means (ADR-0166). ``data`` is the bytes of that
    file when the caller has read them already: the function then reads no file, so the
    manifest that it gives is the one of those bytes (the Zenodo client binds a draft to
    them, ADR-0169).

    Raises
    ------
    PackageError
        If the manifest is missing, is not a ``tether-package`` manifest, is of a newer
        version, or has an entry with an unsafe path, an unknown kind or another path.
    """
    path = Path(package) / MANIFEST_NAME
    try:
        text = path.read_text(encoding="utf-8") if data is None else data.decode("utf-8")
        parsed = json.loads(text)
    except (OSError, ValueError) as exc:
        raise PackageError(f"{path} is not a readable manifest: {exc}") from exc
    if not isinstance(parsed, dict) or parsed.get("format") != PACKAGE_FORMAT:
        raise PackageError(f"{path} is not a {PACKAGE_FORMAT} manifest")
    version = parsed.get("version")
    if not isinstance(version, int) or isinstance(version, bool) or version < 1:
        raise PackageError(f"{path} has no valid version")
    if version > PACKAGE_VERSION:
        raise PackageError(
            f"{path} is version {version}; this Tether reads up to version "
            f"{PACKAGE_VERSION}. Update Tether to read it."
        )
    raw_entries = parsed.get("entries", [])
    if not isinstance(raw_entries, list):
        raise PackageError(f"{path} has no list of entries")
    entries = []
    seen: set[str] = set()
    for raw in raw_entries:
        entry_path = raw.get("path") if isinstance(raw, dict) else None
        if not isinstance(raw, dict) or not _safe_path(entry_path) or entry_path in seen:
            raise PackageError(f"{path} has an entry with an unsafe or repeated path: {raw!r}")
        kind = raw.get("kind")
        if not isinstance(kind, str) or kind not in _FOLDERS:
            raise PackageError(f"{path}: {entry_path} has the unknown kind {kind!r}")
        seen.add(entry_path)
        try:
            links = tuple({str(k): str(v) for k, v in link.items()} for link in raw["links"])
            entry = ManifestEntry(
                entry_path, raw["kind"], int(raw["size"]), str(raw["sha256"]), links
            )
        except (AttributeError, KeyError, TypeError, ValueError) as exc:
            raise PackageError(f"{path}: {entry_path} is not a complete entry: {exc}") from exc
        entries.append(entry)
    return Manifest(
        version,
        str(parsed.get("created_utc", "")),
        str(parsed.get("tether_version", "")),
        str(parsed.get("readme", "")),
        tuple(entries),
    )


def verify_package(
    package: str | os.PathLike[str],
    *,
    cancel: CancelToken | None = None,
    data: bytes | None = None,
) -> tuple[str, ...]:
    """Check each file and each link of the package folder ``package``; return the problems.

    The package holds at least one project. Each listed file must exist with its size and
    SHA-256, as a file of the folder and not a link, and each file of the folder must be
    listed. A ``source`` link must name a project entry whose copy records that source id,
    with the same checksum, original and recipe; a source whose project records no checksum
    is a problem. The original of a derived file must be in the package too. A ``part_of``
    link must name the entry of a source file whose frame folder holds this file
    (ADR-0153). Each source and each calibration map that a project copy records must be an
    entry. A ``calibration`` link must name a calibration of the project copy that used
    this map file. An analysis set, a result snapshot and a data table must have the
    checksum and the links that the project copies give them (#1853), and so must a figure file
    and a provenance file (#2432); a result without these files is no problem. An empty result
    means the package is whole. A read: nothing is written.

    ``cancel`` is asked between blocks of each read, the frame files of a ``.vsi`` included.
    ``data`` is the bytes of ``manifest.json`` when the caller has read them already, as for
    [`read_manifest`][]: the check is then the check of the manifest of those bytes (#958).

    Raises
    ------
    PackageError
        If the manifest cannot be read ([`read_manifest`][]).
    """
    from tether.imaging.map_asset import project_map_links  # noqa: PLC0415
    from tether.io.movie_identity import content_sha256, frame_files  # noqa: PLC0415

    def asked(_: int) -> None:
        if cancel is not None:
            cancel.raise_if_cancelled()

    package = Path(package)
    manifest = read_manifest(package, data=data)
    problems: list[str] = []
    root = package.resolve()

    def linked(file: Path) -> bool:
        """Whether ``file`` is a link, or is through a link outside the package."""
        return file.is_symlink() or (file.exists() and not file.resolve().is_relative_to(root))

    problems += [
        f"{name} is a link, not a file of the package"
        for name in (MANIFEST_NAME, README_NAME)
        if linked(package / name)
    ]
    if not any(entry.kind == "project" for entry in manifest.entries):
        problems.append("the package holds no project")
    readme = package / README_NAME
    try:
        same = readme.is_file() and readme.read_text(encoding="utf-8") == manifest.readme
    except UnicodeDecodeError:  # not UTF-8, so not the text of the manifest (#2006)
        same = False
    if not same:
        problems.append(f"{README_NAME} is not the README text of the manifest")
    by_path = {entry.path: entry for entry in manifest.entries}
    for file in sorted(p for p in package.rglob("*") if p.is_file()):
        relative = file.relative_to(package).as_posix()
        if relative not in by_path and relative not in (MANIFEST_NAME, README_NAME):
            problems.append(f"{relative} is in the package but not in the manifest")
    if manifest.version < (needed := _manifest_version(e.kind for e in manifest.entries)):
        problems.append(
            f"the manifest is version {manifest.version}, and an entry of it needs {needed}"
        )
    whole: set[str] = set()
    for entry in manifest.entries:
        file = package / entry.path
        if linked(file):
            problems.append(f"{entry.path} is a link, not a copy in the package")
            continue
        if not file.is_file():
            problems.append(f"{entry.path} is missing")
            continue
        size, checksum = _sha256(file, cancel)
        if (size, checksum) != (entry.size, entry.sha256):
            problems.append(f"{entry.path} has another size or checksum than the manifest")
            continue
        whole.add(entry.path)
    projects: dict[str, dict[str, tuple[str, str, str]]] = {}
    maps: dict[str, set[tuple[str, str, str]]] = {}
    movies: dict[str, dict[str, tuple[str, ...]]] = {}
    for path in sorted(whole):
        if by_path[path].kind == "project":
            records = _records(package / path)
            projects[path] = {
                r.source_id: (identity, r.derived_from, r.recipe) for r, identity in records
            }
            movies[path] = _movie_sources(r for r, _ in records)
            maps[path] = {
                (m.calibration_id, m.map_id, m.sha256.lower())
                for m in project_map_links(package / path)
            }
    recorded = {
        (link.get("project"), link.get("source_id"))
        for entry in manifest.entries
        for link in entry.links
        if link.get("rel") == "source"
    }
    calibrations = {
        (link.get("project"), link.get("calibration_id"))
        for entry in manifest.entries
        for link in entry.links
        if link.get("rel") == "calibration"
    }
    # The frame files that each .vsi file of the package has in its _<name>_ folder.
    found = {entry.path: frame_files(package / entry.path) for entry in manifest.entries}
    frames = {
        path: frozenset(f.relative_to(package).as_posix() for f in files)
        for path, files in found.items()
    }
    for path in sorted(projects):
        problems += [
            f"{path} records the source {source_id}, which no entry of the manifest is"
            for source_id in sorted(projects[path])
            if (path, source_id) not in recorded
        ]
        problems += [
            f"{path} records the map file of calibration {cid}, which no entry is"
            for cid in sorted({c for c, _, _ in maps[path]})
            if (path, cid) not in calibrations
        ]
    problems += _check_records(package, manifest, movies)
    for entry in manifest.entries:
        if entry.kind in _RECORD_KINDS:
            continue
        if not entry.links and entry.kind != "project":
            problems.append(f"{entry.path} has no link")
        actual = None
        for link in entry.links:
            problem = _check_link(entry, link, by_path, frames, projects, maps, recorded)
            if problem is None and link.get("rel") == "source" and entry.path in whole:
                identity = projects[link["project"]][link["source_id"]][0]
                if not identity:
                    problem = "its project records no checksum of it"
                elif frames[entry.path] <= whole:
                    # Only frame files that are listed, whole copies are read: each other one
                    # (a link, an unlisted file, another checksum) is already a problem.
                    if actual is None:
                        actual = content_sha256(
                            package / entry.path,
                            entry.sha256,
                            frames=found[entry.path],
                            on_block=asked,
                        )
                    if identity != actual:
                        problem = "its project records another checksum"
            if problem is not None:
                problems.append(f"{entry.path}: the link {_link_key(link)}: {problem}")
    asked(0)
    return tuple(problems)


def _check_records(
    package: Path, manifest: Manifest, movies: Mapping[str, Mapping[str, tuple[str, ...]]]
) -> list[str]:
    """Check each analysis set, result snapshot and data table of a package (#1853).

    The project copies hold the records, so the entries are planned again from the copies: an
    entry must have the checksum and the links of that plan, and each entry of that plan must be
    in the manifest, but for a file of ``_FIGURE_KINDS``, which the caller of the plan could
    leave out (#2432). ``movies`` holds the [`_movie_sources`][] of each whole project copy.
    """
    from tether.project.analysis_sets import (  # noqa: PLC0415
        OWNER,
        _is_linked,
        read_analysis_set_version,
        read_project_links,
    )
    from tether.project.snapshots import read_result_snapshot  # noqa: PLC0415

    entries = {e.path: e for e in manifest.entries if e.kind in _RECORD_KINDS}
    problems: list[str] = []
    chosen: dict[str, _Chosen] = {}
    named = {
        (link.get("owner"), link.get("ref"), link.get("project"))
        for entry in entries.values()
        for link in entry.links
        if link.get("rel") == "member"
    }
    for path, entry in entries.items():
        for link in entry.links:
            owner = link.get("project", "")
            if link.get("rel") != "record" or owner not in movies:
                continue
            copy = package / owner
            try:
                if entry.kind == "analysis_set":
                    number = int(link["set_version"])
                    record: Any = read_analysis_set_version(copy, link["set_id"], number)
                else:
                    record = read_result_snapshot(copy, int(link["snapshot_version"]))
                chosen.setdefault(owner, _Chosen(copy)).add(record)
            except _PROJECT_ERRORS as exc:
                problems.append(f"{path}: {owner} does not have the record ({exc})")
    expected: dict[str, tuple[str, str, set[str]]] = {}
    for owner, records in chosen.items():
        try:
            links = read_project_links(records.owner)
            members = {OWNER: (records.owner, owner)}
            for ref in records.references:
                # Of two copies of one project, the one that the manifest names for this owner:
                # a copy of the owner has the same ``ref``, and can have another member file.
                places = sorted(movies, key=lambda p: (((owner, ref, p) not in named), p))
                for place in places if ref != OWNER else ():
                    if _is_linked(package / place, links[ref]):
                        members[ref] = (package / place, place)
                        break
            gone = [ref for ref in records.references if ref not in members]
            if gone:
                problems += [f"{owner}: the project {ref} of its set is no entry" for ref in gone]
                continue
            files, found = _record_files(records, members, movies)
        except _PROJECT_ERRORS as exc:
            problems.append(f"{owner}: a record cannot be read ({exc})")
            continue
        problems += found
        for file in files:
            held = expected.setdefault(file.path, (file.kind, file.identity, set()))[2]
            held.update(_link_key(link) for link in file.links)
    for path in sorted(expected.keys() - entries.keys()):
        if expected[path][0] in _FIGURE_KINDS:
            continue
        problems.append(f"{path} is a part of a record of the package, but not in the manifest")
    for path, entry in entries.items():
        if path not in expected:
            problems.append(f"{path} is no record of a whole project entry")
            continue
        kind, sha256, links_of = expected[path]
        if entry.kind != kind:
            problems.append(f"{path} has the kind {entry.kind}, and it is a {kind}")
        if entry.sha256 != sha256:
            problems.append(f"{path} is not the record that its project stores")
        have = {_link_key(link) for link in entry.links}
        problems += [f"{path} does not have the link {key}" for key in sorted(links_of - have)]
        problems += [
            f"{path}: the link {key}: the project copies do not confirm it"
            for key in sorted(have - links_of)
        ]
    return problems


def _check_link(
    entry: ManifestEntry,
    link: Mapping[str, str],
    by_path: Mapping[str, ManifestEntry],
    frames: Mapping[str, frozenset[str]],
    projects: Mapping[str, Mapping[str, tuple[str, str, str]]],
    maps: Mapping[str, set[tuple[str, str, str]]],
    recorded: set[tuple[str | None, str | None]],
) -> str | None:
    """Return why ``link`` of ``entry`` does not hold, or ``None`` when it holds."""
    rel = link.get("rel")
    if rel not in _RELS:
        return f"the rel {rel!r} is unknown"
    if rel == "part_of":
        target = by_path.get(link.get("entry", ""))
        if target is None or target.kind not in _SOURCE_KINDS:
            return "no such source entry"
        return None if entry.path in frames[target.path] else "it is no frame file of that source"
    project = link.get("project", "")
    if project not in projects:
        return "it names no whole project entry"
    if rel == "calibration":
        key = (link.get("calibration_id", ""), link.get("map_id", ""), entry.sha256)
        return None if key in maps[project] else "no calibration of the project used this map"
    record = projects[project].get(link.get("source_id", ""))
    if record is None:
        return "the project records no such source"
    if (link.get("derived_from", ""), link.get("recipe", "")) != record[1:]:
        return "the project records another original or recipe"
    if record[1] and (project, record[1]) not in recorded:
        return "the original of this derived file is not in the package"
    return None
