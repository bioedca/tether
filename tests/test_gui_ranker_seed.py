# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""The application seeds a condition's ranker from another condition, after the drift advisory.

PRD §7.5 (a condition's model may be seeded from another condition; cross-condition use raises
an advisory, overridable flag), §11.2 (the drift level and the seed weight). The acceptance
criteria of #644, one or more tests each:

1. The values shown equal what ``condition_drift`` returns for the same inputs.
2. A flagged seed can be used only after an explicit override, and the override is recorded.
3. An unflagged seed is used without a warning.
4. Seed labels carry the weight the decay law gives, and the weight shown changes as human
   labels accrue.
5. Loading a model from a different condition by hand raises the same advisory.

All tests run headless over real two-condition ``.tether`` stores (``_two_condition_store`` of
``tests/test_project_drift.py``): condition A holds the curator's labels and its model; the
seed goes to condition B.
"""

from __future__ import annotations

import importlib.util

import numpy as np
import pytest

pytest.importorskip("h5py")
pytest.importorskip("sklearn")

from test_project_drift import _two_condition_store  # noqa: E402

_HAS_QT = all(importlib.util.find_spec(m) is not None for m in ("pyqtgraph", "PySide6"))
_needs_qt = pytest.mark.skipif(not _HAS_QT, reason="pyqtgraph/PySide6 not installed")
pytestmark = [pytest.mark.gui, _needs_qt]


def _text(value: object) -> str:
    return value.decode() if isinstance(value, bytes) else str(value)


@pytest.fixture
def shell(qapp, qtbot):
    from tether.gui.shell import TetherShell

    s = TetherShell()
    qtbot.addWidget(s.window)
    yield s
    s.close()


def _store(tmp_path, *, fret_b: float):
    """Two conditions; A labeled by its FRET (high E accepted) and its model saved.

    Returns ``(project path, condition A, condition B, model file of A)``.
    """
    from tether.imaging.extract import read_molecules
    from tether.ml.persistence import save_model
    from tether.project.condition_model import train_condition_model
    from tether.project.features import feature_matrix

    path = tmp_path / "two.tether"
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
    model_path = tmp_path / "condition-a.tethermodel"
    save_model(train_condition_model(path, condition_id=cond_a), model_path)
    return path, cond_a, cond_b, model_path


def _open(qtbot, shell, path) -> None:
    assert shell.load_project(path) is not None
    qtbot.waitUntil(lambda: not shell.ranker_busy, timeout=20000)


def _select_condition(shell, path, condition: str) -> int:
    """Select the first molecule of ``condition``; return its ``/molecules`` row."""
    from tether.imaging.extract import read_molecules

    conditions = [_text(c) for c in read_molecules(path)["condition_id"]]
    row = conditions.index(condition)
    shell.molecule_list.setCurrentRow(shell._list_row(row))
    return row


def _seed(qtbot, shell, dialog) -> None:
    from pyqtgraph.Qt import QtCore

    qtbot.mouseClick(dialog.seed_button, QtCore.Qt.MouseButton.LeftButton)
    qtbot.waitUntil(lambda: not shell.ranker_busy, timeout=20000)


def _seed_rows(path, condition: str):
    from tether.project.labels import LABEL_SOURCE_CROSS_CONDITION, read_labels

    return [
        row
        for row in read_labels(path)
        if _text(row["source"]) == LABEL_SOURCE_CROSS_CONDITION
        and _text(row["condition_id"]) == condition
    ]


# --- 1. the values shown are condition_drift's ---------------------------------------------


def test_the_values_shown_equal_condition_drift(qtbot, shell, tmp_path) -> None:
    from tether.gui.seed_dialog import format_number
    from tether.ml.drift import condition_drift
    from tether.project.drift import condition_feature_matrices
    from tether.project.features import feature_matrix

    path, cond_a, cond_b, model_path = _store(tmp_path, fret_b=0.8)
    _open(qtbot, shell, path)
    _select_condition(shell, path, cond_b)
    panel = shell.ranker_panel
    assert panel.button("seed").isEnabled(), panel.button("seed").toolTip()
    dialog = shell.seed_from_file(model_path)
    assert dialog is shell.seed_dialog

    matrices = condition_feature_matrices(path)
    names = feature_matrix(path).feature_names
    expected = condition_drift(matrices[cond_a], matrices[cond_b], names)
    report = dialog.advisory.report
    assert report is not None
    assert [(f.name, f.statistic, f.pvalue, f.drifted) for f in report.features] == [
        (f.name, f.statistic, f.pvalue, f.drifted) for f in expected.features
    ]
    rows = dialog.rows()
    assert [r[1] for r in rows] == [f.name for f in expected.features]
    for row, feature in zip(rows, expected.features, strict=True):
        assert row[2] == format_number(feature.statistic)
        assert row[3] == format_number(feature.pvalue)
        assert row[4] == format_number(expected.corrected_alpha)
        if feature.tested:
            assert row[5] == ("drifted" if feature.drifted else "passes")
    axes = dialog.axes_label.text().splitlines()
    assert [line.split(":")[0] for line in axes] == ["Feature distribution", "FRET range", "SNR"]
    assert axes[1].startswith("FRET range: DRIFTED")


def test_the_rows_of_a_feature_not_tested_and_of_no_report() -> None:
    from tether.gui.seed_dialog import axis_lines, drift_rows, format_number
    from tether.ml.drift import DriftReport, FeatureDrift
    from tether.services.ranking_seed import SeedAdvisory

    nan = float("nan")
    report = DriftReport(
        features=(
            FeatureDrift("snr", nan, nan, 1, 9, tested=False, drifted=False),
            FeatureDrift("n_frames", 0.5, 1e-6, 9, 9, tested=True, drifted=True),
        ),
        alpha=0.05,
    )
    advisory = SeedAdvisory("a", "b", report)
    assert drift_rows(advisory) == [
        ("SNR", "snr", "\u2014", "\u2014", "0.05", "not tested (1 and 9 values)"),
        ("Feature distribution", "n_frames", "0.5", "1e-06", "0.05", "drifted"),
    ]
    assert axis_lines(advisory) == [
        "Feature distribution: DRIFTED (n_frames)",
        "FRET range: not tested",
        "SNR: not tested",
    ]
    assert format_number(nan) == "\u2014"
    assert drift_rows(SeedAdvisory("a", "b", None, "no project")) == []


# --- 2. a flagged seed needs the override, and the model records it ------------------------


def test_a_flagged_seed_is_used_only_after_the_override(qtbot, shell, tmp_path) -> None:
    from pyqtgraph.Qt import QtCore

    from tether.ml.persistence import load_model
    from tether.project.labels import curation_label_of
    from tether.services import RequestRefused
    from tether.services.ranking import default_model_path
    from tether.services.ranking_seed import write_seed_held

    path, cond_a, cond_b, model_path = _store(tmp_path, fret_b=0.8)
    _open(qtbot, shell, path)
    _select_condition(shell, path, cond_b)
    # The model of A accepts every B molecule (B's FRET is above A's median); a human reject
    # in B gives the first fit its second class.
    qtbot.keyClick(shell.molecule_list, QtCore.Qt.Key.Key_Backspace)
    _select_condition(shell, path, cond_b)
    dialog = shell.seed_from_file(model_path)
    assert dialog.advisory.flagged
    assert "flagged" in dialog.advisory_label.text()
    assert not dialog.override_box.isHidden()
    assert not dialog.seed_button.isEnabled()  # no seed without the override
    with pytest.raises(RequestRefused, match="override"):
        write_seed_held(
            shell._curation_project, dialog.source, cond_b, dialog.advisory, override=False
        )
    assert _seed_rows(path, cond_b) == []

    dialog.override_box.setChecked(True)
    assert dialog.seed_button.isEnabled()
    _seed(qtbot, shell, dialog)
    assert "seeded from condition" in shell.ranker_panel.offer_text, shell.ranker_panel.offer_text

    saved = load_model(default_model_path(path, cond_b))
    assert saved.condition_id == cond_b
    assert saved.seed is not None
    assert saved.seed.override is True and saved.seed.drifted is True
    assert "fret_mean" in saved.seed.drifted_features
    assert saved.seed.source_condition == cond_a
    rows = _seed_rows(path, cond_b)
    assert rows and all(_text(r["source_file"]) == model_path.name for r in rows)
    keys = {_text(r["molecule_key"]) for r in rows}
    assert len(keys) == len(rows) == 59  # every undecided molecule of B, once
    assert all(curation_label_of(path, k) == 0 for k in keys)  # a prior never labels


def test_a_seed_whose_first_fit_cannot_run_is_recorded_by_the_next_retrain(
    qtbot, shell, tmp_path
) -> None:
    """The seed record waits for the fit that uses its labels (Codex review of #1984)."""
    from pyqtgraph.Qt import QtCore

    from tether.ml.persistence import load_model
    from tether.services.ranking import default_model_path

    path, cond_a, cond_b, model_path = _store(tmp_path, fret_b=0.8)
    _open(qtbot, shell, path)
    b_row = _select_condition(shell, path, cond_b)
    dialog = shell.seed_from_file(model_path)
    dialog.override_box.setChecked(True)
    _seed(qtbot, shell, dialog)  # every seed label is an accept: no first fit
    offer = shell.ranker_panel.offer_text
    assert "not fitted" in offer and "records the seed" in offer, offer
    assert not default_model_path(path, cond_b).exists()
    assert _seed_rows(path, cond_b)

    _open(qtbot, shell, path)  # a reload of the same project keeps the seed's record
    b_row = _select_condition(shell, path, cond_b)
    shell.molecule_list.setCurrentRow(shell._list_row(b_row))
    qtbot.keyClick(shell.molecule_list, QtCore.Qt.Key.Key_Backspace)  # the second class
    assert shell.finish_movie()  # the open movie is of condition B
    assert shell.retrain_model(), shell.ranker_panel.offer_text
    qtbot.waitUntil(lambda: not shell.ranker_busy, timeout=20000)
    assert "seeded from condition" in shell.ranker_panel.offer_text, shell.ranker_panel.offer_text
    saved = load_model(default_model_path(path, cond_b))
    assert saved.seed is not None
    assert saved.seed.source_condition == cond_a and saved.seed.override is True
    assert not shell._pending_seeds  # recorded once


def test_a_switch_to_another_project_drops_a_pending_seed(qtbot, shell, tmp_path) -> None:
    """Opening another project ends the pending seed, as Close project does (CodeRabbit)."""
    path, _, cond_b, model_path = _store(tmp_path, fret_b=0.8)
    other = tmp_path / "other"
    other.mkdir()
    other_path, *_ = _store(other, fret_b=0.5)
    _open(qtbot, shell, path)
    _select_condition(shell, path, cond_b)
    dialog = shell.seed_from_file(model_path)
    dialog.override_box.setChecked(True)
    _seed(qtbot, shell, dialog)  # the first fit cannot run: the record waits
    assert cond_b in shell._pending_seeds
    _open(qtbot, shell, other_path)
    _open(qtbot, shell, path)
    assert shell._pending_seeds == {}


def test_a_seed_is_refused_for_a_condition_that_has_a_model(qtbot, shell, tmp_path) -> None:
    """Load model… of another condition cannot seed a condition with a model (CodeRabbit)."""
    from pyqtgraph.Qt import QtCore

    from tether.services.ranking import default_model_path

    path, _, cond_b, model_path = _store(tmp_path, fret_b=0.5)
    _open(qtbot, shell, path)
    _select_condition(shell, path, cond_b)
    _seed(qtbot, shell, shell.seed_from_file(model_path))  # B has a model now
    saved = default_model_path(path, cond_b)
    before = (len(_seed_rows(path, cond_b)), saved.read_bytes())

    _select_condition(shell, path, cond_b)
    assert shell.load_model_file(model_path) is False  # the advisory, not a load
    dialog = shell.seed_dialog
    assert dialog is not None
    qtbot.mouseClick(dialog.seed_button, QtCore.Qt.MouseButton.LeftButton)
    qtbot.waitUntil(lambda: not shell.ranker_busy, timeout=20000)
    assert (len(_seed_rows(path, cond_b)), saved.read_bytes()) == before


def test_a_seed_is_refused_before_its_labels_when_the_model_cannot_be_saved(
    qtbot, shell, tmp_path
) -> None:
    """Another session's model lock, or its new model file, refuses the seed first (#1994)."""
    from tether.project.labels import read_labels
    from tether.project.lock import LockIdentity
    from tether.project.model_artifact import model_writer
    from tether.services.ranking import default_model_path

    path, _, cond_b, model_path = _store(tmp_path, fret_b=0.5)
    _open(qtbot, shell, path)
    b_row = _select_condition(shell, path, cond_b)
    before = len(read_labels(path))
    model_b = default_model_path(path, cond_b)
    model_b.write_bytes(b"the first model of another session")
    _seed(qtbot, shell, shell.seed_from_file(model_path))
    message = shell.window.statusBar().currentMessage()
    assert message.startswith("Seed refused: the model file"), message
    assert len(read_labels(path)) == before
    assert not shell.model_sessions[cond_b].owner
    model_b.unlink()
    shell.molecule_list.setCurrentRow(shell._list_row(b_row + 1))  # looks for the file again

    dialog = shell.seed_from_file(model_path)
    with model_writer(model_b, identity=LockIdentity(host="lab-2", user="other", pid=1)):
        _seed(qtbot, shell, dialog)
        message = shell.window.statusBar().currentMessage()
        assert message.startswith("Seed refused: other@lab-2 holds the model's lock"), message
    assert len(read_labels(path)) == before
    assert not shell._pending_seeds and not model_b.exists()
    panel = shell.ranker_panel
    assert "other@lab-2 holds the model's lock" in panel.condition_model_text
    assert not panel.button("seed").isEnabled()
    assert "other@lab-2" in panel.button("seed").toolTip()


def _refused_for_a_file(qtbot, shell, tmp_path, action: str):
    """Refuse a seed or a retrain of B for a model file that appeared after the project opened.

    Returns ``(project path, condition B, B's row, B's model file)``.
    """
    from tether.ml.features import FEATURE_NAMES
    from tether.ml.persistence import save_model, train_portable_model
    from tether.services.ranking import default_model_path

    path, _, cond_b, source = _store(tmp_path, fret_b=0.5)
    _open(qtbot, shell, path)
    b_row = _select_condition(shell, path, cond_b)
    assert shell.finish_movie()  # Retrain model is for the open movie now, of condition B
    panel = shell.ranker_panel
    assert panel.button("seed").isEnabled() and panel.button("retrain").isEnabled()
    x = np.random.default_rng(0).normal(size=(20, len(FEATURE_NAMES)))
    model_b = default_model_path(path, cond_b)
    save_model(train_portable_model(x, x[:, 0] > 0, FEATURE_NAMES, condition_id=cond_b), model_b)
    if action == "seed":
        _seed(qtbot, shell, shell.seed_from_file(source))
    else:
        assert not shell.retrain_model()
    message = shell.window.statusBar().currentMessage()
    assert "loads one only after you choose it" in message, message
    return path, cond_b, b_row, model_b


@pytest.mark.parametrize("action", ["seed", "retrain"])
def test_the_dock_says_why_a_new_model_file_refused_and_loads_it(
    qtbot, shell, tmp_path, action
) -> None:
    """The area and both tooltips keep the reason until **Load model…** (#2386)."""
    _, cond_b, _, model_b = _refused_for_a_file(qtbot, shell, tmp_path, action)
    panel = shell.ranker_panel
    text = panel.condition_model_text
    assert f"the model file {model_b} is not loaded" in text and "Load model…" in text, text
    assert "makes the first one" not in text
    for key in ("seed", "retrain"):
        assert not panel.button(key).isEnabled()
        tip = panel.button(key).toolTip()
        assert "the model file is not loaded" in tip and "Load model…" in tip, tip
    assert panel.button("load").isEnabled()
    assert not shell.model_sessions[cond_b].owner
    if action == "retrain":  # the line below the area does not say it a second time
        assert "unavailable" not in panel.offer_text, panel.offer_text

    assert shell.finish_movie()
    assert "unavailable: the model file is not loaded" in panel.offer_text
    assert shell.load_model_file(model_b)
    assert "unavailable" not in panel.offer_text, panel.offer_text  # it is on now
    assert f"the model of condition {cond_b} on the labels" in panel.offer_text
    assert "the next movies are sorted" in shell.window.statusBar().currentMessage().lower()
    assert f"Model loaded from {model_b}" in panel.condition_model_text
    assert panel.button("retrain").isEnabled(), panel.button("retrain").toolTip()
    assert "has a model" in panel.button("seed").toolTip()


@pytest.mark.parametrize("action", ["seed", "retrain"])
def test_the_dock_offers_seed_and_retrain_again_once_the_file_is_gone(
    qtbot, shell, tmp_path, action
) -> None:
    """A selection looks for the file again, while the refusal stands (#2386)."""
    path, cond_b, b_row, model_b = _refused_for_a_file(qtbot, shell, tmp_path, action)
    panel = shell.ranker_panel
    buttons = [panel.button("seed"), panel.button("retrain")]
    shell.molecule_list.setCurrentRow(shell._list_row(b_row + 1))  # the file is still there
    assert not any(b.isEnabled() for b in buttons)
    assert shell.finish_movie()
    assert "unavailable: the model file is not loaded" in panel.offer_text
    model_b.unlink()
    assert not any(b.isEnabled() for b in buttons)
    shell.molecule_list.setCurrentRow(shell._list_row(b_row + 2))
    assert all(b.isEnabled() for b in buttons), [b.toolTip() for b in buttons]
    assert "A retrain makes the first one" in panel.condition_model_text
    assert "unavailable" not in panel.offer_text, panel.offer_text
    assert f"the model of condition {cond_b} on the labels" in panel.offer_text
    assert _seed_rows(path, cond_b) == []


# --- 3. an unflagged seed: no warning -------------------------------------------------------


def test_a_seed_keeps_the_offer_of_a_movie_of_another_condition(qtbot, shell, tmp_path) -> None:
    path, cond_a, cond_b, model_path = _store(tmp_path, fret_b=0.5)
    _open(qtbot, shell, path)
    _select_condition(shell, path, cond_a)
    _select_condition(shell, path, cond_b)  # the movie of condition A ends (#1897)
    offer = f"Movie mov-A: retrain the model of condition {cond_a} on the labels so far?"
    assert shell.ranker_panel.offer_text == offer
    _seed(qtbot, shell, shell.seed_from_file(model_path))
    result, standing = shell.ranker_panel.offer_text.splitlines()
    assert f"Model of condition {cond_b} seeded from condition {cond_a}" in result
    assert standing == offer


def test_an_unflagged_seed_is_used_without_a_warning(qtbot, shell, tmp_path) -> None:
    from tether.ml.persistence import load_model
    from tether.services.ranking import default_model_path

    path, cond_a, cond_b, model_path = _store(tmp_path, fret_b=0.5)
    _open(qtbot, shell, path)
    _select_condition(shell, path, cond_b)
    dialog = shell.seed_from_file(model_path)
    assert not dialog.advisory.flagged
    assert dialog.override_box.isHidden()
    assert dialog.seed_button.isEnabled()
    assert "found no drift" in dialog.advisory_label.text()
    assert "flagged" not in dialog.advisory_label.text()
    _seed(qtbot, shell, dialog)
    saved = load_model(default_model_path(path, cond_b))
    assert saved.seed is not None and saved.seed.override is False
    assert saved.seed.drifted is False
    text = shell.ranker_panel.condition_model_text
    assert f"Seeded from condition {cond_a}" in text, text
    assert not shell.ranker_panel.button("seed").isEnabled()  # B has a model now


# --- 4. the decay law, and the weight shown -------------------------------------------------


def test_seed_labels_carry_the_decay_weight_and_the_area_follows(qtbot, shell, tmp_path) -> None:
    from pyqtgraph.Qt import QtCore

    from tether.ml.weighting import DEFAULT_SEED_WEIGHT, seed_weight
    from tether.project.condition_model import condition_training_set

    path, _, cond_b, model_path = _store(tmp_path, fret_b=0.5)
    _open(qtbot, shell, path)
    b_row = _select_condition(shell, path, cond_b)
    _seed(qtbot, shell, shell.seed_from_file(model_path))
    rows = _seed_rows(path, cond_b)
    assert {float(r["weight"]) for r in rows} == {seed_weight(0)}

    def shown() -> str:
        return shell.ranker_panel.condition_model_text

    n_seed = len(rows)
    assert f"{n_seed} provisional labels at {DEFAULT_SEED_WEIGHT:.4g} each" in shown()

    # Two human rejects in B: the weight shown is w0 / (1 + 2), on two seed labels fewer.
    # (Backspace, as a push button that has the focus keeps the Space key, #832.)
    shell.molecule_list.setCurrentRow(shell._list_row(b_row))
    qtbot.keyClick(shell.molecule_list, QtCore.Qt.Key.Key_Backspace)
    shell.molecule_list.setCurrentRow(shell._list_row(b_row + 1))
    qtbot.keyClick(shell.molecule_list, QtCore.Qt.Key.Key_Backspace)
    shell.molecule_list.setCurrentRow(shell._list_row(b_row + 2))
    w = seed_weight(2)
    assert f"{n_seed - 2} provisional labels at {w:.4g} each" in shown(), shown()
    assert "(w₀ / (1 + 2 human labels))" in shown()

    # The fit's weights are the decay law's for the same labels.
    training = condition_training_set([path], cond_b)
    assert training.n_human == 2
    assert sorted(set(training.sample_weight.tolist())) == sorted({1.0, w})


def test_the_seed_mark_goes_once_the_seed_is_negligible(qtbot, shell, tmp_path) -> None:
    from tether.services.ranking_seed import SeedWeight

    weight = SeedWeight(n_seed=10, n_human=2, weight=0.1)
    assert weight.total == pytest.approx(1.0) and not weight.negligible
    assert SeedWeight(n_seed=10, n_human=3, weight=0.075).negligible

    path, cond_a, cond_b, model_path = _store(tmp_path, fret_b=0.5)
    _open(qtbot, shell, path)
    _select_condition(shell, path, cond_b)
    _seed(qtbot, shell, shell.seed_from_file(model_path))
    shell._prior_keys = {}  # as if every seed label had a human label over it
    shell._show_condition_model(shell.molecule_list.currentRow())
    text = shell.ranker_panel.condition_model_text
    assert f"Seed from condition {cond_a} is now negligible" in text, text


# --- 5. a model of another condition, loaded by hand ---------------------------------------


def test_loading_another_conditions_model_raises_the_advisory(qtbot, shell, tmp_path) -> None:
    from tether.services.ranking import default_model_path

    path, cond_a, cond_b, model_path = _store(tmp_path, fret_b=0.8)
    _open(qtbot, shell, path)
    _select_condition(shell, path, cond_b)
    assert not shell.load_model_file(model_path)
    dialog = shell.seed_dialog
    assert dialog is not None
    assert (dialog.advisory.source_condition, dialog.advisory.target_condition) == (
        cond_a,
        cond_b,
    )
    assert dialog.advisory.flagged and not dialog.seed_button.isEnabled()
    assert shell.model_sessions[cond_b].model is None  # nothing was loaded
    dialog.dialog.reject()
    assert shell.seed_dialog is None
    assert "cancelled" in shell.window.statusBar().currentMessage()
    assert _seed_rows(path, cond_b) == []
    assert not default_model_path(path, cond_b).exists()
