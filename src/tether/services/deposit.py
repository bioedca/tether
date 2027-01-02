# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""The commands of ``tether deposit``: a Zenodo draft of a package, its files and its state (#958).

Four registered service commands (ADR-0100) put the deposit of FR-DEPOSIT on the command
line, and a recipe step can name each:

* ``deposit draft`` makes a draft for a package, or continues the draft that the project
  holds for it, records it in the project ([`record_draft`][tether.project.deposits.record_draft])
  and sets its metadata from a metadata file of #955.
* ``deposit upload`` sends each file of the package that the draft does not hold complete
  ([`ZenodoClient.upload`][tether.deposit.zenodo.ZenodoClient.upload]).
* ``deposit reconcile`` compares the files of the draft with the files of the package. It
  changes nothing.
* ``deposit status`` reads each deposit of the project on Zenodo. When Zenodo shows a draft
  of the project as published and the request names its package, it compares the files of
  the record with the files of the package and stores the publication in the project: this
  is the read again after a lost answer that ADR-0169 asks for.

[`publish`][] publishes a draft. It is not a registered command, so no recipe can name it
and no request text holds it. Only ``tether deposit publish``, with the deposit id, calls it.

**The site.** Each request has ``sandbox``: ``True`` sends to the sandbox site, which is a
test and never a publication, and ``False`` to the production site. Each result names its
site.

**The draft of a package.** The project holds each draft in ``/deposits/table`` (#957),
bound to the SHA-256 of the ``manifest.json`` of its package. ``upload``, ``reconcile`` and
``publish`` send only to a draft that the project holds, bound to the package that the
request names. Without a deposit id, ``upload`` and ``reconcile`` use the latest such draft.

**One at a time.** ``draft``, ``upload``, ``publish`` and the store of ``status`` hold the
writer lock of the project for the whole command. So only one upload or publication of a
draft of the project runs at a time, as ADR-0169 needs before a publication. A long read or
transfer refreshes the lock, and ``publish`` checks that the lock is still its own just
before the publish request. A recipe step
runs each command as a stored job of one part (#899), and the files of the draft are the
checkpoint: after a stop, the next upload sends only the files that are not complete.

**The token.** The client reads it with [`read_token`][tether.deposit.token_store.read_token]
(#954). No request, result or message holds it. [`keep_token`][], [`check_token`][] and
[`remove_token`][] are no registered commands, so no recipe and no request text holds a token
either (#956).

**The window** (#956) holds the writer lock of its project for the whole session. It gives its
project handle as ``held``, and a command then works under that lock and leaves it in place.
It gives ``rows``, the deposits it read before, to an upload or a comparison, which then open no
project file beside the work of the window. [`failure_kind`][] says what a failure was, for
the words that the window shows.

The core and the client are imported only when a command runs.
"""

from __future__ import annotations

import dataclasses
import hashlib
import os
import re
import time
from collections.abc import Callable, Sequence  # noqa: TC003 - get_type_hints reads run_upload
from pathlib import Path
from typing import TYPE_CHECKING, Any, ClassVar

from tether.services.base import CommandFailed, Request, RequestRefused

if TYPE_CHECKING:
    from collections.abc import Mapping

    from tether.deposit.zenodo import Publication, Reconciliation, RemoteDeposit, ZenodoClient
    from tether.project.core import Project
    from tether.project.deposits import DepositRecord
    from tether.project.jobs import CancelToken

__all__ = [
    "DEPOSIT_DRAFT",
    "DEPOSIT_RECONCILE",
    "DEPOSIT_STATUS",
    "DEPOSIT_UPLOAD",
    "DepositDraftRequest",
    "DepositDraftResult",
    "DepositPublishResult",
    "DepositReconcileRequest",
    "DepositReconcileResult",
    "DepositState",
    "DepositStatusRequest",
    "DepositStatusResult",
    "DepositUploadRequest",
    "DepositUploadResult",
    "check_metadata_record",
    "check_token",
    "command_line",
    "failure_kind",
    "keep_token",
    "metadata_choices",
    "metadata_record",
    "project_deposits",
    "project_metadata",
    "publish",
    "read_metadata",
    "remove_token",
    "run_draft",
    "run_reconcile",
    "run_status",
    "run_upload",
    "site_address",
    "site_name",
    "token_variable",
    "write_metadata",
]

DEPOSIT_DRAFT = "deposit draft"
DEPOSIT_UPLOAD = "deposit upload"
DEPOSIT_RECONCILE = "deposit reconcile"
DEPOSIT_STATUS = "deposit status"

#: The access rights whose files are closed; the metadata of such a record stays public.
_CLOSED = ("embargoed", "restricted")
#: Seconds between two refreshes of the writer lock during an upload (the lock goes stale
#: after the timeout of PRD §11.2, and a stale lock can be stolen).
_REFRESH_S = 60.0
#: The failure that an HTTP code of Zenodo names by itself ([`failure_kind`][]).
_KINDS = {401: "token_refused", 403: "scope", 404: "gone", 410: "gone", 413: "quota"}
_QUOTA = re.compile(r"quota|size limit|too large|exceeded", re.IGNORECASE)


def site_name(sandbox: bool) -> str:  # noqa: FBT001 - the field of each request
    """Return the site of a request: ``"sandbox"`` or ``"production"``."""
    return "sandbox" if sandbox else "production"


def command_line(
    form: str, *arguments: str, sandbox: bool, options: Mapping[str, str | int] | None = None
) -> str:
    """Return ``tether deposit FORM`` with its arguments, to paste as it is printed (#2006).

    Each word is quoted for the shell of the platform, by the rule of the other printed
    commands (#1310). argparse reads a word that starts with ``-`` as an option, so such an
    argument comes last, after ``--``, and such a value is joined to its option (#1882).
    """
    from tether.cli import _command_line  # noqa: PLC0415, PLC2701 - one quoting rule

    given = [(name, str(value)) for name, value in (options or {}).items()]
    words = [w for n, v in given for w in ([f"{n}={v}"] if v.startswith("-") else [n, v])]
    words += ["--sandbox"] if sandbox else []
    if any(argument.startswith("-") for argument in arguments):
        words = [*words, "--", *arguments]
    else:
        words = [*arguments, *words]
    return _command_line("tether", "deposit", form, *words)


# --- requests and results ---------------------------------------------------------------------


@dataclasses.dataclass(frozen=True, kw_only=True)
class DepositDraftRequest(Request):
    """Make or continue the draft of ``package`` for ``project`` and set its metadata.

    ``metadata`` is a metadata file of #955
    ([`read_metadata_file`][tether.deposit.metadata.read_metadata_file]). With ``deposit_id``,
    the command continues that draft; without it, the latest draft that
    the project holds for the package on the site, or a new draft when it holds none.
    """

    COMMAND: ClassVar[str] = DEPOSIT_DRAFT
    PATH_FIELDS: ClassVar[tuple[str, ...]] = ("project", "package", "metadata")
    PROJECT_FIELD: ClassVar[str | None] = "project"

    project: str
    package: str
    metadata: str
    deposit_id: int | None = None
    sandbox: bool = False


@dataclasses.dataclass(frozen=True)
class DepositDraftResult:
    """The draft: its site, its deposit id and the SHA-256 of the manifest it is bound to.

    ``made`` is ``True`` when the command made the draft, ``False`` when it continued one.
    ``notices`` are the notices of the metadata check (#955) to show to the user.
    """

    site: str
    deposit_id: int
    manifest_sha256: str
    made: bool
    notices: tuple[str, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        """Return the result as a report writes it."""
        return dataclasses.asdict(self) | {"notices": list(self.notices)}


@dataclasses.dataclass(frozen=True, kw_only=True)
class DepositUploadRequest(Request):
    """Send each file of ``package`` that the draft does not hold complete.

    The draft is ``deposit_id``, or the latest draft that ``project`` holds for the package
    on the site.
    """

    COMMAND: ClassVar[str] = DEPOSIT_UPLOAD
    PATH_FIELDS: ClassVar[tuple[str, ...]] = ("project", "package")
    PROJECT_FIELD: ClassVar[str | None] = "project"

    project: str
    package: str
    deposit_id: int | None = None
    sandbox: bool = False


@dataclasses.dataclass(frozen=True)
class DepositUploadResult:
    """The files of the draft after the upload, and the notices to show to the user."""

    site: str
    deposit_id: int
    reconciliation: Reconciliation
    notices: tuple[str, ...] = ()
    #: The deposit as Zenodo showed it before the first file (#956); not in the report.
    remote: RemoteDeposit | None = None

    def problem(self) -> str:
        """Return why the draft is not whole after the upload, or ``""`` when it is."""
        return _not_whole(self.reconciliation)

    def to_dict(self) -> dict[str, Any]:
        """Return the result as a report writes it."""
        return {
            "site": self.site,
            "deposit_id": self.deposit_id,
            "reconciliation": self.reconciliation.to_dict(),
            "notices": list(self.notices),
        }


@dataclasses.dataclass(frozen=True, kw_only=True)
class DepositReconcileRequest(Request):
    """Compare the files of the draft with the files of ``package``. Nothing changes."""

    COMMAND: ClassVar[str] = DEPOSIT_RECONCILE
    PATH_FIELDS: ClassVar[tuple[str, ...]] = ("project", "package")
    PROJECT_FIELD: ClassVar[str | None] = "project"

    project: str
    package: str
    deposit_id: int | None = None
    sandbox: bool = False

    def writes_project(self) -> bool:
        """Return ``False``: a read, so a recipe run stores no job and takes no lock (#1755)."""
        return False


@dataclasses.dataclass(frozen=True)
class DepositReconcileResult:
    """The files of the draft compared with the files of the package."""

    site: str
    deposit_id: int
    reconciliation: Reconciliation
    #: The deposit as Zenodo showed it, when the caller asked for it (#956); not in the report.
    remote: RemoteDeposit | None = None

    def problem(self) -> str:
        """Return why the draft is not whole, or ``""`` when it is."""
        return _not_whole(self.reconciliation)

    def to_dict(self) -> dict[str, Any]:
        """Return the result as a report writes it."""
        return {
            "site": self.site,
            "deposit_id": self.deposit_id,
            "reconciliation": self.reconciliation.to_dict(),
        }


@dataclasses.dataclass(frozen=True, kw_only=True)
class DepositStatusRequest(Request):
    """Read the deposits of ``project`` on the site: each, or only ``deposit_id``.

    ``package`` is the package of a draft that Zenodo shows as published: the publication
    is stored only when the record holds the files of that package.
    """

    COMMAND: ClassVar[str] = DEPOSIT_STATUS
    PATH_FIELDS: ClassVar[tuple[str, ...]] = ("project", "package")
    PROJECT_FIELD: ClassVar[str | None] = "project"

    project: str
    deposit_id: int | None = None
    package: str | None = None
    sandbox: bool = False


@dataclasses.dataclass(frozen=True)
class DepositState:
    """One deposit of the project: its row, and what Zenodo shows of it now.

    ``remote`` is ``None`` for a published row, which never changes and needs no request.
    ``stored`` is ``True`` when this command stored the publication that Zenodo showed.
    ``error`` says why Zenodo could not be read, or the publication not stored (``""`` when
    nothing failed). When only the list of the files could not be read, ``remote`` still
    holds the state and the DOI that Zenodo gave (#2006).
    """

    record: DepositRecord
    remote: RemoteDeposit | None = None
    stored: bool = False
    error: str = ""

    def to_dict(self) -> dict[str, Any]:
        """Return the state as a report writes it."""
        return {
            "record": self.record.to_dict(),
            "remote": self.remote.to_dict() if self.remote is not None else None,
            "stored": self.stored,
            "error": self.error,
        }


@dataclasses.dataclass(frozen=True)
class DepositStatusResult:
    """The deposits of the project on the site, in the order the project stored them."""

    site: str
    deposits: tuple[DepositState, ...]

    def problem(self) -> str:
        """Return how many deposits could not be read or stored, or ``""``."""
        failed = sum(1 for d in self.deposits if d.error)
        return f"{failed} deposit(s) could not be read or stored" if failed else ""

    def to_dict(self) -> dict[str, Any]:
        """Return the result as a report writes it."""
        return {"site": self.site, "deposits": [d.to_dict() for d in self.deposits]}


@dataclasses.dataclass(frozen=True)
class DepositPublishResult:
    """The publication, and the row that the project stored for it."""

    site: str
    record: DepositRecord
    publication: Publication

    def to_dict(self) -> dict[str, Any]:
        """Return the result as a report writes it."""
        return {
            "site": self.site,
            "record": self.record.to_dict(),
            "publication": self.publication.to_dict(),
        }


def _not_whole(state: Reconciliation) -> str:
    if state.whole:
        return ""
    return (
        f"the draft is not whole: {len(state.incomplete)} not complete, "
        f"{len(state.missing)} missing, {len(state.extra)} not in the package"
    )


# --- shared steps -----------------------------------------------------------------------------


def _client(site: str) -> ZenodoClient:
    """Return a client of ``site``; the tests replace this function with a recorded opener."""
    from tether.deposit.zenodo import ZenodoClient  # noqa: PLC0415

    return ZenodoClient(site)


def _connect(site: str) -> ZenodoClient:
    """Return a client of ``site``, or refuse when the token is missing (never named)."""
    from tether.deposit.token_store import CredentialStoreError  # noqa: PLC0415
    from tether.deposit.zenodo import TokenMissing  # noqa: PLC0415

    try:
        return _client(site)
    except TokenMissing as exc:
        raise RequestRefused(str(exc)) from exc
    except CredentialStoreError as exc:
        raise CommandFailed(str(exc)) from exc


def _open(path: str) -> Project:
    from tether.project.core import Project  # noqa: PLC0415

    try:
        return Project.open(path)
    except (OSError, ValueError) as exc:
        raise RequestRefused(f"cannot open {path}: {exc}") from exc


def _rows(
    project: Project | None, site: str | None, rows: Sequence[DepositRecord] | None = None
) -> list[DepositRecord]:
    """Return the deposit rows of the project on ``site``, from ``rows`` when they are given.

    With ``None`` for ``site``, return those of both sites.
    """
    from tether.project.deposits import read_deposits  # noqa: PLC0415

    if rows is None and project is not None:
        try:
            rows = read_deposits(project.path)
        except (OSError, KeyError, ValueError) as exc:
            raise RequestRefused(f"cannot read the deposits of {project.path}: {exc}") from exc
    return [r for r in rows or () if site is None or r.site == site]


def _manifest_sha256(package: Path) -> str:
    """Return the SHA-256 of the ``manifest.json`` of ``package``."""
    from tether.project.package import MANIFEST_NAME  # noqa: PLC0415

    try:
        data = (package / MANIFEST_NAME).read_bytes()
    except OSError as exc:
        raise RequestRefused(
            f"{package} is not a package: its {MANIFEST_NAME} cannot be read: {exc}"
        ) from exc
    return hashlib.sha256(data).hexdigest()


def _draft_of(rows: list[DepositRecord], deposit_id: int | None, sha: str, site: str) -> int:
    """Return the deposit id of the draft of the package that the project holds on ``site``.

    With ``deposit_id``, that deposit must be a draft of the project bound to the package.
    Without it, the latest such draft is used.
    """
    if deposit_id is None:
        drafts = [r for r in rows if r.is_draft and r.manifest_sha256 == sha]
        if not drafts:
            raise RequestRefused(
                f"the project holds no draft of this package on the {site} site; "
                "make one with tether deposit draft"
            )
        return drafts[-1].deposit_id
    row = next((r for r in rows if r.deposit_id == deposit_id), None)
    if row is None:
        raise RequestRefused(
            f"deposit {deposit_id} is not a draft of this project on the {site} site; "
            f"tether deposit draft --deposit-id {deposit_id} records a draft in the project"
        )
    if not row.is_draft:
        raise RequestRefused(
            f"deposit {deposit_id} on the {site} site is published ({row.doi}); a published "
            "record never changes"
        )
    if row.manifest_sha256 != sha:
        raise RequestRefused(
            f"deposit {deposit_id} on the {site} site is bound to another package: the "
            f"project records the manifest SHA-256 {row.manifest_sha256}"
        )
    return deposit_id


def _locked(
    project: Project,
    work: Callable[[Project, Callable[[], None]], Any],
    *,
    session: bool = False,
) -> Any:
    """Run ``work(project, guard)`` under the project's writer lock, then release it.

    With ``session``, ``project`` is the handle of the window: it holds the lock already, and
    it keeps it (#956).

    ``guard`` checks that the lock taken here is still this command's. A lock that is
    already there is refused before any request to Zenodo, this process's own included, as
    the commands of the correction pages refuse it (#1770).
    """
    from tether.project import lock  # noqa: PLC0415

    if session:
        return _under_lock(project, work)
    me = lock.local_identity()
    try:
        held = lock.acquire(project.path, identity=me, allow_existing_owner=False)
    except lock.LockedError as exc:
        if exc.owner is not None and exc.owner.identity == me:
            raise CommandFailed(
                f"the lock of {project.path} carries this process's identity, so another "
                "handle holds it or one left it behind; release it first"
            ) from exc
        raise CommandFailed(f"cannot take the lock of {project.path}: {exc}") from exc
    except (lock.LockError, OSError) as exc:
        raise CommandFailed(f"cannot take the lock of {project.path}: {exc}") from exc
    project._held_lock = held  # the handle releases it, nonce-checked, below
    try:
        return _under_lock(project, work)
    finally:
        project.release_lock()


def _under_lock(project: Project, work: Callable[[Project, Callable[[], None]], Any]) -> Any:
    """Run ``work(project, guard)`` under the lock that ``project`` holds."""
    from tether.deposit.zenodo import DepositError  # noqa: PLC0415
    from tether.project import lock  # noqa: PLC0415

    try:
        nonce = project._assert_held_lock()

        def guard() -> None:
            project._assert_held_lock(expected_nonce=nonce)

        return work(project, guard)
    except (DepositError, lock.LockError, OSError, ValueError) as exc:
        raise CommandFailed(str(exc)) from exc


def _lock_keeper(
    held: Project,
    guard: Callable[[], None],
    *,
    cancel: CancelToken | None = None,
    session: bool = False,
) -> CancelToken:
    """Return a cancel token that keeps the writer lock during a long read or transfer.

    The client asks the token between the blocks of each file that it reads or sends. Each
    ``_REFRESH_S`` seconds the token checks that the lock is still this command's and
    refreshes it, so a long check or upload never leaves a stale lock that another writer
    can take. A lock that another writer took raises and stops the step (#958).
    ``cancel`` is the token of the caller, asked first. With ``session``, the window
    refreshes its own lock (#956).
    """
    from tether.project.jobs import CancelToken  # noqa: PLC0415

    class _Keeper(CancelToken):
        def __init__(self) -> None:
            super().__init__()
            self._last = time.monotonic()

        def raise_if_cancelled(self) -> None:
            super().raise_if_cancelled()
            if cancel is not None:
                cancel.raise_if_cancelled()
            if time.monotonic() - self._last >= _REFRESH_S:
                guard()
                if not session:
                    held.refresh_lock()
                self._last = time.monotonic()

    return _Keeper()


def _access_notices(access: object) -> tuple[str, ...]:
    """Return the notice of #955 when the files of the record are embargoed or restricted."""
    from tether.deposit.metadata import PUBLIC_METADATA_NOTICE  # noqa: PLC0415

    return (PUBLIC_METADATA_NOTICE,) if access in _CLOSED else ()


# --- the commands -----------------------------------------------------------------------------


def run_draft(request: DepositDraftRequest, *, held: Any = None) -> DepositDraftResult:
    """Make or continue the draft, record it in the project, then set its metadata.

    The metadata file is checked before any request: a file with an error sends nothing.
    The draft to continue is chosen under the writer lock, so a second command continues the
    draft of the first and never makes another (#2006). The draft is recorded before its
    metadata is sent, so a draft that Zenodo made is never left out of the project when the
    metadata fails. With ``held``, the handle of the window, the project also keeps the
    metadata for the next deposit, before any request (#956).
    """
    from tether.deposit.metadata import (  # noqa: PLC0415
        check_metadata,
        read_metadata_file,
        to_zenodo,
    )
    from tether.project.deposit_metadata import save_deposit_metadata  # noqa: PLC0415
    from tether.project.deposits import DepositRecordError, record_draft  # noqa: PLC0415

    site, session = site_name(request.sandbox), held is not None
    try:
        record = read_metadata_file(request.metadata)
    except ValueError as exc:
        raise RequestRefused(str(exc)) from exc
    check = check_metadata(record)
    if not check.ok:
        raise RequestRefused(
            "\n".join(
                [
                    f"the metadata file {request.metadata} has errors, so nothing was sent:",
                    *(f"  {error}" for error in check.errors),
                ]
            )
        )
    metadata = to_zenodo(record)
    package = Path(request.package)
    sha = _manifest_sha256(package)
    project = held or _open(request.project)
    client = _connect(site)

    def again(deposit_id: int) -> str:
        given = {"--metadata": request.metadata, "--deposit-id": deposit_id}
        where = (request.project, request.package)
        return command_line("draft", *where, options=given, sandbox=request.sandbox)

    def work(held: Project, guard: Callable[[], None]) -> DepositDraftResult:
        # Read under the lock: another command can have stored a draft until it was taken.
        rows = _rows(held, site)
        deposit_id = request.deposit_id
        if deposit_id is None:
            drafts = [r for r in rows if r.is_draft and r.manifest_sha256 == sha]
            deposit_id = drafts[-1].deposit_id if drafts else None
        elif any(r.deposit_id == deposit_id for r in rows):
            _draft_of(rows, deposit_id, sha, site)  # refuses a published row or another package
        made = deposit_id is None
        guard()
        if session:
            save_deposit_metadata(held, record)
        draft = client.create_draft(package) if made else client.open_draft(deposit_id, package)
        try:
            record_draft(held, draft)
        except (DepositRecordError, OSError, RuntimeError) as exc:
            raise CommandFailed(
                f"Zenodo holds the draft {draft.deposit_id} on the {site} site, but the project "
                f"could not record it: {exc}. This command records it:\n"
                f"  {again(draft.deposit_id)}"
            ) from exc
        try:
            client.set_metadata(draft, metadata)
        except RuntimeError as exc:
            raise CommandFailed(
                f"the draft {draft.deposit_id} on the {site} site is recorded in the project, "
                f"but its metadata was not set: {exc} This command sets it:\n"
                f"  {again(draft.deposit_id)}"
            ) from exc
        return DepositDraftResult(
            site, draft.deposit_id, draft.manifest_sha256, made, check.notices
        )

    return _locked(project, work, session=session)


def run_upload(
    request: DepositUploadRequest,
    *,
    progress: Callable[[int, int], None] | None = None,
    on_file: Callable[[str], None] | None = None,
    cancel: Any = None,
    held: Any = None,
    rows: Any = None,
) -> DepositUploadResult:
    """Send each file of the package that the draft does not hold complete.

    ``progress(sent, total)`` counts the bytes sent. The writer lock of the project is held
    for the whole upload and refreshed while files are read and sent; a lock that another
    writer takes stops the upload, and the draft keeps the files that were sent complete.
    ``cancel`` stops the upload in the same way. ``on_file(name)`` names each file before it is
    sent. ``held`` and ``rows`` come from the window (see the module text).
    """
    site, session = site_name(request.sandbox), held is not None
    package = Path(request.package)
    sha = _manifest_sha256(package)
    project = held or _open(request.project)
    deposit_id = _draft_of(_rows(project, site, rows), request.deposit_id, sha, site)
    client = _connect(site)
    observers: dict[str, Any] = {} if on_file is None else {"on_file": on_file}

    def work(held: Project, guard: Callable[[], None]) -> DepositUploadResult:
        remote = client.read_deposit(deposit_id)
        draft = client.open_draft(deposit_id, package)
        guard()
        keeper = _lock_keeper(held, guard, cancel=cancel, session=session)
        state = client.upload(draft, package, cancel=keeper, progress=progress, **observers)
        notices = _access_notices(remote.metadata.get("access_right"))
        return DepositUploadResult(site, deposit_id, state, notices, remote)

    return _locked(project, work, session=session)


def run_reconcile(
    request: DepositReconcileRequest,
    *,
    cancel: Any = None,
    rows: Any = None,
    show_deposit: bool = False,
) -> DepositReconcileResult:
    """Compare the files of the draft with the files of the package; a read with no lock.

    With ``show_deposit``, the result also holds the deposit as Zenodo shows it, which a person
    reads before a publication, and a deposit that Zenodo shows as published is compared too
    (#956). ``cancel`` is asked while the files of the package are read.
    """
    from tether.deposit.zenodo import DepositError  # noqa: PLC0415

    site = site_name(request.sandbox)
    package = Path(request.package)
    sha = _manifest_sha256(package)
    held_rows = _rows(_open(request.project), site) if rows is None else _rows(None, site, rows)
    deposit_id = _draft_of(held_rows, request.deposit_id, sha, site)
    client = _connect(site)
    observers: dict[str, Any] = {} if cancel is None else {"cancel": cancel}
    try:
        remote = client.read_deposit(deposit_id) if show_deposit else None
        if remote is not None and remote.published:
            state = client.check_publication(deposit_id, package, **observers)
        else:
            draft = client.read_draft(deposit_id, package)
            state = client.reconcile(draft, package, **observers)
    except DepositError as exc:
        raise CommandFailed(str(exc)) from exc
    return DepositReconcileResult(site, deposit_id, state, remote)


def run_status(request: DepositStatusRequest, *, held: Any = None) -> DepositStatusResult:
    """Read each deposit of the project on the site, and store a publication Zenodo shows.

    A published row needs no request: a published record never changes. A draft row is read
    on Zenodo. When Zenodo shows it as published, the files of the record are compared with
    the files of ``request.package`` (size and MD5 of each, as a reconcile compares them), and
    the publication is stored in the project under the writer lock only when the record
    holds that package and no other file. Without the package of the draft, nothing is
    stored: the record could have changed on the Zenodo website before it was published
    (#958). A deposit that cannot be read, checked or stored is named in its ``error``, and
    the other deposits are still read. When only the list of its files cannot be read, the
    state and the DOI that Zenodo gave are kept, and nothing is stored (#2006).
    """
    from tether.deposit.zenodo import DepositError  # noqa: PLC0415

    site = site_name(request.sandbox)
    package = None if request.package is None else Path(request.package)
    sha = None if package is None else _manifest_sha256(package)
    session, project = held is not None, held or _open(request.project)
    rows = _rows(project, site)
    if request.deposit_id is not None:
        rows = [r for r in rows if r.deposit_id == request.deposit_id]
        if not rows:
            raise RequestRefused(
                f"the project holds no deposit {request.deposit_id} on the {site} site"
            )
    client = _connect(site) if any(r.is_draft for r in rows) else None
    states: list[DepositState] = []
    for row in rows:
        if client is None or not row.is_draft:
            states.append(DepositState(row))
            continue
        try:
            remote = client.read_deposit(row.deposit_id, partial=True)
        except DepositError as exc:
            states.append(DepositState(row, error=str(exc)))
            continue
        unlisted = remote.files_error and (
            f"the list of its files could not be read: {remote.files_error}"
        )
        if not remote.published:
            states.append(DepositState(row, remote, error=unlisted))
            continue
        shown = "Zenodo shows the deposit as published, but it was not stored"
        if unlisted:
            states.append(DepositState(row, remote, error=f"{shown}: {unlisted}"))
            continue
        if package is None or sha != row.manifest_sha256:
            why = (
                "give the package of the deposit with --package, so that its files are checked"
                if package is None
                else f"{package} is not the package that the project records for it"
            )
            states.append(DepositState(row, remote, error=f"{shown}: {why}"))
            continue
        try:
            found = client.check_publication(row.deposit_id, package)
        except DepositError as exc:
            states.append(DepositState(row, remote, error=f"{shown}: {exc}"))
            continue
        if not found.whole:
            why = (
                f"the record does not hold the files of {package}: {len(found.incomplete)} "
                f"not complete, {len(found.missing)} missing, {len(found.extra)} not in the package"
            )
            states.append(DepositState(row, remote, error=f"{shown}: {why}"))
            continue
        try:
            stored = _store_publication(
                project,
                client.read_publication(row.deposit_id, row.manifest_sha256),
                session=session,
            )
        except (DepositError, CommandFailed) as exc:
            states.append(DepositState(row, remote, error=f"{shown}: {exc}"))
            continue
        states.append(DepositState(stored, remote, stored=True))
    return DepositStatusResult(site, tuple(states))


def _store_publication(
    project: Project, publication: Publication, *, session: bool
) -> DepositRecord:
    """Store ``publication`` in the project under the writer lock; return the stored row."""
    from tether.project.deposits import record_publication  # noqa: PLC0415

    def work(held: Project, guard: Callable[[], None]) -> DepositRecord:
        guard()
        return record_publication(
            held,
            publication,
            title=publication.title,
            creators=publication.creators,
            publication_date=publication.publication_date,
        )

    return _locked(project, work, session=session)


def publish(
    project: str,
    package: str,
    deposit_id: int,
    *,
    sandbox: bool = False,
    metadata: Mapping[str, Any] | None = None,
    held: Project | None = None,
    cancel: CancelToken | None = None,
) -> DepositPublishResult:
    """Publish the draft ``deposit_id`` of ``project``. A publication cannot be undone.

    Not a registered command: no recipe can name it. The project must hold ``deposit_id`` as
    a draft on the site, bound to ``package``; else nothing is sent. The writer lock of the
    project is held from the check to the store, so no upload of the project runs meanwhile.
    It is refreshed while the client checks the files, and checked again just before the
    publish request: a lock that another writer took stops the publication before it is
    sent. The client publishes only the manifest checked here (#958).

    The window gives the ``metadata`` that the person read, and a draft that holds another one
    is refused; it also gives its handle ``held`` and a ``cancel`` token, which is asked only
    before the publish request (#956).

    Raises
    ------
    RequestRefused
        If the deposit is not a draft of the project for ``package`` on the site, or the
        token is missing. Nothing is sent.
    CommandFailed
        If Zenodo refused or did not confirm the publication, or if the project could not
        store it. The message says what to do next; it never asks to publish again.
    """
    from tether.deposit.zenodo import DepositError, NotPublished  # noqa: PLC0415
    from tether.project import lock  # noqa: PLC0415
    from tether.project.deposits import DepositRecordError, record_publication  # noqa: PLC0415

    site, session = site_name(sandbox), held is not None
    folder = Path(package)
    sha = _manifest_sha256(folder)
    opened = held or _open(project)
    observers: dict[str, Any] = {} if metadata is None else {"metadata": metadata}
    _draft_of(_rows(opened, site), deposit_id, sha, site)
    client = _connect(site)
    given = {"--package": package, "--deposit-id": deposit_id}
    later = command_line("status", project, options=given, sandbox=sandbox)

    def work(held: Project, guard: Callable[[], None]) -> DepositPublishResult:
        def confirm() -> None:
            if cancel is not None:
                cancel.raise_if_cancelled()  # the last reads of the draft ask no token
            guard()

        guard()
        try:
            publication = client.publish(
                deposit_id,
                folder,
                manifest_sha256=sha,
                cancel=_lock_keeper(held, guard, cancel=cancel, session=session),
                confirm=confirm,
                **observers,
            )
        except lock.LockError as exc:
            raise CommandFailed(
                f"nothing was published: the lock of {held.path} is no longer this command's "
                f"({exc})"
            ) from exc
        except NotPublished as exc:
            raise CommandFailed(
                f"{exc} Run this command later: it stores the record when Zenodo shows it as "
                f"published. Do not publish it again before that.\n  {later}"
            ) from exc
        except DepositError as exc:
            raise CommandFailed(f"nothing was published: {exc}") from exc
        try:
            stored = record_publication(
                held,
                publication,
                title=publication.title,
                creators=publication.creators,
                publication_date=publication.publication_date,
            )
        except (DepositRecordError, OSError, RuntimeError) as exc:
            raise CommandFailed(
                f"Zenodo published deposit {deposit_id} on the {site} site ({publication.doi}), "
                f"but the project could not store it: {exc}. This command stores it:\n  {later}"
            ) from exc
        return DepositPublishResult(site, stored, publication)

    return _locked(opened, work, session=session)


# --- the token (#956) -------------------------------------------------------------------------


def keep_token(site: str, token: str) -> str:
    """Keep ``token`` as the token of ``site`` in the credential store; return the store's name.

    Raise `RequestRefused` for a text that is no token, and `CommandFailed` when the store
    does not keep it. No message holds the token (#954).
    """
    from tether.deposit.token_store import CredentialStoreError, store_token  # noqa: PLC0415

    try:
        return store_token(site, token)
    except ValueError as exc:
        raise RequestRefused(str(exc)) from exc
    except CredentialStoreError as exc:
        raise CommandFailed(str(exc)) from exc


def check_token(site: str) -> None:
    """Ask Zenodo for one deposit with the token of ``site``; raise when it is refused."""
    from tether.deposit.zenodo import DepositError  # noqa: PLC0415

    client = _connect(site)
    try:
        client.check_token()
    except DepositError as exc:
        raise CommandFailed(str(exc)) from exc


def remove_token(site: str) -> bool:
    """Remove the token of ``site`` from the credential store; return whether it held one."""
    from tether.deposit.token_store import CredentialStoreError, delete_token  # noqa: PLC0415

    try:
        return delete_token(site)
    except CredentialStoreError as exc:
        raise CommandFailed(str(exc)) from exc


def token_variable() -> str:
    """Return the name of the variable that replaces the stored token, ``""`` when not set."""
    from tether.deposit.zenodo import TOKEN_VARIABLE  # noqa: PLC0415

    return TOKEN_VARIABLE if os.environ.get(TOKEN_VARIABLE, "").strip() else ""


# --- what the window reads (#956) -------------------------------------------------------------


def site_address(site: str) -> str:
    """Return the address of ``site``, ``"sandbox"`` or ``"production"``."""
    from tether.deposit.zenodo import SITES  # noqa: PLC0415

    return SITES[site]


def project_deposits(project: str | Path) -> tuple[DepositRecord, ...]:
    """Return each deposit of ``project``, on both sites, in the order it was stored."""
    return tuple(_rows(_open(str(project)), None))


def project_metadata(project: str | Path) -> dict[str, Any] | None:
    """Return the metadata that ``project`` keeps for the next deposit, or ``None``."""
    from tether.project.deposit_metadata import read_deposit_metadata  # noqa: PLC0415

    try:
        saved = read_deposit_metadata(project)
    except (OSError, KeyError, ValueError) as exc:
        raise RequestRefused(f"cannot read the saved metadata: {exc}") from exc
    return None if saved is None else saved.record.to_dict()


def metadata_choices() -> dict[str, tuple[tuple[str, str], ...]]:
    """Return the ids and the names that the metadata takes, by field."""
    from tether.deposit.metadata import ACCESS, FUNDERS, LICENCES, RELATIONS  # noqa: PLC0415

    return {
        "access": tuple((a, a) for a in ACCESS),
        "funder": tuple(sorted(FUNDERS.items(), key=lambda item: item[1])),
        "licence": tuple((name, name) for name in sorted(LICENCES)),
        "relation": tuple((n, re.sub("([A-Z])", r" \1", n).lower()) for n in RELATIONS),
    }


def metadata_record(**fields: Any) -> dict[str, Any]:
    """Return ``fields`` as the data of a metadata file, with its format and version."""
    from tether.deposit.metadata import FILE_FORMAT, FILE_VERSION  # noqa: PLC0415

    return {"format": FILE_FORMAT, "version": FILE_VERSION, **fields}


def check_metadata_record(
    data: Mapping[str, Any],
) -> tuple[tuple[tuple[str, str], ...], tuple[str, ...]]:
    """Check metadata in its file form: return each ``(field, problem)`` and the notices."""
    from tether.deposit.metadata import DepositMetadata, check_metadata  # noqa: PLC0415

    check = check_metadata(DepositMetadata.from_dict(data))
    return tuple((e.field, e.message) for e in check.errors), check.notices


def write_metadata(data: Mapping[str, Any], path: str | Path) -> Path:
    """Write metadata to the file that ``tether deposit draft --metadata`` reads."""
    from tether.deposit.metadata import DepositMetadata, write_metadata_file  # noqa: PLC0415

    try:
        return write_metadata_file(DepositMetadata.from_dict(data), path)
    except OSError as exc:
        raise CommandFailed(f"cannot write {path}: {exc}") from exc


def read_metadata(path: str | Path) -> dict[str, Any]:
    """Read a metadata file in its file form; raise `RequestRefused` when it is none."""
    from tether.deposit.metadata import read_metadata_file  # noqa: PLC0415

    try:
        return read_metadata_file(path).to_dict()
    except ValueError as exc:
        raise RequestRefused(str(exc)) from exc


def failure_kind(error: BaseException | None) -> str:
    """Return what kind of failure ``error`` is, for the words that the window shows (#956).

    ``"token_missing"``, ``"token_refused"`` (expired, revoked or not valid), ``"scope"``,
    ``"store"`` (the credential store), ``"quota"``, ``"gone"`` (Zenodo has no such deposit),
    ``"connection"``, ``"busy"`` (Zenodo answers with an error of its own), ``"unconfirmed"``
    (a publication that Zenodo did not show), or ``""`` for any other failure.
    """
    from tether.deposit.token_store import CredentialStoreError  # noqa: PLC0415
    from tether.deposit.zenodo import (  # noqa: PLC0415
        DepositError,
        NotPublished,
        TokenMissing,
        _Transient,
    )

    chain: list[BaseException] = []
    while error is not None and error not in chain:
        chain.append(error)
        error = error.__cause__
    for kind, types in (
        ("unconfirmed", NotPublished),
        ("token_missing", TokenMissing),
        ("store", CredentialStoreError),
    ):
        if any(isinstance(each, types) for each in chain):
            return kind
    found = next((each for each in chain if isinstance(each, DepositError)), None)
    if found is None:
        return ""
    if found.status in _KINDS:
        return _KINDS[found.status]
    # Zenodo names a full quota only in the text of the answer, with the code 400.
    if found.status == 400 and _QUOTA.search(str(found)):
        return "quota"
    if any(isinstance(each, _Transient) for each in chain):
        return "connection" if found.status is None else "busy"
    return ""
