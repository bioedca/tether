# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""What ``tests/conftest.py`` does between two tests of a session (#2118).

It lets the garbage collector read the session's heap only there, and it hides a modal window
that a test left open.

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
