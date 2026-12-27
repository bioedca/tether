# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""The ``finish-curation`` and ``reopen-curation`` service commands (#1927, ADR-0171).

``tether finish-curation PROJECT --movie M --undecided leave-out`` records that the curation of
one movie is finished for now, as **Finish curation** does in the application, and what
happens to the movie's undecided molecules: ``leave-out`` leaves them out of idealization and
plots, ``keep`` keeps them. With no undecided molecule the rule is not asked. ``tether
reopen-curation PROJECT --movie M`` returns the movie to curation, as **Reopen curation** does.
The record is the one of [`tether.project.curation_finishes`][].

Who finished is a person or a recipe (ADR-0102 §4): ``by`` names the person (``None`` reads it
as the ``labeler`` of a curation label is), and ``policy`` is the text of the rule a recipe step
names instead. A request gives one of the two, never both, and a recipe step gives a policy.

``movie`` is a ``movie_id`` or the name a front end shows for the movie (its file name). It may
be left out when exactly one movie of the project has molecules.

[`finish_movie_curation`][] and [`reopen_movie_curation`][] are the calls the application makes
with the [`Project`][tether.project.core.Project] it holds the lock through. Two reads serve the
application and write nothing, so, like [`tether.services.notices`][], they are plain functions:
[`movie_curation`][] (the counts of each movie, for the question of **Finish curation**) and
[`layer_rules`][] (the molecules each Analyze layer draws under the finishes, and its rule). The
commands import the core only when they run (ADR-0100).
"""

from __future__ import annotations

import dataclasses
from pathlib import Path
from typing import TYPE_CHECKING, ClassVar

from tether.services.base import CommandFailed, Request, RequestRefused

if TYPE_CHECKING:
    from collections.abc import Callable, Sequence
    from os import PathLike

    from tether.project.analysis_sets import AnalysisSetVersion, VersionSeries
    from tether.project.core import Project
    from tether.project.correction_states import Actor
    from tether.project.curation_finishes import CurationFinish, MovieCuration, UndecidedRule

__all__ = [
    "UNDECIDED_CHOICES",
    "FinishCurationRequest",
    "FinishCurationResult",
    "ReopenCurationRequest",
    "finish_movie_curation",
    "layer_rules",
    "movie_curation",
    "reopen_movie_curation",
    "run",
    "run_reopen",
    "undecided_rules",
]

#: The command-line spelling of each undecided rule, and the stored value.
UNDECIDED_CHOICES = {"leave-out": "leave_out", "keep": "keep"}


@dataclasses.dataclass(frozen=True, kw_only=True)
class FinishCurationRequest(Request):
    """Finish the curation of ``movie`` of ``project``, by a person or by a recipe policy.

    ``undecided`` is ``"leave-out"`` or ``"keep"``, needed when undecided molecules remain.
    """

    COMMAND: ClassVar[str] = "finish-curation"
    VERSION: ClassVar[int] = 1
    PATH_FIELDS: ClassVar[tuple[str, ...]] = ("project",)
    PROJECT_FIELD: ClassVar[str | None] = "project"

    project: str
    movie: str | None = None
    undecided: str | None = None
    by: str | None = None
    policy: str | None = None


@dataclasses.dataclass(frozen=True, kw_only=True)
class ReopenCurationRequest(Request):
    """Return ``movie`` of ``project`` to curation, by a person or by a recipe policy."""

    COMMAND: ClassVar[str] = "reopen-curation"
    VERSION: ClassVar[int] = 1
    PATH_FIELDS: ClassVar[tuple[str, ...]] = ("project",)
    PROJECT_FIELD: ClassVar[str | None] = "project"

    project: str
    movie: str | None = None
    by: str | None = None
    policy: str | None = None


@dataclasses.dataclass(frozen=True)
class FinishCurationResult:
    """The outcome of either command: the project, the movie's name and the stored row."""

    project: Path
    movie_name: str
    finish: CurationFinish


def movie_curation(path: str | PathLike[str]) -> dict[str, MovieCuration]:
    """Return the counts of each movie of the project at ``path`` now (a read, no lock)."""
    from tether.project.curation_finishes import movie_curation as read  # noqa: PLC0415

    return read(path)


def layer_rules(
    path: str | PathLike[str], selections: Sequence[object]
) -> list[tuple[list[str] | AnalysisSetVersion | VersionSeries | None, UndecidedRule]] | None:
    """Return what each selection draws under the finishes in force, and its rule (a read).

    ``selections`` are the ``molecule_keys`` arguments of the population functions
    ([`resolve_selection`][tether.analysis.selection.resolve_selection]): ``None`` is every
    molecule. For each one this returns the keys to draw, without the undecided molecules a
    finish leaves out (``None`` when nothing is left out of every molecule), and the
    [`UndecidedRule`][tether.project.curation_finishes.UndecidedRule] of its molecules.
    A frozen version of an analysis set, or one series of it, comes back as it is: it holds no
    molecule that a finish leaves out, and the plot reads its replicates from it (#946).
    Returns ``None`` when no finish in force leaves out or keeps an undecided molecule, so
    the caller draws exactly as before.
    """
    from tether.analysis.selection import resolve_selection  # noqa: PLC0415
    from tether.imaging.extract import read_molecules  # noqa: PLC0415
    from tether.project.analysis_sets import AnalysisSetVersion, VersionSeries  # noqa: PLC0415
    from tether.project.curation_finishes import undecided_rule_of  # noqa: PLC0415

    whole = undecided_rule_of(path)
    if not (whole.left_out or whole.kept):
        return None
    every: list[str] | None = None
    out: list[tuple[list[str] | AnalysisSetVersion | VersionSeries | None, UndecidedRule]] = []
    for selection in selections:
        keys = resolve_selection(selection, path)  # type: ignore[arg-type]
        named = keys is not None
        if keys is None:
            if every is None:
                every = list(
                    dict.fromkeys(
                        k.decode() if isinstance(k, bytes) else str(k)
                        for k in read_molecules(path)["molecule_key"]
                    )
                )
            keys = every
        rule = whole.within(keys)
        if rule.left_out:
            out.append(([k for k in keys if k not in rule.left_out], rule))
        elif isinstance(selection, AnalysisSetVersion | VersionSeries):
            out.append((selection, rule))
        else:
            out.append((keys if named else None, rule))
    return out


def undecided_rules(
    project: Project, conditions: Sequence[str] = ()
) -> dict[str | None, UndecidedRule]:
    """Return the undecided rule of every molecule (``None``) and of each condition (a read).

    The application's **Idealize project…** fits the accepted molecules, so an undecided
    molecule joins the fit only when a finish in force keeps it, and the dialog states the
    rule of the molecules it fits
    ([`UndecidedRule.text`][tether.project.curation_finishes.UndecidedRule.text]). The rule
    holds the unique ``molecule_id`` of each undecided molecule, as the fit chooses them
    ([`fit_scopes`][tether.services.idealize.fit_scopes], #2221).
    """
    from tether.project.curation_finishes import UndecidedRule  # noqa: PLC0415
    from tether.services.idealize import fit_scopes  # noqa: PLC0415

    return {
        condition: UndecidedRule(
            left_out=frozenset(scope.ids("left_out")),
            kept=frozenset(scope.ids("kept")),
            open=frozenset(scope.ids("open")),
        )
        for condition, scope in fit_scopes(project, conditions).items()
    }


def _actor(by: str | None, policy: str | None, what: str) -> Actor:
    from tether.project.correction_states import Actor  # noqa: PLC0415

    if by is not None and policy is not None:
        raise RequestRefused(f"{what} is recorded for a person (--by) or a policy, not both")
    try:
        return Actor.policy(policy) if policy is not None else Actor.person(by)
    except ValueError as exc:
        raise RequestRefused(f"{what} needs who did it: {exc}") from exc


def _undecided(value: str | None) -> object:
    from tether.project.curation_finishes import Undecided  # noqa: PLC0415

    if value is None:
        return None
    stored = UNDECIDED_CHOICES.get(value, value if value in UNDECIDED_CHOICES.values() else None)
    if stored is None:
        raise RequestRefused(
            f"undecided must be one of {', '.join(UNDECIDED_CHOICES)}, got {value!r}"
        )
    return Undecided(stored)


def _movie(path: Path, movie: str | None) -> tuple[str, str]:
    """Return ``(movie_id, name)`` of the movie ``movie`` names; refuse when it is not one."""
    from tether.project.curation_finishes import movie_curation  # noqa: PLC0415
    from tether.services.movies import read_movie_names  # noqa: PLC0415

    try:
        with_molecules = movie_curation(path)
        names = read_movie_names(path)
    except (OSError, KeyError, ValueError) as exc:
        raise RequestRefused(f"cannot read the movies of {path}: {exc}") from exc
    if movie is None:
        if len(with_molecules) == 1:
            (only,) = with_molecules
            return only, str(names.get(only, only))
        listing = ", ".join(str(names.get(m, m)) for m in with_molecules) or "none"
        raise RequestRefused(f"name the movie with --movie (movies with molecules: {listing})")
    if movie in with_molecules:
        return movie, str(names.get(movie, movie))
    matches = [m for m in with_molecules if names.get(m) == movie]
    if len(matches) == 1:
        return matches[0], movie
    if len(matches) > 1:
        raise RequestRefused(f"{len(matches)} movies are named {movie!r}; give its movie_id")
    listing = ", ".join(str(names.get(m, m)) for m in with_molecules) or "none"
    raise RequestRefused(f"no movie {movie!r} has molecules (movies with molecules: {listing})")


def finish_movie_curation(
    project: Project,
    movie_id: str,
    undecided: str | None,
    *,
    by: str | None = None,
    policy: str | None = None,
    write_guard: Callable[[], None] | None = None,
) -> CurationFinish:
    """Finish the curation of ``movie_id`` of ``project``, whose lock the caller holds.

    Raises [`RequestRefused`][tether.services.base.RequestRefused] (nothing written) for a bad
    actor or rule, a movie with no molecules, or undecided molecules and no rule;
    [`CommandFailed`][tether.services.base.CommandFailed] when the store refuses the write.
    """
    from tether.project import curation_finishes as store  # noqa: PLC0415
    from tether.project.lock import LockError  # noqa: PLC0415

    actor = _actor(by, policy, "a finished curation")
    rule = _undecided(undecided)
    try:
        return store.finish_curation(
            project,
            movie_id,
            rule,  # type: ignore[arg-type]
            actor,
            write_guard=write_guard,
        )
    except ValueError as exc:
        raise RequestRefused(f"the curation cannot be finished: {exc}") from exc
    except (LockError, OSError) as exc:
        raise CommandFailed(str(exc)) from exc


def reopen_movie_curation(
    project: Project,
    movie_id: str,
    *,
    by: str | None = None,
    policy: str | None = None,
    write_guard: Callable[[], None] | None = None,
) -> CurationFinish:
    """Return ``movie_id`` of ``project`` to curation; the caller holds the lock."""
    from tether.project import curation_finishes as store  # noqa: PLC0415
    from tether.project.lock import LockError  # noqa: PLC0415

    actor = _actor(by, policy, "a reopened curation")
    try:
        return store.reopen_curation(project, movie_id, actor, write_guard=write_guard)
    except ValueError as exc:
        raise RequestRefused(f"the curation cannot be reopened: {exc}") from exc
    except (LockError, OSError) as exc:
        raise CommandFailed(str(exc)) from exc


def _held(
    request: FinishCurationRequest | ReopenCurationRequest,
    write: Callable[[Project, str], CurationFinish],
) -> FinishCurationResult:
    from tether.project.core import Project  # noqa: PLC0415
    from tether.project.lock import LockError  # noqa: PLC0415

    try:
        project = Project.open(request.project)
    except (OSError, ValueError) as exc:
        raise RequestRefused(f"cannot open {request.project}: {exc}") from exc
    movie_id, name = _movie(project.path, request.movie)
    try:
        project.acquire_lock()
    except LockError as exc:
        raise CommandFailed(f"cannot take the lock of {request.project}: {exc}") from exc
    try:
        finish = write(project, movie_id)
    finally:
        project.release_lock()
    return FinishCurationResult(project=project.path, movie_name=name, finish=finish)


def run(request: FinishCurationRequest) -> FinishCurationResult:
    """Finish the curation of the movie; refuse before any write when it cannot be finished."""
    _actor(request.by, request.policy, "a finished curation")
    _undecided(request.undecided)
    return _held(
        request,
        lambda project, movie_id: finish_movie_curation(
            project, movie_id, request.undecided, by=request.by, policy=request.policy
        ),
    )


def run_reopen(request: ReopenCurationRequest) -> FinishCurationResult:
    """Return the movie to curation; refuse when its curation is not finished."""
    _actor(request.by, request.policy, "a reopened curation")
    return _held(
        request,
        lambda project, movie_id: reopen_movie_curation(
            project, movie_id, by=request.by, policy=request.policy
        ),
    )
