# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""The Qt adapter of the window's background tasks (#343): poll, cursor, indicator, abandon.

While a task runs, the garbage collector stays on the main thread (#2489).
"""

from __future__ import annotations

import gc
import threading
import weakref

import pytest

from tether.gui.tasks import TaskState


class _Indicator:
    def __init__(self) -> None:
        self.calls: list[tuple[str, str | None]] = []

    def start(self, name: str) -> None:
        self.calls.append(("start", name))

    def stop(self) -> None:
        self.calls.append(("stop", None))


@pytest.fixture
def service(qapp):
    from tether.gui.task_service import TaskService

    indicator = _Indicator()
    svc = TaskService(poll_ms=5, indicator=indicator)
    svc.test_indicator = indicator
    yield svc
    svc.abandon()
    svc.shutdown()


def _override_cursor():
    from pyqtgraph.Qt import QtWidgets

    cursor = QtWidgets.QApplication.overrideCursor()
    return None if cursor is None else cursor.shape()


def test_a_task_runs_off_the_main_thread_and_finishes_on_it(service, qtbot) -> None:
    from pyqtgraph.Qt import QtCore

    assert _override_cursor() is None
    gate = threading.Event()
    seen: dict[str, object] = {}
    main = threading.current_thread()

    def work(x):
        seen["worker"] = threading.current_thread()
        gate.wait(timeout=5)
        return x * 2

    def finished(outcome):
        seen["callback"] = threading.current_thread()
        seen["busy_in_callback"] = service.busy
        seen["cursor_in_callback"] = _override_cursor()
        seen["outcome"] = outcome

    task = service.start(work, 21, context="m0", label="Idealizing m0", on_finished=finished)
    assert task is not None
    assert service.busy and service.polling and service.future is task.future
    assert _override_cursor() == QtCore.Qt.CursorShape.WaitCursor
    assert service.test_indicator.calls == [("start", "Idealizing m0")]

    gate.set()
    qtbot.waitUntil(lambda: "outcome" in seen, timeout=5000)
    assert seen["worker"] is not main
    assert seen["callback"] is main  # the result is applied on the main thread
    assert seen["busy_in_callback"] is False
    assert seen["cursor_in_callback"] is None  # restored before the callback runs
    outcome = seen["outcome"]
    assert (outcome.context, outcome.state, outcome.value) == ("m0", TaskState.DONE, 42)
    assert not service.busy and not service.polling and service.future is None
    assert service.test_indicator.calls[-1] == ("stop", None)


def test_a_failing_task_reaches_the_callback_as_failed(service, qtbot) -> None:
    got = []

    def boom():
        raise RuntimeError("sidecar exploded")

    service.start(boom, context="k", on_finished=got.append)
    qtbot.waitUntil(lambda: bool(got), timeout=5000)
    assert got[0].state is TaskState.FAILED and "sidecar exploded" in str(got[0].error)
    assert _override_cursor() is None


def test_a_second_start_while_busy_is_refused_and_changes_nothing(service, qtbot) -> None:
    gate = threading.Event()
    got = []
    first = service.start(gate.wait, 5, label="first", on_finished=got.append)
    assert service.start(lambda: None, label="second", on_finished=got.append) is None
    assert service.active is first
    assert service.test_indicator.calls == [("start", "first")]
    gate.set()
    qtbot.waitUntil(lambda: bool(got), timeout=5000)
    assert len(got) == 1
    # Exactly one cursor push was made, and it was popped.
    assert _override_cursor() is None


def test_abandon_restores_the_cursor_and_drops_the_result(service, qtbot) -> None:
    gate = threading.Event()
    got = []
    task = service.start(gate.wait, 5, label="fit", on_finished=got.append)
    assert service.abandon() is task
    assert not service.busy and not service.polling
    assert _override_cursor() is None
    assert service.test_indicator.calls[-1] == ("stop", None)
    gate.set()
    task.future.result(timeout=5)
    qtbot.wait(30)  # several poll intervals: no callback for an abandoned task
    service.poll()
    assert got == []
    assert service.abandon() is None


def test_abandon_with_no_task_leaves_the_cursor_alone(service) -> None:
    from pyqtgraph.Qt import QtCore, QtWidgets

    QtWidgets.QApplication.setOverrideCursor(QtCore.Qt.CursorShape.CrossCursor)
    try:
        assert service.abandon() is None
        assert _override_cursor() == QtCore.Qt.CursorShape.CrossCursor
        assert service.test_indicator.calls == []
    finally:
        QtWidgets.QApplication.restoreOverrideCursor()


def test_a_cancellable_task_is_cancelled_through_the_service(service, qtbot) -> None:
    started = threading.Event()
    got = []

    def work(*, cancel):
        started.set()
        while True:
            cancel.raise_if_cancelled()
            threading.Event().wait(0.005)

    task = service.start(work, cancellable=True, context="c", on_finished=got.append)
    assert started.wait(timeout=5)
    assert task.cancel() is True
    qtbot.waitUntil(lambda: bool(got), timeout=5000)
    assert got[0].state is TaskState.CANCELLED and got[0].context == "c"


# --- a cancel from any place shows in the status bar (#2535) ------------------------------


@pytest.mark.parametrize("place", ["jobs panel", "page", "status bar"])
def test_a_cancel_from_any_place_changes_the_button_of_the_status_bar(place, qtbot) -> None:
    from tether.gui.indicators import BusyIndicator
    from tether.gui.task_service import TaskService
    from tether.gui.tasks import JobLog

    busy, log = BusyIndicator(), JobLog()
    qtbot.addWidget(busy)
    service = TaskService(poll_ms=5, indicator=busy, jobs=log)
    button = busy.cancel_button
    started, stop = threading.Event(), threading.Event()
    asked, got = [], []

    def work(*, cancel):
        started.set()
        stop.wait(timeout=5)  # the work takes a while to answer the cancel
        cancel.raise_if_cancelled()

    def own_cancel():
        asked.append(place)
        return service.cancel()

    try:
        for _turn in range(2):  # the next task offers its own Cancel again
            started.clear()
            stop.clear()
            asked.clear()
            got.clear()
            task = service.start(
                work,
                label="Fitting",
                cancellable=True,
                cancel=own_cancel,
                on_finished=got.append,
            )
            # A task that is cancelled before its work starts ends at once.
            assert started.wait(timeout=5)
            service.poll()
            assert (button.text(), button.isEnabled(), button.isHidden()) == ("Cancel", True, False)

            if place == "jobs panel":
                (job,) = log.running
                assert job.cancel()
            elif place == "page":
                assert task.cancel()
            else:
                button.click()
            service.poll()
            service.poll()  # a later poll asks for nothing more
            assert not task.done
            assert (button.text(), button.isEnabled()) == ("Cancelling…", False)
            assert not button.isHidden()
            assert len(asked) == (0 if place == "page" else 1)

            stop.set()
            qtbot.waitUntil(lambda: bool(got), timeout=5000)
            assert got[0].state is TaskState.CANCELLED
            assert button.isHidden()
    finally:
        stop.set()
        service.abandon()
        service.shutdown()


@pytest.mark.parametrize("with_indicator", [True, False])
def test_a_cancel_needs_no_indicator_that_can_show_it(with_indicator, qapp, qtbot) -> None:
    from tether.gui.task_service import TaskService

    service = TaskService(poll_ms=5, indicator=_Indicator() if with_indicator else None)
    started, stop = threading.Event(), threading.Event()
    got = []

    def work(*, cancel):
        started.set()
        stop.wait(timeout=5)
        cancel.raise_if_cancelled()

    try:
        task = service.start(work, label="Fitting", cancellable=True, on_finished=got.append)
        assert started.wait(timeout=5)
        assert task.cancel()
        service.poll()
        assert service.busy
        stop.set()
        qtbot.waitUntil(lambda: bool(got), timeout=5000)
        assert got[0].state is TaskState.CANCELLED
    finally:
        stop.set()
        service.abandon()
        service.shutdown()


# --- the garbage collector stays on the main thread (#2489) -----------------------------


class _Collections:
    """The thread of each collection of the garbage collector."""

    def __init__(self) -> None:
        self.threads: set[threading.Thread] = set()

    def __call__(self, phase: str, _info: dict[str, int]) -> None:
        if phase == "start":
            self.threads.add(threading.current_thread())


def _collector_is_free() -> bool:
    """No work holds the collector: its timer has stopped, and the setting is back."""
    from tether.gui import task_service

    return task_service._collector._timer is None and gc.isenabled()


@pytest.fixture
def collections(qtbot):
    """What collects from here on, with no earlier work left that holds the collector."""
    qtbot.waitUntil(_collector_is_free, timeout=5000)
    seen = _Collections()
    gc.callbacks.append(seen)
    yield seen
    gc.callbacks.remove(seen)
    qtbot.waitUntil(_collector_is_free, timeout=5000)


def _make_garbage(stop: threading.Event) -> None:
    """Make far more objects than one automatic collection needs, until ``stop`` is set."""
    while not stop.wait(0.001):
        for _ in range(1000):
            cycle: list[object] = []
            cycle.append(cycle)


def test_no_collection_runs_on_a_worker_thread_while_two_services_work(
    service, collections, qtbot
) -> None:
    from pyqtgraph.Qt import QtCore

    from tether.gui.task_service import TaskService

    freed_on: list[threading.Thread] = []
    waste = QtCore.QObject()
    waste.me = waste  # a cycle, so only the garbage collector frees it
    weakref.finalize(waste, lambda: freed_on.append(threading.current_thread()))
    del waste
    other = TaskService(poll_ms=5)
    first, second = threading.Event(), threading.Event()
    got = []
    try:
        service.start(_make_garbage, first, on_finished=got.append)
        other.start(_make_garbage, second, on_finished=got.append)
        qtbot.waitUntil(lambda: bool(freed_on), timeout=5000)
        first.set()  # the other one works on alone
        qtbot.waitUntil(lambda: len(got) == 1, timeout=5000)
        qtbot.wait(300)
        second.set()
        qtbot.waitUntil(lambda: len(got) == 2, timeout=5000)
    finally:
        first.set()
        second.set()
        other.abandon()
        other.shutdown()
    qtbot.waitUntil(gc.isenabled, timeout=5000)
    assert freed_on == [threading.main_thread()]
    assert collections.threads == {threading.main_thread()}


def test_what_a_running_task_leaves_is_freed_before_the_task_ends(
    service, collections, qtbot
) -> None:
    class Node:
        pass

    def work() -> bool:
        freed = threading.Event()
        node = Node()
        node.me = node
        weakref.finalize(node, freed.set)
        del node
        kept = [[] for _ in range(2 * gc.get_threshold()[0])]  # enough to make one due
        return freed.wait(timeout=5) and bool(kept)

    got = []
    service.start(work, on_finished=got.append)
    qtbot.waitUntil(lambda: bool(got), timeout=10000)
    assert got[0].value is True
    assert collections.threads == {threading.main_thread()}


@pytest.mark.parametrize("end", ["done", "failed", "cancelled", "abandoned", "refused"])
def test_the_collector_gets_its_settings_back_after_a_task(
    service, collections, qtbot, end: str
) -> None:
    limits = gc.get_threshold()
    gate = threading.Event()
    got = []

    def work(*, cancel):
        gate.wait(timeout=5)
        cancel.raise_if_cancelled()
        if end == "failed":
            raise RuntimeError("the work failed")

    if end == "refused":
        service.shutdown()
        with pytest.raises(RuntimeError):
            service.start(work, cancellable=True, on_finished=got.append)
    else:
        service.start(work, cancellable=True, on_finished=got.append)
        if end == "cancelled":
            assert service.cancel() is True
        elif end == "abandoned":
            service.abandon()
        qtbot.wait(300)
        assert not gc.isenabled()  # the work runs, also when nobody waits for it
    gate.set()
    qtbot.waitUntil(gc.isenabled, timeout=5000)
    assert gc.get_threshold() == limits
    assert [str(outcome.state) for outcome in got] == (
        [end] if end in {"done", "failed", "cancelled"} else []
    )


def test_a_collector_that_was_off_stays_off(service, collections, qtbot) -> None:
    stop = threading.Event()
    got = []
    gc.disable()
    try:
        service.start(_make_garbage, stop, on_finished=got.append)
        qtbot.wait(300)
        stop.set()
        qtbot.waitUntil(lambda: bool(got), timeout=5000)
        qtbot.wait(300)
        assert not gc.isenabled()
        assert collections.threads == set()
    finally:
        stop.set()
        gc.enable()


def test_the_collector_is_on_again_after_the_window_closed(collections, qtbot, tmp_path) -> None:
    from tether.gui.shell import TetherShell

    shell = TetherShell(preferences_file=tmp_path / "preferences.json")
    gate = threading.Event()
    try:
        task = shell._tasks.start(gate.wait, 5, on_finished=lambda _outcome: None)
    finally:
        shell.close()
        shell.window.deleteLater()
    del shell
    assert task is not None and not task.done and not gc.isenabled()
    gate.set()
    qtbot.waitUntil(gc.isenabled, timeout=5000)
