# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""Compute a project's feature values, the input of the ranker and of similar traces (#1967).

The quality ranker and **Find similar traces** read each molecule's feature values from the
project's feature cache, ``/features/table`` (PRD §7.5). The values are written by
[`compute_features`][tether.project.features.compute_features]. The registered service
command ``compute-feature-values`` ([`ComputeFeatureValuesRequest`][], [`run`][]) is the route
to it from the application and from the command line (FR-PARITY), and a recipe can name it.

The command computes the values of every molecule, with the default arguments of that
function: the background-subtracted traces, each sliced to its analysis window, rejected
molecules included. It takes the same steps in the same order, one molecule at a time, so a
job can report how far it is and stop between two molecules; a stop writes nothing. The
written table is the one a direct call writes, and a test holds the two equal. With
``missing_only`` it writes nothing when every molecule has its values already. The cache is
one table, so when any molecule lacks its values the command computes them all again.

[`feature_coverage`][] reads how many molecules lack values, so the application can say so in
plain words before a ranker fit or a similar-trace search, and offer **Compute now**.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any, ClassVar

from tether.services.base import CommandFailed, Request, RequestRefused

__all__ = [
    "ComputeFeatureValuesRequest",
    "ComputeFeatureValuesResult",
    "FeatureCoverage",
    "FeatureValuesStopped",
    "compute_feature_values",
    "feature_coverage",
    "run",
]


@dataclass(frozen=True, kw_only=True)
class ComputeFeatureValuesRequest(Request):
    """Compute the feature values of every molecule of ``project`` (#1967).

    ``missing_only`` writes nothing when every molecule has its values already.
    """

    COMMAND: ClassVar[str] = "compute-feature-values"
    VERSION: ClassVar[int] = 1
    PATH_FIELDS: ClassVar[tuple[str, ...]] = ("project",)
    PROJECT_FIELD: ClassVar[str | None] = "project"

    project: str
    missing_only: bool = False


@dataclass(frozen=True)
class FeatureCoverage:
    """How many molecules of a project have feature values.

    Attributes
    ----------
    n_molecules
        The molecules of the project.
    n_missing
        The molecules with no row in the feature cache; all of them when there is no cache.
    """

    n_molecules: int
    n_missing: int

    @property
    def complete(self) -> bool:
        """Whether every molecule has its values (a project with no molecule has none to add)."""
        return self.n_missing == 0

    def describe(self) -> str:
        """Say in plain words which molecules lack values, for example for the docks."""
        if self.n_missing >= self.n_molecules:
            return "the project has no feature values yet"
        verb = "has" if self.n_missing == 1 else "have"
        return f"{self.n_missing} of {self.n_molecules} molecules {verb} no feature values yet"


@dataclass(frozen=True)
class ComputeFeatureValuesResult:
    """The outcome of a ``compute-feature-values`` command.

    Attributes
    ----------
    project
        The project read and written.
    n_computed
        The molecules whose values were written; 0 when nothing was written.
    n_missing_before
        The molecules that had no values before the command.
    """

    project: Path
    n_computed: int
    n_missing_before: int

    @property
    def written(self) -> bool:
        """Whether the command wrote the feature cache."""
        return self.n_computed > 0


class FeatureValuesStopped(CommandFailed):
    """The caller asked the computation to stop; nothing was written."""


def feature_coverage(project_path: str | Path) -> FeatureCoverage:
    """Return how many molecules of the project have no feature values. Read-only.

    A project with no ``/molecules`` table counts 0 molecules.
    """
    import h5py  # noqa: PLC0415

    from tether.io.schema import TABLE  # noqa: PLC0415
    from tether.project.features import FEATURES_GROUP  # noqa: PLC0415

    with h5py.File(Path(project_path), "r") as f:
        if "molecules" not in f or TABLE not in f["molecules"]:
            return FeatureCoverage(0, 0)
        ids = {_text(v) for v in f["molecules"][TABLE].fields("molecule_id")[:]}
        group = f.get(FEATURES_GROUP)
        featured: set[str] = set()
        if group is not None and TABLE in group:
            featured = {_text(v) for v in group[TABLE].fields("molecule_id")[:]}
    return FeatureCoverage(n_molecules=len(ids), n_missing=len(ids - featured))


def compute_feature_values(
    project: Any,
    *,
    missing_only: bool = False,
    write_guard: Callable[[], None] | None = None,
    stop: Callable[[], bool] | None = None,
    progress: Callable[[int, int], None] | None = None,
) -> ComputeFeatureValuesResult:
    """Compute and write the feature values of every molecule of ``project``.

    The steps are those of [`compute_features`][tether.project.features.compute_features]
    with its default arguments, in the same order, so the table it writes is the same.
    ``project`` is a [`Project`][tether.project.core.Project] or a path; the caller holds the
    project's lock ([`run`][] takes it for the command line). ``write_guard``, when given,
    runs just before the write, so a lost session lock stops it. ``stop`` is read before each
    molecule and before the write: when it returns ``True`` the computation raises
    [`FeatureValuesStopped`][] and writes nothing. ``progress(done, total)`` is called after
    each molecule.

    Raises [`RequestRefused`][] before any work for a project with no molecule or no
    background-subtracted traces, and [`CommandFailed`][] when the project cannot be read or
    written.
    """
    import numpy as np  # noqa: PLC0415

    from tether.ml.features import (  # noqa: PLC0415
        FEATURE_NAMES,
        SPATIAL_FEATURE_NAMES,
        TRACE_FEATURE_NAMES,
        SpatialFeatures,
        compute_trace_features,
    )
    from tether.project import features as store  # noqa: PLC0415

    path = Path(getattr(project, "path", project))
    try:
        coverage = feature_coverage(path)
    except (OSError, KeyError, ValueError) as exc:
        raise CommandFailed(f"cannot read {path.name}: {exc}") from exc
    if coverage.n_molecules == 0:
        raise RequestRefused(f"{path.name} has no molecules; extract a movie into it first")
    if missing_only and coverage.complete:
        return ComputeFeatureValuesResult(project=path, n_computed=0, n_missing_before=0)

    try:
        rows, windows_used = store._windowed_rows_and_windows(path, None, "corrected", True)
        spatial_by_id = store._spatial_features_by_id(path)
    except ValueError as exc:
        raise RequestRefused(f"cannot compute feature values for {path.name}: {exc}") from exc
    except (OSError, KeyError) as exc:
        raise CommandFailed(f"cannot read {path.name}: {exc}") from exc

    table = np.zeros(len(rows), dtype=store._feature_table_dtype())
    total = len(rows)
    for i, (mol_id, mol_key, donor, acceptor) in enumerate(rows):
        if stop is not None and stop():
            raise FeatureValuesStopped("stopped; nothing was written")
        feats = compute_trace_features(donor, acceptor)
        spatial = spatial_by_id.get(mol_id)
        if spatial is None:  # as compute_features: every id is in the full population
            spatial = SpatialFeatures(float("nan"), float("nan"))
        table["molecule_id"][i] = mol_id
        table["molecule_key"][i] = mol_key
        for name in TRACE_FEATURE_NAMES:
            table[name][i] = getattr(feats, name)
        for name in SPATIAL_FEATURE_NAMES:
            table[name][i] = getattr(spatial, name)
        if progress is not None:
            progress(i + 1, total)
    assert table.dtype.names[2:] == FEATURE_NAMES  # noqa: S101 - the cache's column order

    if stop is not None and stop():
        raise FeatureValuesStopped("stopped; nothing was written")
    if write_guard is not None:
        write_guard()
    from datetime import UTC, datetime  # noqa: PLC0415

    try:
        store._write_features_table(
            path,
            table,
            intensity_quantity="corrected",
            app_version=store._app_version(),
            created_utc=datetime.now(UTC).isoformat(),
            overwrite=True,
            expected_windows={mid: windows_used[mid] for mid, *_ in rows},
        )
    except RuntimeError as exc:  # an analysis window changed while the values were computed
        raise CommandFailed(
            "an analysis window changed while the feature values were computed, so nothing "
            "was written; compute them again"
        ) from exc
    except (OSError, KeyError, ValueError) as exc:
        raise CommandFailed(f"cannot write the feature values of {path.name}: {exc}") from exc
    return ComputeFeatureValuesResult(
        project=path, n_computed=total, n_missing_before=coverage.n_missing
    )


def run(request: ComputeFeatureValuesRequest) -> ComputeFeatureValuesResult:
    """Compute the feature values under the project's lock (``tether compute-feature-values``).

    Refuses a project that cannot be opened before any work. Just before the write it checks
    that the lock it took is still its own, so a session that took the lock over keeps its
    table; see [`compute_feature_values`][] for the rest.
    """
    from tether.project.core import Project  # noqa: PLC0415
    from tether.project.lock import LockError  # noqa: PLC0415

    try:
        project = Project.open(request.project)
    except (OSError, ValueError) as exc:
        raise RequestRefused(f"cannot open {request.project}: {exc}") from exc
    try:
        project.acquire_lock()
    except (LockError, OSError) as exc:
        raise CommandFailed(f"cannot take the lock of {request.project}: {exc}") from exc
    try:
        nonce = project._assert_held_lock()

        def guard() -> None:
            project._assert_held_lock(expected_nonce=nonce)

        try:
            return compute_feature_values(
                project, missing_only=request.missing_only, write_guard=guard
            )
        except LockError as exc:  # another session took the lock; nothing was written
            raise CommandFailed(
                f"lost the lock of {request.project}, so nothing was written: {exc}"
            ) from exc
    finally:
        project.release_lock()


def _text(value: object) -> str:
    return value.decode() if isinstance(value, bytes) else str(value)
