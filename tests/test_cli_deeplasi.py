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
        assert _keys(tmp_path / "cli" / project.name) == _keys(project)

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
    calls: list[tuple[str, str, Path]] = []
    for name in ("reconstruct_acquisition", "append_acquisition", "import_analysis_only"):
        real = getattr(deeplasi, name)

        def recording(fileset, target, *args, _name=name, _real=real, **kwargs):
            calls.append((_name, fileset.key, target))
            return _real(fileset, target, *args, **kwargs)

        monkeypatch.setattr(deeplasi, name, recording)

    assert main(["deeplasi-import", str(folder), "-o", str(out)]) == 0
    assert calls == [
        ("reconstruct_acquisition", f"{_STEM}_010", out),
        ("append_acquisition", f"{_STEM}_011", out),
        ("import_analysis_only", f"{_STEM}_012", tmp_path / f"{_STEM}_012.tether"),
    ]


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
