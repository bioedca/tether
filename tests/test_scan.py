# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""A model scan: one job for each fit, and every candidate stored (#937, ADR-0181).

The sidecar is a stand-in that answers each fit from the SMD file it is given, so these tests
check what a scan gives to a fit and what it stores. ``tests/test_scan_sidecar.py`` compares
real fits with the maintainer's script.
"""

from __future__ import annotations

import ast
import hashlib
import shutil
import threading
from contextlib import contextmanager
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

pytest.importorskip("h5py")

import h5py  # noqa: E402

from test_analysis_sets import (  # noqa: E402, PLC2701
    MODEL,
    OWNER,
    _definition,
    _edit,
    _frozen,
    _store,
)
from tether import cli  # noqa: E402
from tether.analysis.capabilities import NO_PARITY_EVIDENCE, parity_mark  # noqa: E402
from tether.idealize import IdealizationResult, StateModel, read_smd  # noqa: E402
from tether.idealize import scan as rules  # noqa: E402
from tether.idealize.driver import SidecarError  # noqa: E402
from tether.idealize.supervisor import ProbeResult  # noqa: E402
from tether.imaging.extract import read_molecules, read_traces  # noqa: E402
from tether.io.filename import ConditionKey, parse_filename  # noqa: E402
from tether.project import Project, approvals, jobs, lock  # noqa: E402
from tether.project import _guarded_publish as publish  # noqa: E402, PLC2701
from tether.project import analysis_sets as sets  # noqa: E402
from tether.project import idealize as core  # noqa: E402
from tether.project import readiness as rd  # noqa: E402
from tether.project import scan as store  # noqa: E402
from tether.project import scan_active as active  # noqa: E402
from tether.project.conditions import register_condition  # noqa: E402
from tether.project.correction_states import _transition_lock  # noqa: E402, PLC2701
from tether.project.export import export_subset_tether  # noqa: E402
from tether.project.labels import reject  # noqa: E402
from tether.services import recipe  # noqa: E402
from tether.services import scan as service  # noqa: E402
from tether.services.base import CommandFailed, RequestRefused  # noqa: E402
from tether.services.idealize import IdealizeRequest, SidecarUnavailable  # noqa: E402
from tether.services.plots import idealization_models  # noqa: E402

_TMAVEN_TYPES = {
    "vbconhmm": "vb Consensus HMM",
    "ebhmm": "eb HMM",
    "vbgmm": "vb GMM",
    "kmeans_vbhmm": "kmeans + vb HMM",
    "vbfret": "vb HMM_model selection",
    "kmeans": "kmeans",
    "mlgmm": "ml GMM",
    "kmeans_mlhmm": "kmeans + ml HMM",
    "threshold_vbhmm": "threshold + vb HMM",
    "threshold_vbconhmm": "threshold + vbConsensus",
    "mlhmm": "ml HMM",
}
#: The families that fit each trace first, and those that share no states.
_EACH_TRACE = ("kmeans_vbhmm", "vbfret", "kmeans_mlhmm", "threshold_vbhmm", "mlhmm")
_OWN_STATES = ("vbfret", "mlhmm")
#: The families whose score ranks no state count: it is absent, it says nothing of the last stage,
#: or it is a log-likelihood alone (#936, #939).
_UNRANKED = ("kmeans_vbhmm", "kmeans", "mlgmm", "kmeans_mlhmm", "threshold_vbhmm", "mlhmm")
#: The score of a stand-in fit, best at two states.
_ELBO = {1: -30.0, 2: -10.0, 3: -12.0}


def _fit(raw, windows, nstates: int, family: str) -> StateModel:
    """The states of ``raw``, evenly spread over its FRET range, with each frame in one.

    The score is where tMAVEN puts that of each family: in the model, in the model of each trace,
    or in the consensus VB-HMM before a threshold. K-means has none.
    """
    fret = raw[:, :, 1] / raw.sum(axis=2)
    means = np.linspace(np.nanmin(fret), np.nanmax(fret), nstates + 2)[1:-1]
    levels = np.full(fret.shape, np.nan)
    for i, (first, last) in enumerate(windows):
        near = np.abs(fret[i, first:last, None] - means).argmin(axis=1)
        levels[i, first:last] = means[near]
    common = {"model_type": _TMAVEN_TYPES[family], "nstates": nstates}
    score = {"log_likelihood" if "ml" in family else "elbo": _ELBO[nstates]}
    traces = consensus = None
    if family in _EACH_TRACE:
        traces = {
            i: StateModel(**common, means=means, idealized=levels[i], **score)
            for i in range(len(raw))
        }
    elif family == "threshold_vbconhmm":
        consensus = StateModel(**common, means=means, **score)
    own = {} if traces or consensus or family == "kmeans" else score
    return StateModel(
        **common,
        **own,
        means=np.full(nstates, np.nan) if family in _OWN_STATES else means,
        variances=np.full(nstates, 0.01),
        tmatrix=np.eye(nstates),
        norm_tmatrix=np.eye(nstates),
        idealized=levels,
        ran=np.arange(len(raw), dtype="int64"),
        frac=np.full(nstates, 1.0 / nstates),
        trace_level=traces,
        consensus=consensus,
    )


class _Sidecar:
    """Fits what it is given, and keeps it. ``broken`` names the state counts that fail."""

    def __init__(self) -> None:
        self.calls: list[dict] = []
        self.broken: set[int] = set()
        self.after = lambda: None

    def __call__(self, smd_path, *, model_type, nstates, **options):
        smd = read_smd(smd_path)
        windows = np.stack([smd.pre_list, smd.post_list], axis=1)
        self.calls.append(
            {"family": model_type, "k": nstates, "raw": smd.raw, "windows": windows, **options}
        )
        if nstates in self.broken:
            raise SidecarError("the fit diverged", transient=False)
        model = _fit(smd.raw, windows, nstates, model_type)
        paths = {}
        if model_type in _OWN_STATES:
            paths = {i: np.zeros(smd.n_frames, dtype="int64") for i in range(len(windows))}
        self.after()
        status = {"ok": True, "iterations": 7, "seconds": 0.5}
        return IdealizationResult(model, paths, [], Path(smd_path), status)


@pytest.fixture
def sidecar(monkeypatch) -> _Sidecar:
    fake = _Sidecar()
    monkeypatch.setattr(service, "_runner", fake)
    monkeypatch.setattr(service, "_probe", lambda supervision: ProbeResult(True, "a stand-in"))
    return fake


@pytest.fixture
def frozen(tmp_path: Path) -> tuple[Path, sets.AnalysisSetVersion]:
    """One project with four molecules of one condition in a frozen set named ``WT``."""
    project, keys = _store(tmp_path, "one")
    with _locked(project):
        version = _frozen(project, _definition(keys))
    return project.path, version


class _locked:  # noqa: N801 - reads as a word in a with statement
    def __init__(self, project: Project) -> None:
        self.project = project

    def __enter__(self) -> Project:
        self.project.acquire_lock()
        return self.project

    def __exit__(self, *_: object) -> None:
        self.project.release_lock()


def _two_conditions(folder: Path, rows: str = "AAAB", *, shared: bool = True) -> Path:
    """A project whose molecules are of the constructs ``rows``; A and B can share a key.

    The last molecule is alone in its movie, as #934 needs for a shared ``molecule_key``.
    """
    project, keys = _store(folder, "one")
    ids = {}
    with _locked(project):
        for name in sorted(set(rows)):
            parsed = parse_filename(f"Bla_{name}-construct_T-box_35pM_tRNA_600nM_010.tif")
            variant = {"construct_variant": f"{name}-construct"}
            key = replace(parsed.key, **variant)
            register_condition(project.path, key)
            ids[name] = key.condition_id()
    changes = {"condition_id": [ids[r] for r in rows]}
    if shared:
        changes |= {
            "movie_id": ["mov-one"] * 3 + ["mov-b"],
            "molecule_key": [*keys[:3], keys[0]],
        }
    _edit(project.path, "molecules", **changes)
    return project.path


def _freeze(path: Path, **changes: object) -> sets.AnalysisSetVersion:
    keys = sorted({m["molecule_key"].decode() for m in read_molecules(path)})
    with _locked(Project.open(path)) as project:
        return _frozen(project, _definition(keys, **changes))


def _request(path: Path, **changes: object) -> service.ScanRequest:
    given = {"project": str(path), "analysis_set": "WT", "nstates": (1, 2, 3), "seed": 5}
    return service.ScanRequest(**{**given, **changes})


def _bytes(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


# --- the request, the jobs and the fits ----------------------------------------------------------


def test_a_scan_stores_one_job_and_one_candidate_for_each_fit(frozen, sidecar) -> None:
    path, version = frozen
    result = service.run(_request(path, families=("vbconhmm", "ebhmm"), nstates=(1, 2)))
    names = [f"all_{f}_K{k}" for f in ("vbconhmm", "ebhmm") for k in (1, 2)]
    assert [f.request.name for f in result.fits] == names
    assert result.failed == () == result.skipped
    stored = jobs.read_jobs(path)
    assert [(j.command, j.parts, j.state.value) for j in stored] == [
        ("scan fit", (name,), "done") for name in names
    ]
    recorded = {f"analysis_set_version:{version.instance}": version.identity}
    assert all(j.inputs == recorded for j in stored)
    assert not lock.lock_path(path).exists()

    candidates = store.read_scan_candidates(path)
    assert [c.name for c in candidates] == names
    for c, job, call in zip(candidates, stored, sidecar.calls, strict=True):
        assert (c.set_id, c.version, c.version_identity) == (
            version.set_id,
            version.version,
            version.identity,
        )
        assert c.facts.job_id == job.job_id and c.part.scope == "version"
        assert (c.facts.seed, c.facts.iterations, c.facts.seconds) == (5, 7, 0.5)
        assert (call["family"], call["k"], call["seed"]) == (c.facts.family, c.facts.nstates, 5)
        assert c.facts.settings == rules.scan_settings(c.facts.family)
        assert call["prefs"] == rules.tmaven_prefs(c.facts.settings)
        assert (c.score, c.model_type) == (_ELBO[c.facts.nstates], _TMAVEN_TYPES[c.facts.family])
        assert [i for _, i, _ in c.molecules] == [m.molecule_id for m in version.molecules]


def test_a_fit_takes_the_frozen_windows_and_the_corrected_traces(tmp_path, sidecar) -> None:
    project, keys = _store(tmp_path, "one")
    windows = [(0, 8), (1, 7), (0, 5), (2, 8)]
    _edit(project.path, "molecules", analysis_window=windows)
    with _locked(project):
        _frozen(project, _definition(keys))
    service.run(_request(project.path, nstates=(2,)))
    (call,) = sidecar.calls
    assert call["windows"].tolist() == [list(w) for w in windows]
    traces = read_traces(project.path)
    for channel, layer in enumerate(("donor_corrected", "acceptor_corrected")):
        np.testing.assert_array_equal(call["raw"][:, :, channel], traces[layer])
    model = store.read_scan_model(project.path, "all_vbconhmm_K2")
    outside = np.ones((4, 8), dtype=bool)
    for i, (first, last) in enumerate(windows):
        outside[i, first:last] = False
    assert (np.isnan(model.idealized) == outside).all()


def test_a_failed_fit_leaves_the_others_and_can_run_again_alone(frozen, sidecar) -> None:
    path, _ = frozen
    sidecar.broken = {2}
    result = service.run(_request(path))
    assert [f.state for f in result.fits] == ["done", "failed", "done"]
    (failed,) = result.failed
    assert "the fit diverged" in failed.error
    assert [c.facts.nstates for c in store.read_scan_candidates(path)] == [1, 3]
    assert [r.values["score_type"] for r in result.rows] == [
        "ELBO",
        "fit failed (see the job)",
        "ELBO",
    ]
    before = {c.name: c for c in store.read_scan_candidates(path)}

    sidecar.broken, sidecar.calls = set(), []
    again = service.retry(service.ScanRetryRequest(project=str(path), jobs=(failed.job_id[:8],)))
    assert [(c["k"], c["seed"]) for c in sidecar.calls] == [(2, 5)]
    assert [(f.job_id, f.state) for f in again.fits] == [(failed.job_id, "done")]
    after = {c.name: c for c in store.read_scan_candidates(path)}
    assert set(after) - set(before) == {"all_vbconhmm_K2"}
    assert all(after[name] == before[name] for name in before)
    with pytest.raises(RequestRefused, match="stored or running"):
        service.retry(service.ScanRetryRequest(project=str(path)))
    with pytest.raises(RequestRefused, match="is done"):
        service.retry(service.ScanRetryRequest(project=str(path), jobs=(failed.job_id,)))
    with pytest.raises(RequestRefused, match="no scan fit has the job id 'zz'"):
        service.retry(service.ScanRetryRequest(project=str(path), jobs=("zz",)))


def test_a_cancel_keeps_the_stored_candidates_and_the_rest_can_run_again(frozen, sidecar) -> None:
    path, _ = frozen
    token, seen = jobs.CancelToken(), []

    def on_fit(done: int, total: int) -> None:
        seen.append((done, total))
        if done == 1:
            sidecar.after = token.cancel  # while the second fit runs

    with _locked(Project.open(path)) as project:
        result = service.run_held(_request(path), project, cancel=token, on_fit=on_fit)
    assert [f.state for f in result.fits] == ["done", "cancelled", "cancelled"]
    assert len(sidecar.calls) == 2 and seen[0] == (0, 3)
    assert [c.name for c in store.read_scan_candidates(path)] == ["all_vbconhmm_K1"]
    sidecar.after = lambda: None
    again = service.retry(service.ScanRetryRequest(project=str(path)))
    assert [f.state for f in again.fits] == ["done", "done"]
    assert len(store.read_scan_candidates(path)) == 3


def test_a_scan_that_loses_the_lock_stops_and_stores_nothing_more(frozen, sidecar) -> None:
    path, _ = frozen
    thief = Project.open(path)

    def steal() -> None:
        if len(sidecar.calls) == 2:
            thief.steal_lock()  # while the second fit runs

    sidecar.after = steal
    with pytest.raises(CommandFailed, match="the scan stopped"):
        service.run(_request(path))
    thief.release_lock()
    assert len(sidecar.calls) == 2
    assert [c.name for c in store.read_scan_candidates(path)] == ["all_vbconhmm_K1"]
    assert service.scan_table(path)[-1].values["score_type"] == "fit queued"

    sidecar.after = lambda: None
    seen = []
    with _locked(Project.open(path)) as project:
        again = service.retry_held(
            service.ScanRetryRequest(project=str(path)),
            project,
            on_fit=lambda done, total: seen.append((done, total)),
        )
    assert [f.state for f in again.fits] == ["done", "done"]
    assert seen == [(0, 2), (1, 2)]
    assert len(store.read_scan_candidates(path)) == 3


def test_a_fit_with_no_state_path_is_a_failed_fit(frozen, sidecar, monkeypatch) -> None:
    path, _ = frozen

    def no_path(*args, **options):
        return replace(sidecar(*args, **options), state_paths={})

    monkeypatch.setattr(service, "_runner", no_path)
    (fit,) = service.run(_request(path, families=("vbfret",), nstates=(2,))).fits
    assert fit.state == "failed"
    assert "no state path" in fit.error
    assert not store.read_scan_candidates(path)


def test_a_retry_makes_no_second_fit_of_a_stored_candidate(frozen, sidecar) -> None:
    # A process can end between the write of the candidate and the write of its job.
    path, _ = frozen
    (fit,) = service.run(_request(path, nstates=(2,))).fits
    with h5py.File(path, "r+") as f:
        rows = f["settings"]["jobs"][()]
        rows["state"], rows["completed"] = "failed", "[]"
        f["settings"]["jobs"][()] = rows
    (again,) = service.retry(service.ScanRetryRequest(project=str(path))).fits
    assert (again.job_id, again.state) == (fit.job_id, "done")
    assert len(sidecar.calls) == 1 == len(store.read_scan_candidates(path))


@pytest.mark.parametrize(
    ("changes", "message"),
    [
        ({"analysis_set": "nobody"}, "no analysis set 'nobody'"),
        ({"version": 4}, "version 4 is not the latest"),
        ({"scope": "movie"}, "scope must be one of"),
        ({"conditions": ("A",)}, "the scope is the whole version"),
        ({"families": ("threshold",)}, "a family must be one of"),
        ({"families": ()}, "a family must be one of"),
        ({"families": ("ebhmm", "ebhmm")}, "a family is given twice"),
        ({"nstates": (0, 1)}, "each 1 or more"),
        ({"nstates": ()}, "one or more state counts"),
        ({"nstates": (2, 2)}, "a state count is given twice"),
        ({"seed": -1}, "seed must be from 0"),
        ({"settings": ("speed=3",)}, "not a setting of this scan"),
        ({"settings": ("maxiters=3.5",)}, "a whole number"),
        ({"settings": ("maxiters=5", "maxiters=6")}, "given twice"),
        ({"settings": ("clip_min=3",)}, "less than clip_max"),
        ({"settings": ("converge=0",)}, "more than 0"),
        ({"settings": ("clip=2",)}, "true or false"),
        ({"max_restarts": -1}, "max_restarts"),
        ({"scope": "condition", "conditions": ("nobody",)}, "no condition to fit"),
    ],
)
def test_a_request_that_is_not_valid_writes_nothing(frozen, sidecar, changes, message) -> None:
    path, _ = frozen
    before = _bytes(path)
    with pytest.raises(RequestRefused, match=message):
        service.run(_request(path, **changes))
    assert _bytes(path) == before and sidecar.calls == []


def test_a_set_with_no_version_or_with_changed_data_is_refused(tmp_path, sidecar) -> None:
    project, keys = _store(tmp_path, "one")
    with _locked(project):
        saved = sets.save_analysis_set(project, _definition(keys), _person())
    with pytest.raises(RequestRefused, match="freeze it first"):
        service.run(_request(project.path))
    with _locked(project):
        sets.freeze_analysis_set(project, saved.set_id, _person())
        reject(project.path, keys[0])
    with pytest.raises(RequestRefused, match="does not describe the data as it is now"):
        service.run(_request(project.path))


def _person():
    from tether.project.correction_states import Actor

    return Actor.person("A. Curator")


def test_an_interpreter_that_does_not_start_stops_a_scan_and_a_retry(
    frozen, sidecar, monkeypatch, tmp_path
) -> None:
    path, _ = frozen
    sidecar.broken = {2}
    service.run(_request(path, nstates=(2,)))
    before = _bytes(path)
    monkeypatch.undo()  # the real probe
    given = {"project": str(path), "sidecar_python": str(tmp_path / "no-python")}
    for start, request in (
        (service.run, _request(path, **given)),
        (service.retry, service.ScanRetryRequest(**given)),
    ):
        with pytest.raises(SidecarUnavailable, match="not available"):
            start(request)
    assert _bytes(path) == before


def test_a_scan_needs_the_sidecar_and_the_lock(frozen, sidecar, monkeypatch) -> None:
    path, _ = frozen
    before = _bytes(path)
    with monkeypatch.context() as patch:
        patch.setattr(service, "_probe", lambda supervision: ProbeResult(False, "no tMAVEN"))
        with pytest.raises(SidecarUnavailable, match="no tMAVEN"):
            service.run(_request(path))
    lock.acquire(path, identity=lock.LockIdentity(host="elsewhere", user="someone", pid=42))
    with pytest.raises(CommandFailed, match="cannot take the lock"):
        service.run(_request(path))
    assert _bytes(path) == before


# --- the conditions ------------------------------------------------------------------------------


@pytest.mark.parametrize("scope", list(sets.SetScope))
def test_each_condition_is_fitted_with_exactly_its_own_molecules(tmp_path, sidecar, scope) -> None:
    path = _two_conditions(tmp_path)
    version = _freeze(path, scope=scope)
    keys = [m.molecule_key for m in version.molecules]
    assert len(set(keys)) == 3 < len(keys)  # A and B share one molecule_key
    result = service.run(_request(path, scope="condition", nstates=(1, 2)))
    assert result.failed == () == result.skipped

    del version
    table = read_molecules(path)
    truth: dict[str, set[str]] = {}
    for row in table:
        truth.setdefault(row["condition_id"].decode(), set()).add(row["molecule_id"].decode())
    candidates = store.read_scan_candidates(path)  # opens the file again
    assert len(candidates) == 4
    for c in candidates:
        ids = [i for _, i, _ in c.molecules]
        assert len(ids) == len(set(ids)) and set(ids) == truth[c.part.condition_id]
        assert store.read_scan_model(path, c.name).molecule_ids == ids
        assert c.name == f"{c.part.label}_vbconhmm_K{c.facts.nstates}"
    assert {c.part.label for c in candidates} == {"A-construct", "B-construct"}
    assert sorted(len(call["raw"]) for call in sidecar.calls) == [1, 1, 3, 3]


def test_a_chosen_condition_with_no_molecule_is_skipped(tmp_path, sidecar) -> None:
    path = _two_conditions(tmp_path)
    _freeze(path)
    asked = _request(path, scope="condition", conditions=("B-construct", "Mutant"), nstates=(1,))
    result = service.run(asked)
    assert [f.request.condition_label for f in result.fits] == ["B-construct"]
    assert result.skipped == (("Mutant", "no molecule of this version has this condition"),)
    assert len(jobs.read_jobs(path)) == 1


def test_a_condition_group_is_one_fit_and_an_empty_one_is_skipped(tmp_path, sidecar) -> None:
    path = _two_conditions(tmp_path)
    ids = sorted({row["condition_id"].decode() for row in read_molecules(path)})
    groups = {"my pair": tuple((OWNER, i) for i in ids), "none": ((OWNER, "gone"),)}
    _freeze(path, groups=groups)
    result = service.run(_request(path, scope="condition", nstates=(2,)))
    (candidate,) = store.read_scan_candidates(path)
    assert (candidate.name, candidate.part.group) == ("my-pair_vbconhmm_K2", "my pair")
    assert len(candidate.molecules) == 4
    assert [name for name, _ in result.skipped] == ["none"]


def test_a_condition_that_is_in_a_group_is_refused_with_the_name_of_the_group(
    tmp_path, sidecar
) -> None:
    path = _two_conditions(tmp_path)
    ids = sorted({row["condition_id"].decode() for row in read_molecules(path)})
    _freeze(path, groups={"my pair": tuple((OWNER, i) for i in ids)})
    before = _bytes(path)
    for text in (ids[0], "A-construct"):
        for asked in ((text,), ("my pair", text)):
            with pytest.raises(RequestRefused, match="in the condition group 'my pair'"):
                service.run(_request(path, scope="condition", conditions=asked))
    assert _bytes(path) == before
    result = service.run(_request(path, scope="condition", conditions=("my pair",), nstates=(1,)))
    assert [f.state for f in result.fits] == ["done"]


def test_molecules_with_no_condition_are_reported(tmp_path, sidecar) -> None:
    path = _two_conditions(tmp_path, shared=False)
    a, b = sorted({row["condition_id"].decode() for row in read_molecules(path)})
    _edit(path, "molecules", condition_id=[a, a, b, ""])
    _freeze(path)
    result = service.run(_request(path, scope="condition", nstates=(1,)))
    assert len(result.fits) == 2
    assert result.skipped == (("(no condition)", "1 molecule(s) have no condition"),)


def test_one_condition_in_two_projects_is_two_fits_with_two_names(tmp_path, sidecar) -> None:
    project, keys = _store(tmp_path / "a", "one")
    other, theirs = _store(tmp_path / "b", "two")
    with _locked(project):
        ref = sets.link_project(project, other.path)
        _frozen(project, _definition(keys, members={OWNER: tuple(keys), ref: tuple(theirs)}))
    result = service.run(_request(project.path, scope="condition", nstates=(1,)))
    assert len({f.request.name for f in result.fits}) == 2
    for fit, stem in zip(result.fits, ("one", "two"), strict=True):
        assert fit.request.name.endswith(f"-{stem}_vbconhmm_K1")
    candidates = store.read_scan_candidates(project.path)
    found = {c.part.project: {ref for ref, _, _ in c.molecules} for c in candidates}
    assert found == {OWNER: {OWNER}, ref: {ref}}
    condition = candidates[0].part.condition_id
    with pytest.raises(RequestRefused, match="names more than one condition"):
        service.run(_request(project.path, scope="condition", conditions=(condition,)))


def _with_conditions(project: Project, *conditions: ConditionKey) -> list[str]:
    """Give each of the first molecules of ``project`` one of ``conditions``, the rest the last."""
    with _locked(project):
        for key in conditions:
            register_condition(project.path, key)
    ids = [key.condition_id() for key in conditions]
    _edit(project.path, "molecules", condition_id=[*ids, *ids[-1:] * (4 - len(ids))])
    return ids


_WT, _WT_MG = ConditionKey("WT"), ConditionKey("WT", ligand="Mg")


@pytest.mark.parametrize(
    ("conditions", "labels"),
    [
        (
            (_WT_MG, ConditionKey("WT", ligand="Ca"), ConditionKey("WT Mg", dye="Cy3")),
            ["WT Mg", "WT Ca", "WT Mg Cy3"],
        ),
        # These labels were different before #2445, and stay as they were.
        ((_WT, _WT_MG, ConditionKey("WT Mg")), ["WT", "WT Mg one", "WT Mg"]),
    ],
)
def test_a_longer_label_is_never_the_construct_of_another_condition(
    tmp_path, conditions, labels
) -> None:
    project, _ = _store(tmp_path, "one")
    _with_conditions(project, *conditions)
    parts = store.scan_parts(_freeze(project.path), each_condition=True)
    assert [p.label for p in parts] == labels


def test_one_condition_in_two_projects_of_one_file_name_has_two_labels(tmp_path) -> None:
    project, keys = _store(tmp_path / "a", "one")
    other, theirs = _store(tmp_path / "b", "one")
    for each in (project, other):
        _with_conditions(each, _WT_MG)
    with _locked(project):
        ref = sets.link_project(project, other.path)
        members = {OWNER: tuple(keys), ref: tuple(theirs)}
        version = _frozen(project, _definition(keys, members=members))
    parts = store.scan_parts(version, each_condition=True)
    assert [p.label for p in parts] == [f"WT Mg one {p.key}" for p in parts]
    assert len({p.label for p in parts}) == 2


def test_a_group_keeps_its_name_when_a_condition_has_the_same_label(tmp_path) -> None:
    project, _ = _store(tmp_path, "one")
    others = (_WT_MG, ConditionKey("WT", ligand="Ca"), ConditionKey("WT Mg"))
    grouped, *_ = _with_conditions(project, ConditionKey("Mutant"), *others)
    version = _freeze(project.path, groups={"WT Mg one": ((OWNER, grouped),)})
    group, with_mg, *rest = store.scan_parts(version, each_condition=True)
    assert (group.group, group.label) == ("WT Mg one", "WT Mg one")
    assert with_mg.label == f"WT Mg one {with_mg.key}"
    assert [p.label for p in rest] == ["WT Ca", "WT Mg"]


def test_a_group_can_have_the_longest_label_of_a_condition(tmp_path) -> None:
    project, keys = _store(tmp_path / "a", "one")
    other, theirs = _store(tmp_path / "b", "one")
    (condition,) = _with_conditions(other, _WT_MG)
    grouped, _ = _with_conditions(project, ConditionKey("Mutant"), _WT_MG)
    name = f"WT Mg one {OWNER}:{condition}"
    with _locked(project):
        ref = sets.link_project(project, other.path)
        members = {OWNER: tuple(keys), ref: tuple(theirs)}
        groups = {name: ((OWNER, grouped),)}
        version = _frozen(project, _definition(keys, members=members, groups=groups))
    group, mine, linked = store.scan_parts(version, each_condition=True)
    assert (group.group, group.label) == (name, name)
    assert (mine.label, linked.label) == (f"{name}_2", f"WT Mg one {linked.key}")


# --- names and stored values ---------------------------------------------------------------------


def test_a_scan_replaces_nothing(frozen, sidecar) -> None:
    path, _ = frozen
    # A model of a whole-project fit or an import has the name that a candidate would get.
    with h5py.File(path, "r+") as f:
        f.move(f"idealization/{MODEL}", "idealization/all_vbconhmm_K1")
    model = core.read_idealization(path, "all_vbconhmm_K1")
    service.run(_request(path, nstates=(1, 2)))
    first = {c.name: c for c in store.read_scan_candidates(path)}
    assert set(first) == {"all_vbconhmm_K1_2", "all_vbconhmm_K2"}
    service.run(_request(path, nstates=(1, 2), seed=6))
    second = {c.name: c for c in store.read_scan_candidates(path)}
    assert set(second) - set(first) == {"all_vbconhmm_K1_3", "all_vbconhmm_K2_2"}
    assert all(second[name] == first[name] for name in first)
    assert core.list_idealizations(path) == ["all_vbconhmm_K1"]
    kept = core.read_idealization(path, "all_vbconhmm_K1")
    assert (kept.created_utc, kept.elbo) == (model.created_utc, model.elbo)
    np.testing.assert_array_equal(kept.state_paths, model.state_paths)


def test_a_name_that_a_model_takes_during_the_fit_is_refused(frozen, sidecar) -> None:
    path, _ = frozen

    def take() -> None:
        with h5py.File(path, "r+") as f:
            f.copy(f"idealization/{MODEL}", "idealization/all_vbconhmm_K2")

    sidecar.after = take
    (fit,) = service.run(_request(path, nstates=(2,))).fits
    assert fit.state == "failed" and "already has a fit named" in fit.error
    assert store.read_scan_candidates(path) == []


def test_an_approval_that_another_thread_records_while_a_fit_is_stored_stays(
    frozen, sidecar, monkeypatch
) -> None:
    path, _ = frozen
    evidence = path.with_name("map.json")
    evidence.write_text("{}", encoding="utf-8")
    copy, others = publish.copy2, []
    with _locked(Project.open(path)) as project:

        def copy_then_approve(source, stage):
            copy(source, stage)
            if not str(stage).endswith(".scan.tmp"):
                return
            other = threading.Thread(
                target=approvals.record_approval,
                args=(project,),
                kwargs={
                    "step": "map.accept",
                    "subject": f"map-{len(others)}",
                    "by": "person",
                    "actor": "B",
                    "report": evidence,
                },
                daemon=True,
            )
            others.append(other)
            other.start()
            other.join(timeout=0.3)  # never without a limit: it waits until the fit is stored

        monkeypatch.setattr(publish, "copy2", copy_then_approve)
        result = service.run_held(_request(path, nstates=(1, 2)), project)
        for other in others:
            other.join(timeout=10)
            assert not other.is_alive()
    assert result.failed == () and len(store.read_scan_candidates(path)) == len(others) == 2
    assert {a.subject for a in approvals.read_approvals(path)} == {"map-0", "map-1"}


@pytest.mark.parametrize("closes", [True, False])
def test_an_approval_waits_a_limited_time_for_a_thread_that_reads(
    frozen, monkeypatch, closes
) -> None:
    # HDF5 opens no file to write while the same process has it open to read.
    path, _ = frozen
    evidence = path.with_name("map.json")
    evidence.write_text("{}", encoding="utf-8")
    reader, tries = h5py.File(path, "r"), []

    def write() -> None:
        with _transition_lock(path), lock.holding(path, project._held_lock):
            pass

    def wait(_seconds) -> None:
        other = threading.Thread(target=write, daemon=True)
        other.start()
        other.join(timeout=5)
        tries.append("a lock is held" if other.is_alive() else "both locks are free")
        if closes:
            reader.close()
        else:
            now[0] += 60.0

    now = [0.0]
    monkeypatch.setattr(approvals, "time", SimpleNamespace(monotonic=lambda: now[0], sleep=wait))
    given = {"step": "map.accept", "subject": "map-0", "by": "person", "actor": "B"}
    with _locked(Project.open(path)) as project, reader:
        if closes:
            approvals.record_approval(project, **given, report=evidence)
        else:
            with pytest.raises(OSError, match="already open for read-only"):
                approvals.record_approval(project, **given, report=evidence)
    assert tries == ["both locks are free"]
    assert [a.subject for a in approvals.read_approvals(path)] == (["map-0"] if closes else [])


def test_a_long_wait_for_the_transition_lock_leaves_the_time_for_a_reader(
    frozen, monkeypatch
) -> None:
    path, _ = frozen
    evidence = path.with_name("map.json")
    evidence.write_text("{}", encoding="utf-8")
    now, reader = [0.0], h5py.File(path, "r")

    @contextmanager
    def after_a_long_store(_path):
        now[0] += 60.0
        yield

    clock = SimpleNamespace(monotonic=lambda: now[0], sleep=lambda _seconds: reader.close())
    monkeypatch.setattr(approvals, "time", clock)
    monkeypatch.setattr("tether.project.correction_states._transition_lock", after_a_long_store)
    given = {"step": "map.accept", "subject": "map-0", "by": "person", "actor": "B"}
    with _locked(Project.open(path)) as project, reader:
        approvals.record_approval(project, **given, report=evidence)
    assert [a.subject for a in approvals.read_approvals(path)] == ["map-0"]


def test_a_thread_that_has_the_transition_lock_can_record_an_approval(frozen) -> None:
    path, _ = frozen
    evidence = path.with_name("map.json")
    evidence.write_text("{}", encoding="utf-8")
    with _locked(Project.open(path)) as project:

        def approve() -> None:
            with _transition_lock(path):
                approvals.record_approval(
                    project,
                    step="map.accept",
                    subject="map-1",
                    by="person",
                    actor="B",
                    report=evidence,
                )

        writer = threading.Thread(target=approve, daemon=True)  # a test that hangs still ends
        writer.start()
        writer.join(timeout=10)
        assert not writer.is_alive()
    assert [a.subject for a in approvals.read_approvals(path)] == ["map-1"]


def test_the_settings_of_a_scan_reach_the_fit_and_are_stored(frozen, sidecar) -> None:
    path, _ = frozen
    changed = ("nrestarts=9", "vbgmm.prior.a=0.2", "clip = false", "clip_min=0")
    service.run(
        _request(path, families=("vbconhmm", "vbgmm"), nstates=(2,), settings=changed, seed=None)
    )
    con, gmm = store.read_scan_candidates(path)
    if con.facts.family == "vbgmm":
        con, gmm = gmm, con
    assert con.facts.settings["nrestarts"] == 9 and con.facts.settings["clip"] is False
    assert "vbgmm.prior.a" not in con.facts.settings
    assert gmm.facts.settings["vbgmm.prior.a"] == 0.2
    assert con.facts.seed == gmm.facts.seed == sidecar.calls[0]["seed"]
    assert sidecar.calls[1]["prefs"]["modeler.vbgmm.prior.a"] == 0.2


def test_the_table_has_the_columns_of_the_script(frozen, sidecar) -> None:
    path, _ = frozen
    result = service.run(_request(path, families=service.FAMILIES))
    assert result.failed == ()
    assert set(service.FAMILIES) == set(rules.SCAN_FAMILIES)
    assert result.rows == service.scan_table(path)
    by = {(r.values["model"], r.values["nstates"]): r.values for r in result.rows}
    assert len(by) == 33 and all(tuple(v) == service.TABLE_COLUMNS for v in by.values())
    for family in service.FAMILIES:
        rows = [by[family, k] for k in (1, 2, 3)]
        scored = family not in _UNRANKED
        assert [r["best"] for r in rows] == [False, scored, False]
        scale = 4 if family == "vbfret" else 1  # the sum over 4 molecules
        delta = [-20.0 * scale, 0.0, -2.0 * scale] if scored else [None] * 3
        assert [r["delta_from_best"] for r in rows] == delta
        each = 4 if family in _EACH_TRACE else 1
        shown = [None if family == "kmeans" else _ELBO[k] * each for k in (1, 2, 3)]
        assert [r["score"] for r in rows] == shown
        assert {r["score_type"] for r in rows} == {rules._SCORE_TYPES[_TMAVEN_TYPES[family]]}
        assert {(r["n_molecules"], r["n_frames"]) for r in rows} == {(4, 32)}
    assert by["vbconhmm", 2]["sd_source"] == "model"
    np.testing.assert_allclose(by["vbconhmm", 2]["sds"], 0.1)
    of_data = {m for (m, _), v in by.items() if v["sd_source"] == "data of each state (robust SD)"}
    assert of_data == {"kmeans_vbhmm", "kmeans_mlhmm", "threshold_vbhmm", "threshold_vbconhmm"}
    assert {m for (m, _), v in by.items() if v["means"] == ()} == set(_OWN_STATES)
    assert by["ebhmm", 3]["model_id"] == "all_ebhmm_K3"
    # A second scan has a table, and a best fit, of its own.
    other = service.run(_request(path, nstates=(3,)))
    assert [r.values["best"] for r in other.rows] == [True]
    assert len(service.scan_table(path)) == 34


@pytest.mark.parametrize(
    ("retried", "expected"),
    [
        ({2}, {1: (-18.0, False), 2: (None, False), 3: (0.0, True)}),
        ({2, 3}, {1: (None, False), 2: (0.0, True), 3: (-2.0, False)}),
        ({1, 2, 3}, {1: (-20.0, False), 2: (0.0, True), 3: (-2.0, False)}),
    ],
)
def test_a_retried_fit_is_not_compared_with_fits_of_older_traces(
    frozen, sidecar, retried, expected
) -> None:
    path, version = frozen
    sidecar.broken = retried
    service.run(_request(path))
    with h5py.File(path, "r+") as f:
        f["traces"]["donor_corrected"][0] *= 0.5  # one molecule of the four is enough
    assert version.changes() == ()  # so the retry of an apparent set is not refused
    sidecar.broken = set()
    rows = service.retry(service.ScanRetryRequest(project=str(path))).rows
    read = {c.facts.nstates: c.molecules for c in store.read_scan_candidates(path)}
    assert {k for k in read if read[k] != read[max(retried)]} == {1, 2, 3} - retried
    found = {r.values["nstates"]: r.values for r in rows}
    assert {k: (v["delta_from_best"], v["best"]) for k, v in found.items()} == expected
    assert {k: v["score"] for k, v in found.items()} == _ELBO


def test_the_script_and_the_table_name_the_same_columns() -> None:
    script = Path(__file__).parent / "fixtures" / "scan" / "tmaven_state_scan.py"
    nodes = list(ast.walk(ast.parse(script.read_text(encoding="utf-8"))))
    tables = [[k.arg for k in n.keywords] for n in nodes if isinstance(n, ast.Call)]
    assert list(service.TABLE_COLUMNS) in tables
    texts = {n.value for n in nodes if isinstance(n, ast.Constant)}
    assert set(rules._SCORE_TYPES.values()) <= texts


def test_the_state_values_of_a_kmeans_fit_come_from_the_data() -> None:
    fret = np.array([[0.1, 0.2, 0.3, 0.8, 0.9, 5.0]])
    raw = np.stack([1 - fret, fret], axis=-1)
    levels = np.array([[0.2, 0.2, 0.2, 0.85, 0.85, 0.85]])
    common = {"model_type": "kmeans + vb HMM", "nstates": 2, "means": np.array([0.85, 0.2])}
    model = StateModel(
        **common,
        variances=np.zeros(2),
        frac=np.array([1.0, 3.0]),
        ran=np.array([0]),
        idealized=levels,
        trace_level={0: StateModel(**common, elbo=-4.0, idealized=levels[0])},
    )
    table = rules.state_table(model, raw, np.array([[0, 6]]), clip=(-1.0, 2.0))
    assert (table.means, table.populations) == ((0.2, 0.85), (0.75, 0.25))
    np.testing.assert_allclose(table.sds, [1.4826 * 0.1, 1.4826 * 0.05])  # 5.0 is clipped
    assert rules.score_of(model) == (-4.0, rules._SCORE_TYPES["kmeans + vb HMM"])
    with pytest.raises(ValueError, match="no score for the model type"):
        rules.score_of(StateModel("threshold", 1, np.array([0.5])))


# --- stale candidates ----------------------------------------------------------------------------


def test_a_changed_input_makes_a_candidate_stale_and_never_the_active_fit(frozen, sidecar) -> None:
    path, _ = frozen
    service.run(_request(path, nstates=(2,)))
    (candidate,) = store.read_scan_candidates(path)
    assert store.stale_reasons(path, [candidate]) == {candidate.name: ()}
    assert store.require_current_candidate(path, candidate.name) == candidate
    _edit(path, "molecules", analysis_window=[(0, 6)])
    ((why,),) = store.stale_reasons(path, [candidate]).values()
    assert "1 of 4 molecule(s) changed" in why
    with pytest.raises(store.CandidateStale, match="is stale"):
        store.require_current_candidate(path, candidate.name)
    with pytest.raises(KeyError, match="nobody"):
        store.require_current_candidate(path, "nobody")
    with pytest.raises(KeyError, match="nobody"):
        store.read_scan_model(path, "nobody")


def test_a_later_version_of_the_set_makes_the_candidate_stale(tmp_path, sidecar) -> None:
    project, keys = _store(tmp_path, "one")
    with _locked(project):
        version = _frozen(project, _definition(keys))
    service.run(_request(project.path, nstates=(2,)))
    with _locked(project):
        reject(project.path, keys[0])
        sets.freeze_analysis_set(project, version.set_id, _person())
    (candidate,) = store.read_scan_candidates(project.path)
    ((why,),) = store.stale_reasons(project.path, [candidate]).values()
    assert "has version 2, not 1" in why
    marked = {(m.node, m.instance) for m in jobs.read_stale_marks(project.path)}
    assert ("fit", candidate.instance) in marked


def test_a_candidate_of_a_project_that_cannot_be_read_is_stale(tmp_path, sidecar) -> None:
    project, keys = _store(tmp_path / "a", "one")
    other, theirs = _store(tmp_path / "b", "two")
    with _locked(project):
        ref = sets.link_project(project, other.path)
        _frozen(project, _definition(keys, members={OWNER: tuple(keys), ref: tuple(theirs)}))
    service.run(_request(project.path, nstates=(2,)))
    candidates = store.read_scan_candidates(project.path)
    assert store.stale_reasons(project.path, candidates) == {candidates[0].name: ()}
    other.path.rename(other.path.with_suffix(".away"))
    ((why,),) = store.stale_reasons(project.path, candidates).values()
    assert why.startswith("two.tether")
    third, _ = _store(tmp_path / "c", "three")
    third.path.rename(other.path)
    ((why,),) = store.stale_reasons(project.path, candidates).values()
    assert "is not the project that was linked" in why


def test_the_readiness_counts_the_candidates_when_there_is_no_model(frozen, sidecar) -> None:
    path, _ = frozen
    with h5py.File(path, "r+") as f:
        del f[f"idealization/{MODEL}"]
    sidecar.broken = {2}
    service.run(_request(path))
    readiness = rd.read_project_readiness(path)
    fits = readiness.stage("fits")
    assert (fits.state, fits.detail) == (rd.StageState.READY, "2 scan candidates")
    assert {j.stage for j in readiness.jobs if j.command == "scan fit"} == {"fits"}
    # The fit of three states, stored later in the same scan, does not hide the failed one.
    failed = next(j for j in readiness.jobs if j.state == "failed")
    retry = f"retry the failed scan fit job {failed.job_id[:8]}"
    assert readiness.next_step.action.startswith(retry)
    # Nor does a later scan that does not fit two states.
    service.run(_request(path, nstates=(1,)))
    assert rd.read_project_readiness(path).next_step.action.startswith(retry)
    sidecar.broken = set()
    service.run(_request(path, nstates=(2,)))
    assert not rd.read_project_readiness(path).next_step.action.startswith("retry")


def test_the_readiness_drops_a_failed_fit_of_an_earlier_version(tmp_path, sidecar) -> None:
    project, keys = _store(tmp_path, "one")
    with _locked(project):
        version = _frozen(project, _definition(keys))
    sidecar.broken = {2}
    service.run(_request(project.path))
    assert len(rd._jobs_to_retry(jobs.read_jobs(project.path))) == 1
    with _locked(project):
        reject(project.path, keys[0])
        sets.freeze_analysis_set(project, version.set_id, _person())
    service.run(_request(project.path, nstates=(1,)))  # a retry of the failed fit is refused now
    assert rd._jobs_to_retry(jobs.read_jobs(project.path)) == []


def _without_model(path: Path) -> None:
    with h5py.File(path, "r+") as f:
        del f[f"idealization/{MODEL}"]


def test_the_readiness_is_stale_when_every_candidate_is(frozen, sidecar, capsys) -> None:
    path, _ = frozen
    _without_model(path)
    service.run(_request(path, nstates=(1, 2)))
    _edit(path, "molecules", analysis_window=[(0, 6)])
    readiness = rd.read_project_readiness(path)
    fits = readiness.stage("fits")
    assert (fits.state, fits.detail) == (rd.StageState.STALE, "2 scan candidates")
    assert fits.action.startswith("freeze a new version of the analysis set")
    assert "tether scan run" in fits.action
    # The reasons are those of the one stale rule, which also refuses the candidates.
    candidates = store.read_scan_candidates(path)
    reasons = store.stale_reasons(path, candidates)
    assert [(s.item, s.reason) for s in readiness.stale if s.stage == "fits"] == [
        (f"Fit {c.instance}", "; ".join(reasons[c.name])) for c in candidates
    ]
    assert cli.main(["status", str(path), "--require", "fits"]) == 3
    out = capsys.readouterr().out
    assert "fits: stale (2 scan candidates)" in out
    assert "Fit scan_candidates/all_vbconhmm_K2: this project: 1 of 4 molecule(s) changed" in out


def test_a_current_candidate_keeps_the_fits_ready(tmp_path, sidecar) -> None:
    project, keys = _store(tmp_path, "one")
    _without_model(project.path)
    with _locked(project):
        first = _frozen(project, _definition(keys))
        _frozen(project, _definition(keys[1:], name="other"))
    for name in ("WT", "other"):
        service.run(_request(project.path, analysis_set=name, nstates=(2,)))
    fits = rd.read_project_readiness(project.path).stage("fits")
    assert (fits.state, fits.detail) == (rd.StageState.READY, "2 scan candidates")
    with _locked(project):
        reject(project.path, keys[0])
        sets.freeze_analysis_set(project, first.set_id, _person())
    # The freeze marks the candidate of the first set. The one of the other set is current.
    readiness = rd.read_project_readiness(project.path)
    fits = readiness.stage("fits")
    assert (fits.state, fits.action) == (rd.StageState.READY, "")
    assert fits.detail == "2 scan candidates, 1 stale"
    (item,) = [s.item for s in readiness.stale if s.stage == "fits"]
    assert item == "Fit scan_candidates/all_vbconhmm_K2"


def test_a_marked_candidate_is_listed_once(tmp_path, sidecar) -> None:
    project, keys = _store(tmp_path, "one")
    _without_model(project.path)
    with _locked(project):
        version = _frozen(project, _definition(keys))
    service.run(_request(project.path, nstates=(2,)))
    with _locked(project):
        reject(project.path, keys[0])
        sets.freeze_analysis_set(project, version.set_id, _person())
    readiness = rd.read_project_readiness(project.path)
    assert readiness.stage("fits").state is rd.StageState.STALE
    assert readiness.stage("fits").action.startswith("freeze a new version")
    assert [s.item for s in readiness.stale] == ["Fit scan_candidates/all_vbconhmm_K2"]


def test_a_subset_export_leaves_the_candidates_behind(frozen, sidecar, tmp_path) -> None:
    path, version = frozen
    service.run(_request(path, nstates=(2,)))
    with _locked(Project.open(path)) as project:
        report = tmp_path / "fits.json"
        report.write_text("{}", encoding="utf-8")
        active.select_active_fit(project, "all_vbconhmm_K2", by="person", actor="A", report=report)
    left_out = {"scan_candidates", "active_fits"}
    with h5py.File(path, "r") as f:
        members = set(f["settings"])
    assert left_out < members
    for name, options in (("plain", {}), ("shared", {"curator_alias": "curator"})):
        out = tmp_path / f"{name}.tether"
        keys = [version.molecules[0].molecule_key]
        export_subset_tether(path, out, molecule_keys=keys, **options)
        with h5py.File(out, "r") as f:
            assert set(f["settings"]) == members - left_out
        assert store.read_scan_candidates(out) == []
        assert active.read_active_fits(out) == {}
        assert idealization_models(out) == [MODEL]


def test_a_recipe_step_that_scans_fails_with_a_fit_that_was_not_stored(frozen, sidecar) -> None:
    path, _ = frozen
    sidecar.broken = {2}
    result = service.run(_request(path))
    assert recipe._result_outcome(result) == ("1 of 3 fits were not stored: all_vbconhmm_K2", False)
    assert recipe._result_fitted(result)
    sidecar.broken = {1, 2, 3}
    assert not recipe._result_fitted(service.run(_request(path)))


# --- a scan in a saved recipe (#2352) -------------------------------------------------------------


def _scans_of(path: Path) -> list[service.ScanRequest]:
    saved = recipe.recipe_from_project(path)
    assert all(isinstance(r, service.ScanRequest) for r in saved)
    return saved


def _facts_of(path: Path) -> list[tuple]:
    """What a run of a saved recipe must make again of each candidate."""
    return [
        (c.name, c.version_identity, c.part.key, c.nstates_fit, c.score, c.molecules)
        + (c.facts.family, c.facts.nstates, c.facts.seed, c.facts.settings)
        for c in store.read_scan_candidates(path)
    ]


def test_a_saved_recipe_makes_the_same_candidates_in_a_copy(tmp_path, sidecar) -> None:
    first, second = tmp_path / "first", tmp_path / "second"
    first.mkdir()
    path = _two_conditions(first, "ABCA")
    version = _freeze(path)
    shutil.copytree(first, second)
    chosen = ("C-construct", "A-construct")
    service.run(
        _request(
            path,
            scope="condition",
            conditions=chosen,
            families=("vbgmm", "vbconhmm"),
            nstates=(3, 1),
            settings=("maxiters=50", "vbgmm.prior.a=0.2", "clip=false"),
            seed=None,
        )
    )
    (saved,) = _scans_of(path)
    parts = {p.label: p.key for p in store.scan_parts(version, each_condition=True)}
    assert saved.analysis_set == version.set_id and saved.version == version.version
    assert (saved.scope, saved.conditions) == ("condition", tuple(parts[c] for c in chosen))
    assert (saved.families, saved.nstates) == (("vbgmm", "vbconhmm"), (3, 1))
    assert {"maxiters=50", "vbgmm.prior.a=0.2", "clip=False"} <= set(saved.settings)
    assert saved.seed == store.read_scan_candidates(path)[0].facts.seed

    recipe.write_recipe(second / "saved.json", [saved])
    text = recipe.write_recipe(first / "saved.json", [saved]).read_text(encoding="utf-8")
    assert '"project": "one.tether"' in text
    (second / "saved.json").write_text(text, encoding="utf-8")
    assert cli.main(["run", str(second / "saved.json")]) == 0
    assert _facts_of(second / "one.tether") == _facts_of(path) != []

    # The step of a recipe run is a job too; the scan is still one request.
    copy = second / "one.tether"
    assert "scan run" in {j.command for j in jobs.read_jobs(copy)}
    assert _scans_of(copy) == [replace(saved, project=str(copy.resolve()))]


def test_a_saved_recipe_has_one_request_for_each_scan(frozen, sidecar) -> None:
    path, _ = frozen
    service.run(_request(path, nstates=(1, 2)))
    service.run(_request(path, families=("ebhmm",), nstates=(2,), seed=8))
    saved = _scans_of(path)
    assert [(r.scope, r.conditions, r.families, r.nstates, r.seed) for r in saved] == [
        ("version", (), ("vbconhmm",), (1, 2), 5),
        ("version", (), ("ebhmm",), (2,), 8),
    ]


def test_a_saved_recipe_leaves_out_the_fits_that_were_not_stored(frozen, sidecar) -> None:
    path, _ = frozen
    sidecar.broken = {2}
    service.run(_request(path))
    (saved,) = _scans_of(path)
    assert saved.nstates == (1, 3)

    # A fit that a retry stored is in its scan again, at its place.
    sidecar.broken = set()
    service.retry(service.ScanRetryRequest(project=str(path)))
    (saved,) = _scans_of(path)
    assert saved.nstates == (1, 2, 3)


def test_a_scan_with_no_stored_fit_is_not_in_a_saved_recipe(frozen, sidecar) -> None:
    path, _ = frozen
    sidecar.broken = {1, 2, 3}
    service.run(_request(path))
    with pytest.raises(recipe.RecipeError, match="no completed job"):
        recipe.recipe_from_project(path)


def test_stored_fits_that_are_no_full_table_become_scans_of_exactly_these_fits(
    tmp_path, sidecar, monkeypatch
) -> None:
    path = _two_conditions(tmp_path, "AABB", shared=False)
    _freeze(path)
    before = tmp_path / "before.tether"
    shutil.copy(path, before)

    def one_fails(smd_path, *, model_type, nstates, **options):
        if len(sidecar.calls) == 3:  # the first condition, ebhmm, two states
            sidecar.broken = {2}
        try:
            return sidecar(smd_path, model_type=model_type, nstates=nstates, **options)
        finally:
            sidecar.broken = set()

    monkeypatch.setattr(service, "_runner", one_fails)
    given = {"scope": "condition", "families": ("vbconhmm", "ebhmm"), "nstates": (1, 2)}
    assert len(service.run(_request(path, **given)).failed) == 1
    monkeypatch.setattr(service, "_runner", sidecar)

    saved = _scans_of(path)
    a, b = dict.fromkeys(c.part.key for c in store.read_scan_candidates(path))
    assert [(r.conditions, r.families, r.nstates) for r in saved] == [
        ((a,), ("vbconhmm",), (1, 2)),
        ((a,), ("ebhmm",), (1,)),
        ((b,), ("vbconhmm", "ebhmm"), (1, 2)),
    ]
    for request in saved:  # each one is a scan that Tether takes
        assert not service.run(replace(request, project=str(before))).failed
    assert sorted(_facts_of(before), key=str) == sorted(_facts_of(path), key=str)


def test_a_saved_recipe_keeps_the_other_requests_in_their_order(frozen, sidecar) -> None:
    """A scan is at the place of its first stored fit, also when a retry ends later."""
    path, _ = frozen

    def record(model_name: str) -> None:
        fit = IdealizeRequest(project=str(path), model_name=model_name)
        with _locked(Project.open(path)) as project:
            job = jobs.submit_job(project, fit, ["all"])
            jobs.run_job(project, job.job_id, lambda _part, _cancel: None)

    record("before")
    sidecar.broken = {2}
    service.run(_request(path))
    record("after")
    sidecar.broken = set()
    service.retry(service.ScanRetryRequest(project=str(path)))
    saved = recipe.recipe_from_project(path)
    assert [getattr(r, "model_name", r.COMMAND) for r in saved] == ["before", "scan run", "after"]
    assert saved[1].nstates == (1, 2, 3)


@pytest.mark.parametrize(
    ("damage", "reason"),
    [
        (lambda text: text.replace('"version":1}', '"version":9}'), "version 9"),
        (lambda text: text[:-1], "Expecting"),
        (lambda _text: "[]", ""),
    ],
    ids=["a newer version", "no JSON", "no object"],
)
def test_a_scan_fit_that_cannot_be_read_is_refused_with_its_job(
    frozen, sidecar, monkeypatch, damage, reason
) -> None:
    path, _ = frozen
    service.run(_request(path, nstates=(1,)))
    (job,) = jobs.read_jobs(path)
    changed = replace(job, request=damage(job.request))
    assert changed != job
    monkeypatch.setattr(jobs, "read_jobs", lambda _path: [changed])
    with pytest.raises(recipe.RecipeError, match=f"{job.job_id} holds a request .*{reason}"):
        recipe.recipe_from_project(path)


# --- the command line ----------------------------------------------------------------------------


def test_the_command_line_runs_a_scan_and_a_retry(tmp_path, sidecar, capsys) -> None:
    path = _two_conditions(tmp_path)
    _freeze(path)
    sidecar.broken = {2}
    argv = ["scan", "run", str(path), "WT", "--each-condition", "--condition", "A-construct"]
    argv += ["--condition", "gone", "--family", "ebhmm", "--nstates", "1,2", "--seed", "3"]
    assert cli.main([*argv, "--set", "maxiters=50"]) == 1
    out, err = capsys.readouterr()
    assert "1 of 2 fits stored" in out and "A-construct_ebhmm_K1: A-construct, 1 states" in out
    assert "skipped gone" in out
    assert "warning: " in err and "apparent E" in err
    assert "A-construct_ebhmm_K2 failed" in err and "the fit diverged" in err
    assert sidecar.calls[0]["prefs"]["modeler.maxiters"] == 50
    sidecar.broken = set()
    assert cli.main(["scan", "retry", str(path)]) == 0
    assert "1 of 1 fits stored" in capsys.readouterr().out
    assert cli.main(["scan", "retry", str(path)]) == 2
    assert "stored or running" in capsys.readouterr().err


def test_the_exit_codes_of_a_scan_that_cannot_start(frozen, sidecar, monkeypatch, capsys) -> None:
    path, _ = frozen
    assert cli.main(["scan", "run", str(path), "nobody"]) == 2
    assert cli.main(["scan", "run", str(path.with_name("none.tether")), "WT"]) == 2
    lock.acquire(path, identity=lock.LockIdentity(host="elsewhere", user="someone", pid=42))
    assert cli.main(["scan", "run", str(path), "WT"]) == 1
    monkeypatch.setattr(service, "_probe", lambda supervision: ProbeResult(False, "no tMAVEN"))
    assert cli.main(["scan", "run", str(path), "WT"]) == 3
    assert "no tMAVEN" in capsys.readouterr().err
    with pytest.raises(SystemExit) as exit_:
        cli.main(["scan", "run", str(path), "WT", "--nstates", "1-4"])
    assert exit_.value.code == 2
    assert "not a list of state counts" in capsys.readouterr().err


# --- the mark of a family with no parity check ---------------------------------------------------


def test_each_row_and_each_line_has_the_mark_of_its_family(frozen, sidecar, capsys) -> None:
    path, _ = frozen
    sidecar.broken = {3}
    argv = ["scan", "run", str(path), "WT", "--nstates", "2,3"]
    for family in service.FAMILIES:
        argv += ["--family", family]
    assert cli.main(argv) == 1
    rows = service.scan_table(path)
    assert len(rows) == 22
    assert all(tuple(r.values) == service.TABLE_COLUMNS for r in rows)
    assert {r.values["model"]: r.parity for r in rows} == {
        family: parity_mark(family) for family in service.FAMILIES
    }
    unchecked = {r.values["model"] for r in rows if r.parity == NO_PARITY_EVIDENCE}
    assert unchecked == set(service.FAMILIES) - {"vbconhmm", "ebhmm", "vbgmm"}

    def marked(out: str) -> list[bool]:
        lines = [line for line in out.splitlines() if line.startswith("  ")]
        assert len(lines) == len(rows)
        for line, row in zip(lines, rows, strict=True):
            assert row.values["model"] in line
        return [NO_PARITY_EVIDENCE in line for line in lines]

    expected = [r.values["model"] in unchecked for r in rows]
    assert marked(capsys.readouterr().out) == expected
    sidecar.broken = set()
    assert cli.main(["scan", "retry", str(path)]) == 0
    assert marked(capsys.readouterr().out) == expected
