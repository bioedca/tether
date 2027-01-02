# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""The commands of ``tether package``: write, check and verify a deposit package (#958).

Three registered service commands (ADR-0100) put the package of FR-DEPOSIT-1 and -2 on the
command line, and a recipe step can name each:

* ``package create`` plans the package of one or more projects and writes it into a new
  folder ([`plan_package`][tether.project.package.plan_package],
  [`write_package`][tether.project.package.write_package]). A plan that is not complete is
  refused before anything is written, and so is one with a cloud placeholder that the
  request does not permit it to download (#2204).
* ``package check`` is the check of #952 before a package is written or uploaded
  ([`check_package`][tether.project.package_check.check_package]), with its JSON report.
* ``package verify`` reads a written package again and lists each problem
  ([`verify_package`][tether.project.package.verify_package]).

No command writes a project, and none sends a request to a network. The core is imported
only when a command runs.
"""

from __future__ import annotations

import dataclasses
import hashlib
import json
import os
from pathlib import Path
from typing import TYPE_CHECKING, ClassVar

from tether.services.base import CommandFailed, Request, RequestRefused

if TYPE_CHECKING:
    from collections.abc import Iterable

    from tether.project.package_check import PackageCheck

__all__ = [
    "PACKAGE_CHECK",
    "PACKAGE_CREATE",
    "PACKAGE_VERIFY",
    "PackageCheckRequest",
    "PackageCheckResult",
    "PackageCreateRequest",
    "PackageCreateResult",
    "PackageVerifyRequest",
    "PackageVerifyResult",
    "run_check",
    "run_create",
    "run_verify",
]

PACKAGE_CREATE = "package create"
PACKAGE_CHECK = "package check"
PACKAGE_VERIFY = "package verify"

#: The largest file that can be an earlier report: a report holds no data, only names.
_REPORT_MAX = 16 << 20


@dataclasses.dataclass(frozen=True, kw_only=True)
class PackageCreateRequest(Request):
    """Write the package of ``projects`` into the new folder ``output``.

    ``map_files`` are the map files that the calibrations of the projects used: a project
    records only the name and the checksum of a map file (ADR-0146). ``analysis_sets`` and
    ``results`` name the frozen analysis sets and the result snapshots to put in the package, as
    [`plan_package`][tether.project.package.plan_package] reads them; each project that takes
    part in a set enters too (#1853). ``figure_files`` are figure files and provenance files of
    the exports of ``results``, found by their checksum (#2432). ``download`` permits the
    command to read a file that a cloud provider keeps as a placeholder, which downloads it.
    Without it, a package with a placeholder is refused and none is read (#2204).
    """

    COMMAND: ClassVar[str] = PACKAGE_CREATE
    PATH_FIELDS: ClassVar[tuple[str, ...]] = ("projects", "output", "map_files", "figure_files")

    projects: tuple[str, ...]
    output: str
    map_files: tuple[str, ...] = ()
    analysis_sets: tuple[str, ...] = ()
    results: tuple[str, ...] = ()
    figure_files: tuple[str, ...] = ()
    download: bool = False


@dataclasses.dataclass(frozen=True)
class PackageCreateResult:
    """The written package: its folder, the SHA-256 of its manifest, its files and bytes.

    ``files`` and ``size`` count each file of the package, ``manifest.json`` and
    ``README.txt`` included. ``notes`` says what changed in the projects since an analysis set
    was frozen or a result was exported, and which figure files of a result were not given.
    """

    output: Path
    manifest_sha256: str
    files: int
    size: int
    notes: tuple[str, ...] = ()


@dataclasses.dataclass(frozen=True, kw_only=True)
class PackageCheckRequest(Request):
    """Check the package of ``projects`` (#952); ``report`` is a path for the JSON report.

    ``analysis_sets``, ``results`` and ``figure_files`` are those of
    [`PackageCreateRequest`][] (#1853, #2432).
    ``download`` permits the check to read a file that a cloud provider keeps as a
    placeholder, which downloads it. Without it, the check lists each one and reads none
    (#1899).
    """

    COMMAND: ClassVar[str] = PACKAGE_CHECK
    PATH_FIELDS: ClassVar[tuple[str, ...]] = ("projects", "map_files", "figure_files", "report")

    projects: tuple[str, ...]
    map_files: tuple[str, ...] = ()
    analysis_sets: tuple[str, ...] = ()
    results: tuple[str, ...] = ()
    figure_files: tuple[str, ...] = ()
    report: str | None = None
    download: bool = False


@dataclasses.dataclass(frozen=True)
class PackageCheckResult:
    """The result of the check, and the JSON report it wrote (``None`` when none)."""

    check: PackageCheck
    report: Path | None = None

    def problem(self) -> str:
        """Return why a source stops the package, or ``""`` when every source is verified."""
        c = self.check
        if c.sources_ok:
            return ""
        return (
            f"{len(c.missing)} missing, {len(c.unverified)} without a recorded checksum, "
            f"{len(c.wrong_checksum)} with another checksum"
            + (f", {len(c.placeholders)} not on this disk" if c.placeholders else "")
        )


@dataclasses.dataclass(frozen=True, kw_only=True)
class PackageVerifyRequest(Request):
    """Read the written package folder ``package`` again and list each problem."""

    COMMAND: ClassVar[str] = PACKAGE_VERIFY
    PATH_FIELDS: ClassVar[tuple[str, ...]] = ("package",)

    package: str


@dataclasses.dataclass(frozen=True)
class PackageVerifyResult:
    """The problems of the package; an empty tuple means the package is whole."""

    package: Path
    manifest_sha256: str
    problems: tuple[str, ...]

    def problem(self) -> str:
        """Return the number of problems as text, or ``""`` when the package is whole."""
        return f"{len(self.problems)} problem(s) in the package" if self.problems else ""


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        while block := handle.read(1 << 20):
            digest.update(block)
    return digest.hexdigest()


def run_create(request: PackageCreateRequest) -> PackageCreateResult:
    """Plan and write the package; refuse a plan that is not complete or an existing folder."""
    from tether.project.package import (  # noqa: PLC0415
        MANIFEST_NAME,
        README_NAME,
        PackageError,
        plan_package,
        write_package,
    )

    output = Path(request.output)
    if output.exists():
        raise RequestRefused(f"{output} exists; a package is written into a new folder")
    try:
        plan = plan_package(
            request.projects,
            map_files=request.map_files,
            analysis_sets=request.analysis_sets,
            results=request.results,
            figure_files=request.figure_files,
            download=request.download,
        )
    except PackageError as exc:
        raise RequestRefused(str(exc)) from exc
    if not plan.complete:
        placeholders = plan.placeholders + plan.source_placeholders
        permit = "  To download the files not on this disk and write the package, give --download."
        raise RequestRefused(
            "\n".join(
                [
                    "the package is not complete, so nothing was written "
                    "(tether package check gives the report):",
                    *(f"  missing: {m}" for m in plan.missing),
                    *(f"  no recorded checksum: {u}" for u in plan.unverified),
                    *(f"  not on this disk: {p}" for p in placeholders),
                    *([permit] if placeholders else []),
                ]
            )
        )
    try:
        manifest = write_package(plan, output)
    except FileExistsError as exc:
        raise RequestRefused(f"{output} exists; a package is written into a new folder") from exc
    except PackageError as exc:
        raise CommandFailed(f"the package was not written: {exc}") from exc
    except OSError as exc:
        raise CommandFailed(f"the package was not written: {exc}") from exc
    shared = (output / MANIFEST_NAME).stat().st_size + (output / README_NAME).stat().st_size
    return PackageCreateResult(
        output=output,
        manifest_sha256=_sha256(output / MANIFEST_NAME),
        files=len(manifest.entries) + 2,
        size=sum(e.size for e in manifest.entries) + shared,
        notes=plan.notes,
    )


def _refuse_report_over(
    report: Path, inputs: Iterable[str | os.PathLike[str]], *, download: bool
) -> None:
    """Refuse a report path that is a file other than an earlier report of the check (#958).

    The report goes to a new file or over an earlier report. A file of ``inputs`` under any
    of its names (a link or a hard link included) is never replaced, even when its text
    looks like a report, and neither is any other file. A cloud placeholder is refused and not
    read, unless ``download`` permits the read (#1899).
    """
    from tether.project.package_check import REPORT_FORMAT  # noqa: PLC0415
    from tether.services.movie_locations import is_placeholder  # noqa: PLC0415

    if not report.exists():
        return
    for each in inputs:
        try:
            same = os.path.samefile(report, each)
        except OSError:
            continue  # an input that is not there is not the report
        if same:
            raise RequestRefused(
                f"{report} is a file that the check reads; the report is never written over "
                "an input of the check"
            )
    if not download and is_placeholder(report):
        raise RequestRefused(
            f"{report} exists and a cloud provider keeps its data, so Tether did not read it to "
            "see whether it is an earlier report; give another path, or permit the download"
        )
    try:
        earlier = (
            report.is_file()
            and report.stat().st_size <= _REPORT_MAX
            and json.loads(report.read_bytes()).get("format") == REPORT_FORMAT
        )
    except (OSError, ValueError, AttributeError):
        earlier = False
    if not earlier:
        raise RequestRefused(
            f"{report} exists and is not a report of tether package check; the report is "
            "written to a new file or over an earlier report"
        )


def run_check(request: PackageCheckRequest) -> PackageCheckResult:
    """Check the package of the projects and write the JSON report when one is asked for."""
    from tether.project.package import PackageError  # noqa: PLC0415
    from tether.project.package_check import check_package  # noqa: PLC0415

    if request.report is not None:
        given = (*request.projects, *request.map_files, *request.figure_files)
        _refuse_report_over(Path(request.report), given, download=request.download)
    try:
        check = check_package(
            request.projects,
            map_files=request.map_files,
            analysis_sets=request.analysis_sets,
            results=request.results,
            figure_files=request.figure_files,
            download=request.download,
        )
    except PackageError as exc:
        raise RequestRefused(str(exc)) from exc
    report = None
    if request.report is not None:
        report = Path(request.report)
        # Again, with each file that the check found: a source or a frame file is an input
        # too, and the check can take a long time.
        _refuse_report_over(report, check.inputs, download=request.download)
        try:
            check.write_report(report)
        except OSError as exc:
            raise CommandFailed(f"the report {report} could not be written: {exc}") from exc
    return PackageCheckResult(check=check, report=report)


def run_verify(request: PackageVerifyRequest) -> PackageVerifyResult:
    """Read the package again and return each problem; a read, nothing is written."""
    from tether.project.package import MANIFEST_NAME, PackageError, verify_package  # noqa: PLC0415

    package = Path(request.package)
    try:
        # One read of the manifest: the check and the digest are of the same bytes (#958).
        data = (package / MANIFEST_NAME).read_bytes()
    except FileNotFoundError as exc:
        raise RequestRefused(
            f"{package} is not a package that this Tether reads: it has no {MANIFEST_NAME}"
        ) from exc
    except OSError as exc:
        raise CommandFailed(f"the package {package} could not be read: {exc}") from exc
    try:
        problems = verify_package(package, data=data)
    except PackageError as exc:
        raise RequestRefused(f"{package} is not a package that this Tether reads: {exc}") from exc
    except OSError as exc:
        raise CommandFailed(f"the package {package} could not be read: {exc}") from exc
    digest = hashlib.sha256(data).hexdigest()
    return PackageVerifyResult(package=package, manifest_sha256=digest, problems=problems)
