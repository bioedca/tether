# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""``tether results``: list, show and export the result snapshots of a project (#944).

The forms are the service commands of [`tether.services.snapshots_read`][], and share the parts
of ``tether.cli_forms``. Each one exits ``0`` when it is done, ``1`` when the command failed and
``2`` when the request was refused.
"""

from __future__ import annotations

import argparse
import json
from typing import TYPE_CHECKING, Any

from tether.cli_forms import add_form, add_json, run_form

if TYPE_CHECKING:  # pragma: no cover - typing only
    from tether.project.snapshots import ResultSnapshot
    from tether.services.snapshots_read import ResultsExportResult, ResultsListResult

__all__ = [
    "add_results_export_parser",
    "add_results_list_parser",
    "add_results_show_parser",
    "run_results_export",
    "run_results_list",
    "run_results_show",
]


def add_results_list_parser(subparsers: argparse._SubParsersAction, summary: str) -> None:
    """Register ``tether results list`` (the ``results list`` service command)."""
    text = "List each result snapshot of a project, also the stale ones."
    add_json(add_form(subparsers, "results list", summary, text))


def _add_result(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("result", type=int, help="the number of the result")


def add_results_show_parser(subparsers: argparse._SubParsersAction, summary: str) -> None:
    """Register ``tether results show`` (the ``results show`` service command)."""
    text = "Print what one result was made from, its files and its footer."
    show = add_form(subparsers, "results show", summary, text)
    _add_result(show)
    add_json(show)


def add_results_export_parser(subparsers: argparse._SubParsersAction, summary: str) -> None:
    """Register ``tether results export`` (the ``results export`` service command)."""
    text = (
        "Write the data tables of one result and its record to a new folder. The tables have the "
        "names and the bytes of the first export. A project does not hold the figure files, so "
        "none is written; the record names each one with its SHA-256."
    )
    export = add_form(subparsers, "results export", summary, text)
    _add_result(export)
    export.add_argument(
        "-o", "--output", required=True, metavar="FOLDER", help="the folder to make"
    )
    add_json(export)


def _document(result: ResultSnapshot, listed: ResultsListResult) -> dict[str, Any]:
    check = listed.checks[result.version]
    return {
        "result": result.version,
        "snapshot_id": result.snapshot_id,
        "plot": result.recipe["plot"],
        "analysis_set": listed.set_names.get(result.set_id),
        "set_id": result.set_id,
        "set_version": result.set_version,
        "stale": "; ".join(check.stale) or None,
        "not_checked": list(check.not_checked),
        "saved_by": {"by": result.saved_by.by, "name": result.saved_by.name},
        "saved_at": result.saved_at,
        "app_version": result.app_version,
        "sha256": result.sha256,
    }


def _line(result: ResultSnapshot, listed: ResultsListResult) -> str:
    check = listed.checks[result.version]
    stale = f", STALE: {'; '.join(check.stale)}" if check.stale else ""
    unread = f", not checked: {'; '.join(check.not_checked)}" if check.not_checked else ""
    return (
        f"result {result.version}: {result.recipe['plot']}, "
        f"{listed.set_names.get(result.set_id, result.set_id)} version {result.set_version}, "
        f"{result.created_utc}{stale}{unread}"
    )


def _list_document(listed: ResultsListResult) -> dict[str, Any]:
    return {"results": [_document(result, listed) for result in listed.results]}


def _list_lines(listed: ResultsListResult) -> list[str]:
    lines = [_line(result, listed) for result in listed.results]
    return lines or [f"{listed.project} has no result"]


def run_results_list(args: argparse.Namespace) -> int:
    """Handle ``tether results list``: exit 0, 1 or 2."""
    return run_form(args, _list_document, _list_lines)


def _show_document(shown: ResultsListResult) -> dict[str, Any]:
    (result,) = shown.results
    return {
        **_document(result, shown),
        "molecules_in_other_projects": [
            {"series": s.label, "count": n}
            for s, n in zip(result.series, shown.elsewhere, strict=True)
        ],
        "record": json.loads(result.document),
    }


def _show_lines(shown: ResultsListResult) -> list[str]:
    from tether.analysis.footer import elsewhere_text  # noqa: PLC0415

    (result,) = shown.results
    left_out = [
        f"The number of molecules of the series {s.label!r} in other projects is not known, "
        "because two series of the analysis set have the label that the result names."
        if n is None
        else elsewhere_text(s.label, n)
        for s, n in zip(result.series, shown.elsewhere, strict=True)
        if n != 0
    ]
    files = [(f"figure {fmt}", file) for fmt, file in result.figures.items()]
    files += [(f"table {name}", file) for name, file in result.tables.items()]
    files.append(("provenance", result.provenance))
    return [
        _line(result, shown),
        f"  {result.snapshot_id}, saved by {result.saved_by.name}, {result.saved_at}",
        *(f"  series {s.label}: {len(s.molecule_ids)} molecules" for s in result.series),
        *(f"  {line}" for line in left_out),
        *(f"  fit {f.model_name}: {f.model_type}, {f.nstates} states" for f in result.fits),
        *(f"  {kind}: {f.file}, {f.size} bytes, sha256 {f.sha256}" for kind, f in files),
        *(f"  footer: {line}" for line in result.footer.splitlines()),
    ]


def run_results_show(args: argparse.Namespace) -> int:
    """Handle ``tether results show``: exit 0, 1 or 2."""
    return run_form(args, _show_document, _show_lines)


def _export_document(written: ResultsExportResult) -> dict[str, Any]:
    return {
        "result": written.result.version,
        "tables": {name: str(path) for name, path in written.tables.items()},
        "record": str(written.record),
    }


def _export_lines(written: ResultsExportResult) -> list[str]:
    return [
        f"{written.project}: result {written.result.version}",
        *(f"  table {name}: {path}" for name, path in written.tables.items()),
        f"  record: {written.record}",
        "  The project does not hold the figure files; the record names them.",
    ]


def run_results_export(args: argparse.Namespace) -> int:
    """Handle ``tether results export``: exit 0, 1 or 2."""
    return run_form(args, _export_document, _export_lines)
