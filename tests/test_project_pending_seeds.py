# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""The waiting seed of a condition in ``/settings/pending_seeds`` (#1992, ADR-0182).

Headless, over the two-condition stores of ``tests/test_project_drift.py`` and
``tests/_analysis_store.py``.
"""

from __future__ import annotations

import hashlib
from pathlib import Path

import pytest

h5py = pytest.importorskip("h5py")

from test_project_drift import _two_condition_store  # noqa: E402
from tether.ml.persistence import SeedRecord  # noqa: E402
from tether.project import pending_seeds as P  # noqa: E402
from tether.project.labels import (  # noqa: E402
    LABEL_SOURCE_CROSS_CONDITION,
    append_provisional_labels,
)

T1, T2, T3 = (f"2026-12-26T0{h}:00:00+00:00" for h in (1, 2, 3))


def _text(value: object) -> str:
    return value.decode() if isinstance(value, bytes) else str(value)


@pytest.fixture
def store(tmp_path):
    """``(path, condition A, condition B)`` of a small project with no seed."""
    path = tmp_path / "two.tether"
    _, cond_a, cond_b = _two_condition_store(
        path, a={"seed": 1, "fret": 0.5}, b={"seed": 2, "fret": 0.5}, n=6
    )
    return path, cond_a, cond_b


def _keys(path: Path, condition: str) -> list[str]:
    from tether.imaging.extract import read_molecules

    rows = read_molecules(path)
    return [
        _text(k)
        for k, c in zip(rows["molecule_key"], rows["condition_id"], strict=True)
        if _text(c) == condition
    ]


def _record(path: Path, timestamp: str = T1, **changes) -> SeedRecord:
    fields = {
        "source_condition": "cond-x",
        "source_path": "/home/erin-zq5/x.tethermodel",
        "source_sha256": "0" * 64,
        "project": str(path.absolute()),
        "n_labels": 6,
        "drifted": True,
        "drifted_features": ("fret_mean", "snr"),
        "alpha": 0.05,
        "override": True,
        "labeler": "erin-zq5",
        "timestamp": timestamp,
    }
    return SeedRecord(**{**fields, **changes})


def _labels(path: Path, keys: list[str], timestamp: str, value: int = 1) -> None:
    append_provisional_labels(
        path,
        dict.fromkeys(keys, value),
        source=LABEL_SOURCE_CROSS_CONDITION,
        weight=0.1,
        labeler="erin-zq5",
        timestamp=timestamp,
    )


def _seed(path: Path, condition: str, record: SeedRecord) -> SeedRecord:
    P.add_pending_seed(path, condition, record)
    _labels(path, _keys(path, condition), record.timestamp)
    return record


def _states(path: Path) -> list[str]:
    with h5py.File(path, "r") as f:
        return [_text(s) for s in f["settings/pending_seeds"]["state"]]


def _digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


@pytest.mark.parametrize("drifted", [True, False, None])
def test_a_waiting_seed_reads_back_as_it_was_recorded(store, tmp_path, drifted) -> None:
    path, _, cond_b = store
    features = ("fret_mean", "snr") if drifted else ()
    record = _seed(path, cond_b, _record(path, drifted=drifted, drifted_features=features))
    assert P.pending_seeds(path) == {cond_b: record}
    # A moved project still holds the seed, and the record names the file that holds the labels.
    moved = path.rename(tmp_path / "moved.tether")
    assert P.pending_seeds(moved) == {
        cond_b: _record(moved, drifted=drifted, drifted_features=features)
    }


def test_a_project_with_no_seed_reads_and_settles_with_no_write(store) -> None:
    """No dataset, no schema step, and not one byte of the file changes."""
    from tether.io import schema

    path, *_ = store
    before = _digest(path)
    assert P.pending_seeds(path) == {}
    assert P.settle_seed(path, "cond", _record(path)) is False
    assert _digest(path) == before
    with h5py.File(path, "r") as f:
        assert "pending_seeds" not in f["settings"]
        version = int(f.attrs["schema_version"])
    assert version == schema.SCHEMA_VERSION


def test_a_row_counts_only_while_its_labels_are_the_priors(store) -> None:
    path, _, cond_b = store
    keys = _keys(path, cond_b)
    P.add_pending_seed(path, cond_b, _record(path))
    assert P.pending_seeds(path) == {}  # a crash before the labels
    _labels(path, keys, T1)
    assert cond_b in P.pending_seeds(path)
    _labels(path, keys[1:], T2, value=0)  # every prior but one is cleared
    assert cond_b in P.pending_seeds(path)
    _labels(path, keys[:1], T2, value=0)
    assert P.pending_seeds(path) == {}


def test_the_seed_follows_a_corrected_condition(store) -> None:
    from tether.io.filename import ConditionKey
    from tether.project.conditions import rekey_condition

    path, _, cond_b = store
    record = _seed(path, cond_b, _record(path))
    key = ConditionKey(construct_variant="corrected", dye="cy3cy5")
    rekey_condition(path, cond_b, key)
    assert P.pending_seeds(path) == {key.condition_id(): record}


def test_the_newest_of_two_merged_seeds_counts_and_the_other_waits(store) -> None:
    from tether.project.conditions import read_condition_keys, rekey_condition, sync_conditions

    path, cond_a, cond_b = store
    sync_conditions(path)
    first = _seed(path, cond_a, _record(path, T1))
    second = _seed(path, cond_b, _record(path, T2))
    assert P.pending_seeds(path) == {cond_a: first, cond_b: second}
    rekey_condition(path, cond_b, read_condition_keys(path)[cond_a], confirm=True)
    assert P.pending_seeds(path) == {cond_a: second}
    assert P.settle_seed(path, cond_a, second)
    assert P.pending_seeds(path) == {cond_a: first}  # kept: no model has it


def test_a_settled_seed_is_recorded_once_and_ends_the_seeds_before_it(store) -> None:
    path, cond_a, cond_b = store
    _seed(path, cond_b, _record(path, T1))
    other = _seed(path, cond_a, _record(path, T2))
    second = _seed(path, cond_b, _record(path, T3))
    assert P.pending_seeds(path)[cond_b] == second
    assert P.settle_seed(path, cond_b, _record(path, T3, source_sha256="1" * 64)) is False
    assert P.settle_seed(path, cond_b, second) is True
    assert _states(path) == ["replaced", "waiting", "recorded"]
    assert P.pending_seeds(path) == {cond_a: other}
    before = _digest(path)
    assert P.settle_seed(path, cond_b, second) is False
    assert _digest(path) == before


def test_a_seed_with_no_label_that_trains_gives_way_to_the_older_one(store) -> None:
    """A fit trains on a decision and not on the prior under it, so that seed is not named."""
    from tether.project.conditions import read_condition_keys, rekey_condition, sync_conditions
    from tether.project.labels import set_curation_label

    path, cond_a, cond_b = store
    sync_conditions(path)
    first = _seed(path, cond_a, _record(path, T1))
    newest = _seed(path, cond_b, _record(path, T2))
    decided = _keys(path, cond_b)
    rekey_condition(path, cond_b, read_condition_keys(path)[cond_a], confirm=True)
    for key in decided[:-1]:
        set_curation_label(path, key, 1)
    assert P.pending_seeds(path) == {cond_a: newest}  # one of its labels still trains
    set_curation_label(path, decided[-1], -1)
    assert P.pending_seeds(path) == {cond_a: first}
    set_curation_label(path, decided[-1], 0)  # an undo brings the label back
    assert P.pending_seeds(path) == {cond_a: newest}


def _hold_for_review(path: Path, ids: list[str]) -> None:
    """Mark the molecules as carried by a re-extraction and not reviewed yet (ADR-0136)."""
    from tether.io import generations

    with h5py.File(path, "r+") as f:
        f.require_group(generations._GROUP)
        generations.append_label_reviews(f, dict.fromkeys(ids, generations.PENDING_LABEL_REVIEW))


def _drop_features(path: Path, ids: list[str]) -> None:
    with h5py.File(path, "r+") as f:
        table = f["features/table"]
        rows = table[()]
        kept = rows[[_text(mid) not in ids for mid in rows["molecule_id"]]]
        attrs = dict(table.attrs)
        del f["features/table"]
        f["features"].create_dataset("table", data=kept, dtype=rows.dtype).attrs.update(attrs)


@pytest.mark.parametrize("hold_out", [_hold_for_review, _drop_features])
def test_a_seed_whose_labels_a_fit_holds_out_gives_way_to_the_older_one(store, hold_out) -> None:
    """The seed that counts is one whose labels are in the rows that a fit trains on."""
    from tether.imaging.extract import read_molecules
    from tether.project.condition_model import condition_training_set
    from tether.project.conditions import read_condition_keys, rekey_condition, sync_conditions

    path, cond_a, cond_b = store
    sync_conditions(path)
    first = _seed(path, cond_a, _record(path, T1))
    newest = _seed(path, cond_b, _record(path, T2))
    rows = read_molecules(path)
    ids = {
        cond: [_text(r["molecule_id"]) for r in rows if _text(r["condition_id"]) == cond]
        for cond in (cond_a, cond_b)
    }
    rekey_condition(path, cond_b, read_condition_keys(path)[cond_a], confirm=True)
    hold_out(path, ids[cond_b][:-1])
    assert P.pending_seeds(path) == {cond_a: newest}  # one of its labels still trains
    hold_out(path, ids[cond_b][-1:])
    assert condition_training_set([path], cond_a).molecule_ids == ids[cond_a]
    assert P.pending_seeds(path) == {cond_a: first}
    hold_out(path, ids[cond_a])
    assert P.pending_seeds(path) == {}


def test_a_seed_that_a_correction_took_elsewhere_is_not_replaced(store) -> None:
    """Two seeds of one condition id, of which the first now backs another condition."""
    from tether.io.filename import ConditionKey
    from tether.project.conditions import read_condition_keys, rekey_condition, sync_conditions

    path, cond_a, cond_b = store
    sync_conditions(path)
    key_a = read_condition_keys(path)[cond_a]
    moved = ConditionKey(construct_variant="corrected", dye="cy3cy5")
    first = _seed(path, cond_a, _record(path, T1))
    rekey_condition(path, cond_a, moved)
    rekey_condition(path, cond_b, key_a)
    second = _seed(path, cond_a, _record(path, T2))
    assert P.pending_seeds(path) == {moved.condition_id(): first, cond_a: second}
    assert P.settle_seed(path, cond_a, second)
    assert _states(path) == ["waiting", "recorded"]
    assert P.pending_seeds(path) == {moved.condition_id(): first}


def test_a_recorded_seed_follows_a_corrected_condition(store) -> None:
    """A model of the old condition has the record; the corrected one trains on its labels."""
    from tether.io.filename import ConditionKey
    from tether.project.conditions import rekey_condition
    from tether.project.labels import set_curation_label

    path, _, cond_b = store
    record = _seed(path, cond_b, _record(path))
    assert P.settle_seed(path, cond_b, record)
    key = ConditionKey(construct_variant="corrected", dye="cy3cy5")
    rekey_condition(path, cond_b, key)
    new = key.condition_id()
    before = _digest(path)
    assert P.condition_seeds(path) == {new: (P.ConditionSeed(record, waiting=False),)}
    assert P.pending_seeds(path) == {}  # it waits for no model
    assert P.settle_seed(path, new, record) is False  # the model of the new one has it too
    assert _digest(path) == before
    for molecule in _keys(path, new):
        set_curation_label(path, molecule, 1)
    assert P.condition_seeds(path) == {}  # no label of the seed trains


def test_a_waiting_seed_comes_before_a_newer_one_that_a_model_has(store) -> None:
    from tether.project.conditions import read_condition_keys, rekey_condition, sync_conditions

    path, cond_a, cond_b = store
    sync_conditions(path)
    oldest = _seed(path, cond_a, _record(path, T1))
    _labels(path, _keys(path, cond_a)[1:], T2)  # one molecule keeps the label of the first
    middle = _record(path, T2)
    P.add_pending_seed(path, cond_a, middle)
    newest = _seed(path, cond_b, _record(path, T3))
    assert P.settle_seed(path, cond_b, newest)
    rekey_condition(path, cond_b, read_condition_keys(path)[cond_a], confirm=True)

    def seeds():
        return [(seed.record, seed.waiting) for seed in P.condition_seeds(path)[cond_a]]

    assert seeds() == [(middle, True), (oldest, True), (newest, False)]
    assert P.settle_seed(path, cond_a, middle)
    assert _states(path) == ["replaced", "recorded", "recorded"]
    assert seeds() == [(newest, False), (middle, False), (oldest, False)]


def test_a_failed_append_leaves_no_blank_row(store, monkeypatch) -> None:
    path, _, cond_b = store
    record = _seed(path, cond_b, _record(path))
    real = h5py.Dataset.__setitem__

    def fail(self, key, value):
        if self.name == "/settings/pending_seeds":
            raise OSError("disk full")
        real(self, key, value)

    monkeypatch.setattr(h5py.Dataset, "__setitem__", fail)
    with pytest.raises(OSError, match="disk full"):
        P.add_pending_seed(path, cond_b, _record(path, T2))
    monkeypatch.undo()
    assert _states(path) == ["waiting"]
    assert P.pending_seeds(path) == {cond_b: record}


def test_a_copy_for_sharing_holds_no_seed_record(tmp_path) -> None:
    """The row has a person's name and a full path; an aliased copy leaves both out."""
    from _analysis_store import MEANS, build_store_with_model
    from test_export_subset_aliases import _state_matrix
    from tether.project.export import export_subset_tether

    project, keys = build_store_with_model(tmp_path, _state_matrix(), MEANS)
    path = Path(project.path)
    project.accept(keys[0], labeler="alice-pw2")
    P.add_pending_seed(path, "cond", _record(path))
    plain, shared = tmp_path / "plain.tether", tmp_path / "shared.tether"
    export_subset_tether(project, plain, include_rejected=True)
    result = export_subset_tether(project, shared, include_rejected=True, curator_alias="curator")
    assert b"erin-zq5" in plain.read_bytes()
    assert b"erin-zq5" not in shared.read_bytes()
    with h5py.File(shared, "r") as f:
        assert "pending_seeds" not in f["settings"]
        assert int(f.attrs["tether_subset_n_aliased_names"]) == 1  # alice only
    assert result.provenance_path.is_file()
