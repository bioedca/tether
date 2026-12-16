# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""The finished curation of a movie and its undecided rule (#1927, ADR-0171).

The record is ``/settings/curation_finishes``: it is created on the first finish, it is
append-only, a finish is in force while the movie's labels are the ones it was recorded on,
and a store without it reads as before. The stores come from the shared test-only builder
``tests/_analysis_store.py``; nothing here is a scientific oracle.
"""

from __future__ import annotations

import ast
from pathlib import Path

import numpy as np
import pytest

pytest.importorskip("h5py")

import h5py  # noqa: E402

from _analysis_store import MEANS, build_store_with_model  # noqa: E402
from tether.io import schema  # noqa: E402
from tether.project import Project, lock  # noqa: E402
from tether.project import curation_finishes as cf  # noqa: E402
from tether.project.correction_states import Actor  # noqa: E402

SOURCE = Path(__file__).resolve().parents[1] / "src" / "tether" / "project" / "curation_finishes.py"
_QT = ("PySide6", "PySide2", "PyQt6", "PyQt5", "shiboken6", "qtpy", "pyqtgraph", "napari")
ME = Actor.person("A. Curator")

_STATES = np.zeros((6, 5), dtype="int64")


def _store(tmp_path: Path) -> tuple[Path, list[str]]:
    """Six molecules: the first four in ``mov-1``, the last two in ``mov-2``; one accepted,
    one rejected in ``mov-1``, the rest undecided."""
    project, keys = build_store_with_model(tmp_path, _STATES, MEANS[:1])
    with h5py.File(project.path, "r+") as f:
        table = f["molecules"]["table"][:]
        table["movie_id"][4:] = "mov-2"
        table["curation_label"][0] = 1
        table["curation_label"][1] = -1
        f["molecules"]["table"][:] = table
    return project.path, keys


def _rows(path: Path) -> int:
    with h5py.File(path, "r") as f:
        settings = f["settings"]
        return len(settings["curation_finishes"]) if "curation_finishes" in settings else 0


def test_the_module_imports_no_qt() -> None:
    names: set[str] = set()
    for node in ast.walk(ast.parse(SOURCE.read_text(encoding="utf-8"))):
        if isinstance(node, ast.Import):
            names.update(a.name for a in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            names.add(node.module)
    assert not {n for n in names if n.split(".")[0] in _QT}


def test_a_store_without_the_record_reads_as_before(tmp_path: Path) -> None:
    path, keys = _store(tmp_path)
    assert cf.read_curation_finishes(path) == []
    assert cf.finishes_in_force(path) == {}
    rule = cf.undecided_rule_of(path)
    assert rule.open == frozenset(keys[2:]) and not rule.left_out and not rule.kept
    assert not rule.finished
    counts = cf.movie_curation(path)
    assert (counts["mov-1"].n_accepted, counts["mov-1"].n_rejected) == (1, 1)
    assert counts["mov-1"].n_undecided == 2 and counts["mov-2"].n_undecided == 2


def test_a_finish_records_the_rule_the_counts_who_and_when(tmp_path: Path) -> None:
    path, keys = _store(tmp_path)
    project = Project(path)
    with project.write_lock():
        finish = cf.finish_curation(project, "mov-1", cf.Undecided.LEAVE_OUT, ME)
    assert (finish.number, finish.movie_id, finish.event) == (1, "mov-1", cf.FinishEvent.FINISH)
    assert finish.undecided is cf.Undecided.LEAVE_OUT
    assert (finish.n_accepted, finish.n_rejected, finish.n_undecided) == (1, 1, 2)
    assert finish.by == ME and finish.at.endswith("+00:00")
    assert cf.read_curation_finishes(path) == [finish]
    assert cf.finishes_in_force(path) == {"mov-1": finish}
    rule = cf.undecided_rule_of(path)
    assert rule.left_out == frozenset(keys[2:4]) and rule.open == frozenset(keys[4:])
    assert rule.text(undecided_join=True).startswith("accepted and undecided; 2 undecided left out")


def test_undecided_molecules_need_a_rule_and_nothing_is_written_without_one(
    tmp_path: Path,
) -> None:
    path, _ = _store(tmp_path)
    project = Project(path)
    with project.write_lock():
        for rule in (None, cf.Undecided.NONE):
            with pytest.raises(ValueError, match="2 molecules are undecided"):
                cf.finish_curation(project, "mov-1", rule, ME)
        with pytest.raises(ValueError, match="no movie 'mov-9'"):
            cf.finish_curation(project, "mov-9", cf.Undecided.KEEP, ME)
    assert _rows(path) == 0


def test_with_no_undecided_molecule_the_finish_asks_nothing(tmp_path: Path) -> None:
    path, _ = _store(tmp_path)
    with h5py.File(path, "r+") as f:
        table = f["molecules"]["table"][:]
        table["curation_label"][2:4] = 1
        f["molecules"]["table"][:] = table
    project = Project(path)
    with project.write_lock():
        finish = cf.finish_curation(project, "mov-1", None, ME)
    assert finish.undecided is cf.Undecided.NONE and finish.n_undecided == 0


def test_keep_and_the_words_of_each_rule(tmp_path: Path) -> None:
    path, keys = _store(tmp_path)
    project = Project(path)
    with project.write_lock():
        cf.finish_curation(project, "mov-1", cf.Undecided.KEEP, ME)
        cf.finish_curation(project, "mov-2", cf.Undecided.LEAVE_OUT, ME)
    rule = cf.undecided_rule_of(path)
    assert rule.finished and rule.kept == frozenset(keys[2:4])
    assert rule.left_out == frozenset(keys[4:])
    assert rule.text(undecided_join=False) == (
        "accepted and undecided; 2 undecided kept; 2 undecided left out"
    )
    only = cf.undecided_rule_of(path, keys[4:])
    assert only.text(undecided_join=True) == "accepted only; 2 undecided left out"
    assert cf.undecided_rule_of(path, keys[:2]).text(undecided_join=True) == (
        "no undecided molecule"
    )


def test_the_words_of_movies_still_in_curation() -> None:
    rule = cf.UndecidedRule(frozenset(), frozenset(), frozenset({"a", "b"}))
    assert rule.text(undecided_join=True) == (
        "accepted and undecided; 2 undecided included (curation not finished)"
    )
    assert rule.text(undecided_join=False) == (
        "accepted only; 2 undecided left out (curation not finished)"
    )


def test_the_words_name_the_rejected_molecules_a_reader_takes() -> None:
    left_out = cf.UndecidedRule(frozenset({"a", "b"}), frozenset(), frozenset())
    assert left_out.text(undecided_join=True, include_rejected=True) == (
        "accepted and rejected; 2 undecided left out"
    )
    kept = cf.UndecidedRule(frozenset(), frozenset({"a"}), frozenset())
    assert kept.text(undecided_join=True, include_rejected=True) == (
        "accepted, rejected and undecided; 1 undecided kept"
    )
    assert kept.text(undecided_join=True) == "accepted and undecided; 1 undecided kept"


def test_the_same_finish_sent_again_writes_nothing_and_another_rule_writes_a_row(
    tmp_path: Path,
) -> None:
    path, _ = _store(tmp_path)
    project = Project(path)
    with project.write_lock():
        first = cf.finish_curation(project, "mov-1", cf.Undecided.KEEP, ME)
        again = cf.finish_curation(project, "mov-1", cf.Undecided.KEEP, ME)
        other = cf.finish_curation(project, "mov-1", cf.Undecided.LEAVE_OUT, ME)
    assert again == first and other.number == 2
    assert cf.finishes_in_force(path)["mov-1"] == other


def test_a_later_decision_returns_the_movie_to_curation(tmp_path: Path) -> None:
    path, keys = _store(tmp_path)
    project = Project(path)
    with project.write_lock():
        cf.finish_curation(project, "mov-1", cf.Undecided.LEAVE_OUT, ME)
        project.accept(keys[2])
    assert cf.finishes_in_force(path) == {}
    assert cf.undecided_rule_of(path).open == frozenset(keys[3:])
    assert _rows(path) == 1  # nothing was written for it


def test_a_key_an_accepted_molecule_shares_is_never_left_out(tmp_path: Path) -> None:
    # §7.10: two rows may share a molecule_key. A selection by key cannot drop the undecided
    # row alone, so the shared key follows the accepted row and stays in every population.
    from tether.services.curation_finish import layer_rules

    path, keys = _store(tmp_path)
    with h5py.File(path, "r+") as f:
        table = f["molecules"]["table"][:]
        table["molecule_key"][2] = table["molecule_key"][0]  # undecided row 2 shares key 0
        f["molecules"]["table"][:] = table
    project = Project(path)
    with project.write_lock():
        cf.finish_curation(project, "mov-1", cf.Undecided.LEAVE_OUT, Actor.person("A"))
    rule = cf.undecided_rule_of(path)
    assert keys[0] not in rule.left_out and rule.left_out == {keys[3]}
    ((drawn, _),) = layer_rules(path, [None])
    assert keys[0] in drawn and keys[3] not in drawn


def test_a_category_change_keeps_the_finish(tmp_path: Path) -> None:
    path, _ = _store(tmp_path)
    project = Project(path)
    with project.write_lock():
        cf.finish_curation(project, "mov-1", cf.Undecided.LEAVE_OUT, ME)
    with h5py.File(path, "r+") as f:
        table = f["molecules"]["table"][:]
        table["category"][2] = "static"
        f["molecules"]["table"][:] = table
    assert "mov-1" in cf.finishes_in_force(path)


def test_reopen_appends_a_row_and_needs_a_finish_in_force(tmp_path: Path) -> None:
    path, _ = _store(tmp_path)
    project = Project(path)
    with project.write_lock():
        with pytest.raises(ValueError, match="not finished"):
            cf.reopen_curation(project, "mov-1", ME)
        cf.finish_curation(project, "mov-1", cf.Undecided.KEEP, ME)
        reopened = cf.reopen_curation(project, "mov-1", ME)
    assert reopened.event is cf.FinishEvent.REOPEN and reopened.number == 2
    assert reopened.undecided is cf.Undecided.NONE
    assert cf.finishes_in_force(path) == {}


def test_a_write_needs_the_lock(tmp_path: Path) -> None:
    path, _ = _store(tmp_path)
    with pytest.raises(lock.LockedError):
        cf.finish_curation(Project(path), "mov-1", cf.Undecided.KEEP, ME)
    assert _rows(path) == 0


def test_the_record_adds_no_frozen_group_and_keeps_the_schema_version(tmp_path: Path) -> None:
    path, _ = _store(tmp_path)
    version = schema.read_schema_version(path)
    project = Project(path)
    with project.write_lock():
        cf.finish_curation(project, "mov-1", cf.Undecided.KEEP, ME)
    assert schema.read_schema_version(path) == version
    assert "curation_finishes" not in str(schema.build_manifest())
    with h5py.File(path, "r") as f:
        row = f["settings"]["curation_finishes"][0]
    assert cf.FINISHES_DTYPE.names == row.dtype.names
