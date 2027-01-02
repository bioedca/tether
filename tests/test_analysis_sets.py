# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""Named analysis sets with frozen versions (#934, ADR-0178).

Locks the acceptance criteria of #934: a removed member keeps its data; a set has a name,
members of one or more projects, condition groups, a filter, a scope and a mode; a freeze
stores the trace ids, windows, correction versions and replicates, and no later action
changes it; the refusals; the stale marks of a new version; the population functions take a
version; a moved project is linked again by its checksum. The stores come from the shared
test-only builders; nothing here is a scientific oracle.
"""

from __future__ import annotations

import ast
import contextlib
import hashlib
import json
import os
import re
import shutil
import threading
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from pathlib import Path

import numpy as np
import pytest

pytest.importorskip("h5py")

import h5py  # noqa: E402

from _analysis_store import MEANS, build_store_with_model  # noqa: E402
from test_analysis_selection import (  # noqa: E402, PLC2701
    ENTRY_POINTS,
    READS_IDEALIZATION,
    _call,
    _same,
)
from test_review_snapshots import corrected_review_project  # noqa: E402, PLC2701
from tether import analysis  # noqa: E402
from tether.analysis import population_apparent_e_histogram as histogram  # noqa: E402
from tether.analysis import population_dwell_times  # noqa: E402
from tether.analysis._store import record_reads  # noqa: E402, PLC2701
from tether.analysis.replicates import ReplicateAssignment  # noqa: E402
from tether.analysis.selection import MoleculeSelection  # noqa: E402
from tether.io.schema import SCHEMA_VERSION, TABLE  # noqa: E402
from tether.project import Project, jobs, lock  # noqa: E402
from tether.project import analysis_sets as sets  # noqa: E402
from tether.project import curation_finishes as cf  # noqa: E402
from tether.project import readiness as rd  # noqa: E402
from tether.project.correction_states import Actor, AnalysisMode  # noqa: E402
from tether.project.export import export_subset_tether  # noqa: E402
from tether.project.labels import accept, reject  # noqa: E402
from tether.project.movie_metadata import set_frame_time  # noqa: E402

SOURCE = Path(__file__).resolve().parents[1] / "src" / "tether" / "project" / "analysis_sets.py"
_QT = ("PySide6", "PySide2", "PyQt6", "PyQt5", "shiboken6", "qtpy", "pyqtgraph", "napari")
ME = Actor.person("A. Curator")
_STATES = np.tile(np.array([0, 0, 0, 1, 1, 1, 0, 0]), (4, 1))
OWNER = sets.OWNER
MODEL = "m"


def _edit(path: Path, group: str, **columns: list) -> None:
    with h5py.File(path, "r+") as f:
        table = f[group][TABLE][()]
        for name, values in columns.items():
            for i, value in enumerate(values):
                table[name][i] = value
        f[group][TABLE][()] = table


def _store(folder: Path, name: str, *, distinct: bool = True) -> tuple[Project, list[str]]:
    """Four undecided molecules of one movie. ``distinct`` gives them ids of their own."""
    folder.mkdir(parents=True, exist_ok=True)
    project, keys = build_store_with_model(
        folder, _STATES, MEANS[:2], name=f"{name}.tether", model_name=MODEL
    )
    if distinct:
        movie, sha = f"mov-{name}", hashlib.sha256(name.encode()).hexdigest()
        keys = [f"{name}-{k}" for k in keys]
        _edit(project.path, "movies", movie_id=[movie], sha256=[sha])
        _edit(project.path, "molecules", movie_id=[movie] * 4, molecule_key=keys)
        with h5py.File(project.path, "r+") as f:
            f["idealization"][MODEL]["molecule_key"][...] = keys
    return project, keys


@pytest.fixture
def owner(tmp_path: Path):
    project, keys = _store(tmp_path / "day1", "one")
    project.acquire_lock()
    yield project, keys
    project.release_lock()


def _definition(keys: list[str], **changes: object) -> sets.AnalysisSetDefinition:
    base = sets.AnalysisSetDefinition("WT", AnalysisMode.APPARENT, {OWNER: tuple(keys)})
    return replace(base, **changes)


def _frozen(project: Project, definition: sets.AnalysisSetDefinition) -> sets.AnalysisSetVersion:
    saved = sets.save_analysis_set(project, definition, ME)
    return sets.freeze_analysis_set(project, saved.set_id, ME)


def _tables(path: Path) -> dict[str, bytes]:
    """Every dataset of the project outside ``/settings``."""
    out: dict[str, bytes] = {}

    def visit(name: str, item: object) -> None:
        if isinstance(item, h5py.Dataset) and not name.startswith("settings"):
            out[name] = repr(item[()].tolist()).encode()

    with h5py.File(path, "r") as f:
        f.visititems(visit)
    return out


# --- the definition and its revisions -----------------------------------------------------------


def test_a_set_stores_its_name_members_groups_filter_scope_and_mode(owner, tmp_path) -> None:
    project, keys = owner
    other, theirs = _store(tmp_path / "day2", "two")
    ref = sets.link_project(project, other.path)
    with h5py.File(project.path, "r") as f:
        condition = f["molecules"][TABLE]["condition_id"][0].decode()
    definition = sets.AnalysisSetDefinition(
        "WT 35 pM",
        AnalysisMode.APPARENT,
        {OWNER: tuple(keys), ref: tuple(theirs)},
        molecule_filter=sets.MoleculeFilter.ACCEPTED,
        scope=sets.SetScope.PER_MOVIE,
        kinetic=False,
        groups={"WT": ((OWNER, condition), (ref, condition))},
        biological_replicates={ref: {"mov-two": "prep 2"}},
    )
    saved = sets.save_analysis_set(project, definition, ME)

    assert saved.revision == 1
    assert saved.saved_by == ME
    assert sets.read_analysis_sets(project.path) == {saved.set_id: saved}
    assert sets.read_analysis_set(project.path, saved.set_id).definition == definition
    with h5py.File(project.path, "r") as f:
        assert int(f.attrs["schema_version"]) == SCHEMA_VERSION
    with h5py.File(other.path, "r") as f:
        assert not [name for name in f["settings"] if name.startswith("analysis_set")]


def test_removing_a_member_deletes_no_project_data(owner) -> None:
    project, keys = owner
    saved = sets.save_analysis_set(project, _definition(keys), ME)
    first = sets.freeze_analysis_set(project, saved.set_id, ME)
    before = _tables(project.path)

    fewer = sets.save_analysis_set(project, _definition(keys[1:]), ME, set_id=saved.set_id)
    second = sets.freeze_analysis_set(project, saved.set_id, ME)

    assert fewer.revision == 2
    assert [m.molecule_key for m in second.molecules] == keys[1:]
    assert _tables(project.path) == before
    assert sets.read_analysis_set_version(project.path, saved.set_id, 1) == first


def test_a_definition_that_says_two_things_is_refused(owner) -> None:
    project, keys = owner
    with pytest.raises(ValueError, match="needs a name"):
        _definition(keys, name=" ")
    with pytest.raises(ValueError, match="'c' of 'owner' is in 2 groups"):
        _definition(keys, groups={"A": ((OWNER, "c"),), "B": ((OWNER, "c"),)})
    with pytest.raises(ValueError, match="biological replicate needs a label"):
        _definition(keys, biological_replicates={OWNER: {"mov-one": ""}})
    with pytest.raises(TypeError, match="list of molecule keys"):
        _definition(keys, members={OWNER: keys[0]})
    with pytest.raises(KeyError, match="no linked project prj-x"):
        sets.save_analysis_set(project, _definition(keys, members={"prj-x": ("k",)}), ME)
    sets.save_analysis_set(project, _definition(keys), ME)
    with pytest.raises(ValueError, match="with the name 'WT'"):
        sets.save_analysis_set(project, _definition(keys[1:]), ME)


def test_a_write_needs_the_lock_of_the_owner(tmp_path) -> None:
    project, keys = _store(tmp_path, "one")
    with pytest.raises(lock.LockedError):
        sets.save_analysis_set(project, _definition(keys), ME)
    assert sets.read_analysis_sets(project.path) == {}


# --- the freeze ---------------------------------------------------------------------------------


def test_a_version_holds_the_traces_windows_and_replicates_and_never_changes(owner) -> None:
    project, keys = owner
    set_frame_time(project.path, "mov-one", 0.1)
    _edit(project.path, "molecules", analysis_window=[(1, 7), (0, 0)])
    version = _frozen(project, _definition(keys))

    with h5py.File(project.path, "r") as f:
        ids = [i.decode() for i in f["molecules"][TABLE]["molecule_id"]]
    assert [m.molecule_id for m in version.molecules] == ids
    assert [m.window for m in version.molecules] == [(1, 7), (0, 8), (0, 8), (0, 8)]
    (movie,) = version.movies
    assert movie.frame_time == 0.1
    assert movie.technical_replicate == hashlib.sha256(b"one").hexdigest()
    assert movie.biological_replicate is None
    assert version.projects[OWNER]["correction_version"] is None

    _edit(project.path, "molecules", analysis_window=[(2, 6)])
    reject(project.path, keys[3])
    assert sets.read_analysis_set_version(project.path, version.set_id, 1) == version
    assert version.changes() == (
        "this project: 1 molecule(s) left the set",
        "this project: the window of 1 molecule(s) changed",
    )


def test_an_unchanged_set_is_not_frozen_again(owner) -> None:
    project, keys = owner
    version = _frozen(project, _definition(keys))
    sets.save_analysis_set(project, _definition(keys, name="new name"), ME, set_id=version.set_id)
    assert sets.freeze_analysis_set(project, version.set_id, ME) == version


def test_a_version_that_was_changed_by_hand_is_refused(owner) -> None:
    project, keys = owner
    version = _frozen(project, _definition(keys))
    with h5py.File(project.path, "r+") as f:
        ds = f["settings"]["analysis_set_versions"]
        row = ds[0]
        row["document"] = row["document"].replace(b'"pooled"', b'"per_movie"')
        ds[0] = row
    with pytest.raises(ValueError, match="does not match its SHA-256"):
        sets.read_analysis_set_versions(project.path, version.set_id)


def test_the_filters_read_the_labels_and_the_finished_curation_at_the_freeze(owner) -> None:
    project, keys = owner
    accept(project.path, keys[0])
    reject(project.path, keys[1])
    default = _frozen(project, _definition(keys))
    assert [m.molecule_key for m in default.molecules] == [keys[0], *keys[2:]]
    assert default.projects[OWNER]["n_rejected"] == 1

    cf.finish_curation(project, "mov-one", cf.Undecided.LEAVE_OUT, ME)
    finished = sets.freeze_analysis_set(project, default.set_id, ME)
    assert finished.version == 2
    assert [m.molecule_key for m in finished.molecules] == keys[:1]
    assert finished.projects[OWNER]["n_undecided"] == 2

    cf.reopen_curation(project, "mov-one", ME)
    accepted = _definition(keys, name="A", molecule_filter=sets.MoleculeFilter.ACCEPTED)
    assert [m.molecule_key for m in _frozen(project, accepted).molecules] == keys[:1]


def _shared_key(project: Project, keys: list[str]) -> None:
    """Put the last molecule in a movie of its own, with the key of the first one."""
    movies = ["mov-one"] * 3 + ["mov-b"]
    _edit(project.path, "molecules", movie_id=movies, molecule_key=[*keys[:3], keys[0]])


def test_the_filters_read_each_molecule_and_not_its_key(owner) -> None:
    project, keys = owner
    _shared_key(project, keys)
    with h5py.File(project.path, "r") as f:
        ids = [i.decode() for i in f["molecules"][TABLE]["molecule_id"]]
    members = keys[:3]
    _edit(project.path, "molecules", curation_label=[1, 1, 1, 0])
    accepted = _definition(members, molecule_filter=sets.MoleculeFilter.ACCEPTED)
    # A selection names keys, so it cannot take one of the two molecules without the other.
    (problem,) = sets.check_analysis_set(project.path, accepted).problems
    assert ids[3] in problem
    assert "accept it, or take its key out of the set" in problem
    assert sets.check_analysis_set(project.path, _definition(members)).problems == ()
    cf.finish_curation(project, "mov-b", cf.Undecided.LEAVE_OUT, ME)
    (problem,) = sets.check_analysis_set(project.path, _definition(members)).problems
    assert ids[3] in problem

    # Left out in one movie, open in the other one.
    _edit(project.path, "molecules", curation_label=[0])
    (problem,) = sets.check_analysis_set(project.path, _definition(members)).problems
    assert ids[3] in problem

    # An analysis can also be told to take the rejected molecules.
    _edit(project.path, "molecules", curation_label=[1, 1, 1, -1])
    (problem,) = sets.check_analysis_set(project.path, accepted).problems
    assert ids[3] in problem

    version = _frozen(project, _definition(keys[1:3]))
    assert [m.molecule_id for m in version.molecules] == ids[1:3]
    for rejected in (False, True):
        taken = histogram(project, molecule_keys=version, include_rejected=rejected)
        assert taken.n_molecules == 2


def test_a_corrected_set_needs_analysis_ready_and_names_the_members(tmp_path) -> None:
    from tether.project.review_snapshots import finish_review

    project = corrected_review_project(tmp_path)
    try:
        with h5py.File(project.path, "r") as f:
            keys = [k.decode() for k in f["molecules"][TABLE]["molecule_key"]]
        other, theirs = _store(tmp_path / "day2", "two")
        ref = sets.link_project(project, other.path)
        corrected = _definition(keys, mode=AnalysisMode.CORRECTED)
        saved = sets.save_analysis_set(project, corrected, ME)
        with pytest.raises(sets.AnalysisSetRefused, match="this project is in CORRECTED_REVIEW"):
            sets.freeze_analysis_set(project, saved.set_id, ME)
        apparent = replace(corrected, mode=AnalysisMode.APPARENT)
        assert sets.check_analysis_set(project.path, apparent).problems == ()

        snapshot = finish_review(project, ME)
        version = sets.freeze_analysis_set(project, saved.set_id, ME)
        record = version.projects[OWNER]
        assert record["correction_version"] == 1
        assert record["review_snapshot_sha256"] == snapshot.snapshot_sha256
        assert version.molecule_keys_in(project) == tuple(keys)

        both = replace(corrected, members={OWNER: tuple(keys), ref: tuple(theirs)})
        (problem,) = sets.check_analysis_set(project.path, both).problems
        assert problem == (
            "two.tether is in APPARENT_REVIEW, and a corrected set needs ANALYSIS_READY"
        )
    finally:
        project.release_lock()


def test_apparent_and_corrected_data_in_one_set_are_refused(tmp_path, monkeypatch) -> None:
    from tether.project import correction_versions
    from tether.project.review_snapshots import finish_review

    project = corrected_review_project(tmp_path)
    try:
        finish_review(project, ME)
        with h5py.File(project.path, "r") as f:
            table = f["molecules"][TABLE][()]
        # As a molecule added after the approval reads: it has no factors of its own.
        _edit(project.path, "molecules", correction_method=["apparent-E (corrections unavailable)"])
        monkeypatch.setattr(correction_versions, "applied_correction_version", lambda _path: 1)
        keys = [k.decode() for k in table["molecule_key"]]
        corrected = _definition(keys, mode=AnalysisMode.CORRECTED)
        (problem,) = sets.check_analysis_set(project.path, corrected).problems
        assert problem.startswith("1 molecule(s) of this project have only apparent E, and one set")
        assert table["molecule_id"][0].decode() in problem
        fewer = replace(corrected, members={OWNER: tuple(keys[1:])})
        assert sets.check_analysis_set(project.path, fewer).problems == ()
    finally:
        project.release_lock()


def test_a_kinetic_set_needs_one_frame_time(owner, tmp_path) -> None:
    project, keys = owner
    other, theirs = _store(tmp_path / "day2", "two")
    set_frame_time(project.path, "mov-one", 0.1)
    ref = sets.link_project(project, other.path)
    mixed = _definition(keys, members={OWNER: tuple(keys), ref: tuple(theirs)})
    saved = sets.save_analysis_set(project, mixed, ME)
    with pytest.raises(sets.AnalysisSetRefused, match=r"0\.1 s: this project mov-one; unknown: tw"):
        sets.freeze_analysis_set(project, saved.set_id, ME)
    assert sets.read_analysis_set_versions(project.path, saved.set_id) == []
    assert sets.check_analysis_set(project.path, replace(mixed, kinetic=False)).problems == ()


def test_a_molecule_that_is_in_the_set_two_times_is_reported(tmp_path) -> None:
    project, keys = _store(tmp_path / "day1", "one", distinct=False)
    other, same = _store(tmp_path / "copy", "two", distinct=False)
    assert same == keys  # the same movie, extracted into two projects
    project.acquire_lock()
    ref = sets.link_project(project, other.path)
    definition = _definition(keys, members={OWNER: tuple(keys), ref: (keys[2],)})
    check = sets.check_analysis_set(project.path, definition)
    version = _frozen(project, definition)
    project.release_lock()
    assert check.problems == ()
    assert list(check.duplicates) == [keys[2]] == list(version.duplicates)
    assert [place[0] for place in version.duplicates[keys[2]]] == [OWNER, ref]
    # One movie is one technical replicate, whichever project it is in.
    assert len({m.technical_replicate for m in version.movies}) == 1


def test_a_member_that_is_gone_and_an_empty_set_are_refused(owner) -> None:
    project, keys = owner
    check = sets.check_analysis_set(project.path, _definition([*keys, "gone"]))
    assert check.problems == ("this project does not hold 1 member(s) of the set",)
    accepted = _definition(keys, molecule_filter=sets.MoleculeFilter.ACCEPTED)
    check = sets.check_analysis_set(project.path, accepted)
    assert check.problems == ("no molecule passes the molecule filter",)


# --- a new version and the stale marks ----------------------------------------------------------


def _record_made_from(project: Project, node: str, name: str, version) -> None:
    inputs = {("analysis_set_version", version.instance): version.identity}
    jobs.record_inputs(project, node, name, inputs)


def test_a_new_version_marks_the_records_of_the_old_one(owner) -> None:
    project, keys = owner
    first = _frozen(project, _definition(keys))
    for node in ("fit", "result_snapshot"):
        _record_made_from(project, node, f"{node}-1", first)
    sets.save_analysis_set(project, _definition(keys[:3]), ME, set_id=first.set_id)
    assert jobs.read_stale_marks(project.path) == []

    second = sets.freeze_analysis_set(project, first.set_id, ME)

    marks = jobs.read_stale_marks(project.path)
    assert {(m.node, m.instance, m.edge) for m in marks} == {
        ("fit", "fit-1", 23),
        ("result_snapshot", "result_snapshot-1", 24),
    }
    assert len(sets.read_analysis_set_versions(project.path, first.set_id)[0].molecules) == 4
    assert {s.stage for s in rd.read_project_readiness(project.path).stale} == {"fits", "results"}

    # A record made from the old version again does not replace the marked one.
    for node in ("fit", "result_snapshot"):
        _record_made_from(project, node, f"{node}-old", first)
    assert {s.stage for s in rd.read_project_readiness(project.path).stale} == {"fits", "results"}

    for node in ("fit", "result_snapshot"):
        _record_made_from(project, node, f"{node}-2", second)
    assert rd.read_project_readiness(project.path).stale == ()


def test_a_new_trace_generation_marks_the_version_until_the_next_one(owner) -> None:
    project, keys = owner
    first = _frozen(project, _definition(keys))
    marks = jobs.set_stale_marks(project, "trace_generation", "mov-one", "gen-new")
    assert [(m.node, m.instance, m.edge) for m in marks] == [
        ("analysis_set_version", first.instance, 9)
    ]
    assert [s.stage for s in rd.read_project_readiness(project.path).stale] == ["analysis_sets"]
    sets.save_analysis_set(project, _definition(keys[1:]), ME, set_id=first.set_id)
    sets.freeze_analysis_set(project, first.set_id, ME)
    assert rd.read_project_readiness(project.path).stale == ()


# --- a version as the selection of the population functions -------------------------------------


def test_the_population_functions_take_a_version(owner, tmp_path) -> None:
    project, keys = owner
    other, theirs = _store(tmp_path / "day2", "two")
    outside, _ = _store(tmp_path / "day3", "three")
    ref = sets.link_project(project, other.path)
    version = _frozen(
        project, _definition(keys, members={OWNER: tuple(keys[:3]), ref: tuple(theirs[:2])})
    )
    assert isinstance(version, MoleculeSelection)
    for where, chosen in ((project, keys[:3]), (other, theirs[:2])):
        by_version = histogram(where, molecule_keys=version)
        by_keys = histogram(where, molecule_keys=chosen)
        assert by_version.n_molecules == len(chosen)
        np.testing.assert_array_equal(by_version.counts, by_keys.counts)
    assert version.molecule_keys_in(outside) == ()
    dwells = population_dwell_times(project, MODEL, molecule_keys=version)
    assert dwells[1].n_molecules == 3


def test_a_version_is_refused_as_a_selection_once_the_data_changed(owner) -> None:
    project, keys = owner
    version = _frozen(project, _definition(keys))
    _edit(project.path, "molecules", analysis_window=[(2, 6)])
    with pytest.raises(sets.AnalysisSetOutdated, match="the window of 1 molecule"):
        histogram(project, molecule_keys=version)
    assert sets.freeze_analysis_set(project, version.set_id, ME).molecule_keys_in(project)


def test_the_series_never_pool_projects_the_user_did_not_group(owner, tmp_path) -> None:
    project, keys = owner
    other, theirs = _store(tmp_path / "day2", "two")
    ref = sets.link_project(project, other.path)
    apart = _definition(keys, members={OWNER: tuple(keys), ref: tuple(theirs)})
    version = _frozen(project, apart)
    assert [len(s.molecules) for s in version.series()] == [4, 4]

    condition = version.molecules[0].condition_id
    grouped = replace(apart, name="G", groups={"WT": ((OWNER, condition), (ref, condition))})
    (series,) = _frozen(project, grouped).series()
    assert (series.label, len(series.molecules)) == ("WT", 8)
    assert series.molecule_keys_in(other) == tuple(theirs)

    per_movie = replace(grouped, name="M", scope=sets.SetScope.PER_MOVIE)
    labels = [s.label for s in _frozen(project, per_movie).series()]
    assert labels == [f"WT / {OWNER} / mov-one", f"WT / {ref} / mov-two"]


def test_a_series_that_shares_a_key_with_another_one_is_refused(owner) -> None:
    project, keys = owner
    _shared_key(project, keys)
    members = keys[:3]
    version = _frozen(project, _definition(members, scope=sets.SetScope.PER_MOVIE))
    assert [len(s.molecules) for s in version.series()] == [3, 1]
    assert histogram(project, molecule_keys=version).n_molecules == 4
    for series in version.series():
        with pytest.raises(ValueError, match="the same key"):
            histogram(project, molecule_keys=series)


def _as_before_2632(monkeypatch) -> None:
    """Freeze as Tether did before #2632, which allowed two series with one label."""
    monkeypatch.setattr(sets, "_label_problems", lambda series: [])


def test_a_freeze_refuses_two_series_with_one_label(owner, tmp_path) -> None:
    project, keys = owner
    _edit(project.path, "molecules", condition_id=["a", "a", "b", "b"])
    grouped = _definition(keys, groups={"a": ((OWNER, "b"),)})
    said = (
        "two series would have the same label ('a'), and a figure takes a series by its label: "
        "take the conditions out of the condition group 'a', and put them in a group with "
        "another name"
    )
    assert sets.check_analysis_set(project.path, grouped).problems == (said,)
    with pytest.raises(sets.AnalysisSetRefused, match=re.escape(said)):
        _frozen(project, grouped)
    per_movie = replace(grouped, name="M", scope=sets.SetScope.PER_MOVIE)
    (problem,) = sets.check_analysis_set(project.path, per_movie).problems
    assert "('a / mov-one')" in problem and "condition group 'a'" in problem

    # The repair of the message. A group can also have the name of a condition that it holds.
    for name, labels in (("c", ["a", "c"]), ("b", ["a", "b"])):
        repaired = replace(grouped, name=name, groups={name: ((OWNER, "b"),)})
        assert [s.label for s in _frozen(project, repaired).series()] == labels

    # With two projects, the label of a condition has the reference of its project.
    other, theirs = _store(tmp_path / "day2", "two")
    ref = sets.link_project(project, other.path)
    two = replace(grouped, name="two", members={OWNER: tuple(keys), ref: tuple(theirs)})
    assert sets.check_analysis_set(project.path, two).problems == ()
    clash = replace(two, groups={f"a / {OWNER}": ((OWNER, "b"),)})
    (problem,) = sets.check_analysis_set(project.path, clash).problems
    assert f"('a / {OWNER}')" in problem


def test_two_conditions_with_one_label_in_a_per_movie_set_are_refused(owner) -> None:
    project, keys = owner
    _edit(project.path, "movies", movie_id=["m / n"])
    _edit(project.path, "molecules", movie_id=["m / n"] * 2 + ["n"] * 2)
    _edit(project.path, "molecules", condition_id=["a", "a", "a / m", "a / m"])
    made = _definition(keys, scope=sets.SetScope.PER_MOVIE, kinetic=False)
    (problem,) = sets.check_analysis_set(project.path, made).problems
    assert "('a / m / n')" in problem
    assert problem.endswith("put the conditions of one of them in a group with another name")


def test_a_version_with_two_equal_labels_stays_readable(owner, monkeypatch) -> None:
    project, keys = owner
    _edit(project.path, "molecules", condition_id=["a", "a", "b", "b"])
    with monkeypatch.context() as before:
        _as_before_2632(before)
        version = _frozen(project, _definition(keys, groups={"a": ((OWNER, "b"),)}))
    stored = project.path.read_bytes()
    with pytest.raises(sets.AnalysisSetRefused, match="the same label"):
        sets.freeze_analysis_set(project, version.set_id, ME)
    assert project.path.read_bytes() == stored
    (read,) = sets.read_analysis_set_versions(project.path, version.set_id)
    assert (read.sha256, read.document) == (version.sha256, version.document)
    assert [(s.label, s.molecule_keys_in(project)) for s in read.series()] == [
        ("a", tuple(keys[:2])),
        ("a", tuple(keys[2:])),
    ]
    assert histogram(project, molecule_keys=read).n_molecules == 4


# --- one series of several projects (ADR-0183) -------------------------------------------


def _grouped(project: Project, parts: dict[str, list[str]], name: str = "WT"):
    """Freeze ``parts`` with the condition of each project in one group, and return its series."""
    path = project.path
    links = {OWNER: path} | {r: link.path for r, link in sets.read_project_links(path).items()}
    with h5py.File(path, "r") as f:
        condition = f["molecules"][TABLE]["condition_id"][0].decode()
    assert parts.keys() <= links.keys()
    members = {ref: tuple(keys) for ref, keys in parts.items()}
    groups = {"WT": tuple((ref, condition) for ref in parts)}
    version = _frozen(
        project, sets.AnalysisSetDefinition(name, AnalysisMode.APPARENT, members, groups=groups)
    )
    (series,) = version.series()
    return series


@pytest.fixture(scope="module")
def halves(tmp_path_factory):
    """Eight molecules in one project, and the same ones divided between two projects.

    Each of the two projects has all eight in its file and four in the set, so a read that
    takes too many of them is seen. Each of the three has an active fit over the set.
    """
    from test_scan import _Sidecar, service  # noqa: PLC0415 - it imports this module
    from tether.idealize.supervisor import ProbeResult  # noqa: PLC0415
    from tether.services import scan_compare  # noqa: PLC0415

    folder = tmp_path_factory.mktemp("halves")
    states = np.repeat(np.random.default_rng(7).integers(0, 3, (8, 15)), 2, axis=1)
    whole, keys = build_store_with_model(folder, states, MEANS, name="whole.tether")
    first, second = (Project(folder / f"{name}.tether") for name in ("first", "second"))
    for copy in (first, second):
        shutil.copy(whole.path, copy.path)
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(service, "_runner", _Sidecar())
        patch.setattr(service, "_probe", lambda _: ProbeResult(True, "a stand-in"))
        out = []
        for project in (whole, first):
            project.acquire_lock()
            parts = {OWNER: keys}
            if project is first:
                parts = {OWNER: keys[:4], sets.link_project(first, second.path): keys[4:]}
            series = _grouped(project, parts)
            project.release_lock()
            service.run(
                service.ScanRequest(
                    project=str(project.path), analysis_set="WT", nstates=(3,), seed=5
                )
            )
            picked = scan_compare.SelectFitRequest(
                project=str(project.path),
                analysis_set="WT",
                report=str(folder / f"{project.path.stem}.json"),
                candidate="all_vbconhmm_K3",
                by="A. Curator",
            )
            scan_compare.select(picked)
            out.append((project, series))
    return out


ACTIVE = "scan_candidates/all_vbconhmm_K3"


@pytest.mark.parametrize("name", ENTRY_POINTS)
def test_a_group_of_two_projects_gives_the_result_of_one_project(halves, name) -> None:
    def call(project, series):
        source = series.source(project)
        function = getattr(analysis, name)
        if name == "population_intervals":
            result = analysis.population_state_number(source, ACTIVE, molecule_keys=series)
            movies = list(series.version.movies_in(source).values())
            (sha256,) = {m.technical_replicate for m in movies}  # one movie file, twice
            replicates = ReplicateAssignment.from_movies(movies)
            return [
                replace(i, replicates=())
                for i in function(
                    source, result, model_name=ACTIVE, molecule_keys=series, assignment=replicates
                )
            ]
        if name not in READS_IDEALIZATION:
            return _call(name, source, molecule_keys=series)
        states = (0, 1) if name == "population_transition_prob_histogram" else ()
        return function(source, ACTIVE, *states, molecule_keys=series)

    (whole, one), (first, two) = halves
    assert one.source(whole) is whole
    assert isinstance(two.source(first), sets.PooledProjects)
    want, got = call(whole, one), call(first, two)
    assert _same(want, got)


def test_a_filter_that_is_read_one_time_narrows_each_project(owner, tmp_path) -> None:
    project, keys = owner
    other, theirs = _store(tmp_path / "day2", "two")
    for path in (project.path, other.path):
        _edit(path, "molecules", category=["docked", "", "", ""], tags=["day", "", "", ""])
    series = _grouped(project, {OWNER: keys, sets.link_project(project, other.path): theirs})
    source = series.source(project)
    for name, value in (("categories", "docked"), ("tags", "day")):
        drawn = analysis.per_condition_apparent_e_histograms(
            source, molecule_keys=series, **{name: iter([value])}
        )
        assert drawn.total_molecules == 2
        with pytest.raises(TypeError, match="not a bare str"):
            analysis.per_condition_apparent_e_histograms(
                source, molecule_keys=series, **{name: value}
            )


def test_a_pooled_read_names_each_molecule_by_its_project(halves) -> None:
    (whole, one), (first, two) = halves
    cohorts = []
    for project, series in ((whole, one), (first, two)):
        with record_reads() as cohort:
            histogram(series.source(project), molecule_keys=series)
        cohorts.append(cohort)
    (ref,) = {m.project for m in two.molecules} - {OWNER}
    ids = [r.molecule_id for r in cohorts[0].rows]
    assert [r.molecule_id for r in cohorts[1].rows] == ids[:4] + [f"{ref}/{i}" for i in ids[4:]]
    assert set(cohorts[1].movie_ids.values()) == {"mov-1", f"{ref}/mov-1"}
    with record_reads() as alone:
        histogram(whole, molecule_keys=[m.molecule_key for m in one.molecules])
    assert alone.fingerprint == cohorts[0].fingerprint


def test_a_model_that_lacks_a_project_is_refused_with_both_names(halves) -> None:
    (_, (first, series)) = halves
    source = series.source(first)
    for stale in (False, True):
        with pytest.raises(ValueError, match="'vbconhmm' of first.tether has no .* second.tether"):
            population_dwell_times(source, "vbconhmm", molecule_keys=series, include_stale=stale)
    # The references in a model are those of the project that owns the set.
    (ref,) = {m.project for m in series.molecules} - {OWNER}
    second = Project.open(sets.read_project_links(first.path)[ref].path)
    with pytest.raises(ValueError, match="of second.tether has no molecule of first.tether"):
        population_dwell_times(series.source(second), "vbconhmm", molecule_keys=series)


def test_several_projects_are_read_only_as_one_series_and_never_written(halves) -> None:
    (_, (first, series)) = halves
    source = series.source(first)
    for keys in (None, [m.molecule_key for m in series.molecules]):
        with pytest.raises(TypeError, match="does not say which project"):
            histogram(source, molecule_keys=keys)
    with pytest.raises(TypeError, match="one project at a time"):
        series.molecule_keys_in(source)
    for write in (
        source.acquire_lock,
        source.steal_lock,
        source.refresh_lock,
        source.release_lock,
        lambda: source.write_lock(steal=True),
        lambda: source.reject(series.molecules[0].molecule_key),
        lambda: sets.save_analysis_set(source, replace(series.version.definition, name="N"), ME),
    ):
        with pytest.raises(TypeError, match="cannot be locked or written"):
            write()
    assert source.lock_owner() is None


def test_projects_that_the_set_does_not_group_are_never_read_as_one(owner, tmp_path) -> None:
    project, keys = owner
    other, theirs = _store(tmp_path / "day2", "two")
    ref = sets.link_project(project, other.path)
    version = _frozen(project, _definition(keys, members={OWNER: tuple(keys), ref: tuple(theirs)}))
    with pytest.raises(ValueError, match=r"2 projects \(one.tether, two.tether\) that are not in"):
        version.source(project)
    mine, other_series = version.series()
    assert mine.source(project) is project
    source = other_series.source(project)  # no molecule is in the project of the figure
    assert histogram(source, molecule_keys=other_series).n_molecules == 4
    group = _grouped(project, {OWNER: keys, ref: theirs}, "G")
    assert histogram(group.version.source(project), molecule_keys=group.version).n_molecules == 8


def test_opened_projects_are_read_only_for_the_molecules_they_were_opened_for(
    owner, tmp_path
) -> None:
    project, keys = owner
    other, theirs = _store(tmp_path / "day2", "two")
    ref = sets.link_project(project, other.path)
    apart = _frozen(project, _definition(keys, members={OWNER: tuple(keys), ref: tuple(theirs)}))
    (linked,) = (s for s in apart.series() if s.molecules[0].project == ref)
    group = _grouped(project, {OWNER: keys, ref: theirs}, "G")
    source = group.source(project)
    assert histogram(source, molecule_keys=group.version).n_molecules == 8
    for wrong in (apart, linked):
        with pytest.raises(ValueError, match="opened for other molecules"):
            histogram(source, molecule_keys=wrong)
    with pytest.raises(ValueError, match="opened for other molecules"):
        histogram(linked.source(project), molecule_keys=apart)


def test_projects_that_were_linked_again_are_opened_again(owner, tmp_path) -> None:
    project, keys = owner
    other, theirs = _store(tmp_path / "day2", "two")
    third, _ = _store(tmp_path / "day3", "three")
    ref = sets.link_project(project, other.path)
    series = _grouped(project, {OWNER: keys, ref: theirs})
    source = series.source(project)
    moved = tmp_path / "moved.tether"
    shutil.move(other.path, moved)
    shutil.copy(third.path, other.path)  # another project now has the path
    with pytest.raises(ValueError, match="two.tether is not the project that was linked"):
        histogram(source, molecule_keys=series)
    sets.relink_project(project, ref, moved)
    with pytest.raises(ValueError, match="linked again after these projects were opened"):
        histogram(source, molecule_keys=series)
    assert histogram(series.source(project), molecule_keys=series).n_molecules == 8


def test_two_references_that_become_one_file_are_not_read_two_times(owner, tmp_path) -> None:
    project, keys = owner
    other, theirs = _store(tmp_path / "day2", "two")
    copy = tmp_path / "copy.tether"
    shutil.copy(other.path, copy)
    first, second = (sets.link_project(project, p) for p in (other.path, copy))
    series = _grouped(project, {OWNER: keys, first: theirs[:1], second: theirs[1:]})
    source = series.source(project)
    assert histogram(source, molecule_keys=series).n_molecules == 8
    copy.unlink()
    os.link(other.path, copy)
    for read in (
        lambda: histogram(source, molecule_keys=series),
        lambda: series.source(project),
    ):
        with pytest.raises(ValueError, match="one project file two times"):
            read()


def test_a_fit_of_a_set_with_no_molecule_of_its_owner_is_read(owner, tmp_path, monkeypatch) -> None:
    from test_scan import _Sidecar, service  # noqa: PLC0415 - it imports this module
    from tether.idealize.supervisor import ProbeResult  # noqa: PLC0415
    from tether.services import scan_compare  # noqa: PLC0415

    monkeypatch.setattr(service, "_runner", _Sidecar())
    monkeypatch.setattr(service, "_probe", lambda _: ProbeResult(True, "a stand-in"))
    project, _ = owner
    parts = {}
    for day in ("two", "three"):
        linked, theirs = _store(tmp_path / day, day)
        parts[sets.link_project(project, linked.path)] = theirs
    series = _grouped(project, parts)
    path = str(project.path)
    project.release_lock()
    service.run(service.ScanRequest(project=path, analysis_set="WT", nstates=(2,), seed=5))
    report = str(tmp_path / "report.json")
    candidate = "all_vbconhmm_K2"
    scan_compare.select(
        scan_compare.SelectFitRequest(
            project=path, analysis_set="WT", report=report, candidate=candidate, by="A. Curator"
        )
    )
    source = series.source(project)
    fit = f"scan_candidates/{candidate}"
    result = analysis.population_state_number(source, fit, molecule_keys=series)
    assert result.n_molecules == 8


def test_a_molecule_key_in_two_projects_stops_the_read_with_their_names(owner, tmp_path) -> None:
    project, keys = owner
    other, theirs = _store(tmp_path / "day2", "two")
    third, others = _store(tmp_path / "day3", "three")
    _edit(other.path, "molecules", molecule_key=[*keys[:2], *theirs[2:]])
    first, second = (sets.link_project(project, p.path) for p in (other, third))
    parts = {OWNER: keys, first: [*keys[:2], *theirs[2:]], second: others}
    series = _grouped(project, parts)
    with pytest.raises(ValueError, match="2 molecule key") as refused:
        series.source(project)
    assert "(one.tether, two.tether)" in str(refused.value)
    assert ", ".join(sorted(keys[:2])) + ". " in str(refused.value)
    # Each of the two is in one project of the set now, so nothing is counted two times.
    series = _grouped(project, parts | {first: theirs[2:]}, "G")
    assert histogram(series.source(project), molecule_keys=series).n_molecules == 10


def test_one_molecule_id_in_two_projects_is_two_molecules(owner, tmp_path) -> None:
    project, keys = owner
    copy = tmp_path / "copy.tether"
    shutil.copy(project.path, copy)
    theirs = [f"copy-{k}" for k in keys]
    _edit(copy, "molecules", molecule_key=theirs)
    series = _grouped(project, {OWNER: keys, sets.link_project(project, copy): theirs})
    assert len({m.molecule_id for m in series.molecules}) == 4
    with record_reads() as cohort:
        histogram(series.source(project), molecule_keys=series)
    assert len(cohort.molecule_ids) == len(cohort.movie_ids) == 8


def test_a_group_is_refused_when_one_of_its_projects_cannot_be_read(owner, tmp_path) -> None:
    project, keys = owner
    other, theirs = _store(tmp_path / "day2", "two")
    ref = sets.link_project(project, other.path)
    series = _grouped(project, {OWNER: keys, ref: theirs})
    source = series.source(project)
    _edit(other.path, "molecules", analysis_window=[(2, 6)])
    with pytest.raises(sets.AnalysisSetOutdated, match="two.tether: the window of 1 molecule"):
        histogram(source, molecule_keys=series)
    _edit(other.path, "movies", sha256=["b" * 64])
    with pytest.raises(ValueError, match="two.tether is not the project that was linked"):
        series.source(project)
    other.path.unlink()
    with pytest.raises(ValueError, match="two.tether is not at its stored path; link the project"):
        series.source(project)


# --- links --------------------------------------------------------------------------------------


def test_a_moved_project_is_linked_again_by_its_checksum(owner, tmp_path) -> None:
    project, keys = owner
    other, theirs = _store(tmp_path / "day2", "two")
    ref = sets.link_project(project, other.path)
    assert sets.link_project(project, other.path) == ref
    assert sets.link_project(project, project.path) == OWNER
    version = _frozen(project, _definition(keys, members={ref: tuple(theirs)}))
    accept(other.path, theirs[0])  # a label is not the identity of the project

    moved = tmp_path / "archive" / "renamed.tether"
    moved.parent.mkdir()
    shutil.move(other.path, moved)
    assert version.changes() == ("two.tether is not at its stored path; link the project again",)
    with pytest.raises(sets.ProjectMismatch, match="link the project again"):
        version.molecule_keys_in(Project.open(moved))
    stranger, _ = _store(tmp_path / "day3", "three")
    with pytest.raises(sets.ProjectMismatch, match="another checksum"):
        sets.relink_project(project, ref, stranger.path)

    (tmp_path / "notes.tether").write_text("text")
    with pytest.raises(ValueError, match="cannot be read as a Tether project"):
        sets.link_project(project, tmp_path / "notes.tether")
    with pytest.raises(ValueError, match="is not at its stored path"):
        sets.link_project(project, tmp_path / "nowhere.tether")

    link = sets.relink_project(project, ref, moved)
    assert os.path.samefile(link.path, moved)
    assert version.changes() == ()
    assert version.molecule_keys_in(Project.open(moved)) == tuple(theirs)
    assert sets.read_analysis_set_version(project.path, version.set_id, 1) == version

    shutil.copy(stranger.path, moved)  # another project now has the path
    (problem,) = version.changes()
    assert "is not the project that was linked" in problem


def test_two_references_never_name_one_file(owner, tmp_path) -> None:
    project, keys = owner
    other, theirs = _store(tmp_path / "day2", "two")
    copy = tmp_path / "copy.tether"
    shutil.copy(other.path, copy)
    first, second = (sets.link_project(project, p) for p in (other.path, copy))
    assert first != second
    members = {first: (theirs[0],), second: tuple(theirs[1:])}
    version = _frozen(project, _definition(keys, members=members))
    with pytest.raises(ValueError, match="already linked"):
        sets.relink_project(project, second, other.path)
    with pytest.raises(ValueError, match="is this project"):
        sets.relink_project(project, second, project.path)

    # A link on the disk can still make the two paths one file: no molecule is lost.
    copy.unlink()
    os.link(other.path, copy)
    assert sorted(version.molecule_keys_in(other)) == sorted(theirs)


def test_a_project_at_the_old_path_of_another_one_is_read_as_itself(owner, tmp_path) -> None:
    project, keys = owner
    other, theirs = _store(tmp_path / "day2", "two")
    third, others = _store(tmp_path / "day3", "three")
    moved, stays = (sets.link_project(project, p.path) for p in (other, third))
    members = {moved: tuple(theirs), stays: tuple(others)}
    version = _frozen(project, _definition(keys, members=members))
    shutil.move(other.path, tmp_path / "two.tether")
    shutil.move(third.path, other.path)
    sets.relink_project(project, stays, other.path)
    assert version.molecule_keys_in(Project.open(other.path)) == tuple(others)


def test_a_version_counts_the_molecules_of_the_other_projects(owner, tmp_path, monkeypatch) -> None:
    from tether.project import condition_model

    project, keys = owner
    other, theirs = _store(tmp_path / "day2", "two")
    third, others = _store(tmp_path / "day3", "three")
    first, second = (sets.link_project(project, p.path) for p in (other, third))
    members = {OWNER: tuple(keys), first: tuple(theirs[:2]), second: tuple(others[:1])}
    version = _frozen(project, _definition(keys, members=members))
    counts = [version.n_elsewhere(p, version.molecules) for p in (project, other, third)]
    assert counts == [3, 5, 6]
    (mine,) = [s for s in version.series() if s.molecules[0].project == OWNER]
    assert version.n_elsewhere(project, mine.molecules) == 0
    assert version.n_elsewhere(other, mine.molecules) == 4

    # A project at the old path of another one is counted as itself.
    shutil.move(other.path, tmp_path / "two.tether")
    shutil.move(third.path, other.path)
    sets.relink_project(project, second, other.path)
    assert version.n_elsewhere(Project.open(other.path), version.molecules) == 6

    def offline(path: Path) -> None:
        raise condition_model.SourceProjectUnavailableError(path, "offline")

    monkeypatch.setattr(condition_model, "_check_available", offline)
    monkeypatch.setattr(sets, "_identity_rows", lambda *_: pytest.fail("the file was opened"))
    assert version.n_elsewhere(other, version.molecules) == 4


def test_a_linked_project_that_is_missing_or_offline_is_not_linked_again(
    owner, tmp_path, monkeypatch
) -> None:
    from tether.project import condition_model

    project, keys = owner
    other, theirs = _store(tmp_path / "day2", "two")
    elsewhere, _ = _store(tmp_path / "day3", "three")
    ref = sets.link_project(project, other.path)
    version = _frozen(project, _definition(keys, members={ref: tuple(theirs)}))

    def offline(path: Path) -> None:
        raise condition_model.SourceProjectUnavailableError(path, "offline")

    with monkeypatch.context() as patch:
        patch.setattr(condition_model, "_check_available", offline)
        patch.setattr(sets, "_identity_rows", lambda *_: pytest.fail("the file was opened"))
        with pytest.raises(ValueError, match="is offline"):
            sets.link_project(project, other.path)
        with pytest.raises(sets.AnalysisSetOutdated, match="two.tether is offline"):
            version.molecule_keys_in(other)
        # Nobody can say whether it is the linked project at another path.
        with pytest.raises(ValueError, match="three.tether is offline"):
            version.molecule_keys_in(elsewhere)
    other.path.unlink()
    with pytest.raises(sets.AnalysisSetOutdated, match="is not at its stored path"):
        version.molecule_keys_in(other)
    with pytest.raises(ValueError, match="is not at its stored path"):
        sets.link_project(project, other.path)


def test_two_threads_that_link_one_project_get_one_reference(owner, tmp_path, monkeypatch) -> None:
    project, _ = owner
    other, _ = _store(tmp_path / "day2", "two")
    both = threading.Barrier(2)
    read = sets.read_project_links

    def slow(path):
        links = read(path)
        with contextlib.suppress(threading.BrokenBarrierError):
            both.wait(timeout=0.3)  # the other thread reads too, unless a lock stops it
        return links

    monkeypatch.setattr(sets, "read_project_links", slow)
    with ThreadPoolExecutor(2) as pool:
        refs = list(pool.map(lambda _: sets.link_project(project, other.path), range(2)))
    assert len(set(refs)) == 1 == len(read(project.path))


def test_a_copy_for_sharing_keeps_no_folder_of_a_linked_project(owner, tmp_path) -> None:
    project, keys = owner
    other, theirs = _store(tmp_path / "private name", "two")
    ref = sets.link_project(project, other.path)
    _frozen(project, _definition(keys, members={OWNER: tuple(keys), ref: tuple(theirs)}))
    out = tmp_path / "share.tether"
    export_subset_tether(project, out, molecule_keys=keys, curator_alias="curator")
    data = out.read_bytes()
    assert b"private name" not in data
    assert ME.name.encode() not in data


def test_the_stored_documents_are_json_with_their_checksum(owner) -> None:
    project, keys = owner
    version = _frozen(project, _definition(keys))
    with h5py.File(project.path, "r") as f:
        row = f["settings"]["analysis_set_versions"][0]
    assert hashlib.sha256(row["document"]).hexdigest() == version.sha256
    assert set(json.loads(row["document"])) == {"definition", "projects", "movies", "molecules"}


def test_the_module_imports_no_qt() -> None:
    names = {
        name.split(".")[0]
        for node in ast.walk(ast.parse(SOURCE.read_text(encoding="utf-8")))
        if isinstance(node, ast.Import | ast.ImportFrom)
        for name in (
            [node.module or ""]
            if isinstance(node, ast.ImportFrom)
            else [a.name for a in node.names]
        )
    }
    assert not names & set(_QT)
