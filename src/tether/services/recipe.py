# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""Recipe files: a list of service requests that ``tether run`` runs as jobs (#899).

A **recipe** is the file form of ADR-0100 §6, a UTF-8 JSON object::

    {"format": "tether-recipe", "version": 1, "steps": [<request>, <request>]}

Each step is the text form of one service request, and may carry a ``policy`` for an
approval step that its command reaches (ADR-0102 §3). [`read_recipe`][] checks the whole
file before anything runs: the format and version, each request, each policy (a policy
states every value, so it has no hidden default), no publish step (card B3), no step that
approves or finishes a review for a person, and no field that holds an account secret. A
relative path in a step is read from the folder of the recipe file.

[`run_recipe`][] runs the steps in order, each through its service command and each as a
stored job (ADR-0126) in the project the step writes. The job's one part names the recipe
by its SHA-256 and the step by its number. A per-user checkpoint marks the completed
prefix of the latest run, including steps that write no project. A ``correct run`` step that
withheld a factor of a molecule fails. It counts as completed for a resume once a person repaired
the project: no molecule stays at apparent E for a withheld factor, the project records no
correction failure, and a person stored an override or an approval of the factors, or applied an
approved version, after that failed attempt (ADR-0102, amendments of 2026-12-23 and 2027-01-02).
A command that reaches an approval step asks an [`ApprovalGate`][]: an approval already
recorded lets it go on, a policy is the command's to apply, and with neither the run
stops with [`ApprovalStop`][] (exit code ``4`` of ``tether run``). A policy of
``correct bleedthrough`` gives the factor of each condition, so such a step has no field that
says what a person decided (#2658). [`recipe_from_project`][]
writes the requests of a project's completed jobs back as a recipe (**Save as recipe**).

This module imports only the standard library and other service modules; the core is
imported when a step runs.
"""

from __future__ import annotations

import dataclasses
import hashlib
import json
import math
import os
import re
from collections.abc import Callable, Iterator, Mapping, Sequence
from contextlib import ExitStack
from pathlib import Path
from typing import Any
from uuid import uuid4

from tether.services.base import (
    Request,
    RequestError,
    ServiceError,
    request_from_mapping,
    request_to_mapping,
)
from tether.services.batch import BatchRequest, BatchResult
from tether.services.compositions import OpenCompositionResult
from tether.services.condition_fits import SAVED, ConditionFitsResult
from tether.services.correction_commands import (
    CORRECT_BLEEDTHROUGH,
    CORRECT_RUN,
    CorrectPassResult,
)
from tether.services.correction_commands import PERSON_ONLY as _CORRECT_PERSON_ONLY
from tether.services.deeplasi import DeepLasiImportRequest
from tether.services.deposit import (
    DepositReconcileResult,
    DepositStatusResult,
    DepositUploadResult,
)
from tether.services.exports import PlotRequest
from tether.services.maps import MapCheckResult
from tether.services.package import PackageCheckResult, PackageVerifyResult
from tether.services.scan import (
    ScanFitRequest,
    ScanRequest,
    ScanResult,
    ScanRetryRequest,
    scan_requests,
)
from tether.services.sources import SourceChecksumRequest

__all__ = [
    "APPROVAL_STEPS",
    "RECIPE_FORMAT",
    "RECIPE_VERSION",
    "ApprovalGate",
    "ApprovalStop",
    "Policy",
    "Recipe",
    "RecipeError",
    "RecipeRun",
    "RecipeStep",
    "StepOutcome",
    "check_policy",
    "plan_recipe",
    "read_recipe",
    "recipe_from_project",
    "recipe_from_text",
    "recipe_part",
    "recipe_to_text",
    "run_recipe",
    "stopped_recipe",
    "write_recipe",
]

#: The ``format`` key of a recipe file.
RECIPE_FORMAT = "tether-recipe"
#: The version of the recipe file format that this Tether reads and writes.
RECIPE_VERSION = 1

#: Words that a field name of an account secret holds. A request has no such field; a
#: recipe that names one is refused, so a recipe never carries a secret.
_SECRET_WORDS = ("password", "passwd", "secret", "token", "api_key", "apikey", "credential")
#: The commands a recipe step may not name: each sends an event of G03 that only a person
#: sends, and has no policy field (#1840), or records a person's choice on a correction
#: page (#656).
_PERSON_ONLY = frozenset({"calibration-changed", "calculate-again"}) | (
    _CORRECT_PERSON_ONLY - {CORRECT_BLEEDTHROUGH}
)
#: The commands whose approval policy gives the factor (#2658), and the fields that a step of
#: each may have. The other fields say what a person decided.
_POLICY_FACTOR = {CORRECT_BLEEDTHROUGH: frozenset({"project", "condition"})}
#: The commands that create the project of their step when there is none.
_CREATES_PROJECT = frozenset({"extract", "import", "batch"})

#: The commands whose actor a recipe step gives as a ``policy`` text, never as a person, and
#: what each one does, for the refusal.
_POLICY_ACTOR = {
    "finish-review": "finish a review",
    "finish-curation": "finish curation",
    "reopen-curation": "reopen curation",
    "plot": "save a result snapshot",
    "set create": "make an analysis set",
    "set edit": "change an analysis set",
    "set add": "change an analysis set",
    "set remove": "change an analysis set",
    "set group": "change an analysis set",
    "set replicates": "change an analysis set",
    "set freeze": "freeze an analysis set",
}


class RecipeError(RequestError):
    """A recipe file is not a valid recipe; the message names the step and the reason."""


class ApprovalStop(ServiceError):
    """A run came to an approval step that has no policy and no recorded approval.

    ``project`` is the project that a person approves in, ``report`` the evidence a command
    wrote for the person (``""`` when it wrote none). A command whose policy says
    ``otherwise: stop`` raises it too, with a ``reason`` that says what the rule found.
    """

    def __init__(
        self,
        step: str,
        subject: str,
        *,
        project: str,
        report: str = "",
        reason: str = "the recipe has no policy for it",
    ) -> None:
        self.step = step
        self.subject = subject
        self.project = project
        self.report = report
        super().__init__(f"stopped at approval step {step!r} for {subject!r}: {reason}")


# --- policies (ADR-0102 §3) -------------------------------------------------------------------


def _finite(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def _positive(value: Any) -> bool:
    return _finite(value) and value > 0


def _count(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and value >= 1


def _text(value: Any) -> bool:
    return isinstance(value, str) and bool(value.strip())


def _range(value: Any) -> bool:
    return (
        isinstance(value, list)
        and len(value) == 2
        and all(_positive(v) for v in value)
        and value[0] < value[1]
    )


def _one_of(*choices: str) -> Callable[[Any], bool]:
    def check(value: Any) -> bool:
        return value in choices

    check.__doc__ = " or ".join(repr(c) for c in choices)
    return check


_CHECK_TEXT = {
    _finite: "a finite number",
    _positive: "a number above 0",
    _count: "a whole number of at least 1",
    _text: "a text that is not empty",
    _range: "a list of two numbers above 0, the first below the second",
}

#: For each approval step: its rules with the value each rule needs, and its ``otherwise``.
_POLICIES: dict[str, tuple[dict[str, dict[str, Callable[[Any], bool]]], tuple[str, ...]]] = {
    "map.accept": (
        {"rms-gate": {"gate_px": _positive, "no_residual": _one_of("approve", "stop")}},
        ("flag", "fail", "stop"),
    ),
    "alpha.confirm": (
        {
            "estimate": {"min_qualifying_traces": _count},
            "value": {"alpha": _finite, "source": _text},
        },
        ("apparent", "fail", "stop"),
    ),
    "gamma.approve": (
        {
            "estimate": {"min_qualifying_traces": _count, "range": _range},
            "value": {"gamma": _positive, "source": _text},
        },
        ("apparent", "fail", "stop"),
    ),
    "fit.select": (
        {
            "best-score": {"family": _text, "score": _text},
            "model": {"family": _text, "n_states": _count},
        },
        ("fail", "stop"),
    ),
}

#: The four approval steps of ADR-0102 §1, the ones a policy may name. The store keeps the
#: same tuple ([`tether.project.approvals.APPROVAL_STEPS`][]), and a test compares them.
APPROVAL_STEPS: tuple[str, ...] = tuple(_POLICIES)

#: Names of k-means, which has no score, so ``best-score`` cannot rank it (ADR-0102 §3). The
#: capability record of a family says the same of each other one (#939).
_UNSCORED_FAMILIES = frozenset({"kmeans", "k-means"})


@dataclasses.dataclass(frozen=True)
class Policy:
    """A checked recipe policy for one approval step.

    ``text`` is the policy as the recipe gives it; the store records it with an approval.
    """

    step: str
    rule: str
    otherwise: str
    values: Mapping[str, Any]
    text: str


def _unscored(family: str) -> bool:
    from tether.analysis.capabilities import model_family  # noqa: PLC0415

    record = model_family(family)
    return family.lower() in _UNSCORED_FAMILIES or (record is not None and record.score == "none")


def check_policy(data: Any, *, source: str | None = None) -> Policy:
    """Check a recipe ``policy`` object (ADR-0102 §3); raise [`RecipeError`][] if not valid."""
    if not isinstance(data, dict):
        raise RecipeError("a policy must be a JSON object")
    step = data.get("step")
    if not isinstance(step, str) or step not in _POLICIES:
        raise RecipeError(f"a policy names an unknown approval step {step!r}")
    rules, otherwise = _POLICIES[step]
    rule = data.get("rule")
    if not isinstance(rule, str) or rule not in rules:
        raise RecipeError(f"the {step} policy has no rule {rule!r} (rules: {', '.join(rules)})")
    needed = rules[rule]
    expected = {"step", "rule", "otherwise", *needed}
    missing = sorted(expected - set(data))
    if missing:
        raise RecipeError(
            f"the {step} policy {rule!r} must state every value; missing: {', '.join(missing)}"
        )
    unknown = sorted(set(data) - expected)
    if unknown:
        raise RecipeError(f"the {step} policy {rule!r} has unknown key(s): {', '.join(unknown)}")
    for name, check in needed.items():
        if not check(data[name]):
            wanted = _CHECK_TEXT.get(check) or check.__doc__
            raise RecipeError(f"the {step} policy value {name!r} must be {wanted}")
    if data["otherwise"] not in otherwise:
        raise RecipeError(
            f"the {step} policy 'otherwise' must be one of {', '.join(otherwise)}, "
            f"not {data['otherwise']!r}"
        )
    if rule == "best-score" and _unscored(data["family"]):
        raise RecipeError(
            f"'best-score' cannot rank the family {data['family']!r}: it has no score"
        )
    text = (
        source
        if source is not None
        else json.dumps(data, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    )
    values = {k: data[k] for k in needed}
    return Policy(step=step, rule=rule, otherwise=data["otherwise"], values=values, text=text)


# --- the file ---------------------------------------------------------------------------------


@dataclasses.dataclass(frozen=True)
class RecipeStep:
    """A numbered recipe request with an optional policy and original batch movie globs."""

    number: int
    request: Request
    policy: Policy | None = None
    batch_movies: tuple[str, ...] | None = None


@dataclasses.dataclass(frozen=True)
class Recipe:
    """A checked recipe: its identity (``sha256`` of the file text, ``version``) and steps.

    The paths of each request are already read from ``folder``, the folder of the file.
    ``path`` identifies the source file when the recipe was read from disk.
    """

    folder: Path
    sha256: str
    version: int
    steps: tuple[RecipeStep, ...]
    path: Path | None = None


def _registry():  # noqa: ANN202 - the registry module
    # The registry imports the command modules, which import this one through approve.
    from tether.services import registry  # noqa: PLC0415

    return registry


def _resolve(value: Any, folder: Path) -> Any:
    if isinstance(value, str) and value and not os.path.isabs(value):
        # The filesystem must interpret `..` after following any symbolic link.
        return str(folder / value)
    if isinstance(value, tuple):
        return tuple(_resolve(v, folder) for v in value)
    return value


def _relative(value: Any, folder: Path) -> Any:
    if isinstance(value, str) and value and os.path.isabs(value):
        try:
            parts = Path(value).parts
            if ".." not in parts:
                return Path(os.path.relpath(value, folder)).as_posix()
            # relpath folds `..` lexically. Convert only the prefix before it.
            parent = parts.index("..")
            prefix = Path(os.path.relpath(Path(*parts[:parent]), folder))
            return prefix.joinpath(*parts[parent:]).as_posix()
        except ValueError:  # another drive on Windows: keep the full path
            return value
    if isinstance(value, tuple):
        return tuple(_relative(v, folder) for v in value)
    return value


def _with_paths(request: Request, change: Callable[[Any, Path], Any], folder: Path) -> Request:
    fields = {name: change(getattr(request, name), folder) for name in request.PATH_FIELDS}
    return dataclasses.replace(request, **fields) if fields else request


def _check_step(number: int, data: Any, folder: Path, policy_source: str | None) -> RecipeStep:
    where = f"step {number}"
    if not isinstance(data, dict):
        raise RecipeError(f"{where}: a step must be a JSON object")
    name = data.get("command")
    if isinstance(name, str) and "publish" in name.lower():
        raise RecipeError(
            f"{where}: a recipe can never publish (card B3); {name!r} is refused. A recipe "
            "may make and upload a deposit draft; publish it with its own command."
        )
    if name == "approve":
        raise RecipeError(
            f"{where}: a recipe cannot approve for a person; name a policy for the step, or "
            "let the run stop and approve with tether approve"
        )
    fields = data.get("fields")
    if isinstance(fields, dict):
        if fields.get("sidecar_python") is not None:
            raise RecipeError(
                f"{where}: select the sidecar interpreter locally with TETHER_SIDECAR_PYTHON; "
                "remove 'sidecar_python' from the recipe"
            )
        for key in fields:
            if any(word in key.lower() for word in _SECRET_WORDS):
                raise RecipeError(f"{where}: a recipe holds no account secret; field {key!r}")
    registry = _registry()
    try:
        entry = registry.command(name) if isinstance(name, str) else None
    except KeyError:
        entry = None
    if entry is None:
        known = ", ".join(c.name for c in registry.COMMANDS if c.name != "approve")
        raise RecipeError(f"{where}: unknown command {name!r} (known: {known})")
    if name in _PERSON_ONLY:
        # ADR-0102 §4: these events take no policy, and a recipe is never a person (#1840).
        raise RecipeError(
            f"{where}: a recipe cannot send {name!r} for a person; run tether {name} "
            "after the recipe"
        )
    request_data = {k: v for k, v in data.items() if k != "policy"}
    try:
        request = request_from_mapping(request_data, entry.request_type)
    except RequestError as exc:
        raise RecipeError(f"{where}: {exc}") from exc
    if name in _POLICY_FACTOR:
        fields = [f for f in dataclasses.fields(request) if f.name not in _POLICY_FACTOR[name]]
        given = [f.name for f in fields if getattr(request, f.name) != f.default]
        if given:
            raise RecipeError(
                f"{where}: a recipe cannot send {name!r} for a person: remove {', '.join(given)}, "
                f"and give the factor in a policy for {entry.approval_steps[0]!r}"
            )
    if name in _POLICY_ACTOR and request.writes_project() and request.policy is None:
        # ADR-0102 §4: a recipe records its rule, never a person who did not finish (#931);
        # a finished or reopened curation is recorded the same way (#1927, ADR-0171), and so
        # is the result snapshot of a plot of an analysis set (#659).
        raise RecipeError(
            f"{where}: a recipe cannot {_POLICY_ACTOR[name]} for a person; give the step's "
            "'policy' field the text of the rule it follows"
        )
    if isinstance(request, PlotRequest) and request.writes_project() and not request.project:
        # The composition names the project, but an earlier step can write that file. The run
        # stores the job of the step in the project, so the recipe must name it (#659).
        raise RecipeError(
            f"{where}: a plot of an analysis set writes its project; give the step's 'project' "
            "field the path of the project"
        )
    policy = None
    if "policy" in data:
        try:
            policy = check_policy(data["policy"], source=policy_source)
        except RecipeError as exc:
            raise RecipeError(f"{where}: {exc}") from exc
        if policy.step not in entry.approval_steps:
            reach = ", ".join(entry.approval_steps) or "no approval step"
            raise RecipeError(
                f"{where}: the {name!r} command reaches {reach}, so a policy for "
                f"{policy.step!r} has nothing to apply to"
            )
    batch_movies = request.movies if isinstance(request, BatchRequest) else None
    return RecipeStep(number, _with_paths(request, _resolve, folder), policy, batch_movies)


_JSON_SPACE = re.compile(r"[ \t\r\n]*")


def _json_members(text: str, start: int) -> Iterator[tuple[str, int, int]]:
    """Yield key and value bounds in a previously validated JSON object or array."""
    decoder = json.JSONDecoder()
    is_object = text[start] == "{"
    offset = _JSON_SPACE.match(text, start + 1).end()
    while text[offset] not in "}]":
        key = ""
        if is_object:
            key, end = decoder.raw_decode(text, offset)
            colon = _JSON_SPACE.match(text, end).end()
            offset = _JSON_SPACE.match(text, colon + 1).end()
        _, end = decoder.raw_decode(text, offset)
        yield key, offset, end
        offset = _JSON_SPACE.match(text, end).end()
        if text[offset] == ",":
            offset = _JSON_SPACE.match(text, offset + 1).end()


def _policy_sources(text: str) -> Iterator[str | None]:
    """Keep the original policy text for each step, including ordering and whitespace."""
    start = _JSON_SPACE.match(text).end()
    steps = {key: first for key, first, _ in _json_members(text, start)}["steps"]
    for _, first, _ in _json_members(text, steps):
        source = None
        if text[first] == "{":
            for key, begin, end in _json_members(text, first):
                if key == "policy":
                    source = text[begin:end]
        yield source


def recipe_from_text(text: str, *, folder: str | Path) -> Recipe:
    """Read and check a recipe from its text; relative paths are read from ``folder``."""
    folder = Path(folder)
    try:
        data = json.loads(text)
    except json.JSONDecodeError as exc:
        raise RecipeError(f"a recipe is not valid JSON: {exc}") from exc
    if not isinstance(data, dict):
        raise RecipeError("a recipe must be a JSON object")
    if data.get("format") != RECIPE_FORMAT:
        raise RecipeError(f"not a recipe: 'format' must be {RECIPE_FORMAT!r}")
    unknown = sorted(set(data) - {"format", "version", "steps"})
    if unknown:
        raise RecipeError(f"unknown recipe key(s): {', '.join(unknown)}")
    version = data.get("version")
    if not isinstance(version, int) or isinstance(version, bool) or version != RECIPE_VERSION:
        raise RecipeError(
            f"recipe version {version!r} is not supported (this Tether reads {RECIPE_VERSION})"
        )
    steps = data.get("steps")
    if not isinstance(steps, list) or not steps:
        raise RecipeError("a recipe needs a non-empty 'steps' list")
    sources = (
        _policy_sources(text)
        if any(isinstance(s, dict) and "policy" in s for s in steps)
        else (None for _ in steps)
    )
    checked = tuple(
        _check_step(i, step, folder, source)
        for i, (step, source) in enumerate(zip(steps, sources, strict=True), start=1)
    )
    sha = hashlib.sha256(text.encode("utf-8")).hexdigest()
    return Recipe(folder=folder, sha256=sha, version=version, steps=checked)


def read_recipe(path: str | Path) -> Recipe:
    """Read and check the recipe file at ``path``; raise [`RecipeError`][] if not valid."""
    path = Path(path)
    try:
        with path.open(encoding="utf-8", newline="") as source:
            text = source.read()
    except (OSError, UnicodeDecodeError) as exc:
        raise RecipeError(f"cannot read the recipe {path}: {exc}") from exc
    origin = path.resolve()
    recipe = recipe_from_text(text, folder=origin.parent)
    # Keep the established checkpoint identity while recording the policy's original text.
    normalized = text.replace("\r\n", "\n").replace("\r", "\n")
    sha = (
        hashlib.sha256(normalized.encode("utf-8")).hexdigest()
        if text != normalized
        else recipe.sha256
    )
    return dataclasses.replace(recipe, path=origin, sha256=sha)


def recipe_to_text(requests: Sequence[Request], *, folder: str | Path) -> str:
    """Write requests as recipe text with relative paths where possible and no runtime selection."""
    folder = Path(folder)
    steps = [request_to_mapping(_with_paths(r, _relative, folder)) for r in requests]
    for step in steps:
        step["fields"].pop("sidecar_python", None)
    data = {"format": RECIPE_FORMAT, "version": RECIPE_VERSION, "steps": steps}
    return json.dumps(data, indent=2, sort_keys=True, ensure_ascii=False, allow_nan=False) + "\n"


def write_recipe(path: str | Path, requests: Sequence[Request]) -> Path:
    """Write ``requests`` as the recipe file ``path`` and return the path."""
    path = Path(path)
    text = recipe_to_text(requests, folder=path.resolve().parent)
    path.write_text(text, encoding="utf-8")
    return path


# --- jobs of a recipe run ---------------------------------------------------------------------


def recipe_part(
    recipe: Recipe, number: int, run_id: str | None = None, attempt_id: str | None = None
) -> str:
    """Return the name of the one part of the job of step ``number`` (recipe and step)."""
    data = {"recipe_sha256": recipe.sha256, "recipe_version": recipe.version, "step": number}
    if run_id is not None:
        data["run_id"] = run_id
    if attempt_id is not None:
        data["attempt_id"] = attempt_id
    return json.dumps(data, sort_keys=True, separators=(",", ":"))


def _parse_part(part: str) -> dict[str, Any] | None:
    try:
        data = json.loads(part)
    except (json.JSONDecodeError, TypeError):
        return None
    if isinstance(data, dict) and {"recipe_sha256", "recipe_version", "step"} <= set(data):
        return data
    return None


def stopped_recipe(
    path: str | Path, *, step: str | None = None, subject: str | None = None
) -> tuple[str, int] | None:
    """Return the ``(sha256, version)`` of the latest stopped recipe matching the approval.

    When given a step and subject, only a stopped job with that approval context can
    identify the recipe. Older jobs without that context cannot establish the match.
    """
    from tether.project.jobs import JobState, read_jobs  # noqa: PLC0415

    for job in sorted(read_jobs(path), key=lambda row: row.ended_utc, reverse=True):
        if job.stored_state is not JobState.CANCELLED or len(job.parts) != 1:
            continue
        part = _parse_part(job.parts[0])
        if step is not None or subject is not None:
            try:
                context = json.loads(job.error)
            except json.JSONDecodeError:
                continue
            if context != {"approval_step": step, "approval_subject": subject}:
                continue
        if part is not None:
            return str(part["recipe_sha256"]), int(part["recipe_version"])
    return None


def _project_of(request: Request) -> str | None:
    """Return the project the step's request writes, or ``None`` when it writes none."""
    if not request.writes_project():
        return None
    field = request.PROJECT_FIELD
    value = getattr(request, field) if field else None
    return value if isinstance(value, str) and value else None


def _is_project_file(project: str) -> bool:
    """Whether a file is at ``project`` that is more than what a killed publish left there.

    The empty file of a killed publish is no project: a command that creates one replaces it
    (#1874), so a recipe treats it as absent and looks for no job in it (#2487). This only
    reads.
    """
    from tether.project._guarded_publish import is_abandoned_reservation  # noqa: PLC0415, PLC2701

    return Path(project).is_file() and not is_abandoned_reservation(project)


def _is_job_file(request: Request, project: str) -> bool:
    """Whether the job of ``request`` is stored in the file at ``project``.

    Only a command that creates the project may run beside what a killed publish left. Any
    other command needs a project, so its step fails before the command starts, as it does at
    every file that is no project.
    """
    if request.COMMAND in _CREATES_PROJECT:
        return _is_project_file(project)
    return Path(project).is_file()


def _step_jobs(
    recipe: Recipe, step: RecipeStep, project: str
) -> Iterator[tuple[dict[str, Any], Any]]:
    """Yield the part and the job of each recorded attempt of the step, newest first.

    A project that cannot be read raises ``OSError``, and the message names the project: the
    words of HDF5 do not, and a recipe can have several (#2537).
    """
    from tether.project.jobs import read_jobs  # noqa: PLC0415

    if not _is_project_file(project):
        return
    try:
        recorded = read_jobs(project)
    except OSError as exc:
        from tether.project.batch import _printable  # noqa: PLC0415, PLC2701 - one escaping rule

        raise OSError(_printable(f"cannot read the project {project}: {exc}")) from exc
    for job in reversed(recorded):
        part = _parse_part(job.parts[0]) if len(job.parts) == 1 else None
        if (
            part is not None
            and part["recipe_sha256"] == recipe.sha256
            and part["recipe_version"] == recipe.version
            and part["step"] == step.number
        ):
            yield part, job


def _project_runs(
    recipe: Recipe, step: RecipeStep, project: str
) -> Iterator[tuple[str | None, str | None, bool]]:
    """Yield the step's recorded attempts and completion flags, newest first."""
    from tether.project.jobs import JobState  # noqa: PLC0415

    for part, job in _step_jobs(recipe, step, project):
        yield part.get("run_id"), part.get("attempt_id"), job.stored_state is JobState.DONE


def _has_withheld_factor(project: str) -> bool:
    """Whether a pass left a molecule of ``project`` at apparent E for a withheld factor (a read).

    It reads each molecule with frames, in every condition. ``correction_failure`` does not name
    a condition of which only some molecules were withheld, and it names none after an approval.
    """
    import h5py  # noqa: PLC0415

    from tether.io.schema import TABLE  # noqa: PLC0415
    from tether.project.correct import METHOD_APPARENT_UNAVAILABLE  # noqa: PLC0415

    with h5py.File(project, "r") as f:
        rows = f["molecules"][TABLE].fields(["frame_range", "correction_method"])[()]
    withheld = METHOD_APPARENT_UNAVAILABLE.encode("utf-8")
    return any(
        int(last) > int(first) and method == withheld
        for (first, last), method in zip(
            rows["frame_range"], rows["correction_method"], strict=True
        )
    )


def _person_repair(
    recipe: Recipe, step: RecipeStep, run_id: str | None, attempt_id: str | None = None
) -> str | None:
    """Return the text of the record that completes a failed ``correct run`` step, or ``None``.

    The pass refuses a project with manual or approved factors, so a step that failed could
    never run again after a person repaired the project (#1878). The step counts as completed
    when its latest attempt in the run ``run_id`` is stored *failed*, the project records no
    correction failure, no molecule is left with a withheld factor, and a person stored an
    override or an approval of the factors, or applied an approved version, after that attempt.
    Each is a transition of the correction state, with the person and the time. So the record for
    one condition does not complete the step while another has a withheld factor (#2654).
    """
    from tether.project import correction_states as cs  # noqa: PLC0415
    from tether.project.jobs import JobState  # noqa: PLC0415
    from tether.services.corrections import correction_failure  # noqa: PLC0415

    project = _project_of(step.request)
    if step.request.COMMAND != CORRECT_RUN or not project:
        return None
    failed = next(
        (
            job
            for part, job in _step_jobs(recipe, step, project)
            if part.get("run_id") == run_id
            and (attempt_id is None or part.get("attempt_id") == attempt_id)
        ),
        None,
    )
    if failed is None or failed.stored_state is not JobState.FAILED:
        return None
    if correction_failure(project) is not None or _has_withheld_factor(project):
        return None
    for record in reversed(cs.read_correction_transitions(project, cs.PROJECT_SCOPE)):
        # Both times are the UTC ISO 8601 text of one fixed width, so they compare as text.
        if record.timestamp <= failed.ended_utc:
            break
        if record.actor.by != "person":
            continue
        if record.event is cs.CorrectionEvent.APPROVE:
            what = f"the approval of correction version {record.detail.get('factor_version')}"
        elif record.event is cs.CorrectionEvent.APPLY_CORRECTION:
            # A resume between the approval and this leaves the approval older than the attempt.
            what = f"the applied correction version {record.detail.get('correction_version')}"
        elif record.event is cs.CorrectionEvent.OVERRIDE or (
            # The override sends this event in BLEEDTHROUGH_REQUIRED, and only it gives a γ.
            record.event is cs.CorrectionEvent.CONFIRM_BLEEDTHROUGH and "gamma" in record.detail
        ):
            what = f"the manual α and γ (source: {record.detail.get('source')!r})"
        else:
            continue
        return f"not run again: {what}, stored by {record.actor.name} at {record.timestamp}"
    return None


def _project_done(
    recipe: Recipe,
    step: RecipeStep,
    project: str,
    run_id: str | None,
    attempt_id: str | None = None,
) -> bool:
    return next(
        (
            done
            for run, attempt, done in _project_runs(recipe, step, project)
            if run == run_id and (attempt_id is None or attempt == attempt_id)
        ),
        False,
    )


def _checkpoint_path(recipe: Recipe) -> Path:
    from tether.project.lock import user_lock_dir  # noqa: PLC0415

    origin = os.path.normcase(recipe.path or recipe.folder.resolve())
    key = hashlib.sha256(os.fsencode(origin) + b"\0" + recipe.sha256.encode("utf-8"))
    return user_lock_dir().parent / "recipe-runs" / f"{key.hexdigest()}.json"


@dataclasses.dataclass(frozen=True)
class _Checkpoint:
    """How far a run got: the steps done, the run, the pending attempt and where it stopped.

    ``stop_step`` and ``stop_subject`` are the approval the pending attempt stopped at. They
    stay with the attempt until it completes, so a resume of that attempt that fails (a lock
    held by another writer, a report file moved away) does not lose them (#1536).
    """

    completed: int
    run_id: str | None = None
    attempt_id: str | None = None
    stop_step: str | None = None
    stop_subject: str | None = None


def _recover_checkpoint(recipe: Recipe) -> _Checkpoint:
    """Recover a contiguous prefix of one run from its project jobs."""
    completed = 0
    run_id = None
    for step in recipe.steps:
        project = _project_of(step.request)
        if not project:
            for later in recipe.steps[step.number :]:
                later_project = _project_of(later.request)
                if later_project and any(
                    done for _, _, done in _project_runs(recipe, later, later_project)
                ):
                    raise RecipeError(
                        f"cannot recover step {step.number} without its local checkpoint"
                    )
            break
        recorded_run, _, done = next(_project_runs(recipe, step, project), (None, None, False))
        done = done or _person_repair(recipe, step, recorded_run) is not None
        if not done or (completed and recorded_run != run_id):
            break
        completed, run_id = step.number, recorded_run
    return _Checkpoint(completed, run_id)


def _resume_checkpoint(recipe: Recipe, path: Path) -> _Checkpoint:
    """Find the first unfinished step and retain the run that owns the checkpoint."""
    from tether.project.lock import file_identity  # noqa: PLC0415, PLC2701

    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return _recover_checkpoint(recipe)
    except (OSError, UnicodeError) as exc:
        raise RecipeError(f"cannot read the recipe checkpoint: {exc}") from exc
    try:
        data = json.loads(text)
        saved = data["completed"]
        run_id = data.get("run_id")
        attempt_id = data.get("attempt_id")
        stop = (data.get("stop_step"), data.get("stop_subject"))
    except (ValueError, KeyError, TypeError, AttributeError) as exc:
        raise RecipeError("the recipe checkpoint is invalid") from exc
    if (
        not isinstance(saved, int)
        or isinstance(saved, bool)
        or not 0 <= saved <= len(recipe.steps)
        or (run_id is not None and (not isinstance(run_id, str) or not run_id))
        or (attempt_id is not None and (not isinstance(attempt_id, str) or not attempt_id))
        or any(value is not None and not isinstance(value, str) for value in stop)
        or (stop[0] is None) != (stop[1] is None)
    ):
        raise RecipeError("the recipe checkpoint is invalid")

    # A pending attempt can have a durable job if advancing the checkpoint failed, and a person
    # can have repaired the project after a failed correction pass.
    if attempt_id is not None and saved < len(recipe.steps):
        step = recipe.steps[saved]
        project = _project_of(step.request)
        if project and (
            _project_done(recipe, step, project, run_id, attempt_id)
            or _person_repair(recipe, step, run_id, attempt_id) is not None
        ):
            saved += 1
            attempt_id = None

    completed = saved
    verified_projects: set[tuple[int, int] | Path] = set()
    for step in reversed(recipe.steps[:saved]):
        project = _project_of(step.request)
        if not project:
            continue
        identity = file_identity(project) or Path(project)
        if identity not in verified_projects:
            if (
                _project_done(recipe, step, project, run_id)
                or _person_repair(recipe, step, run_id) is not None
            ):
                # A later completed step may have replaced the project and its job table.
                verified_projects.add(identity)
            else:
                completed = step.number - 1

    if completed != saved or attempt_id is None:
        return _Checkpoint(completed, run_id)
    return _Checkpoint(completed, run_id, attempt_id, *stop)


def _save_checkpoint(path: Path, state: _Checkpoint) -> None:
    from tether.project.lock import _atomic_write_json  # noqa: PLC0415, PLC2701

    _atomic_write_json(path, dataclasses.asdict(state), tag=uuid4().hex)


class _StepFailed(Exception):  # noqa: N818 - stored as the job's error text
    pass


def _record(
    project_path: str,
    request: Request,
    part: str,
    outcome: str,
    message: str,
    stop: ApprovalStop | None = None,
) -> None:
    """Store the job of a step in ``project_path`` with its end state.

    The command holds the project's lock while it runs, so the job is written around it:
    *queued* before the command (when the project exists), and its end state after.
    """
    from tether.project import jobs  # noqa: PLC0415
    from tether.project.core import Project  # noqa: PLC0415

    def work(_part: str, _cancel: object) -> None:
        if stop is not None:
            raise jobs.JobCancelled(
                json.dumps({"approval_step": stop.step, "approval_subject": stop.subject})
            )
        if outcome == "failed":
            raise _StepFailed(message)

    project = Project.open(project_path)
    project.acquire_lock()
    try:
        job = _open_job(project, request, part)
        if job.stored_state is jobs.JobState.QUEUED:
            jobs.run_job(project, job.job_id, work)
        else:
            jobs.retry_job(project, job.job_id, work)
    finally:
        project.release_lock()


def _open_job(project: Any, request: Request, part: str) -> Any:
    """Return the job of this step that is not done, or a new queued one (needs the lock)."""
    from tether.project import jobs  # noqa: PLC0415
    from tether.services.base import request_to_text  # noqa: PLC0415

    text = request_to_text(request)
    for job in reversed(jobs.read_jobs(project.path)):
        if (
            job.parts == (part,)
            and job.request == text
            and job.stored_state is not (jobs.JobState.DONE)
        ):
            if job.stored_state is jobs.JobState.RUNNING:
                break
            return job
    return jobs.submit_job(project, request, [part])


def _queue(project_path: str, request: Request, part: str) -> None:
    from tether.project.core import Project  # noqa: PLC0415

    project = Project.open(project_path)
    project.acquire_lock()
    try:
        _open_job(project, request, part)
    finally:
        project.release_lock()


class ApprovalGate:
    """What a command asks at an approval step of a recipe run (ADR-0102 §2-4).

    A command that reaches an approval step calls [`decide`][] before it writes what
    needs the approval. When the step's policy approves, the command records it with
    [`record`][]; a policy that does not approve records nothing.
    """

    def __init__(
        self,
        recipe: Recipe,
        step: RecipeStep,
        *,
        part: str | None = None,
        stopped: tuple[str, str] | None = None,
    ) -> None:
        self.recipe = recipe
        self.step = step
        self.part = part
        self.stopped = stopped

    def stopped_at(self, project: str, step: str, subject: str) -> bool:
        """Whether this attempt of the step stopped at ``step`` for ``subject``.

        ``stopped`` is the stop the run's checkpoint keeps for the attempt, also across a
        resume of it that failed. Without it, the attempt's job tells: ``part`` names the
        attempt ([`recipe_part`][]), and only its stored stop counts. A ``--resume`` goes on
        with the attempt that stopped, while a new run makes a new one, so only a resumed
        run finds its stop (#1536).
        """
        from tether.project.jobs import JobState, read_jobs  # noqa: PLC0415

        if self.stopped == (step, subject):
            return True
        if self.part is None or not Path(project).is_file():
            return False
        context = {"approval_step": step, "approval_subject": subject}
        job = next((j for j in reversed(read_jobs(project)) if j.parts == (self.part,)), None)
        if job is None or job.stored_state is not JobState.CANCELLED:
            return False
        try:
            return bool(json.loads(job.error) == context)
        except json.JSONDecodeError:
            return False

    def decide(self, step: str, subject: str, *, project: str, report: str = "") -> Policy | None:
        """Return ``None`` when the step is approved already, else the policy to apply.

        A recorded approval of ``step`` for ``subject`` (by a person, or by a policy of an
        earlier run) approves it. With none and no policy for the step, raise
        [`ApprovalStop`][].
        """
        from tether.project.approvals import find_approval  # noqa: PLC0415

        if Path(project).is_file() and find_approval(project, step, subject) is not None:
            return None
        policy = self.step.policy
        if policy is not None and policy.step == step:
            return policy
        raise ApprovalStop(step, subject, project=project, report=report)

    def record(self, project: Any, *, step: str, subject: str, report: str) -> Any:
        """Record an approval of ``step`` for ``subject`` by this step's policy."""
        from tether.project.approvals import record_approval  # noqa: PLC0415

        policy = self.step.policy
        if policy is None or policy.step != step:
            raise ValueError(f"this step has no policy for {step!r}")
        return record_approval(
            project,
            step=step,
            subject=subject,
            by="policy",
            actor=policy.text,
            report=report,
            recipe_sha256=self.recipe.sha256,
            recipe_version=self.recipe.version,
        )


# --- the run ----------------------------------------------------------------------------------


@dataclasses.dataclass(frozen=True)
class StepOutcome:
    """What happened to one step: ``done``, ``skipped`` (done before), ``failed``, ``stopped``.

    ``deferred`` is true when the command finished with a stage deferred (a ``batch``
    whose sidecar was not available).

    ``fitted`` is true when the step fitted and saved an idealization model in this run,
    as read off the command's result (#1773). It follows the fit, not ``state``: it stays
    true when storing the step's job or advancing the checkpoint fails afterwards and makes
    the step ``failed``. It is false for a step skipped as done before, and for a step
    whose command failed, since that leaves no result to read.

    ``result`` is what the command returned, so that ``tether run`` can print the warnings
    that the command prints alone (#2561). It follows the command, not ``state``: a step whose
    result names a problem, or whose job could not be stored, is ``failed`` and has one. It is
    ``None`` for a step that was skipped and for a command that raised. A result can hold a
    figure or the images of a fit, so only ``progress`` of [`run_recipe`][] gets it, and the
    steps of a [`RecipeRun`][] do not.
    """

    number: int
    command: str
    state: str
    message: str = ""
    deferred: bool = False
    fitted: bool = False
    result: Any = dataclasses.field(default=None, repr=False, compare=False)


@dataclasses.dataclass(frozen=True)
class RecipeRun:
    """The outcome of [`run_recipe`][]: each step reached, and the stop, if any."""

    recipe: Recipe
    steps: tuple[StepOutcome, ...]
    stop: ApprovalStop | None = None

    @property
    def failed(self) -> bool:
        """Whether a step failed."""
        return any(s.state == "failed" for s in self.steps)

    @property
    def deferred(self) -> bool:
        """Whether a step deferred a stage."""
        return any(s.deferred for s in self.steps)


#: The results that name their own problem (``problem()``), which fails the step (#958, #2654).
_CHECKED_RESULTS = (
    PackageCheckResult,
    PackageVerifyResult,
    DepositUploadResult,
    DepositReconcileResult,
    DepositStatusResult,
    ScanResult,
    ConditionFitsResult,
    MapCheckResult,
    OpenCompositionResult,
)

#: The message of a step that ran with a stage deferred (``tether batch`` exit 3).
_DEFERRED = "a stage was deferred; run the recipe again with --resume to finish it"


def _result_outcome(result: Any) -> tuple[str, bool]:
    """``(failure text, deferred)`` from a command's result.

    A ``batch`` result counts its failed movies in its summary; an ``import`` result counts
    them itself (#1610). A command that finishes with a movie failed has failed. A
    ``correct run`` that corrected none of its molecules has failed too: it is the total
    correction failure for which ``tether correct run`` exits ``5`` (PRD §7.2, #656). So has one
    that withheld a factor of some molecules, for which the command exits ``3``, a ``map check``
    whose map may not register the movie, and an ``open-composition`` with a series or a plot
    that cannot be drawn as saved (#2654). A
    ``package`` or ``deposit`` result that names a problem has failed too: a package source
    that is missing or has another checksum, a draft that is not whole after an upload, or a
    deposit that could not be read (#958). So has a scan with a fit that was not stored, and
    a fit of each condition with one that was not saved.
    """
    if isinstance(result, CorrectPassResult) and result.total_failure():
        failed = result.failure.conditions if result.failure is not None else ()
        where = f" for {', '.join(c or '(no condition)' for c in failed)}" if failed else ""
        return f"corrections unavailable{where}: no molecule carries a correction", False
    # This pass takes no override, so a molecule at apparent E is there by choice or was withheld.
    if (
        isinstance(result, CorrectPassResult)
        and (s := result.summary).n_apparent
        and not s.apparent_e_only
    ):
        where = ", ".join(c.condition_id or "(no condition)" for c in s.conditions if c.n_apparent)
        stay = f"{s.n_apparent} molecule(s) stay at apparent E"
        return f"corrections unavailable for {where}: {stay}", False
    if isinstance(result, _CHECKED_RESULTS) and (problem := result.problem()):
        return problem, False
    summary = getattr(result, "summary", None)
    failed = int(getattr(summary, "n_failed", 0) or getattr(result, "n_failed", 0) or 0)
    deferred = int(getattr(summary, "n_deferred", 0) or 0) > 0
    return (f"{failed} movie(s) had a failed stage" if failed else ""), deferred


def _result_fitted(result: Any) -> bool:
    """Whether a command's result fitted and saved an idealization model in this run (#1773).

    An ``idealize`` result did when it holds the model of an ordinary run or a refit of a
    ``stale_only`` run, the rule by which ``tether idealize`` warns; a ``stale_only`` run
    that refit nothing did not. A ``batch`` result did when the idealize stage of a movie
    completed in this pass: a stage skipped at its checkpoint, deferred, blocked or failed
    fitted nothing in it. A scan did when it stored a candidate (#937), and a fit of each
    condition when it saved one of them (#2222). No other command fits a model.
    """
    from tether.services.idealize import IdealizeResult  # noqa: PLC0415

    if isinstance(result, IdealizeResult):
        return result.fitted is not None or any(r.refit is not None for r in result.refits)
    if isinstance(result, ScanResult):
        return len(result.failed) < len(result.fits)
    if isinstance(result, ConditionFitsResult):
        return bool(result.in_state(SAVED))
    if isinstance(result, BatchResult):
        from tether.project.batch import STAGE_IDEALIZE, STATUS_DONE  # noqa: PLC0415

        return any(
            (stage := movie.stages.get(STAGE_IDEALIZE)) is not None and stage.status == STATUS_DONE
            for movie in result.summary.results
        )
    return False


def _run_step(
    recipe: Recipe, step: RecipeStep, state: _Checkpoint, *, resumed: bool = False
) -> tuple[StepOutcome, ApprovalStop | None]:
    registry = _registry()
    request = step.request
    entry = registry.command(request.COMMAND)
    part = recipe_part(recipe, step.number, state.run_id, state.attempt_id)
    project = _project_of(request)
    if project and _is_job_file(request, project):
        try:
            _queue(project, request, part)
        except _STORE_ERRORS as exc:
            message = f"cannot store the job of the step in {project}: {exc}"
            return StepOutcome(step.number, request.COMMAND, "failed", message), None
    stopped = None
    if state.stop_step is not None and state.stop_subject is not None:
        stopped = (state.stop_step, state.stop_subject)
    gate = ApprovalGate(recipe, step, part=part, stopped=stopped)
    observers: dict[str, Any] = {"approvals": gate} if entry.approval_steps else {}
    if resumed and isinstance(request, DeepLasiImportRequest):
        # Keep what an earlier attempt of the step imported, import the rest (#1778).
        observers["resume"] = True
    stop: ApprovalStop | None = None
    result: Any = None
    deferred = fitted = False
    try:
        if isinstance(request, BatchRequest) and step.batch_movies is not None:
            batch_request = dataclasses.replace(request, movies=step.batch_movies)
            result = registry.run(batch_request, movie_root=recipe.folder, **observers)
        else:
            result = registry.run(request, **observers)
    except ApprovalStop as exc:
        state, message, stop = "stopped", str(exc), exc
    except ServiceError as exc:
        state, message = "failed", str(exc)
    else:
        message, deferred = _result_outcome(result)
        fitted = _result_fitted(result)
        state = "failed" if message else "done"
        if deferred and not message:
            message = _DEFERRED
    # A deferred stage is not complete: its job is stored *failed*, so --resume runs the
    # step again and the command's own checkpoint resumes just that stage.
    stored = "failed" if deferred else state
    if project and _is_job_file(request, project):
        try:
            _record(project, request, part, stored, message, stop)
        except _STORE_ERRORS as exc:
            # The command ran; without its job a later --resume would run it again.
            state, stop = "failed", None
            message = f"the step ran, but its job could not be stored in {project}: {exc}"
    outcome = StepOutcome(step.number, request.COMMAND, state, message, deferred, fitted, result)
    return outcome, stop


#: What opening, locking or writing a project's job table can raise (``LockError`` and
#: ``JobError`` are ``RuntimeError``\ s).
_STORE_ERRORS = (OSError, ValueError, KeyError, RuntimeError)


def run_recipe(
    recipe: Recipe,
    *,
    resume: bool = False,
    progress: Callable[[StepOutcome], None] | None = None,
) -> RecipeRun:
    """Run ``recipe`` in order until a step fails, defers a stage or needs approval.

    With ``resume``, the completed prefix of the latest run of the same recipe is
    skipped. A failed ``correct run`` step that a person repaired since is in that prefix,
    and the message of its outcome names the record (#1878). The first unfinished step and
    all following steps run again; a ``deeplasi-import`` that is the first unfinished step
    keeps the acquisitions its earlier attempt imported and imports only the others (#1778).
    Without ``resume``, the new run starts with an empty checkpoint. ``progress`` is called
    with the outcome of each step, and only there the outcome has the ``result`` of the command.
    """
    from tether.project.lock import _lifecycle_guard  # noqa: PLC0415, PLC2701

    checkpoint = _checkpoint_path(recipe)
    with ExitStack() as stack:
        try:
            checkpoint.parent.mkdir(parents=True, exist_ok=True)
            stack.enter_context(_lifecycle_guard(checkpoint))
            state = _resume_checkpoint(recipe, checkpoint) if resume else _Checkpoint(0)
            if state.run_id is None and state.completed == 0:
                state = _Checkpoint(0, uuid4().hex)
            _save_checkpoint(checkpoint, state)
        except OSError as exc:
            raise RecipeError(f"cannot start a recipe checkpoint: {exc}") from exc
        return _run_from_checkpoint(recipe, checkpoint, state, progress, resume=resume)


def _run_from_checkpoint(
    recipe: Recipe,
    checkpoint: Path,
    state: _Checkpoint,
    progress: Callable[[StepOutcome], None] | None,
    *,
    resume: bool = False,
) -> RecipeRun:
    outcomes: list[StepOutcome] = []
    stop: ApprovalStop | None = None
    first_unfinished = state.completed + 1 if resume else None
    for step in recipe.steps:
        if step.number <= state.completed:
            repaired = _person_repair(recipe, step, state.run_id) or ""
            outcome = StepOutcome(step.number, step.request.COMMAND, "skipped", repaired)
        else:
            try:
                if state.attempt_id is None and _project_of(step.request):
                    state = dataclasses.replace(state, attempt_id=uuid4().hex)
                    _save_checkpoint(checkpoint, state)
            except OSError as exc:
                outcome = StepOutcome(
                    step.number,
                    step.request.COMMAND,
                    "failed",
                    f"cannot record step attempt: {exc}",
                )
            else:
                outcome, stop = _run_step(
                    recipe, step, state, resumed=step.number == first_unfinished
                )
            if stop is not None:
                try:  # the attempt keeps its stop, also if a resume of it fails (#1536)
                    state = dataclasses.replace(
                        state, stop_step=stop.step, stop_subject=stop.subject
                    )
                    _save_checkpoint(checkpoint, state)
                except OSError:
                    pass  # the stopped job still records it, as before
            if outcome.state == "done" and not outcome.deferred:
                try:
                    state = _Checkpoint(step.number, state.run_id)
                    _save_checkpoint(checkpoint, state)
                except OSError as exc:
                    outcome = dataclasses.replace(
                        outcome, state="failed", message=f"cannot record recipe progress: {exc}"
                    )
        outcomes.append(dataclasses.replace(outcome, result=None))
        if progress is not None:
            progress(outcome)
        if outcome.state in ("failed", "stopped") or outcome.deferred:
            break
    return RecipeRun(recipe=recipe, steps=tuple(outcomes), stop=stop)


def plan_recipe(recipe: Recipe, *, resume: bool = False) -> list[str]:
    """Return what ``tether run --dry-run`` prints: each step, its inputs and approval steps.

    With ``resume``, it also reads the checkpoint and any relevant job records, and raises
    [`RecipeError`][] when one of them cannot be read.
    """
    registry = _registry()
    try:
        state = _resume_checkpoint(recipe, _checkpoint_path(recipe)) if resume else _Checkpoint(0)
    except OSError as exc:
        raise RecipeError(f"cannot find the completed steps of the recipe: {exc}") from exc
    total = len(recipe.steps)
    lines = [f"recipe {recipe.sha256[:12]} (version {recipe.version}), {total} step(s)"]
    for step in recipe.steps:
        request = step.request
        entry = registry.command(request.COMMAND)
        done = step.number <= state.completed
        skipped = " (done; skipped by --resume)" if done else ""
        lines.append(f"step {step.number}/{total}: tether {request.COMMAND}{skipped}")
        if done and (repaired := _person_repair(recipe, step, state.run_id)) is not None:
            lines.append(f"  {repaired}")
        for name in request.PATH_FIELDS:
            value = getattr(request, name)
            if value not in (None, (), ""):
                shown = ", ".join(value) if isinstance(value, tuple) else value
                lines.append(f"  {name}: {shown}")
        project = _project_of(request)
        lines.append(f"  job stored in: {project if project else '(no project; not stored)'}")
        for approval in entry.approval_steps:
            if step.policy is not None and step.policy.step == approval:
                lines.append(f"  approval step {approval}: policy {step.policy.text}")
            else:
                lines.append(f"  approval step {approval}: stops for a person (no policy)")
    return lines


def recipe_from_project(path: str | Path) -> list[Request]:
    """Return the requests of a project's completed jobs, in order (**Save as recipe**).

    These are the actions that made the present state of the project, in the order they
    completed (a job retried after a later one completed takes its place after it). A
    request that a later job repeats is kept again, since a job between the two can
    change what the repeat does.

    A model scan stores one job for each fit, and no fit is a command. The stored fits of a
    scan become its ``scan run`` request ([`tether.services.scan.scan_requests`][]), at the
    place of the first one. A fit that was not stored is left out. The job of a ``scan run``
    or ``scan retry`` step is left out too, because the fits it made speak for it.

    A ``source-checksum`` job is left out: ``tether run`` has no such command, and the job
    names its sources by ids of this project, which a new project does not have. It changes
    no result. Any other job that is not a command raises [`RecipeError`][].
    """
    from tether.project.jobs import JobState, read_jobs  # noqa: PLC0415

    registry = _registry()
    left_out = {c.COMMAND for c in (ScanRequest, ScanRetryRequest, SourceChecksumRequest)}
    found: list[tuple[str, Request]] = []
    scans: dict[str, list[ScanFitRequest]] = {}
    for job in read_jobs(path):  # in the order they were submitted, the order of a scan's fits
        if job.stored_state is not JobState.DONE or job.command in left_out:
            continue
        try:
            if job.command == ScanFitRequest.COMMAND:
                request = request_from_mapping(json.loads(job.request), ScanFitRequest)
                scans.setdefault(request.scan_id, []).append(request)
            else:
                request = registry.request_from_text(job.request)
        except ValueError as exc:  # a RequestError, or a text that is not JSON
            raise RecipeError(
                f"the job {job.job_id} holds a request this Tether cannot read: {exc}"
            ) from exc
        found.append((job.ended_utc, request))
    # As the other requests hold it: absolute, below the real folder that write_recipe uses.
    project = str(Path(path).parent.resolve() / Path(path).name)
    requests: list[Request] = []
    for _, request in sorted(found, key=lambda row: row[0]):
        if not isinstance(request, ScanFitRequest):
            requests.append(request)
        elif request.scan_id in scans:
            requests += scan_requests(project, scans.pop(request.scan_id))
    if not requests:
        raise RecipeError(f"{Path(path).name} has no completed job to save as a recipe")
    return requests
