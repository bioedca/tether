# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""``tether plot``: a saved plot composition to PDF, SVG or PNG (#659, FR-PLOT).

The route of the registered service command ``plot`` of [`tether.services.exports`][], which
draws the composition as the Analyze section does and writes it through the same export call.
Exit codes: ``0`` written, ``1`` failed, ``2`` refused.

Only `argparse` and the service modules, which import only the standard library, are imported
here, so ``tether --version`` stays free of the HDF5 stack and of Matplotlib. No Qt module is
imported at all, so the command runs with no display.
"""

from __future__ import annotations

import argparse
import sys
from typing import TYPE_CHECKING

from tether.services import CommandFailed, PlotRequest, RequestRefused
from tether.services import run as run_service

if TYPE_CHECKING:  # pragma: no cover - typing only
    from tether.services import PlotResult

__all__ = ["PLOT_FORMATS", "add_plot_parser", "plot_request", "plot_warnings", "run_plot"]

#: The formats of ``--format``. A literal here, so that building the parser imports no
#: Matplotlib; a test compares it with
#: [`DEFAULT_PLOT_FORMATS`][tether.analysis.plot_export.DEFAULT_PLOT_FORMATS].
PLOT_FORMATS: tuple[str, ...] = ("pdf", "svg", "png")


def add_plot_parser(subparsers: argparse._SubParsersAction, summary: str) -> None:
    """Register the ``plot`` subcommand."""
    plot = subparsers.add_parser(
        "plot",
        help=summary,
        description=(
            "Draw a plot composition that the Analyze section or tether save-composition "
            "saved, and write the figure with its provenance file. The figure is the one "
            "that Export figure of the application writes. Exit codes: 0 written, 1 failed, "
            "2 refused (nothing written)."
        ),
    )
    plot.add_argument("composition", help="the composition file to draw")
    plot.add_argument(
        "project",
        nargs="?",
        default=None,
        help="the .tether project to draw, in place of the one that the composition names",
    )
    plot.add_argument(
        "-o",
        "--output",
        required=True,
        metavar="FILE",
        help="the figure file to write; its ending .pdf, .svg or .png is the format",
    )
    plot.add_argument(
        "--format",
        action="append",
        choices=PLOT_FORMATS,
        default=None,
        help="a format to write, for an output name with no ending; give it once for each",
    )
    plot.add_argument(
        "--data-csv",
        action="store_true",
        help="also write the numbers behind the figure as CSV files (always with --set)",
    )
    plot.add_argument(
        "--set",
        default=None,
        metavar="SET",
        help=(
            "draw a frozen version of this analysis set of the project, by its name or id, "
            "and store a result snapshot in the project"
        ),
    )
    plot.add_argument(
        "--set-version",
        type=int,
        default=None,
        metavar="N",
        help="with --set: the version of the set (default: the latest)",
    )
    plot.add_argument(
        "--by",
        default=None,
        metavar="NAME",
        help="with --set: who saves the result (default: your operating-system login name)",
    )
    plot.add_argument("--force", action="store_true", help="replace files that exist")


def plot_request(args: argparse.Namespace) -> PlotRequest:
    """Build the ``plot`` request from the parsed options."""
    return PlotRequest(
        composition=args.composition,
        output=args.output,
        project=args.project,
        formats=tuple(args.format or ()),
        data_csv=args.data_csv,
        analysis_set=args.set,
        set_version=args.set_version,
        by=args.by,
        overwrite=args.force,
    )


def _report(result: PlotResult) -> list[str]:
    """Return the lines for stdout: the files, then what each series drew."""
    files, outcome = result.files, result.outcome
    paths = [*files.paths.values(), *files.data_paths.values(), files.provenance_path]
    lines = [f"Wrote {path}" for path in paths]
    lines.append(f"  {outcome.plot_id} of {result.composition.project_path}")
    badges = {entry.label: entry.badge() for entry in outcome.staleness}
    units = {
        entry.label: "in frames" if entry.dt is None else f"{entry.dt:g} s per frame"
        for entry in outcome.frame_times
    }
    models = {fit.label: f"model {fit.text()}" for fit in outcome.fits}
    for entry in outcome.molecules:
        parts = [f"{len(entry.molecule_ids)} molecule(s) read", badges.get(entry.label)]
        parts += [units.get(entry.label), result.rules.get(entry.label), models.get(entry.label)]
        lines.append(f"  series {entry.label}: {', '.join(p for p in parts if p)}")
    if (saved := result.snapshot) is not None:
        lines.append(
            f"  result snapshot {saved.version}, of version {saved.set_version} of the analysis "
            f"set {saved.set_id}"
        )
    return lines


def plot_warnings(_request: PlotRequest, result: PlotResult) -> list[str]:
    """Return the ``warning:`` lines of a ``plot`` command, for it and for a recipe (#2561)."""
    from tether.services.exports import left_behind_text  # noqa: PLC0415

    left = left_behind_text(result.files.stem, result.left_behind)
    warnings = [result.refit, *result.outcome.warnings, left]
    return [f"  warning: {w}" for w in warnings if w]


def run_plot(args: argparse.Namespace) -> int:
    """Handle ``tether plot``; exit 2 on a refused request, 1 on a plot that failed."""
    from tether.cli import (  # noqa: PLC0415, PLC2701 - one escaping rule
        _print_result_warnings,
        _printable_lines,
        _warn_apparent_e,
        _warn_conflict_copies,
    )
    from tether.services.plots import APPARENT_E_PLOTS  # noqa: PLC0415

    try:
        request = plot_request(args)
        result: PlotResult = run_service(request)
    except (RequestRefused, CommandFailed) as exc:
        print(*_printable_lines([f"tether plot: {exc}"]), file=sys.stderr)
        return 2 if isinstance(exc, RequestRefused) else 1
    print("\n".join(_printable_lines(_report(result))))
    _print_result_warnings(request, result)
    _warn_conflict_copies(result.composition.project_path)
    if result.outcome.plot_id in APPARENT_E_PLOTS and result.composition.efficiency != "corrected":
        _warn_apparent_e()
    return 0
