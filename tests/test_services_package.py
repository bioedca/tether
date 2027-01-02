# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""The service commands of ``tether package``: create, check and verify (#958).

Headless; the commands read real projects and files and send nothing to a network. The
command line is tested in ``tests/test_cli_deposit.py``.
"""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

pytest.importorskip("numpy")
pytest.importorskip("h5py")

from test_package_check import _MOVIE, _add_map_link, _cloud, _project, _vsi  # noqa: E402, PLC2701
from tether.project import package as package_module  # noqa: E402
from tether.project.package import PackageError  # noqa: E402
from tether.services import (  # noqa: E402
    CommandFailed,
    PackageCheckRequest,
    PackageCreateRequest,
    PackageVerifyRequest,
    RequestRefused,
    request_from_text,
    request_to_text,
)
from tether.services import package as service  # noqa: E402


def test_each_request_has_one_text_form() -> None:
    requests = [
        PackageCreateRequest(projects=("a.tether", "b.tether"), output="pkg", map_files=("m",)),
        PackageCreateRequest(projects=("a.tether",), output="pkg", download=True),
        PackageCreateRequest(projects=("a.tether",), output="pkg", analysis_sets=("WT/v2",)),
        PackageCheckRequest(projects=("a.tether",), report="r.json", download=True),
        PackageCheckRequest(projects=("a.tether",), results=("3",), figure_files=("f.svg",)),
        PackageVerifyRequest(package="pkg"),
    ]
    for request in requests:
        assert request_from_text(request_to_text(request)) == request
        assert request.PROJECT_FIELD is None  # no command writes a project


def test_create_writes_a_whole_package_that_verify_reads(tmp_path: Path) -> None:
    project = _project(tmp_path / "work")
    before = project.path.read_bytes()
    output = tmp_path / "pkg"
    created = service.run_create(
        PackageCreateRequest(projects=(str(project.path),), output=str(output))
    )
    files = [p for p in output.rglob("*") if p.is_file()]
    assert created.files == len(files) and created.size == sum(p.stat().st_size for p in files)
    verified = service.run_verify(PackageVerifyRequest(package=str(output)))
    assert verified.problems == () and verified.problem() == ""
    assert verified.manifest_sha256 == created.manifest_sha256
    assert project.path.read_bytes() == before  # the project is copied, never changed
    with pytest.raises(RequestRefused, match="written into a new folder"):
        service.run_create(PackageCreateRequest(projects=(str(project.path),), output=str(output)))


def test_create_refuses_a_package_that_is_not_complete(tmp_path: Path) -> None:
    project = _project(tmp_path / "work")
    (tmp_path / "work" / "movie.tif").unlink()
    request = PackageCreateRequest(projects=(str(project.path),), output=str(tmp_path / "pkg"))
    with pytest.raises(RequestRefused, match="missing: ") as caught:
        service.run_create(request)
    assert "tether package check gives the report" in str(caught.value)
    assert not (tmp_path / "pkg").exists()


@pytest.mark.parametrize("kind", ["project", "map file", "source", "frame file"])
def test_create_reads_a_placeholder_only_with_the_download(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, kind: str
) -> None:
    """#2204 (desk card b4-2204-create-placeholders): no byte is read and no folder is made."""
    project = _project(tmp_path / "work")
    map_file = tmp_path / "beads.map"
    map_file.write_bytes(b"a map file")
    _add_map_link(project.path, b"a map file")
    vsi, frame = _vsi(tmp_path / "vsi")
    given = {
        "projects": (str(project.path), str(vsi.path)),
        "map_files": (str(map_file),),
    }

    def entries(output: Path) -> list[dict]:
        return json.loads((output / "manifest.json").read_bytes())["entries"]

    # With no placeholder, the option changes nothing.
    service.run_create(PackageCreateRequest(**given, output=str(tmp_path / "local")))
    service.run_create(PackageCreateRequest(**given, output=str(tmp_path / "same"), download=True))
    whole = entries(tmp_path / "local")
    assert whole == entries(tmp_path / "same") and len(whole) == 6

    path, size = {
        "project": (project.path, project.path.stat().st_size),
        "map file": (map_file, len(b"a map file")),
        "source": (tmp_path / "work" / "movie.tif", len(_MOVIE)),
        "frame file": (frame, len(b"vsi header") + 6000),  # the read of a .vsi takes both
    }[kind]
    opened = _cloud(monkeypatch, path)
    output = tmp_path / "pkg"
    with pytest.raises(RequestRefused, match="nothing was written") as caught:
        service.run_create(PackageCreateRequest(**given, output=str(output)))
    assert opened == [] and not output.exists()
    (line,) = [m for m in str(caught.value).splitlines() if "  not on this disk: " in m]
    assert path.name in line and f"downloads {size} bytes" in line
    assert "give --download" in str(caught.value)

    service.run_create(PackageCreateRequest(**given, output=str(output), download=True))
    assert set(opened) == {path} and entries(output) == whole
    assert service.run_verify(PackageVerifyRequest(package=str(output))).problems == ()


def test_check_writes_its_report_and_names_a_wrong_checksum(tmp_path: Path) -> None:
    project = _project(tmp_path / "work", sha="0" * 64)
    report = tmp_path / "report.json"
    result = service.run_check(
        PackageCheckRequest(projects=(str(project.path),), report=str(report))
    )
    assert result.report == report
    assert result.problem() == "0 missing, 0 without a recorded checksum, 1 with another checksum"
    data = json.loads(report.read_text(encoding="utf-8"))
    assert data["sources_ok"] is False and len(data["wrong_checksum"]) == 1
    with pytest.raises(CommandFailed, match="could not be written"):
        service.run_check(
            PackageCheckRequest(projects=(str(project.path),), report=str(tmp_path / "no" / "r"))
        )


def test_the_report_never_replaces_a_file_that_is_not_an_earlier_report(tmp_path: Path) -> None:
    """A report path that names a project, a source or any other file is refused (#958)."""
    project = _project(tmp_path / "work")
    movie = tmp_path / "work" / "movie.tif"
    note = tmp_path / "note.json"
    note.write_text('{"format": "something else"}', encoding="utf-8")
    for target, why in (
        (project.path, "is a file that the check reads"),
        (movie, "is not a report of tether package check"),
        (note, "is not a report of tether package check"),
        (tmp_path / "work", "is not a report of tether package check"),
    ):
        before = target.read_bytes() if target.is_file() else None
        with pytest.raises(RequestRefused, match=why):
            service.run_check(
                PackageCheckRequest(projects=(str(project.path),), report=str(target))
            )
        if before is not None:
            assert target.read_bytes() == before
    report = tmp_path / "report.json"
    request = PackageCheckRequest(projects=(str(project.path),), report=str(report))
    service.run_check(request)
    first = report.read_bytes()
    assert service.run_check(request).report == report  # an earlier report is written again
    gone = tmp_path / "gone.tether"  # an input that is not there is not the report
    listed = service.run_check(PackageCheckRequest(projects=(str(gone),), report=str(report)))
    assert listed.problem().startswith("1 missing")
    data = json.loads(report.read_bytes())
    assert "gone.tether" in data["missing"][0] and data["format"] == json.loads(first)["format"]


@pytest.mark.parametrize("target", ["report", "source"])
def test_a_report_path_that_is_a_placeholder_is_not_read_without_the_download(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, target: str
) -> None:
    """An earlier report, or a source, that a provider keeps in the cloud (#1899, PR 2165)."""
    from tether.services import movie_locations  # noqa: PLC0415

    project = _project(tmp_path / "work")
    report = tmp_path / "report.json"
    request = PackageCheckRequest(projects=(str(project.path),), report=str(report))
    service.run_check(request)
    path = report if target == "report" else tmp_path / "work" / "movie.tif"
    read: list[Path] = []
    real = Path.read_bytes

    def spy(self: Path) -> bytes:
        read.append(self)
        return real(self)

    monkeypatch.setattr(Path, "read_bytes", spy)
    monkeypatch.setattr(movie_locations, "is_placeholder", lambda p: Path(p) == path)
    refused = PackageCheckRequest(projects=(str(project.path),), report=str(path))
    with pytest.raises(RequestRefused, match="a cloud provider keeps its data"):
        service.run_check(refused)
    assert path not in read
    if target == "report":
        permitted = PackageCheckRequest(
            projects=(str(project.path),), report=str(path), download=True
        )
        assert service.run_check(permitted).problem() == "" and path in read


@pytest.mark.parametrize("recorded", ["*", ""], ids=["checksum", "no-checksum"])
def test_the_report_never_replaces_an_input_that_looks_like_a_report(
    tmp_path: Path, recorded: str
) -> None:
    """A source whose text is a report, or another name of it, is still an input (#958).

    Also a source whose project records no checksum, which the package leaves out.
    """
    text = b'{"format": "tether-package-check"}\n'
    project = _project(tmp_path / "work", movie=text, sha=recorded)
    movie = tmp_path / "work" / "movie.tif"
    alias = tmp_path / "alias.json"
    try:
        os.link(movie, alias)
    except OSError:
        alias = movie  # this file system has no hard link: the source itself
    for target in (movie, alias):
        with pytest.raises(RequestRefused, match="is a file that the check reads"):
            service.run_check(
                PackageCheckRequest(projects=(str(project.path),), report=str(target))
            )
        assert target.read_bytes() == text


def test_the_report_never_replaces_a_frame_file_of_a_source_with_no_checksum(
    tmp_path: Path,
) -> None:
    """The frame files of a ``.vsi`` source that the package leaves out are inputs too."""
    import h5py  # noqa: PLC0415

    text = b'{"format": "tether-package-check"}\n'
    folder = tmp_path / "work"
    project = _project(folder)
    (folder / "Movie.vsi").write_bytes(b"vsi header")
    frame = folder / "_Movie_" / "stack1" / "frame_t.ets"
    frame.parent.mkdir(parents=True)
    frame.write_bytes(text)
    with h5py.File(project.path, "r+") as f:
        table = f["movies"]["table"][:]
        table["uri"][0], table["sha256"][0] = "Movie.vsi", ""
        f["movies"]["table"][:] = table
    with pytest.raises(RequestRefused, match="is a file that the check reads"):
        service.run_check(PackageCheckRequest(projects=(str(project.path),), report=str(frame)))
    assert frame.read_bytes() == text


def test_the_digest_of_verify_is_of_the_manifest_that_it_checks(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The manifest is read once: its check and its SHA-256 are of the same bytes (#958)."""
    project = _project(tmp_path / "work")
    out = tmp_path / "pkg"
    created = service.run_create(
        PackageCreateRequest(projects=(str(project.path),), output=str(out))
    )
    seen: list[bytes | None] = []
    real = package_module.verify_package

    def spy(package: object, **kwargs: object) -> tuple[str, ...]:
        seen.append(kwargs.get("data"))  # type: ignore[arg-type]
        (out / "manifest.json").write_text("{}", encoding="utf-8")  # a change after the read
        return real(package, **kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr(package_module, "verify_package", spy)
    result = service.run_verify(PackageVerifyRequest(package=str(out)))
    assert result.problems == () and result.manifest_sha256 == created.manifest_sha256
    assert seen and seen[0] is not None


def test_verify_refuses_a_folder_that_is_not_a_package(tmp_path: Path) -> None:
    with pytest.raises(RequestRefused, match="it has no manifest.json"):
        service.run_verify(PackageVerifyRequest(package=str(tmp_path)))
    (tmp_path / "manifest.json").write_text("not a manifest", encoding="utf-8")
    with pytest.raises(RequestRefused, match="is not a package that this Tether reads"):
        service.run_verify(PackageVerifyRequest(package=str(tmp_path)))
    (tmp_path / "manifest.json").unlink()
    (tmp_path / "manifest.json").mkdir()  # a folder in place of the file cannot be read
    with pytest.raises(CommandFailed, match="could not be read"):
        service.run_verify(PackageVerifyRequest(package=str(tmp_path)))


def test_a_map_of_no_calibration_is_refused_and_an_unreadable_project_is_listed(
    tmp_path: Path,
) -> None:
    project = _project(tmp_path / "work")
    stray = tmp_path / "stray.map"
    stray.write_bytes(b"not the map of any calibration")
    projects = (str(project.path),)
    with pytest.raises(RequestRefused, match="the map of no calibration"):
        service.run_create(
            PackageCreateRequest(
                projects=projects, output=str(tmp_path / "pkg"), map_files=(str(stray),)
            )
        )
    with pytest.raises(RequestRefused, match="the map of no calibration"):
        service.run_check(PackageCheckRequest(projects=projects, map_files=(str(stray),)))
    none = (str(tmp_path / "none.tether"),)
    with pytest.raises(RequestRefused, match="missing: none.tether: .* cannot be read"):
        service.run_create(PackageCreateRequest(projects=none, output=str(tmp_path / "pkg")))
    result = service.run_check(PackageCheckRequest(projects=none))
    assert "cannot be read" in result.check.missing[0] and result.problem().startswith("1 missing")
    assert not (tmp_path / "pkg").exists()


@pytest.mark.parametrize(
    ("error", "refused", "text"),
    [
        (FileExistsError("pkg"), RequestRefused, "written into a new folder"),
        (
            PackageError("a source changed since its project recorded it:"),
            CommandFailed,
            "not written",
        ),
        (OSError("disk full"), CommandFailed, "not written: disk full"),
    ],
)
def test_a_package_that_cannot_be_written_is_named(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, error: Exception, refused: type, text: str
) -> None:
    project = _project(tmp_path / "work")

    def stop(*args: object, **kwargs: object) -> None:
        raise error

    monkeypatch.setattr(package_module, "write_package", stop)
    request = PackageCreateRequest(projects=(str(project.path),), output=str(tmp_path / "pkg"))
    with pytest.raises(refused, match=text):
        service.run_create(request)


def test_a_package_that_cannot_be_read_fails(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def unreadable(*args: object, **kwargs: object) -> None:
        raise OSError("the disk is gone")

    (tmp_path / "manifest.json").write_text("{}", encoding="utf-8")
    monkeypatch.setattr(package_module, "verify_package", unreadable)
    with pytest.raises(CommandFailed, match="could not be read: the disk is gone"):
        service.run_verify(PackageVerifyRequest(package=str(tmp_path)))
