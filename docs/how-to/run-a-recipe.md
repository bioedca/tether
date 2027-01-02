---
description: "Save what you did to a project as a recipe file, and run it again with no window on a new copy of the inputs."
---

# Run a recipe again with no window

## Who this page is for

You made a project once, in the desktop application or with `tether run`. Now you want to
do the same work again, on new movies, with no display, or for a colleague. A
**recipe** is a file that lists the requests that made the project,
and `tether run` runs them again.

## Before you start

- A terminal where the `tether` command runs
  ([Command line](../cli.md#launching-tether-after-an-installer-install)).
- The input files the recipe names, such as the movies. A recipe names files, it does not hold
  them.
- For **File → Save as recipe…**, a project whose work ran as stored jobs. A recipe run
  stores them. A project made by `tether extract` or `tether batch` alone has none yet.
  The application then says so.

## 1. Look at a recipe

A recipe is a JSON file. This one extracts a movie and then fits the project:

```json
{
  "format": "tether-recipe",
  "version": 1,
  "steps": [
    {
      "command": "extract",
      "version": 1,
      "fields": {"movie": "movies/m01.tif", "output": "m01.tether"}
    },
    {
      "command": "idealize",
      "version": 1,
      "fields": {"project": "m01.tether", "method": "vbconhmm", "seed": 7}
    }
  ]
}
```

Each step is one request, as the [command-line reference](../cli.md#service-commands) shows
it. It names the command, the version of its request, and its fields. A field that a step
leaves out takes its default. Tether writes the analysis settings and leaves runtime selection
to the computer that runs the recipe. A relative path starts at the folder of the recipe file. Here,
`movies/m01.tif` is in the `movies` folder beside the recipe.

For idealization, Tether uses the local sidecar installation or the interpreter you select
with `TETHER_SIDECAR_PYTHON`. Remove any `sidecar_python` path from an older recipe before
running it.

## 2. Check it before it runs

```console
tether run recipe.json --dry-run
```

This prints each step, its files, the project that stores its job, and each step that needs
a person. It changes nothing. A recipe that is not valid is refused before anything runs, with
the step and the reason. A wrong field or value, a publish step, or a policy
with a value missing is refused.

## 3. Run it

```console
tether run recipe.json
```

Each step runs as a job stored in the project it writes. If a step fails, the run stops there
with exit code `1`. Fix the cause, and continue from that step:

```console
tether run recipe.json --resume
```

A step also fails when its command finds a problem in the result. For example, a `correct run` step
fails when Tether withheld a correction factor for some molecules. They stay at apparent E, and the
corrections of the other conditions are kept. The reason is on stderr. Correct the condition
([Apply corrections](apply-corrections.md)) before you continue. The
[command-line reference](../cli.md#tether-run) lists these steps.

`--resume` starts with the first unfinished step of the latest run. It runs all later steps
again. The checkpoint also remembers completed steps that write no project, such as a map.
A changed recipe starts from its first step.

## 4. When a step needs a person

Some steps need a person: accepting a map, confirming the bleedthrough factor α, approving γ,
and selecting the active fit. A recipe can name a **policy** for such a step. A policy is a
rule with every value written down. The project then records that the policy approved the
step. With no policy, the run stops with exit code `4` and prints what to do next:

```console
tether approve exp.tether gamma.approve --subject KJG_231027 --report runs/gamma-KJG_231027.json
tether run recipe.json --resume
```

The approval records your name, the report it was based on, and the recipe that asked for it.
For the active fit, an approval alone is not enough: a person must select one of the fits
([active fits](../reference/tether-format.md#active-fits)). The run then prints a
[`tether scan select`](../cli.md#tether-scan-select) command and the names of the candidates.
Write one of the names in the place of `CANDIDATE`, and run the command.

To confirm α, an approval alone is not enough too, because it names no value. The run prints a
[`tether correct bleedthrough`](../cli.md#tether-correct-bleedthrough) command that confirms the
estimate in the report. Look at the report before you run the command.

To confirm α with no person, give the step a policy. This step confirms the estimate of each
condition that at least 10 molecules support. At any other condition, the run stops:

```json
{
  "command": "correct bleedthrough",
  "version": 1,
  "fields": {"project": "exp.tether"},
  "policy": {"step": "alpha.confirm", "rule": "estimate", "min_qualifying_traces": 10, "otherwise": "stop"}
}
```

Three commands reach an approval step now. `map` can stop to accept a map, `correct bleedthrough`
to confirm α, and `scan select` to select the active fit.

## 5. Save a recipe from the application

Open the project and choose **File → Save as recipe…**. The recipe holds the request of each
completed job of the project, in the order the jobs completed. Each path is relative to the folder you save it
in. Keep the recipe beside the inputs, copy the folder, and `tether run` makes the same project
in the copy.

The recipe leaves out the job that calculates the checksums of the source files. `tether run` has
no step for it. The new project keeps the checksum that the extraction records for each movie. A source of another kind has no checksum there, and
[`tether package check`](../cli.md#tether-package-check) then names it as not verified.

### What a recipe holds of a model scan

A [model scan](../cli.md#tether-scan) stores one job for each fit. The recipe holds one `scan run`
step for the whole scan, at the place of its first stored fit. The step names the analysis set and
its version, the conditions, the model families and the state counts. It also names every setting
and the seed. So the step makes the same fits with the same settings and seed.

- **A fit that was not stored is not in the recipe.** It failed, was cancelled, or did not start.
  To have it in the recipe, run [`tether scan retry`](../cli.md#tether-scan-retry) first.
- **A scan can become more than one step.** This occurs when its stored fits do not have each state
  count for each family and condition. The steps together make exactly the stored fits. The state
  counts of one family and condition stay in one step.
- **The step needs the frozen version.** The step does not freeze an analysis set. Run the recipe on
  a copy of the project that has the same version as its latest one. In any other project, the run
  stops at this step, and the message says why. A scan of an earlier version is also a step.
  Remove that step from the recipe before you run it.
- **The name of a candidate can differ.** A name that is taken gets a number at its end, such as
  `_2`. A fit that was not stored also takes a name, and it is not in the recipe. So find the new
  candidate by its condition, its family and its state count.
- **The limits of the sidecar are not in the step.** To change the time limit, add
  `sidecar_timeout` to the fields of the step.
- **A scan does not select an active fit.** Add a `scan select` step with a `fit.select` policy
  after it. The policy names the family, not the candidate, so a new name does no harm.

## 6. Check what a recipe holds before you share it

A recipe holds the requests and nothing else: no movie data, no traces, no account secret.
Tether refuses a recipe with a field that names a secret. A recipe includes input and output
paths and analysis settings. Paths can reveal a user name or folder layout.
Read the file before you share it.

A recipe never publishes.
It can make and upload a deposit draft, and publishing is a separate command.
