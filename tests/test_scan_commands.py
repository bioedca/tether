# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""``tether scan list``, ``report`` and ``select``: the active fit from the command line (#944).

Locks the acceptance criterion that the commands obey the approval rule of ADR-0102. The fits
come from the stand-in sidecar of ``tests/test_scan.py``: two states have the best score.
"""

from __future__ import annotations

import dataclasses
import errno
import io
import json
from pathlib import Path

import pytest

h5py = pytest.importorskip("h5py")
np = pytest.importorskip("numpy")

from test_cli_deposit import _split_as_the_shell_does  # noqa: E402, PLC2701
from test_scan import _bytes, _locked, _request, frozen, sidecar  # noqa: E402, F401, PLC2701
from test_scan_active import conditions, scanned  # noqa: E402, F401
from tether.analysis.capabilities import NO_PARITY_EVIDENCE  # noqa: E402
from tether.cli import EXIT_APPROVAL_NEEDED, main  # noqa: E402
from tether.project import Project, approvals  # noqa: E402
from tether.project.scan_active import read_active_fits  # noqa: E402
from tether.services import scan as service  # noqa: E402
from tether.services import scan_compare as compare  # noqa: E402
from tether.services import scan_report as drawn  # noqa: E402

_BEST = {
    "step": "fit.select",
    "rule": "best-score",
    "family": "vbconhmm",
    "score": "ELBO",
    "otherwise": "stop",
}


def _json(capsys, *argv: str) -> dict:
    capsys.readouterr()
    assert main([*argv, "--json"]) == 0
    return json.loads(capsys.readouterr().out)


def _active(path: Path) -> list[str]:
    return [fit.candidate for fit in read_active_fits(path).values()]


def _recipe(path: Path, part: str = "", policy: dict | None = None) -> Path:
    fields = {"project": path.name, "analysis_set": "WT", "report": "fits.json", "condition": part}
    steps = [
        {"command": "scan select", "version": 1, "fields": fields},
        {"command": "scan list", "version": 1, "fields": {"project": path.name}},
    ]
    if policy:
        steps[0]["policy"] = policy
    file = path.with_name("recipe.json")
    file.write_text(json.dumps({"format": "tether-recipe", "version": 1, "steps": steps}))
    return file


def test_list_gives_each_candidate_its_rank_and_writes_nothing(scanned, capsys) -> None:  # noqa: F811
    path, version = scanned
    before = _bytes(path)
    fits = _json(capsys, "scan", "list", str(path))["fits"]
    assert [(f["name"], f["nstates"], f["rank"]) for f in fits] == [
        ("all_vbconhmm_K1", 1, 3),
        ("all_vbconhmm_K2", 2, 1),
        ("all_vbconhmm_K3", 3, 2),
    ]
    assert {(f["analysis_set"], f["set_id"], f["version"]) for f in fits} == {
        ("WT", version.set_id, 1)
    }
    assert main(["scan", "list", str(path), "WT"]) == 0
    out = capsys.readouterr().out
    lines = out.splitlines()
    assert lines[0] == "WT, version 1: 3 candidate(s)"
    assert lines[1] == "  whole version, vbconhmm (ELBO), clip -1 to 2"
    assert "    all_vbconhmm_K2: 2 states, " in out
    assert "ACTIVE" not in out
    assert main(["scan", "list", str(path), "no"]) == 2
    assert "tether scan list: no analysis set 'no'" in capsys.readouterr().err
    assert _bytes(path) == before


def test_a_lone_retried_fit_shows_its_own_data_and_that_it_is_stale(
    frozen,  # noqa: F811
    sidecar,  # noqa: F811
    capsys,
) -> None:
    path, _ = frozen
    sidecar.broken = {3}
    service.run(_request(path))
    with h5py.File(path, "r+") as f:
        f["traces"]["donor_corrected"][0] *= 0.5
    sidecar.broken = set()
    assert service.retry(service.ScanRetryRequest(project=str(path))).failed == ()
    capsys.readouterr()
    assert main(["scan", "list", str(path)]) == 0
    lines = capsys.readouterr().out.splitlines()
    heads = [line for line in lines if line.startswith("  whole version, ")]
    assert len(heads) == len(set(heads)) == 2
    assert all(", data " in head for head in heads)
    first = next(line for line in lines if "_K1:" in line)
    assert "stale: " in first


def test_select_makes_the_active_fit_with_its_evidence(scanned, tmp_path, capsys) -> None:  # noqa: F811
    path, _ = scanned
    report = tmp_path / "why.json"
    argv = ["scan", "select", str(path), "WT", "all_vbconhmm_K3", "--report", str(report)]
    chosen = _json(capsys, *argv, "--by", "A. Curator")
    assert (chosen["active"], chosen["by"]) == ("all_vbconhmm_K3", "A. Curator")
    assert _active(path) == ["all_vbconhmm_K3"]
    assert json.loads(report.read_bytes())["selected"] == "all_vbconhmm_K3"
    (approval,) = approvals.read_approvals(path)
    assert (approval.step, approval.by, approval.actor) == ("fit.select", "person", "A. Curator")
    assert list(approval.report) == ["why.json", "why.png"]
    assert main(["scan", "list", str(path)]) == 0
    (line,) = [x for x in capsys.readouterr().out.splitlines() if x.endswith("ACTIVE")]
    assert "all_vbconhmm_K3" in line


def test_a_candidate_that_is_not_there_is_refused(scanned, tmp_path, capsys) -> None:  # noqa: F811
    path, _ = scanned
    before = _bytes(path)
    argv = ["scan", "select", str(path), "WT", "x", "--report", str(tmp_path / "r.json")]
    assert main(argv) == 2
    assert "'x' is not a candidate of this version" in capsys.readouterr().err
    assert _bytes(path) == before
    assert not (tmp_path / "r.json").exists()


def test_the_report_selects_nothing_and_replaces_no_file(conditions, tmp_path, capsys) -> None:  # noqa: F811
    path, _ = conditions
    before = _bytes(path)
    report = tmp_path / "fits.json"
    argv = ["scan", "report", str(path), "WT", "-o", str(report)]
    assert main(argv) == 2  # each condition was fitted separately
    assert "no scan candidate for its shared model" in capsys.readouterr().err
    label = _json(capsys, "scan", "list", str(path))["fits"][0]["condition_label"]
    for _ in range(2):  # the same comparison again is the same file
        written = _json(capsys, *argv, "--condition", label)
        assert written["report"] == str(report)
    assert sorted(p.name for p in tmp_path.glob("fits*")) == ["fits.json", "fits.png"]
    assert report.with_suffix(".png").read_bytes().startswith(b"\x89PNG")
    document = json.loads(report.read_bytes())
    assert document["selected"] is None
    assert [f["name"] for f in document["fits"]] == [f["name"] for f in written["fits"]]
    assert _bytes(path) == before
    for fit in document["fits"]:
        assert len(fit["sds"]) == len(fit["means"]) == fit["nstates"]
        assert fit["sd_source"]

    other = tmp_path / "other.json"
    other.write_text("{}")
    assert main([*argv[:-1], str(other), "--condition", label]) == 2
    assert other.read_text() == "{}"

    # An image that is there is not replaced either.
    (tmp_path / "third.png").write_bytes(b"mine")
    third = _json(capsys, *argv[:-1], str(tmp_path / "third.json"), "--condition", label)
    assert third["report"] == str(tmp_path / "third-2.json")
    assert (tmp_path / "third.png").read_bytes() == b"mine"
    assert (tmp_path / "third-2.png").is_file()


@pytest.mark.parametrize("name", ["fits.json", "fits.png"])
def test_a_report_that_could_not_be_written_leaves_no_file(
    scanned,  # noqa: F811
    tmp_path,
    capsys,
    monkeypatch,
    name,
) -> None:
    class FullDisk(io.BufferedWriter):
        def write(self, data) -> int:
            super().write(data[:8])
            raise OSError(errno.ENOSPC, "No space left on device")

    real = Path.open

    def open_on_a_full_disk(self, mode="r", *args, **kwargs):
        if self.name == name and mode == "xb":
            return FullDisk(real(self, mode, buffering=0))
        return real(self, mode, *args, **kwargs)

    path, _ = scanned
    argv = ["scan", "report", str(path), "WT", "-o", str(tmp_path / "fits.json")]
    with monkeypatch.context() as patch:
        patch.setattr(Path, "open", open_on_a_full_disk)
        assert main(argv) == 1
    err = capsys.readouterr().err
    assert "cannot write the report" in err
    assert "No space left on device" in err
    assert list(tmp_path.glob("fits*")) == []

    # So the next report gets the name that was asked for.
    assert main(argv) == 0
    assert sorted(p.name for p in tmp_path.glob("fits*")) == ["fits.json", "fits.png"]


@pytest.mark.parametrize("name", ["fits.json", "fits.png"])
def test_a_failed_report_keeps_the_file_of_another_process(
    scanned,  # noqa: F811
    tmp_path,
    capsys,
    monkeypatch,
    name,
) -> None:
    def another_process_is_faster(*_args) -> bytes:
        (tmp_path / name).write_bytes(b"theirs")
        return b"ours"

    monkeypatch.setattr(drawn, "report_png", another_process_is_faster)
    path, _ = scanned
    assert main(["scan", "report", str(path), "WT", "-o", str(tmp_path / "fits.json")]) == 1
    assert "cannot write the report" in capsys.readouterr().err
    assert {p.name: p.read_bytes() for p in tmp_path.glob("fits*")} == {name: b"theirs"}


@pytest.mark.parametrize("separate", [False, True])
def test_the_command_that_a_stopped_run_names_lets_it_go_on(request, separate, capsys) -> None:
    path, _ = request.getfixturevalue("conditions" if separate else "scanned")
    fits = _json(capsys, "scan", "list", str(path))["fits"]
    label = fits[0]["condition_label"] if separate else ""
    file = _recipe(path, label)
    assert main(["run", str(file)]) == EXIT_APPROVAL_NEEDED
    err = capsys.readouterr().err
    assert "tether approve" not in err
    lines = {k.strip(): v.strip() for k, _, v in (x.partition(": ") for x in err.splitlines())}
    names = lines["candidates"].split(", ")
    assert names == [f["name"] for f in fits if f["condition_label"] == fits[0]["condition_label"]]
    assert _active(path) == []

    program, *select = _split_as_the_shell_does(lines["select"])
    assert program == "tether"
    assert main([names[1] if word == "CANDIDATE" else word for word in select]) == 0
    assert _active(path) == [names[1]]
    program, *resume = _split_as_the_shell_does(lines["continue"])
    assert main(resume) == 0
    assert _active(path) == [names[1]]


def test_a_recipe_selects_with_its_policy_and_never_by_name(scanned) -> None:  # noqa: F811
    path, _ = scanned
    assert main(["run", str(_recipe(path, policy=_BEST))]) == 0
    assert _active(path) == ["all_vbconhmm_K2"]
    assert approvals.read_approvals(path)[-1].by == "policy"

    file = _recipe(path)
    recipe = json.loads(file.read_text())
    recipe["steps"][0]["fields"]["candidate"] = "all_vbconhmm_K1"
    file.write_text(json.dumps(recipe))
    assert main(["run", str(file)]) == 1
    assert _active(path) == ["all_vbconhmm_K2"]


# --- the figures of the report (#940) ------------------------------------------------------------


def _fits(path: Path) -> dict[str, compare.ComparedFit]:
    return {fit.name: fit for fit in compare.compare_fits(path)}


def test_the_histogram_has_the_frames_of_the_fit_only(conditions) -> None:  # noqa: F811
    path, _ = conditions
    fits = _fits(path)
    for name in ("A-construct_vbconhmm_K2", "B-construct_vbconhmm_K2"):
        states = fits[name].candidate.facts.states
        assert drawn.fitted_values(path, fits[name]).size == states.n_frames
    with h5py.File(path, "r+") as f:
        rows = f["molecules"]["table"][()]
        rows["analysis_window"][0] = [0, 3]
        f["molecules"]["table"][()] = rows
    stale = _fits(path)["A-construct_vbconhmm_K2"]
    with pytest.raises(ValueError, match="the fit is stale: this project: 1 of 3 molecule"):
        drawn.fitted_values(path, stale)
    ax = drawn.new_figure().add_subplot()
    drawn.draw_states(ax, stale, drawn.values_or_reason(path, stale))
    assert ax.texts[0].get_text().startswith("No histogram: the fit is stale")


def test_a_molecule_that_the_fit_left_out_is_not_in_the_histogram(frozen, sidecar, monkeypatch):  # noqa: F811
    path, _ = frozen

    def leave_out(smd_path, *, nstates, **options):
        """Leave out the first molecule with two states or more: its levels are NaN with two."""
        result = sidecar(smd_path, nstates=nstates, **options)
        if nstates == 1:
            return result
        levels = result.model.idealized.copy()
        if nstates == 2:
            levels[0] = np.nan
        model = dataclasses.replace(result.model, ran=result.model.ran[1:], idealized=levels)
        return dataclasses.replace(result, model=model)

    monkeypatch.setattr(service, "_runner", leave_out)
    service.run(_request(path))
    fits, known = _fits(path), {}
    for name, count in (("all_vbconhmm_K1", 4), ("all_vbconhmm_K2", 3)):
        states = fits[name].candidate.facts.states
        assert states.n_molecules == count
        # The values of one fit are not those of the other, also when earlier ones are known.
        assert drawn.fitted_values(path, fits[name], known).size == states.n_frames
    assert sorted(len(molecules) for molecules in known) == [3, 4]
    with pytest.raises(ValueError, match="took 3 of 4 molecules, and does not say which"):
        drawn.fitted_values(path, fits["all_vbconhmm_K3"])


def test_the_figures_name_each_state_by_its_level(frozen, sidecar) -> None:  # noqa: F811
    path, _ = frozen
    service.run(_request(path, families=("vbconhmm", "kmeans_vbhmm")))
    fits = _fits(path)
    fit = fits["all_vbconhmm_K2"]
    states = fit.candidate.facts.states
    level = f"E {states.means[0]:.2f} ± {states.sds[0]:.2f} ({100 * states.populations[0]:.0f} %)"
    assert drawn.state_texts(fit)[0] == level
    ax = drawn.new_figure().add_subplot()
    drawn.draw_states(ax, fit, drawn.fitted_values(path, fit))
    labels = [text.get_text() for text in ax.get_legend().get_texts()]
    assert labels == [*drawn.state_texts(fit), "sum of the states"]
    assert "ELBO: -10" in ax.get_title() and NO_PARITY_EVIDENCE not in ax.get_title()
    never = fits["all_kmeans_vbhmm_K2"]
    for values in (drawn.fitted_values(path, never), "the reason that there are none"):
        for brief in (False, True):
            ax = drawn.new_figure().add_subplot()
            drawn.draw_states(ax, never, values, brief=brief)
            assert NO_PARITY_EVIDENCE in ax.get_title()

    ax = drawn.new_figure().add_subplot()
    drawn.draw_scores(ax, [f for f in fits.values() if f.context == fit.context], shown=fit.name)
    assert list(ax.lines[0].get_xdata()) == [1, 2, 3]
    assert list(ax.lines[0].get_ydata()) == [-30, -10, -12]
    assert ax.get_ylabel() == "ELBO"


# --- a scan that the window runs (#940) ----------------------------------------------------------


class _WindowToken:
    """The cancel token of a window task, which raises an error of its own."""

    cancelled = False

    def raise_if_cancelled(self) -> None:
        if self.cancelled:
            raise RuntimeError("the error of the window")


def test_a_scan_tells_each_change_of_a_fit_and_a_window_can_cancel_it(frozen, sidecar) -> None:  # noqa: F811
    path, _ = frozen
    token, told = _WindowToken(), []

    def cancel() -> None:
        token.cancelled = len(sidecar.calls) == 2  # while the second fit runs

    sidecar.after = cancel
    with _locked(Project.open(path)) as project:
        result = service.run_held(
            _request(path),
            project,
            cancel=token,
            on_change=lambda fit: told.append((fit.request.nstates, fit.state)),
        )
    assert told == [
        *((k, "queued") for k in (1, 2, 3)),
        *((1, "running"), (1, "done"), (2, "running"), (2, "cancelled"), (3, "cancelled")),
    ]
    assert [fit.state for fit in result.fits] == ["done", "cancelled", "cancelled"]
    left = service.unfinished_fits(path)
    assert [(fit.request.nstates, fit.state) for fit in left] == [
        (2, "cancelled"),
        (3, "cancelled"),
    ]

    sidecar.after, token.cancelled = (lambda: None), False
    told.clear()
    with _locked(Project.open(path)) as project:
        request = service.ScanRetryRequest(project=str(path), jobs=(left[0].job_id,))
        service.retry_held(
            request, project, cancel=token, on_change=lambda fit: told.append(fit.state)
        )
    assert told == ["queued", "running", "done"]
    assert [fit.request.nstates for fit in service.unfinished_fits(path)] == [3]
