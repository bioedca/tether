# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""Print where the time of one pytest run goes, from its JUnit report (#1901).

Each leg of the required ``test`` matrix writes ``--junitxml`` for the skip budget. This script
reads that same report and writes the total test time, the slowest tests and the slowest modules,
each with its share of the total, to stdout and to ``$GITHUB_STEP_SUMMARY`` when it is set. A
test's time is the ``time`` pytest records for its ``testcase`` (setup, call and teardown); a
module's time is the sum over its tests; the total is the sum over every test, beside the wall
time pytest records for the whole session.

Exit status: ``0`` written, ``2`` the report cannot be read. The CI step does not gate on it.
The interpreter is whichever environment the job restored, so this module imports the standard
library only.
"""

from __future__ import annotations

import argparse
import os
import re
import sys
import xml.etree.ElementTree as ET
from collections import defaultdict
from dataclasses import dataclass
from pathlib import Path

#: How many tests and modules each table lists.
TOP = 25


@dataclass(frozen=True)
class Times:
    tests: dict[str, float]
    wall: float | None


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


def _seconds(value: str | None) -> float:
    try:
        seconds = float(value or 0)
    except ValueError:
        return 0.0
    return seconds if seconds > 0 else 0.0


def read_times(path: Path) -> Times:
    """Each test's time, summed over repeated ``testcase`` elements, and the session's wall time."""
    root = ET.parse(path).getroot()
    tests: dict[str, float] = defaultdict(float)
    for case in root.iter("testcase"):
        test = node_id(case.get("classname", ""), case.get("name", ""))
        tests[test] += _seconds(case.get("time"))
    suites = [root] if root.tag == "testsuite" else root.findall("testsuite")
    walls = [_seconds(suite.get("time")) for suite in suites if suite.get("time") is not None]
    return Times(dict(tests), sum(walls) if walls else None)


def by_module(tests: dict[str, float]) -> dict[str, float]:
    """The summed time of each test file."""
    modules: dict[str, float] = defaultdict(float)
    for test, seconds in tests.items():
        modules[test.split("::", 1)[0]] += seconds
    return dict(modules)


def _code(text: str) -> str:
    """A Markdown table cell that shows ``text`` verbatim: a code span, its pipes escaped."""
    fence = "`" * (max((len(run) for run in re.findall(r"`+", text)), default=0) + 1)
    return f"{fence} {text.replace('|', chr(92) + '|')} {fence}"


def _table(heading: str, rows: dict[str, float], total: float, top: int) -> list[str]:
    slowest = sorted(rows.items(), key=lambda item: (-item[1], item[0]))[:top]
    share = sum(seconds for _, seconds in slowest) / total * 100 if total else 0.0
    lines = [
        f"### The {len(slowest)} slowest {heading} of {len(rows)} ({share:.1f} % of the total)",
        "",
        f"| | {heading[:-1].capitalize()} | Seconds | Share |",
        "|--:|---|--:|--:|",
    ]
    for rank, (name, seconds) in enumerate(slowest, 1):
        part = seconds / total * 100 if total else 0.0
        lines.append(f"| {rank} | {_code(name)} | {seconds:.2f} | {part:.1f} % |")
    return lines + [""]


def render(times: Times, label: str, top: int = TOP) -> str:
    """The Markdown summary: the totals, then the two tables."""
    total = sum(times.tests.values())
    wall = f"{times.wall / 60:.1f} min" if times.wall is not None else "not recorded"
    lines = [
        f"## Test times ({label})" if label else "## Test times",
        "",
        f"{len(times.tests)} tests took {total / 60:.1f} min ({total:.0f} s) in total; "
        f"the pytest session took {wall}.",
        "",
    ]
    lines += _table("tests", times.tests, total, top)
    lines += _table("modules", by_module(times.tests), total, top)
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--report", required=True, type=Path, help="pytest --junitxml file")
    parser.add_argument("--label", default="", help="the leg, shown in the heading")
    parser.add_argument("--top", type=int, default=TOP, help="rows in each table")
    args = parser.parse_args(argv)
    try:
        times = read_times(args.report)
    except (OSError, ET.ParseError) as exc:
        print(f"test times: cannot read {args.report}: {exc}", file=sys.stderr)
        return 2
    text = render(times, args.label, args.top)
    print(text)
    if summary := os.environ.get("GITHUB_STEP_SUMMARY"):
        with open(summary, "a", encoding="utf-8") as handle:
            handle.write(text + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
