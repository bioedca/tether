# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""The application loads, retrains and saves the condition's ranker model (#640).

PRD §7.5 (UC3: load, curate one movie, warm-start-retrain, save, reload on the next movie),
§5.1 ``/models``. The rules under test, one or more tests each:

1. The UC3 loop runs for two movies in the application, and its model is the model of the
   library loop (``train_condition_model``, ``retrain_condition_model``, ``model_writer``)
   for the same labels and seeds: the same pickled ranker bytes.
2. A retrain never re-sorts the movie that is open; the next movies are sorted by it.
3. A curator who is not the model's owner cannot overwrite it, and the dock says why.
4. Cancel leaves the saved model unchanged.
5. With too few labels, the retrain says how many are needed.
6. When a project opens, the model that ``/models`` names is found but not unpickled until
   the curator chooses it with "Load model…" (a model file can run code, ADR-0035); then it
   shows in the dock and pre-sorts, and a later open in the same run loads it. "Load
   model…" uses another file and the project records it.
7. A saved model whose ``/models`` record failed is used, and the dock says so.

All tests run headless over real ``.tether`` stores (``ranked_store`` of
``tests/test_services_ranking.py``).
"""

from __future__ import annotations

import importlib.util
import threading
import zipfile
from pathlib import Path

import pytest

pytest.importorskip("h5py")
pytest.importorskip("sklearn")

from test_services_ranking import ranked_store  # noqa: E402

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


def _open(qtbot, shell, path) -> None:
    assert shell.load_project(path) is not None
    qtbot.waitUntil(lambda: not shell.ranker_busy, timeout=20000)


def _molecules(path) -> tuple[list[str], list[str], str]:
    from tether.imaging.extract import read_molecules

    rows = read_molecules(path)
    return (
        [_text(m) for m in rows["movie_id"]],
        [_text(k) for k in rows["molecule_key"]],
        _text(rows["condition_id"][0]),
    )


def _pickled_ranker(path: Path) -> bytes:
    with zipfile.ZipFile(path) as zf:
        return zf.read("model.pkl")


def _sha(path: Path) -> str | None:
    from tether.project.model_artifact import artifact_sha256

    return artifact_sha256(path)


def _select(shell, store_row: int) -> None:
    shell.molecule_list.setCurrentRow(shell._list_row(store_row))


def _label_in_app(qtbot, shell, rows, goods) -> None:
    """Accept the good rows and reject the bad ones with the curation keys."""
    from pyqtgraph.Qt import QtCore

    for row in rows:
        _select(shell, row)
        key = QtCore.Qt.Key.Key_Space if goods[row] else QtCore.Qt.Key.Key_Backspace
        qtbot.keyClick(shell.molecule_list, key)


def _retrain(qtbot, shell) -> None:
    assert shell.retrain_model(), shell.ranker_panel.offer_text
    qtbot.waitUntil(lambda: not shell.ranker_busy, timeout=20000)
    assert "retrained and saved" in shell.ranker_panel.offer_text, shell.ranker_panel.offer_text


def _goods(per_movie: int = 10, movies: int = 2) -> list[bool]:
    """The good rows of ``ranked_store``, in ``/molecules`` order."""
    return [(i + m) % 2 == 0 for m in range(movies) for i in range(per_movie)]


# --- 1. the UC3 loop, and the library loop ------------------------------------------------


def test_the_loop_over_two_movies_gives_the_library_model(qtbot, shell, tmp_path) -> None:
    from tether.ml.persistence import load_model
    from tether.project.condition_model import retrain_condition_model, train_condition_model
    from tether.project.model_artifact import model_writer, read_model_reference
    from tether.services.ranking import default_model_path

    app_dir, lib_dir = tmp_path / "app", tmp_path / "lib"
    app_dir.mkdir()
    lib_dir.mkdir()
    project, _ = ranked_store(app_dir, labeled=0)
    library, lib_keys = ranked_store(lib_dir, labeled=0)
    movies, _, cid = _molecules(project.path)
    goods = _goods()
    first = [r for r in range(len(movies)) if movies[r] == movies[0]][:6]
    second = [r for r in range(len(movies)) if movies[r] != movies[0]][:6]
    model_path = default_model_path(project.path, cid)

    _open(qtbot, shell, project.path)
    assert "No model loaded" in shell.ranker_panel.condition_model_text
    _label_in_app(qtbot, shell, first, goods)
    _select(shell, second[0])  # the move to the next movie ends the first
    assert "retrain the model of condition" in shell.ranker_panel.offer_text
    _retrain(qtbot, shell)
    after_first = _pickled_ranker(model_path)
    _label_in_app(qtbot, shell, second, goods)
    assert shell.finish_movie()
    _retrain(qtbot, shell)

    # The library loop, on an identical store labeled the same way at each step.
    lib_model = lib_dir / "lib.tethermodel"
    lib = library.path
    for row in first:
        (library.accept if goods[row] else library.reject)(lib_keys[row])
    with model_writer(lib_model) as writer:
        writer.save(train_condition_model(lib, condition_id=cid, video_id=movies[0]), project=lib)
    assert _pickled_ranker(lib_model) == after_first
    for row in second:
        (library.accept if goods[row] else library.reject)(lib_keys[row])
    with model_writer(lib_model) as writer:
        writer.save(retrain_condition_model(writer.load(), lib, video_id=movies[second[0]]))

    assert _pickled_ranker(model_path) == _pickled_ranker(lib_model)
    app, ref = load_model(model_path), load_model(lib_model)
    assert (app.n_retrains, app.videos_seen, app.n_train) == (
        ref.n_retrains,
        ref.videos_seen,
        ref.n_train,
    )
    reference = read_model_reference(project.path, cid)
    assert reference is not None and reference.is_current()
    assert "12 human labels" in shell.ranker_panel.condition_model_text


# --- 2. the open movie keeps its order ----------------------------------------------------


def test_a_retrain_never_resorts_the_open_movie(qtbot, shell, tmp_path) -> None:
    from pyqtgraph.Qt import QtCore

    project, _ = ranked_store(tmp_path, labeled=4)
    movies, keys, _ = _molecules(project.path)
    _open(qtbot, shell, project.path)
    open_movie = movies[0]
    own = [r for r in shell.list_store_rows if movies[r] == open_movie]
    _select(shell, own[0])
    before_rows = shell.list_store_rows
    before_scores = dict(zip(before_rows, shell.molecule_view.scores, strict=True))
    # More labels in the open movie, then the retrain. `own` is in list order, and the list
    # order of tied scores follows the molecule ids, which each run draws anew. The store
    # labels the first four rows of the movie, so the next four in file order have no label,
    # and each label that the app writes is a new one for the retrain to fit on (#2010).
    _label_in_app(qtbot, shell, sorted(own)[4:8], _goods())
    _select(shell, own[0])
    panel = shell.ranker_panel
    qtbot.mouseClick(panel.button("finish"), QtCore.Qt.MouseButton.LeftButton)
    assert "retrain the model of condition" in panel.offer_text
    qtbot.mouseClick(panel.button("retrain"), QtCore.Qt.MouseButton.LeftButton)
    shell.molecule_list.setCurrentRow(-1)  # a filter can clear the selection during the fit
    qtbot.waitUntil(lambda: not shell.ranker_busy, timeout=20000)
    assert "retrained and saved" in panel.offer_text, panel.offer_text

    after = shell.list_store_rows
    assert [r for r in after if movies[r] == open_movie] == own
    scores = dict(zip(after, shell.molecule_view.scores, strict=True))
    assert all(scores[r] == before_scores[r] for r in own)
    session = shell.model_sessions[_molecules(project.path)[2]]
    other = [r for r in after if movies[r] != open_movie]
    assert [scores[r] for r in other] == sorted((scores[r] for r in other), reverse=True)
    assert any(scores[r] != before_scores[r] for r in other)  # the new model scored them
    assert session.model is not None and session.owner
    assert len(after) == len(keys)


# --- 3. only the owner saves --------------------------------------------------------------


def test_a_curator_who_is_not_the_owner_cannot_overwrite(qtbot, shell, tmp_path) -> None:
    from tether.project.condition_model import train_condition_model
    from tether.project.lock import LockIdentity
    from tether.project.model_artifact import model_writer
    from tether.services.ranking import default_model_path

    project, _ = ranked_store(tmp_path)
    _, _, cid = _molecules(project.path)
    path = default_model_path(project.path, cid)
    with model_writer(path) as writer:
        writer.save(train_condition_model(project.path, condition_id=cid))
    saved = _sha(path)
    other = LockIdentity(host="lab-2", user="other", pid=1)
    with model_writer(path, identity=other):
        _open(qtbot, shell, project.path)
        assert shell.load_model_file(path)  # the curator chooses the shared file
        panel = shell.ranker_panel
        assert "other@lab-2 holds the model's lock" in panel.condition_model_text
        assert not panel.button("retrain").isEnabled()
        assert "other@lab-2" in panel.button("retrain").toolTip()
        assert shell.model_sessions[cid].model is not None  # it still pre-sorts
        assert not shell.retrain_model()
        assert "other@lab-2" in panel.offer_text
        assert _sha(path) == saved


# --- 4. cancel ----------------------------------------------------------------------------


def test_cancel_leaves_the_saved_model_unchanged(qtbot, shell, tmp_path, monkeypatch) -> None:
    from tether.project import condition_model

    project, _ = ranked_store(tmp_path)
    _open(qtbot, shell, project.path)
    assert shell.finish_movie()
    _retrain(qtbot, shell)  # the first save: there is a model on disk
    path = shell.model_sessions[_molecules(project.path)[2]].path
    saved = _sha(path)

    release = threading.Event()
    real = condition_model.fit_condition_training

    def held(*args, **kwargs):
        release.wait(20)
        return real(*args, **kwargs)

    monkeypatch.setattr(condition_model, "fit_condition_training", held)
    assert shell.retrain_model()
    assert shell.ranker_busy and not shell.ranker_panel.button("retrain").isEnabled()
    assert shell.cancel_retrain()
    release.set()
    qtbot.waitUntil(lambda: not shell.ranker_busy, timeout=20000)
    assert "cancelled" in shell.ranker_panel.offer_text
    assert _sha(path) == saved


# --- 5. too few labels --------------------------------------------------------------------


def test_too_few_labels_says_how_many_are_needed(qtbot, shell, tmp_path) -> None:
    project, _ = ranked_store(tmp_path, one_class=True)
    _open(qtbot, shell, project.path)
    assert shell.finish_movie()
    assert not shell.retrain_model()
    text = shell.ranker_panel.offer_text
    assert "at least 1 accepted and 1 rejected" in text
    assert "12 accepted and 0 rejected" in text


# --- 6. load ------------------------------------------------------------------------------


def test_the_model_models_names_loads_once_chosen_and_presorts(
    qtbot, shell, tmp_path, monkeypatch
) -> None:
    from tether.ml import persistence
    from tether.project.condition_model import train_condition_model
    from tether.project.model_artifact import model_writer

    project, _ = ranked_store(tmp_path)
    movies, _, cid = _molecules(project.path)
    elsewhere = tmp_path / "models" / "shared.tethermodel"
    with model_writer(elsewhere) as writer:
        writer.save(train_condition_model(project.path, condition_id=cid), project=project)
    project.release_lock()

    def no_unpickle(payload):
        raise AssertionError("a model file was unpickled before the curator chose it")

    real = persistence._unpickle_ranker
    monkeypatch.setattr(persistence, "_unpickle_ranker", no_unpickle)
    _open(qtbot, shell, project.path)
    session = shell.model_sessions[cid]
    panel = shell.ranker_panel
    assert session.path == elsewhere and session.model is None and not session.owner
    assert "is not loaded" in panel.condition_model_text
    assert "Load model" in panel.condition_model_text
    assert not panel.button("retrain").isEnabled()
    assert "Load model" in panel.button("retrain").toolTip()
    assert panel.button("load").isEnabled()
    monkeypatch.setattr(persistence, "_unpickle_ranker", real)

    assert shell.load_model_file(elsewhere)
    session = shell.model_sessions[cid]
    assert session.path == elsewhere and session.owner
    text = panel.condition_model_text
    assert str(elsewhere) in text and "12 human labels" in text and "Last trained" in text
    assert panel.button("retrain").isEnabled()

    _open(qtbot, shell, project.path)  # the chosen version is trusted for this run
    assert shell.model_sessions[cid].model is not None
    assert "Pre-sorted by the model of condition" in shell.ranker_panel.model_text


def test_load_model_uses_another_file_and_the_project_records_it(qtbot, shell, tmp_path) -> None:
    from tether.project.condition_model import train_condition_model
    from tether.project.model_artifact import model_writer, read_model_reference

    project, _ = ranked_store(tmp_path)
    _, _, cid = _molecules(project.path)
    other = tmp_path / "other.tethermodel"
    with model_writer(other) as writer:
        writer.save(train_condition_model(project.path, condition_id=cid))
    _open(qtbot, shell, project.path)
    assert shell.ranker_panel.button("load").isEnabled()
    assert shell.load_model_file(other)
    assert shell.model_sessions[cid].path == other
    reference = read_model_reference(project.path, cid)
    assert reference is not None and Path(reference.artifact_path) == other.absolute()

    wrong = tmp_path / "wrong.tethermodel"
    wrong.write_bytes(b"not a model")
    assert not shell.load_model_file(wrong)
    assert "Load model refused" in shell.status_message
    assert shell.model_sessions[cid].path == other  # the model in use stays


# --- 7. the project's other writers ---------------------------------------------------------


def test_no_model_write_while_idealization_owns_the_file(
    qtbot, shell, tmp_path, monkeypatch
) -> None:
    from concurrent.futures import Future

    from tether.gui.shell import TetherShell
    from tether.project import condition_model

    project, _ = ranked_store(tmp_path)
    _open(qtbot, shell, project.path)
    path = shell.model_sessions[_molecules(project.path)[2]].path
    running: Future = Future()
    running.set_result(None)
    idealizing = {"on": True}
    real_future = TetherShell._idealize_future
    monkeypatch.setattr(
        TetherShell,
        "_idealize_future",
        property(lambda self: running if idealizing["on"] else real_future.fget(self)),
    )
    shell._show_condition_model(shell.molecule_list.currentRow())
    assert not shell.ranker_panel.button("retrain").isEnabled()
    assert not shell.retrain_model()
    assert "Idealize in progress" in shell.ranker_panel.offer_text
    assert not shell.load_model_file(tmp_path / "any.tethermodel")

    # An idealization that starts while the model fits: the fit is not saved.
    idealizing["on"] = False
    release = threading.Event()
    real = condition_model.fit_condition_training

    def held(*args, **kwargs):
        release.wait(20)
        return real(*args, **kwargs)

    monkeypatch.setattr(condition_model, "fit_condition_training", held)
    assert shell.retrain_model()
    idealizing["on"] = True
    release.set()
    qtbot.waitUntil(lambda: not shell.ranker_busy, timeout=20000)
    idealizing["on"] = False
    assert "was not saved: Idealize in progress" in shell.ranker_panel.offer_text
    assert not path.exists()


def test_a_model_of_other_features_is_not_loaded(qtbot, shell, tmp_path) -> None:
    import numpy as np

    from tether.ml.persistence import save_model, train_portable_model
    from tether.project.model_artifact import read_model_reference

    project, _ = ranked_store(tmp_path)
    _, _, cid = _molecules(project.path)
    other = tmp_path / "other.tethermodel"
    save_model(
        train_portable_model(
            np.array([[0.0], [1.0], [0.2], [0.9]]),
            np.array([False, True, False, True]),
            ("x",),
            condition_id=cid,
        ),
        other,
    )
    _open(qtbot, shell, project.path)
    before = shell.model_sessions[cid].path
    assert not shell.load_model_file(other)
    assert "cannot score this project" in shell.status_message
    assert shell.model_sessions[cid].path == before
    assert read_model_reference(project.path, cid) is None


# --- 8. a saved model whose record failed ---------------------------------------------------


def test_a_saved_model_whose_record_failed_is_used(qtbot, shell, tmp_path, monkeypatch) -> None:
    from tether.project import lock, model_artifact

    project, _ = ranked_store(tmp_path)
    cid = _molecules(project.path)[2]
    _open(qtbot, shell, project.path)
    assert shell.finish_movie()

    def refused(*args, **kwargs):
        raise lock.LockedError(None, path=project.path)

    monkeypatch.setattr(model_artifact, "record_model_reference", refused)
    assert shell.retrain_model()
    qtbot.waitUntil(lambda: not shell.ranker_busy, timeout=20000)
    text = shell.ranker_panel.offer_text
    assert "retrained and saved" in text and "does not record it" in text, text
    session = shell.model_sessions[cid]
    assert session.model is not None and session.sha256 == _sha(session.path)
