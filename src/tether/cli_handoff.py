# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""``tether hand-off`` and ``tether return-leg``: the standalone-tMAVEN round trip (#1704).

The command-line routes of the two registered service commands of
[`tether.services.handoff`][], which run the functions the application's **Hand-off** menu
runs (the parity rule, PRD §7.11):

* ``tether hand-off PROJECT -o SMD`` writes the molecules of a project to an SMD file that
  the standalone tMAVEN window opens ([`hand_off`][tether.services.handoff.hand_off]). It
  reads the project and changes nothing in it.
* ``tether return-leg PROJECT SMD`` prints what the file tMAVEN saved would change: the
  window and the class of each matched trace and the returning model
  ([`preview_return_leg`][tether.services.handoff.preview_return_leg]). With ``--apply`` it
  writes the changes that ``--windows``, ``--classes`` and ``--idealization`` name
  ([`apply_return_leg`][tether.services.handoff.apply_return_leg]), as the application
  writes what a person accepts in its reconcile prompt.

Exit codes: 0 done, 1 the command ran and failed, 2 refused (nothing written). Only
`argparse` is imported at module level, so ``tether --version`` stays free of the imaging
stack.
"""

from __future__ import annotations

import argparse
import sys
from typing import TYPE_CHECKING

from tether.services import CommandFailed, RequestRefused
from tether.services import run as run_service
from tether.services.handoff import (
    ALL,
    HandOffRequest,
    HandOffResult,
    ReturnLegRequest,
    ReturnLegResult,
)

if TYPE_CHECKING:
    from tether.project.handoff import AppliedReconcile, ReconcileReport, TraceReconcile

__all__ = [
    "add_hand_off_parser",
    "add_return_leg_parser",
    "hand_off_request",
    "return_leg_request",
    "run_hand_off",
    "run_return_leg",
]

#: How many unmatched rows of a return leg the report names before it counts the rest.
_ROWS_SHOWN = 10


# --- tether hand-off --------------------------------------------------------------------


def add_hand_off_parser(subparsers: argparse._SubParsersAction, summary: str) -> None:
    """Register the ``hand-off`` subcommand (the outbound SMD of the tMAVEN round trip)."""
    hand = subparsers.add_parser(
        "hand-off",
        help=summary,
        description=(
            "Write the molecules of a project to an SMD file that the standalone tMAVEN "
            "window opens: the intensity traces, and the analysis window and class of each "
            "molecule. The project is read and not changed. The Hand-off menu of the "
            "application runs the same function. Exit codes: 0 written, 1 the write failed, "
            "2 refused (nothing written)."
        ),
    )
    hand.add_argument("project", help="the .tether project to hand off")
    hand.add_argument(
        "-o", "--output", required=True, metavar="SMD", help="the SMD file to write (.hdf5)"
    )
    hand.add_argument(
        "--molecule",
        action="append",
        default=None,
        metavar="KEY",
        help="a molecule_key to hand off; give it once for each (default: every molecule)",
    )
    hand.add_argument(
        "--overwrite",
        action="store_true",
        help="write into an SMD file that exists, replacing its dataset",
    )


def hand_off_request(args: argparse.Namespace) -> HandOffRequest:
    """Build the ``hand-off`` request from the parsed options."""
    return HandOffRequest(
        project=args.project,
        output=args.output,
        molecules=tuple(args.molecule or ()),
        overwrite=args.overwrite,
    )


def run_hand_off(args: argparse.Namespace) -> int:
    """Handle ``tether hand-off``; exit 2 on a refused request, 1 on a failed write."""
    from tether.cli import _warn_conflict_copies  # noqa: PLC0415, PLC2701 - one escaping rule

    try:
        result: HandOffResult = run_service(hand_off_request(args))
    except RequestRefused as exc:
        print(f"tether hand-off: {exc}", file=sys.stderr)
        return 2
    except CommandFailed as exc:
        print(f"tether hand-off: {exc}", file=sys.stderr)
        return 1
    manifest = result.manifest
    print(
        f"{manifest.path}: {manifest.n_molecules} molecule(s) of {result.project}, "
        f"{manifest.intensity_quantity} intensities"
    )
    if manifest.unclassed:
        print(
            f"  class 0 for {len(manifest.unclassed)} molecule(s) whose category is not on "
            "the list of their condition"
        )
    _warn_conflict_copies(result.project)  # §5.4, escaped in tether.cli
    return 0


# --- tether return-leg ------------------------------------------------------------------


def add_return_leg_parser(subparsers: argparse._SubParsersAction, summary: str) -> None:
    """Register the ``return-leg`` subcommand (read, and apply, a tMAVEN return leg)."""
    ret = subparsers.add_parser(
        "return-leg",
        help=summary,
        description=(
            "Read the SMD file that standalone tMAVEN saved, match each returning trace to "
            "its molecule by its intensities and print each window and class change. With "
            "--apply, write the changes that --windows, --classes and --idealization name, as "
            "the reconcile prompt of the application writes what a person accepts. Exit "
            "codes: 0 read (and written with --apply), 1 the read or the write failed, "
            "2 refused (nothing written)."
        ),
    )
    ret.add_argument("project", help="the .tether project the molecules were handed off from")
    ret.add_argument("smd", help="the SMD file that tMAVEN saved (.hdf5)")
    ret.add_argument("--model", default=None, help="the tMAVEN model file that came back with it")
    ret.add_argument(
        "--model-name",
        default=None,
        metavar="NAME",
        help="the name of the idealization that --idealization writes (default: tmaven-import)",
    )
    ret.add_argument(
        "--apply",
        action="store_true",
        help="write the changes that --windows, --classes and --idealization name",
    )
    ret.add_argument(
        "--windows",
        action="append",
        default=None,
        metavar="ID",
        help=f"a molecule_id whose window change to write, or {ALL}; give it once for each",
    )
    ret.add_argument(
        "--classes",
        action="append",
        default=None,
        metavar="ID",
        help=f"a molecule_id whose class change to write, or {ALL}; give it once for each",
    )
    ret.add_argument(
        "--idealization",
        action="store_true",
        help="write the model of --model as a new idealization of the project",
    )


def return_leg_request(args: argparse.Namespace) -> ReturnLegRequest:
    """Build the ``return-leg`` request from the parsed options."""
    return ReturnLegRequest(
        project=args.project,
        smd=args.smd,
        model=args.model,
        model_name=args.model_name,
        apply=args.apply,
        windows=tuple(args.windows or ()),
        classes=tuple(args.classes or ()),
        idealization=args.idealization,
    )


def _rows(rows: list[int]) -> str:
    shown = ", ".join(str(r) for r in rows[:_ROWS_SHOWN])
    more = len(rows) - _ROWS_SHOWN
    return shown + (f" and {more} more" if more > 0 else "")


def _class_line(trace: TraceReconcile) -> str:
    change = trace.class_change
    assert change is not None  # only class changes reach here
    if not change.applicable:
        return (
            f"  class {trace.molecule_id}: class {change.returned_class} is not on the list of "
            "its condition, so it is not written"
        )
    return (
        f"  class {trace.molecule_id}: {change.store_category!r} -> "
        f"{change.proposed_category!r} (class {change.returned_class})"
    )


def _format_report(report: ReconcileReport, project: object) -> list[str]:
    """Return the lines ``tether return-leg`` prints for the preview ``report``."""
    unmatched = (
        f", {report.n_unmatched} not matched (row {_rows(report.unmatched_returned)})"
        if report.unmatched_returned
        else ""
    )
    lines = [
        f"{report.smd_path}: {report.n_matched} returning trace(s) matched to molecules of "
        f"{project}{unmatched}"
    ]
    for trace in report.window_changes:
        change = trace.window_change
        assert change is not None
        lines.append(
            f"  window {trace.molecule_id}: frames {change.old[0]}-{change.old[1]} -> "
            f"{change.new[0]}-{change.new[1]}"
        )
    lines.extend(_class_line(trace) for trace in report.class_changes)
    if report.model_path is not None:
        lines.append(
            f"  model {report.model_path.name}: {report.imported_model_type}, "
            f"{report.imported_nstates} state(s), written as {report.model_name!r} "
            "with --idealization"
        )
    return lines


def _format_applied(applied: AppliedReconcile) -> list[str]:
    """Return the lines ``tether return-leg --apply`` prints for what it wrote."""
    parts = [
        f"{len(applied.windows_applied)} window(s)",
        f"{len(applied.classes_applied)} class(es)",
    ]
    if applied.idealization_written is not None:
        parts.append(f"the idealization {applied.idealization_written!r}")
    lines = ["written: " + ", ".join(parts)]
    if applied.idealization_kept is not None:
        lines.append(
            f"  kept: the idealization {applied.idealization_kept!r}, which the project "
            "already held as this same model"
        )
    if applied.classes_deferred:
        lines.append(
            f"  not written: {len(applied.classes_deferred)} class(es) not on the list of "
            "their condition"
        )
    if applied.import_unfit_dropped:
        lines.append(
            f"  left out of the idealization: {len(applied.import_unfit_dropped)} trace(s) "
            "that tMAVEN did not fit"
        )
    if applied.stale_after:
        lines.append(
            f"  stale: the idealizations of {len(applied.stale_after)} molecule(s) whose "
            "window changed"
        )
    return lines


def run_return_leg(args: argparse.Namespace) -> int:
    """Handle ``tether return-leg``; exit 2 on a refused request, 1 on a failed read or write."""
    from tether.cli import _warn_conflict_copies  # noqa: PLC0415, PLC2701 - one escaping rule

    try:
        result: ReturnLegResult = run_service(return_leg_request(args))
    except RequestRefused as exc:
        print(f"tether return-leg: {exc}", file=sys.stderr)
        return 2
    except CommandFailed as exc:
        print(f"tether return-leg: {exc}", file=sys.stderr)
        return 1
    from tether.project.batch import _printable  # noqa: PLC0415, PLC2701 - one escaping rule

    # The model type, the categories and the file names come from files that tMAVEN or
    # the person wrote, so each line is escaped where it is not printable.
    for line in _format_report(result.report, result.project):
        print(_printable(line))
    if result.applied is not None:
        for line in _format_applied(result.applied):
            print(_printable(line))
    elif (
        result.report.window_changes
        or result.report.class_changes
        or (result.report.model_path is not None)
    ):
        print(
            "nothing written; name the changes with --windows, --classes or --idealization "
            "and pass --apply"
        )
    _warn_conflict_copies(result.project)  # §5.4, escaped in tether.cli
    return 0
