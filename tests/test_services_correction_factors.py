# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""The Qt-free command that sets and confirms a bleedthrough factor with its source (#926).

``tether correct`` (#656) and the bleedthrough page (#930) call
``tether.services.correction_factors.set_bleedthrough_factor``. These tests lock what it
refuses before it opens the project, what it writes, and what it reports.
"""

from __future__ import annotations

import json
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
from tether.services.correction_factors import set_bleedthrough_factor  # noqa: E402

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


def test_it_is_not_a_registered_command_until_tether_correct_routes_it() -> None:
    # #656 adds the option of ``tether correct``; a registered command needs a route (ADR-0100).
    modules = {entry.run.__module__ for entry in registry.COMMANDS}
    assert "tether.services.correction_factors" not in modules
