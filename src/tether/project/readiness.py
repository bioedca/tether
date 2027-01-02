# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""The readiness of each stage of a project: what is complete, what is stale, what is next.

[`read_project_readiness`][] is the one Qt-free function behind ``tether status`` (#896,
PRD §7.13 FR-WORKFLOW-3) and behind the application's view of the same project: the guided
mode (#897), the disabled controls (#898) and the resume (#628) read this record, so the
window and a script cannot disagree on what the next step is.

The read is the one of ``tether info`` (#655): the project is opened read-only and no lock
is taken. It reads [`tether.project.summary.read_project_summary`][] with the stale check,
the stored jobs and stale marks of ADR-0126 ([`tether.project.jobs`][]), the recorded inputs
of each active trace generation compared with ``/movies`` now (ADR-0103, #1503), the correction
state of G03 ([`tether.project.correction_states`][]) and its frozen versions
([`tether.project.correction_versions`][], #929), the carried, new and lost
molecules of each movie extracted again
([`tether.project.generation_reconcile.reconciliation_counts`][], #923), the deposit
records of the project ([`tether.project.deposits`][], #957), and the finished curation of
each movie ([`tether.project.curation_finishes`][], #1927). It also compares each result
snapshot with the data ([`tether.project.snapshots.check_result_snapshots`][], #2657). A stage
whose issue has not landed yet is reported as [`NOT_AVAILABLE_TEXT`][], never as ready or as
missing.

[`ProjectReadiness.to_dict`][] is the documented, versioned JSON layout
([`READINESS_FORMAT_VERSION`][]); ``docs/cli.md`` lists its keys.
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path
from typing import TYPE_CHECKING, Any

from tether.project.summary import ProjectSummaryError

if TYPE_CHECKING:
    from collections.abc import Collection
    from os import PathLike

    from tether.project.correction_states import CorrectionStatus
    from tether.project.curation_finishes import UndecidedRule
    from tether.project.deposits import DepositRecord
    from tether.project.generation_reconcile import ReconciliationCounts
    from tether.project.jobs import JobRecord
    from tether.project.summary import ProjectSummary

__all__ = [
    "NOT_AVAILABLE_TEXT",
    "READINESS_FORMAT_VERSION",
    "SECTIONS",
    "STAGES",
    "JobStatus",
    "NextStep",
    "ProjectReadiness",
    "ProjectReadinessError",
    "StaleItem",
    "StageReadiness",
    "StageState",
    "VersionStatus",
    "read_project_readiness",
]

#: Version of the `ProjectReadiness.to_dict` layout. A key may be *added* without a bump;
#: renaming or removing one, or changing what a value means, bumps it.
READINESS_FORMAT_VERSION = 1

#: What a stage that a later issue adds says until that issue lands.
NOT_AVAILABLE_TEXT = "not available in this version"

#: The four sections of the workflow (FR-WORKFLOW-1), in order: ``(id, title)``.
SECTIONS: tuple[tuple[str, str], ...] = (
    ("prepare", "Prepare"),
    ("curate", "Curate and correct"),
    ("analyze", "Analyze"),
    ("deposit", "Deposit"),
)

#: Every stage in workflow order: ``(key, name, section id, issue that adds it or None)``.
STAGES: tuple[tuple[str, str, str, int | None], ...] = (
    ("sources", "sources and geometry", "prepare", None),
    ("map", "map", "prepare", None),
    ("traces", "trace generation", "prepare", None),
    ("curation", "curation", "curate", None),
    ("corrections", "corrections", "curate", None),
    ("analysis_sets", "analysis sets", "analyze", None),
    ("fits", "fits", "analyze", None),
    ("results", "results", "analyze", None),
    ("deposit", "deposit", "deposit", 956),
)

#: The stage of each node of the dependency graph (ADR-0103), for the stale marks.
_NODE_STAGE = {
    "source_movie": "sources",
    "geometry_recipe": "sources",
    "map": "map",
    "trace_generation": "traces",
    "curation_labels": "curation",
    "analysis_windows": "corrections",
    "calibration_windows": "corrections",
    "factor_version": "corrections",
    "correction_version": "corrections",
    "review_snapshot": "corrections",
    "analysis_set_version": "analysis_sets",
    "fit": "fits",
    "result_snapshot": "results",
    "package_manifest": "deposit",
    "deposit_record": "deposit",
}

#: The node whose instances are ``<set id>/v<number>`` (``tether.project.analysis_sets``).
_SET_VERSION = "analysis_set_version"

#: The nodes whose instances are ``<id>/v<number>``: a later version of one id replaces an
#: earlier one. The other one is a result snapshot (``tether.project.snapshots``).
_VERSIONED = (_SET_VERSION, "result_snapshot")

#: The job of one fit of a model scan (`tether.services.scan.ScanFitRequest`).
_SCAN_FIT = "scan fit"

#: The stage that the job of each service command (ADR-0100) works on.
_COMMAND_STAGE = {
    "extract": "traces",
    "batch": "traces",
    "idealize": "fits",
    "idealize --each-condition": "fits",
    _SCAN_FIT: "fits",
    "map": "map",
}

#: The ``nstates_selected_by`` of a fit imported from standalone tMAVEN (#367 handoff).
_IMPORTED = "imported"
_REFIT_ACTION = "refit the stale models (tether idealize PROJECT --stale-only)"
_RESCAN_ACTION = (
    "freeze a new version of the analysis set, if its latest one is out of date, and scan it "
    "again (tether scan run PROJECT SET)"
)

_RESULT_ACTION = "export a figure of the latest frozen version of an analysis set as a result"
_STALE_RESULT_ACTION = (
    "freeze a new version of the analysis set, if its latest one is out of date, and export a "
    "figure of it as a result"
)

#: What to do next in each correction state of G03; ``""`` where nothing is left to do.
_CORRECTION_ACTIONS = {
    "APPARENT_REVIEW": "finish the initial curation, then confirm the bleedthrough factor α",
    "BLEEDTHROUGH_REQUIRED": "give the bleedthrough factor α a source and confirm it",
    "GAMMA_REVIEW": "review the γ contributors, then approve the factors",
    "CALIBRATION_BLOCKED": "add γ evidence, or give an override with a source",
    "CALIBRATION_APPROVED": "apply the correction version",
    "CORRECTED_REVIEW": "review the corrected traces and windows, then finish the review",
    "ANALYSIS_READY": "",
    "CALIBRATION_STALE": "calculate the factors again: the calibration evidence changed",
}


class ProjectReadinessError(ProjectSummaryError):
    """The project could not be read; the message names the path and the reason."""


class StageState(StrEnum):
    """The state of one stage. The value is the JSON text; [`text`][] the printed one."""

    READY = "ready"
    #: The stage does not apply to this project (an analysis-only import has no movie).
    NOT_NEEDED = "not_needed"
    IN_PROGRESS = "in_progress"
    NOT_STARTED = "not_started"
    STALE = "stale"
    BLOCKED = "blocked"
    #: A job of the stage is running now.
    RUNNING = "running"
    NOT_AVAILABLE = "not_available"

    @property
    def text(self) -> str:
        """The words that the text output prints."""
        if self is StageState.NOT_AVAILABLE:
            return NOT_AVAILABLE_TEXT
        return self.value.replace("_", " ")

    @property
    def done(self) -> bool:
        """Whether the stage needs nothing more: ready, or not needed."""
        return self in (StageState.READY, StageState.NOT_NEEDED)


@dataclass(frozen=True)
class StageReadiness:
    """One stage: its state, a short detail, and what to do when it is not done."""

    key: str
    name: str
    section: str
    state: StageState
    detail: str
    action: str
    #: The issue that adds the stage, for a stage that is not available yet.
    issue: int | None = None

    def to_dict(self) -> dict[str, Any]:
        """Return the JSON form."""
        return {
            "key": self.key,
            "name": self.name,
            "section": self.section,
            "state": self.state.value,
            "detail": self.detail,
            "action": self.action,
            "issue": self.issue,
        }


@dataclass(frozen=True)
class StaleItem:
    """One stale record and the reason it is stale."""

    stage: str
    item: str
    reason: str

    def to_dict(self) -> dict[str, Any]:
        """Return the JSON form."""
        return {"stage": self.stage, "item": self.item, "reason": self.reason}


@dataclass(frozen=True)
class JobStatus:
    """One stored job (ADR-0126) as a reader sees it."""

    job_id: str
    command: str
    stage: str | None
    state: str
    n_parts: int
    n_completed: int
    error: str

    def to_dict(self) -> dict[str, Any]:
        """Return the JSON form."""
        return {
            "job_id": self.job_id,
            "command": self.command,
            "stage": self.stage,
            "state": self.state,
            "n_parts": self.n_parts,
            "n_completed": self.n_completed,
            "error": self.error,
        }


@dataclass(frozen=True)
class NextStep:
    """The next step: the stage and section to go to, and what to do there."""

    stage: str | None
    section: str | None
    action: str

    def to_dict(self) -> dict[str, Any]:
        """Return the JSON form."""
        return {"stage": self.stage, "section": self.section, "action": self.action}


@dataclass(frozen=True)
class VersionStatus:
    """One frozen correction version (#929): who approved it, when, and whether it is applied."""

    version: int
    #: ``person`` or ``policy`` (ADR-0102 §4).
    by: str
    #: The person's name, or the policy text.
    approved_by: str
    approved_at: str
    applied: bool

    def to_dict(self) -> dict[str, Any]:
        """Return the JSON form."""
        return {
            "version": self.version,
            "by": self.by,
            "approved_by": self.approved_by,
            "approved_at": self.approved_at,
            "applied": self.applied,
        }


@dataclass(frozen=True)
class ProjectReadiness:
    """Everything [`read_project_readiness`][] reports for one project."""

    path: str
    stages: tuple[StageReadiness, ...]
    #: The correction state of G03 by name, for example ``"GAMMA_REVIEW"``.
    correction_state: str
    stale: tuple[StaleItem, ...]
    jobs: tuple[JobStatus, ...]
    next_step: NextStep
    #: The carried, new and lost molecules of the movies extracted again (#923), or
    #: ``None`` when the store was not read for them.
    reconciliation: ReconciliationCounts | None = None
    #: Each frozen correction version, oldest first (#929).
    correction_versions: tuple[VersionStatus, ...] = ()
    #: The version that made the corrected E, or ``None`` when no version is applied.
    applied_correction_version: int | None = None
    #: Each deposit record of the project, in the order it was first stored (#957). A
    #: sandbox record is a test and never a publication.
    deposits: tuple[DepositRecord, ...] = ()
    #: Each record that could not be compared with the data, and why: it can be stale (#2657).
    not_checked: tuple[StaleItem, ...] = ()

    def stage(self, key: str) -> StageReadiness:
        """Return the stage ``key``; raise ``KeyError`` for a name that is not a stage."""
        for stage in self.stages:
            if stage.key == key:
                return stage
        raise KeyError(f"no stage {key!r}")

    def to_dict(self) -> dict[str, Any]:
        """Return the documented JSON layout of one project (``docs/cli.md``)."""
        return {
            "path": self.path,
            "stages": [s.to_dict() for s in self.stages],
            "correction_state": self.correction_state,
            "stale": [s.to_dict() for s in self.stale],
            "jobs": [j.to_dict() for j in self.jobs],
            "next_step": self.next_step.to_dict(),
            "reconciliation": None
            if self.reconciliation is None
            else self.reconciliation.to_dict(),
            "correction_versions": [v.to_dict() for v in self.correction_versions],
            "applied_correction_version": self.applied_correction_version,
            "deposits": [d.to_dict() for d in self.deposits],
            "not_checked": [s.to_dict() for s in self.not_checked],
        }


def _node_name(graph: Any, key: str) -> str:
    """Return the name of a dependency-graph node, or the key of a node it does not know."""
    try:
        return str(graph.node(key).name)
    except KeyError:
        return key


def _plural(n: int, word: str) -> str:
    return f"{n} {word}" if n == 1 else f"{n} {word}s"


def _text(value: object) -> str:
    return value.decode("utf-8") if isinstance(value, bytes) else str(value)


def _store_facts(path: Path) -> tuple[bool, int, int, frozenset[str]]:
    """Read the analysis-only flag, the movies with a map (and low), and the imported fits.

    A fit imported from standalone tMAVEN is one ``--stale-only`` never refits.
    """
    import h5py  # noqa: PLC0415

    with h5py.File(path, "r") as f:
        analysis_only = "analysis_only" in f["settings"]
        calibration = f["calibration"]
        rows = f["movies"]["table"].fields("calibration_id")[:]
        ids = [_text(v) for v in rows]
        mapped = [i for i in ids if i and i in calibration]
        low = sum(bool(calibration[i].attrs.get("low_confidence", False)) for i in set(mapped))
        models = f.get("idealization")
        imported = frozenset(
            name
            for name in (models if models is not None else ())
            if _text(models[name].attrs.get("nstates_selected_by", "")) == _IMPORTED
        )
    return analysis_only, len(mapped), low, imported


def _candidate_reasons(path: Path) -> dict[str, tuple[str, ...]]:
    """Return why each candidate of a model scan is stale, by its instance (#2314).

    The one rule is [`tether.project.scan.stale_reasons`][], which also refuses a candidate as
    the active fit. The reasons of a current candidate are empty.
    """
    from tether.project import scan  # noqa: PLC0415

    candidates = scan.read_scan_candidates(path)
    reasons = scan.stale_reasons(path, candidates)
    return {c.instance: reasons[c.name] for c in candidates}


def _prepare_stages(
    summary: ProjectSummary, analysis_only: bool, n_mapped: int, n_low: int
) -> dict[str, tuple[StageState, str, str]]:
    n_movies = len(summary.movies)
    out: dict[str, tuple[StageState, str, str]] = {}
    if analysis_only:
        skipped = (StageState.NOT_NEEDED, "the traces were imported (analysis-only)", "")
        out["sources"] = out["map"] = skipped
    elif n_movies == 0:
        add = "extract a movie into the project (tether extract MOVIE -o PROJECT)"
        out["sources"] = (StageState.NOT_STARTED, "no movie", add)
        out["map"] = (StageState.NOT_STARTED, "no movie", add)
    else:
        out["sources"] = (StageState.READY, _plural(n_movies, "movie"), "")
        low = f", {n_low} low-confidence" if n_low else ""
        if n_mapped >= n_movies:
            out["map"] = (StageState.READY, f"{_plural(n_mapped, 'movie')} with a map{low}", "")
        else:
            out["map"] = (
                StageState.IN_PROGRESS,
                f"{n_movies - n_mapped} of {n_movies} movies have no map",
                "extract each movie with a map (tether extract --map)",
            )
    if summary.n_molecules:
        out["traces"] = (StageState.READY, _plural(summary.n_molecules, "molecule"), "")
    else:
        out["traces"] = (
            StageState.NOT_STARTED,
            "no molecules",
            "extract the traces of a movie (tether extract MOVIE -o PROJECT)",
        )
    return out


def _undecided_rule(store: Path, initial_curation_finished: bool) -> tuple[UndecidedRule, int]:
    """Return the project's undecided rule and how many movies are still in curation.

    A movie's own finish or reopen record (#1927, ADR-0171) governs that movie. G03's
    project-wide ``finish initial curation`` still finishes the movies that have no such
    record, so a project with no record reads as it did. A movie is still in curation while
    it has an undecided molecule and no finish in force, counted from its labels rather than
    from the keys a finish can leave out (a key a decided molecule shares is not one).
    """
    from tether.project import curation_finishes  # noqa: PLC0415
    from tether.project.curation_finishes import UndecidedRule  # noqa: PLC0415

    rule = curation_finishes.undecided_rule_of(store)
    curation = curation_finishes.movie_curation(store)
    in_force = curation_finishes.finishes_in_force(store)
    recorded = (
        {f.movie_id for f in curation_finishes.read_curation_finishes(store)}
        if initial_curation_finished
        else set()
    )
    still_open = [
        movie
        for movie, state in curation.items()
        if state.n_undecided
        and movie not in in_force
        and (not initial_curation_finished or movie in recorded)
    ]
    if initial_curation_finished and rule.open:
        unrecorded = {
            key
            for movie, state in curation.items()
            if movie not in recorded
            for key in state.undecided_keys
        }
        rule = UndecidedRule(rule.left_out, rule.kept, rule.open - unrecorded)
    return rule, len(still_open)


def _curation_stage(
    summary: ProjectSummary,
    initial_curation_finished: bool,
    rule: UndecidedRule | None = None,
    open_movies: int | None = None,
) -> tuple[StageState, str, str]:
    counts = summary.curation
    detail = f"{counts.accepted} accepted, {counts.rejected} rejected, {counts.undecided} undecided"
    if summary.n_molecules == 0:
        return StageState.NOT_STARTED, "no molecules", "extract the traces first"
    if counts.undecided == 0:
        return StageState.READY, detail, ""
    if rule is None or open_movies is None:
        if initial_curation_finished:
            return StageState.READY, detail, ""
    else:
        # Finish curation (#1927, ADR-0171): a movie whose finish is in force is done, and
        # the detail says what its undecided molecules follow. G03's finish counts for a
        # movie with no record of its own.
        said = [f"{len(rule.left_out)} left out"] if rule.left_out else []
        said += [f"{len(rule.kept)} kept"] if rule.kept else []
        if said:
            detail += f" (curation finished: {', '.join(said)})"
        if open_movies == 0:
            return StageState.READY, detail, ""
        if said:
            detail += f"; {len(rule.open)} undecided in movies still in curation"
    action = "accept or reject the undecided molecules"
    if counts.undecided == summary.n_molecules:
        return StageState.NOT_STARTED, detail, action
    return StageState.IN_PROGRESS, detail, action


def _corrections_stage(status: CorrectionStatus) -> tuple[StageState, str, str]:
    name = status.state.value
    action = _CORRECTION_ACTIONS[name]
    detail = f"correction state {name}"
    if name == "ANALYSIS_READY":
        return StageState.READY, detail, ""
    if name == "CALIBRATION_STALE":
        return StageState.STALE, detail, action
    if name == "CALIBRATION_BLOCKED":
        return StageState.BLOCKED, detail, action
    if name == "APPARENT_REVIEW" and not status.stored:
        return StageState.NOT_STARTED, detail, action
    return StageState.IN_PROGRESS, detail, action


def _fits_stage(
    summary: ProjectSummary, imported: frozenset[str], candidates: dict[str, tuple[str, ...]]
) -> tuple[StageState, str, str]:
    models = summary.idealizations
    if not models and candidates:
        # A scan ends the fitting; the choice of the active fit is #939.
        detail = _plural(len(candidates), "scan candidate")
        n_stale = sum(bool(why) for why in candidates.values())
        if n_stale == len(candidates):
            return StageState.STALE, detail, _RESCAN_ACTION
        return StageState.READY, f"{detail}, {n_stale} stale" if n_stale else detail, ""
    if not models:
        return StageState.NOT_STARTED, "no fit", "fit the molecules (tether idealize PROJECT)"
    detail = _plural(len(models), "model")
    stale = [m.name for m in models if m.stale]
    if not stale:
        return StageState.READY, detail, ""
    actions = []
    if any(name not in imported for name in stale):
        actions.append(_REFIT_ACTION)
    from_tmaven = [name for name in stale if name in imported]
    if from_tmaven:
        actions.append(
            f"hand the molecules of {', '.join(from_tmaven)} to tMAVEN again and import "
            "the new fit (--stale-only never refits a fit imported from tMAVEN)"
        )
    return StageState.STALE, detail, ", then ".join(actions)


def _analysis_sets_stage(n_sets: int, n_versions: int, stale: bool) -> tuple[StageState, str, str]:
    """Return the stage of the analysis sets: an analysis reads a frozen version (#2715)."""
    if not n_sets:
        return StageState.NOT_STARTED, "no set", "make an analysis set"
    detail = _plural(n_sets, "set")
    if not n_versions:
        return StageState.IN_PROGRESS, f"{detail}, no frozen version", "freeze the analysis set"
    action = "freeze the analysis set again, or link a project that moved (listed under stale)"
    return (
        StageState.READY,
        f"{detail}, {_plural(n_versions, 'frozen version')}",
        action if stale else "",
    )


def _results_stage(
    results: Collection[str], outdated: Collection[str]
) -> tuple[StageState, str, str]:
    """Return the stage of the result snapshots: one current result is enough (#944)."""
    if not results:
        return StageState.NOT_STARTED, "no result", _RESULT_ACTION
    detail = _plural(len(results), "result")
    n_stale = sum(instance in outdated for instance in results)
    if n_stale == len(results):
        return StageState.STALE, detail, _STALE_RESULT_ACTION
    return StageState.READY, f"{detail}, {n_stale} stale" if n_stale else detail, ""


def _check_results(
    path: Path, summary: ProjectSummary
) -> tuple[dict[str, tuple[str, ...]], list[StaleItem]]:
    """Return why each result is stale, by its instance, and what could not be compared (#2657).

    Results that cannot be read do not stop the status: the other stages are still known.
    """
    from tether.project import dependency_graph as graph  # noqa: PLC0415
    from tether.project import snapshots  # noqa: PLC0415

    counted = {m.name: m.stale for m in summary.idealizations if m.stale is not None}
    try:
        found = snapshots.read_result_snapshots(path)
        checks = snapshots.check_result_snapshots(path, found, stale_molecules=counted)
    except (KeyError, TypeError, ValueError) as exc:
        return {}, [StaleItem("results", "results", str(exc.args[0] if exc.args else exc))]
    node = _node_name(graph, "result_snapshot")
    return (
        {s.instance: checks[s.version].stale for s in found if checks[s.version].stale},
        [
            StaleItem("results", f"{node} {s.instance}", "; ".join(checks[s.version].not_checked))
            for s in found
            if checks[s.version].not_checked
        ],
    )


def _job_status(job: JobRecord) -> JobStatus:
    return JobStatus(
        job_id=job.job_id,
        command=job.command,
        stage=_COMMAND_STAGE.get(job.command),
        state=job.state.value,
        n_parts=len(job.parts),
        n_completed=len(job.completed),
        error=job.error,
    )


def _jobs_to_retry(jobs: list[JobRecord]) -> list[JobRecord]:
    """Keep unsuccessful jobs whose latest attempt is still outstanding.

    A later job of the same command replaces an unsuccessful one. A fit of a model scan is
    replaced only by a later fit of the same set, condition, family and state count, or by a scan
    of a later version of the set, because a fit of an earlier version cannot run again
    (ADR-0181).
    """
    # The store writes UTC timestamps at fixed precision, so they sort in time order.
    finished: dict[tuple[object, ...], str] = {}
    scanned: dict[str, int] = {}
    fits = {j.job_id: json.loads(j.request)["fields"] for j in jobs if j.command == _SCAN_FIT}
    for fit in fits.values():
        set_id = fit["analysis_set"]
        scanned[set_id] = max(scanned.get(set_id, 0), fit["version"])

    def work(job: JobRecord) -> tuple[object, ...]:
        fit = fits.get(job.job_id, {})
        fields = ("analysis_set", "condition", "family", "nstates")
        return (job.command, *(fit.get(name) for name in fields))

    for job in jobs:
        if job.state == "done":
            finished[work(job)] = max(finished.get(work(job), ""), job.ended_utc)

    pending: list[JobRecord] = []
    for job in jobs:
        if job.state not in ("failed", "interrupted"):
            continue
        attempt = job.ended_utc or job.started_utc
        if attempt and finished.get(work(job), "") > attempt:
            continue
        fit = fits.get(job.job_id)
        if fit is not None and fit["version"] < scanned[fit["analysis_set"]]:
            continue
        pending.append(job)
    return pending


def _outstanding(marks: list[Any], recorded: list[Any]) -> list[Any]:
    """Keep the stale marks whose record has not been made again (Codex reviews of #1273).

    Marks are never removed (ADR-0126), and a changed record is a new instance. A mark on
    ``(node, instance)`` is superseded once an unmarked instance of the same node was made
    in its place, with the same scope. *In its place* means: made from the edited record
    itself, when the mark came straight from the edit, or else made from an instance that
    in its turn replaced the record the mark came through. A record made from an edited
    record and left unmarked was made from it as it is now, since an edit marks every
    record made from it at another identity; that holds when an edit is undone too.
    *The same scope* means: the new instance was made from the marked record's other
    inputs, each still current or replaced by a record made in its place, and nothing
    else. Two trace generations made from one map and two movies are two scopes, so
    remaking the first after a map edit leaves the second stale, and a correction version
    made from generations A and B is not replaced by one made from A alone (it is by one
    made from A and B made again).

    An analysis-set version is replaced by any later, unmarked version of its set (#934):
    each version of a set is a new instance, and its members are what a new version changes.
    A result snapshot is replaced by a later, unmarked snapshot of the same result (#943), so
    a figure that is made again never hides that another figure of the set is stale.
    """
    first: dict[tuple[str, str], Any] = {}
    for m in marks:
        first.setdefault((m.node, m.instance), m)
    inputs_of: dict[tuple[str, str], set[tuple[str, str]]] = {}
    for r in recorded:
        inputs_of.setdefault((r.node, r.instance), set()).add(
            (r.upstream_node, r.upstream_instance)
        )

    versions: dict[tuple[str, str], tuple[str, int]] = {}
    for r in recorded:
        for node, instance in ((r.node, r.instance), (r.upstream_node, r.upstream_instance)):
            own_id, _, number = instance.rpartition("/v")
            if node in _VERSIONED and number.isdecimal():
                versions[node, instance] = (own_id, int(number))

    def later_versions(node: str, instance: str) -> set[str]:
        own_id, number = versions.get((node, instance), ("", 0))
        return {
            v
            for (kind, v), (other, n) in versions.items()
            if kind == node and other == own_id and n > number and (node, v) not in first
        }

    def replacements(node: str, instance: str, seen: frozenset = frozenset()) -> set[str]:
        if node == _SET_VERSION or (node, instance) in versions:
            return later_versions(node, instance)
        mark = first.get((node, instance))
        if mark is None or (node, instance) in seen:
            return set()
        up = (mark.upstream_node, mark.upstream_instance)
        direct = up == (mark.edited_node, mark.edited_instance)
        deeper = seen | {(node, instance)}
        # A version never changes, so a record made from it again replaces nothing.
        edited_in_place = direct and up[0] != _SET_VERSION
        in_place = {up[1]} if edited_in_place else replacements(*up, deeper)
        # A marked input must itself be replaced before a dependent record is current.
        others = [
            (n, replacements(n, i, deeper) if (n, i) in first else {i})
            for n, i in sorted(inputs_of.get((node, instance), set()) - {up})
        ]
        return {
            r.instance
            for r in recorded
            if r.node == node
            and r.instance != instance
            and (r.node, r.instance) not in first
            and r.upstream_node == up[0]
            and r.upstream_instance in in_place
            and _same_scope(
                others,
                sorted(inputs_of[(r.node, r.instance)] - {(r.upstream_node, r.upstream_instance)}),
            )
        }

    return [m for m in marks if not replacements(m.node, m.instance)]


def _compared(path: Path, recorded: list[Any]) -> list[tuple[Any, str]]:
    """Compare the recorded inputs of each active trace generation with the store now.

    ADR-0103, decision 2: the comparison of recorded and current identities is the
    authority, and a mark only a cache. Extraction records, for each new generation, the
    registered checksum of its movie (``source_movie``) and the map its ``/movies`` row
    names (``map``, the ``calibration_id``), both under the movie's id (#1503). A
    generation whose recorded identity differs from the one in ``/movies`` now is stale.
    Only the active generation of each movie is compared: an earlier one has been made
    again already. A generation with no recorded inputs (a store written before #1503)
    is not compared. Returns ``(recorded input, current identity)`` for each that differs,
    the current identity ``""`` when the movie is no longer in ``/movies``.
    """
    import h5py  # noqa: PLC0415

    from tether.io.generations import generations_in  # noqa: PLC0415

    rows = [r for r in recorded if r.node == "trace_generation"]
    if not rows:
        return []
    with h5py.File(path, "r") as f:
        table = f["movies"]["table"][()]
        active = {g.generation_id for g in generations_in(f) if g.active and g.generation_id}
    current = {
        "source_movie": {_text(m["movie_id"]): _text(m["sha256"]) for m in table},
        "map": {_text(m["movie_id"]): _text(m["calibration_id"]) for m in table},
    }
    changed = []
    for r in rows:
        if r.instance not in active or r.upstream_node not in current:
            continue
        now = current[r.upstream_node].get(r.upstream_instance, "")
        if now != r.identity:
            changed.append((r, now))
    return changed


def _same_scope(wanted: list[tuple[str, set[str]]], given: list[tuple[str, str]]) -> bool:
    """Pair each given input with one wanted input it may stand for, using each once."""
    if len(wanted) != len(given):
        return False
    if not given:
        return True
    (node, instance), rest = given[0], given[1:]
    return any(
        w_node == node and instance in accepted and _same_scope(wanted[:k] + wanted[k + 1 :], rest)
        for k, (w_node, accepted) in enumerate(wanted)
    )


def _next_step(stages: tuple[StageReadiness, ...], jobs: list[JobRecord]) -> NextStep:
    """Choose the next step: a job to retry, a running job, a stale stage, a stage not done."""
    section_of = {s.key: s.section for s in stages}
    retry = _jobs_to_retry(jobs)
    if retry:
        job = _job_status(retry[0])
        return NextStep(
            job.stage,
            section_of.get(job.stage or ""),
            f"retry the {job.state} {job.command} job {job.job_id[:8]} "
            f"({job.n_completed} of {job.n_parts} parts are complete)",
        )
    running = [j for j in jobs if j.state == "running"]
    if running:  # never send the user to start what a job is doing now
        job = _job_status(running[0])
        return NextStep(
            job.stage,
            section_of.get(job.stage or ""),
            f"wait for the running {job.command} job {job.job_id[:8]}",
        )
    # Never the analysis sets or the results: a project can be complete with none, and a stale
    # one is in the list of stale records.
    left_out = {s.key for s in stages if s.state is StageState.NOT_AVAILABLE}
    left_out |= {"analysis_sets", "results"}
    open_stages = [s for s in stages if s.key not in left_out and not s.state.done]
    stale = [s for s in open_stages if s.state is StageState.STALE]
    order = [s.key for s in stages]
    by_key = dict(zip(order, stages, strict=True))
    curation, corrections = by_key.get("curation"), by_key.get("corrections")
    if curation is not None and curation.state.done and corrections in open_stages:
        # A fit's input hash folds the effective α and γ, so a refit made before the
        # corrections apply goes stale again once they do (#933). Until the corrections
        # are done, only a stale stage up to them comes before them.
        last = order.index("corrections")
        stale = [s for s in stale if order.index(s.key) <= last]
    for stage in stale or open_stages:
        return NextStep(stage.key, stage.section, stage.action)
    return NextStep(None, None, "nothing: every stage that a project needs is ready")


def read_project_readiness(path: str | PathLike[str]) -> ProjectReadiness:
    """Return the readiness of each stage of the project at ``path`` (a read, no lock).

    Raises [`ProjectReadinessError`][] when the project cannot be read: the reasons of
    [`read_project_summary`][tether.project.summary.read_project_summary], or a job, mark,
    correction or deposit table that cannot be read.
    """
    from tether.project import (  # noqa: PLC0415
        correction_states,
        correction_versions,
        jobs,
    )
    from tether.project import dependency_graph as graph  # noqa: PLC0415
    from tether.project import deposits as deposit_records  # noqa: PLC0415
    from tether.project.analysis_sets import (  # noqa: PLC0415
        count_analysis_sets,
        latest_version_changes,
    )
    from tether.project.generation_reconcile import reconciliation_counts  # noqa: PLC0415
    from tether.project.snapshots import result_instances  # noqa: PLC0415
    from tether.project.summary import read_project_summary  # noqa: PLC0415

    given = os.fspath(path)
    try:
        summary = read_project_summary(path, check_stale=True)
    except ProjectSummaryError as exc:
        raise ProjectReadinessError(str(exc)) from exc
    store = Path(path)
    try:
        analysis_only, n_mapped, n_low, imported = _store_facts(store)
        # A project with a model reads the stage from its models, so it skips this comparison.
        candidates = {} if summary.idealizations else _candidate_reasons(store)
        correction = correction_states.read_correction_state(store)
        finished = any(
            t.event is correction_states.CorrectionEvent.FINISH_INITIAL_CURATION
            for t in correction_states.read_correction_transitions(store)
        )
        rule, open_movies = _undecided_rule(store, finished)
        stored_jobs = jobs.read_jobs(store)
        job_records = tuple(_job_status(j) for j in stored_jobs)
        recorded = jobs.read_recorded_inputs(store)
        every_mark = jobs.read_stale_marks(store)
        marks = _outstanding(every_mark, recorded)
        set_counts = count_analysis_sets(store)
        set_changes = latest_version_changes(store)
        results = result_instances(store)
        outdated, not_checked = _check_results(store, summary)
        changed = _compared(store, recorded)
        reconciliation = reconciliation_counts(store)
        listing, applied = correction_versions._versions_and_applied(store)
        deposits = deposit_records.read_deposits(store)
    except (OSError, KeyError, TypeError, ValueError) as exc:
        raise ProjectReadinessError(f"{store}: could not be read ({exc})") from exc

    stale: list[StaleItem] = []
    events = {e.number: e.event for e in graph.EDGES}
    for mark in marks:
        stale.append(
            StaleItem(
                _NODE_STAGE.get(mark.node, mark.node),
                f"{_node_name(graph, mark.node)} {mark.instance}",
                f"{events.get(mark.edge, mark.event)} "
                f"({_node_name(graph, mark.edited_node)} {mark.edited_instance} changed)",
            )
        )
    marked = {(m.node, m.instance) for m in marks}
    marked_results = {m.instance for m in every_mark if m.node == "result_snapshot"}
    for r, _ in changed:
        if (r.node, r.instance) in marked:  # the mark already names this record
            continue
        marked.add((r.node, r.instance))
        edge = next(
            e for e in graph.EDGES if e.upstream == r.upstream_node and e.downstream == r.node
        )
        stale.append(
            StaleItem(
                _NODE_STAGE.get(r.node, r.node),
                f"{_node_name(graph, r.node)} {r.instance}",
                f"{edge.event} ({_node_name(graph, r.upstream_node)} {r.upstream_instance} "
                "changed since the generation was made)",
            )
        )
    # An edit marks the records of its own project only, and a set can have other projects.
    stale.extend(
        StaleItem(
            "analysis_sets", f"{_node_name(graph, _SET_VERSION)} {instance}", "; ".join(changes)
        )
        for instance, changes in set_changes.items()
        if (_SET_VERSION, instance) not in marked
    )
    for model in summary.idealizations:
        if model.stale:
            stale.append(
                StaleItem(
                    "fits",
                    f"fit {model.name}",
                    f"{model.stale} of {model.n_molecules} molecules changed since the fit "
                    "(their traces, window or correction factors)",
                )
            )
    if candidates and all(candidates.values()):
        node = _node_name(graph, "fit")
        stale.extend(
            StaleItem("fits", f"{node} {instance}", "; ".join(why))
            for instance, why in candidates.items()
            if ("fit", instance) not in marked
        )
    stale.extend(
        StaleItem("results", f"{_node_name(graph, 'result_snapshot')} {instance}", "; ".join(why))
        for instance, why in outdated.items()
        if instance not in marked_results
    )
    if correction.state is correction_states.CorrectionState.CALIBRATION_STALE:
        stale.append(
            StaleItem("corrections", "correction state", "the calibration evidence changed")
        )

    computed = _prepare_stages(summary, analysis_only, n_mapped, n_low)
    computed["curation"] = _curation_stage(summary, finished, rule, open_movies)
    computed["corrections"] = _corrections_stage(correction)
    computed["fits"] = _fits_stage(summary, imported, candidates)
    computed["results"] = _results_stage(results, marked_results | outdated.keys())
    stale_stages = {s.stage for s in stale}
    if candidates:  # the stage counts the stale ones itself, and one current one is enough
        stale_stages.discard("fits")
    if results:
        stale_stages.discard("results")
    computed["analysis_sets"] = _analysis_sets_stage(*set_counts, "analysis_sets" in stale_stages)
    running = {j.stage for j in job_records if j.state == "running"}
    stages: list[StageReadiness] = []
    for key, name, section, issue in STAGES:
        if issue is not None:
            stages.append(
                StageReadiness(key, name, section, StageState.NOT_AVAILABLE, f"#{issue}", "", issue)
            )
            continue
        state, detail, action = computed[key]
        if key in running:
            state = StageState.RUNNING
            job = next(j for j in job_records if j.stage == key and j.state == "running")
            action = f"wait for the running {job.command} job {job.job_id[:8]}"
        elif key in stale_stages and state is not StageState.NOT_NEEDED:
            state = StageState.STALE
            action = action or f"make the stale records of {name} again (listed under stale)"
        stages.append(StageReadiness(key, name, section, state, detail, action))
    stage_tuple = tuple(stages)
    return ProjectReadiness(
        path=given,
        stages=stage_tuple,
        correction_state=correction.state.value,
        stale=tuple(stale),
        jobs=job_records,
        next_step=_next_step(stage_tuple, stored_jobs),
        reconciliation=reconciliation,
        correction_versions=tuple(
            VersionStatus(number, actor.by, actor.name, at, number == applied)
            for number, actor, at in listing
        ),
        applied_correction_version=applied,
        deposits=deposits,
        not_checked=tuple(not_checked),
    )
