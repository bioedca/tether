# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""The ten task guides under ``docs/how-to/`` keep the shape and the commands #177 set.

The how-to layer is one page per user goal, so a reader who knows what they want lands on
instructions rather than reference. These tests pin what makes those pages usable and true:

* ``docs/how-to/`` holds exactly the ten pages, each in the nav under ``Using Tether``;
* each opens with a task H1, then ``## Who this page is for``, then ``## Before you start``;
* none carries a Markdown table, so no flag enumeration creeps in (reference pages own those);
* every ``tether …`` command in a shell fence parses with the real argparse parser, and no
  page invents a subcommand;
* every call a Python fence makes to an imported ``tether`` function or class method passes
  only arguments that the source signature accepts, and every argument it requires, counting
  the keys of a ``dict(...)`` it spreads with ``**``;
* on the curation and corrections guides (#604), and on the extraction guide and the
  tutorial (#603), every message quoted in code formatting and every label in bold is text
  that the program holds, and every curation key they name is the key the default keymap
  binds;
* the corrections guide and the extraction guide give the application's steps before the
  scripted ones, and the extraction guide leaves the options to the parameter reference.

Imports are already checked by ``tests/test_docs_examples.py``, and so are the calls of every
other docs page (#749); this module pins the ten pages, their commands and the calls they make.
The call reader is shared, in ``tests/_docs_source.py``.
Nothing under ``tether`` is imported except :mod:`tether.cli`, whose ``build_parser`` needs only
``argparse``, and :mod:`tether.gui.curation` for the keymap test, which needs Qt. Signatures and
the program's text are read from source with :mod:`ast`, so the default matrix runs this
without SciPy, h5py or Matplotlib.
"""

from __future__ import annotations

import argparse
import ast
import functools
import html
import importlib.util
import re
import shlex
from pathlib import Path

import pytest
import yaml

from _docs_source import check_call, dict_literals, split_front_matter, tether_calls
from tether.cli import build_parser

ROOT = Path(__file__).resolve().parents[1]
DOCS = ROOT / "docs"
HOW_TO = DOCS / "how-to"
SRC = ROOT / "src"
PAGES = (
    "import-movies.md",
    "import-deep-lasi.md",
    "extract-traces.md",
    "curate-traces.md",
    "apply-corrections.md",
    "idealize.md",
    "analyze.md",
    "export-results.md",
    "share-a-dataset.md",
    "run-a-recipe.md",
)

# Python-Markdown's fenced_code matches fences at column zero only, so this is what renders.
_FENCE_RE = re.compile(
    r"^(?P<fence>`{3,})(?P<lang>[\w+-]*)[ ]*\n(?P<code>.*?)^(?P=fence)[ ]*$", re.M | re.S
)
_TABLE_ROW_RE = re.compile(r"^\s*\|.*\|\s*$", re.M)
_SHELL_LANGS = {"bash", "sh", "console", "powershell"}
_PYTHON_LANGS = {"python", "py", "pycon"}


def _text(name: str) -> str:
    """The page's Markdown, without the YAML front matter that carries its description."""
    return split_front_matter((HOW_TO / name).read_text(encoding="utf-8"))[1]


def _fences(name: str, langs: set[str]) -> list[str]:
    return [m.group("code") for m in _FENCE_RE.finditer(_text(name)) if m.group("lang") in langs]


def _nav_pages(entries: object) -> list[str]:
    if isinstance(entries, list):
        return [page for entry in entries for page in _nav_pages(entry)]
    if isinstance(entries, dict):
        return [page for value in entries.values() for page in _nav_pages(value)]
    return [entries] if isinstance(entries, str) else []


def test_the_folder_holds_exactly_the_ten_pages() -> None:
    assert sorted(p.name for p in HOW_TO.iterdir()) == sorted(PAGES)


def test_every_page_is_in_the_nav_under_using_tether() -> None:
    config = yaml.safe_load((ROOT / "mkdocs.yml").read_text(encoding="utf-8"))
    groups = {}
    for entry in config["nav"]:
        ((title, children),) = entry.items()
        groups[html.unescape(title)] = _nav_pages(children)
    for name in PAGES:
        assert f"how-to/{name}" in groups["Using Tether"], name


@pytest.mark.parametrize("name", PAGES)
def test_page_opens_with_task_title_reader_and_prerequisites(name: str) -> None:
    lines = _text(name).splitlines()
    assert lines[0].startswith("# "), name
    headings = [line for line in lines if line.startswith("## ")]
    assert headings[:2] == ["## Who this page is for", "## Before you start"], name


@pytest.mark.parametrize("name", PAGES)
def test_page_has_no_table(name: str) -> None:
    assert not _TABLE_ROW_RE.search(_text(name)), name


def _tether_commands() -> list[tuple[str, list[str]]]:
    found = []
    for name in PAGES:
        for code in _fences(name, _SHELL_LANGS):
            for line in code.splitlines():
                if re.match(r"tether(-gui)?\s", line):
                    found.append((name, shlex.split(line)))
    return found


#: The ``tether`` commands the how-to pages show.
_SHOWN_COMMANDS = {
    "extract",
    "batch",
    "idealize",
    "export",
    "info",
    "run",
    "approve",
    "label",
    "finish-review",
    "correct",
    "package",
    "deposit",
}


def test_the_pages_show_tether_commands() -> None:
    assert {argv[1] for _, argv in _tether_commands() if argv[0] == "tether"} == _SHOWN_COMMANDS


def _command_parser(argv: list[str]) -> tuple[argparse.ArgumentParser, int]:
    """The parser that owns ``argv``'s options, and the index of its first argument.

    ``tether export`` has forms of its own (#658), so ``tether export table …`` takes its
    options from the ``table`` parser under ``export``; the others are one level deep.
    """
    parser, depth = build_parser(), 1
    while depth < len(argv):
        subs = [a for a in parser._actions if isinstance(a, argparse._SubParsersAction)]
        if not subs or argv[depth] not in subs[0].choices:
            break
        parser, depth = subs[0].choices[argv[depth]], depth + 1
    return parser, depth


@pytest.mark.parametrize(("name", "argv"), _tether_commands())
def test_every_tether_command_parses(name: str, argv: list[str]) -> None:
    if argv[0] == "tether-gui":
        assert len(argv) == 2 and argv[1].endswith(".tether"), (name, argv)
        return
    assert argv[1] in _SHOWN_COMMANDS, argv
    parser = build_parser()
    command, first = _command_parser(argv)
    assert command is not parser, (name, argv)
    options = set(command._option_string_actions)
    # Exact spellings only: argparse would also accept an abbreviation a reader cannot grep.
    for token in argv[first:]:
        if token.startswith("-"):
            assert token.split("=", 1)[0] in options, (name, token)
    try:
        parser.parse_args(argv[1:])
    except SystemExit as exc:  # argparse exits on an unknown flag or a bad value
        pytest.fail(f"{name}: {shlex.join(argv)} does not parse (exit {exc.code})")


def _python_calls() -> list[tuple[str, str, ast.Call, ast.FunctionDef | None, bool, dict]]:
    found = []
    for name in PAGES:
        for code in _fences(name, _PYTHON_LANGS):
            tree = ast.parse(re.sub(r"^(>>> |\.\.\. )", "", code, flags=re.M))
            spreads = dict_literals(tree)
            for label, call, target, bound in tether_calls(SRC, tree):
                found.append((name, label, call, target, bound, spreads))
    return found


def test_the_pages_call_tether() -> None:
    assert {label for _, label, *_ in _python_calls()} >= {
        "compute_photobleach",
        "compute_leakage_alpha",
        "compute_gamma",
        "compute_corrected_fret",
        "idealize_molecules",
        "reidealize",
        "population_apparent_e_histogram_ci",
        "population_transition_density",
        "population_dwell_times",
        "export_figure",
        "export_molecule_table_csv",
        "export_deeplasi_txt",
        "export_subset_tether",
        "Project.open",
    }


@pytest.mark.parametrize(
    ("name", "label", "call", "func", "bound", "spreads"),
    _python_calls(),
    ids=lambda v: v if isinstance(v, str) else "",
)
def test_every_tether_call_matches_its_signature(name, label, call, func, bound, spreads) -> None:
    assert func is not None, f"{name}: {label} names no def in the source"
    assert check_call(call, func, bound=bound, spreads=spreads) == [], (name, label)


# --- the quoted text of the application's guides (#604, #603) ---------------------------------

#: The guides that #604 and #603 rewrote, the tutorial with them. Each quoted message, label
#: and key on them is checked below.
GUARDED = ("curate-traces.md", "apply-corrections.md", "extract-traces.md", "../tutorial.md")

_CODE_SPAN_RE = re.compile(r"(?<!`)`([^`]+)`(?!`)")
_BOLD_RE = re.compile(r"\*\*([^*]+)\*\*")

#: Each curation key the guides name in bold: the Qt key and the action the default keymap
#: binds to it (``tether.gui.curation.Keymap.default``).
CURATION_KEYS = {
    "Space": ("Key_Space", "accept"),
    "Backspace": ("Key_Backspace", "reject"),
    "Delete": ("Key_Delete", "reject"),
    "Enter": ("Key_Return", "jump"),
    "Right arrow": ("Key_Right", "next"),
    "Down arrow": ("Key_Down", "next"),
    "Left arrow": ("Key_Left", "prev"),
    "Up arrow": ("Key_Up", "prev"),
    "U": ("Key_U", "next_undecided"),
    "F": ("Key_F", "find_similar"),
    "N": ("Key_N", "next_recommended"),
    "G": ("Key_G", "grid"),
    "R": ("Key_R", "reset_window"),
    "P": ("Key_P", "photobleach"),
    "I": ("Key_I", "idealize"),
    "0": ("Key_0", "clear_category"),
    "1": ("Key_1", "assign_category"),
    "2": ("Key_2", "assign_category"),
    "9": ("Key_9", "assign_category"),
    "-": ("Key_Minus", "window_start_dec"),
    "=": ("Key_Equal", "window_start_inc"),
    "[": ("Key_BracketLeft", "window_end_dec"),
    "]": ("Key_BracketRight", "window_end_inc"),
    "C": ("Key_C", "reserved"),
    "V": ("Key_V", "reserved"),
}

#: Keys the guides name that are not curation keys: the menu shortcuts the shell sets from
#: Qt's standard keys (``_set_standard_shortcuts`` and Edit → Undo/Redo in ``gui/shell.py``)
#: and the three keys the shortcut editor keeps for moving between its fields
#: (``gui/keymap_editor.py``). Each is looked up in the source by its own test below.
OTHER_KEYS = ("Ctrl+Z", "Ctrl+Shift+Z", "Ctrl+Y", "Cmd+Z", "Tab", "Shift+Tab", "Esc")

#: Bold that is emphasis, or text the program does not hold as one string, with the reason.
BOLD_NOT_FROM_THE_PROGRAM = {
    "acceptor bleaches before their donor": "emphasis in a prerequisite",
    "for each condition in the project": "emphasis in a prerequisite",
    "each": "emphasis in a prerequisite",
    "before": "emphasis in a prerequisite",
    "included": "emphasis in what an uncurated label does",
    "frame cursor": "a term the page defines",
    "Uncurated": "the name of a curation state in prose (glossary: curation label)",
    "OK": "Qt's standard dialog button (QDialogButtonBox.Ok), not a Tether string",
    "Yes": "Qt's standard dialog button (QMessageBox.Yes), not a Tether string",
    "Who this page is for.": "the lead-in of the tutorial",
    "`mol-0`": "a molecule of the sample movie, as a lead-in",
    "`mol-1`": "a molecule of the sample movie, as a lead-in",
    "`mol-2`": "a molecule of the sample movie, as a lead-in",
    "both jump up together": "emphasis in what a trace shows",
    "swap": "emphasis in what a trace shows",
    "FRET-efficiency histogram": "a plot title of tether.services.plots, not of tether.gui",
    "Check which half of the frame is the donor before you extract.": "a warning",
    "Choose `donor-anchored` in Colocalization rule for low-FRET molecules or a dark "
    "acceptor.": "a warning",
    "The registration.": "the lead-in of a check",
    "The donor half.": "the lead-in of a check",
    "The tags.": "the lead-in of a check",
    "A dot": "a mark on the bead image",
    "A ring round a dot": "a mark on the bead image",
    "A yellow line": "a mark on the bead image",
    "A pink cross": "a mark on the bead image",
    "Pairs removed": "the second half of the line that starts with Pairs used",
    "To change the map:": "the lead-in of a list",
    "To give the map default frame steps": "the lead-in of a paragraph",
    "To accept the map": "the lead-in of a paragraph",
}

#: Code spans that are not the program's text, with the reason.
CODE_NOT_FROM_THE_PROGRAM = {
    "correct.py": "a file name the reader gives the page's script",
    "your-name": "a placeholder for the reader's curator name",
    "alpha = None": "a line the page's own script prints",
    "gamma = None": "a line the page's own script prints",
    "project.accept(key, labeler=…)": "a call, checked as Python by the signature tests",
    "project.reject(key, labeler=…)": "a call, checked as Python by the signature tests",
    "beads.png": "a file name after the reader's bead file: <name>.png",
    "add_movie.py": "a file name the reader gives the page's script",
    "scripts/make_tutorial_movie.py": "the script in the repository that made the sample movie",
    "Tutorial": "the condition name the reader types",
    "Reject reason refused": 'built as f"{verb} refused" with verb = "Reject reason"',
}


def _squash(text: str) -> str:
    return " ".join(text.split())


@functools.cache
def _program_text(
    package: str = "tether",
) -> tuple[frozenset[str], str, tuple[re.Pattern[str], ...], frozenset[str]]:
    """Every string the program holds: the literals, a blob of them, f-string patterns, names.

    Docstrings are left out: they describe the program, and a guide must quote what it shows.

    A menu's ``&`` mnemonic is dropped, as Qt draws it. An f-string becomes a pattern whose
    replacement fields match any text, so a quoted example such as
    ``Category 2 (bound) set for mol-4`` matches ``f"Category {n} ({name}) set for {target}"``.
    """
    literals: set[str] = set()
    patterns: list[re.Pattern[str]] = []
    names: set[str] = set()
    for path in sorted((SRC / package).rglob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        # A docstring describes the program; it is not text the program shows.
        prose = {
            id(n.value)
            for n in ast.walk(tree)
            if isinstance(n, ast.Expr) and isinstance(n.value, ast.Constant)
        }
        for node in ast.walk(tree):
            if id(node) in prose:
                continue
            if isinstance(node, ast.Constant) and isinstance(node.value, str):
                literals.add(_squash(node.value.replace("&", "")))
            elif isinstance(node, ast.JoinedStr):
                parts = [
                    re.escape(_squash(v.value.replace("&", "")))
                    if isinstance(v, ast.Constant)
                    else ".+?"
                    for v in node.values
                ]
                if sum(len(p) for p in parts if p != ".+?") > 3:
                    patterns.append(re.compile("".join(parts)))
            elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                names.add(node.name)
            elif isinstance(node, ast.Attribute):
                names.add(node.attr)
            elif isinstance(node, ast.Name):
                names.add(node.id)
    return frozenset(literals), "\n".join(sorted(literals)), tuple(patterns), frozenset(names)


def _quoted(name: str) -> tuple[list[str], list[str]]:
    """The code spans and the bold spans of a guide's prose, fenced code left out."""
    prose = _FENCE_RE.sub("", _text(name))
    codes = [_squash(c) for c in _CODE_SPAN_RE.findall(prose)]
    bolds = [_squash(b) for b in _BOLD_RE.findall(prose)]
    return list(dict.fromkeys(codes)), list(dict.fromkeys(bolds))


def _forms(text: str) -> tuple[str, ...]:
    """The forms of a code span to look up: as written, and without its punctuation.

    A status suffix in parentheses, a ``/settings/…`` group, a keyword argument written as
    ``name=`` and an environment variable written as ``$NAME`` are looked up by the name.
    """
    forms = [text]
    if text.startswith("(") and text.endswith(")"):
        forms.append(text[1:-1])
    if text.startswith("/settings/"):
        forms.append(text.removeprefix("/settings/"))
    if text.endswith("="):
        forms.append(text[:-1])
    if text.startswith("$"):
        forms.append(text[1:])
    return tuple(forms)


def _message_in_program(text: str) -> bool:
    _literals, blob, patterns, names = _program_text()
    if any(form in blob or form in names for form in _forms(text)):
        return True
    return any(p.search(text) for p in patterns)


def _label_in_program(text: str) -> bool:
    """A label is a whole string of the application, or its start up to a non-letter."""
    literals, _blob, patterns, _names = _program_text("tether/gui")
    if text in literals or any(p.fullmatch(text) for p in patterns):
        return True
    return any(
        lit.startswith(text) and len(lit) > len(text) and not lit[len(text)].isalnum()
        for lit in literals
    )


@pytest.mark.parametrize("name", GUARDED)
def test_every_quoted_message_is_the_programs_text(name: str) -> None:
    codes, _bolds = _quoted(name)
    allowed = CODE_NOT_FROM_THE_PROGRAM
    missing = [c for c in codes if c not in allowed and not _message_in_program(c)]
    assert not missing, f"{name}: quoted text the program does not hold: {missing}"


@pytest.mark.parametrize("name", GUARDED)
def test_every_bold_label_is_the_programs_text(name: str) -> None:
    """Each bold menu, item, button or panel name is text of ``tether.gui``."""
    _codes, bolds = _quoted(name)
    missing = []
    for bold in bolds:
        for part in bold.split(" → "):  # a menu path, one menu or item at a time
            known = part in CURATION_KEYS or part in OTHER_KEYS or part in BOLD_NOT_FROM_THE_PROGRAM
            if not known and not _label_in_program(part):
                missing.append(part)
    assert not missing, f"{name}: bold text the program does not hold: {missing}"


def test_the_allowances_are_still_on_the_pages() -> None:
    """An allowance that no guide uses any more goes, so the lists cannot only grow."""
    codes = {c for name in GUARDED for c in _quoted(name)[0]}
    bolds = {p for name in GUARDED for b in _quoted(name)[1] for p in b.split(" → ")}
    assert set(CODE_NOT_FROM_THE_PROGRAM) <= codes, set(CODE_NOT_FROM_THE_PROGRAM) - codes
    assert set(BOLD_NOT_FROM_THE_PROGRAM) <= bolds, set(BOLD_NOT_FROM_THE_PROGRAM) - bolds
    keys = set(CURATION_KEYS) | set(OTHER_KEYS)
    assert keys <= bolds, keys - bolds


def test_the_other_keys_are_the_shells() -> None:
    shell = (SRC / "tether" / "gui" / "shell.py").read_text(encoding="utf-8")
    editor = (SRC / "tether" / "gui" / "keymap_editor.py").read_text(encoding="utf-8")
    for chord in ("Ctrl+Z", "Ctrl+Shift+Z", "Ctrl+Y"):
        assert f'"{chord}"' in shell, chord
    for key in ("Key_Tab", "Key_Backtab", "Key_Escape"):
        assert key in editor, key


_HAS_QT = all(importlib.util.find_spec(m) is not None for m in ("pyqtgraph", "PySide6"))


@pytest.mark.skipif(not _HAS_QT, reason="pyqtgraph/PySide6 not installed")
def test_every_curation_key_is_the_default_keymaps() -> None:
    from pyqtgraph.Qt import QtCore

    from tether.gui.curation import Keymap

    bindings = Keymap.default().bindings
    for label, (qt_key, action) in CURATION_KEYS.items():
        command = bindings[(int(getattr(QtCore.Qt.Key, qt_key).value), 0)]
        assert command.action.value == action, (label, command)


def test_the_corrections_guide_gives_the_application_first() -> None:
    """The application's steps come first; the scripted estimate is a later section (#604)."""
    lines = _text("apply-corrections.md").splitlines()
    headings = [line for line in lines if line.startswith("## ")]
    numbered = [h for h in headings if re.match(r"## \d\. ", h)]
    assert numbered[0] == "## 1. Run the correction pass in the application"
    assert "## 2. If the desktop application says corrections unavailable" in numbered
    assert headings.index("## Estimate the factors with a script") > headings.index(numbered[-1])
    text = _text("apply-corrections.md")
    assert '!!! warning "Corrections unavailable"' in text
    for action in ("**Load a donor-only sample…**", "**Enter α and γ…**", "**Keep apparent E**"):
        assert action in text, action
    assert "### What an apparent-E result can and cannot be used for" in text


def test_the_extraction_guide_gives_the_application_first() -> None:
    """The application's steps come first; the command line is a later link to its page (#603)."""
    text = _text("extract-traces.md")
    headings = [line for line in text.splitlines() if line.startswith("## ")]
    assert headings[2] == "## Extract in the application"
    command_line = headings.index("## Extract from the command line")
    assert command_line > headings.index("## Add another movie to a project")
    # No command and no link to the command line stands in for a step of the application.
    steps = text[text.index("### 1. ") : text.index("### 5. ")]
    assert not _FENCE_RE.search(steps)
    section = text.split("## Extract from the command line\n")[1].split("\n## ")[0]
    assert "(../cli.md" in section


def test_the_extraction_guide_leaves_the_options_to_the_reference() -> None:
    """The options stand in one place, ``reference/parameters.md``; the guide links it (#603).

    ``tests/test_docs_parameter_defaults.py`` pins that each option of the page is there. Here
    no bullet of the guide may pair a label with its code name, which was the second list.
    """
    text = _text("extract-traces.md")
    assert "(../reference/parameters.md#detection-and-extraction)" in text
    source = (SRC / "tether" / "gui" / "extraction.py").read_text(encoding="utf-8")
    table = next(
        node.value
        for node in ast.parse(source).body
        if isinstance(node, ast.AnnAssign) and ast.unparse(node.target) == "OPTION_TEXTS"
    )
    assert isinstance(table, ast.Dict)
    codes = {ast.literal_eval(key) for key in table.keys if key is not None}
    assert len(codes) > 20
    bullets = [line for line in text.splitlines() if re.match(r"\s*(?:[-*]|\d+\.) ", line)]
    listed = {c for line in bullets for c in _CODE_SPAN_RE.findall(line)} & codes
    assert not listed, listed


def test_the_readme_round_trip_link_still_lands() -> None:
    """The README links the old round-trip heading; an explicit anchor keeps it (#604)."""
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    old = "go-between-a-trace-and-its-movie-spot"
    assert f"curate-traces.md#{old}" in readme
    text = _text("curate-traces.md")
    assert f'<a id="{old}"></a>\n\n### Go from a trace to its spot' in text
