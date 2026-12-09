# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""``tether calibration-changed`` and ``tether calculate-again``: the way back (#1840).

The routes run the registered commands of ``tether.services.correction_events``: exit 0
when the event is stored, 2 when it is refused before any write. Headless; runs in the base
CI matrix.
"""

from __future__ import annotations

from pathlib import Path

import pytest

pytest.importorskip("numpy")
pytest.importorskip("h5py")

from test_services_correction_events import stale_applied_project  # noqa: E402
from tether import cli  # noqa: E402
from tether.project import correction_states as cs  # noqa: E402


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
