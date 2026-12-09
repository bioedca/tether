<!--
SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
SPDX-License-Identifier: GPL-3.0-or-later
-->

# 0161 — Zensical builds the documentation site, under a contract of ten items

- **Status:** accepted
- **Date:** 2026-11-29
- **Deciders:** bioedca (the generator, the customization and the milestone: decisions of
  2026-11-27 from the design page, recorded on #1544; the theme variant: this record, signed off at
  merge)
- **PRD anchor:** §4.1 (technology stack, the pinned docs toolchain), §12.3 (the required
  `docs-build` check), §12.7 (the docs deploy)
- **Milestone:** M10 - Docs & community
- **Issue:** [#1544](https://github.com/bioedca/tether/issues/1544)

## Context and problem statement

MkDocs 1.6.1 with Material for MkDocs 9.8.2 builds the documentation site. `mike` 2.2.0 publishes
it to the `gh-pages` branch. `requirements-docs.txt` pins all of them. No ADR records that choice.

Material for MkDocs 9.8.2 prints a notice at each build:

```text
Material for MkDocs reaches end of life on May 5, 2027.
Zensical is its maintained successor, built by the same team.
```

The text comes from `material/templates/__init__.py` in the `mkdocs-material` 9.8.2 wheel. The
local build of 2026-11-29 printed it again. The maintainer decided on 2026-11-27 to move the
site to Zensical. The approved design of the site (#1540) is for Zensical.

The move changes the docs toolchain, the required check `docs-build` and the release deploy. That
is a dependency decision. Which conditions must the move keep, and which facts of Zensical decide
the work?

## Decision drivers

- The site keeps its addresses, its strict build and its privacy statement.
- One toolchain serves the required check and the release deploy (PRD §4.1, pin-and-hold).
- Many docs tests read `mkdocs.yml`. A second configuration file breaks or forks them.
- The move does not change the look of the site. The new look (#1540) comes after the move.
- The move does not block the `v1.0.0` tag. The docs toolchain must not change while people read
  and test the release pages.

## Considered options

- **Stay on Material for MkDocs.** The site keeps working until May 5, 2027. After that date, no
  fix arrives for the theme.
- **Move to Zensical.** Zensical reads `mkdocs.yml` and the Material theme overrides. It is the
  successor from the same team.
- **Move to a different generator.** Each other generator needs a new configuration, new templates
  and new docs tests. The maintainer did not select this option.

## Decision outcome

Chosen option: **"Move to Zensical"**, the decision of the maintainer of 2026-11-27. The site
moves after `v1.0.0`, in milestone M10. The design uses style tokens and few template overrides.

### The contract

Each item below holds for the move and after it. A later issue changes an item only with a new
ADR.

1. **Configuration.** The site keeps `mkdocs.yml`. Zensical reads each setting that the site uses,
   except the settings in [Settings that Zensical does not read](#settings-that-zensical-does-not-read).
   No `zensical.toml` file is added.
2. **Markdown extensions.** The build uses the explicit `markdown_extensions` list that #186
   sets. It does not use the default list of Zensical. With no `markdown_extensions` key, Zensical
   turns on its own list (see [Markdown](#evidence)).
3. **Build jobs.** The citation data, the release source links and the served schema do not use
   MkDocs hooks. Zensical does not run hooks. A step before the build makes each of the three.
4. **Versions.** The site keeps its addresses: `/latest/`, one folder for each MAJOR.MINOR
   version, `dev`, and `versions.json` in the format of today.
5. **Privacy.** No page asks a different host for a file. The statement of `docs/privacy.md`
   stays true. The one named exception stays: the header asks `api.github.com` for the repository
   facts (#761).
6. **Check name.** The required check keeps the name `docs-build`. It builds in strict mode, with
   `zensical build --strict`.
7. **One toolchain.** The required check and the release deploy use the same pins.
   `requirements-docs.txt` is the only place that holds them. The pins include `zensical`,
   `zensical-ui`, the `mike` fork at a full commit hash, `markdown` and the mkdocstrings packages.
8. **API reference.** mkdocstrings makes the API reference offline, as ADR-0093 and ADR-0111
   decide. Griffe reads `src/` and does not import Tether.
9. **Theme variant.** The site uses the `classic` variant of Zensical. `mkdocs.yml` sets
   `theme.variant: classic`. The default is `modern`, so the setting is explicit.
10. **Until the move.** The site stays on Material for MkDocs until the switch (#1547) merges.
    Material for MkDocs reaches end of life on May 5, 2027. The source is the notice of the
    `mkdocs-material` 9.8.2 build, quoted above.

### Why the classic variant

The `classic` variant keeps the look of today. With the unchanged `docs/assets/brand/brand.css`,
the header is the ink band (`rgb(18, 20, 23)`) and the chalk mark shows on it. The `modern`
variant made the header light (`rgba(255, 255, 255, 0.7)`) in the light scheme, and the chalk mark
did not show. Thus `classic` lets the switch change the toolchain and not the look. The two
variants gave the same search panel and the same group tabs. The new look of #1540 builds on the
`classic` variant with style tokens. A change of the variant needs a new ADR.

### Settings that Zensical does not read

Zensical 0.1.4 reads `mkdocs.yml` with these exceptions:

| Setting | What Zensical 0.1.4 does |
|---|---|
| `hooks` | Accepts the key and runs no hook. It gives no warning. |
| `validation.omitted_files` | Ignores it. A page that is not in `nav` gives no warning. |
| `validation.unrecognized_links` | Ignores it. A link to `nothing-here/` gives no warning. |
| `validation.absolute_links` | Reads only the value `relative_to_docs`. With `warn`, an absolute link `/index.md` fails as "page does not exist". |
| `plugins.mike.css_dir`, `plugins.mike.javascript_dir` | Ignores them. The site sets neither. |

The source is `zensical/config.py` of the 0.1.4 wheel (`_validate_core_settings` and
`_apply_defaults`), and a strict build of a probe page on 2026-11-29. MkDocs 1.6.1 gave four
warnings for that probe page. Zensical gave two.

### The tool for the versioned deploy

The fork of `mike` that the Zensical team keeps publishes the versions: `squidfunk/mike` on GitHub,
version `2.2.0+zensical-0.1.0`, commit `2d4ad799442f4592db8ad53b179bfb33db8c69ac`. It runs
`zensical build` in place of `mkdocs build`. The Zensical documentation names it ("Versioning with
mike", through Context7 `/zensical/docs`, 2026-11-29). It is based on `mike` 2.2.0 and gets
compatibility fixes, but no new features. It is not on PyPI, so `requirements-docs.txt` pins it as
`mike @ git+https://github.com/squidfunk/mike.git@<commit>`. Dependabot does not update a pin of
that form. A maintainer bumps it by hand.

### Implementation issues

- [#1545](https://github.com/bioedca/tether/issues/1545) moves the three hook jobs (citation data,
  release source links, served schema) to steps before the build.
- [#1546](https://github.com/bioedca/tether/issues/1546) makes the built-site guards independent
  of the generator.
- [#1547](https://github.com/bioedca/tether/issues/1547) is the switch: the pins, `docs-build`,
  the release deploy and `theme.variant: classic`.
- [#1548](https://github.com/bioedca/tether/issues/1548) changes the pages and the forms that
  name MkDocs, Material for MkDocs and `mike`.

### Consequences

- Good: the site gets a maintained generator before May 5, 2027.
- Good: `mkdocs.yml`, the theme overrides and the docs tests that read the configuration stay.
- Good: the versioned addresses and `versions.json` stay the same (see [Deploy](#the-trial-deploy)).
- Bad: the `mike` fork is a Git pin with no new features. A later ADR records its replacement if
  Zensical gets a version feature of its own.
- Bad: two `validation` checks of MkDocs stop at the switch. #1546 decides if a test replaces them.
- Follow-up: three built-site tests fail on a Zensical build today (see [Evidence](#evidence)).
  #1545 and #1546 make them pass before #1547 merges.

## Evidence

The worker checked each row on 2026-11-29 with **zensical 0.1.4** and **zensical-ui 0.0.44**, the
latest release on PyPI that day. Python 3.12. The docs pins of `requirements-docs.txt` at `main`
`ab32574` (`markdown` 3.11.3, mkdocstrings 1.0.8, mkdocstrings-python 2.0.11, mkdocs-autorefs
1.4.5, griffelib 2.4.1). The source was a `git archive` of `main` at `ab32574`, with its
unchanged `mkdocs.yml`, in a scratch folder. MkDocs 1.6.1 with Material for MkDocs 9.8.2 built the
same source for comparison.

| Subject | Result on 2026-11-29 | Check that the worker made |
|---|---|---|
| Build | Zensical built 218 pages, the same as MkDocs. `zensical build --strict` printed "No issues found". | Counted the `index.html` files of the two builds. |
| API reference | The `tether.fret` page had 85 objects in each build. | Counted the `doc-object` elements of `api/fret/index.html` in each build. |
| Theme overrides | `overrides/main.html` and `overrides/partials/copyright.html` applied. The footer had the AI-use line. | Found the footer text in the built home page. `main.html` rendered, but it had no citation data to show (see Hooks). |
| Other hosts | The built site loads nothing from a different host. Zensical obeyed `theme.font: false`. In a browser, the one request to a different host went to `api.github.com`, the same as MkDocs. | Ran `test_the_built_site_loads_nothing_from_another_host` on the Zensical build: it passed. Logged the requests of one page in Chromium for the Zensical and the MkDocs builds. |
| Hooks | The two files under `hooks:` did not run. Zensical gave no warning. The pages had no citation data and no JSON-LD. The site did not serve `reference/tether-schema.json`. | Searched the built home page for `citation_title`, and listed the served file. |
| Built-site tests | Three tests failed, 85 passed. The MkDocs build passed all 88. | Ran `tests/test_docs_citation_head.py`, `tests/test_docs_published_data.py` and `tests/test_docs_site_brand.py` with `TETHER_BUILT_SITE` on each build. |
| Failed tests | `test_the_built_heads_carry_the_descriptions_and_the_citation_metadata` (no citation data), `test_built_site_serves_the_three_files` (no schema file), `test_the_built_site_uses_the_brand_on_every_page`. | Read each failure. The brand test failed because Zensical writes `href="./assets/brand/favicon.svg"` and the test expects `href="assets/brand/favicon.svg"`. |
| Header | The `modern` default made a light header in the light scheme, and the chalk mark of `assets/brand/logo.svg` did not show. The `classic` variant made the ink header of today. | Built each variant and read the computed header color in Chromium. Looked at a screenshot of each. |
| Markdown | With no `markdown_extensions` key, Zensical turned on its own list. The `!!! note` of `docs/how-to/extract-traces.md` became a callout. MkDocs showed it as plain text. | Counted the `admonition` classes of that page in each build: 2 and 0. Read the `DEFAULT_MARKDOWN_EXTENSIONS` fallback in `zensical/config.py`. |
| Group tabs | With the feature `navigation.tabs`, each variant put the tabs in a row below the header. | Built each variant with the feature and measured the tab row in Chromium: 48 px high, below the 54 px header. |
| Version menu | The version menu reads a `versions.json` in the format of `mike`. | Found `"version":{"provider":"mike"}` in the built page and the `versions.json` request in the JavaScript bundle. Made the trial deploy below. |
| Generator tag | Each page had `<meta name="generator" content="zensical-0.1.4">`, and the classes `md-nav` and `md-search`. | Searched the built home page. |
| Python-Markdown | Zensical 0.1.4 requires `markdown>=3.7`. The site pins `markdown==3.11.3`, and the build used it. | Read `Requires-Dist` of the wheel. Installed the pin, then built. |
| Search | The search is a panel in the middle of the page. For "gamma" it gave 176 results, with API objects before the guides. MkDocs gave 44 matching documents. | Typed "gamma" in the search of each build in Chromium and looked at a screenshot. |

### The trial deploy

The worker published four versions to a scratch Git repository on 2026-11-29. The repository was a
local copy of the source above, with its own `gh-pages` branch. The `gh-pages` branch of
`bioedca/tether` did not change, and no command pushed.

The tool was the `mike` fork `2.2.0+zensical-0.1.0` at commit `2d4ad79`, with zensical 0.1.4. The
commands are the commands of `.github/workflows/docs.yml`, without `--push`:

```sh
pip install "git+https://github.com/squidfunk/mike.git@2d4ad799442f4592db8ad53b179bfb33db8c69ac"
mike deploy --update-aliases 0.9 latest
mike deploy --update-aliases 1.0 latest
mike set-default latest
mike deploy dev
```

`mike list` then printed `dev`, `1.0 [latest]` and `0.9`. The `gh-pages` branch held `.nojekyll`,
`0.9/`, `1.0/`, `dev/`, `index.html`, `latest` and `versions.json`. `latest` was a symbolic link
to `1.0`, and `index.html` sent the reader to `latest/`.

The stock `mike` 2.2.0 with MkDocs 1.6.1 ran the same commands on a second scratch copy. Its
`versions.json` was byte for byte the same as the fork's. Its `latest` link was the same Git blob.

A local HTTP server served the `gh-pages` branch of the Zensical trial. These addresses each
answered `200`:

- `/` (redirects to `latest/`)
- `/latest/` and `/latest/api/fret/`
- `/1.0/`, `/0.9/` and `/1.0/sitemap.xml`
- `/dev/`
- `/versions.json`

The canonical address of `1.0/index.html` was `https://bioedca.github.io/tether/1.0/`, and of
`dev/index.html` was `https://bioedca.github.io/tether/dev/`. MkDocs with the stock `mike` gave
the same canonical address for `1.0/`. The fork thus keeps the `site_url` rewrite that the comment
in `mkdocs.yml` describes. The privacy test passed on the `1.0/` tree of the trial.

### Not verified

- A deploy to GitHub Pages itself. This session could not create a fork or a repository. The
  trial used a local server in place of GitHub Pages. #1547 makes the first real deploy, as `dev`.
- The Zensical site (`zensical.org`). This session could not reach it. The facts about the fork
  came from the Zensical documentation through Context7, and from the source of the fork.

## More information

- PRD §4.1 and §12.7 still name MkDocs and Material. #1548 changes that text.
- [ADR-0093](0093-numpy-docstrings-and-mkdocstrings-cross-references.md) and
  [ADR-0111](0111-the-api-reference-links-only-tether-objects.md) decide the API
  reference.
- #186 sets the list of Markdown extensions. #1540 records the design of the site. #674 and #761
  record the privacy statement and its one exception. #183 and #325 record the docs pins and the
  guard of the published site.

## Amendment, 2026-12-08 — the move is done (#1547)

Issue #1547 makes the switch that contract item 10 waits for. From its merge, Zensical builds the site,
for the required check and for the release deploy.

**The pins.** `requirements-docs.txt` pins `zensical` 0.1.4, `zensical-ui` 0.0.44 and the `mike`
fork at commit `2d4ad799442f4592db8ad53b179bfb33db8c69ac`, the versions of the trial above. It
keeps `markdown` 3.11.4, `pymdown-extensions` 13.1.2 and the four mkdocstrings packages. It keeps
`mkdocs` 1.6.1 too, because mkdocstrings and mkdocs-autorefs import it when Zensical makes the API
reference. It removes `mkdocs-material`, which nothing uses after the switch.

**The check and the deploy.** `docs-build` runs `python scripts/docs_prebuild.py --build`. The step
before the build runs first, then `zensical build --strict`. `docs.yml` runs the same step, then
`mike deploy` with the fork, which runs `zensical build`. `mkdocs.yml` sets `theme.variant:
classic`. The footer names Zensical.

**The checks of the switch**, made on 2026-12-08 with the pins above:

- A clean build gave 226 pages. The MkDocs build of `main` at `ec91b7a` gave the same 226 page
  addresses, and the two sitemaps list the same addresses.
- The built-site tests passed on the Zensical build: the site brand, the citation head, the
  published data and the source links.
- A trial deploy to a scratch copy of the repository published `0.9`, `1.0 [latest]` and `dev`.
  The `gh-pages` branch held `latest` as a link to `1.0`, and `versions.json` had the format of the
  published file. `scripts/check_docs_site.py` passed on a local server of that branch. The
  canonical address of `1.0/` was `https://bioedca.github.io/tether/1.0/`.
- The header was the ink band in the light scheme (`rgb(18, 20, 23)`) and in the dark scheme
  (`rgb(13, 15, 18)`), the same as the MkDocs site, and the chalk mark showed on it.

The first real deploy is the `dev` deploy that the maintainer starts after the merge, as the
section [Not verified](#not-verified) says.
