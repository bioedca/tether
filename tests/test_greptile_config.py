# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""Greptile is metered, so the config that keeps it from firing is load-bearing.

Above its free `lite` tier a Greptile review draws on prepaid credits, charged to the PR author
(ADR-0175) - and before the tiers every completed review was a credit. Left on automatic it spends
one the moment a PR opens: on 2026-08-03 it spent two in one day, across two repositories, neither
requested.

`.greptile/config.json` is what stops that, and every way it can break is silent. A misspelled key
is ignored and the default applies; a `greptile.json` alongside it is ignored wholesale; a bad merge
that drops the file leaves no trace. None of those raise anything - they just spend credits. So the
settings are asserted rather than trusted.

The tier is the second thing that can spend unasked. Greptile runs the highest tier that the
dashboard, a `.greptile/` directory the PR touches, a tier rule and the request name, and a request
can raise it but never lower it. So a tier set in this repository would make every review of a
matching PR a paid one, the free `lite` reviews included.

Stdlib only, so it runs on the base 3-OS `test` matrix.
"""

from __future__ import annotations

import json
from pathlib import Path

_REPO = Path(__file__).resolve().parents[1]

CONFIG = _REPO / ".greptile" / "config.json"
LEGACY = _REPO / "greptile.json"

#: Greptile's documented `greptile.json` / `.greptile/config.json` reference, as of 2026-08-03,
#: with the keys docs/code-review/greptile-config-reference added by 2026-12-22: `effort`,
#: `autoReview`, `autoApprove`, `rules` and `disabledRules`.
KNOWN_KEYS = frozenset(
    {
        "$schema",
        "effort",
        "autoReview",
        "autoApprove",
        "rules",
        "disabledRules",
        "skipReview",
        "triggerOnDrafts",
        "triggerOnUpdates",
        "strictness",
        "commentTypes",
        "instructions",
        "labels",
        "disabledLabels",
        "includeBranches",
        "excludeBranches",
        "includeAuthors",
        "excludeAuthors",
        "includeKeywords",
        "ignoreKeywords",
        "fileChangeLimit",
        "ignorePatterns",
        "context",
        "customContext",
        "patternRepositories",
        "shouldUpdateDescription",
        "updateSummaryOnly",
        "fixWithAI",
        "hideFooter",
        "includeIssuesTable",
        "includeConfidenceScore",
        "includeSequenceDiagram",
        "statusCheck",
        "statusCommentsEnabled",
        "summarySection",
        "issuesTableSection",
        "confidenceScoreSection",
        "sequenceDiagramSection",
    }
)


def _config() -> dict[str, object]:
    assert CONFIG.is_file(), "the config that gates a metered provider is missing"
    return json.loads(CONFIG.read_text(encoding="utf-8"))


def test_greptile_never_reviews_a_pull_request_unasked() -> None:
    """`skipReview: "AUTOMATIC"` is the single setting the credit budget rests on.

    It suppresses the automatic review while leaving `@greptileai` working, so a credit is spent
    deliberately rather than on every PR that happens to open.
    """
    config = _config()
    assert config.get("skipReview") == "AUTOMATIC", (
        "without skipReview=AUTOMATIC Greptile reviews every PR on open, at one credit each"
    )
    assert config.get("triggerOnDrafts") is False, "a draft must stay free to iterate in"
    assert config.get("triggerOnUpdates") is False, "a review per commit would multiply the spend"


def test_no_legacy_greptile_json_shadows_the_directory_config() -> None:
    """`.greptile/` takes precedence, and `greptile.json` is then ignored - silently.

    Two files would mean the one a reader edits is not necessarily the one that binds, and the
    failure mode is a credit spent rather than an error raised.
    """
    assert not LEGACY.exists(), (
        "greptile.json is the legacy form and is ignored when .greptile/ exists; keep one"
    )


def test_every_key_is_one_greptile_actually_reads() -> None:
    """A misspelled key is not rejected; it is ignored, and the default applies.

    The default for `skipReview` is to review, so a typo here is indistinguishable from having no
    config at all - which is the state this file exists to prevent.
    """
    unknown = sorted(set(_config()) - KNOWN_KEYS)
    assert not unknown, f"these keys are not in Greptile's reference and will be ignored: {unknown}"


def _every_config() -> list[Path]:
    """The root config and any a subdirectory carries: Greptile merges them per changed file."""
    found = [CONFIG, *_REPO.glob("*/**/.greptile/config.json")]
    return [path for path in found if ".git" not in path.relative_to(_REPO).parts[:1]]


def test_no_config_sets_a_review_tier() -> None:
    """A tier in the repository is a floor under every review, and a request cannot lower it.

    Greptile runs the highest of the dashboard's default, each `.greptile/` directory a PR touches,
    a tier rule and the tier the request names (docs/code-review/review-tiers, read 2026-12-22). The
    default is `lite`, which is free; `effort` here would make each of a PR's reviews a paid one.
    The tier of a gate review is asked in its request instead, as `greptile_usage.py --tier` prints
    it (ADR-0175), and that applies to the one review.
    """
    for path in (*_every_config(), LEGACY):
        if path.is_file():
            config = json.loads(path.read_text(encoding="utf-8"))
            where = path.relative_to(_REPO).as_posix()
            assert "effort" not in config, f"{where} sets a tier under every review of its files"


def test_nothing_starts_or_approves_a_review_unasked() -> None:
    """`autoReview` is the current spelling of the switch `skipReview` holds, and must agree.

    `autoApprove` is asserted off because an approval on this repository is the maintainer's
    (`AGENTS.md` §Sprint projects and the Decision Desk), never a provider's.
    """
    for path in _every_config():
        config = json.loads(path.read_text(encoding="utf-8"))
        where = path.relative_to(_REPO).as_posix()
        assert config.get("autoReview", []) == [], f"{where} starts reviews unasked"
        assert not (config.get("autoApprove") or {}).get("enabled"), (
            f"{where} lets Greptile approve"
        )


def test_every_rule_is_one_greptile_reads_and_scoped_to_files_that_exist() -> None:
    """A rule with a misspelled field or a scope that matches nothing is ignored, silently."""
    rules = _config().get("rules", [])
    assert isinstance(rules, list)
    ids = [rule.get("id") for rule in rules]
    assert len(ids) == len(set(ids)) and all(ids), "each rule needs its own id to be disabled by"
    for rule in rules:
        assert set(rule) <= {"id", "rule", "scope", "severity", "enabled"}, rule["id"]
        assert isinstance(rule["rule"], str) and rule["rule"].strip(), rule["id"]
        assert rule.get("severity") in {"low", "medium", "high"}, rule["id"]
        for scope in rule.get("scope", []):
            literal = scope.split("*", 1)[0].rstrip("/")
            assert (_REPO / literal).exists(), f"{rule['id']}: {scope} matches nothing here"
