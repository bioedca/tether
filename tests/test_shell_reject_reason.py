# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""The reject reason in the application window (#1496, PRD §7.2).

One test, or one parametrized case, per acceptance criterion of #1496 that the window
meets, on real ``.tether`` stores and headless under ``pytest-qt``:

* a reject, then a reason chosen in the trace dock, reads back from ``reject_record_of``;
* ``other`` with no note is refused with a message, and nothing is written;
* a reject with no choice still records ``unspecified``;
* an undo after a reason change gives back the earlier reason row;
* ``tether label reject`` writes the same row as the window for the same molecule and code.

A second reject key press on a rejected molecule keeps the reason it has, and an undo of
that press leaves the molecule as it was before it (#1757).

**Set reason** is off, through its requirement gate, for every molecule that is not
rejected, and at the default layout the note field shows its placeholder whole (#1965).

The dock row itself (what it shows, when its controls are on) is tested here too. The
command line alone is tested in ``tests/test_cli_label_reject.py``.
"""

from __future__ import annotations

import importlib.util

import numpy as np
import pytest

pytest.importorskip("h5py")

from tether.gui.reject_reason import (  # noqa: E402
    CHOOSE_A_REASON_TEXT,
    NO_MOLECULE_TEXT,
    NO_REJECT_TEXT,
)
from tether.project import labels  # noqa: E402

_HAS_QT = all(importlib.util.find_spec(m) is not None for m in ("pyqtgraph", "PySide6"))
pytestmark = [
    pytest.mark.gui,
    pytest.mark.skipif(not _HAS_QT, reason="pyqtgraph/PySide6 not installed"),
]

N_FRAMES = 40


def _text(value: object) -> str:
    return value.decode("utf-8") if isinstance(value, bytes) else str(value)


def _store(tmp_path, name: str = "reasons.tether"):
    """A real ``.tether`` with three molecules, the same keys for the same ``name``."""
    from _analysis_store import build_store_with_channels

    rng = np.random.default_rng(1496)
    donor = rng.normal(600.0, 15.0, size=(3, N_FRAMES))
    acceptor = rng.normal(400.0, 15.0, size=(3, N_FRAMES))
    tmp_path.mkdir(parents=True, exist_ok=True)
    return build_store_with_channels(tmp_path, donor, acceptor, name=name)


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


def _reject(qtbot, shell) -> None:
    from pyqtgraph.Qt import QtCore

    qtbot.keyClick(shell.molecule_list, QtCore.Qt.Key.Key_Backspace)


def _choose(shell, reason: str, note: str = "") -> None:
    """Choose ``reason`` and ``note`` in the dock's row and click **Set reason**."""
    panel = shell.trace_dock.reject_reason
    panel.choose(reason, note)
    panel.apply_button.click()


def _reason(path, key) -> tuple[str, str]:
    record = labels.reject_record_of(path, key)
    assert record is not None
    return _text(record["reason"]), _text(record["note"])


def _rows(path) -> tuple[int, int]:
    """How many rows the label log and the reject log hold."""
    return labels.read_labels(path).shape[0], labels.read_reject_log(path).shape[0]


# --- the acceptance criteria ------------------------------------------------------------


def test_a_reason_chosen_in_the_dock_reads_back_from_the_reject_record(
    shell, qtbot, tmp_path
) -> None:
    project, keys = _loaded(shell, tmp_path)
    _reject(qtbot, shell)
    panel = shell.trace_dock.reject_reason
    assert panel.reason == "unspecified"
    assert panel.apply_button.isEnabled()

    _choose(shell, "multiple-molecules")

    assert _reason(project.path, keys[0]) == ("multiple-molecules", "")
    assert labels.curation_label_of(project.path, keys[0]) == labels.CurationLabel.REJECT
    assert shell.status_message.startswith("Reject reason of "), shell.status_message
    assert panel.reason == "multiple-molecules"
    assert panel.current_label.text() == "multiple-molecules"
    # The keys go back to the list, so the next Space accepts rather than pressing the button.
    assert shell.window.focusWidget() in (None, shell.molecule_list)


def test_other_with_no_note_is_refused_with_a_message_and_writes_nothing(
    shell, qtbot, tmp_path
) -> None:
    project, keys = _loaded(shell, tmp_path)
    _reject(qtbot, shell)
    before = _rows(project.path)

    _choose(shell, "other", "   ")

    assert _rows(project.path) == before
    assert shell.status_message.startswith("Reject reason refused: "), shell.status_message
    assert "'other' needs a note" in shell.status_message
    assert _reason(project.path, keys[0]) == ("unspecified", "")
    assert not shell.undo_action.isEnabled() or "reject reason" not in shell.undo_action.text()

    # With a note it is written.
    _choose(shell, "other", "two spots merge")
    assert _reason(project.path, keys[0]) == ("other", "two spots merge")
    assert shell.trace_dock.reject_reason.current_label.text() == "other — two spots merge"


def test_a_reject_with_no_choice_still_records_unspecified(shell, qtbot, tmp_path) -> None:
    project, keys = _loaded(shell, tmp_path)
    _reject(qtbot, shell)
    assert _reason(project.path, keys[0]) == ("unspecified", "")
    assert shell.trace_dock.reject_reason.current_label.text() == "unspecified"


def test_an_undo_after_a_reason_change_gives_back_the_earlier_reason_row(
    shell, qtbot, tmp_path
) -> None:
    project, keys = _loaded(shell, tmp_path)
    _reject(qtbot, shell)
    _choose(shell, "artifact", "drift at 40 s")
    _choose(shell, "low-signal")
    assert _reason(project.path, keys[0]) == ("low-signal", "")
    assert shell.undo_action.text() == "&Undo reject reason of mol-0"
    labels_before, log_before = _rows(project.path)

    assert shell.undo(), shell.status_message

    assert _reason(project.path, keys[0]) == ("artifact", "drift at 40 s")
    assert shell.trace_dock.reject_reason.reason == "artifact"
    labels_after, log_after = _rows(project.path)
    assert (labels_after, log_after) == (labels_before + 1, log_before + 1)  # rows only gained

    assert shell.redo(), shell.status_message
    assert _reason(project.path, keys[0]) == ("low-signal", "")
    assert shell.trace_dock.reject_reason.reason == "low-signal"

    # Two more undos take back the first reason change, then the reject itself.
    assert shell.undo() and shell.undo(), shell.status_message
    assert _reason(project.path, keys[0]) == ("unspecified", "")
    assert shell.undo(), shell.status_message
    assert labels.curation_label_of(project.path, keys[0]) == labels.CurationLabel.UNCURATED
    assert shell.trace_dock.reject_reason.reason is None


def test_the_command_line_writes_the_same_row_as_the_window(shell, qtbot, tmp_path) -> None:
    from tether.cli import main

    # Two copies of one store: the window holds the lock of the first.
    window_project, keys = _store(tmp_path / "window")
    cli_project, cli_keys = _store(tmp_path / "cli")
    assert keys == cli_keys
    assert shell.load_project(window_project.path) is not None
    assert shell.set_curator_name("ana")
    shell.molecule_list.setCurrentRow(1)
    _reject(qtbot, shell)
    _choose(shell, "other", "aggregate")

    assert labels.reject(cli_project.path, keys[1], labeler="ana") is not None
    code = main(
        [
            "label",
            "reject",
            str(cli_project.path),
            "--molecule",
            keys[1],
            "--reason",
            "other",
            "--note",
            "aggregate",
            "--by",
            "ana",
        ]
    )
    assert code == 0

    window = labels.reject_record_of(window_project.path, keys[1])
    cli = labels.reject_record_of(cli_project.path, keys[1])
    assert window is not None and cli is not None
    for name in window.dtype.names or ():
        if name == "timestamp":
            continue
        if name == "value":
            assert np.isnan(window[name]) and np.isnan(cli[name])
        else:
            assert _text(window[name]) == _text(cli[name]), name
    # And the label rows the two wrote agree, apart from when.
    window_rows = labels.read_labels(window_project.path)
    cli_rows = labels.read_labels(cli_project.path)
    assert window_rows.shape == cli_rows.shape
    for name in window_rows.dtype.names or ():
        if name != "timestamp":
            assert [_text(v) for v in window_rows[name]] == [_text(v) for v in cli_rows[name]]


# --- a second reject key press (#1757) ---------------------------------------------


def test_a_second_reject_key_press_keeps_the_chosen_reason(shell, qtbot, tmp_path) -> None:
    project, keys = _loaded(shell, tmp_path)
    _reject(qtbot, shell)
    _choose(shell, "artifact", "drift at 40 s")
    shell.molecule_list.setFocus()

    _reject(qtbot, shell)

    assert _reason(project.path, keys[0]) == ("artifact", "drift at 40 s")
    assert labels.curation_label_of(project.path, keys[0]) == labels.CurationLabel.REJECT
    assert shell.trace_dock.reject_reason.reason == "artifact"


def test_an_undo_after_a_second_reject_key_press_leaves_the_molecule_as_before_it(
    shell, qtbot, tmp_path
) -> None:
    project, keys = _loaded(shell, tmp_path)
    _reject(qtbot, shell)
    _choose(shell, "low-signal")
    shell.molecule_list.setFocus()
    _reject(qtbot, shell)
    assert shell.undo_action.text() == "&Undo reject mol-0"

    assert shell.undo(), shell.status_message

    assert labels.curation_label_of(project.path, keys[0]) == labels.CurationLabel.REJECT
    assert _reason(project.path, keys[0]) == ("low-signal", "")
    assert shell.trace_dock.reject_reason.reason == "low-signal"
    # The next undo takes back the reason change, as before the second press.
    assert shell.undo(), shell.status_message
    assert _reason(project.path, keys[0]) == ("unspecified", "")


# --- the dock row --------------------------------------------------------------------


def test_the_row_offers_every_reason_but_threshold_and_keeps_its_keys(qtbot) -> None:
    from tether.gui.trace_dock import TraceDock

    with TraceDock() as dock:
        qtbot.addWidget(dock.widget)
        panel = dock.reject_reason
        assert panel.choices == tuple(c for c in labels.REJECT_REASONS if c != "threshold")
        box = panel.reason_box
        assert [box.itemText(i) for i in range(box.count())] == list(panel.choices)
        # The curation key filter exempts it, as it does the molecule filter.
        assert box.property("tetherTextEntry") is True
        assert not panel.apply_button.isEnabled()  # no molecule shown


def test_the_row_shows_a_threshold_reject_with_its_value_and_offers_no_threshold(
    shell, tmp_path
) -> None:
    project, keys = _loaded(shell, tmp_path)
    project.reject(keys[0], reason="threshold", value=0.25, labeler="ana")
    shell.molecule_list.setCurrentRow(1)
    shell.molecule_list.setCurrentRow(0)
    panel = shell.trace_dock.reject_reason
    # The list marks the row from the store's first read; read the states again.
    shell._queue_states_refresh()
    shell._refresh_states_if_due()

    assert panel.reason == "threshold"
    assert panel.current_label.text() == "threshold (value 0.25)"
    # The list selects no code, so Set reason waits for a choice rather than replacing the
    # threshold reject with "unspecified"; the list and the note field stay on.
    assert panel.reason_box.currentIndex() == -1
    assert panel.reason_box.isEnabled() and panel.note_field.isEnabled()
    assert not panel.apply_button.isEnabled()
    assert panel.apply_button.toolTip() == CHOOSE_A_REASON_TEXT
    before = _rows(project.path)
    panel.apply_button.click()
    assert _rows(project.path) == before

    panel.choose("artifact")
    assert panel.apply_button.isEnabled()
    panel.apply_button.click()
    assert _reason(project.path, keys[0]) == ("artifact", "")

    assert shell.undo(), shell.status_message
    record = labels.reject_record_of(project.path, keys[0])
    assert _text(record["reason"]) == "threshold" and float(record["value"]) == 0.25


@pytest.mark.parametrize(
    ("reason", "value", "note", "line"),
    [
        ("threshold", 0.94, "ranker model of condition c, version " + "0f" * 32, None),
        ("other", None, "drift < 2 px & <b>then</b> a jump " * 40, "whole"),
        ("other", None, "x" * 2000, "whole"),  # a note with no place to wrap
    ],
    ids=["threshold", "words", "one-word"],
)
def test_no_note_makes_the_window_wider(
    shell, qtbot, qapp, tmp_path, reason, value, note, line
) -> None:
    # #1920: the line showed the whole note, so its width was the least width of the window.
    project, keys = _loaded(shell, tmp_path)
    label = shell.trace_dock.reject_reason.current_label
    shell.show()
    qapp.processEvents()  # the Browser takes its width after the window shows (#2332)
    shell.window.layout().activate()
    before = (shell.window.width(), shell.window.minimumSizeHint().width())
    shell._curation_project.reject(keys[0], reason=reason, note=note, value=value, labeler="ana")
    shell._queue_states_refresh()
    shell._refresh_states_if_due()
    qtbot.wait(50)
    assert shell.trace_dock.reject_reason.reason == reason
    shell.window.layout().activate()
    assert (shell.window.width(), shell.window.minimumSizeHint().width()) == before
    if line is None:
        assert label.text() == label.shown_text() == "threshold (value 0.94)"
    else:
        assert label.text() == f"other — {note}"
        assert label.shown_text().endswith("…") and label.shown_text().startswith("other — ")

    # The tooltip and a screen reader get the whole note; the tooltip wraps it.
    from pyqtgraph.Qt import QtGui

    tip = QtGui.QTextDocument()
    tip.setHtml(label.toolTip())
    lines = tip.toPlainText().splitlines()
    assert max(map(len, lines)) <= 100
    assert "".join(note.split()) in "".join("".join(lines).split())
    assert label.accessibleDescription().endswith(note)


def test_the_row_is_off_for_a_molecule_that_is_not_rejected(shell, qtbot, tmp_path) -> None:
    project, keys = _loaded(shell, tmp_path)
    panel = shell.trace_dock.reject_reason
    assert panel.reason is None
    assert panel.current_label.text() == "not rejected"
    for control in panel.controls:
        assert not control.isEnabled()
        assert control.toolTip() == NO_REJECT_TEXT
        assert control.accessibleDescription() == NO_REJECT_TEXT
    before = _rows(project.path)

    assert not shell.set_reject_reason("artifact")

    assert shell.status_message == "Reject reason unavailable: mol-0 is not rejected"
    assert _rows(project.path) == before


def test_the_same_reason_again_writes_nothing(shell, qtbot, tmp_path) -> None:
    project, keys = _loaded(shell, tmp_path)
    _reject(qtbot, shell)
    _choose(shell, "artifact")
    before = _rows(project.path)
    undo_text = shell.undo_action.text()

    assert not shell.set_reject_reason("artifact")

    assert _rows(project.path) == before
    assert shell.status_message == "Reject reason of mol-0 is artifact already; nothing written"
    assert shell.undo_action.text() == undo_text


def test_the_row_follows_the_selection(shell, qtbot, tmp_path) -> None:
    project, keys = _loaded(shell, tmp_path)
    _reject(qtbot, shell)
    _choose(shell, "low-signal")
    panel = shell.trace_dock.reject_reason

    shell.molecule_list.setCurrentRow(1)
    assert panel.reason is None
    shell.molecule_list.setCurrentRow(0)
    assert panel.reason == "low-signal"
    assert panel.reason_box.currentText() == "low-signal"


def test_the_row_is_off_in_a_read_only_project(shell, qtbot, tmp_path) -> None:
    from tether.project import lock

    project, keys = _store(tmp_path)
    labels.reject(project.path, keys[0], reason="artifact", labeler="ana")
    other = lock.acquire(
        project.path, identity=lock.LockIdentity(host="OTHER-HOST", user="other", pid=999)
    )
    try:
        assert shell.load_project(project.path) is not None
        shell.molecule_list.setCurrentRow(0)
        panel = shell.trace_dock.reject_reason
        assert panel.reason == "artifact"  # still shown
        for control in panel.controls:
            assert not control.isEnabled()
            assert control.toolTip().startswith("Not available: the project is read-only: ")

        assert not shell.set_reject_reason("low-signal")
        assert shell.status_message.startswith("Reject reason unavailable: project is read-only")
    finally:
        assert lock.release(project.path, other)


def test_enter_in_the_note_field_sets_the_reason_and_jumps_nowhere(
    shell, qtbot, tmp_path, monkeypatch
) -> None:
    # The focus goes back to the list only after Enter is handled: moved while Enter was still
    # on its way up the widgets, the curation keymap read it as a jump to the movie spot.
    from pyqtgraph.Qt import QtCore, QtWidgets

    from tether.gui.curation import CurationController

    project, keys = _loaded(shell, tmp_path)
    _reject(qtbot, shell)
    shell.window.show()
    qtbot.waitExposed(shell.window)
    shell.window.activateWindow()
    panel = shell.trace_dock.reject_reason
    panel.choose("low-signal", "dim acceptor")
    panel.note_field.setFocus()
    qtbot.waitUntil(lambda: QtWidgets.QApplication.focusWidget() is panel.note_field)
    dispatched: list[object] = []
    real_dispatch = CurationController.dispatch

    def record(self, command):
        dispatched.append(command)
        return real_dispatch(self, command)

    monkeypatch.setattr(CurationController, "dispatch", record)

    qtbot.keyClick(panel.note_field, QtCore.Qt.Key.Key_Return)

    assert dispatched == []
    qtbot.waitUntil(lambda: QtWidgets.QApplication.focusWidget() is shell.molecule_list)
    assert _reason(project.path, keys[0]) == ("low-signal", "dim acceptor")
    assert shell.status_message == "Reject reason of mol-0: low-signal"
    assert shell.molecule_list.currentRow() == 0


def test_a_refresh_of_the_list_keeps_a_choice_not_yet_set(shell, qtbot, tmp_path) -> None:
    project, keys = _loaded(shell, tmp_path)
    _reject(qtbot, shell)
    panel = shell.trace_dock.reject_reason
    panel.choose("other", "two spots")

    shell._queue_states_refresh()
    shell._refresh_states_if_due()

    assert panel.reason_box.currentText() == "other"
    assert panel.note_field.text() == "two spots"
    panel.apply_button.click()
    assert _reason(project.path, keys[0]) == ("other", "two spots")
    # Once written, the row shows the stored reason again.
    assert panel.current_label.text() == "other — two spots"


def test_with_no_project_the_row_says_a_project_is_needed(shell) -> None:
    from tether.gui.requirements import NO_PROJECT_TEXT

    panel = shell.trace_dock.reject_reason
    for control in panel.controls:
        assert not control.isEnabled()
        assert control.toolTip() == NO_PROJECT_TEXT


def test_with_no_molecule_shown_the_row_says_so(shell, tmp_path) -> None:
    _loaded(shell, tmp_path)
    shell.trace_dock.clear()
    panel = shell.trace_dock.reject_reason
    for control in panel.controls:
        assert not control.isEnabled()
        assert control.toolTip() == NO_MOLECULE_TEXT


def test_a_write_that_fails_says_so_and_keeps_the_row(shell, qtbot, tmp_path, monkeypatch) -> None:
    from tether.project import Project

    project, keys = _loaded(shell, tmp_path)
    _reject(qtbot, shell)
    before = _rows(project.path)

    def failing(self, key, **_kwargs):
        raise OSError("disk full")

    monkeypatch.setattr(Project, "reject", failing)
    panel = shell.trace_dock.reject_reason
    _choose(shell, "artifact")

    assert shell.status_message == "Reject reason failed: disk full"
    assert _rows(project.path) == before
    assert _reason(project.path, keys[0]) == ("unspecified", "")
    assert panel.reason == "unspecified"
    assert "reject reason" not in shell.undo_action.text()


# --- #1965: Set reason only for a rejected molecule, and a note field that fits ------------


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


def test_set_reason_is_off_through_its_gate_for_any_molecule_not_rejected(
    shell, qtbot, tmp_path
) -> None:
    from pyqtgraph.Qt import QtCore

    from tether.gui.requirements import PROJECT_OPEN, REQUIREMENT_PROPERTY

    _loaded(shell, tmp_path)
    panel = shell.trace_dock.reject_reason
    button = panel.apply_button
    # The requirement ratchet of #898 sees the button as gated, and a gate of the shell owns it.
    assert button.property(REQUIREMENT_PROPERTY) == PROJECT_OPEN
    assert any(gate.control is button for gate in shell.requirement_gates)

    def assert_off() -> None:
        assert panel.reason is None
        assert not button.isEnabled()
        assert button.toolTip() == NO_REJECT_TEXT
        assert button.accessibleDescription() == NO_REJECT_TEXT

    assert_off()  # undecided
    _reject(qtbot, shell)
    assert button.isEnabled()
    qtbot.keyClick(shell.molecule_list, QtCore.Qt.Key.Key_Space)
    assert_off()  # accepted
    shell.undo_action.trigger()
    assert button.isEnabled()  # rejected again
    shell.undo_action.trigger()
    assert_off()  # undecided again
    _reject(qtbot, shell)
    shell._unreject_button.click()
    assert_off()  # un-rejected
    shell.molecule_list.setCurrentRow(1)
    assert_off()  # another undecided molecule


def test_at_the_default_layout_the_note_placeholder_is_shown_whole(shell, qtbot, tmp_path) -> None:
    _loaded(shell, tmp_path)
    shell.set_section("curate")
    shell.window.show()  # at the size the shell gives a fresh window
    qtbot.waitExposed(shell.window)
    _reject(qtbot, shell)
    note = shell.trace_dock.reject_reason.note_field
    placeholder = note.placeholderText()

    assert placeholder == "Note (the reason 'other' needs one)"
    assert _shown_whole(note, placeholder)
