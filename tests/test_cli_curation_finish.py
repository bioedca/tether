# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""``tether finish-curation`` and ``tether reopen-curation`` (#1927, ADR-0171).

Exit ``0`` done, ``2`` refused with nothing written; the printed line names the movie, who
finished, the counts and the undecided rule, and ``tether status`` then names the next step
after curation. ``tether idealize`` leaves out the undecided molecules a finish leaves out.
Headless; nothing here is a scientific oracle.
"""

from __future__ import annotations

from pathlib import Path

import pytest

h5py = pytest.importorskip("h5py")

from test_curation_finishes import _rows, _store  # noqa: E402, PLC2701
from tether.cli import _format_idealize, main  # noqa: E402
from tether.project import Project  # noqa: E402
from tether.project import curation_finishes as cf  # noqa: E402
from tether.project.correction_states import Actor  # noqa: E402
from tether.services import idealize as ideal  # noqa: E402
from tether.services.idealize import IdealizeResult  # noqa: E402


def test_finish_curation_exits_0_and_names_the_rule(tmp_path: Path, capsys) -> None:
    path, _ = _store(tmp_path)
    argv = ["finish-curation", str(path), "--movie", "mov-1", "--undecided", "leave-out"]
    assert main([*argv, "--by", "A. Curator"]) == 0
    out = capsys.readouterr().out
    assert "the curation of mov-1 is finished by A. Curator (1 accepted, 1 rejected, 2 " in out
    assert "the 2 undecided are left out of idealization and plots" in out
    assert cf.finishes_in_force(path)["mov-1"].by.name == "A. Curator"


def test_a_finish_with_undecided_molecules_and_no_rule_exits_2(tmp_path: Path, capsys) -> None:
    path, _ = _store(tmp_path)
    assert main(["finish-curation", str(path), "--movie", "mov-1"]) == 2
    err = capsys.readouterr().err
    assert err.startswith("tether finish-curation: the curation cannot be finished")
    assert "leave them out" in err
    assert _rows(path) == 0


def test_status_moves_past_curation_and_reopen_brings_it_back(tmp_path: Path, capsys) -> None:
    path, _ = _store(tmp_path)
    for movie, rule in (("mov-1", "keep"), ("mov-2", "leave-out")):
        assert main(["finish-curation", str(path), "--movie", movie, "--undecided", rule]) == 0
    capsys.readouterr()
    assert main(["status", str(path)]) == 0
    out = capsys.readouterr().out
    assert "curation: ready (1 accepted, 1 rejected, 4 undecided (curation finished: " in out
    assert not out.rstrip().endswith("accept or reject the undecided molecules")

    assert main(["reopen-curation", str(path), "--movie", "mov-2"]) == 0
    assert "the curation of mov-2 is open again" in capsys.readouterr().out
    assert main(["status", str(path)]) == 0
    assert "curation: in progress" in capsys.readouterr().out
    assert main(["reopen-curation", str(path), "--movie", "mov-2"]) == 2
    assert "not finished" in capsys.readouterr().err


def test_idealize_leaves_out_what_a_finish_leaves_out(tmp_path: Path) -> None:
    path, keys = _store(tmp_path)  # molecule 1 is rejected, 2 and 3 are undecided in mov-1
    with h5py.File(path, "r+") as f:
        table = f["molecules"]["table"]
        rows = table[()]
        rows["condition_id"] = ["A"] * 3 + ["B"] * (len(keys) - 3)
        table[...] = rows
    project = Project(path)

    def chosen(*conditions: str) -> tuple[list[str], int]:
        scope = ideal.fit_scope(project, conditions)
        key_of = {row.molecule_id: row.molecule_key for row in scope.rows}
        return [key_of[mid] for mid in scope.taken()], len(scope.ids("left_out"))

    assert chosen() == ([keys[0], *keys[2:]], 0)
    with project.write_lock():
        cf.finish_curation(project, "mov-1", cf.Undecided.LEAVE_OUT, Actor.person("A"))
        cf.finish_curation(project, "mov-2", cf.Undecided.KEEP, Actor.person("A"))
    assert chosen() == ([keys[0], *keys[4:]], 2)
    assert chosen("B") == (keys[4:], 1)


def test_the_idealize_report_says_how_many_undecided_were_left_out(tmp_path: Path) -> None:
    from types import SimpleNamespace

    fitted = SimpleNamespace(
        model_name="vbconhmm",
        model_type="vbconhmm",
        nstates_selected_by="fixed",
        nstates=2,
        elbo_by_nstates=None,
        elbo=1.0,
        n_molecules=4,
    )
    text = _format_idealize(IdealizeResult(tmp_path, fitted, undecided_left_out=3))  # type: ignore[arg-type]
    assert "  undecided left out: 3 (their movies' curation is finished" in text
    assert "undecided left out" not in _format_idealize(IdealizeResult(tmp_path, fitted))  # type: ignore[arg-type]
