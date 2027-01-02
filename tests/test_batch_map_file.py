# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""A batch takes a channel map file, a condition and a frame time (#2644).

Each of the three goes to every movie of the run with the meaning that it has for ``tether
extract``, on small synthetic movies with the real extraction:

* a map file gives each movie the registration that ``tether extract`` gives it;
* a condition and a frame time are recorded for each movie, and without them nothing changes;
* values that no movie could take are refused before the first movie;
* a recipe holds the three, and a recipe that was saved before them still runs.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

for _module in ("h5py", "numpy", "scipy", "skimage", "tifffile"):
    pytest.importorskip(_module)

import h5py  # noqa: E402
import numpy as np  # noqa: E402
import tifffile  # noqa: E402

import test_extract_cli as helpers  # noqa: E402
from tether.imaging.calibrate import read_calibration, save_map  # noqa: E402
from tether.project.batch import MovieJob, _describe_donor_side  # noqa: E402, PLC2701
from tether.project.batch import _donor_side_from_profile as _from_profile  # noqa: E402, PLC2701
from tether.project.extract import extract_movie  # noqa: E402
from tether.services import extract as extract_service  # noqa: E402
from tether.services.base import RequestRefused  # noqa: E402
from tether.services.batch import BatchRequest, plan, run  # noqa: E402
from tether.services.extract import ExtractRequest  # noqa: E402
from tether.services.movie_import import read_frame_times  # noqa: E402
from tether.services.recipe import read_recipe, run_recipe, write_recipe  # noqa: E402


def make_map(folder: Path) -> Path:
    """Fit a map on a movie of its own in ``folder``, and save it as a map file there."""
    folder.mkdir(parents=True, exist_ok=True)
    project = folder / "beads.tether"
    summary = extract_movie(helpers._make_movie(folder, name="beads.tif"), project)
    return save_map(read_calibration(project, summary.calibration_id), folder / "beads.npz")


def _movies(tmp_path: Path) -> list[Path]:
    """Two movies of two conditions whose files record no frame time."""
    data = tmp_path / "data"
    data.mkdir()
    return [
        helpers._make_movie(data, name=name, acceptor_amp=amp)
        for name, amp in (("Bla_wt_010.tif", 300.0), ("Bla_mutant_011.tif", 340.0))
    ]


def _text(value: object) -> object:
    return value.decode() if isinstance(value, bytes) else value


def movie_records(project: Path) -> dict[str, dict[str, object]]:
    """Return what ``project`` records of each movie, by the file name of the movie.

    That is its registration, its extraction profile, its condition, its frame time and the
    places and traces of its molecules; the ids that each project makes new are left out.
    """
    found: dict[str, dict[str, object]] = {}
    times = {time.movie_id: (time.seconds, time.origin) for time in read_frame_times(project)}
    with h5py.File(project, "r") as f:
        movies, molecules = f["movies/table"][:], f["molecules/table"][:]
        conditions = {_text(row["condition_id"]) for row in f["conditions/table"][:]}
        for movie in movies:
            own = molecules["movie_id"] == movie["movie_id"]
            calibration = f["calibration"][_text(movie["calibration_id"])]
            profile = json.loads(
                _text(f["settings/extraction/movies"].attrs[_text(movie["movie_id"])])
            )
            ids = {_text(value) for value in molecules["condition_id"][own]}
            registration: dict[str, object] = {
                key: np.asarray(value).tolist() for key, value in calibration.attrs.items()
            }
            calibration.visititems(
                lambda name, item, into=registration: (
                    into.update({name: item[()].tolist()})
                    if isinstance(item, h5py.Dataset)
                    else None
                )
            )
            found[Path(str(_text(movie["uri"]))).name] = {
                "registration": registration,
                "profile": profile,
                "condition": ids,
                "named": ids <= conditions,
                "frame_time": times[str(_text(movie["movie_id"]))],
                "donor_xy": molecules["donor_xy"][own].tolist(),
                "acceptor_xy": molecules["acceptor_xy"][own].tolist(),
                "traces": f["traces/donor_corrected"][own].tolist(),
            }
    return found


def _extracted_alone(movies: list[Path], folder: Path, **options) -> dict[str, dict[str, object]]:
    """Return the records of ``movies``, each extracted as ``tether extract`` does."""
    folder.mkdir()
    records: dict[str, dict[str, object]] = {}
    for movie in movies:
        out = folder / f"{movie.stem}.tether"
        extract_service.run(ExtractRequest(movie=str(movie), output=str(out), **options))
        records |= movie_records(out)
    return records


def _names(movies: list[Path]) -> tuple[str, ...]:
    return tuple(map(str, movies))


# --- the map file, the condition and the frame time --------------------------------


@pytest.mark.parametrize("into", [False, True], ids=["out-dir", "into"])
def test_each_movie_of_a_batch_is_as_extracted_alone(tmp_path, into) -> None:
    movies = _movies(tmp_path)
    given = {
        "map_path": str(make_map(tmp_path / "map")),
        "condition": "ribosome",
        "frame_time": 0.25,
    }
    alone = _extracted_alone(movies, tmp_path / "alone", **given)
    out = tmp_path / "out"
    where = {"into": str(out / "all.tether")} if into else {"out_dir": str(out)}

    result = run(BatchRequest(movies=_names(movies), idealize=False, **where, **given))

    assert result.summary.n_ok == 2, result.summary.format_report()
    records: dict[str, dict[str, object]] = {}
    for project in {movie.job.output_path for movie in result.summary.results}:
        records |= movie_records(project)
    assert records == alone
    for record in records.values():
        assert record["profile"]["registration_source"] == "map-file"
        assert record["profile"]["map_source"] == "beads.npz"
        assert (record["frame_time"], record["named"]) == ((0.25, "user"), True)


def test_without_the_three_a_batch_keeps_the_file_name_and_the_file(tmp_path) -> None:
    movies = _movies(tmp_path)
    alone = _extracted_alone(movies, tmp_path / "alone")
    project = tmp_path / "all.tether"
    run(BatchRequest(movies=_names(movies), into=str(project), idealize=False))
    records = movie_records(project)
    for name, record in alone.items():
        # The correction names the conditions of a batch, so the row is there after one.
        assert {**records[name], "named": None} == {**record, "named": None}
        assert record["frame_time"] == (0.0, "unknown")
        assert record["profile"]["registration_source"] == "native"
    assert records[movies[0].name]["condition"] != records[movies[1].name]["condition"]
    job = MovieJob(movie_path=movies[0], output_path=project)
    assert job.map_and_movie_kwargs() == {}  # the extraction is called as before


def test_a_frame_time_that_the_file_records_is_kept(tmp_path) -> None:
    movies = _movies(tmp_path)
    frames = tifffile.imread(movies[0]).astype(np.uint16)
    tifffile.imwrite(movies[0], frames, imagej=True, metadata={"axes": "TYX", "finterval": 0.1})
    project = tmp_path / "all.tether"
    run(BatchRequest(movies=_names(movies), into=str(project), idealize=False, frame_time=0.25))
    records = movie_records(project)
    (kept, origin), given = (records[movie.name]["frame_time"] for movie in movies)
    assert (kept, origin) == (pytest.approx(0.1), "file")
    assert given == (0.25, "user")


def test_a_map_file_that_cannot_be_used_fails_its_movies_and_not_the_run(tmp_path) -> None:
    junk = tmp_path / "junk.npz"
    junk.write_bytes(b"not a map")
    movies = _movies(tmp_path)
    request = BatchRequest(
        movies=_names(movies), into=str(tmp_path / "p.tether"), map_path=str(junk), idealize=False
    )
    results = run(request).summary.results
    assert len(results) == 2
    for result in results:
        [failure] = result.failures
        assert "could not use --map junk.npz" in failure.error
        assert failure.window_error.startswith("could not use the channel map file junk.npz")


# --- what is refused, and the dry run -----------------------------------------------


@pytest.mark.parametrize(
    ("options", "message"),
    [
        ({"tmap": "run.tmap"}, r"--tmap \(run\.tmap\) and --map \(beads\.npz\)"),
        ({"channel_layout": "top-bottom"}, "channel_layout and --map both set the channel split"),
        ({"map_frame_steps": "rotate 90"}, "--map-frame-steps is the default frame steps of"),
        ({"condition": "  "}, "condition must be a name"),
        ({"frame_time": 0.0}, "frame_time must be a finite number of seconds above zero"),
        ({"frame_time": float("nan")}, "frame_time must be a finite number of seconds above"),
    ],
)
def test_values_that_no_movie_can_take_are_refused_before_the_first(
    tmp_path, options, message
) -> None:
    out = tmp_path / "out"
    request = BatchRequest(
        movies=_names(_movies(tmp_path)), out_dir=str(out), map_path="beads.npz", **options
    )
    for command in (plan, run):
        with pytest.raises(RequestRefused, match=message):
            command(request)
    assert not out.exists()


def test_the_dry_run_names_the_three(tmp_path) -> None:
    movies = _names(_movies(tmp_path))
    shown = plan(
        BatchRequest(
            movies=movies,
            out_dir="out",
            idealize=False,
            map_path="beads.npz",
            condition="ribosome",
            frame_time=0.25,
        )
    ).settings
    assert "map=beads.npz, condition=ribosome (every movie), frame-time=0.25s" in shown
    assert "channel-layout=from map file" in shown and "donor-side" not in shown
    plain = plan(BatchRequest(movies=movies, out_dir="out", idealize=False)).settings
    assert "map=" not in plain.replace("tmap=", "")
    assert "condition=" not in plain and "frame-time=" not in plain


def test_the_remedy_for_swapped_halves_names_the_map_file() -> None:
    check = {"verdict": "swapped", "n_events": 20, "n_swapped": 20}
    record = _from_profile(
        {
            "donor_side": "left",
            "registration_source": "map-file",
            "map_source": "beads.npz",
            "donor_side_check": check,
        }
    )
    text = _describe_donor_side(record)
    assert "the map file beads.npz" in text and "--donor-side right" not in text
    native = _describe_donor_side(_from_profile({"donor_side_check": check}))
    assert native.endswith("extract this movie again with --donor-side right")


# --- recipes --------------------------------------------------------------------------


def test_a_recipe_holds_the_three_and_finds_the_map_from_its_own_folder(
    tmp_path, monkeypatch
) -> None:
    movies = _movies(tmp_path)
    map_file = make_map(tmp_path / "map")
    project = tmp_path / "all.tether"
    request = BatchRequest(
        movies=_names(movies),
        into=str(project),
        idealize=False,
        map_path=str(map_file),
        condition="ribosome",
        frame_time=0.25,
    )
    recipe = write_recipe(tmp_path / "queue.json", [request])
    fields = json.loads(recipe.read_text(encoding="utf-8"))["steps"][0]["fields"]
    assert fields["map_path"] == "map/beads.npz"
    assert (fields["condition"], fields["frame_time"]) == ("ribosome", 0.25)

    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    monkeypatch.chdir(elsewhere)
    run_recipe(read_recipe(recipe))
    for record in movie_records(project).values():
        assert record["profile"]["map_source"] == "beads.npz"
        assert record["frame_time"] == (0.25, "user")


def test_a_recipe_from_before_the_three_still_runs(tmp_path) -> None:
    movies = _movies(tmp_path)
    project = tmp_path / "all.tether"
    request = BatchRequest(movies=_names(movies), into=str(project), idealize=False)
    recipe = write_recipe(tmp_path / "old.json", [request])
    data = json.loads(recipe.read_text(encoding="utf-8"))
    for name in ("map_path", "condition", "frame_time"):
        del data["steps"][0]["fields"][name]
    recipe.write_text(json.dumps(data), encoding="utf-8")

    run_recipe(read_recipe(recipe))
    records = movie_records(project)
    assert sorted(records) == sorted(movie.name for movie in movies)
    assert {record["profile"]["registration_source"] for record in records.values()} == {"native"}
