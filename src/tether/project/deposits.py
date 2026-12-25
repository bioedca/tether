# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""The deposit records of a project: where its data is on Zenodo (#957, ADR-0166).

After a deposit, the project says where its data is published, so a later figure can cite
the record (G06: "Save DOI + record version"). Each deposit of the project is one row of
``/deposits/table`` (schema version 6, [`DEPOSITS_DTYPE`][tether.io.schema.DEPOSITS_DTYPE]),
found by its site and its deposit id:

* **A draft.** [`record_draft`][] stores the draft that the Zenodo client made or opened
  ([`tether.deposit.zenodo.Draft`][]): its site, its deposit id and the SHA-256 of the
  ``manifest.json`` that it is bound to. A later run reads it with [`read_deposits`][] and
  continues it. A draft row holds no DOI.
* **A publication.** [`record_publication`][] stores a record that Tether read as published
  ([`tether.deposit.zenodo.Publication`][]), with the title, the authors and the publication
  date that it published. The draft row of the same deposit becomes published. A published
  row never changes again.
* **More than one record.** A new version of a Zenodo record has a new deposit id, so it
  gets a new row, and the rows of the earlier versions stay. The rows are in the order that
  the project first stored them.
* **The sandbox.** A row of the sandbox site is a test and never a publication:
  [`DepositRecord.is_publication`][] is ``False`` and
  [`DepositRecord.citation`][] refuses it. A sandbox DOI does not resolve, so the record URL
  is the link of a sandbox record.

[`DepositRecord.citation`][] gives the citation text of a published data set in the form of
the DataCite Metadata Schema 4.4: *Creator (PublicationYear): Title. Version. Publisher.
(resourceTypeGeneral). Identifier*, with the DOI as a ``https://doi.org/`` link.

Every write needs the single-writer lock (PRD §7.10), and each is one guarded write: a
staged copy that one atomic replace publishes (ADR-0112). A write belongs to the lock session
that it started under: if that session ended before the replace, the write stores nothing,
also when the project has no lock by then (#1996). The first write into a store
stamped before 6 adds the table and stamps the file 6, after a backup of the file as it was
(PRD §5.4, ADR-0136). A read opens the project read-only, and a store with no table has no
record.

The module imports no Qt module and no network code.
"""

from __future__ import annotations

import json
import numbers
import re
from dataclasses import dataclass, replace
from datetime import UTC, date, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any, Protocol

if TYPE_CHECKING:
    from collections.abc import Callable, Sequence

    from tether.project.core import Project

__all__ = [
    "PUBLISHER",
    "RESOURCE_TYPE",
    "SITES",
    "STATES",
    "DepositRecord",
    "DepositRecordError",
    "find_deposit",
    "read_deposits",
    "record_draft",
    "record_publication",
]

_GROUP = "deposits"
_TABLE = "table"

#: The sites of a deposit, as the Zenodo client names them
#: ([`tether.deposit.zenodo.SITES`][]).
SITES = ("sandbox", "production")
_SANDBOX, _PRODUCTION = SITES

#: The states of a deposit record.
STATES = ("draft", "published")
_DRAFT, _PUBLISHED = STATES

#: The publisher of each deposit record, for its citation.
PUBLISHER = "Zenodo"

#: The DataCite ``resourceTypeGeneral`` of a Tether package, for its citation.
RESOURCE_TYPE = "Dataset"

_SHA256 = re.compile(r"[0-9a-f]{64}")
_DATE = re.compile(r"\d{4}-\d{2}-\d{2}")


class DepositRecordError(ValueError):
    """A deposit record is not valid, or it would change a record that must not change."""


class _Draft(Protocol):
    """What [`record_draft`][] reads: [`tether.deposit.zenodo.Draft`][] has it."""

    site: str
    deposit_id: int
    manifest_sha256: str


class _Publication(Protocol):
    """What [`record_publication`][] reads: [`tether.deposit.zenodo.Publication`][] has it."""

    site: str
    deposit_id: int
    doi: str
    concept_doi: str
    record_url: str
    version: str
    manifest_sha256: str


@dataclass(frozen=True)
class DepositRecord:
    """One deposit of the project: a draft, or a record that Zenodo published.

    ``creators`` are the names that the record published, in the Zenodo form
    ``Family name, Given names``; ``title``, ``creators`` and ``publication_date`` are empty
    for a draft. The times are ISO-8601 UTC, and ``published_utc`` is ``""`` for a draft.
    """

    deposit_id: int
    site: str
    state: str
    manifest_sha256: str
    doi: str = ""
    concept_doi: str = ""
    record_version: str = ""
    record_url: str = ""
    title: str = ""
    creators: tuple[str, ...] = ()
    publication_date: str = ""
    created_utc: str = ""
    published_utc: str = ""
    app_version: str = ""

    @property
    def is_draft(self) -> bool:
        """Whether the deposit is a draft that a later run can continue."""
        return self.state == _DRAFT

    @property
    def is_sandbox(self) -> bool:
        """Whether the deposit is on the sandbox site: a test, never a publication."""
        return self.site == _SANDBOX

    @property
    def is_publication(self) -> bool:
        """Whether the record is published on the production site."""
        return self.state == _PUBLISHED and self.site == _PRODUCTION

    @property
    def doi_url(self) -> str:
        """The DOI as a ``https://doi.org/`` link, or ``""`` when the record has no DOI."""
        return f"https://doi.org/{self.doi}" if self.doi else ""

    def citation(self) -> str:
        """Return the citation text of the published data set (DataCite form).

        Raises
        ------
        DepositRecordError
            For a draft, which has no DOI yet, and for a sandbox record, which is a test.
        """
        if self.is_sandbox:
            raise DepositRecordError(
                f"Deposit {self.deposit_id} is a test on the sandbox site and not a "
                "publication, so it has no citation."
            )
        if not self.is_publication:
            raise DepositRecordError(
                f"Deposit {self.deposit_id} is a draft: it has no DOI and no citation yet."
            )
        year = (self.publication_date or self.published_utc)[:4]
        parts = [f"{'; '.join(self.creators)} ({year}): {self.title}."]
        if self.record_version:
            parts.append(f"Version {self.record_version}.")
        parts.append(f"{PUBLISHER}. ({RESOURCE_TYPE}). {self.doi_url}")
        return " ".join(parts)

    def to_dict(self) -> dict[str, Any]:
        """Return the record as a report writes it, with its citation (``None`` without one)."""
        return {
            "deposit_id": self.deposit_id,
            "site": self.site,
            "state": self.state,
            "publication": self.is_publication,
            "manifest_sha256": self.manifest_sha256,
            "doi": self.doi,
            "concept_doi": self.concept_doi,
            "record_version": self.record_version,
            "record_url": self.record_url,
            "title": self.title,
            "creators": list(self.creators),
            "publication_date": self.publication_date,
            "created_utc": self.created_utc,
            "published_utc": self.published_utc,
            "citation": self.citation() if self.is_publication else None,
        }


def _text(value: object) -> str:
    return value.decode("utf-8") if isinstance(value, bytes) else str(value)


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds").replace("+00:00", "Z")


def _record(row: Any) -> DepositRecord:
    creators = _text(row["creators"])
    return DepositRecord(
        deposit_id=int(row["deposit_id"]),
        site=_text(row["site"]),
        state=_text(row["state"]),
        manifest_sha256=_text(row["manifest_sha256"]),
        doi=_text(row["doi"]),
        concept_doi=_text(row["concept_doi"]),
        record_version=_text(row["record_version"]),
        record_url=_text(row["record_url"]),
        title=_text(row["title"]),
        creators=tuple(str(name) for name in json.loads(creators)) if creators else (),
        publication_date=_text(row["publication_date"]),
        created_utc=_text(row["created_utc"]),
        published_utc=_text(row["published_utc"]),
        app_version=_text(row["app_version"]),
    )


def _row(record: DepositRecord) -> Any:
    import numpy as np  # noqa: PLC0415

    from tether.io.schema import DEPOSITS_DTYPE  # noqa: PLC0415

    row = np.zeros(1, dtype=DEPOSITS_DTYPE)
    for name in DEPOSITS_DTYPE.names:
        value = getattr(record, name)
        row[name] = json.dumps(list(value), ensure_ascii=False) if name == "creators" else value
    return row


def _records_in(f: Any) -> list[DepositRecord]:
    group = f.get(_GROUP)
    if group is None or _TABLE not in group:
        return []
    return [_record(row) for row in group[_TABLE][()]]


def read_deposits(project_path: str | Path) -> tuple[DepositRecord, ...]:
    """Return each deposit record of the project, in the order it was first stored.

    A store with no ``/deposits`` table (stamped before 6) has none. The project is opened
    read-only and no lock is taken.
    """
    import h5py  # noqa: PLC0415

    with h5py.File(project_path, "r") as f:
        return tuple(_records_in(f))


def find_deposit(project_path: str | Path, deposit_id: int, *, site: str) -> DepositRecord | None:
    """Return the record of ``deposit_id`` on ``site``, or ``None`` when the project has none."""
    _check_site(site)
    for record in read_deposits(project_path):
        if record.site == site and record.deposit_id == int(deposit_id):
            return record
    return None


def _check_site(site: str) -> None:
    if site not in SITES:
        raise DepositRecordError(f"The site must be one of {list(SITES)}, not {site!r}.")


def _checked_ids(site: str, deposit_id: object, manifest_sha256: str) -> int:
    _check_site(site)
    if isinstance(deposit_id, bool) or not isinstance(deposit_id, numbers.Integral):
        raise DepositRecordError(f"A deposit id is a positive integer, not {deposit_id!r}.")
    if int(deposit_id) <= 0:
        raise DepositRecordError(f"A deposit id is a positive integer, not {deposit_id!r}.")
    if not _SHA256.fullmatch(manifest_sha256):
        raise DepositRecordError(
            "The SHA-256 of the manifest must be 64 lowercase hexadecimal characters, "
            f"not {manifest_sha256!r}."
        )
    return int(deposit_id)


def _app_version() -> str:
    from tether.io.schema import _app_version as version  # noqa: PLC0415

    return version()


def _session_guard(project: Project) -> Callable[[], None]:
    """Return a check that the lock session ``project`` writes under has not ended (#1996).

    The session is the lock that the handle retains (``acquire_lock``), or else the lock that
    the project carries for this process (``write_lock``, which leaves nothing on the
    handle). Each lock has its own nonce, and a refresh keeps it. So the check refuses a
    lock that another process took and then released, which the identity check of
    ``Project._assert_writable`` alone lets pass.

    Raises
    ------
    tether.project.lock.LockedError
        If the project has no lock, or its lock is not the one of this session.
    """
    from tether.project import lock  # noqa: PLC0415

    def current_nonce() -> str:
        project._assert_writable()
        if project._held_lock is not None:
            return project._assert_held_lock()
        try:
            current = lock.read_lock(project.path)
        except lock.CorruptLockError as exc:
            raise lock.LockedError(None, corrupt=True, path=project.lock_path) from exc
        if current is None:
            raise lock.LockedError(None, path=project.lock_path)
        return current.nonce

    nonce = current_nonce()

    def guard() -> None:
        if current_nonce() != nonce:
            raise lock.LockedError(None, path=project.lock_path)

    return guard


def _write(project: Project, change: Callable[[Any], None]) -> None:
    """Run ``change(table)`` on ``/deposits/table`` in one guarded write under the writer lock.

    The change is made on a staged copy of the project, which one atomic replace publishes
    after a last check of the lock session and of the file's identity (ADR-0112). So a writer
    that lost the project, or whose file another writer replaced, stores nothing and raises: a
    write never reports a row that the project does not hold. A store stamped before 6
    gains the table in the same write, after a backup of the file as it was (PRD §5.4).
    """
    import h5py  # noqa: PLC0415

    from tether.io.schema import upgrade_skeleton  # noqa: PLC0415
    from tether.project._guarded_publish import guarded_project_write  # noqa: PLC0415

    with (
        guarded_project_write(
            project.path, write_guard=_session_guard(project), label="deposits"
        ) as staged,
        h5py.File(staged, "r+") as f,
    ):
        upgrade_skeleton(f)
        change(f[_GROUP][_TABLE])


def _store(
    project: Project, new: DepositRecord, decide: Callable[[DepositRecord], DepositRecord | None]
) -> DepositRecord:
    """Append ``new``, or give the stored row of the same deposit to ``decide``.

    ``decide(old)`` returns the row to write in place of ``old``, or ``None`` to keep ``old``,
    and raises when the row must not change. It reads the stored row inside the write, so
    two writers cannot both pass a check that a read before the write made. Returns the row
    that the table holds after the write.
    """
    held: list[DepositRecord] = [new]

    def change(table: Any) -> None:
        for i, row in enumerate(table[()]):
            old = _record(row)
            if old.site == new.site and old.deposit_id == new.deposit_id:
                replacement = decide(old)
                if replacement is None:
                    held[0] = old
                else:
                    table[i] = _row(replacement)[0]
                    held[0] = replacement
                return
        n = table.shape[0]
        table.resize((n + 1,))
        try:
            table[n:] = _row(new)
        except BaseException:
            table.resize((n,))
            raise

    _write(project, change)
    return held[0]


def record_draft(project: Project, draft: _Draft) -> DepositRecord:
    """Store the draft ``draft`` of the Zenodo client, so a later run can continue it.

    Storing a draft that the project already holds as a draft of the same manifest changes
    nothing and returns the stored record.

    Raises
    ------
    DepositRecordError
        If a value of the draft is not valid, if the project holds this deposit bound to
        another manifest, or if it holds it as published.
    tether.project.lock.LockError
        If this handle does not hold the project's writer lock, or lost it during the write
        ([`LockedError`][tether.project.lock.LockedError]), or if another writer replaced
        the project file during the write. The project then holds no change.
    """
    deposit_id = _checked_ids(draft.site, draft.deposit_id, draft.manifest_sha256)
    new = DepositRecord(
        deposit_id=deposit_id,
        site=draft.site,
        state=_DRAFT,
        manifest_sha256=draft.manifest_sha256,
        created_utc=_now(),
        app_version=_app_version(),
    )

    def decide(old: DepositRecord) -> None:
        if not old.is_draft:
            raise DepositRecordError(
                f"Deposit {deposit_id} on {old.site} is published; it is not a draft."
            )
        if old.manifest_sha256 != new.manifest_sha256:
            raise DepositRecordError(_other_manifest(old))

    return _store(project, new, decide)


def record_publication(
    project: Project,
    publication: _Publication,
    *,
    title: str,
    creators: Sequence[str],
    publication_date: str,
) -> DepositRecord:
    """Store a record that Tether read as published, and the citation data it published.

    ``publication`` is what [`tether.deposit.zenodo.ZenodoClient.publish`][] or
    ``read_publication`` returns. ``title``, ``creators`` (names in the form ``Family name,
    Given names``) and ``publication_date`` (``YYYY-MM-DD``) are the values of the metadata
    that the record published. The date of this call never stands in for the date. The draft
    row of the same deposit becomes published, and the time of the draft stays. Storing the
    same publication again changes nothing.

    Raises
    ------
    DepositRecordError
        If a value is not valid or missing, if the project holds this deposit bound to
        another manifest, or if it holds it as published with other values.
    tether.project.lock.LockError
        If this handle does not hold the project's writer lock, or lost it during the write
        ([`LockedError`][tether.project.lock.LockedError]), or if another writer replaced
        the project file during the write. The project then holds no change.
    """
    deposit_id = _checked_ids(publication.site, publication.deposit_id, publication.manifest_sha256)
    names = _checked_publication(publication, title, creators, publication_date)
    now = _now()
    new = DepositRecord(
        deposit_id=deposit_id,
        site=publication.site,
        state=_PUBLISHED,
        manifest_sha256=publication.manifest_sha256,
        doi=publication.doi,
        concept_doi=publication.concept_doi,
        record_version=publication.version,
        record_url=publication.record_url,
        title=title.strip(),
        creators=names,
        publication_date=publication_date,
        created_utc=now,
        published_utc=now,
        app_version=_app_version(),
    )

    def decide(old: DepositRecord) -> DepositRecord | None:
        if old.manifest_sha256 != new.manifest_sha256:
            raise DepositRecordError(_other_manifest(old))
        if old.is_draft:
            return replace(new, created_utc=old.created_utc)
        if _same_publication(old, new):
            return None
        raise DepositRecordError(
            f"Deposit {deposit_id} on {old.site} is stored as published with other values; "
            "a published record never changes."
        )

    return _store(project, new, decide)


def _same_publication(old: DepositRecord, new: DepositRecord) -> bool:
    """Whether ``new`` is the published row ``old``."""
    keys = (
        "doi",
        "concept_doi",
        "record_version",
        "record_url",
        "title",
        "creators",
        "publication_date",
    )
    return all(getattr(old, key) == getattr(new, key) for key in keys)


def _checked_publication(
    publication: _Publication, title: str, creators: Sequence[str], publication_date: str
) -> tuple[str, ...]:
    if not publication.doi:
        raise DepositRecordError(
            f"Deposit {publication.deposit_id} has no DOI, so it is not a published record."
        )
    if not title or not title.strip():
        raise DepositRecordError("A published record needs its title.")
    if isinstance(creators, str):
        raise DepositRecordError("The creators are a list of names, not one text.")
    names = tuple(str(name).strip() for name in creators)
    if not names or not all(names):
        raise DepositRecordError("A published record needs the name of each of its creators.")
    try:
        if not isinstance(publication_date, str) or not _DATE.fullmatch(publication_date):
            raise ValueError(publication_date)
        date.fromisoformat(publication_date)
    except ValueError:
        raise DepositRecordError(
            f"The publication date must be YYYY-MM-DD, not {publication_date!r}."
        ) from None
    return names


def _other_manifest(old: DepositRecord) -> str:
    return (
        f"Deposit {old.deposit_id} on {old.site} is bound to another package: the project "
        f"records the manifest SHA-256 {old.manifest_sha256}."
    )
