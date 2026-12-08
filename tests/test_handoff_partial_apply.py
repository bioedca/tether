# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""A return-leg apply whose edit write fails after the model landed (#1776).

`apply_reconcile` writes in two steps: the imported model, then the window and class
edits. When the second write is refused (another writer took the lock) or fails, the
model stays. These tests pin what the apply then reports, and that a retry of the same
request keeps that model, since it is identical, and writes the rest.
"""

from __future__ import annotations

from contextlib import suppress

import pytest

pytest.importorskip("numpy")
pytest.importorskip("scipy")
pytest.importorskip("h5py")

import h5py  # noqa: E402
import numpy as np  # noqa: E402

from _synth import step_traces as _step_trace  # noqa: E402
from test_handoff import (  # noqa: E402
    _build_store,  # noqa: PLC2701
    _model_idealized,  # noqa: PLC2701
    _returning_smd,  # noqa: PLC2701
    _window_edit_return_leg,  # noqa: PLC2701
    _write_tmaven_model,  # noqa: PLC2701
)
from tether.imaging.extract import read_molecules  # noqa: E402
from tether.project import handoff as _handoff  # noqa: E402
from tether.project import lock as _lock  # noqa: E402
from tether.project.handoff import ReturnLegIncomplete, apply_reconcile  # noqa: E402
from tether.project.idealize import list_idealizations, read_idealization  # noqa: E402
from tether.project.lock import LockedError, LockIdentity  # noqa: E402

_OTHER = LockIdentity(host="OTHER-HOST", user="other", pid=999)


def _setup(tmp_path, means=(0.3, 0.7)):
    donor, acceptor = _step_trace(3, 40), _step_trace(3, 40) * 0.5
    proj, _keys = _build_store(tmp_path / "p.tether", donor, acceptor)
    ret = _window_edit_return_leg(tmp_path, donor, acceptor)
    means = np.asarray(means)
    model = _write_tmaven_model(
        tmp_path / "model.hdf5",
        idealized=_model_idealized(40, 3, means),
        means=means,
        model_type="vb Consensus HMM",
    )
    return proj, ret, model


def _created(proj, name: str) -> str:
    with h5py.File(proj.path, "r") as f:
        return str(f["idealization"][name].attrs["created_utc"])


def _steal_after_the_import(monkeypatch, proj) -> None:
    """Take the lock over, and give it back, right after the model is written."""
    real_import = _handoff._import_model

    def import_then_steal(*args, **kwargs):
        result = real_import(*args, **kwargs)
        assert _lock.release(proj.path, _lock.acquire(proj.path, identity=_OTHER, steal=True))
        return result

    monkeypatch.setattr(_handoff, "_import_model", import_then_steal)


def test_a_steal_between_the_two_writes_reports_the_model_that_landed(tmp_path, monkeypatch):
    proj, ret, model = _setup(tmp_path)
    before = read_molecules(proj.path)["analysis_window"].copy()
    request = {
        "model_path": model,
        "model_name": "imp",
        "accept_windows": True,
        "import_idealization": True,
    }
    _steal_after_the_import(monkeypatch, proj)

    proj.acquire_lock()
    try:
        with pytest.raises(ReturnLegIncomplete) as caught:
            proj.apply_reconcile(ret, require_held_lock=True, **request)
    finally:
        with suppress(Exception):
            proj.release_lock()

    applied = caught.value.applied
    assert applied.idealization_written == "imp"
    assert applied.idealization_kept is None
    assert applied.windows_applied == []
    assert applied.classes_applied == []
    assert isinstance(caught.value.__cause__, LockedError)
    assert "'imp'" in str(caught.value)
    assert "not written" in str(caught.value)
    assert list_idealizations(proj) == ["imp"]
    np.testing.assert_array_equal(read_molecules(proj.path)["analysis_window"], before)
    created = _created(proj, "imp")

    # The same request again keeps the identical model and writes the window it missed.
    monkeypatch.undo()
    proj.acquire_lock()
    try:
        retried = proj.apply_reconcile(ret, require_held_lock=True, **request)
    finally:
        proj.release_lock()
    assert retried.idealization_written is None
    assert retried.idealization_kept == "imp"
    assert len(retried.windows_applied) == 1
    np.testing.assert_array_equal(read_molecules(proj.path)["analysis_window"][1], [0, 25])
    assert list_idealizations(proj) == ["imp"]
    assert _created(proj, "imp") == created  # kept, never written a second time


def test_a_failed_edit_write_reports_the_model_and_a_retry_completes(tmp_path, monkeypatch):
    proj, ret, model = _setup(tmp_path)
    request = {
        "model_path": model,
        "model_name": "imp",
        "accept_windows": True,
        "import_idealization": True,
    }

    def failing(*_args, **_kwargs):
        raise OSError("disk full")

    monkeypatch.setattr(_handoff, "_commit_store_edits", failing)
    with pytest.raises(ReturnLegIncomplete, match="disk full") as caught:
        apply_reconcile(proj, ret, **request)
    assert caught.value.applied.idealization_written == "imp"
    assert isinstance(caught.value.__cause__, OSError)

    monkeypatch.undo()
    retried = apply_reconcile(proj, ret, **request)
    assert retried.idealization_kept == "imp"
    assert len(retried.windows_applied) == 1


def test_a_retry_whose_edit_write_fails_again_reports_the_kept_model(tmp_path, monkeypatch):
    proj, ret, model = _setup(tmp_path)
    request = {"model_path": model, "model_name": "imp", "import_idealization": True}
    apply_reconcile(proj, ret, **request)

    def failing(*_args, **_kwargs):
        raise OSError("disk full")

    monkeypatch.setattr(_handoff, "_commit_store_edits", failing)
    with pytest.raises(ReturnLegIncomplete) as caught:
        apply_reconcile(proj, ret, accept_windows=True, **request)
    assert caught.value.applied.idealization_written is None
    assert caught.value.applied.idealization_kept == "imp"


def test_an_edit_write_that_fails_with_no_model_raises_its_own_error(tmp_path, monkeypatch):
    proj, ret, _model = _setup(tmp_path)

    def failing(*_args, **_kwargs):
        raise OSError("disk full")

    monkeypatch.setattr(_handoff, "_commit_store_edits", failing)
    with pytest.raises(OSError, match="disk full") as caught:
        apply_reconcile(proj, ret, accept_windows=True)
    assert not isinstance(caught.value, ReturnLegIncomplete)


def test_a_different_model_under_the_same_name_is_still_refused(tmp_path):
    proj, ret, model = _setup(tmp_path)
    apply_reconcile(proj, ret, model_path=model, model_name="dup", import_idealization=True)
    created = _created(proj, "dup")
    other = _write_tmaven_model(
        tmp_path / "other.hdf5",
        idealized=_model_idealized(40, 3, np.array([0.2, 0.8])),
        means=np.array([0.2, 0.8]),
        model_type="vb Consensus HMM",
    )
    before = read_molecules(proj.path)["analysis_window"].copy()

    with pytest.raises(FileExistsError, match="'dup'.*differs"):
        apply_reconcile(
            proj,
            ret,
            model_path=other,
            model_name="dup",
            accept_windows=True,
            import_idealization=True,
        )
    # Refused before any write: neither the model nor the window changed.
    assert _created(proj, "dup") == created
    np.testing.assert_array_equal(read_idealization(proj, "dup").means, [0.3, 0.7])
    np.testing.assert_array_equal(read_molecules(proj.path)["analysis_window"], before)


def test_the_edits_are_one_write_so_a_failed_write_leaves_no_row_changed(tmp_path, monkeypatch):
    """Codex on PR 1824: a row-by-row write that fails partway keeps the earlier rows."""
    donor, acceptor = _step_trace(3, 40), _step_trace(3, 40) * 0.5
    proj, _keys = _build_store(tmp_path / "p.tether", donor, acceptor)
    pre = np.zeros(3, dtype="int64")
    post = np.array([20, 25, 40], dtype="int64")  # two window changes
    ret = _returning_smd(tmp_path / "ret.hdf5", donor, acceptor, pre=pre, post=post)
    means = np.array([0.3, 0.7])
    model = _write_tmaven_model(
        tmp_path / "model.hdf5",
        idealized=_model_idealized(40, 3, means),
        means=means,
        model_type="vb Consensus HMM",
    )
    before = read_molecules(proj.path)["analysis_window"].copy()
    real_setitem = h5py.Dataset.__setitem__
    writes = []
    fail = [True]

    def counting(self, key, value):
        if self.name.startswith("/molecules/"):
            writes.append(key)
            if fail[0]:
                raise OSError("disk full")
        return real_setitem(self, key, value)

    monkeypatch.setattr(h5py.Dataset, "__setitem__", counting)
    with pytest.raises(ReturnLegIncomplete, match="disk full"):
        apply_reconcile(
            proj,
            ret,
            model_path=model,
            model_name="imp",
            accept_windows=True,
            import_idealization=True,
        )
    np.testing.assert_array_equal(read_molecules(proj.path)["analysis_window"], before)

    fail[0] = False
    writes.clear()
    retried = apply_reconcile(
        proj, ret, model_path=model, model_name="imp", accept_windows=True, import_idealization=True
    )
    assert len(retried.windows_applied) == 2
    assert len(writes) == 1  # both rows in one write, not one write per row
    np.testing.assert_array_equal(
        read_molecules(proj.path)["analysis_window"], [[0, 20], [0, 25], [0, 40]]
    )


def _two_window_edits(tmp_path):
    donor, acceptor = _step_trace(3, 40), _step_trace(3, 40) * 0.5
    proj, _keys = _build_store(tmp_path / "p.tether", donor, acceptor)
    pre = np.zeros(3, dtype="int64")
    post = np.array([20, 25, 40], dtype="int64")
    ret = _returning_smd(tmp_path / "ret.hdf5", donor, acceptor, pre=pre, post=post)
    means = np.array([0.3, 0.7])
    model = _write_tmaven_model(
        tmp_path / "model.hdf5",
        idealized=_model_idealized(40, 3, means),
        means=means,
        model_type="vb Consensus HMM",
    )
    return proj, ret, model


def test_a_write_that_lands_and_then_fails_reports_what_reads_as_written(tmp_path, monkeypatch):
    """Greptile on PR 1824: one HDF5 write is not all-or-nothing, so read back what landed."""
    proj, ret, model = _two_window_edits(tmp_path)
    request = {
        "model_path": model,
        "model_name": "imp",
        "accept_windows": True,
        "import_idealization": True,
    }
    real_setitem = h5py.Dataset.__setitem__

    def write_then_fail(self, key, value):
        real_setitem(self, key, value)
        if self.name.startswith("/molecules/"):
            raise OSError("closing failed")

    monkeypatch.setattr(h5py.Dataset, "__setitem__", write_then_fail)
    with pytest.raises(ReturnLegIncomplete, match="closing failed") as caught:
        apply_reconcile(proj, ret, **request)
    monkeypatch.undo()

    applied = caught.value.applied
    assert caught.value.edits_read is True
    assert len(applied.windows_applied) == 2
    assert len(applied.stale_after) == 2
    assert "2 window(s) and 0 class(es) of the accepted changes read as written" in str(
        caught.value
    )
    np.testing.assert_array_equal(
        read_molecules(proj.path)["analysis_window"], [[0, 20], [0, 25], [0, 40]]
    )

    # The same request again has nothing left to write but keeps the model.
    retried = apply_reconcile(proj, ret, **request)
    assert retried.idealization_kept == "imp"
    assert retried.windows_applied == []


def test_an_edit_write_whose_result_cannot_be_read_back_says_so(tmp_path, monkeypatch):
    proj, ret, model = _two_window_edits(tmp_path)

    def fail_and_hide(*_args, **_kwargs):
        def unreadable(*_a, **_k):
            raise OSError("unreadable")

        monkeypatch.setattr(_handoff, "read_molecules", unreadable)
        raise OSError("disk full")

    monkeypatch.setattr(_handoff, "_commit_store_edits", fail_and_hide)
    with pytest.raises(ReturnLegIncomplete, match="disk full") as caught:
        apply_reconcile(
            proj,
            ret,
            model_path=model,
            model_name="imp",
            accept_windows=True,
            import_idealization=True,
        )
    assert caught.value.edits_read is False
    assert caught.value.applied.windows_applied == []
    assert "could not be read back" in str(caught.value)


def test_a_model_that_differs_only_in_its_data_type_is_refused(tmp_path):
    """Greptile on PR 1824: the comparison covers ``dtype``, which the import writes."""
    proj, ret, model = _setup(tmp_path)
    apply_reconcile(proj, ret, model_path=model, model_name="dup", import_idealization=True)
    with h5py.File(model, "r+") as f:
        del f["model"]["dtype"]
        f["model"].create_dataset("dtype", data="other")

    with pytest.raises(FileExistsError, match="'dup'.*differs"):
        apply_reconcile(proj, ret, model_path=model, model_name="dup", import_idealization=True)
