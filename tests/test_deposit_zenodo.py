# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""The Zenodo client on recorded answers only (#953, ADR-0169).

Each test replays one scenario of ``tests/fixtures/deposit/zenodo-answers.json``: the replay
checks each request that the client sends against the next recorded one and gives its
recorded answer. No test opens a socket. The token of the tests is searched for in each log
line, error text and result.
"""

from __future__ import annotations

import ast
import copy
import dataclasses
import email.message
import hashlib
import io
import json
import logging
import socket
import urllib.error
from pathlib import Path

import pytest

from tether.deposit import token_store, zenodo
from tether.deposit.zenodo import (
    TOKEN_VARIABLE,
    USER_AGENT,
    DepositError,
    Draft,
    NotPublished,
    TokenMissing,
    ZenodoClient,
)
from tether.project import Project
from tether.project.deposits import read_deposits, record_draft, record_publication
from tether.project.jobs import CancelToken, JobCancelled
from tether.project.package import Manifest, ManifestEntry

_REPO = Path(__file__).resolve().parents[1]
_ANSWERS = _REPO / "tests" / "fixtures" / "deposit" / "zenodo-answers.json"
_TOKEN = "-".join(("tether", "test", "value", "953"))
_DEPOSIT = 1021
_FILES = {
    "projects/0123456789ab/demo.tether": ("project", b"a project file\n" * 40),
    "movies/abcdefabcdef/run 01.tif": ("movie", bytes(range(256)) * 16),
    "maps/fedcbafedcba/pair.tmap": ("map", b"a map file\n"),
}
_ORDER = (
    "manifest.json",
    "maps/fedcbafedcba/pair.tmap",
    "movies/abcdefabcdef/run 01.tif",
    "projects/0123456789ab/demo.tether",
    "README.txt",
)
_METADATA = {
    "upload_type": "dataset",
    "title": "A test package",
    "description": "A package of the tests.",
    "creators": [{"name": "Tester, A."}],
    "access_right": "open",
    "license": "cc-by-4.0",
    "version": "1",
}


def _package(root: Path) -> Path:
    """Write a small package of three files, its manifest and its README."""
    package = root / "package"
    entries = []
    for path, (kind, data) in _FILES.items():
        target = package / path
        target.parent.mkdir(parents=True)
        target.write_bytes(data)
        digest = hashlib.sha256(data).hexdigest()
        entries.append(ManifestEntry(path, kind, len(data), digest, ()))
    readme = "The files of a test package.\n"
    manifest = Manifest(1, "2026-12-12T05:00:00+00:00", "0.0.test", readme, tuple(entries))
    (package / "manifest.json").write_text(manifest.to_json(), encoding="utf-8", newline="\n")
    (package / "README.txt").write_text(readme, encoding="utf-8", newline="\n")
    return package


class _Answer:
    def __init__(self, status: int, body: bytes) -> None:
        self.status = status
        self._body = io.BytesIO(body)

    def read(self, n: int = -1) -> bytes:
        return self._body.read(n)

    def __enter__(self) -> _Answer:
        return self

    def __exit__(self, *exc: object) -> None:
        return None


class _Replay:
    """An opener that checks each request against a recorded scenario and gives its answer."""

    def __init__(self, scenario: str, package: Path) -> None:
        doc = json.loads(_ANSWERS.read_text(encoding="utf-8"))
        self.site = doc["site"]
        self.package = package
        self.resources = doc["resources"]
        self.exchanges = list(doc["scenarios"][scenario])
        self.sent: list[tuple[str, str]] = []

    def _fill(self, value: object) -> object:
        """Put the size and the MD5 of each package file into a recorded value."""
        if isinstance(value, dict):
            if set(value) == {"$resource"}:
                return self._fill(self.resources[value["$resource"]])
            return {k: self._fill(v) for k, v in value.items()}
        if isinstance(value, list):
            return [self._fill(v) for v in value]
        if isinstance(value, str) and value.startswith("{size:") and value.endswith("}"):
            return (self.package / value[6:-1]).stat().st_size
        if isinstance(value, str) and "{md5:" in value:
            start = value.index("{md5:")
            end = value.index("}", start)
            data = (self.package / value[start + 5 : end]).read_bytes()
            return value[:start] + hashlib.md5(data).hexdigest() + value[end + 1 :]
        return value

    def open(self, request: object, timeout: float) -> _Answer:
        assert self.exchanges, f"an extra request: {request.get_method()} {request.full_url}"
        recorded = self.exchanges.pop(0)
        want, answer = recorded["request"], recorded["response"]
        method, url = request.get_method(), request.full_url
        self.sent.append((method, url))
        assert (method, url) == (want["method"], self.site + want["url"])
        assert request.get_header("Authorization") == f"Bearer {_TOKEN}"
        assert request.get_header("User-agent") == USER_AGENT
        assert timeout > 0
        data = request.data
        if data is not None and not isinstance(data, bytes):
            chunks = iter(data)
            data = next(chunks, b"") if want.get("stop") else b"".join(chunks)
        if "json" in want:
            assert json.loads(data) == want["json"]
        if "file" in want and not want.get("stop"):
            assert data == (self.package / want["file"]).read_bytes()
            assert request.get_header("Content-length") == str(len(data))
        if "error" in answer:
            raise {"ConnectionResetError": ConnectionResetError, "TimeoutError": TimeoutError}[
                answer["error"]
            ]("the connection stopped")
        body = json.dumps(self._fill(answer["json"])).encode() if "json" in answer else b""
        body = answer["text"].encode() if "text" in answer else body
        if answer["status"] >= 300:
            headers = email.message.Message()
            for name, value in answer.get("headers", {}).items():
                headers[name] = value
            raise urllib.error.HTTPError(url, answer["status"], "error", headers, io.BytesIO(body))
        return _Answer(answer["status"], body)


@pytest.fixture(autouse=True)
def _no_network(monkeypatch: pytest.MonkeyPatch) -> None:
    """Fail any socket connection: the tests use recorded answers only."""

    def refuse(*args: object, **kwargs: object) -> None:
        raise AssertionError("a test of the Zenodo client tried to use the network")

    monkeypatch.setattr(socket, "create_connection", refuse)
    monkeypatch.setattr(socket.socket, "connect", refuse)


@pytest.fixture(autouse=True)
def _no_credential_store(monkeypatch: pytest.MonkeyPatch) -> None:
    """No test reaches the credential store of the computer that runs it (#954)."""
    monkeypatch.setattr(token_store, "_STORES", ())


@pytest.fixture
def token(monkeypatch: pytest.MonkeyPatch) -> str:
    monkeypatch.setenv(TOKEN_VARIABLE, _TOKEN)
    return _TOKEN


def _client(
    scenario: str, package: Path, *, attempts: int = 3
) -> tuple[ZenodoClient, _Replay, list[float]]:
    replay = _Replay(scenario, package)
    waits: list[float] = []
    client = ZenodoClient("sandbox", opener=replay, attempts=attempts, sleep=waits.append)
    return client, replay, waits


def _draft(package: Path) -> Draft:
    digest = hashlib.sha256((package / "manifest.json").read_bytes()).hexdigest()
    bucket = "https://sandbox.zenodo.org/api/files/5b3e0f4e-7c1d-4b8a-9f2e-0a1b2c3d4e5f"
    return Draft("sandbox", _DEPOSIT, bucket, digest)


def _link(path: Path, target: Path) -> None:
    try:
        path.symlink_to(target)
    except OSError:
        pytest.skip("this machine cannot make a symbolic link")


def _puts(replay: _Replay) -> list[str]:
    return [
        url.rsplit("5b3e0f4e-7c1d-4b8a-9f2e-0a1b2c3d4e5f/", 1)[1]
        for m, url in replay.sent
        if m == "PUT" and "/api/files/" in url
    ]


def _never_publishes_or_deletes_a_draft(replay: _Replay) -> None:
    for method, url in replay.sent:
        assert "/actions/" not in url, url
        if method == "DELETE":
            assert "/files/" in url, url


def test_a_new_draft_takes_the_package_and_is_published(tmp_path: Path, token: str) -> None:
    package = _package(tmp_path)
    client, replay, _ = _client("new-draft-to-publication", package)
    seen: list[tuple[int, int]] = []

    draft = client.create_draft(package)
    assert _puts(replay) == ["manifest.json"]  # the draft is bound before any other file
    state = client.upload(draft, package, progress=lambda s, t: seen.append((s, t)))
    client.set_metadata(draft, _METADATA)
    published = client.publish(_DEPOSIT, package)

    assert draft.deposit_id == _DEPOSIT
    assert draft.to_dict() == {
        "site": "sandbox",
        "deposit_id": _DEPOSIT,
        "manifest_sha256": hashlib.sha256((package / "manifest.json").read_bytes()).hexdigest(),
    }
    assert state.complete == _ORDER and state.whole
    assert [p.replace("%20", " ") for p in _puts(replay)][:5] == list(_ORDER)
    total = sum((package / k).stat().st_size for k in _ORDER[1:])
    assert seen[-1] == (total, total)
    assert published.doi == "10.5072/zenodo.1021"
    assert published.concept_doi == "10.5072/zenodo.1020"
    assert published.record_url == "https://sandbox.zenodo.org/records/1021"
    assert published.version == "1"
    assert published.manifest_sha256 == draft.manifest_sha256
    # The citation data that the record published, which the project stores (#958).
    assert published.title == "A test package"
    assert published.creators == ("Tester, A.",)
    assert published.publication_date == "2026-12-12"
    assert [u for _, u in replay.sent if u.endswith("/actions/publish")] == [
        "https://sandbox.zenodo.org/api/deposit/depositions/1021/actions/publish"
    ]
    assert not replay.exchanges


def test_an_upload_keeps_verified_files_and_sends_a_broken_one_from_its_start(
    tmp_path: Path, token: str
) -> None:
    package = _package(tmp_path)
    client, replay, _ = _client("resume-after-stop", package)

    draft = client.open_draft(_DEPOSIT, package)
    before = client.reconcile(draft, package)
    after = client.upload(draft, package)

    assert before.complete == ("manifest.json", "maps/fedcbafedcba/pair.tmap")
    # A short copy and a copy of the right size with another MD5 are both not complete.
    assert before.incomplete == (
        "movies/abcdefabcdef/run 01.tif",
        "projects/0123456789ab/demo.tether",
    )
    assert before.missing == ("README.txt",)
    assert not before.whole
    # The complete files are not sent again; the broken copy is deleted and the whole file
    # is sent (the replay compares each body with the file).
    assert _puts(replay) == [
        "movies/abcdefabcdef/run%2001.tif",
        "projects/0123456789ab/demo.tether",
        "README.txt",
    ]
    deleted = [u for m, u in replay.sent if m == "DELETE"]
    files = "https://sandbox.zenodo.org/api/deposit/depositions/1021/files/"
    assert deleted == [
        files + "0f1e2d3c-0003-4000-8000-00000000000c",
        files + "0f1e2d3c-0004-4000-8000-00000000000d",
    ]
    assert after.complete == _ORDER and after.whole
    _never_publishes_or_deletes_a_draft(replay)
    assert not replay.exchanges


def test_a_disconnection_keeps_the_draft_and_reconcile_lists_each_file(
    tmp_path: Path, token: str
) -> None:
    package = _package(tmp_path)
    client, replay, waits = _client("disconnect", package, attempts=2)
    draft = _draft(package)

    with pytest.raises(DepositError, match="The draft is kept"):
        client.upload(draft, package)
    state = client.reconcile(draft, package)

    assert waits == [1.0]
    assert state.complete == ("manifest.json",)
    assert state.incomplete == ("maps/fedcbafedcba/pair.tmap",)
    assert state.missing == (
        "movies/abcdefabcdef/run 01.tif",
        "projects/0123456789ab/demo.tether",
        "README.txt",
    )
    assert state.to_dict()["whole"] is False
    _never_publishes_or_deletes_a_draft(replay)
    assert not replay.exchanges


def test_a_transient_answer_and_a_wrong_copy_are_sent_again(tmp_path: Path, token: str) -> None:
    package = _package(tmp_path)
    client, replay, waits = _client("transient-and-bad-copy", package)

    state = client.upload(_draft(package), package)

    assert state.whole
    assert waits == [0.0, 1.0, 0.0]  # Retry-After of the 503, the wrong copy, the 429
    assert _puts(replay).count("maps/fedcbafedcba/pair.tmap") == 2
    _never_publishes_or_deletes_a_draft(replay)
    assert not replay.exchanges


def test_publish_checks_the_record_and_raises_when_it_is_not_published(
    tmp_path: Path, token: str
) -> None:
    package = _package(tmp_path)
    client, replay, waits = _client("publish-not-confirmed", package)

    with pytest.raises(NotPublished, match="could not confirm"):
        client.publish(_DEPOSIT, package)

    assert len(waits) == 4
    assert [u for _, u in replay.sent].count(
        "https://sandbox.zenodo.org/api/deposit/depositions/1021/actions/publish"
    ) == 1
    assert not replay.exchanges


def test_publish_refuses_a_draft_that_is_not_complete(tmp_path: Path, token: str) -> None:
    package = _package(tmp_path)
    client, replay, _ = _client("publish-incomplete", package)

    with pytest.raises(DepositError, match="is not published: it is not complete"):
        client.publish(_DEPOSIT, package)

    _never_publishes_or_deletes_a_draft(replay)
    assert not replay.exchanges


def test_a_lost_publish_answer_is_not_sent_again(tmp_path: Path, token: str) -> None:
    package = _package(tmp_path)
    client, replay, _ = _client("publish-request-lost", package)

    published = client.publish(_DEPOSIT, package)

    assert published.doi == "10.5072/zenodo.1021"
    assert sum(u.endswith("/actions/publish") for _, u in replay.sent) == 1
    assert not replay.exchanges


def test_a_published_deposit_or_another_package_is_not_opened(tmp_path: Path, token: str) -> None:
    package = _package(tmp_path)
    client, replay, _ = _client("published-deposit", package)
    with pytest.raises(DepositError, match="is published"):
        client.open_draft(_DEPOSIT, package)
    assert not replay.exchanges

    client, replay, _ = _client("other-package", package)
    with pytest.raises(DepositError, match="holds another package"):
        client.open_draft(_DEPOSIT, package)
    assert not replay.exchanges


def test_a_refusal_is_not_sent_again_and_names_zenodos_reason(tmp_path: Path, token: str) -> None:
    package = _package(tmp_path)
    client, replay, waits = _client("refused-token", package)
    with pytest.raises(DepositError, match="HTTP 401: The server could not verify") as caught:
        client.create_draft(package)
    assert caught.value.status == 401
    assert waits == []
    assert not replay.exchanges

    client, replay, _ = _client("invalid-metadata", package)
    with pytest.raises(DepositError, match="metadata.title: Missing data"):
        client.set_metadata(_draft(package), {"upload_type": "dataset"})
    assert not replay.exchanges


def test_a_link_to_another_host_gets_no_request(tmp_path: Path, token: str) -> None:
    package = _package(tmp_path)
    client, replay, _ = _client("foreign-link", package)
    with pytest.raises(DepositError, match="link to another site: https://files.example.org"):
        client.create_draft(package)
    assert all(url.startswith("https://sandbox.zenodo.org/") for _, url in replay.sent)
    assert not replay.exchanges


def test_a_cancel_stops_the_upload_and_keeps_the_draft(tmp_path: Path, token: str) -> None:
    package = _package(tmp_path)
    client, replay, _ = _client("resume-after-stop", package)
    draft = client.open_draft(_DEPOSIT, package)
    client.reconcile(draft, package)
    cancel = CancelToken()

    def stop_after_first_file(sent: int, total: int) -> None:
        cancel.cancel()

    with pytest.raises(JobCancelled):
        client.upload(draft, package, cancel=cancel, progress=stop_after_first_file)

    _never_publishes_or_deletes_a_draft(replay)
    # The cancel came with the last block of the movie: the projects file is not touched.
    assert replay.sent[-1][0] == "PUT"
    assert _puts(replay) == ["movies/abcdefabcdef/run%2001.tif"]
    assert [m for m, _ in replay.sent].count("DELETE") == 1


def _cancel_at_the_lookup_after_a_put(replay: _Replay, cancel: CancelToken) -> None:
    """Cancel while the draft is read again after a file was sent."""
    recorded = replay.open

    def answer_then_cancel(request: object, timeout: float) -> object:
        after_put = bool(replay.sent) and replay.sent[-1][0] == "PUT"
        answer = recorded(request, timeout)
        if after_put and request.get_method() == "GET" and request.full_url.endswith("/files"):
            cancel.cancel()
        return answer

    replay.open = answer_then_cancel  # type: ignore[method-assign]


@pytest.mark.parametrize(
    ("scenario", "attempts"), [("disconnect", 2), ("transient-and-bad-copy", 3)]
)
def test_a_cancel_during_the_lookup_deletes_no_copy(
    tmp_path: Path, token: str, scenario: str, attempts: int
) -> None:
    """A lost answer and a wrong copy each read the draft before they delete a copy."""
    package = _package(tmp_path)
    client, replay, _ = _client(scenario, package, attempts=attempts)
    cancel = CancelToken()
    _cancel_at_the_lookup_after_a_put(replay, cancel)

    with pytest.raises(JobCancelled):
        client.upload(_draft(package), package, cancel=cancel)

    assert replay.sent[-1][0] == "GET"
    assert not any(m == "DELETE" for m, _ in replay.sent)


def test_the_manifest_is_parsed_from_the_bytes_that_bind(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A manifest that changes and changes back between two reads cannot split the two."""
    package = _package(tmp_path)
    manifest = package / "manifest.json"
    sha = hashlib.sha256((package / "maps/fedcbafedcba/pair.tmap").read_bytes()).hexdigest()
    other = manifest.read_text(encoding="utf-8").replace(sha, "f" * 64)
    real_read_text = Path.read_text

    def another_text_for_a_second_read(self: Path, *args: object, **kwargs: object) -> str:
        if self == manifest:
            return other
        return real_read_text(self, *args, **kwargs)

    monkeypatch.setattr(Path, "read_text", another_text_for_a_second_read)
    files = {f.key: f for f in zenodo._package_files(package)}

    assert files["maps/fedcbafedcba/pair.tmap"].sha256 == sha
    assert files["manifest.json"].sha256 == hashlib.sha256(manifest.read_bytes()).hexdigest()


def test_a_changed_package_file_is_refused(tmp_path: Path, token: str) -> None:
    package = _package(tmp_path)
    (package / "maps/fedcbafedcba/pair.tmap").write_bytes(b"another map\n")
    client, _, _ = _client("resume-after-stop", package)
    with pytest.raises(DepositError, match="The package changed after it was written"):
        client.open_draft(_DEPOSIT, package)


def test_a_draft_with_no_manifest_is_bound_to_the_package(tmp_path: Path, token: str) -> None:
    package = _package(tmp_path)
    client, replay, _ = _client("unbound-draft", package)
    draft = client.open_draft(_DEPOSIT, package)
    assert _puts(replay) == ["manifest.json"]
    assert draft == _draft(package)
    assert not replay.exchanges


def test_a_read_of_a_draft_sends_no_manifest(tmp_path: Path, token: str) -> None:
    """``read_draft`` refuses a draft with no manifest.json and sends nothing (#958)."""
    package = _package(tmp_path)
    client, replay, _ = _client("unbound-draft", package)
    with pytest.raises(DepositError, match="another package"):
        client.read_draft(_DEPOSIT, package)
    assert _puts(replay) == []
    assert [m for m, _ in replay.sent] == ["GET", "GET"]


def test_a_read_of_a_deposit_gives_its_state_metadata_and_files(tmp_path: Path, token: str) -> None:
    """``read_deposit`` reads a published record, or a draft, and changes nothing (#958)."""
    package = _package(tmp_path)
    client, replay, _ = _client("cli-status-published", package)
    found = client.read_deposit(_DEPOSIT)
    assert found.published and found.state == "done" and found.site == "sandbox"
    assert found.metadata["title"] == "A test package"
    assert [f.key for f in found.files] == ["manifest.json", *sorted(_FILES), "README.txt"]
    report = found.to_dict()
    assert report["published"] is True and len(report["files"]) == len(_ORDER)
    assert [m for m, _ in replay.sent] == ["GET", "GET"]
    # check_publication compares the files of the published record with the package.
    held = client.check_publication(_DEPOSIT, package)
    assert held.whole and held.complete == _ORDER
    assert client.read_publication(_DEPOSIT).doi == "10.5072/zenodo.1021"
    assert [m for m, _ in replay.sent] == ["GET"] * 4 and not replay.exchanges
    client, replay, _ = _client("cli-status-draft", package)
    draft = client.read_deposit(_DEPOSIT)
    assert not draft.published and draft.state == "inprogress"
    assert [f.key for f in draft.files] == ["manifest.json"]
    assert not replay.exchanges


def test_a_deposit_whose_file_list_cannot_be_read_is_read_only_when_asked(
    tmp_path: Path, token: str
) -> None:
    """#2006: ``partial`` keeps what the deposit read gave; without it, the read raises."""
    package = _package(tmp_path)
    client, replay, _ = _client("cli-status-files-unavailable", package)
    found = client.read_deposit(_DEPOSIT, partial=True)
    assert found.published and found.doi == "10.5072/zenodo.1021" and found.files == ()
    assert found.files_error == "HTTP 503: Service Unavailable"
    client, replay, _ = _client("cli-status-files-unavailable", package)
    with pytest.raises(DepositError, match="HTTP 503"):
        client.read_deposit(_DEPOSIT)


def test_a_draft_whose_manifest_is_not_sent_is_named(tmp_path: Path, token: str) -> None:
    package = _package(tmp_path)
    client, replay, _ = _client("draft-without-manifest", package)
    with pytest.raises(DepositError, match="made the draft 1021, but its manifest.json") as caught:
        client.create_draft(package)
    assert caught.value.status == 403
    assert not replay.exchanges


def test_a_lost_publish_answer_with_no_record_is_not_confirmed(tmp_path: Path, token: str) -> None:
    package = _package(tmp_path)
    client, replay, waits = _client("publish-request-lost-not-published", package)
    with pytest.raises(NotPublished, match="was lost .* Zenodo can still publish it"):
        client.publish(_DEPOSIT, package)
    assert waits == [1.0, 2.0, 4.0, 8.0]
    assert sum(u.endswith("/actions/publish") for _, u in replay.sent) == 1
    assert not replay.exchanges


def test_a_lost_publish_answer_reads_until_the_record_is_published(
    tmp_path: Path, token: str
) -> None:
    package = _package(tmp_path)
    client, replay, waits = _client("publish-request-lost-published-later", package)
    record = client.publish(_DEPOSIT, package)
    assert record.doi == "10.5072/zenodo.1021"
    assert waits == [1.0]
    assert sum(u.endswith("/actions/publish") for _, u in replay.sent) == 1
    assert not replay.exchanges


def test_an_accepted_publish_answer_that_is_not_json_is_checked(tmp_path: Path, token: str) -> None:
    package = _package(tmp_path)
    client, replay, _ = _client("publish-accepted-text", package)
    assert client.publish(_DEPOSIT, package).doi == "10.5072/zenodo.1021"
    assert not replay.exchanges


def test_a_lost_answer_to_the_draft_request_is_not_sent_again(tmp_path: Path, token: str) -> None:
    package = _package(tmp_path)
    client, replay, waits = _client("create-answer-lost", package)
    with pytest.raises(DepositError, match="look at the drafts of the account"):
        client.create_draft(package)
    assert replay.sent == [("POST", "https://sandbox.zenodo.org/api/deposit/depositions")]
    assert waits == []


def test_the_manifest_that_is_sent_is_the_one_that_binds(tmp_path: Path, token: str) -> None:
    package = _package(tmp_path)
    manifest = package / "manifest.json"
    client, replay, _ = _client("manifest-changed-before-sent", package)
    recorded = replay.open

    def change_then_answer(request: object, timeout: float) -> object:
        if not replay.sent:  # the draft request: the manifest changes before it is sent
            changed = manifest.read_bytes().replace(b"05:00:00", b"05:00:01", 1)
            assert len(changed) == manifest.stat().st_size
            manifest.write_bytes(changed)
        return recorded(request, timeout)

    replay.open = change_then_answer  # type: ignore[method-assign]
    with pytest.raises(DepositError, match="manifest.json is not the file that the manifest"):
        client.create_draft(package)
    assert not replay.exchanges


def test_a_new_manifest_is_checked_again_for_an_unchanged_file(tmp_path: Path, token: str) -> None:
    package = _package(tmp_path)
    client, replay, _ = _client("checked-twice", package)
    assert client.reconcile(_draft(package), package).whole
    manifest = package / "manifest.json"
    text = manifest.read_text(encoding="utf-8")
    sha = hashlib.sha256((package / "maps/fedcbafedcba/pair.tmap").read_bytes()).hexdigest()
    manifest.write_text(text.replace(sha, "f" * 64), encoding="utf-8")
    with pytest.raises(DepositError, match="pair.tmap is not the file that the manifest gives"):
        client.reconcile(_draft(package), package)
    assert not replay.exchanges


def test_an_upload_keeps_a_draft_whose_manifest_changed(tmp_path: Path, token: str) -> None:
    package = _package(tmp_path)
    client, replay, _ = _client("manifest-changed-in-draft", package)
    with pytest.raises(DepositError, match="holds another package"):
        client.upload(_draft(package), package)
    assert [m for m, _ in replay.sent] == ["GET", "GET"]
    assert not replay.exchanges


def test_a_lost_upload_answer_keeps_the_whole_copy(tmp_path: Path, token: str) -> None:
    package = _package(tmp_path)
    client, replay, waits = _client("put-answer-lost-file-complete", package)
    state = client.upload(_draft(package), package)
    assert state.whole
    assert waits == [1.0]
    assert _puts(replay).count("maps/fedcbafedcba/pair.tmap") == 1
    assert not any(m == "DELETE" for m, _ in replay.sent)
    assert not replay.exchanges


_BROKEN = (
    "https://sandbox.zenodo.org/api/deposit/depositions/1021/files/"
    "0f1e2d3c-0003-4000-8000-00000000000c"
)


@pytest.mark.parametrize(
    ("scenario", "deletions"),
    [("delete-answer-lost", 1), ("delete-answer-lost-file-still-listed", 2)],
)
def test_a_lost_delete_answer_continues_when_the_file_is_gone(
    tmp_path: Path, token: str, scenario: str, deletions: int
) -> None:
    """The draft is read after the lost answer; a deletion is sent again only for a listed file.

    In the second scenario Zenodo deletes the file after that read, so the second request
    gets 404 for a file that is gone (#1921).
    """
    package = _package(tmp_path)
    client, replay, waits = _client(scenario, package)

    state = client.upload(_draft(package), package)

    assert state.whole
    assert waits == [1.0]
    assert [u for m, u in replay.sent if m == "DELETE"] == [_BROKEN] * deletions
    assert _puts(replay) == ["movies/abcdefabcdef/run%2001.tif"]
    assert not replay.exchanges


@pytest.mark.parametrize(
    ("scenario", "reason"),
    [
        # No earlier try can have deleted the file, so the 404 is a refusal.
        ("delete-file-not-found", "Deposition file does not exist"),
        ("delete-answer-lost-deposit-gone", "Deposition does not exist"),
    ],
)
def test_a_404_that_is_not_of_a_deleted_file_stops_the_upload(
    tmp_path: Path, token: str, scenario: str, reason: str
) -> None:
    package = _package(tmp_path)
    client, replay, _ = _client(scenario, package)
    with pytest.raises(DepositError, match=reason) as caught:
        client.upload(_draft(package), package)
    assert caught.value.status == 404
    assert _puts(replay) == []
    assert not replay.exchanges


def test_a_404_for_a_file_that_is_still_listed_stops_the_upload(tmp_path: Path, token: str) -> None:
    package = _package(tmp_path)
    client, replay, _ = _client("delete-answer-lost-file-still-listed", package)
    replay.exchanges[5] = replay.exchanges[3]  # the read after the 404 lists the file too
    with pytest.raises(DepositError, match="Deposition file does not exist"):
        client.upload(_draft(package), package)
    assert _puts(replay) == []


def test_a_file_that_is_not_deleted_in_the_last_try_stops_the_upload(
    tmp_path: Path, token: str
) -> None:
    package = _package(tmp_path)
    client, replay, _ = _client("delete-answer-lost-file-still-listed", package, attempts=1)
    with pytest.raises(DepositError, match=r"run 01\.tif .* 1 tries.*TimeoutError.*draft is kept"):
        client.upload(_draft(package), package)
    assert [m for m, _ in replay.sent] == ["GET", "GET", "DELETE", "GET"]


@pytest.mark.parametrize("scenario", ["delete-answer-lost", "delete-answer-lost-file-still-listed"])
def test_a_cancel_after_a_lost_delete_answer_changes_nothing_more(
    tmp_path: Path, token: str, scenario: str
) -> None:
    package = _package(tmp_path)
    client, replay, _ = _client(scenario, package)
    cancel = CancelToken()
    client._sleep = lambda seconds: cancel.cancel()  # the wait after the lost answer
    with pytest.raises(JobCancelled):
        client.upload(_draft(package), package, cancel=cancel)
    assert [m for m, _ in replay.sent] == ["GET", "GET", "DELETE", "GET"]


def test_an_upload_sends_no_byte_before_each_file_is_checked(tmp_path: Path, token: str) -> None:
    """A file that changed after the package was written stops the upload before any PUT."""
    package = _package(tmp_path)
    last = package / "projects/0123456789ab/demo.tether"
    data = bytearray(last.read_bytes())
    data[0] ^= 1  # the same size, another SHA-256
    last.write_bytes(bytes(data))
    client, replay, _ = _client("put-answer-lost-file-complete", package)
    with pytest.raises(DepositError, match="demo.tether is not the file that the manifest gives"):
        client.upload(_draft(package), package)
    assert _puts(replay) == []
    assert [m for m, _ in replay.sent] == ["GET", "GET"]


def test_a_readme_that_is_not_the_manifest_text_is_refused(tmp_path: Path, token: str) -> None:
    """The README is checked as each entry is: against the text of the manifest (#958)."""
    package = _package(tmp_path)
    readme = package / "README.txt"
    readme.write_text(readme.read_text(encoding="utf-8").upper(), encoding="utf-8", newline="\n")
    client, replay, _ = _client("publish-request-lost", package)
    with pytest.raises(DepositError, match="README.txt is not the file that the manifest gives"):
        client.publish(_DEPOSIT, package)
    _never_publishes_or_deletes_a_draft(replay)
    readme.write_text("A longer text than the manifest gives.\n", encoding="utf-8")
    with pytest.raises(DepositError, match="README.txt has .* bytes; the manifest gives"):
        zenodo._package_files(package)


@pytest.mark.parametrize("name", ["maps/fedcbafedcba/pair.tmap", "README.txt"])
def test_a_link_in_the_package_is_refused(tmp_path: Path, name: str) -> None:
    """A link is not a file of the package: its bytes could come from anywhere (#958)."""
    package = _package(tmp_path)
    target = package / name
    outside = tmp_path / "outside"
    outside.write_bytes(target.read_bytes())
    target.unlink()
    _link(target, outside)
    with pytest.raises(DepositError, match=f"{name} is a link, not a file of the package"):
        zenodo._package_files(package)


@pytest.mark.parametrize("broken", ["{", "[]", "surrogate"])
def test_a_manifest_that_cannot_be_read_is_a_deposit_error(
    tmp_path: Path, token: str, broken: str
) -> None:
    """A caller that catches ``DepositError`` also gets a manifest that is not one (#1922)."""
    package = _package(tmp_path)
    draft, manifest = _draft(package), package / "manifest.json"
    if broken == "surrogate":  # JSON can hold a README text that UTF-8 cannot
        text = json.loads(manifest.read_text(encoding="utf-8"))
        broken = json.dumps(text | {"readme": "\ud800"})
    manifest.write_text(broken, encoding="utf-8")
    client, replay, _ = _client("resume-after-stop", package)
    with pytest.raises(DepositError, match="The package cannot be sent"):
        client.upload(draft, package)
    assert replay.sent == []


@pytest.mark.parametrize("name", ["manifest.json", "maps/fedcbafedcba/pair.tmap", "README.txt"])
def test_a_folder_in_place_of_a_file_is_refused_before_any_request(
    tmp_path: Path, token: str, name: str
) -> None:
    package = _package(tmp_path)
    draft = _draft(package)
    (package / name).unlink()
    (package / name).mkdir()
    client, replay, _ = _client("resume-after-stop", package)
    with pytest.raises(DepositError, match=f"{name} is not a regular file"):
        client.upload(draft, package)
    assert replay.sent == []


def test_a_linked_manifest_is_refused_unread(tmp_path: Path, token: str) -> None:
    package = _package(tmp_path)
    draft = _draft(package)
    outside = tmp_path / "outside.json"
    outside.write_text("not a manifest", encoding="utf-8")
    (package / "manifest.json").unlink()
    _link(package / "manifest.json", outside)
    client, replay, _ = _client("resume-after-stop", package)
    with pytest.raises(DepositError, match="manifest.json is a link, not a file of the package"):
        client.upload(draft, package)
    assert replay.sent == []


def test_a_file_that_becomes_a_link_before_it_is_sent_gives_no_byte(
    tmp_path: Path, token: str
) -> None:
    """Each file is checked again when it is opened: an upload can take hours (#1922)."""
    package = _package(tmp_path)
    target = package / "maps/fedcbafedcba/pair.tmap"
    outside = tmp_path / "outside"
    outside.write_bytes(b"x" * target.stat().st_size)
    client, replay, _ = _client("put-answer-lost-file-complete", package)
    recorded, sent = replay.open, []

    def swap_then_send(request: object, timeout: float) -> object:
        if request.get_method() != "PUT":
            return recorded(request, timeout)
        target.unlink()
        _link(target, outside)
        sent.extend(request.data)
        raise AssertionError("the bytes of the link were sent")

    replay.open = swap_then_send  # type: ignore[method-assign]
    with pytest.raises(DepositError, match="pair.tmap is a link, not a file of the package"):
        client.upload(_draft(package), package)
    assert sent == []


def test_an_entry_with_no_checksum_is_not_sent(tmp_path: Path, token: str) -> None:
    package = _package(tmp_path)
    manifest = package / "manifest.json"
    text = json.loads(manifest.read_text(encoding="utf-8"))
    for entry in text["entries"]:
        entry["sha256"] = ""
    manifest.write_text(json.dumps(text), encoding="utf-8")
    client, replay, _ = _client("put-answer-lost-file-complete", package)
    with pytest.raises(DepositError, match="is not the file that the manifest gives"):
        client.upload(_draft(package), package)
    assert _puts(replay) == []


def test_the_last_http_code_stays_on_the_error(tmp_path: Path, token: str) -> None:
    package = _package(tmp_path)
    client, replay, _ = _client("bad-gateway", package)
    with pytest.raises(DepositError, match="failed 3 time") as caught:
        client.upload(_draft(package), package)
    assert caught.value.status == 502
    # The same code reaches the errors that a lost request to make or publish a draft raises.
    client, replay, _ = _client("create-answer-lost", package)
    replay.exchanges[0]["response"] = {"status": 503}
    with pytest.raises(DepositError, match="look at the drafts") as caught:
        client.create_draft(package)
    assert caught.value.status == 503
    client, replay, _ = _client("publish-request-lost-not-published", package)
    replay.exchanges[5]["response"] = {"status": 504}
    with pytest.raises(NotPublished, match="was lost") as caught:
        client.publish(_DEPOSIT, package)
    assert caught.value.status == 504
    client, replay, _ = _client("delete-answer-lost", package, attempts=1)
    replay.exchanges[2]["response"] = {"status": 503}
    replay.exchanges[3] = replay.exchanges[1]  # the file is still listed
    with pytest.raises(DepositError, match="did not delete its copy") as caught:
        client.upload(_draft(package), package)
    assert caught.value.status == 503
    # A last try with no answer has no code.
    client, replay, _ = _client("create-answer-lost", package)
    with pytest.raises(DepositError) as caught:
        client.create_draft(package)
    assert caught.value.status is None


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("metadata", []),
        ("metadata", "text"),
        ("links", []),
        ("links", {"html": 5}),
        ("record_id", {}),
        ("record_id", "a1021"),
        ("record_id", True),
        ("doi", ["10.5072/zenodo.1021"]),
        ("conceptdoi", 1020),
        ("metadata", {"title": ["A test package"]}),
        ("metadata", {"version": {}}),
        ("metadata", {"creators": 42}),
        ("metadata", {"creators": 0}),
        ("metadata", {"creators": "Tester, A."}),
        ("metadata", {"creators": {"name": "Tester, A."}}),
    ],
)
def test_a_published_record_with_a_malformed_field_is_a_deposit_error(
    tmp_path: Path, token: str, field: str, value: object
) -> None:
    client, replay, _ = _client("cli-status-published", _package(tmp_path))
    record = replay.resources["published"]
    record[field] = value
    if field == "links":
        del record["record_url"]  # the page then comes from the links
    named = next(iter(value)) if isinstance(value, dict) and value else field
    with pytest.raises(DepositError, match=f"with a {named} that is no"):
        client.read_publication(_DEPOSIT)


def test_a_published_record_with_absent_fields_is_read(tmp_path: Path, token: str) -> None:
    client, replay, _ = _client("cli-status-published", _package(tmp_path))
    record = replay.resources["published"]
    for field in ("metadata", "links", "record_id", "record_url", "conceptdoi"):
        record[field] = None
    found = client.read_publication(_DEPOSIT)
    assert (found.record_id, found.record_url, found.title) == (_DEPOSIT, "", "")
    assert found.creators == ()


@pytest.mark.parametrize(
    ("creators", "message"),
    [(["Tester, A."], "a creator that is no object"), ([{"name": 5}], "a name that is no text")],
)
def test_a_malformed_creator_of_a_published_record_is_a_deposit_error(
    tmp_path: Path, token: str, creators: object, message: str
) -> None:
    client, replay, _ = _client("cli-status-published", _package(tmp_path))
    replay.resources["published"]["metadata"]["creators"] = creators
    with pytest.raises(DepositError, match=message):
        client.read_publication(_DEPOSIT)


def test_a_draft_with_malformed_links_is_a_deposit_error(tmp_path: Path, token: str) -> None:
    package = _package(tmp_path)
    client, replay, _ = _client("unbound-draft", package)
    replay.resources["draft"]["links"] = ["a", "b"]
    with pytest.raises(DepositError, match="with a links that is no object"):
        client.open_draft(_DEPOSIT, package)


@pytest.mark.parametrize("errors", [5, True, {"field": "x"}, "text", None])
def test_an_error_answer_with_malformed_errors_keeps_its_message(
    tmp_path: Path, token: str, errors: object
) -> None:
    package = _package(tmp_path)
    client, replay, _ = _client("invalid-metadata", package)
    message = replay.exchanges[0]["response"]["json"]["message"]
    replay.exchanges[0]["response"]["json"]["errors"] = errors
    with pytest.raises(DepositError, match=f"HTTP 400: {message}$") as caught:
        client.set_metadata(_draft(package), {"upload_type": "dataset"})
    assert caught.value.status == 400


def test_an_upload_sends_to_the_bucket_of_the_deposit_that_it_read(
    tmp_path: Path, token: str
) -> None:
    """The bucket of the ``Draft`` can be the one of another draft (#1922)."""
    package = _package(tmp_path)
    client, replay, _ = _client("put-answer-lost-file-complete", package)
    other = "https://sandbox.zenodo.org/api/files/00000000-0000-4000-8000-00000000000f"
    draft = dataclasses.replace(_draft(package), bucket=other)
    assert client.upload(draft, package).whole
    assert not any(url.startswith(other) for _, url in replay.sent)
    assert not replay.exchanges


def test_a_publication_says_whether_its_manifest_hash_was_checked(
    tmp_path: Path, token: str
) -> None:
    package = _package(tmp_path)
    client, _, _ = _client("publish-request-lost", package)
    published = client.publish(_DEPOSIT, package)
    assert published.manifest_checked and published.to_dict()["manifest_checked"] is True
    assert published.manifest_sha256 == _draft(package).manifest_sha256
    client, replay, _ = _client("cli-status-published", package)
    del replay.exchanges[1:]
    read = client.read_publication(_DEPOSIT, "0" * 64)
    assert read.manifest_sha256 == "0" * 64
    assert read.manifest_checked is False


def test_a_record_read_back_is_stored_with_the_values_it_published(
    tmp_path: Path, token: str
) -> None:
    """The read-back path gives each value that a deposit record needs (#1996).

    After a lost answer to the publish request, the draft row of the project gives the
    manifest, and the record that Zenodo shows gives its title, creators and date.
    """
    package = _package(tmp_path)
    draft = _draft(package)
    client, replay, _ = _client("cli-status-published", package)
    del replay.exchanges[1:]
    creators = [{"name": "Tester, A."}, {"name": "Doe, Jane", "affiliation": "A place"}]
    replay.resources["published"]["metadata"]["creators"] = creators
    project = Project.create(tmp_path / "p.tether")
    with project.write_lock():
        row = record_draft(project, draft)
        found = client.read_publication(row.deposit_id, row.manifest_sha256)
        stored = record_publication(
            project,
            found,
            title=found.title,
            creators=found.creators,
            publication_date=found.publication_date,
        )
    assert read_deposits(project.path) == (stored,)
    assert stored.state == "published" and stored.manifest_sha256 == draft.manifest_sha256
    assert (stored.title, stored.creators, stored.publication_date) == (
        "A test package",
        ("Tester, A.", "Doe, Jane"),
        "2026-12-12",
    )
    assert not replay.exchanges


def test_publish_refuses_a_manifest_that_was_not_checked(tmp_path: Path, token: str) -> None:
    """The digest that the caller checked binds the publication: no request without it."""
    package = _package(tmp_path)
    client, replay, _ = _client("publish-request-lost", package)
    with pytest.raises(DepositError, match="is not the one that was checked"):
        client.publish(_DEPOSIT, package, manifest_sha256="0" * 64)
    assert replay.sent == []


@pytest.mark.parametrize("changed", ["metadata", "files"])
def test_publish_refuses_a_draft_that_changed_during_the_check(
    tmp_path: Path, token: str, changed: str
) -> None:
    """A draft read again just before the request must be the draft that was checked."""
    package = _package(tmp_path)
    client, replay, _ = _client("publish-request-lost", package)
    deposition, files = replay.exchanges[3]["response"], replay.exchanges[4]["response"]
    if changed == "metadata":
        meta = copy.deepcopy(replay.resources["draft_meta"])
        meta["metadata"]["title"] = "Another title"
        deposition["json"] = meta
    else:
        files["json"] = files["json"][:-1]  # the README is no longer in the draft
    with pytest.raises(DepositError, match="changed while Tether checked it"):
        client.publish(_DEPOSIT, package, manifest_sha256=_draft(package).manifest_sha256)
    _never_publishes_or_deletes_a_draft(replay)


def test_a_confirm_that_raises_sends_no_publish_request(tmp_path: Path, token: str) -> None:
    """``confirm`` runs after the last read of the draft: an exception from it stops the
    publication, and only the publish request would have come after it."""
    package = _package(tmp_path)
    client, replay, _ = _client("publish-request-lost", package)
    asked: list[int] = []

    def lock_lost() -> None:
        asked.append(len(replay.sent))
        raise RuntimeError("another writer took the lock")

    with pytest.raises(RuntimeError, match="another writer"):
        client.publish(_DEPOSIT, package, confirm=lock_lost)
    assert asked == [5]  # the draft, its files, the check, then the draft read again
    assert [r["request"]["method"] for r in replay.exchanges][:1] == ["POST"]
    _never_publishes_or_deletes_a_draft(replay)


def test_an_answer_that_is_not_json_is_named_by_its_code(tmp_path: Path, token: str) -> None:
    package = _package(tmp_path)
    client, replay, waits = _client("bad-gateway", package)
    with pytest.raises(DepositError, match="failed 3 time.*HTTP 502. The draft is kept"):
        client.upload(_draft(package), package)
    assert waits == [1.0, 2.0]
    assert not replay.exchanges


def test_a_missing_package_file_or_a_bad_setting_is_refused(tmp_path: Path, token: str) -> None:
    package = _package(tmp_path)
    (package / "README.txt").unlink()
    client, replay, _ = _client("unbound-draft", package)
    with pytest.raises(DepositError, match="README.txt of the package cannot be read"):
        client.create_draft(package)
    assert replay.sent == []
    with pytest.raises(ValueError, match="attempts must be 1 or more"):
        ZenodoClient("sandbox", opener=object(), attempts=0)


def test_a_draft_of_another_site_gets_no_request(tmp_path: Path, token: str) -> None:
    package = _package(tmp_path)
    replay = _Replay("unbound-draft", package)
    client = ZenodoClient("production", opener=replay, sleep=lambda _: None)
    draft = _draft(package)
    for call in (
        lambda: client.upload(draft, package),
        lambda: client.reconcile(draft, package),
        lambda: client.set_metadata(draft, {"title": "x"}),
    ):
        with pytest.raises(DepositError, match="is a draft on sandbox, and this client sends"):
            call()
    assert replay.sent == []


def test_a_draft_bound_to_another_manifest_gets_no_request(tmp_path: Path, token: str) -> None:
    package = _package(tmp_path)
    client, replay, _ = _client("resume-after-stop", package)
    other = Draft("sandbox", _DEPOSIT, _draft(package).bucket, "0" * 64)
    with pytest.raises(DepositError, match="is not the one that deposit 1021 is bound to"):
        client.upload(other, package)
    with pytest.raises(DepositError, match="is not the one that deposit 1021 is bound to"):
        client.reconcile(other, package)
    assert replay.sent == []


def test_the_token_is_in_no_log_error_or_result(
    tmp_path: Path, token: str, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG)
    package = _package(tmp_path)
    outputs: list[str] = []
    for scenario, attempts in (
        ("new-draft-to-publication", 3),
        ("disconnect", 2),
        ("publish-not-confirmed", 3),
        ("refused-token", 3),
        ("foreign-link", 3),
    ):
        client, _, _ = _client(scenario, package, attempts=attempts)
        outputs.append(repr(client))
        try:
            if scenario == "new-draft-to-publication":
                draft = client.create_draft(package)
                outputs.append(json.dumps(client.upload(draft, package).to_dict()))
                client.set_metadata(draft, _METADATA)
                outputs.append(json.dumps(client.publish(_DEPOSIT, package).to_dict()))
                outputs.append(repr(draft) + json.dumps(draft.to_dict()))
            elif scenario == "disconnect":
                client.upload(_draft(package), package)
            elif scenario == "publish-not-confirmed":
                client.publish(_DEPOSIT, package)
            else:
                client.create_draft(package)
        except DepositError as exc:
            outputs.append(f"{exc!s} {exc!r} {exc.__cause__!r}")
    outputs.append(caplog.text)
    assert caplog.text and len(outputs) > 6
    for text in outputs:
        assert _TOKEN not in text
    assert _TOKEN not in repr(zenodo._Token(_TOKEN))


def test_the_recordings_hold_no_token() -> None:
    text = _ANSWERS.read_text(encoding="utf-8")
    assert "Bearer" not in text
    assert "Authorization" not in text
    assert "access_token" not in text
    assert _TOKEN not in text


def test_the_token_comes_from_its_variable_or_the_store(monkeypatch: pytest.MonkeyPatch) -> None:
    """With no credential store (as on a CI machine), the variable is the only source."""
    monkeypatch.delenv(TOKEN_VARIABLE, raising=False)
    with pytest.raises(TokenMissing, match=TOKEN_VARIABLE):
        ZenodoClient("sandbox", opener=object())
    monkeypatch.setenv(TOKEN_VARIABLE, "  ")
    with pytest.raises(TokenMissing, match=TOKEN_VARIABLE):
        token_store.read_token("sandbox")
    monkeypatch.setenv(TOKEN_VARIABLE, _TOKEN)
    assert token_store.read_token("sandbox") == _TOKEN
    with pytest.raises(ValueError, match="site must be one of"):
        ZenodoClient("zenodo.org", opener=object())


@pytest.mark.parametrize("bad", ["\n", "\r\n", " ", "\t", "\x07", "\u00e9"])
def test_a_token_with_a_line_break_or_a_space_is_refused_unread(
    monkeypatch: pytest.MonkeyPatch, bad: str
) -> None:
    """A header with a line break makes http.client name the whole value in its error."""
    head, tail = "tether-test-value", "953-second-half"
    monkeypatch.setenv(TOKEN_VARIABLE, f"{head}{bad}{tail}")
    with pytest.raises(TokenMissing, match=TOKEN_VARIABLE) as caught:
        ZenodoClient("sandbox", opener=object())
    text = str(caught.value)
    assert head not in text and tail not in text


def test_the_default_opener_follows_no_redirect() -> None:
    opener = zenodo._default_opener()
    handlers = [h for h in opener.handlers if isinstance(h, urllib.request.HTTPRedirectHandler)]
    assert len(handlers) == 1 and isinstance(handlers[0], zenodo._NoRedirect)
    assert handlers[0].redirect_request(None, None, 302, "Found", {}, "https://a.example/") is None


def test_only_publish_sends_the_publish_request() -> None:
    """The publish path is named in one function, and no request discards or edits."""
    source = (_REPO / "src" / "tether" / "deposit" / "zenodo.py").read_text(encoding="utf-8")
    tree = ast.parse(source)
    holders = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.FunctionDef):
            for inner in ast.walk(node):
                if isinstance(inner, ast.Constant) and isinstance(inner.value, str):
                    if "actions/publish" in inner.value:
                        holders.add(node.name)
                    assert "actions/discard" not in inner.value
                    assert "actions/edit" not in inner.value
                    assert "actions/newversion" not in inner.value
    assert holders == {"publish"}
    others = [
        p
        for p in (_REPO / "src" / "tether").rglob("*.py")
        if "actions/publish" in p.read_text(encoding="utf-8") and p.name != "zenodo.py"
    ]
    assert others == []
