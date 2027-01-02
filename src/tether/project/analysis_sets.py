# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""Named analysis sets and their frozen versions (#934, PRD §7.7, ADR-0178).

An analysis set says which molecules of which projects are analyzed together, and how. One
project, the *owner*, stores it. The set can take molecules from the owner and from other
projects, which are read read-only, without their locks (ADR-0077).

* [`link_project`][] gives another project a reference in the owner. The reference has the
  path of the project and a checksum of its identity, so a project that moved is linked again
  with [`relink_project`][] only when the checksum says that it is the same project.
* [`save_analysis_set`][] stores a revision of a set's [`AnalysisSetDefinition`][]. To remove
  a member, save a definition without it: no data of a project changes.
* [`check_analysis_set`][] returns what a freeze would refuse and each molecule that is in
  the set two times. [`freeze_analysis_set`][] stores a version: the trace ids, the windows,
  the correction version of each member project and the replicate of each movie. No later
  action changes a version.
* An [`AnalysisSetVersion`][] is a
  [`MoleculeSelection`][tether.analysis.selection.MoleculeSelection], so each population
  function takes it as ``molecule_keys``. It names molecules only: the caller reads apparent or
  corrected E as ``version.definition.mode`` says. Those functions read the traces, windows and
  labels a project has now. A version whose molecules changed since the freeze is therefore refused
  ([`AnalysisSetOutdated`][]), and [`AnalysisSetVersion.changes`][] says what changed.
* A population function reads one project. To read a condition group from all its projects, give
  it [`VersionSeries.source`][] as the project: a [`PooledProjects`][] when the molecules are
  not all in one project (ADR-0183).

**A record made from a version** (a fit, a result snapshot) records the input
``("analysis_set_version", version.instance)`` with the identity ``version.identity``
([`tether.project.jobs`][], ADR-0126). The freeze of the next version of the set then marks
that record stale (edges 23 and 24 of ADR-0103).

**Stored, never changed.** ``/settings/analysis_sets`` and ``/settings/analysis_set_versions``
are append-only compound datasets, and ``/settings/analysis_set_projects`` holds one dataset
for each linked project. All are created on first use, so ``SCHEMA_VERSION`` does not change.
"""

from __future__ import annotations

import hashlib
import json
import os
import uuid
from collections import Counter
from collections.abc import Callable, Iterable, Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass, field, fields, replace
from datetime import UTC, datetime
from enum import StrEnum
from pathlib import Path
from typing import Any, NamedTuple, NoReturn

import numpy as np

from tether.project.core import Project
from tether.project.correction_states import Actor, AnalysisMode

__all__ = [
    "OWNER",
    "AnalysisSet",
    "AnalysisSetCheck",
    "AnalysisSetDefinition",
    "AnalysisSetOutdated",
    "AnalysisSetRefused",
    "AnalysisSetVersion",
    "FrozenMolecule",
    "FrozenMovie",
    "MoleculeFilter",
    "PooledPart",
    "PooledProjects",
    "ProjectLink",
    "ProjectMismatch",
    "SetScope",
    "VersionSeries",
    "check_analysis_set",
    "count_analysis_sets",
    "freeze_analysis_set",
    "link_project",
    "read_analysis_set",
    "read_analysis_set_version",
    "read_analysis_set_versions",
    "read_analysis_sets",
    "read_project_links",
    "relink_project",
    "save_analysis_set",
]

#: The reference of the owning project to itself.
OWNER = "owner"

_NODE = "analysis_set_version"
_SETTINGS = "settings"
_SETS = "analysis_sets"
_VERSIONS = "analysis_set_versions"
_LINKS = "analysis_set_projects"
_NAMED = 5  # how many names a message lists


def _dtype(number: str, *texts: str) -> np.dtype:
    import h5py  # noqa: PLC0415

    text = h5py.string_dtype(encoding="utf-8")
    common = ("name", *texts, "by", "actor", "timestamp", "app_version")
    return np.dtype([("set_id", text), (number, "<i8"), *((name, text) for name in common)])


#: The row layout of ``/settings/analysis_sets``: one row for each saved revision of a set.
SETS_DTYPE = _dtype("revision", "definition", "definition_sha256")
#: The row layout of ``/settings/analysis_set_versions``: one row for each frozen version.
VERSIONS_DTYPE = _dtype("version", "document", "document_sha256")


class MoleculeFilter(StrEnum):
    """Which members a freeze takes. The value is the stored text."""

    #: Each molecule that is not rejected, without the undecided ones that a finished
    #: curation leaves out (ADR-0171). The default.
    NOT_REJECTED = "not_rejected"
    #: Accepted molecules only.
    ACCEPTED = "accepted"


class SetScope(StrEnum):
    """How the molecules of a set are analyzed. The value is the stored text."""

    POOLED = "pooled"
    PER_MOVIE = "per_movie"


class AnalysisSetRefused(ValueError):  # noqa: N818 - named for what the caller sees
    """A set that cannot be frozen; ``problems`` holds each reason."""

    def __init__(self, name: str, problems: Iterable[str]) -> None:
        self.problems = tuple(problems)
        super().__init__(f"the analysis set {name!r} cannot be frozen: " + "; ".join(self.problems))


class AnalysisSetOutdated(ValueError):  # noqa: N818 - named for what the caller sees
    """A frozen version whose molecules changed; ``changes`` holds each difference."""

    def __init__(self, label: str, changes: Iterable[str]) -> None:
        self.changes = tuple(changes)
        super().__init__(
            f"{label} does not describe the data as it is now: "
            + "; ".join(self.changes)
            + ". Freeze a new version of the set to analyze it"
        )


class ProjectMismatch(ValueError):  # noqa: N818 - named for what the caller sees
    """A project file that is not, by its checksum, the project that was linked."""


@dataclass(frozen=True)
class AnalysisSetDefinition:
    """What a set is, before a freeze.

    Projects are named by reference: [`OWNER`][] or the value [`link_project`][] returned.
    """

    name: str
    mode: AnalysisMode
    #: The ``molecule_key`` of each member, by project reference.
    members: Mapping[str, tuple[str, ...]] = field(default_factory=dict)
    molecule_filter: MoleculeFilter = MoleculeFilter.NOT_REJECTED
    scope: SetScope = SetScope.POOLED
    #: Whether a time or a rate is read from the set: its movies then need one frame time.
    kinetic: bool = True
    #: The ``(project reference, condition_id)`` pairs of each named condition group. A
    #: condition in no group stays separate, in each project (ADR-0068).
    groups: Mapping[str, tuple[tuple[str, str], ...]] = field(default_factory=dict)
    #: The biological replicate of a movie, by project reference and ``movie_id``, for the
    #: movies the user gave one.
    biological_replicates: Mapping[str, Mapping[str, str]] = field(default_factory=dict)

    def __post_init__(self) -> None:
        """Put each field in its one stored form, and refuse a form that says two things."""
        if not isinstance(self.name, str) or not self.name.strip():
            raise ValueError("an analysis set needs a name")
        if any(isinstance(keys, str | bytes) for keys in self.members.values()):
            raise TypeError("the members of a project are a list of molecule keys, not a string")
        members = {str(ref): tuple(sorted(set(keys))) for ref, keys in self.members.items()}
        groups = {
            str(name): tuple(sorted({(str(ref), str(cond)) for ref, cond in pairs}))
            for name, pairs in self.groups.items()
        }
        if any(not name.strip() for name in groups):
            raise ValueError("a condition group needs a name")
        for (ref, cond), n in Counter(p for pairs in groups.values() for p in pairs).items():
            if n > 1:
                raise ValueError(f"the condition {cond!r} of {ref!r} is in {n} groups")
        replicates = {
            str(ref): {str(movie): str(label) for movie, label in movies.items()}
            for ref, movies in self.biological_replicates.items()
            if movies
        }
        if any(not label.strip() for movies in replicates.values() for label in movies.values()):
            raise ValueError("a biological replicate needs a label")
        for name, value in (
            ("name", self.name.strip()),
            ("mode", AnalysisMode(self.mode)),
            ("members", {ref: keys for ref, keys in members.items() if keys}),
            ("molecule_filter", MoleculeFilter(self.molecule_filter)),
            ("scope", SetScope(self.scope)),
            ("kinetic", bool(self.kinetic)),
            ("groups", groups),
            ("biological_replicates", replicates),
        ):
            object.__setattr__(self, name, value)

    @property
    def references(self) -> frozenset[str]:
        """Each project reference the definition names."""
        grouped = {ref for pairs in self.groups.values() for ref, _ in pairs}
        return frozenset({*self.members, *grouped, *self.biological_replicates})

    def to_dict(self) -> dict[str, Any]:
        """Return the stored form, without the name: a new name is not a new version."""
        return {f.name: getattr(self, f.name) for f in fields(self) if f.name != "name"}

    @classmethod
    def from_dict(cls, name: str, data: Mapping[str, Any]) -> AnalysisSetDefinition:
        """Read the form [`to_dict`][] wrote."""
        return cls(name=name, **data)


@dataclass(frozen=True)
class AnalysisSet:
    """The latest saved revision of a set."""

    set_id: str
    revision: int
    definition: AnalysisSetDefinition
    saved_by: Actor
    saved_at: str


@dataclass(frozen=True)
class ProjectLink:
    """Another project that sets of the owner refer to."""

    ref: str
    #: The file, from the stored path (relative to the folder of the owner).
    path: Path
    #: What the checksum covers: ``movies``, or ``molecules`` in a project with no movie.
    anchor: str
    ids: tuple[str, ...]
    sha256: str


@dataclass(frozen=True)
class FrozenMovie:
    """A movie of a version. ``movie_id`` is empty for traces imported with no movie."""

    project: str
    movie_id: str
    generation_id: str
    #: Seconds per frame, or ``None`` when the project does not know it.
    frame_time: float | None
    frame_time_verified: bool
    #: The movie itself: its SHA-256, so a movie in two projects is one replicate. ``None``
    #: for traces with no movie.
    technical_replicate: str | None
    #: The label the user gave, else ``None``.
    biological_replicate: str | None


@dataclass(frozen=True)
class FrozenMolecule:
    """A molecule of a version: its trace id, its key and the frames that are analyzed."""

    project: str
    molecule_id: str
    molecule_key: str
    movie_id: str
    condition_id: str
    #: The condition group, or ``""``.
    group: str
    #: The first frame and the frame after the last one.
    window: tuple[int, int]


@dataclass(frozen=True)
class AnalysisSetCheck:
    """What a freeze of a set would do now. ``problems`` is empty when it is possible."""

    problems: tuple[str, ...]
    #: Each ``molecule_key`` that is in the set two or more times, with the
    #: ``(project reference, molecule_id)`` of each place.
    duplicates: Mapping[str, tuple[tuple[str, str], ...]]
    n_molecules: int


class PooledPart(NamedTuple):
    """One project of a [`PooledProjects`][]."""

    project: Project
    #: What is in front of each movie id and molecule id of the project: nothing for the
    #: project that the models are read from, else the reference and a ``/``.
    prefix: str
    #: What a model of that project calls this one: [`OWNER`][] for itself. ``None`` when that
    #: project does not own the set, because its references are then not those of the set.
    fit_ref: str | None


class PooledProjects(Project):
    """The projects of one series of a version, which the analysis reads as one (ADR-0183).

    Only [`VersionSeries.source`][] and [`AnalysisSetVersion.source`][] make one. Its path is that
    of the project that the models are read from. It is for reading: it has no lock, and each
    write is refused.
    """

    def __init__(
        self, main: Project, parts: tuple[PooledPart, ...], molecules: tuple[FrozenMolecule, ...]
    ) -> None:
        super().__init__(main.path)
        self.parts = parts
        self._molecules = molecules

    def check(self, selection: object) -> None:
        """Raise unless these projects were opened for ``selection`` and are still its projects.

        ``TypeError`` is for a selection that is no series and no version: it does not say which
        project each key is in. ``ValueError`` is for other molecules, and for a project that was
        linked again at another path after this object was made.
        """
        if not isinstance(selection, VersionSeries | AnalysisSetVersion):
            raise TypeError(
                "several projects are read with the analysis-set version or series that they are "
                "of, because a list of keys does not say which project each one is in"
            )
        if selection.molecules != self._molecules:
            raise ValueError(
                "these projects were opened for other molecules than those of the selection: "
                "call source() of the series or version that is read"
            )
        now = selection.source(Project(self.path))
        if not isinstance(now, PooledProjects) or now._places() != self._places():
            raise ValueError(
                "a project of the analysis set was linked again after these projects were "
                "opened: call source() again"
            )

    def _places(self) -> list[tuple[str, Path, str | None]]:
        return [(part.prefix, part.project.path, part.fit_ref) for part in self.parts]

    def _refuse(self, *_: object, **__: object) -> NoReturn:
        raise TypeError("several projects that are read as one cannot be locked or written")

    acquire_lock = refresh_lock = steal_lock = release_lock = write_lock = _refuse
    _assert_writable = _assert_held_lock = _refuse


@dataclass(frozen=True)
class VersionSeries:
    """One series of a version: a condition, and one movie of it in a per-movie set."""

    version: AnalysisSetVersion = field(repr=False)
    label: str
    molecules: tuple[FrozenMolecule, ...] = field(repr=False)

    def molecule_keys_in(self, project: Project) -> tuple[str, ...]:
        """Return the keys of the series in ``project``, as the version does.

        Also raises ``ValueError`` when a molecule of another series has one of the keys: an
        analysis selects by key, so it would read that molecule too.
        """
        return self.version._keys_in(project, self.molecules)

    def source(self, project: Project) -> Project:
        """Return what a population function reads for the series, as the version does."""
        return self.version._source(project, self.molecules)


@dataclass(frozen=True)
class AnalysisSetVersion:
    """A frozen version of a set, which [`freeze_analysis_set`][] stored."""

    set_id: str
    version: int
    #: The set as it was frozen, with its members before the molecule filter.
    definition: AnalysisSetDefinition
    #: For each project reference: ``correction_version``, ``factors_sha256``,
    #: ``review_snapshot``, ``review_snapshot_sha256`` (``None`` where the project has none)
    #: and the members the filter left out, ``n_rejected`` and ``n_undecided``.
    projects: Mapping[str, Mapping[str, Any]]
    movies: tuple[FrozenMovie, ...]
    molecules: tuple[FrozenMolecule, ...]
    sha256: str
    frozen_by: Actor
    frozen_at: str
    app_version: str
    owner_path: Path = field(repr=False)
    #: The stored JSON text of the version, which ``sha256`` is the checksum of.
    document: str = field(repr=False)

    @property
    def instance(self) -> str:
        """The instance id of the version in the dependency graph (ADR-0103)."""
        return _instance(self.set_id, self.version)

    @property
    def identity(self) -> str:
        """The identity of the version in the dependency graph: its number and SHA-256."""
        return _identity(self.version, self.sha256)

    @property
    def duplicates(self) -> dict[str, tuple[tuple[str, str], ...]]:
        """Each molecule that is in the version two times ([`AnalysisSetCheck`][])."""
        return _duplicates(self.molecules)

    def series(self) -> tuple[VersionSeries, ...]:
        """Return the series of the version, in the order of the molecules.

        A condition group is one series. A condition in no group is one for each project, so
        nothing pools two projects that the user did not group. In a per-movie set each
        series is split by movie.

        Two series of a version that was frozen before #2632 can have the same label. A freeze
        refuses that now.
        """
        found = _series(self.molecules, len(self.projects) > 1, self.definition.scope)
        return tuple(VersionSeries(self, label, rows) for label, rows in found)

    def molecule_keys_in(self, project: Project) -> tuple[str, ...]:
        """Return the ``molecule_key`` of each molecule of the version in ``project``.

        Empty for a project that is not in the version (ADR-0109).

        Raises
        ------
        AnalysisSetOutdated
            The molecules, windows, traces, frame times or corrections of ``project`` are
            not the frozen ones, so an analysis now would not be one of this version.
        ProjectMismatch
            ``project`` is a linked project that moved: link it again first.
        ValueError
            ``project`` is missing or offline, so nobody can say whether it is in the version.
        """
        return self._keys_in(project, self.molecules)

    def source(self, project: Project) -> Project:
        """Return what a population function reads for all molecules of the version (ADR-0183).

        This is ``project`` when it holds them all, else a [`PooledProjects`][] of each project
        that holds one. ``project`` is where the models are read from. Give the population
        function the version as ``molecule_keys`` too.

        Raises
        ------
        ValueError
            The molecules are in several projects and not in one condition group: nothing pools
            two projects that the user did not group. Or a ``molecule_key`` is in two of the
            projects, and one molecule is not counted two times. Or a project is missing,
            offline or not the linked one. The message names the projects.
        """
        return self._source(project, self.molecules)

    def _source(self, project: Project, molecules: tuple[FrozenMolecule, ...]) -> Project:
        links = read_project_links(self.owner_path)
        here, _ = self._references_at(project.path, links)
        refs = [ref for ref in self.projects if any(m.project == ref for m in molecules)]
        if set(refs) <= set(here):
            return project
        label = f"version {self.version} of the analysis set {self.definition.name!r}"
        if len(refs) > 1 and ("" in (groups := {m.group for m in molecules}) or len(groups) > 1):
            names = _named(self._name_of(ref, links) for ref in refs)
            raise ValueError(
                f"{label} has molecules of {len(refs)} projects ({names}) that are not in one "
                "condition group, so they are not read as one: group their conditions in the "
                "set, or read each series of the version"
            )
        holders = {key: {ref for ref, _ in at} for key, at in _duplicates(molecules).items()}
        shared = sorted(key for key, held in holders.items() if len(held) > 1)
        if shared:
            named = set().union(*(holders[key] for key in shared))
            names = _named(self._name_of(ref, links) for ref in refs if ref in named)
            raise ValueError(
                f"{label} has {len(shared)} molecule key(s) that are in more than one project "
                f"({names}): {_named(shared)}. A molecule is not counted two times, so "
                "keep each of these keys in one project of the set, and freeze the set again"
            )
        problems = [
            f"{links[ref].path.name} {why}"
            for ref in refs
            if ref != OWNER and ref not in here and (why := _link_problem(links[ref]))
        ]
        if problems:
            raise ValueError(f"{label} cannot be read from each project: {'; '.join(problems)}")
        paths = [self._path_of(ref, links) for ref in refs]
        twice = [p for i, p in enumerate(paths) if any(_same_file(p, q) for q in paths[:i])]
        if twice:  # a key is looked up by file, so each of the references would give all keys
            raise ValueError(
                f"{label} names one project file two times ({_named(p.name for p in twice)}), and "
                "a molecule is not counted two times: keep one of the two in the set, and freeze "
                "the set again"
            )
        owns = _same_file(self.owner_path, project.path)
        return PooledProjects(
            project,
            tuple(
                PooledPart(project, "", OWNER)
                if ref in here
                else PooledPart(
                    Project.open(self._path_of(ref, links)),
                    f"{ref}/",
                    ref if owns else None,
                )
                for ref in refs
            ),
            molecules,
        )

    def _path_of(self, ref: str, links: Mapping[str, ProjectLink]) -> Path:
        return self.owner_path if ref == OWNER else links[ref].path

    def _name_of(self, ref: str, links: Mapping[str, ProjectLink]) -> str:
        return self._path_of(ref, links).name

    def movies_in(self, project: Project) -> dict[str, FrozenMovie]:
        """Return the movies of the version in ``project``, by ``movie_id``.

        Empty for a project that is not in the version. For a [`PooledProjects`][] these are the
        movies of each project, with the ids that a read of it gives them. Unlike
        [`molecule_keys_in`][], this does not check that the project is as it was at the freeze.
        """
        if isinstance(project, PooledProjects):
            return {
                part.prefix + movie_id if movie_id else "": replace(
                    movie, movie_id=part.prefix + movie_id if movie_id else ""
                )
                for part in project.parts
                for movie_id, movie in self.movies_in(part.project).items()
            }
        links = read_project_links(self.owner_path)
        paths = {r: self.owner_path if r == OWNER else links[r].path for r in self.projects}
        here = {ref for ref, path in paths.items() if _same_file(path, project.path)}
        return {m.movie_id: m for m in self.movies if m.project in here}

    def n_elsewhere(self, project: Project, molecules: Iterable[FrozenMolecule]) -> int:
        """Return how many of ``molecules`` are in another project than ``project`` (#2623).

        ``molecules`` are those of the version or of one of its series. A figure reads one
        project, so it leaves these out. Like [`movies_in`][], this does not check that the
        project is as it was at the freeze.
        """
        here, _ = self._references_at(project.path, read_project_links(self.owner_path))
        return sum(m.project not in here for m in molecules)

    def _references_at(
        self, path: Path, links: Mapping[str, ProjectLink]
    ) -> tuple[list[str], str | None]:
        """Return the references of the project at ``path``, and why it cannot be opened."""
        paths = {r: self.owner_path if r == OWNER else links[r].path for r in self.projects}
        here = [ref for ref, stored in paths.items() if _same_file(stored, path)]
        why = None if here == [OWNER] else _unavailable(path)
        if why is None:  # a project can be at the stored path of one that moved
            here = [r for r in here if r == OWNER or _is_linked(path, links[r])] or here
        return here, why

    def changes(self, paths: Mapping[str, Path] | None = None) -> tuple[str, ...]:
        """Return what changed since the freeze, in each project, or an empty tuple (a read).

        A project that is missing, offline or not the linked one is a change too: nobody can
        say that its data is as it was. ``paths`` gives, by reference, the file to read for a
        linked project that moved.
        """
        links = read_project_links(self.owner_path)
        for ref in links.keys() & (paths or {}).keys():
            links[ref] = replace(links[ref], path=paths[ref])
        return tuple(c for ref in self.projects for c in self._changes_in(ref, links))

    def _changes_in(self, ref: str, links: Mapping[str, ProjectLink]) -> list[str]:
        part = _part(self.owner_path, ref, self.definition, links)
        if part.problems:
            return part.problems
        name = part.name
        out = []
        old = {m.molecule_id: m for m in self.molecules if m.project == ref}
        new = {m.molecule_id: m for m in part.molecules}
        for n, what in ((len(old.keys() - new), "left"), (len(new.keys() - old), "joined")):
            if n:
                out.append(f"{name}: {n} molecule(s) {what} the set")
        movies = {m.movie_id: m for m in self.movies if m.project == ref}
        for before, now, kind, noun in (
            (old, new, FrozenMolecule, "molecule(s)"),
            (movies, {m.movie_id: m for m in part.movies}, FrozenMovie, "movie(s)"),
        ):
            both = before.keys() & now.keys()
            for f in fields(kind):
                n = sum(getattr(before[k], f.name) != getattr(now[k], f.name) for k in both)
                if n:
                    out.append(f"{name}: the {f.name.replace('_', ' ')} of {n} {noun} changed")
        if self.definition.mode is AnalysisMode.CORRECTED:
            for key in ("factors_sha256", "review_snapshot_sha256"):
                if self.projects[ref][key] != part.record[key]:
                    out.append(f"{name}: the {key.removesuffix('_sha256')} changed")
        return out

    def _keys_in(self, project: Project, molecules: Iterable[FrozenMolecule]) -> tuple[str, ...]:
        if isinstance(project, PooledProjects):  # its path is that of one of the projects
            raise TypeError("the molecules of several projects are named one project at a time")
        label = f"version {self.version} of the analysis set {self.definition.name!r}"
        links = read_project_links(self.owner_path)
        here, why = self._references_at(project.path, links)
        if here:
            changes = [c for ref in here for c in self._changes_in(ref, links)]
            if changes:
                raise AnalysisSetOutdated(label, changes)
            chosen = {m.molecule_id: m.molecule_key for m in molecules if m.project in here}
            keys = dict.fromkeys(chosen.values())
            both = {
                m.molecule_id
                for m in self.molecules
                if m.project in here and m.molecule_key in keys and m.molecule_id not in chosen
            }
            if both:
                raise ValueError(
                    f"a series of {label} cannot be selected: {len(both)} molecule(s) of another "
                    f"series have the same key as one of its molecules ({_named(sorted(both))}), "
                    "and an analysis selects by key"
                )
            return tuple(keys)
        others = [ref for ref in self.projects if ref != OWNER]
        if others and why is not None:
            raise ValueError(f"the project {project.path.name} {why}")
        for ref in others:
            if _is_linked(project.path, links[ref]):
                raise ProjectMismatch(
                    f"{project.path.name} is a member of {label} at another path; "
                    "link the project again"
                )
        return ()


# --- helpers ------------------------------------------------------------------------------------


def _text(value: object) -> str:
    return value.decode("utf-8") if isinstance(value, bytes) else str(value)


def _canonical(document: object) -> str:
    return json.dumps(document, sort_keys=True, separators=(",", ":"), allow_nan=False)


def _sha256(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="microseconds")


def _instance(set_id: str, version: int) -> str:
    return f"{set_id}/v{version}"


def _identity(version: int, sha256: str) -> str:
    return f"{version}:{sha256}"


def _movie_instance(ref: str, movie_id: str) -> str:
    """Return the instance of a movie's trace generation: the owner's are the ones it marks."""
    return movie_id if ref == OWNER else f"{ref}/{movie_id}"


def _named(names: Iterable[str]) -> str:
    every = list(names)
    more = f" and {len(every) - _NAMED} more" if len(every) > _NAMED else ""
    return ", ".join(every[:_NAMED]) + more


def _same_file(a: Path, b: Path) -> bool:
    try:
        return os.path.samefile(a, b)
    except OSError:
        return os.path.normcase(os.path.realpath(a)) == os.path.normcase(os.path.realpath(b))


def _duplicates(molecules: Iterable[FrozenMolecule]) -> dict[str, tuple[tuple[str, str], ...]]:
    places: dict[str, list[tuple[str, str]]] = {}
    for m in molecules:
        places.setdefault(m.molecule_key, []).append((m.project, m.molecule_id))
    return {key: tuple(at) for key, at in places.items() if len(at) > 1}


def _series(
    molecules: Iterable[FrozenMolecule], several: bool, scope: SetScope
) -> list[tuple[str, tuple[FrozenMolecule, ...]]]:
    """Return the label and the molecules of each series of a set of one or ``several`` projects."""
    by: dict[tuple[str, ...], list[FrozenMolecule]] = {}
    for m in molecules:
        head = [m.group] if m.group else [m.condition_id or "(no condition)"]
        if several and not m.group:
            head.append(m.project)
        if scope is SetScope.PER_MOVIE:
            head += [m.project, m.movie_id] if several and m.group else [m.movie_id]
        by.setdefault((str(bool(m.group)), *head), []).append(m)
    return [(" / ".join(key[1:]), tuple(rows)) for key, rows in by.items()]


def _label_problems(series: Iterable[tuple[str, tuple[FrozenMolecule, ...]]]) -> list[str]:
    """Return why a freeze refuses two series with one label, and the repair, or nothing (#2632)."""
    by: dict[str, list[str]] = {}
    for label, rows in series:
        by.setdefault(label, []).append(rows[0].group)
    equal = {label: groups for label, groups in by.items() if len(groups) > 1}
    if not equal:
        return []
    groups = dict.fromkeys(repr(g) for named in equal.values() for g in named if g)
    repair = (
        f"take the conditions out of the condition group {_named(groups)}, and put them in a "
        "group with another name"
        if groups
        else "put the conditions of one of them in a group with another name"
    )
    return [
        f"two series would have the same label ({_named(map(repr, equal))}), and a figure takes "
        f"a series by its label: {repair}"
    ]


@contextmanager
def _writing(project: Project, write_guard: Callable[[], None] | None) -> Iterator[Any]:
    """Open the owner for a small append, under its writer lock."""
    import h5py  # noqa: PLC0415

    from tether.project.correction_states import _transition_lock  # noqa: PLC0415
    from tether.project.correction_versions import _epoch_guard  # noqa: PLC0415

    with _transition_lock(project.path):
        guard = _epoch_guard(project, write_guard)
        guard()
        with h5py.File(project.path, "r+") as f:
            guard()
            yield f


def _rows(path: str | Path, dataset: str, dtype: np.dtype) -> np.ndarray:
    import h5py  # noqa: PLC0415

    with h5py.File(path, "r") as f:
        settings = f.get(_SETTINGS)
        if settings is None or dataset not in settings:
            return np.zeros(0, dtype=dtype)
        return settings[dataset][()]


def _append(f: Any, dataset: str, dtype: np.dtype, actor: Actor, **row: object) -> None:
    """Append one row to ``/settings/<dataset>`` of the open file, created on first use."""
    from tether.io.schema import _app_version  # noqa: PLC0415

    row |= {"by": actor.by, "actor": actor.name, "timestamp": _now(), "app_version": _app_version()}
    block = np.zeros(1, dtype=dtype)
    for name in dtype.names or ():
        block[name][0] = row[name]
    settings = f[_SETTINGS]
    if dataset not in settings:
        settings.create_dataset(dataset, shape=(0,), maxshape=(None,), dtype=dtype)
    ds = settings[dataset]
    n0 = ds.shape[0]
    ds.resize((n0 + 1,))
    try:
        ds[n0:] = block
    except BaseException:
        ds.resize((n0,))
        raise


# --- links to other projects --------------------------------------------------------------------


def _identity_rows(path: Path, anchor: str) -> dict[str, str]:
    """Return what the identity checksum reads: each movie's or molecule's id and checksum."""
    import h5py  # noqa: PLC0415

    column = {"movies": ("movie_id", "sha256"), "molecules": ("molecule_id", "molecule_key")}
    with h5py.File(path, "r") as f:
        table = f[anchor]["table"][()]
    key, value = column[anchor]
    return {_text(r[key]): _text(r[value]) for r in table}


def _digest(rows: Mapping[str, str], ids: Iterable[str]) -> str:
    return _sha256(_canonical(sorted([i, rows[i]] for i in ids)))


def _is_linked(path: Path, link: ProjectLink) -> bool:
    """Whether the project at ``path`` is, by its checksum, the project of ``link``."""
    try:
        rows = _identity_rows(path, link.anchor)
        return _digest(rows, link.ids) == link.sha256
    except KeyError:  # an id of the link, or the whole table, is not there
        return False


def _unavailable(path: Path) -> str | None:
    """Return why a project cannot be opened, or ``None``; an offline one is not fetched."""
    from tether.project.condition_model import (  # noqa: PLC0415
        SourceProjectUnavailableError,
        _check_available,
    )

    try:
        _check_available(path)
    except SourceProjectUnavailableError as exc:
        return {
            "missing": "is not at its stored path; link the project again",
            "offline": "is offline: its data is not on this disk, and Tether does not download it",
        }.get(exc.reason, "cannot be read")
    return None


def _link_problem(link: ProjectLink) -> str | None:
    """Return why a linked project cannot be read as the one that was linked, or ``None``."""
    why = _unavailable(link.path)
    try:
        if why is None and not _is_linked(link.path, link):
            why = "is not the project that was linked: its checksum differs"
    except OSError as exc:  # another program writes it now, or it is not a project
        why = f"cannot be read ({exc})"
    return why


def read_project_links(path: str | Path) -> dict[str, ProjectLink]:
    """Return each linked project of the owner at ``path``, by reference (a read)."""
    import h5py  # noqa: PLC0415

    folder = Path(path).absolute().parent
    links = {}
    with h5py.File(path, "r") as f:
        settings = f.get(_SETTINGS)
        for ref, ds in () if settings is None else settings.get(_LINKS, {}).items():
            links[ref] = ProjectLink(
                ref=ref,
                path=Path(os.path.normpath(folder / _text(ds.attrs["artifact_path"]))),
                anchor=_text(ds.attrs["anchor"]),
                ids=tuple(_text(i) for i in ds[()]),
                sha256=_text(ds.attrs["identity_sha256"]),
            )
    return links


def link_project(
    project: Project, other: str | Path, *, write_guard: Callable[[], None] | None = None
) -> str:
    """Give the project file ``other`` a reference in ``project``, and return it.

    A project that is linked already keeps its reference, and the owner itself is
    [`OWNER`][]. ``other`` is only read.

    Raises
    ------
    ValueError
        ``other`` is missing, offline or not a Tether project, or it has no movie and no
        molecule to know it by.
    tether.project.lock.LockedError
        If ``project`` does not hold the writer lock.
    """
    from tether.project.correction_states import _transition_lock  # noqa: PLC0415

    other = Path(other)
    if _same_file(project.path, other):
        return OWNER
    why = _unavailable(other)
    if why is not None:
        raise ValueError(f"the project {other.name} {why}")
    with _transition_lock(project.path):  # no other thread links between the read and the row
        return _reference_at(project.path, other) or _link(project, other, write_guard)


def _reference_at(owner: Path, path: Path) -> str | None:
    """Return the reference of the available project at ``path``, or ``None``.

    Another project can now have the path of one that moved, so the checksum decides too.
    """
    for link in read_project_links(owner).values():
        if _same_file(link.path, path) and _is_linked(path, link):
            return link.ref
    return None


def _link(project: Project, other: Path, write_guard: Callable[[], None] | None) -> str:
    """Store a new reference to the project file ``other``."""
    import h5py  # noqa: PLC0415

    from tether.project.sources import _stored_path  # noqa: PLC0415

    anchor = "movies"
    try:
        rows = _identity_rows(other, anchor)
        if not rows:
            anchor = "molecules"
            rows = _identity_rows(other, anchor)
    except (KeyError, OSError) as exc:
        raise ValueError(f"{other.name} cannot be read as a Tether project ({exc})") from exc
    if not rows:
        raise ValueError(f"the project {other.name} has no movie and no molecule")
    ref = f"prj-{uuid.uuid4().hex}"
    ids = sorted(rows)
    with _writing(project, write_guard) as f:
        ds = (
            f[_SETTINGS]
            .require_group(_LINKS)
            .create_dataset(ref, data=ids, dtype=h5py.string_dtype(encoding="utf-8"))
        )
        # ``artifact_path`` is the one attribute name a copy for sharing cuts to a file name.
        ds.attrs["artifact_path"] = _stored_path(project.path, other)
        ds.attrs["anchor"] = anchor
        ds.attrs["identity_sha256"] = _digest(rows, ids)
        ds.attrs["linked_utc"] = _now()
    return ref


def relink_project(
    project: Project, ref: str, path: str | Path, *, write_guard: Callable[[], None] | None = None
) -> ProjectLink:
    """Point the reference ``ref`` at the moved project file ``path``.

    Each set and each frozen version names the reference, so none of them changes.

    Raises
    ------
    KeyError
        The owner has no reference ``ref``.
    ProjectMismatch
        The checksum says that ``path`` is another project: nothing is written.
    ValueError
        ``path`` is missing or offline, is the owner itself, or has another reference: two
        references never name one file.
    tether.project.lock.LockedError
        If ``project`` does not hold the writer lock.
    """
    from tether.project.correction_states import _transition_lock  # noqa: PLC0415
    from tether.project.sources import _stored_path  # noqa: PLC0415

    path = Path(path)
    link = read_project_links(project.path)[ref]
    if _same_file(project.path, path):
        raise ValueError(f"{path.name} is this project, not a linked one")
    why = _unavailable(path)
    if why is not None:
        raise ValueError(f"the project {path.name} {why}")
    if not _is_linked(path, link):
        raise ProjectMismatch(
            f"{path.name} is not the linked project {link.path.name}: its {link.anchor} have "
            "another checksum"
        )
    with _transition_lock(project.path):
        if _reference_at(project.path, path) not in (None, ref):
            raise ValueError(f"{path.name} is already linked with another reference")
        with _writing(project, write_guard) as f:
            attrs = f[_SETTINGS][_LINKS][ref].attrs
            attrs["artifact_path"] = _stored_path(project.path, path)
            attrs["linked_utc"] = _now()
        return read_project_links(project.path)[ref]


# --- sets ---------------------------------------------------------------------------------------


def _definition(name: str, text: str, sha256: str, what: str) -> AnalysisSetDefinition:
    if _sha256(text) != sha256:
        raise ValueError(f"{what} does not match its SHA-256: the stored record was changed")
    return AnalysisSetDefinition.from_dict(name, json.loads(text))


def read_analysis_sets(path: str | Path) -> dict[str, AnalysisSet]:
    """Return the latest revision of each set of the project at ``path``, by id (a read)."""
    latest = {_text(r["set_id"]): r for r in _rows(path, _SETS, SETS_DTYPE)}
    return {
        set_id: AnalysisSet(
            set_id=set_id,
            revision=int(r["revision"]),
            definition=_definition(
                _text(r["name"]),
                _text(r["definition"]),
                _text(r["definition_sha256"]),
                f"the analysis set {_text(r['name'])!r}",
            ),
            saved_by=Actor(_text(r["by"]), _text(r["actor"])),
            saved_at=_text(r["timestamp"]),
        )
        for set_id, r in latest.items()
    }


def count_analysis_sets(path: str | Path) -> tuple[int, int]:
    """Return the number of sets and of frozen versions of a project, with no check (a read)."""
    sets = {_text(r["set_id"]) for r in _rows(path, _SETS, SETS_DTYPE)}
    return len(sets), len(_rows(path, _VERSIONS, VERSIONS_DTYPE))


def latest_version_changes(path: str | Path) -> dict[str, tuple[str, ...]]:
    """Return what changed since the latest version of each set, by its instance id (a read).

    A version with no change is not in it ([`AnalysisSetVersion.changes`][]).
    """
    latest = {_text(r["set_id"]): r for r in _rows(path, _VERSIONS, VERSIONS_DTYPE)}
    versions = [_version(r, Path(path)) for r in latest.values()]
    return {v.instance: changes for v in versions if (changes := v.changes())}


def read_analysis_set(path: str | Path, set_id: str) -> AnalysisSet:
    """Return the set ``set_id``; raise ``KeyError`` when there is none (a read)."""
    try:
        return read_analysis_sets(path)[set_id]
    except KeyError:
        raise KeyError(f"the project has no analysis set {set_id!r}") from None


def save_analysis_set(
    project: Project,
    definition: AnalysisSetDefinition,
    actor: Actor,
    *,
    set_id: str | None = None,
    write_guard: Callable[[], None] | None = None,
) -> AnalysisSet:
    """Store ``definition`` as a new set, or as the next revision of the set ``set_id``.

    This writes to the owner only, and no frozen version changes. An unchanged definition
    writes nothing. A definition is not checked against the projects here
    ([`check_analysis_set`][]), so an incomplete set can be saved.

    Raises
    ------
    KeyError
        The project has no set ``set_id``, or no link for a reference in ``definition``.
    ValueError
        Another set of the project has the name.
    tether.project.lock.LockedError
        If ``project`` does not hold the writer lock.
    """
    from tether.project.correction_states import _transition_lock  # noqa: PLC0415

    text = _canonical(definition.to_dict())
    with _transition_lock(project.path):  # no other thread saves between the reads and the row
        unknown = definition.references - {OWNER, *read_project_links(project.path)}
        if unknown:
            raise KeyError(f"no linked project {_named(sorted(unknown))}")
        sets = read_analysis_sets(project.path)
        before = None if set_id is None else read_analysis_set(project.path, set_id)
        if any(s.definition.name == definition.name for i, s in sets.items() if i != set_id):
            raise ValueError(f"the project has an analysis set with the name {definition.name!r}")
        if before is not None and before.definition == definition:
            return before
        set_id = set_id or f"set-{uuid.uuid4().hex}"
        with _writing(project, write_guard) as f:
            _append(
                f,
                _SETS,
                SETS_DTYPE,
                actor,
                set_id=set_id,
                revision=1 if before is None else before.revision + 1,
                name=definition.name,
                definition=text,
                definition_sha256=_sha256(text),
            )
        return read_analysis_set(project.path, set_id)


# --- the freeze ---------------------------------------------------------------------------------


@dataclass
class _Part:
    """The members of one project as a version freezes them, or why it cannot."""

    name: str
    record: dict[str, Any] = field(default_factory=dict)
    movies: list[FrozenMovie] = field(default_factory=list)
    molecules: list[FrozenMolecule] = field(default_factory=list)
    problems: list[str] = field(default_factory=list)


def _part(
    owner: Path, ref: str, definition: AnalysisSetDefinition, links: Mapping[str, ProjectLink]
) -> _Part:
    """Read the members of the project ``ref`` as they are now."""
    path = Path(owner) if ref == OWNER else links[ref].path
    part = _Part("this project" if ref == OWNER else path.name)
    if ref != OWNER:
        why = _link_problem(links[ref])
        try:
            if why is None:
                _read_part(part, path, ref, definition)
        except OSError as exc:
            why = f"cannot be read ({exc})"
        if why is not None:
            part.problems.append(f"{part.name} {why}")
    else:
        _read_part(part, path, ref, definition)
    return part


def _read_part(part: _Part, path: Path, ref: str, definition: AnalysisSetDefinition) -> None:
    import h5py  # noqa: PLC0415

    from tether.io.generations import generations_in  # noqa: PLC0415
    from tether.io.schema import TABLE  # noqa: PLC0415
    from tether.project.correction_states import (  # noqa: PLC0415
        CorrectionState,
        read_correction_state,
    )
    from tether.project.correction_versions import (  # noqa: PLC0415
        _apparent,
        applied_correction_version,
        read_correction_version,
    )
    from tether.project.curation_finishes import Undecided, finishes_in_force  # noqa: PLC0415
    from tether.project.movie_metadata import read_movie_metadata  # noqa: PLC0415
    from tether.project.review_snapshots import review_snapshot_in_force  # noqa: PLC0415

    wanted = set(definition.members.get(ref, ()))
    with h5py.File(path, "r") as f:
        table = f["molecules"][TABLE][()]
        hashes = {_text(m["movie_id"]): _text(m["sha256"]) for m in f["movies"][TABLE][()]}
        active = {g.movie_id: g.generation_id for g in generations_in(f) if g.active}
    keys = [_text(k) for k in table["molecule_key"]]
    missing = sorted(wanted - set(keys))
    if missing:
        part.problems.append(f"{part.name} does not hold {len(missing)} member(s) of the set")
    labels = [int(v) for v in table["curation_label"]]
    accepted_only = definition.molecule_filter is MoleculeFilter.ACCEPTED
    finishes = finishes_in_force(path)
    finished = {m for m, f in finishes.items() if f.undecided is Undecided.LEAVE_OUT}
    left_out: dict[str, str] = {}  # the key of each molecule the filter leaves out
    group_of = {pair: name for name, pairs in definition.groups.items() for pair in pairs}
    n_rejected = 0
    apparent = []
    for row, key, label in zip(table, keys, labels, strict=True):
        if key not in wanted:
            continue
        undecided_out = label == 0 and (accepted_only or _text(row["movie_id"]) in finished)
        if label < 0 or undecided_out:
            left_out[_text(row["molecule_id"])] = key
            n_rejected += label < 0
            continue
        first, last = (int(v) for v in row["analysis_window"])
        if last <= first:  # no window set: the frames of the trace, as the analyses read it
            first, last = (int(v) for v in row["frame_range"])
        condition = _text(row["condition_id"])
        part.molecules.append(
            FrozenMolecule(
                project=ref,
                molecule_id=_text(row["molecule_id"]),
                molecule_key=key,
                movie_id=_text(row["movie_id"]),
                condition_id=condition,
                group=group_of.get((ref, condition), ""),
                window=(first, last),
            )
        )
        if _apparent(_text(row["correction_method"])):
            apparent.append(part.molecules[-1].molecule_id)
    taken = {m.molecule_key for m in part.molecules}
    shared = [i for i, key in left_out.items() if key in taken]
    if shared:
        part.problems.append(
            f"the filter leaves out {len(shared)} molecule(s) of {part.name} that have the same "
            f"key as a molecule it takes ({_named(shared)}), and an analysis selects by key: for "
            "each one, accept it, or take its key out of the set"
        )
    metadata = read_movie_metadata(path)
    replicates = definition.biological_replicates.get(ref, {})
    for movie in dict.fromkeys(m.movie_id for m in part.molecules):
        record = metadata.get(movie)
        part.movies.append(
            FrozenMovie(
                project=ref,
                movie_id=movie,
                generation_id=active.get(movie, ""),
                frame_time=(record.frame_time or None) if record else None,
                frame_time_verified=bool(record and record.frame_time_verified),
                technical_replicate=(hashes.get(movie) or f"{ref}/{movie}") if movie else None,
                biological_replicate=replicates.get(movie),
            )
        )
    applied = applied_correction_version(path)
    snapshot = review_snapshot_in_force(path)
    part.record = {
        "correction_version": applied,
        "factors_sha256": None
        if applied is None
        else read_correction_version(path, applied).factors_sha256,
        "review_snapshot": None if snapshot is None else snapshot.snapshot,
        "review_snapshot_sha256": None if snapshot is None else snapshot.snapshot_sha256,
        "n_rejected": n_rejected,
        "n_undecided": len(left_out) - n_rejected,
    }
    if definition.mode is not AnalysisMode.CORRECTED:
        return
    state = read_correction_state(path).state
    if state is not CorrectionState.ANALYSIS_READY:
        part.problems.append(
            f"{part.name} is in {state.value}, and a corrected set needs "
            f"{CorrectionState.ANALYSIS_READY.value}"
        )
    elif applied is None:
        part.problems.append(f"{part.name} has no applied correction version")
    elif apparent:
        part.problems.append(
            f"{len(apparent)} molecule(s) of {part.name} have only apparent E, and one set does "
            f"not hold apparent and corrected data ({_named(apparent)})"
        )


def _document(
    owner: Path, definition: AnalysisSetDefinition
) -> tuple[dict[str, Any], AnalysisSetCheck]:
    """Return the document a freeze stores now, and its check."""
    links = read_project_links(owner)
    parts = {ref: _part(owner, ref, definition, links) for ref in sorted(definition.members)}
    problems = [p for part in parts.values() for p in part.problems]
    movies = [m for part in parts.values() for m in part.movies]
    molecules = [m for part in parts.values() for m in part.molecules]
    if not molecules and not problems:
        problems.append("no molecule passes the molecule filter")
    times: dict[float | None, list[str]] = {}
    for m in movies:
        times.setdefault(m.frame_time, []).append(f"{parts[m.project].name} {m.movie_id}".strip())
    if definition.kinetic and len(times) > 1:
        listed = "; ".join(
            f"{'unknown' if t is None else f'{t:g} s'}: {_named(names)}"
            for t, names in times.items()
        )
        problems.append(f"a kinetic set needs one frame time, and its movies have ({listed})")
    problems += _label_problems(_series(molecules, len(parts) > 1, definition.scope))
    document = {
        "definition": definition.to_dict(),
        "projects": {ref: part.record for ref, part in parts.items()},
        "movies": [vars(m) for m in movies],
        "molecules": [vars(m) for m in molecules],
    }
    return document, AnalysisSetCheck(tuple(problems), _duplicates(molecules), len(molecules))


def check_analysis_set(path: str | Path, definition: AnalysisSetDefinition) -> AnalysisSetCheck:
    """Return what a freeze of ``definition`` in the owner at ``path`` would do now (a read)."""
    return _document(Path(path), definition)[1]


def _version(row: np.void, path: Path) -> AnalysisSetVersion:
    text, sha256 = _text(row["document"]), _text(row["document_sha256"])
    set_id, number, name = _text(row["set_id"]), int(row["version"]), _text(row["name"])
    if _sha256(text) != sha256:
        raise ValueError(
            f"version {number} of the analysis set {name!r} does not match its SHA-256: the "
            "frozen version was changed"
        )
    doc = json.loads(text)
    return AnalysisSetVersion(
        set_id=set_id,
        version=number,
        definition=AnalysisSetDefinition.from_dict(name, doc["definition"]),
        projects=doc["projects"],
        movies=tuple(FrozenMovie(**m) for m in doc["movies"]),
        molecules=tuple(
            FrozenMolecule(**{**m, "window": tuple(m["window"])}) for m in doc["molecules"]
        ),
        sha256=sha256,
        frozen_by=Actor(_text(row["by"]), _text(row["actor"])),
        frozen_at=_text(row["timestamp"]),
        app_version=_text(row["app_version"]),
        owner_path=path,
        document=text,
    )


def read_analysis_set_versions(path: str | Path, set_id: str) -> list[AnalysisSetVersion]:
    """Return each frozen version of the set ``set_id``, oldest first (a read).

    Raises ``ValueError`` when a version does not match its stored SHA-256.
    """
    rows = _rows(path, _VERSIONS, VERSIONS_DTYPE)
    return [_version(r, Path(path)) for r in rows if _text(r["set_id"]) == set_id]


def read_analysis_set_version(path: str | Path, set_id: str, version: int) -> AnalysisSetVersion:
    """Return one version of a set; raise ``KeyError`` when there is none (a read)."""
    for row in _rows(path, _VERSIONS, VERSIONS_DTYPE):
        if _text(row["set_id"]) == set_id and int(row["version"]) == version:
            return _version(row, Path(path))
    raise KeyError(f"the analysis set {set_id!r} has no version {version}")


def freeze_analysis_set(
    project: Project,
    set_id: str,
    actor: Actor,
    *,
    write_guard: Callable[[], None] | None = None,
) -> AnalysisSetVersion:
    """Freeze the set ``set_id`` of ``project`` as its next version, and return it.

    The molecule filter is applied now. The version and the stale marks on each record made
    from an earlier version (edges 23 and 24 of ADR-0103) are published in one staged copy of
    the owner, or not at all. When nothing changed since the latest version, nothing is
    written and that version is returned. A molecule that is in the set two times does not
    stop the freeze: [`AnalysisSetVersion.duplicates`][] reports it.

    Raises
    ------
    AnalysisSetRefused
        A corrected set with a project that is not ANALYSIS_READY or a molecule with only
        apparent E, a kinetic set with more than one frame time, a project that cannot be
        read, a member that is not in its project, a molecule that the filter takes and one with
        the same key that it leaves out, two series that would have the same label, or no
        molecule at all.
    KeyError
        The project has no set ``set_id``.
    tether.project.lock.LockedError
        If ``project`` does not hold the writer lock.
    """
    import h5py  # noqa: PLC0415

    from tether.project import jobs  # noqa: PLC0415
    from tether.project._guarded_publish import guarded_project_write  # noqa: PLC0415
    from tether.project.correction_states import _transition_lock  # noqa: PLC0415
    from tether.project.correction_versions import _epoch_guard  # noqa: PLC0415

    with _transition_lock(project.path):
        guard = _epoch_guard(project, write_guard)
        definition = read_analysis_set(project.path, set_id).definition
        document, check = _document(project.path, definition)
        if check.problems:
            raise AnalysisSetRefused(definition.name, check.problems)
        text = _canonical(document)
        sha256 = _sha256(text)
        earlier = read_analysis_set_versions(project.path, set_id)
        if earlier and earlier[-1].sha256 == sha256:
            return earlier[-1]
        number = len(earlier) + 1
        inputs = {
            ("trace_generation", _movie_instance(m["project"], m["movie_id"])): m["generation_id"]
            for m in document["movies"]
            if m["movie_id"]
        }
        with guarded_project_write(project.path, write_guard=guard, label="analysis-set") as staged:
            if _canonical(_document(staged, definition)[0]) != text:
                raise AnalysisSetRefused(
                    definition.name, ["a project changed while the set was frozen; try again"]
                )
            with h5py.File(staged, "r+") as f:
                _append(
                    f,
                    _VERSIONS,
                    VERSIONS_DTYPE,
                    actor,
                    set_id=set_id,
                    version=number,
                    name=definition.name,
                    document=text,
                    document_sha256=sha256,
                )
            jobs.record_inputs_in(
                staged, _NODE, _instance(set_id, number), inputs, write_guard=guard
            )
            for old in earlier:
                jobs.mark_stale_in(
                    staged, _NODE, old.instance, _identity(number, sha256), write_guard=guard
                )
    return read_analysis_set_version(project.path, set_id, number)
