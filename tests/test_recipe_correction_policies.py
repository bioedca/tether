# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""The steps of a recipe that confirm the correction factors with a policy (#2658, ADR-0102 §3).

``correct bleedthrough`` reaches the approval step ``alpha.confirm`` once for each condition.
Headless; runs in the base CI matrix.
"""

from __future__ import annotations

import functools
import hashlib
import json
import shlex
import shutil
from pathlib import Path

import h5py
import numpy as np
import pytest

pytest.importorskip("matplotlib")

from test_cli_correct import NAN, _factors, _send, _store  # noqa: E402, PLC2701
from test_correction_versions import A, B, _conditions  # noqa: E402, PLC2701
from test_project_gamma import _gamma_store  # noqa: E402, PLC2701
from test_recipe import _methods, _override, _recipe, _step, _write  # noqa: E402, PLC2701
from tether import cli  # noqa: E402
from tether.cli import EXIT_APPROVAL_NEEDED, main  # noqa: E402
from tether.project import approvals  # noqa: E402
from tether.project import correction_states as cs  # noqa: E402
from tether.project import correction_versions as cv  # noqa: E402
from tether.project import leakage_factors as lf  # noqa: E402
from tether.project.conditions import ConditionKey, rekey_condition  # noqa: E402
from tether.project.core import Project  # noqa: E402
from tether.project.correct import (  # noqa: E402
    METHOD_APPARENT_TOGGLE,
    METHOD_CORRECTED,
    METHOD_MANUAL,
    compute_corrected_fret,
)
from tether.project.gamma import compute_gamma  # noqa: E402
from tether.project.leakage import compute_leakage_alpha  # noqa: E402
from tether.services import recipe as rc  # noqa: E402
from tether.services.correction_evidence import bleedthrough_evidence  # noqa: E402


@pytest.fixture(scope="module")
def corrected(tmp_path_factory) -> Path:
    """Ten molecules in each of two conditions, after the passes that ``tether batch`` runs."""
    path = tmp_path_factory.mktemp("corrected") / "exp.tether"
    _gamma_store(path, n_mol=20, gamma_true=1.2, alpha=0.1)
    _conditions(path, [A] * 10 + [B] * 10)
    compute_leakage_alpha(path)
    compute_gamma(path)
    compute_corrected_fret(path)
    return path


@pytest.fixture
def project(corrected, tmp_path) -> Path:
    return Path(shutil.copyfile(corrected, tmp_path / "exp.tether"))


def _alpha(rule: str = "estimate", otherwise: str = "stop", **values: object) -> dict:
    values = values or {"min_qualifying_traces": 5}
    return {"step": "alpha.confirm", "rule": rule, "otherwise": otherwise, **values}


def _bleedthrough(policy: dict | None = None, **fields: object) -> dict:
    step = _step("correct bleedthrough", project="exp.tether", **fields)
    return step if policy is None else {**step, "policy": policy}


def _few(otherwise: str) -> dict:
    """A policy that approves no condition of ``project``."""
    return _alpha("estimate", otherwise, min_qualifying_traces=99)


def _approved(project: Path) -> list[tuple[str, str, str]]:
    return [(a.step, a.subject, a.by) for a in approvals.read_approvals(project)]


def _posix_quotes(monkeypatch) -> None:
    """Print the commands in the quotes that ``shlex`` reads, on Windows too."""
    quote = functools.partial(cli._command_line, windows=False)
    monkeypatch.setattr(cli, "_command_line", quote)


def _approve_line(err: str) -> list[str]:
    (line,) = [x for x in err.splitlines() if x.startswith("  approve:  ")]
    return shlex.split(line.removeprefix("  approve:  "))


# --- the stop ---------------------------------------------------------------------------------


def test_with_no_policy_the_run_stops_before_each_condition_until_a_person_confirms(
    tmp_path, capsys, project, monkeypatch
) -> None:
    _posix_quotes(monkeypatch)
    report = _step("correct report", project="exp.tether", kind="gamma", output="g.json")
    path = _write(tmp_path, _recipe(report, _bleedthrough(), report))
    recipe = rc.read_recipe(path)
    estimates = {c.condition_id: c.estimate for c in bleedthrough_evidence(project).conditions}

    assert main(["run", str(path)]) == EXIT_APPROVAL_NEEDED
    err = capsys.readouterr().err
    assert f"stopped at approval step 'alpha.confirm' for '{A}': the recipe has no policy" in err
    (evidence,) = [x.split(": ", 1)[1] for x in err.splitlines() if "  evidence: " in x]
    shown = json.loads(Path(evidence).read_text(encoding="utf-8"))
    assert shown["report"] == "bleedthrough" and Path(evidence).with_suffix(".png").is_file()
    assert f"  continue: tether run {shlex.quote(str(path))} --resume" in err
    words = _approve_line(err)
    assert words[:5] == ["tether", "correct", "bleedthrough", str(project), A]
    assert f"--alpha={estimates[A]!r}" in words
    assert _approved(project) == []

    # An approval that names no α confirms none, so the run stops there again.
    alone = ["approve", str(project), "alpha.confirm", "--subject", A, "--report", evidence]
    assert main([*alone, "--by", "Ana"]) == 0
    first = (tmp_path / "g.json").stat().st_mtime_ns
    assert main(["run", str(path), "--resume"]) == EXIT_APPROVAL_NEEDED
    assert f"for '{A}'" in capsys.readouterr().err

    assert main([*words[1:], "--by", "Ana"]) == 0
    capsys.readouterr()
    assert main(["run", str(path), "--resume"]) == EXIT_APPROVAL_NEEDED
    out, err = capsys.readouterr()
    assert "step 1/3 correct report: skipped" in out
    assert f"for '{B}'" in err and f"for '{A}'" not in err
    assert (tmp_path / "g.json").stat().st_mtime_ns == first
    assert main([*_approve_line(err)[1:], "--by", "Ana"]) == 0
    assert main(["run", str(path), "--resume"]) == 0

    factors = lf.current_leakage_factors(project)
    assert {c: (f.alpha, f.source) for c, f in factors.items()} == {
        c: (estimates[c], "estimated") for c in (A, B)
    }
    for subject in (A, B):  # the person's record names the recipe that stopped (ADR-0102 §4)
        found = approvals.find_approval(project, "alpha.confirm", subject)
        assert (found.by, found.actor, found.recipe_sha256) == ("person", "Ana", recipe.sha256)


def test_the_printed_command_runs_for_any_condition_name(
    tmp_path, capsys, corrected, monkeypatch
) -> None:
    _posix_quotes(monkeypatch)
    project = Path(shutil.copyfile(corrected, tmp_path / "exp.tether"))
    _conditions(project, [""] * 10 + ["-a b"] * 10)
    compute_leakage_alpha(project)
    path = _write(tmp_path, _recipe(_bleedthrough()))
    for _ in range(2):
        assert main(["run", str(path), "--resume"]) == EXIT_APPROVAL_NEEDED
        assert main(_approve_line(capsys.readouterr().err)[1:]) == 0
    assert main(["run", str(path), "--resume"]) == 0
    assert list(lf.current_leakage_factors(project)) == ["", "-a b"]


def test_the_stop_of_a_condition_with_no_estimate_says_what_to_write(
    tmp_path, capsys, project
) -> None:
    with h5py.File(project, "r+") as f:
        del f["settings"]["leakage"]
    path = _write(tmp_path, _recipe(_bleedthrough(_alpha())))
    assert main(["run", str(path)]) == EXIT_APPROVAL_NEEDED
    err = capsys.readouterr().err
    assert "the project holds no estimate of α for it" in err
    assert "--alpha=ALPHA --source=SOURCE --reference=REFERENCE" in err


# --- the rules --------------------------------------------------------------------------------


def test_the_estimate_rule_records_the_policy_the_recipe_and_the_report(tmp_path, project) -> None:
    by_hand = Path(shutil.copyfile(project, tmp_path / "hand.tether"))
    path = _write(tmp_path, _recipe(_bleedthrough(_alpha())))
    recipe = rc.read_recipe(path)
    before = _methods(project)
    assert main(["run", str(path)]) == 0

    stored = approvals.read_approvals(project)
    assert [(a.step, a.subject) for a in stored] == [("alpha.confirm", A), ("alpha.confirm", B)]
    for approval in stored:
        assert (approval.by, approval.actor) == ("policy", recipe.steps[0].policy.text)
        assert (approval.recipe_sha256, approval.recipe_version) == (recipe.sha256, 1)
        (name,) = [n for n in approval.report if n.endswith(".json")]
        evidence = tmp_path / "exp-reports" / name
        assert approval.report[name] == hashlib.sha256(evidence.read_bytes()).hexdigest()
        decision = json.loads(evidence.read_text(encoding="utf-8"))["decision"]
        assert decision["factors"][0]["condition_id"] == approval.subject
    assert _methods(project) == before

    for c in bleedthrough_evidence(by_hand).conditions:
        reference = f"the leakage pass of this project, {c.n_qualifying} qualifying molecule(s)"
        words = ["--alpha", repr(c.estimate), "--source", "estimated", "--reference", reference]
        assert main(["correct", "bleedthrough", str(by_hand), c.condition_id, *words]) == 0
    ours, theirs = (lf.current_leakage_factors(p) for p in (project, by_hand))
    for condition in (A, B):
        mine, other = ours[condition], theirs[condition]
        assert (mine.alpha, mine.source, mine.reference) == (
            other.alpha,
            other.source,
            other.reference,
        )
        assert mine.set_by == mine.confirmed_by == cv.Actor.policy(recipe.steps[0].policy.text)

    # A new run keeps what is confirmed, and writes no second approval.
    assert main(["run", str(path)]) == 0
    assert approvals.read_approvals(project) == stored


def test_the_value_rule_confirms_the_given_factor_of_the_named_condition(
    tmp_path, capsys, project
) -> None:
    policy = _alpha("value", alpha=0.07, source="donor-only sample, donly.tether")
    path = _write(tmp_path, _recipe(_bleedthrough(policy)))
    assert main(["run", str(path)]) == 1  # one α is not a factor of two conditions
    assert "name the condition of that α" in capsys.readouterr().out
    assert _approved(project) == []

    assert main(["run", str(_write(tmp_path, _recipe(_bleedthrough(policy, condition=A))))]) == 0
    factors = lf.current_leakage_factors(project)
    assert list(factors) == [A]
    assert (factors[A].alpha, factors[A].source) == (0.07, "manual")
    assert factors[A].reference == "donor-only sample, donly.tether"
    assert _approved(project) == [("alpha.confirm", A, "policy")]


def test_a_new_run_sends_the_confirmation_event_that_failed(tmp_path, monkeypatch) -> None:
    project = tmp_path / "exp.tether"
    _store(project, [A, A])
    _send(project, "finish initial curation")
    policy = _alpha("value", alpha=0.07, source="donor-only sample, donly.tether")
    path = _write(tmp_path, _recipe(_bleedthrough(policy)))

    def no_space(*_args, **_kwargs):
        raise OSError("no space left on device")

    with monkeypatch.context() as failing:
        failing.setattr(cs, "send_event", no_space)
        assert main(["run", str(path)]) == 1
    stored = approvals.read_approvals(project)
    assert len(stored) == 1  # the factor is confirmed, and its event is missing
    assert cs.read_correction_state(project).state.value == "BLEEDTHROUGH_REQUIRED"
    assert main(["run", str(path)]) == 0
    status = cs.read_correction_state(project)
    assert status.state.value == "GAMMA_REVIEW"
    assert status.last.actor == cs.Actor.policy(rc.read_recipe(path).steps[0].policy.text)
    assert approvals.read_approvals(project) == stored


@pytest.mark.parametrize(
    ("policy", "why"),
    [
        (_few("stop"), "the rule needs 99"),
        (_alpha("value", "stop", alpha=0.9, source="a typing error"), "outside the valid range"),
    ],
)
def test_otherwise_stop_stops_for_a_person_with_the_reason(
    tmp_path, capsys, project, policy, why
) -> None:
    path = _write(tmp_path, _recipe(_bleedthrough(policy, condition=A)))
    assert main(["run", str(path)]) == EXIT_APPROVAL_NEEDED
    err = capsys.readouterr().err
    assert f"stopped at approval step 'alpha.confirm' for '{A}': " in err and why in err
    assert "  evidence: " in err and "  continue: " in err
    assert _approved(project) == []


def test_otherwise_fail_goes_on_with_the_other_conditions_and_fails_the_step(
    tmp_path, capsys, project
) -> None:
    with h5py.File(project, "r+") as f:
        stamp = f["settings"]["leakage"].attrs
        entries = json.loads(stamp["conditions"])
        entries[0]["n_qualifying"] = 2
        stamp["conditions"] = json.dumps(entries)
    path = _write(tmp_path, _recipe(_bleedthrough(_alpha(otherwise="fail"))))
    assert main(["run", str(path)]) == 1
    out = capsys.readouterr().out
    assert f"(alpha.confirm otherwise: fail): {A}: its α was estimated from 2 molecule(s)" in out
    assert _approved(project) == [("alpha.confirm", B, "policy")]
    assert len(list((tmp_path / "exp-reports").glob("*.json"))) == 1


def test_otherwise_apparent_keeps_only_that_condition_in_apparent_e(
    tmp_path, capsys, project
) -> None:
    def table() -> np.ndarray:
        with h5py.File(project, "r") as f:
            return f["molecules"]["table"][()]

    def records() -> dict[str, dict]:
        with h5py.File(project, "r") as f:
            stamp = f["settings"]["correction"].attrs
            return {c["condition_id"]: c for c in json.loads(stamp["conditions"])}

    before, entries = table(), records()
    path = _write(tmp_path, _recipe(_bleedthrough(_few("apparent"), condition=B)))
    assert main(["run", str(path)]) == 0
    assert f"{B} stays in apparent E, by the policy of the recipe: " in capsys.readouterr().err
    assert _approved(project) == []  # a policy that does not approve records no approval
    assert _methods(project) == [METHOD_CORRECTED] * 10 + [METHOD_APPARENT_TOGGLE] * 10
    after = table()
    for name in ("alpha", "gamma"):  # the factors stay
        np.testing.assert_array_equal(after[name], before[name])
    assert records()[A] == entries[A]
    assert {k: records()[B][k] for k in ("n_corrected", "n_apparent")} == {
        "n_corrected": 0,
        "n_apparent": 10,
    }
    digest = hashlib.sha256(project.read_bytes()).hexdigest()
    handle = Project.open(project)
    handle.acquire_lock()
    assert cv.keep_condition_apparent(handle, B) == 0  # a second choice writes nothing
    handle.release_lock()
    assert hashlib.sha256(project.read_bytes()).hexdigest() == digest


def test_apparent_e_by_choice_repairs_its_own_condition_only(tmp_path) -> None:
    """The resume rule of a ``correct run`` that withheld a factor (#2654)."""
    conditions = ["a", "a", "b", "b", "c", "c"]
    factor = [NAN] * 6
    project = _factors(tmp_path, alpha=factor, gamma=factor, conditions=conditions)
    path = _write(tmp_path, _recipe(_step("correct run", project="f.tether")))
    assert main(["run", str(path)]) == 1

    _override(project, "a")
    handle = Project.open(project)
    handle.acquire_lock()
    assert cv.keep_condition_apparent(handle, "b") == 2
    handle.release_lock()
    # The choice for b is no repair of c, so the step runs again.
    assert main(["run", str(path), "--resume"]) == 1
    _override(project, "c")
    assert main(["run", str(path), "--resume"]) == 0
    assert _methods(project)[2:4] == [METHOD_APPARENT_TOGGLE] * 2


def test_apparent_e_is_refused_while_the_condition_has_a_factor_by_hand(
    tmp_path, capsys, project
) -> None:
    """``correct run`` is refused there too: both would lose the source of the factor."""

    def corrections() -> tuple[list[bytes], str]:
        with h5py.File(project, "r") as f:
            table, stamp = f["molecules"]["table"][()], f["settings"]["correction"].attrs
            return table["correction_method"].tolist(), str(dict(stamp))

    compute_corrected_fret(project, gamma_override=1.7, condition_id=B)
    assert set(_methods(project)[10:]) == {METHOD_MANUAL}
    before = corrections()
    path = _write(tmp_path, _recipe(_bleedthrough(_few("apparent"), condition=B)))
    assert main(["run", str(path)]) == 1
    assert f"10 molecule(s) of '{B}' carry a manual α or γ" in capsys.readouterr().out
    assert corrections() == before


@pytest.mark.parametrize("change", ["merge", "re-key back", "new molecules"])
def test_an_estimate_of_other_molecules_is_not_confirmed(tmp_path, capsys, project, change) -> None:
    key = ConditionKey("c")
    with h5py.File(project, "r+") as f:
        table = f["molecules"]["table"][()]
        table["condition_id"][9:] = key.condition_id()
        if change == "new molecules":  # the pass reads one molecule less
            table["frame_range"][19] = (0, 0)
        f["molecules"]["table"][:] = table
    compute_leakage_alpha(project)
    if change == "merge":
        rekey_condition(project, A, key, confirm=True)
    elif change == "re-key back":
        other = ConditionKey("d")
        rekey_condition(project, key.condition_id(), other)
        rekey_condition(project, other.condition_id(), key)
    else:
        with h5py.File(project, "r+") as f:
            table = f["molecules"]["table"][()]
            table["frame_range"][19] = table["frame_range"][18]
            f["molecules"]["table"][:] = table
    step = _bleedthrough(_alpha(), condition=key.condition_id())
    path = _write(tmp_path, _recipe(step))
    assert main(["run", str(path)]) == EXIT_APPROVAL_NEEDED
    assert "its molecules changed after the leakage pass" in capsys.readouterr().err
    assert _approved(project) == []

    compute_leakage_alpha(project)
    assert main(["run", str(path), "--resume"]) == 0
    assert _approved(project) == [("alpha.confirm", key.condition_id(), "policy")]


# --- the recipe check -------------------------------------------------------------------------


@pytest.mark.parametrize(
    "fields",
    [
        {"alpha": 0.1},
        {"source": "manual"},
        {"reference": "a sample"},
        {"report": "r.json"},
        {"confirm": False},
        {"by": "Ana"},
    ],
)
def test_a_recipe_gives_no_factor_for_a_person(tmp_path, project, fields) -> None:
    path = _write(tmp_path, _recipe(_bleedthrough(_alpha(), **fields)))
    with pytest.raises(rc.RecipeError, match=f"for a person: remove {next(iter(fields))}, "):
        rc.read_recipe(path)


@pytest.mark.parametrize("missing", ["min_qualifying_traces", "otherwise"])
def test_a_policy_with_a_missing_value_is_refused_before_the_run(
    tmp_path, capsys, project, missing
) -> None:
    policy = _alpha()
    del policy[missing]
    first = _step("correct run", project="exp.tether")
    path = _write(tmp_path, _recipe(first, _bleedthrough(policy)))
    digest = hashlib.sha256(project.read_bytes()).hexdigest()
    assert main(["run", str(path)]) == 2
    assert f"must state every value; missing: {missing}" in capsys.readouterr().err
    assert hashlib.sha256(project.read_bytes()).hexdigest() == digest


def test_a_step_that_is_saved_as_a_recipe_can_be_read_again(tmp_path, project) -> None:
    assert main(["run", str(_write(tmp_path, _recipe(_bleedthrough(_alpha()))))]) == 0
    saved = rc.write_recipe(tmp_path / "saved.json", rc.recipe_from_project(project))
    (step,) = rc.read_recipe(saved).steps
    assert step.request.COMMAND == "correct bleedthrough" and step.policy is None


def test_the_command_alone_needs_the_condition_and_the_factor(project) -> None:
    from tether.services import RequestRefused, run
    from tether.services.correction_commands import CorrectBleedthroughRequest

    with pytest.raises(RequestRefused, match="needs its condition and its α"):
        run(CorrectBleedthroughRequest(project=str(project)))
