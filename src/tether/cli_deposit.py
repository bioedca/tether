# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""``tether package`` and ``tether deposit``: the deposit package and its Zenodo deposit (#958).

Seven registered service commands share two subcommands, one form each:

* ``tether package create``, ``check`` and ``verify``
  ([`tether.services.package`][]) write, check and read again the package of FR-DEPOSIT.
* ``tether deposit draft``, ``upload``, ``reconcile`` and ``status``
  ([`tether.services.deposit`][]) make or continue a Zenodo draft of a package, send its
  files, compare them and read the state of each deposit of a project.

Each form's parser names its command in the namespace attribute [`PACKAGE_ROUTE`][] or
[`DEPOSIT_ROUTE`][], so ``tether.cli.main`` runs the route of that command.
``tether deposit publish`` is the one form with no registered command: it calls
[`publish`][tether.services.deposit.publish] with the deposit id that the person types, so
no recipe can publish (card B3). A publication cannot be undone.

``tether deposit token`` is not a registered command either (#956): it keeps, tests or removes
the token of one site, and no recipe may do that. It asks for the token at a prompt that does
not show it. It refuses a token that is given as an argument, and its error never repeats it.

``--sandbox`` sends to the sandbox site, a test that is never a publication; without it,
each deposit form sends to the production site. The first line of each deposit form names
the site, and so does each error. The token is read as #954 says, and no output holds it.

Exit codes: ``0`` done, ``1`` the command ran and failed, ``2`` refused before anything was
sent or written (bad arguments too), and ``3`` for a problem that the command found:
``package check`` a file that is missing or not on this disk, or a source that has no
recorded checksum or another checksum; ``package verify`` a package with a problem;
``deposit upload`` and ``deposit reconcile`` a draft that is not whole. ``deposit status``
exits ``1`` when a deposit could not be read or its publication could not be stored.

Only `argparse` and the service modules, which import only the standard library, are
imported at module level, so ``tether --version`` stays free of the HDF5 stack.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from functools import partial
from typing import TYPE_CHECKING, Any

from tether.services import CommandFailed, RequestRefused
from tether.services import run as run_service
from tether.services.deposit import (
    DEPOSIT_DRAFT,
    DEPOSIT_RECONCILE,
    DEPOSIT_STATUS,
    DEPOSIT_UPLOAD,
    DepositDraftRequest,
    DepositReconcileRequest,
    DepositStatusRequest,
    DepositUploadRequest,
    command_line,
    site_name,
)
from tether.services.package import (
    PACKAGE_CHECK,
    PACKAGE_CREATE,
    PACKAGE_VERIFY,
    PackageCheckRequest,
    PackageCreateRequest,
    PackageVerifyRequest,
)

if TYPE_CHECKING:
    from collections.abc import Callable

    from tether.deposit.zenodo import Reconciliation, RemoteDeposit
    from tether.services.base import Request

__all__ = [
    "DEPOSIT_ROUTE",
    "EXIT_PROBLEM",
    "PACKAGE_ROUTE",
    "add_deposit_draft_parser",
    "add_deposit_publish_parser",
    "add_deposit_reconcile_parser",
    "add_deposit_status_parser",
    "add_deposit_token_parser",
    "add_deposit_upload_parser",
    "add_package_check_parser",
    "add_package_create_parser",
    "add_package_verify_parser",
    "deposit_draft_request",
    "deposit_reconcile_request",
    "deposit_status_request",
    "deposit_upload_request",
    "package_check_request",
    "package_create_request",
    "package_verify_request",
    "run_deposit_draft",
    "run_deposit_publish",
    "run_deposit_reconcile",
    "run_deposit_status",
    "run_deposit_token",
    "run_deposit_upload",
    "run_package_check",
    "run_package_create",
    "run_package_verify",
]

#: The namespace attribute that names the registered command of a ``package`` form.
PACKAGE_ROUTE = "package_service_command"
#: The namespace attribute that names the registered command of a ``deposit`` form.
DEPOSIT_ROUTE = "deposit_service_command"
#: The exit code of a problem that the command found (see the module docstring).
EXIT_PROBLEM = 3

_GROUPS = {
    "package": (
        "write, check and verify the deposit package of one or more projects",
        "The deposit package of FR-DEPOSIT: the projects, their sources and map files, a "
        "manifest.json and a README.txt, in one folder. No form sends anything to a network.",
    ),
    "deposit": (
        "make, upload, check and publish a Zenodo deposit of a package",
        "The Zenodo deposit of a package: a draft, its files, its state and its publication. "
        "--sandbox sends to the sandbox site, a test that is never a publication. A "
        "publication cannot be undone.",
    ),
}
_ROUTE = {"package": PACKAGE_ROUTE, "deposit": DEPOSIT_ROUTE}
#: The forms with no registered command, so no recipe can run them.
_UNREGISTERED = (("deposit", "publish"), ("deposit", "token"))
_TOKEN_ACTIONS = ("store", "test", "remove")

_SANDBOX_HELP = (
    "send to the sandbox site (sandbox.zenodo.org), a test that is never a publication; "
    "without it, the production site (zenodo.org)"
)
_TOKEN_SITE_HELP = (
    "the token of the sandbox site (sandbox.zenodo.org); without it, of the production site "
    "(zenodo.org)"
)
_DEPOSIT_ID_HELP = (
    "the deposit id of the draft; without it, the latest draft that the project holds for "
    "the package on the site"
)


def _positive(text: str) -> int:
    """Read a deposit id, a positive integer (an argparse type)."""
    try:
        value = int(text)
    except ValueError:
        raise argparse.ArgumentTypeError(f"{text!r} is not a deposit id") from None
    if value <= 0:
        raise argparse.ArgumentTypeError(f"a deposit id is a positive integer, not {text}")
    return value


def _forms(subparsers: argparse._SubParsersAction, group: str) -> argparse._SubParsersAction:
    """Return the forms of ``group``, adding the subcommand the first time."""
    existing = subparsers.choices.get(group)
    if existing is not None:
        return next(
            a
            for a in existing._actions  # noqa: SLF001 - argparse has no public accessor
            if isinstance(a, argparse._SubParsersAction)  # noqa: SLF001
        )
    summary, description = _GROUPS[group]
    parser = subparsers.add_parser(group, help=summary, description=description)
    return parser.add_subparsers(dest=f"{group}_action", metavar="<action>", required=True)


def _form(
    subparsers: argparse._SubParsersAction,
    group: str,
    name: str,
    summary: str,
    description: str,
) -> argparse.ArgumentParser:
    parser = _forms(subparsers, group).add_parser(name, help=summary, description=description)
    if (group, name) not in _UNREGISTERED:
        parser.set_defaults(**{_ROUTE[group]: f"{group} {name}"})
    return parser


def _call(
    label: str, request: Request, *, shown: Callable[[Exception], str] = str, **observers: Any
) -> tuple[int, Any]:
    """Run ``request``; return ``(0, result)``, or the exit code of a refusal or a failure.

    ``shown`` gives the text of an error. Each deposit form gives one that escapes it (#2411).
    """
    try:
        return 0, run_service(request, **observers)
    except RequestRefused as exc:
        print(f"tether {label}: {shown(exc)}", file=sys.stderr)
        return 2, None
    except CommandFailed as exc:
        print(f"tether {label}: {shown(exc)}", file=sys.stderr)
        return 1, None


def _site_line(site: str) -> str:
    """Return the first line of each deposit form: the site that the command used."""
    from tether.deposit.zenodo import SITES  # noqa: PLC0415

    if site == "sandbox":
        return f"Site: sandbox ({SITES[site]}), a test and never a publication"
    return f"Site: production ({SITES[site]})"


def _escaped(text: object) -> str:
    """Return the text of ``text`` with each character that cannot be printed as an escape (#2350).

    A project can come from another person, and an answer comes from Zenodo, so neither may
    act on the terminal. The rule is the one of ``tether status``.
    """
    from tether.project.batch import _printable  # noqa: PLC0415, PLC2701 - one escaping rule

    return _printable(str(text))


def _escaped_before(command: str, text: str) -> str:
    """Return ``text`` escaped, but ``command`` on its last line as it is quoted.

    The command holds only what the person typed, and an escape in it would name another
    path (#2006).
    """
    later = f"\n  {command}"
    if text.endswith(later):
        return _escaped(text.removesuffix(later)) + later
    return _escaped(text)


def _label(command: str, sandbox: bool) -> str:  # noqa: FBT001 - the --sandbox switch
    """Return the name of a deposit form in an error, with its site."""
    return f"{command} ({site_name(sandbox)} site)"


# --- tether package ---------------------------------------------------------------------------


def _add_record_options(parser: argparse.ArgumentParser) -> None:
    """Add the options that name the analysis sets and the results of a package (#1853)."""
    parser.add_argument(
        "--analysis-set",
        action="append",
        dest="analysis_sets",
        metavar="SET/vN",
        help="also put version N of this analysis set in the package, by the name or the id of "
        "the set, with each project that takes part in it (repeat for each)",
    )
    parser.add_argument(
        "--result",
        action="append",
        dest="results",
        metavar="N",
        help="also put result snapshot N in the package, by its number or its id, with its data "
        "tables and its analysis set (repeat for each)",
    )
    parser.add_argument(
        "--figure",
        action="append",
        dest="figure_files",
        metavar="FILE",
        help="a figure file or the provenance file that the export of a --result wrote; its "
        "SHA-256 says which result it belongs to (repeat for each)",
    )


def add_package_create_parser(subparsers: argparse._SubParsersAction, summary: str) -> None:
    """Register ``tether package create`` (the ``package create`` service command)."""
    create = _form(
        subparsers,
        "package",
        "create",
        summary,
        "Write the package of the projects into a new folder: each project, each source movie "
        "and map file it records, a manifest.json with the SHA-256 of each file, and a "
        "README.txt. A package that is not complete is refused before anything is written; "
        "tether package check gives the report. Exit codes: 0 written, 1 failed, 2 refused.",
    )
    create.add_argument("projects", nargs="+", metavar="project", help="a .tether project")
    create.add_argument("-o", "--output", required=True, help="the new folder of the package")
    create.add_argument(
        "--map",
        action="append",
        dest="map_files",
        metavar="FILE",
        help="a map file that a calibration of the projects used (repeat for each)",
    )
    _add_record_options(create)
    create.add_argument(
        "--download",
        action="store_true",
        help="also read each file that a cloud provider keeps as a placeholder, which "
        "downloads it; without it, a package with such a file is refused",
    )


def package_create_request(args: argparse.Namespace) -> PackageCreateRequest:
    """Build the ``package create`` request from the parsed arguments."""
    return PackageCreateRequest(
        projects=tuple(args.projects),
        output=args.output,
        map_files=tuple(args.map_files or ()),
        analysis_sets=tuple(args.analysis_sets or ()),
        results=tuple(args.results or ()),
        figure_files=tuple(args.figure_files or ()),
        download=args.download,
    )


def run_package_create(args: argparse.Namespace) -> int:
    """Handle ``tether package create``: exit 0, 1 or 2."""
    code, result = _call(PACKAGE_CREATE, package_create_request(args))
    if result is None:
        return code
    print(f"Wrote the package {result.output}: {result.files} files, {result.size} bytes")
    print(f"  manifest SHA-256: {result.manifest_sha256}")
    from tether.project.batch import _printable  # noqa: PLC0415, PLC2701 - one escaping rule

    for note in result.notes:  # it holds names that the project stores
        print(f"  note: {_printable(note)}")
    return 0


def add_package_check_parser(subparsers: argparse._SubParsersAction, summary: str) -> None:
    """Register ``tether package check`` (the ``package check`` service command)."""
    check = _form(
        subparsers,
        "package",
        "check",
        summary,
        "Check the package of the projects before it is written: whether each source is "
        "present and has the checksum its project records, and whether the package fits one "
        "Zenodo record, with what to do when it does not. Nothing is written but the report. "
        f"Exit codes: 0 every source verified, 1 failed, 2 refused, {EXIT_PROBLEM} a file is "
        "missing, cannot be read or is not on this disk, or a source has no recorded checksum "
        "or another checksum.",
    )
    check.add_argument("projects", nargs="+", metavar="project", help="a .tether project")
    check.add_argument(
        "--map",
        action="append",
        dest="map_files",
        metavar="FILE",
        help="a map file that a calibration of the projects used (repeat for each)",
    )
    _add_record_options(check)
    check.add_argument(
        "--download",
        action="store_true",
        help="also read each file that a cloud provider keeps as a placeholder, which "
        "downloads it; without it, the check lists each one and does not read it",
    )
    check.add_argument("--report", metavar="FILE", help="write the JSON report to FILE")
    check.add_argument("--json", action="store_true", help="print the JSON report")


def package_check_request(args: argparse.Namespace) -> PackageCheckRequest:
    """Build the ``package check`` request from the parsed arguments."""
    return PackageCheckRequest(
        projects=tuple(args.projects),
        map_files=tuple(args.map_files or ()),
        analysis_sets=tuple(args.analysis_sets or ()),
        results=tuple(args.results or ()),
        figure_files=tuple(args.figure_files or ()),
        report=args.report,
        download=args.download,
    )


def run_package_check(args: argparse.Namespace) -> int:
    """Handle ``tether package check``: exit 0, 1, 2 or 3."""
    code, result = _call(PACKAGE_CHECK, package_check_request(args))
    if result is None:
        return code
    check = result.check
    if args.json:
        sys.stdout.write(check.to_json())
    else:
        print("Sources: each is present and verified" if check.sources_ok else "Sources:")
        lists = (
            ("missing", check.missing),
            ("no recorded checksum", check.unverified),
            ("another checksum", check.wrong_checksum),
            ("not on this disk", check.placeholders),
        )
        for name, found in lists:
            for item in found:
                print(f"  {name}: {item}")
        if check.placeholders:
            print("  To download and check the files not on this disk, give --download.")
        for note in check.notes:  # it holds names that the project stores
            print(f"  note: {_escaped(note)}")
        limits = check.limits
        print(
            f"Size: {check.size} bytes in {check.files} files (one Zenodo record takes "
            f"{limits.max_bytes} bytes and {limits.max_files} files)"
        )
        print(
            f"  An estimate under the limits read on {limits.read_on}; Zenodo can change them, "
            "and a draft can have more storage"
        )
        for notice in check.notices():
            print(f"  {notice}")
        if result.report is not None:
            print(f"Report: {result.report}")
    return EXIT_PROBLEM if result.problem() else 0


def add_package_verify_parser(subparsers: argparse._SubParsersAction, summary: str) -> None:
    """Register ``tether package verify`` (the ``package verify`` service command)."""
    verify = _form(
        subparsers,
        "package",
        "verify",
        summary,
        "Read a written package again: its manifest.json, and the size and the SHA-256 of "
        "each file. Nothing is written. Exit codes: 0 the package is whole, 1 it could not "
        f"be read, 2 it is not a package, {EXIT_PROBLEM} it has a problem.",
    )
    verify.add_argument("package", help="the folder of the package")
    verify.add_argument("--json", action="store_true", help="print the result as JSON")


def package_verify_request(args: argparse.Namespace) -> PackageVerifyRequest:
    """Build the ``package verify`` request from the parsed arguments."""
    return PackageVerifyRequest(package=args.package)


def run_package_verify(args: argparse.Namespace) -> int:
    """Handle ``tether package verify``: exit 0, 1, 2 or 3."""
    code, result = _call(PACKAGE_VERIFY, package_verify_request(args))
    if result is None:
        return code
    if args.json:
        data = {
            "package": str(result.package),
            "manifest_sha256": result.manifest_sha256,
            "whole": not result.problems,
            "problems": list(result.problems),
        }
        print(json.dumps(data, indent=2))
    elif result.problems:
        print(f"The package {result.package} has {len(result.problems)} problem(s):")
        for problem in result.problems:
            print(f"  {problem}")
    else:
        print(f"The package {result.package} is whole")
        print(f"  manifest SHA-256: {result.manifest_sha256}")
    return EXIT_PROBLEM if result.problems else 0


# --- tether deposit ---------------------------------------------------------------------------


def _deposit_form(
    subparsers: argparse._SubParsersAction,
    name: str,
    summary: str,
    description: str,
    *,
    package: bool = True,
) -> argparse.ArgumentParser:
    parser = _form(subparsers, "deposit", name, summary, description)
    parser.add_argument("project", help="the .tether project that records the deposit")
    if package:
        parser.add_argument("package", help="the folder of the package")
    return parser


def _print_notices(notices: tuple[str, ...]) -> None:
    for notice in notices:
        print(f"  notice: {notice}")


def _print_files(state: Reconciliation) -> None:
    lists = (
        ("not complete", state.incomplete),
        ("missing", state.missing),
        ("not in the package", state.extra),
    )
    for name, found in lists:
        for item in found:
            print(_escaped(f"  {name}: {item}"))


def add_deposit_draft_parser(subparsers: argparse._SubParsersAction, summary: str) -> None:
    """Register ``tether deposit draft`` (the ``deposit draft`` service command)."""
    draft = _deposit_form(
        subparsers,
        "draft",
        summary,
        "Make a Zenodo draft for the package, or continue the draft that the project holds "
        "for it, record it in the project and set its metadata from the metadata file. The "
        "draft gets the manifest.json of the package first. A metadata file with an error "
        "sends nothing. Exit codes: 0 done, 1 failed, 2 refused.",
    )
    draft.add_argument(
        "--metadata", required=True, metavar="FILE", help="the deposit metadata file (JSON)"
    )
    draft.add_argument(
        "--deposit-id",
        type=_positive,
        metavar="ID",
        help="continue this draft; without it, the latest draft that the project holds for "
        "the package on the site, or a new draft",
    )
    draft.add_argument("--sandbox", action="store_true", help=_SANDBOX_HELP)


def deposit_draft_request(args: argparse.Namespace) -> DepositDraftRequest:
    """Build the ``deposit draft`` request from the parsed arguments."""
    return DepositDraftRequest(
        project=args.project,
        package=args.package,
        metadata=args.metadata,
        deposit_id=args.deposit_id,
        sandbox=args.sandbox,
    )


def escaped_draft_error(request: DepositDraftRequest, text: str) -> str:
    """Return the error ``text`` of ``request`` escaped, but the command that can end it as quoted.

    ``tether run`` shows the error of a ``deposit draft`` step by the same rule (#2454).
    """
    # The two errors with a command start with the id of the draft, which Zenodo can have made.
    held = re.match(
        rf"(?:Zenodo holds )?the draft ([0-9]+) on the {site_name(request.sandbox)} site", text
    )
    if held is None:
        return _escaped(text)
    given = {"--metadata": request.metadata, "--deposit-id": held[1]}
    where = (request.project, request.package)
    command = command_line("draft", *where, options=given, sandbox=request.sandbox)
    return _escaped_before(command, text)


def _draft_error(args: argparse.Namespace, error: Exception) -> str:
    """Return ``error`` escaped, but the draft command that can end it as it is quoted (#2411).

    The error of a metadata file keeps one line for each problem of the file.
    """
    text = str(error)
    head = f"the metadata file {args.metadata} has errors, so nothing was sent:"
    if isinstance(error, RequestRefused) and text.startswith(f"{head}\n"):
        problems = text.removeprefix(f"{head}\n").split("\n")
        return "\n".join(_escaped(line) for line in (head, *problems))
    return escaped_draft_error(deposit_draft_request(args), text)


def run_deposit_draft(args: argparse.Namespace) -> int:
    """Handle ``tether deposit draft``: exit 0, 1 or 2."""
    code, result = _call(
        _label(DEPOSIT_DRAFT, args.sandbox),
        deposit_draft_request(args),
        shown=partial(_draft_error, args),
    )
    if result is None:
        return code
    print(_site_line(result.site))
    verb = "Made" if result.made else "Continued"
    print(f"{verb} the draft {result.deposit_id}; the project records it, and its metadata is set")
    print(f"  manifest SHA-256: {result.manifest_sha256}")
    _print_notices(result.notices)
    where, options = (args.project, args.package), {"--deposit-id": result.deposit_id}
    print(f"  next: {command_line('upload', *where, options=options, sandbox=args.sandbox)}")
    return 0


def add_deposit_upload_parser(subparsers: argparse._SubParsersAction, summary: str) -> None:
    """Register ``tether deposit upload`` (the ``deposit upload`` service command)."""
    upload = _deposit_form(
        subparsers,
        "upload",
        summary,
        "Send each file of the package that the draft does not hold complete: a complete "
        "file is kept, and a file that is not complete is sent again from its start. The "
        "project's writer lock is held for the whole upload. After a stop, run it again. "
        f"Exit codes: 0 the draft is whole, 1 failed, 2 refused, {EXIT_PROBLEM} the draft "
        "is not whole after the upload.",
    )
    upload.add_argument("--deposit-id", type=_positive, metavar="ID", help=_DEPOSIT_ID_HELP)
    upload.add_argument("--sandbox", action="store_true", help=_SANDBOX_HELP)


def deposit_upload_request(args: argparse.Namespace) -> DepositUploadRequest:
    """Build the ``deposit upload`` request from the parsed arguments."""
    return DepositUploadRequest(
        project=args.project,
        package=args.package,
        deposit_id=args.deposit_id,
        sandbox=args.sandbox,
    )


def _progress() -> Callable[[int, int], None]:
    """Print the bytes sent on stderr at each tenth of the upload."""
    shown = [-1]

    def report(sent: int, total: int) -> None:
        tenth = sent * 10 // total if total > 0 else 10
        if tenth > shown[0]:
            shown[0] = tenth
            print(f"  sent {sent} of {total} bytes", file=sys.stderr)

    return report


def run_deposit_upload(args: argparse.Namespace) -> int:
    """Handle ``tether deposit upload``: exit 0, 1, 2 or 3."""
    code, result = _call(
        _label(DEPOSIT_UPLOAD, args.sandbox),
        deposit_upload_request(args),
        shown=_escaped,
        progress=_progress(),
    )
    if result is None:
        return code
    state = result.reconciliation
    print(_site_line(result.site))
    _print_notices(result.notices)
    if not state.whole:
        print(f"The draft {result.deposit_id} is not whole after the upload:")
        _print_files(state)
        return EXIT_PROBLEM
    print(f"The draft {result.deposit_id} holds each file of the package complete")
    print(f"  files: {len(state.complete)}")
    print("  warning: a publication cannot be undone")
    arguments = (args.project, args.package, str(result.deposit_id))
    print(f"  next: {command_line('publish', *arguments, sandbox=args.sandbox)}")
    return 0


def add_deposit_reconcile_parser(subparsers: argparse._SubParsersAction, summary: str) -> None:
    """Register ``tether deposit reconcile`` (the ``deposit reconcile`` service command)."""
    reconcile = _deposit_form(
        subparsers,
        "reconcile",
        summary,
        "Compare the files of the draft with the files of the package, by size and MD5. "
        "Nothing changes and no lock is taken. Exit codes: 0 the draft is whole, 1 failed, "
        f"2 refused, {EXIT_PROBLEM} the draft is not whole.",
    )
    reconcile.add_argument("--deposit-id", type=_positive, metavar="ID", help=_DEPOSIT_ID_HELP)
    reconcile.add_argument("--sandbox", action="store_true", help=_SANDBOX_HELP)
    reconcile.add_argument("--json", action="store_true", help="print the result as JSON")


def deposit_reconcile_request(args: argparse.Namespace) -> DepositReconcileRequest:
    """Build the ``deposit reconcile`` request from the parsed arguments."""
    return DepositReconcileRequest(
        project=args.project,
        package=args.package,
        deposit_id=args.deposit_id,
        sandbox=args.sandbox,
    )


def run_deposit_reconcile(args: argparse.Namespace) -> int:
    """Handle ``tether deposit reconcile``: exit 0, 1, 2 or 3."""
    code, result = _call(
        _label(DEPOSIT_RECONCILE, args.sandbox), deposit_reconcile_request(args), shown=_escaped
    )
    if result is None:
        return code
    state = result.reconciliation
    if args.json:
        print(json.dumps(result.to_dict(), indent=2))
    else:
        print(_site_line(result.site))
        word = "whole" if state.whole else "not whole"
        print(f"The draft {result.deposit_id} is {word}: {len(state.complete)} files complete")
        _print_files(state)
    return 0 if state.whole else EXIT_PROBLEM


def add_deposit_status_parser(subparsers: argparse._SubParsersAction, summary: str) -> None:
    """Register ``tether deposit status`` (the ``deposit status`` service command)."""
    status = _deposit_form(
        subparsers,
        "status",
        summary,
        "Print each deposit of the project on the site. A draft is read on Zenodo; when "
        "Zenodo shows it as published and --package gives its package, the files of the "
        "record are checked against the package and the project stores the publication. "
        "Exit codes: 0 read, 1 a deposit could not be read or its publication could not be "
        "checked or stored, 2 refused.",
        package=False,
    )
    status.add_argument(
        "--deposit-id", type=_positive, metavar="ID", help="print only this deposit"
    )
    status.add_argument(
        "--package",
        metavar="PACKAGE",
        help="the package folder of a draft that Zenodo shows as published: its files are "
        "checked against the record before the publication is stored",
    )
    status.add_argument("--sandbox", action="store_true", help=_SANDBOX_HELP)
    status.add_argument("--json", action="store_true", help="print the result as JSON")


def deposit_status_request(args: argparse.Namespace) -> DepositStatusRequest:
    """Build the ``deposit status`` request from the parsed arguments."""
    return DepositStatusRequest(
        project=args.project,
        deposit_id=args.deposit_id,
        package=args.package,
        sandbox=args.sandbox,
    )


def _remote_text(remote: RemoteDeposit) -> str:
    """Return the state that Zenodo gave, with the DOI of a published record (#2006)."""
    doi = f", {remote.doi}" if remote.published and remote.doi else ""
    return f"{remote.state}{doi}"


def run_deposit_status(args: argparse.Namespace) -> int:
    """Handle ``tether deposit status``: exit 0, 1 or 2."""
    code, result = _call(
        _label(DEPOSIT_STATUS, args.sandbox), deposit_status_request(args), shown=_escaped
    )
    if result is None:
        return code
    if args.json:
        print(json.dumps(result.to_dict(), indent=2))
        return 1 if result.problem() else 0
    print(_site_line(result.site))
    if not result.deposits:
        print(f"The project holds no deposit on the {result.site} site")
    for state in result.deposits:
        row = state.record
        if state.error:
            print(_escaped(f"Deposit {row.deposit_id}: {row.state}; {state.error}"))
            if state.remote is not None:
                print(_escaped(f"  on Zenodo: {_remote_text(state.remote)}"))
        elif row.is_draft:
            remote = state.remote
            files = len(remote.files) if remote is not None else 0
            shown = remote.state if remote is not None else "not read"
            line = f"Deposit {row.deposit_id}: draft; Zenodo shows {shown}, {files} files"
            print(_escaped(line))
        else:
            now = " (stored now)" if state.stored else ""
            line = f"Deposit {row.deposit_id}: published{now}: {row.doi}, {row.record_url}"
            print(_escaped(line))
            if row.is_publication:
                print(_escaped(f"  citation: {row.citation()}"))
    return 1 if result.problem() else 0


def add_deposit_publish_parser(subparsers: argparse._SubParsersAction) -> None:
    """Register ``tether deposit publish``, which has no registered command (card B3)."""
    publish = _deposit_form(
        subparsers,
        "publish",
        "publish a draft of the project on Zenodo; a publication cannot be undone",
        "Publish the draft deposit_id of the project. The deposit id is the confirmation: "
        "the project must hold it as a draft on the site, bound to the package, and the "
        "draft must hold each file of the package complete and no other file. A publication "
        "cannot be undone. No recipe can run this form. Exit codes: 0 published and stored, "
        "1 not published, not confirmed or not stored (the message says what to do), 2 "
        "refused, nothing sent.",
    )
    publish.add_argument("deposit_id", type=_positive, help="the deposit id of the draft")
    publish.add_argument("--sandbox", action="store_true", help=_SANDBOX_HELP)


def _publish_error(args: argparse.Namespace, error: Exception) -> str:
    """Return ``error`` escaped, but the status command that can end it as it is quoted.

    An error can hold a message of Zenodo or a stored DOI (#2350).
    """
    given = {"--package": args.package, "--deposit-id": args.deposit_id}
    command = command_line("status", args.project, options=given, sandbox=args.sandbox)
    return _escaped_before(command, str(error))


def run_deposit_publish(args: argparse.Namespace) -> int:
    """Handle ``tether deposit publish``: exit 0, 1 or 2."""
    from tether.services.deposit import publish  # noqa: PLC0415

    label = _label("deposit publish", args.sandbox)
    try:
        result = publish(args.project, args.package, args.deposit_id, sandbox=args.sandbox)
    except RequestRefused as exc:
        print(f"tether {label}: {_publish_error(args, exc)}", file=sys.stderr)
        return 2
    except CommandFailed as exc:
        print(f"tether {label}: {_publish_error(args, exc)}", file=sys.stderr)
        return 1
    row, publication = result.record, result.publication
    print(_site_line(result.site))
    line = f"Published the draft {row.deposit_id}: {publication.doi}, {publication.record_url}"
    print(_escaped(line))
    print("  A publication cannot be undone. The project stores the record.")
    if row.is_publication:
        print(_escaped(f"  citation: {row.citation()}"))
    else:
        print("  This is a test on the sandbox site: its DOI does not resolve.")
    return 0


def add_deposit_token_parser(subparsers: argparse._SubParsersAction) -> None:
    """Register ``tether deposit token``, which has no registered command (#956)."""
    token = _form(
        subparsers,
        "deposit",
        "token",
        "keep, test or remove the Zenodo token of a site on this computer",
        "store asks for the personal access token of a Zenodo account at a prompt that does not "
        "show it, and keeps it in the credential store of this computer. test asks Zenodo "
        "whether it accepts the token, and changes nothing there. remove takes the token out of "
        "the credential store. Never give the token as an argument. Exit codes: 0 done, 1 the "
        "store or Zenodo refused, 2 bad arguments or a token that cannot be one.",
    )
    # Neither a choice nor a flag of argparse refuses a word here: its error repeats the word,
    # which can be a token.
    token.add_argument(
        "action", nargs="*", metavar="{" + ",".join(_TOKEN_ACTIONS) + "}", help="what to do"
    )
    token.add_argument("--token", nargs="?", const="", help=argparse.SUPPRESS)
    token.add_argument("--sandbox", action="store_true", help=_TOKEN_SITE_HELP)


def _typed_token(site: str) -> str:
    """Ask for the token of ``site`` at a prompt that does not show what is typed."""
    import getpass  # noqa: PLC0415
    import warnings  # noqa: PLC0415

    from tether.deposit.zenodo import SITES, TOKEN_VARIABLE  # noqa: PLC0415

    host = SITES[site].removeprefix("https://")
    with warnings.catch_warnings():
        # getpass warns, and then shows what is typed, where no terminal can hide it.
        warnings.simplefilter("error", getpass.GetPassWarning)
        try:
            return getpass.getpass(f"Token of {host} (it does not show): ")
        except (getpass.GetPassWarning, EOFError):
            raise RequestRefused(
                "this terminal cannot hide the token, so nothing was asked. Run the command in a "
                f"terminal window, or set the variable {TOKEN_VARIABLE} to the token"
            ) from None


def run_deposit_token(args: argparse.Namespace) -> int:
    """Handle ``tether deposit token``: exit 0, 1 or 2."""
    from tether.services.deposit import (  # noqa: PLC0415
        check_token,
        keep_token,
        remove_token,
        token_variable,
    )

    label, site = _label("deposit token", args.sandbox), site_name(args.sandbox)
    action = args.action[0] if len(args.action) == 1 else ""
    try:
        if args.token is not None or action not in _TOKEN_ACTIONS:
            raise RequestRefused(
                "give one action: store, test or remove. The token is never an argument: store "
                "asks for it. If you typed a token on the command line, make a new one on Zenodo, "
                "because the history of the terminal can hold it"
            )
        if action == "store":
            done = f"The token is in {keep_token(site, _typed_token(site))}."
        elif action == "test":
            check_token(site)
            done = "Zenodo accepts the token. It does not say which scopes the token has."
        elif remove_token(site):
            done = "The token is removed from the credential store."
        else:
            done = "The credential store held no token of this site."
    except RequestRefused as exc:
        print(f"tether {label}: {_escaped(exc)}", file=sys.stderr)
        return 2
    except CommandFailed as exc:
        print(f"tether {label}: {_escaped(exc)}", file=sys.stderr)
        return 1
    print(_site_line(site))
    print(_escaped(done))
    variable = token_variable()
    if variable:
        print(f"  The variable {variable} is set, and Tether uses its token for either site.")
    return 0
