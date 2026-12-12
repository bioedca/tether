# SPDX-FileCopyrightText: 2026 The Tether Authors
# SPDX-License-Identifier: GPL-3.0-or-later
"""The fence-overlap check (#1682), run on recorded charters.

`.agents/bin/fence_check.py` fails when two open sprint charters overlap: a path that could match a
glob of each fence, an issue both list, or a charter pull request touching the other charter's
fence. What is asserted is the verdict and exit code on recorded inputs, that a charter whose fence
cannot be read fails closed rather than counting as empty, that the charter template parses, and
that the workflow runs the script. Nothing here reaches GitHub.

Stdlib and PyYAML only, so it runs on the base 3-OS `test` matrix.
"""

from __future__ import annotations

import importlib.util
import re
from pathlib import Path

import pytest
import yaml

_REPO = Path(__file__).resolve().parents[1]
_spec = importlib.util.spec_from_file_location(
    "test_fence_check_mod", _REPO / ".agents" / "bin" / "fence_check.py"
)
assert _spec is not None and _spec.loader is not None
fc = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(fc)


def charter(number: int, fence: list[str], issues: str) -> dict:
    body = "<!-- tether-sprint-charter -->\n\n### Issues\n\n" + issues + "\n\n### Fence\n\n"
    body += "".join(f"- `{glob}`\n" for glob in fence) + "\n### Exit criteria\n\n- `not/a/glob`\n"
    return {"number": number, "body": body, "fence": fc.fence_of(body)}


GUI = charter(1800, ["src/tether/gui/**", "tests/test_gui_*.py"], "#1504 #1656")
IMPORT = charter(1801, ["src/tether/io/**", "src/tether/cli.py", "docs/cli.md"], "#1662 #1619")


@pytest.mark.parametrize(
    ("a", "b", "meet"),
    [
        ("docs/**", "docs/agents/*.md", True),
        ("src/tether/gui/**", "src/**/shell.py", True),
        ("src/tether/cli*.py", "src/tether/cli_import.py", True),
        ("tests/test_gui_*.py", "tests/test_*_shell.py", True),
        ("src/a/*.py", "src/a/*.md", False),
        ("docs/*.md", "docs/agents/sprints.md", False),
        ("src/tether/gui/**", "src/tether/cli.py", False),
    ],
)
def test_two_globs_meet_when_one_path_could_match_both(a: str, b: str, meet: bool) -> None:
    assert fc.globs_meet(a, b) is meet
    assert fc.globs_meet(b, a) is meet


def test_disjoint_charters_pass() -> None:
    assert fc.overlaps([GUI, IMPORT]) == []


def test_an_overlapping_fence_fails_even_on_a_path_that_does_not_exist_yet() -> None:
    other = charter(1802, ["src/tether/**/new_module.py"], "#1700")
    assert fc.overlaps([GUI, other]) == [
        "#1800 and #1802: fence globs `src/tether/gui/**` and `src/tether/**/new_module.py` "
        "can match the same path"
    ]


def test_three_charters_are_checked_in_every_pair() -> None:
    """Up to three sprints run at once (#1900), so the first and the third are a pair as well."""
    third = charter(1802, ["tests/test_gui_theme.py", ".github/workflows/ci.yml"], "#1901")
    assert fc.overlaps([GUI, IMPORT, third]) == [
        "#1800 and #1802: fence globs `tests/test_gui_*.py` and `tests/test_gui_theme.py` "
        "can match the same path"
    ]


def test_an_issue_two_charters_list_is_an_overlap() -> None:
    other = charter(1802, ["docs/how-to/**"], "#1656 and #1700")
    assert fc.overlaps([GUI, other]) == ["#1800 and #1802: both list #1656"]


def test_a_charter_pr_touching_the_other_fence_is_an_overlap() -> None:
    pr = {"number": 1900, "closes": {1504}, "files": ["src/tether/gui/shell.py", "docs/cli.md"]}
    assert fc.overlaps([GUI, IMPORT], pr) == [
        "PR #1900 (charter #1800) touches `docs/cli.md`, inside charter #1801's fence"
    ]


def test_a_rename_out_of_the_other_fence_is_an_overlap(monkeypatch) -> None:
    moved = {"filename": "src/tether/io/moved.py", "previous_filename": "src/tether/gui/shell.py"}
    answers = {"repos/bioedca/tether/pulls/1901": {"body": "Closes #1662", "changed_files": 1}}

    def fake_gh(path: str) -> object:
        return answers.get(path, [moved])

    monkeypatch.setattr(fc, "gh", fake_gh)
    pr = fc.read_pr(1901)
    assert pr["files"] == ["src/tether/gui/shell.py", "src/tether/io/moved.py"]
    assert fc.overlaps([GUI, IMPORT], pr) == [
        "PR #1901 (charter #1801) touches `src/tether/gui/shell.py`, inside charter #1800's fence"
    ]


def test_a_closing_reference_qualified_by_this_repository_counts(monkeypatch) -> None:
    body = "Fixes bioedca/tether#1504, fixes other/repo#1656, closes #1700"
    monkeypatch.setattr(fc, "gh", lambda path: {"body": body} if path.endswith("/1902") else [])
    assert fc.read_pr(1902)["closes"] == {1504, 1700}


def test_a_truncated_file_list_is_unreadable(monkeypatch) -> None:
    page = [{"filename": f"docs/f{i}.md"} for i in range(100)]
    pull = {"body": "Closes #1504", "changed_files": 3001}
    monkeypatch.setattr(fc, "gh", lambda path: pull if path.endswith("/1903") else page)
    with pytest.raises(fc.Unreadable, match="changes 3001 files; 3000 were listed"):
        fc.read_pr(1903)


def test_a_fence_that_cannot_be_read_fails_closed() -> None:
    with pytest.raises(fc.Unreadable, match="no Fence heading"):
        fc.fence_of("<!-- tether-sprint-charter -->\n\nIssues: #1\n")
    with pytest.raises(fc.Unreadable, match="lists no glob"):
        fc.fence_of("### Fence\n\nthe GUI, roughly\n\n### Budget\n")


def test_a_trailing_slash_means_everything_under_it() -> None:
    assert fc.fence_of("## Fence\n- `./docs/agents/`\n") == ["docs/agents/**"]


def _run(monkeypatch, charters, pr=None, argv=()) -> int:
    monkeypatch.setattr(fc, "read_charters", lambda: charters)
    monkeypatch.setattr(fc, "read_pr", lambda n: pr)
    return fc.main(list(argv))


def test_exit_codes(monkeypatch, capsys) -> None:
    assert _run(monkeypatch, [GUI, IMPORT]) == 0
    assert _run(monkeypatch, [GUI, charter(1802, ["src/**"], "#1700")]) == 1
    assert "overlap   #1800 and #1802" in capsys.readouterr().out
    not_charter = {"number": 7, "closes": {1}, "files": ["src/tether/gui/shell.py"]}
    assert _run(monkeypatch, [GUI, IMPORT], not_charter, ["--pr", "7"]) == 0

    def unreadable():
        raise fc.Unreadable("charter #1803: no Fence heading")

    monkeypatch.setattr(fc, "read_charters", unreadable)
    assert fc.main([]) == 2
    assert "unreadable: charter #1803: no Fence heading" in capsys.readouterr().out


def test_the_charter_template_parses_and_carries_the_marker() -> None:
    text = (_REPO / "docs" / "agents" / "projects" / "charter-template.md").read_text("utf-8")
    body = re.search(r"```markdown\n(.*?)```", text, re.S)
    assert body, "the template keeps the charter body in one fenced markdown block"
    assert fc.CHARTER_LINE.search(body.group(1)), "the body carries the charter marker line"
    assert fc.fence_of(body.group(1)), "the template's Fence section parses"


def test_the_workflow_runs_the_check_read_only() -> None:
    path = _REPO / ".github" / "workflows" / "fence-check.yml"
    workflow = yaml.safe_load(path.read_text(encoding="utf-8"))
    on = workflow.get("on", workflow.get(True))
    assert {"pull_request", "issues"} <= set(on)
    (job,) = workflow["jobs"].values()
    assert set(job["permissions"].values()) == {"read"}
    assert any(".agents/bin/fence_check.py" in (s.get("run") or "") for s in job["steps"])
