# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""What ``tests/conftest.py`` does between two tests of a session (#2118).

It lets the garbage collector read the session's heap only there, and it hides a modal window
that a test left open. It takes the keyboard focus from a window that is no longer shown. It
also runs the pytest-xdist workers of a session in shifts where the job asks.

Each test here runs pytest on a small directory that holds a copy of that file, so the hook
is the one every session loads, and the checks do not depend on what this session holds. In
each inner module the tests run in the order written, in one process. The modules of the
collector checks turn automatic collection off, so a pass is one that the hook or the test
itself asked for.
"""

from __future__ import annotations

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

_THE_FOCUS_LEFT_IN_A_CLOSED_WINDOW = """
import shiboken6
from PySide6 import QtWidgets

APP = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
KEPT = []
HEARD = []


def _window_with_an_edited_text_field():
    window = QtWidgets.QDialog()
    field = QtWidgets.QLineEdit(window)
    field.insert("typed")  # so the field reports the end of the edit when it loses the focus
    field.editingFinished.connect(lambda: HEARD.append("the edit ended"))
    window.show()
    window.activateWindow()
    KEPT.extend([window, field])
    return window


def test_1_closes_a_window_before_its_activation_arrives():
    _window_with_an_edited_text_field().close()
    APP.processEvents()  # the activation arrives now, for a window that is closed
    assert APP.focusWidget() is KEPT[1] and not KEPT[0].isVisible()


def test_2_nothing_has_the_focus_and_the_closed_window_heard_nothing():
    assert APP.focusWidget() is None
    assert shiboken6.isValid(KEPT[0]) and shiboken6.isValid(KEPT[1]) and HEARD == []
    _window_with_an_edited_text_field()  # this one stays open
    APP.processEvents()
    assert APP.focusWidget() is KEPT[3]


def test_3_a_window_that_is_still_shown_keeps_its_focus():
    assert APP.focusWidget() is KEPT[3] and KEPT[2].isVisible() and HEARD == []
    KEPT[2].close()
"""

#: A plugin of the controller: it writes the name of each worker that has ended.
_WORKERS_THAT_ENDED = """
from pathlib import Path

import pytest

ENDED = Path(__file__).with_name("ended.txt")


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


@pytest.mark.gui
def test_a_modal_window_that_a_test_left_open_is_hidden_and_not_deleted(tmp_path) -> None:
    proc = _run(tmp_path, _A_MODAL_WINDOW_LEFT_OPEN)
    assert proc.returncode == pytest.ExitCode.OK, proc.stdout + proc.stderr
    assert "3 passed" in proc.stdout


@pytest.mark.gui
def test_the_focus_that_a_test_left_in_a_closed_window_is_cleared_and_no_slot_runs(
    tmp_path,
) -> None:
    proc = _run(tmp_path, _THE_FOCUS_LEFT_IN_A_CLOSED_WINDOW)
    assert proc.returncode == pytest.ExitCode.OK, proc.stdout + proc.stderr
    assert "3 passed" in proc.stdout


def _ran(tmp_path: Path) -> dict[str, set[str]]:
    """The workers that ran the tests of each inner module."""
    ran: dict[str, set[str]] = {}
    for path in tmp_path.glob("ran-*.txt"):
        worker = path.stem.removeprefix("ran-")
        for line in path.read_text(encoding="utf-8").splitlines():
            ran.setdefault(line.split()[0], set()).add(worker)
    return ran


#: The same for nine workers in three shifts: the second shift is gw3 to gw5 (#2122).
_A_MODULE_IN_THREE_SHIFTS = _A_MODULE_IN_SHIFTS.replace(
    '("gw2", "gw3")', '("gw3", "gw4", "gw5")'
).replace('{"gw0", "gw1"}', '{"gw0", "gw1", "gw2"}')


def _run_in_workers(
    tmp_path: Path, shifts: str, workers: int = 4, modules: str = "abcd", source: str = ""
) -> subprocess.CompletedProcess:
    (tmp_path / "conftest.py").write_bytes(_CONFTEST.read_bytes())
    (tmp_path / "pytest.ini").write_text("[pytest]\n", encoding="utf-8")
    (tmp_path / "ended_workers.py").write_text(_WORKERS_THAT_ENDED, encoding="utf-8")
    for name in modules:
        path = tmp_path / f"test_{name}.py"
        path.write_text(source or _A_MODULE_IN_SHIFTS, encoding="utf-8")
    cmd = [sys.executable, "-m", "pytest", "-p", "no:cacheprovider", "-p", "ended_workers", "-v"]
    cmd += ["-n", str(workers), "--dist", "load", "--max-worker-restart", "0", str(tmp_path)]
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
