# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""The deposit of a package on Zenodo (FR-DEPOSIT, ADR-0169).

This subpackage is the only code of Tether that sends a deposit. It is the second
exception to "no outbound network" (PRD §7.12): it sends requests only to the Zenodo site
that the caller selects, and only in a deposit that the user starts.

* [`tether.deposit.zenodo`][] is the client: it makes or continues a draft, uploads the
  files of a package (ADR-0166), compares the checksum of each file, reconciles after a
  stop, sets the metadata and publishes.
* [`tether.deposit.token_store`][] keeps the personal access token of each Zenodo site in
  the credential store of the operating system, and gives the client its token (#954).
* [`tether.deposit.metadata`][] is the deposit metadata record (#955): its check against
  the rules of the deposit API, its ``metadata`` object for the API and its JSON file.

The subpackage imports no Qt module. Its one package outside the standard library is
``keyring``, which the token store imports only when it uses the store.
"""
