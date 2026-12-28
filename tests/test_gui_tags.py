# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""The free-tag row, the tag filter of the molecule list and condition tags (#634, §7.6).

* [`TagPanel`][tether.gui.tags.TagPanel] shows tags as buttons, hands a click or an Enter to
  its callbacks, keeps the pipeline tags' buttons off and is off while nothing is shown.
* [`matches_filter`][tether.gui.molecule_list.matches_filter] and the list's filter box
  offer one "Tag: …" filter for each tag the rows carry.
* The Conditions dialog shows each condition's tags and adds and removes them, with an
  audit row, and says why a tag with a comma is refused.

All ``@pytest.mark.gui`` tests run headless; the shell is tested in
``tests/test_shell_tags.py``.
"""

from __future__ import annotations

import importlib.util

import h5py
import numpy as np
import pytest

from tether.services.curation import MoleculeState

_HAS_QT = all(importlib.util.find_spec(m) is not None for m in ("pyqtgraph", "PySide6"))
_needs_qt = pytest.mark.skipif(not _HAS_QT, reason="pyqtgraph/PySide6 not installed")


def _state(row: int, *tags: str) -> MoleculeState:
    return MoleculeState(
        row=row, molecule_key=f"k{row}", movie_id="m", curation="undecided", tags=tags
    )


# --- the filter rule (no Qt) -------------------------------------------------------


def test_the_tag_filter_matches_exactly_the_rows_that_carry_the_tag() -> None:
    from tether.gui.molecule_list import FILTER_ALL, TAG_FILTER_PREFIX, matches_filter

    rows = [_state(0, "revisit"), _state(1), _state(2, "a", "revisit"), None]
    key = f"{TAG_FILTER_PREFIX}revisit"
    assert [matches_filter(s, key) for s in rows] == [True, False, True, False]
    assert [matches_filter(s, f"{TAG_FILTER_PREFIX}revis") for s in rows] == [False] * 4
    assert all(matches_filter(s, FILTER_ALL) for s in rows)


# --- the row -----------------------------------------------------------------------


@pytest.fixture
def panel(qapp):
    from tether.gui.tags import TagPanel

    p = TagPanel()
    yield p
    p.widget.deleteLater()


@pytest.mark.gui
@_needs_qt
def test_the_row_hands_a_tag_to_add_and_a_click_to_remove(panel, qtbot) -> None:
    from pyqtgraph.Qt import QtCore

    added: list[str] = []
    removed: list[str] = []
    panel.connect_add(added.append)
    panel.connect_remove(removed.append)
    panel.show_tags(("revisit",))

    panel.add("  odd baseline ")
    assert added == ["odd baseline"]
    assert panel.field.text() == "  odd baseline "  # not shown yet: the owner refused it

    qtbot.mouseClick(panel.tag_button("revisit"), QtCore.Qt.MouseButton.LeftButton)
    assert removed == ["revisit"]
    assert panel.tag_button("revisit").focusPolicy() == QtCore.Qt.FocusPolicy.NoFocus


@pytest.mark.gui
@_needs_qt
def test_a_pipeline_tag_is_shown_with_its_button_off(panel) -> None:
    from tether.gui.tags import PIPELINE_TAG_TIP

    removed: list[str] = []
    panel.connect_remove(removed.append)
    panel.show_tags(("round-trip-unavailable", "revisit"))
    button = panel.tag_button("round-trip-unavailable")
    assert not button.isEnabled()
    assert button.toolTip() == PIPELINE_TAG_TIP
    assert button.text() == "round-trip-unavailable"
    assert panel.tag_button("revisit").text() == "revisit ×"
    panel.remove("round-trip-unavailable")
    assert removed == []


@pytest.mark.gui
@_needs_qt
def test_a_closed_conditions_window_leaves_no_qt_object_to_the_garbage_collector(
    qtbot, tmp_path
) -> None:
    """Python destroys only what it owns, and what is left in a cycle on any thread (#2489)."""
    import shiboken6
    from pyqtgraph.Qt import QtCore, QtWidgets

    from _gui_harness import build_project
    from tether.gui.conditions import ConditionValidationDialog

    window = QtWidgets.QMainWindow()
    qtbot.addWidget(window)
    project = build_project(tmp_path)
    before = {id(o) for o in shiboken6.getAllValidWrappers()}
    dialog = ConditionValidationDialog(project, parent=window)
    dialog.tags.set_completions(["revisit"])
    dialog.dialog.show()
    dialog.dialog.reject()  # closed: it stays a child of the window
    left = [
        type(o).__name__
        for o in shiboken6.getAllValidWrappers()
        if id(o) not in before and isinstance(o, QtCore.QObject) and shiboken6.ownedByPython(o)
    ]
    assert left == []


@pytest.mark.gui
@_needs_qt
def test_an_ampersand_in_a_tag_is_shown_and_the_click_removes_the_whole_tag(panel, qtbot) -> None:
    """Qt reads a lone ``&`` of a button's text as a shortcut mark and hides it (#1870)."""
    from pyqtgraph.Qt import QtCore, QtGui

    removed: list[str] = []
    panel.connect_remove(removed.append)
    panel.show_tags(("R&D",))
    button = panel.tag_button("R&D")
    assert button.text() == "R&&D ×"  # drawn as "R&D ×"
    assert QtGui.QKeySequence.mnemonic(button.text()).isEmpty()
    assert button.accessibleName() == "Tag R&D"

    qtbot.mouseClick(button, QtCore.Qt.MouseButton.LeftButton)
    assert removed == ["R&D"]


@pytest.mark.gui
@_needs_qt
def test_the_row_is_off_while_nothing_is_shown_or_the_project_is_read_only(panel) -> None:
    from tether.gui.tags import NO_TAGS_TEXT, NOTHING_SHOWN_TEXT

    added: list[str] = []
    panel.connect_add(added.append)
    assert panel.unavailable_reason() == NOTHING_SHOWN_TEXT
    assert not panel.field.isEnabled()
    panel.add("revisit")
    assert added == []

    panel.show_tags(())
    assert panel.field.isEnabled()
    assert panel._empty.text() == NO_TAGS_TEXT

    panel.set_editable(False, "Not available: the project is read-only: locked")
    assert not panel.field.isEnabled()
    assert panel.unavailable_reason() == "Not available: the project is read-only: locked"


@pytest.mark.gui
@_needs_qt
def test_the_completions_leave_out_the_pipeline_tags(panel) -> None:
    panel.set_completions(["alpha", "low-confidence-registration", "pilot"])
    assert panel.completions() == ["alpha", "pilot"]


@pytest.mark.gui
@_needs_qt
def test_the_list_offers_one_filter_for_each_tag(qapp) -> None:
    from tether.gui.molecule_list import TAG_FILTER_PREFIX, MoleculeListView

    view = MoleculeListView()
    try:
        view.populate(["a", "b", "c"], [_state(0, "revisit"), _state(1), _state(2, "Alpha")])
        tag_keys = [k for k in view.filter_keys() if k.startswith(TAG_FILTER_PREFIX)]
        assert tag_keys == [f"{TAG_FILTER_PREFIX}Alpha", f"{TAG_FILTER_PREFIX}revisit"]
        view.set_filter(f"{TAG_FILTER_PREFIX}revisit")
        assert [view.shown(r) for r in range(3)] == [True, False, False]

        view.update_rows([1], tags=("revisit",))
        assert [view.shown(r) for r in range(3)] == [True, True, False]
        view.update_rows([0, 1], tags=())
        assert f"{TAG_FILTER_PREFIX}revisit" not in view.filter_keys()
        assert view.filter_key == "all"
    finally:
        view.close()
        view.table.deleteLater()


# --- the Conditions dialog ------------------------------------------------------------


def _condition_project(tmp_path):
    from tether.io.filename import ConditionKey
    from tether.io.schema import MOLECULES_DTYPE, TABLE, create_project
    from tether.project import conditions as C
    from tether.project.core import Project

    key = ConditionKey(construct_variant="Tbox", dye="Cy3Cy5")
    path = create_project(tmp_path / "cond.tether")
    rows = np.zeros(1, dtype=MOLECULES_DTYPE)
    for field in MOLECULES_DTYPE.names:
        if MOLECULES_DTYPE[field].kind == "O":
            rows[field] = ""
    rows["molecule_id"] = "mol-0"
    rows["molecule_key"] = "k0"
    rows["condition_id"] = key.condition_id()
    with h5py.File(path, "r+") as f:
        table = f["molecules"][TABLE]
        table.resize((1,))
        table[:] = rows
    C.register_condition(path, key)
    return Project(path), key.condition_id()


@pytest.mark.gui
@_needs_qt
def test_the_conditions_dialog_adds_shows_and_removes_condition_tags(qtbot, tmp_path) -> None:
    from tether.gui.conditions import ConditionValidationDialog
    from tether.project import molecule_edits as M
    from tether.services.curation import condition_tags

    project, cid = _condition_project(tmp_path)
    guarded: list[bool] = []
    dlg = ConditionValidationDialog(
        project, writer_guard=lambda: guarded.append(True), labeler="ana"
    )
    qtbot.addWidget(dlg.dialog)
    assert dlg.tags.unavailable_reason() is not None  # nothing selected yet
    dlg.select_condition(cid)
    assert dlg.tags.tags == ()

    dlg.tags.add("pilot")
    assert condition_tags(project.path)[cid] == ("pilot",)
    assert dlg.tags.tags == ("pilot",)
    assert dlg.table.item(0, 3).text() == "pilot"
    assert dlg.selected_condition_id() == cid  # the refresh keeps the selection
    assert dlg.tag_note.text() == "Tag 'pilot' added; click it to remove it."
    assert guarded == [True]

    dlg.tags.add("a,b")
    assert dlg.tag_note.text().startswith("Tag refused: ")
    assert "comma" in dlg.tag_note.text()
    assert condition_tags(project.path)[cid] == ("pilot",)

    dlg.tags.remove("pilot")
    assert condition_tags(project.path)[cid] == ()
    audit = M.read_tag_audit(project.path)
    assert [M._to_str(v) for v in audit["event"]] == ["add_tag", "remove_tag"]
    assert {M._to_str(v) for v in audit["labeler"]} == {"ana"}


@pytest.mark.gui
@_needs_qt
def test_a_condition_with_no_row_cannot_be_tagged(qtbot, tmp_path) -> None:
    from tether.gui.conditions import ConditionValidationDialog
    from tether.io.schema import TABLE

    project, cid = _condition_project(tmp_path)
    with h5py.File(project.path, "r+") as f:
        f["conditions"][TABLE].resize((0,))  # the molecule's condition is dangling now
    dlg = ConditionValidationDialog(project)
    qtbot.addWidget(dlg.dialog)
    dlg.select_condition(cid)
    assert dlg.tags.unavailable_reason() is not None
    assert not dlg.tags.field.isEnabled()


# --- #1965: the tags next to their label, and a field wide enough for a long tag ----------


def _shown_whole(field, text: str) -> bool:
    """Whether ``field`` shows ``text`` whole, with no scroll and no elision.

    The width the field draws text in is the one ``QLineEdit`` paints with: its contents
    rectangle, less its text margins and the 2-pixel margin on each side. A text scrolls once
    its advance reaches that width (the cursor after it needs a pixel too), and a placeholder
    is elided once it is wider.
    """
    from pyqtgraph.Qt import QtWidgets

    option = QtWidgets.QStyleOptionFrame()
    field.initStyleOption(option)
    contents = field.style().subElementRect(
        QtWidgets.QStyle.SubElement.SE_LineEditContents, option, field
    )
    margins = field.textMargins()
    width = contents.width() - margins.left() - margins.right() - 4
    return field.fontMetrics().horizontalAdvance(text) < width


@pytest.fixture
def shown_shell(qapp, qtbot, tmp_path):
    """A shell at the size it gives a fresh window, in Curate, with the first molecule shown."""
    from _analysis_store import build_store_with_channels
    from tether.gui.shell import TetherShell

    rng = np.random.default_rng(1965)
    donor = rng.normal(600.0, 15.0, size=(2, 40))
    acceptor = rng.normal(400.0, 15.0, size=(2, 40))
    project, _keys = build_store_with_channels(tmp_path, donor, acceptor, name="tags.tether")
    shell = TetherShell(advance_after_curation=False)
    qtbot.addWidget(shell.window)
    assert shell.load_project(project.path) is not None
    shell.set_section("curate")
    shell.window.show()
    qtbot.waitExposed(shell.window)
    shell.molecule_list.setCurrentRow(0)
    yield shell
    shell.close()


@pytest.mark.gui
@_needs_qt
def test_at_the_default_layout_a_30_character_tag_is_shown_whole(shown_shell) -> None:
    from tether.gui.tags import TAG_FIELD_CHARS

    field = shown_shell.trace_dock.tags.field
    tag = "low-confidence-registration-v2"
    assert len(tag) == TAG_FIELD_CHARS == 30
    assert field.isEnabled()
    assert _shown_whole(field, tag)
    assert _shown_whole(field, field.placeholderText())


@pytest.mark.gui
@_needs_qt
def test_the_applied_tags_are_drawn_next_to_the_tags_label(shown_shell, qapp) -> None:
    from pyqtgraph.Qt import QtCore

    panel = shown_shell.trace_dock.tags
    panel.show_tags(("revisit", "odd baseline"))
    qapp.processEvents()
    row = panel.widget
    title = panel._title
    assert title.text() == "Tags:"
    spacing = row.layout().spacing()
    left = title.geometry().right() + 1
    for tag in panel.tags:
        button = panel.tag_button(tag)
        # Each tag keeps the width of its text, so its text is not centred in a wide button.
        assert button.width() == button.sizeHint().width()
        at = button.mapTo(row, QtCore.QPoint(0, 0)).x()
        assert at - left <= spacing + 1, (tag, at, left)
        left = at + button.width()
    # The stretch after the tags takes the rest of the row, before the field.
    assert panel.field.mapTo(row, QtCore.QPoint(0, 0)).x() > left + spacing
