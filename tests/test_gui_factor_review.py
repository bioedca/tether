# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""The Factor review dock: the bleedthrough, γ and blocked pages (#930), headless.

Each test opens a real ``.tether`` in the window and drives the dock as a person would: the
page of the correction state shows, a control is off with the reason until its action is
valid, and each action is a service command whose event moves the correction state (#925).
The report a page writes is the one ``tether.services.correction_evidence.write_report``
writes for the same project.
"""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path

import pytest

pytest.importorskip("h5py")

_HAS_QT = all(importlib.util.find_spec(m) is not None for m in ("pyqtgraph", "PySide6"))
pytestmark = [
    pytest.mark.gui,
    pytest.mark.skipif(not _HAS_QT, reason="pyqtgraph/PySide6 not installed"),
]

A, B = "cond-a", "cond-b"
REF = "donly-2026-10.tether, 41 donor-only molecules"


@pytest.fixture
def shell(qapp, qtbot, tmp_path):
    from tether.gui.shell import TetherShell

    s = TetherShell(preferences_file=tmp_path / "user" / "preferences.json")
    qtbot.addWidget(s.window)
    yield s
    s.close()


def _text(value) -> str:
    return value.decode() if isinstance(value, bytes) else str(value)


def _state(path: Path) -> str:
    from tether.project.correction_states import read_correction_state

    return read_correction_state(path).state.value


def _in_words(text: str) -> str:
    """Check that a text of the window has no name of a state and no issue number (#2374)."""
    import re

    from tether.project.correction_states import CorrectionState

    assert not [s.value for s in CorrectionState if s.value in text], text
    assert re.search(r"#\d", text) is None, text
    return text


def _wait(shell, qtbot) -> None:
    qtbot.waitUntil(lambda: not shell.is_idealizing, timeout=20_000)


def _locked(path: Path, act) -> None:
    from tether.project.core import Project

    project = Project.open(path)
    project.acquire_lock()
    try:
        act(project)
    finally:
        project.release_lock()


def _confirm(path: Path, tmp_path: Path, *conditions: str) -> None:
    from test_correction_versions import _confirm_factors

    report = tmp_path / "given.json"
    report.write_text(json.dumps({"alpha": 0.1}), encoding="utf-8")
    _locked(path, lambda p: _confirm_factors(p, report, *conditions))


def _gamma_project(tmp_path: Path, conditions: list[str]) -> Path:
    """A γ pass over 12 bleach-step molecules per condition list, α confirmed: GAMMA_REVIEW."""
    from test_correction_versions import _conditions
    from test_project_gamma import _gamma_store
    from tether.project.gamma import compute_gamma

    path = tmp_path / "g.tether"
    _gamma_store(path, n_mol=len(conditions), gamma_true=1.2, alpha=0.1)
    _conditions(path, conditions)
    compute_gamma(path)
    _confirm(path, tmp_path, *sorted(set(conditions)))
    return path


def _open(shell, path: Path):
    assert shell.load_project(path) is not None
    assert shell.curation_project is not None
    review = shell.factor_review
    assert review is not None
    return review


# --- the dock ----------------------------------------------------------------------------------


def test_the_dock_belongs_to_curate_and_correct_and_reads_nothing_without_a_project(shell) -> None:
    from pyqtgraph.Qt import QtWidgets

    review = shell.factor_review
    assert review.page_titles == ("Bleedthrough", "Gamma", "Blocked")
    dock = review.widget.parentWidget()
    while dock is not None and not isinstance(dock, QtWidgets.QDockWidget):
        dock = dock.parentWidget()
    assert dock is not None and dock.windowTitle() == "Factor review"
    page = review.bleedthrough_page
    assert "Open a project" in page.findChildren(QtWidgets.QLabel)[0].text()


def _dock_of(widget):
    from pyqtgraph.Qt import QtWidgets

    while widget is not None and not isinstance(widget, QtWidgets.QDockWidget):
        widget = widget.parentWidget()
    return widget


def _tab_round(shell, qtbot, start, key: str) -> list:
    """Press ``key`` from ``start`` until the focus is back there; return each stop.

    Every stop is a control of the window's own area or of a dock that is in sight: Qt puts a
    dock that is behind another tab outside the window, and a tab bar with nothing to choose
    from too.
    """
    from pyqtgraph.Qt import QtCore, QtWidgets

    start.setFocus()
    stops = [start]
    while True:
        qtbot.keyClick(stops[-1], getattr(QtCore.Qt.Key, key))
        focus = QtWidgets.QApplication.focusWidget()
        if focus is start:
            return stops
        assert focus not in stops, f"{key} went back to {focus} and never reached {start}"
        dock = _dock_of(focus)
        assert dock is None or shell.window.rect().intersects(dock.geometry()), dock.objectName()
        if isinstance(focus, QtWidgets.QTabBar):
            assert shell.window.rect().intersects(focus.geometry()), "a tab bar out of sight"
        stops.append(focus)


def test_tab_from_the_molecule_list_passes_over_a_dock_behind_another_tab(
    section_shell, qtbot
) -> None:
    from test_shell_basics import _activate

    shell = section_shell("curate", movie=False)
    _activate(shell, qtbot)
    factors, browser = shell.factor_review_dock, _dock_of(shell.molecule_list)
    # Qt calls the dock visible although its tab is not the selected one.
    assert factors.isVisible() and not shell.window.rect().intersects(factors.geometry())
    forward = _tab_round(shell, qtbot, shell.molecule_list, "Key_Tab")
    back = _tab_round(shell, qtbot, shell.molecule_list, "Key_Backtab")
    assert set(forward) == set(back)
    assert len({_dock_of(stop) for stop in forward}) > 2  # the other docks are reached
    assert factors.isVisible() and not factors.isHidden()

    # In front, the dock is reached, and Tab leaves its table; the Browser is behind now.
    shell.show_factor_review()
    page = shell.factor_review._switch
    stops = _tab_round(shell, qtbot, page, "Key_Tab")
    assert shell.factor_review._bt_table in stops
    assert browser not in {_dock_of(stop) for stop in stops}
    assert set(_tab_round(shell, qtbot, page, "Key_Backtab")) == set(stops)


def test_tab_passes_over_the_tab_bar_that_a_closed_dock_leaves(section_shell, qtbot) -> None:
    from pyqtgraph.Qt import QtCore, QtWidgets

    from test_shell_basics import _activate

    shell = section_shell("curate", movie=False)
    _activate(shell, qtbot)
    direct = QtCore.Qt.FindChildOption.FindDirectChildrenOnly
    (bar,) = shell.window.findChildren(QtWidgets.QTabBar, options=direct)
    assert bar in _tab_round(shell, qtbot, shell.molecule_list, "Key_Tab")  # it has two tabs
    shell.factor_review_dock.close()
    # Qt keeps the bar, not hidden, and moves it out of the window.
    qtbot.waitUntil(lambda: not shell.window.rect().intersects(bar.geometry()))
    assert not bar.isHidden()
    for key in ("Key_Tab", "Key_Backtab"):
        assert bar not in _tab_round(shell, qtbot, shell.molecule_list, key)
    assert not bar.isHidden()


@pytest.mark.parametrize("floating", [False, True])
def test_review_factors_moves_the_focus_to_the_page_list(section_shell, qtbot, floating) -> None:
    from pyqtgraph.Qt import QtWidgets

    from test_shell_basics import _activate

    shell = section_shell("curate", movie=False)
    _activate(shell, qtbot)
    dock = shell.factor_review_dock
    dock.setFloating(floating)
    shell.window.activateWindow()
    shell.molecule_list.setFocus()
    qtbot.waitUntil(lambda: QtWidgets.QApplication.focusWidget() is shell.molecule_list)
    shell._act_factor_review.trigger()
    page_list = shell.factor_review._switch
    qtbot.waitUntil(lambda: QtWidgets.QApplication.focusWidget() is page_list)
    # The keys go to the window that is active, which is the dock itself while it floats.
    qtbot.waitUntil(lambda: QtWidgets.QApplication.activeWindow() is page_list.window())
    assert dock.isWindow() == floating


def test_the_page_list_shows_its_focus_with_no_key_pressed(section_shell, qtbot) -> None:
    from test_shell_basics import _activate

    shell = section_shell("curate", movie=False)
    _activate(shell, qtbot)
    page_list = shell.factor_review._switch
    shell.factor_review_dock.raise_()
    shell.molecule_list.setFocus()
    plain = page_list.grab().toImage()
    shell.show_factor_review()
    assert page_list.hasFocus()
    assert page_list.grab().toImage() != plain
    shell.molecule_list.setFocus()
    assert page_list.grab().toImage() == plain


def test_the_keys_act_on_the_page_list_after_review_factors(section_shell, qtbot) -> None:
    from pyqtgraph.Qt import QtCore

    from test_shell_basics import _activate

    shell = section_shell("curate", movie=False)
    _activate(shell, qtbot)
    shell.molecule_list.setCurrentRow(1)
    shell.show_factor_review()
    page_list, before = shell.factor_review._switch, len(shell.controller.history)
    qtbot.keyClick(page_list, QtCore.Qt.Key.Key_Down)
    assert shell.factor_review.current_page is shell.factor_review.gamma_page
    qtbot.keyClick(page_list, QtCore.Qt.Key.Key_Up)
    assert shell.factor_review.current_page is shell.factor_review.bleedthrough_page
    qtbot.keyClick(page_list, QtCore.Qt.Key.Key_Space)
    assert page_list.view().isVisible()
    page_list.hidePopup()
    assert shell.molecule_list.currentRow() == 1
    assert len(shell.controller.history) == before  # no curation command, so no label


def test_review_factors_leaves_the_focus_alone_with_no_project(section_shell, qtbot) -> None:
    from pyqtgraph.Qt import QtWidgets

    from test_shell_basics import _activate

    shell = section_shell("curate", project=False)
    _activate(shell, qtbot)
    button = shell.start_page.open_button
    button.setFocus()
    shell.show_factor_review()
    assert QtWidgets.QApplication.focusWidget() is button
    assert shell.status_message == "Review factors: open or import a project first"


@pytest.mark.parametrize("kind", ["bleedthrough", "gamma"])
def test_tab_and_shift_tab_leave_the_table_of_a_page(section_shell, qtbot, kind) -> None:
    from pyqtgraph.Qt import QtCore, QtWidgets

    from test_shell_basics import _activate
    from tether.gui.factor_review import _fill

    shell = section_shell("curate", movie=False)
    _activate(shell, qtbot)
    shell.show_factor_review()
    review = shell.factor_review
    review.show_page(kind)
    table = {"bleedthrough": review._bt_table, "gamma": review._gm_table}[kind]
    # An empty table lets Tab go in any case: it has no next cell to move to.
    _fill(table, [("x",) * table.columnCount()] * 2)
    for key in (QtCore.Qt.Key.Key_Tab, QtCore.Qt.Key.Key_Backtab):
        table.setFocus()
        assert QtWidgets.QApplication.focusWidget() is table
        qtbot.keyClick(table, key)
        assert QtWidgets.QApplication.focusWidget() is not table


@pytest.mark.parametrize("kind", ["bleedthrough", "gamma"])
def test_up_and_down_choose_the_row_of_a_table_and_left_and_right_the_molecule(
    section_shell, qtbot, tmp_path, kind
) -> None:
    from pyqtgraph.Qt import QtCore

    from test_shell_basics import _activate

    path = _gamma_project(tmp_path, [A] * 6 + [B] * 6)
    shell = section_shell("curate", project=path)
    _activate(shell, qtbot)
    shell.show_factor_review()
    review, molecules = shell.factor_review, shell.molecule_list
    review.show_page(kind)
    table = {"bleedthrough": review._bt_table, "gamma": review._gm_table}[kind]
    assert table.rowCount() >= 2
    molecules.setCurrentRow(1)
    table.setFocus()
    table.setCurrentCell(0, 0)

    def press(name: str) -> tuple[int, int]:
        qtbot.keyClick(table, getattr(QtCore.Qt.Key, name))
        (row,) = (index.row() for index in table.selectionModel().selectedRows())
        return row, molecules.currentRow()

    assert press("Key_Down") == (1, 1)
    assert press("Key_Up") == (0, 1)
    assert press("Key_Right") == (0, 2)
    assert press("Key_Left") == (0, 1)

    # With the focus on the molecule list, Down is the next molecule again.
    molecules.setFocus()
    qtbot.keyClick(molecules, QtCore.Qt.Key.Key_Down)
    assert (table.currentRow(), molecules.currentRow()) == (0, 2)


def _text_room(field) -> int:
    """The width of the text area of the line edit ``field``."""
    from pyqtgraph.Qt import QtWidgets

    option = QtWidgets.QStyleOptionFrame()
    field.initStyleOption(option)
    rect = field.style().subElementRect(
        QtWidgets.QStyle.SubElement.SE_LineEditContents, option, field
    )
    margins = field.textMargins()
    return rect.width() - margins.left() - margins.right()


def test_column_titles_and_placeholders_fit_at_the_default_layout(shell, qtbot, tmp_path):
    """No column title or placeholder is cut at the default layout (#1969): each column is
    at least as wide as its short title, whose tooltip gives it in full, and a cell longer
    than a column shows whole in its tooltip; each placeholder fits its field."""
    path = _gamma_project(tmp_path, [A] * 12)
    review = _open(shell, path)
    shell.window.show()
    qtbot.waitExposed(shell.window)
    shell.show_factor_review()
    pages = {
        "bleedthrough": (review._bt_table, (review._bt_alpha, review._bt_reference)),
        "gamma": (review._gm_table, (review._gm_reason,)),
    }
    for kind, (table, fields) in pages.items():
        review.show_page(kind)
        qtbot.waitUntil(lambda t=table: t.isVisible())
        assert table.rowCount() > 0
        header = table.horizontalHeader()
        metrics = header.fontMetrics()
        for c in range(table.columnCount()):
            item = table.horizontalHeaderItem(c)
            title = item.text()
            assert metrics.horizontalAdvance(title) <= table.columnWidth(c), (kind, title)
            assert item.toolTip(), (kind, title)
            for r in range(table.rowCount()):
                cell = table.item(r, c)
                assert cell.toolTip() == cell.text()
        # The 64-hex molecule key no longer takes the width of every other column.
        assert max(table.columnWidth(c) for c in range(table.columnCount())) <= max(
            120, *(header.sectionSizeHint(c) for c in range(table.columnCount()))
        )
        for field in fields:
            text = field.placeholderText()
            assert field.fontMetrics().horizontalAdvance(text) <= _text_room(field), text
            assert len(field.toolTip()) > len(text), text


#: A reason that no write can start, as long as one gets: the refusal of a held lock (#626).
_LOCKED = (
    "project is read-only: write lock unavailable: C:\\Users\\someone\\Documents\\projects\\"
    "2026\\riboswitch\\titration\\replicate\\project.tether.lock is locked: held by "
    "someone@computer (pid 4242, acquired 2026-12-24T10:05:55.683628+00:00); a takeover becomes "
    "possible at 2026-12-24 10:35 UTC if the holder stays idle"
)


def _cut(review, page: str) -> list[str]:
    """The buttons and the reasons of ``page`` that are not whole in sight, without a scroll."""
    from pyqtgraph.Qt import QtWidgets

    names = {
        "bleedthrough": ("_bt_confirm", "_bt_save", "_bt_hint"),
        "gamma": (
            *("_gm_exclude", "_gm_include", "_gm_decide_hint"),
            *("_gm_approve", "_gm_save", "_gm_hint"),
        ),
    }[page]
    review.show_page(page)
    for _ in range(3):  # a new text, then the size of its label, then the page around it
        QtWidgets.QApplication.processEvents()
    cut = []
    for name in names:
        widget = getattr(review, name)
        whole = widget.visibleRegion().boundingRect() == widget.rect()
        if isinstance(widget, QtWidgets.QLabel):
            assert widget.text().startswith("Unavailable: "), name
            whole = whole and widget.height() >= widget.heightForWidth(widget.width())
            whole = whole and widget.width() >= widget.minimumSizeHint().width()
        if not whole:
            cut.append(name)
    return cut


def test_each_reason_is_in_sight_with_its_button_at_the_first_places(shell, qtbot, tmp_path):
    """#2188: at 1563×975 no button and no reason needs a scroll, with the longest reasons."""
    path = _gamma_project(tmp_path, [A] * 12)
    shell.window.resize(1563, 975)
    with qtbot.waitExposed(shell.window):
        shell.window.show()
    review = _open(shell, path)
    shell.show_factor_review()

    review._bt_table.selectRow(0)
    review._bt_alpha.setText("0.12345678901234567")
    assert review.confirm_factor(), shell.messages.latest.text
    review._bt_alpha.setText("-1.2345678901234567e-100")
    review._bt_source.setCurrentIndex(-1)
    assert "outside the valid range" in review._bt_hint.text()
    assert "it has no source" in review._bt_hint.text()
    assert _cut(review, "bleedthrough") == []
    review._gm_table.selectRow(0)
    assert "needs a reason" in review._gm_decide_hint.text()
    assert "each molecule needs the α" in review._gm_hint.text()  # its α is the 0.1 of before
    assert _cut(review, "gamma") == []

    review._write_unavailable = lambda: _LOCKED
    review.refresh()
    assert _cut(review, "bleedthrough") == []
    assert _cut(review, "gamma") == []


@pytest.mark.parametrize("size", [(900, 420), (1366, 768)])
def test_a_low_dock_scrolls_to_the_whole_page_and_no_part_covers_another(
    shell, qtbot, tmp_path, size
):
    """#2188: with no room for the evidence and the reasons, the page is as high as both.

    #2265: the part that scrolls is as high as the trace, so the whole trace shows at once.
    """
    from pyqtgraph.Qt import QtCore, QtWidgets

    path = _gamma_project(tmp_path, [A] * 12)
    shell.window.resize(*size)
    with qtbot.waitExposed(shell.window):
        shell.window.show()
    review = _open(shell, path)
    shell.show_factor_review()
    review._write_unavailable = lambda: _LOCKED
    review.refresh()
    _cut(review, "gamma")
    page = review.gamma_page
    assert page.verticalScrollBar().maximum() > 0
    hint = review._gm_hint
    assert hint.height() >= hint.heightForWidth(hint.width())
    assert hint.geometry().bottom() < page.widget().height()
    assert review._gm_graphics.height() >= 140
    assert review._gm_table.geometry().bottom() < review._gm_graphics.geometry().top()

    evidence = review._gm_graphics.parentWidget()
    while not isinstance(evidence, QtWidgets.QScrollArea):
        evidence = evidence.parentWidget()
    assert evidence is not page
    assert evidence.viewport().height() >= review._gm_graphics.height()
    trace = review._gm_graphics.viewport()
    for area in (evidence, page):
        top = trace.mapTo(area.widget(), QtCore.QPoint(0, 0)).y()
        area.verticalScrollBar().setValue(top)
    QtWidgets.QApplication.processEvents()
    assert trace.visibleRegion().boundingRect().height() == trace.height()


def test_each_button_of_the_dock_says_what_it_does(shell, tmp_path) -> None:
    """Each button has a tooltip of one sentence on what it does while it is on, and the
    reason in its place while it is off (#1969)."""
    path = _gamma_project(tmp_path, [A] * 12)
    review = _open(shell, path)
    for control, _rule in review._rules():
        tip = review._tips[id(control)]
        assert tip.endswith(".") and tip.count(".") == 1 and tip[0].isupper(), tip
        if control.isEnabled():
            assert control.toolTip() == tip, control.text()
        else:
            assert control.toolTip() != tip, control.text()
    assert review._gm_save.isEnabled() and review._gm_save.toolTip().startswith("Save the")


def test_the_state_line_names_the_next_action(shell, tmp_path) -> None:
    """The state line of each page reads in plain words with what to do next (#1969)."""
    path = _gamma_project(tmp_path, [A] * 12)
    review = _open(shell, path)
    for label in (review._bt_state, review._gm_state, review._bl_state):
        text = label.text()
        assert text.startswith("Corrections: the γ evidence waits for your review"), text
        assert "GAMMA_REVIEW" not in text and "Next: " in text and "Approve" in text


# --- the end of the initial curation (#2760) ---------------------------------------------------


def _answer(monkeypatch, button: str) -> list[str]:
    """Press ``button`` of each question box that opens; return the texts of the boxes."""
    from pyqtgraph.Qt import QtWidgets

    asked: list[str] = []

    def press(box) -> int:
        assert box.defaultButton().text().replace("&", "") == "Cancel"
        assert box.escapeButton() is box.defaultButton()
        asked.append(f"{box.text()} {box.informativeText()}")
        (chosen,) = (b for b in box.buttons() if b.text().replace("&", "") == button)
        chosen.click()
        return 0

    monkeypatch.setattr(QtWidgets.QMessageBox, "exec", press)
    return asked


def test_an_extracted_project_goes_on_to_its_corrections_in_the_window(
    shell, tmp_path, monkeypatch
) -> None:
    from test_cli_correction_events import extracted_project
    from tether.gui.corrected_review import INITIAL_TEXT
    from tether.project.correction_states import read_correction_transitions

    path = extracted_project(tmp_path)
    review = _open(shell, path)
    assert review.current_page is review.bleedthrough_page
    button = review._in_finish
    assert button.text() == INITIAL_TEXT and button.isEnabled()
    assert not review._in_row.isHidden()
    for label in (review._bt_state, shell.review_page.status_label):
        assert f"Next: click {INITIAL_TEXT} on the Bleedthrough page" in _in_words(label.text())

    asked = _answer(monkeypatch, "Cancel")
    before = path.read_bytes()
    button.click()
    (question,) = asked
    assert "2 molecules in 1 movie are undecided" in question
    assert "cannot be undone" in question
    assert path.read_bytes() == before and _state(path) == "APPARENT_REVIEW"
    assert shell.messages.latest.text == f"{INITIAL_TEXT} cancelled: nothing was written"

    assert shell.set_curator_name("A. Curator")
    _answer(monkeypatch, INITIAL_TEXT)
    button.click()
    assert _state(path) == "BLEEDTHROUGH_REQUIRED"
    (row,) = read_correction_transitions(path)
    assert (row.actor.by, row.actor.name) == ("person", "A. Curator") and row.timestamp
    assert review._in_row.isHidden()
    said = _in_words(shell.messages.latest.text)
    assert said.startswith("Initial curation finished by A. Curator (2 molecules in 1 movie are")
    assert said.endswith("Corrections: the leakage factor α waits for your confirmation")

    # A confirmed α with a source then moves the same project on.
    review._bt_alpha.setText("0.08")
    review._bt_source.setCurrentText("literature")
    review._bt_reference.setText("Lee 2005")
    assert review.confirm_factor(), shell.messages.latest.text
    assert _state(path) == "GAMMA_REVIEW"


def test_the_window_does_not_ask_with_no_undecided_molecule(shell, tmp_path, monkeypatch) -> None:
    from test_curation_finishes import _store
    from test_services_correction_events import decide_all

    path, _ = _store(tmp_path)
    decide_all(path)
    review = _open(shell, path)
    asked = _answer(monkeypatch, "Cancel")
    assert review.finish_initial_curation(), shell.messages.latest.text
    assert asked == [] and _state(path) == "BLEEDTHROUGH_REQUIRED"


def test_the_initial_curation_is_finished_only_in_its_state(shell, tmp_path, monkeypatch) -> None:
    path = _gamma_project(tmp_path, [A] * 12)
    review = _open(shell, path)
    asked = _answer(monkeypatch, "Cancel")
    assert review._in_row.isHidden()
    assert not review.finish_initial_curation()
    said = _in_words(shell.messages.latest.text)
    assert said.startswith("Finish initial curation unavailable: the correction state is “the γ")
    assert asked == [] and _state(path) == "GAMMA_REVIEW"


def test_finish_initial_curation_says_why_it_is_off(shell, tmp_path, monkeypatch) -> None:
    from test_curation_finishes import _store

    path, _ = _store(tmp_path)
    review = _open(shell, path)
    monkeypatch.setattr(review, "_write_unavailable", lambda: _LOCKED)
    review.refresh()
    assert not review._in_row.isHidden() and not review._in_finish.isEnabled()
    assert review._in_hint.text().startswith("Unavailable: ")
    assert not review.finish_initial_curation()
    assert _state(path) == "APPARENT_REVIEW"


# --- the bleedthrough page ---------------------------------------------------------------------


def test_a_factor_is_confirmed_only_with_a_source_and_its_report_is_the_evidence(
    shell, qtbot, tmp_path
) -> None:
    from test_leakage_factors import _store
    from tether.project import approvals
    from tether.project import correction_states as cs
    from tether.project.leakage_factors import SOURCE_LITERATURE, current_leakage_factors

    path = tmp_path / "b.tether"
    _store(path, [A, B])
    _locked(
        path,
        lambda p: cs.send_event(p, cs.CorrectionEvent.FINISH_INITIAL_CURATION, cs.Actor.person()),
    )
    review = _open(shell, path)
    assert review.current_page is review.bleedthrough_page
    assert review._bt_table.rowCount() == 2

    review._bt_alpha.setText("0.08")
    review._bt_source.setCurrentText(SOURCE_LITERATURE)
    assert not review._bt_confirm.isEnabled()  # no reference text: no source
    assert "no reference text" in review._bt_hint.text()
    assert not review.confirm_factor()
    assert current_leakage_factors(path) == {}

    review._bt_reference.setText("Lee 2005")
    assert review._bt_confirm.isEnabled()
    assert review.confirm_factor(), shell.messages.latest.text
    factor = current_leakage_factors(path)[A]
    assert factor.confirmed and factor.alpha == pytest.approx(0.08)
    (approval,) = approvals.read_approvals(path)
    (report,) = sorted((tmp_path / "b-reports").glob("bleedthrough-*.json"))
    assert set(approval.report) == {report.name, report.with_suffix(".png").name}
    named = {"condition_id": A, "alpha": 0.08, "source": "literature", "reference": "Lee 2005"}
    assert json.loads(report.read_text(encoding="utf-8"))["decision"]["factors"] == [named]
    assert _state(path) == "BLEEDTHROUGH_REQUIRED"  # cond-b still has no factor
    assert "Lee 2005" in [review._bt_table.item(0, c).text() for c in range(7)]

    said = shell.messages.latest.text
    assert said.startswith("Confirmed the bleedthrough factor of ")
    assert said.endswith("). Corrections: the leakage factor α waits for your confirmation")

    review._bt_condition.setCurrentIndex(review._bt_condition.findData(B))
    review._bt_alpha.setText("0.07")
    assert review.confirm_factor(), shell.messages.latest.text
    assert _state(path) == "GAMMA_REVIEW"
    shell.refresh_readiness()
    assert review.current_page is review.gamma_page


def test_a_condition_with_no_value_leaves_the_form_empty(shell, tmp_path) -> None:
    from test_leakage_factors import _store
    from tether.project import correction_states as cs
    from tether.project.leakage_factors import SOURCE_LITERATURE

    path = tmp_path / "b.tether"
    _store(path, [A, B])
    _locked(
        path,
        lambda p: cs.send_event(p, cs.CorrectionEvent.FINISH_INITIAL_CURATION, cs.Actor.person()),
    )
    review = _open(shell, path)
    review._bt_alpha.setText("0.08")
    review._bt_source.setCurrentText(SOURCE_LITERATURE)
    review._bt_reference.setText("Lee 2005")
    assert review.confirm_factor(), shell.messages.latest.text

    review._bt_table.selectRow(0)  # cond-a: its confirmed factor fills the form
    assert review._bt_alpha.text() == "0.08" and review._bt_reference.text() == "Lee 2005"
    assert review._bleedthrough.conditions[1].factor is None
    assert review._bleedthrough.conditions[1].estimate is None
    review._bt_table.selectRow(1)  # cond-b: no factor and no estimate
    assert review._bt_condition.currentData() == B
    assert review._bt_alpha.text() == "" and review._bt_reference.text() == ""
    assert review._bt_source.currentText() == ""
    assert not review._bt_confirm.isEnabled()

    review._bt_table.selectRow(0)
    other = tmp_path / "c.tether"
    _store(other, [A, B])
    _open(shell, other)  # another project: nothing of the last one stays in the form
    assert review._bt_alpha.text() == "" and review._bt_reference.text() == ""


def test_a_change_of_a_frozen_factor_is_off_and_writes_no_report(shell, qtbot, tmp_path) -> None:
    """#1878: the page refuses the change before its report, as ``tether correct`` does."""
    path = _gamma_project(tmp_path, [A] * 12)
    review = _open(shell, path)
    assert review.approve(), shell.messages.latest.text
    _wait(shell, qtbot)
    assert _state(path) == "CALIBRATION_APPROVED"
    reports = sorted((tmp_path / "g-reports").iterdir())

    review._bt_table.selectRow(0)  # the confirmed factor fills the form: no change
    assert review._bt_confirm.isEnabled()
    review._bt_alpha.setText("0.12")
    assert not review._bt_confirm.isEnabled()
    frozen = "frozen in the state “the factors are approved but not applied”; apply the approved"
    assert frozen in _in_words(review._bt_hint.text())
    assert not review.confirm_factor()
    assert frozen in _in_words(shell.messages.latest.text)
    assert sorted((tmp_path / "g-reports").iterdir()) == reports


@pytest.fixture
def no_space(monkeypatch):
    """Return a context in which each event of the correction states fails: the disk is full."""
    from contextlib import contextmanager

    from tether.project import correction_states as cs

    def fail(*_args, **_kwargs):
        raise OSError("no space left on device")

    @contextmanager
    def failing():
        with monkeypatch.context() as patch:
            patch.setattr(cs, "send_event", fail)
            yield

    return failing


def test_a_confirmation_that_stores_nothing_writes_no_report_and_says_so(shell, tmp_path) -> None:
    """#2187: the values that are confirmed already write no file, as in ``tether correct``."""
    path = _gamma_project(tmp_path, [A] * 12)
    review = _open(shell, path)
    review._bt_table.selectRow(0)  # the confirmed factor fills the form
    stored = path.read_bytes()
    for _ in range(2):
        assert review.confirm_factor(), shell.messages.latest.text
        text = shell.messages.latest.text
        assert text.startswith("Nothing stored: the bleedthrough factor of cond-a"), text
        assert "version 1" in text and "event" not in text
        assert text.endswith("Corrections: the γ evidence waits for your review"), text
    assert not (tmp_path / "g-reports").exists()
    assert path.read_bytes() == stored

    review._bt_alpha.setText("0.12")  # a change is stored, with its report
    assert review.confirm_factor(), shell.messages.latest.text
    assert shell.messages.latest.text.startswith("Confirmed the bleedthrough factor of cond-a")
    assert len(list((tmp_path / "g-reports").iterdir())) == 2


def test_a_repeated_confirmation_sends_the_event_that_failed(shell, tmp_path, no_space) -> None:
    """#2187: with nothing to store and no new report, the pending event is still sent."""
    from test_leakage_factors import _store
    from tether.project import correction_states as cs
    from tether.project.leakage_factors import SOURCE_LITERATURE, current_leakage_factors

    path = tmp_path / "b.tether"
    _store(path, [A, A])
    _locked(
        path,
        lambda p: cs.send_event(p, cs.CorrectionEvent.FINISH_INITIAL_CURATION, cs.Actor.person()),
    )
    review = _open(shell, path)
    review._bt_alpha.setText("0.08")
    review._bt_source.setCurrentText(SOURCE_LITERATURE)
    review._bt_reference.setText("Lee 2005")
    with no_space():
        assert not review.confirm_factor()
    assert current_leakage_factors(path)[A].confirmed
    assert _state(path) == "BLEEDTHROUGH_REQUIRED"
    kept = sorted((tmp_path / "b-reports").iterdir())

    assert review.confirm_factor(), shell.messages.latest.text
    assert _state(path) == "GAMMA_REVIEW"
    text = shell.messages.latest.text
    assert text.startswith("Nothing stored") and "pending event is sent now" in text, text
    assert text.endswith("Corrections: the γ evidence waits for your review"), text
    assert sorted((tmp_path / "b-reports").iterdir()) == kept


def test_a_confirmation_reads_the_project_again_before_it_decides(shell, tmp_path) -> None:
    """#2187: a factor stored after the page was read is a change, so the form's is stored."""
    from tether.project.leakage_factors import SOURCE_LITERATURE, current_leakage_factors
    from tether.services.correction_factors import set_bleedthrough_factor_held

    path = _gamma_project(tmp_path, [A] * 12)
    review = _open(shell, path)
    review._bt_table.selectRow(0)  # version 1 fills the form
    newer = {"alpha": 0.12, "source": SOURCE_LITERATURE, "reference": "Lee 2005"}
    given = tmp_path / "given.json"
    set_bleedthrough_factor_held(shell.curation_project, A, **newer, report=given)
    assert review._bleedthrough.conditions[0].factor.version == 1  # the page shows the old one
    assert review.confirm_factor(), shell.messages.latest.text
    factor = current_leakage_factors(path)[A]
    assert (factor.version, factor.confirmed) == (3, True)
    assert factor.alpha == pytest.approx(0.1)
    assert len(list((tmp_path / "g-reports").iterdir())) == 2


def test_a_project_that_cannot_be_read_is_not_confirmed(shell, tmp_path, monkeypatch) -> None:
    from tether.services import correction_evidence as ce

    review = _open(shell, _gamma_project(tmp_path, [A] * 12))
    review._bt_table.selectRow(0)

    def fail(*_args):
        raise OSError("the file is open for writing")

    monkeypatch.setattr(ce, "bleedthrough_evidence", fail)
    assert not review.confirm_factor()
    assert "the file is open for writing" in shell.messages.latest.text
    assert not (tmp_path / "g-reports").exists()


# --- the gamma page ----------------------------------------------------------------------------


def test_approve_waits_for_a_valid_estimate_and_says_what_is_missing(shell, tmp_path) -> None:
    review = _open(shell, _gamma_project(tmp_path, [A] * 12 + [B] * 3))
    assert review.current_page is review.gamma_page
    assert review._gm_table.rowCount() == 15
    assert not review._gm_approve.isEnabled()
    assert "cond-b" in review._gm_hint.text() and "γ" in review._gm_hint.text()
    assert "cond-b: withheld" in review._gm_estimate.text()
    assert not review.approve()


def test_a_contributor_shows_its_trace_and_an_exclusion_asks_for_a_reason(
    shell, qtbot, tmp_path
) -> None:
    from tether.project.gamma_contributors import read_gamma_contributors

    path = _gamma_project(tmp_path, [A] * 12)
    review = _open(shell, path)
    assert review._gm_approve.isEnabled()
    before = review._gm_estimate.text()

    review._gm_table.selectRow(0)
    pre, post = review._gm_windows
    assert pre.isVisible() and post.isVisible() and review._gm_step.isVisible()
    assert len(review._gm_donor.getData()[0]) > 0
    assert not review._gm_exclude.isEnabled()
    assert "needs a reason" in review._gm_decide_hint.text()
    assert not review._gm_include.isEnabled()

    review._gm_reason.setText("acceptor blinks before the step")
    assert review._gm_exclude.isEnabled()
    assert review.set_contributor(include=False), shell.messages.latest.text
    _wait(shell, qtbot)
    # The refresh keeps the row selected, so it keeps its trace.
    assert [r.row() for r in review._gm_table.selectionModel().selectedRows()] == [0]
    assert len(review._gm_donor.getData()[0]) > 0 and pre.isVisible()
    key = review._gm_table.item(0, 0).text()
    row = next(r for r in read_gamma_contributors(path) if _text(r["molecule_key"]) == key)
    assert not row["included"]
    assert review._gm_table.item(0, 7).text() == "no (person)"
    assert review._gm_estimate.text() != before and "1 excluded" in review._gm_estimate.text()

    review._gm_table.selectRow(0)
    assert review._gm_include.isEnabled() and not review._gm_exclude.isEnabled()
    assert review.set_contributor(include=True), shell.messages.latest.text
    _wait(shell, qtbot)
    assert review._gm_table.item(0, 7).text() == "yes"


def test_a_decision_on_a_shared_molecule_key_names_every_row_and_asks_first(
    shell, qtbot, tmp_path
) -> None:
    import h5py

    from test_correction_versions import _conditions
    from test_project_gamma import _gamma_store
    from tether.io.schema import TABLE
    from tether.project.gamma import compute_gamma
    from tether.project.gamma_contributors import (
        read_gamma_contributor_decisions,
        read_gamma_contributors,
    )

    path = tmp_path / "dup.tether"
    _gamma_store(path, n_mol=12, gamma_true=1.2, alpha=0.1)
    _conditions(path, [A] * 12)
    with h5py.File(path, "r+") as f:
        table = f["molecules"][TABLE][:]
        table["molecule_key"][5] = table["molecule_key"][2]  # a quantized-coordinate collision
        f["molecules"][TABLE][...] = table
    compute_gamma(path)
    _confirm(path, tmp_path, A)
    review = _open(shell, path)

    review._gm_table.selectRow(5)
    review._gm_reason.setText("acceptor blinks before the step")
    assert review._gm_exclude.isEnabled()
    assert "all 2 contributors" in review._gm_decide_hint.text()
    assert "rows 3, 6" in review._gm_decide_hint.text()

    asked: list[str] = []
    review._confirm = lambda title, text: asked.append(text) or False
    assert not review.set_contributor(include=False)
    assert asked and "rows 3, 6" in asked[0]
    assert len(read_gamma_contributor_decisions(path)) == 0

    review._confirm = lambda title, text: True
    assert review.set_contributor(include=False), shell.messages.latest.text
    _wait(shell, qtbot)
    rows = read_gamma_contributors(path)
    assert [bool(rows[i]["included"]) for i in (2, 5)] == [False, False]
    assert sum(not r["included"] for r in rows) == 2


def test_approve_freezes_the_factors_with_the_page_report(shell, qtbot, tmp_path) -> None:
    from tether.project import approvals
    from tether.project import correction_versions as cv

    path = _gamma_project(tmp_path, [A] * 12)
    review = _open(shell, path)
    assert review.approve(), shell.messages.latest.text
    _wait(shell, qtbot)
    assert _state(path) == "CALIBRATION_APPROVED"
    (version,) = cv.read_correction_versions(path)
    (report,) = sorted((tmp_path / "g-reports").glob("gamma-*.json"))
    (approval,) = [a for a in approvals.read_approvals(path) if a.step == "gamma.approve"]
    assert set(approval.report) == {report.name, report.with_suffix(".png").name}
    assert version.version == 1
    assert shell.messages.latest.text == (
        "Approved the correction factors as version 1; they are not applied yet"
    )
    assert not review._gm_approve.isEnabled()
    refused = (
        "the correction state is “the factors are approved but not applied”, and the factors are "
        "approved in the state “the γ evidence waits for your review”"
    )
    assert refused in _in_words(review._gm_hint.text())
    assert not review.approve()
    assert refused in _in_words(shell.messages.latest.text)


def test_a_change_of_frozen_gamma_evidence_is_refused_in_words(shell, qtbot, tmp_path) -> None:
    """#2374: the store refuses the exclusion, and the message names no state."""
    path = _gamma_project(tmp_path, [A] * 12)
    review = _open(shell, path)
    assert review.approve(), shell.messages.latest.text
    _wait(shell, qtbot)
    review._gm_table.selectRow(0)
    review._gm_reason.setText("noisy step")
    review.set_contributor(include=False)
    _wait(shell, qtbot)
    text = _in_words(shell.messages.latest.text)
    assert "failed: the γ contributor evidence is frozen in the state “the factors are " in text
    assert text.endswith("; apply the correction version first")
    assert _state(path) == "CALIBRATION_APPROVED"


# --- the blocked view --------------------------------------------------------------------------


def test_too_many_exclusions_block_the_project_and_the_view_gives_the_ways_out(
    shell, qtbot, tmp_path
) -> None:
    path = _gamma_project(tmp_path, [A] * 12)
    review = _open(shell, path)
    for row in range(3):  # twelve contributors and a minimum of ten: the third blocks
        review._gm_table.selectRow(row)
        review._gm_reason.setText("noisy step")
        assert review.set_contributor(include=False), shell.messages.latest.text
        _wait(shell, qtbot)
    assert _state(path) == "CALIBRATION_BLOCKED"
    shell.refresh_readiness()
    assert review.current_page is review.blocked_page
    text = review._bl_reason.text()
    assert " The corrections are blocked, so corrected analysis waits. " in text
    assert "CALIBRATION_BLOCKED" not in text and "insufficient" in text
    assert "(1) new evidence" in text and "(2) an override that is valid and has a source" in text
    assert review._bl_donor_only.isEnabled()
    assert not review._bl_override.isEnabled()  # no condition failed: nothing to override
    assert "no condition failed" in review._bl_hint.text()

    # New evidence: include a contributor again, and the project leaves the blocked state.
    review._gm_table.selectRow(0)
    assert review.set_contributor(include=True), shell.messages.latest.text
    _wait(shell, qtbot)
    assert _state(path) == "GAMMA_REVIEW"


def test_include_sends_the_pending_event_of_a_stored_inclusion(
    shell, qtbot, tmp_path, no_space
) -> None:
    """#2187: Include is on for an included contributor only while its event is pending."""
    path = _gamma_project(tmp_path, [A] * 12)
    review = _open(shell, path)
    for row in range(3):  # twelve contributors and a minimum of ten: the third blocks
        review._gm_table.selectRow(row)
        review._gm_reason.setText("noisy step")
        assert review.set_contributor(include=False), shell.messages.latest.text
        _wait(shell, qtbot)
    review._gm_table.selectRow(0)
    with no_space():
        assert review.set_contributor(include=True), shell.messages.latest.text
        _wait(shell, qtbot)
    assert _state(path) == "CALIBRATION_BLOCKED"
    assert review._gm_table.item(0, 7).text() == "yes"  # the inclusion is stored

    review._gm_table.selectRow(5)  # included from the start: no event waits for it
    assert not review._gm_include.isEnabled()
    assert "the contributor is included" in review._gm_include.toolTip()
    assert "an exclusion needs a reason" in review._gm_decide_hint.text()
    review._gm_table.selectRow(0)
    assert review._gm_include.isEnabled()
    assert "Include sends" in review._gm_decide_hint.text()

    assert review.set_contributor(include=True), shell.messages.latest.text
    _wait(shell, qtbot)
    assert _state(path) == "GAMMA_REVIEW"
    text = shell.messages.latest.text
    assert "pending event is sent now" in text
    assert text.endswith("Corrections: the γ evidence waits for your review"), text
    assert not review._gm_include.isEnabled()  # nothing waits any more
    assert "the contributor is included" in review._gm_include.toolTip()
    assert not review.set_contributor(include=True)


def test_include_is_off_with_the_reason_when_the_project_cannot_be_read(
    shell, tmp_path, monkeypatch
) -> None:
    from tether.services import correction_evidence as ce

    review = _open(shell, _gamma_project(tmp_path, [A] * 12))

    def fail(*_args):
        raise OSError("the file is open for writing")

    monkeypatch.setattr(ce, "pending_inclusion", fail)
    review._gm_table.selectRow(0)
    assert not review._gm_include.isEnabled()
    assert "the file is open for writing" in review._gm_include.toolTip()


def test_a_total_failure_offers_the_override_with_a_value_and_a_source(shell, qtbot, tmp_path):
    from test_shell_correction_failure import _store

    project = _store(tmp_path, passed=True)
    review = _open(shell, project.path)
    assert review._bl_override.isEnabled(), review._bl_hint.text()
    assert review._bl_reason.text().startswith("Corrections unavailable")
    review._bl_override.click()
    dialog = shell.manual_factor_dialog
    assert dialog is not None
    dialog.close()


# --- the reports -------------------------------------------------------------------------------


@pytest.mark.parametrize("kind", ["bleedthrough", "gamma", "blocked"])
def test_the_page_report_equals_the_report_of_the_qt_free_function(shell, tmp_path, kind) -> None:
    from tether.services.correction_evidence import write_report

    path = _gamma_project(tmp_path, [A] * 12 + [B] * 3)
    review = _open(shell, path)
    page = review.save_report(kind, tmp_path / "page" / f"{kind}.json")
    direct = write_report(path, kind, tmp_path / "direct" / f"{kind}.json")
    assert [p.name for p in page] == [p.name for p in direct]
    for mine, theirs in zip(page, direct, strict=True):
        assert mine.read_bytes() == theirs.read_bytes()
    assert "Saved the" in shell.messages.latest.text


def _bytes(folder: Path) -> dict[str, bytes]:
    return {p.name: p.read_bytes() for p in sorted(folder.iterdir())}


def test_save_report_never_replaces_the_evidence_of_an_approval(shell, qtbot, tmp_path) -> None:
    """#2207: the files that an approval recorded stay as they are; another file is replaced."""
    path = _gamma_project(tmp_path, [A] * 12)
    review = _open(shell, path)
    assert review.approve(), shell.messages.latest.text
    _wait(shell, qtbot)
    folder = tmp_path / "g-reports"
    (evidence,) = folder.glob("gamma-*.json")
    image = evidence.with_suffix(".png")
    kept = _bytes(folder)

    # The JSON is the evidence; then only the image beside a name with no suffix is.
    for target, named in ((evidence, evidence), (evidence.with_suffix(""), image)):
        assert review.save_report("bleedthrough", target) == []
        assert _bytes(folder) == kept
        assert shell.messages.latest.text == (
            f"The bleedthrough report was not saved: {named} is the evidence of a stored "
            "approval. Choose another file name."
        )

    other = tmp_path / "other.json"
    other.write_text("an older report", encoding="utf-8")
    other.with_suffix(".png").write_bytes(b"an older image")
    assert review.save_report("bleedthrough", other) == [other, other.with_suffix(".png")]
    assert json.loads(other.read_text(encoding="utf-8"))["report"] == "bleedthrough"
    assert other.with_suffix(".png").read_bytes().startswith(b"\x89PNG")
    assert "Saved the bleedthrough report" in shell.messages.latest.text


@pytest.mark.parametrize("error", [KeyError, OSError, ValueError])
def test_save_report_writes_nothing_when_the_approvals_cannot_be_read(
    shell, tmp_path, monkeypatch, error
) -> None:
    from tether.project import approvals

    review = _open(shell, _gamma_project(tmp_path, [A] * 12))
    target = tmp_path / "other.json"
    target.write_text("an older report", encoding="utf-8")

    def refuse(_path):
        raise error("the store refused")

    monkeypatch.setattr(approvals, "read_approvals", refuse)
    assert review.save_report("gamma", target) == []
    assert target.read_text(encoding="utf-8") == "an older report"
    assert not target.with_suffix(".png").exists()
    text = shell.messages.latest.text
    assert f"cannot check {target} against the approvals" in text and "the store refused" in text


# --- the reads that the window starts by itself (#2340) ----------------------------------------


@pytest.fixture
def quick_timers(shell):
    """The two timers that read the project end after 10 ms, not after a pause of up to 1 s."""
    for timer in (shell._readiness_refresh_timer, shell._analysis_refresh_timer):
        timer.setInterval(10)
    return shell


@pytest.fixture
def project_reads(shell, monkeypatch):
    """Count the opens of a project file on the main thread while a task of the window runs."""
    import threading

    import h5py

    reads: list[str] = []
    real = h5py.File.__init__

    def opened(self, name, *args, **kwargs):
        main = threading.current_thread() is threading.main_thread()
        if main and shell.is_idealizing and str(name).endswith(".tether"):
            reads.append(str(name))
        real(self, name, *args, **kwargs)

    monkeypatch.setattr(h5py.File, "__init__", opened)
    return reads


@pytest.fixture
def running_task(shell, qtbot):
    """Return a context in which a background task runs; it ends when the context ends."""
    import threading
    from contextlib import contextmanager

    @contextmanager
    def running():
        end = threading.Event()
        started = shell._tasks.start(end.wait, 20, label="A write", on_finished=lambda _: None)
        assert started is not None
        try:
            yield
        finally:
            end.set()
        _wait(shell, qtbot)

    return running


def test_an_exclusion_that_blocks_the_project_is_stored_when_the_readiness_timer_ends(
    quick_timers, qtbot, tmp_path, monkeypatch
) -> None:
    """#2340: HDF5 refuses the event of the exclusion while the window reads the project."""
    import threading
    from concurrent.futures import wait

    import h5py

    from tether.project import correction_states as cs
    from tether.services import status

    shell = quick_timers
    path = _gamma_project(tmp_path, [A] * 12)
    with h5py.File(path, "r+") as f:  # with a map and no undecided molecule, γ is the next step
        f["calibration"].create_group("map-1")
        movies = f["movies"]["table"][:]
        movies["calibration_id"] = "map-1"
        f["movies"]["table"][...] = movies
    review = _open(shell, path)
    for trace in shell._traces:
        shell.curation_project.accept(trace.molecule_key)
    for row in range(2):
        review._gm_table.selectRow(row)
        review._gm_reason.setText("noisy step")
        assert review.set_contributor(include=False), shell.messages.latest.text
        _wait(shell, qtbot)
    qtbot.waitUntil(lambda: not shell._readiness_refresh_timer.isActive(), timeout=5_000)
    assert "review the γ contributors" in shell.next_step_text

    writing, go_on = threading.Event(), threading.Event()
    real_append, real_status = cs._append, status.project_status

    def append(*args, **kwargs):
        writing.set()
        assert go_on.wait(20)
        return real_append(*args, **kwargs)

    def read(project):
        future = shell._tasks.future
        if future is not None:  # the file is open to read until the write has ended
            with h5py.File(project, "r"):
                go_on.set()
                wait([future], timeout=20)
        return real_status(project)

    monkeypatch.setattr(cs, "_append", append)
    monkeypatch.setattr(status, "project_status", read)
    review._gm_table.selectRow(2)  # twelve contributors and a minimum of ten: the third blocks
    review._gm_reason.setText("noisy step")
    try:
        assert review.set_contributor(include=False), shell.messages.latest.text
        assert writing.wait(20)
        with qtbot.waitSignal(shell._readiness_refresh_timer.timeout, timeout=5_000):
            shell._queue_readiness_refresh()
    finally:
        go_on.set()
    _wait(shell, qtbot)
    assert "failed" not in shell.messages.latest.text, shell.messages.latest.text
    assert _state(path) == "CALIBRATION_BLOCKED"
    qtbot.waitUntil(lambda: "add γ evidence" in shell.next_step_text, timeout=5_000)


def test_the_timers_read_the_project_only_after_a_running_task(
    quick_timers, qtbot, tmp_path, project_reads, running_task, monkeypatch
) -> None:
    """#2340: the readiness, the row states and the Analyze plot follow once the task ends."""
    shell = quick_timers
    _open(shell, _gamma_project(tmp_path, [A] * 12))
    done: list[str] = []
    for owner, name in ((shell, "refresh_readiness"), (shell.analysis_section, "refresh")):
        real = getattr(owner, name)
        monkeypatch.setattr(
            owner, name, lambda *a, real=real, name=name, **k: done.append(name) or real(*a, **k)
        )
    with running_task():
        shell._queue_states_refresh()
        shell._queue_analysis_refresh()
        for timer in (shell._readiness_refresh_timer, shell._analysis_refresh_timer):
            for _ in range(2):  # it starts again each time it ends
                qtbot.waitSignal(timer.timeout, timeout=5_000).wait()
        assert done == [] and project_reads == []
        assert shell._states_refresh_due
    qtbot.waitUntil(lambda: len(done) == 2, timeout=5_000)
    assert sorted(done) == ["refresh", "refresh_readiness"]
    assert not shell._states_refresh_due and project_reads == []
    assert not shell._readiness_refresh_timer.isActive()


def test_the_first_sort_of_the_ranker_waits_for_a_running_task(
    quick_timers, qtbot, tmp_path, project_reads, running_task, monkeypatch
) -> None:
    """#2340: the sort selects the molecule again, which reads its stored path."""
    from test_services_ranking import ranked_store
    from tether.services import ranking

    shell = quick_timers
    project, keys = ranked_store(tmp_path, movies=1)
    last_first = {row: len(keys) - row for row in range(len(keys))}
    fit = ranking.PresortFit(
        rank_by_row=last_first, score_by_row=dict.fromkeys(last_first, 0.5), n_train=6, n_good=3
    )
    monkeypatch.setattr(ranking, "fit_presort", lambda _read: fit)  # the real fit takes seconds
    assert shell.load_project(project.path) is not None
    in_file_order = shell.list_store_rows
    with running_task():
        qtbot.waitUntil(lambda: not shell.ranker_busy, timeout=20_000)
        assert shell.list_store_rows == in_file_order and project_reads == []
    qtbot.waitUntil(lambda: shell.list_store_rows != in_file_order, timeout=5_000)
    assert project_reads == []


def test_the_text_of_a_seeded_model_reads_nothing_while_a_task_runs(
    shell, tmp_path, project_reads, running_task, monkeypatch
) -> None:
    """#2340: a retrain that ends during a write shows the model with the rows last read."""
    from types import SimpleNamespace

    from tether.services import ranking_seed

    _open(shell, _gamma_project(tmp_path, [A] * 12))
    condition = shell._condition_of_row(0)
    # A seed takes a fit of the ranker, so the model here is a stand-in with a seed.
    model = SimpleNamespace(seed=object(), source_projects=())
    shell._model_sessions[condition] = SimpleNamespace(
        model=model,
        condition_id=condition,
        unavailable=None,
        summary=lambda: "",
        close=lambda: None,
        release_pending=False,
    )
    counted: list[frozenset[int]] = []
    waiting = {3}
    real = ranking_seed.condition_counts

    def counts(states, conditions, of, pending):
        counted.append(pending)
        return real(states, conditions, of, pending)

    monkeypatch.setattr(ranking_seed, "condition_counts", counts)
    monkeypatch.setattr(ranking_seed, "pending_rows", lambda _path: frozenset(waiting))
    monkeypatch.setattr(ranking_seed, "seed_summary", lambda *_: "the seed")
    shell._show_condition_model(0)
    waiting.add(5)  # a read during the task would find it
    with running_task():
        shell._show_condition_model(0)
    shell._show_condition_model(0)
    assert counted == [{3}, {3}, {3, 5}] and project_reads == []
    assert "the seed" in shell.ranker_panel.condition_model_text


def _locate_during_a_task(shell, qtbot, tmp_path, monkeypatch, running_task) -> Path:
    """Open a project whose movie moved, and locate the movie while a task runs."""
    import numpy as np
    import tifffile

    from _movie_locate_store import project_with_movies
    from tether.gui import shell as shell_module

    monkeypatch.setattr(shell_module, "_movie_panel_unavailable", lambda: "no OpenGL here")
    movie = tmp_path / "movie_1.tif"
    tifffile.imwrite(
        movie, np.arange(1024, dtype=np.uint16).reshape(4, 16, 16), photometric="minisblack"
    )
    path = project_with_movies(tmp_path, [movie])
    moved = tmp_path / "moved" / movie.name
    moved.parent.mkdir()
    movie.rename(moved)
    assert shell.load_project(path) is not None
    assert len(shell.unavailable_movies()) == 1
    with running_task():
        assert shell.locate_movie("mov-1", moved)
        qtbot.waitUntil(lambda: not shell._movie_tasks.busy, timeout=10_000)
        assert "read again when the running task ends" in shell.status_message
        assert len(shell.unavailable_movies()) == 1
    return path


def test_a_located_movie_shows_once_a_running_task_has_ended(
    quick_timers, qtbot, tmp_path, monkeypatch, project_reads, running_task
) -> None:
    """#2340: the end of a locate reads the project's movies again."""
    pytest.importorskip("tifffile")
    shell = quick_timers
    _locate_during_a_task(shell, qtbot, tmp_path, monkeypatch, running_task)
    qtbot.waitUntil(lambda: not shell.unavailable_movies(), timeout=5_000)
    assert "1 movie(s) found" in shell.status_message and project_reads == []


@pytest.mark.parametrize("then", ["close the project", "open another"])
def test_a_read_that_waits_is_dropped_with_its_project(
    shell, qtbot, tmp_path, monkeypatch, running_task, then
) -> None:
    """#2340: the project changes before the timer ends, so the read never runs."""
    pytest.importorskip("tifffile")
    from _movie_locate_store import project_with_movies

    shell._readiness_refresh_timer.setInterval(600_000)
    first = _locate_during_a_task(shell, qtbot, tmp_path, monkeypatch, running_task)
    assert len(shell._held_reads) == 1
    if then == "close the project":
        assert shell.close_project()
    else:
        other = project_with_movies(
            tmp_path, [tmp_path / "moved" / "movie_1.tif"], name="other.tether"
        )
        assert other != first and shell.load_project(other) is not None
    assert shell._held_reads == []
    shell._run_queued_readiness_refresh()
    assert not any("movie(s) found" in m.text for m in shell.messages.history)


def test_a_read_that_fails_after_the_task_does_not_stop_the_others(
    quick_timers, qtbot, tmp_path, running_task, monkeypatch
) -> None:
    """#2340: the reads that waited run one after another, then the readiness and the states."""
    shell = quick_timers
    _open(shell, _gamma_project(tmp_path, [A] * 12))
    done: list[str] = []

    def fail():
        raise RuntimeError("the panel cannot be built")

    monkeypatch.setattr(shell, "refresh_readiness", lambda: done.append("readiness"))
    with running_task():
        shell._queue_states_refresh()
        assert not shell._read_when_free(fail)
        assert not shell._read_when_free(lambda: done.append("the next one"))
    qtbot.waitUntil(lambda: not shell._states_refresh_due, timeout=5_000)
    assert done == ["the next one", "readiness"]
    text = "The window could not follow the last change: the panel cannot be built"
    assert text in [m.text for m in shell.messages.history]
