# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""The deposit records of a project: ``/deposits/table`` (#957, ADR-0166).

The acceptance criteria of #957, one test or more each:

* the record is additive data in a new table of schema version 6, and an older store takes it
  on its first deposit, after a backup (the golden schema is checked in ``test_schema.py``);
* a draft is stored as a draft with its deposit id, so a later run can continue it;
* a project holds more than one record, and a later version does not replace an earlier one;
* a sandbox deposit is marked as such and is never shown as a publication;
* ``tether status`` shows the deposit state (in ``tests/test_cli_status.py``);
* the citation text of the data set can be read from the record.

And from #1996: a write that started under one lock session stores nothing when that session
ended before the replace. From #2482: an approval that another thread records beside a write stays.

Headless, and no test reaches the network: the drafts and publications are the dataclasses
of the Zenodo client, made by hand. Each test reads the project file back.
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import threading
import time
from pathlib import Path

import pytest

h5py = pytest.importorskip("h5py")

from tether.deposit.zenodo import Draft, Publication  # noqa: E402
from tether.io.schema import (  # noqa: E402
    DEPOSITS_DTYPE,
    DEPOSITS_SINCE,
    SCHEMA_VERSION,
    assert_is_compatible_project,
    read_schema_version,
)
from tether.project import (  # noqa: E402
    Project,
    _guarded_publish,
    approvals,
    correction_states,
    lock,
)
from tether.project import deposits as dp  # noqa: E402

MANIFEST = hashlib.sha256(b"manifest one").hexdigest()
OTHER = hashlib.sha256(b"manifest two").hexdigest()
AUTHORS = ("Doe, Jane", "Roe, Richard")
TITLE = "smFRET of the riboswitch, condition A"


def _draft(deposit_id: int = 101, *, site: str = "production", sha: str = MANIFEST) -> Draft:
    return Draft(site=site, deposit_id=deposit_id, bucket="https://bucket/x", manifest_sha256=sha)


def _publication(
    deposit_id: int = 101,
    *,
    site: str = "production",
    sha: str = MANIFEST,
    version: str = "1.0",
) -> Publication:
    prefix = "10.5072" if site == "sandbox" else "10.5281"
    host = "sandbox.zenodo.org" if site == "sandbox" else "zenodo.org"
    return Publication(
        site=site,
        deposit_id=deposit_id,
        record_id=deposit_id,
        doi=f"{prefix}/zenodo.{deposit_id}",
        concept_doi=f"{prefix}/zenodo.100",
        record_url=f"https://{host}/records/{deposit_id}",
        version=version,
        manifest_sha256=sha,
        checked_utc="2026-12-12T10:00:00+00:00",
    )


@pytest.fixture
def project(tmp_path: Path) -> Project:
    proj = Project.create(tmp_path / "p.tether")
    proj.acquire_lock()
    yield proj
    proj.release_lock()


def _publish(project: Project, deposit_id: int = 101, **kwargs: object) -> dp.DepositRecord:
    return dp.record_publication(
        project,
        _publication(deposit_id, **kwargs),
        title=TITLE,
        creators=AUTHORS,
        publication_date="2026-12-12",
    )


class ApprovalBeside:
    """Another thread that records one approval while a staged write of ``project`` runs (#2482).

    ``project`` holds the writer lock. Each wait has a limit, so no failure hangs the test.
    """

    def __init__(self, project: Project, monkeypatch: pytest.MonkeyPatch) -> None:
        report = project.path.with_name("map.json")
        report.write_text("{}", encoding="utf-8")
        self._path = project.path
        self._waits = threading.Event()  # the approval found the transition lock taken
        self._thread = threading.Thread(
            target=approvals.record_approval,
            args=(project,),
            kwargs={
                "step": "map.accept",
                "subject": "map-0",
                "by": "person",
                "actor": "B",
                "report": report,
            },
            daemon=True,
        )
        transition_lock = correction_states._transition_lock

        def look_first(path: Path) -> object:
            lock = transition_lock(path)
            if threading.current_thread() is self._thread:
                if lock.acquire(blocking=False):
                    lock.release()
                else:
                    self._waits.set()
            return lock

        monkeypatch.setattr(correction_states, "_transition_lock", look_first)

    def record(self) -> None:
        """Start it in the middle of the write, until it waits for the write or has returned."""
        self._thread.start()
        deadline = time.monotonic() + 30
        while self._thread.is_alive() and time.monotonic() < deadline:
            if self._waits.wait(0.01):
                break

    def assert_kept(self) -> None:
        """The approval waited for the write, and the project that it published holds it."""
        self._thread.join(timeout=30)
        assert not self._thread.is_alive()
        assert [a.subject for a in approvals.read_approvals(self._path)] == ["map-0"]
        assert self._waits.is_set()


# --- the table ------------------------------------------------------------------------------


def test_a_new_project_has_the_table_and_no_deposit(tmp_path: Path) -> None:
    path = Project.create(tmp_path / "n.tether").path
    assert read_schema_version(path) == SCHEMA_VERSION == DEPOSITS_SINCE == 6
    with h5py.File(path, "r") as f:
        assert f["deposits"]["table"].dtype == DEPOSITS_DTYPE
        assert f["deposits"]["table"].shape == (0,)
    assert dp.read_deposits(path) == ()


def test_an_older_store_gains_the_table_on_its_first_deposit_after_a_backup(
    tmp_path: Path,
) -> None:
    proj = Project.create(tmp_path / "old.tether")
    with h5py.File(proj.path, "r+") as f:  # as a Tether of schema version 5 wrote it
        del f["deposits"]
        f.attrs["schema_version"] = 5
    assert assert_is_compatible_project(proj.path) == 5  # a complete project without it
    assert dp.read_deposits(proj.path) == ()  # reading writes nothing
    original = proj.path.read_bytes()
    with proj.write_lock():
        dp.record_draft(proj, _draft())
    assert (tmp_path / "old.v5-backup.tether").read_bytes() == original
    assert read_schema_version(proj.path) == 6
    assert [r.deposit_id for r in dp.read_deposits(proj.path)] == [101]


# --- a draft ----------------------------------------------------------------------------------


def test_a_draft_is_stored_with_its_deposit_id_for_a_later_run(project: Project) -> None:
    stored = dp.record_draft(project, _draft())
    (record,) = dp.read_deposits(project.path)
    assert record == stored
    assert (record.deposit_id, record.site, record.state) == (101, "production", "draft")
    assert record.manifest_sha256 == MANIFEST
    assert record.is_draft and not record.is_publication
    assert (record.doi, record.title, record.creators, record.published_utc) == ("", "", (), "")
    assert record.created_utc.endswith("Z") and record.app_version
    assert dp.find_deposit(project.path, 101, site="production") == record
    assert dp.find_deposit(project.path, 101, site="sandbox") is None


def test_storing_the_same_draft_again_changes_nothing(project: Project) -> None:
    first = dp.record_draft(project, _draft())
    assert dp.record_draft(project, _draft()) == first
    assert dp.read_deposits(project.path) == (first,)


def test_a_draft_bound_to_another_manifest_is_refused(project: Project) -> None:
    dp.record_draft(project, _draft())
    with pytest.raises(dp.DepositRecordError, match="bound to another package"):
        dp.record_draft(project, _draft(sha=OTHER))
    assert [r.manifest_sha256 for r in dp.read_deposits(project.path)] == [MANIFEST]


def test_a_write_needs_the_writer_lock(tmp_path: Path) -> None:
    proj = Project.create(tmp_path / "l.tether")
    other = Project.open(proj.path, identity=lock.LockIdentity("elsewhere", "other", 1))
    other.acquire_lock()
    try:
        with pytest.raises(lock.LockedError):
            dp.record_draft(proj, _draft())
    finally:
        other.release_lock()
    assert dp.read_deposits(proj.path) == ()


@pytest.mark.parametrize("at_call", [1, 2, 3, 4, 5])
def test_a_write_that_another_writer_overtakes_is_never_reported_as_stored(
    project: Project, monkeypatch: pytest.MonkeyPatch, at_call: int
) -> None:
    # Another writer replaces the project file during the write, as a guarded publish does
    # (review of PR 1991). The write then either fails, or the project file that stands
    # after it holds the row: it never reports a row that the project does not hold.
    dp.record_draft(project, _draft(101))
    path = project.path
    check = project._assert_writable
    calls: list[int] = []

    def overtaken() -> None:
        calls.append(1)
        if len(calls) == at_call:
            other = path.with_name("other-writer.tether")
            shutil.copy2(path, other)
            os.replace(other, path)
        check()

    monkeypatch.setattr(project, "_assert_writable", overtaken)
    try:
        stored = dp.record_draft(project, _draft(102))
    except lock.LockError:
        assert [r.deposit_id for r in dp.read_deposits(path)] == [101]
    else:
        assert [r.deposit_id for r in dp.read_deposits(path)] == [101, 102]
        assert dp.find_deposit(path, 102, site="production") == stored


def _end_the_session(path: Path) -> None:
    """Another process takes the lock and releases it: no ``.lock`` stays (#1996)."""
    other = Project.open(path, identity=lock.LockIdentity("elsewhere", "other", 1))
    other.steal_lock()
    assert other.release_lock()
    assert not lock.lock_path(path).exists()


@pytest.mark.parametrize("session", ["retained", "context"])
@pytest.mark.parametrize("store", ["draft", "publication"])
def test_a_write_whose_lock_was_taken_and_released_meanwhile_stores_nothing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, store: str, session: str
) -> None:
    # The project then has no lock and is the same file, so neither the identity check of
    # the writer nor the check of the file refuses the write: only its session does (#1996).
    proj = Project.create(tmp_path / "s.tether")
    before = proj.path.read_bytes()
    copy = _guarded_publish.copy2

    def copy_then_lose_the_lock(source: Path, target: Path) -> object:
        copied = copy(source, target)
        _end_the_session(proj.path)
        return copied

    def write() -> None:
        monkeypatch.setattr(_guarded_publish, "copy2", copy_then_lose_the_lock)
        with pytest.raises(lock.LockedError):
            dp.record_draft(proj, _draft()) if store == "draft" else _publish(proj)

    if session == "context":
        with proj.write_lock():
            write()
    else:
        proj.acquire_lock()
        write()
        assert not proj.release_lock()  # the session ended with the lock
    assert proj.path.read_bytes() == before
    assert not [p for p in tmp_path.iterdir() if p.suffix == ".tmp"]  # no staged copy stays


def test_a_write_after_the_session_ended_stores_nothing(project: Project) -> None:
    _end_the_session(project.path)
    with pytest.raises(lock.LockedError):
        dp.record_draft(project, _draft())
    assert dp.read_deposits(project.path) == ()


def test_a_write_with_no_lock_is_refused(tmp_path: Path) -> None:
    proj = Project.create(tmp_path / "n.tether")
    with pytest.raises(lock.LockedError):
        dp.record_draft(proj, _draft())
    assert dp.read_deposits(proj.path) == ()


def test_a_heartbeat_of_the_session_during_a_write_is_no_loss(
    project: Project, monkeypatch: pytest.MonkeyPatch
) -> None:
    copy = _guarded_publish.copy2

    def copy_then_refresh(source: Path, target: Path) -> object:
        copied = copy(source, target)
        project.refresh_lock()
        return copied

    monkeypatch.setattr(_guarded_publish, "copy2", copy_then_refresh)
    stored = dp.record_draft(project, _draft())
    assert dp.read_deposits(project.path) == (stored,)


# --- a publication ----------------------------------------------------------------------------


def test_a_publication_turns_the_draft_row_into_a_published_record(project: Project) -> None:
    draft = dp.record_draft(project, _draft())
    published = _publish(project)
    (record,) = dp.read_deposits(project.path)
    assert record == published
    assert record.state == "published" and record.is_publication
    assert record.created_utc == draft.created_utc  # the time of the draft stays
    assert record.published_utc.endswith("Z")
    assert record.doi == "10.5281/zenodo.101"
    assert record.concept_doi == "10.5281/zenodo.100"
    assert record.record_version == "1.0"
    assert record.record_url == "https://zenodo.org/records/101"
    assert record.manifest_sha256 == MANIFEST
    assert (record.title, record.creators, record.publication_date) == (
        TITLE,
        AUTHORS,
        "2026-12-12",
    )
    with h5py.File(project.path, "r") as f:  # the names are a JSON list in the file
        assert json.loads(f["deposits"]["table"][0]["creators"]) == list(AUTHORS)


def test_a_publication_with_no_draft_row_is_stored_too(project: Project) -> None:
    record = _publish(project)
    assert record.created_utc == record.published_utc
    assert dp.read_deposits(project.path) == (record,)


def test_a_publication_needs_the_date_that_the_record_published(project: Project) -> None:
    # The date is what the record published (ADR-0166): the date of the call never stands
    # in, because a later read of a record can be on another day (review of PR 1991).
    with pytest.raises(TypeError, match="publication_date"):
        dp.record_publication(project, _publication(), title=TITLE, creators=AUTHORS)  # type: ignore[call-arg]
    with pytest.raises(dp.DepositRecordError, match="YYYY-MM-DD"):
        dp.record_publication(
            project, _publication(), title=TITLE, creators=AUTHORS, publication_date=""
        )
    assert dp.read_deposits(project.path) == ()


def test_a_published_record_never_changes(project: Project) -> None:
    first = _publish(project)
    assert _publish(project) == first  # the same values: nothing changes
    with pytest.raises(dp.DepositRecordError, match="never changes"):
        _publish(project, version="2.0")
    with pytest.raises(dp.DepositRecordError, match="never changes"):
        dp.record_publication(
            project, _publication(), title=TITLE, creators=AUTHORS, publication_date="2027-01-01"
        )
    with pytest.raises(dp.DepositRecordError, match="is published; it is not a draft"):
        dp.record_draft(project, _draft())
    with pytest.raises(dp.DepositRecordError, match="bound to another package"):
        _publish(project, sha=OTHER)
    assert dp.read_deposits(project.path) == (first,)


def test_a_later_version_is_a_new_record_and_the_earlier_one_stays(project: Project) -> None:
    first = _publish(project, 101)
    dp.record_draft(project, _draft(102, sha=OTHER))
    second = _publish(project, 102, sha=OTHER, version="2.0")
    records = dp.read_deposits(project.path)
    assert records == (first, second)
    assert [r.record_version for r in records] == ["1.0", "2.0"]
    assert {r.concept_doi for r in records} == {"10.5281/zenodo.100"}


@pytest.mark.parametrize(
    ("change", "message"),
    [
        ({"site": "staging"}, "site must be one of"),
        ({"deposit_id": 0}, "positive integer"),
        ({"deposit_id": True}, "positive integer"),
        ({"manifest_sha256": "ABC"}, "64 lowercase hexadecimal"),
    ],
)
def test_a_draft_with_a_bad_value_is_refused(
    project: Project, change: dict[str, object], message: str
) -> None:
    values = {"site": "production", "deposit_id": 7, "manifest_sha256": MANIFEST} | change
    draft = Draft(bucket="b", **values)  # type: ignore[arg-type]
    with pytest.raises(dp.DepositRecordError, match=message):
        dp.record_draft(project, draft)
    assert dp.read_deposits(project.path) == ()


@pytest.mark.parametrize(
    ("kwargs", "message"),
    [
        ({"title": "  "}, "needs its title"),
        ({"creators": ()}, "name of each of its creators"),
        ({"creators": ("Doe, Jane", " ")}, "name of each of its creators"),
        ({"creators": "Doe, Jane"}, "list of names"),
        ({"publication_date": "12/12/2026"}, "YYYY-MM-DD"),
        ({"publication_date": "2026-02-30"}, "YYYY-MM-DD"),
    ],
)
def test_a_publication_with_a_bad_value_is_refused(
    project: Project, kwargs: dict[str, object], message: str
) -> None:
    values: dict[str, object] = {
        "title": TITLE,
        "creators": AUTHORS,
        "publication_date": "2026-12-12",
    } | kwargs
    with pytest.raises(dp.DepositRecordError, match=message):
        dp.record_publication(project, _publication(), **values)  # type: ignore[arg-type]
    assert dp.read_deposits(project.path) == ()


def test_a_publication_without_a_doi_is_refused(project: Project) -> None:
    from dataclasses import replace  # noqa: PLC0415

    with pytest.raises(dp.DepositRecordError, match="no DOI"):
        dp.record_publication(
            project,
            replace(_publication(), doi=""),
            title=TITLE,
            creators=AUTHORS,
            publication_date="2026-12-12",
        )


# --- the sandbox and the citation -------------------------------------------------------------


def test_the_citation_of_a_published_record_has_the_datacite_form(project: Project) -> None:
    record = _publish(project)
    assert record.citation() == (
        "Doe, Jane; Roe, Richard (2026): smFRET of the riboswitch, condition A. Version 1.0. "
        "Zenodo. (Dataset). https://doi.org/10.5281/zenodo.101"
    )
    assert record.to_dict()["citation"] == record.citation()
    (stored,) = dp.read_deposits(project.path)  # read from the record in the file
    assert stored.citation() == record.citation()


def test_a_record_with_no_version_text_leaves_the_version_out(project: Project) -> None:
    record = _publish(project, version="")
    assert record.citation() == (
        "Doe, Jane; Roe, Richard (2026): smFRET of the riboswitch, condition A. "
        "Zenodo. (Dataset). https://doi.org/10.5281/zenodo.101"
    )


def test_a_draft_has_no_citation(project: Project) -> None:
    record = dp.record_draft(project, _draft())
    with pytest.raises(dp.DepositRecordError, match="is a draft"):
        record.citation()
    assert record.to_dict()["citation"] is None


def test_a_sandbox_deposit_is_marked_and_never_a_publication(project: Project) -> None:
    draft = dp.record_draft(project, _draft(55, site="sandbox"))
    assert draft.is_sandbox and not draft.is_publication
    record = _publish(project, 55, site="sandbox")
    assert record.state == "published" and record.site == "sandbox"
    assert record.is_sandbox and not record.is_publication
    with pytest.raises(dp.DepositRecordError, match="sandbox site and not a publication"):
        record.citation()
    document = record.to_dict()
    assert (document["publication"], document["citation"], document["site"]) == (
        False,
        None,
        "sandbox",
    )
    # A sandbox deposit and a production deposit with the same id are two records.
    _publish(project, 55)
    assert [(r.site, r.is_publication) for r in dp.read_deposits(project.path)] == [
        ("sandbox", False),
        ("production", True),
    ]


# --- a write beside another thread (#2482) ----------------------------------------------------


def test_an_approval_that_another_thread_records_during_a_deposit_write_stays(
    project: Project, monkeypatch: pytest.MonkeyPatch
) -> None:
    beside = ApprovalBeside(project, monkeypatch)
    dp._write(project, lambda _table: beside.record())
    beside.assert_kept()
