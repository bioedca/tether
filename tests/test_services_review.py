# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""The ``finish-review`` service command (#931, ADR-0100).

Locks the command-line route of finish review: a registered service command whose request has
one text form, which records a person or a recipe policy (ADR-0102 §4) and refuses before any
write when the review cannot be finished. Headless.
"""

from __future__ import annotations

from pathlib import Path

import pytest

pytest.importorskip("numpy")
pytest.importorskip("h5py")

from test_correction_versions import ME  # noqa: E402, PLC2701
from test_review_snapshots import corrected_review_project  # noqa: E402, PLC2701
from tether.project import correction_states as cs  # noqa: E402
from tether.project import review_snapshots as rs  # noqa: E402
from tether.services import (  # noqa: E402
    FinishReviewRequest,
    FinishReviewResult,
    RequestRefused,
    request_from_text,
    request_to_text,
    run,
)
from tether.services import review as service  # noqa: E402
from tether.services.registry import command  # noqa: E402


def _unlocked(tmp_path: Path) -> Path:
    project = corrected_review_project(tmp_path)
    project.release_lock()
    return project.path


def test_finish_review_is_a_registered_command_with_one_text_form() -> None:
    entry = command("finish-review")
    assert entry.request_type is FinishReviewRequest
    assert entry.result_type is FinishReviewResult
    assert entry.approval_steps == ()
    request = FinishReviewRequest(project="p.tether", by="A. Curator")
    assert request_from_text(request_to_text(request)) == request


def test_the_command_finishes_the_review_by_a_person(tmp_path: Path) -> None:
    path = _unlocked(tmp_path)
    result = run(FinishReviewRequest(project=str(path), by="A. Curator"))
    assert result.project == path
    assert result.snapshot.finished_by == cs.Actor.person("A. Curator")
    assert cs.read_correction_state(path).state is cs.CorrectionState.ANALYSIS_READY
    assert rs.review_snapshot_in_force(path) == result.snapshot


def test_the_command_records_a_recipe_policy(tmp_path: Path) -> None:
    path = _unlocked(tmp_path)
    policy = "finish the review when every dependency is current"
    result = run(FinishReviewRequest(project=str(path), policy=policy))
    assert result.snapshot.finished_by == cs.Actor.policy(policy)


def test_a_person_and_a_policy_together_are_refused(tmp_path: Path) -> None:
    path = _unlocked(tmp_path)
    with pytest.raises(RequestRefused, match="not both"):
        run(FinishReviewRequest(project=str(path), by="A", policy="rule"))
    assert rs.read_review_snapshots(path) == []


def test_a_review_that_cannot_be_finished_is_refused_before_any_write(tmp_path: Path) -> None:
    path = _unlocked(tmp_path)
    run(FinishReviewRequest(project=str(path)))
    # ANALYSIS_READY now: a second finish is refused with the state named, nothing written.
    with pytest.raises(RequestRefused, match="ANALYSIS_READY"):
        run(FinishReviewRequest(project=str(path)))
    assert len(rs.read_review_snapshots(path)) == 1


def test_the_application_call_keeps_the_callers_lock(tmp_path: Path) -> None:
    project = corrected_review_project(tmp_path)
    try:
        calls: list[str] = []
        snapshot = service.finish_corrected_review(
            project, by="tester", write_guard=lambda: calls.append("guard")
        )
        assert snapshot.finished_by == cs.Actor.person("tester")
        assert calls
        assert project._held_lock is not None
        assert service.finish_review_refusal(project.path) is not None
    finally:
        project.release_lock()


def test_the_refusal_is_the_one_of_the_core(tmp_path: Path) -> None:
    project = corrected_review_project(tmp_path)
    try:
        assert service.finish_review_refusal(project.path) is None
        rs.finish_review(project, ME)
        assert service.finish_review_refusal(project.path) == rs.finish_review_refusal(project.path)
    finally:
        project.release_lock()


def test_a_recipe_step_finishes_the_review_with_its_policy(tmp_path: Path) -> None:
    import json

    from tether.services import recipe as rc

    path = _unlocked(tmp_path)
    policy = "finish the review when every dependency is current"
    recipe = tmp_path / "recipe.json"
    step = {
        "command": "finish-review",
        "version": 1,
        "fields": {"project": path.name, "by": None, "policy": policy},
    }
    recipe.write_text(
        json.dumps({"format": rc.RECIPE_FORMAT, "version": rc.RECIPE_VERSION, "steps": [step]}),
        encoding="utf-8",
    )
    result = rc.run_recipe(rc.read_recipe(recipe))
    assert not result.failed, result
    snapshot = rs.review_snapshot_in_force(path)
    assert snapshot is not None and snapshot.finished_by == cs.Actor.policy(policy)


def test_a_blank_person_is_refused(tmp_path: Path) -> None:
    path = _unlocked(tmp_path)
    with pytest.raises(RequestRefused, match="who finished it"):
        run(FinishReviewRequest(project=str(path), by="  "))
    assert rs.read_review_snapshots(path) == []


def test_a_project_another_writer_holds_fails_with_nothing_written(tmp_path: Path) -> None:
    from tether.project.core import Project
    from tether.project.lock import LockIdentity
    from tether.services import CommandFailed

    path = _unlocked(tmp_path)
    other = Project(path, identity=LockIdentity("other-host", "someone", 4242))
    other.acquire_lock()
    try:
        with pytest.raises(CommandFailed, match="cannot take the lock"):
            run(FinishReviewRequest(project=str(path)))
    finally:
        other.release_lock()
    assert rs.read_review_snapshots(path) == []


def test_the_application_call_refuses_and_fails_before_any_write(tmp_path: Path) -> None:
    from tether.services import CommandFailed

    project = corrected_review_project(tmp_path)
    try:
        project.release_lock()
        with pytest.raises(CommandFailed):  # the lock is not this writer's
            service.finish_corrected_review(project)
        project.acquire_lock()
        service.finish_corrected_review(project)
        with pytest.raises(RequestRefused, match="ANALYSIS_READY"):
            service.finish_corrected_review(project)
        assert len(rs.read_review_snapshots(project.path)) == 1
    finally:
        project.release_lock()
