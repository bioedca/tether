<!--
SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
SPDX-License-Identifier: GPL-3.0-or-later
-->

# 0102 — A batch run stops at a step that needs a person, unless the recipe names a policy

- **Status:** accepted
- **Date:** 2026-11-14
- **Deciders:** bioedca (the rules are his decisions of 2026-11-14 on the cards of plan #890: B1 option C,
  B2 option B, B3 option A, B4 option A; issue #894)
- **PRD anchor:** §7.11 (FR-BATCH, the parity rule), §7.1 (low-confidence registration), §7.2 (correction states)
- **Milestone:** M14

## Context and problem statement

The parity rule of §7.11 says that each action of the application has a command-line route and a recipe step.
Some steps of the workflow need a person: in the application, a person looks at the evidence and approves. A batch
run has no person. Today `tether batch` has one rule of this type: a map above the RMS gate is kept with a flag
(`--policy warn`, the default) or the movie fails (`--policy fail`) (ADR-0014, ADR-0031). The correction pass of
`tether batch` uses the estimated factors with no approval at all.

Which steps need a person, what does a batch run do at each of them, and what does the store record? Issues
\#899 (the recipe runner), #918 (map commands), #925 (correction states), #939 (active fit) and #958 (deposit)
implement this contract.

## Decision drivers

- **Full batch compatibility** (§7.11): a run in the application can be done again with no window.
- **No silent approval.** The store must show who or what approved a step, and on which evidence.
- **No change for today's users.** `tether batch` keeps its flags, its exit codes and its default behaviour.
- **Publication cannot be undone** (§7.14, card B3), so no unattended route may publish.

## Considered options

- **A — A batch run always stops** at a step that needs a person. Safe, but a recipe can never run overnight.
- **B — A batch run always applies a built-in default.** This is the present `tether batch`, and it approves with
  no record that a person or a rule did it.
- **C — Stop by default; the recipe can name a policy for the step**, and the store records the policy.

## Decision outcome

Chosen option: **"C"** (card B1), because it keeps a run unattended only where the user wrote down the rule, and
the record says so.

### 1. The approval steps

There are four approval steps. Each step has an identifier, which the recipe, the store and the messages use, and
a subject.

| Step | What a person does in the application | Subject | Where it is built |
|---|---|---|---|
| `map.accept` | Accept a map with its quality record (FR-WORKFLOW-9, §7.1) | the map file and the movie | #918, #351 |
| `alpha.confirm` | Confirm the bleedthrough factor α of a condition (G03, BLEEDTHROUGH_REQUIRED) | the condition | #925, #930 |
| `gamma.approve` | Approve γ of a condition (G03, GAMMA_REVIEW) | the condition | #925, #930 |
| `fit.select` | Select the active fit in one score context (G04) | the analysis set and the score context | #939 |

(G03 calls α the bleedthrough factor; PRD Appendix B.1 gives the naming map.) A new approval step needs a change of
this record.

**Curation is not an approval step** (card B2). A recipe names the molecule filter as a recipe value. The default
is `not-rejected`: all molecules that do not have the label *rejected*, which includes molecules with no label. Each
result records the filter text. A recipe never applies ranker proposals as labels (§7.5).

**Publication is not an approval step and not a recipe step** (card B3). No policy can publish a deposit. The
recipe check refuses a recipe with a publish step, and there is no step identifier for publication.
`tether deposit publish` is a separate command that needs the deposit id (#958).

### 2. The default: stop with exit code 4

A run that comes to an approval step and has no policy for it **stops** before the step. It exits with code
**`4`**, and it writes one message to stderr that names the step, the subject, the report, the command that
approves and the command that continues. For example:

```text
tether run: stopped at approval step 'gamma.approve' for condition 'KJG_231027': the recipe has no policy for it.
  evidence: runs/gamma-KJG_231027.json (and .png)
  approve:  tether approve exp.tether gamma.approve --subject KJG_231027 --report runs/gamma-KJG_231027.json
  continue: tether run recipe.toml --resume
```

The work done before the stop stays in the project as checkpoints of stored jobs (#895). A later run with
`--resume` continues from the checkpoint and does not do that work again. `tether approve` is the command-line
route of the approval service command (#892); #899 adds it, because the runner is the command that must name it.
A step-specific route, such as `tether map create --accept` (#918), sends the same request.

Code `4` has this meaning in **every** `tether` command, and no command may use `4` for another meaning. Codes
`0`, `1` and `2` keep their present meanings. A run that stops at an approval step and also had a failed item
exits `1`, because a failure is the more urgent message; the stop is in the summary.

### 3. The form of a policy

A policy is a recipe value: `step`, `rule`, the values of the rule, and `otherwise`, which says what happens when
the rule does not approve. The text form follows the request format of the ADR of #892; the examples here use JSON.
**A policy in a recipe states every value**: the recipe check refuses a policy with a missing value. Thus a policy
has no hidden default and adds no tunable to §11.2.

| Step | Rules | `otherwise` |
|---|---|---|
| `map.accept` | `rms-gate`: approve when the RMS residual is at most `gate_px`; `no_residual` (`approve` or `stop`) says what to do with a map that has no measured residual, such as an imported `.tmap` without control points | `flag`, `fail` or `stop` |
| `alpha.confirm` | `estimate`: approve the estimated α when at least `min_qualifying_traces` molecules qualify; `value`: approve a given α with its `source` | `apparent`, `fail` or `stop` |
| `gamma.approve` | `estimate`: approve the estimated γ when at least `min_qualifying_traces` molecules qualify and γ is in `range`; `value`: approve a given γ with its `source` | `apparent`, `fail` or `stop` |
| `fit.select` | `best-score`: select the best score in the context of `family` and `score`; `model`: select the fit of `family` with `n_states` | `fail` or `stop` |

The meanings of `otherwise`: `stop` stops as in section 2 (exit `4`); `fail` fails the item (the movie or the
condition) and the run continues with the others (continue-on-error, exit `1`); `flag` approves the map with the
`low-confidence-registration` tag on each molecule (§7.1); `apparent` approves nothing, and the condition stays in
apparent E (G03 BLEEDTHROUGH_REQUIRED or CALIBRATION_BLOCKED, §7.2).

One example for each step:

```json
{"step": "map.accept", "rule": "rms-gate", "gate_px": 0.5, "no_residual": "stop", "otherwise": "flag"}
{"step": "alpha.confirm", "rule": "value", "alpha": 0.07, "source": "donor-only sample of 2026-10-02, donly.tether", "otherwise": "stop"}
{"step": "gamma.approve", "rule": "estimate", "min_qualifying_traces": 10, "range": [0.5, 2.0], "otherwise": "stop"}
{"step": "fit.select", "rule": "best-score", "family": "vbconhmm", "score": "elbo", "otherwise": "stop"}
```

`best-score` ranks only inside one score context (#939). The recipe check refuses `best-score` for a family that
has no score (K-means).

### 4. What the store records

The store records each approval, by a person or by a policy:

- `step` and `subject`;
- `by`: `person` or `policy`;
- for a person, the name, read in the same way as the `labeler` of a curation label (`default_labeler()`, or
  `--by` on `tether approve`); for a policy, the policy text exactly as the recipe gives it;
- the identity of the recipe: the SHA-256 of its text and its schema version. An approval by `tether approve`
  of a run that a recipe stopped records the identity of that recipe, read from the checkpoint of the stopped
  run (#895). Only an approval that no recipe run asked for, in the application or by `tether approve`, records
  none;
- the time, in UTC, ISO 8601;
- the report that was the evidence (card B4): its JSON and its PNG images, each with its SHA-256. An approval with
  no report is refused. For a policy, the run makes the report with the same code as the review page.

A policy that does not approve (`apparent`, `fail`, `stop`) records no approval. The run log records the result of
the rule. The layout of the record is additive (§5) and the first implementing pull request fixes it, with
`scripts/dump_schema.py --check`.

### 5. The present rule of `tether batch` is a policy

`tether batch` never stops at an approval step and never exits `4`. It runs with an implicit policy that gives
its present behaviour:

| Step | `--policy warn` (default) | `--policy fail` |
|---|---|---|
| `map.accept` | `rms-gate`, `gate_px` = the §11.2 RMS gate, `no_residual: approve`, `otherwise: flag` | the same, `otherwise: fail` |
| `alpha.confirm`, `gamma.approve` | `estimate` with the §11.2 `min_qualifying_traces` and no `range`, `otherwise: apparent` | the same |
| `fit.select` | not reached: `tether batch` makes one fit for each movie | the same |

`no_residual: approve` keeps today's rule for an imported `.tmap` with no control points: its residual is not a
number, so it is not over the gate, and it gets no flag (ADR-0014). The default behaviour of `tether batch` does not
change: the same flags, outputs, tags, exit codes and
`/settings/batch` stamp. When the record of section 4 exists, `tether batch` also writes it, with the implicit
policy as the policy text, so that its approvals have the same record as the approvals of a recipe.

### 6. The name of a person in a copy for sharing

The name of a person who approved is personal data of the same type as the `labeler` of a label
(`docs/privacy.md`). The export of a copy for sharing (#620) replaces it with the same stable alias that it gives
to the labeler: one person has one alias in the labels and in the approvals of the copy. A policy approval has no
person name, and the copy keeps its policy text.

### Consequences

- Good: a recipe can run with no person, and only where the user wrote the rule down. Each approval says who or
  what approved, and on which evidence.
- Good: one exit code, `4`, says "a person must act" for every command, so a script can tell it from a failure.
- Bad / trade-off: a recipe with no policies stops at each approval step. That is the safe default (card B1).
- Bad / trade-off: a policy makes the run depend on values that the user writes, and a bad value approves bad
  evidence. The report and the record keep the evidence, so a person can check the approval later.
- Follow-up: #899 adds `tether run`, `--resume`, `tether approve`, the recipe check and the tests of exit `4`;
  #918, #925 and #939 add the steps; #958 makes publication a separate command; #620 adds the alias.

## More information

- PRD §7.11 (the parity rule and cards B1 to B4), §7.1, §7.2, §7.13, §7.14; plan #890.
- ADR-0014 (the RMS gate and the over-gate branch), ADR-0031 (batch supervision), ADR-0068 (one project holds one
  experiment).
- The exit codes are in [the command-line reference](../cli.md#exit-codes).

## Amendment, 2026-12-23 — a resume goes on past a correction step that a person repaired (#1878)

**The problem.** A `correct run` step fails when the pass corrects no molecule (#656). A person
repairs the project with `tether correct override`. On `--resume` the runner ran the pass again, and
the pass refuses a project with manual factors, because it would relabel them as estimated. An
approved correction version refuses the pass too. So the later steps of the recipe could never run.

**The decision** (the maintainer, desk card `b4-1878-recipe-resume`, 2026-12-23, option "count").
`--resume` counts a failed `correct run` step as completed, and does not run the pass again, when:

- the project records no correction failure (PRD §7.2), and
- the project holds an override or an approval that a person stored after that failed attempt.

In each other case the step runs again. The provenance guard of the store does not change.

**How it is read.** The attempt is the latest job of the step in the run that `--resume` continues,
stored `failed`. The override and the approval are transitions of the correction state (ADR-0131):
*sourced override*, *confirm bleedthrough factor* with a γ (the same override in
BLEEDTHROUGH_REQUIRED) and *approve*. Each holds the person and the time, which must be later than
the end of the attempt. A transition by a policy does not count. An `alpha.confirm` approval alone
does not count either: it approves no γ and does not refuse the pass, so the step can run again.

**What is recorded.** Nothing new. The job of the step stays `failed`, because its pass did fail, and
each resume reads the condition again from the project. The run output and the plan of `--dry-run`
name the record: the values' source or the version, the person and the time.

**Not chosen:** an option of `tether run` that names the step to pass over, and no change at all
with a new recipe for the later steps.

## Amendment, 2026-12-25 — `fit.select` selects one candidate of a model scan (#939)

**The problem.** Section 1 names the subject of `fit.select` as "the analysis set and the score context". A
version of an analysis set has one active fit for its shared model and one for each condition that is fitted
separately (PRD §7.4; the maintainer, desk card `b4-condition-fits-active`, 2026-12-24, option "each"). The
family and the score belong to the fit that is selected, not to the thing that needs a fit. And a recorded
approval names a step and a subject, but not which fit a person chose.

**The subject.** The subject of `fit.select` is the version of the analysis set and the part of it that was
fitted: `<set_id>/v<version>` for the shared model, and `<set_id>/v<version>/<part>` for one condition or
condition group. A new version has a new subject, so it needs a new selection. A selection checks the data of
its own candidate only, so it does not need the linked projects of the other conditions.

**What is recorded.** A selection writes two rows in one step: the approval of section 4, and a row of
`/settings/active_fits` with the version, the part, the name of the candidate and the time of the approval.
The latest row of a version and part is the active fit. The name of a person is only in the approval, so
section 6 needs no change. The dataset is additive and append-only, and `SCHEMA_VERSION` does not change.
The evidence is a JSON report of every candidate of that version and part: its context, its score, its rank
in that context, and each reason that it has no rank or is stale. No later report replaces the evidence of a
selection or of an approval: it gets the next free name, such as `fits-2.json`. A recipe names one report path,
and it can select more than once, so a refusal would stop it for good.

**`tether approve … fit.select` selects nothing.** It names no fit. A run that stopped at this step continues
after a person selected a candidate, and stops again after an approval alone. The command that selects one is
\#944.

**The score context.** Two fits have one score context when these are equal:

- the model family;
- the type of the score;
- the version of the analysis set and the fitted part;
- the data of each fitted molecule: its traces, its window and its factors. A version of an apparent set does
  not record the traces, so they can change with no new version, and a later scan then fits other values;
- the range that the fit clipped the FRET values to. tMAVEN replaces the values outside that range before it
  fits, so two ranges are two sets of data, and their scores cannot be compared.

A request to rank fits of two contexts is refused with what differs. A family with no score (k-means) has no
rank in any context. A raw likelihood is shown, but it has no rank, because it does not fall as states are
added. The capability record of a family
(`tether.analysis.capabilities`, #938) says which kind it is.

**How a policy selects.** It reads the current candidates of the version and part; a stale one takes no part.

- `best-score` takes the best score of `family`. When the candidates of the family are in more than one
  context, for example two clip ranges, the rule approves nothing, also when only one of them has a score.
  Equal scores give the fit with fewer states.
- `model` takes the fit of `family` that a scan made for `n_states`. When there are several, it takes the best
  score of their context, and approves nothing when they have more than one context or no score.
- When the rule approves nothing, `otherwise` applies as in section 3.
- When the version and part already have an active fit that is current, the step is approved, and the policy
  does not replace the choice. A stale active fit approves nothing.

For `vbfret` the score is the sum over the molecules of the best score of each one up to the state count. More
states seldom lower it, so `best-score` tends to the largest count of the scan. `model` is the better rule for
that family.

**Not chosen:** the candidate name as part of the subject, because then no reader could ask whether a version
has its approval; and a new field in the approval record, because the other three steps have no use for it.

## Amendment, 2027-01-02 — a step fails when its command alone ends with a problem (#2654)

**The problem.** Three commands finish with a result that has a problem, and alone they end with an exit code
that is not `0`. As a step of a recipe, each of them was `done`, and the next steps ran:

- `correct run` that withheld a factor of some molecules (exit `3` alone);
- `map check` with a map that cannot register the movie (exit `1` alone);
- `open-composition` with a series that cannot be drawn, or a plot that cannot be drawn in corrected E or with
  rates in s⁻¹ as it was saved (exit `1` alone).

So a recipe could fit molecules of one condition in apparent E beside corrected ones, and say nothing.

**The decision** (the maintainer, desk card `a5-2654-recipe-steps`, 2027-01-01, option "stop-all"). Each of the
three steps ends as `failed`, and the recipe stops there with exit code `1`. `tether run` prints the lines that the
command prints alone. The exit codes and the stdout of the commands alone do not change. A flagged movie of a
`batch` step stays a warning, because the policy of that step accepted it (section 5).

**What is kept.** A pass that withheld a factor keeps its corrections of the other conditions. Its job is stored
`failed`, as for a total failure, so **Save as recipe** leaves it out.

**When a resume goes on past `correct run`.** The rule of 2026-12-23 asked whether the project records a
correction failure. That is a question about the whole project: it does not see a condition of which only some
molecules were withheld, nor any condition after an approval. So a record for condition A could let the run go on
while condition B still had a withheld factor. The step now counts as completed when all of these are true:

- no molecule with frames carries the method `apparent-E (corrections unavailable)`, in any condition;
- the project records no correction failure;
- after that failed attempt, a person stored an override or an approval, or applied an approved version.

The last of these records is new in the rule. An approval alone leaves the withheld molecules at apparent E until
the version is applied. A resume between the two runs the step again, so the approval is then older than the
latest attempt, and only the application is later.

In each other case the step runs again. When new evidence gave the condition its factors and no person stored a
record, the pass runs again and completes the step. It gives the other molecules the same corrections as before.

**Apparent E by choice.** No command chooses apparent E for one condition. The choice
for the whole project is the field `apparent_e_only` of the step. A choice for one condition is left to #2658, which
adds the policies of `alpha.confirm` and `gamma.approve` with `otherwise: apparent` (section 3).

**Not chosen:** a step that is `done` with a warning, because the later steps would use the result; and a stop with
exit code `4`, because these steps are not approval steps.

## Amendment, 2027-01-02 — a recipe confirms α and approves γ with a policy (#2658)

**The problem.** Section 3 gives the policies of `alpha.confirm` and `gamma.approve`, and no command of a recipe
reached the two steps. A recipe refused `correct bleedthrough`, `correct approve` and `correct apply`, because each
of them records a person. Three questions were open: what one step asks when a project has several conditions, what
`apparent` writes, and what `tether approve` alone does here.

**The steps.** `correct bleedthrough` reaches `alpha.confirm`, and `correct approve` reaches `gamma.approve`. In a
recipe each takes only the project and, when it is wanted, one `condition`. With no `condition`, the step asks for
each condition of the project, in the order of the molecules. The factor comes from the policy, so the recipe check
refuses a field that says what a person decided. `correct apply` is no approval step. It applies the version that is
approved already, and its `policy` field holds the text of the rule, as for `finish-review`.

**How a policy decides.** No estimator runs, and no estimate changes.

| Rule | `alpha.confirm` | `gamma.approve` |
|---|---|---|
| `estimate` | confirms the stored estimate of the leakage pass | approves the stored γ of the γ pass |
| `value` | confirms the given α, with the source `manual` and the text of the policy as its reference | gives the molecules of the condition the confirmed α and the given γ as manual factors, and approves them |

- A `value` policy gives one factor, which is measured for one condition. So in a project with several conditions
  the step must name its `condition`, or it fails.
- An α outside the valid range is not approved, and `otherwise` applies.
- The γ pass gives a qualifying molecule its own γ, and each other molecule the median of its condition. The
  `range` is for that median, which is the γ that the report shows for the condition.
- `gamma.approve` also needs the confirmed α of the condition. For `estimate`, each of its molecules must carry
  that α, as for an approval by a person. Where that is not so, the rule does not approve, and the message gives
  the reason.
- A condition whose α is confirmed already keeps it. A policy does not replace the decision of a person.

**What is recorded.** Each condition that the rule approves gets its approval (section 4), with `by: policy`, the
policy text, the recipe and a new report. Who set and who confirmed the factor is the policy too, never a person. A
correction version is frozen when each condition of the project has its approval of γ. A later step of the same
recipe counts an earlier approval of γ only while the rule of that approval still approves the γ of the molecules.

**What `otherwise` does.** `stop` and `fail` are those of section 3. With `fail`, the step asks for the other
conditions first, and then it fails. `apparent` keeps the molecules of that one condition at apparent E by choice:
they get the method `apparent-E (user toggle)` and keep their α and γ. It stores no approval and no transition, and
it changes no other condition.

- A withheld factor of a condition that is there by choice is repaired for that condition only. So the resume rule
  of `correct run` (#2654) still sees a withheld factor of another condition.
- **No version is then frozen.** A version needs α and γ of each condition of the project (#1761). So while one
  condition is at apparent E by choice, `correct approve` approves γ of the other conditions and freezes nothing.
  `correct apply` has nothing to apply: the step is done, writes nothing and says so. The project has no corrected E
  that is approved.
- With no policy, a person then has no version to approve. So the step does not stop: it is done, approves
  nothing and says so.
- A later correction pass over the project ends the choice.

This replaces the paragraph "Apparent E by choice" of the amendment before it. A command with which a person
chooses apparent E for one condition is not part of this decision.

**`tether approve` alone approves no factor.** It names a step and a subject, and no value. So at these two steps
the run prints `tether correct bleedthrough` or `tether correct approve`, and after `tether approve` alone it stops
there again. The record of a person who used the printed command names the recipe that stopped.

**Not chosen:** a version of only the approved conditions, because the corrected review and the analysis read one
version for the project; a policy that runs the leakage or the γ pass again, because the numbers of a recipe must be
those of the pass that the user sees; and the approval of γ for the whole project in one record, because section 1
gives each condition its own.
