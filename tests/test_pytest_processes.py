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

import json
import os
import re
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


@pytest.mark.parametrize("count", [2, 3, 4, 6, 7])
def test_every_test_module_of_this_repository_is_in_exactly_one_part(count: int) -> None:
    modules = [path for pattern in PATTERNS for path in TESTS_DIR.glob(pattern)]
    assert len(modules) > 400, "the test modules of this repository were not found"
    sizes = []
    for index in range(1, count + 1):
        sizes.append(sum(processes.in_part(path, (index, count)) for path in modules))
    assert sum(sizes) == len(modules)
    for path in modules:
        owners = [index for index in range(1, count + 1) if processes.in_part(path, (index, count))]
        assert len(owners) == 1, f"{path.name} is in parts {owners}"
    # The name of a module gives its part, so the parts are near an even share and not equal.
    assert min(sizes) > 0 and max(sizes) < 2 * len(modules) / count, sizes


def test_the_part_of_a_file_comes_from_its_name_alone() -> None:
    """No other file changes it, so the modules that share a process stay the same."""
    for count in (2, 3, 6, 7):
        for index in range(1, count + 1):
            here = processes.in_part(Path("tests/test_shell.py"), (index, count))
            assert processes.in_part(Path("other/folder/test_shell.py"), (index, count)) == here
            assert processes.in_part(Path("test_shell.py"), (index, count)) == here
    # A change of the rule or of its seed moves every module to other neighbours. These four
    # fail then, so such a change is never made without notice.
    assert processes._SEED == "408"
    parts = {
        name: next(i for i in range(1, 7) if processes.in_part(Path(name), (i, 6)))
        for name in (
            "test_gui_help_links.py",
            "test_gui_molecule_list.py",
            "test_shell.py",
            "notes.txt",
        )
    }
    assert parts == {
        "test_gui_help_links.py": 3,
        "test_gui_molecule_list.py": 4,
        "test_shell.py": 6,
        "notes.txt": 3,
    }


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
    modules = {classname.split(".")[-1] for classname, _ in _outcomes(report)}
    modules = {"test_echo" if name == "TestGroup" else name for name in modules}
    names = [name for name in (*_MODULES, "test_foxtrot.py") if name != "helper.py"]
    own = {name[:-3] for name in names if processes.in_part(Path(name), (1, 3))}
    assert 0 < len(own) < len(names), own  # the part holds some of the modules and not all
    assert modules == own, modules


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
    # That conftest loads the plugin from the file beside it, so the copy gets one too.
    for name in ("conftest.py", "_pytest_processes.py"):
        (root / "checks" / name).write_bytes((TESTS_DIR / name).read_bytes())
    code, output, plain = _run(root, TETHER_PYTEST_FAST_EXIT="1")
    assert code == 1, output
    code, output, split = _run(root, count="3", TETHER_PYTEST_FAST_EXIT="1")
    assert code == 1, output
    assert "process 3 of 3 ended with status" in output, output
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
    assert processes.merge_reports(parts, [0, -11, 1], joined) == (3, [])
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


def _peaks(folder: Path) -> list[str]:
    """The names of the processes that left their peak memory, each with a value in bytes."""
    found = [json.loads(path.read_text(encoding="utf-8")) for path in folder.glob("peak-*.json")]
    for entry in found:
        assert 2**22 < entry["peak_bytes"] < 2**34, entry  # bytes: over 4 MiB, under 16 GiB
    return sorted(entry["process"] for entry in found)


#: A test that starts a pytest process of its own, as some tests of this repository do.
_STARTS_PYTEST = (
    "import os, subprocess, sys\n\n\ndef test_starts_pytest():\n"
    "    assert 'TETHER_RUNNER_REPORT' not in os.environ\n"
    "    command = [sys.executable, '-m', 'pytest', 'checks/test_alpha.py']\n"
    "    assert subprocess.run(command, check=False).returncode == 0\n"
)


def test_each_process_of_a_split_run_reports_its_peak_memory(tmp_path: Path) -> None:
    root = _tree(tmp_path, {"test_bad.py": _FAILING, "test_nested_run.py": _STARTS_PYTEST})
    folder = tmp_path / "runner"
    code, output, split = _run(root, count="3", **{processes.REPORT_ENV: str(folder)})
    assert code == 1, output  # the failed test, and nothing else
    assert _outcomes(split)[("checks.test_nested_run", "test_starts_pytest")] == "passed", output
    expected = [f"process {index} of 3" for index in (1, 2, 3)]
    assert _peaks(folder) == expected
    for name in expected:
        assert f"\n[{processes.REPORT_ENV}] {name}: peak resident memory" in output, output


def test_each_worker_reports_its_peak_memory(tmp_path: Path) -> None:
    pytest.importorskip("xdist")
    folder = tmp_path / "runner"
    workers = ("-p", "xdist", "-n", "2", "--dist", "load", "--max-worker-restart", "0")
    code, output, _ = _run(_tree(tmp_path), *workers, **{processes.REPORT_ENV: str(folder)})
    assert code == 0, output
    assert _peaks(folder) == ["controller of the workers", "worker gw0", "worker gw1"]


def test_an_ordinary_run_reports_one_process_and_none_without_the_folder(tmp_path: Path) -> None:
    root, folder = _tree(tmp_path), tmp_path / "runner"
    code, output, _ = _run(root, **{processes.REPORT_ENV: str(folder)})
    assert code == 0, output
    assert _peaks(folder) == ["the one process"]
    code, output, _ = _run(root, **{processes.REPORT_ENV: ""})
    assert code == 0 and processes.REPORT_ENV not in output, output


@pytest.mark.parametrize(("extra", "status"), [({}, 0), ({"test_bad.py": _FAILING}, 1)])
def test_a_report_that_cannot_be_written_changes_no_status(
    tmp_path: Path, extra: dict[str, str], status: int
) -> None:
    root = _tree(tmp_path, extra)
    in_the_way = tmp_path / "file"
    in_the_way.write_text("", encoding="utf-8")
    code, output, _ = _run(root, **{processes.REPORT_ENV: str(in_the_way)})
    assert code == status, output
    assert f"[{processes.REPORT_ENV}] no peak memory: " in output, output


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

    assert Path(processes.__file__) == conftest._PROCESSES_PLUGIN
    assert conftest.pytest_plugins == ("_pytest_processes",)
    assert pytestconfig.pluginmanager.get_plugin("_pytest_processes") is processes


def test_a_copy_of_the_conftest_alone_runs_without_the_plugin(tmp_path: Path) -> None:
    """Other tests run pytest on a copy of ``conftest.py`` with no other file of ``tests/``."""
    (tmp_path / "conftest.py").write_bytes((TESTS_DIR / "conftest.py").read_bytes())
    (tmp_path / "test_one.py").write_text("def test_one():\n    pass\n", encoding="utf-8")
    command = [sys.executable, "-m", "pytest", "-p", "no:cacheprovider", "-q", str(tmp_path)]
    environment = {k: v for k, v in os.environ.items() if k != processes.PROCESSES_ENV}
    done = subprocess.run(
        command, cwd=tmp_path, env=environment, capture_output=True, text=True, check=False
    )
    assert done.returncode == pytest.ExitCode.OK, done.stdout + done.stderr
    assert "1 passed" in done.stdout


# --- What a test left open is read at the end of each process ------------------------------

_LEAVES_OPEN = (
    "import sys\nimport types\n\n\n"
    "def test_leaves_a_splash():\n"
    "    module = types.ModuleType('tether.gui.splash')\n"
    "    module._LIVE = ['a splash']\n"
    "    sys.modules['tether.gui.splash'] = module\n"
)


def test_the_registries_of_the_application_are_read_and_no_module_is_imported() -> None:
    names = [f"{module}.{name}" for module, name in processes._REGISTRIES]
    assert names == [
        "tether.gui.shell._GUI_PROJECT_OWNERS",
        "tether.project.lock._ACTIVE_GUARD_FDS",
        "tether.gui.splash._LIVE",
    ]
    assert processes.left_open({}) == []  # no module was imported, so nothing is open
    empty = {
        "tether.gui.shell": types.SimpleNamespace(_GUI_PROJECT_OWNERS={}),
        "tether.project.lock": types.SimpleNamespace(_ACTIVE_GUARD_FDS=set()),
        "tether.gui.splash": types.SimpleNamespace(_LIVE=[]),
        "tether.other": types.SimpleNamespace(_LIVE=["not a registry of the list"]),
    }
    assert processes.left_open(empty) == []
    held = empty | {"tether.project.lock": types.SimpleNamespace(_ACTIVE_GUARD_FDS={7})}
    assert processes.left_open(held) == ["tether.project.lock._ACTIVE_GUARD_FDS holds {7}"]
    owners = {("file", 1, 2): object()}
    held = empty | {"tether.gui.shell": types.SimpleNamespace(_GUI_PROJECT_OWNERS=owners)}
    assert len(processes.left_open(held)) == 1
    assert processes.left_open(held)[0].startswith("tether.gui.shell._GUI_PROJECT_OWNERS holds ")


def test_the_registries_this_file_names_exist_in_the_application() -> None:
    """A renamed registry would make the check at the end of a process read nothing."""
    import importlib

    for module, name in processes._REGISTRIES:
        if module.startswith("tether.gui."):
            pytest.importorskip("PySide6")
        registry = getattr(importlib.import_module(module), name)
        assert isinstance(registry, dict | set | list), (module, name, type(registry))


def test_a_process_that_ends_with_something_left_open_fails_the_run(tmp_path: Path) -> None:
    root = _tree(tmp_path, {"test_alpha.py": _LEAVES_OPEN})
    code, output, report = _run(root, count="3")
    assert code == pytest.ExitCode.TESTS_FAILED, output
    assert output.count("a test of this process left something open") == 1, output
    assert "tether.gui.splash._LIVE holds ['a splash']" in output
    statuses = [int(processes.in_part(Path("test_alpha.py"), (index, 3))) for index in (1, 2, 3)]
    assert sum(statuses) == 1 and f"with statuses {statuses}" in output, output
    # Every test still ran, and the joined report holds each of them.
    assert ("checks.test_alpha", "test_leaves_a_splash") in _outcomes(report)
    assert len(_outcomes(report)) == 9


def test_a_failed_process_with_something_left_open_keeps_its_status(tmp_path: Path) -> None:
    both = _LEAVES_OPEN + "\n\ndef test_fails():\n    assert 1 == 2\n"
    root = _tree(tmp_path, {"test_alpha.py": both})
    code, output, _report = _run(root, count="3")
    assert code == pytest.ExitCode.TESTS_FAILED, output
    assert "a test of this process left something open" in output


def test_a_worker_that_ends_with_something_left_open_fails_the_run(tmp_path: Path) -> None:
    """Each leg of CI runs in workers, and a worker's own status does not reach the run (#2075)."""
    pytest.importorskip("xdist")
    root = _tree(tmp_path, {"test_alpha.py": _LEAVES_OPEN})
    workers = ("-p", "xdist", "-n", "2", "--dist", "load", "--max-worker-restart", "0")
    code, output, report = _run(root, *workers)
    assert code == pytest.ExitCode.TESTS_FAILED, output
    found = re.findall(r"a test of worker (gw[01]) left something open: (.*)", output)
    assert [line for _, line in found] == ["tether.gui.splash._LIVE holds ['a splash']"], output
    # Every test still ran and passed, so only what was left open failed the run.
    outcomes = _outcomes(report)
    assert outcomes[("checks.test_alpha", "test_leaves_a_splash")] == "passed"
    assert len(outcomes) == 9 and set(outcomes.values()) == {"passed", "skipped"}


def test_one_process_for_every_module_is_not_checked_at_its_end(tmp_path: Path) -> None:
    """There the tests that read a registry see what each earlier module left, as before."""
    root = _tree(tmp_path, {"test_alpha.py": _LEAVES_OPEN})
    code, output, _report = _run(root)
    assert code == pytest.ExitCode.OK, output
    assert "left something open" not in output


# --- The path of the joined report ---------------------------------------------------------


def test_the_joined_report_goes_where_pytest_writes_its_own(tmp_path: Path) -> None:
    """pytest expands variables and ``~`` in ``--junitxml``; the joined report does the same."""
    root = _tree(tmp_path)
    environ = {k: v for k, v in os.environ.items() if k != processes.PROCESSES_ENV}
    environ |= {"PYTHONPATH": str(TESTS_DIR), "PYTEST_DISABLE_PLUGIN_AUTOLOAD": "1"}
    environ |= {"REPORT_FOLDER": str(tmp_path / "reports")}
    command = [sys.executable, "-m", "pytest", "-p", "no:cacheprovider", "-q"]
    for count, name in ((None, "plain.xml"), ("3", "split.xml")):
        variables = environ | ({processes.PROCESSES_ENV: count} if count else {})
        done = subprocess.run(  # noqa: S603
            [*command, f"--junitxml=$REPORT_FOLDER/{name}"],
            cwd=root,
            env=variables,
            capture_output=True,
            text=True,
            check=False,
        )
        assert done.returncode == 0, done.stdout + done.stderr
        assert (tmp_path / "reports" / name).is_file(), done.stdout + done.stderr
    plain = _outcomes(tmp_path / "reports" / "plain.xml")
    assert _outcomes(tmp_path / "reports" / "split.xml") == plain
    assert not (root / "$REPORT_FOLDER").exists()


# --- The name of the variable ---------------------------------------------------------------


def test_the_contract_of_the_workflow_names_the_variable_that_the_plugin_reads() -> None:
    """``tests/test_marker_contract.py`` refuses the workflow's name. This pins the plugin's."""
    assert processes.PROCESSES_ENV == "TETHER_PYTEST_PROCESSES"
    contract = (TESTS_DIR / "test_marker_contract.py").read_text(encoding="utf-8")
    assert contract.count(f'_PROCESSES_VARIABLE = "{processes.PROCESSES_ENV}"') == 1


# --- The joined report and the command, in the cases that a review found ---------------------


@pytest.mark.parametrize("text", ["", "<testsuites><testsuite><testcase classname="])
def test_a_report_that_was_cut_short_is_read_as_no_report(tmp_path: Path, text: str) -> None:
    """A process that a signal ended can leave half a report; a finished one must leave it whole."""
    cut = tmp_path / "cut.xml"
    cut.write_text(text, encoding="utf-8")
    parts = [_report(tmp_path / "1.xml", "test_a"), cut]
    assert processes.merge_reports(parts, [0, -9], tmp_path / "joined.xml") == (1, [])
    with pytest.raises(pytest.UsageError, match="ended with status 0, no report"):
        processes.merge_reports(parts, [0, 0], tmp_path / "joined.xml")


def test_an_entry_of_a_whole_file_in_two_reports_is_no_test_that_ran_twice(
    tmp_path: Path,
) -> None:
    """Each process that reads a file reports its skip or its error; so does an internal error."""
    parts = []
    for index in (1, 2):
        whole = '<testcase classname="" name="checks.test_b"><skipped message="m" /></testcase>'
        inner = '<testcase classname="pytest" name="internal"><error message="e" /></testcase>'
        own = f'<testcase classname="checks.test_a" name="test_{index}" />'
        suite = f'<testsuite name="pytest" tests="3">{whole}{inner}{own}</testsuite>'
        parts.append(tmp_path / f"{index}.xml")
        parts[-1].write_text(f"<testsuites>{suite}</testsuites>", encoding="utf-8")
    joined = tmp_path / "joined.xml"
    assert processes.merge_reports(parts, [0, 0], joined) == (2, ["pytest::internal"] * 2)
    assert len(list(ET.parse(joined).getroot().iter("testcase"))) == 6


def test_the_failed_tests_are_named_again_at_the_end_of_the_run(tmp_path: Path) -> None:
    root = _tree(tmp_path, {"test_zulu.py": _FAILING})
    code, output, _report_path = _run(root, count="3")
    assert code == pytest.ExitCode.TESTS_FAILED, output
    line = "[TETHER_PYTEST_PROCESSES] failed: checks.test_zulu::test_fails"
    assert output.count(line) == 1, output
    assert output.index(line) > output.index("process 3 of 3 ended with status"), output


def test_a_command_with_a_double_dash_is_split_too(tmp_path: Path) -> None:
    """Past ``--`` pytest reads each argument as a path, so the added options go before it."""
    root = _tree(tmp_path)
    code, output, plain = _run(root, "--", "checks")
    assert code == 0, output
    code, output, split = _run(root, "--", "checks", count="3")
    assert code == 0, output
    assert _outcomes(split) == _outcomes(plain) and len(_outcomes(plain)) == 10
    added = ["--process-part=2/3", "--junitxml=part.xml"]
    assert processes._child_arguments(["-v", "--", "checks"], added) == [
        "-v",
        *added,
        "--",
        "checks",
    ]
    assert processes._child_arguments(["-v", "checks"], added) == ["-v", "checks", *added]


def test_an_error_in_the_join_leaves_no_older_report(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A step that reads the report after a failed run must not read the report of another run."""
    older = _report(tmp_path / "report.xml", "test_of_an_older_run")
    config = _config()
    config.option.xmlpath = str(older)
    finished = types.SimpleNamespace(returncode=0)  # a process that ended well and wrote nothing
    monkeypatch.setattr(processes.subprocess, "run", lambda command, env, check: finished)
    with pytest.raises(pytest.UsageError, match="ended with status 0, no report"):
        processes.run_parts(config, 2)
    assert not older.exists()
