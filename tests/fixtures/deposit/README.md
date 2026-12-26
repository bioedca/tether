<!--
SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
SPDX-License-Identifier: GPL-3.0-or-later
-->

# Recorded answers of the Zenodo deposit API

`zenodo-answers.json` holds the answers that `tests/test_deposit_zenodo.py` replays to the
client of `tether.deposit.zenodo` (#953, ADR-0169). No test and no CI job reaches a Zenodo site
(card D4, option A).

- **Source.** The answers follow the shapes that <https://developers.zenodo.org/> gives for the
  deposit API, REST API version 1.0, read on 2026-12-12 through Context7
  (`/websites/developers_zenodo`). They were written for the tests and not captured from a live
  site. The deposit on the sandbox before each release (`docs/release.md`, step 4) checks the
  client against the live site.
- **No secret.** The recordings hold no token and no `Authorization` header. A test checks this.
- **Placeholders.** `{size:PATH}` and `{md5:PATH}` stand for the size and the MD5 of the file
  `PATH` of the test package, which the test writes. `{"$resource": NAME}` stands for the
  deposit `NAME` of `resources`.
- **Scenarios.** Each scenario is the list of requests that the client sends, in order, each
  with its answer. A request with `"stop": true` sends one block and then loses its connection.
- **The commands.** The scenarios whose names start with `cli-` are the requests that the
  commands `tether deposit draft`, `upload`, `reconcile`, `status` and `publish` send (#958).
  `tests/test_cli_deposit.py` replays them. Each was put together from the exchanges of
  `new-draft-to-publication`, in the order that the command sends its requests. In
  `cli-status-files-unavailable`, each request for the list of files gets HTTP 503 (#2006).
