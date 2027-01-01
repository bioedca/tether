# Tether — Product Requirements Document

**Tether** is a cross-platform, open-source (GPL-3.0) single-molecule FRET (smFRET) analysis suite for the
Mondragón Lab (Northwestern). It owns the full **movie → trace → corrected FRET → idealized states** pipeline,
embeds **tMAVEN** [Verma2024] for HMM idealization, and is built around a **provenance-first** data model so that
any trace can be resolved back to its exact location in the source movie, and any location in the movie back to
its trace.

| | |
|---|---|
| **Document type** | Product Requirements Document |
| **Version** | 1.2 |
| **Repository** | `github.com/bioedca/tether` (public, GPL-3.0; governance §12) |
| **Primary platform** | Windows + NVIDIA GPU (base app CPU-only and cross-platform; GPU optional) |
| **License rationale** | GPL-3.0 permits embedding tMAVEN (GPL-3.0) |

---

## Table of contents

1. [Overview & vision](#1-overview--vision)
2. [Goals & non-goals](#2-goals--non-goals)
3. [Target users & use cases](#3-target-users--use-cases)
4. [System architecture](#4-system-architecture)
5. [Data model — the provenance project store](#5-data-model--the-provenance-project-store)
6. [Processing pipeline](#6-processing-pipeline-movie--states)
7. [Functional requirements](#7-functional-requirements)
8. [Non-functional requirements](#8-non-functional-requirements)
9. [Acceptance philosophy & criteria](#9-acceptance-philosophy--criteria)
10. [Risks & mitigations](#10-risks--mitigations)
11. [Conventions & glossary](#11-conventions--glossary)
12. [Development & version-control protocol (GitHub)](#12-development--version-control-protocol-github)

- [Appendix A — Input formats](#appendix-a--input-formats)
- [Appendix B — Correction-factor scheme](#appendix-b--correction-factor-scheme-single-laser-2-color)
- [Appendix C — tMAVEN plot inventory](#appendix-c--tmaven-plot-inventory-m6-native-reproduction-scope)
- [Appendix D — tMAVEN SMD + model HDF5 schema](#appendix-d--tmaven-smd--model-hdf5-schema)
- [Appendix E — Native extraction specification](#appendix-e--native-extraction-specification)
- [References](#references)

### Source-citation conventions

All source citations are relative to the configurable **reference root** named by the
`SMFRET_REFERENCE_ROOT` environment variable. It is set outside the repository and points to read-only local
clones of the reference implementations and a fixture set:

- **Deep-LASI** (MATLAB) [Wanninger2023] — paths are relative to `deeplasi/functions/` (e.g.
  `deeplasi/functions/traces/extractTracesC.m:20-33`).
- **tMAVEN** (Python) [Verma2024] — paths are relative to `tmaven/tmaven/` (e.g.
  `tmaven/tmaven/controllers/analysis_plots/data_hist1d.py`); pinned at commit
  `10f4230b6d13c6d2ad67b05d801696b4a40eff4a`.
- **MASH-FRET** (MATLAB + docs) [Börner2018] — e.g. `MASH-FRET/docs/trace-processing/workflow.md`.
- **Reference fixtures** — real lab files under `example-data/` (Appendix A).

Bracketed keys such as [Roy2008] index the [References](#references) section. The reference clones are used for
algorithm reference only; they are never vendored into the Tether repository.

---

## 1. Overview & vision

Tether unifies, in one Python codebase, the steps a single-molecule FRET (smFRET) [Förster1948][Ha1996] lab
currently splits across several tools: native extraction of donor/acceptor intensity traces from dual-view
total-internal-reflection-fluorescence (TIRF) movies [Axelrod2003] (today done in Deep-LASI [Wanninger2023] or
MASH-FRET [Börner2018]), photophysical corrections and FRET computation, hidden-Markov idealization (today done in
tMAVEN [Verma2024]), and population-level histogram/kinetics analysis. Three properties distinguish it:

1. **Provenance is the product.** Every trace permanently records its source movie (relative path + content hash),
   sub-pixel donor/acceptor coordinates, integration aperture, frame range, corrections applied, idealization, and
   annotations. The trace↔movie round-trip is a property of the data model, not a bolted-on feature. This matters
   because the link is lost in current workflows: a tMAVEN SMD built from Deep-LASI `…-donc-accc-w.txt` exports
   carries no pixel coordinates at all (Appendix D), so today a curated trace cannot be traced back to its spot in
   the movie. Tether stores coordinates natively; a Tether-authored SMD carries them as superset metadata, and the
   trace↔movie link survives a standalone-tMAVEN round-trip because Tether re-resolves each returned trace to its
   molecule from its own retained store by exact intensity-trace matching — tMAVEN's container has no per-molecule
   metadata slot and its exporter applies the GUI selection mask, so coordinates in a *tMAVEN-written* SMD are not
   trusted or required (§5.3, §7.4).

2. **Model-free lenses are first-class.** Donor–acceptor cross-correlation and the **successive-frame FRET
   cloud** (apparent E at frame *i* against apparent E at frame *i* + 1, §7.7) are surfaced prominently. They
   reveal dynamics *without* committing to an HMM — a capability neither tMAVEN nor Deep-LASI offers.

3. **Statistics derive from provenance.** Because every molecule's contribution is retained, error bars, bootstrap
   confidence intervals [König2013], per-condition splits, and the click-bin → molecules → movie drill-down are
   available by construction.

Tether reuses rather than reinvents: tMAVEN for HMM idealization (embedded for one-click use *and* reachable as the
standalone GUI), Deep-LASI and MASH-FRET as algorithm references (corrections and extraction cross-checked against
both — Appendices B and E), HDF5 for self-describing files, and the SMD format [Greenfeld2015] for interchange.

---

## 2. Goals & non-goals

### 2.1 Goals

- **G1 — Native, faithful extraction.** Reproduce Deep-LASI's movie→trace logic for the two-color single-laser
  case to a defined numerical tolerance (Appendix E; §9 acceptance criteria), from day one ("extraction-first").
- **G2 — Provenant data model.** A single self-describing project file per experiment in which every trace
  round-trips to its movie spot and back (§5).
- **G3 — One-click idealization with verified tMAVEN parity.** In-app idealization (vbFRET, consensus VB-HMM,
  ebFRET) via an embedded tMAVEN sidecar, plus bidirectional hand-off to the standalone tMAVEN GUI (§7.4, §9
  idealization). *Parity* means statistical agreement within a stated tolerance (state count, state means,
  Viterbi-path agreement, ELBO), **not** bit-identical reproduction — the pinned tMAVEN self-reseeds its RNG, so
  bit-exactness is unachievable without patching its GPL core (§7.4, §10).
- **G4 — Scientifically correct FRET.** Background, leakage (α), and γ corrections following the accepted
  accurate-FRET framework [Hellenkamp2018][Roy2008][Lee2005][McCann2010] (Appendix B).
- **G5 — Per-condition, persistent, incrementally-improving curation.** A sort/rank ML model that travels with a
  *condition* (≈100 videos across many days/files), warm-start-retrains video-by-video, and never auto-drops (§7.5).
- **G6 — Lab-friendly & cross-platform.** One Python codebase on Windows/Mac/Linux; non-technical lab members never
  touch a terminal; a one-file installer per OS. (OS code-signing is **not** part of 1.0 — ADR-0059.)
- **G7 — Headless-first core.** A GUI-independent, scriptable core and an overnight, error-isolated, checkpointed
  batch runner (§7.11, §8).
- **G8 — First-class Deep-LASI re-analysis.** Re-open existing Deep-LASI acquisitions, recover coordinates and
  curated subsets, and reconstruct a round-trip-ready project without re-extraction (§7.8).

### 2.2 Non-goals (explicit scope boundaries)

- **N1 — No ALEX/PIE, no stoichiometry, no three-color.** Two-color, single-laser only. Consequently the direct-
  excitation correction δ is structurally inert (= 0): its estimator requires the acceptor-under-acceptor-excitation
  channel that only ALEX provides [Lee2005][Hohlbein2014] (Appendix B).
- **N2 — No data simulator in v1.** Tether ships no simulator of smFRET data; a simulator is deferred. Validation
  against real data uses real labeled traces and the kinSoftChallenge benchmark [Götz2022]. N2 does not stop a test
  from synthesizing an input with a known truth to check an implementation. Such a fixture shows that the code
  recovers the truth it was given. It does not show that the method holds on real data, and it never stands in for
  a missing real reference (§9.4). Where an oracle rests on synthesized fixtures, §9.5 says so, and the real-data leg
  is either accepted by an ADR or carried in §9.6.
- **N3 — Bounded plot parity.** The tMAVEN **parity** commitment is the seven tMAVEN plot types of Appendix C and
  only those; any other tMAVEN plot is reachable via the standalone hand-off, not reimplemented. The **native
  catalogue** is not capped at seven: it is every result type that `tether.analysis` computes (Appendix C), and a
  result type with no tMAVEN counterpart has no parity claim. What N3 still forbids is chasing tMAVEN's full plot
  inventory.
  - *Amended.* N3 used to bound the native analysis surface itself to "exactly the seven tMAVEN plot types". The
    maintainer widened the native catalogue on 2026-08-02, in the planning restructure that set the acceptance
    criteria of milestone *M17 - Analysis & plot composition*;
    [#368](https://github.com/bioedca/tether/issues/368) writes the amendment here. The parity bound did not change.
  - *What the widening inherits.* Two §7.7 *shall* clauses were already unmet under the old bound, because the
    library computes each result but no renderer draws it: the **per-condition overlays** of the FRET histogram, and
    the **alpha-shape** and **k-vs-RMSE elbow** half of the raw FRET cloud. They are a backlog that §7.7 already
    required under the old bound, not new scope that the widening adds. Their renderers, and those of the other
    result types with none today (Appendix C), are carried by [#370](https://github.com/bioedca/tether/issues/370) (§9.6).
- **N4 — Out-of-scope legacy formats.** Supported legacy inputs are Deep-LASI (`.tdat` + `.tmap` + `.txt` + `.mat`)
  and tMAVEN SMD (`.hdf5`). Older `.dat` and vbFRET `.mat` formats are out of scope.
- **N5 — No central server.** Each lab member runs on their own machine; data lives on OneDrive / a network share.
  Tether runs no server and has no Tether account. A deposit on Zenodo (FR-DEPOSIT, §7.14) does not change this:
  it is an upload that the user starts, from the user's own Zenodo account, to a public archive that Tether does not
  operate. No account secret is stored in a project or in an export (FR-DEPOSIT-3).

#### What the tests can use

N1 and N4 limit the product. They do not limit the reference data that a test can read. Many public TIRF smFRET
sets are ALEX sets, and some reference tools store traces in the old formats that N4 excludes. These rules let a
test use that data and give the product no new feature. Each data set still follows the fixture policy (§9.4).

1. **ALEX data at trace level only.** A test can use an ALEX data set at trace level. It uses only the donor and
   acceptor intensities under donor excitation, and it compares apparent FRET from those two channels. No test uses
   a correction that needs ALEX: no direct-excitation (δ) estimate, no stoichiometry, and no correction factor that
   is derived from the acceptor-excitation frames. The product gets no ALEX support, and N1 stays as it is.
2. **Old formats through test-only readers.** A test can read an old file format, such as a `.dat` trace file or a
   vbFRET `.mat` file, with a small reader that lives under `tests/`. The product gets no importer, and N4 stays as
   it is. The test starts from the original bytes of the reference file, not from a converted copy.
3. **Simulated data.** This subsection adds no rule for simulated data. The N2 text governs it: a test can
   synthesize a known-truth input, and the product ships no simulator.

---

## 3. Target users & use cases

**Primary users.** Bench scientists in the Mondragón Lab who acquire dual-view TIRF smFRET movies and currently
process them through Deep-LASI + tMAVEN. They range from expert (comfortable scripting) to non-technical (GUI only).
Data lives on OneDrive or a network share; there is no shared server.

### 3.1 Core use cases

- **UC1 — Extract & browse a fresh acquisition.** Load a dual-view movie, extract coordinate-tagged
  donor/acceptor traces, and browse them in a keyboard-driven round-trip viewer where selecting a trace jumps the
  camera to its movie spot and clicking a spot opens its trace.
- **UC2 — Curate at scale with logged labels.** Accept/reject/categorize hundreds of traces per sitting (≈1–2 s
  per trace), with every action logged into the project so it trains the per-condition model.
- **UC3 — Per-condition curation loop (the central workflow).** A *condition* spans ≈100 videos across multiple
  days, and so across several projects, one for each experiment (§5.1). The loop is: load the condition's
  persistent model → curate one video → the model warm-start-retrains on the new labels → save → open the next
  video, in this project or in the project of a later experiment, and reload the model so it surfaces good traces
  faster each time (§7.5).
- **UC4 — Correct & idealize.** Apply background/leakage/γ corrections, then one-click idealize kept traces with
  verified tMAVEN parity (statistical tolerance, §7.4), review the step overlays, and optionally hand off to the
  standalone tMAVEN GUI.
- **UC5 — Produce a publication figure.** Export a per-condition FRET histogram with bootstrap CI, a TDP, and
  dwell/rate fits, each as vector PDF/SVG + PNG, stamped with provenance and parameters.
- **UC6 — Re-analyze existing Deep-LASI work.** Hand Tether a Deep-LASI acquisition's file set; it auto-pairs the
  files to the movie, recovers coordinates and the curated subset, and builds a round-trip-ready project without
  re-extraction (§7.8).
- **UC7 — Overnight batch.** Queue many movies for unattended extraction + correction + idealization, with per-
  movie error isolation, checkpoint/resume, and an end-of-run summary (§7.11).

### 3.2 North-star adoption test

A scientist can: **open a real dataset → browse/curate with logged accept/reject → fit the whole project with
"Idealize project…" (verified tMAVEN parity, §7.4) → export a per-condition FRET histogram with bootstrap CI ready
for a figure.** The **M2–M3** milestone set built these steps as library capabilities, reachable from the Python API
(§9 M2, M3). The shipped application now fits the whole project
([#625](https://github.com/bioedca/tether/issues/625)) and exports the histogram
([#374](https://github.com/bioedca/tether/issues/374), [#377](https://github.com/bioedca/tether/issues/377)); per-trace vbFRET
parity is a §9.6 row ([#949](https://github.com/bioedca/tether/issues/949)).
The test is a non-binding adoption aspiration, deliberately not operationalized as a calendar gate (§9 is
capability-sequenced, with no schedule commitment anywhere).

---

## 4. System architecture

### 4.1 Technology stack

- **Language:** Python ≥ 3.11 for the base app, pinned to one concrete version inside Numba's supported window
  [Lam2015] (Appendix A), with an explicit numpy upper bound set to a tested Numba-supported numpy ceiling. This pin
  is distinct from the tMAVEN sidecar's `numpy<2` pin. **Version policy = pin-and-hold:** the exact pins for the
  whole base stack (Python, numpy, Numba, **and the GUI stack — napari / PySide6 / pyqtgraph / scikit-image**) live
  in a committed `conda-lock` that is the single source of truth, frozen per Tether release and bumped deliberately,
  with a "tested-against" 3-OS CI matrix on top (not track-latest). The PRD intentionally does not hardcode version
  numbers (they would go stale); the lock file does.
- **GUI:** PySide6 (custom shell) + **napari** embedded as a clean movie panel + pyqtgraph for fast trace/plot
  docks. Traces and curation are first-class surfaces.
- **Compute:** NumPy, SciPy, scikit-image, **Numba** for hot kernels [Lam2015], pandas.
- **Idealization:** **tMAVEN** (GPL-3.0) [Verma2024] in an isolated **sidecar** with its own conda environment
  (PyQt5 + `numpy<2`), pinning the **subset of tMAVEN's `install_requires` needed for vbFRET / consensus VB-HMM /
  ebFRET** rather than the full set: `biasd @ git+main` is omitted (lazy-imported, not on conda-forge, unused by the
  three in-scope HMM methods) and the unbounded `numba>=0.51.0` is given an explicit upper bound, so the sidecar can
  ship inside an offline installer (§4.3, §9 M9). Data is exchanged as SMD-HDF5; the same export is the
  standalone-GUI hand-off.
- **ML:** scikit-learn / XGBoost [Chen2016] for the classical, warm-start/incremental per-condition model →
  PyTorch (deep, GPU) for DeepFRET-style trace classifiers [Thomsen2020], hosted in a **third isolated `deep/`
  conda stack** (mirroring the sidecar; the CPU build is locked for CI via the `pytorch-cpu` metapackage, the CUDA
  build documented for the GPU floor) and consumed behind a lazy import so the CPU base app is unaffected
  (M8; ADR-0047, `deep/environment.yml` + `deep/conda-lock.yml`).
- **Storage:** immutable source TIFF via `tifffile.memmap`; per-experiment project = a single self-describing
  **HDF5** file; an optional cached Zarr movie pyramid in local scratch (never synced).
- **Packaging:** conda-forge + **constructor** installers that bundle the trimmed, pinned sidecar environment
  (ADR-0049, ADR-0059); a source checkout builds the sidecar with the guided `scripts/setup_sidecar.py`.
- **Repo/CI:** public from M0, GitHub Actions (pytest + ruff + 3-OS build), Zensical documentation; full source-code governance (GitHub Flow + SemVer, signed commits, branch protection, CI-as-merge-gate, supply-chain scanning) is specified in §12.

### 4.2 Module breakdown

- **`tether.io`** — readers (lazy TIFF; Deep-LASI `.tdat`/`.tmap`/`.txt`/`.mat`; tMAVEN SMD), the HDF5 project
  store, the filename→metadata parser, and exporters (CSV, Deep-LASI-style `.txt`, subset `.tether`, SMD-HDF5).
  Applies the Deep-LASI correction-triplet remap on import (Appendix B).
- **`tether.imaging`** — native extraction mirroring Deep-LASI (Appendix E): per-channel split → moving-average
  max-projection detection image → à trous wavelet spot detection [Olivo-Marin2002] → 21×21 aperture (PSF disk
  r = 3) + annular background → Sum integration; and registration: native bead control-points →
  phase-correlation prealign → nearest-neighbour pairing → degree-2 polynomial map (forward + inverse, with a
  numeric RMS-residual gate), or apply an imported `.tmap`; colocalization by a partner in both channels
  (default) or donor-anchored (ADR-0127).
- **`tether.fret`** — photobleaching-step detection (a native, headless reimplementation of tMAVEN's Bayesian
  single-step model [Verma2024], run independently per channel — Appendix E Stage 16); correction factors (Appendix B); corrected FRET
  over the per-trace analysis window.
- **`tether.idealize`** — tMAVEN sidecar driver (export SMD → run vbFRET/consensus/ebFRET headless via
  `tmaven.maven.maven_class` → import); one-click hand-off to the standalone tMAVEN GUI with non-destructive
  re-import; idealization staleness tracking; dwell/rate analysis.
- **`tether.ml`** — per-condition, persistent, incrementally-retrained feature extraction + classifier (sort/rank
  quality, never auto-drop) [Chen2016]; similarity search; active-learning loop; model load / warm-start-retrain /
  save as a portable artifact; deep models later [Thomsen2020].
- **`tether.analysis`** — histograms with CI [König2013], transition density plots [McKinney2006], the raw FRET
  cloud and the successive-frame FRET cloud, donor–acceptor cross-correlation (vectorized FFT,
  `tether.analysis.crosscorr`), the anticorrelation-event finder, per-condition population statistics, and the
  native plot catalogue of Appendix C: every result type this package computes, the seven tMAVEN plot types
  among them (N3).
- **`tether.gui`** — the PySide6 shell: one main window whose sections (Prepare, Curate and correct, Analyze;
  Deposit to come) are the pages of one stack ([ADR-0116](adr/0116-the-shell-hosts-its-sections-in-one-stack.md)),
  with curation/labeling, annotation, and plot docks, and the embedded napari movie panel with its movie switcher
  ([#356](https://github.com/bioedca/tether/issues/356)). The multi-movie round-trip browser
  ([#357](https://github.com/bioedca/tether/issues/357)) is not in the shell yet.
- **`tether.project`** — the experiment/session model plus the batch runner and headless API; the GUI is a thin
  layer over this core.

### 4.3 tMAVEN sidecar pattern

tMAVEN is a PyQt5 application pinned to `numpy<2` (`tmaven/setup.py`: `numpy>=1.21.0,<2.0.0`, `PyQt5>=5.15.0`),
whereas Tether's own GUI is PySide6/napari on current numpy. To avoid a dependency conflict, tMAVEN runs in its own
environment/subprocess. Its computational core is GUI-free: `tmaven.maven.maven_class` (`tmaven/tmaven/maven.py:15`)
imports no Qt and exposes `io` (SMD read/write) plus a `modeler` whose `run_vbhmm` (vbFRET), `run_vbconhmm`
(consensus VB-HMM), and `run_ebhmm` (ebFRET) methods are pure NumPy/Numba and therefore callable headlessly. The
SMD container the standalone GUI reads/writes is the same `dataset/{data,sources,tMAVEN}` structure Tether exports
(Appendix D), so a hand-off SMD opens directly in standalone tMAVEN. Headless `maven_class` is the shipped mechanism
([ADR-0006](adr/0006-sidecar-ipc-escalation.md), §9.2). The escalation pre-committed for a headless failure, a
prebuilt **bundled sidecar invoked over a stable IPC**, was never needed and is **not built**; it is a possible
future escalation only and would need its own ADR. Neither an in-process embed nor a hand-off-only MVP is an
acceptable fallback (§9 M0.5, §10).

---

## 5. Data model — the provenance project store

A single `.tether` (HDF5) file per experiment. The full group skeleton is forward-declared and version-stamped at
M0 so that later milestones add *data*, not *structure*.

### 5.1 Group skeleton

**Project, experiment and condition** ([ADR-0068](adr/0068-a-project-holds-one-experiment.md)). This document
uses the three words only in these meanings:

- An **experiment** is one day or one session of acquisition: the movies recorded together, with their
  calibration and their extraction settings.
- A **project** is the `.tether` file that holds one experiment: its movies, their molecules and traces, and every
  label, correction and idealization made on them. It is the unit of the single-writer lock (§5.4), of the file
  that OneDrive syncs, and of what an extraction, an import or a batch run writes into. "Experiment file" and
  "project file" name the same file.
- A **condition** is one chemistry/optics tuple, identified by the condition key (`/conditions` below). A project
  may hold several conditions, and one condition may span several projects: two projects whose `/conditions` rows
  carry the same confirmed key hold the same condition. A key parsed from a filename is provisional until the
  validation step confirms or corrects it (`condition_id` in `/molecules` below, §9.3): the parse gives no buffer,
  temperature or laser power, so two provisional keys can agree for two different conditions. A feature that joins
  projects by the key **shall** join them only on confirmed keys. The correction factors (§7.2), the ranker model
  (§7.5), the category list (§7.6) and plot selection (§7.7) are scoped by condition. The ranker model, the
  category list and plot pooling **shall** also work for a condition whose molecules are in several projects;
  ADR-0068 lists each with the issue that carries it.

- **`/movies/{id}`** — source URI (relative), full `sha256`, a **metadata-only fast signature** (file size + mtime
  \+ offline-availability flag, e.g. `FILE_ATTRIBUTE_OFFLINE`) for routine no-hydration checks — it performs **zero
  byte reads**, so it never forces a OneDrive Files-On-Demand placeholder to hydrate; dims, dtype + endianness,
  frame_time, dual-view geometry, calibration reference. An optional head/tail content hash is computed only at
  extraction (file guaranteed local) and consulted only inside the already-hydrated relink/verify path. Integrity-
  check timing is defined in §5.4 (cheap metadata-only signature on open; head/tail hash + full `sha256` only on
  relink/explicit verify; a dehydrated OneDrive placeholder is never auto-hydrated).
- **`/calibration/{id}`** — registration transform (polynomial coefficients) + source bead/grid image reference,
  from an imported `.tmap` or a native bead/grid fit (Appendix E, Stages 6–10).
- **`/molecules`** (table) — `molecule_id` (a **globally stable UUID**, inherited unchanged by any split/subset
  file at branch time — §7.10), `molecule_key` (the **cross-file content identity** = the molecule's `movie_id`
  `sha256` + quantized sub-pixel `donor_xy`; this is the join key for split-file merge-back — §7.10 — and is
  persisted into movie-less subset exports so a labeled subset row can always be resolved to its canonical
  molecule), `movie_id, donor_xy, acceptor_xy, aperture, frame_range,
  analysis_window(pre, post), bleach_frames(D, A), corrections(α, γ + δ = 0 inert + method + confidence),
  curation_label, category, quality_class, condition_id, condition_id_provisional, source_filename, tags`. The three
  per-trace label fields are **independent**: `curation_label` is the explicit, separately-logged accept/reject
  state (§7.5); `category` is an optional value from the editable per-condition list (§7.6) and assigning it does
  **not** imply accept (a trace may be accepted-but-uncategorized); `quality_class` is the **read-only ML ranker
  output** (§7.5), never a user input. `condition_id` is provisional-from-filename at extraction and validated at M4
  (§5.1 `/conditions`); the original provisional value (`condition_id_provisional`) and raw `source_filename` are
  retained for provenance across any re-key.
- **`/traces`** — `(n_molecules × n_frames × {donor, acceptor})` raw **and** corrected; FRET derived; per-frame
  background. Chunked + compressed; raw reconstructable on demand. Because one experiment spans **many movies of
  differing frame count and `frame_time`**, this is a single rectangular array **zero-padded to the experiment-max
  `n_frames`** (mirroring tMAVEN's `concatenate_smds` pad-to-`maxt`, and consistent with Appendix D.1's single
  `raw` + `source_index`); each molecule's `frame_range` delimits its valid native extent and its time axis is
  resolved through its `movie_id`'s `frame_time`. **Pad regions carry no FRET and are never fed to the analysis
  window, corrections, or idealization.**
- **`/patches`** — per-molecule local image patch (e.g. 21×21) cached at extraction/import, enabling movie-less
  curation and the static overlap view.
- **`/generations`** (table, `schema_version` 2) — one row per **trace generation** of a movie: each extraction of
  a movie writes one (its id, the inputs that made it, the time). The movie's **active** generation is its newest,
  and its molecules are the movie's rows of `/molecules`, `/traces` and `/patches`; an earlier one is archived
  unchanged under `/generations/archive` and stays readable. An extraction never overwrites or deletes a
  generation; molecules that did not move (§11.2) keep their `molecule_key`, and their labels, category and
  analysis window are carried and marked so (ADR-0136).
- **`/sources`** (table, `schema_version` 3) — the **source registry**: one row per source file (a movie, the bead
  video of a map, a map image) with its path relative to the project, original name, size, SHA-256, adapter and
  version, role and acquisition. A derived file names its original and the recipe between them. Raw movies are not
  copied into the project; the checksum is a job (§7.13), a moved file is linked again only when its checksum
  matches, and a copy for sharing keeps no absolute path from it. A movie with no row reads as one made from
  `/movies`, its checksum not calculated (ADR-0140).
- **`/calibration_windows`** (table, `schema_version` 4) — the **calibration window** of a trace, the frames whose
  acceptor-bleach step is the γ evidence, kept apart from its `analysis_window` (G03 note 03). Append-only, the
  latest row of a molecule holds; a molecule with no row has the default from its `frame_range` and
  `bleach_frames`, so an older store keeps its γ. An analysis-window edit in ANALYSIS_READY returns to
  CORRECTED_REVIEW and leaves the γ evidence alone; a calibration-window edit is *calibration evidence changes*
  (ADR-0156).
- **`schema_version` 5** adds no table. It marks a project whose movie profiles (`/settings/extraction/movies`) can
  hold a record that a re-extraction uses again: the frame steps (`frame_steps`, ADR-0157) and the channel recipes
  (`channel_recipes`, ADR-0164). An older build would re-extract without the record and drop it, so the writer of
  such a profile stamps the project first and an older build refuses it (§5.4). The superseded profile is not
  archived (ADR-0167).
- **`/deposits`** (table, `schema_version` 6) — the **deposit records** of the project (FR-DEPOSIT-6, §7.14): one row
  for each deposit on Zenodo, found by its site (`production` or `sandbox`) and its deposit id, with the SHA-256 of
  the package manifest. A draft row holds the deposit id, so a later run continues the draft. A published row adds the
  DOI, the record version and the title, authors and date that the record published, so the citation of each version
  stays as it was published; it never changes again. A new record version is a new row, and the earlier rows stay. A
  sandbox row is a test and never a publication (ADR-0166).
- **`/idealization/{model}`** — state path, levels (means), transition matrix, dwell table, and model evidence
  (ELBO) per molecule, stamped with a **per-molecule provenance hash of the inputs the corrected-FRET was computed
  from** — the molecule's *effective applied* α and γ, the apparent-E toggle, the analysis-window bounds, and the
  input-trace identity (raw + background). This is deliberately **not** a hash of the final E array alone (which
  would miss a window-only edit that rounds to the same E) and **not** the global factor set (which would falsely
  STALE the whole cohort whenever any *unrelated* global median shifts). The re-flag scope is therefore
  **per-factor**: γ carries a per-molecule value with a population-median fallback, so a γ-median shift re-stales
  only the molecules running on that fallback; **applied α is purely global** (the donor-only-sample median applied
  identically to every FRET molecule — §7.2), so an α-median shift correctly re-stales **every** FRET molecule under
  that α. An α recalibration is thus a deliberate **condition-wide re-idealization event**, not a cheap edit (the
  per-molecule-α language in Appendix E Stage 18 documents Deep-LASI's *storage*; Tether's *applied* α is global).
  When inputs change, dependent idealizations are flagged STALE, excluded from TDP/dwell analysis, and offered
  one-click re-idealization. Layout mirrors the tMAVEN model schema (Appendix D).
- **`/conditions`** — structured metadata (construct/variant, dye, ligand + concentration, buffer, temperature,
  laser power, date, replicate) + free tags; auto-parsed from filename (validation mandatory). **Condition identity
  key** = the chemistry/optics tuple **(construct/variant, dye, ligand + concentration, buffer, temperature, laser
  power)**; `date`, `replicate`, and source file deliberately **vary within** a condition. Laser power is part of
  the key because it scales the intensities that feed α and γ. α and γ are estimated **per condition inside the project**: inside one project file there is no scope finer than the condition (no per-movie, per-day or "session" key), and a condition that spans several project files has one estimate in each file ([ADR-0158](adr/0158-leakage-and-gamma-are-estimated-per-condition-inside-the-project.md)). **Validation is referential:** a
  molecule's `condition_id` is valid only when it resolves to a `/conditions` row built from that key, so two movies
  share a condition iff their key fields match. When two movies meant to be one condition parse to slightly
  different strings, the default is **keep-separate**, with an explicit human-confirmed **merge at M4** (re-keying
  all affected molecules transactionally with a logged audit entry); silent merges of ~100-video conditions are
  never performed. A condition spans many movies across many days, and so across several project files (the
  definitions above). The per-condition leakage α and its donor-only-sample provenance are stored here. The
  **editable per-trace category list** (§7.6) and the **integer↔category lookup table** (§7.4, Appendix D) also live
  here as per-condition **data** — the category list as a variable-length string dataset (the same affordance as
  free tags), the lookup as a map attribute on the condition row — so both travel with the condition to every
  project that holds it (ADR-0068). They are additive *data* under the already-declared `/conditions` group, not new
  structure, so they do not require a schema-freeze exception.
- **`/settings`** — effective extraction/detection/aperture/registration parameters per experiment, written at
  extraction. A global default config seeds new experiments (per-experiment overrides global); `tether batch`
  takes its options (a shared `.tmap` or `.tdat`, the policy) from its command line and applies them to every movie
  of a run.
- **`/features`, `/labels`** — ML feature vectors + labels, scoped per condition. Every `/labels` row carries
  **provenance: the `molecule_key` (§5.1 `/molecules` — the stable cross-file join key), labeler identity,
  timestamp, source experiment file, `source ∈ {human, deeplasi-provisional, cross-condition-seed}`, and a
  `weight`** — all frozen into the M0 schema because adding label-provenance structure later is forbidden by the
  schema freeze (§9 M0). `weight` is the row's **effective training weight, recomputed and rewritten on each
  retrain** (§7.5): human labels are full weight; `deeplasi-provisional` and `cross-condition-seed` labels are
  down-weighted cold-start priors whose weight **decays toward zero as human labels in the condition accrue**
  (§7.5). On split-file merge-back the **owner-curator's retrain recomputes every row's `weight` from the merged
  label set**, so per-split-file stored weights are advisory and superseded centrally — no weight reconciliation is
  needed (§7.10). `/labels` is fed continuously from M2 curation onward; the `molecule_key` + labeler identity
  enable multi-curator reconciliation (§7.5, §7.10).
- **`/models`** — a reference to the per-condition model artifact (a standalone portable file — §7.5 — that
  persists across experiment files and is reloaded/retrained video-by-video), guarded by its **own single-writer
  lock**, plus the active-learning queue. A designated **condition-owner curator** retrains and saves the canonical
  model; other members contribute labels (with labeler provenance) via their own split/subset files that merge back
  on the stable `molecule_key` (§7.5, §7.10).
- **`<file>.lock`** — single-writer marker (host/user/PID/timestamp).

### 5.2 Round-trip mechanics

- **trace → movie:** `memmap(source)` seek + slice — O(1).
- **movie → trace:** a per-movie KDTree over molecule centroids (an experiment may hold many movies; each molecule
  resolves to its own `movie_id`).

### 5.3 Interoperability

The store is an **SMD superset** [Greenfeld2015]. On a **Tether→Tether** SMD round-trip, coordinates travel as
superset metadata that the standalone tMAVEN GUI ignores but Tether re-reads. The trace↔movie link does **not**,
however, depend on coordinates surviving a *standalone-tMAVEN* save: tMAVEN's container has only per-source and
file-level metadata (no per-molecule slot) and its exporter applies the GUI selection mask, so any per-molecule
coordinate array would be silently dropped or reordered on a tMAVEN save (Appendix D.1). Tether therefore treats
its **own retained store as authoritative** and recovers the link on the return leg by **exact intensity-trace
matching** of the SMD `raw` series against its retained traces (with molecule-id/order only as a hint), the same
robust mechanism used for Deep-LASI re-analysis (§7.8). A raw `.txt`-sourced SMD that never carried coordinates is
imported as a degraded, round-trip-disabled **analysis-only** project (§7.8).

### 5.4 Concurrency & lifecycle

- **Single-writer** enforced by `<file>.lock` (host/user/PID/timestamp) + a steal-lock override + **stale-lock
  recovery**. Because OneDrive is eventually-consistent and a remote PID cannot be probed across machines, liveness
  is judged by a **wall-clock staleness timeout** (default ≈ 30 min, configurable) followed by a steal confirmation
  — not by cross-machine PID liveness. The intended posture is **one owner at a time** (sync = backup / sequential
  hand-off, not simultaneous multi-machine editing); Tether additionally **detects and surfaces OneDrive
  conflict-copies** rather than trying to prevent them. Concurrent curation is served by the split-file path (§7.10),
  not by concurrent writes to one file.
- Last-write-wins with parameter + version stamping (a steal warns the stealer; the prior owner's unsaved work is
  not silently merged back).
- Movie relink on a broken path. **Integrity-check timing:** a routine open verifies only the **metadata-only fast
  signature** (size + mtime + offline-availability flag — **zero byte reads**) and **never auto-hydrates** a
  dehydrated placeholder — it warns instead; the head/tail content hash and full `sha256` run only on relink or
  explicit verify. A mismatch is flagged and never silently trusted.
- Tether refuses files newer than the app: a file whose `schema_version` is above the app's `SCHEMA_VERSION` does
  not open. Schema migration means back up the file, then migrate it in place. The
  **first schema-version step**, a structural change that raises `SCHEMA_VERSION` with an ADR (§9.2, §12.6), made
  it required. That step is version 2 (`/generations`, ADR-0136): a publish that raises a file's stamp first copies
  the file, as it was, to `<stem>.v<old>-backup.tether` beside it, and the test that exercises it is in oracle (f)
  (§9.5).
- **Movie-less mode** is first-class (patches + coordinates); a subset-export `.tether` always opens movie-less
  (raw is not reconstructable there).

---

## 6. Processing pipeline (movie → states)

Each stage mirrors Deep-LASI (full specification in Appendix E):

```text
load movie (lazy)
  → calibration (apply .tmap OR native bead/grid fit)
  → split + register
  → detect spots + colocalize (partner in both, or donor-anchored)
  → place apertures
  → per-molecule per-channel background subtraction + integrate per frame (Sum)
  → detect photobleaching steps
  → set analysis window (auto = both-dyes-active → first bleach; manual override)
  → estimate α (global, donor-only sample, median) then γ per trace (median; δ = 0)
  → corrected FRET (Appendix B order)
  → write molecules + traces + patches + provenance + settings
  → (curate / ML pre-sort)
  → idealize via tMAVEN
  → dwell/rate + population analysis
```

**Performance.** memmap I/O; vectorized/Numba detection + integration; parallel across molecules; HMM parallel
across traces.

**Batch.** The same pipeline runs headless; each movie is isolated (continue-on-error), checkpointed (resumable),
with a structured log and an end-of-run summary.

---

## 7. Functional requirements

Requirement IDs are referenced by the milestone acceptance criteria in §9.

### 7.1 FR-EXTRACT — Native movie→trace extraction

Tether **shall** extract coordinate-tagged donor/acceptor intensity traces from a dual-view single-laser TIRF
movie, faithfully reproducing Deep-LASI's logic (Appendix E), comprising: per-channel split geometry; a
moving-average max-projection detection image; à trous wavelet spot detection [Olivo-Marin2002]; sub-pixel
localization by centroid + 3 px max-pixel snap [Izeddin2012] (optional radial-symmetry upgrade [Parthasarathy2012]);
a 21×21 aperture with a PSF disk (radius 3, 29 px) and a concentric background annulus (inner 6, outer 8, with the
deliberate dead-zone gap); per-frame local background subtraction; and Sum integration. Registration **shall**
support both a native bead/grid fit (phase-correlation prealign → NN pairing → degree-2 polynomial map with a
numeric RMS-residual gate) and an imported `.tmap`. Colocalization **shall** follow one of two rules, chosen per
extraction (the colocalization policy, §11.2): *a partner in both channels*, the default for a new extraction, keeps
a donor spot only when an acceptor spot is detected within the colocalization distance of its mapped position
(Deep-LASI's rule [Asadiatouei2024]); *donor-anchored* keeps every in-frame donor spot, so molecules with a dark or
weak acceptor, among them the low-FRET population, are not lost. Under both rules the acceptor intensity **shall** be
read at the mapped donor position. The store **shall** keep, for each molecule, whether an acceptor spot was
detected, and for each movie the rule it was extracted with; a project extracted before the policy existed reads as
donor-anchored with the detection not recorded, and its molecules do not change. Before a run, the stage preview,
the extraction page and `tether extract` **shall** show the molecule count of each rule. The cost of the default is
recorded in ADR-0127: it drops the dark-acceptor population unless the user selects donor-anchored.
Advanced options (disk/ring radii, detection mode, tolerances) **shall** be configurable, with defaults that
reproduce Deep-LASI.

**Over-gate registration (numeric fit succeeds but residual exceeds the gate).** This is a distinct branch from the
fit-*failure* ladder (degree-2 → retry degree-3 → similarity fallback). The RMS residual **shall** always be stored
in `/calibration` provenance; a fit **≤** the gate (default ≤ 0.5 px, configurable, §11.2) proceeds normally; a fit
**>** the gate marks the calibration **low-confidence** and tags every molecule it produces `low-confidence-
registration` (**never silently dropped**). The action is mode-aware: in the **GUI**, a blocking confirm-dialog
offers { accept-with-flag | import a `.tmap` | abort this movie } (default focus = import `.tmap`); in the
**headless batch**, the default is **accept-with-flag + a structured warning** in the per-movie log and end-of-run
summary (do not abort), with the batch policy (warn-and-flag vs. fail-movie) set by `tether batch --policy`.

**Donor-side check (advisory).** A wrong `--donor-side` raises no error and inverts every FRET efficiency, so at the
end of extraction Tether **shall** check the side from the traces: among molecules with a complete single-step
bleach sequence, an acceptor bleach drops the acceptor and raises the donor (dequenching), while a donor bleach
takes both to background [Roy2008][McCann2010]. When the channel labelled acceptor shows the donor's pattern in a
large majority of events, the extraction reports that the halves look swapped, names the evidence and the remedy,
and records the result with the extraction provenance; the batch summary lists the flagged movies. The check is
advisory: it never changes data and never blocks. With too few events it reports "not enough bleach events to
check" and stays out of the batch summary. Thresholds and the measured false-alarm rates are in §11.2 and
[ADR-0070](adr/0070-advisory-check-for-swapped-donor-and-acceptor-halves.md).

**Re-extraction makes a new trace generation (maintainer decision 2026-11-14, card C5, option A).** A new extraction
of a movie **shall not** overwrite a reviewed extraction: it writes a new *trace generation*, and the old generation
stays readable. Labels, categories and analysis windows **shall** move to the molecules of the new generation that
have the same `molecule_key` (§5.1) and get the mark **"carried"**; fits and corrections that depend on the old
generation become stale (FR-WORKFLOW-6). The user reconciles the labels and the fits after a new generation. The
generation is additive store data (§5, §9.1), with its ADR in
[#921](https://github.com/bioedca/tether/issues/921); the reconcile page is
[#923](https://github.com/bioedca/tether/issues/923). The steps of the Prepare section around extraction (import,
channel geometry, the map) are FR-WORKFLOW-8 to FR-WORKFLOW-10 (§7.13).

**FR-EXTRACT-UI — Extraction from the application (G6).** Tether **shall** take a fresh acquisition from its raw
movie to a `.tether` project from the application alone. The acceptance criterion is literally *a fresh acquisition
goes movie → `.tether` with no terminal*, and it discharges goal G6 (§2.1: non-technical lab members never touch a
terminal). The requirement does not change the extraction science above; it puts every step of it in the
application:

- the steps of the Prepare section, import, mapping and extraction, are FR-WORKFLOW-8 to FR-WORKFLOW-10 (§7.13);
- the extraction **appends** into the project that the application has open, under that project's single-writer
  lock (§7.10);
- the over-gate registration branch above is the blocking GUI dialog, not a log line;
- the extraction runs as a background job with progress and cancel (FR-WORKFLOW-5);
- every extraction option that the command line takes is reachable from the application, and a saved extraction
  profile carries them, so the two routes keep the parity of §7.11.

The milestone *M15 - Trace extraction section* carries this requirement, and its description embeds the §9.3 bar as
its checklist. The application already makes a new `.tether` from a movie: **Extract…** on the extraction page of
the Prepare section runs the same `extract` service command as `tether extract` (§7.11, ADR-0100) into a new
project. It also opens, curates and analyzes the result, and imports a Deep-LASI acquisition (§7.8). The issues of
M15 still carry the rest: publishing into the open project ([#352](https://github.com/bioedca/tether/issues/352)),
the background run with cancel ([#354](https://github.com/bioedca/tether/issues/354)) and the recorded evidence run
of the §9.3 bar. §9.6 carries the criterion.

### 7.2 FR-CORRECT — Corrections & FRET computation

Tether **shall** compute corrected FRET following the order **background → leakage α → direct-excitation δ (= 0)
→ γ** and the formula **E = I_A,corr / (I_A,corr + γ·I_D,corr)**, with an apparent-E toggle (α = δ = 0, γ = 1),
exactly as specified in Appendix B and cross-checked against MASH-FRET and Deep-LASI. The leakage factor α **shall**
be obtained primarily from a dedicated donor-only sample (global α = median over donor-only molecules of
I_DA/I_DD), supplemented by the per-trace post-acceptor-bleach tail where a clean acceptor-bleach step exists (both
estimators are computed whenever the data allow, and their **agreement** is the M3 leakage-α validation oracle —
§9 M3 — since Deep-LASI has no donor-only route for a direct comparison). The agreement test is **conjunctive**:
it passes iff the relative difference of the two population medians |α_donor-only − α_tail| / mean(α_donor-only,
α_tail) ≤ 20% **and** both medians lie in the physical band 0.05–0.2 — the band is a plausibility check only and is
never a standalone pass path (an OR would let two badly-disagreeing estimates both pass on plausibility alone,
defeating the oracle; §9 M3, §11.2). γ
**shall** be obtained trace-wise across the acceptor-bleach step (acceptor drop / donor rise), each level averaged
over a tolerance window (half-width pinned to 20 frames each side, configurable, or the whole segment each side as an
option; §11.2; ADR-0130), aggregated by population median [McCann2010]. Among the molecules whose step passed
both segment gates, the **clean** steps — donor rose **and** leakage-corrected acceptor dropped — **shall** be
counted and stamped; when an applied γ rests on fewer than the §11.2 clean-step fraction of them, Tether **shall**
report it with a warning, which changes no γ value (ADR-0134).
Manual override of every factor **shall** be available.
Corrections **shall** not be required to *view* traces: apparent-E analysis and histograms work without any
photobleaching; only the α/γ corrections require bleach steps.

**Total-correction-failure path.** The min-qualifying-traces gate (§11.2) is applied **before** the population
median, so a factor is never computed from an empty or too-small qualifying set. A missing factor never becomes a NaN in
E: a missing or non-finite α or γ routes the molecule to apparent E. When **no donor-only sample is
loaded and fewer than `min_qualifying_traces` molecules yield a valid factor** — the *expected* case for the lab's
typical pure-FRET acquisitions lacking a clean acceptor-bleach step — Tether **shall** retain/display **apparent
E** (α = δ = 0, γ = 1), stamp provenance `method = "apparent-E (corrections unavailable)"`, show a **non-blocking
banner**, and offer two recovery actions: load a donor-only sample, or enter manual per-condition α/γ (which stamps
`method = "manual"`). If the user declines, the project stays in apparent-E. A withheld α or γ is stored as the NaN
"no factor computed" sentinel in `/molecules.alpha` / `.gamma` (the [glossary](glossary.md) entry "withheld factor / NaN sentinel"),
and a NaN or other non-finite factor is never applied: the molecule goes to apparent E (§9 M3, §10). This guarantee
is about the factors only. E can still be NaN on a frame whose denominator is zero, because the ratio is not defined
there: for apparent E that is a frame with zero total intensity, and for corrected E a frame where I_A,corr + γ·I_D,corr
is zero.

**Two analysis modes (maintainer decision 2026-11-14, card C2, option B).** An analysis **shall** run in one of two
named modes. **Apparent E** (α = δ = 0, γ = 1) stays possible as a separate named mode in every correction state.
**Corrected E** needs an approved correction: the corrected view is available only from the state
CALIBRATION_APPROVED on, a corrected analysis reads the frozen factor version that was applied, and a corrected
analysis set can be frozen only when the correction and the review of each member are current (ANALYSIS_READY,
§7.7). An analysis set never mixes the two modes.
The maintainer's note on the card gives three duties, and each is a requirement
([#933](https://github.com/bioedca/tether/issues/933), [#604](https://github.com/bioedca/tether/issues/604)):

1. The application **shall** strongly encourage the user to apply the corrections: when a project has curated traces
   and no approved correction, the section *Curate and correct* proposes the correction steps, and the guided mode
   goes there.
2. Each analysis of apparent E **shall** show a warning that stays visible, with an action that opens the
   corrections. The command line prints the same warning and writes the mode into its output. Each figure, table,
   result snapshot and deposit of an apparent-E analysis carries the words "apparent E".
3. The documentation **shall** say clearly how to correct: a procedure *from apparent E to corrected E*, which the
   warning links to, and what an apparent-E result can and cannot be used for.

**Correction states (diagram G03; [#925](https://github.com/bioedca/tether/issues/925)).** The readiness of the
corrections **shall** be a state machine that is stored in the project and is Qt-free, so that the application, the
command line and a recipe see the same state. The states are scientific readiness states, not screens. Labels in
G03 use `event [guard] / action`.

| State | Meaning | Ways out |
|---|---|---|
| APPARENT_REVIEW | Manual curation and confirmed ML labels (apparent E) | *finish initial curation* → BLEEDTHROUGH_REQUIRED |
| BLEEDTHROUGH_REQUIRED | Source and confirm the condition's leakage factor α | *confirm alpha [valid + sourced] / estimate gamma* → GAMMA_REVIEW |
| GAMMA_REVIEW | Inspect the curated bleach-step contributors of γ | *approve [gamma valid]* → CALIBRATION_APPROVED; *insufficient evidence* → CALIBRATION_BLOCKED |
| CALIBRATION_BLOCKED | No usable steps, or a factor that is not valid | *new evidence / valid sourced override* → GAMMA_REVIEW |
| CALIBRATION_APPROVED | The factors and the contributor evidence are frozen | *apply correction version* → CORRECTED_REVIEW |
| CORRECTED_REVIEW | Review the bleach boundaries, the analysis windows and the traces in corrected E | *finish review [all dependencies current]* → ANALYSIS_READY; *calibration evidence changes* → CALIBRATION_STALE |
| ANALYSIS_READY | An approved correction and a review snapshot | *edit analysis windows / curation* → CORRECTED_REVIEW; *factor / contributor evidence changes* → CALIBRATION_STALE |
| CALIBRATION_STALE | Downstream corrected analysis is disabled | *alpha missing / invalid* → BLEEDTHROUGH_REQUIRED; *alpha valid / recalculate* → GAMMA_REVIEW |

A missing α or an unapproved γ blocks corrected review and corrected analysis; apparent-E curation stays available.
The total-correction-failure banner above shows in two states: in BLEEDTHROUGH_REQUIRED when no valid α can be
obtained, and in CALIBRATION_BLOCKED when no valid γ can be obtained
([#361](https://github.com/bioedca/tether/issues/361)). G03 has no edge from BLEEDTHROUGH_REQUIRED to
CALIBRATION_BLOCKED: a project without a valid α stays in BLEEDTHROUGH_REQUIRED and in apparent E. In both states
the two recovery actions lead to the state's way out: loading a donor-only sample gives new evidence, and a manual
per-condition α or γ with its source is the override. The records behind the states:

- **The leakage factor α** of a condition **shall** be a record with a source and a version
  ([#926](https://github.com/bioedca/tether/issues/926)).
- **The γ evidence table** **shall** list each contributor: its `molecule_key`, its step window, its intensities
  before and after the step, its γ, the source of the step (the detector, or a window that a person set), and
  whether it is included, with the reason for an exclusion
  ([#927](https://github.com/bioedca/tether/issues/927)). The estimator does not change: γ is estimated from
  leakage-corrected intensities, trace-wise with the population-median fallback of
  [ADR-0028](adr/0028-gamma-acceptor-bleach-step-estimator.md), over the included rows.
- **Calibration windows** **shall** be separate from analysis windows, so that post-acceptor-bleach evidence stays
  available for calibration. An analysis-window edit stales the dependent fits, and stales γ only if the
  estimator's inputs changed ([#928](https://github.com/bioedca/tether/issues/928)).
- **Frozen factor versions.** Approval freezes the factors with their evidence; *apply correction version* applies
  one frozen version, and a result keeps the version that it was made from
  ([#929](https://github.com/bioedca/tether/issues/929)). The review pages are
  [#930](https://github.com/bioedca/tether/issues/930) (α and γ: approve, block, override with a source) and
  [#931](https://github.com/bioedca/tether/issues/931) (corrected review and the *finish review* snapshot).
- **A reject has a reason**, and a rejected trace stays recoverable (§7.5;
  [#932](https://github.com/bioedca/tether/issues/932)).

### 7.3 FR-ROUNDTRIP — Provenance & round-trip browser (the MVP centerpiece)

Tether **shall** present a multi-movie round-trip browser:

- An embedded **napari movie panel** showing the lazy movie + donor/acceptor points + aperture overlays, with a
  movie switcher for multi-movie experiments.
- A **trace dock** (pyqtgraph) as the primary, keyboard-driven surface (≈1–2 s/trace, hundreds per sitting):
  donor/acceptor/total + FRET + idealization step overlay; cross-correlation; histogram. This is tMAVEN's per-trace
  viewer (Appendix C, D1) reimagined as Tether's curation surface. The FRET axis names the E it shows: apparent
  E, or corrected E from CALIBRATION_APPROVED on (§7.2), with apparent E for a molecule that has no valid correction.
- **Round-trip navigation:** select a trace → the camera jumps to its spot (resolving each molecule to its own
  movie), with synchronized scrubbing and a neighbor/overlap view (static patch + nearest-neighbour distance; movie
  scrub optional); click a spot → its trace.
- **Familiar conventions:** donor green / acceptor magenta / FRET blue by default — a color-blind-safe set (Paul Tol
  "bright" on light, Okabe–Ito on dark), checked under simulated protanopia, deuteranopia and tritanopia — with the
  classic donor green / acceptor red / FRET blue set as the **View → Trace colors** preference, kept in the
  application settings store (#636, ADR-0123); FRET y-axis 0–1; x in seconds (from FrameTime, with a frame-index
  toggle); idealized path drawn as a step overlay.
- **Keyboard map:** the trace dock inherits tMAVEN's per-trace bindings for overlapping actions (← / → prev/next,
  with `↑`/`↓` as aliases; `1`–`9` assign the first nine editable per-condition categories and **`0` clears the
  category back to the *uncategorized* null state** — distinct from any named category, so `Space` alone yields an
  *accepted-but-uncategorized* trace, §5.1/§7.6; an overflow picker handles >9 categories; `-`/`=` nudge the
  analysis-window **start** (`pre_list`) and `[`/`]` nudge the **end** (`post_list`) — distinct bounds, not one
  action; `R` reset, `P` photobleach, `G` grid) for muscle-memory continuity, and adds the Tether-only actions
  **`Space` = accept, `Backspace`/`Delete` = reject, `Enter` = jump to the movie spot (round-trip focus), `I` =
  open "Idealize project…", the whole-project fit (§7.4), `U` = next undecided molecule** (a navigation step in list order, #630). tMAVEN's `C` (split) / `V` (collect) have no Tether analog and are **reserved as no-ops in
  v1** so no Tether-only binding shadows them. The integer↔category lookup pins **tMAVEN class 0 ↔ Tether
  "uncategorized"** and named categories ↔ tMAVEN classes ≥ 1, so a tMAVEN round-trip never silently turns an
  uncategorized trace into a named category (§7.4, Appendix D).
  - **Focus contract.** Because the four bare curation keys (`Space`/`Backspace`/`Delete`/`Enter`) collide with
    default Qt list/table and napari-canvas bindings (`Space` toggles a checkbox, `Enter` activates/edits a row,
    `Delete` removes), an **application-level event filter** delivers them to the trace-dock curation controller
    **regardless of which child widget (napari panel / molecule list / movie switcher) holds focus**, suppressing
    the conflicting native bindings on those non-text surfaces — **except** a focused text-entry widget (notably the
    editable category field, §7.6) is exempted so `Space`/`Backspace`/`Delete` keep text semantics there. Focus is
    also returned to the trace dock after a camera jump (mirroring tMAVEN). This removes the silent-no-op / stray-
    toggle hazard at the 1–2 s/trace cadence. A cheat-sheet ships with the app and all bindings are rebindable.

### 7.4 FR-IDEALIZE — Idealization (tMAVEN integration)

In-app idealization **shall** be available from the MVP, with **verified tMAVEN parity**, via the embedded
sidecar, as a fit of the whole project: **Process → Idealize project…** (the `I` key) exports the chosen molecules
(the accepted ones, or the accepted ones of one condition) to SMD → runs consensus VB-HMM or ebFRET headless through
`tmaven.maven.maven_class` → imports states/dwells into a model named for its method. It runs in the background with
progress and a cancel that leaves the project unchanged, and "Refit stale only" refits a model whose molecules are
stale with the settings it stored ([#625](https://github.com/bioedca/tether/issues/625)); it is the same fit as
`tether idealize`. It **shall** also fit each condition separately, one fit after another, on the command line
([#2222](https://github.com/bioedca/tether/issues/2222)) and in the dialog
([#2223](https://github.com/bioedca/tether/issues/2223)). Each condition then has its own state count and its own
model, named for its condition and its method, and these fits never replace the whole-project fit. A cancel or a
failure keeps the models already saved. The dialog fills in the same name for a fit of one condition, and the user can
edit it. A fit of one condition **shall** take exactly the molecules of that condition, each by its unique
`molecule_id` ([#2221](https://github.com/bioedca/tether/issues/2221)).
Auto state-count selection **shall** use max ELBO, with a fixed state count as the manual override.
Per-trace vbFRET is not a method the application offers; it stays a headless fit through `tether.idealize.run_vbfret`,
and #545 keeps its parity evidence (§9.6). **In-app idealization is a hard requirement; a hand-off-only MVP is not
acceptable** (see §10).

*Parity definition.* Because the pinned tMAVEN self-reseeds its RNG (`initialize_gmm` calls `np.random.seed()` then
random-resamples a KDE; `clip_traces` reseeds from wall-clock), a default fit is not bit-identically reproducible,
and tMAVEN's GPL core stays unpatched. (An optional seed lets the sidecar seed tMAVEN's random streams from outside
the core for a reproducible fit; the ebFRET gate uses it, and unseeded fits stay the default — ADR-0075.) Parity is
therefore defined as **statistical agreement within a stated tolerance** on
state count, state means, Viterbi-path agreement, and ELBO — mirroring the extraction-tolerance approach (§9). The
four tolerance **numbers** live in one place — the **§11.2 "Idealization parity tolerance" row** — seeded with
provisional defaults (state-count exact on ≥ 90% of traces; per-state mean |ΔE| ≤ 0.02; Viterbi per-frame agreement
≥ 95%; |ΔELBO| / |ELBO| ≤ 0.01) and **ratified at M0.5**, whose deliverable measures the cross-seed spread by
running standalone tMAVEN ≥ 20× on the committed fixtures and freezes the row. M2 and M6 inherit it by reference and
**may not be signed off until it is frozen** (§9 M0.5 / M2 / M6).

Integration **shall** be **bidirectional**: a one-click "Hand to tMAVEN" exports an SMD the standalone GUI opens
directly (Tether-authored coordinates ride along as superset metadata). On the **return leg** Tether re-imports the
tMAVEN session as a **new** `/idealization/{model}` entry (non-destructive). Because tMAVEN's writer has no
per-molecule slot and its exporter may subset/reorder by the GUI selection mask (Appendix D.1), the returned SMD's
coordinates are **not trusted or required**; instead Tether matches each returning trace to its molecule by **exact
intensity-trace matching** of the SMD `raw` series against its retained store (molecule-id / order as a hint only)
and reports unmatched molecules (§5.3). The returning SMD may also carry **edited analysis windows**
(`pre_list`/`post_list`) and integer classes; those windows are edited in tMAVEN by **manual trace-plot
adjustments, photobleach re-detection, or a leading-frame trim — not as a side effect of leakage/γ correction**. The
return leg **shall present a per-trace reconcile prompt** showing the diff (idealization, analysis-window, class)
and let the user accept or reject each change rather than silently overwriting; an accepted analysis-window change
re-stales that molecule's dependent corrections/idealizations (§5.1). tMAVEN's integer classes map to Tether's
free-text per-condition categories through the stored **integer↔category lookup table** (class 0 ↔ uncategorized;
otherwise lossy — §7.3).

**Model scan (diagram G04; maintainer decision 2026-11-14, card C3, option C).** Idealization **shall** be offered as
a *model scan*: the user selects model families × state counts K, with their priors, clipping, restarts and
convergence settings; each fit is one background job (FR-WORKFLOW-5), and every candidate fit is stored with its
effective settings ([#937](https://github.com/bioedca/tether/issues/937); the page is
[#940](https://github.com/bioedca/tether/issues/940)). The reference for the scan is the maintainer's script
`tmaven_state_scan.py` (one family × K, which the scan extends to many families × K). A scan **shall** fit a version of
an analysis set as one shared model (the default) or each selected condition on its own.

- **Families.** The scan **shall** offer all modelers of the pinned tMAVEN. A family that has no parity check against
  standalone tMAVEN carries the mark **"no parity evidence"** in the page, in each result and in the figure footer
  (§7.7). The goal is full parity: the maintainer's note on the card reads *"We should work to achieve full model
  parity with tMAVEN."* This replaces the answer D4 of 2026-11-10 on
  [#622](https://github.com/bioedca/tether/issues/622), which offered only consensus VB-HMM and ebFRET. In `v1.0.0`
  the scan offers the present families (vbFRET, consensus VB-HMM, ebFRET), and their mark follows the parity
  record of §9.2 and §9.6 (per-trace vbFRET parity is not yet met, [#949](https://github.com/bioedca/tether/issues/949)); the
  other modelers are [#936](https://github.com/bioedca/tether/issues/936), and their parity evidence is
  [#948](https://github.com/bioedca/tether/issues/948) to [#950](https://github.com/bioedca/tether/issues/950).
- **Comparison.** Fits **shall** be compared only inside one score context: the same data and the same score
  ([#939](https://github.com/bioedca/tether/issues/939)). Fits of different conditions hold different molecules, so they
  are never ranked against each other. The ELBO stages and the likelihood types are labelled.
  K-means has no likelihood, and a raw maximum-likelihood value alone does not select K; a selection criterion is
  offered only where it is valid. The max-ELBO auto selection above stays the rule for the VB families.
- **Active fit.** The user selects one active fit for the shared model, and one for each condition that is fitted
  separately. The alternatives stay stored. The active fit of the shared model drives the plots, and a plot can name a
  fit for each layer instead ([#2225](https://github.com/bioedca/tether/issues/2225)). A stale fit never supplies a
  current result.
- **Capabilities.** Each fit **shall** state what it supports ([#938](https://github.com/bioedca/tether/issues/938)).
  With no ordered state path, the dwell and TDP controls stay unavailable; with no supported transition output, the
  HMM rate controls stay unavailable; a mixture fit does not get HMM capabilities by finishing. Rates in s⁻¹ need a
  verified frame interval; with an unknown interval, frame-based views stay available and rates in s⁻¹ are disabled
  ([#941](https://github.com/bioedca/tether/issues/941)). Residuals, event counts, boundary dwells and the
  uncertainty of a fit are explicit views ([#942](https://github.com/bioedca/tether/issues/942)).
- **Scope.** A FRET-state lifetime is the dwell time of a FRET state. Fluorescence-lifetime, FLIM and TCSPC analysis
  are not in scope. The optional standalone-tMAVEN hand-off above keeps trace identity and uses the reconcile prompt.

### 7.5 FR-ML — Curation & per-condition ML

Tether **shall** provide a classical, GPU-free quality model (engineered features: SNR, anticorrelation/XC
magnitude, bleach-step count, FRET mean/variance, dwell statistics, total intensity, edge/overlap, an explicit
single-anticorrelated-acceptor-then-donor-bleach detector, and a second-molecule-in-aperture flag) feeding a
gradient-boosting ranker [Chen2016] for quality ranking and "find traces like these." The model **shall only
re-order / pre-sort — never auto-drop**; threshold-reject is an opt-in, logged, manual action. Feature values
**shall** be shown next to each trace.

**Ranking objective & success metric.** The ranker optimizes **precision@k** — the fraction of good traces among
the first k reviewed (k ≈ the 20–50 traces in a curation sitting at the ~1–2 s/trace budget) — minimizing wasted
clicks. The M5 gate (§9) is a precision@k **uplift over the file-/extraction-order baseline**, evaluated
**prequentially** (each new video's traces are scored by the reloaded model *before* their labels fold into the
next warm-start retrain) and required to hold on the **median across the condition's videos** (not every video);
the default ship-bar is a ≥ 10-percentage-point precision@k uplift (tunable, §11.2).

**Curation order.** Within a single video's pass, trace order is **fixed once the model pre-sorts on load**; retrain
\+ re-sort happen only at the **video boundary**, preserving a predictable sweep. The active-learning loop surfaces
its "most informative next" suggestion as a **non-reordering badge** (a "recommended next" cue), not a live
re-queue; live unseen-tail re-ranking is a deferred opt-in.

**Reject semantics.** A reject (single or opt-in threshold-reject) is a **reversible tag**, never a deletion: the
molecule is excluded from default histograms/idealization through a **toggleable filter**, kept in a visible
"rejected" bin, one-click un-rejectable, with **undo + confirmation** on bulk threshold-reject, and the reject
**carries across files** as a sticky exclusion. When eligible, it is also an ML training label.

The model **shall** be **per-condition, persistent, and incrementally retrained**: a standalone, portable artifact
(not trapped in one experiment file) following the loop in UC3 (load → curate one video → warm-start-retrain →
save → reload on the next video). Each label trains the model **weighted by its `source`** (§5.1 `/labels`). The
per-row `weight` is **mutable — recomputed and rewritten on each retrain**: human labels are full weight (1.0);
Deep-LASI-provisional and cross-condition-seed labels are down-weighted **cold-start priors** whose effective weight
follows the decay law **w = w₀ / (1 + n_human)** — `w₀` the seed weight (default ≈ 0.3) and `n_human` the count of
human labels in the condition at retrain time (tunable, §11.2) — so the weight **decays toward zero as human labels
accrue** and the model learns the lab's preferences rather than Deep-LASI's classifier. A condition's model **may**
be seeded from another condition; cross-condition use raises an **advisory (overridable) flag** driven by a simple
feature-distribution / FRET-range / SNR drift signal between the source and target conditions (gated at M5, §9). The
model trains on `/labels` accumulated from first curation (M2). **Multi-curator reconciliation:** a designated
**condition-owner curator** retrains and saves the canonical model (its artifact has its own single-writer lock,
§5.1 `/models`); other members curate into their own split/subset files whose labeled rows — tagged with labeler
identity and the stable `molecule_key` (§5.1) — **merge back as an append-only owner-pull at the video boundary**,
joined on `molecule_key`. The owner's retrain then recomputes every row's `weight` from the merged set, and
human-vs-human disagreement on the same molecule surfaces through a §7.4-style per-trace reconcile prompt. An **active-learning** loop **shall** propose the most
informative next traces (surfaced as the non-reordering badge above). A later deep phase (1-D CNN/LSTM on raw
traces, DeepFRET/Deep-LASI-style [Thomsen2020]) **shall** reuse the same label store on the GPU (RTX 4060 floor,
§8).

A label carried from an earlier extraction (§7.1) becomes eligible for training and
evaluation after a human accepts or rejects the current extraction. While review is
pending, its weight is zero and it does not count toward provisional-label decay.
The label history and the molecule's place in the ranked candidates are preserved.

### 7.6 FR-ANNOTATE — Annotation & conditions

Tether **shall** support structured condition fields auto-filled from the filename (validation mandatory), free
tags, and a **fully user-editable per-trace category list (no presets)** scoped per condition (the list travels
with the condition, which may span several projects, §5.1). Assigning a category is **independent of
accept/reject** (§5.1, §7.5): it does not imply acceptance, and accept/reject is a separate logged keystroke. A
condition **shall** be queryable/filterable across its many movies, and a plot **shall** be able to pool one
condition across the projects that hold it (§7.7).

### 7.7 FR-ANALYZE — Analysis & visualization

Tether **shall** provide:

- FRET histograms with error bars / bootstrap CI [König2013] + per-condition overlays, a per-molecule equal-weight
  toggle, computed over the analysis window (rejected traces excluded by default via the toggleable filter, §7.5).
- Donor–acceptor **cross-correlation**: vectorized FFT with principled Pearson normalization, a population curve,
  and a lag-1 magnitude feeding the anticorrelation-event finder.
- The **raw FRET cloud** (apparent E against **time**): a consolidated pre-idealization QC view (KDE +
  highest-density-region percentile contours [Hyndman1996] + alpha-shape + k-vs-RMSE elbow).
- The **successive-frame FRET cloud** (apparent E at frame *i* against apparent E at frame *i* + 1; #710,
  ADR-0105): the pairs of successive frames of each molecule, inside its analysis window and never across a
  masked frame or from one molecule to another, with a fixed-bandwidth Gaussian density, its
  highest-density-region contours [Hyndman1996] and optional k-means centroids. It is the plot of the laboratory's
  FRET_cloud scripts (FRET_cloud scripts, Eduardo Campos Chavez, 2025, unpublished), and Tether reproduces what
  they compute on the smfret-analysis2 test traces to measured limits (`docs/validation.md`). It is a different
  plot from the raw FRET cloud, and neither replaces the other. Its defaults are in §11.2.
- **Real TDP**: a 2-D before/after idealized-state density (fresh idealizations only) [McKinney2006][Hadzic2018];
  dwell distributions with exponential/rate fits and CIs.
- **Rate constants with Dirichlet error bounds** from a model's un-normalized transition count matrix and the frame
  time: each row is a Dirichlet distribution, `k = −ln(1 − p)/dt`, and the bounds are the rates at `p ± √var`; the
  method of the Source Data of [CamposChavez2024], reproduced to the printed digits of its five published outputs
  ([ADR-0092](adr/0092-dirichlet-rate-bounds-from-the-count-matrix.md)).
- A native **plot catalogue** that is every result type `tether.analysis` computes (Appendix C, N3), including a
  native reproduction of the **seven tMAVEN plot types** at parity; any other tMAVEN plot stays reachable via the
  hand-off.

**Analysis sets (diagram G04; [#934](https://github.com/bioedca/tether/issues/934)).** The input of an analysis
**shall** be a version of an *analysis set*: a named selection of molecules from one or more projects, grouped by
condition. One experiment stays one project (ADR-0068): a set is stored by an owning project and refers to the
other projects by stable project and trace ids. A **version** of a set is frozen: the trace ids, the analysis
windows, the correction version of each project (or the mode *apparent E*, §7.2), the molecule filter (§7.11), the
scope (pooled or per movie), and the replicate of each movie. A membership change makes a new version, and an old
version stays readable. The freeze checks that the members are compatible and finds a molecule that comes twice
from two copies of a project. Removing a member never deletes its data, and a membership change stales only that
set's fits and plots, never the calibration (FR-WORKFLOW-6). The editor is
[#935](https://github.com/bioedca/tether/issues/935). Pooling one condition across projects (§7.6) is done through a
set.

**Two replicate levels (maintainer decision 2026-11-14, card C4, option A, with the note that governs).** A movie
**shall** be a technical replicate by default. A *biological replicate* is a group of movies that the user makes,
above the movies, across projects and directories, in an editor made for that
([#945](https://github.com/bioedca/tether/issues/945)). An analysis **shall** use either technical replicates only
or the nested form (molecules in movies in biological replicates), and each plot **shall** say which.

- **The interval rule.** Error bars and confidence intervals **shall** follow the level that the plot names. With
  technical replicates only, the interval shows technical variation and its label says so. In the nested form the
  biological replicate is the unit of replication. The method and its literature are decided in the ADR of
  [#947](https://github.com/bioedca/tether/issues/947).
- **The figure footer.** Each plot **shall** have a default footer that is ready for publication
  ([#946](https://github.com/bioedca/tether/issues/946)): the mode (apparent E, or corrected E with its correction
  version); the replicate level, with the counts of biological replicates, movies and molecules; what the error bars
  show and the method; the model family and K when a fit is drawn, with "no parity evidence" where it applies
  (§7.4); the analysis set and its version; and the Tether version. The user can edit the footer or turn it off.

**Result snapshots ([#943](https://github.com/bioedca/tether/issues/943)).** Saving a result **shall** write a
versioned *result snapshot* with its lineage to the exact analysis-set version and the active fit (§7.4). A later
change makes a new snapshot; a historical result keeps the inputs that it was made from.

**FR-PLOT — Composed and exportable plots ([#378](https://github.com/bioedca/tether/issues/378)).** Tether **shall**
let a user compose one plot from parts of one or more projects, save the composition, open it again and export it,
from the application and from the command line:

- **The composition unit is a series.** A series is a named selection of molecules: a version of an analysis set
  (above), or one condition group inside a version. In each project that it reads, a series names its molecules
  through the one selection argument of the population functions (`MoleculeSelection`,
  [ADR-0109](adr/0109-one-selection-argument-and-one-return-shape-on-the-population-functions.md)). One-click presets
  make a series for each condition, each movie or each source file of a selection. The ADR of
  [#373](https://github.com/bioedca/tether/issues/373) records the composition unit, the renderer and the
  staleness policy of the plot builder.
- **A plot is a layer list.** Each series has its own label and its own molecule count N. The user adds, renames,
  hides and removes a series without a change to the other series or to the project data. Where an overlay has no
  meaning (the 2-D densities, the TDP and the raw FRET cloud), the series are drawn as small multiples. Two series
  whose grids differ (bin edges, value range or frame time) are refused with the reason and never resampled
  ([#371](https://github.com/bioedca/tether/issues/371)).
- **Every lever that changes a reported number is reachable.** Each series carries the selection levers of the
  population functions (rejected molecules, stale idealizations, per-molecule equal weight), and each plot carries
  the parameters of its plot type (for example the dwell model and its interval level, or the state count of the
  kinetics model). Stale idealizations are excluded by default, with a visible count of the excluded molecules and
  an opt-out that the export records ([#375](https://github.com/bioedca/tether/issues/375)). The frame time comes
  from `/movies.frame_time` of the selected movies; a series that mixes frame times is refused, and a series with
  no frame time is drawn on a frame-index axis that says so ([#376](https://github.com/bioedca/tether/issues/376)).
- **One renderer.** The preview and the export use the same renderer, so the exported figure is the figure that the
  user saw ([#373](https://github.com/bioedca/tether/issues/373), [#374](https://github.com/bioedca/tether/issues/374)).
  On the screen, the background and the text take the colors of the window theme, and the exported figure does not
  ([ADR-0174](adr/0174-the-analyze-preview-is-drawn-in-the-colors-of-the-window-theme-and-an-export-is-not.md)).
- **Save and open again.** A composition saves as a file that names the plot type, the series with their analysis-set
  versions, the parameters and the styling, and holds no data. Opening it gives the same layer list.
- **Export.** A composed plot exports as one figure with all its series (§7.9).
- **The command line.** A **`tether plot` subcommand ships** (maintainer decision 2026-11-10, #622 question D6). It
  renders a saved composition to PDF, SVG or PNG through the same export call as the application, with no display
  and no GUI module imported, under the same staleness and frame-time rules. It can render one composition for
  projects other than the ones that the composition names
  ([#659](https://github.com/bioedca/tether/issues/659)).

The milestone *M17 - Analysis & plot composition* carries this requirement; §9.3 has its bar and §9.6 carries it
until the bar is met.

**Related changes of this section.** [#368](https://github.com/bioedca/tether/issues/368) amended non-goal N3 and the
plot-catalogue sentences of this section and §7.9; [#378](https://github.com/bioedca/tether/issues/378) added
FR-PLOT above, and did not change the catalogue. A version of an analysis set is the data input of a composed plot
([#373](https://github.com/bioedca/tether/issues/373)).

### 7.8 FR-LEGACY — Legacy import & Deep-LASI re-analysis

Tether **shall** import Deep-LASI projects and tMAVEN SMD. The importer rebuilds a round-trip project from a Deep-LASI
`.mat` export paired to its movie, with an optional `.tdat` supplying coordinates and correction factors (the
re-analysis workflow below); it imports a coordinate-less SMD or `.txt` as an analysis-only project.

A **raw `.txt`-sourced tMAVEN SMD imported standalone** (no `.tdat`, no `.mat`, possibly no movie — e.g. the M6
281-molecule parity fixture) carries neither coordinates nor patches, so it **shall** be accepted as an explicit
**analysis-only project**: idealization, histograms, TDP, and kinetics are fully usable (exactly what M6 parity
needs), but the trace↔movie round-trip browser (§7.3) and patch-dependent movie-less curation are **disabled**, a
one-time banner announces *"coordinates and patches absent; movie round-trip and spot/overlap views unavailable,"*
and every molecule is tagged `round-trip-unavailable` in provenance. This degraded branch is distinct from the
Deep-LASI-bundle re-analysis path below, which re-imports with coordinates intact.

The **Deep-LASI re-analysis** workflow **shall** let a user re-analyze existing Deep-LASI work inside Tether by
handing over an acquisition's files and pairing them to the movie, recovering coordinates and the curated subset
**without re-extraction**:

- **Intake.** One acquisition = { raw movie `.tif`, Deep-LASI `.tdat` } plus any of { `.mat` export, `.txt`,
  tMAVEN SMD `.hdf5` }. A "New project from Deep-LASI data" wizard auto-detects and pairs the set by filename stem
  and the movie references embedded in the `.tdat` (`LastPath`/source) and `.mat` (`movie_path`/`movie_name`); the
  user confirms the proposed pairing.
- **Coordinate sources.** Two files carry per-molecule pixel coordinates: the `.tdat` (`ParticlesColocalized`,
  via the `TIRFdata` OOP decode) and the `.mat` export (the `fret_pairs` field, N×4 donor/acceptor pixel pairs).
  The `.txt` and the tMAVEN SMD carry intensities/metadata only. **Full round-trip re-analysis therefore requires
  the `.tdat` *or* the `.mat`** (native re-extraction, seeded by either's coordinates, remains optional).
- **Pairing key.** All Deep-LASI exports preserve molecule order, so the primary key is the molecule index across
  `.tdat ↔ .mat ↔ .txt ↔ SMD`. Because the SMD/`.txt` carry no coordinates, a curated SMD trace is mapped back to
  its movie pixel by exact intensity-trace matching (the SMD `raw` series equals the `.txt`/`.mat` corrected
  columns) as a robust cross-check on the index. The selected set comes from the SMD (tMAVEN curation) and/or the
  `.mat` `select` flags (Deep-LASI curation); the raw extracted set is the full `.tdat`/`.mat` molecule list.
- **Reconstructed project.** Tether writes a provenance store with coordinates + patches, raw + corrected +
  background traces, correction factors remapped per Appendix B (`b` → α, `g` → γ, δ = 0), bleach frames + analysis
  window, Deep-LASI categories/NN/HMM states (written to `/labels` with `source = deeplasi-provisional` and a
  decaying weight per §7.5, plus seeds for the editable category list), and the
  curated selection — every molecule linked to the movie (`movie_id` + sha256 + sub-pixel xy). The user can
  immediately browse / curate / idealize with the round-trip live.

The importer **shall** apply the correction-factor remap of Appendix B: Deep-LASI `β` (donor leakage) → Tether α
(applied additively); Deep-LASI `α` (direct excitation) → Tether δ (inert/0); Deep-LASI `γ` → Tether γ.
Misattributing β would silently drop a real leakage correction and shift every imported E.

### 7.9 FR-EXPORT — Interoperability & exports

Tether **shall** export: CSV and Deep-LASI-style `.txt` per-molecule/per-condition tables; a **subset `.tether`**
(movie-less; embeds patches/coordinates/corrected traces/idealization/provenance, raw optional); SMD-HDF5 for
tMAVEN hand-off [Greenfeld2015]; and every plot as vector PDF/SVG + PNG. Every plot of the native catalogue exports
this way, the seven tMAVEN plot types among them (Appendix C, N3); all exports are stamped with provenance and
parameters.

An export of figures and tables **shall** also write a result snapshot (§7.7) and the plot recipe with its
provenance, so that an exported figure traces back to its analysis-set version and its active fit. An exported
figure carries the footer of §7.7, and the file with the numbers behind it always holds the full footer text, also
when the footer is turned off in the figure ([#661](https://github.com/bioedca/tether/issues/661),
[#946](https://github.com/bioedca/tether/issues/946)). Every exported figure and table names its mode (§7.2).

A **composed plot** (FR-PLOT, §7.7) **shall** export as one figure that holds all its series, in the same formats
as every plot (vector PDF/SVG + PNG) and through the same export call. The provenance of the figure records the
parameters of each series separately, and the export records an opt-out from the staleness default
([#377](https://github.com/bioedca/tether/issues/377), [#371](https://github.com/bioedca/tether/issues/371)). The
`tether plot` command (§7.7) writes the same figure and the same provenance as the application.

### 7.10 FR-CONCURRENCY — File lifecycle on shared storage

Tether **shall** enforce single-writer access to an experiment file via `<file>.lock` (host/user/PID/timestamp), a
read-only banner for non-owners, a steal-lock override (typed confirmation), and stale-lock recovery via a
**wall-clock staleness timeout** (default ≈ 30 min) rather than cross-machine PID-liveness, so multiple lab members
on OneDrive/network shares do not corrupt a project; the intended posture is **one owner at a time** and Tether
**detects and surfaces OneDrive conflict-copies** (§5.4). A **read-only (non-owner) member shall still be able to
browse and curate into their own split/subset `.tether`** (their own provenance-tagged `/labels`, each row keyed by
the stable `molecule_key`, §5.1) that **merges back as an append-only owner-pull joined on `molecule_key`** (the
owner's retrain recomputes weights from the merged set; conflicting human labels on the same molecule surface via a
§7.4-style reconcile prompt — §7.5) — curation is the central daily workflow and must not be blocked while a file
is locked. Curation **may** therefore be split across multiple files. The portable per-condition model artifact has its own single-writer lock and a
designated owner-curator (§5.1 `/models`, §7.5). The cached Zarr pyramid is local-only and never synced.

### 7.11 FR-BATCH — Headless core & batch runner

Every module **shall** be usable without the GUI, proven per milestone (a CLI movie→`.tether` extract at M1; a
headless reproduction of the MVP histogram at M2). The overnight **batch runner shall** isolate each movie
(continue-on-error), checkpoint **per stage** (extract / correct / idealize — so a resume re-runs only the failed
stage), and emit a structured log + end-of-run summary that enumerates every movie's status and names any failures.
Its output follows the project unit of §5.1: the batch runner **shall** be able to write the movies of one experiment
into one project, through the multi-movie append (M12), so that a run does not split an experiment into one file for
each movie.

**Sidecar supervision.** Because idealization runs through the separate long-lived tMAVEN sidecar over IPC (§4.3),
the batch **shall** supervise it: a per-IPC-call **wall-clock timeout + liveness check**; on a hang or crash,
**auto-restart the sidecar up to N times** (default 3); on persistent failure, mark **only that movie's
idealization stage** failed under continue-on-error and proceed with the queue (its extraction + correction remain
checkpointed). If the sidecar environment is **absent or corrupt at startup**, the batch **shall** proceed in an
**idealization-deferred** mode — all movies extracted + corrected, idealization queued for a later run — rather
than aborting. The batch policy (warn-and-flag vs. fail-movie) is set by `tether batch --policy` (`warn` or `fail`)
and recorded in `/settings/batch` (§10).

**The parity rule ([#892](https://github.com/bioedca/tether/issues/892)).** Each action of the application **shall**
have a command-line route and a recipe step. The application calls only Qt-free *service commands*; each command
takes a request that has a text form, and the command line and a recipe file send the same requests
(`tether run`, [#899](https://github.com/bioedca/tether/issues/899)). The application can save what the user did as
a recipe. A test **shall** fail when a service command has no command-line route, and the same recipe run from the
application and from the command line **shall** give equal stores
([#900](https://github.com/bioedca/tether/issues/900)). `tether status`
([#896](https://github.com/bioedca/tether/issues/896)) prints the readiness of each stage of a project as text or
JSON, from the same function that the application reads to resume (FR-WORKFLOW-3). **The one exception is the
publication of a deposit**, which is never a recipe step (below).

- **A step that needs a person (maintainer decision 2026-11-14, card B1, option C;
  [#894](https://github.com/bioedca/tether/issues/894)).** At a step that needs approval, a batch run **shall** stop
  with a special exit code, and a command then approves the step; or the recipe names a policy for the step, and the
  store records "approved by policy" with the policy. The run stops if the recipe has no policy for the step. The
  ADR of #894 fixes the exit code and says how the present settings-profile policies (the over-gate registration of
  §7.1, warn-and-flag vs. fail-movie above) map onto it.
- **The molecule filter (card B2, option B).** Curation is not such a step. The recipe names the molecule filter;
  the default is *all molecules that are not rejected*; each result records the filter. A recipe never applies
  ranker proposals as labels (§7.5).
- **Reports (card B4, option A).** Each review page **shall** have a report: one JSON file with its numbers and PNG
  images of the same views, made by the same code for the application and the command line. A report is the
  evidence of an approval.
- **Publication (card B3, option A).** `tether deposit publish` is a separate command that needs the deposit id. A
  recipe can make and upload a draft deposit, but it can never publish (FR-DEPOSIT-6).

### 7.12 FR-UPDATE — In-app update

Introduced by **[ADR-0060](adr/0060-in-app-update-mechanism-and-integrity-model.md)**. In scope for 1.0; the
sequence that delivers it is carried by the GitHub milestone that owns it, not by this document (§9).
The check half exists: the opt-in release query and notice of
[#248](https://github.com/bioedca/tether/issues/248), which downloads nothing and makes no channel decision. So does
the verifier of [#333](https://github.com/bioedca/tether/issues/333) (`tether.gui.update_verify`), which makes the
channel decision below, and the hand-off of [#331](https://github.com/bioedca/tether/issues/331)
(`tether.gui.update_handoff`, [ADR-0141](adr/0141-the-update-helper-moves-the-install-aside-and-puts-it-back-on-failure.md)),
which accepts only the verifier's result. The download and the **Install update** action of
[#1379](https://github.com/bioedca/tether/issues/1379) (`tether.gui.update_download`, `tether.gui.update_notice`)
join the four: the download, the verification and the hand-off run in that order and only in that order, the first two
off the GUI thread, and only after the user pressed Install on the notice of a copy that can hand off.

The download **shall** request only `https://github.com/bioedca/tether/releases/download/v<MAJOR.MINOR.PATCH>/<installer>`,
built from the parsed version and the platform's installer name, never from a URL in an API answer, and **shall** follow
a redirect only to `github.com` or GitHub's release-asset host `release-assets.githubusercontent.com` (where GitHub
answers that URL, measured 2026-11-25), over HTTPS on the default port. It writes into a private folder and removes the
file whatever the outcome.

The hand-off **shall** start the OS installer only after the user chose to install, and only with the file that was
verified, re-hashed from a private copy immediately before it runs. It **shall** move the existing install aside before
the installer runs, check afterwards that every launcher and shortcut of the launch surface starts the new version,
and put the previous copy back when the installer fails, is stopped, or the check fails.

The installed application **shall** be able to detect a newer **stable** release, download the installer for the
running platform, **verify it against the GitHub build-provenance attestation**, and hand off to the OS installer.
It **shall not** apply an in-place environment update and **shall not** update silently. Prereleases **shall never**
be offered: a prerelease is not a supported target and this mechanism provides no way back, so moving a user onto one
could be undone only by a manual reinstall. "Stable" **shall** be derived from the source tag in the verified
**certificate** (`verificationResult.signature.certificate`), never from the releases API's `prerelease` flag and
never from the attestation *statement* — an attacker who controls the release query controls that flag too, and the
statement's predicate is controlled by the originating workflow. That ref **shall** be required to match
`refs/tags/vMAJOR.MINOR.PATCH` exactly — an allowlist, not a prerelease denylist, since a denylist still admits
`refs/heads/main` or a four-component `v1.0.0.0`; this is the form §12.7 specifies for a release tag. `release.yml`
applies the same grammar on publish, and the client is stricter only in additionally excluding the prerelease
component that grammar admits. The version parsed from that ref **shall**
equal the version used for the strictly-newer comparison, so the two cannot diverge. An offered release **shall**
additionally be **strictly newer than the installed version**, compared on the client, since the same attacker can
otherwise replay a genuine, genuinely-attested *older* installer, which every signature-style check passes.

**The verification is the entire trust boundary.** 1.0 installers carry no OS code signature
([ADR-0059](adr/0059-ship-v1-unsigned-with-provenance-as-the-integrity-anchor.md)), so nothing stands behind this
check. A SHA-256 match against the published manifest is **necessary but not sufficient** — an attacker who can
serve a tampered asset can serve a matching manifest — so the attestation, which binds the artifact to a workflow,
repository and commit, is what is verified. The update **shall not** proceed unless verification succeeds, and there
**shall be no** "install anyway" affordance — not behind a confirmation, not behind a setting.

How the refusal surfaces depends on *why*: verification that **ran and failed** is reported to the user;
verification that **could not run** (no network, blocked proxy, rate-limited) is a **silent no-op** — no dialog, no
error — because an air-gapped machine must not be able to tell the feature exists.

That distinction is only implementable because **Tether performs every network fetch itself** — the release list,
the attestation bundle, and the Sigstore trusted root — and then runs the verifier **fully offline** against them
(ADR-0060). A network failure is therefore always Tether's own, and any verifier failure is always a real
verification failure; the verifier could not tell the two apart on its own, since it collapses every outcome to one
exit code. A failure that still cannot be classified **shall** be treated as *ran and failed* — refusing loudly when
unsure is the safe error.

**This is the first of the two sanctioned exceptions to "no outbound network"** in `v1.0.0`; the user-started
deposit upload of FR-DEPOSIT (§7.14) is the second, with its own bounds (FR-DEPOSIT-7). Without the user's consent the application makes none — the promise
lives on the published privacy policy (`docs/privacy.md`), not in this document, and the sole `socket` call in
`src/tether/` is `gethostname()` in `project/lock.py`, which sends nothing. The exception is
bounded: the requests go to **four** endpoints and no others — the GitHub **releases** and **attestations** APIs,
the **release download** (`github.com`, redirected to `release-assets.githubusercontent.com`), and the **Sigstore TUF**
trusted-root service (which `gh attestation trusted-root` reaches at
`tuf-repo-cdn.sigstore.dev` and at GitHub's `tuf-repo.github.com`) — all unauthenticated and all public. Each destination necessarily
observes the machine's **source IP address** and a **user-agent**, and the disclosure **shall** say so for all four
rather than claiming "no identifier"; what Tether adds beyond that is nothing — no account, no installation id, no
usage data, **no telemetry**. All four endpoints **shall** be named in the privacy disclosure and in the
administrator documentation: a site that allow-lists only the GitHub endpoints silently disables verification, which
is correct behaviour but an operational trap if undocumented. They are made **only
after** an explicit first-run consent prompt is answered, so a machine that is never asked never asks; and an
air-gapped machine **shall** see no error, no dialog and no startup delay. The consent answer **shall** survive an
update — a flag that resets on upgrade would silently re-enable checking for a user who declined — and a site
administrator **shall** have a documented way to disable the mechanism permanently. `docs/privacy.md` is amended in
the PR that adds the request, never before and never after.

An update **shall not** orphan the installed launch surface — the prefix shims, the Windows Start Menu entry, the
Linux `.desktop` ([ADR-0051](adr/0051-installed-app-launch-surface.md)).

### 7.13 FR-WORKFLOW — Application workflow, jobs and staleness

Introduced by the maintainer's workflow design of 2026-11-14 (tracking issue
[#890](https://github.com/bioedca/tether/issues/890)). The diagrams are committed under `docs/design/` (diagrams 01
and G02 to G06); a requirement here that cites a diagram block names it as the diagram does. The design is a future
state: §9.6 lists each requirement that the code does not meet yet. The whole workflow is driven from the
application and has full command-line and batch parity (§7.11).

- **FR-WORKFLOW-1 — Four sections.** The application **shall** have four sections: **Prepare** (import, mapping and
  extraction; G02), **Curate and correct** (curation and the correction states of §7.2; G03), **Analyze** (analysis
  sets, model scan and results; G04) and **Deposit** (G06). New movies follow Prepare → Curate and correct →
  Analyze → Deposit. Imported traces (§7.8) enter *Curate and correct*; verified corrected traces enter corrected
  review. The deposit is optional: a result snapshot (§7.7) is a valid end point
  ([#897](https://github.com/bioedca/tether/issues/897)).
- **FR-WORKFLOW-2 — Guided mode and direct navigation.** The application **shall** offer a guided mode, which takes
  a new user through the steps in order, and direct navigation to any section. Compatibility and dependency checks
  govern the re-entry to any section ([#897](https://github.com/bioedca/tether/issues/897)).
- **FR-WORKFLOW-3 — Resume at the saved stage.** Opening a project **shall** return to its saved stage after the
  dependency checks. The readiness of each stage comes from one Qt-free function that `tether status` also prints
  ([#896](https://github.com/bioedca/tether/issues/896), [#628](https://github.com/bioedca/tether/issues/628)).
- **FR-WORKFLOW-4 — A disabled control says what is missing.** A control that is not available **shall** be shown
  disabled with the missing prerequisite named, for example "rates in s⁻¹ need a verified frame interval"
  ([#898](https://github.com/bioedca/tether/issues/898)).
- **FR-WORKFLOW-5 — Background jobs.** Each long step (an extraction, a fit of a model scan, an upload) **shall** run
  as a background job with progress and cancel. A job is checkpointed: completed work is kept, and a retry re-runs
  only the failed items (a failed movie, a failed fit, an incomplete file). A Qt-free job and dependency coordinator
  covers every stage, not only extraction ([#895](https://github.com/bioedca/tether/issues/895); its Qt adapter is
  [#343](https://github.com/bioedca/tether/issues/343)).
- **FR-WORKFLOW-6 — The stale rules.** An edit **shall** make stale exactly the results that depend on it, and a
  stale result **shall** never supply a current result (G05 note 03, G03 notes 03 and 04):
  - a channel-geometry or map edit stales the extraction and every result that descends from it;
  - a factor or calibration-window edit stales the affected corrected data and its descendants;
  - an analysis-window edit stales the dependent fits and plots, and stales γ only if the estimator's inputs changed;
  - a membership edit of an analysis set stales only that set's fits and plots, never the calibration;
  - a new trace generation stales the fits and corrections of the old one (§7.1).

  Historical results keep their original inputs. The dependency graph and the rules are the ADR of
  [#893](https://github.com/bioedca/tether/issues/893); the stored marks are part of #895. All new store data is
  additive (§5, §9.1).
- **FR-WORKFLOW-7 — Service layer and parity.** User-interface components expose the workflow, and application
  services do the work (G05). Every action follows the parity rule of §7.11: one Qt-free service command, one
  command-line route, one recipe step, and one report for a review page
  ([#892](https://github.com/bioedca/tether/issues/892)).
- **FR-WORKFLOW-8 — Import (G02, lane IMPORT).** The Prepare section **shall** import movies, pair the channels and
  assign donor and acceptor, and apply a geometry recipe for each channel (convert, crop, rotate, flip, translate;
  [#910](https://github.com/bioedca/tether/issues/910)). The channel layouts are side by side, top and bottom, free
  crop rectangles ([#908](https://github.com/bioedca/tether/issues/908)), and donor and acceptor in two files
  ([#909](https://github.com/bioedca/tether/issues/909)). A validation gate checks the geometry, the pixels and the
  channel pairing; when it fails, the user repairs the input, chooses another adapter, or supplies the missing
  metadata (frame time, pixel size, channel roles; [#911](https://github.com/bioedca/tether/issues/911)). A lossy
  codec or a pixel representation that is not valid is flagged, because a conversion cannot recover lost
  quantitative information. An immutable source registry records the originals, the derived files and the recipe
  between them ([#912](https://github.com/bioedca/tether/issues/912)). The page is
  [#913](https://github.com/bioedca/tether/issues/913) and the command line is
  [#914](https://github.com/bioedca/tether/issues/914). The input containers are in Appendix A.
- **FR-WORKFLOW-9 — Mapping (G02, lane MAPPING).** A saved map **shall** be reused only when it matches the channel
  geometry and the optics, not on its date alone ([#916](https://github.com/bioedca/tether/issues/916)). A map is
  made from a calibration source: one image, or a daily bead-slide video from which the user chooses frames for a
  maximum projection ([#915](https://github.com/bioedca/tether/issues/915)). Tether detects the calibration spots,
  pairs them and fits the map; the user reviews the overlay and the residuals and accepts the map, with its QC
  recorded, or revises the fit ([#917](https://github.com/bioedca/tether/issues/917); the command line is
  [#918](https://github.com/bioedca/tether/issues/918)). The map file is a separate asset from its calibration source
  and keeps the source ids, the geometry, the transform, the projection settings and the quality record. Standard
  mapping follows Deep-LASI (Appendix E); other registration methods on an advanced tab come after `v1.0.0`
  ([#919](https://github.com/bioedca/tether/issues/919)).
- **FR-WORKFLOW-10 — Extraction (G02, lanes EXTRACTION and PERSISTENCE).** Before the run the user **shall** see the
  detection image and method with a contrast and threshold preview, choose the colocalization rule (§7.1), and set
  the apertures and the background with a view of overlap, edges and a trace preview
  ([#922](https://github.com/bioedca/tether/issues/922)). The run integrates the selected movies by applying the
  map to the source coordinates, as a checkpointed job (FR-WORKFLOW-5), and writes a new trace generation (§7.1).
  The detector modes are wavelet, intensity, bandpass and ZMW intensity (Deep-LASI modes 1, 2, 3 and 5); Deep-LASI's
  mode 4 (local-variance) is not ported, because Deep-LASI itself cannot run it ([#924](https://github.com/bioedca/tether/issues/924), ADR-0143).

**What is in `v1.0.0` (maintainer decision 2026-11-14, card A1, option B).** In `v1.0.0`: the service layer and the
recipe, the channel layouts and the map file, the colocalization rule and the trace generations, the correction
states, analysis sets, model scan with the present families, and result snapshots — FR-WORKFLOW-1 to FR-WORKFLOW-10
and the changes of §7.1, §7.2, §7.4, §7.7, §7.9 and §7.11, except the parts named next. After `v1.0.0`: the vendor
containers of Appendix A, more model families (§7.4), other registration methods (#919) and more detector modes
(#924). The deposit (FR-DEPOSIT) is in `v1.0.0` (maintainer decision 2026-11-27, §7.14). The index of #890 gives
the issue of each part.

### 7.14 FR-DEPOSIT — Data deposit on Zenodo

Introduced by the workflow design of 2026-11-14 (diagram G06; #890). **In `v1.0.0`** (maintainer decision
2026-11-27, card `decide-deposit-scope-v2`): FR-DEPOSIT-1 to -7 and the Deposit section (#956). The user **shall** be
able to deposit the full data package of an analysis on Zenodo from the user's own account, and the publication
boundary is explicit: a retry keeps a draft and never publishes it. N5 (§2.2) still holds: Tether runs no server.

- **FR-DEPOSIT-1 — The package.** The user selects a frozen analysis snapshot (§7.7) and the experiments that take
  part. Tether **shall** collect the full dependency set: the original raw movies, the mapping images or videos as
  separate map files, portable projects, the trace and model data, and the figures, under a portable manifest with
  relative paths, checksums and lineage ([#951](https://github.com/bioedca/tether/issues/951)). A project that holds
  local paths alone is not a complete deposit.
- **FR-DEPOSIT-2 — The package check.** Before an upload Tether **shall** check that all sources are present and
  verified, and that the package fits the limits that Zenodo documents at the time of the check (storage and file
  count per record); the design read 50 GB and 100 files per record on 2026-11-13, and #952 records the source
  instead of freezing a number here. Tether **shall not** divide one package over several records: Zenodo asks its
  users not to divide a data set only to get around its limit (maintainer decision of 2026-12-11). When the package
  does not fit, the check tells the user to give more storage to the one draft with Zenodo's Manage storage, to put
  more than 100 files in one ZIP archive that keeps every source, or, when neither works, to keep the package on the
  computer and ask Zenodo support or use another repository. Raw data **shall** never be left out to fit a limit
  ([#952](https://github.com/bioedca/tether/issues/952)).
- **FR-DEPOSIT-3 — The account secret (card D3, option A).** The user connects a Zenodo account with a personal
  access token, which Tether keeps in the credential store of the operating system; the command line reads the same
  store or the variable `ZENODO_TOKEN`. The secret **shall** never be written to a project, an export, a log or a
  report ([#954](https://github.com/bioedca/tether/issues/954)).
- **FR-DEPOSIT-4 — The metadata record.** The user reviews the authors, title, licence, funding, file access or
  embargo, and related records ([#955](https://github.com/bioedca/tether/issues/955)). A file-access restriction
  does not make the published metadata private.
- **FR-DEPOSIT-5 — Transfer.** Tether **shall** create or resume a draft, bind the deposit id to the manifest,
  upload the pending files and verify the checksum of each completed file. A retry is a file-level reconciliation
  with the server state: verified files are kept and incomplete or failed files are sent again; no byte-offset resume
  is assumed. Cancel, reconnect and retry keep the draft
  ([#953](https://github.com/bioedca/tether/issues/953); the page is
  [#956](https://github.com/bioedca/tether/issues/956), the command line
  [#958](https://github.com/bioedca/tether/issues/958)).
- **FR-DEPOSIT-6 — Publication.** Publication **shall** need an explicit action of the user after a final review
  that shows the exact files and metadata to be published. On the command line it is `tether deposit publish`, a
  separate command that needs the deposit id; it is never a recipe step (§7.11, card B3). After Tether verifies the
  publication, it saves the DOI, the record version and the manifest in the project
  ([#957](https://github.com/bioedca/tether/issues/957)). A later scientific change makes a new snapshot and a new
  record version; the earlier published lineage stays readable.
- **FR-DEPOSIT-7 — Network and tests.** The deposit is the second exception to "no outbound network" (§7.12): its
  requests go to Zenodo only, and only in a deposit that the user starts; nothing is sent in the background.
  `docs/privacy.md` is amended in the pull request that adds the requests
  ([#959](https://github.com/bioedca/tether/issues/959)), and the deposit guide gives the procedure in the
  application first ([#598](https://github.com/bioedca/tether/issues/598)). CI tests the client on recorded
  responses only; before a release the maintainer makes one deposit on the Zenodo sandbox by hand from a checklist,
  and the result is recorded (card D4, option A).

---

## 8. Non-functional requirements

- **NFR-PERF — Performance.** memmap/lazy I/O, Numba kernels [Lam2015], parallelism across molecules and traces; a
  Rust (PyO3) escape hatch only if a single kernel dominates profiling. <!-- NFR-PERF gate is M3 per §12.10; see Targets note below --> **Reference hardware floor:** a laptop with
  16 GB RAM, a spinning **HDD** (not SSD), ~100 GB free, and an NVIDIA RTX 4060 Laptop GPU (8 GB). Two consequences
  are load-bearing: (1) the HDD makes random memmap access and the local Zarr scratch cache performance-critical, so
  extraction and trace I/O **favor sequential/block access**; (2) a ~100-video condition is ≈ 90 GB of raw movies,
  which nearly fills the disk, so movies are expected to live on OneDrive (Files-On-Demand) rather than all hydrated
  locally, and the `.tether` + scratch footprint must stay modest. **Targets (verified from M3 — the trace dock
  whose render+navigate latency is budgeted came at M2, and the overnight extraction+correction+idealization
  envelope was end-to-end only from M3, so M1 had nothing to measure; a light §9 gate, not
  an SLA matrix):** per-trace render+navigate latency budget ≈ 100 ms (to sustain the 1–2 s/trace cadence); a
  ~100-movie condition completes extraction + correction + idealization overnight; a bounded `.tether` size envelope
  per condition.
- **NFR-XPLAT — Cross-platform.** One Python codebase on Windows/Mac/Linux; the base app is CPU-only; GPU is an
  optional add-on for the later deep models.
- **NFR-REPRO — Reproducibility.** Every analysis writes parameters + app version + provenance into the project
  file; the app version is derived from git (release tag / `git describe`) for end-to-end traceability (§12).
- **NFR-VALID — Validation oracles.** (a) Extraction vs Deep-LASI on the UCKOPSB `.tdat`/`.tmap` + movie pair to
  the §9 tolerance; (b) idealization vs a real tMAVEN SMD session — per-trace vbFRET on the small fixtures **and**
  consensus VB-HMM / ebFRET on the committed **≥ 50-molecule** SMD — both to the **§11.2 idealization-parity
  tolerance** (state count / means / Viterbi / ELBO), ratified at M0.5 (§9 M6, NFR-FIXTURES); (c) kinetics vs
  kinSoftChallenge [Götz2022] to the **§11.2 within-spread band** (advisory until the gated-CI slice is acquired,
  §9 M8); (d) the per-condition ranker via **held-out cross-validation** (prequential /
  leave-one-video-out, the precision@k protocol of §7.5); (e) the α/γ estimators via **edge-case unit tests**
  (missing/sparse bleach steps, median-fallback paths, and the **total-failure → apparent-E** path that must never
  apply a NaN factor) derived from Appendix E Stages 16–18 and §10, plus the **conjunctive two-Tether-estimator α
  agreement** (§7.2, §11.2); (f) round-trip integrity and schema-integrity tests under existing conventions,
  with a schema-migration test from the first schema-version step on (§5.4);
  (g) the photobleaching detector's **per-channel first-bleach frames**, reframed by ADR-0026 (§9.5 (g)):
  reference-formula parity with tMAVEN's photobleaching model plus recovery of a synthesized known step within the
  **§11.2 bleach-frame tolerance** — the `.mat` `pacc`/`pdon` field is a constant (60 for every molecule), not ground
  truth (§9 M3 — validating the Bayesian single-step detector).
  **No synthetic-data simulator is shipped** (N2). Oracles (a) and (b) compare against real labeled fixtures, and
  the headline leg of (c) against the kinSoftChallenge benchmark. Oracles (d), (e) and (g) also use synthesized
  known-truth inputs, which N2 allows in tests; §9.5 says what those inputs establish, and §9.6 carries the
  real-data legs that no ADR accepts. Together the seven oracles are **the validation suite**, defined in
  [`docs/validation.md`](validation.md#the-validation-suite) with each oracle's tier, enforcing test, fixture and
  §11.2 tolerance.
- **NFR-FIXTURES — Test fixtures.** Because the lab holds redistribution rights, a small cropped UCKOPSB movie
  slice + a few molecules are committed for unit/CI; a **redistributable ≥ 50-molecule curated SMD**
  (`example-data/tmaven-model/model-source-smd-281mol.hdf5` — the 281-molecule population that
  `tmaven-model/model.hdf5` was idealized from) is committed as the population-model (consensus VB-HMM / ebFRET)
  parity fixture (§9 M6, Appendix D); the full ≈0.9 GB movie + kinSoftChallenge live in a large local/LFS/gated-CI
  tier.
- **NFR-PKG — Packaging/CI.** 3-OS GitHub Actions build + test; constructor installers that bundle the trimmed,
  pinned sidecar, **unsigned**, with the SHA-256 manifests and the build-provenance attestation as the
  integrity anchor (ADR-0059); Zensical documentation (ADR-0161). CI design (small committed fixtures in default CI; the large LFS/gated tier in a manual/gated workflow — NFR-FIXTURES) and the release pipeline are governed by §12.
- **NFR-HEADLESS — Headless-first.** The GUI is a thin layer over a fully scriptable core (FR-BATCH).
- **NFR-GOVERNANCE — Version control & supply chain.** Solo-developer GitHub Flow with CI-as-merge-gate: `main` is
  always releasable and branch-protected (green required CI + a self-review checklist on every PR; squash-merge,
  linear history, delete-branch-on-merge), scaling later to required human reviews/CODEOWNERS if contributors join.
  Conventional Commits; SSH-signed, verified commits authored as `bioedca@u.northwestern.edu`; 2FA enforced.
  Supply-chain hardening = CodeQL + secret scanning + push protection + Dependabot (pip + github-actions;
  Dependabot's conda ecosystem covers `environment.yml` version updates but **not** `conda-lock.yml` lock files);
  the `conda-lock` base, sidecar, and deep stacks (§4.1/§4.3) follow the pin-and-hold deliberate-bump policy plus a scheduled
  `pip-audit`/`safety` vulnerability job. A CI **schema-guard** gate enforces the additive-only HDF5 schema freeze
  (§5, §9 M0). Full protocol in §12.

---

## 9. Acceptance philosophy & criteria

This section says what "done" means for Tether and holds the acceptance bars, gates, fixture policy and validation
suite that every milestone draws on. It deliberately holds **no dated milestone table and no ordering**.

**What "done" means.** A capability is done when its acceptance bar (§9.3) is met and the evidence that bar names is
bound to a commit on `main`: a passing test on the required matrix, a frozen artifact, or a recorded run. Each
milestone ships a runnable, tested app, a scripted pass/fail checklist and sample data, never a partial layer. Passing
tests verify an implementation; they do not by themselves validate a scientific claim, which is why the bars below
name their oracles, tolerances and evidence (§9.5, §11.2).

**Where the sequence lives.** GitHub milestones and their issues are the roadmap of record (§12.5);
[`docs/roadmap.md`](roadmap.md) is the public summary of them. This section names no milestone order and no release
date, because a dated table here would be a second copy of the roadmap that goes stale. The table it replaces did:
it stopped at M9 and declared "SemVer 1.0.0 cut here" while the repository moved the tag to a later milestone.

**How a milestone closes.** A milestone's description names the §9 rows it discharges and the evidence each needs.
It closes when every named row has that evidence bound to a commit on `main`, not on a date and not merely when its
issues happen to be closed. A criterion that a closed milestone did not meet is carried onto an open issue and
listed in §9.6; the criterion is never retracted and the closed milestone is never reopened.

### 9.1 Load-bearing invariants

These hold across every milestone and are never regressed. They are harvested from the retired planning ledger's
§1.3 and corrected where it had gone stale (it said two conda-lock stacks; there are three).

1. **The schema is additive-only after M0.** `schema-guard` enforces it; a structural change needs an ADR and a
   version bump ([ADR-0005](adr/0005-m0-schema-freeze.md), §5).
2. **`main` is always green and releasable.** Never advance or summarize over a red or pending check (§12.3).
3. **A missing factor never makes E NaN.** A missing α or γ routes the molecule to apparent E, and a total correction
   failure falls to apparent E with a banner; the gate is applied *before* the median, so no factor is ever
   computed from too few traces, and a NaN factor is never applied; a withheld factor is stored as the NaN sentinel
   (§7.2, [glossary](glossary.md), [ADR-0003](adr/0003-apparent-e-never-nan.md); the ADR's title refers to the
   factors). A frame with zero total intensity is still NaN in apparent E, because the ratio is not defined there.
4. **Provenance travels with every datum** — coordinates, corrections, app version, parameters. The trace↔movie
   round-trip is a data-model property, recovered by exact intensity matching on any tMAVEN return leg
   ([ADR-0001](adr/0001-provenance-first-data-model.md),
   [ADR-0025](adr/0025-tmaven-handoff-and-return-leg-reconcile.md)).
5. **Three conda-lock stacks stay isolated and are never merged**: the base `conda-lock.yml` (PySide6, current
   NumPy), the sidecar `sidecar/conda-lock.yml` (PyQt5, `numpy<2`, the trimmed tMAVEN dependencies) and the
   optional deep `deep/conda-lock.yml` (the torch stack, added at M8 by
   [ADR-0047](adr/0047-deep-model-optional-stack-and-dataset.md)). Each follows pin-and-hold
   ([ADR-0004](adr/0004-pin-and-hold-dual-lock-isolation.md), §4.1, §4.3).
6. **Parity is statistical, not bit-exact.** tMAVEN self-reseeds, so parity asserts against the M0.5-frozen
   tolerance (§9.2), never against one run ([ADR-0007](adr/0007-parity-is-statistical.md)).
7. **Every external-interface behaviour and every scientific fact is checked against an authoritative source
   before it is encoded.** The routing (which source answers which kind of question, and what to record) is
   `AGENTS.md` "Evidence and tool routing"; the ledger's older wording named specific tools.
8. **Never fabricate reference data.** Source defensible public data with provenance and a locking test, **or
   withhold**: when the data an oracle needs does not exist or cannot be read, that leg is recorded as deferred,
   with the gap named, rather than gated against a fabricated, stub or reverse-engineered value; and a frozen
   tolerance is never widened to fit an implementation. The legs withheld under this rule today are marked in §9.3
   and carried in §9.6.

### 9.2 Hard gates

Later work may not sign off against a gate that is not in force. Each names its evidence.

- **Schema freeze.** The M0 golden manifest `schema/schema_frozen.json` is the frozen structure; the required
  `schema-guard` check runs `scripts/dump_schema.py --check` on every pull request and push to `main`. Additive
  changes pass; removals, renames, dtype changes, reordering and a decremented `schema_version` fail (ADR-0005).
- **Idealization-parity tolerance.** Frozen at M0.5 (2026-06-26) in `schema/parity_tolerance.json` at
  `$.tolerance`, from the measured cross-seed spread (§11.2,
  [ADR-0009](adr/0009-parity-metrics-and-freeze.md)). It applies to per-trace vbFRET and consensus VB-HMM;
  **ebFRET is frozen separately** at `$.tolerance_by_method.ebhmm`
  ([ADR-0043](adr/0043-per-method-parity-tolerance.md)). Every parity criterion asserts against this file and
  never recomputes it; the live check is the required `sidecar / parity` job. The default row, first measured on
  tMAVEN `71cfa1af` under CPython 3.9.23, was re-measured on 2026-11-15 on the pinned `10f4230b` under CPython
  3.12.13 that the sidecar ships, and every bound stayed; the ebFRET block was measured on that build from the
  start. The transition-matrix term of consensus VB-HMM and ebFRET is frozen apart from the four-bound rows, at
  `$.transition_matrix` ([ADR-0110](adr/0110-idealization-parity-gaps-per-trace-transition-matrix-refreeze-and-bound-lock.md)).
  A **loosened** bound fails CI: `tests/test_parity.py` holds a copy of every frozen bound outside the file, so a
  re-freeze edits both copies in one reviewed pull request (`docs/validation.md` §(b)).
- **Sidecar mechanism — resolved.** Headless `maven_class` in the isolated sidecar environment is the mechanism.
  The pre-committed escalation to a prebuilt sidecar over a stable IPC was never needed and never built
  ([ADR-0006](adr/0006-sidecar-ipc-escalation.md)). What remains a gate is the isolation itself (§9.1 item 5).
- **Extraction tolerance (reframed — [ADR-0022](adr/0022-m1-acceptance-reframe-and-close.md)).** Against the
  Deep-LASI export of the UCKOPSB pair: matched-molecule recall ≥ 0.95 within **2 px**; the **donor-channel**
  per-molecule intensity Pearson median ≥ 0.95, with the acceptor Pearson reported and never gated; and
  registration RMS ≤ 0.5 px when the map is fit natively. The constants are `RECALL_THRESHOLD`, `MATCH_TOL_PX`,
  `PEARSON_THRESHOLD` and `RMS_THRESHOLD_PX` in `src/tether/project/oracle.py`. **Superseded:** the original M1
  bars (recall ≥ 95% within 1 px; per-frame intensity Pearson r ≥ 0.99 on both channels) were recorded as unmet
  (recall at 1 px was 0.928) and formally abandoned by ADR-0022, which closed M1 on the gate above.

### 9.3 Per-area acceptance bars

One row per capability rather than per milestone, so a row outlives the milestone that first carried it. The bars
are the accepted milestone criteria, regrouped; two rows (*Multi-movie project*, *Performance*) state from §5 and §8
a capability a milestone delivered without a criterion of its own. The *First carried by* column is what §9.7 maps
back from. A bar marked *not yet met* is listed in §9.6 with the open issue carrying it.

| Area | Acceptance bar | First carried by |
|---|---|---|
| **Foundation & governance** (§12) | CI green on 3 OSes; branch protection rejects a PR with red CI; a signed/verified commit lands on `main`; the CI schema-guard fails a deliberately structure-breaking schema change (§9.2). | M0 |
| **Project store & schema** (§5) | A `.tether` skeleton is created and re-opened with its version stamp; the frozen schema includes the `molecule_key` (on `/molecules` and `/labels`), the label-provenance, condition-key, and metadata-only movie-signature fields. | M0 |
| **Movie I/O & viewer** (Appendix A) | A big-endian 512×512×1700 TIFF opens and displays in napari; the filename parser round-trips a known condition string. | M0 |
| **Native extraction** (FR-EXTRACT, Appendix E) | Extraction vs Deep-LASI on the UCKOPSB pair meets the §9.2 extraction tolerance **(reframed — ADR-0022)**; the `TIRFdata` decode recovers coordinates + α/β/γ (Appendix B); native registration RMS residual ≤ 0.5 px vs the `.tmap`; the CLI produces a valid `.tether` headlessly. (M0.5's ≥ 95% recall leg was homed at M1 by [ADR-0011](adr/0011-home-extraction-recall-at-m1.md) and is the recall term of the reframed gate.) | M0.5(b), M1 |
| **Extraction from the application** (FR-EXTRACT-UI, G6) | A fresh acquisition goes movie → `.tether` with no terminal (G6, §7.1). The evidence is a recorded run in which an operator with no terminal open makes a valid `.tether` from a raw movie and then appends a second movie to it, plus committed `pytest-qt` coverage of the extraction section, green headless on the required matrix (*not yet met*, §9.6). | M15 |
| **Idealization & sidecar** (FR-IDEALIZE) | A headless vbFRET idealization reproduces tMAVEN's states on a known SMD within the frozen §11.2 idealization-parity tolerance (state count / means / Viterbi path / ELBO), and that §11.2 row is frozen with the measured numbers before any later parity sign-off (§9.2; the default row was re-frozen on the pinned tMAVEN build with every bound unchanged, ADR-0110); one-click vbFRET matches standalone tMAVEN within that tolerance (*not yet met* per trace: tMAVEN's per-trace step runs headless, but it does not reproduce across seeds on the pinned build, so no per-trace row is frozen and no test asserts one, §9.6); consensus VB-HMM and ebFRET reproduce standalone tMAVEN on the ≥ 50-molecule SMD within it (state levels + transition matrix + ELBO; the transition matrix against its own frozen ceiling, `$.transition_matrix`, ADR-0110); the exported SMD opens in tMAVEN's own loader. The **standalone-tMAVEN GUI** leg — the exported SMD opens in the standalone GUI with coordinate metadata intact, and the guided setup runs clean on ≥ 2 OSes (Windows + macOS/Linux) — was **(leg deferred — [ADR-0010](adr/0010-defer-cross-os-gui-handoff.md))** to M9 acceptance and is met: it passed on Windows 11 and Ubuntu on WSL2 on the locked sidecar environment ([cross-OS record](maintainers/standalone-tmaven-cross-os-record.md), #543). | M0.5(a), M2, M6 |
| **Round-trip browser & curation** (FR-ROUNDTRIP) | Select-trace→camera-jump and click-spot→trace both work across ≥ 2 movies (met in the application: #1328); every accept/reject writes a `/labels` row; headless: the MVP histogram reproduces from the API. | M2 |
| **Multi-movie project** (§5) | One `.tether` holds many movies, as the M2 multi-movie round-trip browser assumes: a second movie appends into an existing project under its writer lock (met: #1119). | M2 |
| **File lifecycle** (FR-CONCURRENCY) | The single-writer lock (wall-clock stale-timeout) prevents a second writer, steal-lock recovers, and a cross-machine lock / stale / steal case is exercised. | M2 |
| **Corrections** (FR-CORRECT, Appendix B) | A pure-FRET dataset with no donor-only sample and < `min_qualifying_traces` valid factors **falls to apparent E with a banner, never computes a factor from too few traces and never applies a NaN factor** (a withheld factor is stored as the NaN sentinel, [glossary](glossary.md)); changing a correction flags only the affected molecules' dependent idealizations STALE and excludes them from TDP (a γ-median shift re-stales fallback molecules only, an α-median shift the whole cohort, §5.1). Per-channel first-bleach detection **(reframed — [ADR-0026](adr/0026-photobleach-detection-and-window-default.md))**: reference-formula parity with tMAVEN's photobleaching model plus recovery of a synthesized known step within the §11.2 ±2-frame tolerance — the `.mat` `pacc`/`pdon` field is a constant (60 for every molecule), not ground truth. The **conjunctive §11.2 leakage-α validation band** (Tether's donor-only α vs its own post-acceptor-bleach-tail α, matched gates, same FRET dataset: relative-median difference ≤ 20% **and** both medians ∈ 0.05–0.2, §7.2) is a `workstation` check on the lab's Cy3-only donor-only acquisition against the pooled tail α of the FRET series it calibrates ([ADR-0133](adr/0133-the-leakage-band-runs-on-the-donor-only-sample-and-the-gamma-leg-stays-withheld.md)); it is met: the run of 2026-11-19 recorded a donor-only α of 0.120 (89 of 91 molecules) against a pooled tail α of 0.101 (260 of 971), a relative difference of 17.0 %. Withheld under §9.1 item 8: **γ agreement with the Deep-LASI median within the §11.2 γ-agreement tolerance** (default ±10%) on a shared frame set derived from Deep-LASI's own per-frame classification (estimator-isolated; the §11.2 level windows) plus a looser end-to-end CI-overlap check — no available Deep-LASI file holds Deep-LASI's per-molecule γ or its per-frame classification ([ADR-0028](adr/0028-gamma-acceptor-bleach-step-estimator.md), [ADR-0133](adr/0133-the-leakage-band-runs-on-the-donor-only-sample-and-the-gamma-leg-stays-withheld.md)); *not yet met* and carried in §9.6. Corrections are a first-class surface of the application (*not yet met*, §9.6). | M3 |
| **Batch runner** (FR-BATCH) | The batch runner **(i)** isolates a deliberately corrupt movie (continue-on-error) while the rest complete, **(ii)** resumes after a killed movie via per-stage checkpoint, and **(iii)** emits an end-of-run summary naming the failed movie — exercising sidecar timeout/restart. | M3 |
| **Performance** (NFR-PERF) | The §8 targets — per-trace render+navigate ≈ 100 ms; a ~100-movie condition completes extraction + correction + idealization overnight; a bounded `.tether` size per condition — verified as a light gate over slice-scaled envelopes, not an SLA matrix ([ADR-0032](adr/0032-nfr-perf-budget-verification.md)). | M3 |
| **Annotation & conditions** (FR-ANNOTATE) | A condition aggregates molecules across ≥ 2 files; category edits persist (met from the application: #1271); provisional `condition_id` values are confirmed or corrected via the validation UI; a mis-parsed `condition_id` re-keys all affected molecules transactionally with an audit entry, and merges are keep-separate-by-default + human-confirmed (§5.1). | M4 |
| **Curation ranking** (FR-ML) | Reloading the saved model on a held-out (prequential) new video improves **precision@k** (k ≈ 20–50) over the file-order baseline by ≥ the agreed ship-bar (default ≥ 10 pts, §11.2), holding on the median across the condition's videos (evidenced on synthetic stores only: the uplift on real labelled videos is withheld and *not yet met*, §9.6, ADR-0114; the §8 NFR-VALID (d) leave-one-video-out protocol is reported beside the gate at the same bar); never-auto-drop is verified as a permutation invariant; active learning surfaces informative traces; the model file is portable across experiment files; a **weight-decay test** confirms a provisional label's effective weight drops below a stated fraction (e.g. < 0.2·w₀) after K human labels (decay law §7.5/§11.2); a **drift-flag test** confirms a deliberately mismatched source/target condition raises the advisory while a matched pair does not; and a **two-curator split-and-merge test** confirms split-file labels merge back on `molecule_key` with weights recomputed centrally and human-vs-human conflicts surfaced (§7.10). | M5 |
| **Analysis suite** (FR-ANALYZE, Appendix C) | Each of the seven plot types renders from real data and visually matches its tMAVEN counterpart (D1, the per-trace viewer, has no visual oracle and matches by layout and convention, as [the parity gallery](analysis/parity-gallery.md) records) — and is reachable from the application (met: #1377); TDP uses only fresh idealizations; all exports carry provenance stamps. | M6 |
| **Analysis catalogue** (FR-ANALYZE, N3, Appendix C) | Every result type that `tether.analysis` computes (the native catalogue of Appendix C) renders to a figure that exports as vector PDF/SVG + PNG with its provenance stamp, and is reachable from the application (met: #1088, #1377). That includes a renderer for each of the five result types with none: the per-condition overlay, the post-synchronized A2 heatmap (A2b), the alpha shape, the k-vs-RMSE elbow and the anticorrelation events. The tMAVEN parity claim stays with the seven Appendix C types of the *Analysis suite* bar; no other result type carries one. | M17 |
| **Plot composition** (FR-PLOT) | A plot is composed from two series made from two saved selections and exports to PDF, with the parameters of each series in its provenance; the saved composition opens again to the same layer list; and `tether plot` renders it to the same figure data and provenance as the application, with no display. The evidence is a recorded run plus committed `pytest-qt` coverage of the plot builder, green headless on the required matrix (met: the recorded run in #2543). | M17 |
| **Legacy import** (FR-LEGACY) | A full Deep-LASI acquisition reconstructs into a round-trip-ready project from `.tdat` or `.mat` coordinates; curated subset and categories survive; the intensity-match cross-check passes on the SMD subset. | M7 |
| **Deep add-on** (FR-ML) | A deep classifier trains on the shared label store and is optional: the CPU base app is unaffected (§9.1 item 5). | M8 |
| **Kinetics** (§8 NFR-VALID (c)) | Kinetics on the named kinSoftChallenge dataset fall within that dataset's reported inter-tool spread (§11.2) — **advisory**, never a gate (§9.5). | M8 |
| **Packaging & pre-release** (NFR-PKG, §12.7) | The installers install clean on Windows + Mac + Linux with the trimmed/pinned sidecar bundled (no install-time git/network; `biasd` omitted); docs build in CI; the §12.7 release pipeline (3-OS installers + frozen `conda-lock` + SBOM + attestation + changelog) is proven end to end on pre-release `v1.0.0-rcN` tags, which skip the docs publish by design; the versioned docs site deploys through a manual `docs.yml` dispatch; and ADR-0010's deferred standalone-tMAVEN GUI leg is discharged, since that ADR makes it part of M9 acceptance (met: [cross-OS record](maintainers/standalone-tmaven-cross-os-record.md), #543). No stable tag is cut by this row. | M9 |
| **Stable release acceptance** (NFR-PKG, §12.7) | The validation suite ([`docs/validation.md`](validation.md#the-validation-suite), summarized in §9.5) runs end to end, with its evidence bound to the release commit; the installers pass on three clean machines; then a signed `v1.0.0` tag drives the §12.7 release pipeline reproducibly, including the docs deploy that pre-release tags skip. The tag signature is the release's provenance; it is **not** OS code-signing, which 1.0 does not ship ([ADR-0059](adr/0059-ship-v1-unsigned-with-provenance-as-the-integrity-anchor.md)). | the release-acceptance milestone, M18 (§12.10) |

### 9.4 Fixture policy

Harvested from the retired ledger's §2.1–§2.2. **The authoritative inventory is `tests/fixtures/PROVENANCE.md`** —
each committed fixture's source file, sizes, full source SHA-256, license and regeneration command
(`tests/test_fixture_provenance.py` fails on a shortened digest). This section states the policy and does not repeat
that table, which would drift.

- The lab's sibling `example-data/` is **external and read-only**. Committed fixtures are **derived into the
  repository** — small, plain git — by `scripts/make_fixtures.py` and its siblings; large originals stay **external
  and gated** and are **never committed**; only authorized, redistributable derived fixtures enter the LFS tier below
  (§8 NFR-FIXTURES).
- **Three tiers.** Small committed fixtures run in the required matrix. Larger redistributable fixtures (the
  281-molecule population SMD and its model; the kinSoftChallenge simulations) are Git LFS under
  `tests/fixtures/large/`. The ≈ 0.9 GB UCKOPSB movie and its full `.tdat` are in neither: the gated
  `large-fixtures.yml` workflow (manual dispatch + weekly cron, **never a required check**) locates them through
  `TETHER_UCKOPSB_DIR` and skips when they are absent.
- A new fixture needs a work item that authorizes it, a redistribution license, and a `PROVENANCE.md` row before it
  is committed; third-party data keeps its own license (as the CC-BY-4.0 kinSoftChallenge data does).
- **Never fabricate a stub donor-only distribution.** If the donor-only data a leg needs does not exist or cannot be
  decoded, that is a data-gap sourcing task and the dependent leg is withheld (§9.1 item 8). The lab's
  `cy3-donor-only-calibration` `.tdat` was that case (ADR-0027) until the test-only reader of
  `tests/_deeplasi_public.py` (§2.2 rule 2) read its traces: the donor-only α leg now runs on that real sample
  on the workstation ([ADR-0133](adr/0133-the-leakage-band-runs-on-the-donor-only-sample-and-the-gamma-leg-stays-withheld.md)), never on a synthesized distribution.

### 9.5 The validation suite

The seven validation oracles (a)–(g) of §8 NFR-VALID are, together, **the validation suite** that §9.3's *Stable release
acceptance* bar and §12.10 require to "run end to end". **This table is a summary, not a second definition.** The
suite is defined in [`docs/validation.md`](validation.md#the-validation-suite): its tier table, its four groups (every
pull request; the gated, large and deep tiers; forced for the tag; recorded manual runs for the tag) and, for each
oracle, the tier, the enforcing test, the fixture and the §11.2 tolerance. The page also transcribes each oracle's
measured numbers; where the two differ, `docs/validation.md` governs.

| Oracle | What it checks | Headline assertion runs in | Also on the required matrix | Fixture | Tolerance and evidence artifact | Standing |
|---|---|---|---|---|---|---|
| **(a)** Extraction vs Deep-LASI | recall, donor intensity Pearson, registration RMS | `workstation` — the ≈ 0.9 GB movie is on no runner, so the scheduled task on the maintainer's workstation runs the enforcing test `tests/test_oracle.py::test_extraction_meets_m1_acceptance_on_uckopsb` ([ADR-0071](adr/0071-private-data-checks-run-from-a-workstation-task.md), [#699](https://github.com/bioedca/tether/issues/699)); the first numbers came from a local run of the same test with `TETHER_UCKOPSB_DIR` set, which supplies the `.tdat` detector settings and the 2 px gate (recorded in ADR-0022; `scripts/run_m1_oracle.py` reproduces the same configuration as a one-shot report, [#555](https://github.com/bioedca/tether/issues/555)) | scorer unit tests, the committed 4-molecule slice, the registration RMS gate (`tests/test_register.py::test_native_fit_reproduces_tmap_within_tolerance`; the headline run imports the `.tmap`, so its RMS is not applicable) | UCKOPSB pair (gated full movie + committed slice) | the §9.2 extraction gate (reframed — ADR-0022); constants in `src/tether/project/oracle.py` | gate; evidence is a recorded run until a runner holds the movie |
| **(b)** Idealization parity vs tMAVEN | state count, state means, Viterbi path, ELBO; transition matrix (consensus VB-HMM, ebFRET) | `sidecar` — required, but **path-filtered**: it fits only when a pull request touches an idealization path | the frozen artifact checked against its own recorded evidence | `tests/fixtures/smd_4mol.hdf5`; LFS `smd_281mol.hdf5` + `model_281mol.hdf5` | `schema/parity_tolerance.json` (`$.tolerance`; ebFRET `$.tolerance_by_method.ebhmm`, ADR-0043; `$.transition_matrix`, ADR-0110); per-trace vbFRET is not yet evidenced (§9.6); the ebFRET gate fits two fixed seeds, so it gives one answer per commit ([#311](https://github.com/bioedca/tether/issues/311), ADR-0075) | gate |
| **(c)** Kinetics vs kinSoftChallenge | 2-state rate constants vs the inter-tool spread | `large`, **advisory** | reference loader + synthetic rate recovery | LFS `tests/fixtures/large/kinsoft_sim.hdf5` | `schema/kinsoft_reference.json` (≤ 12% relative deviation per rate, [ADR-0048](adr/0048-kinsoft-kinetics-oracle.md)) | advisory, never a gate |
| **(d)** Ranker held-out cross-validation | prequential and leave-one-video-out precision@k uplift over file order, median across videos (ADR-0114) | required matrix | yes (synthetic stores only) | synthetic separable multi-video and programmatic stores (no ADR accepts them; §9.6) | `DEFAULT_SHIP_BAR_PTS = 10.0` in `src/tether/ml/prequential.py`, for both protocols; the real-video uplift leg is withheld, no curated labelled set exists (ADR-0114, §9.6) | gate on the prequential protocol; the real-data leg is *not yet met* |
| **(e)** α / γ estimators | sparse/missing bleach steps, median fallbacks, total failure → apparent E (a missing factor never gives a NaN E; a zero-total-intensity frame is NaN) | required matrix | yes | synthetic known-α/known-γ and edge-case traces (known-γ accepted by ADR-0028; known-α by no ADR, and α is also checked on real data by the workstation band, ADR-0133) | constants in `src/tether/fret/leakage.py` and `gamma.py`; the conjunctive α band is a `workstation` check on the lab's donor-only sample, passed 2026-11-19 (ADR-0133); the γ-vs-Deep-LASI leg is withheld (ADR-0028, ADR-0133; §9.6) | gate |
| **(f)** Round-trip and schema integrity | `.tether` structure, frozen fields, SMD superset round-trip | required matrix plus the required `schema-guard` job; the live tMAVEN-opens leg is `sidecar` | yes | fresh `.tether` stores; `smd_4mol.hdf5` | `schema/schema_frozen.json` — structural, additive-only (ADR-0005); the backup-and-migrate test of the first schema-version step (version 2, ADR-0136; §5.4) | gate |
| **(g)** Photobleach detector | per-channel first-bleach frame | required matrix | yes | synthesized known steps | reference-formula parity with tMAVEN's `photobleaching.py` + known-step recovery within ±2 frames (reframed — ADR-0026; supersedes the ±2 frames vs `.mat` `pacc`/`pdon` bar) | gate |

**What a synthesized fixture establishes.** A row whose fixture is synthesized ((d), (e), (g), and the synthetic
rate recovery that (c) runs on the required matrix) shows that the implementation recovers a truth it was given
(N2). It does not show agreement with real data. Two substitutions are accepted by an ADR:
[ADR-0026](adr/0026-photobleach-detection-and-window-default.md) option C makes synthesized known steps the ground
truth for (g), and [ADR-0028](adr/0028-gamma-acceptor-bleach-step-estimator.md) option D accepts γ's known-γ
recovery for (e), with its Deep-LASI leg still in §9.6. No ADR accepts (e)'s synthesized known-α traces, but (e)'s α
is also checked on real data, by the workstation band of ADR-0133. No ADR accepts (d)'s synthetic multi-video store,
so §9.6 carries it as not yet validated on real data.

**What "runs end to end" means.** Every *gate* row has passing evidence bound to the release commit, and (c) may be
recorded advisory; no other oracle may. Binding that evidence (one artifact per oracle naming the commit it was
produced at, a forced full `sidecar` run on the release commit so the path filter cannot report a pass without
fitting, and the recorded local run for (a)) is release-acceptance work owned by the release-acceptance milestone. Oracle (b)
binds only once [#311](https://github.com/bioedca/tether/issues/311) is closed, with the ebFRET band made
deterministic or re-derived and never widened to fit (the observed miss was Viterbi 0.7568 against the frozen 0.9034
floor), and the gate is shown green on consecutive runs on one commit; a single passing fit cannot be cherry-picked. A change to an
oracle's membership, tier or tolerance is made in `docs/validation.md` and mirrored here in the same pull request.
The suite's tier table also holds the optional **deep add-on** tier (`deep.yml` on CPU, `deep-gpu.yml` on CUDA). It is
not an oracle and gates nothing on `main`, but running end to end includes a recorded deep-tier run on the release
commit, bound with the oracle evidence. The CUDA tests in `tests/test_deep_gpu_deep.py` self-skip when no GPU is
present, so a green `deep-gpu.yml` run alone is not that evidence: the recorded run must show them executed, not
skipped.

### 9.6 Criteria on record as not yet met

Criteria that a closed milestone did not meet, including legs withheld under the data-gaps rule (§9.1 item 8). None
is retracted and no closed milestone is reopened; each is carried by the open issue named here.

Some rows are §7 requirements that the application does not meet yet. Where a §9.3 bar named the requirement, *From*
gives that bar's milestone, and the row says when the bar was met on library evidence alone. Where no §9.3 bar named
it, *From* gives the §7 clause (or the goal or use case) that states it.

| Criterion | From | Carried by |
|---|---|---|
| Corrections as a surface of the application: the correction pass over the open project, the §7.2 total-failure banner with both recovery actions, and an apparent/corrected toggle | M3 | [#360](https://github.com/bioedca/tether/issues/360), [#361](https://github.com/bioedca/tether/issues/361), [#362](https://github.com/bioedca/tether/issues/362) |
| A condition pooled across the projects that hold it, in a plot. An analysis set groups a condition over projects (#934), but a plot reads one project, and its figure says how many molecules of the set are in other projects (#2623). The M4 *Annotation & conditions* bar aggregates a condition across the movie files of one project, which the library meets | §7.6, UC3 | [#2624](https://github.com/bioedca/tether/issues/2624) |
| A fresh acquisition goes movie → `.tether` with no terminal: extraction from the application (FR-EXTRACT-UI). Today **Extract…** on the extraction page makes a new `.tether` from a movie with the same command as `tether extract`, but it does not yet publish into the open project ([#352](https://github.com/bioedca/tether/issues/352)) or run in the background with cancel ([#354](https://github.com/bioedca/tether/issues/354)), and no evidence run is recorded | M15; §7.1, G6 | the issues of milestone [M15 - Trace extraction section](https://github.com/bioedca/tether/milestone/17); the extraction section itself is [#350](https://github.com/bioedca/tether/issues/350) |
| The overnight batch of many movies without a terminal: a multi-movie queue in the application. The M3 *Batch runner* bar was met by the library and the `tether batch` command | M3; UC7, G6 | [#645](https://github.com/bioedca/tether/issues/645) |
| Per-trace vbFRET parity against a frozen tolerance. tMAVEN's per-trace step now runs headless, but on the pinned build it makes one random start per state count and does not reproduce across seeds (worst state-count agreement 0.0 over 20 fits per small fixture), so no row is frozen; a row needs a fit that reproduces, for example best-of-N restarts per state count (ADR-0110) | M2 | [#949](https://github.com/bioedca/tether/issues/949) |
| The ranker's precision@k uplift over file order measured on real labelled videos, not only synthetic stores — withheld: no curated multi-video project with accept/reject labels exists yet (ADR-0114). Oracle (d) is evidenced only on a synthetic multi-video store, which no ADR accepts (N2, §9.5) | M5 | [#1100](https://github.com/bioedca/tether/issues/1100) |
| γ agreement with the Deep-LASI median on a shared frame set, and its looser CI-overlap check — withheld: no available Deep-LASI file holds Deep-LASI's per-molecule γ or its per-frame classification, neither the vendored export (ADR-0028) nor the lab's saved states nor the public Figure 3 state (ADR-0133). It runs once a Deep-LASI state is saved after Deep-LASI's classification and automatic correction | M3 | [#1244](https://github.com/bioedca/tether/issues/1244) |

**Requirements of the workflow design of 2026-11-14, not yet met.** These are new requirements (§7.1, §7.2, §7.4,
§7.7, §7.9, §7.11, §7.13, §7.14 and Appendix A; tracking issue [#890](https://github.com/bioedca/tether/issues/890)), not criteria that a closed milestone
missed. Each row leaves this table in the pull request that meets it. *In `v1.0.0`* is the maintainer's decision of
2026-11-14 (card A1, option B), and for FR-DEPOSIT the decision of 2026-11-27 (card `decide-deposit-scope-v2`, §7.14).

| Requirement | In `v1.0.0` | Carried by |
|---|---|---|
| FR-WORKFLOW-1, -2: four sections, guided mode and direct navigation. Met for three sections (#1330); the Deposit section is registered but hidden until its content (#956) lands, and the deposit is part of `v1.0.0` | yes | [#956](https://github.com/bioedca/tether/issues/956) |
| FR-WORKFLOW-4: a disabled control names the missing prerequisite. Met for each stage (#1366) and for *Movie*, *Add selection* and *Remove* (#1505); one control still on the ratchet list of `tests/test_gui_requirements.py` names none: *Time axis in seconds* | yes | [#2625](https://github.com/bioedca/tether/issues/2625) |
| FR-WORKFLOW-5: checkpointed background jobs for every stage. The job coordinator (#1167) and the task service (#1183) exist. The queue of movies (#645) and the fits of a model scan (#937) keep their finished work, and a retry runs only the others. The extraction page runs in the background with cancel (#354). The application has no upload yet | yes | [#956](https://github.com/bioedca/tether/issues/956) |
| FR-WORKFLOW-6: the dependency graph and the stale rules. A new trace generation (#1167), a new version of an analysis set (#934), a fit that is made again (#2323) and another choice of the active fit (#939) write stale marks, and an edit of a calibration window changes the correction state (#928). An edit of an analysis window, or a label that changes the molecules of an analysis set, does not yet make the results of that set stale | yes | [#2657](https://github.com/bioedca/tether/issues/2657) |
| FR-WORKFLOW-7 and §7.11: Qt-free service commands, the parity rule and the parity test. The registry, its parity test and the ratchet exist (#1058) for six commands; the other actions of the application still call the core, and the review report (card B4) is not written | yes | [#913](https://github.com/bioedca/tether/issues/913), [#914](https://github.com/bioedca/tether/issues/914), [#1437](https://github.com/bioedca/tether/issues/1437), [#930](https://github.com/bioedca/tether/issues/930), [#931](https://github.com/bioedca/tether/issues/931) |
| §7.11: `tether run` recipes, and the application saves a recipe. `tether run` and *Save as recipe* exist (#1279), but the application saves only stored jobs, and its own extraction stores none | yes | [#354](https://github.com/bioedca/tether/issues/354) |
| §7.11: the same recipe from the application and the command line gives equal stores | yes | [#900](https://github.com/bioedca/tether/issues/900) |
| §7.11: a step that needs a person stops a batch run, or a recipe policy approves it (card B1). `tether run` does this for `map` and `scan select`. No command of a recipe reaches the other two steps, to confirm α and to approve γ | yes | [#2658](https://github.com/bioedca/tether/issues/2658) |
| FR-WORKFLOW-8: channel layouts, two-file acquisitions, the geometry recipe, missing metadata, the source registry. Each is in the library (#1055, #1402, #1280, #1052, #1351); a profile, a request or the application cannot yet give a movie pair, a geometry recipe or another adapter | yes | [#913](https://github.com/bioedca/tether/issues/913), [#914](https://github.com/bioedca/tether/issues/914), [#1437](https://github.com/bioedca/tether/issues/1437) |
| FR-WORKFLOW-8: the import page and `tether import` | yes | [#913](https://github.com/bioedca/tether/issues/913), [#914](https://github.com/bioedca/tether/issues/914) |
| FR-WORKFLOW-9: the map from a bead-slide video or one image, the map file asset, the mapping page, `tether map` | yes | [#915](https://github.com/bioedca/tether/issues/915), [#916](https://github.com/bioedca/tether/issues/916), [#917](https://github.com/bioedca/tether/issues/917), [#918](https://github.com/bioedca/tether/issues/918) |
| FR-WORKFLOW-10: the aperture and background page with a trace preview, and the molecule count of each colocalization rule (§7.1) | yes | [#922](https://github.com/bioedca/tether/issues/922) |
| §7.2: the correction states of G03. The state machine is stored in the project (#1237); no route of the application or the command line sends the events that a person makes (confirm α, approve, apply a correction version, finish review) | yes | [#926](https://github.com/bioedca/tether/issues/926), [#929](https://github.com/bioedca/tether/issues/929), [#930](https://github.com/bioedca/tether/issues/930), [#931](https://github.com/bioedca/tether/issues/931) |
| §7.2: the α record, the γ evidence table, calibration windows, frozen factor versions | yes | [#926](https://github.com/bioedca/tether/issues/926), [#927](https://github.com/bioedca/tether/issues/927), [#928](https://github.com/bioedca/tether/issues/928), [#929](https://github.com/bioedca/tether/issues/929) |
| §7.2: the review pages and the *finish review* snapshot | yes | [#930](https://github.com/bioedca/tether/issues/930), [#931](https://github.com/bioedca/tether/issues/931) |
| §7.2: the apparent-E warning and the lead to the corrections (card C2) | yes | [#933](https://github.com/bioedca/tether/issues/933), [#604](https://github.com/bioedca/tether/issues/604) |
| §7.4: the page for a model scan. The scan (#937), the capabilities of each family (#938), the comparison in one score context and the active fit (#939) exist, with the commands of `tether scan` (#944) | yes | [#940](https://github.com/bioedca/tether/issues/940) |
| §7.4: residuals and uncertainty of a fit | yes | [#942](https://github.com/bioedca/tether/issues/942) |
| §7.7: the editor of analysis sets. The sets and their frozen versions exist (#934), with the commands of `tether set` (#944) | yes | [#935](https://github.com/bioedca/tether/issues/935) |
| §7.7: the editor of biological replicates (card C4). `tether set replicates` (#944), the figure footer (#946) and the interval rule (#947) exist | yes | [#945](https://github.com/bioedca/tether/issues/945) |
| §7.7, §7.9: a figure that the application exports stores a result snapshot. The snapshots (#943) and the commands `tether set`, `tether scan` and `tether results` (#944) exist, and `tether plot --set` stores one (#659) | yes | [#935](https://github.com/bioedca/tether/issues/935) |
| FR-DEPOSIT-1 to -7: the deposit on Zenodo | yes | [#951](https://github.com/bioedca/tether/issues/951), [#952](https://github.com/bioedca/tether/issues/952), [#953](https://github.com/bioedca/tether/issues/953), [#954](https://github.com/bioedca/tether/issues/954), [#955](https://github.com/bioedca/tether/issues/955), [#956](https://github.com/bioedca/tether/issues/956), [#957](https://github.com/bioedca/tether/issues/957), [#958](https://github.com/bioedca/tether/issues/958), [#959](https://github.com/bioedca/tether/issues/959) |
| §7.4: the other tMAVEN modelers, with the mark "no parity evidence", and their parity evidence (card C3) | no | [#936](https://github.com/bioedca/tether/issues/936), [#948](https://github.com/bioedca/tether/issues/948), [#949](https://github.com/bioedca/tether/issues/949), [#950](https://github.com/bioedca/tether/issues/950) |
| FR-WORKFLOW-9, -10: other registration methods; more detector modes | no | [#919](https://github.com/bioedca/tether/issues/919), [#924](https://github.com/bioedca/tether/issues/924) |
| Appendix A: the vendor containers (card D1). Each adapter reads its files (#1101, #1387, #1389, #1400, #1422, #1457, #1386); extraction reads TIFF, ND2, CZI and cellSens VSI only, and neither a request nor the application can choose an adapter | no | [#914](https://github.com/bioedca/tether/issues/914) |

### 9.7 Milestone-label map

The repository cites criteria as "§9 M*N*" in code, tests, workflows and ADRs. Those citations name the milestone
that first carried a criterion; this map sends each to the rows that carry it now, so they stay followable without
being rewritten. It covers M0–M9 only: **M10 and every later milestone is defined by its GitHub milestone**, not by
this section.

| Label | Was | Now carried by |
|---|---|---|
| **§9 M0** | Foundation | §9.2 schema freeze; §9.3 *Foundation & governance*, *Project store & schema*, *Movie I/O & viewer*; §9.5 (f) |
| **§9 M0.5** | De-risking validation | (a): §9.2 idealization-parity tolerance and sidecar mechanism; §9.3 *Idealization & sidecar* — **(leg deferred — ADR-0010; met under #543)**. (b): §9.3 *Native extraction* (recall leg homed at M1 — ADR-0011) |
| **§9 M1** | Extraction core | §9.2 extraction tolerance **(reframed — ADR-0022)**; §9.3 *Native extraction*; §9.5 (a) |
| **§9 M2** | MVP | §9.3 *Round-trip browser & curation*, *Multi-movie project*, *File lifecycle*, *Idealization & sidecar*; §9.6 |
| **§9 M3** | Corrections | §9.3 *Corrections* (bleach-frame leg reframed — ADR-0026), *Batch runner*, *Performance*; §9.5 (e), (g); §9.6 |
| **§9 M4** | Annotation | §9.3 *Annotation & conditions*; §9.6 |
| **§9 M5** | Curation + ML v1 | §9.3 *Curation ranking*; §9.5 (d) |
| **§9 M6** | Analysis suite | §9.3 *Analysis suite*, *Idealization & sidecar* (population parity); §9.5 (b); §9.6 |
| **§9 M7** | Legacy importers | §9.3 *Legacy import* |
| **§9 M8** | ML v2 | §9.3 *Deep add-on*, *Kinetics*; §9.5 (c) |
| **§9 M9** | Packaging & docs | §9.3 *Packaging & pre-release*. The validation-suite run and SemVer 1.0.0 are **not** M9's: they are §9.3 *Stable release acceptance* (§9.5, §12.7, §12.10) |

---

## 10. Risks & mitigations

- **Two riskiest pieces are early (extraction-first + tMAVEN-from-MVP).** Mitigation: front-loaded M0.5 validation,
  sidecar validation first.
- **tMAVEN sidecar cannot be driven headlessly / bundled.** Status: **resolved**
  ([ADR-0006](adr/0006-sidecar-ipc-escalation.md)). Headless `maven_class` in the isolated sidecar environment is
  the shipped mechanism (§9.2). A prebuilt sidecar over a stable IPC was the pre-committed escalation; it was never
  needed and is **not built**. It stays only a possible future escalation if a new OS or tMAVEN version breaks
  headless driving, and building it would need its own ADR. An in-process embed stays excluded, because it would
  reintroduce the `numpy<2` conflict. The sidecar ships a **trimmed/pinned** dependency subset (omit
  `biasd @ git+main`, bound `numba`) so it fits an offline installer (§4.1/§4.3, §9 M9). In-app idealization
  stays in the MVP; hand-off-only is not an acceptable fallback (FR-IDEALIZE). The standalone hand-off remains a
  *feature*, not the mechanism.
- **tMAVEN is not bit-reproducible — it self-reseeds its RNG.** Mitigation: parity is defined as **statistical
  agreement within a stated tolerance** (state count / means / Viterbi-path / ELBO), not bit-exactness — the same
  stance as the extraction tolerance (§7.4, §9).
- **Deep-LASI correction-factor naming inversion.** Mitigation: the explicit β → α / α → δ remap (Appendix B),
  validated at M0.5; otherwise every imported E silently shifts.
- **Extraction never matches Deep-LASI bit-for-bit.** Mitigation: a defined numerical tolerance (§9), not
  bit-exactness.
- **Dual-view registration.** Mitigation: a native bead/grid fit *and* an imported `.tmap`; validate residuals
  (≤ 0.5 px target, configurable); flag drift. An **over-gate fit** (numeric success but residual > gate) is a
  distinct branch from the fit-failure ladder: always store the residual, mark the calibration low-confidence + tag
  molecules `low-confidence-registration` (never drop), GUI confirm-dialog vs. headless accept-with-flag-and-warn
  (§7.1).
- **Correction factors on sparse bleaching.** Mitigation: trace-wise α/γ with a global-median fallback +
  confidence; a donor-only-sample fallback for α; manual override; do not require photobleaching to *view* traces.
  **Total failure** (no donor-only sample AND fewer than `min_qualifying_traces` valid factors — the *expected*
  pure-FRET case) applies the gate *before* the median, so no factor is ever computed from too few traces: the project
  falls to **apparent-E with a banner + recovery actions** (load donor-only / manual entry) and never applies a NaN
  factor; the withheld factor is stored as the NaN sentinel (§7.2, [glossary](glossary.md)).
- **OneDrive + a single HDF5.** Mitigation: a **one-owner-at-a-time** posture with single-writer `.lock` + a
  **wall-clock stale-timeout** (≈ 30 min) + steal-lock; **detect-and-surface OneDrive conflict-copies**; concurrent
  curation via per-user split files (§7.10), never concurrent writes to one file; a routine open never auto-hydrates
  a dehydrated movie placeholder (a **metadata-only signature** — size + mtime + offline flag, **zero byte reads** —
  on open; head/tail hash + full `sha256` only on relink); the cached Zarr is local-only.
- **Overnight batch robustness.** Mitigation: per-movie isolation (continue-on-error), **per-stage**
  checkpoint/resume, log + summary, stale-lock recovery. The shared tMAVEN **sidecar is supervised** (per-call
  timeout + liveness, auto-restart ≤ N, fail-only-that-movie's-idealization on persistent failure, an
  **idealization-deferred** mode if the sidecar is absent/corrupt at startup) so a sidecar hang or crash cannot
  stall the whole run (§7.11).
- **Scope creep.** Mitigation: MVP-first; tMAVEN parity bounded to seven plot types (Appendix C) + hand-off, and
  the native catalogue bounded to what `tether.analysis` computes, never tMAVEN's full inventory (N3); simulator
  deferred.

---

## 11. Conventions & glossary

### 11.1 Units & indexing conventions

- **Coordinates** are stored as sub-pixel `[x, y]` in source-movie pixels. Deep-LASI internally uses `[row, col]`
  and stores map particles `fliplr`'d to `[x, y]`; importers convert explicitly. Image geometry (e.g. 512×512 vs a
  512×256 split view) and channel identity are read from the source/`.tdat` (`ChannelsWithDataColor`), never
  hardcoded.
- **Indexing.** MATLAB sources are 1-based inclusive; Tether is 0-based half-open. Conversions are explicit at
  every importer/extractor boundary.
- **Time.** `FrameTime` (≈103 ms for the reference data) is always read from the file; trace x-axes default to
  seconds with a frame-index toggle.
- **FRET efficiency** E ∈ [0, 1]; intensities are in camera counts (ADU).
- **Aggregation** of global correction factors defaults to the population **median**.

### 11.2 Default parameter values

The rows that are tolerances of the validation oracles (a)–(g) of §8 NFR-VALID are mapped to their oracle, tier,
enforcing test and fixture in [`docs/validation.md`](validation.md#the-validation-suite).

| Parameter | Default | Source / rationale |
|---|---|---|
| Channel layout (split geometry) | `side-by-side`, donor on the left (`ExtractOptions.channel_layout = None`, `donor_side = left`) — selectable `{side-by-side, top-bottom, rectangles}`; both channels the same size (a half layout drops an odd trailing column/row); rectangles of different size or outside the frame are refused, overlapping rectangles warn | Tether (#908, G02 note 01); the per-channel crop is Deep-LASI's `processImage` crop (`deeplasi/functions/tools/processImage.m`) |
| Extraction read block (`READ_BLOCK_FRAMES`) | 64 frames — the frames of a non-TIFF movie (ND2) are copied to a temporary file 64 at a time before extraction; it sets only the memory the copy holds and changes no value (the copy is the same for every block size, tested), so it is not a tunable a user sets | Tether (#1388, [ADR-0149](adr/0149-extraction-reads-every-registered-reader-through-read-frames.md)); `tether.io.frames` |
| Detection block size (moving-average window) | 50 frames | `deeplasi/functions/classes/TRACERdata.m:42` (`MovingAverageWindowSize = 50` defined here; the projection mechanism is `TRACEdata.m` `CalcCumulated`) |
| à trous scales / threshold | J = 6, σ = 2·MAD hard-threshold, AND of scales 1 & 4 | `deeplasi/functions/external/Wave_Partfind.m`; [Olivo-Marin2002] |
| Sub-pixel localization | centroid + ≤ 3 px max-pixel snap (Gaussian σ = 1), mode 1 | `deeplasi/functions/mapping/findPart.m:88-101`; [Izeddin2012] |
| Particle detection mode | `wavelet` (à trous mode 1; class default) — selectable `{wavelet, intensity, bandpass, zmw}` (mode 3 = `find_part_bpass_sort.m`; `zmw` = mode 5; mode 4 is refused because it cannot run in Deep-LASI) | `deeplasi/functions/mapping/findPart.m:1,18-62` (`method` dispatch); Tether multi-mode detector (ADR-0021, ADR-0143) |
| Detection threshold (intensity mode) | t = 0.5 (fraction of detection-image max); band-pass fine-threshold 3 % of bpass max; bpass `lnoise` = 1 / `lobject` = 7 | `deeplasi/functions/mapping/findPart.m:21-28,107-115`, `external/bpass.m`; [Crocker1996] |
| Detection threshold (bandpass mode) | t = 0.98 — **dual-use**: floor pixels below t·max **and** keep only the top 1−t fraction of band-pass values (percentile sort); bpass `lnoise` = 1 / `lobject` = 9; `imregionalmax` → centroid. (t==0 → 0.01.) In production Deep-LASI's `findPart` supplies the GUI `DetectionThreshold` instead | `deeplasi/functions/mapping/find_part_bpass_sort.m`, `external/bpass.m`; [Crocker1996] |
| Detection threshold (zmw mode) | t = 0.5 (fraction of detection-image max; Deep-LASI gives mode 5 no default, so the intensity mode's); `imfilter` with `fspecial('disk', 1)`, zero padding; fine-threshold 3 % of the filtered max; 3 × 3 erosion padded with 0 (MATLAB's `bwmorph`) | `deeplasi/functions/mapping/findPart.m:50-58` (ADR-0143) |
| Minimum spot separation (`min_separation`) | unset → each detection mode's own: **8 px** keep-brightest NMS for `wavelet`, **3 px** (the PSF disk radius) for `intensity`, `bandpass` and `zmw`; a value given applies to every mode | Tether (ADR-0022); Deep-LASI applies no effective separation (`deeplasi/functions/mapping/findPart.m:66-69`) |
| Donor half (`donor_side`) | `left` — the horizontal half of the frame that carries donor emission; ignored with an imported `.tmap`, which carries its own channel geometry; the advisory donor-side check reads it back (ADR-0070) | Tether (§7.1) |
| Aperture (PSF disk / BG ring) | 21×21 grid; disk r = 3 (29 px); ring inner 6 / outer 8 (84 px); dead-zone 3 < d ≤ 6 | `deeplasi/functions/filtering/circ.m:5-32`, `classes/TRACERdata.m:92-100` |
| Per-frame background | 10-frame uniform temporal moving average, ring mean | `deeplasi/functions/traces/extractTracesC.m:13-22` |
| Integration | Sum (top-hat): I = TOT − bg·N_psf | `deeplasi/functions/traces/extractTracesC.m:20-33` |
| Molecule-key quantization | 0.1 px (`donor_xy` quantized before the cross-file content hash `molecule_key`) | Tether (§5.1/§7.10; below the 8 px detection min-separation so no collision; ADR-0016) |
| Trace-generation match distance (`GENERATION_MATCH_PX`) | 0.5 px — compare `donor_xy` in the raw camera frame with an inclusive Euclidean radius. Both positions must be each other's closest partner. Equal distances resolve to the lower partner index. A match keeps its `molecule_key` and carries the label, category and analysis window. When the donor half and the acceptor half were exchanged, a new `donor_xy` is compared with the previous `acceptor_xy`, and the default is 2 px (`EXCHANGED_MATCH_PX`; #1953, ADR-0136 item 12). Recorded per generation as `/generations.match_px` and configurable in `reextract_movie(match_px=…)`. | Tether (#921, ADR-0136); five key quanta |
| Registration prealign | phase-correlation, 4-DOF similarity (translation, S5a; rotation+scale via Fourier-Mellin log-polar, S5b, ADR-0012/ADR-0013); sub-pixel `upsample_factor` = 10; band-pass `low_sigma` = 1 / `high_sigma` = 20 px (S5b; low cut 3 → 1 px, ADR-0089) | `deeplasi/functions/mapping/createMapPhaseCorr.m:6-16`; [Crocker1996] (bandpass alt.); `upsample_factor` / `low_sigma` / `high_sigma` = `skimage.registration.phase_cross_correlation` + `skimage.filters.difference_of_gaussians` (ADR-0013, ADR-0089) |
| NN pairing tolerance | 2 px (fit on original, un-prealigned coords); 4 px legacy | `deeplasi/functions/mapping/findPairs.m:15-24`, `createMap.m:53` |
| Polynomial map degree | 2 (retry 3; similarity fallback if < ~6 points); 4 legacy | `deeplasi/functions/mapping/createMapPhaseCorr.m:20-47`, `createMap.m:57-58` |
| Bead-map minimum spots (`min_bead_spots`) | **6** bead spots in **each** channel half, counted before pairing; a bead video or image under it is refused with the two counts and the limit, never fitted. A video is first reduced to one image over a 0-based half-open frame range with a `max` (default) or `mean` projection; the source id, frame range and projection are stored with the map | Tether (#915, plan D1 of #890); 6 = the coefficient count of one output of the degree-2 map (`[1, x, y, x·y, x², y²]`); `DEFAULT_MIN_BEAD_SPOTS` in `tether.imaging.beadmap` |
| Registration RMS-residual gate | ≤ 0.5 px (Tether addition; Deep-LASI uses visual QA only) | Tether improvement over `createMapPhaseCorr.m` |
| Over-gate batch policy (headless) | `warn` = accept-with-flag + structured warning (default; never abort, never drop); `fail` = fail-the-movie | Tether (§7.1; ADR-0014) |
| Batch sidecar supervision (auto-restart / liveness) | auto-restart up to **N = 3** per movie's idealization on a *transient* sidecar failure (crash/timeout; a sidecar-reported fit error is **not** retried); per-idealization-call timeout = **1800 s** (inherited from `run_vbfret`); startup liveness probe (probe timeout **120 s**) → sidecar absent/corrupt ⇒ idealization **deferred** for the run (extract + correct still run and checkpoint; a later run resumes only the deferred stage) | Tether (§7.11 FR-BATCH; ADR-0031) |
| Colocalization distance | 3 px, strict (`< 3`), donor spot to the nearest acceptor spot mapped into donor coordinates (ADR-0015) | `deeplasi/functions/mapping/findColoc.m`, `traces/batchExtraction.m:182` |
| Colocalization policy (`colocalization`) | `partner-in-both` (default for a new extraction: keep a donor with a detected acceptor within the colocalization distance) or `donor-anchored` (keep every in-frame donor); a project without the record reads as `donor-anchored` | `deeplasi/functions/mapping/findColoc.m:110` [Asadiatouei2024]; Tether option for dark/low-FRET acceptors [Vogel2012] (ADR-0127) |
| Donor-side check — event rule (advisory) | a molecule votes when one channel bleaches ≥ **5** frames before the other, the other also bleaches ≥ **5** frames before the trace end, and across the first step the first channel drops **and** the other rises by ≥ **3** standard errors (levels = means of ≤ **10** frames each side; noise = 1.4826·MAD of first differences / √2); vote *consistent* when the dropping channel is the labelled acceptor, *swapped* when it is the labelled donor; the bleach frames come from the bleach-detection row below | Tether (§7.1; ADR-0070); acceptor-bleach dequenching vs. donor-bleach-to-background [Roy2008][McCann2010][Hellenkamp2018]; the second-bleach requirement keeps FRET transitions from voting (measured on the kinSoftChallenge sets, ADR-0070) |
| Donor-side check — verdict (advisory) | ≥ **15** votes, else *insufficient* ("not enough bleach events to check"); *swapped* when ≥ **80 %** of the votes (⌈0.8·n⌉) are swapped, *consistent* when ≥ 80 % are consistent, else *mixed*; never changes data, never blocks. Measured worst false-alarm rate (one-sided 95 % upper bound) **0.13 %** (kinSoft `level2` at 250 molecules, a small-pool bound with no wrong vote), **0.10 %** for binding-like short movies, all other fixtures and simulated conditions < 0.01 %; the 281-molecule fixture reads *consistent* as stored (150 / 10 votes) and *swapped* with the channels exchanged; of seven real 1,700-frame movies extracted both ways, none warns with the correct side and three warn with the wrong side (two at 20 events) | Tether (§7.1, §7.11; ADR-0070); `scripts/measure_side_check.py`, seed 0 |
| Bleach detection | native reimplementation of **tMAVEN's Bayesian single-step model** (signal→N(0)), run per channel; priors a = b = β = 1, μ = 1000; per-channel first-bleach validated by reference-formula parity with tMAVEN's formulas + synthesized known-step recovery (ADR-0026, §9.5 (g); the `.mat` `pacc`/`pdon` field is a constant, not ground truth) | [Verma2024]; `tmaven/tmaven/controllers/photobleaching/photobleaching.py`. (Kalafut2008 is a parameter-free *multi-step* method — classical alternative only; the `penalty ≈ 5` is Deep-LASI's `stepFinder` L1 mode, `TRACEdata.m:110`, not a Kalafut parameter) |
| Correction tolerance window (γ half-width) | 20 frames each side of the bleach step (configurable; equal to `min_window_frames`, 3 before [ADR-0130](adr/0130-the-gamma-levels-are-averaged-over-20-frames-each-side.md)); `half_window = None` averages the whole segment each side instead, the FRET segment before the step and the donor-only segment after it, up to the donor bleach | Tether, measured against Deep-LASI on the #715 workstation acquisitions (ADR-0130); Deep-LASI `deep_autocorrect_2color.m:108-127` at `d2d348cb` for the whole-segment option; the former 3-frame default from `MASH-FRET/docs/.../panel-factor-corrections.md`; [McCann2010] (§7.2, §9 M3) |
| γ-agreement tolerance (M3) | γ within ±10% of the Deep-LASI median on the shared-frame, estimator-isolated comparison | Tether (§7.2, §9 M3) |
| Bleach-frame tolerance (M3) | per-channel first-bleach frame within ±2 frames of a synthesized known step (reframed — ADR-0026: the `.mat` `pacc`/`pdon` field is a constant, not ground truth) | Tether (§8 NFR-VALID (g), §9 M3, §9.5 (g)) |
| Leakage acceptance ceiling | ≈ 0.3 (Cy3→Cy5 leakage typically 0.05–0.2; empirical median ≈ 0.09) | Tether tightening of Deep-LASI's loose `ct_lim = 1` |
| γ acceptance ceiling | γ ≤ 5 | `deeplasi/functions/gui/TracesTab/createTracesPlotLayout.m:172` (in-scope 2-color single-row table; `:157` is the out-of-scope 3-color variant, same values) |
| `min_window_frames` (per-trace bleach-window minimum) | 20 frames | `createTracesPlotLayout.m:172` (2-color single-row table default) |
| `min_qualifying_traces` (per-dataset minimum before manual entry) | ≈ 10 molecules | Tether default |
| γ clean-step warning fraction (`min_clean_step_fraction`) | 0.65 of the measured acceptor-bleach steps clean (donor rose and acceptor dropped), else an applied γ is reported with a warning; warn only, γ unchanged; `0` turns it off | Tether, from the #1233 step counts of the workstation run of 2026-11-19 on `1acd4f0`: clean fraction 0.70–0.77 where γ is within 1.2× Deep-LASI's (`lab-03`–`lab-05`), 0.21–0.58 where it is 2.7–3.0× (`lab-01`, `lab-02`, `lab-06`); about 0.5 when the acceptor drops and the donor change is only noise ([ADR-0134](adr/0134-a-gamma-from-few-clean-acceptor-bleach-steps-is-reported-with-a-warning.md)) |
| Analysis window | auto = both-dyes-active (start → first bleach on summed intensity); manual per-trace override | Appendix B step 6 |
| FRET-histogram bootstrap | 1000 resamples; 95% percentile CI (2.5/97.5); resample unit = **molecule**; default seed = 0 | [König2013] BOBA-FRET (also in MASH-FRET [Börner2018]); cross-sample variability ⇒ molecule is the resampled unit (§7.7, §9 M3) |
| Replicate interval (`DEFAULT_MIN_REPLICATES`) | at least **3** replicates of the level, else no interval and the figure says why: biological replicates when any is assigned (*nested*), else movies (*technical variation only*); whole replicates resampled, 1000 resamples, 95% Student's t interval of the bootstrap standard error, default seed = 0 | Tether (§7.7, #947; ADR-0180): the literature and the measured coverage are in the ADR; the resample count, level and seed are those of the FRET-histogram bootstrap |
| Successive-frame FRET cloud (§7.7) | grid of 200 × 200 nodes on [0, 1] on both axes; Gaussian kernel bandwidth 0.05 (apparent-E units, both axes); contour coverages 10 %, 20 %, …, 90 %; k-means with 4 centroids, the best of 5 k-means++ starts, at most 100 iterations, seed 0 | FRET_cloud scripts, Eduardo Campos Chavez, 2025, unpublished (`FRET_cloud_contours_centroids.m`, SHA-256 in `scripts/reference/matlab/pins.toml`); the seed and the iteration cap are Tether's (ADR-0105) |
| Transition-density smoothing as displayed (`TDP_SMOOTH_BINS`, §7.7) | Gaussian, σ = 2 bins on both axes, applied to the drawn image only and stated on the plot; `0` draws the counts; the counts, and an exported data table, are never smoothed | Tether (#1975): with a few hundred transitions, the raw counts fill single pixels, and 2 bins joins neighboring peaks without merging them; `tether.services.plots` |
| Time-vs-signal heatmap length (`HEATMAP_COVERAGE`, §7.7) | the frames that 0.5 of a series' molecules reach (the longest over the series, one range for all), unless the user sets the frames shown or the full length; later frames are not counted, and the plot states the cut | Tether (#1975): the common length of the traces; `tether.services.plots` |
| Unit of the rates of the dwell-time survival (`rate_unit`, §7.7) | s⁻¹ (`s`) where each molecule of the plot is of a movie with the same verified frame time (#911), else per frame (`frame`) — selectable `{s, frame}`; `s` where it is not available is refused, and a mix of frame times is refused in both units; the unit is in each label and in the data table | Tether (#941; [ADR-0124](adr/0124-the-plot-builder-s-composition-unit-renderer-and-staleness-and-frame-time-policies.md)): a rate in s⁻¹ is only as good as the frame time it is divided by; `tether.services.plots` |
| Error bars over replicates of a plot (`intervals`, §7.7) | **off** — selectable `{off, on}` for each plot that has a replicate interval (`INTERVAL_PLOTS`); on, the plot draws the interval of the row "Replicate interval" above and the value of each replicate; the data decides the level, and there is no choice of it; the histogram with the bootstrap band of molecules draws the interval on data with biological replicates also when this is off | Tether (#2459; [ADR-0180](adr/0180-an-interval-resamples-whole-replicates-and-uses-student-s-t.md)): each interval makes 1000 resamples, and a plot of one or two movies has no interval; `tether.services.plots` |
| Molecules with no fit in the histogram with model Gaussians (`only_fitted`, §7.7) | **on** — the histogram counts only the molecules that the one model of all series holds; off, it counts the others too, and that is what a composition file of a version before 11 means; with a model for each series it is always on. Each way, the warning, the footer and the provenance file give the number of these molecules | Tether (#2638; [ADR-0042](adr/0042-a1-model-gaussian-overlay.md), [ADR-0124](adr/0124-the-plot-builder-s-composition-unit-renderer-and-staleness-and-frame-time-policies.md)): the curves come from the fit, and say nothing of a molecule that it does not hold; `tether.services.plots` |
| Lock staleness timeout | ≈ 30 min (wall-clock), then steal-confirm | Tether OneDrive policy (§5.4, §7.10) |
| Update check (`DEFAULT_TIMEOUT_S`) | **off** until the first-run question is answered yes (ADR-0095 store); then one `GET` of `releases/latest` per application start, queued after the window is built and run on a background thread; timeout **5 s**; no retry; every failure silent | Tether (§7.12; ADR-0060, ADR-0095); `tether.gui.update_check`, #248 |
| Update verification (`TRUSTED_ROOT_TIMEOUT_S`, `VERIFY_TIMEOUT_S`) | `gh attestation trusted-root` may take **30 s**, then the check is abandoned in silence (*could not run*); each offline `gh` call, `--version` and `attestation verify` (which hashes the installer), may take **120 s**, then the update is refused; the attestations `GET` uses the update check's timeout | Tether (§7.12; ADR-0060); `tether.gui.update_verify`, #333 |
| Update download (`DOWNLOAD_TIMEOUT_S`, `MAX_INSTALLER_BYTES`, `STALE_AFTER_S`, `SHUTDOWN_WAIT_S`) | only after the user pressed **Install update**; one `GET` of the release's installer, on a background thread; each read may wait **60 s** for data, then the download is abandoned and the notice says so in one line; an installer larger than **4 GiB**, or shorter or longer than announced, is refused; on quit the notice removes the download and waits at most **5 s** for the job to stop; a download folder left behind is removed by the next download once it is **24 h** old | Tether (§7.12; ADR-0060); `tether.gui.update_download`, #1379 |
| Installer hand-off (`HELPER_START_TIMEOUT_S`, `EXIT_WAIT_TIMEOUT_S`, `INSTALL_TIMEOUT_S`, `CHECK_TIMEOUT_S`) | Tether waits **15 s** for the update helper to report that it runs, else stays open with nothing changed; the helper waits **120 s** for Tether to exit, else stops with nothing changed; the installer may run **3600 s**, then it is stopped and the previous copy is put back; each command of the launch-surface check may take **120 s** | Tether (§7.12; ADR-0060, ADR-0141); `tether.gui.update_handoff`, #331 |
| Ranker success target (M5) | precision@k uplift ≥ 10 pts vs file order, prequential, median across videos | Tether default (§7.5, §9 M5) |
| Quality-ranker model (M5) | scikit-learn `HistGradientBoostingClassifier` on `P(good)`; curation-tuned defaults `learning_rate=0.1`, `max_iter=100`, `max_leaf_nodes=15`, `min_samples_leaf=5`, `l2_regularization=1.0`, `early_stopping=off`, `random_state=0` | Tether (§7.5, §9 M5; ADR-0034); [Chen2016] gradient boosting, ranking by `P(good)` per the probability-ranking principle [Robertson1977]; leaf/regularization defaults smaller than sklearn stock for small curation label sets |
| Per-trace UI latency budget | ≈ 100 ms render + navigate | Tether perf floor (§8 NFR-PERF) |
| Leakage-α validation band | **conjunctive**: relative-median difference ≤ 20% **and** both medians ∈ 0.05–0.2 (the band is plausibility-only, never a standalone pass) | Tether (§7.2, §9 M3) |
| **Idealization parity tolerance** (**frozen at M0.5**, 2026-06-26; re-measured on the pinned build 2026-11-15, unchanged, ADR-0110) | state count exact on ≥ 90% of traces; per-state mean ΔE ≤ 0.02 (absolute, FRET units); Viterbi per-frame agreement ≥ 95%; relative ELBO change ≤ 0.01 | Tether (§7.4, §9 M0.5/M2/M6); frozen from the measured cross-seed spread (20 self-reseeded `vbconhmm` fits × 2 committed fixtures; measured spread ≤ 1e-8 on all four metrics — the provisional defaults are confirmed). Evidence `schema/parity_tolerance.json`; rationale ADR-0009 |
| Idealization parity transition-matrix ceiling (frozen 2026-11-15) | largest entry-wise absolute difference of the row-normalized transition matrices ≤ 0.0001 (consensus VB-HMM) and ≤ 0.0441 (ebFRET) | Tether (§7.4, §9 M6); measured worst case × 1.5, rounded up to 1e-4 and never below it (20 fits each on the pinned build; worst 3.9e-9 and 0.0294); no provisional default. Evidence `schema/parity_tolerance.json` `$.transition_matrix`; rationale ADR-0110 |
| Idealization state-count selection (M2) | auto = max-ELBO over `nstates ∈ {1, 2, 3, 4}` (default model `vbconhmm`); explicit `nstates` = manual per-trace override | Tether (§7.4, §9 M2; ADR-0024); max-evidence (ELBO) VB-HMM model selection [Bronson2009] |
| Idealization fit seed | default `None` = unseeded (tMAVEN draws its starting points from operating-system entropy, its own behaviour); a non-negative integer seeds both random streams of the fit (Numba's generator and NumPy's re-seeds) so the same SMD, settings and seed give the same model on one build; the ebFRET parity gate fits seeds 1 and 2 | Tether (§7.4, §9 M6; ADR-0075; `run_vbfret(seed=)`) |
| Model scan settings (`ScanRequest`) | scope `version`, one shared model — selectable `{version, condition}`; `nrestarts` 5, `maxiters` 100, `converge` 1e-8, `clip` on with `clip_min` −1 and `clip_max` 2; priors `beta` 0.25, `a` 2.5 (0.1 for `vbgmm`), `b` 0.01, `pi` 1, and `alpha` 1 for the HMM families; when no seed is given, one is drawn and stored | Tether (§7.4, #937; ADR-0181); each setting default is that of the pinned tMAVEN (`controllers/modeler/modeler.py`), and a test compares them |
| Analysis-set defaults (`AnalysisSetDefinition`) | molecule filter `not_rejected`: each molecule that is not rejected, without the undecided ones that a finished curation leaves out — selectable `{not_rejected, accepted}`; scope `pooled` — selectable `{pooled, per_movie}`; `kinetic` on, so the movies of a set need one frame time — off for a set that no time or rate is read from | Tether (§7.7, #934; ADR-0178); the default filter is card B2, option B, of the plan (#890), with the undecided molecules as in ADR-0171 |
| Active-learning "recommended next" badges (`DEFAULT_RECOMMEND_COUNT`) | 5 undecided, scored molecules per movie, the most informative first; set when the movie opens and kept for its pass; never reorders | Tether default (§7.5, #642): the model is retrained only at the video boundary, so a few badges keep the cue a cue and give **Go to recommended** a next pick after one label |
| Cold-start seed weight w₀ / decay law | w₀ ≈ 0.3 (human = 1.0); effective weight w = w₀ / (1 + n_human), recomputed each retrain | Tether (§5.1 `/labels`, §7.5, §9 M5) |
| Cross-condition drift advisory (M5) | two-sample Kolmogorov–Smirnov per engineered feature; overall (family-wise) α = 0.05, **Bonferroni-corrected** across the tested features (per-feature threshold α / n_tested); **advisory & overridable** | Tether (§7.5, §9 M5; ADR-0037); KS as a label-free distribution-drift detector [Porwik2022]; Bonferroni family-wise correction |
| kinSoftChallenge parity band (M8) | 2-state (Fig. 2) fitted rates within the reported inter-tool spread of ground truth — **≤ 12 % relative deviation per rate constant** (the 14-tool benchmark maximum; 5 % average, ≥ 3 % 1σ finite-size floor). GT k₁₂ = 0.15 / k₂₁ = 0.22 s⁻¹; Tether's base-env 2-state HMM + dwell-MLE lands at 2.3 % / 3.1 %. **Advisory** (gated `large` tier); the 3-/4-state levels are fitted and reported against the simulator settings files, never band-checked (ADR-0081). Frozen in `schema/kinsoft_reference.json` | [Götz2022] (§8 NFR-VALID(c), §9 M8; ADR-0048, ADR-0081) |
| Deep-dataset preprocessing (M8) | window length = 500 frames (crop leading / zero-pad + `mask`); per-trace normalization = `per_trace_total` (one shared donor+acceptor scale = max total intensity, preserves the apparent-FRET ratio E=A/(D+A)); channels = (donor, acceptor) measured; train/val split = 0.2 stratified, seed 0 | Tether (§7.5, §9 M8; ADR-0047); DeepFRET non-ALEX DD+DA input [Thomsen2020], Deep-LASI [Wanninger2023]; retuned to the trained model in PR-1b |
| Deep-classifier model + training (M8) | 1-D CNN (`num_conv_layers` = 2 × Conv1d, `conv_channels` = 32, odd `kernel_size` = 5, ReLU, "same" length) → bidirectional LSTM (`lstm_hidden` = 32, sequence **packed** so padded frames are excluded — never treated as data) → linear accept/reject logit; **per-sample-weighted** `BCEWithLogitsLoss` (carries the M5 cold-start weights w₀/(1+n_human), §7.5); Adam `learning_rate` = 1e-3; `batch_size` = 32; `epochs` = 20; `dropout` = 0; `seed` = 0; `device` = cpu (base) | Tether (§7.5, §9 M8; ADR-0047); DeepFRET/Deep-LASI-style CNN+LSTM trace classifier [Thomsen2020][Wanninger2023]; consumes the Deep-dataset-preprocessing tensors above (`tether.ml.deep.model`, PR-1b-ii) |
| Deep-classifier fine-tuning + transfer (M8) | warm-start from a trained model (deep-copied — the base is never mutated) and continue training on newly accumulated labels; reduced Adam `learning_rate` = 1e-4 (⅒ the fresh-train LR); `epochs` = 10; `batch_size` = 32; `freeze_conv` = false (true freezes the CNN feature extractor, adapting only the LSTM summary + head); `seed` = 0. The fine-tuned model's `P(accept)` plugs into the same never-auto-drop `rank_by_score` / `precision_at_k` substrate as the M5 classical ranker (`rank_by_deep_model`), so the two rankers' outputs reconcile on the shared objective | Tether (§7.5, §9 M8; ADR-0047); transfer learning for smFRET trace selection [Li2020], pretrain-then-apply [Zhang2025]; `tether.ml.deep.model.fine_tune` / `rank_by_deep_model` (PR-4) |

`min_window_frames` (per-trace) and `min_qualifying_traces` (per-dataset) are distinct quantities and must not be
conflated. Deep-LASI's `ct_lim`, `γ_lim`, and `min_frames` are GUI-table defaults
(`createTracesPlotLayout.m:172`, the in-scope 2-color single-row `Data = [1, 1, 5, 20]` = `[de_lim, ct_lim, γ_lim,
min_frames]`; `:157` holds the identical values in the out-of-scope 3-color branch), not hardcoded source constants.

### 11.3 Glossary

- **ALEX / PIE** — alternating-laser excitation / pulsed interleaved excitation; provides the acceptor-under-
  acceptor-excitation channel needed for direct-excitation and stoichiometry correction. Out of scope (N1).
- **SMD** — Single-Molecule Dataset, a generalized HDF5 storage format for single-molecule data [Greenfeld2015];
  tMAVEN's interchange container.
- **TDP** — Transition Density Plot: a 2-D histogram of initial vs final idealized FRET state [McKinney2006].
- **ELBO** — Evidence Lower BOund; the variational objective used for model selection in vbFRET/ebFRET.
- **vbFRET / ebFRET / consensus VB-HMM** — variational-Bayes per-trace HMM [Bronson2009], empirical-Bayes
  population HMM [vandeMeent2014], and consensus variational-Bayes HMM idealization models (the VB-HMM basis is
  [Beal2003]/[Bishop2006]); all available via tMAVEN.
- **à trous / starlet wavelet** — an undecimated wavelet transform; its multiscale product yields a robust spot
  detector [Olivo-Marin2002].
- **MAD** — median absolute deviation; the per-scale noise estimate in the à trous detector.
- **`TIRFdata` / MCOS / `#refs#`** — Deep-LASI's custom MATLAB class stored as MATLAB-Class-Object-System objects
  in a v7.3 (HDF5) `.tdat`, requiring `#refs#`/`#subsystem#` resolution to decode.
- **`.tmap` / `.tdat`** — Deep-LASI's registration-map file vs full-session project file.
- **dual-view** — donor and acceptor imaged on one chip via a splitter; the two halves are registered to each
  other.
- **donor-anchored colocalization** — keeping every in-frame donor spot as a molecule, regardless of
  independent acceptor detection, so dark/low-FRET acceptors are retained; the option to the default
  partner-in-both rule (§7.1, ADR-0127).
- **partner-in-both colocalization** — keeping a donor spot only when an acceptor spot is detected within the
  colocalization distance of its mapped position (Deep-LASI's rule); the default for a new extraction (§7.1).
- **kinSoftChallenge** — a blind community benchmark of single-molecule kinetics analysis tools [Götz2022].

---

## 12. Development & version-control protocol (GitHub)

This section governs **distributed (git/GitHub) source-code version control and software supply-chain security**
for the public GPL-3.0 repository `github.com/bioedca/tether` (§4.1). Its scope is **source governance only** —
large-dataset versioning is already handled by the LFS / gated-CI fixture tiers (§8 NFR-FIXTURES) and is not
re-litigated here, and **no external data-versioning tool is introduced**. The governing posture is **solo
developer (bioedca) with CI and a fixed review lane as merge gates**: the **merge policy** for `main` requires green CI
plus the §12.4 review lane. Only the first half is server-enforced — the `main` ruleset gates on the checks and thread
resolution described in §12.3, while the review lane is enforced by whoever merges, so it **shall not** be relied on as
a branch-protection rule. There is no universal human-approval count. Qualified human/domain review is required when
scientific, security, or release judgment is material. The rules scale to required reviews + `CODEOWNERS` (§12.3). Unless flagged
otherwise, every GitHub capability below is **free for this public repo**.

### 12.1 Repository, account & identity

- **Repository.** `github.com/bioedca/tether` — public, GPL-3.0, account `bioedca`, public from M0 (§4.1, §9 M0).
- **Canonical identity.** The single authoritative commit-author/committer identity for this repo is
  `bioedca@u.northwestern.edu` — a convention introduced here in §12 (the PRD does not otherwise specify a
  commit-author email). The account's other address `bioedca@gmail.com` is **not** used for repo commits.
- **Signed commits — SSH signing.** Commits *and* tags are signed with an SSH key registered to the account as a
  *signing* key, so GitHub renders the **Verified** badge. Local config: `git config user.email
  bioedca@u.northwestern.edu`, `gpg.format ssh`, `user.signingkey <ssh-pubkey>`, `commit.gpgsign true`,
  `tag.gpgsign true`; the committer email is on the account's verified-emails list so the badge resolves.
  Signature verification — not a DCO `Signed-off-by` trailer — is the trust mechanism in the solo model (a DCO can
  be layered in at scale-up, §12.3).
- **2FA required** on the `bioedca` account (TOTP/passkey) — the primary account-takeover control for a
  solo-maintained public repo.
- **app version ← git.** The app version stamped into every project file (§8 NFR-REPRO) is derived from the signed
  annotated tag via `git describe --tags` (`setuptools-scm` / `hatch-vcs`), so a `.tether` provenance stamp resolves
  to a specific verified commit and a frozen `conda-lock` (§4.1, §12.7).

**GPL-3.0 compliance & attribution.** GPL-3.0 is required to embed tMAVEN [Verma2024] (§1 license rationale). Even
though **tMAVEN is never vendored** — reference clones are algorithm-reference only (§ Source-citation conventions,
§4.3) — compliance and good scientific practice require crediting it:

- **`LICENSE`** carries the verbatim GPLv3 license text; the "or later" grant is expressed via
  <!-- REUSE-IgnoreStart -->`SPDX-License-Identifier: GPL-3.0-or-later`<!-- REUSE-IgnoreEnd --> headers and the standard recommended notice (not a separate license
  body).
- **SPDX / REUSE.** Every source file carries <!-- REUSE-IgnoreStart -->`SPDX-License-Identifier: GPL-3.0-or-later`<!-- REUSE-IgnoreEnd --> + an
  `SPDX-FileCopyrightText` header; the **REUSE** spec (`REUSE.toml` / `LICENSES/`) makes licensing file-level
  machine-checkable, enforced by a `reuse lint` hook in pre-commit and CI (§12.6, §12.9).
- **`NOTICE`** records that Tether **interoperates with and runs an isolated tMAVEN sidecar** (GPL-3.0,
  [Verma2024], pinned commit `10f4230…`) shipping under its own license in its own environment (§4.3), and credits
  Deep-LASI [Wanninger2023] and MASH-FRET [Börner2018] as algorithm references. The M9 installer that
  *bundles* the sidecar (§9 M9) must ship tMAVEN's license text alongside Tether's; the SBOM (§12.8) lists the
  sidecar as a distinct, attributed component.

**Repository metadata files** (repo-root / `.github/`):

| File | Purpose |
|---|---|
| `README.md` | What Tether is (§1), install/quickstart, the provenance-first pitch, links to docs + CONTRIBUTING + license + a `CITATION.cff` pointer. |
| `CONTRIBUTING.md` | §12.2–§12.9 in contributor prose: branch naming, Conventional Commits, running `pre-commit` + the small-fixture suite, regenerating `conda-lock`, the schema-freeze rule (§5/§9 M0), the PR self-review checklist; states the solo+CI model and the scale-up path; notes that the `bioedca@u.northwestern.edu` commit-author identity is a §12-introduced convention. |
| `CODE_OF_CONDUCT.md` | Contributor Covenant; contact `bioedca@u.northwestern.edu`. |
| `SECURITY.md` | Supported version(s); private disclosure via GitHub **private vulnerability reporting** (not public issues); notes that the scheduled dependency audit backstops the gap that Dependabot does **not** re-solve conda **lock files** (§12.8). |
| `CITATION.cff` | Machine-readable academic citation (the "Cite this repository" button): authors, title, GPL-3.0, repo URL, and `references:` linking the PRD's `[BracketKey]` upstream tools ([Verma2024], [Wanninger2023], [Börner2018], [Greenfeld2015]). Version + DOI filled at release tags (optionally Zenodo-archived at M9). |
| `.gitattributes` | Git-LFS patterns for the large-fixture tier (§8 NFR-FIXTURES) — the ≈0.9 GB movie + kinSoftChallenge assets + large `*.hdf5` benchmarks — while the **small committed fixtures stay in plain git**; `* text=auto` line-ending normalization for the 3-OS matrix on Windows-primary development. |
| `.gitignore` | Python/build artifacts, the local-only Zarr scratch pyramid (never synced/committed — §4.1/§5.1), `*.lock` experiment markers (§5.1), local working `.tether` files, env dirs, the docs build's `site/`. |
| `.github/` | PR template (§12.4), issue forms (§12.5), `dependabot.yml` (§12.8), `CODEOWNERS` placeholder (§12.3), workflow YAMLs (§12.6). |

### 12.2 Branching & merge model (GitHub Flow)

- **Model — GitHub Flow.** `main` is **always releasable and protected** (§12.3). All work happens on short-lived
  branches off `main`, opened as a PR, merged via **squash-merge**, branch **deleted on merge**. No long-lived
  `develop`/`release` branches — milestones (M0 onward; the GitHub milestone set is the roadmap of record, §9) are
  tracked as GitHub Milestones (§12.5), not git branches.
- **Branch naming.** `type/issue-N-short-slug`, optionally scoped to a milestone or FR-ID: `feat/`, `fix/`, `docs/`,
  `chore/`, `refactor/`, `test/`, `ci/`, `build/`, `perf/`, `revert/`. Examples:
  `feat/issue-123-m1-atrous-detector`, `fix/issue-124-correct-nan-guard`, `docs/issue-125-mkdocs-deploy`. The slug is
  kebab-case, ≤ ~5 words; the branch name is not load-bearing (the PR title + linked issue carry authoritative
  metadata) — it exists for at-a-glance `git branch` scanning.
- **One exception, where the branch name *is* load-bearing.** An automated agent claims an issue by atomically
  creating `agent/issue-N` — deliberately **without** a slug ([ADR-0057](adr/0057-github-native-swarm-coordination.md)).
  That ref is the mutex: `POST /git/refs` returns `201` to the first writer and `422 Reference already exists` to every
  other. A title-derived slug is not deterministic across agents, so two agents could create two different refs for one
  issue and both succeed, silently voiding the mutex.
- **Conventional Commits** [ConventionalCommits] govern **both commit messages and PR titles**: `type(scope):
  summary`. The **scope is a §4.2 module** without the `tether.` prefix — `io | imaging | fret | idealize | ml |
  analysis | gui | project` — plus cross-cutting scopes `schema | ci | deps | docs | release`. Examples:
  - `feat(imaging): à trous wavelet spot detector (FR-EXTRACT)`
  - `fix(fret): never emit NaN factor on total-correction-failure (§7.2)`
  - `feat(io)!: freeze HDF5 schema skeleton at M0` — the `!` (or a `BREAKING CHANGE:` footer) marks an
    incompatible change.
  - Footers carry traceability: `Refs: #123`, `Closes: #123`, `Milestone: M3`, `FR: FR-CORRECT`.
- **Squash-merge + linear history + delete-on-merge.** One clean Conventional-Commit per PR on `main` keeps the
  generated changelog and `git bisect` legible and ties cleanly into the version stamp (§12.7). The squash commit
  message defaults to the PR title, which is itself lint-gated (§12.6).

### 12.3 Branch protection (solo + CI-as-gate)

`main` is governed by a GitHub **repository ruleset** (preferred over the legacy branch-protection UI — rulesets
are exportable as JSON, version-history-tracked, and layer cleanly):

- **No direct pushes** — every change via PR (the `push` event to `main` is blocked for everyone, the maintainer
  included; this is what makes CI the gate).
- **Require a pull request before merging.** Required approvals = **0** in the solo model; CI, the §12.4
  self-review checklist, and its review lane are the agent merge gates. **Dismiss stale approvals on new
  commits** is pre-enabled for scale-up.
- **Require status checks to pass** before merging (required checks listed in §12.6). Branches are **not**
  required to be up to date: the merge queue tests each candidate on top of `main`, as **How the solo dev
  merges** below explains.
- **Require signed commits** — enforces the SSH-verified identity (§12.1) on everything landing on `main`.
- **Require linear history** — pairs with squash-merge (§12.2).
- **Require conversation resolution before merging** — even solo, this forces resolving every self-review thread
  and every actionable finding from the required review lane before merge.
- **Block force-pushes** and **block branch deletion** on `main`.

**How the solo dev merges.** With 0 ruleset approvals, a pull request merges only after the §12.4 review lane is
complete on the exact head SHA, and only through the repository's own **merge queue**
([ADR-0135](adr/0135-a-merge-queue-of-our-own-tests-each-pull-request-on-the-ones-ahead-of-it.md),
[ADR-0159](adr/0159-every-merge-to-main-goes-through-the-merge-queue.md)). GitHub's merge queue needs an
organization-owned repository, so the queue runs on GitHub Actions. Under explicit merge authority (per PR, or the standing authority of an approved sprint charter,
ADR-0163) the merger joins it with the full 40-character head the clean review read and the squash message (the command is in
`AGENTS.md` §Review).
The queue refuses a join at any other head, tests each pull request on top of the ones ahead of it, and squash-merges
with the API's `sha` pinned to that head, so the binding to the reviewed head holds. A commit the queue merges onto
the `main` it tested has passed the required checks before it lands; one merged onto a `main` that moved, by the queue
in the instant before its call or directly while the head carries `success`, has not, and the queue reports its own
case after the merge (ADR-0135). `main` carries no strict up-to-date rule: the queue's candidate is what
is tested. The ruleset requires the commit status **`merge-queue`**, accepted only from the queue's GitHub App, so
GitHub refuses for everyone a direct merge of a head the queue has not passed; the maintainer adds that rule after
ADR-0159 merges. A head the queue has just passed carries that status, so it can still be merged directly onto a
`main` that moved; until #1565, also when the queue passed it but did not merge it (ADR-0159). A pull request the
queue removes for a conflict or a failed check is fixed by its own worker, re-reviewed on the new head, and rejoins
under the go-ahead it already had; one that failed for a cause outside it rejoins at the same head.
**No standing "include administrators / bypass" exemption** — a rare genuine emergency uses a deliberate, logged
temporary bypass, not a permanent admin exception.

**Scale-up path (documented, not active).** If contributors join: set **required approvals ≥ 1**, uncomment a
`CODEOWNERS` mapping §4.2 modules to owners (e.g. `/src/tether/idealize/ @bioedca`), enable **require review from
Code Owners**, keep **dismiss-stale-approvals** on, and optionally add a **DCO** check. None of this changes branch
names, commit convention, or CI jobs — only the approval count and the CODEOWNERS file flip.

### 12.4 Pull requests

Small, **milestone-scoped** PRs are the unit of work (ideally one issue ↔ one PR ↔ one squash commit); WIP opens
as a **draft PR** and cannot merge. A finished PR reaches `main` only through the merge queue (§12.3, ADR-0159). The PR title is a Conventional-Commits string (§12.2) — it
becomes the squash commit and feeds the changelog. CodeQL remains enforced through code-scanning **default
setup** and the ruleset's `code_scanning` rule, not as a named status check. Agent-authored PRs also follow the
`AGENTS.md` §Review, recorded in ADR-0064: every PR requires substantive independent review, and the providers are
spent **cheapest first**, and the changed files, not the risk, decide the metered gate (ADR-0142, below). **Open as a draft** — opening ready is permitted but must record its reason, since it spends a metered provider on a diff no unmetered one has read — every required check runs on a draft, so the
diff reaches green before anything metered is asked. Then **Codex on that green diff, uncapped** — the draft by default,
or the ready PR whose reason is recorded, since what the order protects is that no metered provider reads a diff Codex
has not — until it surfaces
nothing blocking; it is the free provider, and throttling it bought nothing but slower convergence. Then the metered
gate, by the changed files (ADR-0142): a **docs-only or test-only** pull request takes no metered provider, and a fresh
posted Codex review of the final head that reports nothing actionable is its gate; a **code** pull request — and any
that changes `AGENTS.md`, `CLAUDE.md` or this document — goes ready-for-review and takes **one Greptile gate review, at the tier its changed files call for and the
maintainer's budget covers (ADR-0175),
with no actionable comments, which is the gate before merge — and when that review left findings, a fresh
posted Codex review of the final head closes the gate in its place, so a reviewed PR finishes on an unmetered read
rather than on a maintainer (ADR-0065, as ADR-0069 and ADR-0142 amend it)**. Greptile has no queue. Its `lite` tier is free on the seat's plan, so a
pull request **may** take `lite` reviews before its gate review, and `greptile_usage.py --tier` prints `base` or `plus`
for the gate review only where the changed files call for it and the budget the maintainer sets covers it; with no
budget left the gate review is `lite` (ADR-0175, replacing the seat of 50 credits a cycle and the grant of ADR-0142
and ADR-0163). Only when Greptile refuses a `lite` review too does a code
pull request take one CodeRabbit full review through the CodeRabbit queue instead, paced at one review an hour. Nothing stands in for a refused CodeRabbit, and Codex **shall not** stand in (ADR-0069). **`AGENTS.md` §Review is the operative statement of the conditions
that close is subject to, and this document deliberately restates none of them** — `CONTRIBUTING.md`
points to §Review rather than restating it (#615, recorded in ADR-0064), and the pull-request
template carries a working copy as evidence fields that defers to §Review where they differ. Four drafts of this
paragraph tried to summarise them and each admitted or refused a case the contract does not — a
restatement that is wrong in either direction is worse than a pointer, because `AGENTS.md` tells a
worker to stop when these two files disagree, so the summary strands the pull request either way. The round
ledger that used to count this is gone — ADR-0064 retired it along with the launcher that consumed it, leaving **at most
one completed review per metered provider** (ADR-0069; it was two) as a convention a worker keeps rather than a counter that publishes
labels — **Codex is
uncapped**, being unmetered. The cap bounds how many times a provider whose reads cost money or quota is made to **read the
diff**, so a request that produced
nothing — a throttle, a quota refusal, a failed run — is not that one; counting those would make the gate
unsatisfiable exactly when the provider is rate-limiting. It licenses neither a second review nor hammering: the retry
interval a refusal names **shall** be honoured. A Greptile review is billed by its tier — `lite` is free, `base` costs one credit, `plus` three and `apex` ten, and a TREX run three more — so an agent **shall not** ask for `apex` or a TREX run, which only the maintainer does (ADR-0175). Measured on the reaper change, two providers' findings barely intersected, so on load-bearing work
no single one was sufficient — the lane keeps that property while spending the metered ones deliberately.
**Metered credits are prepaid.** Greptile's paid tiers draw on credits the maintainer buys for every repository this account
works in, inside the budget he sets for this one (ADR-0175); Copilot is budgeted by the seat and is **advisory only** — it never satisfies a
leg, and a quota refusal from it means the provider **did not review**, never a pass. Exhaustion and incapacity differ: Greptile out of
credits takes its gate review at `lite`, a Greptile that refuses `lite` too sends a code PR to the CodeRabbit fallback, and CodeRabbit unavailable on that fallback **freezes the PR** — though a fair-use refusal that names a retry time
is a **wait**, not unavailability — the interval it names being a floor rather than a guarantee — and the retry is a fresh provider request that consumes no completed-review slot, since a request that produced no review is not a completed one.
Author-side review and a green or status-only
result do not satisfy the gate; *author-side* names whose judgement it is rather than which machine ran it, and what
the gate protects is that **every substantive change reaching the merge was externally reviewed** — `AGENTS.md`
§Review is the operative statement of that and of what makes it hold when the reviewed commit is not the merged one. **No provider auto-reviews a pull request opened under the current configuration** — CodeRabbit reports auto reviews
disabled, Greptile is held by `.greptile/config.json`'s `skipReview: "AUTOMATIC"`, and the GitHub Codex bot fires only on
open-for-review, draft-ready, or an `@codex review` comment — so a provider that was not asked has not declined. That
bot posts an artifact naming the head it read, which every leg requires — §Review gives the two shapes; the CLI runs locally, posts nothing and therefore
satisfies no leg — it is an author-side tool, useful before a provider is asked and recorded as none. The
one exception is a branch cut **before** that config landed: it is read from the PR's source branch, so such a branch
still auto-fires Greptile on open. That review ran regardless, so it is answered and recorded as a `lite` review of the
PR, never discarded as unsolicited.

Review evidence **survives a non-material push**, so responding to findings does not restart the gate: merging or
rebasing `main` in without conflict resolution, formatting, comment/docstring edits and ADR renumbering are
non-material — and those exceptions WIN over the material paths, which is what lets an ADR renumber-only change keep its review evidence — while executable code, scientific claims, data, schema, locks, CI/release configuration and the
governance text itself (`AGENTS.md` anywhere, `CLAUDE.md`, `CONTRIBUTING.md`, this document, `docs/adr/**`,
`.agents/**`, `docs/agents/**`, `.claude/**`, `.github/pull_request_template.md` and
`.greptile/**`, and `AGENTS.override.md` and `.codex/` anywhere) are material — the list is *every file that states a rule*, because a push that
changes what the gate requires must not keep evidence gathered under the old requirement. A material push re-arms the review, and a PR gets **at most one completed review per metered provider**, Codex being unmetered and uncapped —
needing a second usually means the issue was scoped too large. The lane does **not** stop for the maintainer: when
the metered gate's one-review cap is spent — Greptile's on a code PR, or CodeRabbit's on the fallback (ADR-0142) — a
fresh posted Codex review of the final head closes the gate instead (ADR-0065), subject to
conditions `AGENTS.md` §Review states and this document, again deliberately, does not.

That bound is a **convention a worker keeps, not a counter that publishes labels.** ADR-0064 retired the round ledger,
the `agent:round-*` / `agent:review-capped` / `agent:gate-blocked` labels and the launcher that consumed them, after
`git ls-remote` showed the launcher had issued **one** review round in its life and the advance half none at all: the
mechanism the cap was said to rest on had never run, so the cap was already a convention and only the bookkeeping was
real. What replaces it is the property that made it enforceable in the first place — a worker is short-lived — plus
each vendor's own ceiling, and a merged history that is auditable after the fact. A quota refusal from any provider means the provider
**did not review**, and never counts as a pass.

Blocking is decided on the **severity axis only**: CodeRabbit `Critical`/`Major`, Codex `P1`, **Greptile `P1`** — its
badges use the same P-scale as Codex, so they map straight across, and a review the seat paid a credit for must not be
answerable entirely by deferral — plus anything reaching secrets, unlicensed data, a frozen oracle or tolerance, the §5
skeleton without an ADR and version bump, or a CodeQL alert — and anything that falsifies a claim the PR itself
introduces. CodeRabbit renders three independent things on
a finding, and only one is the severity: a **domain** (`Functional Correctness`, `Maintainability & Code Quality`, …),
a **severity** (`Critical`, `Major`, `Minor`), and a machine marker (`cr-indicator-types:potential_issue`). The
marker is a *category*, not a level — it appears on `Minor` and `Major` alike — so it never promotes a `Minor` to
blocking. An earlier revision of this list read `Critical`/`Major`/`Potential issue`, mixing the two axes and leaving
every `Minor` ambiguously blocking.

Every other finding is deferred to one follow-up issue per PR and its thread resolved with that link; fixing
non-blocking findings in the same PR is a scope breach, and a deferral must never point at an issue that does not
exist. When a **selected** provider reports that a change has nothing to review for that PR at the head it read —
including Codex's 👍 reaction, its documented form of "no suggestions" — that statement satisfies its leg, quoted and
never substituted by the author or any other commenter. **Exhaustion is not incapacity**: a provider with no budget
left has not reviewed. Greptile out of credits reviews at `lite`, and one that refuses `lite` too sends a code PR to the CodeRabbit fallback; **CodeRabbit unavailable there
freezes the PR**, because it is then the metered gate and an unavailable provider is not a spent cap — it reviewed
nothing, so nothing opens the unmetered close. **Throttled is not unavailable**: CodeRabbit's fair-use
limit is adaptive, and a refusal that names when the next included review is due is a wait — wait it and ask again,
which costs no round and no request — and never accept the usage-based-billing offer that accompanies it, since that is
the maintainer's spending decision. The elapsed interval is necessary but **not sufficient**: the `CodeRabbit` commit
status reads `pending` while a review is in flight, and a re-request sent then destroys the running review, so the
status **shall** be read before every ask. Human sign-off is required for releases,
tags, signing changes, and any new scientific claim or citation; everything else merges without it.

`.github/pull_request_template.md` carries the **self-review checklist** — the human-judgment gate in the solo model:

- [ ] Tests added/updated for the change; they run on the **small committed fixtures** (§8 NFR-FIXTURES) and pass
      on the 3-OS matrix.
- [ ] **Data policy respected** — no raw/private/unlicensed data or large data in ordinary Git; issue-authorized,
      redistributable fixtures use named small or LFS/gated paths with license and provenance (§8, §12.9).
- [ ] **conda-lock updated** if dependencies changed — base, **isolated tMAVEN sidecar**, and/or
      **isolated deep** lock, kept distinct (§4.1/§4.3); `conda-lock-verify` is green.
- [ ] **Schema freeze respected** — no structural change to the §5 HDF5 skeleton frozen at §9 M0; only additive
      *data* (`schema-guard` green; a legitimate structural change carries an ADR + an explicit schema-version
      bump, §12.6/§12.7).
- [ ] **Provenance / NFR-REPRO** — any new analysis stamps parameters + app version + provenance into the project
      file (§8 NFR-REPRO); app version resolves from `git describe` (§12.7).
- [ ] **Default parameters** — any new tunable is registered in the **§11.2** table (single source of truth), not
      hardcoded inline.
- [ ] **No secrets** committed (`secret-scan` green; mirrors push protection — §12.8/§12.9).
- [ ] **SPDX header present** on every new source file (`GPL-3.0-or-later`); `reuse lint` green (§12.1/§12.9).
- [ ] **Docs updated** (docs pages / docstrings); if a resolved decision changed, the PRD and/or an ADR is updated in
      the same PR (§12.7).
- [ ] **Conventional-Commits** PR title; breaking changes carry `!` / `BREAKING CHANGE:` (§12.2).
- [ ] CodeQL clean; the risk level is recorded and the review lane complete for the final head SHA (§12.3).

### 12.5 Issue tracking & project planning

**All work is tracked as GitHub Issues**, linked by the `Closes #N` footer (§12.2) so the issue ↔ PR ↔ commit ↔
FR/milestone chain is queryable.

Concurrent automated work follows [ADR-0057](adr/0057-github-native-swarm-coordination.md) as
[ADR-0163](adr/0163-sprint-projects-run-with-a-coordinator-and-the-maintainer-decides-on-the-decision-desk.md)
amends it: **GitHub is the source of truth for claims, queues and merges, and no agent bypasses it.** New claims still originate only from authenticated
maintainer-approved `status:ready` scope, bound to the SHA-256 of the exact title/body snapshot approved — but the
claim itself is one atomic `POST /git/refs` creating `agent/issue-N`, so ownership needs no election, no lease, no
TTL and no heartbeat. Eligibility is a precondition of the claim, never a consequence of winning the race.

Each claim carries a **server-assigned generation** (a repository-activity `id`, which no request parameter can
set), revalidated immediately before every authoritative write so a superseded worker's late write is refused
rather than silently applied. A scheduled CI reaper reclaims dead claims unattended — the failure mode that froze
the ADR-0052 run was a lease that only a sleeping human could renew.

Every worker is a peer: it claims one issue, works one isolated worktree/branch/PR, opens the review lane on a draft,
and hands off. The join to the merge queue — bound to the reviewed head, §12.3 — is made at the **end** of that
lane, never on the draft, since the mandatory review gate — CodeRabbit, or the Codex close
when its cap is spent (ADR-0065) — is not a required check and nothing else would hold the merge. Completing the lane
is **not** what authorises the arming: clearing the gate and having authority to merge are separate, the second is
per-PR or an approved charter's, explicit, and never inferred from the first, and a worker who finishes the lane without it records that
the gate is satisfied and hands off. No agent waits on another, and no agent merges on another's
behalf. ADR-0052's coordinator, leases, run records and guarded-merge monopoly are retired, not merely superseded.

**Sprint projects** ([ADR-0163](adr/0163-sprint-projects-run-with-a-coordinator-and-the-maintainer-decides-on-the-decision-desk.md)).
The maintainer may run the work as sprint projects: one coordinator agent and as many worker threads as its issues allow on a
charter of approved issues and a path fence, up to four sprints at a time, one in each lane, with fences that do not overlap. The coordinator
grooms, asks and dispatches; it never claims for a thread or bypasses a claim, a review or the queue. The maintainer
decides on the [Decision Desk](https://claude.ai/artifact/VGMheabbmZe7Punajoi4SP), and an answer binds to the exact
issue hash or head its card names; the coordinator records an approved issue as the same approval marker above. An
approved charter carries standing merge authority for its in-fence pull requests that clear the review lane, except
a §5 schema change, a new ADR and the human sign-offs. Every push, merge, comment and approval on the repository goes
through `bioedca` under the maintainer's authorization. `AGENTS.md` §Sprint projects and the Decision Desk is the
operative statement.

**Label taxonomy** (prefixed namespaces, so labels group and filter cleanly):

| Namespace | Values |
|---|---|
| `type:` | `bug`, `feature`, `refactor`, `docs`, `test`, `chore`, `ci`, `perf`, `question`, `validation-oracle-failure` (a dedicated type for a §8 NFR-VALID oracle regressing) |
| `area:` | one per §4.2 module — `io`, `imaging`, `fret`, `idealize`, `ml`, `analysis`, `gui`, `project` — plus `schema`, `sidecar`, `packaging`, `docs` |
| `priority:` | `P0` (blocker), `P1`, `P2` (nice-to-have) |
| `status:` | `backlog`, `ready`, `in-progress`, `in-review`, `blocked`, `done` (mirror the board columns) |
| `agent:` | `claude`, `codex`, `copilot` — the claiming lane, written by `claim.py` as a **mirror** of the claim ref, never as the lock; `human` (reserved for the maintainer, not claimable); `needs-amend` (one AMEND session is owed); `conflicted` (the PR is `DIRTY` and needs a person) |
| `size:` | `XS`, `S`, `M`, `L` — the diff budget in added lines, 50 / 150 / 400 / 900, excluding lockfiles and generated files. There is no rung above `L`; work that does not fit is `needs:split` |
| `risk:` | `low`, `standard`, `high` — how much scrutiny the item deserves, and so whether a metered credit is worth spending on it. It **routes no provider**: every item walks the one lane (§12.4) |
| `needs:` | `split` (over the diff budget), `adr` (an ADR is required in the implementation PR) |
| `blocked-by:` | `issue` (another open issue here), `maintainer` (a decision), `external` (an upstream or third party) — the *reason* a `status:blocked` item is blocked |
| standalone | `preauth` (covered by the standing pre-authorization scope), `good-first-issue`, `security`, `help-wanted`, `dependencies` (applied by Dependabot) |

There is **no `milestone:` label namespace** — an earlier revision of this table specified one, but none was ever
created and GitHub Milestones alone carry the milestone set; a mirrored label set would be a second thing to keep in
step.
`size:`, `risk:`, `needs:` and `blocked-by:` are applied at **grooming**, not by the issue forms: a form's `labels:`
list is static, so it cannot encode a per-issue judgement (§12.5, ADR-0053).

**Roadmap milestones → GitHub Milestones.** Each roadmap milestone (M0, M0.5, M1 …, and every later one) is a
GitHub Milestone, and that milestone set is the roadmap of record (§9). A milestone's description names the §9 rows
it discharges and the evidence each needs, as a markdown checklist, and it closes when every named row has that
evidence bound to a commit on `main` (§9). M0–M9's descriptions embedded the acceptance criteria of the dated
milestone table §9 used to carry; those criteria now live by capability in §9.3, and §9.7 maps each M0–M9 label to
them. M10 tracks post-1.0 documentation and community work; M11 onward are defined by their own descriptions. An
issue is filed per criterion (or coherent group) and assigned to that Milestone, so milestone progress is the sign-off
checklist. M0's "schema freeze" and M0.5's "freeze the §11.2 idealization-parity tolerance" were explicit checklist
items, since later milestones gate on them (§9.2).

**Project board — GitHub Projects (v2)**, a single board with columns **Backlog → Ready → In progress → In review
→ Done** (the `status:` labels mirror the columns). Custom fields: `Milestone` (the GitHub Milestone), `Area` (§4.2
module), `Priority`, `FR-ID`. The board is filtered by milestone to drive each increment.

**Issue templates** (`.github/ISSUE_TEMPLATE/`, YAML issue forms) are the structured backlog admission layer
defined by [ADR-0053](adr/0053-structured-backlog-intake-gates-swarm-admission.md). Every public form auto-labels
exactly one `status:backlog` and none auto-labels `status:ready`. Work-producing forms
(`bug.yml`, `docs.yml`, `feature.yml`, `maintenance.yml`, and `validation-oracle-failure.yml`) require testable
acceptance criteria, dependencies/blockers (`none` is valid), execution autonomy, related-work/file overlap
(`none` is valid), and a one-PR scope/non-goals statement. Every form requires standardized attestations for
duplicate search, private security reporting, secrets, and private/raw/unlicensed/user/lab data.

`maintenance.yml` covers chore, CI, test, refactor, and governance intake while blank issues remain disabled. It
starts as `type:chore`; maintainers may correct the type during grooming. `validation-oracle-failure.yml` records
the §8 NFR-VALID oracle (a–g), §9 gate, fixture tier, measured-vs-§11.2-tolerance numbers, and suspected module; it
alone also auto-labels `priority:P0`. Ordinary forms assign no priority. `question.yml` is non-worker intake: a
question may remain `status:backlog`, but can never become ready or swarm-eligible without conversion to a separate
work issue. Milestone selectors include M10. `config.yml` keeps blank issues disabled and routes security reports
to the SECURITY.md private-advisory flow (§12.8), never public issues.

### 12.6 Continuous integration (GitHub Actions)

CI is the merge gate. Workflows live in `.github/workflows/`; a composite action
`.github/actions/setup-env/` is the single source of truth for env setup, reused by `ci.yml`, `schema-guard`,
`docs`, and `release.yml`.

**Reproducible env from the committed lock (pin-and-hold, not track-latest).** CI **restores** the committed,
multi-platform `conda-lock` (`linux-64`, `osx-64`/`osx-arm64`, `win-64`) — it **never solves the environment
fresh**. The lock is the single source of truth (§4.1); CI does `pip install -e . --no-deps` so the lock — not
pip's resolver — owns every dependency. A re-lock is a **deliberate** developer action committed as its own PR
(validated by `conda-lock-verify`). The **sidecar** has its own `sidecar/conda-lock.yml` (PyQt5 + `numpy<2`, the
trimmed tMAVEN `install_requires` subset — `biasd` omitted, `numba` upper-bounded, §4.1/§4.3); it is **never**
merged into the base lock and is exercised in a **separate job** so the base stack's modern numpy and the sidecar's
`numpy<2` never share a process — exactly the isolation §4.3 mandates.

**3-OS matrix.** `os: [ubuntu-latest, macos-latest, windows-latest]` × **one pinned Python** (the lock's version,
inside Numba's supported window — §4.1). Note `macos-latest` runners are now Apple Silicon (**arm64**), so
`osx-arm64` is the CI-exercised mac platform; `osx-64` (Intel mac) is **not on the required matrix**: its installer
is built and install-smoked on `macos-15-intel` (the `macos-13` runners are retired) by the advisory `packaging.yml`
and the tag-triggered `release.yml`, a decision recorded in [`docs/validation.md`](validation.md#the-validation-suite). Under pin-and-hold the matrix is "tested-against" on a single Python, not
a range; a "next-Python readiness" canary, if ever wanted, is added as a **non-required** `allow-failure` leg, not
a second required pin.

**Headless Qt / napari.** GUI tests run with `QT_QPA_PLATFORM=offscreen` everywhere and, on Linux, wrapped in
**xvfb** (napari/OpenGL paths still want an X server even offscreen); `NAPARI_ASYNC=0` + a headless-safe GL. The
embedded napari panel (§4.1; M0 acceptance "TIFF opens and displays in napari") is smoke-tested by opening the
**small committed** big-endian TIFF slice, instantiating the viewer, asserting layer/dtype/shape, and tearing
down; the keyboard **focus contract** (§7.3 FR-ROUNDTRIP) is tested at the controller/event-filter level
headlessly (no pixel assertions). These are marked `@pytest.mark.gui` so they select/skip per leg.

**Sidecar parity job (`sidecar.yml`).** Separate env from `sidecar/conda-lock.yml`; runs the **M0.5 vbFRET
round-trip** (drive `tmaven.maven.maven_class` headless → export SMD → assert it opens) and asserts vbFRET on the
small fixtures + consensus VB-HMM / ebFRET on the committed ≥ 50-molecule SMD (`example-data/tmaven-model/
model-source-smd-281mol.hdf5`) meet the **§11.2 idealization-parity tolerance** (state count ≥ 90% exact, per-state
|ΔE| ≤ 0.02, Viterbi ≥ 95%, relative ΔELBO ≤ 0.01). The tolerance is a **frozen input ratified once at M0.5
(§9)** — CI asserts *against* the frozen numbers, never recomputes them; because tMAVEN self-reseeds, CI uses
statistical tolerance (never bit-exactness) over seed-averaged replicates. The job drives headless `maven_class`
only: the IPC-bundled-sidecar escalation is not built ([ADR-0006](adr/0006-sidecar-ipc-escalation.md), §4.3, §10),
so there is no fallback path for it to exercise.

**schema-guard — the M0 freeze gate (strongest governance fit).** M0 freezes the full HDF5 group skeleton + the
specific fields (§5/§9 M0): `molecule_id` UUID + `molecule_key`, the `/labels` provenance fields, the metadata-only
`/movies` signature, condition-key + provisional fields. `schema-guard.yml` dumps the schema the code declares
(`scripts/dump_schema.py`, the same builder that writes a fresh `.tether`) and **diffs it against a committed golden
manifest** `schema/schema_frozen.json`:

- **Additions** (new group / dataset / attribute; the editable category list + integer↔category lookup are additive
  *data* under the already-declared `/conditions`, §5.1) → **pass**.
- **Removals, renames, dtype/shape/identity changes** to a frozen field → **fail**, naming the offending field —
  protecting `molecule_id`/`molecule_key`/`/labels` provenance/movie-signature from silent drift.
- The **schema version stamp** must be present and **monotonic** (the guard refuses a decrement, mirroring §5.4
  "refuses files newer than the app"). A deliberate structural change updates the golden manifest in the same PR
  with an explicit `schema-change:` footer + an ADR (§12.7), making structural change loud and auditable.

A cheap bonus check folded into `ci.yml` (high-value for §8 NFR-REPRO): write a `.tether`, re-open it, assert the
version stamp + frozen fields survive the round-trip.

**Default tier vs gated large-fixture tier (§8 NFR-FIXTURES).** Default CI runs **only the small committed
fixtures** — the cropped UCKOPSB slice + a few molecules + the ≥ 50-molecule curated SMD — covering M0 napari open,
M2 round-trip/histogram smoke, and M6 consensus/ebFRET parity. The **gated tier** (`large-fixtures.yml`,
`workflow_dispatch` + weekly `schedule` + a `large-fixtures` PR label only) LFS-pulls the ≈0.9 GB UCKOPSB movie +
kinSoftChallenge slice and runs the **M1 extraction-vs-Deep-LASI** acceptance and the **M8 kinSoftChallenge**
kinetics check (advisory until the slice is acquired, §9 M8). It is **never a required check**, so a contributor
without the big blobs is never blocked; default jobs use `lfs: false` / sparse checkout to avoid the 0.9 GB pull.
The deep/GPU M8 validation (RTX 4060 floor) cannot run on hosted runners — it is `deep-gpu.yml`, a
`workflow_dispatch` job targeting a self-hosted GPU runner (or stays local-only, advisory), outside the required set,
consistent with "GPU optional add-on" (§8 NFR-XPLAT). It installs the documented, unpinned CUDA torch wheel at run
time (the committed `deep/conda-lock.yml` stays CPU-only, ADR-0047) and runs the same `-m deep` train-smoke as the
CPU `deep.yml` leg, exercising the `device="cuda"` path.

**Required status checks (branch protection, §12.3):**

| Check | Active from | Covers |
|---|---|---|
| `lint` (ruff lint + format) | M0 | §4.1 ruff |
| `test (ubuntu-latest / macos-latest / windows-latest)` | M0 | 3-OS matrix on small committed fixtures |
| `pre-commit` | M0 | §12.9 hooks mirrored in CI |
| `commitlint` (PR-title / Conventional-Commits) | M0 | §12.2 |
| `secret-scan` (gitleaks; mirrors push protection) | M0 | §12.8/§12.9 |
| `conda-lock-verify` (locks ↔ sources, base + sidecar + deep) | M0 | pin-and-hold integrity §4.1/§4.3 (deep stack from M8) |
| `schema-guard` | M0 | additive-only HDF5 freeze §5/§9 M0 |
| *(CodeQL — **not** a required status check; enforced by the ruleset's separate `code_scanning` rule, §12.8)* | M0 | static analysis §12.8 |
| `docs-build` (`zensical build --strict`) | M0 | §4.1 / §8 NFR-PKG |
| `sidecar / parity` | M0.5 | §11.2 idealization-parity tolerance (advisory before M0.5) |

`large-fixtures.yml`, `deps-audit.yml`, and `scorecard.yml` (§12.8) are **scheduled/manual, not required**.

**Hardening (every workflow).** Each `uses:` is pinned to a full **40-char commit SHA** with a `# vX.Y.Z` comment
(never a moving tag); top-level `permissions: { contents: read }`, elevated per-job only where needed
(`security-events: write` for CodeQL; `pages: write` + `id-token: write` for docs deploy; `contents: write` +
`id-token: write` + `attestations: write` for the release; `issues: write` for the audit). `concurrency: { group:
${{ github.workflow }}-${{ github.ref }}, cancel-in-progress: true }` cancels superseded runs, while each run on
the literal `refs/heads/main` in `ci.yml`, `sidecar.yml` and `schema-guard.yml` has an independent group so a
later run cannot cancel or replace it (#1265, with manual sidecar dispatch applying the rule at the parity
job after a case-sensitive ref check), and `release.yml` disables cancellation to let installers finish.
`setup-micromamba`'s `cache-environment` is keyed on the lock hash + OS + Python, with separate base/sidecar cache
namespaces; pin-and-hold means the lock rarely changes, so hit-rate is high and a lock bump cleanly invalidates it.

### 12.7 Releases & versioning (SemVer)

- **SemVer** [SemVer]: `0.x.y` through the capability milestones M0–M8, **1.0.0 at the signed `v1.0.0` tag**, which
  the milestone that owns release acceptance cuts once the validation suite (§9.5) passes. The Conventional-Commit →
  bump map feeds the automated changelog/release tooling (`git-cliff` / `release-please`):

  | Commit type | Pre-1.0 (0.x.y) | Post-1.0 | Changelog section |
  |---|---|---|---|
  | `fix:` | patch | patch | Bug Fixes |
  | `feat:` | minor | minor | Features |
  | `feat!:` / `BREAKING CHANGE:` | minor (documented as breaking) | **major** | ⚠ Breaking Changes |
  | `perf:` | patch | patch | Performance |
  | `docs/test/ci/build/chore/refactor:` | no release bump (changelog "Internal") | same | — |

  *Superseded by [ADR-0067](adr/0067-github-releases-are-the-only-change-record.md) for the changelog grouping:
  Documentation, Refactoring, Build & packaging and CI have their own sections; Internal holds `test` and `chore`.
  The bump columns are unaffected.*

- **Milestone → tag.** Each release checkpoint is cut as an **annotated, SSH-signed** tag `vMAJOR.MINOR.PATCH`
  (e.g. `v0.3.0` at M3, `v1.0.0` at the stable release). A GitHub milestone that is not a release checkpoint cuts no
  tag, because any `v*` tag triggers `release.yml` and publishes a Release. The **base, sidecar, and deep locks are
  frozen at each such tag** per pin-and-hold (§4.1) — the tag is the single point where all three are snapshotted for
  the release.
- **`CHANGELOG.md`** is **generated from commit history**, never hand-edited (so squash titles must be clean
  Conventional Commits — §12.2/§12.6).
  *Superseded by [ADR-0067](adr/0067-github-releases-are-the-only-change-record.md): GitHub Releases are the
  only change record; there is no committed `CHANGELOG.md`.*
- **Release pipeline (`release.yml`, triggered by pushing a signed `v*` tag; its `verify` job enforces the
  `vMAJOR.MINOR.PATCH` form, optionally with a `-<prerelease>` component, and rejects any other tag):**
  1. **verify-tag** — assert the tag is signed + annotated, on `main`, and all three locks are committed and clean;
     re-run the full required suite as a gate.
  2. **build-installers** (3-OS matrix) — **constructor** installers (§4.1, §8 NFR-PKG, §9 M9) bundling the
     **trimmed/pinned sidecar** (no install-time git/network; `biasd` omitted; numba bounded — M9 acceptance);
     installer + checksum on every platform. The installers are **not OS-code-signed** (ADR-0059): SignPath
     Foundation declined enrollment and Apple Developer ID is out of budget, so the integrity anchor is the
     SHA-256 manifests plus the build-provenance attestation in step 3. Stamp the app version from the git tag
     (`git describe`) so it flows into the project file (§8 NFR-REPRO).
  3. **provenance** — generate an **SBOM** (CycloneDX, via Syft) over all released env stacks; SHA-256 checksums for every
     installer; publish the **base, sidecar, and deep locks** as release assets (any release is
     exactly re-creatable); attach **build-provenance + SBOM attestations** (`actions/attest-build-provenance`,
     `actions/attest-sbom`; `id-token: write` + `attestations: write`; free for public, verifiable with
     `gh attestation verify`).
  4. **changelog** — auto-generate from Conventional Commits since the previous tag into `CHANGELOG.md` + the
     Release body.
     *Superseded by [ADR-0067](adr/0067-github-releases-are-the-only-change-record.md): the Release body only,
     diffed against the previous stable tag for a stable release, with its own section list.*
  5. **publish** — create the GitHub Release; upload installers + checksums + SBOM + all three lock files. (A
     conda-forge feedstock is an optional later follow-on, not required at first 1.0.0.)
- **Docs deploy.** Zensical builds the site in CI on every PR (`docs-build`, required), and it is **deployed on
  release** to GitHub Pages (versioned via the Zensical fork of `mike`, ADR-0161), satisfying §4.1 / §8 NFR-PKG.
- **ADRs.** Architecture Decision Records under `docs/adr/` (MADR, `NNNN-title.md`) home the ~50 resolved PRD
  decisions (the v1.1/v1.2 audit resolutions) so rationale survives prose harmonization; any **schema-structure
  change** (which `schema-guard` blocks without one — §12.6) **requires an ADR**. The PRD lives in-repo under
  `docs/` and changes only via PR under the full §12.3 ruleset, so the spec is versioned, reviewed, and signed
  exactly like code.

### 12.8 Security & supply chain

Everything below is **free for this public repo** (the listed capabilities are paid only for private/internal
repos, which does not apply).

- **CodeQL code scanning.** **Default setup** is recommended for the solo dev (GitHub auto-detects Python — pure
  Python, `build-mode: none`, no compiled step — manages the analysis YAML, auto-updates query packs; runs on PR,
  push to `main`, and a weekly schedule). Switch to **advanced setup** (committed `codeql.yml`) only to add the
  `security-and-quality` suite or align triggers. CodeQL scans Tether's own `tether.*` packages (§4.2) — the
  `numpy<2` tMAVEN sidecar is not vendored (§4.3), so CodeQL never scans tMAVEN internals. The ruleset's separate
  code-scanning rule blocks new high/critical alerts (§12.3). CodeQL is a scanner, not a substitute for any
  required author, AI, human, or domain review.
- **Secret scanning + push protection.** Both **enabled**. Push protection blocks a recognized secret **at `git
  push`** before it reaches the public remote (the critical control for a public repo — a leaked-then-deleted
  secret on a public repo must be treated as compromised). Repo-level **custom patterns** can be added for any
  lab-/Northwestern-specific token; default to none until a concrete pattern exists. **Bypass policy:** the default
  is to **remediate** (remove + rotate), bypassing **only** for a verified false positive (e.g. a fixture string
  that merely matches a pattern), with the reason recorded; every bypass is logged and reviewed.
- **Dependabot — what actually applies (`.github/dependabot.yml`):** watches **`pip`** (any pip-installable deps —
  `pyproject.toml`/`requirements*`, docs toolchain deps except the Git pin of `mike`, CI test extras) and **`github-actions`** (keeps SHA-pinned actions
  current via grouped weekly PRs). All three Dependabot capabilities are enabled: **alerts** (GHSA/CVE vs the
  dependency graph), **security updates** (auto-PR a vulnerable dep to a fix), and **version updates** (grouped,
  weekly, Conventional-Commit prefixes so squash titles stay compliant).
- **CRITICAL — Dependabot does *not* re-solve the conda lock files.** As of its GA on **2025-12-16** Dependabot
  supports a **`conda` ecosystem** for **`environment.yml` version updates** — but it does **not** update
  **conda *lock files*** (`conda-lock.yml`), and does not handle private registries or vendoring. So it cannot
  re-solve or bump the committed base `conda-lock.yml`, isolated `sidecar/conda-lock.yml`, or isolated
  `deep/conda-lock.yml` (§4.1/§4.3). Each has a tracked `environment.yml` input, but Dependabot is intentionally not
  configured to mutate it because it cannot regenerate the paired lock. All three stacks remain deliberate human
  re-locks, not Dependabot targets. Do not
  represent the lock files as Dependabot-monitored. The stacks are governed by **(a)** the pin-and-hold
  deliberate-bump policy with a human-authored re-lock PR validated by `conda-lock-verify`, and **(b)** the
  scheduled advisory `deps-audit.yml` job over locked PyPI packages; it opens a tracking issue on a CVE rather
  than auto-PRing into a frozen lock.
- **SBOM + artifact attestations** on the M9 release path — see §12.7 (CycloneDX SBOM + build-provenance/SBOM
  attestations binding each artifact to the exact workflow + commit; the SBOM is also the natural place to record
  the bundled-but-unvendored tMAVEN sidecar for GPL attribution, §12.1). GitHub's repo **SBOM export**
  (dependency-graph) is kept available for the dependency-level bill of materials.
- **OpenSSF Scorecard** (`scorecard.yml`, optional, free for public) audits the repo's own supply-chain posture
  (token permissions, pinned dependencies, branch protection, signed releases) and uploads results to the
  code-scanning tab; SHA-pinned like every action. Note some checks (e.g. **Signed-Releases**, which looks for
  detached artifact signatures) may not score perfectly even with attestation-based provenance, so Scorecard stays
  **advisory, not required**.
- **Private vulnerability reporting (PVR)** — **enabled** (Settings → Code security): researchers file privately
  via "Report a vulnerability", opening a draft repository security advisory; `SECURITY.md` points at this flow with
  `bioedca@u.northwestern.edu` as fallback. The dependency graph (free, on) underpins both alerts and SBOM export.

**Free-vs-paid summary (this public repo):**

| Capability | Status |
|---|---|
| CodeQL (default or advanced) | **Free** (paid for private/internal) |
| Secret scanning + push protection (+ custom patterns) | **Free** (paid "Secret Protection" for private/internal) |
| Dependabot alerts / security updates / version updates | **Free** |
| Dependency graph + SBOM export | **Free** |
| Private vulnerability reporting + security advisories | **Free** |
| Artifact attestations (build provenance + SBOM, CycloneDX/SPDX) | **Free** (needs `id-token`/`attestations: write`) |
| OpenSSF Scorecard action + badge | **Free** |
| Branch protection / rulesets, required checks, required signed commits | **Free** |
| **conda / conda-lock** Dependabot coverage | **conda `environment.yml` supported (GA 2025-12); `conda-lock.yml` NOT covered** — locks follow pin-and-hold (§4.1) + scheduled `pip-audit`/`safety` (§12.8) |

### 12.9 Pre-commit & local hooks

The **pre-commit framework** runs the same checks locally (on commit) and in CI (the `pre-commit` required job,
§12.6), so what blocks a push also blocks a PR:

- **ruff** — lint *and* format (replaces black/flake8/isort).
- **trailing-whitespace**, **end-of-file-fixer**, **check-yaml**, **check-merge-conflict**.
- **check-added-large-files** — blocks an accidental big-movie/benchmark commit into plain git (it must go to the
  LFS / gated tier — §8 NFR-FIXTURES); threshold tuned to sit **above** the small committed fixtures and **below**
  the large tier.
- **secret scan** — **gitleaks** (or `detect-secrets`), mirroring GitHub push protection so a secret is caught
  before it reaches the remote (§12.6/§12.8).
- **conda-lock up-to-date** — verifies the committed base lock, the separate sidecar lock, *and* the isolated
  `deep/` torch lock (§4.1/§4.3; deep from M8) are in sync with their `environment.yml` sources (no drift between
  intent and lock).
- **SPDX / REUSE** — `reuse lint` + a fast SPDX-header presence hook (§12.1).
- **commitlint / Conventional-Commits** on the commit message (and the PR title in CI — §12.2).

### 12.10 Bootstrap at M0 & threading through milestones

Governance is **established whole at M0** and then enforced continuously — no calendar dates, only capability gates
(mirrors §9 and the GitHub milestone set).

**M0 bootstrap checklist** (all part of the §9 M0 "Foundation" deliverable):

- Repo `github.com/bioedca/tether` created public + GPL-3.0; SSH signing key + 2FA + verified-email configured
  (§12.1); the `main` ruleset enabled (no direct push, required checks, signed commits, linear history,
  conversation resolution, no force-push/delete — §12.3).
- `ci.yml` (lint + 3-OS test + pre-commit + commitlint + secret-scan + conda-lock-verify + docs-build), `codeql.yml`
  (or default setup), `schema-guard.yml` (**freeze goes live** against the M0 golden manifest), and `dependabot.yml`
  (pip + github-actions) all green on 3 OSes.
- Secret scanning + push protection + private vulnerability reporting enabled; `deps-audit.yml` + (optional)
  `scorecard.yml` scheduled.
- Repo metadata + `.github/` scaffolding landed (§12.1): LICENSE, README, CONTRIBUTING, CODE_OF_CONDUCT,
  SECURITY.md, CITATION.cff, NOTICE, `.gitattributes` LFS, `.gitignore`, PR template + self-review checklist, issue
  forms, labels, GitHub Milestones M0–M10 (M0–M9 carrying the acceptance criteria that now live in §9.3, mapped by
  §9.7), Projects-v2 board, pre-commit config.
- **M0 acceptance additions:** branch protection rejects a PR with red CI; a signed/verified commit lands on
  `main`; `schema-guard` fails a deliberately structure-breaking schema change (§9 M0).

**Per-milestone governance touchpoints** — every GitHub Milestone, M0–M18:

| Milestone | Governance touchpoint |
|---|---|
| **M0** | All of the above established; schema-guard freeze live; CI green on 3 OSes. |
| **M0.5** | `sidecar / parity` becomes **required** (vbFRET round-trip + the §11.2 parity row frozen with measured numbers); M2/M6 parity checks inherit the frozen row by reference (§9.2). |
| **M1/M2/M3/M6** | §9.3 acceptance bars become `@pytest.mark`-tagged tests in the **default (small-fixture) tier**; M1 full-movie extraction + M8 kinetics live in `large-fixtures.yml`. **M3** adds the batch-runner + perf-budget (§8 NFR-PERF / §11.2) and the bleach-frame parity (§8 NFR-VALID (g)) checks. |
| **M4, M5, M7** | No new gate; the standing gates hold. M5's ranker ship-bar (§9.5 (d)) runs on the required matrix. |
| **M8** | The third, isolated `deep/conda-lock.yml` stack (ADR-0047) with its own `deep.yml` (CPU) and `deep-gpu.yml` (manual, self-hosted CUDA) workflows — **not** required checks; the kinSoftChallenge oracle (§9.5 (c)) is `large` and advisory. |
| **M9** | `release.yml` produces the 3-OS bundled installers (unsigned — ADR-0059) + frozen `conda-lock`s + SBOM + attestations + auto changelog, and `docs.yml` deploys; the pipeline is exercised on pre-release tags (`v1.0.0-rc1`, `v1.0.0-rc2`); ADR-0010's deferred standalone-tMAVEN GUI leg is part of M9 acceptance (met under #543). The stable `v1.0.0` tag is not cut here. |
| **M10** | Post-1.0 documentation and community work; it opens when release acceptance (M18) closes. |
| **M11** | The agent coordination layer: the atomic claim-ref mutex and its reaper (`.agents/bin/claim.py`, `agent-reaper.yml`; ADR-0057) and the draft-first review lane (ADR-0062–ADR-0065). It coordinates writers, not reviews (ADR-0064). |
| **M12** | Write safety on the project store and the multi-movie append (§9.6); the schema freeze holds — `schema-guard` green, and `SCHEMA_VERSION` changes only through a versioned, ADR-recorded step with its migration test (§5.4, §9.2, §12.6; the first, to version 2, is ADR-0136). |
| **M13** | The in-app updater verifies a download against its build-provenance attestation before handing off to the OS installer (ADR-0060). |
| **M14–M17** | The unified GUI shell and its extraction, curation and analysis sections: durable coverage is committed `pytest-qt` tests run headless on the required 3-OS matrix. Each of M14–M17 discharges the §9.6 criteria it carries; §9.6 names the issue that carries each one. |
| **M18** | Release acceptance: one evidence artifact per §9.5 oracle bound to the release commit, a forced full `sidecar` run on that commit, recorded clean-machine passes on three OSes, then SemVer **1.0.0** cut from a signed `v1.0.0` tag through `release.yml`. |

The **schema-guard** gate persists from M0 through every later milestone, mechanically enforcing the §5/§9-M0
invariant that the schema is **additive-only**: a later milestone adds data freely, and changes structure only
through a versioned step that raises `SCHEMA_VERSION` with an ADR, the regenerated golden manifest and the
backup-and-migrate test (§5.4, §9.2, §12.6).

---

## Appendix A — Input formats

Real lab files used as reference fixtures live under `example-data/`. Properties below are the on-disk values for
the reference acquisitions.

| File | Format | Key contents |
|---|---|---|
| Movie `*.tif` | multi-page TIFF, 512×512, 16-bit **big-endian** (byteorder `>`), uint16, 1700 frames, ≈0.9 GB (512·512·1700·2 = 891 MB, uncompressed), photometric min-is-black | raw dual-view TIRF movie; `tifffile.memmap` → O(1) frame access |
| `*.tmap` | MATLAB v5 `.mat` (≈4 MB), variable `m` = 1×2 | dual-view channel mapping / registration transform (Appendix E, Stages 6–10) |
| `*.tdat` | MATLAB v7.3 (HDF5, ≈37 MB), struct `temp` with `TIRFdata` channel objects (`MATLAB_object_decode=3`, `#refs#`/`#subsystem#`/MCOS) | full Deep-LASI project: **coordinates** (`ParticlesColocalized`), 21×21 patches, masks (`MaskPSF`/`MaskBG`), ~10 series/molecule, **α/β/γ** (remap per Appendix B), `FrameTime`, source-movie ref, NN + 2/3/4-state HMM states, categories |
| `…-donc-accc-w.txt` | whitespace text, 1700×500 (rows = frames; 250 molecules × interleaved donor/acceptor columns) | per-frame corrected intensities only; **no coordinates** |
| `DeepLASI_MAT_export_*.mat` | MATLAB v5 `.mat` (≈9 MB) | per-video, 250 molecules × 1700: raw/corrected/background donor + acceptor, FRET, per-molecule `b` (= Deep-LASI β = leakage → Tether α) and `g` (= γ), `pacc`/`pdon` photobleach frames, `range`, `select` (250×18) + `tags` (18 named categories), movie path/name, **and `fret_pairs` (250×4) = per-molecule donor/acceptor pixel coordinates** |
| tMAVEN `*.hdf5` | HDF5 SMD (Appendix D) | idealization interchange (primary) + standalone-GUI hand-off; curated subset; **no coordinates** when sourced from `.txt` |

**Coordinate availability across the file set.** Of `.tif`, `.tdat`, `.mat`, `.txt`, and SMD, the **`.tdat`
(`ParticlesColocalized`) and the `.mat` (`fret_pairs`) carry pixel coordinates**; the `.txt` and the tMAVEN SMD do
not. Full round-trip re-analysis therefore requires the `.tdat` *or* the `.mat` (or native re-extraction seeded
from either's coordinates).

**Environment note.** The base environment pins one concrete Python ≥ 3.11 inside Numba's supported window plus a
numpy upper bound (exact pins live in a committed `conda-lock`, pin-and-hold per release — §4.1); the sidecar
separately pins `numpy<2` + PyQt5 and the **subset of `tmaven/setup.py` needed for vbFRET / consensus / ebFRET**
(`biasd @ git+main` omitted, `numba` bounded — §4.1/§4.3). `FrameTime` always
comes from the file. Native extraction mirrors Deep-LASI's aperture model (21×21 box, summed PSF mask + annular
background) as its reference (all radii configurable). A **donor-only calibration sample** (e.g. a Cy3-only
`.tdat`, geometry 512×256, channels G/R) is a recognized input used to set the per-condition global leakage α
(Appendix B).

**Movie containers and channel layouts (FR-WORKFLOW-8; maintainer decision 2026-11-14, card D1, option B).** The
file extensions below are adapter targets, not a claim that the readers exist today. Each adapter sits behind one
movie-reader interface and registry ([#901](https://github.com/bioedca/tether/issues/901)), which refuses a lossy codec and records the pixel type.

| Container | Route | In `v1.0.0` | Carried by |
|---|---|---|---|
| Multi-page TIFF | base environment (`tifffile`), as today | yes (implemented) | — |
| ND2 | Python reader in the base environment | no | [#902](https://github.com/bioedca/tether/issues/902) |
| CZI | Python reader in the base environment | no | [#903](https://github.com/bioedca/tether/issues/903) |
| SIF, movies of raw counts only: a background-corrected or multi-track file is refused ([ADR-0150](adr/0150-tether-reads-sif-with-its-own-reader-and-only-raw-counts.md)); extraction reads these files ([#1497](https://github.com/bioedca/tether/issues/1497), [ADR-0149](adr/0149-extraction-reads-every-registered-reader-through-read-frames.md)) | Python reader in the base environment | no | [#904](https://github.com/bioedca/tether/issues/904), [#1497](https://github.com/bioedca/tether/issues/1497) |
| SIRA, the current MASH-FRET layout only: the older headers and the 16-bit and offset-free layouts of MASH-FRET 1.003 are refused ([ADR-0152](adr/0152-tether-reads-sira-with-its-own-reader-and-only-the-current-layout.md)); extraction reads these files ([#1498](https://github.com/bioedca/tether/issues/1498), [ADR-0149](adr/0149-extraction-reads-every-registered-reader-through-read-frames.md)) | Python reader in the base environment, after the three above | no | [#905](https://github.com/bioedca/tether/issues/905), [#1498](https://github.com/bioedca/tether/issues/1498) |
| AVI, lossless files only: uncompressed 8-bit or 16-bit gray; every codec (FFV1 and other lossless ones included) is refused ([ADR-0154](adr/0154-tether-reads-avi-with-its-own-reader-and-only-uncompressed-8-bit-gray.md), [ADR-0160](adr/0160-avi-also-reads-uncompressed-16-bit-gray-as-imagej-lays-it-out.md)); extraction reads these files ([#1499](https://github.com/bioedca/tether/issues/1499)) | Python reader in the base environment, after the three above | no | [#906](https://github.com/bioedca/tether/issues/906), [#1500](https://github.com/bioedca/tether/issues/1500), [#1499](https://github.com/bioedca/tether/issues/1499) |
| `.vsi` and other containers | an optional isolated stack with Bio-Formats and Java | no | [#907](https://github.com/bioedca/tether/issues/907) |

The test file of each format is a public sample file whose licence permits redistribution; for a format with no such
file, a small laboratory file stays on the workstation and its test runs in the weekly workstation task (card D2,
option B; [ADR-0071](adr/0071-private-data-checks-run-from-a-workstation-task.md)). The channel layouts are in
`v1.0.0`: one frame split side by side (the only layout today), top and bottom, or by free crop rectangles
([#908](https://github.com/bioedca/tether/issues/908)), and donor and acceptor in two files that are paired as one acquisition ([#909](https://github.com/bioedca/tether/issues/909)).

---

## Appendix B — Correction-factor scheme (single-laser 2-color)

This appendix is the **single source of truth** for the correction scheme; §2, §6, §7.2, and Appendix E reference
it. The scheme is cross-checked against MASH-FRET [Börner2018] and Deep-LASI [Wanninger2023] and grounded in the
accurate-FRET literature [Hellenkamp2018][Roy2008][Lee2005][McCann2010].

### B.1 Naming map (the references use opposite Greek letters)

| Physical factor | **Tether** | MASH-FRET | Deep-LASI |
|---|---|---|---|
| Donor→acceptor **leakage** (additive) | **α** | bt (bleedthrough) | **β** |
| **Direct excitation** of acceptor (additive) | **δ** (= 0, dropped) | dE | **α** |
| **Detection/QY ratio** (multiplicative) | **γ** | γ | **γ** |
| Stoichiometry-only excitation factor | n/a | β | n/a |

Tether's α/δ/γ convention is the field standard [Hellenkamp2018][Lee2005]. Deep-LASI's internal MATLAB naming is
inverted relative to this convention: in `deeplasi/functions/deeplearning/deep_autocorrect_2color.m` the stored
field `Beta` holds crosstalk/leakage `ct` (`= mean(I_DA)/mean(I_DD)` over donor-only frames) and the stored field
`Alpha` holds direct excitation `de` (`= mean(I_DA)/mean(I_AA)`, which requires the ALEX `aa` channel); the same
field assignment appears in `deeplasi/functions/traces/manualCorrectionFactors.m`. MASH-FRET independently uses `bt` = bleedthrough/leakage,
`dE` = direct excitation, and `β` = stoichiometry-only excitation (which appears only in the stoichiometry formula,
never in the FRET formula) — `MASH-FRET/docs/trace-processing/workflow.md`,
`MASH-FRET/docs/output-files/bet-beta-factors.md`.

> **On Deep-LASI import:** β → Tether α (apply, additive); α → Tether δ (inert/0, ALEX-only); γ → Tether γ.
> Never fold β into γ; never treat Deep-LASI α as Tether α. Misattributing β silently drops a real leakage
> correction and shifts every imported E.

### B.2 Correction order and formulas (both references agree)

Order (load-bearing): **background → leakage (α) → direct-excitation (δ = 0) → gamma (γ)**.

1. **Background** — per-molecule, per-channel local subtraction at extraction (Deep-LASI's simplicity); later
   expose MASH's selectable estimators + a static/time-varying toggle. Yields I_D*, I_A*.
2. **Leakage α** — *primary route:* a dedicated donor-only sample (the lab's typical FRET traces often lack a clean
   acceptor-bleach step). Load a donor-only acquisition (Deep-LASI `.tdat` or movie), read the two channels (donor
   in the donor channel + donor leakage in the acceptor channel), and take **global α = median over donor-only
   molecules of I_DA/I_DD** (background-subtracted). *Supplement/cross-check:* the per-trace post-acceptor-
   photobleach tail (α = I_DA/I_DD) on FRET traces that show a clean acceptor-bleach step. Apply additively:
   **I_A,corr = I_A* − α·I_D***. α is a **per-condition** calibration, stored with provenance to its donor-only
   source. The leakage coefficient multiplies the *donor*, consistent with the standard leakage subtraction
   [Lee2005][Roy2008]. Tether computes **both** the donor-only-sample α and the post-bleach-tail α whenever the data
   allow; their agreement (under matched gates, on the same FRET dataset) is the M3 validation oracle (§9 M3), since
   Deep-LASI offers no donor-only route for a direct comparison. The test is **conjunctive**: it passes iff the
   relative difference of the two population medians ≤ 20% **and** both medians lie in 0.05–0.2 (the band is a
   plausibility check only, never a standalone pass — §7.2, §11.2).
3. **Direct excitation δ** — **dropped, default 0, inert.** Its estimator needs the acceptor-under-acceptor-
   excitation signal I_YY, which requires ALEX [Lee2005][Hohlbein2014]; pre-FRET acceptor signal is treated as
   background (already removed). This is the correct single-laser simplification, not an omission.
4. **Gamma γ** — trace-wise across the **acceptor-bleach step** (acceptor drop / donor rise) on leakage-corrected
   intensities, averaged over a tolerance window (20 frames each side, configurable, or the whole segments;
   §11.2; ADR-0130), on traces where the
   acceptor bleaches before the donor; global = **median** [McCann2010]. Formally
   γ = (I_A,spFRET − I_A,after) / (I_D,after − I_D,spFRET) = ΔI_A/ΔI_D
   (`deeplasi/functions/deeplearning/deep_autocorrect_2color.m:118-130`), with the ALEX `de·(da+dd)` term dropped
   for δ = 0. Manual override available.
5. **E = I_A,corr / (I_A,corr + γ·I_D,corr)**; **apparent E** = same with α = δ = 0, γ = 1. This reduces from the
   general gamma-corrected expression E = (1 + γ·I_D/I_A)⁻¹ [Hellenkamp2018][McCann2010] and matches tMAVEN's
   intensity-ratio computation — tMAVEN forms the ratio in `tmaven/tmaven/maven.py:83-86` (`calc_relative`) after
   applying γ in `tmaven/tmaven/controllers/corrections/corrections.py` (`gamma()` :212).
6. **Analysis window** — auto-default = both-dyes-active (trace start → first photobleach on the summed-intensity
   trace); manual per-trace override.

Implementable with donor-excitation frames + a photobleaching detector only; all steps reuse the same bleach-step
detection (Tether's native reimplementation of tMAVEN's Bayesian single-step model [Verma2024], run per channel —
Appendix E Stage 16). Apparent-E analysis and histograms require no photobleaching; only the α/γ corrections do.
Deep-LASI's acceptance gates (`< 1` for leakage, `γ ≤ 5`, window `> 20` frames) are GUI-table defaults
(`createTracesPlotLayout.m:172`, the in-scope 2-color branch); Tether tightens the leakage gate to a configurable
physical ceiling (≈ 0.3 default) so outliers do not skew the median (§11.2). Stored Deep-LASI factors come from the median branch
(`deep_autocorrect_2color.m:95-148`), with a population-median substitution when a molecule's own factor is
invalid — Tether matches this (per-molecule value retained when valid, median fallback otherwise).

The exact Deep-LASI-grounded estimator forms (the donor-only leakage window, the non-ALEX `γ = ΔI_A/ΔI_D` step
formula, the gates, and median aggregation) are detailed in Appendix E, Stages 16–18.

---

## Appendix C — tMAVEN plot inventory (M6 native-reproduction scope)

This appendix holds the **native plot catalogue** of N3 in two parts. The first part is the tMAVEN inventory: the
seven plot types that Tether reproduces at **parity** with tMAVEN, and the only ones it makes a parity claim for. The
second part is the rest of the catalogue: the result types that `tether.analysis` computes beyond those seven, which
Tether plots as its own results with no tMAVEN counterpart. Before the amendment of N3 the catalogue was the first
part only (N3, *Amended*).

**The tMAVEN inventory (parity).** Enumerated from tMAVEN source at the pinned commit. There are **exactly seven
distinct plot types**: six
`controller_base_analysisplot` subclasses (registered in
`tmaven/tmaven/controllers/analysis_plots/analysisplots.py`) plus the per-trace viewer in
`tmaven/tmaven/trace_plot/`. The smFRET / ND-Normalized / ND-Raw modes and post-synchronization are *variants*, not
separate plots. Groups B/C are idealization-gated; A/D work without a model.

- **A1 — 1D Population Histogram** (E_FRET or normalized/raw intensity; `signal_nbins = 151`; density, optional
  log) with a fitted Gaussian/GMM overlay (dashed components + solid combined) + N annotation.
  `tmaven/tmaven/controllers/analysis_plots/data_hist1d.py`.
- **A2 — 2D Time-vs-Signal Histogram** (synchronized FRET heatmap): x = time (s), y = E_FRET, colour = frame
  density; raw OR post-sync to HMM transitions, with smoothing.
  `tmaven/tmaven/controllers/analysis_plots/data_hist2d.py`.
- **B1 — Transition Density Plot (TDP)** [McKinney2006]: x = initial E, y = final E from neighbour pairs
  (`nskip = 2`), restricted to state-change frames when idealized; log-normalized.
  `tmaven/tmaven/controllers/analysis_plots/data_tdp.py`.
- **B2 — Survival / Dwell-Time Distribution** (with a residuals subplot): histogram OR survival curve;
  single/double/triple-exponential + stretched + transition-matrix-derived fits with parameter annotations.
  `tmaven/tmaven/controllers/analysis_plots/survival_dwell.py`.
- **B3 — Transition-Probability Histogram**: a 1D histogram of HMM transition-matrix probabilities for a chosen
  state pair, pooled across trace-level VB models; optional KDE overlay.
  `tmaven/tmaven/controllers/analysis_plots/tm_hist.py`.
- **C1 — vbFRET State-Number Distribution** [Bronson2009]: a bar chart, x = N states (1–10), y = N trajectories
  (requires an active vbFRET model). `tmaven/tmaven/controllers/analysis_plots/model_vbstates.py`.
- **D1 — Per-Trace Viewer**: a 2×2 grid — donor/acceptor intensity + relative-intensity/E_FRET time-series (left)
  and marginal probability histograms (right); three alpha-graded segments split at pre-truncation + photobleach;
  the Viterbi/idealized path overlaid on the FRET panel; mode-switchable. This *is* Tether's curation trace dock
  (FR-ROUNDTRIP). `tmaven/tmaven/trace_plot/multi_plot.py`.

**Tether's own results (no parity claim).** The other result types that `tether.analysis` computes for a population.
Each result type is in the catalogue because N3 makes it a plot to draw. The five that had no renderer got one in
[#370](https://github.com/bioedca/tether/issues/370); the route to them from the application is
[#374](https://github.com/bioedca/tether/issues/374) (§9.6).

| Result | Computed by (`tether.analysis.…`) | Renderer (`plot_export`) |
|---|---|---|
| Per-condition overlay: each condition's FRET histogram on one shared A1 axis, with its N (§7.7) | `histogram.per_condition_apparent_e_histograms` | `render_per_condition_histograms` |
| Donor–acceptor cross-correlation: the population curve and its lag-1 magnitude (§7.7) | `crosscorr.population_cross_correlation` | `render_cross_correlation` |
| Raw FRET cloud: KDE + highest-density-region contours (§7.7) | `cloud.population_raw_fret_cloud` | `render_raw_fret_cloud` |
| Raw FRET cloud: the alpha-shape support boundary (§7.7) | `cloud.population_fret_cloud_alpha_shape` | `render_alpha_shape` |
| Raw FRET cloud: the k-vs-RMSE elbow state-count hint (§7.7) | `cloud.population_fret_cloud_state_number_elbow` | `render_state_number_elbow` |
| Anticorrelation events of the population (§7.7) | `anticorrelation.population_anticorrelation_events` | `render_population_anticorrelation` |
| Successive-frame FRET cloud: E at frame *i* against E at frame *i* + 1, density, highest-density-region contours and k-means centroids (§7.7) | `successive.population_successive_frame_cloud` | `render_successive_frame_cloud` ([#1085](https://github.com/bioedca/tether/issues/1085)) |

A2's post-synchronized heatmap (A2b, `histogram.population_transition_sync_histogram2d`) is a variant of a tMAVEN type
and so belongs to the first part; it is the fifth result type that #370 gave a renderer,
`render_transition_sync_histogram2d`. The successive-frame FRET cloud, added later, got its renderer and its entry in
the Analyze section's plot list in #1085. Two parts of `tether.analysis` are not plots and are outside the catalogue: the
condition query (`query`) selects molecules, and the kinSoftChallenge kinetics check (`kinetics`) is a validation
oracle (§9.5).

---

## Appendix D — tMAVEN SMD + model HDF5 schema

Schemas below are the on-disk structures of the reference fixtures, introspected with h5py.

### D.1 SMD container (curated-traces file, `@format='SMD'`) — root group `dataset`

- `dataset/data/raw` — `(n_molecules, n_frames, 2)` float64 (donor, acceptor); `dataset/data/source_index` —
  per-trace source id.
- `dataset/sources/{i}` — `@source_name` (+ root `@source_list`); in the reference fixtures these are Deep-LASI
  `…-donc-accc-w.txt` exports, so **no pixel coordinates are present** — the round-trip gap Tether closes by
  re-injecting coordinates as superset metadata.
- `dataset/tMAVEN/` — `@format='tMAVEN'`; `classes` (per-trace integer class), `pre_list` / `post_list` (per-trace
  analysis-window start/end). `pre_list`/`post_list` map onto Tether's `analysis_window`; the integer `classes` map
  onto Tether's free-text per-condition `category` through a stored **integer↔category lookup table** (lossy
  otherwise), and are distinct from Tether's `curation_label` (accept/reject) and `quality_class` (ML output) — see
  §5.1 and the §7.4 reconcile prompt.

The shipped SMD fixtures include small **curated subsets** (`example-data/bla-uckopsb-tbox-video10/video10.hdf5`
holds 4 molecules; `example-data/uckopsb-01ab-smd-video25-28/…hdf5` holds 2) **and a full-population SMD**
(`example-data/tmaven-model/model-source-smd-281mol.hdf5` — **281 molecules**, `dataset/data/raw` = (281, 1700, 2),
with a `dataset/tMAVEN/` `classes` + `pre_list`/`post_list` group). The full-population SMD is the ≥ 50-molecule
consensus / ebFRET parity fixture (NFR-FIXTURES, §9 M6) and is the exact SMD that `tmaven-model/model.hdf5`
(Appendix D.2) was idealized from.

### D.2 Standalone model file — root group `model`

`@type` (e.g. `'vb Consensus HMM'`), `@rate_type='Transition Matrix'`:

- `mean` (state levels; e.g. 4 states `[0.110, 0.428, 0.755, 0.952]`), `var`, `norm_tmatrix` (N×N), `tmatrix`,
  `rates`, `frac` (state populations), `pi`, `nstates`, `dtype` (`b'FRET'`).
- `chain` (`n_mol × n_frames` int state path), `idealized` (`n_mol × n_frames` float FRET), `r`
  (`n_mol × n_frames × n_states`), `ran` (`n_mol`).
- `likelihood` (iter × 5 — ELBO trace), `iteration`; variational params `a`, `b`, `beta`, `E_lnlam`, `E_lnpi`,
  `E_lntm`; and a `priors/` subgroup (`a_prior`, `b_prior`, `beta_prior`, `mu_prior`, `pi_prior`, `tm_prior`).

A model is a standalone, portable artifact spanning many molecules (e.g. 281 in the reference fixture
`example-data/tmaven-model/model.hdf5`). The raw traces this model was idealized from are the **paired** fixture
`example-data/tmaven-model/model-source-smd-281mol.hdf5` (Appendix D.1), enabling an end-to-end SMD → idealize →
compare parity check at M6. It maps onto Tether's `/idealization/{model}` and confirms the load/save-across-files
pattern that the per-condition ML model (§7.5) also follows. Tether's `/idealization/{model}`
layout mirrors the full member set above (including `var`, `tmatrix`, `rates`, `pi`, and `priors/`).

---

## Appendix E — Native extraction specification

This appendix specifies Tether's movie→trace extraction so it faithfully reproduces Deep-LASI's logic
[Wanninger2023], adapted for the two-color single-laser (no ALEX) case. **All Deep-LASI paths are relative to
`deeplasi/functions/`.** Deep-LASI is MATLAB; every stage cites the source `file:lines` it mirrors.

**Input.** Multi-page 16-bit big-endian TIFF, 512×512×1700, dual-view on one chip (G left / R right by default).
Downstream corrections are fixed by Appendix B: leakage α (= Deep-LASI *Beta*) + γ from photobleaching;
δ/direct-excitation (= Deep-LASI *Alpha*) dropped; `E = I_A,corr/(I_A,corr + γ·I_D,corr)`.

**Naming caveat (carried throughout).** Tether leakage **α = Deep-LASI Beta** (donor→acceptor crosstalk); Tether
dropped **δ = Deep-LASI Alpha** (direct acceptor excitation, ALEX-only); Deep-LASI **Gamma = Tether γ**. Factors
below are named by physical meaning.

### Pipeline (ordered)

1. Split geometry · 2. Detection image · 3. Spot detection · 4. Sub-pixel localization + guardrails · 5. PSF +
background aperture masks · 6. Registration: bead control-point detection · 7. Registration: phase-correlation
prealign · 8. Registration: NN pairing within tolerance · 9. Registration: polynomial fit + residual QA ·
10\. Map persistence · 11. Cross-view colocalization · 12. Apply map at extraction · 13. Crop box · 14. Per-frame
background · 15. Signal integration (Sum) · 16. Bleach-step detection → active windows · 17. Correction factors
(leakage α, γ) · 18. Trace-wise → global aggregation (median).

### Stage 1 — Split geometry

**Deep-LASI:** Each channel is a `TIRFdata` object with a chip region (Left/Right/Lower/Upper/Full),
Rotation ∈ {0,90,180,270}, and Flip. `processImage` applies the fixed order `imrotate(I,−rot) → flipud/fliplr →
crop`, the same transform on the calibration image and every movie frame.
**Tether:** Per-channel `{crop_rect, rotation_deg, flip_v, flip_h}` applied rotate→flip→crop to both calibration
and movie frames. Default donor = Left `[1,1;512,256]`, acceptor = Right `[1,257;512,512]`. Convert MATLAB 1-based
inclusive bounds to 0-based half-open slices carefully; image geometry and channel identity are file-driven, never
hardcoded.
**Refs:** `gui/GUIchannels.m:164-177`, `tools/processImage.m:1-32`, `classes/TIRFdata.m:118-120,175`.

### Stage 2 — Detection image (moving-average max projection, "Cumulated")

**Deep-LASI:** `cumIMG` reshapes frames into non-overlapping blocks of `MovingAverageWindowSize = 50`, takes each
block's mean, then the per-pixel MAX across blocks, normalized by the global max. Empty ALEX sequence ⇒ continuous-
wave ⇒ uses all frames; falls back to a sum projection if too few frames.
**Tether:** Per half, detection image = max over block-means (block = 50), normalized to [0,1]. Use the same
projection for detection and registration. This suppresses single-frame noise/blinking while keeping spots bright
in ≥ 1 window.
**Refs:** `tools/cumIMG.m:16-65`, `classes/TRACEdata.m:70-74`, `traces/batchExtraction.m:122,147`.

### Stage 3 — Spot detection (à trous wavelet, mode 1 = class default)

**Deep-LASI:** `Wave_Partfind(I, J=6, t, vicinity=true)` — an undecimated starlet transform, separable B3-spline
kernel `[1/16,1/4,3/8,1/4,1/16]` dilated by `2^(i-1)` zeros; per-scale noise `σ = 2·MAD`, hard-threshold;
significance via cumulative product across scales; detection mask = AND of scales 1 and 4 (`bwmorph(...,'clean')`);
`regionprops Centroid`; border removal; vicinity filter (< 8 px ⇒ keep the brightest by 3×3 sum).
**Tether:** A Python à trous/starlet detector: B3-spline kernel with `2^(i-1)` hole dilation, J = 6 scales, per-scale
`σ = 2·MAD` hard threshold, AND of significant pixels at scales 1 & 4, `scipy.ndimage.label` + `center_of_mass`,
8 px min-separation keeping the brightest. Run per half (G, R). (Bandpass mode 3 — `find_part_bpass_sort.m`:
threshold → `bpass(lnoise=1, lobject=9)` → top-(1−t) percentile sort → `imregionalmax` → centroid [Crocker1996] —
is a selectable alternative; ADR-0021.) The multiscale-product wavelet detector follows [Olivo-Marin2002].
**Refs:** `external/Wave_Partfind.m:1-100`, `mapping/findPart.m:18-30`, `classes/TRACERdata.m:62`. Alt:
`mapping/find_part_bpass_sort.m`, `external/bpass.m`.

### Stage 4 — Sub-pixel localization + guardrails

**Deep-LASI:** Mode 1 (default) does NOT use `radialcenter`; it uses the connected-component centroid + a snap:
per spot crop half-width 5, `imgaussfilt(σ=1)`, find the max; if the offset from center is < 3 px, snap to
`round(coord + offset)`. Remove spots closer than `z = ceil(len(MaskBG)/2)` apart and within `z` of the border.
(Modes 3/4 use Parthasarathy radial-symmetry `radialcenter` [Parthasarathy2012] instead.)
**Tether:** Faithful default = centroid + ≤ 3 px max-pixel snap (Gaussian σ = 1), NOT radialcenter; guardrails:
drop spots closer than ~½-mask apart, border margin = mask radius, cap the snap at 3 px. Wavelet-segmentation +
centroid localization follows [Izeddin2012]. Optional accuracy upgrade: implement `radialcenter`
[Parthasarathy2012] in numpy — an opt-in that improves localization accuracy but diverges slightly from
Deep-LASI's numbers.
**Refs:** `mapping/findPart.m:14-16,88-101` (snap block: σ=1 at :92, < 3 px at :96, round at :97; separation/border
filters at :67-77), `external/radialcenter.m:50-167` (alt only).

### Stage 5 — PSF + background aperture masks

**Deep-LASI:** Default `MaskType = 1` (manual `circ` on a 21×21 grid, `MaskOuterSize = 9`). PSF disk =
`circ(19, 0.6)` → radius 3 (29 px). BG ring = `circ(19, 0.35, 0.15)` → inner 6, outer 8 (`6 < dist ≤ 8`, 84 px). A
dead-zone gap `3 < dist ≤ 6` is deliberate so the ring samples true background, not PSF tails. (An autocorrelation-
derived PSF path exists; the fixed disk is the class default.)
**Tether:** A binary circular aperture (≤ 3 px) in a 21×21 grid + a concentric BG annulus inner 6 / outer 8,
keeping the dead-zone gap. Expose disk/ring radii (defaults reproduce Deep-LASI). Same geometry for G and R.
**Refs:** `gui/DataTab/genMask.m:4-5`, `filtering/circ.m:5-32`, `classes/TRACERdata.m:92-100`.

### Stage 6 — Registration: bead control-point detection

**Deep-LASI:** A separate calibration movie (multi-labeled beads / multi-dye origami); `RawMap = mean over stack`;
per channel `findPart(RawMap, …, method=1, refine=true)` (the same wavelet detector as Stage 3); store `fliplr()`
as `MapParticles`.
**Tether:** A bead-centroid detector per half = the Stage 3/4 detector on the temporal mean of the bead stack;
enforce min-separation + border exclusion; be explicit about `[row,col]` vs `[x,y]` (Deep-LASI stores `fliplr` →
`[x,y]`).
**Refs:** `classes/TIRFdata.m:117`, `gui/createMapTab.m:122-124`, `mapping/findPart.m:18-30,67-101`.

### Stage 7 — Registration: phase-correlation prealign (4-DOF similarity)

**Deep-LASI:** `PreMap = imregcorr(RawMap_moving, RawMap_ref, 'similarity')` (translation + rotation + isotropic
scale); reference = `MappingReferenceChannel` (default donor, idx 1); prealign moving control points by
`transformPointsForward`.
**Tether:** A coarse 4-DOF isotropic-similarity prealign via phase correlation
(`skimage.registration.phase_cross_correlation`, or log-polar for rotation + scale) to seed pairing. Default
reference = donor.
**Refs:** `gui/createMapTab.m:100-108`, `mapping/createMapPhaseCorr.m:6-16`.

### Stage 8 — Registration: NN pairing within tolerance

**Deep-LASI:** `findPairs(ref, [prealigned, original], tol)` — per moving point, the NN reference via
`pdist2 'Smallest',1`, keep `dist ≤ tol`; **fit on the ORIGINAL (un-prealigned) moving coords** (prealign only aids
matching). `tol = 2 px` active / 4 px legacy.
**Tether:** Prealign, NN-match with a 2 px gate (up to ~4), but FIT on the original moving coords. Use `cKDTree`;
enforce mutual/unique matches to avoid greedy double-assignment.
**Refs:** `mapping/createMapPhaseCorr.m:16-22` (fit on original at :21), `mapping/findPairs.m:15-24`.

### Stage 9 — Registration: polynomial fit + residual QA

**Deep-LASI:** Stored map = `fitgeotrans(moving, ref, 'polynomial', 2)` forward + inverse; retries degree 3 on
failure; a similarity fallback if that fails. Legacy uses degree 4 and `tol = 4`. Residuals are not computed
numerically — visual overlay only. (The transform is polynomial, despite a tutorial calling it "affine.")
**Tether:** A 2-D polynomial warp via `skimage.transform.PolynomialTransform` (order 2 default, fall back to 3); a
similarity fallback when points < ~6. Store both directions. **Improve on the source: compute a numeric per-point
RMS residual and reject/flag above ~0.5 px** (Deep-LASI only eyeballs it). Avoid degree 4 unless many beads.
**Refs:** `mapping/createMapPhaseCorr.m:20-47`, `mapping/createMap.m:53,57-101` (legacy degree 4 at :57-58, legacy
tol = 4 at :53).

### Stage 10 — Map persistence (`.tmap` analog)

**Deep-LASI:** `.tmap` = a MATLAB `-mat` cell `m{i}` of per-channel structs (MapToReference, MapFromReference,
Crop, Rotation, Flip, WarpImref2D, MapParticles, ChannelColor) with raw images stripped; `.tdat` is the full
session file (distinct).
**Tether:** A map file (JSON/HDF5/npz) per channel: crop rect, rotation, flip, explicit polynomial coefficients
(both directions), output size/reference frame, and provenance (bead file, n control points, RMS residual, app
version). No raw images, no pickled transform objects. Keep map files separate from session files (mirror `.tmap`
vs `.tdat`).
**Refs:** `gui/createMainGui.m:380-449`, `gui/MainGUI/save_load_State.m:33`.

### Stage 11 — Cross-view colocalization / donor↔acceptor pairing

**Deep-LASI:** `findColoc(T, dist)` — warp all spots into the reference frame, compute pairwise distances, per
reference spot take the first other-channel spot with `dist < dist`; keep a molecule only if it has a partner in
EVERY channel. `batchExtraction` calls `findColoc(T, 3)` → 3 px.
**Tether:** (1) Register G↔R once (Stages 6–9). (2) Warp R spots into G coords, match by NN within 3 px (`cKDTree`).
(3) Apply the colocalization policy (§7.1, ADR-0127): *partner in both* (the default, Deep-LASI's rule) keeps
the donors with a match; *donor-anchored* keeps every in-frame donor, so dark/low-FRET acceptors are not lost,
and is the choice for weak-acceptor and low-FRET candidates. Both counts are reported, and the acceptor is read at
the mapped donor position under both. The match flag is stored per molecule (`/molecules/acceptor_detected`).
**Refs:** `mapping/findColoc.m:4-112` (the "partner in every channel" gate at :110),
`traces/batchExtraction.m:150-154,163-164,182`.

### Stage 12 — Apply map at extraction (coordinate domain, no movie rewarp)

**Deep-LASI:** The map is applied in the coordinate domain — the movie is NOT rewarped for extraction (warp is
display/QA only). Reference (donor) spot positions are transformed into each channel's native coords; apertures are
placed there: `xy_mapped = MapToReference.transformPointsInverse(fliplr(D.Particles))`.
**Tether:** Detect spots once in the donor half, `map.inverse(donor_xy)` → acceptor-half centers, extract I_D and
I_A at paired sub-pixel centers with the same aperture + ring. **Transform coordinates; do NOT resample the movie**
(avoids interpolation bias). Keep `[x,y]` vs `[row,col]` explicit. Reserve warping for QA overlays.
**Refs:** `traces/batchExtraction.m:128,160-164,415-431` (the transform at :421), `classes/TRACERdata.m:65`.

### Stage 13 — Crop box

**Deep-LASI:** Per spot, round the coord and crop a square sub-stack across all frames
`cr = S(x−z:x+z, y−z:y+z, :)`, `z = floor(size(B,1)/2)`; with `MaskOuterSize = 9` ⇒ 21×21 ⇒ `z = 10` ⇒ crop
21×21 × Nframes. Out-of-bounds ⇒ zeros (border spots already removed).
**Tether:** Per spot at integer (row, col), crop 21×21 across all frames; skip spots whose window leaves the frame.
**Refs:** `traces/extractTraces.m:9-25`.

### Stage 14 — Per-frame background

**Deep-LASI:** `Filter = ones(1,1,10)/10` — a 10-frame uniform moving average along time only, replicate-padded;
per frame `bg = bg_avg(:,:,i).*B` (ring), then `bg = mean(bg(bg>0))` — one scalar/pixel per frame.
**Tether:** Per frame, background = the mean of ring pixels after a 10-frame uniform temporal moving-average
(replicate-padded) of the cropped stack → one scalar/frame. Exact mirror.
**Refs:** `traces/extractTracesC.m:13-22`, `traces/extractTraces_Cpp.m:24-29`.

### Stage 15 — Signal integration (Sum / top-hat — the default)

**Deep-LASI:** `ExtractionMethod = 'Sum'` ("Always use Sum!"). Per frame: `psf = RAW_frame .* P` (not
time-smoothed); `TOT = sum(psf)`; `BG = bg_per_pixel · sum(P)`; `I = TOT − BG`. Summed-aperture, not
Gaussian-weighted. Returns `I` (corrected), `BG`, `TOT`.
**Tether:** `I_uncorr = Σ raw pixels in the PSF disk`; `I_corr = I_uncorr − bg_per_pixel · N_psf` (`N_psf` = 29).
Store both corrected and uncorrected (uncorrected feeds bleach detection). Do NOT Gaussian-weight. Same in both
halves at paired coords.
**Refs:** `traces/extractTracesC.m:20-33`, `classes/TRACERdata.m:38`.

### Stage 16 — Bleach-step detection → active windows

**Deep-LASI:** Primary = a DNN (`predict_trace_categories`, model 2 = 2-color non-ALEX) classifying each frame;
per-channel first-bleach = argmax of the bleach-prob channel; per-frame donor/acceptor active booleans in
`TraceSelection`. A classical alternative `stepFinder(s,'L1',5,1)` (single-step) feeds `autoCategorization`. The
`stepFinder`/`autoCategorization` internals are an external toolbox not present in the reference clone (only
compiled `.mexw64` binaries exist).
**Tether:** Replicate the output contract, not the DNN: per molecule, donor & acceptor first-bleach frames +
per-frame active masks. Tether ships a **native reimplementation of tMAVEN's Bayesian single-step photobleaching
model** [Verma2024] (`tmaven/tmaven/controllers/photobleaching/photobleaching.py` — a signal→N(0) changepoint with
conjugate Normal-inverse-Gamma priors and marginal-likelihood model selection; `get_point_pbtime` for one trace,
`pb_ensemble` the empirical-Bayes population variant sharing a bleaching-rate constant), run **independently on the
donor and acceptor channel**: each channel's drop-to-zero is its first-bleach frame, and the acceptor-before-donor
ordering yields both the acceptor-bleaches-first window γ needs and the donor-only window for leakage α. Priors
default to a = b = β = 1, μ = 1000 (tMAVEN's documented defaults); the per-channel frames are validated by
reference-formula parity with tMAVEN's formulas and synthesized known-step recovery (ADR-0026, §9.5 (g)), because the
`.mat` `pacc`/`pdon` field is a constant (60 for every molecule), not ground truth (§9 M3). (Kalafut2008 — a
parameter-free *multi-step* BIC detector — is a classical alternative only; Deep-LASI's `stepFinder(s,'L1',5,1)` penalty of 5 belongs to that L1 method,
`TRACEdata.m:110`, not to Kalafut.)
**Refs:** `deeplearning/predict_trace_categories.m:75-213`, `classes/TRACEdata.m:78-142`;
`tmaven/tmaven/controllers/photobleaching/photobleaching.py`, `photobleaching_controller.py`.

### Stage 17 — Correction factors from bleach steps

**Deep-LASI:**

- **Leakage (= Tether α):** donor-only frames (acceptor bleached); `ct = mean(I_DA)/mean(I_DD)` over that window;
  accept `0 < ct < ct_lim`.
- **γ:** at the acceptor-bleach step (donor rises, acceptor falls). Non-ALEX branch:
  `da_spFRET = mean(da − dd·ct)`; `γ = (da_spFRET − da_accbleached)/(dd_accbleached − dd_spFRET) = ΔI_A/ΔI_D`.
  Accept `0 < γ ≤ γ_lim`, both windows `> min_frames`.
- **Direct excitation (= Tether δ):** both paths need the AA channel ⇒ ALEX-only; set NaN single-laser. Correctly
  dropped.
- **Default gates (from the correction-limit table):** `ct_lim = 1`, `γ_lim = 5`, `min_frames = 20`.
**Tether:** Leakage α: window `[acc_bleach+1 : donor_bleach]`, ≥ ~20 frames, `α = mean(I_A)/mean(I_D)`
(bg-subtracted). γ: leakage-correct both windows, `γ = ΔI_A/ΔI_D` across the acceptor-bleach step; drop the
`de·(da+dd)` term (δ = 0). Reject γ ≤ 0 or > 5. Tighten the leakage ceiling to a configurable physical value
(≈ 0.3 default; Cy3→Cy5 leakage ~0.05–0.2) so outliers do not skew the median [McCann2010] (§11.2).
**Refs:** `deeplearning/deep_autocorrect_2color.m:38-150` (esp. 118-130), `traces/manualCorrectionFactors.m:5-20`
(header), `:46-90`, `:256-323`; gate defaults `gui/TracesTab/createTracesPlotLayout.m:172` (in-scope 2-color branch).

### Stage 18 — Trace-wise → global aggregation (population median)

**Deep-LASI:** Factors per molecule, aggregated globally; stored factors come from the median branch (`g==2`), with
a population-median substitution when a molecule's own factor is NaN. Gates: leakage `0 < · < 1`, γ `0 < · ≤ 5`,
windows `> 20` frames.
**Tether:** Per-molecule α and γ from valid bleach-step windows, gates applied, **population MEDIAN** as the dataset
factor; the per-molecule value retained when valid, the median substituted otherwise. Show mean/median/mode but
default to median. **Note (applied-α scope):** this per-molecule-α retention mirrors Deep-LASI's *storage*; Tether's
*applied* leakage α is the **global** donor-only-sample median, used identically for every FRET molecule (§7.2), so
a single global α — not a per-molecule one — feeds corrected-E and the staleness hash (§5.1 `/idealization`). γ
keeps its per-molecule-with-median-fallback form. Final pass `E = I_A,corr/(I_A,corr + γ·I_D,corr)` with I_A
leakage-corrected.
**Refs:** `deeplearning/deep_autocorrect_2color.m:95-148,243-247`, `traces/manualCorrectionFactors.m:271-272`.

### Notes on faithfulness

- `stepFinder`/`autoCategorization` (classical changepoint math) are an external toolbox not in the reference
  clone — Tether instead ships a native reimplementation of **tMAVEN's Bayesian single-step model** [Verma2024]
  (Stage 16), run per channel: a defensible, parameter-light method (conjugate priors, no ad-hoc penalty).
  Kalafut2008 (parameter-free multi-step BIC) remains a classical alternative reference only.
- The Deep-LASI registration transform is polynomial (degree 2 active / 4 legacy), despite a tutorial calling it
  "affine"; trust the code.
- The DNN bleach classifier is mirrored only at the output-contract level (by design — Tether uses a classical
  detector).
- Wavelet (default) detection uses centroid + 3 px snap, not `radialcenter`. If Tether changes detector, it must
  match that detector's native refinement.

---

## References

Software reference implementations (read-only clones under the reference root; never vendored):

- **Deep-LASI** — `deeplasi/` [Wanninger2023].
- **tMAVEN** — `tmaven/`, pinned at commit `10f4230b6d13c6d2ad67b05d801696b4a40eff4a` [Verma2024].
- **MASH-FRET** — `MASH-FRET/` [Börner2018].

Published literature:

- **[Förster1948]** Förster Th. "Zwischenmolekulare Energiewanderung und Fluoreszenz." *Annalen der Physik*
  437(1–2):55–75 (1948). doi:10.1002/andp.19484370105.
- **[Ha1996]** Ha T, Enderle Th, Ogletree DF, Chemla DS, Selvin PR, Weiss S. "Probing the interaction between two
  single molecules: fluorescence resonance energy transfer between a single donor and a single acceptor." *PNAS*
  93(13):6264–6268 (1996). doi:10.1073/pnas.93.13.6264.
- **[Robertson1977]** Robertson SE. "The probability ranking principle in IR." *Journal of Documentation*
  33(4):294–304 (1977). doi:10.1108/eb026647. (The information-retrieval basis for the FR-ML quality ranker's
  precision@k objective: ranking by probability of relevance is optimal for precision-based retrieval; §7.5, §11.2.)
- **[Axelrod2003]** Axelrod D. "Total internal reflection fluorescence microscopy in cell biology." *Methods in
  Enzymology* 361:1–33 (2003). doi:10.1016/S0076-6879(03)61003-7.
- **[Lee2005]** Lee NK, Kapanidis AN, Wang Y, Michalet X, Mukhopadhyay J, Ebright RH, Weiss S. "Accurate FRET
  measurements within single diffusing biomolecules using alternating-laser excitation." *Biophysical Journal*
  88(4):2939–2953 (2005). doi:10.1529/biophysj.104.054114.
- **[McKinney2006]** McKinney SA, Joo C, Ha T. "Analysis of single-molecule FRET trajectories using hidden Markov
  modeling." *Biophysical Journal* 91(5):1941–1951 (2006). doi:10.1529/biophysj.106.082487.
- **[Roy2008]** Roy R, Hohng S, Ha T. "A practical guide to single-molecule FRET." *Nature Methods* 5(6):507–516
  (2008). doi:10.1038/nmeth.1208.
- **[Bronson2009]** Bronson JE, Fei J, Hofman JM, Gonzalez RL Jr, Wiggins CH. "Learning rates and states from
  biophysical time series: a Bayesian approach to model selection and single-molecule FRET data." *Biophysical
  Journal* 97(12):3196–3205 (2009). doi:10.1016/j.bpj.2009.09.031.
- **[McCann2010]** McCann JJ, Choi UB, Zheng L, Weninger K, Bowen ME. "Optimizing methods to recover absolute FRET
  efficiency from immobilized single molecules." *Biophysical Journal* 99(3):961–970 (2010).
  doi:10.1016/j.bpj.2010.04.063.
- **[vandeMeent2014]** van de Meent J-W, Bronson JE, Wiggins CH, Gonzalez RL Jr. "Empirical Bayes methods enable
  advanced population-level analyses of single-molecule FRET experiments." *Biophysical Journal* 106(6):1327–1337
  (2014). doi:10.1016/j.bpj.2013.12.055.
- **[Hellenkamp2018]** Hellenkamp B, Schmid S, Doroshenko O, et al. "Precision and accuracy of single-molecule FRET
  measurements—a multi-laboratory benchmark study." *Nature Methods* 15(9):669–676 (2018).
  doi:10.1038/s41592-018-0085-0.
- **[Greenfeld2015]** Greenfeld M, van de Meent J-W, Pavlichin DS, Mabuchi H, Wiggins CH, Gonzalez RL Jr, Herschlag
  D. "Single-molecule dataset (SMD): a generalized storage format for raw and processed single-molecule data."
  *BMC Bioinformatics* 16:3 (2015). doi:10.1186/s12859-014-0429-4.
- **[Verma2024]** Verma AR, Ray KK, Bodick M, Kinz-Thompson CD, Gonzalez RL Jr. "Increasing the accuracy of
  single-molecule data analysis using tMAVEN." *Biophysical Journal* 123(17):2765–2780 (2024).
  doi:10.1016/j.bpj.2024.01.022.
- **[Wanninger2023]** Wanninger S, Asadiatouei P, Bohlen J, Salem CB, Tinnefeld P, Ploetz E, Lamb DC. "Deep-LASI:
  deep-learning assisted, single-molecule imaging analysis of multi-color DNA origami structures." *Nature
  Communications* 14:6564 (2023). doi:10.1038/s41467-023-42272-9.
- **[Asadiatouei2024]** Asadiatouei P, Salem CB, Wanninger S, et al. "Deep-LASI, single-molecule data analysis
  software." *Biophysical Journal* 123(17):2682–2695 (2024). doi:10.1016/j.bpj.2024.02.013. (Trace extraction "for
  all detected molecules, for colocalized molecules only, or for molecules detected in a given detection channel";
  the partner-in-both rule of §7.1, ADR-0127.)
- **[Vogel2012]** Vogel SS, van der Meer BW, Blank PS. "The impact of heterogeneity and dark acceptor states on FRET:
  implications for using fluorescent protein donors and acceptors." *PLoS ONE* 7(11):e49593 (2012).
  doi:10.1371/journal.pone.0049593. (Correction 2013-01-14.)
- **[Börner2018]** Börner R, Kowerko D, Hadzic MCAS, König SLB, Ritter M, Sigel RKO. "Simulations of camera-based
  single-molecule fluorescence experiments." *PLoS ONE* 13(4):e0195277 (2018). doi:10.1371/journal.pone.0195277.
- **[Hadzic2018]** Hadzic MCAS, Börner R, König SLB, Kowerko D, Sigel RKO. "Reliable state identification and
  state transition detection in fluorescence intensity-based single-molecule FRET data." *J. Phys. Chem. B*
  122(23):6134–6147 (2018). doi:10.1021/acs.jpcb.7b12483.
- **[Thomsen2020]** Thomsen J, Sletfjerding MB, Jensen SB, et al. "DeepFRET, a software for rapid and automated
  single-molecule FRET data classification using deep learning." *eLife* 9:e60404 (2020). doi:10.7554/eLife.60404.
- **[Götz2022]** Götz M, Barth A, Bohr SS-R, et al. "A blind benchmark of analysis tools to infer kinetic rate
  constants from single-molecule FRET trajectories." *Nature Communications* 13:5402 (2022).
  doi:10.1038/s41467-022-33023-3.
- **[CamposChavez2024]** Campos-Chavez E, Paul S, Zhou Z, Alonso D, Verma AR, Fei J, Mondragón A. "Translational
  T-box riboswitches bind tRNA by modulating conformational flexibility." *Nature Communications* 15:6592 (2024).
  doi:10.1038/s41467-024-50885-x. (The Dirichlet rate bounds of §7.7: the Source Data script
  `Kmatrix/CalculateKbounds.py` and its five published outputs.)
- **[Olivo-Marin2002]** Olivo-Marin J-C. "Extraction of spots in biological images using multiscale products."
  *Pattern Recognition* 35(9):1989–1996 (2002). doi:10.1016/S0031-3203(01)00127-3.
- **[Izeddin2012]** Izeddin I, Boulanger J, Racine V, et al. "Wavelet analysis for single molecule localization
  microscopy." *Optics Express* 20(3):2081–2095 (2012). doi:10.1364/OE.20.002081.
- **[Parthasarathy2012]** Parthasarathy R. "Rapid, accurate particle tracking by calculation of radial symmetry
  centers." *Nature Methods* 9(7):724–726 (2012). doi:10.1038/nmeth.2071.
- **[Crocker1996]** Crocker JC, Grier DG. "Methods of digital video microscopy for colloidal studies." *Journal of
  Colloid and Interface Science* 179(1):298–310 (1996). doi:10.1006/jcis.1996.0217.
- **[Kalafut2008]** Kalafut B, Visscher K. "An objective, model-independent method for detection of non-uniform
  steps in noisy signals." *Computer Physics Communications* 179(10):716–723 (2008). doi:10.1016/j.cpc.2008.06.008.
- **[König2013]** König SLB, Hadzic MCAS, Fiorini E, Börner R, Kowerko D, Blanckenhorn WU, Sigel RKO. "BOBA FRET:
  bootstrap-based analysis of single-molecule FRET data." *PLoS ONE* 8(12):e84157 (2013).
  doi:10.1371/journal.pone.0084157.
- **[Hyndman1996]** Hyndman RJ. "Computing and graphing highest density regions." *The American Statistician*
  50(2):120–126 (1996). doi:10.1080/00031305.1996.10474359.
- **[Hohlbein2014]** Hohlbein J, Craggs TD, Cordes T. "Alternating-laser excitation: single-molecule FRET and
  beyond." *Chemical Society Reviews* 43:1156–1171 (2014). doi:10.1039/C3CS60233H.
- **[Beal2003]** Beal MJ. *Variational Algorithms for Approximate Bayesian Inference.* PhD thesis, Gatsby
  Computational Neuroscience Unit, University College London (2003).
- **[Bishop2006]** Bishop CM. *Pattern Recognition and Machine Learning.* Springer (2006). ISBN 978-0-387-31073-2.
- **[Chen2016]** Chen T, Guestrin C. "XGBoost: A Scalable Tree Boosting System." *Proc. 22nd ACM SIGKDD* 785–794
  (2016). doi:10.1145/2939672.2939785.
- **[Lam2015]** Lam SK, Pitrou A, Seibert S. "Numba: A LLVM-based Python JIT compiler." *Proc. Second Workshop on
  the LLVM Compiler Infrastructure in HPC (LLVM '15)* Article 7 (2015). doi:10.1145/2833157.2833162.

Development standards & conventions (§12):

- **[ConventionalCommits]** *Conventional Commits 1.0.0* — a lightweight convention for commit-message structure
  that maps to SemVer. <https://www.conventionalcommits.org/en/v1.0.0/>
- **[SemVer]** Preston-Werner T. *Semantic Versioning 2.0.0.* <https://semver.org/spec/v2.0.0.html>
