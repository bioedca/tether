# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""The privacy page says what a deposit sends, where, when, and where the token is (#959).

``docs/privacy.md`` has a section *A deposit on Zenodo*. It is the public promise about the
one source of network requests besides the check for a newer release. These tests hold it to
the deposit client of #953 ([`tether.deposit.zenodo`][], ADR-0169) and the token store of #954
([`tether.deposit.token_store`][]):

* the opening and the section *The desktop application* name the deposit as a source of
  requests and link the section;
* the section names each site of [`SITES`][tether.deposit.zenodo.SITES], and the requests of a
  client of each site go to that host only;
* the section names each header that the client sets, with its value where the page gives
  one, and the client sets no other header;
* ``tether package`` sends nothing: its modules import no network library;
* the section names the variable, each credential store, each entry and its user name;
* the removal block calls ``delete_token`` and prints what the page says, on stores in memory;
* the section says that a published record cannot be deleted, and names the sandbox;
* the section links the tests of #953 and #954 and this module, and each file exists.

The client's own behaviour (no redirect, no other host, no token in any text) is pinned by
``tests/test_deposit_zenodo.py`` and ``tests/test_deposit_token_store.py``, which the page
cites. No test here opens a socket or reaches the credential store of the computer.
"""

from __future__ import annotations

import argparse
import ast
import contextlib
import io
import re
import socket
import sys
from pathlib import Path
from urllib.parse import urlsplit

import pytest

from tether.cli import build_parser
from tether.deposit import token_store
from tether.deposit.token_store import ACCOUNT, SERVICES
from tether.deposit.zenodo import (
    SITES,
    TOKEN_VARIABLE,
    USER_AGENT,
    DepositError,
    Draft,
    ZenodoClient,
)

_REPO = Path(__file__).resolve().parents[1]
PRIVACY = _REPO / "docs" / "privacy.md"
SRC = _REPO / "src" / "tether"
SECTION = "A deposit on Zenodo"
ANCHOR = "#a-deposit-on-zenodo"
#: A token made at run time, so that no token text is in this file as one string.
_TOKEN = "-".join(("tether", "docs", "privacy", "959"))
#: The tests that the page cites, and this module.
CITED_TESTS = (
    "tests/test_deposit_zenodo.py",
    "tests/test_deposit_token_store.py",
    "tests/test_docs_privacy_deposit.py",
)
#: The modules of ``tether package``: the page says that they send nothing.
PACKAGE_MODULES = ("project/package.py", "project/package_check.py", "services/package.py")
NETWORK_MODULES = ("urllib", "http", "socket", "ssl", "requests", "tether.deposit.zenodo")

# Python-Markdown's fenced_code matches fences at column zero only, so this is what renders.
_FENCE_RE = re.compile(
    r"^(?P<fence>`{3,})(?P<lang>[\w+-]*)[ ]*\n(?P<code>.*?)^(?P=fence)[ ]*$", re.M | re.S
)


def _text() -> str:
    return PRIVACY.read_text(encoding="utf-8")


def _section(title: str) -> str:
    """The Markdown of the ``## title`` section, up to the next ``## `` heading."""
    _, found, rest = _text().partition(f"\n## {title}\n")
    assert found, f"docs/privacy.md has no section {title!r}"
    return rest.split("\n## ", 1)[0]


def _flat(markdown: str) -> str:
    return " ".join(markdown.split())


@pytest.fixture(autouse=True)
def _no_network(monkeypatch: pytest.MonkeyPatch) -> None:
    def refuse(*args: object, **kwargs: object) -> None:
        raise AssertionError("a test of the privacy page tried to use the network")

    monkeypatch.setattr(socket, "create_connection", refuse)
    monkeypatch.setattr(socket.socket, "connect", refuse)


class _Recorder:
    """An opener that records each request it is given and fails it, as an offline one would."""

    def __init__(self) -> None:
        self.requests: list[object] = []

    def open(self, request: object, timeout: float) -> object:
        self.requests.append(request)
        raise OSError("offline")


def _requests(site: str, monkeypatch: pytest.MonkeyPatch) -> list[object]:
    """The requests of a client of ``site``: one read, and one request with a JSON body."""
    monkeypatch.setenv(TOKEN_VARIABLE, _TOKEN)
    recorder = _Recorder()
    client = ZenodoClient(site, opener=recorder, attempts=1, sleep=lambda _s: None)
    with pytest.raises(DepositError):
        client.read_deposit(1021)
    with pytest.raises(DepositError):
        client.set_metadata(Draft(site, 1021, "", "0" * 64), {"title": "A test"})
    assert len(recorder.requests) == 2
    return recorder.requests


def test_the_opening_and_the_application_section_name_the_deposit() -> None:
    opening = _flat(_text().split("\n## ", 1)[0])
    assert "it sends your data only in a deposit that you start." in opening
    assert f"[A deposit on Zenodo]({ANCHOR})" in opening
    application = _flat(_section("The desktop application"))
    assert f"({ANCHOR})" in application
    assert "A deposit does not depend on this answer." in application


@pytest.mark.parametrize("site", sorted(SITES))
def test_each_request_goes_to_the_site_that_the_page_names(
    site: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    section = _flat(_section(SECTION))
    assert f"`{SITES[site]}`" in section
    host = urlsplit(SITES[site]).hostname
    for request in _requests(site, monkeypatch):
        parts = urlsplit(request.full_url)
        assert (parts.scheme, parts.hostname) == ("https", host), request.full_url
    assert "it follows no redirect" in section


@pytest.mark.parametrize("site", sorted(SITES))
def test_the_page_names_each_header_that_the_client_sets(
    site: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    section = _flat(_section(SECTION))
    read, write = _requests(site, monkeypatch)
    sent = {name.lower(): value for name, value in read.header_items()}
    assert sorted(sent) == ["accept", "authorization", "user-agent"]
    assert f"`Accept: {sent['accept']}`" in section
    assert sent["authorization"] == f"Bearer {_TOKEN}"
    assert "your personal access token in the `Authorization` header" in section
    assert sent["user-agent"] == USER_AGENT
    assert f"`{USER_AGENT}`" in section
    # A request with a body adds its type, and nothing else.
    with_body = {name.lower() for name, _ in write.header_items()}
    assert with_body - set(sent) == {"content-type"}
    assert "A request with a body also gives its type." in section


def _imports(path: Path) -> set[str]:
    found = set()
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(node, ast.Import):
            found |= {alias.name for alias in node.names}
        elif isinstance(node, ast.ImportFrom) and node.module:
            found.add(node.module)
    return found


@pytest.mark.parametrize("module", PACKAGE_MODULES)
def test_tether_package_sends_nothing(module: str) -> None:
    section = _flat(_section(SECTION))
    assert "`tether package` writes a folder on your computer and sends nothing." in section
    for name in _imports(SRC / module):
        assert not any(name == net or name.startswith(f"{net}.") for net in NETWORK_MODULES), (
            f"{module} imports {name}; docs/privacy.md says tether package sends nothing"
        )


def test_the_page_names_each_form_that_sends() -> None:
    (commands,) = (a for a in build_parser()._actions if isinstance(a, argparse._SubParsersAction))
    deposit = commands.choices["deposit"]
    (forms,) = (a for a in deposit._actions if isinstance(a, argparse._SubParsersAction))
    section = _flat(_section(SECTION))
    assert set(forms.choices) == {"draft", "upload", "reconcile", "status", "publish", "token"}
    for form in forms.choices:
        assert f"`{form}`" in section or f"`tether deposit {form}`" in section, form


def test_the_page_says_where_the_token_is_kept() -> None:
    section = _flat(_section(SECTION))
    assert f"`{TOKEN_VARIABLE}`" in section
    for service in SERVICES.values():
        assert f"`{service}`" in section, service
    assert f"the user name `{ACCOUNT}`" in section
    for _, _, name in token_store._STORES:
        assert name.removeprefix("the ") in section, name
    assert "Tether never writes the token to a file." in section


class _MemoryStore:
    """A credential store in memory with a priority and the calls of a ``keyring`` backend.

    A call returns the store itself, as a class would return an object with the same entries.
    """

    def __init__(self, priority: float) -> None:
        self.priority = priority
        self.entries: dict[tuple[str, str], str] = {}

    def __call__(self) -> _MemoryStore:
        return self

    def get_password(self, service: str, username: str) -> str | None:
        return self.entries.get((service, username))

    def set_password(self, service: str, username: str, password: str) -> None:
        self.entries[(service, username)] = password

    def delete_password(self, service: str, username: str) -> None:
        del self.entries[(service, username)]


@pytest.fixture
def memory_stores(monkeypatch: pytest.MonkeyPatch) -> tuple[_MemoryStore, _MemoryStore]:
    """Two stores in memory in the place of each store of this computer (#2203).

    ``delete_token`` removes the token from each store that can run, so a replacement of the
    first store only would leave a second real store in reach.
    """
    stores = (_MemoryStore(5.0), _MemoryStore(4.9))
    here = sys.modules[__name__]
    monkeypatch.setattr(here, "_First", stores[0], raising=False)
    monkeypatch.setattr(here, "_Second", stores[1], raising=False)
    monkeypatch.setattr(
        token_store,
        "_STORES",
        ((__name__, "_First", "the first store"), (__name__, "_Second", "the second store")),
    )
    return stores


def test_the_removal_block_removes_the_token_as_the_page_says(
    memory_stores: tuple[_MemoryStore, _MemoryStore],
) -> None:
    markdown = _section(SECTION)
    blocks = [m.group("code") for m in _FENCE_RE.finditer(markdown) if m.group("lang") == "python"]
    assert len(blocks) == 1, "the section shows one Python block, the removal of the token"
    (code,) = blocks
    site = re.search(r'delete_token\("(\w+)"\)', code)
    assert site is not None and site.group(1) in SITES, code
    # Before the first write: the stores that can run here are the two that this test made.
    assert [store for _, store in token_store._found_stores()] == list(memory_stores)
    first, second = memory_stores
    entry = (SERVICES[site.group(1)], ACCOUNT)
    assert token_store.store_token(site.group(1), _TOKEN) == "the first store"
    second.entries[entry] = _TOKEN
    assert first.entries == second.entries == {entry: _TOKEN}
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        exec(compile(code, str(PRIVACY), "exec"), {"__name__": "privacy"})  # noqa: S102
    assert out.getvalue() == "True\n"
    assert first.entries == second.entries == {}
    section = _flat(markdown)
    assert "The line prints `True` when the store held a token." in section
    assert '`"production"`' in section


def test_the_page_says_a_publication_cannot_be_deleted_and_names_the_sandbox() -> None:
    section = _flat(_section(SECTION))
    assert "**A published record cannot be deleted.**" in section
    assert "So test each deposit on the sandbox first." in section
    assert "the description stays public" in section


@pytest.mark.parametrize("path", CITED_TESTS)
def test_the_page_cites_the_tests_of_the_deposit(path: str) -> None:
    section = _section(SECTION)
    assert f"(https://github.com/bioedca/tether/blob/main/{path})" in section
    assert (_REPO / path).is_file(), path
    for issue in (953, 954):
        assert f"(https://github.com/bioedca/tether/issues/{issue})" in section
