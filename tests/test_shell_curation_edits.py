# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""Headless tests for persistent curation shortcuts (#359, PRD §7.3).

Read values from real ``.tether`` stores after each keystroke.
"""

from __future__ import annotations

import importlib.util

import numpy as np
import pytest

pytest.importorskip("h5py")

from test_trace_dock import (  # noqa: E402, PLC2701
    at_frame,
    drag_edge,
    every_move,  # noqa: F401 (a fixture)
    mouse,
    press_and_move,
)

_HAS_QT = all(importlib.util.find_spec(m) is not None for m in ("pyqtgraph", "PySide6"))
_needs_qt = pytest.mark.skipif(not _HAS_QT, reason="pyqtgraph/PySide6 not installed")

pytestmark = [pytest.mark.gui, _needs_qt]

#: Frames per seeded trace, and the frame where molecule 0's summed intensity bleaches.
N_FRAMES = 60
BLEACH = 37
#: Twelve categories, so classes 10-12 need the overflow picker.
CATEGORIES = [f"class {i}" for i in range(1, 13)]


def _project_fit(**choices):
    """A whole-project fit choice (#625), the default unless *choices* say otherwise."""
    from tether.gui.idealize_project import ProjectFit

    return ProjectFit(**choices)


def _no_model():
    """What a fake whole-project fit returns: a result that wrote no model."""
    from pathlib import Path as _Path

    from tether.services.idealize import IdealizeResult

    return IdealizeResult(project=_Path("fake.tether"))


def _store(tmp_path, *, windows=None):
    """A real ``.tether`` with three molecules and a 12-name category list.

    Molecule 0 bleaches in both channels at frame ``BLEACH`` (background-subtracted
    traces drop to zero there), so ``P`` has a step to find.
    """
    from _analysis_store import build_store_with_channels

    rng = np.random.default_rng(3)
    donor = rng.normal(600.0, 15.0, size=(3, N_FRAMES))
    acceptor = rng.normal(400.0, 15.0, size=(3, N_FRAMES))
    donor[0, BLEACH:] = rng.normal(0.0, 15.0, size=N_FRAMES - BLEACH)
    acceptor[0, BLEACH:] = rng.normal(0.0, 15.0, size=N_FRAMES - BLEACH)
    project, keys = build_store_with_channels(
        tmp_path, donor, acceptor, windows=windows, name="edits.tether"
    )
    project.sync_conditions()
    for condition_id in project.molecules_by_condition():
        project.set_category_list(condition_id, CATEGORIES)
    return project, keys


def _row(project, key):
    from tether.imaging.extract import read_molecules

    table = read_molecules(project.path)
    keys = [k.decode() if isinstance(k, bytes) else str(k) for k in table["molecule_key"]]
    return table[keys.index(key)]


def _category(project, key) -> str:
    value = _row(project, key)["category"]
    return value.decode() if isinstance(value, bytes) else str(value)


def _window(project, key) -> tuple[int, int]:
    window = _row(project, key)["analysis_window"]
    return int(window[0]), int(window[1])


@pytest.fixture
def shell(qapp, qtbot):
    from tether.gui.shell import TetherShell

    s = TetherShell(advance_after_curation=False)
    qtbot.addWidget(s.window)
    yield s
    s.close()


def _press(qtbot, shell, key_name: str) -> None:
    from pyqtgraph.Qt import QtCore

    qtbot.keyClick(shell.molecule_list, getattr(QtCore.Qt.Key, key_name))


def _loaded(shell, tmp_path, **kwargs):
    project, keys = _store(tmp_path, **kwargs)
    assert shell.load_project(project.path) is not None
    shell.molecule_list.setCurrentRow(0)
    return project, keys


# --- categories ------------------------------------------------------------------


@pytest.mark.parametrize(("key_name", "integer_class"), [("Key_1", 1), ("Key_4", 4), ("Key_9", 9)])
def test_number_key_stores_that_class_of_the_condition_list(
    shell, qtbot, tmp_path, key_name, integer_class
) -> None:
    project, keys = _loaded(shell, tmp_path)

    _press(qtbot, shell, key_name)

    assert _category(project, keys[0]) == CATEGORIES[integer_class - 1]
    assert _category(project, keys[1]) == ""
    assert shell.molecule_list.currentRow() == 0
    assert shell.status_message.startswith(f"Category {integer_class} (")


def test_zero_clears_the_category_back_to_uncategorized(shell, qtbot, tmp_path) -> None:
    project, keys = _loaded(shell, tmp_path)
    _press(qtbot, shell, "Key_2")
    assert _category(project, keys[0]) == "class 2"

    _press(qtbot, shell, "Key_0")

    assert _category(project, keys[0]) == ""
    assert shell.status_message.startswith("Category cleared")


def test_overflow_picker_offers_and_stores_classes_beyond_nine(
    shell, tmp_path, monkeypatch
) -> None:
    from tether.gui import shell as shell_mod

    project, keys = _loaded(shell, tmp_path)
    offered = []

    def choose_eleven(picker):
        offered.append(picker.overflow_classes)
        return 11

    monkeypatch.setattr(shell_mod.OverflowCategoryPicker, "exec", choose_eleven)
    shell.show_overflow_picker()

    assert offered == [[10, 11, 12]]
    assert _category(project, keys[0]) == "class 11"


def test_overflow_picker_lists_the_selected_molecules_condition(shell, tmp_path) -> None:
    from pyqtgraph.Qt import QtWidgets

    from tether.gui.shell import OverflowCategoryPicker

    _loaded(shell, tmp_path)
    # The picker reads the project's list for the molecule, not the constructor default.
    assert shell._picker_categories() == CATEGORIES
    picker = OverflowCategoryPicker(shell._picker_categories(), parent=shell.window)
    shown = picker.dialog.findChild(QtWidgets.QListWidget)
    assert [shown.item(i).text() for i in range(shown.count())] == [
        "10: class 10",
        "11: class 11",
        "12: class 12",
    ]


def test_a_class_the_condition_lacks_is_refused(shell, qtbot, tmp_path) -> None:
    project, keys = _store(tmp_path)
    for condition_id in project.molecules_by_condition():
        project.set_category_list(condition_id, ["only", "two"])
    assert shell.load_project(project.path) is not None
    shell.molecule_list.setCurrentRow(0)

    _press(qtbot, shell, "Key_3")

    assert _category(project, keys[0]) == ""
    assert "Category 3 assignment unavailable" in shell.status_message
    assert "2 categories" in shell.status_message


def test_an_inconsistent_persisted_class_lookup_refuses_assignment(shell, qtbot, tmp_path) -> None:
    import h5py

    project, keys = _loaded(shell, tmp_path)
    condition = next(iter(project.molecules_by_condition()))
    with h5py.File(project.path, "r+") as f:
        f["conditions"]["categories"][condition].attrs["tmaven_class_lookup"] = '{"1":"class 2"}'
    _press(qtbot, shell, "Key_1")
    assert _category(project, keys[0]) == ""
    assert "disagrees with its category list" in shell.status_message
    assert shell._picker_categories() == []


# --- analysis window -------------------------------------------------------------


@pytest.mark.parametrize(
    ("key_name", "expected"),
    [
        ("Key_Equal", (11, 50)),  # start +1
        ("Key_Minus", (9, 50)),  # start -1
        ("Key_BracketRight", (10, 51)),  # end +1
        ("Key_BracketLeft", (10, 49)),  # end -1
    ],
)
def test_window_keys_nudge_one_bound_in_the_store(
    shell, qtbot, tmp_path, key_name, expected
) -> None:
    project, keys = _loaded(shell, tmp_path, windows=[(10, 50)] * 3)

    _press(qtbot, shell, key_name)

    assert _window(project, keys[0]) == expected
    assert _window(project, keys[1]) == (10, 50)
    assert f"[{expected[0]}, {expected[1]})" in shell.status_message


def test_each_keystroke_is_one_stored_step(shell, qtbot, tmp_path) -> None:
    project, keys = _loaded(shell, tmp_path, windows=[(10, 50)] * 3)
    for _ in range(3):
        _press(qtbot, shell, "Key_Equal")
    _press(qtbot, shell, "Key_BracketLeft")
    assert _window(project, keys[0]) == (13, 49)


def test_window_nudge_stops_at_the_trace_and_keeps_a_frame(shell, qtbot, tmp_path) -> None:
    project, keys = _loaded(shell, tmp_path, windows=[(0, N_FRAMES), (5, 6), (0, N_FRAMES)])

    _press(qtbot, shell, "Key_Minus")  # start already at the first frame
    assert _window(project, keys[0]) == (0, N_FRAMES)
    assert "unchanged" in shell.status_message
    _press(qtbot, shell, "Key_BracketRight")  # end already at the last frame
    assert _window(project, keys[0]) == (0, N_FRAMES)

    shell.molecule_list.setCurrentRow(1)
    _press(qtbot, shell, "Key_Equal")  # would empty a one-frame window
    assert _window(project, keys[1]) == (5, 6)
    assert "at least one frame" in shell.status_message


@pytest.mark.parametrize(
    ("key_name", "expected"),
    [
        ("Key_Equal", (22, 50)),
        ("Key_Plus", (22, 50)),  # what Qt reports for Shift+= on a US keyboard
        ("Key_Minus", (2, 50)),
        ("Key_Underscore", (2, 50)),
        ("Key_BracketRight", (12, 60)),
        ("Key_BraceRight", (12, 60)),
        ("Key_BracketLeft", (12, 40)),
        ("Key_BraceLeft", (12, 40)),
    ],
)
def test_shift_with_a_window_key_moves_the_edge_ten_frames(
    shell, qtbot, tmp_path, key_name, expected
) -> None:
    from pyqtgraph.Qt import QtCore

    project, keys = _loaded(shell, tmp_path, windows=[(12, 50)] * 3)
    key, shift = getattr(QtCore.Qt.Key, key_name), QtCore.Qt.KeyboardModifier.ShiftModifier

    qtbot.keyClick(shell.molecule_list, key, shift)

    assert _window(project, keys[0]) == expected
    assert shell.undo_stack.undo_count == 1

    # The next step stops at the end of the trace, and one more changes nothing.
    toward_the_end = expected in ((2, 50), (12, 60))
    qtbot.keyClick(shell.molecule_list, key, shift)
    if toward_the_end:
        stopped = _window(project, keys[0])
        assert stopped == ((0, 50) if expected[0] == 2 else (12, N_FRAMES))
        qtbot.keyClick(shell.molecule_list, key, shift)
        assert _window(project, keys[0]) == stopped
        assert "is at the trace" in shell.status_message


def test_a_large_step_that_would_empty_the_window_changes_nothing(shell, qtbot, tmp_path) -> None:
    from pyqtgraph.Qt import QtCore

    project, keys = _loaded(shell, tmp_path, windows=[(10, 18)] * 3)
    qtbot.keyClick(
        shell.molecule_list, QtCore.Qt.Key.Key_BraceLeft, QtCore.Qt.KeyboardModifier.ShiftModifier
    )
    assert _window(project, keys[0]) == (10, 18)
    assert "at least one frame" in shell.status_message


@pytest.fixture
def mouse_shell(shell, qtbot, tmp_path, every_move):  # noqa: F811
    """A shown shell in Curate with the window ``[10, 50)`` on each molecule."""
    project, keys = _loaded(shell, tmp_path, windows=[(10, 50)] * 3)
    shell.window.resize(1400, 900)
    shell.window.show()
    qtbot.waitExposed(shell.window)
    qtbot.wait(20)
    return shell, project, keys


def test_dragging_an_edge_stores_what_the_keys_store_in_one_undo_step(mouse_shell, qtbot) -> None:
    shell, project, keys = mouse_shell
    dock = shell.trace_dock

    drag_edge(dock, dock.fret_plot, 9.5, 16.5)  # the start, seven frames later
    dragged = _window(project, keys[0])
    assert dragged == (17, 50)
    assert dock.analysis_window == dragged
    assert shell.status_message.startswith("Analysis window [17, 50) for ")
    assert shell.undo_stack.undo_count == 1
    assert [e.decode() for e in project.read_molecule_audit()["event"]] == ["set_analysis_window"]

    shell.molecule_list.setCurrentRow(1)
    for _ in range(7):
        _press(qtbot, shell, "Key_Equal")
    assert _window(project, keys[1]) == dragged  # the same window as the keys give

    shell.molecule_list.setCurrentRow(0)
    drag_edge(dock, dock.intensity_plot, 49.5, 29.5)
    assert _window(project, keys[0]) == (17, 30)
    assert shell.undo()
    assert _window(project, keys[0]) == (17, 50)
    assert dock.analysis_window == (17, 50)


def test_escape_during_a_drag_stores_nothing(mouse_shell, qtbot) -> None:
    from pyqtgraph.Qt import QtCore

    shell, project, keys = mouse_shell
    dock = shell.trace_dock
    end = at_frame(dock, dock.fret_plot, 30)
    press_and_move(dock, at_frame(dock, dock.fret_plot, 9.5), end)
    assert dock.window_drag is not None

    qtbot.keyClick(shell.molecule_list, QtCore.Qt.Key.Key_Escape)
    mouse(dock.graphics, "release", end)

    assert _window(project, keys[0]) == (10, 50)
    assert dock.analysis_window == (10, 50)
    assert [line.isVisible() for line in dock.window_lines] == [True, True]
    assert shell.undo_stack.undo_count == 0
    assert project.read_molecule_audit().shape[0] == 0


def test_the_plot_menu_items_store_the_window(mouse_shell) -> None:
    shell, project, keys = mouse_shell
    dock = shell.trace_dock
    start_here, end_here = dock.window_actions
    dock._set_menu_position(20 * dock._axis_step())
    start_here.trigger()
    assert _window(project, keys[0]) == (20, 50)
    dock._set_menu_position(35 * dock._axis_step())
    end_here.trigger()
    assert _window(project, keys[0]) == (20, 36)  # frame 35 is the last one inside
    assert shell.undo_stack.undo_count == 2

    end_here.trigger()  # the same frame again
    assert "unchanged at [20, 36): the window end is at the frame chosen" in shell.status_message
    dock._set_menu_position(40 * dock._axis_step())
    start_here.trigger()  # after the end
    assert "at least one frame" in shell.status_message
    assert _window(project, keys[0]) == (20, 36)
    assert shell.undo_stack.undo_count == 2


def test_a_drag_on_a_read_only_project_goes_back(qapp, qtbot, tmp_path, every_move) -> None:  # noqa: F811
    from tether.gui.shell import TetherShell

    project, keys = _store(tmp_path, windows=[(10, 50)] * 3)
    writer, reader = TetherShell(), TetherShell()
    qtbot.addWidget(writer.window)
    qtbot.addWidget(reader.window)
    try:
        assert writer.load_project(project.path) is not None
        assert reader.load_project(project.path) is not None
        reader.molecule_list.setCurrentRow(0)
        reader.window.resize(1400, 900)
        reader.window.show()
        qtbot.waitExposed(reader.window)
        qtbot.wait(20)
        drag_edge(reader.trace_dock, reader.trace_dock.fret_plot, 9.5, 20.5)
        assert "unavailable: project is read-only" in reader.status_message
        step = reader.trace_dock._axis_step()
        lines = reader.trace_dock.window_lines
        assert [line.value() / step for line in lines] == pytest.approx([9.5, 49.5])
    finally:
        reader.close()
        writer.close()
    assert _window(project, keys[0]) == (10, 50)


def test_r_restores_the_frame_range(shell, qtbot, tmp_path) -> None:
    project, keys = _loaded(shell, tmp_path, windows=[(10, 50)] * 3)

    _press(qtbot, shell, "Key_R")

    assert _window(project, keys[0]) == (0, N_FRAMES)
    assert _window(project, keys[1]) == (10, 50)


def test_p_ends_the_window_at_the_summed_photobleach(shell, qtbot, tmp_path) -> None:
    project, keys = _loaded(shell, tmp_path, windows=[(4, N_FRAMES), (4, N_FRAMES), (0, 8)])

    _press(qtbot, shell, "Key_P")

    start, stop = _window(project, keys[0])
    assert start == 4  # P moves only the end, as tMAVEN's does
    assert abs(stop - BLEACH) <= 2  # the §11.2 known-step tolerance
    assert shell.status_message.startswith(f"Photobleach at frame {stop}")

    shell.molecule_list.setCurrentRow(1)  # no bleach: the end goes to the trace end
    _press(qtbot, shell, "Key_P")
    assert _window(project, keys[1]) == (4, N_FRAMES)
    assert shell.status_message.startswith("No photobleach step found")


def test_window_edit_is_audited_with_the_curator(qapp, qtbot, tmp_path) -> None:
    from tether.gui.shell import TetherShell

    shell = TetherShell(advance_after_curation=False)
    qtbot.addWidget(shell.window)
    try:
        shell._curator_name = "ada"
        project, keys = _loaded(shell, tmp_path, windows=[(10, 50)] * 3)
        _press(qtbot, shell, "Key_Equal")
        _press(qtbot, shell, "Key_3")
    finally:
        shell.close()
    audit = project.read_molecule_audit()
    events = [e.decode() if isinstance(e, bytes) else str(e) for e in audit["event"]]
    labelers = {v.decode() if isinstance(v, bytes) else str(v) for v in audit["labeler"]}
    assert events == ["set_analysis_window", "set_category"]
    assert labelers == {"ada"}


# --- the dock follows the stored window ---------------------------------------------


def test_window_edit_moves_the_dock_bounds_and_clips_the_overlay(shell, qtbot, tmp_path) -> None:
    project, keys = _loaded(shell, tmp_path, windows=[(10, 50)] * 3)
    dock = shell.trace_dock
    dock.set_time_mode("frames")  # positions below are frame edges
    assert dock.analysis_window == (10, 50)
    assert [line.isVisible() for line in dock.window_lines] == [True, True]

    overlay = np.full(N_FRAMES, np.nan)
    overlay[10:50] = 0.5
    dock.set_idealization(overlay)
    x, _y = dock.idealization_curve.getData()
    assert x[0] == pytest.approx(9.5) and x[-1] == pytest.approx(49.5)

    for _ in range(5):
        _press(qtbot, shell, "Key_Equal")
    _press(qtbot, shell, "Key_BracketLeft")

    stored = _window(project, keys[0])
    assert stored == (15, 49)
    assert dock.analysis_window == stored  # frame_range starts at 0 in this store
    assert [line.value() for line in dock.window_lines] == pytest.approx([14.5, 48.5])
    x, y = dock.idealization_curve.getData()
    assert x[0] == pytest.approx(14.5) and x[-1] == pytest.approx(48.5)
    assert y.size == stored[1] - stored[0]

    # The edited window is kept for the molecule: leaving and returning shows it again.
    shell.molecule_list.setCurrentRow(1)
    assert dock.analysis_window == (10, 50)
    shell.molecule_list.setCurrentRow(0)
    assert dock.analysis_window == stored


# --- the write gates --------------------------------------------------------------

_EDIT_KEYS = [
    "Key_1",
    "Key_0",
    "Key_Minus",
    "Key_Equal",
    "Key_BracketLeft",
    "Key_BracketRight",
    "Key_R",
    "Key_P",
]


@pytest.mark.parametrize("key_name", _EDIT_KEYS)
def test_edits_are_refused_while_idealization_runs(shell, qtbot, tmp_path, key_name) -> None:
    import threading

    project, keys = _loaded(shell, tmp_path, windows=[(10, 50)] * 3)
    started = threading.Event()
    gate = threading.Event()

    def blocking_idealizer(_fit, **_kw):
        started.set()
        gate.wait(timeout=5.0)
        return _no_model()

    shell._idealizer = blocking_idealizer  # an in-flight fit owns the HDF5
    try:
        assert shell.idealize_project(_project_fit())
        qtbot.waitUntil(started.is_set, timeout=2000)
        _press(qtbot, shell, key_name)
        refused = shell.status_message
    finally:
        gate.set()
        qtbot.waitUntil(lambda: not shell.is_idealizing, timeout=5000)

    assert "unavailable: Idealize in progress" in refused
    assert _window(project, keys[0]) == (10, 50)
    assert _category(project, keys[0]) == ""
    assert project.read_molecule_audit().shape[0] == 0


@pytest.mark.parametrize("task", ["fit", "feature values"])
def test_a_refusal_names_idealization_only_while_a_fit_runs(
    shell, qtbot, tmp_path, monkeypatch, task
) -> None:
    """#2227: every task of the window's service was called an idealization."""
    import threading

    from tether.services import feature_values

    project, keys = _loaded(shell, tmp_path)
    started = threading.Event()
    gate = threading.Event()

    def held(*_args, **_kw):
        started.set()
        gate.wait(timeout=5.0)
        if task == "fit":
            return _no_model()
        raise feature_values.FeatureValuesStopped("stopped; nothing was written")

    shell._idealizer = held
    monkeypatch.setattr(feature_values, "compute_feature_values", held)
    said = {}
    try:
        if task == "fit":
            assert shell.idealize_project(_project_fit())
        else:
            assert shell.compute_feature_values()
        qtbot.waitUntil(started.is_set, timeout=2000)
        assert not shell.close_project()
        said["Close project"] = shell.status_message
        assert shell.load_project(tmp_path / "other.tether") is None
        said["Open project"] = shell.status_message
        assert shell.recover_project_lock() is None
        said["Recover"] = shell.status_message
        assert shell.take_over_project_lock(confirmation="") is None
        said["Take over"] = shell.status_message
        _press(qtbot, shell, "Key_Space")
        said["Accept"] = shell.status_message
        said["menu entry"] = shell._act_validate_conditions.toolTip()
        said["model write"] = shell._model_write_blocked()
    finally:
        gate.set()
        qtbot.waitUntil(lambda: not shell.is_idealizing, timeout=5000)

    other = "a background task is running; wait for it to finish"
    reason = "Idealize in progress; wait for it to finish" if task == "fit" else other
    for action in ("Close project", "Open project", "Recover", "Take over"):
        assert said[action] == f"{action} unavailable: {reason}"
    assert said["Accept"].endswith(f"unavailable: {reason}")
    assert said["menu entry"] == f"Not available: {reason}."
    assert said["model write"] == reason
    assert _label(project, keys[0]) == 0  # nothing was written meanwhile
    assert shell.close_project()  # and it closes once the task ended


@pytest.mark.parametrize("key_name", _EDIT_KEYS)
def test_edits_are_refused_on_a_read_only_project(qapp, qtbot, tmp_path, key_name) -> None:
    from tether.gui.shell import TetherShell

    project, keys = _store(tmp_path, windows=[(10, 50)] * 3)
    writer = TetherShell()
    reader = TetherShell()
    qtbot.addWidget(writer.window)
    qtbot.addWidget(reader.window)
    try:
        assert writer.load_project(project.path) is not None
        assert reader.load_project(project.path) is not None
        reason = reader.read_only_reason
        assert reason is not None
        reader.molecule_list.setCurrentRow(0)

        _press(qtbot, reader, key_name)

        assert f"unavailable: project is read-only: {reason}" in reader.status_message
    finally:
        reader.close()
        writer.close()
    assert _window(project, keys[0]) == (10, 50)
    assert _category(project, keys[0]) == ""
    assert project.read_molecule_audit().shape[0] == 0


def test_a_shared_key_edits_from_the_selected_row_and_shows_each_rows_window(
    shell, qtbot, tmp_path
) -> None:
    # Two rows can share a molecule_key (the same file extracted twice) with different
    # frame ranges. A nudge starts from the selected row, and each listed row of the
    # key shows its own stored window afterwards (the setters clamp per row).
    import h5py

    project, keys = _store(tmp_path, windows=[(0, 30), (20, 50), (0, N_FRAMES)])
    with h5py.File(project.path, "r+") as f:
        table = f["molecules"]["table"][:]
        table["molecule_key"][1] = table["molecule_key"][0]
        table["frame_range"][0] = (0, 30)
        table["frame_range"][1] = (20, 50)
        f["molecules"]["table"][:] = table
    assert shell.load_project(project.path) is not None
    shell.molecule_list.setCurrentRow(1)
    assert shell.trace_dock.analysis_window == (0, 30)  # frames 20-50, trace-relative

    _press(qtbot, shell, "Key_Equal")  # row 1's start 20 -> 21

    with h5py.File(project.path, "r") as f:
        windows = [tuple(int(v) for v in w) for w in f["molecules"]["table"]["analysis_window"]]
    assert windows[:2] == [(21, 30), (21, 50)]
    assert "[21, 50)" in shell.status_message  # the selected row's stored window
    assert shell.trace_dock.analysis_window == (1, 30)
    assert shell._traces[0].analysis_window == (21, 30)


# --- the lock epoch and other window writers ----------------------------------------


@pytest.mark.parametrize("stolen", ["released", "replaced"])
def test_p_refuses_to_save_after_the_lock_changed_hands_during_detection(
    shell, qtbot, tmp_path, monkeypatch, stolen
) -> None:
    # P reads and runs the detector before it writes, and the GUI thread cannot refresh
    # its lock meanwhile. A writer that takes the lock in that time, stores a window and
    # releases it (or still holds it) must not be overwritten by the stale session.
    from tether.gui import shell as shell_mod
    from tether.project import lock

    project, keys = _loaded(shell, tmp_path, windows=[(4, N_FRAMES)] * 3)
    detect = shell_mod.summed_bleach_frame

    other = lock.LockIdentity(host="OTHER-HOST", user="other", pid=999)

    def steal_during_detection(path, molecule):
        assert lock.release(path, lock.acquire(path, identity=other, steal=True))
        project.set_analysis_window(keys[0], 20, 40)  # the other writer's newer window
        if stolen == "replaced":
            lock.acquire(path, identity=other, steal=True)
        return detect(path, molecule)

    monkeypatch.setattr(shell_mod, "summed_bleach_frame", steal_during_detection)

    _press(qtbot, shell, "Key_P")

    assert _window(project, keys[0]) == (20, 40)
    assert shell.status_message.startswith("Photobleach detection failed")
    assert shell.curation_project is None
    assert shell.read_only_reason is not None


def test_a_return_leg_import_redraws_the_imported_windows(shell, tmp_path, monkeypatch) -> None:
    from tether.gui.reconcile import ReconcileDialog
    from tether.idealize.smd import read_smd, write_smd

    project, keys = _loaded(shell, tmp_path, windows=[(10, 50)] * 3)
    outbound, returned = tmp_path / "outbound.hdf5", tmp_path / "return.hdf5"
    manifest = shell.hand_off_to_tmaven(outbound)
    assert manifest is not None, shell.status_message
    smd = read_smd(outbound)
    write_smd(
        returned,
        smd.raw,
        source_names=smd.source_names,
        source_index=smd.source_index,
        classes=smd.classes,
        pre_list=[5, 12, 10],
        post_list=[30, 44, 50],
    )

    def accept_changes(dialog):
        dialog.select_all()
        return dialog.decision()

    monkeypatch.setattr(ReconcileDialog, "exec", accept_changes)
    applied = shell.import_return_leg(returned)
    assert applied is not None, shell.status_message
    assert sorted(applied.windows_applied) == sorted(manifest.molecule_ids[:2])
    expected = [(5, 30), (12, 44), (10, 50)]
    assert [_window(project, key) for key in keys] == expected
    assert shell.trace_dock.analysis_window == (5, 30), shell.status_message
    assert [t.analysis_window for t in shell._traces] == expected
    shell.molecule_list.setCurrentRow(1)
    assert shell.trace_dock.analysis_window == (12, 44)


def test_a_return_leg_saved_again_while_the_prompt_is_open_is_refused(
    shell, tmp_path, monkeypatch
) -> None:
    """#1775: the prompt writes the values it showed, or nothing, never a later save's."""
    from tether.gui.reconcile import ReconcileDialog
    from tether.idealize.smd import read_smd, write_smd

    project, keys = _loaded(shell, tmp_path, windows=[(10, 50)] * 3)
    outbound, returned = tmp_path / "outbound.hdf5", tmp_path / "return.hdf5"
    assert shell.hand_off_to_tmaven(outbound) is not None, shell.status_message
    smd = read_smd(outbound)

    def save(post_list) -> None:
        write_smd(
            returned,
            smd.raw,
            source_names=smd.source_names,
            source_index=smd.source_index,
            classes=smd.classes,
            pre_list=[5, 12, 10],
            post_list=post_list,
            overwrite=True,
        )

    save([30, 44, 50])
    shown = []

    def accept_then_save_again(dialog):
        shown.extend(t.window_change.new for t in dialog._report.window_changes)
        dialog.select_all()
        save([20, 40, 50])  # tMAVEN saves the file again while the prompt is open
        return dialog.decision()

    monkeypatch.setattr(ReconcileDialog, "exec", accept_then_save_again)

    assert shell.import_return_leg(returned) is None
    assert shown == [(5, 30), (12, 44)]
    assert "return.hdf5 changed after the preview" in shell.status_message
    assert [_window(project, key) for key in keys] == [(10, 50)] * 3


def _return_leg_with_model(shell, tmp_path):
    """Hand the loaded project off, then save it back with two window edits and a model."""
    from test_handoff import _write_tmaven_model
    from tether.idealize.smd import read_smd, write_smd

    outbound, returned = tmp_path / "outbound.hdf5", tmp_path / "return.hdf5"
    assert shell.hand_off_to_tmaven(outbound) is not None, shell.status_message
    smd = read_smd(outbound)
    write_smd(
        returned,
        smd.raw,
        source_names=smd.source_names,
        source_index=smd.source_index,
        classes=smd.classes,
        pre_list=[5, 12, 10],
        post_list=[30, 44, 50],
    )
    means = np.array([0.3, 0.7])
    model = _write_tmaven_model(
        tmp_path / "model.hdf5",
        idealized=np.full((3, N_FRAMES), means[0]),
        means=means,
        model_type="vb Consensus HMM",
    )
    return returned, model


def _accept_all(monkeypatch) -> None:
    from tether.gui.reconcile import ReconcileDialog

    def accept_changes(dialog):
        dialog.select_all()
        return dialog.decision()

    monkeypatch.setattr(ReconcileDialog, "exec", accept_changes)


def test_a_return_leg_whose_window_write_is_refused_names_the_imported_model(
    shell, tmp_path, monkeypatch
) -> None:
    """#1776: a writer takes the lock over between the model write and the window write."""
    from tether.project import handoff as core
    from tether.project import lock
    from tether.project.idealize import list_idealizations

    project, keys = _loaded(shell, tmp_path, windows=[(10, 50)] * 3)
    returned, model = _return_leg_with_model(shell, tmp_path)
    _accept_all(monkeypatch)
    real_import = core._import_model
    other = lock.LockIdentity(host="OTHER-HOST", user="other", pid=999)

    def import_then_steal(*args, **kwargs):
        result = real_import(*args, **kwargs)
        assert lock.release(project.path, lock.acquire(project.path, identity=other, steal=True))
        return result

    monkeypatch.setattr(core, "_import_model", import_then_steal)

    assert shell.import_return_leg(returned, model_path=model) is None
    assert shell.status_message.startswith("Return-leg import incomplete:")
    assert "the idealization 'tmaven-import' is in the project" in shell.status_message
    assert "window and class changes were not written" in shell.status_message
    assert list_idealizations(project) == ["tmaven-import"]
    assert [_window(project, key) for key in keys] == [(10, 50)] * 3


def test_a_return_leg_import_run_again_after_a_failed_window_write_completes(
    shell, tmp_path, monkeypatch
) -> None:
    """#1776: the same import again keeps the model it wrote and writes the windows."""
    from tether.project import handoff as core
    from tether.project.idealize import list_idealizations

    project, keys = _loaded(shell, tmp_path, windows=[(10, 50)] * 3)
    returned, model = _return_leg_with_model(shell, tmp_path)
    _accept_all(monkeypatch)
    real_commit = core._commit_store_edits
    calls = []

    def fail_once(*args, **kwargs):
        calls.append(1)
        if len(calls) == 1:
            raise OSError("disk full")
        return real_commit(*args, **kwargs)

    monkeypatch.setattr(core, "_commit_store_edits", fail_once)

    assert shell.import_return_leg(returned, model_path=model) is None
    assert "Return-leg import incomplete:" in shell.status_message
    assert "disk full" in shell.status_message
    assert [_window(project, key) for key in keys] == [(10, 50)] * 3

    applied = shell.import_return_leg(returned, model_path=model)
    assert applied is not None, shell.status_message
    assert applied.idealization_kept == "tmaven-import"
    assert applied.idealization_written is None
    assert "kept model /idealization/tmaven-import, already imported" in shell.status_message
    assert "2 window(s)" in shell.status_message
    assert list_idealizations(project) == ["tmaven-import"]
    assert [_window(project, key) for key in keys] == [(5, 30), (12, 44), (10, 50)]


def test_a_saved_window_whose_reread_fails_is_reported_as_saved(
    shell, qtbot, tmp_path, monkeypatch
) -> None:
    from tether.gui import shell as shell_mod

    project, keys = _loaded(shell, tmp_path, windows=[(10, 50)] * 3)

    def unreadable(path, molecule_keys):
        raise OSError("disk went away")

    monkeypatch.setattr(shell_mod, "stored_rows", unreadable)

    _press(qtbot, shell, "Key_Equal")

    assert _window(project, keys[0]) == (11, 50)
    assert shell.status_message.startswith("Analysis window saved for")
    assert "could not reread it: disk went away" in shell.status_message


# --- Mark photobleach for all molecules (#1959) ----------------------------------------


def _bleach_store(tmp_path, name):
    """Four molecules: 0 and 3 bleach, 1 does not, 2 bleaches inside a window set by hand."""
    from _analysis_store import build_store_with_channels

    rng = np.random.default_rng(11)
    donor = rng.normal(600.0, 15.0, size=(4, N_FRAMES))
    acceptor = rng.normal(400.0, 15.0, size=(4, N_FRAMES))
    for row, frame in ((0, BLEACH), (2, 25), (3, 48)):
        donor[row, frame:] = rng.normal(0.0, 15.0, size=N_FRAMES - frame)
        acceptor[row, frame:] = rng.normal(0.0, 15.0, size=N_FRAMES - frame)
    windows = [(0, N_FRAMES), (0, N_FRAMES), (0, 50), (0, N_FRAMES)]
    sub = tmp_path / name
    sub.mkdir()
    return build_store_with_channels(sub, donor, acceptor, windows=windows, name="bleach.tether")


def test_mark_photobleach_for_all_sets_what_p_sets_and_undoes_in_one_step(
    shell, qtbot, tmp_path
) -> None:
    # The P path: press P on every molecule whose window is the whole trace.
    by_p, keys = _bleach_store(tmp_path, "p")
    assert shell.load_project(by_p.path) is not None
    for row in (0, 1, 3):
        shell.molecule_list.setCurrentRow(row)
        _press(qtbot, shell, "Key_P")
    expected = [_window(by_p, key) for key in keys]
    assert expected[2] == (0, 50) and expected[1] == (0, N_FRAMES)
    assert expected[0][1] < N_FRAMES and expected[3][1] < N_FRAMES

    # The bulk path, on the same traces in another project.
    bulk, bulk_keys = _bleach_store(tmp_path, "bulk")
    assert bulk_keys == keys
    assert shell.load_project(bulk.path) is not None
    shell.molecule_list.setCurrentRow(0)
    action = shell.mark_photobleach_action
    assert action.isEnabled()
    action.trigger()
    assert [_window(bulk, key) for key in keys] == expected
    assert "2 windows set, 1 skipped (window already set), 1 not found" in shell.status_message
    start, stop = expected[0]
    assert shell.trace_dock.analysis_window == (start, stop)  # the shown molecule is redrawn

    # One undo gives every window back, and one redo sets them again.
    assert shell.undo_action.text() == "&Undo photobleach mark of 2 molecules of " + (
        shell._movie_name(shell.molecule_view.state(0).movie_id)
    )
    assert shell.undo()
    assert [_window(bulk, key) for key in keys] == [
        (0, N_FRAMES),
        (0, N_FRAMES),
        (0, 50),
        (0, N_FRAMES),
    ]
    assert shell.redo()
    assert [_window(bulk, key) for key in keys] == expected

    # Run again: the marked windows are now set, so nothing is written.
    action.trigger()
    assert "0 windows set, 3 skipped (window already set), 1 not found" in shell.status_message
    assert [_window(bulk, key) for key in keys] == expected


def test_mark_photobleach_is_a_service_command_of_the_command_line_and_recipes(
    tmp_path, capsys
) -> None:
    from tether.cli import main
    from tether.services import registry
    from tether.services.bleach_windows import MarkPhotobleachRequest, run

    entry = registry.command("mark-photobleach")
    assert entry.run is run
    text = '{"command": "mark-photobleach", "version": 1, "fields": {"project": "x.tether"}}'
    assert registry.request_from_text(text) == MarkPhotobleachRequest(project="x.tether")

    project, keys = _bleach_store(tmp_path, "cli")
    assert main(["mark-photobleach", str(project.path), "--by", "ana"]) == 0
    out = capsys.readouterr().out
    assert "2 windows set, 1 skipped (window already set), 1 with no photobleach found" in out
    assert _window(project, keys[0])[1] < N_FRAMES
    assert _window(project, keys[2]) == (0, 50)
    assert main(["mark-photobleach", str(project.path), "--movie", "no-such-movie"]) == 2
    assert "no molecule of movie 'no-such-movie'" in capsys.readouterr().err


def test_mark_photobleach_refuses_before_any_write_and_names_what_a_failed_write_left(
    tmp_path, monkeypatch
) -> None:
    from tether.project.core import Project
    from tether.services import curation
    from tether.services.base import CommandFailed, RequestRefused
    from tether.services.bleach_windows import (
        MarkPhotobleachIncomplete,
        MarkPhotobleachRequest,
        mark_photobleach_held,
        run,
    )

    project, keys = _bleach_store(tmp_path, "refusals")
    before = [_window(project, key) for key in keys]
    with pytest.raises(RequestRefused, match="name of the curator"):
        run(MarkPhotobleachRequest(project=str(project.path), by="  "))
    with pytest.raises(RequestRefused, match="cannot open"):
        run(MarkPhotobleachRequest(project=str(tmp_path / "missing.tether")))

    handle = Project.open(project.path)
    handle.acquire_lock()
    try:
        with pytest.raises(RequestRefused, match="name of the curator"):
            mark_photobleach_held(handle, by="")

        def _no_traces(path, stored):
            raise KeyError("'no background-subtracted traces'")

        monkeypatch.setattr(curation, "summed_bleach_frame", _no_traces)
        with pytest.raises(RequestRefused, match="no background-subtracted traces"):
            mark_photobleach_held(handle)

        def _unreadable(path, stored):
            raise OSError("bad block")

        monkeypatch.setattr(curation, "summed_bleach_frame", _unreadable)
        with pytest.raises(CommandFailed, match="cannot read the traces of"):
            mark_photobleach_held(handle)
        monkeypatch.undo()
        assert [_window(project, key) for key in keys] == before

        # The guard lets the first write through and stops the second.
        calls = []

        def _guard() -> None:
            calls.append(None)
            if len(calls) > 1:
                raise RuntimeError("the session lock was lost")

        with pytest.raises(MarkPhotobleachIncomplete, match="after 1 of 2") as failed:
            mark_photobleach_held(handle, write_guard=_guard)
        assert failed.value.written == (keys[0],)
        assert _window(project, keys[0])[1] < N_FRAMES
        assert _window(project, keys[3]) == before[3]
    finally:
        handle.release_lock()

    not_hdf5 = tmp_path / "plain.tether"
    not_hdf5.write_text("not a project")

    class _Handle:
        path = not_hdf5

    with pytest.raises(CommandFailed, match="cannot read plain.tether"):
        mark_photobleach_held(_Handle())


def test_mark_photobleach_from_the_command_line_stops_when_its_lock_is_lost(
    tmp_path, monkeypatch
) -> None:
    # Another writer steals the lock, edits and lets go while the detector runs: the
    # lock file is then absent, and the command must not write its old plan over it.
    from tether.project.lock import lock_path
    from tether.services import curation
    from tether.services.bleach_windows import (
        MarkPhotobleachIncomplete,
        MarkPhotobleachRequest,
        run,
    )

    project, keys = _bleach_store(tmp_path, "stolen")
    before = [_window(project, key) for key in keys]
    detect = curation.summed_bleach_frame

    def _detect_then_lose_the_lock(path, stored):
        lock_path(path).unlink(missing_ok=True)
        return detect(path, stored)

    monkeypatch.setattr(curation, "summed_bleach_frame", _detect_then_lose_the_lock)
    with pytest.raises(MarkPhotobleachIncomplete, match="after 0 of 2") as failed:
        run(MarkPhotobleachRequest(project=str(project.path)))
    assert failed.value.written == ()
    assert [_window(project, key) for key in keys] == before


def test_undo_of_a_photobleach_mark_checks_the_lock_before_each_molecule(
    shell, qtbot, tmp_path, monkeypatch
) -> None:
    project, keys = _bleach_store(tmp_path, "undo-lock")
    assert shell.load_project(project.path) is not None
    shell.molecule_list.setCurrentRow(0)
    shell.mark_photobleach_action.trigger()
    marked = [_window(project, key) for key in keys]
    assert marked[0][1] < N_FRAMES and marked[3][1] < N_FRAMES

    calls = []
    guard = shell._guard_session_write

    def _lose_the_lock_at_the_second_molecule(handle, nonce):
        calls.append(nonce)
        if len(calls) == 3:  # the check before the step, then one per molecule
            raise RuntimeError("the session lock was lost")
        guard(handle, nonce)

    monkeypatch.setattr(shell, "_guard_session_write", _lose_the_lock_at_the_second_molecule)
    assert not shell.undo()
    assert len(calls) == 3
    assert _window(project, keys[0]) == (0, N_FRAMES)  # written before the lock was lost
    assert _window(project, keys[3]) == marked[3]  # never written after it
    # The message names both molecules, each with what became of it (#1895).
    names = [shell.molecule_name(key) for key in (keys[0], keys[3])]
    assert (
        f" failed: 1 written back ({names[0]}); 1 not written back ({names[1]}). "
        "Cause: the session lock was lost"
    ) in shell.status_message


# --- Finish curation (#1927, ADR-0171) -------------------------------------------------------


def _finishes(project):
    from tether.project import curation_finishes as cf

    return cf.read_curation_finishes(project.path)


def test_finish_curation_asks_about_the_undecided_and_records_the_answer(
    shell, tmp_path, monkeypatch
) -> None:
    from tether.project import curation_finishes as cf

    project, _keys = _loaded(shell, tmp_path)
    assert shell.set_curator_name("A. Curator")
    assert shell.readiness.stage("curation").state.value == "not_started"
    asked = []
    monkeypatch.setattr(
        shell, "ask_undecided", lambda name, n: asked.append((name, n)) or "leave_out"
    )

    assert shell.finish_curation()
    assert asked == [("mov-1", 3)]
    (finish,) = _finishes(project)
    assert finish.undecided is cf.Undecided.LEAVE_OUT and finish.by.name == "A. Curator"
    assert finish.n_undecided == 3 and finish.at
    assert shell.readiness.stage("curation").state.value == "ready"
    assert shell.readiness.next_step.stage != "curation"
    assert "accept or reject the undecided" not in shell.next_step_text


def test_a_cancelled_question_writes_nothing(shell, tmp_path, monkeypatch) -> None:
    project, _keys = _loaded(shell, tmp_path)
    monkeypatch.setattr(shell, "ask_undecided", lambda name, n: None)
    assert not shell.finish_curation()
    assert _finishes(project) == []
    assert shell.status_message == "Finish curation cancelled: the curation of mov-1 stays open"


def test_with_no_undecided_molecule_the_finish_asks_nothing(
    shell, qtbot, tmp_path, monkeypatch
) -> None:
    from tether.project import curation_finishes as cf

    project, keys = _loaded(shell, tmp_path)
    for row in range(len(keys)):
        shell.molecule_list.setCurrentRow(row)
        _press(qtbot, shell, "Key_Space")

    def never(name, n):
        raise AssertionError("no question without undecided molecules")

    monkeypatch.setattr(shell, "ask_undecided", never)
    assert shell.finish_curation()
    (finish,) = _finishes(project)
    assert finish.undecided is cf.Undecided.NONE


def test_a_later_decision_and_reopen_return_the_movie_to_curation(
    shell, qtbot, tmp_path, monkeypatch
) -> None:
    from tether.project import curation_finishes as cf

    project, _keys = _loaded(shell, tmp_path)
    monkeypatch.setattr(shell, "ask_undecided", lambda name, n: "keep")
    assert shell.finish_curation()
    assert cf.finishes_in_force(project.path)

    _press(qtbot, shell, "Key_Space")  # accept the selected molecule
    assert cf.finishes_in_force(project.path) == {}
    assert shell.refresh_readiness().stage("curation").state.value != "ready"

    assert not shell.reopen_curation()
    assert (
        shell.status_message == "Reopen curation unavailable: the curation of mov-1 is not finished"
    )
    assert shell.finish_curation()
    assert shell.reopen_curation()
    assert shell.status_message == "Curation of mov-1 is open again"
    assert _finishes(project)[-1].event is cf.FinishEvent.REOPEN
    assert shell.readiness.stage("curation").state.value != "ready"


def test_finish_and_reopen_draw_the_analyze_layers_again(shell, tmp_path, monkeypatch) -> None:
    # A drawn layer follows the new rule at once: its population and its words (#1927).
    _loaded(shell, tmp_path)
    queued = []
    monkeypatch.setattr(shell, "_queue_analysis_refresh", lambda: queued.append(True))
    monkeypatch.setattr(shell, "ask_undecided", lambda name, n: "leave_out")
    assert shell.finish_curation()
    assert len(queued) == 1
    assert shell.reopen_curation()
    assert len(queued) == 2
    # A refused reopen writes nothing and draws nothing again.
    assert not shell.reopen_curation()
    assert len(queued) == 2


def test_finish_curation_with_no_movie_open_is_refused(shell) -> None:
    assert not shell.finish_curation()
    assert shell.status_message == "Finish curation unavailable: no movie is open"
    assert not shell.reopen_curation()


def test_the_curation_menu_has_finish_and_reopen(shell) -> None:
    finish, reopen = shell._act_finish_curation, shell._act_reopen_curation
    assert (finish.text(), reopen.text()) == ("F&inish curation…", "Reo&pen curation")
    menu = finish.parent()
    assert finish in menu.actions() and reopen in menu.actions()


def test_the_button_beside_the_counts_finishes_the_curation(shell, tmp_path, monkeypatch) -> None:
    from tether.project import curation_finishes as cf

    project, _keys = _loaded(shell, tmp_path)
    monkeypatch.setattr(shell, "ask_undecided", lambda name, n: "keep")
    button = shell.molecule_view.finish_button
    assert button.isEnabled() and not button.isHidden()
    button.click()
    (finish,) = _finishes(project)
    assert finish.undecided is cf.Undecided.KEEP


def test_the_question_names_the_count_and_offers_leave_out_keep_and_cancel(qapp) -> None:
    from tether.gui.shell import undecided_question

    box, choices = undecided_question(None, "movie_01.tif", 25)
    assert box.text() == "Finish the curation of movie_01.tif?"
    assert box.informativeText().startswith(
        "25 molecules of movie_01.tif are undecided. Leave them out of idealization and plots, "
        "or keep them?"
    )
    assert sorted(choices.values()) == ["keep", "leave_out"]
    assert {b.text() for b in choices} == {"Leave them out", "Keep them"}
    assert box.defaultButton() not in choices
    box.deleteLater()


# --- the name of a molecule in messages and in the Edit menu (#1934) ---------------


def test_messages_and_the_edit_menu_name_a_molecule_as_the_list_does(
    shell, qtbot, tmp_path
) -> None:
    project, keys = _loaded(shell, tmp_path)
    assert [shell.molecule_name(key) for key in keys] == ["mol-0", "mol-1", "mol-2"]

    _press(qtbot, shell, "Key_Backspace")
    assert shell.status_message == "Rejected mol-0"
    assert shell.undo_action.text() == "&Undo reject mol-0"
    assert shell.undo()
    assert shell.status_message == "Undo reject mol-0"
    assert shell.redo_action.text() == "&Redo reject mol-0"
    assert shell.redo()
    assert shell.status_message == "Redo reject mol-0"

    _press(qtbot, shell, "Key_1")
    assert shell.status_message == f"Category 1 ({CATEGORIES[0]}) set for mol-0"
    assert shell.undo_action.text() == f"&Undo category 1 ({CATEGORIES[0]}) of mol-0"
    _press(qtbot, shell, "Key_Equal")
    assert shell.status_message.endswith(" for mol-0")
    assert shell.undo_action.text() == "&Undo analysis window of mol-0"

    # The message log keeps the key, in one line that ties it to the name, so a
    # support request can still quote it; no other message carries it.
    texts = [message.text for message in shell.messages.history]
    assert [text for text in texts if keys[0] in text] == [f"Molecule mol-0 has the key {keys[0]}"]


def test_a_molecule_keeps_its_list_name_when_the_list_is_reordered(shell, qtbot, tmp_path) -> None:
    project, keys = _loaded(shell, tmp_path)
    # The ranker can show the rows in another order (#639); a row keeps its name.
    shell._apply_list_order([2, 0, 1])
    shell.molecule_list.setCurrentRow(0)

    _press(qtbot, shell, "Key_Space")

    assert shell.molecule_name(keys[2]) == "mol-2"
    assert shell.status_message == "Accepted mol-2"
    assert shell.undo_action.text() == "&Undo accept mol-2"


def test_a_key_no_row_shows_is_named_by_the_key(shell, tmp_path) -> None:
    _loaded(shell, tmp_path)
    assert shell.molecule_name("f" * 64) == "f" * 64


def test_the_key_line_comes_back_once_the_messages_panel_has_dropped_it(
    shell, qtbot, tmp_path, monkeypatch
) -> None:
    from tether.gui import messages

    # The panel lays its rows out for each message, so the 2000 messages of the real limit
    # took 70 to 100 s on macOS (#2153). The line is dropped the same way at a small limit.
    limit = 20
    monkeypatch.setattr(messages, "_HISTORY_LIMIT", limit)
    project, keys = _loaded(shell, tmp_path)
    line = f"Molecule mol-0 has the key {keys[0]}"

    _press(qtbot, shell, "Key_Space")
    _press(qtbot, shell, "Key_Backspace")
    assert [m.text for m in shell.messages.history].count(line) == 1

    # A long session pushes the line out of the panel, which keeps its latest messages.
    for i in range(limit):
        shell.messages.post(f"Filler {i}")
    assert line not in [m.text for m in shell.messages.history]

    _press(qtbot, shell, "Key_Space")
    texts = [m.text for m in shell.messages.history]
    assert texts[-2:] == [line, "Accepted mol-0"]


# --- the menu entries of the curation keys (#1932) ---------------------------------


def _choose(shell, name: str) -> None:
    """Choose the menu entry with the object name ``name``, as a click on it does."""
    (entry,) = [a for a, _command in shell._key_actions if a.objectName() == name]
    assert entry.isEnabled()
    entry.trigger()


def _label(project, key) -> int:
    return project.curation_label(key)


def test_the_accept_entry_stores_an_accept(shell, tmp_path) -> None:
    project, keys = _loaded(shell, tmp_path)
    _choose(shell, "accept")
    assert [_label(project, key) for key in keys] == [1, 0, 0]


def test_the_reject_entry_stores_a_reject_and_clear_decision_takes_it_back(shell, tmp_path) -> None:
    project, keys = _loaded(shell, tmp_path)
    _choose(shell, "reject")
    assert [_label(project, key) for key in keys] == [-1, 0, 0]
    shell.molecule_list.setCurrentRow(0)
    _choose(shell, "clear-decision")
    assert [_label(project, key) for key in keys] == [0, 0, 0]


def test_the_category_entries_store_and_clear_a_category(shell, tmp_path) -> None:
    project, keys = _loaded(shell, tmp_path)
    for slot in range(1, 10):
        _choose(shell, f"assign-category-{slot}")
        assert _category(project, keys[0]) == CATEGORIES[slot - 1]
    _choose(shell, "clear-category")
    assert _category(project, keys[0]) == ""


@pytest.mark.parametrize(
    ("entry", "window"),
    [
        ("window-start-inc", (11, 50)),
        ("window-start-dec", (9, 50)),
        ("window-end-inc", (10, 51)),
        ("window-end-dec", (10, 49)),
        ("reset-window", (0, N_FRAMES)),
    ],
)
def test_a_window_entry_stores_what_its_key_stores(shell, tmp_path, entry, window) -> None:
    project, keys = _loaded(shell, tmp_path, windows=[(10, 50)] * 3)
    _choose(shell, entry)
    assert _window(project, keys[0]) == window
    assert _window(project, keys[1]) == (10, 50)


def test_the_photobleach_entry_stores_the_window_that_p_stores(shell, qtbot, tmp_path) -> None:
    project, keys = _loaded(shell, tmp_path, windows=[(4, N_FRAMES)] * 3)
    _choose(shell, "photobleach")
    marked = _window(project, keys[0])
    assert marked[0] == 4 and abs(marked[1] - BLEACH) <= 2
    assert _window(project, keys[1]) == (4, N_FRAMES)
    shell.undo()
    assert _window(project, keys[0]) == (4, N_FRAMES)
    shell.molecule_list.setCurrentRow(0)
    _press(qtbot, shell, "Key_P")
    assert _window(project, keys[0]) == marked


def test_the_navigation_and_view_entries_do_what_their_keys_do(shell, qtbot, tmp_path) -> None:
    project, _keys = _loaded(shell, tmp_path)
    before = project.read_labels().tolist()
    _choose(shell, "next")
    assert shell.molecule_list.currentRow() == 1
    _choose(shell, "previous")
    assert shell.molecule_list.currentRow() == 0
    _choose(shell, "next-undecided")
    assert shell.molecule_list.currentRow() == 1
    _choose(shell, "grid")
    assert shell.status_message == "Grid hidden"
    _press(qtbot, shell, "Key_G")
    assert shell.status_message == "Grid shown"
    _choose(shell, "jump")
    from_menu = shell.status_message
    _press(qtbot, shell, "Key_Return")
    assert from_menu == shell.status_message and from_menu.startswith("Jump to movie spot")
    assert project.read_labels().tolist() == before  # none of them writes


# --- one undo step per edit, named as the list names the molecule (#1939) ---------


def _names(project, condition_id) -> tuple[str, ...]:
    from tether.project.conditions import read_category_list

    return read_category_list(project.path, condition_id).categories


def _undo_facts(project, keys):
    """What the edits below write, read from the store: windows, categories, reasons, tags, list."""
    from tether.services.curation import curation_snapshot, molecule_tags

    (condition_id,) = project.molecules_by_condition()
    return (
        tuple(_window(project, key) for key in keys),
        tuple(_category(project, key) for key in keys),
        tuple(curation_snapshot(project.path, key) for key in keys),
        tuple(molecule_tags(project.path, key) for key in keys),
        _names(project, condition_id),
    )


#: Each edit as the keys or calls that set molecule 0 up, the edit, and the name of its undo step.
UNDO_STEPS = {
    "category": (("Key_1",), "Key_2", "category 2 (class 2) of mol-0"),
    "category clearing": (("Key_1",), "Key_0", "category clearing of mol-0"),
    "window start": ((), "Key_Equal", "analysis window of mol-0"),
    "window end": ((), "Key_BracketLeft", "analysis window of mol-0"),
    "window reset": (("Key_Equal",), "Key_R", "analysis window reset of mol-0"),
    "photobleach": ((), "Key_P", "photobleach mark of mol-0"),
    "reject reason": (
        ("Key_Backspace",),
        lambda shell: shell.set_reject_reason("artifact"),
        "reject reason of mol-0",
    ),
    "tag added": ((), lambda shell: shell.add_tag("revisit"), "tag “revisit” of mol-0"),
    "tag removed": (
        (lambda shell: shell.add_tag("odd"), lambda shell: shell.add_tag("revisit")),
        lambda shell: shell.remove_tag("odd"),
        "removal of tag “odd” of mol-0",
    ),
    "category add": (
        (),
        lambda shell: shell.add_category("a & b"),
        "add of category “a & b”",
    ),
    "category rename": (
        ("Key_1",),
        lambda shell: shell.rename_category("class 1", "static"),
        "rename of category “class 1” to “static”",
    ),
    "category move": (
        ("Key_1",),
        lambda shell: shell.move_category("class 1", 1),
        "move of category “class 1”",
    ),
    "category removal": (
        ("Key_1",),
        lambda shell: shell.remove_category("class 1"),
        "removal of category “class 1”",
    ),
}


def _act(qtbot, shell, edit) -> None:
    """Press the key ``edit``, or call it with the shell."""
    if callable(edit):
        assert edit(shell), shell.status_message
    else:
        _press(qtbot, shell, edit)


@pytest.mark.parametrize("name", list(UNDO_STEPS))
def test_each_edit_is_one_named_undo_step(shell, qtbot, tmp_path, name) -> None:
    project, keys = _loaded(shell, tmp_path)
    setup, edit, step = UNDO_STEPS[name]
    for each in setup:
        _act(qtbot, shell, each)
    steps = shell.undo_stack.undo_count
    before = _undo_facts(project, keys)

    _act(qtbot, shell, edit)
    after = _undo_facts(project, keys)
    assert after != before, shell.status_message
    assert shell.undo_stack.undo_count == steps + 1
    # A menu shows "&&" as one "&"; a lone one would underline the next letter.
    assert shell.undo_action.text() == "&Undo " + step.replace("&", "&&")

    shell.undo_action.trigger()
    assert _undo_facts(project, keys) == before
    assert shell.status_message == f"Undo {step}"
    assert shell.redo_action.text() == "&Redo " + step.replace("&", "&&")

    shell.redo_action.trigger()
    assert _undo_facts(project, keys) == after
    assert shell.status_message == f"Redo {step}"


def test_a_started_category_list_is_one_undo_step(shell, tmp_path) -> None:
    project, _keys = _loaded(shell, tmp_path)
    (condition_id,) = project.molecules_by_condition()
    project.set_category_list(condition_id, [])

    assert shell.start_category_list(["static", "dynamic"], "Use a starter set").ok
    assert shell.undo_action.text() == "&Undo start of the category list"
    assert shell.undo(), shell.status_message
    assert _names(project, condition_id) == ()
    assert shell.redo(), shell.status_message
    assert _names(project, condition_id) == ("static", "dynamic")


def test_undo_of_a_category_rename_gives_every_molecule_its_name_back(
    shell, qtbot, tmp_path
) -> None:
    from tether.project.molecule_edits import read_molecule_audit

    project, keys = _loaded(shell, tmp_path)
    (condition_id,) = project.molecules_by_condition()
    for row, key_name in ((0, "Key_1"), (1, "Key_2"), (2, "Key_1")):
        shell.molecule_list.setCurrentRow(row)
        _press(qtbot, shell, key_name)
    assert shell.rename_category("class 1", "static").ok
    assert [_category(project, key) for key in keys] == ["static", "class 2", "static"]
    logged = read_molecule_audit(project.path).shape[0]

    assert shell.undo(), shell.status_message

    assert _names(project, condition_id) == tuple(CATEGORIES)
    assert [_category(project, key) for key in keys] == ["class 1", "class 2", "class 1"]
    # The list and the number keys show the earlier name again.
    assert [state.category for state in shell.molecule_view.states] == [
        "class 1",
        "class 2",
        "class 1",
    ]
    assert dict(shell.cheatsheet.rows)["1"] == "Assign category 1 (class 1)"
    # Only the two renamed molecules gained a row, and none was removed.
    audit = read_molecule_audit(project.path)[logged:]
    assert [row["reason"].decode() for row in audit] == ["undo", "undo"]

    # The steps before the rename still undo: the assignment of molecule 2.
    assert shell.undo(), shell.status_message
    assert [_category(project, key) for key in keys] == ["class 1", "class 2", ""]


def test_a_rename_that_stops_part_way_leaves_no_step_that_would_hide_it(
    shell, qtbot, tmp_path, monkeypatch
) -> None:
    from tether.project.core import Project

    project, keys = _loaded(shell, tmp_path)
    for row in (0, 1):
        shell.molecule_list.setCurrentRow(row)
        _press(qtbot, shell, "Key_1")
    assert shell.add_category("late").ok
    shell.molecule_list.setCurrentRow(2)
    _press(qtbot, shell, "Key_Space")
    write = Project.set_category

    def refuse_the_second(self, key, *args, **kwargs):
        if key == keys[1]:
            raise OSError("the disk is full")
        return write(self, key, *args, **kwargs)

    monkeypatch.setattr(Project, "set_category", refuse_the_second)
    assert not shell.rename_category("class 1", "static").ok
    assert [_category(project, key) for key in keys] == ["static", "class 1", ""]

    # The list and both molecules changed by a step no entry holds; the accept of the
    # third molecule is the one step left.
    assert shell.undo_stack.undo_count == 1
    assert shell.undo_action.text() == "&Undo accept mol-2"


def test_an_undo_over_a_list_changed_since_is_refused(shell, tmp_path) -> None:
    project, _keys = _loaded(shell, tmp_path)
    (condition_id,) = project.molecules_by_condition()
    assert shell.add_category("static").ok
    project.add_category(condition_id, "from elsewhere")

    assert not shell.undo()

    assert shell.status_message.startswith("Undo unavailable: add of category “static” was changed")
    assert _names(project, condition_id)[-2:] == ("static", "from elsewhere")
    assert not shell.undo_action.isEnabled()


def test_an_undone_rename_checks_the_lock_before_each_molecule(
    shell, qtbot, tmp_path, monkeypatch
) -> None:
    project, keys = _loaded(shell, tmp_path)
    for row in (0, 1):
        shell.molecule_list.setCurrentRow(row)
        _press(qtbot, shell, "Key_1")
    assert shell.rename_category("class 1", "static").ok
    checks = []

    def lose_the_lock_at_the_second_molecule(_project, _nonce):
        checks.append(1)
        if len(checks) == 3:  # the step's own check, then one for each molecule
            raise RuntimeError("the lock changed hands")

    monkeypatch.setattr(shell, "_guard_session_write", lose_the_lock_at_the_second_molecule)
    assert not shell.undo()

    assert [_category(project, key) for key in keys] == ["class 1", "static", ""]
    assert "the lock changed hands" in shell.status_message
    # Written part way, so no step of these molecules or of the list is left.
    assert shell.undo_stack.undo_count == 0 and shell.undo_stack.redo_count == 0


def test_undo_of_a_tag_puts_it_back_in_its_place_and_shows_it(shell, tmp_path) -> None:
    from tether.project.molecule_edits import read_tag_audit

    project, _keys = _loaded(shell, tmp_path)
    for tag in ("odd", "revisit", "figure 2"):
        assert shell.add_tag(tag)
    panel = shell.trace_dock.tags
    panel.remove("odd")
    assert panel.tags == ("revisit", "figure 2")
    logged = read_tag_audit(project.path).shape[0]
    shell.molecule_list.setCurrentRow(1)

    assert shell.undo(), shell.status_message

    # The molecule is selected again, and its row and the dock show the stored tags.
    assert shell.molecule_list.currentRow() == 0
    assert panel.tags == ("odd", "revisit", "figure 2")
    assert shell.molecule_view.state(0).tags == ("odd", "revisit", "figure 2")
    assert "odd" in panel.completions()
    audit = read_tag_audit(project.path)[logged:]
    assert [(row["event"].decode(), row["reason"].decode()) for row in audit] == [
        ("add_tag", "undo")
    ]

    # The three adds go back one at a time, newest first.
    assert shell.undo() and shell.undo() and shell.undo(), shell.status_message
    assert panel.tags == ()
    assert not shell.undo_action.isEnabled()


def test_undo_of_a_tag_leaves_a_row_that_had_it_before(shell, tmp_path) -> None:
    """Two rows can share a molecule and differ in tags; each gets its own back."""
    import h5py

    from tether.services.curation import stored_rows

    project, keys = _store(tmp_path)
    with h5py.File(project.path, "r+") as f:
        table = f["molecules/table"]
        row = table[1]
        row["molecule_key"] = keys[0]
        row["tags"] = "revisit"
        table[1] = row
    assert shell.load_project(project.path) is not None
    shell.molecule_list.setCurrentRow(0)

    assert shell.add_tag("revisit")
    assert [m.tags for m in stored_rows(project.path, keys[:1])] == [("revisit",), ("revisit",)]
    assert shell.undo(), shell.status_message
    assert [m.tags for m in stored_rows(project.path, keys[:1])] == [(), ("revisit",)]
