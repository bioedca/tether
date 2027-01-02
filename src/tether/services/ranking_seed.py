# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""Seed a condition's ranker from the model of another condition, with the drift advisory (#644).

PRD §7.5: "A condition's model may be seeded from another condition; cross-condition use raises
an advisory (overridable) flag driven by a simple feature-distribution / FRET-range / SNR drift
signal." The application's **Seed from another condition…** uses these functions. A seed has
three steps:

1. [`read_seed_source`][] loads the model file that the curator chose. Choosing the file is the
   decision to trust it: a model file can run code when it loads (ADR-0035), so only the version
   that was chosen is unpickled.
2. [`seed_advisory`][] computes the drift advisory between the source model's condition and the
   condition to seed ([`tether.project.drift.cross_project_drift`][], which calls
   [`tether.ml.drift.condition_drift`][]). The source sample is the source condition's featured
   molecules in each project that the source model records; the target sample is the target
   condition's featured molecules in the open project. [`SeedAdvisory.axes`][] groups the
   per-feature verdicts by the three parts of the signal that the PRD names. The advisory is
   never a block: a flagged seed, or a seed whose drift could not be computed, goes ahead only
   with an explicit override, and the model records the override.
3. [`write_seed_held`][] writes the seed's record and its labels under the lock of the open
   project, and inside [`seed_model_lock`][], which refuses a seed whose fit could not save the
   model. The source model scores each undecided, featured molecule of the target condition, and
   its verdict enters ``/labels`` as a ``cross-condition-seed`` prior: accept when the model's
   ``P(good)`` is above one half, which is the class that the model itself predicts, else reject.
   A prior never sets ``curation_label``; a human label of the molecule supersedes it, and the
   decay law gives it the weight ``w₀ / (1 + n_human)`` (ADR-0036, ADR-0038). The method is the
   model-score label transfer that ADR-0038 names for the seeding operation. The condition's model
   is then fitted on these labels by the retrain of #640
   ([`tether.services.ranking.read_retrain`][]), so the model file keeps the seed's provenance.
   The project holds the [`SeedRecord`][tether.ml.persistence.SeedRecord] until a model is saved
   with it ([`tether.project.pending_seeds`][]), so a first fit that does not finish can be done
   in a later session (#1992, ADR-0182). The project keeps the record after that, for the first
   model of the condition that a correction takes the labels to (#2464).

**The seed mark.** [`seed_weight_now`][] gives the current weight of the provisional labels of
the condition and their total. The model area marks the model "seeded from <condition>" while
the provisional labels together weigh at least as much as **one human label**, that is while
``n_seed · w₀ / (1 + n_human) ≥ 1``. Below that, the seed's whole influence on the fit is less
than one label of the curator's, and the area says that the seed is negligible. The rule has no
tunable of its own: it compares the decay law's weight with the fixed human weight 1.0.

Like [`tether.services.ranking`][], these are plain functions and not registered service
commands (ADR-0100); the command-line route of a seed is a later issue. They import the core
only when they run.
"""

from __future__ import annotations

import os
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any

# The two PRD §11.2 defaults, from their one home in the core. Both modules import NumPy
# only, and only this module and the application's seed dialog import them, never a command.
from tether.ml.drift import DEFAULT_DRIFT_ALPHA
from tether.ml.weighting import DEFAULT_SEED_WEIGHT
from tether.services.base import CommandFailed, RequestRefused
from tether.services.ranking import _counted, _stored_minute

if TYPE_CHECKING:
    from collections.abc import Iterable, Iterator, Sequence

    from tether.ml.drift import DriftReport, FeatureDrift
    from tether.ml.persistence import PortableRankerModel, SeedRecord
    from tether.project.pending_seeds import ConditionSeed
    from tether.services.ranking import ModelSession

__all__ = [
    "DEFAULT_DRIFT_ALPHA",
    "DEFAULT_SEED_WEIGHT",
    "DRIFT_AXES",
    "SEED_ACCEPT_ABOVE",
    "AxisVerdict",
    "SeedAdvisory",
    "SeedSource",
    "SeedValuesRefused",
    "SeedWeight",
    "SeedWrite",
    "advisory_text",
    "condition_counts",
    "pending_rows",
    "pending_seed_text",
    "prior_keys",
    "read_seed_source",
    "seed_advisory",
    "seed_model_lock",
    "seed_summary",
    "seed_weight_now",
    "waiting_seeds",
    "write_seed_held",
]

#: A seed label is an accept when the source model's ``P(good)`` is above this value, else a
#: reject. One half is the class that a two-class model predicts (the larger probability), not
#: a tunable: the seed takes the model's own verdict.
SEED_ACCEPT_ABOVE = 0.5

#: The three parts of the drift signal that PRD §7.5 names, and the features of each. ``None``
#: is every feature: the feature distribution as a whole.
DRIFT_AXES: tuple[tuple[str, tuple[str, ...] | None], ...] = (
    ("Feature distribution", None),
    ("FRET range", ("fret_mean", "fret_var")),
    ("SNR", ("snr",)),
)


@dataclass(frozen=True, eq=False)
class SeedSource:
    """The source model of a seed: the file the curator chose, and the version that loaded.

    Attributes
    ----------
    path:
        The model file, as an absolute path.
    sha256:
        The SHA-256 of the version that was unpickled.
    model:
        The loaded model.
    """

    path: Path
    sha256: str
    model: PortableRankerModel

    @property
    def condition_id(self) -> str:
        """The condition of the source model."""
        return self.model.condition_id


def read_seed_source(path: str | Path) -> SeedSource:
    """Load the model file at ``path`` that the curator chose as the source of a seed.

    The file is hashed, and only that version is unpickled
    ([`load_model`][tether.ml.persistence.load_model] with ``expected_sha256``), so a file that
    changes after the choice is not run. Refused with [`RequestRefused`][] when there is no file
    or it is not a Tether model.
    """
    from tether.ml.persistence import PortableModelError, load_model  # noqa: PLC0415
    from tether.project.model_artifact import artifact_sha256  # noqa: PLC0415

    target = Path(os.path.abspath(path))
    try:
        digest = artifact_sha256(target)
    except OSError as exc:
        raise RequestRefused(f"the model file {target} cannot be read: {exc}") from None
    if digest is None:
        raise RequestRefused(f"no model file at {target}")
    try:
        model = load_model(target, expected_sha256=digest)
    except (OSError, PortableModelError, ValueError) as exc:
        raise RequestRefused(f"the model file {target} cannot be read: {exc}") from None
    return SeedSource(path=target, sha256=digest, model=model)


@dataclass(frozen=True)
class AxisVerdict:
    """One part of the drift signal: its features and whether any of them drifted.

    Attributes
    ----------
    name:
        ``"Feature distribution"``, ``"FRET range"`` or ``"SNR"`` ([`DRIFT_AXES`][]).
    features:
        The per-feature verdicts of the part, in feature order.
    drifted:
        ``True`` when a feature of the part drifted, ``False`` when each tested feature
        passed, ``None`` when no feature of the part could be tested.
    """

    name: str
    features: tuple[FeatureDrift, ...]
    drifted: bool | None


@dataclass(frozen=True)
class SeedAdvisory:
    """The drift advisory of one seed (PRD §7.5, ADR-0037).

    Attributes
    ----------
    source_condition, target_condition:
        The condition of the source model, and the condition to seed.
    report:
        The [`DriftReport`][tether.ml.drift.DriftReport] of
        [`condition_drift`][tether.ml.drift.condition_drift], or ``None`` when the drift could
        not be computed.
    problem:
        Why the drift could not be computed, else ``None``.
    needs_values:
        Whether the open project has no feature values. The seed reads them too, so the override
        does not help, and **Compute now** in the open project does (#2559).
    without_values:
        The project of the source model whose missing feature values stopped the check, else
        ``None``.
    detail:
        The technical cause of missing feature values, for a log, else ``None``.
    """

    source_condition: str
    target_condition: str
    report: DriftReport | None
    problem: str | None = None
    needs_values: bool = False
    without_values: Path | None = None
    detail: str | None = None

    @property
    def flagged(self) -> bool:
        """Whether the seed needs the override: the advisory flagged it, or it could not run."""
        return self.report is None or self.report.drifted

    @property
    def axes(self) -> tuple[AxisVerdict, ...]:
        """The verdict of each part of the signal ([`DRIFT_AXES`][]); empty with no report."""
        if self.report is None:
            return ()
        out = []
        for name, members in DRIFT_AXES:
            features = tuple(
                f for f in self.report.features if members is None or f.name in members
            )
            tested = [f for f in features if f.tested]
            drifted = None if not tested else any(f.drifted for f in tested)
            out.append(AxisVerdict(name=name, features=features, drifted=drifted))
        return tuple(out)


def _identity(path: str | Path) -> str:
    return os.path.normcase(os.path.realpath(path))


def _no_values_cause(path: str | Path) -> str | None:
    """Return the technical cause when the project at ``path`` has no feature values.

    ``None`` for a project that has them, and for one that cannot be read: that is another fault.
    """
    from tether.project.features import feature_matrix  # noqa: PLC0415
    from tether.services.ranking import _detail  # noqa: PLC0415

    try:
        feature_matrix(path)
    except KeyError as exc:
        return _detail(exc)
    except Exception:  # noqa: BLE001 - only names the project; the check gives its own cause
        return None
    return None


def seed_advisory(
    model: PortableRankerModel,
    project_path: str | Path,
    target_condition: str,
    *,
    alpha: float = DEFAULT_DRIFT_ALPHA,
) -> SeedAdvisory:
    """Compute the drift advisory between ``model``'s condition and ``target_condition``.

    The source sample is every featured molecule of the model's condition in each project the
    model records; the target sample is every featured molecule of ``target_condition`` in the
    project at ``project_path``. Read-only. A drift that cannot be computed is not an
    exception: the advisory then carries ``problem``, and [`SeedAdvisory.flagged`][] is true,
    so the seed needs the override. A recorded project that is missing or offline is never
    opened (PRD §5.4). When the open project has no feature values, that is the ``problem``,
    whatever else stopped the check, because the seed cannot go ahead without them (#2559).
    """
    from tether.project.condition_model import (  # noqa: PLC0415
        SourceProjectUnavailableError,
        _check_available,
    )
    from tether.project.drift import cross_project_drift  # noqa: PLC0415
    from tether.services.ranking import _NO_VALUES, _detail  # noqa: PLC0415

    source, target = model.condition_id, str(target_condition)
    paths = [Path(src.path) for src in model.source_projects]

    def failed(problem: str, cause: Exception | None = None) -> SeedAdvisory:
        detail = _no_values_cause(project_path)
        if detail is not None:
            return SeedAdvisory(source, target, None, _NO_VALUES, needs_values=True, detail=detail)
        if isinstance(cause, KeyError):
            for path in paths:
                detail = _no_values_cause(path)
                if detail == _detail(cause):  # this project stopped the check
                    problem = f"{path.name} has no feature values"
                    return SeedAdvisory(
                        source, target, None, problem, without_values=path, detail=detail
                    )
        return SeedAdvisory(source, target, None, problem)

    if not model.source_projects:
        return failed(
            "the source model records no project file, so the features of its condition "
            "cannot be read"
        )
    try:
        for path in paths:
            _check_available(path)
        report = cross_project_drift(paths, source, project_path, target, alpha=alpha)
    except SourceProjectUnavailableError as exc:
        return failed(f"the source project {exc.path} is {exc.reason}")
    except (KeyError, ValueError, OSError) as exc:
        return failed(str(exc).strip("'\""), exc)
    return SeedAdvisory(source, target, report)


def advisory_text(advisory: SeedAdvisory) -> str:
    """Return the advisory in three parts: what happened, why, and what to do."""
    source, target = advisory.source_condition, advisory.target_condition
    if advisory.report is None:
        override = "select “Use this seed anyway”: the model then records the override."
        if advisory.needs_values:
            todo = "Cancel, press Compute now in the Ranker dock, and seed again."
        elif advisory.without_values is not None:
            todo = (
                f"Open {advisory.without_values.name}, press Compute now there, then open this "
                f"project and seed again, or {override}"
            )
        else:
            todo = f"Make the source projects available and seed again, or {override}"
        return (
            f"The drift check could not run: {advisory.problem}. "
            f"Without it, Tether cannot tell whether condition {source} and condition "
            f"{target} are alike, and a model can give wrong verdicts on traces unlike its "
            f"own. {todo}"
        )
    report = advisory.report
    if report.drifted:
        return (
            f"The drift check flagged this seed: condition {source} and condition {target} "
            f"differ in {', '.join(report.drifted_features)}. "
            f"A model learns the traces of its own condition, so its verdicts on condition "
            f"{target} can be wrong. Cancel and curate by hand, choose the model of a closer "
            "condition, or select “Use this seed anyway”: the model then records the "
            "override."
        )
    return (
        f"The drift check found no drift between condition {source} and condition {target}: "
        f"each tested feature passes at α / n = {report.corrected_alpha:.3g}. "
        "The seed labels enter as provisional labels, and their weight decays as your "
        "human labels accrue."
    )


@dataclass(frozen=True)
class SeedWrite:
    """What [`write_seed_held`][] wrote.

    Attributes
    ----------
    n_accept, n_reject:
        How many seed labels are accepts and rejects.
    weight:
        The weight each seed label was written with, ``w₀ / (1 + n_human)``.
    n_human:
        The open project's human labels of the condition at the time of the seed.
    record:
        The [`SeedRecord`][tether.ml.persistence.SeedRecord] for the condition's model.
    """

    n_accept: int
    n_reject: int
    weight: float
    n_human: int
    record: SeedRecord

    @property
    def n_labels(self) -> int:
        """How many seed labels were written."""
        return self.n_accept + self.n_reject


class SeedValuesRefused(RequestRefused):
    """A seed is refused, and computing the feature values of the project (again) answers it.

    The message says so in plain words, as the refusal of a retrain does (#2403). ``detail`` is
    the technical cause, for a log.
    """

    def __init__(self, what: str, detail: str) -> None:
        """Say ``what`` is wrong with the feature values, and name **Compute now**."""
        from tether.services.ranking import _compute_first  # noqa: PLC0415

        super().__init__(_compute_first(what, here=True))
        self.detail = detail


@contextmanager
def seed_model_lock(session: ModelSession) -> Iterator[None]:
    """Hold the lock of the model that a seed will fit, around the write of the seed labels.

    ``session`` is the [`ModelSession`][tether.services.ranking.ModelSession] of the condition
    to seed. Refused with [`RequestRefused`][] before the body runs, so before any label is
    written, when the first fit could not save the model: another session holds the lock (the
    message names it), or there is a model file already (#1994). After the body the session
    keeps the lock for the fit. When the body raises, a lock that was taken here is released.
    """
    session.refresh()  # a lock that this session lost is taken again, or its holder is named
    held = session.owner
    try:
        parent, reason = session.take_parent()
        if reason is None and parent is not None:
            reason = (
                f"condition {session.condition_id} has a model, {session.path}; use Load model… "
                "to load it"
            )
        if reason is not None:
            raise RequestRefused(reason)
        yield
    except BaseException:
        if not held:
            session.close()
        raise


def write_seed_held(
    project: Any,
    source: SeedSource,
    target_condition: str,
    advisory: SeedAdvisory,
    *,
    override: bool,
    by: str | None = None,
    w0: float = DEFAULT_SEED_WEIGHT,
) -> SeedWrite:
    """Write the seed labels of ``target_condition`` from ``source``, under the held lock.

    ``project`` is a [`Project`][tether.project.core.Project] handle that holds the project's
    lock, as the application's session does. The source model scores each undecided molecule
    of the condition that has feature values; each gets one ``cross-condition-seed`` label in
    ``/labels``, an accept when its score is above [`SEED_ACCEPT_ABOVE`][] and a reject
    otherwise, at the weight ``w₀ / (1 + n_human)``. Before them, the seed's record is stored
    as waiting for a model ([`tether.project.pending_seeds`][]). Nothing else in the project
    changes.

    Refused with [`RequestRefused`][] before any write: the source is of the same condition
    (that is a load, not a seed), the advisory is of another pair of conditions, the advisory
    is flagged and ``override`` is false, the source model reads other feature columns than the
    project stores, or no undecided molecule of the condition has feature values. The refusal is
    a [`SeedValuesRefused`][] when the project has no feature values, or when none of the
    undecided molecules has them and the values do not match the molecules of the project. A failed
    write raises [`CommandFailed`][]; the labels are one write, so they are never half written,
    and a record whose labels were not written counts for no condition.
    """
    from tether.imaging.extract import read_molecules  # noqa: PLC0415
    from tether.io.generations import pending_label_ids  # noqa: PLC0415
    from tether.ml.persistence import SeedRecord  # noqa: PLC0415
    from tether.ml.weighting import seed_weight  # noqa: PLC0415
    from tether.project.features import feature_matrix  # noqa: PLC0415
    from tether.project.labels import (  # noqa: PLC0415
        LABEL_SOURCE_CROSS_CONDITION,
        CurationLabel,
        _utc_now_iso,
        append_provisional_labels,
        default_labeler,
    )
    from tether.project.pending_seeds import add_pending_seed, holding_for_seed  # noqa: PLC0415
    from tether.project.ranking import ranking_dataset  # noqa: PLC0415
    from tether.project.weighting import (  # noqa: PLC0415
        human_counts_by_condition,
        training_curation_codes,
    )
    from tether.services.ranking import (  # noqa: PLC0415
        _NO_VALUES,
        _VALUES_DO_NOT_MATCH,
        _detail,
    )

    target = str(target_condition)
    if source.condition_id == target:
        raise RequestRefused(
            f"the model is of condition {target} already; use Load model… to load it"
        )
    if (advisory.source_condition, advisory.target_condition) != (source.condition_id, target):
        raise RequestRefused("the drift advisory is of another pair of conditions")
    if advisory.flagged and not override:
        raise RequestRefused(
            "the drift advisory flagged this seed; it is used only with the override"
        )
    labeler = default_labeler() if by is None else by
    if not labeler.strip():
        raise RequestRefused("a seed needs the name of the curator")
    path = Path(project.path)
    try:
        project._assert_held_lock()
        try:
            stored = feature_matrix(path)
        except KeyError as exc:  # an edit, as of an analysis window, takes the values away
            raise SeedValuesRefused(_NO_VALUES, _detail(exc)) from exc
        molecules = read_molecules(path)
        pending = pending_label_ids(path)
    except SeedValuesRefused:
        raise
    except (OSError, KeyError, ValueError) as exc:
        raise CommandFailed(f"cannot read {path.name}: {str(exc).strip(chr(39))}") from exc
    except Exception as exc:  # noqa: BLE001 - a lock the session lost refuses the write
        raise RequestRefused(f"the project's lock is not held: {exc}") from exc
    if tuple(stored.feature_names) != tuple(source.model.feature_names):
        raise RequestRefused(
            f"the model was trained on the features {tuple(source.model.feature_names)}, and "
            f"the project stores {tuple(stored.feature_names)}"
        )

    def text(value: object) -> str:
        return value.decode() if isinstance(value, bytes) else str(value)

    by_id = {
        text(mid): (text(key), text(cond), int(label))
        for mid, key, cond, label in zip(
            molecules["molecule_id"],
            molecules["molecule_key"],
            molecules["condition_id"],
            molecules["curation_label"],
            strict=True,
        )
    }
    keys: list[str] = []
    rows: list[int] = []
    seen: set[str] = set()
    for i, mid in enumerate(stored.molecule_ids):
        key, cond, label = by_id.get(mid, ("", "", 0))
        if cond != target or label != int(CurationLabel.UNCURATED) or key in seen:
            continue
        seen.add(key)
        keys.append(key)
        rows.append(i)
    if not keys:
        undecided = (target, int(CurationLabel.UNCURATED))
        if undecided in {(cond, label) for _, cond, label in by_id.values()}:
            try:
                ranking_dataset(path)
            except ValueError as exc:
                raise SeedValuesRefused(_VALUES_DO_NOT_MATCH, _detail(exc)) from exc
        raise RequestRefused(
            f"no undecided molecule of condition {target} has feature values to seed"
        )
    import numpy as np  # noqa: PLC0415

    scores = np.asarray(source.model.score(stored.matrix[rows]), dtype=np.float64)
    labels = {
        key: CurationLabel.ACCEPT if score > SEED_ACCEPT_ABOVE else CurationLabel.REJECT
        for key, score in zip(keys, scores.tolist(), strict=True)
    }
    # The decay law's n_human counts the labels that train: a carried label that waits for
    # review is held out, as the fit and recompute_label_weights hold it out.
    eligible = training_curation_codes(
        molecules["molecule_id"], molecules["curation_label"], pending
    )
    n_human = human_counts_by_condition(molecules["condition_id"], eligible).get(target, 0)
    weight = seed_weight(int(n_human), w0=w0)
    timestamp = _utc_now_iso()
    report = advisory.report
    record = SeedRecord(
        source_condition=source.condition_id,
        source_path=str(source.path),
        source_sha256=source.sha256,
        project=str(path.absolute()),
        n_labels=len(labels),
        drifted=None if report is None else report.drifted,
        drifted_features=() if report is None else report.drifted_features,
        alpha=DEFAULT_DRIFT_ALPHA if report is None else report.alpha,
        override=advisory.flagged,
        labeler=labeler,
        timestamp=timestamp,
    )
    try:
        with holding_for_seed(project):  # a takeover waits for both writes
            add_pending_seed(path, target, record)  # first: the labels never lack it
            append_provisional_labels(
                path,
                labels,
                source=LABEL_SOURCE_CROSS_CONDITION,
                weight=weight,
                labeler=labeler,
                source_file=source.path.name,
                timestamp=timestamp,
            )
    except (KeyError, ValueError) as exc:
        raise CommandFailed(f"the seed labels were not written: {exc}") from exc
    except Exception as exc:  # noqa: BLE001 - a lost lock or a failed write; nothing written
        raise CommandFailed(f"the seed labels were not written: {exc}") from exc
    n_accept = sum(1 for v in labels.values() if v == CurationLabel.ACCEPT)
    return SeedWrite(
        n_accept=n_accept,
        n_reject=len(labels) - n_accept,
        weight=weight,
        n_human=int(n_human),
        record=record,
    )


def waiting_seeds(path: str | Path) -> dict[str, tuple[ConditionSeed, ...]]:
    """Return the seeds that the next fit of each condition can record (#1992, #2464).

    It is [`condition_seeds`][tether.project.pending_seeds.condition_seeds] of the project at
    ``path``, for the application: [`pending_seed_text`][] says what a model lacks.
    """
    from tether.project.pending_seeds import condition_seeds  # noqa: PLC0415

    return condition_seeds(path)


def prior_keys(project_path: str | Path) -> frozenset[str]:
    """Return the molecules that carry a provisional prior now, from ``/labels``. Read-only.

    A molecule carries a prior when its latest provisional event is an accept or a reject, which
    is the rule of the fit ([`tether.project.gbranking`][], ADR-0038). A ``/labels`` row holds the
    condition that the molecule had when the row was written, so this set has no conditions: read
    the condition of each molecule from ``/molecules``.
    """
    from tether.project.gbranking import _latest_provisional_labels  # noqa: PLC0415
    from tether.project.labels import read_labels  # noqa: PLC0415

    return frozenset(_latest_provisional_labels(read_labels(project_path)))


@dataclass(frozen=True)
class SeedWeight:
    """The current weight of a condition's provisional labels (PRD §7.5).

    Attributes
    ----------
    n_seed:
        The provisional labels that train now: in the open project, the molecules that carry
        a prior and no human label; in each other project the model records, its provisional
        rows at the model's last fit.
    n_human:
        The condition's human labels: in the open project now, in the other projects at the
        model's last fit.
    weight:
        The decay law's weight of each provisional label, ``w₀ / (1 + n_human)``.
    """

    n_seed: int
    n_human: int
    weight: float

    @property
    def total(self) -> float:
        """The weight of all the provisional labels together, ``n_seed · weight``."""
        return self.n_seed * self.weight

    @property
    def negligible(self) -> bool:
        """Whether the provisional labels together weigh less than one human label."""
        from tether.project.labels import HUMAN_WEIGHT  # noqa: PLC0415

        return self.total < HUMAN_WEIGHT


def seed_weight_now(
    model: PortableRankerModel,
    project_path: str | Path,
    *,
    open_n_human: int,
    open_n_seed: int,
    w0: float = DEFAULT_SEED_WEIGHT,
) -> SeedWeight:
    """Combine the open project's counts now with the model's record of its other projects.

    ``open_n_human`` and ``open_n_seed`` are the open project's counts of the condition, as the
    application's list shows them; each project the model records that is not the open one
    adds the counts of the model's last fit ([`SourceProject`][tether.ml.persistence.
    SourceProject]). Reads no file.
    """
    from tether.ml.weighting import seed_weight  # noqa: PLC0415

    own = _identity(project_path)
    others = [src for src in model.source_projects if _identity(src.path) != own]
    n_human = int(open_n_human) + sum(src.n_human for src in others)
    n_seed = int(open_n_seed) + sum(src.n_rows - src.n_human for src in others)
    return SeedWeight(n_seed=n_seed, n_human=n_human, weight=seed_weight(n_human, w0=w0))


def seed_summary(model: PortableRankerModel, weight: SeedWeight) -> str:
    """Return the lines of the model area about a model's seed (``""`` for an unseeded model)."""
    seed = model.seed
    if seed is None:
        return ""
    if seed.drifted is None:
        drift = "the drift check could not run, and the seed was used with the override"
    elif seed.drifted:
        drift = (
            f"the drift check flagged {', '.join(seed.drifted_features)}, and the seed was "
            "used with the override"
        )
    else:
        drift = "the drift check found no drift"
    head = (
        f"Seeded from condition {seed.source_condition}"
        if not weight.negligible
        else f"Seed from condition {seed.source_condition} is now negligible"
    )
    return (
        f"{head} ({Path(seed.source_path).name}, by {seed.labeler} at "
        f"{_stored_minute(seed.timestamp)}; {drift}).\n"
        f"Seed weight now: {_counted(weight.n_seed, 'provisional label')} at "
        f"{weight.weight:.4g} each (w₀ / (1 + {_counted(weight.n_human, 'human label')})), "
        f"{weight.total:.4g} together. The "
        "seed mark stays while they together weigh at least one human label."
    )


def pending_seed_text(
    seeds: Sequence[ConditionSeed] | None, model: PortableRankerModel | None
) -> str:
    """Return the line of the model area about the first of ``seeds`` that ``model`` lacks.

    ``seeds`` are those of the condition ([`waiting_seeds`][]; #1992, #2464). ``""`` when there
    is none, or when ``model`` has the record of each. A model with another seed record keeps its
    own, and the line says that the project keeps this one.
    """
    own = None if model is None else model.seed
    for seed in seeds or ():
        record = seed.record
        if own is None or (own.timestamp, own.source_sha256) != (
            record.timestamp,
            record.source_sha256,
        ):
            break
    else:
        return ""
    head = (
        f"A seed from condition {record.source_condition} ({Path(record.source_path).name}, by "
        f"{record.labeler} at {_stored_minute(record.timestamp)})"
    )
    if own is not None:
        return (
            f"{head} is not in this model, which has a seed record of its own. The project keeps "
            "the record."
        )
    if seed.waiting:
        # The words of the button: the fit that ranks an opened project records no seed.
        return f"{head} is not in a model yet: the next Retrain model that finishes records it."
    # Also the line of a model file that nobody has loaded, which can have the record already.
    return (
        f"{head} gave this condition provisional labels. Retrain model records the seed, unless "
        "the model has a seed record already."
    )


def pending_rows(project_path: str | Path) -> frozenset[int]:
    """Return the ``/molecules`` rows whose carried label waits for review: none of them trains.

    A re-extraction carries a label forward pending review; the fit and the decay law hold
    such a row out (``training_curation_codes`` in ``tether.project.weighting``). Read-only.
    """
    from tether.imaging.extract import read_molecules  # noqa: PLC0415
    from tether.io.generations import pending_label_ids  # noqa: PLC0415

    pending = pending_label_ids(project_path)
    if not pending:
        return frozenset()
    ids = read_molecules(project_path)["molecule_id"]
    return frozenset(
        i
        for i, mid in enumerate(ids)
        if (mid.decode() if isinstance(mid, bytes) else str(mid)) in pending
    )


def condition_counts(
    states: Iterable[Any],
    condition_of_row: dict[int, str],
    condition_id: str,
    pending: frozenset[int] = frozenset(),
) -> tuple[int, tuple[str, ...]]:
    """Count the open project's human-labeled rows of a condition, and list its undecided rows.

    ``states`` are the list's [`MoleculeState`][tether.services.curation.MoleculeState]s.
    Returns the number of the condition's ``/molecules`` rows that are accepted or rejected
    (the decay law's ``n_human``, ADR-0036) and the ``molecule_key`` of each of its rows that
    is undecided, one entry for each row, as the fit takes one training row for each. A row in
    ``pending`` ([`pending_rows`][]) is in neither, because it does not train.
    """
    from tether.services.curation import UNDECIDED  # noqa: PLC0415

    n_human = 0
    undecided: list[str] = []
    for state in states:
        if state is None or state.row in pending or condition_of_row.get(state.row) != condition_id:
            continue
        if state.curation == UNDECIDED:
            undecided.append(state.molecule_key)
        else:
            n_human += 1
    return n_human, tuple(undecided)
