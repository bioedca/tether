# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""The apparent-E warning of the commands that analyze apparent E (#933).

``tether idealize``, ``tether batch`` when it idealizes, ``tether export table`` and
``tether run`` when a step idealizes all read apparent E: none applies the leakage factor α
or γ. Each prints the warning that the Analyze section shows
([`tether.services.notices.apparent_e_warning`][]) on stderr, and leaves stdout and the exit
code as they were. A command that analyzes no E prints none. ``tether run`` reads whether a
step fitted a model in this run off the step's outcome, and a failed write of the warning
never costs it a step (#1773). The stores come from ``tests/_analysis_store.py``; nothing here
is a scientific oracle.
"""

from __future__ import annotations

import errno
import io
import json
import sys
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


def _step(number: int, command: str):
    return SimpleNamespace(number=number, request=SimpleNamespace(COMMAND=command))


def _outcome(number: int, command: str, state: str = "done", *, fitted: bool = False):
    return SimpleNamespace(
        number=number,
        command=command,
        state=state,
        deferred=False,
        message="",
        fitted=fitted,
        result=None,
    )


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
    outcomes = (_outcome(1, "idealize", fitted=True), _outcome(2, "idealize", fitted=True))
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
    outcomes = (_outcome(1, "idealize", fitted=True),)
    _fake_recipe(monkeypatch, steps, outcomes, then=RecipeError("stopped"))
    assert main(["run", str(tmp_path / "recipe.json")]) == 2
    assert capsys.readouterr().err == WARNING + "tether run: stopped\n"


def test_a_run_with_no_idealizing_step_does_not_warn(tmp_path, monkeypatch, capsys) -> None:
    _fake_recipe(monkeypatch, (_step(1, "extract"),), (_outcome(1, "extract"),))
    assert main(["run", str(tmp_path / "recipe.json")]) == 0
    assert capsys.readouterr().err == ""


# --- tether run, through the recipe runner (#1773) -----------------------------------------


def _recipe_file(tmp_path: Path, *models: str) -> Path:
    """A recipe of one ``idealize`` step for each model name, all in ``m.tether``."""
    steps = [
        {"command": "idealize", "version": 1, "fields": {"project": "m.tether", "model_name": m}}
        for m in models
    ]
    path = tmp_path / "recipe.json"
    path.write_text(
        json.dumps({"format": "tether-recipe", "version": 1, "steps": steps}), encoding="utf-8"
    )
    return path


def _idealize_answers(monkeypatch, result) -> list[str]:
    """Make the ``idealize`` command answer ``result(request)``; return the models it ran."""
    import dataclasses

    from tether.services import registry

    ran: list[str] = []

    def run(request, **_observers):
        ran.append(request.model_name)
        return result(request)

    commands = tuple(
        dataclasses.replace(e, run=run) if e.name == "idealize" else e for e in registry.COMMANDS
    )
    monkeypatch.setattr(registry, "COMMANDS", commands)
    return ran


def _fit(request) -> IdealizeResult:
    return IdealizeResult(Path(request.project), fitted=_FIT)


def test_run_warns_after_an_idealize_step_that_fitted_or_refit(
    tmp_path, monkeypatch, capsys
) -> None:
    refit = ModelRefit("vbconhmm", n_rows=4, n_stale=1, refit=_FIT)
    answers = {"a": _fit, "b": lambda r: IdealizeResult(Path(r.project), refits=(refit,))}
    for model, answer in answers.items():
        _idealize_answers(monkeypatch, answer)
        assert main(["run", str(_recipe_file(tmp_path, model))]) == 0
        out, err = capsys.readouterr()
        assert (out, err) == ("step 1/1 idealize: done\n", WARNING)


def test_run_warns_when_the_checkpoint_write_failed_after_the_fit(
    tmp_path, monkeypatch, capsys
) -> None:
    # The model is saved and a resumed run will run the step again, but this run fitted.
    import tether.services.recipe as recipe_mod

    _idealize_answers(monkeypatch, _fit)
    save = recipe_mod._save_checkpoint

    def fail_progress(checkpoint, state) -> None:
        if state.completed == 1:
            raise OSError("checkpoint storage is unavailable")
        save(checkpoint, state)

    monkeypatch.setattr(recipe_mod, "_save_checkpoint", fail_progress)
    path = _recipe_file(tmp_path, "a")
    assert main(["run", str(path)]) == 1
    out, err = capsys.readouterr()
    assert out.startswith("step 1/1 idealize: failed: cannot record recipe progress")
    assert err.startswith(WARNING + "tether run: a step failed")


@pytest.mark.parametrize("answer", ["nothing-stale", "failed"])
def test_run_does_not_warn_when_the_step_fitted_nothing(
    tmp_path, monkeypatch, capsys, answer
) -> None:
    from tether.services.base import CommandFailed

    kept = ModelRefit("vbconhmm", n_rows=4, n_stale=0, refit=None)

    def fail(_request) -> IdealizeResult:
        raise CommandFailed("the sidecar stopped")

    answers = {"nothing-stale": lambda r: IdealizeResult(Path(r.project), refits=(kept,))}
    _idealize_answers(monkeypatch, answers.get(answer, fail))
    code = main(["run", str(_recipe_file(tmp_path, "a"))])
    assert code == (0 if answer == "nothing-stale" else 1)
    assert "apparent E" not in capsys.readouterr().err


class _BrokenPipe(io.StringIO):
    """A stderr whose reader has gone: every write raises."""

    def write(self, _text: str) -> int:
        raise BrokenPipeError(errno.EPIPE, "Broken pipe")


def _closed() -> io.StringIO:
    stream = io.StringIO()
    stream.close()  # a write now raises ValueError
    return stream


@pytest.mark.parametrize("stderr", [_BrokenPipe, _closed], ids=["broken-pipe", "closed"])
def test_a_warning_that_cannot_be_written_does_not_stop_the_recipe(
    tmp_path, monkeypatch, capsys, stderr
) -> None:
    # The warning is advisory: a failed write of it never costs a step or the exit code.
    ran = _idealize_answers(monkeypatch, _fit)
    monkeypatch.setattr(sys, "stderr", stderr())
    assert main(["run", str(_recipe_file(tmp_path, "a", "b"))]) == 0
    assert ran == ["a", "b"]
    assert capsys.readouterr().out == "step 1/2 idealize: done\nstep 2/2 idealize: done\n"
