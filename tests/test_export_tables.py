# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""Flat tabular exports — Deep-LASI ``.txt`` + per-molecule CSV (FR-EXPORT, PRD §7.9).

Headless (no Qt): builds an in-memory ``.tether`` via the shared
``_analysis_store`` builder, exports to ``tmp_path``, and reads the result back.
Runs in the default 3-OS ``test`` matrix (gated on ``h5py``).
"""

from __future__ import annotations

import csv
import json
from pathlib import Path

import pytest

pytest.importorskip("numpy")
h5py = pytest.importorskip("h5py")

import numpy as np  # noqa: E402

from _analysis_store import build_store_with_channels  # noqa: E402
from tether.imaging.extract import read_molecules, read_traces  # noqa: E402
from tether.io.deeplasi import read_deeplasi_txt, write_deeplasi_txt  # noqa: E402
from tether.project.batch import ANALYSIS_MODE_APPARENT  # noqa: E402
from tether.project.correction_states import AnalysisMode  # noqa: E402
from tether.project.export import (  # noqa: E402
    _TEXT_COLUMNS,
    MOLECULE_TABLE_COLUMNS,
    export_deeplasi_txt,
    export_molecule_table_csv,
    write_provenance_sidecar,
)

_TXT_ATOL = 1e-4  # the Deep-LASI .txt is written to 5 decimals (matches test_deeplasi)


def _asym_channels(n: int = 3, n_frames: int = 10) -> tuple[np.ndarray, np.ndarray]:
    """Per-molecule-asymmetric, per-frame-varying donor/acceptor channels.

    Asymmetric across molecules (donor scales with the row) and varying across
    frames so the interleave/transpose is actually exercised and no two cells tie
    (avoids the symmetric-fixture FP-tie trap)."""
    frames = np.arange(n_frames, dtype="float64")
    donor = np.array([(i + 1) * 100.0 + frames for i in range(n)])
    acceptor = np.array([50.0 + 3.0 * (i + 1) + 2.0 * frames for i in range(n)])
    return donor, acceptor


def _set_frame_range(project_path, ranges):
    """Overwrite each molecule's ``frame_range`` (its valid native extent).

    Lets a single-movie fixture emulate a store whose ``/traces`` padding extends
    past a molecule's real end (``frame_range[hi] < max_T``) or whose molecules span
    differing native extents — without building a genuine multi-movie store."""
    with h5py.File(project_path, "r+") as handle:
        table = handle["molecules"]["table"][:]
        for i, (lo, hi) in enumerate(ranges):
            table["frame_range"][i] = (lo, hi)
        handle["molecules"]["table"][:] = table


def _set_molecule_fields(project_path, **fields):
    """Overwrite focused molecule fields without changing the shared store builder."""
    with h5py.File(project_path, "r+") as handle:
        table = handle["molecules"]["table"][:]
        for name, values in fields.items():
            table[name] = values
        handle["molecules"]["table"][:] = table


# --------------------------------------------------------------------------- #
# write_deeplasi_txt — the pure serializer (write-side mirror of the reader)   #
# --------------------------------------------------------------------------- #


def test_write_deeplasi_txt_roundtrips_donor_first(tmp_path):
    donor = np.array([[1.0, 2.0, 3.0], [10.0, 20.0, 30.0]])  # (2 molecules, 3 frames)
    acceptor = np.array([[4.0, 5.0, 6.0], [40.0, 50.0, 60.0]])
    out = write_deeplasi_txt(tmp_path / "t.txt", donor, acceptor)

    back = read_deeplasi_txt(out)
    assert back.donor_corrected.shape == (2, 3)
    np.testing.assert_allclose(back.donor_corrected, donor, atol=_TXT_ATOL)
    np.testing.assert_allclose(back.acceptor_corrected, acceptor, atol=_TXT_ATOL)
    # donor-first interleave: molecule-0 frame-0 donor is 1.0, not the acceptor 4.0.
    assert back.donor_corrected[0, 0] == pytest.approx(1.0)
    assert back.acceptor_corrected[0, 0] == pytest.approx(4.0)


def test_write_deeplasi_txt_rejects_bad_shapes(tmp_path):
    with pytest.raises(ValueError, match="matching"):
        write_deeplasi_txt(tmp_path / "a.txt", np.zeros((2, 3)), np.zeros((2, 4)))
    with pytest.raises(ValueError, match="empty"):
        write_deeplasi_txt(tmp_path / "b.txt", np.zeros((0, 3)), np.zeros((0, 3)))
    with pytest.raises(ValueError, match="matching"):
        write_deeplasi_txt(tmp_path / "c.txt", np.zeros(3), np.zeros(3))  # 1-D


# --------------------------------------------------------------------------- #
# export_deeplasi_txt — store -> .txt                                          #
# --------------------------------------------------------------------------- #


def test_export_deeplasi_txt_matches_store_traces(tmp_path):
    donor, acceptor = _asym_channels()
    project, _ = build_store_with_channels(tmp_path, donor, acceptor)

    result = export_deeplasi_txt(project, tmp_path / "traces.txt")
    assert result.n_molecules == 3

    back = read_deeplasi_txt(result.path)
    store = read_traces(project.path)
    np.testing.assert_allclose(back.donor_corrected, store["donor_corrected"], atol=_TXT_ATOL)
    np.testing.assert_allclose(back.acceptor_corrected, store["acceptor_corrected"], atol=_TXT_ATOL)


def test_export_deeplasi_txt_stamps_provenance(tmp_path):
    donor, acceptor = _asym_channels()
    project, _ = build_store_with_channels(tmp_path, donor, acceptor)

    result = export_deeplasi_txt(project, tmp_path / "traces.txt")

    assert result.provenance_path == result.path.with_name("traces.txt.provenance.json")
    assert result.provenance_path.is_file()
    stamp = json.loads(result.provenance_path.read_text(encoding="utf-8"))
    assert stamp["tether_export"] == "deeplasi-txt"
    assert stamp["app_version"]  # non-empty; NOT an exact string (git-derived)
    assert "T" in stamp["created_utc"]  # ISO-8601 datetime
    assert stamp["source_project"] == project.path.name
    assert stamp["parameters"]["n_molecules"] == 3
    assert stamp["parameters"]["intensity_quantity"] == "corrected"


def test_export_deeplasi_txt_excludes_rejected(tmp_path):
    donor, acceptor = _asym_channels()
    project, _ = build_store_with_channels(tmp_path, donor, acceptor, rejected=[False, True, False])

    result = export_deeplasi_txt(project, tmp_path / "traces.txt")  # include_rejected=False

    assert result.n_molecules == 2
    back = read_deeplasi_txt(result.path)
    store = read_traces(project.path)
    # only the two accepted rows (0 and 2) survive, in store order
    np.testing.assert_allclose(
        back.donor_corrected, store["donor_corrected"][[0, 2]], atol=_TXT_ATOL
    )


def test_export_deeplasi_txt_molecule_keys_subselect(tmp_path):
    donor, acceptor = _asym_channels()
    project, keys = build_store_with_channels(tmp_path, donor, acceptor)

    result = export_deeplasi_txt(project, tmp_path / "one.txt", molecule_keys=[keys[1]])

    assert result.n_molecules == 1
    back = read_deeplasi_txt(result.path)
    store = read_traces(project.path)
    np.testing.assert_allclose(back.donor_corrected, store["donor_corrected"][[1]], atol=_TXT_ATOL)


def test_export_deeplasi_txt_empty_selection_raises(tmp_path):
    donor, acceptor = _asym_channels()
    project, _ = build_store_with_channels(tmp_path, donor, acceptor, rejected=[True, True, True])
    with pytest.raises(ValueError, match="no molecules"):
        export_deeplasi_txt(project, tmp_path / "traces.txt")


def test_export_deeplasi_txt_unknown_quantity_raises(tmp_path):
    donor, acceptor = _asym_channels()
    project, _ = build_store_with_channels(tmp_path, donor, acceptor)
    with pytest.raises(ValueError, match="intensity_quantity"):
        export_deeplasi_txt(project, tmp_path / "x.txt", intensity_quantity="bogus")


def test_export_deeplasi_txt_unknown_key_raises(tmp_path):
    # A caller typo must fail loudly, not silently under-export (cf. handoff sibling).
    donor, acceptor = _asym_channels()
    project, keys = build_store_with_channels(tmp_path, donor, acceptor)
    with pytest.raises(KeyError, match="molecule_key"):
        export_deeplasi_txt(project, tmp_path / "x.txt", molecule_keys=[keys[0], "typo-key"])


def test_export_deeplasi_txt_trims_to_frame_range(tmp_path):
    # frame_range shorter than the trace length (emulates a store padded past a
    # molecule's real end): the .txt must stop at the native extent, not write pad.
    n_frames = 10
    donor, acceptor = _asym_channels(n=3, n_frames=n_frames)
    project, _ = build_store_with_channels(tmp_path, donor, acceptor)
    _set_frame_range(project.path, [(0, 7)] * 3)

    result = export_deeplasi_txt(project, tmp_path / "traces.txt")

    back = read_deeplasi_txt(result.path)
    assert back.n_frames == 7  # trimmed to frame_range, not the full 10-frame array
    store = read_traces(project.path)
    np.testing.assert_allclose(
        back.donor_corrected, store["donor_corrected"][:, :7], atol=_TXT_ATOL
    )
    stamp = json.loads(result.provenance_path.read_text(encoding="utf-8"))
    assert stamp["parameters"]["n_frames"] == 7


def test_export_deeplasi_txt_mixed_extents_raises(tmp_path):
    # Molecules of differing native extent have no single shared frame axis.
    donor, acceptor = _asym_channels(n=3, n_frames=10)
    project, _ = build_store_with_channels(tmp_path, donor, acceptor)
    _set_frame_range(project.path, [(0, 10), (0, 6), (0, 10)])
    with pytest.raises(ValueError, match="frame ranges"):
        export_deeplasi_txt(project, tmp_path / "traces.txt")


# --------------------------------------------------------------------------- #
# export_molecule_table_csv — store -> per-molecule CSV                        #
# --------------------------------------------------------------------------- #


def _constant_e_channels(n: int = 3, n_frames: int = 8) -> tuple[np.ndarray, np.ndarray]:
    """Molecule ``i`` has a constant apparent E of ``1 / (i + 2)``.

    donor_i = (i+1)*100, acceptor_i = 100 -> E = 100 / ((i+2)*100) = 1/(i+2):
    0.5, 1/3, 0.25 for i = 0, 1, 2 (distinct, no ties)."""
    donor = np.array([[(i + 1) * 100.0] * n_frames for i in range(n)])
    acceptor = np.full((n, n_frames), 100.0)
    return donor, acceptor


def _read_csv(path):
    with path.open(newline="", encoding="utf-8") as handle:
        return list(csv.DictReader(handle))


def test_export_molecule_table_csv_rows_and_apparent_e(tmp_path):
    n_frames = 8
    donor, acceptor = _constant_e_channels(n=3, n_frames=n_frames)
    project, keys = build_store_with_channels(
        tmp_path, donor, acceptor, windows=[(0, n_frames)] * 3
    )

    result = export_molecule_table_csv(project, tmp_path / "mol.csv")
    assert result.n_molecules == 3

    rows = _read_csv(result.path)
    assert len(rows) == 3
    assert set(rows[0].keys()) == set(MOLECULE_TABLE_COLUMNS)
    for i, row in enumerate(rows):
        assert row["molecule_key"] == keys[i]
        assert row["curation_label"] == "uncurated"
        assert int(row["n_finite_frames"]) == n_frames
        assert float(row["mean_apparent_e"]) == pytest.approx(1.0 / (i + 2))
        assert float(row["median_apparent_e"]) == pytest.approx(1.0 / (i + 2))
        # window fields round-tripped
        assert int(row["window_start"]) == 0
        assert int(row["window_end"]) == n_frames


def test_export_molecule_table_csv_pins_documented_semantics(tmp_path):
    """Pin apparent-E, half-open indices, and constant blankness/value claims."""
    n_frames = 8
    apparent_e = np.tile(np.arange(n_frames, dtype="float64") / 10.0, (3, 1))
    donor = (1.0 - apparent_e) * 100.0
    acceptor = apparent_e * 100.0
    project, _ = build_store_with_channels(
        tmp_path,
        donor,
        acceptor,
        windows=[(2, 5), (2, 5), (0, 0)],
    )
    _set_frame_range(project.path, [(1, 7)] * 3)
    _set_molecule_fields(
        project.path,
        alpha=np.array([0.1, 0.9, 0.5]),
        gamma=np.array([2.0, 20.0, 7.0]),
    )

    rows = _read_csv(export_molecule_table_csv(project, tmp_path / "semantic.csv").path)

    # Identical traces/windows with very different stored alpha/gamma still export
    # identical apparent E: these summaries do not silently apply either factor.
    window_mean = float(np.mean(apparent_e[0, 2:5]))
    window_median = float(np.median(apparent_e[0, 2:5]))
    assert [float(row["alpha"]) for row in rows[:2]] == pytest.approx([0.1, 0.9])
    assert [float(row["gamma"]) for row in rows[:2]] == pytest.approx([2.0, 20.0])
    assert [float(row["mean_apparent_e"]) for row in rows[:2]] == pytest.approx(
        [window_mean, window_mean]
    )
    assert [float(row["median_apparent_e"]) for row in rows[:2]] == pytest.approx(
        [window_median, window_median]
    )

    # Stored frame/window indices are emitted unchanged and used as zero-based,
    # half-open slices: 2:5 excludes frame 5; an unset window falls back to 1:7.
    assert [(row["frame_start"], row["frame_end"]) for row in rows] == [("1", "7")] * 3
    assert [(row["window_start"], row["window_end"]) for row in rows] == [
        ("2", "5"),
        ("2", "5"),
        ("1", "7"),
    ]
    fallback_mean = float(np.mean(apparent_e[2, 1:7]))
    fallback_median = float(np.median(apparent_e[2, 1:7]))
    assert float(rows[2]["mean_apparent_e"]) == pytest.approx(fallback_mean)
    assert float(rows[2]["median_apparent_e"]) == pytest.approx(fallback_median)

    # Current extraction initializes these direct fields to the documented constants,
    # and the CSV serializer preserves their blank/nonblank contract.
    for row in rows:
        assert row["quality_class"] == ""
        assert row["aperture_id"] == "0"
        assert row["delta"] == "0.0"


def test_export_molecule_table_csv_writes_every_column_in_order(tmp_path):
    """Every one of the 25 columns, by name, by position and by value (#729 PRJ-F12).

    The header is read as a list (a set would accept any column order), and each molecule's
    stored fields are set to distinct values, so a value written under its neighbour's column
    (the donor and acceptor bleach frames, for example) or under another molecule's row is
    visible. The expected cells are literals of the values written here; only the
    builder-generated identity fields are read back from the store.
    """
    n_frames = 8
    donor, acceptor = _constant_e_channels(n=3, n_frames=n_frames)
    project, keys = build_store_with_channels(
        tmp_path, donor, acceptor, windows=[(1, 7), (0, 8), (2, 5)]
    )
    _set_molecule_fields(
        project.path,
        bleach_frames=np.array([[3, 6], [5, 2], [-1, 4]], dtype="int32"),
        frame_range=np.array([[0, 8], [0, 8], [0, 8]], dtype="int32"),
        condition_id=np.array(["cond-a", "cond-b", "cond-c"], dtype=object),
        category=np.array(["static", "dynamic", ""], dtype=object),
        correction_method=np.array(["corrected", "apparent", ""], dtype=object),
        correction_confidence=np.array([0.75, np.nan, 0.125]),
        curation_label=np.array([1, -1, 0], dtype="int32"),
        quality_class=np.array([2.0, np.nan, 0.0]),
        aperture_id=np.array([0, 1, 2], dtype="int32"),
        alpha=np.array([0.1, 0.2, 0.3]),
        gamma=np.array([1.5, 2.5, 3.5]),
        delta=np.array([0.0, 0.05, 0.5]),
        tags=np.array(["bead;edge", "", "check"], dtype=object),
    )
    stored = read_molecules(project.path)

    out = export_molecule_table_csv(project, tmp_path / "every.csv").path
    with out.open(newline="", encoding="utf-8") as handle:
        header, *body = list(csv.reader(handle))

    assert header == list(MOLECULE_TABLE_COLUMNS)
    assert len(body) == 3
    windows = [(1, 7), (0, 8), (2, 5)]
    literal = [
        {
            "condition_id": "cond-a",
            "curation_label": "accept",
            "category": "static",
            "quality_class": "2.0",
            "aperture_id": "0",
            "alpha": "0.1",
            "gamma": "1.5",
            "delta": "0.0",
            "correction_method": "corrected",
            "correction_confidence": "0.75",
            "donor_bleach_frame": "3",
            "acceptor_bleach_frame": "6",
            "tags": "bead;edge",
        },
        {
            "condition_id": "cond-b",
            "curation_label": "reject",
            "category": "dynamic",
            "quality_class": "",
            "aperture_id": "1",
            "alpha": "0.2",
            "gamma": "2.5",
            "delta": "0.05",
            "correction_method": "apparent",
            "correction_confidence": "",
            "donor_bleach_frame": "5",
            "acceptor_bleach_frame": "2",
            "tags": "",
        },
        {
            "condition_id": "cond-c",
            "curation_label": "uncurated",
            "category": "",
            "quality_class": "0.0",
            "aperture_id": "2",
            "alpha": "0.3",
            "gamma": "3.5",
            "delta": "0.5",
            "correction_method": "",
            "correction_confidence": "0.125",
            "donor_bleach_frame": "-1",
            "acceptor_bleach_frame": "4",
            "tags": "check",
        },
    ]
    for i, (cells, fixed) in enumerate(zip(body, literal, strict=True)):
        lo, hi = windows[i]
        expected = {
            "molecule_id": _to_text(stored["molecule_id"][i]),
            "molecule_key": keys[i],
            "display_name": f"mol-{i}",
            "movie_id": _to_text(stored["movie_id"][i]),
            "source_filename": _to_text(stored["source_filename"][i]),
            "condition_id_provisional": _to_text(stored["condition_id_provisional"][i]),
            "frame_start": "0",
            "frame_end": "8",
            "window_start": str(lo),
            "window_end": str(hi),
            "n_finite_frames": str(hi - lo),
            **fixed,
        }
        row = dict(zip(header, cells, strict=True))
        # Apparent E of molecule i is the constant 1 / (i + 2) (see _constant_e_channels).
        assert float(row.pop("mean_apparent_e")) == pytest.approx(1.0 / (i + 2))
        assert float(row.pop("median_apparent_e")) == pytest.approx(1.0 / (i + 2))
        assert row == expected, f"row {i}"
    # The identity fields that were read back are themselves distinct per row.
    for column in ("molecule_id", "molecule_key"):
        assert len({dict(zip(header, c, strict=True))[column] for c in body}) == 3, column


def _to_text(value: object) -> str:
    return value.decode() if isinstance(value, bytes) else str(value)


@pytest.mark.parametrize("value", [np.nan, np.inf, -np.inf], ids=["nan", "inf", "-inf"])
def test_export_molecule_table_csv_blanks_a_non_finite_delta(tmp_path, value):
    """The page's *other* `delta` promise: non-finite exports blank, not `nan`/`inf` text.

    The constant-default assertion above only ever sees `0.0`, so it could not distinguish "blanks
    correctly" from "never blanks" — a `delta`-specific regression that bypassed the shared float
    formatter would leave both it and the prose-pattern guard green while the published page still
    promised a blank cell. Codex's finding on this PR.

    Parametrised over all three non-finite values because `NaN` and the infinities take different
    branches in most formatters, and the page's wording — "stored value is non-finite" — covers all
    three rather than just the one that is easy to produce.
    """
    donor, acceptor = _asym_channels(n=2)
    project, _ = build_store_with_channels(tmp_path, donor, acceptor)
    _set_molecule_fields(project.path, delta=np.array([value, 0.25]))

    rows = _read_csv(export_molecule_table_csv(project, tmp_path / "delta.csv").path)
    assert rows[0]["delta"] == "", f"non-finite delta must export blank, got {rows[0]['delta']!r}"
    assert rows[1]["delta"] == "0.25", "a finite delta in the same file still exports its value"


def test_export_molecule_table_csv_reports_resolved_window(tmp_path):
    # When analysis_window is unset (hi <= lo), apparent-E is computed over the
    # frame_range fallback; window_start/window_end must report that resolved window,
    # not the raw unset field — else the metadata contradicts the stats it describes.
    n_frames = 8
    donor, acceptor = _constant_e_channels(n=3, n_frames=n_frames)
    # (0, 0) is an unset window (hi <= lo) → _window falls back to frame_range (0, n_frames).
    project, _ = build_store_with_channels(tmp_path, donor, acceptor, windows=[(0, 0)] * 3)

    result = export_molecule_table_csv(project, tmp_path / "mol.csv")

    rows = _read_csv(result.path)
    for i, row in enumerate(rows):
        # window columns report the resolved fallback range, not the raw (0, 0)
        assert int(row["window_start"]) == 0
        assert int(row["window_end"]) == n_frames
        # and E was computed over that same full range (constant E = 1/(i+2))
        assert int(row["n_finite_frames"]) == n_frames
        assert float(row["mean_apparent_e"]) == pytest.approx(1.0 / (i + 2))


def test_export_molecule_table_csv_stamps_provenance(tmp_path):
    donor, acceptor = _constant_e_channels()
    project, _ = build_store_with_channels(tmp_path, donor, acceptor)

    result = export_molecule_table_csv(project, tmp_path / "mol.csv")

    assert result.provenance_path.is_file()
    stamp = json.loads(result.provenance_path.read_text(encoding="utf-8"))
    assert stamp["tether_export"] == "molecule-table-csv"
    assert stamp["app_version"]
    assert stamp["parameters"]["include_rejected"] is True
    # The mean and median E columns read apparent E, and the stamp says so (#1763), with
    # the value that the batch log writes for the same mode.
    assert stamp["parameters"]["analysis_mode"] == AnalysisMode.APPARENT.value == "apparent"
    assert stamp["parameters"]["analysis_mode"] == ANALYSIS_MODE_APPARENT


def test_export_molecule_table_csv_rejected_filter(tmp_path):
    donor, acceptor = _constant_e_channels()
    project, _ = build_store_with_channels(tmp_path, donor, acceptor, rejected=[False, True, False])

    full = export_molecule_table_csv(project, tmp_path / "full.csv")  # include_rejected=True
    full_rows = _read_csv(full.path)
    assert full.n_molecules == 3
    assert [r["curation_label"] for r in full_rows] == ["uncurated", "reject", "uncurated"]

    trimmed = export_molecule_table_csv(project, tmp_path / "trimmed.csv", include_rejected=False)
    assert trimmed.n_molecules == 2
    assert all(r["curation_label"] != "reject" for r in _read_csv(trimmed.path))


_EXPORTS_PAGE = Path(__file__).resolve().parents[1] / "docs" / "reference" / "exports.md"
_FORMULA_HEADING = "### Text that a spreadsheet reads as a formula"

#: Tags that a spreadsheet reads as a formula, or that the spreadsheet-safe form must mark so
#: that it can be reversed, each with its spreadsheet-safe cell.
_MARKED_TAGS = {
    "=pilot": "'=pilot",
    "-1 state": "'-1 state",
    "'quoted": "''quoted",
    "+edge": "'+edge",
    "@site": "'@site",
    "\tindent": "'\tindent",
    "\rreturn": "'\rreturn",
    "''twice": "'''twice",
    " =1+1": "' =1+1",
    "  -1 state": "'  -1 state",
    "\n=pilot": "'\n=pilot",
    " 'quoted": " 'quoted",
    " plain": " plain",
    "plain, a=b": "plain, a=b",
    "": "",
}


def _store_with_tags(tmp_path, tags):
    donor, acceptor = _constant_e_channels(n=len(tags))
    project, _ = build_store_with_channels(tmp_path, donor, acceptor)
    _set_molecule_fields(project.path, tags=np.array(tags, dtype=object))
    return project


def _read_by_the_documented_route(folder, monkeypatch) -> list[dict[str, str]]:
    """Run the Python block of the page's section on ``folder/molecules.csv``."""
    section = _EXPORTS_PAGE.read_text(encoding="utf-8").split(_FORMULA_HEADING, 1)[1]
    code = section.split("```python\n", 1)[1].split("```", 1)[0]
    namespace: dict[str, object] = {}
    with monkeypatch.context() as patch:
        patch.chdir(folder)
        exec(code, namespace)  # noqa: S102 - the repository's own documentation
    return namespace["rows"]


def test_export_molecule_table_csv_writes_formula_like_text_in_each_form(tmp_path, monkeypatch):
    """#1872: as stored by default, marked on request, and the page's code reverses the marks."""
    tags = list(_MARKED_TAGS)
    project = _store_with_tags(tmp_path, tags)

    default = export_molecule_table_csv(project, tmp_path / "default.csv")
    assert [row["tags"] for row in _read_csv(default.path)] == tags

    safe = export_molecule_table_csv(project, tmp_path / "molecules.csv", spreadsheet_safe=True)
    assert [row["tags"] for row in _read_csv(safe.path)] == list(_MARKED_TAGS.values())
    assert _read_by_the_documented_route(tmp_path, monkeypatch) == _read_csv(default.path)

    for result, form in ((default, False), (safe, True)):
        stamp = json.loads(result.provenance_path.read_text(encoding="utf-8"))
        assert stamp["parameters"]["spreadsheet_safe"] is form


def test_export_molecule_table_csv_spreadsheet_safe_marks_every_text_column(tmp_path):
    """The rule is one for the export, not for tags: any stored text column is marked."""
    project = _store_with_tags(tmp_path, ["a", "b", "c"])
    stored = (
        "molecule_id",
        "molecule_key",
        "movie_id",
        "source_filename",
        "condition_id",
        "condition_id_provisional",
        "category",
        "correction_method",
        "tags",
    )
    texts = {name: np.array([f"={name}{i}" for i in range(3)], dtype=object) for name in stored}
    _set_molecule_fields(project.path, **texts)

    rows = _read_csv(
        export_molecule_table_csv(project, tmp_path / "s.csv", spreadsheet_safe=True).path
    )
    for name in stored:
        assert [row[name] for row in rows] == [f"'={name}{i}" for i in range(3)], name


def test_export_molecule_table_csv_numbers_are_equal_in_the_two_forms(tmp_path):
    """A negative number is a number, not formula-like text: no form changes it (#1872)."""
    project = _store_with_tags(tmp_path, ["=x", "", ""])
    _set_molecule_fields(
        project.path,
        alpha=np.array([-0.25, 0.1, np.nan]),
        bleach_frames=np.array([[-1, -1], [3, -1], [2, 4]], dtype="int32"),
    )

    default = _read_csv(export_molecule_table_csv(project, tmp_path / "d.csv").path)
    safe = _read_csv(
        export_molecule_table_csv(project, tmp_path / "s.csv", spreadsheet_safe=True).path
    )
    assert (default[0]["alpha"], default[0]["donor_bleach_frame"]) == ("-0.25", "-1")
    assert (default[0].pop("tags"), safe[0].pop("tags")) == ("=x", "'=x")
    assert safe == default


def test_the_text_columns_are_the_string_columns_of_the_data_dictionary():
    """The page applies the rule to the CSV type *string*; the code names the same columns."""
    dictionary = _read_csv(_EXPORTS_PAGE.with_name("molecule-table-columns.csv"))
    assert {row["name"] for row in dictionary if row["type"] == "string"} == set(_TEXT_COLUMNS)


def test_export_molecule_table_csv_unknown_quantity_raises(tmp_path):
    donor, acceptor = _constant_e_channels()
    project, _ = build_store_with_channels(tmp_path, donor, acceptor)
    with pytest.raises(ValueError, match="intensity_quantity"):
        export_molecule_table_csv(project, tmp_path / "x.csv", intensity_quantity="bogus")


# --------------------------------------------------------------------------- #
# write_provenance_sidecar — the shared stamp                                  #
# --------------------------------------------------------------------------- #


def test_write_provenance_sidecar_shape(tmp_path):
    data = tmp_path / "export.csv"
    data.write_text("a,b\n1,2\n", encoding="utf-8")

    sidecar = write_provenance_sidecar(
        data, tether_export="unit-test", source="proj.tether", parameters={"k": 1}
    )

    assert sidecar == tmp_path / "export.csv.provenance.json"
    stamp = json.loads(sidecar.read_text(encoding="utf-8"))
    assert set(stamp) == {
        "tether_export",
        "app_version",
        "created_utc",
        "source_project",
        "parameters",
    }
    assert stamp["parameters"] == {"k": 1}
    assert stamp["app_version"]
