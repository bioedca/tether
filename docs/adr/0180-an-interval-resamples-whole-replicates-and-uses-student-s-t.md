<!--
SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
SPDX-License-Identifier: GPL-3.0-or-later
-->

# 0180 — An interval resamples whole replicates and uses Student's t

- **Status:** accepted
- **Date:** 2026-12-24
- **Deciders:** bioedca (the two levels are card C4, option A, of the plan
  [#890](https://github.com/bioedca/tether/issues/890); this record, with its method and its
  citations, is approved on its own Decision Desk card)
- **PRD anchor:** §7.7 (two replicate levels, the interval rule), §11.2
- **Milestone:** M17
- **Issue:** [#947](https://github.com/bioedca/tether/issues/947); relates to
  [ADR-0178](0178-an-analysis-set-is-a-record-of-its-owning-project-with-frozen-versions.md) (the
  replicates of a version) and
  [ADR-0132](0132-several-series-on-one-figure-one-color-cycle-small-multiples-and-one-grid.md) (one figure of
  several series)

## Context and problem statement

A movie is a technical replicate. A biological replicate is a group of movies that the user makes.
Molecules are inside movies, and movies are inside biological replicates. Molecules of one replicate
share its preparation and its day, so they are not independent samples.

The only interval across molecules that Tether draws today is the bootstrap band of the FRET
histogram. It resamples molecules ([König2013], BOBA-FRET). With replicates that differ, that band is
too narrow for a statement about the sample.

How does Tether calculate an interval for technical replicates only, and for the nested case? From
how many replicates does it draw one?

## Decision drivers

- The biological replicate is the unit of replication in the nested form (PRD §7.7).
- An experiment often has few biological replicates, and 3 is common ([Lord2020]). The method must
  work there.
- One method serves each plotted statistic, also one with no formula for its error, such as a fitted
  rate.
- The plotted value does not change when the interval is turned on.
- The figure says which level its interval shows.

## Considered options

1. **Resample molecules** (the band of today). It treats molecules of different replicates as one
   independent sample.
2. **Resample three levels**: biological replicates, then movies, then molecules, with percentile
   limits. This is the text of #947 and the method of [Saravanan2020].
3. **Resample three levels, with a Student's t interval** of the bootstrap standard error.
4. **Resample whole replicates, with a Student's t interval** of the bootstrap standard error
   (chosen).

A fifth way, a mean and a standard error of one value for each replicate, was not used. It gives a
replicate of 5 molecules the same weight as one of 500, and its center is not the plotted value.

## Decision outcome

Option 4.

### The method

A replicate is the biological replicate in the nested form, and the movie in the technical form. Let
`G` be the number of replicates.

1. Calculate the plotted value from all molecules, as before.
2. Draw `G` replicates with replacement. Each one comes with all its movies and all its molecules.
   Calculate the value again from the drawn data. Do this 1000 times.
3. The standard error is the standard deviation of those values, multiplied by `√(G / (G − 1))`.
4. The interval is the plotted value plus and minus `t` standard errors. `t` is the two-sided 95 %
   quantile of Student's t with `G − 1` degrees of freedom. The interval is cut to the range that the
   value can have, for example 0 to 1 for a survival.

The variation between movies and between molecules is not lost. It is already inside the difference
between whole replicates. In the technical form, the scatter of the molecules is inside the difference
between movies for the same reason.

### Why whole replicates, and not three levels

Issue #947 says that the resampling goes from the biological replicates down to the movies and the
molecules. That was tested before this decision on made-up nested data: `G` biological replicates, 3
movies each, 50 molecules in each movie, and normal differences with a standard deviation of 1 between
biological replicates, 0.5 between movies and 2 between molecules. Each cell is the share of 1500 data
sets whose 95 % interval contains the true mean.

| `G` | Molecules | Three levels, percentile | Three levels, t | Whole replicates, percentile | Whole replicates, t |
|----:|----:|----:|----:|----:|----:|
| 3 | 0.24 | 0.78 | 0.989 | 0.72 | **0.945** |
| 4 | 0.27 | 0.86 | 0.981 | 0.81 | **0.961** |
| 5 | 0.26 | 0.87 | 0.971 | 0.82 | **0.947** |
| 8 | 0.28 | 0.91 | 0.963 | 0.89 | **0.953** |
| 12 | 0.28 | 0.93 | 0.968 | 0.92 | **0.956** |

- Percentile limits are too narrow with few replicates, at both resampling depths. [Hesterberg2015]
  explains this: they are like a t interval that uses the normal quantile and divides by `n`.
- Three levels with a t interval are too wide. The difference between replicates already holds the
  molecule scatter, and resampling the molecules adds it a second time. With no real difference
  between the replicates, the interval was 1.4 to 2 times too wide and covered 0.996 to 1.000.
- Whole replicates with a t interval stay near 0.95, and also with no real difference between the
  replicates (0.944 to 0.957).

### The level, and when there is no interval

The data decides the level. With a biological replicate on any movie of a series, its interval is
nested. Else it is technical. No setting makes a technical interval from data with biological
replicates, because that interval treats their molecules as one sample.

Two movies with one file checksum are one technical replicate, so a copy never adds a replicate. A
replicate with no data for the value, for example no dwell in the state, is not counted.

No interval is drawn, and the figure gives the reason, when:

- there are fewer than **3** replicates of the level. This minimum is a tunable in PRD §11.2. With 2,
  `t` is 12.7, so the interval tells the reader nothing. [Lord2020] reports that 3 is often taken as
  a pragmatic minimum in cell biology;
- some movies of the series have a biological replicate and others do not. The user gives each movie a
  replicate, or takes the movie out;
- a molecule of the series has no movie, in the technical form.

### What gets an interval

| Plot | Interval on | Replicate values |
|---|---|---|
| FRET histogram, apparent and corrected E | each bin | one thin curve for each replicate |
| Dwell-time survival | each time of the curve, and each fitted rate | one thin curve for each replicate |
| State number | each bar | one point for each replicate |
| Transition probability | each bin | one thin curve for each replicate |
| Histogram with model Gaussians | each bin; the share of frames and the mean E of each state | one thin curve for each replicate |

The share and the mean E of a state come from the frames that the idealization gives to it. The model
curves stay the ones of the fit ([ADR-0042](0042-a1-model-gaussian-overlay.md)). A fitted rate
is fitted again in each resample. Heatmaps, clouds and transition-density plots have no place for an
error bar. The cross-correlation, the anticorrelation events and the state-number hint keep no
interval for now, because #947 does not name them.

The bootstrap band of today keeps its method while no biological replicate is assigned, and its label
says that it shows technical variation from the molecules. With a biological replicate assigned, that
plot draws the nested interval in place of the band.

### What is recorded

Each interval carries its level, method, confidence level, number of resamples, seed and minimum, the
counts of replicates, movies and molecules, and the names of the replicates. An export writes them to
the provenance file and writes the interval and the replicate values as a table. A line under the
title and the footer of [#946](https://github.com/bioedca/tether/issues/946) say "nested" or
"technical variation only".

### The tolerance of the coverage test

This is fixed here before the test is written. The test makes 2000 data sets for each of `G` = 3, 5
and 8, with 3 movies, 40 molecules in each movie and the standard deviations above, and a fixed seed.
The nested 95 % interval must contain the true value in **0.93 to 0.97** of them. The random error of
a share from 2000 data sets is 0.005, so the tolerance is four of those. A trial run of the method on
this design, before the test, gave 0.948, 0.949 and 0.956. On the same data, the test
also shows that the molecule bootstrap covers less than 0.5.

## Evidence

The search is the Consensus search of 2026-11-14 that #947 records. PubMed and Scite were the second
source on 2026-12-24. Consensus was not searched again, because the account had no searches left. Each
paper was checked for a retraction, a correction or an expression of concern in Scite. [Lord2020],
[Eisner2021], [Saravanan2020], [Hesterberg2015] and [Kulkarni2022] were checked in PubMed too. There
is none.

| Paper | What it supports here | Read |
|---|---|---|
| [Lord2020] | `n` for an error bar is the number of biological replicates; draw the replicate values with the pooled data; 3 as a pragmatic minimum | full text |
| [Eisner2021] | cells of one animal that are treated as independent give false positives | full text |
| [Saravanan2020] | resampling level by level keeps the error rate for clustered data; it is conservative for independent data; with very few top-level units it gives the lower levels too much weight | passages of the full text |
| [Hesterberg2015] | percentile limits are too narrow for small samples; the bootstrap standard error is too small by `√((n − 1) / n)` | passages of the full text |
| [Cameron2008] | resample whole clusters; use `G − 1` degrees of freedom with few clusters; the result can still be too narrow | first part of the full text |
| [FieldWelsh2007] | the bootstrap of whole clusters gives consistent variances for clustered data | abstract only |
| [Kulkarni2022] | nested data need nested resampling | passages of the full text |

[Kulkarni2022] does not support our interval directly, although #947 cites it for "intervals with
nominal coverage". Its interval is for the difference between two treatment groups, and it comes from
a permutation test. Tether draws an interval for one condition. That is why the coverage here is
tested and not only cited.

### Consequences

- Good: with 3 to 12 replicates the interval has the coverage that its label states, for a mean and
  for a share that is not near 0 or 1.
- Good: one method covers each statistic, and a resample reads no trace again.
- Bad: coverage is lower for a share near 0. In the same kind of test, a true share of 0.05 was
  covered in 0.91 to 0.92 of the data sets, and one of 0.02 in 0.81 to 0.86. The edges of a histogram are such bins. A
  bin that no molecule fills has an interval of zero width.
- Bad: coverage was 0.89 to 0.92 when the replicates differ with a strong skew. It was 0.93 to 0.96
  when they have very unequal numbers of molecules. A later paper than [Cameron2008]
  ([doi:10.1920/ps.ifs.2024.0794](https://doi.org/10.1920/ps.ifs.2024.0794), found in Scite, not
  read) says that intervals from clusters of unequal size are less reliable.
- Neutral: with 3 replicates the interval is wide, because `t` is 4.3. That is the honest answer from
  3 replicates.
- Neutral: each bin has its own interval. The band is not a statement about all bins together.
- Neutral: a plot reads one project, so its replicates are those of that project. The function takes
  the data of several projects when a plot does.

## Links

- [König2013]: König SLB, Hadzic M, Fiorini E, et al. BOBA FRET: bootstrap-based analysis of
  single-molecule FRET data. *PLoS ONE* 8:e84157 (2013).
  [doi:10.1371/journal.pone.0084157](https://doi.org/10.1371/journal.pone.0084157).
- [Lord2020]: Lord SJ, Velle KB, Mullins RD, Fritz-Laylin LK. SuperPlots: Communicating
  reproducibility and variability in cell biology. *Journal of Cell Biology* 219(6) (2020).
  [doi:10.1083/jcb.202001064](https://doi.org/10.1083/jcb.202001064).
- [Eisner2021]: Eisner DA. Pseudoreplication in physiology: More means less. *Journal of General
  Physiology* 153(2) (2021). [doi:10.1085/jgp.202012826](https://doi.org/10.1085/jgp.202012826).
- [Saravanan2020]: Saravanan V, Berman GJ, Sober SJ. Application of the hierarchical bootstrap to
  multi-level data in neuroscience. *Neurons, Behavior, Data analysis, and Theory* 3(5) (2020). PMID
  33644783; preprint [doi:10.1101/819334](https://doi.org/10.1101/819334).
- [Hesterberg2015]: Hesterberg TC. What Teachers Should Know About the Bootstrap. *The American
  Statistician* 69(4):371–386 (2015).
  [doi:10.1080/00031305.2015.1089789](https://doi.org/10.1080/00031305.2015.1089789).
- [Cameron2008]: Cameron AC, Gelbach JB, Miller DL. Bootstrap-Based Improvements for Inference with
  Clustered Errors. *Review of Economics and Statistics* 90(3):414–427 (2008).
  [doi:10.1162/rest.90.3.414](https://doi.org/10.1162/rest.90.3.414).
- [FieldWelsh2007]: Field CA, Welsh AH. Bootstrapping clustered data. *Journal of the Royal
  Statistical Society: Series B* 69(3):369–390 (2007).
  [doi:10.1111/j.1467-9868.2007.00593.x](https://doi.org/10.1111/j.1467-9868.2007.00593.x).
- [Kulkarni2022]: Kulkarni RU, Wang CL, Bertozzi CR. Analyzing nested experimental designs—A
  user-friendly resampling method to determine experimental significance. *PLoS Computational Biology*
  18(5):e1010061 (2022).
  [doi:10.1371/journal.pcbi.1010061](https://doi.org/10.1371/journal.pcbi.1010061).
