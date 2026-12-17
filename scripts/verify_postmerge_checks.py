# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""Decide whether a tagged commit's post-merge required checks allow a release (issue #266).

This is the decision half of ``release.yml``'s *Require green post-merge checks* step. The
workflow step is fetch-and-pipe only: it dereferences the tag, fetches the tagged commit's
check runs from the Checks API and hands them here together with the raw publish mode. This
script owns both the *verdict* (which required contexts violate) and the *disposition*
(whether a violation is fatal), so both are exercised by offline unit tests
(``tests/test_verify_postmerge_checks.py``) rather than only by a live release —
``release.yml`` itself cannot run in the local gate matrix, and an untested
workflow-embedded comparison is the same fail-open class as the gap this guard closes.

Disposition contract (the exit status IS the disposition):

* ``--publish-mode true``  — a violation is fatal: exit non-zero, one ``::error::`` per
  violating context naming the context and the 40-hex commit.
* ``--publish-mode false`` — the same input is advisory: exit 0, one ``::warning::`` per
  violating context, plus a ``$GITHUB_STEP_SUMMARY`` verdict.
* any other value          — exit non-zero naming the unrecognised mode. Never fall through
  to advisory: an expression upstream that produced ``True`` or an empty string must fail
  the job loudly instead of blessing a red release.
* an empty record stream   — exit non-zero in BOTH dispositions: no records is a failed or
  truncated fetch, not a verdict, so it is the one case where advisory mode still fails.

Why no aggregate (e.g. "every check run at this commit is green") can substitute: on a tag
push, ``release.yml``'s own ``verify tag`` check run is ``in_progress`` on that same commit
while this guard executes, so an all-runs-green aggregate can never be true. The guard
therefore evaluates exactly the required contexts it is handed, one verdict each.

The interpreter is the bare ``ubuntu-latest`` runner Python — the ``verify`` job provisions
no environment — so this module imports the standard library only (contract-tested with
``ast`` against ``sys.stdlib_module_names``).
"""

from __future__ import annotations

import argparse
import json
import os
import sys

#: The one exemption: ``ci.yml``'s ``commitlint`` job carries
#: ``if: github.event_name == 'pull_request'``, so on every push to ``main`` it reports
#: ``skipped`` — requiring ``success`` there would block every release forever. It is a
#: required context all the same, so it stays in the committed list with ``skipped``
#: accepted for it and for nothing else.
_SKIPPED_OK = frozenset({"commitlint"})

_ACCEPTED = frozenset({"success"})

#: The job that a workflow run on `main` reports when it rested on the result of the merge-queue
#: candidate with the same tree instead of running (#1908, ADR-0173). A tagged commit needs a full
#: run of its own, so a required context whose workflow run (its check suite) holds this job, with
#: any conclusion but ``skipped``, is a violation here. A re-run of that workflow run never
#: reuses, so it gives the full run.
REUSED_MARKER = "reused result"

#: The check-runs endpoint considers only the 1000 most recent check suites on a ref
#: (docs.github.com/en/rest/checks/runs — a property of the endpoint, not of its
#: ``filter`` parameter), and the scheduled reaper/triage workflows pile suites onto
#: whatever commit is the `main` tip. Beyond the window, a required context's original
#: suite can age out and read as never-reported. That stays a violation — fail-closed —
#: but the message must say WHY, or the operator faces a false "never reported" with no
#: visible cause.
_SUITE_WINDOW = 1000


def parse_contexts(raw: str) -> list[str]:
    """The required-context list: one name per line, blanks and ``#`` comments dropped."""
    contexts: list[str] = []
    for line in raw.splitlines():
        name = line.strip()
        if name and not name.startswith("#"):
            contexts.append(name)
    return contexts


def parse_records(stream: str) -> list[dict]:
    """Flatten a check-run record stream into a list of run dicts.

    ``gh api --paginate`` on ``/commits/<sha>/check-runs`` emits one JSON page object per
    page, concatenated (``{"total_count": …, "check_runs": […]}{"total_count": …}``), so a
    single ``json.loads`` cannot read it. Decode value-by-value and accept every shape a
    caller might reasonably pipe: page objects, bare run objects, or arrays of either.
    """
    decoder = json.JSONDecoder()
    values: list = []
    index = 0
    length = len(stream)
    while index < length:
        while index < length and stream[index].isspace():
            index += 1
        if index >= length:
            break
        value, index = decoder.raw_decode(stream, index)
        values.append(value)

    runs: list[dict] = []
    for value in values:
        if isinstance(value, list):
            values.extend(value)
        elif isinstance(value, dict) and "check_runs" in value:
            runs.extend(run for run in value["check_runs"] if isinstance(run, dict))
        elif isinstance(value, dict):
            runs.append(value)
    return runs


def _recency_key(run: dict) -> tuple[str, str]:
    """Sort key under which the LAST element of a sorted run list is the deciding run.

    The Checks API's default ``filter=latest`` dedupes only *within* a check suite — a
    re-run legitimately supersedes its failure there — but one context can still carry runs
    in several suites (the nightly ``schedule`` and the ``push``, proven at ``e70a12c4``),
    so cross-suite recency is applied here: the most recently STARTED attempt is the
    deciding run, ``completed_at`` as tiebreak. Ordering by completion instead would let an
    older attempt that merely finished later outvote a newer, quicker failure — and ranking
    every unfinished run above every finished one would let a single stale straggler block
    forever, however many newer attempts completed after it. Whether the deciding run has
    finished is ``evaluate``'s question, not this key's: an unfinished NEWEST attempt still
    blocks, fail-closed. GitHub stamps ``started_at`` when it creates a check run, so the
    field is present in practice; a run without one sorts oldest rather than crashing.
    """
    return (
        str(run.get("started_at") or ""),
        str(run.get("completed_at") or ""),
    )


def deciding_run(runs: list[dict], context: str) -> dict | None:
    """The run that decides ``context``, by ``_recency_key``, or ``None`` when it has none.

    The merge queue (``scripts/merge_queue.py``, #1268) imports this and ``accepted`` so
    that a candidate and a release are judged by one rule.
    """
    named = [run for run in runs if run.get("name") == context]
    return max(named, key=_recency_key) if named else None


def accepted(context: str) -> frozenset[str]:
    """The conclusions that pass ``context``: ``success``, and ``skipped`` for ``_SKIPPED_OK``."""
    return _ACCEPTED | ({"skipped"} if context in _SKIPPED_OK else frozenset())


def _rests_on_candidate(runs: list[dict], run: dict) -> bool:
    """Whether the workflow run of ``run`` reported a ``REUSED_MARKER`` that did not skip.

    The suite is the workflow run, and a re-run's jobs join the same suite, so the marker's
    deciding run there says how the latest attempt went. A marker still running counts as reuse.
    """
    suite = (run.get("check_suite") or {}).get("id")
    if suite is None:
        return False
    same = [r for r in runs if (r.get("check_suite") or {}).get("id") == suite]
    marker = deciding_run(same, REUSED_MARKER)
    return marker is not None and marker.get("conclusion") != "skipped"


def evaluate(runs: list[dict], contexts: list[str], commit: str, suite_count: int = 0) -> list[str]:
    """One verdict per required context; the returned list holds the violations."""
    violations: list[str] = []
    for context in contexts:
        latest = deciding_run(runs, context)
        if latest is None:
            # Never-reported IS a violation: v1.0.0-rc1 predates sidecar.yml's push
            # trigger, so `sidecar / parity` simply has no run at its commit — a guard
            # that read absence as anything but red would have passed it.
            message = f"required context '{context}' has no check run at {commit}"
            if suite_count > _SUITE_WINDOW:
                message += (
                    f" (the ref carries {suite_count} check suites and the endpoint "
                    f"returns only the {_SUITE_WINDOW} most recent, so this context's "
                    "suite may have aged out of the window — re-run it, or release "
                    "from a commit whose checks are current)"
                )
            violations.append(message)
            continue
        status = latest.get("status")
        if status != "completed":
            violations.append(
                f"required context '{context}' latest run has status "
                f"'{status}' (not completed) at {commit}"
            )
            continue
        conclusion = latest.get("conclusion")
        if conclusion not in accepted(context):
            violations.append(
                f"required context '{context}' latest completed run concluded "
                f"'{conclusion}' at {commit}"
            )
        elif _rests_on_candidate(runs, latest):
            violations.append(
                f"required context '{context}' rests on a merge-queue candidate's result at "
                f"{commit}, and a tagged commit needs a full run of its own: re-run all jobs of "
                f"that workflow run ({latest.get('html_url') or 'its run'})"
            )
    return violations


def _write_step_summary(text: str) -> None:
    path = os.environ.get("GITHUB_STEP_SUMMARY")
    if path:
        with open(path, "a", encoding="utf-8") as handle:
            handle.write(text + "\n")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--commit", required=True, help="the 40-hex tagged commit")
    parser.add_argument(
        "--required-contexts",
        required=True,
        help="newline-separated required context names (the frozen ruleset copy)",
    )
    parser.add_argument(
        "--publish-mode",
        required=True,
        help="steps.resolve.outputs.publish, passed through VERBATIM by the caller",
    )
    parser.add_argument(
        "--suite-count",
        type=int,
        default=0,
        help="total check suites on the ref (0 = unknown); beyond the endpoint's "
        "1000-suite window a never-reported context is explained, not just reported",
    )
    parser.add_argument(
        "records",
        nargs="?",
        help="check-run JSON stream (a file path; stdin when omitted)",
    )
    args = parser.parse_args(argv)

    if args.publish_mode == "true":
        fatal = True
    elif args.publish_mode == "false":
        fatal = False
    else:
        print(
            f"::error::unrecognised --publish-mode value '{args.publish_mode}' "
            "(expected 'true' or 'false'); refusing to default to advisory"
        )
        return 1

    contexts = parse_contexts(args.required_contexts)
    if not contexts:
        print("::error::the required-context list is empty; refusing a vacuous verdict")
        return 1

    if args.records:
        with open(args.records, encoding="utf-8") as handle:
            stream = handle.read()
    else:
        stream = sys.stdin.read()
    runs = parse_records(stream)
    if not runs:
        # An empty stream is a failed or truncated fetch, never a verdict — fatal in
        # BOTH dispositions, or a broken fetch would bless every advisory rehearsal.
        print(f"::error::no check-run records for {args.commit}; refusing to conclude anything")
        return 1

    suites = f" (ref carries {args.suite_count} check suites)" if args.suite_count else ""
    print(f"Evaluated {len(runs)} check-run records at {args.commit}{suites}.")
    violations = evaluate(runs, contexts, args.commit, args.suite_count)

    if not violations:
        print(f"All {len(contexts)} required contexts are green at {args.commit}.")
        if not fatal:
            _write_step_summary(
                f"Post-merge check guard (advisory): all {len(contexts)} required "
                f"contexts green at `{args.commit}`."
            )
        return 0

    if fatal:
        for violation in violations:
            print(f"::error::{violation}")
        print(f"Refusing to publish: {len(violations)} required context(s) not green.")
        return 1

    for violation in violations:
        print(f"::warning::{violation}")
    _write_step_summary(
        f"Post-merge check guard (advisory): would REFUSE to publish — "
        f"{len(violations)} required context(s) not green at `{args.commit}`:\n\n"
        + "\n".join(f"- {violation}" for violation in violations)
    )
    print(f"Advisory: would refuse to publish ({len(violations)} violation(s) above).")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
