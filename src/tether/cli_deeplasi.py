# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""``tether deeplasi-import``: a project from a folder of Deep-LASI files (#1704).

The command-line route of the registered service command ``deeplasi-import`` of
[`tether.services.deeplasi`][]. It runs the functions that the application's **New project
from Deep-LASI data** wizard runs (the parity rule, PRD §7.11): it discovers the
acquisitions of a folder and imports each that can be imported, with the plan the wizard
proposes and its one-project layout, without re-extraction.

Exit codes: 0 every acquisition that can be imported was imported, 1 at least one failed,
2 refused (nothing written). Only `argparse` is imported at module level, so
``tether --version`` stays free of the imaging stack.
"""

from __future__ import annotations

import argparse
import sys

from tether.services import CommandFailed, RequestRefused
from tether.services import run as run_service
from tether.services.deeplasi import (
    ANALYSIS_ONLY,
    RECONSTRUCT,
    SKIP,
    DeepLasiImportRequest,
    DeepLasiImportResult,
    ImportedAcquisition,
)

__all__ = [
    "add_deeplasi_import_parser",
    "deeplasi_import_request",
    "deeplasi_import_warnings",
    "run_deeplasi_import",
]


def add_deeplasi_import_parser(subparsers: argparse._SubParsersAction, summary: str) -> None:
    """Register the ``deeplasi-import`` subcommand."""
    imp = subparsers.add_parser(
        "deeplasi-import",
        help=summary,
        description=(
            "Make a project from a folder of Deep-LASI files, without re-extraction. Each "
            "acquisition with a movie and a .mat is reconstructed into the output project. "
            "Each other one with an SMD or a .txt is imported analysis-only into KEY.tether "
            "beside it. The Deep-LASI wizard of the application runs the same functions. Exit "
            "codes: "
            "0 every acquisition that can be imported was imported, 1 at least one failed, "
            "2 refused (nothing written)."
        ),
    )
    imp.add_argument("folder", help="the folder of Deep-LASI files")
    imp.add_argument(
        "-o",
        "--output",
        required=True,
        metavar="PROJECT",
        help="the .tether project the reconstructions go into",
    )
    imp.add_argument("--recursive", action="store_true", help="read the sub-folders too")
    imp.add_argument("--overwrite", action="store_true", help="replace a project that exists")


def deeplasi_import_request(args: argparse.Namespace) -> DeepLasiImportRequest:
    """Build the ``deeplasi-import`` request from the parsed options."""
    return DeepLasiImportRequest(
        folder=args.folder,
        output=args.output,
        recursive=args.recursive,
        overwrite=args.overwrite,
    )


def _line(entry: ImportedAcquisition) -> str:
    """One line of the report for one acquisition."""
    if entry.mode == SKIP:
        return f"{entry.key}: skipped: {entry.reason}"
    if not entry.ok:
        return f"{entry.key}: failed: {entry.error}"
    if entry.kept:
        return f"{entry.key}: already in {entry.output}, kept"
    if entry.mode == RECONSTRUCT:
        done = "appended to" if entry.appended else "reconstructed into"
        return (
            f"{entry.key}: {done} {entry.output}, {entry.n_molecules} molecule(s), "
            f".{entry.coordinate_source} coordinates"
        )
    assert entry.mode == ANALYSIS_ONLY
    return (
        f"{entry.key}: imported analysis-only into {entry.output}, {entry.n_molecules} molecule(s)"
    )


def deeplasi_import_warnings(
    _request: DeepLasiImportRequest, result: DeepLasiImportResult
) -> list[str]:
    """Return the ``warning:`` lines that a recipe step prints on stderr (#2561).

    The command alone prints the same texts in its report on stdout, each below the line of its
    acquisition. A recipe prints no report, so each line names the acquisition.
    """
    return [f"  warning: {a.key}: {text}" for a in result.acquisitions for text in a.warnings]


def _format(result: DeepLasiImportResult) -> list[str]:
    """Return the report of ``tether deeplasi-import``, each line escaped where not printable."""
    from tether.project.batch import _printable  # noqa: PLC0415, PLC2701 - one escaping rule

    lines = [
        f"{result.folder}: {result.n_imported} acquisition(s) imported, {result.n_failed} "
        f"failed, {result.n_skipped} skipped"
    ]
    for entry in result.acquisitions:
        lines.append("  " + _line(entry))
        lines.extend(f"    warning: {warning}" for warning in entry.warnings)
    lines.extend(
        f"  not imported: {path} (an SMD that matches no acquisition)" for path in result.unpaired
    )
    if result.ignored:
        lines.append(f"  ignored: {len(result.ignored)} file(s) of no Deep-LASI role")
    return [_printable(line) for line in lines]


def run_deeplasi_import(args: argparse.Namespace) -> int:
    """Handle ``tether deeplasi-import``; exit 2 if it refused, 1 if an acquisition failed."""
    try:
        result: DeepLasiImportResult = run_service(deeplasi_import_request(args))
    except RequestRefused as exc:
        print(f"tether deeplasi-import: {exc}", file=sys.stderr)
        return 2
    except CommandFailed as exc:
        print(f"tether deeplasi-import: {exc}", file=sys.stderr)
        return 1
    for line in _format(result):
        print(line)
    from tether.cli import _warn_conflict_copies  # noqa: PLC0415, PLC2701 - one escaping rule

    for project in dict.fromkeys(a.output for a in result.acquisitions if a.ok and a.output):
        _warn_conflict_copies(project)  # §5.4, escaped in tether.cli
    if result.n_failed:
        print(
            f"tether deeplasi-import: {result.n_failed} acquisition(s) failed to import",
            file=sys.stderr,
        )
        return 1
    return 0
