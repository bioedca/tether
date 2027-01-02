# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""The release acceptance checklist quotes the program that it tests (#1440).

A person follows ``docs/release-acceptance.md`` on clean machines. A label or a message that the
program does not show would make a good candidate fail, so this module pins each of them to the
source. It also pins the words of the seven boxes of #197, the steps and the fields of the record.

It reads the source with :mod:`ast` and never imports Qt, so it is stdlib-only.
"""

from __future__ import annotations

import ast
import hashlib
import re
from functools import cache
from pathlib import Path

_REPO = Path(__file__).resolve().parents[1]
PAGE = _REPO / "docs" / "release-acceptance.md"
RELEASE = _REPO / "docs" / "release.md"
NAV = _REPO / "mkdocs.yml"
SOURCE = _REPO / "src" / "tether"

#: The steps, in order: the heading of each one, without its number.
STEPS = (
    "Download the installer and check it",
    "Install",
    "Start Tether",
    "Open the sample data",
    "Extract, and add a second movie",
    "Curate across the two movies",
    "Plot two selections and export the figure",
    "Uninstall",
)

#: Each message that a pass result quotes, and the start of the source text that builds it, with
#: ``{}`` for each formatted value. It ends where the page stops quoting.
MESSAGES = {
    "Ready — no project is open": ("gui/shell.py", "Ready — no project is open"),
    "Open sample data: copied to": ("gui/sample_data.py", "copied to"),
    "Preview of tutorial_movie.tif completed": ("gui/extraction.py", "Preview of {} {}"),
    "Extracted 3 molecule(s) into tutorial.tether": (
        "gui/extraction.py",
        "Extracted {} molecule(s) into {}",
    ),
    "Extraction queue finished: 1 of 1 movie(s) in tutorial.tether": (
        "gui/extraction_queue.py",
        "Extraction queue {}{}: {} of {} movie(s) in {}",
    ),
    "Opened tutorial.tether — 19 molecule(s)": ("gui/shell.py", "Opened {}{} — {}"),
    "Correction version 1 applied to 19 molecules": (
        "gui/shell.py",
        "Correction version {} applied to {} molecules",
    ),
    "corrected E": ("gui/trace_dock.py", "corrected E"),
    "Idealized the project with consensus VB-HMM: 2 states, 2 molecules fitted": (
        "gui/idealize_project.py",
        "Idealized {} with {}: {} states, {} molecules fitted",
    ),
    "Exported the figure to acceptance.pdf": (
        "gui/analysis_section.py",
        "Exported the figure to {}",
    ),
}

#: Code in the pass results that is not a message: a command, a file, a folder or a molecule.
NOT_MESSAGES = {"gh", "tutorial_movie.tif", "checklist.tif", "mol-4", "Tether sample"}

#: The SHA-256 of each box of #197, without its check box and with its own Markdown.
BOXES = (
    "b21873ea8b334b55362b4a37344c55749b929345e8e7e289b960e2edfb512cdd",
    "24c67940aada3374670387972bb707440826c7b6823f898153dc3f39b1ac5fe7",
    "73e3f4db67d4ddf7ff09ac6bd35c6bbe6d53c9a310bc325ea8d4eb0c668854aa",
    "0f12f2a7eb1bec4b971820cb5626c9c209802ab088135c1775126f86a5bb5feb",
    "13673714dfd811be55364be87464bd6d46afeae833c463e1763e81c578be016a",
    "73f749c1f19f231b5de8fc54b8ae88e9c933b57faf76077739cfbfc0d3bf3419",
    "0803e082d5e914abbcf07ffb6637491cb032d9da2949a110b54f485f24d03cdf",
)

#: The fields that #1440 asks of the record of a run.
RECORD = (
    "Machine",
    "Operating system and version",
    "Installer asset",
    "SHA-256 of the installer",
    "Checklist version",
)


def _page() -> str:
    return PAGE.read_text(encoding="utf-8")


def _sections() -> dict[str, str]:
    """The body of each ``## `` section, by heading."""
    parts = re.split(r"^## (.+)\n", _page(), flags=re.MULTILINE)
    return dict(zip(parts[1::2], parts[2::2], strict=True))


def _steps() -> dict[str, str]:
    return {head: body for head, body in _sections().items() if re.match(r"\d+\. ", head)}


@cache
def _texts(path: Path) -> frozenset[str]:
    """Each string literal of a module, and each f-string with ``{}`` for a formatted value."""
    found = set()
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            found.add(node.value)
        elif isinstance(node, ast.JoinedStr):
            found.add(
                "".join(str(v.value) if isinstance(v, ast.Constant) else "{}" for v in node.values)
            )
    return frozenset(found)


def _table(section: str) -> list[list[str]]:
    """The cells of each table row of a section, without the header and ruler rows."""
    rows = [
        [cell.strip() for cell in line.strip("|").split("|")]
        for line in section.splitlines()
        if line.startswith("|")
    ]
    return [row for row in rows if set(row[0]) != {"-"}]


def test_the_steps_are_the_ones_of_the_issue_and_each_names_its_pass_result() -> None:
    steps = _steps()
    assert list(steps) == [f"{n}. {name}" for n, name in enumerate(STEPS, 1)]
    for heading, body in steps.items():
        assert body.count("**Pass:**") == 1, f"step {heading!r} does not name one pass result"
        assert re.search(r"^1\. ", body, re.MULTILINE), f"step {heading!r} has no numbered action"


def test_each_label_of_the_steps_is_a_label_of_the_program() -> None:
    labels = {
        part.strip()
        for body in _steps().values()
        for bold in re.findall(r"\*\*(.+?)\*\*", body)
        for part in bold.split("→")
        if bold != "Pass:"
    }
    assert {"Help", "Open sample data", "Apply version", "Export figure…"} <= labels
    program = {
        text.replace("&", "")
        for folder in ("gui", "services")
        for path in (SOURCE / folder).rglob("*.py")
        for text in _texts(path)
    }
    assert not labels - program, f"no such label in the program: {sorted(labels - program)}"


def test_each_message_of_the_pass_results_is_a_message_of_the_program() -> None:
    quoted = {
        code
        for body in _steps().values()
        for code in re.findall(r"`([^`]+)`", body.split("**Pass:**")[1])
    }
    assert quoted - NOT_MESSAGES == set(MESSAGES)
    for message, (module, start) in MESSAGES.items():
        texts = _texts(SOURCE / module)
        assert any(text.startswith(start) for text in texts), f"{module} has no {start!r}"
        pattern = ".*".join(re.escape(part) for part in start.split("{}"))
        assert re.search(pattern + "$", message), f"{message!r} is not {start!r}"


def test_the_table_holds_the_seven_boxes_with_their_words_unchanged() -> None:
    rows = _table(_sections()["The seven boxes of issue #197"])[1:]
    assert [row[0] for row in rows] == [str(n) for n in range(1, 8)]
    for (number, words, steps), digest in zip(rows, BOXES, strict=True):
        got = hashlib.sha256(words.encode("utf-8")).hexdigest()
        assert got == digest, f"the words of box {number} changed"
        assert steps.startswith("Step")
    adversarial = _steps()["2. Install"]
    assert "a space and\n   an apostrophe" in adversarial
    assert r"`C:\Users\O'Brien lab\Tether`" in adversarial


def test_the_record_has_its_fields_a_row_for_each_step_and_the_version() -> None:
    version = re.search(r"^\*\*Checklist version: (\d+)\.\*\*", _page(), re.MULTILINE)
    assert version, "the page does not give the checklist a version"
    rows = _table(_sections()["Record of a run"])
    fields = {row[0]: row[1] for row in rows if len(row) == 2}
    assert set(RECORD) <= set(fields)
    assert fields["Checklist version"] == version.group(1)
    assert ["Step", "Pass or fail", "Snags"] in rows
    numbers = {row[0][0] for row in rows if len(row) == 3 and row[0][0].isdigit()}
    assert numbers == {str(n) for n in range(1, len(STEPS) + 1)}


def test_a_maintainer_finds_the_page() -> None:
    nav = NAV.read_text(encoding="utf-8")
    _, found, group = nav.partition("  - Project &amp; maintainers:\n")
    assert found and ": release-acceptance.md\n" in group
    assert "](release-acceptance.md)" in RELEASE.read_text(encoding="utf-8")
