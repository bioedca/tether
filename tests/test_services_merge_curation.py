# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""The personal copy of a locked project and the merge of its labels back (#637, PRD §7.10).

Locks :mod:`tether.services.merge_curation` and the two library functions it adds to
:mod:`tether.project.merge`:

* a personal copy only reads the locked project, opens like any project, holds every molecule
  with its curation state, and takes neither the ``/labels`` log nor the ``/models`` references;
* the preview classifies split files by the rules of the merge itself, so its counts equal what
  the merge then writes, over one file and over two that disagree with each other;
* a merge never changes an existing ``/labels`` row and writes what ``merge_labels`` writes;
* a file that is not a split of the project is refused before anything is written.

Needs h5py (base lock) for the ``.tether`` store.
"""

from __future__ import annotations

import hashlib
import shutil
from typing import TYPE_CHECKING

import numpy as np
import pytest

h5py = pytest.importorskip("h5py")

from tether.services.base import CommandFailed, RequestRefused  # noqa: E402

if TYPE_CHECKING:
    from pathlib import Path

_ACCEPT = 1
_REJECT = -1


def _store(tmp_path: Path, name: str = "rt.tether"):
    from _analysis_store import build_store_with_channels

    rng = np.random.default_rng(7)
    donor = rng.uniform(400.0, 800.0, size=(4, 12))
    acceptor = rng.uniform(200.0, 600.0, size=(4, 12))
    return build_store_with_channels(tmp_path, donor, acceptor, name=name)


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _copy(project_path: Path, name: str):
    from tether.project.core import Project
    from tether.services.merge_curation import create_personal_copy

    copy = create_personal_copy(project_path, project_path.with_name(name))
    return Project.open(copy.path)


def _labels(path: Path) -> np.ndarray:
    from tether.project.labels import read_labels

    return read_labels(path)


def test_a_personal_copy_reads_the_project_and_opens_like_one(tmp_path) -> None:
    from tether.project.labels import curation_labels
    from tether.services.curation import curation_traces
    from tether.services.merge_curation import create_personal_copy, suggested_copy_path

    project, keys = _store(tmp_path)
    project.reject(keys[1], labeler="owner")
    before = _sha(project.path)
    target = suggested_copy_path(project.path, "ana lopez")
    assert target.name == "rt.ana_lopez.tether"

    copy = create_personal_copy(project.path, target)

    assert _sha(project.path) == before  # the locked project is only read
    assert copy.path == target
    assert copy.source == project.path
    assert copy.molecules == len(keys)
    # Every trace the curation view reads is there, with the project's curation state.
    assert len(curation_traces(copy.path, intensity_quantity="corrected")) == len(keys)
    assert curation_labels(copy.path) == curation_labels(project.path)
    # The /labels log, the model references and the lock takeovers are the project's own.
    assert _labels(copy.path).shape[0] == 0
    with h5py.File(copy.path, "r") as f:
        assert len(f["models"]) == 0
        assert "lock_takeovers" not in f["settings"]
    assert suggested_copy_path(project.path, "ana lopez").name == "rt.ana_lopez-2.tether"


def test_a_personal_copy_never_replaces_a_file(tmp_path) -> None:
    from tether.services.merge_curation import create_personal_copy

    project, _ = _store(tmp_path)
    taken = tmp_path / "mine.tether"
    taken.write_bytes(b"keep")
    with pytest.raises(RequestRefused, match="exists already"):
        create_personal_copy(project.path, taken)
    assert taken.read_bytes() == b"keep"
    with pytest.raises(RequestRefused, match="is the locked project"):
        create_personal_copy(project.path, project.path)


def test_a_failed_copy_leaves_no_file(tmp_path, monkeypatch) -> None:
    from tether.services import merge_curation

    project, _ = _store(tmp_path)

    def broken(source, destination):
        raise OSError("disk full")

    monkeypatch.setattr(merge_curation, "_copy_records", broken)
    target = tmp_path / "mine.tether"
    with pytest.raises(CommandFailed, match="disk full"):
        merge_curation.create_personal_copy(project.path, target)
    assert not target.exists()


def test_the_preview_counts_what_the_merge_writes(tmp_path) -> None:
    from tether.project.merge import merge_labels
    from tether.services.merge_curation import merge_held, preview

    project, keys = _store(tmp_path)
    split = _copy(project.path, "rt.ana.tether")
    project.accept(keys[0], labeler="owner")
    split.reject(keys[0], labeler="ana")  # disagrees with the owner
    split.accept(keys[1], labeler="ana")  # the owner has not decided
    split.accept(keys[2], labeler="ana")
    # The same files, merged by the library alone: the application must write the same rows.
    ref = tmp_path / "ref"
    ref.mkdir()
    shutil.copy(project.path, ref / project.path.name)
    shutil.copy(split.path, ref / split.path.name)
    expected = merge_labels(ref / project.path.name, ref / split.path.name)
    before = _labels(project.path)

    (seen,) = preview(project.path, [split.path])
    assert _labels(project.path).shape == before.shape  # a preview writes nothing
    project.acquire_lock()
    try:
        outcome = merge_held(project, [split.path])
    finally:
        project.release_lock()
    (report,) = outcome.reports

    assert seen.appended == report.appended == expected.appended == 3
    assert seen.skipped_duplicate == report.skipped_duplicate == 0
    assert seen.adopted == report.adopted == expected.adopted
    assert seen.conflicts == report.conflicts == expected.conflicts
    assert [c.molecule_key for c in seen.conflicts] == [keys[0]]
    assert outcome.conflict_keys == (keys[0],)
    assert outcome.retrain_conditions == ()  # no model is referenced in /models
    after = _labels(project.path)
    # No existing row is changed or removed, and the new rows are those of merge_labels.
    assert after[: before.shape[0]].tolist() == before.tolist()
    assert after.tolist() == _labels(ref / project.path.name).tolist()
    # A second merge of the same file adds nothing, and its preview says so first.
    (again,) = preview(project.path, [split.path])
    assert (again.appended, again.skipped_duplicate) == (0, 3)


def test_a_preview_of_two_files_takes_them_in_order(tmp_path) -> None:
    from tether.services.merge_curation import merge_held, preview

    project, keys = _store(tmp_path)
    ana = _copy(project.path, "rt.ana.tether")
    ben = _copy(project.path, "rt.ben.tether")
    ana.accept(keys[3], labeler="ana")
    ben.reject(keys[3], labeler="ben")

    first, second = preview(project.path, [ana.path, ben.path])
    assert first.adopted == (keys[3],)
    assert [c.molecule_key for c in second.conflicts] == [keys[3]]
    project.acquire_lock()
    try:
        outcome = merge_held(project, [ana.path, ben.path])
    finally:
        project.release_lock()
    assert [r.adopted for r in outcome.reports] == [first.adopted, second.adopted]
    assert [r.conflicts for r in outcome.reports] == [first.conflicts, second.conflicts]
    assert [r.appended for r in outcome.reports] == [first.appended, second.appended]


def test_a_file_of_another_project_is_refused_before_any_write(tmp_path) -> None:
    from tether.services.merge_curation import merge_held, preview

    project, _ = _store(tmp_path)
    other_dir = tmp_path / "other"
    other_dir.mkdir()
    other, other_keys = _store(other_dir, name="other.tether")
    other.accept(other_keys[0], labeler="ana")
    before = _sha(project.path)

    with pytest.raises(RequestRefused, match="is not a split of rt.tether"):
        preview(project.path, [other.path])
    with pytest.raises(RequestRefused, match="is the project itself"):
        preview(project.path, [project.path])
    with pytest.raises(RequestRefused, match="at least one"):
        preview(project.path, [])
    project.acquire_lock()
    try:
        with pytest.raises(RequestRefused, match="is not a split"):
            merge_held(project, [other.path])
    finally:
        project.release_lock()
    assert _sha(project.path) == before


def test_a_merge_needs_the_session_lock(tmp_path) -> None:
    from tether.services.merge_curation import merge_held

    project, keys = _store(tmp_path)
    split = _copy(project.path, "rt.ana.tether")
    split.accept(keys[0], labeler="ana")
    with pytest.raises(CommandFailed, match="cannot merge into rt.tether"):
        merge_held(project, [split.path])
    assert _labels(project.path).shape[0] == 0


def test_the_disagreements_stay_listed_until_the_owner_decides_again(tmp_path) -> None:
    from tether.services.merge_curation import curators_disagree, merge_held

    project, keys = _store(tmp_path)
    ana = _copy(project.path, "rt.ana.tether")
    ben = _copy(project.path, "rt.ben.tether")
    project.accept(keys[0], labeler="owner")
    project.reject(keys[1], labeler="owner")
    ana.reject(keys[0], labeler="ana")  # disagrees
    ana.reject(keys[1], labeler="ana")  # agrees
    ana.accept(keys[2], labeler="ana")  # adopted ...
    ben.reject(keys[2], labeler="ben")  # ... and then disagreed with
    ben.reject(keys[3], labeler="ben")
    ben.unreject(keys[3], labeler="ben")  # withdrawn: not a disagreement
    assert curators_disagree(project.path) == frozenset()

    project.acquire_lock()
    try:
        outcome = merge_held(project, [ana.path, ben.path])
    finally:
        project.release_lock()
    assert set(outcome.conflict_keys) == {keys[0], keys[2]}
    assert curators_disagree(project.path) == {keys[0], keys[2]}

    project.accept(keys[0], labeler="owner")  # the owner keeps their decision
    project.reject(keys[2], labeler="owner")  # the owner takes ben's
    assert curators_disagree(project.path) == frozenset()


def test_an_agreement_from_another_file_never_hides_a_disagreement(tmp_path) -> None:
    """Only the owner resolves a disagreement, whatever the order of the merged files."""
    from tether.services.merge_curation import curators_disagree, merge_held

    for order in ("ana-first", "ben-first"):
        root = tmp_path / order
        root.mkdir()
        project, keys = _store(root)
        ana = _copy(project.path, "rt.ana.tether")
        ben = _copy(project.path, "rt.ben.tether")
        project.accept(keys[0], labeler="owner")
        ana.reject(keys[0], labeler="ana")  # disagrees with the owner
        ben.accept(keys[0], labeler="ben")  # agrees with the owner, and not with ana
        files = [ana.path, ben.path] if order == "ana-first" else [ben.path, ana.path]
        project.acquire_lock()
        try:
            merge_held(project, files)
        finally:
            project.release_lock()
        assert curators_disagree(project.path) == {keys[0]}, order
        project.accept(keys[0], labeler="owner")  # the owner decides again
        assert curators_disagree(project.path) == frozenset(), order


def test_a_file_that_changed_since_the_preview_is_not_merged(tmp_path) -> None:
    from tether.services.merge_curation import merge_held, preview

    project, keys = _store(tmp_path)
    split = _copy(project.path, "rt.ana.tether")
    split.accept(keys[0], labeler="ana")
    seen = preview(project.path, [split.path])
    split.reject(keys[1], labeler="ana")  # ana goes on curating after the preview
    before = _sha(project.path)
    project.acquire_lock()
    try:
        with pytest.raises(RequestRefused, match="rt.ana.tether changed since the preview"):
            merge_held(project, [split.path], expected=seen)
        assert _sha(project.path) == before
        outcome = merge_held(project, [split.path], expected=preview(project.path, [split.path]))
    finally:
        project.release_lock()
    assert outcome.appended == 2


def test_a_copy_holds_each_reviewed_carried_label_as_waiting_again(tmp_path) -> None:
    """A review names a row of the project's label log, which the copy does not take."""
    from tether.io import generations
    from tether.services.merge_curation import create_personal_copy

    project, keys = _store(tmp_path)
    project.accept(keys[0], labeler="owner")
    with h5py.File(project.path, "r+") as f:
        ids = [m.decode() for m in f["molecules/table"]["molecule_id"][:2]]
        generations.append_label_reviews(f, {ids[0]: 0, ids[1]: generations.PENDING_LABEL_REVIEW})
    copy = create_personal_copy(project.path, tmp_path / "rt.ana.tether")
    with h5py.File(copy.path, "r") as f:
        assert generations.label_reviews_in(f) == dict.fromkeys(
            ids, generations.PENDING_LABEL_REVIEW
        )
        assert "table" in f["generations"]  # the rest of the group is copied
    with h5py.File(project.path, "r") as f:
        assert generations.label_reviews_in(f)[ids[0]] == 0  # the project is only read


def test_a_copy_keeps_the_attributes_of_a_group_it_copies_by_member(tmp_path) -> None:
    from tether.services.merge_curation import create_personal_copy

    project, _ = _store(tmp_path)
    with h5py.File(project.path, "r+") as f:
        f["settings"].attrs["note"] = "kept"
    copy = create_personal_copy(project.path, tmp_path / "mine.tether")
    with h5py.File(copy.path, "r") as f:
        assert f["settings"].attrs["note"] == "kept"


@pytest.mark.parametrize(
    ("error", "refused", "message"),
    [
        (KeyError("molecules"), RequestRefused, "cannot copy rt.tether"),
        (FileExistsError("raced"), RequestRefused, "choose a new name"),
        (OSError("disk full"), CommandFailed, "cannot write mine.tether"),
    ],
)
def test_a_split_that_cannot_be_made_is_reported(tmp_path, monkeypatch, error, refused, message):
    from tether.project import lock
    from tether.services.merge_curation import create_personal_copy

    project, _ = _store(tmp_path)

    def broken(source, destination):
        raise error

    monkeypatch.setattr(lock, "create_split_curation", broken)
    with pytest.raises(refused, match=message):
        create_personal_copy(project.path, tmp_path / "mine.tether")


def test_a_file_that_is_no_project_is_refused(tmp_path) -> None:
    from tether.services.merge_curation import preview

    project, _ = _store(tmp_path)
    junk = tmp_path / "junk.tether"
    junk.write_bytes(b"not hdf5")
    with pytest.raises(RequestRefused, match="cannot read"):
        preview(project.path, [junk])
    empty = tmp_path / "empty.tether"
    with h5py.File(empty, "w"):
        pass
    with pytest.raises(RequestRefused, match="not a Tether project"):
        preview(project.path, [empty])


def test_a_merge_that_fails_is_reported_and_its_models_named(tmp_path, monkeypatch) -> None:
    from tether.project import merge, model_artifact
    from tether.services.merge_curation import merge_held

    project, keys = _store(tmp_path)
    split = _copy(project.path, "rt.ana.tether")
    split.accept(keys[0], labeler="ana")
    condition = _labels(split.path)[0]["condition_id"]
    condition = condition.decode() if isinstance(condition, bytes) else str(condition)
    project.acquire_lock()
    try:
        monkeypatch.setattr(
            model_artifact, "read_model_references", lambda path: {condition: object()}
        )
        assert merge_held(project, [split.path]).retrain_conditions == (condition,)

        def unreadable(path):
            raise OSError("gone")

        monkeypatch.setattr(model_artifact, "read_model_references", unreadable)
        split.accept(keys[1], labeler="ana")
        assert merge_held(project, [split.path]).retrain_conditions is None

        def broken(owner, source):
            raise RuntimeError("write failed")

        monkeypatch.setattr(merge, "merge_labels", broken)
        with pytest.raises(CommandFailed, match="merge of rt.ana.tether failed: write failed"):
            merge_held(project, [split.path])
    finally:
        project.release_lock()


def test_a_label_that_is_no_human_decision_never_disagrees(tmp_path) -> None:
    from tether.project.labels import LABEL_SOURCE_DEEPLASI, set_curation_label
    from tether.services.merge_curation import curators_disagree

    project, keys = _store(tmp_path)
    project.accept(keys[0], labeler="owner")
    set_curation_label(project.path, keys[0], -1, source=LABEL_SOURCE_DEEPLASI)
    assert curators_disagree(project.path) == frozenset()
