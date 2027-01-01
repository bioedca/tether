# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""Each control can be reached with Tab and has a name, or is on a list that only shrinks (#1937).

The walk builds every section, dock and dialog of the window headless and looks at each
control: a button, a combo box, a text field, a number field, a slider, a table or list, a
plot, a row of tabs, a checkable group and a label with a link. It finds four gaps:

* ``focus``: Tab does not stop on the control;
* ``trap``: Tab stops on it and never leaves it, so nothing after it can be reached: Qt gives
  each table that behaviour unless ``setTabKeyNavigation(False)`` turns it off;
* ``name``: a screen reader has nothing to read, because the control has no accessible name,
  no text and no label whose buddy it is;
* ``tooltip``: the control shows an icon or a symbol only, and has no tooltip.

[`_GAPS`][] and [`_VIEWER_GAPS`][] list the gaps that exist. The test fails in both
directions, as the list of disabled controls does (#898): a new control with a gap fails until
it is fixed, and an entry that no longer applies fails until it is removed. The start page, the
window itself (its section bar and status bar) and the Browser dock have no entry, and a test
keeps it so.

The walk reads widget state, never pixels. It does not judge whether a name is a good one, or
whether an action inside a control, such as a click on a column header, has a key of its own.
A part that Qt makes inside another control, such as the clear button of a text field, belongs
to that control and is not listed. A hidden button that is still empty is looked at once
something fills it, so the walk shows the status bar's own such button. The controls inside the
movie viewer are napari's own, so they have a list of their own, checked where the platform can
build a viewer.
"""

from __future__ import annotations

import ast
import importlib.util
import re
from collections import Counter
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from _gui_harness import needs_gl

_HAS_QT = all(importlib.util.find_spec(m) is not None for m in ("pyqtgraph", "PySide6"))
needs_qt = pytest.mark.skipif(not _HAS_QT, reason="pyqtgraph/PySide6 not installed")

_GUI = Path(__file__).resolve().parents[1] / "src" / "tether" / "gui"

_START = "start page"
_WINDOW = "window"
_BROWSER = "dock curate-browser"
_MOVIE = "dock curate-movie"

#: The places #1937 fixed: they never have an entry.
_CLEAR = (_START, _WINDOW, _BROWSER)

#: The ratchet: ``(place, gap, control)`` and how many such controls the place has. A control
#: is its object name, else its text, else its class. Only ever remove an entry or lower a
#: count; the issue that works on the page does so.
_GAPS: dict[tuple[str, str, str], int] = {
    ("dialog CheatSheetOverlay", "name", "QTableWidget"): 1,
    ("dialog ConditionValidationDialog", "name", "QTableWidget"): 1,
    ("dialog DeepLasiWizardDialog", "name", "QComboBox"): 6,
    ("dialog DeepLasiWizardDialog", "name", "QLineEdit"): 6,
    ("dialog DeepLasiWizardDialog", "name", "QTableWidget"): 2,
    ("dialog DeepLasiWizardDialog", "trap", "QTableWidget"): 2,
    ("dialog GenerationReconcilePage", "name", "QTreeWidget"): 1,
    ("dialog IdealizeProjectDialog", "focus", "idealize-project-install-guide"): 1,
    ("dialog IdealizeProjectDialog", "name", "QSpinBox"): 1,
    ("dialog KeymapEditor", "name", "QTableWidget"): 1,
    ("dialog OverflowCategoryPicker", "name", "QListWidget"): 1,
    ("dialog ReconcileDialog", "name", "QCheckBox"): 2,
    ("dialog ReconcileDialog", "name", "QTableWidget"): 1,
    ("dialog ReconcileDialog", "tooltip", "QCheckBox"): 2,
    ("dialog ReconcileDialog", "trap", "QTableWidget"): 1,
    ("dock curate-factor-review", "name", "QTableWidget"): 2,
    ("dock curate-factor-review", "name", "factor-review-gamma-trace"): 1,
    ("dock curate-overlap", "name", "GraphicsLayoutWidget"): 1,
    ("dock curate-ranker", "focus", "QTableWidget"): 1,
    ("dock curate-similar-traces", "focus", "Assign to selected…"): 1,
    ("dock curate-similar-traces", "focus", "Back to the list"): 1,
    ("dock curate-similar-traces", "focus", "Close"): 1,
    ("dock curate-similar-traces", "focus", "Compute now"): 1,
    ("dock curate-similar-traces", "focus", "QComboBox"): 2,
    ("dock curate-similar-traces", "focus", "QTableWidget"): 1,
    ("dock prepare-import", "focus", "Open the guide Import movies"): 1,
    ("dock prepare-import", "name", "PlotWidget"): 1,
    ("page analyze", "name", "QComboBox"): 1,
    ("page analyze", "name", "QSpinBox"): 3,
    ("page analyze", "name", "analysis-layers"): 1,
    ("page curate", "focus", "dim ×"): 1,
    ("page curate", "focus", "trace-calibration-band"): 1,
    ("page curate", "focus", "trace-corrected-e"): 1,
    ("page curate", "focus", "trace-intensity-mode"): 1,
    ("page curate", "focus", "trace-keep-zoom"): 1,
    ("page curate", "focus", "trace-reset-view"): 1,
    ("page curate", "focus", "trace-view-options"): 1,
    ("page curate", "name", "GraphicsLayoutWidget"): 1,
    ("page prepare", "trap", "QTableWidget"): 1,
}

#: The same list for the movie viewer, whose controls are napari's own.
_VIEWER_GAPS: dict[tuple[str, str, str], int] = {
    ("dock curate-movie", "focus", "QLabeledDoubleSlider"): 8,
    ("dock curate-movie", "focus", "QLabeledSlider"): 4,
    ("dock curate-movie", "focus", "SliderLabel"): 13,
    ("dock curate-movie", "focus", "continuous"): 1,
    ("dock curate-movie", "focus", "once"): 1,
    ("dock curate-movie", "name", "QColorLineEdit"): 8,
    ("dock curate-movie", "name", "QComboBox"): 3,
    ("dock curate-movie", "name", "QDoubleSlider"): 9,
    ("dock curate-movie", "name", "QLabeledDoubleSlider"): 8,
    ("dock curate-movie", "name", "QSlider"): 4,
    ("dock curate-movie", "name", "QTitleBarFloatButton"): 3,
    ("dock curate-movie", "name", "QTitleBarHideButton"): 3,
    ("dock curate-movie", "name", "QtLayerList"): 1,
    ("dock curate-movie", "name", "QtModePushButton"): 4,
    ("dock curate-movie", "name", "QtModeRadioButton"): 18,
    ("dock curate-movie", "name", "QtPlayButton"): 5,
    ("dock curate-movie", "name", "QtViewerPushButton"): 9,
    ("dock curate-movie", "name", "SliderLabel"): 13,
    ("dock curate-movie", "name", "axis_label"): 5,
    ("dock curate-movie", "name", "colormapComboBox"): 1,
    ("dock curate-movie", "name", "slice_label"): 5,
}


# --- the walk --------------------------------------------------------------------------------


def _link_label(widget: Any) -> bool:
    from pyqtgraph.Qt import QtCore, QtWidgets

    mouse = QtCore.Qt.TextInteractionFlag.LinksAccessibleByMouse
    return (
        isinstance(widget, QtWidgets.QLabel)
        and bool(widget.textInteractionFlags() & mouse)
        and "<a " in widget.text()
    )


def _filled(button: Any) -> bool:
    return bool(button.text() or button.accessibleName()) or not button.icon().isNull()


def _is_control(widget: Any) -> bool:
    """Whether ``widget`` is a control of its own, and not a part Qt makes inside another."""
    from pyqtgraph.Qt import QtWidgets as W  # noqa: N812 - short in the lists below

    kinds = (
        W.QAbstractButton,
        W.QComboBox,
        W.QLineEdit,
        W.QTextEdit,
        W.QPlainTextEdit,
        W.QAbstractSpinBox,
        W.QAbstractSlider,
        W.QAbstractItemView,
        W.QGraphicsView,
        W.QTabBar,
    )
    if isinstance(widget, W.QGroupBox):
        return widget.isCheckable()
    if not isinstance(widget, kinds):
        return _link_label(widget)
    if isinstance(widget, W.QScrollBar | W.QHeaderView) or widget.objectName().startswith("qt_"):
        return False
    if isinstance(widget, W.QAbstractButton) and widget.isHidden() and not _filled(widget):
        return False
    if isinstance(widget, W.QTabBar) and not widget.count():
        return False  # Qt keeps the bar of a dock group that is gone.
    whole = (W.QComboBox, W.QLineEdit, W.QAbstractSpinBox, W.QTabBar)
    parent = widget.parentWidget()
    while parent is not None and not isinstance(parent, W.QDialog | W.QMainWindow):
        if isinstance(parent, whole):
            return False
        # A widget put in a cell is a control; the corner button of a table is not.
        if isinstance(parent, W.QAbstractItemView) and widget.parentWidget() is parent:
            return False
        parent = parent.parentWidget()
    return True


def _text(widget: Any) -> str:
    """The text the control shows, without its mnemonic."""
    from pyqtgraph.Qt import QtWidgets

    if isinstance(widget, QtWidgets.QTabBar):
        # Focus is on a tab, and a screen reader reads the text of that tab.
        tabs = [widget.tabText(i) for i in range(widget.count())]
        return ", ".join(tabs) if all(tab.strip() for tab in tabs) else ""
    if isinstance(widget, QtWidgets.QAbstractButton):
        return widget.text().replace("&&", "\0").replace("&", "").replace("\0", "&")
    if isinstance(widget, QtWidgets.QLabel):
        return re.sub(r"<[^>]*>", "", widget.text())
    return widget.title() if isinstance(widget, QtWidgets.QGroupBox) else ""


def _symbol_only(widget: Any) -> bool:
    """Whether a button shows no word: an icon, or a symbol such as ``×``."""
    from pyqtgraph.Qt import QtCore, QtWidgets

    if not isinstance(widget, QtWidgets.QAbstractButton):
        return False
    icon_only = QtCore.Qt.ToolButtonStyle.ToolButtonIconOnly
    if (
        isinstance(widget, QtWidgets.QToolButton)
        and widget.toolButtonStyle() == icon_only
        and not widget.icon().isNull()
    ):
        return True
    return not any(c.isalnum() for c in _text(widget))


def _keeps_tab(widget: Any) -> bool:
    """Whether Tab moves inside the control, or types in it, and never leaves it."""
    from pyqtgraph.Qt import QtWidgets

    if isinstance(widget, QtWidgets.QAbstractItemView):
        return widget.tabKeyNavigation()
    if isinstance(widget, QtWidgets.QTextEdit | QtWidgets.QPlainTextEdit):
        return not widget.isReadOnly() and not widget.tabChangesFocus()
    return False


def _gaps(widget: Any, labels: dict[Any, str]) -> list[str]:
    from pyqtgraph.Qt import QtCore

    found = []
    if not widget.focusPolicy() & QtCore.Qt.FocusPolicy.TabFocus:
        found.append("focus")
    elif _keeps_tab(widget):
        found.append("trap")
    name = widget.accessibleName() or labels.get(widget, "")
    # A symbol is no name: a screen reader reads "×" as "times", or not at all.
    if not (name.strip() or (_text(widget).strip() and not _symbol_only(widget))):
        found.append("name")
    if _symbol_only(widget) and not widget.toolTip().strip():
        found.append("tooltip")
    return found


def _walk(root: Any, place_of: Any) -> Counter:
    """Count the gaps of every control under ``root``; ``place_of(control)`` may give ``None``."""
    from pyqtgraph.Qt import QtWidgets

    labels = {
        label.buddy(): _text(label)
        for label in root.findChildren(QtWidgets.QLabel)
        if label.buddy() is not None
    }
    found: Counter = Counter()
    for widget in root.findChildren(QtWidgets.QWidget):
        if not _is_control(widget):
            continue
        place = place_of(widget)
        if place is None:
            continue
        control = widget.objectName() or _text(widget).strip() or type(widget).__name__
        for gap in _gaps(widget, labels):
            found[place, gap, control] += 1
    return found


def _place_of(shell: Any) -> Any:
    """Name the part of the window a control is in; a dialog is walked on its own."""
    from pyqtgraph.Qt import QtWidgets

    places = {shell.start_page.widget: _START}
    for section in shell.sections.visible_ids:
        places[shell.section_page(section)] = f"page {section}"

    def place(widget: Any) -> str | None:
        while widget is not None and widget is not shell.window:
            if widget in places:
                return places[widget]
            if isinstance(widget, QtWidgets.QDialog):
                return None
            # A dock inside the movie dock is napari's: the outer dock is the place.
            if isinstance(widget, QtWidgets.QDockWidget) and widget.parent() is shell.window:
                return f"dock {widget.objectName()}"
            widget = widget.parentWidget()
        return _WINDOW

    return place


def _walk_window(shell: Any) -> Counter:
    return _walk(shell.window, _place_of(shell))


def _check(found: Counter, listed: dict[tuple[str, str, str], int]) -> None:
    new = {entry: n for entry, n in found.items() if n > listed.get(entry, 0)}
    gone = {entry: found[entry] for entry, n in listed.items() if found[entry] < n}
    assert not new, (
        "these controls have a gap; let Tab stop on each and leave it, give each an accessible "
        f"name, and give an icon-only one a tooltip: {sorted(new.items())}"
    )
    assert not gone, f"the list got shorter; lower or remove these entries: {sorted(gone.items())}"


# --- the sections and the docks --------------------------------------------------------------


def _busy_window(shell: Any) -> None:
    """Show every control of the status bar: a held warning with its action, and a task."""
    from tether.gui.messages import Level

    shell.messages.post("A warning", Level.WARNING, action=("Fix it…", lambda: None))
    shell.messages.post("A later line")
    for indicator in (shell.busy_indicator, shell.movie_indicator, shell._rank_indicator):
        indicator.start("A task")
        indicator.offer_cancel(lambda: None)
    assert not shell.messages.show_button.isHidden()


@pytest.fixture
def window_gaps(section_shell, tmp_path) -> Counter:
    """The gaps of the window with no project, and with one open; the larger count of each."""
    from tether.gui.help_links import DOCK_TOPICS

    bare = section_shell(project=False)
    bare.start_page.set_recent_projects([tmp_path / "missing.tether"])
    found = _walk_window(bare)

    shell = section_shell(movie=False)
    shell.set_section("curate")
    shell.molecule_list.setCurrentRow(0)
    assert shell.add_tag("dim")
    shell._ensure_ranker_dock()
    shell._ensure_similar_dock()
    _busy_window(shell)
    # Every dock has a guide (tests/test_gui_help_links.py), so that table names them all.
    docks = [dock for s in shell.sections.visible_ids for dock in shell.section_docks(s)]
    walked = {dock.objectName() for dock in (*docks, shell.messages_dock)}
    assert walked == set(DOCK_TOPICS) - {"curate-movie"}
    return found | _walk_window(shell)


@pytest.mark.gui
@needs_qt
def test_the_ratchet_of_the_sections_and_the_docks(window_gaps) -> None:
    _check(window_gaps, {k: n for k, n in _GAPS.items() if not k[0].startswith("dialog ")})


def test_the_fixed_places_have_no_entry() -> None:
    assert [k for k in _GAPS if k[0] in _CLEAR] == []
    assert all(n > 0 for n in (*_GAPS.values(), *_VIEWER_GAPS.values()))
    assert {k[0] for k in _VIEWER_GAPS} <= {_MOVIE}


@pytest.mark.gui
@needs_qt
def test_a_new_control_with_a_gap_fails_the_ratchet(section_shell) -> None:
    from pyqtgraph.Qt import QtCore, QtWidgets

    shell = section_shell(project=False)
    before = _walk_window(shell)
    page = shell.section_page("analyze")
    field = QtWidgets.QLineEdit(page)
    field.setObjectName("new-field")
    button = QtWidgets.QPushButton("Fit", page)
    button.setFocusPolicy(QtCore.Qt.FocusPolicy.ClickFocus)
    close = QtWidgets.QToolButton(page)
    close.setText("×")
    close.setAccessibleName("Close the panel")
    table = QtWidgets.QTableWidget(1, 1, page)
    table.setAccessibleName("New table")
    added = _walk_window(shell) - before
    assert added == Counter(
        {
            ("page analyze", "name", "new-field"): 1,
            ("page analyze", "focus", "Fit"): 1,
            ("page analyze", "tooltip", "×"): 1,
            ("page analyze", "trap", "QTableWidget"): 1,
        }
    )
    with pytest.raises(AssertionError, match="new-field"):
        _check(before + added, dict(before))

    # The buddy of a label takes the label as its name, and each fix clears its gap.
    label = QtWidgets.QLabel("&Field", page)
    label.setBuddy(field)
    button.setFocusPolicy(QtCore.Qt.FocusPolicy.TabFocus)
    close.setToolTip("Close the panel")
    table.setTabKeyNavigation(False)
    assert _walk_window(shell) == before
    with pytest.raises(AssertionError, match="got shorter"):
        _check(before, dict(before + added))


@pytest.mark.gui
@needs_qt
@needs_gl
def test_the_ratchet_of_the_movie_viewer(section_shell) -> None:
    shell = section_shell("curate")
    assert shell.movie_dock is not None
    found = _walk_window(shell)
    _check(Counter({k: n for k, n in found.items() if k[0] == _MOVIE}), _VIEWER_GAPS)


# --- the keyboard in the window, and the marks of a molecule ----------------------------------


@pytest.mark.gui
@needs_qt
def test_tab_goes_along_the_section_bar(section_shell, qtbot) -> None:
    from pyqtgraph.Qt import QtCore, QtWidgets

    from test_shell_basics import _activate

    shell = section_shell(movie=False)
    shell.set_section("curate")
    _activate(shell, qtbot)
    bar = [shell.section_bar.widgetForAction(a) for a in shell.section_actions.values()]
    bar.append(shell.section_bar.widgetForAction(shell.next_step_action))
    # A window that takes the focus does not give it to the bar, where Space opens a section.
    assert QtWidgets.QApplication.focusWidget() not in bar
    bar[0].setFocus()
    for button in bar[1:]:
        qtbot.keyClick(QtWidgets.QApplication.focusWidget(), QtCore.Qt.Key.Key_Tab)
        assert QtWidgets.QApplication.focusWidget() is button


@pytest.mark.gui
@needs_qt
@pytest.mark.parametrize("key", ["Key_Space", "Key_Return", "Key_Enter"])
def test_a_focused_section_button_opens_its_section_and_does_not_curate(
    section_shell, qtbot, key
) -> None:
    from pyqtgraph.Qt import QtCore, QtWidgets

    from test_shell_basics import _activate

    shell = section_shell(movie=False)
    shell.set_section("curate")
    _activate(shell, qtbot)
    shell.molecule_list.setCurrentRow(0)
    history = len(shell.controller.history)
    button = shell.section_bar.widgetForAction(shell.section_actions["analyze"])
    button.setFocus()
    assert QtWidgets.QApplication.focusWidget() is button
    qtbot.keyClick(button, getattr(QtCore.Qt.Key, key))
    assert shell.section == "analyze"
    assert len(shell.controller.history) == history

    # A click takes no focus, so the curation keys go on acting after it.
    assert not button.focusPolicy() & QtCore.Qt.FocusPolicy.ClickFocus


def test_each_molecule_state_has_words_and_a_shape_besides_its_colour() -> None:
    """``tests/test_gui_molecule_list.py`` checks that the drawn marks differ without colour."""
    from tether.gui.molecule_list import STATE_SHAPES, STATE_TEXT, STATE_TOKENS
    from tether.services.curation import CURATION_STATES

    for table in (STATE_TEXT, STATE_SHAPES):
        assert set(table) == set(STATE_TOKENS) == set(CURATION_STATES)
        assert all(value.strip() for value in table.values())
        assert len(set(table.values())) == len(CURATION_STATES)


# --- the dialogs -----------------------------------------------------------------------------


def _made_dialogs() -> set[str]:
    """The class that makes each ``QDialog`` of ``tether.gui``, read from its source."""
    found: set[str] = set()
    for path in sorted(_GUI.glob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if not isinstance(node, ast.ClassDef):
                continue
            if any(ast.unparse(base) == "QtWidgets.QDialog" for base in node.bases) or any(
                isinstance(call, ast.Call) and ast.unparse(call.func) == "QtWidgets.QDialog"
                for call in ast.walk(node)
            ):
                found.add(node.name.lstrip("_"))
        made = [n for n in ast.walk(tree) if isinstance(n, ast.Call)]
        dialogs = [n for n in made if ast.unparse(n.func) == "QtWidgets.QDialog"]
        in_classes = {
            id(call) for c in ast.walk(tree) if isinstance(c, ast.ClassDef) for call in ast.walk(c)
        }
        assert all(id(n) in in_classes for n in dialogs), f"{path.name}: a dialog outside a class"
    return found


def _unused(*_args: object) -> Any:
    raise AssertionError("the walk presses nothing")


def _seed_dialog(parent: Any) -> Any:
    from tether.gui.seed_dialog import SeedDialog
    from tether.services.ranking_seed import SeedAdvisory

    model = SimpleNamespace(n_train=4, n_good=2, condition_id="A")
    source = SimpleNamespace(path=Path("a.model"), model=model, condition_id="A")
    return SeedDialog(source, SeedAdvisory("A", "B", None, "too few values"), parent=parent)


def _summary_dialog(parent: Any) -> Any:
    from tether.gui.corrections import CorrectionSummaryDialog
    from tether.project.correct import CorrectionSummary
    from tether.services.corrections import CorrectionPassResult

    summary = CorrectionSummary(2, 0, 0, 2, True, False, "test")
    return CorrectionSummaryDialog(CorrectionPassResult(summary, "GAMMA_REVIEW"), parent=parent)


def _manual_factor_dialog(parent: Any) -> Any:
    from tether.gui.corrections import ManualFactorDialog

    return ManualFactorDialog(("A", "B"), _unused, failed=("A",), parent=parent)


def _category_editor(parent: Any) -> Any:
    from tether.gui.category_editor import CategoryEditor

    return CategoryEditor(
        "A",
        ["dynamic", "static"],
        usage=lambda _name: 1,
        add=_unused,
        rename=_unused,
        remove=_unused,
        move=_unused,
        start=_unused,
        sources=lambda: (),
        parent=parent,
    )


def _reconcile_dialog(parent: Any) -> Any:
    from test_reconcile import _applicable_class, _report, _trace, _window
    from tether.gui.reconcile import ReconcileDialog

    trace = _trace(0, "k0", window=_window(), cls=_applicable_class())
    return ReconcileDialog(_report([trace], has_model=True), parent=parent)


def _merge_dialog(parent: Any) -> Any:
    from test_gui_split_curation import _CONFLICT, _preview
    from tether.gui.split_curation import MergePreviewDialog

    return MergePreviewDialog([_preview("a.tether", conflicts=(_CONFLICT,))], parent=parent)


def _threshold_dialog(parent: Any) -> Any:
    from test_gui_threshold_reject import _state
    from tether.gui.threshold_reject import ThresholdRejectDialog

    states = [_state(row, f"k{row}", "undecided") for row in range(2)]
    return ThresholdRejectDialog(
        "m1", states, {0: "mol-1", 1: "mol-2"}, {0: 0.1, 1: 0.9}, parent=parent
    )


def _generation_page(parent: Any) -> Any:
    from tether.gui.generation_reconcile import GenerationReconcilePage

    return GenerationReconcilePage(
        (), confirm=_unused, open_molecule=_unused, reload=_unused, parent=parent
    )


def _wizard_dialog(parent: Any) -> Any:
    from test_deeplasi_wizard_ui import _mixed_wizard
    from tether.gui.deeplasi_wizard_ui import DeepLasiWizardDialog

    return DeepLasiWizardDialog(wizard=_mixed_wizard(), parent=parent)


def _idealize_dialog(parent: Any) -> Any:
    from tether.gui.idealize_project import FitFacts, IdealizeProjectDialog

    facts = FitFacts(conditions=("A", "B"), accepted={None: 2}, models={}, sidecar_problem="none")
    return IdealizeProjectDialog(facts, parent=parent)


def _export_dialog(kind: str) -> Any:
    def build(parent: Any) -> Any:
        from tether.gui.exports import ExportDialog
        from tether.services.exports import ExportKind

        return ExportDialog(ExportKind(kind), "p.tether", molecule=(0, "k0"), parent=parent)

    return build


def _figure_export_dialog(parent: Any) -> Any:
    from tether.gui.analysis_section import FigureExportDialog

    return FigureExportDialog(Path("figure"), parent=parent)


def _picker(parent: Any) -> Any:
    from tether.gui.shell import OverflowCategoryPicker

    return OverflowCategoryPicker([f"category {n}" for n in range(12)], parent=parent)


def _condition_editor(parent: Any) -> Any:
    from tether.gui.conditions import ConditionKeyEditor

    return ConditionKeyEditor(parent=parent)


def _conditions_dialog(shell: Any) -> Any:
    from tether.gui.conditions import ConditionValidationDialog

    return ConditionValidationDialog(shell._conditions, parent=shell.window)


def _over_gate_dialog(parent: Any) -> Any:
    from tether.gui.registration_dialog import OverGateDialog
    from tether.services.extract import OverGateRefused

    refused = OverGateRefused(0.75, 0.5, 65)
    # Closing the dialog is the answer "abort", so the walk's close calls ``on_choice``.
    return OverGateDialog(refused, "m1.tif", on_choice=lambda *_: None, parent=parent)


def _mapping_page(parent: Any) -> Any:
    from tether.gui.mapping_page import MappingPage

    return MappingPage(
        fit=lambda _request: False,
        choose_output=lambda _source: None,
        status=lambda _message: None,
        window=parent,
        use_map=lambda _source, _path: None,
    )


#: How the walk builds each dialog, by the class that makes it (and a variant after a space).
#: The first group is built on the window alone, the second by the shell.
_ON_WINDOW = {
    "CategoryEditor": _category_editor,
    "ConditionKeyEditor": _condition_editor,
    "CorrectionSummaryDialog": _summary_dialog,
    "DeepLasiWizardDialog": _wizard_dialog,
    "ExportDialog subset": _export_dialog("subset"),
    "ExportDialog table": _export_dialog("table"),
    "ExportDialog traces": _export_dialog("traces"),
    "FigureExportDialog": _figure_export_dialog,
    "GenerationReconcilePage": _generation_page,
    "IdealizeProjectDialog": _idealize_dialog,
    "ManualFactorDialog": _manual_factor_dialog,
    "MappingPage": _mapping_page,
    "MergePreviewDialog": _merge_dialog,
    "OverGateDialog": _over_gate_dialog,
    "OverflowCategoryPicker": _picker,
    "ReconcileDialog": _reconcile_dialog,
    "SeedDialog": _seed_dialog,
    "ThresholdRejectDialog": _threshold_dialog,
}
_ON_SHELL = {
    "AboutDialog": lambda shell: shell.show_about(),
    "CheatSheetOverlay": lambda shell: shell.show_cheatsheet(),
    "ConditionValidationDialog": _conditions_dialog,
    "JobsPanel": lambda shell: shell.jobs_panel,
    "KeymapEditor": lambda shell: shell.show_keymap_editor(),
    "PreferencesDialog": lambda shell: shell.show_preferences(),
}


def test_every_dialog_of_the_gui_is_walked() -> None:
    walked = {name.split()[0] for name in (*_ON_WINDOW, *_ON_SHELL)}
    assert walked == _made_dialogs()


def _seed_dialog_with_rows(parent: Any) -> Any:
    """The seed dialog of a drift report: with none, as the walk builds it, the table is hidden."""
    from tether.gui.seed_dialog import SeedDialog
    from tether.ml.drift import DriftReport, FeatureDrift
    from tether.services.ranking_seed import SeedAdvisory

    drift = FeatureDrift("patch_mean", 0.9, 0.001, 9, 9, tested=True, drifted=True)
    model = SimpleNamespace(n_train=4, n_good=2, condition_id="A")
    source = SimpleNamespace(path=Path("a.model"), model=model, condition_id="A")
    report = DriftReport((drift, drift), 0.05)
    return SeedDialog(source, SeedAdvisory("A", "B", report), parent=parent)


@pytest.mark.gui
@needs_qt
@pytest.mark.parametrize(
    "name",
    [
        "CheatSheetOverlay",
        "ConditionValidationDialog",
        "JobsPanel",
        "KeymapEditor",
        "SeedDialog",
    ],
)
def test_tab_and_shift_tab_leave_the_table_of_a_dialog(section_shell, qtbot, name) -> None:
    """Real key presses, from the focus the dialog opens with (#2141)."""
    from pyqtgraph.Qt import QtCore, QtWidgets

    from tether.gui.tasks import TaskRunner

    app = QtWidgets.QApplication
    shell = section_shell(movie=False)
    if name == "JobsPanel":
        runner = TaskRunner()
        for job in ("Fit the project", "Fit it again"):
            shell.jobs.begin(job, runner.submit(lambda: None))
        runner.shutdown()
    builders = {**_ON_SHELL, "SeedDialog": lambda shell: _seed_dialog_with_rows(shell.window)}
    made = builders[name](shell)
    dialog = made if isinstance(made, QtWidgets.QDialog) else made.dialog
    with qtbot.waitActive(dialog):
        dialog.show()
        dialog.activateWindow()
    (table,) = dialog.findChildren(QtWidgets.QTableWidget)
    assert table.isVisible() and table.rowCount() * table.columnCount() > 1

    def press(key: Any) -> Any:
        qtbot.keyClick(app.focusWidget(), key)
        return app.focusWidget()

    tab, back = QtCore.Qt.Key.Key_Tab, QtCore.Qt.Key.Key_Backtab
    stops = 0
    while app.focusWidget() is not table:
        press(tab)
        stops += 1
        assert stops < 30, "Tab never reaches the table"
    # With a current cell, a table that keeps Tab moves to the next cell.
    table.setCurrentCell(0, 0)
    after = press(tab)
    assert after is not table and after.window() is dialog
    assert press(back) is table
    table.setCurrentCell(0, 1)
    before = press(back)
    assert before is not table and before.window() is dialog
    dialog.close()


@pytest.mark.gui
@needs_qt
def test_the_ratchet_of_the_dialogs(section_shell) -> None:
    from pyqtgraph.Qt import QtWidgets

    from tether.gui.tasks import TaskRunner

    shell = section_shell(movie=False)
    runner = TaskRunner()
    shell.jobs.begin("Fit the project", runner.submit(lambda: None))  # a row of the Jobs panel
    runner.shutdown()
    found: Counter = Counter()
    for name, build in (*_ON_WINDOW.items(), *_ON_SHELL.items()):
        made = build(shell.window if name in _ON_WINDOW else shell)
        dialog = made if isinstance(made, QtWidgets.QDialog) else made.dialog
        # Shown, the dialog gets its ? button too (#1938).
        dialog.show()
        place = f"dialog {name}"
        found += _walk(dialog, lambda _widget, place=place: place)
        dialog.close()
    _check(found, {k: n for k, n in _GAPS.items() if k[0].startswith("dialog ")})
