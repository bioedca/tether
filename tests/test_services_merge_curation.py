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
* a file that is not a split of the project is refused before anything is written;
* a merge writes the one read of each file that it previewed, under the writer lock, and a
  merge that stops part of the way says what it wrote (#1891);
* a personal copy comes from one read of the project and appears only when complete (#1891);
* a personal copy in another folder names the same movies and source files (#1883).

Needs h5py (base lock) for the ``.tether`` store.
"""

from __future__ import annotations

import hashlib
import os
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


def test_a_personal_copy_is_made_from_one_read_of_the_project(tmp_path, monkeypatch) -> None:
    """Two opens could give the rows of one extraction and the traces of the next (#1891)."""
    from tether.services.merge_curation import create_personal_copy

    project, _ = _store(tmp_path)
    opened = []

    class Recorded(h5py.File):
        def __init__(self, name, *args, **kwargs):
            opened.append(os.fspath(name))
            super().__init__(name, *args, **kwargs)

    monkeypatch.setattr(h5py, "File", Recorded)
    create_personal_copy(project.path, tmp_path / "mine.tether")
    assert opened.count(os.fspath(project.path)) == 1


def test_an_interrupted_copy_leaves_no_file_at_the_destination(tmp_path, monkeypatch) -> None:
    from tether.services import merge_curation

    project, _ = _store(tmp_path)
    before = sorted(p.name for p in tmp_path.iterdir())
    target = tmp_path / "mine.tether"
    seen = []

    def interrupted(source, destination):
        seen.append(target.exists())  # what a process killed here would leave
        raise KeyboardInterrupt

    monkeypatch.setattr(merge_curation, "_copy_records", interrupted)
    with pytest.raises(KeyboardInterrupt):
        merge_curation.create_personal_copy(project.path, target)
    assert seen == [False]
    assert sorted(p.name for p in tmp_path.iterdir()) == before


def test_a_file_made_during_the_copy_is_kept(tmp_path, monkeypatch) -> None:
    from tether.services import merge_curation

    project, _ = _store(tmp_path)
    target = tmp_path / "mine.tether"
    real = merge_curation._copy_records

    def raced(source, destination):
        target.write_bytes(b"keep")
        return real(source, destination)

    monkeypatch.setattr(merge_curation, "_copy_records", raced)
    with pytest.raises(RequestRefused, match="choose a new name"):
        merge_curation.create_personal_copy(project.path, target)
    assert target.read_bytes() == b"keep"


def _movie_file(path: Path, seed: int) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(np.random.default_rng(seed).bytes(64))
    return path


def _set_paths(path: Path, uris: list[str]) -> None:
    """Record ``uris`` in ``/movies``, one for each row."""
    with h5py.File(path, "r+") as f:
        table = f["movies"]["table"][:]
        for row, uri in enumerate(uris):
            table["uri"][row] = uri
        f["movies"]["table"][:] = table


def _stored(path: Path, group: str, field: str) -> list[str]:
    with h5py.File(path, "r") as f:
        return [_text(value) for value in f[group]["table"][field]]


def test_a_copy_in_another_folder_keeps_its_movies(tmp_path) -> None:
    """A relative path is read from the folder of the file that holds it (#1883)."""
    from _movie_locate_store import project_with_movies
    from tether.project.core import Project
    from tether.project.sources import read_sources, register_source, relink_source
    from tether.services.merge_curation import create_personal_copy
    from tether.services.movies import read_project_movies

    lab = tmp_path / "lab"
    beside = _movie_file(lab / "beside.tif", 1)
    outside = _movie_file(tmp_path / "raw" / "outside.tif", 2)
    absolute = _movie_file(tmp_path / "raw" / "absolute.tif", 3)
    moved = _movie_file(lab / "old" / "moved.tif", 4)
    path = project_with_movies(lab, [beside, outside, absolute, moved])
    _set_paths(path, ["beside.tif", "../raw/outside.tif", str(absolute), "old/moved.tif"])
    now = moved.rename(tmp_path / "raw" / "moved.tif")
    beads = _movie_file(lab / "beads" / "beads.tif", 5)
    project = Project.open(path)
    with project.write_lock():
        relink_source(project, "movie:mov-4", now)
        register_source(project, beads, role="bead_video")
    held = read_project_movies(path).movies
    assert [movie.available for movie in held] == [True] * 4
    before = _sha(path)

    mine = tmp_path / "home" / "ana"
    mine.mkdir(parents=True)
    copy = create_personal_copy(path, mine / "mine.tether").path

    movies = read_project_movies(copy).movies
    assert [movie.unavailable for movie in movies] == [None] * 4
    files = [beside, outside, absolute, now]
    assert [movie.path.resolve() for movie in movies] == [file.resolve() for file in files]
    assert _stored(copy, "movies", "uri") == [
        "../../lab/beside.tif",
        "../../raw/outside.tif",
        str(absolute),  # an absolute path stays as it is
        "../../lab/old/moved.tif",  # also where no file is now: /movies names the same place
    ]
    named = {r.original_name: r.resolve(copy).resolve() for r in read_sources(copy) if r.stored}
    assert named == {"moved.tif": now.resolve(), "beads.tif": beads.resolve()}
    assert _sha(path) == before


def test_a_copy_beside_the_project_keeps_each_path_as_stored(tmp_path) -> None:
    from _movie_locate_store import project_with_movies
    from tether.services.merge_curation import create_personal_copy

    files = [_movie_file(tmp_path / "raw" / f"m{i}.tif", i) for i in range(3)]
    path = project_with_movies(tmp_path, files)
    uris = ["./raw/m0.tif", "", "C:\\data\\m.tif"]
    _set_paths(path, uris)
    copy = create_personal_copy(path, tmp_path / "mine.tether").path
    assert _stored(copy, "movies", "uri") == uris


def test_a_copy_elsewhere_leaves_a_path_that_names_no_place_in_the_project(tmp_path) -> None:
    """No path recorded, and an absolute path of another system, are not relative paths."""
    from _movie_locate_store import project_with_movies
    from tether.services.merge_curation import create_personal_copy

    files = [_movie_file(tmp_path / "raw" / f"m{i}.tif", i) for i in range(3)]
    path = project_with_movies(tmp_path, files)
    uris = ["", "C:\\data\\m.tif", "/data/m.tif"]
    _set_paths(path, uris)
    (tmp_path / "ana").mkdir()
    copy = create_personal_copy(path, tmp_path / "ana" / "mine.tether").path
    assert _stored(copy, "movies", "uri") == uris


def test_a_copy_elsewhere_names_a_movie_found_from_the_current_folder(
    tmp_path, monkeypatch
) -> None:
    """A project from before #1282 can hold a path from the folder its extraction ran in."""
    from _movie_locate_store import project_with_movies
    from tether.services.merge_curation import create_personal_copy
    from tether.services.movies import read_project_movies

    movie = _movie_file(tmp_path / "work" / "raw" / "m.tif", 1)
    path = project_with_movies(tmp_path, [movie])
    _set_paths(path, ["raw/m.tif"])
    (tmp_path / "ana").mkdir()
    monkeypatch.chdir(tmp_path / "work")
    copy = create_personal_copy(path, tmp_path / "ana" / "mine.tether").path
    monkeypatch.chdir(tmp_path)
    assert _stored(copy, "movies", "uri") == ["../work/raw/m.tif"]
    (found,) = read_project_movies(copy).movies
    assert found.available


def test_a_personal_copy_has_the_permissions_of_a_new_file(tmp_path) -> None:
    """The project's owner must be able to read the copy to merge it."""
    from tether.services.merge_curation import create_personal_copy

    project, _ = _store(tmp_path)
    plain = tmp_path / "plain"
    plain.touch()
    copy = create_personal_copy(project.path, tmp_path / "mine.tether")
    assert copy.path.stat().st_mode == plain.stat().st_mode


def test_a_copy_cannot_take_the_file_name_of_the_project(tmp_path) -> None:
    """Its labels would name the project's own file, so the owner could not merge them."""
    from tether.services.merge_curation import create_personal_copy

    project, _ = _store(tmp_path)
    folder = tmp_path / "ana"
    folder.mkdir()
    with pytest.raises(RequestRefused, match="choose another name"):
        create_personal_copy(project.path, folder / project.path.name)
    assert list(folder.iterdir()) == []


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


def test_a_project_that_cannot_be_copied_is_refused(tmp_path) -> None:
    from tether.services.merge_curation import create_personal_copy

    target = tmp_path / "mine.tether"
    junk = tmp_path / "junk.tether"
    junk.write_bytes(b"not hdf5")
    with pytest.raises(RequestRefused, match="cannot copy junk.tether"):
        create_personal_copy(junk, target)
    empty = tmp_path / "empty.tether"
    with h5py.File(empty, "w"):
        pass
    with pytest.raises(RequestRefused, match="cannot copy empty.tether"):
        create_personal_copy(empty, target)
    assert sorted(p.name for p in tmp_path.iterdir()) == ["empty.tether", "junk.tether"]


def test_a_copy_that_cannot_be_put_in_place_is_reported(tmp_path, monkeypatch) -> None:
    from tether.project import _guarded_publish
    from tether.project.lock import LockedError
    from tether.services.merge_curation import create_personal_copy

    project, _ = _store(tmp_path)
    before = sorted(p.name for p in tmp_path.iterdir())
    for error, raised in (
        (OSError("disk full"), CommandFailed),
        (LockedError(None, path=tmp_path / "mine.tether.lock"), CommandFailed),
        (FileExistsError("raced"), RequestRefused),
    ):

        def broken(stage, destination, *, publish_guard, error=error):
            raise error

        monkeypatch.setattr(_guarded_publish, "publish_staged_project", broken)
        with pytest.raises(raised, match="mine.tether"):
            create_personal_copy(project.path, tmp_path / "mine.tether")
        assert sorted(p.name for p in tmp_path.iterdir()) == before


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

        def broken(owner, source, **kwargs):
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


def _foreign():
    from tether.project import lock

    return lock.LockIdentity(host="HOST-B", user="bob", pid=2222)


def _merged(project, sources, **kwargs):
    from tether.services.merge_curation import merge_held

    project.acquire_lock()
    try:
        return merge_held(project, sources, **kwargs)
    finally:
        project.release_lock()


def test_a_row_written_after_the_check_of_the_preview_is_not_merged(tmp_path, monkeypatch) -> None:
    """The merge writes the read that it previewed, not a second read of the file (#1891)."""
    from tether.project import merge
    from tether.services.merge_curation import preview

    project, keys = _store(tmp_path)
    split = _copy(project.path, "rt.ana.tether")
    split.accept(keys[0], labeler="ana")
    seen = preview(project.path, [split.path])
    real = merge.merge_labels

    def late(*args, **kwargs):
        split.reject(keys[1], labeler="ana")  # after the check, before the write
        return real(*args, **kwargs)

    monkeypatch.setattr(merge, "merge_labels", late)
    outcome = _merged(project, [split.path], expected=seen)
    assert outcome.appended == 1
    assert [_text(r["molecule_key"]) for r in _labels(project.path)] == [keys[0]]


def test_a_file_replaced_since_the_preview_is_not_merged(tmp_path) -> None:
    """Equal counts and molecules are not enough: the rows must be the previewed ones."""
    from tether.services.merge_curation import preview

    project, keys = _store(tmp_path)
    split = _copy(project.path, "rt.ana.tether")
    pristine = split.path.read_bytes()
    split.accept(keys[0], labeler="ana", timestamp="2026-01-01T00:00:00+00:00")
    seen = preview(project.path, [split.path])
    split.path.write_bytes(pristine)
    split.accept(keys[0], labeler="ana", timestamp="2026-01-02T00:00:00+00:00")
    with pytest.raises(RequestRefused, match="rt.ana.tether changed since the preview"):
        _merged(project, [split.path], expected=seen)
    assert _labels(project.path).shape[0] == 0


def test_a_takeover_after_the_check_stops_the_merge_before_its_write(tmp_path, monkeypatch) -> None:
    from tether.project import correction_states, lock

    project, keys = _store(tmp_path)
    split = _copy(project.path, "rt.ana.tether")
    split.accept(keys[0], labeler="ana")
    before = _sha(project.path)
    real = correction_states._transition_lock
    stolen = []

    def taken(path):
        if not stolen:  # merge_labels asks for this right before it opens the project
            stolen.append(lock.steal_lock(project.path, identity=_foreign())[0])
        return real(path)

    monkeypatch.setattr(correction_states, "_transition_lock", taken)
    with pytest.raises(CommandFailed, match="merge of rt.ana.tether failed"):
        _merged(project, [split.path])
    assert stolen
    assert _sha(project.path) == before


def test_a_takeover_waits_for_the_write_of_a_file_and_stops_the_next(tmp_path, monkeypatch) -> None:
    from tether.project import lock, merge, weighting
    from tether.services.merge_curation import MergeStopped

    project, keys = _store(tmp_path)
    ana, ben = _copy(project.path, "rt.ana.tether"), _copy(project.path, "rt.ben.tether")
    ana.accept(keys[0], labeler="ana")
    ben.accept(keys[1], labeler="ben")
    recompute, merge_one = weighting.recompute_label_weights, merge.merge_labels

    def during(path, **kwargs):
        with monkeypatch.context() as patch:
            patch.setattr(lock, "_GUARD_ACQUIRE_TIMEOUT_S", 0.05)
            with pytest.raises(TimeoutError):  # the last write of the file is under the lock
                lock.steal_lock(project.path, identity=_foreign())
        return recompute(path, **kwargs)

    def then_taken(*args, **kwargs):
        report = merge_one(*args, **kwargs)
        lock.steal_lock(project.path, identity=_foreign())  # between two files
        return report

    monkeypatch.setattr(weighting, "recompute_label_weights", during)
    monkeypatch.setattr(merge, "merge_labels", then_taken)
    with pytest.raises(MergeStopped, match="merge of rt.ben.tether failed") as stopped:
        _merged(project, [ana.path, ben.path])
    assert [r.adopted for r in stopped.value.outcome.reports] == [(keys[0],)]
    assert [_text(r["molecule_key"]) for r in _labels(project.path)] == [keys[0]]


def test_a_partial_failure_names_what_merged_and_what_needs_a_retrain(
    tmp_path, monkeypatch
) -> None:
    from tether.project import merge, model_artifact, weighting
    from tether.services.merge_curation import MergeStopped

    project, keys = _store(tmp_path)
    ana, ben = _copy(project.path, "rt.ana.tether"), _copy(project.path, "rt.ben.tether")
    ana.accept(keys[0], labeler="ana")
    ana.accept(keys[1], labeler="ana")
    ben.accept(keys[2], labeler="ben")
    condition = _text(_labels(ana.path)[0]["condition_id"])
    monkeypatch.setattr(model_artifact, "read_model_references", lambda path: {condition: None})
    real = merge.merge_labels

    def second_fails(owner, source, **kwargs):
        if source.path == ben.path:
            raise OSError("disk full")
        return real(owner, source, **kwargs)

    monkeypatch.setattr(merge, "merge_labels", second_fails)
    with pytest.raises(MergeStopped) as stopped:
        _merged(project, [ana.path, ben.path])
    text = str(stopped.value)
    assert text.startswith("merge of rt.ben.tether failed: disk full")
    assert "rt.ana.tether merged before it (2 label(s) added)" in text
    assert f"the ranker model of {condition} needs a retrain" in text
    assert "rt.ben.tether were added" not in text
    outcome = stopped.value.outcome
    assert [r.appended for r in outcome.reports] == [2]
    assert outcome.retrain_conditions == (condition,)
    monkeypatch.setattr(merge, "merge_labels", real)

    # A file that fails after its rows were written says so: a retry would find nothing new.
    def no_weights(path, **kwargs):
        raise OSError("disk full")

    monkeypatch.setattr(weighting, "recompute_label_weights", no_weights)
    with pytest.raises(MergeStopped) as stopped:
        _merged(project, [ben.path])
    text = str(stopped.value)
    assert "1 label(s) of rt.ben.tether were added before the failure" in text
    assert f"the ranker model of {condition} needs a retrain" in text
    assert stopped.value.outcome.reports == ()

    def unreadable(path):
        raise OSError("gone")

    monkeypatch.setattr(model_artifact, "read_model_references", unreadable)
    with pytest.raises(MergeStopped) as stopped:  # nothing new was written: no notice
        _merged(project, [ben.path])
    assert str(stopped.value) == "merge of rt.ben.tether failed: disk full"
    ben.accept(keys[3], labeler="ben")
    with pytest.raises(MergeStopped, match="the ranker models could not be read") as stopped:
        _merged(project, [ben.path])
    assert stopped.value.outcome.retrain_conditions is None


def test_a_split_with_the_projects_file_name_cannot_hide_a_disagreement(tmp_path) -> None:
    from tether.services.merge_curation import curators_disagree, preview

    project, keys = _store(tmp_path)
    project.accept(keys[0], labeler="owner")
    ana = _copy(project.path, "rt.ana.tether")
    ana.reject(keys[0], labeler="ana")  # disagrees with the owner
    ben = _copy(project.path, "rt.ben.tether")
    folder = tmp_path / "ben"
    folder.mkdir()
    named = folder / project.path.name
    shutil.move(ben.path, named)
    type(ben).open(named).accept(keys[0], labeler="ben")  # agrees, and names rt.tether

    _merged(project, [ana.path])
    assert curators_disagree(project.path) == {keys[0]}
    with pytest.raises(RequestRefused, match="own file name"):
        preview(project.path, [named])
    with pytest.raises(RequestRefused, match="own file name"):
        _merged(project, [named])
    assert curators_disagree(project.path) == {keys[0]}


def _text(value: object) -> str:
    return value.decode() if isinstance(value, bytes) else str(value)
