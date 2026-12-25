# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""Free tags of molecules in the application window (#634, PRD §7.6).

One test, or more, per acceptance criterion of #634 that the window meets, on real
``.tether`` stores and headless under ``pytest-qt``:

* a tag added in the trace dock is stored in the project and is shown after reopening;
* the molecule-list filter "Tag: …" lists exactly the molecules that carry the tag;
* adding or removing a tag changes neither the curation state nor the category nor the
  ranker's labels;
* a tag with a comma is refused with a message, and a pipeline tag cannot be removed;
* the row is off in a read-only project;
* after a write that failed part way, each row shows the tags the project holds (#1870).

The Conditions dialog's tags and the row itself are tested in ``tests/test_gui_tags.py``.
"""

from __future__ import annotations

import importlib.util

import h5py
import numpy as np
import pytest

from tether.io.schema import TABLE
from tether.project import labels
from tether.project import molecule_edits as M

_HAS_QT = all(importlib.util.find_spec(m) is not None for m in ("pyqtgraph", "PySide6"))
pytestmark = [
    pytest.mark.gui,
    pytest.mark.skipif(not _HAS_QT, reason="pyqtgraph/PySide6 not installed"),
]

N_FRAMES = 30


def _text(value: object) -> str:
    return value.decode("utf-8") if isinstance(value, bytes) else str(value)


def _store(tmp_path):
    from _analysis_store import build_store_with_channels

    rng = np.random.default_rng(634)
    donor = rng.normal(600.0, 15.0, size=(4, N_FRAMES))
    acceptor = rng.normal(400.0, 15.0, size=(4, N_FRAMES))
    return build_store_with_channels(tmp_path, donor, acceptor, name="tags.tether")


@pytest.fixture
def shell(qapp, qtbot):
    from tether.gui.shell import TetherShell

    s = TetherShell(advance_after_curation=False)
    qtbot.addWidget(s.window)
    yield s
    s.close()


def _loaded(shell, tmp_path):
    project, keys = _store(tmp_path)
    assert shell.load_project(project.path) is not None
    shell.molecule_list.setCurrentRow(0)
    return project, keys


def _type_tag(qtbot, shell, text: str) -> None:
    """Type ``text`` in the focused tag field and press Enter, as a curator does.

    The field must hold the focus: the curation keymap exempts the focused text field, so
    the Enter that the field leaves unhandled never reaches the list as a jump.
    """
    from pyqtgraph.Qt import QtCore, QtWidgets

    field = shell.trace_dock.tags.field
    shell.window.show()
    qtbot.waitExposed(shell.window)
    shell.window.activateWindow()
    field.setFocus()
    qtbot.waitUntil(lambda: QtWidgets.QApplication.focusWidget() is field)
    qtbot.keyClicks(field, text)
    qtbot.keyClick(field, QtCore.Qt.Key.Key_Return)


def _stored_tags(path) -> list[str]:
    with h5py.File(path, "r") as f:
        return [_text(v) for v in f["molecules"][TABLE].fields("tags")[:]]


def _shown_rows(shell) -> list[int]:
    return [r for r in range(shell.molecule_list.count()) if shell.molecule_view.shown(r)]


def test_a_tag_added_in_the_dock_is_stored_and_shown_after_reopening(
    shell, qtbot, tmp_path
) -> None:
    project, keys = _loaded(shell, tmp_path)
    panel = shell.trace_dock.tags
    assert panel.field.isEnabled()
    _type_tag(qtbot, shell, "revisit")

    assert _stored_tags(project.path)[0] == "revisit"
    assert panel.tags == ("revisit",)
    assert panel.field.text() == ""  # written, so the field is empty for the next tag
    assert shell.status_message.startswith("Tag 'revisit' added to "), shell.status_message
    assert shell.molecule_list.currentRow() == 0
    audit = M.read_tag_audit(project.path)
    assert [_text(v) for v in audit["molecule_key"]] == [keys[0]]

    shell.close_project()
    assert shell.load_project(project.path) is not None
    shell.molecule_list.setCurrentRow(0)
    assert shell.trace_dock.tags.tags == ("revisit",)
    shell.molecule_list.setCurrentRow(1)
    assert shell.trace_dock.tags.tags == ()


def test_the_tag_filter_lists_exactly_the_molecules_that_carry_the_tag(
    shell, qtbot, tmp_path
) -> None:
    from tether.gui.molecule_list import TAG_FILTER_PREFIX

    project, _keys = _loaded(shell, tmp_path)
    for row in (1, 3):
        shell.molecule_list.setCurrentRow(row)
        assert shell.add_tag("figure 2 candidate")
    shell.molecule_list.setCurrentRow(2)
    assert shell.add_tag("odd baseline")

    view = shell.molecule_view
    assert f"{TAG_FILTER_PREFIX}figure 2 candidate" in view.filter_keys()
    view.set_filter(f"{TAG_FILTER_PREFIX}figure 2 candidate")
    assert _shown_rows(shell) == [1, 3]
    stored = _stored_tags(project.path)
    assert [r for r, t in enumerate(stored) if "figure 2 candidate" in t.split(",")] == [1, 3]

    # Removing the tag from the last molecules that carry it drops the filter: all are shown.
    for row in (1, 3):
        shell.molecule_list.setCurrentRow(row)
        assert shell.remove_tag("figure 2 candidate")
    assert f"{TAG_FILTER_PREFIX}figure 2 candidate" not in view.filter_keys()
    assert _shown_rows(shell) == [0, 1, 2, 3]


def test_tags_change_neither_curation_nor_category_nor_ranker_labels(
    shell, qtbot, tmp_path
) -> None:
    from pyqtgraph.Qt import QtCore

    project, keys = _loaded(shell, tmp_path)
    qtbot.keyClick(shell.molecule_list, QtCore.Qt.Key.Key_Space)  # accept molecule 0
    shell.molecule_list.setCurrentRow(0)
    before_labels = labels.read_labels(project.path).copy()
    with h5py.File(project.path, "r") as f:
        before = f["molecules"][TABLE][:]

    assert shell.add_tag("revisit")
    assert shell.remove_tag("revisit")
    assert shell.add_tag("keep")

    after_labels = labels.read_labels(project.path)
    assert after_labels.shape == before_labels.shape
    with h5py.File(project.path, "r") as f:
        after = f["molecules"][TABLE][:]
    assert np.array_equal(before["curation_label"], after["curation_label"])
    assert [_text(v) for v in before["category"]] == [_text(v) for v in after["category"]]
    assert np.array_equal(before["quality_class"], after["quality_class"], equal_nan=True)
    assert shell.molecule_view.state(0).curation == "accepted"


def test_a_tag_with_a_comma_is_refused_with_a_message(shell, qtbot, tmp_path) -> None:
    project, _keys = _loaded(shell, tmp_path)
    panel = shell.trace_dock.tags
    _type_tag(qtbot, shell, "odd, baseline")

    assert shell.status_message.startswith("Tag refused: "), shell.status_message
    assert "comma" in shell.status_message
    assert panel.field.text() == "odd, baseline"  # kept, so the curator can correct it
    assert _stored_tags(project.path)[0] == ""
    assert M.read_tag_audit(project.path).shape == (0,)


def test_a_click_removes_a_tag_and_a_pipeline_tag_stays(shell, qtbot, tmp_path) -> None:
    from pyqtgraph.Qt import QtCore

    project, _keys = _store(tmp_path)
    with h5py.File(project.path, "r+") as f:
        table = f["molecules"][TABLE]
        row = table[0]
        row["tags"] = "low-confidence-registration,revisit"
        table[0] = row
    assert shell.load_project(project.path) is not None
    shell.molecule_list.setCurrentRow(0)
    panel = shell.trace_dock.tags
    assert panel.tags == ("low-confidence-registration", "revisit")
    assert not panel.tag_button("low-confidence-registration").isEnabled()
    assert panel.tag_button("revisit").isEnabled()

    qtbot.mouseClick(panel.tag_button("revisit"), QtCore.Qt.MouseButton.LeftButton)

    assert _stored_tags(project.path)[0] == "low-confidence-registration"
    assert panel.tags == ("low-confidence-registration",)
    assert not shell.remove_tag("low-confidence-registration")
    assert shell.status_message.startswith("Tag removal refused: "), shell.status_message
    assert _stored_tags(project.path)[0] == "low-confidence-registration"


def test_the_field_completes_from_the_tags_the_project_uses(shell, qtbot, tmp_path) -> None:
    _loaded(shell, tmp_path)
    assert shell.add_tag("revisit")
    shell.molecule_list.setCurrentRow(2)
    assert "revisit" in shell.trace_dock.tags.completions()


def _fail_the_second_row_write(monkeypatch) -> None:
    """Make the store refuse the second ``/molecules`` row that is written, as a full disk does."""
    write = h5py.Dataset.__setitem__
    rows: list[object] = []

    def refuse_second(dataset, args, value) -> None:
        if dataset.name == f"/molecules/{TABLE}":
            rows.append(args)
            if len(rows) == 2:
                raise OSError("no space left on device")
        write(dataset, args, value)

    monkeypatch.setattr(h5py.Dataset, "__setitem__", refuse_second)


@pytest.mark.parametrize("selected", [0, 1])
@pytest.mark.parametrize("add", [True, False])
def test_after_a_write_that_failed_part_way_each_row_shows_its_stored_tags(
    shell, tmp_path, monkeypatch, add, selected
) -> None:
    from tether.gui.molecule_list import TAG_FILTER_PREFIX

    # Rows 0 and 1 are one molecule, as when the same file is extracted twice.
    project, keys = _store(tmp_path)
    with h5py.File(project.path, "r+") as f:
        table = f["molecules"][TABLE]
        for i in (0, 1):
            row = table[i]
            row["molecule_key"] = keys[0]
            row["tags"] = "pilot" if add else "pilot,revisit"
            table[i] = row
    assert shell.load_project(project.path) is not None
    shell.molecule_list.setCurrentRow(selected)

    with monkeypatch.context() as patch:
        _fail_the_second_row_write(patch)
        assert not (shell.add_tag if add else shell.remove_tag)("revisit")

    stored = [tuple(t.split(",")) if t else () for t in _stored_tags(project.path)]
    assert sorted(stored[:2]) == [("pilot",), ("pilot", "revisit")]  # one row of the two
    view = shell.molecule_view
    assert [view.state(r).tags for r in range(4)] == stored
    assert shell.trace_dock.tags.tags == stored[selected]
    assert f"{TAG_FILTER_PREFIX}revisit" in view.filter_keys()
    assert "revisit" in shell.trace_dock.tags.completions()
    verb = "Tag" if add else "Tag removal"
    assert shell.status_message.startswith(f"{verb} failed: "), shell.status_message
    assert "no space left on device" in shell.status_message


def test_the_row_is_off_in_a_read_only_project(shell, qtbot, tmp_path) -> None:
    from tether.project import lock

    project, _keys = _store(tmp_path)
    other = lock.acquire(
        project.path, identity=lock.LockIdentity(host="OTHER-HOST", user="other", pid=999)
    )
    try:
        assert shell.load_project(project.path) is not None
        shell.molecule_list.setCurrentRow(0)
        panel = shell.trace_dock.tags
        assert not panel.field.isEnabled()
        assert panel.field.toolTip().startswith("Not available: the project is read-only: ")
        assert not shell.add_tag("revisit")
        assert shell.status_message.startswith("Tag unavailable: project is read-only")
        assert _stored_tags(project.path)[0] == ""
    finally:
        assert lock.release(project.path, other)
