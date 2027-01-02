# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""``tether map create``, ``check`` and ``show`` (#918).

``map create`` writes the map file and its report (JSON and PNG); ``--accept`` and a
recipe's ``map.accept`` policy record the acceptance in the same ``/settings/approvals``
fields as ``tether approve`` (ADR-0102); ``map check`` gives the reuse check of #916 as an
exit code; ``map show`` prints the record as text or JSON.
"""

from __future__ import annotations

import contextlib
import dataclasses
import hashlib
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

pytest.importorskip("numpy")
pytest.importorskip("scipy")
pytest.importorskip("skimage")
pytest.importorskip("h5py")
pytest.importorskip("matplotlib")
tifffile = pytest.importorskip("tifffile")

import numpy as np  # noqa: E402

from tether.cli import build_parser, main  # noqa: E402
from tether.cli_maps import MAP_DONOR_SIDES, map_create_request  # noqa: E402
from tether.imaging.beadmap import BEAD_DONOR_SIDES  # noqa: E402
from tether.imaging.map_asset import load_map_asset  # noqa: E402
from tether.project.approvals import read_approvals  # noqa: E402
from tether.project.core import Project  # noqa: E402
from tether.services import maps  # noqa: E402
from tether.services import recipe as rc  # noqa: E402

_SHAPE = (64, 96)  # two 48-px halves
_BEADS = np.array([[x, y] for x in (8.0, 22.0, 36.0) for y in (10.0, 30.0, 50.0)])


def _frame(shift: float) -> np.ndarray:
    centers = np.vstack([_BEADS, _BEADS + np.array([48.0 + shift, 0.0])])
    frame = np.full(_SHAPE, 80.0)
    rows, cols = np.mgrid[0 : _SHAPE[0], 0 : _SHAPE[1]]
    for x, y in centers:
        frame += 400.0 * np.exp(-((rows - y) ** 2 + (cols - x) ** 2) / (2.0 * 1.5**2))
    return frame


def _beads(path: Path) -> Path:
    """One bead image: nine beads per half, the acceptor ones +1 px in x."""
    tifffile.imwrite(path, np.ascontiguousarray(_frame(1.0), dtype=">u2"), byteorder=">")
    return path


def _movie(path: Path) -> Path:
    stack = np.broadcast_to(_frame(1.0), (4, *_SHAPE))
    tifffile.imwrite(path, np.ascontiguousarray(stack, dtype=">u2"), photometric="minisblack")
    return path


def _create(tmp_path: Path, *extra: str) -> Path:
    output = tmp_path / "beads.npz"
    assert (
        main(["map", "create", str(_beads(tmp_path / "beads.tif")), "-o", str(output), *extra]) == 0
    )
    return output


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


# --- map create: the report ---------------------------------------------------------


def test_map_create_writes_the_map_and_its_report(tmp_path, capsys) -> None:
    output = _create(tmp_path, "--pixel-size", "0.16", "--optics", "60x TIRF")
    printed = capsys.readouterr().out
    report, png = tmp_path / "beads.json", tmp_path / "beads.png"
    assert f"report: {report} and {png}" in printed
    assert png.read_bytes().startswith(b"\x89PNG\r\n\x1a\n")
    data = json.loads(report.read_text(encoding="utf-8"))
    asset = load_map_asset(output)
    assert data["report"] == "tether-map" and data["version"] == 1
    assert data["map_file"] == "beads.npz" and data["map_sha256"] == _sha256(output)
    assert data["map_id"] == asset.map_id
    assert data["n_control_points"] == 9 and data["quality"]["n_pairs"] == 9
    assert data["pixel_size_um"] == 0.16 and data["optics"] == "60x TIRF"
    assert data["low_confidence"] is False and data["gate_px"] == 0.5


def test_map_create_refuses_an_existing_report_without_overwrite(tmp_path, capsys) -> None:
    beads = _beads(tmp_path / "beads.tif")
    (tmp_path / "m.png").write_bytes(b"keep")
    assert main(["map", "create", str(beads), "-o", str(tmp_path / "m.npz")]) == 1
    assert "the map's report exists" in capsys.readouterr().err
    assert sorted(p.name for p in tmp_path.iterdir()) == ["beads.tif", "m.png"]
    assert main(["map", "create", str(beads), "-o", str(tmp_path / "m.npz"), "--overwrite"]) == 0
    assert (tmp_path / "m.png").read_bytes() != b"keep"


# --- map create: the settings of the mapping page (#2217) ---------------------------


def _stacked_beads(path: Path) -> Path:
    """The beads of ``_beads`` with the donor channel above the acceptor channel."""
    frame = np.vstack(np.hsplit(_frame(1.0), 2))
    tifffile.imwrite(path, np.ascontiguousarray(frame, dtype=">u2"), byteorder=">")
    return path


def _transform_and_quality(path: Path) -> tuple[dict, dict]:
    asset = load_map_asset(path)
    fitted = dataclasses.asdict(asset.registration_map)
    del fitted["provenance"]  # it holds the names as they were given
    return fitted, dict(asset.quality)


def test_map_create_makes_a_map_of_the_mapping_page_again(tmp_path, capsys) -> None:
    beads = _stacked_beads(tmp_path / "beads.tif")
    page = maps.MapCreateRequest(  # as MappingPage.request() asks it
        source=str(beads),
        output=str(tmp_path / "page.npz"),
        donor_side="top",
        detection_mode="intensity",
        detection_threshold=0.4,
        removed_pairs=("22.3,30", "36,49.6"),  # the names of an earlier fit
    )
    maps.run(page)
    report = json.loads((tmp_path / "page.json").read_text(encoding="utf-8"))
    removed = report["quality"]["removed_pairs"]
    assert len(removed) == 2 and report["quality"]["n_pairs"] == 7
    argv = ["map", "create", str(beads), "-o", str(tmp_path / "again.npz")]
    argv += ["--donor-side", "top", "--detection-mode", "intensity"]
    argv += ["--detection-threshold", "0.4"]
    for x, y in removed:
        argv += ["--remove-pair", f"{x},{y}"]
    assert main(argv) == 0
    assert "--remove-pair" not in capsys.readouterr().err  # each one is a pair of the fit
    fitted, quality = _transform_and_quality(tmp_path / "again.npz")
    expected_fit, expected_quality = _transform_and_quality(tmp_path / "page.npz")
    np.testing.assert_equal(fitted, expected_fit)
    np.testing.assert_equal(quality, expected_quality)


def test_map_create_without_the_new_options_asks_what_it_asked_before() -> None:
    args = build_parser().parse_args(["map", "create", "b.tif", "-o", "b.npz"])
    assert map_create_request(args) == maps.MapCreateRequest(source="b.tif", output="b.npz")


def test_map_create_names_a_removed_pair_that_the_fit_does_not_have(tmp_path, capsys) -> None:
    output = _create(tmp_path, "--remove-pair", "22, 30.0", "--remove-pair", "15,20")
    err = capsys.readouterr().err
    assert "--remove-pair 15,20 is no matched pair of this fit" in err
    assert err.count("--remove-pair") == 1
    assert load_map_asset(output).quality["n_pairs"] == 8


def test_one_removed_pair_written_in_two_ways_is_one_pair(tmp_path, capsys) -> None:
    output = _create(tmp_path, "--remove-pair", "22,30", "--remove-pair", "22.0, 30.00")
    assert "--remove-pair" not in capsys.readouterr().err
    assert load_map_asset(output).quality["n_pairs"] == 8


def test_map_create_takes_the_donor_sides_and_methods_of_the_map_service(capsys) -> None:
    assert MAP_DONOR_SIDES == BEAD_DONOR_SIDES
    argv = ["map", "create", "b.tif", "-o", "b.npz"]
    for side in BEAD_DONOR_SIDES:
        assert build_parser().parse_args([*argv, "--donor-side", side]).donor_side == side
    for bad in (["--donor-side", "middle"], ["--detection-mode", "magic"]):
        with pytest.raises(SystemExit) as refused:
            main([*argv, *bad])
        assert refused.value.code == 2
        assert f"invalid choice: '{bad[1]}'" in capsys.readouterr().err
    with pytest.raises(SystemExit):  # an extraction takes a stacked frame as --channel-layout
        main(["extract", "m.tif", "-o", "m.tether", "--donor-side", "top"])


# --- map create --accept --------------------------------------------------------------


def test_accept_records_a_person_approval_on_the_report(tmp_path, capsys) -> None:
    project = tmp_path / "exp.tether"
    Project.create(project)
    output = _create(tmp_path, "--accept", str(project), "--by", "Ana")
    assert "accepted in" in capsys.readouterr().out
    (approval,) = read_approvals(project)
    assert approval.step == "map.accept"
    assert approval.subject == load_map_asset(output).map_id
    assert (approval.by, approval.actor) == ("person", "Ana")
    assert (approval.recipe_sha256, approval.recipe_version) == ("", 0)
    assert dict(approval.report) == {
        "beads.json": _sha256(tmp_path / "beads.json"),
        "beads.png": _sha256(tmp_path / "beads.png"),
    }


def test_accept_into_a_missing_project_is_refused_before_any_work(tmp_path, capsys) -> None:
    beads = _beads(tmp_path / "beads.tif")
    argv = ["map", "create", str(beads), "-o", str(tmp_path / "m.npz")]
    assert main([*argv, "--accept", str(tmp_path / "none.tether")]) == 2
    assert "not a file" in capsys.readouterr().err
    assert main([*argv, "--by", "Ana"]) == 2
    assert "--by is the person of --accept" in capsys.readouterr().err
    assert sorted(p.name for p in tmp_path.iterdir()) == ["beads.tif"]


def test_accept_with_a_removed_pair_that_is_not_there_records_nothing(tmp_path, capsys) -> None:
    project = tmp_path / "exp.tether"
    Project.create(project)
    beads, output = _beads(tmp_path / "beads.tif"), tmp_path / "beads.npz"
    argv = ["map", "create", str(beads), "-o", str(output), "--accept", str(project)]
    assert main([*argv, "--remove-pair", "22,30", "--remove-pair", "15,20"]) == 1
    out, err = capsys.readouterr()
    assert out == "" and err.startswith("tether map create: the map is written to ")
    assert "its acceptance is not recorded" in err and err.endswith(" at 15,20\n")
    assert output.is_file() and (tmp_path / "beads.json").is_file()
    assert read_approvals(project) == []
    # The position of a matched pair: the same command accepts the map.
    assert main([*argv, "--remove-pair", "22,30", "--overwrite"]) == 0
    assert "accepted in" in capsys.readouterr().out
    assert [row.subject for row in read_approvals(project)] == [load_map_asset(output).map_id]


# --- map create in a recipe: the map.accept policy ----------------------------------


def _run(tmp_path: Path, policy: dict | None) -> rc.RecipeRun:
    if not (tmp_path / "exp.tether").exists():
        _beads(tmp_path / "beads.tif")
        Project.create(tmp_path / "exp.tether")
    fields = {"source": "beads.tif", "output": "beads.npz", "project": "exp.tether"}
    step: dict = {"command": "map", "version": 1, "fields": fields}
    if policy is not None:
        step["policy"] = policy
    text = json.dumps({"format": "tether-recipe", "version": 1, "steps": [step]})
    path = tmp_path / "recipe.json"
    path.write_text(text, encoding="utf-8")
    return rc.run_recipe(rc.read_recipe(path), resume=path.with_suffix(".done").exists())


_GATE = {"step": "map.accept", "rule": "rms-gate", "gate_px": 0.5, "no_residual": "stop"}


def test_a_policy_records_its_acceptance_in_the_same_fields(tmp_path) -> None:
    run = _run(tmp_path, {**_GATE, "otherwise": "stop"})
    assert [s.state for s in run.steps] == ["done"]
    (approval,) = read_approvals(tmp_path / "exp.tether")
    assert approval.step == "map.accept" and approval.by == "policy"
    assert approval.subject == load_map_asset(tmp_path / "beads.npz").map_id
    assert json.loads(approval.actor) == {**_GATE, "otherwise": "stop"}
    assert approval.recipe_sha256 and approval.recipe_version == 1
    assert set(approval.report) == {"beads.json", "beads.png"}


@pytest.mark.parametrize(("otherwise", "state"), [("stop", "stopped"), ("fail", "failed")])
def test_a_map_over_the_policys_gate_is_not_accepted(tmp_path, otherwise, state) -> None:
    run = _run(tmp_path, {**_GATE, "gate_px": 1e-30, "otherwise": otherwise})
    assert [s.state for s in run.steps] == [state]
    assert "over the policy's" in run.steps[0].message
    assert read_approvals(tmp_path / "exp.tether") == []


def test_flag_accepts_a_map_over_the_policys_gate(tmp_path) -> None:
    run = _run(tmp_path, {**_GATE, "gate_px": 1e-30, "otherwise": "flag"})
    assert [s.state for s in run.steps] == ["done"]
    assert [a.by for a in read_approvals(tmp_path / "exp.tether")] == ["policy"]


def test_no_policy_stops_after_the_report_and_resumes_once_a_person_accepts(tmp_path) -> None:
    run = _run(tmp_path, None)
    assert [s.state for s in run.steps] == ["stopped"]
    assert run.stop is not None and run.stop.report == str(tmp_path / "beads.json")
    map_id = load_map_asset(tmp_path / "beads.npz").map_id
    assert run.stop.subject == map_id
    project = str(tmp_path / "exp.tether")
    report = str(tmp_path / "beads.json")
    assert main(["approve", project, "map.accept", "--subject", map_id, "--report", report]) == 0
    (tmp_path / "recipe.done").touch()  # _run resumes
    resumed = _run(tmp_path, None)
    assert [s.state for s in resumed.steps] == ["done"]
    assert load_map_asset(tmp_path / "beads.npz").map_id == map_id  # not fitted again


def test_a_recipe_cannot_accept_for_a_person(tmp_path) -> None:
    gate = SimpleNamespace(decide=None, record=None)
    request = maps.MapCreateRequest(
        source="b.tif", output=str(tmp_path / "b.npz"), project="p.tether", accept=True
    )
    with pytest.raises(maps.RequestRefused, match="only with a map.accept policy"):
        maps.run(request, approvals=gate)


# --- map check --------------------------------------------------------------------


def _fake_movie(monkeypatch, pixel_size_um: float | None, shape=(4, *_SHAPE)) -> None:
    monkeypatch.setattr(maps, "_movie_facts", lambda _path: (pixel_size_um, *shape[-2:]))


def test_map_check_exits_0_for_a_map_that_can_be_used(tmp_path, capsys) -> None:
    output = _create(tmp_path, "--optics", "60x")
    capsys.readouterr()
    movie = _movie(tmp_path / "movie.tif")
    assert main(["map", "check", str(output), str(movie), "--optics", " 60x "]) == 0
    out = capsys.readouterr().out
    assert "can register" in out and "not compared: channel layout" in out


def test_map_check_exits_1_with_the_reason_for_another_pixel_size(
    tmp_path, capsys, monkeypatch
) -> None:
    output = _create(tmp_path, "--pixel-size", "0.16")
    capsys.readouterr()
    _fake_movie(monkeypatch, 0.32)
    assert main(["map", "check", str(output), "movie.tif"]) == 1
    assert "pixel size: the map has 0.16 um; the movie has 0.32 um" in capsys.readouterr().err
    _fake_movie(monkeypatch, 0.16)
    assert main(["map", "check", str(output), "movie.tif"]) == 0


def test_map_check_exits_1_for_other_optics_unless_confirmed(tmp_path, capsys) -> None:
    output = _create(tmp_path, "--optics", "60x")
    movie = _movie(tmp_path / "movie.tif")
    capsys.readouterr()
    argv = ["map", "check", str(output), str(movie), "--optics", "100x"]
    assert main(argv) == 1
    err = capsys.readouterr().err
    assert "not confirmed" in err and "cannot register" in err
    assert main([*argv, "--confirm-optics"]) == 0


def test_a_recipe_stops_at_a_map_that_cannot_register_the_movie(tmp_path, capsys) -> None:
    # #2654: in the words of the command alone, and --resume starts again at that step.
    output = _create(tmp_path, "--optics", "60x")
    movie = _movie(tmp_path / "movie.tif")
    capsys.readouterr()
    assert main(["map", "check", str(output), str(movie), "--optics", "100x"]) == 1
    alone = capsys.readouterr().err
    path = tmp_path / "recipe.json"
    check = {"map_path": "beads.npz", "movie": "movie.tif", "optics": "100x"}
    steps = [
        {"command": "map check", "version": 1, "fields": check},
        {"command": "map show", "version": 1, "fields": {"map_path": "beads.npz"}},
    ]
    path.write_text(json.dumps({"format": "tether-recipe", "version": 1, "steps": steps}))
    failed = "step 1/2 map check: failed: the optics differ and are not confirmed\n"
    for resume in ([], ["--resume"]):
        assert main(["run", str(path), *resume]) == 1
        out, err = capsys.readouterr()
        assert out == failed and err.startswith(alone + "tether run: a step failed;")

    _create(tmp_path, "--optics", "100x", "--overwrite")
    capsys.readouterr()
    assert main(["run", str(path), "--resume"]) == 0
    assert capsys.readouterr().out == "step 1/2 map check: done\nstep 2/2 map show: done\n"


def test_map_check_exits_2_for_a_map_or_movie_that_cannot_be_read(tmp_path, capsys) -> None:
    bad = tmp_path / "bad.npz"
    bad.write_bytes(b"not a map")
    assert main(["map", "check", str(bad), "movie.tif"]) == 2
    output = _create(tmp_path)
    capsys.readouterr()
    assert main(["map", "check", str(output), str(tmp_path / "beads.tif")]) == 2
    assert "cannot read the movie" in capsys.readouterr().err


# --- map show ---------------------------------------------------------------------


def test_map_show_prints_the_record_as_text_and_json(tmp_path, capsys) -> None:
    output = _create(tmp_path, "--pixel-size", "0.16")
    capsys.readouterr()
    assert main(["map", "show", str(output), "--json"]) == 0
    record = json.loads(capsys.readouterr().out)
    assert record == maps.map_summary(load_map_asset(output))
    assert record["geometry"] == {"donor": "crop 1 1 64 48", "acceptor": "crop 1 49 64 96"}
    assert main(["map", "show", str(output)]) == 0
    text = capsys.readouterr().out
    assert f"map_id: {record['map_id']}" in text and "pixel_size_um: 0.16" in text
    assert "optics: not known" in text and "pair_residuals" not in text


def test_map_show_exits_2_for_a_file_that_is_not_a_map(tmp_path, capsys) -> None:
    bad = tmp_path / "bad.npz"
    bad.write_bytes(b"not a map")
    assert main(["map", "show", str(bad)]) == 2
    assert "tether map show:" in capsys.readouterr().err


# --- refusals and failures ----------------------------------------------------------


@pytest.mark.parametrize(
    ("fields", "message"),
    [
        ({"accept": True}, "needs the project"),
        ({"project": "PROJECT"}, "only with 'accept'"),
        ({"project": "PROJECT", "accept": True, "by": " "}, "name of the person"),
    ],
)
def test_an_acceptance_that_cannot_be_recorded_is_refused(tmp_path, fields, message) -> None:
    project = tmp_path / "exp.tether"
    Project.create(project)
    fields = {k: str(project) if v == "PROJECT" else v for k, v in fields.items()}
    request = maps.MapCreateRequest(source="b.tif", output=str(tmp_path / "b.npz"), **fields)
    with pytest.raises(maps.RequestRefused, match=message):
        maps.run(request)


@pytest.mark.parametrize(
    ("extra", "message"),
    [
        (["--pixel-size", "0"], "--pixel-size must be > 0"),
        (["--frame-steps", "spin 7"], "--frame-steps 'spin 7'"),
        # The default method, wavelet, takes no threshold; a bad one is refused all the same.
        (["--detection-threshold", "1"], "--detection-threshold must be in [0, 1)"),
        (["--detection-threshold", "-0.1"], "--detection-threshold must be in [0, 1)"),
        (["--detection-threshold", "nan"], "--detection-threshold must be in [0, 1)"),
        (["--remove-pair", "12"], "named by its donor position 'X,Y' in pixels, got '12'"),
        (["--remove-pair", "12,here"], "named by its donor position"),
    ],
)
def test_bad_values_fail_before_any_file_is_written(tmp_path, capsys, extra, message) -> None:
    beads = _beads(tmp_path / "beads.tif")
    assert main(["map", "create", str(beads), "-o", str(tmp_path / "m.npz"), *extra]) == 1
    assert message in capsys.readouterr().err
    assert sorted(p.name for p in tmp_path.iterdir()) == ["beads.tif"]


def test_a_report_made_meanwhile_is_kept_and_named(tmp_path, capsys, monkeypatch) -> None:
    beads = _beads(tmp_path / "beads.tif")
    real = maps._write_report

    def another_session_writes_the_report(*args, **kwargs):
        real(*args, **kwargs)
        (tmp_path / "m.json").write_text("{}", encoding="utf-8")

    monkeypatch.setattr(maps, "_write_report", another_session_writes_the_report)
    assert main(["map", "create", str(beads), "-o", str(tmp_path / "m.npz")]) == 1
    assert "the map is written to" in capsys.readouterr().err
    assert (tmp_path / "m.json").read_text(encoding="utf-8") == "{}"


def test_a_project_that_cannot_record_fails_the_command(tmp_path, capsys) -> None:
    project = tmp_path / "exp.tether"
    project.write_bytes(b"not a project")
    beads = _beads(tmp_path / "beads.tif")
    argv = ["map", "create", str(beads), "-o", str(tmp_path / "m.npz"), "--accept", str(project)]
    assert main(argv) == 1
    assert "cannot record the acceptance" in capsys.readouterr().err


def test_a_resumed_run_with_an_unreadable_map_fails(tmp_path) -> None:
    _run(tmp_path, None)
    (tmp_path / "beads.npz").write_bytes(b"damaged")
    (tmp_path / "recipe.done").touch()
    resumed = _run(tmp_path, None)
    assert [s.state for s in resumed.steps] == ["failed"]
    assert "output exists" in resumed.steps[0].message


def test_a_resumed_run_without_its_report_cannot_record(tmp_path) -> None:
    _run(tmp_path, None)
    (tmp_path / "beads.json").unlink()
    (tmp_path / "recipe.done").touch()
    resumed = _run(tmp_path, {**_GATE, "otherwise": "stop"})
    assert [s.state for s in resumed.steps] == ["failed"]
    assert "its report does not name it" in resumed.steps[0].message
    assert read_approvals(tmp_path / "exp.tether") == []


@pytest.mark.parametrize(("no_residual", "accepted"), [("approve", "policy"), ("stop", None)])
def test_no_residual_decides_a_map_without_a_residual(tmp_path, no_residual, accepted) -> None:
    project = tmp_path / "exp.tether"
    Project.create(project)
    _create(tmp_path)
    asset = load_map_asset(tmp_path / "beads.npz")
    reg_map = SimpleNamespace(rms_residual=float("nan"))
    nan_asset = SimpleNamespace(map_id=asset.map_id, registration_map=reg_map)
    policy = rc.check_policy({**_GATE, "no_residual": no_residual, "otherwise": "stop"})
    recorded = []
    gate = SimpleNamespace(
        decide=lambda *a, **k: policy, record=lambda *a, **k: recorded.append(k["subject"])
    )
    output = str(tmp_path / "beads.npz")
    request = maps.MapCreateRequest(source="b.tif", output=output, project=str(project))
    report = tmp_path / "beads.json"
    digest = _sha256(tmp_path / "beads.npz")
    if accepted is None:
        with pytest.raises(rc.ApprovalStop, match="no measured RMS residual"):
            maps._accept(request, nan_asset, report, gate=gate, actor="", map_sha256=digest)
        assert recorded == []
    else:
        assert (
            maps._accept(request, nan_asset, report, gate=gate, actor="", map_sha256=digest)
            == accepted
        )
        assert recorded == [asset.map_id]


def test_a_recipe_step_prints_the_warnings_of_the_map(tmp_path, capsys) -> None:
    # #2561: the lines that the command prints alone, with a real fit.
    _create(tmp_path, "--rms-gate", "1e-30", "--remove-pair", "1,1")
    alone = capsys.readouterr().err
    assert "--remove-pair 1,1 is no matched pair" in alone and "1e-30 px gate" in alone
    fields = {"source": "beads.tif", "output": "again.npz", "rms_gate": 1e-30}
    fields["removed_pairs"] = ["1,1"]
    step = {"command": "map", "version": 1, "fields": fields}
    path = tmp_path / "recipe.json"
    path.write_text(
        json.dumps({"format": "tether-recipe", "version": 1, "steps": [step]}), encoding="utf-8"
    )
    assert main(["run", str(path)]) == 0
    assert capsys.readouterr() == ("step 1/1 map: done\n", alone)


def test_a_map_over_its_gate_is_written_with_a_warning(tmp_path, capsys) -> None:
    _create(tmp_path, "--rms-gate", "1e-30")
    assert "flagged low-confidence" in capsys.readouterr().err
    assert json.loads((tmp_path / "beads.json").read_text(encoding="utf-8"))["low_confidence"]


# --- Codex P1 findings on #1533 -----------------------------------------------------


@pytest.mark.parametrize(
    ("field", "value", "reason"),
    [
        ("optics", "100x", "the optics differ"),
        ("pixel_size_um", 0.2, "the pixel size differs"),
        ("donor_side", "right", "the donor side differs"),
        ("rms_gate", 0.25, "the RMS gate differs"),
        ("frame_steps", "rotate 180", "the frame steps differ"),
    ],
)
def test_a_recipe_never_takes_over_a_map_another_request_made(
    tmp_path, field, value, reason
) -> None:
    """An existing output is the stopped run's only when this request made it (Codex P1)."""
    _run(tmp_path, None)  # stops: the map of the default request is at beads.npz
    fields = {"source": "beads.tif", "output": "beads.npz", "project": "exp.tether", field: value}
    step = {
        "command": "map",
        "version": 1,
        "fields": fields,
        "policy": {**_GATE, "otherwise": "flag"},
    }
    path = tmp_path / "other.json"
    path.write_text(json.dumps({"format": "tether-recipe", "version": 1, "steps": [step]}))
    run = rc.run_recipe(rc.read_recipe(path))
    assert [s.state for s in run.steps] == ["failed"]
    assert "not the map of this request" in run.steps[0].message
    assert reason in run.steps[0].message
    assert read_approvals(tmp_path / "exp.tether") == []


def test_another_bead_file_is_not_the_stopped_runs_map(tmp_path) -> None:
    _run(tmp_path, None)
    tifffile.imwrite(tmp_path / "beads.tif", np.ascontiguousarray(_frame(2.0), dtype=">u2"))
    (tmp_path / "recipe.done").touch()
    resumed = _run(tmp_path, {**_GATE, "otherwise": "flag"})
    assert [s.state for s in resumed.steps] == ["failed"]
    assert "the bead file differs" in resumed.steps[0].message


def test_an_acceptance_needs_a_report_that_names_the_map(tmp_path, capsys, monkeypatch) -> None:
    """A map replaced after its report was written is never accepted on that report (Codex P1)."""
    project = tmp_path / "exp.tether"
    Project.create(project)
    # Another session replaced the map after this one wrote its report.
    monkeypatch.setattr(maps, "_report_map_sha256", lambda report: "0" * 64)
    beads = _beads(tmp_path / "beads.tif")
    argv = ["map", "create", str(beads), "-o", str(tmp_path / "m.npz"), "--accept", str(project)]
    assert main(argv) == 1
    assert "is no longer the one this run checked" in capsys.readouterr().err
    assert read_approvals(project) == []


def test_overwrite_publishes_the_map_and_its_report_under_one_lock(tmp_path, monkeypatch) -> None:
    """Two replacing sessions cannot interleave the map and the report (Codex P1)."""
    from tether.project import lock

    _create(tmp_path)
    events: list[str] = []
    real_lock, real_replace = lock.publish_lock, maps.os.replace

    @contextlib.contextmanager
    def watched(path, **kwargs):
        with real_lock(path, **kwargs) as guard:
            events.append(f"lock {Path(path).name}")
            yield guard
        events.append(f"unlock {Path(path).name}")

    def replace(src, dst):
        if Path(dst).name.startswith("beads."):  # the lock's own files are not the bundle
            events.append(f"replace {Path(dst).name}")
        real_replace(src, dst)

    monkeypatch.setattr(lock, "publish_lock", watched)
    monkeypatch.setattr(maps.os, "replace", replace)
    beads = str(tmp_path / "beads.tif")
    assert main(["map", "create", beads, "-o", str(tmp_path / "beads.npz"), "--overwrite"]) == 0
    assert events == [
        "lock beads.npz",
        "replace beads.npz",
        "replace beads.json",
        "replace beads.png",
        "unlock beads.npz",
    ]


def _video(path: Path) -> Path:
    stack = np.broadcast_to(_frame(1.0), (3, *_SHAPE))
    tifffile.imwrite(path, np.ascontiguousarray(stack, dtype=">u2"), photometric="minisblack")
    return path


@pytest.mark.parametrize(
    ("change", "reason"),
    [
        ({}, ""),
        ({"frame_start": 0, "frame_stop": 2}, "the frames or the projection differ"),
        ({"projection": "mean"}, "the frames or the projection differ"),
        ({"frame_steps": "spin 7"}, "the frame steps differ"),
        ({"source": "gone.tif"}, "the bead file cannot be read"),
    ],
)
def test_a_video_map_is_the_stopped_runs_only_for_the_same_frames(tmp_path, change, reason) -> None:
    Project.create(tmp_path / "exp.tether")
    _video(tmp_path / "beads.tif")
    request = maps.MapCreateRequest(
        source=str(tmp_path / "beads.tif"), output=str(tmp_path / "v.npz")
    )
    maps.run(request)
    asset = load_map_asset(tmp_path / "v.npz")
    again = dataclasses.replace(
        request, **{**change, "source": str(tmp_path / change.get("source", "beads.tif"))}
    )
    differs = maps._differs(asset, again, tmp_path / "v.npz", tmp_path / "v.json")
    assert (reason in differs) if reason else differs == ""


def test_a_store_that_refuses_the_row_fails_the_command(tmp_path, capsys, monkeypatch) -> None:
    from tether.project import approvals

    def refuse(*args, **kwargs):
        raise ValueError("the store refused the row")

    monkeypatch.setattr(approvals, "record_approval", refuse)
    project = tmp_path / "exp.tether"
    Project.create(project)
    beads = _beads(tmp_path / "beads.tif")
    argv = ["map", "create", str(beads), "-o", str(tmp_path / "m.npz"), "--accept", str(project)]
    assert main(argv) == 1
    assert "the store refused the row" in capsys.readouterr().err


# --- CodeRabbit findings on #1533 ---------------------------------------------------


def test_an_acceptance_is_bound_to_the_map_this_run_wrote(tmp_path, capsys, monkeypatch) -> None:
    """Another session's map and report, published between write and record, are never
    recorded under this run's decision (CodeRabbit, Major)."""
    project = tmp_path / "exp.tether"
    Project.create(project)
    other = tmp_path / "other"
    other.mkdir()
    _create(other)  # another session's complete map and report
    real = maps._record

    def replaced_before_record(*args, **kwargs):  # pragma: no cover - must not be reached
        real(*args, **kwargs)

    real_bound = maps._bound

    @contextlib.contextmanager
    def another_session_replaces_first(output, report, map_sha256):
        for name in ("m.npz", "m.json", "m.png"):
            src = other / name.replace("m.", "beads.")
            (tmp_path / name).write_bytes(src.read_bytes())
        with real_bound(output, report, map_sha256):
            yield

    monkeypatch.setattr(maps, "_record", replaced_before_record)
    monkeypatch.setattr(maps, "_bound", another_session_replaces_first)
    beads = _beads(tmp_path / "beads.tif")
    argv = ["map", "create", str(beads), "-o", str(tmp_path / "m.npz"), "--accept", str(project)]
    assert main(argv) == 1
    assert "is no longer the one this run checked" in capsys.readouterr().err
    assert read_approvals(project) == []


def test_the_acceptance_is_recorded_under_the_maps_writer_lock(tmp_path, monkeypatch) -> None:
    from tether.project import lock

    project = tmp_path / "exp.tether"
    Project.create(project)
    events: list[str] = []
    real_lock, real_record = lock.publish_lock, maps._record

    @contextlib.contextmanager
    def watched(path, **kwargs):
        with real_lock(path, **kwargs) as guard:
            events.append(f"lock {Path(path).name}")
            yield guard
        events.append(f"unlock {Path(path).name}")

    def record(*args, **kwargs):
        events.append("record")
        real_record(*args, **kwargs)

    monkeypatch.setattr(lock, "publish_lock", watched)
    monkeypatch.setattr(maps, "_record", record)
    _create(tmp_path, "--accept", str(project))
    assert events == ["lock beads.npz", "record", "unlock beads.npz"]
    assert len(read_approvals(project)) == 1


def test_map_check_exits_1_for_a_movie_smaller_than_the_map(tmp_path, capsys, monkeypatch) -> None:
    """``map check`` refuses what ``tether extract --map`` refuses (CodeRabbit, Minor)."""
    output = _create(tmp_path)
    capsys.readouterr()
    _fake_movie(monkeypatch, None, shape=(4, 32, 48))
    assert main(["map", "check", str(output), "movie.tif"]) == 1
    err = capsys.readouterr().err
    assert "frame size: the movie's frames (32 x 48 px" in err


def test_map_check_applies_the_frame_steps_before_the_fit(tmp_path, capsys, monkeypatch) -> None:
    output = _create(tmp_path)
    capsys.readouterr()
    _fake_movie(monkeypatch, None, shape=(4, _SHAPE[1], _SHAPE[0]))  # turned by 90 degrees
    assert main(["map", "check", str(output), "movie.tif"]) == 1
    assert "frame size" in capsys.readouterr().err
    assert main(["map", "check", str(output), "movie.tif", "--frame-steps", "rotate 90"]) == 0
    assert main(["map", "check", str(output), "movie.tif", "--frame-steps", "spin 7"]) == 2
    assert "--frame-steps 'spin 7'" in capsys.readouterr().err


def test_map_check_uses_the_maps_default_frame_steps(tmp_path, capsys, monkeypatch) -> None:
    output = _create(tmp_path, "--frame-steps", "rotate 90")
    capsys.readouterr()
    _fake_movie(monkeypatch, None, shape=(4, _SHAPE[1], _SHAPE[0]))
    assert main(["map", "check", str(output), "movie.tif"]) == 0


def test_map_check_refuses_a_map_without_channel_geometry(tmp_path, monkeypatch) -> None:
    output = _create(tmp_path)
    asset = load_map_asset(output)
    reg_map = dataclasses.replace(
        asset.registration_map, reference_geometry=None, moving_geometry=None
    )
    from tether.imaging import map_asset

    monkeypatch.setattr(
        map_asset,
        "load_map_asset",
        lambda path: dataclasses.replace(asset, registration_map=reg_map),
    )
    _fake_movie(monkeypatch, None)
    result = maps.run_check(maps.MapCheckRequest(map_path=str(output), movie="movie.tif"))
    assert not result.usable
    assert "no channel geometry" in result.refusals[-1]


def test_a_map_held_by_another_writer_is_not_accepted(tmp_path, capsys, monkeypatch) -> None:
    from tether.project import lock

    project = tmp_path / "exp.tether"
    Project.create(project)

    def held(path, **kwargs):
        raise lock.LockError(f"{path} is held by another writer")

    monkeypatch.setattr(lock, "publish_lock", held)
    beads = _beads(tmp_path / "beads.tif")
    argv = ["map", "create", str(beads), "-o", str(tmp_path / "m.npz"), "--accept", str(project)]
    assert main(argv) == 1
    assert "cannot hold the map" in capsys.readouterr().err
    assert read_approvals(project) == []


# --- CodeRabbit retained concerns on #1533 --------------------------------------------


def test_a_map_accept_policy_without_a_project_is_refused(tmp_path) -> None:
    """A recipe's map.accept policy is never silently dropped (retained concern 1)."""
    _beads(tmp_path / "beads.tif")
    fields = {"source": "beads.tif", "output": "beads.npz"}
    step = {
        "command": "map",
        "version": 1,
        "fields": fields,
        "policy": {**_GATE, "otherwise": "flag"},
    }
    path = tmp_path / "recipe.json"
    path.write_text(json.dumps({"format": "tether-recipe", "version": 1, "steps": [step]}))
    run = rc.run_recipe(rc.read_recipe(path))
    assert [s.state for s in run.steps] == ["failed"]
    assert "a map.accept policy needs the step's project" in run.steps[0].message
    assert not (tmp_path / "beads.npz").exists()


def test_a_resumed_run_refuses_a_report_changed_since_its_approval(tmp_path) -> None:
    """An approval holds only for the evidence it recorded (retained concern 3)."""
    _run(tmp_path, None)
    map_id = load_map_asset(tmp_path / "beads.npz").map_id
    project, report = str(tmp_path / "exp.tether"), str(tmp_path / "beads.json")
    assert main(["approve", project, "map.accept", "--subject", map_id, "--report", report]) == 0
    # The report is edited after the approval; it still names the same map and PNG.
    data = json.loads((tmp_path / "beads.json").read_text(encoding="utf-8"))
    data["optics"] = "edited after the approval"
    (tmp_path / "beads.json").write_text(json.dumps(data), encoding="utf-8")
    (tmp_path / "recipe.done").touch()
    resumed = _run(tmp_path, None)
    assert [s.state for s in resumed.steps] == ["failed"]
    assert "approved on other evidence: beads.json changed" in resumed.steps[0].message


def test_the_report_names_its_png_and_resume_requires_it(tmp_path) -> None:
    """The JSON binds the PNG; a missing or stale PNG is not the stopped run's (concern 4)."""
    _create(tmp_path)
    data = json.loads((tmp_path / "beads.json").read_text(encoding="utf-8"))
    assert data["png_file"] == "beads.png"
    assert data["png_sha256"] == _sha256(tmp_path / "beads.png")
    tmp = tmp_path / "r"
    tmp.mkdir()
    _run(tmp, None)
    (tmp / "beads.png").unlink()
    (tmp / "recipe.done").touch()
    resumed = _run(tmp, {**_GATE, "otherwise": "flag"})
    assert [s.state for s in resumed.steps] == ["failed"]
    assert "its PNG" in resumed.steps[0].message
    assert read_approvals(tmp / "exp.tether") == []


def test_map_check_refuses_a_movie_pair_map_for_one_movie(tmp_path, monkeypatch) -> None:
    """A pair map's channels are two files; ``extract --map`` refuses it for one movie
    (Codex closing review on #1533)."""
    from tether.imaging import map_asset

    output = _create(tmp_path)
    asset = load_map_asset(output)
    reg = asset.registration_map
    pair = dataclasses.replace(reg, moving_geometry=reg.reference_geometry)
    monkeypatch.setattr(
        map_asset, "load_map_asset", lambda path: dataclasses.replace(asset, registration_map=pair)
    )
    _fake_movie(monkeypatch, None)
    result = maps.run_check(maps.MapCheckRequest(map_path=str(output), movie="movie.tif"))
    assert not result.usable
    assert any("made for a movie pair" in r for r in result.refusals)


# --- #1536: the project job, resume with overwrite, a metadata-only check ----------


def _approve(tmp_path: Path, map_id: str) -> None:
    project, report = str(tmp_path / "exp.tether"), str(tmp_path / "beads.json")
    assert main(["approve", project, "map.accept", "--subject", map_id, "--report", report]) == 0


def test_a_recipe_map_step_stores_its_job_in_the_project(tmp_path) -> None:
    """The job is stored, the approval names the recipe, and Save as recipe keeps the step."""
    run = _run(tmp_path, None)
    assert [s.state for s in run.steps] == ["stopped"]
    project = tmp_path / "exp.tether"
    assert rc.stopped_recipe(project, step="map.accept", subject=run.stop.subject) == (
        run.recipe.sha256,
        run.recipe.version,
    )
    _approve(tmp_path, run.stop.subject)
    (approval,) = read_approvals(project)
    assert (approval.recipe_sha256, approval.recipe_version) == (run.recipe.sha256, 1)
    (tmp_path / "recipe.done").touch()  # _run resumes
    assert [s.state for s in _run(tmp_path, None).steps] == ["done"]
    (saved,) = rc.recipe_from_project(project)
    assert isinstance(saved, maps.MapCreateRequest)
    assert Path(saved.output).name == "beads.npz" and Path(saved.project) == project


def _run_overwrite(tmp_path: Path, *, resume: bool) -> rc.RecipeRun:
    fields = {"source": "beads.tif", "output": "beads.npz", "project": "exp.tether"}
    step = {"command": "map", "version": 1, "fields": {**fields, "overwrite": True}}
    path = tmp_path / "recipe.json"
    path.write_text(json.dumps({"format": "tether-recipe", "version": 1, "steps": [step]}))
    return rc.run_recipe(rc.read_recipe(path), resume=resume)


def test_resume_with_overwrite_goes_on_with_the_approved_map(tmp_path) -> None:
    _beads(tmp_path / "beads.tif")
    Project.create(tmp_path / "exp.tether")
    run = _run_overwrite(tmp_path, resume=False)
    assert [s.state for s in run.steps] == ["stopped"]
    output = tmp_path / "beads.npz"
    map_id, digest = run.stop.subject, _sha256(output)
    _approve(tmp_path, map_id)
    resumed = _run_overwrite(tmp_path, resume=True)
    assert [s.state for s in resumed.steps] == ["done"]
    assert load_map_asset(output).map_id == map_id and _sha256(output) == digest  # not refitted


def test_resume_with_overwrite_and_no_approval_stops_at_the_same_map(tmp_path) -> None:
    _beads(tmp_path / "beads.tif")
    Project.create(tmp_path / "exp.tether")
    map_id = _run_overwrite(tmp_path, resume=False).stop.subject
    again = _run_overwrite(tmp_path, resume=True)
    assert [s.state for s in again.steps] == ["stopped"] and again.stop.subject == map_id


def test_a_new_run_with_overwrite_fits_again(tmp_path) -> None:
    """Only the stopped attempt goes on from its map; a run that is not resumed refits."""
    _beads(tmp_path / "beads.tif")
    Project.create(tmp_path / "exp.tether")
    map_id = _run_overwrite(tmp_path, resume=False).stop.subject
    _approve(tmp_path, map_id)
    fresh = _run_overwrite(tmp_path, resume=False)
    assert [s.state for s in fresh.steps] == ["stopped"]
    assert fresh.stop.subject != map_id


def test_map_check_reads_no_frame_of_a_non_tiff_container(tmp_path, capsys, monkeypatch) -> None:
    """A SIF movie is checked from its header: no frame is read and nothing is spooled."""
    from _sif_synth import write_sif
    from tether.io import frames
    from tether.io.sif import SifMovie

    output = _create(tmp_path)
    capsys.readouterr()
    stack = np.broadcast_to(_frame(1.0), (4, *_SHAPE)).astype(np.uint16)
    movie = write_sif(tmp_path / "movie.sif", stack)

    def refuse(*_args, **_kwargs):
        raise AssertionError("map check read the movie's frames")

    monkeypatch.setattr(SifMovie, "read_frames", refuse)
    monkeypatch.setattr(frames, "spool_frames", refuse)
    assert main(["map", "check", str(output), str(movie)]) == 0
    assert "not compared: channel layout" in capsys.readouterr().out


def test_map_check_refuses_a_container_extraction_does_not_read(
    tmp_path, capsys, monkeypatch
) -> None:
    """The check still refuses what extraction refuses, before it opens the movie."""
    from tether.io import movie

    output = _create(tmp_path)
    capsys.readouterr()
    monkeypatch.setattr(movie, "EXTRACTED_CONTAINERS", ("ND2",))
    assert main(["map", "check", str(output), str(_movie(tmp_path / "movie.tif"))]) == 2
    assert "extraction does not read" in capsys.readouterr().err


def test_a_failed_resume_keeps_the_stopped_map_of_an_overwrite_step(tmp_path) -> None:
    """A resume that fails and is repaired still goes on with the approved map (#1613)."""
    _beads(tmp_path / "beads.tif")
    Project.create(tmp_path / "exp.tether")
    map_id = _run_overwrite(tmp_path, resume=False).stop.subject
    output = tmp_path / "beads.npz"
    digest = _sha256(output)
    _approve(tmp_path, map_id)
    png = tmp_path / "beads.png"
    kept = png.read_bytes()
    png.unlink()  # a repairable failure: the report's PNG is missing
    assert [s.state for s in _run_overwrite(tmp_path, resume=True).steps] == ["failed"]
    png.write_bytes(kept)
    resumed = _run_overwrite(tmp_path, resume=True)
    assert [s.state for s in resumed.steps] == ["done"]
    assert load_map_asset(output).map_id == map_id and _sha256(output) == digest


def test_a_checkpoint_with_half_a_stop_is_invalid(tmp_path) -> None:
    _beads(tmp_path / "beads.tif")
    Project.create(tmp_path / "exp.tether")
    run = _run_overwrite(tmp_path, resume=False)
    path = rc._checkpoint_path(run.recipe)
    data = json.loads(path.read_text(encoding="utf-8"))
    assert (data["stop_step"], data["stop_subject"]) == ("map.accept", run.stop.subject)
    path.write_text(json.dumps({**data, "stop_subject": None}), encoding="utf-8")
    with pytest.raises(rc.RecipeError, match="checkpoint is invalid"):
        _run_overwrite(tmp_path, resume=True)


def test_a_stop_the_checkpoint_cannot_keep_falls_back_to_the_job(tmp_path, monkeypatch) -> None:
    """Without the checkpoint's stop, the stopped job still lets the resume go on."""
    _beads(tmp_path / "beads.tif")
    Project.create(tmp_path / "exp.tether")
    save = rc._save_checkpoint

    def refuse_the_stop(path, state):
        if state.stop_step is not None:
            raise OSError("disk full")
        save(path, state)

    monkeypatch.setattr(rc, "_save_checkpoint", refuse_the_stop)
    run = _run_overwrite(tmp_path, resume=False)
    assert [s.state for s in run.steps] == ["stopped"]
    _approve(tmp_path, run.stop.subject)
    resumed = _run_overwrite(tmp_path, resume=True)
    assert [s.state for s in resumed.steps] == ["done"]
    assert load_map_asset(tmp_path / "beads.npz").map_id == run.stop.subject


# --- #1618: a resumed overwrite step reads the output once ------------------------


def _refuse_a_fit(monkeypatch) -> None:
    from tether.imaging import beadmap

    def refuse(*_args, **_kwargs):
        raise AssertionError("the resume fitted the map again")

    monkeypatch.setattr(beadmap, "bead_map_from_file", refuse)


def test_a_resume_goes_on_with_the_read_it_checked_the_stop_against(tmp_path, monkeypatch) -> None:
    """A replacement published after the stop check is not taken for the stopped map."""
    from tether.imaging import map_asset

    _beads(tmp_path / "beads.tif")
    Project.create(tmp_path / "exp.tether")
    map_id = _run_overwrite(tmp_path, resume=False).stop.subject
    output = tmp_path / "beads.npz"
    stopped = load_map_asset(output)
    replacement = dataclasses.replace(stopped, map_id="map:" + "b" * 32)
    reads = []

    def load(path, *, content=None):  # the first read is the stopped map, later ones are not
        reads.append(path)
        return stopped if len(reads) == 1 else replacement

    _approve(tmp_path, map_id)
    monkeypatch.setattr(map_asset, "load_map_asset", load)
    _refuse_a_fit(monkeypatch)
    resumed = _run_overwrite(tmp_path, resume=True)
    assert [s.state for s in resumed.steps] == ["done"]
    assert len(reads) == 1
    (approval,) = read_approvals(tmp_path / "exp.tether")
    assert approval.subject == map_id


def test_a_resume_fails_when_the_stopped_map_was_replaced(tmp_path, monkeypatch) -> None:
    """A map at the output that is not the stopped one fails the resume, with no new fit."""
    _beads(tmp_path / "beads.tif")
    Project.create(tmp_path / "exp.tether")
    map_id = _run_overwrite(tmp_path, resume=False).stop.subject
    output = tmp_path / "beads.npz"
    beads = str(tmp_path / "beads.tif")
    assert main(["map", "create", beads, "-o", str(output), "--overwrite"]) == 0
    replaced = load_map_asset(output).map_id
    assert replaced != map_id
    _refuse_a_fit(monkeypatch)
    resumed = _run_overwrite(tmp_path, resume=True)
    assert [s.state for s in resumed.steps] == ["failed"]
    assert map_id in resumed.steps[0].message and replaced in resumed.steps[0].message
    assert load_map_asset(output).map_id == replaced


# --- #1639: a stop check that found the stopped map decides the resume ---------------


def test_a_resume_fails_when_the_stopped_map_is_removed_after_the_check(
    tmp_path, monkeypatch
) -> None:
    """The stopped map was found, so its removal fails the resume rather than refitting."""
    _beads(tmp_path / "beads.tif")
    Project.create(tmp_path / "exp.tether")
    map_id = _run_overwrite(tmp_path, resume=False).stop.subject
    output = tmp_path / "beads.npz"
    check = maps._resumes_stop

    def check_then_remove(request, gate, path):  # another process removes it meanwhile
        found = check(request, gate, path)
        assert found is not None and found[1].map_id == map_id
        path.unlink()
        return found

    monkeypatch.setattr(maps, "_resumes_stop", check_then_remove)
    _refuse_a_fit(monkeypatch)
    resumed = _run_overwrite(tmp_path, resume=True)
    assert [s.state for s in resumed.steps] == ["failed"]
    assert map_id in resumed.steps[0].message and "removed" in resumed.steps[0].message
    assert not output.exists()
    assert read_approvals(tmp_path / "exp.tether") == []
