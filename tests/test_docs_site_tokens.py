# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""The token stylesheet has the values of the approved site design (#1553).

``docs/maintainers/site-design.md`` records the design, and ``docs/stylesheets/tokens.css`` gives
it to the site. These tests keep the two files equal:

* each row of the table "Colors" is one token, with the value of each scheme, and the stylesheet
  sets no token color that the table does not have;
* the sizes, the corners and the space unit are those of the tables "Type" and "Shape and space";
* each text color has a contrast of 7:1 or more with each ground that it is on.

``tests/test_docs_site_brand.py`` checks that the site loads the stylesheet. Stdlib only.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

_REPO = Path(__file__).resolve().parents[1]
DESIGN = _REPO / "docs" / "maintainers" / "site-design.md"
TOKENS_CSS = _REPO / "docs" / "stylesheets" / "tokens.css"

#: Each row of the table "Colors" and its token. The last row has no hexadecimal value.
COLOR_TOKENS = {
    "Page": "--tether-page",
    "Tile": "--tether-tile",
    "Text": "--tether-text",
    "Muted text": "--tether-text-muted",
    "Line": "--tether-line",
    "Strong line": "--tether-line-strong",
    "Strong": "--tether-strong",
    "Text on strong": "--tether-strong-text",
    "Ink band": "--tether-band",
    "Text on the ink band": "--tether-band-text",
    "Muted text on the ink band": "--tether-band-text-muted",
    "Line on the ink band": "--tether-band-line",
}
CODE_GROUND = "Inline code ground"
#: Each text color with the grounds that it is on.
TEXT_ON_GROUND = [
    ("--tether-text", "--tether-page"),
    ("--tether-text", "--tether-tile"),
    ("--tether-text-muted", "--tether-page"),
    ("--tether-text-muted", "--tether-tile"),
    ("--tether-strong-text", "--tether-strong"),
    ("--tether-band-text", "--tether-band"),
    ("--tether-band-text-muted", "--tether-band"),
]


def _css() -> str:
    return re.sub(r"/\*.*?\*/", "", TOKENS_CSS.read_text(encoding="utf-8"), flags=re.DOTALL)


def _block(selector: str) -> dict[str, str]:
    """The custom properties of the one rule that has exactly ``selector``."""
    (body,) = re.findall(rf"^{re.escape(selector)} \{{(.*?)^\}}", _css(), re.DOTALL | re.MULTILINE)
    return dict(re.findall(r"(--[\w-]+):\s*([^;]+);", body))


def _table(heading: str) -> dict[str, list[str]]:
    """The rows of the table below ``## heading`` of the design page, by their first cell."""
    _, found, rest = DESIGN.read_text(encoding="utf-8").partition(f"\n## {heading}\n")
    assert found, f"no section {heading!r}"
    lines = [line for line in rest.split("\n## ", 1)[0].splitlines() if line.startswith("|")]
    rows = [[cell.strip() for cell in line.strip("|").split("|")] for line in lines[2:]]
    return {row[0]: row[1:] for row in rows}


def _rgb(color: str) -> tuple[float, ...]:
    return tuple(int(color[i : i + 2], 16) for i in (1, 3, 5))


def _contrast(first: tuple[float, ...], second: tuple[float, ...]) -> float:
    """The WCAG 2.1 contrast ratio of two colors with channels from 0 to 255."""

    def luminance(color: tuple[float, ...]) -> float:
        parts = [c / 255 for c in color]
        r, g, b = (c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4 for c in parts)
        return 0.2126 * r + 0.7152 * g + 0.0722 * b

    high, low = sorted((luminance(first), luminance(second)), reverse=True)
    return (high + 0.05) / (low + 0.05)


@pytest.mark.parametrize(("scheme", "column"), [("default", 0), ("slate", 1)])
def test_each_color_is_the_color_of_the_design(scheme: str, column: int) -> None:
    rows = _table("Colors")
    assert set(rows) == {*COLOR_TOKENS, CODE_GROUND}
    design = {}
    for name, token in COLOR_TOKENS.items():
        value = re.match(r"`(#[0-9a-f]{6})`", rows[name][column])
        assert value, (name, rows[name][column])
        design[token] = value.group(1)
    assert _block(f'[data-md-color-scheme="{scheme}"]') == design


def test_the_ground_of_inline_code_is_the_text_color_at_the_share_of_the_design() -> None:
    light, dark, _use = _table("Colors")[CODE_GROUND]
    assert light == dark == "The text color at 9 %"
    ground = _block("[data-md-color-scheme]")["--tether-code-ground"]
    assert ground == "color-mix(in srgb, var(--tether-text) 9%, transparent)"


def test_the_type_sizes_are_those_of_the_design() -> None:
    rows, root = _table("Type"), _block(":root")
    heading, sizes = rows["Heading font"]
    assert f"Red Hat Display {root['--tether-heading-weight']}" == heading
    for name, token in {
        "Page title": "--tether-title-size",
        "section": "--tether-section-size",
        "subsection": "--tether-subsection-size",
        "home banner": "--tether-banner-size",
    }.items():
        assert f"{name} {root[token].replace('em', ' em')}" in sizes.rstrip(".").split(", "), name
    label = (
        f"Red Hat Display {root['--tether-label-weight']}, "
        f"{root['--tether-label-size'].replace('em', ' em')}, capitals, "
        f"letter space {root['--tether-label-spacing'].replace('em', ' em')}"
    )
    assert rows["Label"][0] == label
    assert rows["Code font"][1] == f"{root['--tether-code-size'].replace('em', ' em')}."
    assert f" {root['--tether-body-weight']}," in rows["Body font"][0]
    # A browser has 16 px for 100 %, so 1rem is 20 px with the one rule for html.
    (percent,) = re.findall(r"\bhtml \{\s*font-size: ([\d.]+)%;\s*\}", _css())
    body = float(root["--tether-body-size"].removesuffix("rem")) * 16 * float(percent) / 100
    assert rows["Body font"][1] == (
        f"{body:g} px, line height {root['--tether-body-line-height']}, "
        f"a line of {root['--tether-measure'].replace('em', ' em')} at most."
    )


def test_the_corners_and_the_space_unit_are_those_of_the_design() -> None:
    rows, root = _table("Shape and space"), _block(":root")
    tokens = {
        "Small corner": "--tether-corner-small",
        "Tile corner": "--tether-corner-tile",
        "Full corner": "--tether-corner-full",
        "Space unit": "--tether-space",
    }
    assert set(rows) == set(tokens)
    for name, token in tokens.items():
        if name == "Full corner":  # a radius larger than any part gives half of its height
            assert (rows[name][0], root[token]) == ("Half of the height", "999px")
        else:
            assert rows[name][0].replace(" ", "") == root[token], name


@pytest.mark.parametrize("scheme", ["default", "slate"])
def test_each_text_color_has_7_to_1_on_its_grounds(scheme: str) -> None:
    colors = {n: _rgb(v) for n, v in _block(f'[data-md-color-scheme="{scheme}"]').items()}
    ratios = {pair: _contrast(colors[pair[0]], colors[pair[1]]) for pair in TEXT_ON_GROUND}
    # Code in a sentence: the text color on itself at 9 % over the page, and over a tile.
    text = colors["--tether-text"]
    for under in ("--tether-page", "--tether-tile"):
        ground = tuple(0.09 * t + 0.91 * g for t, g in zip(text, colors[under], strict=True))
        ratios["code", under] = _contrast(text, ground)
    assert {pair: round(r, 2) for pair, r in ratios.items() if r < 7} == {}
