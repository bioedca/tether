# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""The file names in the command line's sync-conflict warning are printed escaped (#1727).

The warning (PRD §5.4, #560) names the project and each possible conflict copy beside it. A
name may hold a line break or a terminal control sequence, which would split the stderr line
in two or act on the terminal, so the command line escapes every nonprinting character of
the line from one place, ``tether.cli._warn_conflict_copies``, with the rule ``tether batch``
uses for a recorded movie name (#1616). A printable name is shown as it is; the existing
conflict-copy tests of each command pin that. The stores come from the shared test-only
builder ``tests/_analysis_store.py``; nothing here is a scientific oracle.
"""

from __future__ import annotations

import ast
from pathlib import Path

import numpy as np
import pytest

pytest.importorskip("h5py")

from _analysis_store import MEANS, build_store_with_model  # noqa: E402
from tether import cli  # noqa: E402
from tether.cli import main  # noqa: E402
from tether.project import lock  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]

_TAIL = ". Tether does not merge or delete it; compare and reconcile by hand."


def _project(tmp_path: Path) -> Path:
    """A ``src/exp.tether`` with two molecules, which every command here can read."""
    folder = tmp_path / "src"
    folder.mkdir()
    project, _ = build_store_with_model(folder, np.zeros((2, 6), dtype="int64"), MEANS)
    return Path(project.path)


def _warning_lines(err: str) -> list[str]:
    return [line for line in err.splitlines() if "conflict cop" in line]


def test_a_real_copy_with_a_nonprinting_name_is_named_escaped(tmp_path: Path, capsys) -> None:
    # A real sibling, found by the real match. Windows refuses the issue's ESC in a file name
    # but allows a bidi override, which does not print either; the ESC case is below.
    path = _project(tmp_path)
    copy = path.with_name("exp-\u202egpj.tether")
    copy.write_bytes(b"copy")

    assert main(["info", str(path)]) == 0

    err = capsys.readouterr().err
    assert "\u202e" not in err
    assert _warning_lines(err) == [
        "  warning: 1 possible OneDrive/SharePoint conflict copy beside exp.tether: "
        "exp-\\u202egpj.tether" + _TAIL
    ]
    assert copy.read_bytes() == b"copy"


@pytest.mark.parametrize(
    ("name", "shown"),
    [
        ("exp-\x1b[2J.tether", "exp-\\x1b[2J.tether"),
        ("exp-a\nb.tether", "exp-a\\nb.tether"),
        ("exp-\u202egpj.tether", "exp-\\u202egpj.tether"),  # a bidi override (Windows too)
    ],
)
@pytest.mark.parametrize(
    "argv",
    [["info"], ["status"], ["export", "table"], ["hand-off"]],
    ids=["info", "status", "export", "hand-off"],
)
def test_every_command_prints_the_same_escaped_line(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys, argv: list[str], name: str, shown: str
) -> None:
    # One line, with no nonprinting character, that still names the copy, the same for each.
    path = _project(tmp_path)
    monkeypatch.setattr(lock, "conflict_copies", lambda p: [Path(p).with_name(name)])
    extra = {
        "export": ["-o", str(tmp_path / "m.csv")],
        "hand-off": ["-o", str(tmp_path / "m.hdf5")],
    }.get(argv[0], [])

    assert main([*argv, str(path), *extra]) == 0

    (line,) = _warning_lines(capsys.readouterr().err)
    assert line.isprintable()
    assert line == (
        f"  warning: 1 possible OneDrive/SharePoint conflict copy beside exp.tether: {shown}"
        + _TAIL
    )


def test_the_project_name_is_escaped_too(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys
) -> None:
    project = tmp_path / "ex\tp.tether"
    monkeypatch.setattr(lock, "conflict_copies", lambda p: [tmp_path / "ex\tp (1).tether"])

    cli._warn_conflict_copies(project)

    assert capsys.readouterr().err == (
        "  warning: 1 possible OneDrive/SharePoint conflict copy beside ex\\tp.tether: "
        "ex\\tp (1).tether" + _TAIL + "\n"
    )


def test_only_one_function_of_the_command_line_prints_the_warning() -> None:
    # Escaping in one place holds only while every command reaches the notice through it.
    callers = []
    for module in sorted((ROOT / "src" / "tether").glob("cli*.py")):
        tree = ast.parse(module.read_text(encoding="utf-8"))
        for func in ast.walk(tree):
            if not isinstance(func, ast.FunctionDef | ast.AsyncFunctionDef):
                continue
            for node in ast.walk(func):
                if (
                    isinstance(node, ast.Call)
                    and isinstance(node.func, ast.Name)
                    and node.func.id == "conflict_copy_warning"
                ):
                    callers.append((module.name, func.name))
    assert callers == [("cli.py", "_warn_conflict_copies")]
