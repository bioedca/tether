# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""The standing rule files follow ADR-0163, and its conditional page is reachable.

ADR-0163 superseded ADR-0057's "there is no coordinator agent": sprint projects run with a
coordinator, and the maintainer decides on the Decision Desk. #1676 asks that no standing rule file
keep the old sentence as a rule. This module binds that, and two structural facts the new rules
rest on: `AGENTS.md` lists `docs/agents/sprints.md` among its conditional pages, and the PR
template asks once for the merge authority a merge uses.

The same holds for the cap of two worker threads, which an amendment to ADR-0163 lifted (#1735):
no rule file states it, and `docs/agents/sprints.md` says when an issue waits instead.

A sprint places its own follow-up issues before it ends (#1737): `docs/agents/sprints.md` keeps a
section that says where they go, and the charter template keeps the exit criterion that asks for it.

Superseded ADRs stay as written, so `docs/adr/` is not scanned. Tools under `.agents/bin/` describe
how the claim works ("no election, no coordinator") rather than state a rule, and are not scanned
either. Only labels, links and one retired phrase are asserted; the wording of the rules is free to
change, as `tests/test_pr_template_contract.py` explains for the template.

Stdlib only, so it runs on the base 3-OS ``test`` matrix.
"""

from __future__ import annotations

import re
from pathlib import Path

_REPO = Path(__file__).resolve().parents[1]

#: The standing rule files #1676 names (its last acceptance criteria), as Markdown pages.
RULE_FILES = sorted(
    {
        _REPO / "AGENTS.md",
        _REPO / "CLAUDE.md",
        _REPO / "CONTRIBUTING.md",
        _REPO / "docs" / "PRD.md",
        _REPO / ".github" / "pull_request_template.md",
        *(_REPO / "docs" / "agents").rglob("*.md"),
        *(_REPO / ".agents").rglob("*.md"),
        *(_REPO / ".claude").rglob("*.md"),
        *(_REPO / "docs" / "agents").rglob("*.txt"),
        *(_REPO / ".agents").rglob("*.yaml"),
    }
)

#: The rule files that state the `bioedca` rule themselves (#1682's sweep). The rest point to these.
STATES_THE_BIOEDCA_RULE = (
    "AGENTS.md",
    "CONTRIBUTING.md",
    "docs/PRD.md",
    "docs/agents/projects/README.md",
    "docs/agents/projects/instructions.txt",
)
_BIOEDCA_RULE = re.compile(
    r"every\s+push,\s+merge,\s+comment\s+and\s+approval\s+on\s+the\s+repository\s+goes\s+"
    r"through\s+`?bioedca`?|everything\s+on\s+github\s+goes\s+through\s+bioedca",
    re.IGNORECASE,
)
#: What the rule replaced: a separate agent account (#1673's `bioedcam`), and auto-merge armed by
#: an agent rather than a merge-queue join under the maintainer's authority.
_OTHER_ACTOR = re.compile(r"\bbioedcam\b|\barm(?:s|ed|ing)?\s+auto-?merge", re.IGNORECASE)

#: The retired rule, in the spellings it was written in. Whitespace, including a line break, may
#: fall anywhere between the words.
_RETIRED = (
    re.compile(r"there\s+is\s+no\s+coordinator\s+agent", re.IGNORECASE),
    re.compile(r"github\s+is\s+the\s+coordinator", re.IGNORECASE),
    re.compile(r"there\s+is\s+no\s+coordinator\s+to\s+ask", re.IGNORECASE),
)

#: The cap of two worker threads, which ADR-0163's amendment of 2026-12-06 lifted (#1735), in the
#: spellings the rule files and the sprint kit gave it.
_THREAD_CAP = (
    re.compile(r"(?:at\s+most|up\s+to)\s+(?:two|2)\s+(?:worker\s+)?threads", re.IGNORECASE),
    re.compile(r"worker\s+threads:\s*<1\s+or\s+2>", re.IGNORECASE),
)


def test_the_rule_file_set_is_not_empty() -> None:
    names = {p.relative_to(_REPO).as_posix() for p in RULE_FILES}
    for expected in ("AGENTS.md", "CLAUDE.md", "docs/agents/sprints.md"):
        assert expected in names, f"{expected} fell out of the scanned set"


def test_no_rule_file_keeps_the_retired_no_coordinator_rule() -> None:
    found = [
        f"{path.relative_to(_REPO).as_posix()}: {match.group(0)!r}"
        for path in RULE_FILES
        for pattern in _RETIRED
        for match in pattern.finditer(path.read_text(encoding="utf-8"))
    ]
    assert not found, (
        "ADR-0163 superseded ADR-0057's 'there is no coordinator agent'; these rule files still "
        f"state it: {found}"
    )


def test_no_rule_file_keeps_the_cap_of_two_worker_threads() -> None:
    found = [
        f"{path.relative_to(_REPO).as_posix()}: {match.group(0)!r}"
        for path in RULE_FILES
        for pattern in _THREAD_CAP
        for match in pattern.finditer(path.read_text(encoding="utf-8"))
    ]
    assert not found, (
        "ADR-0163's amendment of 2026-12-06 lifted the cap of two worker threads; these rule "
        f"files still state it: {found}"
    )


def test_the_sprint_page_says_when_an_issue_waits_for_a_running_thread() -> None:
    text = (_REPO / "docs" / "agents" / "sprints.md").read_text(encoding="utf-8")
    assert re.search(r"conflicts\s+with\s+a\s+running\s+thread:", text), (
        "docs/agents/sprints.md no longer defines a conflict between threads, the one reason an "
        "issue waits"
    )


def test_the_sprint_page_keeps_its_section_on_follow_ups() -> None:
    """`docs/agents/sprints.md` says where a sprint's follow-up issues go before it ends (#1737)."""
    text = (_REPO / "docs" / "agents" / "sprints.md").read_text(encoding="utf-8")
    section = re.search(r"^## Follow-ups\n(.*?)(?=^## |\Z)", text, re.MULTILINE | re.DOTALL)
    assert section, "docs/agents/sprints.md has no `## Follow-ups` section"
    assert "(projects/sprint-map.md)" in section.group(1), (
        "the Follow-ups section of docs/agents/sprints.md no longer links the sprint map, where "
        "a follow-up issue gets its place"
    )


def test_the_charter_template_keeps_the_exit_criterion_on_follow_ups() -> None:
    """The charter template asks, as an exit criterion, that each follow-up has a place (#1737)."""
    text = (_REPO / "docs" / "agents" / "projects" / "charter-template.md").read_text(
        encoding="utf-8"
    )
    section = re.search(r"^### Exit criteria\n(.*?)(?=^### |\Z)", text, re.MULTILINE | re.DOTALL)
    assert section, "the charter template has no `### Exit criteria` section"
    criteria = [line for line in section.group(1).splitlines() if line.startswith("- ")]
    assert any(
        re.search(r"follow-up", line, re.IGNORECASE) and re.search(r"sprint\s+map", line)
        for line in criteria
    ), "no exit criterion of the charter template asks for a place for each follow-up issue"


def test_agents_md_lists_the_sprint_page_with_its_other_conditional_pages() -> None:
    text = (_REPO / "AGENTS.md").read_text(encoding="utf-8")
    preamble = text.split("\n## ", 1)[0]
    for page in ("docs/agents/adr.md", "docs/agents/hpc.md", "docs/agents/sprints.md"):
        assert f"]({page})" in preamble, f"AGENTS.md's preamble no longer links {page}"
        assert (_REPO / page).is_file(), f"{page} is linked but missing"


def test_the_pr_template_asks_once_for_the_merge_authority() -> None:
    template = (_REPO / ".github" / "pull_request_template.md").read_text(encoding="utf-8")
    bullets = re.findall(r"^- Merge authority:", template, flags=re.MULTILINE)
    assert len(bullets) == 1, f"expected one '- Merge authority:' field, found {len(bullets)}"


def test_the_rule_files_that_state_the_bioedca_rule_still_state_it() -> None:
    for name in STATES_THE_BIOEDCA_RULE:
        text = (_REPO / name).read_text(encoding="utf-8")
        assert _BIOEDCA_RULE.search(text), f"{name} no longer states the bioedca rule"


def test_no_rule_file_asks_another_account_or_an_armed_auto_merge_to_act() -> None:
    found = [
        f"{path.relative_to(_REPO).as_posix()}: {match.group(0)!r}"
        for path in RULE_FILES
        for match in _OTHER_ACTOR.finditer(path.read_text(encoding="utf-8"))
    ]
    assert not found, f"these rule files ask someone other than bioedca to act: {found}"
