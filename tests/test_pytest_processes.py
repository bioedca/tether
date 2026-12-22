# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""One pytest command run as several processes gives the result of one process (ADR-0176).

``tests/_pytest_processes.py`` splits a run where ``$TETHER_PYTEST_PROCESSES`` asks for it. These
tests hold the split to its promise: every file of tests is in exactly one part, the joined report
holds each test once with the outcome a single process gives it, and the exit status is the one a
single process would return. The end-to-end tests run pytest on a small tree of their own, so
they neither read nor depend on the tests of this repository.
"""

from __future__ import annotations

import os
import subprocess
import sys
import types
import xml.etree.ElementTree as ET
from pathlib import Path

import pytest

import _pytest_processes as processes

TESTS_DIR = Path(__file__).resolve().parent
PATTERNS = ("test_*.py", "*_test.py")

_MODULES = {
    "test_alpha.py": "def test_one():\n    pass\n\n\ndef test_two():\n    pass\n",
    "test_bravo.py": (
        "import pytest\n\n\n@pytest.mark.parametrize('value', [1, 2, 3])\n"
        "def test_each(value):\n    assert value\n"
    ),
    "test_charlie.py": "import pytest\n\n\ndef test_skips():\n    pytest.skip('not here')\n",
    "test_delta.py": "def test_passes():\n    pass\n",
    "test_echo.py": "class TestGroup:\n    def test_inside(self):\n        pass\n",
    "echo_test.py": "def test_the_other_pattern():\n    pass\n",
    "helper.py": "def test_not_a_test_module():\n    raise AssertionError('never collected')\n",
}
_FAILING = "def test_fails():\n    assert 1 == 2\n"
_CONFTEST = 'pytest_plugins = ("_pytest_processes",)\n'


def _tree(root: Path, extra: dict[str, str] | None = None) -> Path:
    """Write a small test tree under ``root`` whose conftest loads the plugin; return ``root``."""
    folder = root / "checks"
    (folder / "nested").mkdir(parents=True)
    for name, text in (_MODULES | (extra or {})).items():
        (folder / name).write_text(text, encoding="utf-8")
    (folder / "nested" / "test_foxtrot.py").write_text("def test_deep():\n    pass\n", "utf-8")
    (folder / "conftest.py").write_text(_CONFTEST, encoding="utf-8")
    (root / "pytest.ini").write_text("[pytest]\ntestpaths = checks\n", encoding="utf-8")
    return root


def _run(
    root: Path, *arguments: str, count: str | None = None, **variables: str
) -> tuple[int, str, Path]:
    """Run pytest in ``root``; return its exit status, its output and the path of its report."""
    report = root / f"report-{count or 'plain'}-{len(arguments)}.xml"
    report.unlink(missing_ok=True)
    environ = {k: v for k, v in os.environ.items() if k != processes.PROCESSES_ENV}
    # No plugin of the environment is loaded, so the run is the same wherever this test runs.
    environ |= {"PYTHONPATH": str(TESTS_DIR), "PYTEST_DISABLE_PLUGIN_AUTOLOAD": "1"} | variables
    if count is not None:
        environ[processes.PROCESSES_ENV] = count
    command = [sys.executable, "-m", "pytest", "-p", "no:cacheprovider", f"--junitxml={report}"]
    done = subprocess.run(  # noqa: S603
        [*command, *arguments], cwd=root, env=environ, capture_output=True, text=True, check=False
    )
    return done.returncode, done.stdout + done.stderr, report


def _outcomes(report: Path) -> dict[tuple[str, str], str]:
    """Return the outcome of each test case of a JUnit report, by class name and name."""
    found: dict[tuple[str, str], str] = {}
    for case in ET.parse(report).getroot().iter("testcase"):
        key = (case.get("classname", ""), case.get("name", ""))
        assert key not in found, f"{key} is in the report twice"
        kinds = [child.tag for child in case if child.tag in ("failure", "error", "skipped")]
        found[key] = kinds[0] if kinds else "passed"
    return found


@pytest.mark.parametrize("count", [2, 3, 4, 7])
def test_every_test_module_of_this_repository_is_in_exactly_one_part(count: int) -> None:
    modules = [path for pattern in PATTERNS for path in TESTS_DIR.glob(pattern)]
    assert len(modules) > 400, "the test modules of this repository were not found"
    sizes = []
    for index in range(1, count + 1):
        sizes.append(sum(processes.in_part(path, (index, count), PATTERNS) for path in modules))
    assert sum(sizes) == len(modules)
    for path in modules:
        owners = [
            index
            for index in range(1, count + 1)
            if processes.in_part(path, (index, count), PATTERNS)
        ]
        assert len(owners) == 1, f"{path.name} is in parts {owners}"
    # The sorted modules go to the parts in turn, so no part is more than one module larger.
    assert max(sizes) - min(sizes) <= 1, sizes


def test_a_split_run_reports_each_test_once_with_the_outcome_of_one_process(tmp_path: Path) -> None:
    root = _tree(tmp_path)
    code, output, plain = _run(root)
    assert code == 0, output
    code, output, split = _run(root, count="3")
    assert code == 0, output
    assert output.count("process 1 of 3 starts") == 1 and "process 3 of 3 ended" in output, output
    expected = _outcomes(plain)
    assert len(expected) == 10 and sorted(expected.values()).count("skipped") == 1, expected
    assert _outcomes(split) == expected


def test_a_failed_test_in_one_process_fails_the_run_and_the_others_still_run(
    tmp_path: Path,
) -> None:
    root = _tree(tmp_path, {"test_bad.py": _FAILING})
    code, output, plain = _run(root)
    assert code == 1, output
    code, output, split = _run(root, count="4")
    assert code == 1, output
    assert "process 4 of 4 ended" in output, output
    expected = _outcomes(plain)
    assert expected[("checks.test_bad", "test_fails")] == "failure"
    assert _outcomes(split) == expected


def test_a_run_stopped_at_its_first_failure_starts_no_later_process(tmp_path: Path) -> None:
    # Sorted, `test_alpha.py` is the second module of its folder, so the second process fails.
    root = _tree(tmp_path, {"test_alpha.py": _FAILING})
    code, output, _ = _run(root, "-x", count="3")
    assert code == 1, output
    assert "process 1 of 3 ended with status 0" in output, output
    assert "process 2 of 3 ended with status 1" in output, output
    assert "process 3 of 3 starts" not in output, output


def test_a_larger_maxfail_reaches_each_process_and_stops_no_process_early(tmp_path: Path) -> None:
    root = _tree(tmp_path, {"test_alpha.py": _FAILING})
    code, output, _ = _run(root, "--maxfail=2", count="3")
    assert code == 1, output
    assert "process 3 of 3 ended with status 0" in output, output


def test_an_error_in_the_command_is_reported_by_one_process_only(tmp_path: Path) -> None:
    code, output, report = _run(_tree(tmp_path), "--no-such-option", count="3")
    assert code == pytest.ExitCode.USAGE_ERROR, output
    assert not report.exists()
    # pytest refuses the option before any process starts.
    assert processes.PROCESSES_ENV not in output, output
    code, output, _ = _run(_tree(tmp_path / "second"), "-m", "not (", count="3")
    assert code == pytest.ExitCode.USAGE_ERROR, output
    assert "process 1 of 3 ended with status 4" in output, output
    assert "process 2 of 3 starts" not in output, output


def test_a_file_that_the_command_names_is_run_by_one_process_only(tmp_path: Path) -> None:
    # pytest does not ask `pytest_ignore_collect` about a file that the command names.
    root = _tree(tmp_path)
    named = ("checks/test_alpha.py", "checks/test_bravo.py", "checks/nested")
    code, output, plain = _run(root, *named)
    assert code == 0, output
    code, output, split = _run(root, *named, count="2")
    assert code == 0, output
    assert len(_outcomes(plain)) == 6
    assert _outcomes(split) == _outcomes(plain)


def test_tests_of_a_file_that_is_no_test_module_are_run_by_one_process_only(
    tmp_path: Path,
) -> None:
    doctests = {f"notes_{letter}.txt": ">>> 1 + 1\n2\n" for letter in "abcde"}
    root = _tree(tmp_path, doctests)
    options = ("--doctest-glob=notes_*.txt",)
    code, output, plain = _run(root, *options)
    assert code == 0, output
    code, output, split = _run(root, *options, count="3")
    assert code == 0, output
    assert len(_outcomes(plain)) == 15
    assert _outcomes(split) == _outcomes(plain)


def test_more_processes_than_modules_still_run_every_test(tmp_path: Path) -> None:
    root = _tree(tmp_path)
    _, _, plain = _run(root)
    code, output, split = _run(root, count="12")
    assert code == 0, output  # a part with no module collected nothing, and that fails nothing
    assert _outcomes(split) == _outcomes(plain)


def test_the_options_of_the_command_reach_every_process(tmp_path: Path) -> None:
    root = _tree(tmp_path)
    selection = ("-k", "each or deep", "--deselect", "checks/test_bravo.py::test_each[2]")
    code, output, plain = _run(root, *selection)
    assert code == 0, output
    code, output, split = _run(root, *selection, count="3")
    assert code == 0, output
    assert _outcomes(split) == _outcomes(plain)
    assert sorted(name for _, name in _outcomes(split)) == [
        "test_deep",
        "test_each[1]",
        "test_each[3]",
    ]


def test_a_split_run_in_pytest_xdist_workers_reports_each_test_once(tmp_path: Path) -> None:
    pytest.importorskip("xdist")
    root = _tree(tmp_path)
    _, _, plain = _run(root)
    workers = ("-p", "xdist", "-n", "2", "--dist", "load", "--max-worker-restart", "0")
    code, output, split = _run(root, *workers, count="2")
    assert code == 0, output
    assert _outcomes(split) == _outcomes(plain)


def test_one_part_run_by_hand_leaves_out_the_other_modules(tmp_path: Path) -> None:
    root = _tree(tmp_path)
    code, output, report = _run(root, "--process-part=1/3")
    assert code == 0, output
    modules = {classname.split(".")[1] for classname, _ in _outcomes(report)}
    # Sorted, the six modules of the folder are echo_test, test_alpha, test_bravo, test_charlie,
    # test_delta and test_echo: part 1 of 3 takes the first and the fourth. The nested folder
    # counts its own modules, so its one module is in part 1.
    assert modules == {"echo_test", "test_charlie", "nested"}, modules


@pytest.mark.parametrize("value", ["0", "-2", "two", "1.5", "3/4"])
def test_a_wrong_number_of_processes_is_a_usage_error(tmp_path: Path, value: str) -> None:
    code, output, _ = _run(_tree(tmp_path), count=value)
    assert code == pytest.ExitCode.USAGE_ERROR, output
    assert processes.PROCESSES_ENV in output, output


@pytest.mark.parametrize("value", ["0/3", "4/3", "1/0", "1", "a/b"])
def test_a_wrong_part_is_a_usage_error(tmp_path: Path, value: str) -> None:
    code, output, _ = _run(_tree(tmp_path), f"--process-part={value}")
    assert code == pytest.ExitCode.USAGE_ERROR, output
    assert "--process-part takes I/N" in output, output


@pytest.mark.parametrize("value", ["", "1", " 1 "])
def test_no_number_or_one_is_an_ordinary_run(tmp_path: Path, value: str) -> None:
    code, output, _ = _run(_tree(tmp_path), count=value)
    assert code == 0, output
    assert processes.PROCESSES_ENV not in output, output


def test_a_split_run_under_the_conftest_of_this_repository_ends_as_one_process_does(
    tmp_path: Path,
) -> None:
    # The fast exit of `tests/conftest.py` ends a process with `os._exit` once pytest has
    # reported. A process of a split run must still write its report and return its status.
    root = _tree(tmp_path, {"test_bad.py": _FAILING})
    conftest = (TESTS_DIR / "conftest.py").read_text(encoding="utf-8")
    (root / "checks" / "conftest.py").write_text(conftest, encoding="utf-8")
    code, output, plain = _run(root, TETHER_PYTEST_FAST_EXIT="1")
    assert code == 1, output
    code, output, split = _run(root, count="3", TETHER_PYTEST_FAST_EXIT="1")
    assert code == 1, output
    assert len(_outcomes(plain)) == 11
    assert _outcomes(split) == _outcomes(plain)


def test_help_is_printed_once_and_names_the_option(tmp_path: Path) -> None:
    code, output, _ = _run(_tree(tmp_path), "--help", count="3")
    assert code == 0, output
    assert output.count("--process-part") == 1 and "process 1 of 3" not in output, output


@pytest.mark.parametrize(
    ("codes", "status"),
    [
        ([0, 0, 0], 0),
        ([0, 1, 0], 1),
        ([1, 1], 1),
        ([0, 5, 0], 0),  # a part that collected nothing
        ([5, 5], 5),  # the whole run collected nothing
        ([1, 2, 0], 2),  # interrupted
        ([0, 3, 4], 3),  # the first that is neither passed nor failed
        ([4, 1], 4),
        ([0, -9], 3),  # a signal ended a process
        ([0, 139], 3),
        ([5, 1], 1),
    ],
)
def test_the_exit_status_is_that_of_a_single_run(codes: list[int], status: int) -> None:
    assert processes.exit_status(codes) == status


def _report(path: Path, *names: str) -> Path:
    cases = "".join(f'<testcase classname="checks.test_a" name="{name}" />' for name in names)
    suite = f'<testsuite name="pytest" tests="{len(names)}" time="1.5">{cases}</testsuite>'
    path.write_text(f'<testsuites name="pytest tests">{suite}</testsuites>', encoding="utf-8")
    return path


def test_the_joined_report_keeps_every_suite_and_skips_the_report_of_a_process_that_died(
    tmp_path: Path,
) -> None:
    parts = [_report(tmp_path / "1.xml", "test_a", "test_b"), tmp_path / "absent.xml"]
    parts.append(_report(tmp_path / "3.xml", "test_c"))
    joined = tmp_path / "out" / "joined.xml"
    assert processes.merge_reports(parts, [0, -11, 1], joined) == 3
    root = ET.parse(joined).getroot()
    assert root.tag == "testsuites" and len(root.findall("testsuite")) == 2
    assert [case.get("name") for case in root.iter("testcase")] == ["test_a", "test_b", "test_c"]
    assert sum(float(suite.get("time", 0)) for suite in root.findall("testsuite")) == 3.0


@pytest.mark.parametrize("code", [0, 1])
def test_a_finished_process_with_no_report_is_an_error(tmp_path: Path, code: int) -> None:
    parts = [_report(tmp_path / "1.xml", "test_a"), tmp_path / "absent.xml"]
    with pytest.raises(pytest.UsageError, match=f"ended with status {code}, no report"):
        processes.merge_reports(parts, [0, code], tmp_path / "joined.xml")


def test_a_test_that_two_processes_ran_is_an_error(tmp_path: Path) -> None:
    parts = [_report(tmp_path / "1.xml", "test_a"), _report(tmp_path / "2.xml", "test_a")]
    with pytest.raises(pytest.UsageError, match="two pytest processes ran checks.test_a::test_a"):
        processes.merge_reports(parts, [0, 0], tmp_path / "joined.xml")


def _config(*arguments: str, maxfail: int = 0) -> types.SimpleNamespace:
    """A stand-in for the pytest configuration of a command with these arguments."""
    return types.SimpleNamespace(
        invocation_params=types.SimpleNamespace(args=arguments),
        option=types.SimpleNamespace(xmlpath=None, maxfail=maxfail),
    )


def test_each_process_gets_the_arguments_its_part_and_no_variable(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    started: list[tuple[list[str], dict[str, str]]] = []

    def run(command, env, check):
        started.append((command, env))
        return types.SimpleNamespace(returncode=0)

    monkeypatch.setenv(processes.PROCESSES_ENV, "3")
    monkeypatch.setattr(processes.subprocess, "run", run)
    assert processes.run_parts(_config("-v", "-m", "not large"), 3) == 0
    assert [command[-4:] for command, _ in started] == [
        ["-v", "-m", "not large", f"--process-part={index}/3"] for index in (1, 2, 3)
    ]
    assert all(processes.PROCESSES_ENV not in environ for _, environ in started)
    assert all(command[0] == sys.executable for command, _ in started)


def test_a_run_that_the_person_interrupts_starts_no_later_process(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    started: list[list[str]] = []

    def run(command, env, check):
        started.append(command)
        if len(started) == 2:
            raise KeyboardInterrupt
        return types.SimpleNamespace(returncode=0)

    monkeypatch.setattr(processes.subprocess, "run", run)
    assert processes.run_parts(_config(), 4) == pytest.ExitCode.INTERRUPTED
    assert len(started) == 2


def test_the_conftest_of_this_repository_loads_the_plugin(pytestconfig: pytest.Config) -> None:
    import conftest

    assert conftest.pytest_plugins == ("_pytest_processes",)
    assert pytestconfig.pluginmanager.get_plugin("_pytest_processes") is processes
