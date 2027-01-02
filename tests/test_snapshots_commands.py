# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""``tether results``: list, show and export the result snapshots of a project (#944).

Locks #2657 too: the three commands that show a result compare it with the data as it is now.
"""

from __future__ import annotations

import dataclasses
import json
from pathlib import Path

import pytest

pytest.importorskip("h5py")
pytest.importorskip("matplotlib")

import h5py  # noqa: E402

from test_analysis_sets import _definition, _edit, _frozen, _store  # noqa: E402, PLC2701
from test_scan import _bytes, _locked, _request, sidecar  # noqa: E402, F401, PLC2701
from test_snapshots import (  # noqa: E402, PLC2701
    ME,
    MODEL,
    TDP,
    _composition,
    _export,
    _files,
    _linked,
    _refit,
)
from tether.analysis import footer  # noqa: E402
from tether.cli import main  # noqa: E402
from tether.project import Project  # noqa: E402
from tether.project import analysis_sets as sets  # noqa: E402
from tether.project import readiness as rd  # noqa: E402
from tether.project import snapshots as snap  # noqa: E402
from tether.project.export import export_subset_tether  # noqa: E402
from tether.project.labels import accept, reject  # noqa: E402
from tether.services import recipe  # noqa: E402
from tether.services import scan as scan_service  # noqa: E402
from tether.services import scan_compare as compare  # noqa: E402
from tether.services import snapshots_read as service  # noqa: E402


@pytest.fixture
def exported(tmp_path: Path) -> tuple[Path, list[str], Path]:
    """A project with one result, its molecule keys, and the folder of the export."""
    project, keys = _store(tmp_path / "day1", "one")
    with _locked(project):
        version = _frozen(project, _definition(keys))
        _export(project, _composition(project, version), tmp_path / "first")
    return project.path, keys, tmp_path / "first"


def _freeze_fewer(path: Path, keys: list[str]) -> None:
    """Freeze a new version, which makes each earlier result stale."""
    (one,) = sets.read_analysis_sets(path).values()
    with _locked(Project.open(path)) as project:
        sets.save_analysis_set(project, _definition(keys[1:]), ME, set_id=one.set_id)
        sets.freeze_analysis_set(project, one.set_id, ME)


def test_list_and_show_read_each_result_also_a_stale_one(exported, capsys) -> None:
    path, keys, _ = exported
    (stored,) = snap.read_result_snapshots(path)
    before = _bytes(path)
    assert main(["results", "list", str(path)]) == 0
    out = capsys.readouterr().out
    assert out.startswith("result 1: population_apparent_e_histogram, WT version 1, 2026-01-01")
    assert "STALE" not in out
    assert main(["results", "show", str(path), "1"]) == 0
    out = capsys.readouterr().out
    assert f"  figure svg: fig.svg, {stored.figures['svg'].size} bytes" in out
    assert f"sha256 {stored.tables['data'].sha256}" in out
    assert "  series s0: 4 molecules" in out
    assert "leaves out" not in out
    assert _bytes(path) == before

    _freeze_fewer(path, keys)
    assert main(["results", "list", str(path)]) == 0
    assert "STALE: " in capsys.readouterr().out
    assert main(["results", "show", str(path), "1", "--json"]) == 0
    document = json.loads(capsys.readouterr().out)
    assert document["stale"]
    assert document["record"] == json.loads(stored.document)
    assert main(["results", "show", str(path), "7"]) == 2
    assert "tether results show: one.tether has no result 7" in capsys.readouterr().err


def test_show_counts_the_molecules_of_other_projects_also_for_an_old_result(
    tmp_path, monkeypatch, capsys
) -> None:
    project, keys = _store(tmp_path / "day1", "one")
    with _locked(project), monkeypatch.context() as before_2623:
        _, version = _linked(project, keys, tmp_path)
        before_2623.setattr(footer, "_elsewhere", lambda _: [])
        _export(project, _composition(project, version), tmp_path / "out")
    path = project.path
    (stored,) = snap.read_result_snapshots(path)
    assert "other projects" not in stored.footer
    before = _bytes(path)
    assert main(["results", "show", str(path), "1"]) == 0
    assert (
        "  series s0: 4 molecules\n  The series 's0' leaves out 4 molecules of the analysis set, "
        "because they are in other projects and a figure reads one project.\n"
    ) in capsys.readouterr().out
    assert main(["results", "show", str(path), "1", "--json"]) == 0
    document = json.loads(capsys.readouterr().out)
    assert document["molecules_in_other_projects"] == [{"series": "s0", "count": 4}]
    assert document["record"] == json.loads(stored.document)
    assert _bytes(path) == before

    with h5py.File(path, "r+") as f:  # a version that was changed by hand gives no number
        rows = f["settings/analysis_set_versions"]
        row = rows[0]
        row["document_sha256"] = b"0" * 64
        rows[0] = row
    assert main(["results", "show", str(path), "1"]) == 1
    err = capsys.readouterr().err
    assert "cannot read the analysis set of result 1: version 1 of the analysis set 'WT'" in err


def test_a_project_with_no_result_has_an_empty_list(tmp_path, capsys) -> None:
    path = _store(tmp_path, "one")[0].path
    assert main(["results", "list", str(path)]) == 0
    assert "has no result" in capsys.readouterr().out
    assert main(["results", "list", str(path), "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["results"] == []


def test_export_writes_the_bytes_of_the_first_export(exported, tmp_path, capsys) -> None:
    path, _, first = exported
    before, folder = _bytes(path), tmp_path / "again" / "new"
    assert main(["results", "export", str(path), "1", "-o", str(folder)]) == 0
    assert "does not hold the figure files" in capsys.readouterr().out
    written, original = _files(folder), _files(first)
    (stored,) = snap.read_result_snapshots(path)
    tables = {f.file for f in stored.tables.values()}
    assert set(written) == {*tables, "result-1.json"}
    assert {name: written[name] for name in tables} == {name: original[name] for name in tables}
    assert written["result-1.json"] == stored.document.encode()

    argv = ["results", "export", str(path), "1", "-o"]
    assert main([*argv, str(folder)]) == 2
    assert "is there already; nothing was written" in capsys.readouterr().err
    assert _files(folder) == written
    assert main([*argv, str(tmp_path / "json"), "--json"]) == 0
    record = str(tmp_path / "json" / "result-1.json")
    assert json.loads(capsys.readouterr().out)["record"] == record
    assert _bytes(path) == before


def test_a_write_that_fails_leaves_no_folder(exported, tmp_path, monkeypatch, capsys) -> None:
    path, _, _ = exported
    text = snap.ResultSnapshot.table

    def table(self, name):
        (tmp_path / "out").mkdir(exist_ok=True)  # another program makes it now
        return text(self, name)

    argv = ["results", "export", str(path), "1", "-o", str(tmp_path / "out")]
    with monkeypatch.context() as m:
        m.setattr(snap.ResultSnapshot, "table", table)
        assert main(argv) == 1
    assert (tmp_path / "out").is_dir()
    (tmp_path / "out").rmdir()

    opened = Path.open

    def refuse_the_record(self, *args, **kwargs):
        if self.name == "result-1.json":
            raise OSError("no space left")
        return opened(self, *args, **kwargs)

    with monkeypatch.context() as m:
        m.setattr(Path, "open", refuse_the_record)
        assert main(argv) == 1
    assert "no space left" in capsys.readouterr().err
    assert not (tmp_path / "out").exists()


def test_a_copy_without_the_tables_says_so_and_writes_nothing(exported, tmp_path, capsys) -> None:
    path, keys, _ = exported
    copy = tmp_path / "copy.tether"
    export_subset_tether(Project.open(path), copy, molecule_keys=keys[:2], curator_alias="c")
    assert main(["results", "list", str(copy)]) == 0
    assert main(["results", "export", str(copy), "1", "-o", str(tmp_path / "none")]) == 1
    assert "molecules that this copy of the project does not have" in capsys.readouterr().err
    assert not (tmp_path / "none").exists()


@pytest.mark.parametrize(
    "name", ["../x.csv", "a/b.csv", "a\\b.csv", "C:x.csv", "", "..", "a\nb.csv"]
)
def test_a_file_name_of_a_project_cannot_leave_the_folder(name) -> None:
    assert not service._is_plain(name)
    assert service._is_plain("fig 1.v2_µ.data.csv")


def test_a_stored_file_name_with_a_folder_is_not_exported(
    exported, tmp_path, monkeypatch, capsys
) -> None:
    path, _, _ = exported
    (stored,) = snap.read_result_snapshots(path)
    data = dataclasses.replace(stored.tables["data"], file="../data.csv")
    damaged = dataclasses.replace(stored, tables={"data": data})
    monkeypatch.setattr(snap, "read_result_snapshots", lambda _path: (damaged,))
    assert main(["results", "export", str(path), "1", "-o", str(tmp_path / "out")]) == 1
    assert "has a file name with a folder" in capsys.readouterr().err
    assert not (tmp_path / "out").exists()
    assert not (tmp_path / "data.csv").exists()


def test_a_recipe_exports_a_result_and_does_not_write_the_project(exported, tmp_path) -> None:
    path, _, first = exported
    before = _bytes(path)
    fields = {"project": str(path), "result": 1, "output": str(tmp_path / "out")}
    steps = [{"command": "results export", "version": 1, "fields": fields}]
    file = tmp_path / "r.json"
    file.write_text(json.dumps({"format": "tether-recipe", "version": 1, "steps": steps}))
    assert not recipe.run_recipe(recipe.read_recipe(file)).failed
    assert {"result-1.json"} == _files(tmp_path / "out").keys() - _files(first).keys()
    assert _bytes(path) == before


def test_the_results_stage_of_the_status(exported, tmp_path, capsys) -> None:
    path, keys, _ = exported

    def stage() -> tuple[str, str]:
        found = rd.read_project_readiness(path).stage("results")
        return found.state.value, found.detail

    assert stage() == ("ready", "1 result")
    _freeze_fewer(path, keys)
    assert stage() == ("stale", "1 result")
    assert rd.read_project_readiness(path).next_step.stage != "results"
    (one,) = sets.read_analysis_sets(path).values()
    with _locked(Project.open(path)) as project:
        new = sets.read_analysis_set_versions(path, one.set_id)[-1]
        other = _composition(project, new, plot="population_cross_correlation")
        _export(project, other, tmp_path / "second")
    # One current result is enough. The stale one stays in the list of stale records.
    assert stage() == ("ready", "2 results, 1 stale")
    assert [s.stage for s in rd.read_project_readiness(path).stale] == ["results"]

    empty = _store(tmp_path / "day2", "two")[0].path
    readiness = rd.read_project_readiness(empty)
    assert readiness.stage("results").state is rd.StageState.NOT_STARTED
    assert main(["status", "--require", "results", str(empty)]) == 3
    assert "results is not started" in capsys.readouterr().err


# --- a result is compared with the data as it is now (#2657) ------------------------------------


def _said(path: Path, capsys, number: int = 1) -> tuple[str | None, list[str]]:
    """Return why result ``number`` is stale and what was not compared, as each command says it."""
    before = _bytes(path)

    def read(*argv: str) -> str:
        assert main([*argv, str(path)] if argv[0] == "status" else [*argv]) == 0
        return capsys.readouterr().out

    listed = json.loads(read("results", "list", str(path), "--json"))["results"][number - 1]
    shown = json.loads(read("results", "show", str(path), str(number), "--json"))
    stale, unread = listed["stale"], listed["not_checked"]
    assert (shown["stale"], shown["not_checked"]) == (stale, unread)
    for line in (
        read("results", "list", str(path)).splitlines()[number - 1],
        read("results", "show", str(path), str(number)).splitlines()[0],
    ):
        assert (f"STALE: {stale}" in line) if stale else ("STALE" not in line)
        assert all(why in line for why in unread) and ("not checked" in line) == bool(unread)

    status = json.loads(read("status", "--json"))
    text = read("status")
    item = f"Result snapshot {listed['snapshot_id']}/v{number}"
    reasons = {s["item"]: s["reason"] for s in status["stale"] if s["stage"] == "results"}
    assert reasons.get(item) == stale
    assert (f"    {item}: {stale}\n" in text) == bool(stale)
    notes = {s["item"]: s["reason"] for s in status["not_checked"]}
    assert notes.get(item) == ("; ".join(unread) or None)
    assert ("  not checked: " in text) == bool(unread)
    assert _bytes(path) == before
    return stale, unread


def _listed(path: Path, capsys) -> list[str]:
    assert main(["results", "list", str(path)]) == 0
    return capsys.readouterr().out.splitlines()


def _results_ready(path: Path, capsys) -> bool:
    code = main(["status", "--require", "results", str(path)])
    capsys.readouterr()
    assert code in (0, 3)
    return code == 0


def test_a_window_edit_makes_the_result_stale_until_it_is_undone(exported, capsys) -> None:
    path, _, _ = exported
    (stored,) = snap.read_result_snapshots(path)
    with h5py.File(path, "r") as f:
        window = tuple(f["molecules"]["table"]["analysis_window"][0])
    assert _said(path, capsys) == (None, [])
    _edit(path, "molecules", analysis_window=[(2, 6)])
    assert _said(path, capsys) == (
        "the data changed after version 1 of the analysis set was frozen: "
        "this project: the window of 1 molecule(s) changed",
        [],
    )
    assert not _results_ready(path, capsys)
    # No stored version or snapshot changed, and no mark was written.
    assert snap.read_result_snapshots(path) == [stored]
    _edit(path, "molecules", analysis_window=[window])
    assert _said(path, capsys) == (None, [])
    assert _results_ready(path, capsys)


def test_only_a_label_that_changes_the_set_makes_the_result_stale(exported, capsys) -> None:
    path, keys, _ = exported
    accept(path, keys[0])  # the filter of the set takes an undecided and an accepted molecule
    assert _said(path, capsys) == (None, [])
    reject(path, keys[0])
    stale, unread = _said(path, capsys)
    assert stale.endswith(": this project: 1 molecule(s) left the set")
    assert unread == []
    assert not _results_ready(path, capsys)
    accept(path, keys[0])
    assert _said(path, capsys) == (None, [])


def test_a_result_of_a_stale_fit_is_stale_and_names_the_fit(tmp_path, capsys) -> None:
    project, keys = _store(tmp_path / "day1", "one")
    with _locked(project):
        version = _frozen(project, _definition(keys[1:]))  # the first molecule is in the fit only
        _export(project, _composition(project, version), tmp_path / "no_fit")
        drawn = _composition(project, version, plot=TDP, model_name=MODEL)
        _export(project, drawn, tmp_path / "fit")
    path = project.path
    assert _said(path, capsys, 2) == (None, [])
    _edit(path, "molecules", analysis_window=[(2, 6)])
    assert _said(path, capsys, 1) == (None, [])
    assert _said(path, capsys, 2) == (
        f"the fit {MODEL} is stale: 1 of 4 molecule(s) changed since the fit",
        [],
    )
    stage = rd.read_project_readiness(path).stage("results")
    assert (stage.state.value, stage.detail) == ("ready", "2 results, 1 stale")
    _edit(path, "molecules", analysis_window=[(0, 0)])
    assert _said(path, capsys, 2) == (None, [])

    # A project of an earlier Tether can have a fit that was replaced or removed with no mark.
    with _locked(Project.open(path)) as project:
        _refit(project, model_type="another")
    # A stored mark counts as before, and the status also names the fit that changed.
    assert snap.read_result_snapshot(path, 2).stale.edge == 25
    assert "STALE: The active fit changes or goes stale" in _listed(path, capsys)[1]
    with h5py.File(path, "r+") as f:
        del f["settings/stale_marks"]
    assert _said(path, capsys, 2) == (f"the fit {MODEL} was replaced", [])
    with h5py.File(path, "r+") as f:
        del f["idealization"][MODEL]
    assert _said(path, capsys, 2) == (f"the fit {MODEL} is not there any more", [])


def test_a_linked_project_is_compared_or_named_as_not_checked(tmp_path, capsys) -> None:
    project, keys = _store(tmp_path / "day1", "one")
    with _locked(project):
        other, version = _linked(project, keys, tmp_path)
        drawn = _composition(other, version, plot=TDP, model_name=MODEL)
        _export(project, drawn, tmp_path / "out")
    path = project.path
    assert _said(path, capsys) == (None, [])
    with h5py.File(other.path, "r+") as f:  # a fit with a missing part was not removed
        nstates = f["idealization"][MODEL].attrs.pop("nstates")
    stale, (unread,) = _said(path, capsys)
    assert (stale, unread.startswith("two.tether cannot be read (")) == (None, True)
    assert _results_ready(path, capsys)
    with h5py.File(other.path, "r+") as f:
        f["idealization"][MODEL].attrs["nstates"] = nstates
    _edit(other.path, "molecules", analysis_window=[(2, 6)])
    stale, unread = _said(path, capsys)
    assert unread == []
    assert "two.tether: the window of 1 molecule(s) changed" in stale
    assert f"the fit {MODEL} of two.tether is stale: 1 of 4 molecule(s) changed" in stale

    away = other.path.with_name("away.tether")
    other.path.rename(away)
    gone = "two.tether is not at its stored path; link the project again"
    assert _said(path, capsys) == (None, [gone])
    assert _results_ready(path, capsys)
    _edit(path, "molecules", analysis_window=[(1, 7)])  # the rest is still compared
    stale, unread = _said(path, capsys)
    assert stale.endswith("frozen: this project: the window of 1 molecule(s) changed")
    assert unread == [gone]

    other.path.write_bytes(b"not a project")
    _, (unread,) = _said(path, capsys)
    assert unread.startswith("two.tether cannot be read (")
    other.path.write_bytes(away.read_bytes())
    with h5py.File(other.path, "r+") as f:  # the linked project, with a damaged layout
        del f["molecules"]
    _, unread = _said(path, capsys)
    assert unread
    assert all(why.startswith("two.tether cannot be read (") for why in unread)


def test_the_active_fit_of_a_scan_is_compared_in_each_project(
    sidecar,  # noqa: F811
    tmp_path,
    capsys,
) -> None:
    project, keys = _store(tmp_path / "day1", "one")
    path, name = project.path, "scan_candidates/all_vbconhmm_K2"
    with _locked(project):
        other, version = _linked(project, keys, tmp_path)
    scan_service.run(_request(path, nstates=(2,)))
    chosen = {"candidate": "all_vbconhmm_K2", "by": "A", "report": str(tmp_path / "fits.json")}
    compare.select(compare.SelectFitRequest(project=str(path), analysis_set="WT", **chosen))
    with _locked(Project.open(path)) as project:
        drawn = _composition(project, version, plot=TDP, model_name=name)
        _export(project, drawn, tmp_path / "out")
    assert _said(path, capsys) == (None, [])
    _edit(path, "molecules", analysis_window=[(2, 6)])
    _edit(other.path, "molecules", analysis_window=[(2, 6)])
    mine, theirs = (f"{p}: 1 of 4 molecule(s) changed" for p in ("this project", "two.tether"))
    stale, unread = _said(path, capsys)
    assert f"the fit {name} is stale: {mine} since the fit; {theirs} since the fit" in stale
    assert unread == []

    # A linked project with a damaged layout does not hide the change in this one.
    with h5py.File(other.path, "r+") as f:
        del f["molecules"]
    stale, unread = _said(path, capsys)
    assert f"the fit {name} is stale: {mine} since the fit" in stale
    assert unread
    assert all(why.startswith("two.tether cannot be read (") for why in unread)


def test_a_linked_scan_fit_is_stale_when_its_own_set_has_a_later_version(
    sidecar,  # noqa: F811
    tmp_path,
    capsys,
) -> None:
    project, keys = _store(tmp_path / "day1", "one")
    path, name = project.path, "scan_candidates/all_vbconhmm_K2"
    with _locked(project):
        other, version = _linked(project, keys, tmp_path)
    theirs = next(k for ref, k in version.definition.members.items() if ref != sets.OWNER)
    with _locked(other):
        own = _frozen(other, _definition(list(theirs)))
    scan_service.run(_request(other.path, nstates=(2,)))
    chosen = {"candidate": "all_vbconhmm_K2", "by": "A", "report": str(tmp_path / "fits.json")}
    compare.select(compare.SelectFitRequest(project=str(other.path), analysis_set="WT", **chosen))
    with _locked(Project.open(path)) as project:
        drawn = _composition(Project.open(other.path), version, plot=TDP, model_name=name)
        _export(project, drawn, tmp_path / "out")
    assert _said(path, capsys) == (None, [])

    # Only the definition changes, so each molecule of the fit is still the one that it read.
    with _locked(Project.open(other.path)) as other:
        changed = dataclasses.replace(own.definition, kinetic=False)
        sets.save_analysis_set(other, changed, ME, set_id=own.set_id)
        sets.freeze_analysis_set(other, own.set_id, ME)
    assert _said(path, capsys) == (
        f"the fit {name} of two.tether is stale: its analysis set has version 2, not 1",
        [],
    )

    # A damaged version in the linked project does not hide a molecule that changed.
    with h5py.File(other.path, "r+") as f:
        rows = f["settings/analysis_set_versions"]
        row = rows[0]
        row["document_sha256"] = b"0" * 64
        rows[0] = row
    _edit(other.path, "molecules", analysis_window=[(2, 6)])
    stale, (unread,) = _said(path, capsys)
    assert "of two.tether is stale: two.tether: 1 of 4 molecule(s) changed since the fit" in stale
    assert unread.startswith(f"the analysis set of the fit {name} cannot be read (")


def test_a_damaged_result_does_not_stop_the_status(exported, capsys) -> None:
    path, _, _ = exported
    with h5py.File(path, "r+") as f:
        rows = f["settings/analysis_set_versions"]
        row = rows[0]
        row["document_sha256"] = b"0" * 64
        rows[0] = row
    readiness = rd.read_project_readiness(path)
    (note,) = readiness.not_checked
    # The stage of the analysis sets names the damaged version too (#2715).
    assert [i.reason for i in readiness.stale if i.stage == "analysis_sets"] == [note.reason]
    assert "version 1 of the analysis set 'WT' does not match its SHA-256" in note.reason
    (line,) = _listed(path, capsys)
    assert line.endswith(f", not checked: {note.reason}")
    assert "STALE" not in line
    with h5py.File(path, "r+") as f:
        rows = f["settings/result_snapshots"]
        row = rows[0]
        row["document_sha256"] = b"0" * 64
        rows[0] = row
    readiness = rd.read_project_readiness(path)
    assert "result snapshot 1 does not match its SHA-256" in readiness.not_checked[0].reason
    assert readiness.stage("results").detail == "1 result"
