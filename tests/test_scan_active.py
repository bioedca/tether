# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""Candidates are ranked in one score context only, and one of them is the active fit (#939).

The fits come from the stand-in sidecar of ``tests/test_scan.py``, whose scores are fixed: two
states always have the best one.
"""

from __future__ import annotations

import json
import math
import os
import threading
from dataclasses import replace
from pathlib import Path

import pytest

h5py = pytest.importorskip("h5py")


from test_analysis_sets import MODEL, OWNER, _definition, _edit, _frozen, _store  # noqa: E402
from test_scan import (  # noqa: E402, F401, PLC2701
    _bytes,
    _freeze,
    _locked,
    _person,
    _request,
    _two_conditions,
    frozen,
    sidecar,
)
from tether.analysis.capabilities import NO_PARITY_EVIDENCE  # noqa: E402
from tether.analysis.rate_bounds import model_rate_bounds  # noqa: E402
from tether.analysis.score_context import (  # noqa: E402
    ContextMismatch,
    ScoreContext,
    ScoredFit,
    rank_fits,
    unranked_reason,
)
from tether.imaging.extract import read_molecules  # noqa: E402
from tether.project import Project, approvals, jobs, lock  # noqa: E402
from tether.project import analysis_sets as sets  # noqa: E402
from tether.project import idealize as core  # noqa: E402
from tether.project import scan as store  # noqa: E402
from tether.project import scan_active as active  # noqa: E402
from tether.project.labels import reject  # noqa: E402
from tether.services import plots, recipe  # noqa: E402
from tether.services import scan as service  # noqa: E402
from tether.services import scan_compare as compare  # noqa: E402
from tether.services.base import CommandFailed, RequestRefused  # noqa: E402

_CONTEXT = ScoreContext("vbconhmm", "ELBO", "set-1/v1")


def _scored(name: str, nstates: int = 1, score: float | None = -5.0, **changes) -> ScoredFit:
    given = {"family": "vbconhmm", "score_type": "ELBO", "version": "set-1/v1", **changes}
    return ScoredFit(name, nstates, score, ScoreContext(**given))


def _select(path: Path, name: str | None = None, **changes) -> compare.SelectFitRequest:
    given = {
        "project": str(path),
        "analysis_set": "WT",
        "report": str(path.with_name("fits.json")),
        "candidate": name,
        "by": None if name is None else "A. Curator",
    }
    return compare.SelectFitRequest(**{**given, **changes})


@pytest.fixture
def scanned(frozen, sidecar):  # noqa: F811
    """A project with a scan of the whole version: one family, one to three states."""
    path, version = frozen
    service.run(_request(path))
    return path, version


@pytest.fixture
def conditions(tmp_path, sidecar):  # noqa: F811
    """A project with one scan of two conditions that were fitted separately."""
    path = _two_conditions(tmp_path)
    version = _freeze(path)
    service.run(_request(path, scope="condition"))
    return path, version


# --- the rule ------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("settings", "clip"),
    [((), (-1.0, 2.0)), (("clip_max=3",), (-1.0, 3.0)), (("clip=false",), None)],
)
def test_the_state_values_are_read_inside_the_clipping_of_the_fit(
    frozen,  # noqa: F811
    sidecar,  # noqa: F811
    monkeypatch,
    settings,
    clip,
) -> None:
    from tether.idealize import scan as rules

    table, seen = rules.state_table, []

    def read(*args, clip):
        seen.append(clip)
        return table(*args, clip=clip)

    monkeypatch.setattr(rules, "state_table", read)
    assert service.run(_request(frozen[0], nstates=(2,), settings=settings)).rows
    assert seen == [clip]


def test_the_fits_of_one_context_are_ranked_and_equal_scores_share_a_place() -> None:
    fits = [_scored("c", 3), _scored("a", 1, -9.0), _scored("b", 2), _scored("d", 4, -20.0)]
    ranked = rank_fits(fits)
    assert [(r.fit.name, r.rank, r.delta) for r in ranked] == [
        ("b", 1, 0.0),
        ("c", 1, 0.0),
        ("a", 3, -4.0),
        ("d", 4, -15.0),
    ]
    assert rank_fits([]) == ()


@pytest.mark.parametrize(
    ("change", "message"),
    [
        ({"family": "ebhmm"}, "two model families: vbconhmm and ebhmm"),
        ({"score_type": "BIC"}, "two score types: 'ELBO' and 'BIC'"),
        ({"version": "set-1/v2"}, "two versions of an analysis set: set-1/v1 and set-1/v2"),
        (
            {"part": "owner:c1", "part_label": "WT"},
            "two fitted parts: the whole version and the condition 'WT'",
        ),
        ({"clip": (-1.0, 2.0)}, "two clip ranges: none and -1 to 2"),
        (
            {"data": "ab"},
            "two states of the data: a trace, a window or a factor changed between the fits",
        ),
    ],
)
def test_a_rank_across_two_contexts_is_refused_with_what_differs(change, message) -> None:
    with pytest.raises(ContextMismatch) as refused:
        rank_fits([_scored("a"), _scored("b", **change)])
    assert str(refused.value) == (
        f"a and b cannot be ranked against each other, because they have {message}"
    )


def test_two_conditions_with_one_name_are_told_apart_by_their_keys() -> None:
    one, two = (ScoreContext("vbconhmm", "ELBO", "s/v1", key, "WT") for key in ("p:1", "p:2"))
    assert one.differences(two) == (
        "two fitted parts: the condition 'WT' (p:1) and the condition 'WT' (p:2)",
    )
    assert _CONTEXT.differences(_CONTEXT) == ()
    assert one != two and len({one, two}) == 2


def test_a_condition_with_another_name_keeps_its_context() -> None:
    old, new = (ScoreContext("vbconhmm", "ELBO", "s/v1", "p:1", n) for n in ("WT", "wild type"))
    assert old == new and len({old, new}) == 1 and old.differences(new) == ()


@pytest.mark.parametrize(
    ("changes", "reason"),
    [
        ({"family": "kmeans_vbhmm"}, "has no score that compares its state counts"),
        ({"family": "ml GMM"}, "a raw likelihood on its own does not select"),
        ({"family": "nobody"}, "no record of the score"),
        ({"score": math.nan}, "no finite score"),
        ({"score": None}, "no finite score"),
    ],
)
def test_a_fit_that_is_never_ranked_says_why(changes, reason) -> None:
    fit = _scored("a", **changes)
    assert reason in str(unranked_reason(fit))
    with pytest.raises(ValueError, match=reason):
        rank_fits([fit])


# --- the comparison ------------------------------------------------------------------------------


def test_the_candidates_of_a_scan_are_listed_with_their_contexts(scanned) -> None:
    path, version = scanned
    fits = compare.compare_fits(path)
    assert [(f.name, f.rank, f.delta) for f in fits] == [
        ("all_vbconhmm_K1", 3, -20.0),
        ("all_vbconhmm_K2", 1, 0.0),
        ("all_vbconhmm_K3", 2, -2.0),
    ]
    assert {f.context for f in fits} == {
        ScoreContext(
            "vbconhmm",
            fits[0].candidate.score_type,
            f"{version.set_id}/v1",
            clip=fits[0].context.clip,
            data=fits[0].context.data,
        )
    }
    assert not any(f.active or f.stale or f.unranked for f in fits)
    # Another scan of the same data has the same context, and its fits rank among these.
    again = service.run(_request(path, nstates=(3,)))
    (last,) = compare.compare_fits(path, [again.rows[0].scan_id])
    assert (last.rank, last.context) == (2, fits[0].context)
    # One with another clip range had other data.
    other = service.run(_request(path, nstates=(3,), settings=("clip_max=3",)))
    (clipped,) = compare.compare_fits(path, [other.rows[0].scan_id])
    assert (clipped.rank, clipped.delta) == (1, 0.0)
    with pytest.raises(RequestRefused, match="two clip ranges"):
        compare.rank(path, [last.name, clipped.name])


def test_two_candidates_of_one_scan_on_two_conditions_are_never_ranked(conditions) -> None:
    path, _ = conditions
    fits = {f.name: f for f in compare.compare_fits(path)}
    # Each condition has a best fit of its own, although all six are of one scan.
    assert sorted(n for n, f in fits.items() if f.rank == 1) == [
        "A-construct_vbconhmm_K2",
        "B-construct_vbconhmm_K2",
    ]
    assert len({f.candidate.facts.scan_id for f in fits.values()}) == 1
    with pytest.raises(RequestRefused) as refused:
        compare.rank(path, ["A-construct_vbconhmm_K2", "B-construct_vbconhmm_K2"])
    assert "the condition 'A-construct' and the condition 'B-construct'" in str(refused.value)
    assert compare.rank(path, [n for n in fits if n.startswith("A")]) == (
        "A-construct_vbconhmm_K2",
        "A-construct_vbconhmm_K3",
        "A-construct_vbconhmm_K1",
    )
    with pytest.raises(RequestRefused, match="no scan candidate nobody"):
        compare.rank(path, ["nobody"])


def test_two_score_types_are_refused_and_kmeans_is_never_ranked(frozen, sidecar) -> None:  # noqa: F811
    path, _ = frozen
    service.run(_request(path, families=("vbconhmm", "ebhmm", "kmeans_vbhmm"), nstates=(1, 2)))
    with pytest.raises(RequestRefused, match="two score types"):
        compare.rank(path, ["all_vbconhmm_K2", "all_ebhmm_K2"])
    kmeans = [f for f in compare.compare_fits(path) if f.context.family == "kmeans_vbhmm"]
    assert [(f.rank, f.delta) for f in kmeans] == [(None, None)] * 2
    assert all(f.score is not None and "has no score" in f.unranked for f in kmeans)
    with pytest.raises(RequestRefused, match="has no score that compares"):
        compare.rank(path, [f.name for f in kmeans])


@pytest.mark.parametrize(
    ("family", "reason"),
    [
        ("kmeans", "has no score"),
        ("mlgmm", "a raw likelihood"),
        ("kmeans_mlhmm", "has no score"),
        ("threshold_vbhmm", "has no score"),
        ("mlhmm", "a raw likelihood"),
        ("threshold_vbconhmm", None),
    ],
)
def test_no_new_family_is_ranked_by_an_absent_score_or_a_likelihood(  # #936
    frozen,  # noqa: F811
    sidecar,  # noqa: F811
    family,
    reason,
) -> None:
    path, _ = frozen
    service.run(_request(path, families=(family,), nstates=(1, 2)))
    fits = compare.compare_fits(path)
    names = [f.name for f in fits]
    if reason is None:  # the ELBO of the consensus VB-HMM before the threshold
        assert [f.rank for f in fits] == [2, 1]
        assert compare.rank(path, names) == (f"all_{family}_K2", f"all_{family}_K1")
        return
    assert [(f.rank, f.delta) for f in fits] == [(None, None)] * 2
    assert all(reason in f.unranked for f in fits)
    with pytest.raises(RequestRefused, match=reason):
        compare.rank(path, names)


def test_a_family_with_no_parity_evidence_keeps_its_mark(frozen, sidecar) -> None:  # noqa: F811
    path, _ = frozen
    service.run(_request(path, families=("vbconhmm", "kmeans_vbhmm"), nstates=(2,)))
    marks = {f.context.family: f.parity for f in compare.compare_fits(path)}
    assert marks == {"vbconhmm": None, "kmeans_vbhmm": NO_PARITY_EVIDENCE}


# --- the selection -------------------------------------------------------------------------------


def test_a_person_selects_the_active_fit_and_the_other_candidates_stay(scanned) -> None:
    path, version = scanned
    before = store.read_scan_candidates(path)
    assert active.read_active_fits(path) == {}
    assert active.current_active_fit(path, version.set_id, 1) is None
    result = compare.select(_select(path, "all_vbconhmm_K3"))
    assert result.selected and [f.name for f in result.fits if f.active] == ["all_vbconhmm_K3"]
    assert store.read_scan_candidates(path) == before
    assert not lock.lock_path(path).exists()

    (stored,) = active.read_active_fits(path).values()
    assert stored == result.active
    assert (stored.set_id, stored.version, stored.part) == (version.set_id, 1, "")
    (approval,) = approvals.read_approvals(path)
    assert stored.approval == approval
    assert (approval.step, approval.by, approval.actor) == ("fit.select", "person", "A. Curator")
    assert approval.subject == f"{version.set_id}/v1" and approval.timestamp
    assert [f.name for f in compare.compare_fits(path) if f.active] == ["all_vbconhmm_K3"]
    current = active.current_active_fit(path, version.set_id, 1)
    assert current is not None and current.name == "all_vbconhmm_K3"

    text = path.with_name("fits.json").read_text(encoding="utf-8")
    report = json.loads(text)
    assert (report["format"], report["selected"]) == (compare.REPORT_FORMAT, "all_vbconhmm_K3")
    assert [f["rank"] for f in report["fits"]] == [3, 1, 2]
    assert str(path.parent) not in text and "A. Curator" not in text


def test_each_condition_has_an_active_fit_of_its_own(conditions, sidecar) -> None:  # noqa: F811
    path, version = conditions
    service.run(_request(path, nstates=(1, 2)))  # the shared model of the whole version
    chosen = [("", "all_vbconhmm_K1"), ("A-construct", "A-construct_vbconhmm_K2")]
    chosen.append(("B-construct", "B-construct_vbconhmm_K3"))
    for condition, name in chosen:
        compare.select(_select(path, name, condition=condition))
    names = [n for _, n in chosen]
    assert sorted(f.candidate for f in active.read_active_fits(path).values()) == sorted(names)

    compare.select(_select(path, "A-construct_vbconhmm_K3", condition="A-construct"))
    now = {slot[2]: fit.candidate for slot, fit in active.read_active_fits(path).items()}
    assert len(now) == 3 and now[""] == "all_vbconhmm_K1"
    assert sorted(v for k, v in now.items() if k) == [
        "A-construct_vbconhmm_K3",
        "B-construct_vbconhmm_K3",
    ]
    assert len(approvals.read_approvals(path)) == 4  # the earlier selection stays on record
    parts = {c.part.key for c in store.read_scan_candidates(path)}
    assert set(now) == parts
    for part in parts:
        assert active.current_active_fit(path, version.set_id, 1, part).name == now[part]


def test_a_stale_candidate_cannot_be_the_active_fit(scanned) -> None:
    path, _ = scanned
    _edit(path, "molecules", analysis_window=[(0, 6)])
    before = _bytes(path)
    with _locked(Project.open(path)) as project, pytest.raises(store.CandidateStale):
        active.select_active_fit(
            project, "all_vbconhmm_K2", by="person", actor="A", report=path.with_name("r.json")
        )
    with pytest.raises(RequestRefused, match="all_vbconhmm_K2 is stale.*changed since the fit"):
        compare.select(_select(path, "all_vbconhmm_K2"))
    assert _bytes(path) == before


def test_a_candidate_with_changed_traces_is_refused_by_name(scanned, monkeypatch) -> None:
    path, _ = scanned
    monkeypatch.setattr(store, "stale_reasons", lambda _, cs: {c.name: ("changed",) for c in cs})
    before = _bytes(path)
    with pytest.raises(RequestRefused, match="all_vbconhmm_K2 is stale.*: changed"):
        compare.select(_select(path, "all_vbconhmm_K2"))
    assert _bytes(path) == before and not path.with_name("fits.json").exists()


def test_an_active_fit_that_becomes_stale_is_never_read_as_current(scanned) -> None:
    path, version = scanned
    compare.select(_select(path, "all_vbconhmm_K2"))
    _edit(path, "molecules", analysis_window=[(0, 6)])
    with pytest.raises(store.CandidateStale, match="is stale"):
        active.current_active_fit(path, version.set_id, 1)
    # It stays on record, so a window can say which fit is stale.
    (stored,) = active.read_active_fits(path).values()
    assert stored.candidate == "all_vbconhmm_K2"
    (fit,) = [f for f in compare.compare_fits(path) if f.active]
    assert fit.stale


def test_a_new_version_has_no_active_fit(scanned) -> None:
    path, version = scanned
    compare.select(_select(path, "all_vbconhmm_K2"))
    with _locked(Project.open(path)) as project:
        reject(path, version.molecules[0].molecule_key)
        sets.freeze_analysis_set(project, version.set_id, _person())
    assert active.current_active_fit(path, version.set_id, 2) is None
    with pytest.raises(store.CandidateStale, match="has version 2, not 1"):
        active.current_active_fit(path, version.set_id, 1)
    with pytest.raises(RequestRefused, match="has no scan candidate for its shared model"):
        compare.select(_select(path, "all_vbconhmm_K2"))


def test_another_selection_marks_the_results_of_the_fit_before_it(scanned) -> None:
    path, _ = scanned
    compare.select(_select(path, "all_vbconhmm_K2"))
    first = store._instance("all_vbconhmm_K2")
    with _locked(Project.open(path)) as project:
        for name, source in (("result-1", first), ("result-2", MODEL)):
            jobs.record_inputs(project, "result_snapshot", name, {("fit", source): "hash"})
    compare.select(_select(path, "all_vbconhmm_K2"))  # the same fit again changes nothing
    assert jobs.read_stale_marks(path) == []
    compare.select(_select(path, "all_vbconhmm_K3"))
    (mark,) = jobs.read_stale_marks(path)
    assert (mark.node, mark.instance, mark.edge) == ("result_snapshot", "result-1", 25)


@pytest.mark.parametrize(
    ("changes", "message"),
    [
        ({"analysis_set": "nobody"}, "no analysis set 'nobody'"),
        ({"version": 4}, "version 4 is not the latest"),
        ({"condition": "nobody"}, "no scan candidate for the condition 'nobody'"),
        ({"candidate": None}, "name the candidate"),
        ({"candidate": "nobody"}, "give one of: all_vbconhmm_K1, all_vbconhmm_K2"),
        ({"by": " "}, "needs the name of the person"),
        ({"report": "fits.txt"}, "must be a .json file"),
    ],
)
def test_a_selection_that_is_not_valid_writes_nothing(scanned, changes, message) -> None:
    path, _ = scanned
    before = _bytes(path)
    with pytest.raises(RequestRefused, match=message):
        compare.select(_select(path, "all_vbconhmm_K2", **changes))
    assert _bytes(path) == before


def test_a_report_never_replaces_another_file(scanned) -> None:
    path, _ = scanned
    for name, text in (("a.json", '{"format": "other"}'), ("b.json", "no json")):
        other = path.with_name(name)
        other.write_text(text, encoding="utf-8")
        with pytest.raises(RequestRefused, match="is not a comparison of fits"):
            compare.select(_select(path, "all_vbconhmm_K2", report=str(other)))
        assert other.read_text(encoding="utf-8") == text
    with pytest.raises(CommandFailed, match="cannot write the report"):
        missing = path.with_name("gone") / "fits.json"
        compare.select(_select(path, "all_vbconhmm_K2", report=str(missing)))
    assert active.read_active_fits(path) == {}


def test_a_selection_needs_the_lock_and_stores_all_or_nothing(scanned, monkeypatch) -> None:
    path, _ = scanned
    before = _bytes(path)
    lock.acquire(path, identity=lock.LockIdentity(host="elsewhere", user="someone", pid=42))
    with pytest.raises(CommandFailed, match="cannot take the lock"):
        compare.select(_select(path, "all_vbconhmm_K2"))
    lock.lock_path(path).unlink()

    append = approvals._append_approval

    def stolen(settings, approval) -> None:
        append(settings, approval)
        Project.open(path).steal_lock()

    monkeypatch.setattr(approvals, "_append_approval", stolen)
    with pytest.raises(CommandFailed, match="the active fit was not stored"):
        compare.select(_select(path, "all_vbconhmm_K2"))
    assert _bytes(path) == before


def _scale_traces(path: Path) -> None:
    """Change the corrected traces, as another bleedthrough factor does."""
    import h5py

    with h5py.File(path, "r+") as f:
        for layer in ("donor_corrected", "acceptor_corrected"):
            f["traces"][layer][...] = f["traces"][layer][()] * 2


def test_a_fit_of_changed_traces_has_a_context_of_its_own(scanned) -> None:
    path, version = scanned
    _scale_traces(path)
    assert version.changes() == ()  # an apparent set: its version says nothing of the traces
    again = service.run(_request(path, nstates=(3,)))
    (new,) = compare.compare_fits(path, [again.rows[0].scan_id])
    assert (new.rank, new.delta, new.stale) == (1, 0.0, ())
    old = next(f for f in compare.compare_fits(path) if f.name == "all_vbconhmm_K3")
    assert old.rank == 2 and old.stale
    with pytest.raises(RequestRefused, match="two states of the data"):
        compare.rank(path, [old.name, new.name])


def test_a_condition_is_selected_when_the_data_of_another_one_is_away(
    tmp_path,
    sidecar,  # noqa: F811
) -> None:
    project, keys = _store(tmp_path / "a", "one")
    other, theirs = _store(tmp_path / "b", "two")
    with _locked(project):
        ref = sets.link_project(project, other.path)
        _frozen(project, _definition(keys, members={OWNER: tuple(keys), ref: tuple(theirs)}))
    path = project.path
    service.run(_request(path, scope="condition", nstates=(2,)))
    here, away = compare.compare_fits(path)
    if here.candidate.part.project != OWNER:
        here, away = away, here
    other.path.rename(other.path.with_suffix(".away"))
    stored = compare.select(_select(path, here.name, condition=here.candidate.part.key))
    assert stored.active.candidate == here.name
    with pytest.raises(RequestRefused, match="is stale.*not at its stored path"):
        compare.select(_select(path, away.name, condition=away.candidate.part.key))


# --- one project, more than one writer -----------------------------------------------------------


def test_a_lock_that_this_process_holds_is_refused_and_stays(scanned) -> None:
    path, _ = scanned
    with _locked(Project.open(path)) as project:
        held = lock.read_lock(path)
        with pytest.raises(CommandFailed, match="cannot take the lock"):
            compare.select(_select(path, "all_vbconhmm_K2"))
        assert lock.read_lock(path) == held
        # A caller that holds it uses its own handle.
        assert compare.select_held(_select(path, "all_vbconhmm_K2"), project).selected
        assert lock.read_lock(path) == held


def test_an_approval_that_lands_during_a_selection_is_never_lost(scanned, monkeypatch) -> None:
    path, version = scanned
    evidence = path.with_name("other.json")
    evidence.write_text("{}", encoding="utf-8")
    append = approvals._append_approval
    with _locked(Project.open(path)) as project:
        given = {"step": "map.accept", "subject": "map-1", "by": "person", "actor": "B"}
        other = threading.Thread(
            target=approvals.record_approval,
            args=(project,),
            kwargs={**given, "report": evidence},
            daemon=True,
        )

        def beside(settings, approval):
            monkeypatch.setattr(approvals, "_append_approval", append)
            other.start()
            other.join(timeout=0.3)  # it waits for the selection
            assert other.is_alive()
            return append(settings, approval)

        monkeypatch.setattr(approvals, "_append_approval", beside)
        compare.select_held(_select(path, "all_vbconhmm_K2"), project)
        other.join(timeout=10)
        assert not other.is_alive()
    assert [a.step for a in approvals.read_approvals(path)] == ["fit.select", "map.accept"]
    assert active.current_active_fit(path, version.set_id, 1).name == "all_vbconhmm_K2"


def test_a_write_in_place_during_a_selection_refuses_the_selection(scanned, monkeypatch) -> None:
    # Some writers do not wait for a staged write, so the selection must not replace theirs.
    path, _ = scanned
    append = approvals._append_approval
    with _locked(Project.open(path)) as project:

        def beside(settings, approval):
            monkeypatch.setattr(approvals, "_append_approval", append)
            with h5py.File(path, "r+") as f:
                f["settings"].attrs["written_meanwhile"] = True
            return append(settings, approval)

        monkeypatch.setattr(approvals, "_append_approval", beside)
        with pytest.raises(CommandFailed, match="was changed during the selection; try again"):
            compare.select_held(_select(path, "all_vbconhmm_K2"), project)
        with h5py.File(path, "r") as f:
            assert f["settings"].attrs["written_meanwhile"]
        assert approvals.read_approvals(path) == []
        assert not path.with_name("fits.json").exists()  # the evidence of nothing
        assert compare.select_held(_select(path, "all_vbconhmm_K2"), project).selected


def test_a_policy_never_replaces_what_a_person_selects_meanwhile(scanned, monkeypatch) -> None:
    path, version = scanned
    choose, person = compare._gate_choice, []
    with _locked(Project.open(path)) as project:

        def by_policy(*args):
            chosen = choose(*args)
            request = _select(path, "all_vbconhmm_K3", report=str(path.with_name("mine.json")))
            thread = threading.Thread(target=compare.select_held, args=(request, project))
            person.append(thread)
            thread.start()
            thread.join(timeout=0.3)  # it waits for the policy
            assert thread.is_alive()
            return chosen

        monkeypatch.setattr(compare, "_gate_choice", by_policy)
        compare.select_held(_select(path), project, approvals=_gate(path, **_BEST))
        person[0].join()
    assert active.current_active_fit(path, version.set_id, 1).name == "all_vbconhmm_K3"
    assert [a.by for a in approvals.read_approvals(path)] == ["policy", "person"]


# --- the evidence --------------------------------------------------------------------------------


def _evidence_holds(path: Path) -> list[str]:
    """Return the report name of each approval; each file, also its PNG, has its checksum."""
    names = []
    for approval in approvals.read_approvals(path):
        for name, checksum in approval.report.items():
            assert approvals._sha256(path.with_name(name)) == checksum
        name, image = approval.report
        assert image == Path(name).with_suffix(".png").name
        names.append(name)
    return names


def test_a_later_selection_never_replaces_the_evidence_of_an_earlier_one(scanned) -> None:
    path, _ = scanned
    for name in ("all_vbconhmm_K2", "all_vbconhmm_K3", "all_vbconhmm_K2"):
        result = compare.select(_select(path, name))
        assert next(iter(result.active.approval.report)) == result.report.name
    assert _evidence_holds(path) == ["fits.json", "fits-2.json", "fits-3.json"]


def test_the_evidence_of_another_project_stays_too(scanned, tmp_path) -> None:
    path, _ = scanned
    compare.select(_select(path, "all_vbconhmm_K2"))
    copy = tmp_path / "copy.tether"
    copy.write_bytes(path.read_bytes())
    report = str(path.with_name("fits.json"))
    other = compare.select(_select(copy, "all_vbconhmm_K3", report=report))
    assert other.report.name == "fits-2.json"
    assert _evidence_holds(path) == ["fits.json"]


@pytest.mark.parametrize("stops", [True, False])
def test_the_approved_report_of_a_stop_in_another_project_stays(scanned, tmp_path, stops) -> None:
    path, _ = scanned
    copy = tmp_path / "copy.tether"
    copy.write_bytes(path.read_bytes())
    with pytest.raises(recipe.ApprovalStop) as stop:
        compare.select(_select(path), approvals=_gate(path))
    report = Path(stop.value.report)
    given = {"step": "fit.select", "subject": stop.value.subject, "report": report}
    with _locked(Project.open(path)) as project:
        approvals.record_approval(project, by="person", actor="A", **given)
    if stops:  # with another comparison: it has one more scan
        assert service.run(_request(copy, nstates=(3,))).failed == ()
        with pytest.raises(recipe.ApprovalStop) as other:
            compare.select(_select(copy, report=str(report)), approvals=_gate(copy))
        written = Path(other.value.report)
    else:
        written = compare.select(_select(copy, "all_vbconhmm_K2", report=str(report))).report
    assert written.name == "fits-2.json"
    assert _evidence_holds(path) == ["fits.json"]


def test_a_report_that_changes_before_the_selection_is_stored_stops_it(
    scanned, monkeypatch
) -> None:
    path, _ = scanned
    before, append = _bytes(path), approvals._append_approval

    def replaced(settings, approval):
        path.with_name("fits.json").write_text("{}", encoding="utf-8")
        return append(settings, approval)

    monkeypatch.setattr(approvals, "_append_approval", replaced)
    with pytest.raises(CommandFailed, match="fits.json was changed during the selection"):
        compare.select(_select(path, "all_vbconhmm_K2"))
    assert _bytes(path) == before
    assert path.with_name("fits.json").read_text(encoding="utf-8") == "{}"  # not ours to remove


# --- a recipe ------------------------------------------------------------------------------------


def _gate(path: Path, **policy) -> recipe.ApprovalGate:
    values = {"step": "fit.select", **policy}
    checked = recipe.check_policy(values) if policy else None
    step = recipe.RecipeStep(1, _select(path), checked)
    made = recipe.Recipe(path.parent, "ab" * 32, 3, (step,))
    return recipe.ApprovalGate(made, step)


_BEST = {"rule": "best-score", "family": "vbconhmm", "score": "elbo", "otherwise": "fail"}


def test_a_recipe_with_no_policy_stops_with_the_comparison(scanned) -> None:
    path, version = scanned
    before = _bytes(path)
    with pytest.raises(recipe.ApprovalStop) as stop:
        compare.select(_select(path), approvals=_gate(path))
    assert (stop.value.step, stop.value.subject) == ("fit.select", f"{version.set_id}/v1")
    report = json.loads(Path(stop.value.report).read_text(encoding="utf-8"))
    assert report["selected"] is None and len(report["fits"]) == 3
    assert _bytes(path) == before
    # An approval with no fit selects nothing: the run stops again.
    given = {"step": "fit.select", "subject": stop.value.subject, "report": stop.value.report}
    with _locked(Project.open(path)) as project:
        approvals.record_approval(project, by="person", actor="A", **given)
    for _ in range(2):  # the same comparison again: no new report, and the evidence stays
        with pytest.raises(recipe.ApprovalStop) as again:
            compare.select(_select(path), approvals=_gate(path))
        assert Path(again.value.report).name == "fits.json"
    assert _evidence_holds(path) == ["fits.json"]
    assert not path.with_name("fits-2.json").exists()
    # The selection of a person lets the run go on, and the policy does not replace it.
    compare.select(_select(path, "all_vbconhmm_K3"))
    after = _bytes(path)
    for gate in (_gate(path), _gate(path, **_BEST)):
        result = compare.select(_select(path), approvals=gate)
        assert not result.selected and result.active.candidate == "all_vbconhmm_K3"
    assert _bytes(path) == after


def test_a_policy_selects_the_best_score_and_is_recorded(scanned) -> None:
    path, _ = scanned
    gate = _gate(path, **_BEST)
    result = compare.select(_select(path), approvals=gate)
    assert result.selected and result.active.candidate == "all_vbconhmm_K2"
    approval = result.active.approval
    assert (approval.by, approval.actor) == ("policy", gate.step.policy.text)
    assert (approval.recipe_sha256, approval.recipe_version) == ("ab" * 32, 3)
    with pytest.raises(RequestRefused, match="only with a fit.select policy"):
        compare.select(_select(path, "all_vbconhmm_K3"), approvals=gate)


def test_a_policy_selects_again_when_the_active_fit_is_stale(scanned) -> None:
    path, version = scanned
    compare.select(_select(path), approvals=_gate(path, **_BEST))
    with _locked(Project.open(path)) as project:
        reject(path, version.molecules[0].molecule_key)
        sets.freeze_analysis_set(project, version.set_id, _person())
    service.run(_request(path))
    result = compare.select(_select(path), approvals=_gate(path, **_BEST))
    assert result.selected and result.active.candidate == "all_vbconhmm_K2_2"
    assert (result.active.version, len(active.read_active_fits(path))) == (2, 2)


def test_a_policy_can_name_the_state_count(scanned) -> None:
    path, _ = scanned
    rule = {"rule": "model", "family": "vbconhmm", "otherwise": "stop"}
    with pytest.raises(recipe.ApprovalStop, match="no current fit .* with 7 states") as stop:
        compare.select(_select(path), approvals=_gate(path, **rule, n_states=7))
    assert Path(stop.value.report).is_file()
    result = compare.select(_select(path), approvals=_gate(path, **rule, n_states=3))
    assert result.active.candidate == "all_vbconhmm_K3"


def test_a_policy_never_ranks_a_family_with_no_score(frozen, sidecar) -> None:  # noqa: F811
    path, _ = frozen
    service.run(_request(path, families=("kmeans_vbhmm",)))
    before = _bytes(path)
    with pytest.raises(recipe.RecipeError, match="it has no score"):
        _gate(path, **{**_BEST, "family": "kmeans_vbhmm", "score": "none"})
    with pytest.raises(CommandFailed, match="no current fit of the family 'vbconhmm'"):
        compare.select(_select(path), approvals=_gate(path, **_BEST))
    assert _bytes(path) == before
    # Its state count can still be named.
    rule = {"rule": "model", "family": "kmeans_vbhmm", "n_states": 2, "otherwise": "fail"}
    assert compare.select(_select(path), approvals=_gate(path, **rule)).selected


def test_a_policy_never_ranks_across_two_clip_ranges(scanned) -> None:
    path, _ = scanned
    service.run(_request(path, settings=("clip_max=3",)))
    with pytest.raises(CommandFailed, match="more than one fit .* two clip ranges"):
        compare.select(_select(path), approvals=_gate(path, **_BEST))


@pytest.mark.parametrize(
    "rule",
    [_BEST, {"rule": "model", "family": "vbconhmm", "n_states": 2, "otherwise": "fail"}],
    ids=["best-score", "model"],
)
def test_a_second_clip_range_counts_also_when_its_fits_have_no_score(
    scanned, monkeypatch, rule
) -> None:
    path, _ = scanned
    monkeypatch.setattr(store, "score_of", lambda model: (None, "ELBO"))
    service.run(_request(path, settings=("clip_max=3",)))
    assert {f.rank for f in compare.compare_fits(path)[3:]} == {None}
    with pytest.raises(CommandFailed, match="more than one fit .* two clip ranges"):
        compare.select(_select(path), approvals=_gate(path, **rule))


# --- what reads the active fit -------------------------------------------------------------------


def test_a_plot_reads_the_active_fit_of_the_whole_version(scanned) -> None:
    path, version = scanned
    assert plots.idealization_models(path) == [MODEL]  # no candidate without a selection
    compare.select(_select(path, "all_vbconhmm_K3"))
    name = store._instance("all_vbconhmm_K3")
    assert plots.idealization_models(path) == [name, MODEL]
    assert core.list_idealizations(path) == [MODEL]
    model = store.read_scan_model(path, "all_vbconhmm_K3")
    assert plots.state_levels(path, name) == pytest.approx(list(model.means))
    series = [plots.PlotSeries("all", None)]
    drawn = plots.compose_plot(path, "population_dwell_times", series, model_name=name)
    assert drawn.missing is None and [s.stale for s in drawn.staleness] == [0]
    compare.select(_select(path, "all_vbconhmm_K2"))
    assert plots.idealization_models(path) == [store._instance("all_vbconhmm_K2"), MODEL]
    with pytest.raises(KeyError, match="was never the active fit"):
        core.read_idealization(path, store._instance("all_vbconhmm_K1"))
    assert len(version.molecules) == 4


def test_a_plot_leaves_a_stale_active_fit_out_unless_it_is_asked_for(scanned) -> None:
    path, version = scanned
    compare.select(_select(path, "all_vbconhmm_K2"))
    name = store._instance("all_vbconhmm_K2")
    with _locked(Project.open(path)) as project:
        reject(path, version.molecules[0].molecule_key)
        sets.freeze_analysis_set(project, version.set_id, _person())
    assert plots.idealization_models(path) == [MODEL, name]
    keys = [m.molecule_key for m in version.molecules]
    assert core.stale_molecule_keys(path, name) == keys
    assert core.live_molecule_keys(path, name) == []
    out, kept = (
        plots.compose_plot(
            path,
            "population_dwell_times",
            [plots.PlotSeries("all", None, include_stale=i)],
            model_name=name,
        )
        for i in (False, True)
    )
    assert out.missing is None and out.molecules[0].molecule_ids == ()
    assert len(kept.molecules[0].molecule_ids) == 3
    assert out.staleness[0].stale == 3  # the rejected molecule is out for another reason


def test_an_active_fit_whose_data_changed_is_last_with_no_new_version(scanned) -> None:
    path, _ = scanned
    compare.select(_select(path, "all_vbconhmm_K2"))
    name = store._instance("all_vbconhmm_K2")
    assert plots.idealization_models(path) == [name, MODEL]
    _edit(path, "molecules", analysis_window=[(0, 6)])
    assert jobs.read_stale_marks(path) == []  # nothing marked it, and it is stale all the same
    assert plots.idealization_models(path) == [MODEL, name]


def test_a_plot_can_read_an_active_fit_that_was_replaced_by_its_name(scanned) -> None:
    path, _ = scanned
    compare.select(_select(path, "all_vbconhmm_K3"))
    compare.select(_select(path, "all_vbconhmm_K2"))
    old, new = (store._instance(f"all_vbconhmm_{k}") for k in ("K3", "K2"))
    replaced = [n for n in (old, new, MODEL) if plots.is_replaced_active_fit(path, n)]
    assert replaced == [old]
    series = [plots.PlotSeries("all", None)]
    earlier, now = (
        plots.compose_plot(path, "population_dwell_times", series, model_name=name)
        for name in (old, new)
    )
    assert earlier.missing is None and now.missing is None
    assert "is not the active fit" in " ".join(earlier.warnings)
    assert "is not the active fit" not in " ".join(now.warnings)


def test_rates_are_never_those_of_a_stale_active_fit(scanned) -> None:
    import h5py

    path, _ = scanned
    compare.select(_select(path, "all_vbconhmm_K2"))
    name = store._instance("all_vbconhmm_K2")
    with h5py.File(path, "r+") as f:  # the stand-in sidecar gives no counts
        f["settings"][name]["tmatrix"][...] = [[90.0, 10.0], [20.0, 80.0]]
    fresh = model_rate_bounds(path, name, dt=0.1)
    _edit(path, "molecules", analysis_window=[(0, 6)])
    with pytest.raises(store.CandidateStale, match="gives no current rates"):
        model_rate_bounds(path, name, dt=0.1)
    asked = model_rate_bounds(path, name, dt=0.1, include_stale=True)
    assert asked.rates.tolist() == fresh.rates.tolist()


def test_the_data_of_an_active_fit_is_read_once_until_a_file_changes(scanned, monkeypatch) -> None:
    path, _ = scanned
    compare.select(_select(path, "all_vbconhmm_K2"))
    name = store._instance("all_vbconhmm_K2")
    reads, read = [], active.stale_reasons
    monkeypatch.setattr(active, "stale_reasons", lambda p, c: (reads.append(1), read(p, c))[1])
    # A file of this moment can change again with the same time on it, so nothing is kept.
    for _ in range(2):
        assert plots.idealization_models(path) == [name, MODEL]
    assert len(reads) == 2
    os.utime(path, ns=(10**18, 10**18))
    for _ in range(3):
        assert plots.idealization_models(path) == [name, MODEL]
        assert core.stale_molecule_keys(path, name) == []
    assert len(reads) == 3
    _edit(path, "molecules", analysis_window=[(0, 6)])
    assert plots.idealization_models(path) == [MODEL, name]


def test_the_active_fit_of_a_condition_or_with_no_shared_states_is_not_a_model(
    conditions,
) -> None:
    path, _ = conditions
    compare.select(_select(path, "A-construct_vbconhmm_K2", condition="A-construct"))
    service.run(_request(path, families=("vbfret",), nstates=(2,)))
    compare.select(_select(path, "all_vbfret_K2"))
    assert len(active.read_active_fits(path)) == 2
    assert plots.idealization_models(path) == [MODEL]


def test_a_layer_can_read_the_active_fit_of_its_condition(tmp_path, sidecar) -> None:  # noqa: F811
    path = _two_conditions(tmp_path, shared=False)
    _freeze(path)
    service.run(_request(path, scope="condition"))
    kinds = ("A-construct", "B-construct")
    for name in kinds:
        compare.select(_select(path, f"{name}_vbconhmm_K2", condition=name))
    names = [store._instance(f"{name}_vbconhmm_K2") for name in kinds]
    # The model of a whole plot is no fit of one condition; the one of a layer can be (#2225).
    assert plots.idealization_models(path) == [MODEL]
    assert plots.idealization_models(path, conditions=True) == [*reversed(names), MODEL]
    keys = [m["molecule_key"].decode() for m in read_molecules(path)]
    parts = (keys[:3], keys[3:])
    layers = [plots.PlotSeries(n, tuple(part)) for n, part in zip(kinds, parts, strict=True)]
    assert [p.model for p in plots.layer_proposals(path, layers)] == names

    def drawn():
        own = [replace(s, model=plots.LayerModel(n)) for s, n in zip(layers, names, strict=True)]
        return plots.compose_plot(path, "population_dwell_times", own)

    first = drawn()
    assert first.drawn, first.missing
    assert [fit.model_name for fit in first.fits] == names
    assert not any("not the active fit" in text for text in first.warnings)
    # Another selection takes the place of one: the layer still reads the fit that it names.
    compare.select(_select(path, "A-construct_vbconhmm_K3", condition="A-construct"))
    again = drawn()
    assert again.drawn and [fit.model_name for fit in again.fits] == names
    assert [text for text in again.warnings if "not the active fit" in text] == [
        f"{names[0]!r} is not the active fit: another fit was selected after it."
    ]
    # A whole plot cannot read it: it holds the molecules of one condition only.
    whole = plots.compose_plot(path, "population_dwell_times", layers, model_name=names[0])
    assert not whole.drawn and "which this project does not have" in whole.missing
    assert [plots.is_replaced_active_fit(path, names[0], conditions=c) for c in (0, 1)] == [0, 1]
    newest = store._instance("A-construct_vbconhmm_K3")
    assert plots.layer_proposals(path, layers)[0].model == newest
    # A change of the data makes them stale: they are proposed after a fit that is not.
    _edit(path, "molecules", analysis_window=[(0, 6)])
    assert active.active_condition_fits(path)[1]


def test_a_plot_reads_only_the_molecules_of_its_project(tmp_path, sidecar) -> None:  # noqa: F811
    project, keys = _store(tmp_path / "a", "one")
    other, theirs = _store(tmp_path / "b", "two")
    with _locked(project):
        ref = sets.link_project(project, other.path)
        _frozen(project, _definition(keys, members={OWNER: tuple(keys), ref: tuple(theirs)}))
    service.run(_request(project.path, nstates=(2,)))
    compare.select(_select(project.path, "all_vbconhmm_K2"))
    stored = core.read_idealization(project.path, store._instance("all_vbconhmm_K2"))
    assert sorted(stored.molecule_keys) == sorted(keys)
    assert {len(v) for v in (stored.state_paths, stored.idealized, stored.input_hashes)} == {4}
    assert store.read_scan_model(project.path, "all_vbconhmm_K2").n_molecules == 8


def test_a_candidate_is_never_fitted_again_in_its_place(scanned) -> None:
    path, _ = scanned
    compare.select(_select(path, "all_vbconhmm_K2"))
    before = _bytes(path)
    with pytest.raises(ValueError, match="names a candidate of a model scan"):
        core.reidealize(path, store._instance("all_vbconhmm_K2"))
    assert _bytes(path) == before
