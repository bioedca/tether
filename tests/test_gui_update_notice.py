# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""The opt-in update notice in the running shell (#248), headless under pytest-qt.

What these pin, in the order the issue lists them:

* off by default: with no answer, a declined answer or the administrator override, no
  outbound connection is even attempted — a guard on ``socket`` fails the test if one is;
* allowed: a newer release gives exactly one dismissible notice, an equal or older one none;
* the check never runs on the GUI thread, and building and starting the shell does not
  wait for it;
* a failing check is silent — no bar, no status message;
* the window can close at the moment the check gives its result (#2368).

The no-network tests replace the low-level ``socket`` entry points, so they hold whatever
library a future change might use to make the request.
"""

from __future__ import annotations

import gc
import importlib.util
import json
import os
import socket
import subprocess
import sys
import threading
import time
import weakref
from pathlib import Path
from types import SimpleNamespace

import pytest

_HAS_QT = all(importlib.util.find_spec(m) is not None for m in ("pyqtgraph", "PySide6"))

pytestmark = [
    pytest.mark.gui,
    pytest.mark.skipif(not _HAS_QT, reason="pyqtgraph/PySide6 not installed"),
]


class _NoNetwork:
    """Fails loudly — and records — any attempt to resolve a name or open a connection."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self.attempts: list[tuple[str, object]] = []

        def refuse(name: str):
            def _refuse(*args: object, **_kwargs: object) -> None:
                self.attempts.append((name, args[1:] if name == "connect" else args))
                raise OSError(f"test forbids the network: {name}")

            return _refuse

        monkeypatch.setattr(socket, "getaddrinfo", refuse("getaddrinfo"))
        monkeypatch.setattr(socket, "create_connection", refuse("create_connection"))
        monkeypatch.setattr(socket.socket, "connect", refuse("connect"))
        monkeypatch.setattr(socket.socket, "connect_ex", refuse("connect_ex"))


@pytest.fixture
def no_network(monkeypatch: pytest.MonkeyPatch) -> _NoNetwork:
    return _NoNetwork(monkeypatch)


@pytest.fixture
def store(tmp_path: Path) -> tuple[Path, Path]:
    """A private settings file and an absent override."""
    return tmp_path / "settings" / "settings.json", tmp_path / "machine" / "disable-update-check"


@pytest.fixture
def window(qtbot):
    from pyqtgraph.Qt import QtWidgets

    win = QtWidgets.QMainWindow()
    menu = win.menuBar().addMenu("&Help")
    menu.addAction("&Documentation")
    menu.addSeparator()
    menu.addAction("&About Tether")
    qtbot.addWidget(win)
    win.show()
    return win, menu


def _notice(window, store, **kwargs):
    from tether.gui.update_notice import UpdateNotice

    win, menu = window
    settings, override = store
    return UpdateNotice(
        win, help_menu=menu, settings_file=settings, override_file=override, **kwargs
    )


def _version(text: str):
    from tether.gui.update_check import parse_version

    return parse_version(text)


def _settle(qtbot, notice) -> None:
    """Let a started check finish and the notice read its result."""
    thread = notice.check_thread
    if thread is not None:
        thread.join(5)
        assert not thread.is_alive()
    qtbot.waitUntil(lambda: not notice.waiting, timeout=2000)


# --- off by default ----------------------------------------------------------------


def test_with_no_answer_it_asks_and_makes_no_request(qtbot, window, store, no_network) -> None:
    from tether.gui.update_notice import QUESTION_TEXT

    notice = _notice(window, store)  # the real check, behind the socket guard
    notice.start()
    _settle(qtbot, notice)
    assert notice.asking
    assert notice.label_text == QUESTION_TEXT
    assert not notice.notice_shown
    assert notice.check_thread is None
    assert not notice.action.isChecked()
    assert no_network.attempts == []
    assert not store[0].exists()  # asking writes nothing


def test_declining_stores_the_answer_and_still_makes_no_request(
    qtbot, window, store, no_network
) -> None:
    from pyqtgraph.Qt import QtCore, QtWidgets

    from tether.gui import app_settings

    notice = _notice(window, store)
    notice.start()
    decline = window[0].findChild(QtWidgets.QPushButton, "tetherUpdateDecline")
    qtbot.mouseClick(decline, QtCore.Qt.MouseButton.LeftButton)
    _settle(qtbot, notice)
    assert app_settings.update_check_state(*store) is app_settings.UpdateCheckState.DECLINED
    assert not notice.bar.isVisible()
    assert notice.check_thread is None
    assert no_network.attempts == []


@pytest.mark.parametrize("answer", ["declined", "administrator"])
def test_a_declined_or_disabled_check_neither_asks_nor_requests(
    qtbot, window, store, no_network, answer: str
) -> None:
    from tether.gui import app_settings

    settings, override = store
    if answer == "declined":
        app_settings.record_update_consent(False, settings_file=settings)
    else:
        # The override wins even over a user who said yes.
        app_settings.record_update_consent(True, settings_file=settings)
        override.parent.mkdir(parents=True)
        override.touch()
    notice = _notice(window, store)
    notice.start()
    _settle(qtbot, notice)
    assert not notice.bar.isVisible()
    assert notice.check_thread is None
    assert no_network.attempts == []
    assert notice.action.isEnabled() is (answer == "declined")
    assert not notice.action.isChecked()


def test_the_real_shell_makes_no_request_until_asked(qtbot, no_network) -> None:
    """End to end through ``create_shell``: a fresh user gets the question and no request."""
    from pyqtgraph.Qt import QtCore

    from tether.gui.app import create_shell
    from tether.gui.update_notice import NOTICE_OBJECT_NAME

    _app, shell = create_shell([], splash=False)
    qtbot.addWidget(shell.window)
    try:
        shell.window.show()
        notice = shell.window.findChild(QtCore.QObject, NOTICE_OBJECT_NAME)
        assert notice is not None
        qtbot.waitUntil(lambda: notice.asking, timeout=2000)
        assert notice.action in shell.help_menu.actions()
        # About stays the last item of the Help menu.
        assert shell.help_menu.actions()[-1].text() == "&About Tether"
        _settle(qtbot, notice)
        assert no_network.attempts == []
    finally:
        shell.close()


# --- where the question shows (#1930) ------------------------------------------------


@pytest.fixture
def asking_shell(qtbot, no_network):
    """The real shell of a first start, shown, with the question in its window."""
    from pyqtgraph.Qt import QtCore

    from tether.gui.app import create_shell
    from tether.gui.update_notice import NOTICE_OBJECT_NAME

    _app, shell = create_shell([], splash=False)
    qtbot.addWidget(shell.window)
    try:
        shell.window.show()
        notice = shell.window.findChild(QtCore.QObject, NOTICE_OBJECT_NAME)
        qtbot.waitUntil(lambda: notice.asking, timeout=2000)
        yield shell, notice
    finally:
        shell.close()


def _in_window(shell, widget):
    """The rectangle of ``widget`` in the coordinates of the shell's window."""
    from pyqtgraph.Qt import QtCore

    return QtCore.QRect(widget.mapTo(shell.window, QtCore.QPoint(0, 0)), widget.size())


def test_the_question_shows_whole_in_a_900_px_window(qtbot, asking_shell) -> None:
    from pyqtgraph.Qt import QtWidgets

    shell, notice = asking_shell
    shell.window.resize(900, shell.window.minimumSizeHint().height())
    qtbot.waitUntil(lambda: shell.window.width() == 900, timeout=2000)
    qtbot.wait(20)

    # A banner over the section area, in no toolbar.
    assert not any(
        bar.isAncestorOf(notice.bar) for bar in shell.window.findChildren(QtWidgets.QToolBar)
    )
    bar, page = _in_window(shell, notice.bar), _in_window(shell, shell.section_stack)
    assert bar.bottom() < page.top()
    assert (bar.left(), bar.width()) == (page.left(), page.width())
    # The whole text, and both buttons at the size they ask for.
    label = notice.bar.findChild(QtWidgets.QLabel)
    assert label.isVisible()
    assert label.height() >= label.heightForWidth(label.width())
    assert bar.contains(_in_window(shell, label))
    for name in ("tetherUpdateAllow", "tetherUpdateDecline"):
        button = shell.window.findChild(QtWidgets.QPushButton, name)
        assert button.isVisible()
        assert button.width() >= button.sizeHint().width()
        assert bar.contains(_in_window(shell, button))
        assert shell.window.rect().contains(_in_window(shell, button))


def test_the_first_use_hint_does_not_cover_the_question(qtbot, asking_shell) -> None:
    """The hint of the first section shows at the same first start, on the page (#1938)."""
    shell, notice = asking_shell
    card = shell.hint_card
    assert card is not None
    qtbot.waitUntil(
        lambda: not _in_window(shell, card).intersects(_in_window(shell, notice.bar)), timeout=2000
    )
    below = _in_window(shell, card).y()
    notice.answer(False)
    # With the question gone the page moves up, and the hint with it.
    qtbot.waitUntil(lambda: _in_window(shell, card).y() < below, timeout=2000)


def _over_the_card(shell) -> set[str]:
    """What a click on the first-use hint reaches that is not the hint, by class name."""
    from pyqtgraph.Qt import QtCore

    card, window = shell.hint_card, shell.window
    rows = range(1, card.height(), 8)
    points = [QtCore.QPoint(x, y) for x in range(1, card.width(), 8) for y in rows]
    hits = [window.childAt(card.mapTo(window, point)) for point in points]
    return {type(w).__name__ for w in hits if w is not card and not card.isAncestorOf(w)}


def test_the_first_use_hint_stays_over_the_page_when_a_dock_tab_is_selected(
    qtbot, asking_shell, tmp_path
) -> None:
    """#2189: Qt raises the central widget of the window each time a dock tab is selected."""
    from pyqtgraph.Qt import QtWidgets

    from test_shell_basics import _store

    shell, notice = asking_shell
    assert shell.load_project(_store(tmp_path).path) is not None
    [tabs] = [
        bar
        for bar in shell.window.findChildren(QtWidgets.QTabBar)
        if bar.isVisible() and "Factor review" in [bar.tabText(i) for i in range(bar.count())]
    ]
    assert notice.asking and _over_the_card(shell) == set()
    shell.show_factor_review()
    assert _over_the_card(shell) == set()
    tabs.setCurrentIndex(1 - tabs.currentIndex())
    assert _over_the_card(shell) == set()
    notice.answer(False)
    qtbot.waitUntil(lambda: not notice.bar.isVisible(), timeout=2000)
    assert _over_the_card(shell) == set()
    shell.show_factor_review()
    assert _over_the_card(shell) == set()


def test_reset_layout_in_a_maximized_window_leaves_the_question_in_place(
    qtbot, asking_shell
) -> None:
    shell, notice = asking_shell
    shell.window.showMaximized()
    qtbot.waitUntil(shell.window.isMaximized, timeout=2000)
    shell.reset_layout_action.trigger()
    qtbot.wait(20)
    bar = _in_window(shell, notice.bar)
    assert notice.asking
    assert not bar.intersects(_in_window(shell, shell.window.menuBar()))
    assert not bar.intersects(_in_window(shell, shell.section_bar))
    assert bar.bottom() < _in_window(shell, shell.section_stack).top()


def test_a_window_deleted_before_the_loop_runs_drops_the_queued_start(
    qtbot, store, no_network
) -> None:
    """The queued start goes with the window, so it never runs on a deleted notice."""
    from pyqtgraph.Qt import QtCore, QtWidgets

    from tether.gui.update_notice import install_update_notice

    settings, override = store
    win = QtWidgets.QMainWindow()
    menu = win.menuBar().addMenu("&Help")
    install_update_notice(win, help_menu=menu, settings_file=settings, override_file=override)
    win.deleteLater()
    QtCore.QCoreApplication.sendPostedEvents(None, QtCore.QEvent.Type.DeferredDelete)
    # The zero-delay timer's moment passes. Had it outlived the notice, its start would
    # raise on the deleted C++ object here, and pytest-qt would fail the test.
    qtbot.wait(20)
    assert no_network.attempts == []


# --- allowed -----------------------------------------------------------------------


def _allow(store) -> None:
    from tether.gui import app_settings

    app_settings.record_update_consent(True, settings_file=store[0])


def test_a_newer_release_gives_exactly_one_dismissible_notice(qtbot, window, store) -> None:
    from pyqtgraph.Qt import QtCore, QtWidgets

    from tether.gui.update_check import RELEASES_PAGE

    _allow(store)
    calls: list[str] = []

    def check():
        calls.append(threading.current_thread().name)
        return _version("v99.0.0")

    notice = _notice(window, store, check=check)
    notice.start()
    notice.start()  # a second start in the same run asks nothing more
    _settle(qtbot, notice)
    qtbot.waitUntil(lambda: notice.notice_shown, timeout=2000)
    assert len(calls) == 1
    assert calls[0] != threading.main_thread().name
    assert notice.shown_version == _version("99.0.0")
    assert "Tether 99.0.0 is available" in notice.label_text
    assert f'href="{RELEASES_PAGE}"' in notice.label_text
    assert notice.action.isChecked()
    bars = window[0].findChildren(QtWidgets.QWidget, "tetherUpdateBar")
    assert len(bars) == 1

    # A late duplicate result does not stack a second notice.
    notice._on_result(_version("v100.0.0"))
    assert notice.shown_version == _version("99.0.0")

    dismiss = window[0].findChild(QtWidgets.QPushButton, "tetherUpdateDismiss")
    qtbot.mouseClick(dismiss, QtCore.Qt.MouseButton.LeftButton)
    assert not notice.bar.isVisible()
    assert not notice.notice_shown


def test_the_link_opens_only_the_fixed_releases_page(
    qtbot, window, store, monkeypatch: pytest.MonkeyPatch
) -> None:
    from tether.gui import about
    from tether.gui.update_check import RELEASES_PAGE

    opened: list[str] = []
    monkeypatch.setattr(about, "open_external", lambda url: opened.append(url) or True)
    _allow(store)
    notice = _notice(window, store, check=lambda: _version("v99.0.0"))
    notice.start()
    _settle(qtbot, notice)
    qtbot.waitUntil(lambda: notice.notice_shown, timeout=2000)
    notice._label.linkActivated.emit("https://example.invalid/not-this")
    assert opened == [RELEASES_PAGE]


@pytest.mark.parametrize("tag", ["v1.0.0", "v0.8.0"])
def test_an_equal_or_older_release_gives_no_notice(qtbot, window, store, tag: str) -> None:
    from tether.gui.update_check import check_for_update

    _allow(store)
    payload = json.dumps({"tag_name": tag}).encode()
    notice = _notice(window, store, check=lambda: check_for_update("1.0.0", fetch=lambda: payload))
    notice.start()
    _settle(qtbot, notice)
    assert notice.check_thread is not None
    assert not notice.bar.isVisible()


def test_a_failing_check_is_silent(qtbot, window, store) -> None:
    _allow(store)

    def boom():
        raise RuntimeError("anything at all")

    notice = _notice(window, store, check=boom)
    notice.start()
    _settle(qtbot, notice)
    assert not notice.bar.isVisible()
    assert window[0].statusBar().currentMessage() == ""


def test_the_real_check_with_no_network_is_silent(qtbot, window, store, no_network) -> None:
    """The real request, refused at the socket: it was tried, and the user sees nothing."""
    _allow(store)
    notice = _notice(window, store)
    notice.start()
    _settle(qtbot, notice)
    assert no_network.attempts  # the allowed check did try to connect
    assert not notice.bar.isVisible()
    assert window[0].statusBar().currentMessage() == ""


def test_a_result_after_the_answer_changed_is_not_shown(qtbot, window, store) -> None:
    from tether.gui import app_settings

    _allow(store)
    release = threading.Event()

    def slow():
        release.wait(5)
        return _version("v99.0.0")

    notice = _notice(window, store, check=slow)
    notice.start()
    app_settings.record_update_consent(False, settings_file=store[0])
    release.set()
    _settle(qtbot, notice)
    assert not notice.bar.isVisible()


# --- never in the way --------------------------------------------------------------


def test_a_slow_check_delays_neither_the_shell_nor_the_start(
    qtbot, monkeypatch: pytest.MonkeyPatch
) -> None:
    """With the check allowed and the network hanging, startup takes no longer."""
    from pyqtgraph.Qt import QtCore

    from tether.gui import app_settings, update_notice
    from tether.gui.app import create_shell

    app_settings.record_update_consent(True)  # the conftest's private store
    release = threading.Event()
    ran_on: list[str] = []

    def hanging():
        ran_on.append(threading.current_thread().name)
        release.wait(10)

    monkeypatch.setattr(update_notice, "check_for_update", hanging)
    try:
        _app, shell = create_shell([], splash=False)
        qtbot.addWidget(shell.window)
        notice = shell.window.findChild(QtCore.QObject, update_notice.NOTICE_OBJECT_NAME)
        # Building the shell did not start the check: it is queued for the event loop.
        assert notice.check_thread is None
        qtbot.waitUntil(lambda: notice.check_thread is not None, timeout=2000)
        # The queued start has returned to the event loop while the check still hangs,
        # and the check is not on the GUI thread.
        qtbot.waitUntil(lambda: bool(ran_on), timeout=2000)
        assert ran_on[0] != threading.main_thread().name
        assert notice.check_thread.daemon  # a hung check cannot keep the app alive
        assert notice.check_thread.is_alive()
        assert not notice.bar.isVisible()
    finally:
        release.set()
        shell.close()


def test_start_returns_at_once_while_the_check_hangs(qtbot, window, store) -> None:
    _allow(store)
    release = threading.Event()
    notice = _notice(window, store, check=lambda: release.wait(10))
    try:
        started = time.monotonic()
        notice.start()
        assert time.monotonic() - started < 0.5
        assert notice.check_thread.is_alive()
    finally:
        release.set()
        _settle(qtbot, notice)


# Closes a window over and over at the moment its check gives the result. Run in a process of
# its own, because the fault it looks for (#2368) ends the process.
_CLOSE_AS_THE_CHECK_ANSWERS = """
import faulthandler, sys, time
from pathlib import Path

import shiboken6
from pyqtgraph.Qt import QtWidgets

from tether.gui import app_settings
from tether.gui.update_notice import UpdateNotice

faulthandler.enable()
app = QtWidgets.QApplication([])
folder = Path(sys.argv[1])
files = {"settings_file": folder / "settings.json", "override_file": folder / "none"}
app_settings.record_update_consent(True, settings_file=files["settings_file"])
sys.setswitchinterval(1e-6)  # the two threads take turns as often as they can
closed, end = 0, time.monotonic() + 2.5
while time.monotonic() < end:
    window = QtWidgets.QMainWindow()
    asked = []
    notice = UpdateNotice(
        window, check=lambda: asked.append(1), result_file=folder / "none", **files
    )
    notice.start()
    while not asked:
        time.sleep(0)
    shiboken6.delete(window)
    notice.check_thread.join(5)
    assert not notice.check_thread.is_alive()
    closed += 1
print("closed", closed > 0)
"""


def test_the_window_can_close_as_the_check_gives_its_result(tmp_path) -> None:
    result = subprocess.run(
        [sys.executable, "-c", _CLOSE_AS_THE_CHECK_ANSWERS, str(tmp_path)],
        capture_output=True,
        text=True,
        timeout=60,
        env={**os.environ, "QT_QPA_PLATFORM": "offscreen"},
    )
    assert result.returncode == 0, result.stderr[-2000:]
    assert result.stdout.strip() == "closed True"


@pytest.mark.parametrize("ends", ["returns", "raises"])
def test_no_collection_runs_on_the_threads_of_the_notice(qtbot, window, store, ends: str) -> None:
    """The check and the install job leave the garbage collector to the main thread (#2489)."""
    from tether.gui import app_settings

    app_settings.record_update_consent(True, settings_file=store[0])
    ran: list[str] = []
    collected_on: set[threading.Thread] = set()

    def note(phase: str, _info: dict[str, int]) -> None:
        collected_on.add(threading.current_thread())

    class Node:
        pass

    def work(step: str, result=None):
        freed = threading.Event()
        cycle = Node()
        cycle.me = cycle
        weakref.finalize(cycle, freed.set)
        del cycle
        kept = [[] for _ in range(20 * gc.get_threshold()[0])]  # enough to make many due
        assert freed.wait(5) and kept
        ran.append(step)
        if ends == "raises" and step != "check":
            raise RuntimeError(step)
        return result

    download = store[0].parent / "download" / "installer.sh"
    download.parent.mkdir()

    qtbot.waitUntil(gc.isenabled, timeout=5000)
    gc.callbacks.append(note)
    try:
        notice = _notice(
            window,
            store,
            check=lambda: work("check", _version("v99.0.0")),
            can_install=lambda _version: True,
            download=lambda *_a, **_k: work(
                "download",
                SimpleNamespace(outcome=SimpleNamespace(value="downloaded"), path=download),
            ),
            verify=lambda *_a, **_k: work("verify"),
        )
        notice.start()
        qtbot.waitUntil(lambda: notice.notice_shown, timeout=10000)
        notice.install()
        qtbot.waitUntil(lambda: not notice.waiting, timeout=10000)
        qtbot.waitUntil(gc.isenabled, timeout=5000)
    finally:
        gc.callbacks.remove(note)
    assert ran == (["check", "download"] if ends == "raises" else ["check", "download", "verify"])
    assert collected_on == {threading.main_thread()}


# --- the Help menu toggle ----------------------------------------------------------


def test_the_help_menu_changes_the_answer(qtbot, window, store) -> None:
    from tether.gui import app_settings

    calls: list[int] = []
    notice = _notice(window, store, check=lambda: calls.append(1))
    notice.start()
    assert notice.asking

    notice.action.trigger()  # tick: allowed, and the check runs now
    _settle(qtbot, notice)
    assert app_settings.update_check_state(*store) is app_settings.UpdateCheckState.ALLOWED
    assert not notice.asking
    assert calls == [1]

    notice.action.trigger()  # untick: declined
    assert app_settings.update_check_state(*store) is app_settings.UpdateCheckState.DECLINED
    assert not notice.action.isChecked()
    assert calls == [1]


def test_the_menu_item_sits_before_about(window, store) -> None:
    notice = _notice(window, store)
    actions = window[1].actions()
    assert actions.index(notice.action) == len(actions) - 3  # item, separator, About
    assert notice.action.text() == "Check for new releases at startup"


@pytest.mark.parametrize("stored", [None, False])
def test_accepting_runs_the_check_even_when_the_answer_cannot_be_saved(
    qtbot, window, store, monkeypatch: pytest.MonkeyPatch, stored: bool | None
) -> None:
    # Codex review on PR #1186: a failed save used to re-read the old answer, so
    # accepting the question hid it and then never ran the check.
    from tether.gui import app_settings

    if stored is not None:
        app_settings.record_update_consent(stored, settings_file=store[0])

    def no_disk(*_args: object, **_kwargs: object) -> None:
        raise PermissionError("read-only home")

    monkeypatch.setattr(app_settings, "record_update_consent", no_disk)
    notice = _notice(window, store, check=lambda: _version("v99.0.0"))
    notice.start()
    notice.answer(True)
    _settle(qtbot, notice)
    qtbot.waitUntil(lambda: notice.notice_shown, timeout=2000)
    assert notice.action.isChecked()


def test_declining_wins_for_the_session_even_when_it_cannot_be_saved(
    qtbot, window, store, monkeypatch: pytest.MonkeyPatch
) -> None:
    # The other half of the same finding: with *allowed* stored, a decline that cannot
    # be saved must still untick the item and keep an in-flight result off the screen.
    from tether.gui import app_settings

    _allow(store)
    release = threading.Event()

    def slow():
        release.wait(5)
        return _version("v99.0.0")

    def no_disk(*_args: object, **_kwargs: object) -> None:
        raise PermissionError("read-only home")

    notice = _notice(window, store, check=slow)
    notice.start()
    monkeypatch.setattr(app_settings, "record_update_consent", no_disk)
    notice.action.trigger()  # untick
    release.set()
    _settle(qtbot, notice)
    assert not notice.action.isChecked()
    assert not notice.bar.isVisible()


def test_the_override_still_wins_over_an_answer_given_this_session(qtbot, window, store) -> None:
    from tether.gui import app_settings

    settings, override = store
    notice = _notice(window, store, check=lambda: _version("v99.0.0"))
    notice.start()
    override.parent.mkdir(parents=True)
    override.touch()
    notice.answer(True)
    _settle(qtbot, notice)
    assert notice.state() is app_settings.UpdateCheckState.DISABLED_BY_ADMINISTRATOR
    assert notice.check_thread is None
    assert not notice.action.isEnabled()


def test_the_test_suite_never_touches_the_real_consent_store() -> None:
    # Codex review on PR #1186: on macOS the store lives under the home folder, which
    # XDG_CONFIG_HOME and LOCALAPPDATA do not move. tests/conftest.py must isolate it on
    # every system, or a test that records an answer overwrites the user's own.
    import os

    from tether.gui import app_settings

    private = Path(os.environ["XDG_STATE_HOME"]).resolve()
    assert app_settings.settings_path().resolve().is_relative_to(private)


def test_a_failed_save_says_so_and_the_session_still_follows_the_answer(
    qtbot, window, store, monkeypatch: pytest.MonkeyPatch
) -> None:
    from tether.gui import app_settings

    def no_disk(*_args: object, **_kwargs: object) -> None:
        raise PermissionError("read-only home")

    monkeypatch.setattr(app_settings, "record_update_consent", no_disk)
    notice = _notice(window, store, check=lambda: None)
    notice.start()
    notice.answer(False)
    assert "Could not save the answer" in window[0].statusBar().currentMessage()
    assert not notice.bar.isVisible()
