# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""``tether plot``: a saved plot composition to PDF, SVG or PNG (#659, FR-PLOT).

The tests check:

* the files and the provenance of the command have the bytes that **Export figure…** of the
  Analyze section writes for the same composition, also with stale fits, with a finished
  curation and with **Leave rejected molecules out of analysis** off;
* the command imports no GUI module and needs no display;
* stale fits are left out unless a series includes them, and a mix of frame times is refused;
* one composition is drawn for another project: each series is its filter, run there. A series
  with no filter, and a series that a project cannot give, are errors, and so is a layer of a
  plot of a model that curation leaves with no molecule (#2656);
* a frozen version of an analysis set gives the series, and the project gets a result snapshot. A
  layer that was added by condition finds its series by the id of the condition (#2640);
* the command says how many molecules of the set are in other projects, whatever the footer is, and
  refuses a series that has none in the drawn project (#2623);
* the files of an earlier figure of the same name stay, and the command names them;
* a model that was fitted again after the save gives a warning, the one of the application and of
  ``tether open-composition``, and none for another project (#2578);
* the format, the files that exist, the exit codes and the escaping of the printed text.
"""

from __future__ import annotations

import importlib.util
import json
import os
import re
import subprocess
import sys
from pathlib import Path

import h5py
import numpy as np
import pytest

from _analysis_store import build_store_with_model
from tether import cli_plot
from tether.analysis import population_dwell_times
from tether.analysis.saved_selection import SavedSelection
from tether.cli import main
from tether.io.filename import ConditionKey
from tether.project import Project
from tether.project import analysis_sets as sets
from tether.project import snapshots as snap
from tether.project.conditions import register_condition
from tether.project.correction_states import Actor, AnalysisMode
from tether.project.labels import CurationLabel
from tether.services import CommandFailed, PlotRequest, RequestRefused, SaveCompositionRequest, run
from tether.services import exports as service
from tether.services.compositions import PlotComposition, read_composition, series_text
from tether.services.plots import (
    ALL_MOLECULES,
    LayerModel,
    PlotSeries,
    compose_plot,
    selection_presets,
)

pytest.importorskip("matplotlib")

MODEL = "vbconhmm"
E_PLOT = "population_apparent_e_histogram"
STATES_PLOT = "population_state_number"
DWELL = "population_dwell_times"
OVERLAY = "population_model_gaussian_overlay"
PROBABILITY = "population_transition_prob_histogram"
WHEN = "2026-01-01T00:00:00+00:00"

_HAS_QT = all(importlib.util.find_spec(m) is not None for m in ("pyqtgraph", "PySide6"))
needs_qt = pytest.mark.skipif(not _HAS_QT, reason="pyqtgraph/PySide6 not installed")


def _store(folder: Path, name: str, conditions: str, *, stale=None, fitted=None) -> Path:
    """A project with one molecule for each letter of ``conditions``, half in each of two movies."""
    folder.mkdir(parents=True, exist_ok=True)
    n = len(conditions)
    states = np.array([[(j // (4 + i)) % 2 for j in range(48)] for i in range(n)])
    project, _keys = build_store_with_model(
        folder,
        states,
        np.array([0.2, 0.8]),
        stale=stale,
        fitted=fitted,
        model_name=MODEL,
        name=f"{name}.tether",
    )
    with h5py.File(project.path, "r+") as f:
        movies = f["movies/table"]
        row = movies[0]
        row["movie_id"] = b"mov-2"
        movies.resize((2,))
        movies[1] = row
        table = f["molecules/table"][:]
        for i, letter in enumerate(conditions):
            table["condition_id"][i] = letter
            table["molecule_key"][i] = f"{name}-{i}"
        table["movie_id"][n // 2 :] = b"mov-2"
        f["molecules/table"][:] = table
        f["idealization"][MODEL]["molecule_key"][...] = [f"{name}-{i}" for i in range(n)][:fitted]
    return Path(project.path)


@pytest.fixture
def one(tmp_path) -> Path:
    """Six molecules, four of condition ``a`` and two of ``b``; the fit of the second is stale."""
    return _store(tmp_path / "one", "one", "aabbaa", stale=[False, True] + 4 * [False])


def _saved(project: Path, plot: str = E_PLOT, series=("all",), **fields) -> str:
    """Save a composition beside ``project`` and return its path."""
    path = str(project.parent / "plot.json")
    if plot != E_PLOT:
        fields.setdefault("model", MODEL)
    run(
        SaveCompositionRequest(
            path=path, project=str(project), plot=plot, series=series, overwrite=True, **fields
        )
    )
    return path


def _files(folder: Path) -> dict[str, bytes]:
    # The guard of the destination is an empty hidden file that stays (#1490).
    return {p.name: p.read_bytes() for p in folder.iterdir() if p.suffix != ".guard"}


def _plot(composition: str, output: Path, **fields):
    output.parent.mkdir(exist_ok=True)
    return service.run_plot(
        PlotRequest(composition=composition, output=str(output), **fields), created_utc=WHEN
    )


def _finish(project: Path, undecided: str) -> None:
    from tether.project import curation_finishes as cf

    with h5py.File(project, "r+") as f:  # one accepted, the others undecided
        table = f["molecules/table"][:]
        table["curation_label"][0] = 1
        f["molecules/table"][:] = table
    owner = Project(project)
    with owner.write_lock():
        cf.finish_curation(
            owner, "mov-1", getattr(cf.Undecided, undecided), Actor.person("A. Curator")
        )


# --- the figure of the application --------------------------------------------------------------


@pytest.fixture
def section(qtbot):
    from tether.gui.analysis_section import AnalysisSection

    page = AnalysisSection()
    qtbot.addWidget(page.widget)
    yield page
    page.close()


@needs_qt
@pytest.mark.gui
@pytest.mark.parametrize(
    ("plot", "series", "finish"),
    [
        (E_PLOT, ("condition=a", "condition=b"), None),
        (E_PLOT, ("all",), "LEAVE_OUT"),
        (STATES_PLOT, ("condition=a", "stale:all"), None),
        (DWELL, ("condition=a",), "KEEP"),
    ],
)
def test_the_command_writes_the_files_that_the_application_writes(
    section, one, tmp_path, plot, series, finish
) -> None:
    if finish:
        _finish(one, finish)
    composition = _saved(one, plot, series)
    app, command = tmp_path / "app", tmp_path / "command"
    app.mkdir()
    section.set_project(one)
    assert section.open_composition(composition) is not None
    shown = section.export_figure(app / "fig", created_utc=WHEN)
    assert shown is not None, section._notice.text()

    result = _plot(composition, command / "fig", formats=("pdf", "svg", "png"))
    assert _files(command) == _files(app)
    assert set(_files(command)) == {"fig.pdf", "fig.svg", "fig.png", "fig.provenance.json"}
    assert result.outcome.export_parameters() == section.outcome.export_parameters()
    assert bool(result.rules) == bool(finish)


@needs_qt
@pytest.mark.gui
@pytest.mark.parametrize(("plot", "finish"), [(E_PLOT, None), (E_PLOT, "LEAVE_OUT"), (DWELL, None)])
def test_the_command_draws_the_rejected_molecules_as_the_application_does(
    section, one, tmp_path, plot, finish
) -> None:
    if finish:
        _finish(one, finish)
    Project(one).reject("one-3")
    kept = _plot(_saved(one, plot), tmp_path / "kept" / "fig.pdf")
    composition = _saved(one, plot, include_rejected=True)
    section.set_project(one)
    assert section.open_composition(composition) is not None
    app, command = tmp_path / "app", tmp_path / "command"
    app.mkdir()
    assert section.export_figure(app / "fig", created_utc=WHEN) is not None, section.notice_text

    result = _plot(composition, command / "fig", formats=("pdf", "svg", "png"))
    assert _files(command) == _files(app)
    assert result.rules == section._rule_words

    def drawn(plotted) -> set[str]:
        (entry,) = plotted.outcome.molecules
        return set(entry.molecule_ids)

    assert len(drawn(result) - drawn(kept)) == 1 and drawn(kept) < drawn(result)
    parameters = json.loads(_files(command)["fig.provenance.json"])["parameters"]
    assert parameters["include_rejected"] is True
    assert "include_rejected" not in kept.outcome.export_parameters()


def _as_version_8(composition: str) -> str:
    """Make the file what a Tether before format version 11 wrote (#2638)."""
    data = json.loads(Path(composition).read_text(encoding="utf-8"))
    assert data["version"] == 11
    del data["parameters"]["settings"]["only_fitted"]
    for entry in data["series"]:
        del entry["model"]
    Path(composition).write_text(json.dumps({**data, "version": 8}), encoding="utf-8")
    return composition


@needs_qt
@pytest.mark.gui
@pytest.mark.parametrize("old", [False, True])
def test_the_gaussians_over_molecules_with_no_fit_are_the_same_in_the_window(
    section, tmp_path, capsys, old
) -> None:
    """A new file leaves these molecules out, and an older one counts them (#2638)."""
    one = _store(tmp_path / "one", "one", "aabbaa", fitted=2)
    composition = _saved(one, OVERLAY)
    if old:
        _as_version_8(composition)
    app, command = tmp_path / "app", tmp_path / "command"
    app.mkdir()
    command.mkdir()
    section.set_project(one)
    assert section.open_composition(composition) is not None
    assert section.export_figure(app / "fig", created_utc=WHEN) is not None, section.notice_text
    _plot(composition, command / "fig", formats=("pdf", "svg", "png"))
    assert _files(command) == _files(app)
    (record,) = json.loads(_files(app)["fig.provenance.json"])["parameters"]["series"]
    assert record["molecule_identity"]["count"] == (6 if old else 2)

    does = "counts them, but the curves do not describe them" if old else "leaves them out"
    (warning,) = section.outcome.warnings
    assert "4 of its 6 molecule(s) have no fit" in warning and warning.endswith(f"{does}.")
    assert section.stale_warning_text == warning
    assert main(["plot", composition, "-o", str(tmp_path / "again.svg")]) == 0
    assert warning in capsys.readouterr().err
    population = section.population_text
    assert ("draws all 6" if old else "draws 2 of 6: 4 have no fit in the model") in population

    # A save keeps the choice of the file, and the default of the plot is the new one.
    again = tmp_path / "again.json"
    assert section.save_composition(again) is not None
    assert read_composition(again) == read_composition(composition)
    assert section.settings == ({"only_fitted": False} if old else {})
    section.reset_settings()
    assert section.outcome.results[0][1][0].n_molecules == 2


def test_the_command_runs_with_no_display_and_imports_no_gui_module(one, tmp_path) -> None:
    composition = _saved(one)
    out = tmp_path / "fig.pdf"
    code = (
        "import sys\n"
        "from tether.cli import main\n"
        f"code = main(['plot', {composition!r}, '-o', {str(out)!r}, '--data-csv'])\n"
        "gui = ('PySide6', 'PyQt5', 'PyQt6', 'pyqtgraph', 'napari')\n"
        "bad = [m for m in sys.modules if m.split('.')[0] in gui or m.startswith('tether.gui')]\n"
        "print('imported', sorted(bad), code)\n"
    )
    dropped = ("DISPLAY", "WAYLAND_DISPLAY", "QT_QPA_PLATFORM", "MPLBACKEND")
    env = {k: v for k, v in os.environ.items() if k not in dropped}
    done = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, env=env)
    assert done.returncode == 0, done.stderr
    assert done.stdout.splitlines()[-1] == "imported [] 0"
    assert out.is_file()


# --- the rules of the application ---------------------------------------------------------------


def test_stale_fits_are_left_out_unless_the_series_includes_them(one, tmp_path) -> None:
    default = _plot(_saved(one, STATES_PLOT), tmp_path / "a" / "fig.svg")
    stale = _plot(_saved(one, STATES_PLOT, ("stale:all",)), tmp_path / "b" / "fig.svg")
    assert [e.excluded for e in default.outcome.staleness] == [1]
    assert [e.excluded for e in stale.outcome.staleness] == [0]
    assert [r.n_molecules for _, r in default.outcome.results] == [5]
    assert [r.n_molecules for _, r in stale.outcome.results] == [6]
    record = json.loads((tmp_path / "b" / "fig.provenance.json").read_bytes())
    assert record["parameters"]["series"][0]["include_stale"] is True


def test_the_frame_time_comes_from_the_movies_and_a_mix_is_refused(one, tmp_path, capsys) -> None:
    from tether.project.movie_metadata import confirm_frame_time, set_frame_time

    composition = _saved(one, DWELL)
    result = _plot(composition, tmp_path / "out" / "frames.svg")
    assert result.outcome.frame_times[0].dt is None
    for movie, seconds in (("mov-1", 0.1), ("mov-2", 0.1)):
        set_frame_time(one, movie, seconds)
        confirm_frame_time(one, movie)
    result = _plot(composition, tmp_path / "out" / "seconds.svg")
    assert result.outcome.frame_times[0].dt == 0.1
    set_frame_time(one, "mov-2", 0.05)
    confirm_frame_time(one, "mov-2")
    out = tmp_path / "mixed.svg"
    assert main(["plot", composition, "-o", str(out)]) == 1
    assert "different frame times" in capsys.readouterr().err
    assert not out.exists()


def test_a_probability_per_frame_needs_one_frame_time(one, tmp_path, capsys) -> None:
    """The transition-probability histogram has no time axis, and the rule holds (#2669)."""
    from tether.project.movie_metadata import confirm_frame_time, set_frame_time

    composition = _saved(one, PROBABILITY)
    assert main(["plot", composition, "-o", str(tmp_path / "unknown.svg")]) == 0
    printed = capsys.readouterr()
    (warning,) = [line for line in printed.err.splitlines() if "frame time" in line]
    assert "per frame of an unknown length" in warning and "in seconds" not in warning
    assert "molecule(s) read" in printed.out and "frame time not verified" in printed.out

    for movie in ("mov-1", "mov-2"):
        set_frame_time(one, movie, 0.1)
        confirm_frame_time(one, movie)
    assert main(["plot", composition, "-o", str(tmp_path / "known.svg")]) == 0
    printed = capsys.readouterr()
    assert "0.1 s per frame" in printed.out and "frame time" not in printed.err

    set_frame_time(one, "mov-2", 0.05)
    confirm_frame_time(one, "mov-2")
    out = tmp_path / "mixed.svg"
    assert main(["plot", composition, "-o", str(out)]) == 1
    assert "mov-1: 0.1 s per frame, mov-2: 0.05 s per frame" in capsys.readouterr().err
    assert not out.exists()


# --- another project ----------------------------------------------------------------------------


def test_one_composition_is_drawn_for_other_projects(one, tmp_path, capsys) -> None:
    composition = _saved(one, series=("all", "condition=a"))
    before = Path(composition).read_bytes()
    counts = {}
    for name, conditions in (("two", "abb"), ("three", "aaab")):
        other = _store(tmp_path / name, name, conditions)
        result = _plot(composition, tmp_path / name / "fig.svg", project=str(other))
        counts[name] = [r.n_molecules for _, r in result.outcome.results]
        assert result.composition.project_path == str(other.resolve())
        record = json.loads((tmp_path / name / "fig.provenance.json").read_bytes())
        assert record["source_project"] == f"{name}.tether"
    assert counts == {"two": [3, 1], "three": [4, 3]}
    assert Path(composition).read_bytes() == before

    # The figure is the one of a composition that was saved for the other project.
    saved = _saved(other, series=("all", "condition=a"))
    _plot(saved, tmp_path / "saved" / "fig.svg")
    made = {k: v for k, v in _files(tmp_path / "three").items() if k.startswith("fig")}
    assert _files(tmp_path / "saved") == made

    # Exit 1, with no file, when no molecule of the other project fits a filter.
    empty = _store(tmp_path / "four", "four", "bb")
    assert main(["plot", composition, str(empty), "-o", str(tmp_path / "four.svg")]) == 1
    said = capsys.readouterr().err
    assert "four.tether has no molecule for the series 'a' (condition 'a')" in said
    assert not (tmp_path / "four.svg").exists()


def test_a_layer_that_curation_leaves_empty_is_an_error(one, tmp_path, capsys) -> None:
    def reject(project: Path, *rows: int) -> None:
        with h5py.File(project, "r+") as f:
            table = f["molecules/table"][:]
            table["curation_label"][list(rows)] = int(CurationLabel.REJECT)
            f["molecules/table"][:] = table

    composition = _saved(one, DWELL, ("condition=a", "condition=b"))
    other = _store(tmp_path / "two", "two", "aabb")
    for project, rows in ((one, (2, 3)), (other, (2,))):
        reject(project, *rows)
    # Each layer of the other project has a molecule, so it is drawn from the ones that are left.
    result = _plot(composition, tmp_path / "out" / "two.svg", project=str(other))
    for (_, drawn), keys in zip(
        result.outcome.results, (["two-0", "two-1"], ["two-3"]), strict=True
    ):
        own = population_dwell_times(other, MODEL, state=0, molecule_keys=keys)[0]
        np.testing.assert_array_equal(drawn.survival, own.survival)
        assert drawn.n_molecules == own.n_molecules == len(keys)
    capsys.readouterr()

    # No molecule of "b" is left in this one: the command gives the reason of the window.
    argv = ["plot", composition, "-o", str(tmp_path / "fig.svg")]
    assert main(argv) == 1
    presets = {s.name: s for s in selection_presets(one)["condition"]}
    series = [PlotSeries(name, presets[name]) for name in "ab"]
    window = compose_plot(one, DWELL, series, model_name=MODEL)
    assert "Layer 'b' has no molecule that the plot can draw after curation." in window.missing
    assert window.missing in capsys.readouterr().err
    assert not list(tmp_path.glob("fig*"))

    # A file that draws the rejected molecules draws the layer.
    composition = _saved(one, DWELL, ("condition=a", "condition=b"), include_rejected=True)
    assert main(["plot", composition, *argv[2:]]) == 0
    assert (tmp_path / "fig.svg").exists()


def test_a_plot_of_another_project_does_not_carry_the_fit_of_the_first(one, tmp_path) -> None:
    composition = _saved(one, STATES_PLOT)
    fit = read_composition(composition).fit
    assert fit is not None  # the file names the fit of its own project (#2149)
    assert _plot(composition, tmp_path / "same" / "fig.svg").composition.fit == fit
    other = _store(tmp_path / "two", "two", "abb")
    result = _plot(composition, tmp_path / "other" / "fig.svg", project=str(other))
    assert result.composition.model_name == MODEL and result.composition.fit is None


def test_the_project_of_the_composition_keeps_the_molecules_of_the_file(one, tmp_path) -> None:
    picked = PlotSeries("picked", SavedSelection("picked", str(one), ("one-0", "one-2")))
    composition = _saved(one, series=(series_text(picked),))
    result = _plot(composition, tmp_path / "out" / "same.svg", project=str(one))
    assert [r.n_molecules for _, r in result.outcome.results] == [2]
    # A list of molecules has no filter that another project can run.
    other = _store(tmp_path / "two", "two", "ab")
    with pytest.raises(RequestRefused, match="'picked' is a list of molecules of one.tether"):
        _plot(composition, tmp_path / "out" / "other.svg", project=str(other))
    assert not (tmp_path / "out" / "other.svg").exists()


def test_a_series_that_the_project_cannot_give_is_an_error(one, tmp_path, capsys) -> None:
    composition = _saved(one, series=("all", "condition=b"))
    with h5py.File(one, "r+") as f:
        table = f["molecules/table"][:]
        table["molecule_key"][2] = "gone"
        f["molecules/table"][:] = table
    out = tmp_path / "fig.svg"
    assert main(["plot", composition, "-o", str(out)]) == 1
    assert "tether plot: b: " in capsys.readouterr().err
    assert not out.exists()
    one.unlink()
    assert main(["plot", composition, "-o", str(out)]) == 2
    assert "cannot be found" in capsys.readouterr().err


# --- a version of an analysis set ---------------------------------------------------------------


@pytest.fixture
def with_set(one) -> Path:
    """``one`` with the set ``WT``: version 1 has all its molecules, version 2 the first four."""
    me = Actor.person("A. Curator")
    owner = Project.open(one)
    keys = tuple(f"one-{i}" for i in range(6))
    with owner.write_lock():
        made = sets.AnalysisSetDefinition("WT", AnalysisMode.APPARENT, {sets.OWNER: keys})
        first = sets.save_analysis_set(owner, made, me)
        sets.freeze_analysis_set(owner, first.set_id, me)
        fewer = sets.AnalysisSetDefinition("WT", AnalysisMode.APPARENT, {sets.OWNER: keys[:4]})
        sets.save_analysis_set(owner, fewer, me, set_id=first.set_id)
        sets.freeze_analysis_set(owner, first.set_id, me)
    return one


def test_a_version_of_a_set_gives_the_series_and_a_result_snapshot(
    with_set, tmp_path, capsys
) -> None:
    composition = _saved(with_set, STATES_PLOT)
    out = tmp_path / "latest.pdf"
    argv = ["plot", composition, "-o", str(out), "--set", "WT", "--by", "A. Curator"]
    assert main(argv) == 0
    printed = capsys.readouterr().out
    (saved,) = snap.read_result_snapshots(with_set)
    assert (saved.set_version, saved.saved_by.name) == (2, "A. Curator")
    assert f"result snapshot 1, of version 2 of the analysis set {saved.set_id}" in printed
    assert set(saved.figures) == {"pdf"} and saved.tables
    assert "WT, version 2" in saved.footer

    first = _plot(
        composition,
        tmp_path / "out" / "first.svg",
        analysis_set=saved.set_id,
        set_version=1,
        policy="plot each version",
    )
    assert first.snapshot.set_version == 1
    assert first.snapshot.saved_by.by == "policy"
    assert [len(e.molecule_ids) for e in first.outcome.molecules] == [5]
    assert len(snap.read_result_snapshots(with_set)) == 2

    # The series of a condition is that condition of the version, not of the project.
    composition = _saved(with_set, series=("condition=a", "condition=b"))
    split = _plot(composition, tmp_path / "out" / "split.svg", analysis_set="WT")
    assert [(e.label, len(e.molecule_ids)) for e in split.outcome.molecules] == [("a", 2), ("b", 2)]


@pytest.fixture
def with_linked_set(one) -> Path:
    """``one`` with the set ``WT``: its six molecules, and the three of the linked ``two``."""
    two = _store(one.parent.parent / "two", "two", "aac")
    owner = Project.open(one)
    me = Actor.person("A. Curator")
    with owner.write_lock():
        ref = sets.link_project(owner, two)
        members = {sets.OWNER: tuple(f"one-{i}" for i in range(6))}
        members[ref] = tuple(f"two-{i}" for i in range(3))
        groups = {"a": ((sets.OWNER, "a"), (ref, "a")), "c": ((ref, "c"),)}
        made = sets.AnalysisSetDefinition("WT", AnalysisMode.APPARENT, members, groups=groups)
        sets.freeze_analysis_set(owner, sets.save_analysis_set(owner, made, me).set_id, me)
    return one


@pytest.mark.parametrize("footer", [None, "", "Wild type at 25 °C."])
def test_a_figure_of_a_set_says_how_many_molecules_are_in_other_projects(
    with_linked_set, tmp_path, capsys, footer
) -> None:
    # The default footer, a hidden one, and a text of the user.
    settings = () if footer is None else (f"footer={json.dumps(footer)}",)
    composition = _saved(with_linked_set, series=("all", "condition=a"), settings=settings)
    argv = ["plot", composition, "-o", str(tmp_path / "fig.svg"), "--set", "WT"]
    assert main(argv) == 0
    printed = capsys.readouterr()
    assert "series All molecules: 6 molecule(s) read" in printed.out
    for label, n in (("All molecules", 3), ("a", 2)):
        assert (
            f"  warning: The series '{label}' leaves out {n} molecules of the analysis set, "
            "because they are in other projects and a figure reads one project."
        ) in printed.err.splitlines()
    record = json.loads((tmp_path / "fig.provenance.json").read_bytes())["parameters"]
    assert [s["molecules_in_other_projects"] for s in record["series"]] == [3, 2]
    drawn = record["footer"]["default"] if footer is None else footer or None
    assert record["footer"]["shown"] == drawn


def test_a_dwell_time_plot_of_a_set_is_drawn_from_the_molecules_of_each_layer(
    with_linked_set, tmp_path
) -> None:
    composition = _saved(with_linked_set, DWELL, ("all", "condition=a"))
    result = _plot(composition, tmp_path / "out" / "fig.svg", analysis_set="WT")
    # The fit of the second molecule is stale, and the three of the other project are not read.
    for (_, drawn), rows in zip(result.outcome.results, ((0, 2, 3, 4, 5), (0, 4, 5)), strict=True):
        keys = [f"one-{i}" for i in rows]
        own = population_dwell_times(with_linked_set, MODEL, state=0, molecule_keys=keys)[0]
        np.testing.assert_array_equal(drawn.survival, own.survival)
        assert drawn.n_molecules == own.n_molecules == len(rows)


def test_a_series_that_is_only_in_another_project_is_an_error(
    with_linked_set, tmp_path, capsys
) -> None:
    before = with_linked_set.read_bytes()
    picked = series_text(PlotSeries("c", SavedSelection("c", str(with_linked_set), ("one-0",))))
    composition = _saved(with_linked_set, series=("all", picked))
    argv = ["plot", composition, "-o", str(tmp_path / "out.svg"), "--set", "WT"]
    assert main(argv) == 1
    assert "its molecules are in other projects, not in one.tether" in capsys.readouterr().err
    assert not list(tmp_path.glob("out*"))
    assert with_linked_set.read_bytes() == before


def test_a_plot_without_a_set_writes_nothing_to_the_project(with_set, tmp_path) -> None:
    before = with_set.read_bytes()
    result = _plot(_saved(with_set, STATES_PLOT), tmp_path / "out" / "fig.svg", data_csv=True)
    assert result.snapshot is None
    assert result.files.data_paths
    assert with_set.read_bytes() == before


def test_a_set_a_version_or_a_series_that_does_not_exist_is_refused(with_set, tmp_path) -> None:
    every = _saved(with_set)
    out = tmp_path / "out" / "fig.svg"
    for fields, said in (
        ({"analysis_set": "KO"}, "no analysis set 'KO' in one.tether"),
        ({"analysis_set": "WT", "set_version": 3}, "has no version 3; its versions are 1, 2"),
        ({"set_version": 1}, "needs an analysis set"),
        ({"by": "A. Curator"}, "needs an analysis set"),
        ({"analysis_set": "WT", "by": "A", "policy": "b"}, "policy"),
    ):
        with pytest.raises(RequestRefused, match=said):
            _plot(every, out, **fields)
    picked = series_text(PlotSeries("mine", SavedSelection("picked", str(with_set), ("one-0",))))
    with pytest.raises(RequestRefused, match="has no series 'mine'; it has 'a', 'b'"):
        _plot(_saved(with_set, series=(picked,)), out, analysis_set="WT")
    assert _files(out.parent) == {}
    assert snap.read_result_snapshots(with_set) == []


def _label(project: Path, condition: str, construct: str) -> str:
    """Give the molecules of ``condition`` the condition of ``construct``; return its new id."""
    key = ConditionKey(construct_variant=construct)
    register_condition(project, key)
    with h5py.File(project, "r+") as f:
        table = f["molecules/table"][:]
        table["condition_id"][table["condition_id"] == condition.encode()] = key.condition_id()
        f["molecules/table"][:] = table
    return key.condition_id()


def _freeze(project: Path, name: str, **groups) -> None:
    """Freeze a version of the set ``name`` with the six molecules of ``project``."""
    me, owner = Actor.person("A. Curator"), Project.open(project)
    members = {sets.OWNER: tuple(f"one-{i}" for i in range(6))}
    named = {group: tuple((sets.OWNER, c) for c in held) for group, held in groups.items()}
    made = sets.AnalysisSetDefinition(name, AnalysisMode.APPARENT, members, groups=named)
    with owner.write_lock():
        sets.freeze_analysis_set(owner, sets.save_analysis_set(owner, made, me).set_id, me)


@pytest.mark.parametrize("saved", ["before", "after"])
def test_a_layer_by_condition_finds_its_series_of_a_version(one, tmp_path, saved) -> None:
    # #2640: a series of a version has the id of the condition in its label.
    wild, mutant = _label(one, "a", "WT"), _label(one, "b", "G7A")
    _freeze(one, "set")
    composition = Path(_saved(one, series=(f"condition={mutant}", f"condition={wild}")))
    record = json.loads(composition.read_text(encoding="utf-8"))
    names = ["G7A", "WT"]
    assert [s["label"] for s in record["series"]] == names
    if saved == "before":  # the name of the layer and of its selection was the id
        names = [mutant, wild]
        for entry, name in zip(record["series"], names, strict=True):
            entry["label"] = entry["selection"]["name"] = name
        composition.write_text(json.dumps(record), encoding="utf-8")
    result = _plot(str(composition), tmp_path / "out" / "fig.svg", analysis_set="set")
    drawn = [(e.label, len(e.molecule_ids)) for e in result.outcome.molecules]
    assert drawn == [(names[0], 2), (names[1], 4)]


def _named(composition: str, label: str) -> str:
    """Give the one layer of the file ``composition`` the name ``label``."""
    record = json.loads(Path(composition).read_text(encoding="utf-8"))
    record["series"][0]["label"] = label
    Path(composition).write_text(json.dumps(record), encoding="utf-8")
    return composition


def test_a_layer_by_condition_takes_no_group_that_lacks_its_condition(one, tmp_path) -> None:
    wild, mutant = _label(one, "a", "WT"), _label(one, "b", "G7A")
    composition = _saved(one, series=(f"condition={wild}",))
    _freeze(one, "split", **{"WT": [mutant], "other": [wild]})
    _freeze(one, "second", **{"WT (2)": [mutant], "other": [wild]})
    out = tmp_path / "out" / "fig.svg"
    # The window adds " (2)" to the name of a layer that another layer has, so that is no choice.
    for analysis_set, label in (("split", "WT"), ("second", "WT (2)")):
        said = f"no series '{label}' with the condition '{wild}'; it has 'other', '{label}'"
        with pytest.raises(RequestRefused, match=re.escape(said)) as refused:
            _plot(_named(composition, label), out, analysis_set=analysis_set)
        assert f"To draw the group '{label}'" in str(refused.value)  # a person can have typed it
    assert _files(out.parent) == {}
    # A name that a person gave the layer chooses the group with that name, as before.
    _freeze(one, "chosen", mutant=[mutant], other=[wild])
    _plot(_named(composition, "mutant"), tmp_path / "named" / "fig.svg", analysis_set="chosen")
    _named(composition, "WT")
    # A group with the name of the layer is its series when it holds the condition.
    _freeze(one, "pooled", WT=[wild, mutant])
    result = _plot(composition, out, analysis_set="pooled")
    assert [len(e.molecule_ids) for e in result.outcome.molecules] == [6]


def test_a_condition_of_another_project_gives_no_group_to_a_layer(one, tmp_path) -> None:
    # The group "WT" holds the condition in the linked project only, and a figure reads the owner.
    wild, mutant = _label(one, "a", "WT"), _label(one, "b", "G7A")
    two = _store(tmp_path / "two", "two", "aac")
    assert _label(two, "a", "WT") == wild
    me, owner = Actor.person("A. Curator"), Project.open(one)
    with owner.write_lock():
        ref = sets.link_project(owner, two)
        members = {sets.OWNER: tuple(f"one-{i}" for i in range(6)), ref: ("two-0", "two-1")}
        groups = {"WT": ((ref, wild), (sets.OWNER, mutant)), "other": ((sets.OWNER, wild),)}
        made = sets.AnalysisSetDefinition("set", AnalysisMode.APPARENT, members, groups=groups)
        sets.freeze_analysis_set(owner, sets.save_analysis_set(owner, made, me).set_id, me)
    out = tmp_path / "out" / "fig.svg"
    with pytest.raises(RequestRefused, match=f"no series 'WT' with the condition '{wild}'"):
        _plot(_saved(one, series=(f"condition={wild}",)), out, analysis_set="set")
    assert _files(out.parent) == {}


def test_a_label_of_two_series_of_a_version_is_refused(one, tmp_path, capsys, monkeypatch) -> None:
    me = Actor.person("A. Curator")
    keys = tuple(f"one-{i}" for i in range(6))
    groups = {"a": ((sets.OWNER, "b"),)}
    made = sets.AnalysisSetDefinition(
        "WT", AnalysisMode.APPARENT, {sets.OWNER: keys}, groups=groups
    )
    owner = Project.open(one)
    with owner.write_lock(), monkeypatch.context() as before:
        before.setattr(sets, "_label_problems", lambda series: [])  # a version before #2632
        version = sets.freeze_analysis_set(
            owner, sets.save_analysis_set(owner, made, me).set_id, me
        )
    assert [s.label for s in version.series()] == ["a", "a"]
    stored = one.read_bytes()
    # By the name of the selection, and by the label of a series whose selection has no such name.
    picked = series_text(PlotSeries("a", SavedSelection("picked", str(one), ("one-0",))))
    for series in ("condition=a", picked):
        argv = ["plot", _saved(one, series=(series,)), "-o", str(tmp_path / "out.svg")]
        assert main([*argv, "--set", "WT"]) == 2
        said = "version 1 of the analysis set 'WT' has 2 series with the label 'a'"
        assert said in capsys.readouterr().err
    assert not list(tmp_path.glob("out*"))
    assert one.read_bytes() == stored
    # A figure of the whole version names no series by its label.
    whole = _plot(_saved(one), tmp_path / "out" / "fig.svg", analysis_set="WT")
    assert whole.snapshot is not None


def test_a_set_that_is_not_frozen_is_refused(one, tmp_path) -> None:
    made = sets.AnalysisSetDefinition("WT", AnalysisMode.APPARENT, {sets.OWNER: ("one-0",)})
    owner = Project.open(one)
    with owner.write_lock():
        sets.save_analysis_set(owner, made, Actor.person("A. Curator"))
    with pytest.raises(RequestRefused, match="'WT' has no frozen version; freeze it first"):
        _plot(_saved(one), tmp_path / "out" / "fig.svg", analysis_set="WT")
    assert _files(tmp_path / "out") == {}


def test_a_figure_of_a_set_needs_the_lock_of_the_project(with_set, tmp_path) -> None:
    from tether.project import lock

    composition = _saved(with_set)
    holder = lock.acquire(with_set, identity=lock.LockIdentity("another-host", "another", 4242))
    try:
        with pytest.raises(CommandFailed, match="another@another-host"):
            _plot(composition, tmp_path / "out" / "fig.svg", analysis_set="WT")
        _plot(composition, tmp_path / "out" / "plain.svg")  # a plain plot only reads
    finally:
        lock.release(with_set, holder)
    assert "fig.svg" not in _files(tmp_path / "out")


# --- a model that was fitted again after the save (#2578) ---------------------------------------


def _fit_again(project: Path, name: str = MODEL) -> None:
    """Give the stored model the time of another fit."""
    with h5py.File(project, "r+") as f:
        f["idealization"][name].attrs["created_utc"] = "2026-12-02T08:05:00+00:00"


def _warnings(capsys, *argv: str) -> list[str]:
    """Run a command that ends with exit code 0, and return its lines about another fit."""
    assert main(list(argv)) == 0
    printed = capsys.readouterr()
    assert "another fit" not in printed.out
    return [line for line in printed.err.splitlines() if "another fit" in line]


@pytest.mark.parametrize("options", [(), ("--set", "WT")])
def test_both_commands_name_the_fit_of_the_file_after_a_new_fit(
    with_set, tmp_path, capsys, options
) -> None:
    composition = _saved(with_set, STATES_PLOT)
    fit = read_composition(composition).fit
    plot = ("plot", composition, "-o", str(tmp_path / "fig.svg"), "--force", *options)
    opened = ("open-composition", composition)
    assert _warnings(capsys, *plot) == _warnings(capsys, *opened) == []  # the same fit
    (tmp_path / "fig.svg").unlink()

    _fit_again(with_set)
    said = f"The file was saved with another fit of model {MODEL}: {fit.text()}."
    assert _warnings(capsys, *plot) == _warnings(capsys, *opened) == [f"  warning: {said}"]
    assert (tmp_path / "fig.svg").is_file()


@pytest.mark.parametrize(
    ("step", "options"), [("_export_composition", ()), ("_export_version", ("--set", "WT"))]
)
def test_a_fit_that_is_saved_while_the_command_runs_is_named_too(
    with_set, tmp_path, capsys, monkeypatch, step, options
) -> None:
    composition = _saved(with_set, STATES_PLOT)
    export = getattr(service, step)

    def fitted_again_before_the_draw(*args):
        _fit_again(with_set)
        return export(*args)

    monkeypatch.setattr(service, step, fitted_again_before_the_draw)
    argv = ("plot", composition, "-o", str(tmp_path / "fig.svg"), *options)
    assert len(_warnings(capsys, *argv)) == 1


@needs_qt
@pytest.mark.gui
def test_the_window_and_both_commands_have_one_text_for_another_fit(
    section, one, tmp_path, capsys
) -> None:
    composition = _saved(one, STATES_PLOT)
    _fit_again(one)
    section.set_project(one)
    assert section.open_composition(composition) is not None
    _opened, said = section.notice_text.splitlines()
    (plotted,) = _warnings(capsys, "plot", composition, "-o", str(tmp_path / "fig.svg"))
    (opened,) = _warnings(capsys, "open-composition", composition)
    assert plotted == opened == f"  warning: {said}"


@pytest.mark.parametrize(
    ("version", "plot", "fields"),
    [
        (1, STATES_PLOT, {"model_name": MODEL}),
        (7, STATES_PLOT, {"model_name": MODEL, "include_rejected": True}),
        (1, E_PLOT, {}),  # reads no model
    ],
)
def test_a_file_that_names_no_fit_gives_no_word_of_it(
    one, tmp_path, capsys, version, plot, fields
) -> None:
    record = PlotComposition(plot, str(one), (PlotSeries(ALL_MOLECULES, None),), **fields)
    assert record.to_dict()["version"] == version
    path = tmp_path / "old.json"
    path.write_text(record.to_text(), encoding="utf-8")
    _fit_again(one)
    assert _warnings(capsys, "plot", str(path), "-o", str(tmp_path / "fig.svg")) == []
    assert _warnings(capsys, "open-composition", str(path)) == []


def test_a_plot_of_another_project_gives_no_word_of_the_fit(one, tmp_path, capsys) -> None:
    composition = _saved(one, STATES_PLOT)
    _fit_again(one)  # the project of the file has another fit too
    other = _store(tmp_path / "two", "two", "abb")
    _fit_again(other)
    argv = ("plot", composition, str(other), "-o", str(tmp_path / "fig.svg"))
    assert _warnings(capsys, *argv) == []


def test_a_set_of_another_project_gives_no_word_of_the_fit(with_set, tmp_path, capsys) -> None:
    first = _store(tmp_path / "two", "two", "abb")
    composition = _saved(first, STATES_PLOT)
    _fit_again(with_set)
    out = tmp_path / "out" / "fig.svg"
    result = _plot(composition, out, project=str(with_set), analysis_set="WT")
    assert result.composition.fit is None and result.refit is None
    argv = ("plot", composition, str(with_set), "-o", str(out), "--set", "WT", "--force")
    assert _warnings(capsys, *argv) == []


def test_the_warning_of_another_fit_escapes_control_characters(one, tmp_path, capsys) -> None:
    name = "vb\x1b[31m\nWrote nothing"
    with h5py.File(one, "r+") as f:
        f["idealization"].move(MODEL, name)
    composition = _saved(one, STATES_PLOT, model=name)
    _fit_again(one, name)
    for argv in (
        ("plot", composition, "-o", str(tmp_path / "fig.svg")),
        ("open-composition", composition),
    ):
        assert main(list(argv)) == 0
        err = capsys.readouterr().err
        assert "\x1b" not in err
        (said,) = [line for line in err.splitlines() if "another fit" in line]
        assert "Wrote nothing: 2 states" in said


def test_a_recipe_prints_the_warnings_of_both_commands(with_linked_set, tmp_path, capsys) -> None:
    # #2561: another fit (#2578), molecules in other projects (#2623) and the files that stay.
    composition = _saved(with_linked_set, STATES_PLOT)
    _fit_again(with_linked_set)
    out = tmp_path / "out"
    out.mkdir()
    assert main(["plot", composition, "-o", str(out / "fig.pdf")]) == 0
    capsys.readouterr()
    argv = ["plot", composition, str(with_linked_set), "-o", str(out / "fig.svg"), "--set", "WT"]
    assert main([*argv, "--force"]) == 0
    assert main(["open-composition", composition]) == 0
    alone = [line for line in capsys.readouterr().err.splitlines() if "warning: " in line]
    parts = ("another fit", "in other projects", LEFT.format("fig.pdf"), "another fit")
    assert len(alone) == 4 and all(p in line for p, line in zip(parts, alone, strict=True))

    drawn = {
        "composition": composition,
        "output": str(out / "fig.svg"),
        "project": str(with_linked_set),
        "analysis_set": "WT",
        "policy": "plot each version",
        "overwrite": True,
    }
    steps = [("plot", drawn), ("open-composition", {"path": composition})]
    data = [{"command": name, "version": 1, "fields": fields} for name, fields in steps]
    recipe = tmp_path / "recipe.json"
    recipe.write_text(
        json.dumps({"format": "tether-recipe", "version": 1, "steps": data}), encoding="utf-8"
    )
    assert main(["run", str(recipe)]) == 0
    printed = capsys.readouterr()
    assert printed.out == "step 1/2 plot: done\nstep 2/2 open-composition: done\n"
    assert printed.err.splitlines() == alone


def test_a_recipe_stops_at_a_composition_that_cannot_be_drawn(one, tmp_path, capsys) -> None:
    # #2654: in the words of the command alone, and --resume starts again at that step.
    composition = _saved(one)
    away = one.with_name("away.tether")
    one.rename(away)
    assert main(["open-composition", composition]) == 1
    alone = capsys.readouterr().err
    assert f"the project {one} cannot be found" in alone
    step = {"command": "open-composition", "version": 1, "fields": {"path": composition}}
    recipe = tmp_path / "recipe.json"
    recipe.write_text(
        json.dumps({"format": "tether-recipe", "version": 1, "steps": [step, step]}),
        encoding="utf-8",
    )
    for resume in ([], ["--resume"]):
        assert main(["run", str(recipe), *resume]) == 1
        out, err = capsys.readouterr()
        assert out.startswith("step 1/2 open-composition: failed: ") and out.count("step ") == 1
        assert err.startswith(alone + "tether run: a step failed;")

    away.rename(one)
    assert main(["run", str(recipe), "--resume"]) == 0
    assert capsys.readouterr().out.count("open-composition: done") == 2


# --- the files, the exit codes and the printed text ---------------------------------------------


def test_the_formats_are_those_of_the_export() -> None:
    from tether.analysis.plot_export import DEFAULT_PLOT_FORMATS

    assert set(cli_plot.PLOT_FORMATS) == set(DEFAULT_PLOT_FORMATS)


def test_the_ending_or_the_option_gives_the_format(one, tmp_path) -> None:
    composition = _saved(one)
    out = tmp_path / "out"
    out.mkdir()
    for fmt in cli_plot.PLOT_FORMATS:
        result = _plot(composition, out / f"{fmt}-file.{fmt}")
        assert list(result.files.paths) == [fmt]
    result = _plot(composition, out / "fig.v1", formats=("png", "pdf"), data_csv=True)
    assert set(result.files.paths) == {"pdf", "png"}
    assert {p.name for p in result.files.data_paths.values()} == {"fig.v1.csv"}
    assert all(p.is_file() for p in result.files.data_paths.values())
    assert set(_files(out)) == {
        *(f"{fmt}-file.{end}" for fmt in ("pdf", "svg", "png") for end in (fmt, "provenance.json")),
        *(f"fig.v1.{end}" for end in ("pdf", "png", "csv", "provenance.json")),
    }


def test_a_name_that_gives_no_format_or_no_folder_is_refused(one, tmp_path) -> None:
    composition = _saved(one)
    for output, formats, said in (
        ("fig", (), "does not name a format"),
        ("fig.tiff", (), "does not name a format"),
        ("fig.pdf", ("svg",), "is a PDF file, and the formats name another"),
        ("fig", ("tiff",), "the format is one of pdf, svg, png, not tiff"),
        ("none/fig.pdf", (), "does not exist"),
        ("one", ("pdf",), "is a folder"),
    ):
        with pytest.raises(RequestRefused, match=said):
            service.run_plot(
                PlotRequest(composition=composition, output=str(tmp_path / output), formats=formats)
            )


def test_files_that_exist_are_replaced_only_with_force(one, tmp_path, capsys) -> None:
    composition = _saved(one)
    out = tmp_path / "fig.svg"
    argv = ["plot", composition, "-o", str(out)]
    assert main(argv) == 0
    out.write_text("mine", encoding="utf-8")
    capsys.readouterr()
    assert main(argv) == 2
    refused = "fig.svg, fig.provenance.json exists; give another name, or --force"
    assert refused in capsys.readouterr().err
    assert out.read_text(encoding="utf-8") == "mine"
    assert main([*argv, "--force"]) == 0
    assert out.read_bytes().startswith(b"<?xml")

    # A data file is known only after the draw: it is checked before the files are placed.
    other = tmp_path / "other"
    other.mkdir()
    (other / "fig.csv").write_text("mine", encoding="utf-8")
    argv = ["plot", composition, "-o", str(other / "fig.svg"), "--data-csv"]
    assert main(argv) == 2
    assert _files(other) == {"fig.csv": b"mine"}


LEFT = (
    "Not replaced: {}. fig.provenance.json describes only the new figure, not these files. To "
    "keep the files of each figure together, give each figure its own name."
)


def test_the_files_of_an_earlier_figure_stay_and_are_named(one, tmp_path, capsys) -> None:
    out = tmp_path / "out"
    out.mkdir()
    # Figure A with its numbers, whose header names fig.provenance.json.
    assert main(["plot", _saved(one), "-o", str(out / "fig.pdf"), "--data-csv"]) == 0
    assert "Not replaced" not in capsys.readouterr().err
    earlier = _files(out)
    # Not of figure A: a table of the figure "fig.v2", and a file of the user's own.
    (out / "fig.v2.csv").write_text("# provenance: fig.v2.provenance.json\nx\n", encoding="utf-8")
    (out / "fig.v2.provenance.json").write_text("{}", encoding="utf-8")
    (out / "fig.notes.csv").write_text("day,note\n", encoding="utf-8")
    (out / "fig.moved.csv").write_text("# provenance: a/fig.provenance.json\n", encoding="utf-8")

    # Figure B, another plot, under the same name.
    argv = ["plot", _saved(one, STATES_PLOT), "-o", str(out / "fig.svg")]
    assert main(argv) == 2
    assert "give another name, or --force" in capsys.readouterr().err
    assert {name: _files(out)[name] for name in earlier} == earlier
    assert main([*argv, "--force"]) == 0
    assert f"  warning: {LEFT.format('fig.pdf, fig.csv')}\n" in capsys.readouterr().err
    now = _files(out)
    assert (now["fig.pdf"], now["fig.csv"]) == (earlier["fig.pdf"], earlier["fig.csv"])
    assert json.loads(now["fig.provenance.json"])["tether_export"] == f"plot:{STATES_PLOT}"

    # An export that writes all of these files leaves none behind.
    result = _plot(argv[1], out / "fig", formats=("pdf", "svg"), data_csv=True, overwrite=True)
    assert result.left_behind == ()


@needs_qt
@pytest.mark.gui
def test_the_window_names_the_files_of_an_earlier_figure_that_stay(
    section, one, tmp_path, monkeypatch
) -> None:
    from pyqtgraph.Qt import QtWidgets

    from tether.gui.analysis_section import FigureExportDialog

    out = tmp_path / "out"
    out.mkdir()
    assert main(["plot", _saved(one), "-o", str(out / "fig.pdf"), "--data-csv"]) == 0
    table = (out / "fig.csv").read_bytes()

    # Figure B, another plot, under the same name. The window writes every format.
    section.set_project(one)
    assert section.open_composition(_saved(one, STATES_PLOT)) is not None
    asked, answers = [], [getattr(QtWidgets.QMessageBox.StandardButton, a) for a in ("No", "Yes")]
    monkeypatch.setattr(FigureExportDialog, "ask", lambda _dialog: (out / "fig", False))
    monkeypatch.setattr(
        QtWidgets.QMessageBox, "question", lambda *a: asked.append(a[2]) or answers[len(asked) - 1]
    )
    before = _files(out)
    section.export_button.click()
    warning = LEFT.format("fig.csv")
    assert asked == [f"Replace fig.pdf, fig.provenance.json in {out}?\n\n{warning}"]
    assert _files(out) == before
    section.export_button.click()
    assert section.notice_text == (
        "Exported the figure to fig.pdf, fig.svg, fig.png, with fig.provenance.json. " + warning
    )
    now = _files(out)
    assert now["fig.csv"] == table
    assert json.loads(now["fig.provenance.json"])["tether_export"] == f"plot:{STATES_PLOT}"

    # With no file of an earlier figure, nothing is said.
    assert section.export_figure(out / "new") is not None
    assert "Not replaced" not in section.notice_text


def test_a_figure_of_a_set_names_the_files_that_stay(with_set, tmp_path) -> None:
    _plot(_saved(with_set, DWELL), tmp_path / "out" / "fig.pdf", data_csv=True)
    tables = {p.name for p in (tmp_path / "out").glob("*.csv")}
    composition = _saved(with_set, STATES_PLOT)
    result = _plot(composition, tmp_path / "out" / "fig.svg", analysis_set="WT", overwrite=True)
    written = {p.name for p in result.files.data_paths.values()}
    assert tables - written  # a dwell-time plot has a table that the other plot does not have
    assert {p.name for p in result.left_behind} == {"fig.pdf"} | (tables - written)


def test_a_refused_figure_of_a_set_stores_no_snapshot(with_set, tmp_path) -> None:
    composition = _saved(with_set, STATES_PLOT)
    out = tmp_path / "out"
    out.mkdir()
    (out / "fig.csv").write_text("mine", encoding="utf-8")
    with pytest.raises(RequestRefused, match="fig.csv exists; give another name, or --force"):
        _plot(composition, out / "fig.svg", analysis_set="WT")
    assert _files(out) == {"fig.csv": b"mine"}
    assert snap.read_result_snapshots(with_set) == []

    # A version that is not the data now cannot be drawn: freeze the set again first.
    with h5py.File(with_set, "r+") as f:
        table = f["molecules/table"][:]
        table["analysis_window"][0] = (0, 20)
        f["molecules/table"][:] = table
    with pytest.raises(CommandFailed, match="WT"):
        _plot(composition, out / "new.svg", analysis_set="WT")
    assert _files(out) == {"fig.csv": b"mine"}


def test_the_figure_never_replaces_its_sources(one, tmp_path) -> None:
    composition = _saved(one)
    twin = one.parent / "twin.provenance.json"
    os.link(composition, twin)
    with pytest.raises(RequestRefused, match="the figure would replace"):
        _plot(composition, one.parent / "twin.pdf", overwrite=True)
    assert read_composition(composition).plot == E_PLOT


@pytest.mark.parametrize("name", ["fig.csv", "fig.replicates.csv"])
def test_a_data_table_never_replaces_the_composition(one, tmp_path, name) -> None:
    # A composition file has any name, so it can have the name of any data table.
    named = tmp_path / name
    named.write_bytes(Path(_saved(one)).read_bytes())
    with pytest.raises(RequestRefused, match="the figure would replace"):
        _plot(str(named), tmp_path / "fig.svg", data_csv=True, overwrite=True)
    assert read_composition(named).plot == E_PLOT
    _plot(str(named), tmp_path / "fig.svg")  # with no data table, no file has that name
    assert read_composition(named).plot == E_PLOT


def test_a_folder_that_cannot_be_listed_gives_a_message(one, tmp_path, monkeypatch, capsys) -> None:
    composition = _saved(one)

    def refuse(_folder):
        raise PermissionError(13, "Permission denied", "figures")

    monkeypatch.setattr(Path, "iterdir", refuse)
    assert main(["plot", composition, "-o", str(tmp_path / "fig.svg"), "--data-csv"]) == 1
    assert capsys.readouterr().err.startswith("tether plot: [Errno 13] Permission denied")


def test_a_file_that_is_no_composition_is_refused(one, tmp_path, capsys) -> None:
    assert main(["plot", str(one), "-o", str(tmp_path / "fig.pdf")]) == 2
    assert main(["plot", str(tmp_path / "no.json"), "-o", str(tmp_path / "fig.pdf")]) == 2
    assert "tether plot: cannot read" in capsys.readouterr().err


def test_the_command_prints_what_it_drew_and_escapes_control_characters(
    one, tmp_path, capsys
) -> None:
    label = "wild\x1b[31mtype\nWrote nothing"
    composition = _saved(one, DWELL, (series_text(PlotSeries(label, None)),))
    out = tmp_path / "fig.pdf"
    assert main(["plot", composition, "-o", str(out)]) == 0
    printed = capsys.readouterr()
    lines = printed.out.splitlines()
    assert lines[:2] == [f"Wrote {out}", f"Wrote {tmp_path / 'fig.provenance.json'}"]
    assert lines[2] == f"  {DWELL} of {read_composition(composition).project_path}"
    assert "\x1b" not in printed.out + printed.err
    assert len(lines) == 4 and "5 molecule(s) read" in lines[3] and "in frames" in lines[3]
    assert "  warning: " in printed.err and "needs a verified frame interval" in printed.err


def test_a_composition_of_every_version_is_read_through_the_one_reader(one, tmp_path) -> None:
    # The command reads the file with read_composition, so it fixes no format version.
    path = Path(_saved(one))
    record = PlotComposition(
        E_PLOT, str(one), (PlotSeries(ALL_MOLECULES, None),), settings=(("footer", "Mine."),)
    )
    path.write_text(record.to_text(), encoding="utf-8")
    result = _plot(str(path), tmp_path / "out" / "fig.svg")
    assert result.composition == record
    parameters = json.loads((tmp_path / "out" / "fig.provenance.json").read_bytes())["parameters"]
    assert parameters["footer"]["shown"] == "Mine."


def test_a_set_with_a_model_for_each_series_stores_each_fit_in_the_snapshot(
    with_set, tmp_path
) -> None:
    with h5py.File(with_set, "r+") as f:
        f.copy(f["idealization"][MODEL], f["idealization"], name="other")
    presets = {s.name: s for s in selection_presets(with_set)["condition"]}
    series = tuple(
        series_text(PlotSeries(name, presets[name], model=LayerModel(model, (("state", state),))))
        for name, model, state in (("a", MODEL, 0), ("b", "other", 1))
    )
    composition = _saved(with_set, DWELL, series, model=None)
    out = tmp_path / "out" / "fig.svg"
    result = _plot(composition, out, analysis_set="WT", by="A. Curator")
    assert [fit.model_name for fit in result.outcome.fits] == [MODEL, "other"]
    (saved,) = snap.read_result_snapshots(with_set)
    assert [fit.model_name for fit in saved.fits] == [MODEL, "other"]
    assert [entry["model"] for entry in saved.recipe["series"]] == [
        {"name": MODEL, "states": {"state": 0}},
        {"name": "other", "states": {"state": 1}},
    ]
    assert saved.stale is None


def test_a_series_can_lack_fits_and_have_molecules_in_other_projects(
    with_linked_set, tmp_path, capsys
) -> None:
    with h5py.File(with_linked_set, "r+") as f:  # "fewer" has no fit of the last molecule
        fewer = f.create_group("idealization/fewer")
        fewer.attrs.update(f["idealization"][MODEL].attrs)
        for name, stored in f["idealization"][MODEL].items():
            rows = stored[:5] if stored.shape[:1] == (6,) else stored[()]
            fewer.create_dataset(name, data=rows, dtype=stored.dtype).attrs.update(stored.attrs)
    preset = next(s for s in selection_presets(with_linked_set)["condition"] if s.name == "a")
    series = tuple(
        series_text(PlotSeries(label, chosen, model=LayerModel(model, (("state", 0),))))
        for label, chosen, model in (("a", preset, "fewer"), (ALL_MOLECULES, None, MODEL))
    )
    composition = _saved(with_linked_set, DWELL, series, model=None)
    argv = ["plot", composition, "-o", str(tmp_path / "fig.svg"), "--set", "WT"]
    assert main(argv) == 0
    err = capsys.readouterr().err
    # The set has six molecules "a": two are in the other project, and one of the four has no fit.
    lacks = "Layer 'a': 1 of its 4 molecule(s) have no fit in its model 'fewer'."
    away = "The series 'a' leaves out 2 molecules of the analysis set, because they are in other"
    assert err.count(lacks) == 1 and err.count(away) == 1
    assert f"Layer '{ALL_MOLECULES}'" not in err
    (saved,) = snap.read_result_snapshots(with_linked_set)
    assert "1 of 4 molecules have no fit in it" in saved.footer
    assert "in other projects are not drawn (a: 2 molecules, " in saved.footer
    record = json.loads((tmp_path / "fig.provenance.json").read_bytes())["parameters"]
    assert [s["molecules_in_other_projects"] for s in record["series"]] == [2, 3]
    assert [s["model"]["molecules_without_fit"] for s in record["series"]] == [1, 0]
