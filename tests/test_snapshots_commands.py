# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""``tether results``: list, show and export the result snapshots of a project (#944)."""

from __future__ import annotations

import dataclasses
import json
from pathlib import Path

import pytest

pytest.importorskip("h5py")
pytest.importorskip("matplotlib")

import h5py  # noqa: E402

from test_analysis_sets import _definition, _frozen, _store  # noqa: E402, PLC2701
from test_scan import _bytes, _locked  # noqa: E402, PLC2701
from test_snapshots import ME, _composition, _export, _files, _linked  # noqa: E402, PLC2701
from tether.analysis import footer  # noqa: E402
from tether.cli import main  # noqa: E402
from tether.project import Project  # noqa: E402
from tether.project import analysis_sets as sets  # noqa: E402
from tether.project import readiness as rd  # noqa: E402
from tether.project import snapshots as snap  # noqa: E402
from tether.project.export import export_subset_tether  # noqa: E402
from tether.services import recipe  # noqa: E402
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
