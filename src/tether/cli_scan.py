# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""``tether scan``: fit an analysis set with several families and state counts (#937).

Two registered service commands of [`tether.services.scan`][] share the ``scan`` subcommand:
``run`` and ``retry``. Each form's parser names its command in the namespace attribute
[`SCAN_ROUTE`][], so ``tether.cli.main`` runs the route of that command.

Both exit ``0`` when every fit is stored, ``1`` when a fit was not stored or the command
failed, ``2`` when the request was refused before any write, and ``3`` when the sidecar was
not available. Only `argparse` and the service modules, which import only the standard
library, are imported here, so ``tether --version`` stays free of the HDF5 stack.
"""

from __future__ import annotations

import argparse
import sys
from typing import TYPE_CHECKING, Any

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

if TYPE_CHECKING:  # pragma: no cover - typing only
    from tether.services.scan import ScanResult, ScanRow

__all__ = [
    "SCAN_ROUTE",
    "add_scan_retry_parser",
    "add_scan_run_parser",
    "run_scan_retry",
    "run_scan_run",
    "scan_retry_request",
    "scan_run_request",
]

#: The namespace attribute that names the registered command of a ``scan`` form.
SCAN_ROUTE = "scan_service_command"

_EXIT_CODES = (
    "Exit codes: 0 every fit stored, 1 a fit was not stored, 2 refused (nothing written), "
    "3 the sidecar was not available (nothing written)."
)


def _form(
    subparsers: argparse._SubParsersAction, name: str, summary: str, description: str
) -> argparse.ArgumentParser:
    existing = subparsers.choices.get("scan")
    if existing is None:
        text = "fit an analysis set with several model families and state counts"
        existing = subparsers.add_parser("scan", help=text, description=f"{text.capitalize()}.")
        existing.add_subparsers(dest="scan_action", metavar="<action>", required=True)
    forms = next(
        a
        for a in existing._actions  # noqa: SLF001 - argparse has no public accessor
        if isinstance(a, argparse._SubParsersAction)  # noqa: SLF001
    )
    parser = forms.add_parser(name, help=summary, description=f"{description} {_EXIT_CODES}")
    parser.set_defaults(**{SCAN_ROUTE: f"scan {name}"})
    parser.add_argument("project", help="the .tether project")
    return parser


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
    run = _form(
        subparsers,
        "run",
        summary,
        "Fit the latest frozen version of an analysis set once for each model family and state "
        "count, as one shared model or for each condition separately. Each fit is one stored "
        "job, and each finished fit is stored as a candidate with its score and settings. A "
        "scan replaces no model and no candidate, and chooses no active fit. The fits run in "
        "the tMAVEN sidecar; the command holds the project's lock while it runs.",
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
    retry = _form(
        subparsers,
        "retry",
        summary,
        "Run again the fits of scans that failed, were cancelled or interrupted, or did not "
        "start, each with its stored settings and seed.",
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
