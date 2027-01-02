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
import re

import numpy as np
import pytest

pytest.importorskip("h5py")
pytest.importorskip("sklearn")

from test_project_drift import (  # noqa: E402
    _FILE_B,
    _condition_traces,
    _two_condition_store,
    _write_movie,
)

_HAS_QT = all(importlib.util.find_spec(m) is not None for m in ("pyqtgraph", "PySide6"))
_needs_qt = pytest.mark.skipif(not _HAS_QT, reason="pyqtgraph/PySide6 not installed")
pytestmark = [pytest.mark.gui, _needs_qt]


def _text(value: object) -> str:
    return value.decode() if isinstance(value, bytes) else str(value)


@pytest.fixture
def make_shell(qapp, qtbot):
    """Make shells, each one a new session of the application, and close them all."""
    from tether.gui.shell import TetherShell

    shells = []

    def make():
        s = TetherShell()
        qtbot.addWidget(s.window)
        shells.append(s)
        return s

    yield make
    for s in shells:
        s.close()


@pytest.fixture
def shell(make_shell):
    return make_shell()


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


def _seed_with_no_fit(qtbot, shell, path, condition: str, model_path) -> None:
    """Seed ``condition`` where every seed label is an accept: the first fit is refused."""
    from tether.services.ranking import default_model_path

    _open(qtbot, shell, path)
    _select_condition(shell, path, condition)
    dialog = shell.seed_from_file(model_path)
    dialog.override_box.setChecked(True)
    _seed(qtbot, shell, dialog)
    offer = shell.ranker_panel.offer_text
    assert "not fitted" in offer and "records the seed" in offer, offer
    assert not default_model_path(path, condition).exists()
    assert _seed_rows(path, condition)


def _reject_and_retrain(qtbot, shell, path, condition: str, row: int = 0) -> str:
    """Reject the molecule ``row`` of ``condition`` and retrain; return the offer line."""
    from pyqtgraph.Qt import QtCore

    first = _select_condition(shell, path, condition)
    shell.molecule_list.setCurrentRow(shell._list_row(first + row))
    qtbot.keyClick(shell.molecule_list, QtCore.Qt.Key.Key_Backspace)  # the second class
    assert shell.finish_movie()  # the open movie is of the condition
    assert shell.retrain_model(), shell.ranker_panel.offer_text
    qtbot.waitUntil(lambda: not shell.ranker_busy, timeout=20000)
    return shell.ranker_panel.offer_text


def _model_of(path, condition: str, target, *, seed=None):
    """Save a model of ``condition`` fitted on a copy of ``path`` with its own labels."""
    import shutil

    from tether.ml.persistence import save_model
    from tether.project.condition_model import condition_training_set, fit_condition_training
    from tether.project.core import Project

    copy = target.with_suffix(".tether")
    shutil.copy(path, copy)
    project = Project.open(copy)
    for i, key in enumerate(_text(r["molecule_key"]) for r in _seed_rows(path, condition)):
        (project.accept if i % 2 else project.reject)(key)
    training = condition_training_set([copy], condition)
    save_model(fit_condition_training(None, training, seed=seed), target)
    return target


def test_a_later_session_records_a_seed_whose_first_fit_did_not_finish(
    qtbot, make_shell, tmp_path
) -> None:
    """The record outlives the session, and a model carries it once (#1992)."""
    from tether.ml.persistence import load_model
    from tether.project.pending_seeds import pending_seeds
    from tether.services.ranking import default_model_path

    path, cond_a, cond_b, model_path = _store(tmp_path, fret_b=0.8)
    first = make_shell()
    _seed_with_no_fit(qtbot, first, path, cond_b, model_path)
    waiting = pending_seeds(path)[cond_b]
    first.close()

    shell = make_shell()
    _open(qtbot, shell, path)
    _select_condition(shell, path, cond_b)
    text = shell.ranker_panel.condition_model_text
    assert f"A seed from condition {cond_a}" in text and "is not in a model yet" in text, text
    assert "the next Retrain model that finishes records it" in text, text
    offer = _reject_and_retrain(qtbot, shell, path, cond_b)
    assert f"seeded from condition {cond_a}" in offer, offer
    saved = load_model(default_model_path(path, cond_b))
    assert saved.seed == waiting and saved.seed.override is True
    assert pending_seeds(path) == {}
    assert "is not in a model yet" not in shell.ranker_panel.condition_model_text

    # A later fit takes the record from the model: the project has none to give.
    offer = _reject_and_retrain(qtbot, shell, path, cond_b, row=1)
    assert "retrained and saved" in offer, offer
    again = load_model(default_model_path(path, cond_b))
    assert again.n_retrains == 1 and again.seed == waiting


def test_a_cancelled_first_fit_keeps_the_seed_when_another_project_opens(
    qtbot, shell, tmp_path, monkeypatch
) -> None:
    from tether.gui.tasks import TaskCancelled
    from tether.project.pending_seeds import pending_seeds
    from tether.services import ranking

    path, cond_a, cond_b, model_path = _store(tmp_path, fret_b=0.5)
    other = tmp_path / "other"
    other.mkdir()
    other_path, *_ = _store(other, fret_b=0.5)
    _open(qtbot, shell, path)
    _select_condition(shell, path, cond_b)

    def cancelled(*args, **kwargs):
        raise TaskCancelled

    with monkeypatch.context() as patch:
        patch.setattr(ranking, "fit_retrain", cancelled)
        _seed(qtbot, shell, shell.seed_from_file(model_path))
    assert "records the seed" in shell.ranker_panel.offer_text, shell.ranker_panel.offer_text
    assert cond_b in pending_seeds(path)
    _open(qtbot, shell, other_path)
    assert shell._pending_seeds == {}
    _open(qtbot, shell, path)
    offer = _reject_and_retrain(qtbot, shell, path, cond_b)
    assert f"seeded from condition {cond_a}" in offer, offer
    assert pending_seeds(path) == {}


def test_a_loaded_model_keeps_its_own_seed_and_the_project_keeps_the_waiting_one(
    qtbot, shell, tmp_path
) -> None:
    from dataclasses import replace

    from tether.ml.persistence import load_model
    from tether.project.pending_seeds import pending_seeds

    path, cond_a, cond_b, model_path = _store(tmp_path, fret_b=0.8)
    _seed_with_no_fit(qtbot, shell, path, cond_b, model_path)
    waiting = pending_seeds(path)[cond_b]
    own = replace(waiting, source_condition="cond-own", source_sha256="1" * 64)
    loaded = _model_of(path, cond_b, tmp_path / "own.tethermodel", seed=own)
    _select_condition(shell, path, cond_b)
    assert shell.load_model_file(loaded), shell.window.statusBar().currentMessage()
    text = shell.ranker_panel.condition_model_text
    assert "Seeded from condition cond-own" in text or "Seed from condition cond-own" in text, text
    assert f"A seed from condition {cond_a}" in text and "The project keeps the record" in text
    offer = _reject_and_retrain(qtbot, shell, path, cond_b)
    assert "retrained and saved" in offer, offer
    assert load_model(loaded).seed == own
    assert pending_seeds(path) == {cond_b: waiting}  # kept, not dropped by the save


def test_a_loaded_model_with_no_seed_records_the_waiting_one_at_its_next_fit(
    qtbot, shell, tmp_path
) -> None:
    """The retrain of the loaded model trains on the seed labels, so it records their seed."""
    from tether.ml.persistence import load_model
    from tether.project.pending_seeds import pending_seeds

    path, cond_a, cond_b, model_path = _store(tmp_path, fret_b=0.8)
    _seed_with_no_fit(qtbot, shell, path, cond_b, model_path)
    waiting = pending_seeds(path)[cond_b]
    loaded = _model_of(path, cond_b, tmp_path / "plain.tethermodel")
    _select_condition(shell, path, cond_b)
    assert shell.load_model_file(loaded), shell.window.statusBar().currentMessage()
    assert shell.model_sessions[cond_b].model.seed is None  # a load changes no record
    assert pending_seeds(path) == {cond_b: waiting}
    assert "is not in a model yet" in shell.ranker_panel.condition_model_text
    offer = _reject_and_retrain(qtbot, shell, path, cond_b)
    assert f"seeded from condition {cond_a}" in offer, offer
    assert load_model(loaded).seed == waiting
    assert pending_seeds(path) == {}


def test_waiting_seeds_that_cannot_be_read_are_reported(
    qtbot, shell, tmp_path, monkeypatch
) -> None:
    """The project still opens, and the dock shows the model with no waiting seed."""
    from tether.project import pending_seeds as module

    def unreadable(path):
        raise ValueError("bad row")

    path, _, cond_b, _ = _store(tmp_path, fret_b=0.5)
    monkeypatch.setattr(module, "condition_seeds", unreadable)
    _open(qtbot, shell, path)
    _select_condition(shell, path, cond_b)
    assert shell._pending_seeds == {}
    said = [m.text for m in shell.messages.history]
    assert any("the waiting seeds cannot be read: bad row" in text for text in said), said
    assert "No model loaded" in shell.ranker_panel.condition_model_text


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


def test_a_seed_that_leaves_the_lock_of_the_model_releases_it_later(
    qtbot, shell, tmp_path, monkeypatch
) -> None:
    """The first read under the model's lock fails, and so does the release (#2737)."""
    from tether.project import lock, model_artifact

    path, _, cond_b, model_path = _store(tmp_path, fret_b=0.5)
    _open(qtbot, shell, path)
    _select_condition(shell, path, cond_b)
    dialog = shell.seed_from_file(model_path)
    session = shell.model_sessions[cond_b]
    shell._lock_release_timer.setInterval(10**8)  # the test runs its slot
    real = model_artifact.artifact_sha256

    def sha256(file):
        if lock.read_lock(file) is not None:
            raise OSError("the share is away")
        return real(file)

    def release(*args):
        raise OSError("the share is away")

    with monkeypatch.context() as away:
        away.setattr(model_artifact, "artifact_sha256", sha256)
        away.setattr(lock, "release", release)
        _seed(qtbot, shell, dialog)
    message = shell.window.statusBar().currentMessage()
    assert message == "Seed refused: the model's lock cannot be taken: the share is away"
    assert lock.read_lock(session.path) is not None and shell.lock_release_pending

    shell._retry_session_release()
    assert session.owner and session.unavailable is None and not shell.lock_release_pending
    shell.close()
    assert lock.read_lock(session.path) is None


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
    # The only movie of the condition is open, so the load gave no trace a score (#2527).
    message = shell.window.statusBar().currentMessage()
    assert str(model_b) in message and "It has given no trace a score yet" in message, message
    assert "sorted by it" not in message, message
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
    # The only movie of B is open, so its model gave no trace a score (#2527).
    offer = shell.ranker_panel.offer_text.splitlines()[0]  # a standing offer can follow
    assert f"seeded from condition {cond_a} and saved" in offer, offer
    assert "It has given no trace a score yet" in offer and "sorted by it" not in offer, offer
    assert shell.window.statusBar().currentMessage() == f"Ranker: {offer}"


# --- a seed that needs the feature values computed again (#2403) ----------------------------


def _change_feature_ids(path, condition: str, count: int | None = None) -> None:
    """Give ``count`` feature rows of ``condition`` (all by default) the id of no molecule."""
    import h5py

    with h5py.File(path, "r+") as f:
        molecules = f["molecules/table"][:]
        ids = {m["molecule_id"] for m in molecules if _text(m["condition_id"]) == condition}
        rows = f["features/table"][:]
        for i in [i for i, mid in enumerate(rows["molecule_id"]) if mid in ids][:count]:
            rows["molecule_id"][i] = f"gone-{i}".encode()
        f["features/table"][...] = rows


def _compute_now(qtbot, shell) -> None:
    from pyqtgraph.Qt import QtCore

    qtbot.mouseClick(shell.ranker_panel.button("compute"), QtCore.Qt.MouseButton.LeftButton)
    qtbot.waitUntil(lambda: not shell.feature_values_busy, timeout=20000)
    qtbot.waitUntil(lambda: not shell.ranker_busy, timeout=20000)
    assert shell.ranker_panel.missing_text is None


@pytest.mark.parametrize("values", ["gone", "of other molecules"])
def test_a_seed_with_no_usable_values_offers_compute_now(qtbot, shell, tmp_path, values) -> None:
    """The feature values go while the dialog is open; the refusal says what to press (#2403)."""
    from tether.services.ranking import default_model_path

    path, _, cond_b, model_path = _store(tmp_path, fret_b=0.5)
    _open(qtbot, shell, path)
    _select_condition(shell, path, cond_b)
    panel = shell.ranker_panel
    dialog = shell.seed_from_file(model_path)
    assert panel.button("compute").isHidden()
    if values == "gone":
        shell._nudge_window(1, -1)  # the end of the analysis window, by one frame
        why, cause = "the project has no feature values", "no /features/table"
    else:
        _change_feature_ids(path, cond_b)
        why = "the feature values do not match the molecules of the project"
        cause = "does not match an active molecule"
    _seed(qtbot, shell, dialog)
    message = shell.messages.latest
    assert message.text == f"Seed refused: {why}; press Compute now to compute them"
    assert cause in message.details[0] and "compute_features" in message.details[0]
    assert message.details[0] in shell.messages.log_file.read_text(encoding="utf-8")
    assert panel.missing_text is not None and not panel.button("compute").isHidden()
    assert _seed_rows(path, cond_b) == []

    _compute_now(qtbot, shell)
    _select_condition(shell, path, cond_b)
    _seed(qtbot, shell, shell.seed_from_file(model_path))
    assert len(_seed_rows(path, cond_b)) == 60
    assert default_model_path(path, cond_b).exists()


def test_a_drift_check_with_no_values_names_compute_now_and_the_dock_shows_it(
    qtbot, shell, tmp_path
) -> None:
    """The values are gone before the dialog opens; its advice leads to the seed (#2559)."""
    path, _, cond_b, model_path = _store(tmp_path, fret_b=0.5)
    _open(qtbot, shell, path)
    _select_condition(shell, path, cond_b)
    shell._nudge_window(1, -1)  # the end of the analysis window, by one frame
    panel = shell.ranker_panel
    assert panel.button("compute").isHidden()
    dialog = shell.seed_from_file(model_path)
    text = dialog.advisory_label.text()
    assert "could not run: the project has no feature values. " in text
    assert text.endswith("Cancel, press Compute now in the Ranker dock, and seed again.")
    assert "compute_features" not in text and "/features" not in text
    assert "Use this seed anyway" not in text and "source projects" not in text
    assert dialog.override_box.isHidden() and not dialog.seed_button.isEnabled()
    assert panel.missing_text is not None and not panel.button("compute").isHidden()
    message = shell.messages.latest
    assert message.text.endswith("the drift check could not run")
    assert "no /features/table" in message.details[0]
    assert message.details[0] in shell.messages.log_file.read_text(encoding="utf-8")

    dialog.dialog.reject()
    _compute_now(qtbot, shell)
    _select_condition(shell, path, cond_b)
    dialog = shell.seed_from_file(model_path)
    assert dialog.advisory.report is not None
    assert shell.messages.latest.details == ()
    _seed(qtbot, shell, dialog)
    assert len(_seed_rows(path, cond_b)) == 60


def test_a_seed_whose_fit_needs_the_values_again_offers_compute_now(qtbot, shell, tmp_path) -> None:
    """One value row matches no molecule: the labels are written, and the fit is refused."""
    from tether.services.ranking import default_model_path

    path, cond_a, cond_b, model_path = _store(tmp_path, fret_b=0.5)
    _open(qtbot, shell, path)
    _select_condition(shell, path, cond_b)
    dialog = shell.seed_from_file(model_path)
    _change_feature_ids(path, cond_b, 1)
    _seed(qtbot, shell, dialog)
    panel, message = shell.ranker_panel, shell.messages.latest
    assert "was not fitted: the feature values do not match" in panel.offer_text
    assert "press Compute now" in panel.offer_text and message.text.endswith(panel.offer_text)
    assert "compute_features" not in message.text and "compute_features" in message.details[0]
    assert panel.missing_text is not None and not panel.button("compute").isHidden()

    _compute_now(qtbot, shell)
    offer = _reject_and_retrain(qtbot, shell, path, cond_b)
    assert f"seeded from condition {cond_a}" in offer, offer
    assert default_model_path(path, cond_b).exists()


def test_a_seed_of_an_unreadable_project_keeps_its_cause(
    qtbot, shell, tmp_path, monkeypatch
) -> None:
    from tether.project import features

    def unreadable(*args, **kwargs):
        raise OSError("the disk is gone")

    path, _, cond_b, model_path = _store(tmp_path, fret_b=0.5)
    _open(qtbot, shell, path)
    _select_condition(shell, path, cond_b)
    dialog = shell.seed_from_file(model_path)
    monkeypatch.setattr(features, "feature_matrix", unreadable)
    _seed(qtbot, shell, dialog)
    said = "Seed failed: cannot read two.tether: the disk is gone"
    assert shell.messages.latest.text == said
    assert shell.ranker_panel.button("compute").isHidden()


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
    shell._prior_keys = frozenset()  # as if every seed label had a human label over it
    shell._show_condition_model(shell.molecule_list.currentRow())
    text = shell.ranker_panel.condition_model_text
    assert f"Seed from condition {cond_a} is now negligible" in text, text


def _provisional_rows(path, condition: str) -> int:
    from tether.project.condition_model import condition_training_set

    training = condition_training_set([path], condition)
    return training.n_train - training.n_human


def _seed_count_shown(shell) -> int:
    text = shell.ranker_panel.condition_model_text
    found = re.search(r"(\d+) provisional labels at", text)
    assert found, text
    return int(found[1])


def _seed_labels_only(path, condition: str, model_path):
    """Write the seed labels of ``condition`` with no window and no fit; return the record."""
    from tether.project.core import Project
    from tether.services.ranking_seed import read_seed_source, seed_advisory, write_seed_held

    source = read_seed_source(model_path)
    advisory = seed_advisory(source.model, path, condition)
    project = Project.open(path)
    project.acquire_lock()
    try:
        return write_seed_held(project, source, condition, advisory, override=True).record
    finally:
        project.release_lock()


def test_the_dock_counts_the_seed_labels_of_two_merged_conditions(qtbot, shell, tmp_path) -> None:
    """C is corrected to B, and both have seed labels: a fit of B trains on all (#2463)."""
    from tether.io.filename import parse_filename
    from tether.ml.persistence import save_model
    from tether.project.condition_model import condition_training_set, fit_condition_training
    from tether.project.conditions import rekey_condition
    from tether.project.core import Project
    from tether.project.features import compute_features
    from tether.services.ranking import default_model_path

    path, _, cond_b, model_path = _store(tmp_path, fret_b=0.5)
    donor, acceptor = _condition_traces(60, seed=3, fret=0.5)
    name = "Bla_UCKOPSB_T-box_35pM_tRNA_900nM_012.tif"
    _write_movie(path, "mov-C", f"{3:064x}", name, donor, acceptor, create=False)
    compute_features(Project.open(path))
    cond_c = parse_filename(name).condition_id
    record = _seed_labels_only(path, cond_b, model_path)
    _seed_labels_only(path, cond_c, model_path)
    assert _provisional_rows(path, cond_b) == _provisional_rows(path, cond_c) == 60
    target = default_model_path(path, cond_b)
    training = condition_training_set([path], cond_b)
    save_model(fit_condition_training(None, training, seed=record), target)
    rekey_condition(path, cond_c, parse_filename(_FILE_B).key, confirm=True)

    _open(qtbot, shell, path)
    _select_condition(shell, path, cond_b)
    assert shell.load_model_file(target)
    assert _seed_count_shown(shell) == _provisional_rows(path, cond_b) == 120

    offer = _reject_and_retrain(qtbot, shell, path, cond_b)
    assert "retrained and saved" in offer, offer
    assert _seed_count_shown(shell) == _provisional_rows(path, cond_b) == 119


def test_the_dock_counts_the_seed_labels_of_a_corrected_condition(
    qtbot, make_shell, tmp_path
) -> None:
    """The first model with the seed's record comes after the correction (#2463, #1992)."""
    from tether.io.filename import ConditionKey
    from tether.project.conditions import rekey_condition

    path, cond_a, cond_b, model_path = _store(tmp_path, fret_b=0.8)
    first = make_shell()
    _seed_with_no_fit(qtbot, first, path, cond_b, model_path)
    first.close()
    corrected = ConditionKey(construct_variant="corrected")
    new = corrected.condition_id()
    rekey_condition(path, cond_b, corrected)

    shell = make_shell()
    _open(qtbot, shell, path)
    offer = _reject_and_retrain(qtbot, shell, path, new)
    assert f"seeded from condition {cond_a}" in offer, offer
    assert _seed_count_shown(shell) == _provisional_rows(path, new) == 59
    assert "is now negligible" not in shell.ranker_panel.condition_model_text


def _seed_and_correct(qtbot, shell, path, cond_b, model_path, key, **options):
    """Seed ``cond_b`` and save its model, close, correct it to ``key``; return the record."""
    from tether.ml.persistence import load_model
    from tether.project.conditions import rekey_condition
    from tether.services.ranking import default_model_path

    _open(qtbot, shell, path)
    _select_condition(shell, path, cond_b)
    _seed(qtbot, shell, shell.seed_from_file(model_path))
    record = load_model(default_model_path(path, cond_b)).seed
    assert record is not None
    shell.close()
    rekey_condition(path, cond_b, key, **options)
    return record


def test_the_first_model_of_a_corrected_condition_shows_the_seed(
    qtbot, make_shell, tmp_path
) -> None:
    """The model of the old condition had the record before the correction (#2464)."""
    from tether.io.filename import ConditionKey
    from tether.ml.persistence import load_model
    from tether.services.ranking import default_model_path

    path, cond_a, cond_b, model_path = _store(tmp_path, fret_b=0.5)
    corrected = ConditionKey(construct_variant="corrected")
    new = corrected.condition_id()
    record = _seed_and_correct(qtbot, make_shell(), path, cond_b, model_path, corrected)

    shell = make_shell()
    _open(qtbot, shell, path)
    _select_condition(shell, path, new)
    text = shell.ranker_panel.condition_model_text
    assert f"A seed from condition {cond_a}" in text, text
    assert "gave this condition provisional labels. Retrain model records the seed" in text, text
    offer = _reject_and_retrain(qtbot, shell, path, new)
    assert f"seeded from condition {cond_a}" in offer, offer
    target = default_model_path(path, new)
    assert load_model(target).seed == record
    text = shell.ranker_panel.condition_model_text
    assert f"Seeded from condition {cond_a}" in text and "A seed from" not in text, text
    shell.close()

    later = make_shell()
    _open(qtbot, later, path)
    _select_condition(later, path, new)
    assert later.load_model_file(target), later.window.statusBar().currentMessage()
    text = later.ranker_panel.condition_model_text
    assert f"Seeded from condition {cond_a}" in text and "A seed from" not in text, text


def test_a_model_with_its_own_seed_keeps_it_when_a_seeded_condition_joins(
    qtbot, make_shell, tmp_path
) -> None:
    """The record of the condition that joined stays in the project, and the dock says so."""
    from dataclasses import replace

    from tether.ml.persistence import load_model, save_model
    from tether.project.condition_model import condition_training_set, fit_condition_training
    from tether.project.conditions import read_condition_keys, sync_conditions
    from tether.services.ranking import default_model_path

    path, cond_a, cond_b, model_path = _store(tmp_path, fret_b=0.5)
    sync_conditions(path)
    key_a = read_condition_keys(path)[cond_a]
    record = _seed_and_correct(qtbot, make_shell(), path, cond_b, model_path, key_a, confirm=True)
    own = replace(record, source_condition="cond-own", source_sha256="1" * 64)
    target = default_model_path(path, cond_a)
    training = condition_training_set([path], cond_a)
    save_model(fit_condition_training(None, training, seed=own), target)

    shell = make_shell()
    _open(qtbot, shell, path)
    _select_condition(shell, path, cond_a)
    assert shell.load_model_file(target), shell.window.statusBar().currentMessage()
    for row in (50, 51):  # before and after a retrain
        text = shell.ranker_panel.condition_model_text
        assert "from condition cond-own" in text, text
        assert f"A seed from condition {cond_a}" in text, text
        assert "The project keeps the record" in text, text
        offer = _reject_and_retrain(qtbot, shell, path, cond_a, row=row)
        assert "retrained and saved" in offer, offer
        assert load_model(target).seed == own
    from tether.project.pending_seeds import condition_seeds

    assert [seed.record for seed in condition_seeds(path)[cond_a]] == [record]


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
