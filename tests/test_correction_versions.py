# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""Frozen correction versions and "apply correction version" (#929).

Locks the acceptance criteria of #929:

* an approval writes a correction version that holds the factor records and the evidence
  table, and no later action changes it;
* corrected E is stamped with the version that made it;
* a project is approved, its evidence changes, it is approved again, and a result of the
  first version is calculated again with equal numbers;
* no version is deleted.

``tether status`` is locked in ``tests/test_cli_status.py``. Headless; runs in the base CI
matrix. No frozen oracle or tolerance is touched.
"""

from __future__ import annotations

import ast
import dataclasses
import json
import re
import subprocess
import sys
from pathlib import Path

import pytest

pytest.importorskip("numpy")
pytest.importorskip("h5py")

import h5py  # noqa: E402
import numpy as np  # noqa: E402

from test_project_gamma import _gamma_store  # noqa: E402, PLC2701
from tether.fret import corrected_fret  # noqa: E402
from tether.io.schema import SCHEMA_VERSION, TABLE  # noqa: E402
from tether.project import approvals  # noqa: E402
from tether.project import correction_states as cs  # noqa: E402
from tether.project import correction_versions as cv  # noqa: E402
from tether.project import leakage_factors as lf  # noqa: E402
from tether.project.core import Project  # noqa: E402
from tether.project.correct import (  # noqa: E402
    METHOD_APPARENT_UNAVAILABLE,
    METHOD_CORRECTED,
    METHOD_MANUAL,
    compute_corrected_fret,
)
from tether.project.gamma import compute_gamma  # noqa: E402
from tether.project.gamma_contributors import set_gamma_contributor  # noqa: E402
from tether.project.lock import LockedError  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
SOURCES = (
    ROOT / "src" / "tether" / "project" / "correction_versions.py",
    ROOT / "src" / "tether" / "services" / "correction_versions.py",
)
_QT = ("PySide6", "PySide2", "PyQt6", "PyQt5", "shiboken6", "qtpy", "pyqtgraph", "napari")

S = cs.CorrectionState
E = cs.CorrectionEvent
ME = cs.Actor.person("tester")
A, B = "cond-a", "cond-b"
REF = "donly-2026-10.tether, 41 donor-only molecules"


def _text(value: object) -> str:
    return value.decode("utf-8") if isinstance(value, bytes) else str(value)


def _conditions(path: Path, conditions: list[str]) -> None:
    with h5py.File(path, "r+") as f:
        table = f["molecules"][TABLE][:]
        for i, cond in enumerate(conditions):
            table["condition_id"][i] = cond
        f["molecules"][TABLE][:] = table


@pytest.fixture
def report(tmp_path: Path) -> Path:
    path = tmp_path / "gamma.json"
    path.write_text(json.dumps({"gamma": 1.2}), encoding="utf-8")
    (tmp_path / "gamma-contributors.png").write_bytes(b"\x89PNG fake")
    return path


def _confirm_factors(project: Project, report: Path, *conditions: str, alpha: float = 0.1) -> None:
    for cond in conditions:
        lf.set_leakage_factor(
            project,
            cond,
            alpha=alpha,
            source=lf.SOURCE_DONOR_ONLY,
            reference=REF,
            actor=ME,
            confirm=True,
            report=report,
        )


@pytest.fixture
def project(tmp_path: Path, report: Path) -> Project:
    """Twelve molecules of one condition with a γ pass: GAMMA_REVIEW, with α confirmed."""
    path = tmp_path / "v.tether"
    _gamma_store(path, n_mol=12, gamma_true=1.2, alpha=0.1)
    _conditions(path, [A] * 12)
    compute_gamma(path)
    proj = Project.open(path)
    proj.acquire_lock()
    _confirm_factors(proj, report, A)
    yield proj
    proj.release_lock()


def _molecules(path: Path) -> np.ndarray:
    with h5py.File(path, "r") as f:
        return f["molecules"][TABLE][()]


def _efficiency_now(path: Path) -> dict[str, np.ndarray]:
    """The corrected E of each molecule from the factors the molecules carry now."""
    out = {}
    with h5py.File(path, "r") as f:
        table = f["molecules"][TABLE][()]
        donor = f["traces"]["donor_corrected"][()]
        acceptor = f["traces"]["acceptor_corrected"][()]
    for i, row in enumerate(table):
        first, last = (int(v) for v in row["frame_range"])
        out[_text(row["molecule_id"])] = corrected_fret(
            donor[i, first:last],
            acceptor[i, first:last],
            alpha=float(row["alpha"]),
            gamma=float(row["gamma"]),
        )
    return out


def _raw_rows(path: Path) -> np.ndarray:
    with h5py.File(path, "r") as f:
        settings = f["settings"]
        return settings["correction_versions"][()] if "correction_versions" in settings else []


def _transitions(path: Path) -> list[cs.TransitionRecord]:
    return cs.read_correction_transitions(path)


# --- Qt-free ------------------------------------------------------------------------------------


def test_the_modules_import_no_qt_and_no_gui_module() -> None:
    names: set[str] = set()
    for source in SOURCES:
        for n in ast.walk(ast.parse(source.read_text(encoding="utf-8"))):
            if isinstance(n, ast.Import):
                names.update(a.name for a in n.names)
            elif isinstance(n, ast.ImportFrom) and n.module:
                names.add(n.module)
    assert {m for m in names if m.split(".")[0] in _QT or m.startswith("tether.gui")} == set()
    code = (
        "import sys, tether.project.correction_versions, tether.services.correction_versions\n"
        f"qt = {_QT!r}\n"
        "print([m for m in sys.modules if m.split('.')[0] in qt or m.startswith('tether.gui')])"
    )
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=True)
    assert out.stdout.strip() == "[]"


# --- an approval freezes a version --------------------------------------------------------------


def test_an_approval_writes_a_version_with_the_factor_records_and_the_evidence(
    project: Project,
) -> None:
    path = project.path
    assert cs.read_correction_state(path).state is S.GAMMA_REVIEW
    version = cv.approve_correction_version(project, ME)

    assert version.version == 1
    assert cs.read_correction_state(path).state is S.CALIBRATION_APPROVED
    last = _transitions(path)[-1]
    assert last.event is E.APPROVE
    assert last.detail["factor_version"] == "1"
    assert "correction version 1 frozen" in str(last.detail["note"])
    # The factor record of the condition (#926), confirmed, is frozen with the factors.
    (condition,) = version.conditions
    assert condition["condition_id"] == A
    record = condition["alpha_record"]
    assert record["version"] == 1 and record["alpha"] == 0.1
    assert record["source"] == lf.SOURCE_DONOR_ONLY and record["reference"] == REF
    assert record["confirmed_by"] == {"by": "person", "name": None}  # no name is frozen
    assert condition["gamma"] == pytest.approx(1.2, abs=0.05)
    # Each molecule's applied factors, as the molecules carry them.
    table = _molecules(path)
    assert set(version.molecules) == {_text(m) for m in table["molecule_id"]}
    for row in table:
        frozen = version.molecules[_text(row["molecule_id"])]
        assert frozen.alpha == float(row["alpha"]) and frozen.gamma == float(row["gamma"])
        assert frozen.method == METHOD_CORRECTED
        assert frozen.molecule_key == _text(row["molecule_key"])
    # The γ evidence table, a row for each examined molecule, and the decisions.
    assert len(version.evidence) == 12
    assert {r["molecule_key"] for r in version.evidence} == {
        _text(k) for k in table["molecule_key"]
    }
    assert version.decisions == ()
    assert version.approved_by == ME
    assert len(version.factors_sha256) == len(version.evidence_sha256) == 64


def test_the_store_stays_additive_and_needs_no_schema_change(project: Project) -> None:
    cv.approve_correction_version(project, ME)
    with h5py.File(project.path, "r") as f:
        assert int(f.attrs["schema_version"]) == SCHEMA_VERSION
        ds = f["settings"]["correction_versions"]
        assert ds.maxshape == (None,)
        assert ds.dtype == cv.VERSIONS_DTYPE


def test_an_approval_with_a_report_records_a_gamma_approval_of_each_condition(
    tmp_path: Path, report: Path
) -> None:
    path = tmp_path / "two.tether"
    _gamma_store(path, n_mol=24, gamma_true=1.2, alpha=0.1)
    _conditions(path, [A] * 12 + [B] * 12)
    compute_gamma(path)
    proj = Project.open(path)
    proj.acquire_lock()
    try:
        _confirm_factors(proj, report, A, B)
        before = len(approvals.read_approvals(path))
        cv.approve_correction_version(proj, ME, report=report)
    finally:
        proj.release_lock()
    added = approvals.read_approvals(path)[before:]
    assert [(a.step, a.subject) for a in added] == [("gamma.approve", A), ("gamma.approve", B)]
    assert set(added[0].report) == {"gamma.json", "gamma-contributors.png"}


def test_an_unreadable_report_is_refused_before_anything_is_written(
    project: Project, tmp_path: Path
) -> None:
    with pytest.raises(ValueError, match="report"):
        cv.approve_correction_version(project, ME, report=tmp_path / "missing.json")
    assert len(_raw_rows(project.path)) == 0
    assert cs.read_correction_state(project.path).state is S.GAMMA_REVIEW


def test_an_approval_is_refused_outside_gamma_review(tmp_path: Path) -> None:
    path = tmp_path / "start.tether"
    _gamma_store(path, n_mol=12)  # no γ pass: the project starts in APPARENT_REVIEW
    proj = Project.open(path)
    proj.acquire_lock()
    try:
        with pytest.raises(cs.CorrectionTransitionError, match="APPARENT_REVIEW"):
            cv.approve_correction_version(proj, ME)
    finally:
        proj.release_lock()
    assert len(_raw_rows(path)) == 0
    assert _transitions(path) == []


def test_a_condition_without_a_gamma_refuses_the_approval_and_publishes_nothing(
    tmp_path: Path, report: Path
) -> None:
    path = tmp_path / "withheld.tether"
    _gamma_store(path, n_mol=15, gamma_true=1.2, alpha=0.1)
    _conditions(path, [A] * 12 + [B] * 3)  # cond-b is below min_qualifying_traces
    compute_gamma(path)
    proj = Project.open(path)
    proj.acquire_lock()
    try:
        _confirm_factors(proj, report, A, B)
        n_transitions = len(_transitions(path))
        with pytest.raises(cs.CorrectionGuardError, match=r"cond-b None"):
            cv.approve_correction_version(proj, ME)
    finally:
        proj.release_lock()
    assert len(_raw_rows(path)) == 0
    assert len(_transitions(path)) == n_transitions
    assert cs.read_correction_state(path).state is S.GAMMA_REVIEW


def _replace_the_molecules(path: Path) -> None:
    """Write what a re-extraction leaves in /molecules: new ids, no factors and no method."""
    with h5py.File(path, "r+") as f:
        table = f["molecules"][TABLE][:]
        table["molecule_id"] = [f"mol-new-{i}" for i in range(len(table))]
        table["alpha"] = np.nan
        table["gamma"] = np.nan
        table["correction_method"] = ""
        f["molecules"][TABLE][:] = table


def test_a_gamma_from_before_a_re_extraction_is_not_approved(project: Project) -> None:
    """The γ of /settings/gamma was measured on molecules a re-extraction replaced.

    The new molecules carry no γ, so the approval waits for a γ pass; once one ran on them,
    the approval freezes them corrected and the version is applied.
    """
    from tether.services.correction_versions import approval_refusal

    path = project.path
    _replace_the_molecules(path)
    n_transitions = len(_transitions(path))
    refusal = approval_refusal(path)
    assert refusal is not None and "12 of its molecules carry no γ" in refusal
    with pytest.raises(cs.CorrectionGuardError, match="12 of its molecules carry no γ"):
        cv.approve_correction_version(project, ME)
    assert len(_raw_rows(path)) == 0
    assert len(_transitions(path)) == n_transitions
    assert cs.read_correction_state(path).state is S.GAMMA_REVIEW

    project.release_lock()
    with h5py.File(path, "r+") as f:  # the leakage pass gives the new molecules their α
        table = f["molecules"][TABLE][:]
        table["alpha"] = 0.1
        f["molecules"][TABLE][:] = table
    compute_gamma(path)
    project.acquire_lock()
    assert approval_refusal(path) is None
    version = cv.approve_correction_version(project, ME)
    assert set(version.molecules) == {f"mol-new-{i}" for i in range(12)}
    assert {m.method for m in version.molecules.values()} == {METHOD_CORRECTED}
    assert cv.apply_correction_version(project, ME).n_corrected == 12


def test_an_approval_sent_again_returns_the_version_it_froze(project: Project) -> None:
    first = cv.approve_correction_version(project, ME)
    again = cv.approve_correction_version(project, ME)
    assert again == first
    assert len(_raw_rows(project.path)) == 1


def test_an_unlocked_project_is_refused_and_nothing_is_written(project: Project) -> None:
    project.release_lock()
    with pytest.raises(LockedError):
        cv.approve_correction_version(project, ME)
    assert len(_raw_rows(project.path)) == 0
    project.acquire_lock()


# --- a missing bleedthrough factor refuses the approval (#1761) ---------------------------------

_MISSING = "each condition needs a confirmed bleedthrough factor (missing or not confirmed: {})"


def _two_conditions(path: Path) -> None:
    _gamma_store(path, n_mol=24, gamma_true=1.2, alpha=0.1)
    _conditions(path, [A] * 12 + [B] * 12)


def _refused_and_nothing_written(project: Project, missing: str, n_transitions: int) -> None:
    """The approval is refused naming ``missing``, and no version or transition is written."""
    from tether.services.correction_versions import approval_refusal

    path = project.path
    assert approval_refusal(path) == _MISSING.format(missing)
    with pytest.raises(cs.CorrectionGuardError, match=re.escape(_MISSING.format(missing))):
        cv.approve_correction_version(project, ME)
    assert len(_raw_rows(path)) == 0
    assert len(_transitions(path)) == n_transitions
    assert cs.read_correction_state(path).state is S.GAMMA_REVIEW


def test_a_missing_bleedthrough_factor_refuses_the_approval_from_the_start_state(
    tmp_path: Path, report: Path
) -> None:
    """A γ pass before the first transition opens the project in GAMMA_REVIEW (ADR-0131 §6).

    It never passed through BLEEDTHROUGH_REQUIRED, so its factors can be missing there; the
    approval names them and writes nothing until each one is set and confirmed.
    """
    path = tmp_path / "start.tether"
    _two_conditions(path)
    compute_gamma(path)
    assert _transitions(path) == []
    assert cs.read_correction_state(path).state is S.GAMMA_REVIEW
    assert lf.missing_leakage_factors(path) == [A, B]
    proj = Project.open(path)
    proj.acquire_lock()
    try:
        _refused_and_nothing_written(proj, "cond-a, cond-b", 0)
        _confirm_factors(proj, report, A)
        _refused_and_nothing_written(proj, "cond-b", 0)
        _confirm_factors(proj, report, B)
        version = cv.approve_correction_version(proj, ME)
    finally:
        proj.release_lock()
    assert version.version == 1
    assert cs.read_correction_state(path).state is S.CALIBRATION_APPROVED
    assert [c["alpha_record"]["confirmed_by"] is not None for c in version.conditions] == [
        True,
        True,
    ]


def test_a_hand_sent_bleedthrough_confirmation_does_not_open_the_approval(
    tmp_path: Path, report: Path
) -> None:
    """*confirm bleedthrough factor* sent with any α and source leaves the factors missing."""
    path = tmp_path / "hand.tether"
    _two_conditions(path)
    proj = Project.open(path)
    proj.acquire_lock()
    try:
        cs.send_event(proj, E.FINISH_INITIAL_CURATION, ME)
        cs.send_event(proj, E.CONFIRM_BLEEDTHROUGH, ME, alpha=0.07, source="typed by hand")
        assert cs.read_correction_state(path).state is S.GAMMA_REVIEW
        assert lf.missing_leakage_factors(path) == [A, B]
        proj.release_lock()
        compute_gamma(path)
        proj.acquire_lock()
        _refused_and_nothing_written(proj, "cond-a, cond-b", 2)
        _confirm_factors(proj, report, A, B)
        version = cv.approve_correction_version(proj, ME)
    finally:
        proj.release_lock()
    assert version.version == 1
    assert cs.read_correction_state(path).state is S.CALIBRATION_APPROVED


# --- a confirmed record's α that a molecule does not carry refuses the approval (#1795) ---------

_WAYS_OUT = (
    "apply the record's α as a manual α override and run the γ pass again, "
    "or set and confirm a record with the applied α"
)


def _off(named: str) -> str:
    return (
        "each molecule needs the α of its condition's confirmed bleedthrough factor "
        f"({named}): {_WAYS_OUT}"
    )


def _refused_off(project: Project, named: str) -> None:
    """The approval is refused naming ``named``, and no version or transition is written."""
    from tether.services.correction_versions import approval_refusal

    path = project.path
    n_transitions = len(_transitions(path))
    assert approval_refusal(path) == _off(named)
    with pytest.raises(cs.CorrectionGuardError, match=re.escape(_off(named))):
        cv.approve_correction_version(project, ME)
    assert len(_raw_rows(path)) == 0
    assert len(_transitions(path)) == n_transitions
    assert cs.read_correction_state(path).state is S.GAMMA_REVIEW


def test_a_record_alpha_the_molecules_do_not_carry_refuses_the_approval(
    tmp_path: Path, report: Path
) -> None:
    """The reproduction of #1795: a record of α 0.2 beside molecules that carry α 0.1.

    The second way out, a record with the applied α, opens the approval, and the version
    freezes that record.
    """
    path = tmp_path / "off.tether"
    _gamma_store(path, n_mol=12, gamma_true=1.2, alpha=0.1)
    _conditions(path, [A] * 12)
    compute_gamma(path)
    proj = Project.open(path)
    proj.acquire_lock()
    try:
        _confirm_factors(proj, report, A, alpha=0.2)
        _refused_off(
            proj,
            "cond-a: its record version 1 has α 0.2, and 12 of its molecules "
            "with frames carry another α (0.1)",
        )
        _confirm_factors(proj, report, A, alpha=0.1)
        version = cv.approve_correction_version(proj, ME)
    finally:
        proj.release_lock()
    assert version.conditions[0]["alpha_record"]["alpha"] == 0.1
    assert version.conditions[0]["alpha_record"]["version"] == 2
    assert {m.alpha for m in version.molecules.values()} == {0.1}


def test_the_record_alpha_applied_as_an_override_then_a_gamma_pass_opens_the_approval(
    tmp_path: Path, report: Path
) -> None:
    """The first way out: the record's α as a manual α override, then the γ pass again."""
    path = tmp_path / "override.tether"
    _gamma_store(path, n_mol=12, gamma_true=1.2, alpha=0.1)
    _conditions(path, [A] * 12)
    compute_gamma(path)
    proj = Project.open(path)
    proj.acquire_lock()
    try:
        _confirm_factors(proj, report, A, alpha=0.2)
        proj.release_lock()
        compute_corrected_fret(path, alpha_override=0.2, condition_id=A)
        compute_gamma(path)  # γ is measured on α-corrected intensities
        proj.acquire_lock()
        version = cv.approve_correction_version(proj, ME)
    finally:
        proj.release_lock()
    assert {m.alpha for m in version.molecules.values()} == {0.2}
    assert version.conditions[0]["alpha_record"]["alpha"] == 0.2


def test_one_molecule_off_the_record_alpha_by_the_last_bit_refuses_the_approval(
    project: Project,
) -> None:
    """Equality is exact, molecule by molecule, and adds no tolerance (decide-1795-alpha)."""
    near = float(np.nextafter(0.1, 1.0))
    with h5py.File(project.path, "r+") as f:
        table = f["molecules"][TABLE][:]
        table["alpha"][3] = near
        f["molecules"][TABLE][:] = table
    _refused_off(
        project,
        f"cond-a: its record version 1 has α 0.1, and 1 of its molecules with frames carries "
        f"another α ({near!r})",
    )


# --- apply correction version and the stamp -----------------------------------------------------


def test_applying_stamps_the_corrected_e_with_the_version(project: Project) -> None:
    path = project.path
    cv.approve_correction_version(project, ME)
    applied = cv.apply_correction_version(project, ME)

    assert applied == cv.AppliedVersion(1, 12, 0, 0, 0)
    assert cs.read_correction_state(path).state is S.CORRECTED_REVIEW
    last = _transitions(path)[-1]
    assert last.event is E.APPLY_CORRECTION and last.detail["correction_version"] == "1"
    with h5py.File(path, "r") as f:
        stamp = f["settings"]["correction"].attrs
        assert int(stamp["correction_version"]) == 1
        assert int(stamp["n_corrected"]) == 12
        assert not bool(stamp["apparent_e_only"])
    assert cv.applied_correction_version(path) == 1
    assert {_text(m) for m in _molecules(path)["correction_method"]} == {METHOD_CORRECTED}
    # A pass that rewrites a molecule's factor leaves the stamp, and the version no longer
    # makes the corrected E, so none is named.
    with h5py.File(path, "r+") as f:
        table = f["molecules"][TABLE][:]
        gamma = float(table["gamma"][0])
        table["gamma"][0] = gamma * 2
        f["molecules"][TABLE][:] = table
        assert int(f["settings"]["correction"].attrs["correction_version"]) == 1
    assert cv.applied_correction_version(path) is None
    with h5py.File(path, "r+") as f:
        table["gamma"][0] = gamma
        f["molecules"][TABLE][:] = table
    assert cv.applied_correction_version(path) == 1
    # A correction pass writes its own stamp, which names no version.
    compute_corrected_fret(path)
    assert cv.applied_correction_version(path) is None


def test_applying_gives_the_molecules_the_frozen_factors_back(project: Project) -> None:
    path = project.path
    version = cv.approve_correction_version(project, ME)
    with h5py.File(path, "r+") as f:  # a pass outside the machine moves a factor
        table = f["molecules"][TABLE][:]
        table["gamma"][0] = 9.0
        f["molecules"][TABLE][:] = table
    cv.apply_correction_version(project, ME)
    row = _molecules(path)[0]
    assert float(row["gamma"]) == version.molecules[_text(row["molecule_id"])].gamma


def test_only_the_approved_version_is_applied(project: Project) -> None:
    with pytest.raises(cs.CorrectionTransitionError, match="GAMMA_REVIEW"):
        cv.apply_correction_version(project, ME)
    cv.approve_correction_version(project, ME)
    with pytest.raises(ValueError, match="not the approved one"):
        cv.apply_correction_version(project, ME, version=2)
    assert cs.read_correction_state(project.path).state is S.CALIBRATION_APPROVED
    assert cv.applied_correction_version(project.path) is None


def _back_to_gamma_review(project: Project) -> None:
    """Apply the approved version, let the evidence change, and calculate again."""
    cv.apply_correction_version(project, ME)
    cs.send_event(project, E.CALIBRATION_EVIDENCE_CHANGES, ME)
    assert lf.calculate_again(project, ME).state is S.GAMMA_REVIEW


def test_a_new_version_clears_the_stale_marks_of_the_one_it_replaces(project: Project) -> None:
    """A re-extraction marks the versions in force; the next version made supersedes them.

    The versions record their inputs (ADR-0103 edges 7, 8 and 19), so ``tether status``
    stops naming a version once a new one is made from the same movies.
    """
    from tether.project import jobs
    from tether.project.readiness import read_project_readiness

    path = project.path
    first = cv.approve_correction_version(project, ME)
    cv.apply_correction_version(project, ME)
    (movie,) = first.trace_generations
    inputs = {(r.node, r.instance, r.upstream_node) for r in jobs.read_recorded_inputs(path)}
    assert inputs == {
        ("factor_version", "1", "trace_generation"),
        ("correction_version", "1", "factor_version"),
        ("correction_version", "1", "trace_generation"),
    }

    # What a re-extraction of the movie writes (#1284), without extracting it again.
    jobs.mark_stale_in(path, "trace_generation", movie, "gen-new", guards_hold=(7,))
    cs.mark_traces_replaced_in(path, movie_id=movie, generation_id="gen-new")
    stale = {s.item for s in read_project_readiness(path).stale}
    assert {"Bleedthrough factor and gamma version 1", "Correction version 1"} <= stale
    assert cs.read_correction_state(path).state is S.CALIBRATION_STALE

    assert lf.calculate_again(project, ME).state is S.GAMMA_REVIEW
    cv.approve_correction_version(project, ME)
    cv.apply_correction_version(project, ME)
    stale = {s.item for s in read_project_readiness(path).stale}
    assert not {r for r in stale if r.endswith((" version 1", " version 2"))}
    assert cs.send_event(project, E.FINISH_REVIEW, ME).state is S.ANALYSIS_READY


def test_no_version_is_applied_once_the_molecules_no_longer_carry_it(
    project: Project, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A new trace generation, or a molecule outside the version off apparent E, un-names it."""
    from tether.io import generations

    path = project.path
    version = cv.approve_correction_version(project, ME)
    cv.apply_correction_version(project, ME)
    assert cv.applied_correction_version(path) == 1
    (movie,) = version.trace_generations

    # A re-extraction gives the movie a new active generation and leaves the stamp.
    real = generations.generations_in

    def regenerated(f):  # noqa: ANN001, ANN202
        return [
            dataclasses.replace(g, generation_id="gen-new") if g.movie_id == movie else g
            for g in real(f)
        ]

    monkeypatch.setattr(generations, "generations_in", regenerated)
    assert cv.applied_correction_version(path) is None
    monkeypatch.undo()
    assert cv.applied_correction_version(path) == 1

    # A molecule the version does not hold that carries a correction of its own.
    with h5py.File(path, "r+") as f:
        table = f["molecules"][TABLE][:]
        table["molecule_id"][0] = "mol-not-frozen"
        f["molecules"][TABLE][:] = table
    assert _text(_molecules(path)["correction_method"][0]) == METHOD_CORRECTED
    assert cv.applied_correction_version(path) is None
    with h5py.File(path, "r+") as f:
        table["correction_method"][0] = METHOD_APPARENT_UNAVAILABLE
        f["molecules"][TABLE][:] = table
    assert cv.applied_correction_version(path) == 1


def test_a_repeated_apply_after_an_apparent_e_pass_is_refused(project: Project) -> None:
    """A retry returns the counts only while the stamp names the version the molecules carry.

    An apparent-E-only correction pass writes a stamp with no version and sends no event, so
    the version is no longer applied and a retry must not report it (#1791).
    """
    path = project.path
    cv.approve_correction_version(project, ME)
    first = cv.apply_correction_version(project, ME)
    assert cv.apply_correction_version(project, ME) == first  # the retry right after
    compute_corrected_fret(path, apparent_e_only=True)
    assert cv.applied_correction_version(path) is None
    n_transitions = len(_transitions(path))
    with pytest.raises(cs.CorrectionTransitionError, match="version 1 is no longer applied"):
        cv.apply_correction_version(project, ME)
    with pytest.raises(cs.CorrectionTransitionError, match="version 1 is no longer applied"):
        cv.apply_correction_version(project, ME, version=1)
    assert len(_transitions(path)) == n_transitions


def test_a_version_is_numbered_above_an_approval_sent_by_hand(project: Project) -> None:
    """An *approve* sent by hand stores no version row and can be marked stale.

    A re-extraction marks ``factor_version`` 1 of a hand-sent approval stale. The next frozen
    version takes 2, so *finish review* does not match the old mark once it is applied (#1791).
    """
    from tether.io import generations

    path = project.path
    cs.send_event(project, E.APPROVE, ME, gamma=1.2, factor_version="1")
    cs.send_event(project, E.APPLY_CORRECTION, ME, correction_version="1")
    (movie,) = {g.movie_id for g in generations.read_generations(path)}
    # What a re-extraction of the movie writes (#1284), without extracting it again.
    from tether.project import jobs

    jobs.mark_stale_in(path, "trace_generation", movie, "gen-new", guards_hold=(7,))
    cs.mark_traces_replaced_in(path, movie_id=movie, generation_id="gen-new")
    assert {(m.node, m.instance) for m in jobs.read_stale_marks(path)} >= {("factor_version", "1")}
    assert lf.calculate_again(project, ME).state is S.GAMMA_REVIEW

    version = cv.approve_correction_version(project, ME)
    assert version.version == 2
    assert _transitions(path)[-1].detail["factor_version"] == "2"
    assert cv.apply_correction_version(project, ME).version == 2
    assert cs.send_event(project, E.FINISH_REVIEW, ME).state is S.ANALYSIS_READY


def test_a_changed_row_of_another_version_does_not_stop_this_one(project: Project) -> None:
    path = project.path
    cv.approve_correction_version(project, ME)
    _back_to_gamma_review(project)
    with h5py.File(path, "r+") as f:  # version 1 is changed by hand
        rows = f["settings"]["correction_versions"][:]
        rows["evidence"][0] = _text(rows["evidence"][0]).replace("true", "false", 1)
        f["settings"]["correction_versions"][:] = rows

    assert cv.approve_correction_version(project, ME).version == 2
    assert cv.apply_correction_version(project, ME).version == 2
    assert cv.read_correction_version(path, 2).version == 2
    with pytest.raises(ValueError, match="correction version 1 do not match"):
        cv.read_correction_version(path, 1)
    with pytest.raises(ValueError, match="correction version 1 do not match"):
        cv.read_correction_versions(path)


def test_a_condition_whose_movies_carry_different_manual_gammas_is_approved(
    tmp_path: Path, report: Path
) -> None:
    """Two movies of one condition can take different overrides (#624)."""
    path = tmp_path / "two.tether"
    _gamma_store(path, n_mol=12, gamma_true=1.2, alpha=0.1)
    _conditions(path, [A] * 12)
    with h5py.File(path, "r+") as f:
        table = f["molecules"][TABLE][:]
        first = _text(table["movie_id"][0])
        table["movie_id"][6:] = "mov-2"
        f["molecules"][TABLE][:] = table
    compute_gamma(path)
    compute_corrected_fret(path, movie_id=first, gamma_override=1.4, condition_id=A)
    compute_corrected_fret(path, movie_id="mov-2", gamma_override=1.5, condition_id=A)
    proj = Project.open(path)
    proj.acquire_lock()
    try:
        _confirm_factors(proj, report, A)
        version = cv.approve_correction_version(proj, ME)
    finally:
        proj.release_lock()
    (condition,) = version.conditions
    assert condition["gamma"] is None and condition["gamma_manual"] == [1.4, 1.5]
    assert {m.method for m in version.molecules.values()} == {METHOD_MANUAL}
    assert "cond-a 1.4/1.5" in str(_transitions(path)[-1].detail["note"])


def test_a_result_is_calculated_again_in_a_subset_export(project: Project) -> None:
    """A subset export has no /movies rows, so it holds no generation to compare."""
    from tether.project.export import export_subset_tether

    version = cv.approve_correction_version(project, ME)
    cv.apply_correction_version(project, ME)
    molecule_id = next(iter(version.molecules))
    expected = cv.version_efficiency(project.path, 1, molecule_id)
    out = project.path.with_name("subset.tether")
    export_subset_tether(project, out)
    with h5py.File(out, "r") as f:
        assert f["movies"][TABLE].shape == (0,)
    np.testing.assert_array_equal(cv.version_efficiency(out, 1, molecule_id), expected)


def test_a_subset_export_of_replaced_molecules_names_no_applied_version(
    project: Project,
) -> None:
    """A subset export holds no generation to compare, nor the movies a version froze.

    It keeps the stamp, so a molecule of a frozen movie that the version does not hold (one
    of a later generation, for all the subset can tell) means no version is applied.
    """
    from tether.project.export import export_subset_tether

    path = project.path
    cv.approve_correction_version(project, ME)
    cv.apply_correction_version(project, ME)
    frozen = path.with_name("frozen.tether")
    export_subset_tether(project, frozen)
    assert cv.applied_correction_version(frozen) == 1

    _replace_the_molecules(path)
    replaced = path.with_name("replaced.tether")
    export_subset_tether(project, replaced)
    with h5py.File(replaced, "r") as f:
        assert f["movies"][TABLE].shape == (0,)
        assert f["settings"]["correction"].attrs[cv.STAMP_ATTR] == 1
    assert cv.applied_correction_version(replaced) is None


def test_applying_sent_again_changes_nothing(project: Project) -> None:
    cv.approve_correction_version(project, ME)
    first = cv.apply_correction_version(project, ME)
    n_transitions = len(_transitions(project.path))
    assert cv.apply_correction_version(project, ME) == first
    assert cv.apply_correction_version(project, ME, version=1) == first
    assert len(_transitions(project.path)) == n_transitions


def test_a_molecule_the_version_does_not_hold_stays_in_apparent_e(project: Project) -> None:
    path = project.path
    cv.approve_correction_version(project, ME)
    with h5py.File(path, "r+") as f:  # a molecule that came after the approval
        table = f["molecules"][TABLE][:]
        table["molecule_id"][0] = "mol-added-after-the-approval"
        f["molecules"][TABLE][:] = table
    applied = cv.apply_correction_version(project, ME)
    assert applied.n_not_frozen == 1 and applied.n_apparent == 1 and applied.n_corrected == 11
    assert _text(_molecules(path)["correction_method"][0]) == METHOD_APPARENT_UNAVAILABLE


def test_a_manual_factor_stays_manual_in_the_version(tmp_path: Path, report: Path) -> None:
    path = tmp_path / "manual.tether"
    _gamma_store(path, n_mol=12, gamma_true=1.2, alpha=0.1)
    _conditions(path, [A] * 12)
    compute_gamma(path)
    compute_corrected_fret(path, gamma_override=1.5, condition_id=A)  # a person's γ (#361)
    proj = Project.open(path)
    proj.acquire_lock()
    try:
        _confirm_factors(proj, report, A)
        version = cv.approve_correction_version(proj, ME)
        applied = cv.apply_correction_version(proj, ME)
    finally:
        proj.release_lock()
    assert {m.method for m in version.molecules.values()} == {METHOD_MANUAL}
    assert {m.gamma for m in version.molecules.values()} == {1.5}
    assert version.conditions[0]["gamma_source"] == "manual"
    assert applied.n_manual == 12
    assert {_text(m) for m in _molecules(path)["correction_method"]} == {METHOD_MANUAL}


# --- a result of the first version, calculated again --------------------------------------------


def test_a_result_of_the_first_version_is_calculated_again_with_equal_numbers(
    project: Project,
) -> None:
    path = project.path
    first = cv.approve_correction_version(project, ME)
    cv.apply_correction_version(project, ME)
    results = _efficiency_now(path)  # the corrected E that version 1 made
    raw_first = bytes(_raw_rows(path)[0]["factors"]) + bytes(_raw_rows(path)[0]["evidence"])

    # The evidence changes: a person excludes a contributor, and γ is estimated again.
    excluded = first.molecules[next(iter(first.molecules))].molecule_key
    set_gamma_contributor(project, excluded, include=False, reason="two steps", actor=ME)
    assert cs.read_correction_state(path).state is S.CALIBRATION_STALE
    assert lf.calculate_again(project, ME).state is S.GAMMA_REVIEW
    second = cv.approve_correction_version(project, ME)
    cv.apply_correction_version(project, ME)

    assert second.version == 2
    assert cv.applied_correction_version(path) == 2
    for molecule_id, result in results.items():
        np.testing.assert_array_equal(cv.version_efficiency(path, 1, molecule_id), result)
    assert any(not np.array_equal(cv.version_efficiency(path, 2, m), r) for m, r in results.items())
    # No later action changed the first version: its row and its evidence are as frozen.
    assert bytes(_raw_rows(path)[0]["factors"]) + bytes(_raw_rows(path)[0]["evidence"]) == (
        raw_first
    )
    assert cv.read_correction_version(path, 1) == first
    included = {r["molecule_key"]: r["included"] for r in first.evidence}
    assert included[excluded] is True
    assert {r["molecule_key"]: r["included"] for r in second.evidence}[excluded] is False
    assert [d["molecule_key"] for d in second.decisions] == [excluded]
    # The frozen documents name no person, so an anonymized export leaks none: the
    # decision's maker stays in its append-only table, the approver in the row's actor.
    assert [(d["by"], d["actor"]) for d in second.decisions] == [("person", None)]
    raw = _raw_rows(path)
    assert {_text(a) for a in raw["actor"]} == {ME.name}
    assert all(
        ME.name.encode() not in bytes(raw[k][i])
        for k in ("factors", "evidence")
        for i in range(len(raw))
    )


def test_a_result_is_not_made_from_the_traces_of_a_later_generation(
    project: Project, monkeypatch: pytest.MonkeyPatch
) -> None:
    from tether.io import generations

    version = cv.approve_correction_version(project, ME)
    molecule_id = next(iter(version.molecules))
    real = generations.generations_in

    def later(f: object, movie_id: str | None = None) -> list[object]:
        return [dataclasses.replace(g, generation_id="gen-later") for g in real(f, movie_id)]

    monkeypatch.setattr(generations, "generations_in", later)
    with pytest.raises(ValueError, match="later generation"):
        cv.version_efficiency(project.path, 1, molecule_id)


def test_a_re_extraction_published_during_a_recalculation_is_not_a_missing_molecule(
    project: Project, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The version, the generation and the traces are read in one open (#1791).

    A re-extraction that publishes while the result is calculated again is not read at all,
    so the old molecule is never reported missing; a call after it raises the generation
    ``ValueError``. The publish is simulated by sending every later open of the project to
    a copy whose molecules a re-extraction replaced.
    """
    import shutil

    from tether.io import generations

    path = project.path
    version = cv.approve_correction_version(project, ME)
    cv.apply_correction_version(project, ME)
    molecule_id = next(iter(version.molecules))
    expected = cv.version_efficiency(path, 1, molecule_id)
    replaced = path.with_name("replaced.tether")
    shutil.copy(path, replaced)
    _replace_the_molecules(replaced)

    published: list[bool] = []
    real_generations = generations.generations_in
    real_file = h5py.File

    def generations_in(f, movie_id=None):  # noqa: ANN001, ANN202
        out = real_generations(f, movie_id)
        if Path(f.filename).resolve() == replaced.resolve():
            out = [dataclasses.replace(g, generation_id="gen-new") for g in out]
        published.append(True)  # the re-extraction publishes once the generation is read
        return out

    def opener(name, *args, **kwargs):  # noqa: ANN001, ANN002, ANN003, ANN202
        same = Path(name).resolve() == path.resolve()
        return real_file(replaced if published and same else name, *args, **kwargs)

    monkeypatch.setattr(generations, "generations_in", generations_in)
    monkeypatch.setattr(h5py, "File", opener)
    np.testing.assert_array_equal(cv.version_efficiency(path, 1, molecule_id), expected)
    assert published
    with pytest.raises(ValueError, match="later generation"):
        cv.version_efficiency(path, 1, molecule_id)


# --- no version is changed or deleted -----------------------------------------------------------


def test_no_version_is_deleted_and_a_changed_one_is_refused_on_read(project: Project) -> None:
    path = project.path
    cv.approve_correction_version(project, ME)
    _back_to_gamma_review(project)
    cv.approve_correction_version(project, ME)
    compute_gamma(path)  # passes outside the machine leave the versions as they are
    compute_corrected_fret(path)
    assert [v.version for v in cv.read_correction_versions(path)] == [1, 2]
    assert not [name for name in dir(cv) if "delete" in name or "remove" in name]

    with h5py.File(path, "r+") as f:
        rows = f["settings"]["correction_versions"][:]
        rows["factors"][0] = _text(rows["factors"][0]).replace('"gamma":1', '"gamma":2')
        f["settings"]["correction_versions"][:] = rows
    with pytest.raises(ValueError, match="do not match their SHA-256"):
        cv.read_correction_versions(path)
