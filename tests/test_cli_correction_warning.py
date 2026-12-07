# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""The apparent-E warning of the commands that analyze apparent E (#933).

``tether idealize``, ``tether batch`` when it idealizes, ``tether export table`` and
``tether run`` when a step idealizes all read apparent E: none applies the leakage factor α
or γ. Each prints the warning that the Analyze section shows
([`tether.services.notices.apparent_e_warning`][]) on stderr, and leaves stdout and the exit
code as they were. A command that analyzes no E prints none. The stores come from
``tests/_analysis_store.py``; nothing here is a scientific oracle.
"""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

pytest.importorskip("h5py")

from tether import cli  # noqa: E402
from tether.cli import main  # noqa: E402
from tether.services.idealize import IdealizeResult, ModelRefit  # noqa: E402
from tether.services.notices import apparent_e_warning  # noqa: E402

WARNING = f"  warning: {apparent_e_warning()}.\n"


def _modelled(tmp_path: Path) -> Path:
    from _analysis_store import MEANS, build_store_with_model

    states = np.array([[0, 0, 1, 1, 2], [1, 1, 2, 2, 0], [0, 1, 1, 0, 0], [2, 2, 2, 1, 1]])
    project, _keys = build_store_with_model(tmp_path, states, MEANS)
    return project.path


# --- tether idealize -----------------------------------------------------------------------

_FIT = SimpleNamespace(
    model_name="vbconhmm",
    model_type="vbconhmm",
    nstates_selected_by="max-elbo",
    nstates=2,
    elbo_by_nstates={},
    elbo=-1.0,
    n_molecules=4,
)


def test_idealize_warns_after_a_fit(tmp_path, monkeypatch, capsys) -> None:
    path = _modelled(tmp_path)
    monkeypatch.setattr(cli, "run_service", lambda _r: IdealizeResult(path, fitted=_FIT))
    assert main(["idealize", str(path)]) == 0
    out, err = capsys.readouterr()
    assert err == WARNING
    assert "warning" not in out and "  molecules fitted: 4" in out


def test_idealize_warns_after_a_refit_and_not_when_nothing_was_fitted(
    tmp_path, monkeypatch, capsys
) -> None:
    path = _modelled(tmp_path)
    refit = ModelRefit("vbconhmm", n_rows=4, n_stale=1, refit=_FIT)
    kept = ModelRefit("vbconhmm", n_rows=4, n_stale=0, refit=None)
    for refits, err in (((refit,), WARNING), ((kept,), "")):
        result = IdealizeResult(path, refits=refits)
        monkeypatch.setattr(cli, "run_service", lambda _r, result=result: result)
        assert main(["idealize", str(path), "--stale-only"]) == 0
        assert capsys.readouterr().err == err


# --- tether export -------------------------------------------------------------------------


def test_export_table_warns_once_and_keeps_stdout(tmp_path, capsys) -> None:
    path = _modelled(tmp_path)
    out_csv = tmp_path / "table.csv"
    assert main(["export", "table", str(path), "-o", str(out_csv)]) == 0
    out, err = capsys.readouterr()
    assert out == f"Exported 4 molecule(s) -> {out_csv}\n"
    assert err == WARNING


def test_an_export_of_traces_analyzes_no_e_and_does_not_warn(tmp_path, capsys) -> None:
    path = _modelled(tmp_path)
    assert main(["export", "traces", str(path), "-o", str(tmp_path / "traces")]) == 0
    assert "apparent E" not in capsys.readouterr().err


def test_a_table_export_that_failed_does_not_warn(tmp_path, capsys) -> None:
    missing = tmp_path / "missing.tether"
    assert main(["export", "table", str(missing), "-o", str(tmp_path / "t.csv")]) == 1
    assert "apparent E" not in capsys.readouterr().err


# --- tether batch --------------------------------------------------------------------------


def _fake_batch(monkeypatch, tmp_path: Path, idealize_status: str) -> Path:
    import tether.project.batch as batch_mod

    movie = tmp_path / "m_001.tif"
    movie.write_bytes(b"x")

    def fake(jobs, **_kwargs):
        stages = {
            batch_mod.STAGE_EXTRACT: batch_mod.StageResult(batch_mod.STAGE_EXTRACT, "done"),
            batch_mod.STAGE_CORRECT: batch_mod.StageResult(batch_mod.STAGE_CORRECT, "done"),
            batch_mod.STAGE_IDEALIZE: batch_mod.StageResult(
                batch_mod.STAGE_IDEALIZE, idealize_status
            ),
        }
        results = [batch_mod.MovieResult(job=job, stages=stages) for job in jobs]
        return batch_mod.BatchSummary(results=results, policy="fail", idealize_requested=True)

    monkeypatch.setattr(batch_mod, "run_batch", fake)
    return movie


@pytest.mark.parametrize(("status", "warns"), [("done", True), ("skipped", False)])
def test_batch_warns_when_it_idealized_a_movie(
    tmp_path, monkeypatch, capsys, status, warns
) -> None:
    movie = _fake_batch(monkeypatch, tmp_path, status)
    main(["batch", str(movie), "-d", str(tmp_path / "o"), "--policy", "fail", "--quiet"])
    out, err = capsys.readouterr()
    lines = err.splitlines(keepends=True)
    assert lines[-1].startswith("  structured log: ")  # the log's path stays the last line
    assert (WARNING in lines) is warns
    if warns:
        assert lines[-2] == WARNING
    assert "warning" not in out


def test_batch_without_idealization_does_not_warn(tmp_path, monkeypatch, capsys) -> None:
    movie = _fake_batch(monkeypatch, tmp_path, "not-requested")
    main(["batch", str(movie), "-d", str(tmp_path / "o"), "--no-idealize", "--quiet"])
    assert "apparent E" not in capsys.readouterr().err


# --- tether run ----------------------------------------------------------------------------


def _step(number: int, command: str, *, idealize: bool = True):
    request = SimpleNamespace(COMMAND=command, idealize=idealize)
    return SimpleNamespace(number=number, request=request)


def _outcome(
    number: int, command: str, state: str = "done", *, deferred: bool = False, message: str = ""
):
    return SimpleNamespace(
        number=number, command=command, state=state, deferred=deferred, message=message
    )


@pytest.mark.parametrize(
    ("step", "outcome", "warns"),
    [
        (_step(1, "idealize"), _outcome(1, "idealize"), True),
        (_step(1, "batch"), _outcome(1, "batch"), True),
        (_step(1, "batch"), _outcome(1, "batch", "failed"), True),
        (_step(1, "batch", idealize=False), _outcome(1, "batch"), False),
        (_step(1, "batch"), _outcome(1, "batch", deferred=True), False),
        (_step(1, "idealize"), _outcome(1, "idealize", "skipped"), False),
        (_step(1, "idealize"), _outcome(1, "idealize", "failed"), False),
        (_step(1, "extract"), _outcome(1, "extract"), False),
        (None, _outcome(1, "idealize"), False),
    ],
    ids=[
        "idealize",
        "batch",
        "batch-failed",
        "batch-no-idealize",
        "batch-deferred",
        "skipped",
        "failed",
        "extract",
        "unknown-step",
    ],
)
def test_a_recipe_step_that_idealized_warns(step, outcome, warns) -> None:
    request = None if step is None else step.request
    assert cli._step_idealized(request, outcome) is warns


def _fake_recipe(monkeypatch, steps, outcomes, *, then=None) -> None:
    import tether.services.recipe as recipe_mod

    recipe = SimpleNamespace(steps=tuple(steps))
    run = SimpleNamespace(steps=tuple(outcomes), failed=False, stop=None, deferred=False)

    def fake_run(_recipe, *, resume, progress):
        for outcome in outcomes:
            progress(outcome)
        if then is not None:
            raise then
        return run

    monkeypatch.setattr(recipe_mod, "read_recipe", lambda _p: recipe)
    monkeypatch.setattr(recipe_mod, "run_recipe", fake_run)


def test_run_prints_the_warning_once_after_an_idealizing_step(
    tmp_path, monkeypatch, capsys
) -> None:
    steps = (_step(1, "idealize"), _step(2, "idealize"))
    outcomes = (_outcome(1, "idealize"), _outcome(2, "idealize"))
    _fake_recipe(monkeypatch, steps, outcomes)
    assert main(["run", str(tmp_path / "recipe.json")]) == 0
    out, err = capsys.readouterr()
    assert err == WARNING
    assert out == "step 1/2 idealize: done\nstep 2/2 idealize: done\n"


def test_a_run_that_stops_after_an_idealizing_step_has_warned(
    tmp_path, monkeypatch, capsys
) -> None:
    # A later step that stops the run does not lose the warning: a resumed run skips the
    # idealize step as done before, and so would never print it.
    from tether.services.recipe import RecipeError

    steps = (_step(1, "idealize"), _step(2, "extract"))
    outcomes = (_outcome(1, "idealize"),)
    _fake_recipe(monkeypatch, steps, outcomes, then=RecipeError("stopped"))
    assert main(["run", str(tmp_path / "recipe.json")]) == 2
    assert capsys.readouterr().err == WARNING + "tether run: stopped\n"


def test_a_run_with_no_idealizing_step_does_not_warn(tmp_path, monkeypatch, capsys) -> None:
    _fake_recipe(monkeypatch, (_step(1, "extract"),), (_outcome(1, "extract"),))
    assert main(["run", str(tmp_path / "recipe.json")]) == 0
    assert capsys.readouterr().err == ""
