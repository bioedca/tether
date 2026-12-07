# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""The citation metadata of ``CITATION.cff`` in the head of each page (#599).

This was an MkDocs hook. Zensical runs no MkDocs hook (ADR-0161, contract item 3), so the step
before the build, ``scripts/docs_prebuild.py``, now calls :func:`head_partial` and writes the
result to ``overrides/partials/citation.html``. The theme override ``overrides/main.html`` includes
that file in the HTML head of each page, with MkDocs and with Zensical alike:

* a schema.org ``SoftwareSourceCode`` record (name, description, license, code repository, the
  concept DOI as ``identifier``, keywords and authors) as JSON-LD. Every page carries it.
* the ``citation_*`` meta tags that reference managers and scholarly search services read
  (title, one tag for each author, DOI, publication date). Only the pages in
  :data:`CITATION_PAGES` carry them: the landing page and the citing page.

``CITATION.cff`` is the one source. A changed DOI, license or author list goes into the next
build without an edit here or in the template. A ``CITATION.cff`` without a title, a license,
a DOI or an author stops the build, because a head without them would describe nothing.

The values are static text. The head loads no script, font or image from another host, so
the "no third-party asset requests" statement of ``docs/privacy.md`` stays true.

The file keeps its name because ``CITATION.cff`` names it. Only PyYAML is imported (the base lock
and the docs toolchain both carry it), so ``tests/test_docs_citation_head.py`` imports the builders
on the 3-OS matrix, which installs no generator.
"""

from __future__ import annotations

import datetime
import html
import json
import re
from pathlib import Path
from typing import Any

import yaml

#: The file the head is made from, beside ``mkdocs.yml``.
CFF_NAME = "CITATION.cff"

#: The pages, by source path under ``docs/``, that carry the ``citation_*`` meta tags.
CITATION_PAGES = ("index.md", "citing.md")

#: The fields without which the head would describe nothing.
_REQUIRED = ("title", "license", "doi", "authors")


def load_cff(path: Path) -> dict[str, Any]:
    """``CITATION.cff`` parsed, after a check that the fields the head needs are present."""
    cff = yaml.safe_load(path.read_text(encoding="utf-8"))
    if not isinstance(cff, dict):
        raise ValueError(f"{path} is not a YAML mapping")
    missing = [key for key in _REQUIRED if not cff.get(key)]
    if missing:
        raise ValueError(f"{path} has no {', '.join(missing)}; the page head needs them")
    return cff


def _text(value: object) -> str:
    """A string with each run of whitespace made one space (a folded YAML block keeps one)."""
    return " ".join(str(value).split())


def _person_name(author: dict[str, Any]) -> str:
    return " ".join(
        _text(author[key]) for key in ("given-names", "family-names") if author.get(key)
    )


def _is_person(author: dict[str, Any]) -> bool:
    # CFF 1.2.0: a person has `family-names` or `given-names`; an entity has `name`.
    return bool(author.get("family-names") or author.get("given-names"))


def _json_ld_author(author: dict[str, Any]) -> dict[str, Any]:
    if not _is_person(author):
        return {"@type": "Organization", "name": _text(author["name"])}
    person: dict[str, Any] = {"@type": "Person", "name": _person_name(author)}
    if author.get("orcid"):
        person["@id"] = _text(author["orcid"])
    if author.get("given-names"):
        person["givenName"] = _text(author["given-names"])
    if author.get("family-names"):
        person["familyName"] = _text(author["family-names"])
    if author.get("affiliation"):
        person["affiliation"] = {"@type": "Organization", "name": _text(author["affiliation"])}
    return person


def json_ld(cff: dict[str, Any]) -> dict[str, Any]:
    """The schema.org ``SoftwareSourceCode`` record that ``cff`` describes.

    E-mail addresses are left out on purpose: the page head is published on every page, and
    ``CITATION.cff`` already gives them to anyone who asks for the citation.
    """
    record: dict[str, Any] = {
        "@context": "https://schema.org",
        "@type": "SoftwareSourceCode",
        "name": _text(cff["title"]),
    }
    if cff.get("abstract"):
        record["description"] = _text(cff["abstract"])
    record["license"] = f"https://spdx.org/licenses/{_text(cff['license'])}"
    if cff.get("repository-code"):
        record["codeRepository"] = _text(cff["repository-code"])
    record["identifier"] = f"https://doi.org/{_text(cff['doi'])}"
    if cff.get("keywords"):
        record["keywords"] = [_text(word) for word in cff["keywords"]]
    record["author"] = [_json_ld_author(author) for author in cff["authors"]]
    return record


def _publication_date(value: object) -> str:
    """``date-released`` in the ``YYYY/MM/DD`` form the ``citation_*`` tags ask for."""
    if isinstance(value, datetime.date):
        return value.strftime("%Y/%m/%d")
    return datetime.date.fromisoformat(_text(value)).strftime("%Y/%m/%d")


def citation_meta(cff: dict[str, Any]) -> list[tuple[str, str]]:
    """The ``citation_*`` meta tags for ``cff``, as ``(name, content)`` pairs in page order."""
    tags = [("citation_title", _text(cff["title"]))]
    for author in cff["authors"]:
        if _is_person(author):
            # "Family, Given" is the form these tags use for a person.
            parts = [author.get("family-names"), author.get("given-names")]
            tags.append(("citation_author", ", ".join(_text(p) for p in parts if p)))
        else:
            tags.append(("citation_author", _text(author["name"])))
    tags.append(("citation_doi", _text(cff["doi"])))
    if cff.get("date-released"):
        tags.append(("citation_publication_date", _publication_date(cff["date-released"])))
    return tags


def script_json(record: dict[str, Any]) -> str:
    """``record`` as JSON that is safe inside a ``<script>`` element.

    ``<``, ``>`` and ``&`` are written as ``\\u`` escapes, so no value can close the element
    or open a comment. A JSON parser reads the escapes back as the same characters.
    """
    text = json.dumps(record, ensure_ascii=False, indent=2)
    return text.replace("<", "\\u003c").replace(">", "\\u003e").replace("&", "\\u0026")


def page_url(src: str) -> str:
    """The ``page.url`` that MkDocs and Zensical both give the page built from ``src``.

    ``src`` is a source path under ``docs/``. The site uses directory URLs, so ``citing.md`` is
    ``citing/``, and an ``index.md`` or ``README.md`` is its folder (``""`` for the landing page).
    """
    stem = src.removesuffix(".md")
    parent, _, name = stem.rpartition("/")
    if name in ("index", "README"):
        return f"{parent}/" if parent else ""
    return f"{stem}/"


# `{{`, `{%` and `{#` open template syntax. A brace before one of them is written as a JSON
# escape. A brace that JSON writes itself is followed by a quote, a `}` or white space, never
# by one of these, so only a brace inside a string value is changed.
_TEMPLATE_OPENER = re.compile(r"\{(?=[{%#])")


def _inert_json(text: str) -> str:
    """``text``, JSON from :func:`script_json`, with no sequence that opens template syntax."""
    return _TEMPLATE_OPENER.sub(r"\\u007b", text)


def _inert_attribute(value: str) -> str:
    """``value`` escaped for a quoted HTML attribute, with no brace left to open template syntax."""
    return html.escape(value, quote=True).replace("{", "&#123;")


def head_partial(cff: dict[str, Any]) -> str:
    """The template that ``overrides/main.html`` includes in the head of each page.

    MkDocs and Zensical both read it as a Jinja template, so it holds the one condition that needs
    the page: the ``citation_*`` tags go only on the pages of :data:`CITATION_PAGES`, by their
    ``page.url``. A page with no ``page`` (the 404 page) gets the record and no tags. Each value
    from ``cff`` is written so that it cannot open template syntax, so the page shows it as text.
    """
    urls = ", ".join(json.dumps(page_url(page)) for page in CITATION_PAGES)
    meta = "".join(
        f'  <meta name="{name}" content="{_inert_attribute(content)}">\n'
        for name, content in citation_meta(cff)
    )
    return (
        "{#- Written by scripts/docs_prebuild.py from CITATION.cff (#599). Do not edit it, and do"
        " not commit it: .gitignore lists it, and the step writes it again before each build. -#}\n"
        f'<script type="application/ld+json">{_inert_json(script_json(json_ld(cff)))}</script>\n'
        f"{{% if page is defined and page and page.url in [{urls}] %}}\n"
        f"{meta}"
        "{% endif %}\n"
    )
