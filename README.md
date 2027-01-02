<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/assets/brand/lockup-dark.svg">
  <img src="docs/assets/brand/lockup-light.svg" alt="Tether" width="420" height="120">
</picture>

# Tether

**A provenance-first desktop suite for single-molecule FRET (smFRET) analysis.**

[![License: GPL-3.0-or-later](https://img.shields.io/badge/License-GPLv3-121417.svg)](LICENSE)
[![Docs](https://img.shields.io/badge/docs-bioedca.github.io%2Ftether-121417.svg)](https://bioedca.github.io/tether/)

Tether takes you from a raw TIRF movie to curated, corrected and idealized smFRET traces.
It keeps the link between each trace and the pixels that it came from. Tether is a
cross-platform suite for the Mondragón Lab (Northwestern University).

Today the desktop application extracts traces from your movies, one movie at a time or many in
a queue. It curates the traces, applies the corrections and idealizes the accepted molecules.
It also draws the population plots and writes the exports. It hands traces to tMAVEN and back,
and it imports Deep-LASI files. None of this needs a terminal.

For a script or an unattended run, `tether batch` extracts, corrects and idealizes many movies
from the command line. From Python, you can also estimate the correction factors with your own
settings. [What it does](#what-it-does) says where each feature runs today. The
[documentation site](https://bioedca.github.io/tether/) is the user manual.

**Does Tether fit my data?** Check
[supported inputs, acquisition geometry, scale and non-goals](https://bioedca.github.io/tether/latest/compatibility/)
before you install.

## Why Tether

Most smFRET pipelines discard provenance. After a pipeline extracts the traces, you can no
longer ask *"which spot in which movie produced this trace, and exactly how was it corrected?"*
Tether does the opposite: **every datum carries its origin**. Tether stamps the coordinates, the
correction factors, the parameters and the app version into one self-describing project file.
The trace ⇄ movie **round trip** is a property of the data model. It is not an extra feature
that can break.

## What it does

Tether's features reach the desktop application in stages. Each feature below sits in the
group where it runs today. Each planned feature links to the issue or milestone that brings it
to the application.

### In the application today

- **Open and browse.** **File → Open project…** opens a `.tether` project. A **pyqtgraph**
  trace dock shows each molecule's donor, acceptor and total intensity over its apparent FRET
  efficiency, with marginal histograms.
- **Curation.** Accept, reject and un-reject traces from the keyboard. Tether writes each
  decision to the project, with who made it and when.
- **Category keys.** The **1**–**9** keys put a trace in a category of its condition, and
  **0** clears it. Other keys move or reset the analysis window or end it at the photobleach
  ([how-to](docs/how-to/curate-traces.md#4-set-a-category-and-the-analysis-window)).
- **Neighbor view.** The view shows the cached image patch of the selected molecule and the
  distance to its nearest neighbor. It warns you when the apertures overlap.
- **Whole-project idealization.** **Process → Idealize project…**, or the **I** key, fits the
  accepted molecules with the consensus VB-HMM or ebFRET in the **isolated tMAVEN sidecar**. It
  runs in the background with progress and **Cancel**, and it can refit only a stale model
  ([how-to](docs/how-to/idealize.md)).
- **Standalone-tMAVEN hand-off.** A non-destructive round trip. Save molecules as a file that the
  tMAVEN application window opens. Then import its result back through a reconcile prompt for
  each trace.
- **Condition validation.** Confirm or correct the condition Tether read from each file name.
- **Deep-LASI import.** A wizard turns an existing Deep-LASI acquisition into `.tether`
  projects.
- **Analysis plots.** The **Analyze** section draws each population plot of Tether. They
  include the FRET histograms, the heatmaps and the FRET clouds. They also include the TDP,
  dwell-time, transition-probability and state-number plots, the cross-correlation and the
  anticorrelation events. One plot holds one or more named sets of molecules, such as one
  condition. Rejected molecules are left out ([how-to](docs/how-to/analyze.md)). **Export
  figure…** saves the figure shown as PDF, SVG and PNG, with its provenance file.
- **Exports.** **File → Export** writes the molecule table, the Deep-LASI traces or a subset
  project from the open project, each with its provenance file
  ([how-to](docs/how-to/export-results.md#export-from-the-application)). **Export figure…** in
  **Analyze** saves a figure.
- **Movie panel.** A **napari** movie panel in the application window shows the project's
  movies with their donor and acceptor spots. A movie switcher lists the project's movies. A
  missing or changed movie file is listed but not shown. A movie with no recorded geometry has
  no spots.
- **Native extraction.** The **Prepare** section, `tether extract` and `tether batch` extract
  traces from a TIFF movie. The steps are channel split, à trous spot detection, polynomial
  registration, donor-anchored colocalization and aperture integration. The project validates
  this extraction against Deep-LASI. The application previews each stage and shows the detected
  spots and the control-point residuals on the movie before it extracts
  ([how-to](docs/how-to/extract-traces.md#extract-in-the-application)).
- **Batch pipeline.** The queue in **Prepare** extracts many movies into one project, one after
  another. It then corrects the project, and it can also fit the consensus VB-HMM. A movie that
  fails does not stop the others, and the queue goes on after a stop
  ([how-to](docs/how-to/extract-traces.md#extract-a-queue-of-movies-in-the-application)).
  `tether batch` does the same from the command line, into one project or one for each movie
  ([command-line reference](docs/cli.md#tether-batch)). When the tMAVEN sidecar is not
  available, the fit is left for a later run.
- **Corrections.** Native per-channel Bayesian photobleach detection → leakage α → γ →
  corrected FRET. The queue in **Prepare** estimates α and γ for each condition, and
  **Extract…** does not. In **Curate and correct**, you review the factors, approve them and
  apply them ([how-to](docs/how-to/apply-corrections.md)). A molecule with a missing α or γ
  falls back to apparent E, so a missing factor never gives a NaN. A frame whose E denominator
  is zero, such as zero total intensity for apparent E, still gives NaN.
- **Quality ranker.** A ranker for each condition learns from your accepts and rejects. When a
  project opens, it sorts each movie's traces, best first, and shows each score and feature
  value. It marks the traces it is least sure of as "recommended next", without a change to
  the order. At the end of a movie, it retrains on the labels so far. It saves the condition's model
  file for the next movie and the next project. A new condition can take a seed from the model
  of another condition, after a drift check. It only sorts and ranks traces, and it never
  drops a trace by itself
  ([how-to](docs/how-to/curate-traces.md#keep-the-conditions-model)).
- **Trace ⇄ movie round trip.** Select a trace, or press Enter, and the movie panel shows its
  own movie centered on its spot. Click a donor or acceptor spot and the list selects its trace,
  across all the movies of the project
  ([how-to](docs/how-to/curate-traces.md#go-between-a-trace-and-its-movie-spot)). Drag the
  trace's frame cursor and the movie shows that frame. Move the movie's time slider and the
  cursor follows
  ([how-to](docs/how-to/curate-traces.md#move-through-the-trace-and-the-movie-together)).

### From the command line today

No feature of this list runs only from the command line. The
[command-line reference](docs/cli.md) lists every command.

### From Python today; planned for the application

No feature of this list runs only from Python. A script can also estimate α and γ with settings
of your own ([how-to](docs/how-to/apply-corrections.md#estimate-the-factors-with-a-script)).

### Not in Tether yet

Nothing is listed here now. Planned work is in the
[issue tracker](https://github.com/bioedca/tether/issues).

## Installation

### Desktop installer (recommended)

Tether ships as one self-contained offline installer for each platform: a Windows `.exe`, a
macOS `.pkg` and a Linux `.sh`. Each installer bundles the application and its isolated tMAVEN
sidecar. Follow **[Install Tether](docs/install.md)** to download, verify, install, run and
uninstall it.

The installers are **not OS-code-signed**, so expect a Windows SmartScreen or macOS Gatekeeper
warning. The published SHA-256 manifests and the build-provenance attestation are the integrity
check instead
([ADR-0059](docs/adr/0059-ship-v1-unsigned-with-provenance-as-the-integrity-anchor.md)).
Signing costs money every year. The install guide explains
[why the installers are unsigned](docs/install.md#why-the-installers-are-unsigned).
[Sponsoring Tether](https://github.com/sponsors/bioedca) helps pay for signing.

### From source

For development, restore the pinned base environment from the committed `conda-lock.yml`. Do
not re-solve it. Then install Tether into it without dependencies:

```bash
git clone https://github.com/bioedca/tether.git
cd tether
micromamba create -n tether -f conda-lock.yml
micromamba activate tether
pip install -e . --no-deps
```

Idealization needs the separate tMAVEN sidecar environment.
`python scripts/setup_sidecar.py` builds it from `sidecar/conda-lock.yml`.
[`CONTRIBUTING.md`](CONTRIBUTING.md) has the full setup.

## Quickstart

The installer does **not** edit your `PATH`. It writes both launchers into
`<install-root>/bin/` (`<install-root>\bin\` on Windows). On Windows and Linux, it also adds a
**Tether** entry to the Start Menu or the applications menu.

From the next release, the launchers are in `<install-root>/launchers/` instead, a folder that
holds only them
([#492](https://github.com/bioedca/tether/issues/492)). Read `launchers` for `bin` below.
From the next release, the Windows Start Menu also has **Tether Command Prompt**. In that
console, `tether` works with no `PATH` change
([#666](https://github.com/bioedca/tether/issues/666)).

Open the desktop application from that menu entry, or run the application-window launcher:

```bash
<install-root>/bin/tether-gui        # Windows: <install-root>\bin\tether-gui.bat
```

To use the command line, add `<install-root>/bin` to the **end** of your `PATH`. In rc3 on
Linux and macOS, that folder also holds the installer's own `python`, `pip` and `conda`. They
must not come before your own on the `PATH`. Then check the install, and extract a dual-channel
TIFF movie into a new project. [Install Tether](docs/install.md) shows how to make the `PATH`
change permanent.

Check `--donor-side` before you extract. It must name the half of your frame that carries the
donor, and its default is `left`. Nothing warns you when it is wrong.

```bash
export PATH="$PATH:<install-root>/bin"   # PowerShell: $env:PATH = "$env:PATH;<install-root>\bin"
tether --version
tether extract movie.tif -o project.tether
```

The [command-line reference](https://bioedca.github.io/tether/latest/cli/) covers
`--donor-side`, every other flag and `tether batch`.

## Documentation

- **User manual:** <https://bioedca.github.io/tether/>. Use the version selector to match your
  installed release.
- **First run:** [Your first analysis](https://bioedca.github.io/tether/latest/tutorial/). This
  guided tutorial uses a sample movie and goes from extraction to an exported table.
- **Installers:** [Packaging & installers](https://bioedca.github.io/tether/latest/packaging/)
  and [launching Tether after an install](https://bioedca.github.io/tether/latest/cli/#launching-tether-after-an-installer-install).
- **Does Tether fit my data?**
  [Supported inputs, acquisition geometry, scale and non-goals](https://bioedca.github.io/tether/latest/compatibility/).
- **Architecture decisions:** [`docs/adr/`](docs/adr/) (MADR format).
- **Product spec:** [`docs/PRD.md`](docs/PRD.md), the source of truth, in numbered sections.

## Getting help

- **Something went wrong?** Check
  [Troubleshooting](https://bioedca.github.io/tether/latest/troubleshooting/) first.
- **A question?** Ask in
  [Discussions Q&A](https://github.com/bioedca/tether/discussions/new?category=q-a),
  or use the Question form under
  [New issue](https://github.com/bioedca/tether/issues/new/choose).
- **A bug or a docs gap?** Open the matching form under
  [New issue](https://github.com/bioedca/tether/issues/new/choose).
- **A security problem?** Never open a public issue. Follow [`SECURITY.md`](SECURITY.md) to
  report it privately.

## Contributing

Read [`CONTRIBUTING.md`](CONTRIBUTING.md) before you start: it gives the workflow, the checks,
the schema-freeze rule and the commit format. For a first change,
[correct a documentation page](CONTRIBUTING.md#correct-the-documentation-the-quick-path) or pick
an issue from the [issue tracker](https://github.com/bioedca/tether/issues).

## Citing

If you use Tether, please cite it with its Zenodo concept DOI:
[10.5281/zenodo.23306397](https://doi.org/10.5281/zenodo.23306397). That DOI always resolves
to the newest archived version. [`CITATION.cff`](CITATION.cff) holds the same metadata, and
GitHub's "Cite this repository" button reads it.

The [Citing Tether](docs/citing.md) page lists the upstream papers to cite for each part of
the pipeline that you ran. These parts are the idealization backend, the corrections and the
deep classifier. The page also tells you how to report the exact version that produced your
data. [`NOTICE`](NOTICE) gives the licensing credit for tMAVEN, Deep-LASI and MASH-FRET.

## License

Tether is free software under the **GNU General Public License v3.0 or later**
(`GPL-3.0-or-later`). See [`LICENSE`](LICENSE). Tether must use GPL-3.0 because it embeds the
tMAVEN sidecar. Tether itself is never linked into proprietary code.

## AI use

AI tools draft Tether's documentation and source code. People direct and approve that
work. See [How AI tools are used in Tether](docs/ai-use.md).
