# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""What ``tests/conftest.py`` does to the garbage collector between tests (#2118).

Each test here runs pytest on a small directory that holds a copy of that file, so the hook
is the one every session loads, and the checks do not depend on what this session has frozen.
"""

from __future__ import annotations

import importlib.util
import subprocess
import sys
from pathlib import Path

import pytest

_CONFTEST = Path(__file__).resolve().parent / "conftest.py"

#: The three tests run in the order written, in one process. Automatic collection is off, so
#: only the collection between tests can free the cycle that the first test drops.
_BETWEEN_TESTS = """
import gc
import weakref

gc.disable()


class Thing:
    def __init__(self):
        self.me = self  # a reference cycle: only the cyclic collector frees it


KEPT, DROPPED, FROZEN = [], [], []


def test_1_leaves_one_cycle_alive_and_drops_another():
    FROZEN.append(gc.get_freeze_count())
    KEPT.append(Thing())
    DROPPED.append(weakref.ref(Thing()))
    assert DROPPED[0]() is not None
    assert any(found is KEPT[0] for found in gc.get_objects())


def test_2_the_dropped_cycle_is_freed_and_the_live_one_is_out_of_the_collector():
    assert DROPPED[0]() is None
    assert gc.get_freeze_count() > FROZEN[0]
    assert not any(found is KEPT[0] for found in gc.get_objects())
    assert KEPT[0].me is KEPT[0]


def test_3_a_frozen_object_is_freed_when_its_last_reference_goes():
    thing = KEPT.pop()
    gone = weakref.ref(thing)
    thing.me = None
    del thing
    assert gone() is None
"""

#: ``tests/test_update_verify.py`` unfreezes inside one test. The heap that it unfreezes is
#: frozen again when that test ends, and no full pass reads it first.
_AFTER_AN_UNFREEZE = """
import gc

gc.disable()
FULL_PASSES, SEEN = [], []


def _count_full_passes(phase, info):
    if phase == "start" and info["generation"] == 2:
        FULL_PASSES.append(1)


gc.callbacks.append(_count_full_passes)


def test_1_ends_in_the_ordinary_way():
    pass


def test_2_unfreezes_everything():
    SEEN.append(len(FULL_PASSES))
    assert SEEN[0] > 0  # the collection after test 1
    assert gc.get_freeze_count() > 0
    gc.unfreeze()
    assert gc.get_freeze_count() == 0


def test_3_starts_with_the_heap_frozen_again_and_not_read():
    assert gc.get_freeze_count() > 0
    assert len(FULL_PASSES) == SEEN[0]


def test_4_follows_a_test_that_was_collected_after_as_usual():
    assert len(FULL_PASSES) > SEEN[0]
"""

#: No event loop runs here, so Qt on its own would deliver neither deletion.
_SCHEDULED_DELETIONS = """
from PySide6 import QtCore

APP = QtCore.QCoreApplication.instance() or QtCore.QCoreApplication([])
DELETED = []


def test_1_schedules_the_deletion_of_an_object():
    thing = QtCore.QObject()
    thing.destroyed.connect(lambda: DELETED.append("thing"))
    thing.deleteLater()
    assert DELETED == []


def test_2_finds_it_deleted():
    assert DELETED == ["thing"]
"""


def _run(tmp_path: Path, source: str) -> subprocess.CompletedProcess:
    (tmp_path / "conftest.py").write_bytes(_CONFTEST.read_bytes())
    (tmp_path / "pytest.ini").write_text("[pytest]\n", encoding="utf-8")
    (tmp_path / "test_inner.py").write_text(source, encoding="utf-8")
    cmd = [sys.executable, "-m", "pytest", "-p", "no:cacheprovider", "-q", str(tmp_path)]
    return subprocess.run(cmd, cwd=tmp_path, capture_output=True, text=True, timeout=300)


def test_after_each_test_the_garbage_is_freed_and_the_rest_leaves_the_collector(tmp_path) -> None:
    proc = _run(tmp_path, _BETWEEN_TESTS)
    assert proc.returncode == pytest.ExitCode.OK, proc.stdout + proc.stderr
    assert "3 passed" in proc.stdout


def test_what_a_test_unfreezes_is_frozen_again_unread_when_it_ends(tmp_path) -> None:
    proc = _run(tmp_path, _AFTER_AN_UNFREEZE)
    assert proc.returncode == pytest.ExitCode.OK, proc.stdout + proc.stderr
    assert "4 passed" in proc.stdout


@pytest.mark.skipif(importlib.util.find_spec("PySide6") is None, reason="PySide6 not installed")
def test_what_a_test_scheduled_for_deletion_is_deleted_when_it_ends(tmp_path) -> None:
    proc = _run(tmp_path, _SCHEDULED_DELETIONS)
    assert proc.returncode == pytest.ExitCode.OK, proc.stdout + proc.stderr
    assert "2 passed" in proc.stdout
