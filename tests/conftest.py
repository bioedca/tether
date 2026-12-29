# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""Repository-wide pytest plumbing: the ``workstation`` tier (ADR-0071) and a private lock dir.

Every test gets its own per-user lock directory (``XDG_STATE_HOME`` and ``LOCALAPPDATA``
point into its temporary tree), so the identity locks of ADR-0112 never touch the real user
directory and never leak between tests, its own GUI preferences file
(``TETHER_PREFERENCES_FILE``, ADR-0122) and its own message log folder (``TETHER_LOG_DIR``,
#627). ``XDG_CONFIG_HOME`` points there too (and, on macOS, ``HOME``), so the application
settings of ADR-0095 (the update-check answer and the trace colours) are read from that tree
and not from the real one. Subprocesses a test starts inherit all of them. Matplotlib has one
folder for the whole run (``_give_matplotlib_one_folder`` below), so no test reads or writes the
real one.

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

Each test that uses the application of pytest-qt has the theme of Tether from its start (#2552,
at ``qapp`` below), as each window of the running program has.

While a test runs, the garbage collector does not read the heap that earlier tests left, and a
pass over the whole heap runs only between tests. A modal window that a test leaves open is
hidden when the test ends (#2118, at ``pytest_runtest_protocol`` below), and the widgets the
test scheduled for deletion are deleted (#2095). The accessibility objects that a test asked Qt
for are released when its body ends (#2359, at ``pytest_runtest_call`` below). Where the job
asks, the pytest-xdist workers of a session work in shifts (``pytest_xdist_make_scheduler``
below), and each numeric library has one thread in a worker (``pytest_xdist_setupnodes``
below).

Every pytest run loads this file, the isolated sidecar and deep environments included, so it
imports only the standard library and pytest, and it loads the runner module only when a
``workstation`` test or the runner needs it, and the GUI harness only when a test asks for
``section_shell``.
"""

from __future__ import annotations

import atexit
import functools
import gc
import importlib.util
import os
import shutil
import sys
import tempfile
import time
from pathlib import Path

import pytest

# The plugin that runs one command as several pytest processes where a job asks (ADR-0176). It
# is `tests/_pytest_processes.py`, which imports only the standard library and pytest. A test
# that runs pytest on a copy of this file alone has no such module beside the copy, and that
# copy loads no plugin. `tests/test_pytest_processes.py` holds this repository to loading it.
_PROCESSES_PLUGIN = Path(__file__).with_name("_pytest_processes.py")
pytest_plugins = ("_pytest_processes",) if _PROCESSES_PLUGIN.is_file() else ()

#: The folder that matplotlib has in every process of this run (#2264). The first process of the
#: run makes it and sets this variable, and each process that starts from there inherits it.
MATPLOTLIB_FOLDER_ENV = "TETHER_TEST_MATPLOTLIB_FOLDER"
_made_here: list[tuple[str, int]] = []  # that folder and this process, where this one made it


def _give_matplotlib_one_folder() -> None:
    """Point ``MPLCONFIGDIR`` at one new folder for the whole run, and remove it at the end.

    Matplotlib keeps its list of the fonts of the system there. On macOS it asks
    ``system_profiler`` for them, which takes 14 to 20 s on the runner, and it looks for the list
    under ``HOME``, which each test has for itself (``_private_user_lock_dir`` below). So a
    process that first imported matplotlib in a test built the list again, and so did each
    process that a test started.

    This runs when the file loads, because matplotlib reads the variable once, at its import.
    The processes of a split run (ADR-0176), the pytest-xdist workers and the Python processes
    that a test starts find the folder in ``MATPLOTLIB_FOLDER_ENV`` and use it. A folder that the
    person who runs the tests has set in ``MPLCONFIGDIR`` is neither read nor written.
    """
    folder = os.environ.get(MATPLOTLIB_FOLDER_ENV, "")
    if not os.path.isdir(folder):
        folder = tempfile.mkdtemp(prefix="tether-tests-matplotlib-")
        os.environ[MATPLOTLIB_FOLDER_ENV] = folder
        _made_here.append((folder, os.getpid()))
        atexit.register(_remove_the_matplotlib_folder)
    os.environ["MPLCONFIGDIR"] = folder


def _remove_the_matplotlib_folder() -> None:
    """Remove the folder in the process that made it, and not in a fork of that process."""
    for folder, maker in _made_here:
        if os.getpid() == maker:
            shutil.rmtree(folder, ignore_errors=True)


_give_matplotlib_one_folder()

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


#: The tests that check that a new shell installs the theme. The fixture below does not do it for
#: them, and ``tests/test_session_setup.py`` runs one alone, where nothing else has done it.
_START_WITHOUT_THE_THEME = frozenset(
    {"tests/test_gui_theme.py::test_the_application_starts_in_the_system_scheme"}
)


@pytest.fixture
def qapp(qapp, request: pytest.FixtureRequest):
    """The application of pytest-qt, with the theme of Tether installed (#2552).

    ``theme.install`` sets the Fusion style, the palette, the style sheet and the heading font.
    Only a new shell calls it, so a test that built one panel had the theme only if a test before
    it on the same worker had installed it. Without it, Windows draws the panel in its own style,
    whose sizes differ. ``qtbot`` asks for this fixture too. The first call in a process does the
    work, and each later one returns at once.
    """
    if request.node.nodeid.partition("[")[0] not in _START_WITHOUT_THE_THEME:
        from tether.gui import theme

        theme.install(qapp)
    return qapp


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


#: A pass of the garbage collector over the whole heap waits this many times as long as the
#: last one took, so these passes take at most a sixth of a session.
_FULL_PASS_WAIT = 5
#: It also waits until the tests since the last one left this share of the objects that one kept
#: (the interpreter has the same rule, with the same share, for its own full passes) ...
_FULL_PASS_SHARE = 0.25
#: ... or until this many more widgets are alive than after it: the parts of a closed window are
#: few objects and many widgets, and a change of the theme restyles each of them (#2506) ...
_FULL_PASS_WIDGETS = 2000
#: ... or until this many times its length has gone by: a few objects can hold much memory.
_FULL_PASS_LONGEST_WAIT = 50


class _FullPass:
    """The last pass over the whole heap, and what the tests after it left."""

    ended = 0.0  # time.monotonic
    took = 0.0  # seconds
    kept = 0  # objects that were alive after it
    left = 0  # objects that the tests since then left alive
    widgets = 0  # widgets that were alive after it


def _widgets_alive() -> int:
    """The number of widgets in this process, or 0 where no test has imported them.

    The binding is read from ``sys.modules``, so a session with no GUI test imports nothing.
    """
    widgets = sys.modules.get("PySide6.QtWidgets")
    return len(widgets.QApplication.allWidgets()) if widgets is not None else 0


def _read_the_whole_heap() -> None:
    """Run a pass of the cyclic collector over the whole heap, and time it."""
    started = time.monotonic()
    gc.collect()
    _FullPass.ended = time.monotonic()
    _FullPass.took = _FullPass.ended - started
    _FullPass.kept, _FullPass.left = len(gc.get_objects()), 0
    _FullPass.widgets = _widgets_alive()


def _a_full_pass_is_due() -> bool:
    """Whether the next pass over the whole heap has waited long enough (#2094).

    The widgets come last: a count takes milliseconds, and this runs after each test.
    """
    waited = time.monotonic() - _FullPass.ended
    if waited < _FULL_PASS_WAIT * _FullPass.took:
        return False
    if _FullPass.left >= _FULL_PASS_SHARE * _FullPass.kept:
        return True
    if waited >= _FULL_PASS_LONGEST_WAIT * _FullPass.took:
        return True
    return _widgets_alive() - _FullPass.widgets >= _FULL_PASS_WIDGETS


def _hide_modal_windows_left_open() -> None:
    """Hide each modal window that is still active when a test ends (#2118).

    A modal window that one test leaves open changes the next test in the process: while
    ``QApplication.activeModalWidget()`` is set, the application-wide key filter of a shell
    handles no key. ``tests/test_gui_help_links.py`` leaves the Preferences window so, and the
    key tests of ``tests/test_shell.py`` fail when they are the next GUI tests of that worker.
    Which worker gets which tests changes with the time the tests take, so that order must not
    decide a result.

    The window is hidden and not closed or deleted: ``hide`` sends no close event, and a window
    deleted before the application is restyled makes Qt read a widget that is gone
    (``tests/test_gui_theme.py``). The binding is read from ``sys.modules``, so a session with
    no GUI test imports nothing here.
    """
    widgets = sys.modules.get("PySide6.QtWidgets")
    app = widgets.QApplication.instance() if widgets is not None else None
    if app is None:
        return
    for _ in range(16):  # a window under a window; never an endless loop
        window = app.activeModalWidget()
        if window is None:
            return
        window.hide()


def _take_the_focus_from_a_hidden_window() -> None:
    """Leave the keyboard focus on no widget of a hidden window when a test ends.

    A test can ask Qt to activate a window and close it before Qt has handled the request. The
    ``offscreen`` platform then activates the hidden window and gives the focus to one of its
    fields, which a desktop does not do. The next test starts in that state: with the focus in
    a text field, the key filter of a shell takes each key for text. So a key test failed where
    the test before it in the same process had closed the Preferences window.

    A window that is still shown keeps the focus: a fixture that outlives the test may hold it.
    """
    widgets = sys.modules.get("PySide6.QtWidgets")
    app = widgets.QApplication.instance() if widgets is not None else None
    focus = app.focusWidget() if app is not None else None
    if focus is not None and not focus.window().isVisible():
        focus.clearFocus()


def _delete_what_the_test_scheduled() -> None:
    """Deliver the ``deleteLater`` calls that are still open when a test ends (#2095).

    ``qtbot`` closes each widget of a test and schedules its deletion. Qt delivers that only
    from a running event loop, which is the first wait of a later test. Until then each closed
    window stays alive, and that wait spends its time on the windows of other tests.
    """
    core = sys.modules.get("PySide6.QtCore")
    if core is not None and core.QCoreApplication.instance() is not None:
        core.QCoreApplication.sendPostedEvents(None, core.QEvent.Type.DeferredDelete.value)


def _release_the_accessibility_objects() -> None:
    """Take each accessibility object that Python still holds out of the binding's table (#2359).

    ``QAccessible.queryAccessibleInterface`` returns an object that Qt owns and deletes with its
    widget. PySide6 is not told, so while Python holds the object, its address stays in the table
    in which PySide6 looks up the Python object of a C++ one. When Qt puts a new widget at that
    address, the caller gets the old ``QAccessibleWidget`` for it, or the process crashes.

    A test that keeps the object only in a local variable can hold it too. When matplotlib draws
    a plot while the test waits, its text parser leaves exceptions in reference cycles. Their
    frames lead back to the frame of the test, so its variables live until the collector runs.
    """
    binding = sys.modules.get("shiboken6")
    gui = sys.modules.get("PySide6.QtGui")
    if binding is None or gui is None:
        return
    wrappers = binding.getAllValidWrappers()
    # A session holds thousands of wrappers of few classes, so the classes are read first.
    classes = set(map(type, wrappers))
    ours = {one for one in classes if issubclass(one, gui.QAccessibleInterface)}
    if not ours:
        return
    for wrapper in wrappers:
        if type(wrapper) in ours:
            binding.invalidate(wrapper)


@pytest.hookimpl(hookwrapper=True)
def pytest_runtest_call(item: pytest.Item):
    """Release them before the teardown of the test deletes its widgets."""
    yield
    _release_the_accessibility_objects()


@pytest.hookimpl(hookwrapper=True)
def pytest_runtest_protocol(item: pytest.Item, nextitem: pytest.Item | None):
    """Let the garbage collector read the heap of earlier tests only between tests (#2118).

    A session kept much of what its tests made, because a closed shell was not freed (#2095).
    Late in a Windows leg that three workers ran from start to end, each held 4 to 8 GiB,
    more than the runner has, so a large part was in the pagefile. A full pass of the cyclic
    collector reads all of it, and such passes took 12 s to 143 s for 5 to 8 s of computing. A
    pass starts when the allocation count says so, which can be inside a ``qtbot`` wait or a
    timed call, and that wait or bound then fails on time the test did not use.

    While a test runs, with its setup and teardown, everything that was alive before it is in
    the permanent generation (``gc.freeze``). A pass during the test, automatic or asked for,
    reads only what the test made, so a test still frees its own garbage as before. After the
    test the heap is unfrozen, and a pass over all of it runs here, on the main thread, where
    no wait is open and no clock runs. ``_a_full_pass_is_due`` says when: with the wait of
    ``_FULL_PASS_WAIT`` alone the passes took a sixth of every session, however little there was
    to free (#2094), so a pass also waits until the tests have left enough new objects or
    widgets.

    Nothing is kept for good: what an earlier test left is freed by the next of these passes
    after it becomes garbage, where the collector alone freed it at a moment of its choosing.

    A modal window that the test left open is hidden first (``_hide_modal_windows_left_open``),
    and a hidden window does not keep the focus (``_take_the_focus_from_a_hidden_window``).
    Then what the test scheduled for deletion is deleted (``_delete_what_the_test_scheduled``).

    The first test of a process has such a pass before it. A pytest-xdist worker of a later
    shift (``pytest_xdist_make_scheduler`` below) did nothing since it collected the tests, so
    Windows moved its memory to the pagefile; the pass reads it back before the test starts.
    """
    if not _FullPass.ended:
        _read_the_whole_heap()
    gc.freeze()
    yield
    _hide_modal_windows_left_open()
    _take_the_focus_from_a_hidden_window()
    _delete_what_the_test_scheduled()
    _FullPass.left += len(gc.get_objects())  # what is not frozen: this test made it
    gc.unfreeze()
    if _a_full_pass_is_due():
        _read_the_whole_heap()


#: The variables that give each numeric library its number of threads: OpenMP (the fits of
#: scikit-learn use it), OpenBLAS, MKL and Numba. The ``sidecar / parity`` step and
#: ``scripts/run_mutation.py`` set the same four to one (#1909).
THREAD_COUNT_ENVS = (
    "OMP_NUM_THREADS",
    "OPENBLAS_NUM_THREADS",
    "MKL_NUM_THREADS",
    "NUMBA_NUM_THREADS",
)


@pytest.hookimpl(optionalhook=True)  # a hook of pytest-xdist, where it is installed
def pytest_xdist_setupnodes(config: pytest.Config, specs: object) -> None:
    """Give each numeric library one thread in the pytest-xdist workers of a session.

    A numeric library starts one thread for each core of the machine, which suits one
    process. The Windows leg runs three workers at a time on the four cores of its runner.
    The threads of one worker then wait for cores that the other workers use, and a small
    computation takes many times longer. The fit of the ranker's model on twelve rows,
    measured on four cores under Linux:

    * one thread: 20 ms, whatever else ran;
    * four threads, idle cores: 63 ms;
    * four threads beside two to four busy processes: 1 s to 4 s in the median, up to 9 s.

    A test waits 20 s for such a fit (``_retrain`` in ``tests/test_gui_ranker_model.py``).

    pytest-xdist calls this hook in the controller before it starts a worker. A worker
    inherits the environment of the controller, so each library finds its variable when it
    loads. To set the variable in the worker is too late for some: plugins load NumPy, and
    with it the BLAS library, before this file loads there. The processes that a test starts
    inherit the variables too. A value that is already set stays. A session without workers
    sets nothing, because its one process has the cores to itself.

    A wrong number of shifts (``pytest_xdist_make_scheduler`` below) stops the session here,
    because pytest-xdist asks for the scheduler only after it has started the workers. A
    session that ends then interrupts them, and a worker that is interrupted while it imports
    Qt can leave a crash dump (#2231).
    """
    asked = os.environ.get(SHIFTS_ENV, "")
    wrong = asked and (not asked.isdecimal() or int(asked) < 1)
    if wrong and config.getoption("dist", "no") == "load":
        raise pytest.UsageError(f"{SHIFTS_ENV} must be a whole number of shifts: {asked!r}")
    for name in THREAD_COUNT_ENVS:
        os.environ.setdefault(name, "1")


#: Set to ``3`` by the Windows leg of the ``test`` job (#2118, ADR-0170): the pytest-xdist
#: workers of a session work in that many shifts, one after the other.
SHIFTS_ENV = "TETHER_TEST_SHIFTS"


@pytest.hookimpl(optionalhook=True, tryfirst=True)  # a hook of pytest-xdist, where it is installed
def pytest_xdist_make_scheduler(config: pytest.Config, log: object):
    """Run the pytest-xdist workers of a session in shifts where ``$TETHER_TEST_SHIFTS`` asks.

    A worker kept much of what its tests made, because a closed shell was not freed (#2095).
    Three workers that ran the whole Windows leg held 4 to 8 GiB each by its end, more than
    the 16 GiB of the runner, and whatever then read memory that was in the pagefile stood
    still: a test that takes 5 s to 18 s in most runs failed a ``qtbot`` wait of 60 s (#2118).
    A worker gives its memory back only when its process ends.

    With ``-n 9`` and three shifts, three workers run the tests of every third module and then
    end. When the last of them has ended, the next three, which waited with nothing but the
    collection in memory, run the tests of the modules after those, and then the last three
    run the rest, so no more than three workers run tests at a time.
    Each shift is the ``load`` distribution of pytest-xdist, unchanged. It is one
    session with one report, and which tests run does not change. Other distributions, and a
    session without the variable, keep the scheduler of pytest-xdist. A value that is no whole
    number of shifts does not come this far (``pytest_xdist_setupnodes`` above).
    """
    asked = os.environ.get(SHIFTS_ENV, "")
    if not asked or config.getoption("dist", "no") != "load":
        return None
    from xdist.scheduler import LoadScheduling

    class LoadInShifts(LoadScheduling):
        def __init__(self, config, log=None):
            super().__init__(config, log)
            self._waiting: set = set()  # workers whose shift has not begun
            self._shifts: list = []  # (workers, tests) of each shift that has not begun

        @property
        def tests_finished(self):
            return not self._shifts and super().tests_finished

        @property
        def has_pending(self):
            return bool(self._shifts) or super().has_pending

        def schedule(self):
            first = self.collection is None
            if first:
                self._waiting = set(self.nodes)  # so the first hand-out below sends nothing
            super().schedule()
            if not first or not self.collection:
                return
            workers = sorted(self.nodes, key=lambda node: (len(node.gateway.id), node.gateway.id))
            modules: dict = {}
            for nodeid in self.collection:
                modules.setdefault(nodeid.split("::")[0], len(modules))
            count = min(int(asked), len(workers))
            for shift in range(count):
                crew = {
                    worker
                    for place, worker in enumerate(workers)
                    if place * count // len(workers) == shift
                }
                tests = [
                    index
                    for index in self.pending
                    if modules[self.collection[index].split("::")[0]] % count == shift
                ]
                if tests:
                    self._shifts.append((crew, tests))
                    continue
                # Fewer modules than shifts (#2122): this crew has no tests, so it ends now and
                # the crews that have tests are no larger than those of a full session.
                for worker in crew:
                    worker.shutdown()
            del self.pending[:]
            self._begin_the_next_shift()

        def _begin_the_next_shift(self):
            while self._shifts:
                crew, tests = self._shifts.pop(0)
                self.pending.extend(tests)
                crew = [node for node in self.nodes if node in crew]  # those that are alive
                self._waiting.difference_update(crew)
                if crew:
                    for node in crew:
                        self.check_schedule(node)
                    return
                # No worker of that shift is left: its tests go to the shift after it.

        def _end_the_shift_that_has_handed_out_its_tests(self):
            if self.pending or not self._shifts:
                return
            at_work = [node for node in self.nodes if node not in self._waiting]
            for node in at_work:
                if not node.shutting_down:
                    node.shutdown()  # run what you hold, then end
            if not at_work:  # each of them has ended, and its memory is back
                self._begin_the_next_shift()

        def check_schedule(self, node, duration=0):
            if node in self._waiting:
                return
            super().check_schedule(node, duration)
            self._end_the_shift_that_has_handed_out_its_tests()

        def remove_node(self, node):
            crashitem = super().remove_node(node)
            self._waiting.discard(node)
            self._end_the_shift_that_has_handed_out_its_tests()
            return crashitem

        def _send_tests(self, node, num):
            if node not in self._waiting:
                super()._send_tests(node, num)

    return LoadInShifts(config, log)


@pytest.hookimpl(trylast=True)  # after every other plugin's unconfigure, pytest's GC pass included
def pytest_unconfigure(config: pytest.Config) -> None:
    """End the process with pytest's exit status where ``$TETHER_PYTEST_FAST_EXIT`` is ``1``.

    Nothing pytest reports is lost: the JUnit report, the summary and the unraisable-exception
    check are done by now. What is skipped is the interpreter's teardown (the garbage collector
    over every object the session left, module by module) and the ``atexit`` handlers. The one
    handler of this file is called here for that reason.
    """
    session = config.stash.get(_SESSION, None)
    # Only a run that ended normally: after a usage or internal error pytest prints the error
    # once this hook returns, so those keep the ordinary exit.
    if os.environ.get(FAST_EXIT_ENV) != "1" or session is None:
        return
    if session.exitstatus not in (pytest.ExitCode.OK, pytest.ExitCode.TESTS_FAILED):
        return
    _remove_the_matplotlib_folder()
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
