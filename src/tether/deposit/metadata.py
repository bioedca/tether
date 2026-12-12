# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""The deposit metadata record: authors, title, licence, funding, access (#955, FR-DEPOSIT-4).

The user fills in one [`DepositMetadata`][] for a package. [`check_metadata`][] checks it
against the rules of the Zenodo deposit API before an upload, and each [`FieldError`][] names
its field. [`to_zenodo`][] gives the ``metadata`` object that
[`ZenodoClient.set_metadata`][tether.deposit.zenodo.ZenodoClient.set_metadata] sends.
[`write_metadata_file`][] and [`read_metadata_file`][] keep the record as a JSON file for the
command line, and [`tether.project.deposit_metadata`][] keeps it in the project.

* **Only names that the user enters.** The record starts empty. Tether takes no name from the
  operating system account, and it adds no name to the record.
* **No default licence.** Zenodo gives a dataset ``cc0-1.0`` when an open or embargoed
  record has no licence. So the check refuses such a record, and [`to_zenodo`][] never sends
  one: the user selects the licence.
* **The metadata stays public.** An embargo or restricted access closes only the files. The
  result of the check then carries [`PUBLIC_METADATA_NOTICE`][].

The rules were read on [`RULES_READ_ON`][] from the sources in [`RULES_SOURCES`][]. The module
imports no Qt module and no package outside the standard library.
"""

from __future__ import annotations

import json
import re
from dataclasses import MISSING, dataclass, field, fields
from datetime import UTC, date, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    import os
    from collections.abc import Mapping

__all__ = [
    "ACCESS",
    "FILE_FORMAT",
    "FILE_VERSION",
    "FUNDERS",
    "PUBLIC_METADATA_NOTICE",
    "RELATIONS",
    "RULES_READ_ON",
    "RULES_SOURCES",
    "Author",
    "DepositMetadata",
    "FieldError",
    "Grant",
    "InvalidMetadata",
    "MetadataCheck",
    "RelatedRecord",
    "check_metadata",
    "read_metadata_file",
    "to_zenodo",
    "write_metadata_file",
]

#: The date (ISO 8601) the rules of this module were read.
RULES_READ_ON = "2026-12-12"
#: Where the rules were read.
RULES_SOURCES = (
    "https://developers.zenodo.org/ (Deposit metadata), read through Context7 "
    "(/websites/developers_zenodo)",
    "https://zenodo.org/api/vocabularies/licenses (444 licence ids) and "
    "https://zenodo.org/api/vocabularies/relationtypes (34 relation ids)",
    "zenodo/zenodo-rdm at 7f80f79, site/zenodo_rdm/legacy/deserializers/schemas.py "
    "(the default licence of an open or embargoed dataset)",
    "inveniosoftware/invenio-rdm-records at b7e90df, invenio_rdm_records/services/schemas/"
    "access.py (an embargo ends at a future date)",
)

#: The ``format`` and ``version`` of a metadata file. A reader refuses a newer version.
FILE_FORMAT = "tether-deposit-metadata"
FILE_VERSION = 1

#: The access that a record can have: the files are open, closed until a date, or given
#: only to the people that the owner accepts.
ACCESS = ("open", "embargoed", "restricted")

#: The funders whose grants the deposit API takes, as the Crossref Funder Registry DOI and
#: the name. The API takes a grant as ``<funder DOI>::<grant number>``.
FUNDERS: dict[str, str] = {
    "10.13039/501100002341": "Academy of Finland",
    "10.13039/501100001665": "Agence Nationale de la Recherche",
    "10.13039/100018231": "Aligning Science Across Parkinson's",
    "10.13039/501100000923": "Australian Research Council",
    "10.13039/501100002428": "Austrian Science Fund",
    "10.13039/501100000024": "Canadian Institutes of Health Research",
    "10.13039/501100000780": "European Commission",
    "10.13039/501100000806": "European Environment Agency",
    "10.13039/501100001871": "Fundação para a Ciência e a Tecnologia",
    "10.13039/501100004488": "Hrvatska Zaklada za Znanost",
    "10.13039/501100006364": "Institut National Du Cancer",
    "10.13039/501100004564": "Ministarstvo Prosvete, Nauke i Tehnološkog Razvoja",
    "10.13039/501100006588": "Ministarstvo Znanosti, Obrazovanja i Sporta",
    "10.13039/501100000925": "National Health and Medical Research Council",
    "10.13039/100000002": "National Institutes of Health",
    "10.13039/100000001": "National Science Foundation",
    "10.13039/501100000038": "Natural Sciences and Engineering Research Council of Canada",
    "10.13039/501100003246": "Nederlandse Organisatie voor Wetenschappelijk Onderzoek",
    "10.13039/501100000690": "Research Councils",
    "10.13039/501100001711": (
        "Schweizerischer Nationalfonds zur Förderung der wissenschaftlichen Forschung"
    ),
    "10.13039/501100001602": "Science Foundation Ireland",
    "10.13039/100001345": "Social Science Research Council",
    "10.13039/501100011730": "Templeton World Charity Foundation",
    "10.13039/501100004410": "Türkiye Bilimsel ve Teknolojik Araştırma Kurumu",
    "10.13039/100014013": "UK Research and Innovation",
    "10.13039/100004440": "Wellcome Trust",
}

#: How a related record relates to this one. These are the relations that the deposit API
#: documents and that the relation vocabulary of the site also holds; the API documents
#: ``isAlternateIdentifier`` too, but the vocabulary has no such id.
RELATIONS = (
    "isCitedBy",
    "cites",
    "isSupplementTo",
    "isSupplementedBy",
    "isContinuedBy",
    "continues",
    "isDescribedBy",
    "describes",
    "hasMetadata",
    "isMetadataFor",
    "isNewVersionOf",
    "isPreviousVersionOf",
    "isPartOf",
    "hasPart",
    "isReferencedBy",
    "references",
    "isDocumentedBy",
    "documents",
    "isCompiledBy",
    "compiles",
    "isVariantFormOf",
    "isOriginalFormof",
    "isIdenticalTo",
    "isReviewedBy",
    "reviews",
    "isDerivedFrom",
    "isSourceOf",
    "requires",
    "isRequiredBy",
    "isObsoletedBy",
    "obsoletes",
)

#: The notice of a record whose files are embargoed or restricted.
PUBLIC_METADATA_NOTICE = (
    "The metadata of the record stays public: the title, the authors, the description, the "
    "licence, the funding, the keywords and the related records. Only the files are closed. "
    "Zenodo gives the metadata of each record under CC0."
)

#: A licence id of the licence vocabulary of the site. Each of its 444 ids had this form.
_LICENCE = re.compile(r"[a-z0-9][a-z0-9.+-]*")
_ORCID = re.compile(r"\d{4}-\d{4}-\d{4}-\d{3}[\dX]")
_DATE = re.compile(r"\d{4}-\d{2}-\d{2}")


@dataclass(frozen=True)
class Author:
    """One author: ``name`` as "Family name, Given names", an affiliation and an ORCID iD.

    The affiliation and the ORCID iD are optional.
    """

    name: str
    affiliation: str = ""
    orcid: str = ""


@dataclass(frozen=True)
class Grant:
    """One grant: ``funder`` is a key of [`FUNDERS`][] and ``award`` the grant number."""

    funder: str
    award: str


@dataclass(frozen=True)
class RelatedRecord:
    """A record that the user names, such as a paper: its persistent identifier and relation.

    Zenodo finds the kind of ``identifier`` itself: a DOI, a Handle, an ARK, a PURL, an
    ISSN, an ISBN, a PubMed ID, an arXiv id, a URL and others. ``relation`` is one of
    [`RELATIONS`][], read as "this record ``relation`` the related record".
    """

    identifier: str
    relation: str


@dataclass(frozen=True)
class DepositMetadata:
    """The metadata of one deposit. Each field starts empty, and ``access`` starts open.

    ``embargo_until`` is the date (``YYYY-MM-DD``) at which the files of an embargoed record
    open. ``access_conditions`` tells the people who ask for the files of a restricted record
    what they must do to get them.
    """

    title: str = ""
    description: str = ""
    authors: tuple[Author, ...] = ()
    licence: str = ""
    access: str = "open"
    embargo_until: str = ""
    access_conditions: str = ""
    funding: tuple[Grant, ...] = ()
    keywords: tuple[str, ...] = ()
    related: tuple[RelatedRecord, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        """Return the record as JSON data, with ``format`` and ``version`` (the file form)."""
        data: dict[str, Any] = {"format": FILE_FORMAT, "version": FILE_VERSION}
        for item in fields(self):
            value = getattr(self, item.name)
            if isinstance(value, tuple):
                value = [v if isinstance(v, str) else _plain(v) for v in value]
            data[item.name] = value
        return data

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> DepositMetadata:
        """Read a record from its JSON data. A missing key keeps its start value.

        Raises
        ------
        ValueError
            For data that is not a record of version [`FILE_VERSION`][] or lower, an unknown
            key, or a value of the wrong type. The message names the key.
        """
        if not isinstance(data, dict):
            raise ValueError("the metadata is not a JSON object")
        if data.get("format") != FILE_FORMAT:
            raise ValueError(f"format: the metadata must have the format {FILE_FORMAT!r}")
        version = data.get("version")
        if not isinstance(version, int) or isinstance(version, bool) or version < 1:
            raise ValueError("version: the metadata needs a version number")
        if version > FILE_VERSION:
            raise ValueError(
                f"version: the metadata has version {version}, and this Tether reads up to "
                f"version {FILE_VERSION}"
            )
        known = {item.name for item in fields(cls)}
        unknown = sorted(set(data) - known - {"format", "version"})
        if unknown:
            raise ValueError(f"{unknown[0]}: the metadata has no such key")
        values: dict[str, Any] = {}
        for name in known & set(data):
            values[name] = _read(name, data[name])
        return cls(**values)


@dataclass(frozen=True)
class FieldError:
    """One problem of a record: ``field`` names it, for example ``authors[2].orcid``."""

    field: str
    message: str

    def __str__(self) -> str:
        """Return the error as ``<field>: <message>``."""
        return f"{self.field}: {self.message}"


@dataclass(frozen=True)
class MetadataCheck:
    """The result of [`check_metadata`][]: the errors, and the notices to show to the user."""

    errors: tuple[FieldError, ...] = ()
    notices: tuple[str, ...] = field(default=())

    @property
    def ok(self) -> bool:
        """Whether the record has no error."""
        return not self.errors


class InvalidMetadata(ValueError):  # noqa: N818 - the name says what is wrong
    """The record has errors; ``check`` holds each of them."""

    def __init__(self, check: MetadataCheck) -> None:
        super().__init__("; ".join(str(error) for error in check.errors))
        self.check = check


def check_metadata(record: DepositMetadata, *, today: date | None = None) -> MetadataCheck:
    """Check ``record`` against the rules of the deposit API, and return each error and notice.

    ``today`` is the date that an embargo must end after (by default the date in UTC).
    """
    today = today or datetime.now(UTC).date()
    errors: list[FieldError] = []

    def error(name: str, message: str) -> None:
        errors.append(FieldError(name, message))

    for name in ("title", "description"):
        if not getattr(record, name).strip():
            error(name, f"give the {name} of the record")
    if not record.authors:
        error("authors", "give at least one author")
    for i, author in enumerate(record.authors):
        if not author.name.strip():
            error(f"authors[{i}].name", 'give the name as "Family name, Given names"')
        if author.orcid and not _is_orcid(author.orcid):
            error(
                f"authors[{i}].orcid",
                "give the ORCID iD as 16 characters, such as 0000-0002-1825-0097",
            )
    if record.access not in ACCESS:
        error("access", f"select one of {', '.join(ACCESS)}")
    if not record.licence:
        if record.access in ("open", "embargoed"):
            error("licence", "select a licence; Tether applies none by default")
    elif not _LICENCE.fullmatch(record.licence):
        error("licence", "give the id of a Zenodo licence, in lower case, such as cc-by-4.0")
    if record.access == "embargoed":
        until = _date(record.embargo_until)
        if until is None:
            error("embargo_until", "give the date the embargo ends, as YYYY-MM-DD")
        elif until <= today:
            error("embargo_until", f"the embargo must end after {today.isoformat()}")
    elif record.embargo_until:
        error("embargo_until", "give an end date only for an embargoed record")
    if record.access == "restricted":
        if not record.access_conditions.strip():
            error("access_conditions", "tell the people who ask for the files what they must do")
    elif record.access_conditions:
        error("access_conditions", "give conditions only for a restricted record")
    for i, grant in enumerate(record.funding):
        if grant.funder not in FUNDERS:
            error(
                f"funding[{i}].funder",
                "the deposit API takes grants only of the funders it lists; name other "
                "funding in the description",
            )
        if not grant.award.strip() or "::" in grant.award:
            error(f"funding[{i}].award", "give the grant number")
    for i, keyword in enumerate(record.keywords):
        if not keyword.strip():
            error(f"keywords[{i}]", "remove the empty keyword")
    for i, related in enumerate(record.related):
        if not related.identifier.strip():
            error(f"related[{i}].identifier", "give the persistent identifier, such as a DOI")
        if related.relation not in RELATIONS:
            error(
                f"related[{i}].relation",
                "select a relation of the deposit API, such as isSupplementTo",
            )
    notices = (PUBLIC_METADATA_NOTICE,) if record.access in ("embargoed", "restricted") else ()
    return MetadataCheck(errors=tuple(errors), notices=notices)


def to_zenodo(record: DepositMetadata, *, today: date | None = None) -> dict[str, Any]:
    """Return the ``metadata`` object of the deposit API for ``record``, a dataset.

    Raises
    ------
    InvalidMetadata
        If [`check_metadata`][] finds an error. Nothing is sent for such a record.
    """
    check = check_metadata(record, today=today)
    if not check.ok:
        raise InvalidMetadata(check)
    out: dict[str, Any] = {
        "upload_type": "dataset",
        "title": record.title,
        "description": record.description,
        "creators": [{k: v for k, v in _plain(a).items() if v} for a in record.authors],
        "access_right": record.access,
    }
    optional = {
        "license": record.licence,
        "embargo_date": record.embargo_until,
        "access_conditions": record.access_conditions,
        "keywords": list(record.keywords),
        "grants": [{"id": f"{g.funder}::{g.award}"} for g in record.funding],
        "related_identifiers": [_plain(r) for r in record.related],
    }
    out.update({k: v for k, v in optional.items() if v})
    return out


def write_metadata_file(record: DepositMetadata, path: str | os.PathLike[str]) -> Path:
    """Write ``record`` to ``path`` as UTF-8 JSON with sorted keys, and return the path."""
    target = Path(path)
    text = json.dumps(record.to_dict(), indent=2, sort_keys=True, ensure_ascii=False)
    target.write_text(text + "\n", encoding="utf-8")
    return target


def read_metadata_file(path: str | os.PathLike[str]) -> DepositMetadata:
    """Read a record from the JSON file at ``path``.

    Raises
    ------
    ValueError
        If the file is not readable UTF-8 JSON or not a record ([`DepositMetadata.from_dict`][]).
    """
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ValueError(f"cannot read the metadata file {path}: {exc}") from exc
    return DepositMetadata.from_dict(data)


#: The type of each item of a list field, by field name.
_ITEMS: dict[str, type] = {
    "authors": Author,
    "funding": Grant,
    "keywords": str,
    "related": RelatedRecord,
}


def _plain(item: Author | Grant | RelatedRecord) -> dict[str, str]:
    return {f.name: getattr(item, f.name) for f in fields(item)}


def _read(name: str, value: Any) -> Any:
    """Return the field ``name`` from its JSON ``value``; raise ``ValueError`` naming it."""
    kind = _ITEMS.get(name)
    if kind is None:
        if not isinstance(value, str):
            raise ValueError(f"{name}: give a text")
        return value
    if not isinstance(value, list):
        raise ValueError(f"{name}: give a list")
    items = []
    for i, item in enumerate(value):
        where = f"{name}[{i}]"
        if kind is str:
            if not isinstance(item, str):
                raise ValueError(f"{where}: give a text")
            items.append(item)
            continue
        if not isinstance(item, dict):
            raise ValueError(f"{where}: give a JSON object")
        keys = {f.name for f in fields(kind)}
        for key, text in item.items():
            if key not in keys:
                raise ValueError(f"{where}.{key}: no such key")
            if not isinstance(text, str):
                raise ValueError(f"{where}.{key}: give a text")
        for f in fields(kind):
            if f.name not in item and f.default is MISSING:
                raise ValueError(f"{where}.{f.name}: give a value")
        items.append(kind(**item))
    return tuple(items)


def _date(text: str) -> date | None:
    if not _DATE.fullmatch(text):
        return None
    try:
        return date.fromisoformat(text)
    except ValueError:
        return None


def _is_orcid(text: str) -> bool:
    """Whether ``text`` is an ORCID iD with a correct check character (ISO 7064 11,2)."""
    if not _ORCID.fullmatch(text):
        return False
    total = 0
    for digit in text.replace("-", "")[:-1]:
        total = (total + int(digit)) * 2
    check = (12 - total % 11) % 11
    return text[-1] == ("X" if check == 10 else str(check))
