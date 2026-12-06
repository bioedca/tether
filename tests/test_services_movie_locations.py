# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""Finding a project's movie again without changing the project (#638, PRD §5.4).

The rules of ``tether.services.movie_locations``: a file is the project's movie only by its
checksum, a cloud placeholder is never read unless asked, and nothing writes the project.
"""

from __future__ import annotations

import hashlib
import shutil
from pathlib import Path

import numpy as np
import pytest

h5py = pytest.importorskip("h5py")
tifffile = pytest.importorskip("tifffile")


def _tiff(path: Path, seed: int) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    data = np.random.default_rng(seed).integers(0, 4000, size=(4, 16, 16), dtype=np.uint16)
    tifffile.imwrite(path, data, photometric="minisblack")
    return path


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _project(tmp_path: Path, movies: list[Path]) -> Path:
    """A ``.tether`` whose ``/movies`` rows record ``movies`` with their real signatures."""
    from _movie_locate_store import project_with_movies

    return project_with_movies(tmp_path, movies)


def test_the_expected_checksum_is_the_one_movies_recorded(tmp_path) -> None:
    from tether.services.movie_locations import expected_movie_sha256

    movie = _tiff(tmp_path / "raw" / "a.tif", 1)
    path = _project(tmp_path, [movie])

    assert expected_movie_sha256(path, "mov-1") == _sha256(movie)
    assert expected_movie_sha256(path, "no-such-movie") == ""


def test_a_moved_file_with_the_same_checksum_is_accepted(tmp_path) -> None:
    from tether.services.movie_locations import check_relocated

    movie = _tiff(tmp_path / "a.tif", 1)
    moved = tmp_path / "elsewhere" / "renamed.tif"
    moved.parent.mkdir()
    shutil.copy(movie, moved)

    where = check_relocated(moved, _sha256(movie).upper())

    assert where.path == moved.absolute()
    assert where.file_size == moved.stat().st_size
    assert where.mtime == moved.stat().st_mtime


def test_a_wrong_file_or_no_recorded_checksum_is_refused(tmp_path) -> None:
    from tether.project.sources import RelinkRefused
    from tether.services.movie_locations import check_relocated

    movie = _tiff(tmp_path / "a.tif", 1)
    other = _tiff(tmp_path / "b.tif", 2)

    with pytest.raises(RelinkRefused, match="checksum is different"):
        check_relocated(other, _sha256(movie))
    with pytest.raises(RelinkRefused, match="no checksum"):
        check_relocated(movie, "")


def test_the_checksum_rule_is_the_callers(tmp_path) -> None:
    # The deposit package check and the registry call the same step with their own rule.
    from tether.services.movie_locations import check_relocated

    movie = _tiff(tmp_path / "a.tif", 1)
    seen: list[tuple[str, str]] = []

    def rule(expected: str, actual: str) -> bool:
        seen.append((expected, actual))
        return True

    check_relocated(movie, "f" * 64, rule=rule)

    assert seen == [("f" * 64, _sha256(movie))]


def test_a_folder_search_finds_several_movies_and_refuses_a_namesake(tmp_path) -> None:
    from tether.services.movie_locations import locate_in_folder
    from tether.services.movies import read_project_movies

    first = _tiff(tmp_path / "raw" / "first.tif", 1)
    second = _tiff(tmp_path / "raw" / "second.tif", 2)
    third = _tiff(tmp_path / "raw" / "third.tif", 3)
    path = _project(tmp_path, [first, second, third])
    folder = tmp_path / "copy"
    (folder / "day1").mkdir(parents=True)
    shutil.move(first, folder / "day1" / "FIRST.TIF")
    shutil.move(second, folder / "second.tif")
    _tiff(folder / "third.tif", 99)  # the right name, another file
    third.unlink()
    movies = read_project_movies(path).movies
    progress: list[tuple[int, int]] = []

    search = locate_in_folder(path, movies, folder, progress=lambda d, t: progress.append((d, t)))

    assert set(search.found) == {"mov-1", "mov-2"}
    assert search.found["mov-1"].path == (folder / "day1" / "FIRST.TIF").absolute()
    assert "checksum is different" in search.refused["mov-3"]
    assert search.not_found == ()
    assert progress[-1][0] == progress[-1][1]  # every byte read is counted


def test_a_folder_search_never_reads_a_placeholder(tmp_path, monkeypatch) -> None:
    from tether.services import movie_locations
    from tether.services.movies import read_project_movies

    movie = _tiff(tmp_path / "raw" / "a.tif", 1)
    path = _project(tmp_path, [movie])
    folder = tmp_path / "cloud"
    folder.mkdir()
    shutil.move(movie, folder / "a.tif")
    monkeypatch.setattr(movie_locations, "is_placeholder", lambda p: Path(p).parent == folder)

    def _no_read(*_args, **_kwargs):
        raise AssertionError("a placeholder was read")

    monkeypatch.setattr(movie_locations, "check_relocated", _no_read)

    search = movie_locations.locate_in_folder(path, read_project_movies(path).movies, folder)

    assert search.found == {}
    assert search.placeholders == {"mov-1": folder / "a.tif"}


def test_a_remembered_location_replaces_only_a_movie_that_cannot_be_shown(tmp_path) -> None:
    from tether.services.movie_locations import apply_locations, check_relocated
    from tether.services.movies import read_project_movies

    shown = _tiff(tmp_path / "raw" / "shown.tif", 1)
    gone = _tiff(tmp_path / "raw" / "gone.tif", 2)
    path = _project(tmp_path, [shown, gone])
    moved = tmp_path / "moved" / "gone.tif"
    moved.parent.mkdir()
    shutil.move(gone, moved)
    movies = read_project_movies(path)
    assert [m.unavailable for m in movies.movies] == [None, "file missing"]
    where = check_relocated(moved, _sha256(moved))
    elsewhere = check_relocated(shown, _sha256(shown))

    moved_movies = apply_locations(movies, {"mov-2": where, "mov-1": elsewhere})

    first, second = moved_movies.movies
    assert first == movies.movies[0]
    assert second.path == moved.absolute()
    assert second.available


def test_a_remembered_location_that_changed_since_is_flagged(tmp_path) -> None:
    from tether.services.movie_locations import MovieLocation, apply_locations
    from tether.services.movies import read_project_movies

    gone = _tiff(tmp_path / "raw" / "gone.tif", 2)
    path = _project(tmp_path, [gone])
    moved = _tiff(tmp_path / "moved" / "gone.tif", 5)
    gone.unlink()
    stale = MovieLocation(moved.absolute(), moved.stat().st_size + 1, moved.stat().st_mtime)

    (movie,) = apply_locations(read_project_movies(path), {"mov-1": stale}).movies

    assert movie.unavailable == "file changed since extraction"


def test_download_reads_every_byte(tmp_path) -> None:
    from tether.services.movie_locations import download_movie

    movie = _tiff(tmp_path / "a.tif", 1)

    assert download_movie(movie) == movie.stat().st_size


def test_the_registry_checksum_wins_over_the_movies_row(tmp_path, monkeypatch) -> None:
    import dataclasses

    from tether.project import sources
    from tether.services.movie_locations import expected_movie_sha256

    movie = _tiff(tmp_path / "raw" / "a.tif", 1)
    path = _project(tmp_path, [movie])
    (record,) = sources.read_sources(path)
    registered = dataclasses.replace(record, sha256="C" * 64, stored=True)
    monkeypatch.setattr(sources, "read_sources", lambda _p: [registered])

    assert expected_movie_sha256(path, "mov-1") == "c" * 64


def test_a_project_with_no_movies_table_has_no_expected_checksum(tmp_path) -> None:
    from tether.io.schema import create_project
    from tether.services.movie_locations import expected_movie_sha256

    path = tmp_path / "empty.tether"
    create_project(path)

    assert expected_movie_sha256(path, "mov-1") == ""


def test_a_placeholder_is_told_by_its_attributes_only(tmp_path, monkeypatch) -> None:
    from tether.project import condition_model
    from tether.services.movie_locations import is_placeholder

    movie = _tiff(tmp_path / "a.tif", 1)
    assert not is_placeholder(movie)
    assert not is_placeholder(tmp_path / "missing.tif")
    monkeypatch.setattr(
        condition_model,
        "_file_attributes",
        lambda _p: condition_model._FILE_ATTRIBUTE_RECALL_ON_DATA_ACCESS,
    )
    assert is_placeholder(movie)


def test_the_folder_walk_stops_at_its_limit(tmp_path, monkeypatch) -> None:
    from tether.services import movie_locations
    from tether.services.movies import read_project_movies

    movie = _tiff(tmp_path / "raw" / "a.tif", 1)
    path = _project(tmp_path, [movie])
    folder = tmp_path / "big"
    for i in range(3):
        _tiff(folder / f"other_{i}.tif", 10 + i)
    (folder / "zz").mkdir()
    shutil.move(movie, folder / "zz" / "a.tif")  # walked after the limit is reached
    monkeypatch.setattr(movie_locations, "MAX_FILES_WALKED", 1)

    search = movie_locations.locate_in_folder(path, read_project_movies(path).movies, folder)

    assert search.not_found == ("mov-1",)


def test_a_cancelled_folder_search_stops_within_one_directory_entry(tmp_path, monkeypatch) -> None:
    # #1463: the walk asks its token between entries, also inside one folder of many files
    # where no file has a wanted name, so a cancel never waits for the walk to end.
    import os

    from tether.project.jobs import CancelToken, JobCancelled
    from tether.services import movie_locations
    from tether.services.movies import read_project_movies

    movie = _tiff(tmp_path / "raw" / "a.tif", 1)
    path = _project(tmp_path, [movie])
    movies = read_project_movies(path).movies
    folder = tmp_path / "many"
    for sub in ("one", "two"):
        (folder / sub).mkdir(parents=True)
        for i in range(20):
            (folder / sub / f"other_{i}.dat").write_bytes(b"x")
    token = CancelToken()
    handed: list[str] = []
    real = os.scandir

    class _Entries:
        """``os.scandir``, which asks for the cancel as it hands out the fifth entry."""

        def __init__(self, directory) -> None:
            self._entries = real(directory)

        def __enter__(self):
            return self

        def __exit__(self, *_exc) -> None:
            self._entries.close()

        def close(self) -> None:
            self._entries.close()

        def __iter__(self):
            return self

        def __next__(self):
            entry = next(self._entries)
            handed.append(entry.name)
            if len(handed) == 5:
                token.cancel()
            return entry

    monkeypatch.setattr(os, "scandir", _Entries)

    with pytest.raises(JobCancelled):
        movie_locations.locate_in_folder(path, movies, folder, cancel=token)
    assert len(handed) == 5  # no directory entry is read after the cancel


def test_a_cancel_is_asked_before_each_candidate_is_examined(tmp_path, monkeypatch) -> None:
    # #1463: the attributes and the size of each file of a wanted name are read only while
    # the search is wanted, and a cancelled search finds nothing.
    from tether.project.jobs import CancelToken, JobCancelled
    from tether.services import movie_locations
    from tether.services.movies import read_project_movies

    movie = _tiff(tmp_path / "raw" / "a.tif", 1)
    path = _project(tmp_path, [movie])
    folder = tmp_path / "copies"
    for sub in ("x", "y", "z"):
        _tiff(folder / sub / "a.tif", 1)
    token = CancelToken()
    examined: list[Path] = []

    def _placeholder(candidate) -> bool:
        examined.append(Path(candidate))
        token.cancel()
        return False

    def _no_read(*_args, **_kwargs):
        raise AssertionError("a file was read after the cancel")

    monkeypatch.setattr(movie_locations, "is_placeholder", _placeholder)
    monkeypatch.setattr(movie_locations, "check_relocated", _no_read)

    with pytest.raises(JobCancelled):
        movie_locations.locate_in_folder(
            path, read_project_movies(path).movies, folder, cancel=token
        )
    assert len(examined) == 1


def test_the_walk_skips_what_it_cannot_list_as_os_walk_does(tmp_path, monkeypatch) -> None:
    # #1463: the scandir walk keeps os.walk's rules. A folder that cannot be listed is
    # skipped, and an entry whose type cannot be read counts as a file, so it is not entered.
    import os

    from tether.services import movie_locations
    from tether.services.movies import read_project_movies

    movie = _tiff(tmp_path / "raw" / "a.tif", 1)
    path = _project(tmp_path, [movie])
    movies = read_project_movies(path).movies
    folder = tmp_path / "search"
    for sub in ("1", "2", "3"):
        (folder / sub).mkdir(parents=True)
        shutil.copy(movie, folder / sub / "a.tif")
    real = os.scandir

    class _Untyped:
        def __init__(self, entry) -> None:
            self.name, self.path = entry.name, entry.path

        def is_dir(self) -> bool:
            raise PermissionError(self.path)

    class _Listing:
        def __init__(self, directory) -> None:
            if Path(directory).name == "1":
                raise PermissionError(directory)
            self._entries = real(directory)

        def __enter__(self):
            return self

        def __exit__(self, *_exc) -> None:
            self._entries.close()

        def __iter__(self):
            for entry in self._entries:
                yield _Untyped(entry) if entry.name == "2" else entry

    monkeypatch.setattr(os, "scandir", _Listing)

    search = movie_locations.locate_in_folder(path, movies, folder)

    assert search.found["mov-1"].path == (folder / "3" / "a.tif").absolute()


def test_a_folder_search_does_not_follow_a_link_to_a_folder(tmp_path) -> None:
    from tether.services.movie_locations import locate_in_folder
    from tether.services.movies import read_project_movies

    movie = _tiff(tmp_path / "raw" / "a.tif", 1)
    path = _project(tmp_path, [movie])
    folder = tmp_path / "links"
    folder.mkdir()
    try:
        (folder / "raw").symlink_to(tmp_path / "raw", target_is_directory=True)
    except OSError:
        pytest.skip("this account cannot make symbolic links")

    search = locate_in_folder(path, read_project_movies(path).movies, folder)

    assert search.not_found == ("mov-1",)


@pytest.mark.skipif(not hasattr(Path, "symlink_to"), reason="no symbolic links")
def test_a_namesake_that_cannot_be_read_is_refused_not_raised(tmp_path) -> None:
    from tether.services.movie_locations import locate_in_folder
    from tether.services.movies import read_project_movies

    movie = _tiff(tmp_path / "raw" / "a.tif", 1)
    path = _project(tmp_path, [movie])
    movie.unlink()
    folder = tmp_path / "links"
    folder.mkdir()
    try:
        (folder / "a.tif").symlink_to(tmp_path / "nowhere.tif")
    except OSError:
        pytest.skip("this account cannot make symbolic links")

    search = locate_in_folder(path, read_project_movies(path).movies, folder)

    assert set(search.refused) == {"mov-1"}


def test_a_download_reports_progress_and_stops_on_cancel(tmp_path) -> None:
    from tether.project.jobs import CancelToken, JobCancelled
    from tether.services.movie_locations import download_movie

    movie = _tiff(tmp_path / "a.tif", 1)
    seen: list[tuple[int, int]] = []
    download_movie(movie, progress=lambda done, total: seen.append((done, total)))
    assert seen[-1] == (movie.stat().st_size, movie.stat().st_size)

    token = CancelToken()
    token.cancel()
    with pytest.raises(JobCancelled):
        download_movie(movie, cancel=token)


@pytest.mark.parametrize(
    ("n_bytes", "text"),
    [
        (512, "512 bytes"),
        (3_200_000, "3.2 MB"),
        (2_500_000_000, "2.5 GB"),
        (7 * 10**15, "7000.0 TB"),
    ],
)
def test_a_size_is_written_for_a_person(n_bytes, text) -> None:
    from tether.gui.movie_locate import format_size

    assert format_size(n_bytes) == text


def test_a_file_with_no_movies_group_has_no_expected_checksum(tmp_path, monkeypatch) -> None:
    from tether.project import sources
    from tether.services.movie_locations import expected_movie_sha256

    path = tmp_path / "bare.h5"
    with h5py.File(path, "w"):
        pass
    monkeypatch.setattr(sources, "read_sources", lambda _p: [])

    assert expected_movie_sha256(path, "mov-1") == ""


def test_a_folder_search_needs_no_progress_callback(tmp_path) -> None:
    from tether.services.movie_locations import locate_in_folder
    from tether.services.movies import read_project_movies

    movie = _tiff(tmp_path / "raw" / "a.tif", 1)
    path = _project(tmp_path, [movie])
    folder = tmp_path / "copy"
    folder.mkdir()
    shutil.move(movie, folder / "a.tif")

    search = locate_in_folder(path, read_project_movies(path).movies, folder)

    assert set(search.found) == {"mov-1"}


def test_two_movies_with_one_file_name_are_both_found(tmp_path) -> None:
    # Codex review of #1459: a dict keyed by file name kept only the last movie of a name.
    from tether.services.movie_locations import locate_in_folder
    from tether.services.movies import read_project_movies

    first = _tiff(tmp_path / "raw" / "day1" / "m.tif", 1)
    second = _tiff(tmp_path / "raw" / "day2" / "m.tif", 2)
    path = _project(tmp_path, [first, second])
    folder = tmp_path / "copy"
    (folder / "x").mkdir(parents=True)
    (folder / "y").mkdir()
    shutil.move(second, folder / "x" / "m.tif")
    shutil.move(first, folder / "y" / "m.tif")

    search = locate_in_folder(path, read_project_movies(path).movies, folder)

    assert search.found["mov-1"].path == (folder / "y" / "m.tif").absolute()
    assert search.found["mov-2"].path == (folder / "x" / "m.tif").absolute()


def test_a_vsi_whose_frame_files_are_not_on_this_disk_is_not_read(tmp_path, monkeypatch) -> None:
    # Codex review of #1459: a local .vsi header with cloud-only .ets frames must count as a
    # placeholder, since its checksum reads the frames too.
    from tether.project import condition_model
    from tether.services import movie_locations
    from tether.services.movies import read_project_movies

    movie = tmp_path / "raw" / "scan.vsi"
    movie.parent.mkdir()
    movie.write_bytes(b"vsi header")
    path = _project(tmp_path, [movie])
    folder = tmp_path / "cloud"
    (folder / "_scan_" / "stack1").mkdir(parents=True)
    shutil.move(movie, folder / "scan.vsi")
    frames = folder / "_scan_" / "stack1" / "frame_t.ets"
    frames.write_bytes(b"frames")
    real = condition_model._file_attributes

    def attributes(p: Path) -> int:
        offline = condition_model._FILE_ATTRIBUTE_RECALL_ON_DATA_ACCESS
        return offline if Path(p) == frames else real(p)

    monkeypatch.setattr(condition_model, "_file_attributes", attributes)
    assert movie_locations.is_placeholder(folder / "scan.vsi")

    def _no_read(*_args, **_kwargs):
        raise AssertionError("a frame file that is not on this disk was read")

    monkeypatch.setattr(movie_locations, "check_relocated", _no_read)

    search = movie_locations.locate_in_folder(path, read_project_movies(path).movies, folder)

    assert search.placeholders == {"mov-1": folder / "scan.vsi"}


def test_frame_files_that_cannot_be_listed_leave_the_header_to_decide(
    tmp_path, monkeypatch
) -> None:
    from tether.io import movie_identity
    from tether.services.movie_locations import is_placeholder

    movie = _tiff(tmp_path / "a.tif", 1)

    def _unlistable(_path):
        raise PermissionError("the frame folder cannot be read")

    monkeypatch.setattr(movie_identity, "frame_files", _unlistable)

    assert not is_placeholder(movie)


def test_a_vsi_download_counts_and_reads_its_frame_files(tmp_path) -> None:
    # Codex review of #1459: the size asked about must be what the download reads.
    from tether.services.movie_locations import download_movie, download_size, movie_files

    movie = tmp_path / "scan.vsi"
    movie.write_bytes(b"h" * 10)
    frames = tmp_path / "_scan_" / "stack1" / "frame_t.ets"
    frames.parent.mkdir(parents=True)
    frames.write_bytes(b"f" * 1000)

    assert movie_files(movie) == (movie, frames)
    assert download_size(movie) == 1010
    assert download_movie(movie) == 1010


def test_the_download_size_skips_a_file_that_cannot_be_examined(tmp_path) -> None:
    from tether.services.movie_locations import download_size

    assert download_size(tmp_path / "gone.tif") == 0


def test_a_file_replaced_after_its_read_is_not_remembered(tmp_path, monkeypatch) -> None:
    # CodeRabbit review of #1459: the signature remembered must be the one of the file read.
    import dataclasses

    from tether.project import sources
    from tether.project.sources import SourceReplaced
    from tether.services.movie_locations import check_relocated

    movie = _tiff(tmp_path / "a.tif", 1)
    real = sources.file_sha256

    def read_then_replaced(path, **kwargs):
        digest = real(path, **kwargs)
        return dataclasses.replace(digest, mtime_ns=digest.mtime_ns - 1)

    monkeypatch.setattr(sources, "file_sha256", read_then_replaced)

    with pytest.raises(SourceReplaced):
        check_relocated(movie, _sha256(movie))


def test_a_vsi_movie_with_frames_not_on_this_disk_is_marked(tmp_path, monkeypatch) -> None:
    # CodeRabbit review of #1459: a local .vsi header with cloud-only frames is not available.
    from tether.project import condition_model
    from tether.services.movie_locations import guard_placeholders
    from tether.services.movies import read_project_movies

    movie = tmp_path / "raw" / "scan.vsi"
    movie.parent.mkdir()
    movie.write_bytes(b"vsi header")
    frames = tmp_path / "raw" / "_scan_" / "stack1" / "frame_t.ets"
    frames.parent.mkdir(parents=True)
    frames.write_bytes(b"frames")
    path = _project(tmp_path, [movie])
    movies = read_project_movies(path)
    assert movies.movies[0].available
    real = condition_model._file_attributes
    offline = condition_model._FILE_ATTRIBUTE_RECALL_ON_DATA_ACCESS
    monkeypatch.setattr(
        condition_model,
        "_file_attributes",
        lambda p: offline if Path(p) == frames else real(p),
    )

    (guarded,) = guard_placeholders(movies).movies

    assert guarded.unavailable == "file not on this disk"


def test_a_movie_pair_is_never_located_again(tmp_path) -> None:
    # A movie pair is held back because its view is not available yet (#1405), not because
    # of where its file is: a remembered location must not make it showable.
    import dataclasses

    from tether.services.movie_locations import apply_locations, check_relocated, locatable
    from tether.services.movies import read_project_movies

    movie = _tiff(tmp_path / "raw" / "donor.tif", 1)
    path = _project(tmp_path, [movie])
    movies = read_project_movies(path)
    pair = dataclasses.replace(
        movies.movies[0],
        unavailable="movie pair with acceptor.tif: the view of a pair is not available yet",
    )
    movies = dataclasses.replace(movies, movies=(pair,))
    where = check_relocated(movie, _sha256(movie))

    (kept,) = apply_locations(movies, {"mov-1": where}).movies

    assert not locatable(pair)
    assert kept == pair


def test_a_file_replaced_just_after_the_path_check_keeps_the_read_files_signature(
    tmp_path, monkeypatch
) -> None:
    # CodeRabbit review of #1459 (follow-up on its thread): replace the file right after the
    # path check; the location must carry the signature of the file that was read, so a later
    # open sees the replacement as changed.
    import os

    from tether.project.sources import FileDigest
    from tether.services.movie_locations import check_relocated

    movie = _tiff(tmp_path / "a.tif", 1)
    read = movie.stat()
    real_check = FileDigest.check_path

    def check_then_replace(self, path):
        real_check(self, path)
        Path(path).write_bytes(b"another file, written just after the check" * 100)
        os.utime(path, ns=(read.st_atime_ns, read.st_mtime_ns + 5_000_000_000))

    monkeypatch.setattr(FileDigest, "check_path", check_then_replace)

    where = check_relocated(movie, _sha256(movie))

    assert (where.file_size, where.mtime) == (read.st_size, read.st_mtime)
    assert (where.file_size, where.mtime) != (movie.stat().st_size, movie.stat().st_mtime)
