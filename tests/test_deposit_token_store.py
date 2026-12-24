# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""The Zenodo token in the credential store of the operating system (#954, ADR-0169).

The tests keep the token in a store in memory, so that they run on each CI machine, and no
test reaches the credential store of the computer that runs it. Two tests read the real
store classes of ``keyring`` without a request to the store. No test opens a socket.
"""

from __future__ import annotations

import importlib
import json
import logging
import socket
import subprocess
import sys
from pathlib import Path

import pytest

from tether.deposit import token_store
from tether.deposit.token_store import (
    ACCOUNT,
    SERVICES,
    CredentialStoreError,
    NoCredentialStore,
    delete_token,
    read_token,
    store_token,
)
from tether.deposit.zenodo import SITES, TOKEN_VARIABLE, TokenMissing, ZenodoClient

_REAL_STORES = token_store._STORES
#: Three tokens, each made at run time so that no token text is in this file as one string.
_SANDBOX = "-".join(("tether", "sandbox", "stored", "954"))
_PRODUCTION = "-".join(("tether", "production", "stored", "954"))
_VARIABLE = "-".join(("tether", "variable", "value", "954"))
_TOKENS = (_SANDBOX, _PRODUCTION, _VARIABLE)


class _MemoryStore:
    """A credential store in memory with the three calls of a ``keyring`` backend."""

    def __init__(self) -> None:
        self.entries: dict[tuple[str, str], str] = {}
        self.refuse: str | None = None

    def _check(self, call: str, secret: str = "") -> None:
        if self.refuse == call:
            raise RuntimeError(f"the store is locked ({secret})")

    def get_password(self, service: str, username: str) -> str | None:
        self._check("get")
        return self.entries.get((service, username))

    def set_password(self, service: str, username: str, password: str) -> None:
        self._check("set", password)
        self.entries[(service, username)] = password

    def delete_password(self, service: str, username: str) -> None:
        self._check("delete")
        del self.entries[(service, username)]


@pytest.fixture(autouse=True)
def _isolated(monkeypatch: pytest.MonkeyPatch) -> None:
    """No store of this computer, no variable, and no socket."""

    def refuse(*args: object, **kwargs: object) -> None:
        raise AssertionError("a test of the token store tried to use the network")

    monkeypatch.setattr(token_store, "_STORES", ())
    monkeypatch.delenv(TOKEN_VARIABLE, raising=False)
    monkeypatch.setattr(socket, "create_connection", refuse)
    monkeypatch.setattr(socket.socket, "connect", refuse)


@pytest.fixture
def store(monkeypatch: pytest.MonkeyPatch) -> _MemoryStore:
    memory = _MemoryStore()
    monkeypatch.setattr(token_store, "_os_store", lambda: ("the test store", memory))
    return memory


def _holds_no_token(text: str) -> None:
    for token in _TOKENS:
        assert token not in text


# --- store, read, delete ------------------------------------------------------------------------


def test_each_site_has_its_own_entry_and_token(store: _MemoryStore) -> None:
    assert store_token("sandbox", _SANDBOX) == "the test store"
    store_token("production", f"  {_PRODUCTION}\n")
    assert store.entries == {
        (SERVICES["sandbox"], ACCOUNT): _SANDBOX,
        (SERVICES["production"], ACCOUNT): _PRODUCTION,
    }
    assert len(set(SERVICES.values())) == len(SITES)
    assert (read_token("sandbox"), read_token("production")) == (_SANDBOX, _PRODUCTION)
    assert delete_token("sandbox") is True
    assert delete_token("sandbox") is False
    with pytest.raises(TokenMissing, match=TOKEN_VARIABLE) as caught:
        read_token("sandbox")
    assert "the test store holds none" in str(caught.value)
    assert read_token("production") == _PRODUCTION


def test_a_new_token_replaces_the_old_one_of_its_site(store: _MemoryStore) -> None:
    store_token("sandbox", _PRODUCTION)
    store_token("sandbox", _SANDBOX)
    assert read_token("sandbox") == _SANDBOX
    assert list(store.entries) == [(SERVICES["sandbox"], ACCOUNT)]


def test_the_variable_takes_priority_for_either_site(
    store: _MemoryStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    store_token("sandbox", _SANDBOX)
    monkeypatch.setenv(TOKEN_VARIABLE, f" {_VARIABLE} ")
    assert read_token("sandbox") == _VARIABLE
    assert read_token("production") == _VARIABLE
    store.refuse = "get"
    assert read_token("sandbox") == _VARIABLE, "the store is not read when the variable is set"
    store.refuse = None
    assert delete_token("sandbox") is True
    assert read_token("sandbox") == _VARIABLE, "delete_token leaves the variable"
    monkeypatch.setenv(TOKEN_VARIABLE, "  ")
    with pytest.raises(TokenMissing, match=TOKEN_VARIABLE):
        read_token("sandbox")


@pytest.mark.parametrize("bad", ["\n", "\r\n", " ", "\t", "\x07", "\u00e9"])
def test_a_token_that_a_header_cannot_carry_is_refused_and_never_named(
    store: _MemoryStore, monkeypatch: pytest.MonkeyPatch, bad: str
) -> None:
    head, tail = "tether-test-value", "954-second-half"
    token = f"{head}{bad}{tail}"
    with pytest.raises(ValueError, match="Copy the token again") as refused:
        store_token("sandbox", token)
    assert head not in str(refused.value) and tail not in str(refused.value)
    assert store.entries == {}
    store.entries[(SERVICES["sandbox"], ACCOUNT)] = token
    with pytest.raises(TokenMissing, match="Keep the token in the store again") as caught:
        read_token("sandbox")
    assert head not in str(caught.value) and tail not in str(caught.value)
    monkeypatch.setenv(TOKEN_VARIABLE, token)
    with pytest.raises(TokenMissing, match=TOKEN_VARIABLE) as caught:
        read_token("sandbox")
    assert head not in str(caught.value) and tail not in str(caught.value)


@pytest.mark.parametrize("empty", ["", "  ", "\n"])
def test_an_empty_token_is_refused(store: _MemoryStore, empty: str) -> None:
    with pytest.raises(ValueError, match="empty"):
        store_token("sandbox", empty)
    assert store.entries == {}


def test_a_site_that_zenodo_does_not_have_is_refused(store: _MemoryStore) -> None:
    for call in (lambda: store_token("zenodo.org", _SANDBOX), lambda: read_token("Sandbox")):
        with pytest.raises(ValueError, match="site must be one of"):
            call()
    with pytest.raises(ValueError, match="site must be one of"):
        delete_token("")
    assert store.entries == {}


def test_a_refusal_of_the_store_names_the_variable_and_never_the_token(
    store: _MemoryStore,
) -> None:
    store.refuse = "set"
    with pytest.raises(CredentialStoreError, match=TOKEN_VARIABLE) as caught:
        store_token("sandbox", _SANDBOX)
    text = str(caught.value)
    assert text.startswith("The test store did not keep the sandbox token")
    assert "the store is locked (<token>)" in text
    _holds_no_token(text)
    assert caught.value.__cause__ is None and caught.value.__suppress_context__
    store.refuse = None
    store_token("sandbox", _SANDBOX)
    for call, action in (("get", read_token), ("delete", delete_token)):
        store.refuse = call
        with pytest.raises(CredentialStoreError, match=TOKEN_VARIABLE) as caught:
            action("sandbox")
        _holds_no_token(str(caught.value))
    store.refuse = None
    assert read_token("sandbox") == _SANDBOX


# --- a store that does not report a failure -----------------------------------------------------


class _SilentStore(_MemoryStore):
    """A store that drops a write or a delete and reports nothing, as KDE Wallet can."""

    def set_password(self, service: str, username: str, password: str) -> None:
        if self.refuse != "set":
            super().set_password(service, username, password)

    def delete_password(self, service: str, username: str) -> None:
        if self.refuse != "delete":
            super().delete_password(service, username)


def test_kde_wallet_is_read_back_after_a_write_and_a_delete(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """`DBusKeyring` of ``keyring`` 25.7.0 drops the return codes of both calls (#1993)."""
    (wallet,) = (name for _, cls, name in _REAL_STORES if cls == "DBusKeyring")
    memory = _SilentStore()
    monkeypatch.setattr(token_store, "_os_store", lambda: (wallet, memory))
    memory.refuse = "set"
    with pytest.raises(CredentialStoreError, match=TOKEN_VARIABLE) as caught:
        store_token("sandbox", _SANDBOX)
    assert str(caught.value).startswith(f"{wallet} did not keep the sandbox token")
    memory.refuse = None
    assert store_token("sandbox", _SANDBOX) == wallet
    memory.refuse = "set"
    with pytest.raises(CredentialStoreError) as caught:
        store_token("sandbox", _PRODUCTION)
    _holds_no_token(str(caught.value))
    assert read_token("sandbox") == _SANDBOX, "the entry still holds the old token"
    memory.refuse = "delete"
    with pytest.raises(CredentialStoreError, match=TOKEN_VARIABLE) as caught:
        delete_token("sandbox")
    assert str(caught.value).startswith(f"{wallet} did not remove the sandbox token")
    _holds_no_token(str(caught.value))
    memory.refuse = None
    assert delete_token("sandbox") is True
    assert memory.entries == {}


# --- two stores on this computer ----------------------------------------------------------------


class _RankedStore(_MemoryStore):
    """A store in memory with a priority. A call returns the store itself, as a class would
    return a new object that reads the same entries."""

    def __init__(self, priority: float) -> None:
        super().__init__()
        self.priority = priority

    def __call__(self) -> _RankedStore:
        return self


@pytest.fixture
def two_stores(monkeypatch: pytest.MonkeyPatch) -> tuple[_RankedStore, _RankedStore]:
    """Two stores that can both run here; the first has the higher priority."""
    stores = (_RankedStore(5.0), _RankedStore(4.9))
    here = sys.modules[__name__]
    monkeypatch.setattr(here, "_First", stores[0], raising=False)
    monkeypatch.setattr(here, "_Second", stores[1], raising=False)
    monkeypatch.setattr(
        token_store,
        "_STORES",
        ((__name__, "_First", "the first store"), (__name__, "_Second", "the second store")),
    )
    return stores


def test_delete_token_removes_the_token_from_each_store_that_can_run(
    two_stores: tuple[_RankedStore, _RankedStore],
) -> None:
    first, second = two_stores
    assert store_token("sandbox", _SANDBOX) == "the first store"
    store_token("production", _PRODUCTION)
    first.priority = 4.8
    assert store_token("sandbox", _PRODUCTION) == "the second store"
    assert delete_token("sandbox") is True
    first.priority = 5.0
    with pytest.raises(TokenMissing, match="the first store holds none"):
        read_token("sandbox")
    assert delete_token("sandbox") is False
    assert first.entries == {(SERVICES["production"], ACCOUNT): _PRODUCTION}
    assert second.entries == {}
    first.priority = 4.8
    assert delete_token("production") is True, "only the store of lower priority held it"
    assert first.entries == {}


@pytest.mark.parametrize("locked", [0, 1])
def test_a_store_that_refuses_a_delete_does_not_stop_the_other_store(
    two_stores: tuple[_RankedStore, _RankedStore], locked: int
) -> None:
    for each in two_stores:
        each.entries[(SERVICES["sandbox"], ACCOUNT)] = _SANDBOX
    two_stores[locked].refuse = "get"
    name = ("The first store", "The second store")[locked]
    with pytest.raises(CredentialStoreError, match=f"^{name} did not remove the sandbox token"):
        delete_token("sandbox")
    assert two_stores[1 - locked].entries == {}
    two_stores[locked].refuse = None
    assert delete_token("sandbox") is True
    assert two_stores[locked].entries == {}


# --- no store on this computer ------------------------------------------------------------------


def test_with_no_store_the_module_says_so_names_the_variable_and_writes_no_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    home = tmp_path / "home"
    home.mkdir()
    for name in ("HOME", "USERPROFILE", "APPDATA", "LOCALAPPDATA"):
        monkeypatch.setenv(name, str(home))
    for name in ("XDG_DATA_HOME", "XDG_CONFIG_HOME", "XDG_STATE_HOME", "XDG_CACHE_HOME"):
        monkeypatch.setenv(name, str(home / name.lower()))
    monkeypatch.chdir(tmp_path)
    for action in (lambda: store_token("sandbox", _SANDBOX), lambda: delete_token("sandbox")):
        with pytest.raises(NoCredentialStore, match=TOKEN_VARIABLE) as caught:
            action()
        assert "no credential store that Tether can use" in str(caught.value)
        assert "never writes the token to a file" in str(caught.value)
        _holds_no_token(str(caught.value))
    with pytest.raises(TokenMissing, match=TOKEN_VARIABLE) as missing:
        read_token("production")
    assert "no credential store" in str(missing.value)
    assert [p for p in tmp_path.rglob("*") if p != home] == []
    assert list(home.iterdir()) == []
    monkeypatch.setenv(TOKEN_VARIABLE, _VARIABLE)
    assert read_token("production") == _VARIABLE, "the variable works with no store"


class _Unviable(type):
    @property
    def priority(cls) -> float:
        raise RuntimeError("this store cannot run here")


class _Broken(metaclass=_Unviable):
    pass


class _Low:
    priority = 0.5


class _Middle:
    priority = 3


class _High:
    priority = 5.0


def test_the_store_of_highest_priority_that_can_run_is_used(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    here = __name__
    monkeypatch.setattr(
        token_store,
        "_STORES",
        (
            ("tether._no_such_module", "Keyring", "a store whose package is missing"),
            (here, "_Broken", "a store that cannot run here"),
            (here, "_Low", "a store that keyring does not recommend"),
            (here, "_High", "the high store"),
            (here, "_Middle", "the middle store"),
        ),
    )
    name, backend = token_store._os_store()
    assert name == "the high store" and isinstance(backend, _High)
    monkeypatch.setattr(token_store, "_STORES", token_store._STORES[:3])
    with pytest.raises(NoCredentialStore):
        token_store._os_store()


def test_the_named_stores_are_the_os_backends_of_keyring() -> None:
    backend = importlib.import_module("keyring.backend")
    for module_name, class_name, _ in _REAL_STORES:
        found = getattr(importlib.import_module(module_name), class_name)
        assert issubclass(found, backend.KeyringBackend), (module_name, class_name)
    modules = {module for module, _, _ in _REAL_STORES}
    assert not any(m.endswith((".null", ".fail", ".chainer")) for m in modules)
    assert all(m.startswith("keyring.backends.") for m in modules)


class _FileStore:
    """A backend that a keyring setting could name; it would keep the token in a file."""

    made = 0

    def __init__(self) -> None:
        type(self).made += 1


def test_a_keyring_setting_never_chooses_the_store(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(token_store, "_STORES", _REAL_STORES)
    monkeypatch.setenv("PYTHON_KEYRING_BACKEND", f"{__name__}._FileStore")
    try:
        _, chosen = token_store._os_store()
    except NoCredentialStore:
        chosen = None
    if chosen is not None:
        assert type(chosen).__module__.startswith("keyring.backends."), type(chosen)
    assert _FileStore.made == 0


def test_importing_the_module_does_not_import_keyring() -> None:
    code = (
        "import sys, tether.deposit.token_store, tether.deposit.zenodo; "
        "print(sorted(m for m in sys.modules if m.split('.')[0] in ('keyring', 'PySide6')))"
    )
    done = subprocess.run(  # noqa: S603 - fixed argument list, no shell
        [sys.executable, "-c", code], capture_output=True, text=True, check=True, timeout=120
    )
    assert done.stdout.strip() == "[]"


# --- the client ---------------------------------------------------------------------------------


class _Answer:
    status = 200

    def __init__(self, body: bytes) -> None:
        self._body = body

    def read(self, limit: int = -1) -> bytes:
        return self._body

    def __enter__(self) -> _Answer:
        return self

    def __exit__(self, *exc: object) -> None:
        return None


class _Opener:
    """Answer each request with a published record and keep its ``Authorization``."""

    def __init__(self) -> None:
        self.sent: list[str | None] = []

    def open(self, request: object, timeout: float) -> _Answer:
        self.sent.append(request.get_header("Authorization"))
        record = {"id": 7, "submitted": True, "state": "done", "doi": "10.5072/zenodo.7"}
        return _Answer(json.dumps(record).encode())


def test_the_client_sends_the_stored_token_of_its_own_site(
    store: _MemoryStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    store_token("sandbox", _SANDBOX)
    store_token("production", _PRODUCTION)
    for site, token in (("sandbox", _SANDBOX), ("production", _PRODUCTION)):
        opener = _Opener()
        client = ZenodoClient(site, opener=opener)
        assert client.read_publication(7).doi == "10.5072/zenodo.7"
        assert opener.sent == [f"Bearer {token}"]
        _holds_no_token(repr(client))
    monkeypatch.setenv(TOKEN_VARIABLE, _VARIABLE)
    opener = _Opener()
    ZenodoClient("production", opener=opener).read_publication(7)
    assert opener.sent == [f"Bearer {_VARIABLE}"]


def test_the_client_with_no_token_names_the_variable(store: _MemoryStore) -> None:
    with pytest.raises(TokenMissing, match=TOKEN_VARIABLE):
        ZenodoClient("sandbox", opener=_Opener())
    store_token("production", _PRODUCTION)
    with pytest.raises(TokenMissing, match="for the sandbox site"):
        ZenodoClient("sandbox", opener=_Opener())


# --- no output of Tether holds a token ----------------------------------------------------------


def _texts_of_hdf5(path: Path) -> str:
    """Return the text of each attribute and dataset of an HDF5 file, read through h5py."""
    import h5py  # noqa: PLC0415 - only this test needs it

    found: list[str] = []

    def visit(name: str, obj: object) -> None:
        found.append(name)
        found.extend(f"{key}={value!r}" for key, value in obj.attrs.items())
        if isinstance(obj, h5py.Dataset):
            found.append(repr(obj[()]))

    with h5py.File(path, "r") as f:
        found.extend(f"{key}={value!r}" for key, value in f.attrs.items())
        f.visititems(visit)
    return "\n".join(found)


def test_no_project_export_recipe_report_or_package_holds_a_token(
    tmp_path: Path,
    store: _MemoryStore,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """FR-DEPOSIT-3: the tokens are set first; then each kind of output is made and read."""
    pytest.importorskip("h5py")
    from test_extract_cli import _make_movie  # noqa: PLC0415 - the synthetic movie
    from tether.cli import main  # noqa: PLC0415
    from tether.project.export import export_molecule_table_csv  # noqa: PLC0415
    from tether.project.package import plan_package, write_package  # noqa: PLC0415
    from tether.project.package_check import check_package  # noqa: PLC0415
    from tether.services import recipe as rc  # noqa: PLC0415
    from tether.services.correction_evidence import write_report  # noqa: PLC0415

    store_token("sandbox", _SANDBOX)
    store_token("production", _PRODUCTION)
    monkeypatch.setenv(TOKEN_VARIABLE, _VARIABLE)
    caplog.set_level(logging.DEBUG)

    work = tmp_path / "work"
    work.mkdir()
    _make_movie(work, name="m.tif")
    step = {"command": "extract", "version": 1, "fields": {"movie": "m.tif", "output": "m.tether"}}
    recipe = {"format": "tether-recipe", "version": 1, "steps": [step]}
    (work / "recipe.json").write_text(json.dumps(recipe), encoding="utf-8")
    assert main(["run", str(work / "recipe.json")]) == 0
    project = work / "m.tether"
    rc.write_recipe(work / "saved.json", rc.recipe_from_project(project))
    export_molecule_table_csv(project, work / "molecules.csv")
    write_report(project, "gamma", work / "reports" / "gamma.json")
    check_package([project]).write_report(work / "package-check.json")
    write_package(plan_package([project]), tmp_path / "package")

    files = sorted(p for p in tmp_path.rglob("*") if p.is_file())
    names = {p.name for p in files}
    for made in ("m.tether", "saved.json", "molecules.csv", "molecules.csv.provenance.json"):
        assert made in names
    for made in ("gamma.json", "gamma.png", "package-check.json", "manifest.json"):
        assert made in names
    assert len([p for p in files if p.suffix == ".tether"]) == 2, "the project and its copy"
    for path in files:
        data = path.read_bytes()
        for token in _TOKENS:
            for form in (token.encode("utf-8"), token.encode("utf-16-le")):
                assert form not in data, (path.name, token)
        if path.suffix == ".tether":
            _holds_no_token(_texts_of_hdf5(path))
    out = capsys.readouterr()
    _holds_no_token(out.out + out.err + caplog.text)
