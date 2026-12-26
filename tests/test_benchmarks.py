# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""The benchmark suite and its comparison job (#722, ADR-0078).

These tests check the parts that decide a verdict -- the ratio, the limit, the gate, the
noise spread -- on recorded numbers, so they are exact and fast; they do not time anything.
One smoke test runs every default case once at the small size, so a case that no longer
matches the API fails here and not first in the comparison job.
"""

from __future__ import annotations

import contextlib
import errno
import json
import os
import signal
import subprocess
import sys
import time
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "benchmarks"))

import bench  # noqa: E402
from cases import CASES, SIZES  # noqa: E402

WORKFLOW = ROOT / ".github" / "workflows" / "benchmarks.yml"


def _rec(time_s: float, peak: int = 4 << 20, **extra) -> dict:
    return {"time_s": time_s, "first_call_s": time_s, "peak_py_bytes": peak, **extra}


def _result(base: dict, head: dict) -> dict:
    return {"group": "default", "sides": {"base": base, "head": head}}


def test_every_operation_of_the_issue_has_a_case_at_two_sizes() -> None:
    assert set(CASES) == {
        "spot_finding", "extraction", "background", "photobleach", "leakage_alpha", "gamma",
        "histogram", "cross_correlation", "cloud", "transition_density", "dwell_times",
        "project_open", "project_save", "project_export", "trace_display", "idealize_sidecar",
    }  # fmt: skip
    assert len(SIZES) == 2
    assert {c.group for c in CASES.values()} == {"default", "gui", "sidecar"}
    assert CASES["trace_display"].group == "gui"
    assert CASES["idealize_sidecar"].group == "sidecar"


def test_a_slower_gated_case_fails_and_names_the_operation() -> None:
    lines, failures = bench.compare(
        _result({"photobleach/small": _rec(0.010)}, {"photobleach/small": _rec(0.016)}),
        "base", "head", 1.5,
    )  # fmt: skip
    assert failures == ["photobleach/small: time 1.60x base (limit 1.5x)"]
    assert "FAIL: slower" in lines[-1]


def test_a_case_inside_the_limit_passes() -> None:
    _, failures = bench.compare(
        _result({"histogram/large": _rec(0.010)}, {"histogram/large": _rec(0.0149)}),
        "base", "head", 1.5,
    )  # fmt: skip
    assert failures == []


def test_more_peak_memory_fails_and_a_tiny_peak_only_reports() -> None:
    base = {"cloud/small": _rec(0.1, 4 << 20), "gamma/small": _rec(0.1, 10_000)}
    head = {"cloud/small": _rec(0.1, 7 << 20), "gamma/small": _rec(0.1, 100_000)}
    _, failures = bench.compare(_result(base, head), "base", "head", 1.5)
    assert failures == ["cloud/small: peak memory 1.75x base (limit 1.5x)"]


def test_a_head_peak_above_the_floor_is_gated_when_the_base_peak_is_below_it() -> None:
    # A base under 1 MiB must not hide a large head peak (CodeRabbit on #837).
    base = {"cloud/small": _rec(0.1, 900 << 10), "gamma/small": _rec(0.1, 512 << 10)}
    head = {"cloud/small": _rec(0.1, 45 << 20), "gamma/small": _rec(0.1, 1200 << 10)}
    _, failures = bench.compare(_result(base, head), "base", "head", 1.5)
    assert failures == ["cloud/small: peak memory 45.00x base (base counted as 1 MiB) (limit 1.5x)"]


def test_the_sidecar_case_gates_on_the_peak_rss_of_the_fitting_process() -> None:
    # The fit runs in a child process, where tracemalloc sees nothing (Codex on #837).
    base = {"idealize_sidecar/small": _rec(1.0, 60_000, peak_child_rss_bytes=100 << 20)}
    head = {"idealize_sidecar/small": _rec(1.0, 60_000, peak_child_rss_bytes=160 << 20)}
    result = {"group": "sidecar", "sides": {"base": base, "head": head}}
    _, failures = bench.compare(result, "base", "head", 1.5)
    assert failures == ["idealize_sidecar/small: peak memory 1.60x base (limit 1.5x)"]


def test_an_ungated_case_reports_and_never_fails(monkeypatch) -> None:
    from dataclasses import replace

    monkeypatch.setitem(CASES, "cloud", replace(CASES["cloud"], gate=False))
    lines, failures = bench.compare(
        _result({"cloud/small": _rec(0.1)}, {"cloud/small": _rec(1.0)}), "base", "head", 1.5
    )
    assert failures == []
    assert "reports only" in lines[-1]


def test_a_head_error_fails_and_a_base_error_is_not_compared() -> None:
    base = {"gamma/small": {"error": "TypeError: x"}, "dwell_times/small": _rec(0.1)}
    head = {"gamma/small": _rec(0.1), "dwell_times/small": {"error": "KeyError: 0"}}
    lines, failures = bench.compare(_result(base, head), "base", "head", 1.5)
    assert failures == ["dwell_times/small: head failed to run (KeyError: 0)"]
    assert any("gamma/small" in line and "not compared" in line for line in lines)


def test_compare_exits_1_on_a_regression_and_writes_the_table(tmp_path: Path) -> None:
    result = tmp_path / "r.json"
    result.write_text(
        json.dumps(_result({"cloud/small": _rec(0.1)}, {"cloud/small": _rec(0.2)})), "utf-8"
    )
    summary = tmp_path / "summary.md"
    assert bench.main(["compare", str(result), "--summary", str(summary)]) == 1
    text = summary.read_text("utf-8")
    assert "| cloud/small | 100.000 ms | 200.000 ms | 2.00 |" in text


def test_noise_spread_and_the_cases_too_noisy_for_the_gate() -> None:
    sides = {
        f"run{i}": {"histogram/small": _rec(0.010 + 0.0001 * i), "cloud/small": _rec(0.1 * i)}
        for i in range(1, 11)
    }
    lines, noisy = bench.noise({"group": "default", "sides": sides})
    assert noisy == ["cloud/small"]
    assert any(line.startswith("| histogram/small | 10 |") and "| yes |" in line for line in lines)


def test_merge_takes_the_minimum_over_rounds_and_a_failed_round_fails() -> None:
    merged = bench._merge([_rec(0.3), _rec(0.2), _rec(0.25)])
    assert merged["time_s"] == 0.2
    assert merged["rounds_time_s"] == [0.3, 0.2, 0.25]
    assert bench._merge([_rec(0.3), {"error": "x"}, _rec(0.2)]) == {"error": "x"}
    assert bench._merge([{"error": "a"}, {"error": "b"}]) == {"error": "b"}


def test_sides_and_the_noise_copies() -> None:
    assert bench.expand_sides(["base=a/src", "head=b/src"]) == {"base": "a/src", "head": "b/src"}
    assert bench.expand_sides(["run=s"], copies=3) == {"run1": "s", "run2": "s", "run3": "s"}


def test_one_refuses_a_tree_that_tether_was_not_imported_from(tmp_path: Path) -> None:
    # An empty tree: tether then comes from the installed copy, and comparing that copy
    # with itself would pass every time.
    proc = subprocess.run(
        [sys.executable, str(ROOT / "benchmarks" / "bench.py"), "one", "--src", str(tmp_path),
         "--case", "histogram", "--size", "small"],
        capture_output=True, text=True, check=False,
    )  # fmt: skip
    assert proc.returncode == 1
    assert "not " + str(tmp_path.resolve()) in json.loads(proc.stdout)["error"]


def test_a_hanging_child_gives_a_timed_out_error_record() -> None:
    # A case that hangs must name itself in the table, not run into the job's limit (#875).
    record = bench.run_child([sys.executable, "-c", "import time; time.sleep(60)"], timeout=1)
    assert record == {"error": "timed out after 1 s"}
    lines, failures = bench.compare(
        _result({"cloud/small": _rec(0.1)}, {"cloud/small": bench._merge([record])}),
        "base", "head", 1.5,
    )  # fmt: skip
    assert failures == ["cloud/small: head failed to run (timed out after 1 s)"]


@pytest.mark.skipif(sys.platform == "win32", reason="process groups are POSIX; the job is Linux")
def test_a_timeout_also_stops_what_the_child_started() -> None:
    # The sidecar fit runs in a grandchild that inherits the output pipe; left alive, it
    # would keep the timed-out call waiting until it finished.
    code = (
        "import subprocess, sys, time; "
        "subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)']); "
        "time.sleep(60)"
    )
    start = time.monotonic()
    assert bench.run_child([sys.executable, "-c", code], timeout=1) == {
        "error": "timed out after 1 s"
    }
    assert time.monotonic() - start < 8  # without the group kill: 1 s + the 10 s drain


def _gone(pid: int) -> bool:
    """Whether ``pid`` no longer runs; a zombie waiting for its reaper counts as gone."""
    out = subprocess.run(
        ["ps", "-o", "stat=", "-p", str(pid)], capture_output=True, text=True, check=False
    ).stdout.strip()
    return not out or out.startswith("Z")


@pytest.mark.skipif(sys.platform == "win32", reason="process groups are POSIX; the job is Linux")
def test_an_interrupt_also_stops_the_child_and_what_it_started(monkeypatch, tmp_path) -> None:
    # Ctrl+C reaches only the runner, because the child has its own session; without the
    # group kill the measurement and its grandchild run on after the runner exits (#1098).
    pid_file = tmp_path / "pids"
    code = (
        "import os, subprocess, sys, time; "
        "g = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)']); "
        f"open({str(pid_file)!r}, 'w').write(f'{{os.getpid()}} {{g.pid}}'); "
        "time.sleep(60)"
    )
    real_popen = subprocess.Popen
    started: list[subprocess.Popen] = []

    class Interrupted(real_popen):  # type: ignore[misc, valid-type]
        def communicate(self, *args, **kwargs):
            if not started:  # the first call is run_child's own wait: interrupt it
                started.append(self)
                deadline = time.monotonic() + 20
                while not (pid_file.exists() and " " in pid_file.read_text("utf-8")):
                    assert time.monotonic() < deadline, "the child never started its grandchild"
                    time.sleep(0.05)
                raise KeyboardInterrupt
            return super().communicate(*args, **kwargs)

    monkeypatch.setattr(subprocess, "Popen", Interrupted)
    child, grandchild = (0, 0)
    try:
        with pytest.raises(KeyboardInterrupt):
            bench.run_child([sys.executable, "-c", code], timeout=60)
        child, grandchild = map(int, pid_file.read_text("utf-8").split())
        assert started[0].returncode is not None  # reaped, not left as a zombie
        deadline = time.monotonic() + 5
        while not (_gone(child) and _gone(grandchild)) and time.monotonic() < deadline:
            time.sleep(0.05)
        assert _gone(child) and _gone(grandchild)
    finally:  # a failing run must not leave sixty-second sleepers behind
        if started:
            with contextlib.suppress(ProcessLookupError, PermissionError):
                os.killpg(started[0].pid, signal.SIGKILL)


def test_a_persistent_communication_error_is_re_raised_after_reaping(monkeypatch) -> None:
    failure = OSError("pipe read failed")
    attempts = []
    real_popen = subprocess.Popen

    class BrokenPipe(real_popen):  # type: ignore[misc, valid-type]
        def communicate(self, *args, **kwargs):
            attempts.append(self)
            raise failure

    monkeypatch.setattr(subprocess, "Popen", BrokenPipe)
    with pytest.raises(OSError) as caught:
        bench.run_child([sys.executable, "-c", "pass"])
    returncode = attempts[0].returncode
    attempts[0].wait(timeout=5)
    assert caught.value is failure
    assert len(attempts) == 1
    assert returncode is not None


def _eperm(pgid: int, sig: int) -> None:
    """``os.killpg`` as macOS answers it for a group whose only member exited unreaped."""
    raise PermissionError(errno.EPERM, os.strerror(errno.EPERM))


@pytest.mark.skipif(sys.platform == "win32", reason="process groups are POSIX; the job is Linux")
def test_the_error_is_re_raised_when_the_exited_childs_group_answers_eperm(monkeypatch) -> None:
    # Under load the child has already exited when the read fails; macOS then refuses the
    # group kill with EPERM, which must not replace the error run_child re-raises (#2008).
    failure = OSError("pipe read failed")
    attempts = []
    real_popen = subprocess.Popen

    class ExitedThenBroken(real_popen):  # type: ignore[misc, valid-type]
        def communicate(self, *args, **kwargs):
            if attempts:  # the ps calls of _gone below, not run_child's own wait
                return super().communicate(*args, **kwargs)
            attempts.append(self)
            deadline = time.monotonic() + 20
            while not _gone(self.pid):  # exited, and left unreaped: a zombie
                assert time.monotonic() < deadline, "the child never exited"
                time.sleep(0.05)
            raise failure

    monkeypatch.setattr(subprocess, "Popen", ExitedThenBroken)
    monkeypatch.setattr(os, "killpg", _eperm)
    with pytest.raises(OSError) as caught:
        bench.run_child([sys.executable, "-c", "pass"])
    assert caught.value is failure
    assert attempts[0].returncode is not None


@pytest.mark.skipif(sys.platform == "win32", reason="process groups are POSIX; the job is Linux")
def test_eperm_from_the_group_of_a_running_child_is_raised(monkeypatch) -> None:
    # The child still runs, so EPERM is a real permission problem and is not hidden; the
    # original error stays attached to it, and the child itself is still killed and reaped.
    failure = OSError("pipe read failed")
    attempts = []
    real_popen = subprocess.Popen

    class Broken(real_popen):  # type: ignore[misc, valid-type]
        def communicate(self, *args, **kwargs):
            attempts.append(self)
            raise failure

    monkeypatch.setattr(subprocess, "Popen", Broken)
    monkeypatch.setattr(os, "killpg", _eperm)
    start = time.monotonic()
    try:
        with pytest.raises(PermissionError) as caught:
            bench.run_child([sys.executable, "-c", "import time; time.sleep(60)"])
        assert time.monotonic() - start < 20  # not left to sleep out its sixty seconds
        assert caught.value.__context__ is failure
        assert attempts[0].returncode is not None
    finally:  # a failing run must not leave a sixty-second sleeper behind
        if attempts and attempts[0].returncode is None:
            attempts[0].kill()
            attempts[0].wait(timeout=5)


def test_a_timed_out_case_is_not_run_again_on_the_same_tree(monkeypatch, tmp_path) -> None:
    # Three rounds of a hanging head would cost 3 timeouts per size; one is enough (#875).
    calls: list[str] = []

    def child(src: str, case: str, size: str, repeats: int, timeout: float) -> dict:
        calls.append(src)
        return {"error": f"timed out after {timeout:g} s"} if src == "h" else _rec(0.1)

    monkeypatch.setattr(bench, "_child", child)
    out = tmp_path / "r.json"
    common = ["--cases", "histogram", "--sizes", "small", "--timeout", "7", "--out", str(out)]
    assert bench.main(["run", "--side", "base=b", "--side", "head=h", *common]) == 0
    assert calls.count("b") == 3 and calls.count("h") == 1
    head = json.loads(out.read_text("utf-8"))["sides"]["head"]["histogram/small"]
    assert head == {"error": "timed out after 7 s"}
    calls.clear()  # the noise run: ten copies of one tree time out once in all
    assert bench.main(["run", "--side", "run=h", "--copies", "10", "--rounds", "1", *common]) == 0
    assert calls == ["h"]


def test_a_child_that_prints_no_record_reports_its_exit_status() -> None:
    record = bench.run_child([sys.executable, "-c", "import sys; sys.exit('boom')"])
    assert record == {"error": "exit 1: boom"}


def test_the_sidecar_case_seeds_the_fit(monkeypatch, tmp_path: Path) -> None:
    # Unseeded, tMAVEN starts from OS entropy and base and head can fit different models (#875).
    import cases

    import tether.idealize.driver as driver

    calls: list[dict] = []
    monkeypatch.setattr(driver, "run_vbfret", lambda smd, **kw: calls.append(kw))
    fn, _ = CASES["idealize_sidecar"].setup("small", tmp_path)
    fn()
    assert calls[0]["seed"] == cases._SEED


@pytest.mark.parametrize("name", [n for n, c in CASES.items() if c.group == "default"])
def test_each_default_case_runs_at_the_small_size(name: str) -> None:
    record = bench.measure(name, "small", repeats=1)
    assert record["time_s"] > 0.0
    assert record["peak_py_bytes"] > 0
    if name == "extraction":
        assert record["tether_bytes"] > 0


@pytest.mark.gui
def test_the_gui_case_runs_offscreen(qapp) -> None:
    pytest.importorskip("pyqtgraph")
    try:
        assert bench.measure("trace_display", "small", repeats=1)["time_s"] > 0.0
    finally:
        # The case leaves its window shown, which would keep the focus in later tests (#2190).
        for window in qapp.topLevelWidgets():
            if window.isVisible():
                window.close()


def test_the_job_runs_only_for_source_changes_and_compares_base_with_head() -> None:
    workflow = yaml.safe_load(WORKFLOW.read_text("utf-8"))
    on = workflow[True]  # PyYAML reads the bare `on:` key as True
    assert set(on) == {"pull_request", "workflow_dispatch"}
    assert on["pull_request"] == {"paths": ["src/tether/**"]}
    assert workflow["permissions"] == {"contents": "read"}
    text = WORKFLOW.read_text("utf-8")
    assert 'git merge-base "$BASE_SHA" HEAD' in text
    assert '--side base="$RUNNER_TEMP/base/src" --side head="$head"' in text
    assert 'head="$GITHUB_WORKSPACE/src"' in text
    # Assigned, then exported: `export X="$(...)"` would hide a failed lookup (SC2155, #875).
    assert "export TETHER_SIDECAR_PYTHON=" not in text
    assert "\n          export TETHER_SIDECAR_PYTHON\n" in text
    checkout = workflow["jobs"]["bench"]["steps"][0]
    assert checkout["with"]["ref"] == "${{ github.event.pull_request.head.sha || github.sha }}"
    for job in workflow["jobs"].values():
        for step in job["steps"]:
            uses = step.get("uses", "")
            if uses and not uses.startswith("./"):
                assert len(uses.split("@")[1].split()[0]) == 40, uses


def test_the_job_is_not_a_required_context() -> None:
    release = yaml.safe_load((ROOT / ".github" / "workflows" / "release.yml").read_text("utf-8"))
    assert "benchmarks" not in release["env"]["REQUIRED_CONTEXTS"]
