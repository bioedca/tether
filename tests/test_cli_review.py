# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""``tether finish-review``: the command-line route of finish review (#931).

Exit ``0`` finished, ``2`` refused with nothing written, and the printed line names the
snapshot, the correction version and who finished. Headless.
"""

from __future__ import annotations

from pathlib import Path

import pytest

pytest.importorskip("numpy")
pytest.importorskip("h5py")

from test_review_snapshots import corrected_review_project  # noqa: E402, PLC2701
from tether.cli import main  # noqa: E402
from tether.project import correction_states as cs  # noqa: E402
from tether.project import review_snapshots as rs  # noqa: E402


def test_finish_review_exits_0_and_names_the_snapshot(tmp_path: Path, capsys) -> None:
    project = corrected_review_project(tmp_path)
    project.release_lock()

    assert main(["finish-review", str(project.path), "--by", "A. Curator"]) == 0
    out = capsys.readouterr().out
    assert "review snapshot 1 of correction version 1 finished by A. Curator" in out
    assert "ANALYSIS_READY" in out
    assert cs.read_correction_state(project.path).state is cs.CorrectionState.ANALYSIS_READY
    assert rs.review_snapshot_in_force(project.path).finished_by.name == "A. Curator"


def test_finish_review_outside_corrected_review_exits_2(tmp_path: Path, capsys) -> None:
    project = corrected_review_project(tmp_path)
    project.release_lock()
    assert main(["finish-review", str(project.path)]) == 0
    capsys.readouterr()

    assert main(["finish-review", str(project.path)]) == 2
    err = capsys.readouterr().err
    assert err.startswith("tether finish-review: the review cannot be finished")
    assert "ANALYSIS_READY" in err
    assert len(rs.read_review_snapshots(project.path)) == 1


def test_a_project_that_cannot_be_opened_exits_2(tmp_path: Path, capsys) -> None:
    assert main(["finish-review", str(tmp_path / "missing.tether")]) == 2
    assert "cannot open" in capsys.readouterr().err
