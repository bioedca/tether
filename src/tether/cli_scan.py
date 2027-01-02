# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""``tether scan``: fit an analysis set with several families and state counts (#937).

Two registered service commands of [`tether.services.scan`][] share the ``scan`` subcommand,
``run`` and ``retry``, with three of [`tether.services.scan_compare`][]: ``list``, ``report`` and
``select`` (#944). They share the parts of ``tether.cli_forms``.

``run`` and ``retry`` exit ``0`` when every fit is stored, ``1`` when a fit was not stored or the
command failed, ``2`` when the request was refused before any write, and ``3`` when the sidecar
was not available. The other three exit ``0``, ``1`` or ``2``. Only `argparse` and the service
modules, which import only the standard library, are imported here, so ``tether --version``
stays free of the HDF5 stack.
"""

from __future__ import annotations

import argparse
import dataclasses
import sys
from typing import TYPE_CHECKING, Any

from tether.cli_forms import add_by, add_form, add_json, run_form
from tether.services import (
    CommandFailed,
    RequestRefused,
    ScanRequest,
    ScanRetryRequest,
    SidecarUnavailable,
)
from tether.services import run as run_service
from tether.services.notices import apparent_e_warning
from tether.services.scan import FAMILIES
from tether.services.scan_compare import fit_document

if TYPE_CHECKING:  # pragma: no cover - typing only
    from collections.abc import Sequence

    from tether.services.scan import ScanResult, ScanRow
    from tether.services.scan_compare import (
        ComparedFit,
        FitListResult,
        FitReportResult,
        SelectFitResult,
    )

__all__ = [
    "add_scan_list_parser",
    "add_scan_report_parser",
    "add_scan_retry_parser",
    "add_scan_run_parser",
    "add_scan_select_parser",
    "run_scan_list",
    "run_scan_report",
    "run_scan_retry",
    "run_scan_run",
    "run_scan_select",
    "scan_retry_request",
    "scan_run_request",
]

_EXIT_CODES = (
    "Exit codes: 0 every fit stored, 1 a fit was not stored, 2 refused (nothing written), "
    "3 the sidecar was not available (nothing written)."
)


def _add_supervision(parser: argparse.ArgumentParser) -> None:
    """Add the sidecar options that ``tether idealize`` has."""
    parser.add_argument(
        "--max-restarts",
        type=int,
        default=None,
        metavar="N",
        help="restart a fit up to N times on a sidecar crash or timeout; default 3 (§11.2)",
    )
    parser.add_argument(
        "--sidecar-timeout",
        type=float,
        default=None,
        metavar="SECONDS",
        help="per-fit sidecar timeout in seconds (default 1800)",
    )
    parser.add_argument(
        "--sidecar-python",
        default=None,
        metavar="PATH",
        help="sidecar interpreter (default: $TETHER_SIDECAR_PYTHON)",
    )


def _supervision(args: argparse.Namespace) -> dict[str, Any]:
    return {
        "max_restarts": args.max_restarts,
        "sidecar_timeout": args.sidecar_timeout,
        "sidecar_python": args.sidecar_python,
    }


def _counts(text: str) -> tuple[int, ...]:
    try:
        return tuple(int(part) for part in text.split(","))
    except ValueError:
        raise argparse.ArgumentTypeError(
            f"{text!r} is not a list of state counts such as 1,2,3"
        ) from None


def add_scan_run_parser(subparsers: argparse._SubParsersAction, summary: str) -> None:
    """Register ``tether scan run`` (the ``scan run`` service command)."""
    run = add_form(
        subparsers,
        "scan run",
        summary,
        "Fit the latest frozen version of an analysis set once for each model family and state "
        "count, as one shared model or for each condition separately. Each fit is one stored "
        "job, and each finished fit is stored as a candidate with its score and settings. A "
        "scan replaces no model and no candidate, and chooses no active fit. The fits run in "
        "the tMAVEN sidecar; the command holds the project's lock while it runs.",
        _EXIT_CODES,
    )
    run.add_argument("analysis_set", help="the name or the id of the analysis set")
    run.add_argument(
        "--set-version",
        type=int,
        default=None,
        metavar="N",
        help="refuse unless N is the latest version of the set (default: use the latest)",
    )
    run.add_argument(
        "--each-condition",
        action="store_true",
        help="fit each condition separately (default: one shared model of the whole version)",
    )
    run.add_argument(
        "--condition",
        action="append",
        default=None,
        dest="conditions",
        metavar="NAME",
        help=(
            "with --each-condition, fit only this condition: its label, its condition id or "
            "its condition group (repeat for more; default: every condition)"
        ),
    )
    run.add_argument(
        "--family",
        action="append",
        default=None,
        dest="families",
        choices=FAMILIES,
        help=f"a model family to fit (repeat for more; default: {FAMILIES[0]})",
    )
    run.add_argument(
        "--nstates",
        type=_counts,
        default="1,2,3,4",
        metavar="LIST",
        help="the state counts to fit, comma-separated (default 1,2,3,4)",
    )
    run.add_argument(
        "--set",
        action="append",
        default=None,
        dest="settings",
        metavar="NAME=VALUE",
        help="change one setting of the fits, for example nrestarts=10 (repeat for more)",
    )
    run.add_argument(
        "--seed",
        type=int,
        default=None,
        metavar="N",
        help="seed every fit (default: draw one seed; each candidate stores it)",
    )
    _add_supervision(run)


def scan_run_request(args: argparse.Namespace) -> ScanRequest:
    """Build the ``scan run`` request from the parsed options."""
    given = {"families": tuple(args.families)} if args.families else {}
    return ScanRequest(
        project=args.project,
        analysis_set=args.analysis_set,
        version=args.set_version,
        scope="condition" if args.each_condition else "version",
        conditions=tuple(args.conditions or ()),
        nstates=args.nstates,
        settings=tuple(args.settings or ()),
        seed=args.seed,
        **given,
        **_supervision(args),
    )


def add_scan_retry_parser(subparsers: argparse._SubParsersAction, summary: str) -> None:
    """Register ``tether scan retry`` (the ``scan retry`` service command)."""
    retry = add_form(
        subparsers,
        "scan retry",
        summary,
        "Run again the fits of scans that failed, were cancelled or interrupted, or did not "
        "start, each with its stored settings and seed.",
        _EXIT_CODES,
    )
    retry.add_argument(
        "--job",
        action="append",
        default=None,
        dest="jobs",
        metavar="ID",
        help="run only this job, by its id or the first characters of it (default: all of them)",
    )
    _add_supervision(retry)


def scan_retry_request(args: argparse.Namespace) -> ScanRetryRequest:
    """Build the ``scan retry`` request from the parsed options."""
    return ScanRetryRequest(project=args.project, jobs=tuple(args.jobs or ()), **_supervision(args))


def _row_text(row: ScanRow) -> str:
    v = row.values
    mark = f", {row.parity}" if row.parity else ""  # PRD §7.4
    if v["model_id"] is None:
        return f"  {row.condition}, {v['model']}, {v['nstates']} states: {v['score_type']}{mark}"
    score = "no score" if v["score"] is None else f"{v['score']:.6g}"
    best = ", best" if v["best"] else ""
    return (
        f"  {v['model_id']}: {row.condition}, {v['nstates_fit']} states, "
        f"{score} ({v['score_type']}){best}, {v['n_molecules']} molecules, "
        f"{v['seconds']:.1f} s{mark}"
    )


def _invoke(request: ScanRequest | ScanRetryRequest) -> int:
    command = request.COMMAND
    try:
        result: ScanResult = run_service(request)
    except SidecarUnavailable as exc:
        print(f"tether {command}: {exc}", file=sys.stderr)
        return 3
    except RequestRefused as exc:
        print(f"tether {command}: {exc}", file=sys.stderr)
        return 2
    except CommandFailed as exc:
        print(f"tether {command}: {exc}", file=sys.stderr)
        return 1
    stored = len(result.fits) - len(result.failed)
    if stored:  # as tether idealize warns: the fits read apparent E (#933)
        print(f"  warning: {apparent_e_warning()}.", file=sys.stderr)
    print(f"{result.project}: {stored} of {len(result.fits)} fits stored")
    for row in result.rows:
        print(_row_text(row))
    for condition, reason in result.skipped:
        print(f"  skipped {condition}: {reason}")
    for fit in result.failed:
        reason = f": {fit.error}" if fit.error else ""
        print(
            f"tether {command}: {fit.request.name} {fit.state} (job {fit.job_id[:12]}){reason}",
            file=sys.stderr,
        )
    return 1 if result.failed else 0


def run_scan_run(args: argparse.Namespace) -> int:
    """Handle ``tether scan run``: exit 0, 1, 2 or 3, as the module docstring says."""
    return _invoke(scan_run_request(args))


def run_scan_retry(args: argparse.Namespace) -> int:
    """Handle ``tether scan retry``: the exit codes are those of ``tether scan run``."""
    return _invoke(scan_retry_request(args))


# --- the candidates and the active fit (#939, #944) ----------------------------------------------


def add_scan_list_parser(subparsers: argparse._SubParsersAction, summary: str) -> None:
    """Register ``tether scan list`` (the ``scan list`` service command)."""
    text = (
        "List the stored scan candidates of an analysis set, or of each set. A candidate has a "
        "rank only among the fits with the same version, condition, family, score and data."
    )
    listed = add_form(subparsers, "scan list", summary, text)
    listed.add_argument("analysis_set", nargs="?", help="the name or the id of the analysis set")
    add_json(listed)


def _add_part(parser: argparse.ArgumentParser) -> None:
    """Add the options that name one version and one condition of it."""
    parser.add_argument(
        "--set-version",
        type=int,
        default=None,
        dest="version",
        metavar="N",
        help="refuse unless N is the latest version of the set (default: use the latest)",
    )
    parser.add_argument(
        "--condition",
        default=None,
        metavar="NAME",
        help=(
            "the fits of this condition, by its label, its condition id or its condition group "
            "(default: the fits of the whole version)"
        ),
    )


def add_scan_report_parser(subparsers: argparse._SubParsersAction, summary: str) -> None:
    """Register ``tether scan report`` (the ``scan report`` service command)."""
    text = (
        "Write the comparison of the scan candidates of one version, or of one condition of it, "
        "to a JSON report and a PNG image beside it, and select none. A file that is there is "
        "never replaced: the report then gets the next free name."
    )
    report = add_form(subparsers, "scan report", summary, text)
    report.add_argument("analysis_set", help="the name or the id of the analysis set")
    report.add_argument(
        "-o",
        "--output",
        required=True,
        dest="report",
        metavar="FILE",
        help="the report to write (.json); a PNG image goes beside it",
    )
    _add_part(report)
    add_json(report)


def add_scan_select_parser(subparsers: argparse._SubParsersAction, summary: str) -> None:
    """Register ``tether scan select`` (the ``scan select`` service command)."""
    text = (
        "Make one scan candidate the active fit of a version, or of one condition of it. This "
        "records that a person approved the step fit.select (ADR-0102), with the comparison of "
        "the fits as the evidence. A stale candidate is refused."
    )
    select = add_form(subparsers, "scan select", summary, text)
    select.add_argument("analysis_set", help="the name or the id of the analysis set")
    select.add_argument("candidate", help="the name of the candidate (tether scan list)")
    select.add_argument(
        "--report",
        required=True,
        metavar="FILE",
        help=(
            "the report to write as the evidence (.json), with a PNG image beside it; a file that "
            "is there is not replaced"
        ),
    )
    _add_part(select)
    add_by(select)
    add_json(select)


def _fit_lines(fits: Sequence[ComparedFit]) -> list[str]:
    """Return one line for each fit, under one line for each context."""
    contexts: dict[Any, list[ComparedFit]] = {}
    for fit in fits:
        contexts.setdefault(fit.context, []).append(fit)
    alike = [dataclasses.replace(context, data="") for context in contexts]
    lines = []
    for (context, members), base in zip(contexts.items(), alike, strict=True):
        clip = "" if context.clip is None else f", clip {context.clip[0]:g} to {context.clip[1]:g}"
        # Two groups that differ only in the data: a trace changed between the fits.
        data = f", data {context.data[:12]}" if alike.count(base) > 1 else ""
        where = f"condition {context.part_label}" if context.part else "whole version"
        lines.append(f"  {where}, {context.family} ({context.score_type}){clip}{data}")
        for fit in members:
            score = "no score" if fit.score is None else f"{fit.score:.6g}"
            place = f"not ranked: {fit.unranked}" if fit.rank is None else f"rank {fit.rank}"
            marks = [m for m in (fit.parity, "ACTIVE" if fit.active else None) if m]
            marks += [f"stale: {'; '.join(fit.stale)}"] if fit.stale else []
            lines.append(
                "    " + ", ".join([f"{fit.name}: {fit.nstates} states", score, place, *marks])
            )
    return lines


def _list_document(result: FitListResult) -> dict[str, Any]:
    return {
        "fits": [
            {
                **fit_document(fit),
                "analysis_set": result.set_names.get(fit.candidate.set_id),
                "set_id": fit.candidate.set_id,
                "version": fit.candidate.version,
                "condition": fit.candidate.part.key,
                "condition_label": fit.candidate.part.label,
                "active": fit.active,
            }
            for fit in result.fits
        ]
    }


def _list_lines(result: FitListResult) -> list[str]:
    versions: dict[tuple[str, int], list[ComparedFit]] = {}
    for fit in result.fits:
        versions.setdefault((fit.candidate.set_id, fit.candidate.version), []).append(fit)
    lines = []
    for (set_id, version), fits in versions.items():
        name = result.set_names.get(set_id, set_id)
        lines += [f"{name}, version {version}: {len(fits)} candidate(s)", *_fit_lines(fits)]
    return lines or [f"{result.project} has no scan candidate"]


def run_scan_list(args: argparse.Namespace) -> int:
    """Handle ``tether scan list``: exit 0, 1 or 2."""
    return run_form(args, _list_document, _list_lines)


def _report_document(result: FitReportResult) -> dict[str, Any]:
    return {"report": str(result.report), "fits": [fit_document(fit) for fit in result.fits]}


def _report_lines(result: FitReportResult) -> list[str]:
    return [*_fit_lines(result.fits), f"Report: {result.report}"]


def run_scan_report(args: argparse.Namespace) -> int:
    """Handle ``tether scan report``: exit 0, 1 or 2."""
    return run_form(args, _report_document, _report_lines)


def _select_document(result: SelectFitResult) -> dict[str, Any]:
    active = result.active
    return {
        "active": active.candidate,
        "set_id": active.set_id,
        "version": active.version,
        "condition": active.part,
        "by": active.approval.actor,
        "report": str(result.report),
        "fits": [fit_document(fit) for fit in result.fits],
    }


def _select_lines(result: SelectFitResult) -> list[str]:
    active = result.active
    return [
        f"{result.project}: the active fit is {active.candidate}, "
        f"selected by {active.approval.actor}",
        *_fit_lines(result.fits),
        f"Report: {result.report}",
    ]


def run_scan_select(args: argparse.Namespace) -> int:
    """Handle ``tether scan select``: exit 0, 1 or 2."""
    return run_form(args, _select_document, _select_lines)
