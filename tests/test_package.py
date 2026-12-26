# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""The portable package: layout, manifest, order and verify (#951, ADR-0166).

Headless (no Qt). Each test writes a real package folder and reads it back.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pytest

pytest.importorskip("numpy")
h5py = pytest.importorskip("h5py")

import numpy as np  # noqa: E402

from _analysis_store import build_store_with_channels  # noqa: E402
from tether.io.movie_identity import content_sha256  # noqa: E402
from tether.project import package as P  # noqa: E402
from tether.project import sources as S  # noqa: E402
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


def _add_map_link(project_path: Path, map_bytes: bytes, calibration_id: str = "cal-1") -> None:
    record = {"map_file": {"name": "beads.map", "sha256": _sha(map_bytes), "map_id": "map:ab12"}}
    with h5py.File(project_path, "r+") as f:
        group = f.require_group("calibration").create_group(calibration_id)
        group.attrs["provenance_json"] = json.dumps(record)


def _write(tmp_path: Path, projects, out: str = "pkg", **kwargs) -> tuple[Path, P.Manifest]:
    plan = P.plan_package(projects, map_files=kwargs.pop("map_files", ()))
    assert plan.complete, plan
    output = tmp_path / out
    return output, P.write_package(plan, output, **kwargs)


def test_a_package_holds_the_project_and_its_movie_with_a_link(tmp_path) -> None:
    project = _project(tmp_path / "work")
    out, manifest = _write(tmp_path, [project.path])
    data = json.loads((out / P.MANIFEST_NAME).read_text(encoding="utf-8"))
    assert (data["format"], data["version"]) == ("tether-package", 1)
    assert data["tether_version"] and data["readme"] == (out / P.README_NAME).read_text("utf-8")
    entries = {e["kind"]: e for e in data["entries"]}
    project_sha = _sha(project.path.read_bytes())
    assert entries["project"]["path"] == f"projects/{project_sha[:12]}/chan.tether"
    movie = entries["movie"]
    assert movie["path"] == f"movies/{_sha(_MOVIE)[:12]}/movie.tif"
    assert (movie["size"], movie["sha256"]) == (len(_MOVIE), _sha(_MOVIE))
    link = {"rel": "source", "project": entries["project"]["path"], "source_id": "movie:mov-1"}
    assert movie["links"] == [link]
    assert (out / movie["path"]).read_bytes() == _MOVIE
    assert (out / entries["project"]["path"]).read_bytes() == project.path.read_bytes()
    assert P.verify_package(out) == ()
    assert manifest == P.read_manifest(out)


def test_the_manifest_has_no_absolute_path_and_no_local_folder(tmp_path) -> None:
    project = _project(tmp_path / "private-user-folder")
    out, _ = _write(tmp_path, [project.path])
    text = (out / P.MANIFEST_NAME).read_text(encoding="utf-8")
    assert "private-user-folder" not in text and str(tmp_path) not in text
    for entry in P.read_manifest(out).entries:
        assert not Path(entry.path).is_absolute() and ".." not in entry.path.split("/")


def test_two_packages_of_the_same_data_are_equal_apart_from_the_time(tmp_path) -> None:
    first = _project(tmp_path / "a", name="one.tether")
    second = _project(tmp_path / "b", name="two.tether", movie=_MOVIE[::-1])
    out1, m1 = _write(tmp_path, [first.path, second.path], "p1", created_utc="2026-01-01T00:00")
    out2, m2 = _write(tmp_path, [second.path, first.path], "p2", created_utc="2026-02-02T00:00")
    assert m1.created_utc != m2.created_utc
    assert m1.entries == m2.entries and [e.path for e in m1.entries] == sorted(
        e.path for e in m1.entries
    )
    out3, _ = _write(tmp_path, [second.path, first.path], "p3", created_utc="2026-01-01T00:00")
    assert (out1 / P.MANIFEST_NAME).read_bytes() == (out3 / P.MANIFEST_NAME).read_bytes()


def test_one_movie_of_two_projects_is_one_entry_with_two_links(tmp_path) -> None:
    first = _project(tmp_path / "a", name="one.tether")
    second = _project(tmp_path / "b", name="two.tether")
    out, manifest = _write(tmp_path, [first.path, second.path])
    (movie,) = [e for e in manifest.entries if e.kind == "movie"]
    assert sorted(link["project"] for link in movie.links) == sorted(
        e.path for e in manifest.entries if e.kind == "project"
    )
    assert P.verify_package(out) == ()


def test_a_movie_of_two_projects_from_two_files_is_named_as_a_duplicate(tmp_path) -> None:
    """One entry stands for two copies; the plan names the other copy, so a check reads it."""
    first = _project(tmp_path / "a", name="one.tether")
    second = _project(tmp_path / "b", name="two.tether")
    plan = P.plan_package([first.path, second.path])
    (movie,) = [f for f in plan.files if f.kind == "movie"]
    (other,) = plan.duplicates
    assert {movie.source, other.source} == {
        (tmp_path / "a" / "movie.tif").absolute(),
        (tmp_path / "b" / "movie.tif").absolute(),
    }
    assert other.path == movie.path
    assert P.plan_package([first.path]).duplicates == ()


def test_verify_checks_the_manifest_of_the_bytes_given(tmp_path) -> None:
    """``data`` is the manifest that is checked, whatever the file on disk holds now (#958)."""
    project = _project(tmp_path / "work")
    out, manifest = _write(tmp_path, [project.path])
    data = (out / P.MANIFEST_NAME).read_bytes()
    (movie,) = [e for e in manifest.entries if e.kind == "movie"]
    other = data.replace(movie.sha256.encode(), b"f" * 64)
    assert P.verify_package(out, data=data) == ()
    assert any(
        f"{movie.path} has another size or checksum" in p for p in P.verify_package(out, data=other)
    )
    assert P.verify_package(out) == ()  # the file on disk is not changed


def test_a_missing_movie_or_an_unknown_checksum_writes_nothing(tmp_path) -> None:
    gone = _project(tmp_path / "gone")
    (tmp_path / "gone" / "movie.tif").unlink()
    unknown = _project(tmp_path / "unknown", sha="")
    plan = P.plan_package([gone.path, unknown.path])
    assert not plan.complete
    assert len(plan.missing) == 1 and "movie.tif" in plan.missing[0]
    assert len(plan.unverified) == 1 and "no recorded checksum" in plan.unverified[0]
    with pytest.raises(P.PackageError, match="not complete") as caught:
        P.write_package(plan, tmp_path / "pkg")
    assert caught.value.problems == plan.missing + plan.unverified
    assert not (tmp_path / "pkg").exists()


def test_a_movie_that_changed_since_its_extraction_writes_nothing(tmp_path) -> None:
    project = _project(tmp_path / "work", sha=_sha(b"another movie"))
    plan = P.plan_package([project.path])
    with pytest.raises(P.PackageError, match="changed since"):
        P.write_package(plan, tmp_path / "pkg")
    assert not (tmp_path / "pkg").exists()


def test_a_cancel_removes_the_partial_package_and_progress_counts_bytes(tmp_path) -> None:
    project = _project(tmp_path / "work")
    plan = P.plan_package([project.path])
    seen: list[tuple[int, int]] = []
    _, _ = (
        tmp_path,
        P.write_package(plan, tmp_path / "ok", progress=lambda d, t: seen.append((d, t))),
    )
    assert seen[-1][0] == seen[-1][1] == sum(f.size for f in plan.files)
    token = CancelToken()
    token.cancel()
    with pytest.raises(JobCancelled):
        P.write_package(plan, tmp_path / "pkg", cancel=token)
    assert not (tmp_path / "pkg").exists()
    with pytest.raises(FileExistsError):
        P.write_package(plan, tmp_path / "ok")


def test_a_map_file_links_to_its_calibration_and_must_be_given(tmp_path) -> None:
    project = _project(tmp_path / "work")
    map_bytes = b"a map file"
    _add_map_link(project.path, map_bytes)
    plan = P.plan_package([project.path])
    assert any("beads.map" in m and "cal-1" in m for m in plan.missing)
    map_file = tmp_path / "maps" / "beads.map"
    map_file.parent.mkdir()
    map_file.write_bytes(map_bytes)
    out, manifest = _write(tmp_path, [project.path], map_files=[map_file])
    (entry,) = [e for e in manifest.entries if e.kind == "map"]
    assert entry.path == f"maps/{_sha(map_bytes)[:12]}/beads.map"
    assert entry.links[0]["calibration_id"] == "cal-1" and entry.links[0]["map_id"] == "map:ab12"
    assert P.verify_package(out) == ()
    other = tmp_path / "other.map"
    other.write_bytes(b"no calibration used this")
    with pytest.raises(P.PackageError, match="map of no calibration"):
        P.plan_package([project.path], map_files=[map_file, other])


def test_a_derived_map_source_carries_its_original_and_recipe(tmp_path) -> None:
    project = _project(tmp_path / "work")
    beads = tmp_path / "work" / "beads.tif"
    beads.write_bytes(b"bead video")
    image = tmp_path / "work" / "beads-max.tif"
    image.write_bytes(b"max projection")
    with project.write_lock():
        original = S.register_source(project, beads, role="bead_video")
        derived = S.register_source(
            project, image, role="map_image", derived_from=original.source_id, recipe="max"
        )
        for record, data in ((original, b"bead video"), (derived, b"max projection")):
            S.set_checksum(project, record.source_id, _sha(data))
    out, manifest = _write(tmp_path, [project.path])
    by_kind = {e.kind: e for e in manifest.entries}
    assert by_kind["bead_video"].path.startswith("map-sources/")
    (link,) = by_kind["map_image"].links
    assert (link["derived_from"], link["recipe"]) == (original.source_id, "max")
    assert P.verify_package(out) == ()
    assert "map-sources/:" in (out / P.README_NAME).read_text(encoding="utf-8")


def _vsi(folder: Path, name: str = "Movie") -> tuple[Path, str]:
    """A ``.vsi`` file with one ``.ets`` frame file; returns it and its content checksum."""
    vsi = folder / f"{name}.vsi"
    vsi.write_bytes(b"vsi header")
    frames = folder / f"_{name}_" / "stack1"
    frames.mkdir(parents=True)
    (frames / "frame_t.ets").write_bytes(b"frame bytes")
    return vsi, content_sha256(vsi, _sha(b"vsi header"))


def test_a_vsi_movie_keeps_its_frame_files_and_its_content_checksum(tmp_path) -> None:
    folder = tmp_path / "work"
    project = _project(folder)
    _, identity = _vsi(folder)
    with h5py.File(project.path, "r+") as f:
        table = f["movies"]["table"][:]
        table["uri"][0], table["sha256"][0] = "Movie.vsi", identity
        f["movies"]["table"][:] = table
    out, manifest = _write(tmp_path, [project.path])
    (movie,) = [e for e in manifest.entries if e.kind == "movie"]
    (frame,) = [e for e in manifest.entries if e.kind == "movie_frame"]
    assert movie.path == f"movies/{identity[:12]}/Movie.vsi" and movie.sha256 == _sha(b"vsi header")
    assert frame.path == f"movies/{identity[:12]}/_Movie_/stack1/frame_t.ets"
    assert frame.links == ({"rel": "part_of", "entry": movie.path},)
    assert P.verify_package(out) == ()
    (out / frame.path).write_bytes(b"other frame")
    problems = P.verify_package(out)
    assert any(frame.path in p and "checksum" in p for p in problems)
    # A manifest rewritten to match the changed frame still fails: the movie's content
    # checksum, which covers its frame files, is not the one its project records.
    data = json.loads((out / P.MANIFEST_NAME).read_text(encoding="utf-8"))
    (raw,) = [e for e in data["entries"] if e["kind"] == "movie_frame"]
    raw["size"], raw["sha256"] = len(b"other frame"), _sha(b"other frame")
    (out / P.MANIFEST_NAME).write_text(json.dumps(data), encoding="utf-8")
    problems = P.verify_package(out)
    assert not any(frame.path in p for p in problems)
    assert any(movie.path in p and "another checksum" in p for p in problems)


def test_verify_reports_each_problem_of_a_damaged_package(tmp_path) -> None:
    project = _project(tmp_path / "work")
    out, manifest = _write(tmp_path, [project.path])
    (movie,) = [e for e in manifest.entries if e.kind == "movie"]
    (out / movie.path).write_bytes(b"truncated")
    (out / "movies" / "stray.txt").write_text("not listed", encoding="utf-8")
    (out / P.README_NAME).write_text("changed", encoding="utf-8")
    data = json.loads((out / P.MANIFEST_NAME).read_text(encoding="utf-8"))
    for entry in data["entries"]:
        if entry["kind"] == "movie":
            entry["links"].append(
                {"rel": "source", "project": "projects/x.tether", "source_id": "y"}
            )
    (out / P.MANIFEST_NAME).write_text(json.dumps(data), encoding="utf-8")
    problems = "\n".join(P.verify_package(out))
    assert f"{movie.path} has another size or checksum" in problems
    assert "movies/stray.txt is in the package but not in the manifest" in problems
    assert "README.txt is not the README text" in problems
    assert "names no whole project entry" in problems


def test_verify_reports_a_readme_that_is_not_utf8(tmp_path) -> None:
    """#2006: a problem in the list, not a ``UnicodeDecodeError``."""
    project = _project(tmp_path / "work")
    out, _ = _write(tmp_path, [project.path])
    (out / P.README_NAME).write_bytes(b"\xff\xfe")
    assert P.verify_package(out) == ("README.txt is not the README text of the manifest",)


def test_a_newer_or_unsafe_manifest_is_refused(tmp_path) -> None:
    project = _project(tmp_path / "work")
    out, _ = _write(tmp_path, [project.path])
    data = json.loads((out / P.MANIFEST_NAME).read_text(encoding="utf-8"))
    for change, message in (
        ({"version": P.PACKAGE_VERSION + 1}, "reads up to version 2"),
        ({"format": "other"}, "not a tether-package manifest"),
        ({"entries": [{**data["entries"][0], "path": "/etc/passwd"}]}, "unsafe"),
        ({"entries": [{**data["entries"][0], "path": "../x"}]}, "unsafe"),
        ({"entries": [{**data["entries"][0], "kind": "secret"}]}, "unknown kind"),
    ):
        (out / P.MANIFEST_NAME).write_text(json.dumps({**data, **change}), encoding="utf-8")
        with pytest.raises(P.PackageError, match=message):
            P.verify_package(out)


def test_the_reserved_kinds_and_an_empty_project_list(tmp_path) -> None:
    assert {"analysis_set", "result_snapshot"} <= set(P.ENTRY_KINDS)
    with pytest.raises(P.PackageError, match="at least one project"):
        P.plan_package([])


def test_a_vsi_bead_video_keeps_its_frame_files_and_verifies(tmp_path) -> None:
    project = _project(tmp_path / "work")
    beads, identity = _vsi(tmp_path / "work", "Beads")
    with project.write_lock():
        record = S.register_source(project, beads, role="bead_video")
        S.set_checksum(project, record.source_id, identity)
    out, manifest = _write(tmp_path, [project.path])
    (frame,) = [e for e in manifest.entries if e.kind == "movie_frame"]
    assert frame.path.startswith(f"map-sources/{identity[:12]}/_Beads_/")
    assert P.verify_package(out) == ()


def test_verify_reports_a_recorded_source_or_map_that_the_manifest_left_out(tmp_path) -> None:
    project = _project(tmp_path / "work")
    _add_map_link(project.path, b"a map file")
    map_file = tmp_path / "beads.map"
    map_file.write_bytes(b"a map file")
    out, manifest = _write(tmp_path, [project.path], map_files=[map_file])
    data = json.loads((out / P.MANIFEST_NAME).read_text(encoding="utf-8"))
    for entry in [e for e in manifest.entries if e.kind in ("movie", "map")]:
        (out / entry.path).unlink()
    data["entries"] = [e for e in data["entries"] if e["kind"] == "project"]
    (out / P.MANIFEST_NAME).write_text(json.dumps(data), encoding="utf-8")
    problems = "\n".join(P.verify_package(out))
    assert "records the source movie:mov-1, which no entry" in problems
    assert "records the map file of calibration cal-1, which no entry" in problems


def test_a_cancel_after_the_last_copied_block_still_writes_nothing(tmp_path) -> None:
    folder = tmp_path / "work"
    project = _project(folder)
    _, identity = _vsi(folder)
    with h5py.File(project.path, "r+") as f:
        table = f["movies"]["table"][:]
        table["uri"][0], table["sha256"][0] = "Movie.vsi", identity
        f["movies"]["table"][:] = table
    token = CancelToken()
    plan = P.plan_package([project.path])
    with pytest.raises(JobCancelled):
        P.write_package(
            plan,
            tmp_path / "pkg",
            cancel=token,
            progress=lambda d, t: token.cancel() if d == t else None,
        )
    assert not (tmp_path / "pkg").exists()


def test_verify_reports_a_frame_file_linked_to_the_wrong_vsi(tmp_path) -> None:
    folder = tmp_path / "work"
    project = _project(folder)
    _, movie_identity = _vsi(folder)
    beads, beads_identity = _vsi(folder, "Beads")
    with h5py.File(project.path, "r+") as f:
        table = f["movies"]["table"][:]
        table["uri"][0], table["sha256"][0] = "Movie.vsi", movie_identity
        f["movies"]["table"][:] = table
    with project.write_lock():
        record = S.register_source(project, beads, role="bead_video")
        S.set_checksum(project, record.source_id, beads_identity)
    out, _ = _write(tmp_path, [project.path])
    assert P.verify_package(out) == ()
    data = json.loads((out / P.MANIFEST_NAME).read_text(encoding="utf-8"))
    frames = [e for e in data["entries"] if e["kind"] == "movie_frame"]
    assert len(frames) == 2
    frames[0]["links"], frames[1]["links"] = frames[1]["links"], frames[0]["links"]
    (out / P.MANIFEST_NAME).write_text(json.dumps(data), encoding="utf-8")
    problems = P.verify_package(out)
    assert sum("it is no frame file of that source" in p for p in problems) == 2


def test_a_cancel_during_the_frame_reread_of_verify_is_honoured(tmp_path, monkeypatch) -> None:
    from tether.io import movie_identity  # noqa: PLC0415

    folder = tmp_path / "work"
    project = _project(folder)
    _, identity = _vsi(folder)
    with h5py.File(project.path, "r+") as f:
        table = f["movies"]["table"][:]
        table["uri"][0], table["sha256"][0] = "Movie.vsi", identity
        f["movies"]["table"][:] = table
    out, _ = _write(tmp_path, [project.path])
    token = CancelToken()
    real = movie_identity.content_sha256

    def cancelled_first(*args, **kwargs):
        token.cancel()
        return real(*args, **kwargs)

    monkeypatch.setattr(movie_identity, "content_sha256", cancelled_first)
    with pytest.raises(JobCancelled):
        P.verify_package(out, cancel=token)


def test_a_recorded_checksum_that_is_not_a_sha256_is_unverified(tmp_path) -> None:
    project = _project(tmp_path / "work", sha="../../../escape")
    plan = P.plan_package([project.path])
    assert any("is not a SHA-256" in u for u in plan.unverified)
    assert all(f.kind == "project" for f in plan.files)
    crafted = P.PackagePlan(
        (P.PlannedFile(project.path, "../escape/chan.tether", "project", 1, "0" * 64),), (), ()
    )
    with pytest.raises(P.PackageError, match="not paths inside a package"):
        P.write_package(crafted, tmp_path / "pkg")
    assert not (tmp_path / "pkg").exists() and not (tmp_path / "escape").exists()


def test_two_map_files_with_one_content_give_one_package_in_any_order(tmp_path) -> None:
    project = _project(tmp_path / "work")
    _add_map_link(project.path, b"a map file")
    first, second = tmp_path / "a.map", tmp_path / "b.map"
    first.write_bytes(b"a map file")
    second.write_bytes(b"a map file")
    one = P.plan_package([project.path], map_files=[first, second])
    other = P.plan_package([project.path], map_files=[second, first])
    assert [f.path for f in one.files] == [f.path for f in other.files]
    assert any(f.path.endswith("/a.map") for f in one.files)


@pytest.mark.parametrize(
    "entries", [None, [{"path": "projects/x/a.tether", "kind": [], "size": 1}]]
)
def test_a_manifest_of_the_wrong_shape_is_a_package_error(tmp_path, entries) -> None:
    out = tmp_path / "pkg"
    out.mkdir()
    data = {"format": P.PACKAGE_FORMAT, "version": 1, "entries": entries}
    (out / P.MANIFEST_NAME).write_text(json.dumps(data), encoding="utf-8")
    with pytest.raises(P.PackageError):
        P.read_manifest(out)


def test_verify_reports_a_link_in_place_of_a_copy_and_an_empty_package(tmp_path) -> None:
    project = _project(tmp_path / "work")
    out, manifest = _write(tmp_path, [project.path])
    (movie,) = [e for e in manifest.entries if e.kind == "movie"]
    (out / movie.path).unlink()
    try:
        (out / movie.path).symlink_to(tmp_path / "work" / "movie.tif")
    except OSError:
        pytest.skip("this file system makes no symbolic link")
    assert any(f"{movie.path} is a link" in p for p in P.verify_package(out))
    empty = tmp_path / "empty"
    empty.mkdir()
    data = {"format": P.PACKAGE_FORMAT, "version": 1, "readme": "", "entries": []}
    (empty / P.MANIFEST_NAME).write_text(json.dumps(data), encoding="utf-8")
    (empty / P.README_NAME).write_text("", encoding="utf-8")
    assert P.verify_package(empty) == ("the package holds no project",)


def test_verify_reports_a_source_whose_project_records_no_checksum(tmp_path) -> None:
    project = _project(tmp_path / "work")
    out, manifest = _write(tmp_path, [project.path])
    (entry,) = [e for e in manifest.entries if e.kind == "project"]
    with h5py.File(out / entry.path, "r+") as f:
        table = f["movies"]["table"][:]
        table["sha256"][0] = ""
        f["movies"]["table"][:] = table
    data = json.loads((out / P.MANIFEST_NAME).read_text(encoding="utf-8"))
    (raw,) = [e for e in data["entries"] if e["kind"] == "project"]
    raw["size"] = (out / entry.path).stat().st_size
    raw["sha256"] = _sha((out / entry.path).read_bytes())
    (out / P.MANIFEST_NAME).write_text(json.dumps(data), encoding="utf-8")
    problems = P.verify_package(out)
    assert any("its project records no checksum of it" in p for p in problems), problems


def test_a_failed_cleanup_is_named_on_the_error(tmp_path, monkeypatch) -> None:
    project = _project(tmp_path / "work")
    plan = P.plan_package([project.path])
    token = CancelToken()
    token.cancel()

    def refuse(path, *args, **kwargs):
        raise PermissionError("in use")

    monkeypatch.setattr(P.shutil, "rmtree", refuse)
    with pytest.raises(JobCancelled) as caught:
        P.write_package(plan, tmp_path / "pkg", cancel=token)
    assert any("was not removed" in note for note in caught.value.__notes__)


def test_verify_reads_no_frame_file_that_is_a_link(tmp_path, monkeypatch) -> None:
    from tether.io import movie_identity  # noqa: PLC0415

    folder = tmp_path / "work"
    project = _project(folder)
    _, identity = _vsi(folder)
    with h5py.File(project.path, "r+") as f:
        table = f["movies"]["table"][:]
        table["uri"][0], table["sha256"][0] = "Movie.vsi", identity
        f["movies"]["table"][:] = table
    out, manifest = _write(tmp_path, [project.path])
    (frame,) = [e for e in manifest.entries if e.kind == "movie_frame"]
    outside = tmp_path / "outside.ets"
    outside.write_bytes(b"frame bytes")
    (out / frame.path).unlink()
    try:
        (out / frame.path).symlink_to(outside)
    except OSError:
        pytest.skip("this file system makes no symbolic link")
    calls: list[object] = []
    real = movie_identity.content_sha256

    def recorded(*args, **kwargs):
        calls.append(args[0])
        return real(*args, **kwargs)

    monkeypatch.setattr(movie_identity, "content_sha256", recorded)
    problems = P.verify_package(out)
    assert any(f"{frame.path} is a link" in p for p in problems)
    assert calls == []


def test_verify_reads_no_frame_file_that_is_not_a_whole_listed_copy(tmp_path, monkeypatch) -> None:
    from tether.io import movie_identity  # noqa: PLC0415

    folder = tmp_path / "work"
    project = _project(folder)
    _, identity = _vsi(folder)
    with h5py.File(project.path, "r+") as f:
        table = f["movies"]["table"][:]
        table["uri"][0], table["sha256"][0] = "Movie.vsi", identity
        f["movies"]["table"][:] = table
    out, manifest = _write(tmp_path, [project.path])
    (frame,) = [e for e in manifest.entries if e.kind == "movie_frame"]
    (out / frame.path).with_name("extra.ets").write_bytes(b"not listed")
    calls: list[object] = []
    real = movie_identity.content_sha256

    def recorded(*args, **kwargs):
        calls.append(args[0])
        return real(*args, **kwargs)

    monkeypatch.setattr(movie_identity, "content_sha256", recorded)
    problems = P.verify_package(out)
    assert any("extra.ets is in the package but not in the manifest" in p for p in problems)
    assert calls == []


def test_a_plan_without_the_download_names_each_source_placeholder_once(
    tmp_path, monkeypatch
) -> None:
    """#2204: a source of two projects, and one with no recorded checksum; no byte is read."""
    from tether.services import movie_locations

    shared = tmp_path / "movies" / "movie.tif"
    shared.parent.mkdir()
    shared.write_bytes(_MOVIE)
    # Each records ``../movies/movie.tif``, so the paths differ and the file is one (PR 2280).
    first = _project(tmp_path / "run1", name="first.tether")
    second = _project(tmp_path / "run2", name="second.tether")
    for project in (first, second):
        with h5py.File(project.path, "r+") as f:
            table = f["movies"]["table"][:]
            table["uri"][0] = "../movies/movie.tif"
            f["movies"]["table"][:] = table
    unknown = _project(tmp_path / "unknown", name="unknown.tether", sha="")
    projects = [first.path, second.path, unknown.path]
    movies = {shared.resolve(), (tmp_path / "unknown" / "movie.tif").resolve()}
    assert P.plan_package(projects, download=False).source_placeholders == ()
    monkeypatch.setattr(movie_locations, "is_placeholder", lambda p: Path(p).resolve() in movies)
    plan = P.plan_package(projects, download=False)
    assert plan.placeholders == () and not plan.complete
    assert len(plan.source_placeholders) == 2
    for name in ("first.tether", "unknown.tether"):
        (line,) = [p for p in plan.source_placeholders if p.startswith(name)]
        assert f"downloads {len(_MOVIE)} bytes" in line and "movie:mov-1" in line
    whole = P.plan_package(projects[:2], download=False)
    with pytest.raises(P.PackageError, match="not complete") as caught:
        P.write_package(whole, tmp_path / "pkg")
    assert caught.value.problems == whole.source_placeholders
    assert not (tmp_path / "pkg").exists()
    permitted = P.plan_package(projects[:2])
    assert permitted.complete and permitted.source_placeholders == ()
