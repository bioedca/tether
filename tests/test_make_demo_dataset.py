# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""The script that makes the synthetic demo dataset (``scripts/make_demo_dataset.py``, #1577).

* A small dataset (two movies of ten molecules) has each file, the same bytes in two runs, a
  truth table that agrees with its movies, and movies and beads that Tether reads and uses.
* The full dataset agrees with the approved design: its four conditions, the molecules of each
  kind, and enough molecules in each condition for the leakage and gamma estimates.
* Each file of the full dataset is made again, one file for each test, and must have the
  checksum of the committed manifest. The matrix runs this on Linux, macOS and Windows, so it is
  the evidence that the three systems make the same bytes.
"""

from __future__ import annotations

import csv
import dataclasses
import importlib.util
import io
import json
import sys
from collections import Counter
from pathlib import Path

import pytest

pytest.importorskip("numpy")
pytest.importorskip("scipy")
pytest.importorskip("skimage")
pytest.importorskip("h5py")
pytest.importorskip("tifffile")

import numpy as np  # noqa: E402

from tether.imaging.beadmap import bead_map_from_file  # noqa: E402
from tether.io.filename import parse_filename  # noqa: E402
from tether.io.movie import open_movie  # noqa: E402
from tether.project.extract import extract_movie  # noqa: E402

_ROOT = Path(__file__).resolve().parents[1]
_spec = importlib.util.spec_from_file_location(
    "make_demo_dataset", _ROOT / "scripts" / "make_demo_dataset.py"
)
assert _spec is not None and _spec.loader is not None
demo = importlib.util.module_from_spec(_spec)
sys.modules[_spec.name] = demo  # dataclasses look the module up by name
_spec.loader.exec_module(demo)

SMALL = dataclasses.replace(
    demo.VALUES,
    conditions=demo.VALUES.conditions[1:3],
    movies_per_condition=1,
    counts={kind: 3 if kind in (demo.STATIC, demo.DYNAMIC) else 1 for kind in demo.VALUES.counts},
    height=96,
    half_width=96,
    beads=12,
    bead_frames=10,
)


def _rows(table: bytes) -> list[dict[str, str]]:
    return list(csv.DictReader(io.StringIO(table.decode("utf-8"))))


@pytest.fixture(scope="module")
def small(tmp_path_factory) -> Path:
    folder = tmp_path_factory.mktemp("demo") / "small"
    demo.write_dataset(folder, SMALL)
    return folder


@pytest.fixture(scope="module")
def truth() -> list[dict[str, str]]:
    """The truth table of the full dataset. It needs no movie."""
    return _rows(demo.truth_table())


def test_one_call_writes_each_file_and_a_manifest_of_them(small):
    manifest = json.loads((small / demo.MANIFEST_NAME).read_text(encoding="utf-8"))
    names = [entry["name"] for entry in manifest["files"]]
    assert names == demo.file_names(SMALL)
    assert sorted([*names, demo.MANIFEST_NAME]) == sorted(p.name for p in small.iterdir())
    for entry in manifest["files"]:
        assert entry == demo.manifest_entry(entry["name"], (small / entry["name"]).read_bytes())
    assert manifest["license"] == "CC-BY-4.0"


def test_a_second_run_gives_the_same_bytes_and_check_finds_a_difference(small, monkeypatch):
    manifest = small / demo.MANIFEST_NAME
    monkeypatch.setattr(demo, "MANIFEST_PATH", manifest)
    assert demo.check_dataset(SMALL) == []

    changed = json.loads(manifest.read_text(encoding="utf-8"))
    changed["files"][0]["sha256"] = "0" * 64
    changed["files"].append({"name": "other.tif", "bytes": 1, "sha256": "1" * 64})
    other = small.parent / "changed.json"
    other.write_text(json.dumps(changed), encoding="utf-8")
    monkeypatch.setattr(demo, "MANIFEST_PATH", other)
    problems = demo.check_dataset(SMALL)
    assert len(problems) == 2
    assert changed["files"][0]["name"] in problems[0]
    assert "other.tif" in problems[1]


def test_check_exits_with_1_on_a_problem(monkeypatch, capsys):
    monkeypatch.setattr(demo, "check_dataset", lambda: [])
    assert demo.main(["--check"]) == 0
    monkeypatch.setattr(demo, "check_dataset", lambda: ["stale: a.tif"])
    assert demo.main(["--check"]) == 1
    assert "stale: a.tif" in capsys.readouterr().err


def test_the_small_movies_show_what_the_truth_table_says(small):
    rows = _rows((small / demo.TRUTH_NAME).read_bytes())
    assert len(rows) == 2 * sum(SMALL.counts.values())
    for name in demo.file_names(SMALL)[:2]:
        with open_movie(small / name) as reader:
            assert reader.metadata.frame_time.value == pytest.approx(SMALL.frame_time_s)
            movie = np.asarray(reader.data).astype(float)
        assert movie.shape == (SMALL.frames, SMALL.height, 2 * SMALL.half_width)
        for row in (r for r in rows if r["movie"] == name):
            x, y = round(float(row["donor_x"])), round(float(row["donor_y"]))
            donor = movie[:, y, x] - SMALL.background
            end = [int(frame) for frame in row["donor_bleach_frames"].split()]
            lit = donor[: end[0]] if end else donor
            assert lit.mean() > 20, row
            if end and end[-1] < SMALL.frames - 20:
                assert abs(donor[end[-1] :].mean()) < 10, row


def test_tether_maps_the_small_beads_and_finds_the_small_molecules(small, tmp_path):
    bead_map = bead_map_from_file(small / demo.BEADS_NAME)
    assert not bead_map.registration_map.low_confidence
    name = demo.file_names(SMALL)[0]
    result = extract_movie(small / name, tmp_path / "small.tether")
    assert result.n_molecules >= 7


def test_the_full_truth_table_has_the_approved_design(truth):
    values = demo.VALUES
    assert values.movies_per_condition == 2
    conditions = Counter((row["construct"], row["ligand_nM"]) for row in truth)
    assert conditions == {
        (construct, ligand): 200 for construct in ("Demo-A", "Demo-B") for ligand in ("0", "100")
    }
    kinds = Counter((row["movie"], row["kind"]) for row in truth)
    assert len(kinds) == 8 * 6
    for (_, kind), count in kinds.items():
        assert count == (40 if kind in (demo.STATIC, demo.DYNAMIC) else 5)
    for row in truth:
        states = {"": 0, "0.3": 1, "0.7": 1}.get(row["fret_states"], 2)
        assert states == {demo.ONE_DYE: 0, demo.DYNAMIC: 2}.get(row["kind"], 1), row
        assert bool(row["fret_change_frames"]) == (row["kind"] == demo.DYNAMIC), row
        assert bool(row["brightness_change_frame"]) == (row["kind"] == demo.BRIGHTNESS), row
        assert len(row["acceptor_bleach_frames"].split()) == 2 or row["kind"] != demo.STEPS


def test_tether_reads_the_four_conditions_from_the_file_names():
    keys = {parse_filename(name).key for name in demo.file_names()[:8]}
    assert {(k.construct_variant, k.ligand, k.ligand_concentration) for k in keys} == {
        ("Demo-A", "Ligand", 0.0),
        ("Demo-A", "Ligand", 100.0),
        ("Demo-B", "Ligand", 0.0),
        ("Demo-B", "Ligand", 100.0),
    }


def test_each_condition_has_molecules_for_the_leakage_and_gamma_estimates(truth):
    """Ten or more whose acceptor bleaches with 20 or more frames left, the donor still on."""
    usable: Counter[str] = Counter()
    bleached = 0
    with_acceptor = [row for row in truth if row["kind"] != demo.ONE_DYE]
    for row in with_acceptor:
        acceptor = [int(frame) for frame in row["acceptor_bleach_frames"].split()]
        donor = [int(frame) for frame in row["donor_bleach_frames"].split()]
        bleached += bool(acceptor)
        last = donor[0] if donor else demo.VALUES.frames
        if row["kind"] in (demo.STATIC, demo.DYNAMIC) and acceptor:
            usable[row["condition"]] += last - acceptor[0] >= 20
    assert len(usable) == 4
    assert min(usable.values()) >= 10, usable
    assert bleached > len(with_acceptor) / 2


def test_the_ligand_and_the_construct_have_the_approved_effects():
    a0, a100, b0, b100 = demo.VALUES.conditions
    assert a100.high_share > 0.5 > a0.high_share
    assert (b0.high_share, b100.high_share) == (a0.high_share, a100.high_share)
    assert b0.dwell_low > a0.dwell_low and b100.dwell_high > a100.dwell_high


@pytest.mark.parametrize("name", demo.file_names())
def test_the_full_file_has_the_checksum_of_the_committed_manifest(name):
    committed = json.loads(demo.MANIFEST_PATH.read_text(encoding="utf-8"))
    assert [entry["name"] for entry in committed["files"]] == demo.file_names()
    if name == demo.BEADS_NAME:
        data = demo.bead_movie()
    elif name == demo.TRUTH_NAME:
        data = demo.truth_table()
    else:
        data = next(plan for plan in demo.plan_movies() if plan.name == name).draw(demo.VALUES)
    assert demo.manifest_entry(name, data) in committed["files"]
