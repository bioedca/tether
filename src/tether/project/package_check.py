# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""The package check: every source present and verified, the Zenodo limits, linked records (#952).

[`check_package`][] reads the projects of a package before it is written or uploaded
(FR-DEPOSIT-2). It writes nothing, the projects included.

* **Sources.** Each source of the plan ([`plan_package`][tether.project.package.plan_package])
  is read once and must have the checksum that its project records. The read is the
  link-again step of #638,
  [`check_relocated`][tether.services.movie_locations.check_relocated]. A source that is
  not at its path is listed with what that step needs to find it
  ([`MissingSource`][tether.project.package.MissingSource]); a file found again is given
  back in ``located`` and checked the same way.
* **Limits.** The package is compared with the limits of one Zenodo record,
  [`ZENODO_RECORD_LIMITS`][], which carry their source and the date they were read.
* **Linked records.** [`plan_records`][] divides the files into records that each fit
  those limits. No file is left out, and a ``.vsi`` movie stays in one record with its
  frame files (ADR-0153). Each record also holds ``manifest.json`` and ``README.txt``,
  so each one says what the whole package is. A file group that is larger than one record
  gets a record of its own, marked as over the limits: Zenodo accepts a request for a
  larger quota, and the check says so.

[`PackageCheck.to_json`][] gives the result and the plan as one JSON report. The report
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
    from tether.project.package import ManifestEntry, MissingSource, PlannedFile

__all__ = [
    "QUOTA_GUIDE",
    "REPORT_FORMAT",
    "REPORT_VERSION",
    "ZENODO_RECORD_LIMITS",
    "PackageCheck",
    "PlannedRecord",
    "RecordLimits",
    "RecordPlan",
    "check_package",
    "plan_records",
]

REPORT_FORMAT = "tether-package-check"
REPORT_VERSION = 1
#: The kinds of a source registry file (#912): the files whose checksum the check reads.
_SOURCE_KINDS = ("movie", "bead_video", "map_image")
#: The files that every record of a plan holds besides its own share.
_SHARED_FILES = 2


@dataclass(frozen=True)
class RecordLimits:
    """The most bytes and files that one record of a repository takes, and where they come from.

    ``source`` names the documentation the values were read from, and ``read_on`` the date
    (ISO 8601) they were read.
    """

    max_bytes: int
    max_files: int
    source: str
    read_on: str

    def to_dict(self) -> dict[str, Any]:
        """Return the limits as the report writes them."""
        return {
            "max_bytes": self.max_bytes,
            "max_files": self.max_files,
            "source": self.source,
            "read_on": self.read_on,
        }


#: The limits of one Zenodo record: 50 GB (decimal, 50 * 10**9 bytes) and 100 files. The
#: help page says "100 files and 50GB" for the upload of one record; the site's own
#: configuration (``APP_RDM_DEPOSIT_FORM_QUOTA`` and ``RDM_FILES_DEFAULT_QUOTA_SIZE`` in
#: ``invenio.cfg`` of zenodo/zenodo-rdm, commit 7f80f79f2698d26c7399891edf90b93142b1a6b3)
#: gives ``maxFiles: 100`` and ``50 * 10**9``. Read again before a release: Zenodo can change
#: them.
ZENODO_RECORD_LIMITS = RecordLimits(
    max_bytes=50 * 10**9,
    max_files=100,
    source="https://help.zenodo.org/docs/deposit/manage-files/ and the zenodo-rdm "
    "invenio.cfg at 7f80f79f2698d26c7399891edf90b93142b1a6b3",
    read_on="2026-12-11",
)
#: Zenodo's guide to more storage for one record, as the site's own text links it.
QUOTA_GUIDE = "https://help.zenodo.org/docs/deposit/manage-quota/"


@dataclass(frozen=True)
class PlannedRecord:
    """One record of a [`RecordPlan`][]: its files and its totals with the shared files."""

    number: int
    paths: tuple[str, ...]
    size: int
    files: int
    within_limits: bool

    def to_dict(self) -> dict[str, Any]:
        """Return the record as the report writes it."""
        return {
            "record": self.number,
            "size": self.size,
            "files": self.files,
            "within_limits": self.within_limits,
            "paths": list(self.paths),
        }


@dataclass(frozen=True)
class RecordPlan:
    """The files of a package, divided into records ([`plan_records`][])."""

    records: tuple[PlannedRecord, ...]
    limits: RecordLimits

    @property
    def linked(self) -> bool:
        """Whether the package needs more than one record."""
        return len(self.records) > 1

    @property
    def within_limits(self) -> bool:
        """Whether every record of the plan fits the limits."""
        return all(record.within_limits for record in self.records)


def _group(entry: PlannedFile | ManifestEntry) -> str:
    """Return the path of the file that ``entry`` goes with: its ``.vsi`` file, or itself."""
    for link in entry.links:
        if link.get("rel") == "part_of" and link.get("entry"):
            return link["entry"]
    return entry.path


def plan_records(
    files: Iterable[PlannedFile | ManifestEntry],
    *,
    limits: RecordLimits = ZENODO_RECORD_LIMITS,
    shared_size: int = 0,
) -> RecordPlan:
    """Divide ``files`` into records that each fit ``limits``; leave no file out.

    A ``movie_frame`` file goes with the ``.vsi`` file that its ``part_of`` link names, so a
    movie is never divided. Each record also holds the two shared files, ``manifest.json``
    and ``README.txt``, of ``shared_size`` bytes together. The groups are placed largest
    first, each in the first record it fits (first fit decreasing), so the plan of the same
    files is always the same. A group that does not fit an empty record gets a record of its
    own with ``within_limits`` false: it needs a larger quota, and it is never left out.
    """
    groups: dict[str, list[PlannedFile | ManifestEntry]] = {}
    for entry in files:
        groups.setdefault(_group(entry), []).append(entry)
    room_bytes = limits.max_bytes - shared_size
    room_files = limits.max_files - _SHARED_FILES
    order = sorted(
        groups.items(), key=lambda item: (-sum(e.size for e in item[1]), -len(item[1]), item[0])
    )
    bins: list[tuple[list[str], list[int], bool]] = []
    for _key, members in order:
        size = sum(e.size for e in members)
        paths = [e.path for e in members]
        if size > room_bytes or len(members) > room_files:
            bins.append((paths, [size], False))
            continue
        for held, sizes, fits in bins:
            if fits and sum(sizes) + size <= room_bytes and len(held) + len(members) <= room_files:
                held.extend(paths)
                sizes.append(size)
                break
        else:
            bins.append((paths, [size], True))
    records = tuple(
        PlannedRecord(
            number,
            tuple(sorted(held)),
            sum(sizes) + shared_size,
            len(held) + _SHARED_FILES,
            fits,
        )
        for number, (held, sizes, fits) in enumerate(bins, start=1)
    )
    return RecordPlan(records, limits)


@dataclass(frozen=True)
class PackageCheck:
    """The result of [`check_package`][]: what stops the package, its size and its plan.

    ``missing`` names each source or map file that is not found or cannot be read, with
    ``relink`` holding what the link-again step needs for each missing source.
    ``unverified`` names each source whose project records no checksum, and
    ``wrong_checksum`` each file that is not the one its project records. ``size`` and
    ``files`` count the files that were found, with the shared ``manifest.json`` and
    ``README.txt`` once.
    """

    checked_utc: str
    missing: tuple[str, ...]
    unverified: tuple[str, ...]
    wrong_checksum: tuple[str, ...]
    relink: tuple[MissingSource, ...]
    size: int
    files: int
    plan: RecordPlan

    @property
    def sources_ok(self) -> bool:
        """Whether every source is present and has the checksum its project records."""
        return not (self.missing or self.unverified or self.wrong_checksum)

    @property
    def fits_one_record(self) -> bool:
        """Whether the whole package fits one record."""
        return not self.plan.linked and self.plan.within_limits

    @property
    def ready(self) -> bool:
        """Whether the package can be written and uploaded as the plan says."""
        return self.sources_ok and self.plan.within_limits

    def notices(self) -> tuple[str, ...]:
        """Return what the user must know about the limits before an upload."""
        if self.fits_one_record:
            return ()
        limits = self.plan.limits
        notes = [
            f"The package has {self.size} bytes in {self.files} files; one Zenodo record "
            f"takes {limits.max_bytes} bytes and {limits.max_files} files "
            f"({limits.source}, read on {limits.read_on}). Zenodo accepts a request for a "
            f"larger quota for one record: {QUOTA_GUIDE}"
        ]
        if self.plan.within_limits:
            notes.append(
                f"Without a larger quota the package goes into {len(self.plan.records)} "
                "linked records, as the plan shows. No file is left out."
            )
        notes += [
            f"Record {record.number} ({record.paths[0]}) is larger than one record even "
            "alone. Request a larger quota for it; no file is left out to fit."
            for record in self.plan.records
            if not record.within_limits
        ]
        return tuple(notes)

    def to_json(self) -> str:
        """Return the JSON report: the result, the limits, the plan and the notices."""
        from tether import __version__  # noqa: PLC0415

        relink = [
            {
                "project": s.project.name,
                "source_id": s.source_id,
                "name": s.name,
                "sha256": s.sha256,
            }
            for s in self.relink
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
            "relink": relink,
            "size": self.size,
            "files": self.files,
            "limits": self.plan.limits.to_dict(),
            "fits_one_record": self.fits_one_record,
            "records": [record.to_dict() for record in self.plan.records],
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


def check_package(
    projects: Iterable[str | os.PathLike[str]],
    *,
    map_files: Iterable[str | os.PathLike[str]] = (),
    located: Mapping[str, str | os.PathLike[str]] | None = None,
    limits: RecordLimits = ZENODO_RECORD_LIMITS,
    checked_utc: str | None = None,
    cancel: CancelToken | None = None,
    progress: Callable[[int, int], None] | None = None,
) -> PackageCheck:
    """Check the package of ``projects`` before it is written or uploaded (FR-DEPOSIT-2).

    The plan is [`plan_package`][tether.project.package.plan_package] with ``map_files``
    and ``located`` (a source id and the file found again for it). Each source of the plan
    is then read once with the link-again step of #638,
    [`check_relocated`][tether.services.movie_locations.check_relocated], against the
    checksum that its project records. The size and the number of files are compared with
    ``limits``, and [`plan_records`][] divides the package into records. Nothing is written.

    ``cancel`` is asked between blocks; ``progress(read, total)`` counts the bytes of the
    sources read. ``checked_utc`` defaults to now.

    Raises
    ------
    PackageError
        As [`plan_package`][tether.project.package.plan_package] raises it.
    JobCancelled
        If ``cancel`` is cancelled.
    """
    from tether.project.package import plan_package, shared_bytes  # noqa: PLC0415
    from tether.project.sources import RelinkRefused, SourceReplaced  # noqa: PLC0415
    from tether.services.movie_locations import check_relocated  # noqa: PLC0415

    plan = plan_package(projects, map_files=map_files, located=located)
    sources = [f for f in plan.files if f.kind in _SOURCE_KINDS]
    # The bytes that the read of each source takes: a .vsi file and its frame files.
    read_size = {f.path: f.size for f in sources}
    for planned in plan.files:
        group = _group(planned)
        if group != planned.path and group in read_size:
            read_size[group] += planned.size
    total = sum(read_size.values())
    done = 0
    missing = list(plan.missing)
    wrong: list[str] = []
    for planned in sources:
        base = done

        def report(read: int, _size: int, base: int = base) -> None:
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
        done = base + read_size[planned.path]
    if cancel is not None:
        cancel.raise_if_cancelled()
    shared = shared_bytes(plan)
    return PackageCheck(
        checked_utc=checked_utc or datetime.now(UTC).isoformat(),
        missing=tuple(missing),
        unverified=plan.unverified,
        wrong_checksum=tuple(wrong),
        relink=plan.missing_sources,
        size=sum(f.size for f in plan.files) + shared,
        files=len(plan.files) + _SHARED_FILES,
        plan=plan_records(plan.files, limits=limits, shared_size=shared),
    )
