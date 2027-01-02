# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""The font files of the documentation site, read with fontTools (#1554).

Body text is Red Hat Text and code is Red Hat Mono. Source Sans 3 and Source Code Pro give the
characters that the Red Hat fonts do not have. These tests check that:

* each of the seven files has the SHA-256 that ``scripts/brand/README.md`` records;
* the ``unicode-range`` of a Source font names no character of the Red Hat font before it, and
  names each other character of the Source font. So a browser gets the file only for a page that
  has a character without a glyph in the Red Hat font, and that character then shows;
* the theme's font lists, which body text and code read, name the two fonts in that order.

``tests/test_docs_site_brand.py`` checks the list of the files and the ``@font-face`` addresses.
fontTools and brotli, which reads WOFF2, are in the base lock.
"""

from __future__ import annotations

import hashlib
import re
from pathlib import Path

import pytest
from fontTools.ttLib import TTFont

_REPO = Path(__file__).resolve().parents[1]
FONTS = _REPO / "docs" / "assets" / "fonts"
SITE_CSS = _REPO / "docs" / "stylesheets" / "site.css"
TOKENS_CSS = _REPO / "docs" / "stylesheets" / "tokens.css"
RECORD = _REPO / "scripts" / "brand" / "README.md"

#: Each Source file, with the Red Hat files that come before it in a font list.
COMPANIONS = {
    "SourceSans3-Regular.ttf.woff2": (
        "RedHatText-Regular.woff2",
        "RedHatText-Italic.woff2",
        "RedHatText-Bold.woff2",
        "RedHatDisplay-Medium.ttf",
        "RedHatDisplay-Bold.ttf",
    ),
    "SourceCodePro-Regular.ttf.woff2": ("RedHatMono-Regular.woff2",),
}
COMPANIONS["SourceSans3-Semibold.ttf.woff2"] = COMPANIONS["SourceSans3-Regular.ttf.woff2"]


def _characters(name: str) -> set[int]:
    with TTFont(FONTS / name) as font:
        return set(font.getBestCmap())


def _unicode_range(name: str) -> set[int]:
    """The code points of the ``unicode-range`` of the one face that loads ``name``."""
    faces = re.findall(r"@font-face\s*\{(.*?)\}", SITE_CSS.read_text(encoding="utf-8"), re.DOTALL)
    (face,) = [face for face in faces if f"/{name}" in face]
    (value,) = re.findall(r"unicode-range:([^;]+);", face)
    found: set[int] = set()
    for part in value.split(","):
        match = re.fullmatch(r"U\+([0-9A-F]+)(?:-([0-9A-F]+))?", part.strip())
        assert match, part
        first = int(match[1], 16)
        last = int(match[2], 16) if match[2] else first
        found.update(range(first, last + 1))
    return found


def test_each_font_file_has_the_recorded_sha256_and_size() -> None:
    record = RECORD.read_text(encoding="utf-8")
    rows = re.findall(r"^\| `([\w.-]+\.woff2)` \| ([\d,]+) \| `([0-9a-f]{64})` \|$", record, re.M)
    assert sorted(name for name, _, _ in rows) == sorted(p.name for p in FONTS.glob("*.woff2"))
    assert len(rows) == 7
    for name, size, digest in rows:
        data = (FONTS / name).read_bytes()
        assert (len(data), hashlib.sha256(data).hexdigest()) == (
            int(size.replace(",", "")),
            digest,
        ), name


@pytest.mark.parametrize("companion", sorted(COMPANIONS))
def test_a_source_font_has_the_range_of_the_characters_that_red_hat_lacks(companion: str) -> None:
    source, named = _characters(companion), _unicode_range(companion)
    for red_hat in COMPANIONS[companion]:
        assert not named & _characters(red_hat), red_hat
    # The fonts of one list have the same characters, so the first one stands for each.
    assert source - _characters(COMPANIONS[companion][0]) <= named
    assert {ord(character) for character in "αγ→≥≤≈Δδσ"} <= named & source


def test_body_text_and_code_name_the_red_hat_font_and_then_its_companion() -> None:
    (rule,) = re.findall(
        r"^\[data-md-color-scheme\] \{(.*?)^\}", TOKENS_CSS.read_text(encoding="utf-8"), re.S | re.M
    )
    fonts = dict(re.findall(r"(--[\w-]+-font):\s*([^;]+);", rule))
    assert fonts == {
        "--md-text-font": '"Red Hat Text", "Source Sans 3"',
        "--md-code-font": '"Red Hat Mono", "Source Code Pro"',
        "--tether-heading-font": '"Red Hat Display", var(--md-text-font-family)',
        "--tether-body-font": "var(--md-text-font-family)",
        "--tether-code-font": "var(--md-code-font-family)",
    }
