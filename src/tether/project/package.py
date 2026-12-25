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
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path, PurePosixPath, PureWindowsPath
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable, Mapping

    from tether.project.jobs import CancelToken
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
#: The newest manifest version this Tether reads and the one it writes.
PACKAGE_VERSION = 1
MANIFEST_NAME = "manifest.json"
_SHA256 = re.compile(r"[0-9a-f]{64}")
README_NAME = "README.txt"

#: Each entry kind and the folder of its files. ``movie_frame`` files stay beside their
#: ``.vsi`` movie. ``analysis_set`` and ``result_snapshot`` are named now and written by
#: #1853 (ADR-0166).
_FOLDERS = {
    "project": "projects",
    "movie": "movies",
    "movie_frame": "movies",
    "bead_video": "map-sources",
    "map_image": "map-sources",
    "map": "maps",
    "analysis_set": "analysis-sets",
    "result_snapshot": "results",
}
ENTRY_KINDS = tuple(_FOLDERS)
_RELS = ("source", "part_of", "calibration")
#: The kinds of a source registry file (#912); a ``.vsi`` one of each has frame files.
_SOURCE_KINDS = ("movie", "bead_video", "map_image")
_CHUNK = 1 << 20
#: What the read of a file that is not a whole Tether project can raise.
_PROJECT_ERRORS = (OSError, KeyError, RuntimeError, TypeError, ValueError)

_README_FOLDERS = {
    "projects": "The Tether project files (.tether). Each is an HDF5 file: h5py or any HDF5 "
    "reader opens it. A project file can hold the path of a movie outside its folder and "
    "the names of its curators.",
    "movies": "The raw movies that the projects were made from. A .vsi movie keeps the "
    "folder of its .ets frame files beside it.",
    "map-sources": "The bead videos and map images that the projects record as the sources "
    "of a channel map.",
    "maps": "The map files that the projects used to bring the two channels together.",
    "analysis-sets": "The frozen analysis sets.",
    "results": "The result snapshots.",
}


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
    manifest.
    """

    source: Path
    path: str
    kind: str
    size: int
    identity: str
    links: tuple[Mapping[str, str], ...] = ()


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
    ``placeholders`` names each project and map file that was not read because a cloud
    provider keeps its data (``download=False`` only, #1899), and ``source_placeholders``
    each source whose data, or the data of a frame file of it, the copy would download
    (``download=False`` only, #2204).
    """

    files: tuple[PlannedFile, ...]
    missing: tuple[str, ...] = ()
    unverified: tuple[str, ...] = ()
    missing_sources: tuple[MissingSource, ...] = ()
    duplicates: tuple[PlannedFile, ...] = ()
    unverified_sources: tuple[Path, ...] = ()
    placeholders: tuple[str, ...] = ()
    source_placeholders: tuple[str, ...] = ()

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


def plan_package(
    projects: Iterable[str | os.PathLike[str]],
    *,
    map_files: Iterable[str | os.PathLike[str]] = (),
    located: Mapping[tuple[str | os.PathLike[str], str], str | os.PathLike[str]] | None = None,
    download: bool = True,
    cancel: CancelToken | None = None,
) -> PackagePlan:
    """Plan the package of ``projects``: each project, its sources and its map files.

    A read: nothing is copied or written. The SHA-256 of each project and of each map file
    is read now. A source enters with the checksum its project records.

    A map file is given in ``map_files``, because a project records only its name and its
    checksum (ADR-0146). Each one must be the map file of a calibration of a project.

    ``located`` maps a project and a source id, the ``project`` and the ``source_id`` of a
    [`MissingSource`][], to the file to use in the place of the path that the project
    records: a source found again on this computer (#952). It is used for that project only,
    because two projects can record the same source id (#1899). The project is not changed,
    and nothing here shows that the file is the source; the check of
    [`tether.project.package_check`][] does, by its checksum.

    A project, a source or a map file that cannot be read is listed in ``missing`` with the
    reason. With ``download=False``, a project or a map file that a cloud provider keeps as a
    placeholder ([`is_placeholder`][tether.services.movie_locations.is_placeholder]) is not
    read and is listed in ``placeholders``. A source that is one, or that has a frame file
    that is one, is listed in ``source_placeholders``, once for each file. The plan never
    reads a source.

    ``cancel`` is asked between the blocks of each project and map file read.

    Raises
    ------
    PackageError
        If no project is given, or a map file is the map of no calibration. The second is
        not known, and not raised, while a project was not read.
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

    def add(planned: PlannedFile) -> None:
        held = files.get(planned.path)
        if held is not None and held.source != planned.source:
            # One entry stands for both files; the check reads the other one too (#958).
            duplicates.append(held)
        both = planned.links if held is None else (*held.links, *planned.links)
        links = tuple({_link_key(link): link for link in both}.values())
        files[planned.path] = PlannedFile(
            planned.source, planned.path, planned.kind, planned.size, planned.identity, links
        )

    maps: dict[str, tuple[Path, int]] = {}
    maps_unread = False
    # In path order, so that of two map files with the same content the same one is kept.
    for map_path in sorted({Path(m).absolute() for m in map_files}):
        if not download and is_placeholder(map_path):
            placeholders.append(placeholder_text("map file", map_path))
            maps_unread = True
            continue
        try:
            size, checksum = _sha256(map_path, cancel)
        except (OSError, ValueError) as exc:
            missing.append(f"map file: {map_path} cannot be read ({exc})")
            maps_unread = True
            continue
        maps.setdefault(checksum, (map_path, size))
    used_maps: set[str] = set()
    projects_unread = False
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
    unused = sorted(str(p) for sha, (p, _) in maps.items() if sha not in used_maps)
    if unused and not projects_unread:
        raise PackageError("these map files are the map of no calibration:", unused)
    return PackagePlan(
        tuple(files[p] for p in sorted(files)),
        tuple(missing),
        tuple(dict.fromkeys(unverified)),
        tuple(missing_sources),
        tuple(duplicates),
        tuple(dict.fromkeys(unverified_sources)),
        tuple(placeholders),
        tuple(source_placeholders.values()),
    )


def _readme(paths: Iterable[str], tether_version: str) -> str:
    folders = sorted({path.split("/", 1)[0] for path in paths})
    lines = [
        f"This folder is a data package that Tether {tether_version} wrote.",
        "",
        "manifest.json lists each file of the package: its path, its kind, its size in",
        "bytes, its SHA-256 checksum and its links to the other files. Check a file with",
        "any SHA-256 tool, for example sha256sum. Each file is in a folder named by the",
        "first 12 characters of its SHA-256 checksum, under its file name.",
        "",
    ]
    lines += [f"{folder}/: {_README_FOLDERS[folder]}" for folder in folders]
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
    readme = _readme((f.path for f in plan.files), version)
    entries = tuple(
        ManifestEntry(f.path, f.kind, f.size, f.identity or "0" * 64, f.links) for f in plan.files
    )
    now = datetime.now(UTC).isoformat(timespec="microseconds")
    manifest = Manifest(PACKAGE_VERSION, now, version, readme, entries)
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
            size, checksum = _sha256(planned.source, cancel, advance, copy_to=target)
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
        readme = _readme((f.path for f in plan.files), version)
        manifest = Manifest(
            PACKAGE_VERSION,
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
    this map file. An empty result means the package is whole. A read: nothing is written.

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
    for path in sorted(whole):
        if by_path[path].kind == "project":
            projects[path] = {
                r.source_id: (identity, r.derived_from, r.recipe)
                for r, identity in _records(package / path)
            }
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
    for entry in manifest.entries:
        if not entry.links and entry.kind not in ("project", "analysis_set", "result_snapshot"):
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
