# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""Result snapshots with a version and their lineage (#943, ADR-0178).

Locks the acceptance criteria of #943: an export writes a snapshot with its fields; the trace
ids, the windows, the correction version and the fit are found from it; a snapshot does not
change and a new export makes a new version; a new version of the set marks it stale and it
stays readable; the files and the snapshot are written together or not at all. #2323 adds the
mark of a fit that is made again under the same name. #2623 adds the number of molecules that
a figure leaves out because they are in another project. The stores come from the shared
test-only builders; nothing here is a scientific oracle.
"""

from __future__ import annotations

import hashlib
import json
import subprocess
import sys
from dataclasses import replace
from pathlib import Path

import pytest

pytest.importorskip("h5py")
pytest.importorskip("matplotlib")

import h5py  # noqa: E402

from test_analysis_sets import (  # noqa: E402, PLC2701
    ME,
    MODEL,
    _as_before_2632,
    _definition,
    _edit,
    _frozen,
    _store,
)
from test_review_snapshots import corrected_review_project  # noqa: E402, PLC2701
from tether.analysis.saved_selection import SavedSelection  # noqa: E402
from tether.cli import main  # noqa: E402
from tether.io.schema import SCHEMA_VERSION, TABLE  # noqa: E402
from tether.project import Project, jobs, lock  # noqa: E402
from tether.project import analysis_sets as sets  # noqa: E402
from tether.project import idealize as fits  # noqa: E402
from tether.project import readiness as rd  # noqa: E402
from tether.project import snapshots as snap  # noqa: E402
from tether.project.correction_states import AnalysisMode  # noqa: E402
from tether.project.export import export_subset_tether  # noqa: E402
from tether.project.labels import reject  # noqa: E402
from tether.project.review_snapshots import finish_review  # noqa: E402
from tether.services import snapshots as service  # noqa: E402
from tether.services.base import CommandFailed, RequestRefused  # noqa: E402
from tether.services.compositions import PlotComposition  # noqa: E402
from tether.services.plots import PlotSeries, compose_plot  # noqa: E402

OWNER = sets.OWNER
E_PLOT = "population_apparent_e_histogram"
TDP = "population_transition_density"
WHEN = "2026-01-01T00:00:00+00:00"


@pytest.fixture
def owner(tmp_path: Path):
    project, keys = _store(tmp_path / "day1", "one")
    project.acquire_lock()
    yield project, keys
    project.release_lock()


def _composition(project: Project, *selections, plot: str = E_PLOT, **changes) -> PlotComposition:
    series = tuple(PlotSeries(f"s{k}", s) for k, s in enumerate(selections))
    return PlotComposition(plot, str(project.path), series, **changes)


def _export(project: Project, composition: PlotComposition, folder: Path, **kw):
    folder.mkdir(exist_ok=True)
    kw = {"formats": ("svg",), "created_utc": WHEN} | kw
    return service.export_result(project, composition, folder / "fig", ME, **kw)


def _files(folder: Path) -> dict[str, bytes]:
    # The guard of the destination is an empty hidden file that stays (#1490).
    return {p.name: p.read_bytes() for p in folder.iterdir() if p.suffix != ".guard"}


# --- the fields and the lineage -----------------------------------------------------------------


def test_an_export_writes_the_files_and_a_snapshot_with_its_fields(owner, tmp_path) -> None:
    project, keys = owner
    version = _frozen(project, _definition(keys))
    composition = _composition(project, version, plot=TDP, model_name=MODEL)
    out = _export(project, composition, tmp_path / "out", formats=("pdf", "svg", "png"))

    saved = out.snapshot
    assert snap.read_result_snapshots(project.path) == [saved]
    assert service.read_result_snapshot(project.path, 1) == saved
    assert saved.version == 1
    assert saved.snapshot_id.startswith("res-")
    assert (saved.set_id, saved.set_version, saved.set_sha256) == (
        version.set_id,
        1,
        version.sha256,
    )
    assert saved.recipe["plot"] == TDP
    assert saved.recipe["model_name"] == MODEL
    assert saved.recipe["series"] == [
        {"label": "s0", "of": None, "include_stale": False, "color": None}
    ]
    assert saved.created_utc == WHEN
    assert saved.saved_by == ME
    assert saved.app_version
    # The default footer of the figure (#946), which names the set and its version.
    assert saved.footer.startswith("The plot shows apparent E. ")
    assert f"{version.definition.name}, version 1" in saved.footer
    assert saved.footer.endswith(f"Tether {saved.app_version}.")
    parameters = json.loads((tmp_path / "out" / "fig.provenance.json").read_bytes())["parameters"]
    assert parameters["footer"] == {"default": saved.footer, "shown": saved.footer}
    assert saved.stale is None

    files = _files(tmp_path / "out")
    listed = [*saved.figures.values(), *saved.tables.values(), saved.provenance]
    assert {f.file for f in listed} == set(files)
    assert set(saved.figures) == {"pdf", "svg", "png"}
    for f in listed:
        assert (f.size, f.sha256) == (len(files[f.file]), hashlib.sha256(files[f.file]).hexdigest())
    for name, f in saved.tables.items():
        assert saved.table(name).encode() == files[f.file]
    assert {p.name for p in out.files.paths.values()} == {f.file for f in saved.figures.values()}
    assert out.files.provenance_path.is_file()
    stamp = json.loads(files["fig.provenance.json"])["parameters"]["selection"]
    assert (stamp["analysis_set"], stamp["version"]) == (version.set_id, 1)
    with h5py.File(project.path, "r") as f:
        assert int(f.attrs["schema_version"]) == SCHEMA_VERSION


@pytest.mark.parametrize("shown", ["", "Wild type at 25 °C."])
def test_a_snapshot_keeps_the_default_footer_that_the_figure_does_not_show(
    owner, tmp_path, shown
) -> None:
    project, keys = owner
    version = _frozen(project, _definition(keys))
    composition = _composition(project, version, settings={"footer": shown})
    saved = _export(project, composition, tmp_path / "out").snapshot
    assert saved.footer.startswith("The plot shows apparent E. ")
    assert saved.recipe["settings"]["footer"] == saved.settings["footer"] == shown
    read = snap.read_result_snapshot(project.path, 1)
    assert (read.footer, read.settings["footer"]) == (saved.footer, shown)


def test_an_export_records_that_rejected_molecules_are_drawn(owner, tmp_path) -> None:
    # A frozen version holds no rejected molecule (#1894), so the result is the same one.
    project, keys = owner
    reject(project.path, keys[0])
    version = _frozen(project, _definition(keys))
    saved = []
    for include in (False, True):
        folder = tmp_path / str(include)
        composition = _composition(project, version, include_rejected=include)
        saved.append(_export(project, composition, folder).snapshot)
        stamp = json.loads((folder / "fig.provenance.json").read_bytes())["parameters"]
        assert stamp.get("include_rejected", False) is include
    assert saved[0].series == saved[1].series
    assert saved[0].snapshot_id == saved[1].snapshot_id


def test_the_lineage_gives_the_trace_ids_the_windows_and_the_fit(owner, tmp_path) -> None:
    project, keys = owner
    _edit(project.path, "molecules", analysis_window=[(0, 0), (1, 7)])
    version = _frozen(project, _definition(keys))
    # The window of the second molecule is not the one it was fitted on, so its fit is stale.
    composition = _composition(project, version, plot=TDP, model_name=MODEL)
    saved = _export(project, composition, tmp_path / "out").snapshot

    drawn = [m for m in version.molecules if m.molecule_key != keys[1]]
    assert saved.analysis_set().sha256 == version.sha256
    assert saved.molecules() == tuple(drawn)
    assert saved.series[0].molecule_ids == tuple(sorted(m.molecule_id for m in drawn))
    (fit,) = saved.fits
    assert (fit.project, fit.model_name, fit.nstates) == (OWNER, MODEL, 2)
    assert fit == snap.read_drawn_fit(project.path, MODEL)
    with h5py.File(project.path, "r") as f:
        group = f["idealization"][MODEL]
        pairs = zip(group["molecule_id"][()], group["input_hash"][()], strict=True)
        text = json.dumps(sorted([i.decode(), h.decode()] for i, h in pairs), separators=(",", ":"))
    assert fit.inputs_sha256 == hashlib.sha256(text.encode()).hexdigest()
    recorded = {
        (r.upstream_node, r.upstream_instance): r.identity
        for r in jobs.read_recorded_inputs(project.path)
        if (r.node, r.instance) == ("result_snapshot", saved.instance)
    }
    assert recorded == {
        ("analysis_set_version", version.instance): version.identity,
        ("fit", MODEL): fit.sha256,
    }

    include = replace(composition, series=(PlotSeries("s0", version, include_stale=True),))
    assert _export(project, include, tmp_path / "out").snapshot.molecules() == version.molecules


def test_a_figure_of_the_series_of_a_version_names_each_one(owner, tmp_path) -> None:
    project, keys = owner
    _edit(project.path, "molecules", condition_id=["a", "a", "b", "b"])
    version = _frozen(project, _definition(keys))
    composition = _composition(project, *version.series())
    saved = _export(project, composition, tmp_path / "out").snapshot
    ids = [m.molecule_id for m in version.molecules]
    assert [set(s.molecule_ids) for s in saved.series] == [set(ids[:2]), set(ids[2:])]
    assert [s["of"] for s in saved.recipe["series"]] == ["a", "b"]
    assert saved.fits == ()


def test_the_lineage_of_a_corrected_figure_gives_the_correction_version(tmp_path) -> None:
    project = corrected_review_project(tmp_path)
    try:
        finish_review(project, ME)
        with h5py.File(project.path, "r") as f:
            keys = [k.decode() for k in f["molecules"][TABLE]["molecule_key"]]
        version = _frozen(project, _definition(keys, mode=AnalysisMode.CORRECTED))
        with pytest.raises(RequestRefused, match="corrected E, and the composition draws apparent"):
            _export(project, _composition(project, version), tmp_path / "out")
        # A plot that draws only apparent E is refused too: it cannot be drawn in the set's E.
        for plot in ("population_time_signal_histogram2d", "population_model_gaussian_overlay"):
            with pytest.raises(RequestRefused, match="analyzed in corrected E"):
                _export(project, _composition(project, version, plot=plot), tmp_path / "out")
        assert _files(tmp_path / "out") == {}
        composition = _composition(project, version, efficiency="corrected")
        saved = _export(project, composition, tmp_path / "out").snapshot
        assert saved.recipe["efficiency"] == "corrected"
        assert saved.analysis_set().projects[OWNER]["correction_version"] == 1
        assert saved.molecules()
    finally:
        project.release_lock()


def test_a_figure_of_a_linked_project_names_its_project(owner, tmp_path) -> None:
    project, keys = owner
    other, theirs = _store(tmp_path / "day2", "two")
    ref = sets.link_project(project, other.path)
    members = {OWNER: tuple(keys), ref: tuple(theirs)}
    version = _frozen(project, _definition(keys, members=members))
    before = other.path.read_bytes()
    composition = _composition(other, version, plot=TDP, model_name=MODEL)
    saved = _export(project, composition, tmp_path / "out").snapshot

    assert saved.recipe["project"] == ref
    assert saved.fits[0].instance == f"{ref}/{MODEL}"
    assert {m.project for m in saved.molecules()} == {ref}
    assert other.path.read_bytes() == before
    mine = replace(composition, project_path=str(project.path))
    assert _export(project, mine, tmp_path / "out").snapshot.snapshot_id != saved.snapshot_id


# --- the molecules in other projects (#2623) ----------------------------------------------------


def _linked(project: Project, keys: list[str], folder: Path, **changes):
    """Freeze a set with 4 molecules of ``project`` and 4 of a linked one."""
    other, theirs = _store(folder / "day2", "two")
    ref = sets.link_project(project, other.path)
    members = {OWNER: tuple(keys), ref: tuple(theirs)}
    return other, _frozen(project, _definition(keys, members=members, **changes))


def _provenance(folder: Path) -> list[dict]:
    text = (folder / "fig.provenance.json").read_bytes()
    return json.loads(text)["parameters"]["series"]


def test_a_figure_says_how_many_molecules_are_in_other_projects(owner, tmp_path) -> None:
    project, keys = owner
    _edit(project.path, "molecules", condition_id=["a", "a", "a", "b"], analysis_window=[(1, 7)])
    other, version = _linked(project, keys, tmp_path)
    b = next(s for s in version.series() if s.label.startswith("b"))
    composition = _composition(project, version, b, plot=TDP, model_name=MODEL)
    out = _export(project, composition, tmp_path / "out")

    # The fit of the first molecule is stale. It is left out too, but the number is not of it.
    assert [len(m.molecule_ids) for m in out.outcome.molecules] == [3, 1]
    assert [m.elsewhere for m in out.outcome.molecules] == [4, 0]
    assert [r["molecules_in_other_projects"] for r in _provenance(tmp_path / "out")] == [4, 0]
    assert "in other projects are not drawn (s0: 4 molecules)." in out.outcome.footer
    said = (
        "The series 's0' leaves out 4 molecules of the analysis set, because they are in other "
        "projects and a figure reads one project."
    )
    assert out.outcome.warnings == (said,)
    assert out.snapshot.footer == out.outcome.footer
    assert out.snapshot.elsewhere() == (4, 0)

    theirs = _export(project, _composition(other, version), tmp_path / "theirs")
    assert "4 molecules of the analysis set are in other projects" in theirs.snapshot.footer
    assert theirs.snapshot.elsewhere() == (4,)


def test_a_group_of_two_projects_counts_the_molecules_of_the_other_one(owner, tmp_path) -> None:
    project, keys = owner
    other, theirs = _store(tmp_path / "day2", "two")
    ref = sets.link_project(project, other.path)
    with h5py.File(project.path, "r") as f:
        condition = f["molecules"][TABLE]["condition_id"][0].decode()
    definition = _definition(
        keys,
        members={OWNER: tuple(keys), ref: tuple(theirs[:2])},
        groups={"both": ((OWNER, condition), (ref, condition))},
    )
    (both,) = _frozen(project, definition).series()
    saved = _export(project, _composition(project, both), tmp_path / "out").snapshot
    assert saved.recipe["series"][0]["of"] == "both"
    assert (len(saved.series[0].molecule_ids), saved.elsewhere()) == (4, (2,))
    assert "2 molecules of the analysis set are in other projects" in saved.footer


def test_two_series_with_one_label_have_their_own_numbers(
    owner, tmp_path, capsys, monkeypatch
) -> None:
    _as_before_2632(monkeypatch)
    project, keys = owner
    _edit(project.path, "molecules", condition_id=["a", "a", "b", "b"])
    other, theirs = _store(tmp_path / "day2", "two")
    _edit(other.path, "molecules", condition_id=["b"] * 4)
    ref = sets.link_project(project, other.path)
    # The group has the label that the condition ``a`` of the owner has with no group.
    definition = _definition(
        keys,
        members={OWNER: tuple(keys), ref: tuple(theirs)},
        groups={f"a / {OWNER}": ((OWNER, "b"), (ref, "b"))},
    )
    condition, group = _frozen(project, definition).series()
    assert condition.label == group.label
    for series, counts in (((condition, group), (0, 4)), ((group, condition), (4, 0))):
        out = _export(project, _composition(project, *series), tmp_path / "out")
        assert tuple(m.elsewhere for m in out.outcome.molecules) == counts
        assert out.snapshot.elsewhere() == counts

    # With each fit stale, the figure reads no molecule that tells which of the two it was.
    _edit(project.path, "molecules", analysis_window=[(1, 7)] * 4)
    again = sets.freeze_analysis_set(project, group.version.set_id, ME)
    for series, count in zip(again.series(), (0, 4), strict=True):
        composition = _composition(project, series, plot=TDP, model_name=MODEL)
        out = _export(project, composition, tmp_path / "out")
        assert out.outcome.molecules[0].molecule_ids == ()
        assert out.outcome.molecules[0].elsewhere == count
        assert out.snapshot.elsewhere() == (None,)
    shown = [str(project.path), str(out.snapshot.version)]
    assert main(["results", "show", *shown]) == 0
    said = "The number of molecules of the series 's0' in other projects is not known, because two"
    assert said in capsys.readouterr().out
    assert main(["results", "show", *shown, "--json"]) == 0
    document = json.loads(capsys.readouterr().out)
    assert document["molecules_in_other_projects"] == [{"series": "s0", "count": None}]


def test_a_figure_of_a_set_in_one_project_has_the_footer_it_had(owner, tmp_path) -> None:
    project, keys = owner
    reject(project.path, keys[0])
    out = _export(
        project, _composition(project, _frozen(project, _definition(keys))), tmp_path / "out"
    )
    assert out.outcome.footer == (
        "The plot shows apparent E. Technical replicates only: 1 movie, 3 molecules. No error "
        "bars or intervals are drawn. Analysis set: WT, version 1. "
        f"Tether {out.snapshot.app_version}."
    )
    assert out.outcome.warnings == ()
    assert _provenance(tmp_path / "out")[0]["molecules_in_other_projects"] == 0
    assert out.snapshot.elsewhere() == (0,)
    plain = compose_plot(project.path, E_PLOT, [PlotSeries("s0", None)])
    assert plain.molecules[0].elsewhere is None
    assert "molecules_in_other_projects" not in plain.export_parameters()["series"][0]


def test_a_series_with_no_molecule_in_the_project_is_refused(owner, tmp_path) -> None:
    project, keys = owner
    other, version = _linked(project, keys, tmp_path)
    mine, theirs = version.series()
    # The other series is whole, and a plot of times would else name the frame times.
    for plot in (E_PLOT, "population_dwell_times"):
        composition = _composition(project, mine, theirs, plot=plot, model_name=MODEL)
        said = r"cannot be drawn for 's1': its molecules are in other projects, not in one\.tether"
        with pytest.raises(CommandFailed, match=said):
            _export(project, composition, tmp_path / "out")
    assert _files(tmp_path / "out") == {}
    assert snap.read_result_snapshots(project.path) == []

    moved = tmp_path / "moved.tether"
    other.path.rename(moved)
    outcome = compose_plot(moved, E_PLOT, [PlotSeries("s1", theirs)])
    assert outcome.figure is None
    assert "link the project again" in outcome.missing


# --- versions and the stale mark ----------------------------------------------------------------


def test_a_new_export_makes_a_new_version_and_changes_no_snapshot(owner, tmp_path) -> None:
    project, keys = owner
    version = _frozen(project, _definition(keys))
    composition = _composition(project, version)
    first = _export(project, composition, tmp_path / "out").snapshot
    other = _export(project, _composition(project, version, plot=TDP, model_name=MODEL), tmp_path)
    again = _export(project, composition, tmp_path / "out").snapshot

    assert [first.version, other.snapshot.version, again.version] == [1, 2, 3]
    assert first.snapshot_id == again.snapshot_id != other.snapshot.snapshot_id
    assert snap.read_result_snapshot(project.path, 1) == first
    with pytest.raises(KeyError, match="no result snapshot 4"):
        snap.read_result_snapshot(project.path, 4)


def test_a_change_of_the_membership_marks_the_snapshot_and_it_stays_readable(
    owner, tmp_path
) -> None:
    project, keys = owner
    old = _frozen(project, _definition(keys))
    plots = [
        _composition(project, old),
        _composition(project, old, plot="population_cross_correlation"),
    ]
    first, second = (_export(project, p, tmp_path / "out").snapshot for p in plots)
    sets.save_analysis_set(project, _definition(keys[1:]), ME, set_id=old.set_id)
    new = sets.freeze_analysis_set(project, old.set_id, ME)

    stale = snap.read_result_snapshots(project.path)
    assert [(s.stale.edge, s.stale.instance) for s in stale] == [
        (24, first.instance),
        (24, second.instance),
    ]
    assert [replace(s, stale=None) for s in stale] == [first, second]
    assert stale[0].molecules() == old.molecules
    assert stale[0].table("data") == first.table("data")

    def listed() -> list[str]:
        return [s.item for s in rd.read_project_readiness(project.path).stale]

    # A figure that is made again replaces its own stale snapshot, and no other one.
    renewed = replace(plots[0], series=(PlotSeries("s0", new),))
    assert _export(project, renewed, tmp_path / "out").snapshot.stale is None
    assert listed() == [f"Result snapshot {second.instance}"]

    # A figure of the old version is stale from the start, so it replaces nothing.
    assert _export(project, plots[1], tmp_path / "out").snapshot.stale.edge == 24
    assert f"Result snapshot {second.instance}" in listed()


def _refit(project: Project, *, guard=None, overwrite: bool = True, **changes) -> None:
    """Write the stored model again under its name, with ``changes``, as a fit does."""
    old = dict(vars(fits.read_idealization(project, MODEL)))
    old["selected_by"] = old.pop("nstates_selected_by")
    fits.write_idealization_model(
        project.path, dtype="FRET", overwrite=overwrite, write_guard=guard, **(old | changes)
    )


def _tdp_snapshot(project: Project, keys: list[str], folder: Path) -> snap.ResultSnapshot:
    version = _frozen(project, _definition(keys))
    composition = _composition(project, version, plot=TDP, model_name=MODEL)
    return _export(project, composition, folder).snapshot


@pytest.mark.parametrize("guarded", [False, True])
def test_a_new_fit_with_the_same_name_marks_the_snapshot_and_it_stays_readable(
    owner, tmp_path, guarded
) -> None:
    project, keys = owner
    version = _frozen(project, _definition(keys))
    drawn = _export(
        project, _composition(project, version, plot=TDP, model_name=MODEL), tmp_path / "out"
    ).snapshot
    no_fit = _export(project, _composition(project, version), tmp_path / "out").snapshot
    _refit(project, guard=project._assert_writable if guarded else None, model_type="another")

    marked, unmarked = snap.read_result_snapshots(project.path)
    assert (marked.stale.edge, marked.stale.upstream_instance) == (25, MODEL)
    assert replace(marked, stale=None) == drawn
    assert marked.table("data") == drawn.table("data")
    assert unmarked == no_fit
    assert fits.read_idealization(project, MODEL).model_type == "another"


@pytest.mark.parametrize(
    "changes",
    [
        {"nstates": 3},
        {"selected_by": "imported"},
        {"intensity_quantity": "raw"},
        {"input_hashes": ["a", "b", "c", "d"]},
    ],
    ids=lambda c: next(iter(c)),
)
def test_each_part_of_the_identity_of_a_fit_marks_the_snapshot(owner, tmp_path, changes) -> None:
    project, keys = owner
    old = _tdp_snapshot(project, keys, tmp_path / "out")
    _refit(project, **changes)
    assert snap.read_drawn_fit(project.path, MODEL).sha256 != old.fits[0].sha256
    assert snap.read_result_snapshot(project.path, 1).stale.edge == 25


def test_a_fit_with_the_same_identity_marks_nothing(owner, tmp_path) -> None:
    project, keys = owner
    old = _tdp_snapshot(project, keys, tmp_path / "out")
    _refit(project, created_utc="2027-01-01T00:00:00+00:00", app_version="later", elbo=2.0)
    now = snap.read_drawn_fit(project.path, MODEL)
    assert (now.sha256, now.app_version) == (old.fits[0].sha256, "later")
    assert snap.read_result_snapshots(project.path) == [old]


def test_a_refit_that_is_refused_or_not_published_marks_nothing(owner, tmp_path) -> None:
    project, keys = owner
    old = _tdp_snapshot(project, keys, tmp_path / "out")
    fit = snap.read_drawn_fit(project.path, MODEL)
    with pytest.raises(FileExistsError, match="already exists"):
        _refit(project, overwrite=False, model_type="another")

    def lost_when_the_copy_is_complete() -> None:
        for copy in project.path.parent.glob(".*.idealization.tmp"):
            with h5py.File(copy, "r") as f:
                if f["idealization"][MODEL].attrs["type"] == "another":
                    assert jobs.read_stale_marks(copy)
                    raise RuntimeError("the lock was lost")

    with pytest.raises(RuntimeError, match="the lock was lost"):
        _refit(project, guard=lost_when_the_copy_is_complete, model_type="another")
    assert snap.read_result_snapshots(project.path) == [old]
    assert snap.read_drawn_fit(project.path, MODEL) == fit


def test_a_stop_of_a_refit_in_place_leaves_the_mark_and_the_old_model(
    owner, tmp_path, monkeypatch
) -> None:
    project, keys = owner
    old = _tdp_snapshot(project, keys, tmp_path / "out")

    def stop(*_args) -> None:
        raise KeyboardInterrupt

    monkeypatch.setattr(fits, "_fill_model_group", stop)
    with pytest.raises(KeyboardInterrupt):
        _refit(project, model_type="another")
    assert snap.read_drawn_fit(project.path, MODEL) == old.fits[0]
    assert snap.read_result_snapshot(project.path, 1).stale.edge == 25


def test_a_fit_that_is_replaced_after_the_figure_was_drawn_marks_the_new_snapshot(
    owner, tmp_path, monkeypatch
) -> None:
    project, keys = owner
    save = service.save_result_snapshot

    def refit_then_save(*args, **kwargs):
        _refit(project, model_type="another")
        return save(*args, **kwargs)

    monkeypatch.setattr(service, "save_result_snapshot", refit_then_save)
    assert _tdp_snapshot(project, keys, tmp_path / "out").stale.edge == 25


def test_a_new_fit_in_a_linked_project_sets_no_mark(owner, tmp_path) -> None:
    project, keys = owner
    other, theirs = _store(tmp_path / "day2", "two")
    ref = sets.link_project(project, other.path)
    members = {OWNER: tuple(keys), ref: tuple(theirs)}
    version = _frozen(project, _definition(keys, members=members))
    composition = _composition(other, version, plot=TDP, model_name=MODEL)
    old = _export(project, composition, tmp_path / "out").snapshot
    assert old.fits[0].instance == f"{ref}/{MODEL}"
    # The writer of the linked project cannot write to the owner: docs/reference/exports.md.
    _refit(other, model_type="another")
    # A fit of the owner with the same name is another fit, so it marks nothing either.
    _refit(project, model_type="another")
    assert snap.read_result_snapshots(project.path) == [old]


def test_a_snapshot_that_was_changed_by_hand_is_refused(owner, tmp_path) -> None:
    project, keys = owner
    version = _frozen(project, _definition(keys))
    saved = _export(project, _composition(project, version), tmp_path / "out").snapshot
    with h5py.File(project.path, "r+") as f:
        table = f["settings"]["result_snapshot_tables"]["v1"]["data"]
        table[0] = table[0] + 1
    with pytest.raises(ValueError, match="'data' of result snapshot 1 does not match"):
        saved.table("data")
    with h5py.File(project.path, "r+") as f:
        rows = f["settings"]["result_snapshots"]
        row = rows[0]
        row["document"] = row["document"].replace(b'"footer":"', b'"footer":"x')
        rows[0] = row
    with pytest.raises(ValueError, match="result snapshot 1 does not match its SHA-256"):
        snap.read_result_snapshots(project.path)


# --- what is refused, and nothing half written --------------------------------------------------


def test_a_composition_that_no_version_describes_is_refused(owner, tmp_path) -> None:
    project, keys = owner
    version = _frozen(project, _definition(keys))
    other, _ = _store(tmp_path / "day2", "two")
    saved = sets.save_analysis_set(project, _definition(keys[1:]), ME, set_id=version.set_id)
    later = sets.freeze_analysis_set(project, saved.set_id, ME)
    chosen = SavedSelection("chosen", str(project.path), tuple(keys))
    refused = {
        "is not from a frozen version": _composition(project, version, chosen),
        "and draw that version": _composition(project, None),
        "this composition has 2": _composition(project, version, later),
        "this composition has 0": _composition(project),
        "is not a project of the analysis-set version": _composition(other, version),
        "analyzed in apparent E, and the composition draws corrected E": _composition(
            project, version, efficiency="corrected"
        ),
    }
    for message, composition in refused.items():
        with pytest.raises(RequestRefused, match=message):
            _export(project, composition, tmp_path / "out")
    with pytest.raises(RequestRefused, match=r"stored in one\.tether, not in two\.tether"):
        _export(other, _composition(project, version), tmp_path / "out")
    assert _files(tmp_path / "out") == {}
    assert snap.read_result_snapshots(project.path) == []


def test_a_figure_that_cannot_be_drawn_writes_nothing(owner, tmp_path) -> None:
    project, keys = owner
    version = _frozen(project, _definition(keys))
    with pytest.raises(CommandFailed, match="'none', which this project does not have"):
        _export(
            project, _composition(project, version, plot=TDP, model_name="none"), tmp_path / "out"
        )
    reject(project.path, keys[0], labeler="A. Curator")
    with pytest.raises(CommandFailed, match="Freeze a new version of the set"):
        _export(project, _composition(project, version), tmp_path / "out")
    assert _files(tmp_path / "out") == {}
    assert snap.read_result_snapshots(project.path) == []


def test_a_fit_that_changes_during_the_export_is_refused(owner, tmp_path, monkeypatch) -> None:
    project, keys = owner
    version = _frozen(project, _definition(keys))
    compose = service.compose_plot

    def refit_then_compose(*args, **kwargs):
        outcome = compose(*args, **kwargs)
        with h5py.File(project.path, "r+") as f:
            f["idealization"][MODEL].attrs["created_utc"] = "later"
        return outcome

    monkeypatch.setattr(service, "compose_plot", refit_then_compose)
    with pytest.raises(CommandFailed, match=r"one\.tether changed while the figure was drawn"):
        _export(
            project, _composition(project, version, plot=TDP, model_name=MODEL), tmp_path / "out"
        )
    assert _files(tmp_path / "out") == {}


@pytest.mark.parametrize("restored", [False, True])
def test_a_linked_project_that_changes_after_its_check_is_refused(
    owner, tmp_path, monkeypatch, restored
) -> None:
    project, keys = owner
    other, theirs = _store(tmp_path / "day2", "two")
    ref = sets.link_project(project, other.path)
    members = {OWNER: tuple(keys), ref: tuple(theirs)}
    version = _frozen(project, _definition(keys, members=members))
    with h5py.File(other.path, "r") as f:
        windows = f["molecules"][TABLE]["analysis_window"].tolist()
    check = sets.AnalysisSetVersion._keys_in
    compose = service.compose_plot
    drawing = []

    def another_program_writes(value) -> None:
        # The lock of the owner does not stop a writer of the linked project.
        _edit(other.path, "molecules", analysis_window=value)

    def check_then_change(self, *args):
        found = check(self, *args)
        if drawing:
            another_program_writes([(1, 7)] * len(windows))
        return found

    def compose_and_restore(*args, **kwargs):
        drawing.append(True)
        outcome = compose(*args, **kwargs)
        drawing.clear()
        if restored:
            another_program_writes([tuple(w) for w in windows])
        return outcome

    monkeypatch.setattr(sets.AnalysisSetVersion, "_keys_in", check_then_change)
    monkeypatch.setattr(service, "compose_plot", compose_and_restore)
    with pytest.raises(CommandFailed, match=r"two\.tether changed while the figure was drawn"):
        _export(project, _composition(other, version), tmp_path / "out")
    assert _files(tmp_path / "out") == {}
    assert snap.read_result_snapshots(project.path) == []


def test_a_snapshot_that_is_not_stored_puts_the_old_files_back(owner, tmp_path) -> None:
    project, keys = owner
    version = _frozen(project, _definition(keys))
    composition = _composition(project, version)
    _export(project, composition, tmp_path / "out")
    files, store = _files(tmp_path / "out"), project.path.read_bytes()

    def lost() -> None:
        raise lock.LockedError(None, path=project.lock_path)

    with pytest.raises(lock.LockedError):
        _export(
            project,
            composition,
            tmp_path / "out",
            formats=("svg", "png"),
            created_utc="2027-01-01T00:00:00+00:00",
            write_guard=lost,
        )
    assert _files(tmp_path / "out") == files
    assert project.path.read_bytes() == store


def test_a_second_export_to_the_same_names_waits_for_the_snapshot(
    owner, tmp_path, monkeypatch
) -> None:
    project, keys = owner
    version = _frozen(project, _definition(keys))
    other, theirs = _store(tmp_path / "day2", "two")
    other.acquire_lock()
    later = _frozen(other, _definition(theirs))
    save = service.save_result_snapshot

    def save_while_another_export_runs(owner_project, *args, **kwargs):
        if owner_project is project:
            with pytest.raises(TimeoutError):
                _export(other, _composition(other, later), tmp_path / "out")
        return save(owner_project, *args, **kwargs)

    monkeypatch.setattr(service, "save_result_snapshot", save_while_another_export_runs)
    monkeypatch.setattr(lock, "_GUARD_ACQUIRE_TIMEOUT_S", 0.05)
    try:
        saved = _export(project, _composition(project, version), tmp_path / "out").snapshot
        assert snap.read_result_snapshots(other.path) == []
    finally:
        other.release_lock()
    files = _files(tmp_path / "out")
    for f in (*saved.figures.values(), *saved.tables.values(), saved.provenance):
        assert f.sha256 == hashlib.sha256(files[f.file]).hexdigest()


def test_an_export_needs_the_lock_of_the_owner(tmp_path) -> None:
    project, keys = _store(tmp_path, "one")
    with project.write_lock():
        version = _frozen(project, _definition(keys))
    with pytest.raises(lock.LockedError):
        _export(project, _composition(project, version), tmp_path / "out")
    assert _files(tmp_path / "out") == {}


# --- sharing and the module ---------------------------------------------------------------------


def test_a_copy_for_sharing_keeps_the_snapshot_and_no_name_or_folder(owner, tmp_path) -> None:
    project, keys = owner
    version = _frozen(project, _definition(keys))
    saved = _export(project, _composition(project, version), tmp_path / "private name").snapshot
    out = tmp_path / "share.tether"
    export_subset_tether(project, out, molecule_keys=keys, curator_alias="curator")
    data = out.read_bytes()
    assert b"private name" not in data
    assert ME.name.encode() not in data
    (copy,) = snap.read_result_snapshots(out)
    assert (saved.saved_by.name, copy.saved_by.name) == (ME.name, "curator-1")
    assert copy.sha256 == saved.sha256
    assert copy.table("data") == saved.table("data")


@pytest.mark.parametrize("alias", [None, "curator"])
def test_a_copy_of_some_molecules_leaves_out_the_tables_of_the_others(
    owner, tmp_path, alias
) -> None:
    project, keys = owner
    other, theirs = _store(tmp_path / "day2", "two")
    ref = sets.link_project(project, other.path)
    whole = _frozen(project, _definition(keys, members={OWNER: tuple(keys), ref: tuple(theirs)}))
    part = _frozen(project, _definition(keys[:2], name="part"))
    saved = [
        _export(project, _composition(project, whole), tmp_path / "out").snapshot,
        _export(project, _composition(project, part), tmp_path / "out").snapshot,
        _export(project, _composition(other, whole), tmp_path / "out").snapshot,
    ]
    out = tmp_path / "share.tether"
    export_subset_tether(project, out, molecule_keys=keys[:2], curator_alias=alias)

    with h5py.File(out, "r") as f, h5py.File(project.path, "r") as src:
        assert list(f["settings"]["result_snapshot_tables"]) == ["v2"]
        assert set(f["settings"]) == set(src["settings"])
        assert dict(f["settings"].attrs) == dict(src["settings"].attrs)
    # Each snapshot is still there, and it says what a reader cannot get from this copy.
    copies = snap.read_result_snapshots(out)
    assert [c.sha256 for c in copies] == [s.sha256 for s in saved]
    assert copies[1].table("data") == saved[1].table("data")
    for copy in (copies[0], copies[2]):
        with pytest.raises(KeyError, match="has molecules that this copy of the project does not"):
            copy.table("data")

    # The next result of the copy does not take the number of one that has no tables here.
    shared = Project.open(out)
    with shared.write_lock():
        mine = _frozen(shared, _definition(keys[:2], name="mine"))
        new = _export(shared, _composition(shared, mine), tmp_path / "out").snapshot
    assert (new.version, bool(new.table("data"))) == (4, True)


def test_a_copy_leaves_out_the_tables_of_a_snapshot_it_cannot_trust(owner, tmp_path) -> None:
    project, keys = owner
    version = _frozen(project, _definition(keys))
    _export(project, _composition(project, version), tmp_path / "out")
    with h5py.File(project.path, "r+") as f:
        rows = f["settings"]["result_snapshots"]
        row = rows[0]
        row["document"] = row["document"].replace(b'"footer":"', b'"footer":"x')
        rows[0] = row
    out = tmp_path / "share.tether"
    export_subset_tether(project, out, molecule_keys=keys)
    with h5py.File(out, "r") as f:
        assert list(f["settings"]["result_snapshot_tables"]) == []


def test_the_modules_import_no_qt_and_no_matplotlib() -> None:
    code = (
        "import sys; import tether.services.snapshots; "
        "print([m for m in ('PySide6', 'pyqtgraph', 'napari', 'matplotlib') if m in sys.modules])"
    )
    done = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=True)
    assert done.stdout.strip() == "[]"
