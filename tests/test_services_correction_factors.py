# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""The Qt-free command that sets and confirms a bleedthrough factor with its source (#926).

``tether correct`` (#656) calls
``tether.services.correction_factors.set_bleedthrough_factor``, and the bleedthrough page
(#930) its held form ``set_bleedthrough_factor_held``. These tests lock what they refuse
before they write, what they write, what they report, and that neither drops a lock that the
same process holds (#1770).
"""

from __future__ import annotations

import json
import threading
from pathlib import Path

import pytest

pytest.importorskip("numpy")
pytest.importorskip("h5py")

from test_leakage_factors import _store  # noqa: E402, PLC2701
from tether.project import approvals  # noqa: E402
from tether.project import correction_states as cs  # noqa: E402
from tether.project import leakage_factors as lf  # noqa: E402
from tether.project.core import Project  # noqa: E402
from tether.project.lock import LockIdentity, read_lock  # noqa: E402
from tether.services import registry  # noqa: E402
from tether.services.base import CommandFailed, RequestRefused  # noqa: E402
from tether.services.correction_factors import (  # noqa: E402
    set_bleedthrough_factor,
    set_bleedthrough_factor_held,
)

A, B = "cond-a", "cond-b"


@pytest.fixture
def path(tmp_path: Path) -> Path:
    out = tmp_path / "p.tether"
    _store(out, [A, B])
    return out


@pytest.fixture
def report(tmp_path: Path) -> Path:
    out = tmp_path / "bleedthrough.json"
    out.write_text(json.dumps({"alpha": 0.08}), encoding="utf-8")
    return out


def _run(path: Path, report: Path | None, cond: str = A, **kw: object):
    values = {
        "alpha": 0.08,
        "source": "donor-only-sample",
        "reference": "donly.tether",
        "report": report,
        "by": "Ana",
    }
    return set_bleedthrough_factor(path, cond, **{**values, **kw})


def test_it_sets_and_confirms_the_factor_and_reports_the_state(path: Path, report: Path) -> None:
    project = Project.open(path)
    project.acquire_lock()
    cs.send_event(project, cs.CorrectionEvent.FINISH_INITIAL_CURATION, cs.Actor.person("Ana"))
    project.release_lock()

    first = _run(path, report)
    assert first.project == path
    assert first.factor.confirmed and first.factor.confirmed_by == cs.Actor.person("Ana")
    assert first.factor.reference == "donly.tether"
    assert (first.state, first.missing) == ("BLEEDTHROUGH_REQUIRED", (B,))

    second = _run(path, report, B, alpha=0.06, source="literature", reference="Lee 2005")
    assert (second.state, second.missing) == ("GAMMA_REVIEW", ())
    assert [a.subject for a in approvals.read_approvals(path)] == [A, B]
    assert read_lock(path) is None  # the lock is released


def test_it_can_store_a_version_without_confirming_it(path: Path) -> None:
    result = _run(path, None, confirm=False, source="", reference="")
    assert not result.factor.confirmed
    assert result.missing == (A, B)
    assert approvals.read_approvals(path) == []


@pytest.mark.parametrize(
    ("change", "match"),
    [
        ({"source": ""}, "no source"),
        ({"reference": " "}, "no reference text"),
        ({"alpha": 0.31}, "outside the valid range"),
        ({"alpha": -0.01}, "outside the valid range"),
        ({"alpha": float("nan")}, "finite number"),
        ({"alpha": "high"}, "is a number"),
        ({"source": "guess"}, "unknown source"),
        ({"report": None}, "needs its report"),
        ({"by": " "}, "name of the person"),
    ],
)
def test_it_refuses_before_it_opens_the_project(
    path: Path, report: Path, change: dict[str, object], match: str
) -> None:
    before = path.read_bytes()
    change = dict(change)  # the parameter is shared, so pop from a copy
    given = change.pop("report", report)
    with pytest.raises(RequestRefused, match=match):
        _run(path, given, **change)  # type: ignore[arg-type]
    assert path.read_bytes() == before
    assert read_lock(path) is None


def test_an_unreadable_report_is_refused(path: Path, tmp_path: Path) -> None:
    bad = tmp_path / "broken.json"
    bad.write_text("{not json", encoding="utf-8")
    with pytest.raises(RequestRefused, match="needs its report"):
        _run(path, bad)
    assert lf.read_leakage_factors(path) == []


def test_a_project_that_cannot_be_opened_is_refused(tmp_path: Path, report: Path) -> None:
    with pytest.raises(RequestRefused, match="cannot open"):
        _run(tmp_path / "missing.tether", report)


def test_a_project_held_by_another_writer_fails(path: Path, report: Path) -> None:
    other = Project(path, identity=LockIdentity("other-host", "someone", 4242))
    other.acquire_lock()
    try:
        with pytest.raises(CommandFailed, match="cannot take the lock"):
            _run(path, report)
    finally:
        other.release_lock()
    assert lf.read_leakage_factors(path) == []


def test_a_condition_no_molecule_has_fails_and_releases_the_lock(path: Path, report: Path) -> None:
    with pytest.raises(CommandFailed, match="no molecule of the project has the condition"):
        _run(path, report, "cond-zzz")
    assert read_lock(path) is None


def test_a_state_that_does_not_take_the_change_fails(path: Path, report: Path) -> None:
    _run(path, report, A)
    _run(path, report, B)
    project = Project.open(path)
    project.acquire_lock()
    me = cs.Actor.person("Ana")
    cs.send_event(project, cs.CorrectionEvent.FINISH_INITIAL_CURATION, me)
    # The same confirmation again writes nothing and sends the confirmation event.
    lf.set_leakage_factor(
        project,
        A,
        alpha=0.08,
        source="donor-only-sample",
        reference="donly.tether",
        actor=me,
        confirm=True,
        report=report,
    )
    assert cs.read_correction_state(path).state is cs.CorrectionState.GAMMA_REVIEW
    cs.send_event(project, cs.CorrectionEvent.APPROVE, me, gamma=1.0, factor_version="fv1")
    project.release_lock()
    with pytest.raises(CommandFailed, match="frozen in CALIBRATION_APPROVED"):
        _run(path, report, alpha=0.1)
    assert read_lock(path) is None


# --- a caller that holds the lock (#1770) ---------------------------------------------------


_VALUES = {
    "alpha": 0.08,
    "source": "donor-only-sample",
    "reference": "donly.tether",
    "by": "Ana",
}


@pytest.fixture
def holder(path: Path):
    """A handle that holds the project's lock, as the application's open project does."""
    project = Project.open(path)
    project.acquire_lock()
    yield project
    project.release_lock()


def test_the_held_form_keeps_the_callers_lock(holder: Project, report: Path) -> None:
    nonce = holder.lock_owner().nonce  # type: ignore[union-attr]
    first = set_bleedthrough_factor_held(holder, A, report=report, **_VALUES)
    assert first.factor.confirmed and first.missing == (B,)
    assert read_lock(holder.path).nonce == nonce  # type: ignore[union-attr]
    holder.refresh_lock()  # the caller's next retained-lock write still works
    second = set_bleedthrough_factor_held(holder, B, report=report, **{**_VALUES, "alpha": 0.06})
    assert second.missing == ()
    assert read_lock(holder.path).nonce == nonce  # type: ignore[union-attr]
    assert [a.subject for a in approvals.read_approvals(holder.path)] == [A, B]


def test_the_held_form_keeps_the_lock_when_the_store_refuses(holder: Project, report: Path) -> None:
    nonce = holder.lock_owner().nonce  # type: ignore[union-attr]
    with pytest.raises(CommandFailed, match="no molecule of the project has the condition"):
        set_bleedthrough_factor_held(holder, "cond-zzz", report=report, **_VALUES)
    assert read_lock(holder.path).nonce == nonce  # type: ignore[union-attr]
    holder.refresh_lock()


def test_the_held_form_refuses_a_request_before_it_writes(holder: Project, report: Path) -> None:
    before = holder.path.read_bytes()
    with pytest.raises(RequestRefused, match="outside the valid range"):
        set_bleedthrough_factor_held(holder, A, report=report, **{**_VALUES, "alpha": 0.31})
    with pytest.raises(RequestRefused, match="needs its report"):
        set_bleedthrough_factor_held(holder, A, report=None, **_VALUES)
    assert holder.path.read_bytes() == before
    holder.refresh_lock()


def test_the_held_form_needs_a_handle_that_holds_the_lock(path: Path, report: Path) -> None:
    unlocked = Project.open(path)
    with pytest.raises(CommandFailed):
        set_bleedthrough_factor_held(unlocked, A, report=report, **_VALUES)
    assert read_lock(path) is None
    assert lf.read_leakage_factors(path) == []


def test_the_held_form_refuses_a_lock_taken_over(holder: Project, report: Path) -> None:
    thief = Project(holder.path, identity=LockIdentity("other-host", "someone", 4242))
    thief.steal_lock()
    try:
        with pytest.raises(CommandFailed):
            set_bleedthrough_factor_held(holder, A, report=report, **_VALUES)
    finally:
        thief.release_lock()
    assert lf.read_leakage_factors(holder.path) == []


def test_the_path_form_refuses_a_lock_that_this_process_holds(
    holder: Project, report: Path
) -> None:
    # Taking the lock again would write a new nonce over the holder's, and releasing it would
    # remove the sidecar: the holder's next write would fail with LockedError.
    nonce = holder.lock_owner().nonce  # type: ignore[union-attr]
    with pytest.raises(CommandFailed, match="carries this process's identity"):
        _run(holder.path, report)
    assert read_lock(holder.path).nonce == nonce  # type: ignore[union-attr]
    holder.refresh_lock()
    assert lf.read_leakage_factors(holder.path) == []


def test_the_path_form_refuses_a_holder_that_claims_just_before_it(
    path: Path, report: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # The refusal is the claim itself, not a read before it: a handle of this process that
    # takes the lock just before the service's claim keeps it.
    from tether.project import lock

    real = lock.acquire
    holder = Project.open(path)

    def acquire(*args: object, **kwargs: object) -> object:
        if kwargs.get("allow_existing_owner") is False and holder.lock_owner() is None:
            holder.acquire_lock()
        return real(*args, **kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr(lock, "acquire", acquire)
    with pytest.raises(CommandFailed, match="carries this process's identity"):
        _run(path, report)
    holder.refresh_lock()
    holder.release_lock()
    assert lf.read_leakage_factors(path) == []


def test_a_lock_that_times_out_fails_as_a_command(
    path: Path, report: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # The lock's lifecycle guard gives up with TimeoutError, an OSError and not a LockError
    # (#1787): the command still fails as one, and writes nothing.
    from tether.project import lock

    def acquire(*args: object, **kwargs: object) -> object:
        raise TimeoutError("timed out acquiring lock lifecycle guard")

    monkeypatch.setattr(lock, "acquire", acquire)
    with pytest.raises(CommandFailed, match="cannot take the lock.*timed out"):
        _run(path, report)
    assert read_lock(path) is None
    assert lf.read_leakage_factors(path) == []


def _free_for_another_thread(path: Path) -> bool:
    """Whether a thread other than this one can take the transition lock of ``path`` now."""
    transition = cs._transition_lock(path)
    got: list[bool] = []

    def probe() -> None:
        got.append(transition.acquire(blocking=False))
        if got[-1]:
            transition.release()

    worker = threading.Thread(target=probe)
    worker.start()
    worker.join(5)
    assert not worker.is_alive() and len(got) == 1, "the probe did not finish"
    return got[0]


def test_the_outcome_is_read_under_the_transition_lock_of_the_write(
    holder: Project, report: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Two threads that share one held handle must not get a state and a list of missing
    # factors that the project never held together (#1787), so the write and both reads run
    # under one hold of the transition lock.
    held: list[tuple[str, bool]] = []
    written: list[bool] = []
    real_set, real_state = lf.set_leakage_factor, cs.read_correction_state
    real_missing = lf.missing_leakage_factors

    def set_factor(*args: object, **kwargs: object) -> object:
        out = real_set(*args, **kwargs)
        written.append(True)  # the reads the write itself makes are not counted
        return out

    def state(path: Path, *args: object, **kwargs: object) -> object:
        if written:
            held.append(("state", not _free_for_another_thread(path)))
        return real_state(path, *args, **kwargs)

    def missing(path: Path, *args: object, **kwargs: object) -> object:
        if written:
            held.append(("missing", not _free_for_another_thread(path)))
        return real_missing(path, *args, **kwargs)

    monkeypatch.setattr(lf, "set_leakage_factor", set_factor)
    monkeypatch.setattr(cs, "read_correction_state", state)
    monkeypatch.setattr(lf, "missing_leakage_factors", missing)
    result = set_bleedthrough_factor_held(holder, A, report=report, **_VALUES)
    assert result.missing == (B,)
    assert held == [("state", True), ("missing", True)]


def test_the_path_form_refuses_a_lock_this_process_left_behind(path: Path, report: Path) -> None:
    # A handle dropped without its release leaves a sidecar with this process's identity.
    # The path form cannot tell it from a live holder, so it refuses and says how to go on.
    Project.open(path).acquire_lock()
    with pytest.raises(CommandFailed, match="left it behind"):
        _run(path, report)
    assert lf.read_leakage_factors(path) == []
    recovered = Project.open(path)
    recovered.acquire_lock()  # the same identity takes it over
    recovered.release_lock()
    assert _run(path, report).factor.confirmed
    assert read_lock(path) is None


def test_the_two_forms_store_the_same_record(tmp_path: Path, report: Path) -> None:
    paths = []
    for name in ("by-path.tether", "held.tether"):
        out = tmp_path / name
        _store(out, [A, B])
        paths.append(out)
    by_path = _run(paths[0], report)
    project = Project.open(paths[1])
    project.acquire_lock()
    try:
        held = set_bleedthrough_factor_held(project, A, report=report, **_VALUES)
    finally:
        project.release_lock()
    keep = ("condition_id", "version", "alpha", "source", "reference", "set_by", "confirmed_by")
    assert [getattr(by_path.factor, k) for k in keep] == [getattr(held.factor, k) for k in keep]
    assert (by_path.state, by_path.missing) == (held.state, held.missing)


def test_tether_correct_bleedthrough_is_its_registered_command() -> None:
    # #656: the route of the factor is ``tether correct bleedthrough`` (ADR-0100).
    entry = registry.command("correct bleedthrough")
    assert entry.run.__module__ == "tether.services.correction_commands"
    assert "tether.services.correction_factors" not in {e.run.__module__ for e in registry.COMMANDS}
