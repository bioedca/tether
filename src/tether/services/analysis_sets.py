# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""The ``set`` service commands: make, change, freeze and show an analysis set (#944).

``tether set create`` makes an empty set ([`tether.project.analysis_sets`][], ADR-0178). ``add``
and ``remove`` change its members, ``group`` its condition groups and ``replicates`` the
biological replicate of its movies, from a table file. Each of them stores one new revision of
the set. ``freeze`` stores a version. It calls
[`freeze_analysis_set`][tether.project.analysis_sets.freeze_analysis_set], as each other caller
does, so the version is the same. ``show`` writes nothing.

Who changed a set is a person or a recipe (ADR-0102 §4), as for ``finish-curation``: ``by`` names
the person, and ``policy`` is the text of the rule that a recipe step follows.

A caller that holds the lock of the project already uses [`run_held`][]. The commands import the
core only when they run (ADR-0100).
"""

from __future__ import annotations

import csv
import dataclasses
from collections.abc import Callable, Iterable, Mapping, Sequence
from pathlib import Path
from typing import TYPE_CHECKING, Any, ClassVar

from tether.services.base import CommandFailed, Request, RequestRefused

if TYPE_CHECKING:  # pragma: no cover - typing only
    from tether.project.analysis_sets import (
        AnalysisSet,
        AnalysisSetCheck,
        AnalysisSetDefinition,
        AnalysisSetVersion,
        FrozenMolecule,
        FrozenMovie,
        ProjectLink,
    )
    from tether.project.core import Project
    from tether.project.correction_states import Actor

__all__ = [
    "FILTERS",
    "MODES",
    "SCOPES",
    "TABLE_HEADER",
    "ConditionCount",
    "SetAddRequest",
    "SetChangeResult",
    "SetCreateRequest",
    "SetFreezeRequest",
    "SetFreezeResult",
    "SetGroupRequest",
    "SetOverview",
    "SetRemoveRequest",
    "SetReplicatesRequest",
    "SetShowRequest",
    "SetShowResult",
    "count_conditions",
    "find_set",
    "run_add",
    "run_create",
    "run_freeze",
    "run_group",
    "run_held",
    "run_remove",
    "run_replicates",
    "run_show",
]

#: The command-line spelling of each analysis mode, molecule filter and scope. The stored value
#: has ``_`` for ``-``. A test compares them with the stored ones.
MODES = ("apparent", "corrected")
FILTERS = ("not-rejected", "accepted")
SCOPES = ("pooled", "per-movie")

#: The columns of a replicate table. ``project`` can be left out.
TABLE_HEADER = ("project", "movie", "replicate")

_NAMED = 5  # how many names a message lists


# --- the requests -------------------------------------------------------------------------------


@dataclasses.dataclass(frozen=True, kw_only=True)
class SetCreateRequest(Request):
    """Make an analysis set with no member, by a person or by a recipe policy."""

    COMMAND: ClassVar[str] = "set create"
    VERSION: ClassVar[int] = 1
    PATH_FIELDS: ClassVar[tuple[str, ...]] = ("project",)
    PROJECT_FIELD: ClassVar[str | None] = "project"

    project: str
    name: str
    mode: str
    molecule_filter: str = "not-rejected"
    scope: str = "pooled"
    #: Whether a time or a rate is read from the set: its movies then need one frame time.
    kinetic: bool = True
    by: str | None = None
    policy: str | None = None


@dataclasses.dataclass(frozen=True, kw_only=True)
class SetAddRequest(Request):
    """Add molecules of a project to a set: each one that any of the four fields names.

    ``source`` is the project file of the molecules; ``None`` is ``project`` itself. Another
    project is only read, and ``project`` stores a link to it. A linked project that is not at
    its stored path any more is linked again at ``source``.
    """

    COMMAND: ClassVar[str] = "set add"
    VERSION: ClassVar[int] = 1
    PATH_FIELDS: ClassVar[tuple[str, ...]] = ("project", "source")
    PROJECT_FIELD: ClassVar[str | None] = "project"

    project: str
    analysis_set: str
    source: str | None = None
    every: bool = False
    conditions: tuple[str, ...] = ()
    movies: tuple[str, ...] = ()
    molecules: tuple[str, ...] = ()
    by: str | None = None
    policy: str | None = None


@dataclasses.dataclass(frozen=True, kw_only=True)
class SetRemoveRequest(Request):
    """Remove members from a set, named as [`SetAddRequest`][] names them.

    ``every`` removes the whole project from the set, with its conditions in the groups and
    its replicates. No data of a project changes.
    """

    COMMAND: ClassVar[str] = "set remove"
    VERSION: ClassVar[int] = 1
    PATH_FIELDS: ClassVar[tuple[str, ...]] = ("project", "source")
    PROJECT_FIELD: ClassVar[str | None] = "project"

    project: str
    analysis_set: str
    source: str | None = None
    every: bool = False
    conditions: tuple[str, ...] = ()
    movies: tuple[str, ...] = ()
    molecules: tuple[str, ...] = ()
    by: str | None = None
    policy: str | None = None


@dataclasses.dataclass(frozen=True, kw_only=True)
class SetGroupRequest(Request):
    """Put conditions of one project in the condition group ``group``, or take them out.

    With ``remove`` and no condition, the whole group goes. A second call with another
    ``source`` puts conditions of another project in the same group.
    """

    COMMAND: ClassVar[str] = "set group"
    VERSION: ClassVar[int] = 1
    PATH_FIELDS: ClassVar[tuple[str, ...]] = ("project", "source")
    PROJECT_FIELD: ClassVar[str | None] = "project"

    project: str
    analysis_set: str
    group: str
    source: str | None = None
    conditions: tuple[str, ...] = ()
    remove: bool = False
    by: str | None = None
    policy: str | None = None


@dataclasses.dataclass(frozen=True, kw_only=True)
class SetReplicatesRequest(Request):
    """Give the movies of a set their biological replicates, from the CSV file ``table``.

    The table is the whole assignment: a movie that is not in it has no biological replicate.
    """

    COMMAND: ClassVar[str] = "set replicates"
    VERSION: ClassVar[int] = 1
    PATH_FIELDS: ClassVar[tuple[str, ...]] = ("project", "table")
    PROJECT_FIELD: ClassVar[str | None] = "project"

    project: str
    analysis_set: str
    table: str
    by: str | None = None
    policy: str | None = None


@dataclasses.dataclass(frozen=True, kw_only=True)
class SetFreezeRequest(Request):
    """Freeze a set as its next version, by a person or by a recipe policy."""

    COMMAND: ClassVar[str] = "set freeze"
    VERSION: ClassVar[int] = 1
    PATH_FIELDS: ClassVar[tuple[str, ...]] = ("project",)
    PROJECT_FIELD: ClassVar[str | None] = "project"

    project: str
    analysis_set: str
    by: str | None = None
    policy: str | None = None


@dataclasses.dataclass(frozen=True, kw_only=True)
class SetShowRequest(Request):
    """Read one set, or each set of the project when ``analysis_set`` is ``None``."""

    COMMAND: ClassVar[str] = "set show"
    VERSION: ClassVar[int] = 1
    PATH_FIELDS: ClassVar[tuple[str, ...]] = ("project",)
    PROJECT_FIELD: ClassVar[str | None] = "project"

    project: str
    analysis_set: str | None = None

    def writes_project(self) -> bool:
        """Return ``False``: the command reads the project without its lock."""
        return False


_ChangeRequest = (
    SetCreateRequest | SetAddRequest | SetRemoveRequest | SetGroupRequest | SetReplicatesRequest
)


# --- the results --------------------------------------------------------------------------------


@dataclasses.dataclass(frozen=True)
class SetChangeResult:
    """The set after a change. ``changed`` is ``False`` when the project was not written."""

    project: Path
    analysis_set: AnalysisSet
    #: What the command did, for a person.
    text: str
    #: What the command did not do, for a person.
    notes: tuple[str, ...] = ()
    changed: bool = True


@dataclasses.dataclass(frozen=True)
class SetFreezeResult:
    """The frozen version. ``created`` is ``False`` when nothing changed since that version."""

    project: Path
    version: AnalysisSetVersion
    created: bool


@dataclasses.dataclass(frozen=True)
class ConditionCount:
    """The molecules and the replicates of one condition group, or of one condition."""

    #: The condition group, or ``""``.
    group: str
    #: The project reference and the condition of a condition in no group, or ``""``.
    project: str
    condition_id: str
    #: A name for a person: the group, or the label of the condition.
    label: str
    n_molecules: int
    #: The movies, the technical replicates. Movies with one checksum are one.
    n_movies: int
    biological_replicates: tuple[str, ...]
    #: The movies of ``n_movies`` that have no biological replicate.
    n_unassigned: int


@dataclasses.dataclass(frozen=True)
class SetOverview:
    """One set as it is now, and its frozen versions."""

    analysis_set: AnalysisSet
    links: Mapping[str, ProjectLink]
    versions: tuple[AnalysisSetVersion, ...]
    #: What a freeze would do now, and the count for each condition. ``None`` in a list of sets.
    check: AnalysisSetCheck | None = None
    counts: tuple[ConditionCount, ...] = ()


@dataclasses.dataclass(frozen=True)
class SetShowResult:
    """The sets that the command read."""

    project: Path
    sets: tuple[SetOverview, ...]


# --- names --------------------------------------------------------------------------------------


def _listed(names: Iterable[str]) -> str:
    every = list(names)
    more = f" and {len(every) - _NAMED} more" if len(every) > _NAMED else ""
    return ", ".join(every[:_NAMED]) + more


def find_set(path: Path, text: str) -> AnalysisSet:
    """Return the set that ``text`` names by its id or its name, or refuse (a read)."""
    from tether.project.analysis_sets import read_analysis_sets

    sets = read_analysis_sets(path)
    found = (
        [sets[text]] if text in sets else [s for s in sets.values() if s.definition.name == text]
    )
    if len(found) != 1:
        why = "several analysis sets have the name" if found else "no analysis set"
        raise RequestRefused(f"{why} {text!r} in {path.name}")
    return found[0]


def _one_of(texts: Sequence[str], names: Mapping[str, str], what: str, where: str) -> list[str]:
    """Return the id of each of ``texts``, an id or a name in ``names`` ({id: name})."""
    out = []
    for text in texts:
        found = [text] if text in names else [i for i, name in names.items() if name == text]
        if len(found) > 1:
            raise RequestRefused(
                f"{len(found)} {what}s of {where} have the name {text!r}; give one of the ids: "
                f"{', '.join(found)}"
            )
        if not found:
            listed = _listed(names.values()) or "none"
            raise RequestRefused(f"{where} has no {what} {text!r} (it has: {listed})")
        out += found
    return out


def _reference(owner: Path, path: Path) -> str | None:
    """Return the reference of the project that is, or was, at ``path``, or ``None`` (a read).

    A project that is not there any more is found too, so that it can leave a set.
    """
    from tether.project.analysis_sets import OWNER, _is_linked, _same_file, read_project_links

    if _same_file(owner, path):
        return OWNER
    links = read_project_links(owner)
    found = [ref for ref, link in links.items() if _same_file(link.path, path)]
    if len(found) > 1 and path.is_file():  # another project is where one that moved was
        found = [ref for ref in found if _is_linked(path, links[ref])] or found
    return found[0] if found else None


def _path_of(owner: Path, ref: str) -> Path:
    from tether.project.analysis_sets import OWNER, read_project_links

    return owner if ref == OWNER else read_project_links(owner)[ref].path


def _available(path: Path) -> Path:
    """Return ``path``, or refuse a project that is missing or not on this disk."""
    from tether.project.analysis_sets import _unavailable

    why = _unavailable(path)
    if why is not None:
        raise RequestRefused(f"the project {path.name} {why}")
    return path


def _link(project: Project, path: Path) -> str:
    """Return the reference of the project file ``path``, linked now if it has none.

    When a linked project is not at its stored path, and its checksum is the one of ``path``,
    the project moved: its reference then gets the new path, and each set keeps its members.
    """
    from tether.project.analysis_sets import (
        _is_linked,
        _reference_at,
        _same_file,
        link_project,
        read_project_links,
        relink_project,
    )

    if not _same_file(project.path, path) and _reference_at(project.path, path) is None:
        for ref, link in read_project_links(project.path).items():
            if not link.path.exists() and _is_linked(path, link):
                return relink_project(project, ref, path).ref
    return link_project(project, path)


# --- the molecules that a request names ---------------------------------------------------------


def _named_keys(
    path: Path, request: SetAddRequest | SetRemoveRequest
) -> tuple[set[str], tuple[str, ...]]:
    """Return the key of each molecule of the project ``path`` that ``request`` names (a read).

    A set has keys, and two molecules can have one key. The second value says how many molecules
    come with the named ones for that reason.
    """
    from tether.imaging.extract import read_molecules
    from tether.project.analysis_sets import _text
    from tether.project.conditions import condition_labels
    from tether.services.movies import read_movie_names

    table = read_molecules(path)
    columns = ("molecule_key", "condition_id", "movie_id")
    rows = [tuple(_text(v) for v in row) for row in zip(*(table[c] for c in columns), strict=True)]
    keys = {key for key, _, _ in rows}
    if request.every:
        return keys, ()
    unknown = [key for key in request.molecules if key not in keys]
    if unknown:
        raise RequestRefused(f"{path.name} has no molecule {_listed(unknown)}")
    conditions = movies = frozenset[str]()
    if request.conditions:
        labels = condition_labels(path)
        conditions = frozenset(_one_of(request.conditions, labels, "condition", path.name))
    if request.movies:
        with_molecules = {movie for _, _, movie in rows if movie}
        names = {i: n for i, n in read_movie_names(path).items() if i in with_molecules}
        movies = frozenset(_one_of(request.movies, names, "movie", path.name))
    named = {row for row in rows if row[1] in conditions or row[2] in movies}
    chosen = {key for key, _, _ in named} | set(request.molecules)
    more = sum(r[0] in chosen and r not in named and r[0] not in request.molecules for r in rows)
    text = f"{more} other molecule(s) have the key of a named one, so they are included too"
    return chosen, (text,) if more else ()


def _check_choice(request: SetAddRequest | SetRemoveRequest) -> None:
    named = bool(request.conditions or request.movies or request.molecules)
    if named == request.every:
        raise RequestRefused(
            "name the molecules by condition, movie or key, or take all of them; not both"
            if named
            else "name the molecules: all of them, or some by condition, movie or key"
        )


# --- the changes --------------------------------------------------------------------------------

_Change = tuple["AnalysisSetDefinition", str, tuple[str, ...]]


def _create(request: SetCreateRequest, project: Project, actor: Actor) -> SetChangeResult:
    from tether.project.analysis_sets import AnalysisSetDefinition, save_analysis_set

    for value, choices, what in (
        (request.mode, MODES, "mode"),
        (request.molecule_filter, FILTERS, "molecule filter"),
        (request.scope, SCOPES, "scope"),
    ):
        if value not in choices:
            raise RequestRefused(f"the {what} must be one of {', '.join(choices)}, not {value!r}")
    definition = AnalysisSetDefinition(
        name=request.name,
        mode=request.mode,  # type: ignore[arg-type]
        molecule_filter=request.molecule_filter.replace("-", "_"),  # type: ignore[arg-type]
        scope=request.scope.replace("-", "_"),  # type: ignore[arg-type]
        kinetic=request.kinetic,
    )
    saved = save_analysis_set(project, definition, actor)
    return SetChangeResult(project.path, saved, "made the set, with no member")


def _add(request: SetAddRequest, project: Project, before: AnalysisSetDefinition) -> _Change:
    _check_choice(request)
    path = project.path if request.source is None else Path(request.source)
    keys, notes = _named_keys(_available(path), request)
    if not keys:
        raise RequestRefused(f"{path.name} has no molecule")
    # Linked only now: a refused request leaves no link.
    ref = _link(project, path)
    old = set(before.members.get(ref, ()))
    after = dataclasses.replace(before, members={**before.members, ref: tuple(old | keys)})
    text = f"added {len(keys - old)} member(s) of {path.name}"
    held = len(keys & old)
    notes += (f"{held} member(s) were in the set already",) if held else ()
    return after, text, notes


def _remove(request: SetRemoveRequest, project: Project, before: AnalysisSetDefinition) -> _Change:
    _check_choice(request)
    path = project.path if request.source is None else Path(request.source)
    ref = _reference(project.path, path)
    if ref is None or ref not in before.references:
        raise RequestRefused(f"the set {before.name!r} has no member of the project {path.name}")
    old = set(before.members.get(ref, ()))
    notes: tuple[str, ...] = ()
    if request.every:  # no read: the project can be missing
        keys = old
    elif request.conditions or request.movies:
        named, notes = _named_keys(_available(path), request)
        keys = named & old
    else:
        keys = set(request.molecules)
        unknown = [key for key in request.molecules if key not in old]
        if unknown:
            raise RequestRefused(f"the set {before.name!r} has no member {_listed(unknown)}")
    members = {**before.members, ref: tuple(old - keys)}
    groups, replicates = before.groups, before.biological_replicates
    if request.every:
        left = {g: tuple(p for p in pairs if p[0] != ref) for g, pairs in groups.items()}
        groups = {g: pairs for g, pairs in left.items() if pairs or not groups[g]}
        replicates = {r: movies for r, movies in replicates.items() if r != ref}
    after = dataclasses.replace(
        before, members=members, groups=groups, biological_replicates=replicates
    )
    return after, f"removed {len(keys)} member(s) of {path.name}", notes


def _group(request: SetGroupRequest, project: Project, before: AnalysisSetDefinition) -> _Change:
    from tether.project.conditions import condition_labels

    name = request.group
    pairs = set(before.groups.get(name, ()))
    if request.remove:
        if name not in before.groups:
            listed = _listed(before.groups) or "none"
            raise RequestRefused(
                f"the set {before.name!r} has no group {name!r} (it has: {listed})"
            )
        if not request.conditions:
            if request.source is not None:
                raise RequestRefused("name the conditions of that project to take out of the group")
            groups = {g: p for g, p in before.groups.items() if g != name}
            return dataclasses.replace(before, groups=groups), f"removed the group {name!r}", ()
    elif not request.conditions:
        raise RequestRefused("name the conditions to put in the group")
    path = project.path if request.source is None else Path(request.source)
    labels = condition_labels(_available(path))
    ids = dict.fromkeys(_one_of(request.conditions, labels, "condition", path.name))
    ref = _reference(project.path, path) if request.remove else _link(project, path)
    chosen = {(ref, i) for i in ids}
    if request.remove:
        outside = [labels[i] for i in ids if (ref, i) not in pairs]
        if outside:
            raise RequestRefused(f"the group {name!r} has no condition {_listed(outside)}")
        pairs -= chosen
        text = f"took {len(chosen)} condition(s) out of the group {name!r}"
    else:
        for other, theirs in before.groups.items():
            taken = [labels[i] for i in ids if (ref, i) in theirs]
            if taken and other != name:
                raise RequestRefused(f"{_listed(taken)} of {path.name} is in the group {other!r}")
        pairs |= chosen
        text = f"the group {name!r} has {len(pairs)} condition(s)"
    groups = {**before.groups, name: tuple(pairs)}
    if not pairs:
        del groups[name]
    return dataclasses.replace(before, groups=groups), text, ()


# --- the replicate table ------------------------------------------------------------------------


def _table_rows(table: Path) -> list[tuple[int, str, str, str]]:
    """Return the line, the project, the movie and the replicate of each row of the CSV file."""
    try:
        with table.open(encoding="utf-8-sig", newline="") as fh:
            reader = csv.reader(fh, strict=True)
            lines = [(reader.line_num, [cell.strip() for cell in row]) for row in reader]
    except (OSError, UnicodeDecodeError, csv.Error) as exc:
        raise RequestRefused(f"cannot read the table {table.name}: {exc}") from exc
    lines = [(n, row) for n, row in lines if any(row)]
    header = [cell.lower() for cell in lines[0][1]] if lines else []
    if sorted(header) not in (sorted(TABLE_HEADER), sorted(TABLE_HEADER[1:])):
        raise RequestRefused(
            f"the first line of {table.name} must name the columns movie and replicate, and can "
            f"name the column project; it is {','.join(header)!r}"
        )
    out = []
    for n, row in lines[1:]:
        if len(row) != len(header):
            raise RequestRefused(
                f"line {n} of {table.name} has {len(row)} cells, and the first line has "
                f"{len(header)}"
            )
        cells = dict(zip(header, row, strict=True))
        if not cells["movie"]:
            raise RequestRefused(f"line {n} of {table.name} names no movie")
        out.append((n, cells.get("project", ""), cells["movie"], cells["replicate"]))
    return out


def _table_project(owner: Path, refs: Mapping[str, Path], folder: Path, text: str) -> str:
    """Return the reference of the project that a cell of the table names, among ``refs``.

    A cell has a reference, a path (from the folder of the table) or a file name. An empty one
    is the owner.
    """
    from tether.project.analysis_sets import OWNER, _same_file

    if not text:
        return OWNER
    if text in refs:
        return text
    at = [ref for ref, path in refs.items() if _same_file(path, folder / text)]
    found = at or [ref for ref, path in refs.items() if path.name == text]
    if len(found) == 1:
        return found[0]
    if found:
        raise RequestRefused(
            f"{len(found)} projects of the set have the file name {text!r}; give the path or the "
            f"reference of one: {', '.join(found)}"
        )
    raise RequestRefused(f"the set has no project {text!r} (it has: {_listed(map(str, refs))})")


def _replicates(
    request: SetReplicatesRequest, project: Project, before: AnalysisSetDefinition
) -> _Change:
    from tether.project.analysis_sets import OWNER, _identity_rows, read_project_links
    from tether.services.movies import read_movie_names

    owner, table = project.path, Path(request.table)
    links = read_project_links(owner)
    refs = {OWNER: owner, **{ref: links[ref].path for ref in before.members if ref != OWNER}}
    names: dict[str, dict[str, str]] = {}
    hashes: dict[str, dict[str, str]] = {}
    given: dict[tuple[str, str], int] = {}
    files: dict[str, tuple[int, str]] = {}
    out: dict[str, dict[str, str]] = {}
    for line, text, movie, label in _table_rows(table):
        try:
            ref = _table_project(owner, refs, table.parent, text)
            if ref not in names:
                names[ref] = read_movie_names(_available(refs[ref]))
                hashes[ref] = _identity_rows(refs[ref], "movies")
            (movie_id,) = _one_of([movie], names[ref], "movie", refs[ref].name)
        except RequestRefused as exc:
            raise RequestRefused(f"line {line} of {table.name}: {exc}") from exc
        first = given.setdefault((ref, movie_id), line)
        if first != line:
            raise RequestRefused(
                f"line {line} of {table.name} names the movie {movie!r} of line {first} again; a "
                "movie is in one biological replicate at most"
            )
        # One movie file in two projects is one technical replicate, so it has one label too.
        sha256 = hashes[ref].get(movie_id)
        n, other = files.setdefault(sha256, (line, label)) if sha256 else (line, label)
        if other != label:
            raise RequestRefused(
                f"line {line} of {table.name} gives the movie {movie!r} another replicate than "
                f"line {n}, and the two are one movie file"
            )
        if label:
            out.setdefault(ref, {})[movie_id] = label
    after = dataclasses.replace(before, biological_replicates=out)
    movies = sum(map(len, out.values()))
    labels = {label for by_movie in out.values() for label in by_movie.values()}
    text = f"{movies} movie(s) are in {len(labels)} biological replicate(s)"
    return after, text, _outside(before, refs, out)


def _outside(
    definition: AnalysisSetDefinition,
    refs: Mapping[str, Path],
    replicates: Mapping[str, Mapping[str, str]],
) -> tuple[str, ...]:
    """Say which movies of the assignment have no member in the set."""
    from tether.imaging.extract import read_molecules
    from tether.project.analysis_sets import _text

    notes = []
    for ref, movies in replicates.items():
        table = read_molecules(refs[ref])
        members = set(definition.members.get(ref, ()))
        used = {
            _text(movie)
            for key, movie in zip(table["molecule_key"], table["movie_id"], strict=True)
            if _text(key) in members
        }
        if n := len(movies.keys() - used):
            notes.append(f"{n} movie(s) of {refs[ref].name} have no molecule in the set")
    return tuple(notes)


# --- run ----------------------------------------------------------------------------------------


def _actor(request: _ChangeRequest | SetFreezeRequest) -> Actor:
    from tether.services.curation_finish import _actor as actor

    return actor(request.by, request.policy, "a change of an analysis set")


def _freeze(request: SetFreezeRequest, project: Project, actor: Actor) -> SetFreezeResult:
    from tether.project.analysis_sets import freeze_analysis_set, read_analysis_set_versions

    set_id = find_set(project.path, request.analysis_set).set_id
    earlier = len(read_analysis_set_versions(project.path, set_id))
    version = freeze_analysis_set(project, set_id, actor)
    return SetFreezeResult(project.path, version, created=version.version > earlier)


_CHANGES: dict[type[Request], Callable[..., _Change]] = {
    SetAddRequest: _add,
    SetRemoveRequest: _remove,
    SetGroupRequest: _group,
    SetReplicatesRequest: _replicates,
}


def run_held(
    request: _ChangeRequest | SetFreezeRequest, project: Project
) -> SetChangeResult | SetFreezeResult:
    """Run a ``set`` command that writes, on a ``project`` handle that holds the writer lock.

    Raises
    ------
    tether.services.base.RequestRefused
        The request is not possible, for example a name that is not there, or a set that cannot
        be frozen. No set changes.
    tether.services.base.CommandFailed
        A project cannot be read, or the lock or the write failed.
    """
    from tether.project.analysis_sets import save_analysis_set
    from tether.project.lock import LockError

    actor = _actor(request)
    try:
        if isinstance(request, SetFreezeRequest):
            return _freeze(request, project, actor)
        if isinstance(request, SetCreateRequest):
            return _create(request, project, actor)
        before = find_set(project.path, request.analysis_set)
        definition, text, notes = _CHANGES[type(request)](request, project, before.definition)
        after = save_analysis_set(project, definition, actor, set_id=before.set_id)
    except (LockError, OSError) as exc:
        raise CommandFailed(f"the analysis set was not stored: {exc}") from exc
    except (ValueError, KeyError) as exc:
        raise RequestRefused(str(exc.args[0]) if exc.args else str(exc)) from exc
    return SetChangeResult(
        project.path, after, text, notes, changed=after.revision != before.revision
    )


def _run(request: _ChangeRequest | SetFreezeRequest) -> Any:
    from tether.project import lock
    from tether.services.scan import _open

    _actor(request)  # refused before the lock
    project = _open(request.project)
    me = lock.local_identity()
    try:
        # Not acquire_lock, as in scan_compare.select: it would take the lock from another handle.
        project._held_lock = lock.acquire(project.path, identity=me, allow_existing_owner=False)
    except (lock.LockError, OSError) as exc:
        raise CommandFailed(f"cannot take the lock of {project.path}: {exc}") from exc
    try:
        return run_held(request, project)
    finally:
        project.release_lock()


def run_create(request: SetCreateRequest) -> SetChangeResult:
    """Make a set; the errors are those of [`run_held`][]."""
    return _run(request)


def run_add(request: SetAddRequest) -> SetChangeResult:
    """Add members to a set; the errors are those of [`run_held`][]."""
    return _run(request)


def run_remove(request: SetRemoveRequest) -> SetChangeResult:
    """Remove members from a set; the errors are those of [`run_held`][]."""
    return _run(request)


def run_group(request: SetGroupRequest) -> SetChangeResult:
    """Change a condition group of a set; the errors are those of [`run_held`][]."""
    return _run(request)


def run_replicates(request: SetReplicatesRequest) -> SetChangeResult:
    """Store the biological replicates of a table; the errors are those of [`run_held`][]."""
    return _run(request)


def run_freeze(request: SetFreezeRequest) -> SetFreezeResult:
    """Freeze a set; the errors are those of [`run_held`][]."""
    return _run(request)


# --- show ---------------------------------------------------------------------------------------


def count_conditions(
    molecules: Iterable[FrozenMolecule],
    movies: Iterable[FrozenMovie],
    labels: Mapping[tuple[str, str], str] | None = None,
) -> tuple[ConditionCount, ...]:
    """Count the molecules, the movies and the biological replicates of each condition.

    ``labels`` gives the name of a condition by its project reference and its ``condition_id``.
    """
    replicates = {(m.project, m.movie_id): m for m in movies}
    rows: dict[tuple[str, str, str], list[FrozenMolecule]] = {}
    for m in molecules:
        key = (m.group, "", "") if m.group else ("", m.project, m.condition_id)
        rows.setdefault(key, []).append(m)
    out = []
    for (group, ref, condition), members in rows.items():
        technical: dict[str, str | None] = {}
        for at in dict.fromkeys((m.project, m.movie_id) for m in members):
            movie = replicates[at]
            if movie.technical_replicate is not None:
                earlier = technical.get(movie.technical_replicate)
                technical[movie.technical_replicate] = earlier or movie.biological_replicate
        named = sorted({label for label in technical.values() if label is not None})
        label = group or (labels or {}).get((ref, condition), condition) or "(no condition)"
        out.append(
            ConditionCount(
                group=group,
                project=ref,
                condition_id=condition,
                label=label,
                n_molecules=len(members),
                n_movies=len(technical),
                biological_replicates=tuple(named),
                n_unassigned=sum(label is None for label in technical.values()),
            )
        )
    return tuple(out)


def _condition_names(owner: Path, molecules: Iterable[FrozenMolecule]) -> dict[Any, str]:
    """Return the label of each condition, with its project when the set has more than one."""
    from tether.project.conditions import condition_labels

    refs = {m.project for m in molecules}
    out = {}
    for ref in refs:
        path = _path_of(owner, ref)
        try:
            labels = condition_labels(path)
        except (OSError, KeyError, ValueError):  # the id stays the name
            continue
        more = f" ({path.name})" if len(refs) > 1 else ""
        out |= {(ref, i): f"{label}{more}" for i, label in labels.items()}
    return out


def run_show(request: SetShowRequest) -> SetShowResult:
    """Read one set with its counts and what a freeze would refuse, or list every set."""
    from tether.project.analysis_sets import (
        check_analysis_set,
        read_analysis_set_versions,
        read_analysis_sets,
        read_project_links,
    )
    from tether.services.scan import _open

    path = _open(request.project).path
    try:
        links = read_project_links(path)
        if request.analysis_set is None:
            found = list(read_analysis_sets(path).values())
        else:
            found = [find_set(path, request.analysis_set)]
        out = []
        for one in found:
            versions = tuple(read_analysis_set_versions(path, one.set_id))
            used = {ref: links[ref] for ref in sorted(one.definition.references & links.keys())}
            overview = SetOverview(one, used, versions)
            if request.analysis_set is not None:
                check = check_analysis_set(path, one.definition)
                names = _condition_names(path, check.molecules)
                counts = count_conditions(check.molecules, check.movies, names)
                overview = dataclasses.replace(overview, check=check, counts=counts)
            out.append(overview)
    except (OSError, ValueError, KeyError) as exc:
        raise CommandFailed(f"cannot read the analysis sets of {path.name}: {exc}") from exc
    return SetShowResult(path, tuple(out))
