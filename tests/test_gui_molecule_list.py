# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""The molecule list shows each molecule's state, the counts, a filter and "next undecided" (#630).

PRD §7.3 and §7.5. The rules under test, one or more tests each:

1. [`molecule_states`][tether.services.curation.molecule_states] reads the curation state,
   the category and the idealization marks (fitted, stale) of every row.
2. A row shows its state as a mark and as words; the marks differ in shape, so a greyscale
   picture tells them apart (colour is never the only sign). In a selected row the mark has
   at least 3:1 contrast against the selection colour in every theme (#2147).
3. After an accept or a reject the row shows the new state with no new read of the store.
4. The header counts equal the counts in the store, for the movie and for the project.
5. Each filter lists exactly the molecules in that state or category, in the stored order;
   the arrow keys step through the shown rows only.
6. "Next undecided" (the key U, or the Curation menu) selects the next undecided molecule
   in list order and says when none is left.
7. A list of 5,000 molecules fills, and steps a row, within the §11.2 budget.
8. The filter and "Next undecided" say which step is missing while there are no traces.

All ``@pytest.mark.gui`` tests run headless over real round-trip ``.tether`` stores.
"""

from __future__ import annotations

import importlib.util

import numpy as np
import pytest

pytest.importorskip("h5py")

_HAS_QT = all(importlib.util.find_spec(m) is not None for m in ("pyqtgraph", "PySide6"))
_needs_qt = pytest.mark.skipif(not _HAS_QT, reason="pyqtgraph/PySide6 not installed")


def _store(tmp_path, *, n=5, t=12, seed=3, name="list.tether"):
    """A real round-trip ``.tether`` with no fit → ``(Project, keys)``."""
    from _analysis_store import build_store_with_channels

    rng = np.random.default_rng(seed)
    donor = rng.uniform(400.0, 800.0, size=(n, t))
    acceptor = rng.uniform(200.0, 600.0, size=(n, t))
    return build_store_with_channels(tmp_path, donor, acceptor, name=name)


def _shell(qtbot, **kwargs):
    from tether.gui.shell import TetherShell

    shell = TetherShell(**kwargs)
    qtbot.addWidget(shell.window)
    return shell


@pytest.fixture
def shell(qapp, qtbot):
    s = _shell(qtbot)
    yield s
    s.close()


def _texts(shell) -> list[str]:
    lst = shell.molecule_list
    return [lst.item(i).text() for i in range(lst.count())]


def _shown_rows(shell) -> list[int]:
    lst = shell.molecule_list
    return [i for i in range(lst.count()) if not lst.isRowHidden(i)]


def _press(qtbot, shell, key_name: str) -> None:
    from pyqtgraph.Qt import QtCore

    qtbot.keyClick(shell.molecule_list, getattr(QtCore.Qt.Key, key_name))


# --- 1. the read --------------------------------------------------------------------------


def test_the_read_gives_state_category_and_fit_marks(tmp_path) -> None:
    from _analysis_store import build_store_with_model
    from tether.services.curation import ACCEPTED, REJECTED, UNDECIDED, molecule_states

    project, keys = _store(tmp_path)
    project.sync_conditions()
    (condition_id,) = project.molecules_by_condition()
    project.set_category_list(condition_id, ["bound", "free"])
    project.accept(keys[0])
    project.reject(keys[1])
    project.set_category(keys[2], "free")

    states = molecule_states(project.path)
    assert [s.molecule_key for s in states] == keys
    assert [s.row for s in states] == list(range(len(keys)))
    assert [s.curation for s in states] == [ACCEPTED, REJECTED] + [UNDECIDED] * 3
    assert [s.category for s in states] == ["", "", "free", "", ""]
    assert not any(s.idealized or s.stale for s in states)
    assert len({s.movie_id for s in states}) == 1

    # A fit marks every row it holds; a row whose inputs changed since is stale.
    fitted, _ = build_store_with_model(
        tmp_path,
        np.zeros((3, 10), dtype="int64"),
        np.array([0.5]),
        stale=[False, True, False],
        name="fit.tether",
    )
    marks = [(s.idealized, s.stale) for s in molecule_states(fitted.path)]
    assert marks == [(True, False), (True, True), (True, False)]


def test_row_text_names_the_state_the_category_and_the_fit() -> None:
    from tether.gui.molecule_list import row_text
    from tether.services.curation import ACCEPTED, MoleculeState

    plain = MoleculeState(0, "k", "m", ACCEPTED)
    assert row_text("mol-0", None) == "mol-0"
    assert row_text("mol-0", plain) == "mol-0 · Accepted"
    marked = MoleculeState(0, "k", "m", ACCEPTED, "bound", idealized=True, stale=True)
    assert row_text("mol-0", marked) == "mol-0 · Accepted · category bound · idealized, stale"


def test_the_disagree_filter_shows_the_rows_curators_disagree_on() -> None:
    from tether.gui.molecule_list import FILTER_DISAGREE, matches_filter, row_text
    from tether.services.curation import ACCEPTED, MoleculeState

    agreed = MoleculeState(0, "k", "m", ACCEPTED)
    disputed = MoleculeState(1, "j", "m", ACCEPTED, disagree=True)
    assert [matches_filter(s, FILTER_DISAGREE) for s in (agreed, disputed, None)] == [
        False,
        True,
        False,
    ]
    assert matches_filter(disputed, ACCEPTED)
    assert row_text("mol-1", disputed) == "mol-1 · Accepted · curators disagree"


# --- 2. never by colour alone ----------------------------------------------------------------


@pytest.mark.gui
@_needs_qt
def test_the_state_marks_differ_in_a_greyscale_picture(qapp) -> None:
    from pyqtgraph.Qt import QtGui

    from tether.gui import theme
    from tether.gui.molecule_list import state_icon
    from tether.services.curation import CURATION_STATES

    for name in ("light", "dark"):
        active = theme.theme(name)
        pictures = []
        for curation in CURATION_STATES:
            image = state_icon(curation, active).pixmap(32, 32).toImage()
            grey = image.convertToFormat(QtGui.QImage.Format.Format_Grayscale8)
            # Where the mark is drawn, with no colour: the alpha of each pixel.
            mask = tuple(image.pixelColor(x, y).alpha() > 128 for y in range(32) for x in range(32))
            pictures.append((mask, bytes(grey.constBits())))
        masks = [mask for mask, _ in pictures]
        greys = [grey for _, grey in pictures]
        assert len(set(masks)) == len(CURATION_STATES), f"{name}: two marks share a shape"
        assert len(set(greys)) == len(CURATION_STATES), f"{name}: two marks look alike in grey"


def _drawn_colours(image) -> set[str]:
    """The colours of the opaque pixels of ``image`` (its antialiased edges left out)."""
    return {
        image.pixelColor(x, y).name()
        for y in range(image.height())
        for x in range(image.width())
        if image.pixelColor(x, y).alpha() == 255
    }


@pytest.mark.gui
@_needs_qt
def test_the_mark_of_a_selected_row_is_clear_of_the_selection_in_every_theme(qapp) -> None:
    # WCAG 1.4.11: 3:1 for the mark and for the star of a recommended row (#2147).
    from pyqtgraph.Qt import QtGui

    from tether.gui import theme
    from tether.gui.molecule_list import state_icon
    from tether.services.curation import CURATION_STATES

    faint = {}
    for name in theme.THEME_NAMES:
        active = theme.theme(name)
        for recommended in (False, True):
            masks = set()
            for curation in CURATION_STATES:
                icon = state_icon(curation, active, recommended=recommended)
                image = icon.pixmap(32, 32, QtGui.QIcon.Mode.Selected).toImage()
                colours = _drawn_colours(image)
                assert colours
                ratio = min(theme.contrast_ratio(c, active.color("selection")) for c in colours)
                if ratio < 3:
                    faint[name, curation, recommended] = round(ratio, 2)
                masks.add(
                    tuple(
                        image.pixelColor(x, y).alpha() > 128 for y in range(32) for x in range(32)
                    )
                )
            assert len(masks) == len(CURATION_STATES), f"{name}: two marks share a shape"
    assert not faint


@pytest.mark.gui
@_needs_qt
def test_the_star_stays_apart_from_the_mark_of_a_selected_row(qapp) -> None:
    # The two share one colour there, so a clear gap runs round the star (#2147).
    from pyqtgraph.Qt import QtGui

    from tether.gui.molecule_list import state_icon
    from tether.services.curation import ACCEPTED, REJECTED

    def alpha(icon, x, y):
        image = icon.pixmap(32, 32, QtGui.QIcon.Mode.Selected).toImage()
        return image.pixelColor(x, y).alpha()

    for curation in (ACCEPTED, REJECTED):
        # Just below the star's notch, inside the disc and the square.
        assert alpha(state_icon(curation), 24, 13) == 255
        assert alpha(state_icon(curation, recommended=True), 24, 13) == 0
        assert alpha(state_icon(curation, recommended=True), 12, 18) == 255  # the mark is there


@pytest.mark.gui
@_needs_qt
def test_a_selected_row_is_painted_with_the_clear_mark(qapp) -> None:
    from pyqtgraph.Qt import QtGui, QtWidgets

    from tether.gui import theme
    from tether.gui.molecule_list import MoleculeListView
    from tether.services.curation import ACCEPTED, MoleculeState

    theme.install(qapp)
    before = theme.mode()
    view = MoleculeListView()
    try:
        view.populate([""], [MoleculeState(0, "k0", "m", ACCEPTED)])  # no name: the mark alone
        table = view.table
        table.setCurrentRow(0)
        table.resize(300, 100)
        for name in theme.THEME_NAMES:
            theme.set_mode(name)
            active = theme.current()
            option = QtWidgets.QStyleOptionViewItem()
            table.initViewItemOption(option)
            option.rect = table.rect()
            option.state |= QtWidgets.QStyle.StateFlag.State_Selected
            image = QtGui.QImage(table.size(), QtGui.QImage.Format.Format_ARGB32)
            image.fill(QtGui.QColor(active.color("selection")))
            painter = QtGui.QPainter(image)
            table.itemDelegate().paint(painter, option, table.table_model.index(0, 0))
            painter.end()
            assert active.color("selection-text") in _drawn_colours(image), name
    finally:
        theme.set_mode(before)
        view.close()
        view.table.deleteLater()


# --- 3 and 4. a decision shows at once, and the counts are the store's ------------------------


@pytest.mark.gui
@_needs_qt
def test_a_decision_shows_in_its_row_without_a_reread(shell, qtbot, tmp_path, monkeypatch):
    import tether.gui.shell as shell_module

    reads = []
    real = shell_module.molecule_states
    monkeypatch.setattr(shell_module, "molecule_states", lambda p: reads.append(p) or real(p))
    project, keys = _store(tmp_path, n=4)
    assert shell.load_project(project.path) is not None
    assert len(reads) == 1
    assert all(text.endswith(" · Undecided") for text in _texts(shell))
    shell.molecule_list.setCurrentRow(0)

    _press(qtbot, shell, "Key_Space")  # accept row 0, then row 1 is selected
    _press(qtbot, shell, "Key_Backspace")  # reject row 1

    assert _texts(shell)[:2] == ["mol-0 · Accepted", "mol-1 · Rejected"]
    assert project.curation_label(keys[0]) == 1 and project.curation_label(keys[1]) == -1
    assert len(reads) == 1, "an accept or a reject must not read every row again"
    # The icon follows the state too.
    view = shell.molecule_view
    assert view.state(0).curation == "accepted" and view.state(1).curation == "rejected"


@pytest.mark.gui
@_needs_qt
def test_the_header_counts_are_the_store_counts(shell, qtbot, tmp_path) -> None:
    from tether.project.labels import curation_labels

    project, keys = _store(tmp_path, n=5)
    assert shell.load_project(project.path) is not None
    shell.molecule_list.setCurrentRow(0)
    _press(qtbot, shell, "Key_Space")
    _press(qtbot, shell, "Key_Space")
    _press(qtbot, shell, "Key_Backspace")

    labels = list(curation_labels(project.path).values())
    expected = (
        f"{labels.count(1)} accepted, {labels.count(-1)} rejected, "
        f"{labels.count(0)} undecided of {len(labels)}"
    )
    assert expected == "2 accepted, 1 rejected, 2 undecided of 5"
    header = shell.molecule_view.header.text().splitlines()
    assert header[-1] == f"Project: {expected}"
    # One movie: its count is the project's, under the movie's name.
    assert header[0].startswith("Movie ") and header[0].endswith(f": {expected}")


@_needs_qt
def test_finish_curation_sits_beside_the_counts_and_calls_on_finish(qapp) -> None:
    from tether.gui.molecule_list import MoleculeListView
    from tether.services.curation import UNDECIDED, MoleculeState

    pressed = []
    view = MoleculeListView(on_finish=lambda: pressed.append(True))
    try:
        row = view.progress_row
        button = view.finish_button
        assert button.text() == "Finish curation…"
        assert button.accessibleName() == "Finish curation"
        assert view.header.parent() is row and button.parent() is row
        row.show()
        # No counts, no button: there is nothing to finish.
        assert not button.isVisible()
        view.populate(["a"], [MoleculeState(0, "a", "m1", UNDECIDED)])
        view.sync_header(0)
        assert button.isVisible() and view.header.isVisible()
        button.click()
        assert pressed == [True]
        view.populate(["x"], [])
        view.sync_header(0)
        assert not button.isVisible()
    finally:
        view.close()
        view.table.deleteLater()
        view.progress_row.deleteLater()


@_needs_qt
def test_the_header_counts_the_movie_of_the_selected_row(qapp) -> None:
    from tether.gui.molecule_list import MoleculeListView
    from tether.services.curation import ACCEPTED, REJECTED, UNDECIDED, MoleculeState

    view = MoleculeListView(movie_name=lambda movie_id: movie_id.upper())
    try:
        states = [
            MoleculeState(0, "a", "m1", ACCEPTED),
            MoleculeState(1, "b", "m1", UNDECIDED),
            MoleculeState(2, "c", "m2", REJECTED),
        ]
        view.populate(["a", "b", "c"], states)
        assert view.header_text(2) == (
            "Movie M2: 0 accepted, 1 rejected, 0 undecided of 1\n"
            "Project: 1 accepted, 1 rejected, 1 undecided of 3"
        )
        assert view.header_text(0).splitlines()[0] == (
            "Movie M1: 1 accepted, 0 rejected, 1 undecided of 2"
        )
        # No store, no states: no counts to show.
        view.populate(["x"], [])
        assert view.header_text(0) == ""
    finally:
        view.close()
        view.table.deleteLater()


# --- 5. the filter -------------------------------------------------------------------------


@pytest.mark.gui
@_needs_qt
def test_each_filter_lists_exactly_its_molecules_in_the_stored_order(shell, tmp_path) -> None:
    from tether.services.curation import molecule_states

    project, keys = _store(tmp_path, n=6)
    project.sync_conditions()
    (condition_id,) = project.molecules_by_condition()
    project.set_category_list(condition_id, ["bound", "free"])
    project.accept(keys[0])
    project.accept(keys[3])
    project.reject(keys[4])
    project.set_category(keys[1], "bound")
    project.set_category(keys[5], "bound")
    assert shell.load_project(project.path) is not None
    names = [text.split(" · ")[0] for text in _texts(shell)]

    view = shell.molecule_view
    assert view.filter_keys() == [
        "all",
        "undecided",
        "accepted",
        "rejected",
        "category:bound",
    ]
    stored = molecule_states(project.path)
    for key in view.filter_keys():
        view.set_filter(key)
        if key == "all":
            wanted = list(range(len(keys)))
        elif key.startswith("category:"):
            wanted = [s.row for s in stored if s.category == key.split(":", 1)[1]]
        else:
            wanted = [s.row for s in stored if s.curation == key]
        assert _shown_rows(shell) == wanted, key
        # The filter hides rows; it never moves one.
        assert [text.split(" · ")[0] for text in _texts(shell)] == names


@pytest.mark.gui
@_needs_qt
def test_the_arrow_keys_step_through_the_shown_rows_only(shell, qtbot, tmp_path) -> None:
    project, keys = _store(tmp_path, n=6)
    project.accept(keys[1])
    project.accept(keys[4])
    assert shell.load_project(project.path) is not None
    shell.molecule_list.setCurrentRow(1)

    shell.molecule_view.set_filter("accepted")
    _press(qtbot, shell, "Key_Down")
    assert shell.molecule_list.currentRow() == 4
    _press(qtbot, shell, "Key_Down")  # the last shown row: the selection stays
    assert shell.molecule_list.currentRow() == 4
    _press(qtbot, shell, "Key_Up")
    assert shell.molecule_list.currentRow() == 1


@pytest.mark.gui
@_needs_qt
def test_a_filter_that_hides_the_selection_moves_it_to_a_shown_row(shell, qtbot, tmp_path):
    from tether.project.labels import curation_labels

    project, keys = _store(tmp_path, n=4)
    project.reject(keys[2])
    assert shell.load_project(project.path) is not None
    shell.molecule_list.setCurrentRow(0)

    # A filter that shows nothing leaves nothing selected, so no key acts on a hidden row.
    shell.molecule_view.set_filter("accepted")
    assert shell.molecule_list.currentRow() == -1
    before = curation_labels(project.path)
    _press(qtbot, shell, "Key_Space")
    assert curation_labels(project.path) == before

    shell.molecule_view.set_filter("rejected")
    assert shell.molecule_list.currentRow() == -1  # nothing was selected to move
    shell.molecule_view.set_filter("all")
    shell.molecule_list.setCurrentRow(0)
    shell.molecule_view.set_filter("rejected")
    assert shell.molecule_list.currentRow() == 2
    assert shell.status_message == "Filter Rejected bin (1): 1 shown"

    # Under "Undecided" an accept hides its row; the next shown row is selected.
    shell.molecule_view.set_filter("undecided")
    shell.molecule_list.setCurrentRow(0)
    _press(qtbot, shell, "Key_Space")
    assert _shown_rows(shell) == [1, 3]
    assert shell.molecule_list.currentRow() == 1


@pytest.mark.gui
@_needs_qt
def test_a_focused_filter_box_keeps_its_keys(shell, qtbot, tmp_path) -> None:
    """The curation keys do not act while the filter box has focus (Greptile P1, #1397).

    Space opens a closed combo box and the arrow keys change its entry; without the
    exemption, Space would accept the selected molecule and an arrow would step it.
    """
    from pyqtgraph.Qt import QtCore, QtWidgets

    from tether.project.labels import curation_labels

    project, _keys = _store(tmp_path, n=4)
    assert shell.load_project(project.path) is not None
    shell.molecule_list.setCurrentRow(0)
    box = shell.molecule_view.filter_box
    before = curation_labels(project.path)

    shell.window.show()
    shell.window.activateWindow()
    box.setFocus()
    # Keys the box ignores (Right) climb to its parents; focus is what keeps them exempt.
    qtbot.waitUntil(lambda: QtWidgets.QApplication.focusWidget() is box, timeout=2000)
    qtbot.keyClick(box, QtCore.Qt.Key.Key_Space)
    box.hidePopup()
    assert curation_labels(project.path) == before  # Space did not accept
    qtbot.keyClick(box, QtCore.Qt.Key.Key_Right)
    assert shell.molecule_list.currentRow() == 0  # the arrow did not step the molecule
    qtbot.keyClick(box, QtCore.Qt.Key.Key_Down)
    assert shell.molecule_view.filter_key == "undecided"  # the box's own key
    assert curation_labels(project.path) == before


@pytest.mark.gui
@_needs_qt
def test_a_floated_browser_does_not_give_its_focus_to_the_filter_box(
    shell, qtbot, tmp_path
) -> None:
    """The box keeps its own keys, so it must not take the focus a window hands out first."""
    from pyqtgraph.Qt import QtWidgets

    project, _keys = _store(tmp_path, n=3)
    assert shell.load_project(project.path) is not None
    stale = QtWidgets.QApplication.focusWidget()  # a widget an earlier test focused
    if stale is not None:
        stale.clearFocus()
    shell.browser_dock.setFloating(True)
    qtbot.waitUntil(lambda: QtWidgets.QApplication.focusWidget() is not None, timeout=2000)
    assert QtWidgets.QApplication.focusWidget().window() is shell.browser_dock
    assert QtWidgets.QApplication.focusWidget() is not shell.molecule_view.filter_box


@pytest.mark.gui
@_needs_qt
def test_a_movie_click_on_a_hidden_molecule_shows_all_first(shell, qtbot, tmp_path) -> None:
    from tether.project.labels import curation_labels

    project, keys = _store(tmp_path, n=4)
    project.reject(keys[2])
    assert shell.load_project(project.path) is not None
    shell.molecule_view.set_filter("rejected")
    assert shell.molecule_list.currentRow() == 2
    # The movie selects row 0, which the filter hides (the round trip of #357 maps a
    # clicked spot to its list row; a stand-in map is enough here).
    shell._roundtrip_rows = [0]
    shell._on_movie_spot_clicked(0)

    assert shell.molecule_view.filter_key == "all"
    assert shell.molecule_list.currentRow() == 0
    assert not shell.molecule_list.isRowHidden(0)
    assert shell.status_message.endswith("; the filter now shows all molecules")
    # The next key acts on the molecule the list shows selected.
    before = curation_labels(project.path)
    _press(qtbot, shell, "Key_Space")
    assert curation_labels(project.path) == {**before, keys[0]: 1}


@pytest.mark.gui
@_needs_qt
def test_selecting_a_hidden_molecule_by_key_shows_all_first(shell, tmp_path) -> None:
    project, keys = _store(tmp_path, n=3)
    project.reject(keys[1])
    assert shell.load_project(project.path) is not None
    shell.molecule_view.set_filter("rejected")

    assert shell.select_molecule(keys[2])  # the reconcile page's route to a row (#923)

    assert shell.molecule_view.filter_key == "all"
    assert shell.molecule_list.currentRow() == 2
    assert not shell.molecule_list.isRowHidden(2)


@pytest.mark.gui
@_needs_qt
def test_a_new_category_adds_its_filter(shell, qtbot, tmp_path) -> None:
    project, keys = _store(tmp_path, n=3)
    project.sync_conditions()
    (condition_id,) = project.molecules_by_condition()
    project.set_category_list(condition_id, ["bound", "free"])
    assert shell.load_project(project.path) is not None
    assert "category:free" not in shell.molecule_view.filter_keys()
    shell.molecule_list.setCurrentRow(1)

    _press(qtbot, shell, "Key_2")  # class 2 is "free"

    assert _texts(shell)[1] == "mol-1 · Undecided · category free"
    shell.molecule_view.set_filter("category:free")
    assert _shown_rows(shell) == [1]


# --- 6. next undecided -------------------------------------------------------------------


@pytest.mark.gui
@_needs_qt
def test_next_undecided_follows_the_list_order_and_says_when_none_is_left(
    shell, qtbot, tmp_path
) -> None:
    from tether.gui.curation import Command, CurationAction

    project, keys = _store(tmp_path, n=5)
    for key in (keys[0], keys[2], keys[3]):
        project.accept(key)
    assert shell.load_project(project.path) is not None
    action = shell._act_next_undecided
    assert action.isEnabled()
    # Its key is the curation key U, so it acts only where the curation keys act (§7.3).
    assert shell.keymap.chords_for(Command(CurationAction.NEXT_UNDECIDED)) == [(ord("U"), 0)]
    shell.molecule_list.setCurrentRow(1)
    before = _texts(shell)

    _press(qtbot, shell, "Key_U")
    assert shell.molecule_list.currentRow() == 4
    action.trigger()  # the menu item; after the last row the search goes on from the top
    assert shell.molecule_list.currentRow() == 1
    assert shell.status_message.endswith("(from the top of the list)")
    assert _texts(shell) == before  # a navigation action never reorders the list

    # The filter hides the undecided rows: the status says so.
    shell.molecule_view.set_filter("accepted")
    assert shell.select_next_undecided() is None
    assert shell.status_message == "No undecided molecule is shown; the filter hides 2"

    shell.molecule_view.set_filter("all")
    for row in (1, 4):
        shell.molecule_list.setCurrentRow(row)
        _press(qtbot, shell, "Key_Space")
    assert shell.select_next_undecided() is None
    assert shell.status_message == "No undecided molecule is left"


# --- 7. responsiveness ---------------------------------------------------------------------


@pytest.mark.gui
@_needs_qt
def test_five_thousand_molecules_fill_and_step_within_the_budget(shell) -> None:
    from tether.gui.trace_dock import TraceView
    from tether.project.perf import PER_TRACE_LATENCY_BUDGET_S, min_runtime
    from tether.services.curation import CURATION_STATES, MoleculeState

    n = 5000
    rng = np.random.default_rng(7)
    traces = [
        TraceView(
            donor=rng.uniform(400, 800, 200),
            acceptor=rng.uniform(200, 600, 200),
            molecule_key=f"k{i}",
        )
        for i in range(n)
    ]
    states = [
        MoleculeState(i, f"k{i}", f"movie-{i % 10}", CURATION_STATES[i % 3], f"c{i % 4}")
        for i in range(n)
    ]
    shell.window.show()
    shell.set_molecules(traces[:2], states[:2])  # warm up the first render of the trace dock

    # The fill is once per opening; the PRD budget is for one render + navigate, so the
    # fill of a whole condition is held to ten of those. Timed as the best of three, the
    # repository's reduction for a latency on a shared CI runner (``min_runtime``): one
    # slow sample on a busy macOS runner took 2 s where the same fill takes 0.04 s.
    filled = min_runtime(lambda: shell.set_molecules(traces, states), repeats=3)
    assert shell.molecule_list.count() == n
    assert filled < 10 * PER_TRACE_LATENCY_BUDGET_S, f"filling {n} rows took {filled:.3f} s"

    cursor = {"row": 0}

    def step() -> None:
        cursor["row"] = (cursor["row"] + 1) % n
        shell.molecule_list.setCurrentRow(cursor["row"])
        shell.molecule_list.viewport().grab()

    per_step = min_runtime(step, repeats=12)
    assert per_step < PER_TRACE_LATENCY_BUDGET_S, f"one step took {per_step * 1000:.1f} ms"
    # A filter over the whole condition is one pass too.
    keys = iter(["rejected", "all"] * 3)
    filtered = min_runtime(lambda: shell.molecule_view.set_filter(next(keys)), repeats=6)
    assert filtered < 10 * PER_TRACE_LATENCY_BUDGET_S, f"a filter took {filtered:.3f} s"


# --- 8. the missing step -------------------------------------------------------------------


@pytest.mark.gui
@_needs_qt
def test_with_no_project_the_filter_and_next_undecided_name_the_missing_step(shell) -> None:
    from tether.gui.requirements import NO_PROJECT_TEXT, REQUIREMENT_PROPERTY

    box = shell.molecule_view.filter_box
    action = shell._act_next_undecided
    for control in (box, action):
        assert not control.isEnabled()
        assert control.property(REQUIREMENT_PROPERTY) == "traces"
        assert control.toolTip() == NO_PROJECT_TEXT
    assert shell.select_next_undecided() is None
    assert shell.status_message == "No undecided molecule is left"


# --- 9. the table: columns, sort, order, Go to molecule (#1928) ----------------------------


def _cell(shell, row: int, key: str) -> str:
    """The text of the cell of list row ``row`` in the column ``key``, as the table draws it."""
    from pyqtgraph.Qt import QtCore

    from tether.gui.molecule_list import COLUMNS

    table = shell.molecule_list
    column = [c.key for c in COLUMNS].index(key)
    index = table.model().index(table.table_row(row), column)
    return table.model().data(index, QtCore.Qt.ItemDataRole.DisplayRole)


def _table_names(shell) -> list[str]:
    """The names of the shown rows, top to bottom, as the table shows them."""
    view = shell.molecule_view
    return [_cell(shell, row, "name") for row in view.shown_order() if view.shown(row)]


def test_trace_values_read_the_window_and_the_bleach_frames() -> None:
    from tether.gui.molecule_list import TraceValues, trace_values
    from tether.gui.trace_dock import TraceView

    donor = np.array([100.0, 300.0, 200.0, 0.0, 50.0])
    acceptor = np.array([100.0, 100.0, 200.0, 0.0, 50.0])
    whole = trace_values(TraceView(donor=donor, acceptor=acceptor))
    # E = A / (D + A) frame by frame; the frame where D + A is 0 has no E and is left out.
    assert whole.mean_e == pytest.approx(np.mean([0.5, 0.25, 0.5, 0.5]))
    assert whole.total_intensity == pytest.approx(np.mean(donor + acceptor))
    assert whole.window == 5
    assert whole.bleach is None  # no photobleach pass: no bleach frame

    windowed = trace_values(
        TraceView(donor=donor, acceptor=acceptor, analysis_window=(1, 3), bleach_frames=(4, 2))
    )
    assert windowed == TraceValues(
        mean_e=pytest.approx(np.mean([0.25, 0.5])),
        total_intensity=pytest.approx(np.mean([400.0, 400.0])),
        window=2,
        bleach=2,
    )
    # A frame at the end of the trace means the dye does not bleach within it.
    none = trace_values(TraceView(donor=donor, acceptor=acceptor, bleach_frames=(5, 5)))
    assert none.bleach is None
    dark = trace_values(TraceView(donor=np.zeros(3), acceptor=np.zeros(3)))
    assert dark.mean_e is None and dark.total_intensity == 0.0


@pytest.mark.gui
@_needs_qt
def test_the_table_shows_every_column_and_empty_cells_where_no_value_exists(
    shell, tmp_path
) -> None:
    from tether.gui.molecule_list import COLUMNS, trace_values
    from tether.project.molecule_edits import add_molecule_tag

    project, keys = _store(tmp_path, n=4)
    project.sync_conditions()
    (condition_id,) = project.molecules_by_condition()
    project.set_category_list(condition_id, ["docked"])
    project.accept(keys[0])
    project.set_category(keys[1], "docked")
    add_molecule_tag(project.path, keys[1], "revisit")
    add_molecule_tag(project.path, keys[1], "edge")
    assert shell.load_project(project.path) is not None
    view = shell.molecule_view
    view.set_columns_shown(c.key for c in COLUMNS)
    assert view.shown_columns() == tuple(c.key for c in COLUMNS)
    header = shell.molecule_list.model()
    from pyqtgraph.Qt import QtCore

    titles = [
        header.headerData(i, QtCore.Qt.Orientation.Horizontal, QtCore.Qt.ItemDataRole.DisplayRole)
        for i in range(len(COLUMNS))
    ]
    assert titles == [
        "Name",
        "Decision",
        "Category",
        "Tags",
        "Mean E",
        "Total intensity",
        "Window",
        "Bleach frame",
        "States",
        "Score",
    ]

    assert _cell(shell, 0, "name") == "mol-0"
    assert _cell(shell, 0, "decision") == "Accepted"
    assert _cell(shell, 1, "decision") == "Undecided"
    assert _cell(shell, 1, "category") == "docked"
    assert _cell(shell, 1, "tags") == "revisit, edge"
    trace = shell._traces[2]
    values = trace_values(trace)
    assert _cell(shell, 2, "mean_e") == f"{values.mean_e:.3f}"
    assert _cell(shell, 2, "total_intensity") == f"{values.total_intensity:.4g}"
    assert _cell(shell, 2, "window") == str(values.window)
    # The values that do not exist here are empty cells, never a zero: no category, no
    # tags, no photobleach pass, no idealization, no ranker score.
    for key in ("category", "tags", "bleach", "states", "score"):
        assert _cell(shell, 2, key) == "", key
    # The number of states shows once the shell gives it.
    view.set_state_counts({2: 3})
    assert _cell(shell, 2, "states") == "3"


@pytest.mark.gui
@_needs_qt
def test_a_click_on_a_header_sorts_the_view_and_a_second_click_reverses_it(
    shell, qtbot, tmp_path
) -> None:
    from pyqtgraph.Qt import QtCore

    from tether.gui.molecule_list import COLUMNS

    project, keys = _store(tmp_path, n=6)
    assert shell.load_project(project.path) is not None
    view = shell.molecule_view
    header = shell.molecule_list.horizontalHeader()
    column = [c.key for c in COLUMNS].index("mean_e")

    def click() -> None:
        x = header.sectionViewportPosition(column) + 5
        qtbot.mouseClick(
            header.viewport(), QtCore.Qt.MouseButton.LeftButton, pos=QtCore.QPoint(x, 5)
        )

    means = [view.values(row).mean_e for row in range(6)]
    click()
    assert view.sort_key == ("mean_e", False)
    assert view.shown_order() == sorted(range(6), key=lambda r: means[r])
    assert header.sortIndicatorSection() == column
    assert header.sortIndicatorOrder() == QtCore.Qt.SortOrder.AscendingOrder
    assert view.order_text() == "sorted by Mean E, low to high"
    assert view.order_bar.isVisibleTo(shell.window)
    assert shell.status_message == (
        "Molecule list sorted by Mean E, low to high; Next and Previous follow this order"
    )
    click()
    assert view.sort_key == ("mean_e", True)
    assert view.shown_order() == sorted(range(6), key=lambda r: -means[r])
    assert header.sortIndicatorOrder() == QtCore.Qt.SortOrder.DescendingOrder

    assert view.ranker_order_button.isEnabled()
    view.ranker_order_button.click()
    assert view.sort_key is None
    assert view.shown_order() == list(range(6))
    assert not view.ranker_order_button.isEnabled()
    assert not view.order_bar.isVisibleTo(shell.window)
    assert header.sortIndicatorSection() == -1
    assert shell.status_message == (
        "Molecule list in file order; Next and Previous follow this order"
    )


@pytest.mark.gui
@_needs_qt
def test_an_empty_cell_sorts_last_and_ties_keep_the_stored_order(qapp) -> None:
    from tether.gui.molecule_list import MoleculeListView
    from tether.services.curation import UNDECIDED, MoleculeState

    view = MoleculeListView()
    try:
        names = ["mol-10", "mol-2", "mol-3", "mol-1"]
        states = [MoleculeState(i, f"k{i}", "m", UNDECIDED) for i in range(4)]
        view.populate(names, states, [0.5, None, 0.5, 0.9])
        view.sort_by("score")
        assert view.shown_order() == [0, 2, 3, 1]  # the tie keeps 0 before 2; None last
        view.sort_by("score", descending=True)
        assert view.shown_order() == [3, 0, 2, 1]  # None still last
        view.sort_by("name")
        assert view.shown_order() == [3, 1, 2, 0]  # mol-2 before mol-10
    finally:
        view.close()
        # With no parent the bar is a window, and its button would keep the focus (#2190).
        view.order_bar.close()
        view.order_bar.deleteLater()
        view.table.deleteLater()


@pytest.mark.gui
@_needs_qt
def test_sorting_never_changes_the_stored_order_or_the_store(shell, qtbot, tmp_path) -> None:
    import hashlib

    pytest.importorskip("sklearn")
    from test_services_ranking import ranked_store
    from tether.project.labels import curation_labels

    project, _ = ranked_store(tmp_path, movies=2, per_movie=12, labeled=4)
    assert shell.load_project(project.path) is not None
    qtbot.waitUntil(lambda: not shell.ranker_busy, timeout=20000)
    view = shell.molecule_view

    def snapshot():
        fit = shell._presort_fit
        return (
            hashlib.sha256(open(project.path, "rb").read()).hexdigest(),
            curation_labels(project.path),
            shell.list_store_rows,
            dict(fit.rank_by_row),
            dict(fit.score_by_row),
            shell.recommended_store_rows,
            view.recommended_rows,
            sorted(shell.model_sessions),
            view.scores,
        )

    before = snapshot()
    assert shell._presort_fit is not None
    assert view.order_text() == "in ranker order"
    for key in ("score", "mean_e", "decision", "name"):
        view.sort_by(key, descending=True)
        assert view.sort_key == (key, True)
        assert snapshot() == before
    view.reset_order()
    assert view.shown_order() == list(range(len(shell._traces)))
    assert snapshot() == before
    assert view.order_text() == "in ranker order"


@pytest.mark.gui
@_needs_qt
def test_next_and_previous_follow_the_shown_order_and_the_status_names_it(
    shell, qtbot, tmp_path
) -> None:
    from tether.gui.curation import Command, CurationAction

    project, keys = _store(tmp_path, n=5)
    assert shell.load_project(project.path) is not None
    view = shell.molecule_view
    view.sort_by("name", descending=True)  # mol-4, mol-3, ..., mol-0
    shell.molecule_list.setCurrentRow(4)
    assert shell.status_message == "Molecule mol-4 (1/5, sorted by Name, Z to A)"

    shell.controller.dispatch(Command(CurationAction.NEXT))
    assert shell.molecule_list.currentRow() == 3
    assert shell.status_message == "Molecule mol-3 (2/5, sorted by Name, Z to A)"
    shell.controller.dispatch(Command(CurationAction.PREV))
    assert shell.molecule_list.currentRow() == 4
    # The arrow keys of the table walk the same order.
    _press(qtbot, shell, "Key_Down")
    assert shell.molecule_list.currentRow() == 3

    # The advance after a decision goes to the next shown row in this order, too.
    assert shell.advance_after_curation
    shell.controller.dispatch(Command(CurationAction.ACCEPT))
    assert shell.molecule_list.currentRow() == 2
    # "Next undecided" searches in this order and wraps to the top of it.
    shell.molecule_list.setCurrentRow(0)
    assert shell.select_next_undecided() == 4

    view.reset_order()
    shell.molecule_list.setCurrentRow(1)
    assert shell.status_message == "Molecule mol-1 (2/5)"
    shell.controller.dispatch(Command(CurationAction.NEXT))
    assert shell.molecule_list.currentRow() == 2


@pytest.mark.gui
@_needs_qt
def test_the_filter_and_the_state_marks_work_in_a_sorted_table(shell, qtbot, tmp_path) -> None:
    from tether.gui.molecule_list import STATE_SHAPES

    project, keys = _store(tmp_path, n=6)
    project.accept(keys[1])
    project.accept(keys[4])
    project.reject(keys[2])
    assert shell.load_project(project.path) is not None
    view = shell.molecule_view
    view.sort_by("name", descending=True)
    view.set_filter("accepted")
    assert _table_names(shell) == ["mol-4", "mol-1"]
    assert _shown_rows(shell) == [1, 4]
    shell.molecule_list.setCurrentRow(4)
    _press(qtbot, shell, "Key_Down")
    assert shell.molecule_list.currentRow() == 1
    _press(qtbot, shell, "Key_Down")  # the last shown row in this order: it stays
    assert shell.molecule_list.currentRow() == 1

    view.set_filter("all")
    # Each row keeps the mark of its state (#617): one icon per state, shape differs.
    icons = {view.state(r).curation: shell.molecule_list.item(r).icon() for r in range(6)}
    assert len(icons) == 3 and all(not icon.isNull() for icon in icons.values())
    assert len(set(STATE_SHAPES.values())) == 3
    # A decision in a sorted table updates its row where it stands: the table does not shift.
    order = view.shown_order()
    shell.molecule_list.setCurrentRow(0)
    _press(qtbot, shell, "Key_Space")
    assert _cell(shell, 0, "decision") == "Accepted"
    assert view.shown_order() == order


@pytest.mark.gui
@_needs_qt
def test_the_keyboard_changes_the_sort_column_and_its_direction(shell, qtbot, tmp_path) -> None:
    """The arrow keys with Shift sort the focused table, and never curate or move (#2141)."""
    from pyqtgraph.Qt import QtCore

    project, _keys = _store(tmp_path, n=5)
    assert shell.load_project(project.path) is not None
    view, table = shell.molecule_view, shell.molecule_list
    view.set_columns_shown(["name", "mean_e", "total_intensity"])
    table.setCurrentRow(2)
    table.setFocus()
    history = list(shell.controller.history)
    keypad = QtCore.Qt.KeyboardModifier.KeypadModifier  # macOS sets it on each arrow key

    def press(name: str, extra=QtCore.Qt.KeyboardModifier.NoModifier):
        modifiers = QtCore.Qt.KeyboardModifier.ShiftModifier | extra
        qtbot.keyClick(table, getattr(QtCore.Qt.Key, name), modifiers)
        return view.sort_key

    means = [view.values(row).mean_e for row in range(5)]
    up = sorted(range(5), key=means.__getitem__)

    assert view.sort_key is None
    assert press("Key_Right") == ("name", False)  # no sort yet: the first column
    assert press("Key_Right") == ("mean_e", False)
    assert view.shown_order() == up
    assert press("Key_Down") == ("mean_e", True)
    assert view.shown_order() == up[::-1]
    assert view.order_label.text() == "Order: sorted by Mean E, high to low"
    assert shell.status_message == (
        "Molecule list sorted by Mean E, high to low; Next and Previous follow this order"
    )
    assert press("Key_Up", keypad) == ("mean_e", False)
    assert press("Key_Right") == ("total_intensity", False)  # past the hidden columns
    assert press("Key_Right", keypad) == ("name", False)  # after the last, the first again
    assert press("Key_Left") == ("total_intensity", False)

    view.reset_order()
    assert press("Key_Left") == ("total_intensity", False)  # no sort: the last column
    view.reset_order()
    assert press("Key_Down") == ("name", True)

    # The selected molecule stays selected, and no curation command ran.
    assert table.currentRow() == 2
    assert shell.controller.history == history


@pytest.mark.gui
@_needs_qt
def test_go_to_molecule_takes_a_number_or_a_name(shell, qtbot, tmp_path) -> None:
    from pyqtgraph.Qt import QtCore

    project, keys = _store(tmp_path, n=12)
    project.accept(keys[11])
    assert shell.load_project(project.path) is not None
    field = shell.molecule_view.go_to_field
    assert field.isEnabled()

    field.setText("7")
    qtbot.keyClick(field, QtCore.Qt.Key.Key_Return)
    assert shell.molecule_list.currentRow() == 7
    assert shell.go_to_molecule("MOL-3") == 3  # a name, whatever its case
    assert shell.go_to_molecule("mol-1") == 1  # an exact name before a part of one

    # A molecule the filter hides is shown by showing all molecules first.
    shell.molecule_view.set_filter("undecided")
    assert not shell.molecule_view.shown(11)
    assert shell.go_to_molecule("11") == 11
    assert shell.molecule_view.filter_key == "all"
    assert shell.status_message.endswith("; the filter now shows all molecules")

    assert shell.go_to_molecule("mol-99") is None
    assert shell.status_message == "Go to molecule: no molecule has the name or id 'mol-99'"
    assert shell.molecule_list.currentRow() == 11


@pytest.mark.gui
@_needs_qt
def test_go_to_molecule_takes_an_id_of_the_exported_table(shell, tmp_path) -> None:
    from tether.imaging.extract import read_molecules

    project, keys = _store(tmp_path, n=6)
    ids = [value.decode() for value in read_molecules(project.path)["molecule_id"]]
    assert shell.load_project(project.path) is not None

    assert shell.go_to_molecule(keys[4]) == 4  # a molecule_key
    assert shell.go_to_molecule(ids[2]) == 2  # a molecule_id
    assert shell.go_to_molecule(f" {ids[5].upper()} ") == 5  # whatever its case or spaces
    assert shell.go_to_molecule(ids[1][:-1]) is None  # a part of an id names nothing

    # In another list order the id still selects its own molecule.
    shell._apply_list_order([5, 4, 3, 2, 1, 0])
    row = shell.go_to_molecule(ids[1])
    assert shell.list_store_rows[row] == 1
    assert shell.molecule_list.currentRow() == row


@pytest.mark.gui
@_needs_qt
def test_go_to_molecule_reports_a_project_it_cannot_read(shell, tmp_path, monkeypatch) -> None:
    import tether.gui.shell as shell_module

    project, _keys = _store(tmp_path, n=2)
    assert shell.load_project(project.path) is not None

    def fail(_path, _keys):
        raise OSError("the drive is gone")

    monkeypatch.setattr(shell_module, "stored_rows", fail)
    assert shell.go_to_molecule("mol-" + "0" * 32) is None
    assert shell.status_message == "Go to molecule failed: the drive is gone"


@pytest.mark.gui
@_needs_qt
def test_the_shown_columns_and_their_widths_are_kept_for_the_next_launch(
    qapp, qtbot, tmp_path
) -> None:
    from tether.gui import preferences
    from tether.gui.molecule_list import DEFAULT_COLUMNS
    from tether.gui.shell import TetherShell

    prefs = tmp_path / "preferences.json"
    first = TetherShell(preferences_file=prefs)
    qtbot.addWidget(first.window)
    view = first.molecule_view
    assert view.shown_columns() == DEFAULT_COLUMNS
    assert preferences.molecule_columns(prefs) is None  # nothing stored until a change

    actions = {a.text(): a for a in view.columns_button.menu().actions()}
    assert not actions["Name"].isEnabled()  # the name column always shows
    actions["Bleach frame"].trigger()
    actions["Tags"].trigger()
    first.molecule_list.setColumnWidth(2, 140)  # Category
    qtbot.waitUntil(lambda: (preferences.molecule_columns(prefs) or [()])[0] != (), timeout=3000)
    qtbot.waitUntil(
        lambda: preferences.molecule_columns(prefs).widths.get("category") == 140, timeout=3000
    )
    stored = preferences.molecule_columns(prefs)
    assert stored.shown == ("name", "decision", "category", "mean_e", "bleach", "score")
    first.close()

    second = TetherShell(preferences_file=prefs)
    qtbot.addWidget(second.window)
    try:
        assert second.molecule_view.shown_columns() == stored.shown
        assert second.molecule_list.columnWidth(2) == 140
    finally:
        second.close()


def test_the_stored_columns_read_each_value_on_its_own(tmp_path) -> None:
    import json

    from tether.gui import preferences

    prefs = tmp_path / "preferences.json"
    assert preferences.molecule_columns(prefs) is None
    preferences.record_molecule_columns(["name", "score", "name"], {"score": 90}, prefs)
    assert preferences.molecule_columns(prefs) == preferences.StoredColumns(
        ("name", "score"), {"score": 90}
    )
    with pytest.raises(ValueError):
        preferences.record_molecule_columns(["name"], {"name": 0}, prefs)
    with pytest.raises(ValueError):
        preferences.record_molecule_columns([""], {}, prefs)

    data = json.loads(prefs.read_text(encoding="utf-8"))
    data["molecule_columns"] = {"shown": ["name", "tags"], "widths": {"tags": True, "name": 5}}
    prefs.write_text(json.dumps(data), encoding="utf-8")
    assert preferences.molecule_columns(prefs) == preferences.StoredColumns(
        ("name", "tags"), {"name": 5}
    )
    data["molecule_columns"] = {"shown": "name"}
    prefs.write_text(json.dumps(data), encoding="utf-8")
    assert preferences.molecule_columns(prefs) is None


@pytest.mark.gui
@_needs_qt
def test_five_thousand_molecules_read_no_file_and_compute_values_lazily(shell, monkeypatch) -> None:
    import h5py

    import tether.gui.molecule_list as molecule_list
    from tether.gui.trace_dock import TraceView
    from tether.project.perf import PER_TRACE_LATENCY_BUDGET_S, min_runtime
    from tether.services.curation import CURATION_STATES, MoleculeState

    n = 5000
    rng = np.random.default_rng(11)
    traces = [
        TraceView(
            donor=rng.uniform(400, 800, 200),
            acceptor=rng.uniform(200, 600, 200),
            molecule_key=f"k{i}",
        )
        for i in range(n)
    ]
    states = [
        MoleculeState(i, f"k{i}", f"movie-{i % 10}", CURATION_STATES[i % 3], f"c{i % 4}")
        for i in range(n)
    ]
    shell.window.show()
    shell.set_section("curate")
    shell.window.resize(1400, 1000)  # a table tall enough to draw some rows
    # The Browser shows once molecules are loaded (#1931): give the table its height first.
    shell.set_molecules(traces[:1], states[:1])
    shell.window.grab()
    shell.molecule_view.set_columns_shown(["name", "mean_e"])  # a value column in view
    computed: list[str] = []
    real = molecule_list.trace_values
    monkeypatch.setattr(
        molecule_list,
        "trace_values",
        lambda trace: computed.append(trace.molecule_key) or real(trace),
    )
    opened: list[object] = []
    real_file = h5py.File
    monkeypatch.setattr(h5py, "File", lambda *a, **k: opened.append(a) or real_file(*a, **k))

    shell.set_molecules(traces, states)
    table = shell.molecule_list
    table.viewport().grab()
    for row in range(0, n, 997):  # scroll through the table
        table.setCurrentRow(row)
        table.viewport().grab()
    shown_rows = table.viewport().height() // table.verticalHeader().defaultSectionSize() + 2
    # Only the rows drawn are computed, each once.
    assert 0 < len(computed) <= 6 * shown_rows
    assert len(set(computed)) == len(computed)
    assert opened == []

    # A sort by a value is one batch: every value once, and a second sort computes none.
    # The first sort is timed as the best of five, because one sample can include time in
    # which other test workers had the processor (#2325: 1.2 s on a busy Windows runner).
    # Each of the five starts from traces with no computed value. The stored order comes back
    # before the fill, since a fill with a sort on sorts the new rows itself.
    first_sorts = []
    for _ in range(5):
        shell.molecule_view.reset_order()
        shell.set_molecules(traces, states)
        computed.clear()
        first_sorts.append(min_runtime(lambda: shell.molecule_view.sort_by("mean_e"), repeats=1))
        assert n - shown_rows <= len(computed) <= n  # the sort did the work it is timed for
        assert len(set(computed)) == len(computed)
    sorted_once = min(first_sorts)
    computed.clear()
    again = min_runtime(lambda: shell.molecule_view.sort_by("mean_e", descending=True), repeats=3)
    assert computed == []
    assert opened == []
    assert sorted_once < 10 * PER_TRACE_LATENCY_BUDGET_S, f"a sort took {sorted_once:.3f} s"
    assert again < 10 * PER_TRACE_LATENCY_BUDGET_S, f"a sort took {again:.3f} s"
    # One step in the sorted table stays within the budget of one render and navigate.
    cursor = {"row": 0}

    def step() -> None:
        cursor["row"] = shell.molecule_view.shown_from(cursor["row"], 1) or 0
        table.setCurrentRow(cursor["row"])
        table.viewport().grab()

    per_step = min_runtime(step, repeats=12)
    assert per_step < PER_TRACE_LATENCY_BUDGET_S, f"one step took {per_step * 1000:.1f} ms"


@pytest.mark.gui
@_needs_qt
def test_a_window_edit_and_its_undo_update_the_window_values(shell, qtbot, tmp_path) -> None:
    from tether.gui.molecule_list import trace_values

    project, keys = _store(tmp_path, n=3, t=12)
    assert shell.load_project(project.path) is not None
    view = shell.molecule_view
    shell.molecule_list.setCurrentRow(0)
    assert _cell(shell, 0, "window") == "12"
    before = _cell(shell, 0, "mean_e")

    _press(qtbot, shell, "Key_BracketLeft")  # the end of the window, one frame earlier
    assert _cell(shell, 0, "window") == "11"
    assert view.values(0) == trace_values(shell._traces[0])
    assert view.values(0).window == 11
    shell.undo()
    assert _cell(shell, 0, "window") == "12"
    assert _cell(shell, 0, "mean_e") == before


@pytest.mark.gui
@_needs_qt
@pytest.mark.parametrize("key", ["Key_Space", "Key_Return", "Key_Enter"])
@pytest.mark.parametrize("button", ["columns_button", "ranker_order_button"])
def test_a_focused_list_button_keeps_its_keys_and_never_curates(
    shell, qtbot, tmp_path, monkeypatch, button, key
) -> None:
    """Space and Enter on **Columns** or **Ranker order** press the button (#832, #1928)."""
    from pyqtgraph.Qt import QtCore, QtWidgets

    from tether.gui.curation import CurationController

    project, keys = _store(tmp_path, n=4)
    assert shell.load_project(project.path) is not None
    view = shell.molecule_view
    shell.molecule_list.setCurrentRow(1)
    view.sort_by("mean_e", descending=True)
    dispatched: list[object] = []
    monkeypatch.setattr(
        CurationController, "dispatch", lambda self, command: dispatched.append(command)
    )
    opened: list[bool] = []
    menu = view.columns_button.menu()

    def close_the_menu() -> None:
        opened.append(QtWidgets.QApplication.activePopupWidget() is menu)
        menu.close()

    menu.aboutToShow.connect(lambda: QtCore.QTimer.singleShot(0, close_the_menu))
    widget = getattr(view, button)
    assert widget.isEnabled()
    widget.setFocus()

    qtbot.keyClick(widget, getattr(QtCore.Qt.Key, key))
    if button == "columns_button":
        qtbot.waitUntil(lambda: bool(opened), timeout=3000)

    assert dispatched == []
    assert project.curation_label(keys[1]) == 0
    if button == "columns_button":
        assert opened == [True]
        assert view.sort_key == ("mean_e", True)
    else:
        assert opened == []
        assert view.sort_key is None


@pytest.mark.gui
@_needs_qt
def test_a_hidden_column_keeps_its_width_for_the_next_launch(qapp, qtbot, tmp_path) -> None:
    from tether.gui import preferences
    from tether.gui.molecule_list import COLUMNS
    from tether.gui.shell import TetherShell

    tags = next(i for i, column in enumerate(COLUMNS) if column.key == "tags")
    prefs = tmp_path / "preferences.json"
    first = TetherShell(preferences_file=prefs)
    qtbot.addWidget(first.window)
    first.molecule_list.setColumnWidth(tags, 150)
    qtbot.waitUntil(
        lambda: (
            (preferences.molecule_columns(prefs) or preferences.StoredColumns((), {})).widths.get(
                "tags"
            )
            == 150
        ),
        timeout=3000,
    )
    first.molecule_view.set_columns_shown(("name", "decision", "score"))
    stored = preferences.molecule_columns(prefs)
    assert stored.shown == ("name", "decision", "score")
    assert stored.widths["tags"] == 150
    first.close()

    second = TetherShell(preferences_file=prefs)
    qtbot.addWidget(second.window)
    try:
        assert second.molecule_list.isColumnHidden(tags)
        second.molecule_view.set_columns_shown(("name", "decision", "tags", "score"))
        assert second.molecule_list.columnWidth(tags) == 150
        assert preferences.molecule_columns(prefs).widths["tags"] == 150
    finally:
        second.close()


# --- the States column after a fit (#1972) ---------------------------------------------


def test_state_counts_count_the_distinct_states_of_each_stored_path() -> None:
    from tether.gui.molecule_list import state_counts
    from tether.idealize import NO_STATE

    x = NO_STATE
    paths = np.array(
        [
            [x, 0, 0, 1, 1, x],  # two states inside the window
            [2, 2, 2, 2, 2, 2],  # one state
            [0, 1, 2, 1, 0, 2],  # three
            [x, x, x, x, x, x],  # none: an empty cell, never a zero
            [0, 0, 0, 0, 0, 0],  # a key the model holds twice: which path it is, is a guess
            [1, 1, 1, 1, 1, 1],
        ]
    )
    model_keys = ["a", "b", "c", "d", "dup", "dup"]
    # The list shows the rows in its own order, with a row the model did not fit.
    counts = state_counts(["c", "unfitted", "a", "b", "d", "dup", None], model_keys, paths)
    assert counts == {0: 3, 2: 2, 3: 1}
    # Two list rows share a key the model holds once (its rejected twin was not fitted): the
    # key cannot say which row the path is, so neither row gets the count.
    twins = state_counts(["a", "b", "a"], model_keys, paths)
    assert twins == {1: 1}
    with pytest.raises(ValueError, match="one row per model key"):
        state_counts(["a"], ["a", "b"], paths[:1])


@_needs_qt
def test_new_rows_take_their_state_counts_and_the_sort_that_is_on(qapp) -> None:
    from tether.gui.molecule_list import MoleculeListView

    view = MoleculeListView()
    try:
        view.populate(["a", "b", "c"], [])
        assert view.state_counts == (None, None, None)
        view.set_state_counts({0: 3, 2: 1})
        assert view.state_counts == (3, None, 1)
        view.sort_by("states")
        assert view.shown_order() == [2, 0, 1]
        # The same molecules in another order: the sort that is on reads the counts given.
        view.populate(["b", "a", "c"], [], n_states=[None, 3, 1])
        assert view.state_counts == (None, 3, 1)
        assert view.shown_order() == [2, 1, 0]
        # A populate that gives none, as a project that opens does, leaves the column empty.
        view.populate(["a", "b", "c"], [])
        assert view.state_counts == (None, None, None)
    finally:
        view.close()
        # With no parent the bar is a window, and its button would keep the focus (#2190).
        view.order_bar.close()
        view.order_bar.deleteLater()
        view.table.deleteLater()
        view.progress_row.deleteLater()


@pytest.mark.gui
@_needs_qt
def test_a_reorder_of_the_list_keeps_each_molecules_state_count(
    shell, qtbot, tmp_path, monkeypatch
) -> None:
    pytest.importorskip("sklearn")
    import test_shell_idealize_project as fits
    from test_services_ranking import ranked_store
    from tether.gui.idealize_project import ProjectFit
    from tether.services import idealize as service

    class Sidecar(fits._Sidecar):
        """Every second molecule of the fit visits both states; the others visit one."""

        def __call__(self, *args, **kwargs):
            result = super().__call__(*args, **kwargs)
            low, high = result.model.means[0], result.model.means[-1]
            result.model.idealized[::2, : result.model.idealized.shape[1] // 2] = low
            assert low != high
            return result

    monkeypatch.setattr(service, "_runner", Sidecar())
    monkeypatch.setattr(service, "_probe", lambda _s: fits.ProbeResult(True, "fake"))
    monkeypatch.setattr(service, "sidecar_problem", lambda *_args: None)

    project, keys = ranked_store(tmp_path, movies=1)
    assert shell.load_project(project.path) is not None
    qtbot.waitUntil(lambda: not shell.ranker_busy, timeout=20000)
    ranked = shell.list_store_rows
    assert list(ranked) != sorted(ranked)  # the ranker did reorder
    assert shell.idealize_project(ProjectFit(nstates=2))
    fits._wait_for_the_fit(shell, qtbot)

    def shown() -> dict[str, str]:
        rows = range(shell.molecule_list.count())
        return {shell._traces[row].molecule_key: _cell(shell, row, "states") for row in rows}

    after_fit = shown()
    # The fit holds the accepted molecules alone: the rest have an empty cell, never a zero.
    fitted = {key for key in keys if project.curation_label(key) == 1}
    assert {key for key, text in after_fit.items() if text} == fitted
    assert set(after_fit.values()) == {"", "1", "2"}

    shell.file_order_box.setChecked(True)
    assert list(shell.list_store_rows) == sorted(ranked)
    assert shown() == after_fit
    shell.file_order_box.setChecked(False)
    assert shell.list_store_rows == ranked
    assert shown() == after_fit
