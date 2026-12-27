# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""``tether set``: make, change, freeze and show an analysis set from the command line (#944).

Locks the acceptance criteria of #944 for the sets: a freeze gives the version that each other
caller gets, and a CSV file assigns the movies to biological replicates.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

pytest.importorskip("h5py")

from test_analysis_sets import OWNER, _edit, _store  # noqa: E402, PLC2701
from test_scan import _bytes, _two_conditions  # noqa: E402, PLC2701
from tether.cli import main  # noqa: E402
from tether.imaging.extract import read_molecules  # noqa: E402
from tether.project import Project, lock  # noqa: E402
from tether.project import analysis_sets as sets  # noqa: E402
from tether.project.correction_states import Actor, AnalysisMode  # noqa: E402
from tether.project.labels import reject  # noqa: E402
from tether.services import analysis_sets as service  # noqa: E402
from tether.services import recipe  # noqa: E402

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
    rows = {m.molecule_key: m for m in sets.check_analysis_set(path, definition).molecules}
    conditions = [m.condition_id for m in rows.values()]
    minor = min(conditions, key=conditions.count)
    alone = [k for k, m in rows.items() if m.condition_id == minor]

    assert main(["set", "remove", str(path), "S", "--condition", minor]) == 0
    assert set(_set(path).definition.members[OWNER]) == set(everything) - set(alone)
    assert main(["set", "add", str(path), "S", "--molecule", alone[0]]) == 0
    assert _set(path).definition.members[OWNER] == everything

    movie = next(iter(rows.values())).movie_id
    of_movie = {k for k, m in rows.items() if m.movie_id == movie}
    assert main(["set", "remove", str(path), "S", "--movie", movie]) == 0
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
    out = capsys.readouterr().out
    assert "nothing changed" in out
    assert "note: 4 member(s) were in the set already" in out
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
    assert "has no member of the project one.tether" in _refused(capsys, *remove)
    assert main([*add, "--molecule", keys[0]]) == 0
    assert "has no member no" in _refused(capsys, *remove)
    assert sets.read_project_links(path) == {}


def test_a_project_that_is_gone_can_leave_the_set(two, capsys) -> None:
    path, other, ref = two
    condition = sets.check_analysis_set(path, _set(path).definition).molecules[0].condition_id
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


def test_a_project_that_moved_keeps_its_reference(two, tmp_path) -> None:
    path, other, ref = two
    moved = tmp_path / "moved.tether"
    other.rename(moved)
    key = _set(path).definition.members[ref][0]
    assert main(["set", "add", str(path), "WT", "--from", str(moved), "--molecule", key]) == 0
    assert {r: link.path for r, link in sets.read_project_links(path).items()} == {ref: moved}
    assert main(["set", "freeze", str(path), "WT"]) == 0


def test_a_group_takes_conditions_of_two_projects_and_gives_them_back(two, capsys) -> None:
    path, other, ref = two
    condition = sets.check_analysis_set(path, _set(path).definition).molecules[0].condition_id
    base = ["set", "group", str(path), "WT"]
    choice = ["--condition", condition]
    assert main([*base, "both", *choice]) == 0
    assert main([*base, "both", *choice, "--from", str(other)]) == 0
    assert set(_set(path).definition.groups["both"]) == {(OWNER, condition), (ref, condition)}

    assert "is in the group 'both'" in _refused(capsys, *base, "more", *choice)
    assert "has no group 'more'" in _refused(capsys, *base, "more", "--remove")
    assert "name the conditions" in _refused(capsys, *base, "more")
    assert main([*base, "both", *choice, "--remove"]) == 0
    assert _set(path).definition.groups == {"both": ((ref, condition),)}
    assert "has no condition" in _refused(capsys, *base, "both", *choice, "--remove")
    assert main([*base, "both", "--remove"]) == 0
    assert _set(path).definition.groups == {}


# --- the replicate table ------------------------------------------------------------------------


def _table(path: Path, text: str) -> str:
    table = path.with_name("replicates.csv")
    table.write_text(text, encoding="utf-8-sig")  # as a spreadsheet program writes it
    return str(table)


def test_a_table_assigns_the_movies_of_two_projects(two, capsys) -> None:
    path, _, ref = two
    base = ["set", "replicates", str(path), "WT"]
    text = "Replicate,Project,Movie\nprep 1,,mov-one\nprep 1,../day2/two.tether,mov-two\n"
    assert main([*base, _table(path, text)]) == 0
    assert _set(path).definition.biological_replicates == {
        OWNER: {"mov-one": "prep 1"},
        ref: {"mov-two": "prep 1"},
    }
    assert main(["set", "freeze", str(path), "WT"]) == 0
    (version,) = sets.read_analysis_set_versions(path, _set(path).set_id)
    assert {m.biological_replicate for m in version.movies} == {"prep 1"}

    # The table is the whole assignment, and an empty label is no replicate.
    assert main([*base, _table(path, "movie,replicate\nmov-one,\n")]) == 0
    assert _set(path).definition.biological_replicates == {}


@pytest.mark.parametrize(
    ("text", "message"),
    [
        ("", "must name the columns movie and replicate"),
        ("movie,label\nmov-one,1\n", "must name the columns movie and replicate"),
        ("movie,replicate\nmov-one\n", "line 2 of replicates.csv has 1 cells"),
        ("movie,replicate\n,1\n", "line 2 of replicates.csv names no movie"),
        ("movie,replicate\nmov-x,1\n", "line 2 of replicates.csv: one.tether has no movie 'mov-x'"),
        ("movie,replicate\nmov-one,1\n\nmov-one,1\n", "line 4 of replicates.csv names the movie"),
        ("project,movie,replicate\nx.tether,mov-one,1\n", "the set has no project 'x.tether'"),
    ],
)
def test_a_table_that_is_not_clear_is_refused(one, capsys, text, message) -> None:
    path, _ = one
    assert message in _refused(capsys, "set", "replicates", str(path), "WT", _table(path, text))


def test_one_movie_file_in_two_projects_has_one_replicate(two, capsys) -> None:
    path, other, _ = two
    for project in (path, other):
        _edit(project, "movies", sha256=["ab" * 32])
    base = ("set", "replicates", str(path), "WT")
    text = "project,movie,replicate\n,mov-one,1\ntwo.tether,mov-two,{}\n"
    assert "the two are one movie file" in _refused(capsys, *base, _table(path, text.format(2)))
    # The link knows the movies of the other project by their checksum, so it is linked anew.
    assert main(["set", "remove", str(path), "WT", "--from", str(other), "--all"]) == 0
    assert main(["set", "add", str(path), "WT", "--from", str(other), "--all"]) == 0
    assert main([*base, _table(path, text.format(1))]) == 0


def test_a_movie_with_no_member_is_reported(one, capsys) -> None:
    path, _ = one
    table = _table(path, "movie,replicate\nmov-one,1\n")
    assert main(["set", "replicates", str(path), "WT", table]) == 0
    assert "note: 1 movie(s) of one.tether have no molecule in the set" in capsys.readouterr().out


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


def test_show_counts_each_condition_and_names_what_a_freeze_refuses(two, capsys) -> None:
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
    counts = {
        c["project"]: (c["n_molecules"], c["n_movies"], c["biological_replicates"])
        for c in shown["freeze"]["conditions"]
    }
    assert counts == {OWNER: (3, 1, ["prep 1"]), ref: (4, 1, [])}

    assert main(["set", "show", str(path), "WT"]) == 0
    out = capsys.readouterr().out
    assert "3 molecules, 1 movies, 1 biological replicate(s)" in out
    assert "4 molecules, 1 movies, technical replicates only" in out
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
