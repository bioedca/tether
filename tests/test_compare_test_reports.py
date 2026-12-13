# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""Tests for ``scripts/compare_test_reports.py`` (#1902).

The script is run in process on JUnit reports written here as text, so these tests need no
network, no subprocess and no pytest run of their own. Each kind of difference has its own test.
"""

from __future__ import annotations

import ast
import importlib.util
import sys
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "compare_test_reports.py"

_spec = importlib.util.spec_from_file_location("_compare_test_reports_under_test", SCRIPT)
assert _spec is not None and _spec.loader is not None
compare_test_reports = importlib.util.module_from_spec(_spec)
sys.modules[_spec.name] = compare_test_reports  # a dataclass looks its module up here
_spec.loader.exec_module(compare_test_reports)

PASS = '<testcase classname="tests.test_a" name="test_one" time="0.1" />'
SKIP = (
    '<testcase classname="tests.test_a" name="test_two" time="0">'
    '<skipped type="pytest.skip" message="{reason}" /></testcase>'
)
OTHER = '<testcase classname="tests.test_b.TestGroup" name="test_three[x]" time="0.2" />'


def _report(tmp_path: Path, name: str, *cases: str) -> Path:
    path = tmp_path / name
    path.write_text(
        '<?xml version="1.0" encoding="utf-8"?><testsuites><testsuite name="pytest">'
        + "".join(cases)
        + "</testsuite></testsuites>",
        encoding="utf-8",
    )
    return path


def _run(tmp_path: Path, before: list[str], after: list[str], *flags: str) -> int:
    first = _report(tmp_path, "before.xml", *before)
    second = _report(tmp_path, "after.xml", *after)
    return compare_test_reports.main([str(first), str(second), *flags])


def test_two_equal_reports_have_no_difference(tmp_path, capsys) -> None:
    cases = [PASS, SKIP.format(reason="Skipped: no GL"), OTHER]
    assert _run(tmp_path, cases, cases) == 0
    out = capsys.readouterr().out
    assert "3 tests before, 3 after." in out and out.rstrip().endswith("No difference.")


def test_a_lost_test_fails_and_is_named(tmp_path, capsys) -> None:
    assert _run(tmp_path, [PASS, OTHER], [PASS], "--allow-added") == 1
    out = capsys.readouterr().out
    assert "Tests lost (only before): 1\n  tests/test_b.py::TestGroup::test_three[x]" in out


def test_an_added_test_fails_unless_allowed(tmp_path, capsys) -> None:
    assert _run(tmp_path, [PASS], [PASS, OTHER]) == 1
    assert "Tests added (only after): 1\n  tests/test_b.py::TestGroup::test_three[x]" in (
        capsys.readouterr().out
    )
    assert _run(tmp_path, [PASS], [PASS, OTHER], "--allow-added") == 0


def test_a_changed_outcome_fails_and_is_named(tmp_path, capsys) -> None:
    failed = PASS.replace("/>", "><failure message='boom' /></testcase>")
    assert _run(tmp_path, [PASS], [failed]) == 1
    assert "Outcomes changed: 1\n  tests/test_a.py::test_one: passed -> failed" in (
        capsys.readouterr().out
    )


def test_a_changed_skip_reason_fails_and_is_named(tmp_path, capsys) -> None:
    before = [SKIP.format(reason="Skipped: no GL")]
    after = [SKIP.format(reason="Skipped: no torch")]
    assert _run(tmp_path, before, after) == 1
    assert "Skip reasons changed: 1\n  tests/test_a.py::test_two: 'no GL' -> 'no torch'" in (
        capsys.readouterr().out
    )


def test_a_repeated_test_keeps_its_worst_outcome(tmp_path) -> None:
    error = PASS.replace("/>", "><error message='teardown' /></testcase>")
    results = compare_test_reports.read_results(_report(tmp_path, "r.xml", PASS, error))
    assert results == {"tests/test_a.py::test_one": compare_test_reports.Result("error")}


def test_an_xfail_is_its_own_outcome(tmp_path) -> None:
    xfail = PASS.replace("/>", "><skipped type='pytest.xfail' message='known' /></testcase>")
    results = compare_test_reports.read_results(_report(tmp_path, "r.xml", xfail))
    assert results["tests/test_a.py::test_one"].outcome == "xfailed"


@pytest.mark.parametrize("content", [None, "not xml"])
def test_an_unreadable_report_exits_2(tmp_path, capsys, content) -> None:
    good = _report(tmp_path, "good.xml", PASS)
    bad = tmp_path / "bad.xml"
    if content is not None:
        bad.write_text(content, encoding="utf-8")
    assert compare_test_reports.main([str(good), str(bad)]) == 2
    assert "cannot read a report" in capsys.readouterr().err


def test_it_imports_the_standard_library_and_check_skips_only() -> None:
    tree = ast.parse(SCRIPT.read_text(encoding="utf-8"))
    names = {
        alias.name.split(".")[0]
        for node in ast.walk(tree)
        if isinstance(node, ast.Import)
        for alias in node.names
    }
    names |= {
        node.module.split(".")[0]
        for node in ast.walk(tree)
        if isinstance(node, ast.ImportFrom) and node.module
    }
    assert names - {"check_skips"} <= set(sys.stdlib_module_names)
