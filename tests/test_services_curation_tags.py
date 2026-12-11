# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""The free-tag service functions behind the trace dock and the Conditions dialog (#634).

The reads give the list state its tags, the completion its tags and the dialog each
condition's tags; the writes refuse a tag the store cannot hold with ``RequestRefused``
and a project another writer holds with ``CommandFailed``, each before any write.
Headless; no Qt.
"""

from __future__ import annotations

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
