# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""``tether set``: make, change, freeze and show an analysis set (#944).

Seven registered service commands of [`tether.services.analysis_sets`][] share the ``set``
subcommand: ``create``, ``add``, ``remove``, ``group``, ``replicates``, ``freeze`` and ``show``.
Each form's parser names its command in the namespace attribute [`SET_ROUTE`][], so
``tether.cli.main`` runs the route of that command.

Each form exits ``0`` when it is done, also when nothing changed, ``1`` when the command failed
and ``2`` when the request was refused. Only `argparse` and the service modules, which import
only the standard library, are imported here, so ``tether --version`` stays free of the HDF5
stack.
"""

from __future__ import annotations

import argparse
import dataclasses
import json
import sys
from typing import TYPE_CHECKING, Any

from tether.services import CommandFailed, RequestRefused
from tether.services import run as run_service
from tether.services.analysis_sets import (
    FILTERS,
    MODES,
    SCOPES,
    SetAddRequest,
    SetCreateRequest,
    SetFreezeRequest,
    SetGroupRequest,
    SetRemoveRequest,
    SetReplicatesRequest,
    SetShowRequest,
)

if TYPE_CHECKING:  # pragma: no cover - typing only
    from collections.abc import Iterable

    from tether.project.analysis_sets import AnalysisSet, AnalysisSetVersion
    from tether.services.analysis_sets import ConditionCount, SetOverview
    from tether.services.base import Request

__all__ = [
    "SET_ROUTE",
    "add_set_add_parser",
    "add_set_create_parser",
    "add_set_freeze_parser",
    "add_set_group_parser",
    "add_set_remove_parser",
    "add_set_replicates_parser",
    "add_set_show_parser",
    "call",
    "print_json",
    "print_lines",
    "run_set_change",
    "run_set_freeze",
    "run_set_show",
    "set_add_request",
    "set_create_request",
    "set_freeze_request",
    "set_group_request",
    "set_remove_request",
    "set_replicates_request",
    "set_show_request",
]

#: The namespace attribute that names the registered command of a ``set`` form.
SET_ROUTE = "set_service_command"

_EXIT_CODES = "Exit codes: 0 done, 1 failed, 2 refused (no set changed)."


# --- shared with ``tether scan`` and ``tether results`` -----------------------------------------


def print_lines(lines: Iterable[str], *, error: bool = False) -> None:
    """Print each line, with a character that could act on the terminal as an escape.

    A name of a set, a condition or a file can come from a project of another person (#2454).
    """
    from tether.project.batch import _printable  # noqa: PLC0415, PLC2701 - one escaping rule

    for line in lines:
        print(_printable(line), file=sys.stderr if error else sys.stdout)


def print_json(document: object) -> None:
    """Print one JSON document."""
    print(json.dumps(document, indent=2, allow_nan=False))


def call(request: Request) -> tuple[int, Any]:
    """Run ``request``; return ``(0, result)``, or the exit code of a refusal or a failure."""
    try:
        return 0, run_service(request)
    except (RequestRefused, CommandFailed) as exc:
        print_lines([f"tether {request.COMMAND}: {exc}"], error=True)
        return (2 if isinstance(exc, RequestRefused) else 1), None


# --- the parsers --------------------------------------------------------------------------------


def _form(
    subparsers: argparse._SubParsersAction, name: str, summary: str, description: str
) -> argparse.ArgumentParser:
    existing = subparsers.choices.get("set")
    if existing is None:
        text = "make, change, freeze and show an analysis set"
        existing = subparsers.add_parser("set", help=text, description=f"{text.capitalize()}.")
        existing.add_subparsers(dest="set_action", metavar="<action>", required=True)
    forms = next(
        a
        for a in existing._actions  # noqa: SLF001 - argparse has no public accessor
        if isinstance(a, argparse._SubParsersAction)  # noqa: SLF001
    )
    parser = forms.add_parser(name, help=summary, description=f"{description} {_EXIT_CODES}")
    parser.set_defaults(**{SET_ROUTE: f"set {name}"})
    parser.add_argument("project", help="the .tether project that stores the analysis set")
    return parser


def _add_set(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("analysis_set", help="the name or the id of the analysis set")


def _add_end(parser: argparse.ArgumentParser, *, writes: bool = True) -> None:
    if writes:
        parser.add_argument(
            "--by",
            default=None,
            metavar="NAME",
            help="the name of the person (default: your operating-system login name)",
        )
    parser.add_argument("--json", action="store_true", help="print the result as JSON")


def _add_source(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--from",
        default=None,
        dest="source",
        metavar="PROJECT",
        help="take them from this other .tether project (default: the project of the set)",
    )


def _add_members(parser: argparse.ArgumentParser) -> None:
    _add_source(parser)
    parser.add_argument(
        "--all", action="store_true", dest="every", help="every molecule of that project"
    )
    parser.add_argument(
        "--condition",
        action="append",
        default=None,
        dest="conditions",
        metavar="NAME",
        help="the molecules of this condition, by its label or its id (repeat for more)",
    )
    parser.add_argument(
        "--movie",
        action="append",
        default=None,
        dest="movies",
        metavar="MOVIE",
        help="the molecules of this movie, by its file name or its id (repeat for more)",
    )
    parser.add_argument(
        "--molecule",
        action="append",
        default=None,
        dest="molecules",
        metavar="KEY",
        help="the molecule with this molecule_key (repeat for more)",
    )


def add_set_create_parser(subparsers: argparse._SubParsersAction, summary: str) -> None:
    """Register ``tether set create`` (the ``set create`` service command)."""
    create = _form(
        subparsers,
        "create",
        summary,
        "Make an analysis set with no member in the project. Then add members and freeze it.",
    )
    create.add_argument("name", help="the name of the new analysis set")
    create.add_argument(
        "--mode", required=True, choices=MODES, help="the E values that the set is analyzed in"
    )
    create.add_argument(
        "--filter",
        default=FILTERS[0],
        choices=FILTERS,
        help=f"the members that a freeze takes (default {FILTERS[0]})",
    )
    create.add_argument(
        "--scope",
        default=SCOPES[0],
        choices=SCOPES,
        help=f"whether a condition is analyzed as one, or by movie (default {SCOPES[0]})",
    )
    create.add_argument(
        "--not-kinetic",
        action="store_true",
        help="no time or rate is read from the set, so its movies can have different frame times",
    )
    _add_end(create)


def set_create_request(args: argparse.Namespace) -> SetCreateRequest:
    """Build the ``set create`` request from the parsed options."""
    return SetCreateRequest(
        project=args.project,
        name=args.name,
        mode=args.mode,
        molecule_filter=args.filter,
        scope=args.scope,
        kinetic=not args.not_kinetic,
        by=args.by,
    )


def add_set_add_parser(subparsers: argparse._SubParsersAction, summary: str) -> None:
    """Register ``tether set add`` (the ``set add`` service command)."""
    add = _form(
        subparsers,
        "add",
        summary,
        "Add each molecule that one of the options names to an analysis set. Another project is "
        "only read, and the set keeps a link to it. The molecule filter works at the freeze, so "
        "a rejected molecule can be a member.",
    )
    _add_set(add)
    _add_members(add)
    _add_end(add)


def _members(args: argparse.Namespace) -> dict[str, Any]:
    return {
        "project": args.project,
        "analysis_set": args.analysis_set,
        "source": args.source,
        "every": args.every,
        "conditions": tuple(args.conditions or ()),
        "movies": tuple(args.movies or ()),
        "molecules": tuple(args.molecules or ()),
        "by": args.by,
    }


def set_add_request(args: argparse.Namespace) -> SetAddRequest:
    """Build the ``set add`` request from the parsed options."""
    return SetAddRequest(**_members(args))


def add_set_remove_parser(subparsers: argparse._SubParsersAction, summary: str) -> None:
    """Register ``tether set remove`` (the ``set remove`` service command)."""
    remove = _form(
        subparsers,
        "remove",
        summary,
        "Remove each molecule that one of the options names from an analysis set. No data of a "
        "project and no frozen version changes. --all removes the whole project from the set, "
        "with its conditions in the groups and its replicates, also when its file is not there.",
    )
    _add_set(remove)
    _add_members(remove)
    _add_end(remove)


def set_remove_request(args: argparse.Namespace) -> SetRemoveRequest:
    """Build the ``set remove`` request from the parsed options."""
    return SetRemoveRequest(**_members(args))


def add_set_group_parser(subparsers: argparse._SubParsersAction, summary: str) -> None:
    """Register ``tether set group`` (the ``set group`` service command)."""
    group = _form(
        subparsers,
        "group",
        summary,
        "Put conditions of one project in a condition group, which is analyzed as one "
        "condition. Run it again with --from to put conditions of another project in the same "
        "group. A condition in no group stays separate, in each project.",
    )
    _add_set(group)
    group.add_argument("group", help="the name of the condition group")
    group.add_argument(
        "--condition",
        action="append",
        default=None,
        dest="conditions",
        metavar="NAME",
        help="a condition, by its label or its id (repeat for more)",
    )
    _add_source(group)
    group.add_argument(
        "--remove",
        action="store_true",
        help="take the conditions out of the group; with no --condition, remove the group",
    )
    _add_end(group)


def set_group_request(args: argparse.Namespace) -> SetGroupRequest:
    """Build the ``set group`` request from the parsed options."""
    return SetGroupRequest(
        project=args.project,
        analysis_set=args.analysis_set,
        group=args.group,
        source=args.source,
        conditions=tuple(args.conditions or ()),
        remove=args.remove,
        by=args.by,
    )


def add_set_replicates_parser(subparsers: argparse._SubParsersAction, summary: str) -> None:
    """Register ``tether set replicates`` (the ``set replicates`` service command)."""
    replicates = _form(
        subparsers,
        "replicates",
        summary,
        "Give the movies of an analysis set their biological replicates from a CSV file. Its "
        "first line names the columns movie and replicate, and can name the column project. The "
        "file is the whole assignment: a movie that is not in it has no biological replicate.",
    )
    _add_set(replicates)
    replicates.add_argument("table", help="the CSV file")
    _add_end(replicates)


def set_replicates_request(args: argparse.Namespace) -> SetReplicatesRequest:
    """Build the ``set replicates`` request from the parsed options."""
    return SetReplicatesRequest(
        project=args.project, analysis_set=args.analysis_set, table=args.table, by=args.by
    )


def add_set_freeze_parser(subparsers: argparse._SubParsersAction, summary: str) -> None:
    """Register ``tether set freeze`` (the ``set freeze`` service command)."""
    freeze = _form(
        subparsers,
        "freeze",
        summary,
        "Freeze an analysis set as its next version, which no later action changes. When nothing "
        "changed since the latest version, nothing is written.",
    )
    _add_set(freeze)
    _add_end(freeze)


def set_freeze_request(args: argparse.Namespace) -> SetFreezeRequest:
    """Build the ``set freeze`` request from the parsed options."""
    return SetFreezeRequest(project=args.project, analysis_set=args.analysis_set, by=args.by)


def add_set_show_parser(subparsers: argparse._SubParsersAction, summary: str) -> None:
    """Register ``tether set show`` (the ``set show`` service command)."""
    show = _form(
        subparsers,
        "show",
        summary,
        "Print an analysis set: its settings, the count of each condition, what a freeze would "
        "refuse, and its versions. With no set, list each set of the project. Nothing is "
        "written, and no lock is taken.",
    )
    show.add_argument(
        "analysis_set", nargs="?", help="the name or the id of the analysis set (default: each one)"
    )
    _add_end(show, writes=False)


def set_show_request(args: argparse.Namespace) -> SetShowRequest:
    """Build the ``set show`` request from the parsed options."""
    return SetShowRequest(project=args.project, analysis_set=args.analysis_set)


# --- the output ---------------------------------------------------------------------------------


def _set_document(one: AnalysisSet) -> dict[str, Any]:
    return {
        "set_id": one.set_id,
        "name": one.definition.name,
        "revision": one.revision,
        "saved_by": dataclasses.asdict(one.saved_by),
        "saved_at": one.saved_at,
        "definition": one.definition.to_dict(),
    }


def _version_document(version: AnalysisSetVersion) -> dict[str, Any]:
    return {
        "set_id": version.set_id,
        "name": version.definition.name,
        "version": version.version,
        "sha256": version.sha256,
        "n_molecules": len(version.molecules),
        "n_movies": len(version.movies),
        "n_duplicates": len(version.duplicates),
        "frozen_by": dataclasses.asdict(version.frozen_by),
        "frozen_at": version.frozen_at,
        "app_version": version.app_version,
    }


_REQUESTS = {
    "set create": set_create_request,
    "set add": set_add_request,
    "set remove": set_remove_request,
    "set group": set_group_request,
    "set replicates": set_replicates_request,
}


def run_set_change(args: argparse.Namespace) -> int:
    """Handle each form that changes a set: exit 0, 1 or 2."""
    code, result = call(_REQUESTS[getattr(args, SET_ROUTE)](args))
    if result is None:
        return code
    one = result.analysis_set
    if args.json:
        print_json(
            {
                "project": str(result.project),
                "changed": result.changed,
                "text": result.text,
                "notes": list(result.notes),
                "analysis_set": _set_document(one),
            }
        )
        return 0
    done = result.text if result.changed else "nothing changed"
    members = sum(map(len, one.definition.members.values()))
    print_lines(
        [
            f"{result.project}: {one.definition.name!r}: {done}",
            *(f"  note: {note}" for note in result.notes),
            f"  revision {one.revision}, {members} member(s), {one.set_id}",
        ]
    )
    return 0


def run_set_freeze(args: argparse.Namespace) -> int:
    """Handle ``tether set freeze``: exit 0, 1 or 2."""
    code, result = call(set_freeze_request(args))
    if result is None:
        return code
    version = result.version
    if args.json:
        document = {"project": str(result.project), "created": result.created}
        print_json({**document, "version": _version_document(version)})
        return 0
    name = f"version {version.version} of {version.definition.name!r}"
    done = f"froze {name}" if result.created else f"nothing changed since {name}"
    print_lines([f"{result.project}: {done}", f"  {_size(version)}", f"  sha256 {version.sha256}"])
    return 0


def _size(version: AnalysisSetVersion) -> str:
    text = f"{len(version.molecules)} molecules, {len(version.movies)} movies"
    twice = len(version.duplicates)
    return f"{text}, {twice} molecule(s) in the set two times" if twice else text


def _count_text(count: ConditionCount) -> str:
    named = len(count.biological_replicates)
    replicates = f"{named} biological replicate(s)" if named else "technical replicates only"
    if named and count.n_unassigned:
        replicates += f", {count.n_unassigned} movie(s) with no biological replicate"
    kind = "condition group" if count.group else "condition"
    return (
        f"  {kind} {count.label}: {count.n_molecules} molecules, {count.n_movies} movies, "
        f"{replicates}"
    )


def _overview_lines(overview: SetOverview) -> list[str]:
    one, check = overview.analysis_set, overview.check
    d = one.definition
    latest = f"version {overview.versions[-1].version}" if overview.versions else "not frozen"
    members = sum(map(len, d.members.values()))
    head = f"{d.name} ({one.set_id}): revision {one.revision}, {members} members, {latest}"
    if check is None:
        return [head]
    kinetic = "kinetic" if d.kinetic else "not kinetic"
    lines = [head, f"  {d.mode} E, filter {d.molecule_filter}, scope {d.scope}, {kinetic}"]
    for ref, keys in d.members.items():
        link = overview.links.get(ref)
        where = "this project" if link is None else f"{link.path} ({ref})"
        lines.append(f"  {len(keys)} members of {where}")
    lines += map(_count_text, overview.counts)
    if check.duplicates:
        lines.append(f"  {len(check.duplicates)} molecule(s) are in the set two times")
    if check.problems:
        lines += (f"  a freeze is refused: {problem}" for problem in check.problems)
    else:
        lines.append(f"  a freeze takes {check.n_molecules} molecules")
    for v in overview.versions:
        lines.append(f"  version {v.version}, frozen {v.frozen_at}: {_size(v)}")
    return lines


def _overview_document(overview: SetOverview) -> dict[str, Any]:
    check = overview.check
    document = {
        **_set_document(overview.analysis_set),
        "projects": {ref: str(link.path) for ref, link in overview.links.items()},
        "versions": [_version_document(v) for v in overview.versions],
    }
    if check is not None:
        document["freeze"] = {
            "problems": list(check.problems),
            "n_molecules": check.n_molecules,
            "duplicates": sorted(check.duplicates),
            "conditions": [dataclasses.asdict(count) for count in overview.counts],
        }
    return document


def run_set_show(args: argparse.Namespace) -> int:
    """Handle ``tether set show``: exit 0, 1 or 2."""
    code, result = call(set_show_request(args))
    if result is None:
        return code
    if args.json:
        sets = [_overview_document(one) for one in result.sets]
        print_json({"project": str(result.project), "analysis_sets": sets})
        return 0
    if not result.sets:
        print_lines([f"{result.project} has no analysis set"])
    for overview in result.sets:
        print_lines(_overview_lines(overview))
    return 0
