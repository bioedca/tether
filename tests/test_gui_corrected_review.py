# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""The corrected review page: **Apply version** (#1796) and **Finish review** (#931), headless.

Locks the window's side of #931: the page shows where the review stands; **Finish review**
is enabled only when nothing the review depends on is stale and otherwise says what is
missing (#898); a click stores the review snapshot and the project is ANALYSIS_READY; an
edit of a label then returns it to CORRECTED_REVIEW. **Apply version** is gated
by ``apply_refusal`` and applies the approved version; while that version has stale marks a
warning beside it names the way back, and the apply stays allowed (#1796). **Mark stale**
and **Calculate again** are that way back, each gated by its refusal (#1840).
"""

from __future__ import annotations

import importlib.util

import pytest

pytest.importorskip("h5py")

_HAS_QT = all(importlib.util.find_spec(m) is not None for m in ("pyqtgraph", "PySide6"))
pytestmark = [
    pytest.mark.gui,
    pytest.mark.skipif(not _HAS_QT, reason="pyqtgraph/PySide6 not installed"),
]


@pytest.fixture
def shell(qapp, qtbot, tmp_path):
    from tether.gui.shell import TetherShell

    s = TetherShell(preferences_file=tmp_path / "user" / "preferences.json")
    qtbot.addWidget(s.window)
    yield s
    s.close()


def _corrected_review(tmp_path):
    from test_review_snapshots import corrected_review_project  # noqa: PLC2701

    project = corrected_review_project(tmp_path)
    project.release_lock()
    return project.path


def _state(path) -> str:
    from tether.project.correction_states import read_correction_state

    return read_correction_state(path).state.value


def _words(state: str) -> str:
    """The words of a correction state, as every line of the window gives them (#2142)."""
    from tether.gui.corrected_review import state_words

    words = state_words(state)
    assert "_" not in words and state not in words
    return words


def test_the_text_needs_no_qt_and_names_the_state_and_the_snapshot() -> None:
    from tether.gui.corrected_review import review_text
    from tether.project.correction_states import Actor
    from tether.project.review_snapshots import ReviewSnapshot
    from tether.services.review import ReviewStatus

    assert review_text(None) == "No project is open."
    text = review_text(ReviewStatus("CORRECTED_REVIEW", None, None, None))
    assert "the traces in corrected E wait for your review. Next: " in text
    assert "CORRECTED_REVIEW" not in text and "No review snapshot yet." in text
    snapshot = ReviewSnapshot(
        3,
        "project",
        "a" * 64,
        2,
        "b" * 64,
        "c" * 64,
        "d" * 64,
        12,
        Actor.policy("finish when current"),
        "2026-12-08T07:00:00+00:00",
        "1.0",
    )
    text = review_text(ReviewStatus("ANALYSIS_READY", "done", snapshot, snapshot))
    assert "Review snapshot 3: correction version 2, 12 molecules" in text
    assert "the policy “finish when current”" in text
    text = review_text(ReviewStatus("CORRECTED_REVIEW", None, None, snapshot))
    assert "Last review snapshot 3" in text


def test_each_correction_state_reads_in_plain_words_with_the_next_action() -> None:
    """The state line names the state in words, and the next action unless corrected
    analysis is allowed (#1969). It shows no name of a state (#2142)."""
    from tether.gui.corrected_review import state_line
    from tether.project.correction_states import CorrectionState

    for state in CorrectionState:
        line = state_line(state.value)
        assert line.startswith(f"Corrections: {_words(state.value)}. ")
        assert "_" not in line, line
        assert ("Next: " in line) == (state is not CorrectionState.ANALYSIS_READY), line
    assert "could not be read" in state_line(None)


def _in_words(text: str) -> str:
    """Check that a text of the window has no name of a state and no issue number (#2374)."""
    import re

    from tether.project.correction_states import CorrectionState

    assert not [s.value for s in CorrectionState if s.value in text], text
    assert re.search(r"#\d", text) is None, text
    return text


def test_a_refusal_of_the_services_reads_in_words() -> None:
    """Every name of a state becomes its words in quotation marks (#2374)."""
    from tether.gui.corrected_review import refusal_words
    from tether.project.correction_states import CorrectionState
    from tether.services.corrections import corrected_view_refusal, correction_pass_refusal

    assert refusal_words(None) is None
    for state in (s.value for s in CorrectionState):
        for refusal in (correction_pass_refusal(state), corrected_view_refusal(state)):
            if refusal is not None:
                text = _in_words(refusal_words(refusal))
                assert f"the correction state is “{_words(state)}”" in text
    approved, gamma = _words("CALIBRATION_APPROVED"), _words("GAMMA_REVIEW")
    alpha, blocked = _words("BLEEDTHROUGH_REQUIRED"), _words("CALIBRATION_BLOCKED")
    for refusal, words in (
        ("frozen in CALIBRATION_APPROVED; apply", f"frozen in the state “{approved}”; apply"),
        ("would move it to GAMMA_REVIEW with", f"would move it to the state “{gamma}” with"),
        ("the state is GAMMA_REVIEW.", f"the state is “{gamma}”."),
        (
            "in BLEEDTHROUGH_REQUIRED, CALIBRATION_BLOCKED, GAMMA_REVIEW",
            f"in the states “{alpha}”, “{blocked}” or “{gamma}”",
        ),
        ("the step apply (#929), not by this", "the step apply, not by this"),
    ):
        assert refusal_words(refusal) == words


@pytest.mark.parametrize(
    "text",
    [
        "cannot read /data/GAMMA_REVIEW/run (#3).tether",
        "cannot read C:\\data\\GAMMA_REVIEW\\a.tether",
        "GAMMA_REVIEW.tether is locked",
        "the condition 'GAMMA_REVIEW' did not fail",
        "MY_GAMMA_REVIEW_2 is not a row",
    ],
)
def test_a_name_of_the_user_stays_as_it_is_in_a_refusal(text) -> None:
    from tether.gui.corrected_review import refusal_words

    assert refusal_words(text) == text


@pytest.mark.parametrize("approved", [False, True])
def test_a_refused_correction_pass_says_why_in_words(shell, tmp_path, approved) -> None:
    """The message after the pass is refused (#2374)."""
    from test_shell_corrections import _store  # noqa: PLC2701

    path = _approved(tmp_path, stale=False) if approved else _store(tmp_path, factors=False).path
    assert shell.load_project(path) is not None
    assert not shell.run_correction_pass()
    text = _in_words(shell.messages.latest.text)
    if approved:
        assert text.endswith(
            "the correction state is “the factors are approved but not applied”, and the "
            "approved factors are applied by the step apply correction version, not by this pass"
        )
    else:
        assert "would move it to the state “the γ evidence waits for your review” with" in text


def test_a_refused_manual_factor_says_why_in_words(shell, tmp_path) -> None:
    """The two refusals of a manual α and γ that name a state (#2374).

    The project moves on after the window read its failure, so the entry is still on.
    """
    from test_shell_correction_failure import SOURCE, _condition, _store  # noqa: PLC2701
    from tether.project import correction_states as cs

    path = _store(tmp_path, gamma=(1.2,) * 4, passed=True).path
    assert shell.load_project(path) is not None
    held, person = shell.curation_project, cs.Actor.person("curator")
    values = {"condition_id": _condition(path), "alpha": None, "gamma": 1.3, "source": SOURCE}

    cs.send_event(held, "approve", person, gamma=1.1, factor_version="f1")
    assert _state(path) == "CALIBRATION_APPROVED"
    assert not shell.apply_manual_factors(**values)
    assert _in_words(shell.messages.latest.text).endswith(
        "the correction state is “the factors are approved but not applied”, and a manual α and γ "
        "recover only from a failure, in the states “the leakage factor α waits for your "
        "confirmation”, “blocked, because no usable bleach step or no valid factor is known” or "
        "“the γ evidence waits for your review”"
    )


def test_a_manual_factor_with_no_alpha_says_why_in_words(shell, tmp_path, monkeypatch) -> None:
    from test_shell_correction_failure import SOURCE, _condition, _store  # noqa: PLC2701
    from tether.services import corrections

    path = _store(tmp_path, passed=True).path
    assert shell.load_project(path) is not None
    monkeypatch.setattr(corrections, "correction_state_name", lambda _p: "BLEEDTHROUGH_REQUIRED")
    assert not shell.apply_manual_factors(
        condition_id=_condition(path), alpha=None, gamma=1.3, source=SOURCE
    )
    assert _in_words(shell.messages.latest.text).endswith(
        "the correction state is “the leakage factor α waits for your confirmation”, so give the "
        "leakage factor α with its source"
    )


def test_an_apply_that_fails_says_why_in_words(shell, qtbot, tmp_path, monkeypatch) -> None:
    """The state changed after the check of the window, so the service refuses (#2374)."""
    from test_shell_corrections import _store  # noqa: PLC2701

    assert shell.load_project(_store(tmp_path).path) is not None
    monkeypatch.setattr(shell, "_apply_version_unavailable", lambda: None)
    assert shell.apply_correction_version(), shell.messages.latest.text
    _wait(shell, qtbot)
    text = _in_words(shell.messages.latest.text)
    assert text.startswith("Apply correction version failed: ")
    assert text.endswith(
        "the correction state is “the γ evidence waits for your review”, and a version is applied "
        "in the state “the factors are approved but not applied”"
    )


def test_each_button_has_a_line_that_says_what_it_does(shell, qtbot, tmp_path) -> None:
    """A line beside each button says what it does in one sentence; it is the button's
    tooltip and accessible description while the button is on (#1969). The window's gates
    keep it: a gate puts its reason there only while the button is off."""
    from pyqtgraph.Qt import QtWidgets

    from tether.gui.corrected_review import FINISH_HELP

    assert shell.load_project(_corrected_review(tmp_path)) is not None
    shell.window.show()
    qtbot.waitExposed(shell.window)
    page = shell.review_page
    buttons = (page.apply_button, page.finish_button, page.changed_button, page.again_button)
    for button in buttons:
        line = page.widget.findChild(QtWidgets.QLabel, f"{button.objectName()}-help")
        assert line is not None and line.isVisibleTo(page.widget), button.text()
        text = line.text()
        assert text.endswith(".") and text.count(".") == 1 and text[0].isupper(), text
        # The whole line shows: it has the height its wrapped text needs.
        assert line.height() >= line.heightForWidth(line.width()), text
    # The page scrolls rather than ask the smallest window for the height of the lines.
    lines = [page.widget.findChild(QtWidgets.QLabel, f"{b.objectName()}-help") for b in buttons]
    needed = shell.window.minimumSizeHint().height()
    for line in lines:
        line.hide()
    assert shell.window.minimumSizeHint().height() == needed
    for line in lines:
        line.show()
    # In CORRECTED_REVIEW, Finish review is on: its tooltip is its line again.
    assert page.finish_button.isEnabled(), page.finish_button.toolTip()
    assert page.finish_button.toolTip() == FINISH_HELP
    assert page.finish_button.accessibleDescription() == FINISH_HELP
    # Apply version is off there: the gate's reason takes the tooltip, the line stays.
    assert not page.apply_button.isEnabled()
    assert (
        page.apply_button.toolTip()
        != page.widget.findChild(QtWidgets.QLabel, "apply-correction-version-help").text()
    )


def test_finish_review_stores_the_snapshot_and_a_label_edit_returns_to_review(
    shell, tmp_path
) -> None:
    from tether.gui.corrected_review import FINISH_TEXT
    from tether.project.review_snapshots import review_snapshot_in_force

    path = _corrected_review(tmp_path)
    assert shell.load_project(path) is not None
    page = shell.review_page
    assert page is not None
    button = page.finish_button
    assert button.text() == FINISH_TEXT
    assert button.isEnabled(), button.toolTip()
    assert _words("CORRECTED_REVIEW") in page.status_label.text()

    shell.set_curator_name("Rev Iewer")
    assert shell.finish_review(), shell.messages.latest.text
    assert _state(path) == "ANALYSIS_READY"
    snapshot = review_snapshot_in_force(path)
    assert snapshot is not None and snapshot.finished_by.name == "Rev Iewer"
    assert shell.messages.latest.text == (
        "Review finished: snapshot 1 of correction version 1; corrected analysis is allowed"
    )
    assert "Review snapshot 1" in page.status_label.text()
    assert not button.isEnabled()
    assert _words("ANALYSIS_READY") in button.toolTip()

    # An edit of a label, through the project handle the window writes with, returns the
    # project to the review.
    import h5py

    with h5py.File(path, "r") as f:
        first = f["molecules"]["table"]["molecule_key"][0]
    first = first.decode() if isinstance(first, bytes) else str(first)
    shell.curation_project.reject(first, labeler="Rev Iewer")
    shell.refresh_readiness()
    assert _state(path) == "CORRECTED_REVIEW"
    assert button.isEnabled(), button.toolTip()
    assert "Last review snapshot 1" in page.status_label.text()


def test_a_disabled_finish_review_says_what_is_stale(shell, tmp_path) -> None:
    from tether.project import jobs

    path = _corrected_review(tmp_path)
    jobs.mark_records_stale_in(
        path,
        [
            jobs.StaleMark(
                node="correction_version",
                instance="1",
                edge=8,
                upstream_node="trace_generation",
                upstream_instance="movie-0",
                edited_node="trace_generation",
                edited_instance="movie-0",
                event="New trace generation",
                timestamp="2026-12-08T00:00:00+00:00",
            )
        ],
    )
    assert shell.load_project(path) is not None
    button = shell.review_page.finish_button
    assert not button.isEnabled()
    assert "stale" in button.toolTip() and "correction_version" in button.toolTip()
    assert not shell.finish_review()
    assert "Finish review unavailable" in shell.messages.latest.text
    assert _state(path) == "CORRECTED_REVIEW"


def test_finish_review_before_the_review_is_refused(shell, tmp_path) -> None:
    from test_shell_corrections import _store  # noqa: PLC2701

    project = _store(tmp_path)
    assert shell.load_project(project.path) is not None
    button = shell.review_page.finish_button
    assert not button.isEnabled()
    assert _words("GAMMA_REVIEW") in button.toolTip()
    assert _words("GAMMA_REVIEW") in shell.review_page.status_label.text()


def test_the_corrected_review_dock_does_not_widen_the_smallest_window(shell, tmp_path) -> None:
    """It sits below the Browser: a dock of its own beside the traces widened the window
    past what a small screen holds, and a restored layout was cut to the screen (#931)."""
    from pyqtgraph.Qt import QtCore, QtWidgets

    # The dock shows only while a project is open (#1931).
    assert shell.load_project(_corrected_review(tmp_path)) is not None
    shell.window.show()
    page = shell.review_page
    assert page is not None
    dock = page.widget.parentWidget()
    while dock is not None and not isinstance(dock, QtWidgets.QDockWidget):
        dock = dock.parentWidget()
    assert dock is not None and dock.isVisible()
    left = QtCore.Qt.DockWidgetArea.LeftDockWidgetArea
    assert shell.window.dockWidgetArea(dock) == left
    with_dock = shell.window.minimumSizeHint().width()
    dock.hide()
    without_dock = shell.window.minimumSizeHint().width()
    assert with_dock <= without_dock


def test_the_page_does_not_read_the_store_while_a_task_runs(shell, tmp_path, monkeypatch) -> None:
    """A project fit or correction pass may hold the file open: the page waits (#931)."""
    from tether.gui.task_service import TaskService
    from tether.services import review

    path = _corrected_review(tmp_path)
    assert shell.load_project(path) is not None
    page = shell.review_page
    assert page is not None
    shown = page.status_label.text()
    reads: list[object] = []
    monkeypatch.setattr(review, "review_status", lambda p: reads.append(p))
    monkeypatch.setattr(TaskService, "busy", property(lambda _self: True))
    shell._sync_review_page()
    assert reads == []
    assert page.status_label.text() == shown


def _approved(tmp_path, *, stale: bool):
    """Twelve molecules approved and not applied (CALIBRATION_APPROVED), unlocked."""
    from test_correction_versions import ME, A, _conditions, _confirm_factors  # noqa: PLC2701
    from test_project_gamma import _gamma_store  # noqa: PLC2701
    from tether.project import correction_states as cs
    from tether.project import correction_versions as cv
    from tether.project import jobs
    from tether.project.core import Project
    from tether.project.gamma import compute_gamma

    report = tmp_path / "gamma.json"
    report.write_text('{"gamma": 1.2}', encoding="utf-8")
    path = tmp_path / "a.tether"
    _gamma_store(path, n_mol=12, gamma_true=1.2, alpha=0.1)
    _conditions(path, [A] * 12)
    compute_gamma(path)
    project = Project.open(path)
    project.acquire_lock()
    try:
        _confirm_factors(project, report, A)
        (movie,) = cv.approve_correction_version(project, ME).trace_generations
        if stale:  # what a re-extraction of the movie writes (#1284)
            jobs.mark_stale_in(path, "trace_generation", movie, "gen-new", guards_hold=(7,))
            cs.mark_traces_replaced_in(path, movie_id=movie, generation_id="gen-new")
    finally:
        project.release_lock()
    return path


def test_the_warning_text_needs_no_qt_and_names_the_way_back() -> None:
    from tether.gui.corrected_review import stale_warning
    from tether.project.jobs import StaleMark

    assert stale_warning(()) is None
    mark = StaleMark(
        "factor_version",
        "2",
        7,
        "trace_generation",
        "movie-0",
        "trace_generation",
        "movie-0",
        "New trace generation",
        "2026-12-09T00:00:00+00:00",
    )
    text = stale_warning([mark, mark])
    assert text is not None
    assert text.startswith("Correction version 2 has stale evidence: New trace generation")
    assert text.count("New trace generation") == 1
    assert "Finish review will refuse it" in text
    assert "click Mark stale and Calculate again on this page" in text
    assert "approve a new version" in text


def _wait(shell, qtbot) -> None:
    qtbot.waitUntil(lambda: not shell.is_idealizing, timeout=20_000)


def test_apply_applies_the_approved_version(shell, qtbot, tmp_path) -> None:
    """The apply publishes a new project file, and the window's claim moves to it (#1796)."""
    from tether.gui import shell as shell_mod
    from tether.gui.corrected_review import APPLY_TEXT

    path = _approved(tmp_path, stale=False)
    assert shell.load_project(path) is not None
    page = shell.review_page
    button = page.apply_button
    assert button.text() == APPLY_TEXT
    assert button.isEnabled(), button.toolTip()
    assert page.stale_label.isHidden()
    assert _words("CALIBRATION_APPROVED") in page.status_label.text()

    before = shell_mod._project_owner_key(path)
    assert shell.apply_correction_version(), shell.messages.latest.text
    _wait(shell, qtbot)
    assert _state(path) == "CORRECTED_REVIEW"
    assert shell.messages.latest.text == (
        "Correction version 1 applied to 12 molecules; "
        "the traces in corrected E wait for your review"
    )
    after = shell_mod._project_owner_key(path)
    assert after != before
    assert shell._claimed_project_key == after
    # The gates read the project again once the write settles.
    qtbot.waitUntil(lambda: _words("CORRECTED_REVIEW") in button.toolTip(), timeout=5_000)
    assert not button.isEnabled()
    assert _words("CORRECTED_REVIEW") in button.toolTip()
    assert page.finish_button.isEnabled(), page.finish_button.toolTip()


def test_a_stale_approved_version_warns_beside_apply_and_stays_applicable(
    shell, qtbot, tmp_path
) -> None:
    path = _approved(tmp_path, stale=True)
    assert shell.load_project(path) is not None
    page = shell.review_page
    assert page.apply_button.isEnabled(), page.apply_button.toolTip()
    assert not page.stale_label.isHidden()
    warning = page.stale_label.text()
    assert warning.startswith("Correction version 1 has stale evidence")
    assert "The way back: apply it" in warning

    assert shell.apply_correction_version(), shell.messages.latest.text
    _wait(shell, qtbot)
    assert "Finish review will refuse it" in shell.messages.latest.text
    assert _state(path) == "CORRECTED_REVIEW"
    # The page reads again once the write settles: in CORRECTED_REVIEW the warning names the
    # next clicks of the way back (#1840).
    qtbot.waitUntil(
        lambda: page.stale_label.text().startswith("A version the review depends on is stale"),
        timeout=5_000,
    )
    assert not page.finish_button.isEnabled()
    assert "factor_version" in page.finish_button.toolTip()


def test_apply_before_an_approval_is_refused(shell, tmp_path) -> None:
    from test_shell_corrections import _store  # noqa: PLC2701

    project = _store(tmp_path)
    assert shell.load_project(project.path) is not None
    button = shell.review_page.apply_button
    assert not button.isEnabled()
    assert _words("GAMMA_REVIEW") in button.toolTip()
    assert not shell.apply_correction_version()
    assert "Apply correction version unavailable" in shell.messages.latest.text


def test_the_review_warning_text_needs_no_qt_and_names_the_next_clicks() -> None:
    from tether.gui.corrected_review import AGAIN_TEXT, CHANGED_TEXT, review_stale_warning

    assert review_stale_warning(None) is None
    text = review_stale_warning("factor_version '1' is stale (New trace generation)")
    assert text is not None
    assert text.startswith("A version the review depends on is stale: factor_version '1'")
    assert f"Click {CHANGED_TEXT}, then {AGAIN_TEXT}" in text


def test_evidence_changed_and_calculate_again_lead_back_from_a_stale_version(
    shell, tmp_path
) -> None:
    """Each button is on only in its state, and the two clicks reach GAMMA_REVIEW (#1840)."""
    from test_services_correction_events import stale_applied_project  # noqa: PLC2701
    from tether.gui.corrected_review import AGAIN_TEXT, CHANGED_TEXT

    project = stale_applied_project(tmp_path)
    project.release_lock()
    path = project.path
    assert shell.load_project(path) is not None
    page = shell.review_page
    changed, again = page.changed_button, page.again_button
    assert (changed.text(), again.text()) == (CHANGED_TEXT, AGAIN_TEXT)
    assert changed.isEnabled(), changed.toolTip()
    assert not again.isEnabled()
    assert _words("CORRECTED_REVIEW") in again.toolTip()
    assert not page.finish_button.isEnabled()
    assert not page.stale_label.isHidden()
    assert page.stale_label.text().startswith("A version the review depends on is stale")

    assert not shell.calculate_again()
    refused = _in_words(shell.messages.latest.text)
    assert "Calculate again unavailable" in refused
    assert f"calculated again in the state “{_words('CALIBRATION_STALE')}”" in refused
    assert _state(path) == "CORRECTED_REVIEW"

    changed.click()
    assert _state(path) == "CALIBRATION_STALE"
    assert "Calibration evidence changes sent" in shell.messages.latest.text
    assert "; the corrections are out of date. Click" in shell.messages.latest.text
    assert not changed.isEnabled()
    # A long reason takes several lines in the tooltip (#2320).
    assert _words("CALIBRATION_STALE") in changed.toolTip().replace("\n", " ")
    assert again.isEnabled(), again.toolTip()
    assert not shell.calibration_changed()
    refused = _in_words(shell.messages.latest.text)
    assert f"the correction state is “{_words('CALIBRATION_STALE')}”, and calibration" in refused
    assert f"is sent in the state “{_words('CORRECTED_REVIEW')}”" in refused
    assert page.stale_label.isHidden()
    assert _words("CALIBRATION_STALE") in page.status_label.text()

    again.click()
    assert _state(path) == "GAMMA_REVIEW"
    done = f"Calculated again; {_words('GAMMA_REVIEW')} ("
    assert shell.messages.latest.text.startswith(done)
    assert not again.isEnabled()
    assert _words("GAMMA_REVIEW") in again.toolTip()


def test_evidence_changed_is_off_while_the_review_is_current(shell, tmp_path) -> None:
    path = _corrected_review(tmp_path)
    assert shell.load_project(path) is not None
    page = shell.review_page
    assert page.finish_button.isEnabled(), page.finish_button.toolTip()
    assert not page.changed_button.isEnabled()
    assert "no version that the review depends on is stale" in page.changed_button.toolTip()
    assert page.stale_label.isHidden()
    assert not shell.calibration_changed()
    assert "Mark stale unavailable" in shell.messages.latest.text
    assert _state(path) == "CORRECTED_REVIEW"
