# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""The shell's desktop basics (#629): shortcuts, Close project and Quit, the Help menu
with its About box, opening a dropped ``.tether`` file, the start page, and the
``Import`` menu that used to be named ``Legacy``.

All ``@pytest.mark.gui`` and headless: they build a real :class:`TetherShell` on the
pytest-qt ``QApplication``. Opening a browser or a file manager goes through
:func:`tether.gui.about.open_external`, and quitting through the shell module's
``_quit_application``; the tests replace both, so nothing leaves the test process.
"""

from __future__ import annotations

import datetime as dt
import functools
import importlib.util
import subprocess
import sys
import threading
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

pytest.importorskip("h5py")

_HAS_QT = all(importlib.util.find_spec(m) is not None for m in ("pyqtgraph", "PySide6"))
_needs_qt = pytest.mark.skipif(not _HAS_QT, reason="pyqtgraph/PySide6 not installed")

pytestmark = [pytest.mark.gui, _needs_qt]


@pytest.fixture
def shell(qapp, qtbot):
    from tether.gui.shell import TetherShell

    s = TetherShell()
    qtbot.addWidget(s.window)
    yield s
    s.close()


@pytest.fixture
def opened(monkeypatch):
    """Record every URL the shell would open, instead of opening it."""
    from tether.gui import about

    urls: list[str] = []
    monkeypatch.setattr(about, "open_external", lambda url: urls.append(url) or True)
    return urls


def _store(tmp_path, *, name="basics.tether", n=2):
    from _analysis_store import build_store_with_channels

    rng = np.random.default_rng(0)
    donor = rng.uniform(400.0, 800.0, size=(n, 10))
    acceptor = rng.uniform(200.0, 600.0, size=(n, 10))
    project, _keys = build_store_with_channels(tmp_path, donor, acceptor, name=name)
    return project


def _action(menu, text):
    return next(a for a in menu.actions() if a.text() == text)


def _menu_actions(window):
    # Walk the menus as children of the window: calling QAction.menu() on a menu-bar
    # action makes PySide6 drop the Python owner of the menu's actions.
    from pyqtgraph.Qt import QtWidgets

    for menu in window.findChildren(QtWidgets.QMenu):
        yield from menu.actions()


def _mime(paths):
    from pyqtgraph.Qt import QtCore

    mime = QtCore.QMimeData()
    mime.setUrls([QtCore.QUrl.fromLocalFile(str(p)) for p in paths])
    return mime


def _drag_and_drop(qapp, window, paths):
    """Send a drag-enter then a drop, as a real drag does.

    Qt delivers a drop to the widget that accepted the drag-enter, so a bare drop
    event reaches nothing.
    """
    from pyqtgraph.Qt import QtCore, QtGui

    mime = _mime(paths)
    args = (
        QtCore.Qt.DropAction.CopyAction,
        mime,
        QtCore.Qt.MouseButton.NoButton,
        QtCore.Qt.KeyboardModifier.NoModifier,
    )
    enter = QtGui.QDragEnterEvent(QtCore.QPoint(10, 10), *args)
    enter.ignore()
    qapp.sendEvent(window, enter)
    drop = QtGui.QDropEvent(QtCore.QPointF(10, 10), *args)
    drop.ignore()
    qapp.sendEvent(window, drop)
    return enter, drop


# --- shortcuts ---------------------------------------------------------------


@pytest.mark.parametrize(
    ("text", "standard", "fallback"),
    [
        ("&Open project…", "Open", "Ctrl+O"),
        ("&Close project", "Close", "Ctrl+W"),
        ("&Quit", "Quit", "Ctrl+Q"),
    ],
)
def test_file_actions_carry_the_platform_standard_keys(shell, text, standard, fallback) -> None:
    from pyqtgraph.Qt import QtGui

    std = QtGui.QKeySequence.keyBindings(getattr(QtGui.QKeySequence.StandardKey, standard))
    shortcuts = [s.toString() for s in _action(shell.file_menu, text).shortcuts()]
    # The platform's own keys first, then the common chord when the table lacks it
    # (Quit: none on Windows, only the Exit key on a generic Linux desktop).
    assert shortcuts[: len(std)] == [s.toString() for s in std]
    assert QtGui.QKeySequence(fallback).toString() in shortcuts
    assert len(shortcuts) == len(set(shortcuts))


def test_help_for_this_page_has_the_platform_help_key(shell) -> None:
    from pyqtgraph.Qt import QtGui

    std = QtGui.QKeySequence.keyBindings(QtGui.QKeySequence.StandardKey.HelpContents)
    shortcuts = [s.toString() for s in _action(shell.help_menu, "Help for this &page").shortcuts()]
    assert shortcuts[: len(std)] == [s.toString() for s in std]
    assert "F1" in shortcuts
    # The key opens the guide of the page now (#1938); Documentation keeps no key.
    assert _action(shell.help_menu, "&Documentation").shortcuts() == []


def test_no_menu_shortcut_shadows_a_curation_or_reserved_key(shell) -> None:
    # Every chord of every menu action, against the whole default keymap — which
    # includes the reserved tMAVEN C/V no-ops (PRD §7.3).
    bound = set(shell.keymap.bindings)
    checked = 0
    for action in _menu_actions(shell.window):
        for sequence in action.shortcuts():
            for i in range(sequence.count()):
                combo = sequence[i]
                chord = (int(combo.key().value), int(combo.keyboardModifiers().value))
                assert chord not in bound, (action.text(), sequence.toString())
                checked += 1
    assert checked >= 4


#: Set to the literal ``1`` by the required CI ``test`` job on all three operating systems (#855).
REQUIRE_ACTIVATION_ENV = "TETHER_REQUIRE_WINDOW_ACTIVATION"


def _activate(shell, qtbot):
    """Show and activate the shell window, for a test that sends a real key chord.

    A platform plugin that does not activate windows (``QT_QPA_PLATFORM=minimal``, for one)
    cannot deliver a window shortcut, so the test skips there. The required CI ``test`` job
    sets ``TETHER_REQUIRE_WINDOW_ACTIVATION=1``, and under it the same timeout **fails** the
    test: pytest exits 0 when a test skips, so a leg whose plugin stopped activating windows
    would stay green without exercising the shortcut key path. This is the rule
    ``TETHER_REQUIRE_SIDECAR`` applies to the live sidecar tests (``tests/_sidecar_gate.py``).
    """
    import os

    from pyqtgraph.Qt import QtWidgets

    shell.show()
    qtbot.waitExposed(shell.window)
    shell.window.activateWindow()
    try:
        qtbot.waitUntil(lambda: QtWidgets.QApplication.activeWindow() is shell.window, timeout=2000)
    except qtbot.TimeoutError:
        if os.environ.get(REQUIRE_ACTIVATION_ENV) == "1":
            pytest.fail(
                f"{REQUIRE_ACTIVATION_ENV}=1 but the platform plugin did not activate the window: "
                "this job requires the keyboard-shortcut tests to run",
                pytrace=False,
            )
        pytest.skip("the platform plugin did not activate the window")


def _never_active(monkeypatch, qtbot):
    """Make the activation wait in ``_activate`` time out, as on a plugin that never activates."""

    def time_out(*_args, **_kwargs):
        raise qtbot.TimeoutError("forced activation timeout")

    monkeypatch.setattr(qtbot, "waitUntil", time_out)


def test_an_activation_timeout_fails_where_activation_is_required(shell, qtbot, monkeypatch):
    """#855: with the switch set, a window that does not activate fails the test, not skips it."""
    monkeypatch.setenv(REQUIRE_ACTIVATION_ENV, "1")
    _never_active(monkeypatch, qtbot)
    with pytest.raises(pytest.fail.Exception, match=REQUIRE_ACTIVATION_ENV):
        _activate(shell, qtbot)


@pytest.mark.parametrize("value", [None, "", "0", "true"])
def test_an_activation_timeout_skips_where_activation_is_not_required(
    shell, qtbot, monkeypatch, value
):
    """#855: without the literal ``1`` a local run on such a plugin still skips."""
    if value is None:
        monkeypatch.delenv(REQUIRE_ACTIVATION_ENV, raising=False)
    else:
        monkeypatch.setenv(REQUIRE_ACTIVATION_ENV, value)
    _never_active(monkeypatch, qtbot)
    with pytest.raises(pytest.skip.Exception, match="did not activate"):
        _activate(shell, qtbot)


def test_the_ci_test_job_requires_window_activation():
    """#855: every leg of the required ``test`` job sets the switch, so key tests cannot skip."""
    import yaml

    ci = Path(__file__).resolve().parents[1] / ".github" / "workflows" / "ci.yml"
    job = yaml.safe_load(ci.read_text(encoding="utf-8"))["jobs"]["test"]
    assert job["strategy"]["matrix"]["os"] == ["ubuntu-latest", "macos-latest", "windows-latest"]
    assert job["env"][REQUIRE_ACTIVATION_ENV] == "1"
    for step in job["steps"]:  # a step-level env could override the job's
        assert REQUIRE_ACTIVATION_ENV not in (step.get("env") or {}), step.get("name")


def _press(qtbot, widget, action):
    combo = action.shortcuts()[0][0]
    qtbot.keyClick(widget, combo.key(), combo.keyboardModifiers())


def test_the_help_key_works_with_focus_in_the_molecule_list(shell, qtbot, opened) -> None:
    from tether.gui import help_links

    _activate(shell, qtbot)
    shell.molecule_list.setFocus()
    _press(qtbot, shell.molecule_list, _action(shell.help_menu, "Help for this &page"))
    # The molecule list is in the Browser dock, so F1 opens the Browser's guide (#1938).
    assert opened == [help_links.DOCK_TOPICS["curate-browser"].url()]


@pytest.mark.parametrize("surface", ["molecule_list", "movie_switcher"])
def test_the_close_key_works_with_focus_outside_a_text_field(
    shell, qtbot, tmp_path, surface
) -> None:
    project = _store(tmp_path)
    shell.load_project(project.path)
    _activate(shell, qtbot)
    widget = getattr(shell, surface)
    widget.setFocus()
    _press(qtbot, widget, _action(shell.file_menu, "&Close project"))
    assert shell.project_path is None
    assert project.lock_owner() is None


# --- Close project and Quit ----------------------------------------------------


def test_close_project_releases_the_lock_and_shows_the_start_page(shell, tmp_path) -> None:
    project = _store(tmp_path)
    assert shell.load_project(project.path) is not None
    close = _action(shell.file_menu, "&Close project")
    assert close.isEnabled()
    assert project.lock_owner() is not None
    assert not shell.start_page_visible

    close.trigger()

    assert shell.project_path is None
    assert project.lock_owner() is None
    assert shell.molecule_list.count() == 0
    assert shell.start_page_visible
    assert not close.isEnabled()
    assert "Closed basics.tether" in shell.status_message


def test_the_empty_browser_panel_shows_no_stub_text(shell, tmp_path) -> None:
    # #1031: with no project open the movie box holds no invented movie id and is
    # disabled, and the category hint uses user words, not focus-contract terms. The
    # category editor's button (#633) waits for traces like the other curation controls.
    switcher = shell.movie_switcher
    assert switcher.count() == 0
    assert not switcher.isEnabled()
    button = shell.categories_button
    assert not button.isEnabled()
    hint = button.toolTip()
    assert hint
    for term in ("keymap", "exempt", "text-entry", "placeholder"):
        assert term not in hint.lower()

    # Opening a project enables the box and fills it from /movies (#356), never with an
    # invented id; closing the project empties and disables it again. This store records
    # no movie file, so its one movie is listed by its movie_id and cannot be chosen.
    shell.load_project(_store(tmp_path).path)
    assert switcher.isEnabled()
    assert switcher.findText("movie-0") == -1
    assert [switcher.itemData(i) for i in range(switcher.count())] == ["mov-1"]
    assert switcher.itemText(0) == "mov-1 (no movie file recorded)"
    assert shell.close_project()
    assert not switcher.isEnabled()
    assert switcher.count() == 0


def test_a_closed_project_opens_writable_in_another_shell(qapp, qtbot, shell, tmp_path) -> None:
    from tether.gui.shell import TetherShell

    project = _store(tmp_path)
    shell.load_project(project.path)
    shell.close_project()
    other = TetherShell()
    qtbot.addWidget(other.window)
    try:
        assert other.load_project(project.path) is not None
        assert "read-only" not in other.status_message
    finally:
        other.close()


def test_close_project_without_a_project_reports_it(shell) -> None:
    assert shell.close_project() is False
    assert "no project is open" in shell.status_message


def test_quit_releases_the_lock_and_quits(shell, tmp_path, monkeypatch) -> None:
    from tether.gui import shell as shell_module

    quits: list[bool] = []
    monkeypatch.setattr(shell_module, "_quit_application", lambda: quits.append(True))
    project = _store(tmp_path)
    shell.load_project(project.path)

    _action(shell.file_menu, "&Quit").trigger()

    assert quits == [True]
    assert project.lock_owner() is None


# --- Help menu and About -------------------------------------------------------


def test_help_menu_lists_its_actions(shell) -> None:
    labels = [a.text() for a in shell.help_menu.actions() if not a.isSeparator()]
    assert labels == [
        "Help for this &page",
        "&Documentation",
        "Keyboard &shortcuts…",
        "&Edit keyboard shortcuts…",
        "Open &log folder",
        "&About Tether",
    ]


def test_documentation_opens_the_installed_versions_docs(shell, opened) -> None:
    from tether.gui import about

    assert shell.open_documentation() is True
    assert opened == [about.docs_url()]


def test_keyboard_shortcuts_opens_the_cheat_sheet(shell) -> None:
    _action(shell.help_menu, "Keyboard &shortcuts…").trigger()
    assert shell.cheatsheet.dialog.isVisible()
    shell.cheatsheet.dialog.close()


def test_log_folder_shows_only_when_the_folder_exists(shell, tmp_path, monkeypatch, opened) -> None:
    from tether.gui import about

    action = _action(shell.help_menu, "Open &log folder")
    monkeypatch.setattr(about, "log_folder", lambda: None)
    shell.help_menu.aboutToShow.emit()
    assert not action.isVisible()
    assert shell.open_log_folder() is False

    monkeypatch.setattr(about, "log_folder", lambda: tmp_path)
    shell.help_menu.aboutToShow.emit()
    assert action.isVisible()
    assert shell.open_log_folder() is True
    assert opened and opened[0].startswith("file:")


def test_about_shows_the_version_and_copies_it(shell) -> None:
    from pyqtgraph.Qt import QtWidgets

    from tether import __version__

    about_box = shell.show_about()
    rows = dict(about_box.rows)
    assert rows["Version"] == __version__
    assert {"Commit", "Base stack", "Sidecar stack", "Deep stack"} <= set(rows)
    about_box.copy_button.click()
    copied = QtWidgets.QApplication.clipboard().text()
    assert f"Version: {__version__}" in copied
    assert copied == about_box.text()
    about_box.dialog.close()


@pytest.mark.parametrize(
    ("version", "expected"),
    [
        ("1.0.0", "https://bioedca.github.io/tether/1.0/"),
        ("1.2.3", "https://bioedca.github.io/tether/1.2/"),
        ("1.0.0rc4", "https://bioedca.github.io/tether/latest/"),
        ("1.0.0rc4.dev19+g4d1aaef61", "https://bioedca.github.io/tether/latest/"),
        ("0.0.0+unknown", "https://bioedca.github.io/tether/latest/"),
    ],
)
def test_docs_url_follows_the_published_labels(version, expected) -> None:
    from tether.gui.about import docs_url

    assert docs_url(version) == expected
    assert docs_url(version, "tutorial/") == f"{expected}tutorial/"


def test_build_commit_reads_the_recorded_or_local_commit() -> None:
    from tether.gui.about import build_commit

    assert build_commit("1.0.0", "abc1234def") == "abc1234def"
    assert build_commit("1.0.0rc4.dev19+g4d1aaef61") == "4d1aaef61"
    assert build_commit("1.0.0rc4.dev19+g4d1aaef61.d20261112") == "4d1aaef61"
    assert build_commit("1.0.0") is None


def test_sidecar_line_reads_the_sidecar_env_without_a_path(tmp_path, monkeypatch) -> None:
    from tether.gui import about

    prefix = tmp_path / "sidecar"
    (prefix / "bin").mkdir(parents=True)
    (prefix / "bin" / "python").write_text("")
    meta = prefix / "conda-meta"
    meta.mkdir()
    for record in ("python-3.11.9-h_0_cpython", "numpy-1.26.4-py311_0", "pyqt-5.15.11-py311_2"):
        (meta / f"{record}.json").write_text("{}")
    (prefix / "lib" / "python3.11" / "site-packages" / "tmaven-0.3.0.dist-info").mkdir(parents=True)
    monkeypatch.setenv("TETHER_SIDECAR_PYTHON", str(prefix / "bin" / "python"))

    line = dict(about.about_rows())["Sidecar stack"]

    assert line == "Python 3.11.9, NumPy 1.26.4, PyQt5 5.15.11, tMAVEN 0.3.0"
    assert str(tmp_path) not in about.about_text()


def test_sidecar_line_says_when_no_sidecar_is_found(tmp_path, monkeypatch) -> None:
    from tether.gui import about
    from tether.idealize import driver

    monkeypatch.setenv("TETHER_SIDECAR_PYTHON", str(tmp_path / "missing" / "python"))
    assert dict(about.about_rows())["Sidecar stack"].startswith("not found")
    monkeypatch.delenv("TETHER_SIDECAR_PYTHON")
    monkeypatch.setattr(driver, "bundled_sidecar_python", lambda: None)
    assert dict(about.about_rows())["Sidecar stack"].startswith("not found")


# --- drop to open ----------------------------------------------------------------


def test_a_dropped_tether_file_opens(shell, tmp_path, qapp) -> None:
    project = _store(tmp_path)
    enter, drop = _drag_and_drop(qapp, shell.window, [project.path])
    assert enter.isAccepted()
    assert drop.isAccepted()
    assert shell.project_path == Path(project.path)
    assert shell.molecule_list.count() == 2


def test_a_dropped_file_of_another_type_is_refused(shell, tmp_path, qapp) -> None:
    other = tmp_path / "movie.tif"
    other.write_bytes(b"")
    _drag_and_drop(qapp, shell.window, [other])
    assert shell.project_path is None
    assert shell.status_message == "Drop refused: movie.tif is not a .tether project file"


def test_dropping_two_projects_opens_neither(shell, tmp_path) -> None:
    first = _store(tmp_path, name="a.tether")
    (tmp_path / "b").mkdir()
    second = _store(tmp_path / "b", name="b.tether")
    assert shell.open_dropped([Path(first.path), Path(second.path)]) is None
    assert shell.project_path is None
    assert "one .tether project file at a time" in shell.status_message


# --- start page ----------------------------------------------------------------


def test_the_start_page_shows_until_something_is_loaded(shell) -> None:
    from tether.gui.trace_dock import TraceView

    assert shell.start_page_visible
    trace = TraceView(donor=np.ones(10), acceptor=np.ones(10), frame_time=0.1, name="m")
    shell.set_molecules([trace])
    assert not shell.start_page_visible
    shell.set_molecules([])
    assert shell.start_page_visible


# --- no part of the window opens as a window of its own (#2190) ------------------


@contextmanager
def _windows_shown(qapp):
    """The widgets that show as a window of their own inside the block, one text for each."""
    from pyqtgraph.Qt import QtCore, QtWidgets

    shown: list[str] = []

    class Filter(QtCore.QObject):
        def eventFilter(self, watched, event):  # noqa: N802 - Qt's name
            if (
                event.type() == QtCore.QEvent.Type.Show
                and isinstance(watched, QtWidgets.QWidget)
                and watched.isWindow()
            ):
                text = getattr(watched, "text", watched.windowTitle)()
                shown.append(f"{type(watched).__name__}: {watched.accessibleName() or text}")
            return False

    watcher = Filter()
    qapp.installEventFilter(watcher)
    try:
        yield shown
    finally:
        qapp.removeEventFilter(watcher)


def test_no_part_of_the_main_window_opens_as_its_own_window(qapp, qtbot) -> None:
    from pyqtgraph.Qt import QtWidgets

    from tether.gui.shell import TetherShell

    with _windows_shown(qapp) as shown:
        shell = TetherShell()
        qtbot.addWidget(shell.window)
        try:
            assert shown == []
            shell.show()
            for section in shell.sections.visible_sections():
                shell.set_section(section.id)
            assert [text.split(": ", 1)[1] for text in shown] == [shell.window.windowTitle()]

            shell.set_section("prepare")
            buttons = shell.import_page.widget.findChildren(QtWidgets.QPushButton)
            (use,) = [b for b in buttons if b.text() == "Use in &extraction"]
            assert use.isVisible()
            # The warning that holds the other button is hidden until a plot needs it.
            go_to = shell.analysis_section.go_to_corrections_button
            assert go_to.isVisibleTo(go_to.parentWidget())
        finally:
            shell.close()


@pytest.mark.parametrize("drifted", [True, False])
def test_no_part_of_the_seed_dialog_opens_as_its_own_window(qapp, qtbot, drifted) -> None:
    from pyqtgraph.Qt import QtWidgets

    from tether.gui.seed_dialog import SeedDialog
    from tether.ml.drift import DriftReport, FeatureDrift
    from tether.services.ranking_seed import SeedAdvisory

    feature = FeatureDrift("snr", 0.5, 1e-6 if drifted else 0.5, 9, 9, tested=True, drifted=drifted)
    advisory = SeedAdvisory("A", "B", DriftReport(features=(feature,), alpha=0.05))
    model = SimpleNamespace(n_train=4, n_good=2, condition_id="A")
    source = SimpleNamespace(path=Path("a.model"), model=model, condition_id="A")
    with _windows_shown(qapp) as shown:
        dialog = SeedDialog(source, advisory).dialog
        qtbot.addWidget(dialog)
    assert shown == []
    dialog.show()
    assert dialog.findChild(QtWidgets.QTableWidget).isVisible()
    assert dialog.findChild(QtWidgets.QCheckBox).isVisible() is drifted


@pytest.mark.parametrize("expert", [True, False])
def test_no_part_of_the_condition_editor_opens_as_its_own_window(qapp, qtbot, expert) -> None:
    from tether.gui.conditions import ConditionKeyEditor

    with _windows_shown(qapp) as shown:
        editor = ConditionKeyEditor(expert=expert)
        qtbot.addWidget(editor._dialog)
    assert shown == []
    editor._dialog.show()
    assert editor.expert_note.isVisible() is expert


def _project_docks(shell) -> list:
    return [d for d in shell.section_docks("curate") if d in shell._project_docks]


def _shown(docks) -> set[str]:
    return {d.objectName() for d in docks if not d.isHidden()}


_CURATE_DOCKS = {"curate-browser", "curate-factor-review", "curate-corrected-review"}


def test_with_no_project_open_no_project_dock_shows_and_no_curation_key_is_named(
    shell, qtbot
) -> None:
    from tether.gui.curation import Command, CurationAction
    from tether.gui.keymap_editor import chord_label

    shell.show()
    qtbot.waitExposed(shell.window)
    assert shell.section == "curate" and shell.start_page_visible
    for section in ("curate", "prepare", "analyze", "curate"):
        shell.set_section(section)
        assert _shown(shell.section_docks("curate")) == set()
        # Nor does the window's dock menu offer one.
        assert not any(d.toggleViewAction().isVisible() for d in _project_docks(shell))
    # The start page has the section area: the page spans the window.
    assert shell.section_stack.width() == shell.window.width()
    # The Import dock needs no project: it starts one.
    shell.set_section("prepare")
    assert _shown(shell.section_docks("prepare")) == {"prepare-import"}

    message = shell.status_message
    assert message == "Ready — no project is open"
    for action in (CurationAction.ACCEPT, CurationAction.REJECT, CurationAction.JUMP):
        for chord in shell.keymap.chords_for(Command(action)):
            assert chord_label(*chord) not in message


def test_the_project_docks_show_with_a_project_and_hide_again_when_it_closes(
    shell, tmp_path, qtbot
) -> None:
    project = _store(tmp_path)
    shell.show()
    qtbot.waitExposed(shell.window)
    for _ in range(2):
        assert shell.load_project(project.path) is not None
        assert _shown(_project_docks(shell)) == _CURATE_DOCKS
        assert all(d.toggleViewAction().isVisible() for d in _project_docks(shell))
        # The Browser is the tab in front of its group, as on a first start.
        assert not shell.browser_dock.visibleRegion().isEmpty()
        assert shell.factor_review_dock.visibleRegion().isEmpty()
        shell.set_section("analyze")
        assert shell.close_project()
        assert shell.section == "curate" and shell.start_page_visible
        assert _shown(shell.section_docks("curate")) == set()


def test_a_project_opened_in_another_section_shows_its_docks_on_the_switch(shell, tmp_path) -> None:
    shell.set_section("prepare")
    assert shell.load_project(_store(tmp_path).path) is not None
    assert shell.section == "prepare"
    assert _shown(_project_docks(shell)) == set()
    shell.set_section("curate")
    assert _shown(_project_docks(shell)) == _CURATE_DOCKS


@pytest.mark.parametrize("closed_from", ["curate", "analyze"])
def test_a_dock_the_user_closed_stays_closed_after_close_project(
    shell, tmp_path, closed_from
) -> None:
    project = _store(tmp_path)
    shell.load_project(project.path)
    shell.browser_dock.close()
    shell._ranker_dock.close()
    shell.set_section(closed_from)
    assert shell.close_project()
    shell.load_project(project.path)
    shell.set_section("curate")
    assert shell.browser_dock.isHidden() and shell._ranker_dock.isHidden()
    # The others show again, the ones built with each project too.
    assert not shell.factor_review_dock.isHidden()
    assert not shell._overlap_dock_widget.isHidden()


def test_review_factors_opens_no_dock_with_no_project(shell, tmp_path) -> None:
    assert not shell._act_factor_review.isEnabled()
    shell.show_factor_review()
    assert shell.factor_review_dock.isHidden()
    assert shell.status_message == "Review factors: open or import a project first"
    shell.load_project(_store(tmp_path).path)
    assert shell._act_factor_review.isEnabled()
    shell.show_factor_review()
    assert not shell.factor_review_dock.isHidden()


def test_a_read_only_project_says_why_conditions_and_import_are_off(shell, tmp_path) -> None:
    from tether.project import lock
    from tether.project.lock import LockIdentity

    (_curation, menu) = shell.section_menus("curate")
    entries = [_action(menu, "&Conditions…"), _action(menu, "&Import return leg…")]
    assert menu.toolTipsVisible()

    project = _store(tmp_path)
    held = lock.acquire(project.path, identity=LockIdentity(host="OTHER", user="other", pid=999))
    try:
        assert shell.load_project(project.path) is not None
        assert shell.read_only_reason
        for entry in entries:
            assert not entry.isEnabled(), entry.text()
            assert entry.toolTip() == entry.statusTip()
            assert entry.toolTip() == (
                f"Not available: the project is read-only: {shell.read_only_reason}"
            )
    finally:
        assert lock.release(project.path, held)

    assert shell.load_project(_store(tmp_path, name="writable.tether").path) is not None
    assert shell.read_only_reason is None
    for entry, name in zip(entries, ("Conditions", "Import return leg"), strict=True):
        assert entry.isEnabled(), entry.text()
        assert (entry.toolTip(), entry.statusTip()) == (name, "")


def _clock(when: dt.datetime) -> str:
    return when.astimezone().strftime("%Y-%m-%d %H:%M %Z")


def _dead_pid() -> int:
    child = subprocess.Popen([sys.executable, "-c", "pass"])
    child.wait()
    return child.pid


def _elsewhere(*, minutes_ago: int) -> dt.datetime:
    """A past time as another time zone writes it, so a time that is not converted shows."""
    zone = dt.timezone(dt.timedelta(hours=5, minutes=30))
    return dt.datetime.now(zone) - dt.timedelta(minutes=minutes_ago)


def test_the_banner_of_a_locked_project_says_when_the_holder_was_last_active(
    shell, tmp_path
) -> None:
    """Both times are in this computer's time, and a refresh moves them (#2389)."""
    from tether.project import lock
    from tether.project.lock import LockIdentity

    project = _store(tmp_path)
    stamp = _elsewhere(minutes_ago=20)
    timeout = dt.timedelta(seconds=lock.DEFAULT_STALENESS_TIMEOUT_S)
    kim = LockIdentity(host="lab-2", user="kim", pid=1)
    held = lock.acquire(project.path, identity=kim, now=stamp)
    try:
        assert shell.load_project(project.path) is not None
        reason = (
            "write lock unavailable: basics.tether is locked by kim@lab-2 "
            f"(last active {_clock(stamp)}); a takeover becomes possible at "
            f"{_clock(stamp + timeout)} if the holder stays idle"
        )
        assert shell.read_only_reason == reason
        assert reason in shell.read_only_banner.text()
        assert shell.status_message.endswith(reason)

        later = stamp + dt.timedelta(minutes=10)
        held = lock.refresh(project.path, held, now=later)
        shell._recheck_lock_recovery()
        assert f"kim@lab-2 (last active {_clock(later)}); " in shell.read_only_banner.text()
    finally:
        assert lock.release(project.path, held)


def test_the_banner_of_a_lock_file_that_cannot_be_read_names_no_holder(shell, tmp_path) -> None:
    from tether.project import lock

    project = _store(tmp_path)
    lock.lock_path(project.path).write_text("not a lock", encoding="utf-8")

    assert shell.load_project(project.path) is not None
    refusal, hint = shell.read_only_reason.split("; ")
    assert refusal == (
        "write lock unavailable: basics.tether is locked: the lock file is corrupt (unknown owner)"
    )
    # The time comes from the age of the file, so no holder is named here either (#2413).
    age = dt.timedelta(seconds=lock.DEFAULT_STALENESS_TIMEOUT_S)
    written = dt.datetime.fromtimestamp(lock.lock_path(project.path).stat().st_mtime, dt.UTC)
    assert hint == f"a takeover becomes possible at {_clock(written + age)}"
    assert shell.read_only_reason in shell.status_message


def test_a_lock_time_with_no_local_time_does_not_stop_the_open(shell, tmp_path) -> None:
    """A holder with a broken clock can write a time that this computer cannot convert."""
    from tether.project import lock
    from tether.project.lock import LockIdentity

    project = _store(tmp_path)
    # The first hour of year 1, east of UTC: before the first time that UTC can name.
    stamp = dt.datetime(1, 1, 1, tzinfo=dt.timezone(dt.timedelta(hours=14)))
    held = lock.acquire(
        project.path, identity=LockIdentity(host="lab-2", user="kim", pid=1), now=stamp
    )
    try:
        assert shell.load_project(project.path) is not None
        assert "is locked by kim@lab-2 (last active " in shell.read_only_reason
        assert "Take over… is available" in shell.read_only_reason
    finally:
        assert lock.release(project.path, held)


def test_a_lost_lock_says_who_took_it_and_when_they_were_last_active(shell, tmp_path) -> None:
    """The banner and the status line, in this computer's time (#2413)."""
    from tether.project import lock
    from tether.project.lock import LockIdentity

    project = _store(tmp_path)
    assert shell.load_project(project.path) is not None
    assert shell.curation_project is not None
    kim = LockIdentity(host="lab-2", user="kim", pid=1)
    stamp = _elsewhere(minutes_ago=5)
    held, _ousted = lock.steal_lock(project.path, identity=kim, now=stamp)
    try:
        shell._refresh_project_lock()

        reason = (
            f"session lock lost: basics.tether is locked by kim@lab-2 (last active {_clock(stamp)})"
        )
        assert shell.read_only_reason == reason
        assert shell.read_only_banner.text() == f"Read-only project: {reason}"
        assert shell.status_message == f"Project became read-only: {reason}"
    finally:
        assert lock.release(project.path, held)


@pytest.mark.parametrize("content", [None, "not a lock"], ids=["gone", "unreadable"])
def test_a_lost_lock_with_no_readable_file_names_no_holder_and_no_time(
    shell, tmp_path, content
) -> None:
    from tether.project import lock

    project = _store(tmp_path)
    assert shell.load_project(project.path) is not None
    sidecar = lock.lock_path(project.path)
    if content is None:
        sidecar.unlink()
    else:
        sidecar.write_text(content, encoding="utf-8")

    shell._refresh_project_lock()

    assert shell.read_only_reason.startswith("session lock lost: basics.tether is locked")
    assert shell.read_only_reason in shell.read_only_banner.text()
    assert shell.read_only_reason in shell.status_message
    assert "@" not in shell.read_only_reason
    assert "last active" not in shell.read_only_reason

    # The shell keeps its claim while the file cannot be read; let it go before the test ends.
    sidecar.unlink(missing_ok=True)
    shell._retry_session_release()
    assert not shell.holds_project_claim


@pytest.mark.parametrize("label", ["Recover", "Take over"])
def test_a_refused_lock_action_says_who_has_the_lock_now(shell, tmp_path, label) -> None:
    """Another writer takes the lock between the offer and the click (#2413)."""
    from tether.project import lock
    from tether.project.lock import LockIdentity

    project = _store(tmp_path)
    if label == "Recover":  # a session of this user here that no longer runs
        me = lock.local_identity()
        first = LockIdentity(host=me.host, user=me.user, pid=_dead_pid())
        lock.acquire(project.path, identity=first)
        act = shell.recover_project_lock
    else:
        first = LockIdentity(host="lab-3", user="lee", pid=2)
        lock.acquire(project.path, identity=first, now=_elsewhere(minutes_ago=600))
        act = functools.partial(shell.take_over_project_lock, confirmation="basics.tether")
    assert shell.load_project(project.path) is not None
    assert shell.lock_recovery.owner.identity == first

    kim = LockIdentity(host="lab-2", user="kim", pid=1)
    stamp = _elsewhere(minutes_ago=5)
    held, _ousted = lock.steal_lock(project.path, identity=kim, now=stamp)
    try:
        assert act() is None
        assert shell.status_message == (
            f"{label} refused because the lock changed: basics.tether is locked by kim@lab-2 "
            f"(last active {_clock(stamp)})"
        )
    finally:
        assert lock.release(project.path, held)


def test_the_take_over_question_says_when_the_holder_was_last_active(
    shell, tmp_path, monkeypatch
) -> None:
    from pyqtgraph.Qt import QtWidgets

    from tether.project import lock
    from tether.project.lock import LockIdentity

    project = _store(tmp_path)
    kim = LockIdentity(host="lab-2", user="kim", pid=1)
    stamp = _elsewhere(minutes_ago=600)
    held = lock.acquire(project.path, identity=kim, now=stamp)
    questions: list[str] = []

    def cancel(_parent, _title, label, *_args, **_kwargs):
        questions.append(label)
        return "", False

    monkeypatch.setattr(QtWidgets.QInputDialog, "getText", cancel)
    try:
        assert shell.load_project(project.path) is not None
        assert shell.take_over_project_lock() is None
        (question,) = questions
        assert question.startswith(
            f"kim@lab-2 holds this lock (pid 1, last active {_clock(stamp)}).\n"
        )
    finally:
        assert lock.release(project.path, held)


def test_the_start_page_opens_a_project_and_the_tutorial(shell, opened) -> None:
    from tether.gui import about

    calls: list[bool] = []
    shell._open_project_dialog = lambda: calls.append(True)
    shell.start_page.open_button.click()
    assert calls == [True]
    shell.start_page.tutorial_button.click()
    assert opened == [about.docs_url(page="tutorial/")]


def test_new_project_from_a_movie_shows_prepare_and_asks_for_the_movies(shell, monkeypatch) -> None:
    from tether.gui.shell import PREPARE_SECTION

    added: list[list[Path]] = []
    monkeypatch.setattr(shell.import_page, "add_movies", lambda paths: added.append(paths) or True)
    asked: list[bool] = []
    shell._ask_new_project_movies = lambda: asked.append(True) or ["/data/movie.tif"]
    shell.start_page.new_button.click()
    assert shell.section == PREPARE_SECTION
    assert asked == [True]
    assert added == [[Path("/data/movie.tif")]]


def test_new_project_from_a_movie_with_no_movie_chosen_adds_nothing(shell, monkeypatch) -> None:
    from tether.gui.shell import PREPARE_SECTION

    added: list[object] = []
    monkeypatch.setattr(shell.import_page, "add_movies", added.append)
    assert shell.new_project_from_movie(paths=[]) is False
    assert shell.section == PREPARE_SECTION
    assert added == []
    assert shell.messages.latest.text == "New project from a movie: no movie chosen"


def test_import_existing_analysis_opens_the_import_menus_deeplasi_wizard(shell) -> None:
    class _Wizard:
        def exec(self):
            return []

    made: list[str] = []
    shell._new_deeplasi_dialog = lambda: made.append("wizard") or _Wizard()
    shell.start_page.import_button.click()
    (menu_action,) = [a for a in shell.legacy_menu.actions() if "Deep-LASI" in a.text()]
    menu_action.trigger()
    assert made == ["wizard", "wizard"]  # one wizard, from the page and from the menu


def test_the_file_menu_starts_a_project_from_a_movie_and_opens_the_import_wizard(
    shell, monkeypatch
) -> None:
    # The two ways in that the start page offers too (#1932).
    monkeypatch.setattr(shell, "_ask_new_project_movies", lambda: [])
    _action(shell.file_menu, "Ne&w project from a movie…").trigger()
    assert shell.section == "prepare"
    assert shell.messages.latest.text == "New project from a movie: no movie chosen"

    calls: list[str] = []
    monkeypatch.setattr(shell, "import_deeplasi_bundle", lambda: calls.append("wizard"))
    _action(shell.file_menu, "&Import existing analysis…").trigger()
    assert calls == ["wizard"]


def test_a_recent_project_on_the_start_page_opens_that_project(qapp, qtbot, tmp_path) -> None:
    from tether.gui import preferences
    from tether.gui.shell import TetherShell

    project = _store(tmp_path)
    prefs = tmp_path / "preferences.json"
    preferences.add_recent_project(project.path, prefs)
    s = TetherShell(preferences_file=prefs)
    qtbot.addWidget(s.window)
    try:
        assert s.start_page_visible
        (button,) = s.start_page.recent_buttons
        assert button.text() == Path(project.path).name
        button.click()
        assert s.project_path == Path(project.path)
        assert not s.start_page_visible
        # Closed again, the page lists the project it read from File -> Open recent.
        assert s.close_project()
        assert s.start_page_visible
        assert [b.toolTip() for b in s.start_page.recent_buttons] == [str(project.path)]
    finally:
        s.close()


# --- the Import menu ---------------------------------------------------------------


def test_no_menu_is_named_legacy(shell) -> None:
    titles = [a.text().replace("&", "") for a in shell.window.menuBar().actions()]
    assert "Legacy" not in titles
    assert "Import" in titles
    assert shell.legacy_menu.title() == "&Import"


# --- Reset view of the trace plots (#1957) ------------------------------------


def test_the_reset_view_key_and_menu_item_show_the_whole_trace(shell, qtbot, tmp_path) -> None:
    from pyqtgraph.Qt import QtCore

    from tether.gui.curation import Command, CurationAction
    from tether.gui.keymap_editor import chord_label
    from tether.gui.shell import _menu_key_text

    project = _store(tmp_path)
    assert shell.load_project(project.path) is not None
    shell.molecule_list.setCurrentRow(0)
    # A curation key (Home by default), listed in the keymap and the Curation menu.
    assert shell.keymap.chords_for(Command(CurationAction.RESET_VIEW)) == [
        (int(QtCore.Qt.Key.Key_Home.value), 0)
    ]
    action = shell._act_reset_view
    key = chord_label(int(QtCore.Qt.Key.Key_Home.value))  # "Home", or a glyph on macOS
    assert action.text() == _menu_key_text("Reset trace &view", key) and action.isEnabled()
    dock = shell.trace_dock
    x = dock.trace.time_axis(dock.time_mode)

    def whole(plot) -> bool:
        left, right = plot.getViewBox().viewRange()[0]
        return left <= x[0] and right >= x[-1]

    for reset in (
        lambda: qtbot.keyClick(shell.molecule_list, QtCore.Qt.Key.Key_Home),
        action.trigger,
    ):
        dock.fret_plot.getViewBox().scaleBy(x=0.2, y=0.5)
        assert not whole(dock.intensity_plot) and not whole(dock.fret_plot)
        reset()
        assert whole(dock.intensity_plot) and whole(dock.fret_plot)
        assert dock.fret_plot.getViewBox().viewRange()[1] == pytest.approx([0.0, 1.0])
    assert shell.molecule_list.currentRow() == 0  # Home did not move the list


# --- show or hide the idealized path (#1972) -----------------------------------


def test_the_s_key_and_menu_item_hide_and_show_the_idealized_path(shell, qtbot, tmp_path) -> None:
    from pyqtgraph.Qt import QtCore

    from tether.gui.curation import Command, CurationAction
    from tether.gui.shell import _menu_key_text

    project = _store(tmp_path)
    assert shell.load_project(project.path) is not None
    shell.molecule_list.setCurrentRow(0)
    # A curation key (S by default), listed in the keymap and the Curation menu.
    assert shell.keymap.chords_for(Command(CurationAction.TOGGLE_IDEALIZED)) == [
        (int(QtCore.Qt.Key.Key_S.value), 0)
    ]
    action = shell._act_show_idealized
    assert action.text() == _menu_key_text("Show ideali&zed path", "S")
    assert action.isCheckable() and action.isChecked() and action.isEnabled()
    dock = shell.trace_dock
    n = dock.trace.n_frames
    dock.set_idealization(np.where(np.arange(n) < n // 2, 0.3, 0.7))
    assert dock.idealization_curve.isVisible()
    assert dock.state_marker_levels == pytest.approx((0.3, 0.7))

    qtbot.keyClick(shell.molecule_list, QtCore.Qt.Key.Key_S)
    assert not action.isChecked() and not dock.idealization_shown
    assert not dock.idealization_curve.isVisible() and dock.state_marker_levels == ()
    assert shell.status_message == "Idealized path hidden"
    assert dock.idealized_path is not None  # a view: the path is kept
    action.trigger()
    assert action.isChecked() and dock.idealization_curve.isVisible()
    assert shell.status_message == "Idealized path shown"
    assert shell.molecule_list.currentRow() == 0  # S did not move the list


# --- each selected molecule shows its own stored path (#2132) --------------------

#: A fake fit's level for each molecule, by its place in the fit.
_LEVELS = (0.2, 0.5, 0.8)


@pytest.fixture
def sidecar(monkeypatch):
    """The sidecar is found and answers each fit at once, with a flat path per molecule."""
    from tether.idealize import IdealizationResult, StateModel, read_smd
    from tether.idealize.supervisor import ProbeResult
    from tether.services import idealize as service

    def fit(smd_path, *, nstates, model_type="vbconhmm", **_kwargs):
        smd = read_smd(smd_path)
        n = smd.n_molecules
        model = StateModel(
            model_type=model_type,
            nstates=nstates,
            means=np.array(_LEVELS[:nstates]),
            variances=np.full(nstates, 0.01),
            tmatrix=np.eye(nstates),
            norm_tmatrix=np.eye(nstates),
            elbo=-10.0,
            dtype="FRET",
            idealized=np.repeat(np.array(_LEVELS[:n])[:, None], smd.n_frames, axis=1),
            ran=np.arange(n, dtype="int64"),
        )
        return IdealizationResult(
            model=model,
            state_paths={},
            dwells=[],
            model_path=Path(smd_path),
            status={"ok": True},
            molecule_keys=smd.molecule_keys,
        )

    monkeypatch.setattr(service, "_runner", fit)
    monkeypatch.setattr(service, "_probe", lambda _supervision: ProbeResult(True, "fake"))
    monkeypatch.setattr(service, "sidecar_problem", lambda *_args: None)


def _stored_fit(
    tmp_path,
    levels,
    *,
    fitted=None,
    model_name="vbconhmm",
    project=None,
    day=None,
    condition=None,
):
    """A project with a stored model: molecule ``i`` has the flat path ``levels[i]``.

    ``fitted`` are the rows the model holds, every row by default. With ``project``, the
    model is written to that project, after the ones it holds; ``day`` sets the day of the fit.
    ``condition`` is the one condition the model records (#2222), none by default.
    """
    from _analysis_store import fresh_input_hashes, to_str
    from tether.imaging.extract import read_molecules
    from tether.project.idealize import FitCondition, write_idealization_model

    path = (project or _store(tmp_path, n=len(levels))).path
    rows = list(range(len(levels))) if fitted is None else list(fitted)
    molecules = read_molecules(path)
    hashes = fresh_input_hashes(path)
    paths = np.repeat(np.asarray(levels, dtype="float64")[rows][:, None], 10, axis=1)
    write_idealization_model(
        path,
        model_name=model_name,
        model_type="vbconhmm",
        nstates=1,
        dtype="FRET",
        means=np.array([0.5]),
        variances=None,
        tmatrix=None,
        norm_tmatrix=None,
        elbo=None,
        idealized=paths,
        state_paths=np.zeros(paths.shape, dtype="int64"),
        molecule_keys=[to_str(molecules["molecule_key"][i]) for i in rows],
        molecule_ids=[to_str(molecules["molecule_id"][i]) for i in rows],
        input_hashes=[hashes[i] for i in rows],
        intensity_quantity="corrected",
        selected_by="fixed",
        elbo_by_nstates=None,
        app_version="test",
        created_utc=f"2026-01-0{day or (2 if project else 1)}T00:00:00+00:00",
        overwrite=False,
        condition=None if condition is None else FitCondition(condition, condition),
    )
    return path


def _drawn(shell) -> float | None:
    """The one level of the idealized path on screen, or ``None`` when no line is drawn."""
    curve = shell.trace_dock.idealization_curve
    if not curve.isVisible():
        return None
    (level,) = set(curve.getData()[1].tolist())
    return level


def test_after_a_fit_each_selected_molecule_shows_its_own_path(
    shell, qtbot, tmp_path, sidecar
) -> None:
    from _analysis_store import to_str
    from tether.gui.idealize_project import ProjectFit
    from tether.imaging.extract import read_molecules

    project = _store(tmp_path, n=3)
    for key in read_molecules(project.path)["molecule_key"][:2]:
        project.accept(to_str(key))
    assert shell.load_project(project.path) is not None
    assert shell.idealize_project(ProjectFit(nstates=2))
    qtbot.waitUntil(lambda: not shell.is_idealizing, timeout=10_000)
    assert _drawn(shell) == pytest.approx(0.2)

    shell.molecule_list.setCurrentRow(1)
    assert _drawn(shell) == pytest.approx(0.5)
    shell.molecule_list.setCurrentRow(0)
    assert _drawn(shell) == pytest.approx(0.2)
    # The fit left out the undecided molecule.
    shell.molecule_list.setCurrentRow(2)
    assert _drawn(shell) is None
    assert "no idealized path: model vbconhmm did not fit the molecule" in shell.status_message


def test_an_opened_project_shows_the_paths_it_stores(shell, tmp_path) -> None:
    path = _stored_fit(tmp_path, [0.3, 0.6])
    assert shell.load_project(path) is not None
    assert shell.molecule_list.currentRow() == 0
    assert _drawn(shell) == pytest.approx(0.3)
    shell.molecule_list.setCurrentRow(1)
    assert _drawn(shell) == pytest.approx(0.6)
    assert shell.status_message == "Molecule mol-1 (2/2)"


def test_a_molecule_with_no_stored_path_says_why(shell, tmp_path) -> None:
    path = _stored_fit(tmp_path, [0.3, 0.6], fitted=[0])
    assert shell.load_project(path) is not None
    why = "model vbconhmm did not fit the molecule"
    shell.molecule_list.setCurrentRow(1)
    assert _drawn(shell) is None and shell.trace_dock.idealized_path is None
    assert shell.trace_dock.fret_note is None
    assert shell.status_message == f"Molecule mol-1 (2/2); no idealized path: {why}"

    action = shell._act_show_idealized
    action.trigger()
    assert shell.status_message == "Idealized path hidden"
    # Hidden by choice: the list no longer explains a line that nobody asked for.
    shell.molecule_list.setCurrentRow(0)
    shell.molecule_list.setCurrentRow(1)
    assert shell.status_message == "Molecule mol-1 (2/2)"
    action.trigger()
    assert shell.status_message == f"Idealized path on, but not drawn: {why}"
    shell.molecule_list.setCurrentRow(0)
    assert _drawn(shell) == pytest.approx(0.3)


def test_an_open_on_a_molecule_with_no_stored_path_says_why(shell, tmp_path) -> None:
    path = _stored_fit(tmp_path, [0.3, 0.6], fitted=[1])
    assert shell.load_project(path) is not None
    assert shell.molecule_list.currentRow() == 0 and _drawn(shell) is None
    assert shell.status_message == (
        "Opened basics.tether — 2 molecule(s); the selected molecule has no idealized path: "
        "model vbconhmm did not fit the molecule"
    )


def test_the_latest_model_of_a_molecule_gives_its_path_and_its_label(shell, tmp_path) -> None:
    from tether.project import Project

    path = _stored_fit(tmp_path, [0.3, 0.6])
    # Written later, under a name that sorts first, and only for the second molecule.
    _stored_fit(tmp_path, [0.1, 0.9], fitted=[1], model_name="ebhmm", project=Project.open(path))
    assert shell.load_project(path) is not None
    dock = shell.trace_dock
    older = "Idealized path: vbconhmm (older fit; ebhmm left this molecule out)"  # #2478
    first = (pytest.approx(0.3), older)
    second = (pytest.approx(0.9), "Idealized path: ebhmm")
    # Two neighbours with paths of two models: the label and the line always agree, going
    # there and back, and again after a reopen.
    for _ in range(2):
        for row, expected in ((0, first), (1, second), (0, first)):
            shell.molecule_list.setCurrentRow(row)
            assert (_drawn(shell), dock.fret_note) == expected
        shell.close_project()
        assert shell.project_path is None and dock.fret_note is None
        assert shell.load_project(path) is not None
        assert (_drawn(shell), dock.fret_note) == first


def _of_conditions(tmp_path, conditions):
    """A project whose molecule ``i`` is in the condition ``conditions[i]``."""
    import h5py

    project = _store(tmp_path, n=len(conditions))
    with h5py.File(project.path, "r+") as f:
        table = f["molecules/table"][:]
        table["condition_id"] = [each.encode() for each in conditions]
        f["molecules/table"][:] = table
    return project


@pytest.mark.parametrize(
    ("left_out", "third"),
    [
        ("rejected", "Mutant"),
        ("undecided in a finished curation", "Mutant"),
        ("rejected", "WT"),  # one condition in the whole project (#2478)
    ],
    ids=["rejected", "undecided in a finished curation", "rejected, one condition"],
)
def test_a_path_from_before_the_last_project_fit_names_that_fit(
    shell, qtbot, tmp_path, sidecar, left_out, third
) -> None:
    """#2224: the fit runs as **Idealize project** does, and leaves the molecule out."""
    from _analysis_store import to_str
    from tether.gui.idealize_project import ProjectFit
    from tether.imaging.extract import read_molecules
    from tether.project import curation_finishes
    from tether.project.correction_states import Actor  # noqa: E402

    project = _of_conditions(tmp_path, ["WT", "WT", third])
    _stored_fit(tmp_path, [0.3, 0.6, 0.9], project=project)
    molecules = read_molecules(project.path)
    keys = [to_str(key) for key in molecules["molecule_key"]]
    for key in keys[1:]:
        project.accept(key)
    if left_out == "rejected":
        project.reject(keys[0])
    else:
        with project.write_lock():
            curation_finishes.finish_curation(
                project,
                to_str(molecules["movie_id"][0]),
                curation_finishes.Undecided.LEAVE_OUT,
                Actor.person("A. Curator"),
            )
    assert shell.load_project(project.path) is not None
    assert shell.trace_dock.fret_note == "Idealized path: vbconhmm"

    assert shell.idealize_project(ProjectFit(method="ebhmm", nstates=2))
    qtbot.waitUntil(lambda: not shell.is_idealizing, timeout=10_000)
    assert _drawn(shell) == pytest.approx(0.3)
    older = "Idealized path: vbconhmm (older fit; ebhmm left this molecule out)"
    assert shell.trace_dock.fret_note == older
    shell.molecule_list.setCurrentRow(1)
    assert shell.trace_dock.fret_note == "Idealized path: ebhmm"
    shell.molecule_list.setCurrentRow(0)
    assert shell.trace_dock.fret_note == older


def _notes(shell, path) -> list[str | None]:
    """What the FRET panel says of each molecule of the project ``path``."""
    assert shell.load_project(path) is not None
    notes = []
    for row in range(shell.molecule_list.count()):
        shell.molecule_list.setCurrentRow(row)
        notes.append(shell.trace_dock.fret_note)
    shell.close_project()
    return notes


def test_only_a_newer_fit_of_its_own_condition_makes_a_path_older(shell, tmp_path) -> None:
    project = _of_conditions(tmp_path, ["WT", "WT", "Mutant"])

    def fit(name, day, fitted, condition):
        _stored_fit(
            tmp_path,
            [0.3, 0.6, 0.9],
            fitted=fitted,
            model_name=name,
            project=project,
            day=day,
            condition=condition,
        )

    # Separate fits: the one of Mutant is newer, and could not have taken a molecule of WT.
    fit("WT_vbconhmm", 1, [0, 1], "WT")
    fit("Mutant_vbconhmm", 2, [2], "Mutant")
    wt, mutant = "Idealized path: WT_vbconhmm", "Idealized path: Mutant_vbconhmm"
    assert _notes(shell, project.path) == [wt, wt, mutant]

    # The latest fit of WT without its first molecule. The older one of the two is not named.
    fit("WT_vbconhmm_2", 3, [1], "WT")
    fit("WT_vbconhmm_3", 4, [1], "WT")
    older = f"{wt} (older fit; WT_vbconhmm_3 left this molecule out)"
    assert _notes(shell, project.path) == [older, "Idealized path: WT_vbconhmm_3", mutant]


@pytest.mark.parametrize(
    ("fitted", "older"),
    [
        ([1, 2], " (older fit; second left this molecule out)"),
        ([1], ""),
        ([1, 3], ""),
        ([2, 4], ""),  # `tether idealize --condition Mutant --condition Other` (#2473)
    ],
    ids=["two conditions", "one condition", "one condition and no condition", "two others"],
)
def test_a_newer_model_with_no_recorded_condition_counts_only_as_a_whole_project_fit(
    shell, tmp_path, fitted, older
) -> None:
    project = _of_conditions(tmp_path, ["WT", "WT", "Mutant", "", "Other"])
    levels = [0.2, 0.4, 0.6, 0.8, 0.9]
    _stored_fit(tmp_path, levels, model_name="first", project=project, day=1)
    _stored_fit(tmp_path, levels, fitted=fitted, model_name="second", project=project)
    assert _notes(shell, project.path)[0] == f"Idealized path: first{older}"


@pytest.mark.parametrize(
    ("conditions", "older"),
    [
        (["WT", "WT", "WT"], True),
        (["", "", ""], True),
        (["WT", "WT", ""], False),
        (["WT", "WT", "Mutant"], False),
    ],
    ids=["one condition", "no condition", "one condition and none", "two conditions"],
)
def test_a_fit_with_no_recorded_condition_counts_in_a_project_of_one_condition(
    shell, tmp_path, conditions, older
) -> None:
    """#2478: each fit of a project with one condition could have taken each molecule."""
    project = _of_conditions(tmp_path, conditions)
    levels = [0.3, 0.6, 0.9]
    _stored_fit(tmp_path, levels, model_name="first", project=project, day=1)
    _stored_fit(tmp_path, levels, fitted=[1], model_name="second", project=project)
    note = " (older fit; second left this molecule out)" if older else ""
    assert _notes(shell, project.path)[:2] == [
        f"Idealized path: first{note}",
        "Idealized path: second",
    ]


def test_a_trace_shorter_than_the_stored_paths_shows_its_own_frames(shell, tmp_path) -> None:
    import h5py

    # A model stores each path as wide as the project's longest trace, on the frames of the
    # movie. The second trace is from a shorter movie, the third starts at frame 2.
    path = _stored_fit(tmp_path, [0.3, 0.6, 0.9])
    levels = np.linspace(0.1, 0.9, 10)
    with h5py.File(path, "r+") as f:
        table = f["molecules/table"]
        for row, frames in ((1, (0, 6)), (2, (2, 9))):
            record = table[row]
            record["frame_range"] = record["analysis_window"] = frames
            table[row] = record
            f["idealization/vbconhmm/idealized"][row] = np.nan
            f["idealization/vbconhmm/idealized"][row, slice(*frames)] = levels[slice(*frames)]
    assert shell.load_project(path) is not None
    for row, frames in ((1, (0, 6)), (2, (2, 9))):
        shell.molecule_list.setCurrentRow(row)
        assert shell.trace_dock.trace.n_frames == frames[1] - frames[0]
        assert shell.trace_dock.idealization_curve.isVisible(), shell.status_message
        drawn = shell.trace_dock.idealized_path
        np.testing.assert_allclose(drawn, levels[slice(*frames)])
        assert shell.trace_dock.fret_note == "Idealized path: vbconhmm"


def _reshape_paths(path, reshape) -> None:
    """Store the model's paths again as ``reshape`` returns them."""
    import h5py

    with h5py.File(path, "r+") as f:
        group = f["idealization/vbconhmm"]
        for member in ("idealized", "state_path"):
            stored = group[member][()]
            del group[member]
            group[member] = reshape(stored)


def test_a_path_with_the_extra_axis_of_an_old_ebfret_fit_is_drawn(shell, tmp_path) -> None:
    path = _stored_fit(tmp_path, [0.3, 0.6])
    _reshape_paths(path, lambda paths: paths[:, :, None])  # as stored before #2133 (#2155)
    assert shell.load_project(path) is not None
    assert _drawn(shell) == pytest.approx(0.3)
    shell.molecule_list.setCurrentRow(1)
    assert _drawn(shell) == pytest.approx(0.6)
    assert shell.trace_dock.idealized_path.shape == (10,)
    assert shell.status_message == "Molecule mol-1 (2/2)"


@pytest.mark.parametrize(
    ("reshape", "why"),
    [
        (lambda paths: paths[:, :-1], "does not match the frames of the trace"),
        (
            lambda paths: np.repeat(paths[:, :, None], 2, axis=2),
            "does not have one value for each frame",
        ),
    ],
    ids=["one frame short", "two values for each frame"],
)
def test_a_stored_path_that_cannot_be_drawn_is_named(shell, tmp_path, reshape, why) -> None:
    path = _stored_fit(tmp_path, [0.3, 0.6])
    _reshape_paths(path, reshape)
    assert shell.load_project(path) is not None
    shell.molecule_list.setCurrentRow(1)
    assert _drawn(shell) is None
    assert shell.status_message == (
        f"Molecule mol-1 (2/2); no idealized path: the path that model vbconhmm stores {why}"
    )


# --- the name of a molecule in the status line (#2134) -------------------------


def _reordered(shell, tmp_path) -> list[str]:
    """Open four unnamed molecules in an order other than the stored one; the shown names."""
    assert shell.load_project(_store(tmp_path, n=4).path) is not None
    shell._apply_list_order([2, 0, 3, 1])
    names = [shell.molecule_list.item(row).text().split()[0] for row in range(4)]
    assert names == ["mol-2", "mol-0", "mol-3", "mol-1"]
    return names


def test_the_status_line_names_a_molecule_as_a_reordered_list_does(shell, tmp_path) -> None:
    names = _reordered(shell, tmp_path)
    for row in (3, 2, 1, 0):
        shell.molecule_list.setCurrentRow(row)
        assert shell.status_message == f"Molecule {names[row]} ({row + 1}/4)"
    # In a column sort too: the place is the table's, the name is still the list's.
    shell.molecule_view.sort_by("name", descending=True)
    shell.molecule_list.setCurrentRow(3)
    assert shell.status_message == "Molecule mol-1 (3/4, sorted by Name, Z to A)"


def test_a_jump_to_the_movie_names_a_molecule_as_a_reordered_list_does(
    shell, tmp_path, monkeypatch
) -> None:
    names = _reordered(shell, tmp_path)
    # A navigator with no movie viewer behind it: only list row 0 has a spot.
    navigator = SimpleNamespace(
        focus_molecule=lambda site: None,
        index=SimpleNamespace(site=lambda site: SimpleNamespace(movie_id="mov-x")),
    )
    with monkeypatch.context() as patch:
        patch.setattr(shell, "_roundtrip", navigator)
        patch.setattr(shell, "_roundtrip_site_of_row", {0: 0})
        shell.molecule_list.setCurrentRow(0)
        shell._jump_to_movie()
        assert shell.status_message == f"Jumped to {names[0]} in movie mov-x"
        shell.molecule_list.setCurrentRow(3)
        shell._jump_to_movie()
        assert shell.status_message == (
            f"Jump to movie spot unavailable: {names[3]} has no spot in a movie shown here"
        )


# --- the pages of Prepare are built when they are first needed (#2260) --------


@pytest.fixture
def built(monkeypatch):
    """Record each page of Prepare that a window builds, by the name of its class."""
    from tether.gui import extraction, import_page

    names: list[str] = []
    for module, name in ((extraction, "ExtractionSection"), (import_page, "ImportPage")):

        class Recorded(getattr(module, name)):
            _name = name

            def __init__(self, **kwargs) -> None:
                names.append(self._name)
                super().__init__(**kwargs)

        monkeypatch.setattr(module, name, Recorded)
    return names


def test_a_new_window_builds_the_pages_of_prepare_at_the_first_switch(
    built, shell, tmp_path
) -> None:
    (dock,) = shell.section_docks("prepare")
    assert dock.objectName() == "prepare-import"  # a stored layout can place it
    first, second = (_store(tmp_path, name=name) for name in ("a.tether", "b.tether"))
    assert shell.load_project(first.path) is not None
    assert shell.load_project(second.path) is not None
    shell.set_section("analyze")
    shell.set_section("curate")
    assert shell.close_project()
    assert built == []

    shell.set_section("prepare")
    assert built == ["ExtractionSection", "ImportPage"]
    page = shell.section_stack.currentWidget()
    assert page is shell.section_page("prepare") is shell.extraction.widget
    assert shell.section_docks("prepare") == [dock]
    assert dock.widget() is shell.import_page.widget
    shell.set_section("curate")
    shell.set_section("prepare")
    assert len(built) == 2
    assert shell.section_stack.count() == len(shell.sections.visible_ids)


def test_a_window_that_never_shows_prepare_closes_without_its_pages(built, qtbot) -> None:
    from tether.gui.shell import TetherShell

    shell = TetherShell()
    qtbot.addWidget(shell.window)
    shell.close()
    assert built == []


@pytest.mark.parametrize("read", ["extraction", "import_page", "section_stack", "section_page"])
def test_code_that_reads_a_page_of_prepare_gets_the_real_one(built, shell, read) -> None:
    from tether.gui.extraction import ExtractionSection
    from tether.gui.import_page import ImportPage

    got = getattr(shell, read)
    if read == "section_page":
        assert got("prepare") is shell.extraction.widget
    elif read == "section_stack":
        assert got.widget(0) is shell.extraction.widget
    else:
        assert isinstance(got, {"extraction": ExtractionSection, "import_page": ImportPage}[read])
    assert len(built) == 2
    assert shell.section == "curate"


@pytest.mark.parametrize("writable", [True, False])
def test_the_pages_of_prepare_know_the_project_that_was_open_before_them(
    shell, tmp_path, writable
) -> None:
    from tether.project import lock
    from tether.project.lock import LockIdentity

    path = _store(tmp_path).path
    other = LockIdentity(host="OTHER", user="other", pid=999)
    held = None if writable else lock.acquire(path, identity=other)
    try:
        assert shell.load_project(path) is not None
        assert (shell.curation_project is not None) is writable
        shell.detail.set_level("expert")
        shell.set_section("prepare")
        assert shell.import_page.sources
        assert (shell.import_page._project is not None) is writable
        assert shell.extraction.add_choice.isEnabled() is writable
        assert shell.extraction.adds_to_open_project is writable
        assert shell.extraction.detail_level == "expert"
        times = shell.import_page.time_table
        assert "Movie id: " in times.item(0, 0).toolTip()
        shell.detail.set_level("simple")
        assert "Movie id: " not in times.item(0, 0).toolTip()
    finally:
        if held is not None:
            lock.release(path, held)


def test_prepare_first_shown_after_a_change_of_level_keeps_its_columns(shell) -> None:
    """The columns get the widths of the level at the start, as in a window built whole."""
    from pyqtgraph.Qt import QtWidgets

    from tether.gui.shell import TetherShell

    def hint(of) -> int:
        columns = of.section_page("prepare").findChildren(QtWidgets.QSplitter)[0]
        return columns.widget(0).sizeHint().width()

    whole = TetherShell()
    try:
        assert whole.extraction.detail_level == "simple"  # it is built before the change
        for each in (whole, shell):
            each.set_detail_level("expert")
        assert hint(shell) == hint(whole)
        assert shell.extraction.shown_options() == whole.extraction.shown_options()
    finally:
        whole.close()


def test_prepare_first_shown_during_a_task_reads_the_project_at_its_end(
    shell, tmp_path, qtbot, monkeypatch
) -> None:
    """The task can have the file open to write, so the window must not open it to read."""
    from tether.gui import import_page

    project = _store(tmp_path)
    assert shell.load_project(project.path) is not None
    reads: list[bool] = []
    read = import_page.mi.read_project_sources

    def recorded(path):
        reads.append(shell.is_idealizing)
        return read(path)

    monkeypatch.setattr(import_page.mi, "read_project_sources", recorded)
    release, ended = threading.Event(), []
    try:
        assert shell._start_replacing_write(
            "Test write", shell.curation_project, lambda: release.wait(20), ended.append
        )
        shell.set_section("prepare")
        assert shell.status_message == "Prepare shows basics.tether once the running task ends"
        choice = shell.extraction.add_choice
        assert not choice.isEnabled()
        assert "a background task is running" in choice.toolTip()
        assert choice.isChecked()  # so the end of the task changes no choice
        assert not shell.extraction.add_to_project()
        shell.set_section("curate")
        shell.set_section("prepare")
        assert reads == []
    finally:
        release.set()
    qtbot.waitUntil(lambda: bool(ended), timeout=5000)
    assert reads == [False]
    assert shell.import_page.sources
    assert choice.isEnabled() and shell.extraction.adds_to_open_project


@pytest.mark.parametrize("why", ["the user", "a lost lock"])
def test_new_project_chosen_while_prepare_waits_for_a_task_stays(
    shell, tmp_path, qtbot, monkeypatch, why
) -> None:
    """Else the movie would go into the open project, and not where the page said."""
    assert shell.load_project(_store(tmp_path).path) is not None
    release, ended = threading.Event(), []
    try:
        assert shell._start_replacing_write(
            "Test write", shell.curation_project, lambda: release.wait(20), ended.append
        )
        shell.set_section("prepare")
        assert shell.extraction.adds_to_open_project
        if why == "the user":
            shell.extraction.new_choice.click()
        else:

            def lost():
                raise OSError("the drive is gone")

            monkeypatch.setattr(shell.curation_project, "refresh_lock", lost)
            shell._refresh_project_lock()
            assert shell.curation_project is None
        assert not shell.extraction.adds_to_open_project
    finally:
        release.set()
    qtbot.waitUntil(lambda: bool(ended) and bool(shell.import_page.sources), timeout=5000)
    assert shell.extraction.new_choice.isChecked()
    assert shell.extraction.add_choice.isEnabled() is (why == "the user")


def test_the_ways_into_prepare_from_another_section_build_its_pages(
    shell, tmp_path, monkeypatch
) -> None:
    from tether.gui.import_page import ImportPage

    added: list[tuple[str, list[Path]]] = []
    monkeypatch.setattr(
        ImportPage, "add_movies", lambda _self, paths: added.append((shell.section, paths)) or True
    )
    movie = tmp_path / "s_Cy3_only_001.tif"
    assert shell.load_donor_only_sample([movie])
    assert added == [("prepare", [movie])]


def test_tab_goes_through_prepare_in_the_order_of_the_window(shell, qtbot) -> None:
    from pyqtgraph.Qt import QtCore, QtWidgets

    app = QtWidgets.QApplication
    shell.set_section("prepare")
    _activate(shell, qtbot)
    for table in shell.window.findChildren(QtWidgets.QTableWidget):
        table.setTabKeyNavigation(False)  # so that Tab leaves each of them
    (dock,) = shell.section_docks("prepare")
    parts = {
        "page": shell.section_page("prepare"),
        "bar": shell.section_bar,
        "import": dock.widget(),
        "title": dock.titleBarWidget(),
    }
    shell.import_page._add_button.setFocus()
    start, order = app.focusWidget(), ["import"]
    for _ in range(200):
        qtbot.keyClick(app.focusWidget(), QtCore.Qt.Key.Key_Tab)
        now = app.focusWidget()
        part = next((name for name, widget in parts.items() if widget.isAncestorOf(now)), None)
        if part is not None and part != order[-1]:
            order.append(part)
        if now is start:
            break
    assert order == ["import", "title", "page", "bar", "import"]
