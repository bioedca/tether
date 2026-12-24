# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""What ``tests/conftest.py`` does between two tests of a session (#2118).

It lets the garbage collector read the session's heap only there, it hides a modal window that
a test left open, it takes the keyboard focus from a hidden window, and it deletes what the
test scheduled for deletion (#2095). It also runs the pytest-xdist workers of a session in
shifts where the job asks, and it gives each numeric library one thread in those workers.

Each test here runs pytest on a small directory that holds a copy of that file, so the hook
is the one every session loads, and the checks do not depend on what this session holds. In
each inner module the tests run in the order written, in one process. The modules of the
collector checks turn automatic collection off, so a pass is one that the hook or the test
itself asked for.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

_CONFTEST = Path(__file__).resolve().parent / "conftest.py"

_HEAD = """
import gc
import weakref

import conftest

gc.disable()
FULL_PASSES = []


def _count(phase, info):
    if phase == "start" and info["generation"] == 2:
        FULL_PASSES.append(1)


gc.callbacks.append(_count)


class Thing:
    def __init__(self):
        self.me = self  # a reference cycle: only the cyclic collector frees it


KEPT, DROPPED, SEEN = [], [], []
"""

_DURING_A_TEST = (
    _HEAD
    + """

def test_1_leaves_a_cycle_alive():
    KEPT.append(Thing())
    assert any(found is KEPT[0] for found in gc.get_objects())


def test_2_the_collector_does_not_see_what_test_1_left():
    assert not any(found is KEPT[0] for found in gc.get_objects())
    assert KEPT[0].me is KEPT[0]
    # A pass that this test asks for frees what this test made, as it did before.
    mine = weakref.ref(Thing())
    assert mine() is not None
    gc.collect()
    assert mine() is None


def test_3_a_test_that_unfreezes_sees_all_of_it_again():
    gc.unfreeze()
    assert any(found is KEPT[0] for found in gc.get_objects())
"""
)

_BETWEEN_TESTS = (
    _HEAD
    + """

def test_1_leaves_one_cycle_alive_and_drops_another():
    KEPT.append(Thing())
    DROPPED.append(weakref.ref(KEPT[0]))
    DROPPED.append(weakref.ref(Thing()))
    assert DROPPED[1]() is not None
    conftest._FullPass.took = 0.0  # a pass over the whole heap is due after this test


def test_2_the_dropped_cycle_is_freed_and_this_test_drops_the_one_test_1_kept():
    assert DROPPED[1]() is None
    KEPT.clear()
    # A pass in this test cannot free it: it is part of the heap that test 1 left.
    gc.collect()
    assert DROPPED[0]() is not None
    conftest._FullPass.took = 0.0  # the next pass over the whole heap is due


def test_3_a_cycle_that_became_garbage_after_its_test_is_freed_by_the_next_pass():
    assert DROPPED[0]() is None
"""
)

_BEFORE_THE_FIRST_TEST = (
    _HEAD
    + """

def test_1_a_pass_ran_before_the_first_test_of_the_process():
    assert len(FULL_PASSES) == 1
    SEEN.append(len(FULL_PASSES))
    conftest._FullPass.took = 3600.0  # no pass is due after this test


def test_2_no_pass_ran_before_a_later_test():
    assert len(FULL_PASSES) == SEEN[0]


def test_3_nor_before_this_one():
    assert len(FULL_PASSES) == SEEN[0]
"""
)

_NOT_AT_ONCE = (
    _HEAD
    + """
import time


def test_1_ends_with_a_long_pass_just_done():
    conftest._FullPass.ended = time.monotonic()
    conftest._FullPass.took = 3600.0
    SEEN.append(len(FULL_PASSES))


def test_2_no_pass_followed_test_1_and_one_is_due_again():
    assert len(FULL_PASSES) == SEEN[0]
    conftest._FullPass.took = 0.0
    SEEN.append(len(FULL_PASSES))


def test_3_a_pass_followed_test_2():
    assert len(FULL_PASSES) == SEEN[1] + 1
"""
)

_WHEN_ENOUGH_IS_LEFT = (
    _HEAD
    + """
import time


def _waited(times_its_length, kept):
    # The last pass took 10 s, ended that many times as long ago and kept that many objects.
    conftest._FullPass.took = 10.0
    conftest._FullPass.ended = time.monotonic() - 10.0 * times_its_length
    conftest._FullPass.kept, conftest._FullPass.left = kept, 0
    SEEN.append(len(FULL_PASSES))


def test_1_leaves_little_beside_what_the_last_pass_kept():
    _waited(10, kept=10**9)


def test_2_no_pass_followed_and_this_test_leaves_a_quarter():
    assert len(FULL_PASSES) == SEEN[-1]
    _waited(10, kept=4000)
    KEPT.extend(Thing() for _ in range(1000))


def test_3_a_pass_followed_and_this_test_leaves_a_quarter_too_early():
    assert len(FULL_PASSES) == SEEN[-1] + 1
    _waited(3, kept=4000)
    KEPT.extend(Thing() for _ in range(1000))


def test_4_no_pass_followed_and_this_test_leaves_little_after_a_long_wait():
    assert len(FULL_PASSES) == SEEN[-1]
    _waited(100, kept=10**9)


def test_5_a_pass_followed():
    assert len(FULL_PASSES) == SEEN[-1] + 1
"""
)

_A_MODAL_WINDOW_LEFT_OPEN = """
import shiboken6
from PySide6 import QtWidgets

APP = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
KEPT = []


def test_1_leaves_a_modal_window_open():
    main = QtWidgets.QMainWindow()
    dialog = QtWidgets.QDialog(main)
    dialog.setModal(True)
    dialog.open()
    main.close()
    KEPT.extend([main, dialog])
    assert APP.activeModalWidget() is dialog


def test_2_no_modal_window_is_active_and_the_window_was_not_deleted():
    assert APP.activeModalWidget() is None
    assert shiboken6.isValid(KEPT[1])
    assert not KEPT[1].isVisible()
    KEPT[1].open()  # one window over another: both are hidden
    over = QtWidgets.QDialog(KEPT[1])
    over.setModal(True)
    over.open()
    KEPT.append(over)
    assert APP.activeModalWidget() is over


def test_3_no_modal_window_is_active_again():
    assert APP.activeModalWidget() is None
    assert all(shiboken6.isValid(kept) for kept in KEPT)
"""

_A_WIDGET_SCHEDULED_FOR_DELETION = """
import shiboken6
from PySide6 import QtWidgets

APP = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
KEPT = []


def test_1_schedules_one_of_two_widgets_for_deletion():
    KEPT.extend([QtWidgets.QWidget(), QtWidgets.QWidget()])
    KEPT[0].deleteLater()
    APP.processEvents()
    assert shiboken6.isValid(KEPT[0])  # no event loop has run, so Qt has not deleted it


def test_2_only_that_widget_is_gone():
    assert [shiboken6.isValid(kept) for kept in KEPT] == [False, True]
"""

_A_HIDDEN_WINDOW_WITH_THE_FOCUS = """
import shiboken6
from PySide6 import QtWidgets

APP = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
KEPT = []


def _open():
    window = QtWidgets.QDialog()
    field = QtWidgets.QLineEdit(window)
    window.show()
    window.activateWindow()
    KEPT.append((window, field))
    return window, field


def test_1_closes_a_window_before_qt_has_activated_it():
    window, field = _open()
    window.hide()
    APP.processEvents()
    assert not window.isVisible()
    assert APP.focusWidget() is field


def test_2_the_hidden_window_has_not_kept_the_focus():
    assert APP.focusWidget() is None
    assert all(shiboken6.isValid(kept) for kept in KEPT[0])
    window, field = _open()
    field.setFocus()
    APP.processEvents()
    assert window.isVisible()
    assert APP.focusWidget() is field


def test_3_a_window_that_is_still_shown_has_kept_it():
    assert APP.focusWidget() is KEPT[1][1]
"""

#: A plugin of the controller: it writes the name of each worker that it starts, and of each
#: one that has ended.
_WORKERS_THAT_ENDED = """
from pathlib import Path

import pytest

STARTED = Path(__file__).with_name("started.txt")
ENDED = Path(__file__).with_name("ended.txt")


@pytest.hookimpl(optionalhook=True)
def pytest_xdist_newgateway(gateway):
    with STARTED.open("a", encoding="utf-8") as out:
        out.write(gateway.id + "\\n")


@pytest.hookimpl(optionalhook=True)
def pytest_testnodedown(node, error):
    with ENDED.open("a", encoding="utf-8") as out:
        out.write(node.gateway.id + "\\n")
"""

#: One module of the session in shifts. Each test writes its module and its worker.
_A_MODULE_IN_SHIFTS = """
import os
from pathlib import Path

import pytest

HERE = Path(__file__).parent
WORKER = os.environ["PYTEST_XDIST_WORKER"]
SHIFTS = os.environ.get("TETHER_TEST_SHIFTS")


@pytest.mark.parametrize("number", range(12))
def test_it(number):
    if SHIFTS and WORKER in ("gw2", "gw3"):  # the workers of the first shift have ended
        assert {"gw0", "gw1"} <= set((HERE / "ended.txt").read_text("utf-8").split())
    with (HERE / f"ran-{WORKER}.txt").open("a", encoding="utf-8") as out:
        out.write(f"{Path(__file__).stem} {number}\\n")
"""


def _run(tmp_path: Path, source: str) -> subprocess.CompletedProcess:
    (tmp_path / "conftest.py").write_bytes(_CONFTEST.read_bytes())
    (tmp_path / "pytest.ini").write_text("[pytest]\n", encoding="utf-8")
    (tmp_path / "test_inner.py").write_text(source, encoding="utf-8")
    cmd = [sys.executable, "-m", "pytest", "-p", "no:cacheprovider", "-q", str(tmp_path)]
    env = {**os.environ, "QT_QPA_PLATFORM": "offscreen"}
    return subprocess.run(cmd, cwd=tmp_path, env=env, capture_output=True, text=True, timeout=300)


@pytest.mark.parametrize(
    "source",
    [
        pytest.param(_DURING_A_TEST, id="a test does not read the heap of earlier tests"),
        pytest.param(_BETWEEN_TESTS, id="late garbage is freed between tests"),
        pytest.param(_BEFORE_THE_FIRST_TEST, id="the first test has a pass before it"),
        pytest.param(_NOT_AT_ONCE, id="a long pass is not repeated at once"),
    ],
)
def test_the_collector_reads_the_whole_heap_only_between_tests(tmp_path, source) -> None:
    proc = _run(tmp_path, source)
    assert proc.returncode == pytest.ExitCode.OK, proc.stdout + proc.stderr
    assert "3 passed" in proc.stdout


def test_a_pass_waits_until_the_tests_have_left_enough_objects(tmp_path) -> None:
    proc = _run(tmp_path, _WHEN_ENOUGH_IS_LEFT)
    assert proc.returncode == pytest.ExitCode.OK, proc.stdout + proc.stderr
    assert "5 passed" in proc.stdout


@pytest.mark.gui
def test_a_modal_window_that_a_test_left_open_is_hidden_and_not_deleted(tmp_path) -> None:
    proc = _run(tmp_path, _A_MODAL_WINDOW_LEFT_OPEN)
    assert proc.returncode == pytest.ExitCode.OK, proc.stdout + proc.stderr
    assert "3 passed" in proc.stdout


def test_a_hidden_window_does_not_keep_the_focus_for_the_next_test(tmp_path) -> None:
    proc = _run(tmp_path, _A_HIDDEN_WINDOW_WITH_THE_FOCUS)
    assert proc.returncode == pytest.ExitCode.OK, proc.stdout + proc.stderr
    assert "3 passed" in proc.stdout


@pytest.mark.gui
def test_a_widget_that_a_test_scheduled_for_deletion_is_gone_for_the_next_test(tmp_path) -> None:
    proc = _run(tmp_path, _A_WIDGET_SCHEDULED_FOR_DELETION)
    assert proc.returncode == pytest.ExitCode.OK, proc.stdout + proc.stderr
    assert "2 passed" in proc.stdout


def _ran(tmp_path: Path) -> dict[str, set[str]]:
    """The workers that ran the tests of each inner module."""
    ran: dict[str, set[str]] = {}
    for path in tmp_path.glob("ran-*.txt"):
        worker = path.stem.removeprefix("ran-")
        for line in path.read_text(encoding="utf-8").splitlines():
            ran.setdefault(line.split()[0], set()).add(worker)
    return ran


def _started(tmp_path: Path) -> list[str]:
    """The workers that the controller of the inner session started."""
    path = tmp_path / "started.txt"
    return path.read_text(encoding="utf-8").split() if path.exists() else []


#: The same for nine workers in three shifts: the second shift is gw3 to gw5 (#2122).
_A_MODULE_IN_THREE_SHIFTS = _A_MODULE_IN_SHIFTS.replace(
    '("gw2", "gw3")', '("gw3", "gw4", "gw5")'
).replace('{"gw0", "gw1"}', '{"gw0", "gw1", "gw2"}')


def _run_in_workers(
    tmp_path: Path,
    shifts: str,
    workers: int = 4,
    modules: str = "abcd",
    source: str = "",
    dist: str = "load",
) -> subprocess.CompletedProcess:
    (tmp_path / "conftest.py").write_bytes(_CONFTEST.read_bytes())
    (tmp_path / "pytest.ini").write_text("[pytest]\n", encoding="utf-8")
    (tmp_path / "ended_workers.py").write_text(_WORKERS_THAT_ENDED, encoding="utf-8")
    for name in modules:
        path = tmp_path / f"test_{name}.py"
        path.write_text(source or _A_MODULE_IN_SHIFTS, encoding="utf-8")
    cmd = [sys.executable, "-m", "pytest", "-p", "no:cacheprovider", "-p", "ended_workers", "-v"]
    cmd += ["-n", str(workers), "--dist", dist, "--max-worker-restart", "0", str(tmp_path)]
    env = {**os.environ, "TETHER_TEST_SHIFTS": shifts}
    return subprocess.run(cmd, cwd=tmp_path, env=env, capture_output=True, text=True, timeout=600)


def test_two_shifts_give_each_half_of_the_modules_to_its_own_workers(tmp_path) -> None:
    pytest.importorskip("xdist")
    proc = _run_in_workers(tmp_path, "2")
    assert proc.returncode == pytest.ExitCode.OK, proc.stdout + proc.stderr
    assert "48 passed" in proc.stdout
    assert "scheduling tests via LoadInShifts" in proc.stdout
    ran = _ran(tmp_path)
    # The modules in the order pytest collects them: every second one is in the same shift.
    assert ran["test_a"] | ran["test_c"] <= {"gw0", "gw1"}, ran
    assert ran["test_b"] | ran["test_d"] <= {"gw2", "gw3"}, ran
    lines = [
        line
        for path in tmp_path.glob("ran-*.txt")
        for line in path.read_text(encoding="utf-8").splitlines()
    ]
    assert sorted(lines) == sorted(f"test_{name} {n}" for name in "abcd" for n in range(12))


@pytest.mark.parametrize("modules", ["a", "ab"])
def test_fewer_modules_than_shifts_make_no_shift_larger(tmp_path, modules) -> None:
    """Nine workers in three shifts are three at a time, whatever the session collects (#2122)."""
    pytest.importorskip("xdist")
    assert '"gw5")' in _A_MODULE_IN_THREE_SHIFTS and '"gw2"}' in _A_MODULE_IN_THREE_SHIFTS
    proc = _run_in_workers(tmp_path, "3", 9, modules, _A_MODULE_IN_THREE_SHIFTS)
    assert proc.returncode == pytest.ExitCode.OK, proc.stdout + proc.stderr
    assert f"{12 * len(modules)} passed" in proc.stdout
    ran = _ran(tmp_path)
    assert ran["test_a"] <= {"gw0", "gw1", "gw2"}, ran
    assert ran.get("test_b", set()) <= {"gw3", "gw4", "gw5"}, ran
    lines = [
        line
        for path in tmp_path.glob("ran-*.txt")
        for line in path.read_text(encoding="utf-8").splitlines()
    ]
    assert sorted(lines) == sorted(f"test_{name} {n}" for name in modules for n in range(12))


def test_without_the_variable_the_scheduler_is_the_one_of_pytest_xdist(tmp_path) -> None:
    pytest.importorskip("xdist")
    proc = _run_in_workers(tmp_path, "")
    assert proc.returncode == pytest.ExitCode.OK, proc.stdout + proc.stderr
    assert "48 passed" in proc.stdout
    assert "scheduling tests via LoadScheduling" in proc.stdout


def test_a_number_of_shifts_that_is_no_number_stops_the_session(tmp_path) -> None:
    pytest.importorskip("xdist")
    proc = _run_in_workers(tmp_path, "two")
    assert proc.returncode != pytest.ExitCode.OK
    assert "TETHER_TEST_SHIFTS must be a whole number of shifts" in proc.stdout + proc.stderr
    # A worker that is interrupted while it imports Qt can leave a crash dump (#2231).
    assert _started(tmp_path) == []


def test_another_distribution_ignores_a_number_of_shifts_that_is_no_number(tmp_path) -> None:
    pytest.importorskip("xdist")
    proc = _run_in_workers(tmp_path, "two", workers=2, modules="a", dist="loadscope")
    assert proc.returncode == pytest.ExitCode.OK, proc.stdout + proc.stderr
    assert "12 passed" in proc.stdout
    assert _started(tmp_path) == ["gw0", "gw1"]


#: The variables that give each numeric library its number of threads.
_THREAD_COUNTS = ("OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS", "NUMBA_NUM_THREADS")

#: A test of the inner session. It writes the name of its worker and the value of each
#: variable in its process.
_THE_THREAD_COUNTS_OF_A_PROCESS = """
import json
import os
from pathlib import Path

import pytest

NAMES = ("OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS", "NUMBA_NUM_THREADS")
WORKER = os.environ.get("PYTEST_XDIST_WORKER", "none")


def pools():
    return []


@pytest.mark.parametrize("number", range(4))
def test_it(number):
    seen = {"set": {name: os.environ.get(name) for name in NAMES}, "pools": pools()}
    path = Path(__file__).with_name(f"threads-{WORKER}.json")
    path.write_text(json.dumps(seen), encoding="utf-8")
"""

#: The same, and it also writes the number of threads of each thread pool of its process
#: after a fit of the kind the ranker runs. NumPy is loaded before the fit, as in a session
#: of this repository, where a plugin loads it before ``conftest.py``.
_THE_THREAD_POOLS_OF_A_PROCESS = _THE_THREAD_COUNTS_OF_A_PROCESS.replace(
    """
def pools():
    return []
""",
    """
def pools():
    import numpy as np
    from sklearn.ensemble import HistGradientBoostingClassifier
    from threadpoolctl import threadpool_info

    rows = np.arange(24.0).reshape(12, 2)
    HistGradientBoostingClassifier(max_iter=2, min_samples_leaf=2).fit(rows, np.arange(12) % 2)
    return [[pool["user_api"], pool["prefix"], pool["num_threads"]] for pool in threadpool_info()]
""",
)


def _thread_counts(tmp_path: Path, source: str, workers: int, **already_set: str) -> list[dict]:
    """What each process that ran a test of an inner session wrote, with or without workers."""
    (tmp_path / "conftest.py").write_bytes(_CONFTEST.read_bytes())
    (tmp_path / "pytest.ini").write_text("[pytest]\n", encoding="utf-8")
    (tmp_path / "test_inner.py").write_text(source, encoding="utf-8")
    cmd = [sys.executable, "-m", "pytest", "-p", "no:cacheprovider", "-q"]
    if workers:
        cmd += ["-n", str(workers), "--dist", "load", "--max-worker-restart", "0"]
    cmd.append(str(tmp_path))
    # The session that runs this test can be a worker. The inner session is not that worker,
    # so it gets neither the thread counts nor the worker's name from it.
    env = {
        name: value
        for name, value in os.environ.items()
        if name not in _THREAD_COUNTS and not name.startswith("PYTEST_XDIST_")
    }
    env |= {"TETHER_TEST_SHIFTS": "", **already_set}
    proc = subprocess.run(cmd, cwd=tmp_path, env=env, capture_output=True, text=True, timeout=600)
    assert proc.returncode == pytest.ExitCode.OK, proc.stdout + proc.stderr
    assert "4 passed" in proc.stdout
    paths = sorted(tmp_path.glob("threads-*.json"))
    wrote = [path.stem.removeprefix("threads-") for path in paths]
    # With workers, only a worker ran a test. Without, the one process did.
    assert all(name.startswith("gw") for name in wrote) if workers else wrote == ["none"], wrote
    return [json.loads(path.read_text(encoding="utf-8")) for path in paths]


def test_each_numeric_library_has_one_thread_in_a_worker(tmp_path) -> None:
    """A worker has the four variables from its start, and each thread pool has one thread.

    The Windows leg runs three workers at a time on four cores. With one thread for each core
    in each worker, a fit of twelve rows that takes 20 ms took seconds, and a wait for it can
    end before the fit does.
    """
    pytest.importorskip("xdist")
    seen = _thread_counts(tmp_path, _THE_THREAD_POOLS_OF_A_PROCESS, workers=2)
    assert seen, "no worker ran a test"
    for process in seen:
        assert process["set"] == dict.fromkeys(_THREAD_COUNTS, "1"), process
        # The pool of the fit is there, so the check below is not a check of nothing.
        assert "openmp" in [user_api for user_api, _, _ in process["pools"]], process
        assert [threads for _, _, threads in process["pools"]] == [1] * len(process["pools"]), (
            process
        )


def test_a_thread_count_that_is_already_set_stays(tmp_path) -> None:
    pytest.importorskip("xdist")
    seen = _thread_counts(tmp_path, _THE_THREAD_COUNTS_OF_A_PROCESS, workers=2, OMP_NUM_THREADS="2")
    assert seen, "no worker ran a test"
    for process in seen:
        assert process["set"] == dict.fromkeys(_THREAD_COUNTS, "1") | {"OMP_NUM_THREADS": "2"}


def test_a_session_without_workers_sets_no_thread_count(tmp_path) -> None:
    """One process has the cores to itself, so its libraries keep their own thread counts."""
    seen = _thread_counts(tmp_path, _THE_THREAD_COUNTS_OF_A_PROCESS, workers=0)
    assert [process["set"] for process in seen] == [dict.fromkeys(_THREAD_COUNTS)]
