# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""Analysis sets, result snapshots and figure files in the deposit package (ADR-0166).

Headless (no Qt). Each test writes a real package folder from projects that hold a frozen
analysis set, and most of them an exported result. Nothing here is a scientific oracle.
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
from pathlib import Path

import pytest

pytest.importorskip("matplotlib")
h5py = pytest.importorskip("h5py")

from test_analysis_sets import ME, MODEL, OWNER, _definition, _edit, _frozen, _store  # noqa: E402
from test_package import _project  # noqa: E402, PLC2701
from test_package_check import _cloud  # noqa: E402, PLC2701
from tether.cli import main  # noqa: E402
from tether.io.schema import TABLE  # noqa: E402
from tether.project import analysis_sets as sets  # noqa: E402
from tether.project import package as P  # noqa: E402
from tether.project.core import Project  # noqa: E402
from tether.project.export import export_subset_tether  # noqa: E402
from tether.project.package_check import check_package  # noqa: E402
from tether.project.snapshots import read_result_snapshot  # noqa: E402
from tether.services.compositions import PlotComposition  # noqa: E402
from tether.services.plots import PlotSeries  # noqa: E402
from tether.services.snapshots import export_result  # noqa: E402

TDP = "population_transition_density"
#: The note of a result of `_export` when none of its files was given (#2432).
NOT_GIVEN = (
    "these files of the result 1 are not in the package, because they were not given: "
    "fig.svg, fig.provenance.json"
)


def _experiment(folder: Path, name: str):
    """A project of ``_store`` with the file of its movie beside it."""
    project, keys = _store(folder, name)
    (folder / f"{name}.tif").write_bytes(name.encode())
    _edit(project.path, "movies", uri=[f"{name}.tif"], file_size=[len(name)])
    return project, keys


@pytest.fixture
def two(tmp_path: Path):
    """An owner with a frozen set of two projects: ``(owner, other, version)``."""
    owner, keys = _experiment(tmp_path / "day1", "one")
    other, theirs = _experiment(tmp_path / "day2", "two")
    with owner.write_lock():
        ref = sets.link_project(owner, other.path)
        members = {OWNER: tuple(keys), ref: tuple(theirs)}
        version = _frozen(owner, _definition(keys, members=members))
    return owner, other, version


def _export(owner, version, folder: Path, label: str = "all"):
    """Export a figure of the owner's molecules; the result snapshot is in the owner."""
    folder.mkdir(exist_ok=True)
    series = (PlotSeries(label, version),)
    composition = PlotComposition(TDP, str(owner.path), series, model_name=MODEL)
    with owner.write_lock():
        out = export_result(owner, composition, folder / "fig", ME, formats=("svg",))
    return out.snapshot


def _write(tmp_path: Path, projects, **records) -> tuple[Path, P.Manifest]:
    plan = P.plan_package(projects, **records)
    assert plan.complete, plan
    return tmp_path / "pkg", P.write_package(plan, tmp_path / "pkg")


def _kind(manifest: P.Manifest, kind: str) -> list[P.ManifestEntry]:
    return [e for e in manifest.entries if e.kind == kind]


def test_a_frozen_set_enters_with_each_project_that_takes_part(two, tmp_path) -> None:
    owner, other, version = two
    out, manifest = _write(tmp_path, [owner.path], analysis_sets=["WT/v1"])

    places = {Path(e.path).name: e.path for e in _kind(manifest, "project")}
    assert set(places) == {"one.tether", "two.tether"}
    assert {Path(e.path).name for e in _kind(manifest, "movie")} == {"one.tif", "two.tif"}
    (entry,) = _kind(manifest, "analysis_set")
    data = (out / entry.path).read_bytes()
    assert entry.path == f"analysis-sets/{version.sha256[:12]}/{version.set_id}-v1.json"
    assert (entry.size, entry.sha256) == (len(data), version.sha256)
    assert hashlib.sha256(data).hexdigest() == version.sha256
    frozen = json.loads(data)
    assert [m["molecule_id"] for m in frozen["molecules"]] == [
        m.molecule_id for m in version.molecules
    ]
    (ref,) = set(version.projects) - {OWNER}
    record = {"rel": "record", "project": places["one.tether"], "name": "WT"}
    record |= {"set_id": version.set_id, "set_version": "1"}
    member = {"rel": "member", "owner": places["one.tether"]}
    expected = [
        record,
        member | {"project": places["one.tether"], "ref": OWNER},
        member | {"project": places["two.tether"], "ref": ref},
        {"rel": "movie", "project": places["one.tether"], "source_id": "movie:mov-one"},
        {"rel": "movie", "project": places["two.tether"], "source_id": "movie:mov-two"},
    ]
    assert sorted(map(P._link_key, entry.links)) == sorted(map(P._link_key, expected))
    assert manifest.version == 2
    assert P.verify_package(out) == ()
    readme = (out / P.README_NAME).read_text(encoding="utf-8")
    assert "analysis-sets/: The frozen analysis sets, each a JSON file" in readme
    assert "results/" not in readme
    # The id names the same version, and a project that was given too enters one time.
    same = P.plan_package([other.path, owner.path], analysis_sets=[version.instance])
    assert [f.path for f in same.files] == [e.path for e in manifest.entries]


def test_a_result_enters_with_its_tables_and_its_analysis_set(two, tmp_path) -> None:
    owner, _, version = two
    result = _export(owner, version, tmp_path / "out")
    out, manifest = _write(tmp_path, [owner.path], results=["1"])

    (entry,) = _kind(manifest, "result_snapshot")
    (of_set,) = _kind(manifest, "analysis_set")
    (project,) = [e.path for e in _kind(manifest, "project") if e.path.endswith("one.tether")]
    assert entry.path == f"results/{result.sha256[:12]}/{result.snapshot_id}-v1.json"
    assert entry.sha256 == result.sha256
    expected = [
        {"rel": "record", "project": project, "snapshot_id": result.snapshot_id}
        | {"snapshot_version": "1"},
        {"rel": "analysis_set", "entry": of_set.path},
        {"rel": "member", "project": project, "ref": OWNER, "owner": project},
        {"rel": "movie", "project": project, "source_id": "movie:mov-one"},
    ]
    assert sorted(map(P._link_key, entry.links)) == sorted(map(P._link_key, expected))
    assert {"rel": "result", "entry": entry.path} in of_set.links
    tables = _kind(manifest, "result_table")
    assert tables and len(tables) == len(result.tables)
    for table in tables:
        (link,) = table.links
        assert (link["rel"], link["entry"]) == ("table", entry.path)
        exported = tmp_path / "out" / result.tables[link["table"]].file
        assert (out / table.path).read_bytes() == exported.read_bytes()
    assert "results/: The result snapshots" in (out / P.README_NAME).read_text(encoding="utf-8")
    assert P.verify_package(out) == ()

    check = check_package([owner.path], results=["1"], checked_utc="now")
    files = [p for p in out.rglob("*") if p.is_file()]
    assert check.ready and check.files == len(files)


def _change(out: Path, change) -> tuple[str, ...]:
    """Verify the package with ``change`` made to the entries of its manifest, by kind."""
    data = json.loads((out / P.MANIFEST_NAME).read_text(encoding="utf-8"))
    change(data, {e["kind"]: e for e in data["entries"]})
    return P.verify_package(out, data=json.dumps(data).encode())


def _of(entry: dict, rel: str) -> dict:
    return next(link for link in entry["links"] if link["rel"] == rel)


def test_verify_checks_the_checksum_and_the_links_of_each_record(two, tmp_path) -> None:
    owner, _, version = two
    _export(owner, version, tmp_path / "out")
    out, manifest = _write(tmp_path, [owner.path], results=["1"])

    def other_movie(_, e) -> None:
        _of(e["result_snapshot"], "movie")["source_id"] = "movie:mov-two"

    def no_movie(_, e) -> None:
        e["analysis_set"]["links"].remove(_of(e["analysis_set"], "movie"))

    def no_set_link(_, e) -> None:
        e["result_snapshot"]["links"].remove(_of(e["result_snapshot"], "analysis_set"))

    def unknown_rel(_, e) -> None:
        e["result_table"]["links"].append({"rel": "seen_by", "entry": "x"})

    def other_version(_, e) -> None:
        _of(e["result_snapshot"], "record")["snapshot_version"] = "7"

    def other_name(_, e) -> None:
        _of(e["analysis_set"], "record")["name"] = "mutant"

    def no_links(_, e) -> None:
        e["analysis_set"]["links"] = []
        e["result_snapshot"]["links"] = []

    def other_kind(_, e) -> None:
        e["result_table"]["kind"] = "analysis_set"

    def version_1(data, _) -> None:
        data["version"] = 1

    for change, message in (
        (other_movie, "the project copies do not confirm it"),
        (no_movie, "does not have the link"),
        (no_set_link, "does not have the link"),
        (unknown_rel, "the project copies do not confirm it"),
        (other_version, "does not have the record"),
        (other_name, "the project copies do not confirm it"),
        (no_links, "is no record of a whole project entry"),
        (other_kind, "has the kind analysis_set, and it is a result_table"),
        (version_1, "the manifest is version 1, and an entry of it needs 2"),
    ):
        problems = _change(out, change)
        assert any(message in p for p in problems), (change.__name__, problems)
    assert P.verify_package(out) == ()

    # A record that was changed with its checksum in the manifest is not the stored one.
    (entry,) = _kind(manifest, "analysis_set")
    changed = (out / entry.path).read_bytes().replace(b"WT", b"MT").replace(b"pooled", b"POOLED")
    whole = (out / entry.path).read_bytes()
    (out / entry.path).write_bytes(changed)

    def rehash(_, e) -> None:
        sha256 = hashlib.sha256(changed).hexdigest()
        e["analysis_set"] |= {"size": len(changed), "sha256": sha256}

    assert _change(out, rehash) == (f"{entry.path} is not the record that its project stores",)
    (out / entry.path).write_bytes(whole)

    # A data table that is left out, with its entry, is a problem too.
    table = _kind(manifest, "result_table")[0].path
    (out / table).unlink()

    def drop(data, _) -> None:
        data["entries"] = [e for e in data["entries"] if e["path"] != table]

    (problem,) = _change(out, drop)
    assert problem == f"{table} is a part of a record of the package, but not in the manifest"


def test_a_package_with_no_record_has_the_manifest_of_version_1(tmp_path) -> None:
    """The whole text of the manifest that #951 writes, with its README."""
    project = _project(tmp_path / "work", movie=b"movie")
    plan = P.plan_package([project.path])
    manifest = P.write_package(plan, tmp_path / "pkg", created_utc="2026-01-01T00:00")
    from tether import __version__

    sha = hashlib.sha256(project.path.read_bytes()).hexdigest()
    movie = hashlib.sha256(b"movie").hexdigest()
    place = f"projects/{sha[:12]}/chan.tether"
    readme = (
        f"This folder is a data package that Tether {__version__} wrote.\n\n"
        "manifest.json lists each file of the package: its path, its kind, its size in\n"
        "bytes, its SHA-256 checksum and its links to the other files. Check a file with\n"
        "any SHA-256 tool, for example sha256sum. Each file is in a folder named by the\n"
        "first 12 characters of its SHA-256 checksum, under its file name.\n\n"
        "movies/: The raw movies that the projects were made from. A .vsi movie keeps the "
        "folder of its .ets frame files beside it.\n"
        "projects/: The Tether project files (.tether). Each is an HDF5 file: h5py or any HDF5 "
        "reader opens it. A project file can hold the path of a movie outside its folder and "
        "the names of its curators.\n"
    )
    link = {"project": place, "rel": "source", "source_id": "movie:mov-1"}
    expected = {
        "created_utc": "2026-01-01T00:00",
        "entries": [
            {
                "kind": "movie",
                "links": [link],
                "path": f"movies/{movie[:12]}/movie.tif",
                "sha256": movie,
                "size": 5,
            },
            {
                "kind": "project",
                "links": [],
                "path": place,
                "sha256": sha,
                "size": project.path.stat().st_size,
            },
        ],
        "format": "tether-package",
        "readme": readme,
        "tether_version": str(__version__),
        "version": 1,
    }
    text = (tmp_path / "pkg" / P.MANIFEST_NAME).read_text(encoding="utf-8")
    assert text == json.dumps(expected, indent=2) + "\n"
    assert manifest.version == 1


def test_a_copy_of_some_molecules_is_not_packed_with_the_record(two, tmp_path) -> None:
    owner, _, version = two
    result = _export(owner, version, tmp_path / "out")
    with h5py.File(owner.path, "r") as f:
        keys = [k.decode() for k in f["molecules"][TABLE]["molecule_key"]]
    copy = tmp_path / "copy" / "some.tether"
    copy.parent.mkdir()
    export_subset_tether(owner.path, copy, molecule_keys=keys[:2])
    with pytest.raises(KeyError):
        read_result_snapshot(copy, 1).table(next(iter(result.tables)))
    plan = P.plan_package([copy, two[1].path], results=["1"])
    assert not plan.complete
    text = "\n".join(plan.missing)
    assert "some.tether does not have 2 molecule(s) of the analysis set 'WT', version 1" in text
    assert "some.tether does not have the data table" in text


def test_a_project_of_the_set_that_moved_is_found_among_the_given_ones(two, tmp_path) -> None:
    owner, other, _ = two
    moved = tmp_path / "moved"
    shutil.move(other.path.parent, moved)
    plan = P.plan_package([owner.path], analysis_sets=["WT/v1"])
    (problem,) = plan.missing
    assert "the project two.tether, which takes part in the analysis set, is not at" in problem
    out, manifest = _write(tmp_path, [owner.path, moved / "two.tether"], analysis_sets=["WT/v1"])
    assert len(_kind(manifest, "project")) == 2
    assert P.verify_package(out) == ()


def test_a_moved_project_is_used_when_its_old_file_cannot_be_read(
    two, tmp_path, monkeypatch
) -> None:
    owner, other, _ = two
    moved = tmp_path / "moved"
    shutil.copytree(other.path.parent, moved)
    given = [owner.path, moved / "two.tether"]
    name = {"analysis_sets": ["WT/v1"]}

    def projects(plan: P.PackagePlan) -> set[Path]:
        return {f.source for f in plan.files if f.kind == "project"}

    _cloud(monkeypatch, other.path)
    plan = P.plan_package(given, download=False, **name)
    assert plan.complete and projects(plan) == set(given)
    monkeypatch.undo()
    other.path.write_bytes(other.path.read_bytes()[:900])
    plan = P.plan_package(given, **name)
    assert plan.complete and projects(plan) == set(given)
    # A move is not a change of the data, and a change at the new path is seen.
    assert plan.notes == ()
    _edit(moved / "two.tether", "molecules", analysis_window=[(2, 6)])
    (note,) = P.plan_package(given, **name).notes
    assert note.endswith("two.tether: the window of 1 molecule(s) changed")
    # With no other file of the project, the one that cannot be read is named.
    (problem,) = P.plan_package([owner.path], **name).missing
    assert "two.tether" in problem and "cannot be read" in problem


def test_each_copy_of_an_owner_keeps_its_own_copy_of_a_member(two, tmp_path) -> None:
    """Two owners with one ``ref``, each with its own file of the linked project."""
    owner, other, version = two
    for folder in (owner.path.parent, other.path.parent):
        shutil.copytree(folder, tmp_path / "copy" / folder.name)
    copy = Project.open(tmp_path / "copy" / "day1" / "one.tether")
    theirs = tmp_path / "copy" / "day2" / "two.tether"
    _edit(theirs, "molecules", analysis_window=[(2, 6)])
    (held,) = sets.read_analysis_set_versions(copy.path, version.set_id)
    # Two results of one set, so the entry of the set names both owners and both members.
    names = [
        _export(owner, version, tmp_path / "out").instance,
        _export(copy, held, tmp_path / "out2", label="copy").instance,
    ]
    out, manifest = _write(tmp_path, [owner.path, copy.path], results=names)
    projects = {e.path for e in _kind(manifest, "project")}
    (entry,) = _kind(manifest, "analysis_set")
    named = {(link["owner"], link["project"]) for link in entry.links if link["rel"] == "member"}
    assert len(projects) == 4 and {project for _, project in named} == projects
    assert P.verify_package(out) == ()


def test_one_project_given_at_two_paths_holds_its_set_one_time(two, tmp_path) -> None:
    owner, _, version = two
    paths = [owner.path, owner.path.with_name("a.tether")]
    os.link(*paths)
    if os.name != "nt":  # a link to a file needs a right there that not each user has
        paths.append(tmp_path / "a.tether")
        paths[-1].symlink_to(owner.path)
        shutil.copy(owner.path.with_name("one.tif"), tmp_path)
    for name in ("WT/v1", version.instance):
        plan = P.plan_package(paths, analysis_sets=[name])
        assert plan.complete, plan
        assert sum(f.kind == "analysis_set" for f in plan.files) == 1
    P.write_package(plan, tmp_path / "pkg")
    assert P.verify_package(tmp_path / "pkg") == ()


def test_a_name_of_no_record_or_of_two_is_refused(two, tmp_path, monkeypatch) -> None:
    owner, other, version = two
    with pytest.raises(P.PackageError, match="have no analysis set 'WT/v2'") as caught:
        P.plan_package([owner.path], analysis_sets=["WT/v2"])
    assert version.instance in caught.value.problems[0]
    with pytest.raises(P.PackageError, match="have no result '1'. They have:\nnone"):
        P.plan_package([owner.path], results=["1"])
    copy = tmp_path / "copy.tether"
    shutil.copy(owner.path, copy)
    with pytest.raises(P.PackageError, match="names more than one analysis set"):
        P.plan_package([owner.path, copy], analysis_sets=["WT/v1"])
    # While a project was not read, nobody knows that no project has the record.
    _cloud(monkeypatch, owner.path)
    plan = P.plan_package([owner.path], analysis_sets=["WT/v2"], download=False)
    assert len(plan.placeholders) == 1 and not plan.complete
    # A placeholder that takes part in the set is listed, and it is not read either.
    monkeypatch.undo()
    reads = _cloud(monkeypatch, other.path)

    class File(h5py.File):
        def __init__(self, name, *args, **kwargs) -> None:
            if Path(name).absolute() == other.path.absolute():
                reads.append(Path(name))
            super().__init__(name, *args, **kwargs)

    monkeypatch.setattr(h5py, "File", File)
    plan = P.plan_package([owner.path], analysis_sets=["WT/v1"], download=False)
    assert len(plan.placeholders) == 1 and "two.tether" in plan.placeholders[0]
    assert reads == []


def test_the_command_line_writes_checks_and_notes_what_changed(two, tmp_path, capsys) -> None:
    owner, _, version = two
    _export(owner, version, tmp_path / "out")
    _edit(owner.path, "molecules", analysis_window=[(2, 6)])
    out = tmp_path / "pkg"
    args = ["--analysis-set", "WT/v1", "--result", "1"]
    assert main(["package", "create", str(owner.path), "-o", str(out), *args]) == 0
    text = capsys.readouterr().out
    assert "note: the data changed after version 1 of the analysis set 'WT' was frozen" in text
    assert "the window of 1 molecule(s) changed" in text
    assert main(["package", "verify", str(out)]) == 0
    capsys.readouterr()
    assert main(["package", "check", str(owner.path), "--json", *args]) == 0
    files = [p for p in out.rglob("*") if p.is_file()]
    assert json.loads(capsys.readouterr().out)["files"] == len(files)
    assert main(["package", "create", str(owner.path), "-o", str(tmp_path / "p2"), "--result", "9"])
    assert "the projects have no result '9'" in capsys.readouterr().err
    assert not (tmp_path / "p2").exists()


def test_the_check_shows_each_note_of_the_plan(two, tmp_path, monkeypatch, capsys) -> None:
    """#2431: a note is a line of the text and an item of the report, and no exit code."""
    owner, _, version = two
    _export(owner, version, tmp_path / "out")
    args = ["package", "check", str(owner.path), "--analysis-set", "WT/v1", "--result", "1"]
    assert main([*args, "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["notes"] == [NOT_GIVEN]
    assert main(args[:-2]) == 0  # no result, so nothing to say
    assert "note: " not in capsys.readouterr().out

    _edit(owner.path, "molecules", analysis_window=[(2, 6)])
    given = {"analysis_sets": ["WT/v1"], "results": ["1"]}
    note, absent = P.plan_package([owner.path], **given).notes
    assert "the window of 1 molecule(s) changed" in note and absent == NOT_GIVEN
    check = check_package([owner.path], **given)
    assert check.notes == (note, NOT_GIVEN) and check.ready
    assert main([*args, "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["notes"] == [note, NOT_GIVEN]
    assert main(args) == 0
    assert f"  note: {note}" in capsys.readouterr().out.splitlines()

    # A note can hold a name that a project stores, which may not act on the terminal.
    monkeypatch.setattr(P, "_changes_of", lambda *_: ["µ\x1b[2J changed", "stale"])
    (owner.path.parent / "one.tif").write_bytes(b"another movie")
    assert main(args) == 3  # for the movie: a note changes no exit code
    lines = capsys.readouterr().out.splitlines()
    assert [n for n in lines if "note: " in n] == [
        "  note: µ\\x1b[2J changed",
        "  note: stale",
        f"  note: {NOT_GIVEN}",
    ]


# --- the figure files of a result (#2432) -------------------------------------------------------


@pytest.fixture
def exported(two, tmp_path: Path):
    """A project with an exported result: ``(project, result, figure, provenance file)``."""
    owner, _, version = two
    result = _export(owner, version, tmp_path / "out")
    return owner, result, tmp_path / "out" / "fig.svg", tmp_path / "out" / "fig.provenance.json"


def test_a_figure_file_enters_with_a_link_to_its_result(exported, tmp_path) -> None:
    owner, result, figure, provenance = exported
    # The checksum finds the result, so a file that the user renamed is the figure too.
    figure = figure.rename(tmp_path / "Figure 2.svg")
    before = P.write_package(P.plan_package([owner.path], results=["1"]), tmp_path / "without")
    given = {"results": ["1"], "figure_files": [figure, provenance]}
    plan = P.plan_package([owner.path], **given)
    assert plan.notes == ()
    out, manifest = _write(tmp_path, [owner.path], **given)

    (of_result,) = _kind(manifest, "result_snapshot")
    for kind, source, recorded, link in (
        ("result_figure", figure, result.figures["svg"], {"rel": "figure", "format": "svg"}),
        ("result_provenance", provenance, result.provenance, {"rel": "provenance"}),
    ):
        (entry,) = _kind(manifest, kind)
        data = source.read_bytes()
        assert entry.path == f"results/{recorded.sha256[:12]}/{recorded.file}"
        assert (entry.size, entry.sha256) == (len(data), hashlib.sha256(data).hexdigest())
        assert entry.links == ({**link, "entry": of_result.path},)
        assert (out / entry.path).read_bytes() == data
    assert manifest.version == 3
    assert "of the kind result_figure" in manifest.readme
    assert P.verify_package(out) == ()
    check = check_package([owner.path], **given)
    files = [p for p in out.rglob("*") if p.is_file()]
    assert check.ready and check.files == len(files) and {figure, provenance} <= {*check.inputs}

    # Without the files, the manifest is the one of version 2, with its README.
    rest = [e for e in manifest.entries if e.kind not in ("result_figure", "result_provenance")]
    assert before.version == 2 and list(before.entries) == rest
    assert before.readme.endswith(
        "The data tables of the figure are CSV files here. "
        "The figure files are not in the package.\n"
    )
    assert P.verify_package(tmp_path / "without") == ()


def test_a_file_of_a_result_that_was_not_given_is_noted(exported, tmp_path) -> None:
    owner, _, figure, _ = exported
    assert P.plan_package([owner.path], results=["1"]).notes == (NOT_GIVEN,)
    plan = P.plan_package([owner.path], results=["1"], figure_files=[figure])
    assert plan.complete and plan.notes == (NOT_GIVEN.replace("fig.svg, ", ""),)
    P.write_package(plan, tmp_path / "pkg")
    assert P.verify_package(tmp_path / "pkg") == ()


def test_a_figure_file_of_no_result_of_the_package_is_refused(
    exported, tmp_path, monkeypatch
) -> None:
    owner, _, figure, provenance = exported
    other = tmp_path / "other.svg"
    other.write_bytes(figure.read_bytes() + b" ")
    given = {"results": ["1"], "figure_files": [figure, other, provenance]}
    with pytest.raises(P.PackageError, match="no result of the package has a figure") as caught:
        P.plan_package([owner.path], **given)
    assert caught.value.problems == (str(other),)
    # A figure file needs its result in the package.
    with pytest.raises(P.PackageError, match="no result of the package has a figure"):
        P.plan_package([owner.path], analysis_sets=["WT/v1"], figure_files=[figure])
    # While the project of the result was not read, nobody knows whose file it is.
    _cloud(monkeypatch, owner.path)
    plan = P.plan_package([owner.path], download=False, **given)
    assert len(plan.placeholders) == 1 and not plan.complete


def test_a_figure_file_that_is_not_read_stops_the_package(exported, tmp_path, monkeypatch) -> None:
    owner, _, figure, provenance = exported
    gone = tmp_path / "gone.svg"
    plan = P.plan_package([owner.path], results=["1"], figure_files=[gone, provenance])
    assert len(plan.missing) == 1
    assert plan.missing[0].startswith(f"figure file: {gone} cannot be read")
    assert plan.notes == (
        "these files of the result 1 are not in the package, because they were not given or not "
        "read: fig.svg",
    )
    reads = _cloud(monkeypatch, figure)
    check = check_package([owner.path], results=["1"], figure_files=[figure, provenance])
    assert len(check.placeholders) == 1 and not check.ready
    assert check.placeholders[0].startswith(f"figure file: {figure} was not read")
    assert reads == []


def test_verify_checks_a_figure_file_against_the_snapshot(exported, tmp_path) -> None:
    owner, _, figure, provenance = exported
    given = {"results": ["1"], "figure_files": [figure, provenance]}
    out, manifest = _write(tmp_path, [owner.path], **given)
    (entry,) = _kind(manifest, "result_figure")

    def other_format(_, e) -> None:
        e["result_figure"]["links"][0]["format"] = "pdf"

    def other_result(_, e) -> None:
        e["result_provenance"]["links"][0]["entry"] = e["analysis_set"]["path"]

    def no_link(_, e) -> None:
        e["result_figure"]["links"] = []

    def other_kind(_, e) -> None:
        e["result_figure"]["kind"] = "result_table"

    def version_2(data, _) -> None:
        data["version"] = 2

    for change, message in (
        (other_format, "the project copies do not confirm it"),
        (other_result, "the project copies do not confirm it"),
        (no_link, "does not have the link"),
        (other_kind, "has the kind result_table, and it is a result_figure"),
        (version_2, "the manifest is version 2, and an entry of it needs 3"),
    ):
        problems = _change(out, change)
        assert any(message in p for p in problems), (change.__name__, problems)

    # Another figure with its own checksum in the manifest is not the one of the snapshot.
    changed = figure.read_bytes() + b" "
    (out / entry.path).write_bytes(changed)
    assert P.verify_package(out) == (
        f"{entry.path} has another size or checksum than the manifest",
    )

    def rehash(_, e) -> None:
        sha256 = hashlib.sha256(changed).hexdigest()
        e["result_figure"] |= {"size": len(changed), "sha256": sha256}

    assert _change(out, rehash) == (f"{entry.path} is not the record that its project stores",)


def test_the_command_line_takes_the_figure_files(exported, tmp_path, capsys) -> None:
    owner, _, figure, provenance = exported
    args = [str(owner.path), "--result", "1", "--figure", str(figure)]
    out = tmp_path / "pkg"
    assert main(["package", "create", "-o", str(out), *args]) == 0
    note = NOT_GIVEN.replace("fig.svg, ", "")
    assert f"  note: {note}" in capsys.readouterr().out.splitlines()
    assert main(["package", "verify", str(out)]) == 0
    capsys.readouterr()
    assert main(["package", "check", "--json", *args, "--figure", str(provenance)]) == 0
    report = json.loads(capsys.readouterr().out)
    assert report["notes"] == [] and report["ready"]
    # The report never goes over a figure file, and a file of no result is refused by name.
    assert main(["package", "check", *args, "--report", str(figure)]) == 2
    assert "is a file that the check reads" in capsys.readouterr().err
    wrong = tmp_path / "wrong.svg"
    wrong.write_bytes(b"<svg/>")
    assert main(["package", "create", "-o", str(tmp_path / "p2"), *args, "--figure", str(wrong)])
    assert str(wrong) in capsys.readouterr().err
    assert not (tmp_path / "p2").exists()
