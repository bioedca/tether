---
description: "What Tether and this documentation site collect and do not collect. You need no repository access to rely on this policy."
---

# Privacy policy

**Who this page is for.** Anyone who runs Tether or visits this site. You need no repository
access to read this policy or to rely on it.

**Effective date: 13 December 2026**

This policy describes how the **Tether** project handles data. It covers both the
**Tether desktop application** and this **documentation website**
(`https://bioedca.github.io/tether/`). Tether is free, open-source software
(GPL-3.0-or-later) developed for the Mondragón Lab at Northwestern University.

In short: **Tether does not sell your personal data, and it sends your data only in a
deposit that you start.** The application
processes your research data locally on your own computer; you choose its persistent
storage, and temporary idealization files are described below. The application can make
network requests for two purposes only:

- **The check for a newer release.** When you select **Install update**, it also downloads
  and checks that release. These requests are **off until you allow them** (below).
- **A deposit on Zenodo that you start.** It sends the files and the description that you
  select to your own Zenodo account. [A deposit on Zenodo](#a-deposit-on-zenodo) says what it
  sends.

## The desktop application

- **Local-only processing.** Tether analyzes your microscopy movies and single-molecule
  FRET data entirely on your own machine. Your data stays on your computer, or wherever
  you choose to save it. That data is your image movies, your `.tether` project files and your
  exported results. During idealization, Tether copies selected traces to the temporary
  directory of your operating system for local processing. Tether normally removes this
  scratch directory when the run finishes.
- **No telemetry or analytics.** Tether has no usage tracking, no analytics, no crash
  reporting, no advertising and no account or login. Tether makes no network connection during
  analysis. It never sends your data to the project. It sends your data to a third party only
  in a [deposit on Zenodo](#a-deposit-on-zenodo) that you start.
- **The check for a newer release asks first, and it is off until you turn it on.**
  At its first start, the application asks in a bar at the top of the window whether it may
  check for a newer release. **Until you answer yes, the check makes no network request at
  all.** If you never answer, it never makes one. A deposit does not depend on this answer.
  When the check is on, Tether sends **one**
  request to GitHub each time the application runs: when the application starts, or when you
  turn the check on, whichever comes first:

  `GET https://api.github.com/repos/bioedca/tether/releases/latest`

  This is the only request the check makes. Tether contacts other hosts only after you select
  **Install update**, as the next items say. The request is unauthenticated HTTPS, and
  Tether verifies GitHub's certificate. If GitHub answers with a redirect to another host,
  Tether does not follow it. The request uses your proxy settings: the `HTTPS_PROXY`,
  `HTTP_PROXY` and `NO_PROXY` variables, and on Windows and macOS the system proxy settings.
  If the request fails, for example with no network, a refusing proxy or a timeout, Tether
  shows nothing.
- **What the request carries.** The request carries these five headers and nothing more:
  `Host: api.github.com`, `Accept: application/vnd.github+json`, `User-Agent: Tether`,
  `Accept-Encoding: identity` and `Connection: close`. It carries no version number, no
  operating-system name, no installation id, no account, no cookie and no usage data. It
  sends nothing from your projects, your movies or your settings. GitHub receives your
  computer's **IP address**, the time and the user-agent `Tether`, as it does for any
  request to its site. The GitHub General Privacy Statement linked below applies to that
  data, and the Tether project does not receive it.
- **What Tether does with the answer.** From the answer, Tether reads only the version
  number of the newest release. If that is newer than your copy, a notice links to the
  [Releases page](https://github.com/bioedca/tether/releases). The link always goes to that
  fixed page. If you select the link, your web browser opens the page, and GitHub's
  privacy statement applies to that visit. Tether **downloads nothing and installs
  nothing** until you select **Install update**. You can also download and install a new
  release yourself.
- **Install update: the download.** If this copy of Tether can update itself, the notice also
  has an **Install update** button. Tether sends the requests in this item and the next one
  only after you select it, and only while the check is on. First, Tether downloads the
  installer of the new release with one request:

  `GET https://github.com/bioedca/tether/releases/download/v<version>/<installer file>`

  GitHub answers with a redirect to `release-assets.githubusercontent.com`. Tether follows a
  redirect to that host and to `github.com` only. The request carries
  `Accept: application/octet-stream`, `User-Agent: Tether`, `Accept-Encoding: identity`,
  `Connection: close` and the `Host` header. The file name tells GitHub your operating system
  and processor, for example `Tether-1.0.1-Windows-x86_64.exe`, because each system has its
  own installer. Tether keeps the file in a private folder and deletes it after the update,
  or when you cancel.
- **Install update: the check of the download.** Before anything runs the file, Tether checks
  it against the release's build-provenance attestation. Tether asks GitHub for the
  attestation with one request, which has the file's SHA-256 checksum in its path:

  `GET https://api.github.com/repos/bioedca/tether/attestations/sha256:<checksum>`

  It carries the same headers as the check for a newer release. Then the bundled `gh` tool
  gets the Sigstore trust root from `tuf-repo-cdn.sigstore.dev` and `tuf-repo.github.com`.
  Its requests carry the user-agent `GitHub CLI <version>`. `gh` runs with no token, no
  account and its telemetry off, and it then checks the file with no network.

  The download and the attestation request use your proxy settings, as the check does. `gh`
  uses the `HTTPS_PROXY` and `NO_PROXY` variables. Each of these hosts receives your computer's
  **IP address** and the time, as for any request. The Tether project receives none of this.
  Tether runs the installer only after you confirm, and only when the check passed.
- **Turning the check off.** Untick **Help → Check for new releases at startup**, or answer
  **Don't check** to the first question. Your answer is kept in a small settings file
  outside the install folder, so a newer release you install keeps it. An administrator can
  turn the check off for every user of a computer.
  [Install Tether](install.md#settings-tether-keeps-outside-the-install-folder) says where
  that file and the settings file are.
- **The update verifier in the installer.** The installer includes a copy of the GitHub
  command-line tool `gh` in a folder of its own. Tether runs it only for **Install update**,
  as the item above says.
- **A deposit on Zenodo is the other source of requests.** Tether sends requests to Zenodo
  only for a deposit that you start, for example with a `tether deposit` command.
  [A deposit on Zenodo](#a-deposit-on-zenodo) says what a deposit sends, where and when.
- **Local provenance metadata.** For scientific reproducibility and to coordinate
  one-writer-at-a-time editing, Tether records technical metadata **inside your own local
  files**. The `.tether` project file records the application version, your analysis
  parameters, and your operating-system username (as the curator, or "labeler", of your
  annotations). If you set a curator name in the application, new annotations record that
  name instead. A separate lock file (`.lock`) records your computer's hostname, username
  and process id while a project is open. With it, a second copy of the application can tell
  who holds the write-lock now. This information is stored only in files at the location you
  choose. It is **never transmitted by Tether** to the project. Tether never sends the lock
  file. It sends a project file to a third party only in a deposit that you start. A deposit
  package holds a copy of each project ([below](#a-deposit-on-zenodo)). If you
  share a `.tether` file with a collaborator, it carries your OS username and the source movie
  paths that you selected. The lock file is a separate file and is not embedded in the project.
  So treat shared project files as you would any working document. [Share and deposit a dataset](how-to/share-a-dataset.md#3-check-what-the-files-reveal)
  shows how to see these fields before you make a file public. Export a subset with
  `curator_alias`, or `tether export subset --curator-alias curator` on the command line, to
  replace user names in structured fields with aliases such as `curator-1`.
  The subset excludes the movie table and its paths. A model reference keeps its file name.
  The copy still has the file name of each source movie. Host names, job requests and errors,
  and other free text can contain names or full paths. Check those fields before sharing.
  [Export results](how-to/export-results.md#share-a-subset-without-your-user-name) describes
  what the copy carries.
- **What the application remembers.** So that you can carry on where you stopped, the
  desktop application keeps a small file, `preferences.json`, in your own settings folder.
  It holds the paths of the last ten projects you opened. For up to 50 projects it also
  holds the path and the molecule you last selected there. A path can therefore stay in the
  file after it has left **Open recent**. It also holds the window layout, the curator
  name if you set one, whether to open the last project at start, the theme, whether to
  advance after accept or reject, and the detail level (Simple or Expert). It holds the
  path of the default work folder, if you set one. It also holds the path of the folder you
  last chose to save each kind of file in. For up to 200
  movies found again with **Locate movie…**, it holds the movie's path on this computer and
  its SHA-256 checksum. This file
  is never written into a `.tether` file and is **never transmitted by Tether**. Delete it
  and the application forgets these things.
  [What the application remembers](how-to/curate-traces.md#what-the-application-remembers-on-this-computer)
  lists the folder on each system.
- **The message log.** The desktop application writes the messages of its **Messages** panel to a
  log file, `tether.log`, in your own application data folder. It also writes there each
  refusal that a page or a dialog shows, with its technical cause. You can then read them again
  or copy them into a bug report. Each line holds the time, the level and the text of one
  message. The log holds no trace data and no file contents. A message that shows a file
  path, such as the project you opened, keeps that path. The log keeps at most about 4 MB in
  four files. When the file is larger than about 1 MB, Tether renames it `tether.log.1` and keeps
  the three newest old files. If Tether cannot write the file, it stops writing it for that
  session. The log is **never transmitted by Tether**. Delete the folder and it is gone.
  [Troubleshooting](troubleshooting.md#a-status-bar-message-went-away-before-you-read-it) lists the folder
  on each system, and **Help → Open log folder** opens it.
- **Bundled components.** The installers bundle open-source libraries (for example napari,
  PySide6, and the tMAVEN reference tool) and, optionally, local machine-learning models.
  These run locally, and Tether does not configure them to collect or transmit your data.

## A deposit on Zenodo

Tether can deposit a dataset on Zenodo, a public data repository. It sends nothing to Zenodo
until you start a deposit. [Share and deposit a dataset](how-to/share-a-dataset.md) gives the
procedure.

- **When Tether sends.** Tether sends only when you run one of the commands
  `tether deposit draft`, `upload`, `reconcile`, `status` and `publish`, or test your token. A
  recipe step that you write can run one of the first four. A script that calls the deposit
  client `tether.deposit.zenodo` sends the same requests. `tether package` writes a folder on
  your computer and sends nothing.
- **When a token command sends.** Of the actions of `tether deposit token`, only `test` sends. It
  asks Zenodo for one deposit of your account, to learn whether Zenodo accepts the token.
- **Where Tether sends.** Each request goes to one site only: `https://zenodo.org`, or the
  test site `https://sandbox.zenodo.org` when you select the sandbox. Tether refuses a link to
  another host, and it follows no redirect. So your token goes only to the site that you
  selected. The requests use HTTPS with certificate checks, and your proxy settings, as the
  check for a newer release does.
- **What a request carries.** Each request carries your personal access token in the
  `Authorization` header, `Accept: application/json` and the user agent
  `Tether (+https://github.com/bioedca/tether)`. A request with a body also gives its type.
  The bodies are the description of the record and the files of the package.
- **What the description holds.** The description holds only what you enter: the title, the
  description, the authors with their affiliations and ORCID iDs, the licence and the access.
  It can also hold keywords, grants and related records. Tether adds no name from your
  computer account.
- **What a package holds.** `tether package create` copies each project, each source movie and
  each map file byte for byte. It also copies each figure file that you give. It adds
  `manifest.json` and `README.txt`. The manifest gives the
  path, the kind, the size, the SHA-256 and the links of each file, the Tether version and the
  time. Tether adds no full path and no user name to the manifest. But each project is a copy,
  so it keeps the curator names and the source movie paths that it records.
  [Check what the files reveal](how-to/share-a-dataset.md#3-check-what-the-files-reveal)
  before you deposit.
- **What a published record makes public.** Zenodo shows the description of a published record
  to everyone, with its DOI. With open access, the files are public too. An embargo or
  restricted access closes only the files, and the description stays public. **A published
  record cannot be deleted.** Zenodo keeps the record and its files, and the DOI is permanent.
  So test each deposit on the sandbox first. A sandbox record is a test, and its DOI does not
  resolve.
- **Where the token is kept.** Tether reads the token from the variable `ZENODO_TOKEN` when
  it is set. Else it reads the entry of the site in the credential store of your operating
  system. This store is the Windows Credential Manager, the macOS Keychain, or the Secret
  Service or KDE Wallet on Linux. The entries are `Tether Zenodo production` and
  `Tether Zenodo sandbox`, with the user name `personal access token`. Tether never writes the
  token to a file. No output, log, report, project or package of Tether holds it.
  [Remove the token](#remove-the-token) says how to remove it.
- **What Zenodo receives.** Zenodo receives your computer's **IP address** and the time, as
  for any request, and the data of your account. The
  [Zenodo privacy policy](https://about.zenodo.org/privacy-policy/) applies to that data and to
  your records. The Tether project receives none of it.
- **The tests behind these statements.** The tests of the deposit client,
  [`tests/test_deposit_zenodo.py`](https://github.com/bioedca/tether/blob/main/tests/test_deposit_zenodo.py)
  ([#953](https://github.com/bioedca/tether/issues/953)), and of the token store,
  [`tests/test_deposit_token_store.py`](https://github.com/bioedca/tether/blob/main/tests/test_deposit_token_store.py)
  ([#954](https://github.com/bioedca/tether/issues/954)), check them on recorded answers. No
  test sends to Zenodo.
  [`tests/test_docs_privacy_deposit.py`](https://github.com/bioedca/tether/blob/main/tests/test_docs_privacy_deposit.py)
  holds this section to the code.

### Remove the token

Run these lines in the Python that came with Tether. They remove the token of the sandbox from
the credential store:

```python
from tether.deposit.token_store import delete_token

print(delete_token("sandbox"))
```

The line prints `True` when the store held a token. Use `"production"` for the token of
`zenodo.org`. The command `tether deposit token remove --sandbox` does the same. If you
set the variable `ZENODO_TOKEN`, remove it too. To stop a token from working anywhere, also
delete it in your Zenodo account, under **Applications**.

## The documentation website

- This site is a static site hosted on **GitHub Pages**. It uses **no advertising or
  tracking cookies**, **no third-party analytics** and **no third-party asset requests**.
  Body text uses your system fonts. Headings use a font file that this site serves itself,
  not an external font service. The documentation search runs entirely in your browser.
- As the host, **GitHub** may process standard technical request data, such as your IP
  address and browser user-agent, to serve and protect the site. The
  [GitHub General Privacy Statement](https://docs.github.com/en/site-policy/privacy-policies/github-general-privacy-statement)
  describes this processing.
  The Tether project does not receive, store, or use that data.
- The page header shows the latest release and the star and fork counts of the repository.
  To get them, your browser asks the **GitHub API** (`api.github.com`) one time in each
  browser session, for `https://api.github.com/repos/bioedca/tether` and
  `https://api.github.com/repos/bioedca/tether/releases/latest`. This is the only host other
  than this site that a page makes your browser contact. The GitHub privacy statement linked
  above applies to these requests, and the Tether project does not receive their data.

## Downloads and releases

- Installers and source releases are distributed through **GitHub Releases**, subject to
  GitHub's own privacy practices (linked above).
- Published releases include SHA-256 checksum manifests and GitHub build-provenance
  attestations for the installers. GitHub distribution and these integrity records do not
  give the Tether project data about who downloads or runs Tether.

## Children's privacy

Tether is a research tool and is not directed at children. It processes the scientific
imaging data and local metadata described above locally. Tether itself does not transmit that
data to the project. It sends that data to a third party only in a deposit that you start.

## Changes to this policy

The project may update this policy as Tether changes. The project posts each material change
on this page with a new effective date.

## Contact

Questions about privacy or this policy can be sent to **<bioedca@u.northwestern.edu>**, or
raised via the project's [issue tracker](https://github.com/bioedca/tether/issues).
