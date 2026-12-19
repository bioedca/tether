# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""The contract of ``tests/os_scope.toml``, the modules the Linux leg alone runs (#1905).

Each listed module must hold its rule (``scripts/os_scope.py``, ADR-0172): a ``text-only``
module imports nothing from ``tether`` and starts no process, and a ``linux-runner`` module tests
a script that only a Linux runner starts. The committed list is checked as it stands, and each
way a module can break its rule is shown to fail on a small repository written here.
"""

from __future__ import annotations

import importlib.util
import re
import sys
from pathlib import Path

import pytest
import yaml

REPO = Path(__file__).resolve().parents[1]
SCRIPT = REPO / "scripts" / "os_scope.py"

_spec = importlib.util.spec_from_file_location("_os_scope_under_test", SCRIPT)
assert _spec is not None and _spec.loader is not None
os_scope = importlib.util.module_from_spec(_spec)
sys.modules[_spec.name] = os_scope  # a dataclass looks its module up here
_spec.loader.exec_module(os_scope)


def test_each_listed_module_exists_and_holds_its_rule() -> None:
    entries = os_scope.load()
    assert entries, "the list is empty, so the scope step would deselect nothing"
    problems = [f"{e.path} ({e.rule}): {p}" for e in entries for p in os_scope.check(e)]
    assert not problems, "\n".join(problems)


def test_the_options_deselect_exactly_the_listed_modules(tmp_path: Path) -> None:
    entries = os_scope.load()
    output = tmp_path / "github_output"
    assert os_scope.main(["--github-output", str(output)]) == 0
    (line,) = output.read_text(encoding="utf-8").splitlines()
    argv = line.removeprefix("options=").split()
    assert argv[::2] == ["--deselect"] * len(entries)
    assert argv[1::2] == [f"{entry.path}::" for entry in entries]


def test_no_workflow_deselects_or_ignores_a_module_by_itself() -> None:
    """Only the list deselects a module (tests/test_marker_contract.py pins how ci.yml reads it)."""
    found = []
    for path in sorted((REPO / ".github").rglob("*.y*ml")):
        for line in path.read_text(encoding="utf-8").splitlines():
            if "pytest" in line and re.search(r"--(?:deselect|ignore|ignore-glob)\b", line):
                found.append(f"{path.relative_to(REPO).as_posix()}: {line.strip()}")
    assert not found, found


def _repo(tmp_path: Path, module: str, **files: str) -> Path:
    """A small repository: ``tests/test_x.py`` holding *module*, and *files* by relative path."""
    for name, text in {"tests/test_x.py": module, **files}.items():
        (tmp_path / name).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / name).write_text(text, encoding="utf-8")
    return tmp_path


@pytest.mark.parametrize(
    "module",
    [
        "import tether\n",
        "from tether.cli import build_parser\n",
        "def test_a():\n    from tether import gui\n",
        "import subprocess\n",
        "from multiprocessing import Pool\n",
        "import os\n\ndef test_a():\n    os.system('ls')\n",
        "from os import popen\n",
        "import socket\n",
        "from urllib.request import urlopen\n",
        "import importlib.util\nspec = importlib.util.spec_from_file_location('a', 'b.py')\n",
        "import importlib\nmodule = importlib.import_module('tether.cli')\n",
        "import importlib\nmodule = importlib.import_module(name)\n",
        "import pytest\nmarkdown = pytest.importorskip(name)\n",
        "exec(open('scripts/a.py').read())\n",
        "from importlib import import_module as load\nmodule = load('tether.cli')\n",
        "import os as system_calls\n\ndef test_a():\n    system_calls.system('ls')\n",
        "from os import system as run\n",
        "from importlib.util import spec_from_file_location as find\nspec = find('a', 'b')\n",
        "from _helper import ROOT\n",
        "from tests._helper import ROOT\n",
    ],
)
def test_a_text_only_module_that_runs_code_fails(tmp_path: Path, module: str) -> None:
    root = _repo(tmp_path, module, **{"tests/_helper.py": "import tether\nROOT = 1\n"})
    assert os_scope.text_only_problems(root / "tests" / "test_x.py", root)


def test_a_text_only_module_that_reads_text_passes(tmp_path: Path) -> None:
    module = (
        "import ast, re\nfrom pathlib import Path\nimport yaml\nfrom _helper import ROOT\n"
        "import pytest\nmarkdown = pytest.importorskip('markdown')\n"
    )
    root = _repo(tmp_path, module, **{"tests/_helper.py": "from pathlib import Path\nROOT = 1\n"})
    assert os_scope.text_only_problems(root / "tests" / "test_x.py", root) == []


_LINUX_JOB = (
    "jobs:\n  a:\n    runs-on: ubuntu-latest\n    steps:\n      - run: python scripts/s.py\n"
)


@pytest.mark.parametrize(
    "change",
    [
        {".github/workflows/w.yml": _LINUX_JOB.replace("ubuntu-latest", "macos-latest")},
        {".github/workflows/w.yml": _LINUX_JOB.replace("ubuntu-latest", "${{ matrix.os }}")},
        {".github/workflows/w.yml": _LINUX_JOB.replace("scripts/s.py", "scripts/t.py")},
        {".github/actions/a/action.yml": "runs:\n  steps:\n    - run: python scripts/s.py\n"},
        {"docs/a.md": "Run `python3 scripts/s.py --check` before you push.\n"},
        {"AGENTS.md": "Run `<py> scripts/s.py`.\n"},
        {"scripts/s.py": "from tether import cli\n"},
        {"scripts/s.py": "import t\n", "scripts/t.py": "import tether.cli\n"},
        {"tests/test_x.py": "SCRIPT = 'scripts/other.py'\n"},
        {"tests/test_x.py": "import tether\nSCRIPT = 's.py'\n"},
    ],
)
def test_a_linux_runner_module_whose_script_runs_elsewhere_fails(
    tmp_path: Path, change: dict[str, str]
) -> None:
    files = {".github/workflows/w.yml": _LINUX_JOB, "scripts/s.py": "import subprocess\n"}
    root = _repo(tmp_path, "import subprocess\nSCRIPT = 's.py'\n", **{**files, **change})
    assert os_scope.linux_runner_problems(root / "tests/test_x.py", root / "scripts/s.py", root)


def test_a_linux_runner_module_whose_script_runs_on_linux_only_passes(tmp_path: Path) -> None:
    files = {".github/workflows/w.yml": _LINUX_JOB, "scripts/s.py": "import subprocess\n"}
    root = _repo(tmp_path, "import subprocess\nSCRIPT = 's.py'\n", **files)
    assert yaml.safe_load(_LINUX_JOB)["jobs"]["a"]["runs-on"] == os_scope.LINUX_RUNNER
    assert (
        os_scope.linux_runner_problems(root / "tests/test_x.py", root / "scripts/s.py", root) == []
    )


_ENTRY = '[[module]]\npath = "tests/test_b.py"\nrule = "text-only"\nreason = "Reads text."\n'


@pytest.mark.parametrize(
    "text",
    [
        _ENTRY.replace("text-only", "fast"),
        _ENTRY.replace("tests/test_b.py", "tests/gui/test_b.py"),
        _ENTRY.replace('reason = "Reads text."\n', ""),
        _ENTRY.replace("text-only", "linux-runner"),
        _ENTRY + 'script = "scripts/s.py"\n',
        _ENTRY + _ENTRY,
        _ENTRY + _ENTRY.replace("test_b", "test_a"),
        _ENTRY + "[extra]\n",
        "[[module]\n",
    ],
)
def test_a_malformed_list_is_refused(tmp_path: Path, text: str) -> None:
    path = tmp_path / "os_scope.toml"
    path.write_text(text, encoding="utf-8")
    with pytest.raises(os_scope.ScopeError):
        os_scope.load(path)
    assert os_scope.main(["--list", str(path), "--check"]) == 2


def test_check_reports_a_module_that_breaks_its_rule(tmp_path: Path, capsys) -> None:
    path = tmp_path / "os_scope.toml"
    path.write_text(_ENTRY.replace("test_b.py", "test_os_scope.py"), encoding="utf-8")
    assert os_scope.main(["--list", str(path), "--check"]) == 1
    assert "calls spec_from_file_location" in capsys.readouterr().out
