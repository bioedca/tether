# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""Tests for structured conditions + referential validation (M4, PRD §5.1/§7.6).

Covers the M4 annotation gates (PRD §7 FR-ANNOTATE): a condition aggregates
molecules across ≥ 2 files; near-miss strings stay separate (keep-separate-by-
default); a molecule's ``condition_id`` is valid only when it resolves to a
``/conditions`` row built from that key (referential validation); the transactional
re-key + human-confirmed merge; and the **editable per-condition category list**
(M4 PR-3) — its per-trace vocabulary persists per condition and travels across the
condition's files. All headless (no Qt); every write is additive data under the
M0-frozen schema.
"""

from __future__ import annotations

import threading
from pathlib import Path

import pytest

pytest.importorskip("h5py")
pytest.importorskip("numpy")

import h5py  # noqa: E402
import numpy as np  # noqa: E402

from tether.io.filename import ConditionKey, parse_filename  # noqa: E402
from tether.io.schema import MOLECULES_DTYPE, TABLE, create_project  # noqa: E402
from tether.project import (
    Project,  # noqa: E402
    lock,  # noqa: E402
)
from tether.project import conditions as C  # noqa: E402
from tether.project.lock import LockedError, LockIdentity  # noqa: E402

HOST_A = LockIdentity(host="HOST-A", user="alice", pid=111)
HOST_B = LockIdentity(host="HOST-B", user="bob", pid=222)

# Two acquisitions of the *same* condition (differ only in the non-key video index
# + sample concentration): construct "Bla UCKOPSB T-box", ligand tRNA @ 600 nM.
_FILE_A10 = "Bla_UCKOPSB_T-box_35pM_tRNA_600nM_010.tif"
_FILE_A11 = "Bla_UCKOPSB_T-box_35pM_tRNA_600nM_011.tif"
# A near-miss of the same intent — "Tbox" vs "T-box" — a *different* construct
# string, so a different key and a separate condition (never auto-merged).
_FILE_NEARMISS = "Bla_UCKOPSB_Tbox_35pM_tRNA_600nM_010.tif"


def _seed_extracted(
    tmp_path: Path,
    specs: list[tuple[str, str]],
    *,
    name: str = "exp.tether",
) -> Path:
    """Create a ``.tether`` in the realistic post-extraction state.

    ``specs`` = ``(molecule_key, source_filename)``; ``condition_id`` is derived the
    way :mod:`tether.imaging.extract` derives it (``parse_filename(...).condition_id``),
    so each molecule is a *faithful witness* of its own condition. Mirrors
    ``test_labels._seed`` for the field zero-fill discipline.
    """
    path = create_project(tmp_path / name)
    rows = np.zeros(len(specs), dtype=MOLECULES_DTYPE)
    for field in MOLECULES_DTYPE.names:
        if MOLECULES_DTYPE[field].kind == "O":
            rows[field] = ""
    rows["molecule_id"] = [f"mol-{i}" for i in range(len(specs))]
    rows["molecule_key"] = [key for key, _ in specs]
    rows["source_filename"] = [src for _, src in specs]
    rows["condition_id"] = [parse_filename(src).condition_id for _, src in specs]
    with h5py.File(path, "r+") as f:
        table = f["molecules"][TABLE]
        table.resize((len(specs),))
        table[:] = rows
    return path


def _seed_raw(
    tmp_path: Path,
    specs: list[tuple[str, str, str]],
    *,
    name: str = "exp.tether",
) -> Path:
    """Create a ``.tether`` with explicit ``(molecule_key, source_filename, condition_id)``.

    Lets a test set a ``condition_id`` that *disagrees* with the filename parse (a
    drifted / hand-assigned id), which the post-extraction path never produces.
    """
    path = create_project(tmp_path / name)
    rows = np.zeros(len(specs), dtype=MOLECULES_DTYPE)
    for field in MOLECULES_DTYPE.names:
        if MOLECULES_DTYPE[field].kind == "O":
            rows[field] = ""
    rows["molecule_id"] = [f"mol-{i}" for i in range(len(specs))]
    rows["molecule_key"] = [key for key, _, _ in specs]
    rows["source_filename"] = [src for _, src, _ in specs]
    rows["condition_id"] = [cid for _, _, cid in specs]
    with h5py.File(path, "r+") as f:
        table = f["molecules"][TABLE]
        table.resize((len(specs),))
        table[:] = rows
    return path


# --- sync materializes conditions --------------------------------------------


def test_sync_materializes_one_row_per_distinct_key(tmp_path: Path) -> None:
    path = _seed_extracted(tmp_path, [("k0", _FILE_A10), ("k1", _FILE_A11)])
    summary = C.sync_conditions(path)

    expected_id = parse_filename(_FILE_A10).condition_id
    assert parse_filename(_FILE_A11).condition_id == expected_id  # same condition
    assert summary.n_molecules == 2
    assert summary.n_conditions == 1
    assert summary.created_ids == (expected_id,)
    assert summary.n_unresolved == 0

    rows = C.read_conditions(path)
    assert rows.shape[0] == 1
    assert C._to_str(rows["condition_id"][0]) == expected_id
    assert C._to_str(rows["construct_variant"][0]) == "Bla UCKOPSB T-box"
    assert C._to_str(rows["ligand"][0]) == "tRNA"
    assert float(rows["ligand_concentration"][0]) == pytest.approx(600.0)


def test_condition_aggregates_molecules_across_two_files(tmp_path: Path) -> None:
    """§9 M4: one condition aggregates molecules drawn from ≥ 2 distinct files."""
    path = _seed_extracted(tmp_path, [("k0", _FILE_A10), ("k1", _FILE_A11)])
    C.sync_conditions(path)

    agg = C.aggregate_molecules_by_condition(path)
    assert len(agg) == 1  # a single condition
    ((cid, keys),) = agg.items()
    assert sorted(keys) == ["k0", "k1"]  # both molecules aggregated under it

    # ...and they genuinely came from two different files.
    with h5py.File(path, "r") as f:
        srcs = {C._to_str(s) for s in f["molecules"][TABLE]["source_filename"][:]}
    assert srcs == {_FILE_A10, _FILE_A11}
    assert cid == parse_filename(_FILE_A10).condition_id


def test_near_miss_strings_stay_separate(tmp_path: Path) -> None:
    """§5.1 keep-separate-by-default: near-miss constructs are never auto-merged."""
    path = _seed_extracted(tmp_path, [("k0", _FILE_A10), ("k1", _FILE_NEARMISS)])
    summary = C.sync_conditions(path)

    id_a = parse_filename(_FILE_A10).condition_id
    id_near = parse_filename(_FILE_NEARMISS).condition_id
    assert id_a != id_near  # a different key → a different id

    assert summary.n_conditions == 2
    agg = C.aggregate_molecules_by_condition(path)
    assert set(agg) == {id_a, id_near}
    assert agg[id_a] == ["k0"]
    assert agg[id_near] == ["k1"]


def test_sync_is_idempotent(tmp_path: Path) -> None:
    path = _seed_extracted(tmp_path, [("k0", _FILE_A10)])
    first = C.sync_conditions(path)
    assert len(first.created_ids) == 1

    before = C.read_conditions(path)
    second = C.sync_conditions(path)
    after = C.read_conditions(path)

    assert second.created_ids == ()  # nothing new
    assert second.n_conditions == first.n_conditions
    assert after.shape[0] == before.shape[0] == 1
    # Existing row untouched (NaN-safe field compare: the empty numeric key fields
    # persist as the NaN sentinel, which array-equality would spuriously reject).
    assert C._to_str(before["condition_id"][0]) == C._to_str(after["condition_id"][0])
    assert C._row_to_key(before[0]) == C._row_to_key(after[0])


# --- referential validation ---------------------------------------------------


def test_validate_ok_after_sync(tmp_path: Path) -> None:
    path = _seed_extracted(tmp_path, [("k0", _FILE_A10), ("k1", _FILE_A11)])
    C.sync_conditions(path)

    report = C.validate_conditions(path)
    assert report.ok
    assert report.dangling == {}
    assert report.inconsistent == ()
    assert report.n_molecules == 2
    assert report.n_conditions == 1


def test_validate_flags_dangling_before_sync(tmp_path: Path) -> None:
    """Before conditions are materialized every reference dangles (§5.1)."""
    path = _seed_extracted(tmp_path, [("k0", _FILE_A10)])
    report = C.validate_conditions(path)

    assert not report.ok
    expected_id = parse_filename(_FILE_A10).condition_id
    assert report.dangling == {expected_id: ("k0",)}
    assert report.inconsistent == ()


def test_drifted_id_is_unresolved_and_dangling(tmp_path: Path) -> None:
    """A stored id no filename parses back to cannot be materialized (§5.1)."""
    bogus = "cond-deadbeef0000"
    path = _seed_raw(tmp_path, [("k0", _FILE_A10, bogus)])
    summary = C.sync_conditions(path)

    assert summary.created_ids == ()  # no faithful witness for the bogus id
    assert summary.n_unresolved == 1
    assert C.read_conditions(path).shape[0] == 0

    report = C.validate_conditions(path)
    assert report.dangling == {bogus: ("k0",)}
    assert not report.ok


def test_validate_flags_inconsistent_row(tmp_path: Path) -> None:
    """A /conditions row whose fields no longer hash to its id is inconsistent (§5.1)."""
    path = _seed_extracted(tmp_path, [("k0", _FILE_A10)])
    C.sync_conditions(path)
    cid = parse_filename(_FILE_A10).condition_id

    # Hand-edit a key field without re-keying (what the M4 re-key PR must prevent):
    # the row's fields now hash to a *different* id than its stored condition_id.
    with h5py.File(path, "r+") as f:
        table = f["conditions"][TABLE]
        row = table[0]
        row["construct_variant"] = "MUTATED CONSTRUCT"
        table[0] = row

    report = C.validate_conditions(path)
    assert report.inconsistent == (cid,)
    assert not report.ok


# --- register_condition (the low-level upsert) --------------------------------


def test_register_condition_is_idempotent_and_updates_provenance(tmp_path: Path) -> None:
    path = create_project(tmp_path / "exp.tether")
    key = parse_filename(_FILE_A10).key

    first = C.register_condition(path, key, tags="baseline")
    again = C.register_condition(path, key, tags="edited")  # same id → update in place

    rows = C.read_conditions(path)
    assert rows.shape[0] == 1  # one row, not two
    assert C._to_str(first["condition_id"]) == key.condition_id()
    assert C._to_str(again["tags"]) == "edited"
    assert C._to_str(rows["tags"][0]) == "edited"


@pytest.mark.parametrize(
    "key",
    [
        ConditionKey(construct_variant="C", dye="Cy3"),  # None numerics
        ConditionKey(
            construct_variant="WCBN",
            dye="Cy5",
            ligand="tRNA",
            ligand_concentration=600.0,
            ligand_concentration_unit="nM",
            buffer="T50",
            temperature_c=25.0,
            laser_power=2.5,
        ),
    ],
)
def test_register_row_roundtrips_to_the_same_key(tmp_path: Path, key: ConditionKey) -> None:
    """A stored row reconstructs to the same key + id (NaN↔None numeric round-trip)."""
    path = create_project(tmp_path / "exp.tether")
    C.register_condition(path, key)

    rows = C.read_conditions(path)
    assert rows.shape[0] == 1
    recovered = C._row_to_key(rows[0])
    assert recovered == key
    assert recovered.condition_id() == key.condition_id()
    assert C._to_str(rows["condition_id"][0]) == key.condition_id()


def test_read_conditions_empty_on_fresh_project(tmp_path: Path) -> None:
    path = create_project(tmp_path / "exp.tether")
    assert C.read_conditions(path).shape[0] == 0
    assert C.aggregate_molecules_by_condition(path) == {}
    assert C.validate_conditions(path).ok  # no molecules, no rows → trivially ok


# --- Project wrappers + the write-lock gate -----------------------------------


def test_project_wrappers_match_module(tmp_path: Path) -> None:
    path = _seed_extracted(tmp_path, [("k0", _FILE_A10), ("k1", _FILE_A11)])
    proj = Project.open(path)

    summary = proj.sync_conditions()
    assert summary.n_conditions == 1
    assert proj.read_conditions().shape[0] == 1
    assert proj.validate_conditions().ok
    assert proj.molecules_by_condition() == C.aggregate_molecules_by_condition(path)


def test_project_sync_conditions_refuses_foreign_lock(tmp_path: Path) -> None:
    """The write wrapper honors the single-writer lock (§5.4)."""
    path = _seed_extracted(tmp_path, [("k0", _FILE_A10)])
    lock.acquire(path, identity=HOST_B)
    proj = Project(path, identity=HOST_A)
    with pytest.raises(LockedError):
        proj.sync_conditions()


# --- transactional re-key + human-confirmed merge (M4 PR-2, §9 M4) ------------

_BOGUS = "cond-deadbeef0000"  # a drifted/hand-assigned id no filename parses back to


def _condition_id_of(path: Path, molecule_key: str) -> str:
    """The ``condition_id`` currently stored on ``molecule_key`` (test helper)."""
    with h5py.File(path, "r") as f:
        table = f["molecules"][TABLE]
        keys = [C._to_str(k) for k in table["molecule_key"][:]]
        cids = [C._to_str(c) for c in table["condition_id"][:]]
    return cids[keys.index(molecule_key)]


def test_rekey_corrects_a_mis_parsed_id_transactionally(tmp_path: Path) -> None:
    """§9 M4: a mis-parsed id re-keys all affected molecules with an audit entry.

    A molecule stored with a drifted id (``_BOGUS``) but whose filename parses to the
    real key: re-keying to that key moves it, materializes its ``/conditions`` row, and
    clears the dangling reference — validated end to end.
    """
    path = _seed_raw(tmp_path, [("k0", _FILE_A10, _BOGUS)])
    correct_key = parse_filename(_FILE_A10).key
    correct_id = correct_key.condition_id()

    # Before: the drifted reference dangles (no /conditions row built from it).
    assert C.validate_conditions(path).dangling == {_BOGUS: ("k0",)}

    result = C.rekey_condition(path, _BOGUS, correct_key, reason="filename mis-parse")

    assert result.from_condition_id == _BOGUS
    assert result.to_condition_id == correct_id
    assert result.n_molecules == 1
    assert result.is_merge is False
    assert result.event == "rekey"
    # The molecule moved, its destination /conditions row exists, and it resolves now.
    assert _condition_id_of(path, "k0") == correct_id
    ids = {C._to_str(c) for c in C.read_conditions(path)["condition_id"]}
    assert correct_id in ids
    assert C.validate_conditions(path).ok

    audit = C.read_condition_audit(path)
    assert audit.shape[0] == 1
    assert C._to_str(audit["event"][0]) == "rekey"
    assert C._to_str(audit["from_condition_id"][0]) == _BOGUS
    assert C._to_str(audit["to_condition_id"][0]) == correct_id
    assert int(audit["n_molecules"][0]) == 1
    assert C._to_str(audit["reason"][0]) == "filename mis-parse"
    assert C._to_str(audit["labeler"][0])  # a non-empty default labeler
    assert C._to_str(audit["timestamp"][0])  # a non-empty stamp
    assert C._to_str(audit["app_version"][0])  # provenance stamp present


def test_rekey_moves_all_affected_together_and_leaves_others(tmp_path: Path) -> None:
    """The re-key is all-or-nothing over the affected set; unrelated molecules untouched."""
    # The near-miss "Tbox" parses to a *different* key/id than "T-box", so k3 is a
    # genuinely separate condition (an empty T-box destination → a plain correction).
    other_id = parse_filename(_FILE_NEARMISS).condition_id
    path = _seed_raw(
        tmp_path,
        [
            ("k0", _FILE_A10, _BOGUS),
            ("k1", _FILE_A10, _BOGUS),
            ("k2", _FILE_A10, _BOGUS),
            ("k3", _FILE_NEARMISS, other_id),  # a different, self-consistent condition
        ],
    )
    correct_key = parse_filename(_FILE_A10).key
    correct_id = correct_key.condition_id()

    result = C.rekey_condition(path, _BOGUS, correct_key)

    assert result.n_molecules == 3
    for mk in ("k0", "k1", "k2"):
        assert _condition_id_of(path, mk) == correct_id
    assert _condition_id_of(path, "k3") == other_id  # the unrelated molecule is untouched

    # The full-table write round-trips every other field (molecule_key preserved).
    with h5py.File(path, "r") as f:
        keys = {C._to_str(k) for k in f["molecules"][TABLE]["molecule_key"][:]}
    assert keys == {"k0", "k1", "k2", "k3"}

    audit = C.read_condition_audit(path)
    assert audit.shape[0] == 1  # one event, not one-per-molecule
    assert int(audit["n_molecules"][0]) == 3


def test_merge_requires_confirmation(tmp_path: Path) -> None:
    """§9 M4: collapsing two conditions into one is human-confirmed (never silent, §5.1).

    A near-miss "Tbox" molecule (its own condition) re-keyed into the real "T-box"
    condition (already holding two molecules) is a *merge* — refused without confirm,
    committed with it (audit event ``"merge"``).
    """
    path = _seed_extracted(
        tmp_path,
        [("k0", _FILE_A10), ("k1", _FILE_A11), ("k2", _FILE_NEARMISS)],
    )
    C.sync_conditions(path)  # → two conditions: T-box (k0,k1) and near-miss Tbox (k2)

    near_id = parse_filename(_FILE_NEARMISS).condition_id
    tbox_key = parse_filename(_FILE_A10).key
    tbox_id = tbox_key.condition_id()
    assert near_id != tbox_id

    # Without confirm the merge is refused and nothing changes.
    with pytest.raises(C.ConfirmationRequired):
        C.rekey_condition(path, near_id, tbox_key)
    assert _condition_id_of(path, "k2") == near_id  # untouched
    assert C.read_condition_audit(path).shape[0] == 0  # no event logged

    # With confirm the near-miss molecule joins the T-box condition.
    result = C.rekey_condition(path, near_id, tbox_key, confirm=True)
    assert result.is_merge is True
    assert result.event == "merge"
    assert result.n_molecules == 1
    assert _condition_id_of(path, "k2") == tbox_id
    assert sorted(C.aggregate_molecules_by_condition(path)[tbox_id]) == ["k0", "k1", "k2"]
    # The now-empty near-miss /conditions row is a valid orphan — still self-consistent.
    assert C.validate_conditions(path).ok
    assert C._to_str(C.read_condition_audit(path)["event"][0]) == "merge"


def test_preview_rekey_is_read_only_and_reports_merge(tmp_path: Path) -> None:
    """``preview_rekey`` describes the effect (incl. ``is_merge``) without mutating."""
    path = _seed_extracted(
        tmp_path,
        [("k0", _FILE_A10), ("k1", _FILE_A11), ("k2", _FILE_NEARMISS)],
    )
    C.sync_conditions(path)
    near_id = parse_filename(_FILE_NEARMISS).condition_id
    tbox_key = parse_filename(_FILE_A10).key

    before_mol = _condition_id_of(path, "k2")
    before_cond = C.read_conditions(path).shape[0]

    preview = C.preview_rekey(path, near_id, tbox_key)
    assert preview.from_condition_id == near_id
    assert preview.to_condition_id == tbox_key.condition_id()
    assert preview.molecule_keys == ("k2",)
    assert preview.n_molecules == 1
    assert preview.is_merge is True
    assert sorted(preview.destination_molecule_keys) == ["k0", "k1"]

    # Read-only: nothing was written (no audit, no moved molecule, no new row).
    assert _condition_id_of(path, "k2") == before_mol
    assert C.read_conditions(path).shape[0] == before_cond
    assert C.read_condition_audit(path).shape[0] == 0


def test_preview_plain_correction_not_a_merge(tmp_path: Path) -> None:
    """A correction into an empty destination is not a merge (no confirm needed)."""
    path = _seed_raw(tmp_path, [("k0", _FILE_A10, _BOGUS)])
    correct_key = parse_filename(_FILE_A10).key

    preview = C.preview_rekey(path, _BOGUS, correct_key)
    assert preview.is_merge is False
    assert preview.destination_molecule_keys == ()
    assert preview.molecule_keys == ("k0",)


def test_rekey_to_same_id_rejected(tmp_path: Path) -> None:
    path = _seed_extracted(tmp_path, [("k0", _FILE_A10)])
    key = parse_filename(_FILE_A10).key
    with pytest.raises(ValueError, match="nothing to re-key"):
        C.rekey_condition(path, key.condition_id(), key)


def test_rekey_absent_source_id_raises(tmp_path: Path) -> None:
    """Re-keying an id no molecule carries is never a silent no-op."""
    path = _seed_extracted(tmp_path, [("k0", _FILE_A10)])
    key = parse_filename(_FILE_NEARMISS).key
    with pytest.raises(KeyError):
        C.rekey_condition(path, "cond-nonexistent0", key)


def test_rekey_empty_source_id_raises(tmp_path: Path) -> None:
    path = _seed_extracted(tmp_path, [("k0", _FILE_A10)])
    with pytest.raises(ValueError, match="non-empty"):
        C.rekey_condition(path, "", parse_filename(_FILE_A10).key)


def test_rekey_rejects_naive_timestamp(tmp_path: Path) -> None:
    """A caller-supplied timestamp must be offset-aware before it enters the audit log."""
    path = _seed_raw(tmp_path, [("k0", _FILE_A10, _BOGUS)])
    key = parse_filename(_FILE_A10).key
    with pytest.raises(ValueError, match="offset"):
        C.rekey_condition(path, _BOGUS, key, timestamp="2026-07-04T12:00:00")
    # Nothing was written despite the failed call.
    assert C.read_condition_audit(path).shape[0] == 0
    assert _condition_id_of(path, "k0") == _BOGUS


def test_condition_audit_is_append_only_across_rekeys(tmp_path: Path) -> None:
    """Successive re-keys append in order; earlier events are never rewritten."""
    other_id = parse_filename(_FILE_NEARMISS).condition_id
    path = _seed_raw(
        tmp_path,
        [("k0", _FILE_A10, _BOGUS), ("k1", _FILE_NEARMISS, other_id)],
    )
    a10_key = parse_filename(_FILE_A10).key
    a11_key = parse_filename(_FILE_A11).key  # same key as A10 → same id (T-box)

    C.rekey_condition(path, _BOGUS, a10_key)  # k0 → T-box (event 0)
    # k1 is on the near-miss id; re-key it to T-box too (a merge, event 1).
    C.rekey_condition(path, other_id, a11_key, confirm=True)

    audit = C.read_condition_audit(path)
    assert audit.shape[0] == 2
    assert C._to_str(audit["from_condition_id"][0]) == _BOGUS
    assert C._to_str(audit["event"][0]) == "rekey"
    assert C._to_str(audit["from_condition_id"][1]) == other_id
    assert C._to_str(audit["event"][1]) == "merge"


def test_read_condition_audit_empty_before_any_rekey(tmp_path: Path) -> None:
    path = _seed_extracted(tmp_path, [("k0", _FILE_A10)])
    audit = C.read_condition_audit(path)
    assert audit.shape[0] == 0
    assert "event" in audit.dtype.names  # typed empty, not an untyped array


def test_project_rekey_wrappers_match_module(tmp_path: Path) -> None:
    path = _seed_raw(tmp_path, [("k0", _FILE_A10, _BOGUS)])
    correct_key = parse_filename(_FILE_A10).key
    proj = Project.open(path)

    preview = proj.preview_rekey(_BOGUS, correct_key)
    assert preview.molecule_keys == ("k0",)
    assert preview.is_merge is False

    result = proj.rekey_condition(_BOGUS, correct_key, reason="via wrapper")
    assert result.to_condition_id == correct_key.condition_id()
    assert proj.read_condition_audit().shape[0] == 1
    assert proj.validate_conditions().ok


def test_project_rekey_refuses_foreign_lock(tmp_path: Path) -> None:
    """The re-key write wrapper honors the single-writer lock (§5.4)."""
    path = _seed_raw(tmp_path, [("k0", _FILE_A10, _BOGUS)])
    lock.acquire(path, identity=HOST_B)
    proj = Project(path, identity=HOST_A)
    with pytest.raises(LockedError):
        proj.rekey_condition(_BOGUS, parse_filename(_FILE_A10).key)


def test_rekey_with_the_lock_a_handle_holds_writes(tmp_path: Path) -> None:
    """``held`` runs the write inside ``lock.holding`` and it commits (#1770)."""
    path = _seed_raw(tmp_path, [("k0", _FILE_A10, _BOGUS)])
    correct_key = parse_filename(_FILE_A10).key
    proj = Project(path, identity=HOST_A)
    held = proj.acquire_lock()
    try:
        result = C.rekey_condition(path, _BOGUS, correct_key, held=held)
    finally:
        proj.release_lock()
    assert result.to_condition_id == correct_key.condition_id()
    assert _condition_id_of(path, "k0") == correct_key.condition_id()


@pytest.mark.parametrize("released", [False, True])
def test_rekey_with_a_lock_that_changed_hands_writes_nothing(
    tmp_path: Path, released: bool
) -> None:
    """A lock taken over since the handle took it refuses the re-key, released or not (#1770).

    A taken-over lock that its new owner released leaves no sidecar, which the identity
    check of ``_assert_writable`` reads as unlocked; ``held`` refuses it too.
    """
    path = _seed_raw(tmp_path, [("k0", _FILE_A10, _BOGUS)])
    proj = Project(path, identity=HOST_A)
    held = proj.acquire_lock()
    thief = Project(path, identity=HOST_B)
    thief.steal_lock()
    if released:
        thief.release_lock()
    with pytest.raises(LockedError):
        C.rekey_condition(path, _BOGUS, parse_filename(_FILE_A10).key, held=held)
    assert _condition_id_of(path, "k0") == _BOGUS
    assert C.read_condition_audit(path).shape[0] == 0


@pytest.mark.parametrize("released", [False, True])
def test_project_rekey_refuses_a_lock_that_changed_hands(tmp_path: Path, released: bool) -> None:
    """The handle passes the lock it holds, so a lock taken over refuses the re-key (#1770).

    Released by its new owner, the taken-over lock leaves no sidecar, which the identity check
    of ``_assert_writable`` alone reads as a file nobody holds.
    """
    path = _seed_raw(tmp_path, [("k0", _FILE_A10, _BOGUS)])
    proj = Project(path, identity=HOST_A)
    proj.acquire_lock()
    thief = Project(path, identity=HOST_B)
    thief.steal_lock()
    if released:
        thief.release_lock()
    with pytest.raises(LockedError):
        proj.rekey_condition(_BOGUS, parse_filename(_FILE_A10).key)
    assert _condition_id_of(path, "k0") == _BOGUS
    assert C.read_condition_audit(path).shape[0] == 0


def test_project_rekey_with_its_held_lock_writes(tmp_path: Path) -> None:
    """A handle that holds its lock re-keys, and keeps the lock (#1770)."""
    path = _seed_raw(tmp_path, [("k0", _FILE_A10, _BOGUS)])
    proj = Project(path, identity=HOST_A)
    held = proj.acquire_lock()
    try:
        proj.rekey_condition(_BOGUS, parse_filename(_FILE_A10).key)
        assert lock.read_lock(path).nonce == held.nonce  # type: ignore[union-attr]
        proj.refresh_lock()
    finally:
        proj.release_lock()
    assert _condition_id_of(path, "k0") == parse_filename(_FILE_A10).key.condition_id()


def test_rekey_runs_under_the_transition_lock_of_the_project(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The re-key holds the lock that serializes correction-state transitions (#1770)."""
    from tether.project import correction_states

    path = _seed_raw(tmp_path, [("k0", _FILE_A10, _BOGUS)])
    transition = correction_states._transition_lock(path)
    held_during_write: list[bool] = []
    real = C._append_condition_audit

    def free_for_another_thread() -> bool:
        # The lock is reentrant, so only another thread can tell whether this one holds it.
        got: list[bool] = []

        def probe() -> None:
            got.append(transition.acquire(blocking=False))
            if got[-1]:
                transition.release()

        worker = threading.Thread(target=probe)
        worker.start()
        worker.join(5)
        # A probe that did not finish gave no answer; it must not read as "held" (#1787).
        assert not worker.is_alive() and len(got) == 1, "the probe did not finish"
        return got[0]

    def audit(*args: object, **kwargs: object) -> object:
        held_during_write.append(not free_for_another_thread())
        return real(*args, **kwargs)

    monkeypatch.setattr(C, "_append_condition_audit", audit)
    C.rekey_condition(path, _BOGUS, parse_filename(_FILE_A10).key)
    assert held_during_write == [True]
    assert free_for_another_thread()


@pytest.mark.parametrize("through_handle", [False, True])
def test_rekey_without_a_lock_refuses_a_writer_that_claimed_while_it_waited(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, through_handle: bool
) -> None:
    """A writer that takes the lock during the wait for the transition lock wins (#1770).

    The handle's writer check runs before that wait, when nobody holds the lock, so the
    re-key checks again inside the lock's guard and writes nothing.
    """
    from contextlib import contextmanager

    from tether.project import correction_states

    path = _seed_raw(tmp_path, [("k0", _FILE_A10, _BOGUS)])
    real = correction_states._transition_lock

    @contextmanager
    def claimed_meanwhile(project_path: Path):  # noqa: ANN202 - a test double
        with real(project_path):
            lock.acquire(project_path, identity=HOST_B)
            yield

    monkeypatch.setattr(correction_states, "_transition_lock", claimed_meanwhile)
    key = parse_filename(_FILE_A10).key
    with pytest.raises(LockedError):
        if through_handle:
            Project(path, identity=HOST_A).rekey_condition(_BOGUS, key)
        else:
            C.rekey_condition(path, _BOGUS, key)
    assert _condition_id_of(path, "k0") == _BOGUS
    assert C.read_condition_audit(path).shape[0] == 0


# --- editable per-condition category list (M4 PR-3, §9 M4) --------------------


def _seed_two_file_condition(tmp_path: Path) -> tuple[Path, str]:
    """A ``.tether`` whose one condition aggregates molecules from two files.

    Returns ``(path, condition_id)`` with ``/conditions`` materialized, so a category
    list can be attached to a *real* condition (the writers require it to exist).
    """
    path = _seed_extracted(tmp_path, [("k0", _FILE_A10), ("k1", _FILE_A11)])
    C.sync_conditions(path)
    return path, parse_filename(_FILE_A10).condition_id


def _set_molecule_category(path: Path, molecule_key: str, category: str) -> None:
    """Directly stamp a molecule's frozen ``/molecules.category`` name (test seam)."""
    with h5py.File(path, "r+") as f:
        table = f["molecules"][TABLE]
        data = table[:]
        keys = [C._to_str(k) for k in data["molecule_key"]]
        data["category"][keys.index(molecule_key)] = category
        table[:] = data


def test_category_list_empty_by_default(tmp_path: Path) -> None:
    """No presets (§5.1): a fresh condition has an empty vocabulary; read is lenient."""
    path, cid = _seed_two_file_condition(tmp_path)

    cats = C.read_category_list(path, cid)
    assert isinstance(cats, C.CategoryList)
    assert cats.condition_id == cid
    assert cats.categories == ()
    assert len(cats) == 0
    assert cats.lookup == {}
    # Lenient: a read on an id with no vocabulary (even unregistered) is empty, not error.
    assert C.read_category_list(path, "cond-doesnotexist").categories == ()


def test_set_and_read_category_list_roundtrip(tmp_path: Path) -> None:
    """set → read preserves order; the integer code ↔ name lookup is positional (§5.1)."""
    path, cid = _seed_two_file_condition(tmp_path)

    result = C.set_category_list(path, cid, ["dynamic", "static", "noise"])
    assert result.categories == ("dynamic", "static", "noise")
    assert result.lookup == {0: "dynamic", 1: "static", 2: "noise"}
    assert result.code_of("static") == 1
    assert "noise" in result

    # Persisted: a fresh read returns the same ordered vocabulary + codes.
    reread = C.read_category_list(path, cid)
    assert reread.categories == ("dynamic", "static", "noise")
    assert reread.lookup == {0: "dynamic", 1: "static", 2: "noise"}
    with pytest.raises(KeyError):
        reread.code_of("absent")


def test_category_list_edits_persist_per_condition_and_travel_across_files(
    tmp_path: Path,
) -> None:
    """§9 M4: category-list edits persist per condition and travel across its files."""
    path, cid = _seed_two_file_condition(tmp_path)

    # The one condition genuinely aggregates molecules from two distinct files.
    agg = C.aggregate_molecules_by_condition(path)
    assert set(agg) == {cid}
    assert sorted(agg[cid]) == ["k0", "k1"]
    with h5py.File(path, "r") as f:
        assert {C._to_str(s) for s in f["molecules"][TABLE]["source_filename"][:]} == {
            _FILE_A10,
            _FILE_A11,
        }

    C.set_category_list(path, cid, ["bound", "unbound"])

    # The vocabulary is scoped to the condition_id, so every molecule of that
    # condition — from either file — resolves the same edited list (it "travels").
    reopened = C.read_category_list(path, cid)
    assert reopened.categories == ("bound", "unbound")
    proj = Project.open(path)
    assert proj.category_list(cid).categories == ("bound", "unbound")


def test_add_category_appends_with_next_code(tmp_path: Path) -> None:
    path, cid = _seed_two_file_condition(tmp_path)
    C.set_category_list(path, cid, ["a"])

    updated = C.add_category(path, cid, "b")
    assert updated.categories == ("a", "b")
    assert updated.code_of("b") == 1
    # Whitespace is stripped on the way in.
    assert C.add_category(path, cid, "  c  ").categories == ("a", "b", "c")


def test_add_duplicate_category_rejected(tmp_path: Path) -> None:
    path, cid = _seed_two_file_condition(tmp_path)
    C.set_category_list(path, cid, ["a", "b"])
    with pytest.raises(ValueError, match="already present"):
        C.add_category(path, cid, "b")
    with pytest.raises(ValueError, match="non-empty"):
        C.add_category(path, cid, "   ")


def test_rename_category_preserves_code_and_keeps_molecule_labels(tmp_path: Path) -> None:
    """Rename is list-only: it keeps the code and never rewrites a molecule's stored name."""
    path, cid = _seed_two_file_condition(tmp_path)
    C.set_category_list(path, cid, ["godd", "static"])
    _set_molecule_category(path, "k0", "godd")  # a molecule references the typo'd name

    renamed = C.rename_category(path, cid, "godd", "good")
    assert renamed.categories == ("good", "static")
    assert renamed.code_of("good") == 0  # position (code) preserved

    # List-only: the molecule keeps its stored category string (not silently re-labeled).
    with h5py.File(path, "r") as f:
        cats = [C._to_str(c) for c in f["molecules"][TABLE]["category"][:]]
    assert "godd" in cats


def test_rename_absent_or_collision_rejected(tmp_path: Path) -> None:
    path, cid = _seed_two_file_condition(tmp_path)
    C.set_category_list(path, cid, ["a", "b"])
    with pytest.raises(KeyError):
        C.rename_category(path, cid, "missing", "c")
    with pytest.raises(ValueError, match="already present"):
        C.rename_category(path, cid, "a", "b")
    # Renaming to its own (stripped) name is a no-op, allowed.
    assert C.rename_category(path, cid, "a", " a ").categories == ("a", "b")


def test_remove_category_shifts_codes_and_keeps_molecule_labels(tmp_path: Path) -> None:
    path, cid = _seed_two_file_condition(tmp_path)
    C.set_category_list(path, cid, ["a", "b", "c"])
    _set_molecule_category(path, "k1", "b")

    updated = C.remove_category(path, cid, "b")
    assert updated.categories == ("a", "c")
    assert updated.lookup == {0: "a", 1: "c"}  # "c" shifted from code 2 → 1

    # The shrink (3 → 2) is persisted on disk, not just in the returned object.
    reread = C.read_category_list(path, cid)
    assert reread.categories == ("a", "c")
    assert reread.lookup == {0: "a", 1: "c"}

    with h5py.File(path, "r") as f:
        cats = [C._to_str(c) for c in f["molecules"][TABLE]["category"][:]]
    assert "b" in cats  # the molecule's stored label is untouched

    with pytest.raises(KeyError):
        C.remove_category(path, cid, "missing")


def test_set_reorders_and_clears(tmp_path: Path) -> None:
    path, cid = _seed_two_file_condition(tmp_path)
    C.set_category_list(path, cid, ["a", "b", "c"])

    reordered = C.set_category_list(path, cid, ["c", "a", "b"])  # a permutation
    assert reordered.lookup == {0: "c", 1: "a", 2: "b"}
    # A same-length permutation is persisted (fresh read, not the returned object).
    assert C.read_category_list(path, cid).lookup == {0: "c", 1: "a", 2: "b"}

    cleared = C.set_category_list(path, cid, [])  # clearing is a valid edit
    assert cleared.categories == ()
    assert C.read_category_list(path, cid).categories == ()


def test_set_rejects_empty_duplicate_and_bare_string(tmp_path: Path) -> None:
    path, cid = _seed_two_file_condition(tmp_path)
    with pytest.raises(ValueError, match="non-empty"):
        C.set_category_list(path, cid, ["a", "   "])
    with pytest.raises(ValueError, match="duplicate"):
        C.set_category_list(path, cid, ["a", "a"])
    with pytest.raises(TypeError):
        C.set_category_list(path, cid, "abc")  # a bare string is almost surely a bug


def test_non_string_category_names_rejected(tmp_path: Path) -> None:
    """Every name-entry point type-checks: a non-string name is a TypeError."""
    path, cid = _seed_two_file_condition(tmp_path)
    C.set_category_list(path, cid, ["a"])
    with pytest.raises(TypeError):
        C.add_category(path, cid, 5)  # type: ignore[arg-type]
    with pytest.raises(TypeError):
        C.rename_category(path, cid, "a", 5)  # type: ignore[arg-type]
    with pytest.raises(TypeError):
        C.set_category_list(path, cid, ["a", 5])  # type: ignore[list-item]


def test_writers_require_a_registered_condition(tmp_path: Path) -> None:
    """A category list is scoped to a real /conditions row (§5.1) — writers refuse otherwise."""
    path, _cid = _seed_two_file_condition(tmp_path)
    unknown = "cond-000000000000"
    with pytest.raises(KeyError):
        C.set_category_list(path, unknown, ["a"])
    with pytest.raises(KeyError):
        C.add_category(path, unknown, "a")
    with pytest.raises(KeyError):
        C.rename_category(path, unknown, "a", "b")
    with pytest.raises(KeyError):
        C.remove_category(path, unknown, "a")


def test_condition_id_guarded_as_link_name(tmp_path: Path) -> None:
    """Empty / path-like condition ids are refused before naming an HDF5 dataset."""
    path, _cid = _seed_two_file_condition(tmp_path)
    for bad in ("", "a/b"):
        with pytest.raises(ValueError):
            C.read_category_list(path, bad)
        with pytest.raises(ValueError):
            C.set_category_list(path, bad, ["a"])


def test_category_list_is_additive_data_schema_guard_stays_green(tmp_path: Path) -> None:
    """The vocabulary is additive data under /conditions — invisible to schema-guard."""
    from tether.io.schema import build_manifest, diff_manifest, introspect

    path, cid = _seed_two_file_condition(tmp_path)
    C.set_category_list(path, cid, ["a", "b"])

    # A real project with a vocabulary carries the additive sub-group + dataset.
    with h5py.File(path, "r") as f:
        real = introspect(f)
    assert f"/{C._CONDITIONS}/{C._CATEGORIES_GROUP}" in real["groups"]
    assert f"/{C._CONDITIONS}/{C._CATEGORIES_GROUP}/{cid}" in real["datasets"]

    # But the *declared* schema (what schema-guard checks) is unchanged: a fresh
    # project has no categories group, and the real file's extras are pure additions
    # (no freeze violation) against that declared baseline.
    declared = build_manifest()
    assert f"/{C._CONDITIONS}/{C._CATEGORIES_GROUP}" not in declared["groups"]
    assert diff_manifest(declared, real) == []


def test_project_category_wrappers_match_module(tmp_path: Path) -> None:
    path, cid = _seed_two_file_condition(tmp_path)
    proj = Project.open(path)

    assert proj.set_category_list(cid, ["a", "b"]).categories == ("a", "b")
    assert proj.add_category(cid, "c").categories == ("a", "b", "c")
    assert proj.rename_category(cid, "a", "A").categories == ("A", "b", "c")
    assert proj.remove_category(cid, "b").categories == ("A", "c")
    assert proj.category_list(cid).categories == C.read_category_list(path, cid).categories


def test_project_category_writes_refuse_foreign_lock_reads_allowed(tmp_path: Path) -> None:
    """Category writes honor the single-writer lock; a non-owner may still read (§5.4)."""
    path, cid = _seed_two_file_condition(tmp_path)
    C.set_category_list(path, cid, ["a"])
    lock.acquire(path, identity=HOST_B)
    proj = Project(path, identity=HOST_A)

    with pytest.raises(LockedError):
        proj.set_category_list(cid, ["x"])
    with pytest.raises(LockedError):
        proj.add_category(cid, "x")
    with pytest.raises(LockedError):
        proj.rename_category(cid, "a", "x")
    with pytest.raises(LockedError):
        proj.remove_category(cid, "a")
    # Reads never take the write gate.
    assert proj.category_list(cid).categories == ("a",)


# --- one condition's category list across projects (ADR-0068, #679) ----------


def _two_projects_of_one_condition(tmp_path: Path) -> tuple[Path, Path, str]:
    """Two ``.tether`` projects (two days of one experiment) that hold the same condition."""
    day1 = _seed_extracted(tmp_path, [("k0", _FILE_A10)], name="day1.tether")
    day2 = _seed_extracted(tmp_path, [("k0", _FILE_A11)], name="day2.tether")
    C.sync_conditions(day1)
    C.sync_conditions(day2)
    return day1, day2, parse_filename(_FILE_A10).condition_id


def test_copy_category_list_keeps_names_and_codes(tmp_path: Path) -> None:
    """After a copy the destination reads the same categories with the same codes."""
    day1, day2, cid = _two_projects_of_one_condition(tmp_path)
    C.set_category_list(day1, cid, ["dynamic", "static", "noise"])
    C.set_category_list(day2, cid, ["static", "other"])  # a stale list is replaced

    copied = C.copy_category_list(day1, day2, cid)

    assert copied.lookup == {0: "dynamic", 1: "static", 2: "noise"}
    assert C.read_category_list(day2, cid).lookup == C.read_category_list(day1, cid).lookup
    assert C.compare_category_lists(day1, day2, cid).equal
    # The source is read, never written.
    assert C.read_category_list(day1, cid).categories == ("dynamic", "static", "noise")

    # An empty source list is a faithful copy too: the destination is emptied.
    C.set_category_list(day1, cid, [])
    assert C.copy_category_list(day1, day2, cid).categories == ()
    assert C.read_category_list(day2, cid).categories == ()


def test_copy_keeps_destination_molecule_labels(tmp_path: Path) -> None:
    """A copy is a list-level edit: destination molecules keep their stored category."""
    day1, day2, cid = _two_projects_of_one_condition(tmp_path)
    C.set_category_list(day1, cid, ["good"])
    C.set_category_list(day2, cid, ["godd"])
    _set_molecule_category(day2, "k0", "godd")

    C.copy_category_list(day1, day2, cid)

    with h5py.File(day2, "r") as f:
        assert C._to_str(f["molecules"][TABLE]["category"][0]) == "godd"


def test_copy_refuses_a_project_that_does_not_hold_the_condition(tmp_path: Path) -> None:
    """A copy into (or from) a project without the condition is refused with a message."""
    day1, _day2, cid = _two_projects_of_one_condition(tmp_path)
    C.set_category_list(day1, cid, ["a", "b"])
    other = _seed_extracted(tmp_path, [("k0", _FILE_NEARMISS)], name="other.tether")
    C.sync_conditions(other)
    assert parse_filename(_FILE_NEARMISS).condition_id != cid  # a different condition

    with pytest.raises(KeyError, match=r"destination project 'other\.tether' does not hold"):
        C.copy_category_list(day1, other, cid)
    assert C.read_category_list(other, cid).categories == ()  # nothing was written

    with pytest.raises(KeyError, match=r"source project 'other\.tether' does not hold"):
        C.copy_category_list(other, day1, cid)
    assert C.read_category_list(day1, cid).categories == ("a", "b")  # not cleared

    with pytest.raises(ValueError, match="must not contain"):
        C.copy_category_list(day1, other, "cond/x")


def test_compare_equal_lists_reports_nothing(tmp_path: Path) -> None:
    day1, day2, cid = _two_projects_of_one_condition(tmp_path)
    assert C.compare_category_lists(day1, day2, cid).equal  # two empty lists

    C.set_category_list(day1, cid, ["a", "b"])
    C.set_category_list(day2, cid, ["a", "b"])
    result = C.compare_category_lists(day1, day2, cid)
    assert isinstance(result, C.CategoryListComparison)
    assert result.equal
    assert result.differences == ()
    assert result.a.categories == result.b.categories == ("a", "b")


def test_compare_reports_each_name_and_code_difference(tmp_path: Path) -> None:
    """Each category whose name or code differs is reported once, A's order first."""
    day1, day2, cid = _two_projects_of_one_condition(tmp_path)
    # day2 renamed "static" (code 1) to "stuck", and moved "noise" ahead of "dynamic".
    C.set_category_list(day1, cid, ["dynamic", "static", "noise", "same"])
    C.set_category_list(day2, cid, ["noise", "stuck", "dynamic", "same", "extra"])

    result = C.compare_category_lists(day1, day2, cid)

    assert not result.equal
    assert [(d.category, d.code_a, d.code_b, d.kind) for d in result.differences] == [
        ("dynamic", 0, 2, "code"),
        ("static", 1, None, "only_in_a"),
        ("noise", 2, 0, "code"),
        ("stuck", None, 1, "only_in_b"),
        ("extra", None, 4, "only_in_b"),
    ]
    # "same" holds code 3 in both and is not reported.
    assert all(isinstance(d, C.CategoryDifference) for d in result.differences)


def test_compare_refuses_a_project_that_does_not_hold_the_condition(tmp_path: Path) -> None:
    day1, _day2, cid = _two_projects_of_one_condition(tmp_path)
    other = _seed_extracted(tmp_path, [("k0", _FILE_NEARMISS)], name="other.tether")
    C.sync_conditions(other)
    with pytest.raises(KeyError, match=r"second project 'other\.tether' does not hold"):
        C.compare_category_lists(day1, other, cid)
    with pytest.raises(KeyError, match=r"first project 'other\.tether' does not hold"):
        C.compare_category_lists(other, day1, cid)


def test_copied_category_list_is_additive_data_schema_guard_stays_green(tmp_path: Path) -> None:
    """A copy into a project with no list yet adds only data the freeze allows."""
    from tether.io.schema import SCHEMA_VERSION, build_manifest, diff_manifest, introspect

    day1, day2, cid = _two_projects_of_one_condition(tmp_path)
    C.set_category_list(day1, cid, ["a", "b"])
    C.copy_category_list(day1, day2, cid)

    with h5py.File(day2, "r") as f:
        real = introspect(f)
        assert int(f.attrs["schema_version"]) == SCHEMA_VERSION
    assert diff_manifest(build_manifest(), real) == []


# --- the persisted tMAVEN class lookup (#367, ADR-0125) -----------------------


def _stored_lookup_attr(path: Path, cid: str) -> dict[str, str]:
    import json

    with h5py.File(path, "r") as f:
        return json.loads(C._to_str(f["conditions"]["categories"][cid].attrs[C._CLASS_LOOKUP_ATTR]))


def _write_lookup_attr(path: Path, cid: str, value: object) -> None:
    with h5py.File(path, "r+") as f:
        f["conditions"]["categories"][cid].attrs[C._CLASS_LOOKUP_ATTR] = value


def test_class_lookup_pins_zero_and_numbers_the_list_from_one(tmp_path: Path) -> None:
    """Class 0 ↔ uncategorized; class k ↔ the k-th category (PRD §7.3/§7.4)."""
    path, cid = _seed_two_file_condition(tmp_path)
    C.set_category_list(path, cid, ["dynamic", "static"])

    lookup = C.read_class_lookup(path, cid)
    assert lookup.condition_id == cid
    assert dict(lookup.classes) == {1: "dynamic", 2: "static"}
    assert lookup.category_of(0) == ""
    assert lookup.category_of(2) == "static"
    assert lookup.category_of(3) is None  # unmapped -> reported, never guessed
    assert lookup.category_of(-1) is None
    assert lookup.category_of(True) is None  # a bool is never a class
    assert lookup.class_of("") == C.UNCATEGORIZED_CLASS == 0
    assert lookup.class_of("dynamic") == 1
    assert lookup.class_of("absent") is None
    # The hotkey class is the list's 0-based code plus one, so the two never disagree.
    cats = C.read_category_list(path, cid)
    assert cats.class_lookup == lookup
    assert all(lookup.class_of(name) == cats.code_of(name) + 1 for name in cats)
    assert Project.open(path).class_lookup(cid) == lookup


def test_class_lookup_is_persisted_by_every_list_edit(tmp_path: Path) -> None:
    """set / add / rename / remove each rewrite the stored lookup with the names."""
    path, cid = _seed_two_file_condition(tmp_path)

    C.set_category_list(path, cid, ["a", "b"])
    assert _stored_lookup_attr(path, cid) == {"1": "a", "2": "b"}
    C.add_category(path, cid, "c")
    assert _stored_lookup_attr(path, cid) == {"1": "a", "2": "b", "3": "c"}
    C.rename_category(path, cid, "b", "bee")
    assert _stored_lookup_attr(path, cid) == {"1": "a", "2": "bee", "3": "c"}
    C.remove_category(path, cid, "a")
    assert _stored_lookup_attr(path, cid) == {"1": "bee", "2": "c"}
    C.set_category_list(path, cid, ["c", "bee"])  # a reorder renumbers the classes
    assert _stored_lookup_attr(path, cid) == {"1": "c", "2": "bee"}
    C.set_category_list(path, cid, [])
    assert _stored_lookup_attr(path, cid) == {}
    assert dict(C.read_class_lookup(path, cid).classes) == {}


def test_class_lookup_travels_with_a_copied_list(tmp_path: Path) -> None:
    """ADR-0068: every project of one condition reads the same classes."""
    day1, day2, cid = _two_projects_of_one_condition(tmp_path)
    C.set_category_list(day1, cid, ["dynamic", "static", "noise"])
    C.copy_category_list(day1, day2, cid)

    assert _stored_lookup_attr(day2, cid) == {"1": "dynamic", "2": "static", "3": "noise"}
    assert C.read_class_lookup(day2, cid) == C.read_class_lookup(day1, cid)


def test_class_lookup_without_a_list_holds_only_class_zero(tmp_path: Path) -> None:
    path, cid = _seed_two_file_condition(tmp_path)

    for condition_id in (cid, "cond-doesnotexist", "", "a/b"):
        lookup = C.read_class_lookup(path, condition_id)
        assert dict(lookup.classes) == {}
        assert lookup.category_of(0) == ""
        assert lookup.category_of(1) is None
    many = C.read_class_lookups(path, [cid, cid, "cond-doesnotexist"])
    assert list(many) == [cid, "cond-doesnotexist"]


def test_class_lookup_of_a_list_written_before_the_attribute(tmp_path: Path) -> None:
    """A list saved before #367 has no attribute; its lookup is the one its order defines."""
    path, cid = _seed_two_file_condition(tmp_path)
    C.set_category_list(path, cid, ["x", "y"])
    with h5py.File(path, "r+") as f:
        del f["conditions"]["categories"][cid].attrs[C._CLASS_LOOKUP_ATTR]

    assert dict(C.read_class_lookup(path, cid).classes) == {1: "x", 2: "y"}


@pytest.mark.parametrize(
    ("value", "match"),
    [
        ("not json", "malformed"),
        ("[1, 2]", "must be a JSON object"),
        ('{"0": "x"}', "classes must be integers >= 1"),
        ('{"one": "x"}', "classes must be integers >= 1"),
        ('{"1": ""}', "non-empty category name"),
        ('{"1": 7}', "non-empty category name"),
        ('{"1": "y", "2": "x"}', "disagrees with its category list"),
        ('{"1": "x"}', "disagrees with its category list"),
    ],
)
def test_class_lookup_refuses_a_malformed_or_disagreeing_attribute(
    tmp_path: Path, value: str, match: str
) -> None:
    """Fail closed: neither the stored lookup nor the list is trusted over the other."""
    path, cid = _seed_two_file_condition(tmp_path)
    C.set_category_list(path, cid, ["x", "y"])
    _write_lookup_attr(path, cid, value)

    with pytest.raises(ValueError, match=match):
        C.read_class_lookup(path, cid)
    # Rewriting the list restores one agreeing lookup.
    C.set_category_list(path, cid, ["x", "y"])
    assert dict(C.read_class_lookup(path, cid).classes) == {1: "x", 2: "y"}


# --- #1145: a failed audit append leaves the log as it was ---------------------


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("reason", "bad\x00note"),
        ("labeler", "bad\x00note"),
        # fromisoformat accepts NUL as the date/time separator, so the stamp needs the check
        ("timestamp", "2026-11-14\x0012:00:00+00:00"),
    ],
)
def test_rekey_refuses_audit_text_with_nul_before_any_write(
    tmp_path: Path, field: str, value: str
) -> None:
    """HDF5 vlen strings refuse NUL; the re-key says so before it moves a molecule (#1145)."""
    path = _seed_raw(tmp_path, [("k0", _FILE_A10, _BOGUS)])
    key = parse_filename(_FILE_A10).key
    with pytest.raises(ValueError, match=f"{field}.*NUL"):
        C.rekey_condition(path, _BOGUS, key, **{field: value})
    assert C.read_condition_audit(path).shape[0] == 0
    assert _condition_id_of(path, "k0") == _BOGUS


def test_failed_condition_audit_assignment_resizes_the_log_back(tmp_path: Path) -> None:
    """Past the up-front check, a failing assignment still leaves no empty row (#1145)."""
    path = _seed_raw(tmp_path, [("k0", _FILE_A10, _BOGUS)])
    C.rekey_condition(path, _BOGUS, parse_filename(_FILE_A10).key)

    with h5py.File(path, "r+") as f, pytest.raises(ValueError, match="NUL"):
        C._append_condition_audit(
            f,
            event="rekey",
            from_id="a",
            to_id="b",
            n_molecules=1,
            labeler="ana",
            timestamp="2026-11-14T12:00:00+00:00",
            reason="bad\x00note",
        )

    audit = C.read_condition_audit(path)
    assert audit.shape[0] == 1
    assert C._to_str(audit["event"][0]) == "rekey"
