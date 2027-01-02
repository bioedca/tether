# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""The step before the docs build: the three jobs that were MkDocs hooks (#1545).

Zensical runs no MkDocs hook, and it gives no warning when it skips one. ADR-0161 (contract item 3)
therefore moves the three jobs of the old ``hooks:`` setting of ``mkdocs.yml`` to this step. It runs
before the generator and writes plain files that MkDocs and Zensical both read.

**The citation head** (#599). ``scripts/docs_citation_hook.py`` reads ``CITATION.cff``. This step
writes the result to ``overrides/partials/citation.html``, which ``overrides/main.html`` includes
in the head of each page: the schema.org JSON-LD record on every page, and the ``citation_*`` meta
tags on the landing page and the citing page.

**The served schema** (#612). ``schema/schema_frozen.json``, the machine-checked manifest that
``scripts/dump_schema.py --check`` guards, lives outside ``docs/``. This step copies it, byte for
byte, to ``docs/reference/tether-schema.json``. Each versioned build thus serves the schema of the
version it documents, at a stable address beside the column dictionary and the provenance schema.

**Source links follow the release** (#600). Pages link Tether's source as
``https://github.com/bioedca/tether/blob/main/...`` (or ``tree/main/...``), and authors keep
writing them that way. When the build is a release deployment, ``docs.yml`` sets
``TETHER_DOCS_SOURCE_TAG`` to the tag it checked out and builds from. This step then points every
such link of ``docs/**/*.md`` at that tag, in place. A reader of the ``1.0`` docs who follows "this
is the code that computes the value" reaches the code that shipped in ``1.0`` (FAIR R1.2). With
the variable unset or empty (a local build, the required ``docs-build`` gate, and the ``dev``
deployment from ``main``) the links stay on ``main``.

**The stale check** (#1766). The first two jobs write their files once, but a direct ``zensical
build`` or ``zensical serve`` reads them at each build. So this step also writes
``overrides/partials/prebuild-check.html``, which holds the modification time of each file in
:data:`SOURCES`. ``mkdocs.yml`` lists the same files under ``watch:``, and Zensical gives the
templates the time of each watched file. When a source has another time than the one on record
(an edit, or a change of branch), the template stops the build with a message that names this step.

``.gitignore`` lists the three files the step writes. A build that skips the step stops: the two
head templates are missing, and the pages link a schema file that is not there. So no generator can
publish the site without the citation head or the schema, as Zensical did in the trial of ADR-0161.
The pages that a release build rewrites are not ignored. ``docs.yml`` rewrites them in a checkout
that it then discards, and ``--build`` puts them back after the build. A ``--build`` that is killed
cannot put them back; ``CONTRIBUTING.md`` (Build the docs locally) says what to do then.

The one command for a full local build is::

    python scripts/docs_prebuild.py --build

It runs the step and then ``zensical build --strict``, the build of the required ``docs-build``
check (ADR-0161, contract item 6). Arguments after ``--`` go to the generator. The step alone,
which ``docs.yml`` runs before ``mike deploy``, is::

    python scripts/docs_prebuild.py

The module imports only the standard library and PyYAML (through the citation module), so the
tests import it in the base test matrix, which installs no generator.
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
from collections.abc import Mapping, Sequence
from pathlib import Path
from types import ModuleType

_REPO = Path(__file__).resolve().parent.parent

#: The folder of the site's pages (the default ``docs_dir`` of ``mkdocs.yml``).
DOCS_DIR = "docs"

#: The citation head the step writes, under ``theme.custom_dir`` (#599).
CITATION_PARTIAL = "overrides/partials/citation.html"

#: Files outside ``docs/`` that the site serves, as ``{site path: repository file}`` (#612).
PUBLISHED_FILES: dict[str, str] = {
    "reference/tether-schema.json": "schema/schema_frozen.json",
}

#: The check the step writes, which ``overrides/main.html`` includes first (#1766).
STALE_CHECK = "overrides/partials/prebuild-check.html"

#: The files that the written files are made from. ``watch:`` of ``mkdocs.yml`` lists the same ones.
SOURCES: tuple[str, ...] = (
    "CITATION.cff",
    "scripts/docs_citation_hook.py",
    *PUBLISHED_FILES.values(),
)

#: The environment variable ``docs.yml`` sets to the release tag it builds from (#600).
SOURCE_TAG_ENV = "TETHER_DOCS_SOURCE_TAG"

#: The strict build of each generator, run with the interpreter that runs this script. Zensical
#: builds the site (#1547, ADR-0161). MkDocs left with the switch: ``requirements-docs.txt`` no
#: longer installs the Material theme that a MkDocs build of ``mkdocs.yml`` needs.
GENERATORS: dict[str, tuple[str, ...]] = {
    "zensical": ("-m", "zensical", "build", "--strict"),
}
DEFAULT_GENERATOR = "zensical"

# A release tag exactly as release.yml's `verify` job accepts one (its TAG_ERE): vMAJOR.MINOR.PATCH
# with no leading zeros, and an optional pre-release part of letters, digits, dots and hyphens.
# The value comes from the workflow's ref, so it is checked rather than trusted before it is
# written into every source link of the site. `[0-9]`, not `\d`, which also matches other digits.
_TAG_RE = re.compile(
    r"v(?:0|[1-9][0-9]*)\.(?:0|[1-9][0-9]*)\.(?:0|[1-9][0-9]*)(?:-[0-9A-Za-z.-]+)?"
)

# `blob/main` or `tree/main` on this repository, where `main` is the whole ref name: what follows
# it cannot continue a branch name. A branch called `main-x` or `main.y` is left alone, while a
# sentence's full stop after a bare `.../tree/main` is not taken for part of the name.
_MAIN_LINK_RE = re.compile(r"(https://github\.com/bioedca/tether/(?:blob|tree))/main(?![\w-]|\.\w)")


def source_tag(environ: Mapping[str, str] | None = None) -> str | None:
    """Return the release tag that source links point at, or ``None`` to keep them on ``main``.

    Reads :data:`SOURCE_TAG_ENV` from ``environ`` (default ``os.environ``). An unset or empty
    value means "not a release build". Any other value must look like a release tag; anything
    else raises :class:`ValueError`, which stops the build rather than publishing broken links.
    """
    env = os.environ if environ is None else environ
    tag = env.get(SOURCE_TAG_ENV, "").strip()
    if not tag:
        return None
    if not _TAG_RE.fullmatch(tag):
        raise ValueError(
            f"{SOURCE_TAG_ENV}={tag!r} is not a release tag (expected vMAJOR.MINOR.PATCH, "
            "optionally with a pre-release part); unset it to keep source links on main"
        )
    return tag


def rewrite_source_links(markdown: str, tag: str | None) -> str:
    """Point every ``blob/main`` and ``tree/main`` link to this repository at ``tag``.

    ``tag`` of ``None`` returns ``markdown`` unchanged.
    """
    if tag is None:
        return markdown
    return _MAIN_LINK_RE.sub(lambda m: f"{m.group(1)}/{tag}", markdown)


def _citation_module() -> ModuleType:
    """``scripts/docs_citation_hook.py``, loaded by path: ``scripts/`` is not a package."""
    path = Path(__file__).resolve().with_name("docs_citation_hook.py")
    spec = importlib.util.spec_from_file_location("docs_citation_hook", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def write_citation_head(root: Path) -> Path:
    """Write the citation head of ``root/CITATION.cff`` to :data:`CITATION_PARTIAL`.

    A ``CITATION.cff`` without a title, a license, a DOI or an author raises
    :class:`ValueError`.
    """
    citation = _citation_module()
    cff = citation.load_cff(root / citation.CFF_NAME)
    target = root / CITATION_PARTIAL
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(citation.head_partial(cff).encode("utf-8"))
    return target


def publish_files(root: Path) -> list[Path]:
    """Copy every :data:`PUBLISHED_FILES` entry under ``root/docs``, byte for byte.

    A missing source file raises :class:`FileNotFoundError`, which stops the build rather than
    publishing a page that links to nothing.
    """
    written = []
    for site_path, source_path in PUBLISHED_FILES.items():
        source = root / source_path
        if not source.is_file():
            raise FileNotFoundError(f"{source} is missing; the site cannot serve {site_path}")
        target = root / DOCS_DIR / site_path
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source, target)
        written.append(target)
    return written


def source_times(root: Path) -> dict[str, int]:
    """The modification time of each of :data:`SOURCES` that is there, in whole seconds.

    Zensical rounds the time of a watched file down in the same way.
    """
    return {
        source: int(os.path.getmtime(root / source))
        for source in SOURCES
        if (root / source).is_file()
    }


def write_stale_check(root: Path, times: Mapping[str, int]) -> Path:
    """Write the template that stops a build when a source has another time than in ``times``.

    ``config.watched_files`` is Zensical's list of ``[absolute path, time]`` pairs. A template has
    no statement that raises an error, so the check includes a template that does not exist and
    whose name is the message. A source that is not in the list stops the build too, so the check
    cannot go quiet when a new Zensical no longer gives the list.
    """
    lines = [
        "{#- Written by scripts/docs_prebuild.py (#1766). Do not edit it, and do not commit it:"
        " .gitignore lists it. -#}\n"
    ]
    for source, time in times.items():
        path = json.dumps(str((root / source).resolve()), ensure_ascii=False)
        message = f"{source} changed after the docs step: run python scripts/docs_prebuild.py again"
        lines.append(
            f"{{%- if [{path}, {time}] not in config.watched_files %}}"
            f'{{% include "{message}" %}}{{% endif -%}}\n'
        )
    target = root / STALE_CHECK
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes("".join(lines).encode("utf-8"))
    return target


def point_source_links(root: Path, tag: str | None) -> dict[Path, bytes]:
    """Point the source links of each page under ``root/docs`` at ``tag``, in place.

    Returns the original bytes of each page that changed, so a caller can put them back. With
    ``tag`` of ``None`` nothing changes. The bytes are read and written as they are, so the line
    ends of a Windows checkout stay as they were. If a page fails (it cannot be read or written,
    or it is not UTF-8), the pages already changed are put back before the error goes on, so a
    failed step leaves no page on the tag. A page that cannot be put back is named in a note on
    that error, so neither failure hides the other.
    """
    changed: dict[Path, bytes] = {}
    if tag is None:
        return changed
    try:
        for page in sorted((root / DOCS_DIR).rglob("*.md")):
            before = page.read_bytes()
            after = rewrite_source_links(before.decode("utf-8"), tag).encode("utf-8")
            if after != before:
                # Recorded first, so a write that fails partway is put back too.
                changed[page] = before
                page.write_bytes(after)
    except BaseException as exc:
        try:
            restore(changed)
        except OSError as stuck:
            exc.add_note(str(stuck))
        raise
    return changed


def prepare(
    root: Path | None = None, environ: Mapping[str, str] | None = None
) -> dict[Path, bytes]:
    """Run the three jobs on the checkout at ``root`` (default: this repository).

    The times of the sources are read before the jobs and written after the first two. So an edit
    during the step, or a step that fails, leaves a check that stops the next direct build.

    Returns what :func:`point_source_links` returns. The tag is checked first, so a bad
    :data:`SOURCE_TAG_ENV` stops the step before it writes anything.
    """
    root = _REPO if root is None else root
    tag = source_tag(environ)
    times = source_times(root)
    write_citation_head(root)
    publish_files(root)
    write_stale_check(root, times)
    return point_source_links(root, tag)


def restore(pages: Mapping[Path, bytes]) -> None:
    """Write back the original bytes of each page that :func:`point_source_links` changed.

    Every page is tried. If any cannot be written, one :class:`OSError` names them all after the
    rest are back, chained to the first failure.
    """
    failed: list[tuple[Path, OSError]] = []
    for page, original in pages.items():
        try:
            page.write_bytes(original)
        except OSError as exc:
            failed.append((page, exc))
    if failed:
        names = ", ".join(str(page) for page, _ in failed)
        raise OSError(
            f"could not put back {len(failed)} page(s) the step pointed at a tag: {names}; "
            "check each with `git diff` before you commit: its links may still name the tag, "
            "or, if a write stopped partway, some of its text may be missing"
        ) from failed[0][1]


def main(argv: Sequence[str] | None = None) -> int:
    """Run the step, and with ``--build`` the strict build after it."""
    parser = argparse.ArgumentParser(
        description="Make the citation head, the served schema and the release source links, "
        "then optionally build the site (#1545, ADR-0161).",
    )
    parser.add_argument(
        "--build",
        action="store_true",
        help="after the step, run the strict build and put back any page the step rewrote",
    )
    parser.add_argument(
        "--generator",
        choices=sorted(GENERATORS),
        default=DEFAULT_GENERATOR,
        help=f"the generator that --build runs (default: {DEFAULT_GENERATOR})",
    )
    parser.add_argument("generator_args", nargs="*", help="arguments for the generator, after --")
    args = parser.parse_args(argv)
    if args.generator_args and not args.build:
        parser.error("arguments for the generator need --build")
    try:
        rewritten = prepare()
    except (OSError, ValueError) as exc:
        for line in (str(exc), *getattr(exc, "__notes__", ())):
            print(f"docs_prebuild: {line}", file=sys.stderr)
        return 2
    tag = os.environ.get(SOURCE_TAG_ENV, "").strip()
    print(f"docs_prebuild: wrote {CITATION_PARTIAL} and {len(PUBLISHED_FILES)} served file(s)")
    if rewritten:
        print(f"docs_prebuild: pointed the source links of {len(rewritten)} page(s) at {tag}")
    if not args.build:
        return 0
    command = [sys.executable, *GENERATORS[args.generator], *args.generator_args]
    try:
        return subprocess.run(command, cwd=_REPO, check=False).returncode
    finally:
        restore(rewritten)


if __name__ == "__main__":
    sys.exit(main())
