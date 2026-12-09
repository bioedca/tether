# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""A return leg accepted after the review is finished returns it to review (#1820).

Locks the return-leg half of #1820 in the headless core: in ANALYSIS_READY, an accepted
window or class edit that changes a row of ``/molecules`` first appends G03's *edit analysis
windows or curation* transition, back to CORRECTED_REVIEW, with the person running the return
leg as its actor; one that changes nothing appends nothing; in any other state no transition is
written. The transition lock is taken before ``WINDOW_WRITE_GUARD``. The curation-merge half is
in ``tests/test_project_merge.py``. Headless; no frozen oracle or tolerance is touched.
"""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

import pytest

pytest.importorskip("numpy")
pytest.importorskip("scipy")
pytest.importorskip("h5py")

import h5py  # noqa: E402
import numpy as np  # noqa: E402

from _synth import step_traces as _step_trace  # noqa: E402
from test_handoff import (  # noqa: E402, PLC2701
    _build_store,
    _returning_smd,
    _seed_categories,
    _set_category,
)
from tether.imaging.extract import read_molecules  # noqa: E402
from tether.io.schema import TABLE  # noqa: E402
from tether.project import correction_states as cs  # noqa: E402
from tether.project import features, labels  # noqa: E402
from tether.project.handoff import apply_reconcile  # noqa: E402

S = cs.CorrectionState
E = cs.CorrectionEvent

#: The edge stored to put the project in each state, as a finished pass would leave it.
_EDGE_INTO = {
    S.ANALYSIS_READY: (S.CORRECTED_REVIEW, E.FINISH_REVIEW),
    S.CORRECTED_REVIEW: (S.CALIBRATION_APPROVED, E.APPLY_CORRECTION),
}


def _put_in(path: Path, state: cs.CorrectionState) -> None:
    """Store one transition into ``state``: the start of these tests, not what they test."""
    source, event = _EDGE_INTO[state]
    row = {
        "scope": cs.PROJECT_SCOPE,
        "from_state": source.value,
        "event": event.value,
        "to_state": state.value,
        "by": "person",
        "actor": "reviewer",
        "detail": "{}",
        "timestamp": datetime.now(UTC).isoformat(timespec="microseconds"),
        "app_version": "test",
    }
    with h5py.File(path, "r+") as f:
        cs._append_open(f, row)


def _window_leg(tmp_path: Path, donor: np.ndarray, acceptor: np.ndarray) -> Path:
    """A returning SMD that trims molecule 1's window to ``(0, 25)``."""
    n = donor.shape[0]
    pre = np.zeros(n, dtype="int64")
    post = np.full(n, donor.shape[1], dtype="int64")
    post[1] = 25
    return _returning_smd(tmp_path / "ret.hdf5", donor, acceptor, pre=pre, post=post)


def _traces() -> tuple[np.ndarray, np.ndarray]:
    donor = _step_trace(3, 40)
    return donor, donor * 0.5


def _text(value: object) -> str:
    return value.decode() if isinstance(value, bytes) else str(value)


@pytest.fixture
def ana(monkeypatch: pytest.MonkeyPatch) -> cs.Actor:
    """The person running the return leg, as the default labeler names them."""
    monkeypatch.setattr(labels, "default_labeler", lambda: "ana")
    return cs.Actor.person("ana")


def test_an_accepted_window_edit_in_analysis_ready_returns_to_review(
    tmp_path: Path, ana: cs.Actor
) -> None:
    donor, acceptor = _traces()
    proj, _keys = _build_store(tmp_path / "p.tether", donor, acceptor)
    _put_in(proj.path, S.ANALYSIS_READY)
    n = len(cs.read_correction_transitions(proj.path))

    applied = apply_reconcile(proj, _window_leg(tmp_path, donor, acceptor), accept_windows=True)

    assert applied.windows_applied
    np.testing.assert_array_equal(read_molecules(proj.path)["analysis_window"][1], [0, 25])
    rows = cs.read_correction_transitions(proj.path)
    assert len(rows) == n + 1
    last = rows[-1]
    assert (last.from_state, last.event, last.to_state) == (
        S.ANALYSIS_READY,
        E.EDIT_WINDOWS_OR_CURATION,
        S.CORRECTED_REVIEW,
    )
    assert last.actor == ana
    assert "analysis window of 1" in str(last.detail["note"])
    assert cs.read_correction_state(proj.path).state is S.CORRECTED_REVIEW


def test_an_accepted_class_edit_in_analysis_ready_returns_to_review(
    tmp_path: Path, ana: cs.Actor
) -> None:
    donor, acceptor = _traces()
    proj, _keys = _build_store(tmp_path / "p.tether", donor, acceptor)
    _seed_categories(proj.path, ["good"])
    _set_category(proj.path, row=0, value="good")
    _put_in(proj.path, S.ANALYSIS_READY)
    ret = _returning_smd(tmp_path / "ret.hdf5", donor, acceptor, classes=np.zeros(3, "int64"))

    applied = apply_reconcile(proj, ret, accept_classes=True)

    assert len(applied.classes_applied) == 1
    assert _text(read_molecules(proj.path)["category"][0]) == ""
    last = cs.read_correction_transitions(proj.path)[-1]
    assert last.event is E.EDIT_WINDOWS_OR_CURATION
    assert last.actor == ana
    assert "category of 1" in str(last.detail["note"])
    assert cs.read_correction_state(proj.path).state is S.CORRECTED_REVIEW


def test_a_return_leg_that_changes_nothing_leaves_the_review_finished(tmp_path: Path) -> None:
    donor, acceptor = _traces()
    proj, _keys = _build_store(tmp_path / "p.tether", donor, acceptor)
    ret = _window_leg(tmp_path, donor, acceptor)
    # Shown, then accepted once before the review is finished: the window already reads (0, 25).
    assert apply_reconcile(proj, ret, accept_windows=True).windows_applied
    _put_in(proj.path, S.ANALYSIS_READY)
    n = len(cs.read_correction_transitions(proj.path))

    apply_reconcile(proj, ret, accept_windows=False)  # nothing accepted
    assert len(cs.read_correction_transitions(proj.path)) == n
    # An accepted change whose row already holds the returned window changes no row.
    apply_reconcile(proj, ret, accept_windows=True)
    assert len(cs.read_correction_transitions(proj.path)) == n
    assert cs.read_correction_state(proj.path).state is S.ANALYSIS_READY


@pytest.mark.parametrize("state", [None, S.CORRECTED_REVIEW])
def test_a_return_leg_outside_analysis_ready_appends_no_transition(
    tmp_path: Path, state: cs.CorrectionState | None
) -> None:
    donor, acceptor = _traces()
    proj, _keys = _build_store(tmp_path / "p.tether", donor, acceptor)
    if state is not None:
        _put_in(proj.path, state)
    n = len(cs.read_correction_transitions(proj.path))

    applied = apply_reconcile(proj, _window_leg(tmp_path, donor, acceptor), accept_windows=True)

    assert applied.windows_applied
    assert len(cs.read_correction_transitions(proj.path)) == n


def test_the_transition_is_stored_under_both_locks_before_any_row_changes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    donor, acceptor = _traces()
    proj, _keys = _build_store(tmp_path / "p.tether", donor, acceptor)
    _put_in(proj.path, S.ANALYSIS_READY)
    taken: list[str] = []
    held: set[str] = set()

    class _Recording:
        def __init__(self, name: str, lock: object) -> None:
            self.name, self.lock = name, lock

        def __enter__(self) -> None:
            self.lock.__enter__()
            taken.append(self.name)
            held.add(self.name)

        def __exit__(self, *exc: object) -> None:
            held.discard(self.name)
            self.lock.__exit__(*exc)

    real_lock = cs._transition_lock
    monkeypatch.setattr(cs, "_transition_lock", lambda p: _Recording("transition", real_lock(p)))
    monkeypatch.setattr(
        features, "WINDOW_WRITE_GUARD", _Recording("window", features.WINDOW_WRITE_GUARD)
    )
    seen: dict[str, object] = {}
    real_edited = cs.curation_edited_in

    def _edited(f: h5py.File, **kwargs: object) -> object:
        seen["held"] = set(held)
        seen["window"] = tuple(f["molecules"][TABLE]["analysis_window"][1])
        return real_edited(f, **kwargs)

    monkeypatch.setattr(cs, "curation_edited_in", _edited)

    apply_reconcile(proj, _window_leg(tmp_path, donor, acceptor), accept_windows=True)

    assert taken[:2] == ["transition", "window"]
    assert seen["held"] == {"transition", "window"}
    assert seen["window"] == (0, 40)  # the row was unchanged when the transition was stored
    np.testing.assert_array_equal(read_molecules(proj.path)["analysis_window"][1], [0, 25])


def test_a_failed_transition_writes_no_row(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    donor, acceptor = _traces()
    proj, _keys = _build_store(tmp_path / "p.tether", donor, acceptor)
    _put_in(proj.path, S.ANALYSIS_READY)

    def _fail(f: object, **kwargs: object) -> None:
        raise OSError("disk full")

    monkeypatch.setattr(cs, "curation_edited_in", _fail)
    with pytest.raises(OSError, match="disk full"):
        apply_reconcile(proj, _window_leg(tmp_path, donor, acceptor), accept_windows=True)
    np.testing.assert_array_equal(read_molecules(proj.path)["analysis_window"][1], [0, 40])
    assert cs.read_correction_state(proj.path).state is S.ANALYSIS_READY
