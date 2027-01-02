# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""The movies of a project as a front end shows them, for the shell's movie panel (#356).

``tether.services.movies`` is Qt-free, so these run on every operating system without a
display: where a ``/movies`` row's file is, whether it can be shown, where its molecules'
spots fall in the whole camera frame, and the radius they are drawn at.
"""

from __future__ import annotations

import itertools
import stat
from pathlib import Path

import numpy as np
import pytest

from tether.imaging.split import process_image
from tether.services.movies import (
    open_project_movie,
    read_movie_names,
    read_project_movies,
    subimage_to_frame,
)

h5py = pytest.importorskip("h5py")

_FRAME = (7, 10)


@pytest.mark.parametrize(
    ("rotation", "flip"),
    list(itertools.product((0, 90, 180, 270), ((0, 0), (1, 0), (0, 1), (1, 1)))),
)
def test_subimage_to_frame_undoes_process_image(rotation, flip) -> None:
    # Each pixel of the frame holds its own index, so the sub-image says which frame pixel
    # each of its pixels came from; the mapping must land on exactly that pixel.
    height, width = _FRAME
    frame = np.arange(height * width).reshape(_FRAME)
    rot_h, rot_w = (width, height) if rotation in (90, 270) else (height, width)
    crop = (2, 3, rot_h - 1, rot_w - 1)
    sub = process_image(frame, rotation_deg=rotation, flip=flip, crop=crop)
    rows, cols = np.meshgrid(np.arange(sub.shape[0]), np.arange(sub.shape[1]), indexing="ij")
    xy = np.column_stack([cols.ravel(), rows.ravel()]).astype(np.float64)

    full = subimage_to_frame(xy, frame_shape=_FRAME, crop=crop, rotation_deg=rotation, flip=flip)

    np.testing.assert_array_equal(full, np.round(full))
    picked = frame[full[:, 1].astype(int), full[:, 0].astype(int)]
    np.testing.assert_array_equal(picked, sub.ravel())


def test_subimage_to_frame_keeps_sub_pixel_offsets_and_its_input() -> None:
    xy = np.array([[0.25, 1.5]])
    original = xy.copy()
    full = subimage_to_frame(xy, frame_shape=(8, 16), crop=(1, 9, 8, 16))
    np.testing.assert_allclose(full, [[8.25, 1.5]])
    np.testing.assert_array_equal(xy, original)
    # An all-zero crop is "no crop", the stored convention.
    np.testing.assert_allclose(subimage_to_frame(xy, frame_shape=(8, 16), crop=(0, 0, 0, 0)), xy)
    with pytest.raises(ValueError, match="multiple of 90"):
        subimage_to_frame(xy, frame_shape=(8, 16), crop=None, rotation_deg=45)


def _store(tmp_path, *, uri: str, name: str = "movies.tether"):
    from _analysis_store import build_store_with_channels

    rng = np.random.default_rng(356)
    donor = rng.uniform(400.0, 800.0, size=(3, 12))
    acceptor = rng.uniform(200.0, 600.0, size=(3, 12))
    project, _keys = build_store_with_channels(tmp_path, donor, acceptor, name=name, uri=uri)
    return project.path


def _molecule_xy(path) -> tuple[np.ndarray, np.ndarray]:
    from tether.imaging.extract import read_molecules

    mols = read_molecules(path)
    return np.asarray(mols["donor_xy"]), np.asarray(mols["acceptor_xy"])


def test_a_movie_row_carries_its_file_and_its_spots_in_frame_pixels(tmp_path) -> None:
    movie_file = tmp_path / "Bla_UCKOPSB_movie_010.tif"
    movie_file.write_bytes(b"not read here")
    path = _store(tmp_path, uri=str(movie_file))

    (movie,) = read_project_movies(path).movies

    assert movie.movie_id == "mov-1"
    assert movie.name == "Bla_UCKOPSB_movie_010.tif"
    assert movie.path == movie_file
    assert movie.available
    assert movie.unavailable is None
    donor, acceptor = _molecule_xy(path)
    # The donor crop starts at column 1 (no offset); the acceptor crop at column 65, so its
    # spots move 64 px right, into the acceptor half of the frame.
    np.testing.assert_allclose(movie.donor_xy, donor)
    np.testing.assert_allclose(movie.acceptor_xy, acceptor + [64.0, 0.0])


def test_a_movie_row_gives_its_frame_size_without_the_file(tmp_path) -> None:
    """The size is the recorded one, for a movie whose file is gone too (#2811)."""
    path = _store(tmp_path, uri="gone.tif")
    _set_movie_row(path, height=64, width=128)

    (movie,) = read_project_movies(path).movies

    assert not movie.available
    assert movie.frame_shape == (64, 128)


def test_a_relative_uri_is_read_against_the_project_folder(tmp_path) -> None:
    (tmp_path / "raw").mkdir()
    (tmp_path / "raw" / "m.tif").write_bytes(b"x")
    path = _store(tmp_path, uri="raw/m.tif")

    (movie,) = read_project_movies(path).movies

    assert movie.path == tmp_path / "raw" / "m.tif"
    assert movie.available


def _set_movie_row(path, **fields) -> None:
    with h5py.File(path, "r+") as handle:
        table = handle["movies"]["table"][:]
        for name, value in fields.items():
            table[name][0] = value
        handle["movies"]["table"][:] = table


def test_a_relative_uri_from_the_extraction_folder_is_found_there_too(
    tmp_path, monkeypatch
) -> None:
    # `tether extract raw/m.tif -o out/m.tether` records "raw/m.tif", relative to the folder
    # the command ran in rather than to the project (#356 review).
    movie_file = tmp_path / "raw" / "m.tif"
    movie_file.parent.mkdir()
    movie_file.write_bytes(b"four")
    (tmp_path / "out").mkdir()
    path = _store(tmp_path / "out", uri="raw/m.tif")
    monkeypatch.chdir(tmp_path)
    st = movie_file.stat()

    # A row with no fast signature cannot vouch for a file found elsewhere.
    (movie,) = read_project_movies(path).movies
    assert movie.path == tmp_path / "out" / "raw" / "m.tif"
    assert movie.unavailable == "file missing"

    # The whole recorded signature (size and modification time) must match.
    _set_movie_row(path, file_size=st.st_size, mtime=st.st_mtime)
    (movie,) = read_project_movies(path).movies
    assert movie.path == movie_file
    assert movie.available
    _set_movie_row(path, mtime=st.st_mtime + 60.0)
    (movie,) = read_project_movies(path).movies
    assert movie.path == tmp_path / "out" / "raw" / "m.tif"
    assert movie.unavailable == "file missing"


def test_a_movie_whose_signature_cannot_be_read_is_unreadable(tmp_path, monkeypatch) -> None:
    # A stat that fails after the file was found (a permission or network error) reads as
    # unreadable, and a file in the current folder whose stat fails is not taken.
    from tether.services import movies as movies_mod

    movie_file = tmp_path / "m.tif"
    movie_file.write_bytes(b"four")
    path = _store(tmp_path, uri=str(movie_file))
    st = movie_file.stat()
    _set_movie_row(path, file_size=st.st_size, mtime=st.st_mtime)

    def _refused(*_args) -> bool:
        raise PermissionError("stat refused")

    monkeypatch.setattr(movies_mod, "_signature_matches", _refused)
    (movie,) = read_project_movies(path).movies
    assert movie.unavailable == "file unreadable"

    (tmp_path / "out").mkdir()
    elsewhere = _store(tmp_path / "out", uri="m.tif")
    _set_movie_row(elsewhere, file_size=st.st_size, mtime=st.st_mtime)
    monkeypatch.chdir(tmp_path)
    (movie,) = read_project_movies(elsewhere).movies
    assert movie.path == tmp_path / "out" / "m.tif"
    assert movie.unavailable == "file missing"


def test_a_movie_folder_that_cannot_be_read_does_not_fail_the_read(tmp_path, monkeypatch) -> None:
    # A relative uri under a folder the user may not list raises PermissionError from the
    # first metadata call; the movie is then unreadable, and the project still reads.
    from pathlib import Path

    path = _store(tmp_path, uri="raw/m.tif")
    real_exists, real_is_file = Path.exists, Path.is_file

    def _refused(self, *args, **kwargs):
        if self.name == "m.tif":
            raise PermissionError("folder refused")
        return real_exists(self, *args, **kwargs)

    monkeypatch.setattr(Path, "exists", _refused)
    (movie,) = read_project_movies(path).movies
    assert movie.path == tmp_path / "raw" / "m.tif"
    assert movie.unavailable == "file missing"

    # A file whose attributes read but whose kind cannot be told is unreadable.
    movie_file = tmp_path / "raw" / "m.tif"
    movie_file.parent.mkdir()
    movie_file.write_bytes(b"four")

    def _kind_refused(self, *args, **kwargs):
        if self.name == "m.tif":
            raise PermissionError("kind refused")
        return real_is_file(self, *args, **kwargs)

    monkeypatch.setattr(Path, "is_file", _kind_refused)
    (movie,) = read_project_movies(path).movies
    assert movie.unavailable == "file unreadable"


@pytest.mark.parametrize("changed", ["file_size", "mtime"])
def test_a_movie_whose_fast_signature_differs_is_flagged(tmp_path, changed) -> None:
    # PRD §5.4: a routine open checks size + mtime (no byte read); a mismatch is flagged
    # and never silently trusted (#356 review).
    movie_file = tmp_path / "m.tif"
    movie_file.write_bytes(b"four")
    path = _store(tmp_path, uri=str(movie_file))
    st = movie_file.stat()
    _set_movie_row(path, file_size=st.st_size, mtime=st.st_mtime)
    (movie,) = read_project_movies(path).movies
    assert movie.available

    _set_movie_row(path, **{changed: {"file_size": 5, "mtime": st.st_mtime - 1.0}[changed]})
    (movie,) = read_project_movies(path).movies

    assert not movie.available
    assert movie.unavailable == "file changed since extraction"
    with pytest.raises(ValueError, match="file changed since extraction"):
        open_project_movie(movie)


def test_a_movie_with_no_channel_geometry_has_no_spots(tmp_path) -> None:
    # A Deep-LASI reconstruction records no channel geometry: the stored coordinates are
    # sub-image pixels with no record of where the sub-images sat (#356 review).
    movie_file = tmp_path / "m.tif"
    movie_file.write_bytes(b"x")
    path = _store(tmp_path, uri=str(movie_file))
    zero = np.zeros(4, dtype=np.int32)
    _set_movie_row(path, donor_crop=zero, acceptor_crop=zero)

    (movie,) = read_project_movies(path).movies

    assert movie.available
    assert movie.no_spots == "spot positions not recorded"
    assert movie.donor_xy.shape == movie.acceptor_xy.shape == (0, 2)
    assert movie.molecule_keys == ()


def test_each_spot_names_its_molecule(tmp_path) -> None:
    # The round-trip (#357) maps a spot back to its molecule by these keys, so they must
    # stay aligned with the spot rows, also when a molecule with a non-finite spot drops out.
    from tether.imaging.extract import read_molecules

    movie_file = tmp_path / "m.tif"
    movie_file.write_bytes(b"x")
    path = _store(tmp_path, uri=str(movie_file))
    keys = [
        k.decode() if isinstance(k, bytes) else str(k) for k in read_molecules(path)["molecule_key"]
    ]
    with h5py.File(path, "r+") as handle:
        table = handle["molecules"]["table"][:]
        table["donor_xy"][1] = np.nan
        handle["molecules"]["table"][:] = table

    (movie,) = read_project_movies(path).movies

    assert movie.molecule_keys == (keys[0], keys[2])
    donor, acceptor = _molecule_xy(path)
    np.testing.assert_allclose(movie.donor_xy, donor[[0, 2]])
    np.testing.assert_allclose(movie.acceptor_xy, acceptor[[0, 2]] + [64.0, 0.0])


def test_one_full_frame_channel_keeps_its_spots(tmp_path) -> None:
    # One all-zero channel is a full-frame channel, not missing geometry.
    movie_file = tmp_path / "m.tif"
    movie_file.write_bytes(b"x")
    path = _store(tmp_path, uri=str(movie_file))
    _set_movie_row(path, donor_crop=np.zeros(4, dtype=np.int32))

    (movie,) = read_project_movies(path).movies

    assert movie.no_spots is None
    donor, acceptor = _molecule_xy(path)
    np.testing.assert_allclose(movie.donor_xy, donor)
    np.testing.assert_allclose(movie.acceptor_xy, acceptor + [64.0, 0.0])


@pytest.mark.parametrize(
    ("uri", "reason"),
    [("", "no movie file recorded"), ("gone.tif", "file missing")],
)
def test_a_movie_that_cannot_be_shown_says_why(tmp_path, uri, reason) -> None:
    path = _store(tmp_path, uri=uri)

    (movie,) = read_project_movies(path).movies

    assert not movie.available
    assert movie.unavailable == reason
    assert movie.name == ("mov-1" if not uri else "gone.tif")
    assert len(movie.donor_xy) == 3


def test_a_cloud_placeholder_is_not_on_this_disk(tmp_path, monkeypatch) -> None:
    # PRD §5.4: a routine open reads attributes only and never hydrates a placeholder.
    movie_file = tmp_path / "m.tif"
    movie_file.write_bytes(b"x")
    path = _store(tmp_path, uri=str(movie_file))
    from tether.project import condition_model

    monkeypatch.setattr(condition_model, "_file_attributes", lambda _p: stat.FILE_ATTRIBUTE_OFFLINE)

    (movie,) = read_project_movies(path).movies

    assert movie.unavailable == "file not on this disk"


def test_a_project_without_movies_has_none(tmp_path) -> None:
    from tether.io.schema import create_project

    path = tmp_path / "empty.tether"
    create_project(path)
    assert read_project_movies(path).movies == ()
    with h5py.File(path, "r+") as handle:
        del handle["movies"]
    empty = read_project_movies(path)
    assert empty.movies == ()
    # No extraction settings either: the documented default radius.
    assert empty.aperture_radius == 3.0


@pytest.mark.parametrize(
    ("uri", "name"),
    [("runs/movie_7.tif", "movie_7.tif"), (r"D:\runs\movie_7.tif", "movie_7.tif"), ("", "mov-1")],
)
def test_the_names_alone_are_the_names_of_the_movie_read(tmp_path, uri, name) -> None:
    path = _store(tmp_path, uri=uri)
    assert read_movie_names(path) == {"mov-1": name}
    assert read_movie_names(path) == {m.movie_id: m.name for m in read_project_movies(path).movies}
    with h5py.File(path, "r+") as handle:
        del handle["molecules"]  # the names need no molecule
    assert read_movie_names(path) == {"mov-1": name}


def test_a_project_without_movies_has_no_names(tmp_path) -> None:
    from tether.io.schema import create_project

    path = tmp_path / "empty.tether"
    create_project(path)
    assert read_movie_names(path) == {}
    with h5py.File(path, "r+") as handle:
        del handle["movies"]
    assert read_movie_names(path) == {}
    with pytest.raises(OSError):
        read_movie_names(tmp_path / "absent.tether")


def test_molecules_of_another_movie_or_without_coordinates_are_left_out(tmp_path) -> None:
    movie_file = tmp_path / "m.tif"
    movie_file.write_bytes(b"x")
    path = _store(tmp_path, uri=str(movie_file))
    with h5py.File(path, "r+") as handle:
        table = handle["molecules"]["table"][:]
        table["movie_id"][0] = "mov-elsewhere"  # a subset export's dangling movie_id
        table["donor_xy"][1] = [np.nan, np.nan]
        handle["molecules"]["table"][:] = table

    (movie,) = read_project_movies(path).movies

    donor, _acceptor = _molecule_xy(path)
    np.testing.assert_allclose(movie.donor_xy, donor[2:])
    assert movie.acceptor_xy.shape == (1, 2)


def test_the_radius_is_the_stored_extraction_disk_radius(tmp_path) -> None:
    path = _store(tmp_path, uri="")
    assert read_project_movies(path).aperture_radius == 3.0
    with h5py.File(path, "r+") as handle:
        handle["/settings/extraction"].attrs["disk_radius"] = 2.5
    assert read_project_movies(path).aperture_radius == 2.5


def test_opening_a_movie_that_cannot_be_shown_touches_no_file(tmp_path) -> None:
    path = _store(tmp_path, uri="gone.tif")
    (movie,) = read_project_movies(path).movies
    with pytest.raises(ValueError, match="gone.tif cannot be opened: file missing"):
        open_project_movie(movie)


def test_opening_an_available_movie_gives_its_lazy_reader(tmp_path) -> None:
    fixture = Path(__file__).resolve().parent / "fixtures" / "movie_be_64x64x50.tif"
    path = _store(tmp_path, uri=str(fixture))
    (movie,) = read_project_movies(path).movies
    with open_project_movie(movie) as reader:
        assert reader.shape == (50, 64, 64)


def _signed_fixture_store(tmp_path):
    """A store whose movie is a copy of the 64x64 fixture, with its fast signature recorded."""
    import shutil

    fixture = Path(__file__).resolve().parent / "fixtures" / "movie_be_64x64x50.tif"
    movie_file = tmp_path / "m.tif"
    shutil.copyfile(fixture, movie_file)
    path = _store(tmp_path, uri=str(movie_file))
    st = movie_file.stat()
    _set_movie_row(path, file_size=st.st_size, mtime=st.st_mtime)
    return path, movie_file


def test_a_movie_whose_signature_still_matches_opens(tmp_path) -> None:
    path, _movie_file = _signed_fixture_store(tmp_path)
    (movie,) = read_project_movies(path).movies
    assert movie.available
    with open_project_movie(movie) as reader:
        assert reader.shape == (50, 64, 64)


def test_a_movie_that_changed_after_the_read_is_refused_at_open(tmp_path) -> None:
    # A sync can replace the file after read_project_movies checked it and before the shell
    # opens it (#1293): the open checks the recorded signature again.
    import os

    path, movie_file = _signed_fixture_store(tmp_path)
    (movie,) = read_project_movies(path).movies
    assert movie.available
    st = movie_file.stat()
    os.utime(movie_file, ns=(st.st_atime_ns, st.st_mtime_ns + 5_000_000_000))

    with pytest.raises(ValueError, match="m.tif cannot be opened: file changed since extraction"):
        open_project_movie(movie)


# --- a movie pair: donor and acceptor in two files (#909, #1405) ---------------------------


def _pair_project(tmp_path: Path) -> tuple[Path, Path, Path]:
    """A project extracted from the tutorial movie cut at its midline into two files."""
    tifffile = pytest.importorskip("tifffile")
    from tether.project.extract import extract_movie

    tutorial = Path(__file__).resolve().parents[1] / "docs" / "tutorial" / "data"
    movie = tifffile.imread(tutorial / "tutorial_movie.tif")
    half = movie.shape[2] // 2
    donor, acceptor = tmp_path / "cam1_donor.tif", tmp_path / "cam2_acceptor.tif"
    tifffile.imwrite(donor, np.ascontiguousarray(movie[:, :, :half]))
    tifffile.imwrite(acceptor, np.ascontiguousarray(movie[:, :, half:]))
    project = tmp_path / "pair.tether"
    extract_movie(donor, project, acceptor_movie=acceptor)
    return project, donor, acceptor


def test_a_movie_pair_is_listed_as_not_available_and_names_the_pair(tmp_path) -> None:
    # The panel would show only the donor file, with the acceptor spots on donor-camera
    # pixels; a pair is refused by name instead of being shown as one dual-channel movie.
    project, donor, _acceptor = _pair_project(tmp_path)

    (movie,) = read_project_movies(project).movies

    assert movie.name == donor.name
    assert not movie.available
    assert movie.unavailable == (
        "movie pair with cam2_acceptor.tif: the view of a pair is not available yet"
    )
    with pytest.raises(ValueError, match="cam1_donor.tif cannot be opened: movie pair with"):
        open_project_movie(movie)


def test_a_one_file_movie_beside_the_registry_is_not_a_pair(tmp_path) -> None:
    tifffile = pytest.importorskip("tifffile")
    from tether.project.extract import extract_movie

    tutorial = Path(__file__).resolve().parents[1] / "docs" / "tutorial" / "data"
    movie_file = tmp_path / "one.tif"
    tifffile.imwrite(movie_file, tifffile.imread(tutorial / "tutorial_movie.tif"))
    project = tmp_path / "one.tether"
    extract_movie(movie_file, project)

    (movie,) = read_project_movies(project).movies

    assert movie.available, movie.unavailable


# --- a movie source linked again (#1515) ---------------------------------------------


def _tiff(path: Path, seed: int) -> Path:
    tifffile = pytest.importorskip("tifffile")
    path.parent.mkdir(parents=True, exist_ok=True)
    data = np.random.default_rng(seed).integers(0, 4000, size=(4, 16, 16), dtype=np.uint16)
    tifffile.imwrite(path, data, photometric="minisblack")
    return path


def _movies_rows(path: Path) -> list[tuple[str, ...]]:
    with h5py.File(path, "r") as handle:
        table = handle["movies"]["table"][()]
    return [tuple(str(row[name]) for name in table.dtype.names) for row in table]


def _relinked(tmp_path: Path, *, copy: bool) -> tuple[Path, Path, list[tuple[str, ...]]]:
    """A project whose one movie moved, then was linked again to its new place.

    Returns the project, the new file and the ``/movies`` rows before the relink.
    ``copy`` copies the file (a new modification time) instead of renaming it.
    """
    import shutil

    from _movie_locate_store import project_with_movies
    from tether.project.core import Project
    from tether.project.sources import relink_source

    movie = _tiff(tmp_path / "raw" / "moved.tif", 1515)
    path = project_with_movies(tmp_path, [movie])
    moved = tmp_path / "elsewhere" / "moved.tif"
    moved.parent.mkdir()
    if copy:
        shutil.copyfile(movie, moved)
        movie.unlink()
    else:
        movie.rename(moved)
    before = _movies_rows(path)
    (missing,) = read_project_movies(path).movies
    assert missing.unavailable == "file missing"
    project = Project.open(path)
    with project.write_lock():
        relink_source(project, "movie:mov-1", moved)
    return path, moved, before


def test_a_movie_linked_again_is_shown_from_its_new_place(tmp_path) -> None:
    path, moved, before = _relinked(tmp_path, copy=False)

    (movie,) = read_project_movies(path).movies

    assert movie.available, movie.unavailable
    assert movie.path == moved
    with open_project_movie(movie) as source:
        assert source.shape == (4, 16, 16)
    # /movies stays frozen: the new place is the source registry's, not a rewritten uri.
    assert _movies_rows(path) == before


@pytest.mark.parametrize("change", ["copied", "written"])
def test_a_movie_linked_again_whose_signature_differs_is_flagged(tmp_path, change) -> None:
    # PRD §5.4: the new place is checked against the signature /movies recorded, size and
    # modification time. A copy has a new time; it is flagged at its new place, never
    # trusted, and stays a movie that Locate movie can find (#638).
    from tether.services.movie_locations import locatable

    path, moved, _before = _relinked(tmp_path, copy=change == "copied")
    if change == "written":
        with moved.open("ab") as handle:
            handle.write(b"\0")

    (movie,) = read_project_movies(path).movies

    assert movie.unavailable == "file changed since extraction"
    assert movie.path == moved
    assert locatable(movie)


def test_a_movie_linked_again_that_moved_once_more_keeps_its_reason(tmp_path) -> None:
    path, moved, _before = _relinked(tmp_path, copy=False)
    moved.unlink()

    (movie,) = read_project_movies(path).movies

    assert movie.unavailable == "file missing"


def _registered_elsewhere(tmp_path: Path) -> tuple[Path, Path]:
    """A project whose movie is gone, with a second movie record that no relink made.

    The record names a file with the movie's size and modification time, so the fast
    signature alone would accept it; ``register_source`` stores no checksum (#1515 review).
    """
    import os
    import shutil

    from _movie_locate_store import project_with_movies
    from tether.project.core import Project
    from tether.project.sources import register_source

    movie = _tiff(tmp_path / "raw" / "moved.tif", 1515)
    path = project_with_movies(tmp_path, [movie])
    other = tmp_path / "elsewhere" / "other.tif"
    other.parent.mkdir()
    shutil.copyfile(movie, other)
    st = movie.stat()
    os.utime(other, ns=(st.st_atime_ns, st.st_mtime_ns))
    movie.unlink()
    project = Project.open(path)
    with project.write_lock():
        register_source(project, other, role="movie", movie_id="mov-1")
    return path, other


def test_a_movie_record_with_no_checksum_is_not_followed(tmp_path) -> None:
    # Only a record whose checksum is known can have been linked again (relink_source
    # always stores one); a record without one is not proof of where the movie is.
    path, _other = _registered_elsewhere(tmp_path)

    (movie,) = read_project_movies(path).movies

    assert movie.unavailable == "file missing"


def test_a_movie_record_whose_checksum_is_not_the_movies_is_not_followed(tmp_path) -> None:
    from tether.io.schema import TABLE

    path, other = _registered_elsewhere(tmp_path)
    with h5py.File(path, "r+") as handle:
        table = handle["sources"][TABLE][:]
        for i, row in enumerate(table):
            if _text(row["relative_path"]).endswith("other.tif"):
                table["sha256"][i] = "0" * 64
        handle["sources"][TABLE][:] = table

    (movie,) = read_project_movies(path).movies

    assert movie.unavailable == "file missing"
    assert movie.path != other


def _text(value: object) -> str:
    return value.decode("utf-8") if isinstance(value, bytes) else str(value)
