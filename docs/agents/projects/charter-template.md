<!--
SPDX-FileCopyrightText: 2026 The Tether Authors
SPDX-License-Identifier: GPL-3.0-or-later
-->

# Charter template

Copy the block below into a new issue opened through `bioedca`, titled
`Sprint <id>: <name>`, and replace each `<...>`. Keep the marker line as it is: the dashboard and
the fence check find a charter by it ([README](README.md)).

Write `#N` only for the charter's own issues. Both tools read every `#N` in the body as one of
them, so name the sprint it runs beside by its id, not by its issue number. The fence check reads
the `Fence` section as one glob per bullet, in backticks.

```markdown
<!-- tether-sprint-charter -->

### Goal

<One sentence: what is true when this sprint ends.>

### Issues

- #<N> <title>
- #<N> <title>, after #<N>

### Fence

- `<path/glob/**>`
- `<path/to/file.py>`

### Hot spots held

<The hot spots from the sprint map this sprint holds, or none.>

### Runs beside

<The sprint ids of the other lanes in this wave, or solo.>

### Exit criteria

- Every issue above is merged or returned to the pool with a note.
- Every follow-up issue of the sprint is in this charter or has a place on the sprint map.
- <Anything else that must be true.>

### Budget

- Days: <3 to 5>
- Thread plan: <which issues start at once, and which wait for which>
- Greptile credits planned: <N>
- CodeRabbit reviews planned: <N>
```
