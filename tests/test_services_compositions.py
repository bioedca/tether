# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""A plot composition saves to a file and opens again to the same layer list (#1438).

``tether.services.compositions`` is Qt-free, so these run with no ``QApplication``. They
check the acceptance criteria of #1438 on the record and its two service commands:

* two series save and open again to the same plot, the same series in the same order with
  the same names and molecule keys, and the same parameters;
* the file holds the plot, the project, the series, the parameters and the format version,
  and no trace data;
* a series whose project or molecules are missing is named, with what is missing, and is
  not among the series that can be drawn;
* a file of another format version is refused;
* both commands have command-line routes (``tether save-composition``, ``tether
  open-composition``).
"""

from __future__ import annotations

import dataclasses
import json

import numpy as np
import pytest

from tether.services import (
    OpenCompositionRequest,
    RequestRefused,
    SaveCompositionRequest,
    run,
)
from tether.services.compositions import (
    COMPOSITION_VERSION,
    PlotComposition,
    fit_text,
    series_text,
)
from tether.services.plots import ALL_MOLECULES, PlotSeries

pytest.importorskip("h5py")

MODEL = "vbconhmm"
PLOT = "population_transition_prob_histogram"


@pytest.fixture
def modelled(tmp_path):
    """A six-molecule store with a two-state model, and its molecule keys."""
    from _analysis_store import build_store_with_model

    n, t = 6, 60
    states = np.array([[(j // (5 + i)) % 2 for j in range(t)] for i in range(n)])
    project, keys = build_store_with_model(tmp_path, states, np.array([0.2, 0.8]), model_name=MODEL)
    return project.path, list(keys)


def _two(path, keys) -> tuple[PlotSeries, PlotSeries]:
    from tether.analysis.saved_selection import SavedSelection

    return (
        PlotSeries("late", SavedSelection("late", path, keys[3:])),
        PlotSeries("early", SavedSelection("early", path, keys[:3])),
    )


def _save(path, project, series, **fields):
    request = SaveCompositionRequest(
        path=str(path),
        project=str(project),
        plot=fields.pop("plot", PLOT),
        series=tuple(s if isinstance(s, str) else series_text(s) for s in series),
        **fields,
    )
    return run(request)


def test_two_series_save_and_open_again_to_the_same_layer_list(modelled, tmp_path) -> None:
    project, keys = modelled
    late, early = _two(project, keys)
    out = tmp_path / "two.json"
    saved = _save(
        out,
        project,
        [late, early],
        model=MODEL,
        states=("init_state=1", "final_state=0"),
    )
    opened = run(OpenCompositionRequest(path=str(out)))
    assert opened.composition == saved.composition
    composition = opened.composition
    assert composition.plot == PLOT
    assert [s.label for s in composition.series] == ["late", "early"]
    assert [s.selection.molecule_keys for s in composition.series] == [
        tuple(keys[3:]),
        tuple(keys[:3]),
    ]
    assert composition.model_name == MODEL
    assert dict(composition.states) == {"init_state": 1, "final_state": 0}
    assert opened.missing == ()
    assert opened.found == composition.series


def test_the_record_round_trips_without_a_file() -> None:
    from tether.analysis.saved_selection import SavedSelection

    record = PlotComposition(
        plot="population_dwell_times",
        project_path="p.tether",
        series=(
            PlotSeries(ALL_MOLECULES, None),
            PlotSeries("a", SavedSelection("a", "p.tether", ("m2", "m1"))),
        ),
        model_name=MODEL,
        states=(("state", 1),),
    )
    assert PlotComposition.from_text(record.to_text()) == record


def test_the_file_holds_no_trace_data(modelled, tmp_path) -> None:
    project, keys = modelled
    out = tmp_path / "c.json"
    _save(out, project, [*_two(project, keys), "all"], model=MODEL)
    data = json.loads(out.read_text(encoding="utf-8"))
    assert set(data) == {"format", "version", "plot", "project_path", "series", "parameters"}
    assert set(data["parameters"]) == {
        "model_name",
        "states",
        "efficiency",
        "settings",
        "include_rejected",
        "fit",
    }
    for entry in data["series"]:
        assert set(entry) == {"label", "selection", "include_stale", "color"}
    assert data["series"][2]["label"] == ALL_MOLECULES and data["series"][2]["selection"] is None
    # Names of molecules, never a number of a trace: every leaf is short text or a flag.
    assert out.stat().st_size < 4096


def test_a_preset_series_is_frozen_against_the_project(modelled, tmp_path) -> None:
    from tether.analysis.saved_selection import preset_selections

    project, _keys = modelled
    movie = preset_selections(project, "movie")[0]
    value = movie.filter.group[1]
    saved = _save(
        tmp_path / "p.json", project, [f"movie={value}", "all"], plot="population_raw_fret_cloud"
    )
    first, everything = saved.composition.series
    assert first.label == movie.name
    assert first.selection.molecule_keys == movie.molecule_keys
    assert everything == PlotSeries(ALL_MOLECULES, None)
    with pytest.raises(RequestRefused, match="has no movie 'nope'"):
        _save(tmp_path / "q.json", project, ["movie=nope"])
    with pytest.raises(RequestRefused, match="is not a preset"):
        _save(tmp_path / "q.json", project, ["tags=x"])
    assert not (tmp_path / "q.json").exists()


def test_a_condition_preset_is_named_by_its_id_and_labelled_by_its_construct(
    modelled, tmp_path
) -> None:
    # #2640: a script gives the id, and the series gets the label that a person reads.
    from tether.project.conditions import condition_labels

    project, keys = modelled
    [(value, label)] = condition_labels(project).items()
    assert label != value
    out = tmp_path / "c.json"
    saved = _save(out, project, [f"condition={value}"], plot="population_raw_fret_cloud")
    [series] = saved.composition.series
    assert (series.label, series.selection.name) == (label, label)
    assert series.selection.filter.group == ("condition", value)
    assert series.selection.molecule_keys == tuple(keys)

    # A file from before the change has the id as both names, and it opens with them.
    record = json.loads(out.read_text(encoding="utf-8"))
    record["series"][0]["label"] = record["series"][0]["selection"]["name"] = value
    out.write_text(json.dumps(record), encoding="utf-8")
    opened = run(OpenCompositionRequest(path=str(out)))
    [series] = opened.found
    assert (series.label, series.selection.name) == (value, value)
    assert series.selection.molecule_keys == tuple(keys)
    assert opened.composition.to_dict() == record


def test_missing_molecules_are_named_and_not_drawn(modelled, tmp_path) -> None:
    from tether.analysis.saved_selection import SavedSelection

    project, keys = modelled
    ghost = PlotSeries("ghost", SavedSelection("ghost", project, [keys[0], "no-such-key"]))
    late, _early = _two(project, keys)
    out = tmp_path / "c.json"
    _save(out, project, [late, ghost])
    opened = run(OpenCompositionRequest(path=str(out)))
    assert [label for label, _ in opened.missing] == ["ghost"]
    assert "1 of its 2 molecules are not in" in opened.missing[0][1]
    assert "no-such-key" in opened.missing[0][1]
    assert [s.label for s in opened.found] == ["late"]


def test_a_missing_project_is_named_for_every_series(modelled, tmp_path) -> None:
    project, keys = modelled
    out = tmp_path / "c.json"
    _save(out, project, [*_two(project, keys)])
    data = json.loads(out.read_text(encoding="utf-8"))
    gone = str(tmp_path / "moved.tether")
    data["project_path"] = gone
    out.write_text(json.dumps(data), encoding="utf-8")
    opened = run(OpenCompositionRequest(path=str(out)))
    assert [label for label, _ in opened.missing] == ["late", "early"]
    assert all("moved.tether cannot be found" in reason for _, reason in opened.missing)
    assert opened.found == ()


@pytest.mark.parametrize("version", [0, COMPOSITION_VERSION + 1, "1", "2", "3", "4", None, True])
def test_an_unknown_format_version_is_refused(modelled, tmp_path, version) -> None:
    project, keys = modelled
    out = tmp_path / "c.json"
    _save(out, project, [*_two(project, keys)])
    data = json.loads(out.read_text(encoding="utf-8"))
    data["version"] = version
    out.write_text(json.dumps(data), encoding="utf-8")
    with pytest.raises(RequestRefused, match="composition version .* is not supported"):
        run(OpenCompositionRequest(path=str(out)))


@pytest.mark.parametrize(
    ("text", "message"),
    [
        ("{", "not valid JSON"),
        ('{"format": "other"}', "not a Tether plot composition"),
        (None, "has no key \\['traces'\\]"),
    ],
)
def test_a_file_that_is_not_a_composition_is_refused(modelled, tmp_path, text, message) -> None:
    out = tmp_path / "c.json"
    if text is None:
        project, keys = modelled
        _save(out, project, [*_two(project, keys)])
        data = json.loads(out.read_text(encoding="utf-8"))
        data["traces"] = [[0.1, 0.2]]
        text = json.dumps(data)
    out.write_text(text, encoding="utf-8")
    with pytest.raises(RequestRefused, match=message):
        run(OpenCompositionRequest(path=str(out)))


def test_save_refuses_before_any_write(modelled, tmp_path) -> None:
    project, keys = modelled
    out = tmp_path / "c.json"
    with pytest.raises(RequestRefused, match="no plot 'nope'"):
        _save(out, project, [*_two(project, keys)], plot="nope")
    with pytest.raises(RequestRefused, match="takes no state option"):
        _save(out, project, [*_two(project, keys)], states=("state=1",))
    with pytest.raises(RequestRefused, match="names each series once"):
        _save(out, project, ["all", "all"])
    with pytest.raises(RequestRefused, match="cannot be found"):
        _save(out, tmp_path / "none.tether", ["all"])
    assert not out.exists()
    _save(out, project, ["all"])
    with pytest.raises(RequestRefused, match="exists; give --force"):
        _save(out, project, ["all"])
    _save(out, project, ["all"], overwrite=True)


def test_the_command_line_saves_and_opens_a_composition(modelled, tmp_path, capsys) -> None:
    from tether.cli import main

    project, _keys = modelled
    out = tmp_path / "cli.json"
    argv = ["save-composition", str(out), "--project", str(project), "--plot", PLOT]
    argv += ["--series", "all", "--model", MODEL, "--state", "final_state=0"]
    assert main(argv) == 0
    assert main(["open-composition", str(out)]) == 0
    printed = capsys.readouterr().out
    assert f"{PLOT} of" in printed and f"model: {MODEL}" in printed
    assert "final_state: 0" in printed and f"series {ALL_MOLECULES}: all molecules" in printed
    assert main(argv) == 2
    data = json.loads(out.read_text(encoding="utf-8"))
    data["series"].append(
        {
            "label": "ghost",
            "selection": {
                "version": 1,
                "name": "ghost",
                "project_path": str(project),
                "molecule_keys": ["no-such-key"],
                "filter": {},
            },
            "include_stale": False,
            "color": None,
        }
    )
    out.write_text(json.dumps(data), encoding="utf-8")
    assert main(["open-composition", str(out)]) == 1
    assert "ghost: 1 of its 1 molecules are not in" in capsys.readouterr().err
    data["version"] = 99
    out.write_text(json.dumps(data), encoding="utf-8")
    assert main(["open-composition", str(out)]) == 2


def _saved_data(modelled, tmp_path) -> dict:
    """Return a saved composition of two series in the version-2 form, stale fits left out.

    A save writes it as version 1 (#1649); the version-2 form of the same record is what a
    Tether that wrote version 2 for every save left behind, and it still opens.
    """
    project, keys = modelled
    out = tmp_path / "base.json"
    _save(out, project, [*_two(project, keys)])
    data = json.loads(out.read_text(encoding="utf-8"))
    assert data["version"] == 1
    data["version"] = 2
    for entry in data["series"]:
        entry["include_stale"] = False
    return data


def _set(data: dict, path: tuple, value) -> dict:
    node = data
    for key in path[:-1]:
        node = node[key]
    node[path[-1]] = value
    return data


@pytest.mark.parametrize(
    ("path", "value", "message"),
    [
        (("parameters",), [], "'parameters' must be an object"),
        (("series",), {}, "'series' a list"),
        (("parameters", "states"), {"init_state": "1"}, "map each option to an integer"),
        (("parameters", "model_name"), 3, "'model_name' must be a string or null"),
        (("series", 0), ["late"], "with 'label', 'selection' and 'include_stale' only"),
        (("series", 0, "include_stale"), 1, "'include_stale' must be true or false"),
        (("series", 0, "selection"), "keys", "'selection' must be an object or null"),
        (("plot",), "population_nope", "bad.json: no plot 'population_nope' in the plot"),
    ],
)
def test_a_malformed_composition_is_refused(modelled, tmp_path, path, value, message) -> None:
    data = _set(_saved_data(modelled, tmp_path), path, value)
    out = tmp_path / "bad.json"
    out.write_text(json.dumps(data), encoding="utf-8")
    with pytest.raises(RequestRefused, match=message):
        run(OpenCompositionRequest(path=str(out)))


def test_a_composition_missing_a_key_is_refused(modelled, tmp_path) -> None:
    data = _saved_data(modelled, tmp_path)
    del data["plot"]
    out = tmp_path / "bad.json"
    out.write_text(json.dumps(data), encoding="utf-8")
    with pytest.raises(RequestRefused, match="the composition is missing 'plot'"):
        run(OpenCompositionRequest(path=str(out)))
    with pytest.raises(RequestRefused, match="cannot read"):
        run(OpenCompositionRequest(path=str(tmp_path / "none.json")))


def test_many_missing_keys_are_counted_and_another_project_is_named(modelled, tmp_path) -> None:
    from tether.analysis.saved_selection import SavedSelection

    project, keys = modelled
    many = PlotSeries("many", SavedSelection("many", project, [f"k{i}" for i in range(7)]))
    elsewhere = tmp_path / "elsewhere.tether"
    other = PlotSeries("other", SavedSelection("other", elsewhere, keys[:1]))
    out = tmp_path / "c.json"
    _save(out, project, [many, other])
    opened = run(OpenCompositionRequest(path=str(out)))
    reasons = dict(opened.missing)
    assert "7 of its 7 molecules are not in" in reasons["many"]
    assert reasons["many"].endswith("and 2 more")
    assert "its molecules are of the project" in reasons["other"]
    assert "many: " in opened.message() and "other: " in opened.message()


def test_an_unreadable_project_is_named(modelled, tmp_path) -> None:
    project, keys = modelled
    out = tmp_path / "c.json"
    _save(out, project, ["all"])
    data = json.loads(out.read_text(encoding="utf-8"))
    broken = tmp_path / "broken.tether"
    broken.write_text("not a project", encoding="utf-8")
    data["project_path"] = str(broken)
    out.write_text(json.dumps(data), encoding="utf-8")
    opened = run(OpenCompositionRequest(path=str(out)))
    assert opened.missing[0][0] == ALL_MOLECULES
    assert "cannot be read" in opened.missing[0][1]


def test_save_refuses_a_bad_state_and_fails_an_unwritable_path(modelled, tmp_path) -> None:
    from tether.services import CommandFailed

    project, _keys = modelled
    with pytest.raises(RequestRefused, match="is not NAME=INTEGER"):
        _save(tmp_path / "c.json", project, ["all"], states=("state=one",))
    with pytest.raises(CommandFailed, match="cannot write"):
        _save(tmp_path / "no-such-folder" / "c.json", project, ["all"])


def test_a_selection_without_a_saved_form_cannot_be_saved() -> None:
    with pytest.raises(TypeError, match="its selection cannot be saved"):
        series_text(PlotSeries("odd", object()))


# --- review findings on PR #1465 ---------------------------------------------------


def test_a_save_never_replaces_the_project_or_any_other_file(modelled, tmp_path) -> None:
    project, _keys = modelled
    before = project.read_bytes()
    with pytest.raises(RequestRefused, match="is the project the composition reads"):
        _save(project, project, ["all"], overwrite=True)
    assert project.read_bytes() == before
    other = tmp_path / "notes.json"
    other.write_text('{"kept": true}', encoding="utf-8")
    with pytest.raises(RequestRefused, match="is not a plot composition"):
        _save(other, project, ["all"], overwrite=True)
    assert other.read_text(encoding="utf-8") == '{"kept": true}'
    binary = tmp_path / "other.tether"
    binary.write_bytes(before)
    with pytest.raises(RequestRefused, match="is not a plot composition"):
        _save(binary, project, ["all"], overwrite=True)
    assert binary.read_bytes() == before


def test_a_binary_file_is_refused_not_raised(modelled, tmp_path, capsys) -> None:
    from tether.cli import main

    project, _keys = modelled
    with pytest.raises(RequestRefused, match="cannot read"):
        run(OpenCompositionRequest(path=str(project)))
    assert main(["open-composition", str(project)]) == 2
    assert "tether open-composition: cannot read" in capsys.readouterr().err


def test_an_unconditioned_molecule_is_not_missing(modelled, tmp_path) -> None:
    import h5py

    from tether.analysis.saved_selection import SavedSelection
    from tether.io.schema import TABLE

    project, keys = modelled
    with h5py.File(project, "r+") as f:
        table = f["molecules"][TABLE]
        rows = table[:]
        rows["condition_id"][0] = b""
        table[...] = rows
    series = PlotSeries("first", SavedSelection("first", project, keys[:1]))
    out = tmp_path / "c.json"
    _save(out, project, [series])
    opened = run(OpenCompositionRequest(path=str(out)))
    assert opened.missing == ()
    assert [s.label for s in opened.found] == ["first"]


def test_a_negative_state_and_a_malformed_filter_are_refused(modelled, tmp_path) -> None:
    project, _keys = modelled
    with pytest.raises(RequestRefused, match="a state is 0 or more"):
        _save(
            tmp_path / "c.json",
            project,
            ["all"],
            states=("state=-1",),
            plot="population_dwell_times",
        )
    data = _saved_data(modelled, tmp_path)
    data["series"][0]["selection"]["filter"] = [1]
    out = tmp_path / "bad.json"
    out.write_text(json.dumps(data), encoding="utf-8")
    with pytest.raises(RequestRefused, match="its selection cannot be read"):
        run(OpenCompositionRequest(path=str(out)))


# --- review findings of the CodeRabbit review on PR #1465 --------------------------


def test_an_unknown_parameter_and_a_repeated_state_are_refused(modelled, tmp_path) -> None:
    data = _saved_data(modelled, tmp_path)
    data["parameters"]["include_stale"] = True
    out = tmp_path / "bad.json"
    out.write_text(json.dumps(data), encoding="utf-8")
    with pytest.raises(RequestRefused, match=r"has no parameter \['include_stale'\]"):
        run(OpenCompositionRequest(path=str(out)))
    project, _keys = modelled
    with pytest.raises(RequestRefused, match="each state option is given once"):
        _save(
            tmp_path / "c.json",
            project,
            ["all"],
            plot="population_dwell_times",
            states=("state=1", "state=0"),
        )


def test_a_save_never_writes_through_a_link_at_a_temporary_name(modelled, tmp_path) -> None:
    import os

    project, _keys = modelled
    before = project.read_bytes()
    out = tmp_path / "c.json"
    trap = tmp_path / ".c.json.tmp"
    try:
        trap.symlink_to(project)
    except OSError:  # no symlink privilege (Windows without developer mode)
        pytest.skip("symlinks are not available here")
    _save(out, project, ["all"])
    assert project.read_bytes() == before
    assert trap.is_symlink()
    assert json.loads(out.read_text(encoding="utf-8"))["format"] == "tether-plot-composition"
    leftovers = [p for p in os.listdir(tmp_path) if p.endswith(".tmp") and p != trap.name]
    assert leftovers == []


def test_a_failed_write_leaves_no_temporary_file(modelled, tmp_path, monkeypatch) -> None:
    import os

    from tether.services import CommandFailed

    project, _keys = modelled

    def refuse(*_args, **_kwargs):
        raise OSError("disk full")

    # A forced save replaces an existing composition; an absent name is published
    # exclusively instead (CodeRabbit on PR #1552), so the replace needs an entry to replace.
    _save(tmp_path / "c.json", project, ["all"])
    before = (tmp_path / "c.json").read_bytes()
    monkeypatch.setattr(os, "replace", refuse)
    with pytest.raises(CommandFailed, match="disk full"):
        _save(tmp_path / "c.json", project, ["all"], overwrite=True)
    assert [p for p in os.listdir(tmp_path) if p.endswith(".tmp")] == []
    assert (tmp_path / "c.json").read_bytes() == before
    (tmp_path / "c.json").unlink()
    # Without overwrite and without hard links, a POSIX save reserves the new name and
    # replaces the reservation; when that fails, no temporary file stays, and the empty
    # reservation is left rather than removed by name (#1523).
    from tether.services import compositions

    monkeypatch.setattr(os, "link", refuse)
    monkeypatch.setattr(compositions, "_RENAME_REFUSES_EXISTING", False)
    with pytest.raises(CommandFailed, match="disk full"):
        _save(tmp_path / "c.json", project, ["all"])
    assert [p for p in os.listdir(tmp_path) if p.endswith(".tmp")] == []
    assert (tmp_path / "c.json").read_bytes() == b""
    monkeypatch.undo()
    # A write that fails before the publish leaves no temporary file either.
    monkeypatch.setattr(os, "fstat", refuse)
    with pytest.raises(CommandFailed, match="disk full"):
        _save(tmp_path / "d.json", project, ["all"])
    assert [p for p in os.listdir(tmp_path) if p.endswith(".tmp")] == []


def test_a_saved_composition_is_readable_like_any_new_file(modelled, tmp_path) -> None:
    import stat

    project, _keys = modelled
    out = tmp_path / "c.json"
    _save(out, project, ["all"])
    mode = stat.S_IMODE(out.stat().st_mode)
    # Readable and writable by its owner on every platform; the POSIX mode bits are the
    # umask test's (#1543), and Windows keeps only a read-only bit.
    assert mode & stat.S_IREAD and mode & stat.S_IWRITE


@pytest.mark.parametrize("umask", [0o077, 0o022, 0o002])
@pytest.mark.parametrize("route", ["link", "rename", "reservation", "overwrite"])
def test_a_saved_composition_has_the_mode_the_umask_gives_on_every_route(
    modelled, tmp_path, monkeypatch, route, umask
) -> None:
    """#1543 concern 2: 0666 masked by the process umask, never a fixed 0644."""
    import os
    import stat

    from tether.services import compositions

    project, _keys = modelled
    out = tmp_path / "c.json"
    if route == "overwrite":
        _save(out, project, ["all"])
        os.chmod(out, 0o644)  # the mode of the file it replaces does not carry over
    elif route != "link":
        _no_hard_links(monkeypatch)
        monkeypatch.setattr(compositions, "_RENAME_REFUSES_EXISTING", route == "rename")
    ordinary = tmp_path / "ordinary.txt"
    old = os.umask(umask)
    try:
        _save(out, project, ["all"], overwrite=route == "overwrite")
        ordinary.write_text("", encoding="utf-8")  # an ordinary new file, for comparison
    finally:
        os.umask(old)
    mode = stat.S_IMODE(os.lstat(out).st_mode)
    assert mode == stat.S_IMODE(os.lstat(ordinary).st_mode)
    if os.name != "nt":  # Windows keeps only a read-only bit, which the comparison covers
        assert mode == 0o666 & ~umask


# --- #1470: publish exclusively, and only the file the save wrote ------------------


def _record_temporary(monkeypatch) -> list:
    """Make the save record each temporary name it makes, and return that list."""
    import os

    from tether.services import compositions

    names: list = []
    real = compositions._temporary

    def temporary(*args, **kwargs):
        fd, tmp = real(*args, **kwargs)
        names.append(os.fspath(tmp))
        return fd, tmp

    monkeypatch.setattr(compositions, "_temporary", temporary)
    return names


def test_a_destination_created_after_the_check_is_never_replaced(
    modelled, tmp_path, monkeypatch
) -> None:
    """Gap 1: another process creates the destination between the check and the publish."""
    import os

    project, _keys = modelled
    out = tmp_path / "c.json"
    names = _record_temporary(monkeypatch)
    real_fdopen = os.fdopen

    def fdopen(fd, *args, **kwargs):  # runs after the existence check, before the publish
        out.write_text('{"theirs": true}', encoding="utf-8")
        return real_fdopen(fd, *args, **kwargs)

    monkeypatch.setattr(os, "fdopen", fdopen)
    with pytest.raises(RequestRefused, match="exists; give --force to replace it"):
        _save(out, project, ["all"])
    assert out.read_text(encoding="utf-8") == '{"theirs": true}'
    assert names and not any(os.path.lexists(n) for n in names)


@pytest.mark.parametrize("overwrite", [False, True])
def test_a_temporary_entry_replaced_before_the_publish_is_never_published(
    modelled, tmp_path, monkeypatch, overwrite
) -> None:
    """Gap 2: the temporary entry is swapped for another file after the write."""
    import os

    from tether.services import CommandFailed

    project, _keys = modelled
    out = tmp_path / "c.json"
    if overwrite:
        _save(out, project, ["all"])
    before = out.read_bytes() if overwrite else None
    names = _record_temporary(monkeypatch)
    real_fdopen = os.fdopen

    class Swapped:
        """The written file; on close, its name is given to another file."""

        def __init__(self, f) -> None:
            self.f = f

        def __enter__(self):
            return self.f.__enter__()

        def __exit__(self, *exc):
            result = self.f.__exit__(*exc)
            other = tmp_path / "other"
            other.write_text('{"swapped": true}', encoding="utf-8")
            os.replace(other, names[-1])
            return result

    monkeypatch.setattr(os, "fdopen", lambda fd, *a, **k: Swapped(real_fdopen(fd, *a, **k)))
    with pytest.raises(CommandFailed, match="was replaced before the save published it"):
        _save(out, project, ["all"], overwrite=overwrite)
    if overwrite:
        assert out.read_bytes() == before
    else:
        assert not os.path.lexists(out)
    # The swapped entry is not the save's, so the save leaves it where it found it.
    assert (tmp_path / os.path.basename(names[-1])).read_text(encoding="utf-8") == (
        '{"swapped": true}'
    )


def test_without_hard_links_a_save_still_publishes_exclusively(
    modelled, tmp_path, monkeypatch
) -> None:
    """On POSIX without hard links, the new name is reserved exclusively, then replaced."""
    import os

    project, _keys = modelled

    from tether.services import compositions

    def no_links(*_args, **_kwargs):
        raise PermissionError("hard links are not supported")

    monkeypatch.setattr(os, "link", no_links)
    monkeypatch.setattr(compositions, "_RENAME_REFUSES_EXISTING", False)
    out = tmp_path / "c.json"
    _save(out, project, ["all"])
    assert json.loads(out.read_text(encoding="utf-8"))["format"] == "tether-plot-composition"
    later = tmp_path / "d.json"
    names = _record_temporary(monkeypatch)
    real_fdopen = os.fdopen

    def fdopen(fd, *args, **kwargs):
        later.write_text('{"theirs": true}', encoding="utf-8")
        return real_fdopen(fd, *args, **kwargs)

    monkeypatch.setattr(os, "fdopen", fdopen)
    with pytest.raises(RequestRefused, match="exists; give --force to replace it"):
        _save(later, project, ["all"])
    assert later.read_text(encoding="utf-8") == '{"theirs": true}'
    assert not any(os.path.lexists(n) for n in names)


def test_a_temporary_entry_removed_before_the_publish_publishes_nothing(
    modelled, tmp_path, monkeypatch
) -> None:
    """Gap 2, its other form: the temporary name is gone by the time of the publish."""
    import os

    from tether.services import CommandFailed

    project, _keys = modelled
    out = tmp_path / "c.json"
    names = _record_temporary(monkeypatch)
    real_fdopen = os.fdopen

    class Removed:
        def __init__(self, f) -> None:
            self.f = f

        def __enter__(self):
            return self.f.__enter__()

        def __exit__(self, *exc):
            result = self.f.__exit__(*exc)
            os.unlink(names[-1])
            return result

    monkeypatch.setattr(os, "fdopen", lambda fd, *a, **k: Removed(real_fdopen(fd, *a, **k)))
    with pytest.raises(CommandFailed, match="was replaced before the save published it"):
        _save(out, project, ["all"])
    assert not os.path.lexists(out)


# --- review findings of the CodeRabbit review on PR #1508 --------------------------


def test_without_hard_links_a_file_another_writer_puts_there_is_never_replaced(
    modelled, tmp_path, monkeypatch
) -> None:
    """The reserving route never replaces a file that another writer puts at the name."""
    import os

    from tether.services import CommandFailed, compositions

    project, _keys = modelled
    out = tmp_path / "c.json"

    def no_links(*_args, **_kwargs):
        raise PermissionError("hard links are not supported")

    monkeypatch.setattr(os, "link", no_links)
    monkeypatch.setattr(compositions, "_RENAME_REFUSES_EXISTING", False)
    real_lstat = os.lstat
    swapped = []

    def overwritten_before_the_check(name, *args, **kwargs):
        # An overwriting save lands after the in-place write and before its check. The
        # write's descriptor is closed by then, so Windows lets the replace happen too.
        if os.fspath(name) == os.fspath(out) and not swapped:
            swapped.append(name)
            other = tmp_path / "theirs"
            other.write_text('{"theirs": true}', encoding="utf-8")
            os.replace(other, out)
        return real_lstat(name, *args, **kwargs)

    monkeypatch.setattr(os, "lstat", overwritten_before_the_check)
    with pytest.raises(CommandFailed, match="was replaced while the save reserved it"):
        _save(out, project, ["all"])
    assert out.read_text(encoding="utf-8") == '{"theirs": true}'
    assert [p for p in os.listdir(tmp_path) if p.endswith(".tmp")] == []


def test_where_rename_never_replaces_a_save_publishes_by_rename(
    modelled, tmp_path, monkeypatch
) -> None:
    """Without hard links on Windows, a rename publishes, and it never replaces a file."""
    import os

    from tether.services import compositions

    project, _keys = modelled

    def no_links(*_args, **_kwargs):
        raise PermissionError("hard links are not supported")

    real_rename = os.rename

    def windows_rename(src, dst, *args, **kwargs):  # what os.rename does on Windows
        if os.path.lexists(dst):
            raise FileExistsError(dst)
        real_rename(src, dst, *args, **kwargs)

    monkeypatch.setattr(os, "link", no_links)
    monkeypatch.setattr(os, "rename", windows_rename)
    monkeypatch.setattr(compositions, "_RENAME_REFUSES_EXISTING", True)
    out = tmp_path / "c.json"
    _save(out, project, ["all"])
    assert json.loads(out.read_text(encoding="utf-8"))["format"] == "tether-plot-composition"
    later = tmp_path / "d.json"
    real_fdopen = os.fdopen

    def fdopen(fd, *args, **kwargs):
        later.write_text('{"theirs": true}', encoding="utf-8")
        return real_fdopen(fd, *args, **kwargs)

    monkeypatch.setattr(os, "fdopen", fdopen)
    with pytest.raises(RequestRefused, match="exists; give --force to replace it"):
        _save(later, project, ["all"])
    assert later.read_text(encoding="utf-8") == '{"theirs": true}'
    assert [p for p in os.listdir(tmp_path) if p.endswith(".tmp")] == []


# --- #1523: composition save leftovers -------------------------------------------


class _Killed(BaseException):
    """Stands in for a kill: nothing the save does after it runs in a killed process."""


def _no_hard_links(monkeypatch) -> None:
    """Take the POSIX route of a file system without hard links."""
    import os

    from tether.services import compositions

    def no_links(*_args, **_kwargs):
        raise PermissionError("hard links are not supported")

    monkeypatch.setattr(os, "link", no_links)
    monkeypatch.setattr(compositions, "_RENAME_REFUSES_EXISTING", False)


def test_without_hard_links_a_killed_save_leaves_no_half_file(
    modelled, tmp_path, monkeypatch
) -> None:
    """Leftover 1: the text is never written through the destination's name."""
    import os

    project, _keys = modelled
    out = tmp_path / "c.json"
    _no_hard_links(monkeypatch)
    seen = []

    def killed_at_the_publish(src, dst, *args, **kwargs):
        seen.append(out.read_bytes())  # the destination as the kill would leave it
        raise _Killed

    monkeypatch.setattr(os, "replace", killed_at_the_publish)
    with pytest.raises(_Killed):
        _save(out, project, ["all"])
    assert seen == [b""]  # an empty reservation, never part of the composition
    monkeypatch.undo()
    # Without --force the leftover is refused like any existing file ...
    with pytest.raises(RequestRefused, match="exists; give --force to replace it"):
        _save(out, project, ["all"])
    # ... and with --force it is replaced, since an empty file holds nothing to lose.
    _save(out, project, ["all"], overwrite=True)
    assert json.loads(out.read_text(encoding="utf-8"))["format"] == "tether-plot-composition"


def test_force_still_refuses_a_file_that_is_not_empty_nor_a_composition(modelled, tmp_path) -> None:
    project, _keys = modelled
    out = tmp_path / "c.json"
    out.write_text("{", encoding="utf-8")  # a half file of any other writer
    with pytest.raises(RequestRefused, match="is not a plot composition"):
        _save(out, project, ["all"], overwrite=True)
    assert out.read_text(encoding="utf-8") == "{"


@pytest.mark.parametrize("hard_links", [True, False])
@pytest.mark.parametrize("failures", [1, 99])
def test_a_failed_cleanup_after_the_publish_is_not_a_failed_save(
    modelled, tmp_path, monkeypatch, hard_links, failures
) -> None:
    """Leftover 2: the composition is published, so the save succeeds."""
    import os
    from pathlib import Path

    project, _keys = modelled
    out = tmp_path / "c.json"
    names = _record_temporary(monkeypatch)
    if not hard_links:
        _no_hard_links(monkeypatch)
    real_unlink = Path.unlink
    refused = []

    def unlink(self, *args, **kwargs):
        if names and os.fspath(self) == names[-1] and len(refused) < failures:
            refused.append(self)
            raise PermissionError("the temporary file is busy")
        return real_unlink(self, *args, **kwargs)

    monkeypatch.setattr(Path, "unlink", unlink)
    saved = _save(out, project, ["all"])
    assert saved.path == out
    assert json.loads(out.read_text(encoding="utf-8"))["format"] == "tether-plot-composition"
    if hard_links:
        assert refused
        # Where a later removal succeeds, no temporary file stays behind.
        assert os.path.lexists(names[-1]) == (failures > 1)
    else:  # the reservation route moves the temporary name, so nothing is left to remove
        assert not os.path.lexists(names[-1])


def test_without_hard_links_a_failed_save_never_removes_a_file_swapped_in(
    modelled, tmp_path, monkeypatch
) -> None:
    """Leftover 4: a file put at the name after the reservation is left where it is."""
    import os

    from tether.services import CommandFailed

    project, _keys = modelled
    out = tmp_path / "c.json"
    _no_hard_links(monkeypatch)

    def swapped_then_failed(src, dst, *args, **kwargs):
        os.unlink(out)  # another writer removes the reservation ...
        out.write_text('{"theirs": true}', encoding="utf-8")  # ... and creates its own
        raise OSError("disk full")

    monkeypatch.setattr(os, "replace", swapped_then_failed)
    with pytest.raises(CommandFailed, match="disk full"):
        _save(out, project, ["all"])
    assert out.read_text(encoding="utf-8") == '{"theirs": true}'
    assert [p for p in os.listdir(tmp_path) if p.endswith(".tmp")] == []


def test_only_an_empty_regular_file_counts_as_empty(tmp_path) -> None:
    from tether.services.compositions import _is_empty_file

    empty = tmp_path / "empty.json"
    empty.write_bytes(b"")
    assert _is_empty_file(empty)
    assert not _is_empty_file(tmp_path / "gone.json")  # vanished since the caller's check
    assert not _is_empty_file(tmp_path)  # a directory is not a file to replace
    (tmp_path / "full.json").write_bytes(b"{")
    assert not _is_empty_file(tmp_path / "full.json")


@pytest.mark.parametrize("route", ["overwrite", "rename", "reservation"])
def test_a_route_that_moved_the_temporary_name_never_removes_it_afterwards(
    modelled, tmp_path, monkeypatch, route
) -> None:
    """CodeRabbit on PR #1527: a name reused after the move belongs to another writer."""
    import os

    from tether.services import compositions

    project, _keys = modelled
    out = tmp_path / "c.json"
    if route == "overwrite":
        _save(out, project, ["all"])
    names = _record_temporary(monkeypatch)
    _no_hard_links(monkeypatch)
    real_rename, real_replace = os.rename, os.replace

    def then_reused(real):
        def move(src, dst, *args, **kwargs):
            real(src, dst, *args, **kwargs)
            if os.fspath(src) in names:  # another writer takes the freed name at once
                with open(src, "w", encoding="utf-8") as f:
                    f.write('{"theirs": true}')

        return move

    if route == "rename":
        monkeypatch.setattr(compositions, "_RENAME_REFUSES_EXISTING", True)
        monkeypatch.setattr(os, "rename", then_reused(real_rename))
    else:
        monkeypatch.setattr(os, "replace", then_reused(real_replace))
    _save(out, project, ["all"], overwrite=route == "overwrite")
    assert json.loads(out.read_text(encoding="utf-8"))["format"] == "tether-plot-composition"
    with open(names[-1], encoding="utf-8") as f:
        assert f.read() == '{"theirs": true}'


# --- #1543: a forced save never replaces a reservation a running save holds ---------


_posix_locks = pytest.mark.skipif(
    __import__("os").name == "nt", reason="the reservation route and its lock are POSIX only"
)


@_posix_locks
def test_without_hard_links_a_forced_save_never_replaces_a_live_reservation(
    modelled, tmp_path, monkeypatch
) -> None:
    """Concern 1: a forced save lands between the reservation check and its replace."""
    import os

    project, keys = modelled
    out = tmp_path / "c.json"
    late, early = _two(project, keys)
    _no_hard_links(monkeypatch)
    real_replace = os.replace
    forced: list = []

    def forced_save_lands_first(src, dst, *args, **kwargs):
        if not forced and os.fspath(dst) == os.fspath(out):
            assert out.read_bytes() == b""  # the running save's live reservation
            forced.append("ran")
            try:
                _save(out, project, [early], overwrite=True)
            except RequestRefused as exc:
                forced.append(exc)
        return real_replace(src, dst, *args, **kwargs)

    monkeypatch.setattr(os, "replace", forced_save_lands_first)
    saved = _save(out, project, [late])
    # The forced save is told, rather than reporting a success the running save undoes.
    assert len(forced) == 2 and "is being written by another save" in str(forced[1])
    assert saved.path == out
    assert [s["label"] for s in json.loads(out.read_text(encoding="utf-8"))["series"]] == ["late"]
    assert [p for p in os.listdir(tmp_path) if p.endswith(".tmp")] == []


@_posix_locks
def test_without_hard_links_a_forced_save_that_locks_first_fails_the_running_save(
    modelled, tmp_path, monkeypatch
) -> None:
    """Concern 1, the other order: the forced save takes the reservation before its lock."""
    import os

    from tether.services import CommandFailed, compositions

    project, keys = modelled
    out = tmp_path / "c.json"
    late, early = _two(project, keys)
    _no_hard_links(monkeypatch)
    real_lock = compositions._lock
    forced: list = []

    def forced_save_locks_first(fd):
        if not forced:  # the running save, between its exclusive create and its lock
            forced.append("ran")
            forced.append(_save(out, project, [early], overwrite=True))
        return real_lock(fd)

    monkeypatch.setattr(compositions, "_lock", forced_save_locks_first)
    with pytest.raises(CommandFailed, match="was replaced while the save reserved it"):
        _save(out, project, [late])
    # The forced save succeeded, and its composition is the one that stays.
    assert len(forced) == 2 and forced[1].path == out
    assert [s["label"] for s in json.loads(out.read_text(encoding="utf-8"))["series"]] == ["early"]
    assert [p for p in os.listdir(tmp_path) if p.endswith(".tmp")] == []


def test_a_forced_save_still_replaces_an_abandoned_reservation(modelled, tmp_path) -> None:
    """An empty file nobody holds, such as one a killed save left, is still replaced."""
    project, _keys = modelled
    out = tmp_path / "c.json"
    out.write_bytes(b"")
    with pytest.raises(RequestRefused, match="exists; give --force to replace it"):
        _save(out, project, ["all"])
    assert out.read_bytes() == b""
    _save(out, project, ["all"], overwrite=True)
    assert json.loads(out.read_text(encoding="utf-8"))["format"] == "tether-plot-composition"


@pytest.mark.parametrize("overwrite", [False, True])
def test_without_advisory_locks_a_save_publishes_as_before(
    modelled, tmp_path, monkeypatch, overwrite
) -> None:
    """Windows has no ``fcntl``: nothing is locked, and both routes still publish."""
    from tether.services import compositions

    project, _keys = modelled
    out = tmp_path / "c.json"
    out.write_bytes(b"")  # an empty file: the one case a lock would guard
    if not overwrite:
        out.unlink()
    monkeypatch.setattr(compositions, "fcntl", None)
    _no_hard_links(monkeypatch)
    _save(out, project, ["all"], overwrite=overwrite)
    assert json.loads(out.read_text(encoding="utf-8"))["format"] == "tether-plot-composition"


@_posix_locks
def test_a_file_system_that_refuses_locks_still_saves(modelled, tmp_path, monkeypatch) -> None:
    """ENOLCK is no lock to honour, so the save goes on as it did before #1543."""
    import errno

    from tether.services import compositions

    project, _keys = modelled

    class NoLocks:
        LOCK_EX, LOCK_NB = compositions.fcntl.LOCK_EX, compositions.fcntl.LOCK_NB

        @staticmethod
        def flock(_fd, _op):
            raise OSError(errno.ENOLCK, "no locks available")

    monkeypatch.setattr(compositions, "fcntl", NoLocks)
    _no_hard_links(monkeypatch)
    out = tmp_path / "c.json"
    _save(out, project, ["all"])
    out.write_bytes(b"")
    _save(out, project, ["all"], overwrite=True)
    assert json.loads(out.read_text(encoding="utf-8"))["format"] == "tether-plot-composition"


@_posix_locks
def test_a_reservation_locked_by_another_save_fails_the_running_save(
    modelled, tmp_path, monkeypatch
) -> None:
    """A forced save holding the reservation's lock makes the running save stop, not wait."""
    import fcntl
    import os

    from tether.services import CommandFailed, compositions

    project, _keys = modelled
    out = tmp_path / "c.json"
    _no_hard_links(monkeypatch)
    real_lock = compositions._lock
    held: list = []

    def another_save_holds_it(fd):
        other = os.open(out, os.O_RDONLY)
        fcntl.flock(other, fcntl.LOCK_EX | fcntl.LOCK_NB)
        held.append(other)
        return real_lock(fd)

    monkeypatch.setattr(compositions, "_lock", another_save_holds_it)
    try:
        with pytest.raises(CommandFailed, match="is being replaced by another save"):
            _save(out, project, ["all"])
    finally:
        for fd in held:
            os.close(fd)
    assert out.read_bytes() == b""  # left to the save that holds it
    assert [p for p in os.listdir(tmp_path) if p.endswith(".tmp")] == []


def test_a_temporary_name_in_use_is_never_reused(tmp_path, monkeypatch) -> None:
    """``_temporary`` draws another name on a collision, and gives up after many."""
    import secrets

    from tether.services import compositions

    dest = tmp_path / "c.json"
    taken = tmp_path / ".c.json.taken.tmp"
    taken.write_text("theirs", encoding="utf-8")
    draws = iter(["taken", "fresh"])
    monkeypatch.setattr(secrets, "token_hex", lambda _n: next(draws))
    fd, tmp = compositions._temporary(dest)
    __import__("os").close(fd)
    assert tmp.name == ".c.json.fresh.tmp"
    assert taken.read_text(encoding="utf-8") == "theirs"
    monkeypatch.setattr(secrets, "token_hex", lambda _n: "taken")
    with pytest.raises(FileExistsError, match="no unused temporary name"):
        compositions._temporary(dest)


@_posix_locks
def test_a_forced_save_over_a_link_replaces_the_link_and_not_its_target(modelled, tmp_path) -> None:
    """The guard never opens through a link; the replace swaps the entry, as before."""
    import os

    project, _keys = modelled
    target = tmp_path / "target.json"
    _save(target, project, ["all"])
    before = target.read_bytes()
    link = tmp_path / "link.json"
    link.symlink_to(target)
    _save(link, project, ["all"], overwrite=True)
    assert not os.path.islink(link)
    assert target.read_bytes() == before


@_posix_locks
@pytest.mark.parametrize("hard_links", [True, False])
def test_a_forced_save_to_an_absent_name_never_replaces_a_reservation_made_meanwhile(
    modelled, tmp_path, monkeypatch, hard_links
) -> None:
    """CodeRabbit on PR #1552: a reservation appears after the forced save found no entry.

    The running save has reserved the name and holds its lock, between its identity check
    and its replace. The forced save must not publish over it: it is refused, and the
    reservation is left to the save that holds it.
    """
    import fcntl
    import os

    project, _keys = modelled
    out = tmp_path / "c.json"
    if not hard_links:
        _no_hard_links(monkeypatch)
    real_open = os.open
    held: list = []

    def reserved_just_after_the_look(file, flags, *args, **kwargs):
        if os.fspath(file) == os.fspath(out) and not held and not flags & os.O_CREAT:
            try:
                return real_open(file, flags, *args, **kwargs)
            except FileNotFoundError:
                # The running save reserves the name and locks it, as `_create_new` does.
                fd = real_open(out, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o644)
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                held.append(fd)
                raise
        return real_open(file, flags, *args, **kwargs)

    monkeypatch.setattr(os, "open", reserved_just_after_the_look)
    try:
        with pytest.raises(RequestRefused, match="is being written by another save"):
            _save(out, project, ["all"], overwrite=True)
        assert held and out.read_bytes() == b""  # the running save's reservation, untouched
        assert os.path.samestat(os.fstat(held[0]), os.lstat(out))
    finally:
        for fd in held:
            os.close(fd)
    assert [p for p in os.listdir(tmp_path) if p.endswith(".tmp")] == []


@_posix_locks
def test_a_forced_save_gives_up_when_entries_keep_appearing(
    modelled, tmp_path, monkeypatch
) -> None:
    """The guard looks again a bounded number of times, then refuses rather than spin."""
    import os

    from tether.services import compositions

    project, _keys = modelled
    out = tmp_path / "c.json"
    real_open = os.open
    attempts: list = []

    def always_absent(file, flags, *args, **kwargs):
        if os.fspath(file) == os.fspath(out) and not flags & os.O_CREAT:
            raise FileNotFoundError(file)
        return real_open(file, flags, *args, **kwargs)

    def always_taken(_tmp, _path):
        attempts.append(None)
        raise compositions._Exists

    monkeypatch.setattr(os, "open", always_absent)
    monkeypatch.setattr(compositions, "_publish_new", always_taken)
    with pytest.raises(RequestRefused, match="is being written by another save"):
        _save(out, project, ["all"], overwrite=True)
    assert len(attempts) == compositions._GUARD_ATTEMPTS
    assert not os.path.lexists(out)
    assert [p for p in os.listdir(tmp_path) if p.endswith(".tmp")] == []


@_posix_locks
def test_where_locks_need_a_writable_descriptor_a_forced_save_still_sees_the_lock(
    modelled, tmp_path, monkeypatch
) -> None:
    """Codex on PR #1552: on NFS, flock() is a byte-range lock and refuses a read-only fd.

    The emulation below refuses an exclusive lock on a read-only descriptor with EBADF, as
    Linux does where flock() is emulated with fcntl() locks. The forced save must still see
    the running save's lock, rather than take EBADF for a file system without locks.
    """
    import errno
    import fcntl
    import os

    from tether.services import compositions

    class WritableOnly:
        LOCK_EX, LOCK_NB = fcntl.LOCK_EX, fcntl.LOCK_NB

        @staticmethod
        def flock(fd, op):
            if fcntl.fcntl(fd, fcntl.F_GETFL) & os.O_ACCMODE == os.O_RDONLY:
                raise OSError(errno.EBADF, "Bad file descriptor")
            return fcntl.flock(fd, op)

    project, keys = modelled
    out = tmp_path / "c.json"
    late, early = _two(project, keys)
    _no_hard_links(monkeypatch)
    monkeypatch.setattr(compositions, "fcntl", WritableOnly)
    real_replace = os.replace
    forced: list = []

    def forced_save_lands_first(src, dst, *args, **kwargs):
        if not forced and os.fspath(dst) == os.fspath(out):
            forced.append("ran")
            try:
                _save(out, project, [early], overwrite=True)
            except RequestRefused as exc:
                forced.append(exc)
        return real_replace(src, dst, *args, **kwargs)

    monkeypatch.setattr(os, "replace", forced_save_lands_first)
    _save(out, project, [late])
    assert len(forced) == 2 and "is being written by another save" in str(forced[1])
    assert [s["label"] for s in json.loads(out.read_text(encoding="utf-8"))["series"]] == ["late"]


def test_an_unexpected_lock_error_is_not_taken_for_a_file_system_without_locks(
    monkeypatch, tmp_path
) -> None:
    """Only the errors that mean "no locks here" let a save go on unguarded."""
    import errno
    import os

    from tether.services import compositions

    class Refuses:
        LOCK_EX, LOCK_NB = 2, 4

        def __init__(self, code) -> None:
            self.code = code

        def flock(self, _fd, _op):
            raise OSError(self.code, os.strerror(self.code))

    fd = os.open(tmp_path / "f", os.O_WRONLY | os.O_CREAT, 0o644)
    try:
        monkeypatch.setattr(compositions, "fcntl", Refuses(errno.ENOLCK))
        assert compositions._lock(fd)
        monkeypatch.setattr(compositions, "fcntl", Refuses(errno.EBADF))
        with pytest.raises(OSError, match="Bad file descriptor"):
            compositions._lock(fd)
    finally:
        os.close(fd)


@_posix_locks
def test_a_reservation_this_process_may_not_write_is_still_guarded(
    modelled, tmp_path, monkeypatch
) -> None:
    """The guard opens read-only where it may not write, and still sees a held lock."""
    import fcntl
    import os

    project, _keys = modelled
    out = tmp_path / "c.json"
    holder = os.open(out, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o644)  # a running save
    fcntl.flock(holder, fcntl.LOCK_EX | fcntl.LOCK_NB)
    real_open = os.open
    refused: list = []

    def not_writable(file, flags, *args, **kwargs):
        if os.fspath(file) == os.fspath(out) and flags & os.O_ACCMODE == os.O_WRONLY:
            refused.append(flags)
            raise PermissionError(13, "Permission denied", os.fspath(file))
        return real_open(file, flags, *args, **kwargs)

    monkeypatch.setattr(os, "open", not_writable)
    try:
        with pytest.raises(RequestRefused, match="is being written by another save"):
            _save(out, project, ["all"], overwrite=True)
    finally:
        os.close(holder)
    assert refused and out.read_bytes() == b""


@_posix_locks
def test_an_empty_file_this_process_cannot_open_is_never_replaced(
    modelled, tmp_path, monkeypatch
) -> None:
    """Codex on PR #1552: another user's live reservation may be neither readable nor writable.

    Its lock cannot be checked, so a forced save fails closed and leaves it alone, rather
    than take the refused open for an entry with nothing to guard.
    """
    import os

    project, _keys = modelled
    out = tmp_path / "c.json"
    out.write_bytes(b"")  # created by another user under umask 077, say
    real_open = os.open

    def not_ours(file, flags, *args, **kwargs):
        if os.fspath(file) == os.fspath(out) and not flags & os.O_CREAT:
            raise PermissionError(13, "Permission denied", os.fspath(file))
        return real_open(file, flags, *args, **kwargs)

    monkeypatch.setattr(os, "open", not_ours)
    with pytest.raises(RequestRefused, match="cannot be checked"):
        _save(out, project, ["all"], overwrite=True)
    assert out.read_bytes() == b""
    assert [p for p in os.listdir(tmp_path) if p.endswith(".tmp")] == []


# --- the include-stale choice of a series (#1482, format version 2) ---------------------


def test_a_series_that_includes_its_stale_fits_opens_still_including_them(
    modelled, tmp_path
) -> None:
    from dataclasses import replace

    project, keys = modelled
    late, early = _two(project, keys)
    out = tmp_path / "stale.json"
    saved = _save(out, project, [replace(late, include_stale=True), early])
    data = json.loads(out.read_text(encoding="utf-8"))
    assert data["version"] == 2
    assert [s["include_stale"] for s in data["series"]] == [True, False]
    opened = run(OpenCompositionRequest(path=str(out)))
    assert opened.composition == saved.composition
    assert [s.include_stale for s in opened.composition.series] == [True, False]
    # A request item in the version-1 shape (no 'include_stale') leaves stale fits out.
    item = json.dumps({"label": "every", "selection": None})
    again = _save(tmp_path / "item.json", project, [item], model=MODEL)
    assert [s.include_stale for s in again.composition.series] == [False]


def test_a_version_1_file_opens_with_every_series_excluding_its_stale_fits(
    modelled, tmp_path
) -> None:
    data = _saved_data(modelled, tmp_path)
    data["version"] = 1
    for entry in data["series"]:
        del entry["include_stale"]
    out = tmp_path / "v1.json"
    out.write_text(json.dumps(data), encoding="utf-8")
    opened = run(OpenCompositionRequest(path=str(out)))
    assert [s.label for s in opened.composition.series] == ["late", "early"]
    assert [s.include_stale for s in opened.composition.series] == [False, False]
    assert opened.missing == ()


def test_each_version_refuses_a_series_key_it_does_not_have(modelled, tmp_path) -> None:
    import copy

    out = tmp_path / "bad.json"
    base = _saved_data(modelled, tmp_path)
    # Version 1 has no 'include_stale': it is refused, never read past.
    data = copy.deepcopy(base)
    data["version"] = 1
    out.write_text(json.dumps(data), encoding="utf-8")
    with pytest.raises(RequestRefused, match="with 'label' and 'selection' only"):
        run(OpenCompositionRequest(path=str(out)))
    # Version 2 always has it, and has no other key.
    data = copy.deepcopy(base)
    del data["series"][0]["include_stale"]
    out.write_text(json.dumps(data), encoding="utf-8")
    with pytest.raises(RequestRefused, match="'selection' and 'include_stale' only"):
        run(OpenCompositionRequest(path=str(out)))
    data = copy.deepcopy(base)
    data["series"][1]["frame_time"] = 0.1
    out.write_text(json.dumps(data), encoding="utf-8")
    with pytest.raises(RequestRefused, match="'selection' and 'include_stale' only"):
        run(OpenCompositionRequest(path=str(out)))


def test_the_command_line_carries_the_include_stale_choice(modelled, tmp_path, capsys) -> None:
    from tether.cli import main

    project, _keys = modelled
    out = tmp_path / "cli.json"
    argv = ["save-composition", str(out), "--project", str(project), "--plot", PLOT]
    assert main([*argv, "--series", "stale:all", "--model", MODEL]) == 0
    data = json.loads(out.read_text(encoding="utf-8"))
    assert [s["include_stale"] for s in data["series"]] == [True]
    assert main(["open-composition", str(out)]) == 0
    printed = capsys.readouterr().out
    assert f"series {ALL_MOLECULES}: all molecules, stale fits included" in printed
    assert main([*argv, "--series", "stale:nope", "--force"]) == 2
    assert "is not a preset" in capsys.readouterr().err


# --- the lowest format version that holds the composition (#1649) ----------------------


def test_a_composition_with_no_stale_series_is_written_as_version_1(modelled, tmp_path) -> None:
    """#1649: a file that needs nothing of version 2 stays readable by a version-1 Tether."""
    project, keys = modelled
    out = tmp_path / "v1.json"
    saved = _save(out, project, [*_two(project, keys), "all"])
    data = json.loads(out.read_text(encoding="utf-8"))
    assert data["version"] == 1
    assert all(set(entry) == {"label", "selection"} for entry in data["series"])
    opened = run(OpenCompositionRequest(path=str(out)))
    assert opened.composition == saved.composition
    assert opened.missing == ()
    # Saving what was opened writes the same file again, still version 1.
    assert opened.composition.to_text() == out.read_text(encoding="utf-8")


def test_one_stale_series_makes_the_whole_file_version_2(modelled, tmp_path) -> None:
    from dataclasses import replace

    project, keys = modelled
    late, early = _two(project, keys)
    out = tmp_path / "v2.json"
    _save(out, project, [late, replace(early, include_stale=True)])
    data = json.loads(out.read_text(encoding="utf-8"))
    assert data["version"] == 2
    assert [entry["include_stale"] for entry in data["series"]] == [False, True]


# --- the apparent/corrected E choice of the plot (#1765, format version 3) ---------------

HISTOGRAM = "population_apparent_e_histogram"


def _corrected_store(tmp_path, *, approve: bool):
    """Four molecules with applied α and γ, in GAMMA_REVIEW, approved when ``approve``.

    The approval moves the correction state to CALIBRATION_APPROVED, which allows the
    corrected view (#362).
    """
    import h5py

    from _analysis_store import build_store_with_channels
    from tether.project import correction_states as cs
    from tether.project.correct import METHOD_APPARENT_UNAVAILABLE, METHOD_CORRECTED

    tmp_path.mkdir(parents=True, exist_ok=True)
    rng = np.random.default_rng(7)
    donor = rng.normal(600.0, 15.0, size=(4, 40))
    acceptor = rng.normal(400.0, 15.0, size=(4, 40))
    project, _keys = build_store_with_channels(tmp_path, donor, acceptor, name="e.tether")
    with h5py.File(project.path, "r+") as f:
        table = f["molecules"]["table"][:]
        table["alpha"] = [0.1, 0.1, 0.1, float("nan")]
        table["gamma"] = [1.2, 0.9, float("nan"), 1.1]
        table["correction_method"] = [METHOD_CORRECTED] * 2 + [METHOD_APPARENT_UNAVAILABLE] * 2
        f["molecules"]["table"][:] = table
        f["settings"].create_group("leakage").attrs["alpha"] = 0.1
        f["settings"].create_group("gamma").attrs["gamma"] = 1.1
    if approve:
        project.acquire_lock()
        try:
            cs.send_event(
                project, "approve", cs.Actor.person("curator"), gamma=1.1, factor_version="f1"
            )
        finally:
            project.release_lock()
    return project


def test_a_corrected_histogram_saves_as_version_3_and_opens_in_corrected_e(tmp_path) -> None:
    project = _corrected_store(tmp_path, approve=True)
    out = tmp_path / "corrected.json"
    saved = _save(out, project.path, ["all"], plot=HISTOGRAM, efficiency="corrected")
    assert saved.composition.efficiency == "corrected"
    data = json.loads(out.read_text(encoding="utf-8"))
    assert data["version"] == 3 < COMPOSITION_VERSION
    assert data["parameters"]["efficiency"] == "corrected"
    opened = run(OpenCompositionRequest(path=str(out)))
    assert opened.composition == saved.composition
    assert opened.composition.efficiency == "corrected"
    assert opened.missing == ()
    assert opened.efficiency_refusal is None
    # Saving what was opened writes the same file again.
    assert opened.composition.to_text() == out.read_text(encoding="utf-8")


def test_an_apparent_histogram_is_still_written_as_version_1(tmp_path) -> None:
    project = _corrected_store(tmp_path, approve=True)
    out = tmp_path / "apparent.json"
    saved = _save(out, project.path, ["all"], plot=HISTOGRAM)
    assert saved.composition.efficiency == "apparent"
    data = json.loads(out.read_text(encoding="utf-8"))
    assert data["version"] == 1
    assert set(data["parameters"]) == {"model_name", "states"}


def test_a_file_without_the_field_opens_in_apparent_e(tmp_path) -> None:
    """A version-1 or version-2 file was saved before the choice was kept: apparent E."""
    project = _corrected_store(tmp_path, approve=True)
    out = tmp_path / "old.json"
    _save(out, project.path, ["all"], plot=HISTOGRAM)
    data = json.loads(out.read_text(encoding="utf-8"))
    for version in (1, 2):
        data["version"] = version
        for entry in data["series"]:
            entry.pop("include_stale", None)
            if version == 2:
                entry["include_stale"] = False
        out.write_text(json.dumps(data), encoding="utf-8")
        opened = run(OpenCompositionRequest(path=str(out)))
        assert opened.composition.efficiency == "apparent", version
        assert opened.efficiency_refusal is None


def test_each_version_refuses_an_efficiency_key_it_does_not_have(tmp_path) -> None:
    import copy

    project = _corrected_store(tmp_path, approve=True)
    out = tmp_path / "bad.json"
    _save(out, project.path, ["all"], plot=HISTOGRAM, efficiency="corrected")
    base = json.loads(out.read_text(encoding="utf-8"))
    # Versions 1 and 2 have no 'efficiency': refused, never read past.
    for version, include in ((1, None), (2, False)):
        data = copy.deepcopy(base)
        data["version"] = version
        for entry in data["series"]:
            entry.pop("include_stale")
            if include is not None:
                entry["include_stale"] = include
        out.write_text(json.dumps(data), encoding="utf-8")
        with pytest.raises(RequestRefused, match=f"version {version} composition has no param"):
            run(OpenCompositionRequest(path=str(out)))
    # Version 3 always has it, as one of the two efficiencies.
    data = copy.deepcopy(base)
    del data["parameters"]["efficiency"]
    out.write_text(json.dumps(data), encoding="utf-8")
    with pytest.raises(RequestRefused, match="missing 'efficiency'"):
        run(OpenCompositionRequest(path=str(out)))
    for value, message in ((None, "must be a string"), ("raw", "efficiency is one of")):
        data = copy.deepcopy(base)
        data["parameters"]["efficiency"] = value
        out.write_text(json.dumps(data), encoding="utf-8")
        with pytest.raises(RequestRefused, match=message):
            run(OpenCompositionRequest(path=str(out)))


def test_a_plot_that_pools_apparent_e_only_is_never_saved_in_corrected_e(tmp_path) -> None:
    project = _corrected_store(tmp_path, approve=True)
    out = tmp_path / "cloud.json"
    with pytest.raises(RequestRefused, match="pools apparent E only"):
        _save(out, project.path, ["all"], plot="population_raw_fret_cloud", efficiency="corrected")
    assert not out.exists()
    with pytest.raises(ValueError, match="efficiency is one of"):
        PlotComposition(plot=HISTOGRAM, project_path=str(project.path), series=(), efficiency="x")


def test_opening_corrected_e_names_the_state_that_no_longer_allows_it(tmp_path) -> None:
    """The file keeps corrected E; a project whose state does not allow it says why."""
    approved = _corrected_store(tmp_path / "a", approve=True)
    out = tmp_path / "corrected.json"
    _save(out, approved.path, ["all"], plot=HISTOGRAM, efficiency="corrected")
    data = json.loads(out.read_text(encoding="utf-8"))
    pending = _corrected_store(tmp_path / "b", approve=False)
    data["project_path"] = str(pending.path)
    out.write_text(json.dumps(data), encoding="utf-8")
    opened = run(OpenCompositionRequest(path=str(out)))
    assert opened.composition.efficiency == "corrected"
    assert opened.efficiency_refusal is not None
    assert "cannot be drawn in corrected E" in opened.efficiency_refusal
    assert "GAMMA_REVIEW" in opened.efficiency_refusal


def test_the_command_line_carries_the_efficiency(tmp_path, capsys) -> None:
    from tether.cli import main

    project = _corrected_store(tmp_path, approve=True)
    out = tmp_path / "cli.json"
    argv = ["save-composition", str(out), "--project", str(project.path), "--plot", HISTOGRAM]
    assert main([*argv, "--series", "all", "--efficiency", "corrected"]) == 0
    data = json.loads(out.read_text(encoding="utf-8"))
    assert data["parameters"]["efficiency"] == "corrected"
    capsys.readouterr()
    assert main(["open-composition", str(out)]) == 0
    assert "  efficiency: corrected E" in capsys.readouterr().out
    # Without the option the plot is saved in apparent E, and the file says nothing of it.
    assert main([*argv, "--series", "all", "--force"]) == 0
    capsys.readouterr()
    assert main(["open-composition", str(out)]) == 0
    assert "efficiency" not in capsys.readouterr().out


def test_the_command_line_exits_1_when_corrected_e_is_not_allowed(tmp_path, capsys) -> None:
    from tether.cli import main

    approved = _corrected_store(tmp_path / "a", approve=True)
    out = tmp_path / "corrected.json"
    _save(out, approved.path, ["all"], plot=HISTOGRAM, efficiency="corrected")
    data = json.loads(out.read_text(encoding="utf-8"))
    data["project_path"] = str(_corrected_store(tmp_path / "b", approve=False).path)
    out.write_text(json.dumps(data), encoding="utf-8")
    capsys.readouterr()
    assert main(["open-composition", str(out)]) == 1
    assert "cannot be drawn in corrected E" in capsys.readouterr().err


def test_a_recipe_step_without_the_efficiency_still_reads() -> None:
    """A recipe written before #1765 holds a save request with no 'efficiency' field."""
    from tether.services.base import request_from_mapping, request_to_mapping

    old = {
        "command": "save-composition",
        "version": 1,
        "fields": {"path": "c.json", "project": "p.tether", "plot": PLOT, "series": ["all"]},
    }
    request = request_from_mapping(old, SaveCompositionRequest)
    assert request.efficiency == "apparent"
    corrected = SaveCompositionRequest(
        path="c.json", project="p.tether", plot=HISTOGRAM, series=("all",), efficiency="corrected"
    )
    again = request_from_mapping(request_to_mapping(corrected), SaveCompositionRequest)
    assert again == corrected


# --- the footer of the figure (#946, format version 6) -----------------------------------


@pytest.mark.parametrize("own", ["My own footer.", ""])
def test_an_edited_or_hidden_footer_saves_as_version_6_and_opens_again(
    modelled, tmp_path, own
) -> None:
    project, _keys = modelled
    out = tmp_path / "footer.json"
    saved = _save(out, project, ["all"], settings=(f"footer={json.dumps(own)}",))
    data = json.loads(out.read_text(encoding="utf-8"))
    assert data["version"] == 6
    assert data["parameters"]["settings"] == {"footer": own}
    opened = run(OpenCompositionRequest(path=str(out))).composition
    assert opened == saved.composition
    assert dict(opened.settings) == {"footer": own}

    data["version"] = 5
    out.write_text(json.dumps(data), encoding="utf-8")
    with pytest.raises(RequestRefused, match="version 5 composition has no setting 'footer'"):
        run(OpenCompositionRequest(path=str(out)))


def test_the_default_footer_leaves_the_format_version_as_it_was(modelled, tmp_path) -> None:
    project, _keys = modelled
    out = tmp_path / "bins.json"
    _save(out, project, ["all"], plot=HISTOGRAM, settings=("bins=20",))
    assert json.loads(out.read_text(encoding="utf-8"))["version"] == 4


# --- rejected molecules (#1894, format version 7) ----------------------------------------


def test_a_composition_that_draws_rejected_molecules_saves_as_version_7(
    modelled, tmp_path, capsys
) -> None:
    from tether.cli import main

    project, _keys = modelled
    out = tmp_path / "rejected.json"
    saved = _save(out, project, ["all"], plot=HISTOGRAM, include_rejected=True)
    data = json.loads(out.read_text(encoding="utf-8"))
    assert data["version"] == 7 < COMPOSITION_VERSION
    assert data["parameters"]["include_rejected"] is True
    opened = run(OpenCompositionRequest(path=str(out))).composition
    assert opened == saved.composition
    assert opened.include_rejected is True
    capsys.readouterr()
    assert main(["open-composition", str(out)]) == 0
    assert "  rejected molecules: included\n" in capsys.readouterr().out


@pytest.mark.parametrize(
    ("fields", "version"),
    [
        ({}, 1),
        ({"settings": ("bins=20",)}, 4),
        ({"settings": ('footer="Mine."',)}, 6),
    ],
)
def test_a_composition_that_leaves_rejected_molecules_out_keeps_its_version(
    modelled, tmp_path, fields, version, capsys
) -> None:
    from tether.cli import main

    project, _keys = modelled
    out = tmp_path / "kept.json"
    _save(out, project, ["all"], plot=HISTOGRAM, **fields)
    data = json.loads(out.read_text(encoding="utf-8"))
    assert data["version"] == version
    assert "include_rejected" not in data["parameters"]
    assert run(OpenCompositionRequest(path=str(out))).composition.include_rejected is False
    capsys.readouterr()
    assert main(["open-composition", str(out)]) == 0
    assert "rejected" not in capsys.readouterr().out


def test_each_version_refuses_an_include_rejected_key_it_does_not_have(modelled, tmp_path) -> None:
    project, _keys = modelled
    out = tmp_path / "rejected.json"
    _save(out, project, ["all"], plot=HISTOGRAM, include_rejected=True)
    data = json.loads(out.read_text(encoding="utf-8"))

    def refused(message: str, **changes) -> None:
        with pytest.raises(ValueError, match=message):
            PlotComposition.from_dict({**data, **changes})

    refused(r"a version 6 composition has no parameter \['include_rejected'\]", version=6)
    parameters = data["parameters"]
    refused("must be true or false", parameters={**parameters, "include_rejected": 1})
    del parameters["include_rejected"]
    refused("the composition is missing 'include_rejected'")


# --- the fit of the model (#2149, format version 8) --------------------------------------


def _refit(project, created: str) -> None:
    """Give the stored model the time of another fit."""
    import h5py

    with h5py.File(project, "r+") as f:
        f["idealization"][MODEL].attrs["created_utc"] = created


def test_a_composition_of_a_model_saves_the_fit_and_names_a_later_one(modelled, tmp_path) -> None:
    project, _keys = modelled
    out = tmp_path / "fit.json"
    saved = _save(out, project, ["all"], model=MODEL).composition
    data = json.loads(out.read_text(encoding="utf-8"))
    assert data["version"] == 8 < COMPOSITION_VERSION
    fit = data["parameters"]["fit"]
    assert fit == {"n_states": 2, "created_utc": saved.fit.created_utc} and fit["created_utc"]
    opened = run(OpenCompositionRequest(path=str(out)))
    assert opened.composition == saved and opened.refit is None

    _refit(project, "2026-12-02T08:05:00+00:00")
    refit = run(OpenCompositionRequest(path=str(out))).refit
    assert refit == (f"The file was saved with another fit of model {MODEL}: {saved.fit.text()}.")
    # The application sends the fit of its figure, and the file keeps that one.
    _save(out, project, ["all"], model=MODEL, fit=fit_text(saved.fit), overwrite=True)
    assert json.loads(out.read_text(encoding="utf-8"))["parameters"]["fit"] == fit


@pytest.mark.parametrize(
    "fields", [{"model": None}, {"model": "gone"}, {"model": MODEL, "plot": HISTOGRAM}]
)
def test_a_composition_with_no_fit_keeps_its_lower_version(modelled, tmp_path, fields) -> None:
    project, _keys = modelled
    out = tmp_path / "none.json"
    assert _save(out, project, ["all"], **fields).composition.fit is None
    assert json.loads(out.read_text(encoding="utf-8"))["version"] == 1
    assert run(OpenCompositionRequest(path=str(out))).refit is None


@pytest.mark.parametrize(
    ("version", "fields"),
    [
        (1, {}),
        (2, {"series": (PlotSeries(ALL_MOLECULES, None, include_stale=True),)}),
        (3, {"plot": HISTOGRAM, "efficiency": "corrected"}),
        (4, {"settings": (("bins", 20),)}),
        (5, {"plot": "population_dwell_times", "settings": (("rate_unit", "frame"),)}),
        (6, {"settings": (("footer", "Mine."),)}),
        (7, {"include_rejected": True}),
    ],
)
def test_a_file_of_an_older_version_opens_with_no_word_of_its_fit(
    modelled, tmp_path, version, fields
) -> None:
    project, _keys = modelled
    older = PlotComposition(
        **{"plot": PLOT, "series": (PlotSeries(ALL_MOLECULES, None),), **fields},
        project_path=str(project),
        model_name=MODEL,
    )
    assert older.to_dict()["version"] == version
    out = tmp_path / "old.json"
    out.write_text(older.to_text(), encoding="utf-8")
    opened = run(OpenCompositionRequest(path=str(out)))
    assert opened.composition == older and opened.composition.fit is None
    assert "intervals" not in dict(opened.composition.settings)  # off (#2459)
    assert opened.refit is None and opened.missing == ()


def test_a_file_with_an_unknown_fit_opens_with_no_word_of_it(modelled, tmp_path) -> None:
    project, _keys = modelled
    out = tmp_path / "unknown.json"
    _save(out, project, ["all"], model=MODEL)
    data = json.loads(out.read_text(encoding="utf-8"))
    data["parameters"]["fit"] = None  # as a later format version writes it
    out.write_text(json.dumps(data), encoding="utf-8")
    opened = run(OpenCompositionRequest(path=str(out)))
    assert opened.composition.model_name == MODEL and opened.composition.fit is None
    assert opened.refit is None


def test_a_fit_with_no_stored_time_is_told_by_its_states(modelled) -> None:
    from tether.services.plots import model_fit

    project, _keys = modelled
    _refit(project, "")
    assert model_fit(project, MODEL).text() == "2 states"


def test_a_bad_fit_is_refused(modelled, tmp_path) -> None:
    project, _keys = modelled
    out = tmp_path / "fit.json"
    _save(out, project, ["all"], model=MODEL)
    data = json.loads(out.read_text(encoding="utf-8"))
    parameters = data["parameters"]

    def refused(message: str, fit, **changes) -> None:
        with pytest.raises(ValueError, match=message):
            PlotComposition.from_dict({**data, **changes, "parameters": {**parameters, "fit": fit}})

    fit = parameters["fit"]
    refused(r"a version 7 composition has no parameter \['fit'\]", fit, version=7)
    refused("'fit' must be null, or an object", {"n_states": 2})
    refused("must be an integer of 1 or more, or null", {**fit, "n_states": 0})
    refused("must be an integer of 1 or more, or null", {**fit, "n_states": True})
    refused("'created_utc' of a fit must be a string", {**fit, "created_utc": 1})
    parameters["model_name"] = None
    refused("names no model has no fit", fit)
    del parameters["fit"]
    with pytest.raises(ValueError, match="the composition is missing 'fit'"):
        PlotComposition.from_dict(data)
    with pytest.raises(RequestRefused, match="must be null, or an object"):
        _save(tmp_path / "bad.json", project, ["all"], model=MODEL, fit="{}")


# --- error bars over replicates (#2459, format version 9) --------------------------------


@pytest.mark.parametrize("plot", [HISTOGRAM, "population_state_number"])
def test_a_composition_with_error_bars_saves_as_version_9_with_its_fit(
    modelled, tmp_path, plot
) -> None:
    project, _keys = modelled
    out = tmp_path / "bars.json"
    saved = _save(out, project, ["all"], plot=plot, model=MODEL, settings=("intervals=true",))
    data = json.loads(out.read_text(encoding="utf-8"))
    parameters = data["parameters"]
    assert data["version"] == 9 <= COMPOSITION_VERSION
    assert parameters["settings"] == {"intervals": True}
    assert parameters["include_rejected"] is False
    # The histogram reads no model, so it has no fit to name.
    assert (parameters["fit"] is None) is (plot == HISTOGRAM)
    opened = run(OpenCompositionRequest(path=str(out)))
    assert opened.composition == saved.composition and opened.refit is None
    assert dict(opened.composition.settings) == {"intervals": True}

    with pytest.raises(ValueError, match="version 8 composition has no setting 'intervals'"):
        PlotComposition.from_dict({**data, "version": 8})
    del parameters["fit"]
    with pytest.raises(ValueError, match="the composition is missing 'fit'"):
        PlotComposition.from_dict(data)


def test_a_composition_with_no_error_bars_keeps_its_lower_version(modelled, tmp_path) -> None:
    project, _keys = modelled
    out = tmp_path / "plain.json"
    settings = ("intervals=false", "bins=20")
    saved = _save(out, project, ["all"], plot=HISTOGRAM, settings=settings).composition
    data = json.loads(out.read_text(encoding="utf-8"))
    assert (data["version"], data["parameters"]["settings"]) == (4, {"bins": 20})
    assert run(OpenCompositionRequest(path=str(out))).composition == saved


# --- the molecules under the model Gaussians (#2638, format version 11) ------------------

OVERLAY = "population_model_gaussian_overlay"


def test_a_new_composition_of_the_gaussians_says_that_it_counts_the_fitted_molecules(
    modelled, tmp_path
) -> None:
    project, keys = modelled
    out = tmp_path / "new.json"
    saved = _save(out, project, _two(project, keys), plot=OVERLAY, model=MODEL)
    data = json.loads(out.read_text(encoding="utf-8"))
    assert data["version"] == 11 == COMPOSITION_VERSION
    assert data["parameters"]["settings"] == {"only_fitted": True}
    assert run(OpenCompositionRequest(path=str(out))).composition == saved.composition

    def refused(message: str, settings, **changes) -> None:
        parameters = {**data["parameters"], "settings": settings}
        with pytest.raises(ValueError, match=message):
            PlotComposition.from_dict({**data, **changes, "parameters": parameters})

    refused(
        "version 10 composition has no setting 'only_fitted'", {"only_fitted": True}, version=10
    )
    refused("missing the setting 'only_fitted'", {})
    refused("takes no setting 'only_fitted'", {"only_fitted": True}, plot=PLOT)


@pytest.mark.parametrize(
    ("fields", "version"), [({}, 8), ({"settings": (("intervals", True),)}, 9)]
)
def test_an_older_composition_of_the_gaussians_counts_each_molecule_and_keeps_its_version(
    modelled, tmp_path, fields, version
) -> None:
    from tether.services.plots import LayerModel

    project, _keys = modelled
    new = _save(tmp_path / "new.json", project, ["all"], plot=OVERLAY, model=MODEL).composition
    data = dataclasses.replace(new, **fields).to_dict()
    del data["parameters"]["settings"]["only_fitted"]
    data["version"] = version
    for entry in data["series"]:
        del entry["model"]
    old = PlotComposition.from_dict(data)
    assert dict(old.settings) == {**dict(fields.get("settings", ())), "only_fitted": False}
    assert old.to_dict() == data  # so an older Tether still opens it
    again = _save(
        tmp_path / "old.json",
        project,
        ["all"],
        plot=OVERLAY,
        model=MODEL,
        settings=tuple(f"{k}={json.dumps(v)}" for k, v in old.settings),
    )
    assert again.composition == old
    # A layer with its own model never counts a molecule that the model lacks (#2225).
    own = dataclasses.replace(
        old, series=(PlotSeries("a", model=LayerModel(MODEL)),), model_name=None, fit=None
    )
    assert "only_fitted" not in dict(own.settings) and own.to_dict()["version"] == 10


# --- names that hold characters that cannot be printed (#2626) ---------------------------

#: A condition name that, printed as it is, colors the terminal and adds a line of its own.
_WILD = "wild\x1b[31mtype\nWrote nothing"
_WILD_SHOWN = "wild\\x1b[31mtype\\nWrote nothing"
#: A nonprinting character that a file name can hold on every system, Windows included.
_MARK, _MARK_SHOWN = "\u2028", "\\u2028"


@pytest.fixture
def wild(modelled, tmp_path, capsys):
    """A project whose condition is ``_WILD``, its composition file, and what the save printed."""
    import h5py

    from tether.cli import main
    from tether.io.schema import TABLE

    project, _keys = modelled
    with h5py.File(project, "r+") as f:
        table = f["molecules"][TABLE]
        rows = table[:]
        rows["condition_id"] = _WILD.encode()
        table[...] = rows
    out = tmp_path / f"c{_MARK}.json"
    argv = ["save-composition", str(out), "--project", str(project), "--model", MODEL]
    argv += ["--plot", "population_state_number", "--series", f"condition={_WILD}"]
    assert main(argv) == 0
    return project, out, argv, capsys.readouterr()


def test_save_composition_escapes_the_names_it_prints(wild, tmp_path, capsys) -> None:
    from tether.cli import main

    _project, out, argv, saved = wild
    shown = str(out).replace(_MARK, _MARK_SHOWN)
    assert saved.out == f"{shown}: population_state_number over {_WILD_SHOWN}\n"
    assert saved.err == ""
    # The file keeps the name as it is.
    data = json.loads(out.read_text(encoding="utf-8"))
    assert [s["label"] for s in data["series"]] == [_WILD]

    assert main([*argv[:-1], f"condition={_WILD}!"]) == 2  # refused: the file exists
    err = capsys.readouterr().err
    assert err.startswith("tether save-composition: ") and err.count("\n") == 1
    assert _MARK_SHOWN in err and err[:-1].isprintable()

    argv[1] = str(tmp_path / f"no{_MARK}folder" / "c.json")
    assert main(argv) == 1  # the write failed
    err = capsys.readouterr().err
    assert err.startswith("tether save-composition: cannot write") and err.count("\n") == 1
    assert _MARK_SHOWN in err and err[:-1].isprintable()


def test_open_composition_escapes_the_names_it_prints(wild, capsys) -> None:
    import os

    from tether.cli import main

    project, out, _argv, _saved = wild
    shown = str(out).replace(_MARK, _MARK_SHOWN)
    assert main(["open-composition", str(out)]) == 0
    printed = capsys.readouterr()
    assert printed.out.splitlines() == [
        f"{shown}: population_state_number of {project}",
        f"  model: {MODEL}",
        f"  series {_WILD_SHOWN}: 6 molecule(s)",
    ]
    assert printed.err == ""

    # A model and a project of such names, and two series that cannot be drawn.
    data = json.loads(out.read_text(encoding="utf-8"))
    data["parameters"]["model_name"] = "vb\x1b[2J\nmodel"
    data["project_path"] = str(project.with_name("gone\x1b[2J\n.tether"))
    data["series"].append({**data["series"][0], "label": "second\r"})
    out.write_text(json.dumps(data), encoding="utf-8")
    assert main(["open-composition", str(out)]) == 1
    printed = capsys.readouterr()
    lines = printed.out.splitlines()
    gone = f"{project.parent}{os.sep}gone\\x1b[2J\\n.tether"
    assert lines[0] == f"{shown}: population_state_number of {gone}"
    assert lines[1] == "  model: vb\\x1b[2J\\nmodel"
    assert [line.split(": ")[0] for line in lines[2:]] == [
        f"  series {_WILD_SHOWN}",
        "  series second\\r",
    ]
    reason = f"the project {gone} cannot be found"
    assert printed.err.split("\n") == [
        f"tether open-composition: {_WILD_SHOWN}: {reason}",
        f"second\\r: {reason}",
        "",
    ]
    assert all(line.isprintable() for line in printed.out.split("\n"))

    data["version"] = "9\x1b[2J\n"
    out.write_text(json.dumps(data), encoding="utf-8")
    assert main(["open-composition", str(out)]) == 2
    err = capsys.readouterr().err
    assert err.startswith("tether open-composition: ") and err.count("\n") == 1
    assert _MARK_SHOWN in err and err[:-1].isprintable()


def test_the_composition_commands_print_a_printable_name_as_it_is(
    modelled, tmp_path, capsys
) -> None:
    from tether.cli import main

    project, _keys = modelled
    out = tmp_path / "µ E₀.json"
    argv = ["save-composition", str(out), "--project", str(project), "--plot", PLOT]
    argv += ["--series", "all", "--model", MODEL]
    assert main(argv) == 0
    assert capsys.readouterr().out == f"{out}: {PLOT} over {ALL_MOLECULES}\n"
    assert main(["open-composition", str(out)]) == 0
    assert capsys.readouterr().out == (
        f"{out}: {PLOT} of {project}\n  model: {MODEL}\n  series {ALL_MOLECULES}: all molecules\n"
    )
