# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""The Qt-free evidence and reports of the three correction review pages (#930).

The bleedthrough, γ and blocked pages of the application read their evidence through
``tether.services.correction_evidence`` and write their reports with its ``write_report``,
which ``tether correct`` (#656) is to call too. These tests lock what each read returns,
that a report is a JSON file and a PNG beside it that an approval accepts as evidence, that
two writes of the same project give equal files, and what the γ page's service command
refuses before it writes. Headless; runs in the base CI matrix.
"""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
from datetime import UTC, datetime
from pathlib import Path

import pytest

pytest.importorskip("numpy")
pytest.importorskip("h5py")

import h5py  # noqa: E402
import numpy as np  # noqa: E402

from test_correction_versions import A, B, _conditions, _confirm_factors  # noqa: E402
from test_leakage_factors import _store  # noqa: E402, PLC2701
from test_project_gamma import _gamma_store  # noqa: E402, PLC2701
from tether.project import correction_states as cs  # noqa: E402
from tether.project.approvals import report_files  # noqa: E402
from tether.project.core import Project  # noqa: E402
from tether.project.gamma import compute_gamma  # noqa: E402
from tether.project.gamma_contributors import read_gamma_contributor_decisions  # noqa: E402
from tether.services import correction_evidence as ce  # noqa: E402
from tether.services.base import CommandFailed, RequestRefused  # noqa: E402
from tether.services.correction_versions import approve_corrections  # noqa: E402


@pytest.fixture
def report(tmp_path: Path) -> Path:
    path = tmp_path / "given.json"
    path.write_text(json.dumps({"alpha": 0.1}), encoding="utf-8")
    return path


@pytest.fixture
def gamma_project(tmp_path: Path, report: Path) -> Project:
    """Twelve molecules of cond-a and three of cond-b with a γ pass, α confirmed for both."""
    path = tmp_path / "g.tether"
    _gamma_store(path, n_mol=15, gamma_true=1.2, alpha=0.1)
    _conditions(path, [A] * 12 + [B] * 3)
    compute_gamma(path)
    proj = Project.open(path)
    proj.acquire_lock()
    _confirm_factors(proj, report, A, B)
    yield proj
    proj.release_lock()


def test_the_module_imports_no_qt() -> None:
    code = (
        "import sys; import tether.services.correction_evidence; "
        "bad = [m for m in sys.modules if m.split('.')[0] in ('PySide6', 'pyqtgraph', 'PyQt5')"
        " or m.startswith('tether.gui')]; print(bad)"
    )
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=True)
    assert out.stdout.strip() == "[]"


def test_the_bleedthrough_page_names_each_condition_and_its_missing_factor(
    tmp_path: Path, report: Path
) -> None:
    path = tmp_path / "b.tether"
    _store(path, [A, A, B])
    evidence = ce.bleedthrough_evidence(path)
    assert [(c.condition_id, c.n_molecules) for c in evidence.conditions] == [(A, 2), (B, 1)]
    assert evidence.missing == (A, B)
    assert all(c.estimate is None and c.factor is None for c in evidence.conditions)

    proj = Project.open(path)
    proj.acquire_lock()
    try:
        _confirm_factors(proj, report, A, alpha=0.07)
    finally:
        proj.release_lock()
    evidence = ce.bleedthrough_evidence(path)
    assert evidence.missing == (B,)
    (first, _second) = evidence.conditions
    assert first.factor is not None and first.factor.alpha == pytest.approx(0.07)
    assert first.factor.confirmed and not first.missing


def test_the_gamma_page_shows_each_contributor_and_why_approval_waits(
    gamma_project: Project,
) -> None:
    evidence = ce.gamma_evidence(gamma_project.path)
    assert len(evidence.contributors) == 15
    assert {c.condition_id for c in evidence.contributors} == {A, B}
    first = evidence.contributors[0]
    assert first.included and first.decided_by == "" and first.gamma is not None
    assert first.pre_window[0] < first.pre_window[1] <= first.post_window[0] < first.post_window[1]
    assert evidence.minimum is not None and evidence.minimum > 3
    # cond-b has three contributors, under the minimum, so its γ is withheld.
    assert [(c.condition_id, c.gamma is None) for c in evidence.conditions] == [
        (A, False),
        (B, True),
    ]
    assert not evidence.valid
    assert evidence.refusal is not None and "cond-b" in evidence.refusal


def test_a_contributor_trace_holds_its_intensities_and_windows(gamma_project: Project) -> None:
    key = ce.gamma_evidence(gamma_project.path).contributors[0].molecule_key
    trace = ce.contributor_trace(gamma_project.path, 0)
    assert trace.molecule_key == key and trace.layer == "corrected"
    assert trace.donor.shape == trace.acceptor.shape and trace.donor.size > trace.post_window[1] - 1
    with pytest.raises(KeyError, match="not a row of the γ evidence table"):
        ce.contributor_trace(gamma_project.path, 99)


def test_two_molecules_that_share_a_key_keep_their_own_trace(tmp_path: Path) -> None:
    import h5py
    import numpy as np

    from tether.io.schema import TABLE

    path = tmp_path / "dup.tether"
    _gamma_store(path, n_mol=12, gamma_true=1.2, alpha=0.1)
    with h5py.File(path, "r+") as f:
        table = f["molecules"][TABLE][:]
        table["molecule_key"][5] = table["molecule_key"][2]  # a quantized-coordinate collision
        f["molecules"][TABLE][...] = table
    compute_gamma(path)

    evidence = ce.gamma_evidence(path)
    assert [c.molecule_row for c in evidence.contributors] == list(range(12))
    first, second = evidence.contributors[2], evidence.contributors[5]
    assert first.molecule_key == second.molecule_key
    with h5py.File(path, "r") as f:
        donor = f["traces"]["donor_corrected"][()]
    assert np.array_equal(ce.contributor_trace(path, 2).donor, donor[2])
    assert np.array_equal(ce.contributor_trace(path, 5).donor, donor[5])
    assert not np.array_equal(donor[2], donor[5])


def test_a_molecule_the_gamma_pass_skipped_takes_no_contributor(tmp_path: Path) -> None:
    import h5py
    import numpy as np

    from tether.io.schema import TABLE

    path = tmp_path / "skip.tether"
    _gamma_store(path, n_mol=12, gamma_true=1.2, alpha=0.1)
    with h5py.File(path, "r+") as f:
        table = f["molecules"][TABLE][:]
        table["molecule_key"][3] = table["molecule_key"][2]  # same key, same step
        table["frame_range"][2] = (0, 0)  # the γ pass skips an empty frame range
        f["molecules"][TABLE][...] = table
    compute_gamma(path)

    evidence = ce.gamma_evidence(path)
    assert [c.molecule_row for c in evidence.contributors] == [0, 1, *range(3, 12)]
    with h5py.File(path, "r") as f:
        donor = f["traces"]["donor_corrected"][()]
    assert np.array_equal(ce.contributor_trace(path, 2).donor, donor[3])


def _scan_rows(
    keys: list[str],
    steps: list[int],
    examined: list[bool],
    with_alpha: list[bool],
    entries: list[tuple[str, int]],
) -> list[int]:
    """The match as #930 wrote it: a scan of the molecules after the floor for each entry."""
    rows: list[int] = []
    after = 0
    for key, step in entries:
        same = [i for i in range(after, len(keys)) if keys[i] == key and examined[i]]
        ranked = sorted(same, key=lambda i: (steps[i] != step, not with_alpha[i], i))
        row = ranked[0] if ranked else -1
        rows.append(row)
        if row >= 0:
            after = row + 1
    return rows


@pytest.mark.parametrize("seed", range(40))
def test_the_one_pass_match_gives_what_the_scan_gave(seed: int) -> None:
    """#1822: the indexed match agrees with the scan it replaces, shared keys and gaps included."""
    import random

    rng = random.Random(seed)
    n = rng.randint(0, 60)
    keys = [f"k{rng.randint(0, max(1, n // 4))}" for _ in range(n)]
    steps = [rng.choice((30, 40, 50)) for _ in range(n)]
    examined = [rng.random() > 0.15 for _ in range(n)]
    with_alpha = [rng.random() > 0.2 for _ in range(n)]
    # Mostly a subsequence of the molecules, as the γ pass writes; some entries name a key or a
    # step that no molecule after the floor has, as after an edit since the pass.
    entries = [(keys[i], steps[i]) for i in range(n) if rng.random() > 0.3]
    for _ in range(rng.randint(0, 4)):
        entries.insert(
            rng.randint(0, len(entries)), (f"k{rng.randint(0, n + 2)}", rng.choice((30, 40)))
        )
    args = {
        "keys": keys,
        "steps": steps,
        "examined": examined,
        "with_alpha": with_alpha,
        "entries": entries,
    }
    assert ce._match_rows(**args) == _scan_rows(**args)


def test_matching_twenty_thousand_molecules_is_linear(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """#1822: the match tests keys a fixed number of times per molecule, not once per pair.

    Every key the match reads is counted on each hash and equality test, so the bound holds
    whatever the runner's speed. The match makes 16 per molecule; the scan of #930 made about
    n²/2 = 2·10⁸ here.
    """
    import h5py
    import numpy as np

    from test_project_gamma import _build_store  # noqa: PLC2701
    from tether.io.schema import TABLE

    n = 20_000
    path = tmp_path / "big.tether"
    _build_store(path, np.zeros((n, 4)), np.zeros((n, 4)))
    with h5py.File(path, "r+") as f:
        table = f["molecules"][TABLE][:]
        table["bleach_frames"] = (4, 2)
        table["alpha"] = 0.1
        table["molecule_key"][1] = table["molecule_key"][0]  # two molecules share a key
        f["molecules"][TABLE][...] = table
    evidence = [{"molecule_key": k, "step": 2} for k in table["molecule_key"]]

    tests = [0]

    class Counted(str):
        __slots__ = ()

        def __eq__(self, other: object) -> bool:
            tests[0] += 1
            return str.__eq__(self, other)

        def __hash__(self) -> int:
            tests[0] += 1
            return str.__hash__(self)

    text = ce._text
    monkeypatch.setattr(ce, "_text", lambda value: Counted(text(value)))

    assert ce._contributor_rows(path, evidence) == list(range(n))
    assert tests[0] <= 32 * n


def test_an_exclusion_needs_a_reason_and_moves_the_estimate(gamma_project: Project) -> None:
    path = gamma_project.path
    key = next(c.molecule_key for c in ce.gamma_evidence(path).contributors if c.condition_id == A)
    with pytest.raises(RequestRefused, match="needs a reason"):
        ce.set_gamma_contributor_held(gamma_project, key, include=False, reason="  ", by="Ana")
    with pytest.raises(RequestRefused, match="not a row"):
        ce.set_gamma_contributor_held(gamma_project, "nope", include=False, reason="x", by="Ana")
    assert len(read_gamma_contributor_decisions(path)) == 0

    summary = ce.set_gamma_contributor_held(
        gamma_project, key, include=False, reason="blinking acceptor", by="Ana"
    )
    assert summary is not None
    (row,) = [c for c in ce.gamma_evidence(path).contributors if c.molecule_key == key]
    assert (row.included, row.reason, row.decided_by) == (False, "blinking acceptor", "person")
    (a_estimate, _b) = ce.gamma_evidence(path).conditions
    assert a_estimate.n_excluded == 1

    assert ce.set_gamma_contributor_held(gamma_project, key, include=True, by="Ana") is not None
    (row,) = [c for c in ce.gamma_evidence(path).contributors if c.molecule_key == key]
    assert row.included

    gamma_project.release_lock()
    try:
        with pytest.raises(CommandFailed):  # the handle does not hold the lock
            ce.set_gamma_contributor_held(gamma_project, key, include=False, reason="x", by="A")
    finally:
        gamma_project.acquire_lock()
    assert len(read_gamma_contributor_decisions(path)) == 2


def test_the_evidence_is_frozen_once_approved(tmp_path: Path, report: Path) -> None:
    path = tmp_path / "one.tether"
    _gamma_store(path, n_mol=12, gamma_true=1.2, alpha=0.1)
    _conditions(path, [A] * 12)
    compute_gamma(path)
    proj = Project.open(path)
    proj.acquire_lock()
    try:
        _confirm_factors(proj, report, A)
        assert ce.gamma_evidence(path).valid
        approve_corrections(proj, by="Ana")
        key = ce.gamma_evidence(path).contributors[0].molecule_key
        with pytest.raises(RequestRefused, match="frozen in CALIBRATION_APPROVED"):
            ce.set_gamma_contributor_held(proj, key, include=False, reason="x", by="Ana")
    finally:
        proj.release_lock()


def test_a_frozen_factor_refuses_a_change_and_not_its_own_values(
    tmp_path: Path, report: Path
) -> None:
    """#1878: the rule of Confirm factor takes the texts of the form, with no write."""
    path = tmp_path / "one.tether"
    _gamma_store(path, n_mol=12, gamma_true=1.2, alpha=0.1)
    _conditions(path, [A] * 12)
    compute_gamma(path)
    proj = Project.open(path)
    proj.acquire_lock()
    try:
        _confirm_factors(proj, report, A)
        evidence = ce.bleedthrough_evidence(path)
        factor = evidence.conditions[0].factor
        assert factor is not None
        assert ce.frozen_refusal(evidence, A, "0.12", factor.source, "x") is None  # not frozen
        approve_corrections(proj, by="Ana")
    finally:
        proj.release_lock()
    evidence = ce.bleedthrough_evidence(path)
    same = (A, "0.1", factor.source, f" {factor.reference} ")
    assert ce.stored_confirmation(evidence, *same) == factor
    assert ce.frozen_refusal(evidence, *same) is None
    for change in (
        (A, "0.12", factor.source, factor.reference),
        (A, "0.1", "literature", factor.reference),
        (A, "0.1", factor.source, "another sample"),
    ):
        refusal = ce.frozen_refusal(evidence, *change)
        assert refusal is not None and "frozen in CALIBRATION_APPROVED" in refusal
        assert "Apply version, or tether correct apply" in refusal  # the button and the form
    assert ce.stored_confirmation(evidence, B, "0.1", factor.source, factor.reference) is None


def test_the_blocked_view_names_the_reason_and_the_two_ways_out(gamma_project: Project) -> None:
    path = gamma_project.path
    assert not ce.blocked_evidence(path).blocked
    cs.send_event(
        gamma_project,
        cs.CorrectionEvent.INSUFFICIENT_EVIDENCE,
        cs.Actor.person("Ana"),
        note="cond-b has three contributors",
    )
    blocked = ce.blocked_evidence(path)
    assert blocked.blocked and blocked.state == "CALIBRATION_BLOCKED"
    assert blocked.reason.endswith("cond-b has three contributors")
    assert len(blocked.ways_out) == 2
    assert blocked.ways_out[0].startswith("new evidence")
    assert blocked.ways_out[1].startswith("an override that is valid and has a source")


@pytest.mark.parametrize("kind", ce.REPORT_KINDS)
def test_each_report_is_a_json_and_a_png_that_an_approval_accepts(
    gamma_project: Project, tmp_path: Path, kind: str
) -> None:
    target = tmp_path / "out" / f"{kind}.json"
    written = ce.write_report(gamma_project.path, kind, target)
    assert written == [target, target.with_suffix(".png")]
    report = json.loads(target.read_text(encoding="utf-8"))
    assert report == ce.report_dict(gamma_project.path, kind)
    assert (report["report"], report["project"]) == (kind, "g.tether")
    assert report["report_version"] == 2
    assert set(report["project_identity"]) == {"of", "sha256"}
    assert target.with_suffix(".png").read_bytes()[:8] == b"\x89PNG\r\n\x1a\n"
    assert set(report_files(target)) == {f"{kind}.json", f"{kind}.png"}
    # No time and no name: the same project gives the same files, whoever writes them.
    again = tmp_path / "again" / f"{kind}.json"
    ce.write_report(gamma_project.path, kind, again)
    assert again.read_bytes() == target.read_bytes()
    assert again.with_suffix(".png").read_bytes() == target.with_suffix(".png").read_bytes()
    assert "Ana" not in target.read_text(encoding="utf-8")


def test_a_report_names_the_decision_that_it_is_made_for(tmp_path: Path, report: Path) -> None:
    """ADR-0179: the factor to confirm, the factors an approval would freeze, or nothing."""
    path = tmp_path / "v.tether"
    _gamma_store(path, n_mol=12, gamma_true=1.2, alpha=0.1)
    _conditions(path, [A] * 12)
    compute_gamma(path)
    factor = ce.DecidedFactor(A, "0.1", "literature", " a paper ")
    named = {"condition_id": A, "alpha": 0.1, "source": "literature", "reference": "a paper"}
    assert ce.report_dict(path, ce.BLEEDTHROUGH, factor=factor)["decision"] == {
        "step": "alpha.confirm",
        "factors": [named],
    }
    # No factor given, a page with no decision, and a γ page that no approval may follow yet.
    for kind in ce.REPORT_KINDS:
        assert ce.report_dict(path, kind)["decision"] is None
    with pytest.raises(ValueError, match="only a bleedthrough report names a factor"):
        ce.report_dict(path, ce.GAMMA, factor=factor)

    project = Project.open(path)
    project.acquire_lock()
    try:
        _confirm_factors(project, report, A)
        decision = ce.report_dict(path, ce.GAMMA)["decision"]
        version = approve_corrections(project, by="Ana")
    finally:
        project.release_lock()
    (frozen,) = version.conditions
    names = ("condition_id", "alpha", "alpha_source", "alpha_manual")
    names += ("gamma", "gamma_source", "gamma_manual")
    assert decision == {
        "step": "gamma.approve",
        "factors": [{name: frozen[name] for name in names}],
        "factors_sha256": version.factors_sha256,
    }


def test_the_identity_of_a_project_is_its_movies_or_else_its_molecules(tmp_path: Path) -> None:
    def identity(path: Path) -> dict[str, str]:
        return ce.report_dict(path, ce.BLOCKED)["project_identity"]  # type: ignore[return-value]

    path = tmp_path / "i.tether"
    _store(path, [A, A])
    copy = tmp_path / "renamed.tether"
    shutil.copyfile(path, copy)
    assert identity(copy) == identity(path)  # a copy is the same project (ADR-0178)
    seen = []
    for movies in ([], [b"a"], [b"b"], [b"a", b"b"]):
        with h5py.File(copy, "r+") as f:
            table = f["movies"]["table"]
            table.resize((len(movies),))
            for i, name in enumerate(movies):
                row = np.zeros(1, dtype=table.dtype)
                for field in (n for n in table.dtype.names if table.dtype[n].kind == "O"):
                    row[field] = b""
                row["movie_id"], row["sha256"] = b"mov-" + name, name * 64
                table[i : i + 1] = row
        seen.append(identity(copy))
    assert [i["of"] for i in seen] == ["molecules", "movies", "movies", "movies"]
    assert len({i["sha256"] for i in seen}) == 4


def test_an_unknown_report_is_refused_and_a_new_report_is_named_by_its_time(
    gamma_project: Project,
) -> None:
    with pytest.raises(ValueError, match="unknown report"):
        ce.report_dict(gamma_project.path, "other")
    when = datetime(2026, 12, 8, 7, 30, 1, 5, tzinfo=UTC)
    path = ce.report_path(gamma_project.path, ce.GAMMA, when=when)
    assert path == gamma_project.path.parent / "g-reports" / "gamma-20261208T073001000005Z.json"
