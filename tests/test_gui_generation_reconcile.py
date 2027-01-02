# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""The reconciliation page of a new trace generation, in the application (#923).

The page lists the carried, new and lost molecules of each movie extracted again, filters
to the carried ones, confirms them one by one or as a group, and opens a molecule in the
trace view. The Qt-free lists and the confirmation are covered by
``tests/test_generation_reconcile.py``; this module drives the page headless with
``pytest-qt``, first alone and then through the shell's Curation menu.
"""

from __future__ import annotations

import importlib.util

import pytest

pytest.importorskip("numpy")
pytest.importorskip("scipy")
pytest.importorskip("skimage")
pytest.importorskip("h5py")
pytest.importorskip("tifffile")

_HAS_QT = all(importlib.util.find_spec(m) is not None for m in ("pyqtgraph", "PySide6"))
pytestmark = [
    pytest.mark.gui,
    pytest.mark.skipif(not _HAS_QT, reason="pyqtgraph/PySide6 not installed"),
]

from _generation_store import LOW, T0, first_generation, reextract  # noqa: E402
from tether.io.generations import carried_molecule_keys  # noqa: E402
from tether.project import generation_reconcile as gr  # noqa: E402


def _row_texts(page, key):
    for item in page._items():  # noqa: SLF001 - the rows the tree shows
        if page._data(item)[1] == key:  # noqa: SLF001
            return [item.text(c) for c in range(item.columnCount())]
    raise AssertionError(f"no row for {key}")


@pytest.fixture
def reextracted(tmp_path):
    project, movie, stayed, moved = first_generation(tmp_path)
    reextract(project, movie, LOW)
    return project, stayed, moved


def test_the_page_lists_the_three_groups_and_filters_to_the_carried(qapp, qtbot, reextracted):
    from tether.gui.generation_reconcile import GenerationReconcilePage

    project, stayed, moved = reextracted
    confirmed, opened = [], []

    def confirm(keys):
        confirmed.append(list(keys))
        return gr.confirm_carried(project, keys, labeler="reviewer")

    page = GenerationReconcilePage(
        gr.reconcile_project(project),
        confirm=confirm,
        open_molecule=lambda key: opened.append(key) or True,
        reload=lambda: gr.reconcile_project(project),
    )
    qtbot.addWidget(page.dialog)
    page.show()

    rec = page.reconciliations[0]
    new_keys = [m.molecule_key for m in rec.new]
    assert page.shown_keys("carried") == [stayed]
    assert page.shown_keys("new") == new_keys
    assert page.shown_keys("lost") == [moved]
    carried_row = _row_texts(page, stayed)
    assert carried_row[1:4] == ["accepted", "folded", "original, " + T0[:16].replace("T", " ")]
    assert carried_row[4] == "carried; waiting for confirmation"
    assert _row_texts(page, moved)[1] == "rejected"
    assert "1 carried (1 waiting for confirmation), 2 new, 1 lost" in page._summary.text()  # noqa: SLF001

    page.carried_only.setChecked(True)
    assert page.shown_keys() == [stayed]
    page.carried_only.setChecked(False)
    assert len(page.shown_keys()) == 4

    # A lost molecule is not in the trace view; a new one opens.
    page.select_keys([moved])
    assert not page.open_selected() and opened == []
    assert "lost molecule" in page.status_text
    page.select_keys([new_keys[0]])
    assert page.open_selected() and opened == [new_keys[0]]

    # Confirm selected takes only the carried molecules that wait.
    page.select_keys([stayed, new_keys[0]])
    result = page.confirm_selected()
    assert confirmed == [[stayed]] and result.confirmed == (stayed,)
    assert carried_molecule_keys(project) == set()
    assert _row_texts(page, stayed)[4].startswith("confirmed by reviewer, ")
    assert page.waiting_keys() == []
    assert page.confirm_all() is None and confirmed == [[stayed]]


def test_confirm_all_confirms_every_waiting_molecule(qapp, qtbot, reextracted) -> None:
    from tether.gui.generation_reconcile import GenerationReconcilePage

    project, stayed, _moved = reextracted
    page = GenerationReconcilePage(
        gr.reconcile_project(project),
        confirm=lambda keys: gr.confirm_carried(project, keys, labeler="group"),
        open_molecule=lambda _key: True,
    )
    qtbot.addWidget(page.dialog)
    assert page.waiting_keys() == [stayed]
    assert page.confirm_all().confirmed == (stayed,)
    assert carried_molecule_keys(project) == set()


@pytest.fixture
def shell(qapp, qtbot):
    from tether.gui.shell import TetherShell

    s = TetherShell()
    qtbot.addWidget(s.window)
    yield s
    s.close()


def test_the_curation_menu_opens_the_page_and_the_shell_writes_the_confirmation(
    shell, reextracted
) -> None:
    project, stayed, _moved = reextracted
    assert shell.show_generation_reconcile() is None  # no project is open
    assert shell.load_project(project) is not None
    shell._act_reconcile_generation.trigger()  # noqa: SLF001 - Curation menu entry
    page = shell.generation_page
    assert page is not None and page.dialog.isVisible()
    assert page.shown_keys("carried") == [stayed]

    # Open selects the molecule in the trace view.
    shell.molecule_list.setCurrentRow(-1)
    page.select_keys([stayed])
    assert page.open_selected()
    row = shell.molecule_list.currentRow()
    assert shell._traces[row].molecule_key == stayed  # noqa: SLF001

    # The shell confirms under its session lock, and the page reads the lists again.
    page.select_keys([stayed])
    assert page.confirm_selected().confirmed == (stayed,)
    assert carried_molecule_keys(project) == set()
    assert page.waiting_keys() == []

    # Closing the project closes the page.
    assert shell.close_project()
    assert shell.generation_page is None


def test_a_reject_in_the_trace_view_updates_the_open_page(shell, qtbot, reextracted) -> None:
    from pyqtgraph.Qt import QtCore

    project, stayed, _moved = reextracted
    assert shell.load_project(project) is not None
    page = shell.show_generation_reconcile()
    assert page.waiting_keys() == [stayed]
    page.select_keys([stayed])
    assert page.open_selected()

    qtbot.keyClick(shell.molecule_list, QtCore.Qt.Key.Key_Backspace)  # reject
    shell.refresh_readiness()  # what the write's debounce timer runs

    assert page.waiting_keys() == []
    assert _row_texts(page, stayed)[1] == "rejected"


def test_a_read_only_shell_refuses_the_confirmation(shell, reextracted, monkeypatch) -> None:
    project, stayed, _moved = reextracted
    assert shell.load_project(project) is not None
    page = shell.show_generation_reconcile()
    monkeypatch.setattr(shell, "_curation_project", None)
    monkeypatch.setattr(shell, "_refresh_project_lock", lambda: None)
    page.select_keys([stayed])
    assert page.confirm_selected() is None
    assert "Nothing was confirmed" in page.status_text
    assert carried_molecule_keys(project) == {stayed}


MOVIE = "mov-3f2b8c1e-5a47-4d19-9e60-7c1d2b8a4f35"


def _molecule(number, *, confirmed=()):
    done = f"key-{number:04d}" in confirmed
    return gr.ReconciledMolecule(
        group="carried",
        molecule_key=f"key-{number:04d}",
        molecule_id=f"mol-{number}",
        donor_xy=(1.0, 1.0),
        curation_label=1,
        category="folded",
        analysis_window=(0, 0),
        labeler="original",
        labelled_utc=T0,
        confirmed_by="reviewer" if done else "",
        confirmed_utc=T0 if done else "",
        confirmed=done,
    )


@pytest.fixture
def long_page(qapp, qtbot):
    """A shown page with 60 waiting molecules, whose confirmation is kept in memory."""
    from tether.gui.generation_reconcile import GenerationReconcilePage

    done: set[str] = set()

    def read():
        carried = tuple(_molecule(n, confirmed=done) for n in range(60))
        return [gr.GenerationReconciliation(MOVIE, 2, 1, carried=carried)]

    def confirm(keys):
        done.update(keys)
        return gr.ConfirmResult(confirmed=tuple(keys), labeler="reviewer")

    page = GenerationReconcilePage(
        read(), confirm=confirm, open_molecule=lambda _key: True, reload=read
    )
    qtbot.addWidget(page.dialog)
    with qtbot.waitExposed(page.dialog):
        page.show()
    return page


def _current_key(page):
    item = page.tree.currentItem()
    return None if item is None else page._data(item)[1]  # noqa: SLF001


def _selected(page):
    return [page._data(i)[1] for i in page.selected_items()]  # noqa: SLF001


def test_the_mark_is_in_view_at_the_first_size(long_page) -> None:
    tree = long_page.tree
    mark = long_page.COLUMNS.index("Mark")
    header = tree.header()
    assert header.sectionViewportPosition(mark) >= 0
    right = header.sectionViewportPosition(mark) + header.sectionSize(mark)
    assert right <= tree.viewport().width()
    assert header.sectionSize(mark) >= tree.sizeHintForColumn(mark)  # its text is whole

    # The line of the movie goes across the columns, and a tooltip has it too.
    movie = tree.topLevelItem(0)
    assert movie.isFirstColumnSpanned()
    assert movie.text(0) == movie.toolTip(0) == f"{MOVIE}: generation 2 against 1"
    assert tree.fontMetrics().horizontalAdvance(movie.text(0)) < tree.viewport().width()


def test_confirm_selected_keeps_the_place_and_goes_to_the_next_waiting(long_page) -> None:
    page, bar = long_page, long_page.tree.verticalScrollBar()
    bar.setValue(20)
    assert bar.value() == 20
    page.select_keys(["key-0022", "key-0024"])
    assert page.confirm_selected().confirmed == ("key-0022", "key-0024")
    assert bar.value() == 20
    assert _current_key(page) == "key-0025" and _selected(page) == []

    # The shell reads the lists again after each write: that keeps the place and a selection.
    page.set_reconciliations(page.reconciliations)
    assert bar.value() == 20
    assert _current_key(page) == "key-0025" and _selected(page) == []

    page.select_keys(["key-0030"])
    page.set_reconciliations(page.reconciliations)
    assert _selected(page) == ["key-0030"]

    # After the last row, the next one is the first that waits; it is scrolled into view.
    page.select_keys(["key-0059"])
    page.confirm_selected()
    assert _current_key(page) == "key-0000"
    row = page.tree.visualItemRect(page.tree.currentItem())
    assert page.tree.viewport().rect().contains(row.center())

    # When none waits, the last confirmed one is current.
    waiting = page.waiting_keys()
    page.select_keys(waiting)
    page.confirm_selected()
    assert page.waiting_keys() == [] and _current_key(page) == waiting[-1]


def test_a_double_click_confirms_only_the_selected_molecule(long_page, qtbot) -> None:
    from pyqtgraph.Qt import QtCore

    button, left = long_page._confirm_selected_button, QtCore.Qt.MouseButton.LeftButton  # noqa: SLF001
    long_page.select_keys(["key-0003"])
    qtbot.mouseClick(button, left)
    qtbot.mouseDClick(button, left)  # only the second press, so the release follows
    qtbot.mouseRelease(button, left)
    waiting = long_page.waiting_keys()
    assert "key-0003" not in waiting and len(waiting) == 59
    assert not button.isEnabled() and _current_key(long_page) == "key-0004"


def test_a_new_read_of_the_lists_keeps_a_closed_group_closed(long_page) -> None:
    movie = long_page.tree.topLevelItem(0)
    movie.child(1).setExpanded(False)
    long_page.set_reconciliations(long_page.reconciliations)
    movie = long_page.tree.topLevelItem(0)
    assert movie.isExpanded() and movie.child(0).isExpanded()
    assert not movie.child(1).isExpanded()
