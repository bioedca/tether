# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""Per-molecule category, analysis-window and free-tag setters (PRD §5.1, §7.2, §7.6; #358, #634).

The headless writers behind a curator's per-molecule edits:

* **Category** — the molecule's editable per-condition category value, stored by
  *name* in the M0-frozen ``/molecules.category`` field. [`set_category`][] accepts
  only a name in the molecule's condition's [`CategoryList`][tether.project.conditions.CategoryList]
  (that vocabulary stays authoritative); [`clear_category`][] writes ``""``, the
  "no category" value every importer writes (``rows["category"] = ""`` in
  [`tether.project.analysis_import`][]).
* **Analysis window** — the ``[start, stop)`` frames the analysis reads, the frozen
  ``/molecules.analysis_window`` field. [`set_analysis_window`][] clamps the request
  with the same rule an SMD import applies
  (`tether.project.analysis_import._resolve_windows`), bounded by the molecule's
  own ``frame_range`` inside ``[0, n_frames]``. [`reset_analysis_window`][] restores
  ``frame_range``, the extraction default ([`tether.project.photobleach`][]).

* **Free tags** — the user's own labels such as ``revisit`` or ``figure 2 candidate``,
  in the M0-frozen comma-joined ``/molecules.tags`` field (#634, ADR-0165).
  [`add_molecule_tag`][] and [`remove_molecule_tag`][] change one tag, and
  [`restore_molecule_tags`][] takes one such change back (#1939). The field also
  holds the two tags the pipeline writes ([`PIPELINE_TAGS`][]); a curator can neither add
  nor remove those. A tag is independent of the curation label, the category and the
  ranker: no tag write touches ``/labels``, ``curation_label``, ``category`` or the
  feature cache.

The fields already exist in the frozen schema, so these writes are additive **data**
and the ``schema-guard`` freeze (ADR-0005) is untouched.

Manual window versus the photobleach auto-default
-------------------------------------------------
[`tether.project.photobleach.compute_photobleach`][] sets the auto window only on a
row whose window still equals ``frame_range``. A window set here that differs from
``frame_range`` is therefore a manual override, and a later photobleach pass leaves it
alone. A reset, or a set that resolves to the whole ``frame_range``, puts the row back
under the auto-default — the schema has one window field and no "manual" flag, so the
whole frame range is how "not narrowed" is written.

Provenance (append-only)
------------------------
Each changed ``/molecules`` row gets one row in ``/settings/molecule_audit``, a
lazily-created, resizable compound dataset under the frozen ``/settings`` container
(the ``/settings/condition_audit`` idiom). The audit row is written **before** the
``/molecules`` field, as [`tether.project.labels.set_curation_label`][] orders its
two writes, so a crash leaves at worst an orphan audit row, never an unaudited change.

Category edits are **not** logged to ``/labels``: ``/labels.label_value`` carries the
[`CurationLabel`][tether.project.labels.CurationLabel] accept/reject codec that the ML ranker
and the merge-back read, and a category code there would read as a training label.

An edit that would not change a row writes nothing for that row (the
[`tether.project.labels.unreject`][] no-op rule), so the log holds only real changes.

A tag edit has no field in ``/settings/molecule_audit``, so it is logged in its own
append-only dataset, ``/settings/tag_audit`` ([`read_tag_audit`][]), created when it is
first needed. The condition tag setters of [`tether.project.conditions`][] log there too,
so one log holds every tag edit of the project (ADR-0165). The row is written before
the field, by the same rule.

The feature cache
-----------------
``/features/table`` ([`tether.project.features`][]) is computed from each molecule's
windowed traces. A window edit that changes a row the table holds deletes the table,
before the audit row, so the ranker reads "run compute_features first" instead of
features from the old frames. A category edit leaves it alone: features never read
the category. A window write holds ``tether.project.features.WINDOW_WRITE_GUARD``, which
``compute_features`` also holds while it checks the windows and writes the table, so
an edit cannot land between that check and the write.

A category write holds the same guard (#1484). Both writers read a whole
``/molecules`` row, change their own field and write the row back, so without one
guard a clear landing in a window write's read-modify-write gap would be undone by the
window write, which puts the old category back while the clear's audit row stays. With
it, two threads of one process serialize their row writes, and neither writer changes
the other's field.

The single-writer ``.lock`` is the caller's responsibility, as for every module-level
``r+`` writer in this package; the [`Project`][tether.project.core.Project] methods check
it before they call in.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import TYPE_CHECKING

from tether.io.schema import TABLE

if TYPE_CHECKING:
    import numpy as np

__all__ = [
    "MOLECULE_AUDIT_EVENTS",
    "PIPELINE_TAGS",
    "TAG_AUDIT_EVENTS",
    "TAG_TARGET_CONDITION",
    "TAG_TARGET_MOLECULE",
    "add_molecule_tag",
    "check_tag",
    "clear_category",
    "join_tags",
    "read_molecule_audit",
    "read_tag_audit",
    "remove_molecule_tag",
    "reset_analysis_window",
    "restore_analysis_windows",
    "restore_categories",
    "restore_molecule_tags",
    "set_analysis_window",
    "set_category",
    "split_tags",
]

_MOLECULES = "molecules"
_TRACES = "traces"
_SETTINGS = "settings"
#: The append-only per-molecule edit log, created lazily under ``/settings``.
_AUDIT_NAME = "molecule_audit"

_SET_CATEGORY = "set_category"
_CLEAR_CATEGORY = "clear_category"
_SET_WINDOW = "set_analysis_window"
_RESET_WINDOW = "reset_analysis_window"
#: The closed ``event`` vocabulary of ``/settings/molecule_audit``.
MOLECULE_AUDIT_EVENTS = frozenset({_SET_CATEGORY, _CLEAR_CATEGORY, _SET_WINDOW, _RESET_WINDOW})

#: The ``old_window`` / ``new_window`` value of an audit row that edits the category.
_NO_WINDOW = (-1, -1)


def _audit_dtype() -> np.dtype:
    """Return the ``/settings/molecule_audit`` compound dtype (a ``/settings`` artifact)."""
    import h5py  # noqa: PLC0415
    import numpy as np  # noqa: PLC0415

    s = h5py.string_dtype(encoding="utf-8")
    return np.dtype(
        [
            ("event", s),  # one of MOLECULE_AUDIT_EVENTS
            ("molecule_id", s),
            ("molecule_key", s),
            ("condition_id", s),
            ("old_category", s),
            ("new_category", s),
            ("old_window", "<i4", (2,)),
            ("new_window", "<i4", (2,)),
            ("labeler", s),
            ("timestamp", s),
            ("reason", s),
            ("app_version", s),
        ]
    )


def _app_version() -> str:
    """Best-effort Tether version for the audit provenance stamp (NFR-REPRO)."""
    try:
        from tether import __version__  # noqa: PLC0415

        return str(__version__)
    except Exception:  # pragma: no cover - defensive; version is normally present
        return "0.0.0+unknown"


def _resolve_provenance(labeler: str | None, timestamp: str | None, reason: str) -> tuple[str, str]:
    """Default and validate ``labeler`` / ``timestamp`` / ``reason`` before any file I/O."""
    from tether.project.conditions import (  # noqa: PLC0415
        _refuse_nul_audit_text,
        _utc_now_iso,
        _validate_timestamp,
    )
    from tether.project.labels import default_labeler  # noqa: PLC0415

    labeler = labeler if labeler is not None else default_labeler()
    timestamp = timestamp if timestamp is not None else _utc_now_iso()
    _validate_timestamp(timestamp)  # a bad stamp would be persisted forever
    # h5py refuses NUL mid-append; fromisoformat accepts it as the date/time separator
    _refuse_nul_audit_text(labeler=labeler, reason=reason, timestamp=timestamp)
    return labeler, timestamp


def _matched_rows(table: np.ndarray, molecule_key: str, path: Path) -> list[int]:
    """Row indices carrying ``molecule_key``; `KeyError` when there are none."""
    from tether.project.labels import _match_indices  # noqa: PLC0415

    idx = _match_indices(table["molecule_key"], molecule_key)
    if not idx:
        raise KeyError(f"no molecule with molecule_key {molecule_key!r} in {path.name}")
    return idx


def _to_str(value: object) -> str:
    """Decode an h5py variable-length string field (``bytes`` or ``str``)."""
    if isinstance(value, bytes):
        return value.decode("utf-8")
    return str(value)


def _audit_rows(rows: list[dict[str, object]]) -> np.ndarray:
    """Return ``rows`` as ``/settings/molecule_audit`` rows, without writing them."""
    import numpy as np  # noqa: PLC0415

    dtype = _audit_dtype()
    out = np.zeros(len(rows), dtype=dtype)
    for name in dtype.names:  # zero-fill vlen-string fields (h5py refuses int 0)
        if dtype[name].kind == "O":
            out[name] = ""
    for i, row in enumerate(rows):
        for name, value in row.items():
            out[name][i] = value
    out["app_version"] = _app_version()
    return out


def _append_audit(f: object, rows: list[dict[str, object]]) -> np.ndarray:
    """Append ``rows`` to ``/settings/molecule_audit`` (created lazily); return them."""
    from tether.project.conditions import _append_rows  # noqa: PLC0415

    dtype = _audit_dtype()
    out = _audit_rows(rows)
    if not rows:
        return out
    settings = f[_SETTINGS]  # type: ignore[index]
    if _AUDIT_NAME not in settings:
        settings.create_dataset(_AUDIT_NAME, shape=(0,), maxshape=(None,), dtype=dtype)
    _append_rows(settings[_AUDIT_NAME], out)  # shrinks back if the rows are refused
    return out


def _write_category(
    path: str | Path,
    molecule_key: str,
    category: str | Mapping[str, str],
    *,
    event: str | None,
    labeler: str | None,
    reason: str,
    timestamp: str | None,
) -> np.ndarray:
    """Shared body of [`set_category`][] / [`clear_category`][] / [`restore_categories`][].

    ``category`` is one name for every matching row, or a mapping that gives each row
    named by its ``molecule_id`` its own name; a row the mapping does not name is left
    alone. With ``event=None`` each row's event is ``set_category`` or
    ``clear_category`` by its new name.
    """
    import h5py  # noqa: PLC0415

    from tether.project import correction_states as cs  # noqa: PLC0415
    from tether.project.conditions import (  # noqa: PLC0415
        _read_category_names,
        _refuse_nul_audit_text,
    )
    from tether.project.features import WINDOW_WRITE_GUARD  # noqa: PLC0415

    labeler, timestamp = _resolve_provenance(labeler, timestamp, reason)
    names = [category] if isinstance(category, str) else list(category.values())
    for name in names:
        _refuse_nul_audit_text(category=name)
    path = Path(path)
    # The window writers' guard (#1484): each writer rewrites a whole row, so a category
    # write must not interleave with a window write's read-modify-write of the same row.
    # The transition lock is taken first, as Project._window_edit takes it before this
    # guard: a finished review (#931) reads the categories under it.
    with cs._transition_lock(path), WINDOW_WRITE_GUARD, h5py.File(path, "r+") as f:
        mol_table = f[_MOLECULES][TABLE]
        table = mol_table[:]
        idx = _matched_rows(table, molecule_key, path)
        condition_ids = {_to_str(table["condition_id"][i]) for i in idx}
        if len(condition_ids) > 1:
            # One molecule_key is one physical molecule, so its rows share a condition;
            # a divergence would make "the condition's vocabulary" ambiguous.
            raise ValueError(
                f"molecule_key {molecule_key!r} maps to multiple condition_ids "
                f"{sorted(condition_ids)}; cannot pick one category vocabulary"
            )
        condition_id = condition_ids.pop()
        if any(names):
            vocabulary = _read_category_names(f, condition_id) if condition_id else ()
            for name in names:
                if name and name not in vocabulary:
                    raise ValueError(
                        f"category {name!r} is not in condition {condition_id!r}'s "
                        f"category list {list(vocabulary)}; add it with add_category first"
                    )

        wanted: dict[int, str] = {}
        for i in idx:
            if isinstance(category, str):
                wanted[i] = category
            elif _to_str(table["molecule_id"][i]) in category:
                wanted[i] = category[_to_str(table["molecule_id"][i])]
        changed = [i for i in wanted if _to_str(table["category"][i]) != wanted[i]]
        audit = [
            {
                "event": event or (_SET_CATEGORY if wanted[i] else _CLEAR_CATEGORY),
                "molecule_id": _to_str(table["molecule_id"][i]),
                "molecule_key": molecule_key,
                "condition_id": condition_id,
                "old_category": _to_str(table["category"][i]),
                "new_category": wanted[i],
                "old_window": _NO_WINDOW,
                "new_window": _NO_WINDOW,
                "labeler": labeler,
                "timestamp": timestamp,
                "reason": reason,
            }
            for i in changed
        ]
        # 0) A change in ANALYSIS_READY first returns the project to CORRECTED_REVIEW
        #    (#931): the category is part of the label set a review snapshot froze.
        if changed:
            cs.curation_edited_in(
                f,
                actor=cs.Actor.person(labeler or None),
                note=f"category of {len(changed)} row(s) of {molecule_key} changed",
            )
        # 1) the audit rows FIRST, 2) then the field (ordered for recovery).
        written = _append_audit(f, audit)
        for i in changed:
            row = mol_table[i]
            row["category"] = wanted[i]
            mol_table[i] = row
    return written


def set_category(
    path: str | Path,
    molecule_key: str,
    category: str,
    *,
    labeler: str | None = None,
    reason: str = "",
    timestamp: str | None = None,
) -> np.ndarray:
    """Set a molecule's category to a name in its condition's category list (§5.1).

    Resolves ``molecule_key`` against ``/molecules`` and writes ``category`` into the
    ``category`` field of every matching row, after one ``/settings/molecule_audit``
    row per changed row. The name is whitespace-stripped, as the category list stores
    it. A row that already carries the name is left alone and logs nothing.

    Parameters
    ----------
    path:
        The ``.tether`` project (opened ``r+``).
    molecule_key:
        The molecule's cross-file content identity (§5.1).
    category:
        A name in the molecule's condition's
        [`CategoryList`][tether.project.conditions.CategoryList].
    labeler:
        Curator identity; defaults to [`tether.project.labels.default_labeler`][].
    reason:
        Free-text audit note.
    timestamp:
        An offset-aware ISO-8601 stamp; defaults to the current UTC time. Validated
        before any write.

    Returns
    -------
    numpy.ndarray
        The appended audit rows (zero rows when nothing changed).

    Raises
    ------
    KeyError
        If no ``/molecules`` row carries ``molecule_key``.
    ValueError
        If ``category`` is empty (use [`clear_category`][]), is not in the
        condition's category list, the matched rows disagree on ``condition_id``,
        ``timestamp`` is not an offset-aware ISO-8601 string, or ``category``,
        ``labeler``, ``reason`` or ``timestamp`` contains a NUL character. Nothing is
        written.
    """
    if not isinstance(category, str):
        raise TypeError(f"category must be a string, got {type(category).__name__}")
    name = category.strip()
    if not name:
        raise ValueError("category must be a non-empty name; use clear_category to clear it")
    return _write_category(
        path,
        molecule_key,
        name,
        event=_SET_CATEGORY,
        labeler=labeler,
        reason=reason,
        timestamp=timestamp,
    )


def clear_category(
    path: str | Path,
    molecule_key: str,
    *,
    labeler: str | None = None,
    reason: str = "",
    timestamp: str | None = None,
) -> np.ndarray:
    """Clear a molecule's category to ``""``, the "no category" value (§5.1).

    Same matching, provenance and no-op rule as [`set_category`][]; returns the
    appended audit rows. Raises `KeyError` for an unknown ``molecule_key``.
    """
    return _write_category(
        path,
        molecule_key,
        "",
        event=_CLEAR_CATEGORY,
        labeler=labeler,
        reason=reason,
        timestamp=timestamp,
    )


def restore_categories(
    path: str | Path,
    molecule_key: str,
    categories: Mapping[str, str],
    *,
    labeler: str | None = None,
    reason: str = "",
    timestamp: str | None = None,
) -> np.ndarray:
    """Give each row of a molecule its own category back, by ``molecule_id`` (#632).

    ``categories`` maps a row's ``molecule_id`` to its name, ``""`` for none; a row it
    does not name keeps its category. Two rows can share a key with different
    categories, and [`set_category`][] gives them one name, so an undo writes each row's
    own name here. Each row logs ``set_category`` or ``clear_category`` by its new name.
    Same matching, provenance, vocabulary and no-op rule as [`set_category`][].
    """
    names: dict[str, str] = {}
    for molecule_id, name in categories.items():
        if not isinstance(name, str):
            raise TypeError(f"category must be a string, got {type(name).__name__}")
        names[str(molecule_id)] = name.strip()
    return _write_category(
        path,
        molecule_key,
        names,
        event=None,
        labeler=labeler,
        reason=reason,
        timestamp=timestamp,
    )


def _n_frames(f: object) -> int | None:
    """Return the stored trace length (``/traces`` axis 1), or ``None`` without a layer."""
    traces = f[_TRACES]  # type: ignore[index]
    for name in traces:
        layer = traces[name]
        if getattr(layer, "ndim", 0) == 2:
            return int(layer.shape[1])
    return None


def _clamped_window(frame_range: object, start: int, stop: int, n_frames: int | None) -> tuple:
    """Clamp ``[start, stop)`` into the row's ``frame_range`` inside ``[0, n_frames]``.

    Reuses `tether.project.analysis_import._resolve_windows` rather than restating
    its rule: the request is shifted so the row's valid extent ``[lo, hi)`` reads as
    ``[0, hi - lo]``, resolved there, and shifted back. That clamps both ends into the
    extent, and a window that is empty after clamping falls back to the whole extent —
    the same fallback an SMD import and the analysis views apply.
    """
    import numpy as np  # noqa: PLC0415

    from tether.project.analysis_import import _resolve_windows  # noqa: PLC0415

    lo, hi = int(frame_range[0]), int(frame_range[1])  # type: ignore[index]
    lo = max(lo, 0)
    if n_frames is not None:
        hi = min(hi, n_frames)
    if hi <= lo:
        raise ValueError(
            f"the molecule has no valid frames (frame_range {[lo, hi]}); there is no window to set"
        )
    request = np.array([[start - lo, stop - lo]], dtype=np.int64)
    resolved = _resolve_windows(request, 1, hi - lo)[0]
    return (int(resolved[0]) + lo, int(resolved[1]) + lo)


def _write_window(
    path: str | Path,
    molecule_key: str,
    window: tuple[int, int] | Mapping[str, tuple[int, int]] | None,
    *,
    event: str,
    labeler: str | None,
    reason: str,
    timestamp: str | None,
    dry_run: bool = False,
) -> np.ndarray:
    """Shared body of [`set_analysis_window`][] / [`reset_analysis_window`][].

    ``window=None`` is the reset: each row's target is its own ``frame_range``. A
    mapping gives each row named by its ``molecule_id`` its own request, and leaves a
    row it does not name as it is ([`restore_analysis_windows`][]). ``dry_run`` returns
    the audit rows the edit would write and writes nothing.
    """
    import h5py  # noqa: PLC0415

    from tether.project.features import (  # noqa: PLC0415
        WINDOW_WRITE_GUARD,
        invalidate_features,
    )

    labeler, timestamp = _resolve_provenance(labeler, timestamp, reason)
    path = Path(path)
    with WINDOW_WRITE_GUARD, h5py.File(path, "r" if dry_run else "r+") as f:
        mol_table = f[_MOLECULES][TABLE]
        table = mol_table[:]
        idx = _matched_rows(table, molecule_key, path)
        n_frames = _n_frames(f)
        targets: dict[int, tuple[int, int]] = {}
        for i in idx:
            frame_range = table["frame_range"][i]
            if window is None:
                targets[i] = (int(frame_range[0]), int(frame_range[1]))
            elif isinstance(window, Mapping):
                wanted = window.get(_to_str(table["molecule_id"][i]))
                if wanted is not None:
                    targets[i] = _clamped_window(frame_range, wanted[0], wanted[1], n_frames)
            else:
                targets[i] = _clamped_window(frame_range, window[0], window[1], n_frames)

        audit = []
        changed = []
        for i in idx:
            if i not in targets:
                continue
            old = (int(table["analysis_window"][i][0]), int(table["analysis_window"][i][1]))
            if old == targets[i]:
                continue
            changed.append(i)
            audit.append(
                {
                    "event": event,
                    "molecule_id": _to_str(table["molecule_id"][i]),
                    "molecule_key": molecule_key,
                    "condition_id": _to_str(table["condition_id"][i]),
                    "old_category": "",
                    "new_category": "",
                    "old_window": old,
                    "new_window": targets[i],
                    "labeler": labeler,
                    "timestamp": timestamp,
                    "reason": reason,
                }
            )
        if dry_run:
            return _audit_rows(audit)
        # 0) drop a feature cache built from the old frames, 1) the audit rows,
        # 2) then the field (ordered for recovery: a crash after 0 costs a recompute).
        invalidate_features(f, {_to_str(table["molecule_id"][i]) for i in changed})
        written = _append_audit(f, audit)
        for i in changed:
            row = mol_table[i]
            row["analysis_window"] = targets[i]
            mol_table[i] = row
    return written


def set_analysis_window(
    path: str | Path,
    molecule_key: str,
    start: int,
    stop: int,
    *,
    labeler: str | None = None,
    reason: str = "",
    timestamp: str | None = None,
    dry_run: bool = False,
) -> np.ndarray:
    """Set a molecule's ``[start, stop)`` analysis window, clamped to its frames (§7.2).

    Each row carrying ``molecule_key`` gets the request clamped into its own
    ``frame_range`` (itself bounded by ``[0, n_frames]``, the stored trace length), by
    the rule `tether.project.analysis_import._resolve_windows` applies. A request
    that is empty after clamping — it lies wholly outside the frames — resolves to the
    whole ``frame_range``, as that rule's fallback does; read the returned audit rows'
    ``new_window`` for what was stored. A window that differs from ``frame_range`` is a
    manual override that a later
    [`compute_photobleach`][tether.project.photobleach.compute_photobleach]
    leaves alone. A change to a row that ``/features/table`` holds deletes that table,
    a cache of the old frames; recompute it with
    [`compute_features`][tether.project.features.compute_features].

    Parameters
    ----------
    path:
        The ``.tether`` project (opened ``r+``).
    molecule_key:
        The molecule's cross-file content identity (§5.1).
    start, stop:
        The requested absolute frame indices, ``start < stop``.
    labeler, reason, timestamp:
        Audit provenance, as for [`set_category`][].
    dry_run:
        Return the audit rows this edit would write, and write nothing.

    Returns
    -------
    numpy.ndarray
        The appended audit rows (zero rows when nothing changed).

    Raises
    ------
    KeyError
        If no ``/molecules`` row carries ``molecule_key``.
    TypeError
        If ``start`` or ``stop`` is not an integer.
    ValueError
        If ``start >= stop``, a matched row has no valid frames, ``timestamp`` is
        not an offset-aware ISO-8601 string, or ``labeler``, ``reason`` or
        ``timestamp`` contains a NUL character. Nothing is written.
    """
    import numbers  # noqa: PLC0415

    for name, value in (("start", start), ("stop", stop)):
        if isinstance(value, bool) or not isinstance(value, numbers.Integral):
            raise TypeError(f"{name} must be an integer frame index, got {value!r}")
    start, stop = int(start), int(stop)
    if start >= stop:
        raise ValueError(f"analysis window must have start < stop, got [{start}, {stop})")
    return _write_window(
        path,
        molecule_key,
        (start, stop),
        event=_SET_WINDOW,
        labeler=labeler,
        reason=reason,
        timestamp=timestamp,
        dry_run=dry_run,
    )


def reset_analysis_window(
    path: str | Path,
    molecule_key: str,
    *,
    labeler: str | None = None,
    reason: str = "",
    timestamp: str | None = None,
    dry_run: bool = False,
) -> np.ndarray:
    """Restore a molecule's analysis window to its ``frame_range`` (the extraction default).

    After a reset the row is again under the photobleach auto-default
    ([`tether.project.photobleach`][]): the next
    [`compute_photobleach`][tether.project.photobleach.compute_photobleach] pass may narrow it. Same
    matching, provenance, no-op and feature-cache rule as [`set_analysis_window`][].
    """
    return _write_window(
        path,
        molecule_key,
        None,
        event=_RESET_WINDOW,
        labeler=labeler,
        reason=reason,
        timestamp=timestamp,
        dry_run=dry_run,
    )


def restore_analysis_windows(
    path: str | Path,
    molecule_key: str,
    windows: Mapping[str, tuple[int, int]],
    *,
    labeler: str | None = None,
    reason: str = "",
    timestamp: str | None = None,
    dry_run: bool = False,
) -> np.ndarray:
    """Give each row of a molecule its own ``[start, stop)`` window back (#632).

    ``windows`` maps a row's ``molecule_id`` to its window; a row it does not name keeps
    its window. Two rows can share a key with different frame ranges and windows, and
    [`set_analysis_window`][] gives them one request, so an undo writes each row's own
    window here. Each window is clamped to its row's frames as [`set_analysis_window`][]
    does. Same matching, provenance (event ``set_analysis_window``), no-op and
    feature-cache rule.

    Raises
    ------
    ValueError
        If a window does not have ``start < stop``. Nothing is written.
    """
    checked: dict[str, tuple[int, int]] = {}
    for molecule_id, (start, stop) in windows.items():
        start, stop = int(start), int(stop)
        if start >= stop:
            raise ValueError(f"analysis window must have start < stop, got [{start}, {stop})")
        checked[str(molecule_id)] = (start, stop)
    return _write_window(
        path,
        molecule_key,
        checked,
        event=_SET_WINDOW,
        labeler=labeler,
        reason=reason,
        timestamp=timestamp,
        dry_run=dry_run,
    )


def read_molecule_audit(path: str | Path) -> np.ndarray:
    """Read ``/settings/molecule_audit`` (append order); zero rows when never written."""
    import h5py  # noqa: PLC0415
    import numpy as np  # noqa: PLC0415

    with h5py.File(Path(path), "r") as f:
        settings = f[_SETTINGS]
        if _AUDIT_NAME not in settings:
            return np.zeros(0, dtype=_audit_dtype())
        return settings[_AUDIT_NAME][:]


# --- free tags (#634, ADR-0165) ------------------------------------------------

#: The tags the pipeline writes into ``/molecules.tags``: a registration fit over the
#: confidence gate (``LOW_CONFIDENCE_TAG``, `tether.imaging.calibrate`) and an
#: analysis-only import (``ANALYSIS_ONLY_TAG``, `tether.project.analysis_import`). They
#: are provenance, so a curator can neither add nor remove them (ADR-0165).
PIPELINE_TAGS = frozenset({"low-confidence-registration", "round-trip-unavailable"})

#: The ``/settings/tag_audit`` dataset, created lazily under ``/settings``.
_TAG_AUDIT_NAME = "tag_audit"
_ADD_TAG = "add_tag"
_REMOVE_TAG = "remove_tag"
#: The closed ``event`` vocabulary of ``/settings/tag_audit``.
TAG_AUDIT_EVENTS = frozenset({_ADD_TAG, _REMOVE_TAG})
#: The ``target`` of a tag audit row: the edit changed a molecule or a condition.
TAG_TARGET_MOLECULE = "molecule"
TAG_TARGET_CONDITION = "condition"

#: The two format characters a tag may hold: scripts such as Persian need the
#: zero-width non-joiner and joiner inside ordinary words.
_TAG_JOINERS = frozenset("‌‍")


def split_tags(raw: object) -> tuple[str, ...]:
    """Split a stored comma-joined ``tags`` cell into its tags, in stored order.

    Each tag is whitespace-stripped and an empty one is dropped, as
    `tether.analysis.query` splits the field. ``bytes`` are decoded as UTF-8.
    """
    text = _to_str(raw)
    return tuple(t for t in (part.strip() for part in text.split(",")) if t)


def join_tags(tags: tuple[str, ...] | list[str]) -> str:
    """Join ``tags`` into the stored form: comma-joined, as extraction writes them."""
    return ",".join(tags)


def check_tag(tag: object) -> str:
    """Return ``tag`` whitespace-stripped, or raise for a tag the field cannot hold.

    Raises
    ------
    TypeError
        If ``tag`` is not a string.
    ValueError
        If the stripped tag is empty, contains a comma (the field is comma-joined, so a
        comma would split it into two tags), or contains a control or format character
        or a line or paragraph separator (the zero-width joiner and non-joiner are
        allowed).
    """
    import unicodedata  # noqa: PLC0415

    if not isinstance(tag, str):
        raise TypeError(f"a tag must be a string, got {type(tag).__name__}")
    name = tag.strip()
    if not name:
        raise ValueError("a tag must not be empty")
    if "," in name:
        raise ValueError(
            f"the tag {name!r} contains a comma; the tags are stored comma-joined, "
            "so a tag cannot hold one"
        )
    if any(
        ch not in _TAG_JOINERS and (unicodedata.category(ch)[0] == "C" or ch in "  ") for ch in name
    ):
        raise ValueError(f"the tag {name!r} contains a control character")
    return name


def _check_curator_tag(tag: object, verb: str) -> str:
    """[`check_tag`][], and refuse a pipeline tag, which a curator cannot change."""
    name = check_tag(tag)
    if name in PIPELINE_TAGS:
        raise ValueError(
            f"the tag {name!r} is written by the pipeline and records how the molecule was "
            f"made; a curator cannot {verb} it"
        )
    return name


def _tag_audit_dtype() -> np.dtype:
    """Return the ``/settings/tag_audit`` compound dtype (a ``/settings`` artifact)."""
    import h5py  # noqa: PLC0415
    import numpy as np  # noqa: PLC0415

    s = h5py.string_dtype(encoding="utf-8")
    return np.dtype(
        [
            ("event", s),  # one of TAG_AUDIT_EVENTS
            ("target", s),  # TAG_TARGET_MOLECULE | TAG_TARGET_CONDITION
            ("molecule_id", s),  # "" for a condition row
            ("molecule_key", s),  # "" for a condition row
            ("condition_id", s),
            ("tag", s),
            ("old_tags", s),
            ("new_tags", s),
            ("labeler", s),
            ("timestamp", s),
            ("reason", s),
            ("app_version", s),
        ]
    )


def _append_tag_audit(f: object, rows: list[dict[str, object]]) -> np.ndarray:
    """Append ``rows`` to ``/settings/tag_audit`` (created lazily); return them.

    Shared with the condition tag setters of [`tether.project.conditions`][], so one log
    holds every tag edit of the project.

    The caller holds ``tether.project.features.WINDOW_WRITE_GUARD`` from before it opens the
    file until its field is written, so two appends of one process never start from the same
    length (#1871).
    """
    import numpy as np  # noqa: PLC0415

    from tether.project.conditions import _append_rows  # noqa: PLC0415

    dtype = _tag_audit_dtype()
    out = np.zeros(len(rows), dtype=dtype)
    for name in dtype.names:  # zero-fill vlen-string fields (h5py refuses int 0)
        out[name] = ""
    for i, row in enumerate(rows):
        for name, value in row.items():
            out[name][i] = value
    out["app_version"] = _app_version()
    if not rows:
        return out
    settings = f[_SETTINGS]  # type: ignore[index]
    if _TAG_AUDIT_NAME not in settings:
        settings.create_dataset(_TAG_AUDIT_NAME, shape=(0,), maxshape=(None,), dtype=dtype)
    _append_rows(settings[_TAG_AUDIT_NAME], out)  # shrinks back if the rows are refused
    return out


def _changed_tags(old: tuple[str, ...], tag: str, *, add: bool) -> tuple[str, ...]:
    """Return the tags after adding or removing ``tag``; a new tag goes last."""
    if add:
        return old if tag in old else (*old, tag)
    return tuple(t for t in old if t != tag)


def _write_molecule_tag(
    path: str | Path,
    molecule_key: str,
    tag: str,
    *,
    add: bool,
    labeler: str | None,
    reason: str,
    timestamp: str | None,
) -> np.ndarray:
    """Shared body of [`add_molecule_tag`][] / [`remove_molecule_tag`][]."""
    import h5py  # noqa: PLC0415

    from tether.project.features import WINDOW_WRITE_GUARD  # noqa: PLC0415

    labeler, timestamp = _resolve_provenance(labeler, timestamp, reason)
    path = Path(path)
    # The category and window writers rewrite a whole /molecules row under this guard
    # (#1484), so a tag write takes it too: neither writer then undoes the other's field.
    with WINDOW_WRITE_GUARD, h5py.File(path, "r+") as f:
        mol_table = f[_MOLECULES][TABLE]
        table = mol_table[:]
        idx = _matched_rows(table, molecule_key, path)
        changed: list[tuple[int, str]] = []
        audit = []
        for i in idx:
            old = split_tags(table["tags"][i])
            new = _changed_tags(old, tag, add=add)
            if new == old:
                continue
            changed.append((i, join_tags(new)))
            audit.append(
                {
                    "event": _ADD_TAG if add else _REMOVE_TAG,
                    "target": TAG_TARGET_MOLECULE,
                    "molecule_id": _to_str(table["molecule_id"][i]),
                    "molecule_key": molecule_key,
                    "condition_id": _to_str(table["condition_id"][i]),
                    "tag": tag,
                    "old_tags": _to_str(table["tags"][i]),
                    "new_tags": join_tags(new),
                    "labeler": labeler,
                    "timestamp": timestamp,
                    "reason": reason,
                }
            )
        # 1) the audit rows FIRST, 2) then the field (ordered for recovery).
        written = _append_tag_audit(f, audit)
        for i, tags in changed:
            row = mol_table[i]
            row["tags"] = tags
            mol_table[i] = row
    return written


def add_molecule_tag(
    path: str | Path,
    molecule_key: str,
    tag: str,
    *,
    labeler: str | None = None,
    reason: str = "",
    timestamp: str | None = None,
) -> np.ndarray:
    """Add the free tag ``tag`` to a molecule (§7.6, #634).

    Every ``/molecules`` row carrying ``molecule_key`` gains ``tag`` after its other tags,
    after one ``/settings/tag_audit`` row per changed row. A row that already carries the
    tag is left alone and logs nothing. The curation label, the category, ``/labels``
    and the feature cache are not touched.

    Parameters
    ----------
    path:
        The ``.tether`` project (opened ``r+``).
    molecule_key:
        The molecule's cross-file content identity (§5.1).
    tag:
        The tag; it is whitespace-stripped (see [`check_tag`][]).
    labeler, reason, timestamp:
        Audit provenance, as for [`set_category`][].

    Returns
    -------
    numpy.ndarray
        The appended audit rows (zero rows when nothing changed).

    Raises
    ------
    KeyError
        If no ``/molecules`` row carries ``molecule_key``.
    TypeError
        If ``tag`` is not a string.
    ValueError
        If [`check_tag`][] refuses ``tag``, ``tag`` is one of [`PIPELINE_TAGS`][],
        ``timestamp`` is not an offset-aware ISO-8601 string, or ``labeler``, ``reason``
        or ``timestamp`` contains a NUL character. Nothing is written.
    """
    name = _check_curator_tag(tag, "add")
    return _write_molecule_tag(
        path, molecule_key, name, add=True, labeler=labeler, reason=reason, timestamp=timestamp
    )


def remove_molecule_tag(
    path: str | Path,
    molecule_key: str,
    tag: str,
    *,
    labeler: str | None = None,
    reason: str = "",
    timestamp: str | None = None,
) -> np.ndarray:
    """Remove the free tag ``tag`` from a molecule (§7.6, #634).

    Same matching, provenance, refusals and no-op rule as [`add_molecule_tag`][]: a row
    without the tag logs nothing. A pipeline tag ([`PIPELINE_TAGS`][]) is refused.
    """
    name = _check_curator_tag(tag, "remove")
    return _write_molecule_tag(
        path, molecule_key, name, add=False, labeler=labeler, reason=reason, timestamp=timestamp
    )


def restore_molecule_tags(
    path: str | Path,
    molecule_key: str,
    tags: Mapping[str, Sequence[str]],
    *,
    labeler: str | None = None,
    reason: str = "",
    timestamp: str | None = None,
) -> np.ndarray:
    """Give each row of a molecule its own tags back, by ``molecule_id`` (#1939).

    The writer behind an undo or redo of a tag edit. ``tags`` maps a row's
    ``molecule_id`` to its tags in stored order; a row it does not name keeps its tags.
    [`add_molecule_tag`][] puts a tag last and writes every row of the key, so it cannot
    put a removed tag back in its place, nor leave alone a row that never had the change.

    A row may differ from ``tags`` by one curator tag, added or removed: that is what one
    tag edit changes, and it logs the one ``/settings/tag_audit`` row such an edit logs.
    A row that already has its tags logs nothing. Same matching and provenance as
    [`add_molecule_tag`][].

    Raises
    ------
    KeyError
        If no ``/molecules`` row carries ``molecule_key``.
    TypeError
        If a row's tags are one string and not a sequence of tags.
    ValueError
        If a row differs by more than one tag or in the order of the others, if that tag
        is one of [`PIPELINE_TAGS`][] or [`check_tag`][] refuses it, or for the provenance
        [`add_molecule_tag`][] refuses. Nothing is written.
    """
    import h5py  # noqa: PLC0415

    from tether.project.features import WINDOW_WRITE_GUARD  # noqa: PLC0415

    wanted: dict[str, tuple[str, ...]] = {}
    for molecule_id, names in tags.items():
        if isinstance(names, str):
            raise TypeError("tags must be a sequence of tags, not a single string")
        wanted[str(molecule_id)] = tuple(name.strip() for name in names)
    labeler, timestamp = _resolve_provenance(labeler, timestamp, reason)
    path = Path(path)
    with WINDOW_WRITE_GUARD, h5py.File(path, "r+") as f:
        mol_table = f[_MOLECULES][TABLE]
        table = mol_table[:]
        changed: list[tuple[int, str]] = []
        audit = []
        for i in _matched_rows(table, molecule_key, path):
            molecule_id = _to_str(table["molecule_id"][i])
            old = split_tags(table["tags"][i])
            new = wanted.get(molecule_id, old)
            if new == old:
                continue
            tag, add = _one_tag_change(old, new)
            _check_curator_tag(tag, "add" if add else "remove")
            changed.append((i, join_tags(new)))
            audit.append(
                {
                    "event": _ADD_TAG if add else _REMOVE_TAG,
                    "target": TAG_TARGET_MOLECULE,
                    "molecule_id": molecule_id,
                    "molecule_key": molecule_key,
                    "condition_id": _to_str(table["condition_id"][i]),
                    "tag": tag,
                    "old_tags": _to_str(table["tags"][i]),
                    "new_tags": join_tags(new),
                    "labeler": labeler,
                    "timestamp": timestamp,
                    "reason": reason,
                }
            )
        # 1) the audit rows FIRST, 2) then the field (ordered for recovery).
        written = _append_tag_audit(f, audit)
        for i, joined in changed:
            row = mol_table[i]
            row["tags"] = joined
            mol_table[i] = row
    return written


def _one_tag_change(old: tuple[str, ...], new: tuple[str, ...]) -> tuple[str, bool]:
    """Return the one tag that differs and whether ``new`` adds it; else ``ValueError``."""
    longer, shorter = (new, old) if len(new) > len(old) else (old, new)
    for tag in longer:
        if tuple(t for t in longer if t != tag) == shorter:
            return tag, longer is new
    raise ValueError(
        f"the tags {join_tags(old)!r} and {join_tags(new)!r} differ by more than one tag"
    )


def read_tag_audit(path: str | Path) -> np.ndarray:
    """Read ``/settings/tag_audit`` (append order); zero rows when never written."""
    import h5py  # noqa: PLC0415
    import numpy as np  # noqa: PLC0415

    with h5py.File(Path(path), "r") as f:
        settings = f[_SETTINGS]
        if _TAG_AUDIT_NAME not in settings:
            return np.zeros(0, dtype=_tag_audit_dtype())
        return settings[_TAG_AUDIT_NAME][:]
