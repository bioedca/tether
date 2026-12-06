# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""The Deep-LASI import through [`tether.services.deeplasi`][], below the GUI (#1504).

``tests/test_deeplasi_executor.py`` runs whole wizard plans through the application's
executor, which calls this service; these tests call the service directly on the same
committed UCKOPSB fixtures.
"""

from __future__ import annotations

from pathlib import Path

import pytest

pytest.importorskip("h5py")
pytest.importorskip("tifffile")

from test_deeplasi_executor import _MAT, _SMD4, _TDAT, _fileset, _write_movie  # noqa: E402, PLC2701
from tether.io.deeplasi import read_deeplasi_mat  # noqa: E402
from tether.io.intake import discover_acquisitions as core_discover  # noqa: E402
from tether.services import deeplasi  # noqa: E402


def test_discovery_is_the_intake_scan(tmp_path: Path) -> None:
    stem = "Bla_UCKOPSB_T-box_35pM_tRNA_600nM_010"
    for suffix in (".tif", ".mat", ".tdat"):
        (tmp_path / f"{stem}{suffix}").write_bytes(b"")  # discovery reads names only

    found = deeplasi.discover_acquisitions(tmp_path)

    assert found == core_discover(tmp_path)
    (acquisition,) = found.acquisitions
    assert acquisition.movie is not None and acquisition.mat is not None


def test_reconstruct_writes_a_project_from_the_movie_and_the_mat(tmp_path: Path) -> None:
    export = read_deeplasi_mat(_MAT)
    movie = _write_movie(tmp_path / "mov.tif", export.n_frames)

    done = deeplasi.reconstruct_acquisition(
        _fileset(movie=movie, mat=_MAT, tdat=_TDAT, smd=_SMD4),
        tmp_path / "recon.tether",
        coordinate_source="tdat",
        categories=("dynamic", "static"),
    )

    assert (tmp_path / "recon.tether").is_file()
    assert done.summary.n_molecules == export.n_molecules
    # The committed .tdat spans more molecules than the export traces: the .mat is used.
    assert done.coordinate_source == "mat"
    assert any("not yet supported" in w for w in done.warnings)


def test_each_import_names_the_acquisition_it_cannot_run(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="'recon010' cannot reconstruct"):
        deeplasi.reconstruct_acquisition(
            _fileset(mat=_MAT), tmp_path / "a.tether", coordinate_source="mat"
        )
    with pytest.raises(ValueError, match="'recon010' cannot import analysis-only"):
        deeplasi.import_analysis_only(_fileset(mat=_MAT), tmp_path / "b.tether")
    assert not list(tmp_path.glob("*.tether"))


def test_analysis_only_imports_the_smd(tmp_path: Path) -> None:
    summary = deeplasi.import_analysis_only(_fileset(smd=_SMD4), tmp_path / "ao.tether")
    assert (tmp_path / "ao.tether").is_file()
    assert summary.n_molecules == 4


def test_append_adds_a_movie_and_refuses_the_same_movie_twice(tmp_path: Path) -> None:
    export = read_deeplasi_mat(_MAT)
    project = tmp_path / "pooled.tether"
    first = _write_movie(tmp_path / "a.tif", export.n_frames)
    second = _write_movie(tmp_path / "b.tif", export.n_frames, value=1)
    deeplasi.reconstruct_acquisition(
        _fileset("a", movie=first, mat=_MAT), project, coordinate_source="mat"
    )

    done = deeplasi.append_acquisition(
        _fileset("b", movie=second, mat=_MAT, tdat=_TDAT), project, coordinate_source="tdat"
    )

    assert done.summary.output_path == project
    assert done.coordinate_source == "mat"  # the .tdat fallback, as for a new project
    assert any("not yet supported" in w for w in done.warnings)
    held = project.read_bytes()
    with pytest.raises(ValueError, match="a movie is appended once"):
        deeplasi.append_acquisition(
            _fileset("b-again", movie=second, mat=_MAT), project, coordinate_source="mat"
        )
    assert project.read_bytes() == held
