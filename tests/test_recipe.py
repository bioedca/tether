# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""Recipe files, ``tether run`` and ``tether approve`` (#899, ADR-0100 §6, ADR-0102)."""

from __future__ import annotations

import dataclasses
import functools
import hashlib
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import typing
from pathlib import Path
from types import SimpleNamespace
from typing import ClassVar

import h5py
import numpy as np
import pytest

from tether.cli import EXIT_APPROVAL_NEEDED, main
from tether.project import approvals, jobs
from tether.project.core import Project
from tether.project.jobs import JobState, read_jobs
from tether.project.lock import user_lock_dir
from tether.services import ExtractRequest, IdealizeRequest, ReextractRequest, registry
from tether.services import recipe as rc
from tether.services.base import Request, RequestError, request_from_mapping
from tether.services.batch import BatchResult
from tether.services.corrections import correction_failure
from tether.services.idealize import IdealizeResult, ModelRefit

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_cli_correct import NAN, _factors  # noqa: E402, PLC2701 - a project with factors
from test_extract_cli import _make_movie  # noqa: E402, PLC2701 - the synthetic movie
from test_map_file import _write_beads  # noqa: E402, PLC2701 - the synthetic bead image
from test_project_guarded_publish import (  # noqa: E402
    _NOT_ABANDONED,  # noqa: PLC2701
    _killed_publish,  # noqa: PLC2701
    _lock_bytes,  # noqa: PLC2701
    _not_an_abandoned_reservation,  # noqa: PLC2701
)


def _recipe(*steps: dict) -> str:
    return json.dumps({"format": "tether-recipe", "version": 1, "steps": list(steps)})


def _step(command: str = "extract", **fields: object) -> dict:
    if command == "extract" and not fields:
        fields = {"movie": "m.tif", "output": "m.tether"}
    return {"command": command, "version": 1, "fields": fields}


def _write(folder: Path, text: str, name: str = "recipe.json") -> Path:
    path = folder / name
    path.write_text(text, encoding="utf-8")
    return path


# --- the file ---------------------------------------------------------------------------------


def test_a_relative_path_is_read_from_the_recipe_folder(tmp_path) -> None:
    path = _write(tmp_path, _recipe(_step(), _step("idealize", project="m.tether")))
    recipe = rc.read_recipe(path)
    extract, idealize = (s.request for s in recipe.steps)
    assert extract == ExtractRequest(
        movie=str(tmp_path / "m.tif"), output=str(tmp_path / "m.tether")
    )
    assert idealize == IdealizeRequest(project=str(tmp_path / "m.tether"))
    assert [s.number for s in recipe.steps] == [1, 2]
    assert recipe.sha256 == hashlib.sha256(path.read_bytes()).hexdigest()


def test_a_written_recipe_holds_paths_relative_to_its_folder_and_reads_back(tmp_path) -> None:
    requests = [
        ExtractRequest(movie=str(tmp_path / "in" / "m.tif"), output=str(tmp_path / "m.tether"))
    ]
    path = rc.write_recipe(tmp_path / "saved.json", requests)
    fields = json.loads(path.read_text(encoding="utf-8"))["steps"][0]["fields"]
    assert fields["movie"] == "in/m.tif" and fields["output"] == "m.tether"
    assert [s.request for s in rc.read_recipe(path).steps] == requests


# --- a recipe from a newer Tether (#1619) -----------------------------------------------------

#: The request fields that #1611 added; a Tether from before it has none of them.
_ADDED_BY_1611 = {"extract": ("acceptor_movie", "adapter"), "reextract": ("acceptor_movie",)}


def _as_an_older_tether_reads(cls: type[Request], *added: str) -> type[Request]:
    """The request class ``cls`` as a Tether from before the fields ``added`` defines it."""
    hints = typing.get_type_hints(cls)
    kept = [
        (
            f.name,
            hints[f.name],
            dataclasses.field(default=f.default, default_factory=f.default_factory),
        )
        for f in dataclasses.fields(cls)
        if f.name not in added
    ]
    assert len(kept) == len(dataclasses.fields(cls)) - len(added)
    return dataclasses.make_dataclass(
        cls.__name__, kept, bases=(Request,), frozen=True, kw_only=True,
        namespace={"COMMAND": cls.COMMAND, "VERSION": cls.VERSION},
    )  # fmt: skip


def test_a_recipe_from_a_newer_tether_is_refused_before_anything_runs(tmp_path, capsys) -> None:
    # A field that this Tether does not know is refused, never ignored, also at its default.
    # So a recipe that a newer Tether saved stops here, with the name of the field.
    _make_movie(tmp_path, name="m.tif")
    step = _step("extract", movie="m.tif", output="m.tether", a_later_option=None)
    assert main(["run", str(_write(tmp_path, _recipe(step)))]) == 2
    err = capsys.readouterr().err
    assert "step 1: unknown field(s) for 'extract': ['a_later_option']" in err
    assert not (tmp_path / "m.tether").exists()


def test_a_saved_recipe_holds_the_new_fields_so_an_older_tether_refuses_it(tmp_path) -> None:
    # Option (a) of the desk card decide-1619: the text form keeps every field (ADR-0100). A
    # recipe saved now holds the pair and reader fields although no step uses them, and a
    # Tether from before them refuses it by name rather than read it wrongly.
    requests = [
        ExtractRequest(movie=str(tmp_path / "m.tif"), output=str(tmp_path / "m.tether")),
        ReextractRequest(project=str(tmp_path / "m.tether"), movie=str(tmp_path / "m.tif")),
    ]
    path = rc.write_recipe(tmp_path / "saved.json", requests)
    assert [s.request for s in rc.read_recipe(path).steps] == requests
    steps = json.loads(path.read_text(encoding="utf-8"))["steps"]
    for step, request in zip(steps, requests, strict=True):
        command, added = step["command"], _ADDED_BY_1611[step["command"]]
        assert {name: step["fields"][name] for name in added} == dict.fromkeys(added)
        older = _as_an_older_tether_reads(type(request), *added)
        message = f"unknown field(s) for {command!r}: {sorted(added)}"
        with pytest.raises(RequestError, match=re.escape(message)):
            request_from_mapping(step, older)
        # Without those fields the older reader reads the step, so they alone are refused.
        rest = {k: v for k, v in step["fields"].items() if k not in added}
        assert isinstance(request_from_mapping({**step, "fields": rest}, older), older)


@pytest.mark.parametrize(
    ("text", "message"),
    [
        ("not json", "not valid JSON"),
        ("[]", "must be a JSON object"),
        ('{"format": "other", "version": 1, "steps": []}', "not a recipe"),
        ('{"format": "tether-recipe", "version": 2, "steps": [{}]}', "version 2 is not supported"),
        ('{"format": "tether-recipe", "version": 1, "steps": []}', "non-empty 'steps'"),
        ('{"format": "tether-recipe", "version": 1, "steps": [{}], "x": 1}', "unknown recipe key"),
        (_recipe(_step("frobnicate")), "step 1: unknown command 'frobnicate'"),
        (_recipe(_step(), _step("extract", movie="m.tif")), "step 2: missing field 'output'"),
        (_recipe(_step("extract", movie=1, output="o")), "step 1: field 'movie' must be str"),
    ],
)
def test_an_invalid_recipe_is_refused_with_the_step_and_the_reason(tmp_path, text, message):
    with pytest.raises(rc.RecipeError, match=re.escape(message)):
        rc.read_recipe(_write(tmp_path, text))


@pytest.mark.parametrize("command", ["publish", "deposit-publish", "deposit publish"])
def test_a_recipe_with_a_publish_step_is_refused(tmp_path, capsys, command) -> None:
    """``tether deposit publish`` (#958) and any other publish step: a recipe never publishes."""
    fields = {"project": "p.tether", "package": "pkg", "deposit_id": 1021}
    path = _write(tmp_path, _recipe(_step(), {"command": command, "version": 1, "fields": fields}))
    assert main(["run", str(path)]) == 2
    err = capsys.readouterr().err
    assert "step 2: a recipe can never publish (card B3)" in err
    assert not (tmp_path / "m.tether").exists()


def test_the_registered_deposit_commands_are_not_publish() -> None:
    """The deposit forms a recipe may name make, upload and read a draft; none publishes."""
    from tether.services.registry import COMMANDS

    names = {c.name for c in COMMANDS if c.name.startswith(("deposit", "package"))}
    assert names == {
        "package create",
        "package check",
        "package verify",
        "deposit draft",
        "deposit upload",
        "deposit reconcile",
        "deposit status",
    }


def test_a_package_or_deposit_problem_fails_its_step() -> None:
    """A source with another checksum, or a draft that is not whole, fails the step (#958)."""
    from tether.deposit.zenodo import Reconciliation
    from tether.services.deposit import DepositReconcileResult, DepositUploadResult
    from tether.services.package import PackageVerifyResult

    whole = Reconciliation(1021, ("manifest.json",), (), (), ())
    broken = Reconciliation(1021, ("manifest.json",), (), ("a.tif",), ())
    assert rc._result_outcome(DepositUploadResult("sandbox", 1021, whole)) == ("", False)
    failed, deferred = rc._result_outcome(DepositReconcileResult("sandbox", 1021, broken))
    assert "not whole" in failed and "1 missing" in failed and not deferred
    bad = PackageVerifyResult(Path("pkg"), "0" * 64, ("a.tif: another SHA-256",))
    assert rc._result_outcome(bad) == ("1 problem(s) in the package", False)


def test_a_recipe_cannot_approve_for_a_person(tmp_path) -> None:
    step = _step("approve", project="p.tether", step="gamma.approve", subject="c", report="r")
    with pytest.raises(rc.RecipeError, match="cannot approve for a person"):
        rc.read_recipe(_write(tmp_path, _recipe(step)))


def test_a_recipe_cannot_finish_a_review_for_a_person(tmp_path) -> None:
    for fields in ({"project": "p.tether"}, {"project": "p.tether", "by": "A. Curator"}):
        step = _step("finish-review", **fields)
        with pytest.raises(rc.RecipeError, match="cannot finish a review for a person"):
            rc.read_recipe(_write(tmp_path, _recipe(step)))
    step = _step("finish-review", project="p.tether", policy="finish when every input is current")
    (read,) = rc.read_recipe(_write(tmp_path, _recipe(step))).steps
    assert read.request.policy == "finish when every input is current"


def test_a_recipe_plots_a_set_only_under_a_policy(tmp_path) -> None:
    """A figure of an analysis set stores a snapshot, with its author; a plain one stores none."""
    fields = {"composition": "c.json", "output": "fig.pdf"}
    (read,) = rc.read_recipe(_write(tmp_path, _recipe(_step("plot", **fields)))).steps
    assert read.request.composition == str(tmp_path / "c.json")
    assert read.request.output == str(tmp_path / "fig.pdf")
    assert not read.request.writes_project()
    fields["analysis_set"] = "WT"
    for more in ({}, {"by": "A. Curator"}):
        step = _step("plot", **fields, **more)
        with pytest.raises(rc.RecipeError, match="cannot save a result snapshot for a person"):
            rc.read_recipe(_write(tmp_path, _recipe(step)))
    # The run stores the job of the step in the project, so the step must name it.
    step = _step("plot", **fields, policy="plot each version")
    with pytest.raises(rc.RecipeError, match="give the step's 'project' field"):
        rc.read_recipe(_write(tmp_path, _recipe(step)))
    step = _step("plot", **fields, policy="plot each version", project="p.tether")
    (read,) = rc.read_recipe(_write(tmp_path, _recipe(step))).steps
    assert read.request.writes_project()
    assert rc._project_of(read.request) == str(tmp_path / "p.tether")


@pytest.mark.parametrize(
    "name",
    [
        "calibration-changed",
        "calculate-again",
        "correct bleedthrough",
        "correct contributor",
        "correct override",
        "correct approve",
        "correct apply",
    ],
)
def test_a_recipe_cannot_send_the_way_back_events(tmp_path, name) -> None:
    """Only a person sends them, and they take no policy (ADR-0102 §4, #1840, #656)."""
    for fields in (
        {"project": "p.tether"},
        {"project": "p.tether", "by": "A. Curator"},
        {"project": "p.tether", "policy": "send when stale"},
    ):
        step = _step(name, **fields)
        with pytest.raises(rc.RecipeError, match=f"cannot send '{name}' for a person"):
            rc.read_recipe(_write(tmp_path, _recipe(step)))


def test_a_recipe_runs_the_correction_pass_and_writes_a_report(tmp_path) -> None:
    """The two forms of tether correct that record no person may be recipe steps (#656)."""
    steps = [
        _step("correct run", project="p.tether", apparent_e_only=False),
        _step("correct report", project="p.tether", kind="gamma", output="gamma.json"),
    ]
    run, report = rc.read_recipe(_write(tmp_path, _recipe(*steps))).steps
    assert run.request.COMMAND == "correct run" and run.request.writes_project()
    assert report.request.output == str(tmp_path / "gamma.json")
    assert not report.request.writes_project()


def test_a_recipe_holds_no_account_secret(tmp_path) -> None:
    step = _step("extract", movie="m.tif", output="o.tether", api_token="x")
    with pytest.raises(rc.RecipeError, match="no account secret; field 'api_token'"):
        rc.read_recipe(_write(tmp_path, _recipe(step)))
    # No registered request has such a field, so a recipe written by Tether has none.
    for entry in registry.COMMANDS:
        for f in dataclasses.fields(entry.request_type):
            assert not any(word in f.name for word in rc._SECRET_WORDS), f.name


def test_a_policy_for_a_step_the_command_does_not_reach_is_refused(tmp_path) -> None:
    policy = {"step": "fit.select", "rule": "model", "family": "vbconhmm", "n_states": 2}
    step = {**_step("idealize", project="m.tether"), "policy": {**policy, "otherwise": "stop"}}
    with pytest.raises(rc.RecipeError, match="reaches no approval step"):
        rc.read_recipe(_write(tmp_path, _recipe(step)))


def test_the_approval_steps_of_the_recipe_and_of_the_store_are_the_same() -> None:
    assert rc.APPROVAL_STEPS == approvals.APPROVAL_STEPS


# --- policies (ADR-0102 §3) -------------------------------------------------------------------

_EXAMPLES = [
    {
        "step": "map.accept",
        "rule": "rms-gate",
        "gate_px": 0.5,
        "no_residual": "stop",
        "otherwise": "flag",
    },
    {
        "step": "alpha.confirm",
        "rule": "value",
        "alpha": 0.07,
        "source": "donor-only sample of 2026-10-02, donly.tether",
        "otherwise": "stop",
    },
    {
        "step": "gamma.approve",
        "rule": "estimate",
        "min_qualifying_traces": 10,
        "range": [0.5, 2.0],
        "otherwise": "stop",
    },
    {
        "step": "fit.select",
        "rule": "best-score",
        "family": "vbconhmm",
        "score": "elbo",
        "otherwise": "stop",
    },
]


@pytest.mark.parametrize("data", _EXAMPLES, ids=lambda d: d["step"])
def test_the_adr_examples_are_valid_policies(data) -> None:
    policy = rc.check_policy(data)
    assert policy.step == data["step"] and policy.otherwise == data["otherwise"]
    assert json.loads(policy.text) == data


@pytest.mark.parametrize(
    ("change", "message"),
    [
        ({"gate_px": None}, "missing: gate_px"),
        ({"extra": 1}, "unknown key(s): extra"),
        ({"gate_px": -1}, "'gate_px' must be a number above 0"),
        ({"no_residual": "maybe"}, "'no_residual' must be 'approve' or 'stop'"),
        ({"otherwise": "apparent"}, "'otherwise' must be one of flag, fail, stop"),
        ({"rule": "estimate"}, "has no rule 'estimate'"),
        ({"step": "deposit.publish"}, "unknown approval step"),
    ],
)
def test_a_policy_states_every_value_or_is_refused(change, message) -> None:
    data = {**_EXAMPLES[0], **change}
    data = {k: v for k, v in data.items() if v is not None}
    with pytest.raises(rc.RecipeError, match=re.escape(message)):
        rc.check_policy(data)


@pytest.mark.parametrize("family", ["kmeans", "K-means", "kmeans_vbhmm"])
def test_best_score_cannot_rank_a_family_that_has_no_score(family) -> None:
    with pytest.raises(rc.RecipeError, match="no score"):
        rc.check_policy({**_EXAMPLES[3], "family": family})


def test_a_gamma_range_is_two_increasing_positive_numbers() -> None:
    for bad in ([2.0, 0.5], [0.5], [0, 1.0], "0.5-2"):
        with pytest.raises(rc.RecipeError, match="'range' must be"):
            rc.check_policy({**_EXAMPLES[2], "range": bad})


# --- running a recipe -------------------------------------------------------------------------


def test_a_dry_run_prints_the_plan_and_changes_nothing(tmp_path, capsys) -> None:
    _make_movie(tmp_path, name="m.tif")
    path = _write(tmp_path, _recipe(_step(), _step("idealize", project="m.tether")))
    before = sorted(p.name for p in tmp_path.iterdir())
    assert main(["run", str(path), "--dry-run"]) == 0
    out = capsys.readouterr().out
    assert "step 1/2: tether extract" in out and "step 2/2: tether idealize" in out
    assert f"  movie: {tmp_path / 'm.tif'}" in out
    assert f"  job stored in: {tmp_path / 'm.tether'}" in out
    assert sorted(p.name for p in tmp_path.iterdir()) == before


def test_tether_run_runs_each_step_as_a_stored_job_and_resume_skips_it(tmp_path, capsys):
    _make_movie(tmp_path, name="m.tif")
    path = _write(tmp_path, _recipe(_step()))
    assert main(["run", str(path)]) == 0
    assert "step 1/1 extract: done" in capsys.readouterr().out
    recipe = rc.read_recipe(path)
    (job,) = read_jobs(tmp_path / "m.tether")
    assert job.command == "extract" and job.state is JobState.DONE
    part = json.loads(job.parts[0])
    checkpoint = json.loads(rc._checkpoint_path(recipe).read_text(encoding="utf-8"))
    assert part == {
        "recipe_sha256": recipe.sha256,
        "recipe_version": 1,
        "step": 1,
        "run_id": checkpoint["run_id"],
        "attempt_id": part["attempt_id"],
    }
    assert part["run_id"] and part["attempt_id"]
    assert main(["run", str(path), "--resume"]) == 0
    assert "step 1/1 extract: skipped" in capsys.readouterr().out
    assert len(read_jobs(tmp_path / "m.tether")) == 1


def test_count_only_recipe_step_leaves_an_existing_project_untouched(tmp_path, capsys):
    _make_movie(tmp_path, name="m.tif")
    project = tmp_path / "m.tether"
    Project.create(project)
    original = project.read_bytes()
    step = _step(movie="m.tif", output="m.tether", count_only=True)
    path = _write(tmp_path, _recipe(step))

    assert main(["run", str(path)]) == 0
    assert "step 1/1 extract: done" in capsys.readouterr().out
    assert project.read_bytes() == original
    assert read_jobs(project) == []

    assert main(["run", str(path), "--dry-run", "--resume"]) == 0
    plan = capsys.readouterr().out
    assert "tether extract (done; skipped by --resume)" in plan
    assert "job stored in: (no project; not stored)" in plan


def _held_by_another_writer(project: Path) -> Project:
    from tether.project import lock  # noqa: PLC0415

    other = Project(project, identity=lock.LockIdentity("other-host", "someone", 4242))
    other.acquire_lock()
    return other


def test_a_return_leg_preview_step_stores_no_job_and_takes_no_lock(tmp_path, capsys) -> None:
    # A return-leg step without apply only reads, like a count-only extract (#1755).
    pytest.importorskip("scipy")
    from test_cli_return_leg import _return_leg, _store  # noqa: PLC0415, PLC2701

    project = _store(tmp_path)
    ret = _return_leg(tmp_path, project, post=[10, 12, 20])
    original = project.read_bytes()
    step = _step("return-leg", project=project.name, smd=ret.name)
    path = _write(tmp_path, _recipe(step))

    other = _held_by_another_writer(project)  # a step that took the lock would be refused
    try:
        assert main(["run", str(path)]) == 0
    finally:
        other.release_lock()
    assert "step 1/1 return-leg: done" in capsys.readouterr().out
    assert project.read_bytes() == original
    assert read_jobs(project) == []

    assert main(["run", str(path), "--dry-run"]) == 0
    assert "job stored in: (no project; not stored)" in capsys.readouterr().out


def test_the_recipe_asks_each_request_whether_it_writes_its_project() -> None:
    # The read-only rule lives in one place: the request says whether it writes (#1755).
    @dataclasses.dataclass(frozen=True, kw_only=True)
    class _Reads(Request):
        COMMAND: ClassVar[str] = "reads"
        PROJECT_FIELD: ClassVar[str | None] = "project"
        project: str
        write: bool = False

        def writes_project(self) -> bool:
            return self.write

    assert rc._project_of(_Reads(project="p.tether")) is None
    assert rc._project_of(_Reads(project="p.tether", write=True)) == "p.tether"
    assert rc._project_of(ExtractRequest(movie="m.tif", output="m.tether")) == "m.tether"
    assert rc._project_of(ExtractRequest(movie="m.tif", output="m.tether", count_only=True)) is None


def test_a_return_leg_step_that_applies_stores_its_job_under_the_lock(tmp_path, capsys) -> None:
    pytest.importorskip("scipy")
    from test_cli_return_leg import _return_leg, _store  # noqa: PLC0415, PLC2701

    project = _store(tmp_path)
    ret = _return_leg(tmp_path, project, post=[10, 12, 20])
    step = _step("return-leg", project=project.name, smd=ret.name, apply=True, windows=["all"])
    path = _write(tmp_path, _recipe(step))

    other = _held_by_another_writer(project)
    try:
        assert main(["run", str(path)]) == 1
    finally:
        other.release_lock()
    assert "cannot store the job of the step" in capsys.readouterr().out
    assert read_jobs(project) == []

    assert main(["run", str(path)]) == 0
    assert "step 1/1 return-leg: done" in capsys.readouterr().out
    [job] = read_jobs(project)
    assert job.stored_state is JobState.DONE
    assert json.loads(job.parts[0])["step"] == 1


def test_resume_with_no_completed_step_runs_from_the_first_step(tmp_path, capsys) -> None:
    # A changed recipe is a new recipe, and a first step that stores no job leaves nothing
    # to find: --resume then starts again from the first step.
    _make_movie(tmp_path, name="m.tif")
    path = _write(tmp_path, _recipe(_step()))
    assert main(["run", str(path), "--resume"]) == 0
    assert "step 1/1 extract: done" in capsys.readouterr().out


def test_a_failed_step_stops_the_run_with_exit_1(tmp_path, capsys) -> None:
    path = _write(tmp_path, _recipe(_step(), _step("idealize", project="m.tether")))
    assert main(["run", str(path)]) == 1  # there is no movie
    captured = capsys.readouterr()
    assert "step 1/2 extract: failed" in captured.out and "step 2/2" not in captured.out
    assert "--resume" in captured.err


def test_resume_skips_a_completed_map_before_a_project_exists(tmp_path, capsys) -> None:
    _write_beads(tmp_path / "beads.tif")
    map_step = _step("map", source="beads.tif", output="beads.npz")
    path = _write(tmp_path, _recipe(map_step, _step()))
    output = tmp_path / "beads.npz"
    project = tmp_path / "m.tether"

    assert main(["run", str(path)]) == 1  # there is no movie yet
    assert "step 1/2 map: done" in capsys.readouterr().out
    assert output.is_file() and not project.exists()
    written = output.read_bytes()

    assert main(["run", str(path), "--dry-run", "--resume"]) == 0
    plan = capsys.readouterr().out
    assert "tether map (done; skipped by --resume)" in plan
    assert not project.exists()

    _make_movie(tmp_path, name="m.tif")
    assert main(["run", str(path), "--resume"]) == 0
    assert "step 1/2 map: skipped" in capsys.readouterr().out
    assert output.read_bytes() == written
    assert project.is_file()


@pytest.mark.parametrize("destination", ["m.tether", "nested/../m.tether"])
def test_resume_skips_completed_steps_when_a_later_step_replaced_the_project(
    tmp_path, capsys, destination
):
    _make_movie(tmp_path, name="m.tif")
    _make_movie(tmp_path, name="second.tif")
    (tmp_path / "nested").mkdir()
    replace = _step("extract", movie="second.tif", output=destination, overwrite=True)
    path = _write(tmp_path, _recipe(_step(), replace))
    assert main(["run", str(path)]) == 0
    capsys.readouterr()

    (job,) = read_jobs(tmp_path / "m.tether")
    assert json.loads(job.parts[0])["step"] == 2
    assert main(["run", str(path), "--resume"]) == 0
    output = capsys.readouterr().out
    assert "step 1/2 extract: skipped" in output and "step 2/2 extract: skipped" in output


# --- approval steps (a test command that reaches gamma.approve) ---------------------------------


@dataclasses.dataclass(frozen=True, kw_only=True)
class _CalibrateRequest(Request):
    COMMAND: ClassVar[str] = "calibrate"
    PATH_FIELDS: ClassVar[tuple[str, ...]] = ("project", "report")
    PROJECT_FIELD: ClassVar[str | None] = "project"

    project: str
    report: str


@dataclasses.dataclass(frozen=True)
class _CalibrateResult:
    approved: bool


def _calibrate(request: _CalibrateRequest, *, approvals) -> _CalibrateResult:  # noqa: ANN001
    # What a command of #930 does: ask the gate before it writes what needs the approval.
    policy = approvals.decide(
        "gamma.approve", "cond-1", project=request.project, report=request.report
    )
    if policy is not None:
        project = Project.open(request.project)
        project.acquire_lock()
        try:
            approvals.record(project, step="gamma.approve", subject="cond-1", report=request.report)
        finally:
            project.release_lock()
    return _CalibrateResult(approved=True)


@pytest.fixture
def calibrate(monkeypatch, tmp_path):
    entry = registry.ServiceCommand(
        name="calibrate",
        request_type=_CalibrateRequest,
        result_type=_CalibrateResult,
        run=_calibrate,
        summary="a test command that reaches gamma.approve",
        approval_steps=("gamma.approve",),
    )
    monkeypatch.setattr(registry, "COMMANDS", (*registry.COMMANDS, entry))
    Project.create(tmp_path / "exp.tether")
    report = tmp_path / "gamma.json"
    report.write_text('{"gamma": 1.1}', encoding="utf-8")
    (tmp_path / "gamma.png").write_bytes(b"\x89PNG not really")
    return report


def _calibrate_step(**policy: object) -> dict:
    step = _step("calibrate", project="exp.tether", report="gamma.json")
    return {**step, "policy": policy} if policy else step


def test_an_approval_step_with_no_policy_stops_with_exit_4_and_resume_goes_on(
    tmp_path, capsys, calibrate
):
    path = _write(tmp_path, _recipe(_calibrate_step()))
    project = tmp_path / "exp.tether"
    assert main(["run", str(path)]) == EXIT_APPROVAL_NEEDED
    err = capsys.readouterr().err
    assert "stopped at approval step 'gamma.approve' for 'cond-1'" in err
    assert f"  evidence: {calibrate}" in err
    assert f"  approve:  tether approve {project} gamma.approve --subject cond-1" in err
    assert f"  continue: tether run {path} --resume" in err
    (job,) = read_jobs(project)
    assert job.state is JobState.CANCELLED and approvals.read_approvals(project) == []
    # A second run without an approval stops again, on the same job.
    assert main(["run", str(path), "--resume"]) == EXIT_APPROVAL_NEEDED
    assert len(read_jobs(project)) == 1

    approve = ["approve", str(project), "gamma.approve", "--subject", "cond-1"]
    assert main([*approve, "--report", str(calibrate), "--by", "Ana"]) == 0
    (approval,) = approvals.read_approvals(project)
    recipe = rc.read_recipe(path)
    assert (approval.by, approval.actor) == ("person", "Ana")
    assert (approval.recipe_sha256, approval.recipe_version) == (recipe.sha256, 1)
    assert set(approval.report) == {"gamma.json", "gamma.png"}
    assert approval.report["gamma.json"] == hashlib.sha256(calibrate.read_bytes()).hexdigest()

    capsys.readouterr()
    assert main(["run", str(path), "--resume"]) == 0
    assert "step 1/1 calibrate: done" in capsys.readouterr().out
    (job,) = read_jobs(project)
    assert job.state is JobState.DONE


def _split_as_the_shell_does(line: str) -> list[str]:
    """Split a printed command into the words its program gets, on this platform."""
    if os.name != "nt":
        return shlex.split(line)
    import ctypes  # noqa: PLC0415

    count = ctypes.c_int()
    split = ctypes.windll.shell32.CommandLineToArgvW
    split.restype = ctypes.POINTER(ctypes.c_wchar_p)
    words = split(line, ctypes.byref(count))
    try:
        return [words[i] for i in range(count.value)]
    finally:
        ctypes.windll.kernel32.LocalFree(words)


@pytest.mark.parametrize(
    ("subject", "words"),
    [
        ("condition 1", ["--subject", "condition 1"]),
        ("-FMN", ["--subject=-FMN"]),
        ("-F MN", ["--subject=-F MN"]),
    ],
)
def test_the_printed_commands_run_as_printed_with_any_path_or_subject(
    tmp_path, capsys, calibrate, monkeypatch, subject, words
):
    # #1310: the approve and continue lines keep a path or a subject with a space as one word.
    # #2183: a subject that starts with a hyphen does not read as an option.
    folder = tmp_path / "my experiment"
    folder.mkdir()
    Project.create(folder / "exp 1.tether")
    shutil.copy(calibrate, folder / "gamma 1.json")

    def calibrate_condition(request, *, approvals):  # noqa: ANN001, ANN202
        approvals.decide("gamma.approve", subject, project=request.project, report=request.report)
        return _CalibrateResult(approved=True)

    _replace_run(monkeypatch, "calibrate", calibrate_condition)
    step = _step("calibrate", project="exp 1.tether", report="gamma 1.json")
    path = _write(folder, _recipe(step), "recipe 1.json")
    assert main(["run", str(path)]) == EXIT_APPROVAL_NEEDED
    lines = {
        line.split(":", 1)[0].strip(): line.split(":", 1)[1].strip()
        for line in capsys.readouterr().err.splitlines()
        if line.startswith(("  approve:", "  continue:"))
    }
    approve = _split_as_the_shell_does(lines["approve"])
    assert approve == [
        "tether", "approve", str(folder / "exp 1.tether"), "gamma.approve",
        *words, "--report", str(folder / "gamma 1.json"),
    ]  # fmt: skip
    assert main([*approve[1:], "--by", "Ana"]) == 0
    (approval,) = approvals.read_approvals(folder / "exp 1.tether")
    assert approval.subject == subject

    resume = _split_as_the_shell_does(lines["continue"])
    assert resume == ["tether", "run", str(path), "--resume"]
    assert main(resume[1:]) == 0


@pytest.mark.parametrize(
    ("words", "windows", "line"),
    [
        (("tether", "run", "recipe.json", "--resume"), False, "tether run recipe.json --resume"),
        (("tether", "run", "recipe.json", "--resume"), True, "tether run recipe.json --resume"),
        (("--subject", "condition 1"), False, "--subject 'condition 1'"),
        (("--subject", "condition 1"), True, '--subject "condition 1"'),
        (("C:\\My runs\\r.json",), True, '"C:\\My runs\\r.json"'),
        (("C:\\runs\\r.json",), True, "C:\\runs\\r.json"),
        (("a&b", "", 'say "hi"', "end\\"), True, '"a&b" "" "say ""hi""" end\\'),
        (("a b\\",), True, '"a b\\\\"'),
        (('a"&b&"c',), True, '"a""&b&""c"'),
        (("%USERNAME%",), True, '""^%"USERNAME"^%""'),
        (('C:\\a\\"b',), True, '"C:\\a\\\\""b"'),
        (("it's",), False, "'it'\"'\"'s'"),
    ],
)
def test_a_printed_command_quotes_only_the_words_that_need_it(words, windows, line) -> None:
    from tether.cli import _command_line  # noqa: PLC0415, PLC2701 - the quoting rule

    assert _command_line(*words, windows=windows) == line


@pytest.mark.parametrize(
    ("subject", "windows", "words"),
    [
        ("cond-1", False, "--subject cond-1"),
        ("cond-1", True, "--subject cond-1"),
        ("condition 1", False, "--subject 'condition 1'"),
        ("condition 1", True, '--subject "condition 1"'),
        ("-FMN", False, "--subject=-FMN"),
        ("-FMN", True, "--subject=-FMN"),
        ("-F MN", False, "'--subject=-F MN'"),
        ("-F MN", True, '"--subject=-F MN"'),
    ],
)
def test_the_approve_line_joins_only_a_subject_that_starts_with_a_hyphen(
    capsys, monkeypatch, subject, windows, words
) -> None:
    # #2183: argparse reads a separate ``-FMN`` as an option, whatever the quotes.
    from tether import cli  # noqa: PLC0415 - the printed commands

    quote = functools.partial(cli._command_line, windows=windows)
    monkeypatch.setattr(cli, "_command_line", quote)
    stop = rc.ApprovalStop("gamma.approve", subject, project="exp.tether", report="gamma.json")
    cli._print_stop(SimpleNamespace(recipe="r.json"), stop)
    line = f"  approve:  tether approve exp.tether gamma.approve {words} --report gamma.json"
    assert line in capsys.readouterr().err.splitlines()


#: Values that ``cmd.exe`` reads before the program gets them, unless they are quoted well (#1354).
_CMD_EXE_VALUES = [
    'a"&b&"c',
    'x"|y"<z>"^w',
    "%TETHER_1354%",
    "a%TETHER_1354%b%",
    '"%TETHER_1354%"&',
    "100% & more",
    'C:\\My runs\\"q"\\',
    "",
    "plain",
]


@pytest.mark.skipif(os.name != "nt", reason="cmd.exe is the console of the Windows install guide")
@pytest.mark.parametrize("through_launcher", [False, True], ids=["program", "tether.bat"])
def test_a_printed_windows_command_passes_each_value_unchanged_through_cmd_exe(
    tmp_path, through_launcher
) -> None:
    # #1354: a value with a quote and a sign of the console, or with a %NAME% of the
    # environment, gets to the program as it was. In the Tether Command Prompt ``tether`` is
    # the installer's tether.bat, which gives the words to tether.exe again with %*, so
    # cmd.exe reads them twice; the launcher case does the same with a copy of that line.
    from tether.cli import _command_line  # noqa: PLC0415, PLC2701 - the quoting rule

    script = tmp_path / "words.py"
    script.write_text("import json, sys\nprint(json.dumps(sys.argv[1:]))\n", encoding="utf-8")
    program = [sys.executable, str(script)]
    assert not any(sign in word for word in program for sign in '"%')
    environment = {**os.environ, "TETHER_1354": "expanded"}
    if through_launcher:
        # #1417: cmd.exe reads a batch file in the console's code page, so the two paths,
        # which may hold a letter outside ASCII, go in the environment and not in the text.
        environment |= {"TETHER_1417_PYTHON": program[0], "TETHER_1417_SCRIPT": program[1]}
        launcher = tmp_path / "tether.bat"
        launcher.write_text(
            '@echo off\r\nsetlocal\r\n"%TETHER_1417_PYTHON%" "%TETHER_1417_SCRIPT%" %*\r\n',
            encoding="ascii",
        )
        program = [str(launcher)]
    line = _command_line(*program, *_CMD_EXE_VALUES, windows=True)
    done = subprocess.run(  # noqa: S603 - a fixed cmd.exe and a line this test built
        f'cmd.exe /d /s /c "{line}"',
        capture_output=True,
        text=True,
        env=environment,
        check=False,
    )
    assert done.returncode == 0, done.stderr
    assert json.loads(done.stdout) == _CMD_EXE_VALUES


def test_with_a_policy_the_store_records_approved_by_policy_and_the_policy_text(
    tmp_path, calibrate
):
    policy = {"step": "gamma.approve", "rule": "value", "gamma": 1.1, "source": "lab note 12"}
    policy["otherwise"] = "stop"
    source = json.dumps(policy, indent=2).replace("\n", "\r\n")
    recipe_text = _recipe(_calibrate_step(**policy)).replace(json.dumps(policy), source)
    path = tmp_path / "recipe.json"
    path.write_bytes(recipe_text.encode("utf-8"))
    assert main(["run", str(path)]) == 0
    (approval,) = approvals.read_approvals(tmp_path / "exp.tether")
    assert approval.by == "policy"
    assert approval.actor == source
    assert approval.recipe_sha256 == rc.read_recipe(path).sha256
    assert (
        approval.recipe_sha256
        == hashlib.sha256(recipe_text.replace("\r\n", "\n").encode()).hexdigest()
    )
    assert approval.step == "gamma.approve" and approval.subject == "cond-1"


@pytest.mark.parametrize(
    ("step", "subject"), [("alpha.confirm", "cond-1"), ("gamma.approve", "other")]
)
def test_ordinary_approval_does_not_inherit_an_unrelated_recipe(tmp_path, calibrate, step, subject):
    path = _write(tmp_path, _recipe(_calibrate_step()))
    project = tmp_path / "exp.tether"
    assert main(["run", str(path)]) == EXIT_APPROVAL_NEEDED
    assert (
        main(["approve", str(project), step, "--subject", subject, "--report", str(calibrate)]) == 0
    )

    (approval,) = approvals.read_approvals(project)
    assert (approval.recipe_sha256, approval.recipe_version) == ("", 0)


def test_tether_approve_refuses_a_bad_report_or_step_before_any_write(tmp_path, capsys):
    project = tmp_path / "exp.tether"
    Project.create(project)
    base = ["approve", str(project), "gamma.approve", "--subject", "c1"]
    assert main([*base, "--report", str(tmp_path / "missing.json")]) == 2
    (tmp_path / "bad.json").write_text("{", encoding="utf-8")
    assert main([*base, "--report", str(tmp_path / "bad.json")]) == 2
    assert "an approval needs its report" in capsys.readouterr().err
    # Valid evidence, so only the blank subject can refuse the request.
    (tmp_path / "good.json").write_text("{}", encoding="utf-8")
    assert main([*base[:-1], " ", "--report", str(tmp_path / "good.json")]) == 2
    assert "an approval needs a subject (--subject)" in capsys.readouterr().err
    with pytest.raises(SystemExit):
        main(["approve", str(project), "publish", "--subject", "c", "--report", "r.json"])
    assert approvals.read_approvals(project) == []


@pytest.mark.parametrize("change", [{"step": []}, {"rule": {}}])
def test_run_refuses_non_string_policy_keys(tmp_path, capsys, calibrate, change) -> None:
    policy = {"step": "gamma.approve", "rule": "value", "otherwise": "stop", **change}
    path = _write(tmp_path, _recipe(_calibrate_step(**policy)))

    assert main(["run", str(path)]) == 2
    assert "step 1:" in capsys.readouterr().err
    assert approvals.read_approvals(tmp_path / "exp.tether") == []


def test_approval_evidence_matches_the_literal_report_stem(tmp_path) -> None:
    report = _write(tmp_path, "{}", "gamma[1].json")
    for name in ("gamma[1].png", "gamma[1]-steps.png", "gamma1.png", "gamma[1]x.png"):
        (tmp_path / name).write_bytes(b"\x89PNG evidence")

    assert set(approvals.report_files(report)) == {
        report.name,
        "gamma[1].png",
        "gamma[1]-steps.png",
    }


def test_approval_evidence_has_no_image_of_another_report(tmp_path) -> None:
    for name in ("fits.json", "fits-2.json"):
        (tmp_path / name).write_text("{}", encoding="utf-8")
    for name in ("fits.png", "fits-2.png", "fits-2-steps.png", "fits-steps.png"):
        (tmp_path / name).write_bytes(b"\x89PNG evidence")

    found = approvals.report_files(tmp_path / "fits.json")
    assert set(found) == {"fits.json", "fits.png", "fits-steps.png"}
    other = approvals.report_files(tmp_path / "fits-2.json")
    assert set(other) == {"fits-2.json", "fits-2.png", "fits-2-steps.png"}


def test_tether_approve_refuses_unreadable_png_evidence(tmp_path, capsys, calibrate, monkeypatch):
    sha256 = approvals._sha256

    def hash_readable_files(path: Path) -> str:
        if path.suffix == ".png":
            raise PermissionError("evidence is unreadable")
        return sha256(path)

    monkeypatch.setattr(approvals, "_sha256", hash_readable_files)
    project = tmp_path / "exp.tether"
    assert (
        main(
            [
                "approve",
                str(project),
                "gamma.approve",
                "--subject",
                "c1",
                "--report",
                str(calibrate),
            ]
        )
        == 2
    )
    assert "evidence is unreadable" in capsys.readouterr().err
    assert approvals.read_approvals(project) == []


def test_record_approval_refuses_a_released_retained_lock(tmp_path, calibrate, monkeypatch):
    from tether.project import lock

    project = Project.open(tmp_path / "exp.tether")
    held = project.acquire_lock()
    report_files = approvals.report_files

    def read_report_after_lock_loss(path: Path) -> dict[str, str]:
        files = report_files(path)
        assert lock.release(project.path, held)
        return files

    monkeypatch.setattr(approvals, "report_files", read_report_after_lock_loss)
    try:
        with pytest.raises(lock.LockedError):
            approvals.record_approval(
                project,
                step="gamma.approve",
                subject="c1",
                by="person",
                actor="Ana",
                report=calibrate,
            )
    finally:
        project.release_lock()
    assert approvals.read_approvals(project.path) == []


def test_an_approval_by_no_recipe_run_records_no_recipe(tmp_path) -> None:
    project = tmp_path / "exp.tether"
    Project.create(project)
    report = tmp_path / "map.json"
    report.write_text("{}", encoding="utf-8")
    argv = ["approve", str(project), "map.accept", "--subject", "beads.npz"]
    assert main([*argv, "--report", str(report), "--by", "Ana"]) == 0
    (approval,) = approvals.read_approvals(project)
    assert (approval.recipe_sha256, approval.recipe_version) == ("", 0)
    assert approval.report == {"map.json": hashlib.sha256(b"{}").hexdigest()}


# --- Save as recipe ---------------------------------------------------------------------------

_UUID = re.compile(r"[0-9a-f]{8}-?[0-9a-f]{4}-?[0-9a-f]{4}-?[0-9a-f]{4}-?[0-9a-f]{12}")

#: The parts of a store that two runs on two copies of the inputs may differ in: the job
#: table (ids, times, owner, the full paths of the request) and the movie table (the path
#: and the file time of the copy). Random ids in names and text are read as ``<id>``. #900
#: owns the complete list for the application-and-command-line comparison.
_MAY_DIFFER = ("settings/jobs", "movies/table")

#: The generation table (#921) also records when a generation was written and the path and
#: file time of the copy it was read from; only those fields are set aside, so the rest of
#: each row is still compared.
_GENERATION_TABLE = "generations/table"


def _generation_rows(table: np.ndarray) -> list[object]:
    rows = []
    for row in table.tolist():
        fields = dict(zip(table.dtype.names, row, strict=True))
        fields.pop("created_utc")
        inputs = json.loads(fields["inputs"])
        inputs["source"] = {k: v for k, v in inputs["source"].items() if k not in ("uri", "mtime")}
        fields["inputs"] = inputs
        rows.append(fields)
    return rows


def _datasets(path: Path) -> list[tuple[str, str]]:
    found: list[tuple[str, str]] = []
    with h5py.File(path, "r") as f:

        def visit(name: str, obj: object) -> None:
            if isinstance(obj, h5py.Dataset) and name not in _MAY_DIFFER:
                value = obj[()]
                if name == _GENERATION_TABLE:
                    value = _generation_rows(value)
                text = _UUID.sub(
                    "<id>", repr(value.tolist() if isinstance(value, np.ndarray) else value)
                )
                found.append((_UUID.sub("<id>", name), hashlib.sha256(text.encode()).hexdigest()))

        f.visititems(visit)
    return sorted(found)


def test_a_saved_recipe_run_on_a_new_copy_of_the_inputs_gives_the_same_store(tmp_path):
    first, second = tmp_path / "first", tmp_path / "second"
    first.mkdir()
    second.mkdir()
    _make_movie(first, name="m.tif")
    assert main(["run", str(_write(first, _recipe(_step())))]) == 0

    saved = rc.write_recipe(first / "saved.json", rc.recipe_from_project(first / "m.tether"))
    shutil.copy(first / "m.tif", second / "m.tif")
    shutil.copy(saved, second / "saved.json")
    assert main(["run", str(second / "saved.json")]) == 0
    assert _datasets(first / "m.tether") == _datasets(second / "m.tether")
    assert [j.command for j in read_jobs(second / "m.tether")] == ["extract"]


def test_save_as_recipe_needs_a_completed_job(tmp_path) -> None:
    Project.create(tmp_path / "exp.tether")
    with pytest.raises(rc.RecipeError, match="no completed job"):
        rc.recipe_from_project(tmp_path / "exp.tether")


def test_a_saved_recipe_leaves_out_the_checksum_of_the_sources(tmp_path) -> None:
    """``source-checksum`` is no command of ``tether run`` (#2352)."""
    from tether.services import sources

    _make_movie(tmp_path, name="m.tif")
    assert main(["run", str(_write(tmp_path, _recipe(_step())))]) == 0
    project = Project.open(tmp_path / "m.tether")
    before = rc.recipe_from_project(project.path)
    project.acquire_lock()
    try:
        job = sources.submit_checksum_job(project)
        assert sources.run_checksum_job(project, job.job_id).stored_state is JobState.DONE
    finally:
        project.release_lock()
    assert rc.recipe_from_project(project.path) == before != []

    # Another job that is no command is still refused, never dropped without a word.
    project.acquire_lock()
    try:
        job = jobs.submit_job(project, _SurveyRequest(report="survey.json"), ["all"])
        jobs.run_job(project, job.job_id, lambda _part, _cancel: None)
    finally:
        project.release_lock()
    with pytest.raises(rc.RecipeError, match="unknown command 'survey'"):
        rc.recipe_from_project(project.path)


# --- the edges of the checker and the runner ----------------------------------------------------


@pytest.mark.parametrize(
    ("text", "message"),
    [
        ('{"format": "tether-recipe", "version": 1, "steps": [1]}', "step 1: a step must be"),
        ('{"format": "tether-recipe", "version": 1, "steps": [{"command": "extract"}]}', "step 1:"),
        (_recipe({**_step(), "policy": {"step": "x"}}), "step 1: a policy names an unknown"),
    ],
)
def test_a_bad_step_or_step_policy_is_refused_with_the_step(tmp_path, text, message) -> None:
    with pytest.raises(rc.RecipeError, match=re.escape(message)):
        rc.read_recipe(_write(tmp_path, text))


def test_a_policy_must_be_an_object_and_a_missing_recipe_cannot_be_read(tmp_path) -> None:
    with pytest.raises(rc.RecipeError, match="a policy must be a JSON object"):
        rc.check_policy(["map.accept"])
    with pytest.raises(rc.RecipeError, match="cannot read the recipe"):
        rc.read_recipe(tmp_path / "missing.json")


def test_a_list_of_paths_is_read_and_written_relative_to_the_recipe_folder(tmp_path) -> None:
    from tether.services import BatchRequest

    path = _write(tmp_path, _recipe(_step("batch", movies=["a.tif", "in/b.tif"], out_dir="out")))
    (step,) = rc.read_recipe(path).steps
    assert step.request.movies == (str(tmp_path / "a.tif"), str(tmp_path / "in" / "b.tif"))
    saved = rc.write_recipe(tmp_path / "saved.json", [step.request])
    fields = json.loads(saved.read_text(encoding="utf-8"))["steps"][0]["fields"]
    assert fields["movies"] == ["a.tif", "in/b.tif"] and fields["out_dir"] == "out"
    assert isinstance(step.request, BatchRequest)


def test_a_batch_recipe_preserves_a_parent_component_after_a_link(tmp_path) -> None:
    from tether.services import BatchRequest
    from tether.services.batch import plan

    target = tmp_path / "archive" / "sub"
    target.mkdir(parents=True)
    work = tmp_path / "work"
    work.mkdir()
    _make_movie(target.parent, name="m.tif")
    _make_movie(work, name="m.tif")
    try:
        (work / "link").symlink_to(target, target_is_directory=True)
    except OSError:
        pytest.skip("this machine cannot make a symbolic link")

    movies = ["work/link/../m.tif", "work/m.tif"]
    direct = BatchRequest(
        movies=tuple(str(tmp_path / movie) for movie in movies),
        out_dir=str(tmp_path / "out"),
        idealize=False,
    )
    text = _recipe(_step("batch", movies=movies, out_dir="out", idealize=False))
    handwritten = _write(tmp_path, text)
    saved = rc.write_recipe(tmp_path / "saved.json", [direct])
    assert json.loads(saved.read_text(encoding="utf-8"))["steps"][0]["fields"]["movies"] == movies
    expected = plan(direct)
    for path in (handwritten, saved):
        (step,) = rc.read_recipe(path).steps
        assert isinstance(step.request, BatchRequest)
        assert plan(step.request) == expected


def test_a_batch_recipe_glob_uses_its_literal_folder(tmp_path, monkeypatch) -> None:
    from tether.project import batch

    folder = tmp_path / "run[1]"
    folder.mkdir()
    sibling = tmp_path / "run1"
    sibling.mkdir()
    movie = _make_movie(folder, name="take-1.tif")
    _make_movie(sibling, name="take-2.tif")
    literal = _make_movie(folder, name="other[1].tif")
    absolute = _make_movie(sibling, name="absolute-1.tif")
    movies = ["take-*.tif", "other[1].tif", str(sibling / "absolute-*.tif")]
    recipe = rc.read_recipe(
        _write(folder, _recipe(_step("batch", movies=movies, out_dir="out", idealize=False)))
    )
    seen = []

    def collect(jobs, **_kwargs):
        seen.extend(job.movie_path for job in jobs)
        return batch.BatchSummary(results=[], policy="warn", idealize_requested=False)

    monkeypatch.setattr(batch, "run_batch", collect)
    assert not rc.run_recipe(recipe).failed
    assert sorted(seen) == sorted([movie, literal, absolute])


def test_a_path_on_another_drive_stays_a_full_path(tmp_path, monkeypatch) -> None:
    def other_drive(path: str, start: object = None) -> str:
        raise ValueError("path is on mount 'D:', start on mount 'C:'")

    monkeypatch.setattr(rc.os.path, "relpath", other_drive)
    movie = str(tmp_path / "m.tif")
    saved = rc.write_recipe(tmp_path / "saved.json", [ExtractRequest(movie=movie, output=movie)])
    assert json.loads(saved.read_text(encoding="utf-8"))["steps"][0]["fields"]["movie"] == movie


def test_a_job_part_that_is_not_a_recipe_part_is_not_a_checkpoint() -> None:
    assert rc._parse_part("{") is None
    assert rc._parse_part('{"step": 1}') is None
    assert rc._parse_part('{"recipe_sha256": "a", "recipe_version": 1, "step": 2}') is not None


def test_the_stopped_recipe_is_read_only_from_a_stopped_recipe_job(tmp_path) -> None:
    from tether.project import jobs

    path = tmp_path / "exp.tether"
    project = Project.create(path)
    request = IdealizeRequest(project=str(path))

    def stop(_part: str, _cancel: object) -> None:
        raise jobs.JobCancelled

    project.acquire_lock()
    try:
        for parts in (["a", "b"], ["not a recipe part"]):
            job = jobs.submit_job(project, request, parts)
            jobs.run_job(project, job.job_id, stop)
    finally:
        project.release_lock()
    assert [j.stored_state for j in read_jobs(path)] == [JobState.CANCELLED] * 2
    assert rc.stopped_recipe(path) is None


def _replace_run(monkeypatch, name: str, run) -> None:  # noqa: ANN001
    commands = tuple(
        dataclasses.replace(e, run=run) if e.name == name else e for e in registry.COMMANDS
    )
    monkeypatch.setattr(registry, "COMMANDS", commands)


def test_a_failed_step_in_a_project_is_stored_failed_and_resume_retries_it(
    tmp_path, capsys, calibrate, monkeypatch
):
    from tether.services.base import CommandFailed

    def fail(request, *, approvals):  # noqa: ANN001, ANN202
        raise CommandFailed("the fit did not converge")

    _replace_run(monkeypatch, "calibrate", fail)
    path = _write(tmp_path, _recipe(_calibrate_step()))
    project = tmp_path / "exp.tether"
    assert main(["run", str(path)]) == 1
    assert "the fit did not converge" in capsys.readouterr().out
    (job,) = read_jobs(project)
    assert job.state is JobState.FAILED

    _replace_run(monkeypatch, "calibrate", lambda request, *, approvals: _CalibrateResult(True))
    assert main(["run", str(path), "--resume"]) == 0
    (job,) = read_jobs(project)
    assert job.state is JobState.DONE


def test_a_step_whose_job_cannot_be_stored_fails_with_the_reason(
    tmp_path, tmp_path_factory, calibrate, monkeypatch
):
    recipe = rc.read_recipe(_write(tmp_path, _recipe(_calibrate_step())))

    def broken(*_args: object) -> None:
        raise OSError("disk full")

    # Undo only this replacement: monkeypatch.undo() would also undo the per-test user-state
    # folder of the autouse fixture, and the next run would write its checkpoint outside it.
    state = user_lock_dir()
    with monkeypatch.context() as scoped:
        scoped.setattr(rc, "_queue", broken)
        run = rc.run_recipe(recipe)  # no progress callback
    assert run.failed and "cannot store the job of the step" in run.steps[0].message
    assert user_lock_dir() == state and state.is_relative_to(tmp_path_factory.getbasetemp())

    monkeypatch.setattr(rc, "_record", broken)
    policy = {"step": "gamma.approve", "rule": "value", "gamma": 1.1, "source": "lab note"}
    recipe = rc.read_recipe(
        _write(tmp_path, _recipe(_calibrate_step(**policy, otherwise="stop")), "p.json")
    )
    run = rc.run_recipe(recipe)
    assert run.failed and run.stop is None
    assert "the step ran, but its job could not be stored" in run.steps[0].message


def test_a_running_job_of_the_step_is_not_taken_over(tmp_path, calibrate) -> None:
    from tether.project import jobs

    path = _write(tmp_path, _recipe(_calibrate_step()))
    project = tmp_path / "exp.tether"
    assert main(["run", str(path)]) == EXIT_APPROVAL_NEEDED
    (job,) = read_jobs(project)
    # As if another run of the recipe holds the job: it is not reused.
    jobs._write_job(project, job.job_id, state=JobState.RUNNING.value)
    assert main(["run", str(path), "--resume"]) == EXIT_APPROVAL_NEEDED
    assert len(read_jobs(project)) == 2


def test_two_steps_in_one_project_each_have_their_job_and_save_keeps_each_in_place(
    tmp_path, capsys, calibrate
):
    policy = {"step": "gamma.approve", "rule": "value", "gamma": 1.1, "source": "lab note"}
    step = _calibrate_step(**policy, otherwise="stop")
    path = _write(tmp_path, _recipe(step, step))
    project = tmp_path / "exp.tether"
    assert main(["run", str(path), "--dry-run"]) == 0
    assert "  approval step gamma.approve: policy {" in capsys.readouterr().out
    assert main(["run", str(path)]) == 0
    assert [j.state for j in read_jobs(project)] == [JobState.DONE] * 2
    # A request that a later job repeats is kept again: a job between the two could have
    # changed what the repeat does.
    assert len(rc.recipe_from_project(project)) == 2


def test_a_dry_run_names_an_approval_step_that_stops_for_a_person(tmp_path, capsys, calibrate):
    path = _write(tmp_path, _recipe(_calibrate_step()))
    assert main(["run", str(path), "--dry-run"]) == 0
    assert (
        "  approval step gamma.approve: stops for a person (no policy)" in capsys.readouterr().out
    )


def test_the_gate_records_only_the_policy_of_its_step(tmp_path, calibrate) -> None:
    recipe = rc.read_recipe(_write(tmp_path, _recipe(_calibrate_step())))
    gate = rc.ApprovalGate(recipe, recipe.steps[0])
    with pytest.raises(ValueError, match="no policy for 'gamma.approve'"):
        gate.record(None, step="gamma.approve", subject="c", report=str(calibrate))


def test_save_as_recipe_refuses_a_job_it_cannot_read(tmp_path, calibrate, monkeypatch) -> None:
    from tether.services.base import RequestError

    policy = {"step": "gamma.approve", "rule": "value", "gamma": 1.1, "source": "lab note"}
    path = _write(tmp_path, _recipe(_calibrate_step(**policy, otherwise="stop")))
    assert main(["run", str(path)]) == 0

    def unreadable(text: str) -> Request:
        raise RequestError("version 9 is not supported")

    monkeypatch.setattr(registry, "request_from_text", unreadable)
    with pytest.raises(rc.RecipeError, match="holds a request this Tether cannot read"):
        rc.recipe_from_project(tmp_path / "exp.tether")


# --- tether approve: the refusals the command line cannot reach -------------------------------


def test_approve_refuses_an_unknown_step_a_blank_name_or_a_missing_project(tmp_path) -> None:
    from tether.services import ApproveRequest
    from tether.services import approve as ap
    from tether.services.base import RequestRefused

    report = tmp_path / "r.json"
    report.write_text("{}", encoding="utf-8")
    project = tmp_path / "exp.tether"
    Project.create(project)
    good = {"project": str(project), "step": "map.accept", "subject": "s", "report": str(report)}
    for change, message in (
        ({"step": "deposit.publish"}, "unknown approval step"),
        ({"by": " "}, "needs the name of the person"),
        ({"project": str(tmp_path / "missing.tether")}, "cannot open"),
    ):
        with pytest.raises(RequestRefused, match=message):
            ap.run(ApproveRequest(**{**good, **change}))
    assert approvals.read_approvals(project) == []


def test_approve_fails_when_the_lock_or_the_write_fails(tmp_path, monkeypatch) -> None:
    from tether.project.lock import LockError
    from tether.services import ApproveRequest
    from tether.services import approve as ap
    from tether.services.base import CommandFailed

    report = tmp_path / "r.json"
    report.write_text("{}", encoding="utf-8")
    project = tmp_path / "exp.tether"
    Project.create(project)
    request = ApproveRequest(
        project=str(project), step="map.accept", subject="s", report=str(report), by="Ana"
    )

    def no_write(*_args: object, **_kwargs: object) -> None:
        raise OSError("read-only file system")

    monkeypatch.setattr(approvals, "record_approval", no_write)
    with pytest.raises(CommandFailed, match="read-only file system"):
        ap.run(request)

    def no_lock(self: Project) -> None:
        raise LockError("held by Ben")

    monkeypatch.setattr(Project, "acquire_lock", no_lock)
    with pytest.raises(CommandFailed, match="cannot take the lock"):
        ap.run(request)


def test_a_step_with_a_deferred_stage_is_not_complete_and_resume_runs_it_again(
    tmp_path, capsys, calibrate, monkeypatch
):
    from types import SimpleNamespace

    ran: list[str] = []

    def batch_like(n_deferred: int):  # noqa: ANN202
        def run(request, *, approvals):  # noqa: ANN001, ANN202
            ran.append(request.report)
            return SimpleNamespace(summary=SimpleNamespace(n_failed=0, n_deferred=n_deferred))

        return run

    (tmp_path / "later.json").write_text("{}", encoding="utf-8")
    later = _step("calibrate", project="exp.tether", report="later.json")
    path = _write(tmp_path, _recipe(_calibrate_step(), later))
    project = tmp_path / "exp.tether"
    _replace_run(monkeypatch, "calibrate", batch_like(1))
    assert main(["run", str(path)]) == 3
    assert "a stage was deferred" in capsys.readouterr().out
    assert [Path(report).name for report in ran] == ["gamma.json"]
    assert [j.stored_state for j in read_jobs(project)] == [JobState.FAILED]
    with pytest.raises(rc.RecipeError, match="no completed job"):
        rc.recipe_from_project(project)

    # Both steps can complete once the first step's deferred stage is available.
    _replace_run(monkeypatch, "calibrate", batch_like(0))
    assert main(["run", str(path), "--resume"]) == 0
    assert [j.stored_state for j in read_jobs(project)] == [JobState.DONE] * 2
    ran.clear()
    assert main(["run", str(path), "--resume"]) == 0
    assert ran == []


@pytest.mark.parametrize(
    "step", [_step("idealize", project="m.tether"), _step("batch", movies=["a.tif"], out_dir="out")]
)
def test_a_recipe_uses_local_sidecar_selection(tmp_path, monkeypatch, capsys, step) -> None:
    from tether.idealize.driver import resolve_sidecar_python
    from tether.services import BatchRequest

    monkeypatch.setenv("TETHER_SIDECAR_PYTHON", sys.executable)
    # Earlier writers included null for an unset interpreter.
    fields = {**step["fields"], "sidecar_python": None}
    (read,) = rc.recipe_from_text(_recipe({**step, "fields": fields}), folder=tmp_path).steps
    assert isinstance(read.request, (IdealizeRequest, BatchRequest))
    assert read.request.sidecar_python is None
    assert resolve_sidecar_python(read.request.sidecar_python) == Path(sys.executable)

    direct = dataclasses.replace(read.request, sidecar_python=sys.executable)
    saved = rc.write_recipe(tmp_path / "saved.json", [direct])
    (saved_step,) = json.loads(saved.read_text(encoding="utf-8"))["steps"]
    assert "sidecar_python" not in saved_step["fields"]
    assert rc.read_recipe(saved).steps[0].request == read.request

    supplied = {**step, "fields": {**fields, "sidecar_python": "local-runtime"}}
    supplied_path = _write(tmp_path, _recipe(supplied))
    assert main(["run", str(supplied_path), "--dry-run"]) == 2
    assert "select the sidecar interpreter locally with TETHER_SIDECAR_PYTHON" in (
        capsys.readouterr().err
    )


def test_resume_uses_existing_project_jobs_when_no_local_checkpoint_exists(
    tmp_path, calibrate
) -> None:
    recipe = rc.read_recipe(_write(tmp_path, _recipe(_calibrate_step())))
    assert "(done; skipped by --resume)" not in "\n".join(rc.plan_recipe(recipe, resume=True))
    project = tmp_path / "exp.tether"
    rc._record(str(project), recipe.steps[0].request, rc.recipe_part(recipe, 1), "done", "")
    assert rc.run_recipe(recipe, resume=True).steps == (rc.StepOutcome(1, "calibrate", "skipped"),)
    project.unlink()
    assert "(done; skipped by --resume)" not in "\n".join(rc.plan_recipe(recipe, resume=True))


def test_resume_without_local_state_cannot_infer_an_earlier_projectless_step(tmp_path, calibrate):
    step = _step("map", source="beads.tif", output="beads.npz")
    recipe = rc.read_recipe(_write(tmp_path, _recipe(step, _calibrate_step())))
    assert "(done; skipped by --resume)" not in "\n".join(rc.plan_recipe(recipe, resume=True))
    project = tmp_path / "exp.tether"
    rc._record(str(project), recipe.steps[1].request, rc.recipe_part(recipe, 2), "done", "")
    with pytest.raises(rc.RecipeError, match="cannot recover step 1 without its local checkpoint"):
        rc.run_recipe(recipe, resume=True)
    assert not rc._checkpoint_path(recipe).exists()


def test_resume_does_not_adopt_done_job_from_an_older_attempt(tmp_path, calibrate):
    recipe = rc.read_recipe(_write(tmp_path, _recipe(_calibrate_step())))
    project = tmp_path / "exp.tether"
    rc._record(
        str(project), recipe.steps[0].request, rc.recipe_part(recipe, 1, "run", "old"), "done", ""
    )
    checkpoint = rc._checkpoint_path(recipe)
    checkpoint.parent.mkdir(parents=True)
    rc._save_checkpoint(checkpoint, rc._Checkpoint(0, "run", "pending"))
    assert "(done; skipped by --resume)" not in "\n".join(rc.plan_recipe(recipe, resume=True))


@pytest.mark.parametrize("checkpoint", ["not JSON", '{"completed": true}'])
def test_resume_refuses_an_invalid_checkpoint(tmp_path, capsys, checkpoint) -> None:
    path = _write(tmp_path, _recipe(_step()))
    checkpoint_path = rc._checkpoint_path(rc.read_recipe(path))
    checkpoint_path.parent.mkdir(parents=True)
    checkpoint_path.write_text(checkpoint, encoding="utf-8")

    assert main(["run", str(path), "--dry-run", "--resume"]) == 2
    assert "the recipe checkpoint is invalid" in capsys.readouterr().err
    assert checkpoint_path.read_text(encoding="utf-8") == checkpoint


def test_resume_reports_an_unreadable_checkpoint(tmp_path, capsys) -> None:
    path = _write(tmp_path, _recipe(_step()))
    rc._checkpoint_path(rc.read_recipe(path)).mkdir(parents=True)
    assert main(["run", str(path), "--dry-run", "--resume"]) == 2
    assert "cannot read the recipe checkpoint" in capsys.readouterr().err


def _files(*folders: Path) -> dict[str, tuple[int, bytes]]:
    """The time and the bytes of each file below ``folders``."""
    files = (p for folder in folders for p in folder.rglob("*") if p.is_file())
    return {str(p): (p.stat().st_mtime_ns, p.read_bytes()) for p in files}


def _refused_resume(path: Path, shown: str, reason: str, capsys, *options: str) -> None:
    capsys.readouterr()
    assert main(["run", str(path), "--resume", *options]) == 2
    captured = capsys.readouterr()
    (line,) = captured.err.splitlines()
    assert line.startswith("tether run: ") and line.endswith(f"{shown}: {reason}")
    assert captured.out == ""


@pytest.mark.parametrize(
    ("name", "content"),
    [
        ("new.tether", b""),
        ("new.tether", b"not a project"),
        # A line break that Windows allows in a file name too.
        ("a\u2028b.tether", b"not a project"),
    ],
    ids=["empty", "text", "line-break"],
)
def test_resume_names_the_project_that_it_cannot_read(tmp_path, capsys, name, content) -> None:
    """The dry run and the run stop with one line, and the dry run writes nothing (#2537)."""
    (tmp_path / "m.tif").write_bytes(b"not a movie")
    project = tmp_path / name
    project.write_bytes(content)
    shown = str(project).replace("\u2028", "\\u2028")
    path = _write(tmp_path, _recipe(_step(movie="m.tif", output=name)))
    with pytest.raises(OSError) as refused:  # noqa: PT011 - the words of HDF5 differ by version
        read_jobs(project)
    state = rc._checkpoint_path(rc.read_recipe(path)).parent

    # With no checkpoint, then with the checkpoint of a run that failed at the project.
    for run_first in (False, True):
        if run_first:
            assert main(["run", str(path)]) == 1
        before = _files(tmp_path, state)
        _refused_resume(path, shown, str(refused.value), capsys, "--dry-run")
        assert _files(tmp_path, state) == before
        assert state.exists() == run_first
    _refused_resume(path, shown, str(refused.value), capsys)
    assert project.read_bytes() == content


def test_resume_names_the_project_that_another_program_holds(
    tmp_path, capsys, monkeypatch, calibrate
) -> None:
    """The recipe has two projects, and only the second one cannot be opened now (#2537)."""
    held = tmp_path / "held.tether"
    Project.create(held)
    second = _step("calibrate", project=held.name, report="gamma.json")
    path = _write(tmp_path, _recipe(_calibrate_step(), second))
    _replace_run(monkeypatch, "calibrate", _fail_on("none"))
    assert main(["run", str(path)]) == 0
    state = rc._checkpoint_path(rc.read_recipe(path)).parent
    reason = "Unable to synchronously open file (unable to lock file)"

    def read(project: str | Path) -> list[jobs.JobRecord]:
        if Path(project) == held:
            raise BlockingIOError(reason)
        return read_jobs(project)

    monkeypatch.setattr(jobs, "read_jobs", read)
    before = _files(tmp_path, state)
    _refused_resume(path, str(held), reason, capsys, "--dry-run")
    assert _files(tmp_path, state) == before
    _refused_resume(path, str(held), reason, capsys)


@pytest.mark.parametrize("fail_at", [0, 1])
def test_run_reports_checkpoint_write_failures(tmp_path, capsys, monkeypatch, fail_at) -> None:
    _make_movie(tmp_path, name="m.tif")
    path = _write(tmp_path, _recipe(_step()))
    save = rc._save_checkpoint

    def fail_write(checkpoint: Path, state: rc._Checkpoint) -> None:
        if state.completed == fail_at:
            raise OSError("checkpoint storage is unavailable")
        save(checkpoint, state)

    monkeypatch.setattr(rc, "_save_checkpoint", fail_write)
    assert main(["run", str(path)]) == (2 if fail_at == 0 else 1)
    result = capsys.readouterr()
    if fail_at == 0:
        assert "cannot start a recipe checkpoint" in result.err
    else:
        assert "cannot record recipe progress" in result.out
    assert (tmp_path / "m.tether").exists() is bool(fail_at)
    monkeypatch.setattr(rc, "_save_checkpoint", save)
    assert main(["run", str(path), "--resume"]) == 0
    expected = "skipped" if fail_at else "done"
    assert f"step 1/1 extract: {expected}" in capsys.readouterr().out
    assert len(read_jobs(tmp_path / "m.tether")) == 1


def _fail_on(name: str):  # noqa: ANN202
    """A calibrate run that fails for the report ``name`` and records what it ran."""
    from tether.services.base import CommandFailed

    ran: list[str] = []

    def run(request, *, approvals):  # noqa: ANN001, ANN202
        ran.append(Path(request.report).name)
        if Path(request.report).name == name:
            raise CommandFailed(f"{name} failed")
        return _CalibrateResult(True)

    run.ran = ran  # type: ignore[attr-defined]
    return run


def test_a_step_that_a_later_run_failed_is_not_complete_for_resume(
    tmp_path, calibrate, monkeypatch
):
    path = _write(tmp_path, _recipe(_calibrate_step()))
    _replace_run(monkeypatch, "calibrate", _fail_on("none"))
    assert main(["run", str(path)]) == 0
    _replace_run(monkeypatch, "calibrate", _fail_on("gamma.json"))
    assert main(["run", str(path)]) == 1  # a new run, not --resume: a new job, failed
    run = _fail_on("none")
    _replace_run(monkeypatch, "calibrate", run)
    assert main(["run", str(path), "--resume"]) == 0
    assert run.ran == ["gamma.json"]  # the latest attempt failed, so it runs again


def test_resume_reruns_later_steps_after_retrying_an_earlier_step(
    tmp_path, calibrate, monkeypatch
) -> None:
    later = _step("calibrate", project="exp.tether", report="later.json")
    path = _write(tmp_path, _recipe(_calibrate_step(), later))
    _replace_run(monkeypatch, "calibrate", _fail_on("none"))
    assert main(["run", str(path)]) == 0

    _replace_run(monkeypatch, "calibrate", _fail_on("gamma.json"))
    assert main(["run", str(path)]) == 1

    retried = _fail_on("none")
    _replace_run(monkeypatch, "calibrate", retried)
    assert main(["run", str(path), "--resume"]) == 0
    assert retried.ran == ["gamma.json", "later.json"]


@dataclasses.dataclass(frozen=True, kw_only=True)
class _SurveyRequest(Request):
    COMMAND: ClassVar[str] = "survey"
    PATH_FIELDS: ClassVar[tuple[str, ...]] = ("report",)

    report: str


def test_a_deferred_step_that_stores_no_job_stops_the_run(tmp_path, calibrate, monkeypatch):
    from types import SimpleNamespace

    deferred = {"n": 1}
    ran: list[str] = []

    def survey(request, **_observers):  # noqa: ANN001, ANN003, ANN202
        ran.append("survey")
        return SimpleNamespace(summary=SimpleNamespace(n_failed=0, n_deferred=deferred["n"]))

    entry = registry.ServiceCommand(
        name="survey",
        request_type=_SurveyRequest,
        result_type=object,
        run=survey,
        summary="a test command that stores no job",
    )
    monkeypatch.setattr(registry, "COMMANDS", (*registry.COMMANDS, entry))
    policy = {"step": "gamma.approve", "rule": "value", "gamma": 1.1, "source": "lab note"}
    first = _calibrate_step(**policy, otherwise="stop")
    survey_step = _step("survey", report="gamma.json")
    path = _write(tmp_path, _recipe(first, survey_step, first))
    project = tmp_path / "exp.tether"
    assert main(["run", str(path)]) == 3
    assert [j.stored_state for j in read_jobs(project)] == [JobState.DONE]  # step 3 not run

    deferred["n"] = 0
    ran.clear()
    assert main(["run", str(path), "--resume"]) == 0
    assert ran == ["survey"]
    assert [j.stored_state for j in read_jobs(project)] == [JobState.DONE] * 2

    # As the first step, it leaves nothing stored, and --resume still runs it again.
    deferred["n"] = 1
    alone = _write(tmp_path, _recipe(survey_step), "alone.json")
    assert main(["run", str(alone)]) == 3
    deferred["n"] = 0
    ran.clear()
    assert main(["run", str(alone), "--resume"]) == 0
    assert ran == ["survey"]


def test_save_as_recipe_writes_the_jobs_in_the_order_they_completed(
    tmp_path, calibrate, monkeypatch
):
    (tmp_path / "b.json").write_text("{}", encoding="utf-8")
    first = _write(tmp_path, _recipe(_calibrate_step()), "a.json.recipe")
    second = _write(
        tmp_path, _recipe(_step("calibrate", project="exp.tether", report="b.json")), "b.recipe"
    )
    _replace_run(monkeypatch, "calibrate", _fail_on("gamma.json"))
    assert main(["run", str(first)]) == 1
    assert main(["run", str(second)]) == 0
    _replace_run(monkeypatch, "calibrate", _fail_on("none"))
    assert main(["run", str(first), "--resume"]) == 0
    reports = [Path(r.report).name for r in rc.recipe_from_project(tmp_path / "exp.tether")]
    assert reports == ["b.json", "gamma.json"]


# --- whether a step fitted a model in this run (#1773) ----------------------------------------

#: The stored model of a fit; only its presence counts.
_MODEL = SimpleNamespace(model_name="vbconhmm")


def _idealize_run(monkeypatch, result) -> list[str]:  # noqa: ANN001
    """Make the ``idealize`` command answer ``result(project)``; return the projects it ran."""
    ran: list[str] = []

    def run(request, **_observers):  # noqa: ANN001, ANN003, ANN202
        ran.append(request.project)
        return result(Path(request.project))

    _replace_run(monkeypatch, "idealize", run)
    return ran


@pytest.mark.parametrize(
    ("result", "fitted"),
    [
        (lambda p: IdealizeResult(p, fitted=_MODEL), True),
        (lambda p: IdealizeResult(p, refits=(ModelRefit("vbconhmm", 4, 1, _MODEL),)), True),
        (lambda p: IdealizeResult(p, refits=(ModelRefit("vbconhmm", 4, 0, None),)), False),
        (lambda p: IdealizeResult(p), False),
    ],
    ids=["fit", "refit", "stale-only-refit-nothing", "no-model"],
)
def test_an_idealize_step_is_fitted_when_it_fitted_or_refit_a_model(
    tmp_path, monkeypatch, result, fitted
) -> None:
    _idealize_run(monkeypatch, result)
    recipe = rc.read_recipe(_write(tmp_path, _recipe(_step("idealize", project="m.tether"))))
    (outcome,) = rc.run_recipe(recipe).steps
    assert outcome.state == "done"
    assert outcome.fitted is fitted


@pytest.mark.parametrize("where", ["checkpoint", "job"])
def test_a_step_that_fitted_stays_fitted_when_recording_it_fails(
    tmp_path, monkeypatch, where
) -> None:
    # The model is saved: the step is failed, so --resume runs it again, but it fitted.
    _idealize_run(monkeypatch, lambda p: IdealizeResult(p, fitted=_MODEL))
    recipe = rc.read_recipe(_write(tmp_path, _recipe(_step("idealize", project="m.tether"))))
    if where == "checkpoint":
        save = rc._save_checkpoint

        def fail_progress(checkpoint: Path, state: rc._Checkpoint) -> None:
            if state.completed == 1:
                raise OSError("checkpoint storage is unavailable")
            save(checkpoint, state)

        monkeypatch.setattr(rc, "_save_checkpoint", fail_progress)
        message = "cannot record recipe progress"
    else:
        Project.create(tmp_path / "m.tether")

        def broken(*_args: object) -> None:
            raise OSError("disk full")

        monkeypatch.setattr(rc, "_record", broken)
        message = "the step ran, but its job could not be stored"
    (outcome,) = rc.run_recipe(recipe).steps
    assert outcome.state == "failed" and message in outcome.message
    assert outcome.fitted


@pytest.mark.parametrize("where", ["command", "job"])
def test_a_step_that_failed_before_it_fitted_is_not_fitted(tmp_path, monkeypatch, where) -> None:
    from tether.services.base import CommandFailed

    def fail(_project: Path) -> IdealizeResult:
        raise CommandFailed("the sidecar stopped")

    def broken(*_args: object) -> None:
        raise OSError("disk full")

    if where == "command":
        ran = _idealize_run(monkeypatch, fail)
    else:  # the job is not stored, so the command never runs
        Project.create(tmp_path / "m.tether")
        ran = _idealize_run(monkeypatch, lambda p: IdealizeResult(p, fitted=_MODEL))
        monkeypatch.setattr(rc, "_queue", broken)
    recipe = rc.read_recipe(_write(tmp_path, _recipe(_step("idealize", project="m.tether"))))
    (outcome,) = rc.run_recipe(recipe).steps
    assert outcome.state == "failed"
    assert not outcome.fitted
    assert len(ran) == (where == "command")


def _batch_result(*statuses: str) -> BatchResult:
    """A ``batch`` result whose movies ended their idealize stage with ``statuses``."""
    from tether.project import batch as batch_mod

    results = [
        batch_mod.MovieResult(
            job=SimpleNamespace(),
            stages={batch_mod.STAGE_IDEALIZE: batch_mod.StageResult(batch_mod.STAGE_IDEALIZE, s)},
        )
        for s in statuses
    ]
    summary = batch_mod.BatchSummary(results=results, policy="fail", idealize_requested=True)
    return BatchResult(summary=summary, log_path=Path("batch-log.jsonl"))


@pytest.mark.parametrize(
    ("statuses", "state", "fitted"),
    [
        (("done",), "done", True),
        (("done", "failed"), "failed", True),
        (("skipped",), "done", False),
        (("deferred",), "done", False),
        (("failed",), "failed", False),
        (("not-requested",), "done", False),
    ],
    ids=["idealized", "idealized-then-failed", "checkpoint-hit", "deferred", "failed", "off"],
)
def test_a_batch_step_is_fitted_when_it_idealized_a_movie(
    tmp_path, monkeypatch, statuses, state, fitted
) -> None:
    result = _batch_result(*statuses)
    _replace_run(monkeypatch, "batch", lambda request, **_observers: result)
    step = _step("batch", movies=["m.tif"], out_dir="out")
    (outcome,) = rc.run_recipe(rc.read_recipe(_write(tmp_path, _recipe(step)))).steps
    assert outcome.state == state
    assert outcome.fitted is fitted


def test_a_step_that_does_not_fit_and_a_skipped_step_are_not_fitted(tmp_path, monkeypatch):
    _idealize_run(monkeypatch, lambda p: IdealizeResult(p, fitted=_MODEL))
    _make_movie(tmp_path, name="m.tif")
    path = _write(tmp_path, _recipe(_step(), _step("idealize", project="m.tether")))
    extract, idealize = rc.run_recipe(rc.read_recipe(path)).steps
    assert (extract.state, extract.fitted) == ("done", False)
    assert (idealize.state, idealize.fitted) == ("done", True)
    skipped = rc.run_recipe(rc.read_recipe(path), resume=True).steps
    assert [(o.state, o.fitted) for o in skipped] == [("skipped", False), ("skipped", False)]


# --- a correction step that a person repaired (#1878) -----------------------------------------


@pytest.fixture
def failed_correction(tmp_path, capsys):
    """A recipe of a pass, its report and a second pass, stopped at a total failure of step 1."""
    project = _factors(tmp_path, alpha=[NAN] * 4, gamma=[NAN] * 4, conditions=["a", "a", "b", "b"])
    other = tmp_path / "other"
    other.mkdir()
    _factors(other, alpha=[0.1] * 2, gamma=[1.1] * 2)
    path = _write(
        tmp_path,
        _recipe(
            _step("correct run", project="f.tether"),
            _step("correct report", project="f.tether", kind="gamma", output="gamma.json"),
            _step("correct run", project="other/f.tether"),
        ),
    )
    assert main(["run", str(path)]) == 1
    assert "no molecule carries a correction" in capsys.readouterr().out
    return path, project


def _override(project: Path, condition: str) -> None:
    values = ["--gamma", "1.2", "--alpha", "0.1", "--source", "calibration 7"]
    assert main(["correct", "override", str(project), condition, *values]) == 0


def test_resume_goes_on_past_a_correction_step_that_an_override_repaired(
    tmp_path, capsys, failed_correction
) -> None:
    path, project = failed_correction
    _override(project, "a")
    capsys.readouterr()
    # One condition has still failed, so the step runs again, and the store refuses the pass.
    assert main(["run", str(path), "--resume"]) == 1
    assert "step 1/3 correct run: failed" in capsys.readouterr().out

    _override(project, "b")
    before = hashlib.sha256(project.read_bytes()).hexdigest()
    capsys.readouterr()
    assert main(["run", str(path), "--resume", "--dry-run"]) == 0
    plan = capsys.readouterr().out
    assert "step 1/3: tether correct run (done; skipped by --resume)\n  not run again: " in plan
    assert "step 2/3: tether correct report\n" in plan

    assert main(["run", str(path), "--resume"]) == 0
    first, second, third = capsys.readouterr().out.splitlines()
    named = "not run again: the manual α and γ (source: 'calibration 7'), stored by "
    assert first.startswith(f"step 1/3 correct run: skipped: {named}")
    assert second == "step 2/3 correct report: done"
    assert third == "step 3/3 correct run: done"
    assert hashlib.sha256(project.read_bytes()).hexdigest() == before
    (job,) = read_jobs(project)
    assert job.state is JobState.FAILED  # the record of the attempt stays as it was

    # The later steps are done, and a resume does not run them again.
    assert main(["run", str(path), "--resume"]) == 0
    assert "done" not in capsys.readouterr().out


def test_a_repaired_correction_step_is_recovered_without_the_local_checkpoint(
    capsys, failed_correction
) -> None:
    path, project = failed_correction
    _override(project, "a")
    _override(project, "b")
    rc._checkpoint_path(rc.read_recipe(path)).unlink()
    capsys.readouterr()
    assert main(["run", str(path), "--resume"]) == 0
    assert "step 1/3 correct run: skipped: not run again" in capsys.readouterr().out


def test_a_correction_step_runs_again_without_a_repair_by_a_person_after_it(
    tmp_path, capsys, failed_correction, monkeypatch
) -> None:
    from tether.project import correction_states as cs

    path, project = failed_correction
    first = "step 1/3 correct run: "
    # The project still records the failure.
    assert main(["run", str(path), "--resume"]) == 1
    assert first + "failed" in capsys.readouterr().out

    # No failure is recorded, and the override is a policy's, or older than the attempt.
    _override(project, "a")
    _override(project, "b")
    recipe = rc.read_recipe(path)
    run_id = json.loads(rc._checkpoint_path(recipe).read_text(encoding="utf-8"))["run_id"]
    assert rc._person_repair(recipe, recipe.steps[0], run_id) is not None
    assert rc._person_repair(recipe, recipe.steps[0], "another run") is None
    assert rc._person_repair(recipe, recipe.steps[1], run_id) is None
    records = cs.read_correction_transitions(project)
    for change in (
        {"actor": cs.Actor.policy("a rule")},
        {"timestamp": "2026-01-01T00:00:00.000000+00:00"},
    ):
        changed = [dataclasses.replace(r, **change) for r in records]
        with monkeypatch.context() as patch:
            patch.setattr(cs, "read_correction_transitions", lambda *_a, _c=changed: _c)
            assert rc._person_repair(recipe, recipe.steps[0], run_id) is None

    # A new run is not a resume: its pass runs, and the store refuses the manual factors.
    capsys.readouterr()
    assert main(["run", str(path)]) == 1
    assert "carry a manual α or γ" in capsys.readouterr().out
    # The override is older than that attempt, so a resume runs the step again.
    assert main(["run", str(path), "--resume"]) == 1
    assert first + "failed" in capsys.readouterr().out


def test_an_approval_of_the_factors_completes_a_failed_correction_step(tmp_path, capsys) -> None:
    from test_cli_correct import REF, _gamma_review
    from tether.project import lock

    project = _gamma_review(tmp_path)
    path = _write(tmp_path, _recipe(_step("correct run", project="p.tether")))
    bt = ["correct", "bleedthrough", str(project), "cond-a", "--alpha", "0.1"]
    run = registry.command("correct run").run

    def locked(request):  # noqa: ANN001, ANN202 - another writer takes the lock before the pass
        me = lock.local_identity()
        other = lock.LockIdentity(host=f"{me.host}-OTHER", user="alice", pid=1234)
        held = lock.acquire(request.project, identity=other)
        try:
            return run(request)
        finally:
            lock.release(request.project, held)

    with pytest.MonkeyPatch.context() as patch:
        _replace_run(patch, "correct run", locked)
        assert main(["run", str(path)]) == 1
    # A confirmed α approves no factor version, so the step would still run again.
    assert main([*bt, "--source", "donor-only-sample", "--reference", REF]) == 0
    capsys.readouterr()
    assert main(["run", str(path), "--resume", "--dry-run"]) == 0
    assert "skipped by --resume" not in capsys.readouterr().out

    assert main(["correct", "approve", str(project), "--by", "Ana"]) == 0
    capsys.readouterr()
    assert main(["run", str(path), "--resume"]) == 0
    out = capsys.readouterr().out
    assert "skipped: not run again: the approval of correction version 1, stored by Ana at" in out


# --- a correction step that withheld a factor of some molecules (#2654) -------------------------


def _withheld(tmp_path: Path, factor: list[float], conditions: list[str]) -> tuple[Path, Path]:
    """A recipe of a pass and its report, and the project: ``factor`` is the α of each molecule."""
    gamma = [1.1 if a == a else NAN for a in factor]
    project = _factors(tmp_path, alpha=factor, gamma=gamma, conditions=conditions)
    pass_ = _step("correct run", project="f.tether")
    report = _step("correct report", project="f.tether", kind="gamma", output="gamma.json")
    return _write(tmp_path, _recipe(pass_, report)), project


def _methods(project: Path) -> list[str]:
    with h5py.File(project, "r") as f:
        return [m.decode() for m in f["molecules"]["table"]["correction_method"]]


def test_a_withheld_factor_stops_the_recipe_until_its_condition_is_corrected(
    tmp_path, capsys
) -> None:
    path, project = _withheld(tmp_path, [0.1, 0.1, NAN, NAN], ["a", "a", "b", "b"])
    alone = tmp_path / "alone.tether"
    shutil.copyfile(project, alone)
    assert main(["correct", "run", str(alone)]) == 3
    line = capsys.readouterr().err

    assert main(["run", str(path)]) == 1
    out, err = capsys.readouterr()
    reason = "corrections unavailable for b: 2 molecule(s) stay at apparent E"
    assert out == f"step 1/2 correct run: failed: {reason}\n"
    assert line.startswith("tether correct run: corrections unavailable for b: a factor was")
    assert err.startswith(line + "tether run: a step failed;")
    assert not (tmp_path / "gamma.json").exists()  # no later step ran
    # The work on the other condition is kept.
    unavailable = "apparent-E (corrections unavailable)"
    assert _methods(project) == ["corrected"] * 2 + [unavailable] * 2
    (job,) = read_jobs(project)
    assert (job.state, job.error) == (JobState.FAILED, f"_StepFailed: {reason}")

    assert main(["run", str(path), "--resume"]) == 1
    assert capsys.readouterr().err.startswith(line)

    _override(project, "b")
    before = hashlib.sha256(project.read_bytes()).hexdigest()
    capsys.readouterr()
    assert main(["run", str(path), "--resume"]) == 0
    first, second = capsys.readouterr().out.splitlines()
    assert first.startswith("step 1/2 correct run: skipped: not run again: the manual α and γ")
    assert second == "step 2/2 correct report: done"
    assert hashlib.sha256(project.read_bytes()).hexdigest() == before
    assert _methods(project) == ["corrected"] * 2 + ["manual"] * 2


def test_an_override_does_not_pass_over_another_condition_with_a_withheld_factor(
    tmp_path, capsys
) -> None:
    # One molecule of "c" is corrected, so the project names no failure after the override of "b".
    path, project = _withheld(tmp_path, [0.1, NAN, 0.1, NAN], ["a", "b", "c", "c"])
    assert main(["run", str(path)]) == 1
    assert "corrections unavailable for b, c: 2 molecule(s)" in capsys.readouterr().out
    _override(project, "b")
    assert correction_failure(project) is None
    capsys.readouterr()
    assert main(["run", str(path), "--resume"]) == 1
    assert capsys.readouterr().out.startswith("step 1/2 correct run: failed: ")
    assert not (tmp_path / "gamma.json").exists()


def test_new_evidence_for_the_condition_lets_the_step_run_to_its_end(tmp_path, capsys) -> None:
    path, project = _withheld(tmp_path, [0.1, NAN], ["a", "b"])
    assert main(["run", str(path)]) == 1
    with h5py.File(project, "r+") as f:  # as a pass that reads a donor-only sample leaves it
        table = f["molecules"]["table"][:]
        table["alpha"], table["gamma"] = 0.1, 1.1
        f["molecules"]["table"][:] = table
    capsys.readouterr()
    assert main(["run", str(path), "--resume"]) == 0
    assert capsys.readouterr().out.startswith("step 1/2 correct run: done\n")
    assert _methods(project) == ["corrected"] * 2


def test_an_approval_completes_the_step_only_when_its_version_is_applied(tmp_path, capsys) -> None:
    from test_cli_correct import REF, A, B, _gamma_review

    project = _gamma_review(tmp_path, [A] * 12 + [B] * 12)
    path = _write(tmp_path, _recipe(_step("correct run", project="p.tether")))
    with h5py.File(project, "r+") as f:
        found = f["molecules"]["table"][:]
        table = found.copy()
        table["alpha"][12:] = table["gamma"][12:] = NAN
        f["molecules"]["table"][:] = table
    assert main(["run", str(path)]) == 1
    with h5py.File(project, "r+") as f:  # new evidence gives the factors of the other condition
        table = f["molecules"]["table"][:]
        table["alpha"], table["gamma"] = found["alpha"], found["gamma"]
        f["molecules"]["table"][:] = table
    for condition in (A, B):
        bt = ["correct", "bleedthrough", str(project), condition, "--alpha", "0.1"]
        assert main([*bt, "--source", "donor-only-sample", "--reference", REF]) == 0
    assert main(["correct", "approve", str(project), "--by", "Ana"]) == 0
    assert correction_failure(project) is None
    capsys.readouterr()
    # The molecules of the other condition are still at apparent E.
    assert main(["run", str(path), "--resume"]) == 1
    assert "approved factors are applied by the step" in capsys.readouterr().out

    assert main(["correct", "apply", str(project), "--by", "Ana"]) == 0
    capsys.readouterr()
    assert main(["run", str(path), "--resume"]) == 0
    assert "not run again: the applied correction version 1, stored by Ana" in (
        capsys.readouterr().out
    )


def test_apparent_e_by_choice_is_no_failure_of_a_step(tmp_path) -> None:
    _, project = _withheld(tmp_path, [0.1, NAN], ["a", "b"])
    step = _step("correct run", project="f.tether", apparent_e_only=True)
    assert main(["run", str(_write(tmp_path, _recipe(step)))]) == 0
    assert set(_methods(project)) == {"apparent-E (user toggle)"}


# --- the empty file of a killed publish (#2487) -----------------------------------------------

#: A step of each command that creates the project ``new.tether`` from the movie ``m.tif``.
_CREATING_STEPS = {
    "extract": _step(movie="m.tif", output="new.tether"),
    "import": _step("import", movies=["m.tif"], into="new.tether"),
    "batch": _step("batch", movies=["m.tif"], into="new.tether", idealize=False),
}


def _entry(project: Path) -> tuple[bytes, bytes | None]:
    return project.read_bytes(), _lock_bytes(project)


@pytest.mark.parametrize("command", _CREATING_STEPS)
def test_a_step_creates_the_project_that_a_killed_publish_left_empty(
    tmp_path, capsys, command
) -> None:
    """The empty file is no project, so the step stores its job in the project it creates."""
    project = _killed_publish(tmp_path)
    _make_movie(tmp_path, name="m.tif")
    path = _write(tmp_path, _recipe(_CREATING_STEPS[command]))

    assert main(["run", str(path)]) == 0, capsys.readouterr().out

    (job,) = read_jobs(project)
    assert job.command == command and job.state is JobState.DONE
    assert _lock_bytes(project) is None


@pytest.mark.parametrize("command", _CREATING_STEPS)
def test_a_step_that_fails_beside_a_killed_publish_gives_the_error_of_its_command(
    tmp_path, command
) -> None:
    """The step fails as it does with no file at the output, and leaves the empty file."""
    (tmp_path / "m.tif").write_bytes(b"not a movie")
    recipe = rc.read_recipe(_write(tmp_path, _recipe(_CREATING_STEPS[command])))
    (absent,) = rc.run_recipe(recipe).steps
    assert absent.state == "failed" and "job" not in absent.message
    project = _killed_publish(tmp_path)
    left = _entry(project)

    assert rc.run_recipe(recipe).steps == (absent,)
    assert _entry(project) == left


def test_resume_runs_a_step_that_a_killed_publish_stopped(tmp_path, capsys) -> None:
    """The line that a failed run prints works while the empty file is still there."""
    (tmp_path / "m.tif").write_bytes(b"not a movie")
    path = _write(tmp_path, _recipe(_CREATING_STEPS["extract"]))
    project = _killed_publish(tmp_path)
    left = _entry(project)
    assert main(["run", str(path)]) == 1
    _make_movie(tmp_path, name="m.tif")

    assert main(["run", str(path), "--dry-run", "--resume"]) == 0
    assert _entry(project) == left
    assert main(["run", str(path), "--resume"]) == 0, capsys.readouterr().out
    (job,) = read_jobs(project)
    assert job.state is JobState.DONE


def test_the_steps_that_create_a_project_are_the_commands_with_an_output_project() -> None:
    fields = {e.name: e.request_type.PROJECT_FIELD for e in registry.COMMANDS}
    creating = {name for name, field in fields.items() if field not in (None, "project")}
    assert creating == set(_CREATING_STEPS) == rc._CREATES_PROJECT


@pytest.mark.parametrize(
    "step",
    [
        _step("map", source="beads.tif", output="beads.npz", project="new.tether"),
        _step("idealize", project="new.tether"),
    ],
    ids=["map", "idealize"],
)
def test_a_step_that_needs_a_project_does_not_run_beside_a_killed_publish(
    tmp_path, capsys, step
) -> None:
    """Its command cannot create the project, so it fails before it writes anything."""
    _write_beads(tmp_path / "beads.tif")
    path = _write(tmp_path, _recipe(step))
    project = _killed_publish(tmp_path)
    left, names = _entry(project), sorted(os.listdir(tmp_path))

    for resume in ([], ["--resume"]):
        assert main(["run", str(path), *resume]) == 1
        assert "cannot store the job of the step" in capsys.readouterr().out
        assert _entry(project) == left
        assert sorted(os.listdir(tmp_path)) == names


@pytest.mark.parametrize("case", _NOT_ABANDONED)
def test_a_step_still_fails_at_any_other_entry_and_leaves_it(tmp_path, capsys, case) -> None:
    _make_movie(tmp_path, name="m.tif")
    path = _write(tmp_path, _recipe(_CREATING_STEPS["extract"]))
    with _not_an_abandoned_reservation(case, tmp_path) as project:
        before = _entry(project)
        assert main(["run", str(path)]) == 1
        assert "cannot store the job of the step" in capsys.readouterr().out
        assert _entry(project) == before
