# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""Only a verified frame interval permits rates in s⁻¹ (#941, G04, PRD §7.7).

A store of two movies, with a frame time that is given, confirmed or mixed through the
#911 record, is drawn as the dwell-time survival. The tests check:

* verified: the rate is in s⁻¹ on the figure and in its data table, and ``frame`` draws it
  per frame all the same;
* not verified: s⁻¹ is refused, by the plot, by both composition commands and by the control
  of the Analyze page, in one text; the rate per frame stays, and each label says so;
* mixed: the plot is refused, as #376 says, whichever unit is asked for;
* confirming the frame time enables the control on the next draw, with no restart.
"""

from __future__ import annotations

import csv
import importlib.util
import json

import numpy as np
import pytest

from tether.services import run
from tether.services.base import RequestRefused
from tether.services.compositions import (
    OpenCompositionRequest,
    SaveCompositionRequest,
)
from tether.services.plots import (
    ALL_MOLECULES,
    RATE_PLOTS,
    TIME_PLOTS,
    PlotSeries,
    check_settings,
    compose_plot,
    rate_refusal,
    setting_defaults,
)

pytest.importorskip("matplotlib")

MODEL = "vbconhmm"
DWELL = "population_dwell_times"
EVERY = [PlotSeries(ALL_MOLECULES, None)]
PER_FRAME, PER_SECOND = "per frame", "s$^{-1}$"

_HAS_QT = all(importlib.util.find_spec(m) is not None for m in ("pyqtgraph", "PySide6"))
needs_qt = pytest.mark.skipif(not _HAS_QT, reason="pyqtgraph/PySide6 not installed")


@pytest.fixture
def two_movies(tmp_path):
    """Six molecules with a two-state model, half in each of two movies with no frame time."""
    import h5py

    from _analysis_store import build_store_with_model

    states = np.array([[(j // (5 + i)) % 2 for j in range(60)] for i in range(6)])
    project, _keys = build_store_with_model(
        tmp_path, states, np.array([0.2, 0.8]), model_name=MODEL
    )
    with h5py.File(project.path, "r+") as handle:
        movies = handle["movies/table"]
        first = movies[0]["movie_id"].decode()
        row = movies[0]
        row["movie_id"] = b"mov-2"
        movies.resize((2,))
        movies[1] = row
        table = handle["molecules/table"][:]
        table["movie_id"][3:] = b"mov-2"
        handle["molecules/table"][:] = table
    return project.path, (first, "mov-2")


def _give(store, *seconds: float, confirm: bool = True) -> None:
    from tether.project.movie_metadata import confirm_frame_time, set_frame_time

    path, movies = store
    for movie, value in zip(movies, seconds, strict=True):
        set_frame_time(path, movie, value)
        if confirm:
            confirm_frame_time(path, movie)


def _draw(store, *, series=EVERY, **settings):
    from tether.gui.shell import _movie_frame_times

    path, _movies = store
    return compose_plot(
        path,
        DWELL,
        series,
        model_name=MODEL,
        frame_times=_movie_frame_times(path),
        settings=settings,
    )


def _texts(figure) -> str:
    return "\n".join(t.get_text() for ax in figure.axes for t in ax.texts)


def _fit_table(outcome, tmp_path) -> tuple[str, dict[str, str]]:
    """Export the figure; return the ``units`` line of its fit table and each parameter's unit."""
    from tether.analysis.plot_export import export_figure

    out = export_figure(
        outcome.figure,
        tmp_path / "fig",
        tether_export="plot:test",
        source="p.tether",
        parameters=outcome.export_parameters(),
        formats=("svg",),
        data_csv=True,
    )
    lines = out.data_paths["fit"].read_text(encoding="utf-8").splitlines()
    (units,) = [line for line in lines if line.startswith("# units")]
    rows = csv.DictReader(line for line in lines if not line.startswith("#"))
    return units, {row["parameter"]: row["unit"] for row in rows}


def test_the_rate_plot_is_a_time_plot_with_the_setting() -> None:
    assert RATE_PLOTS <= TIME_PLOTS
    assert all(("rate_unit" in setting_defaults(p)) is (p in RATE_PLOTS) for p in TIME_PLOTS)
    with pytest.raises(ValueError, match="'s' or 'frame'"):
        check_settings(DWELL, {"rate_unit": "ms"})


@pytest.mark.parametrize("seconds", [0.1, 1.0])
def test_a_verified_interval_gives_rates_per_second(two_movies, tmp_path, seconds) -> None:
    _give(two_movies, seconds, seconds)
    outcome = _draw(two_movies)
    assert outcome.drawn, outcome.missing
    assert outcome.rate_refusal is None and outcome.warnings == ()
    assert outcome.settings["rate_unit"] == "s"
    assert PER_SECOND in _texts(outcome.figure) and PER_FRAME not in _texts(outcome.figure)
    units, parameters = _fit_table(outcome, tmp_path)
    assert parameters["rate_1"] == "1/s" and "rates: 1/s" in units
    assert rate_refusal(two_movies[0], DWELL, EVERY, model_name=MODEL) is None
    assert _draw(two_movies, rate_unit="s").drawn


def test_rates_per_frame_can_be_chosen_with_a_verified_interval(two_movies, tmp_path) -> None:
    _give(two_movies, 0.1, 0.1)
    outcome = _draw(two_movies, rate_unit="frame")
    assert outcome.drawn and outcome.rate_refusal is None and outcome.warnings == ()
    assert outcome.settings["rate_unit"] == "frame"
    assert outcome.figure.axes[-1].get_xlabel() == "Dwell time (frames)"
    assert PER_FRAME in _texts(outcome.figure)
    record = outcome.export_parameters()["series"][0]["frame_time"]
    assert (record["dt"], record["time_unit"]) == (None, "frame")
    assert record["source"] == "rates per frame were chosen; drawn in frames"
    np.testing.assert_allclose(
        _draw(two_movies).results[0][1].fit.rates, outcome.results[0][1].fit.rates / 0.1, rtol=1e-4
    )


def test_an_interval_that_is_not_verified_gives_rates_per_frame_only(two_movies, tmp_path) -> None:
    _give(two_movies, 0.1, 0.1, confirm=False)
    outcome = _draw(two_movies)
    assert outcome.drawn, outcome.missing
    assert "a rate in s⁻¹ needs a verified frame interval" in outcome.rate_refusal
    assert outcome.warnings == (outcome.rate_refusal,)
    assert outcome.settings["rate_unit"] == "frame"
    assert outcome.figure.axes[-1].get_xlabel() == "Dwell time (frames)"
    assert PER_FRAME in _texts(outcome.figure) and PER_SECOND not in _texts(outcome.figure)
    units, parameters = _fit_table(outcome, tmp_path)
    assert parameters["rate_1"] == PER_FRAME and "rates: per frame" in units
    # Asked for in s⁻¹, it is refused with that text, not drawn per frame.
    refused = _draw(two_movies, rate_unit="s")
    assert not refused.drawn and refused.missing == refused.rate_refusal == outcome.rate_refusal


def test_several_series_name_the_unit_and_the_ones_with_no_interval(two_movies) -> None:
    from tether.analysis.saved_selection import preset_selections

    path, movies = two_movies
    series = [PlotSeries(s.name, s) for s in preset_selections(path, "movie")]
    assert len(series) == 2
    outcome = _draw(two_movies, series=series)
    assert _texts(outcome.figure).count(PER_FRAME) == 2
    assert all(repr(s.label) in outcome.rate_refusal for s in series)
    _give(two_movies, 1.0, 1.0)
    text = _texts(_draw(two_movies, series=series).figure)
    assert text.count(PER_SECOND) == 2 and PER_FRAME not in text


@pytest.mark.parametrize("unit", [None, "s", "frame"])
def test_a_mix_of_frame_times_is_refused_whichever_the_unit(two_movies, unit) -> None:
    _give(two_movies, 0.1, 0.05)
    outcome = _draw(two_movies, **({} if unit is None else {"rate_unit": unit}))
    assert not outcome.drawn
    assert "movies with different frame times" in outcome.missing
    assert outcome.rate_refusal == outcome.missing
    assert rate_refusal(two_movies[0], DWELL, EVERY, model_name=MODEL) == outcome.missing


def test_a_store_with_no_movie_has_rates_per_frame_only(two_movies) -> None:
    import h5py

    path, _movies = two_movies
    with h5py.File(path, "r+") as handle:
        table = handle["molecules/table"][:]
        table["movie_id"] = b""
        handle["molecules/table"][:] = table
        handle["movies/table"].resize((0,))
    outcome = _draw(two_movies)
    assert outcome.drawn and PER_FRAME in _texts(outcome.figure)
    assert "needs a verified frame interval" in outcome.rate_refusal
    assert rate_refusal(path, DWELL, EVERY, model_name=MODEL) == outcome.rate_refusal


@pytest.mark.parametrize("unit", [None, "s", "frame"])
def test_molecules_with_no_movie_beside_a_verified_one_are_a_mix(two_movies, unit) -> None:
    import h5py

    path, movies = two_movies
    _give(two_movies, 0.1, 0.1)
    with h5py.File(path, "r+") as handle:
        table = handle["molecules/table"][:]
        table["movie_id"][3:] = b""  # an analysis-only import: nobody knows its frame time
        handle["molecules/table"][:] = table
    outcome = _draw(two_movies, **({} if unit is None else {"rate_unit": unit}))
    assert not outcome.drawn and outcome.rate_refusal == outcome.missing
    assert "molecules with no movie: no verified frame time" in outcome.missing
    assert f"{movies[0]}: 0.1 s per frame" in outcome.missing
    assert rate_refusal(path, DWELL, EVERY, model_name=MODEL) == outcome.missing


def test_the_frame_times_of_rejected_molecules_count_only_while_they_are_drawn(
    two_movies, tmp_path
) -> None:
    # #1894: a composition that draws rejected molecules also reads the movies they are from.
    import h5py

    from tether.services import OpenCompositionRequest, run
    from tether.services.compositions import PlotComposition

    path, movies = two_movies
    _give(two_movies, 0.1, 0.05)
    with h5py.File(path, "r+") as handle:
        table = handle["molecules/table"][:]
        table["curation_label"][table["movie_id"] == movies[1].encode()] = -1
        handle["molecules/table"][:] = table
    for rejected in (False, True):
        said = rate_refusal(path, DWELL, EVERY, model_name=MODEL, include_rejected=rejected)
        composition = PlotComposition(
            DWELL,
            str(path),
            tuple(EVERY),
            model_name=MODEL,
            states=(("state", 0),),
            settings=(("rate_unit", "s"),),
            include_rejected=rejected,
        )
        out = tmp_path / f"{rejected}.json"
        out.write_text(composition.to_text(), encoding="utf-8")
        assert run(OpenCompositionRequest(path=str(out))).rate_refusal == said
        assert ("movies with different frame times" in (said or "")) is rejected


def test_a_project_that_cannot_be_read_is_refused_with_its_reason(two_movies) -> None:
    import h5py

    path, _movies = two_movies
    with h5py.File(path, "r+") as handle:
        del handle["movies/table"]
    refusal = rate_refusal(path, DWELL, EVERY, model_name=MODEL)
    assert "cannot be drawn" in refusal and "needs a verified" not in refusal


def _argv(out, path, *more: str) -> list[str]:
    argv = ["save-composition", str(out), "--project", str(path), "--plot", DWELL]
    return [*argv, "--series", "all", "--model", MODEL, "--force", *more]


@pytest.mark.parametrize("seconds", [(0.1, 0.1), (0.1, 0.05)])
def test_the_command_line_refuses_per_second_in_the_words_of_the_plot(
    two_movies, tmp_path, capsys, seconds
) -> None:
    from tether.cli import main

    path, _movies = two_movies
    out = tmp_path / "dwell.json"
    # Not verified for the pair of equal values, verified and different for the other.
    _give(two_movies, *seconds, confirm=seconds[0] != seconds[1])
    said = _draw(two_movies).rate_refusal
    assert main(_argv(out, path, "--rate-unit", "s")) == 2
    assert capsys.readouterr().err.strip() == f"tether save-composition: {said}"
    assert not out.exists()
    assert main(_argv(out, path, "--rate-unit", "frame")) == 0
    assert main(["open-composition", str(out)]) == 0
    assert "  rates: per frame" in capsys.readouterr().out
    # A file that states s⁻¹ says why it cannot be drawn so.
    data = json.loads(out.read_text(encoding="utf-8"))
    data["parameters"]["settings"]["rate_unit"] = "s"
    out.write_text(json.dumps(data), encoding="utf-8")
    assert main(["open-composition", str(out)]) == 1
    assert capsys.readouterr().err.strip() == f"tether open-composition: {said}"


def test_the_command_line_keeps_per_second_with_a_verified_interval(
    two_movies, tmp_path, capsys
) -> None:
    from tether.cli import main

    path, _movies = two_movies
    _give(two_movies, 0.1, 0.1)
    out = tmp_path / "dwell.json"
    assert main(_argv(out, path, "--rate-unit", "s")) == 0
    data = json.loads(out.read_text(encoding="utf-8"))
    assert data["version"] == 8  # the file names the fit of its model (#2149)
    assert data["parameters"]["settings"] == {"rate_unit": "s"}
    assert main(["open-composition", str(out)]) == 0
    assert "  rates: in s^-1" in capsys.readouterr().out
    # An older version has no such setting, and a file that states no unit has none either.
    data["version"] = 4
    del data["parameters"]["include_rejected"], data["parameters"]["fit"]
    out.write_text(json.dumps(data), encoding="utf-8")
    with pytest.raises(RequestRefused, match="version 4 composition has no setting 'rate_unit'"):
        run(OpenCompositionRequest(path=str(out)))
    assert main(_argv(out, path)) == 0
    assert json.loads(out.read_text(encoding="utf-8"))["parameters"]["settings"] == {}


def test_a_plot_with_no_rate_takes_no_unit(two_movies, tmp_path) -> None:
    path, _movies = two_movies
    plot = "population_apparent_e_histogram"
    assert rate_refusal(path, plot, EVERY) is None
    with pytest.raises(RequestRefused, match="takes no setting 'rate_unit'"):
        run(
            SaveCompositionRequest(
                path=str(tmp_path / "c.json"),
                project=str(path),
                plot=plot,
                series=("all",),
                settings=('rate_unit="s"',),
            )
        )


# --- the control of the Analyze page --------------------------------------------------


@pytest.fixture
def page(qtbot, two_movies):
    from tether.gui.analysis_section import AnalysisSection

    section = AnalysisSection()
    qtbot.addWidget(section.widget)
    section.set_project(two_movies[0])
    section.set_plot(DWELL)
    section.set_model(MODEL)
    yield section
    section.close()


@needs_qt
@pytest.mark.gui
def test_the_control_is_off_with_its_reason_until_the_interval_is_verified(
    page, two_movies
) -> None:
    _give(two_movies, 0.1, 0.1, confirm=False)
    page.refresh()
    box = page.setting_fields["rate_unit"]
    said = _draw(two_movies).rate_refusal
    assert "rate_unit" in page.shown_settings
    assert not box.isEnabled() and not box.isChecked()
    assert box.toolTip() == box.accessibleDescription() == page.stale_warning_text == said
    assert page.settings == {}  # the page chose nothing: the unit follows the frame time
    # The user confirms the frame time: the next draw enables the control, with no restart.
    _give(two_movies, 0.1, 0.1)
    page.refresh()
    assert box.isEnabled() and box.isChecked()
    assert "s⁻¹" in box.toolTip() and box.accessibleDescription() == ""
    assert page.stale_warning_text is None
    assert PER_SECOND in _texts(page.figure)


@needs_qt
@pytest.mark.gui
def test_the_control_chooses_per_frame_and_a_composition_keeps_it(
    page, two_movies, tmp_path
) -> None:
    _give(two_movies, 0.1, 0.1)
    page.refresh()
    box = page.setting_fields["rate_unit"]
    box.click()
    assert page.settings == {"rate_unit": "frame"}
    assert box.isEnabled() and not box.isChecked()
    assert PER_FRAME in _texts(page.figure)
    out = tmp_path / "frames.json"
    assert page.save_composition(out) is not None, page.notice_text
    box.click()
    assert page.settings == {} and PER_SECOND in _texts(page.figure)
    assert page.open_composition(out) is not None, page.notice_text
    assert not box.isChecked() and PER_FRAME in _texts(page.figure)
    page.set_plot("population_time_signal_histogram2d")
    assert "rate_unit" not in page.shown_settings


@needs_qt
@pytest.mark.gui
def test_a_mix_turns_the_control_off_and_a_file_in_per_second_is_not_opened(
    page, two_movies, tmp_path
) -> None:
    path, _movies = two_movies
    _give(two_movies, 0.1, 0.1)
    out = tmp_path / "seconds.json"
    run(
        SaveCompositionRequest(
            path=str(out),
            project=str(path),
            plot=DWELL,
            series=("all",),
            model=MODEL,
            settings=('rate_unit="s"',),
        )
    )
    _give(two_movies, 0.1, 0.05)
    page.refresh()
    box = page.setting_fields["rate_unit"]
    assert page.figure is None and "different frame times" in page.empty_text
    assert not box.isEnabled() and box.toolTip() == page.empty_text
    assert page.open_composition(out) is None
    assert "seconds.json was not opened" in page.notice_text
    assert page.empty_text in page.notice_text


@needs_qt
@pytest.mark.gui
def test_the_layers_left_after_a_loss_still_need_their_verified_interval(
    page, two_movies, tmp_path
) -> None:
    path, movies = two_movies
    _give(two_movies, 0.1, 0.1)
    out = tmp_path / "layers.json"
    run(
        SaveCompositionRequest(
            path=str(out),
            project=str(path),
            plot=DWELL,
            series=tuple(f"movie={m}" for m in movies),
            model=MODEL,
            settings=('rate_unit="s"',),
        )
    )
    data = json.loads(out.read_text(encoding="utf-8"))
    data["series"][0]["selection"]["molecule_keys"][0] = "gone"
    out.write_text(json.dumps(data), encoding="utf-8")
    # The layer that is left has its verified frame time: it opens, and the lost one is named.
    result = page.open_composition(out)
    assert result is not None and result.rate_refusal is None and len(result.missing) == 1
    assert [s.label for s in page.series] == [result.found[0].label]
    # It has none now: the file is refused, and the page keeps what it shows.
    _give((path, movies[1:]), 0.1, confirm=False)
    page.set_project(path)
    before = [s.label for s in page.series]
    assert page.open_composition(out) is None
    assert "layers.json was not opened" in page.notice_text
    assert "needs a verified frame interval" in page.notice_text
    assert [s.label for s in page.series] == before


@needs_qt
@pytest.mark.gui
def test_the_shell_enables_the_control_after_the_interval_is_confirmed(qtbot, two_movies) -> None:
    from tether.gui.shell import TetherShell

    path, _movies = two_movies
    _give(two_movies, 0.1, 0.1, confirm=False)
    shell = TetherShell()
    qtbot.addWidget(shell.window)
    try:
        page = shell.analysis_section
        box = page.setting_fields["rate_unit"]
        (gate,) = [g for g in shell.requirement_gates if g.control is box]
        assert not gate.status.met
        assert shell.load_project(path) is not None, shell.status_message
        shell.set_section("analyze")
        page.set_plot(DWELL)
        page.set_model(MODEL)
        assert not box.isEnabled()
        # A long reason takes several lines in the tooltip (#2320).
        said = box.toolTip().replace("\n", " ")
        assert said == box.accessibleDescription() == page.outcome.rate_refusal
        shell.set_section("prepare")
        _give(two_movies, 0.1, 0.1)
        shell.set_section("analyze")
        assert gate.status.met and box.isEnabled() and box.isChecked()
        assert PER_SECOND in _texts(page.figure)
    finally:
        shell.close()
