# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""The Zenodo token in the credential store of the operating system (#954, ADR-0169).

The user pastes a personal access token one time. [`store_token`][] keeps it in the
credential store of the operating system: the Windows Credential Manager, the macOS
Keychain, or the Secret Service on Linux. Each site of
[`SITES`][tether.deposit.zenodo.SITES] has its own entry ([`SERVICES`][]), so the sandbox
and the production site have separate tokens. [`read_token`][] is the one function that
gives a deposit its token: the variable
[`TOKEN_VARIABLE`][tether.deposit.zenodo.TOKEN_VARIABLE] when it is set, else the entry of
the site. [`ZenodoClient`][tether.deposit.zenodo.ZenodoClient] calls it.
[`delete_token`][] removes the entry from each store that can run on the computer.

* **No file holds the token.** The module uses only the stores above, through the package
  ``keyring``. It ignores a backend that a keyring setting or another package adds, since
  such a backend can keep the token in a file. On a computer with none of these stores,
  [`store_token`][] and [`delete_token`][] raise [`NoCredentialStore`][], and
  [`read_token`][] raises [`TokenMissing`][tether.deposit.zenodo.TokenMissing]. Each
  message names the variable.
* **No text holds the token.** No error text, log line or returned value of this module
  holds it. A token with a space, a line break, a control character or a character that is
  not ASCII is refused before it is stored or sent.

The module imports no Qt module. It imports ``keyring`` only when it uses the store.
"""

from __future__ import annotations

import importlib
import os
from typing import Any

from tether.deposit.zenodo import SITES, TOKEN_VARIABLE, DepositError, TokenMissing

__all__ = [
    "ACCOUNT",
    "SERVICES",
    "CredentialStoreError",
    "NoCredentialStore",
    "delete_token",
    "read_token",
    "store_token",
]

#: The service name of the entry of each site in the credential store.
SERVICES = {site: f"Tether Zenodo {site}" for site in SITES}
#: The user name of each entry. The store needs one, and the token is the secret.
ACCOUNT = "personal access token"

#: The stores that the module uses: the module and class of the ``keyring`` backend, and the
#: name that a message gives. A store is used only if its backend can run on this computer.
_STORES = (
    ("keyring.backends.Windows", "WinVaultKeyring", "the Windows Credential Manager"),
    ("keyring.backends.macOS", "Keyring", "the macOS Keychain"),
    ("keyring.backends.SecretService", "Keyring", "the Secret Service"),
    ("keyring.backends.libsecret", "Keyring", "the Secret Service"),
    ("keyring.backends.kwallet", "DBusKeyring", "KDE Wallet"),
)
#: The stores whose ``keyring`` backend reports no failed write or delete. ``DBusKeyring`` of
#: ``keyring`` 25.7.0 drops the return codes of KDE Wallet, so the entry is read back (#1993).
_UNREPORTED = frozenset({"KDE Wallet"})
_NAMES = "the Windows Credential Manager, the macOS Keychain or the Secret Service on Linux"


class CredentialStoreError(DepositError):
    """The credential store refused a request, for example because it is locked."""


class NoCredentialStore(CredentialStoreError):  # noqa: N818 - the name says what is wrong
    """No credential store that Tether can use is on this computer."""


def _no_store_text() -> str:
    return (
        f"This computer has no credential store that Tether can use ({_NAMES}). "
        f"Set the variable {TOKEN_VARIABLE} to the token for each deposit instead. "
        "Tether never writes the token to a file."
    )


def _usable(value: str) -> bool:
    """Return whether ``value`` is a token that a header can carry with no change.

    A space, a line break, a control character or a character that is not ASCII can make
    the HTTP library put the whole header, with the token, in its error.
    """
    return bool(value) and all("!" <= char <= "~" for char in value)


def _check_site(site: str) -> str:
    if site not in SITES:
        raise ValueError(f"site must be one of {sorted(SITES)}, not {site!r}")
    return SERVICES[site]


def _found_stores() -> list[tuple[str, Any]]:
    """Return the name and the ``keyring`` backend class of each store that can run here.

    The store with the highest priority is first, as ``keyring`` would choose it. A keyring
    setting (``PYTHON_KEYRING_BACKEND`` or ``keyringrc.cfg``) and the backends of other
    packages are not read.
    """
    found: list[tuple[float, str, Any]] = []
    for module_name, class_name, name in _STORES:
        try:
            backend = getattr(importlib.import_module(module_name), class_name)
            priority = float(backend.priority)
        except Exception:  # a store that cannot run here is not used
            continue
        if priority >= 1:
            found.append((priority, name, backend))
    found.sort(key=lambda entry: entry[0], reverse=True)
    return [(name, backend) for _, name, backend in found]


def _os_store() -> tuple[str, Any]:
    """Return the name and the ``keyring`` backend of the credential store of this computer.

    It is the first store of [`_found_stores`][].

    Raises
    ------
    NoCredentialStore
        If none of the stores can run on this computer.
    """
    found = _found_stores()
    if not found:
        raise NoCredentialStore(_no_store_text())
    name, backend = found[0]
    return name, backend()


def _refused(name: str, action: str, why: Exception | str, token: str = "") -> CredentialStoreError:
    """Return the error of a refused request; its text never holds ``token``."""
    detail = why if isinstance(why, str) else f"{type(why).__name__}: {why}"
    if token:
        detail = detail.replace(token, "<token>")
    return CredentialStoreError(
        f"{name[0].upper()}{name[1:]} did not {action} ({detail}). Unlock the store and try "
        f"again, or set the variable {TOKEN_VARIABLE} to the token instead."
    )


def store_token(site: str, token: str) -> str:
    """Keep ``token`` as the token of ``site`` in the credential store.

    The token replaces the one that the entry of the site held. Spaces and line breaks
    around it, which a paste can add, are removed.

    Returns
    -------
    str
        The name of the store, for example ``"the macOS Keychain"``.

    Raises
    ------
    ValueError
        If ``site`` is not a key of [`SITES`][tether.deposit.zenodo.SITES], or if the
        token is empty or holds a character that a Zenodo token does not hold. The message
        does not hold the token.
    NoCredentialStore
        If this computer has no credential store that Tether can use. Nothing is written.
    CredentialStoreError
        If the store refused to keep the token, or if KDE Wallet does not hold it after
        the write.
    """
    service = _check_site(site)
    value = token.strip()
    if not _usable(value):
        raise ValueError(
            "The token is empty or holds a character that a Zenodo token does not hold (a "
            "space, a line break, a control character or a character that is not ASCII). "
            "Copy the token again."
        )
    name, store = _os_store()
    try:
        store.set_password(service, ACCOUNT, value)
        kept = name not in _UNREPORTED or store.get_password(service, ACCOUNT) == value
    except Exception as exc:
        raise _refused(name, f"keep the {site} token", exc, value) from None
    if not kept:
        raise _refused(name, f"keep the {site} token", "no error, but it does not hold it")
    return name


def read_token(site: str) -> str:
    """Return the token for a deposit on ``site``.

    The token is the value of [`TOKEN_VARIABLE`][tether.deposit.zenodo.TOKEN_VARIABLE]
    when the variable is set, for either site. Else it is the token that [`store_token`][]
    kept for ``site``.

    Raises
    ------
    ValueError
        If ``site`` is not a key of [`SITES`][tether.deposit.zenodo.SITES].
    TokenMissing
        If the variable is not set and the store holds no token for ``site``, or if this
        computer has no credential store. Also if the token holds a character that a
        token does not hold. The message names the variable and never holds the value.
    CredentialStoreError
        If the variable is not set and the store refused to give the token.
    """
    service = _check_site(site)
    value = os.environ.get(TOKEN_VARIABLE, "").strip()
    if value:
        if not _usable(value):
            raise TokenMissing(
                f"The variable {TOKEN_VARIABLE} holds a character that a Zenodo token does "
                "not hold (a space, a line break, a control character or a character that "
                "is not ASCII). Copy the token again and set the variable to the token only."
            )
        return value
    try:
        name, store = _os_store()
    except NoCredentialStore:
        raise TokenMissing(f"No Zenodo token for the {site} site. {_no_store_text()}") from None
    try:
        stored = store.get_password(service, ACCOUNT)
    except Exception as exc:
        raise _refused(name, f"give the {site} token", exc) from None
    stored = (stored or "").strip()
    if not stored:
        raise TokenMissing(
            f"No Zenodo token for the {site} site: {name} holds none, and the variable "
            f"{TOKEN_VARIABLE} is not set. Keep a personal access token of your Zenodo "
            "account, with the scopes deposit:write and deposit:actions, in the store, or "
            "set the variable to it."
        )
    if not _usable(stored):
        raise TokenMissing(
            f"The {site} token in {name} holds a character that a Zenodo token does not "
            "hold. Keep the token in the store again."
        )
    return stored


def _delete_entry(name: str, store: Any, site: str) -> bool:
    """Remove the token of ``site`` from one store; return whether the store held it."""
    service = SERVICES[site]
    try:
        if store.get_password(service, ACCOUNT) is None:
            return False
        store.delete_password(service, ACCOUNT)
        removed = name not in _UNREPORTED or store.get_password(service, ACCOUNT) is None
    except Exception as exc:
        raise _refused(name, f"remove the {site} token", exc) from None
    if not removed:
        raise _refused(name, f"remove the {site} token", "no error, but it still holds it")
    return True


def delete_token(site: str) -> bool:
    """Remove the token of ``site`` from the credential store.

    If more than one store can run on this computer, the token is removed from each, so a
    token that [`store_token`][] kept in another store does not come back into use. The
    variable [`TOKEN_VARIABLE`][tether.deposit.zenodo.TOKEN_VARIABLE] does not change.

    Returns
    -------
    bool
        ``True`` if a store held a token for ``site``, ``False`` if none did.

    Raises
    ------
    ValueError
        If ``site`` is not a key of [`SITES`][tether.deposit.zenodo.SITES].
    NoCredentialStore
        If this computer has no credential store that Tether can use.
    CredentialStoreError
        If a store refused to read or remove the token, or if KDE Wallet still holds it
        after the removal. The token is still removed from each other store.
    """
    _check_site(site)
    stores = [_os_store(), *((name, backend()) for name, backend in _found_stores()[1:])]
    held = False
    refused: CredentialStoreError | None = None
    for name, store in stores:
        try:
            held = _delete_entry(name, store, site) or held
        except CredentialStoreError as exc:
            refused = refused or exc
    if refused is not None:
        raise refused
    return held
