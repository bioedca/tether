# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""Movie pairs and ``--adapter`` on ``tether batch``, and a pair with ``--count-only`` (#1609).

Part 2 of #914. A movie pair is a donor file and an acceptor file of one acquisition (#909),
each one whole channel. ``tether batch --pair DONOR ACCEPTOR`` extracts it as one movie, in
a run with a project for each movie and with ``--into``, and the dry run names both files.
``--adapter NAME`` fails each movie that another reader opens, in the run and in the dry
run. ``tether extract --count-only`` counts a pair instead of refusing it.

The movies are synthetic: one frame of Gaussian spots repeated, with the acceptor copy one
pixel to the right of each donor spot, and one acceptor spot dark, so the two
colocalization rules keep different counts (3 and 4).
"""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

pytest.importorskip("numpy")
pytest.importorskip("scipy")
pytest.importorskip("skimage")
h5py = pytest.importorskip("h5py")
tifffile = pytest.importorskip("tifffile")

import numpy as np  # noqa: E402

from _nd2_synth import write_nd2  # noqa: E402
from tether import cli  # noqa: E402
from tether.imaging.extract import read_traces  # noqa: E402
from tether.io.pair import pair_sha256  # noqa: E402
from tether.project.batch import MovieJob, _describe_donor_side  # noqa: E402
from tether.project.batch_inputs import (  # noqa: E402
    MovieArgumentError,
    describe_appends,
    expand_inputs,
)
from tether.project.extract import _hash_movie, count_molecules_by_rule  # noqa: E402
from tether.project.sources import read_sources  # noqa: E402
from tether.services import BatchRequest, RequestRefused  # noqa: E402
from tether.services import recipe as rc  # noqa: E402
from tether.services.batch import plan  # noqa: E402

_HALF = (64, 48)  # one channel: 48 px wide leaves room for the default 21-px aperture
_DONOR = np.array([[12.0, 12.0], [24.0, 40.0], [16.0, 52.0], [36.0, 26.0]])  # [x, y]
_DARK = 3  # the donor spot whose acceptor is dark
_COUNTS = {"partner-in-both": 3, "donor-anchored": 4}


def _channel(centers: np.ndarray) -> np.ndarray:
    rows, cols = np.mgrid[0 : _HALF[0], 0 : _HALF[1]]
    frame = np.full(_HALF, 80.0)
    for x, y in centers:
        frame += 400.0 * np.exp(-((rows - y) ** 2 + (cols - x) ** 2) / (2.0 * 1.5**2))
    return frame


def _stack(frame: np.ndarray) -> np.ndarray:
    return np.ascontiguousarray(np.broadcast_to(frame, (12, *frame.shape)), dtype=">u2")


def _write(path: Path, frame: np.ndarray) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    tifffile.imwrite(path, _stack(frame), photometric="minisblack", byteorder=">")
    return path


def _channels() -> tuple[np.ndarray, np.ndarray]:
    lit = np.delete(_DONOR, _DARK, axis=0)
    return _channel(_DONOR), _channel(lit + [1.0, 0.0])


@pytest.fixture
def pair(tmp_path: Path) -> tuple[Path, Path]:
    """The donor and acceptor movies of one acquisition, in one folder."""
    donor, acceptor = _channels()
    return (
        _write(tmp_path / "data" / "m_010_donor.tif", donor),
        _write(tmp_path / "data" / "m_010_acceptor.tif", acceptor),
    )


@pytest.fixture
def single(tmp_path: Path) -> Path:
    """One side-by-side movie of the same two channel images (donor on the left)."""
    return _write(tmp_path / "single.tif", np.hstack(_channels()))


def _batch(*argv: str | Path) -> int:
    return cli.main(["batch", *(str(a) for a in argv)])


def _summary_line(text: str, label: str) -> str:
    return next(line for line in text.splitlines() if f"  {label}  " in line)


# --- the inputs ---------------------------------------------------------------------------


def _touch(*paths: Path) -> None:
    for path in paths:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"x")


def test_a_pair_is_sorted_among_the_movies_by_its_donor(tmp_path) -> None:
    b, c, d, z = (tmp_path / n for n in ("b.tif", "c.tif", "d.tif", "z.tif"))
    _touch(b, c, d, z)
    entries = expand_inputs(["b.tif", "d.tif"], [str(c), str(z)], root=tmp_path)
    assert entries == ((b, None), (c, z), (d, None))
    assert expand_inputs([], [str(c), str(z)], root=tmp_path) == ((c, z),)


def test_the_root_is_the_folder_of_the_movies_and_not_of_the_pairs(tmp_path, monkeypatch) -> None:
    """A recipe has read its pair paths from its folder already, so ``root`` is not joined
    to them again: with a relative recipe folder that gave ``proj/proj/d.tif``."""
    monkeypatch.chdir(tmp_path)
    _touch(tmp_path / "proj" / "m.tif", tmp_path / "proj" / "d.tif", tmp_path / "proj" / "a.tif")
    text = json.dumps(
        {
            "format": "tether-recipe",
            "version": 1,
            "steps": [
                {
                    "command": "batch",
                    "version": 1,
                    "fields": {"movies": ["m.tif"], "pairs": ["d.tif", "a.tif"], "out_dir": "o"},
                }
            ],
        }
    )
    recipe = rc.recipe_from_text(text, folder="proj")
    (step,) = recipe.steps
    assert step.request.pairs == (str(Path("proj", "d.tif")), str(Path("proj", "a.tif")))
    root = recipe.folder
    entries = expand_inputs(step.batch_movies, step.request.pairs, root=root)
    assert entries == (
        (Path("proj", "d.tif"), Path("proj", "a.tif")),
        (Path("proj", "m.tif"), None),
    )


@pytest.mark.parametrize(
    ("movies", "pairs", "message"),
    [
        ([], ["d.tif"], "a movie pair is two files"),
        (
            [],
            ["d.tif", "missing.tif"],
            "the acceptor movie 'missing.tif' of a movie pair is missing",
        ),
        ([], ["sub", "a.tif"], "the donor movie 'sub' of a movie pair is a folder"),
        ([], ["d.tif", "d.tif"], "the donor and acceptor movies of a pair are one file"),
        ([], ["d.tif", "hard.tif"], "the donor and acceptor movies of a pair are one file"),
        ([], ["d.tif", "a.tif", "e.tif", "a.tif"], "'a.tif' is the acceptor movie of a pair and"),
        (
            [],
            ["d.tif", "a.tif", "hard.tif", "e.tif"],
            "'hard.tif' is the donor movie of a pair and also a file of the pair 'd.tif'",
        ),
        (["d.tif"], ["d.tif", "a.tif"], "'d.tif' is the donor movie of a pair and also the movie"),
        (["d.tif"], ["hard.tif", "a.tif"], "'hard.tif' is the donor movie of a pair and also the"),
    ],
    ids=[
        "odd",
        "missing",
        "folder",
        "one-file",
        "hard-link",
        "two-pairs",
        "hard-link-in-two-pairs",
        "also-a-movie",
        "hard-link-also-a-movie",
    ],
)
def test_a_pair_that_is_not_two_new_files_is_refused(
    tmp_path, monkeypatch, movies, pairs, message
) -> None:
    monkeypatch.chdir(tmp_path)  # a pair path is read from the working folder
    _touch(tmp_path / "d.tif", tmp_path / "a.tif", tmp_path / "e.tif", tmp_path / "sub" / "m.tif")
    try:
        os.link(tmp_path / "d.tif", tmp_path / "hard.tif")  # another path of the same file
    except OSError:
        if "hard.tif" in pairs:
            pytest.skip("this file system makes no hard link")
    with pytest.raises(MovieArgumentError, match=message):
        expand_inputs(movies, pairs, root=tmp_path)


def test_the_new_job_fields_keep_the_positions_of_the_older_ones() -> None:
    job = MovieJob("d.tif", "out.tether", None, None, "sample")
    assert job.name == "sample"
    assert job.acceptor_path is None and job.adapter is None
    pair = MovieJob("d.tif", "out.tether", acceptor_path="a.tif", adapter="TIFF")
    assert pair.files() == (Path("d.tif"), Path("a.tif"))
    assert pair.pair_kwargs() == {"acceptor_movie": Path("a.tif")}


def test_the_command_line_pairs_and_adapter_fill_the_request() -> None:
    parser = cli.build_parser()
    argv = ["batch", "--pair", "d.tif", "a.tif", "--pair", "e.tif", "f.tif", "-d", "out"]
    request = cli._batch_request(parser.parse_args([*argv, "--adapter", "TIFF"]))
    assert request.movies == ()
    assert request.pairs == ("d.tif", "a.tif", "e.tif", "f.tif")
    assert request.adapter == "TIFF"
    plain = cli._batch_request(parser.parse_args(["batch", "m.tif", "-d", "out"]))
    assert plain.pairs == () and plain.adapter is None


def test_a_recipe_reads_the_pairs_relative_to_its_folder(tmp_path) -> None:
    step = {"command": "batch", "version": 1}
    step["fields"] = {"movies": [], "pairs": ["d.tif", "in/a.tif"], "out_dir": "out"}
    path = tmp_path / "recipe.json"
    path.write_text(json.dumps({"format": "tether-recipe", "version": 1, "steps": [step]}))
    (read,) = rc.read_recipe(path).steps
    assert read.request.pairs == (str(tmp_path / "d.tif"), str(tmp_path / "in" / "a.tif"))
    saved = rc.write_recipe(tmp_path / "saved.json", [read.request])
    fields = json.loads(saved.read_text(encoding="utf-8"))["steps"][0]["fields"]
    assert fields["pairs"] == ["d.tif", "in/a.tif"]


@pytest.mark.parametrize(
    ("extra", "message"),
    [
        (["--tmap", "shared.tmap"], "--pair cannot be combined with --tmap"),
        (["--channel-layout", "top-bottom"], "--pair cannot be combined with a channel layout"),
        (["--adapter", "Betamax"], "--adapter 'Betamax': no such reader; the readers are"),
    ],
    ids=["tmap", "layout", "unknown-reader"],
)
@pytest.mark.parametrize("dry_run", [False, True], ids=["run", "dry-run"])
def test_what_every_pair_would_refuse_stops_the_run_before_it_writes(
    tmp_path, pair, extra, message, dry_run, capsys
) -> None:
    out = tmp_path / "out"
    flags = ["--dry-run"] if dry_run else []
    assert _batch("--pair", *pair, "-d", out, "--no-idealize", *extra, *flags) == 2
    assert message in capsys.readouterr().err
    assert not out.exists()


def test_a_batch_with_neither_a_movie_nor_a_pair_is_refused(tmp_path, capsys) -> None:
    assert _batch("-d", tmp_path / "out") == 2
    assert "a batch needs at least one movie or movie pair (--pair)" in capsys.readouterr().err
    with pytest.raises(RequestRefused, match="a movie pair is two files"):
        plan(BatchRequest(movies=(), pairs=("d.tif",), out_dir=str(tmp_path / "out")))


# --- a pair in a run with a project for each movie -----------------------------------------


def test_a_pair_is_extracted_as_one_acquisition_and_resumes_from_its_checkpoint(
    tmp_path, pair, single, capsys
) -> None:
    d, a = pair
    out = tmp_path / "out"
    argv = [single, "--pair", d, a, "-d", out, "--no-idealize"]
    assert _batch(*argv, "--dry-run") == 0
    planned = capsys.readouterr().out
    assert f"  {d} + {a} -> {out / 'm_010_donor.tether'}  [new]" in planned
    assert f"  {single} -> {out / 'single.tether'}  [new]" in planned

    assert _batch(*argv) == 0
    report = capsys.readouterr().out
    row = _summary_line(report, "m_010_donor")
    assert "extract=done correct=done" in row
    assert row.endswith("pair=m_010_donor.tif + m_010_acceptor.tif")  # the row names both files
    assert "pair=" not in _summary_line(report, "single")
    project = out / "m_010_donor.tether"
    with h5py.File(project, "r") as f:
        (row,) = f["movies/table"][:]
    assert row["sha256"].decode() == pair_sha256(_hash_movie(d)[0], _hash_movie(a)[0])
    roles = {r.original_name: r.acquisition.get("pair_role") for r in read_sources(project)}
    assert roles == {d.name: "donor", a.name: "acceptor"}
    # The pair's traces are those of tether extract with --acceptor-movie.
    reference = tmp_path / "reference.tether"
    assert cli.main(["extract", str(d), "--acceptor-movie", str(a), "-o", str(reference)]) == 0
    expected, got = read_traces(reference), read_traces(project)
    assert expected.keys() == got.keys()
    for name in expected:
        assert np.array_equal(got[name], expected[name]), name
    log = (out / "batch-log.jsonl").read_text(encoding="utf-8").splitlines()
    details = [json.loads(line).get("detail") for line in log]  # JSON escapes "\\" paths
    assert f"{d} + {a} -> {project}" in details

    # A second run finds the pair by the checksum of the pair, and skips it.
    capsys.readouterr()
    assert _batch(*argv, "--dry-run") == 0
    assert f"  {d} + {a} -> {project}  [exists, complete: will be skipped]" in (
        capsys.readouterr().out
    )
    assert _batch(*argv) == 0
    assert "extract=skipped correct=skipped" in _summary_line(
        capsys.readouterr().out, "m_010_donor"
    )


def test_the_donor_movie_alone_does_not_resume_the_checkpoint_of_its_pair(
    tmp_path, pair, capsys
) -> None:
    d, a = pair
    out = tmp_path / "out"
    assert _batch("--pair", d, a, "-d", out, "--no-idealize") == 0
    capsys.readouterr()
    pair_named = "extracted from ../data/m_010_donor.tif + ../data/m_010_acceptor.tif"
    assert _batch(d, "-d", out, "--no-idealize", "--dry-run") == 0
    assert f"[exists, {pair_named}: will fail" in capsys.readouterr().out
    assert _batch(d, "-d", out, "--no-idealize") == 1
    assert f"{out / 'm_010_donor.tether'} was {pair_named}, not from {d};" in (
        capsys.readouterr().out
    )


# --- a pair with --into --------------------------------------------------------------------


def test_a_pair_goes_into_one_project_beside_a_movie_and_is_skipped_on_a_rerun(
    tmp_path, pair, single, capsys
) -> None:
    d, a = pair
    project = tmp_path / "experiment.tether"
    argv = [single, "--pair", d, a, "--into", project, "--no-idealize"]
    assert _batch(*argv, "--dry-run") == 0
    planned = capsys.readouterr().out
    assert f"  {d} + {a} -> {project}  [new project: will be created with this movie]" in planned
    assert f"  {single} -> {project}  [will be appended]" in planned

    assert _batch(*argv) == 0
    capsys.readouterr()
    with h5py.File(project, "r") as f:
        hashes = {row["sha256"].decode() for row in f["movies/table"][:]}
    assert hashes == {pair_sha256(_hash_movie(d)[0], _hash_movie(a)[0]), _hash_movie(single)[0]}

    assert _batch(*argv, "--dry-run") == 0
    planned = capsys.readouterr().out
    assert f"  {d} + {a} -> {project}  [already in the project as movie" in planned
    assert _batch(*argv) == 0
    report = capsys.readouterr().out
    assert "extract=skipped" in _summary_line(report, "m_010_donor")
    assert "extract=skipped" in _summary_line(report, "single")


# --- --adapter ------------------------------------------------------------------------------


@pytest.fixture
def nd2(tmp_path: Path) -> Path:
    frames = np.hstack(_channels()).astype(np.uint16)
    return write_nd2(tmp_path / "a_other.nd2", np.broadcast_to(frames, (12, *frames.shape)).copy())


def test_adapter_fails_the_movie_another_reader_opens_and_the_run_goes_on(
    tmp_path, single, nd2, capsys
) -> None:
    out = tmp_path / "out"
    argv = [nd2, single, "-d", out, "--no-idealize", "--adapter", "tiff"]
    refusal = "a_other.nd2 is opened by the ND2 reader, not tiff"
    assert _batch(*argv, "--dry-run") == 0
    planned = capsys.readouterr().out
    assert f"  {nd2} -> {out / 'a_other.tether'}  [will fail: {refusal}" in planned
    assert f"  {single} -> {out / 'single.tether'}  [new]" in planned
    assert "adapter=tiff" in planned

    assert _batch(*argv) == 1
    report = capsys.readouterr().out
    assert f"extract=failed({refusal}" in _summary_line(report, "a_other")
    assert "extract=done" in _summary_line(report, "single")
    assert not (out / "a_other.tether").exists()


def test_adapter_checks_both_files_of_a_pair(tmp_path, pair, nd2, capsys) -> None:
    out = tmp_path / "out"
    assert _batch("--pair", *pair, "-d", out, "--no-idealize", "--adapter", "ND2") == 1
    report = capsys.readouterr().out
    assert "m_010_donor.tif is opened by the TIFF reader, not ND2" in report
    assert not (out / "m_010_donor.tether").exists()
    # The reader accepts the donor and refuses the acceptor: the acceptor is checked too.
    mixed = ["--pair", pair[0], nd2, "-d", out, "--no-idealize", "--adapter", "TIFF"]
    refusal = "a_other.nd2 is opened by the ND2 reader, not TIFF"
    assert _batch(*mixed, "--dry-run") == 0
    assert f"[will fail: {refusal}" in capsys.readouterr().out
    assert _batch(*mixed) == 1
    assert f"extract=failed({refusal}" in capsys.readouterr().out
    assert not (out / "m_010_donor.tether").exists()
    assert _batch("--pair", *pair, "-d", out, "--no-idealize", "--adapter", "TIFF") == 0


def test_the_reader_check_comes_before_the_destination_claim(tmp_path, single, capsys) -> None:
    """With ``--overwrite --policy fail`` the run claims the destination before it reads the
    checkpoint; the reader check comes first, so the run gives the dry run's reason."""
    from tether.project import lock

    out = tmp_path / "out"
    assert _batch(single, "-d", out, "--no-idealize") == 0
    capsys.readouterr()
    argv = [single, "-d", out, "--no-idealize", "--overwrite", "--policy", "fail"]
    held = lock.acquire(out / "single.tether")  # another writer holds the project
    try:
        assert _batch(*argv, "--adapter", "ND2") == 1
        report = capsys.readouterr().out
        assert "extract=failed(single.tif is opened by the TIFF reader, not ND2" in report
        assert "held by" not in _summary_line(report, "single")
    finally:
        lock.release(out / "single.tether", held)


def test_a_run_whose_every_movie_the_reader_refuses_runs_no_project_stage(
    tmp_path, single, capsys
) -> None:
    project = tmp_path / "experiment.tether"
    argv = [single, "--into", project, "--no-idealize", "--adapter", "ND2"]
    assert _batch(*argv, "--dry-run") == 0
    planned = capsys.readouterr().out
    assert "Project: will not run: every movie fails the reader check (--adapter)" in planned
    assert "the start of each file to check its reader" in planned
    assert _batch(*argv) == 1
    assert "correct=blocked" in _summary_line(capsys.readouterr().out, "single")
    assert not project.exists()


def test_with_into_the_first_movie_the_reader_accepts_creates_the_project(
    tmp_path, single, nd2, capsys
) -> None:
    project = tmp_path / "experiment.tether"
    argv = [nd2, single, "--into", project, "--no-idealize", "--adapter", "TIFF"]
    assert _batch(*argv, "--dry-run") == 0
    planned = capsys.readouterr().out
    assert f"  {nd2} -> {project}  [will fail: a_other.nd2 is opened by the ND2 reader" in planned
    assert f"  {single} -> {project}  [new project: will be created with this movie]" in planned
    assert _batch(*argv) == 1
    report = capsys.readouterr().out
    assert "extract=failed(a_other.nd2 is opened by the ND2 reader" in report
    with h5py.File(project, "r") as f:
        assert [row["sha256"].decode() for row in f["movies/table"][:]] == [_hash_movie(single)[0]]


def test_a_refused_movie_is_never_the_one_that_creates_the_project(tmp_path) -> None:
    project = tmp_path / "absent.tether"
    actions = describe_appends(
        project, [tmp_path / "a.tif", tmp_path / "b.tif"], refusals=["no reader", None]
    )
    assert actions == ["will fail: no reader", "new project: will be created with this movie"]


# --- the donor-side check of a pair -----------------------------------------------------------


def test_swapped_files_of_a_pair_are_remedied_by_exchanging_them() -> None:
    from tether.imaging.side_check import VERDICT_SWAPPED, DonorSideCheck

    record = DonorSideCheck(verdict=VERDICT_SWAPPED, n_molecules=9, n_consistent=1, n_swapped=8)
    stored = {**record.to_dict(), "extracted_donor_side": "left", "registration_source": "native"}
    job = MovieJob("d.tif", "out/d.tether", acceptor_path="a.tif")
    text = _describe_donor_side(stored, job)
    assert text == (
        "8 of 9 bleach events are consistent with swapped donor and acceptor files; run the "
        "pair again with the two files exchanged (--pair a.tif d.tif, or tether extract a.tif "
        "--acceptor-movie d.tif -o OUTPUT.tether)"
    )
    assert "--donor-side" in _describe_donor_side(stored, MovieJob("m.tif", "out/m.tether"))
    assert "recipe" not in text  # with no recipe the remedy reads as before (#1730)


def test_swapped_files_of_a_pair_exchange_their_recipe_flags_too() -> None:
    """#1730: the pair advisory reads the recorded recipes and moves them with the files."""
    from tether.imaging.side_check import VERDICT_SWAPPED, DonorSideCheck
    from tether.project.batch import _donor_side_from_profile

    record = DonorSideCheck(verdict=VERDICT_SWAPPED, n_molecules=9, n_consistent=1, n_swapped=8)
    profile = {
        "donor_side_check": record.to_dict(),
        "donor_side": "left",
        "registration_source": "native",
        "channel_layout": None,
        "channel_recipes": {
            "donor": "none",
            "acceptor": "flip h",
            "donor_cut": "crop 1 1 64 48",
            "acceptor_cut": "crop 1 1 64 48",
            "map": "native",
        },
    }
    stored = _donor_side_from_profile(profile)
    job = MovieJob("d.tif", "out/d.tether", acceptor_path="a.tif")
    assert _describe_donor_side(stored, job) == (
        "8 of 9 bleach events are consistent with swapped donor and acceptor files; run the "
        "pair again with the two files exchanged (--pair a.tif d.tif, or tether extract a.tif "
        "--acceptor-movie d.tif -o OUTPUT.tether), and with --donor-recipe and --acceptor-recipe "
        "exchanged (--donor-recipe 'flip h' --acceptor-recipe none)"
    )


def test_an_exchanged_rerun_of_a_pair_adds_a_movie_and_keeps_the_swapped_one(
    tmp_path, pair, capsys, monkeypatch
) -> None:
    """#1729: what ``docs/cli.md`` says the remedy for a swapped pair does to a project.

    The roles are part of the checksum of a pair, so the exchanged pair is another movie. With
    a project for each movie it gets a project named after its new donor file, and with
    ``--into`` it is appended beside the swapped one. ``tether extract`` runs the form the
    advisory names as written, and reads ``--pair`` as the start of ``--pair-tol``.
    """
    from tether.imaging.side_check import VERDICT_SWAPPED, DonorSideCheck

    d, a = pair
    out = tmp_path / "out"
    assert _batch("--pair", d, a, "-d", out, "--no-idealize") == 0
    assert _batch("--pair", a, d, "-d", out, "--no-idealize") == 0
    assert {p.name for p in out.glob("*.tether")} == {
        "m_010_donor.tether",
        "m_010_acceptor.tether",
    }
    project = tmp_path / "experiment.tether"
    assert _batch("--pair", d, a, "--into", project, "--no-idealize") == 0
    assert _batch("--pair", a, d, "--into", project, "--no-idealize") == 0
    with h5py.File(project, "r") as f:
        hashes = [row["sha256"].decode() for row in f["movies/table"][:]]
    donor, acceptor = _hash_movie(d)[0], _hash_movie(a)[0]
    assert len(hashes) == 2  # appended, not skipped as the pair already in the project
    assert pair_sha256(donor, acceptor) != pair_sha256(acceptor, donor)
    assert sorted(hashes) == sorted([pair_sha256(donor, acceptor), pair_sha256(acceptor, donor)])

    # The advisory names the files without their folder, so run its form from that folder.
    record = DonorSideCheck(verdict=VERDICT_SWAPPED, n_molecules=9, n_consistent=1, n_swapped=8)
    stored = {**record.to_dict(), "extracted_donor_side": "left", "registration_source": "native"}
    advisory = _describe_donor_side(stored, MovieJob(d, out / "m.tether", acceptor_path=a))
    form = advisory.split("or tether extract ", 1)[1].split(")", 1)[0].split()
    assert form == [a.name, "--acceptor-movie", d.name, "-o", "OUTPUT.tether"]
    monkeypatch.chdir(d.parent)
    assert cli.main(["extract", *form]) == 0
    assert (d.parent / "OUTPUT.tether").is_file()
    capsys.readouterr()
    with pytest.raises(SystemExit):
        cli.main(["extract", "--pair", str(a), str(d), "-o", str(tmp_path / "x.tether")])
    assert "argument --pair-tol: invalid float value" in capsys.readouterr().err


# --- --count-only with a pair ----------------------------------------------------------------


def test_a_pair_counts_what_its_extraction_keeps_under_each_rule(tmp_path, pair, single) -> None:
    d, a = pair
    before = sorted(tmp_path.rglob("*"))
    assert count_molecules_by_rule(d, acceptor_movie=a) == _COUNTS
    assert sorted(tmp_path.rglob("*")) == before
    assert count_molecules_by_rule(single) == _COUNTS
    from tether.services import ExtractRequest, run

    result = run(
        ExtractRequest(movie=str(d), output=str(tmp_path / "p.tether"), acceptor_movie=str(a))
    )
    assert dict(result.rule_counts) == _COUNTS


def test_a_pair_count_runs_the_channel_recipes_its_extraction_runs(tmp_path, capsys) -> None:
    # The acceptor file is stored flipped and the recipe turns it back (#1436), so the count
    # of the pair runs the recipe as its extraction does: without it, nothing registers.
    from tether.imaging.recipe import ChannelRecipe
    from tether.project.extract import ExtractionError

    donor, acceptor = _channels()
    d = _write(tmp_path / "d.tif", donor)
    flipped = _write(tmp_path / "flipped.tif", acceptor[:, ::-1])
    recipe = ChannelRecipe.parse("flip h")
    assert count_molecules_by_rule(d, acceptor_movie=flipped, acceptor_recipe=recipe) == _COUNTS
    with pytest.raises(ExtractionError, match="registration failed"):
        count_molecules_by_rule(d, acceptor_movie=flipped)
    argv = ["extract", str(d), "--acceptor-movie", str(flipped), "-o", str(tmp_path / "x")]
    assert cli.main([*argv, "--acceptor-recipe", "flip h", "--count-only"]) == 0
    assert "  partner-in-both: 3 (selected)" in capsys.readouterr().out


def test_count_only_with_a_pair_prints_both_counts(tmp_path, pair, capsys) -> None:
    d, a = pair
    out = tmp_path / "never.tether"
    argv = ["extract", str(d), "--acceptor-movie", str(a), "-o", str(out), "--count-only"]
    assert cli.main([*argv, "--adapter", "TIFF"]) == 0
    printed = capsys.readouterr().out
    assert "  partner-in-both: 3 (selected)" in printed
    assert "  donor-anchored: 4" in printed
    assert not out.exists()
