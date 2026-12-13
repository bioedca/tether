# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""The service commands of ``tether package``: create, check and verify (#958).

Headless; the commands read real projects and files and send nothing to a network. The
command line is tested in ``tests/test_cli_deposit.py``.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

pytest.importorskip("numpy")
pytest.importorskip("h5py")

from test_package_check import _project  # noqa: E402, PLC2701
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
        PackageCheckRequest(projects=("a.tether",), report="r.json"),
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


def test_verify_refuses_a_folder_that_is_not_a_package(tmp_path: Path) -> None:
    with pytest.raises(RequestRefused, match="is not a package that this Tether reads"):
        service.run_verify(PackageVerifyRequest(package=str(tmp_path)))
