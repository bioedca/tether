# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""Tests for ``scripts/test_times.py`` and the ``test`` job that runs it (#1901).

The script is read on JUnit reports written here as text, in process, so these tests need no
network, no subprocess and no pytest run of their own.
"""

from __future__ import annotations

import ast
import importlib.util
import json
import sys
from pathlib import Path

import pytest
import yaml

REPO = Path(__file__).resolve().parents[1]
SCRIPTS = REPO / "scripts"


def _load(name: str):
    spec = importlib.util.spec_from_file_location(f"_{name}_under_test", SCRIPTS / f"{name}.py")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module  # a dataclass looks its module up in sys.modules
    spec.loader.exec_module(module)
    return module


test_times = _load("test_times")

REPORT = """\
<?xml version="1.0" encoding="utf-8"?>
<testsuites name="pytest tests"><testsuite name="pytest" tests="5" time="12.500">
<testcase classname="tests.test_alpha" name="test_fast" time="0.500" />
<testcase classname="tests.test_alpha.TestGroup" name="test_slow[a|b]" time="6.000" />
<testcase classname="tests.test_beta" name="test_mid" time="3.000" />
<testcase classname="tests.test_beta" name="test_mid" time="1.000" />
<testcase classname="" name="tests.test_gamma" time="0.000"><skipped /></testcase>
</testsuite></testsuites>
"""


@pytest.fixture
def report(tmp_path: Path) -> Path:
    path = tmp_path / "pytest-junit.xml"
    path.write_text(REPORT, encoding="utf-8")
    return path


def test_reads_each_test_time_and_the_session_wall_time(report: Path) -> None:
    times = test_times.read_times(report)
    assert times.tests == {
        "tests/test_alpha.py::test_fast": 0.5,
        "tests/test_alpha.py::TestGroup::test_slow[a|b]": 6.0,
        "tests/test_beta.py::test_mid": 4.0,  # a repeated testcase adds up
        "tests/test_gamma.py": 0.0,
    }
    assert times.wall == 12.5
    assert test_times.by_module(times.tests) == {
        "tests/test_alpha.py": 6.5,
        "tests/test_beta.py": 4.0,
        "tests/test_gamma.py": 0.0,
    }


def test_the_summary_lists_the_slowest_with_their_shares(report: Path) -> None:
    text = test_times.render(test_times.read_times(report), "ubuntu-latest", top=2)
    assert text.startswith("## Test times (ubuntu-latest)")
    assert "4 tests took 0.2 min (10 s) in total; the pytest session took 0.2 min." in text
    assert "### The 2 slowest tests of 4 (95.2 % of the total)" in text
    assert "| 1 | ` tests/test_alpha.py::TestGroup::test_slow[a\\|b] ` | 6.00 | 57.1 % |" in text
    assert "| 2 | ` tests/test_beta.py::test_mid ` | 4.00 | 38.1 % |" in text
    assert "### The 2 slowest modules of 3 (100.0 % of the total)" in text
    assert "| 1 | ` tests/test_alpha.py ` | 6.50 | 61.9 % |" in text
    assert "test_fast" not in text


def test_main_appends_to_the_job_summary(
    report: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    summary = tmp_path / "summary.md"
    summary.write_text("before\n", encoding="utf-8")
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(summary))
    assert test_times.main(["--report", str(report), "--label", "macos-latest"]) == 0
    written = summary.read_text(encoding="utf-8")
    assert written.startswith("before\n## Test times (macos-latest)")
    assert written.count("| 1 |") == 2


@pytest.mark.parametrize("content", [None, "not xml", "<testsuites></testsuites>"])
def test_an_unreadable_or_empty_report(tmp_path: Path, content: str | None, capsys) -> None:
    path = tmp_path / "pytest-junit.xml"
    if content is not None:
        path.write_text(content, encoding="utf-8")
    code = test_times.main(["--report", str(path)])
    if content == "<testsuites></testsuites>":
        assert code == 0 and "0 tests took 0.0 min" in capsys.readouterr().out
    else:
        assert code == 2 and "cannot read" in capsys.readouterr().err


@pytest.mark.parametrize(
    ("classname", "name"),
    [
        ("tests.test_alpha", "test_runs"),
        ("tests.test_alpha.TestGroup", "test_x[1-2]"),
        ("tests.unit.test_beta.TestA.TestB", "test_y"),
        ("", "tests.test_gamma"),
        ("conftest", "test_z"),
    ],
)
def test_node_ids_agree_with_the_skip_budget(classname: str, name: str) -> None:
    """The two scripts must name a test the same way, so their reports can be read together."""
    check_skips = _load("check_skips")
    assert test_times.node_id(classname, name) == check_skips.node_id(classname, name)


class _MacOS:
    """The commands of macOS, with the text the runner's own tools print."""

    swap = "total = 1024.00M  used = 12.50M  free = 1011.50M  (encrypted)"

    def __call__(self, *command: str) -> str:
        return {
            "sysctl -n machdep.cpu.brand_string": "Apple M1 (Virtual)",
            "sysctl -n hw.memsize": str(7 * 2**30),
            "sysctl -n vm.swapusage": self.swap,
            "memory_pressure": "Swap I/O:\nSystem-wide memory free percentage: 62%",
            "vm_stat": (
                "Mach Virtual Memory Statistics: (page size of 16384 bytes)\n"
                "Pages free:                               3950.\n"
                "Decompressions:                         196608.\n"
                "Pages occupied by compressor:            65536.\n"
                "Swapins:                                     0.\n"
                "Swapouts:                               131072."
            ),
        }[" ".join(command)]


@pytest.fixture
def runner_folder(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setenv(test_times.REPORT_ENV, str(tmp_path / "runner"))
    monkeypatch.setenv("ImageOS", "macos26")
    monkeypatch.setenv("ImageVersion", "20261207.0551.1")
    monkeypatch.delenv("GITHUB_STEP_SUMMARY", raising=False)
    return tmp_path / "runner"


def test_the_runner_report_reads_this_machine(runner_folder: Path, capsys) -> None:
    """On each system the tests run on, every value is read from the system itself."""
    assert test_times.main(["--machine", "--label", "a leg"]) == 0
    text = capsys.readouterr().out
    assert text.startswith("## Runner (a leg)")
    assert "| Runner image | macos26 20261207.0551.1 |" in text
    facts = test_times.machine()
    assert list(facts) == [
        "Processor",
        "Logical cores",
        "Physical memory",
        "Operating system",
        "Runner image",
    ]
    assert test_times.UNKNOWN not in facts.values(), facts
    assert float(facts["Physical memory"].removesuffix(" GiB")) > 1, facts
    # The memory figures are those of macOS, and only there.
    figures = test_times.pressure()
    assert bool(figures) == (sys.platform == "darwin")
    assert test_times.UNKNOWN not in figures.values(), figures


def test_the_summary_puts_the_machine_and_the_peaks_beside_the_times(
    report: Path, runner_folder: Path, monkeypatch: pytest.MonkeyPatch, capsys
) -> None:
    commands = _MacOS()
    runner_folder.mkdir()
    earlier = json.dumps({"process": "process 9 of 9", "peak_bytes": 2**30})
    (runner_folder / "peak-9.json").write_text(earlier, encoding="utf-8")
    monkeypatch.setattr(test_times.sys, "platform", "darwin")
    monkeypatch.setattr(test_times, "_output", commands)
    assert test_times.main(["--machine", "--label", "macos-latest"]) == 0
    text = capsys.readouterr().out
    assert "| Processor | Apple M1 (Virtual) |" in text
    assert "| Physical memory | 7.00 GiB |" in text
    assert "| Held by the compressor | 1.00 GiB |" in text
    assert "| Read back from the compressor since the start | 3.00 GiB |" in text

    commands.swap = "total = 4096.00M  used = 3000.00M  free = 1096.00M  (encrypted)"
    for number, peak in ((10, 2**30), (2, 3 * 2**30), (1, None)):
        entry = {"process": f"process {number} of 10", "peak_bytes": peak}
        (runner_folder / f"peak-{number}.json").write_text(json.dumps(entry), encoding="utf-8")
    (runner_folder / "peak-0.json").write_text("cut sho", encoding="utf-8")
    assert test_times.main(["--report", str(report), "--label", "macos-latest"]) == 0
    text = capsys.readouterr().out
    assert (
        "| Swap (`vm.swapusage`) | total = 1024.00M  used = 12.50M  free = 1011.50M  (encrypted) "
        "| total = 4096.00M  used = 3000.00M  free = 1096.00M  (encrypted) |"
    ) in text
    assert "| Free memory (`memory_pressure`) | 62% | 62% |" in text
    assert "| Written to swap since the start | 2.00 GiB | 2.00 GiB |" in text
    assert "| peak-0 | not known |\n| process 1 of 10 | not known |\n" in text
    assert "process 9 of 9" not in text, "the summary holds the peaks of an earlier run"
    assert "| process 2 of 10 | 3.00 GiB |\n| process 10 of 10 | 1.00 GiB |\n" in text
    assert text.index("## Runner (macos-latest)") < text.index("## Test times (macos-latest)")


def test_a_value_that_cannot_be_read_loses_neither_the_others_nor_the_times(
    report: Path, runner_folder: Path, monkeypatch: pytest.MonkeyPatch, capsys
) -> None:
    def fails(*command: str) -> str:
        raise FileNotFoundError(command[0])

    monkeypatch.setattr(test_times.sys, "platform", "darwin")
    monkeypatch.setattr(test_times, "_output", fails)
    assert test_times.main(["--report", str(report)]) == 0
    text = capsys.readouterr().out
    assert "| Processor | not known |" in text and "| Logical cores | not known |" not in text
    assert "| Swap (`vm.swapusage`) | not known | not known |" in text
    assert "| none reported | not known |" in text and "## Test times" in text

    monkeypatch.setattr(test_times, "machine", fails)  # an error of the section itself
    assert test_times.main(["--report", str(report)]) == 0
    done = capsys.readouterr()
    assert "the runner report is not whole" in done.err and "## Test times" in done.out


def test_without_the_folder_the_summary_holds_the_times_alone(
    report: Path, runner_folder: Path, monkeypatch: pytest.MonkeyPatch, capsys
) -> None:
    monkeypatch.delenv(test_times.REPORT_ENV)
    assert test_times.main(["--report", str(report)]) == 0
    assert "## Runner" not in capsys.readouterr().out


def test_imports_the_standard_library_only() -> None:
    tree = ast.parse((SCRIPTS / "test_times.py").read_text(encoding="utf-8"))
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
    assert names <= set(sys.stdlib_module_names) | {"__future__"}, names


def test_each_leg_uploads_its_report_and_summarizes_it() -> None:
    """Every leg uploads the skip budget's report and writes the summary, also after a red run,
    and neither step can change the leg's result."""
    job = yaml.safe_load((REPO / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8"))
    steps = job["jobs"]["test"]["steps"]
    names = [step.get("name") for step in steps]
    ran = "steps.pytest.outcome == 'success' || steps.pytest.outcome == 'failure'"

    summary = steps[names.index("Summarize the test times")]
    assert summary["run"].strip() == (
        'python scripts/test_times.py --report "$RUNNER_TEMP/pytest-junit.xml" --label "$LEG"'
    )
    assert summary["env"]["LEG"] == "${{ matrix.os }}"

    upload = steps[names.index("Upload the test report")]
    assert upload["uses"].startswith("actions/upload-artifact@")
    assert upload["with"] == {
        "name": "test-report-${{ matrix.os }}",
        "path": "${{ runner.temp }}/pytest-junit.xml",
        "if-no-files-found": "warn",
        "retention-days": 14,
    }
    for step in (summary, upload):
        assert step["if"] == f"${{{{ !cancelled() && ({ran}) }}}}"
        assert step["continue-on-error"] is True
        assert "runner.os" not in step["if"]  # all three legs
        assert names.index(step["name"]) > names.index("Run tests")


def test_each_leg_states_its_machine_before_the_tests_and_changes_no_result() -> None:
    job = yaml.safe_load((REPO / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8"))
    steps = job["jobs"]["test"]["steps"]
    names = [step.get("name") for step in steps]
    machine = steps[names.index("State the runner's machine")]
    assert machine["run"] == 'python scripts/test_times.py --machine --label "$LEG"'
    assert machine["env"]["LEG"] == "${{ matrix.os }}"
    assert machine["continue-on-error"] is True
    assert machine["if"] == "needs.reuse.outputs.verdict != 'reuse'"  # all three legs
    assert names.index("State the runner's machine") < names.index("Run tests")
    # One folder: the figures before the tests, the peak of each pytest process, the summary.
    for name in ("State the runner's machine", "Run tests", "Summarize the test times"):
        folder = steps[names.index(name)]["env"][test_times.REPORT_ENV]
        assert folder == "${{ runner.temp }}/runner-report", name
