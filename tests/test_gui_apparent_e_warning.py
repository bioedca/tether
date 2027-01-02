# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""The apparent-E warning of the Analyze section and its **Go to corrections** (#933).

The acceptance criteria of #933 that the application carries, one test or more each:

* each plot that draws a value of E — all of them apparent E — shows the warning while a
  project is open, and a plot that draws no E does not;
* the warning has the action "Go to corrections", which opens Curate and correct in the
  shell, and no way to hide it for good: no close button, no check box, and it shows
  again on every draw;
* the warning links to the corrections guide, ``docs/how-to/apply-corrections.md``.

The warning is one stop of the Tab key, on its link, which has a visible mark (#2621).

Headless ``pytest-qt``. The stores come from ``tests/_analysis_store.py``; nothing here is a
scientific oracle.
"""

from __future__ import annotations

import importlib.util
from pathlib import Path

import numpy as np
import pytest

pytest.importorskip("h5py")

from tether.services.notices import (  # noqa: E402
    APPARENT_E_GUIDE,
    APPARENT_E_TEXT,
    apparent_e_warning,
)
from tether.services.plots import APPARENT_E_PLOTS, PLOTS  # noqa: E402

_HAS_QT = all(importlib.util.find_spec(m) is not None for m in ("pyqtgraph", "PySide6"))
pytestmark = [
    pytest.mark.gui,
    pytest.mark.skipif(not _HAS_QT, reason="pyqtgraph/PySide6 not installed"),
]

ROOT = Path(__file__).resolve().parents[1]
_TEXT = f"{apparent_e_warning('the corrections guide')}."


@pytest.fixture
def modelled(tmp_path):
    """Four molecules of 40 frames with a two-state model."""
    from _analysis_store import build_store_with_model

    states = np.array([[(j // 5 + i) % 2 for j in range(40)] for i in range(4)])
    project, _keys = build_store_with_model(
        tmp_path, states, np.array([0.25, 0.75]), model_name="vbconhmm"
    )
    return project.path


@pytest.fixture
def make_section(qtbot):
    """Build an ``AnalysisSection`` and close it at the end of the test."""
    from tether.gui.analysis_section import AnalysisSection

    pages = []

    def make(**kwargs):
        page = AnalysisSection(**kwargs)
        qtbot.addWidget(page.widget)
        pages.append(page)
        return page

    yield make
    for page in pages:
        page.close()


def _box(page):
    from pyqtgraph.Qt import QtWidgets

    box = page.widget.findChild(QtWidgets.QWidget, "analysis-apparent-e-warning")
    assert box is not None
    return box


def _shows(page) -> bool:
    return _box(page).isVisibleTo(page.widget)


def test_each_plot_of_e_shows_the_warning_and_no_other_plot_does(make_section, modelled):
    page = make_section(go_to_corrections=lambda: None)
    page.set_project(modelled)
    for spec in PLOTS:
        page.set_plot(spec.id)
        expected = spec.id in APPARENT_E_PLOTS
        assert _shows(page) is expected, spec.id
        assert page.apparent_e_warning_text == (_TEXT if expected else None), spec.id


def test_with_no_project_there_is_no_warning(make_section, modelled):
    page = make_section(go_to_corrections=lambda: None)
    assert page.plot_id in APPARENT_E_PLOTS
    assert not _shows(page) and page.apparent_e_warning_text is None
    page.set_project(modelled)
    assert _shows(page)
    page.set_project(None)
    assert not _shows(page) and page.apparent_e_warning_text is None


def test_the_warning_cannot_be_hidden_for_good(make_section, modelled):
    from pyqtgraph.Qt import QtWidgets

    page = make_section(go_to_corrections=lambda: None)
    page.set_project(modelled)
    box = _box(page)
    # Its one control is Go to corrections: nothing closes it or turns it off.
    buttons = box.findChildren(QtWidgets.QAbstractButton)
    assert [b.text() for b in buttons] == ["Go to corrections"]
    assert not box.findChildren(QtWidgets.QCheckBox)
    # It shows again on every draw: a redraw, another plot and back, the project again.
    page.refresh()
    assert _shows(page)
    page.set_plot("population_state_number")
    assert not _shows(page)
    page.set_plot("population_transition_density")
    assert _shows(page)
    page.set_project(modelled)
    assert _shows(page)


def test_the_warning_shows_whether_or_not_the_figure_is_drawn(make_section, modelled):
    # A model-derived plot with no model chosen draws nothing, and still reads apparent E.
    page = make_section(go_to_corrections=lambda: None)
    page.set_project(modelled)
    page.remove_series(0)  # the default layer (#1973): no series in the layer list
    page.set_plot("population_transition_density")
    assert page.outcome.drawn is False  # no series in the layer list yet
    assert _shows(page)


def test_the_warning_carries_its_text_for_a_screen_reader(make_section, modelled):
    from pyqtgraph.Qt import QtWidgets

    page = make_section(go_to_corrections=lambda: None)
    page.set_project(modelled)
    label = page.widget.findChild(QtWidgets.QLabel, "analysis-apparent-e-text")
    assert label is not None
    assert label.property("tetherRole") == "caution"
    assert APPARENT_E_TEXT in label.text()
    assert label.accessibleName() == f"Apparent-E warning: {_TEXT}"


def test_go_to_corrections_runs_the_action_it_was_given(make_section, modelled, qtbot):
    from pyqtgraph.Qt import QtCore

    calls: list[str] = []
    page = make_section(go_to_corrections=lambda: calls.append("go"))
    page.set_project(modelled)
    button = page.go_to_corrections_button
    assert button.isVisibleTo(page.widget) and button.isEnabled()
    qtbot.mouseClick(button, QtCore.Qt.MouseButton.LeftButton)
    assert calls == ["go"]


def test_without_an_action_the_warning_shows_no_button(make_section, modelled):
    page = make_section()
    page.set_project(modelled)
    assert _shows(page)
    assert not page.go_to_corrections_button.isVisibleTo(page.widget)
    page.go_to_corrections()  # nothing to do, and nothing raises


def test_the_link_opens_the_corrections_guide(make_section, modelled, monkeypatch):
    from pyqtgraph.Qt import QtWidgets

    from tether.gui import about

    urls: list[str] = []
    monkeypatch.setattr(about, "open_external", lambda url: urls.append(url) or True)
    messages: list[str] = []
    page = make_section(status=messages.append, go_to_corrections=lambda: None)
    page.set_project(modelled)
    url = about.docs_page_url(APPARENT_E_GUIDE)
    assert page.corrections_guide_url == url
    label = page.widget.findChild(QtWidgets.QLabel, "analysis-apparent-e-text")
    assert f'href="{url}"' in label.text()
    label.linkActivated.emit(url)
    assert urls == [url]
    assert messages[-1] == f"Opened {url}"


@pytest.fixture
def tabbed(make_section, modelled, qtbot):
    """The page in a window that has the keyboard, its warning label, and a Tab key press."""
    from pyqtgraph.Qt import QtCore, QtWidgets

    page = make_section(go_to_corrections=lambda: None)
    page.set_project(modelled)
    page.widget.resize(1280, 800)
    with qtbot.waitActive(page.widget):
        page.widget.show()
        page.widget.activateWindow()
    label = page.widget.findChild(QtWidgets.QLabel, "analysis-apparent-e-text")

    def press(*, back: bool = False):
        """Press Tab, or Shift+Tab, and return the widget that has the focus after it."""
        key = QtCore.Qt.Key.Key_Backtab if back else QtCore.Qt.Key.Key_Tab
        shift = QtCore.Qt.KeyboardModifier.ShiftModifier
        none = QtCore.Qt.KeyboardModifier.NoModifier
        qtbot.keyClick(page.widget.focusWidget(), key, shift if back else none)
        return page.widget.focusWidget()

    return page, label, press


def test_the_warning_is_one_stop_of_tab_on_its_marked_link(tabbed):
    page, label, press = tabbed
    button = page.go_to_corrections_button
    button.setFocus()
    unmarked = label.grab().toImage()

    assert press(back=True) is label
    assert label.selectedText() == "the corrections guide"
    assert label.grab().toImage() != unmarked
    before = press(back=True)
    assert before not in (label, button)
    assert label.grab().toImage() == unmarked

    assert press() is label
    assert label.selectedText() == "the corrections guide"
    assert label.grab().toImage() != unmarked
    assert press() is button
    assert label.grab().toImage() == unmarked


@pytest.mark.parametrize("back", [False, True])
@pytest.mark.parametrize("word", ["first", "last"])
def test_tab_marks_the_link_when_other_text_was_selected(tabbed, back, word):
    page, label, press = tabbed
    page.go_to_corrections_button.setFocus()
    if not back:
        press(back=True)
        press(back=True)
    label.setSelection(0 if word == "first" else len(_TEXT) - 1, 1)
    assert press(back=back) is label
    assert label.selectedText() == "the corrections guide"


def test_return_on_the_link_opens_the_corrections_guide(tabbed, qtbot, monkeypatch):
    from pyqtgraph.Qt import QtCore

    from tether.gui import about

    urls: list[str] = []
    monkeypatch.setattr(about, "open_external", lambda url: urls.append(url) or True)
    page, label, press = tabbed
    page.go_to_corrections_button.setFocus()
    assert press(back=True) is label
    qtbot.keyClick(label, QtCore.Qt.Key.Key_Return)
    assert urls == [about.docs_page_url(APPARENT_E_GUIDE)]


def test_the_warning_can_be_selected_with_the_mouse_and_copied(tabbed, qtbot):
    from pyqtgraph.Qt import QtCore, QtGui, QtWidgets

    _page, label, _press = tabbed
    left = QtCore.Qt.MouseButton.LeftButton
    line = label.fontMetrics().height()
    area = label.contentsRect()
    qtbot.mousePress(label, left, pos=QtCore.QPoint(area.left() + 1, area.top() + line // 2))
    qtbot.mouseMove(label, QtCore.QPoint(area.left() + 200, area.top() + line // 2))
    qtbot.mouseRelease(label, left, pos=QtCore.QPoint(area.left() + 200, area.top() + line // 2))
    selected = label.selectedText()
    assert len(selected) > 5 and selected in _TEXT
    clipboard = QtWidgets.QApplication.clipboard()
    clipboard.clear()
    qtbot.keySequence(label, QtGui.QKeySequence(QtGui.QKeySequence.StandardKey.Copy))
    assert clipboard.text() == selected


def test_a_screen_reader_gets_the_whole_warning_at_its_stop(tabbed):
    from pyqtgraph.Qt import QtGui

    page, label, press = tabbed
    page.go_to_corrections_button.setFocus()
    assert press(back=True) is label
    accessible = QtGui.QAccessible.queryAccessibleInterface(label)
    assert accessible.text(QtGui.QAccessible.Text.Name) == f"Apparent-E warning: {_TEXT}"
    assert accessible.state().focused


def test_a_source_file_of_the_docs_maps_to_its_published_page():
    from tether.gui.about import DOCS_ROOT, docs_page_url

    assert (ROOT / APPARENT_E_GUIDE).is_file()
    assert docs_page_url(APPARENT_E_GUIDE, "1.2.3") == f"{DOCS_ROOT}1.2/how-to/apply-corrections/"
    assert docs_page_url("docs/index.md", "1.2.3") == f"{DOCS_ROOT}1.2/"
    assert docs_page_url("docs/api/index.md", "1.2.0rc1") == f"{DOCS_ROOT}latest/api/"


def test_in_the_shell_go_to_corrections_opens_curate_and_correct(section_shell, qtbot):
    from pyqtgraph.Qt import QtCore

    shell = section_shell("analyze")
    page = shell.analysis_section
    assert shell.section == "analyze"
    assert page.plot_id in APPARENT_E_PLOTS
    assert _shows(page)
    qtbot.mouseClick(page.go_to_corrections_button, QtCore.Qt.MouseButton.LeftButton)
    assert shell.section == "curate"
    # Back in Analyze, the warning shows again: nothing hid it.
    shell.set_section("analyze")
    assert _shows(page)


def test_the_shell_names_the_next_correction_step(section_shell, tmp_path):
    from test_cli_status import _store
    from tether.project import readiness as rd

    (tmp_path / "mapped").mkdir()
    path = _store(tmp_path / "mapped")
    shell = section_shell(project=path)
    shell.set_section("analyze")
    action = rd.read_project_readiness(path).stage("corrections").action
    assert action
    assert shell.go_to_corrections() == "curate"
    assert shell.section == "curate"
    assert shell.status_message == f"Next correction step: {action}"


def test_go_to_corrections_reads_the_readiness_again(section_shell, tmp_path):
    # A record read before a correction must not name a step that is already done.
    from test_cli_status import _curated
    from tether.project import readiness as rd

    (tmp_path / "before").mkdir()
    (tmp_path / "now").mkdir()
    before = _curated(tmp_path / "before", "APPARENT_REVIEW")
    now = _curated(tmp_path / "now", "GAMMA_REVIEW")
    shell = section_shell("analyze", project=now)
    shell._readiness = rd.read_project_readiness(before)
    assert shell.go_to_corrections() == "curate"
    action = rd._CORRECTION_ACTIONS["GAMMA_REVIEW"]
    assert shell.status_message == f"Next correction step: {action}"


def test_go_to_corrections_says_when_the_corrections_are_done(section_shell, tmp_path):
    from test_cli_status import _curated
    from tether.gui import shell as shell_mod

    (tmp_path / "done").mkdir()
    shell = section_shell("analyze", project=_curated(tmp_path / "done", "ANALYSIS_READY"))
    page = shell.analysis_section
    assert _shows(page)  # the plots read apparent E after the corrections too
    assert shell.go_to_corrections() == "curate"
    assert shell.status_message == shell_mod._CORRECTIONS_DONE_TEXT
