# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""The Analysis set dock of Analyze (#935, PRD §7.7).

Headless ``pytest-qt`` tests (``QT_QPA_PLATFORM=offscreen``) of the acceptance criteria, in the
real window: the dock opens and closes, a set is made, its settings change, and a freeze adds a
version. The stores are the synthetic ones of ``test_analysis_sets``.
"""

from __future__ import annotations

import pytest

pytest.importorskip("h5py")

from _gui_harness import needs_qt  # noqa: E402
from test_analysis_sets import _store  # noqa: E402, PLC2701
from tether.gui.analysis_set_editor import NO_SET_TEXT  # noqa: E402
from tether.project import analysis_sets as core  # noqa: E402

pytestmark = [pytest.mark.gui, needs_qt]

NAME = "analyze-analysis-set"
LIMIT_MS = 20_000


@pytest.fixture
def editor_of(section_shell, qtbot):
    """Open a project with the Analysis set dock in view, and return the window and the dock."""

    def build(path):
        shell = section_shell("analyze", project=path)
        with qtbot.waitExposed(shell.window):
            shell.window.show()
        shell.show_panel(NAME)
        (editor,) = shell._analysis_pages
        return shell, editor

    return build


@pytest.fixture
def one(tmp_path):
    return _store(tmp_path / "day1", "one")[0].path


def _definition(path):
    (found,) = core.read_analysis_sets(path).values()
    return found.definition


def _freeze(editor, qtbot) -> None:
    before = editor._versions.count()
    editor._freeze.click()
    qtbot.waitUntil(lambda: editor._versions.count() > before, timeout=LIMIT_MS)


def test_the_dock_starts_closed_and_opens_from_the_menu_and_from_add_selection(
    section_shell, qtbot, one
) -> None:
    shell = section_shell("analyze", project=one)
    with qtbot.waitExposed(shell.window):
        shell.window.show()
    (dock,) = shell.section_docks("analyze")
    (editor,) = shell._analysis_pages
    assert dock.objectName() == NAME and dock.isHidden()
    (entry,) = [a for a in shell.section_menus("analyze")[1].actions() if a.isEnabled()]
    assert entry.text() == "Analysis set"
    entry.trigger()
    assert not dock.isHidden() and editor._new.hasFocus()
    # It is as the user left it after another section, and closed again in the default layout.
    shell.set_section("curate")
    assert dock.isHidden()
    shell.set_section("analyze")
    assert not dock.isHidden()
    shell.reset_layout()
    shell.set_section("analyze")
    assert dock.isHidden()
    shell.analysis_section.add_menu.aboutToShow.emit()
    last = shell.analysis_section.add_menu.actions()[-1]
    assert last.text() == "Analysis set…"
    last.trigger()
    assert not dock.isHidden()


def test_a_set_is_made_from_the_open_project(editor_of, one, monkeypatch) -> None:
    from pyqtgraph.Qt import QtWidgets

    _shell, editor = editor_of(one)
    assert editor.overview is None
    assert not editor._empty.isHidden() and editor._body.isHidden()
    assert editor._freeze.accessibleDescription() == NO_SET_TEXT and not editor._freeze.isEnabled()
    monkeypatch.setattr(QtWidgets.QInputDialog, "getText", lambda *_a, **_k: (" WT ", True))

    def answer(box) -> None:
        cancel = box.button(QtWidgets.QMessageBox.StandardButton.Cancel)
        assert box.defaultButton() is cancel  # no E values are chosen for the person
        buttons = {button.text(): button for button in box.buttons()}
        buttons.get(choice, cancel).click()

    monkeypatch.setattr(QtWidgets.QMessageBox, "exec", answer)
    choice = "Cancel"
    editor._new.click()
    assert editor.overview is None
    choice = "Corrected E"
    editor._new.click()
    assert _definition(one).mode == "corrected"
    assert editor.edit(mode="apparent")
    assert editor._sets.currentText() == "WT"
    assert editor._empty.isHidden() and not editor._body.isHidden()
    assert set(_definition(one).members) == {"owner"}
    assert editor.check_text == "A version takes 4 of the 4 molecules in the set."


def test_the_settings_are_kept_and_a_freeze_adds_a_version(editor_of, qtbot, one) -> None:
    shell, editor = editor_of(one)
    assert editor.new("WT", "apparent")
    combo = editor._settings["scope"]
    combo.setCurrentIndex(combo.findText("Per movie"))
    combo.activated.emit(combo.currentIndex())
    editor._kinetic.click()
    definition = _definition(one)
    assert (definition.scope, definition.kinetic) == ("per_movie", False)
    assert editor.edit(mode="corrected")
    assert "The set cannot be frozen" in editor.check_text
    assert "ANALYSIS_READY" not in editor.check_text
    assert not editor._freeze.isEnabled()
    assert editor.edit(mode="apparent", name="WT 2")
    assert editor._sets.currentText() == "WT 2"

    _freeze(editor, qtbot)
    assert editor._versions.item(0).text().startswith("Version 1: 4 molecules, 1 movie, ")
    assert editor.message == "Froze version 1."
    assert shell.curation_project is not None  # the window keeps its claim on the new file
    editor._freeze.click()
    qtbot.waitUntil(lambda: "Nothing changed" in editor.message, timeout=LIMIT_MS)
    assert editor._versions.count() == 1


def test_a_read_only_project_turns_each_change_off(editor_of, section_shell, one) -> None:
    _writer, first = editor_of(one)
    assert first.new("WT", "apparent")
    _reader, editor = editor_of(one)
    assert editor.overview is not None
    for control in (editor._new, editor._rename, editor._freeze, editor._kinetic):
        assert not control.isEnabled()
        assert "read-only" in control.toolTip()


@pytest.mark.parametrize("size", [(1366, 768), (1, 1)], ids=["1366x768", "smallest"])
def test_the_dock_and_the_plot_fit_a_small_window(editor_of, qtbot, one, size) -> None:
    shell, editor = editor_of(one)
    assert editor.new("WT", "apparent")
    shell.window.resize(*size)
    (dock,) = shell.section_docks("analyze")
    qtbot.waitUntil(lambda: dock.isVisible() and editor.widget.width() > 1)
    if size != (1, 1):
        assert (shell.window.width(), shell.window.height()) == size
    assert shell.window.width() <= 1366 and shell.window.height() <= 768
    page = shell.section_page("analyze")
    assert page.isVisible() and page.width() >= page.minimumSizeHint().width()
    # Each control has the width that its text needs, and nothing scrolls sideways.
    assert editor._scroll.horizontalScrollBar().maximum() == 0
    for button in (editor._new, editor._rename, editor._freeze):
        assert button.width() >= button.minimumSizeHint().width()
