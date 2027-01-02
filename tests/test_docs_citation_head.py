# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""The docs site tells readers and machines how to cite Tether (#599).

FAIR4RS F2 and F4 ask for rich metadata where people search. These tests keep four things true:

* every nav page has its own ``description`` in its front matter, of at most 160 characters,
  so search results show what each page gives the reader and not one site-wide summary;
* the landing page links the citing page; ``tests/test_citation_metadata.py`` checks that the
  DOI it shows is the DOI of ``CITATION.cff``;
* ``scripts/docs_citation_hook.py`` turns ``CITATION.cff`` into a schema.org
  ``SoftwareSourceCode`` record and the ``citation_*`` meta tags, and nothing in the record can
  close its ``<script>`` element;
* the step before the build, ``scripts/docs_prebuild.py``, writes them to the partial that
  ``overrides/main.html`` includes, and no value in it can open template syntax. ``mkdocs.yml``
  has no ``hooks:`` key, because Zensical runs no MkDocs hook (ADR-0161, #1545);
* the **built** site carries that record on every page and the meta tags on the landing and
  citing pages, with the DOI, license and authors of ``CITATION.cff``. Those tests read the
  folder that ``TETHER_BUILT_SITE`` names, which the required ``docs-build`` job sets after
  the build; without the variable they skip, because the 3-OS matrix builds no site.

The stale check of #1766 is tested here too: the template that the step writes stops a direct build
when a source of the step has changed since.

``tests/test_docs_site_brand.py`` checks that the built head loads nothing from another host.

Stdlib plus PyYAML (base lock and the docs toolchain both carry it). The partial is rendered with
Jinja2, which the base lock carries too.
"""

from __future__ import annotations

import importlib.util
import json
import os
import sys
from html.parser import HTMLParser
from pathlib import Path
from types import SimpleNamespace

import pytest
import yaml

from _docs_source import split_front_matter

_REPO = Path(__file__).resolve().parents[1]
DOCS = _REPO / "docs"
CFF = _REPO / "CITATION.cff"
HOOK = _REPO / "scripts" / "docs_citation_hook.py"
PREBUILD = _REPO / "scripts" / "docs_prebuild.py"
TEMPLATE = _REPO / "overrides" / "main.html"

#: Search engines cut a longer snippet (the limit the issue names).
DESCRIPTION_MAX = 160

_spec = importlib.util.spec_from_file_location("docs_citation_hook", HOOK)
assert _spec is not None and _spec.loader is not None
hook = importlib.util.module_from_spec(_spec)
sys.modules[_spec.name] = hook
_spec.loader.exec_module(hook)

_prebuild_spec = importlib.util.spec_from_file_location("docs_prebuild_citation", PREBUILD)
assert _prebuild_spec is not None and _prebuild_spec.loader is not None
prebuild = importlib.util.module_from_spec(_prebuild_spec)
_prebuild_spec.loader.exec_module(prebuild)


def _config() -> dict:
    return yaml.safe_load((_REPO / "mkdocs.yml").read_text(encoding="utf-8"))


def _nav_pages(entries: object) -> list[str]:
    if isinstance(entries, str):
        return [entries]
    if isinstance(entries, list):
        return [page for entry in entries for page in _nav_pages(entry)]
    if isinstance(entries, dict):
        return [page for value in entries.values() for page in _nav_pages(value)]
    return []


NAV_PAGES = _nav_pages(_config()["nav"])


def _front_matter(page: str) -> dict:
    raw, _ = split_front_matter((DOCS / page).read_text(encoding="utf-8"))
    return (yaml.safe_load(raw) or {}) if raw else {}


def _cff() -> dict:
    return hook.load_cff(CFF)


# --- Page descriptions -----------------------------------------------------------------------


def test_the_nav_is_read() -> None:
    assert len(NAV_PAGES) > 30, NAV_PAGES
    assert "index.md" in NAV_PAGES and "citing.md" in NAV_PAGES


@pytest.mark.parametrize("page", NAV_PAGES)
def test_every_nav_page_has_a_short_plain_description(page: str) -> None:
    description = _front_matter(page).get("description")
    assert isinstance(description, str) and description.strip(), f"{page} has no description"
    assert len(description) <= DESCRIPTION_MAX, (page, len(description))
    # Material writes the value into a quoted attribute without escaping it.
    assert not set(description) & set('"<>&'), page
    assert description != _config()["site_description"], page


def test_no_two_nav_pages_share_a_description() -> None:
    seen: dict[str, list[str]] = {}
    for page in NAV_PAGES:
        seen.setdefault(_front_matter(page).get("description", ""), []).append(page)
    assert {text: pages for text, pages in seen.items() if len(pages) > 1} == {}


def test_front_matter_is_split_as_mkdocs_splits_it() -> None:
    meta, body = split_front_matter('---\ndescription: "A: b."\n---\n\n# Title\n')
    assert yaml.safe_load(meta) == {"description": "A: b."}
    assert body == "# Title\n"
    assert split_front_matter("# Title\n\n---\n") == ("", "# Title\n\n---\n")


# --- The landing page ------------------------------------------------------------------------


def test_the_landing_page_links_the_citing_page() -> None:
    _, body = split_front_matter((DOCS / "index.md").read_text(encoding="utf-8"))
    section = body.split("## Cite Tether", 1)
    assert len(section) == 2, "docs/index.md has no 'Cite Tether' section"
    text = section[1].split("\n## ", 1)[0]
    assert "](citing.md)" in text
    assert f"https://doi.org/{_cff()['doi']}" in text


# --- The hook --------------------------------------------------------------------------------


def _person_names(cff: dict) -> list[str]:
    names = []
    for author in cff["authors"]:
        if author.get("family-names") or author.get("given-names"):
            names.append(f"{author['given-names']} {author['family-names']}")
        else:
            names.append(author["name"])
    return names


def test_the_record_carries_the_doi_license_and_authors_of_the_citation_file() -> None:
    cff = _cff()
    record = hook.json_ld(cff)
    assert record["@context"] == "https://schema.org"
    assert record["@type"] == "SoftwareSourceCode"
    assert record["name"] == cff["title"]
    assert record["identifier"] == f"https://doi.org/{cff['doi']}"
    assert record["license"] == f"https://spdx.org/licenses/{cff['license']}"
    assert record["codeRepository"] == cff["repository-code"]
    assert [a["name"] for a in record["author"]] == _person_names(cff)
    orcids = [a.get("orcid") for a in cff["authors"]]
    assert [a.get("@id") for a in record["author"]] == orcids
    # The head is published on every page; the e-mail addresses stay in CITATION.cff.
    emails = {a["email"] for a in cff["authors"] if a.get("email")}
    assert emails and not any(email in json.dumps(record) for email in emails)


def test_the_meta_tags_name_each_author_family_name_first() -> None:
    cff = _cff()
    tags = hook.citation_meta(cff)
    assert tags[0] == ("citation_title", cff["title"])
    authors = [content for name, content in tags if name == "citation_author"]
    assert authors[0] == f"{cff['authors'][0]['family-names']}, {cff['authors'][0]['given-names']}"
    assert len(authors) == len(cff["authors"])
    assert ("citation_doi", cff["doi"]) in tags
    year, month, day = str(cff["date-released"]).split("-")
    assert ("citation_publication_date", f"{year}/{month}/{day}") in tags


def test_no_value_can_close_the_script_element() -> None:
    record = {"name": "</script><!-- & -->"}
    text = hook.script_json(record)
    assert not set(text) & set("<>&")
    assert json.loads(text) == record


def test_a_citation_file_without_a_doi_stops_the_build(tmp_path: Path) -> None:
    cff = tmp_path / "CITATION.cff"
    cff.write_text('title: "X"\nlicense: MIT\nauthors:\n  - name: "Y"\n', encoding="utf-8")
    with pytest.raises(ValueError, match="doi"):
        hook.load_cff(cff)


def _render(partial: str, page: object) -> str:
    """``partial`` rendered as MkDocs renders a theme template, for one ``page``."""
    jinja2 = pytest.importorskip("jinja2")
    return jinja2.Environment(autoescape=False).from_string(partial).render(page=page)


def test_the_step_writes_the_head_that_main_html_includes(tmp_path: Path) -> None:
    (tmp_path / "CITATION.cff").write_bytes(CFF.read_bytes())
    written = prebuild.write_citation_head(tmp_path)
    assert written == tmp_path / prebuild.CITATION_PARTIAL
    partial = written.read_text(encoding="utf-8")
    assert partial == hook.head_partial(_cff())

    for page, url in (("index.md", ""), ("citing.md", "citing/"), ("install.md", "install/")):
        head = _Head()
        head.feed(f"<head>{_render(partial, SimpleNamespace(url=url))}</head>")
        assert [json.loads(text) for text in head.json_ld] == [hook.json_ld(_cff())]
        tags = hook.citation_meta(_cff()) if page in hook.CITATION_PAGES else []
        assert head.meta == tags, page
    # The 404 page: MkDocs renders it with no page. It keeps the record and gets no tags.
    head = _Head()
    head.feed(f"<head>{_render(partial, None)}</head>")
    assert len(head.json_ld) == 1 and head.meta == []


def test_no_value_of_the_citation_file_can_open_template_syntax() -> None:
    cff = dict(_cff())
    cff["title"] = 'T {{ page.url }} {% if x %} {# c #} "q" <b> & {{{'
    cff["abstract"] = "{{ 1 + 1 }} {%- raw %} {#"
    partial = hook.head_partial(cff)
    head = _Head()
    head.feed(f"<head>{_render(partial, SimpleNamespace(url=''))}</head>")
    (record,) = [json.loads(text) for text in head.json_ld]
    assert record["name"] == cff["title"]
    assert record["description"] == cff["abstract"]
    assert ("citation_title", cff["title"]) in head.meta


@pytest.mark.parametrize(
    ("src", "url"),
    [
        ("index.md", ""),
        ("citing.md", "citing/"),
        ("how-to/idealize.md", "how-to/idealize/"),
        ("adr/README.md", "adr/"),
        ("api/index.md", "api/"),
    ],
)
def test_page_url_is_the_url_the_generators_give(src: str, url: str) -> None:
    assert hook.page_url(src) == url


def test_mkdocs_runs_no_hook_and_the_template_includes_the_head() -> None:
    config = _config()
    # Zensical accepts the key, runs no hook and gives no warning (ADR-0161, #1545).
    assert "hooks" not in config
    custom_dir = _REPO / config["theme"]["custom_dir"]
    assert (custom_dir / "main.html") == TEMPLATE
    assert (_REPO / prebuild.CITATION_PARTIAL).parent == custom_dir / "partials"
    template = TEMPLATE.read_text(encoding="utf-8")
    assert '{% extends "base.html" %}' in template
    assert "{% block extrahead %}" in template and "{{ super() }}" in template
    # No `ignore missing`: a build that skipped the step stops here instead of losing the head.
    assert '{% include "partials/citation.html" %}' in template
    assert '{% include "partials/prebuild-check.html" %}' in template
    assert prebuild.STALE_CHECK == "overrides/partials/prebuild-check.html"
    assert prebuild.CITATION_PARTIAL.endswith("/partials/citation.html")


def test_git_ignores_the_written_head() -> None:
    ignore = (_REPO / ".gitignore").read_text(encoding="utf-8").splitlines()
    assert f"/{prebuild.CITATION_PARTIAL}" in ignore
    assert f"/{prebuild.STALE_CHECK}" in ignore


# --- The stale check -------------------------------------------------------------------------


def _prepared(root: Path) -> str:
    """A checkout at ``root`` with the sources of the step, and the check the step writes there."""
    for source in prebuild.SOURCES:
        target = root / source
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes((_REPO / source).read_bytes())
    prebuild.prepare(root, environ={})
    return (root / prebuild.STALE_CHECK).read_text(encoding="utf-8")


def _direct_build(check: str, root: Path, watch: list[str]) -> str:
    """``check`` rendered with the ``config.watched_files`` that Zensical makes of ``watch``."""
    jinja2 = pytest.importorskip("jinja2")
    watched = [[str((root / f).resolve()), int((root / f).stat().st_mtime)] for f in watch]
    environment = jinja2.Environment(autoescape=False, loader=jinja2.DictLoader({}))
    return environment.from_string(check).render(config=SimpleNamespace(watched_files=watched))


def test_a_direct_build_right_after_the_step_goes_on(tmp_path: Path) -> None:
    assert _direct_build(_prepared(tmp_path), tmp_path, _config()["watch"]).strip() == ""


@pytest.mark.parametrize("source", prebuild.SOURCES)
@pytest.mark.parametrize("seconds", [5, -5])
def test_a_direct_build_after_a_source_changed_stops_and_names_the_step(
    tmp_path: Path, source: str, seconds: int
) -> None:
    """An edit gives a later time; a file put back with its old time gives an earlier one."""
    jinja2 = pytest.importorskip("jinja2")
    check = _prepared(tmp_path)
    changed = (tmp_path / source).stat().st_mtime + seconds
    os.utime(tmp_path / source, (changed, changed))
    with pytest.raises(jinja2.TemplateNotFound) as stopped:
        _direct_build(check, tmp_path, _config()["watch"])
    assert source in str(stopped.value)
    assert "python scripts/docs_prebuild.py" in str(stopped.value)
    # The step writes a new check, and the build goes on.
    prebuild.prepare(tmp_path, environ={})
    check = (tmp_path / prebuild.STALE_CHECK).read_text(encoding="utf-8")
    assert _direct_build(check, tmp_path, _config()["watch"]).strip() == ""


def test_a_source_that_the_generator_does_not_watch_stops_the_build(tmp_path: Path) -> None:
    """The check cannot go quiet when ``watch:`` or the generator no longer lists a source."""
    jinja2 = pytest.importorskip("jinja2")
    check = _prepared(tmp_path)
    for left_out in prebuild.SOURCES:
        watch = [source for source in prebuild.SOURCES if source != left_out]
        with pytest.raises(jinja2.TemplateNotFound, match=left_out):
            _direct_build(check, tmp_path, watch)


def test_an_edit_during_the_step_leaves_a_check_that_stops_the_build(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    jinja2 = pytest.importorskip("jinja2")
    _prepared(tmp_path)
    write_head = prebuild.write_citation_head

    def edited_after_the_read(root: Path) -> Path:
        written = write_head(root)
        later = (root / "CITATION.cff").stat().st_mtime + 5
        os.utime(root / "CITATION.cff", (later, later))
        return written

    monkeypatch.setattr(prebuild, "write_citation_head", edited_after_the_read)
    prebuild.prepare(tmp_path, environ={})
    check = (tmp_path / prebuild.STALE_CHECK).read_text(encoding="utf-8")
    with pytest.raises(jinja2.TemplateNotFound, match="CITATION.cff"):
        _direct_build(check, tmp_path, _config()["watch"])


def test_mkdocs_yml_watches_exactly_the_sources_of_the_step() -> None:
    assert sorted(_config()["watch"]) == sorted(prebuild.SOURCES)


# --- The built site --------------------------------------------------------------------------


@pytest.fixture
def built_site() -> Path:
    named = os.environ.get("TETHER_BUILT_SITE")
    if not named:
        pytest.skip("TETHER_BUILT_SITE is not set; the docs-build job sets it after the build")
    site = Path(named)
    assert (site / "index.html").is_file(), f"no built site at {site}"
    return site


class _Head(HTMLParser):
    """The meta tags and the JSON-LD scripts of a page's ``<head>``."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.meta: list[tuple[str, str]] = []
        self.json_ld: list[str] = []
        self._in_head = False
        self._in_ld = False

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        values = dict(attrs)
        if tag == "head":
            self._in_head = True
        elif self._in_head and tag == "meta" and values.get("name"):
            self.meta.append((values["name"] or "", values.get("content") or ""))
        elif self._in_head and tag == "script" and values.get("type") == "application/ld+json":
            self._in_ld = True
            self.json_ld.append("")

    def handle_endtag(self, tag: str) -> None:
        if tag == "head":
            self._in_head = False
        elif tag == "script":
            self._in_ld = False

    def handle_data(self, data: str) -> None:
        if self._in_ld:
            self.json_ld[-1] += data


def _built(site: Path, page: str) -> Path:
    stem = page.removesuffix(".md")
    parent, _, name = stem.rpartition("/")
    folder = Path(parent) if name in ("index", "README") else Path(stem)
    return site / folder / "index.html"


def _head(site: Path, page: str) -> _Head:
    parser = _Head()
    parser.feed(_built(site, page).read_text(encoding="utf-8"))
    return parser


def test_the_built_heads_carry_the_descriptions_and_the_citation_metadata(
    built_site: Path,
) -> None:
    # One test for every page, not one for each: on the 3-OS legs, where no site is built,
    # it is one entry in tests/skip_budget.toml and one skip, not one skip per nav page.
    cff = _cff()
    record = json.loads(_head(built_site, "index.md").json_ld[0])
    assert record["@type"] == "SoftwareSourceCode"
    assert record["identifier"] == f"https://doi.org/{cff['doi']}"
    assert record["license"] == f"https://spdx.org/licenses/{cff['license']}"
    assert [a["name"] for a in record["author"]] == _person_names(cff)

    wrong: dict[str, list[str]] = {}
    for page in NAV_PAGES:
        head = _head(built_site, page)
        problems = []
        descriptions = [content for name, content in head.meta if name == "description"]
        if descriptions != [_front_matter(page)["description"]]:
            problems.append(f"description {descriptions}")
        if [json.loads(text) for text in head.json_ld] != [hook.json_ld(cff)]:
            problems.append(f"{len(head.json_ld)} JSON-LD records, or not the CITATION.cff one")
        tags = [(name, content) for name, content in head.meta if name.startswith("citation_")]
        if tags != (hook.citation_meta(cff) if page in hook.CITATION_PAGES else []):
            problems.append(f"citation_* tags {tags}")
        if problems:
            wrong[page] = problems
    assert wrong == {}
