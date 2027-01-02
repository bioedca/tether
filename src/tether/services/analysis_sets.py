# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""The ``set`` service commands: make, change, freeze and show an analysis set (#944).

``tether set create`` makes an empty set ([`tether.project.analysis_sets`][], ADR-0178). ``add``
and ``remove`` change its members, ``group`` its condition groups and ``replicates`` the
biological replicate of its movies, from a table file. ``edit`` changes its name and its settings
(#2715). Each of them stores one new revision of the set. ``relink`` gives the set the new path of
a project that moved. ``freeze`` stores a version. It calls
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
from functools import partial
from pathlib import Path
from typing import TYPE_CHECKING, Any, ClassVar

from tether.services.base import CommandFailed, Request, RequestRefused

if TYPE_CHECKING:  # pragma: no cover - typing only
    from collections.abc import Callable, Iterable, Mapping, Sequence

    from tether.project.analysis_sets import (
        AnalysisSet,
        AnalysisSetCheck,
        AnalysisSetDefinition,
        AnalysisSetVersion,
        ProjectLink,
    )
    from tether.project.core import Project
    from tether.project.correction_states import Actor

__all__ = [
    "FILTERS",
    "MODES",
    "SCOPES",
    "TABLE_HEADER",
    "SetAddRequest",
    "SetChangeResult",
    "SetCondition",
    "SetCreateRequest",
    "SetEditRequest",
    "SetFreezeRequest",
    "SetFreezeResult",
    "SetGroupRequest",
    "SetMovie",
    "SetOverview",
    "SetProject",
    "SetRelinkRequest",
    "SetRemoveRequest",
    "SetReplicatesRequest",
    "SetShowRequest",
    "SetShowResult",
    "find_set",
    "run_change",
    "run_freeze",
    "run_held",
    "run_show",
]

#: The command-line spelling of each analysis mode, molecule filter and scope. The stored value
#: has ``_`` for ``-``. A test compares them with the stored ones.
MODES = ("apparent", "corrected")
FILTERS = ("not-rejected", "accepted")
SCOPES = ("pooled", "per-movie")

#: The columns of a replicate table, in any order.
TABLE_HEADER = ("project", "movie", "replicate")

_NAMED = 5  # how many names a message lists


# --- the requests -------------------------------------------------------------------------------


@dataclasses.dataclass(frozen=True, kw_only=True)
class _SetRequest(Request):
    """A request that writes a set of ``project``, by a person or by a recipe policy."""

    PATH_FIELDS: ClassVar[tuple[str, ...]] = ("project",)
    PROJECT_FIELD: ClassVar[str | None] = "project"

    project: str
    by: str | None = None
    policy: str | None = None


@dataclasses.dataclass(frozen=True, kw_only=True)
class SetCreateRequest(_SetRequest):
    """Make an analysis set with no member."""

    COMMAND: ClassVar[str] = "set create"

    name: str
    mode: str
    molecule_filter: str = "not-rejected"
    scope: str = "pooled"
    #: Whether a time or a rate is read from the set: its movies then need one frame time.
    kinetic: bool = True


@dataclasses.dataclass(frozen=True, kw_only=True)
class SetEditRequest(_SetRequest):
    """Change the name or the settings of a set. ``None`` leaves a setting as it is."""

    COMMAND: ClassVar[str] = "set edit"

    analysis_set: str
    name: str | None = None
    mode: str | None = None
    molecule_filter: str | None = None
    scope: str | None = None
    kinetic: bool | None = None


@dataclasses.dataclass(frozen=True, kw_only=True)
class SetRelinkRequest(Request):
    """Give the project that was at ``source`` its new path ``moved``, when it is the same one.

    Each set and each frozen version of ``project`` then reads the project there. The store
    keeps the time of a link and no name, so the request names no person.
    """

    COMMAND: ClassVar[str] = "set relink"
    PATH_FIELDS: ClassVar[tuple[str, ...]] = ("project", "source", "moved")
    PROJECT_FIELD: ClassVar[str | None] = "project"

    project: str
    analysis_set: str
    source: str
    moved: str


@dataclasses.dataclass(frozen=True, kw_only=True)
class _MembersRequest(_SetRequest):
    """A request that names molecules: ``every`` one of a project, or each one of the others.

    ``source`` is the project file of the molecules; ``None`` is ``project`` itself.
    """

    PATH_FIELDS: ClassVar[tuple[str, ...]] = ("project", "source")

    analysis_set: str
    source: str | None = None
    every: bool = False
    conditions: tuple[str, ...] = ()
    movies: tuple[str, ...] = ()
    molecules: tuple[str, ...] = ()


@dataclasses.dataclass(frozen=True, kw_only=True)
class SetAddRequest(_MembersRequest):
    """Add molecules of a project. Another project is only read; ``project`` links to it."""

    COMMAND: ClassVar[str] = "set add"


@dataclasses.dataclass(frozen=True, kw_only=True)
class SetRemoveRequest(_MembersRequest):
    """Remove members. ``every`` also removes the groups and the replicates of the project."""

    COMMAND: ClassVar[str] = "set remove"


@dataclasses.dataclass(frozen=True, kw_only=True)
class SetGroupRequest(_SetRequest):
    """Put conditions of one project in the condition group ``group``, or take them out.

    A second call with another ``source`` puts conditions of another project in the group.
    """

    COMMAND: ClassVar[str] = "set group"
    PATH_FIELDS: ClassVar[tuple[str, ...]] = ("project", "source")

    analysis_set: str
    group: str
    source: str | None = None
    conditions: tuple[str, ...] = ()
    remove: bool = False


@dataclasses.dataclass(frozen=True, kw_only=True)
class SetReplicatesRequest(_SetRequest):
    """Give the movies of a set their biological replicates, from the CSV file ``table``.

    The table is the whole assignment: a movie that is not in it has no biological replicate.
    """

    COMMAND: ClassVar[str] = "set replicates"
    PATH_FIELDS: ClassVar[tuple[str, ...]] = ("project", "table")

    analysis_set: str
    table: str


@dataclasses.dataclass(frozen=True, kw_only=True)
class SetFreezeRequest(_SetRequest):
    """Freeze a set as its next version."""

    COMMAND: ClassVar[str] = "set freeze"

    analysis_set: str


@dataclasses.dataclass(frozen=True, kw_only=True)
class SetShowRequest(Request):
    """Read one set, or each set of the project when ``analysis_set`` is ``None``."""

    COMMAND: ClassVar[str] = "set show"
    PATH_FIELDS: ClassVar[tuple[str, ...]] = ("project",)
    PROJECT_FIELD: ClassVar[str | None] = "project"

    project: str
    analysis_set: str | None = None

    def writes_project(self) -> bool:
        """Return ``False``: the command reads the project without its lock."""
        return False


# --- the results --------------------------------------------------------------------------------


@dataclasses.dataclass(frozen=True)
class SetChangeResult:
    """The set after a change. ``changed`` is ``False`` when the project was not written."""

    project: Path
    analysis_set: AnalysisSet
    #: What the command did, for a person.
    text: str
    #: What the person did not ask for by name.
    notes: tuple[str, ...] = ()
    changed: bool = True


@dataclasses.dataclass(frozen=True)
class SetFreezeResult:
    """The frozen version. ``created`` is ``False`` when nothing changed since that version."""

    project: Path
    version: AnalysisSetVersion
    created: bool


@dataclasses.dataclass(frozen=True)
class SetMovie:
    """A movie of a project of a set, in numbers of molecules."""

    movie_id: str
    name: str
    #: The molecules of the project, the members of the set, and what a freeze takes now.
    n_molecules: int
    n_members: int
    n_taken: int
    biological_replicate: str | None = None


@dataclasses.dataclass(frozen=True)
class SetCondition:
    """A condition of a project of a set, in numbers of molecules."""

    condition_id: str
    label: str
    #: The condition group, or ``""``.
    group: str
    n_molecules: int
    n_members: int
    n_taken: int


@dataclasses.dataclass(frozen=True)
class SetProject:
    """A project that a set names, as its file is now (#2715)."""

    ref: str
    path: Path
    n_members: int
    #: Why the project cannot be read, else ``None``. Then it has no state and no counts.
    unavailable: str | None = None
    #: The name of its correction state.
    state: str | None = None
    #: Each movie and each condition of the project, also one that has no member.
    movies: tuple[SetMovie, ...] = ()
    conditions: tuple[SetCondition, ...] = ()


@dataclasses.dataclass(frozen=True)
class SetOverview:
    """One set as it is now, and its frozen versions."""

    analysis_set: AnalysisSet
    links: Mapping[str, ProjectLink]
    versions: tuple[AnalysisSetVersion, ...]
    #: What a freeze would do now. ``None`` in a list of sets.
    check: AnalysisSetCheck | None = None
    #: The projects that the set names, this one first. Empty in a list of sets.
    projects: tuple[SetProject, ...] = ()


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


def _reference(
    owner: Path, path: Path, before: AnalysisSetDefinition, frozen: Iterable[str] = ()
) -> str:
    """Return the reference of the set for the project that is, or was, at ``path``, or refuse.

    ``frozen`` gives the references of the frozen versions, where a project can also be found.
    """
    from tether.project.analysis_sets import (
        OWNER,
        _reference_at,
        _same_file,
        read_project_links,
    )

    links = read_project_links(owner)
    paths = {
        ref: owner if ref == OWNER else links[ref].path for ref in before.references.union(frozen)
    }
    found = [ref for ref, stored in paths.items() if _same_file(stored, path)]
    if len(found) > 1 and path.is_file():  # another project is now where one that moved was
        found = [ref for ref in found if ref == _reference_at(owner, path)] or found
    if not found:
        raise RequestRefused(f"the set {before.name!r} has nothing of the project {path.name}")
    return found[0]


def _available(path: Path) -> Path:
    """Return ``path``, or refuse a project that is missing or not on this disk."""
    from tether.project.analysis_sets import _unavailable

    why = _unavailable(path)
    if why is not None:
        raise RequestRefused(f"the project {path.name} {why}")
    return path


# --- the changes --------------------------------------------------------------------------------

_Change = tuple["AnalysisSetDefinition", str, tuple[str, ...]]


def _chosen(
    path: Path, request: _MembersRequest, members: set[str] | None = None
) -> tuple[set[str], tuple[str, ...]]:
    """Return the key of each molecule that ``request`` names, of ``members`` or of ``path``.

    A set has keys, and two molecules can have one key. The second value says how many molecules
    come with the named ones for that reason.
    """
    from tether.imaging.extract import read_molecules
    from tether.project.analysis_sets import _text
    from tether.project.conditions import condition_labels
    from tether.services.movies import read_movie_names

    if request.every == bool(request.conditions or request.movies or request.molecules):
        raise RequestRefused(
            "name the molecules: all of them, or some by condition, movie or key, and not both"
        )
    rows = []
    if members is None or request.conditions or request.movies:  # else the file can be missing
        table = read_molecules(_available(path))
        columns = (table[c] for c in ("molecule_key", "condition_id", "movie_id"))
        rows = [tuple(map(_text, row)) for row in zip(*columns, strict=True)]
    pool = {key for key, _, _ in rows} if members is None else members
    if request.every:
        return pool, ()
    if unknown := [key for key in request.molecules if key not in pool]:
        where = path.name if members is None else "the set"
        raise RequestRefused(f"{where} has no molecule {_listed(unknown)}")
    conditions = movies = []
    if request.conditions:
        conditions = _one_of(request.conditions, condition_labels(path), "condition", path.name)
    if request.movies:
        movies = _one_of(request.movies, read_movie_names(path), "movie", path.name)
    named = {row for row in rows if row[1] in conditions or row[2] in movies}
    keys = {key for key, _, _ in named} & pool
    more = sum(row[0] in keys and row not in named for row in rows)
    text = f"{more} other molecule(s) have the key of a named one, so they are included too"
    return keys | set(request.molecules), (text,) if more else ()


def _add(request: SetAddRequest, project: Project, before: AnalysisSetDefinition) -> _Change:
    from tether.project.analysis_sets import link_project

    path = Path(request.source or project.path)
    keys, notes = _chosen(path, request)
    if not keys:  # a project or a movie with no molecule
        return before, f"{path.name} has no molecule to add", notes
    ref = link_project(project, path)  # only now: a refused request leaves no link
    old = set(before.members.get(ref, ()))
    after = dataclasses.replace(before, members={**before.members, ref: tuple(old | keys)})
    return after, f"added {len(keys - old)} member(s) of {path.name}", notes


def _remove(request: SetRemoveRequest, project: Project, before: AnalysisSetDefinition) -> _Change:
    path = Path(request.source or project.path)
    ref = _reference(project.path, path, before)
    old = set(before.members.get(ref, ()))
    keys, notes = _chosen(path, request, old)
    after = dataclasses.replace(before, members={**before.members, ref: tuple(old - keys)})
    if request.every:
        groups = {g: tuple(p for p in ps if p[0] != ref) for g, ps in before.groups.items()}
        after = dataclasses.replace(
            after,
            groups={g: pairs for g, pairs in groups.items() if pairs},
            biological_replicates={
                r: movies for r, movies in before.biological_replicates.items() if r != ref
            },
        )
    return after, f"removed {len(keys)} member(s) of {path.name}", notes


def _group(request: SetGroupRequest, project: Project, before: AnalysisSetDefinition) -> _Change:
    from tether.project.analysis_sets import link_project
    from tether.project.conditions import condition_labels

    if not request.conditions:
        raise RequestRefused("name the conditions")
    path = Path(request.source or project.path)
    labels = condition_labels(_available(path))
    ids = _one_of(request.conditions, labels, "condition", path.name)
    pairs = set(before.groups.get(request.group, ()))
    if request.remove:
        ref = _reference(project.path, path, before)
        pairs -= {(ref, i) for i in ids}
    else:
        ref = link_project(project, path)
        pairs |= {(ref, i) for i in ids}
    groups = {**before.groups, request.group: tuple(pairs)}
    if not pairs:
        del groups[request.group]
    text = f"the group {request.group!r} has {len(pairs)} condition(s)"
    return dataclasses.replace(before, groups=groups), text, ()


def _edit(request: SetEditRequest, _project: Project, before: AnalysisSetDefinition) -> _Change:
    names = ("name", "mode", "molecule_filter", "scope", "kinetic")
    given = {n: value for n in names if (value := getattr(request, n)) is not None}
    if not given:
        raise RequestRefused("give a new name or a new setting")
    for name in given.keys() & {"molecule_filter", "scope"}:
        given[name] = given[name].replace("-", "_")
    return dataclasses.replace(before, **given), "changed the set", ()


def _table_rows(table: Path) -> list[tuple[int, str, str, str]]:
    """Return the line, the project, the movie and the replicate of each row of the CSV file."""
    try:
        with table.open(encoding="utf-8-sig", newline="") as fh:
            reader = csv.DictReader(fh, strict=True)
            columns = sorted(reader.fieldnames or ())
            rows = [(reader.line_num, row) for row in reader]
    except (OSError, UnicodeDecodeError, csv.Error) as exc:
        raise RequestRefused(f"cannot read the table {table.name}: {exc}") from exc
    if columns != sorted(TABLE_HEADER):
        names = ", ".join(TABLE_HEADER)
        raise RequestRefused(f"the first line of {table.name} must name the columns {names}")
    out = []
    for line, row in rows:
        if None in row or None in row.values():
            raise RequestRefused(f"line {line} of {table.name} does not have three cells")
        cells = [row[name].strip() for name in TABLE_HEADER]
        if any(cells):  # a spreadsheet program can write empty rows at the end
            out.append((line, *cells))
    return out


def _replicates(
    request: SetReplicatesRequest, project: Project, before: AnalysisSetDefinition
) -> _Change:
    from tether.project.analysis_sets import (
        OWNER,
        _identity_rows,
        _same_file,
        read_project_links,
    )
    from tether.services.movies import read_movie_names

    table = Path(request.table)
    links = read_project_links(project.path)
    paths = {OWNER: project.path} | {r: links[r].path for r in before.members if r != OWNER}
    # Each project that the table names: its movies by id, their names and their SHA-256.
    movies: dict[str, tuple[Mapping[str, str], Mapping[str, str]]] = {}
    seen: dict[Any, tuple[int, str]] = {}
    out: dict[str, dict[str, str]] = {}
    for line, text, movie, label in _table_rows(table):
        try:
            at = [r for r, p in paths.items() if _same_file(p, table.parent / text)]
            at = at or [r for r, p in paths.items() if p.name == text] if text else [OWNER]
            if len(at) != 1:
                raise RequestRefused(f"the set has {len(at) or 'no'} project {text!r}")
            (ref,) = at
            if ref not in movies:
                path = _available(paths[ref])
                movies[ref] = read_movie_names(path), _identity_rows(path, "movies")
            names, hashes = movies[ref]
            (movie_id,) = _one_of([movie], names, "movie", paths[ref].name)
        except RequestRefused as exc:
            raise RequestRefused(f"line {line} of {table.name}: {exc}") from exc
        # One movie file in two projects is one technical replicate, so it has one label too.
        first, other = seen.setdefault(hashes.get(movie_id) or (ref, movie_id), (line, label))
        if other != label:
            raise RequestRefused(
                f"line {line} of {table.name} gives the movie {movie!r} another replicate than "
                f"line {first}"
            )
        if label:
            out.setdefault(ref, {})[movie_id] = label
    labels = {label for by_movie in out.values() for label in by_movie.values()}
    text = f"{sum(map(len, out.values()))} movie(s) are in {len(labels)} biological replicate(s)"
    return dataclasses.replace(before, biological_replicates=out), text, ()


# --- run ----------------------------------------------------------------------------------------

_CHANGES: dict[type[Request], Callable[..., _Change]] = {
    SetAddRequest: _add,
    SetRemoveRequest: _remove,
    SetGroupRequest: _group,
    SetReplicatesRequest: _replicates,
    SetEditRequest: _edit,
}


def run_held(
    request: _SetRequest | SetRelinkRequest, project: Project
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
    from tether.project.correction_states import _transition_lock
    from tether.project.lock import LockError
    from tether.services.curation_finish import _actor

    if isinstance(request, SetRelinkRequest):
        change = partial(_relink, request, project)
    else:
        actor = _actor(request.by, request.policy, "a change of an analysis set")
        change = partial(_change, request, project, actor)
    try:
        # From the read of the set to its new revision: another thread can hold the same writer
        # lock, and neither may store a set without the change of the other.
        with _transition_lock(project.path):
            return change()
    except (LockError, OSError) as exc:
        raise CommandFailed(f"the analysis set was not stored: {exc}") from exc
    except (ValueError, KeyError) as exc:
        raise RequestRefused(str(exc.args[0]) if exc.args else str(exc)) from exc


def _change(
    request: _SetRequest, project: Project, actor: Actor
) -> SetChangeResult | SetFreezeResult:
    from tether.project import analysis_sets as core

    path = project.path
    if isinstance(request, SetCreateRequest):
        definition = core.AnalysisSetDefinition(
            name=request.name,
            mode=request.mode,  # type: ignore[arg-type]
            molecule_filter=request.molecule_filter.replace("-", "_"),  # type: ignore[arg-type]
            scope=request.scope.replace("-", "_"),  # type: ignore[arg-type]
            kinetic=request.kinetic,
        )
        saved = core.save_analysis_set(project, definition, actor)
        return SetChangeResult(path, saved, "made the set, with no member")
    before = find_set(path, request.analysis_set)  # type: ignore[attr-defined]
    if isinstance(request, SetFreezeRequest):
        earlier = len(core.read_analysis_set_versions(path, before.set_id))
        version = core.freeze_analysis_set(project, before.set_id, actor)
        return SetFreezeResult(path, version, created=version.version > earlier)
    definition, text, notes = _CHANGES[type(request)](request, project, before.definition)
    after = core.save_analysis_set(project, definition, actor, set_id=before.set_id)
    return SetChangeResult(path, after, text, notes, changed=after.revision != before.revision)


def _relink(request: SetRelinkRequest, project: Project) -> SetChangeResult:
    from tether.project import analysis_sets as core

    path = project.path
    found = find_set(path, request.analysis_set)
    versions = core.read_analysis_set_versions(path, found.set_id)
    frozen = {ref for version in versions for ref in version.projects}
    ref = _reference(path, Path(request.source), found.definition, frozen)
    if ref == core.OWNER:
        raise RequestRefused(f"{path.name} stores the set, so the set has no link to it")
    link = core.relink_project(project, ref, request.moved)
    return SetChangeResult(path, found, f"linked {link.path.name} again")


def _run(request: _SetRequest | SetRelinkRequest) -> Any:
    from tether.services.scan import _open, _writer_lock

    project = _open(request.project)
    with _writer_lock(project):
        return run_held(request, project)


def run_change(request: _SetRequest | SetRelinkRequest) -> SetChangeResult:
    """Make or change a set; the errors are those of [`run_held`][]."""
    return _run(request)


def run_freeze(request: SetFreezeRequest) -> SetFreezeResult:
    """Freeze a set; the errors are those of [`run_held`][]."""
    return _run(request)


def _project_now(
    ref: str, path: Path, link: ProjectLink | None, one: AnalysisSetDefinition, document: Any
) -> SetProject:
    """Return the project ``ref`` of the set ``one`` as it is now, for a freeze of ``document``."""
    from collections import Counter

    from tether.imaging.extract import read_molecules
    from tether.project import analysis_sets as core
    from tether.project.conditions import condition_labels
    from tether.project.correction_states import read_correction_state
    from tether.services.movies import read_movie_names

    members = set(one.members.get(ref, ()))
    try:
        why = None if link is None else core._unavailable(path)
        if why is None and link is not None and not core._is_linked(path, link):
            why = "is not the project that was linked: its checksum differs"
        if why is not None:
            return SetProject(ref, path, len(members), unavailable=why)
        table = read_molecules(path)
        movies, labels = read_movie_names(path), condition_labels(path)
        state = read_correction_state(path).state.value
    except (OSError, KeyError) as exc:
        return SetProject(ref, path, len(members), unavailable=f"cannot be read ({exc})")
    keys = [core._text(key) in members for key in table["molecule_key"]]
    taken = [m for m in document["molecules"] if m["project"] == ref]

    def counts(column: str) -> dict[str, tuple[int, int, int]]:
        ids = [core._text(i) for i in table[column]]
        every, of_set = Counter(ids), Counter(i for i, k in zip(ids, keys, strict=True) if k)
        frozen = Counter(m[column] for m in taken)
        return {i: (n, of_set[i], frozen[i]) for i, n in every.items()}

    group_of = {c: g for g, pairs in one.groups.items() for r, c in pairs if r == ref}
    replicates = one.biological_replicates.get(ref, {})
    return SetProject(
        ref,
        path,
        len(members),
        state=state,
        movies=tuple(
            SetMovie(i, movies.get(i, i), *n, replicates.get(i))
            for i, n in counts("movie_id").items()
        ),
        conditions=tuple(
            SetCondition(i, labels.get(i, i), group_of.get(i, ""), *n)
            for i, n in counts("condition_id").items()
        ),
    )


def run_show(request: SetShowRequest) -> SetShowResult:
    """Read one set, its counts and what a freeze would refuse, or list every set."""
    from tether.project import analysis_sets as core
    from tether.services.scan import _open

    path = _open(request.project).path
    try:
        links = core.read_project_links(path)
        if request.analysis_set is None:
            found = list(core.read_analysis_sets(path).values())
        else:
            found = [find_set(path, request.analysis_set)]
        out = []
        for one in found:
            versions = tuple(core.read_analysis_set_versions(path, one.set_id))
            used = {ref: links[ref] for ref in sorted(one.definition.references & links.keys())}
            if request.analysis_set is None:
                out.append(SetOverview(one, used, versions))
                continue
            document, check = core._document(path, one.definition)
            paths = {core.OWNER: path} | {ref: link.path for ref, link in used.items()}
            projects = tuple(
                _project_now(ref, at, used.get(ref), one.definition, document)
                for ref, at in paths.items()
                if ref in one.definition.references
            )
            out.append(SetOverview(one, used, versions, check, projects))
    except (OSError, ValueError, KeyError) as exc:
        raise CommandFailed(f"cannot read the analysis sets of {path.name}: {exc}") from exc
    return SetShowResult(path, tuple(out))
