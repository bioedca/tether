# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""The limits of a replicate interval travel with the figure, not only with its docs (#946).

The intervals of ADR-0180 cover a rare state less often than their level says, and an empty
bin has an interval of no width. The made-up project here has both: a state of about 2 % of
the frames, and bins that no frame fills. Each test reads what a reader of the exported files
has: the drawn text of the SVG file, the provenance file and the data tables. A second project
has a value that is the same in each replicate, so its error bar has no length.
"""

from __future__ import annotations

import contextlib
import csv
import json
import re
import zlib
from dataclasses import replace

import numpy as np
import pytest

pytest.importorskip("matplotlib")
pytest.importorskip("h5py")

from _analysis_store import build_replicate_store  # noqa: E402
from test_analysis_footer import drawn_footer  # noqa: E402
from tether.analysis import footer as ft  # noqa: E402
from tether.analysis.histogram import population_apparent_e_histogram  # noqa: E402
from tether.analysis.interval_plot import draw_intervals  # noqa: E402
from tether.analysis.plot_export import (  # noqa: E402
    export_figure,
    render_histogram1d,
    set_figure_footer,
)
from tether.analysis.replicates import (  # noqa: E402
    ReplicateAssignment,
    population_intervals,
    replicate_interval,
)
from tether.services.plots import INTERVAL_PLOTS, PlotSeries, compose_plot  # noqa: E402

MODEL = "vbconhmm"
HISTOGRAM = "population_apparent_e_histogram"
NESTED = "The error bars are pointwise 95% CIs over biological replicates."
TECHNICAL = (
    "The error bars are pointwise 95% CIs over movies, so they show technical variation only."
)
NEAR_ZERO = "The coverage of these CIs is unreliable for a share near 0 or 1."
EMPTY_BIN = 'An empty bin means "not observed", not "demonstrated absent".'


@pytest.fixture(scope="module")
def rare(tmp_path_factory):
    """Six movies of three preparations, with a rare state, a state that no molecule visits, and
    many bins that no frame fills."""
    project, movies = build_replicate_store(tmp_path_factory.mktemp("rare"), rare=True)
    preparations = {m: f"preparation {i // 2 + 1}" for i, m in enumerate(movies)}
    return project.path, ReplicateAssignment(preparations)


def _drawn_text(svg) -> str:
    """The text on the figure: Matplotlib writes each drawn line as a comment beside its glyphs."""
    lines = re.findall(r"<!-- (.*?) -->", svg.read_text(encoding="utf-8"), flags=re.DOTALL)
    return " ".join(" ".join(lines).split())


def _export(figure, stem, parameters=None):
    return export_figure(
        figure,
        stem,
        tether_export="plot:rare",
        source="rare.tether",
        parameters=parameters or {},
        formats=("svg",),
        data_csv=True,
    )


def _rows(path) -> list[dict[str, str]]:
    lines = path.read_text(encoding="utf-8").splitlines()
    return list(csv.DictReader(line for line in lines if not line.startswith("#")))


def test_an_exported_figure_of_a_rare_state_carries_the_limits_of_its_intervals(
    rare, tmp_path
) -> None:
    path, preparations = rare
    outcome = compose_plot(
        path, HISTOGRAM, [PlotSeries("all")], intervals=True, replicates=preparations
    )
    assert outcome.drawn, outcome.missing
    result = _export(outcome.figure, tmp_path / "rare", outcome.export_parameters())

    # The project is the case that the label is for: a rare state, and bins with no frame.
    rows = [r for r in _rows(result.data_paths["intervals"]) if r["statistic"] == "histogram"]
    width = float(rows[1]["x"]) - float(rows[0]["x"])
    share = sum(float(r["value"]) * width for r in rows if 0.4 < float(r["x"]) < 0.6)
    assert 0.01 < share < 0.03
    empty = [r for r in rows if float(r["value"]) == 0]
    assert empty and all(float(r["ci_low"]) == float(r["ci_high"]) == 0 for r in empty)

    wanted = (f"{ft.NESTED}: 3 biological replicates, 6 movies", NESTED, NEAR_ZERO, EMPTY_BIN)
    provenance = json.loads(result.provenance_path.read_text(encoding="utf-8"))
    footer = provenance["parameters"]["footer"]
    drawn = _drawn_text(result.paths["svg"])
    for text in wanted:
        assert text in drawn
        assert text in footer["default"] == footer["shown"] == outcome.footer
        for table in result.data_paths.values():
            header = table.read_text(encoding="utf-8").split("# footer: ")[1].splitlines()[0]
            assert text in header
    assert ft.NO_INTERVAL not in outcome.footer


def _pdf_text(path) -> str:
    """The characters that a PDF file draws, with no white space."""
    text = b""
    # A carriage return before the last line feed can be a byte of the data, so it stays in the
    # stream. After the end of the compressed data, zlib passes over it.
    for stream in re.findall(rb"stream\r?\n(.*?)\nendstream", path.read_bytes(), re.DOTALL):
        with contextlib.suppress(zlib.error):  # a stream that is not compressed draws no text
            # Each piece between two changes of the letter spacing is a string of its own.
            for block in re.findall(rb"BT\n(.*?)\nET", zlib.decompress(stream), re.DOTALL):
                text += b"".join(re.findall(rb"\(((?:[^()\\]|\\.)*)\)", block))
    return "".join(re.sub(rb"\\([()\\])", rb"\1", text).decode("latin-1").split())


@pytest.mark.parametrize("last", [b"\r", b"\n"])
def test_the_pdf_reader_takes_a_stream_that_ends_like_a_line(tmp_path, last) -> None:
    """The last byte of the compressed data is a different one in each export (#2592)."""
    contents = (b"BT\n[ (limits) ] TJ\nET\n%%%d" % n for n in range(100_000))
    data = next(d for d in map(zlib.compress, contents) if d.endswith(last))
    path = tmp_path / "page.pdf"
    path.write_bytes(b"stream\n" + data + b"\nendstream")
    assert _pdf_text(path) == "limits"


def test_the_figure_export_of_analyze_carries_the_limits_in_each_format(rare, tmp_path) -> None:
    """**Export figure…** (#377) writes a PDF, an SVG and a PNG file: each has the footer."""
    from matplotlib.image import imread

    from tether.services.exports import export_plot

    path, preparations = rare
    outcome = compose_plot(
        path, HISTOGRAM, [PlotSeries("all")], intervals=True, replicates=preparations
    )
    result = export_plot(path, outcome, tmp_path / "rare")
    provenance = json.loads(result.provenance_path.read_text(encoding="utf-8"))
    drawn, pdf = _drawn_text(result.paths["svg"]), _pdf_text(result.paths["pdf"])
    for text in (NESTED, NEAR_ZERO, EMPTY_BIN):
        assert text in drawn
        assert "".join(text.split()) in pdf
        assert text in provenance["parameters"]["footer"]["shown"]
    # A PNG file has no text to read, so look for ink in each line of the footer.
    image = imread(result.paths["png"])
    # The file has the stamp as one more line, which is not on the figure.
    set_figure_footer(outcome.figure, outcome.footer, f"{outcome.footer}\nthe stamp")
    (label,) = outcome.figure.texts
    outcome.figure.set_dpi(provenance["parameters"]["dpi"])  # the pixels of the file
    outcome.figure.draw_without_rendering()
    assert outcome.figure.bbox.height == image.shape[0]
    box = label.get_window_extent()
    lines = label._get_wrapped_text().count("\n") + 1
    assert lines >= 5
    for part in np.array_split(image[round(-box.y1) : round(-box.y0)], lines):
        assert (part[..., :3].min(axis=-1) < 0.5).any()


def test_an_exported_error_bar_with_no_length_is_not_called_certain(tmp_path) -> None:
    """Every molecule of every replicate has two states, so that bar has no length."""
    project, movies = build_replicate_store(tmp_path)
    preparations = {m: f"preparation {i // 2 + 1}" for i, m in enumerate(movies)}
    outcome = compose_plot(
        project.path,
        "population_state_number",
        [PlotSeries("all")],
        model_name=MODEL,
        intervals=True,
        replicates=ReplicateAssignment(preparations),
    )
    result = _export(outcome.figure, tmp_path / "states", outcome.export_parameters())
    (row,) = [r for r in _rows(result.data_paths["intervals"]) if float(r["value"]) > 0]
    assert float(row["ci_low"]) == float(row["value"]) == float(row["ci_high"])

    assert ft.NO_LENGTH in _drawn_text(result.paths["svg"])
    provenance = json.loads(result.provenance_path.read_text(encoding="utf-8"))
    assert ft.NO_LENGTH in provenance["parameters"]["footer"]["default"]
    for table in result.data_paths.values():
        assert ft.NO_LENGTH in table.read_text(encoding="utf-8")


def test_a_state_that_no_molecule_visits_is_not_called_absent(rare) -> None:
    path, preparations = rare
    plot = "population_model_gaussian_overlay"
    outcome = compose_plot(
        path, plot, [PlotSeries("all")], model_name=MODEL, intervals=True, replicates=preparations
    )
    assert f"An empty bin or a state share of 0 means {ft.NOT_OBSERVED}." in outcome.footer


def test_a_hidden_footer_keeps_the_limits_in_the_files(rare, tmp_path) -> None:
    path, preparations = rare
    outcome = compose_plot(
        path,
        HISTOGRAM,
        [PlotSeries("all")],
        intervals=True,
        replicates=preparations,
        settings={"footer": ""},
    )
    result = _export(outcome.figure, tmp_path / "hidden", outcome.export_parameters())
    assert "unreliable" not in _drawn_text(result.paths["svg"])
    provenance = json.loads(result.provenance_path.read_text(encoding="utf-8"))
    assert NEAR_ZERO in provenance["parameters"]["footer"]["default"]
    assert "unreliable for a share near 0" in result.data_paths["data"].read_text(encoding="utf-8")


def test_a_figure_from_a_script_carries_the_limits_too(rare, tmp_path) -> None:
    path, preparations = rare
    histogram = population_apparent_e_histogram(path)
    figure = render_histogram1d([("all", histogram)])
    draw_intervals(figure, [population_intervals(path, histogram, assignment=preparations)])
    drawn = _drawn_text(_export(figure, tmp_path / "script").paths["svg"])
    for text in (NESTED, NEAR_ZERO, EMPTY_BIN):
        assert text in drawn


@pytest.mark.parametrize("own", [None, "Mine.", ""])
def test_intervals_that_a_script_adds_to_a_plot_are_in_its_footer(rare, tmp_path, own) -> None:
    path, preparations = rare
    settings = {} if own is None else {"footer": own}
    outcome = compose_plot(path, HISTOGRAM, [PlotSeries("two\nlines")], settings=settings)
    assert ft.NO_INTERVAL in outcome.footer
    ((_, histogram),) = outcome.results
    given = {"movies": None, "nested": preparations}
    for assignment in given.values():  # the second call replaces the sentences of the first
        found = population_intervals(path, histogram, assignment=assignment)
        draw_intervals(outcome.figure, [found])
    result = _export(outcome.figure, tmp_path / "added", outcome.export_parameters())
    provenance = json.loads(result.provenance_path.read_text(encoding="utf-8"))
    footer = provenance["parameters"]["footer"]
    assert ft.NO_INTERVAL not in footer["default"]
    assert NESTED in footer["default"] and TECHNICAL not in footer["default"]
    assert footer["shown"] == (footer["default"] if own is None else own or None)
    assert (NESTED in _drawn_text(result.paths["svg"])) is (own is None)


def test_a_series_with_no_intervals_leaves_the_footer_readable(rare) -> None:
    """A call with nothing to draw says so, and a later call replaces that sentence alone."""
    path, preparations = rare
    outcome = compose_plot(path, HISTOGRAM, [PlotSeries("all")])
    ((_, histogram),) = outcome.results
    script = render_histogram1d([("all", histogram)])
    found = population_intervals(path, histogram, assignment=preparations)
    for figure, start in ((outcome.figure, outcome.footer), (script, ft.NO_INTERVAL)):
        draw_intervals(figure, [()])
        assert drawn_footer(figure) == start
        draw_intervals(figure, [found])
        said = " ".join(ft.replicate_interval_sentences([("all", found)]).split())
        assert drawn_footer(figure) == start.replace(ft.NO_INTERVAL, said)


@pytest.mark.parametrize("plot_id", sorted(INTERVAL_PLOTS))
def test_each_plot_with_intervals_says_their_unit_and_their_limits(rare, plot_id) -> None:
    path, preparations = rare

    def footer(**changes) -> str:
        outcome = compose_plot(
            path, plot_id, [PlotSeries("all")], model_name=MODEL, intervals=True, **changes
        )
        assert outcome.drawn, outcome.missing
        assert drawn_footer(outcome.figure) == outcome.footer
        return outcome.footer

    nested, technical = footer(replicates=preparations), footer()
    assert NESTED in nested and "technical" not in nested.lower()
    assert TECHNICAL in technical and "biological" not in technical.lower()
    for text in (nested, technical):
        assert NEAR_ZERO in text
        assert "Method: whole-replicate bootstrap" in text


def test_an_interval_that_cannot_be_made_gives_its_reason(rare) -> None:
    path, _ = rare
    two = ReplicateAssignment({f"m{i}": f"preparation {i // 3 + 1}" for i in range(6)})
    outcome = compose_plot(path, HISTOGRAM, [PlotSeries("all")], intervals=True, replicates=two)
    assert "No error bars: 2 biological replicates, and 3 are needed." in outcome.footer
    assert "CIs" not in outcome.footer and "unreliable" not in outcome.footer


def test_the_footer_and_the_intervals_agree_on_a_file_that_is_twice_in_the_project(rare) -> None:
    """One of its two movies has no biological replicate, so neither calls the series nested."""
    path, preparations = rare
    biological = {m: name for m, name in preparations.biological.items() if m != "m1"}
    given = ReplicateAssignment(biological, technical={"m0": "sha", "m1": "sha"})
    series = [PlotSeries("all")]
    outcome = compose_plot(path, HISTOGRAM, series, intervals=True, replicates=given)
    assert "No error bars: 1 movie with no biological replicate." in outcome.footer
    assert "1 of the movies has no biological replicate" in outcome.footer
    assert ft.NESTED not in outcome.footer


# --- the sentences themselves -------------------------------------------------------------------


def _interval(name: str, values, movies="abc", limits=(0.0, 1.0), **assignment):
    return replicate_interval(
        np.asarray(values, dtype=float),
        lambda sums: sums / sums.sum(axis=1, keepdims=True),
        name=name,
        movies=list(movies),
        limits=limits,
        **assignment,
    )


#: The counts of three replicates in three bins, of which the last one is empty.
EMPTY_ROWS = [[3, 4, 0], [4, 3, 0], [5, 6, 0]]


def test_the_limits_are_stated_only_where_they_hold() -> None:
    full = _interval("histogram", [[3, 4], [4, 3], [5, 6]])
    text = ft.replicate_interval_sentences([("all", [full])])
    assert NEAR_ZERO in text and "not observed" not in text and ft.NO_LENGTH not in text
    # The bar of an empty bin has no length either, but there the zero has its own words.
    empty = ft.replicate_interval_sentences([("all", [_interval("histogram", EMPTY_ROWS)])])
    assert EMPTY_BIN in empty and ft.NO_LENGTH not in empty
    # Each survival curve starts at 1, so only a later value counts.
    for shares, said in (([1.0, 0.5], False), ([1.0, 1.0], True)):
        value = np.array(shares)
        low = value - [0.0, 0.0 if said else 0.1]
        same = replace(full, statistic="survival", estimate=value, low=low, high=value)
        assert (ft.NO_LENGTH in ft.replicate_interval_sentences([("all", [same])])) is said
    # A mean E or a rate is no share, so the coverage near 0 says nothing about it.
    mean = _interval("state mean E", [[3, 4], [4, 3], [5, 6]], limits=(-np.inf, np.inf))
    assert "near 0" not in ft.replicate_interval_sentences([("all", [mean])])
    # A state is no bin, so its zero has other words.
    unvisited = _interval("state share", [[3, 0], [4, 0], [5, 0]])
    text = ft.replicate_interval_sentences([("all", [unvisited])])
    assert 'A state share of 0 means "not observed", not "demonstrated absent".' in text


def test_a_bar_with_no_length_says_nothing_about_the_replicates() -> None:
    """Two resamples can be equal by chance, while the replicates have 10, 20 and 30 %."""
    chance = _interval("histogram", [[1, 9], [2, 8], [3, 7]], n_resamples=2, seed=6)
    assert np.allclose(chance.low, chance.high)
    assert len(np.unique(chance.replicate_values[:, 0])) == 3
    text = ft.replicate_interval_sentences([("all", [chance])])
    assert ft.NO_LENGTH in text and "replicates have" not in text


def test_intervals_with_different_settings_are_each_named() -> None:
    rows = [[3, 4], [4, 3], [5, 6]]
    before = _interval("histogram", rows, ci_level=0.9, n_resamples=100, seed=0)
    after = _interval("histogram", rows, ci_level=0.95, n_resamples=200, seed=1)
    text = ft.replicate_interval_sentences([("before", [before]), ("after", [after])])
    for label, level, how in (
        ("before", "90%", "100 resamples (seed 0)"),
        ("after", "95%", "200 resamples (seed 1)"),
    ):
        assert f"The error bars of {label} are pointwise {level} CIs over movies" in text
        assert f"Method of {label}: {before.method}, {how}." in text
    # The two can also be of one series, and then the statistic is named too.
    share = replace(after, statistic="state share")
    text = ft.replicate_interval_sentences([("all", [before, share])])
    assert "The error bars of all (histogram) are pointwise 90% CIs" in text
    assert f"Method of all (state share): {before.method}, 200 resamples (seed 1)." in text


def test_series_of_two_levels_and_one_with_no_interval_are_each_named() -> None:
    rows = [[3, 4], [4, 3], [5, 6]]
    text = ft.replicate_interval_sentences(
        [
            ("WT", [_interval("histogram", rows, assignment={"a": "1", "b": "2", "c": "3"})]),
            ("mutant", [_interval("histogram", rows)]),
            ("control", [_interval("histogram", rows[:2], movies="ab")]),
        ]
    )
    assert "The error bars of WT are pointwise 95% CIs over biological replicates." in text
    assert "The error bars of mutant are pointwise 95% CIs over movies" in text
    assert "No error bars for control: 2 movies, and 3 are needed." in text
