# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""The registered commands of ``tether correct``: the correction pages on the command line (#656).

The correction pages of the application (PRD §7.2, G03) each have an action here, a
registered service command (ADR-0100) whose route is in [`tether.cli_correct`][]:

* ``correct run`` runs the correction pass,
  [`run_correction_pass`][tether.services.corrections.run_correction_pass], under the
  project's single-writer lock. ``--dry-run`` is [`preview_correction_pass`][], which runs the
  same pass on a temporary copy and writes nothing.
* ``correct report`` writes the report of a review page,
  [`write_report`][tether.services.correction_evidence.write_report]. It writes no project.
* ``correct bleedthrough`` sets and confirms the bleedthrough factor α of a condition with its
  source (#926),
  [`set_bleedthrough_factor`][tether.services.correction_factors.set_bleedthrough_factor]. As a
  step of a recipe, the ``alpha.confirm`` policy of the step gives the factor (#2658),
  [`confirm_by_policy`][tether.services.correction_factors.confirm_by_policy].
* ``correct contributor`` excludes a γ contributor with a reason, or includes it again (#927),
  [`set_gamma_contributor_held`][tether.services.correction_evidence.set_gamma_contributor_held].
* ``correct override`` applies a manual α and γ to a condition that failed (#361),
  [`apply_override`][tether.services.corrections.apply_override].
* ``correct approve`` and ``correct apply`` approve the factors as a frozen correction version
  and apply it (#929),
  [`approve_corrections`][tether.services.correction_versions.approve_corrections] and
  [`apply_correction`][tether.services.correction_versions.apply_correction].

Each command checks the refusal of the application's control before it writes, so a refused
action gives the control's text and writes nothing. The last five record a person, so a recipe
step may not name them ([`PERSON_ONLY`][], ADR-0102 §4). A confirmation and an approval record
the report of their page as the evidence of ``alpha.confirm`` and ``gamma.approve``. With no
report given, the command writes the page's report beside the project first
([`report_path`][tether.services.correction_evidence.report_path]), as the application does,
and removes it again when the write is refused or fails. A confirmation of the values that are
confirmed already stores nothing, so it writes no report. Each result is read in the hold of the
lock that wrote it, so it never joins two states (#1878). A given report must name the project,
the page and the factors of the decision, and a report never replaces the evidence of a stored
approval (ADR-0179, #1879), also when it runs beside ``correct bleedthrough`` or ``correct
approve`` (#2220). [`control_refusals`][] reads, with no lock, why each action is not available
now. The core is imported only when a command runs.
"""

from __future__ import annotations

import dataclasses
import os
import shutil
import tempfile
from contextlib import ExitStack, nullcontext
from pathlib import Path
from typing import TYPE_CHECKING, Any, ClassVar

from tether.services.base import CommandFailed, Request, RequestRefused

if TYPE_CHECKING:
    from collections.abc import Callable
    from contextlib import AbstractContextManager
    from os import PathLike

    from tether.project.core import Project
    from tether.project.correct import CorrectionSummary
    from tether.project.correction_versions import AppliedVersion, CorrectionVersion
    from tether.project.leakage_factors import LeakageFactor
    from tether.services.correction_evidence import (
        BleedthroughEvidence,
        Contributor,
        DecidedFactor,
    )
    from tether.services.corrections import CorrectionFailure

__all__ = [
    "CORRECT_APPLY",
    "CORRECT_APPROVE",
    "CORRECT_BLEEDTHROUGH",
    "CORRECT_CONTRIBUTOR",
    "CORRECT_OVERRIDE",
    "CORRECT_REPORT",
    "CORRECT_RUN",
    "FACTOR_SOURCES",
    "PERSON_ONLY",
    "CorrectApplyRequest",
    "CorrectApplyResult",
    "CorrectApproveRequest",
    "CorrectApproveResult",
    "CorrectBleedthroughRequest",
    "CorrectBleedthroughResult",
    "CorrectContributorRequest",
    "CorrectContributorResult",
    "CorrectOverrideRequest",
    "CorrectPassResult",
    "CorrectReportRequest",
    "CorrectReportResult",
    "CorrectRunRequest",
    "contributor_refusal",
    "control_refusals",
    "is_recorded_evidence",
    "preview_correction_pass",
    "run_apply",
    "run_approve",
    "run_bleedthrough",
    "run_contributor",
    "run_correct",
    "run_override",
    "run_report",
]

CORRECT_RUN = "correct run"
CORRECT_REPORT = "correct report"
CORRECT_BLEEDTHROUGH = "correct bleedthrough"
CORRECT_CONTRIBUTOR = "correct contributor"
CORRECT_OVERRIDE = "correct override"
CORRECT_APPROVE = "correct approve"
CORRECT_APPLY = "correct apply"

#: The commands that record a person, which a recipe step may not name (ADR-0102 §4), except
#: ``correct bleedthrough``: there the policy of the step approves, not a person (#2658).
PERSON_ONLY = frozenset(
    {CORRECT_BLEEDTHROUGH, CORRECT_CONTRIBUTOR, CORRECT_OVERRIDE, CORRECT_APPROVE, CORRECT_APPLY}
)

#: The sources of a bleedthrough factor, as
#: [`SOURCES`][tether.project.leakage_factors.SOURCES] gives them; kept here so that the
#: parser imports no HDF5 code, and a test checks that the two agree.
FACTOR_SOURCES: tuple[str, ...] = ("donor-only-sample", "estimated", "literature", "manual")


# --- requests and results ---------------------------------------------------------------------


@dataclasses.dataclass(frozen=True, kw_only=True)
class CorrectRunRequest(Request):
    """Run the correction pass over ``project``; ``apparent_e_only`` keeps apparent E by choice."""

    COMMAND: ClassVar[str] = CORRECT_RUN
    PATH_FIELDS: ClassVar[tuple[str, ...]] = ("project",)
    PROJECT_FIELD: ClassVar[str | None] = "project"

    project: str
    apparent_e_only: bool = False


@dataclasses.dataclass(frozen=True)
class CorrectPassResult:
    """The outcome of a pass: ``correct run``, ``correct override`` or a dry run.

    ``state`` is the correction state after it, and ``failure`` the total correction failure
    that the project records after it
    ([`correction_failure`][tether.services.corrections.correction_failure]), or ``None``.
    """

    project: Path
    summary: CorrectionSummary
    state: str
    failure: CorrectionFailure | None
    dry_run: bool = False

    def total_failure(self) -> bool:
        """Return whether the pass corrected none of the molecules it examined, not by choice.

        It is the total correction failure of PRD §7.2: ``tether correct run`` exits ``5``, and
        a recipe step fails. Apparent E by choice is no failure, nor a project with no molecule.
        """
        s = self.summary
        return not s.apparent_e_only and s.n_molecules > 0 and s.n_corrected + s.n_manual == 0


@dataclasses.dataclass(frozen=True, kw_only=True)
class CorrectReportRequest(Request):
    """Write the report of the review page ``kind`` of ``project`` (JSON and PNG).

    ``kind`` is one of [`REPORT_KINDS`][tether.services.correction_evidence.REPORT_KINDS].
    ``output`` is the JSON file; ``None`` names a new one in the folder beside the project.
    ``condition``, ``alpha``, ``source`` and ``reference`` go together, with the bleedthrough
    page only: they are the factor that a later ``correct bleedthrough`` confirms with this
    report as its evidence, and the report names it.
    """

    COMMAND: ClassVar[str] = CORRECT_REPORT
    PATH_FIELDS: ClassVar[tuple[str, ...]] = ("project", "output")
    PROJECT_FIELD: ClassVar[str | None] = "project"

    project: str
    kind: str
    output: str | None = None
    condition: str | None = None
    alpha: float | None = None
    source: str = ""
    reference: str = ""

    def writes_project(self) -> bool:
        """Return ``False``: a report is written beside the project, never into it."""
        return False


@dataclasses.dataclass(frozen=True)
class CorrectReportResult:
    """The report written: its kind, and the JSON and PNG paths."""

    project: Path
    kind: str
    files: tuple[Path, ...]


@dataclasses.dataclass(frozen=True, kw_only=True)
class CorrectBleedthroughRequest(Request):
    """Set the bleedthrough factor ``alpha`` of ``condition`` with its source, and confirm it.

    A step of a recipe gives no ``alpha``, and ``condition`` ``None`` asks for each condition.
    ``source`` is one of [`FACTOR_SOURCES`][]. ``report`` is the evidence of the
    confirmation; ``None`` writes the bleedthrough report beside the project first.
    ``confirm=False`` stores the value with no confirmation. ``by`` is the person's name.
    """

    COMMAND: ClassVar[str] = CORRECT_BLEEDTHROUGH
    PATH_FIELDS: ClassVar[tuple[str, ...]] = ("project", "report")
    PROJECT_FIELD: ClassVar[str | None] = "project"

    project: str
    condition: str | None = None
    alpha: float | None = None
    source: str = ""
    reference: str = ""
    report: str | None = None
    confirm: bool = True
    by: str | None = None


@dataclasses.dataclass(frozen=True)
class CorrectBleedthroughResult:
    """The factor after the write, the state, the factors still missing, and the evidence.

    ``changed`` is ``False`` when the call stored nothing. ``report`` is the report that a
    confirmation stored by this call records, else ``None``. ``recorded`` names the evidence
    files of the approval stored before, when the factor was confirmed already with the same
    values; the approval keeps their names and checksums, not their folder.

    A step of a recipe can confirm several conditions, so its ``factor`` and ``report`` are
    ``None``. ``confirmed`` are then the factors that its policy confirmed, and ``apparent`` the
    conditions that the policy keeps in apparent E, each with the reason (#2658).
    """

    project: Path
    factor: LeakageFactor | None
    state: str
    missing: tuple[str, ...]
    report: Path | None
    changed: bool = True
    recorded: tuple[str, ...] = ()
    confirmed: tuple[LeakageFactor, ...] = ()
    apparent: tuple[tuple[str, str], ...] = ()


@dataclasses.dataclass(frozen=True, kw_only=True)
class CorrectContributorRequest(Request):
    """Exclude the γ contributor ``molecule`` with ``reason``, or include it again."""

    COMMAND: ClassVar[str] = CORRECT_CONTRIBUTOR
    PATH_FIELDS: ClassVar[tuple[str, ...]] = ("project",)
    PROJECT_FIELD: ClassVar[str | None] = "project"

    project: str
    molecule: str
    include: bool = False
    reason: str = ""
    by: str | None = None


@dataclasses.dataclass(frozen=True)
class CorrectContributorResult:
    """The decision written: the rows that share the key, and the state after it.

    ``changed`` is ``False`` when the decision changed nothing. ``resumed`` is then ``True``
    when the call sent the event that the stored decision waited for, so the state moved.
    """

    project: Path
    molecule: str
    include: bool
    rows: int
    changed: bool
    state: str
    resumed: bool = False


@dataclasses.dataclass(frozen=True, kw_only=True)
class CorrectOverrideRequest(Request):
    """Apply the manual ``alpha`` and ``gamma`` of ``condition``, with their ``source`` (#361)."""

    COMMAND: ClassVar[str] = CORRECT_OVERRIDE
    PATH_FIELDS: ClassVar[tuple[str, ...]] = ("project",)
    PROJECT_FIELD: ClassVar[str | None] = "project"

    project: str
    condition: str
    gamma: float
    alpha: float | None = None
    source: str


@dataclasses.dataclass(frozen=True, kw_only=True)
class CorrectApproveRequest(Request):
    """Approve the factors of ``project`` as a frozen version, with the γ ``report``.

    ``report`` ``None`` writes the γ report beside the project first.
    """

    COMMAND: ClassVar[str] = CORRECT_APPROVE
    PATH_FIELDS: ClassVar[tuple[str, ...]] = ("project", "report")
    PROJECT_FIELD: ClassVar[str | None] = "project"

    project: str
    report: str | None = None
    by: str | None = None


@dataclasses.dataclass(frozen=True)
class CorrectApproveResult:
    """The frozen version and the report that is its evidence."""

    project: Path
    version: CorrectionVersion
    report: Path


@dataclasses.dataclass(frozen=True, kw_only=True)
class CorrectApplyRequest(Request):
    """Apply the approved correction version.

    ``expected_version``, when given, must be the approved version, so a script refuses to
    apply a version that a person approved after the script was written.
    """

    COMMAND: ClassVar[str] = CORRECT_APPLY
    PATH_FIELDS: ClassVar[tuple[str, ...]] = ("project",)
    PROJECT_FIELD: ClassVar[str | None] = "project"

    project: str
    expected_version: int | None = None
    by: str | None = None


@dataclasses.dataclass(frozen=True)
class CorrectApplyResult:
    """The applied version with its molecule counts, and the state after it."""

    project: Path
    applied: AppliedVersion
    state: str


# --- reads ----------------------------------------------------------------------------------


def contributor_refusal(
    path: str | PathLike[str], molecule: str, *, include: bool, reason: str = ""
) -> str | None:
    """Return why the γ contributor ``molecule`` may not be included or excluded, else ``None``.

    A read with no lock, with the rule of the γ page's Include and Exclude: the first row of
    the γ evidence table with the key decides, an exclusion by the estimator's gate is not a
    person's to undo, and an exclusion needs a reason. An inclusion of an included row is
    refused, except when its stored inclusion still waits for its event
    ([`pending_inclusion`][tether.services.correction_evidence.pending_inclusion]): the
    repeated inclusion then sends it.
    """
    from tether.services.correction_evidence import gamma_evidence  # noqa: PLC0415

    contributors = gamma_evidence(path).contributors
    return _contributor_refusal(path, contributors, molecule, include=include, reason=reason)


def _contributor_refusal(
    path: str | PathLike[str],
    contributors: tuple[Contributor, ...],
    molecule: str,
    *,
    include: bool,
    reason: str,
) -> str | None:
    """Return [`contributor_refusal`][] for the ``contributors`` already read from ``path``."""
    from tether.services.correction_evidence import pending_inclusion  # noqa: PLC0415

    rows = [c for c in contributors if c.molecule_key == molecule]
    if not rows:
        return f"{molecule!r} is not a row of the γ evidence table"
    chosen = rows[0]
    if not chosen.included and chosen.decided_by == "estimator":
        return f"the estimator's gate excludes it ({chosen.reason})"
    if include:
        waits = not chosen.included or pending_inclusion(path, molecule)
        return None if waits else "the contributor is included"
    if not chosen.included:
        return "the contributor is excluded"
    return None if reason.strip() else "an exclusion needs a reason"


def control_refusals(path: str | PathLike[str]) -> dict[str, str | None]:
    """Return why each action of ``tether correct`` that changes the state is off now.

    The keys are ``run``, ``override``, ``approve`` and ``apply``; a value is the refusal
    text of the action's control, or ``None`` when it is available. A read with no lock.
    """
    from tether.services import corrections as svc  # noqa: PLC0415
    from tether.services.correction_versions import (  # noqa: PLC0415
        apply_refusal,
        approval_refusal,
    )

    failure = svc.correction_failure(path)
    condition = failure.conditions[0] if failure is not None and failure.conditions else ""
    return {
        "run": svc.pass_refusal(path),
        # Valid sample values, so that only the state and the failure can refuse.
        "override": svc.override_refusal(
            path, condition_id=condition, alpha=0.0, gamma=1.0, source="-"
        ),
        "approve": approval_refusal(path),
        "apply": apply_refusal(path),
    }


def _open(path: str) -> Project:
    from tether.project.core import Project  # noqa: PLC0415

    try:
        return Project.open(path)
    except (OSError, ValueError) as exc:
        raise RequestRefused(f"cannot open {path}: {exc}") from exc


def _person(by: str | None) -> None:
    from tether.project.correction_states import Actor  # noqa: PLC0415

    try:
        Actor.person(by)
    except ValueError as exc:
        raise RequestRefused(f"the action needs the name of the person: {exc}") from exc


def _evidence_guard(path: Path) -> AbstractContextManager[None]:
    """Return the guard that keeps a report of ``path`` off the evidence being recorded (#2220).

    An approval stores the SHA-256 of a file that was read before the store. ``correct
    bleedthrough`` and ``correct approve`` hold this guard from the check of their report to
    the end of the store, and ``correct report`` from its check of the approvals to the end of
    its write, so neither runs between the two steps of the other. It is not the writer lock:
    a program that only holds that lock, such as the Tether window, stops no report.

    It is the operating-system file lock of the project lock's lifecycle guard, on a hidden
    ``.<project>.evidence.guard`` file beside the project that stays there. The wait for it is
    a few seconds at most, and then ``TimeoutError`` is raised.
    """
    from tether.project.lock import _lifecycle_guard  # noqa: PLC0415, PLC2701

    file = path.resolve()  # one guard for the project and for each symbolic link to it
    return _lifecycle_guard(file.with_name(f".{file.name}.evidence"))


def _locked(
    project: Project,
    work: Callable[[Project, Callable[[], None]], Any],
    *,
    records_evidence: bool = False,
) -> Any:
    """Run ``work(project, guard)`` under the project's single-writer lock, then release it.

    ``guard`` checks that the lock taken here is still this writer's, as the application's
    guard does. A lock that is already there is refused before any write, this process's
    own included, as
    [`set_bleedthrough_factor`][tether.services.correction_factors.set_bleedthrough_factor]
    refuses it (#1770): taking it again would write a new nonce over another handle's, and
    the release below would then remove that handle's lock. ``work`` that ``records_evidence``
    runs in [`_evidence_guard`][] too.
    """
    from tether.project import lock  # noqa: PLC0415

    me = lock.local_identity()
    try:
        held = lock.acquire(project.path, identity=me, allow_existing_owner=False)
    except lock.LockedError as exc:
        if exc.owner is not None and exc.owner.identity == me:
            raise CommandFailed(
                f"the lock of {project.path} carries this process's identity, so another "
                "handle holds it or one left it behind; release it first"
            ) from exc
        raise CommandFailed(f"cannot take the lock of {project.path}: {exc}") from exc
    except (lock.LockError, OSError) as exc:
        # OSError: the lock's lifecycle guard gives up with TimeoutError (#1787).
        raise CommandFailed(f"cannot take the lock of {project.path}: {exc}") from exc
    project._held_lock = held  # the handle releases it, nonce-checked, below
    try:
        nonce = project._assert_held_lock()

        def guard() -> None:
            project._assert_held_lock(expected_nonce=nonce)

        try:
            with _evidence_guard(project.path) if records_evidence else nullcontext():
                return work(project, guard)
        except (lock.LockError, OSError, ValueError) as exc:
            raise CommandFailed(str(exc)) from exc
    finally:
        project.release_lock()


def _new_report(path: Path, kind: str, factor: DecidedFactor | None) -> Path:
    """Write a new report of ``kind`` beside the project; return its JSON."""
    from tether.services.correction_evidence import report_path, write_report  # noqa: PLC0415

    target = report_path(path, kind)
    try:
        write_report(path, kind, target, factor=factor)
    except (OSError, ValueError) as exc:
        raise CommandFailed(f"the {kind} report could not be written: {exc}") from exc
    return target


def _evidence(
    held: Project,
    kind: str,
    given: str | None,
    written: list[Path],
    factor: DecidedFactor | None = None,
) -> Path:
    """Return the report that is the evidence: ``given``, or a new one written now.

    The caller holds the writer lock, so the new report reads the project as the write that
    records it will find it, and a given one is compared with that project. For a symbolic link
    the evidence is the file that it leads to, and a report with a linked image is refused.
    ``factor`` is the bleedthrough factor that the write confirms. A report written here is
    added to ``written``.
    """
    from tether.project.approvals import report_files  # noqa: PLC0415
    from tether.services.correction_evidence import given_report_refusal  # noqa: PLC0415

    if given is not None:
        refusal = given_report_refusal(held.path, kind, given, factor=factor)
        if refusal is not None:
            raise RequestRefused(f"the report {given} cannot be the evidence: {refusal}")
        # The approval records names. The name of a link would not lead back from the file.
        file = Path(given)
        file = file.resolve() if file.is_symlink() else file
        try:
            names = list(report_files(file))
        except ValueError as exc:  # an image that cannot be read, such as a link to no file
            raise RequestRefused(f"the report {given} cannot be the evidence: {exc}") from exc
        for name in names:
            if (file.parent / name).is_symlink():
                raise RequestRefused(
                    f"the report {given} cannot be the evidence: its image {name} is a "
                    "symbolic link, so put the image itself there"
                )
        return file
    report = _new_report(held.path, kind, factor)
    written.append(report)
    return report


def _remove_report(*json_paths: Path) -> None:
    """Remove each report this command wrote for a write that did not happen."""
    for json_path in json_paths:
        json_path.unlink(missing_ok=True)
        json_path.with_suffix(".png").unlink(missing_ok=True)


def _remove_unrecorded(path: Path, written: list[Path]) -> None:
    """After a failed write, remove each report in ``written`` that no stored approval names.

    A write can fail after the store recorded its approval: in a read after the write, or in
    the release of the lock. The report is then the evidence of a decision that stands, so it
    stays. When the approvals of ``path`` cannot be read, every report stays, because the
    write may have been recorded.
    """
    from tether.project.approvals import read_approvals  # noqa: PLC0415

    try:
        named = {name for approval in read_approvals(path) for name in approval.report}
    except (OSError, ValueError, KeyError):
        return
    _remove_report(*(report for report in written if report.name not in named))


def _is_project(target: Path, project: Path) -> bool:
    """Return whether a write to ``target`` writes ``project``: by its path or by a link."""
    if target.resolve() == project.resolve():
        return True
    try:
        return os.path.samefile(target, project)
    except OSError:
        return False  # no file is there yet, so the write makes a new one


def is_recorded_evidence(target: Path, project: Path) -> bool:
    """Return whether a write to ``target`` changes the evidence of a stored approval.

    An approval keeps the name and the SHA-256 of each evidence file, not its folder. So the
    file at ``target`` is evidence when it has a recorded checksum and, by its path or by a
    symbolic link, the name of that record. A file with the name and other content is not the
    evidence that the approval recorded. A write goes through a hard link to a file whose name
    and folder are not known here, so with one the checksum alone decides.

    ``tether correct report`` and **Save report…** of the Factor review page both ask this
    before they write (#2207). Raises ``KeyError``, ``OSError`` or ``ValueError`` when the
    approvals or the file cannot be read.
    """
    from tether.project.approvals import _sha256, read_approvals  # noqa: PLC0415

    if not target.exists():
        return False
    recorded = {item for approval in read_approvals(project) for item in approval.report.items()}
    if not recorded:
        return False
    checksum = _sha256(target)
    names = {name for name, stored in recorded if stored == checksum}
    if names and target.stat().st_nlink > 1:
        return True
    files = [f / name for f in {target.parent, target.resolve().parent} for name in names]
    # samefile, not the name: another case of the name can be the same file.
    return any(file.exists() and os.path.samefile(file, target) for file in files)


def _outcome(path: Path, result: Any, *, dry_run: bool = False) -> CorrectPassResult:
    from tether.services.corrections import correction_failure  # noqa: PLC0415

    return CorrectPassResult(
        project=path,
        summary=result.summary,
        state=result.state,
        failure=correction_failure(path),
        dry_run=dry_run,
    )


# --- the commands ---------------------------------------------------------------------------


def preview_correction_pass(
    path: str | PathLike[str], *, apparent_e_only: bool = False
) -> CorrectPassResult:
    """Return what ``correct run`` would do, and write nothing (``--dry-run``).

    The pass is refused as ``correct run`` refuses it. Otherwise it runs on a copy of the
    project in a temporary folder, which is removed after. The result names ``path``.
    """
    from tether.services.corrections import pass_refusal, run_correction_pass  # noqa: PLC0415

    project = _open(str(path))
    refusal = pass_refusal(project.path)
    if refusal is not None:
        raise RequestRefused(f"the correction pass is not available: {refusal}")
    folder = Path(tempfile.mkdtemp(prefix="tether-correct-"))
    try:
        copy = folder / project.path.name
        try:
            shutil.copyfile(project.path, copy)
            result = _outcome(copy, run_correction_pass(copy, apparent_e_only=apparent_e_only))
        except (OSError, ValueError) as exc:
            raise CommandFailed(f"the dry run failed: {exc}") from exc
    finally:
        shutil.rmtree(folder, ignore_errors=True)
    return dataclasses.replace(result, project=project.path, dry_run=True)


def run_correct(request: CorrectRunRequest) -> CorrectPassResult:
    """Run the correction pass under the project's writer lock; refuse before any write."""
    from tether.services.corrections import pass_refusal, run_correction_pass  # noqa: PLC0415

    project = _open(request.project)
    refusal = pass_refusal(project.path)
    if refusal is not None:
        raise RequestRefused(f"the correction pass is not available: {refusal}")
    return _locked(
        project,
        lambda p, guard: _outcome(
            p.path,
            run_correction_pass(p.path, apparent_e_only=request.apparent_e_only, write_guard=guard),
        ),
    )


def _reported_factor(request: CorrectReportRequest, path: Path) -> DecidedFactor | None:
    """Return the factor that the report of ``request`` names, or refuse it; ``None`` for none."""
    from tether.services.correction_evidence import (  # noqa: PLC0415
        BLEEDTHROUGH,
        DecidedFactor,
        bleedthrough_evidence,
        confirm_refusal,
    )

    condition, alpha = request.condition, request.alpha
    if condition is None and alpha is None and not request.source and not request.reference:
        return None
    if request.kind != BLEEDTHROUGH:
        raise RequestRefused(f"only a bleedthrough report names a factor, not {request.kind}")
    if condition is None or alpha is None:
        raise RequestRefused("a factor needs its condition, α, source and reference together")
    refusal = confirm_refusal(str(alpha), request.source, request.reference)
    if refusal is not None:
        raise RequestRefused(f"the bleedthrough factor cannot be confirmed: {refusal}")
    if condition not in {c.condition_id for c in bleedthrough_evidence(path).conditions}:
        raise RequestRefused(f"no molecule of the project has the condition {condition!r}")
    return DecidedFactor(condition, alpha, request.source, request.reference)


def _refuse_report_files(files: tuple[Path, ...], project: Path) -> None:
    """Refuse a report that would write over the project or the evidence of an approval."""
    for file in files:
        if _is_project(file, project):
            raise RequestRefused(f"a report may not write over the project: {file}")
        try:
            recorded = is_recorded_evidence(file, project)
        except (KeyError, OSError, ValueError) as exc:
            raise RequestRefused(f"cannot check {file} against the approvals: {exc}") from exc
        if recorded:
            raise RequestRefused(f"a report may not replace the evidence of an approval: {file}")


def _place_report(staged: tuple[Path, ...], files: tuple[Path, ...], project: Path) -> None:
    """Copy each ``staged`` file to its place in ``files``, and never over recorded evidence.

    The check of the approvals and the copy are one step for a confirmation or an approval,
    which waits at [`_evidence_guard`][]. Without that guard, because an approval of a large
    project holds it for long or this user cannot write in the folder of the project, the
    report only makes new files: no approval can have recorded those.
    """
    files[0].parent.mkdir(parents=True, exist_ok=True)
    with ExitStack() as stack:
        try:
            stack.enter_context(_evidence_guard(project))
            mode = "wb"
        except OSError as exc:
            mode = "xb"
            for file in files:
                if os.path.lexists(file):
                    raise CommandFailed(
                        f"{file} was not replaced, because another command may be recording it "
                        f"as evidence now: {exc}; try again, or give another file name"
                    ) from exc
        _refuse_report_files(files, project)
        # The image first: a command that finds the JSON then finds its whole image too.
        for source, file in reversed(tuple(zip(staged, files, strict=True))):
            content = source.read_bytes()
            with file.open(mode) as out:
                out.write(content)


def run_report(request: CorrectReportRequest) -> CorrectReportResult:
    """Write the report of a review page; refuse an unknown kind or a project that cannot open.

    A JSON or PNG file that is the project itself, by its path or by a link, is refused too:
    the report is not written under the project's lock, so it may never write over it. So is
    one that is the evidence of a stored approval, which stays as the approval recorded it.
    The report is drawn in a temporary folder first, so that a confirmation or an approval that
    runs at the same time waits only for the check and the copy (#2220).
    """
    from tether.services.correction_evidence import (  # noqa: PLC0415
        REPORT_KINDS,
        report_path,
        write_report,
    )

    if request.kind not in REPORT_KINDS:
        raise RequestRefused(f"unknown report {request.kind!r} (known: {', '.join(REPORT_KINDS)})")
    project = _open(request.project)
    target = Path(request.output) if request.output else report_path(project.path, request.kind)
    if target.suffix.lower() != ".json":
        raise RequestRefused(f"a report is a .json file, not {target}")
    factor = _reported_factor(request, project.path)
    files = (target, target.with_suffix(".png"))
    _refuse_report_files(files, project.path)  # before the work, and again when it is placed
    try:
        with tempfile.TemporaryDirectory(prefix="tether-report-") as folder:
            staged = write_report(
                project.path, request.kind, Path(folder) / target.name, factor=factor
            )
            _place_report(tuple(staged), files, project.path)
    except (OSError, ValueError) as exc:
        raise CommandFailed(f"the {request.kind} report could not be written: {exc}") from exc
    return CorrectReportResult(project=project.path, kind=request.kind, files=files)


def run_bleedthrough(
    request: CorrectBleedthroughRequest, *, approvals: Any = None
) -> CorrectBleedthroughResult:
    """Set, and confirm, a bleedthrough factor; with no report, write the page's report first.

    The report is written and the factor set in one hold of the writer lock, so no other
    writer can change the evidence between the two. If the write fails, the report is removed
    again, unless a stored approval names it. A change of a factor that an approval froze is
    refused before the report. A confirmation of the values that are confirmed already stores
    nothing, so no report is written for it; it still sends *confirm bleedthrough factor* when
    an earlier send of it failed. A given report must name this project, this page and the
    factor to confirm, or it is refused, unless there is nothing to store. ``approvals`` is the
    [`ApprovalGate`][tether.services.recipe.ApprovalGate] of a recipe run, whose policy then
    gives the factor of each condition.
    """
    from tether.services.correction_evidence import (  # noqa: PLC0415
        BLEEDTHROUGH,
        DecidedFactor,
        bleedthrough_evidence,
        confirm_refusal,
        frozen_refusal,
        stored_confirmation,
    )
    from tether.services.correction_factors import (  # noqa: PLC0415
        confirm_by_policy,
        set_bleedthrough_factor_held,
    )

    if approvals is not None:
        return confirm_by_policy(request, approvals)
    if request.condition is None or request.alpha is None:
        raise RequestRefused("a bleedthrough factor needs its condition and its α")
    _person(request.by)
    project = _open(request.project)
    values = (request.condition, request.alpha, request.source, request.reference)
    if request.confirm:
        refusal = confirm_refusal(str(request.alpha), request.source, request.reference)
        if refusal is not None:
            raise RequestRefused(f"the bleedthrough factor cannot be confirmed: {refusal}")

    def checked() -> BleedthroughEvidence:
        """Refuse a change of a frozen factor, or return the evidence of the page."""
        evidence = bleedthrough_evidence(project.path)
        refusal = frozen_refusal(evidence, *values)
        if refusal is not None:
            raise RequestRefused(f"the bleedthrough factor cannot be changed: {refusal}")
        return evidence

    checked()
    written: list[Path] = []

    def confirm(held: Project, _guard: Callable[[], None]) -> CorrectBleedthroughResult:
        evidence = checked()  # again: another writer may have changed the project since
        stored = stored_confirmation(evidence, *values)
        if stored is not None and request.confirm and request.report is None:
            return _confirmed_before(held, stored, request.by)
        if request.confirm and stored is None:
            decided = DecidedFactor(*values)
            report = _evidence(held, BLEEDTHROUGH, request.report, written, decided)
        else:
            report = Path(request.report) if request.report is not None else None
        result = set_bleedthrough_factor_held(  # checks the lock that ``held`` holds
            held,
            request.condition,
            alpha=request.alpha,
            source=request.source,
            reference=request.reference,
            report=report,
            confirm=request.confirm,
            by=request.by,
        )
        factor = result.factor
        latest = {c.condition_id: c.factor for c in evidence.conditions}
        changed = factor != latest.get(request.condition)
        return CorrectBleedthroughResult(
            project=result.project,
            factor=factor,
            state=result.state,
            missing=result.missing,
            report=report if changed and request.confirm else None,
            changed=changed,
            recorded=() if changed else _recorded_evidence(held.path, factor),
        )

    try:
        return _locked(project, confirm, records_evidence=True)
    except BaseException:
        _remove_unrecorded(project.path, written)
        raise


def _recorded_evidence(path: Path, factor: LeakageFactor) -> tuple[str, ...]:
    """Return the evidence files of the stored confirmation of ``factor``, the JSON first.

    Empty when the factor is not confirmed, or no stored approval pairs with its confirmation.
    """
    from tether.project.approvals import find_approval  # noqa: PLC0415
    from tether.project.leakage_factors import approval_subject  # noqa: PLC0415

    if not factor.confirmed:
        return ()
    approval = find_approval(path, "alpha.confirm", approval_subject(factor.condition_id))
    names = () if approval is None else approval.report
    return tuple(sorted(names, key=lambda name: (not name.endswith(".json"), name)))


def _confirmed_before(
    held: Project, factor: LeakageFactor, by: str | None
) -> CorrectBleedthroughResult:
    """Confirm ``factor``, which is confirmed already: store nothing and write no report.

    [`confirm_leakage_factor`][tether.project.leakage_factors.confirm_leakage_factor] writes
    nothing for a confirmed version and reads no report, and it sends *confirm bleedthrough
    factor* when an earlier send of it failed.
    """
    from tether.project.correction_states import Actor  # noqa: PLC0415
    from tether.project.leakage_factors import (  # noqa: PLC0415
        confirm_leakage_factor,
        missing_leakage_factors,
    )
    from tether.services.corrections import correction_state_name  # noqa: PLC0415

    recorded = _recorded_evidence(held.path, factor)
    kept = confirm_leakage_factor(
        held,
        factor.condition_id,
        version=factor.version,
        actor=Actor.person(by),
        report=recorded[0] if recorded else "",
    )
    return CorrectBleedthroughResult(
        project=held.path,
        factor=kept,
        state=correction_state_name(held.path),
        missing=tuple(missing_leakage_factors(held.path)),
        report=None,
        changed=False,
        recorded=recorded,
    )


def run_contributor(request: CorrectContributorRequest) -> CorrectContributorResult:
    """Exclude or include a γ contributor under the writer lock; refuse before any write.

    A repeated inclusion is refused, unless the stored one still waits for its event, which
    this call then sends ([`contributor_refusal`][]).
    """
    from tether.services.correction_evidence import (  # noqa: PLC0415
        gamma_evidence,
        set_gamma_contributor_held,
    )
    from tether.services.corrections import correction_state_name  # noqa: PLC0415

    _person(request.by)
    project = _open(request.project)
    word = "included" if request.include else "excluded"

    def checked() -> int:
        """Refuse the decision, or return the number of rows that it holds for."""
        contributors = gamma_evidence(project.path).contributors
        refusal = _contributor_refusal(
            project.path,
            contributors,
            request.molecule,
            include=request.include,
            reason=request.reason,
        )
        if refusal is not None:
            raise RequestRefused(f"the contributor cannot be {word}: {refusal}")
        return sum(1 for c in contributors if c.molecule_key == request.molecule)

    checked()

    def decide(held: Project, guard: Callable[[], None]) -> CorrectContributorResult:
        guard()
        rows = checked()  # again: another writer may have changed the project since
        before = correction_state_name(held.path)
        summary = set_gamma_contributor_held(
            held, request.molecule, include=request.include, reason=request.reason, by=request.by
        )
        state = correction_state_name(held.path)
        return CorrectContributorResult(
            project=held.path,
            molecule=request.molecule,
            include=request.include,
            rows=rows,
            changed=summary is not None,
            state=state,
            resumed=summary is None and state != before,
        )

    return _locked(project, decide)


def run_override(request: CorrectOverrideRequest) -> CorrectPassResult:
    """Apply a manual α and γ to a failed condition under the writer lock (#361)."""
    from tether.services.corrections import apply_override, override_refusal  # noqa: PLC0415

    project = _open(request.project)
    refusal = override_refusal(
        project.path,
        condition_id=request.condition,
        alpha=request.alpha,
        gamma=request.gamma,
        source=request.source,
    )
    if refusal is not None:
        raise RequestRefused(f"the manual α and γ are not available: {refusal}")
    return _locked(
        project,
        lambda p, guard: _outcome(
            p.path,
            apply_override(
                p,
                condition_id=request.condition,
                alpha=request.alpha,
                gamma=request.gamma,
                source=request.source,
                write_guard=guard,
            ),
        ),
    )


def run_approve(request: CorrectApproveRequest) -> CorrectApproveResult:
    """Approve the factors; with no report, write the γ page's report first (#929).

    The report is written and the version approved in one hold of the writer lock, so the
    evidence describes the factors that the version freezes. If the write fails, the report
    is removed again, unless a stored approval names it. A given report must name this project,
    this page and the factors that the version freezes, or it is refused.
    """
    from tether.services.correction_evidence import GAMMA  # noqa: PLC0415
    from tether.services.correction_versions import (  # noqa: PLC0415
        approval_refusal,
        approve_corrections,
    )

    _person(request.by)
    project = _open(request.project)
    refusal = approval_refusal(project.path)
    if refusal is not None:
        raise RequestRefused(f"the factors cannot be approved: {refusal}")
    written: list[Path] = []

    def approve(held: Project, guard: Callable[[], None]) -> tuple[Any, Path]:
        report = _evidence(held, GAMMA, request.report, written)
        version = approve_corrections(held, report=report, by=request.by, write_guard=guard)
        return version, report

    try:
        version, report = _locked(project, approve, records_evidence=True)
    except BaseException:
        _remove_unrecorded(project.path, written)
        raise
    return CorrectApproveResult(project=project.path, version=version, report=report)


def run_apply(request: CorrectApplyRequest) -> CorrectApplyResult:
    """Apply the approved correction version under the writer lock (#929)."""
    from tether.project import correction_versions as cv  # noqa: PLC0415
    from tether.services.correction_versions import apply_correction, apply_refusal  # noqa: PLC0415
    from tether.services.corrections import correction_state_name  # noqa: PLC0415

    _person(request.by)
    project = _open(request.project)
    refusal = apply_refusal(project.path)
    approved = cv.approved_correction_version(project.path)
    expected = request.expected_version
    if refusal is None and expected is not None and expected != approved:
        refusal = f"version {expected} is not the approved one, {approved}"
    if refusal is not None:
        raise RequestRefused(f"the correction version cannot be applied: {refusal}")

    def work(held: Project, guard: Callable[[], None]) -> CorrectApplyResult:
        applied = apply_correction(held, version=expected, by=request.by, write_guard=guard)
        return CorrectApplyResult(
            project=held.path, applied=applied, state=correction_state_name(held.path)
        )

    return _locked(project, work)
