# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""Tests for the time budget of the ``test`` legs (#1915): ``scripts/check_test_times.py`` and
``tests/time_budget.toml``.

The first half drives the script on small reports: a session over its minutes and a test over its
ceiling fail, each by name. The second half holds the committed file and the CI step.
``test_no_budget_goes_up_without_a_new_reason`` compares the file with the copy on ``main``.
"""

from __future__ import annotations

import ast
import importlib.util
import os
import subprocess
import sys
from pathlib import Path

import pytest
import yaml  # provided by the base conda-lock (a mkdocs dependency)

REPO = Path(__file__).resolve().parents[1]
SCRIPT = REPO / "scripts" / "check_test_times.py"
BUDGET_PATH = "tests/time_budget.toml"
#: The CI Linux leg sets this to the ``main`` it fetches for the ratchet of the coverage floors.
BASE_ENV = "TETHER_COVERAGE_BASE_REF"


def _load(name: str):
    spec = importlib.util.spec_from_file_location(name, REPO / "scripts" / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


ct = _load("check_test_times")

SLOW = "tests/test_a.py::test_slow[a-1]"
BUDGET = f"""
[jobs."leg"]
max_minutes = 10
runs = 12
fastest = 4
slowest = 8
why = "the leg"

[jobs."other"]
max_minutes = 20
runs = 12
fastest = 4
slowest = 8
why = "the other leg"

[test_ceiling]
max_seconds = 30
runs = 24
fastest = 5
slowest = 15
why = "twice the slowest"

[[test]]
test = "{SLOW}"
jobs = ["leg"]
max_seconds = 60
why = "it needs it"
"""


def _run(
    tmp_path: Path, capsys, cases: str, minutes: float = 5, job: str = "leg", budget: str = BUDGET
) -> tuple[int, str]:
    report, file = tmp_path / "junit.xml", tmp_path / "budget.toml"
    suite = f'<testsuite name="pytest" time="{minutes * 60}">{cases}</testsuite>'
    report.write_text(f"<testsuites>{suite}</testsuites>", encoding="utf-8")
    file.write_text(budget, encoding="utf-8")
    code = ct.main(["--job", job, "--report", str(report), "--budget", str(file)])
    return code, capsys.readouterr().out


def _case(name: str, seconds: float, inner: str = "") -> str:
    return f'<testcase classname="tests.test_a" name="{name}" time="{seconds}">{inner}</testcase>'


IN_BUDGET = _case("test_slow[a-1]", 60) + _case("test_b", 30)


@pytest.fixture(autouse=True)
def _plain_output(monkeypatch) -> None:
    monkeypatch.delenv("GITHUB_ACTIONS", raising=False)


def test_a_run_at_its_limits_passes_with_no_notice(tmp_path: Path, capsys) -> None:
    code, out = _run(tmp_path, capsys, IN_BUDGET, minutes=10)
    assert code == 0
    assert out == (
        f"time budget of leg: 10.0 min of 10; the slowest of 2 tests took 60.0 s ({SLOW})\n"
    )


def test_a_leg_over_its_budget_fails(tmp_path: Path, capsys) -> None:
    code, out = _run(tmp_path, capsys, IN_BUDGET, minutes=10.1)
    assert code == 1
    assert "error: the tests of leg took 10.1 min; the budget allows 10 min." in out


def test_each_test_over_its_ceiling_is_named(tmp_path: Path, capsys) -> None:
    cases = _case("test_slow[a-1]", 60.2) + _case("test_b", 30.3) + _case("test_c", 29.9)
    code, out = _run(tmp_path, capsys, cases)
    assert code == 1
    errors = [line for line in out.splitlines() if line.startswith("error: ")]
    assert len(errors) == 2
    assert errors[0].startswith(f"error: {SLOW} took 60.2 s; its ceiling is 60 s.")
    assert errors[1].startswith("error: tests/test_a.py::test_b took 30.3 s; its ceiling is 30 s.")


def test_an_entry_holds_only_on_its_jobs(tmp_path: Path, capsys) -> None:
    code, out = _run(tmp_path, capsys, _case("test_slow[a-1]", 40), job="other")
    assert code == 1
    assert f"{SLOW} took 40.0 s; its ceiling is 30 s." in out


def test_a_failure_and_its_teardown_error_count_together(tmp_path: Path, capsys) -> None:
    cases = _case("test_b", 20, "<failure/>") + _case("test_b", 11, "<error/>")
    code, out = _run(tmp_path, capsys, cases)
    assert code == 1
    assert "tests/test_a.py::test_b took 31.0 s" in out


def test_a_faster_run_than_any_measured_prints_a_notice(tmp_path: Path, capsys) -> None:
    code, out = _run(tmp_path, capsys, _case("test_b", 4.9), minutes=3.9)
    assert code == 0
    notices = [line for line in out.splitlines() if line.startswith("notice: ")]
    assert len(notices) == 3
    assert "took 3.9 min" in notices[0] and "can probably be lowered" in notices[0]
    assert "the slowest test with no [[test]] entry took 4.9 s" in notices[1]
    assert f"{SLOW} has a [[test]] entry for leg and is not in its report" in notices[2]


def test_a_test_with_an_entry_does_not_hide_the_notice_of_the_ceiling(
    tmp_path: Path, capsys
) -> None:
    cases = _case("test_slow[a-1]", 40) + _case("test_b", 4.9)
    code, out = _run(tmp_path, capsys, cases)
    assert code == 0
    assert "notice: the slowest test with no [[test]] entry took 4.9 s" in out


def test_a_time_just_over_its_limit_does_not_read_as_the_limit(tmp_path: Path, capsys) -> None:
    code, out = _run(tmp_path, capsys, _case("test_b", 30.001), minutes=10.004)
    assert code == 1
    assert "took 10.1 min; the budget allows 10 min." in out
    assert "test_b took 30.1 s; its ceiling is 30 s." in out


def test_in_ci_an_error_is_one_annotation_line(tmp_path: Path, capsys, monkeypatch) -> None:
    monkeypatch.setenv("GITHUB_ACTIONS", "true")
    _, out = _run(tmp_path, capsys, _case("test_b[50%]", 31))
    assert "::error title=time budget::tests/test_a.py::test_b[50%25] took 31.0 s" in out


@pytest.mark.parametrize(
    ("old", "new", "message"),
    [
        ('why = "it needs it"', 'why = " "', "[[test]] entry 1: `why` must be"),
        ('jobs = ["leg"]', 'jobs = ["lge"]', "must list names of [jobs] tables"),
        ("max_seconds = 60", "max_seconds = 30", "[test_ceiling] allows 30 s: remove it"),
        ("max_minutes = 10", "max_minutes = true", "`max_minutes` must be a number above 0"),
        ("max_minutes = 10", "max_minutes = nan", "`max_minutes` must be a number above 0"),
        ("max_minutes = 10", "max_minutes = 7", "must not go down"),
        ("runs = 12", "", "`runs` must be a number above 0"),
        ("[test_ceiling]", "[test_celling]", "has no [test_ceiling] table"),
        (SLOW, "tests/test_a.py", "must be the node id of one test"),
        ("[[test]]", "[[test]", "not valid TOML"),
    ],
)
def test_a_budget_with_an_error_gives_no_verdict(
    tmp_path: Path, capsys, old: str, new: str, message: str
) -> None:
    assert old in BUDGET
    code, out = _run(tmp_path, capsys, IN_BUDGET, budget=BUDGET.replace(old, new, 1))
    assert code == 2
    assert message in out


def test_a_second_entry_for_a_test_gives_no_verdict(tmp_path: Path, capsys) -> None:
    entry = BUDGET[BUDGET.index("[[test]]") :]
    code, out = _run(tmp_path, capsys, IN_BUDGET, budget=BUDGET + entry)
    assert code == 2
    assert "has a second entry for leg" in out


def test_a_report_that_cannot_be_read_gives_no_verdict(tmp_path: Path, capsys) -> None:
    file = tmp_path / "budget.toml"
    file.write_text(BUDGET, encoding="utf-8")
    report = tmp_path / "junit.xml"
    argv = ["--job", "leg", "--report", str(report), "--budget", str(file)]
    assert ct.main(argv) == 2
    assert "did the pytest step run?" in capsys.readouterr().out
    for text, message in (
        ("<testsuites>", "not a JUnit XML report"),
        ("<testsuites/>", "holds no test session"),
        ('<testsuite name="pytest"/>', "has no time in seconds"),
        ('<testsuite time="1"><testcase name="tests.test_a"/></testsuite>', "has no time"),
    ):
        report.write_text(text, encoding="utf-8")
        assert ct.main(argv) == 2
        assert message in capsys.readouterr().out
    code, out = _run(tmp_path, capsys, IN_BUDGET, job="lge")
    assert code == 2
    assert 'no [jobs."lge"] table' in out


@pytest.mark.parametrize(
    ("edits", "expected"),
    [
        ([], []),
        ([("max_minutes = 10", "max_minutes = 9")], []),
        (
            [("max_minutes = 10", "max_minutes = 11")],
            ['[jobs."leg"] went up from 10 to 11 with no new `why`'],
        ),
        ([("max_minutes = 10", "max_minutes = 11"), ('"the leg"', '"#1: more tests"')], []),
        # The reason of another budget is not a new one, nor is the old one with a space more.
        (
            [("max_minutes = 10", "max_minutes = 11"), ('"the leg"', '"the  other leg"')],
            ['[jobs."leg"] went up from 10 to 11 with no new `why`'],
        ),
        (
            [("max_seconds = 30", "max_seconds = 31")],
            ["[test_ceiling] went up from 30 to 31 with no new `why`"],
        ),
        (
            [("max_seconds = 60", "max_seconds = 61")],
            [f"{SLOW} on leg went up from 60 to 61 with no new `why`"],
        ),
        # An entry that is new for a job goes up from [test_ceiling].
        (
            [('jobs = ["leg"]', 'jobs = ["leg", "other"]')],
            [f"{SLOW} on other went up from 30 to 60 with no new `why`"],
        ),
        ([('jobs = ["leg"]', 'jobs = ["other"]'), ('"it needs it"', '"#1: it moved"')], []),
    ],
)
def test_a_raise_needs_a_reason_that_main_does_not_have(edits, expected) -> None:
    head = BUDGET
    for old, new in edits:
        assert old in head
        head = head.replace(old, new, 1)
    assert ct.raised(ct.parse_budget(BUDGET), ct.parse_budget(head)) == expected


def _git(*args: str) -> subprocess.CompletedProcess:
    command = ["git", "-C", str(REPO), *args]
    return subprocess.run(command, capture_output=True, text=True, encoding="utf-8")


def test_no_budget_goes_up_without_a_new_reason() -> None:
    """The ratchet against ``main``. The Linux leg fetches ``main`` and names it in BASE_ENV.

    The other two legs have no ``main``. This test then passes and does not skip, because a skip
    would raise their ``max_skipped``; a missing ``main`` fails it where BASE_ENV is set.
    """
    ref = os.environ.get(BASE_ENV) or "origin/main"
    if _git("rev-parse", "--verify", "--quiet", f"{ref}^{{commit}}").returncode != 0:
        assert not os.environ.get(BASE_ENV), f"{BASE_ENV}={ref} names no commit"
        return
    shown = _git("show", f"{ref}:{BUDGET_PATH}")
    if shown.returncode != 0:
        there = _git("cat-file", "-e", f"{ref}:{BUDGET_PATH}").returncode == 0
        assert not there, f"could not read {BUDGET_PATH} at {ref}: {shown.stderr}"
        return  # main has no budget yet: the pull request that adds it raises none
    head = ct.load_budget(REPO / BUDGET_PATH)
    assert ct.raised(ct.parse_budget(shown.stdout), head) == []


def test_the_committed_budget_holds_the_three_legs_and_ten_runs_of_each() -> None:
    import tomllib

    text = (REPO / BUDGET_PATH).read_text(encoding="utf-8")
    budget = ct.parse_budget(text)
    job = yaml.safe_load((REPO / ".github/workflows/ci.yml").read_text(encoding="utf-8"))
    legs = {f"test ({os_})" for os_ in job["jobs"]["test"]["strategy"]["matrix"]["os"]}
    assert set(budget.jobs) == legs and len(legs) == 3
    data = tomllib.loads(text)
    assert all(table["runs"] >= 10 for table in (*data["jobs"].values(), data["test_ceiling"]))
    for test, _ in budget.tests:
        module, name = test.split("::", 1)
        source = (REPO / module).read_text(encoding="utf-8")
        assert f"def {name.split('::')[-1].split('[')[0]}(" in source, f"no such test: {test}"


def test_each_leg_compares_its_times_after_a_passed_or_failed_run() -> None:
    job = yaml.safe_load((REPO / ".github/workflows/ci.yml").read_text(encoding="utf-8"))
    steps = job["jobs"]["test"]["steps"]
    names = [step.get("name") for step in steps]
    step = steps[names.index("Compare the test times with the committed budget")]
    assert names.index(step["name"]) > names.index("Run tests")
    ran = "steps.pytest.outcome == 'success' || steps.pytest.outcome == 'failure'"
    assert step == {
        "name": step["name"],
        "if": f"${{{{ !cancelled() && ({ran}) }}}}",
        "env": {"TIME_BUDGET_JOB": "test (${{ matrix.os }})"},
        "run": 'python scripts/check_test_times.py --job "$TIME_BUDGET_JOB" '
        '--report "$RUNNER_TEMP/pytest-junit.xml"',
    }  # nothing else: no `continue-on-error`, no other shell


@pytest.mark.parametrize(
    ("classname", "name"),
    [
        ("tests.test_a", "test_b[x.y]"),
        ("tests.sub.test_a.TestC", "test_b"),
        ("", "tests.test_a"),
        ("odd", "test_b"),
    ],
)
def test_node_ids_agree_with_the_skip_budget(classname: str, name: str) -> None:
    assert ct.node_id(classname, name) == _load("check_skips").node_id(classname, name)


def test_the_script_imports_the_standard_library_only() -> None:
    tree = ast.parse(SCRIPT.read_text(encoding="utf-8"))
    names = {
        a.name.split(".")[0] for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names
    }
    names |= {n.module.split(".")[0] for n in ast.walk(tree) if isinstance(n, ast.ImportFrom)}
    assert names <= set(sys.stdlib_module_names) | {"__future__"}, names
