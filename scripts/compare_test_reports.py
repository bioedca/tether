# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""Compare the tests and outcomes of two pytest JUnit reports (#1902).

A change to how the tests run (parallel workers, a narrower operating-system scope, a faster
fixture) must lose no test and change no outcome. Each leg of the required ``test`` matrix uploads
its ``--junitxml`` report (#1901), and this script reads two of them, BEFORE and AFTER, and
prints four kinds of difference:

* **lost**: a test that is only in BEFORE;
* **added**: a test that is only in AFTER;
* **outcome**: a test in both whose outcome differs (``passed``, ``failed``, ``error``,
  ``skipped``, ``xfailed``);
* **skip reason**: a test that skips in both, for different reasons.

A test is its pytest node id, read by the rule of ``check_skips.node_id``, and a skip reason is
the reason ``check_skips`` reads, so both scripts name a test and a skip alike. A test that
appears more than once in a report takes its worst outcome (an error in teardown after a pass is
an error).

Exit status: ``0`` no difference, ``1`` any difference (added tests excepted under
``--allow-added``, for a pull request that adds tests), ``2`` a report cannot be read. The
interpreter is whichever environment the job restored, so this module imports the standard
library and ``check_skips`` beside it only.
"""

from __future__ import annotations

import argparse
import sys
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import check_skips  # noqa: E402  (beside this script; standard library only)

#: Outcomes from best to worst: a repeated test keeps the worst.
OUTCOMES = ("passed", "xfailed", "skipped", "failed", "error")


@dataclass(frozen=True)
class Result:
    outcome: str
    reason: str = ""


@dataclass(frozen=True)
class Differences:
    lost: tuple[str, ...]
    added: tuple[str, ...]
    outcome: tuple[tuple[str, str, str], ...]
    reason: tuple[tuple[str, str, str], ...]


def _result(case: ET.Element) -> Result:
    if case.find("error") is not None:
        return Result("error")
    if case.find("failure") is not None:
        return Result("failed")
    skipped = case.find("skipped")
    if skipped is None:
        return Result("passed")
    if skipped.get("type") == "pytest.xfail":
        return Result("xfailed")
    return Result("skipped", check_skips._reason(skipped))


def read_results(path: Path) -> dict[str, Result]:
    """Each test of one report, by node id, with its outcome and skip reason."""
    results: dict[str, Result] = {}
    for case in ET.parse(path).getroot().iter("testcase"):
        test = check_skips.node_id(case.get("classname", ""), case.get("name", ""))
        result = _result(case)
        seen = results.get(test)
        if seen is None or OUTCOMES.index(result.outcome) > OUTCOMES.index(seen.outcome):
            results[test] = result
    return results


def compare(before: dict[str, Result], after: dict[str, Result]) -> Differences:
    both = sorted(before.keys() & after.keys())
    return Differences(
        lost=tuple(sorted(before.keys() - after.keys())),
        added=tuple(sorted(after.keys() - before.keys())),
        outcome=tuple(
            (t, before[t].outcome, after[t].outcome)
            for t in both
            if before[t].outcome != after[t].outcome
        ),
        reason=tuple(
            (t, before[t].reason, after[t].reason)
            for t in both
            if before[t].outcome == after[t].outcome == "skipped"
            and before[t].reason != after[t].reason
        ),
    )


def render(diff: Differences, before: int, after: int) -> str:
    lines = [f"{before} tests before, {after} after."]
    sections = (
        ("Tests lost (only before)", [f"  {t}" for t in diff.lost]),
        ("Tests added (only after)", [f"  {t}" for t in diff.added]),
        ("Outcomes changed", [f"  {t}: {b} -> {a}" for t, b, a in diff.outcome]),
        ("Skip reasons changed", [f"  {t}: {b!r} -> {a!r}" for t, b, a in diff.reason]),
    )
    for heading, rows in sections:
        lines.append(f"{heading}: {len(rows)}")
        lines += rows
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("before", type=Path, help="the JUnit report of the first run")
    parser.add_argument("after", type=Path, help="the JUnit report of the second run")
    parser.add_argument(
        "--allow-added", action="store_true", help="accept tests that are only in AFTER"
    )
    args = parser.parse_args(argv)
    try:
        before, after = read_results(args.before), read_results(args.after)
    except (OSError, ET.ParseError) as exc:
        print(f"compare test reports: cannot read a report: {exc}", file=sys.stderr)
        return 2
    diff = compare(before, after)
    print(render(diff, len(before), len(after)))
    failing = diff.lost or diff.outcome or diff.reason or (diff.added and not args.allow_added)
    print("Differences found." if failing else "No difference.")
    return 1 if failing else 0


if __name__ == "__main__":
    sys.exit(main())
