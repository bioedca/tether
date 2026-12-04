<!--
SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
SPDX-License-Identifier: GPL-3.0-or-later
-->

# Test-fixture provenance

Small, defensible fixtures **derived** from the read-only `example-data/`
sibling (the real Mondragón-Lab acquisitions cited in `docs/PRD.md`). The large
originals — the ~0.9 GB UCKOPSB movie, its full `.tdat` and the video-010 `.tmap` — are
**never** committed (PRD §8 NFR-FIXTURES). The one committed `.tmap` is the bead map, in the
Git LFS tier ([Bead `.tmap`](#bead-tmap-decoder-input-lfs)). Regenerate with:

```sh
uv run --no-project --with h5py --with tifffile --with numpy \
    python scripts/make_fixtures.py
```

| Fixture | Purpose | Source file | Source size | Fixture size | Source SHA-256 | Notes |
|---|---|---|---|---|---|---|
| `tests/fixtures/movie_be_64x64x50.tif` | big-endian movie crop (M0 open; M1/M2 smoke) | `Bla_UCKOPSB_T-box_35pM_tRNA_600nM_010.tif` | 891,955,083 B | 417,990 B | `c4293f00ed2ac72d0aa6c55f0c3fbb4910e928eed8f2c4c73a3087cf109e8448` | cropped |
| `tests/fixtures/smd_4mol.hdf5` | 4-molecule tMAVEN SMD (M0.5/M2 parity) | `video10.hdf5` | 87,551 B | 87,551 B | `227930deeb3ca03d9ec437d37d72432944028f2bf2ceb07b00e2b7fd35301fe8` | verbatim copy |
| `tests/fixtures/smd_2mol.hdf5` | 2-molecule tMAVEN SMD (import round-trip) | `video 25,26,27,28.hdf5` | 61,780 B | 61,780 B | `95439c4bc54063a9abb753148e8ac6393396b095c4011c16818592dc3b5114db` | verbatim copy |
| `tests/fixtures/large/smd_281mol.hdf5` | 281-molecule population SMD (parity gate) | `model-source-smd-281mol.hdf5` | 3,925,718 B | 3,925,718 B | `286130c45a6792636689eb4e60d111439a5a3a7d1b0bb5dcfb5254e3f9e02263` | verbatim · **LFS** |
| `tests/fixtures/large/model_281mol.hdf5` | 4-state vbHMM model (parity gate) | `model.hdf5` | 2,621,011 B | 2,621,011 B | `8f78fa48ad0311fd75cc97a9e042adcf8e46032e275bef453b633e1cbef022a2` | verbatim · **LFS** |
| `tests/fixtures/aperture_oracle.npz` | aperture Sum-integration oracle (M0.5 S5) | `…010.tif` + `…010.mat` | 891,955,083 B + 9,053,155 B | 460,472 B | `c4293f00ed2ac72d0aa6c55f0c3fbb4910e928eed8f2c4c73a3087cf109e8448` + `af1b5be33aa63f87378df19a4a288cd23001409b5c40473201d1e7d19fb11886` | 6 donor crops + `don` oracle |
| `tests/fixtures/tdat_coloc_slice.tdat` | TIRFdata colocalization + detection slice (M0.5 S6 / M1 S9 decode) | `…010.tif…00-00.tdat` | 37,039,831 B | 131,296 B | `b6a911d48bc27cd1b5f43a4a4713c659c73b834cdbbc769e38176da24bfab47a` | coloc table + `ParticleDetectionMode` + MCOS `Channel` blob (per-channel `DetectionThreshold`) |
| `tests/fixtures/tmap_coeffs.npz` | Deep-LASI `.tmap` registration coefficients (M0.5 S6 registration) | `…20250718…13-40.tmap` | 3,872,385 B | 5,905 B | `7db0cf80d161847e620d820060dbbf856a3dca3dc3f1e5e8b8c44f9aa124f13f` | decoded degree-2 coeffs only |
| `tests/fixtures/acceptor_oracle.npz` | acceptor aperture-integration oracle via `.tmap` apply (M0.5 S5/S6) | `…010.tif` + `…010.mat` + `…13-40.tmap` | 891,955,083 B + 9,053,155 B + 3,872,385 B | 271,214 B | `c4293f00ed2ac72d0aa6c55f0c3fbb4910e928eed8f2c4c73a3087cf109e8448` + `af1b5be33aa63f87378df19a4a288cd23001409b5c40473201d1e7d19fb11886` + `7db0cf80d161847e620d820060dbbf856a3dca3dc3f1e5e8b8c44f9aa124f13f` | 6 acceptor crops + `acc` oracle |
| `tests/fixtures/bead_prealign_oracle.npz` | 4-DOF prealign oracle (M1 S5b registration) | `…20250721…15-36.tmap` + `map.tif` | 3,884,619 B + 792,946 B | 104,307 B | `a993036a53d1d4920fe2a1f8409a33889d0f72ca417162efc910845bc9c3f462` + `b538b539ee75add3509f2540c6182df80608b4f047c432588a5829eecf1d5d90` | 2 bead-channel crops + `.tmap` ground truth |
| `tests/fixtures/large/bead_prealign.tmap` | Deep-LASI `.tmap` decoder input (`read_tmap`, #733) | `…20250721…15-36.tmap` | 3,884,619 B | 3,853,675 B | `a993036a53d1d4920fe2a1f8409a33889d0f72ca417162efc910845bc9c3f462` | acquisition directory redacted (same length) · **LFS** |
| `tests/fixtures/deeplasi_export_slice.mat` | Deep-LASI `.mat` reader slice (M1 S9 oracle) | `…010.mat` | 9,053,155 B | 8,127 B | `af1b5be33aa63f87378df19a4a288cd23001409b5c40473201d1e7d19fb11886` | 4 mol × 80 frames: `fret_pairs` + 6 trace arrays; v5, real `movie_name` filename + redacted `movie_path` directory |
| `tests/fixtures/deeplasi_traces_slice.txt` | Deep-LASI `…-donc-accc-w.txt` reader slice (M1 S9 oracle) | `…010-donc-accc-w.txt` | 7,739,364 B | 6,412 B | `0892ae965a947003b5a131a2172fbfeef0967f5a5aa579cf591e45cae59b43af` | first 80 frames × 8 cols (4 mol, donor/acc interleaved) |

**Accessed:** 2026-06-22 (date `example-data/` was gathered onto this
workstation; see its `README.md`). The full source SHA-256 values above were computed from the
`example-data/` originals on 2026-11-14 (#552); every size and every earlier 16-hex prefix
matched. **Origin:** Mondragón Lab (Northwestern)
smFRET acquisitions — the project's own data, vendored here as test fixtures.
**License:** `GPL-3.0-or-later`, with the rest of the repository (REUSE blanket).

## Movie crop

<!-- make_fixtures.py: movie crop, begin -->
`movie_be_64x64x50.tif` is the **brightest 64×64 window**
(top-left pixel `(row=375, col=432)`) of the first
50 frames of the source movie, kept **big-endian uint16**
(shape `(50, 64, 64)`, axes `TYX`) so it exercises the M0 S7 big-endian reader and
the napari open path, and contains real molecules for M1/M2 extraction smoke.
<!-- make_fixtures.py: movie crop, end -->

## Aperture-integration oracle

`aperture_oracle.npz` validates the 21×21 aperture + Sum integration
(`tether.imaging.aperture`) against Deep-LASI on real data. It holds 6 donor-spot
crops (`crops`, shape `(6, 120, 21, 21)`, big-endian `uint16`) taken from the
first 120 frames of the source movie around the donor coordinate of 6 molecules,
each paired with that molecule's raw integrated donor trace `don_ref`
(`(6, 120)`) from the `.mat` export — the integration oracle. Also stored:
`molecule_index` (the source-`.mat` molecule index), `full_xy` (the 0-based
`[col, row]` of each spot in the full 512×512 frame), and `local_center`
(`[10, 10]`, the spot's `(row, col)` in every crop). The molecules are those
whose faithful donor integration correlates ≥ 0.9 with the oracle, ranked and the
top 6 kept (`donor-corr` 0.992–0.994). The acceptor channel is
registration-mapped (a `.tmap` apply) and is **not** in this fixture — it rides
the M0.5 S6 `.tdat`/`.tmap` decode. Regenerate with
`scripts/make_aperture_fixture.py`.

## TIRFdata colocalization slice

`tdat_coloc_slice.tdat` is a tiny **MATLAB v7.3** (`.tdat`-format) file derived
from the 37 MB UCKOPSB `.tdat`, holding the real `ParticlesColocalized` matrix
(250 molecules × 17 columns) reached through the same cell → object-reference →
`#refs#` path as the original, plus the three `Default{Alpha,Beta,Gamma}` scalars
(all `0` for this acquisition), the `ParticleDetectionMode` leaf (mode 2,
intensity), and the MCOS `Channel` object blob needed to decode the per-channel
`DetectionThreshold` (M1 S9 PR-C3c-decode-B). The MCOS retention is faithful, not
a stub: the real `#subsystem#/MCOS FileWrapper__` metadata and `temp/Channel`
object-reference markers are copied **verbatim**, along with every FileWrapper
heap cell small enough to be a scalar/short-vector value; the ~37 MB of
trace/patch arrays and the large per-channel images are dropped as null cells,
preserving cell indices so `tether.io.mcos` decodes it through the identical
`value + 2` heap path it walks on the real file. It stays in plain git yet
faithfully exercises the `tether.io.read_tdat` / `read_detection_settings`
decoders (coordinates + the Appendix-B factor remap + detection mode/threshold) in
the required test matrix. Regenerate with `scripts/make_tdat_fixture.py`.

## Deep-LASI `.tmap` registration coefficients

`tmap_coeffs.npz` holds the decoded degree-2 channel-registration transforms from
the 3.7 MB Deep-LASI `.tmap` (a classic MATLAB v5 MAT-file whose coefficients live
in the MCOS `__function_workspace__` blob). `scripts/make_tmap_fixture.py` runs the
real decoder (`tether.imaging.register.read_tmap`) and stores, per channel, the
`images.geotrans.PolynomialTransformation2D` coefficient vectors `A`/`B` (6 each)
and the input/output normalisation affines for both directions
(`ref_to_channel`, `channel_to_ref`), plus the crop rect and `MapParticles` bead
control points. The bulky per-channel result image is dropped, so it stays in
plain git yet lets the required test matrix validate the registration
*independently* of the source file: a native degree-2 fit from the committed
`.tdat` molecule pairs reproduces this imported map to RMS ≈ 0.43 px, agreeing
with it to within 1 px at 99 % of the Deep-LASI molecule positions (the §9
M0.5(b) registration-residual gate, ≤ 0.5 px). This is registration
*faithfulness*, not colocalization recall — the "≥ 95 % of molecules matched
within 1 px" recall gate needs the M1 detection + colocalization pipeline (the
`.tmap`'s own residual to the actual acceptor molecules is median > 1 px). The
`read_tmap` decoder (which leans on a scipy private MAT-5 reader, validated
against **scipy 1.18.0**) is re-checked against this fixture by a
data-present-only test (skipped when the external `.tmap` is absent, e.g. the
default CI checkout). Regenerate with `scripts/make_tmap_fixture.py`.

## Acceptor-intensity oracle

`acceptor_oracle.npz` completes the M0.5(b) aperture-integration comparison for
the **acceptor** channel (the donor half is `aperture_oracle.npz`). The acceptor
is reached through the registration: each donor coordinate is warped into the
acceptor channel's full-frame position with
`tether.imaging.register.TmapChannel.reference_to_channel_image` (which folds in
the acceptor crop origin `[256, 0]` — Deep-LASI registers channel-local
sub-images, `tools/processImage.m`), then a 21×21 aperture is Sum-integrated there
and compared to the `.mat` raw acceptor trace `acc`. It holds 6 acceptor-spot
crops (`crops`, shape `(6, 70, 21, 21)`, big-endian `uint16`) from the first 70
frames around each warped position, each paired with the molecule's raw acceptor
trace `acc_ref` (`(6, 70)`); also `molecule_index`, `pacc` (the acceptor
first-bleach frame), `warped_xy` (full-frame `[x, y]`, all in the acceptor half
`x > 256`), `snapped_xy` (the crop-centre pixel), and `local_center` (`[10, 10]`).
**Acceptor signal is sparse in this field.** Under donor-only excitation (no ALEX
here, `Default Alpha = 0`), acceptor emission arises from FRET and is low or
absent when FRET is low or the acceptor is dark/bleached (Roy, Hohng & Ha 2008,
*Nat. Methods*; Hellenkamp et al. 2018, *Nat. Methods*) — so across all 250
molecules the median correlation is ≈ 0.50 and a broad high-correlation gate like
the always-bright donor's is not achievable here. The fixture
therefore keeps the **strongest-acceptor-signal** molecules (top pre-bleach `acc`
std), validated over the **pre-acceptor-bleach window** where the signal exists —
the `.tmap` apply + aperture recovers the Deep-LASI acceptor intensity (median
corr ≈ 0.85, best ≈ 0.99 across the committed set). This is the *loose* M0.5
preview; the strict broad gate is M1 (PRD §4 M1 / §9 M1). Regenerate with
`scripts/make_acceptor_fixture.py`.

## 4-DOF prealign oracle

`bead_prealign_oracle.npz` validates the M1 S5b Fourier-Mellin similarity
prealign (`tether.imaging.register.estimate_similarity_prealign`, the faithful
analogue of Deep-LASI `imregcorr(...,'similarity')`, `createMapPhaseCorr.m:11`).
It is derived from the **bead-calibration** acquisition staged by the maintainer
(closing the data-gap ADR-0012 flagged):

- Source `map.tif` (792,946 B, sha256 `b538b539ee75add3509f2540c6182df80608b4f047c432588a5829eecf1d5d90`)
  — a single 512×512 contrast-stretched `uint8` bead field, split left/right at
  column 256 (donor cols 0–255, acceptor 256–511), saved as 3 byte-identical
  pseudo-RGB planes.
- Source `…20250721_2025-07-21_15-36.tmap` (3,884,619 B, sha256
  `a993036a53d1d4920fe2a1f8409a33889d0f72ca417162efc910845bc9c3f462`) — the
  paired Deep-LASI registration map (decoded by `read_tmap`).

The fixture holds the two real 256×256 centred channel crops (`donor`,
`acceptor`, `uint8`) plus the **ground-truth acceptor→donor similarity** in the
crop's local `[x, y]` frame (`gt_scale` 1.00114, `gt_rotation_deg` +0.0382,
`gt_translation` ≈ `[-7.59, -1.91]`), obtained by sampling the decoded `.tmap`
polynomial on a grid and least-squares (Umeyama) fitting a similarity (grid fit
residual 0.192 px); also `donor_crop_offset` `[0, 128]` and `acceptor_crop_offset`
`[256, 128]` (`[col, row]`). Since ADR-0089 (#780) the estimator gives, on the
real pair, Δscale 0.0033, Δrotation 0.25°, Δtranslation 0.77 px. The crop holds
14 bead pairs, whose own similarity fit has a bootstrap scale SD of 0.0023 (seed 0,
300 resamples; locked by `test_real_crop_scale_uncertainty_is_above_the_old_limit`
in `tests/test_register_prealign.py`), so it checks the scale only to 0.005; the earlier "Δscale 0.0002" was the gap between the
old estimate 1.00135, one 0.0014 log-polar grid step above 1.0, and the ground
truth, not a measurement (ADR-0089).

**Validation scope.** `map.tif` is a contrast-stretched, partly-saturated display
export — its FFT magnitude is DC-dominated, so it can only validate the
near-identity *real* relationship (the crop's ground truth above — rotation
~0.04°, scale ~0.11% off unity), not
large-warp *recovery* (verified: saturating an otherwise-recoverable synthetic
bead field to `uint8` breaks Fourier-Mellin recovery). Large-warp recovery of the
estimator is therefore unit-tested separately on a deterministic non-saturated
synthetic bead field (`tests/test_register_prealign.py`); this fixture proves the
estimator reports the **true similarity on real bead images**. **Accessed:**
2026-06-27. **License:** GPL-3.0-or-later (Mondragón Lab, Northwestern).
Regenerate with `scripts/make_bead_prealign_fixture.py`.

## Bead `.tmap` (decoder input, LFS)

`tests/fixtures/large/bead_prealign.tmap` (3,853,675 B, sha256
`8dc33e5c08ff765cf34940ec2e89b72cad3c19abecb7fa2f718f544a4aa46b9b`, Git LFS) is the bead
`.tmap` of the section above (source sha256 `a993036a53d1d4920fe2a1f8409a33889d0f72ca417162efc910845bc9c3f462`, verified when it was copied from the
maintainer's workstation on 2026-11-11). It lets `read_tmap` run on a real file: the
`large-fixtures` job decodes it and compares the result with `bead_prealign_oracle.npz`
(`tests/test_register.py`), and runs one `tether extract --tmap` end to end
(`tests/test_extract_cli.py`). **Transformation:** the source stores the absolute acquisition
directory in six strings; each is replaced by a placeholder of the same byte length and the
element that holds them is recompressed. No other byte changes, and `read_tmap` decodes the copy
to exactly the same channels. The 1 MB plain-git limit does not permit a plain commit, so the
file is in LFS (#733, maintainer decision B1). **License:** GPL-3.0-or-later (Mondragón Lab,
Northwestern), the licence of its decoded numbers. Regenerate with
`scripts/make_bead_tmap_fixture.py` (the output SHA-256 can change with the zlib version; the
decoded content cannot).

## Deep-LASI export slice (M1 S9 extraction oracle)

`deeplasi_export_slice.mat` and `deeplasi_traces_slice.txt` are the committed,
plain-git inputs for the `tether.io.deeplasi` validation reader — the reader that
supplies Deep-LASI's own result as the ground-truth oracle for the M1
extraction-vs-Deep-LASI acceptance gate (PRD §9 M1, §8 NFR-VALID (a)). The full
exports (≈ 9 MB `.mat` + ≈ 7.7 MB `.txt`) stay external; each slice keeps the
**first 4 molecules × first 80 frames** of the real
`DeepLASI_MAT_export_…010.mat` / `…-donc-accc-w.txt`:

- `deeplasi_export_slice.mat` — `fret_pairs` (4×4 donor/acceptor pixel
  coordinates) + the six `(4, 80)` trace arrays (`don`/`donc`/`bdon`,
  `acc`/`accc`/`bacc`), re-saved as a compressed MATLAB **v5** `.mat` (the on-disk
  format of the real export, `format='5'`). The real `movie_name` (the
  source-movie **filename**) is committed verbatim; `movie_path` — which in the
  real export is an **absolute workstation directory** (a distinct field) — is
  **redacted** to `<redacted-directory>`. `exportedby` (`TRacer_v1`) is kept
  verbatim.
- `deeplasi_traces_slice.txt` — the matching first 80 frames × 8 columns (the same
  4 molecules, donor/acceptor interleaved) at the source's 5-decimal text
  precision. By construction it equals the `.mat` `donc`/`accc` to that rounding,
  the same identity the data-present test locks across all 250 molecules of the
  full export.

**Accessed:** 2026-06-22. **License:** GPL-3.0-or-later (Mondragón Lab,
Northwestern). Regenerate with `scripts/make_deeplasi_fixture.py`.

## kinSoftChallenge simulated datasets (M8 kinetics oracle) — **CC-BY-4.0**

Unlike every fixture above (Mondragón-Lab data, GPL-3.0-or-later), these are
**external third-party data under a different license**: the kinSoftChallenge
simulated datasets [Götz2022], deposited by **Markus Götz & Sonja Schmid** at
Zenodo **doi:10.5281/zenodo.5701310** under **CC-BY-4.0**. They are annotated
CC-BY-4.0 in `REUSE.toml` (an `override` entry) and attributed in `NOTICE`;
attribution travels with them. The `MATLAB_simulator.zip` from the same record is
**not** vendored (PRD N2 — Tether ships no data simulator).

- `tests/fixtures/large/kinsoft_sim.hdf5` (2,088,914 B · **LFS**) — the three
  simulated datasets repacked into one HDF5, one group per difficulty level:
  `level1` (`Fig2`, 75 traces, dt 0.2 s), `level2` (`Fig3`, 150, dt 0.1 s),
  `level3` (`Fig4`, 250, dt 0.2 s). Each group holds `idd`/`ida`/`iaa`/`fret_e`
  as `(n_traces, max_frames)` float32 arrays zero-padded past each trace's
  `length`, plus the source-zip name and its SHA-256. It backs the M8
  kinetics-validation oracle (PRD §8 NFR-VALID(c), §9 M8): fitted rates on a level
  must fall within that dataset's reported inter-tool spread (**advisory**).
- `tests/fixtures/kinsoft_trace_sample.txt` (1,979 B · plain git) — one raw
  challenge trace verbatim (`sim_dataset_Fig4/sim_level3_final_publish/trace_58.txt`,
  42 frames), so the raw `.txt` reader (`tether.io.read_kinsoft_trace`) is
  exercised in the required matrix. `test_kinsoft_io.py` also asserts it equals
  its row inside the packed fixture.

| Source (in the Zenodo record) | Size | SHA-256 |
|---|---|---|
| `sim_dataset_Fig2.zip` | 859,187 B | `07af3ab1b7e7427ab93b423fbc302cac112ea4487391c5cfdbc9b6668827344c` |
| `sim_dataset_Fig3.zip` | 1,267,442 B | `f738698227eef76a2d1cd0118ca81453233a9d913de12ee2e6266888ee9eb284` |
| `sim_dataset_Fig4.zip` | 948,240 B | `cfecd68f8917b7e96d5f8eb1c838a1a0462f554d409ffc9671c072ba626d6425` |

**Accessed:** 2026-07-13 (downloaded from Zenodo). **License:** CC-BY-4.0
(Götz & Schmid) — **not** GPL-3.0. Regenerate by downloading the three zips from
the record, then:

```sh
uv run --no-project --with h5py --with numpy \
    python scripts/make_kinsoft_fixture.py --source <dir-with-the-3-zips>
```

Both files, and the three source zips, have entries in `tests/reference_data/manifest.toml`
(ids `kinsoft-sim-packed`, `kinsoft-trace-sample`, `kinsoft-sim-fig2` to `kinsoft-sim-fig4`;
ADR-0073). The weekly `reference-data` job downloads the zips, verifies the checksums above, and
compares `kinsoft_trace_sample.txt` with its member of `sim_dataset_Fig4.zip` (verified again on
2026-11-11).

### Measured traces with a per-trace vbFRET path (Marzano et al., #797)

Two condition folders of measured two-color smFRET traces by **Nicholas Marzano et al.**, each
trace with the per-trace vbFRET_nov12 idealization the authors analysed, under **CC-BY-4.0**
(annotated in `REUSE.toml`, attributed in `NOTICE`; ADR-0090). Each `.dat` member has five
columns: frame, donor, acceptor, FRET (= A / (D + A)), idealized FRET.

- `tests/fixtures/marzano_ppr_rnaanticognate.tar.xz` (482,520 B · plain git) — every `.dat`
  file of `Figure_2/Validation_data/RNAanticognate` in `Figure_2.zip` (114 traces), byte for
  byte. Marzano N, et al., Nucleic Acids Res 52(22):14154-14170 (2024),
  doi:10.1093/nar/gkae984 (PMC11662938). One 532 nm laser, 200 ms frames, MASH-FRET v1.2.2 with
  cross-talk correction, vbFRET_nov12 (hyperparameters 1.5 and 0.5).
- `tests/fixtures/marzano_chaperone_kjg_231027.tar.xz` (465,640 B · plain git) — every `.dat`
  file of `Fig1_FigS1_FigS2/single-molecule/KJG/KJG_231027` in `Fig1_FigS1_FigS2.7z` (68
  traces), byte for byte. Marzano NR, et al., Sci Adv 12(31):eaeg5464 (2026),
  doi:10.1126/sciadv.aeg5464 (PMC13418734). vbFRET_nov12 with at most 5 states, mu 1.5,
  beta 0.5. #797 names `KJE/KJE_231212` first; that folder is 925 kB even as `.tar.xz`, over
  the 512 KiB plain-git limit, so the smaller whole folder is used.
- `tests/fixtures/reference/marzano/ppr_dwells.csv`,
  `tests/fixtures/reference/marzano/ppr_transitions.csv`,
  `tests/fixtures/reference/marzano/chaperone_dwells.csv` and
  `tests/fixtures/reference/marzano/chaperone_transitions.csv` — the dwell and transition tables of `nmarzano/smFRET_module` v1.0.3 (MIT, Zenodo doi:10.5281/zenodo.16791519,
  archive SHA-256 `54f17fe4e0bd7bccaca172856cbe58fc4107034e378ea0b99cc01cb4ed2ab8a6`), run once
  outside the product on the two fixtures. `smfret_module_run.json` beside them (Tether's own
  record) names the functions, the Python 3.12.13 and pandas 3.0.3 versions, and the SHA-256 of
  every input and output.

| Source (in the Zenodo record) | Size | MD5 | SHA-256 |
|---|---|---|---|
| `Figure_2.zip` (doi:10.5281/zenodo.11323228) | 21,570,519 B | `79369fb2c4928eada9faaab0e7a79d3e` | `f6f8beffac601d933d6e897ce808c1fcb45f27dc226ab6f11de6118bb50fcd10` |
| `Fig1_FigS1_FigS2.7z` (doi:10.5281/zenodo.17118152) | 44,432,881 B | `ddd668077b669fffc5f15551ec9ed184` | `92f94bbd6373edab7875b4dc21e6e2cfa00efaf39a8a45e5bbc74573abd2aac7` |

**Accessed:** 2026-11-13 (downloaded from Zenodo; checksums verified). **License:** CC-BY-4.0
(Marzano et al.) — **not** GPL-3.0. Regenerate by downloading both archives and the
smFRET_module v1.0.3 archive, then:

```sh
uv run --no-project --with py7zr python scripts/make_marzano_fixture.py fixtures \
    --source <dir with Figure_2.zip and Fig1_FigS1_FigS2.7z>
uv run --no-project --with pandas python scripts/make_marzano_fixture.py tables \
    --module <nmarzano-smFRET_module-v1.0.3.zip from Zenodo 16791519>
```

The member bytes are the reference; the `.tar.xz` bytes can differ with another liblzma build.
All six files and the two archives have entries in `tests/reference_data/manifest.toml` (ids
starting with `marzano-`).

### kinSoftChallenge ground-truth kinetic models (M8 kinetics oracle)

The **blind-challenge** trace files above carry no ground truth. The M8 within-spread
oracle (`schema/kinsoft_reference.json`, PRD §11.2, ADR-0048) needs the simulated
datasets' ground-truth rate constants and the reported inter-tool spread; both are
**transcribed from the paper's open-access Supplementary Information** [Götz2022]
(doi:10.1038/s41467-022-33023-3, CC-BY — numeric facts, not a copy of the expression):

- **Suppl. Table 5** (simulation parameters, kinetic-model diagrams) → the 2-state
  Fig. 2 ground truth **k₁₂ = 0.15 s⁻¹ (low→high), k₂₁ = 0.22 s⁻¹ (high→low)**
  (sampling 5 s⁻¹, 75 traces), and the Fig. 3 (3-state) diagram.
- **Suppl. Table 1** (Fig. 4 ground-truth rate matrix) → the full 4-state level-3
  model (k₁₂ = 0.053, k₁₄ = 0.018, k₂₁ = 0.080, k₂₃ = 0.250, k₃₂ = 0.680,
  k₄₁ = 0.032 s⁻¹; all other off-diagonal rates 0).
- **Main text** → the reported inter-tool spread: the 14 analyses inferred 2-state
  rates within a maximum **12 % of ground truth** (5 % average), above a ≥ 3 % (1σ)
  finite-dataset floor — the advisory acceptance band.

`schema/kinsoft_reference.json` is Tether's own (GPL-3.0) compilation of these
values with full source provenance; only `level1` has an active, band-checked oracle.
Levels 2 and 3 are fitted and reported, never band-checked (#717, ADR-0081).

### kinSoftChallenge simulator settings (the ground truth of levels 2 and 3, #717)

Since #717 the ground truth of levels 2 and 3 is read, not transcribed: the record's
`MATLAB_simulator.zip` holds the settings file the simulator read for each level, and
`tests/_kinsoft_config.py` parses it. The three files are copied **verbatim** (byte for
byte, `-text` in `.gitattributes`, outside the whitespace hooks):

- `tests/fixtures/kinsoft_simulator/Config_simulation_round_1_level_1.cfg` (2,942 B)
- `tests/fixtures/kinsoft_simulator/Config_simulation_round_1_level_2.cfg` (3,074 B)
- `tests/fixtures/kinsoft_simulator/Config_simulation_round_1_level_3.cfg` (3,034 B)

| Source (in the Zenodo record) | Size | SHA-256 |
|---|---|---|
| `MATLAB_simulator.zip` | 26,527 B | `0a3c65403782fb1378b600fad9a26da8d99b5f955127f6ddb884afcaa3ed20b4` |

The members are `MATLAB_simulator/Config_simulation_round_1_level_N.cfg`; their own
checksums are in `tests/reference_data/manifest.toml` (ids `kinsoft-simulator` and
`kinsoft-settings-level1` to `kinsoft-settings-level3`), and the weekly `reference-data`
job compares each committed file with its member. **Accessed:** 2026-11-12 (downloaded
from Zenodo; the record's MD5 `49ef3a860a2e05d01233466ccbd06169` also matched).
**License:** CC-BY-4.0, the licence of the record. The zip also holds a `license.txt` that
grants MIT terms to Markus Götz's simulator code; Tether copies none of that code (PRD N2).

The files changed two recorded values. The level-2 entry had read the 1↔2 rates from the
Suppl. Table 5 diagram as k₁₂ = 0.05 and k₂₁ = 0.30 s⁻¹; the settings file gives
q₁₂ = 0.30 (low→mid) and q₂₁ = 0.05 s⁻¹ (mid→low), and Tether's 3-state fit agrees with
the file on which direction is faster. The level-3 rates of Suppl. Table 1 equal the
file's under a renumbering of the states (`settings_state_of` in the JSON).

## MreC-MreD ebFRET sessions (report-only ebFRET comparison, #719) — **CC-BY-4.0**

Single-molecule FRET data of the MreC-MreD study, deposited by **Gilman, Shlosman, Samé Guerra,
Domecillo, Fivenson, Bourrett, Bernhardt, Polizzi, Loparo and Kruse** at Zenodo
**doi:10.5281/zenodo.13910538** (2024) under **CC-BY-4.0**. Annotated CC-BY-4.0 in `REUSE.toml`
and attributed in `NOTICE`. The record's MATLAB code and its `smFRET histograms.xlsx` are **not**
vendored.

- `tests/fixtures/large/ebfret_mrec_sessions.hdf5` (11,729,129 B · **LFS**) — the 11 ebFRET
  session files (`Data/ebFRET outputs/<figure>/<condition>/<condition>-ebFRET.mat`) repacked, one
  group per `<figure>/<condition>`: the fitted traces (`donor`, `acceptor`, NaN-padded float64,
  with `length` and the 0-based crop `crop_min`/`crop_max`) and the stored result for the
  number of states the session shows (`@nstates`): the empirical-Bayes prior state means
  `prior_mu` and the expected-occupancy fractions `population`. Each group records its member
  name, the member's SHA-256 and the MAT-file header. One series of one frame
  (`Figure 2/A29C-T201C+MreD`) is left out (`@n_left_out`). It backs the report-only comparison
  in `tests/test_ebfret_sessions_sidecar.py`.

| Source (in the Zenodo record) | Size | SHA-256 |
|---|---|---|
| `Data.zip` | 46,017,564 B | `175ebcca622dd2e5e56d5ced2e610e236723da93570946e58d5a64f67ed9f932` |

Zenodo states MD5 `a021a0ff561013d483f220adeb1d1c91` for the zip, which the download matched.
**Accessed:** 2026-11-12. **License:** CC-BY-4.0 — **not** GPL-3.0.

The fixture reads only the session files, because each holds both the traces ebFRET fitted and the
result. In the record five `traces.dat` exports do not belong to the session beside them: the
`A29C-T201C` and `A33C-T201C` files are exchanged, so are the two `+MreD` files, and
`MreC-F36R-MreD-traces.dat` is a byte copy of `MreC-L39E-MreD-traces.dat` (their row and
molecule counts against the sessions show it). Regenerate with:

```sh
python scripts/make_ebfret_sessions_fixture.py --source <dir-with-Data.zip>
```

Both files have entries in `tests/reference_data/manifest.toml` (ids `ebfret-mrec-data`,
`ebfret-mrec-sessions`; ADR-0073). The weekly `reference-data` job downloads the zip, verifies
its checksum and compares every array of the committed fixture with a fresh extraction.

## Source Data of Campos-Chavez et al. 2024 (paper reference data) — **CC-BY-NC-ND-4.0**

**External data under a licence that permits no shared Adapted Material.** The Source Data of the maintainer's
study (Campos-Chavez E, Paul S, Zhou Z, Alonso D, Verma AR, Fei J, Mondragón A,
*Nature Communications* 15:6592 (2024), **doi:10.1038/s41467-024-50885-x**) is published by Springer
Nature under **CC BY-NC-ND 4.0**. The files below are **unchanged** members of the archive
`41467_2024_50885_MOESM4_ESM.zip`, byte for byte; nothing was converted, cropped, corrected or
re-encoded, and under the project rule of ADR-0083 none may be. That rule is stricter than the
licence, which permits sharing the material in whole or in part and technical format modifications
(§2(a)(1)(A), §2(a)(4)), but not sharing Adapted Material (§1(a)) such as a corrected copy. They are for non-commercial use only. They are annotated
`CC-BY-NC-ND-4.0` in `REUSE.toml` and attributed in `NOTICE`; the hooks that rewrite whitespace and
ruff skip their directories, and `.gitattributes` keeps their bytes (`-text`) on every OS.

| Source archive | Size | SHA-256 |
|---|---|---|
| `41467_2024_50885_MOESM4_ESM.zip` | 94,911,677 B | `83141ce0dc63db35aae2a3f17d793df003de7460651a68b13cd3f2e6f9376c71` |

**Download URL:**
`https://static-content.springer.com/esm/art%3A10.1038%2Fs41467-024-50885-x/MediaObjects/41467_2024_50885_MOESM4_ESM.zip`
(the Source Data link of the article page; Python `urllib` with default headers answered HTTP 200).
**Retrieved:** 2026-11-12. The archive has 154 files and no top-level folder, so each committed path
below the fixture directory is the member path.

| Committed file | Archive member | Size | SHA-256 | Tier |
|---|---|---|---|---|
| `tests/fixtures/campos_chavez_2024/ErrorCalculations_CodeAndSourceData/ErrorsDoubleExponential/CalculateDoubleExponentialErrors.py` | `ErrorCalculations_CodeAndSourceData/ErrorsDoubleExponential/CalculateDoubleExponentialErrors.py` | 1,520 B | `0780f46cffa547b7a58a5bd8271639b78a7e4be14b7460f67c6b0b7d215b0523` | git |
| `tests/fixtures/campos_chavez_2024/ErrorCalculations_CodeAndSourceData/ErrorsDoubleExponential/Double-RAG-0.out` | `ErrorCalculations_CodeAndSourceData/ErrorsDoubleExponential/Double-RAG-0.out` | 144 B | `bb5ef7d3f8c2de204a7f6c546e3a3ad270e73c33e8c815f4bcabbab48619fd12` | git |
| `tests/fixtures/campos_chavez_2024/ErrorCalculations_CodeAndSourceData/ErrorsDoubleExponential/Double-RAG-0.txt` | `ErrorCalculations_CodeAndSourceData/ErrorsDoubleExponential/Double-RAG-0.txt` | 72 B | `653e64a5f8a6290f8d1791674979900334c43a4ef402971c2df1f1cefea5b461` | git |
| `tests/fixtures/campos_chavez_2024/ErrorCalculations_CodeAndSourceData/ErrorsDoubleExponential/Double-RAG-4.out` | `ErrorCalculations_CodeAndSourceData/ErrorsDoubleExponential/Double-RAG-4.out` | 144 B | `c1d30c7438f4bf239dbcb5a4fb8cb74f39a318daa2f6bb3f72e94aaf001800cf` | git |
| `tests/fixtures/campos_chavez_2024/ErrorCalculations_CodeAndSourceData/ErrorsDoubleExponential/Double-RAG-4.txt` | `ErrorCalculations_CodeAndSourceData/ErrorsDoubleExponential/Double-RAG-4.txt` | 72 B | `7749cb8b610e085d0e2498debbefa346ac350bf87bd5f5b2abf79917600049e7` | git |
| `tests/fixtures/campos_chavez_2024/ErrorCalculations_CodeAndSourceData/ErrorsDoubleExponential/Double-Wt+NCCA-2State-0.out` | `ErrorCalculations_CodeAndSourceData/ErrorsDoubleExponential/Double-Wt+NCCA-2State-0.out` | 145 B | `a3cee5cdb477d364849ce8629dc2ace7051e65097062241d69f9cf15ad97481c` | git |
| `tests/fixtures/campos_chavez_2024/ErrorCalculations_CodeAndSourceData/ErrorsDoubleExponential/Double-Wt+NCCA-2State-0.txt` | `ErrorCalculations_CodeAndSourceData/ErrorsDoubleExponential/Double-Wt+NCCA-2State-0.txt` | 74 B | `d5518bb602c4cebb40cb313c179c765d87789b4ec6129c2f3a1c6ca9dece58d9` | git |
| `tests/fixtures/campos_chavez_2024/ErrorCalculations_CodeAndSourceData/ErrorsDoubleExponential/Double-Wt+NCCA-5.out` | `ErrorCalculations_CodeAndSourceData/ErrorsDoubleExponential/Double-Wt+NCCA-5.out` | 144 B | `6d89cc6cf888bb7797bd4439b17e2c99b7c7718da0f1d908c679d292f3ea7f4e` | git |
| `tests/fixtures/campos_chavez_2024/ErrorCalculations_CodeAndSourceData/ErrorsDoubleExponential/Double-Wt+NCCA-5.txt` | `ErrorCalculations_CodeAndSourceData/ErrorsDoubleExponential/Double-Wt+NCCA-5.txt` | 70 B | `80b0acb9f3abe12ac30776cce6f7bd8319fffc9f2c17f3b339c4317695658ed6` | git |
| `tests/fixtures/campos_chavez_2024/ErrorCalculations_CodeAndSourceData/ErrorsDoubleExponential/Double-Wt+Wt-0.out` | `ErrorCalculations_CodeAndSourceData/ErrorsDoubleExponential/Double-Wt+Wt-0.out` | 145 B | `6b114de98635bd9660de84c99001705cce8f33fdb3dc0f7aae92a163ab120002` | git |
| `tests/fixtures/campos_chavez_2024/ErrorCalculations_CodeAndSourceData/ErrorsDoubleExponential/Double-Wt+Wt-0.txt` | `ErrorCalculations_CodeAndSourceData/ErrorsDoubleExponential/Double-Wt+Wt-0.txt` | 72 B | `84847b6caa0e99da38cb6df70e7a5cd97f7bf8825436bc22eccf9c1a172b0462` | git |
| `tests/fixtures/campos_chavez_2024/ErrorCalculations_CodeAndSourceData/ErrorsDoubleExponential/Double-Wt+Wt-4.out` | `ErrorCalculations_CodeAndSourceData/ErrorsDoubleExponential/Double-Wt+Wt-4.out` | 142 B | `15d413040cec187d01d40b6e90a9c642d54db326593e83865f89ec8269c387da` | git |
| `tests/fixtures/campos_chavez_2024/ErrorCalculations_CodeAndSourceData/ErrorsDoubleExponential/Double-Wt+Wt-4.txt` | `ErrorCalculations_CodeAndSourceData/ErrorsDoubleExponential/Double-Wt+Wt-4.txt` | 70 B | `ba2ff1aa1320b87ec1c723e413b41f77253bea3c414281b578e0b8bd7fbc2886` | git |
| `tests/fixtures/campos_chavez_2024/ErrorCalculations_CodeAndSourceData/Kmatrix/CalculateKbounds.py` | `ErrorCalculations_CodeAndSourceData/Kmatrix/CalculateKbounds.py` | 3,995 B | `81d06b5b1be8ef29558ff9e7c91c932d9fda871bdb28aab642398c62f77e3320` | git |
| `tests/fixtures/campos_chavez_2024/ErrorCalculations_CodeAndSourceData/Kmatrix/DeltaDiscriminator.out` | `ErrorCalculations_CodeAndSourceData/Kmatrix/DeltaDiscriminator.out` | 569 B | `69757bbaa36d1840bcaa2fc88e9cf7453fc2756a30930d7c54ad69626a189825` | git |
| `tests/fixtures/campos_chavez_2024/ErrorCalculations_CodeAndSourceData/Kmatrix/DeltaDiscriminator.txt` | `ErrorCalculations_CodeAndSourceData/Kmatrix/DeltaDiscriminator.txt` | 58 B | `176ef1d7ac986dc96756322fb539db59eee2cfc247ef4895c03d3011b65355ef` | git |
| `tests/fixtures/campos_chavez_2024/ErrorCalculations_CodeAndSourceData/Kmatrix/DeltaNCCA.out` | `ErrorCalculations_CodeAndSourceData/Kmatrix/DeltaNCCA.out` | 560 B | `b73bb640abc6fa9dd299a493f34be3d845c63785868f8cb5ff0b95a6404bb1eb` | git |
| `tests/fixtures/campos_chavez_2024/ErrorCalculations_CodeAndSourceData/Kmatrix/DeltaNCCA.txt` | `ErrorCalculations_CodeAndSourceData/Kmatrix/DeltaNCCA.txt` | 64 B | `630ba34cffaf35051091dd8cbe0357d81f4a427040c7e238dd846252e27d3523` | git |
| `tests/fixtures/campos_chavez_2024/ErrorCalculations_CodeAndSourceData/Kmatrix/LinkerMutant.out` | `ErrorCalculations_CodeAndSourceData/Kmatrix/LinkerMutant.out` | 958 B | `cacf2aa7aac53a750f534e26b0605711d8f7c8355357f668674cee42d368ca5e` | git |
| `tests/fixtures/campos_chavez_2024/ErrorCalculations_CodeAndSourceData/Kmatrix/LinkerMutant.txt` | `ErrorCalculations_CodeAndSourceData/Kmatrix/LinkerMutant.txt` | 137 B | `36987a7fcd37d9acb6f5ae61492d3a181411287ae15f0442e7e604be818abb13` | git |
| `tests/fixtures/campos_chavez_2024/ErrorCalculations_CodeAndSourceData/Kmatrix/RAGmutant.out` | `ErrorCalculations_CodeAndSourceData/Kmatrix/RAGmutant.out` | 1,497 B | `1e820cf6eed492e6602609ab44b7751203721e3e7f37b01fe17b33e77b226a1c` | git |
| `tests/fixtures/campos_chavez_2024/ErrorCalculations_CodeAndSourceData/Kmatrix/RAGmutant.txt` | `ErrorCalculations_CodeAndSourceData/Kmatrix/RAGmutant.txt` | 241 B | `ce380d66829cf948aada4f617e2453f4613b0c43d9c053c26642cd939e78f790` | git |
| `tests/fixtures/campos_chavez_2024/ErrorCalculations_CodeAndSourceData/Kmatrix/Wt-Wt.out` | `ErrorCalculations_CodeAndSourceData/Kmatrix/Wt-Wt.out` | 954 B | `295844a39d61fa2572e47f6c1f13fcbe1b787f7f6cfb56b05693aa7225b71bc2` | git |
| `tests/fixtures/campos_chavez_2024/ErrorCalculations_CodeAndSourceData/Kmatrix/Wt-Wt.txt` | `ErrorCalculations_CodeAndSourceData/Kmatrix/Wt-Wt.txt` | 135 B | `d35a52f44cdcd4ff8157c045eeca5083412ba28751a159ece27b36c156f4f481` | git |
| `tests/fixtures/campos_chavez_2024/checkTDP.py` | `checkTDP.py` | 2,174 B | `5cd40c12d8f6bcc7caf611639fc63249368cfde0a1cf1647f460b87b5d7002ee` | git |
| `tests/fixtures/large/campos_chavez_2024/smFRET_SourceData/intraFRET_WT+WT_13uM.txt` | `smFRET_SourceData/intraFRET_WT+WT_13uM.txt` | 6,723,000 B | `0f4c89027159593e885e02cdc7800218aed540bc1b44ccdd29d4846064a58839` | **LFS** |

**One member is not committed:**
`ErrorCalculations_CodeAndSourceData/FractionOfClosedState/ErrorFractionOfClosedState.ipynb`
(508,299 B, `50c413e49720c4fbec076cc442c3f3a2fe8d203846e2494b9661e05297dde8c0`). Its saved cells
hold absolute paths of a personal computer, and this repository holds no private path. The
licence forbids a redacted copy, so the notebook stays in the archive only; the weekly job
verifies it there with the archive checksum.

The trace matrix is the smallest file of `smFRET_SourceData/`. Two members have that size,
`intraFRET_WT+WT_13uM.txt` and `intraFRET_WT+WT_5uM.txt`, and they are byte-identical in the
publisher's archive (both `0f4c89027159593e885e02cdc7800218aed540bc1b44ccdd29d4846064a58839`); the first in archive order is committed. A check that
reads both files from the downloaded archive gets the same traces twice.

**`Kmatrix/CalculateKbounds.py` does not parse** (`IndentationError` at line 51: five spaces where
its block has four). The publisher's file and the copy that the audit of #695 read are
byte-identical (`81d06b5b1be8ef29558ff9e7c91c932d9fda871bdb28aab642398c62f77e3320`), so the fault is in the published file. The licence forbids a
corrected copy, so tests use the `.txt` inputs and `.out` outputs and never import the script.

Every file has an entry in `tests/reference_data/manifest.toml` (ids `campos2024-…`, with
`extract_member`), and the archive has the `download` entry `campos2024-source-data`. The weekly
`reference-data` job downloads the archive, verifies the checksum above, and compares each committed
file with its member (`tests/test_reference_data_download.py`).

## PySMACKS tutorial reference (PySMACKS comparison, #720) — **CC0-1.0**

The PySMACKS tutorial record of **Bastien Molcrette & Sonja Schmid** (University of Basel),
Zenodo **doi:10.5281/zenodo.21793247**, version 1.0.0, published 2026-08-05 under **CC0-1.0**:
smFRET data of a two-state Holliday junction (Cy3 and ATTO647N, ALEX). Only its traces file is
used. Tether does **not** commit it; the weekly `reference-data` job downloads it (manifest id
`pysmacks-tutorial-traces`).

| Source (in the Zenodo record) | Size | SHA-256 |
|---|---|---|
| `PySMACKS_tutorial_traces_dataset.json.zip` | 28,009,862 B | `2c19091c55326b1eadda42b0e99c8a8c6123f92f9ecccafae176db7fbcb3da59` |

The record states MD5 `365ef8e808ed3f1ff1a2467c8f528a35` for the zip, which the download matched.
**Accessed:** 2026-11-13. The zip holds one member, `HJ_classic_FOV1_raw_traces_traces_dataset.json`
(OpenFRET JSON, 96,022,960 B): 1,136 traces of 2,100 frames with the channels `DD`, `DA`, `AA`,
`back_DD`, `back_DA`, `back_AA`; 52 traces carry a `FRET` label, 71 a `DO` label and 26 an `AO`
label, each an `{indmin, indmax}` frame range. The record's README says the file also holds the
HMM kinetic analysis. **It does not**: no trace has the `HMM_param` entry that PySMACKS writes,
there are no FRET values, and nothing names the PySMACKS version that wrote the file.

So the PySMACKS side was made once, offline, and committed:

- `tests/fixtures/pysmacks_tutorial_reference.json` (6,438 B · plain git, **CC0-1.0**) — written
  by `scripts/make_pysmacks_reference.py` on 2026-11-13 with **PySMACKS 1.0.0b4** (MIT, PyPI;
  sdist SHA-256 `ad8d3d4a36416e493f5455291f71aff1e0d055c3a92b36f7b237c58a374e9ff1`), openfret
  0.1.3, hmmlearn 0.3.3, NumPy 2.5.4, SciPy 1.18.1 and scikit-learn 1.9.1 on CPython 3.12.13
  (Linux x86-64); the file records these versions itself. For the 52 `FRET` traces, cut to their
  labelled frames and background-subtracted by PySMACKS's `extract_labelled_traces`, it holds
  the per-frame apparent-FRET histogram (151 bins over −0.5 to 1.5; 56,442 frames, 27 outside the
  range) and the two-state ensemble HMM (`TbT_HMM_pipeline`, then `Ens_HMM`; all 52 per-trace
  fits valid): the per-frame transition matrix and the apparent E of each state. Two runs gave
  the same numbers. Maintainer decision of 2026-11-13 on #720: PySMACKS runs once and never in
  CI. The weekly job checks that the file names the downloaded zip's checksum; it cannot run
  PySMACKS again. Regenerate with:

```sh
python -m venv .venv-pysmacks
.venv-pysmacks/bin/python -m pip install "PySMACKS==1.0.0b4"
QT_QPA_PLATFORM=offscreen MPLBACKEND=Agg .venv-pysmacks/bin/python \
    scripts/make_pysmacks_reference.py --source <dir-with-the-zip>
```

A new run changes `generator.run_at`, and so the file's checksum in the manifest.

## Git-LFS gated tier (`tests/fixtures/large/`)

`smd_281mol.hdf5` (the redistributable ≥50-molecule population SMD) and its
paired `model_281mol.hdf5` (4-state consensus vbHMM) are tracked by Git-LFS via
`.gitattributes` (`tests/fixtures/large/**`). They back the M0.5/M6
idealization-parity gate and are **not** pulled by the default CI checkout, so
the required `test` matrix never depends on them (their load test is
`@pytest.mark.large` and skips on an unmaterialized LFS pointer). The
kinSoftChallenge `kinsoft_sim.hdf5` (above) is tracked the same way.

## M1 extraction-vs-Deep-LASI acceptance measurement (M1 S9 PR-C2)

The §9 M1 acceptance oracle (`tether.project.oracle`) was run on the **uncommitted**
gated UCKOPSB pair via `scripts/run_m1_oracle.py` (imported `.tmap` leg), recorded here
as the durable measurement (the movie is never committed — PRD §8 NFR-FIXTURES):

- **Source:** `Bla_UCKOPSB_T-box_35pM_tRNA_600nM_010.tif` (1700×512×512, 891,955,083 B,
  SHA-256 `c4293f00ed2ac72d0aa6c55f0c3fbb4910e928eed8f2c4c73a3087cf109e8448`) + `DeepLASI_MAP_…20250718…13-40.tmap`
  (`7db0cf80d161847e620d820060dbbf856a3dca3dc3f1e5e8b8c44f9aa124f13f`) + `DeepLASI_MAT_export_…010.mat` (`af1b5be33aa63f87378df19a4a288cd23001409b5c40473201d1e7d19fb11886`, 250 mol).
- **Measured (raw integrated intensity, 1 px match):** recall **0.204** (51/250);
  donor Pearson r median 0.988, acceptor 0.876; coord RMS of the 51 matched 0.289 px.
- **Verdict: §9 M1 acceptance NOT met.** Diagnosed to the **detection stage** (coordinate
  frames perfectly aligned; raw donor detection finds 199 spots, only 51/250 within 1 px
  of Deep-LASI). The M1 detector was validated only on the 64×64×50 single-block fixture,
  so the multi-block max-projection at full scale diverged silently. **M1 close +
  `v0.1.0` are deferred** (ADR-0020); the gated acceptance test is `xfail` until the
  detector is fixed and re-measured to the **full** §9 M1 gate — recall ≥ 0.95 @ 1 px
  **and** per-frame intensity Pearson r ≥ 0.99 **and** registration RMS ≤ 0.5 px (the
  native `.tmap` fit, also locked by `test_register`).
- **Accessed:** 2026-06-30. Re-measure all three gates with `scripts/run_m1_oracle.py`
  against the local `example-data/bla-uckopsb-tbox-video10/`.

## Tutorial movie (docs asset)

`docs/tutorial/data/tutorial_movie.tif` is not a test fixture derived from
`example-data/`. It is **first-party synthetic output** of
`scripts/make_tutorial_movie.py`, derived from no external dataset, and is the
sample movie the guided first run (`docs/tutorial.md`, issue #176) starts from. It
lives under `docs/` so the published site serves it next to the page, with no
external download host. Its licence is the repository's REUSE blanket entry,
`GPL-3.0-or-later`, with no separate annotation needed.

Shape `(24, 40, 80)` big-endian `uint16`, 157,674 B: three colocalized
donor/acceptor pairs with a known +1 px x translation between the halves, seeded
Poisson noise (`numpy.random.default_rng(176)`), two molecules with two-state FRET
changes and one whose donor and acceptor brighten together. The script's docstring
records every parameter. Regenerate, or verify the committed bytes, with:

```sh
python scripts/make_tutorial_movie.py
python scripts/make_tutorial_movie.py --check
```

`tests/test_docs_tutorial.py` runs the `--check` derivation on every OS in the
required matrix.

## Docs-site root snapshot (docs-site guard, #509)

`tests/fixtures/docs_site/gh_pages_index.html` is not derived from `example-data/`. It is the
root page of the published documentation site, copied verbatim so that
`tests/test_docs_site_guard.py` tests `scripts/check_docs_site.py` against the real bytes and not
a hand-typed stub (the real `location.replace` call is wrapped across lines). The test pins the
same digest as `ROOT_STUB_SHA256`.

| Fixture | Source | Size | SHA-256 |
|---|---|---|---|
| `tests/fixtures/docs_site/gh_pages_index.html` | `index.html` at `gh-pages` commit `e080cf6175a7b40cdc33f91d12bc28ffa4dbcc04` (the redirect page that mike 2.2.0 writes; the live site root served the same bytes on 2026-08-13) | 374 B | `36a4bad7470e9a2ae9067a0d61bc99040f4d993c9319213812640ee0169136fd` |

The file is text (`.gitattributes` `text=auto`), so its digest is taken over the LF form, as the
test does. Regenerate, or verify, with:

```sh
git fetch origin e080cf6175a7b40cdc33f91d12bc28ffa4dbcc04
git show e080cf6175a7b40cdc33f91d12bc28ffa4dbcc04:index.html > tests/fixtures/docs_site/gh_pages_index.html
```

**License:** the repository's REUSE blanket entry, `GPL-3.0-or-later`.

## MATLAB reference outputs (#700, ADR-0074)

Outputs of the MATLAB reference tools live under `tests/fixtures/reference/<tool>/<run>/`, each
directory with a `provenance.json` that states the tool commit, the MATLAB release, the input and
output SHA-256 values and the method (`scripts/reference/matlab/`). `tests/test_matlab_reference.py`
verifies every committed record. `stand-in/selftest` is not a reference: the `matlab` stand-in of
the tests (`tests/_matlab_standin.py`) made it, against a one-file repository, so that the scan
always has one record to check.

`mash-fret/easy`, `mash-fret/low-snr`, `mash-fret/dense` and `mash-fret/uneven` (#714,
ADR-0088) are four simulated two-channel videos with their truth, made by the `simulate` task of
`scripts/reference/matlab/mash_fret.py` with the parameters and seeds of
`scripts/reference/matlab/mash_fret_extraction_set.py`, on MASH-FRET v1.3.6 (`83fcadf`) and
MATLAB R2023b on the maintainer's workstation (2026-11-13). Each directory holds the video
(`<name>.sira.gz`, MASH-FRET's own format compressed with gzip), `coordinates/<name>.coord`,
one `traces_ASCII/<name>_mol<n>of<N>.txt` for each molecule, MASH-FRET's `<name>_param.log`, the
note `<name>_tether_note.txt` (the one accepted MATLAB R2023b error, ADR-0088) and
`provenance.json`. They are simulated, so they hold no measured data; they are outputs of a
GPL-3.0 program and carry the repository's licence.

`fret-cloud-scripts/sa2-traces` (#710, ADR-0105) is the output of
`FRET_cloud_contours_centroids.m` of the FRET_cloud scripts (FRET_cloud scripts, Eduardo Campos
Chavez, 2025, unpublished), run unchanged once by the `cloud` task of
`scripts/reference/matlab/fret_cloud.py` on MATLAB R2023b on the maintainer's workstation
(2026-11-15), on the 76 smfret-analysis2 trace files above (column 4 replaced by
`acceptor / (acceptor + donor)` in temporary copies). The script is pinned by its SHA-256 and is not
in the repository. The directory holds `files.csv`, `pairs.csv`, `density.h5`, `thresholds.csv`,
`centroids.csv`, `toolbox.csv` and `provenance.json`. The values derive from the GPL-3.0-only
smfret-analysis2 traces, so the outputs carry GPL-3.0-only (`REUSE.toml`, `NOTICE`, manifest ids
`fret-cloud-*`):
`tests/fixtures/reference/fret-cloud-scripts/sa2-traces/centroids.csv`,
`tests/fixtures/reference/fret-cloud-scripts/sa2-traces/density.h5`,
`tests/fixtures/reference/fret-cloud-scripts/sa2-traces/files.csv`,
`tests/fixtures/reference/fret-cloud-scripts/sa2-traces/pairs.csv`,
`tests/fixtures/reference/fret-cloud-scripts/sa2-traces/provenance.json`,
`tests/fixtures/reference/fret-cloud-scripts/sa2-traces/thresholds.csv`,
`tests/fixtures/reference/fret-cloud-scripts/sa2-traces/toolbox.csv`.

## Deep-LASI detection images (findPart comparison, #924, ADR-0143) — **CC-BY-4.0** (one file)

The inputs of the `findpart` task of `scripts/reference/matlab/deep_lasi.py`, made by
`scripts/make_deeplasi_findpart_images.py` (each value written as the shortest repr of its double,
one image row per line, so the same source gives the same bytes):

- `tests/fixtures/deep_lasi_findpart_images/public.csv` (98,472 B · plain git, SHA-256
  `2b88841dd45d06a175de8cb7cd8f8c74d6e19402be3e93aaf1e376f798136ca4`) — rows 1-128 and columns
  257-384 (1-based, MATLAB's orientation) of the first `Cumulated` image of channel 1 in
  `DNAorigami_GR_2state_7p5nt_1color.tdat` (797,424,164 B, SHA-256
  `4248894186a6353c7c642c20a73d8b33b72b7fcb7c00393a862fa243f10a0d72`), the one file of
  `Figure_2.zip` (487,933,185 B, SHA-256
  `fccd230c630272503bcf7d3dbe1c7953c10adb9a6d87ba9570d7d1153ec570ee`, MD5
  `df27b3884d2dc4ef1ba9aef9e83ead76` as Zenodo lists it) of Zenodo record 7561162 (Wanninger
  *et al.*, *Nat Commun* 14:6564, 2023, doi:10.1038/s41467-023-42272-9). `Cumulated` is the
  detection image Deep-LASI made and saved (its moving-average maximum projection); no value is
  changed. **Accessed:** 2026-11-24. **License:** CC-BY-4.0 — **not** GPL-3.0. Manifest id
  `deeplasi-findpart-public-image` (an extract of the workstation entry `deeplasi-zenodo-fig2`).
- `tests/fixtures/deep_lasi_findpart_images/synthetic.csv` (48,074 B · plain git, SHA-256
  `4b66fff82006910de371b23f9ecfd51e6a09a974e51f5b38fdc72a4228a62ab3`) — seven Gaussian spots
  (σ = 1.3 px), three of them on or next to the image edge, on a uniform background of
  amplitude 0.02 seeded with 924. Tether's own; GPL-3.0-or-later with the repository.

`tests/fixtures/reference/deep-lasi/findpart-zmw/` is the frozen output of Deep-LASI's own
`findPart` (mode 5, thresholds 0.1, 0.3 and 0.5, background mask of length 1, no refinement) on
those two images, made by the `findpart` task of `scripts/reference/matlab/deep_lasi.py` with
Deep-LASI at `d2d348c` and MATLAB R2023b Update 10 on the maintainer's workstation (2026-11-24),
with `provenance.json` as the harness record. Three files are spot positions computed from the
CC-BY-4.0 crop, so they carry **CC-BY-4.0** (`REUSE.toml`, `NOTICE`, manifest ids
`deeplasi-findpart-public-t1` to `-t3`):
`tests/fixtures/reference/deep-lasi/findpart-zmw/public_t1.csv`,
`tests/fixtures/reference/deep-lasi/findpart-zmw/public_t2.csv`,
`tests/fixtures/reference/deep-lasi/findpart-zmw/public_t3.csv`.
`synthetic_t1.csv` to `synthetic_t3.csv`, `mode4_error.txt` (the error MATLAB gave for mode 4)
and `provenance.json` carry the repository's licence. Nothing of Deep-LASI itself is in the
repository.

## RF2-ArfA data set of the tMAVEN authors (#708, ADR-0079) — **CC-BY-4.0**

External third-party data under a different license, as the kinSoftChallenge sets above: the
"RF2-ArfA smFRET data and analysis" record of **Nina Michael, Bridget Huang, Korak Kumar Ray,
Colin Kinz-Thompson and Ruben Gonzalez**, Zenodo **doi:10.5281/zenodo.17246323**, **CC-BY-4.0**.
It holds the tMAVEN SMD files and the "vb Consensus HMM" models behind [Michael2025]
(Proc. Natl. Acad. Sci. USA 122(46):e2509408122, doi:10.1073/pnas.2509408122). Both files are
annotated CC-BY-4.0 in `REUSE.toml` and attributed in `NOTICE`.

| Fixture | Archive member (below `Data/Single molecule data/`) | Member size | Member SHA-256 | Fixture size | Transformation |
|---|---|---|---|---|---|
| `tests/fixtures/rf2_core_wtprensec_model.hdf5` | `RF2_core/Steady state/HMMs/RF2_core_wtprensEC_smd_HMM.hdf5` | 499,405 B | `edeaa298604895a842c3ab7692370d555b05b2e779d7bcb8b2f81b5d01d0be7a` | 499,405 B | verbatim copy |
| `tests/fixtures/rf2_core_wtprensec_smd.hdf5` | `RF2_core/Steady state/RF2_core_wtprensEC_smd.hdf5` | 1,163,720 B | `d1025b31777317aefbf0da58c58cdc360f83fc6292f9d1b5557736c45f6683b9` | 313,247 B | windowed extract (below) |

- **Archive:** `ArfA_RF2_data.zip`, 127,792,051 B, SHA-256
  `1ae523076f89a1e28db2f2035b76ecabd3b4c24e649083158a08ca1ef975c9b8`. **Accessed:** 2026-11-12
  (downloaded from Zenodo). The record's `Data/Single molecule data/tMAVEN parameters.docx`
  (15,913 B, SHA-256 `d5df228a303c4a58be5f155ded06384ae1064f5733f7bc06a199146de5ac2e86`) gives
  the settings the checks use: bleed-through 0.035, and the 2-D histogram settings in
  `tests/_rf2_arfa_child.py`. It is not committed.
- **Build:** the files name no tMAVEN build. The SMD file is dated 2022-11-29 15:53 and the
  model 2022-11-29 16:08 (their own `date_created` and `time_made` attributes). Tether's live
  checks run the pinned tMAVEN `10f4230` (`.github/workflows/sidecar.yml`), which is a later
  build; ADR-0079 records what that difference does to the fit.
- **Windowed extract.** The SMD member is larger than the 512 KiB plain-git gate, so
  `scripts/make_rf2_arfa_fixture.py` keeps every frame inside a molecule's analysis window
  `[pre_list, post_list)` bit for bit and sets every frame outside it to `0.0`; tMAVEN and Tether
  fit and plot only the frames inside. It also replaces the authors' local path in
  `source_list`/`source_name` with the archive member name, copies every other array and
  attribute unchanged, and writes gzip level 9 with the shuffle filter. A tMAVEN fit of the
  extract equals the fit of the original file (measured 2026-11-12).

Regenerate with:

```sh
python scripts/make_rf2_arfa_fixture.py --archive /path/to/ArfA_RF2_data.zip \
    --out tests/fixtures/rf2_core_wtprensec_smd.hdf5
```

The archive and both files have entries in `tests/reference_data/manifest.toml` (ids
`rf2-arfa-archive`, `rf2-core-wtprensec-model`, `rf2-core-wtprensec-smd`; ADR-0073). The weekly
`reference-data` job downloads the archive, compares the model with its member byte for byte,
checks the SMD extract against its member as described above, and runs the import and Table 1
checks of `tests/test_rf2_arfa.py` on all 11 SMD files and 9 models.

## smfret-analysis2 test data (#709, ADR-0084) — **GPL-3.0-only**

Verbatim copies of 78 files of the `test-data/traces/` folder of
[vafabakhsh-lab/smfret-analysis2](https://github.com/vafabakhsh-lab/smfret-analysis2) at commit
`121634e9b533eb3a922fbfe9bc1e7715a9a6a6b4` (2022-05-20, the pin of `scripts/reference/matlab/pins.toml`).
**Retrieved:** 2026-11-12, `git clone` over HTTPS. **Licence:** the repository gives the GPL
version 3 text and no "or later" statement, so `GPL-3.0-only` (REUSE override). The README names
the source acquisition `20201210MRS_mCaSR_D451TAG`.

- The 76 `1 tr<N>.dat` files are the trace files: whitespace-separated columns, of which
  column 1 is time, column 2 donor and column 3 acceptor intensity. `tests/_sa2_traces.py` reads
  them; the product has no importer for them (PRD N4).
- `total_FRET.csv` and `total_XC.csv` are the outputs that this commit's `create_histogram.m`
  wrote from the 76 files with every trace included (its `skipped-traces.csv` is empty). The
  pinned commit's own scripts reproduce both, so no MATLAB run is recorded for them.
- Not copied: `test-data/ground-truth/`. Its files have no header line, a four-column
  cross-correlation and a different `raw` column; the scripts of this commit do not reproduce
  them, so they are from an older script version. The `.dat` copies of the two outputs, the
  movie (`film1.*`) and `skipped-traces.csv` are not needed.

| Fixture | Upstream path | Size | SHA-256 |
|---|---|---|---|
| `tests/fixtures/smfret_analysis2/total_FRET.csv` | `test-data/traces/total_FRET.csv` | 5,160 B | `cdffc7420060aa3db09336a9e3d8110d42e8fd8b1403f57811467070ed8a94d4` |
| `tests/fixtures/smfret_analysis2/total_XC.csv` | `test-data/traces/total_XC.csv` | 1,517 B | `81c3c616823dac1d760185d7c5441725ea57d760d0bae04e392aa810ca17fa0f` |
| `tests/fixtures/smfret_analysis2/traces/1 tr20.dat` | `test-data/traces/1 tr20.dat` | 46,075 B | `37fda8ff0e566f941dae98bcf3b48fd2fd6cef2e550dfed44a00543eca9118c0` |
| `tests/fixtures/smfret_analysis2/traces/1 tr34.dat` | `test-data/traces/1 tr34.dat` | 54,514 B | `9dad2086786b1b87dfdd2318403f8147c0e101616d5cc13d46fbb730ba749fe2` |
| `tests/fixtures/smfret_analysis2/traces/1 tr38.dat` | `test-data/traces/1 tr38.dat` | 193,612 B | `680e623c632404d2897f7c3b0471550b232c184b7ccb4e9c1a3a69dbe20b427c` |
| `tests/fixtures/smfret_analysis2/traces/1 tr40.dat` | `test-data/traces/1 tr40.dat` | 38,218 B | `50446304eab726db3998b85438e43b0cd0ad571d369050e4d9e050e28a822f4c` |
| `tests/fixtures/smfret_analysis2/traces/1 tr42.dat` | `test-data/traces/1 tr42.dat` | 26,578 B | `47ce21a389ad6ed35c5fc7c51b7eb7fdd81f50aeb149bdb043393bb274ca4757` |
| `tests/fixtures/smfret_analysis2/traces/1 tr48.dat` | `test-data/traces/1 tr48.dat` | 16,393 B | `638858170b1fb3eb2c5fb30c31b5222d30e2d880f922c035d230397ffc99032b` |
| `tests/fixtures/smfret_analysis2/traces/1 tr52.dat` | `test-data/traces/1 tr52.dat` | 39,964 B | `b80ca437020ac66531db8c3e09a711159ad3a969430113d717850423c8798736` |
| `tests/fixtures/smfret_analysis2/traces/1 tr57.dat` | `test-data/traces/1 tr57.dat` | 46,657 B | `0810019e3ed90d6c68739ee6330bb47dfe5685fe4598337ca5347d807ce15959` |
| `tests/fixtures/smfret_analysis2/traces/1 tr60.dat` | `test-data/traces/1 tr60.dat` | 72,847 B | `de4cc98ea96a7d2a34b03018f1c3a595e6dcd54a2c34ec097c166e6fc2dd8b33` |
| `tests/fixtures/smfret_analysis2/traces/1 tr61.dat` | `test-data/traces/1 tr61.dat` | 9,118 B | `be53d2540fd8aefd67c2be1a74b54cb036c38e515016dbc20e9b72861c6b34ce` |
| `tests/fixtures/smfret_analysis2/traces/1 tr67.dat` | `test-data/traces/1 tr67.dat` | 41,710 B | `fe1632ffb91c133ffcf40d1d827b58bcbd79b869ef0b462ff7fda13237735298` |
| `tests/fixtures/smfret_analysis2/traces/1 tr70.dat` | `test-data/traces/1 tr70.dat` | 40,837 B | `38c90bea853f1ab35377743771d3e866513fac91b6f32b7f95e2cca5a14be8cc` |
| `tests/fixtures/smfret_analysis2/traces/1 tr76.dat` | `test-data/traces/1 tr76.dat` | 13,192 B | `a31f9240caefd1a934dccd8456bde289153e4936b67038102afe2c185d4e1dca` |
| `tests/fixtures/smfret_analysis2/traces/1 tr77.dat` | `test-data/traces/1 tr77.dat` | 34,726 B | `a287650092d0f2fb6947330f49eab5f9ad7b1ea90ff401fe1994cc9c29bcfbcf` |
| `tests/fixtures/smfret_analysis2/traces/1 tr78.dat` | `test-data/traces/1 tr78.dat` | 34,726 B | `573ebc5e524f36c15a334320693ac92363d3428e9120eafd27ac933b7f137c53` |
| `tests/fixtures/smfret_analysis2/traces/1 tr87.dat` | `test-data/traces/1 tr87.dat` | 90,016 B | `33d11e8ed8f8b8cd59be28eaf296d6ce8928f1a4f8f294cb55e23235902cd5b9` |
| `tests/fixtures/smfret_analysis2/traces/1 tr88.dat` | `test-data/traces/1 tr88.dat` | 29,488 B | `3572329f3b2b20032bebaeb7ee8582d13c8033dd3ddeff0461ffa801c938a319` |
| `tests/fixtures/smfret_analysis2/traces/1 tr89.dat` | `test-data/traces/1 tr89.dat` | 35,308 B | `12523d67bd989f44bb18d55b34bf09646361ab37bf29fa02e45f7e20c14edff2` |
| `tests/fixtures/smfret_analysis2/traces/1 tr98.dat` | `test-data/traces/1 tr98.dat` | 111,550 B | `149af6703815ed234671a7d31a9f37ea25379289a1cd394426206522156ff754` |
| `tests/fixtures/smfret_analysis2/traces/1 tr100.dat` | `test-data/traces/1 tr100.dat` | 46,657 B | `060bb75f1bd364a789088ddbb23dd4469212978ba4a5afaf8662d7d20f0a1ee9` |
| `tests/fixtures/smfret_analysis2/traces/1 tr101.dat` | `test-data/traces/1 tr101.dat` | 48,112 B | `64fab3cc277dea4f542f627ac5f98b322ef15ee8e4d3395a62bf1d984036e116` |
| `tests/fixtures/smfret_analysis2/traces/1 tr106.dat` | `test-data/traces/1 tr106.dat` | 237,553 B | `a005d2aa227a5073aac5e55613ad981374a03527b591da538fcd537cf642744a` |
| `tests/fixtures/smfret_analysis2/traces/1 tr110.dat` | `test-data/traces/1 tr110.dat` | 54,514 B | `c1a7af43287fd087e0b6bcee16870d9006208601f80a71fb1f2e8e76ca6b20aa` |
| `tests/fixtures/smfret_analysis2/traces/1 tr114.dat` | `test-data/traces/1 tr114.dat` | 115,042 B | `c7c3b807d371d11293481647b31556f915565c15018efbea6af8d9b12cece43d` |
| `tests/fixtures/smfret_analysis2/traces/1 tr115.dat` | `test-data/traces/1 tr115.dat` | 37,054 B | `433ee6fdf595462041ab4496b9839e631990a7892813e3c7cf9bde6dca2bd03a` |
| `tests/fixtures/smfret_analysis2/traces/1 tr118.dat` | `test-data/traces/1 tr118.dat` | 116,497 B | `921a7324b1c509612ddba06a35687c0bf6a6eed59cc53c58e228882082127378` |
| `tests/fixtures/smfret_analysis2/traces/1 tr122.dat` | `test-data/traces/1 tr122.dat` | 190,120 B | `33a023566aad2a4afd3ec18fa72376875c683067bbe1b3c54520decda82377ba` |
| `tests/fixtures/smfret_analysis2/traces/1 tr123.dat` | `test-data/traces/1 tr123.dat` | 76,921 B | `3cf47f06eab66a3c299f3334f849935eacf2ba813d45bb9f6b9b9089120f7b9c` |
| `tests/fixtures/smfret_analysis2/traces/1 tr127.dat` | `test-data/traces/1 tr127.dat` | 37,054 B | `5ebecdbc9937df9d5a339180fb08e427312e3d499e9f19f484463c435b3a7a74` |
| `tests/fixtures/smfret_analysis2/traces/1 tr128.dat` | `test-data/traces/1 tr128.dat` | 78,958 B | `a8a0373d573559f68b69632dbc95681f9ee902766dd482547f467552a1ec2d4c` |
| `tests/fixtures/smfret_analysis2/traces/1 tr132.dat` | `test-data/traces/1 tr132.dat` | 28,615 B | `86e62c0ba79f0e0d9003e52471e9b2063b41d7d8841f2d05ec0dca7654924268` |
| `tests/fixtures/smfret_analysis2/traces/1 tr134.dat` | `test-data/traces/1 tr134.dat` | 63,535 B | `7620923d550deb75c59b426e1efda8156c537cd70e63932f4b54ca6f0c258cec` |
| `tests/fixtures/smfret_analysis2/traces/1 tr135.dat` | `test-data/traces/1 tr135.dat` | 109,804 B | `2672bc44959c10bc6b4b19d2e4db2a1e1649f7829a7b6956d8a5137f1e5d79c5` |
| `tests/fixtures/smfret_analysis2/traces/1 tr138.dat` | `test-data/traces/1 tr138.dat` | 103,402 B | `1fb6fe2610204d1317e41f5327fbb165bc2f470459ed2a97a43c50926963f663` |
| `tests/fixtures/smfret_analysis2/traces/1 tr140.dat` | `test-data/traces/1 tr140.dat` | 30,943 B | `2c963099ec48f566f4c825a281f34e2a89738a4c91b7537960592e53b7ead64d` |
| `tests/fixtures/smfret_analysis2/traces/1 tr145.dat` | `test-data/traces/1 tr145.dat` | 241,627 B | `37838c2667d9d1a28ab09c950cfc3d6980aebad69a07d995be4abc710d4042f6` |
| `tests/fixtures/smfret_analysis2/traces/1 tr148.dat` | `test-data/traces/1 tr148.dat` | 193,612 B | `e5934f06c7162418bad803146c724048dba62b508b212695bb78ae567e6f3dc4` |
| `tests/fixtures/smfret_analysis2/traces/1 tr151.dat` | `test-data/traces/1 tr151.dat` | 194,776 B | `751a439146b8404f72412115dafb56b5bead3fe72a4693dfd990e404b35e9053` |
| `tests/fixtures/smfret_analysis2/traces/1 tr152.dat` | `test-data/traces/1 tr152.dat` | 223,585 B | `102af41605a4faccb0399fe097a9ff709b4073b322eab826ac99a15d0a61979b` |
| `tests/fixtures/smfret_analysis2/traces/1 tr154.dat` | `test-data/traces/1 tr154.dat` | 58,006 B | `25700f63bc9c804ec8dba7a483291140b9e1f478623755298ad801c9cc32948f` |
| `tests/fixtures/smfret_analysis2/traces/1 tr155.dat` | `test-data/traces/1 tr155.dat` | 109,513 B | `9385784db988edcc640110e4a3a6827180c55b0bce08b31d2e0257f920ab43f5` |
| `tests/fixtures/smfret_analysis2/traces/1 tr162.dat` | `test-data/traces/1 tr162.dat` | 94,963 B | `7cfc1587255450283dca5ec2510e30f1aca853beade8f9ac8286329fa9fdb8f7` |
| `tests/fixtures/smfret_analysis2/traces/1 tr166.dat` | `test-data/traces/1 tr166.dat` | 39,382 B | `ce34ab51b779d2f7e65fb0d1b71294f9c822a0ba6d50c8fd76d69bcf4ddddaf2` |
| `tests/fixtures/smfret_analysis2/traces/1 tr168.dat` | `test-data/traces/1 tr168.dat` | 181,099 B | `883fa062bb017372eac5e9a17179710fa65dfc28d2e8eae1f50b7bcabdf35c05` |
| `tests/fixtures/smfret_analysis2/traces/1 tr170.dat` | `test-data/traces/1 tr170.dat` | 61,498 B | `e97ffe82a09a9d556f4af841d8c2aab4630eec33947f338e7032ed7f64033e9e` |
| `tests/fixtures/smfret_analysis2/traces/1 tr172.dat` | `test-data/traces/1 tr172.dat` | 67,318 B | `0b1773b349d2e3cdf38393a3829263169dc20966e6280574e6ebb2350182ccd6` |
| `tests/fixtures/smfret_analysis2/traces/1 tr174.dat` | `test-data/traces/1 tr174.dat` | 113,878 B | `9ec38c9ef76c50f354c0b11f1034c9dd0e0bd9a7ff0365d5e139d2bed91fc4e9` |
| `tests/fixtures/smfret_analysis2/traces/1 tr175.dat` | `test-data/traces/1 tr175.dat` | 12,319 B | `b5df8ea6a06151806b785cd7ada3ab4cfd069ccf2a499f501512e3bc9f39d132` |
| `tests/fixtures/smfret_analysis2/traces/1 tr176.dat` | `test-data/traces/1 tr176.dat` | 153,745 B | `67ba7c41a17c877bc3aeaf577b735864594e6469c97b72b6ecf7bff8b68bab4a` |
| `tests/fixtures/smfret_analysis2/traces/1 tr179.dat` | `test-data/traces/1 tr179.dat` | 25,996 B | `2f3e8a1ebf0fe12fa76df9b7525af78788237a3d59242a7be311af5fa4ed4dba` |
| `tests/fixtures/smfret_analysis2/traces/1 tr181.dat` | `test-data/traces/1 tr181.dat` | 148,798 B | `ba58f8b9929e683095e83c4981a41f0a63ef677bcfa61114fff599f594233151` |
| `tests/fixtures/smfret_analysis2/traces/1 tr184.dat` | `test-data/traces/1 tr184.dat` | 34,435 B | `a94f9996cba5e5d2c65e85b1a29d24bc5550643c622f71b64bf801fa912f2fb3` |
| `tests/fixtures/smfret_analysis2/traces/1 tr185.dat` | `test-data/traces/1 tr185.dat` | 93,508 B | `34f882434029dca1298d34052352f1c03ef336201496607683beea19006f6a07` |
| `tests/fixtures/smfret_analysis2/traces/1 tr188.dat` | `test-data/traces/1 tr188.dat` | 195,649 B | `9f2a7c14f9dba907b99eca2210be77c182ffee8088de431e21b1cb7192693ff6` |
| `tests/fixtures/smfret_analysis2/traces/1 tr190.dat` | `test-data/traces/1 tr190.dat` | 14,938 B | `9f8db4ce64b64f8176edd546e0e878cc4b19e6e319988117fbdf8429a7cc6ad0` |
| `tests/fixtures/smfret_analysis2/traces/1 tr191.dat` | `test-data/traces/1 tr191.dat` | 199,141 B | `e169ad485cd3f8b531ff3a32180ed07213edad1dec15cfced0d0cf608b3d2d44` |
| `tests/fixtures/smfret_analysis2/traces/1 tr194.dat` | `test-data/traces/1 tr194.dat` | 199,141 B | `9a7a16796d83eabfdbea6459c5ea8960dfcb0b8ea0191f2bed4ce079fa800947` |
| `tests/fixtures/smfret_analysis2/traces/1 tr195.dat` | `test-data/traces/1 tr195.dat` | 114,751 B | `4ce6759ec576d085ce69536037f4af16a1c0a476265dab49da857affb348c80f` |
| `tests/fixtures/smfret_analysis2/traces/1 tr200.dat` | `test-data/traces/1 tr200.dat` | 71,101 B | `023a4b018e597f31cfd8e1f3e169b618ed43ea62950095af74a2a523ba5c1b9f` |
| `tests/fixtures/smfret_analysis2/traces/1 tr201.dat` | `test-data/traces/1 tr201.dat` | 107,476 B | `a231fb39466cb91bc59486ff0a5bc651543a50385d264d32458c1b3482c3e042` |
| `tests/fixtures/smfret_analysis2/traces/1 tr202.dat` | `test-data/traces/1 tr202.dat` | 126,391 B | `957201a8cfcb22d1ec8c2a1409ca364dfda1c4acbccb0c2db0095f73dada7989` |
| `tests/fixtures/smfret_analysis2/traces/1 tr205.dat` | `test-data/traces/1 tr205.dat` | 190,993 B | `ca03fc1362ac40729a53ce8300396b892e12e406855421931a41c98f7954f2db` |
| `tests/fixtures/smfret_analysis2/traces/1 tr206.dat` | `test-data/traces/1 tr206.dat` | 135,703 B | `5f55a19377b37d7b114b715f0c7719db469806b88f269530c7918257971ba950` |
| `tests/fixtures/smfret_analysis2/traces/1 tr207.dat` | `test-data/traces/1 tr207.dat` | 169,168 B | `e2a36b004b6595fe763b73aae873663b04f8eadfbb43f2767c318d330dcc9eea` |
| `tests/fixtures/smfret_analysis2/traces/1 tr208.dat` | `test-data/traces/1 tr208.dat` | 220,384 B | `1c17047c84e0b541a0d74bddc84012c980727a70feae57832483fb42e3273209` |
| `tests/fixtures/smfret_analysis2/traces/1 tr209.dat` | `test-data/traces/1 tr209.dat` | 145,306 B | `cd3ba308267180c16b6bb4cc03a391ea2575a6db891073f2c8147a8519a0c50f` |
| `tests/fixtures/smfret_analysis2/traces/1 tr210.dat` | `test-data/traces/1 tr210.dat` | 204,670 B | `f8eaf9fba8e223c70f86c106acbc6a804b6775d02574f51fc976a3646b8876ca` |
| `tests/fixtures/smfret_analysis2/traces/1 tr215.dat` | `test-data/traces/1 tr215.dat` | 182,845 B | `ceedc236574f6727b22baa35270036bfbe094c7282f6299619fdd4c7f2489548` |
| `tests/fixtures/smfret_analysis2/traces/1 tr218.dat` | `test-data/traces/1 tr218.dat` | 39,382 B | `162b6fe4b7e31be30f28d39fb0e8b04cfed8914fc357f48a413b1bef5188e7bd` |
| `tests/fixtures/smfret_analysis2/traces/1 tr221.dat` | `test-data/traces/1 tr221.dat` | 161,020 B | `28e7cfcecd4fb0327378fd7e02b234bcc3266e03cf0822f3a5d9e17271230fab` |
| `tests/fixtures/smfret_analysis2/traces/1 tr228.dat` | `test-data/traces/1 tr228.dat` | 60,916 B | `9775deeb4fe0de88df5929620c7608e0682e26fc26498c74949921155bd99e7f` |
| `tests/fixtures/smfret_analysis2/traces/1 tr229.dat` | `test-data/traces/1 tr229.dat` | 145,597 B | `5b7ee35c7612f47c77b3aa31932aea28356b01b2662d608985d0e58c3f8750f3` |
| `tests/fixtures/smfret_analysis2/traces/1 tr233.dat` | `test-data/traces/1 tr233.dat` | 44,329 B | `27ff65fe654851e28d8021fe331f0140aa98af9a4f59a823e846d394ce920b69` |
| `tests/fixtures/smfret_analysis2/traces/1 tr238.dat` | `test-data/traces/1 tr238.dat` | 90,598 B | `afcc8495875b781b3ed7a6f4a8ea1dc838f067e0caec5c51ccbd344b69160b11` |
| `tests/fixtures/smfret_analysis2/traces/1 tr242.dat` | `test-data/traces/1 tr242.dat` | 105,148 B | `e484f5e197d85f09fca33c438781a767799e54e606c9ee3223f351a30a57d7a8` |
| `tests/fixtures/smfret_analysis2/traces/1 tr245.dat` | `test-data/traces/1 tr245.dat` | 239,299 B | `75f55b77fada48722bf39a3f042f26ba52e20e31b076b3078d5fb5f2a1bc250c` |

## Ha laboratory SAM/SAH riboswitch snapshots (#796, ADR-0086) — **CC-BY-4.0**

External third-party data under a different licence: the data of Liao et al., Nucleic Acids Res.
51:8957 (2023), doi:10.1093/nar/gkad633, deposited by **Ting-Wei Liao** (Ha Single-Molecule Lab)
at Zenodo **doi:10.5281/zenodo.8088172** (version 1.1, 2023-06-27) under **CC-BY-4.0**. They are
annotated CC-BY-4.0 in `REUSE.toml` (an `override` entry) and attributed in `NOTICE`.

The 56 files are verbatim copies (no transformation) of members of the record's Fig. 1 archive,
`Fig 1 Studies of ligand-free conformations.zip` (75,685,670 B, MD5
`c5929e9679142e85fa9ae3156e3440b2`, SHA-256
`a8c0e41a9c080b39048bcee22503d86bb58d99824aa82c564d08535dbf5422f3`), folder
`20200129 RNA only condition/RNA only/` (shortened to `…/RNA only/` below):

- the 53 short binary snapshots `hel1.traces` to `hel53.traces` (20 frames each, 361 to 467
  molecules; the format is in `_ha_traces.py` under `tests/`). The three long movies
  `hel54.traces` to `hel56.traces` (about 5 MB each) and every `.pks`, `.smt`, `.smt2`, `.tif`,
  `.tlog` and `.log` file of the folder are not copied;
- `frets.dat`, the laboratory's 46,950 FRET values, one on each line;
- `test3.dat`, its normalised histogram (centre and fraction; bin width 0.015, centres -0.4 to
  1.4);
- `counts2.txt`, the record that the laboratory's script wrote of its parameters (leakage 0.12,
  intensity cutoffs 100 and 1000, FRET split 0.5, green-excitation frames 1 to 10,
  red-excitation frames 11 to 20) and of its counts for each of the 56 movies.

| Fixture | Source member | Size | SHA-256 |
|---|---|---|---|
| `tests/fixtures/ha_sam_sah/hel1.traces` | `…/RNA only/hel1.traces` | 34,966 B | `0ce42e85fd2d41f0ebeeaf4f2697dc5bc573673eced6efc6d3cab12c7a479df3` |
| `tests/fixtures/ha_sam_sah/hel2.traces` | `…/RNA only/hel2.traces` | 33,766 B | `45781c2bd17808f5946a897d4c0c55464e8bf152f29be2b3e5b96eb652fde40c` |
| `tests/fixtures/ha_sam_sah/hel3.traces` | `…/RNA only/hel3.traces` | 34,246 B | `88b26c09e89f48bd86038df15cb9ace18ccf1afff6fb94a0c3edec6671317405` |
| `tests/fixtures/ha_sam_sah/hel4.traces` | `…/RNA only/hel4.traces` | 33,686 B | `a729f934994ca3842f7c62649c2b9ac3c199cfc3bfc5930422f216c66fcdb67f` |
| `tests/fixtures/ha_sam_sah/hel5.traces` | `…/RNA only/hel5.traces` | 32,726 B | `8606c9d59b608683b8806ab6dc03f736c7a5164caae46ad9000d457d3dc773cd` |
| `tests/fixtures/ha_sam_sah/hel6.traces` | `…/RNA only/hel6.traces` | 36,006 B | `869d5100552cffd2257eae0498905ed348bd7c3f6bc4fe0b335124e080ff81ab` |
| `tests/fixtures/ha_sam_sah/hel7.traces` | `…/RNA only/hel7.traces` | 34,966 B | `a6e3cc581785c30c8ac23229fb960758f8fca1e7f116b430a5f2adba888b451c` |
| `tests/fixtures/ha_sam_sah/hel8.traces` | `…/RNA only/hel8.traces` | 35,126 B | `2a0ad48e35e84f88f5422b3961a2e8bc2e4935a68a417ed475cc7d59e87bcecb` |
| `tests/fixtures/ha_sam_sah/hel9.traces` | `…/RNA only/hel9.traces` | 35,366 B | `a3959c95e0099d5af7a3c4c6e9598b279c64ea6ded2e743d8e7ec21de52b8305` |
| `tests/fixtures/ha_sam_sah/hel10.traces` | `…/RNA only/hel10.traces` | 34,966 B | `3cf678464d671693ee9f788ba8cceaeebefffc5be2aeeee80e9a77171ae720c7` |
| `tests/fixtures/ha_sam_sah/hel11.traces` | `…/RNA only/hel11.traces` | 33,846 B | `11a31ece602904eb5874d5606eb3d7de8c54b87079d31398fe8d93bbf02b8263` |
| `tests/fixtures/ha_sam_sah/hel12.traces` | `…/RNA only/hel12.traces` | 34,646 B | `9e210a4e169bf7bd7d3a5d89234002e9146ca624e5b0e49076f035499c4dc87c` |
| `tests/fixtures/ha_sam_sah/hel13.traces` | `…/RNA only/hel13.traces` | 33,286 B | `e921c3579fd76fc687ea1ddda5208e3895d96f002d243b836ff60babdef57cda` |
| `tests/fixtures/ha_sam_sah/hel14.traces` | `…/RNA only/hel14.traces` | 36,006 B | `f003b0c477b084d8160b8eb4b29a3d32ec8d9c6030099413661f4c056a37fccf` |
| `tests/fixtures/ha_sam_sah/hel15.traces` | `…/RNA only/hel15.traces` | 35,046 B | `2a200eb4896fb261f9b9d2431d8aec81e5869c1a4e5b454ac5227c6c6ea389d9` |
| `tests/fixtures/ha_sam_sah/hel16.traces` | `…/RNA only/hel16.traces` | 35,446 B | `ed0232e600c23d80057184e3b3d7b6cb3183329cd43d8423123bbb94a5947781` |
| `tests/fixtures/ha_sam_sah/hel17.traces` | `…/RNA only/hel17.traces` | 34,406 B | `6845b97e09bea414e2811203855f509366fc65dcf3a83a42ebbe9f3f4e81df5c` |
| `tests/fixtures/ha_sam_sah/hel18.traces` | `…/RNA only/hel18.traces` | 34,966 B | `f8092792877fa0f2b251973402244e7ca61d74b72a0e07b291006cb30fdcb90f` |
| `tests/fixtures/ha_sam_sah/hel19.traces` | `…/RNA only/hel19.traces` | 33,126 B | `321dd25dcb0337fa92eee0245bd4f53c17995a7afceb97eb7c11eda289b3334c` |
| `tests/fixtures/ha_sam_sah/hel20.traces` | `…/RNA only/hel20.traces` | 34,726 B | `09ec0505e50543452ece639734502babd9f6e4b7ee65f3c9e2f02128befc444d` |
| `tests/fixtures/ha_sam_sah/hel21.traces` | `…/RNA only/hel21.traces` | 32,966 B | `06be429d05dd97a6c54118161939d48488b0901ee927e88e8d6b5096c94be51b` |
| `tests/fixtures/ha_sam_sah/hel22.traces` | `…/RNA only/hel22.traces` | 34,646 B | `2b8221c6fc94d4b0518f46a25d5b9d6a87f3c10ffa917140e7d64365684eb6a8` |
| `tests/fixtures/ha_sam_sah/hel23.traces` | `…/RNA only/hel23.traces` | 36,086 B | `798ff04f5be85f6de625d58f5c878a4f6036cdadfdad97368ea2526fcd930d53` |
| `tests/fixtures/ha_sam_sah/hel24.traces` | `…/RNA only/hel24.traces` | 33,766 B | `dad5d8eca2dab5887310c27336040ec214947e311187bb5d04c86c6f61f41249` |
| `tests/fixtures/ha_sam_sah/hel25.traces` | `…/RNA only/hel25.traces` | 32,806 B | `04c62648fed6eaa8a8d961c8245bc29ac9f0af2dabfb9969251a9d5379b2deeb` |
| `tests/fixtures/ha_sam_sah/hel26.traces` | `…/RNA only/hel26.traces` | 36,566 B | `33b6fb375fbc8a8c64afdd6ff4825c0a2c38071ab2cb7daec7260fcc8e2c33c0` |
| `tests/fixtures/ha_sam_sah/hel27.traces` | `…/RNA only/hel27.traces` | 33,926 B | `1f5015e1c464cd2f5903f1e9195665c8b14f2360a619aa6d31e2b31ccb1cec09` |
| `tests/fixtures/ha_sam_sah/hel28.traces` | `…/RNA only/hel28.traces` | 34,326 B | `fd9634fb0ca447d30b2c0c6bd072102548ba550b28da765a743e96b4cc8f3d2d` |
| `tests/fixtures/ha_sam_sah/hel29.traces` | `…/RNA only/hel29.traces` | 33,686 B | `a6409f7db0f061150df44f4488805a5feb3ec47830ea7209d86c7710ecbff16f` |
| `tests/fixtures/ha_sam_sah/hel30.traces` | `…/RNA only/hel30.traces` | 34,486 B | `72c7d95e018052d920d0861ae1b8262fc6760cb990eccba42a9dc839c16d8f09` |
| `tests/fixtures/ha_sam_sah/hel31.traces` | `…/RNA only/hel31.traces` | 28,886 B | `ec49f2f6b2d31046e3f7913436c3eee46a7d00effa19fa53015b6c1bf900e3ea` |
| `tests/fixtures/ha_sam_sah/hel32.traces` | `…/RNA only/hel32.traces` | 33,686 B | `905cdfcec85539567a0f937ecd673664170fee067f79890bed3af29f333f0691` |
| `tests/fixtures/ha_sam_sah/hel33.traces` | `…/RNA only/hel33.traces` | 31,926 B | `b00c7151d865da1444365539b03cadc9e9f869f7a5386fa179d9e16592d8d599` |
| `tests/fixtures/ha_sam_sah/hel34.traces` | `…/RNA only/hel34.traces` | 32,486 B | `0b2550cb78b1f1f5eb02dec4a9239921ce0e6a443d128dd0b5f2821863a6eb71` |
| `tests/fixtures/ha_sam_sah/hel35.traces` | `…/RNA only/hel35.traces` | 34,006 B | `cd3a052fb327d35ca77afbd905b56a61ab091c092cf26d6119a82e5f11021b03` |
| `tests/fixtures/ha_sam_sah/hel36.traces` | `…/RNA only/hel36.traces` | 33,046 B | `23f75459d20974df6d07474cab57c875c55873593cda71459c5bf39fa917cadd` |
| `tests/fixtures/ha_sam_sah/hel37.traces` | `…/RNA only/hel37.traces` | 37,366 B | `5fec7b056eafdf917d9acb19e47f5497074ca17578b82fce1185ce4a69a42634` |
| `tests/fixtures/ha_sam_sah/hel38.traces` | `…/RNA only/hel38.traces` | 34,406 B | `1d01c8d3e365a2189b725dbd2603951b54a0323541e047ec9e1f53b7acc62334` |
| `tests/fixtures/ha_sam_sah/hel39.traces` | `…/RNA only/hel39.traces` | 36,166 B | `1c45ed2deec8341d7eb7d6fdfe40af88ea3383dd03bd70cf0b018f15ea44a8cf` |
| `tests/fixtures/ha_sam_sah/hel40.traces` | `…/RNA only/hel40.traces` | 34,966 B | `cf7f51cda154aa0608c5643b370579d8f4cfce7d26389823bf6d756ca02d902e` |
| `tests/fixtures/ha_sam_sah/hel41.traces` | `…/RNA only/hel41.traces` | 36,486 B | `c721253ab239199387a24ee0e47998bdc7a117fa16bbf25522dd6b1b119dc757` |
| `tests/fixtures/ha_sam_sah/hel42.traces` | `…/RNA only/hel42.traces` | 32,886 B | `5f03d8a0c8b7253211afaff969557cc0a88f7d93720f587912187792862dfced` |
| `tests/fixtures/ha_sam_sah/hel43.traces` | `…/RNA only/hel43.traces` | 33,446 B | `fce90bd1f66d67a00040ae9031c2214866af83d91cc7874cf8cca94ba6f97044` |
| `tests/fixtures/ha_sam_sah/hel44.traces` | `…/RNA only/hel44.traces` | 33,686 B | `35a0c27a31625917b450f5c04f45788972858f278820036cccbb3e1dc22e2d56` |
| `tests/fixtures/ha_sam_sah/hel45.traces` | `…/RNA only/hel45.traces` | 35,366 B | `a3c1ea1f76b7640d627e00bc12deb4def90389b3218fb577169529a9ca8e257c` |
| `tests/fixtures/ha_sam_sah/hel46.traces` | `…/RNA only/hel46.traces` | 32,326 B | `e9f35208ccd871ab32c1cefbe0c413c97a76420939e57ab348526c220dd9ed2c` |
| `tests/fixtures/ha_sam_sah/hel47.traces` | `…/RNA only/hel47.traces` | 33,606 B | `6b6442c80f860455ab622b51ae0678babab7350187e84d66d195cef26a316e1d` |
| `tests/fixtures/ha_sam_sah/hel48.traces` | `…/RNA only/hel48.traces` | 34,246 B | `c9f291f3a344be104b3709efac1cbce6635834e33917bafb0225279d50c87cc5` |
| `tests/fixtures/ha_sam_sah/hel49.traces` | `…/RNA only/hel49.traces` | 33,206 B | `1ffc607c41f6609a97db6423399862e9fadf0b337536f9075a4a84c3050d9622` |
| `tests/fixtures/ha_sam_sah/hel50.traces` | `…/RNA only/hel50.traces` | 34,246 B | `5cb01df666816b24f796cd5ea21f3cf1be4ce2be6b3b8d52784dbe8200737385` |
| `tests/fixtures/ha_sam_sah/hel51.traces` | `…/RNA only/hel51.traces` | 33,206 B | `97848ddd5ec85127f86b1f14241adcf56c5e0555d6de63bb69761479e9c0ae92` |
| `tests/fixtures/ha_sam_sah/hel52.traces` | `…/RNA only/hel52.traces` | 33,846 B | `bfb791f196702be6b1118d8437167d70554c50133c07297d324b04f5db090743` |
| `tests/fixtures/ha_sam_sah/hel53.traces` | `…/RNA only/hel53.traces` | 33,526 B | `e5aa2f59582d0fbdd3e7ffe32cb8dbe4a434570528846cc6b62688e05f2349ca` |
| `tests/fixtures/ha_sam_sah/frets.dat` | `…/RNA only/frets.dat` | 845,100 B | `a21913a8517488a8d08eaa1e62bd015df8e543457960ed185fe35463957c2ccb` |
| `tests/fixtures/ha_sam_sah/test3.dat` | `…/RNA only/test3.dat` | 4,114 B | `3c24f94f3064f12be130571a25038ff6bd1398c20b86508633384b7df0bd1a65` |
| `tests/fixtures/ha_sam_sah/counts2.txt` | `…/RNA only/counts2.txt` | 11,219 B | `f837ccac4a18bd2555adf7c3e85cf993c64395b2f7433a978ca7d84d5486f08a` |

**Accessed:** 2026-11-13 (downloaded from Zenodo; MD5 and SHA-256 of the archive checked).
**License:** CC-BY-4.0 (Liao, Ha Single-Molecule Lab) — **not** GPL-3.0. Regenerate by
downloading the archive and copying the members above; every file has an entry in
`tests/reference_data/manifest.toml` (ids `ha-sam-sah-fig1` for the archive and
`ha-sam-sah-hel1` to `ha-sam-sah-hel53`, `ha-sam-sah-frets`, `ha-sam-sah-test3`,
`ha-sam-sah-counts2`), and the weekly `reference-data` job compares each copy with its member.

## MASH-FRET project extract (#711, ADR-0087) — **CC-BY-4.0**

External third-party data under a different licence: the smFRET data of the group IIB intron study
of **Zelger-Paulus, Hadzic, Lindner, Börner, Steffen, Fazliji, Johannsen & Sigel**, deposited at
Zenodo **doi:10.5281/zenodo.24104528** (published 2026-11-10) under **CC-BY-4.0**. The record's
`02_smFRET.zip` holds nine MASH-FRET project files (`.mash`). The extract is annotated CC-BY-4.0
in `REUSE.toml` (an `override` entry) and attributed in `NOTICE`.

- `tests/fixtures/mashfret_ed135e_30mm_extract.mat` (498,472 B · plain git) — made by
  `scripts/make_mashfret_fixture.py` from `02_smFRET/eD135e_encapsulated_30mMMg_25C.mash`
  (4,872,042 B, SHA-256 `ee448ffddad370d0ae1530a838aeca66b380d3e0f35e677d368d98583f17be42`,
  written by MASH-FRET "1.1.2 (prev. commit: 1a1f465)"). It keeps the first 18 of the 119
  molecules with every frame and both lasers: their background-corrected, cross-talk-corrected and
  denoised intensities, `FRET_DTA`, `bool_intensities` and `prmTT`, and the project fields
  `MASH_version`, `nb_channel`, `nb_excitations`, `excitations`, `chanExc`, `labels`, `FRET` and
  `fix`, all unchanged. It leaves out the raw intensities and every path and free-text field
  (`proj_file`, `exp_parameters`). The 116-byte MATLAB header text is fixed, so the same source
  gives the same bytes. `tests/test_mashfret_reference.py` reads it through `tests/_mashfret.py`.
- `tests/fixtures/mashfret_ed135e_30mm_path_a.mat` (204,676 B · plain git, #712) — made by the
  same script from the same project file. It keeps the 17 molecules with tag 12, "Path A 0.2 +-
  0.3": their denoised intensities, `FRET_DTA`, `bool_intensities`, `coord_incl`, `molTag` and
  `prmTT`; row 13 (that tag) of the Histogram-analysis results `prmThm` and of the
  Transition-analysis results `prmTDP`, with every other row an empty cell; and the project fields
  above plus `frame_rate` and `molTagNames`, all unchanged. `tests/test_mashfret_analysis.py` and
  `tests/test_mashfret_analysis_sidecar.py` read it. Its `prmThm` row also holds MASH-FRET's
  BOBA-FRET bootstrap of the tag (#713, ADR-0108): the settings `thm_start` (100 samples of 17
  molecules, weighted) and, in `thm_res{2,2}` and `thm_res{2,3}`, each sample's Gaussian fit and
  histogram. These stored values, made by MASH-FRET at commit `1a1f465` when its authors saved the
  project, are the reference of `tests/test_mashfret_bootstrap.py`; no MATLAB run made them.

| Source (in the Zenodo record) | Size | SHA-256 |
|---|---|---|
| `02_smFRET.zip` | 236,278,098 B | `0a30d78ab7c67a3bc716afc760fa5f5b7bf54bc60cce5bde8ccac5a41c4605c7` |

The record also gives MD5 `48096e03a7fbef53614f7148da328281` for the archive, which the download
matched. **Accessed:** 2026-11-13 (downloaded from Zenodo). **License:** CC-BY-4.0 — **not**
GPL-3.0. Regenerate with:

```sh
python scripts/make_mashfret_fixture.py <path>/02_smFRET.zip
```

The three files have entries in `tests/reference_data/manifest.toml` (ids
`mashfret-group-iib-intron-archive`, `mashfret-ed135e-30mm-extract`, `mashfret-ed135e-30mm-path-a`;
ADR-0073). The archive is
larger than the 200 MB download limit, so it is a `workstation` entry: the weekly workstation run
reads it from `$TETHER_PRIVATE_DATA`, verifies the checksum above, makes both extracts again and
compares them byte for byte with the committed files.

## MASH-FRET test project with a non-zero leakage coefficient (#870) — **GPL-3.0-only**

External third-party data under a different licence: the test project
`MASH-FRET/source/routines/bar-menu/assets/2chan2exc.mash` of the MASH-FRET repository,
[RNA-FRETools/MASH-FRET](https://github.com/RNA-FRETools/MASH-FRET), at commit
`b577928ecf2bd9040dda6f66ad0035567785e5e1` (2021-11-24, the commit that added it; the file is
unchanged up to `2877992d`, the head on 2026-11-15). The same bytes are also
`routines/mod_transition_analysis/assets/2chan2exc.mash`. MASH-FRET "1.3.2 (prev. commit:
3471fdf3)" wrote it: 30 molecules of 2000 frames, two channels ("don", "acc") and two lasers,
with a bleedthrough coefficient `TP.fix{4}{1}(1,1)` = 0.0775344654974015 and a direct-excitation
coefficient `TP.fix{4}{2}(1,2)` = 0.0175978433518244. These are MASH-FRET test data, not a
published measurement. The repository gives the GPL version 3 text and no "or later" statement,
so the extract is annotated GPL-3.0-only in `REUSE.toml` (an `override` entry) and attributed in
`NOTICE`.

- `tests/fixtures/mashfret_2chan2exc_leakage_extract.mat` (277,650 B · plain git) — made by
  `scripts/make_mashfret_leakage_fixture.py` from the project file. It keeps the first 10 of the
  30 molecules with every frame and both lasers: their `intensities_bgCorr` and
  `intensities_crossCorr`, and the project fields `MASH_version`, `nb_channel`, `nb_excitations`,
  `excitations`, `chanExc`, `labels`, `FRET` and `TP.fix`, all unchanged. It leaves out the raw
  intensities and every other field, among them the paths `proj_file` and `folderRoot`. The
  116-byte MATLAB header text is fixed, so the same source gives the same bytes.
  `tests/test_mashfret_reference.py` reads it through `tests/_mashfret.py`.

| Source | Size | SHA-256 |
|---|---|---|
| `2chan2exc.mash` at `b577928` | 2,008,685 B | `adac4b599652fb264caae52613eb81bb66cc40915ea137d648931ccacfa913c6` |

**Accessed:** 2026-11-15 (git clone of the repository over HTTPS). **License:** GPL-3.0-only.
Regenerate with:

```sh
python scripts/make_mashfret_leakage_fixture.py <path>/2chan2exc.mash
```

Both files have entries in `tests/reference_data/manifest.toml` (ids `mashfret-2chan2exc-project`,
a `download` entry, and `mashfret-2chan2exc-leakage-extract`; ADR-0073). The weekly
`reference-data` job downloads the project, verifies the checksum above, makes the extract again
and compares it byte for byte with the committed file.

## Weninger laboratory hairpin movie (second `.traces` variant, #798) — **CC0-1.0**

External third-party data under a different licence: the data of Xu *et al.*, J. Mol. Biol.
435(10):168086 (2023), doi:10.1016/j.jmb.2023.168086, deposited by **Keith Weninger** and
co-authors at Dryad **doi:10.5061/dryad.ht76hdrkc** and copied to Zenodo
**doi:10.5281/zenodo.7853531** (published 2023-04-21) under **CC0-1.0**. It is annotated CC0-1.0
in `REUSE.toml` (an `override` entry) and named in `NOTICE`.

The record's one archive, `10072022_All_hairpin_traces.zip` (891,884,203 B, MD5
`445a12cafcc4bf6f2a0ddf36516997c5` as the record states, SHA-256
`f42a3b23f4912fa7e25fdf8904f6d4fba264d47bbec2ea23d2ed7f6f37189044`), holds 2,499 `.traces`
movies at 10, 15 and 50 ms and the laboratory's MATLAB reader,
`MATLAB_code_for_opening_dot_traces_files.pdf` (306,717 B, SHA-256
`357e3e0d193b647bb4b257b636e837d078a36517952dd43f80a95d81c06efd84`; not committed). The archive
is larger than the download tier allows, so its manifest entry is a `workstation` record (path
`zenodo-7853531/10072022_All_hairpin_traces.zip` below the data folder; no workstation check
reads it yet), and the one committed movie was read from it with HTTP range requests (no
transformation):

| Fixture | Source member | Size | SHA-256 |
|---|---|---|---|
| `tests/fixtures/weninger_hairpin/cascade110.traces` | `10072022 All hairpin traces/15msec/(CTG)14/20200125/cascade110.traces` | 47,094 B | `504226b25a5ff895a361b4739c2f55f4163ae00dfc0219f9b868a4be84d11513` |

The movie has 872 frames and 13 molecules (the header says 26 channels; each frame holds one more
value, the frame index). The second movie that #798 names, `10msec/(CAG)14/20220114/Evo31.traces`
(1,146,478 B, SHA-256 `f1ae4ed5abdb5041042090bf9b4f01e3cf7b96bc54516c46dc9100edb862f8cd`, also
checked), is **not** committed: it is larger than the 1,000,000 B limit of the git tier.

**Accessed:** 2026-11-14 (members read from Zenodo by range requests; both SHA-256 values equal
those of the survey of #721; the whole archive downloaded once to compute its SHA-256 and check
its MD5). **License:** CC0-1.0 — **not** GPL-3.0. Regenerate by copying the member above out of
the archive; manifest ids `weninger-hairpin-traces` (the archive) and
`weninger-hairpin-cascade110`. The weekly `reference-data` job does not download the archive.

## CZI movies for the CZI adapter (#903, ADR-0144)

Tether writes no CZI, and the ZISRAW specification permits no third-party writer, so the CZI
test files were written by **ZEISS libCZI**, through its Python binding **pylibCZIrw 6.1.0**
(LGPL-3.0; not in any Tether lock), with `scripts/make_czi_fixtures.py`. Their pixels are
synthetic and seeded, so they are Tether's own work: **License:** `GPL-3.0-or-later` (REUSE
blanket). A second run writes the same pixels but not the same bytes (libCZI writes a new file
GUID each time).

| Fixture | What it is | Size | SHA-256 |
|---|---|---|---|
| `tests/fixtures/czi/movie_zstd_64x64x64.czi` | 64 frames of 64 x 64 Gray16, `zstd1` (Zstd with the byte shuffle), the frames of seed 901 of the adapter conformance module; pixel size 0.16 um, channel `Cy3` | 489,568 B | `d0332f0e7468f29df05b87feff7203b6fd42007021c62203d4332ca70b1a31ed` |
| `tests/fixtures/czi/movie_raw_16x16x4.czi` | 4 uncompressed frames of 16 x 16 Gray16 (seed 903); pixel size 0.1 um, channel `Cy5` | 5,984 B | `649eac21954d00a1d3f9752f8ead8e6f72a1fe196bd1a898613f434eb4afd651` |
| `tests/fixtures/czi/two_channels.czi` | refusal: C = 2 | 3,104 B | `4f07756edf0a2551933b7579ce261a6e62293c7a530903e235d7ba378ec28120` |
| `tests/fixtures/czi/two_scenes.czi` | refusal: two scenes | 3,040 B | `9b286a2e3ba9723646f385fa32cb71fd8812c8e165fbb76cadfd491dfd502b01` |
| `tests/fixtures/czi/z_stack.czi` | refusal: Z = 2 | 3,040 B | `8a4fcf8f7165f2913b78404864371bb3a8c590dc829fa9abfea2707553939f26` |
| `tests/fixtures/czi/two_tiles.czi` | refusal: one frame in two mosaic tiles | 3,040 B | `85575afd053660a26ac2bc42281a6106d8eeb8c004301d668a40e470bcf3dac1` |
| `tests/fixtures/czi/rgb.czi` | refusal: Bgr24 pixels | 3,168 B | `20af768a446dfa61c2b7168fcaf99ccca181a875d4ae266641a57c7ecf83e111` |
| `tests/fixtures/czi/gap_in_time.czi` | refusal: frames T = 0 and T = 2, no T = 1 | 3,040 B | `89621cab03c988a64147b343dfe0aaf4e231ce83591bf2110c1268618c3afba6` |

### ZEN test movie of ZEISS (reference export) — **CC-BY-4.0**

External third-party data under a different licence: **Rhode S**, *CZI (Carl Zeiss Image)
dataset with artificial test camera images with various dimension for testing libraries
reading*, Zenodo **doi:10.5281/zenodo.7015307** (published 2022-08-22), **CC-BY-4.0**: files
written by ZEN with a simulated microscope and a test camera. It is annotated CC-BY-4.0 in
`REUSE.toml` (an `override` entry) and named in `NOTICE`.

The movie `T=2_CH=1.czi` (1,566,976 B, MD5 `149841db10463f836a9a148937a050c7` as the record
states, SHA-256 `3a182cd9818fa9d8543ffee717226177ca2df3f9ff91e4d4c3175a613876e0ef`; manifest id
`zeiss-czi-t2-ch1`, tier `download`) is larger than the git tier allows and is not committed.
Its two uncompressed 256 x 256 Gray16 frames were read with **pylibCZIrw 6.1.0** (ZEISS libCZI,
`CziReader.read` of each plane `T = 0, 1`, `C = 0`, `Z = 0`, default region) and saved with
**tifffile 2026.6.1** as an uncompressed little-endian TYX TIFF
(`scripts/make_czi_fixtures.py --reference T=2_CH=1.czi`; manifest id
`zeiss-czi-t2-ch1-reference`):

| Fixture | Source | Size | SHA-256 |
|---|---|---|---|
| `tests/fixtures/czi/zeiss_t2_ch1_reference.tif` | the two frames of `T=2_CH=1.czi` | 262,518 B | `e06060e4b4141531445545c5f077c0f11579289d74285e9bf9c8025b8be57f68` |

The two-channel movie `T=3_CH=2.czi` of the same record (2,110,368 B, MD5
`19173922f52cbe67e3ce740a2c66a237`, SHA-256
`abcaaaa3e44440e463383cb697e11ac180df510f4dd0d81a30feaaf6f2895a67`; manifest id
`zeiss-czi-t3-ch2`) is the public refusal case. The weekly `reference-data` job downloads both
movies. **Accessed:** 2026-11-24. **License:** CC-BY-4.0 — **not** GPL-3.0.

## Public ND2 files (#902, ADR-0148) — **CC-BY-4.0**

External third-party data under a different licence, two verbatim copies (no transformation) of
public Zenodo files, annotated CC-BY-4.0 in `REUSE.toml` and named in `NOTICE`. They are the test
files of Tether's own ND2 reader (`tether.io.nd2`); the maintainer's card D2 (option B, 2026-11-14)
asks for a public file with a licence that permits the copy.

| Fixture | Record | Size | SHA-256 | Content |
|---|---|---|---|---|
| `tests/fixtures/nd2/221012-Exp-1-A1-1-BF.nd2` | Bakker H., "Glyco-PAINT reference", Zenodo **doi:10.5281/zenodo.17487086** (2025-10-30, Leiden University) | 708,608 B | `b940f0363b99c986bb2ccd4b563c518d5d963ea264b52b75336301a5113b522d` | ND2 version 3.0, one frame of 512 × 512 `uint16` from a single-molecule PAINT microscope, 0.160325 µm per pixel |
| `tests/fixtures/nd2/ZC.nd2` | Chiaruttini N., "nd2 files documenting Bio-Formats PR https://github.com/ome/bioformats/pull/4511", Zenodo **doi:10.5281/zenodo.24363428** (2026-11-19, EPFL) | 495,616 B | `bb8e4581c0e38e4a8a793eed3a223ee0a7df5db933e9d3dc41aea268ea6324ae` | ND2 version 3.0, 2 Z planes × 2 channels (Cy5, Cy3) of 32 × 32 `uint16`; the reader must refuse it |

The records' MD5 values (`62bbc09fe7e6638e3cf04d960a51b59f`, `108e4f8dc7a6591dfdd99edcac0a64da`)
match the downloads. **Accessed:** 2026-11-24, from
`https://zenodo.org/records/<record>/files/<name>?download=1`. Manifest ids
`nd2-glyco-paint-bf-frame` and `nd2-bioformats-pr4511-zc`.

**The pixel reference.** The frame of the first file was exported to TIFF by Bio-Formats
`bfconvert` **7.3.1** (build `41e12f630ad7349caa0293cba23948c17d22732b`, 11 July 2024; the
`bioformats_package.jar` of the python-bioformats 4.1.0 wheel, jar SHA-256
`289af1d5c9b34766fccea1fc7deb072b2e8ce445b6fe9a5677bce2e95bdc8cc9`) with
`java -cp bioformats_package.jar loci.formats.tools.ImageConverter -nogroup -overwrite
221012-Exp-1-A1-1-BF.nd2 bf_reference.tif`. The TIFF (528,690 B, SHA-256
`17c22d24b0d1bc2f9f95bd8fb34912faacf88e8038c9fcb7c214823a6ff85cea`) is not committed; the
SHA-256 of its pixels as C-order little-endian `uint16` bytes,
`2806dc93e8f93c847eb8ff2ff67af8c388a416d8ed6f3ee0c31306982bccf143`, is in
`tests/fixtures/nd2/reference.json`, with the metadata values. `nd2.imread` of the `nd2` package
0.12.0 (PyPI, BSD-3-Clause) gives the same pixel digest, the same pixel size and the same channel
name; Bio-Formats reports the same `PhysicalSizeX`/`PhysicalSizeY` and channel name.

**The synthetic files.** A time series, a frame time and each refused variant come from
`tests/_nd2_synth.py`, because neither public file is a time series. On 2026-11-24 the `nd2`
package 0.12.0 read a 64-frame `uint16`, a 5-frame row-padded `uint16` and a 4-frame `float32`
file of that writer to the written frames, frame times, pixel size and channel name, and
Bio-Formats 7.3.1 exported the unpadded two to the written frames. For the padded file the two
readers disagree (Bio-Formats reads the padding as pixels), which is why the reader refuses padded
rows.

## Andor Solis SIF files for the SIF adapter (#904, ADR-0150)

Tether reads SIF with its own reader (`src/tether/io/sif.py`), so each check below compares it
with files that **Andor Solis** wrote and with an independent reader, **sif_parser 0.3.6**
(BSD-3-Clause, PyPI; not in any Tether lock), installed in a scratch environment with numpy
2.5.5 and tifffile 2026.11.16. sif_parser returns the stored row order (bottom row first); every
reference below reverses the rows, as Tether and Solis's own TIFF export do.

### ZnO-PVA spectra of Chukova O — **CC-BY-4.0**

External third-party data under a different licence: **Chukova O**, *Data on Luminescence
properties of ZnO-PVA nanoparticles*, Zenodo **doi:10.5281/zenodo.18293266** (published
2026-01-18), **CC-BY-4.0**: spectra that Solis wrote from an Andor DU920P camera (format version
65567, one 1 x 1024 frame each, full vertical binning), with the ASCII export that Solis made of
each. It is annotated CC-BY-4.0 in `REUSE.toml` (an `override` entry) and named in `NOTICE`.

| Fixture | What it is | Size | MD5 (as the record states) | SHA-256 |
|---|---|---|---|---|
| `tests/fixtures/sif/ZP2270-1.sif` | a spectrum of data type `Counts`, unchanged | 8,514 B | `904b370c1b60bc11be559fc85841e781` | `1120e508c7f4f7b2d9c384b9010c1762c35b713fcf3a046712caddb0729fd28b` |
| `tests/fixtures/sif/ZP2270-1.asc` | Solis's ASCII export of it (wavelength and counts, tab-separated, decimal comma), unchanged | 17,281 B | `7e97e21d25b224f20c0e26925572345a` | `78bbf9c699762f6945db12ad0ed13e2a60ca077498d2f65dbbee2d97788a3d48` |
| `tests/fixtures/sif/ZP1-1.sif` | a spectrum of data type `Counts (Bg Corrected)` with a background block, unchanged: the refusal case | 16,894 B | `4222a3e5b4e8d3741ece7ac737c3ab79` | `58feb756603df669a872819799d01b034d8e492686cc57acdc1031898d204638` |
| `tests/fixtures/sif/ZP2270-1_reference.tif` | the frame of `ZP2270-1.sif` as sif_parser 0.3.6 reads it, saved by tifffile 2026.11.16 as an uncompressed `float32` TIFF (`python scripts/make_sif_reference.py ZP2270-1.sif ZP2270-1_reference.tif`) | 4,368 B | — | `fddcd1dab834f90cfcf8001bfb5ed5f95711211b6e4bbc0a3c9b183f987b8aca` |

On 2026-11-24 all 106 SIF files of this record and of its companion record
(doi:10.5281/zenodo.24287163, same author and licence) were read: the 9 of data type `Counts`
equal sif_parser 0.3.6 bit for bit, the 97 of data type `Counts (Bg Corrected)` are refused, and
all 90 that have a Solis ASCII export equal it value for value (sif_parser). **Accessed:**
2026-11-24. **License:** CC-BY-4.0 — **not** GPL-3.0.

### Andor Zyla image of Wu Y — **CC0-1.0**

**Wu Y**, *Data from: Magnesium efflux from Drosophila Kenyon Cells is critical for normal and
diet-enhanced long-term memory*, Dryad **doi:10.5061/dryad.80gb5mkpx**, mirrored on Zenodo
record 4904806 (published 2021-06-08), **CC0-1.0**. Two of its files are `download` entries of
the manifest, so the weekly `reference-data` job reads them; neither is committed:

| Manifest id | File | Size | MD5 (as the record states) | SHA-256 |
|---|---|---|---|---|
| `wu-magfret-c739-sif` | `c739xMagFRET_1.sif`: one 2048 x 2048 frame of an Andor Zyla 4.2P, format version 65567, data type `Counts` | 16,781,286 B | `ac3039b7e6dd28f56e75e69c59f387fd` | `7022eff33764fcf5e954025d1f932ff91a59d62fd52b35815e761f1d21cb01e2` |
| `wu-magfret-c739-solis-tiff` | `c739xMagFRET_1.tif`: the 8-bit TIFF that Solis exported from it (software tag `Andor Technology`, description `Andor SOLIS`) | 4,213,274 B | `43937be9f462e7b105329092ab6e7af9` | `807cd682ea532dcb135b77a046721b1489f60b2a99b62814e49db4681e4b94e9` |

The pixel SHA-256 of the frame as sif_parser 0.3.6 reads it (rows reversed, C-order
little-endian `float32`), `e7819391c89d539458d3d9690c08a2b0baad8771b3a612880bc407c7a1922b9d`, is in
`tests/fixtures/sif/reference.json` (`python scripts/make_sif_reference.py c739xMagFRET_1.sif
--digest`). The Solis TIFF is a linear 8-bit scale of the counts: after a least-squares fit, the
frame in Tether's row order maps onto it within one gray level (correlation 0.99998), and the
stored row order does not (correlation 0.64). That fixes the row order. **Accessed:** 2026-11-24.

### Andor iXon movie of Chazot-Franguiadakis L (checked once, not a fixture)

The SIF movie `L_110424_Au_50z_HIV_GFP_MM24_10%_FSB_dil100_200nm_0.0mbar_1.sif` of **Chazot-
Franguiadakis L**, *Movies of HIV (VLP) particles through 200 nm nanopores*, Zenodo
**doi:10.5281/zenodo.11185140**, **CC-BY-4.0** (262,149,548 B, MD5
`628b99552d9ec967197da318447430f3`, SHA-256
`a9f34089086125a64e0933c4ac2471f9aabebf66fc0fda77add9873dc14ecd01`) is a 250-frame kinetic series
of an Andor iXon 897 (512 x 512, format version 65566). It is over the 200 MB download limit, so
no test reads it. On 2026-11-24 Tether read its 250 frames, every value a whole number of counts
from 173 to 16,460 (pixel SHA-256 `e6364eaa2114aec9dc323efdde2e97a917f5e4fc765a97fd8872e65718e4978e`),
with the frame time 0.03035 s; the header's time stamps step by 30,350 µs. sif_parser 0.3.6 cannot
open this file (`UnicodeDecodeError` in its header parser), so it gave no reference here. The
`SIFReader` of Bio-Formats (read from its source, `ome/bioformats` `develop`, 2026-11-24; not run)
places the frames 8 bytes before the end of the file; on this file that is the offset Tether finds,
5,540, since the frames are followed only by the four block flags `0\n0\n0\n0\n`.

### The synthetic SIF files

`tests/_sif_synth.py` writes the conformance movie and each variant at test time; nothing is
committed. On 2026-11-24 sif_parser 0.3.6 read four of its files (64 x 64 x 64; 5 x 8 x 12 with a
0.1 s kinetic cycle; 3 x 4 x 6 with 2 x 4 binning; a flag line of `0`) to the written frames and
kinetic cycle times. **License:** `GPL-3.0-or-later` (REUSE blanket).

## MASH-FRET SIRA movies for the SIRA adapter (#905, ADR-0152)

Tether reads SIRA with its own reader (`src/tether/io/sira.py`), so each check below compares it
with files in the MASH-FRET repository and with **MASH-FRET's own code**:
**RNA-FRETools/MASH-FRET** at commit `2877992d246acbe65148ef1c948578f623a518b2` (2026-11-09),
GPL-3.0 (the repository gives the version 3 text with no "or later" statement, so
`GPL-3.0-only`). Its format description is `docs/output-files/sira-mash-video.md`; its reader is
`MASH-FRET/source/mod-video-processing/graphic-files/readSira.m` (with `getSiraDat.m`) and its
writer `writeSiraFile.m`. `scripts/make_sira_reference.py` runs them under **GNU Octave 8.4.0**
(Ubuntu `octave` 8.4.0-1build5, `gnuplot-nox` for the invisible figure), headless in MASH-FRET's
own `mute_actions` mode; it gives Octave a MATLAB-equivalent `contains`, which Octave 8 lacks and
`getSiraDat.m` calls. The frames were saved with NumPy 2.1.3 and tifffile 2026.6.1. **Accessed:**
2026-11-25.

### The test movies of MASH-FRET — **GPL-3.0-only**

Two `download` entries of the manifest, so the weekly `reference-data` job reads them; neither is
committed whole:

| Manifest id | File in the repository | Size | SHA-256 |
|---|---|---|---|
| `mash-fret-1chan1exc-sira` | `MASH-FRET/source/routines/mod_trace_processing/assets/1chan1exc/1chan1exc.sira`: 200 frames of 64 x 64, frame time 0.1 s, header version `dummy` | 3,277,670 B | `86b94e36d00d3df70552a68b5e7b051ebb8e7647c63a304e7158e1b1196f38df` |
| `mash-fret-2020-sira` | `MASH-FRET/source/routines/mod_video_processing/assets/2020.sira`: 20 frames of 256 x 256, frame time 0.10107 s, header version `1.1.2 (prev. commit: 352a251)` | 5,243,053 B | `41a99340abc891812600aba7936830f43ed91eb248505c53dc61968d73a889ea` |

Every offset in both is 0 and every pixel a whole number. The pixel SHA-256 of each movie as
`readSira.m` reads it (C-order little-endian `float32`), from `python
scripts/make_sira_reference.py reference FILE --mash MASH-FRET/source --digest`, is in
`tests/fixtures/sira/reference.json`:
`406ce9c74477870ea42827601b471ce6af006a0fbae85dd2d1ecf9d2c5709b5c` and
`15173c65fd0e72cde473872ee3d755552976298047a3216ea3dda583362676ff`.

The committed files:

| Fixture | What it is | Size | SHA-256 |
|---|---|---|---|
| `tests/fixtures/sira/1chan1exc_16.sira` | the first 16 frames of `1chan1exc.sira`: header line and frame bytes unchanged, the header's frame count set to 16 (`python scripts/make_sira_reference.py extract 1chan1exc.sira 1chan1exc_16.sira --frames 16`) | 262,278 B | `5b89c03b209b1e2866099d163b96d00ac4818815038c5d6630d1f499e1f95b24` |
| `tests/fixtures/sira/1chan1exc_16_reference.tif` | its 16 frames as `readSira.m` reads them, an uncompressed `float32` TYX TIFF (`python scripts/make_sira_reference.py reference 1chan1exc_16.sira 1chan1exc_16_reference.tif --mash MASH-FRET/source`) | 265,086 B | `086993a1a37fb6572683245f67a45331fb52f0480b724ab002588b8926dd281b` |

**License:** GPL-3.0-only — annotated in `REUSE.toml` (an `override` entry) and named in `NOTICE`.

### The offsets that MASH-FRET's writer stores — Tether's own frames

`tests/fixtures/sira/mash_offsets.sira` (326 B, SHA-256
`7c4ad070b6c6030b0c17a643caa8fcfb494a4d89de28b8417614aa8cfd2ba68b`) is three 4 x 5 frames in halves that Tether chose
(`offset_frames()` of the script), two with negative values, written by MASH-FRET's
`writeSiraFile.m` (`python scripts/make_sira_reference.py offsets mash_offsets.sira --mash
MASH-FRET/source`). The writer stored the offsets 3.5, 4.5 and 0. Read one frame at a time
(`readSira(file, n, …)`), MASH-FRET gives back the written frames: it takes the offset off. Read
whole (`readSira(file, 'all', …)`), it gives the written frames plus twice the offset: that path
adds the offset to the stored values (its line `fread(…) + fread(f,1,…)`), where the one-frame path
and the writer subtract it. Tether takes the offset off, as the writer means and as the one-frame
read does (ADR-0152); on a file whose offsets are all 0, as in both test movies above, the two
paths agree. The frames are Tether's, so the file keeps the REUSE blanket licence
(`GPL-3.0-or-later`).

### The synthetic SIRA files

`tests/_sira_synth.py` writes the conformance movie and each variant at test time; nothing is
committed. It writes the layout of `writeSiraFile.m`, offsets included. **License:**
`GPL-3.0-or-later` (REUSE blanket).

## AVI movies for the AVI adapter (#906, #1500; ADR-0154, ADR-0160) — Tether's own frames

Every file is made by `python scripts/make_avi_fixtures.py tests/fixtures/avi` from seeded frames
(`frames()` of the script: NumPy `default_rng(906)`, 8 x 23 x 37 `uint8`; the refusal files
`default_rng(9061)`, 2 x 8 x 16). Two readable movies and the four refusal files were written by
**FFmpeg 6.1.1** (Ubuntu `6.1.1-3ubuntu5`); the bottom-up DIB by `tests/_avi_synth.py`, because
FFmpeg writes no bottom-up DIB. Each reference TIFF holds the frames that **FFmpeg 6.1.1 decodes**
from its movie (`ffmpeg -i MOVIE -f rawvideo`), an independent AVI reader, saved by **tifffile
2026.6.1** with NumPy 2.1.3; the script stops if FFmpeg decodes other frames than were written. The
three references are equal, as the three movies hold the same frames. **Accessed:** 2026-11-26.

The bottom-up DIB was written again on 2026-11-26 for #1464, with the same FFmpeg build: its
`idx1` entries now give each frame chunk's offset and size, where they were zero before. Its
frames, its size and its reference TIFF are unchanged, and every other file was reproduced byte
for byte.

| Fixture | What it is | Size | SHA-256 |
|---|---|---|---|
| `tests/fixtures/avi/gray_y800_37x23x8.avi` | written by FFmpeg (`rawvideo`, `gray`): FourCC `Y800`, 8 frames of 37 x 23, rows top-down and unpadded | 12,694 B | `11a776813a9578b60b6aa028051dd358e2cbe28fceb3fa0d5f0f28740898dd48` |
| `tests/fixtures/avi/gray_y800_37x23x8_reference.tif` | its frames as FFmpeg decodes them (`-f rawvideo -pix_fmt gray`), an uncompressed `uint8` TYX TIFF | 8,226 B | `76929e41b44c96125baaf4ff657e041fc089b4291054a5143c3fcf39f0318e0a` |
| `tests/fixtures/avi/gray_dib_top_down_37x23x8.avi` | written by FFmpeg (`rawvideo`, `pal8`, the gray ramp as color table): an 8-bit `BI_RGB` DIB, negative height, rows padded to 40 bytes | 14,262 B | `961870ee28cbd27fd5f1774662e27f33e6ce9ca082d2db6538b82868ac3548d8` |
| `tests/fixtures/avi/gray_dib_top_down_37x23x8_reference.tif` | its frames as FFmpeg decodes them (`-f rawvideo -pix_fmt pal8`, each color table checked to be the gray ramp and dropped) | 8,226 B | `76929e41b44c96125baaf4ff657e041fc089b4291054a5143c3fcf39f0318e0a` |
| `tests/fixtures/avi/gray_dib_bottom_up_37x23x8.avi` | written by `tests/_avi_synth.py`: an 8-bit `BI_RGB` DIB with the gray ramp, positive height (rows bottom-up), as ImageJ writes it | 8,808 B | `515b3178d4cc17404c0e0fd6908bb148b30fc235b800f56c9698d41eb3b44dab` |
| `tests/fixtures/avi/gray_dib_bottom_up_37x23x8_reference.tif` | its frames as FFmpeg decodes them (as for the top-down DIB) | 8,226 B | `76929e41b44c96125baaf4ff657e041fc089b4291054a5143c3fcf39f0318e0a` |
| `tests/fixtures/avi/ffv1.avi` | written by FFmpeg (`ffv1`), 2 frames of 16 x 8: refused, a lossless codec Tether does not decode | 6,126 B | `7706377904b6514ee66931323038d6681c350e86cd002183481174d67e69cd0d` |
| `tests/fixtures/avi/mjpeg.avi` | written by FFmpeg (`mjpeg`, `yuvj420p`): refused, a codec that can be lossy | 6,392 B | `aa717995dff428259a8ed4aa3974333e3d5f54fe6fe07046e693bb1ce1f506d9` |
| `tests/fixtures/avi/pal8_rgb332.avi` | written by FFmpeg (`rawvideo`, `pal8` from `gray`): an 8-bit DIB whose color table is the RGB 3-3-2 palette, refused | 7,014 B | `8875b7ffc939d1fce808d5d5bfc979a246dd652b9e4d89bb6ab60cc0897e8232` |
| `tests/fixtures/avi/bgr24.avi` | written by FFmpeg (`rawvideo`, `bgr24`): 24-bit color, refused | 6,502 B | `04dae789e9e4b43c5c06ebd48fb85b807235cd7774e28b9a25e7c63589066b9c` |
| `tests/fixtures/avi/gray16le_rgb555.avi` | written by FFmpeg (`rawvideo`, `gray16le`): FFmpeg stores it as a 16-bit `BI_RGB` DIB, which is RGB 5-5-5 color, so it is refused (#1500) | 6,246 B | `69c51d0c9654883ca7c6722e339213c33d9228f3f9eb6419ca1b62cf4575995a` |
| `tests/fixtures/avi/gray_y16_37x23x8.avi` | written by `tests/_avi_synth.py` (#1500, ADR-0160): FourCC `Y16`, 8 frames of 37 x 23, 16-bit little-endian gray, rows bottom-up and padded to 76 bytes, as ImageJ's AVI reader reads `Y16` | 14,408 B | `bc28839bf0a84a0bd705c9cdaf8882bfb9d9b66ea03c0eca86681eaaf212e4d5` |
| `tests/fixtures/avi/gray_y16_37x23x8_reference.tif` | the seeded frames that the movie was written from, an uncompressed `uint16` TYX TIFF (no second reader decodes a 16-bit gray AVI here; see below) | 15,034 B | `97d15e4e12b578780acc46663d7463f5343f1f16ec5c778e425929339bf66bff` |

**The 16-bit gray movie (#1500, ADR-0160)** was added on 2026-11-28 with the same FFmpeg, tifffile
and NumPy, and every earlier file was reproduced byte for byte. Its frames are `frames16()` of the
script (`default_rng(1500)`, 8 x 23 x 37 `uint16`, the first two pixels set to 0 and 65535). No
second reader was available for its reference: FFmpeg 6.1.1 neither writes a `Y16` AVI (asked for
`gray16le` `rawvideo` it writes the RGB 5-5-5 DIB above and warns that the file will be unreadable)
nor decodes one (it reports the codec as unknown). Its layout is the one ImageJ's `AVI_Reader`
reads for `Y16` (GitHub `imagej/ImageJ`, `master`, read on 2026-11-28): little-endian, rows
bottom-up, each padded to 4 bytes. The reference is therefore the frames themselves, and
`tests/test_movie_avi.py` checks the stored bytes of the file against that layout separately. A
read of the movie in Fiji would supply the independent check; it has not been run.

`tests/_avi_synth.py` writes the conformance movie and each other variant at test time. The frames
are Tether's own, so every file keeps the REUSE blanket licence (`GPL-3.0-or-later`); FFmpeg's
licence does not extend to its output.

## Update-verifier attestation answer and `gh` report (#333)

Two JSON files the update verifier's tests (`tests/test_update_verify.py`) replay byte for byte, so
that the stand-in `gh` and the stand-in API answer exactly as the real ones did. Both describe
Tether's own published `v1.0.0-rc1` Linux installer, `Tether-1.0.0-rc1-Linux-x86_64.sh`
(802,018,820 B, SHA-256 `de6ae6ebbab9549d91ba5ff22e370117a80702d2abdc909be275ba74405ddb9c`, the
digest GitHub lists for the release asset). Neither contains a secret or a private path: they are
the public attestation of a public release.

| Fixture | What it is | Size | SHA-256 |
|---|---|---|---|
| `tests/fixtures/update_verify/attestations-v1.0.0-rc1-linux-64.json` | the unauthenticated answer of `GET https://api.github.com/repos/bioedca/tether/attestations/sha256:de6ae6eb…5ddb9c`, verbatim; its Rekor checkpoint carries the em-dash (U+2014) that a `cp1252` read corrupts | 11,714 B | `a8f52f2dd9bfec67aae5168fde76c234c8a98e9db9fb99301743baf484bcc9a6` |
| `tests/fixtures/update_verify/gh-2.104.0-verify-v1.0.0-rc1-linux-64.json` | stdout of `gh attestation verify <installer> --bundle <bundle> --custom-trusted-root <root> --repo bioedca/tether --signer-workflow bioedca/tether/.github/workflows/release.yml --format json`, with `gh` 2.104.0 (the pinned `packaging/gh-verifier.toml` build, staged by `stage_gh.py`) and every proxy pointed at a closed port; exit 0 | 14,408 B | `b14b3db2849d9b856e3de2f87edc60e465613a2fb8f25ccfd3a0d11c8a97c6fd` |

**Accessed:** 2026-11-19. The trusted root for the second file was `targets/trusted_root.json` of
`sigstore/root-signing` at commit `8aaffe4419c50fdc0f65aa7f091dd2f20a6b163c` (the cloud container
that recorded it cannot reach the Sigstore TUF hosts); the report does not contain the root.
**License:** `GPL-3.0-or-later`, with the rest of the repository (REUSE blanket). Regenerate with
the two commands in the table against a downloaded installer; the whitespace hooks skip
`tests/fixtures/update_verify/` so the bytes stay as recorded.
