# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""Repository-wide pytest plumbing: the ``workstation`` tier (ADR-0071) and a private lock dir.

Every test gets its own per-user lock directory (``XDG_STATE_HOME`` and ``LOCALAPPDATA``
point into its temporary tree), so the identity locks of ADR-0112 never touch the real user
directory and never leak between tests, its own GUI preferences file
(``TETHER_PREFERENCES_FILE``, ADR-0122) and its own message log folder (``TETHER_LOG_DIR``,
#627). ``XDG_CONFIG_HOME`` points there too (and, on macOS, ``HOME``), so the application
settings of ADR-0095 (the update-check answer and the trace colours) are read from that tree
and not from the real one. Subprocesses a test starts inherit all of them.

A test marked ``workstation`` needs private laboratory data. It runs in no CI job, on purpose:
``scripts/workstation/run_private_checks.py`` runs it from a scheduled task on the maintainer's
workstation (``docs/maintainers/workstation-runner.md``). This file gives such a test:

* the ``private_data`` fixture: file lookup by neutral id (``lab-01``) through
  ``$TETHER_PRIVATE_DATA``, and a recorder for the summary numbers the result file holds. Without
  that variable the test skips;
* a report hook that tells the runner each test's outcome, active only when the runner sets
  ``$TETHER_WORKSTATION_RECORD``;
* a collection guard: a ``workstation`` test may carry no other tier marker, because each of
  those tiers has a CI job that selects on its marker alone (``tests/test_marker_contract.py``).

It also holds the ``section_shell`` fixture of the offscreen GUI harness (#344): a shell parked
on a named section over a temporary ``.tether``, closed and checked for leaks when the test ends.
The harness itself is ``tests/_gui_harness.py``.

After each test it collects garbage and then freezes what is still alive, so that a full pass
of the garbage collector never reads the heap that earlier tests left (#2118, at
``pytest_runtest_protocol`` below).

Every pytest run loads this file, the isolated sidecar and deep environments included, so it
imports only the standard library and pytest, and it loads the runner module only when a
``workstation`` test or the runner needs it, and the GUI harness only when a test asks for
``section_shell``.
"""

from __future__ import annotations

import functools
import gc
import importlib.util
import os
import sys
from pathlib import Path

import pytest

_RUNNER = Path(__file__).resolve().parents[1] / "scripts" / "workstation" / "run_private_checks.py"
_OTHER_TIERS = ("large", "sidecar", "deep", "bioformats")


@functools.cache
def _runner():
    spec = importlib.util.spec_from_file_location("tether_run_private_checks", _RUNNER)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture(autouse=True)
def _private_user_lock_dir(tmp_path_factory: pytest.TempPathFactory, monkeypatch) -> None:
    state = tmp_path_factory.mktemp("user-state")
    monkeypatch.setenv("XDG_STATE_HOME", str(state))
    monkeypatch.setenv("LOCALAPPDATA", str(state))
    # The GUI's per-user preferences file (#628, ADR-0122) is private to each test too.
    monkeypatch.setenv("TETHER_PREFERENCES_FILE", str(state / "preferences.json"))
    # The message log file (#627) is written into that tree too, never the real data folder.
    monkeypatch.setenv("TETHER_LOG_DIR", str(state / "logs"))
    # The application settings store (ADR-0095) reads XDG_CONFIG_HOME on Linux and
    # LOCALAPPDATA on Windows, so a shell a test builds never sees the real consent
    # answer and never starts a real update check (#248).
    monkeypatch.setenv("XDG_CONFIG_HOME", str(state))
    if sys.platform == "darwin":
        # On macOS the store is under ~/Library/Application Support, which neither
        # variable above moves; Path.home() reads HOME (Codex review on PR #1186).
        monkeypatch.setenv("HOME", str(state))


@pytest.fixture
def section_shell(qtbot, tmp_path: Path):
    """Build shells parked on a section: ``section_shell("analyze")`` (see ``_gui_harness``).

    Each call returns a new ``TetherShell`` showing that section over a writable temporary
    ``.tether`` (``project=False`` for a bare shell, or a path to open). At the end of the test
    every shell is closed, and a leaked session lock, event filter or ``_GUI_PROJECT_OWNERS``
    entry fails its teardown.
    """
    from _gui_harness import SectionShells

    shells = SectionShells(qtbot, tmp_path)
    yield shells
    shells.close_all()


@pytest.hookimpl(tryfirst=True)  # before `-m` deselects, so every collected test is seen
def pytest_collection_modifyitems(items: list[pytest.Item]) -> None:
    clashes = [
        item.nodeid
        for item in items
        if item.get_closest_marker("workstation")
        and any(item.get_closest_marker(tier) for tier in _OTHER_TIERS)
    ]
    if clashes:
        raise pytest.UsageError(
            "a `workstation` test may carry no other tier marker (large, sidecar, deep, "
            "bioformats), because that tier's CI job would select it; offenders: "
            + ", ".join(sorted(clashes))
        )


@pytest.fixture
def private_data(request: pytest.FixtureRequest):
    """The private data of the workstation runner, or a skip where the runner did not start us."""
    runner = _runner()
    root, record = os.environ.get(runner.DATA_ENV), os.environ.get(runner.RECORD_ENV)
    if not (root and record):  # $TETHER_PRIVATE_DATA alone is a bare pytest, whose output is public
        pytest.skip(
            f"needs ${runner.DATA_ENV} and ${runner.RECORD_ENV}: only the workstation runner "
            "sets both, and it keeps the output of pytest in a local log (ADR-0071)"
        )
    return runner.PrivateData(Path(root), request.node.nodeid, Path(record))


def pytest_runtest_logreport(report: pytest.TestReport) -> None:
    record = os.environ.get("TETHER_WORKSTATION_RECORD")
    if record:
        _runner().append_record(
            Path(record),
            {
                "nodeid": report.nodeid,
                "kind": "report",
                "when": report.when,
                "outcome": report.outcome,
                "duration": report.duration,
            },
        )


#: Set to ``1`` by the macOS and Windows legs of the ``test`` job (#1997). After pytest has
#: written its report, its summary and its last warnings, the interpreter's own teardown of the
#: session's heap took 6.5 minutes on macOS and decided whether the job ended inside its limit.
FAST_EXIT_ENV = "TETHER_PYTEST_FAST_EXIT"
_SESSION = pytest.StashKey[pytest.Session]()


def pytest_sessionstart(session: pytest.Session) -> None:
    session.config.stash[_SESSION] = session
    gc.unfreeze = _unfreeze_and_say_so  # see `pytest_runtest_protocol` below


class _Heap:
    """What the hook below must know about ``gc.unfreeze``, which a test may call."""

    unfreeze = gc.unfreeze
    unfrozen = False


def _unfreeze_and_say_so() -> None:
    _Heap.unfrozen = True
    _Heap.unfreeze()


def _delete_what_the_test_scheduled() -> None:
    """Deliver the ``deleteLater`` calls of the test that ended, where a Qt application runs.

    ``qtbot`` closes each widget of a test and schedules its deletion, and Qt delivers that
    only from a running event loop, which is the first wait of a later test. Until then the
    window and what it owns stay reachable, so the collection below would not free them, and
    ``gc.freeze`` would keep them for the rest of the session. A preferences window that a
    test left open stayed the active modal window this way, and the key tests of the next
    shell module failed.

    This reads ``PySide6`` from ``sys.modules`` and imports nothing.
    """
    qtcore = sys.modules.get("PySide6.QtCore")
    if qtcore is None or qtcore.QCoreApplication.instance() is None:
        return
    deferred_delete = qtcore.QEvent.Type.DeferredDelete.value
    qtcore.QCoreApplication.sendPostedEvents(None, deferred_delete)


@pytest.hookimpl(hookwrapper=True)
def pytest_runtest_protocol(item: pytest.Item, nextitem: pytest.Item | None):
    """After each test, take what the session still holds out of the garbage collector (#2118).

    A session keeps much of what its tests made, because a closed shell is not freed (#2095).
    Late in the Windows leg each of the three workers holds 4 to 7 GiB, which is more than the
    runner has, so a large part is in the pagefile. A full pass of the cyclic collector reads
    all of it. There such a pass took 29 s and 143 s for 5 s of computing. The pass starts
    when the allocation count says so, which can be inside a ``qtbot`` wait or a timed call,
    and that wait or bound then fails on time the test did not use.

    Once the test and its teardown are done, this hook deletes the Qt objects that the test
    scheduled for deletion, collects on the main thread, and then moves every object that is
    still alive to the permanent generation (``gc.freeze``). A
    later pass reads only what later tests made. No test changes for it: a test that collects
    still frees what it made, and reference counting still frees a frozen object. The one
    cost is that a reference cycle which becomes garbage only after its test ended is kept.

    A test that calls ``gc.unfreeze`` gets what it asks for (``tests/test_update_verify.py``
    does, after its timed calls). The collection here would then read the whole heap, which
    took 268 s on the Windows leg, so after such a test the heap is frozen again unread. The
    cyclic garbage of that one test is kept.
    """
    yield
    _delete_what_the_test_scheduled()
    if _Heap.unfrozen:
        _Heap.unfrozen = False
    else:
        gc.collect()
    gc.freeze()


@pytest.hookimpl(trylast=True)  # after every other plugin's unconfigure, pytest's GC pass included
def pytest_unconfigure(config: pytest.Config) -> None:
    """End the process with pytest's exit status where ``$TETHER_PYTEST_FAST_EXIT`` is ``1``.

    Nothing pytest reports is lost: the JUnit report, the summary and the unraisable-exception
    check are done by now. What is skipped is the interpreter's teardown (the garbage collector
    over every object the session left, module by module) and the ``atexit`` handlers.
    """
    session = config.stash.get(_SESSION, None)
    # Only a run that ended normally: after a usage or internal error pytest prints the error
    # once this hook returns, so those keep the ordinary exit.
    if os.environ.get(FAST_EXIT_ENV) != "1" or session is None:
        return
    if session.exitstatus not in (pytest.ExitCode.OK, pytest.ExitCode.TESTS_FAILED):
        return
    for stream in (sys.stdout, sys.stderr, sys.__stdout__, sys.__stderr__):
        try:
            stream.flush()
        except (AttributeError, OSError, ValueError):  # a closed or absent stream
            continue
    os._exit(int(session.exitstatus))


@pytest.hookimpl(trylast=True)  # after the other session-finish hooks, before xdist reports
def pytest_sessionfinish(session: pytest.Session) -> None:
    """Save a pytest-xdist worker's coverage data before the worker reports that it finished.

    Once the tests are done, pytest-xdist gives each worker 10 seconds to exit and then kills it.
    coverage saves a process's data only at exit, and a worker holding a large GUI session took
    longer than that, so the Linux leg lost its workers' data (#1904, ADR-0170). This acts only
    in a worker that coverage measures; it reads ``coverage`` from ``sys.modules`` and imports
    nothing.
    """
    if not os.environ.get("PYTEST_XDIST_WORKER"):
        return
    coverage = sys.modules.get("coverage")
    current = coverage.Coverage.current() if coverage is not None else None
    if current is not None:
        current.save()
