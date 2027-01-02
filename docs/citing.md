---
description: "Cite Tether by its concept DOI or by the version DOI of the release you ran, and cite the published methods behind each part you used."
---

# Citing Tether

**Who this page is for.** Anyone who publishes results that Tether produced. The page gives the
citation for Tether itself. For each part of the pipeline, it also gives the upstream papers that
you cite with Tether.

## How to read this page

Each entry on this page uses one of these forms:

| Kind of entry | Form |
|---|---|
| A row of a table of methods | The part of Tether that you ran, then **Cite**: the keys of the papers to cite, separated by semicolons. |
| A reference | The key in bold, the authors, the title, the journal, the volume, issue and pages, the year and the DOI link. |

A key is the first author's family name and the year, for example `Lee 2005`. Every key in a
**Cite** cell has an entry under [References](#references). The [Background](#background) section
at the end gives the reasons for some of the rules.

## Cite Tether

Tether is archived on Zenodo. Its **concept DOI** always resolves to the newest archived version:

> Campos-Chávez E, Mondragón A. *Tether*. Zenodo.
> [https://doi.org/10.5281/zenodo.23306397](https://doi.org/10.5281/zenodo.23306397)

[`CITATION.cff`](https://github.com/bioedca/tether/blob/main/CITATION.cff) holds the same
metadata. GitHub's **Cite this repository** button on the repository page reads that file. The
button exports APA and BibTeX.

Each release on Zenodo also has its own **version DOI**. Do these steps to cite the exact version
that you ran:

1. Open the concept DOI above.
2. In the version list of the record, select the version that you ran.
3. Cite the DOI on the record of that version.

> **Cite the concept DOI for `v1.0.0-rc1`.** Archiving started with `v1.0.0-rc2`, so
> `v1.0.0-rc1` has no version DOI. If you ran `v1.0.0-rc1`, cite the concept DOI and give the
> version number in the text.

## Also cite the methods you used

Tether reimplements or wraps published methods. Find the rows that match your analysis, and cite
the papers in their **Cite** cells.

### Idealization

The idealization backend is the `type` attribute of the model group under `/idealization/` in your
`.tether` project. The group has the name of the backend, unless the model was written with a
different name.

A model imported from tMAVEN keeps the tMAVEN label in `type`, not one of the Tether backend keys
of this table. Examples are `vb Consensus HMM` and `vbFRET`. The label `vbFRET` has its own row below. For
a different label, find the row that describes the same method, and cite the papers of that row.

| Backend (model type) | What it is | Cite |
|---|---|---|
| `vbconhmm` | Consensus (global) variational-Bayes HMM, run in the tMAVEN sidecar. Tether's default. | Bronson 2009; Verma 2024 |
| `vbconhmm_modelselection` | The same consensus VB-HMM, with the number of states chosen by model selection. | Bronson 2009; Verma 2024 |
| `ebhmm` | ebFRET empirical-Bayes HMM, run in the tMAVEN sidecar. | van de Meent 2014; Verma 2024 |
| `ebhmm_modelselection` | The same ebFRET HMM, with the number of states chosen by model selection. | van de Meent 2014; Verma 2024 |
| `vbgmm_vbhmm` | VB-HMM of each trace, then a variational-Bayes Gaussian mixture of the idealized levels, with its number of states chosen by model selection, run in the tMAVEN sidecar. | Verma 2024 |
| `kmeans_vbhmm` | VB-HMM of each trace, then k-means of the idealized levels, with a fixed number of states, run in the tMAVEN sidecar. | Verma 2024 |
| `vbgmm` | Variational-Bayes Gaussian mixture with a fixed number of states and no HMM, run in the tMAVEN sidecar. | Verma 2024 |
| `kmeans` | K-means with a fixed number of states and no HMM, run in the tMAVEN sidecar. | Lloyd 1982; Verma 2024 |
| `mlgmm` | Maximum-likelihood Gaussian mixture with a fixed number of states and no HMM, run in the tMAVEN sidecar. | Dempster 1977; Verma 2024 |
| `threshold` | Two states divided at one threshold, with no HMM, run in the tMAVEN sidecar. | Verma 2024 |
| `kmeans_mlhmm` | A maximum-likelihood HMM of each trace, then K-means of the idealized levels, run in the tMAVEN sidecar. | Rabiner 1989; Lloyd 1982; Verma 2024 |
| `threshold_vbhmm` | A variational-Bayes HMM of each trace, then a threshold on the idealized levels, run in the tMAVEN sidecar. | Bronson 2009; Verma 2024 |
| `threshold_vbconhmm` | The consensus VB-HMM, then a threshold on the idealized levels, run in the tMAVEN sidecar. | Bronson 2009; Verma 2024 |
| `mlhmm` (scan candidate only) | A maximum-likelihood HMM of each trace, with states of its own for each trace, run in the tMAVEN sidecar. | Rabiner 1989; Verma 2024 |
| `vbFRET` (imported only) | Per-trace variational-Bayes HMM (vbFRET), fitted in standalone tMAVEN and imported into the project. | Bronson 2009; Verma 2024 |

### The rest of the pipeline

Native extraction has three spot detectors, and they come from different papers. The
`detection_mode` key tells you which detector ran. It is in the JSON text of the `profile_json`
attribute of `/settings/extraction` in your `.tether` project. See
[the parameter reference](reference/parameters.md#param-detection-mode). The value is `wavelet`,
unless you chose a different mode or a Deep-LASI `.tdat` file supplied one.

| What you ran | Cite |
|---|---|
| Photobleaching (bleach-step) detection, Tether's native reimplementation of tMAVEN's Bayesian single-step model | Verma 2024 |
| Leakage (α) and γ (detection-efficiency and quantum-yield ratio) corrections, and the gamma-corrected FRET efficiency | Lee 2005; Roy 2008; McCann 2010; Hellenkamp 2018 |
| Native movie-to-trace extraction and channel registration, in any detection mode | Wanninger 2023 |
| Spot detection in `wavelet` mode (the default): the à trous wavelet detector and its centroid localization | Olivo-Marin 2002; Izeddin 2012 |
| Spot detection in `intensity` or `bandpass` mode: the Crocker-Grier band-pass filter | Crocker 1996 |
| The deep trace classifier (GPU add-on): its CNN/LSTM model, training and fine-tuning | Thomsen 2020; Wanninger 2023; Li 2020; Zhang 2025 |
| Saving or exporting the `.tether` / SMD project format | Greenfeld 2015 |

### References

- **Dempster 1977.** Dempster AP, Laird NM, Rubin DB. "Maximum likelihood from incomplete data
  via the EM algorithm." *Journal of the Royal Statistical Society: Series B (Methodological)*
  39(1):1–22 (1977).
  [https://doi.org/10.1111/j.2517-6161.1977.tb01600.x](https://doi.org/10.1111/j.2517-6161.1977.tb01600.x)
- **Lloyd 1982.** Lloyd SP. "Least squares quantization in PCM." *IEEE Transactions on
  Information Theory* 28(2):129–137 (1982).
  [https://doi.org/10.1109/TIT.1982.1056489](https://doi.org/10.1109/TIT.1982.1056489)
- **Rabiner 1989.** Rabiner LR. "A tutorial on hidden Markov models and selected applications in
  speech recognition." *Proceedings of the IEEE* 77(2):257–286 (1989).
  [https://doi.org/10.1109/5.18626](https://doi.org/10.1109/5.18626)
- **Crocker 1996.** Crocker JC, Grier DG. "Methods of digital video microscopy for colloidal
  studies." *Journal of Colloid and Interface Science* 179(1):298–310 (1996).
  [https://doi.org/10.1006/jcis.1996.0217](https://doi.org/10.1006/jcis.1996.0217)
- **Olivo-Marin 2002.** Olivo-Marin J-C. "Extraction of spots in biological images using
  multiscale products." *Pattern Recognition* 35(9):1989–1996 (2002).
  [https://doi.org/10.1016/S0031-3203(01)00127-3](https://doi.org/10.1016/S0031-3203%2801%2900127-3)
- **Lee 2005.** Lee NK, Kapanidis AN, Wang Y, Michalet X, Mukhopadhyay J, Ebright RH, Weiss S.
  "Accurate FRET measurements within single diffusing biomolecules using alternating-laser
  excitation." *Biophysical Journal* 88(4):2939–2953 (2005).
  [https://doi.org/10.1529/biophysj.104.054114](https://doi.org/10.1529/biophysj.104.054114)
- **Roy 2008.** Roy R, Hohng S, Ha T. "A practical guide to single-molecule FRET." *Nature
  Methods* 5(6):507–516 (2008).
  [https://doi.org/10.1038/nmeth.1208](https://doi.org/10.1038/nmeth.1208)
- **Bronson 2009.** Bronson JE, Fei J, Hofman JM, Gonzalez RL Jr, Wiggins CH. "Learning
  rates and states from biophysical time series: a Bayesian approach to model selection and
  single-molecule FRET data." *Biophysical Journal* 97(12):3196–3205 (2009).
  [https://doi.org/10.1016/j.bpj.2009.09.031](https://doi.org/10.1016/j.bpj.2009.09.031)
- **McCann 2010.** McCann JJ, Choi UB, Zheng L, Weninger K, Bowen ME. "Optimizing methods to
  recover absolute FRET efficiency from immobilized single molecules." *Biophysical Journal*
  99(3):961–970 (2010).
  [https://doi.org/10.1016/j.bpj.2010.04.063](https://doi.org/10.1016/j.bpj.2010.04.063)
- **Izeddin 2012.** Izeddin I, Boulanger J, Racine V, Specht CG, Kechkar A, Nair D,
  Triller A, Choquet D, Dahan M, Sibarita JB. "Wavelet analysis for single molecule
  localization microscopy." *Optics Express* 20(3):2081–2095 (2012).
  [https://doi.org/10.1364/OE.20.002081](https://doi.org/10.1364/OE.20.002081)
- **van de Meent 2014.** van de Meent J-W, Bronson JE, Wiggins CH, Gonzalez RL Jr.
  "Empirical Bayes methods enable advanced population-level analyses of single-molecule
  FRET experiments." *Biophysical Journal* 106(6):1327–1337 (2014).
  [https://doi.org/10.1016/j.bpj.2013.12.055](https://doi.org/10.1016/j.bpj.2013.12.055)
- **Greenfeld 2015.** Greenfeld M, van de Meent J-W, Pavlichin DS, Mabuchi H, Wiggins CH,
  Gonzalez RL Jr, Herschlag D. "Single-molecule dataset (SMD): a generalized storage format
  for raw and processed single-molecule data." *BMC Bioinformatics* 16:3 (2015).
  [https://doi.org/10.1186/s12859-014-0429-4](https://doi.org/10.1186/s12859-014-0429-4)
- **Hellenkamp 2018.** Hellenkamp B, Schmid S, Doroshenko O, et al. "Precision and accuracy
  of single-molecule FRET measurements—a multi-laboratory benchmark study." *Nature
  Methods* 15(9):669–676 (2018).
  [https://doi.org/10.1038/s41592-018-0085-0](https://doi.org/10.1038/s41592-018-0085-0)
- **Thomsen 2020.** Thomsen J, Sletfjerding MB, Jensen SB, et al. "DeepFRET, a software for
  rapid and automated single-molecule FRET data classification using deep learning."
  *eLife* 9:e60404 (2020).
  [https://doi.org/10.7554/eLife.60404](https://doi.org/10.7554/eLife.60404)
- **Li 2020.** Li J, Zhang L, Johnson-Buck A, Walter NG. "Automatic classification and
  segmentation of single-molecule fluorescence time traces with deep learning." *Nature
  Communications* 11:5833 (2020).
  [https://doi.org/10.1038/s41467-020-19673-1](https://doi.org/10.1038/s41467-020-19673-1)
- **Wanninger 2023.** Wanninger S, Asadiatouei P, Bohlen J, Salem CB, Tinnefeld P, Ploetz
  E, Lamb DC. "Deep-LASI: deep-learning assisted, single-molecule imaging analysis of
  multi-color DNA origami structures." *Nature Communications* 14:6564 (2023).
  [https://doi.org/10.1038/s41467-023-42272-9](https://doi.org/10.1038/s41467-023-42272-9)
- **Verma 2024.** Verma AR, Ray KK, Bodick M, Kinz-Thompson CD, Gonzalez RL Jr. "Increasing
  the accuracy of single-molecule data analysis using tMAVEN." *Biophysical Journal*
  123(17):2765–2780 (2024).
  [https://doi.org/10.1016/j.bpj.2024.01.022](https://doi.org/10.1016/j.bpj.2024.01.022)
- **Zhang 2025.** Zhang L, Li J, Walter NG. "Pretrained deep neural network Kin-SiM for
  single-molecule FRET trace idealization." *The Journal of Physical Chemistry B*
  129(4):1167–1175 (2025).
  [https://doi.org/10.1021/acs.jpcb.4c05276](https://doi.org/10.1021/acs.jpcb.4c05276)

The tables above cite these papers, and no others. The `references:` list in `CITATION.cff`
holds all of them. See [What `CITATION.cff` also holds](#what-citationcff-also-holds).

## Reporting a Tether analysis

> **Write *corrected* only for a figure made in corrected E, and *apparent* only for one made in
> apparent E.** The application shows corrected E only while you select **Corrected E**, and it
> does not save the choice. [Which E a figure used](reproducibility.md#which-e-a-figure-used)
> says how to read the mode of each figure.

Quote the version that produced the results that you report. Do not quote the version that you
have installed today. When you run an analysis that you will publish, write down the output of
`tether --version` (see the [command-line reference](cli.md)). Not every step records a version
in the project, so your own note is the dependable record.

Cite Tether with the concept DOI in [Cite Tether](#cite-tether). If one exact release matters,
cite the version DOI of that release instead. Then, for each step that you ran, cite the papers in
[Also cite the methods you used](#also-cite-the-methods-you-used).

[Reproducibility and reporting](reproducibility.md) is the one page for the rest. It lists
[the version and settings stamps](reproducibility.md#what-is-recorded) on each pipeline stage and
export. It also lists [the steps and settings with no stamp](reproducibility.md#what-is-not-recorded).

The same page gives [a script that reads the stamps back](reproducibility.md#how-to-read-it-back) and
[a sample Methods paragraph](reproducibility.md#a-sample-methods-paragraph). Start from that
paragraph. It says which correction factors were estimated. It also says that the trajectories
were idealized on the apparent FRET efficiency.

Then add the sentence on the histograms that matches the mode of your figure. In apparent E:

> FRET efficiency histograms show the apparent FRET efficiency, `A / (D + A)`, of the
> background-subtracted donor (D) and acceptor (A) intensities, without the α and γ corrections.

In corrected E, with the plot's two counts: `N`, the molecules it pooled, and the molecules it left out:

> FRET efficiency histograms show the corrected FRET efficiency,
> `E = (A − αD) / ((A − αD) + γD)`, of the background-subtracted donor (D) and acceptor (A)
> intensities. It was computed frame by frame with the α and γ of each molecule. The histograms
> pool `<N>` molecules, and a further `<n>` molecules without a valid α and γ were left out.

Keep the sentence on the idealization in both forms: its state means are apparent efficiencies.

## Background

### Why you cite the upstream methods

Tether reimplements or wraps methods that other authors published. A citation of Tether alone does
not credit those authors. The tables above name the papers for each part that you ran.

### What `CITATION.cff` also holds

The `references:` list in `CITATION.cff` holds every paper on this page. It also holds works that
Tether credits but that a citing user does not need here. These are MASH-FRET and the
kinSoftChallenge benchmark and dataset that Tether's own tests use. Licensing credit for the
projects that Tether builds on is in
[`NOTICE`](https://github.com/bioedca/tether/blob/main/NOTICE).
