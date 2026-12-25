# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""Curate into a personal copy of a locked project, and merge its labels back (#637).

PRD §7.10 and §7.5. A curator who meets the read-only banner chooses **Curate into my own
copy…**: the shell copies the project, opens the copy writable and names the locked project in
the title and the status bar, while the locked project stays as it was. The owner's **File →
Merge labels from…** shows a preview whose counts equal what the merge then writes, writes
nothing on cancel, refuses a file of another project, and leaves each disagreement to the owner.

All ``@pytest.mark.gui``, headless (``QT_QPA_PLATFORM=offscreen``), over a real ``.tether``.
"""

from __future__ import annotations

import hashlib
import importlib.util

import numpy as np
import pytest

pytest.importorskip("h5py")

_HAS_QT = all(importlib.util.find_spec(m) is not None for m in ("pyqtgraph", "PySide6"))
_needs_qt = pytest.mark.skipif(not _HAS_QT, reason="pyqtgraph/PySide6 not installed")

pytestmark = [pytest.mark.gui, _needs_qt]


@pytest.fixture
def shell(qapp, qtbot):
    from tether.gui.shell import TetherShell

    s = TetherShell()
    qtbot.addWidget(s.window)
    yield s
    s.close()


def _store(tmp_path, name="rt.tether"):
    from _analysis_store import build_store_with_channels

    rng = np.random.default_rng(7)
    donor = rng.uniform(400.0, 800.0, size=(3, 12))
    acceptor = rng.uniform(200.0, 600.0, size=(3, 12))
    return build_store_with_channels(tmp_path, donor, acceptor, name=name)


def _foreign():
    from tether.project.lock import LockIdentity, local_identity

    return LockIdentity(host=f"{local_identity().host}-OTHER", user="alice", pid=4242)


def _sha(path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _labels(path):
    from tether.project.labels import read_labels

    return read_labels(path)


def test_the_read_only_banner_offers_a_personal_copy(shell, qtbot, tmp_path) -> None:
    from pyqtgraph.Qt import QtCore

    from tether.project import lock

    project, keys = _store(tmp_path)
    lock.acquire(project.path, identity=_foreign())
    before = _sha(project.path)
    assert shell.load_project(project.path) is not None
    assert shell.curation_project is None
    assert not shell.own_copy_button.isHidden()
    assert not shell.merge_labels_action.isEnabled()

    copy_path = tmp_path / "rt.mine.tether"
    opened = shell.curate_into_own_copy(copy_path)

    assert opened is not None
    assert shell.curation_project is not None
    assert shell.project_path == copy_path
    assert shell.personal_copy_of == project.path
    assert shell.read_only_banner.isHidden()
    assert shell.own_copy_button.isHidden()
    assert "personal copy of rt.tether" in shell.window.windowTitle()
    assert shell.personal_copy_label.text() == "Personal copy of rt.tether"
    assert not shell.personal_copy_label.isHidden()
    assert "Personal copy of rt.tether" in shell.status_message
    # The curation keys write to the copy; the locked project and its lock stay as they were.
    shell.molecule_list.setCurrentRow(0)
    qtbot.keyClick(shell.molecule_list, QtCore.Qt.Key.Key_Space)
    assert _labels(copy_path).shape[0] == 1
    assert _sha(project.path) == before
    assert lock.read_lock(project.path).identity == _foreign()

    # Another project clears the title and the status bar label.
    assert shell.close_project()
    assert shell.personal_copy_of is None
    assert shell.personal_copy_label.isHidden()
    assert "personal copy" not in shell.window.windowTitle()


def test_a_writable_session_offers_the_merge_not_the_copy(shell, tmp_path) -> None:
    project, _ = _store(tmp_path)
    assert shell.load_project(project.path) is not None
    assert shell.curation_project is not None
    assert shell.own_copy_button.isHidden()
    assert shell.merge_labels_action.isEnabled()
    assert shell.curate_into_own_copy(tmp_path / "x.tether") is None
    assert "only for a project that opened read-only" in shell.status_message
    assert not (tmp_path / "x.tether").exists()


def test_a_copy_refused_leaves_the_session_as_it_was(shell, tmp_path) -> None:
    from tether.project import lock

    project, _ = _store(tmp_path)
    lock.acquire(project.path, identity=_foreign())
    shell.load_project(project.path)
    taken = tmp_path / "taken.tether"
    taken.write_bytes(b"keep")
    assert shell.curate_into_own_copy(taken) is None
    assert "exists already" in shell.status_message
    assert shell.project_path == project.path
    assert shell.curation_project is None
    assert taken.read_bytes() == b"keep"


def _split_with_labels(project, keys):
    """A personal copy where ana rejects keys[0], accepts keys[1] and accepts keys[2]."""
    from tether.project.core import Project
    from tether.services.merge_curation import create_personal_copy

    copy = create_personal_copy(project.path, project.path.with_name("rt.ana.tether"))
    split = Project.open(copy.path)
    split.reject(keys[0], labeler="ana")
    split.accept(keys[1], labeler="ana")
    split.accept(keys[2], labeler="ana")
    return copy.path


def test_the_merge_shows_its_preview_then_writes_what_it_said(shell, tmp_path) -> None:
    from tether.project.labels import CurationLabel, curation_labels

    project, keys = _store(tmp_path)
    project.accept(keys[0], labeler="owner")
    split = _split_with_labels(project, keys)
    assert shell.load_project(project.path) is not None
    before = _labels(project.path)
    seen = []

    def confirm(previews):
        seen.extend(previews)
        assert _labels(project.path).shape == before.shape  # nothing written yet
        return True

    outcome = shell.merge_labels_from([split], confirm=confirm)

    assert outcome is not None
    (preview,) = seen
    (report,) = outcome.reports
    assert (preview.appended, preview.skipped_duplicate) == (report.appended, 0)
    assert preview.adopted == report.adopted == tuple(sorted((keys[1], keys[2])))
    assert preview.conflicts == report.conflicts
    after = _labels(project.path)
    assert after.shape[0] == before.shape[0] + preview.appended
    assert after[: before.shape[0]].tolist() == before.tolist()
    # The disagreement keeps the owner's accept; the two new decisions are adopted.
    labels = curation_labels(project.path)
    assert labels[keys[0]] == int(CurationLabel.ACCEPT)
    assert labels[keys[1]] == labels[keys[2]] == int(CurationLabel.ACCEPT)
    assert "3 label(s) added" in shell.status_message
    assert "1 molecule(s) where two curators disagree" in shell.status_message
    # The list shows the adopted states without a reopen.
    rows = [shell.molecule_view.state(i).curation for i in range(3)]
    assert rows == ["accepted", "accepted", "accepted"]


def test_a_cancelled_merge_writes_nothing(shell, tmp_path) -> None:
    project, keys = _store(tmp_path)
    split = _split_with_labels(project, keys)
    shell.load_project(project.path)
    before = _labels(project.path)
    assert shell.merge_labels_from([split], confirm=lambda previews: False) is None
    assert "nothing was written" in shell.status_message
    assert _labels(project.path).tolist() == before.tolist()


def test_a_file_changed_while_its_preview_is_open_is_not_merged(shell, tmp_path) -> None:
    from tether.project.core import Project

    project, keys = _store(tmp_path)
    split = _split_with_labels(project, keys)
    shell.load_project(project.path)
    before = _labels(project.path)

    def confirm(previews):
        Project.open(split).accept(keys[0], labeler="ana")  # the curator goes on curating
        return True

    assert shell.merge_labels_from([split], confirm=confirm) is None
    assert "changed since the preview" in shell.status_message
    assert _labels(project.path).tolist() == before.tolist()


def test_a_merge_that_fails_after_a_write_empties_the_undo_list(
    shell, qtbot, tmp_path, monkeypatch
) -> None:
    from pyqtgraph.Qt import QtCore

    import tether.services.merge_curation as merge_curation
    from tether.services.base import CommandFailed

    project, keys = _store(tmp_path)
    split = _split_with_labels(project, keys)
    shell.load_project(project.path)
    shell.molecule_list.setCurrentRow(0)
    qtbot.keyClick(shell.molecule_list, QtCore.Qt.Key.Key_Space)  # an owner accept to undo
    assert shell.undo_action.isEnabled()

    def refused(*args, **kwargs):
        raise merge_curation.RequestRefused("rt.ana.tether changed since the preview")

    monkeypatch.setattr(merge_curation, "merge_held", refused)
    assert shell.merge_labels_from([split], confirm=lambda p: True) is None
    assert shell.undo_action.isEnabled()  # refused before any write: the list still holds

    def failed(*args, **kwargs):
        raise CommandFailed("merge of rt.ben.tether failed: disk full")  # after a write

    monkeypatch.setattr(merge_curation, "merge_held", failed)
    assert shell.merge_labels_from([split], confirm=lambda p: True) is None
    assert "Merge labels failed: merge of rt.ben.tether failed" in shell.status_message
    assert not shell.undo_action.isEnabled()


def _finish_review(path):
    """Store the transition that a finished review writes: the project is ANALYSIS_READY."""
    from datetime import UTC, datetime

    import h5py

    from tether.project import correction_states as cs

    row = {
        "scope": cs.PROJECT_SCOPE,
        "from_state": cs.CorrectionState.CORRECTED_REVIEW.value,
        "event": cs.CorrectionEvent.FINISH_REVIEW.value,
        "to_state": cs.CorrectionState.ANALYSIS_READY.value,
        "by": "person",
        "actor": "owner",
        "detail": "{}",
        "timestamp": datetime.now(UTC).isoformat(timespec="microseconds"),
        "app_version": "test",
    }
    with h5py.File(path, "r+") as f:
        cs._append_open(f, row)


@pytest.mark.parametrize("fails", [False, True], ids=["merged", "a later file fails"])
def test_a_merge_with_analyze_open_updates_its_plot_and_the_readiness(
    shell, qtbot, tmp_path, monkeypatch, fails
) -> None:
    """An adopted reject leaves the plot, and the project goes back to its review (#1883)."""
    from tether.services import merge_curation
    from tether.services.base import CommandFailed

    project, keys = _store(tmp_path)
    split = _split_with_labels(project, keys)
    _finish_review(project.path)
    assert shell.load_project(project.path) is not None
    shell.set_section("analyze")
    section = shell.analysis_section
    assert section.outcome.results[0][1].n_molecules == 3
    assert shell.readiness.correction_state == "ANALYSIS_READY"
    if fails:
        merge = merge_curation.merge_held

        def stopped(*args, **kwargs):
            merge(*args, **kwargs)
            raise CommandFailed("merge of rt.ben.tether failed: disk full")

        monkeypatch.setattr(merge_curation, "merge_held", stopped)

    outcome = shell.merge_labels_from([split], confirm=lambda previews: True)

    assert (outcome is None) is fails
    said = shell.status_message
    assert said.startswith("Merge labels failed" if fails else "Merged labels from 1 file(s)")
    qtbot.waitUntil(lambda: section.outcome.results[0][1].n_molecules == 2)
    qtbot.waitUntil(lambda: shell.readiness.correction_state == "CORRECTED_REVIEW")
    # The redraw does not replace what the merge said: a model to retrain, or the failure.
    assert shell.status_message == said


def test_a_merge_outside_analyze_queues_the_redraw_of_its_plot(shell, qtbot, tmp_path) -> None:
    project, keys = _store(tmp_path)
    split = _split_with_labels(project, keys)
    assert shell.load_project(project.path) is not None
    section = shell.analysis_section
    shell.set_section("analyze")
    assert section.outcome.results[0][1].n_molecules == 3
    shell.set_section("curate")

    assert shell.merge_labels_from([split], confirm=lambda previews: True) is not None

    said = shell.status_message
    qtbot.waitUntil(lambda: section.outcome.results[0][1].n_molecules == 2)
    assert shell.status_message == said


def test_a_file_of_another_project_is_refused(shell, tmp_path) -> None:
    project, _ = _store(tmp_path)
    other_dir = tmp_path / "other"
    other_dir.mkdir()
    other, other_keys = _store(other_dir, name="other.tether")
    other.accept(other_keys[0], labeler="ana")
    shell.load_project(project.path)
    asked = []
    result = shell.merge_labels_from([other.path], confirm=lambda p: asked.append(p) or True)
    assert result is None
    assert asked == []
    assert "Merge labels refused: other.tether is not a split of rt.tether" in shell.status_message
    assert _labels(project.path).shape[0] == 0


def test_a_read_only_session_cannot_merge(shell, tmp_path) -> None:
    from tether.project import lock

    project, keys = _store(tmp_path)
    split = _split_with_labels(project, keys)
    lock.acquire(project.path, identity=_foreign())
    shell.load_project(project.path)
    assert shell.merge_labels_from([split], confirm=lambda p: True) is None
    assert shell.status_message.startswith("Merge labels unavailable")
    assert _labels(project.path).shape[0] == 0


def test_the_curators_disagree_filter_lists_what_the_owner_decides(shell, qtbot, tmp_path) -> None:
    from pyqtgraph.Qt import QtCore

    from tether.gui.molecule_list import FILTER_ALL, FILTER_DISAGREE

    project, keys = _store(tmp_path)
    project.accept(keys[0], labeler="owner")
    split = _split_with_labels(project, keys)
    shell.load_project(project.path)
    assert FILTER_DISAGREE not in shell.molecule_view.filter_keys()
    shell.merge_labels_from([split], confirm=lambda previews: True)

    view = shell.molecule_view
    assert FILTER_DISAGREE in view.filter_keys()
    view.set_filter(FILTER_DISAGREE)
    shown = [row for row in range(3) if view.shown(row)]
    assert shown == [0]
    assert view.state(0).disagree
    assert "curators disagree" in shell.molecule_list.item(0).text()
    # A reopen reads the same list back from the project.
    assert shell.load_project(project.path) is not None
    assert [shell.molecule_view.state(r).disagree for r in range(3)] == [True, False, False]

    # The owner keeps their accept: the molecule leaves the list, and so does the filter.
    shell.molecule_view.set_filter(FILTER_DISAGREE)
    shell.molecule_list.setCurrentRow(0)
    qtbot.keyClick(shell.molecule_list, QtCore.Qt.Key.Key_Space)
    assert not shell.molecule_view.state(0).disagree
    assert FILTER_DISAGREE not in shell.molecule_view.filter_keys()
    assert shell.molecule_view.filter_key == FILTER_ALL
