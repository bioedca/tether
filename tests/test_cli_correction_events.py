# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""The commands of the person events of G03: the initial curation (#2760) and the way back (#1840).

``tether correct finish-initial-curation``, ``tether calibration-changed`` and ``tether
calculate-again``. The routes run the registered commands of
``tether.services.correction_events``: exit 0 when the event is stored, 2 when it is refused
before any write. Headless; runs in the base CI matrix.
"""

from __future__ import annotations

from pathlib import Path

import pytest

pytest.importorskip("numpy")
pytest.importorskip("h5py")

from _generation_store import movie_file  # noqa: E402
from test_services_correction_events import (  # noqa: E402
    decide_all,
    stale_applied_project,
)
from tether import cli  # noqa: E402
from tether.project import correction_states as cs  # noqa: E402
from tether.services import recipe as rc  # noqa: E402
from tether.services.corrections import correction_conditions  # noqa: E402

FINISH = ("correct", "finish-initial-curation")


def extracted_project(tmp_path: Path) -> Path:
    """Two undecided molecules in one movie, made with ``tether extract``: no stored factor."""
    path = tmp_path / "x.tether"
    options = ["--window", "21", "--detection-mode", "intensity", "--detection-threshold", "0.5"]
    assert cli.main(["extract", str(movie_file(tmp_path)), "-o", str(path), *options]) == 0
    return path


def _state(path: Path) -> str:
    return cs.read_correction_state(path).state.value


def test_the_routes_send_the_two_events_in_turn(tmp_path: Path, capsys) -> None:
    project = stale_applied_project(tmp_path)
    project.release_lock()
    path = str(project.path)

    assert cli.main(["calculate-again", path, "--by", "A. Curator"]) == 2
    err = capsys.readouterr().err
    assert err.startswith("tether calculate-again: the factors cannot be calculated again")
    assert "CORRECTED_REVIEW" in err

    assert cli.main(["calibration-changed", path, "--by", "A. Curator"]) == 0
    out = capsys.readouterr().out
    assert "calibration evidence changes sent (factor_version '1' is stale" in out
    assert "the correction state is CALIBRATION_STALE. Next: tether calculate-again" in out

    assert cli.main(["calibration-changed", path]) == 2
    assert "CALIBRATION_STALE" in capsys.readouterr().err

    assert cli.main(["calculate-again", path, "--by", "A. Curator"]) == 0
    out = capsys.readouterr().out
    assert "the correction state is GAMMA_REVIEW (confirmed bleedthrough factors" in out
    last = cs.read_correction_state(path).last
    assert last.event is cs.CorrectionEvent.RECALCULATE
    assert (last.actor.by, last.actor.name) == ("person", "A. Curator")


def test_the_routes_are_registered(tmp_path: Path) -> None:
    assert cli.unrouted_commands() == []
    args = cli.build_parser().parse_args(["calibration-changed", "p.tether", "--by", "B"])
    assert args.by == "B"


def test_an_extracted_project_goes_on_to_its_corrections(tmp_path: Path, capsys) -> None:
    path = extracted_project(tmp_path)
    assert _state(path) == "APPARENT_REVIEW"
    capsys.readouterr()

    # Each command that says what comes next names the step.
    assert cli.main(["correct", "run", str(path)]) == 2
    assert "tether correct finish-initial-curation" in capsys.readouterr().err
    assert cli.main(["correct", "show", str(path)]) == 0
    assert "  finish-initial-curation: available" in capsys.readouterr().out
    assert cli.main(["status", str(path)]) == 0
    decide_all(path)
    capsys.readouterr()
    assert cli.main(["status", str(path)]) == 0
    assert "next step: finish the initial curation" in capsys.readouterr().out

    # Every molecule is decided, so the command needs no option.
    assert cli.main([*FINISH, str(path), "--by", "A. Curator"]) == 0
    assert capsys.readouterr().out == (
        f"{path}: initial curation finished by A. Curator; the correction state is "
        "BLEEDTHROUGH_REQUIRED. Next: tether correct bleedthrough\n"
    )
    last = cs.read_correction_state(path).last
    assert last.event is cs.CorrectionEvent.FINISH_INITIAL_CURATION
    assert (last.actor.by, last.actor.name) == ("person", "A. Curator")
    assert last.timestamp

    assert cli.main([*FINISH, str(path)]) == 2
    assert "the correction state is BLEEDTHROUGH_REQUIRED" in capsys.readouterr().err

    # A confirmed α with a source then moves the same project on.
    (condition,) = correction_conditions(path)
    source = ["--source", "literature", "--reference", "Lee 2005", "--by", "A. Curator"]
    factor = ["correct", "bleedthrough", str(path), condition, "--alpha", "0.08"]
    assert cli.main([*factor, *source]) == 0
    assert _state(path) == "GAMMA_REVIEW"


def test_the_command_refuses_while_molecules_are_undecided(tmp_path: Path, capsys) -> None:
    path = extracted_project(tmp_path)
    capsys.readouterr()
    before = path.read_bytes()
    assert cli.main([*FINISH, str(path)]) == 2
    err = capsys.readouterr().err
    assert err.startswith("tether correct finish-initial-curation: the initial curation cannot be")
    assert "2 molecules in 1 movie are undecided" in err
    assert "--allow-undecided" in err
    assert path.read_bytes() == before

    assert cli.main([*FINISH, str(path), "--allow-undecided", "--by", "B"]) == 0
    assert "by B (2 molecules in 1 movie are undecided)" in capsys.readouterr().out
    assert _state(path) == "BLEEDTHROUGH_REQUIRED"


def test_a_recipe_cannot_finish_the_initial_curation() -> None:
    assert " ".join(FINISH) in rc._PERSON_ONLY  # test_recipe.py holds the refusal itself
