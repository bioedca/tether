# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""The service commands of ``tether deposit`` and the publication (#958).

The order of the steps, the writer lock, the notices of #955 and what each failure leaves
behind. A stand-in client replaces the Zenodo client here: ``tests/test_cli_deposit.py`` runs
the real client on recorded answers. No test reaches a network (card D4).
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

import pytest

pytest.importorskip("h5py")

from test_deposit_zenodo import _package  # noqa: E402, PLC2701
from tether.deposit.metadata import (  # noqa: E402
    PUBLIC_METADATA_NOTICE,
    Author,
    DepositMetadata,
    write_metadata_file,  # noqa: E402
)
from tether.deposit.token_store import CredentialStoreError  # noqa: E402
from tether.deposit.zenodo import (  # noqa: E402
    DepositError,
    Draft,
    NotPublished,
    Publication,
    Reconciliation,
    RemoteDeposit,
)
from tether.project import Project, deposits, lock  # noqa: E402
from tether.project.core import Project as CoreProject  # noqa: E402
from tether.project.deposits import read_deposits, record_draft  # noqa: E402
from tether.services import CommandFailed, RequestRefused, request_from_text  # noqa: E402
from tether.services import deposit as service  # noqa: E402
from tether.services.base import request_to_text  # noqa: E402

_ID = 77


def _sha(package: Path) -> str:
    return hashlib.sha256((package / "manifest.json").read_bytes()).hexdigest()


class _Client:
    """A stand-in for the Zenodo client that records each call and checks the lock."""

    def __init__(self, site: str, project: Path, **how: Any) -> None:
        self.site = site
        self.project = project
        self.how = how
        self.calls: list[str] = []

    def _locked(self) -> bool:
        return lock.read_lock(self.project) is not None

    def _draft(self, deposit_id: int, package: Path) -> Draft:
        return Draft(self.site, deposit_id, "https://bucket", _sha(Path(package)))

    def create_draft(self, package: Path) -> Draft:
        self.calls.append(f"create locked={self._locked()}")
        return self._draft(_ID, package)

    def open_draft(self, deposit_id: int, package: Path) -> Draft:
        self.calls.append(f"open {deposit_id} locked={self._locked()}")
        return self._draft(deposit_id, package)

    def read_draft(self, deposit_id: int, package: Path) -> Draft:
        self.calls.append(f"read {deposit_id} locked={self._locked()}")
        if self.how.get("read_fails"):
            raise DepositError("Zenodo refused GET: 404")
        return self._draft(deposit_id, package)

    def set_metadata(self, draft: Draft, metadata: dict) -> None:
        self.calls.append(f"metadata {draft.deposit_id} {metadata['access_right']}")
        if self.how.get("metadata_fails"):
            raise DepositError("Zenodo refused PUT: 400")

    def read_deposit(self, deposit_id: int, *, partial: bool = False) -> RemoteDeposit:
        self.calls.append(f"read_deposit {deposit_id}")
        if self.how.get("read_fails"):
            raise DepositError("Zenodo refused GET: 404")
        access = self.how.get("access", "open")
        published = self.how.get("published", False)
        state = "done" if published else "inprogress"
        shown = {"access_right": access}
        error = self.how.get("files_error", "") if partial else ""
        return RemoteDeposit(self.site, deposit_id, state, published, shown, (), "", error)

    def _state(self, deposit_id: int) -> Reconciliation:
        missing = ("a.tif",) if self.how.get("not_whole") else ()
        return Reconciliation(deposit_id, ("manifest.json",), (), missing, ())

    def upload(
        self, draft: Draft, package: Path, *, cancel: Any = None, progress: Any = None
    ) -> Reconciliation:
        self.calls.append(f"upload {draft.deposit_id} locked={self._locked()}")
        if "upload_error" in self.how:
            raise self.how["upload_error"]
        for sent in (1, 2):  # the client asks the token between the blocks it reads and sends
            cancel.raise_if_cancelled()
            if progress is not None:
                progress(sent, 2)
        return self._state(draft.deposit_id)

    def reconcile(self, draft: Draft, package: Path) -> Reconciliation:
        self.calls.append(f"reconcile {draft.deposit_id} locked={self._locked()}")
        return self._state(draft.deposit_id)

    def publish(
        self,
        deposit_id: int,
        package: Path,
        *,
        manifest_sha256: str | None = None,
        cancel: Any = None,
        confirm: Any = None,
    ) -> Publication:
        assert manifest_sha256 == _sha(Path(package))  # the manifest that the service checked
        cancel.raise_if_cancelled()  # the check of the files
        if "before_request" in self.how:
            self.how["before_request"]()
        confirm()
        self.calls.append(f"publish {deposit_id} locked={self._locked()}")
        if "publish_error" in self.how:
            raise self.how["publish_error"]
        return self.read_publication(deposit_id, _sha(Path(package)))

    def check_publication(self, deposit_id: int, package: Path) -> Reconciliation:
        self.calls.append(f"check_publication {deposit_id} locked={self._locked()}")
        if "check_error" in self.how:
            raise self.how["check_error"]
        return self._state(deposit_id)

    def read_publication(self, deposit_id: int, manifest_sha256: str = "") -> Publication:
        return Publication(
            self.site, deposit_id, deposit_id, f"10.5072/zenodo.{deposit_id}",
            "10.5072/zenodo.1", f"https://sandbox.zenodo.org/records/{deposit_id}", "1",
            manifest_sha256, "2026-12-13T00:00:00+00:00", "A test package", ("Tester, A.",),
            self.how.get("date", "2026-12-13"),
        )  # fmt: skip


@pytest.fixture
def setup(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    package = _package(tmp_path)
    project = Path(Project.create(tmp_path / "p.tether").path)
    clients: list[_Client] = []
    how: dict[str, Any] = {}

    def make(site: str) -> _Client:
        client = _Client(site, project, **how)
        clients.append(client)
        return client

    monkeypatch.setattr(service, "_client", make)
    return project, package, clients, how


def _metadata(tmp_path: Path, **change: object) -> str:
    fields: dict[str, object] = {
        "title": "A test package",
        "description": "A package of the tests.",
        "authors": (Author("Tester, A."),),
        "licence": "cc-by-4.0",
    }
    fields.update(change)
    return str(write_metadata_file(DepositMetadata(**fields), tmp_path / "metadata.json"))


def _with_draft(project: Path, package: Path, deposit_id: int = _ID) -> None:
    held = Project.open(project)
    held.acquire_lock()
    try:
        record_draft(held, Draft("sandbox", deposit_id, "https://bucket", _sha(package)))
    finally:
        held.release_lock()


def test_each_request_has_one_text_form() -> None:
    requests = [
        service.DepositDraftRequest(project="p.tether", package="pkg", metadata="m.json"),
        service.DepositUploadRequest(project="p.tether", package="pkg", deposit_id=5),
        service.DepositReconcileRequest(project="p.tether", package="pkg", sandbox=True),
        service.DepositStatusRequest(project="p.tether"),
    ]
    for request in requests:
        assert request_from_text(request_to_text(request)) == request
        assert "token" not in request_to_text(request)
    assert requests[0].writes_project() and not requests[2].writes_project()


def test_draft_records_the_draft_under_the_lock_before_its_metadata(setup, tmp_path) -> None:
    project, package, clients, how = setup
    meta = _metadata(tmp_path, access="restricted", access_conditions="Ask the lab.")
    request = service.DepositDraftRequest(
        project=str(project), package=str(package), metadata=meta, sandbox=True
    )
    result = service.run_draft(request)
    assert (result.site, result.deposit_id, result.made) == ("sandbox", _ID, True)
    assert result.notices == (PUBLIC_METADATA_NOTICE,)
    assert clients[0].calls == ["create locked=True", f"metadata {_ID} restricted"]
    assert lock.read_lock(project) is None  # released
    # A second run continues the draft that the project holds for the package.
    again = service.run_draft(request)
    assert not again.made and clients[1].calls[0] == f"open {_ID} locked=True"
    assert len(read_deposits(project)) == 1


def test_a_draft_command_continues_the_draft_that_another_made_before_its_lock(
    setup, tmp_path, monkeypatch
) -> None:
    """#2006: the choice of the draft is made under the lock, so one package gets one draft."""
    project, package, clients, how = setup
    request = service.DepositDraftRequest(
        project=str(project), package=str(package), metadata=_metadata(tmp_path), sandbox=True
    )
    real, others = lock.acquire, []

    def acquire(*args: Any, **kwargs: Any) -> Any:
        if not others:  # the other command runs whole just before this one takes the lock
            others.append(None)
            others.append(service.run_draft(request))
        return real(*args, **kwargs)

    monkeypatch.setattr(lock, "acquire", acquire)
    result = service.run_draft(request)
    assert others[1].made and not result.made
    calls = [call for client in clients for call in client.calls]
    assert calls.count("create locked=True") == 1 and len(read_deposits(project)) == 1
    assert lock.read_lock(project) is None


def test_a_published_draft_is_refused_unsent(setup, tmp_path) -> None:
    project, package, clients, how = setup
    _with_draft(project, package)
    service.publish(str(project), str(package), _ID, sandbox=True)
    given = {"project": str(project), "package": str(package), "metadata": _metadata(tmp_path)}
    with pytest.raises(RequestRefused, match="is published"):
        service.run_draft(service.DepositDraftRequest(**given, deposit_id=_ID, sandbox=True))
    assert clients[1].calls == [] and lock.read_lock(project) is None


def test_a_refused_metadata_leaves_the_draft_recorded(setup, tmp_path) -> None:
    project, package, clients, how = setup
    how["metadata_fails"] = True
    request = service.DepositDraftRequest(
        project=str(project), package=str(package), metadata=_metadata(tmp_path), sandbox=True
    )
    with pytest.raises(CommandFailed, match="recorded in the project, but its metadata was not"):
        service.run_draft(request)
    (row,) = read_deposits(project)
    assert row.deposit_id == _ID and row.is_draft


def test_upload_holds_the_lock_and_refreshes_it(setup, monkeypatch) -> None:
    project, package, clients, how = setup
    _with_draft(project, package)
    how["access"] = "embargoed"
    refreshed: list[int] = []
    real = CoreProject.refresh_lock

    def count(self: CoreProject) -> Any:
        refreshed.append(1)
        return real(self)

    monkeypatch.setattr(CoreProject, "refresh_lock", count)
    monkeypatch.setattr(service, "_REFRESH_S", 0.0)
    seen: list[tuple[int, int]] = []
    request = service.DepositUploadRequest(project=str(project), package=str(package), sandbox=True)
    result = service.run_upload(request, progress=lambda s, t: seen.append((s, t)))
    assert result.notices == (PUBLIC_METADATA_NOTICE,) and not result.problem()
    assert clients[0].calls == [
        f"read_deposit {_ID}",
        f"open {_ID} locked=True",
        f"upload {_ID} locked=True",
    ]
    assert seen == [(1, 2), (2, 2)] and len(refreshed) == 2  # one for each block asked
    assert lock.read_lock(project) is None


def test_an_upload_or_publication_waits_for_no_other_writer(setup) -> None:
    """A lock that another writer holds is refused before any request is sent."""
    project, package, clients, how = setup
    _with_draft(project, package)
    other = lock.LockIdentity(host="another-computer", user="someone", pid=1)
    lock.acquire(project, identity=other)
    try:
        request = service.DepositUploadRequest(
            project=str(project), package=str(package), sandbox=True
        )
        with pytest.raises(CommandFailed, match="cannot take the lock"):
            service.run_upload(request)
        with pytest.raises(CommandFailed, match="cannot take the lock"):
            service.publish(str(project), str(package), _ID, sandbox=True)
    finally:
        lock.steal_lock(project, identity=lock.local_identity())
        lock.release(project, lock.read_lock(project))
    assert all(c.calls == [] for c in clients)


def test_reconcile_reads_with_no_lock_and_names_a_draft_that_is_not_whole(setup) -> None:
    project, package, clients, how = setup
    _with_draft(project, package)
    how["not_whole"] = True
    request = service.DepositReconcileRequest(
        project=str(project), package=str(package), sandbox=True
    )
    result = service.run_reconcile(request)
    assert result.problem() == (
        "the draft is not whole: 0 not complete, 1 missing, 0 not in the package"
    )
    assert clients[0].calls == [f"read {_ID} locked=False", f"reconcile {_ID} locked=False"]


def test_a_draft_of_the_project_is_needed_on_its_site(setup) -> None:
    project, package, clients, how = setup
    request = service.DepositUploadRequest(project=str(project), package=str(package), sandbox=True)
    with pytest.raises(RequestRefused, match="holds no draft of this package on the sandbox"):
        service.run_upload(request)
    _with_draft(project, package)
    production = service.DepositUploadRequest(project=str(project), package=str(package))
    with pytest.raises(RequestRefused, match="on the production site"):
        service.run_upload(production)
    with pytest.raises(RequestRefused, match="is not a package"):
        service.publish(str(project), str(project.parent), _ID, sandbox=True)
    assert clients == []


def test_a_publication_that_is_not_confirmed_is_never_sent_again(setup) -> None:
    project, package, clients, how = setup
    _with_draft(project, package)
    how["publish_error"] = NotPublished("The answer was lost.")
    with pytest.raises(CommandFailed) as caught:
        service.publish(str(project), str(package), _ID, sandbox=True)
    text = str(caught.value)
    assert text.splitlines()[-1].startswith("  tether deposit status ")
    assert "Do not publish it again before that" in text
    assert read_deposits(project)[0].is_draft
    how["publish_error"] = DepositError("Deposit 77 is not published: it is not complete.")
    with pytest.raises(CommandFailed, match="nothing was published"):
        service.publish(str(project), str(package), _ID, sandbox=True)
    assert [c.calls for c in clients] == [[f"publish {_ID} locked=True"]] * 2


def test_a_publication_is_stored_with_its_citation_data(setup) -> None:
    project, package, clients, how = setup
    _with_draft(project, package)
    result = service.publish(str(project), str(package), _ID, sandbox=True)
    assert result.site == "sandbox" and result.record.state == "published"
    assert result.record.publication_date == "2026-12-13"
    with pytest.raises(RequestRefused, match="is published"):
        service.publish(str(project), str(package), _ID, sandbox=True)


def test_a_publication_the_project_cannot_store_is_named_with_its_doi(setup) -> None:
    project, package, clients, how = setup
    _with_draft(project, package)
    how["date"] = ""  # a record with no publication date cannot be stored
    with pytest.raises(CommandFailed) as caught:
        service.publish(str(project), str(package), _ID, sandbox=True)
    text = str(caught.value)
    assert f"Zenodo published deposit {_ID} on the sandbox site (10.5072/zenodo.{_ID})" in text
    assert "tether deposit status" in text and read_deposits(project)[0].is_draft


def test_status_names_a_deposit_it_cannot_read_and_reads_the_others(setup) -> None:
    project, package, clients, how = setup
    _with_draft(project, package)
    _with_draft(project, package, 78)
    how["read_fails"] = True
    result = service.run_status(service.DepositStatusRequest(project=str(project), sandbox=True))
    assert [s.record.deposit_id for s in result.deposits] == [_ID, 78]
    assert all("404" in s.error for s in result.deposits)
    assert result.problem() == "2 deposit(s) could not be read or stored"
    empty = service.run_status(service.DepositStatusRequest(project=str(project)))
    assert empty.deposits == () and not empty.problem() and len(clients) == 1


def test_status_names_the_file_list_that_it_cannot_read(setup) -> None:
    """#2006: a draft and a published record keep what the deposit read gave."""
    project, package, clients, how = setup
    _with_draft(project, package)
    how["files_error"] = "HTTP 503"
    request = service.DepositStatusRequest(project=str(project), package=str(package), sandbox=True)
    (state,) = service.run_status(request).deposits
    assert state.error == "the list of its files could not be read: HTTP 503"
    assert state.remote is not None and state.remote.state == "inprogress"
    how["published"] = True
    (state,) = service.run_status(request).deposits
    assert state.error == (
        "Zenodo shows the deposit as published, but it was not stored: "
        "the list of its files could not be read: HTTP 503"
    )
    assert clients[-1].calls == [f"read_deposit {_ID}"]  # no compare and no store
    assert read_deposits(project)[0].is_draft


@pytest.mark.parametrize(
    ("project", "package", "line"),
    [
        ("p.tether", "pkg", "p.tether --package pkg --sandbox"),
        ("-p.tether", "-pkg", "--package=-pkg --sandbox -- -p.tether"),
    ],
)
def test_a_printed_command_takes_a_path_that_starts_with_a_hyphen(project, package, line) -> None:
    """argparse reads such a path as an option, whatever the quotes (as #1882)."""
    options = {"--package": package}
    command = service.command_line("status", project, options=options, sandbox=True)
    assert command == f"tether deposit status {line}"


def test_each_result_has_a_report_form(setup, tmp_path) -> None:
    project, package, clients, how = setup
    draft = service.run_draft(
        service.DepositDraftRequest(
            project=str(project), package=str(package), metadata=_metadata(tmp_path), sandbox=True
        )
    )
    assert draft.to_dict() == {
        "site": "sandbox",
        "deposit_id": _ID,
        "manifest_sha256": _sha(package),
        "made": True,
        "notices": [],
    }
    upload = service.run_upload(
        service.DepositUploadRequest(project=str(project), package=str(package), sandbox=True)
    )
    assert upload.to_dict()["reconciliation"]["whole"] is True
    published = service.publish(str(project), str(package), _ID, sandbox=True).to_dict()
    assert published["record"]["state"] == "published"
    assert published["record"]["publication"] is False  # a sandbox record is never one
    assert published["publication"]["doi"] == f"10.5072/zenodo.{_ID}"
    for report in (draft.to_dict(), upload.to_dict(), published):
        json.dumps(report)  # each report is JSON as it is


def test_a_draft_continues_by_its_id_and_a_bad_metadata_file_sends_nothing(setup, tmp_path) -> None:
    project, package, clients, how = setup
    _with_draft(project, package)
    request = service.DepositDraftRequest(
        project=str(project),
        package=str(package),
        metadata=_metadata(tmp_path),
        deposit_id=_ID,
        sandbox=True,
    )
    assert not service.run_draft(request).made
    assert clients[0].calls[0] == f"open {_ID} locked=True"
    broken = tmp_path / "broken.json"
    broken.write_text("{", encoding="utf-8")
    with pytest.raises(RequestRefused, match="cannot read the metadata file"):
        service.run_draft(
            service.DepositDraftRequest(
                project=str(project), package=str(package), metadata=str(broken), sandbox=True
            )
        )
    assert len(clients) == 1


def test_a_draft_that_the_project_cannot_record_is_named(setup, tmp_path, monkeypatch) -> None:
    project, package, clients, how = setup

    def refuse(*args: Any, **kwargs: Any) -> None:
        raise OSError("disk full")

    monkeypatch.setattr(deposits, "record_draft", refuse)
    request = service.DepositDraftRequest(
        project=str(project), package=str(package), metadata=_metadata(tmp_path), sandbox=True
    )
    with pytest.raises(CommandFailed, match=f"Zenodo holds the draft {_ID} on the sandbox site"):
        service.run_draft(request)
    assert clients[0].calls == ["create locked=True"]  # no metadata for an unrecorded draft
    assert lock.read_lock(project) is None


def test_a_project_or_store_that_cannot_be_read_is_named(setup, tmp_path, monkeypatch) -> None:
    project, package, clients, how = setup
    missing = service.DepositStatusRequest(project=str(tmp_path / "none.tether"))
    with pytest.raises(RequestRefused, match="cannot open"):
        service.run_status(missing)

    def unreadable(path: Any) -> None:
        raise ValueError("the table is damaged")

    monkeypatch.setattr(deposits, "read_deposits", unreadable)
    with pytest.raises(RequestRefused, match="cannot read the deposits of"):
        service.run_status(service.DepositStatusRequest(project=str(project)))
    monkeypatch.undo()

    def locked_store(site: str) -> None:
        raise CredentialStoreError("the credential store is locked")

    _with_draft(project, package)
    monkeypatch.setattr(service, "_client", locked_store)
    request = service.DepositReconcileRequest(
        project=str(project), package=str(package), sandbox=True
    )
    with pytest.raises(CommandFailed, match="the credential store is locked"):
        service.run_reconcile(request)


def test_a_lock_that_cannot_be_taken_is_named(setup, monkeypatch) -> None:
    project, package, clients, how = setup
    _with_draft(project, package)
    request = service.DepositUploadRequest(project=str(project), package=str(package), sandbox=True)
    held = lock.acquire(project, identity=lock.local_identity())
    try:
        with pytest.raises(CommandFailed, match="carries this process's identity"):
            service.run_upload(request)
    finally:
        lock.release(project, held)

    def broken(*args: Any, **kwargs: Any) -> None:
        raise OSError("the lock file cannot be written")

    monkeypatch.setattr(lock, "acquire", broken)
    with pytest.raises(CommandFailed, match="cannot take the lock of"):
        service.run_upload(request)
    assert [c.calls for c in clients] == [[], []]  # no request without the lock


@pytest.mark.parametrize(
    "error", [DepositError("Zenodo refused PUT: 500"), OSError("the file cannot be read")]
)
def test_an_upload_that_stops_is_a_failure_and_releases_the_lock(setup, error) -> None:
    project, package, clients, how = setup
    _with_draft(project, package)
    how["upload_error"] = error
    request = service.DepositUploadRequest(project=str(project), package=str(package), sandbox=True)
    with pytest.raises(CommandFailed, match=str(error)):
        service.run_upload(request)
    assert lock.read_lock(project) is None
    assert read_deposits(project)[0].is_draft


def test_a_draft_that_cannot_be_read_is_a_failure(setup) -> None:
    project, package, clients, how = setup
    _with_draft(project, package)
    how["read_fails"] = True
    request = service.DepositReconcileRequest(
        project=str(project), package=str(package), sandbox=True
    )
    with pytest.raises(CommandFailed, match="404"):
        service.run_reconcile(request)


def test_status_names_a_publication_it_cannot_store(setup) -> None:
    project, package, clients, how = setup
    _with_draft(project, package)
    how.update(published=True, date="")  # a record with no publication date cannot be stored
    request = service.DepositStatusRequest(project=str(project), package=str(package), sandbox=True)
    result = service.run_status(request)
    (state,) = result.deposits
    assert state.error.startswith("Zenodo shows the deposit as published, but it was not stored")
    assert not state.stored and read_deposits(project)[0].is_draft
    assert result.problem() == "1 deposit(s) could not be read or stored"


def test_a_publication_stops_when_another_writer_takes_the_lock(setup, monkeypatch) -> None:
    """The lock is checked just before the publish request: a stolen lock sends nothing."""
    project, package, clients, how = setup
    _with_draft(project, package)
    other = lock.LockIdentity(host="another-computer", user="someone", pid=1)

    def steal() -> None:  # another writer takes the lock while the files are checked
        lock.steal_lock(project, identity=other)

    how["before_request"] = steal
    try:
        with pytest.raises(CommandFailed, match="nothing was published: the lock of"):
            service.publish(str(project), str(package), _ID, sandbox=True)
    finally:
        lock.steal_lock(project, identity=lock.local_identity())
        lock.release(project, lock.read_lock(project))
    assert clients[0].calls == []  # no publish request
    assert read_deposits(project)[0].is_draft


def test_a_publication_refreshes_the_lock_while_the_files_are_checked(setup, monkeypatch) -> None:
    project, package, clients, how = setup
    _with_draft(project, package)
    refreshed: list[int] = []
    real = CoreProject.refresh_lock

    def count(self: CoreProject) -> Any:
        refreshed.append(1)
        return real(self)

    monkeypatch.setattr(CoreProject, "refresh_lock", count)
    monkeypatch.setattr(service, "_REFRESH_S", 0.0)
    service.publish(str(project), str(package), _ID, sandbox=True)
    assert len(refreshed) == 1 and clients[0].calls == [f"publish {_ID} locked=True"]


def test_status_stores_a_publication_only_with_its_package(setup, tmp_path) -> None:
    project, package, clients, how = setup
    _with_draft(project, package)
    how["published"] = True
    alone = service.run_status(service.DepositStatusRequest(project=str(project), sandbox=True))
    (state,) = alone.deposits
    assert "give the package of the deposit with --package" in state.error
    assert not state.stored and read_deposits(project)[0].is_draft
    other = _package(tmp_path / "other")
    manifest = other / "manifest.json"  # another manifest: another package
    manifest.write_text(manifest.read_text().replace("05:00:00", "06:00:00"), newline="\n")
    wrong = service.run_status(
        service.DepositStatusRequest(project=str(project), package=str(other), sandbox=True)
    )
    assert "is not the package that the project records for it" in wrong.deposits[0].error
    how["not_whole"] = True
    changed = service.run_status(
        service.DepositStatusRequest(project=str(project), package=str(package), sandbox=True)
    )
    assert "the record does not hold the files of" in changed.deposits[0].error
    assert "0 not complete, 1 missing" in changed.deposits[0].error
    assert read_deposits(project)[0].is_draft
    how["not_whole"] = False
    how["check_error"] = DepositError("Zenodo refused GET: 503")
    unread = service.run_status(
        service.DepositStatusRequest(project=str(project), package=str(package), sandbox=True)
    )
    assert unread.deposits[0].error.endswith("not stored: Zenodo refused GET: 503")
    assert read_deposits(project)[0].is_draft
    del how["check_error"]
    stored = service.run_status(
        service.DepositStatusRequest(project=str(project), package=str(package), sandbox=True)
    )
    assert stored.deposits[0].stored and stored.deposits[0].record.state == "published"
    assert clients[-1].calls == [f"read_deposit {_ID}", f"check_publication {_ID} locked=False"]
