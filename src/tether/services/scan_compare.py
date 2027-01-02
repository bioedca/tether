# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""Compare the candidates of model scans, and select the active fit (#939, PRD §7.4).

[`compare_fits`][] lists the stored candidates, each with its score context, and ranks them only
inside one context ([`tether.analysis.score_context`][]). Candidates of two contexts stand side by
side with no rank between them, and [`rank`][] refuses to rank them.

[`select`][] makes one candidate the active fit of the version, or of one condition of it
([`tether.project.scan_active`][]). A selection is the approval step ``fit.select`` of ADR-0102:

* a person names the candidate, one that is not stale;
* a recipe names a policy. ``best-score`` takes the best score of one family, and ``model`` the
  fit of one family with a given number of states. With no policy the run stops;
* each selection has its evidence: the command writes the comparison to a JSON report, with its
  figures in a PNG beside it, and the approval records the checksum of both.

The commands are ``scan list`` ([`run_list`][]), ``scan report`` ([`run_report`][], the same
comparison with no selection) and ``scan select`` ([`select`][]) (#944).
"""

from __future__ import annotations

import dataclasses
import hashlib
import json
import math
import threading
from collections.abc import Sequence
from pathlib import Path
from typing import TYPE_CHECKING, Any, ClassVar

from tether.services.base import CommandFailed, Request, RequestRefused

if TYPE_CHECKING:  # pragma: no cover - typing only
    from tether.analysis.score_context import ScoreContext, ScoredFit
    from tether.project.core import Project
    from tether.project.scan import ScanCandidate
    from tether.project.scan_active import ActiveFit
    from tether.services.recipe import ApprovalGate, Policy

__all__ = [
    "REPORT_FORMAT",
    "ComparedFit",
    "FitListResult",
    "FitReportResult",
    "ListFitsRequest",
    "ReportFitsRequest",
    "SelectFitRequest",
    "SelectFitResult",
    "compare_fits",
    "fit_document",
    "rank",
    "run_list",
    "run_report",
    "score_context",
    "select",
    "select_held",
]

#: The ``format`` of the JSON report of a comparison.
REPORT_FORMAT = "tether-fit-comparison"
_REPORT_VERSION = 1
#: Held from the check of a report's name until the report is there, by one thread at a time.
_REPORT_LOCK = threading.Lock()


@dataclasses.dataclass(frozen=True)
class ComparedFit:
    """One candidate in a comparison.

    ``rank`` and ``delta`` are its place in its context and the difference from the best score
    there. Both are ``None`` for a fit that is never ranked, and ``unranked`` says why.
    ``parity`` is the mark ``no parity evidence`` or ``None``. ``stale`` holds the reasons that
    the candidate is stale, and a stale one cannot be selected. ``active`` says that it is the
    active fit of its version and condition.
    """

    candidate: ScanCandidate
    context: ScoreContext
    rank: int | None
    delta: float | None
    unranked: str | None
    parity: str | None
    stale: tuple[str, ...]
    active: bool

    @property
    def name(self) -> str:
        """The name of the candidate."""
        return self.candidate.name

    @property
    def score(self) -> float | None:
        """The score, which is shown for every fit that has one, also for one with no rank."""
        return self.candidate.score

    @property
    def nstates(self) -> int:
        """The state count that the scan asked for."""
        return self.candidate.facts.nstates


@dataclasses.dataclass(frozen=True, kw_only=True)
class SelectFitRequest(Request):
    """Select the active fit of a version of ``analysis_set``.

    ``analysis_set`` is the id or the name of the set, and ``version`` its version (``None`` is
    the latest one, and an earlier one is refused). ``condition`` names one condition that was
    fitted separately, by its label, its key, its id or its group; ``""`` is the shared model of
    the whole version. ``candidate`` is the name of the fit that a person selects, and ``by`` the
    name of that person. In a recipe both stay ``None``, and the policy selects. ``report`` is the
    JSON file for the evidence. A report that is there already is never replaced: the new one gets
    the next free name, such as ``fits-2.json``. A run that stops again with the same comparison
    uses the report that is there. Any other file there is refused.
    """

    COMMAND: ClassVar[str] = "scan select"
    VERSION: ClassVar[int] = 1
    PATH_FIELDS: ClassVar[tuple[str, ...]] = ("project", "report")
    PROJECT_FIELD: ClassVar[str | None] = "project"

    project: str
    analysis_set: str
    report: str
    version: int | None = None
    condition: str = ""
    candidate: str | None = None
    by: str | None = None


@dataclasses.dataclass(frozen=True, kw_only=True)
class ListFitsRequest(Request):
    """List the scan candidates of every version of ``analysis_set``, or of each set."""

    COMMAND: ClassVar[str] = "scan list"
    PATH_FIELDS: ClassVar[tuple[str, ...]] = ("project",)
    PROJECT_FIELD: ClassVar[str | None] = "project"

    project: str
    analysis_set: str | None = None

    def writes_project(self) -> bool:
        """Return ``False``: the command only reads the project."""
        return False


@dataclasses.dataclass(frozen=True, kw_only=True)
class ReportFitsRequest(ListFitsRequest):
    """Write the comparison of the fits that a person can select from, and select none.

    The report is the JSON file ``report`` and a PNG beside it with the same name. The PNG has
    the scores against the state count, and the histogram of each fit with its states.

    The fields are those of [`SelectFitRequest`][]. When the same comparison is at ``report``
    already, that file stays and no new one is written.
    """

    COMMAND: ClassVar[str] = "scan report"
    PATH_FIELDS: ClassVar[tuple[str, ...]] = ("project", "report")

    analysis_set: str
    report: str
    version: int | None = None
    condition: str = ""


@dataclasses.dataclass(frozen=True)
class FitListResult:
    """The candidates, in the order they were made, and the name of each set by its id."""

    project: Path
    fits: tuple[ComparedFit, ...]
    set_names: dict[str, str]


@dataclasses.dataclass(frozen=True)
class FitReportResult:
    """The compared fits and the report that holds them."""

    project: Path
    fits: tuple[ComparedFit, ...]
    report: Path


@dataclasses.dataclass(frozen=True)
class SelectFitResult:
    """The active fit after the command. ``selected`` is ``False`` when a recipe run found it.

    ``report`` is the evidence that the command wrote, or ``None`` when it selected nothing.
    """

    project: Path
    active: ActiveFit
    fits: tuple[ComparedFit, ...]
    selected: bool = True
    report: Path | None = None


def score_context(candidate: ScanCandidate) -> ScoreContext:
    """Return the score context of a stored candidate."""
    from tether.analysis.score_context import ScoreContext
    from tether.project.scan_active import selection_subject

    settings = candidate.facts.settings
    clip = (float(settings["clip_min"]), float(settings["clip_max"]))
    data = hashlib.sha256()
    for row in sorted(candidate.molecules):  # the project, the molecule and the checksum of it
        data.update("\t".join((*row, "\n")).encode())
    return ScoreContext(
        family=candidate.facts.family,
        score_type=candidate.score_type,
        version=selection_subject(candidate.set_id, candidate.version),
        part=candidate.part.key,
        part_label=candidate.part.label,
        clip=clip if settings["clip"] else None,
        data=data.hexdigest(),
    )


def _scored(candidate: ScanCandidate) -> ScoredFit:
    from tether.analysis.score_context import ScoredFit

    facts = candidate.facts
    return ScoredFit(candidate.name, facts.nstates, candidate.score, score_context(candidate))


def compare_fits(
    path: str | Path, scan_ids: Sequence[str] | None = None
) -> tuple[ComparedFit, ...]:
    """List the candidates of the scans ``scan_ids``, or of every scan, with their contexts.

    A read.

    Parameters
    ----------
    path : str or Path
        The project file.
    scan_ids : sequence of str, optional
        The scans to list. ``None``, the default, lists every scan.

    Returns
    -------
    tuple of ComparedFit
        The candidates, in the order they were made. The rank of each one is among all the
        stored candidates of its context, also those of another scan.
    """
    from tether.analysis.capabilities import parity_mark
    from tether.analysis.score_context import rank_fits, unranked_reason
    from tether.project.scan import read_scan_candidates, stale_reasons
    from tether.project.scan_active import read_active_fits

    candidates = read_scan_candidates(path)
    contexts: dict[ScoreContext, list[ScoredFit]] = {}
    for candidate in candidates:
        fit = _scored(candidate)
        if unranked_reason(fit) is None:
            contexts.setdefault(fit.context, []).append(fit)
    ranked = {r.fit.name: r for fits in contexts.values() for r in rank_fits(fits)}
    chosen = [c for c in candidates if scan_ids is None or c.facts.scan_id in scan_ids]
    stale = stale_reasons(path, chosen)
    active = {fit.candidate for fit in read_active_fits(path).values()}
    return tuple(
        ComparedFit(
            candidate=c,
            context=score_context(c),
            rank=ranked[c.name].rank if c.name in ranked else None,
            delta=ranked[c.name].delta if c.name in ranked else None,
            unranked=unranked_reason(_scored(c)),
            parity=parity_mark(c.facts.family),
            stale=stale[c.name],
            active=c.name in active,
        )
        for c in chosen
    )


def rank(path: str | Path, names: Sequence[str]) -> tuple[str, ...]:
    """Rank the candidates ``names`` against each other, the best first (a read).

    Raises [`RequestRefused`][tether.services.base.RequestRefused] when two of them have
    different contexts, with what differs, or when one of them is never ranked.
    """
    from tether.analysis.score_context import rank_fits
    from tether.project.scan import read_scan_candidates

    found = {c.name: c for c in read_scan_candidates(path)}
    missing = [name for name in names if name not in found]
    if missing:
        raise RequestRefused(f"no scan candidate {', '.join(missing)} in {Path(path).name}")
    try:
        return tuple(r.fit.name for r in rank_fits([_scored(found[name]) for name in names]))
    except ValueError as exc:
        raise RequestRefused(str(exc)) from exc


def run_list(request: ListFitsRequest) -> FitListResult:
    """List the candidates, each with its place in its score context (a read).

    Raises [`RequestRefused`][tether.services.base.RequestRefused] when the project cannot be
    opened or has no such set.
    """
    from tether.project.analysis_sets import read_analysis_sets
    from tether.services.analysis_sets import find_set
    from tether.services.scan import _open

    path = _open(request.project).path
    try:
        only = None
        if request.analysis_set is not None:
            only = find_set(path, request.analysis_set).set_id
        names = {i: s.definition.name for i, s in read_analysis_sets(path).items()}
        fits = tuple(f for f in compare_fits(path) if only in (None, f.candidate.set_id))
    except (OSError, ValueError, KeyError) as exc:
        raise CommandFailed(f"cannot read the scan candidates of {path.name}: {exc}") from exc
    return FitListResult(path, fits, names)


def run_report(request: ReportFitsRequest) -> FitReportResult:
    """Write the report of the fits of a version, or of one condition of it; select none.

    The errors are those of [`select`][], without the ones of the lock and the selection.
    """
    from tether.services.scan import _open

    path = _open(request.project).path
    fits = _candidates_of(request, path)[3]
    return FitReportResult(path, fits, _write_report(request, path, fits, "").path)


# --- the selection ------------------------------------------------------------------------------


def _candidates_of(
    request: SelectFitRequest | ReportFitsRequest, path: Path
) -> tuple[str, int, str, tuple[ComparedFit, ...]]:
    """Return the set, the version, the key of the condition, and the fits to select from."""
    from tether.services.scan import _version

    # The data of the other conditions can be away: each candidate is checked on its own data.
    version = _version(request, path, check_data=False)
    fits = [
        f
        for f in compare_fits(path)
        if (f.candidate.set_id, f.candidate.version) == (version.set_id, version.version)
    ]
    where = f"version {version.version} of the analysis set {version.definition.name!r}"
    if not request.condition:
        key, wanted = "", "for its shared model"
    else:
        parts = {f.candidate.part.key: f.candidate.part for f in fits if f.candidate.part.key}
        keys = [k for k, part in parts.items() if part.answers_to(request.condition)]
        if len(keys) > 1:
            raise RequestRefused(
                f"{request.condition!r} names more than one condition; give one of: "
                f"{', '.join(keys)}"
            )
        wanted = f"for the condition {request.condition!r}"
        if not keys:
            raise RequestRefused(f"{where} has no scan candidate {wanted}")
        key = keys[0]
    chosen = tuple(f for f in fits if f.candidate.part.key == key)
    if not chosen:
        raise RequestRefused(f"{where} has no scan candidate {wanted}")
    return version.set_id, version.version, key, chosen


def _person(request: SelectFitRequest, fits: Sequence[ComparedFit]) -> tuple[str, str]:
    """Return the candidate and the name of the person, or refuse the request."""
    from tether.project.labels import default_labeler

    if request.candidate is None:
        raise RequestRefused("name the candidate that becomes the active fit")
    fit = next((f for f in fits if f.name == request.candidate), None)
    if fit is None:
        listed = ", ".join(f.name for f in fits)
        raise RequestRefused(
            f"{request.candidate!r} is not a candidate of this version and condition; "
            f"give one of: {listed}"
        )
    if fit.stale:
        raise RequestRefused(
            f"{fit.name} is stale, so it cannot be the active fit: {'; '.join(fit.stale)}"
        )
    actor = request.by if request.by is not None else default_labeler()
    if not actor.strip():
        raise RequestRefused("a selection needs the name of the person (by)")
    return fit.name, actor


def _by_policy(policy: Policy, fits: Sequence[ComparedFit]) -> tuple[str | None, str]:
    """Return the candidate that ``policy`` selects, or ``None`` and why it selects none."""
    from tether.analysis.capabilities import model_family
    from tether.analysis.score_context import rank_fits, require_one_context

    family = policy.values["family"]
    found = [f for f in fits if f.candidate.facts.family == family and not f.stale]
    if policy.rule == "model":
        nstates = policy.values["n_states"]
        found = [f for f in found if f.nstates == nstates]
        if len(found) == 1:
            return found[0].name, ""
        what = f"fit of the family {family!r} with {nstates} states"
    else:
        record, wanted = model_family(family), policy.values["score"].casefold()
        known = "" if record is None else record.score.casefold()
        found = [f for f in found if wanted in (known, f.context.score_type.casefold())]
        what = f"fit of the family {family!r} with the score {policy.values['score']!r}"
    if not found:
        return None, f"there is no current {what}"
    try:
        # Before the fits with no score go, or a second context could go with them unseen.
        require_one_context([_scored(f.candidate) for f in found])
        # A fit with no finite score takes no part, but a family that is never ranked refuses.
        usable = [f for f in found if f.rank is not None] or found
        return rank_fits([_scored(f.candidate) for f in usable])[0].fit.name, ""
    except ValueError as exc:
        return None, f"there is more than one {what}, and {exc}" if len(found) > 1 else str(exc)


def _finite(value: float | None) -> float | None:
    return value if value is not None and math.isfinite(value) else None


@dataclasses.dataclass(frozen=True)
class _Report:
    """A report that this command wrote, with its exact content."""

    path: Path
    content: bytes
    image: bytes

    def is_here(self) -> bool:
        try:
            return (
                self.path.read_bytes() == self.content
                and self.path.with_suffix(".png").read_bytes() == self.image
            )
        except OSError:
            return False

    def remove(self) -> None:
        """Remove both files of a report that is the evidence of nothing."""
        for path in (self.path, self.path.with_suffix(".png")):
            path.unlink(missing_ok=True)

    def require(self) -> None:
        """Refuse to store a selection whose evidence is not this report any more."""
        if not self.is_here():
            raise ValueError(f"{self.path.name} was changed during the selection")


def _comparison(text: bytes) -> dict[str, Any] | None:
    """Return the report in ``text`` without its date, or ``None`` when it is another file."""
    try:
        document = json.loads(text)
    except ValueError:
        return None
    if not isinstance(document, dict) or document.get("format") != REPORT_FORMAT:
        return None
    document.pop("created_utc", None)
    return document


def _place_of(report: Path, content: bytes) -> tuple[Path, bool]:
    """Return where ``content`` goes, and whether the same report is there already.

    A file that is there is never replaced, because it can be the evidence of an approval, also
    of one in another project. A stopped run that finds its own comparison there uses that file,
    so a run that stops again leaves no new one. A selection always has a report of its own.
    An image with the name of the report is never replaced either.
    """
    wanted = _comparison(content)
    stopped = wanted is not None and wanted["selected"] is None
    path, n = report, 1
    while path.exists() or path.with_suffix(".png").exists():
        if path.exists():
            try:
                earlier = _comparison(path.read_bytes())
            except OSError as exc:
                raise CommandFailed(f"cannot check the report {path}: {exc}") from exc
            if earlier is None and path == report:
                raise RequestRefused(f"{path.name} exists and is not a comparison of fits")
            if stopped and earlier == wanted and path.with_suffix(".png").exists():
                return path, True
        n += 1
        path = report.with_name(f"{report.stem}-{n}{report.suffix}")
    return path, False


def fit_document(fit: ComparedFit) -> dict[str, Any]:
    """Return one fit of a comparison, as the report and ``--json`` give it."""
    candidate = fit.candidate
    states = candidate.facts.states
    return {
        "name": fit.name,
        "family": fit.context.family,
        "model_type": candidate.model_type,
        "nstates": fit.nstates,
        "nstates_fit": candidate.nstates_fit,
        "score": fit.score,
        "score_type": fit.context.score_type,
        "clip": fit.context.clip,
        "data": fit.context.data,
        "rank": fit.rank,
        "delta_from_best": fit.delta,
        "unranked": fit.unranked,
        "parity": fit.parity,
        "stale": list(fit.stale),
        "means": [_finite(v) for v in states.means],
        "sds": [_finite(v) for v in states.sds],
        "sd_source": states.sd_source,
        "populations": [_finite(v) for v in states.populations],
        "n_molecules": states.n_molecules,
        "seed": candidate.facts.seed,
    }


def _write_new(path: Path, content: bytes) -> None:
    """Write a new file, and leave none when the write fails.

    A file that another process made in the meantime is refused, and it stays.
    """
    fh = path.open("xb")
    try:
        with fh:
            fh.write(content)
    except OSError:
        path.unlink(missing_ok=True)
        raise


def _write_report(
    request: SelectFitRequest | ReportFitsRequest,
    project: Path,
    fits: Sequence[ComparedFit],
    chosen: str,
) -> _Report:
    """Write the comparison that a selection is based on, and its figures in a PNG beside it.

    Neither file names a folder or a person. A report that cannot be written leaves neither file.
    """
    from tether.project.jobs import _app_version, _now
    from tether.services.scan_report import report_png

    asked = Path(request.report)
    if asked.suffix.lower() != ".json":
        raise RequestRefused(f"the report must be a .json file: {asked.name}")
    first = fits[0].candidate
    document = {
        "format": REPORT_FORMAT,
        "format_version": _REPORT_VERSION,
        "analysis_set": first.set_id,
        "version": first.version,
        "condition": first.part.key,
        "condition_label": first.part.label,
        "selected": chosen or None,
        "fits": [fit_document(f) for f in fits],
        "app_version": _app_version(),
        "created_utc": _now(),
    }
    content = (json.dumps(document, indent=2) + "\n").encode()
    with _REPORT_LOCK:
        path, there = _place_of(asked, content)
        picture = path.with_suffix(".png")
        try:
            if there:
                return _Report(path, path.read_bytes(), picture.read_bytes())
            image = report_png(project, fits, chosen)
            _write_new(path, content)
            try:
                _write_new(picture, image)
            except OSError:
                path.unlink(missing_ok=True)
                raise
        except OSError as exc:
            raise CommandFailed(f"cannot write the report {path}: {exc}") from exc
    return _Report(path, content, image)


def _gate_choice(
    request: SelectFitRequest,
    path: Path,
    fits: Sequence[ComparedFit],
    subject: str,
    gate: ApprovalGate,
) -> tuple[str, Policy]:
    """Return what the policy of the recipe step selects, or stop or fail as it says."""
    from tether.project.scan_active import FIT_SELECT
    from tether.services.recipe import ApprovalStop

    policy = gate.step.policy
    if policy is None or policy.step != FIT_SELECT:
        report = _write_report(request, path, fits, "").path
        why = "the recipe has no policy for it, and a person must select one of the fits"
        raise ApprovalStop(
            FIT_SELECT, subject, project=request.project, report=str(report), reason=why
        )
    name, why = _by_policy(policy, fits)
    if name is not None:
        return name, policy
    if policy.otherwise == "fail":
        raise CommandFailed(f"{why} ({FIT_SELECT} otherwise: fail)")
    report = _write_report(request, path, fits, "").path
    raise ApprovalStop(FIT_SELECT, subject, project=request.project, report=str(report), reason=why)


def select_held(
    request: SelectFitRequest, project: Project, *, approvals: ApprovalGate | None = None
) -> SelectFitResult:
    """Select the active fit on a ``project`` handle that holds the writer lock.

    ``approvals`` is the gate of a recipe run. There, an active fit that is current stays, a
    policy selects, and with no policy the run stops with the report for a person. An approval
    of ``fit.select`` that names no fit, as ``tether approve`` records it, selects nothing.
    The errors are those of [`select`][].
    """
    from tether.project.correction_states import _transition_lock

    if approvals is not None and (request.candidate is not None or request.by is not None):
        raise RequestRefused("a recipe selects a fit only with a fit.select policy, not by name")
    # From the look at the active fit to its row: another thread can hold the same writer lock,
    # and a policy must not replace the fit that a person selects there meanwhile.
    with _transition_lock(project.path):
        return _select(request, project, approvals)


def _select(
    request: SelectFitRequest, project: Project, approvals: ApprovalGate | None
) -> SelectFitResult:
    from tether.project.lock import LockError
    from tether.project.scan_active import (
        read_active_fits,
        select_active_fit,
        selection_subject,
    )

    set_id, version, part, fits = _candidates_of(request, project.path)
    recipe: dict[str, Any] = {}
    if approvals is None:
        name, actor = _person(request, fits)
    else:
        active = read_active_fits(project.path).get((set_id, version, part))
        if active is not None and any(f.active and not f.stale for f in fits):
            return SelectFitResult(project.path, active, fits, selected=False)
        subject = selection_subject(set_id, version, part)
        name, policy = _gate_choice(request, project.path, fits, subject, approvals)
        actor = policy.text
        recipe = {
            "recipe_sha256": approvals.recipe.sha256,
            "recipe_version": approvals.recipe.version,
        }
    report = _write_report(request, project.path, fits, name)
    try:
        active = select_active_fit(
            project,
            name,
            by="person" if approvals is None else "policy",
            actor=actor,
            report=report.path,
            write_guard=report.require,
            **recipe,
        )
    except (LockError, OSError, ValueError, KeyError) as exc:
        if report.is_here():  # it is the evidence of nothing
            report.remove()
        raise CommandFailed(f"the active fit was not stored: {exc}") from exc
    after = tuple(dataclasses.replace(f, active=f.name == name) for f in fits)
    return SelectFitResult(project.path, active, after, report=report.path)


def select(request: SelectFitRequest, *, approvals: Any = None) -> SelectFitResult:
    """Select the active fit of a version, or of one condition of it.

    Parameters
    ----------
    request : SelectFitRequest
        The set, the version, the condition, the candidate and the report.
    approvals : ApprovalGate, optional
        The gate of a recipe run. ``None``, the default, is the selection of a person.

    Returns
    -------
    SelectFitResult
        The active fit, the compared fits and the report.

    Raises
    ------
    tether.services.base.RequestRefused
        The set has no usable version, the condition or the candidate is not there, the
        candidate is stale, or the report names a file that is not a comparison of fits.
        Nothing is written.
    tether.services.recipe.ApprovalStop
        A recipe run needs a person.
    tether.services.base.CommandFailed
        A policy with ``otherwise: fail`` selects nothing, or the lock or a write fails. A lock
        that this process holds already is refused too: a caller with a locked handle uses
        [`select_held`][].
    """
    from tether.services.scan import _open, _writer_lock

    project = _open(request.project)
    with _writer_lock(project):
        return select_held(request, project, approvals=approvals)
