# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""``tether set``: make, change, freeze and show an analysis set from the command line (#944).

Locks the acceptance criteria of #944 for the sets: a freeze gives the version that each other
caller gets, and a CSV file assigns the movies to biological replicates.
"""

from __future__ import annotations

import dataclasses
import json
import threading
from pathlib import Path

import pytest

pytest.importorskip("h5py")

from test_analysis_sets import OWNER, _edit, _store  # noqa: E402, PLC2701
from test_scan import _bytes, _two_conditions  # noqa: E402, PLC2701
from tether.cli import main  # noqa: E402
from tether.imaging.extract import read_molecules  # noqa: E402
from tether.project import Project, jobs, lock  # noqa: E402
from tether.project import analysis_sets as sets  # noqa: E402
from tether.project.correction_states import Actor, AnalysisMode  # noqa: E402
from tether.project.labels import reject  # noqa: E402
from tether.project.readiness import read_project_readiness  # noqa: E402
from tether.services import analysis_sets as service  # noqa: E402
from tether.services import recipe  # noqa: E402
from tether.services.base import RequestRefused  # noqa: E402

ME = ("--by", "A. Curator")


@pytest.fixture
def one(tmp_path: Path) -> tuple[Path, list[str]]:
    """A project of one movie with the empty analysis set ``WT``."""
    project, keys = _store(tmp_path / "day1", "one")
    assert main(["set", "create", str(project.path), "WT", "--mode", "apparent", *ME]) == 0
    return project.path, keys


@pytest.fixture
def two(one, tmp_path) -> tuple[Path, Path, str]:
    """The project of ``one`` with every molecule, and those of a second project."""
    path, _ = one
    other = _store(tmp_path / "day2", "two")[0].path
    assert main(["set", "add", str(path), "WT", "--all", *ME]) == 0
    assert main(["set", "add", str(path), "WT", "--from", str(other), "--all", *ME]) == 0
    (ref,) = sets.read_project_links(path)
    return path, other, ref


def _set(path: Path) -> sets.AnalysisSet:
    (found,) = sets.read_analysis_sets(path).values()
    return found


def _refused(capsys, *argv: str) -> str:
    """Run a command that must be refused, and return its message."""
    capsys.readouterr()
    before = _bytes(Path(argv[2]))
    assert main(list(argv)) == 2
    assert _bytes(Path(argv[2])) == before
    out, err = capsys.readouterr()
    assert out == ""
    assert err.startswith(f"tether set {argv[1]}: ")
    return err


def test_the_choices_are_the_stored_values() -> None:
    assert tuple(service.MODES) == tuple(AnalysisMode)
    assert [f.replace("-", "_") for f in service.FILTERS] == list(sets.MoleculeFilter)
    assert [s.replace("-", "_") for s in service.SCOPES] == list(sets.SetScope)


def test_create_stores_the_settings_and_the_person(tmp_path, capsys) -> None:
    path = _store(tmp_path, "one")[0].path
    options = ["--filter", "accepted", "--scope", "per-movie", "--not-kinetic", "--json"]
    assert main(["set", "create", str(path), "A", "--mode", "corrected", *options, *ME]) == 0
    saved = _set(path)
    assert saved.definition == sets.AnalysisSetDefinition(
        "A",
        AnalysisMode.CORRECTED,
        molecule_filter=sets.MoleculeFilter.ACCEPTED,
        scope=sets.SetScope.PER_MOVIE,
        kinetic=False,
    )
    assert saved.saved_by == Actor.person("A. Curator")
    document = json.loads(capsys.readouterr().out)
    assert document["changed"] is True
    assert document["analysis_set"]["set_id"] == saved.set_id
    assert document["analysis_set"]["definition"]["scope"] == "per_movie"
    assert "with the name 'A'" in _refused(
        capsys, "set", "create", str(path), "A", "--mode", "apparent"
    )


def test_members_come_and_go_by_condition_movie_and_key(tmp_path, capsys) -> None:
    path = _two_conditions(tmp_path, shared=False)  # the last molecule has its own condition
    assert main(["set", "create", str(path), "S", "--mode", "apparent"]) == 0
    capsys.readouterr()
    assert main(["set", "add", str(path), "S", "--all"]) == 0
    assert "added 4 member(s)" in capsys.readouterr().out
    definition = _set(path).definition
    everything = definition.members[OWNER]
    table = read_molecules(path)
    keys, conditions, movies = (
        [v.decode() for v in table[c]] for c in ("molecule_key", "condition_id", "movie_id")
    )
    minor = min(conditions, key=conditions.count)
    alone = [k for k, c in zip(keys, conditions, strict=True) if c == minor]

    assert main(["set", "remove", str(path), "S", "--condition", minor]) == 0
    assert set(_set(path).definition.members[OWNER]) == set(everything) - set(alone)
    assert main(["set", "add", str(path), "S", "--molecule", alone[0]]) == 0
    assert _set(path).definition.members[OWNER] == everything

    of_movie = {k for k, m in zip(keys, movies, strict=True) if m == movies[0]}
    assert main(["set", "remove", str(path), "S", "--movie", movies[0]]) == 0
    assert set(_set(path).definition.members.get(OWNER, ())) == set(everything) - of_movie


def test_a_molecule_with_the_key_of_a_named_one_is_reported(tmp_path, capsys) -> None:
    path = _two_conditions(tmp_path)  # the last molecule has the key of the first one
    condition = read_molecules(path)["condition_id"][3].decode()
    assert main(["set", "create", str(path), "S", "--mode", "apparent"]) == 0
    assert main(["set", "add", str(path), "S", "--condition", condition]) == 0
    assert "note: 1 other molecule(s) have the key of a named one" in capsys.readouterr().out


def test_an_add_that_changes_nothing_writes_nothing(one, capsys) -> None:
    path, _ = one
    assert main(["set", "add", str(path), "WT", "--all"]) == 0
    before = _bytes(path)
    capsys.readouterr()
    assert main(["set", "add", str(path), "WT", "--all"]) == 0
    assert "nothing changed" in capsys.readouterr().out
    assert _bytes(path) == before


def test_an_add_of_a_movie_with_no_molecule_leaves_no_link(one, tmp_path, capsys) -> None:
    path, _ = one
    other = _store(tmp_path / "day2", "two")[0].path
    _edit(other, "molecules", movie_id=["mov-other"] * 4)
    before = _bytes(path)
    capsys.readouterr()
    argv = ["set", "add", str(path), "WT", "--from", str(other), "--movie", "mov-two"]
    assert main(argv) == 0
    assert "nothing changed" in capsys.readouterr().out
    assert _bytes(path) == before


def test_a_choice_that_is_not_there_is_refused_and_leaves_no_link(one, tmp_path, capsys) -> None:
    path, keys = one
    other = _store(tmp_path / "day2", "two")[0].path
    add = ("set", "add", str(path), "WT")
    assert "name the molecules" in _refused(capsys, *add)
    assert "not both" in _refused(capsys, *add, "--all", "--molecule", keys[0])
    there = (*add, "--from", str(other))
    assert "two.tether has no molecule x" in _refused(capsys, *there, "--molecule", "x")
    assert "has no condition 'x' (it has: " in _refused(capsys, *there, "--condition", "x")
    assert "has no movie 'x' (it has: " in _refused(capsys, *there, "--movie", "x")
    assert "is not at its stored path" in _refused(
        capsys, *add, "--all", "--from", str(tmp_path / "gone.tether")
    )
    assert "no analysis set 'no'" in _refused(capsys, "set", "add", str(path), "no", "--all")
    remove = ("set", "remove", str(path), "WT", "--molecule", "no")
    assert "has nothing of the project one.tether" in _refused(capsys, *remove)
    assert main([*add, "--molecule", keys[0]]) == 0
    assert "the set has no molecule no" in _refused(capsys, *remove)
    assert sets.read_project_links(path) == {}


def test_a_project_that_is_gone_can_leave_the_set(two, capsys) -> None:
    path, other, ref = two
    condition = read_molecules(path)["condition_id"][0].decode()
    table = path.with_name("replicates.csv")
    table.write_text("project,movie,replicate\n,mov-one,prep 1\ntwo.tether,mov-two,prep 2\n")
    group = ["set", "group", str(path), "WT", "both", "--condition", condition]
    assert main(group) == 0
    assert main([*group, "--from", str(other)]) == 0
    assert main(["set", "replicates", str(path), "WT", str(table)]) == 0
    assert _set(path).definition.references == {OWNER, ref}

    other.unlink()
    assert main(["set", "remove", str(path), "WT", "--from", str(other), "--all"]) == 0
    after = _set(path).definition
    assert after.references == {OWNER}
    assert after.groups == {"both": ((OWNER, condition),)}
    assert after.biological_replicates == {OWNER: {"mov-one": "prep 1"}}


def test_the_project_at_a_path_now_is_the_one_that_leaves_the_set(two, tmp_path, capsys) -> None:
    path, other, ref = two
    other.rename(other.with_name("moved.tether"))
    _store(tmp_path / "day3", "three")[0].path.rename(other)
    argv = ["set", "add", str(path), "WT", "--from", str(other), "--all"]
    assert main(argv) == 0
    assert len(_set(path).definition.references) == 3  # two of them have one stored path
    argv[1] = "remove"
    assert main(argv) == 0
    assert _set(path).definition.references == {OWNER, ref}


def test_a_name_that_two_movies_have_is_refused_with_their_ids() -> None:
    with pytest.raises(RequestRefused, match="2 movies of p have the name 'a'; .*ids: m1, m3"):
        service._one_of(["a"], {"m1": "a", "m2": "b", "m3": "a"}, "movie", "p")


def test_a_group_takes_conditions_of_two_projects_and_gives_them_back(two, capsys) -> None:
    path, other, ref = two
    condition = read_molecules(path)["condition_id"][0].decode()
    base = ["set", "group", str(path), "WT"]
    choice = ["--condition", condition]
    assert main([*base, "both", *choice]) == 0
    assert main([*base, "both", *choice, "--from", str(other)]) == 0
    assert set(_set(path).definition.groups["both"]) == {(OWNER, condition), (ref, condition)}

    assert "is in 2 groups" in _refused(capsys, *base, "more", *choice)
    away = str(path.with_name("away.tether"))
    path.with_name("away.tether").write_bytes(path.read_bytes())
    err = _refused(capsys, *base, "both", *choice, "--from", away, "--remove")
    assert "has nothing of the project away.tether" in err
    capsys.readouterr()
    assert main([*base, "both", *choice, "--remove"]) == 0
    assert "the group 'both' has 1 condition(s)" in capsys.readouterr().out
    assert _set(path).definition.groups == {"both": ((ref, condition),)}
    assert main([*base, "both", *choice, "--remove"]) == 0
    assert "nothing changed" in capsys.readouterr().out
    assert main([*base, "both", *choice, "--from", str(other), "--remove"]) == 0
    assert _set(path).definition.groups == {}


def test_edit_changes_the_settings_that_it_names_and_no_other(two, capsys) -> None:
    path, _, ref = two
    before = _set(path).definition
    argv = ["set", "edit", str(path), "WT"]
    assert main([*argv, "--name", "35 pM", "--scope", "per-movie", "--not-kinetic", *ME]) == 0
    assert "changed the set" in capsys.readouterr().out
    after = _set(path)
    changes = {"name": "35 pM", "scope": sets.SetScope.PER_MOVIE, "kinetic": False}
    assert after.definition == dataclasses.replace(before, **changes)
    assert after.saved_by == Actor.person("A. Curator")
    argv[3] = "35 pM"
    assert main([*argv, "--kinetic", "--filter", "accepted", "--mode", "corrected"]) == 0
    now = _set(path).definition
    assert (now.kinetic, now.molecule_filter, now.mode) == (True, "accepted", "corrected")
    assert now.members == before.members and ref in now.references

    capsys.readouterr()
    assert main([*argv, "--kinetic"]) == 0
    assert "nothing changed" in capsys.readouterr().out
    assert "give a new name or a new setting" in _refused(capsys, *argv)
    assert main(["set", "create", str(path), "other", "--mode", "apparent"]) == 0
    assert "with the name 'other'" in _refused(capsys, *argv, "--name", "other")


def test_relink_gives_a_moved_project_its_new_path(two, tmp_path, capsys) -> None:
    path, other, ref = two
    assert main(["set", "freeze", str(path), "WT"]) == 0
    moved = other.rename(other.with_name("moved.tether"))
    argv = ["set", "relink", str(path), "WT", "--from", str(other)]
    wrong = _store(tmp_path / "day3", "three")[0].path
    assert "three.tether" in _refused(capsys, *argv, str(wrong))
    revision = _set(path).revision
    assert main([*argv, str(moved)]) == 0
    assert "linked moved.tether again" in capsys.readouterr().out
    assert sets.read_project_links(path)[ref].path == moved
    assert _set(path).revision == revision  # the members and the versions are the same
    own = ["set", "relink", str(path), "WT", "--from", str(path), str(moved)]
    assert "stores the set" in _refused(capsys, *own)


def test_relink_finds_a_project_that_only_a_frozen_version_has(two, capsys) -> None:
    path, other, ref = two
    assert main(["set", "freeze", str(path), "WT"]) == 0
    assert main(["set", "remove", str(path), "WT", "--from", str(other), "--all"]) == 0
    assert ref not in _set(path).definition.references
    moved = other.rename(other.with_name("moved.tether"))
    (version,) = sets.read_analysis_set_versions(path, _set(path).set_id)
    assert "not at its stored path" in "".join(version.changes())
    assert main(["set", "relink", str(path), "WT", "--from", str(other), str(moved)]) == 0
    assert version.changes() == ()


def test_show_counts_each_movie_and_each_condition_of_each_project(two, capsys) -> None:
    path, other, ref = two
    _edit(path, "molecules", condition_id=["c1", "c1", "c2", "c2"])
    table = read_molecules(path)
    keys = [k.decode() for k in table["molecule_key"]]
    assert main(["set", "remove", str(path), "WT", "--molecule", keys[0]]) == 0
    assert main(["set", "group", str(path), "WT", "both", "--condition", "c2"]) == 0
    reject(path, keys[1])

    (shown,) = service.run_show(service.SetShowRequest(project=str(path), analysis_set="WT")).sets
    here, there = shown.projects
    assert (here.ref, there.ref, there.path) == (OWNER, ref, other)
    assert (here.n_members, here.state, here.unavailable) == (3, "APPARENT_REVIEW", None)
    assert [(m.name, m.n_molecules, m.n_members, m.n_taken) for m in here.movies] == [
        ("mov-one", 4, 3, 2)
    ]
    assert [
        (c.condition_id, c.group, c.n_molecules, c.n_members, c.n_taken) for c in here.conditions
    ] == [
        ("c1", "", 2, 1, 0),
        ("c2", "both", 2, 2, 2),
    ]
    capsys.readouterr()
    assert main(["set", "show", str(path), "WT", "--json"]) == 0
    (document,) = json.loads(capsys.readouterr().out)["analysis_sets"]
    assert document["counts"][0]["movies"][0]["n_taken"] == 2

    other.rename(other.with_name("away.tether"))
    (shown,) = service.run_show(service.SetShowRequest(project=str(path), analysis_set="WT")).sets
    assert shown.projects[1].n_members == 4
    assert "not at its stored path" in shown.projects[1].unavailable
    (listed,) = service.run_show(service.SetShowRequest(project=str(path))).sets
    assert listed.projects == ()


def test_status_counts_the_sets_and_their_versions(two, capsys) -> None:
    path, _, _ = two
    stage = read_project_readiness(path).stage("analysis_sets")
    assert (stage.state, stage.detail) == ("in_progress", "1 set, no frozen version")
    require = ["status", str(path), "--require", "analysis_sets"]
    assert main(require) == 3
    assert main(["set", "freeze", str(path), "WT"]) == 0
    assert main(require) == 0
    stage = read_project_readiness(path).stage("analysis_sets")
    assert (stage.state, stage.detail, stage.action) == ("ready", "1 set, 1 frozen version", "")

    with (project := Project(path)).write_lock():  # a movie of the version has new traces
        jobs.set_stale_marks(project, "trace_generation", "mov-one", "new")
    readiness = read_project_readiness(path)
    stage = readiness.stage("analysis_sets")
    assert stage.state == "stale"
    assert "freeze the analysis set again" in stage.action
    assert readiness.next_step.stage != "analysis_sets"  # a project can be complete with no set


def test_status_sees_a_change_in_a_linked_project(two) -> None:
    path, other, _ = two

    def reasons() -> list[str]:
        readiness = read_project_readiness(path)
        found = [s.reason for s in readiness.stale if s.stage == "analysis_sets"]
        state = readiness.stage("analysis_sets").state
        assert state == ("stale" if found else "ready")
        return found

    assert main(["set", "freeze", str(path), "WT"]) == 0
    assert reasons() == []
    moved = other.rename(other.with_name("moved.tether"))
    (reason,) = reasons()
    assert "two.tether is not at its stored path" in reason
    assert main(["set", "relink", str(path), "WT", "--from", str(other), str(moved)]) == 0
    assert reasons() == []
    reject(moved, _set(path).definition.members[sets.read_project_links(path).popitem()[0]][0])
    assert reasons() == ["moved.tether: 1 molecule(s) left the set"]
    assert main(["set", "freeze", str(path), "WT"]) == 0  # an earlier version does not count
    assert reasons() == []


# --- the replicate table ------------------------------------------------------------------------


def _table(path: Path, text: str) -> str:
    table = path.with_name("replicates.csv")
    table.write_text(text, encoding="utf-8-sig")  # as a spreadsheet program writes it
    return str(table)


def test_a_table_assigns_the_movies_of_two_projects(two, capsys) -> None:
    path, _, ref = two
    base = ["set", "replicates", str(path), "WT"]
    text = "replicate,project,movie\nprep 1,,mov-one\nprep 1,../day2/two.tether,mov-two\n,,\n"
    assert main([*base, _table(path, text)]) == 0
    assert _set(path).definition.biological_replicates == {
        OWNER: {"mov-one": "prep 1"},
        ref: {"mov-two": "prep 1"},
    }
    assert main(["set", "freeze", str(path), "WT"]) == 0
    (version,) = sets.read_analysis_set_versions(path, _set(path).set_id)
    assert {m.biological_replicate for m in version.movies} == {"prep 1"}

    # The table is the whole assignment, and an empty label is no replicate.
    assert main([*base, _table(path, "project,movie,replicate\n,mov-one,\n")]) == 0
    assert _set(path).definition.biological_replicates == {}


@pytest.mark.parametrize(
    ("text", "message"),
    [
        ("", "must name the columns project, movie, replicate"),
        ("movie,replicate\nmov-one,1\n", "must name the columns project, movie, replicate"),
        ("project,movie,replicate\n,mov-one\n", "line 2 of replicates.csv does not have three"),
        ("project,movie,replicate\n,mov-one,1,2\n", "line 2 of replicates.csv does not have three"),
        (
            "project,movie,replicate\n,mov-x,1\n",
            "one.tether has no movie 'mov-x'",
        ),
        ("project,movie,replicate\n,,1\n", "line 2 of replicates.csv: one.tether has no movie ''"),
        ("project,movie,replicate\n,mov-one,1\n\n,mov-one,2\n", "another replicate than line 2"),
        ("project,movie,replicate\nx.tether,mov-one,1\n", "the set has no project 'x.tether'"),
    ],
)
def test_a_table_that_is_not_clear_is_refused(one, capsys, text, message) -> None:
    path, _ = one
    assert message in _refused(capsys, "set", "replicates", str(path), "WT", _table(path, text))


def test_a_table_that_cannot_be_read_is_refused(one, capsys) -> None:
    path, _ = one
    table = path.with_name("no.csv")
    base = ("set", "replicates", str(path), "WT", str(table))
    assert "cannot read the table no.csv" in _refused(capsys, *base)
    table.write_bytes(b"project,movie,replicate\n,mov-\xb5,1\n")  # not UTF-8
    assert "cannot read the table no.csv" in _refused(capsys, *base)


def test_one_movie_file_in_two_projects_has_one_replicate(two, capsys) -> None:
    path, other, _ = two
    for project in (path, other):
        _edit(project, "movies", sha256=["ab" * 32])
    base = ("set", "replicates", str(path), "WT")
    text = "project,movie,replicate\n,mov-one,1\ntwo.tether,mov-two,{}\n"
    err = _refused(capsys, *base, _table(path, text.format(2)))
    assert "line 3 of replicates.csv gives the movie 'mov-two' another replicate than line 2" in err
    # The link knows the movies of the other project by their checksum, so it is linked anew.
    assert main(["set", "remove", str(path), "WT", "--from", str(other), "--all"]) == 0
    assert main(["set", "add", str(path), "WT", "--from", str(other), "--all"]) == 0
    assert main([*base, _table(path, text.format(1))]) == 0


# --- the freeze ---------------------------------------------------------------------------------


def test_a_freeze_gives_the_version_of_each_other_caller(one, monkeypatch, capsys) -> None:
    path, _ = one
    assert main(["set", "add", str(path), "WT", "--all"]) == 0
    calls = []
    freeze = sets.freeze_analysis_set

    def spy(project, set_id, actor, **changes):
        calls.append((set_id, actor))
        return freeze(project, set_id, actor, **changes)

    monkeypatch.setattr(sets, "freeze_analysis_set", spy)
    capsys.readouterr()
    assert main(["set", "freeze", str(path), "WT", "--json", *ME]) == 0
    set_id = _set(path).set_id
    assert calls == [(set_id, Actor.person("A. Curator"))]
    first = json.loads(capsys.readouterr().out)
    assert (first["created"], first["version"]["version"]) == (True, 1)

    project = Project.open(path)
    project.acquire_lock()
    try:
        same = freeze(project, set_id, Actor.person("B"))
    finally:
        project.release_lock()
    assert (same.version, same.sha256) == (1, first["version"]["sha256"])
    assert main(["set", "freeze", str(path), set_id]) == 0
    assert "nothing changed since version 1 of 'WT'" in capsys.readouterr().out


def test_a_set_that_cannot_be_frozen_says_why(one, capsys) -> None:
    path, _ = one
    err = _refused(capsys, "set", "freeze", str(path), "WT")
    assert "cannot be frozen: no molecule passes the molecule filter" in err


# --- show ---------------------------------------------------------------------------------------


def test_show_names_what_a_freeze_takes_and_what_it_refuses(two, capsys) -> None:
    path, other, ref = two
    reject(path, _set(path).definition.members[OWNER][0])
    text = "project,movie,replicate\n,mov-one,prep 1\n"
    assert main(["set", "replicates", str(path), "WT", _table(path, text)]) == 0
    assert main(["set", "freeze", str(path), "WT"]) == 0
    capsys.readouterr()
    before = _bytes(path)
    assert main(["set", "show", str(path), "WT", "--json"]) == 0
    (shown,) = json.loads(capsys.readouterr().out)["analysis_sets"]
    assert shown["projects"] == {ref: str(other)}
    assert [v["version"] for v in shown["versions"]] == [1]
    assert shown["freeze"]["problems"] == []
    assert shown["freeze"]["n_molecules"] == 7

    assert main(["set", "show", str(path), "WT"]) == 0
    out = capsys.readouterr().out
    assert "  biological replicate prep 1: 1 movie(s)" in out
    assert "  4 members of this project" in out
    assert "a freeze takes 7 molecules" in out

    other.rename(other.with_name("away.tether"))
    assert main(["set", "show", str(path), "WT"]) == 0
    assert "a freeze is refused: two.tether is not at its stored path" in capsys.readouterr().out
    assert main(["set", "show", str(path)]) == 0
    assert capsys.readouterr().out.count("\n") == 1
    assert _bytes(path) == before


def test_a_name_cannot_act_on_the_terminal(tmp_path, capsys) -> None:
    path = _store(tmp_path, "one")[0].path
    assert "has no analysis set" not in capsys.readouterr().out
    assert main(["set", "create", str(path), "a\x1b[2J\nb", "--mode", "apparent"]) == 0
    assert main(["set", "show", str(path)]) == 0
    assert main(["set", "show", str(path), "\x1b[2J"]) == 2
    out, err = capsys.readouterr()
    assert "\x1b" not in out + err


# --- the lock and a recipe ----------------------------------------------------------------------


def test_a_project_that_is_open_elsewhere_is_not_changed(one, capsys) -> None:
    path, _ = one
    held = Project.open(path)
    held.acquire_lock()
    try:
        before = _bytes(path)
        assert main(["set", "add", str(path), "WT", "--all"]) == 1
        assert "cannot take the lock" in capsys.readouterr().err
        assert _bytes(path) == before
        # The holder uses its own handle, and keeps its lock.
        request = service.SetAddRequest(project=str(path), analysis_set="WT", every=True)
        assert service.run_held(request, held).changed
        assert lock.read_lock(path) is not None
    finally:
        held.release_lock()


def test_a_write_that_fails_changes_no_set(one, monkeypatch, capsys) -> None:
    path, _ = one
    before = _bytes(path)

    def refuse(*_args, **_settings):
        raise OSError("no space left")

    monkeypatch.setattr(sets, "save_analysis_set", refuse)
    assert main(["set", "add", str(path), "WT", "--all"]) == 1
    assert "the analysis set was not stored: no space left" in capsys.readouterr().err
    assert _bytes(path) == before


@pytest.mark.parametrize("command", ["set show", "scan list", "results list"])
def test_a_project_whose_sets_cannot_be_read_fails(command, one, monkeypatch, capsys) -> None:
    def refuse(_path):
        raise ValueError("the record is damaged")

    monkeypatch.setattr(sets, "read_analysis_sets", refuse)
    capsys.readouterr()
    assert main([*command.split(), str(one[0])]) == 1
    out, err = capsys.readouterr()
    assert out == ""
    assert err.startswith(f"tether {command}: cannot read the ")
    assert "one.tether: the record is damaged" in err


def test_a_group_request_with_no_condition_is_refused(one) -> None:
    path, _ = one
    request = service.SetGroupRequest(project=str(path), analysis_set="WT", group="g")
    with pytest.raises(RequestRefused, match="name the conditions"):
        service.run_change(request)


def test_two_threads_of_one_window_lose_no_change(one, monkeypatch) -> None:
    path, keys = one
    held = Project.open(path)

    def add(key: str) -> None:
        request = service.SetAddRequest(project=str(path), analysis_set="WT", molecules=(key,))
        service.run_held(request, held)

    others = []
    link = sets.link_project

    def link_while_another_adds(*args):
        if not others:
            others.append(threading.Thread(target=add, args=(keys[1],)))
            others[0].start()
            others[0].join(0.5)  # it waits for the first change to be stored
        return link(*args)

    monkeypatch.setattr(sets, "link_project", link_while_another_adds)
    with held.write_lock():
        add(keys[0])
        others[0].join(10)
    assert set(_set(path).definition.members[OWNER]) == set(keys[:2])


def test_a_recipe_changes_a_set_only_with_a_policy(one, tmp_path) -> None:
    path, _ = one

    def write(**policy: str) -> Path:
        steps = [
            {"command": name, "version": 1, "fields": {**fields, "project": str(path), **policy}}
            for name, fields in (
                ("set add", {"analysis_set": "WT", "every": True}),
                ("set freeze", {"analysis_set": "WT"}),
                ("set show", {}),
            )
        ]
        if policy:
            del steps[2]["fields"]["policy"]
        file = tmp_path / "r.json"
        file.write_text(json.dumps({"format": "tether-recipe", "version": 1, "steps": steps}))
        return file

    with pytest.raises(recipe.RecipeError, match="cannot change an analysis set for a person"):
        recipe.read_recipe(write())
    result = recipe.run_recipe(recipe.read_recipe(write(policy="all molecules")))
    assert not result.failed
    (version,) = sets.read_analysis_set_versions(path, _set(path).set_id)
    assert version.frozen_by == Actor.policy("all molecules")
    assert len(version.molecules) == 4


def test_a_recipe_edits_a_set_and_links_a_moved_project_again(two, tmp_path) -> None:
    path, other, ref = two
    moved = other.rename(other.with_name("moved.tether"))
    about = {"project": str(path), "analysis_set": "WT"}
    fields = {
        "set edit": {**about, "scope": "per-movie", "policy": "by movie"},
        "set relink": {**about, "source": str(other), "moved": str(moved)},
    }
    steps = [{"command": name, "version": 1, "fields": f} for name, f in fields.items()]
    file = tmp_path / "r.json"
    file.write_text(json.dumps({"format": "tether-recipe", "version": 1, "steps": steps}))
    assert not recipe.run_recipe(recipe.read_recipe(file)).failed
    assert _set(path).definition.scope == "per_movie"
    assert _set(path).saved_by == Actor.policy("by movie")
    assert sets.read_project_links(path)[ref].path == moved
