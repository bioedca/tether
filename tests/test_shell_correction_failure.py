# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""The total-correction-failure banner and its two recovery actions (#361), headless.

The banner is a widget of the Browser, never a dialog: it shows while the open project
records a total correction failure, and offers to load a donor-only sample or to enter a
manual α and γ for one condition with their source. Each test reads the real ``.tether``.
"""

from __future__ import annotations

import importlib.util
import threading

import numpy as np
import pytest

pytest.importorskip("h5py")

_HAS_QT = all(importlib.util.find_spec(m) is not None for m in ("pyqtgraph", "PySide6"))
pytestmark = [
    pytest.mark.gui,
    pytest.mark.skipif(not _HAS_QT, reason="pyqtgraph/PySide6 not installed"),
]

N_FRAMES = 40
NAN = float("nan")
SOURCE = "donor-only sample of 2026-11-02"


def _store(tmp_path, *, alpha=(NAN,) * 4, gamma=(NAN,) * 4, conditions=None, passed=False):
    """A real ``.tether`` of four molecules with the applied α and γ given (GAMMA_REVIEW).

    ``passed`` runs the correction pass on it first, as ``tether batch`` or an earlier
    session did, so the project records its outcome before the window opens it.
    """
    import h5py

    from _analysis_store import build_store_with_channels
    from tether.project.correct import compute_corrected_fret

    rng = np.random.default_rng(11)
    donor = rng.normal(600.0, 15.0, size=(4, N_FRAMES))
    acceptor = rng.normal(400.0, 15.0, size=(4, N_FRAMES))
    project, _keys = build_store_with_channels(tmp_path, donor, acceptor, name="fail.tether")
    with h5py.File(project.path, "r+") as f:
        table = f["molecules"]["table"][:]
        table["alpha"] = list(alpha)
        table["gamma"] = list(gamma)
        if conditions is not None:
            table["condition_id"] = conditions
        f["molecules"]["table"][:] = table
        f["settings"].create_group("leakage").attrs["alpha"] = 0.1
        f["settings"].create_group("gamma").attrs["gamma"] = 1.1
    if passed:
        compute_corrected_fret(project.path)
    return project


def _text(value) -> str:
    return value.decode() if isinstance(value, bytes) else str(value)


def _methods(path) -> set[str]:
    from tether.imaging.extract import read_molecules

    return {_text(m) for m in read_molecules(path)["correction_method"]}


def _condition(path) -> str:
    from tether.services.corrections import correction_conditions

    (only,) = correction_conditions(path)
    return only


@pytest.fixture
def shell(qapp, qtbot, tmp_path):
    from tether.gui.shell import TetherShell

    s = TetherShell(preferences_file=tmp_path / "user" / "preferences.json")
    qtbot.addWidget(s.window)
    yield s
    s.close()


def _loaded(shell, tmp_path, **kwargs):
    project = _store(tmp_path, **kwargs)
    assert shell.load_project(project.path) is not None
    assert shell.curation_project is not None
    return project


def _wait(shell, qtbot) -> None:
    qtbot.waitUntil(lambda: not shell.is_idealizing, timeout=10_000)


def _apply(shell, qtbot, **values) -> None:
    args = {"alpha": 0.08, "gamma": 1.3, "source": SOURCE, **values}
    assert shell.apply_manual_factors(**args), shell.messages.latest.text
    _wait(shell, qtbot)


# --- when it shows -----------------------------------------------------------------------------


def test_a_real_total_failure_shows_a_banner_with_exactly_two_recovery_actions(
    shell, qtbot, tmp_path
) -> None:
    from pyqtgraph.Qt import QtWidgets

    _loaded(shell, tmp_path)
    banner = shell.correction_failure_banner
    assert banner.isHidden()  # no pass has run yet: nothing failed

    assert shell.run_correction_pass()
    _wait(shell, qtbot)

    assert not banner.isHidden()
    assert shell.correction_failure is not None
    assert shell.correction_failure_text.text().startswith("Corrections unavailable")
    assert shell.correction_failure_text.text() in shell.correction_failure_text.accessibleName()
    donor_only, manual = shell.correction_failure_actions
    assert donor_only.text() == "Load a donor-only sample…"
    assert manual.text() == "Enter α and γ…"
    assert donor_only.isEnabled() and manual.isEnabled()
    # Exactly two recovery actions; the third button only declines them.
    buttons = banner.findChildren(QtWidgets.QPushButton)
    assert set(buttons) == {donor_only, manual, shell.keep_apparent_e_button}
    # Non-blocking: a widget inside the Browser, not a window, and nothing modal is open.
    assert not banner.isWindow()
    assert not isinstance(banner, QtWidgets.QDialog)
    assert QtWidgets.QApplication.activeModalWidget() is None


def test_opening_a_project_that_records_a_failure_shows_it_and_closing_hides_it(
    shell, tmp_path
) -> None:
    _loaded(shell, tmp_path, passed=True)
    assert not shell.correction_failure_banner.isHidden()

    assert shell.close_project()

    assert shell.correction_failure_banner.isHidden()
    assert shell.correction_failure is None
    assert shell.correction_failure_text.text() == ""


def test_no_banner_for_apparent_e_by_choice_or_a_corrected_project(shell, qtbot, tmp_path) -> None:
    _loaded(shell, tmp_path)
    assert shell.run_correction_pass(apparent_e_only=True)
    _wait(shell, qtbot)
    assert shell.correction_failure_banner.isHidden()

    other = tmp_path / "other"
    other.mkdir()
    corrected = _store(other, alpha=(0.1,) * 4, gamma=(1.2,) * 4, passed=True)
    assert shell.load_project(corrected.path) is not None
    assert shell.correction_failure_banner.isHidden()


def test_one_failed_condition_is_named_in_the_banner(shell, tmp_path) -> None:
    _loaded(
        shell,
        tmp_path,
        alpha=(0.1, 0.1, NAN, NAN),
        gamma=(1.2, 1.2, NAN, NAN),
        conditions=["cond-a", "cond-a", "cond-b", "cond-b"],
        passed=True,
    )

    text = shell.correction_failure_text.text()
    assert "1 condition (cond-b)" in text
    assert "cond-a" not in text


def test_the_banner_and_the_read_only_banner_show_at_once_without_overlapping(
    shell, tmp_path
) -> None:
    from tether.project import lock

    project = _store(tmp_path, passed=True)
    other = lock.LockIdentity(host="OTHER-HOST", user="other", pid=999)
    lock.acquire(project.path, identity=other)
    try:
        assert shell.load_project(project.path) is not None
        assert shell.curation_project is None  # browse-only

        read_only, failure = shell.read_only_banner, shell.correction_failure_banner
        assert not read_only.isHidden()
        assert not failure.isHidden()
        # Two widgets, neither inside the other, each its own item of the Browser column:
        # a box layout never lays two items over each other.
        assert read_only is not failure
        assert not failure.isAncestorOf(read_only) and not read_only.isAncestorOf(failure)
        column = failure.parentWidget().layout()
        assert column is read_only.parentWidget().layout()
        assert 0 <= column.indexOf(read_only) < column.indexOf(failure)
        # A browse-only window shows the failure; entering factors waits for the lock.
        donor_only, manual = shell.correction_failure_actions
        assert donor_only.isEnabled()
        assert not manual.isEnabled()
        assert "read-only" in manual.toolTip()
        assert shell.show_manual_factor_dialog() is None
        assert shell.apply_manual_factors(alpha=0.1, gamma=1.2, condition_id="", source=SOURCE) is (
            False
        )
    finally:
        lock.release(project.path, lock.read_lock(project.path))


# --- declining -----------------------------------------------------------------------------


def test_declining_keeps_apparent_e_and_writes_nothing(shell, qtbot, tmp_path) -> None:
    from tether.project.correct import METHOD_APPARENT_UNAVAILABLE
    from tether.services.corrections import correction_state_name

    project = _loaded(shell, tmp_path, passed=True)
    before = project.path.read_bytes()
    state = correction_state_name(project.path)

    shell.keep_apparent_e_button.click()

    assert shell.correction_failure_banner.isHidden()
    assert project.path.read_bytes() == before
    assert _methods(project.path) == {METHOD_APPARENT_UNAVAILABLE}
    assert correction_state_name(project.path) == state
    assert "Kept apparent E" in shell.messages.latest.text
    # A read again keeps it hidden; a new pass records a new failure, which shows.
    shell.refresh_readiness()
    assert shell.correction_failure_banner.isHidden()
    assert shell.run_correction_pass()
    _wait(shell, qtbot)
    assert not shell.correction_failure_banner.isHidden()


def test_a_declined_failure_shows_again_when_the_project_is_opened_again(shell, tmp_path) -> None:
    project = _loaded(shell, tmp_path, passed=True)
    assert shell.keep_apparent_e()
    assert shell.correction_failure_banner.isHidden()

    assert shell.close_project()
    assert shell.load_project(project.path) is not None

    assert not shell.correction_failure_banner.isHidden()


def test_a_declined_failure_shows_again_when_the_open_project_is_opened_again(
    shell, tmp_path
) -> None:
    project = _loaded(shell, tmp_path, passed=True)
    assert shell.keep_apparent_e()
    assert shell.correction_failure_banner.isHidden()

    assert shell.load_project(project.path) is not None

    assert not shell.correction_failure_banner.isHidden()


def test_declining_with_nothing_shown_does_nothing(shell, tmp_path) -> None:
    assert shell.keep_apparent_e() is False
    _loaded(shell, tmp_path)
    assert shell.keep_apparent_e() is False


# --- entering a manual α and γ ---------------------------------------------------------------


def test_manual_entry_routes_to_the_correction_with_the_override(
    shell, qtbot, tmp_path, monkeypatch
) -> None:
    from tether.project import correct
    from tether.project import correction_states as cs

    project = _loaded(shell, tmp_path, passed=True)
    cond = _condition(project.path)
    calls: list[dict] = []
    real = correct.compute_corrected_fret

    def spy(path, **kwargs):
        calls.append(kwargs)
        return real(path, **kwargs)

    monkeypatch.setattr(correct, "compute_corrected_fret", spy)

    _apply(shell, qtbot, condition_id=cond)

    (kwargs,) = calls
    assert kwargs["alpha_override"] == 0.08
    assert kwargs["gamma_override"] == 1.3
    assert kwargs["condition_id"] == cond
    assert kwargs["write_guard"] is not None  # bound to the session lock
    assert _methods(project.path) == {correct.METHOD_MANUAL}
    assert cs.read_correction_state(project.path).state.value == "GAMMA_REVIEW"
    assert cs.read_correction_transitions(project.path)[-1].detail["source"] == SOURCE
    assert shell.correction_failure_banner.isHidden()
    assert shell.messages.latest.text.startswith("Enter α and γ: 4 of 4 molecules")
    assert shell.curation_project is not None  # the window keeps its lock


def test_the_summary_of_the_failed_pass_gives_way_to_the_manual_one(shell, qtbot, tmp_path) -> None:
    from tether.gui.corrections import BANNER_FAILURE

    project = _loaded(shell, tmp_path)
    assert shell.run_correction_pass()
    _wait(shell, qtbot)
    failed = shell.correction_summary
    assert failed.banner_kind == BANNER_FAILURE

    _apply(shell, qtbot, condition_id=_condition(project.path))

    summary = shell.correction_summary
    assert summary is not failed
    assert not failed.dialog.isVisible()
    assert summary.dialog.isVisible()
    assert summary.banner_kind != BANNER_FAILURE


def test_both_passes_read_the_platform_setting_before_their_worker_starts(
    shell, qtbot, tmp_path, monkeypatch
) -> None:
    # #1785: the busy indicator reads the reduced-motion setting, which forks gsettings on
    # Linux. HDF5 2.1 does not unlock a file it closes, so a child forked while the worker
    # has the store open keeps the store's lock until it closes its copy of the descriptor,
    # and the worker's next open of that file fails with errno 11 meanwhile.
    from tether.gui import indicators

    busy_at_read: list[bool] = []

    def reduced_motion() -> bool:
        busy_at_read.append(shell.is_idealizing)
        return False

    monkeypatch.setattr(indicators, "prefers_reduced_motion", reduced_motion)
    project = _loaded(shell, tmp_path)

    assert shell.run_correction_pass()
    _wait(shell, qtbot)
    _apply(shell, qtbot, condition_id=_condition(project.path))

    assert busy_at_read == [False, False]


@pytest.mark.parametrize("gamma", [0.0, -1.2, NAN])
def test_a_non_physical_gamma_is_rejected_before_any_write(
    shell, tmp_path, monkeypatch, gamma
) -> None:
    from tether.project import correct

    project = _loaded(shell, tmp_path, passed=True)
    before = project.path.read_bytes()

    def never(*args, **kwargs):  # pragma: no cover - the refusal comes first
        raise AssertionError("no correction may run for a refused γ")

    monkeypatch.setattr(correct, "compute_corrected_fret", never)

    started = shell.apply_manual_factors(
        condition_id=_condition(project.path), alpha=0.1, gamma=gamma, source=SOURCE
    )

    assert started is False
    assert not shell.is_idealizing
    assert "above 0" in shell.messages.latest.text
    assert project.path.read_bytes() == before


def test_the_dialog_applies_the_values_or_keeps_open_with_the_reason(
    shell, qtbot, tmp_path
) -> None:
    from tether.project.correct import METHOD_MANUAL

    project = _loaded(
        shell,
        tmp_path,
        alpha=(0.1, 0.1, NAN, NAN),
        gamma=(1.2, 1.2, NAN, NAN),
        conditions=["cond-a", "cond-a", "cond-b", "cond-b"],
        passed=True,
    )
    shell.correction_failure_actions[1].click()
    dialog = shell.manual_factor_dialog
    assert dialog is not None and dialog.dialog.isVisible()
    assert dialog.condition.currentData() == "cond-b"  # the failed condition first
    # Only the failed condition is offered: cond-a is corrected (#1769).
    assert [dialog.condition.itemData(i) for i in range(dialog.condition.count())] == ["cond-b"]

    dialog.gamma.setText("not a number")
    assert dialog.apply() is False
    assert "is not a number" in dialog.error.text()
    dialog.gamma.setText("0")
    dialog.alpha.setText("0.09")
    dialog.apply_button.click()
    assert "above 0" in dialog.error.text()
    assert dialog.dialog.isVisible()
    dialog.gamma.setText("1.4")
    assert dialog.apply() is False
    assert "source" in dialog.error.text()
    dialog.source.setText(SOURCE)
    assert dialog.apply() is True
    _wait(shell, qtbot)

    assert not dialog.dialog.isVisible()
    assert shell.manual_factor_dialog is None  # a closed dialog is not the open one
    from tether.imaging.extract import read_molecules

    methods = [_text(m) for m in read_molecules(project.path)["correction_method"]]
    assert methods[2:] == [METHOD_MANUAL] * 2


def test_a_cancelled_dialog_is_forgotten_and_a_new_one_is_kept(shell, tmp_path) -> None:
    _loaded(shell, tmp_path, passed=True)
    first = shell.show_manual_factor_dialog()
    second = shell.show_manual_factor_dialog()  # opening it again replaces the first
    assert first is not None and second is not None and second is not first
    assert shell.manual_factor_dialog is second

    second.dialog.reject()

    assert not second.dialog.isVisible()
    assert shell.manual_factor_dialog is None


def test_the_dialog_closes_with_the_project(shell, tmp_path) -> None:
    _loaded(shell, tmp_path, passed=True)
    dialog = shell.show_manual_factor_dialog()
    assert dialog is not None and dialog.dialog.isVisible()

    assert shell.close_project()

    assert not dialog.dialog.isVisible()
    assert shell.manual_factor_dialog is None


def test_calibration_blocked_shows_the_banner_and_the_override_is_its_way_out(
    shell, qtbot, tmp_path
) -> None:
    from tether.project import correction_states as cs

    # A pass stamps the condition failed: the recovery takes only a failed condition (#1769).
    project = _loaded(shell, tmp_path, alpha=(0.1,) * 4, gamma=(NAN,) * 4, passed=True)
    cs.send_event(shell.curation_project, "insufficient evidence", cs.Actor.person("curator"))
    shell.refresh_readiness()
    assert "The corrections are blocked" in shell.correction_failure_text.text()

    _apply(shell, qtbot, condition_id=_condition(project.path), alpha=None)

    last = cs.read_correction_transitions(project.path)[-1]
    assert (last.from_state.value, last.event.value) == ("CALIBRATION_BLOCKED", "sourced override")
    assert shell.correction_failure_banner.isHidden()


def test_declining_in_calibration_blocked_with_no_failed_condition_says_so(shell, tmp_path) -> None:
    from tether.project import correction_states as cs
    from tether.project.correct import METHOD_CORRECTED

    # Every molecule corrected, then blocked by a withheld factor (ADR-0158).
    project = _loaded(shell, tmp_path, alpha=(0.1,) * 4, gamma=(1.2,) * 4, passed=True)
    cs.send_event(shell.curation_project, "insufficient evidence", cs.Actor.person("curator"))
    shell.refresh_readiness()
    assert not shell.correction_failure_banner.isHidden()
    before = project.path.read_bytes()

    assert shell.keep_apparent_e()

    assert shell.correction_failure_banner.isHidden()
    assert project.path.read_bytes() == before
    assert _methods(project.path) == {METHOD_CORRECTED}
    text = shell.messages.latest.text
    assert "Kept apparent E" not in text
    assert "Declined" in text and "blocked" in text
    assert "CALIBRATION_BLOCKED" not in text  # no name of a state (#2142)


def test_manual_entry_is_off_while_it_runs(shell, qtbot, tmp_path, monkeypatch) -> None:
    from tether.project import correct

    project = _loaded(shell, tmp_path, passed=True)
    real = correct.compute_corrected_fret
    started, go = threading.Event(), threading.Event()

    def held_open(*args, **kwargs):
        started.set()
        assert go.wait(10)
        return real(*args, **kwargs)

    monkeypatch.setattr(correct, "compute_corrected_fret", held_open)
    assert shell.apply_manual_factors(
        condition_id=_condition(project.path), alpha=0.08, gamma=1.3, source=SOURCE
    )
    try:
        assert started.wait(10)
        manual = shell.correction_failure_actions[1]
        assert not manual.isEnabled()
        assert "background task" in manual.toolTip()
        assert shell.run_correction_pass() is False
    finally:
        go.set()
    _wait(shell, qtbot)


def test_a_failed_entry_is_reported_and_the_banner_stays(
    shell, qtbot, tmp_path, monkeypatch
) -> None:
    from tether.gui.messages import Level
    from tether.services import corrections

    project = _loaded(shell, tmp_path, passed=True)

    def broken(*args, **kwargs):
        raise OSError("disk full")

    monkeypatch.setattr(corrections, "apply_override", broken)
    _apply(shell, qtbot, condition_id=_condition(project.path))

    assert shell.messages.latest.text == "Enter α and γ failed: disk full"
    assert shell.messages.latest.level is Level.ERROR
    assert not shell.correction_failure_banner.isHidden()


def test_a_store_that_cannot_be_read_shows_no_banner(shell, tmp_path, monkeypatch) -> None:
    from tether.services import corrections

    _loaded(shell, tmp_path, passed=True)

    def unreadable(path):
        raise OSError("unreadable")

    monkeypatch.setattr(corrections, "correction_failure", unreadable)
    shell.refresh_readiness()

    assert shell.correction_failure_banner.isHidden()
    assert not shell.correction_failure_actions[1].isEnabled()
    assert shell.show_manual_factor_dialog() is None


def test_the_entry_is_off_in_calibration_blocked_with_no_failed_condition(shell, tmp_path) -> None:
    from tether.project import correction_states as cs

    # Every molecule corrected, then blocked: no condition to recover (#1769).
    project = _loaded(shell, tmp_path, alpha=(0.1,) * 4, gamma=(1.2,) * 4, passed=True)
    cs.send_event(shell.curation_project, "insufficient evidence", cs.Actor.person("curator"))
    shell.refresh_readiness()
    assert not shell.correction_failure_banner.isHidden()
    before = project.path.read_bytes()

    assert not shell.correction_failure_actions[1].isEnabled()
    assert "no condition failed" in shell.correction_failure_actions[1].toolTip()
    assert shell.show_manual_factor_dialog() is None
    assert "no condition failed" in shell.messages.latest.text
    assert not shell.apply_manual_factors(
        condition_id=_condition(project.path), alpha=0.1, gamma=1.3, source=SOURCE
    )
    assert project.path.read_bytes() == before


def test_a_condition_kept_in_apparent_e_by_choice_is_not_offered_and_keeps_it(
    shell, qtbot, tmp_path
) -> None:
    import h5py

    from tether.imaging.extract import read_molecules
    from tether.project.correct import (
        METHOD_APPARENT_TOGGLE,
        METHOD_MANUAL,
        compute_corrected_fret,
    )

    # cond-a kept in apparent E by choice; cond-b, an appended acquisition, failed (#1769).
    project = _store(
        tmp_path,
        alpha=(0.1, 0.1, NAN, NAN),
        gamma=(1.2, 1.2, NAN, NAN),
        conditions=["cond-a", "cond-a", "cond-b", "cond-b"],
    )
    with h5py.File(project.path, "r+") as f:
        table = f["molecules"]["table"][:]
        table["movie_id"][2:] = "m2"
        f["molecules"]["table"][:] = table
    compute_corrected_fret(project.path, apparent_e_only=True)
    compute_corrected_fret(project.path, movie_id="m2")
    assert shell.load_project(project.path) is not None

    dialog = shell.show_manual_factor_dialog()
    assert dialog is not None
    assert [dialog.condition.itemData(i) for i in range(dialog.condition.count())] == ["cond-b"]
    dialog.close()
    _apply(shell, qtbot, condition_id="cond-b")

    methods = [_text(m) for m in read_molecules(project.path)["correction_method"]]
    assert methods == [METHOD_APPARENT_TOGGLE] * 2 + [METHOD_MANUAL] * 2
    assert shell.correction_failure_banner.isHidden()


def test_a_store_that_cannot_be_read_refuses_the_entry(shell, tmp_path, monkeypatch) -> None:
    from tether.services import corrections

    project = _loaded(shell, tmp_path, passed=True)

    def unreadable(path, **kwargs):
        raise OSError("unreadable")

    monkeypatch.setattr(corrections, "override_refusal", unreadable)

    assert not shell.apply_manual_factors(
        condition_id=_condition(project.path), alpha=0.1, gamma=1.2, source=SOURCE
    )
    assert "the project could not be read: unreadable" in shell.messages.latest.text


# --- loading a donor-only sample -------------------------------------------------------------


def test_loading_a_donor_only_sample_opens_prepare_and_lists_the_movies(
    shell, qtbot, tmp_path
) -> None:
    import tifffile

    from tether.gui.shell import PREPARE_SECTION

    project = _loaded(shell, tmp_path, passed=True)
    before = project.path.read_bytes()
    movie = tmp_path / "DeepLASI_DATA_Cy3_only_WCBN_15pM_001.tif"
    frames = np.random.default_rng(5).integers(0, 1000, size=(6, 32, 64)).astype("uint16")
    tifffile.imwrite(movie, frames, photometric="minisblack")

    assert shell.load_donor_only_sample([movie])

    assert shell.section == PREPARE_SECTION
    # The read has only started: the Import dock says itself what it added.
    assert "reading 1 movie(s) into the Import list" in shell.messages.latest.text
    assert "added" not in shell.messages.latest.text
    qtbot.waitUntil(lambda: not shell.import_page.busy, timeout=10_000)
    assert [entry.name for entry in shell.import_page.entries] == [movie.name]
    assert project.path.read_bytes() == before  # nothing is written to the open project


@pytest.mark.parametrize(
    "name",
    [
        "Bla_UCKOPSB_T-box_35pM_tRNA_600nM_010.tif",  # a FRET movie
        "DeepLASI_DATA_Cy5_only_WCBN_001.tif",  # an acceptor-only movie
        "WCBN_Cy3_only-001.tif",  # the marker is not set off by an underscore or a space
    ],
)
def test_a_movie_without_the_donor_only_marker_is_named_and_not_added(
    shell, tmp_path, monkeypatch, name
) -> None:
    from tether.gui.messages import Level

    _loaded(shell, tmp_path, passed=True)
    section = shell.section
    movie = tmp_path / name
    movie.write_bytes(b"not a movie")
    added: list = []
    monkeypatch.setattr(shell.import_page, "add_movies", lambda files: added.extend(files))

    assert shell.load_donor_only_sample([movie]) is False

    assert added == []
    assert shell.section == section
    text = shell.messages.latest.text
    assert f"not added: {movie.name}" in text
    assert "Cy3_only in its file name, set off by underscores or spaces" in text
    # A movie of another sample is never to be renamed into a donor-only one.
    assert "Rename a movie only if it is of a donor-only sample, then load it again." in text
    assert "rename it and load it again" not in text
    assert shell.messages.latest.level is Level.WARNING


def test_only_the_marked_movies_of_a_choice_are_added(shell, tmp_path, monkeypatch) -> None:
    from tether.gui.messages import Level

    _loaded(shell, tmp_path, passed=True)
    marked = tmp_path / "DeepLASI_DATA_Cy3_only_WCBN_15pM_001.tif"
    unmarked = tmp_path / "Bla_UCKOPSB_T-box_35pM_tRNA_600nM_010.tif"
    added: list = []

    def add_movies(files) -> bool:
        added.extend(files)
        return True

    monkeypatch.setattr(shell.import_page, "add_movies", add_movies)

    assert shell.load_donor_only_sample([marked, unmarked])

    assert added == [marked]
    texts = [m.text for m in shell.messages.history[-2:]]
    assert "reading 1 movie(s)" in texts[0]
    assert f"not added: {unmarked.name}" in texts[1]
    assert shell.messages.latest.level is Level.WARNING


def test_loading_no_movie_does_nothing(shell, tmp_path, monkeypatch) -> None:
    _loaded(shell, tmp_path, passed=True)
    monkeypatch.setattr(shell, "_ask_donor_only_movies", lambda: [])

    assert shell.correction_failure_actions[0].click() is None
    assert "no movie chosen" in shell.messages.latest.text
