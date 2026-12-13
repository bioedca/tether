# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""The package check: sources, the Zenodo limits and the advice above them (#952).

Headless (no Qt). The check reads real projects and files; its advice is also tested on its
own over seeded random sizes and limits.
"""

from __future__ import annotations

import hashlib
import json
import random
from dataclasses import replace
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
    assert limits.max_quota_bytes == 200 * 10**9
    assert limits.source.startswith("https://help.zenodo.org/")
    assert date.fromisoformat(limits.read_on) == date(2026, 12, 11)
    assert C.QUOTA_GUIDE == "https://help.zenodo.org/docs/deposit/manage-quota/"


def test_a_whole_package_within_the_limits_is_ready(tmp_path) -> None:
    project = _project(tmp_path / "work")
    before = project.path.read_bytes()
    seen: list[tuple[int, int]] = []
    check = C.check_package([project.path], progress=lambda d, t: seen.append((d, t)))
    assert check.sources_ok and check.within_limits and check.ready
    assert check.advice() == () and check.notices() == ()
    plan = P.plan_package([project.path])
    assert check.files == len(plan.files) + 2
    assert check.size == sum(f.size for f in plan.files) + P.shared_bytes(plan)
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


def test_an_intact_copy_never_hides_a_changed_one(tmp_path) -> None:
    """Two sources with one recorded checksum and one name share an entry; each is read."""
    changed = bytearray(_MOVIE)
    changed[0] ^= 1  # the same size, another SHA-256
    bad = _project(tmp_path / "bad", name="bad.tether", movie=bytes(changed), sha=_sha(_MOVIE))
    good = _project(tmp_path / "good", name="good.tether")
    for order in ([bad.path, good.path], [good.path, bad.path]):
        check = C.check_package(order)
        assert not check.sources_ok and not check.ready, order
        (wrong,) = check.wrong_checksum
        assert "bad.tether" in wrong and "another checksum" in wrong
    seen: list[tuple[int, int]] = []
    whole = C.check_package(
        [good.path, _project(tmp_path / "copy", name="copy.tether").path],
        progress=lambda d, t: seen.append((d, t)),
    )
    assert whole.ready and seen[-1] == (2 * len(_MOVIE), 2 * len(_MOVIE))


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


def _limits(max_bytes: int, max_files: int, max_quota_bytes: int) -> C.RecordLimits:
    return C.RecordLimits(max_bytes, max_files, max_quota_bytes, "a test", "2026-12-11")


def test_a_package_above_the_size_limit_gets_the_manage_storage_advice(tmp_path) -> None:
    project = _project(tmp_path / "work")
    full = C.check_package([project.path])
    limits = _limits(full.size - 1, 100, full.size)
    check = C.check_package([project.path], limits=limits, checked_utc="2026-12-11")
    assert check.sources_ok and not check.within_limits and not check.ready
    (advice,) = check.advice()
    assert advice.code == "quota" and C.QUOTA_GUIDE in advice.text
    assert C.SUPPORT_PAGE in advice.text and "another repository" in advice.text
    reason, text = check.notices()
    assert C.SIZE_LIMITS_PAGE in reason and "does not divide" in reason and text == advice.text
    report = tmp_path / "check.json"
    check.write_report(report)
    data = json.loads(report.read_text(encoding="utf-8"))
    assert (data["format"], data["version"]) == ("tether-package-check", 1)
    assert data["ready"] is False and data["within_limits"] is False
    assert data["limits"] == limits.to_dict()
    assert data["advice"] == [{"code": "quota", "text": advice.text}]
    assert data["notices"] == [reason, text]
    assert (data["size"], data["files"]) == (full.size, full.files)  # the whole package


def test_a_package_above_the_file_limit_gets_the_zip_advice(tmp_path) -> None:
    project = _project(tmp_path / "work")
    full = C.check_package([project.path])
    check = C.check_package([project.path], limits=_limits(full.size, full.files - 1, full.size))
    (advice,) = check.advice()
    assert advice.code == "zip" and "ZIP archive" in advice.text and "every source" in advice.text


def test_a_package_above_the_largest_quota_stays_local(tmp_path) -> None:
    project = _project(tmp_path / "work")
    full = C.check_package([project.path])
    check = C.check_package([project.path], limits=_limits(10, 100, full.size - 1))
    (advice,) = check.advice()
    assert advice.code == "keep_local" and "Keep the package on this computer" in advice.text
    assert C.SUPPORT_PAGE in advice.text and "another repository" in advice.text


def test_the_check_never_divides_a_package_or_leaves_a_file_out(tmp_path) -> None:
    """Whatever the limits, every file is counted and the report has no division."""
    project = _project(tmp_path / "work")
    plan = P.plan_package([project.path])
    for max_bytes, max_files in ((10, 2), (10**12, 2), (10, 10**6)):
        check = C.check_package([project.path], limits=_limits(max_bytes, max_files, 20))
        assert check.files == len(plan.files) + 2 and not check.within_limits
        data = json.loads(check.to_json())
        assert not {"records", "plan", "parts"} & set(data)
    assert (tmp_path / "work" / "movie.tif").read_bytes() == _MOVIE  # the raw movie is kept


def test_the_advice_follows_each_limit_property() -> None:
    """Seeded property test over 500 random sizes, file counts and limits."""
    rng = random.Random(952)
    for case in range(500):
        max_bytes = rng.randint(1, 10**6)
        max_quota = rng.randint(max_bytes, 4 * 10**6)
        max_files = rng.randint(1, 200)
        size, files = rng.randint(0, 5 * 10**6), rng.randint(2, 400)
        limits = _limits(max_bytes, max_files, max_quota)
        check = C.PackageCheck("t", (), (), (), (), size, files, limits)
        codes = {a.code for a in check.advice()}
        assert ("quota" in codes) == (max_bytes < size <= max_quota), case
        assert ("zip" in codes) == (files > max_files), case
        assert ("keep_local" in codes) == (size > max_quota), case
        assert check.within_limits == (not codes) == (check.notices() == ()), case
        assert check.ready == check.within_limits, case


def test_the_shared_files_are_counted_at_their_size(tmp_path) -> None:
    project = _project(tmp_path / "work")
    plan = P.plan_package([project.path])
    out = tmp_path / "pkg"
    P.write_package(plan, out)
    written = (out / P.MANIFEST_NAME).stat().st_size + (out / P.README_NAME).stat().st_size
    assert written <= P.shared_bytes(plan) <= written + 16


def test_a_check_against_the_storage_of_a_draft(tmp_path) -> None:
    project = _project(tmp_path / "work")
    full = C.check_package([project.path])
    small = _limits(full.size - 1, 100, 10 * full.size)
    assert not C.check_package([project.path], limits=small).ready
    given = replace(small, max_bytes=full.size)
    assert C.check_package([project.path], limits=given).ready


def test_a_cancel_stops_the_check(tmp_path) -> None:
    project = _project(tmp_path / "work")
    token = CancelToken()
    token.cancel()
    with pytest.raises(JobCancelled):
        C.check_package([project.path], cancel=token)


def test_a_cancel_stops_the_check_before_the_plan_reads_a_file(tmp_path, monkeypatch) -> None:
    """A cancelled check reads no project and no map file (PR 1896, Codex review)."""
    project = _project(tmp_path / "work")
    token = CancelToken()
    token.cancel()

    def planned(*_args, **_kwargs):
        raise AssertionError("the plan ran after the cancel")

    monkeypatch.setattr(P, "plan_package", planned)
    with pytest.raises(JobCancelled):
        C.check_package([project.path], cancel=token)


def test_the_plan_asks_the_cancel_between_the_blocks_of_its_reads(tmp_path) -> None:
    project = _project(tmp_path / "work")
    token = CancelToken()
    token.cancel()
    with pytest.raises(JobCancelled):
        P.plan_package([project.path], cancel=token)
