# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""``tether set``: make, change, freeze and show an analysis set (#944).

The forms are the service commands of [`tether.services.analysis_sets`][], and share the parts of
``tether.cli_forms``. Each one exits ``0`` when it is done, also when nothing changed, ``1``
when the command failed and ``2`` when the request was refused.
"""

from __future__ import annotations

import argparse
import dataclasses
from typing import TYPE_CHECKING, Any

from tether.cli_forms import add_by, add_form, add_json, run_form
from tether.services.analysis_sets import FILTERS, MODES, SCOPES

if TYPE_CHECKING:  # pragma: no cover - typing only
    from tether.project.analysis_sets import AnalysisSet, AnalysisSetVersion
    from tether.services.analysis_sets import (
        SetChangeResult,
        SetFreezeResult,
        SetOverview,
        SetShowResult,
    )

__all__ = [
    "add_set_add_parser",
    "add_set_create_parser",
    "add_set_edit_parser",
    "add_set_freeze_parser",
    "add_set_group_parser",
    "add_set_relink_parser",
    "add_set_remove_parser",
    "add_set_replicates_parser",
    "add_set_show_parser",
    "run_set_change",
    "run_set_freeze",
    "run_set_show",
]

_SET = {"dest": "analysis_set", "help": "the name or the id of the analysis set"}


def _add_named(
    parser: argparse.ArgumentParser, option: str, metavar: str, text: str, *, required: bool = False
) -> None:
    parser.add_argument(
        f"--{option}",
        action="append",
        default=None,
        dest=f"{option}s",
        metavar=metavar,
        required=required,
        help=f"{text} (repeat for more)",
    )


def _add_source(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--from",
        default=None,
        dest="source",
        metavar="PROJECT",
        help="take them from this other .tether project (default: the project of the set)",
    )


def _add_end(parser: argparse.ArgumentParser) -> None:
    add_by(parser)
    add_json(parser)


def add_set_create_parser(subparsers: argparse._SubParsersAction, summary: str) -> None:
    """Register ``tether set create`` (the ``set create`` service command)."""
    create = add_form(subparsers, "set create", summary, "Make an analysis set with no member.")
    create.add_argument("name", help="the name of the new analysis set")
    create.add_argument(
        "--mode", required=True, choices=MODES, help="the E values that the set is analyzed in"
    )
    create.add_argument(
        "--filter",
        default=FILTERS[0],
        choices=FILTERS,
        dest="molecule_filter",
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
        action="store_const",
        const=False,
        dest="kinetic",
        help="no time or rate is read from the set, so its movies can have different frame times",
    )
    _add_end(create)


def add_set_edit_parser(subparsers: argparse._SubParsersAction, summary: str) -> None:
    """Register ``tether set edit`` (the ``set edit`` service command)."""
    text = "Change the name or the settings of an analysis set. A setting not given stays as it is."
    edit = add_form(subparsers, "set edit", summary, text)
    edit.add_argument(**_SET)
    edit.add_argument("--name", help="a new name, which no other set of the project has")
    edit.add_argument("--mode", choices=MODES, help="the E values that the set is analyzed in")
    edit.add_argument(
        "--filter",
        choices=FILTERS,
        dest="molecule_filter",
        help="the members that a freeze takes",
    )
    edit.add_argument(
        "--scope", choices=SCOPES, help="whether a condition is analyzed as one, or by movie"
    )
    kinetic = edit.add_mutually_exclusive_group()
    kinetic.add_argument(
        "--kinetic",
        action="store_const",
        const=True,
        help="a time or a rate is read from the set, so its movies need one frame time",
    )
    kinetic.add_argument(
        "--not-kinetic",
        action="store_const",
        const=False,
        dest="kinetic",
        help="no time or rate is read from the set, so its movies can have different frame times",
    )
    _add_end(edit)


def _add_members(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(**_SET)
    _add_source(parser)
    parser.add_argument(
        "--all", action="store_true", dest="every", help="every molecule of that project"
    )
    _add_named(parser, "condition", "NAME", "the molecules of this condition, by label or id")
    _add_named(parser, "movie", "MOVIE", "the molecules of this movie, by file name or id")
    _add_named(parser, "molecule", "KEY", "the molecule with this molecule_key")
    _add_end(parser)


def add_set_add_parser(subparsers: argparse._SubParsersAction, summary: str) -> None:
    """Register ``tether set add`` (the ``set add`` service command)."""
    text = (
        "Add each molecule that one of the options names to an analysis set. Another project is "
        "only read, and the set keeps a link to it."
    )
    _add_members(add_form(subparsers, "set add", summary, text))


def add_set_remove_parser(subparsers: argparse._SubParsersAction, summary: str) -> None:
    """Register ``tether set remove`` (the ``set remove`` service command)."""
    text = (
        "Remove each molecule that one of the options names from an analysis set. No data of a "
        "project and no frozen version changes. --all removes the project from the set, also "
        "when its file is not there."
    )
    _add_members(add_form(subparsers, "set remove", summary, text))


def add_set_group_parser(subparsers: argparse._SubParsersAction, summary: str) -> None:
    """Register ``tether set group`` (the ``set group`` service command)."""
    text = (
        "Put conditions of one project in a condition group, which is analyzed as one "
        "condition. Run it again with --from for the conditions of another project."
    )
    group = add_form(subparsers, "set group", summary, text)
    group.add_argument(**_SET)
    group.add_argument("group", help="the name of the condition group")
    _add_named(group, "condition", "NAME", "a condition, by label or id", required=True)
    _add_source(group)
    group.add_argument("--remove", action="store_true", help="take the conditions out of the group")
    _add_end(group)


def add_set_replicates_parser(subparsers: argparse._SubParsersAction, summary: str) -> None:
    """Register ``tether set replicates`` (the ``set replicates`` service command)."""
    text = (
        "Give the movies of an analysis set their biological replicates from a CSV file with the "
        "columns project, movie and replicate. The file is the whole assignment: a movie that is "
        "not in it has no biological replicate."
    )
    replicates = add_form(subparsers, "set replicates", summary, text)
    replicates.add_argument(**_SET)
    replicates.add_argument("table", help="the CSV file")
    _add_end(replicates)


def add_set_relink_parser(subparsers: argparse._SubParsersAction, summary: str) -> None:
    """Register ``tether set relink`` (the ``set relink`` service command)."""
    text = (
        "Give an analysis set the new path of a project that moved. The checksum of the project "
        "says whether it is the same one. Each set and each frozen version then reads it there."
    )
    relink = add_form(subparsers, "set relink", summary, text)
    relink.add_argument(**_SET)
    relink.add_argument(
        "--from",
        required=True,
        dest="source",
        metavar="PROJECT",
        help="the earlier path of the project, as 'tether set show' prints it",
    )
    relink.add_argument("moved", help="the project where it is now")
    add_json(relink)


def add_set_freeze_parser(subparsers: argparse._SubParsersAction, summary: str) -> None:
    """Register ``tether set freeze`` (the ``set freeze`` service command)."""
    text = "Freeze an analysis set as its next version, which no later action changes."
    freeze = add_form(subparsers, "set freeze", summary, text)
    freeze.add_argument(**_SET)
    _add_end(freeze)


def add_set_show_parser(subparsers: argparse._SubParsersAction, summary: str) -> None:
    """Register ``tether set show`` (the ``set show`` service command)."""
    text = (
        "Print an analysis set, what a freeze would refuse, and its versions. With no set, list "
        "each set of the project."
    )
    show = add_form(subparsers, "set show", summary, text)
    show.add_argument(**_SET, nargs="?")
    add_json(show)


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
        "duplicates": sorted(version.duplicates),
        "frozen_by": dataclasses.asdict(version.frozen_by),
        "frozen_at": version.frozen_at,
        "app_version": version.app_version,
    }


def _change_document(result: SetChangeResult) -> dict[str, Any]:
    return {
        "changed": result.changed,
        "text": result.text,
        "notes": list(result.notes),
        "analysis_set": _set_document(result.analysis_set),
    }


def _change_lines(result: SetChangeResult) -> list[str]:
    one = result.analysis_set
    members = sum(map(len, one.definition.members.values()))
    return [
        f"{result.project}: {one.definition.name!r}: "
        f"{result.text if result.changed else 'nothing changed'}",
        *(f"  note: {note}" for note in result.notes),
        f"  revision {one.revision}, {members} member(s), {one.set_id}",
    ]


def run_set_change(args: argparse.Namespace) -> int:
    """Handle each form that changes a set: exit 0, 1 or 2."""
    return run_form(args, _change_document, _change_lines)


def _freeze_document(result: SetFreezeResult) -> dict[str, Any]:
    return {"created": result.created, "version": _version_document(result.version)}


def _freeze_lines(result: SetFreezeResult) -> list[str]:
    version = result.version
    done = "froze" if result.created else "nothing changed since"
    return [
        f"{result.project}: {done} version {version.version} of {version.definition.name!r}",
        f"  {_size(version)}",
        f"  sha256 {version.sha256}",
    ]


def run_set_freeze(args: argparse.Namespace) -> int:
    """Handle ``tether set freeze``: exit 0, 1 or 2."""
    return run_form(args, _freeze_document, _freeze_lines)


def _size(version: AnalysisSetVersion) -> str:
    text = f"{len(version.molecules)} molecules, {len(version.movies)} movies"
    twice = len(version.duplicates)
    return f"{text}, {twice} molecule(s) in the set two times" if twice else text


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
        lines.append(f"  {len(keys)} members of {link.path if link else 'this project'}")
    lines += (f"  condition group {g}: {len(pairs)} condition(s)" for g, pairs in d.groups.items())
    labels = [label for movies in d.biological_replicates.values() for label in movies.values()]
    for label in sorted(set(labels)):
        lines.append(f"  biological replicate {label}: {labels.count(label)} movie(s)")
    if check.duplicates:
        lines.append(f"  {len(check.duplicates)} molecule(s) are in the set two times")
    lines += (f"  a freeze is refused: {problem}" for problem in check.problems)
    if not check.problems:
        lines.append(f"  a freeze takes {check.n_molecules} molecules")
    lines += (f"  version {v.version}, frozen {v.frozen_at}: {_size(v)}" for v in overview.versions)
    return lines


def _overview_document(overview: SetOverview) -> dict[str, Any]:
    check = overview.check
    return {
        **_set_document(overview.analysis_set),
        "projects": {ref: str(link.path) for ref, link in overview.links.items()},
        "counts": [{**dataclasses.asdict(p), "path": str(p.path)} for p in overview.projects],
        "versions": [_version_document(v) for v in overview.versions],
        "freeze": check
        and {
            "problems": list(check.problems),
            "n_molecules": check.n_molecules,
            "duplicates": sorted(check.duplicates),
        },
    }


def _show_document(result: SetShowResult) -> dict[str, Any]:
    return {"analysis_sets": [_overview_document(one) for one in result.sets]}


def _show_lines(result: SetShowResult) -> list[str]:
    lines = [line for one in result.sets for line in _overview_lines(one)]
    return lines or [f"{result.project} has no analysis set"]


def run_set_show(args: argparse.Namespace) -> int:
    """Handle ``tether set show``: exit 0, 1 or 2."""
    return run_form(args, _show_document, _show_lines)
