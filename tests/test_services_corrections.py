# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""A total correction failure and its manual recovery, as the services read and apply them (#361).

Qt-free: [`correction_failure`][tether.services.corrections.correction_failure] decides when
the banner of the window is due, and
[`apply_override`][tether.services.corrections.apply_override] is its manual recovery, the
pass with the override and the events of G03 that record it, published together. Each test
reads the real ``.tether``.
"""

from __future__ import annotations

import h5py
import numpy as np
import pytest

from tether.project import correction_states as cs
from tether.project.correct import (
    METHOD_APPARENT_TOGGLE,
    METHOD_APPARENT_UNAVAILABLE,
    METHOD_CORRECTED,
    METHOD_MANUAL,
    compute_corrected_fret,
)
from tether.services import corrections as svc
from tether.services.base import RequestRefused

N_FRAMES = 40
NAN = float("nan")
ME = cs.Actor.person("tester")
SOURCE = "donor-only sample of 2026-11-02"


_HELD: list = []


@pytest.fixture(autouse=True)
def _release_locks():
    yield
    while _HELD:
        _HELD.pop().release_lock()


def _store(tmp_path, *, alpha, gamma, conditions=None, factors=True):
    """A real, locked ``.tether`` whose molecules carry the applied α and γ given.

    ``conditions`` sets each molecule's ``condition_id``. ``factors`` writes
    ``/settings/leakage`` and ``/settings/gamma`` as the α and γ passes do, so the project
    starts in GAMMA_REVIEW; without them it starts in APPARENT_REVIEW.
    """
    from _analysis_store import build_store_with_channels

    n = len(alpha)
    rng = np.random.default_rng(3)
    donor = rng.normal(600.0, 15.0, size=(n, N_FRAMES))
    acceptor = rng.normal(400.0, 15.0, size=(n, N_FRAMES))
    project, _keys = build_store_with_channels(tmp_path, donor, acceptor, name="fail.tether")
    with h5py.File(project.path, "r+") as f:
        table = f["molecules"]["table"][:]
        table["alpha"] = alpha
        table["gamma"] = gamma
        if conditions is not None:
            table["condition_id"] = conditions
        f["molecules"]["table"][:] = table
        if factors:
            f["settings"].create_group("leakage").attrs["alpha"] = 0.1
            f["settings"].create_group("gamma").attrs["gamma"] = 1.1
    project.acquire_lock()
    _HELD.append(project)
    return project


@pytest.fixture
def failed(tmp_path):
    """Four molecules of one condition, none with a factor, after a pass: a total failure."""
    project = _store(tmp_path, alpha=[NAN] * 4, gamma=[NAN] * 4)
    compute_corrected_fret(project.path)
    return project


def _methods(path) -> list[str]:
    with h5py.File(path, "r") as f:
        return [
            m.decode() if isinstance(m, bytes) else str(m)
            for m in f["molecules"]["table"]["correction_method"]
        ]


def _events(path) -> list[tuple[str, str, str]]:
    return [
        (r.from_state.value, r.event.value, r.to_state.value)
        for r in cs.read_correction_transitions(path)
    ]


def _condition(path) -> str:
    (only,) = svc.correction_conditions(path)
    return only


# --- when the banner is due ----------------------------------------------------------------


def test_a_total_failure_in_the_start_state_is_due_with_its_condition(failed) -> None:
    failure = svc.correction_failure(failed.path)

    assert failure is not None
    assert failure.state == "GAMMA_REVIEW"
    assert failure.conditions == (_condition(failed.path),)
    assert failure.every_molecule is True
    assert set(_methods(failed.path)) == {METHOD_APPARENT_UNAVAILABLE}


def test_apparent_e_by_choice_is_no_failure(tmp_path) -> None:
    project = _store(tmp_path, alpha=[NAN] * 4, gamma=[NAN] * 4)
    compute_corrected_fret(project.path, apparent_e_only=True)

    assert svc.correction_failure(project.path) is None


def test_a_project_with_corrected_molecules_and_no_pass_is_not_due(tmp_path) -> None:
    project = _store(tmp_path, alpha=[0.1] * 4, gamma=[1.2] * 4)
    assert svc.correction_failure(project.path) is None  # no pass yet
    compute_corrected_fret(project.path)
    assert svc.correction_failure(project.path) is None  # every molecule corrected


def test_one_failed_condition_of_two_is_due_and_named(tmp_path) -> None:
    project = _store(
        tmp_path,
        alpha=[0.1, 0.1, NAN, NAN],
        gamma=[1.2, 1.2, NAN, NAN],
        conditions=["cond-a", "cond-a", "cond-b", "cond-b"],
    )
    compute_corrected_fret(project.path)

    failure = svc.correction_failure(project.path)

    assert failure is not None
    assert failure.conditions == ("cond-b",)
    assert failure.every_molecule is False
    assert svc.correction_conditions(project.path) == ("cond-a", "cond-b")


def test_a_pass_scoped_to_one_movie_fails_every_molecule_only_if_every_condition_fails(
    tmp_path,
) -> None:
    # An appended acquisition (movie m2) without usable factors beside a corrected condition.
    project = _store(
        tmp_path,
        alpha=[0.1, 0.1, NAN, NAN],
        gamma=[1.2, 1.2, NAN, NAN],
        conditions=["cond-a", "cond-a", "cond-b", "cond-b"],
    )
    with h5py.File(project.path, "r+") as f:
        table = f["molecules"]["table"][:]
        table["movie_id"][2:] = "m2"
        f["molecules"]["table"][:] = table
    compute_corrected_fret(project.path)
    summary = compute_corrected_fret(project.path, movie_id="m2")
    assert summary.total_failure  # of the molecules of m2 only

    failure = svc.correction_failure(project.path)

    assert failure.conditions == ("cond-b",)
    assert failure.every_molecule is False


def _two_movies(tmp_path):
    """cond-a in movie 1 with factors, cond-b in movie m2 without: an appended acquisition."""
    project = _store(
        tmp_path,
        alpha=[0.1, 0.1, NAN, NAN],
        gamma=[1.2, 1.2, NAN, NAN],
        conditions=["cond-a", "cond-a", "cond-b", "cond-b"],
    )
    with h5py.File(project.path, "r+") as f:
        table = f["molecules"]["table"][:]
        table["movie_id"][2:] = "m2"
        f["molecules"]["table"][:] = table
    return project


def test_apparent_e_by_choice_stays_no_failure_after_a_pass_scoped_to_another_movie(
    tmp_path,
) -> None:
    # The scoped pass carries cond-a's record as the apparent-E-by-choice pass wrote it,
    # which counts no correction there; its molecules still carry their α and γ.
    project = _two_movies(tmp_path)
    compute_corrected_fret(project.path, apparent_e_only=True)
    compute_corrected_fret(project.path, movie_id="m2")

    failure = svc.correction_failure(project.path)

    assert failure is not None
    assert failure.conditions == ("cond-b",)
    assert failure.every_molecule is False


def test_a_pass_before_conditions_were_recorded_names_only_the_conditions_that_failed(
    tmp_path,
) -> None:
    # Before #624 a pass scoped to one movie stamped its own failure and no condition.
    project = _two_movies(tmp_path)
    compute_corrected_fret(project.path)
    compute_corrected_fret(project.path, movie_id="m2")
    with h5py.File(project.path, "r+") as f:
        attrs = f["settings"]["correction"].attrs
        assert bool(attrs["total_failure"])
        for name in ("conditions", "n_conditions"):
            if name in attrs:
                del attrs[name]

    failure = svc.correction_failure(project.path)

    assert failure is not None
    assert failure.conditions == ("cond-b",)
    assert failure.every_molecule is False


def test_calibration_blocked_is_due_without_a_recorded_failure(tmp_path) -> None:
    project = _store(tmp_path, alpha=[0.1] * 4, gamma=[NAN] * 4)
    cs.send_event(project, cs.CorrectionEvent.INSUFFICIENT_EVIDENCE, ME)

    failure = svc.correction_failure(project.path)

    assert failure is not None
    assert failure.state == "CALIBRATION_BLOCKED"
    assert failure.conditions == ()


def test_apparent_review_is_not_due(tmp_path) -> None:
    # A project with no factor yet: a pass would store one and leave this state (ADR-0131).
    project = _store(tmp_path, alpha=[NAN] * 4, gamma=[NAN] * 4, factors=False)

    assert svc.correction_state_name(project.path) == "APPARENT_REVIEW"
    assert svc.correction_failure(project.path) is None


@pytest.mark.parametrize(
    ("events", "state"),
    [
        (("approve",), "CALIBRATION_APPROVED"),
        (("approve", "apply correction version"), "CORRECTED_REVIEW"),
        # The pass runs there, but its way out is to calculate the factors again.
        (
            ("approve", "apply correction version", "calibration evidence changes"),
            "CALIBRATION_STALE",
        ),
    ],
)
def test_other_states_are_not_due_whatever_the_last_pass_recorded(failed, events, state) -> None:
    for event in events:
        cs.send_event(failed, event, ME, gamma=1.1, factor_version="f1", correction_version="c1")

    assert svc.correction_state_name(failed.path) == state
    assert svc.correction_failure(failed.path) is None


def test_a_pass_before_conditions_were_recorded_fails_every_molecule(failed) -> None:
    with h5py.File(failed.path, "r+") as f:
        del f["settings"]["correction"].attrs["conditions"]

    failure = svc.correction_failure(failed.path)

    assert failure is not None
    assert failure.every_molecule is True
    assert failure.conditions == (_condition(failed.path),)


def test_the_key_changes_with_each_pass_and_each_transition(failed) -> None:
    first = svc.correction_failure(failed.path)
    compute_corrected_fret(failed.path)
    second = svc.correction_failure(failed.path)
    cs.send_event(failed, cs.CorrectionEvent.INSUFFICIENT_EVIDENCE, ME)
    third = svc.correction_failure(failed.path)

    assert first is not None and second is not None and third is not None
    assert len({first.key, second.key, third.key}) == 3


# --- what the manual recovery refuses, before any write --------------------------------------


@pytest.mark.parametrize(
    ("values", "words"),
    [
        ({"gamma": 0.0}, "above 0"),
        ({"gamma": -1.2}, "above 0"),
        ({"gamma": NAN}, "above 0"),
        ({"gamma": None}, "above 0"),
        ({"alpha": float("inf")}, "α must be a finite number"),
        ({"source": "   "}, "source"),
        ({"condition_id": "cond-nowhere"}, "did not fail"),
        ({"alpha": None}, "has no leakage factor α"),
    ],
)
def test_the_override_is_refused_and_nothing_is_written(failed, values, words) -> None:
    args = {
        "condition_id": _condition(failed.path),
        "alpha": 0.1,
        "gamma": 1.2,
        "source": SOURCE,
        **values,
    }
    before = failed.path.read_bytes()

    assert words in svc.override_refusal(failed.path, **args)
    with pytest.raises(RequestRefused, match="not available"):
        svc.apply_override(failed, **args)

    assert failed.path.read_bytes() == before


def test_the_override_is_refused_outside_a_failure(tmp_path) -> None:
    project = _store(tmp_path, alpha=[0.1] * 4, gamma=[1.2] * 4)
    args = {"condition_id": _condition(project.path), "alpha": 0.1, "gamma": 1.2, "source": SOURCE}
    why = "the project records no correction failure, so there is nothing to recover from"

    assert svc.override_refusal(project.path, **args) == why  # no pass has run
    compute_corrected_fret(project.path, apparent_e_only=True)
    assert svc.override_refusal(project.path, **args) == why  # apparent E by choice
    compute_corrected_fret(project.path)
    assert svc.override_refusal(project.path, **args) == why  # every molecule corrected
    cs.send_event(project, cs.CorrectionEvent.APPROVE, ME, gamma=1.1, factor_version="f1")
    assert "CALIBRATION_APPROVED" in svc.override_refusal(project.path, **args)


def test_alpha_may_be_left_out_where_every_molecule_carries_one(tmp_path) -> None:
    project = _store(tmp_path, alpha=[0.1] * 4, gamma=[NAN] * 4)
    compute_corrected_fret(project.path)
    args = {"condition_id": _condition(project.path), "gamma": 1.2, "source": SOURCE}

    assert svc.override_refusal(project.path, alpha=None, **args) is None


# --- what the manual recovery writes ---------------------------------------------------------


def test_in_the_start_state_the_override_records_the_block_and_the_sourced_override(
    failed,
) -> None:
    cond = _condition(failed.path)

    result = svc.apply_override(failed, condition_id=cond, alpha=0.08, gamma=1.3, source=SOURCE)

    assert result.state == "GAMMA_REVIEW"
    assert result.summary.override_condition_id == cond
    assert result.summary.n_manual == 4
    assert set(_methods(failed.path)) == {METHOD_MANUAL}
    assert _events(failed.path) == [
        ("GAMMA_REVIEW", "insufficient evidence", "CALIBRATION_BLOCKED"),
        ("CALIBRATION_BLOCKED", "sourced override", "GAMMA_REVIEW"),
    ]
    override = cs.read_correction_transitions(failed.path)[-1]
    assert override.detail["source"] == SOURCE
    assert override.detail["alpha"] == 0.08
    assert override.detail["gamma"] == 1.3
    assert override.actor.by == "person"
    # The manual factor is the proposal of GAMMA_REVIEW, and no failure is left.
    assert cs.read_correction_state(failed.path).proposal == {"alpha": 0.08, "gamma": 1.3}
    assert svc.correction_failure(failed.path) is None


def test_in_calibration_blocked_the_override_is_the_way_out(tmp_path) -> None:
    project = _store(tmp_path, alpha=[0.1] * 4, gamma=[NAN] * 4)
    compute_corrected_fret(project.path)
    cs.send_event(project, cs.CorrectionEvent.INSUFFICIENT_EVIDENCE, ME)
    cond = _condition(project.path)

    result = svc.apply_override(project, condition_id=cond, alpha=None, gamma=1.3, source=SOURCE)

    assert result.state == "GAMMA_REVIEW"
    assert _events(project.path)[-1] == ("CALIBRATION_BLOCKED", "sourced override", "GAMMA_REVIEW")
    assert "alpha" not in cs.read_correction_transitions(project.path)[-1].detail
    assert set(_methods(project.path)) == {METHOD_MANUAL}
    with h5py.File(project.path, "r") as f:
        np.testing.assert_array_equal(f["molecules"]["table"]["alpha"], [0.1] * 4)
        np.testing.assert_array_equal(f["molecules"]["table"]["gamma"], [1.3] * 4)


def test_in_bleedthrough_required_the_override_confirms_a_sourced_alpha(tmp_path) -> None:
    project = _store(tmp_path, alpha=[NAN] * 4, gamma=[NAN] * 4, factors=False)
    cs.send_event(project, cs.CorrectionEvent.FINISH_INITIAL_CURATION, ME)
    compute_corrected_fret(project.path)
    assert svc.correction_failure(project.path).state == "BLEEDTHROUGH_REQUIRED"
    cond = _condition(project.path)
    args = {"condition_id": cond, "gamma": 1.3, "source": SOURCE}

    assert "BLEEDTHROUGH_REQUIRED" in svc.override_refusal(project.path, alpha=None, **args)
    result = svc.apply_override(project, alpha=0.07, **args)

    assert result.state == "GAMMA_REVIEW"
    assert _events(project.path)[-1] == (
        "BLEEDTHROUGH_REQUIRED",
        "confirm bleedthrough factor",
        "GAMMA_REVIEW",
    )
    assert set(_methods(project.path)) == {METHOD_MANUAL}


def test_the_override_applies_to_its_condition_only(tmp_path) -> None:
    project = _store(
        tmp_path,
        alpha=[0.1, 0.1, NAN, NAN],
        gamma=[1.2, 1.2, NAN, NAN],
        conditions=["cond-a", "cond-a", "cond-b", "cond-b"],
    )
    compute_corrected_fret(project.path)

    svc.apply_override(project, condition_id="cond-b", alpha=0.09, gamma=1.4, source=SOURCE)

    assert _methods(project.path) == [METHOD_CORRECTED] * 2 + [METHOD_MANUAL] * 2


def _broken_pass(monkeypatch) -> None:
    from tether.project import correct

    def broken(*args, **kwargs):
        raise OSError("disk full")

    monkeypatch.setattr(correct, "compute_corrected_fret", broken)


def test_a_failed_pass_changes_nothing_and_the_entry_is_offered_again(failed, monkeypatch) -> None:
    _broken_pass(monkeypatch)
    cond = _condition(failed.path)
    before = failed.path.read_bytes()

    with pytest.raises(OSError, match="disk full"):
        svc.apply_override(failed, condition_id=cond, alpha=0.08, gamma=1.3, source=SOURCE)

    # The events and the pass publish together: none of them is on record.
    assert failed.path.read_bytes() == before
    assert _events(failed.path) == []
    failure = svc.correction_failure(failed.path)
    assert failure is not None and failure.state == "GAMMA_REVIEW"
    monkeypatch.undo()
    result = svc.apply_override(failed, condition_id=cond, alpha=0.08, gamma=1.3, source=SOURCE)
    assert result.state == "GAMMA_REVIEW"
    assert set(_methods(failed.path)) == {METHOD_MANUAL}


def _failing_send(monkeypatch, event: str) -> None:
    real = cs.send_event

    def send(project, sent, *args, **kwargs):
        if cs.CorrectionEvent(sent).value == event:
            raise OSError("unable to lock file")
        return real(project, sent, *args, **kwargs)

    monkeypatch.setattr(cs, "send_event", send)


def test_an_event_that_fails_after_the_pass_publishes_nothing(tmp_path, monkeypatch) -> None:
    # The last condition in apparent E, in BLEEDTHROUGH_REQUIRED: the event is its only way out.
    project = _store(tmp_path, alpha=[NAN] * 4, gamma=[NAN] * 4, factors=False)
    cs.send_event(project, cs.CorrectionEvent.FINISH_INITIAL_CURATION, ME)
    compute_corrected_fret(project.path)
    cond = _condition(project.path)
    before = project.path.read_bytes()
    _failing_send(monkeypatch, "confirm bleedthrough factor")

    with pytest.raises(OSError, match="unable to lock file"):
        svc.apply_override(project, condition_id=cond, alpha=0.07, gamma=1.3, source=SOURCE)

    # No molecule carries the values, so the entry is offered again and succeeds.
    assert project.path.read_bytes() == before
    assert svc.correction_failure(project.path).state == "BLEEDTHROUGH_REQUIRED"
    monkeypatch.undo()
    result = svc.apply_override(project, condition_id=cond, alpha=0.07, gamma=1.3, source=SOURCE)
    assert result.state == "GAMMA_REVIEW"
    assert set(_methods(project.path)) == {METHOD_MANUAL}


def test_a_follow_up_that_fails_publishes_nothing(tmp_path, monkeypatch) -> None:
    project = _store(tmp_path, alpha=[NAN] * 4, gamma=[NAN] * 4, conditions=["a", "a", "b", "b"])
    compute_corrected_fret(project.path)
    before = project.path.read_bytes()
    real = cs.send_event
    sent: list[str] = []

    def send(project, event, *args, **kwargs):
        sent.append(cs.CorrectionEvent(event).value)
        if len(sent) == 3:  # the insufficient evidence that follows the override
            raise OSError("unable to lock file")
        return real(project, event, *args, **kwargs)

    monkeypatch.setattr(cs, "send_event", send)

    with pytest.raises(OSError, match="unable to lock file"):
        svc.apply_override(project, condition_id="a", alpha=0.1, gamma=1.2, source=SOURCE)

    assert sent == ["insufficient evidence", "sourced override", "insufficient evidence"]
    assert project.path.read_bytes() == before


def test_the_core_publishes_nothing_when_no_molecule_takes_the_values(failed) -> None:
    from tether.project.correct import apply_sourced_override

    before = failed.path.read_bytes()

    # Without α, the molecules (none with an α of its own) cannot take the manual γ.
    with pytest.raises(ValueError, match="took the manual values"):
        apply_sourced_override(
            failed, condition_id=_condition(failed.path), gamma=1.3, source=SOURCE, actor=ME
        )

    assert failed.path.read_bytes() == before


def test_the_core_refuses_a_state_with_no_failure_to_recover_from(tmp_path) -> None:
    from tether.project.correct import apply_sourced_override

    project = _store(tmp_path, alpha=[0.1] * 4, gamma=[1.2] * 4, factors=False)
    assert cs.read_correction_state(project.path).state.value == "APPARENT_REVIEW"
    before = project.path.read_bytes()

    with pytest.raises(cs.CorrectionTransitionError, match="APPARENT_REVIEW"):
        apply_sourced_override(
            project, condition_id=_condition(project.path), gamma=1.3, source=SOURCE, actor=ME
        )

    assert project.path.read_bytes() == before


def test_a_failed_pass_in_calibration_blocked_leaves_it_blocked(tmp_path, monkeypatch) -> None:
    # Blocked after a pass that left the condition failed (no γ), the one it can recover.
    project = _store(tmp_path, alpha=[0.1] * 4, gamma=[NAN] * 4)
    compute_corrected_fret(project.path)
    cs.send_event(project, cs.CorrectionEvent.INSUFFICIENT_EVIDENCE, ME)
    events = _events(project.path)
    _broken_pass(monkeypatch)

    with pytest.raises(OSError, match="disk full"):
        svc.apply_override(
            project, condition_id=_condition(project.path), alpha=None, gamma=1.3, source=SOURCE
        )

    assert _events(project.path) == events
    assert svc.correction_failure(project.path).state == "CALIBRATION_BLOCKED"
    assert set(_methods(project.path)) == {METHOD_APPARENT_UNAVAILABLE}


def test_a_failed_pass_in_bleedthrough_required_confirms_nothing(tmp_path, monkeypatch) -> None:
    project = _store(tmp_path, alpha=[NAN] * 4, gamma=[NAN] * 4, factors=False)
    cs.send_event(project, cs.CorrectionEvent.FINISH_INITIAL_CURATION, ME)
    compute_corrected_fret(project.path)
    events = _events(project.path)
    _broken_pass(monkeypatch)

    with pytest.raises(OSError, match="disk full"):
        svc.apply_override(
            project, condition_id=_condition(project.path), alpha=0.07, gamma=1.3, source=SOURCE
        )

    assert _events(project.path) == events
    assert svc.correction_failure(project.path).state == "BLEEDTHROUGH_REQUIRED"
    with h5py.File(project.path, "r") as f:
        assert np.isnan(f["molecules"]["table"]["alpha"]).all()


#: The events of an override in the start state, both sent to the staged copy before its publish.
_STAGED_EVENTS = ["insufficient evidence", "sourced override"]


def _record_sent(monkeypatch) -> list[str]:
    """Record each event once it is sent: the list is complete only after the staged pass."""
    real = cs.send_event
    sent: list[str] = []

    def send(project, event, *args, **kwargs):
        status = real(project, event, *args, **kwargs)
        sent.append(cs.CorrectionEvent(event).value)
        return status

    monkeypatch.setattr(cs, "send_event", send)
    return sent


def _keeps_its_factors_and_transitions(project, before: bytes) -> None:
    assert _events(project.path) == []
    with h5py.File(project.path, "r") as f:
        assert np.isnan(f["molecules"]["table"]["alpha"]).all()
        assert np.isnan(f["molecules"]["table"]["gamma"]).all()
    assert set(_methods(project.path)) == {METHOD_APPARENT_UNAVAILABLE}
    assert project.path.read_bytes() == before


def test_a_lock_that_changes_hands_at_the_publish_records_no_override(failed, monkeypatch) -> None:
    from tether.project import lock

    sent = _record_sent(monkeypatch)
    before = failed.path.read_bytes()

    def stolen_at_the_publish() -> None:
        # The staged pass and its events are done, so the check is the one before the publish.
        if sent == _STAGED_EVENTS:
            raise lock.LockedError(None, path=failed.lock_path)

    with pytest.raises(lock.LockedError):
        svc.apply_override(
            failed,
            condition_id=_condition(failed.path),
            alpha=0.08,
            gamma=1.3,
            source=SOURCE,
            write_guard=stolen_at_the_publish,
        )

    assert sent == _STAGED_EVENTS
    _keeps_its_factors_and_transitions(failed, before)


def test_a_lock_stolen_at_the_publish_publishes_nothing(failed, monkeypatch) -> None:
    from tether.project import lock

    sent = _record_sent(monkeypatch)
    real = cs._held_nonce

    def stolen_at_the_publish(project):
        return "a successor's nonce" if sent == _STAGED_EVENTS else real(project)

    monkeypatch.setattr(cs, "_held_nonce", stolen_at_the_publish)
    before = failed.path.read_bytes()

    with pytest.raises(lock.LockedError):
        svc.apply_override(
            failed, condition_id=_condition(failed.path), alpha=0.08, gamma=1.3, source=SOURCE
        )

    assert sent == _STAGED_EVENTS
    _keeps_its_factors_and_transitions(failed, before)


@pytest.mark.parametrize(
    ("conditions", "state"),
    [(None, "GAMMA_REVIEW"), (["a", "a", "b", "b"], "CALIBRATION_BLOCKED")],
)
def test_a_failed_read_after_the_publish_still_reports_the_override(
    tmp_path, monkeypatch, conditions, state
) -> None:
    from tether.project import correct

    project = _store(tmp_path, alpha=[NAN] * 4, gamma=[NAN] * 4, conditions=conditions)
    compute_corrected_fret(project.path)
    cond = svc.correction_conditions(project.path)[0]
    real_apply, real_state = correct.apply_sourced_override, svc.correction_state_name
    published: list[bool] = []

    def apply(*args, **kwargs):
        summary = real_apply(*args, **kwargs)
        published.append(True)
        return summary

    def state_name(path):
        if published:
            raise OSError("unable to open file")
        return real_state(path)

    monkeypatch.setattr(correct, "apply_sourced_override", apply)
    monkeypatch.setattr(svc, "correction_state_name", state_name)

    result = svc.apply_override(project, condition_id=cond, alpha=0.08, gamma=1.3, source=SOURCE)

    # The values and their transitions are on disk, so the override is reported as applied.
    assert published == [True]
    assert result.state == state == real_state(project.path)
    assert result.summary.override_condition_id == cond
    assert _events(project.path)[1] == ("CALIBRATION_BLOCKED", "sourced override", "GAMMA_REVIEW")


def test_a_second_call_waits_and_is_refused_once_the_first_recovered_the_condition(
    failed, monkeypatch
) -> None:
    import threading

    cond = _condition(failed.path)
    inside, go, checked = threading.Event(), threading.Event(), threading.Event()
    real = svc.override_refusal
    outcome: dict[str, object] = {}

    def refusal(path, **kwargs):
        if threading.current_thread().name == "second":
            checked.set()
        return real(path, **kwargs)

    def held_open() -> None:
        if not inside.is_set():
            inside.set()
            assert go.wait(10)

    def call(name: str, **values) -> None:
        try:
            outcome[name] = svc.apply_override(failed, condition_id=cond, **values)
        except Exception as exc:  # noqa: BLE001 - the test reads what each call ended in
            outcome[name] = exc

    monkeypatch.setattr(svc, "override_refusal", refusal)
    first = threading.Thread(
        target=call,
        args=("first",),
        kwargs={"alpha": 0.08, "gamma": 1.3, "source": SOURCE, "write_guard": held_open},
    )
    second = threading.Thread(
        target=call,
        args=("second",),
        kwargs={"alpha": 0.2, "gamma": 2.0, "source": "another sample"},
        name="second",
    )
    first.start()
    try:
        assert inside.wait(10)
        second.start()
        # The first call holds the transition lock from its check to its publish.
        assert not checked.wait(0.5)
    finally:
        go.set()
        first.join(10)
        if second.ident is not None:  # started
            second.join(10)

    assert outcome["first"].state == "GAMMA_REVIEW"
    assert isinstance(outcome["second"], RequestRefused)
    assert "records no correction failure" in str(outcome["second"])
    # The second call replaced nothing: the first one's factors and transitions stay.
    with h5py.File(failed.path, "r") as f:
        np.testing.assert_array_equal(f["molecules"]["table"]["gamma"], [1.3] * 4)
    assert _events(failed.path) == [
        ("GAMMA_REVIEW", "insufficient evidence", "CALIBRATION_BLOCKED"),
        ("CALIBRATION_BLOCKED", "sourced override", "GAMMA_REVIEW"),
    ]


def test_a_project_without_the_writer_lock_is_refused_before_any_write(failed) -> None:
    from tether.project import lock

    _HELD.remove(failed)
    assert failed.release_lock()
    before = failed.path.read_bytes()

    with pytest.raises(lock.LockedError):
        svc.apply_override(
            failed, condition_id=_condition(failed.path), alpha=0.08, gamma=1.3, source=SOURCE
        )

    assert failed.path.read_bytes() == before


def test_the_project_stays_blocked_while_another_condition_is_in_apparent_e(tmp_path) -> None:
    project = _store(tmp_path, alpha=[NAN] * 4, gamma=[NAN] * 4, conditions=["a", "a", "b", "b"])
    compute_corrected_fret(project.path)
    assert svc.correction_failure(project.path).conditions == ("a", "b")

    result = svc.apply_override(project, condition_id="a", alpha=0.1, gamma=1.2, source=SOURCE)

    # ADR-0158: one state for the project, blocked while any condition's factor is withheld.
    assert result.state == "CALIBRATION_BLOCKED"
    assert _events(project.path) == [
        ("GAMMA_REVIEW", "insufficient evidence", "CALIBRATION_BLOCKED"),
        ("CALIBRATION_BLOCKED", "sourced override", "GAMMA_REVIEW"),
        ("GAMMA_REVIEW", "insufficient evidence", "CALIBRATION_BLOCKED"),
    ]
    assert "'b'" in cs.read_correction_transitions(project.path)[-1].detail["note"]
    left = svc.correction_failure(project.path)
    assert (left.state, left.conditions) == ("CALIBRATION_BLOCKED", ("b",))

    result = svc.apply_override(project, condition_id="b", alpha=0.2, gamma=1.4, source=SOURCE)

    assert result.state == "GAMMA_REVIEW"
    assert _events(project.path)[-1] == ("CALIBRATION_BLOCKED", "sourced override", "GAMMA_REVIEW")
    assert svc.correction_failure(project.path) is None
    assert set(_methods(project.path)) == {METHOD_MANUAL}


def test_a_confirmed_alpha_for_one_condition_leaves_the_other_blocked(tmp_path) -> None:
    project = _store(
        tmp_path,
        alpha=[NAN] * 4,
        gamma=[NAN] * 4,
        conditions=["a", "a", "b", "b"],
        factors=False,
    )
    cs.send_event(project, cs.CorrectionEvent.FINISH_INITIAL_CURATION, ME)
    compute_corrected_fret(project.path)

    result = svc.apply_override(project, condition_id="a", alpha=0.07, gamma=1.3, source=SOURCE)

    assert result.state == "CALIBRATION_BLOCKED"
    assert _events(project.path)[-2:] == [
        ("BLEEDTHROUGH_REQUIRED", "confirm bleedthrough factor", "GAMMA_REVIEW"),
        ("GAMMA_REVIEW", "insufficient evidence", "CALIBRATION_BLOCKED"),
    ]
    assert svc.correction_failure(project.path).conditions == ("b",)
    # The condition left in apparent E has no α, so its override needs one.
    assert "leakage factor" in svc.override_refusal(
        project.path, condition_id="b", alpha=None, gamma=1.3, source=SOURCE
    )


# --- the recovery takes only a failed condition, and keeps apparent E by choice (#1769) ------


def test_a_condition_that_did_not_fail_is_refused_and_nothing_is_written(tmp_path) -> None:
    # Decision 2 of #1769: the banner's recovery accepts only a condition that failed.
    project = _store(
        tmp_path,
        alpha=[0.1, 0.1, NAN, NAN],
        gamma=[1.2, 1.2, NAN, NAN],
        conditions=["cond-a", "cond-a", "cond-b", "cond-b"],
    )
    compute_corrected_fret(project.path)
    args = {"alpha": 0.09, "gamma": 1.4, "source": SOURCE}
    before = project.path.read_bytes()

    why = svc.override_refusal(project.path, condition_id="cond-a", **args)
    assert "'cond-a' did not fail" in why
    assert "('cond-b')" in why
    assert "step 3" in why
    with pytest.raises(RequestRefused, match="did not fail"):
        svc.apply_override(project, condition_id="cond-a", **args)

    assert project.path.read_bytes() == before
    assert svc.override_refusal(project.path, condition_id="cond-b", **args) is None


def test_a_recovered_condition_is_refused_while_another_still_fails(tmp_path) -> None:
    project = _store(tmp_path, alpha=[NAN] * 4, gamma=[NAN] * 4, conditions=["a", "a", "b", "b"])
    compute_corrected_fret(project.path)
    svc.apply_override(project, condition_id="a", alpha=0.1, gamma=1.2, source=SOURCE)
    assert svc.correction_failure(project.path).conditions == ("b",)
    before = project.path.read_bytes()

    with pytest.raises(RequestRefused, match="'a' did not fail"):
        svc.apply_override(project, condition_id="a", alpha=0.3, gamma=2.0, source="another")

    assert project.path.read_bytes() == before


def test_calibration_blocked_with_no_failed_condition_offers_no_condition(tmp_path) -> None:
    project = _store(tmp_path, alpha=[0.1] * 4, gamma=[1.2] * 4)
    compute_corrected_fret(project.path)
    cs.send_event(project, cs.CorrectionEvent.INSUFFICIENT_EVIDENCE, ME)
    assert svc.correction_failure(project.path).conditions == ()

    why = svc.override_refusal(
        project.path, condition_id=_condition(project.path), alpha=0.1, gamma=1.2, source=SOURCE
    )

    assert why.startswith("no condition failed")


def _kept_by_choice(tmp_path, *, alpha_a: float, gamma_a: float):
    """cond-a (movie 1) kept in apparent E by choice; cond-b (movie m2) failed after a scoped pass.

    The path #1769 names: an apparent-E-by-choice pass, then a pass scoped to an appended
    acquisition, then the recovery for the condition that failed.
    """
    project = _store(
        tmp_path,
        alpha=[alpha_a, alpha_a, NAN, NAN],
        gamma=[gamma_a, gamma_a, NAN, NAN],
        conditions=["cond-a", "cond-a", "cond-b", "cond-b"],
    )
    with h5py.File(project.path, "r+") as f:
        table = f["molecules"]["table"][:]
        table["movie_id"][2:] = "m2"
        f["molecules"]["table"][:] = table
    compute_corrected_fret(project.path, apparent_e_only=True)
    compute_corrected_fret(project.path, movie_id="m2")
    assert svc.correction_failure(project.path).conditions == ("cond-b",)
    return project


@pytest.mark.parametrize(
    ("alpha_a", "gamma_a"),
    [(0.1, 1.2), (NAN, NAN)],
    ids=["usable-factors", "no-factors"],
)
def test_the_recovery_keeps_apparent_e_by_choice_on_another_condition(
    tmp_path, alpha_a, gamma_a
) -> None:
    # Decision 1 of #1769: before it, cond-a became corrected with usable factors, or
    # "corrections unavailable" without them, which the banner then counted as a failure.
    project = _kept_by_choice(tmp_path, alpha_a=alpha_a, gamma_a=gamma_a)
    assert "cond-a" not in svc.correction_failure(project.path).conditions
    with pytest.raises(RequestRefused, match="did not fail"):
        svc.apply_override(project, condition_id="cond-a", alpha=0.1, gamma=1.2, source=SOURCE)

    result = svc.apply_override(
        project, condition_id="cond-b", alpha=0.09, gamma=1.4, source=SOURCE
    )

    assert _methods(project.path) == [METHOD_APPARENT_TOGGLE] * 2 + [METHOD_MANUAL] * 2
    # The choice blocks nothing: the project leaves the block with the manual proposal.
    assert result.summary.failed_conditions == ()
    assert result.state == "GAMMA_REVIEW"
    assert _events(project.path)[-1] == ("CALIBRATION_BLOCKED", "sourced override", "GAMMA_REVIEW")
    assert svc.correction_failure(project.path) is None


def test_a_failed_condition_still_blocks_beside_one_kept_by_choice(tmp_path) -> None:
    project = _store(
        tmp_path,
        alpha=[0.1, 0.1, NAN, NAN, NAN, NAN],
        gamma=[1.2, 1.2, NAN, NAN, NAN, NAN],
        conditions=["cond-a", "cond-a", "cond-b", "cond-b", "cond-c", "cond-c"],
    )
    with h5py.File(project.path, "r+") as f:
        table = f["molecules"]["table"][:]
        table["movie_id"][2:] = "m2"
        f["molecules"]["table"][:] = table
    compute_corrected_fret(project.path, apparent_e_only=True)
    compute_corrected_fret(project.path, movie_id="m2")
    assert svc.correction_failure(project.path).conditions == ("cond-b", "cond-c")

    result = svc.apply_override(
        project, condition_id="cond-b", alpha=0.09, gamma=1.4, source=SOURCE
    )

    assert result.summary.failed_conditions == ("cond-c",)
    assert result.state == "CALIBRATION_BLOCKED"
    note = cs.read_correction_transitions(project.path)[-1].detail["note"]
    assert "'cond-c'" in note and "'cond-a'" not in note
    assert _methods(project.path)[:2] == [METHOD_APPARENT_TOGGLE] * 2
    assert svc.correction_failure(project.path).conditions == ("cond-c",)


# --- the donor-only marker -----------------------------------------------------------------


@pytest.mark.parametrize(
    ("name", "dye"),
    [
        ("DeepLASI_DATA_Cy3_only_WCBN_2ndreplicate_15pM_001.tif", "Cy3"),
        ("sample_cy3only_001.tif", "Cy3"),
        ("Bla_UCKOPSB_T-box_35pM_tRNA_600nM_010.tif", ""),
        # An acceptor-only sample is no donor-only one: α cannot be measured on it.
        ("DeepLASI_DATA_Cy5_only_WCBN_001.tif", ""),
        ("sample_cy5only_001.tif", ""),
    ],
)
def test_the_donor_only_marker_is_read_from_the_file_name(name, dye) -> None:
    assert svc.donor_only_dye(name) == dye
