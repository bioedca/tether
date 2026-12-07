# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""The layout, pair and adapter options of ``tether extract`` and ``tether batch`` (#914).

Part 1 of #914: ``--channel-layout``, ``--layout-donor``, ``--donor-rect`` and
``--acceptor-rect`` on both commands, and ``--acceptor-movie`` and ``--adapter`` on
``tether extract``. The movies are synthetic: one frame of Gaussian spots repeated, with
the acceptor copy one pixel to the right of each donor spot, so a layout that reads the
same two channel images must give the same traces as the default split.
"""

from __future__ import annotations

import dataclasses
from pathlib import Path

import pytest

pytest.importorskip("numpy")
pytest.importorskip("scipy")
pytest.importorskip("skimage")
pytest.importorskip("h5py")
pytest.importorskip("tifffile")

import numpy as np  # noqa: E402
import tifffile  # noqa: E402

from tether import cli  # noqa: E402
from tether.imaging.extract import read_traces  # noqa: E402
from tether.imaging.layout import _HALF_POSITIONS, LAYOUT_KINDS  # noqa: E402
from tether.project.sources import read_sources  # noqa: E402

_HALF = (64, 48)  # one channel: 48 px wide leaves room for the default 21-px aperture
_DONOR = np.array([[12.0, 12.0], [24.0, 40.0], [16.0, 52.0]])  # [x, y] in the channel
_ACCEPTOR = _DONOR + [1.0, 0.0]


def _channel(centers: np.ndarray) -> np.ndarray:
    rows, cols = np.mgrid[0 : _HALF[0], 0 : _HALF[1]]
    frame = np.full(_HALF, 80.0)
    for x, y in centers:
        frame += 400.0 * np.exp(-((rows - y) ** 2 + (cols - x) ** 2) / (2.0 * 1.5**2))
    return frame


def _write(path: Path, frame: np.ndarray) -> Path:
    stack = np.ascontiguousarray(np.broadcast_to(frame, (12, *frame.shape)), dtype=">u2")
    tifffile.imwrite(path, stack, photometric="minisblack", byteorder=">")
    return path


@pytest.fixture
def channels() -> tuple[np.ndarray, np.ndarray]:
    return _channel(_DONOR), _channel(_ACCEPTOR)


def _extract(*argv: str) -> int:
    return cli.main(["extract", *argv])


def _same_traces(a: Path, b: Path) -> None:
    expected, got = read_traces(a), read_traces(b)
    assert expected.keys() == got.keys()
    for name in expected:
        assert np.array_equal(got[name], expected[name]), name


def _reference(tmp_path: Path, channels) -> Path:
    """The project of the side-by-side movie at the default split (donor on the left)."""
    donor, acceptor = channels
    movie = _write(tmp_path / "side.tif", np.hstack([donor, acceptor]))
    assert _extract(str(movie), "-o", str(tmp_path / "side.tether")) == 0
    return tmp_path / "side.tether"


# --- the parser ---------------------------------------------------------------------------


def test_the_layout_choices_are_the_imaging_layout_names() -> None:
    assert cli._LAYOUT_KINDS == LAYOUT_KINDS
    assert set(cli._LAYOUT_DONORS) == {d for kind in _HALF_POSITIONS.values() for d in kind}


def test_with_no_new_option_the_requests_keep_their_defaults() -> None:
    parser = cli.build_parser()
    extract = cli._extract_request(parser.parse_args(["extract", "m.tif", "-o", "m.tether"]))
    batch = cli._batch_request(parser.parse_args(["batch", "m.tif", "-d", "out"]))
    for request in (extract, batch):
        assert request.channel_layout is None
        assert request.channel_layout_donor is None
        assert request.channel_layout_donor_rect is None
        assert request.channel_layout_acceptor_rect is None
    assert extract.acceptor_movie is None and extract.adapter is None


@pytest.mark.parametrize("command", ["extract", "batch"])
def test_the_layout_options_fill_the_four_layout_fields(command: str) -> None:
    out = ["-o", "m.tether"] if command == "extract" else ["-d", "out"]
    args = cli.build_parser().parse_args(
        [command, "m.tif", *out, "--channel-layout", "rectangles"]
        + ["--donor-rect", "1,1,64,48", "--acceptor-rect", "1 49 64 96"]
    )
    request = (cli._extract_request if command == "extract" else cli._batch_request)(args)
    assert request.channel_layout == "rectangles"
    assert request.channel_layout_donor_rect == (1, 1, 64, 48)
    assert request.channel_layout_acceptor_rect == (1, 49, 64, 96)


@pytest.mark.parametrize("rect", ["1,1,64", "1,1,64,4.5", "a,b,c,d"])
def test_a_rectangle_that_is_not_four_whole_numbers_is_a_usage_error(rect: str, capsys) -> None:
    with pytest.raises(SystemExit) as exc:
        cli.build_parser().parse_args(["extract", "m.tif", "-o", "m.tether", "--donor-rect", rect])
    assert exc.value.code == 2
    assert "four whole numbers" in capsys.readouterr().err


@pytest.mark.parametrize("command", ["extract", "batch"])
def test_a_layout_option_is_refused_beside_a_profile(command: str, tmp_path, capsys) -> None:
    profile = tmp_path / "p.json"
    profile.write_text('{"command":"extraction-profile","fields":{},"version":1}')
    out = ["-o", str(tmp_path / "m.tether")] if command == "extract" else ["-d", str(tmp_path)]
    code = cli.main(
        [command, str(tmp_path / "m.tif"), *out, "--profile", str(profile)]
        + ["--channel-layout", "top-bottom"]
    )
    assert code != 0
    assert "--profile cannot be combined with --channel-layout" in capsys.readouterr().err


# --- the layout, end to end ---------------------------------------------------------------


@pytest.mark.parametrize("donor_on", ["top", "bottom"])
def test_a_top_bottom_movie_gives_the_traces_of_the_side_by_side_one(
    donor_on: str, tmp_path, channels
) -> None:
    donor, acceptor = channels
    reference = _reference(tmp_path, channels)
    halves = [donor, acceptor] if donor_on == "top" else [acceptor, donor]
    movie = _write(tmp_path / "stacked.tif", np.vstack(halves))
    project = tmp_path / "stacked.tether"
    code = _extract(
        str(movie), "-o", str(project), "--channel-layout", "top-bottom", "--layout-donor", donor_on
    )
    assert code == 0
    _same_traces(reference, project)


def test_rectangles_that_are_the_two_halves_give_the_default_traces(tmp_path, channels) -> None:
    reference = _reference(tmp_path, channels)
    project = tmp_path / "rects.tether"
    code = _extract(
        str(tmp_path / "side.tif"), "-o", str(project), "--channel-layout", "rectangles",
        "--donor-rect", "1,1,64,48", "--acceptor-rect", "1,49,64,96",
    )  # fmt: skip
    assert code == 0
    _same_traces(reference, project)


def test_a_layout_beside_a_tmap_is_refused(tmp_path, channels, capsys) -> None:
    movie = _write(tmp_path / "m.tif", np.hstack(channels))
    tmap = tmp_path / "m.tmap"
    tmap.write_bytes(b"")  # refused for the layout before the .tmap is read
    code = _extract(
        str(movie), "-o", str(tmp_path / "m.tether"), "--channel-layout", "top-bottom",
        "--tmap", str(tmap),
    )  # fmt: skip
    assert code == 1
    assert "channel_layout and tmap both set the channel split" in capsys.readouterr().err
    assert not (tmp_path / "m.tether").exists()


def test_batch_plans_and_runs_every_movie_with_the_layout(tmp_path, channels, capsys) -> None:
    donor, acceptor = channels
    reference = _reference(tmp_path, channels)
    movies = tmp_path / "movies"
    movies.mkdir()
    _write(movies / "stacked.tif", np.vstack([acceptor, donor]))
    argv = ["batch", str(movies), "-d", str(tmp_path / "out"), "--no-idealize"]
    layout = ["--channel-layout", "top-bottom", "--layout-donor", "bottom"]

    assert cli.main([*argv, *layout, "--dry-run"]) == 0
    assert "channel-layout=top-bottom" in capsys.readouterr().out
    assert cli.main([*argv, *layout, "--quiet"]) == 0
    _same_traces(reference, tmp_path / "out" / "stacked.tether")


# --- a movie pair -------------------------------------------------------------------------


def test_a_movie_pair_gives_the_traces_of_the_one_file_movie(tmp_path, channels, capsys) -> None:
    donor, acceptor = channels
    reference = _reference(tmp_path, channels)
    d = _write(tmp_path / "cam1.tif", donor)
    a = _write(tmp_path / "cam2.tif", acceptor)
    project = tmp_path / "pair.tether"
    assert _extract(str(d), "--acceptor-movie", str(a), "-o", str(project)) == 0
    assert "movie pair: acceptor movie cam2.tif" in capsys.readouterr().out
    _same_traces(reference, project)
    roles = sorted((r.acquisition.get("pair_role"), r.original_name) for r in read_sources(project))
    assert roles == [("acceptor", "cam2.tif"), ("donor", "cam1.tif")]


def test_a_movie_pair_extracts_again_with_both_files(tmp_path, channels, capsys) -> None:
    # A pair's /movies row holds the checksum of the two files together (ADR-0151), so
    # re-extraction needs the acceptor file too (CodeRabbit on #1611).
    d = _write(tmp_path / "cam1.tif", channels[0])
    a = _write(tmp_path / "cam2.tif", channels[1])
    project = tmp_path / "pair.tether"
    assert _extract(str(d), "--acceptor-movie", str(a), "-o", str(project)) == 0
    before = read_traces(project)
    capsys.readouterr()
    assert cli.main(["reextract", str(project), str(d), "--acceptor-movie", str(a)]) == 0
    assert "generation" in capsys.readouterr().out
    after = read_traces(project)
    for name in before:
        assert np.array_equal(after[name], before[name]), name


def test_a_movie_pair_is_not_found_without_its_acceptor_file(tmp_path, channels, capsys) -> None:
    d = _write(tmp_path / "cam1.tif", channels[0])
    a = _write(tmp_path / "cam2.tif", channels[1])
    project = tmp_path / "pair.tether"
    assert _extract(str(d), "--acceptor-movie", str(a), "-o", str(project)) == 0
    assert cli.main(["reextract", str(project), str(d)]) == 1


def test_a_swapped_pair_is_told_to_exchange_its_two_files(tmp_path, channels, monkeypatch, capsys):
    # A pair takes no --donor-side, so the remedy names the two files (Codex on #1611).
    from tether.imaging.side_check import VERDICT_SWAPPED, DonorSideCheck

    swapped = DonorSideCheck(verdict=VERDICT_SWAPPED, n_molecules=9, n_consistent=1, n_swapped=8)
    real = cli.run_service

    def with_swapped_check(request, **kwargs):
        result = real(request, **kwargs)
        summary = dataclasses.replace(result.summary, donor_side_check=swapped)
        return dataclasses.replace(result, summary=summary)

    monkeypatch.setattr(cli, "run_service", with_swapped_check)
    d = _write(tmp_path / "cam1.tif", channels[0])
    a = _write(tmp_path / "cam2.tif", channels[1])
    assert _extract(str(d), "--acceptor-movie", str(a), "-o", str(tmp_path / "p.tether")) == 0
    err = capsys.readouterr().err
    assert "8 of 9 bleach events are consistent with swapped donor and acceptor files" in err
    assert "cam2.tif as the movie and cam1.tif as --acceptor-movie" in err
    assert "--donor-side" not in err
    assert "recipe" not in err  # with no recipe the remedy reads as before (#1730)


def test_a_swapped_pair_is_told_to_exchange_its_recipe_flags_too(
    tmp_path, channels, monkeypatch, capsys
):
    # #1730, the issue's second reproduction: a recipe belongs to its file's optical path,
    # so the files and the recipe flags are exchanged together. Two flips cancel, so the
    # pair still registers, and the recipe's text is the one the remedy must move.
    from tether.imaging.side_check import VERDICT_SWAPPED, DonorSideCheck

    swapped = DonorSideCheck(verdict=VERDICT_SWAPPED, n_molecules=9, n_consistent=1, n_swapped=8)
    real = cli.run_service

    def with_swapped_check(request, **kwargs):
        result = real(request, **kwargs)
        summary = dataclasses.replace(result.summary, donor_side_check=swapped)
        return dataclasses.replace(result, summary=summary)

    monkeypatch.setattr(cli, "run_service", with_swapped_check)
    d = _write(tmp_path / "cam1.tif", channels[0])
    a = _write(tmp_path / "cam2.tif", channels[1])
    argv = [str(d), "--acceptor-movie", str(a), "-o", str(tmp_path / "p.tether")]
    assert _extract(*argv, "--acceptor-recipe", "flip h, flip h") == 0
    err = capsys.readouterr().err
    assert (
        "extract the pair again with the two files exchanged (cam2.tif as the movie and "
        "cam1.tif as --acceptor-movie), and with --donor-recipe and --acceptor-recipe "
        "exchanged (--donor-recipe 'flip h, flip h' --acceptor-recipe none)."
    ) in err
    assert "--donor-side" not in err


def test_count_only_counts_a_movie_pair_and_writes_nothing(tmp_path, channels, capsys) -> None:
    # #1609 reverses the refusal of part 1 (#914): the pair is counted, under each rule,
    # and nothing is written. The counts of a pair are those of the side-by-side movie of
    # the same two channel images.
    d = _write(tmp_path / "cam1.tif", channels[0])
    a = _write(tmp_path / "cam2.tif", channels[1])
    out = tmp_path / "x.tether"
    code = _extract(str(d), "--acceptor-movie", str(a), "-o", str(out), "--count-only")
    assert code == 0
    printed = capsys.readouterr().out
    assert f"Molecules in the movie pair {d} + {a} under each colocalization rule" in printed
    assert "  partner-in-both: 3 (selected)\n  donor-anchored: 3" in printed
    assert not out.exists()
    side = _write(tmp_path / "side.tif", np.hstack(channels))
    assert _extract(str(side), "-o", str(tmp_path / "side.tether"), "--count-only") == 0
    assert capsys.readouterr().out.splitlines()[1:] == printed.splitlines()[1:]


# --- the reader ---------------------------------------------------------------------------


@pytest.mark.parametrize("name", ["TIFF", "tiff"])
def test_the_reader_that_opens_the_movie_is_accepted(name: str, tmp_path, channels) -> None:
    movie = _write(tmp_path / "m.tif", np.hstack(channels))
    assert _extract(str(movie), "-o", str(tmp_path / "m.tether"), "--adapter", name) == 0


def test_a_movie_another_reader_opens_is_refused(tmp_path, channels, capsys) -> None:
    movie = _write(tmp_path / "m.tif", np.hstack(channels))
    assert _extract(str(movie), "-o", str(tmp_path / "m.tether"), "--adapter", "ND2") == 1
    err = capsys.readouterr().err
    assert "m.tif is opened by the TIFF reader, not ND2" in err
    assert not (tmp_path / "m.tether").exists()


@pytest.mark.parametrize("count_only", [False, True], ids=["extract", "count-only"])
@pytest.mark.parametrize(("name", "reached"), [("TIFF", True), ("ND2", False)])
def test_adapter_is_a_check_made_before_the_run_opens_the_movie(
    name, reached, count_only, tmp_path, channels, monkeypatch, capsys
) -> None:
    # #1619 (option a on the desk card decide-1619): a refused --adapter never reaches the
    # run, which picks the reader again when it opens the movie. TIFF shows that the
    # stand-in for the run is reached when the check passes.
    from tether.project import extract as core

    opened: list[str] = []

    def stand_in(movie, *_args, **_kwargs):
        opened.append(Path(movie).name)
        raise core.ExtractionError("the stand-in for the run")

    run = "count_molecules_by_rule" if count_only else "extract_movie"
    monkeypatch.setattr(core, run, stand_in)
    movie = _write(tmp_path / "m.tif", np.hstack(channels))
    argv = [str(movie), "-o", str(tmp_path / "m.tether"), "--adapter", name]
    assert _extract(*argv, *(["--count-only"] if count_only else [])) == 1
    err = capsys.readouterr().err
    assert opened == (["m.tif"] if reached else [])
    assert ("the stand-in for the run" in err) is reached
    assert ("m.tif is opened by the TIFF reader, not ND2" in err) is not reached
    assert not (tmp_path / "m.tether").exists()


def test_an_unknown_reader_name_lists_the_readers(tmp_path, channels, capsys) -> None:
    movie = _write(tmp_path / "m.tif", np.hstack(channels))
    assert _extract(str(movie), "-o", str(tmp_path / "m.tether"), "--adapter", "MP4") == 1
    err = capsys.readouterr().err
    assert "no such reader" in err and "TIFF" in err and "cellSens VSI" in err


def test_both_files_of_a_pair_are_checked(tmp_path, channels, capsys) -> None:
    d = _write(tmp_path / "cam1.tif", channels[0])
    a = tmp_path / "cam2.tif"
    a.write_bytes(b"not a movie at all")
    code = _extract(
        str(d), "--acceptor-movie", str(a), "-o", str(tmp_path / "p.tether"), "--adapter", "TIFF"
    )
    assert code == 1
    assert "cam2.tif" in capsys.readouterr().err
