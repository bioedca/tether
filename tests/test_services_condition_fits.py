# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""One fit for each condition: ``tether.services.condition_fits`` and its command (#2222).

The sidecar is faked, as in ``tests/test_cli_idealize.py``: each condition has its own canned
scores, so each one gets a state count of its own.
"""

from __future__ import annotations

import dataclasses
import threading
from pathlib import Path

import pytest

pytest.importorskip("numpy")
pytest.importorskip("h5py")

import h5py  # noqa: E402

from _analysis_store import (  # noqa: E402
    PARSED,
    _mols_traces_movie,
    build_store_with_channels,
    reg_map,
    to_str,
)
from test_cli_idealize import _channels, _digest, _edit, _fake_result  # noqa: E402
from tether import cli  # noqa: E402
from tether.idealize import read_smd  # noqa: E402
from tether.idealize.driver import SidecarError  # noqa: E402
from tether.idealize.supervisor import ProbeResult  # noqa: E402
from tether.imaging.extract import read_molecules, write_extraction  # noqa: E402
from tether.io.filename import ConditionKey  # noqa: E402
from tether.project import idealize as core  # noqa: E402
from tether.project import lock  # noqa: E402
from tether.project.conditions import (  # noqa: E402
    condition_labels,
    register_condition,
    rekey_condition,
)
from tether.project.core import Project  # noqa: E402
from tether.services import RequestRefused, SidecarUnavailable, recipe  # noqa: E402
from tether.services import condition_fits as service  # noqa: E402
from tether.services import idealize as idealize_service  # noqa: E402
from tether.services.condition_fits import ConditionFitsRequest  # noqa: E402

WT, MUTANT, LAST, EMPTY = (ConditionKey(construct_variant=c) for c in ("WT", "M 1", "C", "D"))
A, B, C, D = (key.condition_id() for key in (WT, MUTANT, LAST, EMPTY))
#: The state count that has the best canned score, for each condition.
BEST = {A: 2, B: 3, C: 1}
#: The rows of each condition: two movies of four molecules. Row 6 has no condition.
ROWS = {A: [0, 1, 4], B: [2, 5], C: [3], D: [7]}


@dataclasses.dataclass
class _Sidecar:
    """Answers each fit with the scores of its condition, and records which one it was."""

    condition_of: dict[str, str]
    fitted: list[tuple[str, int]] = dataclasses.field(default_factory=list)
    #: Called with the condition before each fit; it can raise.
    before: object = lambda condition: None

    def __call__(self, smd_path, *, nstates, model_type="vbconhmm", **_):
        (condition,) = {self.condition_of[i] for i in read_smd(smd_path).molecule_ids}
        self.fitted.append((condition, nstates))
        self.before(condition)
        score = -10.0 - abs(nstates - BEST[condition])
        return _fake_result(smd_path, nstates=nstates, model_type=model_type, elbo=score)


@dataclasses.dataclass
class _Store:
    path: Path
    ids: list[str]
    sidecar: _Sidecar

    def request(self, **fields) -> ConditionFitsRequest:
        return ConditionFitsRequest(project=str(self.path), **fields)

    def model(self, name: str) -> core.StoredIdealization:
        """The stored model, from the project opened again."""
        return core.read_idealization(Project.open(self.path), name)

    def rows(self, name: str) -> list[int]:
        return [self.ids.index(i) for i in self.model(name).molecule_ids]

    def models(self) -> list[str]:
        return core.list_idealizations(self.path)

    def held(self, request, **options) -> service.ConditionFitsResult:
        project = Project.open(self.path)
        project.acquire_lock()
        try:
            return service.run_held(request, project, **options)
        finally:
            project.release_lock()


@pytest.fixture
def store(tmp_path, monkeypatch) -> _Store:
    """Conditions WT, ``M 1``, C and D (its one molecule is rejected), on two movies.

    Molecule 2 of ``M 1`` has the ``molecule_key`` of molecule 0 of WT.
    """
    donor, acceptor = _channels()
    path = build_store_with_channels(tmp_path, donor, acceptor, name="p.tether")[0].path
    molecules, traces, movie = _mols_traces_movie(donor, acceptor)
    second = dataclasses.replace(movie, movie_id="mov-2", sha256="b" * 64)
    write_extraction(
        path,
        movie=second,
        molecules=molecules,
        traces=traces,
        parsed=PARSED,
        registration_map=reg_map(),
    )
    for key in (WT, MUTANT, LAST, EMPTY):
        register_condition(path, key)
    table = read_molecules(path)
    condition = [next((c for c, rows in ROWS.items() if i in rows), "") for i in range(8)]
    keys = [to_str(k) for k in table["molecule_key"]]
    keys[2] = keys[0]
    _edit(path, condition_id=condition, molecule_key=keys, curation_label=[1, 0, 1, 1, 1, 1, 1, -1])
    ids = [to_str(i) for i in table["molecule_id"]]
    sidecar = _Sidecar(dict(zip(ids, condition, strict=True)))
    monkeypatch.setattr(idealize_service, "_runner", sidecar)
    monkeypatch.setattr(idealize_service, "_probe", lambda sup: ProbeResult(True, "fake"))
    return _Store(path, ids, sidecar)


def _states(result: service.ConditionFitsResult) -> dict[str, str]:
    return {c.label: c.state for c in result.conditions}


# --- the plan -------------------------------------------------------------------------------


def test_the_plan_says_what_a_run_would_fit_and_writes_nothing(store) -> None:
    project = Project.open(store.path)
    project.set_frame_time("mov-1", 0.1)
    project.set_frame_time("mov-2", 0.2)
    before = _digest(store.path)

    plan = service.read_plan(store.request(), project)

    wt, mutant, last, empty = plan.conditions
    assert [c.condition_id for c in plan.conditions] == [A, B, C, D]
    assert [c.label for c in plan.conditions] == ["WT", "M 1", "C", "D"]
    names = ["WT_vbconhmm", "M-1_vbconhmm", "C_vbconhmm", "D_vbconhmm"]
    assert [c.model_name for c in plan.conditions] == names
    assert [store.ids.index(i) for i in wt.molecule_ids] == ROWS[A]
    assert (wt.n_undecided, wt.n_rejected, wt.n_left_out, wt.n_movies) == (1, 0, 0, 2)
    assert (empty.n_rejected, empty.molecule_ids, empty.n_movies) == (1, (), 0)
    assert empty.skipped == "it has no molecule to fit" and not wt.skipped
    assert plan.n_no_condition == 1
    # Both conditions with molecules of two movies are named, and neither is refused.
    assert wt.frame_times == mutant.frame_times == (0.1, 0.2) and last.frame_times == (0.1,)
    assert ["WT" in w for w in plan.warnings] == [True, False]
    assert "0.1 s, 0.2 s" in plan.warnings[0]
    # The rule of the application takes no undecided molecule.
    accepted = service.read_plan(store.request(conditions=("WT",)), project, accepted_only=True)
    assert [store.ids.index(i) for i in accepted.conditions[0].molecule_ids] == [0, 4]
    assert _digest(store.path) == before and not Path(f"{store.path}.lock").exists()


def test_the_plan_names_the_stored_model_that_has_the_name(store) -> None:
    service.run(store.request(conditions=("WT",)))
    project = Project.open(store.path)
    for choice, name in (("", "WT_vbconhmm"), ("replace", "WT_vbconhmm"), ("keep_both", None)):
        plan = service.read_plan(store.request(on_existing=choice), project)
        wt, mutant, *_ = plan.conditions
        assert wt.existing is not None and wt.existing[0] == "WT_vbconhmm"
        assert wt.replace_refusal == "" and mutant.existing is None
        assert wt.model_name == (name or "WT_vbconhmm_2")


def test_a_label_uses_the_other_fields_only_where_two_would_be_equal(store) -> None:
    dry, wet = (
        ConditionKey(construct_variant="WT", ligand="Mg", ligand_concentration=c) for c in (1.0, 5)
    )
    for key in (dry, wet):
        register_condition(store.path, key)
    ids = [dry.condition_id(), wet.condition_id(), B, "cond-unknown", PARSED.condition_id]
    _edit(store.path, condition_id=[*ids, "", "", ""])
    labels = condition_labels(store.path)
    assert list(labels) == ids  # in the order of the first molecule
    assert list(labels.values())[:4] == ["WT Mg 1", "WT Mg 5", "M 1", "cond-unknown"]
    # A condition that is not in /conditions yet gets its label from the file name.
    assert labels[PARSED.condition_id] == PARSED.key.construct_variant != ""


def test_a_longer_label_is_not_the_construct_of_another_condition(store) -> None:
    keys = [
        ConditionKey(construct_variant="WT", ligand="Mg"),
        ConditionKey(construct_variant="WT", ligand="Ca"),
        ConditionKey(construct_variant="WT Mg", dye="Cy3"),
    ]
    for key in keys:
        register_condition(store.path, key)
    ids = [key.condition_id() for key in keys]
    _edit(store.path, condition_id=[*ids, "", "", "", "", ""])
    assert list(condition_labels(store.path).values()) == ["WT Mg", "WT Ca", "WT Mg Cy3"]


def test_a_corrected_condition_is_in_the_plan_once(store) -> None:
    # The correction moves the molecules and leaves the row of the earlier condition.
    corrected = ConditionKey(construct_variant="WT", ligand="Mg")
    rekey_condition(store.path, A, corrected)
    plan = service.read_plan(store.request(), Project.open(store.path))
    assert [c.condition_id for c in plan.conditions] == [corrected.condition_id(), B, C, D]
    assert [c.label for c in plan.conditions] == ["WT", "M 1", "C", "D"]
    with pytest.raises(RequestRefused, match="no condition"):
        service.read_plan(store.request(conditions=(A,)), Project.open(store.path))


# --- the run --------------------------------------------------------------------------------


def test_each_condition_gets_a_model_of_its_own_molecules(store) -> None:
    result = service.run(store.request())

    assert _states(result) == {"WT": "saved", "M 1": "saved", "C": "saved", "D": "skipped"}
    assert store.models() == ["C_vbconhmm", "M-1_vbconhmm", "WT_vbconhmm"]
    for outcome, condition in zip(result.conditions, (A, B, C), strict=False):
        stored = store.model(outcome.model_name)
        assert store.rows(outcome.model_name) == ROWS[condition]
        assert stored.nstates == outcome.nstates == BEST[condition]
        assert outcome.n_molecules == len(ROWS[condition])
        assert stored.condition == core.FitCondition(condition, outcome.label)
    assert result.n_no_condition == 1 and not result.problem()


def test_a_label_longer_than_a_file_name_is_fitted_and_refitted(store) -> None:
    construct = "long construct " * 20
    rekey_condition(store.path, A, ConditionKey(construct_variant=construct))
    request = store.request(conditions=(construct,), nstates=2)
    (saved,) = service.run(request).conditions
    assert (saved.state, saved.reason) == ("saved", "") and len(saved.model_name) > 255
    before = store.model(saved.model_name)
    core.reidealize(Project.open(store.path), saved.model_name, _runner=store.sidecar)
    assert store.model(saved.model_name).molecule_ids == before.molecule_ids
    assert store.rows(saved.model_name) == ROWS[A]


def test_a_fixed_state_count_is_the_same_for_each_condition(store) -> None:
    result = service.run(store.request(nstates=2, method="ebhmm"))
    assert store.sidecar.fitted == [(A, 2), (B, 2), (C, 2)]
    assert {c.nstates for c in result.in_state("saved")} == {2}
    assert store.model("WT_ebhmm").nstates_selected_by == "fixed"


def test_a_failed_condition_loses_no_other_one_and_can_be_run_alone(store) -> None:
    def fail(condition):
        if condition == B:
            raise SidecarError("no convergence", transient=False)

    store.sidecar.before = fail
    result = service.run(store.request())
    assert _states(result) == {"WT": "saved", "M 1": "failed", "C": "saved", "D": "skipped"}
    (failed,) = result.unsaved
    assert failed.reason == "no convergence" and not result.stopped
    assert result.problem() == "1 of 3 conditions were not saved: M 1 (failed)"
    before = {name: store.model(name).created_utc for name in store.models()}
    assert sorted(before) == ["C_vbconhmm", "WT_vbconhmm"]

    store.sidecar.before = lambda condition: None
    again = service.run(store.request(conditions=(failed.condition_id,)))
    assert _states(again) == {"M 1": "saved"}
    assert store.rows("M-1_vbconhmm") == ROWS[B]
    assert {name: store.model(name).created_utc for name in before} == before


class _Cancel:
    """The part of a ``CancelToken`` that a run reads."""

    def __init__(self) -> None:
        self._event = threading.Event()

    @property
    def cancelled(self) -> bool:
        return self._event.is_set()

    def cancel(self) -> None:
        self._event.set()


def test_a_cancel_keeps_the_saved_models(store) -> None:
    cancel = _Cancel()
    store.sidecar.before = lambda condition: cancel.cancel() if condition == B else None
    result = store.held(store.request(nstates=1), cancel=cancel)
    states = {"WT": "saved", "M 1": "cancelled", "C": "not started", "D": "skipped"}
    assert _states(result) == states
    assert store.models() == ["WT_vbconhmm"] and result.stopped == "the run was cancelled"
    assert [c.label for c in result.unsaved] == ["M 1", "C"]


def test_a_cancel_before_the_first_save_changes_nothing(store) -> None:
    cancel = _Cancel()
    store.sidecar.before = lambda condition: cancel.cancel()
    before = _digest(store.path)
    result = store.held(store.request(), cancel=cancel)
    # It stopped between two state counts of the first condition.
    assert store.sidecar.fitted == [(A, 1)] and not result.in_state("saved")
    assert _digest(store.path) == before
    assert list(store.path.parent.glob("*.tmp")) == []


def test_the_steps_count_the_conditions_and_the_fits(store) -> None:
    steps: list[service.FitStep] = []
    store.held(store.request(conditions=("WT", "C"), nstates_grid="1,2"), on_step=steps.append)
    seen = [(s.condition, s.conditions, s.label, s.fit, s.fits, s.saving) for s in steps]
    assert seen == [
        (1, 2, "WT", 1, 2, False),
        (1, 2, "WT", 2, 2, False),
        (1, 2, "WT", 2, 2, True),
        (2, 2, "C", 1, 2, False),
        (2, 2, "C", 2, 2, False),
        (2, 2, "C", 2, 2, True),
    ]


def test_the_application_fits_the_molecules_of_now(store) -> None:
    # A person accepts a molecule while the first condition is fitted.
    def accept(condition):
        if condition == A:
            _edit(store.path, curation_label=[1, 0, 0, 1, 1, 1, 1, 1])

    store.sidecar.before = accept
    result = store.held(store.request(conditions=("WT", "M 1")), accepted_only=True)
    assert _states(result) == {"WT": "saved", "M 1": "saved"}
    assert store.rows("WT_vbconhmm") == [0, 4] and store.rows("M-1_vbconhmm") == [5]


def test_a_lost_lock_ends_the_run(store) -> None:
    taken = []

    def steal(condition):
        if condition == B and not taken:
            other = lock.LockIdentity(user="other", host="elsewhere", pid=1)
            taken.append(lock.acquire(store.path, identity=other, steal=True))

    store.sidecar.before = steal
    project = Project.open(store.path)
    project.acquire_lock()
    result = service.run_held(store.request(nstates=1), project)
    states = {"WT": "saved", "M 1": "failed", "C": "not started", "D": "skipped"}
    assert _states(result) == states
    assert result.stopped.startswith("the lock of the project was lost")
    assert store.models() == ["WT_vbconhmm"] and len(store.sidecar.fitted) == 2


def test_a_sidecar_that_cannot_start_ends_the_run(store, monkeypatch, capsys) -> None:
    def crash(condition):
        if condition == B:
            gone = ProbeResult(False, "the interpreter is gone")
            monkeypatch.setattr(idealize_service, "_probe", lambda sup: gone)
            raise SidecarError("crashed")

    store.sidecar.before = crash
    argv = ["idealize", str(store.path), "--each-condition", "--nstates", "1", "--max-restarts=0"]
    assert cli.main(argv) == 1
    assert store.models() == ["WT_vbconhmm"] and len(store.sidecar.fitted) == 2
    err = capsys.readouterr().err
    assert "the run stopped: the sidecar is not available: the interpreter is gone" in err

    # When it cannot start at all, nothing is written.
    before = _digest(store.path)
    with pytest.raises(SidecarUnavailable):
        service.run(store.request(conditions=("C",)))
    assert _digest(store.path) == before


# --- the names ------------------------------------------------------------------------------


def _whole_project_fit(store: _Store, name: str) -> None:
    core.idealize_molecules(
        store.path,
        nstates=1,
        model_name=name,
        _runner=lambda smd, **k: _fake_result(smd, elbo=-1.0, **_plain(k)),
    )


def _plain(options: dict) -> dict:
    return {k: options[k] for k in ("nstates", "model_type")}


def _mark_imported(store: _Store, name: str) -> None:
    with h5py.File(store.path, "r+") as f:
        f["idealization"][name].attrs["nstates_selected_by"] = "imported"


def test_replace_is_only_for_a_fit_of_the_same_condition(store) -> None:
    service.run(store.request(nstates=1))
    first = store.model("WT_vbconhmm").created_utc
    result = service.run(store.request(nstates=1, on_existing="replace"))
    assert len(result.in_state("saved")) == 3
    assert len(store.models()) == 3 and store.model("WT_vbconhmm").created_utc != first

    _whole_project_fit(store, "whole")
    cases = {
        "whole": "records no condition",
        "C_vbconhmm": "a fit of the condition C",
        "WT_ebhmm": "a fit with the method ebhmm",
    }
    service.run(store.request(nstates=1, method="ebhmm", conditions=(A,)))
    before, fits = _digest(store.path), len(store.sidecar.fitted)
    for name, reason in cases.items():
        request = store.request(
            conditions=("M 1", "WT"), model_names=("new", name), on_existing="replace"
        )
        with pytest.raises(RequestRefused, match=reason):
            service.run(request)
    _mark_imported(store, "WT_vbconhmm")
    changed = _digest(store.path)
    with pytest.raises(RequestRefused, match="imported from standalone tMAVEN"):
        service.run(store.request(on_existing="replace"))
    # Each one was refused before the first fit.
    assert len(store.sidecar.fitted) == fits and _digest(store.path) == changed != before


def test_an_existing_name_is_refused_or_both_are_kept(store) -> None:
    service.run(store.request(nstates=1))
    before = {name: store.model(name).created_utc for name in store.models()}
    with pytest.raises(RequestRefused, match="already has the model 'WT_vbconhmm'"):
        service.run(store.request())
    result = service.run(store.request(on_existing="keep_both"))
    names = ["WT_vbconhmm_2", "M-1_vbconhmm_2", "C_vbconhmm_2"]
    assert [c.model_name for c in result.in_state("saved")] == names
    assert {name: store.model(name).created_utc for name in before} == before


def test_two_conditions_never_get_the_same_name(store) -> None:
    # "M 1" and "M-1" are two labels that give one readable name.
    dash = ConditionKey(construct_variant="M-1")
    register_condition(store.path, dash)
    _edit(store.path, condition_id=[B, B, dash.condition_id(), dash.condition_id(), "", "", "", ""])
    project = Project.open(store.path)
    names = [c.model_name for c in service.read_plan(store.request(), project).conditions]
    assert names == ["M-1_vbconhmm", "M-1_vbconhmm_2"]
    # The name of a condition does not depend on which ones are chosen.
    one = service.read_plan(store.request(conditions=("M-1",)), project)
    assert [c.model_name for c in one.conditions] == names[1:]
    for choice in ("", "keep_both"):
        request = store.request(
            conditions=("M 1", "M-1"), model_names=("x", "x"), on_existing=choice
        )
        with pytest.raises(RequestRefused, match="M 1 and M-1 have the same model name 'x'"):
            service.run(request)


@pytest.mark.parametrize(
    ("fields", "message"),
    [
        ({"conditions": ("nope",)}, r"no condition 'nope' in the project \(known: WT"),
        ({"conditions": ("WT", A)}, "is given twice"),
        ({"conditions": ("D",)}, "no condition has a molecule to fit: D"),
        ({"conditions": ("WT",), "model_names": ("a", "b")}, "one name for each condition"),
        ({"conditions": ("WT",), "model_names": ("a/b",)}, "is not allowed"),
        ({"on_existing": "overwrite"}, "on_existing must be"),
        ({"method": "vbfret"}, "method must be one of"),
        ({"nstates": 2, "nstates_grid": "1,2"}, "not both"),
    ],
)
def test_a_bad_request_is_refused_before_any_fit(store, fields, message) -> None:
    before = _digest(store.path)
    with pytest.raises(RequestRefused, match=message):
        service.run(store.request(**fields))
    assert _digest(store.path) == before and not store.sidecar.fitted


# --- the record -----------------------------------------------------------------------------


def test_a_fit_of_one_condition_records_it_and_a_refit_keeps_it(store) -> None:
    argv = ["idealize", str(store.path), "--nstates", "1"]
    # The option of today and the new one, each with a name of its own.
    assert cli.main([*argv, "--condition", A, "--model-name", "mine"]) == 0
    named = ["--each-condition", "--condition", "M 1", "--model-name", "theirs"]
    assert cli.main([*argv, *named]) == 0
    assert store.model("mine").condition == core.FitCondition(A, "WT")
    assert store.model("theirs").condition == core.FitCondition(B, "M 1")

    # The condition is corrected after the fit, and the refit keeps what the model recorded.
    Project.open(store.path).rekey_condition(A, ConditionKey(construct_variant="WT2"), labeler="x")
    core.reidealize(
        store.path, "mine", _runner=lambda smd, **k: _fake_result(smd, elbo=-1.0, **_plain(k))
    )
    assert store.model("mine").condition == core.FitCondition(A, "WT")
    assert store.rows("mine") == ROWS[A]


def test_the_record_is_two_attributes_more_and_nothing_else(store) -> None:
    # An older Tether reads a model by the names it knows, so it passes over the two.
    _whole_project_fit(store, "whole")
    service.run(store.request(conditions=("WT",), nstates=1))
    with h5py.File(store.path, "r") as f:
        whole, wt = (f["idealization"][name] for name in ("whole", "WT_vbconhmm"))
        assert set(wt.attrs) - set(whole.attrs) == {"condition_id", "condition_label"}
        assert set(whole.attrs) <= set(wt.attrs) and set(wt) == set(whole)
    assert store.model("whole").condition is None
    origins = core.read_model_origins(store.path)
    assert origins["whole"] == core.ModelOrigin("vbconhmm", None, False)
    with pytest.raises(ValueError, match="condition_id"):
        stored = store.model("whole")
        fields = {f.name: getattr(stored, f.name) for f in dataclasses.fields(stored)}
        selected_by = fields.pop("nstates_selected_by")
        core.write_idealization_model(
            store.path,
            **fields,
            dtype="FRET",
            selected_by=selected_by,
            overwrite=True,
            extra_attrs={"condition_id": "x"},
        )


# --- the command ----------------------------------------------------------------------------


def test_the_command_prints_the_table_and_says_when_a_condition_failed(store, capsys) -> None:
    def fail(condition):
        if condition == B:
            raise SidecarError("no convergence", transient=False)

    store.sidecar.before = fail
    argv = ["idealize", str(store.path), "--each-condition"]
    assert cli.main(argv) == 1
    out, err = capsys.readouterr()
    assert out.splitlines() == [
        f"{store.path}: 2 of 4 conditions fitted (vbconhmm)",
        "  condition  state    molecules  states  model",
        "  WT         saved    3          2       WT_vbconhmm",
        "  M 1        failed   -          -       -",
        "  C          saved    1          1       C_vbconhmm",
        "  D          skipped  -          -       -",
        "  not fitted: 1 molecule(s) with no condition",
    ]
    assert "tether idealize: M 1 failed: no convergence" in err
    assert "tether idealize: D skipped: it has no molecule to fit" in err
    assert "apparent E" in err

    # Only the failed one again, by its label. A skipped condition alone is not a failure.
    store.sidecar.before = lambda condition: None
    assert cli.main([*argv, "--condition", "M 1", "--condition", "D"]) == 0
    assert store.rows("M-1_vbconhmm") == ROWS[B]
    # The names exist now: refused, then both kept, then replaced.
    assert cli.main(argv) == 2
    assert "already has the model 'WT_vbconhmm'" in capsys.readouterr().err
    assert cli.main([*argv, "--keep-both"]) == 0 and len(store.models()) == 6
    assert cli.main([*argv, "--overwrite"]) == 0 and len(store.models()) == 6
    # The rejected molecule of D joins with the option that the command has today.
    BEST[D] = 1
    try:
        assert cli.main([*argv, "--condition", D, "--include-rejected"]) == 0
    finally:
        del BEST[D]
    assert store.rows("D_vbconhmm") == ROWS[D]


@pytest.mark.parametrize(
    ("options", "message"),
    [
        (["--each-condition", "--stale-only"], "--stale-only refits each stored model"),
        (["--each-condition", "--keep-both", "--overwrite"], "not both"),
        (["--each-condition", "--model-name", "x"], "needs exactly one --condition"),
        (["--keep-both"], "--keep-both needs --each-condition"),
    ],
)
def test_options_that_do_not_go_together_are_refused(store, options, message, capsys) -> None:
    assert cli.main(["idealize", str(store.path), *options]) == 2
    assert message in capsys.readouterr().err and store.models() == []


def test_the_command_fails_when_another_writer_holds_the_project(store, capsys) -> None:
    other = lock.LockIdentity(user="other", host="elsewhere", pid=1)
    lock.acquire(store.path, identity=other)
    assert cli.main(["idealize", str(store.path), "--each-condition"]) == 1
    assert "cannot take the lock" in capsys.readouterr().err and store.models() == []


def test_a_recipe_step_with_a_failed_condition_fails(store) -> None:
    def fail(condition):
        if condition != A:
            raise SidecarError("no convergence", transient=False)

    store.sidecar.before = fail
    result = service.run(store.request())
    text, deferred = recipe._result_outcome(result)
    assert text == "2 of 3 conditions were not saved: M 1 (failed), C (failed)" and not deferred
    assert recipe._result_fitted(result)
    nothing = service.run(store.request(conditions=("C",)))
    assert not recipe._result_fitted(nothing)
