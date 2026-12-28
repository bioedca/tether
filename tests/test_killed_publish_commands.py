# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""The commands that create a project let a killed publish's empty file pass (#2366).

A publish without hard links that is killed between its reservation and its replace leaves
an empty file whose ``<name>.lock`` names the dead process. The writers of a new project
treat it as absent (#1874). ``tether deeplasi-import``, ``tether import`` and ``tether batch
--into`` look at the output themselves before they call such a writer, and so does the dry
run of ``tether batch``: each must give the answer that the writer gives, and write nothing.
"""

from __future__ import annotations

import os
from collections.abc import Callable
from pathlib import Path

import pytest

for _module in ("h5py", "numpy", "scipy", "skimage", "tifffile"):
    pytest.importorskip(_module)

import h5py  # noqa: E402

from test_cli_deeplasi import _STEM, _folder  # noqa: E402, PLC2701
from test_extract_cli import _make_movie  # noqa: E402, PLC2701
from test_project_guarded_publish import (  # noqa: E402
    _NOT_ABANDONED,  # noqa: PLC2701
    _dead_pid,  # noqa: PLC2701
    _killed_publish,  # noqa: PLC2701
    _lock_bytes,  # noqa: PLC2701
    _not_an_abandoned_reservation,  # noqa: PLC2701
)
from tether.cli import main  # noqa: E402
from tether.imaging.extract import read_molecules  # noqa: E402
from tether.project import _guarded_publish, lock  # noqa: E402
from tether.project.batch import STAGE_CORRECT, _covered_movies  # noqa: E402, PLC2701

#: The arguments of one command that creates the project ``out``, with its inputs made.
Command = Callable[[Path, Path], list[str]]


def _deeplasi_import(tmp_path: Path, out: Path) -> list[str]:
    folder = _folder(tmp_path, blocked=False, analysis_only=False)
    return ["deeplasi-import", str(folder), "-o", str(out)]


def _import(tmp_path: Path, out: Path) -> list[str]:
    return ["import", str(_make_movie(tmp_path)), "--into", str(out)]


def _batch_into(tmp_path: Path, out: Path) -> list[str]:
    return ["batch", str(_make_movie(tmp_path)), "--into", str(out), "--no-idealize"]


def _batch_out_dir(tmp_path: Path, out: Path) -> list[str]:
    movie = _make_movie(tmp_path, name=f"{out.stem}.tif")
    return ["batch", str(movie), "--out-dir", str(out.parent), "--no-idealize"]


_COMMANDS = pytest.mark.parametrize(
    "command",
    [_deeplasi_import, _import, _batch_into],
    ids=["deeplasi-import", "import", "batch --into"],
)


def _abandon(out: Path) -> Path:
    """Leave at ``out`` what a killed publish leaves, without a second process to kill."""
    me = lock.local_identity()
    out.write_bytes(b"")
    lock.acquire(out, identity=lock.LockIdentity(host=me.host, user=me.user, pid=_dead_pid()))
    return out


def _entry(out: Path) -> tuple[bytes, bytes | None]:
    return out.read_bytes(), _lock_bytes(out)


@pytest.fixture
def cleared(monkeypatch: pytest.MonkeyPatch) -> list[tuple[bytes, bytes | None] | None]:
    """What each publish of a new project finds at its destination, before it clears it."""
    found: list[tuple[bytes, bytes | None] | None] = []
    clear = _guarded_publish._clear_abandoned_reservation

    def watched_clear(destination: str | Path) -> None:
        found.append(_entry(Path(destination)) if os.path.lexists(destination) else None)
        clear(destination)

    monkeypatch.setattr(_guarded_publish, "_clear_abandoned_reservation", watched_clear)
    return found


@_COMMANDS
def test_a_command_creates_the_project_that_a_killed_publish_left_empty(
    command: Command, tmp_path: Path, capsys: pytest.CaptureFixture[str], cleared: list
) -> None:
    """The next run of the same command is not blocked, and only its publish writes."""
    out = _killed_publish(tmp_path)
    left = _entry(out)

    code = main(command(tmp_path, out))

    assert code == 0, capsys.readouterr().err
    assert len(read_molecules(out)) > 0
    assert lock.read_lock(out) is None
    assert cleared[0] == left


def test_deeplasi_import_creates_each_analysis_only_project_too(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """An analysis-only acquisition writes a project of its own beside the output."""
    folder = _folder(tmp_path, blocked=False)
    out = _abandon(tmp_path / f"{_STEM}_012.tether")

    code = main(["deeplasi-import", str(folder), "-o", str(tmp_path / "new.tether")])

    assert code == 0, capsys.readouterr().err
    assert len(read_molecules(out)) > 0
    assert lock.read_lock(out) is None


@_COMMANDS
@pytest.mark.parametrize("case", _NOT_ABANDONED)
def test_a_command_still_refuses_any_other_entry(
    case: str,
    command: Command,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    cleared: list,
) -> None:
    """Only an empty file whose lock holder is gone from here passes the check."""
    with _not_an_abandoned_reservation(case, tmp_path) as out:
        argv = command(tmp_path, out)
        before = _entry(out)

        code = main(argv)

        assert code == (2 if command is _deeplasi_import else 1), capsys.readouterr().err
        assert _entry(out) == before
    assert cleared == []


@pytest.mark.parametrize(
    ("command", "action"),
    [(_batch_into, "[new project: will be created with this movie]"), (_batch_out_dir, "[new]")],
    ids=["--into", "--out-dir"],
)
def test_the_dry_run_says_that_the_project_will_be_created(
    command: Command, action: str, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """The plan gives an abandoned reservation the words of an absent output, as the run does."""
    out = _abandon(tmp_path / "new.tether")
    argv = command(tmp_path, out)
    before, names = _entry(out), sorted(os.listdir(tmp_path))

    code = main([*argv, "--dry-run"])

    printed = capsys.readouterr().out
    assert code == 0, printed
    assert [line for line in printed.splitlines() if line.endswith(action)], printed
    assert _entry(out) == before
    assert sorted(os.listdir(tmp_path)) == names

    assert main(argv) == 0, capsys.readouterr().err
    assert len(read_molecules(out)) > 0


@pytest.mark.parametrize("case", _NOT_ABANDONED)
def test_the_dry_run_still_names_any_other_entry_as_a_failure(
    case: str, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    movie = str(_make_movie(tmp_path, name="new.tif"))
    with _not_an_abandoned_reservation(case, tmp_path) as out:
        before = _entry(out)

        for where in (["--into", str(out)], ["--out-dir", str(tmp_path)]):
            assert main(["batch", movie, *where, "--no-idealize", "--dry-run"]) == 0
            assert "will fail" in capsys.readouterr().out

        assert _entry(out) == before


def test_a_batch_whose_first_movie_fails_still_stamps_the_project_of_the_next(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """The entry that a failed creation leaves is the reservation, not another writer's file."""
    out = _abandon(tmp_path / "new.tether")
    unreadable = tmp_path / "a.tif"
    unreadable.write_bytes(b"not a movie")
    movie = _make_movie(tmp_path, name="b.tif")

    code = main(["batch", str(unreadable), str(movie), "--into", str(out), "--no-idealize"])

    assert code == 1, capsys.readouterr().out  # the first movie failed
    with h5py.File(out, "r") as f:
        assert len(f["movies/table"]) == 1
    assert _covered_movies(out, STAGE_CORRECT) is not None
