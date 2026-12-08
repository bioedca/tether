# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""``tether deeplasi-import``: a project from a folder of Deep-LASI files (#1704).

The route builds a ``deeplasi-import`` request and runs it through the registry, which
discovers the acquisitions with [`tether.services.deeplasi.discover_acquisitions`][] and
imports each with the import functions of the same module, the functions the application's
wizard runs. The tests below pin that the plan is the wizard's default plan, that the
projects are those the wizard's executor writes for it in its one-project layout, and each
refusal before a write. They use the committed UCKOPSB fixtures of
``tests/test_deeplasi_executor.py`` with a tiny stand-in movie.
"""

from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest

pytest.importorskip("h5py")
pytest.importorskip("tifffile")

from test_deeplasi_executor import _MAT, _SMD4, _TDAT, _TXT, _write_movie  # noqa: E402, PLC2701
from tether.cli import main  # noqa: E402
from tether.gui.deeplasi_executor import execute_plan  # noqa: E402
from tether.gui.deeplasi_wizard import DeepLasiWizard, ProjectLayout, plan_discovery  # noqa: E402
from tether.imaging.extract import read_molecules  # noqa: E402
from tether.io.deeplasi import read_deeplasi_mat  # noqa: E402
from tether.services import deeplasi  # noqa: E402
from tether.services.base import RequestRefused  # noqa: E402

_STEM = "Bla_UCKOPSB_T-box_35pM_tRNA_600nM"


def _folder(tmp_path: Path, *, blocked: bool = True, analysis_only: bool = True) -> Path:
    """Two acquisitions to reconstruct, one analysis-only and one that neither import takes."""
    folder = tmp_path / "deeplasi"
    folder.mkdir()
    n_frames = read_deeplasi_mat(_MAT).n_frames
    for index, value in (("010", 0), ("011", 1)):
        _write_movie(folder / f"{_STEM}_{index}.tif", n_frames, value=value)
        shutil.copy(_MAT, folder / f"DeepLASI_MAT_export_{_STEM}_{index}.mat")
    shutil.copy(_TDAT, folder / f"DeepLASI_DATA_{_STEM}_010.tif2025-07-21_00-00.tdat")
    shutil.copy(_SMD4, folder / f"{_STEM}_010.hdf5")
    if analysis_only:
        shutil.copy(_TXT, folder / f"DeepLASI_MAT_export_{_STEM}_012-donc-accc-w.txt")
    if blocked:
        _write_movie(folder / f"{_STEM}_013.tif", n_frames, value=3)
    return folder


def _keys(project: Path) -> list[str]:
    return sorted(
        k.decode() if isinstance(k, bytes) else str(k)
        for k in read_molecules(project)["molecule_key"]
    )


#: Identifiers that a project draws at random, so two imports of one file differ in them.
_RANDOM_IDS = frozenset({"molecule_id", "movie_id", "condition_id", "condition_id_provisional"})


def _content(project: Path) -> dict[str, dict[str, object]]:
    """Each molecule of ``project`` by key: its fields but the random ids, and its arrays."""
    import h5py  # noqa: PLC0415

    with h5py.File(project, "r") as store:
        table = store["molecules/table"][()]
        arrays = {
            f"{group}/{name}": store[group][name][()]
            for group in ("traces", "patches")
            if group in store
            for name in store[group]
        }
        movies = sorted(
            (row["sha256"], int(row["n_frames"]), int(row["height"]), int(row["width"]))
            for row in store["movies/table"][()]
        )
    content: dict[str, dict[str, object]] = {"movies": {"rows": repr(movies)}}
    for index, row in enumerate(table):
        fields: dict[str, object] = {
            name: repr(row[name].tolist() if hasattr(row[name], "tolist") else row[name])
            for name in table.dtype.names
            if name not in _RANDOM_IDS
        }
        fields.update({name: values[index].tobytes() for name, values in arrays.items()})
        content[row["molecule_key"].decode()] = fields
    return content


def test_the_plan_is_the_wizard_default_plan(tmp_path: Path) -> None:
    discovery = deeplasi.discover_acquisitions(_folder(tmp_path))

    assert [deeplasi.default_mode(a) for a in discovery.acquisitions] == [
        planned.mode.value for planned in plan_discovery(discovery)
    ]
    assert [deeplasi.default_mode(a) for a in discovery.acquisitions] == [
        deeplasi.RECONSTRUCT,
        deeplasi.RECONSTRUCT,
        deeplasi.ANALYSIS_ONLY,
        deeplasi.SKIP,
    ]


def test_import_writes_what_the_wizard_executor_writes(tmp_path: Path, capsys) -> None:
    folder = _folder(tmp_path)
    out = tmp_path / "cli" / "run.tether"

    assert main(["deeplasi-import", str(folder), "-o", str(out)]) == 0

    wizard = DeepLasiWizard.from_directory(folder)
    wizard.set_layout(ProjectLayout.ONE_PROJECT)
    wizard.set_project_name("run.tether")
    report = execute_plan(wizard.finalize(), tmp_path / "app")
    assert report.ok
    assert sorted(p.name for p in report.projects) == sorted(
        p.name for p in (tmp_path / "cli").glob("*.tether")
    )
    for project in report.projects:
        assert _content(tmp_path / "cli" / project.name) == _content(project)

    lines = capsys.readouterr().out.splitlines()
    assert lines[0] == f"{folder}: 3 acquisition(s) imported, 0 failed, 1 skipped"
    assert f"  {_STEM}_010: reconstructed into {out}" in "\n".join(lines)
    assert any(line.startswith(f"  {_STEM}_011: appended to {out}") for line in lines)
    assert any(
        line.startswith(f"  {_STEM}_012: imported analysis-only into {out.parent}")
        for line in lines
    )
    assert any(line.startswith(f"  {_STEM}_013: skipped: has movie but") for line in lines)


def test_import_calls_the_service_functions(tmp_path: Path, monkeypatch) -> None:
    folder = _folder(tmp_path, blocked=False)
    out = tmp_path / "run.tether"
    calls: list[tuple[str, str, Path, str | None]] = []
    for name in ("reconstruct_acquisition", "append_acquisition", "import_analysis_only"):
        real = getattr(deeplasi, name)

        def recording(fileset, target, *args, _name=name, _real=real, **kwargs):
            calls.append((_name, fileset.key, target, kwargs.get("coordinate_source")))
            return _real(fileset, target, *args, **kwargs)

        monkeypatch.setattr(deeplasi, name, recording)

    assert main(["deeplasi-import", str(folder), "-o", str(out)]) == 0
    assert calls == [
        ("reconstruct_acquisition", f"{_STEM}_010", out, "tdat"),
        ("append_acquisition", f"{_STEM}_011", out, "mat"),
        ("import_analysis_only", f"{_STEM}_012", tmp_path / f"{_STEM}_012.tether", None),
    ]
    wizard = {
        planned.key: planned.coordinate_source
        for planned in plan_discovery(deeplasi.discover_acquisitions(folder))
        if planned.coordinate_source
    }
    assert {key: source for _, key, _, source in calls if source} == wizard


def test_a_failed_acquisition_is_reported_and_the_rest_imported(tmp_path: Path, capsys) -> None:
    folder = _folder(tmp_path, blocked=False, analysis_only=False)
    (folder / f"DeepLASI_MAT_export_{_STEM}_010.mat").write_bytes(b"not a mat file")
    out = tmp_path / "run.tether"

    assert main(["deeplasi-import", str(folder), "-o", str(out)]) == 1

    captured = capsys.readouterr()
    assert f"  {_STEM}_010: failed: " in captured.out
    assert f"  {_STEM}_011: reconstructed into {out}" in captured.out  # it creates the project
    assert "1 acquisition(s) failed to import" in captured.err
    assert len(_keys(out)) == read_deeplasi_mat(_MAT).n_molecules


def test_a_project_replaced_between_acquisitions_takes_no_append(
    tmp_path: Path, capsys, monkeypatch
) -> None:
    # #1777: each append takes the writer lock again, so another writer may replace the
    # project between two acquisitions; the run refuses to append to the replacement.
    from tether.project import lock  # noqa: PLC0415

    folder = _folder(tmp_path, blocked=False, analysis_only=False)
    out = tmp_path / "run.tether"
    replacement = tmp_path / "replacement.tether"
    other = deeplasi.discover_acquisitions(folder).acquisitions[0]
    deeplasi.reconstruct_acquisition(other, replacement, coordinate_source="mat")
    expected = replacement.read_bytes()
    real_append = deeplasi.append_acquisition

    def replace_then_append(fileset, target, **kwargs):
        with lock.publish_lock(target) as guard:
            guard()
            replacement.replace(target)
        return real_append(fileset, target, **kwargs)

    monkeypatch.setattr(deeplasi, "append_acquisition", replace_then_append)

    assert main(["deeplasi-import", str(folder), "-o", str(out)]) == 1

    captured = capsys.readouterr()
    assert f"  {_STEM}_010: reconstructed into {out}" in captured.out
    assert f"  {_STEM}_011: failed: ProjectReplacedError: {out} was replaced" in captured.out
    assert "1 acquisition(s) failed to import" in captured.err
    assert out.read_bytes() == expected  # the replacement took no acquisition


def test_a_project_that_exists_is_refused_unless_overwrite(tmp_path: Path, capsys) -> None:
    folder = _folder(tmp_path, blocked=False, analysis_only=False)
    out = tmp_path / "run.tether"
    out.write_bytes(b"held")

    assert main(["deeplasi-import", str(folder), "-o", str(out)]) == 2
    assert "exists; pass overwrite" in capsys.readouterr().err
    assert out.read_bytes() == b"held"

    assert main(["deeplasi-import", str(folder), "-o", str(out), "--overwrite"]) == 0
    assert len(_keys(out)) == 2 * read_deeplasi_mat(_MAT).n_molecules


@pytest.mark.parametrize(
    ("make", "message"),
    [
        (lambda tmp: tmp / "missing", "cannot read the folder"),
        (lambda tmp: _empty(tmp), "has no Deep-LASI acquisition with a movie and a .mat"),
    ],
)
def test_a_folder_with_nothing_to_import_is_refused(tmp_path: Path, capsys, make, message) -> None:
    out = tmp_path / "run.tether"

    assert main(["deeplasi-import", str(make(tmp_path)), "-o", str(out)]) == 2
    assert message in capsys.readouterr().err
    assert not out.exists()


def _empty(tmp_path: Path) -> Path:
    folder = tmp_path / "only-a-movie"
    folder.mkdir()
    _write_movie(folder / f"{_STEM}_010.tif", 4)
    return folder


def test_an_analysis_only_acquisition_may_not_write_the_project(tmp_path: Path, capsys) -> None:
    folder = _folder(tmp_path, blocked=False)
    out = tmp_path / f"{_STEM}_012.tether"

    assert main(["deeplasi-import", str(folder), "-o", str(out)]) == 2
    assert f"the analysis-only acquisition {_STEM}_012 writes" in capsys.readouterr().err
    assert not list(tmp_path.glob("*.tether"))


def test_analysis_only_names_that_differ_only_in_case_are_refused(tmp_path: Path, capsys) -> None:
    folder = tmp_path / "deeplasi"
    for day, stem in (("day1", "Sample_tRNA_600nM"), ("day2", "sample_tRNA_600nM")):
        (folder / day).mkdir(parents=True)
        shutil.copy(_TXT, folder / day / f"DeepLASI_MAT_export_{stem}_010-donc-accc-w.txt")
    out = tmp_path / "run.tether"

    assert main(["deeplasi-import", str(folder), "-o", str(out), "--recursive"]) == 2
    assert "differs only in case" in capsys.readouterr().err
    assert not list(tmp_path.glob("*.tether"))


def test_a_recipe_resumes_after_an_analysis_only_import(tmp_path: Path, capsys) -> None:
    folder = _folder(tmp_path, blocked=False)
    for movie in folder.glob("*.tif"):  # no movie: every acquisition is analysis-only
        movie.unlink()
    steps = [
        {"command": "deeplasi-import", "version": 1, "fields": fields}
        for fields in (
            {"folder": "deeplasi", "output": "run.tether"},
            {"folder": "missing", "output": "b.tether"},
        )
    ]
    recipe = tmp_path / "recipe.json"
    recipe.write_text(
        json.dumps({"format": "tether-recipe", "version": 1, "steps": steps}), encoding="utf-8"
    )

    assert main(["run", str(recipe)]) != 0
    written = sorted(p.name for p in tmp_path.glob("*.tether"))
    assert written and "run.tether" not in written  # the step never writes its output
    capsys.readouterr()

    assert main(["run", str(recipe), "--resume"]) != 0
    captured = capsys.readouterr()
    assert "exists; pass overwrite" not in captured.out + captured.err  # step 1 is not run again
    assert "cannot read the folder" in captured.out + captured.err  # step 2 is run again


def test_a_folder_as_the_output_is_refused(tmp_path: Path, capsys) -> None:
    folder = _folder(tmp_path, blocked=False, analysis_only=False)
    out = tmp_path / "out"
    out.mkdir()

    assert main(["deeplasi-import", str(folder), "-o", str(out)]) == 2
    assert "is a folder; give the project file to write" in capsys.readouterr().err
    assert not list(out.iterdir())


def test_an_output_folder_that_cannot_be_made_fails_with_1(tmp_path: Path, capsys) -> None:
    folder = _folder(tmp_path, blocked=False, analysis_only=False)
    blocker = tmp_path / "blocker"
    blocker.write_text("a file where the folder should be", encoding="utf-8")

    assert main(["deeplasi-import", str(folder), "-o", str(blocker / "run.tether")]) == 1
    assert "cannot make the folder of" in capsys.readouterr().err


def test_each_import_function_refuses_a_set_it_cannot_take(tmp_path: Path) -> None:
    by_key = {a.key: a for a in deeplasi.discover_acquisitions(_folder(tmp_path)).acquisitions}

    with pytest.raises(ValueError, match="cannot reconstruct: needs a movie and a .mat"):
        deeplasi.reconstruct_acquisition(
            by_key[f"{_STEM}_012"], tmp_path / "a.tether", coordinate_source="mat"
        )
    with pytest.raises(ValueError, match="no SMD or .txt intensity source"):
        deeplasi.import_analysis_only(by_key[f"{_STEM}_013"], tmp_path / "b.tether")
    assert not list(tmp_path.glob("*.tether"))


def test_a_conflict_copy_of_a_written_project_is_named_escaped(
    tmp_path: Path, capsys, monkeypatch
) -> None:
    from tether.project import lock  # noqa: PLC0415

    folder = _folder(tmp_path, blocked=False, analysis_only=False)
    out = tmp_path / "run.tether"
    monkeypatch.setattr(lock, "conflict_copies", lambda p: [Path(p).with_name("r-\x1b[2J.tether")])

    assert main(["deeplasi-import", str(folder), "-o", str(out)]) == 0
    err = capsys.readouterr().err
    assert "\x1b" not in err
    assert err.count("conflict copy beside run.tether") == 1  # once for the one project
    assert "r-\\x1b[2J.tether" in err


def _recipe(tmp_path: Path, **fields: object) -> Path:
    """A recipe of one ``deeplasi-import`` step from ``deeplasi`` into ``run.tether``."""
    step = {
        "command": "deeplasi-import",
        "version": 1,
        "fields": {"folder": "deeplasi", "output": "run.tether", **fields},
    }
    recipe = tmp_path / "recipe.json"
    recipe.write_text(
        json.dumps({"format": "tether-recipe", "version": 1, "steps": [step]}), encoding="utf-8"
    )
    return recipe


def _movie_ids(project: Path) -> dict[str, str]:
    """Each movie of ``project`` by content hash: its id, drawn at random when written."""
    import h5py  # noqa: PLC0415

    with h5py.File(project, "r") as store:
        return {
            row["sha256"].decode(): row["movie_id"].decode() for row in store["movies/table"][()]
        }


@pytest.mark.parametrize("overwrite", [False, True])
def test_a_resumed_recipe_imports_only_the_failed_acquisition(
    tmp_path: Path, capsys, overwrite: bool
) -> None:
    # #1778: the step failed on one acquisition and kept the others; --resume imports the
    # missing one and keeps what was imported, rather than refusing or replacing it.
    folder = _folder(tmp_path, blocked=False)
    mat = folder / f"DeepLASI_MAT_export_{_STEM}_010.mat"
    mat.write_bytes(b"not a mat file")
    recipe = _recipe(tmp_path, overwrite=overwrite)
    out = tmp_path / "run.tether"
    analysis_only = tmp_path / f"{_STEM}_012.tether"

    assert main(["run", str(recipe)]) != 0
    first = _movie_ids(out)
    assert len(first) == 1  # 011 went in, 010 failed
    kept = analysis_only.read_bytes()
    capsys.readouterr()

    shutil.copy(_MAT, mat)
    assert main(["run", str(recipe), "--resume"]) == 0

    captured = capsys.readouterr()
    assert "exists; pass overwrite" not in captured.out + captured.err
    resumed = _movie_ids(out)
    assert len(resumed) == 2
    assert first.items() <= resumed.items()  # 011 is the movie the first attempt wrote
    assert len(_keys(out)) == 2 * read_deeplasi_mat(_MAT).n_molecules
    assert analysis_only.read_bytes() == kept


@pytest.mark.parametrize("overwrite", [False, True])
def test_a_step_whose_progress_was_not_recorded_resumes_without_a_write(
    tmp_path: Path, capsys, monkeypatch, overwrite: bool
) -> None:
    # #1778: every acquisition was published, but the checkpoint did not record the step.
    from tether.services import recipe as recipe_module  # noqa: PLC0415

    folder = _folder(tmp_path, blocked=False)
    recipe = _recipe(tmp_path, overwrite=overwrite)
    out = tmp_path / "run.tether"
    real_save = recipe_module._save_checkpoint

    def lose_progress(path, state):
        if state.completed:
            raise OSError("disk full")
        real_save(path, state)

    monkeypatch.setattr(recipe_module, "_save_checkpoint", lose_progress)
    assert main(["run", str(recipe)]) != 0
    assert "cannot record recipe progress" in capsys.readouterr().out
    monkeypatch.setattr(recipe_module, "_save_checkpoint", real_save)
    written = {p: p.read_bytes() for p in tmp_path.glob("*.tether")}
    assert out in written and len(written) == 2

    assert main(["run", str(recipe), "--resume"]) == 0

    captured = capsys.readouterr()
    assert "exists; pass overwrite" not in captured.out + captured.err
    assert {p: p.read_bytes() for p in tmp_path.glob("*.tether")} == written
    request = deeplasi.DeepLasiImportRequest(folder=str(folder), output=str(out))
    result = deeplasi.run_import(request, resume=True)
    assert [(a.ok, a.kept) for a in result.acquisitions] == [(True, True)] * 3
    assert {p: p.read_bytes() for p in tmp_path.glob("*.tether")} == written


def test_a_resumed_step_still_refuses_a_project_it_did_not_write(tmp_path: Path, capsys) -> None:
    # The project at the output holds none of the folder's movies, so it is not this step's.
    folder = _folder(tmp_path, blocked=False, analysis_only=False)
    other = tmp_path / "other"
    other.mkdir()
    _write_movie(other / f"{_STEM}_020.tif", read_deeplasi_mat(_MAT).n_frames, value=7)
    shutil.copy(_MAT, other / f"DeepLASI_MAT_export_{_STEM}_020.mat")
    out = tmp_path / "run.tether"
    (only,) = deeplasi.discover_acquisitions(other).acquisitions
    deeplasi.reconstruct_acquisition(only, out, coordinate_source="mat")
    held = out.read_bytes()

    request = deeplasi.DeepLasiImportRequest(folder=str(folder), output=str(out))
    with pytest.raises(RequestRefused, match="exists; pass overwrite"):
        deeplasi.run_import(request, resume=True)
    assert out.read_bytes() == held


def test_a_kept_reconstruction_fails_when_the_project_is_replaced_meanwhile(
    tmp_path: Path, monkeypatch
) -> None:
    # Another writer replaces the output while a resumed run hashes the movies: the kept
    # acquisitions are read again at their turn, so none is reported kept (#1778, #1777).
    folder = _folder(tmp_path, blocked=False)
    out = tmp_path / "run.tether"
    request = deeplasi.DeepLasiImportRequest(folder=str(folder), output=str(out))
    assert deeplasi.run_import(request).n_failed == 0
    replacement = tmp_path / "replacement.tether"
    other = tmp_path / "other"
    other.mkdir()
    _write_movie(other / f"{_STEM}_020.tif", read_deeplasi_mat(_MAT).n_frames, value=7)
    shutil.copy(_MAT, other / f"DeepLASI_MAT_export_{_STEM}_020.mat")
    (only,) = deeplasi.discover_acquisitions(other).acquisitions
    deeplasi.reconstruct_acquisition(only, replacement, coordinate_source="mat")
    expected = replacement.read_bytes()
    real = deeplasi._already_imported

    def found_then_replaced(plan, output):
        found = real(plan, output)
        replacement.replace(output)
        return found

    monkeypatch.setattr(deeplasi, "_already_imported", found_then_replaced)
    result = deeplasi.run_import(request, resume=True)

    by_key = {a.key: a for a in result.acquisitions}
    for index in ("010", "011"):
        entry = by_key[f"{_STEM}_{index}"]
        assert not entry.ok and not entry.kept
        assert entry.error.startswith(f"ProjectReplacedError: {out} was replaced")
    assert by_key[f"{_STEM}_012"].kept  # its own project is untouched
    assert out.read_bytes() == expected


def test_a_project_with_unreadable_movie_rows_is_replaced_as_without_resume(
    tmp_path: Path,
) -> None:
    import h5py  # noqa: PLC0415
    import numpy as np  # noqa: PLC0415

    folder = _folder(tmp_path, blocked=False, analysis_only=False)
    out = tmp_path / "run.tether"
    with h5py.File(out, "w") as store:  # a movies table with no sha256 or movie_id
        store.create_group("movies").create_dataset(
            "table", data=np.zeros(1, dtype=[("n_frames", "<i8")])
        )
    request = deeplasi.DeepLasiImportRequest(folder=str(folder), output=str(out), overwrite=True)

    result = deeplasi.run_import(request, resume=True)

    assert result.n_failed == 0
    assert not any(a.kept for a in result.acquisitions)
    assert len(_keys(out)) == 2 * read_deeplasi_mat(_MAT).n_molecules
