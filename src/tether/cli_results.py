# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""``tether results``: list, show and export the result snapshots of a project (#944).

Three registered service commands of [`tether.services.snapshots_read`][] share the ``results``
subcommand. Each form's parser names its command in the namespace attribute
[`RESULTS_ROUTE`][], so ``tether.cli.main`` runs the route of that command.

Each form exits ``0`` when it is done, ``1`` when the command failed and ``2`` when the request
was refused. Only `argparse` and the service modules, which import only the standard library,
are imported here, so ``tether --version`` stays free of the HDF5 stack.
"""

from __future__ import annotations

import argparse
import json
from typing import TYPE_CHECKING, Any

from tether.cli_sets import call, print_json, print_lines
from tether.services.snapshots_read import (
    ResultsExportRequest,
    ResultsListRequest,
    ResultsShowRequest,
)

if TYPE_CHECKING:  # pragma: no cover - typing only
    from tether.project.snapshots import ResultSnapshot

__all__ = [
    "RESULTS_ROUTE",
    "add_results_export_parser",
    "add_results_list_parser",
    "add_results_show_parser",
    "results_export_request",
    "results_list_request",
    "results_show_request",
    "run_results_export",
    "run_results_list",
    "run_results_show",
]

#: The namespace attribute that names the registered command of a ``results`` form.
RESULTS_ROUTE = "results_service_command"

_EXIT_CODES = "Exit codes: 0 done, 1 failed, 2 refused (nothing written)."


def _form(
    subparsers: argparse._SubParsersAction, name: str, summary: str, description: str
) -> argparse.ArgumentParser:
    existing = subparsers.choices.get("results")
    if existing is None:
        text = "list, show and export the result snapshots of a project"
        existing = subparsers.add_parser("results", help=text, description=f"{text.capitalize()}.")
        existing.add_subparsers(dest="results_action", metavar="<action>", required=True)
    forms = next(
        a
        for a in existing._actions  # noqa: SLF001 - argparse has no public accessor
        if isinstance(a, argparse._SubParsersAction)  # noqa: SLF001
    )
    parser = forms.add_parser(name, help=summary, description=f"{description} {_EXIT_CODES}")
    parser.set_defaults(**{RESULTS_ROUTE: f"results {name}"})
    parser.add_argument("project", help="the .tether project")
    if name != "list":
        parser.add_argument("result", type=int, help="the number of the result")
    return parser


def add_results_list_parser(subparsers: argparse._SubParsersAction, summary: str) -> None:
    """Register ``tether results list`` (the ``results list`` service command)."""
    listed = _form(
        subparsers,
        "list",
        summary,
        "List each result snapshot of a project with its number, its plot, the version of its "
        "analysis set and whether it is stale.",
    )
    listed.add_argument("--json", action="store_true", help="print the result as JSON")


def results_list_request(args: argparse.Namespace) -> ResultsListRequest:
    """Build the ``results list`` request from the parsed options."""
    return ResultsListRequest(project=args.project)


def add_results_show_parser(subparsers: argparse._SubParsersAction, summary: str) -> None:
    """Register ``tether results show`` (the ``results show`` service command)."""
    show = _form(
        subparsers,
        "show",
        summary,
        "Print the record of one result: what it was made from, its series, its fits, its files "
        "and its footer.",
    )
    show.add_argument("--json", action="store_true", help="print the result as JSON")


def results_show_request(args: argparse.Namespace) -> ResultsShowRequest:
    """Build the ``results show`` request from the parsed options."""
    return ResultsShowRequest(project=args.project, result=args.result)


def add_results_export_parser(subparsers: argparse._SubParsersAction, summary: str) -> None:
    """Register ``tether results export`` (the ``results export`` service command)."""
    export = _form(
        subparsers,
        "export",
        summary,
        "Write the data tables of one result and its record to a folder. The tables have the "
        "names and the bytes of the first export. A project does not hold the figure files, so "
        "none is written; the record names each one with its SHA-256.",
    )
    export.add_argument(
        "-o", "--output", required=True, metavar="FOLDER", help="the folder to write to"
    )
    export.add_argument(
        "--force", action="store_true", help="replace the files of these names that are there"
    )
    export.add_argument("--json", action="store_true", help="print the result as JSON")


def results_export_request(args: argparse.Namespace) -> ResultsExportRequest:
    """Build the ``results export`` request from the parsed options."""
    return ResultsExportRequest(
        project=args.project, result=args.result, output=args.output, force=args.force
    )


def _head(result: ResultSnapshot, set_name: str) -> dict[str, Any]:
    return {
        "result": result.version,
        "snapshot_id": result.snapshot_id,
        "plot": result.recipe["plot"],
        "analysis_set": set_name,
        "set_id": result.set_id,
        "set_version": result.set_version,
        "stale": None if result.stale is None else result.stale.event,
        "saved_by": {"by": result.saved_by.by, "name": result.saved_by.name},
        "saved_at": result.saved_at,
        "app_version": result.app_version,
        "sha256": result.sha256,
    }


def _head_line(result: ResultSnapshot, set_name: str) -> str:
    stale = "" if result.stale is None else f", STALE: {result.stale.event}"
    return (
        f"result {result.version}: {result.recipe['plot']}, {set_name} version "
        f"{result.set_version}, {result.created_utc}{stale}"
    )


def run_results_list(args: argparse.Namespace) -> int:
    """Handle ``tether results list``: exit 0, 1 or 2."""
    code, listed = call(results_list_request(args))
    if listed is None:
        return code
    named = [(r, listed.set_names.get(r.set_id, r.set_id)) for r in listed.results]
    if args.json:
        print_json({"project": str(listed.project), "results": [_head(*one) for one in named]})
    elif not named:
        print_lines([f"{listed.project} has no result"])
    else:
        print_lines(_head_line(*one) for one in named)
    return 0


def run_results_show(args: argparse.Namespace) -> int:
    """Handle ``tether results show``: exit 0, 1 or 2."""
    code, shown = call(results_show_request(args))
    if shown is None:
        return code
    result = shown.result
    if args.json:
        record = json.loads(result.document)
        head = {"project": str(shown.project), **_head(result, shown.set_name)}
        print_json({**head, "record": record})
        return 0
    lines = [_head_line(result, shown.set_name)]
    lines.append(f"  {result.snapshot_id}, saved by {result.saved_by.name}, {result.saved_at}")
    lines += (f"  series {s.label}: {len(s.molecule_ids)} molecules" for s in result.series)
    lines += (f"  fit {f.model_name}: {f.model_type}, {f.nstates} states" for f in result.fits)
    kinds = [(f"figure {fmt}", file) for fmt, file in result.figures.items()]
    kinds += [(f"table {name}", file) for name, file in result.tables.items()]
    kinds.append(("provenance", result.provenance))
    lines += (f"  {kind}: {f.file}, {f.size} bytes, sha256 {f.sha256}" for kind, f in kinds)
    lines += (f"  footer: {line}" for line in result.footer.splitlines())
    print_lines(lines)
    return 0


def run_results_export(args: argparse.Namespace) -> int:
    """Handle ``tether results export``: exit 0, 1 or 2."""
    code, written = call(results_export_request(args))
    if written is None:
        return code
    if args.json:
        tables = {name: str(path) for name, path in written.tables.items()}
        document = {"project": str(written.project), "result": written.result.version}
        print_json({**document, "tables": tables, "record": str(written.record)})
        return 0
    print_lines(
        [
            f"{written.project}: result {written.result.version}",
            *(f"  table {name}: {path}" for name, path in written.tables.items()),
            f"  record: {written.record}",
            "  The project does not hold the figure files; the record names them.",
        ]
    )
    return 0
