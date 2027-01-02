# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""The ``scan run`` and ``scan retry`` service commands: a model scan (#937, ADR-0181).

[`ScanRequest`][] fits a frozen version of an analysis set with several model families and
several state counts, as one shared model or for each condition separately. Each fit is one
stored job (ADR-0126) and each finished fit is one stored candidate
([`tether.project.scan`][]), so a fit that fails, and a cancel, lose no other fit.
[`ScanRetryRequest`][] runs again the fits that have no candidate, alone or all of them.

A scan selects no active fit: [`tether.services.scan_compare`][] does. Before any write the
command checks that the sidecar can start, as ``tether idealize`` does. The core is imported
when the command runs (ADR-0100).
"""

from __future__ import annotations

import dataclasses
import math
import secrets
import time
from collections.abc import Callable, Iterator, Sequence
from contextlib import contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import TYPE_CHECKING, Any, ClassVar
from uuid import uuid4

from tether.services.base import CommandFailed, Request, RequestRefused, request_from_mapping
from tether.services.idealize import SidecarUnavailable

if TYPE_CHECKING:  # pragma: no cover - typing only
    from tether.idealize.supervisor import ProbeResult, SidecarSupervision
    from tether.project.analysis_sets import AnalysisSetVersion
    from tether.project.core import Project
    from tether.project.jobs import CancelToken, JobRecord
    from tether.project.scan import ScanPart
    from tether.services.scan_compare import SelectFitRequest

__all__ = [
    "FAMILIES",
    "SCOPES",
    "TABLE_COLUMNS",
    "ScanFit",
    "ScanFitRequest",
    "ScanRequest",
    "ScanResult",
    "ScanRetryRequest",
    "ScanRow",
    "retry",
    "retry_held",
    "run",
    "run_held",
    "scan_requests",
    "scan_table",
    "unfinished_fits",
]

#: The families a scan offers, the default first (the keys of
#: [`SCAN_FAMILIES`][tether.idealize.scan.SCAN_FAMILIES]; a test keeps them equal). Written
#: here so that the command line can list them without the HDF5 stack (ADR-0018).
FAMILIES: tuple[str, ...] = (
    "vbconhmm",
    "ebhmm",
    "vbgmm",
    "kmeans_vbhmm",
    "vbfret",
    "kmeans",
    "mlgmm",
    "kmeans_mlhmm",
    "threshold_vbhmm",
    "threshold_vbconhmm",
    "mlhmm",
)

#: One shared model of the whole version (the default), or one fit for each condition.
SCOPES: tuple[str, ...] = ("version", "condition")

#: The columns of the table that the maintainer's script ``tmaven_state_scan.py`` writes.
#: ``model_id`` is the name of the candidate.
TABLE_COLUMNS: tuple[str, ...] = (
    "model",
    "tmaven_type",
    "nstates",
    "nstates_fit",
    "score",
    "score_type",
    "delta_from_best",
    "best",
    "means",
    "sds",
    "populations",
    "sd_source",
    "n_molecules",
    "n_frames",
    "iterations",
    "seconds",
    "model_id",
)

_FAILED = "fit failed (see the job)"


@dataclasses.dataclass(frozen=True, kw_only=True)
class ScanRequest(Request):
    """Fit a frozen version of an analysis set with each of ``families`` and ``nstates``.

    ``analysis_set`` is the id or the name of the set, and ``version`` its version (``None``
    is the latest one, and an earlier one is refused). With ``scope="condition"`` each
    condition is fitted separately: those in ``conditions``, each a condition id, the name of
    a condition group or a label, or every one when it is empty. ``settings`` holds
    ``name=value`` texts ([`scan_settings`][tether.idealize.scan.scan_settings] lists the
    names and the defaults). ``seed=None`` draws a seed, and every candidate stores it.
    """

    COMMAND: ClassVar[str] = "scan run"
    VERSION: ClassVar[int] = 1
    PATH_FIELDS: ClassVar[tuple[str, ...]] = ("project", "sidecar_python")
    PROJECT_FIELD: ClassVar[str | None] = "project"

    project: str
    analysis_set: str
    version: int | None = None
    scope: str = "version"
    conditions: tuple[str, ...] = ()
    families: tuple[str, ...] = ("vbconhmm",)
    nstates: tuple[int, ...] = (1, 2, 3, 4)
    settings: tuple[str, ...] = ()
    seed: int | None = None
    max_restarts: int | None = None
    sidecar_timeout: float | None = None
    sidecar_python: str | None = None


@dataclasses.dataclass(frozen=True, kw_only=True)
class ScanFitRequest(Request):
    """One fit of a scan, as its job stores it. It is not a command of its own.

    ``condition`` is the [`key`][tether.project.scan.ScanPart] of the condition, or ``""`` for
    the whole version. ``settings`` holds every setting that acts on the family.
    """

    COMMAND: ClassVar[str] = "scan fit"
    VERSION: ClassVar[int] = 1

    scan_id: str
    name: str
    analysis_set: str
    version: int
    condition: str
    condition_label: str
    family: str
    nstates: int
    settings: tuple[str, ...]
    seed: int


@dataclasses.dataclass(frozen=True, kw_only=True)
class ScanRetryRequest(Request):
    """Run the fits of scans that have no candidate again, each from its stored request.

    ``jobs`` names them by job id, or by the first characters of one. Empty takes every scan
    fit that failed, was cancelled or interrupted, or did not start.
    """

    COMMAND: ClassVar[str] = "scan retry"
    VERSION: ClassVar[int] = 1
    PATH_FIELDS: ClassVar[tuple[str, ...]] = ("project", "sidecar_python")
    PROJECT_FIELD: ClassVar[str | None] = "project"

    project: str
    jobs: tuple[str, ...] = ()
    max_restarts: int | None = None
    sidecar_timeout: float | None = None
    sidecar_python: str | None = None


@dataclasses.dataclass(frozen=True)
class ScanFit:
    """One fit: its job, and the state of the job (``done`` when the candidate is stored)."""

    job_id: str
    request: ScanFitRequest
    state: str
    error: str = ""


@dataclasses.dataclass(frozen=True)
class ScanRow:
    """One row of the table of a scan: the condition, and the columns of the script.

    ``values`` has each of [`TABLE_COLUMNS`][]; one that a fit does not have is ``None``. The
    difference from the best score is only between fits of one scan, condition and family that
    read the same data. A family whose capability record has no score (K-means), or only a
    log-likelihood, has none.
    """

    scan_id: str
    condition: str
    values: dict[str, Any]

    @property
    def parity(self) -> str | None:
        """The mark ``no parity evidence`` of a family with no parity check, else ``None``."""
        from tether.analysis.capabilities import parity_mark

        return parity_mark(self.values["model"])


@dataclasses.dataclass(frozen=True)
class ScanResult:
    """The outcome of ``scan run`` or ``scan retry``."""

    project: Path
    fits: tuple[ScanFit, ...]
    rows: tuple[ScanRow, ...]
    #: Each condition that got no job, with the reason.
    skipped: tuple[tuple[str, str], ...] = ()

    @property
    def failed(self) -> tuple[ScanFit, ...]:
        """The fits with no candidate."""
        return tuple(fit for fit in self.fits if fit.state != "done")

    def problem(self) -> str:
        """Return which fits were not stored, or ``""`` when every fit was."""
        if not self.failed:
            return ""
        names = ", ".join(fit.request.name for fit in self.failed)
        return f"{len(self.failed)} of {len(self.fits)} fits were not stored: {names}"


#: The sidecar runner of the fits; ``None`` is ``run_vbfret``. A private test seam.
_runner: Any = None


def _probe(supervision: SidecarSupervision) -> ProbeResult:
    """Run the startup liveness probe (a module attribute, so a test can replace it)."""
    from tether.idealize.supervisor import probe_sidecar

    return probe_sidecar(supervision.sidecar_python, timeout=supervision.probe_timeout)


def _supervision(request: ScanRequest | ScanRetryRequest) -> SidecarSupervision:
    from tether.idealize.supervisor import SidecarSupervision

    given = {
        "max_restarts": request.max_restarts,
        "timeout": request.sidecar_timeout,
        "sidecar_python": request.sidecar_python,
    }
    try:
        return SidecarSupervision(**{k: v for k, v in given.items() if v is not None})
    except ValueError as exc:
        raise RequestRefused(str(exc)) from exc


def _require_sidecar(supervision: SidecarSupervision) -> None:
    probe = _probe(supervision)
    if not probe.available:
        raise SidecarUnavailable(f"the sidecar is not available: {probe.detail}")


# --- the plan of a scan -------------------------------------------------------------------------


def _changes(request: ScanRequest) -> dict[str, Any]:
    """Check what needs no project; return the settings the request changes."""
    from tether.idealize.scan import parse_scan_settings

    if request.scope not in SCOPES:
        raise RequestRefused(f"scope must be one of {', '.join(SCOPES)}, got {request.scope!r}")
    if request.conditions and request.scope != "condition":
        raise RequestRefused("conditions are given, but the scope is the whole version")
    unknown = [f for f in request.families if f not in FAMILIES]
    if unknown or not request.families:
        raise RequestRefused(
            f"a family must be one of {', '.join(FAMILIES)}, got {', '.join(unknown) or 'none'}"
        )
    if not request.nstates or min(request.nstates) < 1:
        raise RequestRefused("give one or more state counts, each 1 or more")
    for what, given in (("family", request.families), ("state count", request.nstates)):
        if len(set(given)) != len(given):
            raise RequestRefused(f"a {what} is given twice")
    if request.seed is not None and not 0 <= request.seed < 2**32:
        raise RequestRefused(f"seed must be from 0 to {2**32 - 1}, got {request.seed}")
    try:
        return parse_scan_settings(request.settings, request.families)
    except ValueError as exc:
        raise RequestRefused(str(exc)) from exc


def _version(
    request: ScanRequest | SelectFitRequest, path: Path, *, check_data: bool = True
) -> AnalysisSetVersion:
    from tether.project.scan import scan_version
    from tether.services.analysis_sets import find_set

    set_id = find_set(path, request.analysis_set).set_id
    try:
        return scan_version(path, set_id, request.version, check_data=check_data)
    except (ValueError, KeyError, OSError) as exc:
        raise RequestRefused(str(exc)) from exc


def _parts(
    request: ScanRequest, version: AnalysisSetVersion
) -> tuple[list[ScanPart], list[tuple[str, str]]]:
    """Return what each fit takes, and each condition that is skipped with the reason."""
    from tether.project.scan import group_of_condition, scan_parts

    every = scan_parts(version, each_condition=request.scope == "condition")
    if request.scope == "version":
        return list(every), []
    empty = "no molecule of this version has this condition"
    held = {p.group for p in every}
    skipped = [(g, empty) for g in version.definition.groups if g not in held]
    chosen = list(every)
    if request.conditions:
        chosen, skipped = [], []
        for text in dict.fromkeys(request.conditions):
            found = [p for p in every if p.answers_to(text)]
            if len(found) > 1:
                keys = ", ".join(p.key for p in found)
                raise RequestRefused(f"{text!r} names more than one condition; give one of: {keys}")
            group = "" if found else group_of_condition(version, text)
            if group:
                raise RequestRefused(
                    f"the condition {text!r} is in the condition group {group!r} of this version, "
                    f"which is fitted as one condition: give {group!r}"
                )
            if not found:
                skipped.append((text, empty))
            elif found[0] not in chosen:
                chosen.append(found[0])
    else:
        none = sum(not m.group and not m.condition_id for m in version.molecules)
        if none:
            skipped.append(("(no condition)", f"{none} molecule(s) have no condition"))
    if not chosen:
        listed = ", ".join(repr(name) for name, _ in skipped)
        raise RequestRefused(f"no condition to fit; {empty}: {listed}")
    return chosen, skipped


def _taken_names(path: Path) -> set[str]:
    """Return each name that a model, a candidate or a job of a scan has."""
    from tether.project.idealize import list_idealizations
    from tether.project.jobs import read_jobs
    from tether.project.scan import read_scan_candidates

    names = {*list_idealizations(path), *(c.name for c in read_scan_candidates(path))}
    return names.union(*(j.parts for j in read_jobs(path) if j.command == ScanFitRequest.COMMAND))


def _submit(
    request: ScanRequest, project: Project, version: AnalysisSetVersion, parts: list[ScanPart]
) -> list[JobRecord]:
    from tether.idealize.scan import scan_settings
    from tether.project.jobs import submit_job
    from tether.project.scan import candidate_name

    changes = _changes(request)
    taken = _taken_names(project.path)
    scan_id = uuid4().hex
    seed = secrets.randbelow(2**32) if request.seed is None else request.seed
    submitted = []
    for part in parts:
        for family in request.families:
            settings = tuple(f"{k}={v}" for k, v in scan_settings(family, changes).items())
            for k in request.nstates:
                name = candidate_name(part.label, family, k, taken)
                taken.add(name)
                fit = ScanFitRequest(
                    scan_id=scan_id,
                    name=name,
                    analysis_set=version.set_id,
                    version=version.version,
                    condition=part.key,
                    condition_label=part.label,
                    family=family,
                    nstates=k,
                    settings=settings,
                    seed=seed,
                )
                recorded = {("analysis_set_version", version.instance): version.identity}
                submitted.append(submit_job(project, fit, [name], inputs=recorded))
    return submitted


# --- the fits -----------------------------------------------------------------------------------


def _fit_request(job: JobRecord) -> ScanFitRequest:
    import json

    return request_from_mapping(json.loads(job.request), ScanFitRequest)


def _fit(
    project: Project, job: JobRecord, supervision: SidecarSupervision, cancel: CancelToken
) -> None:
    """Fit and store the candidate of ``job``; do nothing when it is stored already."""
    from tether.idealize import write_smd
    from tether.idealize.driver import run_vbfret
    from tether.idealize.scan import parse_scan_settings, state_table, tmaven_prefs
    from tether.idealize.supervisor import supervise_idealize
    from tether.project import scan

    fit = _fit_request(job)
    if any(c.facts.job_id == job.job_id for c in scan.read_scan_candidates(project.path)):
        return
    version = scan.scan_version(project.path, fit.analysis_set, fit.version)
    parts = scan.scan_parts(version, each_condition=bool(fit.condition))
    part = next((p for p in parts if p.key == fit.condition), None)
    if part is None:
        raise ValueError(f"the version has no condition {fit.condition_label!r}")
    data = scan.read_fit_input(version, part.molecules)
    settings = parse_scan_settings(fit.settings, [fit.family])
    with TemporaryDirectory(prefix="tether-scan-") as folder:
        smd = write_smd(
            Path(folder) / "scan-in.hdf5",
            data.raw,
            source_names=[fit.name],
            pre_list=data.windows[:, 0],
            post_list=data.windows[:, 1],
        )
        started = time.perf_counter()
        result = supervise_idealize(
            _runner if _runner is not None else run_vbfret,
            smd,
            supervision=supervision,
            model_type=fit.family,
            nstates=fit.nstates,
            seed=fit.seed,
            prefs=tmaven_prefs(settings),
            sidecar_python=supervision.sidecar_python,
            timeout=supervision.timeout,
        )
        wall = time.perf_counter() - started
    cancel.raise_if_cancelled()
    clip = (float(settings["clip_min"]), float(settings["clip_max"])) if settings["clip"] else None
    scan.write_scan_candidate(
        project,
        fit.name,
        version=version,
        part=part,
        data=data,
        result=result,
        facts=scan.ScanFitFacts(
            scan_id=fit.scan_id,
            job_id=job.job_id,
            family=fit.family,
            nstates=fit.nstates,
            seed=fit.seed,
            settings=settings,
            iterations=result.status.get("iterations"),
            seconds=float(result.status.get("seconds", wall)),
            states=state_table(result.model, data.raw, data.windows, clip=clip),
        ),
    )


def _drive(
    project: Project,
    stored: Sequence[JobRecord],
    supervision: SidecarSupervision,
    cancel: CancelToken | None,
    on_fit: Callable[[int, int], None] | None,
    on_change: Callable[[ScanFit], None] | None = None,
) -> list[ScanFit]:
    """Run each job, one after another; a failed one does not stop the next one."""
    from tether.project import jobs
    from tether.project.lock import LockError

    token = _job_token(cancel)
    tell = on_change if on_change is not None else lambda _fit: None
    fits = []
    for job in stored:
        tell(ScanFit(job.job_id, _fit_request(job), jobs.JobState.QUEUED.value))
    for n, job in enumerate(stored):
        if on_fit is not None:
            on_fit(n, len(stored))
        queued = job.stored_state is jobs.JobState.QUEUED
        start = jobs.run_job if queued else jobs.retry_job

        def work(_part: str, stop: CancelToken, job: JobRecord = job) -> None:
            _fit(project, job, supervision, stop)

        if not token.cancelled:
            tell(ScanFit(job.job_id, _fit_request(job), jobs.JobState.RUNNING.value))
        try:
            done = start(project, job.job_id, work, cancel=token)
        except (LockError, OSError, jobs.JobError) as exc:
            # No later fit could be stored, so the other jobs stay as they are.
            raise CommandFailed(f"the scan stopped: {exc}") from exc
        fits.append(ScanFit(done.job_id, _fit_request(done), done.state.value, done.error))
        tell(fits[-1])
    return fits


def _job_token(cancel: Any) -> CancelToken:
    """Return ``cancel`` as the token of a job, which stops with the error of a job.

    The token of a window task raises an error of its own, and the job would read that as a
    failed fit.
    """
    from tether.project import jobs

    if cancel is None or isinstance(cancel, jobs.CancelToken):
        return cancel or jobs.CancelToken()

    class _Token(jobs.CancelToken):
        @property
        def cancelled(self) -> bool:
            return bool(cancel.cancelled)

        def raise_if_cancelled(self) -> None:
            if self.cancelled:
                raise jobs.JobCancelled

    return _Token()


def _open(path: str) -> Project:
    from tether.project.core import Project

    try:
        project = Project.open(path)
        project.list_idealizations()
    except (OSError, ValueError) as exc:
        raise RequestRefused(f"cannot open {path}: {exc}") from exc
    return project


@contextmanager
def _writer_lock(project: Project) -> Iterator[None]:
    """Hold the writer lock of ``project`` for a short write.

    Not ``acquire_lock``: it takes the lock over from another handle of this process, and the
    release would then leave that handle with no lock.
    """
    from tether.project import lock

    me = lock.local_identity()
    try:
        project._held_lock = lock.acquire(project.path, identity=me, allow_existing_owner=False)
    except (lock.LockError, OSError) as exc:
        raise CommandFailed(f"cannot take the lock of {project.path}: {exc}") from exc
    try:
        yield
    finally:
        project.release_lock()


def _locked(project: Project, held: Callable[[], ScanResult]) -> ScanResult:
    from tether.project.lock import LockError

    try:
        project.acquire_lock()
    except (LockError, OSError) as exc:
        raise CommandFailed(f"cannot take the lock of {project.path}: {exc}") from exc
    try:
        return held()
    finally:
        project.release_lock()


def run_held(
    request: ScanRequest,
    project: Project,
    *,
    cancel: CancelToken | None = None,
    on_fit: Callable[[int, int], None] | None = None,
    on_change: Callable[[ScanFit], None] | None = None,
) -> ScanResult:
    """Run a scan on a ``project`` handle that holds the writer lock (``acquire_lock``).

    Every job is stored before the first fit. ``cancel`` stops the scan before the next write:
    the candidates stored so far stay, and each other fit can be tried again. ``on_fit(done,
    total)`` is called before each fit. ``on_change(fit)`` is called with every fit before the
    first one starts, and again when a fit starts and when it ends. The errors are those of
    [`run`][].
    """
    supervision = _ready(request, project)
    return _scan(request, project, supervision, cancel, on_fit, on_change)


def _ready(request: ScanRequest, project: Project) -> SidecarSupervision:
    """Refuse what the request, the project or the sidecar refuses, before any write."""
    _changes(request)
    supervision = _supervision(request)
    _parts(request, _version(request, project.path))
    _require_sidecar(supervision)
    return supervision


def _scan(
    request: ScanRequest,
    project: Project,
    supervision: SidecarSupervision,
    cancel: CancelToken | None = None,
    on_fit: Callable[[int, int], None] | None = None,
    on_change: Callable[[ScanFit], None] | None = None,
) -> ScanResult:
    # Under the lock, so the jobs name the version and the conditions as they are now.
    version = _version(request, project.path)
    parts, skipped = _parts(request, version)
    submitted = _submit(request, project, version, parts)
    fits = _drive(project, submitted, supervision, cancel, on_fit, on_change)
    rows = scan_table(project.path, {fit.request.scan_id for fit in fits})
    return ScanResult(project.path, tuple(fits), rows, tuple(skipped))


def run(request: ScanRequest) -> ScanResult:
    """Run a scan.

    A fit that fails is in the result ([`ScanResult.failed`][]) and raises nothing. Raises
    [`RequestRefused`][tether.services.base.RequestRefused] before any write for a request that
    is not valid, a set with no usable version, or no condition to fit;
    [`SidecarUnavailable`][tether.services.idealize.SidecarUnavailable] when the sidecar cannot
    start; and [`CommandFailed`][tether.services.base.CommandFailed] when the writer lock cannot
    be taken or is lost.
    """
    project = _open(request.project)
    supervision = _ready(request, project)
    return _locked(project, lambda: _scan(request, project, supervision))


def unfinished_fits(path: str | Path) -> tuple[ScanFit, ...]:
    """Return each scan fit that [`retry`][] can run again, the oldest first (a read)."""
    from tether.project.jobs import JobState, read_jobs

    return tuple(
        ScanFit(job.job_id, _fit_request(job), job.state.value, job.error)
        for job in read_jobs(path)
        if job.command == ScanFitRequest.COMMAND
        and job.state not in (JobState.DONE, JobState.RUNNING)
    )


def _to_retry(request: ScanRetryRequest, path: Path) -> list[JobRecord]:
    from tether.project.jobs import JobState, read_jobs

    every = [j for j in read_jobs(path) if j.command == ScanFitRequest.COMMAND]
    if not request.jobs:
        chosen = [j for j in every if j.state not in (JobState.DONE, JobState.RUNNING)]
        if not chosen:
            raise RequestRefused("every fit of a scan in this project is stored or running")
        return chosen
    chosen = []
    for text in dict.fromkeys(request.jobs):
        found = [j for j in every if text and j.job_id.startswith(text)]
        if len(found) != 1:
            why = "more than one scan fit has" if found else "no scan fit has"
            raise RequestRefused(f"{why} the job id {text!r}")
        if found[0].state in (JobState.DONE, JobState.RUNNING):
            raise RequestRefused(f"the scan fit {text} is {found[0].state.value}")
        chosen += [j for j in found if j not in chosen]
    return chosen


def retry_held(
    request: ScanRetryRequest,
    project: Project,
    *,
    cancel: CancelToken | None = None,
    on_fit: Callable[[int, int], None] | None = None,
    on_change: Callable[[ScanFit], None] | None = None,
) -> ScanResult:
    """Run fits of scans again on a handle that holds the lock, as [`run_held`][] does."""
    supervision = _supervision(request)
    _to_retry(request, project.path)
    _require_sidecar(supervision)
    return _retry(request, project, supervision, cancel, on_fit, on_change)


def _retry(
    request: ScanRetryRequest,
    project: Project,
    supervision: SidecarSupervision,
    cancel: CancelToken | None = None,
    on_fit: Callable[[int, int], None] | None = None,
    on_change: Callable[[ScanFit], None] | None = None,
) -> ScanResult:
    from tether.project.jobs import reconcile_jobs

    reconcile_jobs(project)
    chosen = _to_retry(request, project.path)
    fits = _drive(project, chosen, supervision, cancel, on_fit, on_change)
    rows = scan_table(project.path, {fit.request.scan_id for fit in fits})
    return ScanResult(project.path, tuple(fits), rows)


def retry(request: ScanRetryRequest) -> ScanResult:
    """Run fits of scans again; the errors are those of [`run`][]."""
    project = _open(request.project)
    supervision = _supervision(request)
    _to_retry(request, project.path)
    _require_sidecar(supervision)
    return _locked(project, lambda: _retry(request, project, supervision))


# --- a scan in a saved recipe -------------------------------------------------------------------


def scan_requests(project: str, fits: Sequence[ScanFitRequest]) -> list[ScanRequest]:
    """Return the ``scan run`` requests that make ``fits`` of one scan again in ``project``.

    One request, when ``fits`` has each state count of each family for each condition. If not,
    more than one, which together make exactly ``fits``; all state counts of one family and
    condition stay in one request, so their scores stay comparable. Each request names the
    version, the conditions, every setting and the seed, so it needs no default.

    A request holds no candidate name. The new scan names its candidates by the names that are
    taken in ``project``, so a name that got a number because of an earlier fit can differ.
    """
    counts: dict[str, dict[str, list[int]]] = {}
    for fit in fits:
        counts.setdefault(fit.condition, {}).setdefault(fit.family, []).append(fit.nstates)
    tables: dict[tuple[tuple[str, ...], tuple[int, ...]], list[str]] = {}
    for condition, by_family in counts.items():
        alike: dict[tuple[int, ...], list[str]] = {}
        for family, nstates in by_family.items():
            alike.setdefault(tuple(nstates), []).append(family)
        for nstates, families in alike.items():
            tables.setdefault((tuple(families), nstates), []).append(condition)
    return [
        ScanRequest(
            project=project,
            analysis_set=fits[0].analysis_set,
            version=fits[0].version,
            scope="condition" if conditions[0] else "version",
            conditions=tuple(filter(None, conditions)),
            families=families,
            nstates=nstates,
            # The families of a scan share the settings that act on more than one of them.
            settings=tuple(
                dict.fromkeys(s for fit in fits if fit.family in families for s in fit.settings)
            ),
            seed=fits[0].seed,
        )
        for (families, nstates), conditions in tables.items()
    ]


# --- the table ----------------------------------------------------------------------------------


def scan_table(path: str | Path, scan_ids: set[str] | None = None) -> tuple[ScanRow, ...]:
    """Return the table of the scans ``scan_ids``, or of every scan of the project (a read).

    One row for each fit, in the order the scan made them. A fit with no candidate has a row
    too, with no score. A fit that was run again after the traces changed is compared only with
    the fits of the same traces. Beside fits of other traces, a fit that is alone with its traces
    is not marked as the best.
    """
    from tether.analysis.capabilities import model_family
    from tether.project.jobs import read_jobs
    from tether.project.scan import read_scan_candidates

    candidates = {c.facts.job_id: c for c in read_scan_candidates(path)}
    rows: list[ScanRow] = []
    # The scored fits of each scan, condition and family, by the molecules and the checksums of
    # the data that they read. A retry can read traces that changed since the other fits (#2406).
    contexts: dict[tuple[str, str, str], dict[frozenset[tuple[str, str, str]], list[Any]]] = {}
    for job in read_jobs(path):
        if job.command != ScanFitRequest.COMMAND:
            continue
        fit = _fit_request(job)
        if scan_ids is not None and fit.scan_id not in scan_ids:
            continue
        values: dict[str, Any] = dict.fromkeys(TABLE_COLUMNS)
        values |= {"model": fit.family, "nstates": fit.nstates, "best": False}
        candidate = candidates.get(job.job_id)
        if candidate is None:
            values["score_type"] = _FAILED if job.state == "failed" else f"fit {job.state.value}"
        else:
            facts, states = candidate.facts, candidate.facts.states
            values |= {
                "tmaven_type": candidate.model_type,
                "nstates_fit": candidate.nstates_fit,
                "score": candidate.score,
                "score_type": candidate.score_type,
                "means": states.means,
                "sds": tuple(v if math.isfinite(v) else None for v in states.sds),
                "populations": states.populations,
                "sd_source": states.sd_source,
                "n_molecules": states.n_molecules,
                "n_frames": states.n_frames,
                "iterations": facts.iterations,
                "seconds": facts.seconds,
                "model_id": candidate.name,
            }
            if candidate.score is not None:
                by_data = contexts.setdefault((fit.scan_id, fit.condition, fit.family), {})
                by_data.setdefault(frozenset(candidate.molecules), []).append(values)
        rows.append(ScanRow(fit.scan_id, fit.condition_label, values))
    for (_, _, name), by_data in contexts.items():
        family = model_family(name)
        if family is not None and family.score in ("none", "log-likelihood"):
            continue  # its score says nothing of its state counts (#939)
        for scored in by_data.values():
            if len(scored) == 1 and len(by_data) > 1:
                continue  # beside fits of other data, "best" would read as better than those
            best = max(scored, key=lambda v: v["score"])
            best["best"] = True
            for v in scored:
                v["delta_from_best"] = v["score"] - best["score"]
    return tuple(rows)
