# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""Compare the test times of one CI job with the committed budget (#1915).

From November to 2026-12-12 a ``test`` leg grew from 8 to 70 minutes and no pull request showed it.
Each leg writes a JUnit report (``--junitxml``), and this script compares that report with
``tests/time_budget.toml``. The job fails when

* the pytest session took more than the job's ``max_minutes``;
* a test took more than ``max_seconds`` of ``[test_ceiling]``, or of its own ``[[test]]`` entry
  for the job. The message names each such test.

A test's time is its setup, call and teardown together. A run below the ``fastest`` that the
budget was measured on prints a notice: the budget can probably be lowered. :func:`raised` gives
the budgets that are higher than in an earlier copy of the file without a new reason;
``tests/test_time_budget.py`` runs it against ``main``.

Exit status: ``0`` in budget, ``1`` over budget, ``2`` the report or the budget cannot be read
(absent, not XML or TOML, no session time, a job the budget does not name). This module imports
the standard library only.
"""

from __future__ import annotations

import argparse
import math
import os
import sys
import tomllib
import xml.etree.ElementTree as ET
from collections import defaultdict
from dataclasses import dataclass
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
DEFAULT_BUDGET = REPO / "tests" / "time_budget.toml"


class BudgetError(Exception):
    """The report or the budget cannot be read; the check cannot give a verdict."""


@dataclass(frozen=True)
class Limit:
    """The most minutes or seconds, the reason, and the fastest measured value if there is one."""

    most: float
    why: str
    fastest: float = 0.0


@dataclass(frozen=True)
class Budget:
    jobs: dict[str, Limit]
    ceiling: Limit
    #: The ``[[test]]`` entries, by test id and job.
    tests: dict[tuple[str, str], Limit]


@dataclass(frozen=True)
class Report:
    minutes: float
    tests: dict[str, float]


def _is_module(part: str) -> bool:
    return part.startswith("test_") or part.endswith("_test")


def node_id(classname: str, name: str) -> str:
    """The pytest node id of one JUnit ``testcase``: the rule of ``check_skips.node_id``."""
    if not classname:
        return name.replace(".", "/") + ".py"
    parts = classname.split(".")
    modules = [i for i, part in enumerate(parts) if _is_module(part)]
    if not modules:
        return f"{classname}::{name}"
    cut = modules[-1] + 1
    return "::".join(["/".join(parts[:cut]) + ".py", *parts[cut:], name])


def _seconds(element: ET.Element, path: Path) -> float:
    try:
        seconds = float(element.get("time", ""))
    except ValueError:
        seconds = math.nan
    if not math.isfinite(seconds):
        what = element.get("name") or element.tag
        raise BudgetError(f"{path}: <{element.tag}> {what!r} has no time in seconds")
    return seconds


def read_report(path: Path) -> Report:
    """The session's minutes and each test's seconds, from one pytest JUnit report."""
    try:
        root = ET.parse(path).getroot()
    except FileNotFoundError as exc:
        raise BudgetError(f"no JUnit report at {path}: did the pytest step run?") from exc
    except ET.ParseError as exc:
        raise BudgetError(f"{path} is not a JUnit XML report: {exc}") from exc
    suites = list(root.iter("testsuite"))
    if not suites:
        raise BudgetError(f"{path} holds no test session")
    tests: dict[str, float] = defaultdict(float)
    for case in root.iter("testcase"):
        # A test that fails and then fails its teardown has two elements: both are its time.
        tests[node_id(case.get("classname", ""), case.get("name", ""))] += _seconds(case, path)
    return Report(sum(_seconds(suite, path) for suite in suites) / 60, dict(tests))


def _limit(table: object, key: str, where: str, measured: bool = True) -> Limit:
    if not isinstance(table, dict):
        raise BudgetError(f"the budget has no {where} table")
    names = [key, "fastest", "slowest", "runs"] if measured else [key]
    for name in names:
        value = table.get(name)
        number = isinstance(value, int | float) and not isinstance(value, bool)
        if not number or not math.isfinite(value) or value <= 0:
            raise BudgetError(f"{where}: `{name}` must be a number above 0")
    why = table.get("why")
    if not isinstance(why, str) or not why.strip():
        raise BudgetError(f"{where}: `why` must be a non-empty string")
    if measured and not table["fastest"] <= table["slowest"] <= table[key]:
        raise BudgetError(f"{where}: `fastest`, `slowest` and `{key}` must not go down")
    return Limit(table[key], why.strip(), table["fastest"] if measured else 0.0)


def parse_budget(text: str) -> Budget:
    """The whole budget file, validated: a job or a test with a typo would hold nothing."""
    try:
        data = tomllib.loads(text)
    except tomllib.TOMLDecodeError as exc:
        raise BudgetError(f"the time budget is not valid TOML: {exc}") from exc
    tables = data.get("jobs")
    if not isinstance(tables, dict) or not tables:
        raise BudgetError('the time budget has no [jobs."<check name>"] tables')
    jobs = {n: _limit(t, "max_minutes", f'[jobs."{n}"]') for n, t in tables.items()}
    ceiling = _limit(data.get("test_ceiling"), "max_seconds", "[test_ceiling]")
    tests: dict[tuple[str, str], Limit] = {}
    for number, entry in enumerate(data.get("test", []), start=1):
        where = f"[[test]] entry {number}"
        limit = _limit(entry, "max_seconds", where, measured=False)
        test, names = entry.get("test"), entry.get("jobs")
        if not isinstance(test, str) or "::" not in test:
            raise BudgetError(f"{where}: `test` must be the node id of one test")
        if not isinstance(names, list) or not names or any(n not in jobs for n in names):
            raise BudgetError(f"{where}: `jobs` must list names of [jobs] tables: {names}")
        if limit.most <= ceiling.most:
            raise BudgetError(f"{where}: [test_ceiling] allows {ceiling.most:g} s: remove it")
        for name in names:
            if (test, name) in tests:
                raise BudgetError(f"{where}: {test} has a second entry for {name}")
            tests[test, name] = limit
    return Budget(jobs, ceiling, tests)


def load_budget(path: Path) -> Budget:
    try:
        return parse_budget(path.read_text(encoding="utf-8"))
    except FileNotFoundError as exc:
        raise BudgetError(f"no time budget at {path}") from exc


def _over(value: float) -> str:
    """*value* rounded up to one decimal, so that a time over its limit never reads as the limit."""
    return f"{math.ceil(round(value * 10, 6)) / 10:.1f}"


def check(report: Report, budget: Budget, job: str) -> tuple[list[str], list[str]]:
    """(errors, notices) for *report* against the budget of *job*; any error fails the job."""
    if job not in budget.jobs:
        raise BudgetError(f'no [jobs."{job}"] table; known jobs: {sorted(budget.jobs)}')
    fix = "Make it faster, or raise the budget in tests/time_budget.toml and say why there"
    errors: list[str] = []
    notices: list[str] = []
    leg = budget.jobs[job]
    if report.minutes > leg.most:
        errors.append(
            f"the tests of {job} took {_over(report.minutes)} min; the budget allows "
            f"{leg.most:g} min. {fix} (CONTRIBUTING.md, Time budget)."
        )
    elif report.minutes < leg.fastest:
        notices.append(
            f"the tests of {job} took {report.minutes:.1f} min, less than any run that its "
            f"{leg.most:g} min were set from: the budget can probably be lowered."
        )
    for test, seconds in sorted(report.tests.items(), key=lambda item: (-item[1], item[0])):
        limit = budget.tests.get((test, job), budget.ceiling)
        if seconds > limit.most:
            errors.append(
                f"{test} took {_over(seconds)} s; its ceiling is {limit.most:g} s. {fix}, in a "
                "[[test]] entry (CONTRIBUTING.md, Time budget)."
            )
    # A test with an entry is not held to the ceiling, so its time says nothing about it.
    held = [seconds for test, seconds in report.tests.items() if (test, job) not in budget.tests]
    if held and max(held) < budget.ceiling.fastest:
        notices.append(
            f"the slowest test with no [[test]] entry took {max(held):.1f} s, less than in any run "
            f"that [test_ceiling] ({budget.ceiling.most:g} s) was set from: it can "
            "probably be lowered."
        )
    notices += [
        f"{test} has a [[test]] entry for {name} and is not in its report: remove the entry."
        for test, name in budget.tests
        if name == job and test not in report.tests
    ]
    return errors, notices


def raised(base: Budget, head: Budget) -> list[str]:
    """The budgets of *head* that are above *base* and whose ``why`` is not a new one."""
    limits = (*base.jobs.values(), base.ceiling, *base.tests.values())
    known = {" ".join(limit.why.split()) for limit in limits}
    pairs = [(f'[jobs."{n}"]', base.jobs.get(n), limit) for n, limit in head.jobs.items()]
    pairs.append(("[test_ceiling]", base.ceiling, head.ceiling))
    pairs += [
        (f"{key[0]} on {key[1]}", base.tests.get(key, base.ceiling), limit)
        for key, limit in head.tests.items()
    ]
    return [
        f"{where} went up from {before.most:g} to {after.most:g} with no new `why`"
        for where, before, after in pairs
        if before and after.most > before.most and " ".join(after.why.split()) in known
    ]


def _emit(kind: str, message: str) -> None:
    if os.environ.get("GITHUB_ACTIONS") == "true":
        line = message.replace("%", "%25").replace("\r", "%0D").replace("\n", "%0A")
        print(f"::{kind} title=time budget::{line}")
    else:
        print(f"{kind}: {message}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--job", required=True, help="the check name, e.g. 'test (macos-latest)'")
    parser.add_argument("--report", required=True, type=Path, help="pytest --junitxml file")
    parser.add_argument("--budget", type=Path, default=DEFAULT_BUDGET, help="the budget TOML")
    args = parser.parse_args(argv)
    try:
        budget = load_budget(args.budget)
        report = read_report(args.report)
        errors, notices = check(report, budget, args.job)
    except BudgetError as exc:
        _emit("error", str(exc))
        return 2
    test, seconds = max(report.tests.items(), key=lambda item: item[1], default=("no test", 0.0))
    print(
        f"time budget of {args.job}: {report.minutes:.1f} min of "
        f"{budget.jobs[args.job].most:g}; the slowest of {len(report.tests)} tests took "
        f"{seconds:.1f} s ({test})"
    )
    for message in notices:
        _emit("notice", message)
    for message in errors:
        _emit("error", message)
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main())
