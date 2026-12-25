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
* **No request to the network.** The check compares a licence with [`LICENCES`][], the ids that
  Zenodo had on [`LICENCES_READ_ON`][], and it reads the kind of a related identifier from its
  form. It cannot tell whether an identifier exists.
* **The metadata stays public.** An embargo or restricted access closes only the files. The
  result of the check then carries [`PUBLIC_METADATA_NOTICE`][].

The rules were read on [`RULES_READ_ON`][] from the sources in [`RULES_SOURCES`][]. The module
imports no Qt module and no package outside the standard library.
"""

from __future__ import annotations

import json
import re
from dataclasses import MISSING, dataclass, fields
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
    "IDENTIFIER_KINDS",
    "LICENCES",
    "LICENCES_READ_ON",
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

#: The date (ISO 8601) the ids of [`LICENCES`][] were read.
LICENCES_READ_ON = "2026-12-23"
#: Each id of the licence vocabulary of Zenodo on that date, sorted. To refresh the list, read
#: https://zenodo.org/api/vocabularies/licenses?size=1000, put the ``id`` of each of its
#: ``hits.hits`` here in sorted order, and set the date and the count in ``RULES_SOURCES``.
#: Until then the check refuses a licence that Zenodo adds after the date.
_LICENCE_IDS = """
0bsd aal abstyles adobe-2006 adobe-glyph adsl afl-1.1 afl-1.2 afl-2.0 afl-2.1 afl-3.0 afmparse
against-drm agpl-1.0-only agpl-1.0-or-later agpl-3.0-only agpl-3.0-or-later aladdin amdplpa aml
ampas antlr-pd antlr-pd-fallback apache-1.0 apache-1.1 apache-2.0 apafml apl-1.0 apsl-1.0
apsl-1.1 apsl-1.2 apsl-2.0 artistic-1.0 artistic-1.0-cl8 artistic-1.0-perl artistic-2.0 bahyph
barr beerware bittorrent-1.0 bittorrent-1.1 blessing blueoak-1.0.0 borceux bsd-1-clause
bsd-2-clause bsd-2-clause-patent bsd-2-clause-views bsd-3-clause bsd-3-clause-attribution
bsd-3-clause-clear bsd-3-clause-lbnl bsd-3-clause-no-nuclear-license
bsd-3-clause-no-nuclear-license-2014 bsd-3-clause-no-nuclear-warranty bsd-3-clause-open-mpi
bsd-4-clause bsd-4-clause-uc bsd-protection bsd-source-code bsl-1.0 busl-1.1 bzip2-1.0.5
bzip2-1.0.6 cal-1.0 cal-1.0-combined-work-exception caldera catosl-1.1 cc-by-1.0 cc-by-2.0
cc-by-2.5 cc-by-3.0 cc-by-3.0-at cc-by-3.0-us cc-by-4.0 cc-by-nc-1.0 cc-by-nc-2.0 cc-by-nc-2.5
cc-by-nc-3.0 cc-by-nc-4.0 cc-by-nc-nd-1.0 cc-by-nc-nd-2.0 cc-by-nc-nd-2.5 cc-by-nc-nd-3.0
cc-by-nc-nd-3.0-igo cc-by-nc-nd-4.0 cc-by-nc-sa-1.0 cc-by-nc-sa-2.0 cc-by-nc-sa-2.5
cc-by-nc-sa-3.0 cc-by-nc-sa-4.0 cc-by-nd-1.0 cc-by-nd-2.0 cc-by-nd-2.5 cc-by-nd-3.0
cc-by-nd-4.0 cc-by-sa-1.0 cc-by-sa-2.0 cc-by-sa-2.0-uk cc-by-sa-2.5 cc-by-sa-3.0
cc-by-sa-3.0-at cc-by-sa-4.0 cc-pddc cc0-1.0 cddl-1.0 cddl-1.1 cdla-permissive-1.0
cdla-sharing-1.0 cecill-1.0 cecill-1.1 cecill-2.0 cecill-2.1 cecill-b cecill-c cern-ohl-1.1
cern-ohl-1.2 cern-ohl-p-2.0 cern-ohl-s-2.0 cern-ohl-w-2.0 clartistic cnri-jython cnri-python
cnri-python-gpl-compatible condor-1.1 copyleft-next-0.3.0 copyleft-next-0.3.1 cpal-1.0 cpl-1.0
cpol-1.02 crossword crystalstacker cua-opl-1.0 cube curl d-fsl-1.0 diffmark dli-model-use doc
dotseqn dsdp dsl dvipdfm ecl-1.0 ecl-2.0 efl-1.0 efl-2.0 egenix entessa epics epl-1.0 epl-2.0
erlpl-1.1 etalab-2.0 eudatagrid eupl-1.0 eupl-1.1 eupl-1.2 eurofound eurosym fair frameworx-1.0
freeimage fsfap fsful fsfullr ftl geo-no-fee-unrestricted geogratis gfdl-1.1-invariants-only
gfdl-1.1-invariants-or-later gfdl-1.1-no-invariants-only gfdl-1.1-no-invariants-or-later
gfdl-1.1-only gfdl-1.1-or-later gfdl-1.2-invariants-only gfdl-1.2-invariants-or-later
gfdl-1.2-no-invariants-only gfdl-1.2-no-invariants-or-later gfdl-1.2-only gfdl-1.2-or-later
gfdl-1.3-invariants-only gfdl-1.3-invariants-or-later gfdl-1.3-no-invariants-only
gfdl-1.3-no-invariants-or-later gfdl-1.3-only gfdl-1.3-or-later giftware gl2ps glide glulxe
glwtpl gnuplot gpl-1.0-only gpl-1.0-or-later gpl-2.0-only gpl-2.0-or-later gpl-3.0-only
gpl-3.0-or-later gsoap-1.3b haskellreport hesa-withrights hippocratic-2.1 hpnd
hpnd-sell-variant htmltidy ibm-pibs icu ijg imagemagick imatix imlib2 info-zip intel intel-acpi
interbase-1.0 ipa ipl-1.0 isc jabber-osl jasper-2.0 jpnic json lal-1.2 lal-1.3 latex2e
leptonica lgpl-2.0-only lgpl-2.0-or-later lgpl-2.1-only lgpl-2.1-or-later lgpl-3.0-only
lgpl-3.0-or-later lgpllr libpng libpng-2.0 libselinux-1.0 libtiff liliq-p-1.1 liliq-r-1.1
liliq-rplus-1.1 linux-openib localauth-withrights lpl-1.0 lpl-1.02 lppl-1.0 lppl-1.1 lppl-1.2
lppl-1.3a lppl-1.3c lucent-plan9 makeindex met-office-cp miros mit mit-0 mit-advertising
mit-cmu mit-enna mit-feh mit-open-group mitnfa mitre motosoto mpich2 mpl-1.0 mpl-1.1 mpl-2.0
mpl-2.0-no-copyleft-exception ms-pl ms-rl mtll mulanpsl-1.0 mulanpsl-2.0 multics mup nasa-1.3
naumen nbpl-1.0 ncgl-uk-2.0 ncsa net-snmp netcdf newsletr ngpl nist-pd nist-pd-fallback
nlod-1.0 nlpl nokia nosl notspecified noweb npl-1.0 npl-1.1 nposl-3.0 nrl ntp ntp-0 o-uda-1.0
occt-pl oclc-2.0 odbl-1.0 odc-by-1.0 ofl-1.0 ofl-1.0-no-rfn ofl-1.0-rfn ofl-1.1 ofl-1.1-no-rfn
ofl-1.1-rfn ogc-1.0 ogl-canada-2.0 ogl-uk-1.0 ogl-uk-2.0 ogl-uk-3.0 ogtsl oldap-1.1 oldap-1.2
oldap-1.3 oldap-1.4 oldap-2.0 oldap-2.0.1 oldap-2.1 oldap-2.2 oldap-2.2.1 oldap-2.2.2 oldap-2.3
oldap-2.4 oldap-2.5 oldap-2.6 oldap-2.7 oldap-2.8 oml openssl opl-1.0 oset-pl-2.1 osl-1.0
osl-1.1 osl-2.0 osl-2.1 osl-3.0 other-at other-closed other-nc other-open other-pd parity-6.0.0
parity-7.0.0 pddl-1.0 php-3.0 php-3.01 plexus polyform-noncommercial-1.0.0
polyform-small-business-1.0.0 postgresql psf-2.0 psfrag psutils python-2.0 qhull qpl-1.0 qtpl
rdisc rhecos-1.1 rpl-1.1 rpl-1.5 rpsl-1.0 rsa-md rscpl ruby sax-pd saxpath scea sendmail
sendmail-8.23 sgi-b-1.0 sgi-b-1.1 sgi-b-2.0 shl-0.5 shl-0.51 simpl-2.0 sissl sissl-1.2
sleepycat smlnj smppl snia spencer-86 spencer-94 spencer-99 spl-1.0 ssh-openssh ssh-short
sspl-1.0 sugarcrm-1.1.3 swl tapr-ohl-1.0 tcl tcp-wrappers tmate torque-1.1 tosl tu-berlin-1.0
tu-berlin-2.0 ucl-1.0 ukclickusepsi ukcrown ukcrown-withrights ukpsi unicode-dfs-2015
unicode-dfs-2016 unicode-tou unlicense upl-1.0 user-jsim vim vostrom vsl-1.0 w3c w3c-19980720
w3c-20150513 watcom-1.0 wsuipa wtfpl wxwindows x11 xerox xfree86-1.1 xinetd xnet xpp xskat
ypl-1.0 ypl-1.1 zed zend-2.0 zenodo-freetoread-1.0 zimbra-1.3 zimbra-1.4 zlib
zlib-acknowledgement zpl-1.1 zpl-2.0 zpl-2.1
"""
#: The licence ids that a record can have: a dated copy of the licence vocabulary of Zenodo.
LICENCES = frozenset(_LICENCE_IDS.split())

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

#: The kinds of related identifier that the deposit API lists.
IDENTIFIER_KINDS = (
    "DOI",
    "Handle",
    "ARK",
    "PURL",
    "ISSN",
    "ISBN",
    "PubMed ID",
    "PubMed Central ID",
    "ADS bibliographic code",
    "arXiv",
    "LSID",
    "EAN-13",
    "ISTC",
    "URN",
    "URL",
)
#: The form of each kind that has no check digit. Zenodo finds the kind with the idutils
#: package, whose rules (1.7.2, read on 2026-12-23) these follow. They are narrower where
#: idutils also takes text that is no identifier: a Handle has no space and no colon in its
#: prefix and a name after the slash, a URL has no space, and a URN names its namespace.
_IDENTIFIER = re.compile(
    "|".join(
        (
            r"(doi:\s*|(https?://)?(dx\.)?doi\.org/)?10\.\d+(\.\d+)*/.+",  # DOI
            r"(hdl:\s*)?[^\s/.:]+(\.[^\s/.:]+)*/.+",  # Handle
            r"ark:/?[0-9bcdfghjkmnpqrstvwxz]+/.+",  # ARK
            r"[a-z][a-z0-9+.-]*://[^\s/?#]+\S*",  # URL, and a PURL is one
            r"urn:[a-z0-9][a-z0-9-]{0,30}[a-z0-9]:\S+",  # URN, and an LSID is one
            r"(pmid:)?\d+",  # PubMed ID; an EAN-13 is 13 digits, so it has this form too
            r"PMC\d+",  # PubMed Central ID
            r"(ads:)?\d{4}[a-z]\S{13}[a-z.:]",  # ADS bibliographic code
            r"(arxiv:)?([a-z-]+(\.[a-z]{2})?/)?\d{4}\.\d{4,5}(v\d+)?",  # arXiv, from 2007
            r"(arxiv:)?[a-z-]+(\.[a-z]{2})?/\d{7}(v\d+)?",  # arXiv, before 2007
        )
    ),
    re.IGNORECASE | re.ASCII,
)
_ORCID = re.compile(r"\d{4}-\d{4}-\d{4}-\d{3}[\dX]")
#: The grouping of an ORCID iD, 4-4-4-4. An ISTC has the grouping 3-4-8-1.
_ORCID_GROUPS = re.compile(r"[- ]*[0-9]{4}([- ]+[0-9]{4}){2}[- ]+[0-9]{3}[0-9X][- ]*")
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
    ISSN, an ISBN, a PubMed ID, an arXiv id, a URL or another of [`IDENTIFIER_KINDS`][].
    ``relation`` is one of [`RELATIONS`][], read as "this record ``relation`` the related
    record".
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
    notices: tuple[str, ...] = ()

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
    elif record.licence not in LICENCES:
        error(
            "licence",
            "give the id of a Zenodo licence, in lower case, such as cc-by-4.0; the list of "
            f"{LICENCES_READ_ON} has no {record.licence!r}",
        )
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
        elif not _is_identifier(related.identifier):
            error(
                f"related[{i}].identifier",
                f"give an identifier of a kind that Zenodo reads: {', '.join(IDENTIFIER_KINDS)}",
            )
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


def _is_identifier(text: str) -> bool:
    """Whether ``text`` has the form of one of [`IDENTIFIER_KINDS`][]."""
    if _IDENTIFIER.fullmatch(text):
        return True
    # About 1 in 16 ORCID iDs also has the check character of an ISTC. Zenodo reads such an
    # ORCID iD as an ISTC, but it is no kind of related identifier.
    if _ORCID_GROUPS.fullmatch(text):
        return False
    # The kinds with a check digit, written with or without hyphens and spaces.
    code = re.sub(r"[- ]", "", text).upper()
    return _is_issn(code) or _is_isbn(code.removeprefix("ISBN").removeprefix(":")) or _is_istc(code)


def _is_issn(code: str) -> bool:
    return bool(re.fullmatch(r"[0-9]{7}[0-9X]", code)) and _mod_11(code)


def _is_isbn(code: str) -> bool:
    if re.fullmatch(r"97[89][0-9]{10}", code):
        return sum(int(c) * (3 if i % 2 else 1) for i, c in enumerate(code)) % 10 == 0
    return bool(re.fullmatch(r"[0-9]{9}[0-9X]", code)) and _mod_11(code)


def _mod_11(code: str) -> bool:
    """Whether the digits of an ISSN or an ISBN-10, weighted from the last one, give 0 mod 11."""
    return sum(i * (10 if c == "X" else int(c)) for i, c in enumerate(code[::-1], 1)) % 11 == 0


def _is_istc(code: str) -> bool:
    if not re.fullmatch(r"[0-9A-F]{16}", code):
        return False
    total = sum(int(c, 16) * (11, 9, 3, 1)[i % 4] for i, c in enumerate(code[:-1]))
    return total % 16 == int(code[-1], 16)
