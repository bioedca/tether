# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""``tether import``: movies appended to one project with extraction (#1610, part 3 of #914).

The import appends each movie with extraction, as ``tether batch --into`` does, and prints
the source registry record (#912) of each file it added: one for a movie, two with their
roles for a movie pair (#909). A frame time given with ``--frame-time`` is recorded with
origin ``user`` and not verified (#911). The movies are synthetic: one frame of Gaussian
spots repeated, the acceptor copy one pixel to the right of each donor spot.
"""

from __future__ import annotations

import dataclasses
import json
from pathlib import Path

import pytest

pytest.importorskip("numpy")
pytest.importorskip("scipy")
pytest.importorskip("skimage")
pytest.importorskip("h5py")
pytest.importorskip("tifffile")

import h5py  # noqa: E402
import numpy as np  # noqa: E402
import tifffile  # noqa: E402

from tether import cli  # noqa: E402
from tether.project.movie_metadata import read_movie_metadata  # noqa: E402
from tether.project.sources import read_sources  # noqa: E402
from tether.services import (  # noqa: E402
    ImportRequest,
    ImportResult,
    RequestRefused,
    command,
    request_from_text,
    request_to_text,
)
from tether.services import run as run_service  # noqa: E402
from tether.services.import_movies import ImportFailure  # noqa: E402

_HALF = (64, 48)
_DONOR = np.array([[12.0, 12.0], [24.0, 40.0], [16.0, 52.0]])  # [x, y] in the channel


def _channel(centers: np.ndarray, *, gain: float = 400.0) -> np.ndarray:
    rows, cols = np.mgrid[0 : _HALF[0], 0 : _HALF[1]]
    frame = np.full(_HALF, 80.0)
    for x, y in centers:
        frame += gain * np.exp(-((rows - y) ** 2 + (cols - x) ** 2) / (2.0 * 1.5**2))
    return frame


def _write(path: Path, frame: np.ndarray) -> Path:
    stack = np.ascontiguousarray(np.broadcast_to(frame, (12, *frame.shape)), dtype=">u2")
    tifffile.imwrite(path, stack, photometric="minisblack", byteorder=">")
    return path


def _movie(path: Path, *, gain: float = 400.0) -> Path:
    """A side-by-side movie; ``gain`` makes two movies of different content."""
    donor, acceptor = _channel(_DONOR, gain=gain), _channel(_DONOR + [1.0, 0.0], gain=gain)
    return _write(path, np.hstack([donor, acceptor]))


def _pair(tmp_path: Path) -> tuple[Path, Path]:
    donor = _write(tmp_path / "donor.tif", _channel(_DONOR))
    acceptor = _write(tmp_path / "acceptor.tif", _channel(_DONOR + [1.0, 0.0]))
    return donor, acceptor


def _import(*argv: str) -> int:
    return cli.main(["import", *argv])


def _movie_ids(project: Path) -> list[str]:
    with h5py.File(project, "r") as f:
        return [
            v.decode() if isinstance(v, bytes) else str(v) for v in f["movies/table"]["movie_id"]
        ]


def test_import_is_a_registered_service_command_with_a_route() -> None:
    entry = command("import")
    assert entry.request_type is ImportRequest
    assert entry.result_type is ImportResult
    assert "import" not in cli.unrouted_commands()
    request = ImportRequest(movies=("a.tif", "b.tif"), into="p.tether", frame_time=0.05)
    assert request_from_text(request_to_text(request)) == request


def test_two_movies_are_appended_and_each_source_is_printed(tmp_path: Path, capsys) -> None:
    first, second = _movie(tmp_path / "a.tif"), _movie(tmp_path / "b.tif", gain=300.0)
    project = tmp_path / "exp.tether"
    assert _import(str(first), str(second), "--into", str(project)) == 0
    out = capsys.readouterr().out
    ids = _movie_ids(project)
    assert len(ids) == 2
    assert f"Imported a.tif -> {project} as movie {ids[0]}" in out
    assert "created the project" in out.splitlines()[0]
    assert f"Imported b.tif -> {project} as movie {ids[1]}" in out
    for record in read_sources(project):
        assert f"source {record.source_id}:" in out
    assert out.count("  source ") == 2
    assert "frame time: 0 s, unknown" in out


def test_json_gives_the_registry_record_of_each_source(tmp_path: Path, capsys) -> None:
    movie = _movie(tmp_path / "a.tif")
    project = tmp_path / "exp.tether"
    assert _import(str(movie), "--into", str(project), "--json") == 0
    data = json.loads(capsys.readouterr().out)
    (imported,) = data["imported"]
    (record,) = read_sources(project)
    (source,) = imported["sources"]
    assert source["source_id"] == record.source_id
    assert source["movie_id"] == imported["movie_id"] == record.movie_id
    assert source["original_name"] == "a.tif"
    assert imported["created_project"] is True
    assert imported["frame_time"] == {"seconds": 0.0, "origin": "unknown", "verified": False}
    assert data["failed"] == []


def test_a_movie_pair_is_recorded_as_two_sources_with_their_roles(tmp_path: Path, capsys) -> None:
    donor, acceptor = _pair(tmp_path)
    project = tmp_path / "pair.tether"
    code = _import(str(donor), "--acceptor-movie", str(acceptor), "--into", str(project), "--json")
    assert code == 0
    (imported,) = json.loads(capsys.readouterr().out)["imported"]
    roles = [(s["original_name"], s["pair_role"]) for s in imported["sources"]]
    assert roles == [("donor.tif", "donor"), ("acceptor.tif", "acceptor")]
    stored = [r.acquisition.get("pair_role") for r in read_sources(project)]
    assert stored == ["donor", "acceptor"]


def test_a_frame_time_is_recorded_from_you_and_not_verified(tmp_path: Path, capsys) -> None:
    movie = _movie(tmp_path / "a.tif")
    project = tmp_path / "exp.tether"
    assert _import(str(movie), "--into", str(project), "--frame-time", "0.05") == 0
    assert "frame time: 0.05 s, from you, not verified" in capsys.readouterr().out
    (record,) = read_movie_metadata(project).values()
    assert (record.frame_time, record.frame_time_origin, record.frame_time_verified) == (
        0.05,
        "user",
        False,
    )


def test_a_movie_already_in_the_project_is_skipped_so_a_rerun_finishes(
    tmp_path: Path, capsys
) -> None:
    first, second = _movie(tmp_path / "a.tif"), _movie(tmp_path / "b.tif", gain=300.0)
    project = tmp_path / "exp.tether"
    assert _import(str(first), "--into", str(project)) == 0
    (first_id,) = _movie_ids(project)
    capsys.readouterr()
    assert _import(str(first), str(second), "--into", str(project)) == 0
    out = capsys.readouterr().out
    assert f"Skipped a.tif: already in {project} as movie {first_id}" in out
    assert "Imported b.tif" in out
    assert len(_movie_ids(project)) == 2


def test_a_pair_already_in_the_project_is_skipped(tmp_path: Path, capsys) -> None:
    donor, acceptor = _pair(tmp_path)
    project = tmp_path / "pair.tether"
    argv = (str(donor), "--acceptor-movie", str(acceptor), "--into", str(project), "--json")
    assert _import(*argv) == 0
    capsys.readouterr()
    assert _import(*argv) == 0
    (imported,) = json.loads(capsys.readouterr().out)["imported"]
    assert imported["skipped"] is True
    assert [s["pair_role"] for s in imported["sources"]] == ["donor", "acceptor"]
    assert len(_movie_ids(project)) == 1


def test_a_movie_that_fails_is_reported_and_the_next_is_appended(tmp_path: Path, capsys) -> None:
    bad = tmp_path / "bad.tif"
    bad.write_bytes(b"not a movie")
    good = _movie(tmp_path / "b.tif")
    project = tmp_path / "exp.tether"
    assert _import(str(bad), str(good), "--into", str(project)) == 1
    out = capsys.readouterr().out
    assert "Not imported bad.tif:" in out
    assert "Imported b.tif" in out
    assert len(_movie_ids(project)) == 1


def test_a_recipe_step_whose_import_failed_is_a_failed_step(tmp_path: Path) -> None:
    from tether.services.recipe import _result_outcome

    failed = ImportResult(project="p.tether", imported=(), failed=(ImportFailure("m", "x"),))
    assert _result_outcome(failed) == ("1 movie(s) had a failed stage", False)
    assert _result_outcome(ImportResult(project="p.tether", imported=(), failed=())) == ("", False)


@pytest.mark.parametrize(
    ("extra", "message"),
    [
        (["--frame-time", "-1"], "--frame-time"),
        (["--frame-time", "nan"], "--frame-time"),
        (["--acceptor-movie", "x.tif", "b.tif"], "exactly one movie"),
        (["--layout-donor", "left"], "channel_layout"),
    ],
)
def test_a_request_that_cannot_start_exits_2_and_writes_nothing(
    tmp_path: Path, capsys, extra: list[str], message: str
) -> None:
    movie = _movie(tmp_path / "a.tif")
    project = tmp_path / "exp.tether"
    # The options go first, so a second movie in them sits beside the first.
    assert _import(*extra, str(movie), "--into", str(project)) == 2
    assert message in capsys.readouterr().err
    assert not project.exists()


def test_a_profile_cannot_be_combined_with_an_extraction_flag(tmp_path: Path, capsys) -> None:
    movie = _movie(tmp_path / "a.tif")
    profile = tmp_path / "p.json"
    profile.write_text("{}", encoding="utf-8")
    code = _import(
        str(movie), "--into", str(tmp_path / "x.tether"), "--profile", str(profile),
        "--colocalization", "donor-anchored",
    )  # fmt: skip
    assert code == 2
    assert "--profile cannot be combined with --colocalization" in capsys.readouterr().err


def test_the_service_refuses_an_empty_movie_list() -> None:
    with pytest.raises(RequestRefused, match="at least one movie"):
        run_service(ImportRequest(movies=(), into="p.tether"))


def test_an_adapter_mismatch_fails_that_movie_and_the_next_is_appended(
    tmp_path: Path, capsys
) -> None:
    bad = tmp_path / "bad.tif"
    bad.write_bytes(b"not a movie")
    good = _movie(tmp_path / "b.tif")
    project = tmp_path / "exp.tether"
    assert _import(str(bad), str(good), "--into", str(project), "--adapter", "TIFF") == 1
    out = capsys.readouterr().out
    assert "Not imported bad.tif:" in out
    assert "Imported b.tif" in out
    assert len(_movie_ids(project)) == 1


def test_an_unknown_adapter_name_is_refused_before_any_movie_is_read(
    tmp_path: Path, capsys
) -> None:
    movie = _movie(tmp_path / "a.tif")
    project = tmp_path / "exp.tether"
    assert _import(str(movie), "--into", str(project), "--adapter", "NOPE") == 1
    assert "no such reader" in capsys.readouterr().err
    assert not project.exists()


def test_a_tdat_beside_a_detection_choice_is_refused() -> None:
    request = ImportRequest(
        movies=("a.tif",), into="p.tether", tdat="x.tdat", detection_mode="wavelet"
    )
    with pytest.raises(RequestRefused, match="--tdat"):
        run_service(request)


def test_a_movie_of_a_new_size_is_appended_without_hashing_the_project(
    tmp_path: Path, capsys
) -> None:
    project = tmp_path / "exp.tether"
    assert _import(str(_movie(tmp_path / "a.tif")), "--into", str(project)) == 0
    donor, acceptor = _channel(_DONOR), _channel(_DONOR + [1.0, 0.0])
    other = tmp_path / "long.tif"
    stack = np.ascontiguousarray(
        np.broadcast_to(np.hstack([donor, acceptor]), (16, *_HALF[:1], 2 * _HALF[1])),
        dtype=">u2",
    )
    tifffile.imwrite(other, stack, photometric="minisblack", byteorder=">")
    capsys.readouterr()
    assert _import(str(other), "--into", str(project)) == 0
    assert "Imported long.tif" in capsys.readouterr().out
    assert len(_movie_ids(project)) == 2


def _frame_time_note(tmp_path: Path, capsys) -> str:
    movie = _movie(tmp_path / "a.tif")
    project = tmp_path / "exp.tether"
    assert _import(str(movie), "--into", str(project), "--frame-time", "0.05", "--json") == 0
    (imported,) = json.loads(capsys.readouterr().out)["imported"]
    return imported["note"]


def test_a_frame_time_the_file_records_is_kept(tmp_path: Path, capsys, monkeypatch) -> None:
    from tether.services import movie_import

    real = movie_import.read_frame_times

    def from_the_file(project):
        return tuple(
            dataclasses.replace(t, seconds=0.1, origin="file", verified=True) for t in real(project)
        )

    monkeypatch.setattr(movie_import, "read_frame_times", from_the_file)
    assert "the file records a frame time of 0.1 s, which is kept" in _frame_time_note(
        tmp_path, capsys
    )


def test_a_frame_time_that_cannot_take_the_lock_is_a_note(
    tmp_path: Path, capsys, monkeypatch
) -> None:
    from tether.project.core import Project
    from tether.project.lock import LockError

    def held(self, **_kwargs):
        raise LockError("another writer holds the project")

    monkeypatch.setattr(Project, "acquire_lock", held)
    note = _frame_time_note(tmp_path, capsys)
    assert note == "--frame-time was not recorded: another writer holds the project"


def test_a_frame_time_the_store_refuses_is_a_note(tmp_path: Path, capsys, monkeypatch) -> None:
    from tether.services import movie_import
    from tether.services.base import CommandFailed

    def refused(_project, _movie_id, _seconds):
        raise CommandFailed("the store refused it")

    monkeypatch.setattr(movie_import, "give_frame_time", refused)
    assert (
        _frame_time_note(tmp_path, capsys) == "--frame-time was not recorded: the store refused it"
    )


def test_a_frame_time_read_back_that_fails_keeps_the_committed_movie(
    tmp_path: Path, capsys, monkeypatch
) -> None:
    from tether.services import movie_import
    from tether.services.base import CommandFailed

    def unreadable(_project):
        raise CommandFailed("exp.tether: the file could not be read")

    monkeypatch.setattr(movie_import, "read_frame_times", unreadable)
    first, second = _movie(tmp_path / "a.tif"), _movie(tmp_path / "b.tif", gain=300.0)
    project = tmp_path / "exp.tether"
    assert _import(str(first), str(second), "--into", str(project), "--json") == 0
    data = json.loads(capsys.readouterr().out)
    assert [m["movie"] for m in data["imported"]] == [str(first), str(second)]
    assert all("could not be read" in m["note"] for m in data["imported"])
    assert data["failed"] == []
    assert len(_movie_ids(project)) == 2


def test_a_source_read_back_that_fails_keeps_the_committed_movie(
    tmp_path: Path, capsys, monkeypatch
) -> None:
    from tether.project import sources

    def unreadable(_project):
        raise OSError("the file could not be read")

    monkeypatch.setattr(sources, "read_sources", unreadable)
    project = tmp_path / "exp.tether"
    assert _import(str(_movie(tmp_path / "a.tif")), "--into", str(project), "--json") == 0
    (imported,) = json.loads(capsys.readouterr().out)["imported"]
    assert imported["sources"] == []
    assert "could not be read" in imported["note"]
    assert len(_movie_ids(project)) == 1


def _other_groups(path: Path) -> None:
    with h5py.File(path, "w") as f:
        f.create_group("elsewhere")


def _a_movies_table_of_another_layout(path: Path) -> None:
    with h5py.File(path, "w") as f:
        f.create_group("movies").create_dataset("table", data=np.arange(3))


def _not_hdf5(path: Path) -> None:
    path.write_bytes(b"not an HDF5 file")


@pytest.mark.parametrize("make", [_other_groups, _a_movies_table_of_another_layout, _not_hdf5])
def test_a_destination_that_is_not_a_project_is_a_one_line_failure(
    tmp_path: Path, capsys, make
) -> None:
    from tether.project.extract import ExtractionError, add_movie_to_project

    movie = _movie(tmp_path / "a.tif")
    project = tmp_path / "other.h5"
    make(project)
    before = project.read_bytes()
    with pytest.raises(ExtractionError) as refusal:
        # The core's own refusal, which it gives before it asks for the writer lock.
        add_movie_to_project(project, movie, publish_guard=None)
    assert _import(str(movie), "--into", str(project)) == 1
    captured = capsys.readouterr()
    assert f"Not imported a.tif: {refusal.value}" in captured.out.splitlines()
    assert "Traceback" not in captured.out + captured.err
    # Refused before the writer lock is taken, so no .lock or .lock.guard is beside it (#1662).
    assert sorted(p.name for p in tmp_path.iterdir()) == ["a.tif", "other.h5"]
    assert project.read_bytes() == before


def test_a_project_that_cannot_take_a_movie_still_skips_one_it_holds(
    tmp_path: Path, capsys
) -> None:
    first, second = _movie(tmp_path / "a.tif"), _movie(tmp_path / "b.tif", gain=300.0)
    project = tmp_path / "exp.tether"
    assert _import(str(first), "--into", str(project)) == 0
    with h5py.File(project, "a") as f:
        del f["patches/donor"]  # its rows no longer stay aligned with /molecules
    capsys.readouterr()
    assert _import(str(first), str(second), "--into", str(project)) == 1
    out = capsys.readouterr().out
    assert "Skipped a.tif: already in" in out
    assert "Not imported b.tif: cannot append to exp.tether:" in out
    assert "no /patches/donor" in out


def test_an_empty_project_takes_a_movie(tmp_path: Path, capsys) -> None:
    from tether.io.schema import create_project

    project = create_project(tmp_path / "empty.tether")
    assert _import(str(_movie(tmp_path / "a.tif")), "--into", str(project)) == 0
    assert "Imported a.tif" in capsys.readouterr().out
    assert len(_movie_ids(project)) == 1


def test_a_frame_time_another_writer_records_while_the_import_waits_is_kept(
    tmp_path: Path, capsys, monkeypatch
) -> None:
    from tether.project import movie_metadata
    from tether.project.core import Project

    real = Project.acquire_lock

    def another_writer_first(self, **kwargs):
        # Between the import's read of the origin and its lock, another writer records
        # a frame time and confirms it.
        (movie_id,) = read_movie_metadata(self.path)
        movie_metadata.set_frame_time(self.path, movie_id, 0.2)
        movie_metadata.confirm_frame_time(self.path, movie_id)
        return real(self, **kwargs)

    monkeypatch.setattr(Project, "acquire_lock", another_writer_first)
    note = _frame_time_note(tmp_path, capsys)
    assert "a frame time of 0.2 s, which is kept" in note
    (record,) = read_movie_metadata(tmp_path / "exp.tether").values()
    assert (record.frame_time, record.frame_time_origin, record.frame_time_verified) == (
        0.2,
        "user",
        True,
    )


def test_a_movie_another_writer_appends_while_the_import_waits_is_skipped(
    tmp_path: Path, capsys, monkeypatch
) -> None:
    from tether.services import import_movies

    movie = _movie(tmp_path / "a.tif")
    project = tmp_path / "exp.tether"
    assert _import(str(movie), "--into", str(project)) == 0
    (movie_id,) = _movie_ids(project)
    capsys.readouterr()
    real = import_movies._present
    reads: list[str | None] = []

    def not_yet_there(request, path):
        # The read before the lock misses the movie another writer commits meanwhile.
        reads.append(None if not reads else real(request, path))
        return reads[-1]

    monkeypatch.setattr(import_movies, "_present", not_yet_there)
    assert _import(str(movie), "--into", str(project), "--json") == 0
    (imported,) = json.loads(capsys.readouterr().out)["imported"]
    assert (imported["skipped"], imported["movie_id"]) == (True, movie_id)
    assert len(reads) == 2
    assert _movie_ids(project) == [movie_id]


# The two verdicts of the extraction summary that the import keeps (#1631): the advisory
# donor-side check (#646, ADR-0070) and a registration over its RMS gate. The synthetic
# movies have no bleach events and register well, so a test sets them on the summary that
# the core returns.


def _with_verdicts(monkeypatch, *, swapped: bool = True, low_confidence: bool = True) -> None:
    from tether.imaging.side_check import DonorSideCheck
    from tether.project import extract

    check = DonorSideCheck(
        verdict="swapped" if swapped else "consistent",
        n_molecules=12,
        n_consistent=1 if swapped else 9,
        n_swapped=9 if swapped else 1,
    )

    def verdicts(real):
        def wrapped(*args, **kwargs):
            summary = real(*args, **kwargs)
            return dataclasses.replace(
                summary,
                donor_side_check=check,
                low_confidence_registration=low_confidence,
                rms_residual=0.812 if low_confidence else summary.rms_residual,
                rms_gate=0.5,
            )

        return wrapped

    monkeypatch.setattr(extract, "extract_movie", verdicts(extract.extract_movie))
    monkeypatch.setattr(extract, "add_movie_to_project", verdicts(extract.add_movie_to_project))


def test_a_movie_whose_halves_look_swapped_is_a_warning(
    tmp_path: Path, capsys, monkeypatch
) -> None:
    _with_verdicts(monkeypatch, low_confidence=False)
    movie = _movie(tmp_path / "a.tif")
    assert _import(str(movie), "--into", str(tmp_path / "exp.tether"), "--donor-side", "right") == 0
    err = capsys.readouterr().err
    (line,) = [line for line in err.splitlines() if line.startswith("warning:")]
    assert line.startswith("warning: a.tif: 9 of 10 bleach events are consistent with swapped")
    assert "extract this movie again with --donor-side left" in line


def test_a_recipe_step_prints_the_warnings_of_the_import(
    tmp_path: Path, capsys, monkeypatch
) -> None:
    # #2561: the step said "done" and nothing else. The other cases: tests/test_cli_run_warnings.py.
    _with_verdicts(monkeypatch)
    movie = _movie(tmp_path / "a.tif")
    assert _import(str(movie), "--into", str(tmp_path / "one.tether")) == 0
    alone = capsys.readouterr().err
    assert "registration RMS 0.812 px" in alone and "consistent with swapped" in alone

    fields = {"movies": ["a.tif"], "into": "two.tether"}
    steps = [{"command": "import", "version": 1, "fields": fields}]
    recipe = tmp_path / "r.json"
    recipe.write_text(
        json.dumps({"format": "tether-recipe", "version": 1, "steps": steps}), encoding="utf-8"
    )
    assert cli.main(["run", str(recipe)]) == 0
    assert capsys.readouterr() == ("step 1/1 import: done\n", alone)


def test_a_swapped_movie_pair_names_the_pair_remedy(tmp_path: Path, capsys, monkeypatch) -> None:
    _with_verdicts(monkeypatch, low_confidence=False)
    donor, acceptor = _pair(tmp_path)
    project = tmp_path / "pair.tether"
    assert _import(str(donor), "--acceptor-movie", str(acceptor), "--into", str(project)) == 0
    err = capsys.readouterr().err
    (line,) = [line for line in err.splitlines() if line.startswith("warning:")]
    assert "swapped donor and acceptor files" in line
    assert "(acceptor.tif as the movie and donor.tif as --acceptor-movie)" in line
    assert "--donor-side" not in line


def test_a_registration_over_its_gate_is_a_warning(tmp_path: Path, capsys, monkeypatch) -> None:
    _with_verdicts(monkeypatch, swapped=False)
    movie = _movie(tmp_path / "a.tif")
    assert _import(str(movie), "--into", str(tmp_path / "exp.tether")) == 0
    captured = capsys.readouterr()
    (line,) = [line for line in captured.err.splitlines() if line.startswith("warning:")]
    assert line.startswith("warning: a.tif: registration RMS 0.812 px exceeds the 0.5 px gate")
    assert "low-confidence-registration" in line
    # A check that does not warn is one informational line of the report, as extract.
    assert "  donor side: 9 of 10 bleach events agree with the donor side" in captured.out


def test_json_gives_both_verdicts_of_each_imported_movie(
    tmp_path: Path, capsys, monkeypatch
) -> None:
    _with_verdicts(monkeypatch)
    movie = _movie(tmp_path / "a.tif")
    assert _import(str(movie), "--into", str(tmp_path / "exp.tether"), "--json") == 0
    captured = capsys.readouterr()
    (imported,) = json.loads(captured.out)["imported"]
    check = imported["donor_side_check"]
    assert (check["verdict"], check["swapped"], check["n_swapped"], check["n_events"]) == (
        "swapped",
        True,
        9,
        10,
    )
    assert "extract this movie again with --donor-side right" in check["text"]
    registration = imported["registration"]
    assert registration["low_confidence"] is True
    assert (registration["rms_residual"], registration["rms_gate"]) == (0.812, 0.5)
    assert registration["n_control_points"] > 0
    # The warnings go to stderr in --json too, so stdout stays one JSON document.
    assert sum(line.startswith("warning:") for line in captured.err.splitlines()) == 2


def test_a_skipped_movie_has_no_new_verdict(tmp_path: Path, capsys, monkeypatch) -> None:
    movie = _movie(tmp_path / "a.tif")
    project = tmp_path / "exp.tether"
    assert _import(str(movie), "--into", str(project)) == 0
    capsys.readouterr()
    _with_verdicts(monkeypatch)
    assert _import(str(movie), "--into", str(project), "--json") == 0
    captured = capsys.readouterr()
    (imported,) = json.loads(captured.out)["imported"]
    assert imported["skipped"] is True
    assert (imported["donor_side_check"], imported["registration"]) == (None, None)
    assert "warning:" not in captured.err


def test_an_unknown_registration_rms_is_null_in_json(tmp_path: Path, capsys, monkeypatch) -> None:
    # An imported .tmap without control points leaves the RMS unknown (NaN); --json
    # must stay strict JSON, so it is null there (Codex review of PR #1665).
    from tether.project import extract

    real = extract.extract_movie

    def unknown_rms(*args, **kwargs):
        summary = real(*args, **kwargs)
        return dataclasses.replace(
            summary, rms_residual=float("nan"), low_confidence_registration=False
        )

    monkeypatch.setattr(extract, "extract_movie", unknown_rms)
    movie = _movie(tmp_path / "a.tif")
    assert _import(str(movie), "--into", str(tmp_path / "exp.tether"), "--json") == 0

    def refuse(constant: str) -> None:
        raise ValueError(f"not strict JSON: {constant}")

    (imported,) = json.loads(capsys.readouterr().out, parse_constant=refuse)["imported"]
    assert imported["registration"]["rms_residual"] is None
    assert imported["registration"]["low_confidence"] is False


def test_an_infinite_registration_gate_is_null_in_json(tmp_path: Path, capsys, monkeypatch) -> None:
    # A map file's own gate is checked only to be above zero when it loads, so it can be
    # infinite; --json must stay strict JSON, so the gate is null there (CodeRabbit
    # review of PR #1665).
    from tether.project import extract

    real = extract.extract_movie

    def infinite_gate(*args, **kwargs):
        return dataclasses.replace(real(*args, **kwargs), rms_gate=float("inf"))

    monkeypatch.setattr(extract, "extract_movie", infinite_gate)
    movie = _movie(tmp_path / "a.tif")
    assert _import(str(movie), "--into", str(tmp_path / "exp.tether"), "--json") == 0

    def refuse(constant: str) -> None:
        raise ValueError(f"not strict JSON: {constant}")

    (imported,) = json.loads(capsys.readouterr().out, parse_constant=refuse)["imported"]
    assert imported["registration"]["rms_gate"] is None
    assert imported["registration"]["low_confidence"] is False


# A file name that holds a nonprinting character is shown escaped in the report and the
# warnings (#1671), as tether batch shows a recorded movie name (#1616). The movie files are
# named with a bidi override (U+202E), which every platform allows in a file name and which is
# not printable either. Windows refuses a control character in a file name, so a line break or
# an escape sequence is put into the result of a real import instead, and the same report then
# runs on every platform.
_BIDI, _BIDI_SHOWN = "a\u202e.tif", r"a\u202e.tif"


@pytest.mark.parametrize("as_json", [False, True], ids=["text", "json"])
def test_a_nonprinting_file_name_is_escaped_in_the_report_and_the_warnings(
    tmp_path: Path, capsys, monkeypatch, as_json: bool
) -> None:
    _with_verdicts(monkeypatch)
    movie, bad = _movie(tmp_path / _BIDI), tmp_path / f"bad {_BIDI}"
    bad.write_bytes(b"not a movie")
    argv = [str(movie), str(bad), "--into", str(tmp_path / "exp.tether")]
    assert _import(*argv, *(["--json"] if as_json else [])) == 1
    captured = capsys.readouterr()
    err = captured.err.splitlines()
    assert all(line.isprintable() for line in err)
    assert sum(line.startswith(f"warning: {_BIDI_SHOWN}: ") for line in err) == 2
    if not as_json:  # json.dumps escapes the names of --json already, unchanged
        out = captured.out.splitlines()
        assert all(line.isprintable() for line in out)
        assert out[0].startswith(f"Imported {_BIDI_SHOWN} -> ")
        assert f": movie, {_BIDI_SHOWN}, " in out[1] and out[1].endswith(f"path {_BIDI_SHOWN}")
        assert out[-1].startswith(f"Not imported bad {_BIDI_SHOWN}: ")


def test_a_nonprinting_pair_file_name_is_escaped_in_the_pair_remedy(
    tmp_path: Path, capsys, monkeypatch
) -> None:
    _with_verdicts(monkeypatch, low_confidence=False)
    donor, acceptor = _pair(tmp_path)
    donor, acceptor = donor.rename(tmp_path / f"d{_BIDI}"), acceptor.rename(tmp_path / f"c{_BIDI}")
    argv = [str(donor), "--acceptor-movie", str(acceptor), "--into", str(tmp_path / "p.tether")]
    assert _import(*argv) == 0
    err = capsys.readouterr().err.splitlines()
    assert all(line.isprintable() for line in err)
    remedy = f"(c{_BIDI_SHOWN} as the movie and d{_BIDI_SHOWN} as --acceptor-movie)"
    assert any(remedy in line for line in err)
    assert _import(*argv) == 0  # the same pair again is skipped, and named escaped
    out = capsys.readouterr().out.splitlines()
    assert all(line.isprintable() for line in out)
    assert out[0].startswith(f"Skipped d{_BIDI_SHOWN}: ")


def _renamed(result: ImportResult, folder: Path, name: str) -> ImportResult:
    """``result`` as if its movie were ``folder / name``: then skipped once, and one failed."""
    (movie,) = result.imported
    movie = dataclasses.replace(
        movie,
        movie=str(folder / name),
        sources=tuple(
            dataclasses.replace(r, original_name=name, relative_path=name) for r in movie.sources
        ),
    )
    skipped = dataclasses.replace(
        movie, skipped=True, donor_side_check=None, donor_side_note="", registration=None
    )
    bad = folder / f"bad {name}"
    failed = (ImportFailure(movie=str(bad), error=f"cannot read {bad}"),)
    return dataclasses.replace(result, imported=(movie, skipped), failed=failed)


@pytest.mark.parametrize(
    ("name", "shown"),
    [
        ("a\n.tif", r"a\n.tif"),
        ("\x1b[2Ja.tif", r"\x1b[2Ja.tif"),
        ("a\r\t.tif", r"a\r\t.tif"),
    ],
    ids=["line-break", "ansi-escape", "carriage-return-tab"],
)
@pytest.mark.parametrize("as_json", [False, True], ids=["text", "json"])
def test_a_control_character_in_a_file_name_is_escaped_on_every_platform(
    tmp_path: Path, capsys, monkeypatch, name: str, shown: str, as_json: bool
) -> None:
    _with_verdicts(monkeypatch)
    real = cli.run_service
    monkeypatch.setattr(cli, "run_service", lambda request: _renamed(real(request), tmp_path, name))
    argv = [str(_movie(tmp_path / "a.tif")), "--into", str(tmp_path / "exp.tether")]
    assert _import(*argv, *(["--json"] if as_json else [])) == 1
    captured = capsys.readouterr()
    err = captured.err.splitlines()
    assert all(line.isprintable() for line in err)
    assert sum(line.startswith(f"warning: {shown}: ") for line in err) == 2
    if not as_json:
        out = captured.out.splitlines()
        assert all(line.isprintable() for line in out)
        assert out[0].startswith(f"Imported {shown} -> ")
        assert f": movie, {shown}, " in out[1] and out[1].endswith(f"path {shown}")
        assert any(line.startswith(f"Skipped {shown}: ") for line in out)
        assert out[-1].startswith(f"Not imported bad {shown}: ")
        assert out[-1].endswith(f"bad {shown}")  # the error's path, escaped too
