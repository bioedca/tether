# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""The release page gives the commands of the versioned docs deploy that ``docs.yml`` runs (#1548).

``docs/release.md`` tells a maintainer what a manual run of ``docs.yml`` does, so that nobody
dispatches an older branch by mistake. When the site moved to Zensical (#1547, ADR-0161) the
deploy gained a step before ``mike deploy``. These tests keep the page equal to the workflow:

* the fenced block in "Manual fallback" holds the commands of the workflow, in its order;
* the section names the ``mike`` fork that ``requirements-docs.txt`` pins, not the original.

Stdlib plus PyYAML; it reads the files as text.
"""

from __future__ import annotations

import re
from pathlib import Path

import yaml

_REPO = Path(__file__).resolve().parents[1]
RELEASE = _REPO / "docs" / "release.md"
DOCS_WORKFLOW = _REPO / ".github" / "workflows" / "docs.yml"
REQUIREMENTS = _REPO / "requirements-docs.txt"


def _section(heading: str) -> str:
    text = RELEASE.read_text(encoding="utf-8")
    level = heading.split(" ", 1)[0]
    start = text.index(f"\n{heading}\n")
    end = re.search(rf"\n#{{1,{len(level)}}} ", text[start + 1 :])
    return text[start : start + 1 + end.start()] if end else text[start:]


def _workflow_commands() -> list[str]:
    """The commands of the two deploy steps, with the label input written as ``<label>``."""
    workflow = yaml.safe_load(DOCS_WORKFLOW.read_text(encoding="utf-8"))
    steps = workflow["jobs"]["deploy"]["steps"]
    names = ("Prepare the docs build", "Publish versioned docs")
    runs = [s["run"] for s in steps if str(s.get("name", "")).startswith(names)]
    assert len(runs) == 2, f"expected the two deploy steps of docs.yml, found {len(runs)}"
    lines = [line.strip() for run in runs for line in run.splitlines()]
    commands = [line for line in lines if line and line != "set -euo pipefail"]
    return [c.replace('"$VERSION_LABEL"', "<label>") for c in commands]


def test_the_manual_fallback_gives_the_commands_of_docs_yml() -> None:
    section = _section("### Manual fallback")
    blocks = re.findall(r"```bash\n(.*?)```", section, flags=re.DOTALL)
    page = [block.splitlines() for block in blocks if "mike deploy" in block]
    assert len(page) == 1, "the section must give the deploy commands in one bash block"
    assert page[0] == _workflow_commands()


def test_the_section_names_the_mike_fork_that_the_site_pins() -> None:
    lines = REQUIREMENTS.read_text(encoding="utf-8").splitlines()
    (pin,) = [line for line in lines if line.startswith("mike @")]
    repo = re.search(r"github\.com/([\w-]+/mike)\.git", pin)
    assert repo is not None
    section = _section("## Publish the documentation")
    assert f"https://github.com/{repo.group(1)}" in section
    assert "jimporter/mike" not in section
    assert "mkdocs build" not in section and "injects its own" not in section
