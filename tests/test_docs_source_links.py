# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""Source links on a release build of the docs site point at the release tag (#600).

Pages link Tether's source as ``https://github.com/bioedca/tether/blob/main/...``. The site is
versioned with ``mike``, so a reader of the ``1.0`` pages must reach the ``1.0`` code, not
today's file on ``main``. The step before the build, ``scripts/docs_prebuild.py``, rewrites those
links to the tag that ``docs.yml`` passes in ``TETHER_DOCS_SOURCE_TAG``; with the variable unset
the links stay on ``main``. It was an MkDocs hook until Zensical, which runs no hook, made it a
step (ADR-0161, #1545). These tests cover both cases, run the rewrite over every page of the site,
and guard the precondition that makes the rewrite complete: no page links a different branch or a
commit. The built-site test reads the folder that ``TETHER_BUILT_SITE`` names, which the required
``docs-build`` job sets after the build; without the variable it skips.

Stdlib-only apart from the ``yaml`` the base lock already carries, so it runs on the 3-OS
``test`` matrix, which builds no site.
"""

from __future__ import annotations

import importlib.util
import os
import re
import shutil
from pathlib import Path

import pytest
import yaml

_REPO = Path(__file__).resolve().parents[1]
DOCS = _REPO / "docs"
PREBUILD = _REPO / "scripts" / "docs_prebuild.py"

_spec = importlib.util.spec_from_file_location("docs_prebuild", PREBUILD)
assert _spec is not None and _spec.loader is not None
prebuild = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(prebuild)

ENV = prebuild.SOURCE_TAG_ENV
BASE = "https://github.com/bioedca/tether"

#: A link into this repository's files: ``blob/<ref>`` or ``tree/<ref>``, ``<ref>`` being one
#: path segment. A ref that holds a ``/`` would be read as its first segment, which is not a
#: branch the guard accepts, so such a link still fails.
_SOURCE_LINK = re.compile(r"github\.com/bioedca/tether/(?:blob|tree)/([^/\s)#?\"'>\]]+)")


def _site_pages() -> list[Path]:
    """Every Markdown page the site builds: ``docs/**/*.md`` minus ``exclude_docs``.

    ``exclude_docs`` is gitignore-style. This reads the two shapes it holds, a file path and a
    directory ending in ``/``, and fails on any other shape rather than guess at it.
    """
    cfg = yaml.safe_load((_REPO / "mkdocs.yml").read_text(encoding="utf-8"))
    entries = [line.strip() for line in cfg.get("exclude_docs", "").splitlines() if line.strip()]
    plain = re.compile(r"[\w.-]+(?:/[\w.-]+)*/?")
    odd = [e for e in entries if not plain.fullmatch(e)]
    assert not odd, f"update _site_pages for these exclude_docs patterns: {odd}"
    dirs = tuple(e for e in entries if e.endswith("/"))
    files = {e for e in entries if not e.endswith("/")}

    def built(page: Path) -> bool:
        rel = page.relative_to(DOCS).as_posix()
        return rel not in files and not rel.startswith(dirs)

    return sorted(p for p in DOCS.rglob("*.md") if built(p))


# --- the step ------------------------------------------------------------------------------


def _checkout(root: Path, page: str) -> Path:
    """A checkout at ``root`` with what the step reads, and ``page`` as ``docs/x.md``."""
    (root / "schema").mkdir()
    shutil.copyfile(_REPO / "schema" / "schema_frozen.json", root / "schema" / "schema_frozen.json")
    shutil.copyfile(_REPO / "CITATION.cff", root / "CITATION.cff")
    (root / "docs").mkdir()
    target = root / "docs" / "x.md"
    target.write_bytes(page.encode("utf-8"))
    return target


def test_release_build_points_source_links_at_the_tag(tmp_path: Path) -> None:
    page = (
        f"See [`batch.py`]({BASE}/blob/main/x.py) and the [tree]({BASE}/tree/main/src).\r\n"
        f"[ref]: {BASE}/blob/main/docs/x.md#anchor\n"
        f"The repository root: <{BASE}/tree/main>.\n"
        f"A bare link ends a sentence: {BASE}/tree/main.\n"
    )
    target = _checkout(tmp_path, page)
    changed = prebuild.prepare(tmp_path, environ={ENV: "v9.9.9"})
    # The bytes are kept as they are, so a Windows checkout keeps its line ends.
    assert (
        target.read_bytes()
        == (
            f"See [`batch.py`]({BASE}/blob/v9.9.9/x.py) and the [tree]({BASE}/tree/v9.9.9/src).\r\n"
            f"[ref]: {BASE}/blob/v9.9.9/docs/x.md#anchor\n"
            f"The repository root: <{BASE}/tree/v9.9.9>.\n"
            f"A bare link ends a sentence: {BASE}/tree/v9.9.9.\n"
        ).encode()
    )
    assert changed == {target: page.encode("utf-8")}
    prebuild.restore(changed)
    assert target.read_bytes() == page.encode("utf-8")


def test_a_failed_rewrite_puts_back_the_pages_it_changed(tmp_path: Path) -> None:
    """A page that fails after another was rewritten leaves no page on the tag (#1746 review)."""
    page = f"[x]({BASE}/blob/main/x.py)\n"
    target = _checkout(tmp_path, page)
    # Sorted after docs/x.md and not UTF-8, so the step fails on it after rewriting x.md.
    (tmp_path / "docs" / "y.md").write_bytes(b"\xff\xfe [y](" + BASE.encode() + b"/blob/main/y)")
    with pytest.raises(UnicodeDecodeError):
        prebuild.prepare(tmp_path, environ={ENV: "v9.9.9"})
    assert target.read_text(encoding="utf-8") == page


def test_a_page_that_cannot_be_put_back_stops_no_other_and_hides_no_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Each page is put back even when one cannot be, and both errors are told (#1746 review)."""
    page = f"[x]({BASE}/blob/main/x.py)\n"
    docs = _checkout(tmp_path, page).parent
    (docs / "a.md").write_text(page, encoding="utf-8")
    # Sorted after a.md and docs/x.md and not UTF-8, so the step fails on it after both changed.
    (docs / "y.md").write_bytes(b"\xff\xfe [y](" + BASE.encode() + b"/blob/main/y)")
    stuck = docs / "a.md"
    write_bytes = Path.write_bytes
    writes: dict[Path, int] = {}

    def second_write_to_a_fails(self: Path, data: bytes) -> int:
        writes[self] = writes.get(self, 0) + 1
        if self == stuck and writes[self] == 2:
            write_bytes(self, b"")  # the open truncated the page, then the write failed
            raise PermissionError(f"cannot write {self}")
        return write_bytes(self, data)

    monkeypatch.setattr(Path, "write_bytes", second_write_to_a_fails)
    with pytest.raises(UnicodeDecodeError) as caught:
        prebuild.prepare(tmp_path, environ={ENV: "v9.9.9"})
    assert (docs / "x.md").read_text(encoding="utf-8") == page
    notes = "\n".join(getattr(caught.value, "__notes__", []))
    assert str(stuck) in notes and "git diff" in notes and "text may be missing" in notes
    assert "git checkout" not in notes, "the hint must not discard a writer's own changes"

    write_bytes(stuck, page.encode("utf-8"))
    writes.clear()
    monkeypatch.setenv(ENV, "v9.9.9")
    monkeypatch.setattr(prebuild, "_REPO", tmp_path)
    assert prebuild.main([]) == 2
    err = capsys.readouterr().err
    assert "utf-8" in err and str(stuck) in err


@pytest.mark.parametrize("value", [None, "", "   "])
def test_no_tag_keeps_source_links_on_main(tmp_path: Path, value: str | None) -> None:
    page = f"[`batch.py`]({BASE}/blob/main/x.py) and [src]({BASE}/tree/main/src)\n"
    target = _checkout(tmp_path, page)
    environ = {} if value is None else {ENV: value}
    assert prebuild.prepare(tmp_path, environ=environ) == {}
    assert target.read_text(encoding="utf-8") == page


def test_only_this_repositorys_main_is_rewritten() -> None:
    untouched = (
        f"{BASE}/blob/main-old/x.py {BASE}/tree/main.bak/x "
        "https://github.com/jimporter/mike/blob/main/README.md "
        f"{BASE}/issues/600 {BASE}/releases/tag/v1.0.0 {BASE}/tree/v0.0.0"
    )
    assert prebuild.rewrite_source_links(untouched, "v9.9.9") == untouched


@pytest.mark.parametrize(
    "value", ["main", "1.0.0", "v1.0", "v1.0.0/../x", "v1.0.0 x", "dev", "v01.0.0", "v1.0.00"]
)
def test_a_value_that_is_not_a_release_tag_stops_the_build(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], value: str
) -> None:
    page = f"[x]({BASE}/blob/main/x.py)\n"
    target = _checkout(tmp_path, page)
    with pytest.raises(ValueError, match=ENV):
        prebuild.prepare(tmp_path, environ={ENV: value})
    # The tag is checked before the step writes anything.
    assert target.read_text(encoding="utf-8") == page
    assert not (tmp_path / prebuild.CITATION_PARTIAL).exists()
    # The command says why and fails, so the deployment stops before `mike deploy`.
    monkeypatch.setenv(ENV, value)
    monkeypatch.setattr(prebuild, "_REPO", tmp_path)
    assert prebuild.main([]) == 2
    assert ENV in capsys.readouterr().err


@pytest.mark.parametrize("tag", ["v1.0.0", "v10.2.33", "v1.0.0-rc3", "v1.0.0-rc-1", "v0.0.0"])
def test_release_tags_are_accepted(tag: str) -> None:
    """The tags release.yml's `verify` job accepts (its TAG_ERE), and so ships."""
    assert prebuild.source_tag({ENV: tag}) == tag


# --- the site ------------------------------------------------------------------------------


def test_a_release_build_leaves_no_source_link_on_main() -> None:
    pages = _site_pages()
    rewritten = 0
    for page in pages:
        text = page.read_text(encoding="utf-8")
        out = prebuild.rewrite_source_links(text, "v9.9.9")
        left = re.findall(r"bioedca/tether/(?:blob|tree)/main(?![\w-]|\.\w)", out)
        assert not left, f"{page.relative_to(_REPO)} keeps {len(left)} link(s) on main"
        rewritten += out.count("/v9.9.9")
    # The site links its source (24 links on nav pages when #600 was filed). Zero here means
    # the walk or the pattern broke, not that the rewrite succeeded.
    assert rewritten >= 24


def test_no_page_links_a_branch_other_than_main_or_a_commit() -> None:
    """The step rewrites only ``main``, so a link to any other ref would escape it.

    A version tag is allowed: it already names a release, as ``docs/release.md`` does for the
    first tag. A commit hash or a different branch is not.
    """
    bad: list[str] = []
    for page in _site_pages():
        for n, line in enumerate(page.read_text(encoding="utf-8").splitlines(), 1):
            for ref in _SOURCE_LINK.findall(line):
                if ref != "main" and not prebuild._TAG_RE.fullmatch(ref):
                    bad.append(f"{page.relative_to(_REPO)}:{n}: {ref}")
    assert not bad, "source links that are not on main or on a version tag:\n" + "\n".join(bad)


def test_the_guard_pattern_sees_a_commit_and_a_branch() -> None:
    line = f"[a]({BASE}/blob/0123abc/x.py) [b]({BASE}/tree/feature/x) [c]({BASE}/blob/main/x)"
    assert _SOURCE_LINK.findall(line) == ["0123abc", "feature", "main"]


# --- the built site ------------------------------------------------------------------------

#: A link into this repository's files on ``main``, as the built HTML writes it.
_BUILT_MAIN_LINK = re.compile(r"github\.com/bioedca/tether/(?:blob|tree)/main(?![\w-]|\.\w)")


def test_the_built_site_links_the_source_of_the_build() -> None:
    """A release build links its tag; any other build keeps the links on ``main`` (#600)."""
    named = os.environ.get("TETHER_BUILT_SITE")
    if not named:
        pytest.skip("TETHER_BUILT_SITE is not set; the docs-build job sets it after the build")
    site = Path(named)
    assert (site / "index.html").is_file(), f"no built site at {site}"
    html = [page.read_text(encoding="utf-8") for page in sorted(site.rglob("*.html"))]
    on_main = sum(len(_BUILT_MAIN_LINK.findall(text)) for text in html)
    tag = prebuild.source_tag()
    if tag is None:
        # As in the rewrite test above: zero means that the count broke, not that all is well.
        assert on_main >= 24, on_main
        return
    on_tag = re.compile(rf"github\.com/bioedca/tether/(?:blob|tree)/{re.escape(tag)}(?![\w-]|\.\w)")
    assert on_main == 0, f"{on_main} source link(s) stay on main in a build of {tag}"
    assert sum(len(on_tag.findall(text)) for text in html) >= 24


# --- the wiring ----------------------------------------------------------------------------


def test_mkdocs_runs_no_hook() -> None:
    """Zensical accepts a ``hooks:`` key, runs no hook and gives no warning (ADR-0161)."""
    text = (_REPO / "mkdocs.yml").read_text(encoding="utf-8")
    assert not re.findall(r"^hooks:", text, flags=re.MULTILINE)
    assert "hooks" not in yaml.safe_load(text)


def _steps(workflow: str, job: str) -> list[dict]:
    path = _REPO / ".github" / "workflows" / workflow
    return yaml.safe_load(path.read_text(encoding="utf-8"))["jobs"][job]["steps"]


def test_the_docs_deployment_runs_the_step_with_the_tag_it_builds_from() -> None:
    steps = _steps("docs.yml", "deploy")
    runs = [s.get("run", "") for s in steps]
    (step,) = [s for s in steps if "scripts/docs_prebuild.py" in s.get("run", "")]
    (deploy,) = [i for i, run in enumerate(runs) if "mike deploy" in run]
    assert steps.index(step) < deploy, "the step must run before mike builds the site"
    assert "--build" not in step["run"], "mike runs the build itself"
    assert step["env"][ENV] == "${{ github.ref_type == 'tag' && github.ref_name || '' }}"


def test_the_docs_gate_builds_through_the_step_and_reads_the_built_site() -> None:
    steps = _steps("ci.yml", "docs-build")
    runs = [s.get("run", "") for s in steps]
    (build,) = [i for i, run in enumerate(runs) if "scripts/docs_prebuild.py --build" in run]
    assert not any(re.search(r"^\s*mkdocs build", run, flags=re.MULTILINE) for run in runs)
    (check,) = [i for i, s in enumerate(steps) if "TETHER_BUILT_SITE" in s.get("env", {})]
    assert build < check
    # The gate is not a release build, so its links stay on main.
    assert ENV not in steps[build].get("env", {})
    for test in (
        "tests/test_docs_citation_head.py",
        "tests/test_docs_source_links.py",
        "tests/test_docs_published_data.py",
    ):
        assert test in runs[check], test
