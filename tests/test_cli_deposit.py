# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""``tether package`` and ``tether deposit`` on the command line (#958).

The acceptance criteria of #958, one test or more each:

* the package and deposit commands exist and are registered service commands, apart from
  publish (the registry and recipe tests in ``tests/test_recipe.py`` too);
* ``tether deposit publish`` needs the deposit id, and refuses to run with no id or with an
  id that is not a draft of this project;
* the commands read the token as #954 says and never print it;
* ``--sandbox`` selects the sandbox site, and each output names the site;
* ``tether package check`` writes the JSON report of #952 and exits ``3`` when a source is
  missing or has another checksum.

Each command that sends a request runs a real Zenodo client on a recorded scenario of
``tests/fixtures/deposit/zenodo-answers.json``. No test opens a socket or reaches the
credential store (card D4).
"""

from __future__ import annotations

import getpass
import hashlib
import json
import os
import shlex
import socket
import subprocess
import sys
import warnings
from pathlib import Path
from typing import Any

import pytest

pytest.importorskip("numpy")
pytest.importorskip("h5py")

from test_deposit_zenodo import _DEPOSIT, _ORDER, _TOKEN, _package, _Replay  # noqa: E402, PLC2701
from test_package_check import _project  # noqa: E402, PLC2701
from test_recipe import (  # noqa: E402, PLC2701
    _recipe,
    _replace_run,
    _split_as_the_shell_does,
    _step,
)
from tether.cli import _command_line, main  # noqa: E402, PLC2701 - the quoting rule
from tether.deposit import token_store  # noqa: E402
from tether.deposit.metadata import Author, DepositMetadata, write_metadata_file  # noqa: E402
from tether.deposit.zenodo import (  # noqa: E402
    TOKEN_VARIABLE,
    Draft,
    Publication,
    TokenMissing,
    ZenodoClient,  # noqa: E402
)
from tether.project import Project  # noqa: E402
from tether.project.deposits import read_deposits, record_draft, record_publication  # noqa: E402
from tether.services import CommandFailed  # noqa: E402
from tether.services import deposit as service  # noqa: E402
from tether.services.recipe import ApprovalStop  # noqa: E402


@pytest.fixture(autouse=True)
def _no_network(monkeypatch: pytest.MonkeyPatch) -> None:
    """Fail any socket connection: the tests use recorded answers only (card D4)."""

    def refuse(*args: object, **kwargs: object) -> None:
        raise AssertionError("a test of the deposit commands tried to use the network")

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


class _Site:
    """The client factory of the deposit commands: one recorded scenario for each client."""

    def __init__(
        self, monkeypatch: pytest.MonkeyPatch, package: Path, *scenarios: str, change: Any = None
    ) -> None:
        self.package = package
        self.change = change
        self.scenarios = list(scenarios)
        self.sites: list[str] = []
        self.replays: list[_Replay] = []
        monkeypatch.setattr(service, "_client", self.client)

    def client(self, site: str) -> ZenodoClient:
        self.sites.append(site)
        assert self.scenarios, f"a client of the {site} site that no test asked for"
        replay = _Replay(self.scenarios.pop(0), self.package)
        if self.change is not None:
            self.change(replay)
        self.replays.append(replay)
        return ZenodoClient(site, opener=replay, sleep=lambda _s: None)

    def done(self) -> bool:
        return not self.scenarios and all(not r.exchanges for r in self.replays)


def _metadata(path: Path, **change: object) -> Path:
    fields: dict[str, object] = {
        "title": "A test package",
        "description": "A package of the tests.",
        "authors": (Author("Tester, A."),),
        "licence": "cc-by-4.0",
    }
    fields.update(change)
    return write_metadata_file(DepositMetadata(**fields), path)


def _sha(package: Path) -> str:
    return hashlib.sha256((package / "manifest.json").read_bytes()).hexdigest()


def _with_draft(project: Path, package: Path, *, site: str = "sandbox", sha: str = "") -> None:
    held = Project.open(project)
    held.acquire_lock()
    try:
        bucket = "https://sandbox.zenodo.org/api/files/5b3e0f4e-7c1d-4b8a-9f2e-0a1b2c3d4e5f"
        record_draft(held, Draft(site, _DEPOSIT, bucket, sha or _sha(package)))
    finally:
        held.release_lock()


def _setup(tmp_path: Path) -> tuple[Path, Path]:
    tmp_path.mkdir(exist_ok=True)
    package = _package(tmp_path)
    project = Project.create(tmp_path / "p.tether").path
    return Path(project), package


def test_a_package_goes_from_a_draft_to_a_publication_on_the_sandbox(
    tmp_path: Path, token: str, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture
) -> None:
    project, package = _setup(tmp_path)
    meta = _metadata(tmp_path / "metadata.json")
    site = _Site(monkeypatch, package, "cli-draft", "cli-upload", "cli-reconcile", "cli-publish")
    p, k = str(project), str(package)
    seen: list[str] = []

    assert main(["deposit", "draft", p, k, "--metadata", str(meta), "--sandbox"]) == 0
    out = capsys.readouterr()
    seen += [out.out, out.err]
    assert out.out.startswith("Site: sandbox (https://sandbox.zenodo.org), a test")
    assert f"Made the draft {_DEPOSIT}; the project records it" in out.out
    (row,) = read_deposits(project)
    assert (row.deposit_id, row.site, row.state) == (_DEPOSIT, "sandbox", "draft")
    assert row.manifest_sha256 == _sha(package)

    assert main(["deposit", "upload", p, k, "--sandbox"]) == 0
    out = capsys.readouterr()
    seen += [out.out, out.err]
    assert out.out.startswith("Site: sandbox")
    assert f"The draft {_DEPOSIT} holds each file of the package complete" in out.out
    assert f"tether deposit publish {p} {k} {_DEPOSIT} --sandbox" in out.out
    assert "sent" in out.err  # the progress of the upload, on stderr

    assert main(["deposit", "reconcile", p, k, "--sandbox", "--json"]) == 0
    out = capsys.readouterr()
    seen += [out.out, out.err]
    report = json.loads(out.out)
    assert report["site"] == "sandbox" and report["deposit_id"] == _DEPOSIT
    assert report["reconciliation"]["whole"] and report["reconciliation"]["complete"] == list(
        _ORDER
    )

    assert main(["deposit", "publish", p, k, str(_DEPOSIT), "--sandbox"]) == 0
    out = capsys.readouterr()
    seen += [out.out, out.err]
    assert out.out.startswith("Site: sandbox")
    assert f"Published the draft {_DEPOSIT}: 10.5072/zenodo.{_DEPOSIT}" in out.out
    assert "A publication cannot be undone" in out.out
    assert "a test on the sandbox site" in out.out
    (row,) = read_deposits(project)
    assert row.state == "published" and not row.is_publication  # a sandbox record is a test
    assert (row.title, row.creators, row.publication_date) == (
        "A test package",
        ("Tester, A.",),
        "2026-12-12",
    )
    assert site.sites == ["sandbox"] * 4 and site.done()
    assert all(_TOKEN not in text for text in seen)


def _shell_words(line: str, folder: Path) -> list[str]:
    """The arguments that ``tether`` gets when ``line`` is pasted into the shell (#2006)."""
    line = line.strip()
    assert line.startswith("tether deposit ")
    if os.name != "nt":
        return shlex.split(line)[1:]
    script = folder / "words.py"
    script.write_text("import json, sys\nprint(json.dumps(sys.argv[1:]))\n", encoding="utf-8")
    program = _command_line(sys.executable, str(script))
    done = subprocess.run(  # noqa: S603 - a fixed cmd.exe and a line that Tether printed
        f'cmd.exe /d /s /c "{program} {line.removeprefix("tether ")}"',
        capture_output=True,
        text=True,
        check=True,
    )
    return json.loads(done.stdout)


def _next(out: str, folder: Path) -> list[str]:
    (line,) = [text for text in out.splitlines() if text.startswith("  next: ")]
    return _shell_words(line.removeprefix("  next: "), folder)


def test_each_next_command_runs_as_it_is_printed_for_paths_with_a_space(
    tmp_path: Path, token: str, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture
) -> None:
    """#2006, item 1: from the draft to the publication with the printed lines alone."""
    project, package = _setup(tmp_path / "Run 7")
    p, k, number = str(project), str(package), str(_DEPOSIT)
    meta = _metadata(tmp_path / "Run 7" / "metadata.json")
    site = _Site(monkeypatch, package, "cli-draft", "cli-upload", "cli-publish")
    assert main(["deposit", "draft", p, k, "--metadata", str(meta), "--sandbox"]) == 0
    upload = _next(capsys.readouterr().out, tmp_path)
    assert upload == ["deposit", "upload", p, k, "--deposit-id", number, "--sandbox"]
    assert main(upload) == 0
    out = capsys.readouterr().out
    assert "  warning: a publication cannot be undone" in out.splitlines()
    publish = _next(out, tmp_path)
    assert publish == ["deposit", "publish", p, k, number, "--sandbox"]
    assert main(publish) == 0
    assert site.done()


def test_the_recovery_command_of_a_publication_runs_as_it_is_printed(
    tmp_path: Path, token: str, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture
) -> None:
    """#2006, item 1: a lost answer, then the printed status command stores the record."""
    project, package = _setup(tmp_path / "Run 7")
    _with_draft(project, package)
    p, k, number = str(project), str(package), str(_DEPOSIT)
    site = _Site(monkeypatch, package, "publish-request-lost-not-published", "cli-status-published")
    assert main(["deposit", "publish", p, k, number, "--sandbox"]) == 1
    status = _shell_words(capsys.readouterr().err.splitlines()[-1], tmp_path)
    assert status == ["deposit", "status", p, "--package", k, "--deposit-id", number, "--sandbox"]
    assert main(status) == 0
    assert read_deposits(project)[0].state == "published" and site.done()


def test_the_recovery_command_of_a_draft_runs_as_it_is_printed(
    tmp_path: Path, token: str, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture
) -> None:
    """#2006, item 1: metadata that Zenodo refused leaves the command that sets it."""
    project, package = _setup(tmp_path / "Run 7")
    p, k, meta = str(project), str(package), str(_metadata(tmp_path / "Run 7" / "meta data.json"))

    def refuse(replay: _Replay) -> None:
        replay.exchanges[-1]["response"] = {"status": 400}

    _Site(monkeypatch, package, "cli-draft", change=refuse)
    given = ["deposit", "draft", p, k, "--metadata", meta]
    assert main([*given, "--sandbox"]) == 1
    printed = _shell_words(capsys.readouterr().err.splitlines()[-1], tmp_path)
    assert printed == [*given, "--deposit-id", str(_DEPOSIT), "--sandbox"]


def test_publish_needs_the_id_of_a_draft_of_this_project(
    tmp_path: Path, token: str, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture
) -> None:
    project, package = _setup(tmp_path)
    site = _Site(monkeypatch, package)
    p, k = str(project), str(package)

    with pytest.raises(SystemExit) as caught:  # no deposit id: argparse refuses
        main(["deposit", "publish", p, k, "--sandbox"])
    assert caught.value.code == 2
    with pytest.raises(SystemExit) as caught:
        main(["deposit", "publish", p, k, "0", "--sandbox"])
    assert caught.value.code == 2
    capsys.readouterr()

    assert main(["deposit", "publish", p, k, str(_DEPOSIT), "--sandbox"]) == 2
    err = capsys.readouterr().err
    assert "deposit publish (sandbox site)" in err
    assert f"deposit {_DEPOSIT} is not a draft of this project on the sandbox site" in err

    _with_draft(project, package, sha="0" * 64)  # a draft of another package
    assert main(["deposit", "publish", p, k, str(_DEPOSIT), "--sandbox"]) == 2
    assert "bound to another package" in capsys.readouterr().err
    # The draft is on the sandbox site, so the production site holds no such draft.
    assert main(["deposit", "publish", p, k, str(_DEPOSIT)]) == 2
    err = capsys.readouterr().err
    assert "(production site)" in err and "on the production site" in err
    assert site.sites == []  # no client was made: nothing was sent


def test_status_stores_a_publication_that_zenodo_shows(
    tmp_path: Path, token: str, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture
) -> None:
    """The read again after a lost answer (ADR-0169): the project stores the record."""
    project, package = _setup(tmp_path)
    _with_draft(project, package)
    site = _Site(monkeypatch, package, "cli-status-published")

    assert main(["deposit", "status", str(project), "--sandbox", "--package", str(package)]) == 0
    out = capsys.readouterr().out
    assert out.startswith("Site: sandbox")
    assert f"Deposit {_DEPOSIT}: published (stored now): 10.5072/zenodo.{_DEPOSIT}" in out
    (row,) = read_deposits(project)
    assert row.state == "published" and row.title == "A test package"

    # A published row never changes, so a second read sends no request.
    assert main(["deposit", "status", str(project), "--sandbox", "--json"]) == 0
    report = json.loads(capsys.readouterr().out)
    assert report["site"] == "sandbox"
    (state,) = report["deposits"]
    assert state["record"]["state"] == "published" and state["remote"] is None
    assert site.sites == ["sandbox"] and site.done()


def test_status_shows_a_publication_whose_file_list_cannot_be_read(
    tmp_path: Path, token: str, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture
) -> None:
    """#2006, item 4: the state and the DOI are shown, and nothing is stored."""
    project, package = _setup(tmp_path)
    _with_draft(project, package)
    site = _Site(monkeypatch, package, *["cli-status-files-unavailable"] * 2)
    args = ["deposit", "status", str(project), "--sandbox", "--package", str(package)]
    assert main(args) == 1
    out = capsys.readouterr().out
    assert f"Deposit {_DEPOSIT}: draft; Zenodo shows the deposit as published, but it was" in out
    assert "the list of its files could not be read: HTTP 503" in out
    assert f"  on Zenodo: done, 10.5072/zenodo.{_DEPOSIT}" in out.splitlines()
    assert main([*args, "--json"]) == 1
    (state,) = json.loads(capsys.readouterr().out)["deposits"]
    assert state["remote"]["published"] and state["remote"]["files"] == []
    assert state["remote"]["doi"] == f"10.5072/zenodo.{_DEPOSIT}"
    assert state["remote"]["files_error"].startswith("HTTP 503")
    assert not state["stored"] and read_deposits(project)[0].is_draft and site.done()


def _wrong_creators(replay: _Replay) -> None:
    replay.resources["published"]["metadata"]["creators"] = 42
    if replay.exchanges[-2]["request"]["method"] == "POST":
        replay.exchanges += [replay.exchanges[-1]] * 4  # each read after the publish request


def test_status_names_creators_of_the_wrong_shape(
    tmp_path: Path, token: str, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture
) -> None:
    """#2006, item 2: a row that names the error, not a ``TypeError`` that stops the command."""
    project, package = _setup(tmp_path)
    _with_draft(project, package)
    _Site(monkeypatch, package, "cli-status-published", change=_wrong_creators)
    assert main(["deposit", "status", str(project), "--sandbox", "--package", str(package)]) == 1
    assert "with a creators that is no list" in capsys.readouterr().out
    assert read_deposits(project)[0].is_draft


def test_a_publish_that_reads_creators_of_the_wrong_shape_names_the_status_command(
    tmp_path: Path, token: str, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture
) -> None:
    """#2006, item 2: the reads after the publish request report it as any other answer."""
    project, package = _setup(tmp_path)
    _with_draft(project, package)
    _Site(monkeypatch, package, "cli-publish", change=_wrong_creators)
    args = ["deposit", "publish", str(project), str(package), str(_DEPOSIT), "--sandbox"]
    assert main(args) == 1
    err = capsys.readouterr().err
    assert "with a creators that is no list" in err
    assert err.splitlines()[-1].startswith("  tether deposit status ")


_CLEAR, _TITLE, _RED = "\x1b[2J", "\x1b]0;x\x07", "\x1b[31m"  # terminal control sequences


def _as_text(value: str) -> str:
    """``value`` with its control characters as ``tether status`` shows them."""
    return value.replace("\x1b", "\\x1b").replace("\x07", "\\x07")


def _controls(replay: _Replay) -> None:
    """Answer from the production site, with control characters in the published record."""
    text = json.dumps([replay.site, replay.resources, replay.exchanges])
    text = text.replace("sandbox.zenodo.org", "zenodo.org")
    replay.site, replay.resources, replay.exchanges = json.loads(text)
    record = replay.resources["published"]
    record["doi"] += _CLEAR
    record["record_url"] += _TITLE
    record["metadata"]["title"] = f"µ package{_RED}"
    record["metadata"]["creators"] = [{"name": f"Tester, A.{_CLEAR}"}]


def _refusal(replay: _Replay) -> None:
    """Refuse the first request with a message that holds control characters."""
    message = f"No µ access.{_CLEAR}\r\nDeposit 7: published"
    replay.exchanges[0]["response"] = {"status": 403, "json": {"message": message}}
    del replay.exchanges[1:]


def test_publish_and_status_show_a_control_character_as_text(
    tmp_path: Path, token: str, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture
) -> None:
    """#2350: the DOI, the URL and the citation of a record cannot act on the terminal."""
    project, package = _setup(tmp_path)
    _with_draft(project, package, site="production")
    p, k = str(project), str(package)
    site = _Site(monkeypatch, package, "cli-publish", change=_controls)
    doi, url = f"10.5072/zenodo.{_DEPOSIT}{_CLEAR}", f"https://zenodo.org/records/1021{_TITLE}"
    citation = f"Tester, A.{_CLEAR} (2026): µ package{_RED}. Version 1. Zenodo. "

    assert main(["deposit", "publish", p, k, str(_DEPOSIT)]) == 0
    published = capsys.readouterr().out.splitlines()
    assert published[1] == _as_text(f"Published the draft {_DEPOSIT}: {doi}, {url}")
    assert main(["deposit", "status", p]) == 0
    status = capsys.readouterr().out.splitlines()
    assert status[1] == _as_text(f"Deposit {_DEPOSIT}: published: {doi}, {url}")
    assert published[-1] == status[-1]
    assert status[-1].startswith(_as_text(f"  citation: {citation}"))
    assert status[-1].endswith(_as_text(f"https://doi.org/{doi}"))
    assert all(line.isprintable() for line in (*published, *status))

    # The JSON output keeps each value as it is stored.
    assert main(["deposit", "status", p, "--json"]) == 0
    (state,) = json.loads(capsys.readouterr().out)["deposits"]
    row = state["record"]
    assert (row["doi"], row["record_url"], row["title"]) == (doi, url, f"µ package{_RED}")
    assert row["creators"] == [f"Tester, A.{_CLEAR}"]

    # The refusal of a second publication names the stored DOI.
    assert main(["deposit", "publish", p, k, str(_DEPOSIT)]) == 2
    err = capsys.readouterr().err
    assert f"is published ({_as_text(doi)})" in err and err.removesuffix("\n").isprintable()
    assert site.done()


def test_a_refusal_with_a_control_character_is_shown_as_text(
    tmp_path: Path, token: str, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture
) -> None:
    """#2350: a message of Zenodo is one line of text in the row, and in the publish error."""
    project, package = _setup(tmp_path)
    _with_draft(project, package)
    p, k = str(project), str(package)
    site = _Site(monkeypatch, package, *["cli-status-draft"] * 3, change=_refusal)
    message = "HTTP 403: No µ access.\\x1b[2J\\r\\nDeposit 7: published"

    assert main(["deposit", "status", p, "--sandbox"]) == 1
    _site_shown, row = capsys.readouterr().out.splitlines()
    assert row.startswith(f"Deposit {_DEPOSIT}: draft; ") and row.endswith(message)
    assert row.isprintable()
    assert main(["deposit", "status", p, "--sandbox", "--json"]) == 1
    (state,) = json.loads(capsys.readouterr().out)["deposits"]
    assert state["error"].endswith(f"No µ access.{_CLEAR}\r\nDeposit 7: published")

    assert main(["deposit", "publish", p, k, str(_DEPOSIT), "--sandbox"]) == 1
    (line,) = capsys.readouterr().err.splitlines()
    assert line.endswith(message) and line.isprintable()
    assert site.done()


def test_status_shows_a_control_character_of_the_state_as_text(
    tmp_path: Path, token: str, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture
) -> None:
    """#2350: the state that Zenodo gives for a draft cannot act on the terminal."""
    project, package = _setup(tmp_path)
    _with_draft(project, package)

    def change(replay: _Replay) -> None:
        replay.resources["draft_meta"]["state"] = f"inprogress{_CLEAR}"

    site = _Site(monkeypatch, package, "cli-status-draft", change=change)
    assert main(["deposit", "status", str(project), "--sandbox"]) == 0
    row = f"Deposit {_DEPOSIT}: draft; Zenodo shows inprogress\\x1b[2J, 1 files"
    assert capsys.readouterr().out.splitlines()[1:] == [row]
    assert site.done()


def test_the_status_command_of_a_publish_error_keeps_its_path(
    tmp_path: Path, token: str, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture
) -> None:
    """#2350: the error is escaped, and the command to run later still names the project."""
    project, package = _setup(tmp_path / "Run\N{NO-BREAK SPACE}7")
    _with_draft(project, package)

    def change(replay: _Replay) -> None:
        replay.resources["published"].update(submitted=False, state=f"waiting{_CLEAR}")
        replay.exchanges += [replay.exchanges[-1]] * 4  # each read after the publish request
        replay.exchanges[-1] = {
            "request": replay.exchanges[-1]["request"],
            "response": {"status": 403, "json": {"message": f"Not now.{_CLEAR}"}},
        }

    site = _Site(monkeypatch, package, "cli-publish", change=change)
    p, k, number = str(project), str(package), str(_DEPOSIT)
    assert main(["deposit", "publish", p, k, number, "--sandbox"]) == 1
    error, command = capsys.readouterr().err.splitlines()
    assert "HTTP 403: Not now.\\x1b[2J" in error and error.isprintable()
    words = _shell_words(command, tmp_path)
    assert words == ["deposit", "status", p, "--package", k, "--deposit-id", number, "--sandbox"]
    assert site.done()


def _form(name: str, project: Path, package: Path, folder: Path) -> list[str]:
    """The arguments of ``tether deposit name`` on the sandbox site."""
    given = ["deposit", name, str(project), str(package)]
    if name == "draft":
        given += ["--metadata", str(_metadata(folder / "metadata.json"))]
    return [*given, "--sandbox"]


@pytest.mark.parametrize("name", ["draft", "upload", "reconcile"])
def test_a_refusal_of_zenodo_is_one_line_of_text_in_each_form(
    name: str,
    tmp_path: Path,
    token: str,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture,
) -> None:
    """#2411: a message of Zenodo cannot act on the terminal, and printable text stays."""
    project, package = _setup(tmp_path)
    if name != "draft":
        _with_draft(project, package)
    site = _Site(monkeypatch, package, f"cli-{name}", change=_refusal)
    assert main(_form(name, project, package, tmp_path)) == 1
    (line,) = capsys.readouterr().err.splitlines()
    assert line.startswith(f"tether deposit {name} (sandbox site): ") and line.isprintable()
    assert line.endswith("HTTP 403: No µ access.\\x1b[2J\\r\\nDeposit 7: published")
    assert site.done()


def _extra_file(replay: _Replay) -> None:
    """Add a file whose name holds a control character to each recorded file list."""
    extra = {"id": "extra", "filename": f"µ{_CLEAR}", "filesize": 1, "checksum": "0" * 32}
    for exchange in replay.exchanges:
        if exchange["request"]["url"].endswith("/files"):
            exchange["response"]["json"].append(extra)


@pytest.mark.parametrize("name", ["upload", "reconcile"])
def test_a_file_name_of_zenodo_is_shown_as_text(
    name: str,
    tmp_path: Path,
    token: str,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture,
) -> None:
    """#2411: the name of a file that is not in the package comes from Zenodo."""
    project, package = _setup(tmp_path)
    _with_draft(project, package)
    site = _Site(monkeypatch, package, *[f"cli-{name}"] * 2, change=_extra_file)
    args = _form(name, project, package, tmp_path)
    assert main(args) == 3
    lines = capsys.readouterr().out.splitlines()
    assert lines[-1] == "  not in the package: µ\\x1b[2J"
    assert all(line.isprintable() for line in lines)
    if name == "reconcile":  # the JSON output keeps the name
        assert main([*args, "--json"]) == 3
        report = json.loads(capsys.readouterr().out)
        assert report["reconciliation"]["extra"] == [f"µ{_CLEAR}"] and site.done()


@pytest.mark.parametrize("recorded", [True, False])
def test_the_command_of_a_draft_error_keeps_its_path(
    recorded: bool,  # noqa: FBT001 - a test parameter
    tmp_path: Path,
    token: str,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture,
) -> None:
    """#2411: the error is escaped, and the command to run later still names each path."""
    folder = tmp_path / "Run\N{NO-BREAK SPACE}7"
    project, package = _setup(folder)

    def change(replay: _Replay) -> None:
        refused = {"status": 403, "json": {"message": f"Not now.{_CLEAR}"}}
        replay.exchanges[-1]["response"] = refused

    def not_recorded(*args: object) -> None:
        raise OSError(f"Not now.{_CLEAR}")

    if not recorded:
        monkeypatch.setattr("tether.project.deposits.record_draft", not_recorded)
    _Site(monkeypatch, package, "cli-draft", change=change)
    given = _form("draft", project, package, folder)
    assert main(given) == 1
    error, command = capsys.readouterr().err.splitlines()
    assert "Not now.\\x1b[2J" in error and error.isprintable()
    words = [*given[:-1], "--deposit-id", str(_DEPOSIT), "--sandbox"]
    assert _shell_words(command, tmp_path) == words


def test_the_errors_of_a_metadata_file_keep_one_line_each(
    tmp_path: Path, token: str, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture
) -> None:
    """#2411: the escaping leaves the line breaks between the errors of the file."""
    folder = tmp_path / "Run\N{NO-BREAK SPACE}7"
    project, package = _setup(folder)
    args = _form("draft", project, package, folder)
    _metadata(folder / "metadata.json", title="", description="")
    _Site(monkeypatch, package)
    assert main(args) == 2
    head, *errors = capsys.readouterr().err.splitlines()
    assert "Run\\xa07" in head and head.endswith("has errors, so nothing was sent:")
    names = ("title", "description")
    assert errors == [f"  {name}: give the {name} of the record" for name in names]


# --- the deposit steps of a recipe (#2454) ----------------------------------------------------


def _recipe_of(name: str, project: Path, package: Path, folder: Path) -> str:
    """The path of a recipe with one step, ``deposit name`` on the sandbox site."""
    fields: dict[str, object] = {"project": str(project), "package": str(package), "sandbox": True}
    if name == "draft":
        fields["metadata"] = str(_metadata(folder / "metadata.json"))
    path = folder / "recipe.json"
    path.write_text(_recipe(_step(f"deposit {name}", **fields)), encoding="utf-8")
    return str(path)


@pytest.mark.parametrize("name", ["draft", "upload", "reconcile"])
def test_tether_run_and_status_show_a_refusal_of_zenodo_as_one_line_of_text(
    name: str,
    tmp_path: Path,
    token: str,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture,
) -> None:
    project, package = _setup(tmp_path)
    if name != "draft":
        _with_draft(project, package)
    site = _Site(monkeypatch, package, f"cli-{name}", change=_refusal)
    refusal = "HTTP 403: No µ access.\\x1b[2J\\r\\nDeposit 7: published"

    assert main(["run", _recipe_of(name, project, package, tmp_path)]) == 1
    out, err = capsys.readouterr()
    line = out.removesuffix("\n")
    assert line.startswith(f"step 1/1 deposit {name}: failed: ") and line.endswith(refusal)
    assert line.isprintable() and err.removesuffix("\n").isprintable()
    assert site.done()
    if name == "reconcile":  # it only reads the project, so the project stores no job
        return

    assert main(["status", str(project)]) == 0
    lines = capsys.readouterr().out.removesuffix("\n").split("\n")
    assert all(line.isprintable() for line in lines)
    (job,) = [line for line in lines if f" deposit {name}: failed, " in line]
    assert job.endswith(refusal)
    assert main(["status", "--json", str(project)]) == 0  # the stored error does not change
    (stored,) = json.loads(capsys.readouterr().out)["jobs"]
    assert stored["error"].endswith(f"No µ access.{_CLEAR}\r\nDeposit 7: published")


@pytest.mark.parametrize("recorded", [True, False])
def test_tether_run_keeps_the_command_of_a_draft_error_as_it_is_quoted(
    recorded: bool,  # noqa: FBT001 - a test parameter
    tmp_path: Path,
    token: str,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture,
) -> None:
    folder = tmp_path / "Run\N{NO-BREAK SPACE}7"
    project, package = _setup(folder)

    def change(replay: _Replay) -> None:
        refused = {"status": 403, "json": {"message": f"Not now.{_CLEAR}"}}
        replay.exchanges[-1]["response"] = refused

    def not_recorded(*args: object) -> None:
        raise OSError(f"Not now.{_CLEAR}")

    if not recorded:
        monkeypatch.setattr("tether.project.deposits.record_draft", not_recorded)
    _Site(monkeypatch, package, "cli-draft", change=change)
    recipe = _recipe_of("draft", project, package, folder)
    assert main(["run", recipe]) == 1
    out, err = capsys.readouterr()
    error, command = out.splitlines()
    assert "Not now.\\x1b[2J" in error and error.isprintable()
    metadata = str(folder / "metadata.json")
    assert _shell_words(command, tmp_path) == [
        "deposit", "draft", str(project), str(package), "--metadata", metadata,
        "--deposit-id", str(_DEPOSIT), "--sandbox",
    ]  # fmt: skip
    resume = err.removesuffix("\n").rpartition(" continue with ")[2]
    assert _split_as_the_shell_does(resume) == ["tether", "run", recipe, "--resume"]

    # tether status shows the whole error, with the command, on the line of the job.
    assert main(["status", str(project)]) == 0
    lines = capsys.readouterr().out.removesuffix("\n").split("\n")
    assert all(line.isprintable() for line in lines)
    (job,) = [line for line in lines if " deposit draft: failed, " in line]
    assert "Not now.\\x1b[2J" in job and "\\n  tether deposit draft " in job


def test_a_stop_of_tether_run_is_shown_as_text_and_its_commands_keep_their_paths(
    tmp_path: Path, token: str, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture
) -> None:
    folder = tmp_path / "Run\N{NO-BREAK SPACE}7"
    project, package = _setup(folder)
    report = str(folder / "gamma.json")

    def stop(request: Any, **_observers: object) -> None:
        raise ApprovalStop(
            "gamma.approve", "c 1", project=request.project, report=report, reason=f"no{_CLEAR}"
        )

    _replace_run(monkeypatch, "deposit upload", stop)
    recipe = _recipe_of("upload", project, package, folder)
    assert main(["run", recipe]) == 4
    out, err = capsys.readouterr()
    why = "stopped at approval step 'gamma.approve' for 'c 1': no\\x1b[2J"
    assert out == f"step 1/1 deposit upload: stopped: {why}\n"
    first, _evidence, approve, resume = err.splitlines()
    assert first == f"tether run: {why}."
    assert _split_as_the_shell_does(approve.removeprefix("  approve:  ")) == [
        "tether", "approve", str(project), "gamma.approve", "--subject", "c 1", "--report", report,
    ]  # fmt: skip
    assert _split_as_the_shell_does(resume.removeprefix("  continue: ")) == [
        "tether", "run", recipe, "--resume",
    ]  # fmt: skip


def test_the_plan_of_tether_run_is_shown_as_text(
    tmp_path: Path, capsys: pytest.CaptureFixture
) -> None:
    """The plan of a resumed run holds the message of a skipped step, and the paths."""
    project, package = _setup(tmp_path / "Run\N{NO-BREAK SPACE}7")
    recipe = _recipe_of("upload", project, package, tmp_path)
    assert main(["run", recipe, "--dry-run"]) == 0
    lines = capsys.readouterr().out.splitlines()
    assert all(line.isprintable() for line in lines)
    assert any(line.startswith("  project: ") and "Run\\xa07" in line for line in lines)


def test_status_shows_a_draft_as_zenodo_shows_it(
    tmp_path: Path, token: str, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture
) -> None:
    project, package = _setup(tmp_path)
    _with_draft(project, package)
    site = _Site(monkeypatch, package, "cli-status-draft")
    assert main(["deposit", "status", str(project), "--sandbox", "--deposit-id", "1021"]) == 0
    out = capsys.readouterr().out
    assert f"Deposit {_DEPOSIT}: draft; Zenodo shows inprogress, 1 files" in out
    assert read_deposits(project)[0].state == "draft"
    assert site.done()
    assert main(["deposit", "status", str(project), "--sandbox", "--deposit-id", "7"]) == 2
    assert "holds no deposit 7 on the sandbox site" in capsys.readouterr().err


def test_production_is_the_site_without_sandbox(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture
) -> None:
    project, package = _setup(tmp_path)
    meta = _metadata(tmp_path / "metadata.json")
    sites: list[str] = []

    def no_token(site: str) -> ZenodoClient:
        sites.append(site)
        raise TokenMissing(f"No Zenodo token for the {site} site.")

    monkeypatch.setattr(service, "_client", no_token)
    assert main(["deposit", "draft", str(project), str(package), "--metadata", str(meta)]) == 2
    assert "tether deposit draft (production site): No Zenodo token" in capsys.readouterr().err
    assert sites == ["production"]

    held = Project.open(project)
    held.acquire_lock()
    try:
        record_draft(held, Draft("production", 4242, "https://b", _sha(package)))
        publication = Publication(
            "production", 4242, 4242, "10.5281/zenodo.4242", "10.5281/zenodo.4241",
            "https://zenodo.org/records/4242", "1", _sha(package), "2026-12-13T00:00:00+00:00",
        )  # fmt: skip
        record_publication(
            held,
            publication,
            title="A test package",
            creators=("Tester, A.",),
            publication_date="2026-12-13",
        )
    finally:
        held.release_lock()
    assert main(["deposit", "status", str(project)]) == 0
    out = capsys.readouterr().out
    assert out.startswith("Site: production (https://zenodo.org)")
    assert "citation: Tester, A. (2026): A test package." in out
    assert sites == ["production"]  # a published row needs no client


def test_a_missing_token_is_named_and_its_value_never_printed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture
) -> None:
    """The real client reads the token as #954 says; without one, nothing is sent."""
    project, package = _setup(tmp_path)
    _with_draft(project, package)
    monkeypatch.delenv(TOKEN_VARIABLE, raising=False)
    assert main(["deposit", "upload", str(project), str(package), "--sandbox"]) == 2
    err = capsys.readouterr().err
    assert "tether deposit upload (sandbox site)" in err and TOKEN_VARIABLE in err


def test_a_metadata_file_with_an_error_sends_nothing(
    tmp_path: Path, token: str, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture
) -> None:
    project, package = _setup(tmp_path)
    meta = _metadata(tmp_path / "metadata.json", title="")
    site = _Site(monkeypatch, package)
    args = ["deposit", "draft", str(project), str(package), "--metadata", str(meta), "--sandbox"]
    assert main(args) == 2
    err = capsys.readouterr().err
    assert "has errors, so nothing was sent" in err and "title" in err
    assert site.sites == [] and read_deposits(project) == ()


def test_package_check_create_and_verify(tmp_path: Path, capsys: pytest.CaptureFixture) -> None:
    project = _project(tmp_path / "work")
    report = tmp_path / "report.json"
    assert main(["package", "check", str(project.path), "--report", str(report)]) == 0
    out = capsys.readouterr().out
    assert out.startswith("Sources: each is present and verified")
    assert f"Report: {report}" in out
    assert json.loads(report.read_text(encoding="utf-8"))["sources_ok"] is True

    folder = tmp_path / "pkg"
    assert main(["package", "create", str(project.path), "-o", str(folder)]) == 0
    out = capsys.readouterr().out
    assert out.startswith(f"Wrote the package {folder}: ")
    digest = hashlib.sha256((folder / "manifest.json").read_bytes()).hexdigest()
    assert f"manifest SHA-256: {digest}" in out
    assert main(["package", "create", str(project.path), "-o", str(folder)]) == 2
    assert "a package is written into a new folder" in capsys.readouterr().err

    assert main(["package", "verify", str(folder), "--json"]) == 0
    data = json.loads(capsys.readouterr().out)
    assert data["whole"] and data["problems"] == [] and data["manifest_sha256"] == digest
    (movie,) = (folder / "movies").rglob("movie.tif")
    movie.write_bytes(b"another movie")
    assert main(["package", "verify", str(folder)]) == 3
    assert "has 1 problem(s)" in capsys.readouterr().out
    (folder / "README.txt").write_bytes(b"\xff\xfe")  # not UTF-8 (#2006)
    assert main(["package", "verify", str(folder)]) == 3
    assert "  README.txt is not the README text of the manifest" in capsys.readouterr().out
    assert main(["package", "verify", str(tmp_path)]) == 2


def test_package_check_exits_3_for_a_missing_source(
    tmp_path: Path, capsys: pytest.CaptureFixture
) -> None:
    project = _project(tmp_path / "work")
    (tmp_path / "work" / "movie.tif").unlink()
    assert main(["package", "check", str(project.path), "--json"]) == 3
    data = json.loads(capsys.readouterr().out)
    assert data["sources_ok"] is False and len(data["missing"]) == 1
    assert main(["package", "check", str(project.path)]) == 3
    assert "  missing: " in capsys.readouterr().out
    assert main(["package", "create", str(project.path), "-o", str(tmp_path / "pkg")]) == 2
    assert "the package is not complete, so nothing was written" in capsys.readouterr().err
    assert not (tmp_path / "pkg").exists()


def test_package_check_reads_a_placeholder_only_with_the_download_option(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture
) -> None:
    """#1899: exit 3 while a cloud placeholder is listed; ``--download`` permits the read."""
    from tether.services import movie_locations  # noqa: PLC0415

    project = _project(tmp_path / "work")
    movie = tmp_path / "work" / "movie.tif"
    monkeypatch.setattr(movie_locations, "is_placeholder", lambda p: Path(p) == movie)
    assert main(["package", "check", str(project.path)]) == 3
    out = capsys.readouterr().out
    assert "  not on this disk: chan.tether: movie.tif" in out and "give --download" in out
    assert f"downloads {movie.stat().st_size} bytes" in out
    assert main(["package", "check", str(project.path), "--download"]) == 0
    out = capsys.readouterr().out
    assert "not on this disk" not in out
    # Item 5: the size is compared with documented limits, not with the draft's storage.
    assert "An estimate under the limits read on 2026-12-11" in out


def test_package_create_downloads_a_placeholder_only_with_the_download_option(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture
) -> None:
    """#2204: exit 2 and nothing written, unless ``--download`` permits the read."""
    from tether.services import movie_locations  # noqa: PLC0415

    project = _project(tmp_path / "work")
    movie = tmp_path / "work" / "movie.tif"
    monkeypatch.setattr(movie_locations, "is_placeholder", lambda p: Path(p) == movie)
    args = ["package", "create", str(project.path), "-o", str(tmp_path / "pkg")]
    assert main(args) == 2
    err = capsys.readouterr().err
    assert "  not on this disk: chan.tether: movie.tif" in err and "give --download" in err
    assert f"downloads {movie.stat().st_size} bytes" in err
    assert not (tmp_path / "pkg").exists()
    assert main([*args, "--download"]) == 0
    assert capsys.readouterr().out.startswith(f"Wrote the package {tmp_path / 'pkg'}: ")


# --- the token (#956) ------------------------------------------------------------------------


class _Keyring:
    """A credential store in memory."""

    def __init__(self) -> None:
        self.held: dict[tuple[str, str], str] = {}

    def set_password(self, service: str, username: str, password: str) -> None:
        self.held[service, username] = password

    def get_password(self, service: str, username: str) -> str | None:
        return self.held.get((service, username))

    def delete_password(self, service: str, username: str) -> None:
        del self.held[service, username]


@pytest.fixture
def keyring(monkeypatch: pytest.MonkeyPatch) -> _Keyring:
    found = _Keyring()
    monkeypatch.setattr(token_store, "_os_store", lambda: ("the test store", found))
    monkeypatch.delenv(TOKEN_VARIABLE, raising=False)
    return found


def test_the_token_command_keeps_tests_and_removes_the_token(
    tmp_path: Path, keyring: _Keyring, monkeypatch: pytest.MonkeyPatch, capsys
) -> None:
    prompts: list[str] = []
    monkeypatch.setattr(getpass, "getpass", lambda prompt: prompts.append(prompt) or f"{_TOKEN}\n")
    assert main(["deposit", "token", "store", "--sandbox"]) == 0
    assert keyring.held == {(token_store.SERVICES["sandbox"], token_store.ACCOUNT): _TOKEN}
    assert prompts == ["Token of sandbox.zenodo.org (it does not show): "]
    out, err = capsys.readouterr()
    assert out.startswith("Site: sandbox") and "The token is in the test store." in out
    assert _TOKEN not in out + err + prompts[0]

    assert main(["deposit", "token", "test"]) == 2  # the production site has no token
    assert "No Zenodo token for the production site" in capsys.readouterr().err

    def one_request(replay: _Replay) -> None:
        listed = {"method": "GET", "url": "/api/deposit/depositions?size=1"}
        replay.exchanges = [{"request": listed, "response": {"status": 200, "json": []}}]

    site = _Site(monkeypatch, tmp_path, "cli-draft", change=one_request)
    assert main(["deposit", "token", "test", "--sandbox"]) == 0
    assert "Zenodo accepts the token" in capsys.readouterr().out and site.done()

    monkeypatch.setenv(TOKEN_VARIABLE, "another")
    assert main(["deposit", "token", "remove", "--sandbox"]) == 0
    out = capsys.readouterr().out
    assert keyring.held == {} and "is removed" in out and f"{TOKEN_VARIABLE} is set" in out
    assert main(["deposit", "token", "remove", "--sandbox"]) == 0
    assert "held no token" in capsys.readouterr().out


@pytest.mark.parametrize(
    "words",
    [
        [_TOKEN],
        ["store", _TOKEN],
        ["store", "--token", _TOKEN],
        ["store", f"--token={_TOKEN}"],
        ["--token"],
        [],
    ],
)
def test_a_token_on_the_command_line_is_refused_and_not_repeated(
    words: list[str], keyring: _Keyring, monkeypatch: pytest.MonkeyPatch, capsys
) -> None:
    def ask(_prompt: str) -> str:
        raise AssertionError("the command asked for a token that it refused")

    monkeypatch.setattr(getpass, "getpass", ask)
    assert main(["deposit", "token", *words, "--sandbox"]) == 2
    out, err = capsys.readouterr()
    assert "The token is never an argument" in err and _TOKEN not in out + err
    assert keyring.held == {}


def test_a_terminal_that_cannot_hide_the_token_is_refused(
    keyring: _Keyring, monkeypatch: pytest.MonkeyPatch, capsys
) -> None:
    def shows(_prompt: str) -> str:
        warnings.warn("Can not control echo", getpass.GetPassWarning, stacklevel=1)
        return _TOKEN

    monkeypatch.setattr(getpass, "getpass", shows)
    assert main(["deposit", "token", "store"]) == 2
    out, err = capsys.readouterr()
    assert "cannot hide the token" in err and _TOKEN not in out + err and keyring.held == {}


def test_a_refused_token_is_named_and_not_repeated(
    tmp_path: Path, keyring: _Keyring, monkeypatch: pytest.MonkeyPatch, token: str, capsys
) -> None:
    def refused(replay: _Replay) -> None:
        listed = {"method": "GET", "url": "/api/deposit/depositions?size=1"}
        replay.exchanges = [{"request": listed, "response": {"status": 401}}]

    _Site(monkeypatch, tmp_path, "cli-draft", change=refused)
    assert main(["deposit", "token", "test", "--sandbox"]) == 1
    monkeypatch.setattr(getpass, "getpass", lambda _prompt: f"two words {_TOKEN}")
    assert main(["deposit", "token", "store", "--sandbox"]) == 2
    out, err = capsys.readouterr()
    assert "401" in err and "The token is empty or holds a character" in err
    assert _TOKEN not in out + err and keyring.held == {}


def test_the_client_names_each_file_before_it_sends_it(
    tmp_path: Path, token: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """#956, on the recorded answers: the window shows the file under way."""
    project, package = _setup(tmp_path)
    _with_draft(project, package)
    _Site(monkeypatch, package, "cli-upload")
    seen: list[Any] = []
    result = service.run_upload(
        service.DepositUploadRequest(project=str(project), package=str(package), sandbox=True),
        on_file=seen.append,
        progress=lambda sent, total: seen.append(sent),
    )
    named = [name for name in seen if isinstance(name, str)]
    assert result.reconciliation.whole and named == [n for n in _ORDER if n in named] and named
    assert isinstance(seen[0], str)  # the name comes before its first byte


def test_a_publication_is_bound_to_the_metadata_that_was_read(
    tmp_path: Path, token: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """#956: another person can edit the draft on the website before the confirmation."""
    project, package = _setup(tmp_path)
    _with_draft(project, package)
    site = _Site(monkeypatch, package, "cli-publish")
    given = {"sandbox": True, "metadata": {"title": "What the person read"}}
    with pytest.raises(CommandFailed, match="is not the one that you read"):
        service.publish(str(project), str(package), _DEPOSIT, **given)
    assert [method for method, _url in site.replays[0].sent if method == "POST"] == []
    assert read_deposits(project)[0].is_draft
