# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""The ``finish-curation`` and ``reopen-curation`` service commands (#1927, ADR-0171).

The commands refuse before any write, name the movie by its ``movie_id`` or its file name,
take a person or a recipe policy as who did it, and the registry, the recipe reader and the
readiness of the project all see the record. Headless; nothing here is a scientific oracle.
"""

from __future__ import annotations

import ast
import json
from pathlib import Path

import pytest

pytest.importorskip("h5py")

from test_curation_finishes import _rows, _store  # noqa: E402, PLC2701
from tether.project import Project  # noqa: E402
from tether.project import curation_finishes as cf  # noqa: E402
from tether.project import readiness as rd  # noqa: E402
from tether.services import base, registry  # noqa: E402
from tether.services import curation_finish as svc  # noqa: E402
from tether.services import recipe as rc  # noqa: E402

SOURCE = Path(__file__).resolve().parents[1] / "src" / "tether" / "services" / "curation_finish.py"
_QT = ("PySide6", "PySide2", "PyQt6", "PyQt5", "shiboken6", "qtpy", "pyqtgraph", "napari")


def test_the_module_imports_no_qt() -> None:
    names: set[str] = set()
    for node in ast.walk(ast.parse(SOURCE.read_text(encoding="utf-8"))):
        if isinstance(node, ast.Import):
            names.update(a.name for a in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            names.add(node.module)
    assert not {n for n in names if n.split(".")[0] in _QT}


def test_both_commands_are_registered() -> None:
    assert registry.command("finish-curation").request_type is svc.FinishCurationRequest
    assert registry.command("reopen-curation").request_type is svc.ReopenCurationRequest


def test_finish_by_movie_id_records_the_person(tmp_path: Path) -> None:
    path, _ = _store(tmp_path)
    request = svc.FinishCurationRequest(
        project=str(path), movie="mov-1", undecided="leave-out", by="A. Curator"
    )
    result = registry.run(request)
    assert result.movie_name == "mov-1" and result.finish.by.name == "A. Curator"
    assert result.finish.undecided is cf.Undecided.LEAVE_OUT
    assert cf.finishes_in_force(path) == {"mov-1": result.finish}


def test_a_request_from_its_text_form_runs(tmp_path: Path) -> None:
    path, _ = _store(tmp_path)
    fields = {"project": str(path), "movie": "mov-2", "undecided": "keep", "by": "B"}
    text = json.dumps({"command": "finish-curation", "version": 1, "fields": fields})
    request = registry.request_from_text(text)
    assert registry.run(request).finish.undecided is cf.Undecided.KEEP


@pytest.mark.parametrize(
    ("fields", "match"),
    [
        ({"movie": "mov-1"}, "2 molecules are undecided"),
        ({"movie": "mov-1", "undecided": "maybe"}, "undecided must be one of leave-out, keep"),
        ({"movie": "nope", "undecided": "keep"}, "no movie 'nope' has molecules"),
        ({"undecided": "keep"}, "name the movie with --movie"),
        ({"movie": "mov-1", "undecided": "keep", "by": "A", "policy": "p"}, "not both"),
    ],
)
def test_a_refused_finish_writes_nothing(tmp_path: Path, fields: dict, match: str) -> None:
    path, _ = _store(tmp_path)
    with pytest.raises(base.RequestRefused, match=match):
        svc.run(svc.FinishCurationRequest(project=str(path), **fields))
    assert _rows(path) == 0


def test_a_project_with_one_movie_needs_no_movie_name(tmp_path: Path) -> None:
    path, _ = _store(tmp_path)
    import h5py

    with h5py.File(path, "r+") as f:
        table = f["molecules"]["table"][:]
        table["movie_id"][:] = "mov-1"
        f["molecules"]["table"][:] = table
    result = svc.run(svc.FinishCurationRequest(project=str(path), undecided="keep"))
    assert result.finish.movie_id == "mov-1"


def test_a_movie_is_found_by_its_file_name_from_the_names_alone(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # The full movie read also takes every molecule's spots and checks each file (#2202).
    import h5py

    from tether.services import movies

    path, _ = _store(tmp_path)
    with h5py.File(path, "r+") as f:
        table = f["movies"]["table"][:]
        table["uri"][:] = "runs/movie_7.tif"
        f["movies"]["table"][:] = table

    def full_read(_path: object) -> None:
        raise AssertionError("the command reads only the movie names")

    monkeypatch.setattr(movies, "read_project_movies", full_read)
    for movie in ("movie_7.tif", "mov-1"):
        request = svc.FinishCurationRequest(project=str(path), movie=movie, undecided="keep")
        result = svc.run(request)
        assert (result.finish.movie_id, result.movie_name) == ("mov-1", "movie_7.tif")
        reopened = svc.run_reopen(svc.ReopenCurationRequest(project=str(path), movie=movie))
        assert reopened.movie_name == "movie_7.tif"
    # mov-2 has no row in the movie table, so it is listed by its id.
    with pytest.raises(base.RequestRefused, match=r"with molecules: movie_7\.tif, mov-2\)"):
        svc.run(svc.FinishCurationRequest(project=str(path), movie="nope", undecided="keep"))


def test_unreadable_movie_names_are_refused_with_the_reason(tmp_path: Path) -> None:
    import h5py

    path, _ = _store(tmp_path)
    with h5py.File(path, "r+") as f:
        del f["movies"]["table"]
        f["movies"].create_dataset("table", data=[1, 2])  # no movie_id and no uri column
    with pytest.raises(base.RequestRefused, match="cannot read the movies of .+: .+"):
        svc.run(svc.FinishCurationRequest(project=str(path), movie="mov-1", undecided="keep"))
    assert _rows(path) == 0


def test_reopen_returns_the_movie_to_curation(tmp_path: Path) -> None:
    path, _ = _store(tmp_path)
    svc.run(svc.FinishCurationRequest(project=str(path), movie="mov-1", undecided="keep"))
    result = svc.run_reopen(svc.ReopenCurationRequest(project=str(path), movie="mov-1"))
    assert result.finish.event is cf.FinishEvent.REOPEN
    with pytest.raises(base.RequestRefused, match="not finished"):
        svc.run_reopen(svc.ReopenCurationRequest(project=str(path), movie="mov-1"))


def test_the_held_call_writes_through_the_callers_lock(tmp_path: Path) -> None:
    path, _ = _store(tmp_path)
    project = Project(path)
    with project.write_lock():
        finish = svc.finish_movie_curation(project, "mov-1", "leave_out", by="A")
        reopened = svc.reopen_movie_curation(project, "mov-1", by="A")
    assert (finish.number, reopened.number) == (1, 2)


def test_after_a_finish_of_every_movie_curation_is_no_longer_the_next_step(
    tmp_path: Path,
) -> None:
    path, _ = _store(tmp_path)
    before = rd.read_project_readiness(path)
    assert before.stage("curation").state is rd.StageState.IN_PROGRESS
    svc.run(svc.FinishCurationRequest(project=str(path), movie="mov-1", undecided="leave-out"))
    half = rd.read_project_readiness(path).stage("curation")
    assert half.state is rd.StageState.IN_PROGRESS
    assert "(curation finished: 2 left out); 2 undecided in movies still in curation" in half.detail
    svc.run(svc.FinishCurationRequest(project=str(path), movie="mov-2", undecided="keep"))
    after = rd.read_project_readiness(path)
    assert after.stage("curation").state is rd.StageState.READY
    assert after.stage("curation").detail.endswith("(curation finished: 2 left out, 2 kept)")
    assert after.next_step.stage != "curation"


def test_a_finish_of_a_movie_whose_undecided_share_keys_ends_its_curation(
    tmp_path: Path,
) -> None:
    # A key an accepted molecule shares is never left out (§7.10), but the finish of its
    # movie still ends that movie's curation: readiness counts movies, not keys (#1927).
    import h5py

    path, _ = _store(tmp_path)
    with h5py.File(path, "r+") as f:
        table = f["molecules"]["table"][:]
        table["curation_label"][2:4] = 1  # mov-1: rows 0, 2, 3 accepted, 1 rejected
        table["curation_label"][5] = 1
        table["molecule_key"][4] = table["molecule_key"][5]  # mov-2's undecided row shares
        f["molecules"]["table"][:] = table
    assert cf.undecided_rule_of(path).open == frozenset()
    assert rd.read_project_readiness(path).stage("curation").state is rd.StageState.IN_PROGRESS
    svc.run(svc.FinishCurationRequest(project=str(path), movie="mov-2", undecided="leave-out"))
    assert rd.read_project_readiness(path).stage("curation").state is rd.StageState.READY


def test_a_movie_s_own_record_governs_after_g03_s_finish(tmp_path: Path) -> None:
    # G03's project-wide finish still finishes a movie with no record of its own; a reopen
    # or a later decision of a recorded movie returns it to curation (#1927, ADR-0171).
    from tether.project import correction_states as cs

    path, _ = _store(tmp_path)
    project = Project(path)
    with project.write_lock():
        cs.send_event(project, cs.CorrectionEvent.FINISH_INITIAL_CURATION, cs.Actor.person("t"))
    assert rd.read_project_readiness(path).stage("curation").state is rd.StageState.READY

    svc.run(svc.FinishCurationRequest(project=str(path), movie="mov-1", undecided="leave-out"))
    finished = rd.read_project_readiness(path).stage("curation")
    assert finished.state is rd.StageState.READY
    assert finished.detail.endswith("(curation finished: 2 left out)")

    svc.run_reopen(svc.ReopenCurationRequest(project=str(path), movie="mov-1"))
    reopened = rd.read_project_readiness(path)
    assert reopened.stage("curation").state is rd.StageState.IN_PROGRESS
    assert reopened.stage("curation").action == "accept or reject the undecided molecules"


def _recipe(tmp_path: Path, fields: dict) -> Path:
    file = tmp_path / "r.json"
    step = {"command": "finish-curation", "version": 1, "fields": fields}
    text = json.dumps({"format": "tether-recipe", "version": 1, "steps": [step]})
    file.write_text(text, encoding="utf-8")
    return file


def test_a_recipe_finishes_curation_only_by_a_policy(tmp_path: Path) -> None:
    fields = {"project": "p.tether", "movie": "mov-1", "undecided": "keep"}
    with pytest.raises(rc.RecipeError, match="cannot finish curation for a person"):
        rc.read_recipe(_recipe(tmp_path, fields))
    (step,) = rc.read_recipe(_recipe(tmp_path, {**fields, "policy": "finish each movie"})).steps
    assert step.request.policy == "finish each movie"


def test_the_layer_rules_leave_out_what_a_finish_leaves_out(tmp_path: Path) -> None:
    path, keys = _store(tmp_path)
    assert svc.layer_rules(path, [None]) is None
    svc.run(svc.FinishCurationRequest(project=str(path), movie="mov-1", undecided="leave-out"))
    (every, rule), (named, none) = svc.layer_rules(path, [None, keys[:2]])
    assert set(every) == set(keys) - set(keys[2:4]) and rule.left_out == frozenset(keys[2:4])
    assert named == keys[:2] and not (none.left_out or none.kept)
    assert svc.movie_curation(path)["mov-1"].n_undecided == 2
