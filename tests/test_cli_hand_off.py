# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""``tether hand-off``: the outbound SMD of the standalone-tMAVEN round trip (#1704).

The route builds a ``hand-off`` request and runs it through the registry, which calls
[`tether.services.handoff.hand_off`][], the function of the application's **Hand-off**
menu. These tests pin that it is that function, what it refuses before it writes, and
that a recipe can hold the request.
"""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pytest

pytest.importorskip("h5py")
pytest.importorskip("scipy")

from _analysis_store import build_store_with_channels  # noqa: E402
from tether.cli import main  # noqa: E402
from tether.idealize.smd import read_smd  # noqa: E402
from tether.io.schema import SCHEMA_VERSION  # noqa: E402
from tether.services import handoff  # noqa: E402


def _project(tmp_path: Path, n: int = 3) -> tuple[Path, list[str]]:
    rng = np.random.default_rng(1704)
    donor = rng.uniform(400.0, 800.0, size=(n, 16))
    acceptor = rng.uniform(200.0, 600.0, size=(n, 16))
    project, keys = build_store_with_channels(tmp_path, donor, acceptor)
    return project.path, keys


def test_hand_off_writes_the_smd_the_application_writes(tmp_path: Path, capsys) -> None:
    project, keys = _project(tmp_path)
    before = project.read_bytes()

    assert main(["hand-off", str(project), "-o", str(tmp_path / "cli.hdf5")]) == 0
    handoff.hand_off(project, None, out_path=tmp_path / "app.hdf5")

    cli, app = read_smd(tmp_path / "cli.hdf5"), read_smd(tmp_path / "app.hdf5")
    np.testing.assert_array_equal(cli.raw, app.raw)
    assert list(cli.molecule_keys) == list(app.molecule_keys) == keys
    np.testing.assert_array_equal(cli.pre_list, app.pre_list)
    np.testing.assert_array_equal(cli.classes, app.classes)
    assert project.read_bytes() == before  # the project is read, never written
    out = capsys.readouterr().out
    assert f"cli.hdf5: 3 molecule(s) of {project}, corrected intensities" in out


def test_hand_off_runs_the_service_function(tmp_path: Path, monkeypatch) -> None:
    project, _ = _project(tmp_path)
    seen: dict = {}
    real = handoff.hand_off

    def recording(project_arg, molecule_keys, *, out_path):
        seen.update(project=project_arg, keys=molecule_keys, out=out_path)
        return real(project_arg, molecule_keys, out_path=out_path)

    monkeypatch.setattr(handoff, "hand_off", recording)
    assert main(["hand-off", str(project), "-o", str(tmp_path / "out.hdf5")]) == 0
    assert seen == {"project": project, "keys": None, "out": tmp_path / "out.hdf5"}


def test_hand_off_takes_the_molecules_named_in_their_order(tmp_path: Path) -> None:
    project, keys = _project(tmp_path)
    out = tmp_path / "subset.hdf5"
    argv = ["hand-off", str(project), "-o", str(out), "--molecule", keys[2], "--molecule", keys[0]]

    assert main(argv) == 0
    assert list(read_smd(out).molecule_keys) == [keys[2], keys[0]]


def test_hand_off_refuses_an_unknown_molecule_and_writes_nothing(tmp_path: Path, capsys) -> None:
    project, _ = _project(tmp_path)
    out = tmp_path / "out.hdf5"

    assert main(["hand-off", str(project), "-o", str(out), "--molecule", "no-such-key"]) == 2
    assert "no molecule with molecule_key(s) ['no-such-key']" in capsys.readouterr().err
    assert not out.exists()


def test_hand_off_refuses_a_file_that_exists_unless_overwrite(tmp_path: Path, capsys) -> None:
    project, keys = _project(tmp_path)
    out = tmp_path / "out.hdf5"
    assert main(["hand-off", str(project), "-o", str(out), "--molecule", keys[0]]) == 0
    held = out.read_bytes()

    assert main(["hand-off", str(project), "-o", str(out)]) == 2
    assert "out.hdf5 exists; pass overwrite" in capsys.readouterr().err
    assert out.read_bytes() == held

    assert main(["hand-off", str(project), "-o", str(out), "--overwrite"]) == 0
    assert list(read_smd(out).molecule_keys) == keys


def test_hand_off_refuses_the_project_itself_and_a_missing_project(tmp_path: Path, capsys) -> None:
    project, _ = _project(tmp_path)
    before = project.read_bytes()

    assert main(["hand-off", str(project), "-o", str(project), "--overwrite"]) == 2
    assert "is a .tether project; name an SMD file" in capsys.readouterr().err
    assert project.read_bytes() == before

    assert main(["hand-off", str(tmp_path / "none.tether"), "-o", str(tmp_path / "o.hdf5")]) == 2
    assert "no project" in capsys.readouterr().err
    assert not (tmp_path / "o.hdf5").exists()


def test_a_recipe_holds_a_hand_off_and_stores_no_job_in_the_project(tmp_path: Path) -> None:
    project, _ = _project(tmp_path)
    before = project.read_bytes()
    step = {
        "command": "hand-off",
        "version": 1,
        "fields": {"project": project.name, "output": "from-recipe.hdf5"},
    }
    recipe = tmp_path / "recipe.json"
    recipe.write_text(
        json.dumps({"format": "tether-recipe", "version": 1, "steps": [step]}), encoding="utf-8"
    )

    assert main(["run", str(recipe)]) == 0
    assert read_smd(tmp_path / "from-recipe.hdf5").n_molecules == 3
    assert project.read_bytes() == before  # no job: the command never writes the project


def test_hand_off_never_writes_into_another_project(tmp_path: Path, capsys) -> None:
    (tmp_path / "a").mkdir()
    (tmp_path / "b").mkdir()
    project, _ = _project(tmp_path / "a")
    other, _ = _project(tmp_path / "b")
    before = other.read_bytes()

    assert main(["hand-off", str(project), "-o", str(other), "--overwrite"]) == 2
    assert "is a .tether project; name an SMD file" in capsys.readouterr().err
    assert other.read_bytes() == before


def test_hand_off_refuses_a_file_that_does_not_open_as_a_project(tmp_path: Path, capsys) -> None:
    text = tmp_path / "text.tether"
    text.write_text("hello", encoding="utf-8")
    out = tmp_path / "o.hdf5"

    assert main(["hand-off", str(text), "-o", str(out)]) == 2
    assert f"cannot open {text}" in capsys.readouterr().err
    assert not out.exists()


def test_hand_off_refuses_a_project_newer_than_this_tether(tmp_path: Path, capsys) -> None:
    h5py = pytest.importorskip("h5py")
    project, _ = _project(tmp_path)
    with h5py.File(project, "r+") as store:
        store.attrs["schema_version"] = SCHEMA_VERSION + 5
    out = tmp_path / "o.hdf5"

    assert main(["hand-off", str(project), "-o", str(out)]) == 2
    assert "newer than this app" in capsys.readouterr().err
    assert not out.exists()


def test_hand_off_refuses_a_folder_as_the_output(tmp_path: Path, capsys) -> None:
    project, _ = _project(tmp_path)
    folder = tmp_path / "out"
    folder.mkdir()

    assert main(["hand-off", str(project), "-o", str(folder)]) == 2
    assert "is a folder; give the SMD file to write" in capsys.readouterr().err
    assert not list(folder.iterdir())


def test_hand_off_refuses_a_project_marker_stored_as_bytes(tmp_path: Path, capsys) -> None:
    h5py = pytest.importorskip("h5py")
    project, _ = _project(tmp_path)
    other = tmp_path / "other.hdf5"
    with h5py.File(other, "w") as store:
        store.attrs["format"] = np.bytes_(b"tether-project")
    before = other.read_bytes()

    assert main(["hand-off", str(project), "-o", str(other), "--overwrite"]) == 2
    assert "is a .tether project; name an SMD file" in capsys.readouterr().err
    assert other.read_bytes() == before


def test_hand_off_over_a_file_that_is_not_hdf5_fails_with_1(tmp_path: Path, capsys) -> None:
    project, _ = _project(tmp_path)
    out = tmp_path / "notes.hdf5"
    out.write_text("not an HDF5 file", encoding="utf-8")

    assert main(["hand-off", str(project), "-o", str(out), "--overwrite"]) == 1
    assert f"cannot write {out}" in capsys.readouterr().err
    assert out.read_text(encoding="utf-8") == "not an HDF5 file"


def test_hand_off_refuses_a_project_placed_at_the_output_during_the_run(
    tmp_path: Path, capsys, monkeypatch
) -> None:
    """#1774: the check and the write are one step, so a project placed between is kept."""
    import h5py

    import tether.project.handoff as core
    from tether.io.schema import create_project

    project, _ = _project(tmp_path)
    out = tmp_path / "out.hdf5"
    real = core.read_molecules

    def read_then_place(path):
        result = real(path)
        create_project(out)
        return result

    monkeypatch.setattr(core, "read_molecules", read_then_place)

    assert main(["hand-off", str(project), "-o", str(out)]) == 2
    assert f"{out} appeared while" in capsys.readouterr().err
    with h5py.File(out, "r") as store:
        assert "dataset" not in store  # the placed project was left as it was
