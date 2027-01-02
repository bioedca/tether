# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""The library under the seed of a condition's ranker from another condition (#644, PRD §7.5).

Locks :mod:`tether.services.ranking_seed` and the core pieces it adds:

- the [`SeedRecord`][tether.ml.persistence.SeedRecord] round-trips through a model file, a
  retrain carries it forward, and a model with no seed keeps the version an older build gives;
- ``append_provisional_labels`` writes provisional rows only, in one write, and refuses before
  any write;
- ``cross_project_drift`` is ``condition_drift`` of the two samples;
- the advisory, the seed write and the seed weight, with each refusal.

The stores are the two-condition stores of ``tests/test_project_drift.py``.
"""

from __future__ import annotations

import hashlib
import json
import zipfile
from pathlib import Path

import numpy as np
import pytest

pytest.importorskip("h5py")
pytest.importorskip("sklearn")

from test_project_drift import _two_condition_store  # noqa: E402


def _text(value: object) -> str:
    return value.decode() if isinstance(value, bytes) else str(value)


def _store(tmp_path: Path, *, fret_b: float = 0.5, name: str = "two.tether"):
    """Two conditions; 40 molecules of A labeled by FRET; A's model saved beside the store."""
    from tether.imaging.extract import read_molecules
    from tether.ml.persistence import save_model
    from tether.project.condition_model import train_condition_model
    from tether.project.features import feature_matrix

    path = tmp_path / name
    project, cond_a, cond_b = _two_condition_store(
        path, a={"seed": 1, "fret": 0.5}, b={"seed": 2, "fret": fret_b}
    )
    molecules = read_molecules(path)
    stored = feature_matrix(path)
    column = stored.feature_names.index("fret_mean")
    fret = dict(zip(stored.molecule_ids, stored.matrix[:, column], strict=True))
    rows = [
        (_text(k), fret[_text(m)])
        for k, m, c in zip(
            molecules["molecule_key"],
            molecules["molecule_id"],
            molecules["condition_id"],
            strict=True,
        )
        if _text(c) == cond_a
    ]
    median = float(np.median([e for _, e in rows]))
    for key, e in rows[:40]:
        (project.accept if e > median else project.reject)(key)
    model_path = tmp_path / f"{name}.a.tethermodel"
    save_model(train_condition_model(path, condition_id=cond_a), model_path)
    return project, cond_a, cond_b, model_path


def _held(project):
    """Take the project's lock for this handle, as the application's session does."""
    from tether.project.core import Project

    held = Project.open(project.path)
    held.acquire_lock()
    return held


def _keys_of(path: Path, condition: str) -> list[str]:
    from tether.imaging.extract import read_molecules

    molecules = read_molecules(path)
    return [
        _text(k)
        for k, c in zip(molecules["molecule_key"], molecules["condition_id"], strict=True)
        if _text(c) == condition
    ]


# --- the seed record in the model file ------------------------------------------------------


def _record(**changes):
    from tether.ml.persistence import SeedRecord

    fields = {
        "source_condition": "cond-a",
        "source_path": "/x/a.tethermodel",
        "source_sha256": "0" * 64,
        "project": "/x/p.tether",
        "n_labels": 3,
        "drifted": True,
        "drifted_features": ("fret_mean",),
        "alpha": 0.05,
        "override": True,
        "labeler": "curator",
        "timestamp": "2026-12-12T00:00:00+00:00",
    }
    fields.update(changes)
    return SeedRecord(**fields)


def _toy_fit(seed=None):
    from tether.ml.features import FEATURE_NAMES
    from tether.ml.persistence import train_portable_model

    rng = np.random.default_rng(0)
    X = rng.normal(size=(20, len(FEATURE_NAMES)))
    y = X[:, 0] > 0
    return train_portable_model(X, y, FEATURE_NAMES, condition_id="cond-b", seed=seed), X, y


def test_the_seed_record_round_trips_and_a_retrain_keeps_it(tmp_path) -> None:
    from tether.ml.persistence import load_model, save_model, warm_start_retrain

    for drifted in (True, False, None):
        record = _record(drifted=drifted)
        model, X, y = _toy_fit(record)
        path = tmp_path / f"m{drifted}.tethermodel"
        save_model(model, path)
        loaded = load_model(path)
        assert loaded.seed == record
        names = model.feature_names
        assert warm_start_retrain(loaded, X, y, names).seed == record
        newer = _record(source_condition="cond-c")
        assert warm_start_retrain(loaded, X, y, names, seed=newer).seed == newer


def test_a_model_with_no_seed_writes_no_seed_key(tmp_path) -> None:
    from tether.ml.persistence import load_model, model_version, save_model

    model, _, _ = _toy_fit()
    path = tmp_path / "plain.tethermodel"
    save_model(model, path)
    with zipfile.ZipFile(path) as zf:
        manifest = json.loads(zf.read("manifest.json"))
    assert "seed" not in manifest  # the version an older build computes stays the same
    assert load_model(path).seed is None
    assert model_version(load_model(path)) == model_version(model)


def test_a_malformed_seed_record_is_refused_before_the_pickle(tmp_path) -> None:
    from tether.ml.persistence import CorruptModelError, load_model, save_model

    model, _, _ = _toy_fit(_record())
    path = tmp_path / "seeded.tethermodel"
    save_model(model, path)
    with zipfile.ZipFile(path) as zf:
        manifest = json.loads(zf.read("manifest.json"))
        payload = zf.read("model.pkl")
    for key, value in (("drifted", "yes"), ("alpha", "x"), ("override", 1)):
        broken = json.loads(json.dumps(manifest))
        broken["seed"][key] = value
        bad = tmp_path / f"bad-{key}.tethermodel"
        with zipfile.ZipFile(bad, "w") as zf:
            zf.writestr("manifest.json", json.dumps(broken))
            zf.writestr("model.pkl", payload)
        with pytest.raises(CorruptModelError, match=key):
            load_model(bad)
    with pytest.raises(TypeError, match="SeedRecord"):
        _toy_fit(seed={"source_condition": "a"})


# --- provisional labels in one write ---------------------------------------------------------


def test_provisional_labels_are_written_in_one_batch(tmp_path) -> None:
    from tether.project.labels import (
        LABEL_SOURCE_CROSS_CONDITION,
        CurationLabel,
        append_provisional_labels,
        curation_label_of,
        read_labels,
    )

    project, _, cond_b, _ = _store(tmp_path)
    path = Path(project.path)
    keys = _keys_of(path, cond_b)[:3]
    before = len(read_labels(path))
    labels = {keys[0]: CurationLabel.ACCEPT, keys[1]: CurationLabel.REJECT, keys[2]: 1}
    n = append_provisional_labels(
        path, labels, source=LABEL_SOURCE_CROSS_CONDITION, weight=0.15, labeler="me"
    )
    rows = read_labels(path)[before:]
    assert n == 3 and len(rows) == 3
    assert [_text(r["molecule_key"]) for r in rows] == keys
    assert [int(r["label_value"]) for r in rows] == [1, -1, 1]
    assert {_text(r["source"]) for r in rows} == {LABEL_SOURCE_CROSS_CONDITION}
    assert {_text(r["condition_id"]) for r in rows} == {cond_b}
    assert {float(r["weight"]) for r in rows} == {0.15}
    assert {_text(r["source_file"]) for r in rows} == {path.name}
    assert all(curation_label_of(path, k) == 0 for k in keys)
    assert append_provisional_labels(path, {}, source=LABEL_SOURCE_CROSS_CONDITION, weight=0.1) == 0


@pytest.mark.parametrize(
    ("change", "error", "match"),
    [
        ({"source": "human"}, ValueError, "source must be one of"),
        ({"weight": -1.0}, ValueError, "weight"),
        ({"timestamp": "yesterday"}, ValueError, "ISO-8601"),
        ({"timestamp": "2026-12-12T00:00:00"}, ValueError, "UTC offset"),
        ({"labels": {"no-such-key": 1}}, KeyError, "no-such-key"),
        ({"labels": "bad-code"}, ValueError, "CurationLabel|is not a valid"),
    ],
)
def test_a_refused_batch_writes_nothing(tmp_path, change, error, match) -> None:
    from tether.project.labels import (
        LABEL_SOURCE_CROSS_CONDITION,
        append_provisional_labels,
        read_labels,
    )

    project, _, cond_b, _ = _store(tmp_path)
    path = Path(project.path)
    key = _keys_of(path, cond_b)[0]
    kwargs = {
        "labels": {key: 1},
        "source": LABEL_SOURCE_CROSS_CONDITION,
        "weight": 0.1,
    }
    kwargs.update(change)
    if kwargs["labels"] == "bad-code":
        kwargs["labels"] = {key: 7}
    before = len(read_labels(path))
    with pytest.raises(error, match=match):
        append_provisional_labels(path, kwargs.pop("labels"), **kwargs)
    assert len(read_labels(path)) == before


def test_a_key_of_two_conditions_is_refused(tmp_path) -> None:
    import h5py

    from tether.project.labels import LABEL_SOURCE_CROSS_CONDITION, append_provisional_labels

    project, cond_a, cond_b, _ = _store(tmp_path)
    path = Path(project.path)
    key_a, key_b = _keys_of(path, cond_a)[0], _keys_of(path, cond_b)[0]
    with h5py.File(path, "r+") as f:
        table = f["molecules"]["table"]
        keys = [_text(k) for k in table["molecule_key"][:]]
        row = table[keys.index(key_b)]
        row["molecule_key"] = key_a  # a corrupt store: one key in two conditions
        table[keys.index(key_b)] = row
    with pytest.raises(ValueError, match="multiple condition_ids"):
        append_provisional_labels(path, {key_a: 1}, source=LABEL_SOURCE_CROSS_CONDITION, weight=0.1)


# --- the drift between projects --------------------------------------------------------------


def test_cross_project_drift_is_condition_drift_of_the_two_samples(tmp_path) -> None:
    from tether.ml.drift import condition_drift
    from tether.project.drift import (
        condition_feature_matrices,
        cross_condition_drift,
        cross_project_drift,
    )
    from tether.project.features import feature_matrix

    project, cond_a, cond_b, _ = _store(tmp_path, fret_b=0.8)
    path = Path(project.path)
    other, other_a, _ = _two_condition_store(
        tmp_path / "other.tether", a={"seed": 5, "fret": 0.5}, b={"seed": 6, "fret": 0.5}
    )
    assert other_a == cond_a  # the same file names give the same conditions
    names = feature_matrix(path).feature_names
    same = cross_project_drift([path], cond_a, path, cond_b)
    whole = cross_condition_drift(path, cond_a, cond_b)
    assert [f.pvalue for f in same.features] == [f.pvalue for f in whole.features]

    two = cross_project_drift([path, other.path], cond_a, path, cond_b)
    a = np.vstack(
        [condition_feature_matrices(path)[cond_a], condition_feature_matrices(other.path)[cond_a]]
    )
    expected = condition_drift(a, condition_feature_matrices(path)[cond_b], names)
    assert [(f.statistic, f.pvalue) for f in two.features] == [
        (f.statistic, f.pvalue) for f in expected.features
    ]
    with pytest.raises(ValueError, match="at least one"):
        cross_project_drift([], cond_a, path, cond_b)
    with pytest.raises(KeyError, match="no featured molecules"):
        cross_project_drift([path], cond_a, path, "cond-none")
    with pytest.raises(KeyError, match="source projects"):
        cross_project_drift([path], "cond-none", path, cond_b)


def test_cross_project_drift_refuses_other_feature_columns(tmp_path, monkeypatch) -> None:
    from tether.project import drift

    project, cond_a, cond_b, _ = _store(tmp_path)
    path = Path(project.path)
    real = drift._grouped
    calls = []

    def renamed(p):
        stored, groups = real(p)
        calls.append(p)
        if len(calls) > 1:
            import dataclasses

            stored = dataclasses.replace(stored, feature_names=("x",) * len(stored.feature_names))
        return stored, groups

    monkeypatch.setattr(drift, "_grouped", renamed)
    with pytest.raises(ValueError, match="recompute the features"):
        drift.cross_project_drift([path], cond_a, path, cond_b)


# --- the advisory ----------------------------------------------------------------------------


def test_the_advisory_groups_the_three_parts_and_says_what_to_do(tmp_path) -> None:
    from tether.services.ranking_seed import advisory_text, read_seed_source, seed_advisory

    project, cond_a, cond_b, model_path = _store(tmp_path, fret_b=0.8)
    source = read_seed_source(model_path)
    assert source.condition_id == cond_a
    advisory = seed_advisory(source.model, project.path, cond_b)
    assert advisory.flagged and advisory.problem is None
    axes = {axis.name: axis for axis in advisory.axes}
    assert list(axes) == ["Feature distribution", "FRET range", "SNR"]
    assert axes["FRET range"].drifted is True
    assert {f.name for f in axes["SNR"].features} == {"snr"}
    assert len(axes["Feature distribution"].features) == len(advisory.report.features)
    text = advisory_text(advisory)
    assert "flagged" in text and "fret_mean" in text and "Use this seed anyway" in text

    matched = seed_advisory(source.model, project.path, cond_a)  # the same sample: no drift
    assert not matched.flagged
    assert "found no drift" in advisory_text(matched)


def test_an_advisory_that_cannot_run_needs_the_override(tmp_path) -> None:
    import dataclasses

    from tether.services.ranking_seed import SeedAdvisory, advisory_text, seed_advisory

    project, _, cond_b, model_path = _store(tmp_path)
    from tether.ml.persistence import load_model

    model = load_model(model_path)
    unrecorded = seed_advisory(dataclasses.replace(model, source_projects=()), project.path, cond_b)
    assert unrecorded.flagged and unrecorded.report is None and unrecorded.axes == ()
    assert "records no project file" in unrecorded.problem
    assert "could not run" in advisory_text(unrecorded)

    gone = dataclasses.replace(
        model,
        source_projects=(
            dataclasses.replace(model.source_projects[0], path=str(tmp_path / "gone.tether")),
        ),
    )
    missing = seed_advisory(gone, project.path, cond_b)
    assert missing.flagged and "gone.tether is missing" in missing.problem

    no_rows = seed_advisory(model, project.path, "cond-none")
    assert no_rows.flagged and "no featured molecules" in no_rows.problem
    untested = SeedAdvisory("a", "b", None, "x")
    assert untested.flagged


def _drop_values(path: Path) -> None:
    import h5py

    with h5py.File(path, "r+") as f:
        del f["features"]["table"]


def test_an_advisory_names_the_project_with_no_feature_values(tmp_path) -> None:
    """Plain words and the project to open; the technical cause is apart (#2559)."""
    import dataclasses
    import shutil

    from tether.services.ranking_seed import advisory_text, read_seed_source, seed_advisory

    project, _, cond_b, model_path = _store(tmp_path)
    path = Path(project.path)
    model = read_seed_source(model_path).model
    seeded = tmp_path / "seeded.tether"
    shutil.copy(path, seeded)
    _drop_values(path)

    # The project of the source model has none: the seed itself can go ahead without them.
    other = seed_advisory(model, seeded, cond_b)
    assert other.flagged and not other.needs_values
    text = advisory_text(other)
    assert f"could not run: {path.name} has no feature values. " in text
    assert f"Open {path.name}, press Compute now there" in text
    assert "Use this seed anyway" in text
    assert "compute_features" not in text and "/features" not in text
    assert f"no /features/table in {path.name}" in other.detail

    # The open project has none: the seed needs them, whatever else stops the check.
    _drop_values(seeded)
    gone = dataclasses.replace(model.source_projects[0], path=str(tmp_path / "gone.tether"))
    for sources in (model.source_projects, (gone,), ()):
        here = seed_advisory(dataclasses.replace(model, source_projects=sources), seeded, cond_b)
        assert here.flagged and here.needs_values
        assert here.problem == "the project has no feature values"
        assert "Use this seed anyway" not in advisory_text(here)
        assert f"no /features/table in {seeded.name}" in here.detail


def test_an_advisory_keeps_a_cause_that_is_not_the_missing_values(tmp_path, monkeypatch) -> None:
    """A second project with no values does not hide what stopped the check (#2559)."""
    import dataclasses
    import shutil

    from tether.project import drift
    from tether.services.ranking_seed import advisory_text, read_seed_source, seed_advisory

    project, _, cond_b, model_path = _store(tmp_path)
    path = Path(project.path)
    model = read_seed_source(model_path).model
    second = tmp_path / "second.tether"
    shutil.copy(path, second)
    _drop_values(second)
    recorded = model.source_projects[0]
    sources = (recorded, dataclasses.replace(recorded, path=str(second)))

    def stopped(*args, **kwargs):
        raise ValueError("the columns differ")

    monkeypatch.setattr(drift, "cross_project_drift", stopped)
    advisory = seed_advisory(dataclasses.replace(model, source_projects=sources), path, cond_b)
    assert advisory.problem == "the columns differ"
    assert not advisory.needs_values and advisory.detail is None
    assert "Make the source projects available and seed again, or select" in advisory_text(advisory)


def test_a_part_with_no_tested_feature_is_not_tested() -> None:
    from tether.ml.drift import DriftReport, FeatureDrift
    from tether.services.ranking_seed import SeedAdvisory

    nan = float("nan")
    report = DriftReport(
        features=(
            FeatureDrift("snr", nan, nan, 1, 1, tested=False, drifted=False),
            FeatureDrift("fret_mean", 0.1, 0.9, 9, 9, tested=True, drifted=False),
        ),
        alpha=0.05,
    )
    axes = {a.name: a.drifted for a in SeedAdvisory("a", "b", report).axes}
    assert axes == {"Feature distribution": False, "FRET range": False, "SNR": None}


def test_a_file_that_is_not_a_model_is_refused(tmp_path) -> None:
    from tether.services import RequestRefused
    from tether.services.ranking_seed import read_seed_source

    with pytest.raises(RequestRefused, match="no model file"):
        read_seed_source(tmp_path / "none.tethermodel")
    junk = tmp_path / "junk.tethermodel"
    junk.write_bytes(b"not a zip")
    with pytest.raises(RequestRefused, match="cannot be read"):
        read_seed_source(junk)
    with pytest.raises(RequestRefused, match="cannot be read"):
        read_seed_source(tmp_path)  # a folder


# --- the seed write ------------------------------------------------------------------------


def test_the_seed_labels_are_the_models_verdicts_at_the_decay_weight(tmp_path) -> None:
    from tether.ml.weighting import seed_weight
    from tether.project.labels import LABEL_SOURCE_CROSS_CONDITION, read_labels
    from tether.services.ranking_seed import (
        SEED_ACCEPT_ABOVE,
        prior_keys,
        read_seed_source,
        seed_advisory,
        write_seed_held,
    )

    project, cond_a, cond_b, model_path = _store(tmp_path)
    path = Path(project.path)
    keys = _keys_of(path, cond_b)
    project.reject(keys[0])  # a human label: never seeded, and one n_human
    held = _held(project)
    source = read_seed_source(model_path)
    advisory = seed_advisory(source.model, path, cond_b)
    written = write_seed_held(held, source, cond_b, advisory, override=False, by="curator")
    assert written.n_labels == len(keys) - 1 and written.n_human == 1
    assert written.weight == seed_weight(1)
    record = written.record
    assert (record.source_condition, record.n_labels, record.override) == (
        cond_a,
        written.n_labels,
        False,
    )
    assert record.source_sha256 == source.sha256 and record.labeler == "curator"

    from tether.project.features import feature_matrix

    stored = feature_matrix(path)
    rows = [r for r in read_labels(path) if _text(r["source"]) == LABEL_SOURCE_CROSS_CONDITION]
    by_key = {_text(r["molecule_key"]): int(r["label_value"]) for r in rows}
    assert keys[0] not in by_key
    from tether.imaging.extract import read_molecules

    mols = read_molecules(path)
    id_of = {
        _text(k): _text(m) for k, m in zip(mols["molecule_key"], mols["molecule_id"], strict=True)
    }
    index = {mid: i for i, mid in enumerate(stored.molecule_ids)}
    for key, value in by_key.items():
        score = float(source.model.score(stored.matrix[[index[id_of[key]]]])[0])
        assert value == (1 if score > SEED_ACCEPT_ABOVE else -1)
    assert written.n_accept == sum(1 for v in by_key.values() if v == 1)
    assert prior_keys(path) == frozenset(by_key)
    held.release_lock()


def test_a_seed_is_refused_before_any_write(tmp_path) -> None:
    import dataclasses

    from tether.project.labels import read_labels
    from tether.services import RequestRefused
    from tether.services.ranking_seed import (
        SeedAdvisory,
        read_seed_source,
        seed_advisory,
        write_seed_held,
    )

    project, cond_a, cond_b, model_path = _store(tmp_path, fret_b=0.8)
    path = Path(project.path)
    held = _held(project)
    source = read_seed_source(model_path)
    flagged = seed_advisory(source.model, path, cond_b)
    before = len(read_labels(path))
    cases = [
        (cond_a, seed_advisory(source.model, path, cond_a), {}, "Load model"),
        (cond_b, SeedAdvisory("x", cond_b, None, "p"), {}, "another pair"),
        (cond_b, flagged, {}, "override"),
        (cond_b, flagged, {"by": " "}, "name of the curator"),
    ]
    for target, advisory, extra, match in cases:
        with pytest.raises(RequestRefused, match=match):
            write_seed_held(held, source, target, advisory, override=bool(extra), **extra)
    narrow = dataclasses.replace(
        source, model=dataclasses.replace(source.model, ranker=_narrow_ranker(source.model))
    )
    with pytest.raises(RequestRefused, match="trained on the features"):
        write_seed_held(held, narrow, cond_b, flagged, override=True)
    for key in _keys_of(path, cond_b):
        held.accept(key)
    with pytest.raises(RequestRefused, match="no undecided molecule"):
        write_seed_held(held, source, cond_b, flagged, override=True)
    assert len(read_labels(path)) == before + len(_keys_of(path, cond_b))
    held.release_lock()


@pytest.mark.parametrize("table", ["features", "molecules"])
def test_a_seed_names_missing_values_only_for_the_feature_table(tmp_path, table) -> None:
    """No feature values is a refusal with its own words; no molecules keeps its cause (#2403)."""
    import h5py

    from tether.project.labels import read_labels
    from tether.services import CommandFailed
    from tether.services.ranking_seed import (
        SeedValuesRefused,
        read_seed_source,
        seed_advisory,
        write_seed_held,
    )

    project, _, cond_b, model_path = _store(tmp_path)
    path = Path(project.path)
    source = read_seed_source(model_path)
    advisory = seed_advisory(source.model, path, cond_b)
    before = len(read_labels(path))
    held = _held(project)
    with h5py.File(path, "r+") as f:
        del f[table]["table"]
    error = SeedValuesRefused if table == "features" else CommandFailed
    with pytest.raises(error) as refused:
        write_seed_held(held, source, cond_b, advisory, override=False)
    held.release_lock()
    if table == "features":
        said = "the project has no feature values; press Compute now to compute them"
        assert str(refused.value) == said
        assert "no /features/table" in refused.value.detail
    else:
        assert str(refused.value).startswith(f"cannot read {path.name}: ")
    assert len(read_labels(path)) == before


def test_a_condition_with_no_undecided_molecule_does_not_ask_for_values(tmp_path) -> None:
    """New feature values give no molecule to seed: a row that matches none is not the cause."""
    import h5py

    from tether.services import RequestRefused
    from tether.services.ranking_seed import (
        SeedValuesRefused,
        read_seed_source,
        seed_advisory,
        write_seed_held,
    )

    project, _, cond_b, model_path = _store(tmp_path)
    path = Path(project.path)
    source = read_seed_source(model_path)
    advisory = seed_advisory(source.model, path, cond_b)
    held = _held(project)
    with h5py.File(path, "r+") as f:
        rows = f["features/table"][:]
        rows["molecule_id"][0] = b"gone"
        f["features/table"][...] = rows
    for key in _keys_of(path, cond_b):
        held.accept(key)
    with pytest.raises(RequestRefused, match="no undecided molecule") as refused:
        write_seed_held(held, source, cond_b, advisory, override=False)
    held.release_lock()
    assert not isinstance(refused.value, SeedValuesRefused)


def _narrow_ranker(model):
    import dataclasses

    return dataclasses.replace(model.ranker, feature_names=("only",))


def test_a_seed_without_the_lock_or_with_a_failed_write_is_refused(tmp_path, monkeypatch) -> None:
    from tether.project import labels
    from tether.services import CommandFailed, RequestRefused
    from tether.services.ranking_seed import read_seed_source, seed_advisory, write_seed_held

    project, _, cond_b, model_path = _store(tmp_path)
    source = read_seed_source(model_path)
    advisory = seed_advisory(source.model, project.path, cond_b)
    with pytest.raises(RequestRefused, match="lock is not held"):
        write_seed_held(project, source, cond_b, advisory, override=False)

    held = _held(project)

    def broken(*args, **kwargs):
        raise OSError("disk full")

    monkeypatch.setattr(labels, "append_provisional_labels", broken)
    with pytest.raises(CommandFailed, match="disk full"):
        write_seed_held(held, source, cond_b, advisory, override=False)

    def refused(*args, **kwargs):
        raise KeyError("gone")

    monkeypatch.setattr(labels, "append_provisional_labels", refused)
    with pytest.raises(CommandFailed, match="gone"):
        write_seed_held(held, source, cond_b, advisory, override=False)
    held.release_lock()
    monkeypatch.undo()
    from tether.project.pending_seeds import pending_seeds

    assert pending_seeds(project.path) == {}  # a seed with no labels counts for no condition

    missing = Path(project.path).with_name("missing.tether")

    class Gone:
        path = missing

        def _assert_held_lock(self):
            return "nonce"

    with pytest.raises(CommandFailed, match="cannot read"):
        write_seed_held(Gone(), source, cond_b, advisory, override=False)


def test_no_takeover_lands_between_the_writes_of_a_seed(tmp_path, monkeypatch) -> None:
    """A takeover waits for the record and the labels, and one that came first refuses both."""
    import h5py

    from tether.project import labels, lock
    from tether.project import pending_seeds as module
    from tether.project.labels import read_labels
    from tether.project.lock import LockIdentity, steal_lock
    from tether.services import CommandFailed, ranking
    from tether.services.ranking_seed import read_seed_source, seed_advisory, write_seed_held

    project, _, cond_b, model_path = _store(tmp_path)
    path = Path(project.path)
    held = _held(project)
    source = read_seed_source(model_path)
    advisory = seed_advisory(source.model, path, cond_b)
    other = LockIdentity(host="lab-2", user="other", pid=1)
    monkeypatch.setattr(lock, "_GUARD_ACQUIRE_TIMEOUT_S", 0.05)
    waited: list[str] = []

    def steals_first(module_, name):
        real = getattr(module_, name)

        def write(*args, **kwargs):
            with pytest.raises(TimeoutError):
                steal_lock(path, identity=other)
            waited.append(name)
            return real(*args, **kwargs)

        monkeypatch.setattr(module_, name, write)

    steals_first(module, "add_pending_seed")
    steals_first(labels, "append_provisional_labels")
    steals_first(module, "settle_seed")
    record = write_seed_held(held, source, cond_b, advisory, override=False).record
    session = ranking.ModelSession.open(cond_b, ranking.default_model_path(path, cond_b))
    read = ranking.read_retrain(session, held, video_id=None)
    ranking.save_retrain(session, ranking.fit_retrain(read), held)
    session.close()
    assert session.model.seed == record
    assert waited == ["add_pending_seed", "append_provisional_labels", "settle_seed"]
    assert module.pending_seeds(path) == {}
    monkeypatch.undo()

    # A takeover after the first check, while the source model scores the molecules.
    before = len(read_labels(path))
    stamp = labels._utc_now_iso

    def stolen():
        steal_lock(path, identity=other)
        return stamp()

    monkeypatch.setattr(labels, "_utc_now_iso", stolen)
    with pytest.raises(CommandFailed, match="not written"):
        write_seed_held(held, source, cond_b, advisory, override=False)
    assert len(read_labels(path)) == before
    with h5py.File(path, "r") as f:
        assert f["settings/pending_seeds"].shape == (1,)


def test_a_seed_that_a_save_could_not_settle_is_settled_by_the_next_save(
    tmp_path, monkeypatch, caplog
) -> None:
    """The model carries the record from its save on, so a late settle records nothing twice."""
    from tether.project import pending_seeds as module
    from tether.services import ranking
    from tether.services.ranking_seed import (
        pending_seed_text,
        read_seed_source,
        seed_advisory,
        seed_model_lock,
        waiting_seeds,
        write_seed_held,
    )

    project, _, cond_b, model_path = _store(tmp_path)
    path = Path(project.path)
    held = _held(project)
    source = read_seed_source(model_path)
    advisory = seed_advisory(source.model, path, cond_b)
    session = ranking.ModelSession.open(cond_b, ranking.default_model_path(path, cond_b))
    with seed_model_lock(session):
        record = write_seed_held(held, source, cond_b, advisory, override=False).record
    assert module.pending_seeds(path) == {cond_b: record}
    read = ranking.read_retrain(session, held, video_id=None)
    assert read.seed == record

    def broken(*args, **kwargs):
        raise OSError("disk full")

    with monkeypatch.context() as patch:  # no fit trains on the labels and leaves the seed out
        patch.setattr(module, "condition_seeds", broken)
        refused = ranking.read_retrain(session, held, video_id=None)
    assert refused.reason == "the seed record of the condition cannot be read"
    assert refused.detail == "disk full"

    with monkeypatch.context() as patch, caplog.at_level("WARNING", "tether.services.ranking"):
        patch.setattr(module, "settle_seed", broken)
        ranking.save_retrain(session, ranking.fit_retrain(read), held)
    assert "still waits: disk full" in caplog.text
    assert session.model.seed == record
    assert module.pending_seeds(path) == {cond_b: record}
    assert pending_seed_text(waiting_seeds(path)[cond_b], session.model) == ""  # the model has it

    again = ranking.read_retrain(session, held, video_id=None)
    assert again.seed is None
    ranking.save_retrain(session, ranking.fit_retrain(again), held)
    assert session.model.seed == record
    assert module.pending_seeds(path) == {}
    session.close()
    held.release_lock()


def test_the_first_model_of_a_corrected_condition_records_the_seed_again(tmp_path) -> None:
    """A model of the old condition has the record already, and its file does not change (#2464)."""
    import h5py

    from tether.io.filename import ConditionKey
    from tether.project.conditions import rekey_condition
    from tether.project.core import Project
    from tether.project.pending_seeds import settle_seed
    from tether.services import ranking
    from tether.services.ranking_seed import read_seed_source, seed_advisory, write_seed_held

    project, _, cond_b, model_path = _store(tmp_path)
    path = Path(project.path)
    held = _held(project)
    source = read_seed_source(model_path)
    advisory = seed_advisory(source.model, path, cond_b)
    record = write_seed_held(held, source, cond_b, advisory, override=False).record
    old = ranking.ModelSession.open(cond_b, ranking.default_model_path(path, cond_b))
    ranking.save_retrain(
        old, ranking.fit_retrain(ranking.read_retrain(old, held, video_id=None)), held
    )
    old.close()
    before = old.path.read_bytes()
    held.release_lock()
    corrected = ConditionKey(construct_variant="corrected")
    new = corrected.condition_id()
    rekey_condition(path, cond_b, corrected)

    held = _held(project)
    session = ranking.ModelSession.open(new, ranking.default_model_path(path, new))
    read = ranking.read_retrain(session, held, video_id=None)
    assert read.parent is None and read.seed == record
    ranking.save_retrain(session, ranking.fit_retrain(read), held)
    assert session.model.seed == record
    assert old.path.read_bytes() == before
    assert settle_seed(path, new, record) is False  # the row stays recorded

    def seed_of_a_first_fit():
        fresh = ranking.ModelSession.open(new, tmp_path / "fresh.tethermodel")
        try:
            found = ranking.read_retrain(fresh, held, video_id=None)
        finally:
            fresh.close()
        assert found.training is not None, found.reason
        return found.seed

    assert seed_of_a_first_fit() == record
    # A seed from before the project kept a row has none to give, and the fit still runs.
    with h5py.File(path, "r+") as f:
        rows = f["settings/pending_seeds"][()]
        del f["settings/pending_seeds"]
    assert seed_of_a_first_fit() is None
    with h5py.File(path, "r+") as f:
        f["settings"].create_dataset("pending_seeds", data=rows, maxshape=(None,))
    assert seed_of_a_first_fit() == record
    # With a decision on each molecule, no label of the seed trains.
    for i, key in enumerate(_keys_of(path, new)):
        (Project.accept if i % 2 else Project.reject)(held, key)
    assert seed_of_a_first_fit() is None
    session.close()
    held.release_lock()


def test_a_retrain_records_a_seed_of_another_project_that_it_trains_on(tmp_path) -> None:
    """The model trains on two projects, and the seeded condition of one joined its condition."""
    import h5py

    from tether.ml.persistence import save_model
    from tether.project.condition_model import condition_training_set, fit_condition_training
    from tether.project.conditions import read_condition_keys, rekey_condition, sync_conditions
    from tether.project.labels import LABEL_SOURCE_CROSS_CONDITION, append_provisional_labels
    from tether.project.pending_seeds import add_pending_seed, settle_seed
    from tether.services import ranking

    opened, cond_a, cond_b, _ = _store(tmp_path)
    other, *_ = _store(tmp_path, name="other.tether")

    def seed(project, condition: str, keys: list[str], hour: int):
        stamp = f"2026-12-28T0{hour}:00:00+00:00"
        record = _record(project=str(Path(project.path).absolute()), timestamp=stamp)
        add_pending_seed(project.path, condition, record)
        append_provisional_labels(
            project.path,
            dict.fromkeys(keys, 1),
            source=LABEL_SOURCE_CROSS_CONDITION,
            weight=0.3,
            timestamp=stamp,
        )
        return record

    theirs = seed(other, cond_b, _keys_of(other.path, cond_b), 1)
    assert settle_seed(other.path, cond_b, theirs)
    sync_conditions(other.path)
    rekey_condition(other.path, cond_b, read_condition_keys(other.path)[cond_a], confirm=True)
    model = tmp_path / "shared.tethermodel"
    training = condition_training_set([other.path, opened.path], cond_a)
    save_model(fit_condition_training(None, training), model)

    held = _held(opened)
    session, problem = ranking.load_chosen_model(None, cond_a, model, None, writable=True)
    assert problem is None
    try:
        assert ranking.read_retrain(session, held, video_id=None).seed == theirs
        # A seed of the open project comes first, until a model has it and the other one waits.
        ours = seed(opened, cond_a, _keys_of(opened.path, cond_a)[40:], 2)
        assert ranking.read_retrain(session, held, video_id=None).seed == ours
        assert settle_seed(opened.path, cond_a, ours)
        assert ranking.read_retrain(session, held, video_id=None).seed == ours
        with h5py.File(other.path, "r+") as f:
            rows = f["settings/pending_seeds"][()]
            rows["state"] = "waiting"
            f["settings/pending_seeds"][...] = rows
        assert ranking.read_retrain(session, held, video_id=None).seed == theirs
    finally:
        session.close()
        held.release_lock()


def test_a_retrain_names_a_seed_of_the_rows_that_it_read(tmp_path, monkeypatch) -> None:
    """Another session merges a seeded condition of the other project after its rows are read.

    The seed that the merge brings is newer and waits, but the fit has none of its labels (#2790).
    """
    from tether.ml.persistence import save_model
    from tether.project import condition_model
    from tether.project.conditions import read_condition_keys, rekey_condition, sync_conditions
    from tether.project.labels import LABEL_SOURCE_CROSS_CONDITION, append_provisional_labels
    from tether.project.lock import lock_path
    from tether.project.pending_seeds import add_pending_seed, condition_seeds
    from tether.services import ranking

    opened, cond_a, cond_b, _ = _store(tmp_path)
    other, *_ = _store(tmp_path, name="other.tether")

    def seed(condition: str, keys: list[str], hour: int):
        stamp = f"2026-12-28T0{hour}:00:00+00:00"
        record = _record(project=str(Path(other.path).absolute()), timestamp=stamp)
        add_pending_seed(other.path, condition, record)
        append_provisional_labels(
            other.path,
            dict.fromkeys(keys, 1),
            source=LABEL_SOURCE_CROSS_CONDITION,
            weight=0.3,
            timestamp=stamp,
        )
        return record

    trained = seed(cond_a, _keys_of(other.path, cond_a)[40:], 1)
    merged = seed(cond_b, _keys_of(other.path, cond_b), 2)
    sync_conditions(other.path)
    model = tmp_path / "shared.tethermodel"
    training = condition_model.condition_training_set([other.path, opened.path], cond_a)
    save_model(condition_model.fit_condition_training(None, training), model)

    real = condition_model._require_condition

    def merge_then_check(rows, path):
        """The call after the rows of each project are read, with no project open."""
        assert not lock_path(other.path).exists()  # only read: the retrain holds no lock on it
        key = read_condition_keys(other.path)[cond_a]
        rekey_condition(other.path, cond_b, key, confirm=True)
        real(rows, path)

    held = _held(opened)
    session, problem = ranking.load_chosen_model(None, cond_a, model, None, writable=True)
    assert problem is None
    try:
        with monkeypatch.context() as patch:
            patch.setattr(condition_model, "_require_condition", merge_then_check)
            read = ranking.read_retrain(session, held, video_id=None)
        assert read.training is not None, read.reason
        assert read.training.sources == training.sources  # the rows from before the merge
        assert [s.record for s in condition_seeds(other.path)[cond_a]] == [merged, trained]
        assert read.seed == trained
        assert ranking.fit_retrain(read).seed == trained
        # The next retrain trains on the labels of both, and takes the newest one that waits.
        assert ranking.read_retrain(session, held, video_id=None).seed == merged
    finally:
        session.close()
        held.release_lock()


def test_the_models_lock_is_held_from_the_seed_labels_to_the_fit(tmp_path) -> None:
    from tether.project.lock import LockIdentity, lock_path, steal_lock
    from tether.project.model_artifact import model_writer
    from tether.services import RequestRefused
    from tether.services.ranking import ModelSession
    from tether.services.ranking_seed import seed_model_lock

    path = tmp_path / "b.tethermodel"
    other = LockIdentity(host="lab-2", user="other", pid=1)
    session = ModelSession.open("b", path)
    entered = []
    with (
        model_writer(path, identity=other),
        pytest.raises(RequestRefused, match="other@lab-2 holds the model's lock"),
        seed_model_lock(session),
    ):
        entered.append("held by another session")
    assert not entered and not session.owner

    # A seed that writes nothing gives back the lock that it took.
    with pytest.raises(RequestRefused, match="nothing to seed"), seed_model_lock(session):
        assert session.owner
        raise RequestRefused("nothing to seed")
    assert not session.owner and not lock_path(path).exists()

    # The lock stays for the fit, and a later refused seed does not release it.
    with seed_model_lock(session):
        pass
    assert session.owner and lock_path(path).exists()
    with pytest.raises(RequestRefused, match="nothing to seed"), seed_model_lock(session):
        raise RequestRefused("nothing to seed")
    assert session.owner

    # A lock that was stolen since is not a lock that this session holds.
    steal_lock(path, identity=other)
    with pytest.raises(RequestRefused, match="other@lab-2"), seed_model_lock(session):
        entered.append("stolen")
    assert not entered and not session.owner
    assert lock_path(path).exists()  # the other session's lock is not touched


def test_a_seed_is_refused_when_the_model_file_exists(tmp_path) -> None:
    from tether.ml.persistence import save_model
    from tether.services import RequestRefused
    from tether.services.ranking import ModelSession
    from tether.services.ranking_seed import seed_model_lock

    path = tmp_path / "m.tethermodel"
    trusted: set[str] = set()
    model, _, _ = _toy_fit()
    session = ModelSession.open(model.condition_id, path, trusted=trusted)
    save_model(model, path)  # another session saved the first model
    with (
        pytest.raises(RequestRefused, match="only after you choose it"),
        seed_model_lock(session),
    ):
        raise AssertionError("a file that is not trusted")
    trusted.add(hashlib.sha256(path.read_bytes()).hexdigest())
    with pytest.raises(RequestRefused, match="has a model"), seed_model_lock(session):
        raise AssertionError("a condition that has a model")
    assert not session.owner


def test_a_session_keeps_why_a_model_file_is_refused_until_it_is_gone(
    tmp_path, monkeypatch
) -> None:
    """The refusals of ``take_parent`` for a file that Tether did not load (#2386)."""
    from tether.ml.persistence import save_model
    from tether.services.ranking import ModelSession

    path = tmp_path / "m.tethermodel"
    model, _, _ = _toy_fit()
    stats: list[Path] = []
    real = Path.stat

    def stat(self, **kwargs):
        if self == path:
            stats.append(self)
        return real(self, **kwargs)

    def rechecked(session) -> bool:
        with monkeypatch.context() as patch:
            patch.setattr(Path, "stat", stat)
            stats.clear()
            session.recheck()
            return bool(stats)

    for condition, trusted, why in (
        (model.condition_id, False, "is not loaded"),
        ("another", True, "of another condition"),
    ):
        digests: set[str] = set()
        session = ModelSession.open(condition, path, trusted=digests)
        assert not rechecked(session)  # nothing was refused: it does not look
        save_model(model, path)
        if trusted:
            digests.add(hashlib.sha256(path.read_bytes()).hexdigest())
        parent, reason = session.take_parent()
        assert parent is None and reason is not None and why in reason
        assert session.problem == reason and why in session.unavailable
        assert reason in session.summary() and not session.owner
        assert rechecked(session) and session.problem == reason  # the file is still there
        path.unlink()
        assert rechecked(session)
        assert session.problem is None and session.unavailable is None
        assert "makes the first one" in session.summary() and not rechecked(session)
        assert session.take_parent() == (None, None)
        session.close()


@pytest.mark.parametrize("later", [None, "the project became read-only"])
def test_a_loaded_model_whose_file_changed_asks_for_a_new_load(tmp_path, later) -> None:
    """A retrain is off with the reason; with the file gone, the next fit is a first one (#2386)."""
    from tether.ml.persistence import save_model
    from tether.services.ranking import ModelSession

    path = tmp_path / "m.tethermodel"
    model, _, _ = _toy_fit()
    save_model(model, path)
    session = ModelSession.open(model.condition_id, path, trust_file=True)
    try:
        assert session.owner and session.unavailable is None
        path.write_bytes(path.read_bytes() + b"another version")
        parent, reason = session.take_parent()
        assert parent is None and "is not loaded" in reason
        assert session.model is not None
        assert "changed after it was loaded" in session.unavailable
        assert "Load model…" in session.summary()
        assert not session.recheck()  # the file is there
        path.unlink()
        if later is not None:  # a later reason stays, and the model still sorts the list
            session.unavailable = later
            assert session.recheck()
            assert session.unavailable == later and session.model is not None
            return
        assert session.recheck()
        assert session.unavailable is None and not session.owner
        assert "makes the first one" in session.summary()
        assert session.take_parent() == (None, None)
    finally:
        session.close()


# --- the seed weight and the mark ------------------------------------------------------------


def test_the_seed_weight_adds_the_models_other_projects(tmp_path) -> None:
    import dataclasses

    from tether.ml.persistence import SourceProject
    from tether.ml.weighting import seed_weight
    from tether.services.ranking_seed import seed_summary, seed_weight_now

    model, _, _ = _toy_fit(_record())
    model = dataclasses.replace(
        model,
        source_projects=(
            SourceProject(str(tmp_path / "open.tether"), "0" * 64, n_rows=30, n_human=10),
            SourceProject(str(tmp_path / "older.tether"), "1" * 64, n_rows=8, n_human=3),
        ),
    )
    weight = seed_weight_now(model, tmp_path / "open.tether", open_n_human=4, open_n_seed=40)
    assert (weight.n_human, weight.n_seed) == (7, 45)  # not the open project's own record
    assert weight.weight == seed_weight(7)
    assert weight.total == pytest.approx(45 * seed_weight(7))
    text = seed_summary(model, weight)
    assert text.startswith("Seeded from condition cond-a (a.tethermodel, by curator")
    assert "flagged fret_mean" in text and "45 provisional labels" in text

    quiet = seed_weight_now(model, tmp_path / "open.tether", open_n_human=400, open_n_seed=0)
    assert quiet.negligible
    assert "is now negligible" in seed_summary(model, quiet)
    assert "could not run" in seed_summary(
        dataclasses.replace(model, seed=_record(drifted=None)), weight
    )
    assert "found no drift" in seed_summary(
        dataclasses.replace(model, seed=_record(drifted=False, override=False)), weight
    )
    assert seed_summary(dataclasses.replace(model, seed=None), weight) == ""


def test_the_seed_weight_counts_one_label_in_the_singular() -> None:
    """One label is no "1 provisional labels" and no "1 human labels" (#2513)."""
    from tether.services.ranking_seed import SeedWeight, seed_summary

    model, _, _ = _toy_fit(_record())
    for n, s in ((0, "s"), (1, ""), (2, "s")):
        text = seed_summary(model, SeedWeight(n_seed=n, n_human=n, weight=0.15))
        assert f"Seed weight now: {n} provisional label{s} at 0.15 each " in text
        assert f"(w₀ / (1 + {n} human label{s})), " in text


def test_the_seed_lines_give_a_local_time() -> None:
    """The mark and both waiting lines give this computer's time (#2513).

    The record keeps its own stamp, and a stamp that is no time shows as it is stored.
    """
    import dataclasses
    import datetime as dt

    from tether.project.pending_seeds import ConditionSeed
    from tether.services.ranking_seed import SeedWeight, pending_seed_text, seed_summary

    base, _, _ = _toy_fit()
    another = dataclasses.replace(base, seed=_record(source_condition="cond-c"))
    instant = dt.datetime(2026, 12, 27, 13, 38, 10, tzinfo=dt.UTC)
    local = instant.astimezone().strftime("%Y-%m-%d %H:%M %Z")
    for stored, shown in (
        ("2026-12-27T13:38:10.178425+00:00", local),
        ("2026-12-27T19:08:10+05:30", local),
        ("last Tuesday", "last Tuesday"),
    ):
        record = _record(timestamp=stored)
        model = dataclasses.replace(base, seed=record)
        seeded = seed_summary(model, SeedWeight(n_seed=59, n_human=1, weight=0.15))
        assert f"Seeded from condition cond-a (a.tethermodel, by curator at {shown}; " in seeded
        waits, settled = ((ConditionSeed(record, waiting),) for waiting in (True, False))
        first = pending_seed_text(waits, None)
        assert f"(a.tethermodel, by curator at {shown}) is not in a model yet" in first
        again = pending_seed_text(settled, None)
        assert f"(a.tethermodel, by curator at {shown}) gave this condition" in again
        later = pending_seed_text(settled, another)
        assert f"(a.tethermodel, by curator at {shown}) is not in this model" in later
        assert model.seed == record and record.timestamp == stored
        assert (
            pending_seed_text(waits, model) == pending_seed_text(settled, model) == ""
        )  # compared as stored, not as shown


def test_the_list_counts_of_a_condition() -> None:
    from tether.services.curation import ACCEPTED, REJECTED, UNDECIDED, MoleculeState
    from tether.services.ranking_seed import condition_counts

    states = [
        MoleculeState(0, "k0", "m", ACCEPTED),
        MoleculeState(1, "k1", "m", UNDECIDED),
        MoleculeState(2, "k1", "m", REJECTED),  # a key decided on another of its rows
        MoleculeState(3, "k3", "m", UNDECIDED),
        MoleculeState(4, "k4", "m", REJECTED),
        None,
    ]
    conditions = {0: "b", 1: "b", 2: "b", 3: "b", 4: "a"}
    # One entry for each undecided row, as the fit takes one training row for each.
    assert condition_counts(states, conditions, "b") == (2, ("k1", "k3"))


def test_prior_keys_follow_the_latest_provisional_event(tmp_path) -> None:
    from tether.project.labels import (
        LABEL_SOURCE_CROSS_CONDITION,
        LABEL_SOURCE_DEEPLASI,
        append_provisional_labels,
    )
    from tether.services.ranking_seed import prior_keys

    project, _, cond_b, _ = _store(tmp_path)
    path = Path(project.path)
    k0, k1, k2 = _keys_of(path, cond_b)[:3]
    append_provisional_labels(
        path, {k0: 1, k1: -1}, source=LABEL_SOURCE_CROSS_CONDITION, weight=0.3
    )
    append_provisional_labels(path, {k1: 0, k2: 1}, source=LABEL_SOURCE_DEEPLASI, weight=0.3)
    assert prior_keys(path) == frozenset({k0, k2})


def test_a_corrected_molecule_keeps_its_prior(tmp_path) -> None:
    """The label rows keep the condition they were written with; the fit's rows do not (#2463)."""
    from tether.io.filename import ConditionKey
    from tether.project.condition_model import condition_training_set
    from tether.project.conditions import rekey_condition
    from tether.project.labels import LABEL_SOURCE_CROSS_CONDITION, append_provisional_labels
    from tether.services.ranking_seed import prior_keys

    project, cond_a, cond_b, _ = _store(tmp_path)
    path = Path(project.path)
    undecided_a, keys_b = _keys_of(path, cond_a)[40:], _keys_of(path, cond_b)
    seeded = [*undecided_a, *keys_b]
    append_provisional_labels(
        path, dict.fromkeys(seeded, 1), source=LABEL_SOURCE_CROSS_CONDITION, weight=0.3
    )
    corrected = ConditionKey(construct_variant="corrected")
    new = corrected.condition_id()
    rekey_condition(path, cond_b, corrected)
    rekey_condition(path, cond_a, corrected, confirm=True)

    training = condition_training_set([path], new)
    keys_now = _keys_of(path, new)
    assert len(prior_keys(path) & set(keys_now)) == training.n_train - training.n_human
    assert prior_keys(path) == frozenset(seeded)


def _hold_for_review(path: Path, keys: list[str]) -> list[int]:
    """Mark the rows of ``keys`` as carried labels that wait for review; return the rows."""
    import h5py

    from tether.imaging.extract import read_molecules
    from tether.io import generations

    molecules = read_molecules(path)
    rows = [i for i, k in enumerate(molecules["molecule_key"]) if _text(k) in keys]
    ids = [_text(molecules["molecule_id"][i]) for i in rows]
    with h5py.File(path, "r+") as f:
        generations.append_label_reviews(f, dict.fromkeys(ids, generations.PENDING_LABEL_REVIEW))
    return rows


def test_a_label_that_waits_for_review_is_not_counted(tmp_path) -> None:
    """The decay law's n_human counts only labels that train (Codex review of #1984)."""
    from tether.ml.weighting import seed_weight
    from tether.services.curation import ACCEPTED, REJECTED, UNDECIDED, MoleculeState
    from tether.services.ranking_seed import (
        condition_counts,
        pending_rows,
        read_seed_source,
        seed_advisory,
        write_seed_held,
    )

    project, _, cond_b, model_path = _store(tmp_path)
    path = Path(project.path)
    assert pending_rows(path) == frozenset()
    keys = _keys_of(path, cond_b)
    project.reject(keys[0])
    project.accept(keys[1])  # a carried label that waits for review: it does not train
    rows = _hold_for_review(path, [keys[1]])
    assert pending_rows(path) == frozenset(rows)

    held = _held(project)
    source = read_seed_source(model_path)
    written = write_seed_held(
        held, source, cond_b, seed_advisory(source.model, path, cond_b), override=False, by="c"
    )
    assert written.n_human == 1 and written.weight == seed_weight(1)
    held.release_lock()

    states = [
        MoleculeState(0, "k0", "m", REJECTED),
        MoleculeState(1, "k1", "m", ACCEPTED),  # waits for review
        MoleculeState(2, "k2", "m", UNDECIDED),
        MoleculeState(3, "k3", "m", UNDECIDED),  # waits for review
    ]
    conditions = dict.fromkeys(range(4), "b")
    assert condition_counts(states, conditions, "b", frozenset({1, 3})) == (1, ("k2",))


def test_a_failed_row_write_gives_the_label_table_back_its_length(tmp_path, monkeypatch) -> None:
    """A write that fails after the resize leaves no blank rows (CodeRabbit review of #1984)."""
    import h5py

    from tether.project.labels import (
        LABEL_SOURCE_CROSS_CONDITION,
        append_provisional_labels,
        read_labels,
    )

    project, _, cond_b, _ = _store(tmp_path)
    path = Path(project.path)
    before = len(read_labels(path))
    k0, k1 = _keys_of(path, cond_b)[:2]
    original = h5py.Dataset.__setitem__

    def fail(self, key, value):
        if self.name == "/labels/table":
            raise OSError("disk full")
        return original(self, key, value)

    monkeypatch.setattr(h5py.Dataset, "__setitem__", fail)
    with pytest.raises(OSError, match="disk full"):
        append_provisional_labels(
            path, {k0: 1, k1: -1}, source=LABEL_SOURCE_CROSS_CONDITION, weight=0.3
        )
    monkeypatch.setattr(h5py.Dataset, "__setitem__", original)
    assert len(read_labels(path)) == before


def test_a_failed_restore_says_the_label_table_is_uncertain(tmp_path, monkeypatch) -> None:
    import h5py

    from tether.project.labels import LABEL_SOURCE_CROSS_CONDITION, append_provisional_labels

    project, _, cond_b, _ = _store(tmp_path)
    path = Path(project.path)
    (k0,) = _keys_of(path, cond_b)[:1]
    setitem, resize = h5py.Dataset.__setitem__, h5py.Dataset.resize
    calls = []

    def fail_set(self, key, value):
        if self.name == "/labels/table":
            raise OSError("disk full")
        return setitem(self, key, value)

    def fail_second_resize(self, size, axis=None):
        if self.name == "/labels/table":
            calls.append(size)
            if len(calls) > 1:
                raise OSError("no restore")
        return resize(self, size) if axis is None else resize(self, size, axis)

    monkeypatch.setattr(h5py.Dataset, "__setitem__", fail_set)
    monkeypatch.setattr(h5py.Dataset, "resize", fail_second_resize)
    with pytest.raises(OSError, match="uncertain") as info:
        append_provisional_labels(path, {k0: 1}, source=LABEL_SOURCE_CROSS_CONDITION, weight=0.3)
    assert "disk full" in str(info.value.__cause__)
