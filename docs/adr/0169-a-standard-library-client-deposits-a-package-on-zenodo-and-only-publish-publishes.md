<!--
SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
SPDX-License-Identifier: GPL-3.0-or-later
-->

# 0169 — A standard-library client deposits a package on Zenodo, and only publish publishes

- **Status:** accepted
- **Date:** 2026-12-12
- **Deciders:** bioedca (issue #953 approved on the Decision Desk on 2026-12-11, card
  `approve-charter-b3`; card `b3-953-adr-0169`, version 2, option `allow`, answered on
  2026-12-12, added this record, the style budget of `docs/api/deposit.md` and the coverage
  floor of `tether.deposit` to Sprint B3's fence; the record itself is approved on its card at
  the pull request's head)
- **PRD anchor:** §7.14 (FR-DEPOSIT-3, FR-DEPOSIT-5, FR-DEPOSIT-6, FR-DEPOSIT-7), §2.2 (N5),
  §7.12 (outbound network), §12.8 (security)
- **Milestone:** M21
- **Issue:** [#953](https://github.com/bioedca/tether/issues/953)

## Context and problem statement

A package (ADR-0166) is a folder of files and one manifest. The user deposits it on Zenodo from
the user's own account (FR-DEPOSIT). An upload of many gigabytes can stop at any point, and a
published record cannot be deleted. Tether had no network client for a data repository. Which
client sends the package, which Zenodo API does it use, how does it check each file, and what
keeps a retry from publishing?

## Decision drivers

- **A published record cannot be deleted.** Publication is one explicit action (card B3, option
  A), and no retry, reconnection or cancel publishes.
- **Each file is checked.** The manifest gives a SHA-256 for each file. Zenodo gives an MD5.
- **A retry is file-level reconciliation** (FR-DEPOSIT-5). No resume inside a file is assumed.
- **The token stays secret** (FR-DEPOSIT-3). No project, export, log, report or error text holds
  it.
- **No central server** (N5) and a bounded network exception (§7.12, FR-DEPOSIT-7).
- **No test or CI job deposits on a live site** (card D4, option A).
- **The base lock changes only when it must.** A lock change is material and needs a re-lock.

## Considered options

For the client:

- **A. The standard library** (`urllib.request`), as the update check does (#248).
- **B. `requests`.** The base lock holds it, but only as a dependency of another package.
- **C. `httpx`.** The base lock does not hold it.

For the API:

- **D. The deposit API** that <https://developers.zenodo.org/> documents.
- **E. The records API of InvenioRDM**, on which Zenodo runs. Zenodo's developer page does not
  document it.

## Decision outcome

Chosen options: **A** and **D**, implemented in `src/tether/deposit/zenodo.py`
([`ZenodoClient`](../api/deposit.md)). The subpackage `tether.deposit` is the only code of Tether
that sends a deposit. #954 adds its credential store module beside it.

A needs no new package. B would add a direct use of a package that the lock holds only for
another package, so a later change of that package could remove it. C needs a re-lock. The
client needs a few JSON requests and one streamed upload for each file, and the standard library
does both. `conda-lock.yml` and `environment.yml` do not change.

### The API and its version

The client uses the deposit API, REST API version 1.0. Its documentation gives the last dated
change as 2017-10-04. It was read on 2026-12-12 through Context7 (`/websites/developers_zenodo`),
because this cloud session cannot open `developers.zenodo.org`. The client sends these
requests and no others:

| Request | What it does |
|---|---|
| `POST /api/deposit/depositions` | Makes an empty draft |
| `GET /api/deposit/depositions/:id` | Reads the draft or the record |
| `GET /api/deposit/depositions/:id/files` | Lists the files of the draft, each with its size and MD5 |
| `PUT <bucket>/<path>` | Sends one file to the bucket of the draft |
| `DELETE /api/deposit/depositions/:id/files/:file_id` | Deletes the copy of a file that is not complete |
| `PUT /api/deposit/depositions/:id` | Sets the metadata (#955) |
| `POST /api/deposit/depositions/:id/actions/publish` | Publishes, in `publish` only |

It never sends `discard`, `edit` or `newversion`, and it never deletes a draft. One setting,
`site`, selects `https://sandbox.zenodo.org` or `https://zenodo.org`. The user agent is
`Tether (+https://github.com/bioedca/tether)`, with no version and no address.

### The names of the files in the record

Each file keeps its path in the package, for example `movies/3f2a9c1b0d4e/run01.tif`. So the
record has the folders of the package, and a reader checks it with the manifest as it is. Zenodo
accepts such names: the public record 25017590, published on 2026-12-09, has files named
`models/olmoearth_v1_3/udf.py` (read through `https://zenodo.org/api/records/25017590` on
2026-12-12). The client quotes each part of the path in the URL. The deposit on the sandbox
before a release checks the names again.

### A draft is bound to its manifest

`create_draft` makes a draft and sends `manifest.json` first. `open_draft` continues a draft: it
sends `manifest.json` if the draft has none, and it refuses a draft whose `manifest.json` has
another size or MD5. A `Draft` keeps the site, the deposit id and the SHA-256 of the manifest,
and its `to_dict` gives what a caller keeps (#957, #958). Each later call checks that the
package still has that manifest. It refuses a draft of another site before any request,
because the same id names another deposit there. The SHA-256 that binds the draft comes from the
same bytes of `manifest.json` that the client parses and sends, and the upload checks the bytes
that it sends against it. `upload` stops before it changes a file when the draft no longer holds
that manifest, as `open_draft` does: another package or person changed the draft.

### The checksum of each file

The client reads each file one time as it sends it, and it computes the SHA-256 and the MD5 in
the same pass. The SHA-256 must be the one of the manifest, and the size and the MD5 must be the
ones of Zenodo's answer. A reconcile reads each file whose copy has the right size, with the
same two checks. So a file is complete only when Zenodo's copy is the file that the manifest
names.

**Note, 2026-12-24 (#1922).** Since #958, an upload reads and checks each file before it sends
the first byte of any file. It then checks the bytes again as it sends them. The client also
checks, before the first request and each time it opens a file, that the file is a regular file
inside the package and not a link. The manifest gives no SHA-256 for `README.txt`, but it holds
its text. So the size and the SHA-256 of `README.txt` must be the ones of that text in UTF-8.

### Reconcile and retry

`reconcile` lists each file as complete, not complete or missing, and each file of the draft that
is not in the package as extra. It changes nothing. `upload` keeps each complete file. It deletes
the copy of each file that is not complete, and it sends each such file and each missing file
from its start, in the order of `reconcile`. A file of the draft that is not in the package is
kept: the client deletes only a copy that it can name as a file of the package.

A request is sent again after a network failure or a transient answer (408, 429 and 5xx), up to
`attempts` times (3 by default). The wait is the `Retry-After` of the answer, at most 60 seconds,
or 1, 2, 4 ... seconds. Two requests are sent one time only, because Zenodo takes no key that
makes a second one harmless: the request that makes a draft, and the publish request. If the
answer to the first is lost, the error tells the user to look at the drafts of the account
before making another. After a lost answer to the upload of a file, the client lists the draft:
it keeps a copy that has the size and MD5 of the whole file that it sent, and it deletes any
other copy before it sends the file again from its start. Any other answer stops at once with
Zenodo's message. These numbers are not scientific tunables, so they have no row in PRD §11.2. A
cancel stops between the blocks of a file and before each deletion or upload of a file, and the
draft stays as it is.

### Publication

`publish(deposit_id, package)` is the only function that publishes. It needs the deposit id and
the package. It publishes only when the draft is bound to the package and holds each file of the
package complete and no other file. The publish request is sent one time. The client then reads
the record, up to five times, until Zenodo shows it as submitted, in state `done` and with a DOI.
If it does not, `publish` raises `NotPublished`, and `read_publication` can read it again later.
The client does not read the body of the answer to the publish request, only its code. If that
answer is lost, the client reads the record in the same way, and `NotPublished` says that Zenodo
can still publish it. A refusal of the request (any code that is not transient) raises
`DepositError`, and the draft is kept. The result gives the DOI, the concept DOI, the record id
and URL, the version text and the SHA-256 of the manifest, which #957 saves.

**Note, 2026-12-24 (#1922).** The result also says whether the SHA-256 of the manifest was
checked, in `manifest_checked`. It is true from `publish`, which compares the size and the MD5 of
`manifest.json` in the draft just before its request. It is false from `read_publication`, which
returns the SHA-256 that its caller gives. An upload sends each file to the bucket of the deposit
that it read, not to the one that the caller's `Draft` holds.

The check has a limit. The deposit API takes no condition with the publish request, and it has no
lock, so Zenodo publishes the draft as it is when the request arrives. The check holds only if
nothing else changes the draft between the check and the request. So Tether runs one upload or
publication of a draft at a time (#958 runs it as one job), and the user does not change the
draft on the Zenodo website meanwhile. The docstring of `publish` states this limit.

### The token

The client reads the token from `ZENODO_TOKEN` only, and the error names the variable when it is
not set. It refuses a value with a space, a line break, a control character or a character that is
not ASCII before it sends a request, because the HTTP library puts the whole header, with the
token, in the error for such a value. #954 adds the credential store. The token goes only in the `Authorization` header, never
in a URL. Each request goes only to the host of the selected site: a link in an answer to another
host is refused, and the client follows no redirect, so the header cannot reach another host. The
text form of the client and of each result holds no token. A log line gives the method, the URL
and the answer code. The tests search each log line, error text and result for the token.

### The credential store of #954

Issue #954 adds `keyring` (25.7.0 on conda-forge and PyPI on 2026-12-12, MIT) to
`environment.yml` and `conda-lock.yml`. It uses the store of each operating system: the Windows
Credential Manager, the macOS Keychain and the Secret Service on Linux. The backends and the API
were read through Context7 (`/jaraco/keyring`) on 2026-12-12. The re-lock and its
`conda-lock-verify` run belong to #954.

### No central server (N5)

The deposit goes from the user's computer to the user's own Zenodo account. Tether runs no server
and has no account, and Zenodo is a public archive that Tether does not operate. The client sends
requests only to the selected Zenodo site, and only in a deposit that the user starts. Nothing
runs in the background. In this record no command and no page calls the client: #958
adds the command, #956 the page, and #959 the section of `docs/privacy.md`.

### Jobs

An upload can take hours. #958 and #956 run it as a job of the coordinator of #895 (ADR-0126),
with the files as its parts. The client takes `cancel` and `progress` for this. The files of the
draft are the checkpoint: after a stop, `reconcile` reads them again.

**Note, 2026-12-13 (#958, card `b3-958-test-services`).** `tether deposit upload` and
`tether deposit publish` each hold the writer lock of the project for the whole command. So only
one upload or publication of a draft of that project runs at a time. A recipe step runs the
upload as a stored job of one part, as it runs each step. The files of the draft stay the
checkpoint: after a stop, the next upload reconciles and sends only the files that are not
complete. This note is for #958 only: #956 can still run its upload as a job with the files as
its parts.

### Tests

The tests replay the answers in `tests/fixtures/deposit/zenodo-answers.json` and make no network
call. The answers follow the shapes of the documentation. They were not captured from a live
site, because no test reaches one. They hold no token. Before each release, a named person makes
one deposit on the sandbox by hand and records the result (`docs/release.md`, step 4).

### Consequences

- Good: no retry, reconnection or cancel can publish or delete a draft, and a draft that is not
  complete cannot be published.
- Good: each file is checked against the manifest and against Zenodo's copy.
- Good: no new package and no lock change.
- Bad: the client reads each file again when it reconciles. A large package takes as long as one
  read of its files.
- Bad: the recorded answers are not captured from Zenodo. A change of the API shows first in the
  deposit on the sandbox before a release.
- Neutral: the client uses the deposit API. If Zenodo retires it, a later record moves the client
  to the records API of InvenioRDM.
