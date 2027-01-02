# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""``tether correct``: the correction pass and the actions of the correction pages (#656).

Seven registered service commands of [`tether.services.correction_commands`][] share the
``correct`` subcommand, one form each: ``run`` (the pass), ``report``, ``bleedthrough``,
``contributor``, ``override``, ``approve`` and ``apply``. One more form,
``finish-initial-curation`` (#2760), runs a command of [`tether.services.correction_events`][].
Each form's parser names its command
in the namespace attribute [`CORRECT_ROUTE`][], so ``tether.cli.main`` runs the route of that
command. ``tether correct show`` is a read with no command of its own: it prints the
correction state, why each action is off, and the evidence of the three review pages.

``tether correct run`` exits ``0`` when every examined molecule carries a correction (or
apparent E by choice), ``1`` when the pass failed, ``2`` when it was refused before any write,
``3`` when it ran and a correction was withheld for at least one molecule, and ``5`` for a
total correction failure (PRD §7.2): no molecule carries a correction. Code ``4`` keeps its
one meaning (ADR-0102). The other forms exit ``0``, ``1`` or ``2``.

Only `argparse` and the service modules, which import only the standard library, are
imported at module level, so ``tether --version`` stays free of the HDF5 stack.
"""

from __future__ import annotations

import argparse
import json
import sys
from typing import TYPE_CHECKING, Any

from tether.services import CommandFailed, RequestRefused
from tether.services import run as run_service
from tether.services.correction_commands import (
    CORRECT_APPLY,
    CORRECT_APPROVE,
    CORRECT_BLEEDTHROUGH,
    CORRECT_CONTRIBUTOR,
    CORRECT_OVERRIDE,
    CORRECT_REPORT,
    CORRECT_RUN,
    FACTOR_SOURCES,
    CorrectApplyRequest,
    CorrectApproveRequest,
    CorrectBleedthroughRequest,
    CorrectContributorRequest,
    CorrectOverrideRequest,
    CorrectPassResult,
    CorrectReportRequest,
    CorrectRunRequest,
)
from tether.services.correction_events import (
    FINISH_INITIAL_CURATION,
    FinishInitialCurationRequest,
)
from tether.services.correction_evidence import REPORT_KINDS

if TYPE_CHECKING:
    from tether.services.base import Request

__all__ = [
    "CORRECT_ROUTE",
    "EXIT_TOTAL_FAILURE",
    "EXIT_WITHHELD",
    "add_correct_apply_parser",
    "add_correct_approve_parser",
    "add_correct_bleedthrough_parser",
    "add_correct_contributor_parser",
    "add_correct_finish_initial_curation_parser",
    "add_correct_override_parser",
    "add_correct_report_parser",
    "add_correct_run_parser",
    "add_correct_show_parser",
    "correct_apply_request",
    "correct_approve_request",
    "correct_bleedthrough_request",
    "correct_contributor_request",
    "correct_finish_initial_curation_request",
    "correct_override_request",
    "correct_report_request",
    "correct_run_problems",
    "correct_run_request",
    "pass_exit_code",
    "run_correct_apply",
    "run_correct_approve",
    "run_correct_bleedthrough",
    "run_correct_contributor",
    "run_correct_finish_initial_curation",
    "run_correct_override",
    "run_correct_report",
    "run_correct_run",
    "run_correct_show",
]

#: The namespace attribute that names the registered command of a ``correct`` form.
CORRECT_ROUTE = "correct_service_command"

#: ``tether correct run``: the pass ran, and a correction was withheld for a molecule.
EXIT_WITHHELD = 3
#: ``tether correct run``: a total correction failure, no molecule carries a correction.
EXIT_TOTAL_FAILURE = 5

_BY_HELP = (
    "the name of the person (default: your operating-system login name, as for the labeler "
    "of a label written from the command line)"
)


def _forms(subparsers: argparse._SubParsersAction) -> argparse._SubParsersAction:
    """Return the forms of the ``correct`` subcommand, adding the subcommand the first time."""
    existing = subparsers.choices.get("correct")
    if existing is not None:
        return next(
            a
            for a in existing._actions  # noqa: SLF001 - argparse has no public accessor
            if isinstance(a, argparse._SubParsersAction)  # noqa: SLF001
        )
    correct = subparsers.add_parser(
        "correct",
        help="run the correction pass, and review, approve and apply the correction factors",
        description=(
            "The correction pass and the actions of the correction pages of the application "
            "(bleedthrough, gamma and blocked), one form each."
        ),
    )
    return correct.add_subparsers(dest="correct_action", metavar="<action>", required=True)


def _form(
    subparsers: argparse._SubParsersAction, name: str, summary: str, description: str
) -> argparse.ArgumentParser:
    parser = _forms(subparsers).add_parser(name, help=summary, description=description)
    if name != "show":  # the one form with no registered command
        parser.set_defaults(**{CORRECT_ROUTE: f"correct {name}"})
    parser.add_argument("project", help="the .tether project")
    return parser


def _call(command: str, request: Request) -> tuple[int, Any]:
    """Run ``request``; return ``(0, result)``, or the exit code of a refusal or a failure."""
    try:
        return 0, run_service(request)
    except RequestRefused as exc:
        print(f"tether {command}: {exc}", file=sys.stderr)
        return 2, None
    except CommandFailed as exc:
        print(f"tether {command}: {exc}", file=sys.stderr)
        return 1, None


def _number(value: float | None) -> str:
    return "withheld" if value is None else f"{value:.4g}"


def _alpha(value: float | None) -> str:
    """Return α with every digit, so ``--alpha`` takes it back as printed; ``withheld`` else.

    ``tether correct approve`` needs a confirmed α equal to the α of the molecules, with no
    tolerance, so a rounded α printed here could not be confirmed as it stands.
    """
    return "withheld" if value is None else repr(float(value))


def _label(condition: str) -> str:
    return condition or "(no condition)"


# --- tether correct finish-initial-curation --------------------------------------------------


def add_correct_finish_initial_curation_parser(
    subparsers: argparse._SubParsersAction, summary: str
) -> None:
    """Register ``tether correct finish-initial-curation`` (#2760)."""
    finish = _form(
        subparsers,
        "finish-initial-curation",
        summary,
        "Finish the initial curation of the whole project, as Finish initial curation does: the "
        "correction state moves from APPARENT_REVIEW to BLEEDTHROUGH_REQUIRED. It cannot be "
        "undone. It is not tether finish-curation, which finishes one movie. Exit codes: 0 "
        "sent, 1 failed, 2 refused (nothing written).",
    )
    finish.add_argument(
        "--allow-undecided",
        action="store_true",
        help="finish it while molecules are undecided; they stay undecided",
    )
    finish.add_argument("--by", default=None, metavar="NAME", help=_BY_HELP)


def correct_finish_initial_curation_request(
    args: argparse.Namespace,
) -> FinishInitialCurationRequest:
    """Build the ``correct finish-initial-curation`` request from the parsed options."""
    return FinishInitialCurationRequest(
        project=args.project, allow_undecided=args.allow_undecided, by=args.by
    )


def run_correct_finish_initial_curation(args: argparse.Namespace) -> int:
    """Handle ``tether correct finish-initial-curation``; exit 2 on a refusal, 1 on a failure."""
    code, result = _call(FINISH_INITIAL_CURATION, correct_finish_initial_curation_request(args))
    if result is not None:
        left = f" ({result.undecided.text})" if result.undecided.molecules else ""
        print(
            f"{result.project}: initial curation finished by {result.by}{left}; the correction "
            f"state is {result.state}. Next: tether correct bleedthrough"
        )
    return code


# --- tether correct run ---------------------------------------------------------------------


def add_correct_run_parser(subparsers: argparse._SubParsersAction, summary: str) -> None:
    """Register ``tether correct run`` (the ``correct run`` service command)."""
    run = _form(
        subparsers,
        "run",
        summary,
        "Run the correction pass: stamp the correction method of each molecule from the α and γ "
        "it carries, and record the pass in /settings/correction. It takes the project's writer "
        "lock. Exit codes: 0 every molecule corrected, 1 failed, 2 refused (nothing written), "
        "3 a correction was withheld, 5 no molecule corrected (corrections unavailable).",
    )
    run.add_argument(
        "--apparent-e-only",
        action="store_true",
        help="keep every molecule at apparent E by choice, also where valid factors exist",
    )
    run.add_argument(
        "--dry-run",
        action="store_true",
        help="run the pass on a temporary copy, print its result, and write nothing",
    )


def correct_run_request(args: argparse.Namespace) -> CorrectRunRequest:
    """Build the ``correct run`` request from the parsed options."""
    return CorrectRunRequest(project=args.project, apparent_e_only=args.apparent_e_only)


def pass_exit_code(result: CorrectPassResult) -> int:
    """Return the exit code of a pass: ``0``, ``3`` (withheld) or ``5`` (total failure)."""
    if result.total_failure():
        return EXIT_TOTAL_FAILURE
    summary = result.summary
    if summary.apparent_e_only:
        return 0
    return EXIT_WITHHELD if summary.n_apparent else 0


def _withheld_lines(command: str, result: CorrectPassResult) -> list[str]:
    """Return the line that names the conditions with a withheld factor, or no line."""
    # An override exits 0, and its counts hold the molecules of other conditions too, also those
    # kept at apparent E by choice. So it names a withheld factor only for a recorded failure.
    if not (pass_exit_code(result) if command == CORRECT_RUN else result.failure is not None):
        return []
    failed = result.failure.conditions if result.failure is not None else ()
    what = ", ".join(_label(c) for c in failed) or "some molecules"
    return [
        f"tether {command}: corrections unavailable for {what}: a factor was withheld, "
        "so those molecules stay at apparent E. Load a donor-only sample, or enter a "
        "manual α and γ with their source: tether correct override PROJECT CONDITION "
        "--gamma G --alpha A --source TEXT"
    ]


def correct_run_problems(_request: CorrectRunRequest, result: CorrectPassResult) -> list[str]:
    """Return the line of a ``correct run`` that withheld a factor, here and in a recipe (#2654)."""
    return _withheld_lines(CORRECT_RUN, result)


def _print_pass(command: str, result: CorrectPassResult) -> int:
    s = result.summary
    head = "dry run, nothing written: " if result.dry_run else ""
    print(
        f"{result.project}: {head}{s.n_molecules} molecules: {s.n_corrected} corrected, "
        f"{s.n_manual} manual, {s.n_apparent} at apparent E; the correction state is "
        f"{result.state}"
    )
    for c in s.conditions:
        print(
            f"  {_label(c.condition_id)}: α {_alpha(c.alpha)}, γ {_number(c.gamma)}: "
            f"{c.n_corrected} corrected, {c.n_manual} manual, {c.n_apparent} at apparent E"
        )
    from tether.cli import _printable_lines  # noqa: PLC0415, PLC2701 - one escaping rule

    for line in _printable_lines(_withheld_lines(command, result)):
        print(line, file=sys.stderr)
    return pass_exit_code(result)


def run_correct_run(args: argparse.Namespace) -> int:
    """Handle ``tether correct run``: exit 0, 1, 2, 3 or 5, as the module docstring says."""
    if args.dry_run:
        from tether.services.correction_commands import preview_correction_pass  # noqa: PLC0415

        try:
            result = preview_correction_pass(args.project, apparent_e_only=args.apparent_e_only)
        except RequestRefused as exc:
            print(f"tether {CORRECT_RUN}: {exc}", file=sys.stderr)
            return 2
        except CommandFailed as exc:
            print(f"tether {CORRECT_RUN}: {exc}", file=sys.stderr)
            return 1
        return _print_pass(CORRECT_RUN, result)
    code, result = _call(CORRECT_RUN, correct_run_request(args))
    return code if result is None else _print_pass(CORRECT_RUN, result)


# --- tether correct show (a read) -------------------------------------------------------------


def add_correct_show_parser(subparsers: argparse._SubParsersAction) -> None:
    """Register ``tether correct show``, a read of the correction pages with no lock."""
    show = _form(
        subparsers,
        "show",
        "print the correction state, why each action is off, and the evidence of each page",
        "Print the correction state of the project, whether each action is available now and "
        "why not, and the evidence of the bleedthrough, gamma and blocked pages. It changes "
        "nothing. Exit codes: 0 printed, 2 refused (the project cannot be read).",
    )
    show.add_argument(
        "--json",
        action="store_true",
        help="print one JSON object: the state, the refusals and the report of each page",
    )


def _show_json(path: str) -> dict[str, object]:
    from tether.project.core import Project  # noqa: PLC0415
    from tether.services.correction_commands import control_refusals  # noqa: PLC0415
    from tether.services.correction_evidence import report_dict  # noqa: PLC0415
    from tether.services.corrections import correction_state_name  # noqa: PLC0415

    Project.open(path)  # refuses what the other forms refuse, such as a newer schema version
    return {
        "project": path,
        "state": correction_state_name(path),
        "refusals": control_refusals(path),
        **{kind: report_dict(path, kind) for kind in REPORT_KINDS},
    }


def _show_text(path: str, data: dict[str, Any]) -> list[str]:
    lines = [f"{path}: the correction state is {data['state']}"]
    for action, refusal in data["refusals"].items():
        lines.append(f"  {action}: {'available' if refusal is None else 'off: ' + refusal}")
    for c in data["bleedthrough"]["conditions"]:
        factor = c["factor"]
        latest = (
            "no factor"
            if factor is None
            else (
                f"factor version {factor['version']}: α {_number(factor['alpha'])}, "
                f"{factor['source'] or 'no source'}, "
                f"{'confirmed' if factor['confirmed'] else 'not confirmed'}"
            )
        )
        lines.append(
            f"  {_label(c['condition_id'])}: estimated α {_number(c['estimate'])}; {latest}"
        )
    gamma = data["gamma"]
    for c in gamma["conditions"]:
        lines.append(
            f"  {_label(c['condition_id'])}: γ {_number(c['gamma'])} from {c['n_qualifying']} "
            f"molecules, {c['n_excluded']} excluded"
        )
    contributors = gamma["contributors"]
    excluded = sum(1 for c in contributors if not c["included"])
    lines.append(f"  γ contributors: {len(contributors)} rows, {excluded} excluded")
    failed = data["blocked"]["failed_conditions"]
    if failed:
        lines.append(f"  corrections unavailable for: {', '.join(_label(c) for c in failed)}")
    return lines


def run_correct_show(args: argparse.Namespace) -> int:
    """Handle ``tether correct show``; exit 2 when the project cannot be read."""
    try:
        data = _show_json(args.project)
    except (KeyError, OSError, ValueError) as exc:
        print(f"tether correct show: cannot read {args.project}: {exc}", file=sys.stderr)
        return 2
    if args.json:
        print(json.dumps(data, indent=2, allow_nan=False))
    else:
        print("\n".join(_show_text(args.project, data)))
    return 0


# --- tether correct report ------------------------------------------------------------------


def add_correct_report_parser(subparsers: argparse._SubParsersAction, summary: str) -> None:
    """Register ``tether correct report`` (the ``correct report`` service command)."""
    report = _form(
        subparsers,
        "report",
        summary,
        "Write the report of a review page: a JSON file and a PNG image beside it, the same "
        "files that the page writes. It never replaces the evidence of a stored approval. "
        "Exit codes: 0 written, 1 failed, 2 refused (nothing written).",
    )
    report.add_argument("kind", choices=REPORT_KINDS, help="the page of the report")
    report.add_argument(
        "-o",
        "--output",
        default=None,
        metavar="JSON",
        help="the .json file to write (default: a new file in the folder beside the project)",
    )
    factor = report.add_argument_group(
        "the factor of a decision",
        "Only for the bleedthrough page, and all four together: the factor that tether correct "
        "bleedthrough --report then confirms with this report as its evidence.",
    )
    factor.add_argument("--condition", default=None, help="the condition_id of the factor")
    factor.add_argument("--alpha", type=float, default=None, help="the bleedthrough factor α")
    factor.add_argument("--source", default=None, choices=FACTOR_SOURCES, help="the source of α")
    factor.add_argument("--reference", default=None, help="the reference of the source")


def correct_report_request(args: argparse.Namespace) -> CorrectReportRequest:
    """Build the ``correct report`` request from the parsed options."""
    return CorrectReportRequest(
        project=args.project,
        kind=args.kind,
        output=args.output,
        condition=args.condition,
        alpha=args.alpha,
        source=args.source or "",
        reference=args.reference or "",
    )


def run_correct_report(args: argparse.Namespace) -> int:
    """Handle ``tether correct report``; exit 2 on a refusal, 1 on a failed write."""
    code, result = _call(CORRECT_REPORT, correct_report_request(args))
    if result is not None:
        json_path, png = result.files
        print(f"{result.project}: wrote the {result.kind} report {json_path} and {png.name}")
    return code


# --- tether correct bleedthrough ------------------------------------------------------------


def add_correct_bleedthrough_parser(subparsers: argparse._SubParsersAction, summary: str) -> None:
    """Register ``tether correct bleedthrough`` (the ``correct bleedthrough`` service command)."""
    bt = _form(
        subparsers,
        "bleedthrough",
        summary,
        "Set the bleedthrough factor α of a condition with its source and reference, and "
        "confirm it, as Confirm factor does. The confirmation records the bleedthrough report "
        "as its evidence (alpha.confirm). Exit codes: 0 written, 1 failed, 2 refused.",
    )
    bt.add_argument("condition", help="the condition_id; give '' for molecules with none")
    bt.add_argument("--alpha", type=float, required=True, help="the bleedthrough factor α")
    bt.add_argument("--source", required=True, choices=FACTOR_SOURCES, help="the source of α")
    bt.add_argument(
        "--reference", default=None, help="the reference of the source, such as the sample"
    )
    bt.add_argument(
        "--report",
        default=None,
        metavar="JSON",
        help="the report that is the evidence: of this project, with this factor (default: "
        "write the bleedthrough report first)",
    )
    bt.add_argument(
        "--no-confirm",
        action="store_true",
        help="store the value with no confirmation",
    )
    bt.add_argument("--by", default=None, metavar="NAME", help=_BY_HELP)


def correct_bleedthrough_request(args: argparse.Namespace) -> CorrectBleedthroughRequest:
    """Build the ``correct bleedthrough`` request from the parsed options."""
    return CorrectBleedthroughRequest(
        project=args.project,
        condition=args.condition,
        alpha=args.alpha,
        source=args.source,
        reference=args.reference or "",
        report=args.report,
        confirm=not args.no_confirm,
        by=args.by,
    )


def run_correct_bleedthrough(args: argparse.Namespace) -> int:
    """Handle ``tether correct bleedthrough``; exit 2 on a refusal, 1 on a failed write."""
    code, result = _call(CORRECT_BLEEDTHROUGH, correct_bleedthrough_request(args))
    if result is not None:
        f = result.factor
        word = f"confirmed by {f.confirmed_by.name}" if f.confirmed_by else "not confirmed"
        print(
            f"{result.project}: bleedthrough factor of {_label(f.condition_id)}, version "
            f"{f.version}: α {f.alpha:.4g}, {f.source}, {word}; the correction state is "
            f"{result.state}"
        )
        if result.report is not None:
            print(f"  evidence: {result.report}")
        elif not result.changed:
            print("  nothing stored: this version has these values already")
            if result.recorded:
                print(f"  evidence of its confirmation: {', '.join(result.recorded)}")
        if result.missing:
            print(f"  still missing: {', '.join(_label(c) for c in result.missing)}")
    return code


# --- tether correct contributor -------------------------------------------------------------


def add_correct_contributor_parser(subparsers: argparse._SubParsersAction, summary: str) -> None:
    """Register ``tether correct contributor`` (the ``correct contributor`` service command)."""
    contributor = _form(
        subparsers,
        "contributor",
        summary,
        "Leave a molecule's bleach step out of γ with a reason, or take it back, as Exclude and "
        "Include do. The choice is stored by molecule key, so it holds for each row with that "
        "key. Exit codes: 0 written, 1 failed, 2 refused.",
    )
    contributor.add_argument("molecule", help="the molecule_key of the γ contributor")
    choice = contributor.add_mutually_exclusive_group(required=True)
    choice.add_argument("--exclude", metavar="REASON", help="leave it out of γ, for this reason")
    choice.add_argument("--include", action="store_true", help="take it back into γ")
    contributor.add_argument("--by", default=None, metavar="NAME", help=_BY_HELP)


def correct_contributor_request(args: argparse.Namespace) -> CorrectContributorRequest:
    """Build the ``correct contributor`` request from the parsed options."""
    return CorrectContributorRequest(
        project=args.project,
        molecule=args.molecule,
        include=args.include,
        reason=args.exclude or "",
        by=args.by,
    )


def run_correct_contributor(args: argparse.Namespace) -> int:
    """Handle ``tether correct contributor``; exit 2 on a refusal, 1 on a failed write."""
    code, result = _call(CORRECT_CONTRIBUTOR, correct_contributor_request(args))
    if result is not None:
        word = "included" if result.include else "excluded"
        if result.changed:
            done = "the estimate is computed again"
        elif result.resumed:
            done = "the choice was stored already, and its pending event is sent now"
        else:
            done = "nothing changed"
        print(
            f"{result.project}: γ contributor {result.molecule} {word}; {done}; the correction "
            f"state is {result.state}"
        )
        if result.rows > 1:
            print(f"  the choice holds for the {result.rows} rows that share this molecule key")
    return code


# --- tether correct override ----------------------------------------------------------------


def add_correct_override_parser(subparsers: argparse._SubParsersAction, summary: str) -> None:
    """Register ``tether correct override`` (the ``correct override`` service command)."""
    override = _form(
        subparsers,
        "override",
        summary,
        "Apply a manual α and γ with their source to a condition whose correction failed, as "
        "Enter α and γ does. Its molecules are then marked manual. Exit codes: 0 written, "
        "1 failed, 2 refused (nothing written).",
    )
    override.add_argument("condition", help="the condition_id of a condition that failed")
    override.add_argument("--gamma", type=float, required=True, help="the manual γ, above 0")
    override.add_argument(
        "--alpha",
        type=float,
        default=None,
        help="the manual α (default: keep the α of each molecule, where each has one)",
    )
    override.add_argument("--source", required=True, help="where the values come from")


def correct_override_request(args: argparse.Namespace) -> CorrectOverrideRequest:
    """Build the ``correct override`` request from the parsed options."""
    return CorrectOverrideRequest(
        project=args.project,
        condition=args.condition,
        gamma=args.gamma,
        alpha=args.alpha,
        source=args.source,
    )


def run_correct_override(args: argparse.Namespace) -> int:
    """Handle ``tether correct override``; exit 2 on a refusal, 1 on a failed write."""
    code, result = _call(CORRECT_OVERRIDE, correct_override_request(args))
    if result is not None:
        _print_pass(CORRECT_OVERRIDE, result)
    return code


# --- tether correct approve and tether correct apply ----------------------------------------


def add_correct_approve_parser(subparsers: argparse._SubParsersAction, summary: str) -> None:
    """Register ``tether correct approve`` (the ``correct approve`` service command)."""
    approve = _form(
        subparsers,
        "approve",
        summary,
        "Approve the factors as a frozen correction version, as Approve does: the state moves "
        "from GAMMA_REVIEW to CALIBRATION_APPROVED. Each condition records a gamma.approve "
        "approval with the gamma report. Exit codes: 0 approved, 1 failed, 2 refused.",
    )
    approve.add_argument(
        "--report",
        default=None,
        metavar="JSON",
        help="the report that is the evidence: of this project, with these factors (default: "
        "write the gamma report first)",
    )
    approve.add_argument("--by", default=None, metavar="NAME", help=_BY_HELP)


def correct_approve_request(args: argparse.Namespace) -> CorrectApproveRequest:
    """Build the ``correct approve`` request from the parsed options."""
    return CorrectApproveRequest(project=args.project, report=args.report, by=args.by)


def run_correct_approve(args: argparse.Namespace) -> int:
    """Handle ``tether correct approve``; exit 2 on a refusal, 1 on a failed write."""
    code, result = _call(CORRECT_APPROVE, correct_approve_request(args))
    if result is not None:
        print(
            f"{result.project}: approved the correction factors as version "
            f"{result.version.version} (evidence {result.report}); the correction state is "
            "CALIBRATION_APPROVED. Next: tether correct apply"
        )
    return code


def add_correct_apply_parser(subparsers: argparse._SubParsersAction, summary: str) -> None:
    """Register ``tether correct apply`` (the ``correct apply`` service command)."""
    apply = _form(
        subparsers,
        "apply",
        summary,
        "Apply the approved correction version, as Apply version does: write its frozen α and "
        "γ to the molecules. The state moves to CORRECTED_REVIEW. Exit codes: 0 applied, "
        "1 failed, 2 refused (nothing written).",
    )
    apply.add_argument(
        "--expected-version",
        type=int,
        default=None,
        metavar="N",
        help="refuse unless N is the approved version (default: apply the approved one)",
    )
    apply.add_argument("--by", default=None, metavar="NAME", help=_BY_HELP)


def correct_apply_request(args: argparse.Namespace) -> CorrectApplyRequest:
    """Build the ``correct apply`` request from the parsed options."""
    return CorrectApplyRequest(
        project=args.project, expected_version=args.expected_version, by=args.by
    )


def run_correct_apply(args: argparse.Namespace) -> int:
    """Handle ``tether correct apply``; exit 2 on a refusal, 1 on a failed write."""
    code, result = _call(CORRECT_APPLY, correct_apply_request(args))
    if result is not None:
        a = result.applied
        print(
            f"{result.project}: correction version {a.version} applied: {a.n_corrected} "
            f"corrected, {a.n_manual} manual, {a.n_apparent} at apparent E ({a.n_not_frozen} "
            f"not in the version); the correction state is {result.state}"
        )
    return code
