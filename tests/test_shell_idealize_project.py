# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""The "Idealize project…" dialog and the whole-project fit it starts (#625).

The I key and **Idealize → Idealize project…** open the dialog; no code path fits a single
molecule from a key. A fit from the dialog is the ``idealize`` service command on the
window's own project handle, so it stores the same model as ``idealize_molecules`` with the
same arguments, under the name of its method. It runs on the background-task service with
progress and **Cancel**; a cancel leaves the project unchanged. "Refit stale only" refits the
model of the chosen method only when ``reidealize`` has a stale molecule to refit.

When the sidecar cannot be found, the dialog says so in plain words and offers **Locate…**,
which stores the interpreter chosen for the next fits (#1971). While the fit runs the dialog
shows its stage, its count and the elapsed time, with **Cancel**; it ends with a summary, or
with what a cancelled or failed fit kept. The interpreters here are fake files: no process
starts.

The sidecar is not in this tier: its startup probe and its runner are the private seams of
``tether.services.idealize``, so everything else is real.
"""

from __future__ import annotations

import importlib.util
import os
import re
import sys
import threading
from pathlib import Path

import numpy as np
import pytest

pytest.importorskip("h5py")

from tether.idealize import IdealizationResult, StateModel, read_smd  # noqa: E402
from tether.idealize.supervisor import ProbeResult  # noqa: E402
from tether.services import idealize as service  # noqa: E402

_HAS_QT = all(importlib.util.find_spec(m) is not None for m in ("pyqtgraph", "PySide6"))
_needs_qt = pytest.mark.skipif(not _HAS_QT, reason="pyqtgraph/PySide6 not installed")

N_FRAMES = 24
#: The fake sidecar's ELBO by state count: the automatic selection keeps 2 states.
ELBO = {1: -30.0, 2: -10.0, 3: -12.0, 4: -14.0}


class _Sidecar:
    """Record each fit and answer with a two-level model; ``gate`` can hold a fit open."""

    def __init__(self) -> None:
        self.calls: list[tuple[int, str, list[str]]] = []
        self.started = threading.Event()
        self.gate: threading.Event | None = None

    def __call__(self, smd_path, *, nstates, model_type="vbconhmm", **_kwargs):
        smd = read_smd(smd_path)
        self.calls.append((int(nstates), model_type, list(smd.molecule_keys)))
        self.started.set()
        if self.gate is not None:
            # A guard against a test that never opens the gate, not a time limit of the fit.
            # On macOS CI a window test can spend more than 10 s with the fit held, and the
            # dialog that stays open during the fit (#1971) adds to it (#1833).
            assert self.gate.wait(timeout=60.0), "the test never released the fit"
        n, t = smd.n_molecules, smd.n_frames
        means = np.linspace(0.25, 0.75, nstates) if nstates > 1 else np.array([0.5])
        idealized = np.full((n, t), means[-1])
        model = StateModel(
            model_type=model_type,
            nstates=nstates,
            means=means,
            variances=np.full(nstates, 0.01),
            tmatrix=np.eye(nstates),
            norm_tmatrix=np.eye(nstates) * 0.9,
            elbo=ELBO[int(nstates)],
            dtype="FRET",
            idealized=idealized,
            ran=np.arange(n, dtype="int64"),
        )
        return IdealizationResult(
            model=model,
            state_paths={},
            dwells=[],
            model_path=Path(smd_path),
            status={"ok": True},
            molecule_keys=smd.molecule_keys,
        )


@pytest.fixture
def sidecar(monkeypatch) -> _Sidecar:
    """The sidecar is found and its probe passes; every fit is the fake."""
    fake = _Sidecar()
    monkeypatch.setattr(service, "_runner", fake)
    monkeypatch.setattr(service, "_probe", lambda _supervision: ProbeResult(True, "fake"))
    monkeypatch.setattr(service, "sidecar_problem", lambda *_args: None)
    return fake


def _store(tmp_path, *, n=3, name="fit.tether"):
    """A project of ``n`` molecules; molecule 0 accepted, 1 rejected, the rest undecided."""
    from _analysis_store import build_store_with_channels

    rng = np.random.default_rng(3)
    donor = rng.uniform(400.0, 800.0, size=(n, N_FRAMES))
    acceptor = rng.uniform(200.0, 600.0, size=(n, N_FRAMES))
    project, keys = build_store_with_channels(tmp_path, donor, acceptor, name=name)
    project.accept(keys[0])
    project.reject(keys[1])
    return project, keys


def _stale_store(tmp_path, *, stale):
    """A project with a stored ``vbconhmm`` model; ``stale[i]`` makes molecule ``i`` stale."""
    from _analysis_store import build_store_with_model

    states = np.zeros((len(stale), N_FRAMES), dtype="int64")
    states[:, N_FRAMES // 2 :] = 1
    project, keys = build_store_with_model(tmp_path, states, np.array([0.3, 0.7]), stale=stale)
    for key in keys:
        project.accept(key)
    return project, keys


def _fit(**choices):
    from tether.gui.idealize_project import ProjectFit

    return ProjectFit(**choices)


# --- the choices, and why one cannot start (no Qt) -------------------------------------


def _facts(**overrides):
    defaults = {"conditions": (), "accepted": {None: 2}, "models": {}, "sidecar_problem": None}
    return service.FitFacts(**{**defaults, **overrides})


#: What the dialog may never show at the Simple level: an environment variable or a keyword
#: argument (#1971).
_NOT_PLAIN = re.compile(r"TETHER_[A-Z_]+|\b[a-z_]+=")


def _assert_plain(texts) -> None:
    # The markup of a link is not text the dialog shows; its words are.
    offending = [t for t in texts if _NOT_PLAIN.search(re.sub(r"<[^>]*>", "", t))]
    assert offending == [], offending


def test_a_choice_that_cannot_start_says_why() -> None:
    from tether.gui.idealize_project import SIDECAR_MISSING, SIDECAR_REMEDY, fit_refusal

    assert fit_refusal(_fit(), _facts()) is None
    problem = "no sidecar interpreter: pass sidecar_python= or set TETHER_SIDECAR_PYTHON"
    missing = fit_refusal(_fit(), _facts(sidecar_problem=problem))
    assert missing == SIDECAR_MISSING
    assert "Locate…" in SIDECAR_MISSING and "install guide" in SIDECAR_MISSING
    _assert_plain([missing, SIDECAR_REMEDY])
    none = fit_refusal(_fit(condition="B"), _facts(conditions=("A", "B"), accepted={None: 2}))
    assert none == "No molecule is accepted in condition B. Accept molecules first."
    assert "no vbconhmm model" in fit_refusal(_fit(stale_only=True), _facts())
    fresh = _facts(models={"vbconhmm": service.ModelFacts(3, 0, False)})
    assert "Nothing to refit" in fit_refusal(_fit(stale_only=True), fresh)
    imported = _facts(models={"vbconhmm": service.ModelFacts(3, 1, True)})
    assert "imported from standalone tMAVEN" in fit_refusal(_fit(stale_only=True), imported)
    stale = _facts(models={"vbconhmm": service.ModelFacts(3, 1, False)})
    assert fit_refusal(_fit(stale_only=True), stale) is None


# --- a finished curation (#1927, ADR-0171) ----------------------------------------------


def _finish(project, undecided: str) -> None:
    """Finish the curation of the store's one movie with *undecided* as its rule."""
    from tether.services.curation_finish import finish_movie_curation, movie_curation

    (movie,) = movie_curation(project.path)
    with project.write_lock():
        finish_movie_curation(project, movie, undecided, by="A. Curator")


def test_the_scope_note_states_the_rule_of_the_undecided() -> None:
    from tether.gui.idealize_project import scope_note
    from tether.project.curation_finishes import UndecidedRule

    none = frozenset()
    assert scope_note(None, False) == "Fitted: accepted only."
    assert scope_note(UndecidedRule(none, none, none), True) == "Fitted: accepted and rejected."
    left_out = UndecidedRule(frozenset({"a", "b"}), none, none)
    assert scope_note(left_out, False) == "Fitted: accepted only; 2 undecided left out."
    kept = UndecidedRule(none, frozenset({"a"}), none)
    assert scope_note(kept, True) == ("Fitted: accepted, rejected and undecided; 1 undecided kept.")
    still = UndecidedRule(none, none, frozenset({"a"}))
    assert scope_note(still, False) == (
        "Fitted: accepted only; 1 undecided left out (curation not finished)."
    )


def test_kept_undecided_molecules_let_a_fit_start() -> None:
    from tether.gui.idealize_project import fit_refusal

    facts = _facts(accepted={None: 0})
    assert fit_refusal(_fit(), facts) == "No molecule is accepted. Accept molecules first."
    assert fit_refusal(_fit(), facts, kept={None: 2}) is None


def test_a_finish_that_keeps_the_undecided_adds_them_to_the_fit(tmp_path, sidecar) -> None:
    from tether.gui.idealize_project import fit_project, skipped_molecules

    project, keys = _store(tmp_path, n=4)  # 0 accepted, 1 rejected, 2 and 3 undecided
    _finish(project, "keep")
    project.acquire_lock()
    try:
        result = fit_project(project, _fit(nstates=2))
    finally:
        project.release_lock()
    assert result.fitted.molecule_keys == [keys[0], *sorted(keys[2:])]
    assert skipped_molecules(project, _fit(nstates=2), result, keys) == {"rejected": 1}


def test_a_finish_that_leaves_the_undecided_out_names_them_as_skipped(tmp_path, sidecar) -> None:
    from tether.gui.idealize_project import fit_project, fit_summary, skipped_molecules

    project, keys = _store(tmp_path, n=4)
    _finish(project, "leave_out")
    fit = _fit(nstates=2)
    project.acquire_lock()
    try:
        result = fit_project(project, fit)
    finally:
        project.release_lock()
    assert result.fitted.molecule_keys == [keys[0]]
    skipped = skipped_molecules(project, fit, result, keys)
    assert skipped == {"rejected": 1, "left_out": 2}
    assert fit_summary(fit, result, skipped).endswith(
        "Skipped: 1 rejected (Exclude rejected is on), 2 undecided and left out by a finished "
        "curation."
    )


def test_a_fit_takes_only_the_methods_of_the_command() -> None:
    assert _fit().method == "vbconhmm"
    assert service.METHODS == ("vbconhmm", "ebhmm")
    with pytest.raises(ValueError, match="method must be one of"):
        _fit(method="vbfret")  # the single-molecule label of the old I key
    with pytest.raises(ValueError, match="1 or more"):
        _fit(nstates=0)


# --- the fit: the same model as idealize_molecules (no Qt) ------------------------------


@pytest.mark.parametrize(("method", "nstates"), [("vbconhmm", None), ("ebhmm", 3)])
def test_a_fit_stores_what_idealize_molecules_stores_under_its_method(
    tmp_path, sidecar, method, nstates
) -> None:
    from tether.gui.idealize_project import fit_project, outcome_message
    from tether.project.idealize import idealize_molecules, list_idealizations, read_idealization

    project, keys = _store(tmp_path)
    project.acquire_lock()
    try:
        fit = _fit(method=method, nstates=nstates)
        result = fit_project(project, fit)
        dialog = read_idealization(project, method)
        direct = idealize_molecules(
            project,
            [keys[0]],
            model_type=method,
            nstates=nstates,
            model_name="direct",
            _runner=sidecar,
        )
    finally:
        project.release_lock()
    # The stored model name matches the method that ran, beside the direct fit.
    assert sorted(list_idealizations(project)) == sorted([method, "direct"])
    # Only the accepted molecule: the rejected and the undecided ones are left out.
    assert dialog.molecule_keys == [keys[0]]
    for field in (
        "model_type",
        "nstates",
        "molecule_keys",
        "molecule_ids",
        "input_hashes",
        "intensity_quantity",
        "nstates_selected_by",
        "elbo_by_nstates",
        "elbo",
    ):
        assert getattr(dialog, field) == getattr(direct, field), field
    np.testing.assert_array_equal(dialog.means, direct.means)
    np.testing.assert_array_equal(dialog.idealized, direct.idealized)
    expected = 2 if nstates is None else nstates
    label = "consensus VB-HMM" if method == "vbconhmm" else "ebFRET"
    assert outcome_message(fit, result) == (
        f"Idealized the project with {label}: {expected} states, 1 molecules fitted "
        f"(model {method})"
    )


def test_a_fit_by_condition_takes_the_accepted_molecules_of_that_condition(
    tmp_path, sidecar, monkeypatch
) -> None:
    from tether.gui.idealize_project import fit_project

    project, keys = _store(tmp_path, n=4)
    project.accept(keys[3])
    by_condition = {"A": [keys[0], keys[1]], "B": [keys[2], keys[3]]}
    monkeypatch.setattr(type(project), "molecules_by_condition", lambda _self: by_condition)
    facts = service.read_fit_facts(project)
    assert facts.conditions == ("A", "B")
    assert facts.accepted == {None: 2, "A": 1, "B": 1}
    project.acquire_lock()
    try:
        result = fit_project(project, _fit(nstates=2, condition="B"))
    finally:
        project.release_lock()
    assert result.fitted.molecule_keys == [keys[3]]


def test_refit_stale_only_refits_only_a_model_reidealize_finds_stale(tmp_path, sidecar) -> None:
    from tether.gui.idealize_project import fit_project, outcome_message

    project, keys = _stale_store(tmp_path, stale=[True, False, False])
    facts = service.read_fit_facts(project)
    assert facts.models["vbconhmm"] == service.ModelFacts(3, 1, False)
    project.acquire_lock()
    try:
        fit = _fit(stale_only=True)
        result = fit_project(project, fit)
        assert [c[0] for c in sidecar.calls] == [2]  # the model's own fixed state count
        assert sidecar.calls[0][2] == keys  # the whole cohort: one model over all of them
        assert project.stale_idealization_keys("vbconhmm") == []
        assert outcome_message(fit, result) == (
            "Refitted the vbconhmm model (consensus VB-HMM): 2 states, 3 molecules fitted, "
            "1 of them stale"
        )
        # Now nothing is stale, so a second refit runs no fit at all.
        again = fit_project(project, fit)
    finally:
        project.release_lock()
    assert len(sidecar.calls) == 1
    assert again.refits[0].refit is None
    assert outcome_message(fit, again) == (
        "Idealize project: no molecule of the vbconhmm model is stale"
    )


def test_a_refit_counts_the_fits_reidealize_runs() -> None:
    """The progress total of a refit: one fit for a fixed count, one per scanned count else."""
    from types import SimpleNamespace

    from tether.project.idealize import NSTATES_GRID_DEFAULT

    fixed = SimpleNamespace(nstates_selected_by="fixed", elbo_by_nstates=None)
    scanned = SimpleNamespace(nstates_selected_by="elbo", elbo_by_nstates={1: -3.0, 2: -1.0})
    unrecorded = SimpleNamespace(nstates_selected_by="elbo", elbo_by_nstates=None)
    assert service._fits_of(fixed) == 1
    assert service._fits_of(scanned) == 2
    assert service._fits_of(unrecorded) == len(NSTATES_GRID_DEFAULT)


def test_the_sidecar_check_names_an_interpreter_that_does_not_exist(tmp_path) -> None:
    """The quick check starts no process: a path that exists passes, a missing one is named."""
    import sys

    missing = tmp_path / "no-such-python"
    assert service.sidecar_problem(sys.executable) is None
    assert service.sidecar_problem(str(missing)) == (
        f"sidecar interpreter does not exist: {missing}"
    )


def _python(folder: Path) -> Path:
    """A fake interpreter: an executable file where an environment keeps its Python."""
    from tether.gui.env_path import env_interpreter

    interpreter = env_interpreter(folder)
    interpreter.parent.mkdir(parents=True, exist_ok=True)
    interpreter.write_text("#!/bin/sh\n", encoding="utf-8")
    interpreter.chmod(0o755)
    return interpreter


def test_a_located_sidecar_is_checked_without_starting_it(tmp_path) -> None:
    """A folder is taken as the environment; what cannot be its Python is refused, saying why."""
    from tether.gui.idealize_project import check_sidecar

    env = tmp_path / "sidecar"
    interpreter = _python(env)
    assert check_sidecar(interpreter) == (interpreter, None)
    assert check_sidecar(env) == (interpreter, None)  # the folder of the environment
    assert check_sidecar("") == (None, "No file was chosen.")
    assert check_sidecar(None) == (None, "No file was chosen.")
    missing = tmp_path / "gone" / "python"
    assert check_sidecar(missing) == (None, f"{missing} does not exist.")
    empty = tmp_path / "empty"
    empty.mkdir()
    assert check_sidecar(empty)[1] == (
        f"The folder {empty} holds no Python. Choose the python file of the sidecar environment."
    )
    other = tmp_path / "notes.txt"
    other.write_text("x", encoding="utf-8")
    assert check_sidecar(other)[1].startswith("notes.txt is not a Python interpreter.")
    assert check_sidecar("python")[1] == "python is not a full path. Choose the file with Locate…."
    own = check_sidecar(sys.executable)
    assert own[0] is None and own[1].startswith("That is the Python Tether itself runs in.")
    if os.name != "nt":
        interpreter.chmod(0o644)
        assert check_sidecar(interpreter)[1] == (
            f"{interpreter} cannot be run: it is not marked as a program."
        )


def test_the_located_sidecar_is_read_back_only_while_it_passes(tmp_path) -> None:
    from tether.gui.idealize_project import located_sidecar
    from tether.gui.preferences import set_sidecar_python

    assert located_sidecar() is None
    interpreter = _python(tmp_path / "sidecar")
    set_sidecar_python(interpreter)
    assert located_sidecar() == interpreter
    interpreter.unlink()
    assert located_sidecar() is None  # gone: the usual search decides again


def test_the_progress_names_the_stage_and_the_count_of_fits() -> None:
    from tether.gui.idealize_project import FitProgress, format_elapsed
    from tether.gui.tasks import ProgressReport

    now = [100.0]
    report = ProgressReport()
    auto = FitProgress(_fit(), clock=lambda: now[0]).forward_to(report)
    assert auto.stage == "Starting the sidecar…"
    auto.report(0, 4)
    assert auto.stage == "Fitting state count 1 of 4"
    assert report.fraction == 0.0  # forwarded to the window's own report
    auto.report(3, 4)
    assert auto.stage == "Fitting state count 4 of 4"
    auto.report(4, 4)  # a restart of the sidecar fits again
    assert auto.stage == "Fitting state count 4 of 4"
    auto.writing()
    auto.report(1, 1)
    assert auto.stage == "Saving the model…"
    now[0] = 162.5
    assert auto.elapsed == 62.5
    fixed = FitProgress(_fit(nstates=3))
    fixed.report(0, 1)
    assert fixed.stage == "Fitting 3 states"
    refit = FitProgress(_fit(stale_only=True))
    refit.report(1, 2)
    assert refit.stage == "Refitting the vbconhmm model: fit 2 of 2"
    assert [format_elapsed(s) for s in (0, 9.9, 62, 3600, 3725)] == [
        "0:00",
        "0:09",
        "1:02",
        "1:00:00",
        "1:02:05",
    ]


def test_a_cancel_before_the_write_leaves_the_project_unchanged(tmp_path, sidecar) -> None:
    from tether.gui.idealize_project import fit_project
    from tether.gui.tasks import CancelToken, ProgressReport, TaskCancelled
    from tether.project.idealize import list_idealizations

    project, _keys = _store(tmp_path)
    token, report = CancelToken(), ProgressReport()
    project.acquire_lock()
    try:
        # One fixed-count fit: the cancel comes while the sidecar fits, so it is the write
        # guard that stops it, after the fit and before the model is written.
        sidecar.gate = threading.Event()
        caught: list[BaseException] = []

        def work() -> None:
            try:
                fit_project(project, _fit(nstates=2), cancel=token, progress=report)
            except TaskCancelled as exc:
                caught.append(exc)

        worker = threading.Thread(target=work)
        worker.start()
        assert sidecar.started.wait(timeout=10.0)
        assert report.fraction == 0.0
        token.cancel()
        sidecar.gate.set()
        worker.join(timeout=10.0)
        assert not worker.is_alive()
        assert len(caught) == 1
    finally:
        project.release_lock()
    assert len(sidecar.calls) == 1
    assert list_idealizations(project) == []


# --- the window ---------------------------------------------------------------------------


@pytest.fixture
def shell(qapp, qtbot):
    from pyqtgraph.Qt import QtCore

    from tether.gui.shell import TetherShell

    # Delete now what earlier tests left for deferred deletion (#1833). pytest-qt deletes
    # each test's windows later, and nothing deletes them until an event loop runs. Here
    # that loop is the first wait while the fake sidecar holds a fit, and late in the macOS
    # suite it took longer than the 10 s gate: the fit failed after its first call.
    qapp.sendPostedEvents(None, QtCore.QEvent.Type.DeferredDelete)
    s = TetherShell()
    qtbot.addWidget(s.window)
    yield s
    s.close()


@pytest.fixture
def left_for_deletion(qapp):
    """A window that an earlier test left for deferred deletion, as pytest-qt leaves it."""
    from pyqtgraph.Qt import QtWidgets

    window = QtWidgets.QWidget()
    window.deleteLater()
    return window


@pytest.mark.gui
@_needs_qt
def test_the_window_starts_with_no_deferred_deletion_left(left_for_deletion, shell) -> None:
    """No earlier test's deletion can run in a wait while a fake fit is held (#1833)."""
    import shiboken6

    assert not shiboken6.isValid(left_for_deletion)


@pytest.mark.gui
@_needs_qt
def test_the_i_key_opens_the_dialog_and_fits_the_project(shell, qtbot, tmp_path, sidecar):
    from pyqtgraph.Qt import QtCore

    from tether.project.idealize import list_idealizations

    project, keys = _store(tmp_path)
    assert shell.load_project(project.path) is not None
    shell.molecule_list.setCurrentRow(0)  # the accepted molecule
    sidecar.gate = threading.Event()

    qtbot.keyClick(shell.molecule_list, QtCore.Qt.Key.Key_I)
    dialog = shell.idealize_dialog
    assert dialog is not None and dialog.dialog.isVisible()
    assert not shell.is_idealizing  # the key fits nothing by itself
    assert dialog.choice() == _fit()
    assert dialog.ok_button.isEnabled() and dialog.reason == ""
    assert dialog.ok_button.text() == "Run"
    assert dialog.locate_button.isHidden()  # the sidecar is found
    dialog.ok_button.click()
    try:
        # The dialog stays, and shows the running fit (#1971).
        assert shell.idealize_dialog is dialog and dialog.running
        assert dialog.dialog.isVisible() and dialog.ok_button.isHidden()
        # Modeless: the window can be browsed while the dialog shows the fit.
        assert dialog.dialog.windowModality() == QtCore.Qt.WindowModality.NonModal
        assert not dialog.dialog.isModal()
        assert not dialog.cancel_fit_button.isHidden()
        assert shell.is_idealizing
        assert shell.status_message == "Idealizing project (consensus VB-HMM)…"
        busy = shell.busy_indicator
        assert busy.task_name == "Idealizing project"
        assert not busy.cancel_button.isHidden()  # the fit can be cancelled
        qtbot.waitUntil(sidecar.started.is_set, timeout=5000)
        # A second fit while one runs is refused, not queued.
        assert not shell.idealize_project(_fit())
        assert "a background task is running" in shell.status_message
        # The progress shows while the fit runs: none of the four fits has finished yet.
        qtbot.waitUntil(lambda: not busy.progress_row.isHidden(), timeout=5000)
        # Read now rather than waited for: an event loop spun while the fit is held can
        # outlast its gate on macOS (#1833). The fit reported its first fit before it began.
        dialog.show_progress()
        assert dialog.stage == "Fitting state count 1 of 4"
        assert re.fullmatch(r"Elapsed \d+:\d\d", dialog.elapsed)
        _assert_plain(dialog.texts())
        # Closed while the fit runs, the dialog comes back with the I key.
        dialog.dialog.close()
        assert shell.show_idealize_dialog() is dialog and dialog.dialog.isVisible()
    finally:
        sidecar.gate.set()
    qtbot.waitUntil(lambda: not shell.is_idealizing, timeout=10_000)
    assert [c[0] for c in sidecar.calls] == [1, 2, 3, 4], shell.status_message
    assert list_idealizations(project) == ["vbconhmm"]
    assert shell.status_message == (
        "Idealized the project with consensus VB-HMM: 2 states, 1 molecules fitted (model vbconhmm)"
    )
    # The dialog ends with the summary: what was fitted, and what was skipped and why.
    assert dialog.state == "done"
    assert dialog.summary == (
        "Fitted 1 molecules with consensus VB-HMM. Model vbconhmm: 2 states (chosen by the "
        "largest ELBO).\nSkipped: 1 rejected (Exclude rejected is on), 1 not accepted yet."
    )
    _assert_plain(dialog.texts())
    assert dialog.analyze_button.isEnabled() and not dialog.analyze_button.isHidden()
    dialog.analyze_button.click()
    assert shell.section == "analyze"
    assert not dialog.dialog.isVisible() and shell.idealize_dialog is None
    shell.set_section("curate")
    # The step line of the selected molecule is drawn on the dock.
    np.testing.assert_allclose(shell.trace_dock.idealized_path, np.full(N_FRAMES, 0.75))
    assert shell.trace_dock.idealization_curve.isVisible()
    # The menu action opens the same dialog.
    shell.idealize_project_action.trigger()
    assert shell.idealize_dialog is not None
    assert shell.idealize_dialog.replaces == "The fit replaces the stored vbconhmm model."


@pytest.mark.gui
@_needs_qt
def test_cancel_in_the_window_leaves_the_project_unchanged(shell, qtbot, tmp_path, sidecar):
    from tether.project.idealize import list_idealizations

    project, _keys = _store(tmp_path)
    assert shell.load_project(project.path) is not None
    sidecar.gate = threading.Event()
    assert shell.idealize_project(_fit())
    try:
        qtbot.waitUntil(sidecar.started.is_set, timeout=5000)
        shell.busy_indicator.cancel_button.click()
    finally:
        sidecar.gate.set()
    qtbot.waitUntil(lambda: not shell.is_idealizing, timeout=10_000)
    assert len(sidecar.calls) == 1  # it stopped before the next state count
    assert list_idealizations(project) == []
    assert shell.status_message == "Idealize project cancelled: the project is unchanged"
    assert shell.curation_project is not None  # the session is still writable


@pytest.mark.gui
@_needs_qt
def test_cancel_in_the_dialog_says_what_was_kept(shell, qtbot, tmp_path, sidecar) -> None:
    from tether.project.idealize import list_idealizations

    project, _keys = _store(tmp_path)
    assert shell.load_project(project.path) is not None
    dialog = shell.show_idealize_dialog()
    sidecar.gate = threading.Event()
    dialog.ok_button.click()
    try:
        qtbot.waitUntil(sidecar.started.is_set, timeout=5000)
        dialog.cancel_fit_button.click()
        assert not dialog.cancel_fit_button.isEnabled()
        assert dialog.stage.startswith("Cancelling")
    finally:
        sidecar.gate.set()
    qtbot.waitUntil(lambda: not shell.is_idealizing, timeout=10_000)
    assert list_idealizations(project) == []
    assert dialog.summary == (
        "The fit was cancelled. No model was written. The project has no idealization model."
    )
    assert not dialog.analyze_button.isEnabled()  # nothing to show
    assert shell.status_message == "Idealize project cancelled: the project is unchanged"


@pytest.mark.gui
@_needs_qt
def test_refit_stale_only_from_the_dialog(shell, qtbot, tmp_path, sidecar) -> None:
    project, _keys = _stale_store(tmp_path, stale=[False, True, False])
    assert shell.load_project(project.path) is not None
    dialog = shell.show_idealize_dialog()
    dialog.set_choice(_fit(method="ebhmm", stale_only=True))
    assert not dialog.ok_button.isEnabled()
    assert "no ebhmm model" in dialog.reason
    dialog.set_choice(_fit(stale_only=True))
    assert dialog.ok_button.isEnabled()
    dialog.ok_button.click()
    qtbot.waitUntil(lambda: not shell.is_idealizing, timeout=10_000)
    assert shell.status_message == (
        "Refitted the vbconhmm model (consensus VB-HMM): 2 states, 3 molecules fitted, "
        "1 of them stale"
    )
    assert dialog.summary == (
        "Refitted 3 molecules with consensus VB-HMM, 1 of them stale. Model vbconhmm: "
        "2 states.\nSkipped: none."
    )
    assert project.stale_idealization_keys("vbconhmm") == []


@pytest.mark.gui
@_needs_qt
def test_show_in_analyze_chooses_the_model_the_fit_wrote(shell, qtbot, tmp_path, sidecar):
    """Analyze opens on the new model, not on the one chosen there before (#1971 review)."""
    project, _keys = _stale_store(tmp_path, stale=[False, False, False])
    assert shell.load_project(project.path) is not None
    section = shell.analysis_section
    section.set_model("vbconhmm")
    dialog = shell.show_idealize_dialog()
    dialog.set_choice(_fit(method="ebhmm"))
    dialog.ok_button.click()
    qtbot.waitUntil(lambda: not shell.is_idealizing, timeout=10_000)
    assert dialog.state == "done" and "Model ebhmm" in dialog.summary
    assert section.model_name == "vbconhmm"  # the choice stands until the button
    dialog.analyze_button.click()
    assert shell.section == "analyze"
    assert section.model_name == "ebhmm"


@pytest.mark.gui
@_needs_qt
def test_a_dialog_left_open_never_fits_another_project(shell, qtbot, tmp_path, sidecar):
    """A modeless dialog goes with its project, and never fits the next one (#1971 review)."""
    from tether.project.idealize import list_idealizations

    (tmp_path / "a").mkdir()
    (tmp_path / "b").mkdir()
    first, _ = _store(tmp_path / "a")
    second, _ = _store(tmp_path / "b")
    assert shell.load_project(first.path) is not None
    dialog = shell.show_idealize_dialog()
    assert dialog is not None and dialog.dialog.isVisible()
    assert shell.load_project(second.path) is not None
    # Its facts are those of the first project: it closes when the second opens.
    assert not dialog.dialog.isVisible() and shell.idealize_dialog is None
    # A Run that reaches it anyway fits nothing.
    dialog.ok_button.click()
    assert not shell.is_idealizing and sidecar.calls == []
    assert "the open project changed" in shell.status_message
    assert list_idealizations(second) == [] and list_idealizations(first) == []
    # Closing the project closes a dialog opened on it as well.
    dialog = shell.show_idealize_dialog()
    assert dialog is not None and dialog.dialog.isVisible()
    assert shell.close_project()
    assert not dialog.dialog.isVisible() and shell.idealize_dialog is None


@pytest.mark.gui
@_needs_qt
def test_a_missing_sidecar_is_named_before_a_fit_starts(shell, tmp_path, monkeypatch) -> None:
    from tether.gui.about import docs_page_url
    from tether.gui.idealize_project import SIDECAR_MISSING

    project, _keys = _store(tmp_path)
    assert shell.load_project(project.path) is not None
    monkeypatch.setattr(
        service, "sidecar_problem", lambda *_a: "no sidecar interpreter: set TETHER_SIDECAR_PYTHON"
    )
    dialog = shell.show_idealize_dialog()
    assert not dialog.ok_button.isEnabled()
    assert dialog.reason == SIDECAR_MISSING
    assert not dialog.locate_button.isHidden()
    assert not dialog.install_guide.isHidden()
    assert docs_page_url("docs/install.md") in dialog.install_guide.text()
    _assert_plain(dialog.texts())


def _missing_until_located(monkeypatch, located: list) -> None:
    """The usual search finds no sidecar; a located interpreter passes the quick check."""

    def problem(sidecar_python=None):
        if sidecar_python is None:
            return "no sidecar interpreter: pass sidecar_python= or set TETHER_SIDECAR_PYTHON"
        located.append(sidecar_python)
        return None

    monkeypatch.setattr(service, "sidecar_problem", problem)


@pytest.mark.gui
@_needs_qt
def test_locate_refuses_a_path_with_the_reason_and_takes_a_valid_one(
    shell, qtbot, tmp_path, monkeypatch, sidecar
) -> None:
    """**Locate…** keeps Run off for a path it refuses; a valid one enables Run and is stored."""
    from pyqtgraph.Qt import QtWidgets

    from tether.gui.preferences import sidecar_python

    project, _keys = _store(tmp_path)
    assert shell.load_project(project.path) is not None
    checked: list[str] = []
    _missing_until_located(monkeypatch, checked)
    dialog = shell.show_idealize_dialog()
    assert not dialog.ok_button.isEnabled()

    missing = tmp_path / "nowhere" / "python"
    assert dialog.locate(missing) == f"{missing} does not exist."
    assert dialog.located == f"Not used: {missing} does not exist."
    assert not dialog.ok_button.isEnabled() and dialog.reason
    assert sidecar_python() is None  # nothing stored

    interpreter = _python(tmp_path / "envs" / "sidecar")
    chosen: list[str] = []

    def pick(_parent, caption, _start, *_args, **_kwargs):
        chosen.append(caption)
        return str(interpreter), ""

    # The button opens a file dialog, which returns the chosen python file.
    monkeypatch.setattr(QtWidgets.QFileDialog, "getOpenFileName", pick)
    dialog.locate_button.click()
    assert chosen == ["Locate the sidecar's Python"]
    assert checked == [str(interpreter)]
    assert dialog.ok_button.isEnabled() and dialog.reason == ""
    assert not dialog.locate_button.isHidden()  # kept, to replace the choice
    assert not dialog.forget_button.isHidden()
    assert dialog.install_guide.isHidden()
    assert dialog.located == f"Using {interpreter}. It is stored for the next fits."
    assert dialog.choice() == _fit(sidecar_python=str(interpreter))
    assert sidecar_python() == interpreter
    _assert_plain(dialog.texts())


@pytest.mark.gui
@_needs_qt
def test_the_located_sidecar_is_used_at_the_next_start(
    shell, qtbot, tmp_path, monkeypatch, sidecar
) -> None:
    """A stored interpreter is the one the next dialog checks and the next fit starts."""
    from tether.gui.preferences import set_sidecar_python

    project, _keys = _store(tmp_path)
    assert shell.load_project(project.path) is not None
    _missing_until_located(monkeypatch, [])
    interpreter = _python(tmp_path / "sidecar")
    set_sidecar_python(interpreter)  # as a Locate… of an earlier session left it
    probed: list[object] = []

    def probe(supervision):
        probed.append(supervision.sidecar_python)
        return ProbeResult(True, "fake")

    monkeypatch.setattr(service, "_probe", probe)
    dialog = shell.show_idealize_dialog()
    assert dialog.ok_button.isEnabled()
    assert dialog.located == f"Using {interpreter}, chosen with Locate…."
    assert not dialog.locate_button.isHidden()
    dialog.ok_button.click()
    qtbot.waitUntil(lambda: not shell.is_idealizing, timeout=10_000)
    assert [str(p) for p in probed] == [str(interpreter)]
    assert dialog.state == "done" and dialog.summary.startswith("Fitted 1 molecules")
    # A fit started without the dialog uses it too.
    assert shell.idealize_project(_fit(nstates=2))
    qtbot.waitUntil(lambda: not shell.is_idealizing, timeout=10_000)
    assert [str(p) for p in probed] == [str(interpreter)] * 2


@pytest.mark.gui
@_needs_qt
def test_a_failed_probe_writes_nothing_and_gives_the_remedy(
    shell, qtbot, tmp_path, sidecar, monkeypatch
) -> None:
    from tether.gui.idealize_project import SIDECAR_REMEDY
    from tether.project.idealize import list_idealizations

    project, _keys = _store(tmp_path)
    assert shell.load_project(project.path) is not None
    monkeypatch.setattr(service, "_probe", lambda _s: ProbeResult(False, "it did not start"))
    assert shell.idealize_project(_fit())
    qtbot.waitUntil(lambda: not shell.is_idealizing, timeout=10_000)
    assert sidecar.calls == []
    assert list_idealizations(project) == []
    assert shell.status_message == (
        f"Idealize project failed: the sidecar is not available: it did not start. {SIDECAR_REMEDY}"
    )


@pytest.mark.gui
@_needs_qt
def test_a_failed_fit_in_the_dialog_says_what_was_kept(
    shell, qtbot, tmp_path, sidecar, monkeypatch
) -> None:
    from tether.gui.idealize_project import SIDECAR_REMEDY

    project, _keys = _stale_store(tmp_path, stale=[False, True])
    assert shell.load_project(project.path) is not None
    detail = "no sidecar interpreter: pass sidecar_python= or set TETHER_SIDECAR_PYTHON"
    monkeypatch.setattr(service, "_probe", lambda _s: ProbeResult(False, detail))
    dialog = shell.show_idealize_dialog()
    dialog.ok_button.click()
    qtbot.waitUntil(lambda: not shell.is_idealizing, timeout=10_000)
    assert dialog.summary == (
        f"The fit failed: the sidecar did not start. {SIDECAR_REMEDY} No model was written. "
        "The project keeps its models: vbconhmm."
    )
    assert dialog.analyze_button.isEnabled()  # the kept model can be shown
    _assert_plain(dialog.texts())


@pytest.mark.gui
@_needs_qt
def test_a_fixed_state_count_from_the_dialog_is_the_count_stored(
    shell, qtbot, tmp_path, sidecar
) -> None:
    """*Fixed* and the spinbox reach the fitter and the store; the spinbox is off otherwise."""
    from pyqtgraph.Qt import QtCore, QtWidgets

    from tether.project.idealize import read_idealization

    project, keys = _store(tmp_path)
    assert shell.load_project(project.path) is not None
    dialog = shell.show_idealize_dialog()
    radios = {b.text(): b for b in dialog.dialog.findChildren(QtWidgets.QRadioButton)}
    (spinbox,) = dialog.dialog.findChildren(QtWidgets.QSpinBox)
    (stale_only,) = dialog.dialog.findChildren(QtWidgets.QCheckBox)
    assert radios["Automatic (largest ELBO)"].isChecked()
    assert not spinbox.isEnabled()  # Automatic: the count is not the user's
    qtbot.mouseClick(radios["Fixed"], QtCore.Qt.MouseButton.LeftButton)
    assert spinbox.isEnabled()
    stale_only.setChecked(True)
    assert not spinbox.isEnabled()  # refit stale only: the stored model's own count
    stale_only.setChecked(False)
    assert spinbox.isEnabled()
    spinbox.setValue(3)
    assert dialog.choice() == _fit(nstates=3)
    assert dialog.ok_button.isEnabled()
    dialog.ok_button.click()
    qtbot.waitUntil(lambda: not shell.is_idealizing, timeout=10_000)
    assert sidecar.calls == [(3, "vbconhmm", [keys[0]])]  # one fit, at nstates=3
    stored = read_idealization(project, "vbconhmm")
    assert stored.nstates == 3
    assert stored.nstates_selected_by == "fixed"


@pytest.mark.gui
@_needs_qt
def test_a_located_sidecar_that_does_not_start_can_be_replaced_or_forgotten(
    shell, qtbot, tmp_path, monkeypatch, sidecar
) -> None:
    """A file can pass the check and not start: Locate… and Use the default stay reachable."""
    from tether.gui.idealize_project import SIDECAR_MISSING
    from tether.gui.preferences import set_sidecar_python, sidecar_python

    project, _keys = _store(tmp_path)
    assert shell.load_project(project.path) is not None
    _missing_until_located(monkeypatch, [])
    interpreter = _python(tmp_path / "other-env")  # a Python without tMAVEN in it
    set_sidecar_python(interpreter)
    monkeypatch.setattr(service, "_probe", lambda _s: ProbeResult(False, "no module tmaven"))
    dialog = shell.show_idealize_dialog()
    dialog.ok_button.click()
    qtbot.waitUntil(lambda: not shell.is_idealizing, timeout=10_000)
    assert dialog.summary.startswith("The fit failed: the sidecar did not start.")
    dialog.dialog.close()
    # The remedy the failure names is there when the dialog opens again.
    again = shell.show_idealize_dialog()
    assert again is not dialog
    assert not again.locate_button.isHidden() and not again.forget_button.isHidden()
    _assert_plain(again.texts())
    replacement = _python(tmp_path / "sidecar")
    assert again.locate(replacement) is None
    assert sidecar_python() == replacement
    again.forget_button.click()
    assert sidecar_python() is None
    assert again.reason == SIDECAR_MISSING  # the usual search finds none here
    assert again.forget_button.isHidden() and not again.locate_button.isHidden()
    assert not again.install_guide.isHidden()
    assert again.choice() == _fit()


@pytest.mark.gui
@_needs_qt
def test_the_dialog_states_the_rule_of_the_undecided_it_fits(shell, tmp_path, sidecar) -> None:
    project, _keys = _store(tmp_path, n=4)
    _finish(project, "leave_out")
    assert shell.load_project(project.path) is not None
    dialog = shell.show_idealize_dialog()
    assert dialog is not None
    assert dialog.scope == "Fitted: accepted only; 2 undecided left out."
    dialog.set_exclude_rejected(False)
    assert dialog.scope == "Fitted: accepted and rejected; 2 undecided left out."
    # A refit uses the settings the model stored: the line does not apply.
    dialog.set_choice(_fit(stale_only=True))
    assert dialog.scope == ""
    _assert_plain(dialog.texts())
    dialog.dialog.close()


@pytest.mark.gui
@_needs_qt
def test_an_open_dialog_follows_a_finish_and_a_reopen(
    shell, tmp_path, sidecar, monkeypatch
) -> None:
    """Greptile review on #2056: the modeless dialog states the rule the fit will read."""
    project, _keys = _store(tmp_path, n=4)
    assert shell.load_project(project.path) is not None
    assert shell.set_curator_name("A. Curator")
    dialog = shell.show_idealize_dialog()
    assert dialog is not None
    before = dialog.scope
    monkeypatch.setattr(shell, "ask_undecided", lambda _name, _n: "keep")
    assert shell.finish_curation()
    assert dialog.scope == "Fitted: accepted and undecided; 2 undecided kept."
    assert shell.reopen_curation()
    assert dialog.scope == before
    dialog.dialog.close()


@pytest.mark.gui
@_needs_qt
def test_an_open_dialog_follows_an_accept_that_ends_a_finish(shell, tmp_path, sidecar) -> None:
    """Codex review on #2056: the counts that decide whether Run starts follow curation too."""
    from _analysis_store import build_store_with_channels

    rng = np.random.default_rng(3)
    donor = rng.uniform(400.0, 800.0, size=(3, N_FRAMES))
    acceptor = rng.uniform(200.0, 600.0, size=(3, N_FRAMES))
    project, keys = build_store_with_channels(tmp_path, donor, acceptor, name="fit.tether")
    project.reject(keys[1])
    _finish(project, "keep")  # no molecule accepted; the 2 undecided kept
    assert shell.load_project(project.path) is not None
    dialog = shell.show_idealize_dialog()
    assert dialog is not None and dialog.reason == ""
    # An accept behind the modeless dialog ends the finish: 1 accepted, none kept.
    shell._curation_project.accept(keys[0])
    shell._refresh_idealize_rule()
    assert dialog.reason == ""
    assert dialog.scope == "Fitted: accepted only; 1 undecided left out (curation not finished)."
    dialog.dialog.close()


@pytest.mark.gui
@_needs_qt
def test_a_window_modal_dialog_turns_modeless_when_its_fit_starts(qapp, qtbot) -> None:
    """Whoever opened it, the dialog does not block the window while the fit runs."""
    from pyqtgraph.Qt import QtCore, QtWidgets

    from tether.gui.idealize_project import FitProgress, IdealizeProjectDialog

    window = QtWidgets.QWidget()
    qtbot.addWidget(window)
    dialog = IdealizeProjectDialog(_facts(), parent=window)
    dialog.dialog.open()  # window-modal
    assert dialog.dialog.windowModality() == QtCore.Qt.WindowModality.WindowModal
    dialog.start_running(FitProgress(_fit()), cancel=lambda: None)
    assert dialog.dialog.windowModality() == QtCore.Qt.WindowModality.NonModal
    assert dialog.dialog.isVisible() and dialog.running
    dialog.dialog.close()


# --- the state count of each molecule after a fit (#1972) -------------------------------


class _ManyStateSidecar(_Sidecar):
    """The fake sidecar, but molecule ``j`` of the fit visits ``j + 1`` of its states."""

    def __call__(self, smd_path, *, nstates, model_type="vbconhmm", **kwargs):
        result = super().__call__(smd_path, nstates=nstates, model_type=model_type, **kwargs)
        means = result.model.means
        idealized = np.empty_like(result.model.idealized)
        for j in range(idealized.shape[0]):
            visited = means[: min(j + 1, means.size)]
            idealized[j] = np.resize(visited, idealized.shape[1])
        result.model.idealized = idealized
        return result


def _states_cell(shell, row: int) -> str:
    """The **States** cell of list row ``row``, as the table draws it."""
    from pyqtgraph.Qt import QtCore

    from tether.gui.molecule_list import COLUMNS

    table = shell.molecule_list
    column = [c.key for c in COLUMNS].index("states")
    index = table.model().index(table.table_row(row), column)
    return table.model().data(index, QtCore.Qt.ItemDataRole.DisplayRole)


@pytest.mark.gui
@_needs_qt
def test_the_states_column_counts_the_states_of_each_stored_path(
    shell, qtbot, tmp_path, monkeypatch
) -> None:
    from tether.idealize import NO_STATE
    from tether.project.idealize import read_idealization

    fake = _ManyStateSidecar()
    monkeypatch.setattr(service, "_runner", fake)
    monkeypatch.setattr(service, "_probe", lambda _supervision: ProbeResult(True, "fake"))
    monkeypatch.setattr(service, "sidecar_problem", lambda *_args: None)
    project, keys = _store(tmp_path, n=5)
    for key in keys[2:]:
        project.accept(key)  # molecules 0, 2, 3 and 4 are accepted; 1 is rejected
    assert shell.load_project(project.path) is not None
    shell.molecule_list.setCurrentRow(3)
    rows = {trace.molecule_key: row for row, trace in enumerate(shell._traces)}
    assert all(_states_cell(shell, row) in ("", None) for row in rows.values())

    assert shell.idealize_project(_fit(nstates=3))
    qtbot.waitUntil(lambda: not shell.is_idealizing, timeout=10_000)
    stored = read_idealization(project, "vbconhmm")
    assert len(stored.molecule_keys) == 4
    counts = []
    for index, key in enumerate(stored.molecule_keys):
        path = stored.state_paths[index]
        expected = np.unique(path[path != NO_STATE]).size
        counts.append(expected)
        assert _states_cell(shell, rows[key]) == str(expected), key
    assert sorted(counts) == [1, 2, 3, 3]  # the fake gives each molecule its own count
    # The rejected molecule was not fitted: its cell stays empty, never a zero.
    assert _states_cell(shell, rows[keys[1]]) in ("", None)
    # The selected molecule's path is drawn, and its histogram marks each state it visits.
    dock = shell.trace_dock
    selected = stored.molecule_keys.index(shell._traces[3].molecule_key)
    np.testing.assert_allclose(dock.state_marker_levels, np.unique(stored.idealized[selected]))


@pytest.mark.gui
@_needs_qt
def test_a_refit_without_a_molecule_empties_its_states_cell(
    shell, qtbot, tmp_path, monkeypatch
) -> None:
    from pyqtgraph.Qt import QtCore

    from tether.project.idealize import read_idealization

    fake = _ManyStateSidecar()
    monkeypatch.setattr(service, "_runner", fake)
    monkeypatch.setattr(service, "_probe", lambda _supervision: ProbeResult(True, "fake"))
    monkeypatch.setattr(service, "sidecar_problem", lambda *_args: None)
    project, keys = _store(tmp_path, n=4)
    project.accept(keys[2])  # molecules 0 and 2 are accepted
    assert shell.load_project(project.path) is not None
    rows = {trace.molecule_key: row for row, trace in enumerate(shell._traces)}
    assert shell.idealize_project(_fit(nstates=3))
    qtbot.waitUntil(lambda: not shell.is_idealizing, timeout=10_000)
    assert _states_cell(shell, rows[keys[0]]) not in ("", None)
    assert _states_cell(shell, rows[keys[2]]) not in ("", None)

    # Reject molecule 2, and fit the same method again: the new model replaces the old one
    # and leaves molecule 2 out, so its count goes too.
    shell.molecule_list.setCurrentRow(rows[keys[2]])
    qtbot.keyClick(shell.molecule_list, QtCore.Qt.Key.Key_Backspace)
    assert shell.idealize_project(_fit(nstates=3))
    qtbot.waitUntil(lambda: not shell.is_idealizing, timeout=10_000)
    stored = read_idealization(project, "vbconhmm")
    assert stored.molecule_keys == [keys[0]]
    assert _states_cell(shell, rows[keys[2]]) in ("", None)
    assert _states_cell(shell, rows[keys[0]]) == "1"  # the first molecule of the fit


# --- SCRATCH (#2007 diagnosis, reverted before review) ------------------------------------

if os.environ.get("TETHER_2007_TRACE"):
    import time
    import traceback

    @pytest.fixture(autouse=True)
    def _trace_2007(request, monkeypatch):
        from pytestqt.qtbot import QtBot
        from pyqtgraph.Qt import QtCore

        from tether.gui.shell import TetherShell
        from tether.gui.task_service import TaskService

        worker = os.environ.get("PYTEST_XDIST_WORKER", "serial")
        out = open(  # noqa: SIM115
            Path(os.environ["TETHER_2007_TRACE"]) / f"trace-{worker}.log", "a", buffering=1
        )
        name = request.node.name
        t0 = time.perf_counter()
        lock = threading.Lock()

        def log(msg: str) -> None:
            with lock:
                out.write(f"[2007] {name} +{time.perf_counter() - t0:.3f} {msg}\n")

        def timed(owner, attr, label):
            real = getattr(owner, attr)

            def wrapper(*args, **kwargs):
                log(f"{label} start [{threading.current_thread().name}]")
                try:
                    return real(*args, **kwargs)
                finally:
                    log(f"{label} end")

            monkeypatch.setattr(owner, attr, wrapper)

        main = threading.main_thread().ident
        real_wait = QtBot.waitUntil

        def wait(self, callback, *, timeout=5000):
            log(f"wait start timeout={timeout}")
            gaps = {"last": time.perf_counter(), "max": 0.0}

            def beat():
                now = time.perf_counter()
                gaps["max"] = max(gaps["max"], now - gaps["last"])
                gaps["last"] = now

            heart = QtCore.QTimer()
            heart.setInterval(20)
            heart.timeout.connect(beat)
            heart.start()
            stop = threading.Event()

            def sample():
                started = time.perf_counter()
                while not stop.wait(1.0):
                    if time.perf_counter() - started < 2.0:
                        continue
                    frame = sys._current_frames().get(main)
                    if frame is None:
                        continue
                    stack = traceback.format_stack(frame)
                    keep = [line for line in stack if "/tether/" in line and "_pytest" not in line]
                    log("main-thread sample:\n" + "".join((keep or stack)[-8:]))

            sampler = threading.Thread(target=sample, daemon=True)
            sampler.start()
            try:
                return real_wait(self, callback, timeout=timeout)
            finally:
                stop.set()
                heart.stop()
                beat()
                log(f"wait end, longest main-thread gap {gaps['max']:.3f} s")

        monkeypatch.setattr(QtBot, "waitUntil", wait)
        timed(TetherShell, "load_project", "load_project")
        timed(TetherShell, "_finish_idealize", "finish_idealize")
        timed(TaskService, "start", "task_start")
        timed(TaskService, "_end", "task_end (poll applies the outcome)")
        timed(service, "run_held", "worker: run_held")
        log("call begins")
        yield
        log("call ends")
        out.close()
