# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""``tether scan list``, ``report`` and ``select``: the active fit from the command line (#944).

Locks the acceptance criterion that the commands obey the approval rule of ADR-0102. The fits
come from the stand-in sidecar of ``tests/test_scan.py``: two states have the best score.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

h5py = pytest.importorskip("h5py")

from test_cli_deposit import _split_as_the_shell_does  # noqa: E402, PLC2701
from test_scan import _bytes, _request, frozen, sidecar  # noqa: E402, F401, PLC2701
from test_scan_active import conditions, scanned  # noqa: E402, F401
from tether.cli import EXIT_APPROVAL_NEEDED, main  # noqa: E402
from tether.project import approvals  # noqa: E402
from tether.project.scan_active import read_active_fits  # noqa: E402
from tether.services import scan as service  # noqa: E402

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
    document = json.loads(report.read_bytes())
    assert document["selected"] is None
    assert [f["name"] for f in document["fits"]] == [f["name"] for f in written["fits"]]
    assert _bytes(path) == before

    other = tmp_path / "other.json"
    other.write_text("{}")
    assert main([*argv[:-1], str(other), "--condition", label]) == 2
    assert other.read_text() == "{}"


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
