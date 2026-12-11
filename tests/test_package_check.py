# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""The package check: sources, the Zenodo limits and the plan of linked records (#952).

Headless (no Qt). The check reads real projects and files; the plan of records is also
tested on its own over seeded random files (a property test).
"""

from __future__ import annotations

import hashlib
import json
import random
from datetime import date
from pathlib import Path

import pytest

pytest.importorskip("numpy")
h5py = pytest.importorskip("h5py")

import numpy as np  # noqa: E402

from _analysis_store import build_store_with_channels  # noqa: E402
from tether.project import package as P  # noqa: E402
from tether.project import package_check as C  # noqa: E402
from tether.project.jobs import CancelToken, JobCancelled  # noqa: E402

_MOVIE = bytes(range(256)) * 9000  # more than one 1 MiB block


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _project(folder: Path, *, name: str = "chan.tether", movie: bytes = _MOVIE, sha: str = "*"):
    """A project with the movie ``movie.tif`` beside it; ``sha`` is the ``/movies`` checksum."""
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "movie.tif").write_bytes(movie)
    donor = np.ones((2, 12))
    project, _ = build_store_with_channels(folder, donor, donor, name=name, uri="movie.tif")
    with h5py.File(project.path, "r+") as f:
        table = f["movies"]["table"][:]
        table["sha256"][0] = _sha(movie) if sha == "*" else sha
        table["file_size"][0] = len(movie)
        f["movies"]["table"][:] = table
    return project


def test_the_limits_are_in_one_place_with_their_source_and_date() -> None:
    limits = C.ZENODO_RECORD_LIMITS
    assert (limits.max_bytes, limits.max_files) == (50 * 10**9, 100)
    assert limits.source.startswith("https://help.zenodo.org/")
    assert date.fromisoformat(limits.read_on) == date(2026, 12, 11)
    assert C.QUOTA_GUIDE.startswith("https://help.zenodo.org/")


def test_a_whole_package_that_fits_one_record_is_ready(tmp_path) -> None:
    project = _project(tmp_path / "work")
    before = project.path.read_bytes()
    seen: list[tuple[int, int]] = []
    check = C.check_package([project.path], progress=lambda d, t: seen.append((d, t)))
    assert check.sources_ok and check.ready and check.fits_one_record
    assert check.notices() == ()
    plan = P.plan_package([project.path])
    assert check.files == len(plan.files) + 2
    assert check.size == sum(f.size for f in plan.files) + P.shared_bytes(plan)
    (record,) = check.plan.records
    assert record.paths == tuple(f.path for f in plan.files) and record.within_limits
    assert seen[-1] == (len(_MOVIE), len(_MOVIE))
    assert project.path.read_bytes() == before  # the check writes nothing


def test_the_check_lists_each_missing_source_and_each_wrong_checksum(tmp_path) -> None:
    gone = _project(tmp_path / "gone", name="gone.tether")
    (tmp_path / "gone" / "movie.tif").unlink()
    changed = _project(tmp_path / "changed", name="changed.tether", sha=_sha(b"another movie"))
    check = C.check_package([gone.path, changed.path])
    assert not check.sources_ok and not check.ready
    (missing,) = check.missing
    assert "gone.tether" in missing and "movie.tif" in missing
    (wrong,) = check.wrong_checksum
    assert "changed.tether" in wrong and "another checksum" in wrong
    (relink,) = check.relink
    assert (relink.project, relink.source_id, relink.name) == (
        gone.path.absolute(),
        "movie:mov-1",
        "movie.tif",
    )
    assert relink.sha256 == _sha(_MOVIE)


def test_a_missing_source_is_found_again_with_the_relink_step(tmp_path, monkeypatch) -> None:
    from tether.services import movie_locations

    project = _project(tmp_path / "work")
    moved = tmp_path / "elsewhere" / "movie.tif"
    moved.parent.mkdir()
    (tmp_path / "work" / "movie.tif").rename(moved)
    before = project.path.read_bytes()
    (relink,) = C.check_package([project.path]).relink
    calls: list[tuple[Path, str]] = []
    real = movie_locations.check_relocated

    def spy(candidate, expected, **kwargs):
        calls.append((Path(candidate), expected))
        return real(candidate, expected, **kwargs)

    monkeypatch.setattr(movie_locations, "check_relocated", spy)
    check = C.check_package([project.path], located={relink.source_id: moved})
    assert check.ready and calls == [(moved.absolute(), relink.sha256)]
    other = tmp_path / "other.tif"
    other.write_bytes(b"not the movie")
    refused = C.check_package([project.path], located={relink.source_id: other})
    assert not refused.ready and "another checksum" in refused.wrong_checksum[0]
    assert project.path.read_bytes() == before  # the relink is never written to the project


def test_a_package_above_the_limits_gets_linked_records_and_the_quota_notice(tmp_path) -> None:
    first = _project(tmp_path / "a", name="one.tether")
    second = _project(tmp_path / "b", name="two.tether", movie=_MOVIE[::-1])
    plan = P.plan_package([first.path, second.path])
    shared = P.shared_bytes(plan)
    # Room for one movie and one project in each record: two records.
    largest = max(f.size for f in plan.files if f.kind == "project")
    limits = C.RecordLimits(shared + len(_MOVIE) + largest, 100, "a test", "2026-12-11")
    check = C.check_package([first.path, second.path], limits=limits, checked_utc="2026-12-11")
    assert check.sources_ok and check.ready and not check.fits_one_record
    assert check.plan.linked and len(check.plan.records) == 2
    placed = [p for record in check.plan.records for p in record.paths]
    assert sorted(placed) == sorted(f.path for f in plan.files)
    notices = check.notices()
    assert C.QUOTA_GUIDE in notices[0] and "larger quota" in notices[0]
    assert "2 linked records" in notices[1] and "No file is left out" in notices[1]
    report = tmp_path / "check.json"
    check.write_report(report)
    data = json.loads(report.read_text(encoding="utf-8"))
    assert (data["format"], data["version"]) == ("tether-package-check", 1)
    assert data["ready"] is True and data["fits_one_record"] is False
    assert data["limits"] == limits.to_dict()
    assert [r["paths"] for r in data["records"]] == [list(r.paths) for r in check.plan.records]
    assert data["notices"] == list(notices)


def test_the_shared_files_are_counted_at_their_size(tmp_path) -> None:
    project = _project(tmp_path / "work")
    plan = P.plan_package([project.path])
    out = tmp_path / "pkg"
    P.write_package(plan, out)
    written = (out / P.MANIFEST_NAME).stat().st_size + (out / P.README_NAME).stat().st_size
    assert written <= P.shared_bytes(plan) <= written + 16


def test_a_cancel_stops_the_check(tmp_path) -> None:
    project = _project(tmp_path / "work")
    token = CancelToken()
    token.cancel()
    with pytest.raises(JobCancelled):
        C.check_package([project.path], cancel=token)


# --- the plan of records ------------------------------------------------------------------


def _file(path: str, size: int, kind: str = "movie", part_of: str = "") -> P.PlannedFile:
    links = ({"rel": "part_of", "entry": part_of},) if part_of else ()
    return P.PlannedFile(Path("/x") / path, path, kind, size, "", links)


def _limits(max_bytes: int, max_files: int) -> C.RecordLimits:
    return C.RecordLimits(max_bytes, max_files, "a test", "2026-12-11")


def test_a_movie_larger_than_a_record_keeps_a_record_of_its_own() -> None:
    files = [_file("movies/a/big.tif", 900), _file("projects/b/p.tether", 10, "project")]
    plan = C.plan_records(files, limits=_limits(500, 10), shared_size=5)
    assert [r.paths for r in plan.records] == [("movies/a/big.tif",), ("projects/b/p.tether",)]
    assert [r.within_limits for r in plan.records] == [False, True]
    assert not plan.within_limits
    check = C.PackageCheck("t", (), (), (), (), 915, 4, plan)
    assert not check.ready and "Record 1 (movies/a/big.tif)" in check.notices()[-1]


def test_a_vsi_movie_stays_in_one_record_with_its_frame_files() -> None:
    vsi = "movies/a/m.vsi"
    frames = [_file(f"movies/a/_m_/stack1/f{i}.ets", 30, "movie_frame", vsi) for i in range(3)]
    files = [_file(vsi, 30), *frames, _file("movies/b/t.tif", 100)]
    plan = C.plan_records(files, limits=_limits(150, 7))
    (holder,) = [r for r in plan.records if vsi in r.paths]
    assert {f.path for f in frames} <= set(holder.paths)
    assert plan.within_limits and len(plan.records) == 2


def test_the_plan_holds_each_file_once_and_each_record_fits_property() -> None:
    """Seeded property test over 300 random packages, some with ``.vsi`` frame files."""
    rng = random.Random(952)
    for case in range(300):
        max_files = rng.randint(3, 12)
        max_bytes = rng.randint(200, 5000)
        shared = rng.randint(0, 50)
        room_files, room_bytes = max_files - 2, max_bytes - shared
        files: list[P.PlannedFile] = []
        units: dict[str, list[str]] = {}
        for n in range(rng.randint(0, 40)):
            parent = f"movies/{n:02d}/m{case}.vsi"
            count = rng.randint(1, room_files)
            sizes = [rng.randint(0, room_bytes // count) for _ in range(count)]
            files.append(_file(parent, sizes[0], rng.choice(("movie", "bead_video", "map"))))
            files += [
                _file(f"movies/{n:02d}/_m{case}_/f{i}.ets", sizes[i], "movie_frame", parent)
                for i in range(1, count)
            ]
            units[parent] = [f.path for f in files[-count:]]
        rng.shuffle(files)
        limits = _limits(max_bytes, max_files)
        plan = C.plan_records(files, limits=limits, shared_size=shared)
        placed = [path for record in plan.records for path in record.paths]
        assert sorted(placed) == sorted(f.path for f in files), case  # each file one time
        assert plan.within_limits, case
        size = {f.path: f.size for f in files}
        for record in plan.records:
            assert record.size == sum(size[p] for p in record.paths) + shared <= max_bytes
            assert record.files == len(record.paths) + 2 <= max_files
        for parent, members in units.items():  # a movie is never divided
            assert len({r.number for r in plan.records if parent in r.paths}) == 1
            (holder,) = [r for r in plan.records if parent in r.paths]
            assert set(members) <= set(holder.paths), case
        assert plan == C.plan_records(reversed(files), limits=limits, shared_size=shared)


def test_the_plan_never_removes_a_raw_movie() -> None:
    """Every raw movie is in the plan, also one too large for any record."""
    rng = random.Random(9520)
    for case in range(200):
        files = [
            _file(f"movies/{n:02d}/m.tif", rng.randint(0, 3000), "movie")
            for n in range(rng.randint(1, 30))
        ]
        files += [_file(f"projects/{n:02d}/p.tether", 5, "project") for n in range(3)]
        plan = C.plan_records(files, limits=_limits(rng.randint(10, 2000), rng.randint(3, 8)))
        placed = [path for record in plan.records for path in record.paths]
        movies = sorted(f.path for f in files if f.kind == "movie")
        assert sorted(p for p in placed if p.startswith("movies/")) == movies, case
        assert len(placed) == len(files), case
