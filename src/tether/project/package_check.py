# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""The package check: every source present and verified, and the Zenodo limits (#952).

[`check_package`][] reads the projects of a package before it is written or uploaded
(FR-DEPOSIT-2). It writes nothing, the projects included.

* **Sources.** Each source of the plan ([`plan_package`][tether.project.package.plan_package])
  is read once and must have the checksum that its project records. The read is the
  link-again step of #638,
  [`check_relocated`][tether.services.movie_locations.check_relocated]. A source that is
  not at its path is listed with what that step needs to find it
  ([`MissingSource`][tether.project.package.MissingSource]); a file found again is given
  back in ``located``, for that project only, and checked the same way. A project, a source
  or a map file that cannot be read is listed too (#1899).
* **Cloud placeholders.** Reading a file that a cloud provider keeps as a placeholder
  downloads it. The check reads none unless the caller asks for the download (the
  maintainer's decision of 2026-12-23, the rule of PRD §5.4 and #638): it lists each one
  with its size, and the result is not a pass while one is listed.
* **Limits.** The package is compared with the limits of one Zenodo record,
  [`ZENODO_RECORD_LIMITS`][], which carry their source and the date they were read. They
  are not the storage of the draft that the upload will use, so this is an estimate. The
  size counts every file of the package, ``manifest.json`` and ``README.txt`` included.
* **Above a limit.** The check never divides a package into several records: Zenodo asks
  its users not to divide one data set only to get around its limit (the maintainer's
  decision of 2026-12-11). It never leaves a file out either. It gives [`Advice`][]
  instead: more storage for the one draft through Zenodo's Manage storage, one ZIP archive
  that keeps every source when there are too many files, and, when the package is larger
  than one record can get, to keep it on this computer and ask Zenodo support or use
  another repository.
* **Notes.** The notes of the plan say what changed since an analysis set was frozen or a
  result was exported, and which figure files of a result were not given (#2432). They do
  not stop the package (#2431).

[`PackageCheck.to_json`][] gives the result and the advice as one JSON report. The report
holds local paths of this computer, so it is not a file of the package.
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable, Mapping

    from tether.project.jobs import CancelToken
    from tether.project.package import MissingSource, PackagePlan, PlannedFile

__all__ = [
    "QUOTA_GUIDE",
    "REPORT_FORMAT",
    "REPORT_VERSION",
    "SIZE_LIMITS_PAGE",
    "SUPPORT_PAGE",
    "ZENODO_RECORD_LIMITS",
    "Advice",
    "PackageCheck",
    "RecordLimits",
    "check_package",
]

REPORT_FORMAT = "tether-package-check"
REPORT_VERSION = 1
#: The kinds of a source registry file (#912): the files whose checksum the check reads.
_SOURCE_KINDS = ("movie", "bead_video", "map_image")
#: ``manifest.json`` and ``README.txt``, which a package holds besides its entries.
_SHARED_FILES = 2


@dataclass(frozen=True)
class RecordLimits:
    """The limits of one record of a repository, and where they come from.

    ``max_bytes`` and ``max_files`` are what one record takes without a request.
    ``max_quota_bytes`` is the most storage that one record can get with more quota.
    ``source`` names the documentation the values were read from, and ``read_on`` the date
    (ISO 8601) they were read. To check against the storage that a draft was given, pass
    ``dataclasses.replace(ZENODO_RECORD_LIMITS, max_bytes=...)``.
    """

    max_bytes: int
    max_files: int
    max_quota_bytes: int
    source: str
    read_on: str

    def to_dict(self) -> dict[str, Any]:
        """Return the limits as the report writes them."""
        return {
            "max_bytes": self.max_bytes,
            "max_files": self.max_files,
            "max_quota_bytes": self.max_quota_bytes,
            "source": self.source,
            "read_on": self.read_on,
        }


#: The limits of one Zenodo record: 50 GB (decimal, 50 * 10**9 bytes) and 100 files, and up
#: to 200 GB with the extra quota. The help pages say "100 files and 50GB" for the upload of
#: one record and up to 200GB with more quota. The site's own configuration (``invenio.cfg``
#: of zenodo/zenodo-rdm at commit 7f80f79f2698d26c7399891edf90b93142b1a6b3) gives
#: ``APP_RDM_DEPOSIT_FORM_QUOTA = {"maxFiles": 100, "maxStorage": 5 * 10**10}``,
#: ``RDM_FILES_DEFAULT_QUOTA_SIZE = 50 * 10**9`` and
#: ``RDM_FILES_DEFAULT_MAX_ADDITIONAL_QUOTA_SIZE = 150 * 10**9``. Read again before a
#: release: Zenodo can change them.
ZENODO_RECORD_LIMITS = RecordLimits(
    max_bytes=50 * 10**9,
    max_files=100,
    max_quota_bytes=200 * 10**9,
    source="https://help.zenodo.org/docs/deposit/manage-quota/ and the zenodo-rdm "
    "invenio.cfg at 7f80f79f2698d26c7399891edf90b93142b1a6b3",
    read_on="2026-12-11",
)
#: Zenodo's guide to more storage for one draft (Manage storage), as the site's own text
#: links it.
QUOTA_GUIDE = "https://help.zenodo.org/docs/deposit/manage-quota/"
#: Zenodo's page on its size limits, which asks users not to divide one data set over
#: several records only to get around the limit.
SIZE_LIMITS_PAGE = (
    "https://support.zenodo.org/help/en-gb/1-upload-deposit/"
    "80-what-are-the-size-limitations-of-zenodo"
)
#: Where a user asks Zenodo for help.
SUPPORT_PAGE = "https://zenodo.org/support"


@dataclass(frozen=True)
class Advice:
    """What the user can do about one limit: ``code`` names it, ``text`` says it.

    The codes are ``quota`` (more storage for the one draft), ``zip`` (one ZIP archive for
    many files) and ``keep_local`` (larger than one record can get).
    """

    code: str
    text: str

    def to_dict(self) -> dict[str, str]:
        """Return the advice as the report writes it."""
        return {"code": self.code, "text": self.text}


@dataclass(frozen=True)
class PackageCheck:
    """The result of [`check_package`][]: what stops the package, its size and the limits.

    ``missing`` names each project, source or map file that is not found or cannot be read,
    with ``relink`` holding what the link-again step needs for each missing source.
    ``unverified`` names each source whose project records no checksum, and
    ``wrong_checksum`` each file that is not the one its project records or that changed
    during the check. ``placeholders`` names each file that was not read because a cloud
    provider keeps its data, with the bytes that its read downloads. ``notes`` says what
    changed since an analysis set was frozen or a result was exported, and which figure files
    of a result were not given (``PackagePlan.notes``); a note does not make a package not
    ready. ``size`` and ``files`` count the files that were found, ``manifest.json`` and
    ``README.txt`` included; a project, a map file or a figure file that was not read is not
    counted. ``inputs`` holds the projects, map files and figure files that were given and each
    source that was found (a source that shares its entry with another one, and a source with no
    recorded checksum with its frame files, included). It is not in the report; a writer of the
    report uses it to refuse to replace an input.
    """

    checked_utc: str
    missing: tuple[str, ...]
    unverified: tuple[str, ...]
    wrong_checksum: tuple[str, ...]
    relink: tuple[MissingSource, ...]
    size: int
    files: int
    limits: RecordLimits
    inputs: tuple[Path, ...] = ()
    placeholders: tuple[str, ...] = ()
    notes: tuple[str, ...] = ()

    @property
    def sources_ok(self) -> bool:
        """Whether every source was read and has the checksum its project records."""
        return not (self.missing or self.unverified or self.wrong_checksum or self.placeholders)

    @property
    def within_limits(self) -> bool:
        """Whether the whole package fits one record without a request."""
        return self.size <= self.limits.max_bytes and self.files <= self.limits.max_files

    @property
    def ready(self) -> bool:
        """Whether the package can be written and uploaded as one record."""
        return self.sources_ok and self.within_limits

    def advice(self) -> tuple[Advice, ...]:
        """Return what the user can do about each limit that the package is above."""
        limits = self.limits
        found = []
        if limits.max_bytes < self.size <= limits.max_quota_bytes:
            found.append(
                Advice(
                    "quota",
                    f"The package has {self.size} bytes; one Zenodo record takes "
                    f"{limits.max_bytes} bytes. Give more storage to this one draft with "
                    f"Manage storage ({QUOTA_GUIDE}): one record can get up to "
                    f"{limits.max_quota_bytes} bytes when your extra quota allows it. If it "
                    "does not, keep the package on this computer and ask Zenodo support "
                    f"({SUPPORT_PAGE}) or use another repository.",
                )
            )
        if self.files > limits.max_files:
            found.append(
                Advice(
                    "zip",
                    f"The package has {self.files} files; one Zenodo record takes "
                    f"{limits.max_files}. Put the files in one ZIP archive that keeps every "
                    "source, manifest.json and README.txt.",
                )
            )
        if self.size > limits.max_quota_bytes:
            found.append(
                Advice(
                    "keep_local",
                    f"The package has {self.size} bytes; one Zenodo record can get at most "
                    f"{limits.max_quota_bytes} bytes. Keep the package on this computer and "
                    f"ask Zenodo support ({SUPPORT_PAGE}) or use another repository.",
                )
            )
        return tuple(found)

    def notices(self) -> tuple[str, ...]:
        """Return the advice as text, after the reason the package is not divided."""
        advice = self.advice()
        if not advice:
            return ()
        reason = (
            "Tether does not divide one data set over several records and leaves no file "
            "out: Zenodo asks its users not to divide a data set only to get around its "
            f"limits ({SIZE_LIMITS_PAGE}). Limits from {self.limits.source}, read on "
            f"{self.limits.read_on}."
        )
        return (reason, *(a.text for a in advice))

    def to_json(self) -> str:
        """Return the JSON report: the result, the size, the limits and the advice."""
        from tether import __version__  # noqa: PLC0415

        relink = [
            {"project": m.project.name, "source_id": m.source_id, "name": m.name}
            | {"sha256": m.sha256}
            for m in self.relink
        ]
        data = {
            "format": REPORT_FORMAT,
            "version": REPORT_VERSION,
            "checked_utc": self.checked_utc,
            "tether_version": str(__version__),
            "ready": self.ready,
            "sources_ok": self.sources_ok,
            "missing": list(self.missing),
            "unverified": list(self.unverified),
            "wrong_checksum": list(self.wrong_checksum),
            "placeholders": list(self.placeholders),
            "notes": list(self.notes),
            "relink": relink,
            "size": self.size,
            "files": self.files,
            "limits": self.limits.to_dict(),
            "within_limits": self.within_limits,
            "advice": [a.to_dict() for a in self.advice()],
            "notices": list(self.notices()),
        }
        return json.dumps(data, indent=2, sort_keys=True, ensure_ascii=False) + "\n"

    def write_report(self, path: str | os.PathLike[str]) -> None:
        """Write [`to_json`][tether.project.package_check.PackageCheck.to_json] to ``path``."""
        Path(path).write_text(self.to_json(), encoding="utf-8", newline="\n")


def _label(planned: PlannedFile) -> str:
    """Name a source for the user: each project that records it, its name and its id."""
    named = sorted(
        f"{link['project'].rsplit('/', 1)[-1]}: {planned.source.name} ({link['source_id']})"
        for link in planned.links
        if link.get("rel") == "source"
    )
    return "; ".join(named) or planned.source.name


def _read_size(planned: PlannedFile, plan: PackagePlan) -> int:
    """Return the planned bytes that the read of a source takes: its own and its frames'."""
    from tether.io.movie_identity import frame_folder  # noqa: PLC0415

    folder = frame_folder(planned.source)
    if folder is None:
        return planned.size
    frames = {f.source: f.size for f in (*plan.files, *plan.duplicates) if f.kind == "movie_frame"}
    return planned.size + sum(size for f, size in frames.items() if folder in f.parents)


def check_package(
    projects: Iterable[str | os.PathLike[str]],
    *,
    map_files: Iterable[str | os.PathLike[str]] = (),
    analysis_sets: Iterable[str] = (),
    results: Iterable[str] = (),
    figure_files: Iterable[str | os.PathLike[str]] = (),
    located: Mapping[tuple[str | os.PathLike[str], str], str | os.PathLike[str]] | None = None,
    download: bool = False,
    limits: RecordLimits = ZENODO_RECORD_LIMITS,
    checked_utc: str | None = None,
    cancel: CancelToken | None = None,
    progress: Callable[[int, int], None] | None = None,
) -> PackageCheck:
    """Check the package of ``projects`` before it is written or uploaded (FR-DEPOSIT-2).

    The plan is [`plan_package`][tether.project.package.plan_package] with ``map_files``,
    ``analysis_sets``, ``results`` (#1853), ``figure_files`` (#2432) and ``located`` (the
    project and the source id of a [`MissingSource`][tether.project.package.MissingSource], and
    the file found again for it). Each source of the plan is then read once with the link-again
    step of #638, [`check_relocated`][tether.services.movie_locations.check_relocated], against the
    checksum that its project records; a source that shares its entry with another one
    (``PackagePlan.duplicates``) is read too. A source whose read gives another number of bytes
    than the plan is listed as changed, so the size of a result with no such source is the
    size of the bytes that were verified. Nothing is written, and the package is never
    divided.

    A project, a source or a map file that cannot be read is listed in ``missing``. A cloud
    placeholder is listed in ``placeholders`` and not read, unless ``download`` is true: the
    read then downloads it, so a front end asks the user first (PRD §5.4).

    The size and the number of files are compared with ``limits``. That result is an estimate
    under the limits it was given: the default holds the limits that Zenodo documented on
    ``ZENODO_RECORD_LIMITS.read_on``, and nothing here reads the storage of the draft that
    the upload will use. Give the storage of that draft in ``limits`` when it is known.

    ``cancel`` is asked before the plan and between the blocks of every read, the plan's
    reads of the projects and map files included; ``progress(read, total)`` counts the bytes
    of the sources read, the frame files of a ``.vsi`` included, and ``total`` leaves out each
    placeholder once the check has passed it. ``checked_utc`` defaults to now.

    Raises
    ------
    PackageError
        As [`plan_package`][tether.project.package.plan_package] raises it.
    JobCancelled
        If ``cancel`` is cancelled.
    """
    from tether.project.package import (  # noqa: PLC0415
        placeholder_text,
        plan_package,
        shared_bytes,
    )
    from tether.project.sources import RelinkRefused, SourceReplaced  # noqa: PLC0415
    from tether.services.movie_locations import check_relocated, is_placeholder  # noqa: PLC0415

    if cancel is not None:
        cancel.raise_if_cancelled()
    projects, map_files, figure_files = tuple(projects), tuple(map_files), tuple(figure_files)
    plan = plan_package(
        projects,
        map_files=map_files,
        analysis_sets=analysis_sets,
        results=results,
        figure_files=figure_files,
        located=located,
        download=download,
        cancel=cancel,
    )
    # A source with the recorded checksum and the name of another enters the package once,
    # but each of them is read: an intact copy never hides a changed one (#958).
    sources = [f for f in (*plan.files, *plan.duplicates) if f.kind in _SOURCE_KINDS]
    reads = [(f, _read_size(f, plan)) for f in sources]
    total = sum(size for _, size in reads)
    done = 0
    missing = list(plan.missing)
    wrong: list[str] = []
    placeholders = list(plan.placeholders)
    for planned, size in reads:
        # Asked just before the read: a provider can free a file while the check runs.
        if not download and is_placeholder(planned.source):
            placeholders.append(placeholder_text(_label(planned), planned.source))
            total -= size
            continue
        base = done
        verified = 0

        def report(read: int, _size: int, base: int = base, total: int = total) -> None:
            nonlocal verified
            verified = read  # every byte read so far, the frame files' included
            if progress is not None:
                progress(base + read, total)

        try:
            check_relocated(planned.source, planned.identity, cancel=cancel, progress=report)
        except RelinkRefused:
            wrong.append(f"{_label(planned)}: {planned.source} has another checksum")
        except SourceReplaced:
            wrong.append(f"{_label(planned)}: {planned.source} changed while it was read")
        except OSError as exc:
            missing.append(f"{_label(planned)}: {planned.source} cannot be read ({exc})")
        else:
            if verified != size:
                wrong.append(
                    f"{_label(planned)}: {planned.source} changed during the check: it had "
                    f"{size} bytes in the plan and {verified} bytes when it was read"
                )
        done = base + size
    if cancel is not None:
        cancel.raise_if_cancelled()
    return PackageCheck(
        checked_utc=checked_utc or datetime.now(UTC).isoformat(),
        missing=tuple(missing),
        unverified=plan.unverified,
        wrong_checksum=tuple(wrong),
        relink=plan.missing_sources,
        size=sum(f.size for f in plan.files) + shared_bytes(plan),
        files=len(plan.files) + _SHARED_FILES,
        limits=limits,
        inputs=(
            *(Path(p).absolute() for p in (*projects, *map_files, *figure_files)),
            *(f.source for f in (*plan.files, *plan.duplicates)),
            *plan.unverified_sources,
        ),
        placeholders=tuple(placeholders),
        notes=plan.notes,
    )
