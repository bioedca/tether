# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""The reads and the fit behind the application's ranker pre-sort (#639, PRD §7.5).

When a project opens, the application sorts the traces of each movie by the quality ranker
and shows, beside the trace, its score and its feature values. These functions do that work
for it, and they write nothing. Like [`tether.services.notices`][], they are plain functions
rather than registered service commands: a pre-sort changes what the list shows and stores
nothing, so it is not an action with a request (ADR-0100). They import the core only when
they run.

The work is in two parts, so that no project file is open while the model fits:

1. [`read_presort`][] reads the project once, on the thread that writes the project: the
   feature values of every molecule, and the training set that
   [`score_molecules`][tether.project.gbranking.score_molecules] fits on.
2. [`fit_presort`][] fits that model and scores every molecule, with no file open, so it can
   run on a background thread while the curator keeps working. Its scores are the scores of
   ``score_molecules`` for the same project.

[`presorted_rows`][] then gives the list order: the movies stay in file order, and the rows
of each movie follow [`ranker_ranking`][tether.project.gbranking.ranker_ranking]. The ranker
only reorders. It never hides, rejects or drops a row (PRD §7.5): a row with no score comes
after the scored rows of its movie, in file order.

[`FEATURE_DISPLAY`][] names each feature and its unit, from the ``/features/table`` reference
(``docs/reference/tether-format.md``).

[`recommended_rows`][] gives the "recommended next" badges of one movie (#642, PRD §7.5):
its undecided rows that the active-learning loop
([`recommend_batch`][tether.ml.active.recommend_batch]) would have a curator label first. It
reads the scores the pre-sort already holds, so it opens no file, and it never reorders.

[`similar_traces`][] is the read behind "Find similar" (#641, PRD §7.5 "find traces like
these"): the molecules nearest one molecule in feature space, inside its movie or its
condition. It writes nothing either.

**The condition's model (#640).** A condition's portable model is a file of its own
([`tether.ml.persistence`][]) that the project's ``/models`` reference names
([`tether.project.model_artifact`][]). [`ModelSession`][] holds one condition's model for
the open project, and the file's single-writer lock when this session is the condition's
owner-curator. The UC3 loop is again in parts, so that no file is open while a model fits:

1. [`read_retrain`][], on the thread that writes the project, takes the model's lock if it is
   free, recomputes the ``/labels`` weights of the open project by the decay law
   ([`tether.project.weighting.recompute_label_weights`][]) and reads the training rows of
   every project the condition's model records
   ([`tether.project.condition_model.condition_training_for`][]).
2. [`fit_retrain`][] fits the model on those rows, with no file open, on a background thread.
   A cancel discards the fit: nothing is saved.
3. [`save_retrain`][] saves the model under its lock and records it in the project's
   ``/models`` ([`tether.project.model_artifact.ModelWriter.save`][]).

The seed behind the condition's provisional labels, if the project holds its record
([`tether.project.pending_seeds`][]), goes into the first model that is saved after it
(#1992, ADR-0182): [`read_retrain`][] reads it and [`save_retrain`][] settles it. After a
correction of the condition, the first model of the corrected condition gets it too (#2464).

The three parts give the model of
[`train_condition_model`][tether.project.condition_model.train_condition_model] or
[`retrain_condition_model`][tether.project.condition_model.retrain_condition_model] for the
same labels and seeds. [`model_scores`][] and [`combined_fit`][] score the molecules of a
condition by its model for the pre-sort of the next movie.

A model file is unpickled only when the user chose it (**Load model…**) or this program saved
it: a model file can run code when it loads (ADR-0035), and the project's ``/models`` record
does not prove who wrote the file. [`ModelSession`][] keeps the trusted SHA-256 digests, and
[`load_model`][tether.ml.persistence.load_model] unpickles only the bytes of the trusted
version. Saving is a write, but it is not
a registered service command either: it belongs to the curation pass of the application,
and its command-line route is a later issue.
"""

from __future__ import annotations

import logging
import math
from contextlib import ExitStack, suppress
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from collections.abc import Iterable, Mapping, Sequence

    from tether.ml.persistence import PortableRankerModel, SeedRecord
    from tether.project.condition_model import ConditionTrainingSet
    from tether.project.gbranking import ScoringInputs
    from tether.project.lock import LockInfo
    from tether.project.model_artifact import ModelWriter

__all__ = [
    "BLEACH_DETECTOR_TEXT",
    "FEATURE_DISPLAY",
    "MODEL_SUFFIX",
    "SECOND_MOLECULE_FEATURE",
    "SIMILAR_SCOPES",
    "FeatureValue",
    "ModelNotRecordedError",
    "ModelSession",
    "PresortFit",
    "PresortRead",
    "RetrainRead",
    "SimilarTrace",
    "SimilarTraces",
    "combined_fit",
    "conditions_by_row",
    "default_model_path",
    "feature_values",
    "fit_presort",
    "fit_retrain",
    "format_value",
    "load_chosen_model",
    "model_scores",
    "open_model_sessions",
    "presorted_rows",
    "read_presort",
    "recommended_rows",
    "read_retrain",
    "remember_model",
    "save_retrain",
    "similar_traces",
]

_log = logging.getLogger(__name__)

#: ``feature name -> (label, unit)`` for the panel beside the trace, in the order of
#: [`FEATURE_NAMES`][tether.ml.features.FEATURE_NAMES]. A feature that a newer cache records
#: and this map does not name is shown by its own name, with no unit.
FEATURE_DISPLAY: dict[str, tuple[str, str]] = {
    "n_frames": ("Analysis window", "frames"),
    "total_intensity": ("Total intensity, mean(D + A)", "trace intensity"),
    "snr": ("Signal-to-noise, mean(D + A) / std(D + A)", "dimensionless"),
    "fret_mean": ("Mean apparent E", "dimensionless"),
    "fret_var": ("Variance of apparent E", "dimensionless"),
    "anticorr_lag0": ("Donor-acceptor correlation at lag 0", "dimensionless"),
    "anticorr_lag1_magnitude": ("|Cross-correlation| at lag 1", "dimensionless"),
    "neighbor_distance": ("Distance to the nearest spot", "pixels"),
    "aperture_overlap": ("Second molecule in the aperture", "flag"),
}

#: The feature that is the PRD's second-molecule-in-aperture flag (``1.0`` set, ``0.0`` not).
SECOND_MOLECULE_FEATURE = "aperture_overlap"

#: What the panel says of the PRD's single-anticorrelated-acceptor-then-donor-bleach
#: detector. No version of the feature cache computes it yet
#: ([`tether.ml.features`][] lists it as a later unit), so the panel names the flag and says
#: so, and never shows a value that was not computed.
BLEACH_DETECTOR_TEXT = "not computed by this version"


@dataclass(frozen=True)
class FeatureValue:
    """One feature of one molecule, as the panel shows it.

    Attributes
    ----------
    name:
        The column name in ``/features/table``.
    label, unit:
        The words and the unit the panel shows ([`FEATURE_DISPLAY`][]).
    value:
        The stored value; ``NaN`` where the feature is not defined for the molecule.
    """

    name: str
    label: str
    unit: str
    value: float


def _counted(n: int, word: str) -> str:
    """Return ``n`` and ``word``, which takes an s unless ``n`` is one."""
    return f"{n} {word}{'' if n == 1 else 's'}"


def format_value(value: float, unit: str) -> str:
    """Return the text of a value: ``"yes"``/``"no"`` for a flag.

    A value that is not finite (``NaN`` or an infinity) is ``"undefined"`` in every unit.
    """
    if not math.isfinite(value):
        return "undefined"
    if unit == "flag":
        return "yes" if value >= 0.5 else "no"
    if unit == "frames":
        return str(int(round(value)))
    return f"{value:.4g}"


@dataclass(frozen=True, eq=False)
class PresortRead:
    """What [`read_presort`][] read from a project, for the panel and for [`fit_presort`][].

    Attributes
    ----------
    feature_names:
        The column order of each entry of ``features_by_row``.
    features_by_row:
        The feature vector of each ``/molecules`` row that has a feature row, by row index.
    inputs:
        What the fit reads, or ``None`` when no model can be fitted.
    reason:
        Why no model can be fitted, in plain words, or ``None`` when ``inputs`` is set.
    row_of_id:
        The ``/molecules`` row of each ``molecule_id``.
    condition_of_row:
        The ``condition_id`` of each ``/molecules`` row (#640).
    detail:
        The technical cause of ``reason``, for a log, or ``None``.
    needs_values:
        Whether computing the feature values (again) answers ``reason``.
    """

    feature_names: tuple[str, ...] = ()
    features_by_row: dict[int, tuple[float, ...]] = field(default_factory=dict)
    inputs: ScoringInputs | None = None
    reason: str | None = None
    row_of_id: dict[str, int] = field(default_factory=dict)
    condition_of_row: dict[int, str] = field(default_factory=dict)
    detail: str | None = None
    needs_values: bool = False


@dataclass(frozen=True)
class PresortFit:
    """The outcome of [`fit_presort`][].

    Attributes
    ----------
    rank_by_row:
        The 0-based place of each scored ``/molecules`` row in the ranking, best first.
    score_by_row:
        The ``P(good)`` score of each scored ``/molecules`` row.
    n_train, n_good:
        How many labeled molecules the model fitted on, and how many of them are accepts.
    reason:
        Why no model was fitted, else ``None``; the maps are then empty.
    model_by_row:
        The words that name the condition's model behind the score of each ``/molecules`` row
        that such a model scored (#1920). A scored row that is not here has its score from the
        fit of the project itself, on ``n_train`` labels.
    """

    rank_by_row: dict[int, int] = field(default_factory=dict)
    score_by_row: dict[int, float] = field(default_factory=dict)
    n_train: int = 0
    n_good: int = 0
    reason: str | None = None
    model_by_row: dict[int, str] = field(default_factory=dict)


#: Why there is no ranking, in the words of the docks: no Python name and no path (#1924).
_NO_VALUES = "the project has no feature values"
_VALUES_DO_NOT_MATCH = "the feature values do not match the molecules of the project"


def _detail(exc: Exception) -> str:
    """Return the technical cause, for the log, without the quotation marks of a ``KeyError``."""
    return str(exc.args[0]) if isinstance(exc, KeyError) and exc.args else str(exc)


def _text(value: object) -> str:
    return value.decode("utf-8") if isinstance(value, bytes) else str(value)


def _molecule_rows(path: Path) -> tuple[dict[str, int], dict[int, str]]:
    import h5py  # noqa: PLC0415

    from tether.io.schema import TABLE  # noqa: PLC0415

    with h5py.File(path, "r") as f:
        if "molecules" not in f or TABLE not in f["molecules"]:
            return {}, {}
        table = f["molecules"][TABLE]
        ids = table.fields("molecule_id")[:]
        conditions = table.fields("condition_id")[:]
    return (
        {_text(mid): row for row, mid in enumerate(ids)},
        {row: _text(cid) for row, cid in enumerate(conditions)},
    )


def conditions_by_row(project_path: str | Path) -> dict[int, str]:
    """Return the ``condition_id`` of each ``/molecules`` row, as the project holds it now.

    For a [`PresortRead`][] made before a condition was corrected or merged (#1892): its
    ``condition_of_row`` names the old condition. Read-only: the project is closed again
    before this returns.
    """
    return _molecule_rows(Path(project_path))[1]


def read_presort(project_path: str | Path) -> PresortRead:
    """Read the feature values and the training set of a project. Read-only (#639).

    Each read opens the project and closes it again before this returns. No exception for a
    project that cannot be ranked: the result then has a ``reason`` instead of ``inputs``,
    and it keeps the feature values when there are any.

    - No ``/features/table``: no feature values and no model.
    - A human label with no feature row (a partial cache): the feature values, no model.
    - A feature row that does not match a molecule: no feature values and no model.
    """
    from tether.project.gbranking import (  # noqa: PLC0415
        FeatureCacheIncompleteError,
        read_scoring_inputs,
    )
    from tether.project.ranking import ranking_dataset  # noqa: PLC0415

    path = Path(project_path)
    row_of_id, condition_of_row = _molecule_rows(path)
    inputs = None
    reason = detail = None
    try:
        inputs = read_scoring_inputs(path)
        dataset = inputs.dataset
    except KeyError as exc:
        return PresortRead(
            reason=_NO_VALUES,
            detail=_detail(exc),
            needs_values=True,
            row_of_id=row_of_id,
            condition_of_row=condition_of_row,
        )
    except FeatureCacheIncompleteError as exc:
        reason = f"{len(exc.molecule_ids)} labeled molecule(s) have no feature values"
        detail = _detail(exc)
        dataset = ranking_dataset(path)
    except ValueError as exc:
        return PresortRead(
            reason=_VALUES_DO_NOT_MATCH,
            detail=_detail(exc),
            needs_values=True,
            row_of_id=row_of_id,
            condition_of_row=condition_of_row,
        )
    features = {
        row_of_id[mid]: tuple(float(v) for v in dataset.X[i])
        for i, mid in enumerate(dataset.molecule_ids)
        if mid in row_of_id
    }
    return PresortRead(
        feature_names=tuple(dataset.feature_names),
        features_by_row=features,
        inputs=inputs,
        reason=reason,
        detail=detail,
        needs_values=reason is not None,
        row_of_id=row_of_id,
        condition_of_row=condition_of_row,
    )


def fit_presort(read: PresortRead) -> PresortFit:
    """Fit the ranker on ``read`` and score every featured molecule; opens no file (#639).

    The scores and the order are those of
    [`score_molecules`][tether.project.gbranking.score_molecules] for the project ``read``
    came from. A project with no labels, or with labels of one class only, gives a
    [`PresortFit`][] with the reason and no scores.
    """
    from tether.project.gbranking import score_inputs  # noqa: PLC0415

    if read.inputs is None:
        return PresortFit(reason=read.reason or "no model")
    try:
        scored = score_inputs(read.inputs)
    except ValueError as exc:
        return PresortFit(reason=str(exc))
    rows = read.row_of_id
    ids = scored.dataset.molecule_ids
    score_by_row = {
        rows[mid]: float(score)
        for mid, score in zip(ids, scored.scores, strict=True)
        if mid in rows
    }
    rank_by_row = {
        rows[mid]: place for place, mid in enumerate(scored.sweep.molecule_ids) if mid in rows
    }
    training = read.inputs.training
    return PresortFit(
        rank_by_row=rank_by_row,
        score_by_row=score_by_row,
        n_train=training.n_train,
        n_good=training.n_good,
    )


def presorted_rows(movie_of_row: Sequence[str | None], rank_by_row: Mapping[int, int]) -> list[int]:
    """Return the order of a pre-sort: each movie's rows by rank, the movies in file order.

    ``movie_of_row`` is the ``movie_id`` of each row in file order (``None`` for a row with
    no movie). A movie keeps the place of its first row. Inside it, the rows with a rank come
    first, best first, then the rows with none in file order. The result is a permutation of
    ``range(len(movie_of_row))``: no row is dropped.
    """
    groups: dict[str | None, list[int]] = {}
    for row, movie in enumerate(movie_of_row):
        groups.setdefault(movie, []).append(row)
    order: list[int] = []
    for rows in groups.values():
        ranked = sorted((r for r in rows if r in rank_by_row), key=rank_by_row.__getitem__)
        order += ranked + [r for r in rows if r not in rank_by_row]
    return order


def feature_values(names: Iterable[str], vector: Sequence[float]) -> tuple[FeatureValue, ...]:
    """Pair a feature vector with the label and the unit of each of its ``names``."""
    out = []
    for name, value in zip(names, vector, strict=True):
        label, unit = FEATURE_DISPLAY.get(name, (name, ""))
        out.append(FeatureValue(name=name, label=label, unit=unit, value=float(value)))
    return tuple(out)


def recommended_rows(
    read: PresortRead,
    score_by_row: Mapping[int, float],
    rows: Iterable[int],
    decided: Iterable[int],
    *,
    count: int | None = None,
) -> tuple[int, ...]:
    """Return the ``/molecules`` rows of a movie to badge "recommended next"; opens no file.

    ``rows`` are the movie's ``/molecules`` rows and ``decided`` those a curator has accepted
    or rejected. The result is the rows of
    [`recommend_batch`][tether.ml.active.recommend_batch] over the ``molecule_id`` and the
    ``score_by_row`` score of each of ``rows``, most informative first. A row with no score
    is never badged, and ``count`` is
    [`DEFAULT_RECOMMEND_COUNT`][tether.ml.active.DEFAULT_RECOMMEND_COUNT] unless given.
    """
    from tether.ml.active import recommend_batch  # noqa: PLC0415

    id_of_row = {row: mid for mid, row in read.row_of_id.items()}
    own = [r for r in dict.fromkeys(rows) if r in id_of_row]
    if not own:
        return ()
    done = set(decided)
    badges = recommend_batch(
        [id_of_row[r] for r in own],
        [score_by_row.get(r, math.nan) for r in own],
        curated=[r in done for r in own],
        count=count,
    )
    return tuple(read.row_of_id[b.molecule_id] for b in badges)


# --- the condition's model: load, retrain, save (#640) --------------------------------------

#: The file suffix of a condition's model ([`tether.ml.persistence.save_model`][]).
MODEL_SUFFIX = ".tethermodel"

#: The fewest accepted and rejected training rows a fit needs: one of each class, the rule of
#: [`train_quality_ranker`][tether.ml.gbranker.train_quality_ranker].
_MIN_EACH_CLASS = 1


#: The names that Windows keeps for devices. It opens the device also when an extension follows.
_WINDOWS_DEVICES = frozenset(
    ("CON", "PRN", "AUX", "NUL", *(f"{port}{n}" for port in ("COM", "LPT") for n in "123456789¹²³"))
)


def default_model_path(project_path: str | Path, condition_id: str) -> Path:
    """Return the model file of ``condition_id`` when the project names none: beside it.

    ``<project folder>/<condition_id>.tethermodel``, with each character that a file name
    cannot hold replaced by ``_``, and with ``_`` before a name that Windows keeps for a device,
    such as ``NUL`` (on every system, so that they all find the same file). A project of the
    same condition in the same folder finds the same file, so one condition's model serves each
    of them (ADR-0035).
    """
    safe = "".join(c if c.isalnum() or c in "-_.+" else "_" for c in str(condition_id))
    name = safe.strip(".") or "condition"
    if name.partition(".")[0].upper() in _WINDOWS_DEVICES:
        name = f"_{name}"
    return Path(project_path).absolute().parent / f"{name}{MODEL_SUFFIX}"


def _local_minute(when: datetime) -> str:
    """Return ``when`` to the minute in the time of this computer, with its zone's name."""
    with suppress(OverflowError, OSError, ValueError):  # a stamp the platform cannot convert
        when = when.astimezone()
    return when.strftime("%Y-%m-%d %H:%M %Z")


def _stored_minute(stamp: str) -> str:
    """Return [`_local_minute`][] of a stored UTC ``stamp``, or ``stamp`` if it is no time."""
    try:
        when = datetime.fromisoformat(stamp)
    except ValueError:
        return stamp
    return _local_minute(when if when.tzinfo is not None else when.replace(tzinfo=UTC))


def _owner_text(exc: BaseException) -> str:
    """Return why this session cannot save the model, naming the session that can (#2374).

    ``exc`` is the ``LockedError``. Every refresh of a lock stamps it again, so its time is when
    the holder last renewed it. It is given in the time of this computer.
    """
    from tether.project.lock import DEFAULT_STALENESS_TIMEOUT_S  # noqa: PLC0415

    owner = getattr(exc, "owner", None)
    if owner is None:
        return "another session holds the model's lock"
    renewed = _local_minute(owner.acquired_at())
    if getattr(exc, "stale", False):
        renewed += f", more than {DEFAULT_STALENESS_TIMEOUT_S / 60:.0f} minutes ago"
    return (
        f"{owner.user}@{owner.host} holds the model's lock (last renewed {renewed}), "
        "and only that session can save the model"
    )


def _loss_text(exc: BaseException) -> str:
    """Return why this session lost the model's lock, naming who holds it now (#2472)."""
    from tether.project.lock import LockedError  # noqa: PLC0415

    if not isinstance(exc, LockedError):
        return str(exc)
    if exc.owner is not None:
        return _owner_text(exc)
    return "its lock file cannot be read" if exc.corrupt else "its lock file is gone"


#: Why a session cannot save while an earlier one of this window still has the lock (#2529).
_OWN_LOCK_LEFT = (
    "Tether itself still has the model's lock, because its release failed. Tether tries the "
    "release again, and Retrain model turns on after it"
)


class ModelSession:
    """One condition's model in the open project, and this session's rights on its file.

    Made by [`open_model_sessions`][] or [`ModelSession.open`][]. While this session holds the
    model file's single-writer lock ([`tether.project.model_artifact.model_writer`][]) it is
    the condition's owner-curator, and it alone saves the model. Otherwise ``unavailable``
    says why it cannot save, and the model, when it loads, still pre-sorts.

    A model file is unpickled only when its SHA-256 is trusted: a file can run code when it
    loads, so Tether loads only Tether-owned files (ADR-0035). ``trusted`` holds the digests
    the user chose (**Load model…**) or this program saved; the project's ``/models`` record
    is not a trust anchor, because whoever writes the project can write it too. A file of
    another digest is not loaded, and ``problem`` says how to load it (#640).

    Attributes
    ----------
    condition_id:
        The condition.
    path:
        The model file: the one the project's ``/models`` reference names, a file the user
        loaded, or [`default_model_path`][]. It need not exist yet.
    model:
        The loaded model, or ``None`` (no file yet, the file could not be read, or it is not
        trusted).
    sha256:
        The SHA-256 of the file version that ``model`` was loaded from or saved to, else
        ``None``.
    problem:
        Why a file that exists did not load, else ``None``.
    unavailable:
        Why this session cannot save the model, else ``None``.
    """

    def __init__(
        self,
        condition_id: str,
        path: Path,
        *,
        writable: bool,
        read_only_reason: str | None,
        trusted: set[str] | None = None,
    ) -> None:
        self.condition_id = str(condition_id)
        self.path = Path(path)
        self.model: PortableRankerModel | None = None
        self.sha256: str | None = None
        self.problem: str | None = None
        #: The trusted digests; shared with the caller, so a save here trusts its new version.
        self._trusted: set[str] = set() if trusted is None else trusted
        self.unavailable: str | None = (
            None if writable else (read_only_reason or "the project is open read-only")
        )
        #: The ``unavailable`` that a model file which is not loaded set, else ``None`` (#2386).
        self._file_refused: str | None = None
        self._writable = writable
        self._stack = ExitStack()
        self._writer: ModelWriter | None = None
        #: The model file and the lock record of a release that failed, for a retry (#1897).
        self._unreleased: tuple[Path, LockInfo] | None = None
        #: The sessions whose failed release keeps the model's lock from this one (#2529). They
        #: stay until the lock is taken, so that a take that fails is tried again (#2580).
        self._waits_for: list[ModelSession] = []
        #: The ``unavailable`` that the last take set when the file system failed, else ``None``.
        self._take_failed: str | None = None

    @classmethod
    def open(
        cls,
        condition_id: str,
        path: str | Path,
        *,
        writable: bool = True,
        read_only_reason: str | None = None,
        trusted: set[str] | None = None,
        trust_file: bool = False,
    ) -> ModelSession:
        """Open one condition's model file: take its lock when free, then load it.

        A file that does not exist yet loads nothing and takes no lock; the first save takes
        it. A file of another condition is not used, and ``problem`` says so. A file whose
        SHA-256 is not in ``trusted`` is not unpickled and takes no lock, unless
        ``trust_file`` says that the user chose this file: then the version that is there now
        loads, and ``sha256`` names it.
        """
        session = cls(
            condition_id,
            Path(path),
            writable=writable,
            read_only_reason=read_only_reason,
            trusted=trusted,
        )
        session._load(trust_file=trust_file)
        return session

    @property
    def owner(self) -> bool:
        """Whether this session holds the model file's lock."""
        return self._writer is not None

    def _take_lock(self) -> bool:
        from tether.project.lock import LockedError  # noqa: PLC0415
        from tether.project.model_artifact import ModelReadError, model_writer  # noqa: PLC0415

        if self._writer is not None:
            return True
        if not self._writable:
            return False
        self._retry_release()  # its own lock, left by a failed release, would refuse it
        try:
            self._writer = self._stack.enter_context(model_writer(self.path))
        except LockedError as exc:
            self.unavailable = _owner_text(exc)
            return False
        except OSError as exc:
            self.unavailable = self._take_failed = f"the model's lock cannot be taken: {exc}"
            if isinstance(exc, ModelReadError):  # the lock was taken; it can still be there
                self._unreleased = (self.path, exc.held)
                self._forget_released_lock()
                if self.release_pending and self not in self._waits_for:
                    self._waits_for.append(self)  # the next take needs that release (#2737)
            return False
        self.unavailable = None
        return True

    def trusts(self, digest: str | None) -> bool:
        """Whether the file version ``digest`` may be unpickled (``None``: no file to load)."""
        return digest is None or digest == self.sha256 or digest in self._trusted

    def _untrusted_text(self) -> str:
        return (
            f"the model file {self.path} is not loaded: a model file can run code, so Tether "
            "loads one only after you choose it with Load model…"
        )

    def _refuse_file(self, problem: str, unavailable: str) -> None:
        """Keep why the file at ``path`` is not used, until it is loaded or gone (#2386)."""
        self.problem = problem
        if self.unavailable is None:
            self.unavailable = self._file_refused = unavailable

    def _refuse_untrusted(self) -> str:
        """Keep that the file is not trusted, and return the reason."""
        problem = self._untrusted_text()
        self._refuse_file(
            problem,
            "the model file is not loaded; load it first (Load model…)"
            if self.model is None
            else "the model file changed after it was loaded; load it again (Load model…)",
        )
        return problem

    def recheck(self) -> bool:
        """End a refusal for a model file that was not loaded, once that file is gone (#2386).

        The session is then as a new one with no file: an earlier version that it had loaded is
        dropped with its lock, because no fit can continue it. Looks for the file only while the
        session keeps such a refusal; a file that cannot be looked for keeps it. Returns whether
        the refusal ended.
        """
        if self._file_refused is None:
            return False
        try:
            self.path.stat()
        except FileNotFoundError:
            if self.unavailable == self._file_refused:  # not a later reason, such as a lock
                self.close()
                self.model = self.sha256 = self.unavailable = None
            self.problem = self._file_refused = None
            return True
        except OSError:
            pass
        return False

    def _load(self, *, trust_file: bool = False) -> None:
        from tether.ml.persistence import PortableModelError, load_model  # noqa: PLC0415
        from tether.project.lock import LockError  # noqa: PLC0415
        from tether.project.model_artifact import artifact_sha256  # noqa: PLC0415

        self.model = None
        self.sha256 = None
        self.problem = None
        if not self.path.is_file():
            if self.path.exists():
                self.problem = f"{self.path} is not a file"
            return
        try:
            digest = artifact_sha256(self.path)
        except OSError as exc:
            self.problem = f"the model file {self.path} cannot be read: {exc}"
            return
        if digest is None:
            return
        if not (trust_file or self.trusts(digest)):
            self._refuse_untrusted()
            return
        try:
            if self._take_lock():
                assert self._writer is not None
                if self._writer.base_sha256 != digest:  # it changed since it was hashed
                    raise PortableModelError(f"{self.path} changed while it was opened")
                model = self._writer.load()
            else:
                model = load_model(self.path, expected_sha256=digest)
        except (OSError, PortableModelError, ValueError, LockError) as exc:
            self.problem = f"the model file {self.path} cannot be read: {exc}"
            self.close()
            return
        assert model is not None  # the version hashed above is a file
        if model.condition_id != self.condition_id:
            self.problem = (
                f"{self.path} is the model of condition {model.condition_id!r}, "
                f"not of {self.condition_id!r}"
            )
            self.close()
            return
        self.model = model
        self.sha256 = digest

    def summary(self) -> str:
        """Return the lines of the "Ranker model" area for this condition."""
        lines = [f"Condition {self.condition_id}."]
        model = self.model
        if model is None:
            lines.append(
                f"No model loaded: {self.problem}."
                if self.problem
                else f"No model loaded. A retrain makes the first one, in {self.path}."
            )
        else:
            humans = sum(src.n_human for src in model.source_projects)
            trained = (
                _counted(humans, "human label")
                if model.source_projects
                else _counted(model.n_train, "label")
            )
            lines.append(f"Model loaded from {self.path}.")
            lines.append(
                f"Last trained {_stored_minute(model.updated_utc)}, on {trained} "
                f"({_counted(model.n_train, 'training row')}, "
                f"{_counted(model.n_retrains, 'retrain')})."
            )
        if self.unavailable is not None:
            lines.append(f"Retrain unavailable: {self.unavailable}.")
        return "\n".join(lines)

    def take_parent(self) -> tuple[PortableRankerModel | None, str | None]:
        """Take the model file's lock and load the model that the next fit retrains.

        Returns ``(parent, None)``, where ``parent`` is ``None`` for a first fit, or
        ``(None, reason)`` when this session cannot fit the condition's model: another session
        holds the lock, or the file is not trusted, cannot be read or is of another condition.
        A file that is not trusted is not unpickled. When the file is not trusted or is of
        another condition, the session keeps the reason in ``problem`` and ``unavailable`` until
        [`recheck`][] finds no file (#2386), and does not keep a lock that this call took.
        """
        from tether.ml.persistence import PortableModelError  # noqa: PLC0415
        from tether.project.lock import LockError  # noqa: PLC0415
        from tether.project.model_artifact import artifact_sha256  # noqa: PLC0415

        held = self.owner
        try:
            if not self.trusts(artifact_sha256(self.path)):
                return None, self._refuse_untrusted()
        except OSError as exc:
            return None, str(exc)
        if not self._take_lock():
            return None, self.unavailable or "the model's lock is not held"
        assert self._writer is not None
        if not self.trusts(self._writer.base_sha256):  # it changed before the lock was taken
            if not held:
                self.close()
            return None, self._refuse_untrusted()
        try:
            parent = self._writer.load()
        except (LockError, OSError, PortableModelError) as exc:
            return None, str(exc)
        if parent is not None and parent.condition_id != self.condition_id:
            if not held:
                self.close()
            problem = f"{self.path} is the model of another condition"
            self._refuse_file(
                problem, "the model file is of another condition; load another one (Load model…)"
            )
            return None, problem
        return parent, None

    def refresh(self) -> None:
        """Refresh the lock of a long session; a lost lock makes the session read-only."""
        from tether.project.lock import LockError  # noqa: PLC0415

        if self._writer is None:
            return
        try:
            self._writer.refresh()
        except (LockError, OSError) as exc:
            self.close()
            self.unavailable = f"the model's lock was lost: {_loss_text(exc)}"

    @property
    def release_pending(self) -> bool:
        """Whether a lock of this session can still be on the disk because its release failed."""
        return self._unreleased is not None

    def _left_lock_on(self, path: Path) -> bool:
        """Whether the lock on ``path`` can be the one that this session failed to release."""
        from tether.project import lock  # noqa: PLC0415

        if self._unreleased is None:
            return False
        left, held = self._unreleased
        try:
            current = lock.read_lock(path)
        except (OSError, lock.LockError):  # it does not show whose lock it is
            return _same_file(left, path)
        return current is not None and current.nonce == held.nonce

    @property
    def take_pending(self) -> bool:
        """Whether the lock could not be taken after the release that this session waited for.

        The file system failed at that step. [`follow_release`][] tries it again (#2580).
        """
        failed = self._take_failed
        return bool(self._waits_for) and failed is not None and self.unavailable == failed

    def follow_release(self) -> bool:
        """Take the model's lock once the release that this session waits for is done (#2529).

        When another session took the lock first, ``unavailable`` names it. When the file system
        fails, [`take_pending`][] is true and the next call tries again. Returns whether
        ``unavailable`` changed. Does nothing for a session that waits for no release. A lock
        that this session itself left is released first (#2737).
        """
        self._retry_release()
        if any(s._left_lock_on(self.path) for s in self._waits_for):
            return False
        before = self.unavailable
        # Another reason came later when neither is true: the project can be read-only now.
        if self._waits_for and (before == _OWN_LOCK_LEFT or self.take_pending):
            self._take_lock()
        if not self.take_pending:
            self._waits_for = []
        return self.unavailable != before

    def _retry_release(self) -> None:
        from tether.project import lock  # noqa: PLC0415

        if self._unreleased is not None:
            with suppress(OSError):
                lock.release(*self._unreleased)  # it removes only the lock of this record
            self._forget_released_lock()

    def _forget_released_lock(self) -> None:
        """Drop the waiting release when the lock file shows that it has nothing to do.

        As for the project's lock: a file that cannot be read does not show it, and
        ``lock.release`` returns False for one instead of raising.
        """
        from tether.project import lock  # noqa: PLC0415

        if self._unreleased is None:
            return
        path, held = self._unreleased
        with suppress(OSError, lock.LockError):
            current = lock.read_lock(path)
            if current is None or current.nonce != held.nonce:
                self._unreleased = None

    def close(self) -> None:
        """Release the model file's lock, if this session holds it.

        A release that did not work, as on a network share that is away, raises
        nothing: ``release_pending`` is then true, and the next ``close`` tries it again (#1897).
        """
        self._retry_release()
        writer, self._writer = self._writer, None
        if writer is not None:
            self._unreleased = (writer.path, writer.held)
        try:
            self._stack.close()
        except OSError:
            if writer is None:
                raise
        self._forget_released_lock()

    def _hand_over_lock(self, new: ModelSession) -> None:
        """Give the held lock to ``new``, a session that loaded the same file without it."""
        writer = self._writer
        assert writer is not None
        writer.base_sha256, writer._current = new.sha256, new.model
        new._writer, self._writer = writer, None
        new._stack = self._stack.pop_all()
        new._writable, new.unavailable = True, None


def open_model_sessions(
    project_path: str | Path,
    condition_ids: Iterable[str],
    *,
    writable: bool,
    read_only_reason: str | None = None,
    trusted: set[str] | None = None,
) -> dict[str, ModelSession]:
    """Open the model of each of ``condition_ids`` that the project's ``/models`` names.

    A condition with no reference gets the model at [`default_model_path`][] when that file
    exists, else no model. A condition whose reference cannot be read gets no model and no
    retrain, and ``problem`` says why: a file found beside the project does not take its
    place. ``trusted`` is shared with every session ([`ModelSession`][]). Reads the project
    and the model files; writes only lock files.
    """
    from tether.project.model_artifact import read_model_reference  # noqa: PLC0415

    shared: set[str] = set() if trusted is None else trusted
    sessions: dict[str, ModelSession] = {}
    for cid in dict.fromkeys(str(c) for c in condition_ids):
        try:
            reference = read_model_reference(project_path, cid)
        except (OSError, ValueError) as exc:  # one condition's record; the others still load
            broken = ModelSession(
                cid,
                default_model_path(project_path, cid),
                writable=False,
                read_only_reason="the project's model reference cannot be read",
                trusted=shared,
            )
            broken.problem = f"the model reference of condition {cid} cannot be read: {exc}"
            sessions[cid] = broken
            continue
        path = (
            Path(reference.artifact_path)
            if reference is not None
            else default_model_path(project_path, cid)
        )
        sessions[cid] = ModelSession.open(
            cid, path, writable=writable, read_only_reason=read_only_reason, trusted=shared
        )
    return sessions


def _same_file(one: Path, other: Path) -> bool:
    try:
        return one.samefile(other)
    except OSError:
        return False


def load_chosen_model(
    old: ModelSession | None,
    condition_id: str,
    path: str | Path,
    read: PresortRead | None,
    *,
    writable: bool,
    read_only_reason: str | None = None,
    trusted: set[str] | None = None,
    waiting: Iterable[ModelSession] = (),
) -> tuple[ModelSession | None, str | None]:
    """Open the model file that the user chose, in place of the session ``old`` (#1897).

    Returns ``(session, None)``, and the caller then closes ``old``. Returns ``(None, reason)``
    when the file cannot be used: it does not load, or its model cannot score ``read``. When the
    release of the refused file's lock failed, it returns ``(session, reason)``: that session is
    closed and not for use, and the caller closes it again until ``release_pending`` is false
    (#2580). Until the new session is there, ``old`` keeps its model and its lock, so a refused
    file changes nothing, whatever happened to the file of ``old`` meanwhile. When ``old`` holds
    the lock of the same file, the new session takes that lock over.

    ``waiting`` are closed sessions whose release of a lock failed. A lock that one of them, or
    ``old``, left on the chosen file is released first. When that fails again, ``unavailable``
    of the new session says that Tether itself still has the lock, and
    [`ModelSession.follow_release`][] takes it later (#2529). It does so too when the release
    worked and the file system then failed while the lock was taken (#2580).
    """
    chosen = Path(path)
    left = [s for s in (old, *waiting) if s is not None and s._left_lock_on(chosen)]
    if old is not None and old.take_pending and _same_file(old.path, chosen):
        left.append(old)  # `new` tries the take of `old` again (#2580)
    for session in left:
        session._retry_release()
    same = old is not None and old.owner and _same_file(old.path, chosen)
    new = ModelSession.open(
        condition_id,
        old.path if same and old is not None else chosen,
        writable=writable and not same,  # `old` holds the lock of the same file
        read_only_reason=read_only_reason,
        trusted=trusted,
        trust_file=True,
    )
    problem = new.problem
    if new.model is None:
        problem = problem or f"no model file at {path}"
    elif read is not None:
        try:
            model_scores(new.model, read)
        except ValueError as exc:
            problem = f"the model cannot score this project: {exc}"
    if problem is not None:
        new.close()
        if not new.release_pending:
            return None, problem
        if old is not None and old._waits_for:  # `old` can wait for the lock of this file
            old._waits_for.append(new)
        return new, problem
    if same and old is not None:
        old._hand_over_lock(new)
    elif writable and not new.owner:
        new._waits_for += left  # it can wait for its own release too (#2737)
        if any(s._left_lock_on(new.path) for s in left):
            new.unavailable = _OWN_LOCK_LEFT
    return new, None


@dataclass(frozen=True, eq=False)
class RetrainRead:
    """What [`read_retrain`][] read, for [`fit_retrain`][].

    Attributes
    ----------
    condition_id:
        The condition of the model.
    parent:
        The model on disk that the fit retrains, or ``None`` for the first fit.
    training:
        The training rows, or ``None`` when ``reason`` is set.
    video_id:
        The movie whose labels the retrain folds in.
    reason:
        Why no fit can run, in plain words, else ``None``.
    seed:
        The seed whose labels the fit trains on
        ([`condition_seeds`][tether.project.pending_seeds.condition_seeds]), for the fit to
        record (#644, #1992, #2464). ``None`` when there is none, or when ``parent`` has a seed
        record of its own, which the fit carries forward.
    detail:
        The technical cause of ``reason``, for a log, or ``None``.
    needs_values:
        Whether computing the feature values of the open project (again) answers ``reason``.
    project_nonce:
        The nonce of the project's lock under which the training rows were read, for
        [`save_retrain`][] (#1897), or ``None`` when ``reason`` is set.
    """

    condition_id: str
    parent: PortableRankerModel | None = None
    training: ConditionTrainingSet | None = None
    video_id: str | None = None
    reason: str | None = None
    seed: SeedRecord | None = None
    detail: str | None = None
    needs_values: bool = False
    project_nonce: str | None = None


def _compute_first(what: str, here: bool) -> str:
    """Return ``what`` with how to compute the values; ``here`` is for the open project."""
    if here:
        return f"{what}; press Compute now to compute them"
    return f"{what}; open that project and press Compute now"


def _unusable_values(cause: Exception, sources: Sequence[Path], open_path: Path) -> Path | None:
    """Return the project whose feature values stopped the training read, else ``None`` (#2142).

    ``cause`` is what ``condition_training_for`` raised. It does not carry its project, so
    this reads the values again in the same order (the model's ``sources``, then the open
    project) and stops at the first that cannot be read. That project is the answer only
    when it fails with the words of ``cause``: any other fault did not stop the fit. No
    exception, whatever a file holds.
    """
    from tether.project.condition_model import _identity  # noqa: PLC0415, PLC2701
    from tether.project.ranking import ranking_dataset  # noqa: PLC0415

    paths = list(sources)
    if _identity(open_path) not in {_identity(path) for path in paths}:
        paths.append(open_path)
    for path in paths:
        try:
            ranking_dataset(path)
        except Exception as exc:  # noqa: BLE001 - only names the project; the refusal stands
            same = type(exc) is type(cause) and exc.args == cause.args
            return path if same else None
    return None


def read_retrain(
    session: ModelSession,
    project: Any,
    *,
    video_id: str | None,
) -> RetrainRead:
    """Read what a retrain of ``session``'s model fits on, on the thread that writes the project.

    Takes the model file's lock if it is free, rewrites the ``/labels`` weights of the open
    ``project`` (a [`Project`][tether.project.core.Project] handle that holds the project's
    lock) by the decay law, and reads the condition's training rows from every project the
    model records. A model file that the session does not trust ([`ModelSession`][]) is not
    unpickled. No exception for a retrain that cannot run: the result then carries the
    ``reason``, for example how many labels a first fit still needs. The seed whose labels
    train goes to the fit, which records it on the model, unless the model on disk has a seed
    record of its own (#644, #1992). A model of the condition before a correction can have that
    record already: the model of the corrected condition then gets the same one (#2464). The
    seed can be in each project whose rows train: a waiting seed comes before one that a model
    has already, then the open project before the others.
    """
    from tether.project.condition_model import (  # noqa: PLC0415, PLC2701
        SourceProjectUnavailableError,
        _identity,
        _project_path,
        condition_training_for,
    )
    from tether.project.gbranking import FeatureCacheIncompleteError  # noqa: PLC0415
    from tether.project.lock import LockError  # noqa: PLC0415
    from tether.project.pending_seeds import condition_seeds  # noqa: PLC0415
    from tether.project.weighting import recompute_label_weights  # noqa: PLC0415

    cid = session.condition_id
    parent, refused = session.take_parent()
    if refused is not None:
        return RetrainRead(cid, reason=refused)
    try:
        # This session's own project lock, not only "no other writer": a lock that another
        # writer took and released since is refused, as the other curation writes do (§5.4).
        nonce = project._assert_held_lock()
        recompute_label_weights(project)
        training = condition_training_for(parent, project, condition_id=cid)
    except FeatureCacheIncompleteError as exc:
        here = _identity(exc.path) == _identity(_project_path(project))
        of = "" if here else f" of {exc.path.name}"
        what = f"{len(exc.molecule_ids)} labeled molecule(s){of} have no feature values"
        return RetrainRead(
            cid,
            parent=parent,
            reason=_compute_first(what, here),
            detail=_detail(exc),
            needs_values=here,
        )
    except (KeyError, ValueError) as exc:
        if parent is not None and not parent.source_projects:
            reason = (
                "the model does not record the projects it was trained on, so a retrain would "
                "forget their labels"
            )
            return RetrainRead(cid, parent=parent, reason=reason, detail=_detail(exc))
        recorded = () if parent is None else parent.source_projects
        sources = [_project_path(source.path) for source in recorded]
        open_path = _project_path(project)
        path = _unusable_values(exc, sources, open_path)
        if path is None:
            return RetrainRead(cid, parent=parent, reason=_detail(exc), detail=_detail(exc))
        here = _identity(path) == _identity(open_path)
        if isinstance(exc, KeyError):
            what = _NO_VALUES if here else f"{path.name} has no feature values"
        elif here:
            what = _VALUES_DO_NOT_MATCH
        else:
            what = f"the feature values of {path.name} do not match its molecules"
        return RetrainRead(
            cid,
            parent=parent,
            reason=_compute_first(what, here),
            detail=_detail(exc),
            needs_values=here,
        )
    except (OSError, SourceProjectUnavailableError, LockError) as exc:
        return RetrainRead(cid, parent=parent, reason=str(exc))
    seed = None
    if parent is None or parent.seed is None:
        try:
            # The open project first, then each other project whose provisional labels train.
            sources = sorted(
                (src.path for src in training.sources if src.n_rows > src.n_human),
                key=lambda path: _identity(Path(path)) != _identity(_project_path(project)),
            )
            seeds = [seed for path in sources for seed in condition_seeds(path).get(cid, ())]
            seed = next((s.record for s in sorted(seeds, key=lambda s: not s.waiting)), None)
        except (OSError, KeyError, ValueError) as exc:
            # No fit without it: the model would train on the seed's labels and not say so.
            reason = "the seed record of the condition cannot be read"
            return RetrainRead(cid, parent=parent, reason=reason, detail=_detail(exc))
    good, bad = training.n_good, training.n_train - training.n_good
    if good < _MIN_EACH_CLASS or bad < _MIN_EACH_CLASS:
        return RetrainRead(
            cid,
            parent=parent,
            reason=(
                f"a fit needs at least {_MIN_EACH_CLASS} accepted and {_MIN_EACH_CLASS} "
                f"rejected label of condition {cid}; it has {good} accepted and {bad} rejected"
            ),
        )
    return RetrainRead(
        cid,
        parent=parent,
        training=training,
        video_id=video_id,
        seed=seed,
        project_nonce=nonce,
    )


def fit_retrain(read: RetrainRead, *, cancel: Any = None, progress: Any = None) -> Any:
    """Fit the model on ``read``; opens no file, so it can run on a background thread.

    ``cancel`` and ``progress`` are the [`CancelToken`][tether.gui.tasks.CancelToken] and the
    [`ProgressReport`][tether.gui.tasks.ProgressReport] of a background task, or ``None``. A
    cancel before the fit ends discards it: the work raises the token's ``TaskCancelled``.
    """
    from tether.project.condition_model import fit_condition_training  # noqa: PLC0415

    if read.training is None:
        raise ValueError(read.reason or "nothing to fit")
    if progress is not None:
        progress.report(0, 1)
    if cancel is not None:
        cancel.raise_if_cancelled()
    model = fit_condition_training(
        read.parent, read.training, video_id=read.video_id, seed=read.seed
    )
    if cancel is not None:
        cancel.raise_if_cancelled()
    if progress is not None:
        progress.report(1, 1)
    return model


class ModelNotRecordedError(RuntimeError):
    """The model file was saved, and the project's ``/models`` reference was not (#640).

    The session uses the saved model. The reference still names the earlier version until a
    later save or **Load model…** records it again.

    Attributes
    ----------
    sha256:
        The SHA-256 of the file that was written.
    """

    def __init__(self, path: Path, sha256: str, cause: BaseException) -> None:
        self.sha256 = sha256
        super().__init__(
            f"the model was saved to {path}, but the project does not record it: {cause}"
        )


def save_retrain(
    session: ModelSession,
    model: PortableRankerModel,
    project: Any,
    *,
    project_nonce: str | None = None,
) -> str:
    """Save ``model`` under the session's lock and record it in ``project``'s ``/models``.

    ``project_nonce`` is the ``project_nonce`` of the [`RetrainRead`][] that ``model`` was fitted
    on. The save is then refused when ``project`` lost its lock since, also when the other writer
    has released it again (#1897).

    Returns the SHA-256 of the file written, which the session then trusts. Raises what
    [`ModelWriter.save`][tether.project.model_artifact.ModelWriter.save] raises when the
    file on disk is unchanged; ``ModelNotRecordedError`` when the file was saved but the
    reference was not; ``RuntimeError`` when the session does not hold the lock. The waiting
    seed that ``model`` records is then settled in the project (#1992).
    """
    writer = session._writer
    if writer is None:
        raise RuntimeError(session.unavailable or "the model's lock is not held")
    before = writer.base_sha256
    try:
        digest = writer.save(model, project=project, project_nonce=project_nonce)
    except Exception as exc:
        if writer.base_sha256 == before:
            raise  # nothing was written
        digest = str(writer.base_sha256)  # the file is the new model; its record failed
        _adopt(session, model, digest)
        raise ModelNotRecordedError(session.path, digest, exc) from exc
    _adopt(session, model, digest)
    _settle_seed(model, project)
    return digest


def _settle_seed(model: PortableRankerModel, project: Any) -> None:
    """Settle the waiting seed of ``project`` that the saved ``model`` records (#1992).

    A failed write is logged and not raised: the model is saved, and its record is what a later
    fit carries forward, so the row can wait for the next save.
    """
    from tether.project.pending_seeds import holding_for_seed, settle_seed  # noqa: PLC0415

    if model.seed is None:
        return
    try:
        with holding_for_seed(project):
            settle_seed(project.path, model.condition_id, model.seed)
    except Exception as exc:  # noqa: BLE001 - the model is saved; the next save settles it
        _log.warning("the seed of condition %s still waits: %s", model.condition_id, exc)


def _adopt(session: ModelSession, model: PortableRankerModel, digest: str) -> None:
    session._trusted.add(digest)  # this program wrote it
    session.model = model
    session.sha256 = digest
    session.problem = None


def model_scores(model: PortableRankerModel, read: PresortRead) -> dict[int, float]:
    """``P(good)`` of each featured ``/molecules`` row of ``model``'s condition; opens no file.

    Raises
    ------
    ValueError
        The project stores other feature columns than the model was trained on.
    """
    import numpy as np  # noqa: PLC0415

    if tuple(read.feature_names) != tuple(model.feature_names):
        raise ValueError(
            f"the model was trained on the features {tuple(model.feature_names)}, and the "
            f"project stores {tuple(read.feature_names)}"
        )
    rows = [
        row
        for row in sorted(read.features_by_row)
        if read.condition_of_row.get(row) == model.condition_id
    ]
    if not rows:
        return {}
    X = np.asarray([read.features_by_row[r] for r in rows], dtype=np.float64)
    values = np.asarray(model.score(X), dtype=np.float64).tolist()
    return {row: float(s) for row, s in zip(rows, values, strict=True)}


def combined_fit(
    read: PresortRead,
    base: PresortFit | None,
    scores: Mapping[int, float],
    models: Mapping[int, str],
) -> PresortFit:
    """Return the pre-sort of ``base`` with ``scores`` in place of the rows they name.

    ``scores`` are the rows that a condition's model scores ([`model_scores`][]), and ``models``
    names that model for each of them
    ([`condition_model_identity`][tether.services.ranking_reject.condition_model_identity]);
    every other row keeps the model that ``base`` names for it. The rank of
    every scored row is its place in one ranking of all of them, best first, with ties broken
    on the ``molecule_id`` ([`rank_by_score`][tether.ml.ranking.rank_by_score]); a pre-sort
    compares ranks inside a movie only.
    """
    from tether.ml.ranking import rank_by_score  # noqa: PLC0415

    kept = base if base is not None and base.reason is None else PresortFit()
    merged = {**kept.score_by_row, **scores}
    named = {**kept.model_by_row, **{row: models[row] for row in scores}}
    id_of_row = {row: mid for mid, row in read.row_of_id.items()}
    rows = [row for row in sorted(merged) if row in id_of_row]
    ranked = rank_by_score([id_of_row[r] for r in rows], [merged[r] for r in rows]).molecule_ids
    rank_by_row = {read.row_of_id[mid]: place for place, mid in enumerate(ranked)}
    return PresortFit(
        rank_by_row=rank_by_row,
        score_by_row={r: merged[r] for r in rows},
        n_train=0 if base is None else base.n_train,
        n_good=0 if base is None else base.n_good,
        model_by_row={r: named[r] for r in rows if r in named},
    )


def remember_model(session: ModelSession, project: Any) -> None:
    """Record ``session``'s loaded model in ``project``'s ``/models``, so the next open loads it.

    A write to the open ``project`` (a writable [`Project`][tether.project.core.Project]
    handle) only: the model file is not changed. The record names the version that the session
    loaded, also when the file holds a newer one by now (#1897). Raises what
    [`record_model_reference`][tether.project.model_artifact.record_model_reference] raises.
    """
    from tether.project.model_artifact import record_model_reference  # noqa: PLC0415

    if session.model is None:
        raise ValueError(session.problem or "no model is loaded")
    record_model_reference(project, session.model, session.path, artifact_sha256=session.sha256)


# --- "find traces like these" (#641) ------------------------------------------------------

#: The scopes of [`similar_traces`][]: the reference's movie (the default), or every movie of
#: its condition in the project.
SIMILAR_SCOPES = ("movie", "condition")


@dataclass(frozen=True)
class SimilarTrace:
    """One molecule of a [`SimilarTraces`][] result.

    Attributes
    ----------
    row:
        The molecule's ``/molecules`` row.
    molecule_id, molecule_key:
        Its identity.
    distance:
        The standardized feature-space distance to the reference
        ([`tether.ml.similarity`][]).
    rank:
        Its 1-based place in the result, the nearest first.
    """

    row: int
    molecule_id: str
    molecule_key: str
    distance: float
    rank: int


@dataclass(frozen=True)
class SimilarTraces:
    """The outcome of [`similar_traces`][].

    Attributes
    ----------
    row:
        The reference's ``/molecules`` row.
    scope:
        ``"movie"`` or ``"condition"`` ([`SIMILAR_SCOPES`][]).
    scope_id:
        The ``movie_id`` or the ``condition_id`` the result is inside.
    results:
        The molecules of the scope nearest the reference first, the reference left out.
    features:
        The labels of the features that the distance reads: each one varies over the
        searchable molecules, and each counts the same after its standardization.
    constant_features:
        The labels of the features with one value for every searchable molecule. They add
        nothing to any distance.
    n_unsearchable:
        How many molecules of the scope have no distance: those with no feature row (a
        partial cache) and those with an undefined feature value. They are not in
        ``results`` and stay in the project.
    reason:
        Why there is no result, in plain words, else ``None``.
    detail:
        The technical cause of ``reason``, for a log, or ``None``.
    needs_values:
        Whether computing the feature values (again) answers ``reason``.
    """

    row: int
    scope: str
    scope_id: str = ""
    results: tuple[SimilarTrace, ...] = ()
    features: tuple[str, ...] = ()
    constant_features: tuple[str, ...] = ()
    n_unsearchable: int = 0
    reason: str | None = None
    detail: str | None = None
    needs_values: bool = False


def _scope_columns(path: Path) -> tuple[list[str], list[str], list[str], list[str]]:
    import h5py  # noqa: PLC0415

    from tether.io.schema import TABLE  # noqa: PLC0415

    with h5py.File(path, "r") as f:
        if "molecules" not in f or TABLE not in f["molecules"]:
            return [], [], [], []
        table = f["molecules"][TABLE]
        columns = [
            [_text(v) for v in table.fields(name)[:]]
            for name in ("molecule_id", "molecule_key", "movie_id", "condition_id")
        ]
    return columns[0], columns[1], columns[2], columns[3]


def similar_traces(project_path: str | Path, row: int, *, scope: str = "movie") -> SimilarTraces:
    """Rank the molecules of ``row``'s movie or condition by their similarity to it (#641).

    The ranking is that of [`similar_molecules`][tether.project.features.similar_molecules]
    for the molecule of ``/molecules`` row ``row``, over the project's whole feature cache,
    with only the molecules of the scope kept, in the same order and with the same
    distances. So a molecule's distance does not change with the scope. Read-only: each read
    opens the project and closes it again before this returns.

    Not an exception but a ``reason``, with no results: no ``/molecules`` row ``row``, no
    feature values, a reference with no feature row or an undefined value, and the scope
    ``"condition"`` for a molecule with no condition.

    Raises
    ------
    ValueError
        ``scope`` is not one of [`SIMILAR_SCOPES`][].
    """
    import numpy as np  # noqa: PLC0415

    from tether.ml.similarity import build_similarity_index  # noqa: PLC0415
    from tether.project.features import feature_matrix  # noqa: PLC0415

    if scope not in SIMILAR_SCOPES:
        raise ValueError(f"scope must be one of {SIMILAR_SCOPES}, got {scope!r}")
    path = Path(project_path)
    ids, keys, movies, conditions = _scope_columns(path)
    if not 0 <= row < len(ids):
        return SimilarTraces(row=row, scope=scope, reason="the molecule is not in the project")
    scope_of = movies if scope == "movie" else conditions
    scope_id = scope_of[row]
    if not scope_id:
        what = "movie" if scope == "movie" else "condition"
        return SimilarTraces(row=row, scope=scope, reason=f"the molecule has no {what}")
    try:
        stored = feature_matrix(path)
        index = build_similarity_index(stored)
    except KeyError as exc:
        return SimilarTraces(
            row=row,
            scope=scope,
            scope_id=scope_id,
            reason=_NO_VALUES,
            detail=_detail(exc),
            needs_values=True,
        )
    except ValueError as exc:
        return SimilarTraces(
            row=row,
            scope=scope,
            scope_id=scope_id,
            reason=_VALUES_DO_NOT_MATCH,
            detail=_detail(exc),
            needs_values=True,
        )
    try:
        neighbors = index.query(ids[row])
    except KeyError as exc:
        return SimilarTraces(
            row=row,
            scope=scope,
            scope_id=scope_id,
            reason="the molecule has no feature values",
            detail=_detail(exc),
            needs_values=True,
        )
    except ValueError:
        reason = "the molecule has an undefined feature value, so it has no distance"
        return SimilarTraces(row=row, scope=scope, scope_id=scope_id, reason=reason)
    row_of_id = {mid: r for r, mid in enumerate(ids)}
    in_scope = [
        n
        for n in neighbors
        if n.molecule_id in row_of_id and scope_of[row_of_id[n.molecule_id]] == scope_id
    ]
    results = tuple(
        SimilarTrace(
            row=row_of_id[n.molecule_id],
            molecule_id=n.molecule_id,
            molecule_key=keys[row_of_id[n.molecule_id]],
            distance=float(n.distance),
            rank=place,
        )
        for place, n in enumerate(in_scope, start=1)
    )
    # The index scales each feature by its std over the searchable molecules, and a feature
    # whose std is 0 there adds 0 to every distance (build_similarity_index).
    matrix = np.asarray(stored.matrix, dtype=np.float64)
    searchable = matrix[np.isfinite(matrix).all(axis=1)]
    varies = (
        searchable.std(axis=0) > 0.0
        if searchable.shape[0]
        else np.zeros(len(index.feature_names), bool)
    )
    labels = [FEATURE_DISPLAY.get(name, (name, ""))[0] for name in index.feature_names]
    return SimilarTraces(
        row=row,
        scope=scope,
        scope_id=scope_id,
        results=results,
        features=tuple(label for label, v in zip(labels, varies, strict=True) if v),
        constant_features=tuple(label for label, v in zip(labels, varies, strict=True) if not v),
        n_unsearchable=sum(
            1
            for mid, own in zip(ids, scope_of, strict=True)
            if own == scope_id and not index.contains(mid)
        ),
    )
