<!--
SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
SPDX-License-Identifier: GPL-3.0-or-later
-->

# 0165 — Free tags share the frozen tags fields, and each edit is logged in `/settings/tag_audit`

- **Status:** accepted
- **Date:** 2026-12-11
- **Deciders:** bioedca (issue #634, approved in the Sprint A3 charter #1850; the ADR question
  settled in grooming on 2026-12-11; desk card `a3-fence-634-adr`, option "allow"); decision 8
  changed on 2026-12-23 (issue #1869, approved in the Sprint A4 charter #2160; desk card
  `a4-approve-charter`); decision 9 changed on 2026-12-24 (issue #2199, approved in the same
  charter; desk card `a4-2199-overwrite-curation`, option "refuse")
- **PRD anchor:** §5.1 (`/molecules.tags`, `/conditions.tags`, `/settings`), §7.6 (FR-ANNOTATE,
  free tags)
- **Milestone:** M16
- **Issue:** [#634](https://github.com/bioedca/tether/issues/634)

## Context and problem statement

PRD §7.6 asks for free tags beside the structured condition fields. A curator wants to mark a
molecule *revisit* or *figure 2 candidate*, and a condition *pilot*, from the application.

The M0 schema already has a place for them. `/molecules.tags` and `/conditions.tags` are frozen
UTF-8 string fields. A value is comma-joined, and `tether.analysis.query` splits it on `,`. But
the molecule field is not empty today: the pipeline writes two tags into it.
`low-confidence-registration` marks a registration fit over the confidence gate, and
`round-trip-unavailable` marks every molecule of an analysis-only import. Each is provenance,
which a reader of the project trusts.

The per-molecule setters of #358 write an audit row for each change, in
`/settings/molecule_audit`. That dataset has a field for a category and for a window, and none
for a tag.

So four questions are open. Where do the user's tags live? What may a tag contain? How do the
user's tags and the pipeline's tags share one field? Where is a tag edit recorded?

## Decision drivers

- **Additive data, no structural change.** The schema is additive-only after M0 (ADR-0005). A
  fresh store, the golden manifest and `SCHEMA_VERSION` stay as they are.
- **Readers that exist keep working.** The query filter, the molecule-table export and every
  script that splits the field on `,` read a curator's tag as they read a pipeline tag.
- **Provenance stays true.** A pipeline tag says how the molecule was made. A curator must not
  remove it, and must not write one that the pipeline did not write.
- **A tag is not a label.** The ranker, the curation filter and the analyses read
  `curation_label`, `/labels` and `category`. A tag must not enter any of them (PRD §7.6; #634
  acceptance criteria).
- **Every edit is recorded**, as each earlier curator edit is (ADR-0104, ADR-0121, ADR-0126,
  ADR-0131), with who, when and the application version.
- **Recovery, not atomicity.** HDF5 `r+` is not transactional, so the write order decides what a
  crash leaves (the ADR-0023 ordering).

## Considered options

1. **The frozen fields, and a new append-only log `/settings/tag_audit`** for the edits of
   molecules and of conditions together.
2. **A new dataset of the user's tags only**, for example `/molecules/user_tags`, keyed by
   `molecule_id`, so the pipeline field stays the pipeline's.
3. **The frozen fields, logged in `/settings/molecule_audit`** by putting the tag in its
   `reason` field.
4. **A new field `tag` in the `/settings/molecule_audit` dtype.**

## Decision

Option 1.

1. **Where.** A curator's tags go into the frozen `/molecules.tags` and `/conditions.tags`
   fields, comma-joined, as extraction writes them. A new tag goes after the tags that are
   there. A tag that is there already is not added again. The order of the other tags does not
   change.
2. **What a tag may contain.** A tag is whitespace-stripped and must not be empty. A tag with a
   comma is refused, because the comma is the separator of the field. A tag with a control or
   format character, or a line or paragraph separator, is refused too; the zero-width joiner and
   non-joiner are allowed. The setter refuses before any write, and the application shows the
   reason. There is no length limit and no vocabulary.
3. **The pipeline tags.** `PIPELINE_TAGS` in `src/tether/project/molecule_edits.py` holds the
   two tags above, and a test keeps it equal to their constants. A curator can neither add nor
   remove either one, on a molecule or a condition. The application shows them, with their
   buttons off.
4. **The log.** A resizable 1-D compound dataset `/settings/tag_audit`, created on the first tag
   edit (the `/settings/molecule_audit` idiom). It is append-only. One row records each changed
   row: `event` (`add_tag` | `remove_tag`), `target` (`molecule` | `condition`), `molecule_id`,
   `molecule_key` (both `""` for a condition), `condition_id`, `tag`, `old_tags`, `new_tags`,
   `labeler`, `timestamp`, `reason` and `app_version`. An edit that changes nothing writes no
   row.
5. **Write order.** The audit row first, then the field. A crash between the two leaves an
   orphan audit row, never an unrecorded change.
6. **Independence.** A tag write changes only the `tags` field. It does not touch `/labels`,
   `curation_label`, `category`, the feature cache or the correction state. A molecule tag write
   holds `WINDOW_WRITE_GUARD`, as the category and window writers do (#1484), because all three
   rewrite a whole `/molecules` row.
7. **The writers.** `add_molecule_tag` and `remove_molecule_tag` in `tether.project.molecule_edits`,
   `add_condition_tag` and `remove_condition_tag` in `tether.project.conditions`. The application
   calls them through service functions in `tether.services.curation`, which check the
   single-writer lock as the `Project` setters do (§5.4). They are not registered as commands
   yet.
8. **Generations.** A curator's tags move with the molecule. A re-extraction
   (`write_generation`, ADR-0136) gives a molecule that did not move its curator tags, together
   with its key, label, category and window. The pipeline tags come from the new extraction only,
   and the curator's tags go after them. A molecule that moved, or is new, gets no tag from an
   old row. The carry writes no row in `/settings/tag_audit`: it is not an edit, and
   `carried_keys` records it, as it does for the category. The earlier tags also stay in the
   archived generation and in the log. This is the rule since issue
   [#1869](https://github.com/bioedca/tether/issues/1869). Before it, a new generation started
   with the pipeline's tags only.
9. **A tag edit is history for `tether batch --overwrite`.** With `--policy fail --overwrite`, a
   batch run extracts a movie again when its saved extraction is over the registration gate. It
   does not replace that project when its `/settings/tag_audit` has a row, as it does not when
   its `/settings/molecule_audit` has one (issue #1869). The same is true, under each policy, for
   an output with no saved extraction, such as an analysis-only import. When that output holds
   labels, tags or an audit log, the movie fails and the project does not change. An output that
   Tether cannot check fails too. An output with no curation is replaced. This is the rule since
   issue [#2199](https://github.com/bioedca/tether/issues/2199). Before it, `--overwrite`
   replaced an output with no saved extraction, and did not look at its curation.

## Consequences

- `SCHEMA_VERSION` and the golden manifest do not change. A project written before this change
  has no `/settings/tag_audit` and reads as having no tag edits; nothing needs migrating.
- The query filter (`query_molecules(tags=...)`) and the molecule-table export's `tags` column
  read a curator's tags with no change of their own.
- A subset export copies `/settings` verbatim, so the log of every tag edit travels with every
  subset, as `/settings/molecule_audit` does. Its `labeler` field is a name field, so the
  export's curator aliases cover it.
- A tag set in a split file does not come back with the merge-back of its labels: the merge-back
  copies curation labels only. That is unchanged by this decision.
- A reader that wants only the curator's tags subtracts `PIPELINE_TAGS`.
- A curator who re-extracts a movie tags again only the molecules that did not keep their key.
  The archived generation and the log show the earlier tags of the others. A test pins this
  rule, so a change of it is deliberate.
- A generation that an earlier build wrote without the tags does not get them back. Its
  archived generation and the log hold them.

## Pros and cons of the other options

- **A new dataset of the user's tags.** It keeps the pipeline field pure, but every reader would
  need to read two places, and `query_molecules(tags=...)` would miss the user's tags. PRD §5.1
  already names `tags` as the field for free tags.
- **The `reason` field of `/settings/molecule_audit`.** No structural change, but a tag would be
  free text inside a field whose meaning is a reason, and a reader could not tell a tag edit from
  a category edit with an odd reason. Its `event` vocabulary is closed.
- **A new field in the `/settings/molecule_audit` dtype.** A project that has the dataset already
  could not take rows of the new dtype, so it would need a migration of that dataset.
