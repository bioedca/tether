# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""The active fit of an analysis-set version: which candidate of a scan is in use (#939).

A version of an analysis set has one active fit for the shared model of the whole version, and
one for each condition that was fitted separately (PRD §7.4). Each is selected on its own.

* [`select_active_fit`][] records a selection. It is the approval step ``fit.select`` of
  ADR-0102, so it writes a row of ``/settings/approvals`` (who or what selected the fit, when,
  and the evidence) and a row of ``/settings/active_fits`` (which candidate). Both are published
  in one staged copy of the project, or not at all. No candidate changes.
* [`read_active_fits`][] gives every active fit, and [`current_active_fit`][] the candidate of
  one, which it refuses when it is stale (ADR-0103).
* The active fit of a whole version is a model that a plot can read, under the name
  ``scan_candidates/<name>`` ([`active_model_names`][]). That is its instance in the dependency
  graph, and no model of ``/idealization`` can have it. A fit that was the active one stays
  readable under its name after another took its place, so a saved plot draws it again
  ([`is_replaced_active_model`][]).

``/settings/active_fits`` is append-only and created on first use, so ``SCHEMA_VERSION`` does not
change. The latest row of a version and part counts.
"""

from __future__ import annotations

import os
import time
from collections.abc import Callable, Collection
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any

from tether.project.analysis_sets import OWNER, read_project_links
from tether.project.analysis_sets import _instance as _version_instance
from tether.project.scan import (
    _CANDIDATES,
    _NODE,
    _SETTINGS,
    ScanCandidate,
    _instance,
    _text,
    read_scan_candidates,
    require_current_candidate,
    stale_reasons,
)

if TYPE_CHECKING:  # pragma: no cover - typing only
    from os import PathLike

    from tether.project.approvals import Approval
    from tether.project.core import Project

__all__ = [
    "FIT_SELECT",
    "ActiveFit",
    "active_condition_fits",
    "active_model_names",
    "current_active_fit",
    "is_replaced_active_model",
    "read_active_fits",
    "select_active_fit",
    "selection_subject",
]

#: The approval step of ADR-0102 that selects the active fit.
FIT_SELECT = "fit.select"
_ACTIVE = "active_fits"
_PREFIX = f"{_CANDIDATES}/"
_FIELDS = ("set_id", "part", "candidate", "timestamp")

#: The version and the part of it: the set, the version number and ``ScanPart.key``.
_Slot = tuple[str, int, str]

#: A file that changed in the last two seconds can change again with the same time on it.
_SETTLED_NS = 2_000_000_000
#: What [`_stale_models`][] found last, by project: the state of each file, and which are stale.
_FRESHNESS: dict[str, tuple[dict[str, object], dict[str, bool]]] = {}


@dataclass(frozen=True)
class ActiveFit:
    """The selected candidate of one version, or of one condition of it."""

    set_id: str
    version: int
    #: The [`key`][tether.project.scan.ScanPart] of the condition; ``""`` for the whole version.
    part: str
    #: The name of the candidate.
    candidate: str
    #: Who or what selected it, when, and on which evidence.
    approval: Approval


def selection_subject(set_id: str, version: int, part: str = "") -> str:
    """Return the subject of a selection: ``<set id>/v<version>``, and the condition if any."""
    subject = _version_instance(set_id, version)
    return f"{subject}/{part}" if part else subject


def _selections(f: Any) -> list[tuple[_Slot, tuple[str, str]]]:
    """Return the version and part, the candidate and the time of each selection, oldest first."""
    settings = f.get(_SETTINGS)
    if settings is None or _ACTIVE not in settings:
        return []
    return [
        (
            (_text(row["set_id"]), int(row["set_version"]), _text(row["part"])),
            (_text(row["candidate"]), _text(row["timestamp"])),
        )
        for row in settings[_ACTIVE][()]
    ]


def _latest(f: Any) -> dict[_Slot, tuple[str, str]]:
    """Return the candidate and the time of the latest selection of each version and part."""
    return dict(_selections(f))


def _file_state(path: str | PathLike[str]) -> object:
    """Return what changes when the file does, or ``None`` for one that cannot be read."""
    from tether.project.lock import file_identity  # noqa: PLC0415

    try:
        st = os.stat(path)
    except OSError:
        return None
    # The attributes say on Windows that a cloud file is not on this disk.
    offline = getattr(st, "st_file_attributes", 0)
    return file_identity(path), st.st_size, st.st_mtime_ns, offline


def read_active_fits(path: str | Path) -> dict[_Slot, ActiveFit]:
    """Return each active fit by its set id, version number and part key (a read).

    An active fit can be stale: [`current_active_fit`][] refuses it then.
    """
    import h5py  # noqa: PLC0415

    from tether.project.approvals import read_approvals  # noqa: PLC0415

    with h5py.File(path, "r") as f:
        latest = _latest(f)
    approvals = {(a.subject, a.timestamp): a for a in read_approvals(path) if a.step == FIT_SELECT}
    return {
        slot: ActiveFit(*slot, name, approvals[selection_subject(*slot), stamp])
        for slot, (name, stamp) in latest.items()
    }


def current_active_fit(
    path: str | Path, set_id: str, version: int, part: str = ""
) -> ScanCandidate | None:
    """Return the candidate that is the active fit, or ``None`` when none was selected (a read).

    Raises [`CandidateStale`][tether.project.scan.CandidateStale] for a stale one, so a caller
    never takes it as current.
    """
    found = read_active_fits(path).get((set_id, version, part))
    return None if found is None else require_current_candidate(path, found.candidate)


def select_active_fit(
    project: Project,
    name: str,
    *,
    by: str,
    actor: str,
    report: str | Path,
    recipe_sha256: str = "",
    recipe_version: int = 0,
    write_guard: Callable[[], None] | None = None,
) -> ActiveFit:
    """Make the candidate ``name`` the active fit of the version and the part it was fitted on.

    ``by`` is ``person`` or ``policy``, ``actor`` the name or the policy text, and ``report`` the
    JSON evidence, as in [`record_approval`][tether.project.approvals.record_approval]. The
    active fit of each other part and version stays, and so does every candidate. When another
    candidate was the active fit here, each result that was made from it gets a stale mark
    (edge 25 of ADR-0103).

    Raises ``KeyError`` when there is no such candidate,
    [`CandidateStale`][tether.project.scan.CandidateStale] when it is stale, ``ValueError`` for
    an approval that cannot be recorded, ``LockedError`` when ``project`` does not hold the
    writer lock, and ``LockError`` when another thread wrote to the project meanwhile. Nothing
    is written then.
    """
    import h5py  # noqa: PLC0415
    import numpy as np  # noqa: PLC0415

    from tether.project import approvals, jobs  # noqa: PLC0415
    from tether.project._guarded_publish import guarded_project_write  # noqa: PLC0415
    from tether.project.correction_states import _transition_lock  # noqa: PLC0415
    from tether.project.correction_versions import _epoch_guard  # noqa: PLC0415
    from tether.project.lock import LockError  # noqa: PLC0415

    with _transition_lock(project.path):
        guard = _epoch_guard(project, write_guard)
        candidate = require_current_candidate(project.path, name)
        slot = (candidate.set_id, candidate.version, candidate.part.key)
        approval = approvals._new_approval(
            step=FIT_SELECT,
            subject=selection_subject(*slot),
            by=by,
            actor=actor,
            report=report,
            recipe_sha256=recipe_sha256,
            recipe_version=recipe_version,
        )
        text = h5py.string_dtype(encoding="utf-8")
        dtype = np.dtype([("set_version", "<i8"), *((field, text) for field in _FIELDS)])
        row = np.array([(slot[1], slot[0], slot[2], name, approval.timestamp)], dtype=dtype)
        before_copy = _file_state(project.path)

        def unchanged() -> None:
            # Another thread can hold this same writer lock and write in place without the
            # transition lock, as save_deposit_metadata does. Its write is not in the staged
            # copy, so the copy must not replace it.
            guard()
            if _file_state(project.path) != before_copy:
                raise LockError(f"{project.path.name} was changed during the selection; try again")

        with guarded_project_write(project.path, write_guard=unchanged, label="fit") as staged:
            with h5py.File(staged, "r+") as f:
                settings = f[_SETTINGS]
                before = _latest(f).get(slot, ("", ""))[0]
                approvals._append_approval(settings, approval)
                if _ACTIVE not in settings:
                    settings.create_dataset(_ACTIVE, shape=(0,), maxshape=(None,), dtype=dtype)
                rows = settings[_ACTIVE]
                rows.resize((len(rows) + 1,))
                rows[-1:] = row
            if before not in ("", name):
                # No identity is the one of the earlier fit now, so every result of it is marked.
                jobs.mark_stale_in(staged, _NODE, _instance(before), "", write_guard=unchanged)
    return ActiveFit(*slot, name, approval)


# --- the active fit as a model that a plot reads -------------------------------------------------


def _readable(f: Any, *, earlier: bool = False, conditions: bool = False) -> list[str]:
    """Return the model name of each active fit that a plot can read, the newest selection first.

    With ``earlier``, the fits that another selection replaced are in the list too. With
    ``conditions``, so are those of one condition of a version, which one series can read (#2225).
    """
    from tether.project.idealize import PER_TRACE_MODEL_TYPES  # noqa: PLC0415

    # A plot pools the states of its molecules, and those of a per-trace family share none.
    rows = _selections(f) if earlier else _latest(f).items()
    shared = [(at, name) for (_, _, part), (name, at) in rows if conditions or not part]
    names = dict.fromkeys(name for _, name in sorted(shared, reverse=True))
    return [
        _instance(name)
        for name in names
        if _text(f[_SETTINGS][_CANDIDATES][name].attrs["type"]) not in PER_TRACE_MODEL_TYPES
    ]


def _stale_models(path: str | PathLike[str], names: Collection[str]) -> set[str]:
    """Return which of the candidates with the model names ``names`` are stale.

    One draw of a plot asks this several times, and each answer reads the traces of every
    molecule of the fit. So the last answer is used again while the project and each linked
    project are the same files, unchanged.
    """
    owner = Path(path)
    files = [owner, *(link.path for link in read_project_links(owner).values())]
    now = {str(file): _file_state(file) for file in files}
    key = os.path.realpath(owner)
    states, known = _FRESHNESS.get(key, ({}, {}))
    if states != now:
        known = {}
    if not known.keys() >= set(names):
        found = [c for c in read_scan_candidates(owner) if c.instance in names]
        reasons = stale_reasons(owner, found)
        known = {**known, **{c.instance: bool(reasons[c.name]) for c in found}}
        written = [state[2] for state in now.values() if isinstance(state, tuple)]
        if time.time_ns() - max(written, default=0) > _SETTLED_NS:
            if len(_FRESHNESS) > 7:  # noqa: PLR2004 - a few open projects are enough
                _FRESHNESS.clear()
            _FRESHNESS[key] = (now, known)
    return {name for name in names if known.get(name)}


def active_model_names(path: str | PathLike[str]) -> tuple[list[str], list[str]]:
    """Return the model names of the active fits that a plot can read (a read).

    These are the active fits of whole versions, the newest selection first. The second list
    has the stale ones. A fit of each trace on its own (``vbfret``, ``mlhmm``) is in neither,
    because its molecules share no states.
    """
    names = readable_model_names(path)
    stale = _stale_models(path, names) if names else set()
    return [n for n in names if n not in stale], [n for n in names if n in stale]


def readable_model_names(path: str | PathLike[str], *, conditions: bool = False) -> list[str]:
    """Return the names of [`active_model_names`][] in one list, with no check of the data.

    With ``conditions``, the active fits of single conditions are in the list too (#2225).
    """
    import h5py  # noqa: PLC0415

    with h5py.File(path, "r") as f:
        return _readable(f, conditions=conditions)


def active_condition_fits(
    path: str | PathLike[str],
) -> tuple[list[tuple[str, str]], list[tuple[str, str]]]:
    """Return the model name and the condition of each active fit of one condition (a read, #2225).

    The condition is one of this project, not a group of conditions. The newest selection is
    first, and the second list has the stale fits.
    """
    import h5py  # noqa: PLC0415

    with h5py.File(path, "r") as f:
        names = _readable(f, conditions=True)
        part_of = {_instance(name): part for (_, _, part), (name, _) in _latest(f).items()}
    prefix = f"{OWNER}:"
    found = [(n, part_of[n].removeprefix(prefix)) for n in names if part_of[n].startswith(prefix)]
    stale = _stale_models(path, [name for name, _ in found]) if found else set()
    return [e for e in found if e[0] not in stale], [e for e in found if e[0] in stale]


def is_active_model_name(model_name: str) -> bool:
    """Whether ``model_name`` has the form that names a candidate and not a stored model."""
    return model_name.startswith(_PREFIX)


def is_replaced_active_model(
    path: str | PathLike[str], model_name: str, *, conditions: bool = False
) -> bool:
    """Whether ``model_name`` was an active fit that a plot read, until another took its place.

    One of a single condition counts only with ``conditions``, for one series (#2225).
    """
    import h5py  # noqa: PLC0415

    with h5py.File(path, "r") as f:
        earlier = _readable(f, earlier=True, conditions=conditions)
        return model_name in earlier and model_name not in _readable(f, conditions=conditions)


def active_model_group(f: Any, model_name: str, path: str | PathLike[str]) -> Any:
    """Return the open group of ``model_name``, which is or was an active fit.

    ``KeyError`` for a candidate that was never selected.
    """
    if model_name not in _readable(f, earlier=True, conditions=True):
        raise KeyError(
            f"{model_name} was never the active fit of a version or of a condition in "
            f"{Path(path).name}"
        )
    return f[_SETTINGS][model_name]


def active_model_is_stale(path: str | PathLike[str], model_name: str) -> bool:
    """Whether the candidate that ``model_name`` names is stale, by the rules of ADR-0181."""
    return bool(_stale_models(path, [model_name]))
