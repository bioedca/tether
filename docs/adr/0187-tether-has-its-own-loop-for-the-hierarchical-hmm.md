<!--
SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
SPDX-License-Identifier: GPL-3.0-or-later
-->

# 0187 — Tether has its own loop for the hierarchical HMM, with one chance of leaving for each mode

- **Status:** accepted
- **Date:** 2027-01-02
- **Deciders:** bioedca (Decision Desk cards `b6-hmm-families`, `b6-hierarchical-hmm-2` and
  `b6-2722-split` of 2027-01-01, and `b6-2722-leaving` and `b6-adr-0187` of 2027-01-02)
- **PRD anchor:** §7.4 (FR-IDEALIZE), §8 NFR-VALID
- **Milestone:** M18
- **Issue:** [#2722](https://github.com/bioedca/tether/issues/2722) (the loop);
  [#2773](https://github.com/bioedca/tether/issues/2773) (its known answers and this record);
  [#2729](https://github.com/bioedca/tether/issues/2729) lets a user run it. Builds on
  [ADR-0139](0139-the-vbgmm-key-runs-a-corrected-loop-in-tether.md)

## Context and problem statement

tMAVEN has a hierarchical HMM (Hon and Gonzalez 2019). Two hidden modes share two signal levels,
and each mode has its own rates. It answers a question that no other model of Tether does: does a
molecule change how fast it moves, at the same levels?

The pinned tMAVEN (`10f4230`) cannot run it, because the method `cached_vmphhmm` is missing since
commit `83d72cb`. With that method put back, the model runs, but `hhmm_vmp.py` and `run_hhmm` have
nine faults, and no later version repairs them:

1. The names `prior_…` and `post_…` are the same arrays. Each iteration overwrites the prior, so the
   same frames count again and again.
2. The last restart is returned, not the best one.
3. The populations come from a formula that mixes the two modes.
4. There is an `IndexError` when the set has more traces than the last trace has frames.
5. There are no state paths.
6. The score leaves out how well the levels fit the data, because the probabilities of each frame
   are scaled to a sum of one and the scale is dropped. So the score cannot compare two restarts.
7. In the probability of a frame, two terms have twice their weight.
8. One exit too many is counted in each trace, and one is added to each count of a transition.
9. The strength of the prior grows with the data, and its center is the random start.

Which loop does Tether use, and what evidence can it have when tMAVEN cannot be the reference?

## Decision drivers

- A fit that a user publishes must come from a loop whose steps are correct.
- The numbers that Tether reports must be numbers that the traces can fix.
- The sidecar lock does not change ([ADR-0004](0004-pin-and-hold-dual-lock-isolation.md)).
- The evidence cannot be agreement with tMAVEN, and no limit is chosen to fit a result.

## Considered options

1. **A loop of Tether's own, in one module that needs only NumPy, SciPy and Numba.**
2. **Replace the wrong functions of tMAVEN one by one,** as ADR-0139 does for the `vbgmm` key.
3. **A later tMAVEN, or a correction there.** None has one, and the pin stays.
4. **Leave the model out.**

For the chance of leaving a mode: one for each level, as in tMAVEN, or one for each mode.

## Decision outcome

Option 1, in `src/tether/idealize/_hierarchical_hmm.py`. The faults are in the loop, its start, its
prior, its score and its result, so option 2 would replace nearly all of it. The model is an
ordinary HMM with four states whose matrix has a special form (Fine, Singer and Tishby 1998). The
loop uses the exact sums of such an HMM and variational Bayes updates. Its lower bound is true at
each iteration, so it can compare restarts. The settings are arguments with no defaults,
because #2729 sets and registers them.

**One chance of leaving for each mode.** A molecule leaves its mode with the same chance from both
levels. This is the one restriction of tMAVEN's model. With a chance for each level, the four-state
matrix has 10 free numbers. Traces with two levels and two hidden states at each level can fix at
most 8 (Fredkin and Rice 1986). Two matrices that a change of basis inside each level connects give
the same long-run data (Kienker 1989). A test has two such matrices. Their chances of
leaving the fast mode are 0.010 and 0.010 in one, and 0.0217 and 0.0002 in the other, and both give
the same likelihood. With one chance for each mode, the matrix has 8 free numbers.

**The prior** is the one of the consensus VB-HMM, Tether's default model: `beta` 0.25, `a` 2.5, `b`
0.01, and 1 for each transition, entry and start. The centers of the levels are two percentiles of
the data, as that model computes them. All restarts have the same prior, and it never changes.

**The end of a trace is the end of the recording.** tMAVEN counts it as an exit of the molecule from
its mode. No other model of Tether does that.

**The slower mode comes first.** The modes have no natural order. Slower means the smaller sum of
the two switching probabilities inside the mode.

**What is reported.** Tether gives the levels, the noise widths, the four-state matrix, its long-run
populations and the most probable path. It gives no separate number for leaving and entering a mode:
a molecule that leaves and comes straight back looks the same as one that stayed.

**The evidence** needs no tMAVEN. A second calculation of the likelihood shares no function with the
loop. Short traces are checked against a sum over all paths, and the terms of the bound against a
Monte Carlo estimate. One simulated set has known answers, whose standard errors come from the
second calculation (Louis 1982). The estimate of an HMM is normally distributed around the true
value for a large set (Bickel, Ritov and Rydén 1998). The
[validation page](../validation.md) has the results.

### Consequences

- Good: each frame counts once, the best restart is returned, and its bound can be checked.
- Good: the base tests run the loop without tMAVEN.
- Trade-off: the result differs from tMAVEN on purpose, so there is no parity test for this model.
- Trade-off: a real molecule may leave a mode more easily from one level. Long traces with two
  levels usually cannot show that, so Tether does not test it.
- Trade-off: the width of a variational posterior is usually too narrow (Blei, Kucukelbir and
  McAuliffe 2017). Tether gives no error bars from it.
- Trade-off: Tether owns this loop. It has two modes and two levels, and no other number of them.

**When the tMAVEN pin moves,** look at `hhmm_vmp.py` and at `run_hhmm` in `modeler.py`. If the model
runs there and the nine faults are gone, a parity test becomes possible. It must allow for the
restriction above and for the end of a trace.

## References

- Hon J., Gonzalez R. L. Jr. (2019). Bayesian-estimated hierarchical HMMs enable robust analysis of
  single-molecule kinetic heterogeneity. *Biophys. J.* 116(10):1790-1802.
  doi:10.1016/j.bpj.2019.02.031
- Fine S., Singer Y., Tishby N. (1998). The hierarchical hidden Markov model: analysis and
  applications. *Mach. Learn.* 32:41-62. doi:10.1023/A:1007469218079
- Kienker P. (1989). Equivalence of aggregated Markov models of ion-channel gating. *Proc. R. Soc.
  Lond. B* 236:269-309. doi:10.1098/rspb.1989.0024
- Fredkin D. R., Rice J. A. (1986). On aggregated Markov processes. *J. Appl. Probab.* 23:208-214.
  doi:10.1017/S0021900200106412
- Bickel P. J., Ritov Y., Rydén T. (1998). Asymptotic normality of the maximum-likelihood estimator
  for general hidden Markov models. *Ann. Stat.* 26(4):1614-1635. doi:10.1214/aos/1024691255
- Louis T. A. (1982). Finding the observed information matrix when using the EM algorithm. *J. R.
  Stat. Soc. B* 44(2):226-233. doi:10.1111/j.2517-6161.1982.tb01203.x
- Blei D. M., Kucukelbir A., McAuliffe J. D. (2017). Variational inference: a review for
  statisticians. *J. Am. Stat. Assoc.* 112:859-877. doi:10.1080/01621459.2017.1285773
- Bishop C. M. (2006). *Pattern Recognition and Machine Learning*, §10.2. Springer.
  ISBN 978-0-387-31073-2 (the expected log density of a frame, equations 10.64 and 10.65).
- Consensus refused the search on 2027-01-02, because the account had no usage left. The papers were
  checked with Scite, with no retraction found, and with PubMed, which has Hon and Gonzalez (PMID
  31010664) and Kienker (PMID 2471201). Abstracts were read, not full texts. The limit of Fredkin and
  Rice is given here as a later review states it (Siekmann 2025, preprint, arXiv:2510.26728). tMAVEN
  was read in the installed sidecar package at `10f4230`.
