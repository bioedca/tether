# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""The default footer of a figure (#946, PRD §7.7 and §7.9).

The first part checks the one template, ``tether.analysis.footer.figure_footer``. The second
part checks what ``compose_plot`` gives it: every plot type has the footer, the replicate
level comes from the molecules that were read, and the edited or hidden footer never changes
the text that the provenance file and the data tables hold.
"""

from __future__ import annotations

import json
import re
import shutil
import warnings
from dataclasses import replace

import numpy as np
import pytest

pytest.importorskip("matplotlib")
h5py = pytest.importorskip("h5py")

from _analysis_store import build_store_with_model  # noqa: E402
from test_review_snapshots import corrected_review_project  # noqa: E402, PLC2701
from tether import __version__  # noqa: E402
from tether.analysis import footer as ft  # noqa: E402
from tether.analysis.capabilities import FAMILIES, NO_PARITY_EVIDENCE  # noqa: E402
from tether.analysis.plot_export import (  # noqa: E402
    _room_for_the_footer,  # noqa: E402, PLC2701
    export_figure,
    set_figure_footer,
)
from tether.io.schema import TABLE  # noqa: E402
from tether.project import analysis_sets as sets  # noqa: E402
from tether.project.correction_states import Actor, AnalysisMode  # noqa: E402
from tether.services.compositions import PlotComposition  # noqa: E402
from tether.services.plots import (  # noqa: E402
    APPARENT_E_PLOTS,
    FOOTER_LIMIT,
    PLOTS,
    RATE_PLOTS,
    PlotSeries,
    check_settings,
    compose_plot,
    plot_spec,
    setting_defaults,
)

MODEL = "vbgmm_vbhmm"
HISTOGRAM = "population_apparent_e_histogram"
TDP = "population_transition_density"
ME = Actor.person("A. Curator")
TWO = {"m1": "a", "m2": "a", "m3": "b"}


def drawn_footer(figure) -> str:
    """The footer on the figure: the one text that is of no panel."""
    return "\n".join(text.get_text() for text in figure.texts)


def _facts(*series: ft.SeriesReplicates, **changes: object) -> ft.FigureFacts:
    return replace(ft.FigureFacts("apparent", series, "1.0.0"), **changes)


# --- the template -------------------------------------------------------------------------------


def test_the_two_replicate_levels_never_read_as_each_other() -> None:
    technical = ft.figure_footer(_facts(ft.SeriesReplicates("WT", TWO)))
    nested = ft.figure_footer(
        _facts(ft.SeriesReplicates("WT", TWO, {"a": "prep 1", "b": "prep 2"}))
    )
    assert "Technical replicates only: 2 movies, 3 molecules." in technical
    assert "biological" not in technical.lower()
    assert (
        "Nested in biological replicates: 2 biological replicates, 2 movies, 3 molecules." in nested
    )
    assert "technical" not in nested.lower()


def test_a_series_is_nested_only_when_every_movie_has_a_biological_replicate() -> None:
    partly = ft.SeriesReplicates("WT", TWO, {"a": "prep 1"})
    assert not partly.nested
    text = ft.figure_footer(_facts(partly))
    assert f"{ft.TECHNICAL_ONLY}: 2 movies, 3 molecules (1 of the movies has no" in text
    assert ft.NESTED not in text


@pytest.mark.parametrize(
    ("biological", "text"),
    [
        ({"a": "1"}, f"{ft.TECHNICAL_ONLY}: 1 movie, 3 molecules (1 of the movies has no"),
        ({"a": "1", "b": "1"}, f"{ft.NESTED}: 1 biological replicate, 1 movie, 3 molecules."),
        ({"a": "1", "b": "2"}, f"{ft.NESTED}: 2 biological replicates, 1 movie, 3 molecules."),
    ],
)
@pytest.mark.parametrize("n_series", [1, ft.SERIES_LISTED + 1])
def test_one_file_twice_in_a_project_needs_a_biological_replicate_for_each(
    biological, text, n_series
) -> None:
    """The file counts as one movie, but one assignment does not cover both of its movies."""
    file = {"a": "file", "b": "file"}
    series = [ft.SeriesReplicates("WT", TWO, biological, technical=file)] * n_series
    footer = ft.figure_footer(_facts(*series))
    assert text in footer
    assert (ft.NESTED in footer) is (len(biological) == 2)


@pytest.mark.parametrize(
    ("movies", "text"),
    [
        ({"m1": ""}, "No linked movie, so the replicates are not known: 1 molecule."),
        ({"m1": "a", "m2": ""}, "only: 1 movie, 2 molecules (1 with no linked movie)."),
        ({}, "No replicates: 0 molecules."),
    ],
)
def test_molecules_with_no_linked_movie_are_not_called_a_replicate(movies, text) -> None:
    footer = ft.figure_footer(_facts(ft.SeriesReplicates("WT", movies, {"": "no such movie"})))
    assert text in footer
    assert ft.NESTED not in footer


def test_the_footer_says_how_many_of_the_molecules_the_plot_counts() -> None:
    text = ft.figure_footer(_facts(ft.SeriesReplicates("WT", TWO, drawn=2)))
    assert "3 molecules (2 of them in the plot)." in text
    assert "in the plot" not in ft.figure_footer(_facts(ft.SeriesReplicates("WT", TWO, drawn=3)))


@pytest.mark.parametrize(
    ("counted", "does"), [(0, "leaves them out"), (4, "counts them"), (3, "counts 3 of them")]
)
def test_the_footer_says_what_the_histogram_does_with_the_molecules_of_no_fit(
    counted, does
) -> None:
    """One series gives the numbers, and several name the ones that lack some (#2638)."""
    some, none = ft.SeriesWithoutFit("WT", "m", 6, 4, counted), ft.SeriesWithoutFit("B", "m", 6, 0)
    one = ft.figure_footer(_facts(ft.SeriesReplicates("WT", TWO), without_fit=[some]))
    assert f"With no fit in the model: 4 of 6 molecules. The histogram {does}." in one
    both = ft.figure_footer(_facts(ft.SeriesReplicates("WT", TWO), without_fit=[some, none]))
    assert f"With no fit in the model: WT: 4 of 6 molecules. The histogram {does}." in both
    assert "no fit" not in ft.figure_footer(_facts(without_fit=[none]))
    assert none.warning() == ""


def test_a_probability_per_frame_names_its_frame_time_or_says_that_it_is_not_verified() -> None:
    one = ft.SeriesReplicates("WT", TWO)
    known = ft.figure_footer(_facts(one, per_frame=True, frame_time=0.05))
    assert "probabilities are per frame, and the verified frame time is 0.05 s." in known
    unknown = ft.figure_footer(_facts(one, per_frame=True))
    assert "probabilities are per frame, and the frame time is not verified." in unknown
    assert "probabilities" not in ft.figure_footer(_facts(one, frame_time=0.05))


def test_the_correction_version_is_named_or_said_to_be_missing() -> None:
    one = ft.SeriesReplicates("WT", TWO)
    assert "corrected E (correction version 3)." in ft.figure_footer(
        _facts(one, efficiency="corrected", correction_version=3)
    )
    assert "corrected E (no approved correction version)." in ft.figure_footer(
        _facts(one, efficiency="corrected")
    )
    assert "shows no FRET efficiency." in ft.figure_footer(_facts(one, efficiency=None))


def test_a_fit_names_its_family_its_states_and_the_mark() -> None:
    one = ft.SeriesReplicates("WT", TWO)
    for family in FAMILIES:
        for name in (*family.keys, family.tmaven_type):
            text = ft.figure_footer(_facts(one, model_type=name, n_states=3))
            assert f"State model: {family.title} (3 states" in text
            unchecked = family.parity_evidence is None or (
                name == family.tmaven_type and not family.covers_import
            )
            assert (NO_PARITY_EVIDENCE in text) is unchecked, name
    own = ft.figure_footer(_facts(one, model_type="someone's own"))
    assert "State model: someone's own (each trace has its own states; no parity evidence)." in own
    assert "State model" not in ft.figure_footer(_facts(one))


def test_several_series_are_named_and_many_are_totaled_for_each_level() -> None:
    series = [
        ft.SeriesReplicates(f"s{k}", {f"m{k}": f"movie {k}"}, analysis_set="WT, version 2")
        for k in range(ft.SERIES_LISTED + 1)
    ]
    few = ft.figure_footer(_facts(*series[:2]))
    assert "s0: Technical replicates only: 1 movie, 1 molecule. s1: Technical" in few
    assert "Analysis set: WT, version 2." in few

    series[0] = ft.SeriesReplicates("s0", {"m0": "movie 0"}, {"movie 0": "prep 1"})
    many = ft.figure_footer(_facts(*series))
    assert "6 of the 7 series: Technical replicates only: 6 movies, 6 molecules." in many
    assert "1 of the 7 series: Nested in biological replicates: 1 biological replicate, 1" in many
    assert "Analysis set: WT, version 2 (for 6 of the 7 series)." in many


def test_many_series_with_only_some_replicates_are_not_totaled_as_nested() -> None:
    """Together their assignments cover each movie, but no series is nested."""
    movies = {"m1": "a", "m2": "b"}
    series = [
        ft.SeriesReplicates(f"s{k}", movies, {"ab"[k % 2]: "prep 1"})
        for k in range(ft.SERIES_LISTED + 1)
    ]
    text = ft.figure_footer(_facts(*series))
    assert "7 of the 7 series: Technical replicates only: 2 movies, 2 molecules." in text
    assert ft.NESTED not in text
    # A movie that each of them assigns still counts as one with a replicate.
    series = [replace(s, movies={**movies, "m3": "c"}) for s in series]
    series = [replace(s, biological={**s.biological, "c": "prep 2"}) for s in series]
    assert "(2 of the movies have no biological replicate)" in ft.figure_footer(_facts(*series))


@pytest.mark.parametrize("turned", [False, True])
def test_many_series_of_two_sets_are_totaled_for_each_set(turned) -> None:
    """The sets group the same movies in different ways, and each layer draws only one movie."""
    apart = {"a": "prep 1", "b": "prep 2"}
    together = {"a": "prep 1", "b": "prep 1"}
    series = [
        ft.SeriesReplicates("s0", {"m1": "a"}, apart, analysis_set="apart, version 1"),
        ft.SeriesReplicates("s1", {"m2": "b"}, apart, analysis_set="apart, version 1"),
        *(
            ft.SeriesReplicates(f"t{k}", {"m2": "b"}, together, analysis_set="together, version 1")
            for k in range(ft.SERIES_LISTED)
        ),
    ]
    text = ft.figure_footer(_facts(*(series[::-1] if turned else series)))
    counts = "biological replicates, 2 movies, 2 molecules."
    assert f"2 of the 8 series (apart, version 1): {ft.NESTED}: 2 {counts}" in text
    counts = "biological replicate, 1 movie, 1 molecule."
    assert f"6 of the 8 series (together, version 1): {ft.NESTED}: 1 {counts}" in text


def test_a_set_that_only_some_series_draw_names_them() -> None:
    text = ft.figure_footer(
        _facts(
            ft.SeriesReplicates("a", TWO, analysis_set="WT, version 1"),
            ft.SeriesReplicates("b", TWO, analysis_set="Mutant, version 4"),
            ft.SeriesReplicates("c", TWO),
        )
    )
    assert "Analysis sets: WT, version 1 (for a); Mutant, version 4 (for b)." in text


def test_the_footer_counts_the_molecules_of_other_projects() -> None:
    def footer(*elsewhere: int) -> str:
        series = [ft.SeriesReplicates(f"s{k}", TWO, elsewhere=n) for k, n in enumerate(elsewhere)]
        return ft.figure_footer(_facts(*series))

    one = " A figure reads one project: {} not drawn. Tether 1.0.0."
    four = "4 molecules of the analysis set are in other projects and are"
    assert footer(4) == footer(0).replace(" Tether 1.0.0.", one.format(four))
    assert "1 molecule of the analysis set is in another project and is not drawn." in footer(1)
    # Each series that is not whole has its number, also when the counts above are totals.
    said = "molecules that an analysis set has in other projects are not drawn"
    assert f"{said} (s0: 4 molecules, s2: 1 molecule)." in footer(4, 0, 1)
    assert f"{said} (s7: 2 molecules)." in footer(*7 * [0], 2)
    assert "project" not in footer(0) + footer(0, 0)


def test_the_footer_is_one_line_whatever_a_label_holds() -> None:
    series = [ft.SeriesReplicates("a\n# b", TWO), ft.SeriesReplicates("c", TWO)]
    assert "\n" not in ft.figure_footer(_facts(*series))


# --- the figures of compose_plot ----------------------------------------------------------------


@pytest.fixture(scope="module")
def store(tmp_path_factory):
    """Six molecules of two movies (four and two), with a two-state model; no transition in m5."""
    states = np.array([[(j // (5 + i)) % 2 for j in range(40)] for i in range(6)])
    states[5] = 0
    project, keys = build_store_with_model(
        tmp_path_factory.mktemp("footer"), states, np.array([0.2, 0.8]), model_name=MODEL
    )
    with h5py.File(project.path, "r+") as f:
        rows = np.concatenate([f["movies"][TABLE][()]] * 2)
        rows["movie_id"][1], rows["sha256"][1] = b"mov-2", b"b" * 64
        del f["movies"][TABLE]
        f["movies"].create_dataset(TABLE, data=rows, maxshape=(None,))
        table = f["molecules"][TABLE][()]
        table["movie_id"][4:] = b"mov-2"
        f["molecules"][TABLE][()] = table
    return project, keys


def _version(project, keys, name: str, **changes: object) -> sets.AnalysisSetVersion:
    definition = replace(
        sets.AnalysisSetDefinition(name, AnalysisMode.APPARENT, {sets.OWNER: tuple(keys)}),
        kinetic=False,
        **changes,
    )
    project.acquire_lock()
    try:
        saved = sets.save_analysis_set(project, definition, ME)
        return sets.freeze_analysis_set(project, saved.set_id, ME)
    finally:
        project.release_lock()


def _export(outcome, stem, **changes):
    result = export_figure(
        outcome.figure,
        stem,
        tether_export="plot:test",
        source="exp.tether",
        parameters=outcome.export_parameters(),
        formats=("svg",),
        data_csv=True,
        **changes,
    )
    sidecar = json.loads(result.provenance_path.read_text(encoding="utf-8"))
    return sidecar["parameters"], result.data_paths["data"].read_text(encoding="utf-8")


@pytest.mark.parametrize("plot_id", [spec.id for spec in PLOTS])
def test_every_plot_type_has_the_footer_of_the_one_template(store, plot_id) -> None:
    project, _keys = store
    outcome = compose_plot(project.path, plot_id, [PlotSeries("all")], model_name=MODEL)
    assert outcome.drawn, outcome.missing
    text = outcome.footer
    assert drawn_footer(outcome.figure) == text
    e = "apparent E" if plot_id in APPARENT_E_PLOTS else "no FRET efficiency"
    assert text.startswith(f"The plot shows {e}. {ft.TECHNICAL_ONLY}: 2 movies, 6 molecules")
    assert text.endswith(f"Tether {__version__}.")
    assert ("State model: VB-HMM of each trace" in text) is plot_spec(plot_id).needs_model
    assert (ft.NO_INTERVAL in text) is not plot_id.endswith("_ci")
    assert ("rates are per frame." in text) is (plot_id in RATE_PLOTS)
    # The same composition gives the same footer again.
    again = compose_plot(project.path, plot_id, [PlotSeries("all")], model_name=MODEL)
    assert again.footer == text


def test_the_bootstrap_band_is_named_with_its_unit_and_its_parameters(store) -> None:
    project, _keys = store
    outcome = compose_plot(project.path, f"{HISTOGRAM}_ci", [PlotSeries("all")])
    ((_, result),) = outcome.results
    assert (
        f"The band is the pointwise 95% percentile interval of {result.n_resamples} bootstrap "
        f"resamples of the molecules, not of the replicates (seed {result.seed}). "
    ) in outcome.footer
    # A resample cannot fill an empty bin, so its band has no width (PR 2270).
    assert (result.counts == 0).any()
    assert 'An empty bin means "not observed", not "demonstrated absent".' in outcome.footer
    full = replace(result, histogram=replace(result.histogram, counts=result.counts + 1))
    assert "empty bin" not in ft.interval_sentence(full)
    # An empty bin of any layer has its words, and layers with the same settings share a sentence.
    for layers in ((full, result), (result, full)):
        assert ft.interval_sentence(*layers) == ft.interval_sentence(result)


@pytest.mark.parametrize(
    ("settings", "seconds", "unit"),
    [({}, 0.1, "s"), ({}, 1.0, "s"), ({"rate_unit": "frame"}, 0.1, "frame"), ({}, None, "frame")],
)
def test_a_dwell_time_figure_names_the_unit_of_its_rates(
    store, tmp_path, settings, seconds, unit
) -> None:
    """The figure, the provenance and each table agree on the unit (#941)."""
    project, _keys = store
    with h5py.File(project.path, "r") as f:
        movies = [movie.decode() for movie in f["movies"][TABLE]["movie_id"]]
    outcome = compose_plot(
        project.path,
        "population_dwell_times",
        [PlotSeries("all")],
        model_name=MODEL,
        frame_times=dict.fromkeys(movies, seconds),
        settings=settings,
    )
    assert outcome.drawn, outcome.missing
    assert outcome.settings["rate_unit"] == unit
    other = ft.RATE_SENTENCES["frame" if unit == "s" else "s"]
    assert ft.RATE_SENTENCES[unit] in outcome.footer and other not in outcome.footer
    parameters, table = _export(outcome, tmp_path / "dwell")
    assert parameters["footer"]["default"] == outcome.footer
    assert f"# footer: {outcome.footer}\n" in table
    axis = "s" if unit == "s" else "frames"
    assert outcome.figure.axes[-1].get_xlabel() == f"Dwell time ({axis})"


def test_a_fit_that_stores_no_means_still_has_its_number_of_states(store, tmp_path) -> None:
    project, _keys = store
    path = tmp_path / "no-means.tether"
    shutil.copyfile(project.path, path)
    with h5py.File(path, "r+") as f:
        del f["idealization"][MODEL]["mean"]
    outcome = compose_plot(path, "population_state_number", [PlotSeries("all")], model_name=MODEL)
    assert outcome.drawn, outcome.missing
    assert "(2 states;" in outcome.footer


def test_the_footer_reads_the_model_without_its_traces(store, monkeypatch) -> None:
    """A full read of a fit loads every trace of it (#2064). The plot does one, the footer none."""
    from tether.project import idealize
    from tether.services import plots

    def refuse(*_args, **_kwargs):
        raise AssertionError("the footer read the whole model")

    real = plots._default_footer

    def watched(*args, **kwargs):
        with monkeypatch.context() as patch:
            patch.setattr(idealize, "read_idealization", refuse)
            return real(*args, **kwargs)

    monkeypatch.setattr(plots, "_default_footer", watched)
    outcome = compose_plot(store[0].path, TDP, [PlotSeries("all")], model_name=MODEL)
    assert "State model: VB-HMM of each trace" in outcome.footer


def test_a_plot_that_counts_fewer_molecules_than_it_read_says_so(store) -> None:
    project, _keys = store
    text = compose_plot(project.path, TDP, [PlotSeries("all")], model_name=MODEL).footer
    assert "2 movies, 6 molecules (5 of them in the plot)." in text


def test_a_set_version_gives_the_replicates_and_its_name(store) -> None:
    project, keys = store
    replicates = {sets.OWNER: {"mov-1": "prep 1", "mov-2": "prep 2"}}
    nested = _version(project, keys, "nested", biological_replicates=replicates)
    assert set(nested.movies_in(project)) == {"mov-1", "mov-2"}
    text = compose_plot(project.path, HISTOGRAM, [PlotSeries("all", nested)]).footer
    assert f"{ft.NESTED}: 2 biological replicates, 2 movies, 6 molecules." in text
    assert ft.TECHNICAL_ONLY not in text
    assert "Analysis set: nested, version 1." in text

    per_movie = _version(
        project,
        keys,
        "per movie",
        biological_replicates=replicates,
        scope=sets.SetScope.PER_MOVIE,
    )
    series = [PlotSeries(s.label, s) for s in per_movie.series()]
    text = compose_plot(project.path, HISTOGRAM, series).footer
    assert "1 biological replicate, 1 movie, 4 molecules." in text
    assert "1 biological replicate, 1 movie, 2 molecules." in text
    assert text.count("per movie, version 1") == 1

    partly = _version(
        project, keys, "partly", biological_replicates={sets.OWNER: {"mov-1": "prep 1"}}
    )
    text = compose_plot(project.path, HISTOGRAM, [PlotSeries("all", partly)]).footer
    assert ft.TECHNICAL_ONLY in text and ft.NESTED not in text


def test_a_copy_of_a_movie_adds_no_replicate_without_an_analysis_set(store, tmp_path) -> None:
    """Two movies with one checksum are one technical replicate (ADR-0180)."""
    path = tmp_path / "copy.tether"
    shutil.copyfile(store[0].path, path)
    with h5py.File(path, "r+") as f:
        rows = f["movies"][TABLE][()]
        rows["sha256"] = b"c" * 64
        f["movies"][TABLE][()] = rows
    text = compose_plot(path, HISTOGRAM, [PlotSeries("all")]).footer
    assert f"{ft.TECHNICAL_ONLY}: 1 movie, 6 molecules." in text


def test_two_movies_of_one_file_are_one_technical_replicate(store, monkeypatch) -> None:
    project, keys = store
    version = _version(project, keys, "one file")
    same = tuple(replace(m, technical_replicate="c" * 64) for m in version.movies)
    monkeypatch.setattr(sets.AnalysisSetVersion, "molecule_keys_in", lambda *_: tuple(keys))
    text = compose_plot(
        project.path, HISTOGRAM, [PlotSeries("all", replace(version, movies=same))]
    ).footer
    assert f"{ft.TECHNICAL_ONLY}: 1 movie, 6 molecules." in text


def test_a_corrected_histogram_names_the_applied_correction_version(tmp_path) -> None:
    project = corrected_review_project(tmp_path)
    project.release_lock()
    text = compose_plot(project.path, HISTOGRAM, [PlotSeries("all")], efficiency="corrected").footer
    assert text.startswith("The plot shows corrected E (correction version 1).")
    assert "apparent E" not in text


# --- the edited and the hidden footer -----------------------------------------------------------


@pytest.mark.parametrize("own", [None, "My own words, cost $5 and $6.", ""])
def test_the_files_keep_the_default_text_whatever_the_figure_shows(store, tmp_path, own) -> None:
    project, _keys = store
    settings = {} if own is None else {"footer": own}
    outcome = compose_plot(project.path, HISTOGRAM, [PlotSeries("all")], settings=settings)
    default = compose_plot(project.path, HISTOGRAM, [PlotSeries("all")]).footer
    assert outcome.footer == default
    shown = default if own is None else own
    assert drawn_footer(outcome.figure) == shown

    parameters, table = _export(outcome, tmp_path / "figure")
    assert parameters["footer"] == {"default": default, "shown": shown or None}
    assert f"# footer: {default}\n" in table


def _svg_lines(stem) -> list[str]:
    """The drawn lines of an exported figure: Matplotlib writes each beside its glyphs."""
    text = stem.with_suffix(".svg").read_text(encoding="utf-8")
    return re.findall(r"<!-- (.*?) -->", text, flags=re.DOTALL)


def test_the_stamp_is_the_last_line_of_the_footer_of_the_files_alone(store, tmp_path) -> None:
    project, _keys = store
    outcome = compose_plot(project.path, HISTOGRAM, [PlotSeries("all")])
    stamp = "plot:test · 2026-01-01T00:00:00+00:00"
    for name in ("first", "second"):
        _export(outcome, tmp_path / name, created_utc="2026-01-01T00:00:00+00:00")
        assert _svg_lines(tmp_path / name).count(stamp) == 1
        assert drawn_footer(outcome.figure) == outcome.footer
    # An export with no stamp has none, also after an export with one, or after one that failed.
    with pytest.raises(OSError):
        _export(outcome, tmp_path / "no such folder" / "figure")
    assert drawn_footer(outcome.figure) == outcome.footer
    _export(outcome, tmp_path / "clean", stamp=False)
    assert not any("plot:test" in line for line in _svg_lines(tmp_path / "clean"))

    own = compose_plot(project.path, HISTOGRAM, [PlotSeries("all")], settings={"footer": "Mine"})
    _export(own, tmp_path / "own", created_utc="2026-01-01T00:00:00+00:00")
    assert _svg_lines(tmp_path / "own")[-2:] == ["Mine", f"Tether {__version__} · {stamp}"]


def test_the_caller_cannot_give_another_footer_than_the_figure_has(store, tmp_path) -> None:
    project, _keys = store
    outcome = compose_plot(project.path, HISTOGRAM, [PlotSeries("all")])
    with pytest.raises(ValueError, match="contradicts the footer"):
        export_figure(
            outcome.figure,
            tmp_path / "figure",
            tether_export="plot:test",
            source="exp.tether",
            parameters={"footer": {"default": "other", "shown": None}},
        )


@pytest.mark.parametrize("size", [(6.4, 4.8), (4.0, 3.0), (12.0, 5.0)])
def test_the_footer_stays_inside_the_figure_and_clear_of_the_panels(store, size) -> None:
    from matplotlib.backends.backend_agg import FigureCanvasAgg

    project, _keys = store
    outcome = compose_plot(project.path, TDP, [PlotSeries("all")], model_name=MODEL)
    figure = outcome.figure
    figure.set_size_inches(size)
    canvas = FigureCanvasAgg(figure)
    canvas.draw()
    renderer = canvas.get_renderer()
    footer = figure.texts[-1].get_window_extent(renderer)
    width, _height = figure.get_size_inches() * figure.dpi
    assert footer.x0 >= 0 and footer.y0 >= 0
    assert footer.x1 <= width * 0.995  # a margin on the right, as on the left
    assert all(ax.get_tightbbox(renderer).y0 >= footer.y1 for ax in figure.axes)


@pytest.mark.parametrize(
    "text",
    [
        "x" * 200,
        "a word " + "y" * 300 + " and more",
        "\n".join(f"line {k}" for k in range(100)),
        "a cost of $\\foo{$ and " + "z" * 150,
    ],
)
def test_a_long_word_and_many_lines_are_written_in_full(store, tmp_path, text) -> None:
    from matplotlib.backends.backend_agg import FigureCanvasAgg

    project, _keys = store
    outcome = compose_plot(project.path, HISTOGRAM, [PlotSeries("all")], settings={"footer": text})
    figure = outcome.figure
    size = tuple(figure.get_size_inches())
    with warnings.catch_warnings():
        warnings.simplefilter("error")  # Matplotlib warns of a layout with no room
        _export(outcome, tmp_path / "long", stamp=False)
        assert tuple(figure.get_size_inches()) == size
        with _room_for_the_footer(figure):
            canvas = FigureCanvasAgg(figure)
            canvas.draw()
            width, height = figure.get_size_inches() * figure.dpi
            ((footer,), (axes,)) = figure.texts, figure.axes
            box = footer.get_window_extent(canvas.get_renderer())
            panel, frame = axes.get_tightbbox(canvas.get_renderer()), axes.bbox.frozen()
    assert box.x0 >= 0 and box.x1 <= width * 0.995 and box.y0 >= 0 and box.y1 <= height
    assert panel.y0 >= box.y1
    assert frame.height > 0.3 * size[1] * figure.dpi
    drawn = "".join(line for line in _svg_lines(tmp_path / "long"))
    assert text.replace("\n", "").replace(" ", "") in drawn.replace(" ", "")


def test_a_shared_axis_label_stays_above_the_footer() -> None:
    from matplotlib.backends.backend_agg import FigureCanvasAgg
    from matplotlib.figure import Figure

    figure = Figure(layout="constrained")
    figure.subplots(1, 2)
    label = figure.supxlabel("Time (s)")
    canvas = FigureCanvasAgg(figure)
    canvas.draw()
    alone = label.get_window_extent(canvas.get_renderer()).y0

    set_figure_footer(figure, "The plot shows apparent E.")
    canvas.draw()
    renderer = canvas.get_renderer()
    assert figure.get_supxlabel() == "Time (s)"
    (footer,) = (t for t in figure.texts if t is not label)
    box = label.get_window_extent(renderer)
    assert box.y0 >= footer.get_window_extent(renderer).y1
    assert all(ax.get_tightbbox(renderer).y0 >= box.y1 for ax in figure.axes)

    set_figure_footer(figure, "The plot shows apparent E.", "")
    canvas.draw()
    assert figure.texts == [label] and figure.get_supxlabel() == "Time (s)"
    assert label.get_window_extent(canvas.get_renderer()).y0 == pytest.approx(alone)


def test_a_second_footer_replaces_the_first() -> None:
    from matplotlib.figure import Figure

    figure = Figure(layout="constrained")
    figure.add_subplot()
    set_figure_footer(figure, "default", "")
    assert figure.texts == []
    set_figure_footer(figure, "default")
    set_figure_footer(figure, "default", "other")
    assert [t.get_text() for t in figure.texts] == ["other"]
    set_figure_footer(figure, "default", "")
    assert drawn_footer(figure) == ""
    figure.draw_without_rendering()


@pytest.mark.parametrize("value", [3, "x" * (FOOTER_LIMIT + 1)])
def test_a_footer_that_is_not_a_short_text_is_refused(value) -> None:
    with pytest.raises(ValueError, match="'footer' is a text of at most"):
        check_settings(HISTOGRAM, {"footer": value})
    assert check_settings(HISTOGRAM, {"footer": "  \n"}) == {"footer": ""}


@pytest.mark.parametrize("plot_id", [HISTOGRAM, TDP, "population_dwell_times"])
def test_the_settings_of_a_figure_draw_it_again(store, plot_id) -> None:
    """Also those that nobody chose, which are ``None`` by default."""
    project, _keys = store
    series = [PlotSeries("all")]
    assert check_settings(plot_id, {"footer": None, "x_range": None}) == {}
    defaults = {k: v for k, v in setting_defaults(plot_id).items() if k != "rate_unit"}
    first = compose_plot(project.path, plot_id, series, model_name=MODEL, settings=defaults)
    again = compose_plot(project.path, plot_id, series, model_name=MODEL, settings=first.settings)
    assert again.drawn, again.missing
    assert again.settings == first.settings and again.footer == first.footer
    saved = PlotComposition(HISTOGRAM, project.path, series, settings=(("footer", None),))
    assert saved.to_dict()["version"] == 1
