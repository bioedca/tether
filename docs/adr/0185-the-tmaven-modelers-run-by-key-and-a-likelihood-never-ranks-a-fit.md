<!--
SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
SPDX-License-Identifier: GPL-3.0-or-later
-->

# 0185 — The tMAVEN modelers run by key, and a likelihood never ranks a fit

- **Status:** accepted
- **Date:** 2027-01-02
- **Deciders:** bioedca (the scope of [#936](https://github.com/bioedca/tether/issues/936), Decision
  Desk cards `b6-v1-families` and `b6-936-scan`; the record itself is approved on its own card at the
  pull request's head)
- **PRD anchor:** §7.4 (model scan families), §11.2 (model scan settings)
- **Milestone:** M18
- **Issue:** [#936](https://github.com/bioedca/tether/issues/936); amends the list of families and the
  settings of
  [ADR-0181](0181-a-model-scan-is-one-job-for-each-fit-and-its-candidates-are-stored-apart-from-the-models.md),
  and extends the refusal of a per-trace fit of
  [ADR-0110](0110-idealization-parity-gaps-per-trace-transition-matrix-refreeze-and-bound-lock.md)

## Context and problem statement

PRD §7.4 asks that a model scan offers all modelers of the pinned tMAVEN. The sidecar runner ran
only the variational models. The menu of tMAVEN also has a threshold, K-means, a maximum-likelihood
(ML) Gaussian mixture, and composite models that end in K-means or in a threshold. Its code has an
ML HMM of each trace too, but the menu entry of that model is commented out.

These models differ from the present ones in three ways. Some have no score, or only a likelihood.
Some leave two states whatever number the user asks for. One of them cannot be written to a file by
the exporter of tMAVEN.

How does Tether run them, and what may each fit be used for?

## Decision drivers

- Tether copies no model code, and the files of tMAVEN stay as they are.
- A fit from Tether and a fit from the menu of tMAVEN are the same computation.
- No number of states is selected by a value that only grows with the number of states.
- A fit that has no meaning stops with a reason. It is not stored with NaN in a state.

## Considered options

1. **Run each model through the function that its menu entry calls** (chosen).
2. **Write the models again in Tether.** It is a second implementation with no evidence, and #936
   excludes it.
3. **Import such a fit only from a tMAVEN file, as before.** Then a scan cannot offer the families.

## Decision outcome

Option 1.

### The keys

| Key | Function of tMAVEN | Type that tMAVEN writes | Number of states given | Offered by a scan |
|---|---|---|---|---|
| `threshold` | `run_threshold` | `threshold` | none, always two | no |
| `kmeans` | `run_kmeans` | `kmeans` | of the model | yes |
| `mlgmm` | `run_mlgmm` | `ml GMM` | of the model | yes |
| `kmeans_mlhmm` | `run_kmeans_mlhmm` | `kmeans + ml HMM` | of each ML HMM and of the K-means | yes |
| `threshold_vbhmm` | `run_threshold_vbhmm` | `threshold + vb HMM` | of each VB-HMM, before the threshold | yes |
| `threshold_vbconhmm` | `run_threshold_vbconhmm` | `threshold + vbConsensus` | of the consensus VB-HMM, before the threshold | yes |
| `mlhmm` | `hmm_ml.tracelevel_mlhmm` | `ml HMM` | of each ML HMM | yes |

The two models that end in a threshold always have two states. A plain threshold has no number of
states to scan, so a scan does not offer it.

`mlhmm` is the one key with no working menu entry. The runner calls the step that "mlHMM → K-means"
starts with, and fits nothing on top. This is how ADR-0110 runs `vbfret`. A model of this kind has
states of its own for each trace, so `/idealization` refuses it, as it refuses `vbfret`. A scan
candidate can hold it, with no shared state (ADR-0181).

### A model file of each key

The exporter of tMAVEN stops at a `threshold_vbconhmm` fit, because the fit keeps the whole
consensus VB-HMM as an object. The runner turns that object into a mapping with the function of
tMAVEN for it. The exporter then writes it as a group, as it does for the models of each trace.

An ML model stores one number as its likelihood. A variational model stores the history of its ELBO.
Tether reads the first as `log_likelihood` and the second as `elbo`, in separate fields. So no code
that reads an ELBO can take a likelihood for one.

### A state with no frame

tMAVEN gives a state with no frame a mean of NaN and then still assigns frames to it. This happens
when each value is on one side of the threshold, and when the data has fewer levels than the number
of states. Tether refuses such a fit of one of the six keys with shared states. The message names
the threshold, or the number of states with no frame.

### What a fit can be used for

Each key has a record in `tether.analysis.capabilities`, with the mark "no parity evidence".
[#948](https://github.com/bioedca/tether/issues/948) to
[#950](https://github.com/bioedca/tether/issues/950) bring the evidence.

- `threshold`, `kmeans` and `mlgmm` assign each frame on its own. They have no ordered state path,
  so dwell times and transition plots refuse them.
- The composite models have an ordered state path. Only `kmeans_mlhmm` has counts of transitions
  between shared states. tMAVEN counts none between the two states of a threshold.
- The type `threshold` had no record before. So an imported fit of this type was not refused. Now
  dwell times and transition plots refuse it. Jump Threshold of tMAVEN writes the same type name,
  and the same holds for it.

### The score

A scan stores the score and its type in the words of the script `tmaven_state_scan.py`. K-means has
no score. `mlgmm` has its log-likelihood. `kmeans_mlhmm` and `mlhmm` have the sum of the
log-likelihoods of the traces. `threshold_vbhmm` has the sum of the ELBOs of the traces.
`threshold_vbconhmm` has the ELBO of the consensus VB-HMM under the threshold.

A scan marks a best fit only for `threshold_vbconhmm`. Its ELBO compares the consensus VB-HMMs, so
it selects the number of states before the threshold. The other five have no best fit: a likelihood
has no penalty for more states, K-means has nothing to compare, and the score of a composite model
belongs to the HMMs of the traces.

`idealize_molecules` stores one number of states with a model. So it refuses the keys that end in a
threshold, because their model has two states whatever number was asked for. It also refuses a fit
with no given number of states when the family has no ELBO. Before, such a `kmeans_vbhmm` fit kept
the smallest number and recorded that the ELBO selected it. A scan candidate stores both numbers.

### The settings

`threshold` is a new setting of the two threshold families, with the default 0.5 of tMAVEN. A scan
does not offer a setting that the model does not read. So `kmeans` has no `nrestarts`, `maxiters` or
`converge`: the limits of its loop are fixed in tMAVEN. The ML families have no `nrestarts`, because
each of them makes one start. They have no priors.

### The standard deviation of a state

A composite model is fitted to the idealized levels of an HMM, so its variance is the spread of
those levels. The scan table gives the robust standard deviation of the data of each state instead,
as ADR-0181 does for `kmeans_vbhmm`. The script does this for the K-means models only and gives the
variance of the levels for the two threshold models. Each frame belongs to the state that the fit
gave it. The script uses the nearest state mean. For `kmeans_vbhmm` both give the same table on the
committed fixtures.

### The version of tMAVEN

The sidecar pins tMAVEN at commit `10f4230b6d13c6d2ad67b05d801696b4a40eff4a`, and its package
metadata says 0.3.0. The script says that it was written for tMAVEN 0.3.0, and that the metadata of
that build says 0.2.4. So the two are not proven to be the same build. One difference is known. The
script says that an `ml GMM` fit has one more state at its end, an outlier class, and it cuts that
state off. The pinned build cuts it off itself, before it returns the model. Its log-likelihood
still includes the class. The states are the same in both.

### Consequences

- Good: a scan offers all families of the script.
- Good: the lock of the sidecar does not change. No dependency is added.
- Bad: none of the new families has parity evidence yet, and each result says so.
- Bad: an older Tether cannot run the new keys.
- Neutral: two fits with one seed give the same model for each key. A test covers this.

## More information

- `src/tether/idealize/_sidecar_runner.py`, `driver.py` and `scan.py`, and
  `src/tether/analysis/capabilities.py`.
- `tests/test_sidecar_driver.py`, `tests/test_scan_sidecar.py` and `tests/test_idealize_model.py`.
- K-means is the iteration of Lloyd 1982, the ML Gaussian mixture is expectation-maximization
  (Dempster 1977), and the ML HMM is fitted by the Baum-Welch form of it (Rabiner 1989).
  [`docs/citing.md`](../citing.md) gives the papers.
- tMAVEN: Verma AR, Ray KK, Bodick M, Kinz-Thompson CD, Gonzalez RL Jr. "Increasing the accuracy of
  single-molecule data analysis using tMAVEN." *Biophysical Journal* 123(17):2765–2780 (2024).
  [https://doi.org/10.1016/j.bpj.2024.01.022](https://doi.org/10.1016/j.bpj.2024.01.022)
