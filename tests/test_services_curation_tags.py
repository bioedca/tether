# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""The free-tag service functions behind the trace dock and the Conditions dialog (#634).

The reads give the list state its tags, the completion its tags and the dialog each
condition's tags; the writes refuse a tag the store cannot hold with ``RequestRefused``
and a project another writer holds with ``CommandFailed``, each before any write.
Headless; no Qt.
"""

from __future__ import annotations

import threading
from collections.abc import Callable
from pathlib import Path

import pytest

pytest.importorskip("numpy")
pytest.importorskip("h5py")

import h5py  # noqa: E402
import numpy as np  # noqa: E402

from tether.io.filename import ConditionKey  # noqa: E402
from tether.io.schema import MOLECULES_DTYPE, TABLE, create_project  # noqa: E402
from tether.project import Project, lock  # noqa: E402
from tether.project import conditions as C  # noqa: E402
from tether.project import molecule_edits as M  # noqa: E402
from tether.project.features import WINDOW_WRITE_GUARD  # noqa: E402
from tether.project.lock import LockIdentity  # noqa: E402
from tether.services import CommandFailed, RequestRefused  # noqa: E402
from tether.services import curation as S  # noqa: E402

KEY = ConditionKey(construct_variant="Tbox", dye="Cy3Cy5")
OTHER = LockIdentity(host="HOST-B", user="bob", pid=222)


def _seed(tmp_path: Path, keys: list[str], tags: list[str] | None = None) -> Path:
    path = create_project(tmp_path / "tags.tether")
    rows = np.zeros(len(keys), dtype=MOLECULES_DTYPE)
    for field in MOLECULES_DTYPE.names:
        if MOLECULES_DTYPE[field].kind == "O":
            rows[field] = ""
    rows["molecule_id"] = [f"mol-{i}" for i in range(len(keys))]
    rows["molecule_key"] = keys
    rows["condition_id"] = KEY.condition_id()
    rows["frame_range"] = [0, 10]
    rows["analysis_window"] = [0, 10]
    rows["tags"] = tags if tags is not None else [""] * len(keys)
    with h5py.File(path, "r+") as f:
        table = f["molecules"][TABLE]
        table.resize((len(keys),))
        table[:] = rows
        f["traces"].create_dataset("donor_corrected", data=np.zeros((len(keys), 10), "f4"))
    C.register_condition(path, KEY)
    return path


def test_the_list_state_carries_each_rows_tags(tmp_path: Path) -> None:
    path = _seed(tmp_path, ["k0", "k1"], ["revisit,odd baseline", ""])
    states = S.molecule_states(path)
    assert [s.tags for s in states] == [("revisit", "odd baseline"), ()]


def test_molecule_tags_join_the_rows_of_one_key(tmp_path: Path) -> None:
    path = _seed(tmp_path, ["k0", "k0", "k1"], ["a,b", "b,c", "z"])
    assert S.molecule_tags(path, "k0") == ("a", "b", "c")
    with pytest.raises(KeyError):
        S.molecule_tags(path, "nope")


def test_project_tags_complete_from_molecules_and_conditions_without_pipeline_tags(
    tmp_path: Path,
) -> None:
    path = _seed(tmp_path, ["k0", "k1"], ["Revisit,low-confidence-registration", "alpha"])
    C.add_condition_tag(path, KEY.condition_id(), "pilot")
    assert S.project_tags(path) == ("alpha", "pilot", "Revisit")
    assert S.condition_tags(path) == {KEY.condition_id(): ("pilot",)}
    assert "low-confidence-registration" in S.pipeline_tags()


def test_the_writes_go_through_an_open_project_and_say_whether_they_wrote(
    tmp_path: Path,
) -> None:
    path = _seed(tmp_path, ["k0"])
    project = Project.open(path)
    assert S.add_molecule_tag(project, "k0", "revisit", labeler="ana") is True
    assert S.add_molecule_tag(project, "k0", "revisit") is False
    assert S.add_condition_tag(project, KEY.condition_id(), "pilot") is True
    assert S.remove_molecule_tag(project, "k0", "revisit") is True
    assert S.remove_condition_tag(project, KEY.condition_id(), "pilot") is True
    audit = M.read_tag_audit(path)
    assert audit.shape == (4,)
    assert M._to_str(audit[0]["labeler"]) == "ana"


@pytest.mark.parametrize(
    "call",
    [
        lambda p: S.add_molecule_tag(p, "k0", "a,b"),
        lambda p: S.add_molecule_tag(p, "k0", "  "),
        lambda p: S.remove_molecule_tag(p, "k0", "round-trip-unavailable"),
        lambda p: S.add_molecule_tag(p, "nope", "revisit"),
        lambda p: S.add_condition_tag(p, "not-a-condition", "pilot"),
        lambda p: S.add_condition_tag(p, KEY.condition_id(), "x,y"),
    ],
)
def test_a_refused_tag_raises_request_refused_and_writes_nothing(tmp_path: Path, call) -> None:
    path = _seed(tmp_path, ["k0"])
    with pytest.raises(RequestRefused):
        call(Project.open(path))
    assert M.read_tag_audit(path).shape == (0,)


def test_a_project_another_writer_holds_is_refused(tmp_path: Path) -> None:
    path = _seed(tmp_path, ["k0"])
    lock.acquire(path, identity=OTHER)
    project = Project.open(path)
    with pytest.raises(CommandFailed):
        S.add_molecule_tag(project, "k0", "revisit")
    with pytest.raises(CommandFailed):
        S.add_condition_tag(project, KEY.condition_id(), "pilot")
    assert M.read_tag_audit(path).shape == (0,)


# --- the writer lock and the one guard of the tag log (#1871) ----------------------

#: How long a step waits for a thread that the guard under test should hold back. The
#: tests pass whether the thread is slow or held back; only the faults of #1871 let it finish.
_HELD_BACK_S = 0.2

_CID = KEY.condition_id()

#: Every tag service function, each as a write that changes `_seed_tagged`'s project.
_WRITES = {
    "add_molecule_tag": lambda p: S.add_molecule_tag(p, "k0", "new"),
    "remove_molecule_tag": lambda p: S.remove_molecule_tag(p, "k0", "old"),
    "restore_molecule_tags": lambda p: S.restore_molecule_tags(p, "k0", {"mol-0": ("new", "old")}),
    "add_condition_tag": lambda p: S.add_condition_tag(p, _CID, "new"),
    "remove_condition_tag": lambda p: S.remove_condition_tag(p, _CID, "old"),
}


def _seed_tagged(tmp_path: Path) -> Path:
    """A project whose one molecule and one condition carry the tag ``old``."""
    path = _seed(tmp_path, ["k0"], ["old"])
    C.add_condition_tag(path, _CID, "old")
    return path


def _stored(path: Path) -> tuple[int, tuple[str, ...], dict[str, tuple[str, ...]]]:
    """The length of the tag log and both ``tags`` fields."""
    return len(M.read_tag_audit(path)), S.molecule_tags(path, "k0"), S.condition_tags(path)


def _outcome(call: Callable[[], object], into: list[object]) -> None:
    """Run ``call`` in a thread and keep its result or the exception it raised."""
    try:
        into.append(call())
    except Exception as exc:  # noqa: BLE001 - the test asserts on it
        into.append(exc)


@pytest.mark.parametrize("name", _WRITES)
def test_a_takeover_while_a_tag_write_waits_refuses_the_write(tmp_path: Path, name: str) -> None:
    path = _seed_tagged(tmp_path)
    project = Project.open(path)
    before = _stored(path)
    outcome: list[object] = []
    writer = threading.Thread(target=_outcome, args=(lambda: _WRITES[name](project), outcome))
    with WINDOW_WRITE_GUARD:
        writer.start()
        writer.join(_HELD_BACK_S)
        lock.steal_lock(path, identity=OTHER)
    writer.join(30)
    assert not writer.is_alive()
    assert [type(o) for o in outcome] == [CommandFailed]
    assert _stored(path) == before


@pytest.mark.parametrize("name", _WRITES)
def test_a_session_whose_lock_was_taken_and_released_cannot_write_a_tag(
    tmp_path: Path, name: str
) -> None:
    path = _seed_tagged(tmp_path)
    project = Project.open(path)
    project.acquire_lock()
    before = _stored(path)
    taken, _ = lock.steal_lock(path, identity=OTHER)
    lock.release(path, taken)
    with pytest.raises(CommandFailed):
        _WRITES[name](project)
    assert _stored(path) == before


@pytest.mark.parametrize("held", [False, True], ids=["no-lock", "own-lock"])
def test_a_takeover_waits_for_the_tag_write_that_passed_its_check(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, held: bool
) -> None:
    path = _seed_tagged(tmp_path)
    project = Project.open(path)
    if held:
        project.acquire_lock()
    at_takeover: list[object] = []

    def take_over() -> object:
        lock.steal_lock(path, identity=OTHER)
        return _stored(path)

    thief = threading.Thread(target=_outcome, args=(take_over, at_takeover))
    check = lock.assert_writable

    def check_then_takeover(*args: object, **kwargs: object) -> None:
        check(*args, **kwargs)
        if thief.ident is None:
            thief.start()
            thief.join(_HELD_BACK_S)

    monkeypatch.setattr(lock, "assert_writable", check_then_takeover)
    assert S.add_molecule_tag(project, "k0", "new") is True
    thief.join(30)
    assert not thief.is_alive()
    assert at_takeover == [_stored(path)]  # nothing was written under the new owner's lock
    assert S.molecule_tags(path, "k0") == ("old", "new")


@pytest.mark.parametrize(
    "condition_first", [False, True], ids=["molecule-first", "condition-first"]
)
def test_a_condition_and_a_molecule_tag_write_that_overlap_each_leave_their_row(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, condition_first: bool
) -> None:
    path = _seed_tagged(tmp_path)
    writes = [
        lambda: M.add_molecule_tag(path, "k0", "of-molecule"),
        lambda: C.add_condition_tag(path, _CID, "of-condition"),
    ]
    first, second = reversed(writes) if condition_first else writes
    outcome: list[object] = []
    other = threading.Thread(target=_outcome, args=(second, outcome))
    append = C._append_rows

    class Paused:
        """The log dataset, which lets the other writer in once the first has its length."""

        def __init__(self, ds: h5py.Dataset) -> None:
            self._ds = ds

        @property
        def shape(self) -> tuple[int, ...]:
            return self._ds.shape

        def resize(self, size: tuple[int, ...]) -> None:
            other.start()
            other.join(_HELD_BACK_S)
            self._ds.resize(size)

        def __setitem__(self, where: object, rows: np.ndarray) -> None:
            self._ds[where] = rows

    def append_paused(ds: h5py.Dataset, rows: np.ndarray) -> int:
        return append(ds if other.ident is not None else Paused(ds), rows)

    monkeypatch.setattr(C, "_append_rows", append_paused)
    first()
    other.join(30)
    assert not other.is_alive()
    assert [type(o) for o in outcome] == [np.ndarray]
    logged = [M._to_str(tag) for tag in M.read_tag_audit(path)["tag"]]
    assert sorted(logged) == ["of-condition", "of-molecule", "old"]
    assert S.molecule_tags(path, "k0") == ("old", "of-molecule")
    assert S.condition_tags(path) == {_CID: ("old", "of-condition")}
