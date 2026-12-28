# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""The parts that the forms of ``tether set``, ``tether scan`` and ``tether results`` share (#944).

[`add_form`][] registers a form such as ``tether set add``. Its parser names the service command
in the namespace attribute [`FORM_ROUTE`][], so ``tether.cli.main`` runs the route of that
command. An option has the name of its request field, so [`build_request`][] makes the request of
each form. [`run_form`][] runs it and prints the result.

Only `argparse` and the service modules, which import only the standard library, are imported
here, so ``tether --version`` stays free of the HDF5 stack.
"""

from __future__ import annotations

import argparse
import dataclasses
import json
import sys
from collections.abc import Callable, Iterable
from typing import Any

from tether.services import CommandFailed, Request, RequestRefused, command
from tether.services import run as run_service

__all__ = ["FORM_ROUTE", "add_by", "add_form", "add_json", "build_request", "run_form"]

#: The namespace attribute that names the registered command of a form.
FORM_ROUTE = "form_service_command"

_GROUPS = {
    "set": "make, change, freeze and show an analysis set",
    "scan": "fit an analysis set with several model families and state counts",
    "results": "list, show and export the result snapshots of a project",
}


def add_form(
    subparsers: argparse._SubParsersAction,
    name: str,
    summary: str,
    description: str,
    exit_codes: str = "Exit codes: 0 done, 1 failed, 2 refused (nothing written).",
) -> argparse.ArgumentParser:
    """Register the form ``name``, for example ``set add``, and return its parser."""
    group, _, form = name.partition(" ")
    parent = subparsers.choices.get(group)
    if parent is None:
        text = _GROUPS[group]
        parent = subparsers.add_parser(group, help=text, description=f"{text.capitalize()}.")
        parent.add_subparsers(dest=f"{group}_action", metavar="<action>", required=True)
    forms = next(
        a
        for a in parent._actions  # noqa: SLF001 - argparse has no public accessor
        if isinstance(a, argparse._SubParsersAction)  # noqa: SLF001
    )
    parser = forms.add_parser(form, help=summary, description=f"{description} {exit_codes}")
    parser.set_defaults(**{FORM_ROUTE: name})
    parser.add_argument("project", help="the .tether project")
    return parser


def add_by(parser: argparse.ArgumentParser) -> None:
    """Add ``--by``, the person who is recorded."""
    parser.add_argument(
        "--by",
        default=None,
        metavar="NAME",
        help="the name of the person (default: your operating-system login name)",
    )


def add_json(parser: argparse.ArgumentParser) -> None:
    """Add ``--json``."""
    parser.add_argument("--json", action="store_true", help="print the result as JSON")


def build_request(args: argparse.Namespace) -> Request:
    """Build the request of a form. An option that was not given has the default of the field."""
    cls = command(getattr(args, FORM_ROUTE)).request_type
    given = {f.name: getattr(args, f.name, None) for f in dataclasses.fields(cls)}
    return cls(
        **{n: tuple(v) if isinstance(v, list) else v for n, v in given.items() if v is not None}
    )


def run_form(
    args: argparse.Namespace,
    document: Callable[[Any], dict[str, Any]],
    lines: Callable[[Any], Iterable[str]],
) -> int:
    """Run a form and print ``document`` or ``lines`` of its result; return the exit code.

    A character that could act on the terminal is printed as an escape: the name of a set, a
    condition or a file can come from a project of another person (#2454).
    """
    from tether.project.batch import _printable  # noqa: PLC0415, PLC2701 - one escaping rule

    request = build_request(args)
    try:
        result = run_service(request)
    except (RequestRefused, CommandFailed) as exc:
        print(_printable(f"tether {request.COMMAND}: {exc}"), file=sys.stderr)
        return 2 if isinstance(exc, RequestRefused) else 1
    if args.json:
        text = {"project": str(result.project), **document(result)}
        print(json.dumps(text, indent=2, allow_nan=False))
    else:
        for line in lines(result):
            print(_printable(line))
    return 0
