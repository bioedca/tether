# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""A model scan against the maintainer's tMAVEN script, on a real sidecar (#937, ADR-0181).

``tests/fixtures/scan/tmaven_state_scan.py`` fits the open dataset of tMAVEN at several state
counts. Here its own ``main`` runs in the sidecar on a public trace set (the RF2-core SMD of
``tests/fixtures/PROVENANCE.md``), and ``tether scan run`` fits a project that holds the same
traces and windows, with the same settings and seed. The scores and state means must agree
within the frozen tolerance of the parity tests (``schema/parity_tolerance.json``).

The script has no seed of its own, so the child below seeds the random streams before each fit,
as the sidecar runner does for a scan. The script is not changed.
"""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

import numpy as np
import pytest

from _analysis_store import build_store_with_channels
from _sidecar_gate import SIDECAR, requires_sidecar
from tether.idealize import _sidecar_runner, read_smd, write_smd
from tether.idealize import scan as rules
from tether.idealize.parity import load_frozen_tolerance
from tether.idealize.smd import DEFAULT_GROUP
from tether.imaging.extract import read_molecules
from tether.project import analysis_sets as sets
from tether.project import scan as store
from tether.project.correction_states import Actor, AnalysisMode
from tether.services import scan as service

pytestmark = pytest.mark.sidecar

FIXTURES = Path(__file__).parent / "fixtures"
SMD = FIXTURES / "rf2_core_wtprensec_smd.hdf5"
SCRIPT = FIXTURES / "scan" / "tmaven_state_scan.py"
TOLERANCE = Path(__file__).parents[1] / "schema" / "parity_tolerance.json"
SEED = 11
#: The first molecules of the trace set, so that no test takes long.
N_MOLECULES = 40
NSTATES = (1, 2, 3, 4, 5)

#: Run by the sidecar interpreter: RUNNER SCRIPT SMD GROUP FOLDER SEED.
_CHILD = """
import importlib.util, json, os, sys
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ["MPLBACKEND"] = "Agg"

def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module

runner_path, script_path, smd, group, folder, seed = sys.argv[1:]
runner, script = load("runner", runner_path), load("script", script_path)
from tmaven.maven import maven_class
maven = maven_class()
defaults = {k: maven.prefs[k] for k in maven.prefs.keys() if k.startswith("modeler.")}
maven.io.load_smdtmaven_hdf5(smd, group)
maven.prefs["modeler.dtype"] = "FRET"
maven.prefs["ncpu"] = 1
fit = maven.modeler.run_vbconhmm

def seeded():
    runner.seed_random_streams(int(seed))
    fit()

maven.modeler.run_vbconhmm = seeded
script.OUTPUT_DIR = folder
_, rows = script.main(maven)
means = [sorted(float(v) for v in m.mean) for m in maven.modeler.models]
out = {"rows": rows, "means": means, "defaults": defaults}
with open(os.path.join(folder, "out.json"), "w") as fh:
    json.dump(out, fh, default=lambda v: v.item())
"""


def _traces() -> tuple[np.ndarray, list[tuple[int, int]]]:
    smd = read_smd(SMD)
    windows = [(int(a), int(b)) for a, b in zip(smd.pre_list, smd.post_list, strict=True)]
    return smd.raw[:N_MOLECULES], windows[:N_MOLECULES]


@pytest.fixture(scope="module")
def script(tmp_path_factory: pytest.TempPathFactory) -> dict:
    """What the maintainer's script gives for the public traces."""
    folder = tmp_path_factory.mktemp("script")
    raw, windows = _traces()
    pre, post = np.array(windows).T
    smd = write_smd(folder / "traces.hdf5", raw, pre_list=pre, post_list=post)
    argv = [_sidecar_runner.__file__, SCRIPT, smd, DEFAULT_GROUP, folder, SEED]
    command = [str(SIDECAR), "-c", _CHILD, *map(str, argv)]
    done = subprocess.run(command, capture_output=True, text=True, timeout=600, check=False)
    assert done.returncode == 0, done.stderr[-3000:]
    return json.loads((folder / "out.json").read_text(encoding="utf-8"))


def _project(folder: Path) -> Path:
    """A project with the public traces and windows, in a frozen analysis set."""
    raw, windows = _traces()
    project, keys = build_store_with_channels(folder, raw[..., 0], raw[..., 1], windows=windows)
    person = Actor.person("A. Curator")
    members = {sets.OWNER: tuple(keys)}
    definition = sets.AnalysisSetDefinition("RF2", AnalysisMode.APPARENT, members, kinetic=False)
    project.acquire_lock()
    try:
        saved = sets.save_analysis_set(project, definition, person)
        sets.freeze_analysis_set(project, saved.set_id, person)
    finally:
        project.release_lock()
    assert len(read_molecules(project.path)) == len(raw)
    return project.path


@requires_sidecar
def test_a_scan_gives_the_table_of_the_script(script, tmp_path) -> None:
    path = _project(tmp_path)
    request = service.ScanRequest(
        project=str(path),
        analysis_set="RF2",
        nstates=NSTATES,
        seed=SEED,
        sidecar_python=str(SIDECAR),
    )
    result = service.run(request)
    assert result.failed == ()
    tolerance = load_frozen_tolerance(TOLERANCE)
    assert [r["nstates"] for r in script["rows"]] == list(NSTATES)
    for row, theirs, means in zip(result.rows, script["rows"], script["means"], strict=True):
        ours = row.values
        for column in ("tmaven_type", "nstates", "nstates_fit", "score_type", "best"):
            assert ours[column] == theirs[column], column
        for column in ("sd_source", "n_molecules", "n_frames"):
            assert ours[column] == theirs[column], column
        delta = abs(ours["score"] - theirs["score"]) / abs(theirs["score"])
        assert delta <= tolerance["relative_elbo_max"]
        worst = np.abs(np.subtract(ours["means"], means)).max()
        assert worst <= tolerance["state_mean_abs_delta_max"]
        for column in ("sds", "populations"):  # the script writes four digits
            text = [float(v) for v in theirs[column].split()]
            np.testing.assert_allclose(
                ours[column], text, atol=tolerance["state_mean_abs_delta_max"]
            )
    assert len(store.read_scan_candidates(path)) == len(NSTATES)


@requires_sidecar
def test_the_settings_of_a_scan_have_the_defaults_of_tmaven(script) -> None:
    for family in rules.SCAN_FAMILIES:
        for name, value in rules.tmaven_prefs(rules.scan_settings(family)).items():
            theirs = script["defaults"][name]
            assert (value, type(value)) == (theirs, type(theirs)), name


#: Every family but ``vbconhmm``, which the first test fits, in scans that are short.
GROUPS = (
    ("ebhmm", "vbgmm", "kmeans_vbhmm", "vbfret"),
    ("kmeans", "mlgmm", "mlhmm"),
    ("kmeans_mlhmm", "threshold_vbhmm", "threshold_vbconhmm"),
)


@pytest.fixture(params=GROUPS, ids=lambda families: families[0])
def families(request) -> tuple[str, ...]:
    """Families of one scan. A fixture, because the gate's stand-in takes no argument."""
    return request.param


@requires_sidecar
def test_each_family_fits_in_a_scan(tmp_path, families) -> None:
    assert {"vbconhmm", *(f for group in GROUPS for f in group)} == set(service.FAMILIES)
    path = _project(tmp_path)
    request = service.ScanRequest(
        project=str(path),
        analysis_set="RF2",
        families=families,
        nstates=(2,),
        # No family of the second group reads a restart count.
        settings=("maxiters=20", *(() if "kmeans" in families else ("nrestarts=1",))),
        seed=SEED,
        sidecar_python=str(SIDECAR),
    )
    result = service.run(request)
    assert [f.error for f in result.fits] == [""] * len(families)
    for row in result.rows:
        family = row.values["model"]
        assert (row.values["score"] is None) == (family == "kmeans")
        assert row.values["score"] is None or np.isfinite(row.values["score"])
        assert len(row.values["means"]) == (0 if family in ("vbfret", "mlhmm") else 2)
        assert np.isfinite(row.values["sds"]).all()
