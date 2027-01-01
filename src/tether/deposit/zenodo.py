# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""The Zenodo client: draft, upload, checksum check, reconcile, publish (#953, ADR-0169).

[`ZenodoClient`][] sends the files of a package (ADR-0166) to a draft of the user's own
Zenodo account, through the deposit API that Zenodo documents (REST API version
[`API_VERSION`][], read on [`API_READ_ON`][]). One setting, ``site``, selects the sandbox
or the production site ([`SITES`][]).

* **A draft is bound to its manifest.** [`ZenodoClient.create_draft`][] and
  [`ZenodoClient.open_draft`][] send ``manifest.json`` first. A draft that already holds
  another ``manifest.json`` is refused, and [`Draft`][] records the SHA-256 of the manifest.
* **Each file is checked.** A file must be a regular file inside the package, not a link.
  The client reads each file before it sends it and again as it sends it. The size and the
  SHA-256 must be the ones that the manifest gives, and the MD5 and the size must be the
  ones that Zenodo gives for its copy. For ``README.txt`` the manifest gives the text
  itself, so the client takes the size and the SHA-256 of that text in UTF-8.
* **A retry is file-level reconciliation.** [`ZenodoClient.reconcile`][] lists the files
  of the draft as complete, not complete, missing or extra. [`ZenodoClient.upload`][]
  keeps each complete file, deletes the copy of a file that is not complete, and sends
  each such file again from its start. No resume inside a file is assumed.
* **Only [`ZenodoClient.publish`][] publishes.** It needs the deposit id and the package,
  and it publishes only a draft that holds each file of the package complete and no other
  file. It then reads the record again and raises [`NotPublished`][] if it is not
  published. A retry, a reconnection and a cancel never publish and never delete a draft.

**The token.** The client reads the personal access token of its site through
[`read_token`][tether.deposit.token_store.read_token]: the variable [`TOKEN_VARIABLE`][]
when it is set, else the credential store of the operating system (#954). It sends the
token in the ``Authorization`` header, only to the host of the selected site, and it
follows no redirect. No log line, error text, report or returned value holds it.

The module imports no Qt module and no package outside the standard library.
"""

from __future__ import annotations

import hashlib
import http.client
import json
import logging
import os
import stat
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import asdict, dataclass, replace
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any, BinaryIO

from tether.project.package import MANIFEST_NAME, README_NAME, read_manifest

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator, Mapping, Sequence

    from tether.project.jobs import CancelToken

__all__ = [
    "API_READ_ON",
    "API_SOURCE",
    "API_VERSION",
    "SITES",
    "TOKEN_VARIABLE",
    "USER_AGENT",
    "DepositError",
    "Draft",
    "NotPublished",
    "Publication",
    "Reconciliation",
    "RemoteDeposit",
    "RemoteFile",
    "TokenMissing",
    "ZenodoClient",
]

#: The base URL of each Zenodo site. The sandbox gives test DOIs (prefix 10.5072) and can be
#: cleaned at any time; it needs its own account and token.
SITES = {"sandbox": "https://sandbox.zenodo.org", "production": "https://zenodo.org"}
#: The variable that holds the token. When it is set, it is used in place of the credential
#: store, for either site.
TOKEN_VARIABLE = "ZENODO_TOKEN"
#: The version of the deposit API that the client uses, as Zenodo documents it.
API_VERSION = "1.0"
#: Where the client's requests and answers were read: the documentation and its last change.
API_SOURCE = (
    "https://developers.zenodo.org/ (REST API version 1.0; last dated change 2017-10-04), "
    "read through Context7 (/websites/developers_zenodo)"
)
#: The date (ISO 8601) the documentation was read.
API_READ_ON = "2026-12-12"
#: The ``User-Agent`` of each request. Zenodo asks each client to name itself.
USER_AGENT = "Tether (+https://github.com/bioedca/tether)"

_DEPOSITIONS = "/api/deposit/depositions"
_TIMEOUT_S = 60.0
_ATTEMPTS = 3
_PUBLISH_READS = 5
_CHUNK = 1 << 20
_MAX_ANSWER = 16 << 20
#: The HTTP codes after which the same request is sent again.
_TRANSIENT = frozenset({408, 429, 500, 502, 503, 504})

_log = logging.getLogger(__name__)


class DepositError(RuntimeError):
    """A deposit step failed. ``status`` is the HTTP code of Zenodo's answer, or ``None``.

    After more than one try of a request, it is the code of the last try, and ``None`` when
    that try got no answer.
    """

    def __init__(self, message: str, *, status: int | None = None) -> None:
        self.status = status
        super().__init__(message)


class TokenMissing(DepositError):  # noqa: N818 - the name says what is wrong
    """No usable token: neither the variable nor the credential store gives one."""


class NotPublished(DepositError):  # noqa: N818 - the name says what is wrong
    """Zenodo does not show the record as published."""


class _Transient(DepositError):
    """A request failed on the network or with a transient code after each of its tries.

    ``wait`` is the number of seconds that Zenodo's ``Retry-After`` asked for, or ``None``.
    ``failure`` is the last failure alone, with no advice.
    """

    def __init__(
        self,
        message: str,
        *,
        status: int | None = None,
        wait: float | None = None,
        failure: str = "",
    ) -> None:
        self.wait = wait
        self.failure = failure
        super().__init__(message, status=status)


class _Token:
    """The personal access token. Its text form never holds the value."""

    __slots__ = ("_value",)

    def __init__(self, value: str) -> None:
        self._value = value

    def header(self) -> str:
        return f"Bearer {self._value}"

    def __repr__(self) -> str:
        return "<Zenodo token>"

    __str__ = __repr__


@dataclass(frozen=True)
class RemoteFile:
    """One file of a draft as Zenodo lists it: its name, size and MD5, and its file id."""

    key: str
    size: int
    md5: str
    file_id: str


@dataclass(frozen=True)
class Draft:
    """A draft on Zenodo and the package that it is bound to.

    ``manifest_sha256`` is the SHA-256 of the ``manifest.json`` of the package.
    [`to_dict`][tether.deposit.zenodo.Draft.to_dict] gives what a caller keeps to continue
    the draft later; it holds no token.
    """

    site: str
    deposit_id: int
    bucket: str
    manifest_sha256: str

    def to_dict(self) -> dict[str, Any]:
        """Return the site, the deposit id and the SHA-256 of the manifest."""
        return {
            "site": self.site,
            "deposit_id": self.deposit_id,
            "manifest_sha256": self.manifest_sha256,
        }


@dataclass(frozen=True)
class Reconciliation:
    """The files of a draft compared with the files of its package.

    ``complete`` names each file whose copy has the size and the MD5 of the file of the
    package, ``incomplete`` each file whose copy does not, and ``missing`` each file with no
    copy. ``extra`` names each file of the draft that is not in the package. Each name is the
    path of the file in the package, in the order that the client sends the files.
    """

    deposit_id: int
    complete: tuple[str, ...]
    incomplete: tuple[str, ...]
    missing: tuple[str, ...]
    extra: tuple[str, ...]

    @property
    def whole(self) -> bool:
        """Whether the draft holds each file of the package complete, and no other file."""
        return not (self.incomplete or self.missing or self.extra)

    def to_dict(self) -> dict[str, Any]:
        """Return the comparison as a report writes it."""
        lists = {k: list(v) if isinstance(v, tuple) else v for k, v in asdict(self).items()}
        return lists | {"whole": self.whole}


@dataclass(frozen=True)
class Publication:
    """A published record, as Zenodo shows it after [`ZenodoClient.publish`][].

    ``version`` is the version text of the record's metadata (``""`` when it has none).
    ``manifest_sha256`` is the SHA-256 of the ``manifest.json`` of the package, and
    ``manifest_checked`` says whether the client compared that file with the copy on Zenodo
    (size and MD5). It is true from [`ZenodoClient.publish`][], which compares the draft just
    before its request. It is false from [`ZenodoClient.read_publication`][], which returns
    the hash that its caller gives and checks nothing.
    ``title``, ``creators`` (each name as ``Family name, Given names``) and
    ``publication_date`` (``YYYY-MM-DD``) are the values that the record published, which
    [`record_publication`][tether.project.deposits.record_publication] stores for its
    citation (#958); each is empty when the record does not give it.
    """

    site: str
    deposit_id: int
    record_id: int
    doi: str
    concept_doi: str
    record_url: str
    version: str
    manifest_sha256: str
    checked_utc: str
    title: str = ""
    creators: tuple[str, ...] = ()
    publication_date: str = ""
    manifest_checked: bool = False

    def to_dict(self) -> dict[str, Any]:
        """Return the record as a report writes it."""
        return asdict(self)


@dataclass(frozen=True)
class RemoteDeposit:
    """A deposit as Zenodo shows it now: its state, its metadata and its files (#958).

    ``metadata`` is the ``metadata`` object of the deposit API, as Zenodo gives it.
    ``files`` are the files of the deposit, as [`RemoteFile`][]. ``doi`` is the DOI that the
    deposit gives, ``""`` when it gives none. ``files_error`` says why the list of the files
    could not be read (``""`` when it was read); ``files`` is then empty (#2006). A read:
    nothing changes.
    """

    site: str
    deposit_id: int
    state: str
    submitted: bool
    metadata: Mapping[str, Any]
    files: tuple[RemoteFile, ...]
    doi: str = ""
    files_error: str = ""

    @property
    def published(self) -> bool:
        """Whether Zenodo shows the deposit as published (submitted and in state ``done``)."""
        return self.submitted and self.state == "done"

    def to_dict(self) -> dict[str, Any]:
        """Return the deposit as a report writes it."""
        return {
            "site": self.site,
            "deposit_id": self.deposit_id,
            "state": self.state,
            "published": self.published,
            "doi": self.doi,
            "metadata": dict(self.metadata),
            "files": [asdict(f) for f in self.files],
            "files_error": self.files_error,
        }


@dataclass(frozen=True)
class _Local:
    """One file of the package: its name in the draft, its path, size and SHA-256.

    ``sha256`` is the SHA-256 that the file must have: the one that the manifest gives for an
    entry, the one of the bytes read for ``manifest.json``, and the one of the README text of
    the manifest for ``README.txt`` (#958). ``root`` is the package folder with its links
    resolved, which must hold the file.
    """

    key: str
    path: Path
    size: int
    sha256: str
    root: Path


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """Follow no redirect: the token must not go to a host that the site did not name."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):  # noqa: ANN001, ANN201
        return None


def _default_opener() -> urllib.request.OpenerDirector:
    # build_opener keeps the default ProxyHandler (the proxy variables) and the default
    # HTTPS handler (certificate and host-name checks on).
    return urllib.request.build_opener(_NoRedirect())


def _regular(path: Path, key: str, root: Path) -> os.stat_result:
    """Return the ``stat`` of a file of the package, refusing what is not one.

    A link, or a file through a link out of the package, is not a file of the package
    (verify_package refuses it too): its bytes could come from anywhere (#958). A folder, a
    pipe or a device is refused too (#1922).
    """
    try:
        linked = path.is_symlink() or not path.resolve().is_relative_to(root)
        found = None if linked else path.stat()
    except (OSError, RuntimeError, ValueError) as exc:  # a loop of links, a NUL in a name
        raise DepositError(f"{key} of the package cannot be read: {exc}") from exc
    if found is None:
        raise DepositError(f"{key} is a link, not a file of the package. Write the package again.")
    if not stat.S_ISREG(found.st_mode):
        raise DepositError(f"{key} is not a regular file. Write the package again.")
    return found


def _open(local: _Local) -> BinaryIO:
    """Open a file of the package, checked again: it can change after the files are listed."""
    _regular(local.path, local.key, local.root)
    try:
        return local.path.open("rb")
    except OSError as exc:
        raise DepositError(f"{local.key} of the package cannot be read: {exc}") from exc


def _package_files(package: Path) -> list[_Local]:
    """List the files of ``package`` in the order the client sends them.

    ``manifest.json`` is first, then the entries of the manifest in path order, then
    ``README.txt``. Each name in the draft is the path of the file in the package.
    """
    path = package / MANIFEST_NAME
    root = package.resolve()
    _regular(path, MANIFEST_NAME, root)
    try:
        snapshot = path.read_bytes()
    except OSError as exc:
        raise DepositError(f"{MANIFEST_NAME} of the package cannot be read: {exc}") from exc
    # The entries come from these bytes, the SHA-256 of these bytes binds the draft, and
    # the upload checks the bytes it sends against it, so the manifest that is parsed,
    # bound and sent is one and the same.
    try:
        manifest = read_manifest(package, data=snapshot)
        # The README is the text of the manifest, as verify_package checks it: an upload or a
        # publication checks its bytes as it checks each entry (#958).
        readme = manifest.readme.encode("utf-8")
    except ValueError as exc:  # PackageError, or a README text that UTF-8 cannot hold
        raise DepositError(f"The package cannot be sent: {exc}") from exc
    digest = hashlib.sha256(snapshot).hexdigest()
    files = [_Local(MANIFEST_NAME, path, len(snapshot), digest, root)]
    files += [
        _Local(e.path, package.joinpath(*e.path.split("/")), e.size, e.sha256, root)
        for e in sorted(manifest.entries, key=lambda e: e.path)
    ]
    readme_sha = hashlib.sha256(readme).hexdigest()
    files.append(_Local(README_NAME, package / README_NAME, len(readme), readme_sha, root))
    for local in files:
        size = _regular(local.path, local.key, root).st_size
        if size != local.size:
            raise DepositError(
                f"{local.key} has {size} bytes; the manifest gives {local.size}. "
                "The package changed after it was written."
            )
    return files


class ZenodoClient:
    """A client of the Zenodo deposit API for one site.

    ``site`` is ``"sandbox"`` or ``"production"``. The token of the site is read through
    [`read_token`][tether.deposit.token_store.read_token] when the client is made.
    ``attempts`` is how many times one request is sent when the network fails or Zenodo
    answers with a transient code (408, 429 or 5xx); ``sleep`` waits between them (the
    ``Retry-After`` of the answer, or 1, 2, 4 ... seconds).
    ``opener`` is for tests: an object with ``open(request, timeout)`` as
    ``urllib.request.OpenerDirector`` has.

    Raises
    ------
    TokenMissing
        If neither [`TOKEN_VARIABLE`][] nor the credential store gives a usable token.
    CredentialStoreError
        If the variable is not set and the credential store refused to give the token
        ([`CredentialStoreError`][tether.deposit.token_store.CredentialStoreError]).
    ValueError
        If ``site`` is not a key of [`SITES`][].
    """

    def __init__(
        self,
        site: str,
        *,
        timeout: float = _TIMEOUT_S,
        attempts: int = _ATTEMPTS,
        opener: Any = None,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        if site not in SITES:
            raise ValueError(f"site must be one of {sorted(SITES)}, not {site!r}")
        if attempts < 1:
            raise ValueError("attempts must be 1 or more")
        self.site = site
        self.base = SITES[site]
        self._host = urllib.parse.urlsplit(self.base).hostname
        # Imported here: the token store imports this module for SITES and the errors.
        from tether.deposit.token_store import read_token  # noqa: PLC0415

        self._token = _Token(read_token(site))
        self._timeout = timeout
        self._attempts = attempts
        self._opener = opener if opener is not None else _default_opener()
        self._sleep = sleep
        self._md5: dict[tuple[str, int, int], str] = {}

    def __repr__(self) -> str:
        """Name the site only: the text form never holds the token."""
        return f"ZenodoClient(site={self.site!r})"

    # -- requests -------------------------------------------------------------------------

    def _url(self, url_or_path: str) -> str:
        """Return the full URL, refusing a link to another host than the site's."""
        url = url_or_path if "://" in url_or_path else self.base + url_or_path
        parts = urllib.parse.urlsplit(url)
        if (
            parts.scheme != "https"
            or parts.hostname != self._host
            or parts.port is not None
            or parts.username is not None
        ):
            raise DepositError(
                f"Zenodo gave a link to another site: {parts.scheme}://{parts.netloc}"
            )
        return url

    def _send(
        self,
        method: str,
        url_or_path: str,
        *,
        payload: object = None,
        body: Callable[[], Iterator[bytes]] | None = None,
        size: int = 0,
        ok: Sequence[int] = (200,),
        attempts: int | None = None,
        decode: bool = True,
    ) -> Any:
        """Send one request, again on a transient failure, and return the JSON answer.

        ``body`` makes a new iterator of the bytes to send for each attempt, of ``size``
        bytes. A code that is not in ``ok`` and is not transient raises at once.
        ``attempts`` overrides the client's number of tries for this request. With
        ``decode`` false, the code alone counts and the body of an accepted answer is not
        read as JSON.
        """
        tries = self._attempts if attempts is None else attempts
        url = self._url(url_or_path)
        headers = {
            "Accept": "application/json",
            "Authorization": self._token.header(),
            "User-Agent": USER_AGENT,
        }
        last = ""
        for attempt in range(1, tries + 1):
            data: object = None
            if payload is not None:
                data = json.dumps(payload).encode("utf-8")
                headers["Content-Type"] = "application/json"
            elif body is not None:
                data = body()
                headers["Content-Type"] = "application/octet-stream"
                headers["Content-Length"] = str(size)
            request = urllib.request.Request(url, data=data, headers=headers, method=method)
            asked: float | None = None
            try:
                with self._opener.open(request, timeout=self._timeout) as answer:
                    status = int(getattr(answer, "status", 0))
                    text = answer.read(_MAX_ANSWER + 1)
            except urllib.error.HTTPError as exc:
                status, text = exc.code, _read_error(exc)
                asked = _retry_after(exc.headers)
            except (OSError, http.client.HTTPException) as exc:
                status, text = 0, b""
                last = f"{type(exc).__name__}: {exc}"
            _log.info("%s %s -> %s (attempt %d)", method, url, status or last, attempt)
            if status in ok:
                return _json(text, method, url) if text and decode else None
            if status:
                last = _describe(status, text)
                if status not in _TRANSIENT:
                    raise DepositError(f"Zenodo refused {method} {url}: {last}", status=status)
            if attempt < tries:
                self._sleep(float(2 ** (attempt - 1)) if asked is None else asked)
        raise _Transient(
            f"{method} {url} failed {tries} time(s); the last failure: {last}. "
            "The draft is kept: reconcile it and upload again.",
            status=status or None,
            wait=asked,
            failure=last,
        )

    # -- drafts ---------------------------------------------------------------------------

    def check_token(self) -> None:
        """Ask for one deposit of the account, to test the connection and the token (#956).

        Nothing changes. Zenodo does not say which scopes a token has, so a token without the
        scope ``deposit:actions`` passes, and only a publication finds that.

        Raises
        ------
        DepositError
            If Zenodo cannot be reached or refuses the token.
        """
        self._send("GET", f"{_DEPOSITIONS}?size=1")

    def _deposition(self, deposit_id: int) -> dict[str, Any]:
        found = self._send("GET", f"{_DEPOSITIONS}/{int(deposit_id)}")
        if not isinstance(found, dict):
            raise DepositError(f"Zenodo gave no deposit for the id {deposit_id}")
        return found

    def _editable(self, found: Mapping[str, Any]) -> str:
        """Return the bucket link of a draft; refuse a published deposit."""
        if found.get("submitted") or found.get("state") == "done":
            raise DepositError(
                f"Deposit {found.get('id')} is published. Tether uploads only to a draft."
            )
        bucket = _object(found, "links").get("bucket")
        if not isinstance(bucket, str) or not bucket:
            raise DepositError(f"Deposit {found.get('id')} has no file bucket")
        return self._url(bucket)

    def create_draft(self, package: str | os.PathLike[str]) -> Draft:
        """Make a new draft and bind it to ``package``: send its ``manifest.json`` first."""
        files = _package_files(Path(package))
        # Sent one time: Zenodo takes no key that makes a second request return the same
        # draft, so a request sent again after a lost answer can make a second draft.
        try:
            found = self._send("POST", _DEPOSITIONS, payload={}, ok=(201,), attempts=1)
        except _Transient as exc:
            raise DepositError(
                f"The request to make a draft on {self.site} failed ({exc.failure}). Zenodo "
                "can have made the draft all the same: look at the drafts of the account "
                "before you make another, and continue a draft that is there with open_draft.",
                status=exc.status,
            ) from exc
        if not isinstance(found, dict) or not isinstance(found.get("id"), int):
            raise DepositError("Zenodo made a draft but gave no deposit id")
        draft = Draft(self.site, found["id"], self._editable(found), files[0].sha256)
        try:
            self._put(draft, files[0], None, None)
        except DepositError as exc:
            raise DepositError(
                f"Zenodo made the draft {draft.deposit_id}, but its {MANIFEST_NAME} was not "
                f"sent: {exc} Continue the draft with its id.",
                status=exc.status,
            ) from exc
        return draft

    def open_draft(self, deposit_id: int, package: str | os.PathLike[str]) -> Draft:
        """Continue the draft ``deposit_id`` for ``package``.

        A draft with no ``manifest.json`` gets the one of the package. A draft whose
        ``manifest.json`` has another size or MD5 holds another package and is refused, and
        so is a published deposit.
        """
        return self._draft(deposit_id, package, bind=True)

    def set_metadata(self, draft: Draft, metadata: Mapping[str, Any]) -> None:
        """Set the metadata of the draft (#955) to ``metadata``, the deposit metadata record."""
        self._same_site(draft)
        self._send(
            "PUT", f"{_DEPOSITIONS}/{draft.deposit_id}", payload={"metadata": dict(metadata)}
        )

    def _same_site(self, draft: Draft) -> None:
        """Refuse a draft of another site before any request: its id names another deposit."""
        if draft.site != self.site:
            raise DepositError(
                f"Deposit {draft.deposit_id} is a draft on {draft.site}, and this client sends "
                f"to {self.site}. Use a client of {draft.site}."
            )

    # -- files ----------------------------------------------------------------------------

    def _remote(self, deposit_id: int) -> dict[str, RemoteFile]:
        """Return the files of the draft by name."""
        listed = self._send("GET", f"{_DEPOSITIONS}/{int(deposit_id)}/files")
        if not isinstance(listed, list):
            raise DepositError(f"Zenodo gave no list of the files of deposit {deposit_id}")
        files = {}
        for item in listed:
            try:
                key, size = str(item["filename"]), int(item["filesize"])
                files[key] = RemoteFile(key, size, _md5_of(item["checksum"]), str(item["id"]))
            except (KeyError, TypeError, ValueError) as exc:
                raise DepositError(f"Zenodo listed a file with no name or size: {exc}") from exc
        return files

    def _local_md5(self, local: _Local, cancel: CancelToken | None) -> str:
        """Return the MD5 of a file of the package; check its SHA-256 in the same read."""
        now = _regular(local.path, local.key, local.root)
        key = (str(local.path), now.st_size, now.st_mtime_ns, local.sha256)
        if key not in self._md5:
            md5, sha = hashlib.md5(usedforsecurity=False), hashlib.sha256()
            with _open(local) as handle:
                while block := handle.read(_CHUNK):
                    if cancel is not None:
                        cancel.raise_if_cancelled()
                    md5.update(block)
                    sha.update(block)
            _same_as_manifest(local, sha.hexdigest())
            self._md5[key] = md5.hexdigest()
        return self._md5[key]

    def _compare(
        self, deposit_id: int, files: Sequence[_Local], cancel: CancelToken | None
    ) -> tuple[Reconciliation, dict[str, RemoteFile]]:
        remote = self._remote(deposit_id)
        complete, incomplete, missing = [], [], []
        for local in files:
            copy = remote.get(local.key)
            if copy is None:
                missing.append(local.key)
            elif copy.size == local.size and copy.md5 == self._local_md5(local, cancel):
                complete.append(local.key)
            else:
                incomplete.append(local.key)
        names = {f.key for f in files}
        extra = sorted(k for k in remote if k not in names)
        found = Reconciliation(
            deposit_id, tuple(complete), tuple(incomplete), tuple(missing), tuple(extra)
        )
        return found, remote

    def reconcile(
        self,
        draft: Draft,
        package: str | os.PathLike[str],
        *,
        cancel: CancelToken | None = None,
    ) -> Reconciliation:
        """Compare the files of the draft with the files of ``package``. Nothing is changed."""
        self._same_site(draft)
        files = _package_files(Path(package))
        _bound(draft, files)
        return self._compare(draft.deposit_id, files, cancel)[0]

    def upload(
        self,
        draft: Draft,
        package: str | os.PathLike[str],
        *,
        cancel: CancelToken | None = None,
        progress: Callable[[int, int], None] | None = None,
        on_file: Callable[[str], None] | None = None,
    ) -> Reconciliation:
        """Send each file of ``package`` that the draft does not hold complete.

        A complete file is kept and not sent again. The copy of a file that is not complete
        is deleted, and the file is sent again from its start. A file of the draft that is
        not in the package is kept and named in ``extra``. ``cancel`` is asked between the
        blocks of each file; a cancel leaves the draft as it is. ``progress(sent, total)``
        counts the bytes sent of the files that are sent, and ``on_file(name)`` names each
        file just before it is sent (#956). The result is the reconciliation after the upload.

        Each file to send is checked against its SHA-256 before the first byte is sent, so a
        file that is not the one of the manifest is never sent. ``README.txt`` is checked
        against the README text of the manifest in the same way. Each file goes to the bucket
        that Zenodo gives for the deposit now, not to the ``bucket`` of ``draft``.

        Raises
        ------
        DepositError
            If the draft is on another site, a file cannot be sent after ``attempts`` tries,
            Zenodo refuses a request, or a file of the package is not the one its manifest
            gives. The draft is kept.
        """
        self._same_site(draft)
        files = _package_files(Path(package))
        _bound(draft, files)
        bucket = self._editable(self._deposition(draft.deposit_id))
        draft = replace(draft, bucket=bucket)
        state, remote = self._compare(draft.deposit_id, files, cancel)
        if MANIFEST_NAME not in state.complete:
            # The draft no longer holds the manifest that it is bound to: another package
            # or person changed it. Its files are not replaced; open_draft refuses it too.
            raise DepositError(_other_package(draft.deposit_id))
        pending = set(state.incomplete) | set(state.missing)
        todo = [f for f in files if f.key in pending]
        # Each file to send is read and checked against its SHA-256 before any byte of any
        # file is sent: a file that changed after the package was written never reaches the
        # draft (#958). The read is kept, so the reconciliation after the upload reuses it.
        for local in todo:
            self._local_md5(local, cancel)
        total, sent = sum(f.size for f in todo), 0
        for local in todo:
            if cancel is not None:
                cancel.raise_if_cancelled()
            if on_file is not None:
                on_file(local.key)
            if local.key in remote:
                self._delete(draft, remote[local.key], cancel)
            base = sent

            def advance(n: int, base: int = base) -> None:
                if progress is not None:
                    progress(base + n, total)

            self._put(draft, local, cancel, advance)
            sent = base + local.size
        return self._compare(draft.deposit_id, files, cancel)[0]

    def _delete(self, draft: Draft, copy: RemoteFile, cancel: CancelToken | None) -> None:
        """Delete one file of the draft: the copy of a file that is not complete.

        After a lost answer Zenodo can have deleted the file all the same, so the draft is
        read before anything else: a file that is gone is deleted, and only a file that is
        still listed under the same file id is deleted again. A 404 to a request after a
        lost answer is checked in the same way; any other refusal stops at once (#1921).
        ``cancel`` is asked after each such read.
        """
        path = f"{_DEPOSITIONS}/{draft.deposit_id}/files/{urllib.parse.quote(copy.file_id)}"
        last, status = "", None
        for attempt in range(1, self._attempts + 1):
            refused: DepositError | None = None
            try:
                self._send("DELETE", path, ok=(204,), attempts=1)
                return
            except _Transient as exc:
                last, status = exc.failure, exc.status
                self._sleep(float(2 ** (attempt - 1)) if exc.wait is None else exc.wait)
            except DepositError as exc:
                if attempt == 1 or exc.status != 404:
                    raise
                refused = exc
            listed = {f.file_id for f in self._remote(draft.deposit_id).values()}
            if cancel is not None:
                cancel.raise_if_cancelled()
            if copy.file_id not in listed:
                _log.info("%s: the answer was lost, but Zenodo deleted the file", copy.key)
                return
            if refused is not None:
                raise refused
        raise DepositError(
            f"Zenodo did not delete its copy of {copy.key} in {self._attempts} tries; the last "
            f"failure: {last}. The draft is kept: upload again.",
            status=status,
        )

    def _drop(self, draft: Draft, key: str, cancel: CancelToken | None) -> None:
        """Delete the copy of ``key`` in the draft, if there is one, before it is sent again.

        ``cancel`` is asked after the draft is read and before the deletion.
        """
        copy = self._remote(draft.deposit_id).get(key)
        if copy is not None:
            if cancel is not None:
                cancel.raise_if_cancelled()
            self._delete(draft, copy, cancel)

    def _put(
        self,
        draft: Draft,
        local: _Local,
        cancel: CancelToken | None,
        advance: Callable[[int], None] | None,
    ) -> None:
        """Send one file to the bucket and compare Zenodo's size and MD5 with the file's."""
        url = f"{draft.bucket}/{urllib.parse.quote(local.key, safe='/')}"
        read: dict[str, str] = {}

        def chunks() -> Iterator[bytes]:
            md5, sha, done = hashlib.md5(usedforsecurity=False), hashlib.sha256(), 0
            with _open(local) as handle:
                while block := handle.read(_CHUNK):
                    if cancel is not None:
                        cancel.raise_if_cancelled()
                    md5.update(block)
                    sha.update(block)
                    done += len(block)
                    if advance is not None:
                        advance(done)
                    yield block
            read.update(md5=md5.hexdigest(), sha256=sha.hexdigest(), size=str(done))

        for attempt in range(1, self._attempts + 1):
            read.clear()
            try:
                answer = self._send(
                    "PUT", url, body=chunks, size=local.size, ok=(200, 201), attempts=1
                )
            except _Transient as exc:
                if attempt == self._attempts:
                    raise
                self._sleep(float(2 ** (attempt - 1)) if exc.wait is None else exc.wait)
                if cancel is not None:
                    cancel.raise_if_cancelled()
                copy = self._remote(draft.deposit_id).get(local.key)
                if copy is not None and _whole(local, read, copy.size, copy.md5):
                    _log.info("%s: the answer was lost, but Zenodo holds the whole file", local.key)
                    return
                _log.info("%s was not sent (%s); it is sent again from its start", local.key, exc)
                if copy is not None:
                    if cancel is not None:
                        cancel.raise_if_cancelled()
                    self._delete(draft, copy, cancel)
                continue
            if read.get("size") != str(local.size):
                raise DepositError(f"{local.key} changed while it was sent")
            _same_as_manifest(local, read["sha256"])
            try:
                size, md5 = int(answer["size"]), _md5_of(answer["checksum"])
            except (KeyError, TypeError, ValueError) as exc:
                raise DepositError(f"Zenodo gave no size or checksum for {local.key}") from exc
            if size == local.size and md5 == read["md5"]:
                return
            _log.info("%s: Zenodo's copy differs; it is sent again", local.key)
            if cancel is not None:
                cancel.raise_if_cancelled()
            self._drop(draft, local.key, cancel)
            if attempt < self._attempts:
                self._sleep(float(2 ** (attempt - 1)))
        raise DepositError(
            f"Zenodo's copy of {local.key} did not have its size and MD5 after "
            f"{self._attempts} tries. The draft is kept: upload again."
        )

    # -- publication ----------------------------------------------------------------------

    def publish(
        self,
        deposit_id: int,
        package: str | os.PathLike[str],
        *,
        manifest_sha256: str | None = None,
        metadata: Mapping[str, Any] | None = None,
        cancel: CancelToken | None = None,
        confirm: Callable[[], None] | None = None,
    ) -> Publication:
        """Publish the draft ``deposit_id``. A published record cannot be deleted.

        This is the only function of Tether that publishes. It publishes only when the draft
        is bound to ``package`` and holds each of its files complete and no other file. It
        then reads the record again.

        ``manifest_sha256`` is the SHA-256 of the manifest that the caller checked: a package
        whose manifest has another one is refused before any request. ``metadata`` is the
        metadata that the person read before the confirmation, as ``read_deposit`` gave it: a
        draft that holds another one is refused (#956). ``cancel`` is asked
        between the blocks of each file read. ``confirm()`` is called after the last read of
        the draft, just before the publish request: an exception from it stops the
        publication, and nothing is sent (#958).

        The deposit API takes no condition with the publish request, so Zenodo publishes the
        draft as it is when the request arrives. The check holds only if nothing else
        changes the draft between the check and the request: one upload or publication of a
        draft at a time, and no change of it on the Zenodo website meanwhile (ADR-0169).
        Just before the request, the client reads the draft again, and a draft whose
        metadata or files changed during the check is not published (#958).

        Raises
        ------
        DepositError
            If the draft is not whole, is bound to another package or is published, if the
            manifest is not the one of ``manifest_sha256``, if the draft changed during the
            check, or if Zenodo refuses the request. Nothing is published then.
        NotPublished
            If Zenodo does not show the record as published after the request, also when
            the answer to the request was lost. The record can still become published:
            read it again later with ``read_publication`` before anything else.
        """
        files = _package_files(Path(package))
        if manifest_sha256 is not None and files[0].sha256 != manifest_sha256:
            raise DepositError(
                f"The {MANIFEST_NAME} of the package is not the one that was checked: the "
                f"package changed. Deposit {deposit_id} is not published."
            )
        draft, found = self._read_draft(deposit_id, files, bind=False)
        if metadata is not None and _object(found, "metadata") != dict(metadata):
            raise DepositError(
                f"The metadata of deposit {deposit_id} on Zenodo is not the one that you read. "
                "It is not published. Read the draft again, then publish it."
            )
        state, remote = self._compare(draft.deposit_id, files, cancel)
        if not state.whole:
            raise DepositError(
                f"Deposit {deposit_id} is not published: it is not complete. "
                f"Not complete: {list(state.incomplete)}; missing: {list(state.missing)}; "
                f"not in the package: {list(state.extra)}."
            )
        self._unchanged(draft, found, remote)
        if confirm is not None:
            confirm()  # last, after the reads: nothing but the request comes after it
        # The one request of Tether that publishes. It is sent one time and never again by
        # itself: after a failure, the reads below tell whether Zenodo published the record.
        refused: DepositError | None = None
        try:
            self._send(
                "POST",
                f"{_DEPOSITIONS}/{draft.deposit_id}/actions/publish",
                ok=(200, 201, 202),
                attempts=1,
                decode=False,
            )
        except _Transient as exc:
            refused = exc
        last: DepositError | None = None
        for read in range(1, _PUBLISH_READS + 1):
            try:
                record = self.read_publication(draft.deposit_id, draft.manifest_sha256)
                return replace(record, manifest_checked=True)
            except DepositError as exc:
                last = exc
                if read < _PUBLISH_READS:
                    self._sleep(float(2 ** (read - 1)))
        if refused is not None:
            raise NotPublished(
                f"The answer to the request to publish deposit {deposit_id} was lost "
                f"({refused.failure}), and Zenodo did not show the record as published in "
                f"{_PUBLISH_READS} reads. Zenodo can still publish it: read the record again "
                "later with read_publication, and do not publish it again before that.",
                status=refused.status,
            ) from refused
        raise NotPublished(
            f"Tether asked Zenodo to publish deposit {deposit_id}, but it could not confirm "
            f"the publication: {last} Read the record again later with read_publication.",
            status=None if last is None else last.status,
        ) from last

    def _draft(self, deposit_id: int, package: str | os.PathLike[str], *, bind: bool) -> Draft:
        """Return the draft ``deposit_id`` of ``package``; ``bind`` sends a missing manifest."""
        return self._read_draft(deposit_id, _package_files(Path(package)), bind=bind)[0]

    def _read_draft(
        self, deposit_id: int, files: Sequence[_Local], *, bind: bool
    ) -> tuple[Draft, dict[str, Any]]:
        """Return the draft ``deposit_id`` of the package ``files`` and the deposit as read."""
        found = self._deposition(deposit_id)
        draft = Draft(self.site, int(deposit_id), self._editable(found), files[0].sha256)
        remote = self._remote(draft.deposit_id).get(MANIFEST_NAME)
        if remote is None and bind:
            self._put(draft, files[0], None, None)
        elif (
            remote is None
            or remote.size != files[0].size
            or remote.md5 != self._local_md5(files[0], None)
        ):
            raise DepositError(_other_package(deposit_id))
        return draft, found

    def _unchanged(
        self, draft: Draft, found: Mapping[str, Any], remote: Mapping[str, RemoteFile]
    ) -> None:
        """Refuse a draft whose metadata or files changed since ``found`` and ``remote`` (#958)."""
        again = self._deposition(draft.deposit_id)
        self._editable(again)
        if again.get("metadata") != found.get("metadata") or self._remote(draft.deposit_id) != dict(
            remote
        ):
            raise DepositError(
                f"Deposit {draft.deposit_id} changed while Tether checked it: its metadata or "
                "its files are not the ones that were read. It is not published. Check the "
                "draft again, then publish it."
            )

    def check_publication(
        self,
        deposit_id: int,
        package: str | os.PathLike[str],
        *,
        cancel: CancelToken | None = None,
    ) -> Reconciliation:
        """Compare the files of the record ``deposit_id`` with the files of ``package`` (#958).

        A read, as [`reconcile`][tether.deposit.zenodo.ZenodoClient.reconcile] is for a
        draft, that also reads a published record. The record holds the package when the
        result is whole: its ``manifest.json`` and each other file have the size and the MD5
        of the file of the package, and it holds no other file. Nothing changes.

        Raises
        ------
        DepositError
            If a file of the package is not the one its manifest gives, or Zenodo refuses
            the request.
        """
        files = _package_files(Path(package))
        return self._compare(int(deposit_id), files, cancel)[0]

    def read_publication(self, deposit_id: int, manifest_sha256: str = "") -> Publication:
        """Read the record ``deposit_id`` and return it if Zenodo shows it as published.

        ``manifest_sha256`` is returned as it is given, with ``manifest_checked`` false: this
        read does not compare it with the record. ``check_publication`` compares the files of
        the record with a package.

        Raises
        ------
        DepositError
            If the answer shows a published record but one of its fields has the wrong type.
        NotPublished
            If the deposit is not submitted, its state is not ``done`` or it has no DOI.
        """
        found = self._deposition(deposit_id)
        doi = found.get("doi")
        if not (found.get("submitted") is True and found.get("state") == "done" and doi):
            raise NotPublished(
                f"Deposit {deposit_id} is not published on {self.site}: Zenodo shows the "
                f"state {found.get('state')!r}. Read it again later; nothing was deleted."
            )
        metadata, links = _object(found, "metadata"), _object(found, "links")
        return Publication(
            site=self.site,
            deposit_id=int(deposit_id),
            record_id=_record_id(found, int(deposit_id)),
            doi=_text(found, "doi"),
            concept_doi=_text(found, "conceptdoi"),
            record_url=_text(found, "record_url") or _text(links, "html"),
            version=_text(metadata, "version"),
            manifest_sha256=manifest_sha256,
            checked_utc=datetime.now(UTC).isoformat(),
            title=_text(metadata, "title"),
            creators=_creators(metadata),
            publication_date=_text(metadata, "publication_date"),
        )

    def read_draft(self, deposit_id: int, package: str | os.PathLike[str]) -> Draft:
        """Return the draft ``deposit_id`` of ``package`` with no change to it (#958).

        As [`open_draft`][tether.deposit.zenodo.ZenodoClient.open_draft], but a draft with
        no ``manifest.json`` is refused too, since this read sends nothing.

        Raises
        ------
        DepositError
            If the deposit is published, or if its ``manifest.json`` is missing or is not the
            one of ``package``.
        """
        return self._draft(deposit_id, package, bind=False)

    def read_deposit(self, deposit_id: int, *, partial: bool = False) -> RemoteDeposit:
        """Read the deposit ``deposit_id``: its state, its metadata and its files (#958).

        A read of a draft or of a published record. Nothing changes. With ``partial``, a list
        of the files that cannot be read does not raise: the result keeps what the deposit
        read gave, and ``files_error`` says why (#2006).
        """
        found = self._deposition(deposit_id)
        files, files_error = {}, ""
        try:
            files = self._remote(deposit_id)
        except DepositError as exc:
            if not partial:
                raise
            # The failure alone: the advice of a lost request is about the upload of a draft.
            files_error = exc.failure if isinstance(exc, _Transient) else str(exc)
        metadata, doi = found.get("metadata"), found.get("doi")
        return RemoteDeposit(
            site=self.site,
            deposit_id=int(deposit_id),
            state=str(found.get("state") or ""),
            submitted=found.get("submitted") is True,
            metadata=dict(metadata) if isinstance(metadata, dict) else {},
            files=tuple(files.values()),
            doi=doi if isinstance(doi, str) else "",
            files_error=files_error,
        )


def _other_package(deposit_id: int) -> str:
    return (
        f"Deposit {deposit_id} holds another package: its {MANIFEST_NAME} is missing or is not "
        "the one of this package. If the first upload of that file stopped, delete it in the "
        "draft on Zenodo and open the draft again."
    )


def _whole(local: _Local, read: Mapping[str, str], size: int, md5: str) -> bool:
    """Whether a copy of ``size`` and ``md5`` is the whole file that was read and sent."""
    if read.get("size") != str(local.size) or read.get("sha256") != local.sha256:
        return False
    return size == local.size and md5 == read.get("md5")


def _bound(draft: Draft, files: Sequence[_Local]) -> None:
    if files[0].sha256 != draft.manifest_sha256:
        raise DepositError(
            f"The {MANIFEST_NAME} of the package is not the one that deposit "
            f"{draft.deposit_id} is bound to."
        )


def _same_as_manifest(local: _Local, sha256: str) -> None:
    if sha256 != local.sha256:
        raise DepositError(
            f"{local.key} is not the file that the manifest gives (another SHA-256). "
            "The package changed after it was written: write it again."
        )


def _object(found: Mapping[str, Any], key: str) -> dict[str, Any]:
    """Return the object ``key`` of a deposit as Zenodo gives it, empty when it is absent."""
    value = found.get(key)
    if value is None:
        return {}
    if not isinstance(value, dict):
        raise DepositError(f"Zenodo gave deposit {found.get('id')} with a {key} that is no object")
    return value


def _text(found: Mapping[str, Any], key: str) -> str:
    """Return the text ``key`` of a record as Zenodo gives it, ``""`` when it is absent."""
    value = found.get(key)
    if value is None:
        return ""
    if not isinstance(value, str):
        raise DepositError(f"Zenodo gave a published record with a {key} that is no text")
    return value


def _creators(metadata: Mapping[str, Any]) -> tuple[str, ...]:
    """Return the name of each creator of a record, empty when Zenodo gives no creators."""
    value = metadata.get("creators")
    if value is None:
        return ()
    if not isinstance(value, list):
        raise DepositError("Zenodo gave a published record with a creators that is no list")
    if not all(isinstance(creator, dict) for creator in value):
        raise DepositError("Zenodo gave a published record with a creator that is no object")
    return tuple(_text(creator, "name") for creator in value)


def _record_id(found: Mapping[str, Any], deposit_id: int) -> int:
    """Return the record id of a deposit; it is ``deposit_id`` when Zenodo gives none."""
    value = found.get("record_id")
    if value is None:
        return deposit_id
    digits = "" if isinstance(value, bool) or not isinstance(value, int | str) else str(value)
    if not (digits.isascii() and digits.isdigit() and len(digits) < 20):
        raise DepositError(f"Zenodo gave deposit {deposit_id} with a record_id that is no number")
    return int(digits)


def _md5_of(checksum: object) -> str:
    """Return the hex MD5 of a Zenodo checksum: ``md5:<hex>`` or the bare hex."""
    text = str(checksum)
    return text.split(":", 1)[1] if text.startswith("md5:") else text


def _json(text: bytes, method: str, url: str) -> Any:
    if len(text) > _MAX_ANSWER:
        raise DepositError(f"Zenodo's answer to {method} {url} is too long")
    try:
        return json.loads(text.decode("utf-8"))
    except (UnicodeDecodeError, ValueError) as exc:
        raise DepositError(f"Zenodo's answer to {method} {url} is not JSON") from exc


def _read_error(exc: urllib.error.HTTPError) -> bytes:
    try:
        return exc.read(_MAX_ANSWER)
    except (OSError, http.client.HTTPException):
        return b""


def _retry_after(headers: Any) -> float | None:
    """Return the seconds that ``Retry-After`` asks for, at most 60, or ``None``."""
    try:
        return min(60.0, max(0.0, float(headers.get("Retry-After"))))
    except (AttributeError, TypeError, ValueError):
        return None


def _describe(status: int, text: bytes) -> str:
    """Return Zenodo's error answer as text: the code, the message and each field error."""
    try:
        data = json.loads(text.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        data = None
    if not isinstance(data, dict):
        return f"HTTP {status}"
    parts = [f"HTTP {status}: {data.get('message', '')}".rstrip(": ")]
    errors = data.get("errors")
    for error in errors if isinstance(errors, list) else ():
        if isinstance(error, dict):
            field = f"{error['field']}: " if error.get("field") else ""
            parts.append(f"{field}{error.get('message', '')}")
    return "; ".join(parts)
