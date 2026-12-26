# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""Reads behind the curation view's category and analysis-window keys (#359, PRD §7.3).

The keys ``1``–``9``, ``0``, ``-``/``=``, ``[``/``]``, ``R`` and ``P`` write through the
[`Project`][tether.project.core.Project] setters of #358. Before a write the application
needs three facts about the selected molecule, and these functions read them. The functions
listed below read and never write, so, like [`tether.services.notices`][], they are plain
functions here rather than registered service commands, and they import the core only when
they run (ADR-0100). The one command here that writes is listed after them.

- [`stored_molecule`][] — the selected row's condition, ``frame_range`` and absolute
  ``analysis_window``, resolved by the rules every windowed reader applies, and
  [`stored_molecules`][] for every row that shares its key, and [`stored_rows`][] for
  the rows of many keys in one read.
- [`summed_bleach_frame`][] — the first frame of the summed-intensity photobleach, by the
  detector and priors that
  [`compute_photobleach`][tether.project.photobleach.compute_photobleach] runs.
- [`curation_snapshot`][] — the accept/reject state of one molecule as an undo restores
  it (#632): its ``curation_label``, whether a carried label waits for review, and the
  reason of a reject.
- [`molecule_states`][] — what the molecule list shows for every row (#630): the curation
  state, the category, and whether an idealization exists and is stale.
- [`category_names`][], [`category_classes`][], [`category_members`][] and
  [`condition_key`][] — what the category editor and the number keys show for one
  condition (#633): its ordered list, the class each key gives, the molecules that have a
  name, and the key that names the condition.
- [`curation_traces`][] — every row with its trace, as the curation view opens a project
  (with its stored first-bleach frames, [`stored_bleach_frames`][], #364), and
  [`overlap_lookup`][] — each molecule's nearest neighbour and cached patch, as the
  overlap view shows them (#1504).
- [`apparent_fret`][], [`corrected_fret`][] and [`cross_correlation`][] — the values the
  trace panel draws from a trace it already holds (#1504, #362). They read nothing.
- [`correction_factors`][] — the applied ``(α, γ)`` of every row, or ``None`` for a row with
  no valid correction, so the trace panel can draw corrected E again after a correction
  changed (#362).
- [`molecule_tags`][], [`condition_tags`][], [`project_tags`][] and [`pipeline_tags`][] — the
  free tags of a molecule and of each condition, every tag the project uses (for the
  completion of the tag field), and the two tags the pipeline writes, which a curator
  cannot change (#634, ADR-0165).

The registered service command ``label reject`` ([`LabelRejectRequest`][], [`run`][] and
[`run_held`][], #1496) writes. It rejects a molecule with a reason of
[`REJECT_REASONS`][tether.project.labels.REJECT_REASONS], or gives a molecule that is
rejected already another reason. The trace dock of the application and the command line
(``tether label reject``) both run it, so both write the same rows (PRD §7.2,
FR-WORKFLOW-7). [`choosable_reject_reasons`][] names the codes it accepts.

Five functions write a free tag (#634): [`add_molecule_tag`][] and [`remove_molecule_tag`][]
for the trace dock's tag field, [`restore_molecule_tags`][] for the undo and redo of those two
(#1939), [`add_condition_tag`][] and [`remove_condition_tag`][] for the
Conditions dialog. Each takes the open [`Project`][tether.project.core.Project] handle and
holds the writer lock's guard from its check to the end of the write, so it refuses the write
when another writer holds the project or took it meanwhile (#1871).
Each raises [`RequestRefused`][] for a tag the store cannot hold, before any write. They are
plain functions, not registered service commands: their command-line route is a later issue.
A tag is not a training label: none of them touches the curation label, the category or
the ranker.
"""

from __future__ import annotations

from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any, ClassVar

from tether.services.base import CommandFailed, Request, RequestRefused

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence

    import numpy as np

    from tether.analysis.crosscorr import CrossCorrelation
    from tether.analysis.overlap import OverlapInfo
    from tether.io.filename import ConditionKey

__all__ = [
    "ACCEPTED",
    "CURATION_STATES",
    "REJECTED",
    "UNDECIDED",
    "CurationSnapshot",
    "CurationTrace",
    "LabelRejectRequest",
    "LabelRejectResult",
    "MoleculeState",
    "StoredMolecule",
    "add_condition_tag",
    "add_molecule_tag",
    "apparent_fret",
    "category_classes",
    "category_members",
    "category_names",
    "choosable_reject_reasons",
    "condition_files",
    "condition_key",
    "condition_tags",
    "corrected_fret",
    "correction_factors",
    "cross_correlation",
    "curation_snapshot",
    "curation_state",
    "curation_traces",
    "calibration_windows",
    "molecule_states",
    "molecule_tags",
    "overlap_lookup",
    "pipeline_tags",
    "project_tags",
    "reject_reason_meanings",
    "remove_condition_tag",
    "remove_molecule_tag",
    "restore_molecule_tags",
    "resolved_frame_range",
    "resolved_window",
    "run",
    "run_held",
    "stored_bleach_frames",
    "stored_molecule",
    "stored_molecules",
    "stored_rows",
    "summed_bleach_frame",
]

#: The curation state of a molecule that is accepted (``curation_label`` ``+1``).
ACCEPTED = "accepted"
#: The curation state of a molecule that is rejected (``curation_label`` ``-1``).
REJECTED = "rejected"
#: The curation state of a molecule with no decision (``curation_label`` ``0``).
UNDECIDED = "undecided"
#: The three curation states, in the order the molecule list counts them (#630).
CURATION_STATES = (ACCEPTED, REJECTED, UNDECIDED)


@dataclass(frozen=True)
class StoredMolecule:
    """The ``/molecules`` facts a curation category or window write starts from.

    Attributes
    ----------
    row
        The row index in ``/molecules`` (and so in ``/traces``).
    molecule_key
        The row's ``molecule_key``.
    condition_id
        The molecule's condition, whose category list the number keys index.
    frame_range
        ``(start, stop)`` native frames, resolved by [`resolved_frame_range`][].
    window
        The absolute ``(start, stop)`` analysis window, resolved by [`resolved_window`][].
    category
        The row's category name; ``""`` when it has none.
    molecule_id
        The row's unique ``molecule_id``.
    tags
        The row's tags, in stored order (#1939); ``()`` when it has none.
    """

    row: int
    molecule_key: str
    condition_id: str
    frame_range: tuple[int, int]
    window: tuple[int, int]
    category: str = ""
    molecule_id: str = ""
    tags: tuple[str, ...] = ()


def resolved_frame_range(frame_range: Any, n_frames: int) -> tuple[int, int]:
    """Return a row's ``frame_range`` as ints; unset ``[0, 0]`` is the whole row.

    An unset range reads as ``(0, n_frames)``.

    The rule the curation view's trace reader applies (``traces_from_store``), so a window
    read here lines up with the trace the view shows.
    """
    lo, hi = int(frame_range[0]), int(frame_range[1])
    return (0, n_frames) if hi <= lo else (lo, hi)


def resolved_window(analysis_window: Any, frame_range: tuple[int, int]) -> tuple[int, int]:
    """Return a row's absolute ``analysis_window``; unset (``stop <= start``) is ``frame_range``.

    The same fallback every windowed reader applies (§7.2).
    """
    start, stop = int(analysis_window[0]), int(analysis_window[1])
    return frame_range if stop <= start else (start, stop)


def calibration_windows(path: Any) -> np.ndarray:
    """Return the absolute calibration window of each ``/molecules`` row, in row order (#928).

    The windows γ reads its acceptor-bleach step from, apart from the analysis window
    ([`tether.project.calibration_windows`][]); a row with none stored has its default.
    """
    from tether.project.calibration_windows import read_calibration_windows  # noqa: PLC0415

    windows, _ = read_calibration_windows(path)
    return windows


def _text(value: object) -> str:
    return value.decode("utf-8") if isinstance(value, bytes) else str(value)


def stored_rows(
    project_path: str | Path, molecule_keys: Iterable[str]
) -> tuple[StoredMolecule, ...]:
    """Read every ``/molecules`` row whose key is in ``molecule_keys``, in row order (read-only).

    One open of the file serves any number of keys, so a caller that refreshes many rows
    after one write (a return-leg import) reads once. Keys no row carries are skipped;
    an empty result is not an error.
    """
    import h5py  # noqa: PLC0415

    from tether.io.schema import TABLE  # noqa: PLC0415
    from tether.project.molecule_edits import split_tags  # noqa: PLC0415

    wanted = set(molecule_keys)
    with h5py.File(Path(project_path), "r") as f:
        table = f["molecules"][TABLE]
        keys = [_text(k) for k in table.fields("molecule_key")[:]]
        rows = [i for i, key in enumerate(keys) if key in wanted]
        records = [table[i] for i in rows]
        n_frames = next(
            (int(layer.shape[1]) for layer in f["traces"].values() if layer.ndim == 2), 0
        )
    out = []
    for row, record in zip(rows, records, strict=True):
        frame_range = resolved_frame_range(record["frame_range"], n_frames)
        out.append(
            StoredMolecule(
                row=row,
                molecule_key=keys[row],
                condition_id=_text(record["condition_id"]),
                frame_range=frame_range,
                window=resolved_window(record["analysis_window"], frame_range),
                category=_text(record["category"]),
                molecule_id=_text(record["molecule_id"]),
                tags=split_tags(record["tags"]),
            )
        )
    return tuple(out)


def stored_molecules(project_path: str | Path, molecule_key: str) -> tuple[StoredMolecule, ...]:
    """Read every ``/molecules`` row that carries ``molecule_key``, in row order (read-only).

    A key-based setter writes all of them, each clamped to its own ``frame_range``, so a
    caller that shows rows refreshes each one from here after a write. Raises
    ``KeyError`` when no row carries the key.
    """
    out = stored_rows(project_path, (molecule_key,))
    if not out:
        raise KeyError(
            f"no molecule with molecule_key {molecule_key!r} in {Path(project_path).name}"
        )
    return out


def stored_molecule(
    project_path: str | Path, molecule_key: str, *, row: int | None = None
) -> StoredMolecule:
    """Read row ``row`` of ``/molecules`` if it carries ``molecule_key``, else the first that does.

    Pass the row the curator selected: two rows can share a key (the same file extracted
    twice) with different frame ranges and windows, and an edit starts from the selected
    one. Read-only; raises ``KeyError`` when no row carries the key.
    """
    matches = stored_molecules(project_path, molecule_key)
    return next((m for m in matches if m.row == row), matches[0])


@dataclass(frozen=True)
class MoleculeState:
    """What the molecule list shows for one ``/molecules`` row (#630, PRD §7.3).

    Attributes
    ----------
    row
        The row index in ``/molecules`` (and so in the list).
    molecule_key
        The row's ``molecule_key``.
    movie_id
        The movie the row was extracted from.
    curation
        [`ACCEPTED`][], [`REJECTED`][] or [`UNDECIDED`][] (see [`curation_state`][]).
    category
        The row's category name; ``""`` when it has none.
    idealized
        Whether a model under ``/idealization`` holds a fit of this row.
    stale
        Whether one of those fits is stale: the row's inputs changed after the fit.
    tags
        The row's tags, in stored order (#634): the curator's free tags and any tag
        the pipeline wrote. ``()`` when it has none.
    disagree
        Whether a curator's decision on the row's molecule, merged from a split file,
        differs from its current label and waits for the owner's answer (#637; see
        [`curators_disagree`][tether.services.merge_curation.curators_disagree]).
    """

    row: int
    molecule_key: str
    movie_id: str
    curation: str
    category: str = ""
    idealized: bool = False
    stale: bool = False
    tags: tuple[str, ...] = ()
    disagree: bool = False


def curation_state(label: int) -> str:
    """Map a ``curation_label`` to its state: ``+1`` accepted, ``-1`` rejected, else undecided."""
    if label > 0:
        return ACCEPTED
    if label < 0:
        return REJECTED
    return UNDECIDED


@dataclass(frozen=True)
class CurationSnapshot:
    """One molecule's human accept/reject state, as an undo writes it back (#632).

    Attributes
    ----------
    label
        The ``curation_label``: ``+1`` accepted, ``-1`` rejected, ``0`` uncurated.
    pending
        Whether a row of the molecule carries a label of an earlier trace generation that
        waits for review (ADR-0136).
    reason, note, value
        The reason row of the current reject
        ([`reject_record_of`][tether.project.labels.reject_record_of]): its reason code,
        note and threshold value. ``"unspecified"``, ``""`` and ``None`` when the molecule
        is not rejected or its reject has no reason row.
    """

    label: int
    pending: bool = False
    reason: str = "unspecified"
    note: str = ""
    value: float | None = None


def curation_snapshot(project_path: str | Path, molecule_key: str) -> CurationSnapshot:
    """Read the [`CurationSnapshot`][] of ``molecule_key`` (read-only).

    Raises ``KeyError`` when no row carries the key.
    """
    import math  # noqa: PLC0415

    import h5py  # noqa: PLC0415

    from tether.io.generations import pending_label_ids_in  # noqa: PLC0415
    from tether.io.schema import TABLE  # noqa: PLC0415
    from tether.project.labels import CurationLabel, reject_record_of  # noqa: PLC0415

    path = Path(project_path)
    with h5py.File(path, "r") as f:
        table = f["molecules"][TABLE]
        keys = [_text(k) for k in table.fields("molecule_key")[:]]
        rows = [i for i, key in enumerate(keys) if key == molecule_key]
        if not rows:
            raise KeyError(f"no molecule with molecule_key {molecule_key!r} in {path.name}")
        ids = table.fields("molecule_id")[:]
        label = int(table.fields("curation_label")[rows[0]])
        waiting = pending_label_ids_in(f)
        pending = any(_text(ids[i]) in waiting for i in rows)
    if label != CurationLabel.REJECT:
        return CurationSnapshot(label=label, pending=pending)
    record = reject_record_of(path, molecule_key)
    if record is None:
        return CurationSnapshot(label=label, pending=pending)
    value = float(record["value"])
    return CurationSnapshot(
        label=label,
        pending=pending,
        reason=_text(record["reason"]),
        note=_text(record["note"]),
        value=None if math.isnan(value) else value,
    )


def molecule_states(project_path: str | Path) -> tuple[MoleculeState, ...]:
    """Read the list state of every ``/molecules`` row, in row order (read-only, #630).

    One read of ``/molecules`` gives the curation state, the category and the tags, and one
    read of ``/labels`` the molecules where curators disagree (#637). For the
    idealization marks each model's staleness stamp is read and checked against the
    current traces, by the rule of
    [`stale_row_ids`][tether.project.idealize.stale_row_ids], from one read of the traces
    for all models (#1410); the join is on the unique
    ``molecule_id``, so two rows that share a ``molecule_key`` keep their own marks.
    """
    import h5py  # noqa: PLC0415

    from tether.io.schema import TABLE  # noqa: PLC0415
    from tether.project.idealize import (  # noqa: PLC0415
        list_idealizations,
        read_staleness_stamp,
        stale_row_ids_each,
    )
    from tether.project.molecule_edits import split_tags  # noqa: PLC0415
    from tether.services.merge_curation import curators_disagree  # noqa: PLC0415

    path = Path(project_path)
    with h5py.File(path, "r") as f:
        table = f["molecules"][TABLE]
        if table.shape[0] == 0:
            return ()
        keys = [_text(k) for k in table.fields("molecule_key")[:]]
        ids = [_text(k) for k in table.fields("molecule_id")[:]]
        movies = [_text(k) for k in table.fields("movie_id")[:]]
        categories = [_text(k) for k in table.fields("category")[:]]
        labels = [int(v) for v in table.fields("curation_label")[:]]
        tags = [split_tags(v) for v in table.fields("tags")[:]]
    disagree = curators_disagree(path)
    stamps = [read_staleness_stamp(path, model) for model in list_idealizations(path)]
    fitted: set[str] = set()
    stale: set[str] = set()
    for stamp, stale_ids in zip(stamps, stale_row_ids_each(path, stamps), strict=True):
        fitted.update(stamp.molecule_ids)
        stale.update(stale_ids)
    return tuple(
        MoleculeState(
            row=row,
            molecule_key=keys[row],
            movie_id=movies[row],
            curation=curation_state(labels[row]),
            category=categories[row],
            idealized=ids[row] in fitted,
            stale=ids[row] in stale,
            tags=tags[row],
            disagree=keys[row] in disagree,
        )
        for row in range(len(keys))
    )


def summed_bleach_frame(project_path: str | Path, molecule: StoredMolecule) -> int:
    """Return the absolute first frame of ``molecule``'s summed-intensity photobleach.

    Runs the same summed-intensity detector and frozen §11.2 priors as
    [`compute_photobleach`][tether.project.photobleach.compute_photobleach] on the
    row's background-subtracted donor and acceptor over its ``frame_range``.
    Returns ``frame_range[1]`` when no bleach is detected and raises ``KeyError``
    when the corrected layers are missing.
    """
    import h5py  # noqa: PLC0415
    import numpy as np  # noqa: PLC0415

    from tether.fret.photobleach import detect_photobleach  # noqa: PLC0415
    from tether.project.trace_layers import INTENSITY_QUANTITY_LAYERS  # noqa: PLC0415

    lo, hi = molecule.frame_range
    donor_layer, acceptor_layer = INTENSITY_QUANTITY_LAYERS["corrected"]
    with h5py.File(Path(project_path), "r") as f:
        traces = f["traces"]
        for layer in (donor_layer, acceptor_layer):
            if layer not in traces:
                raise KeyError(f"project has no /traces/{layer}; run extraction first")
        donor = np.asarray(traces[donor_layer][molecule.row, lo:hi], dtype=np.float64)
        acceptor = np.asarray(traces[acceptor_layer][molecule.row, lo:hi], dtype=np.float64)
    return lo + int(detect_photobleach(donor, acceptor).sum_pb)


# --- one condition's category list, for the editor and the keys (#633) ------------


def category_names(project_path: str | Path, condition_id: str) -> tuple[str, ...]:
    """Read the ordered category list of ``condition_id`` (``()`` when it has none).

    Read-only, through
    [`read_category_list`][tether.project.conditions.read_category_list].
    """
    from tether.project.conditions import read_category_list  # noqa: PLC0415

    return read_category_list(project_path, condition_id).categories


def category_classes(project_path: str | Path, condition_id: str) -> dict[int, str]:
    """Read the class each number key gives in ``condition_id``, as ``{class: name}``.

    The classes are ``>= 1``; class 0 is always *uncategorized* and is not listed.
    Read-only, through the persisted lookup of
    [`read_class_lookup`][tether.project.conditions.read_class_lookup] (ADR-0125).
    Raises `ValueError` when that lookup disagrees with the list beside it.
    """
    from tether.project.conditions import read_class_lookup  # noqa: PLC0415

    return dict(read_class_lookup(project_path, condition_id).classes)


def category_members(project_path: str | Path, condition_id: str, category: str) -> tuple[str, ...]:
    """Read the keys of the molecules of ``condition_id`` whose stored category is ``category``.

    In row order, each key once (two rows can share a key). Read-only.
    """
    import h5py  # noqa: PLC0415

    from tether.io.schema import TABLE  # noqa: PLC0415

    with h5py.File(Path(project_path), "r") as f:
        table = f["molecules"][TABLE]
        keys = [_text(k) for k in table.fields("molecule_key")[:]]
        conditions = [_text(k) for k in table.fields("condition_id")[:]]
        categories = [_text(k) for k in table.fields("category")[:]]
    members = (
        key
        for key, cid, name in zip(keys, conditions, categories, strict=True)
        if cid == condition_id and name == category
    )
    return tuple(dict.fromkeys(members))


def condition_key(project_path: str | Path, condition_id: str) -> ConditionKey | None:
    """Read the ``/conditions`` key of ``condition_id``, or ``None`` when it has no row.

    Read-only, through
    [`read_condition_keys`][tether.project.conditions.read_condition_keys].
    """
    from tether.project.conditions import read_condition_keys  # noqa: PLC0415

    return read_condition_keys(project_path).get(condition_id)


# --- what the curation view reads when a project opens (#1504) -----------------------


@dataclass(frozen=True, eq=False)
class CurationTrace:
    """One ``/molecules`` row with its trace, as the curation view draws it (#1504).

    Attributes
    ----------
    molecule_key
        The row's ``molecule_key``.
    movie_id
        The movie the row was extracted from.
    donor, acceptor
        The chosen intensity layer over the row's whole ``frame_range``, as ``float64``:
        the whole trace with its post-bleach frames, not only the analysis window.
    frame_range
        ``(start, stop)`` native frames, resolved by [`resolved_frame_range`][].
    window
        The absolute analysis window, resolved by [`resolved_window`][].
    calibration_window
        The absolute calibration window of the row ([`calibration_windows`][]).
    correction
        The ``(α, γ)`` the row's corrected E applies, or ``None`` when the row carries no
        valid correction and its E is apparent E
        ([`applied_factors`][tether.project.correct.applied_factors], #362), or when the
        trace is on the ``"raw"`` layer.
    bleach_frames
        The row's absolute ``(donor, acceptor)`` first-bleach frames, as the project's
        photobleach pass stores them
        ([`compute_photobleach`][tether.project.photobleach.compute_photobleach]), or
        ``None`` when no pass has stored them (#364). Each lies in ``frame_range``, its stop
        included: the stop means the channel does not bleach within the trace.
    """

    molecule_key: str
    movie_id: str
    donor: np.ndarray
    acceptor: np.ndarray
    frame_range: tuple[int, int]
    window: tuple[int, int]
    calibration_window: tuple[int, int]
    correction: tuple[float, float] | None = None
    bleach_frames: tuple[int, int] | None = None


def curation_traces(
    project_path: str | Path, *, intensity_quantity: str = "corrected"
) -> tuple[CurationTrace, ...]:
    """Read every ``/molecules`` row with its trace, in row order (read-only).

    Row *i* of ``/molecules`` and of ``/traces`` is the same molecule (§5.1). Each trace is
    the row's slice of the layer ``intensity_quantity`` names through the frozen
    [`INTENSITY_QUANTITY_LAYERS`][tether.project.trace_layers.INTENSITY_QUANTITY_LAYERS]
    map: ``"corrected"``, the background-subtracted layer that round-trip and analysis-only
    projects both hold (no α or γ applied to it), or ``"raw"``. Each trace of the
    ``"corrected"`` layer also carries the row's applied α and γ (``correction``), from which
    corrected E is computed (#362); a ``"raw"`` trace carries ``None``, because corrected E is
    defined on background-subtracted intensities.
    Rejected molecules are included. A project with no molecule, or whose traces have no
    frame, gives ``()``.

    Raises
    ------
    ValueError
        ``intensity_quantity`` is unknown, or the project lacks its layer (``"raw"`` on an
        analysis-only project, which holds only the corrected layers).
    """
    import numpy as np  # noqa: PLC0415

    from tether.imaging.extract import read_molecules, read_traces  # noqa: PLC0415
    from tether.project.trace_layers import INTENSITY_QUANTITY_LAYERS  # noqa: PLC0415

    if intensity_quantity not in INTENSITY_QUANTITY_LAYERS:
        raise ValueError(
            f"intensity_quantity must be one of {sorted(INTENSITY_QUANTITY_LAYERS)}, "
            f"got {intensity_quantity!r}"
        )
    donor_key, acceptor_key = INTENSITY_QUANTITY_LAYERS[intensity_quantity]
    molecules = read_molecules(project_path)
    if molecules.shape[0] == 0:
        return ()
    traces = read_traces(project_path)
    for key in (donor_key, acceptor_key):
        if key not in traces:
            raise ValueError(
                f"{Path(project_path).name}/traces has no {key!r} layer "
                f"(intensity_quantity={intensity_quantity!r})"
            )
    donor_all = traces[donor_key]
    acceptor_all = traces[acceptor_key]
    max_t = int(donor_all.shape[1]) if donor_all.ndim == 2 else 0
    if max_t == 0:  # molecules but zero-width traces: nothing to draw
        return ()
    calibration = calibration_windows(project_path)  # positional, as /molecules (#928)
    # α and γ apply to the background-subtracted layer only, the one corrected E is defined
    # on: a "raw" trace carries none, and its E stays apparent E (#362).
    corrections = (
        _row_corrections(molecules)
        if intensity_quantity == "corrected"
        else (None,) * len(molecules)
    )
    out = []
    for i, record in enumerate(molecules):
        lo, hi = resolved_frame_range(record["frame_range"], max_t)
        out.append(
            CurationTrace(
                molecule_key=_text(record["molecule_key"]),
                movie_id=_text(record["movie_id"]),
                donor=np.asarray(donor_all[i, lo:hi], dtype=np.float64),
                acceptor=np.asarray(acceptor_all[i, lo:hi], dtype=np.float64),
                frame_range=(lo, hi),
                window=resolved_window(record["analysis_window"], (lo, hi)),
                calibration_window=(int(calibration[i][0]), int(calibration[i][1])),
                correction=corrections[i],
                bleach_frames=stored_bleach_frames(record["bleach_frames"], (lo, hi)),
            )
        )
    return tuple(out)


def stored_bleach_frames(
    bleach_frames: Any, frame_range: tuple[int, int]
) -> tuple[int, int] | None:
    """Return a row's stored ``(donor, acceptor)`` first-bleach frames, or ``None`` (#364).

    ``None`` while either frame lies outside ``frame_range`` (its stop included), which is
    how a row reads before a photobleach pass has stored them: the ``-1`` sentinel
    [`compute_photobleach`][tether.project.photobleach.compute_photobleach] leaves.
    """
    lo, hi = frame_range
    donor, acceptor = int(bleach_frames[0]), int(bleach_frames[1])
    if not (lo <= donor <= hi and lo <= acceptor <= hi):
        return None
    return donor, acceptor


def _row_corrections(molecules: Any) -> tuple[tuple[float, float] | None, ...]:
    """Return the applied ``(α, γ)`` of each ``/molecules`` row (``None``: no valid one)."""
    from tether.project.correct import applied_factors  # noqa: PLC0415

    return tuple(
        applied_factors(
            float(record["alpha"]), float(record["gamma"]), _text(record["correction_method"])
        )
        for record in molecules
    )


def correction_factors(
    project_path: str | Path,
) -> tuple[tuple[str, tuple[float, float] | None], ...]:
    """Return ``(molecule_key, (α, γ))`` of every ``/molecules`` row, in row order (read-only).

    The factors are ``None`` for a row with no valid correction, whose E is apparent E: the
    rule of [`applied_factors`][tether.project.correct.applied_factors], which is also what
    [`curation_traces`][] gives each trace of the ``"corrected"`` layer. The trace panel
    reads it again after a correction pass and at each readiness read while corrected E is
    allowed, so the corrected E it draws is the stored one (#362); it takes a row's factors
    only where the row's key is its trace's, as it does for the curation states.
    """
    from tether.imaging.extract import read_molecules  # noqa: PLC0415

    molecules = read_molecules(project_path)
    keys = [_text(record["molecule_key"]) for record in molecules]
    return tuple(zip(keys, _row_corrections(molecules), strict=True))


def _stored_disk_radius(path: str | Path) -> float | None:
    """Return the experiment's extraction ``disk_radius``, or ``None`` when none is stored."""
    import h5py  # noqa: PLC0415

    try:
        with h5py.File(path, "r") as handle:
            group = handle.get("/settings/extraction")
            if group is not None and "disk_radius" in group.attrs:
                return float(group.attrs["disk_radius"])
    except OSError:
        return None
    return None


def overlap_lookup(
    project_path: str | Path, *, aperture_radius: float | None = None
) -> Callable[[str], OverlapInfo | None]:
    """Return the overlap view's ``molecule_key -> OverlapInfo`` lookup (read-only).

    Reads ``/molecules`` (donor coordinates and ``movie_id``) and the cached ``/patches``
    once, and computes each molecule's nearest-neighbour distance and apertures-overlap
    flag with [`neighbor_report`][tether.analysis.overlap.neighbor_report], confined to its
    own movie (§5.2). The spots never move with curation, so this runs once, not on each
    selection. ``aperture_radius`` defaults to the stored extraction ``disk_radius``, else
    [`DEFAULT_APERTURE_RADIUS`][tether.analysis.overlap.DEFAULT_APERTURE_RADIUS]. A project
    with no ``/patches`` (an analysis-only import) still gives the distances, with no patch
    (§7.4). The lookup gives ``None`` for a key the project does not hold.
    """
    import numpy as np  # noqa: PLC0415

    from tether.analysis.overlap import (  # noqa: PLC0415
        DEFAULT_APERTURE_RADIUS,
        OverlapInfo,
        neighbor_report,
    )
    from tether.imaging.extract import read_molecules, read_patches  # noqa: PLC0415

    mols = read_molecules(project_path)
    keys = [_text(k) for k in mols["molecule_key"]]
    coords = np.asarray(mols["donor_xy"], dtype=np.float64)
    movie_ids = np.array([_text(m) for m in mols["movie_id"]])

    if aperture_radius is None:
        stored = _stored_disk_radius(project_path)
        radius = stored if stored is not None else DEFAULT_APERTURE_RADIUS
    else:
        radius = float(aperture_radius)

    report = neighbor_report(coords, aperture_radius=radius, groups=movie_ids)

    try:
        patches = read_patches(project_path).get("donor")
    except (KeyError, OSError):
        patches = None  # analysis-only project: no cached patch to show

    index_of = {key: i for i, key in enumerate(keys)}

    def _overlap(molecule_key: str) -> OverlapInfo | None:
        i = index_of.get(molecule_key)
        if i is None:
            return None
        neighbor = report.neighbor_of(i)
        return OverlapInfo(
            nn_distance=report.distance_of(i),
            overlaps=report.overlaps_at(i),
            aperture_radius=radius,
            patch=(np.asarray(patches[i]) if patches is not None else None),
            name=molecule_key,
            nn_molecule_key=(keys[neighbor] if neighbor is not None else None),
        )

    return _overlap


# --- what the trace panel draws from a trace it holds (#1504) ------------------------


def apparent_fret(donor: Any, acceptor: Any) -> np.ndarray:
    """Return the apparent FRET efficiency ``A / (D + A)`` of a trace, frame by frame.

    This is [`apparent_fret`][tether.fret.efficiency.apparent_fret]: ``float64``, ``NaN``
    where ``D + A`` is zero, and not clipped to ``[0, 1]``.
    """
    from tether.fret.efficiency import apparent_fret as _apparent_fret  # noqa: PLC0415

    return _apparent_fret(donor, acceptor)


def corrected_fret(donor: Any, acceptor: Any, *, alpha: float, gamma: float) -> np.ndarray:
    """Return the corrected FRET efficiency of a trace, frame by frame, with ``α`` and ``γ``.

    This is [`corrected_fret`][tether.fret.efficiency.corrected_fret]: ``float64``, ``NaN``
    where ``I_A,corr + γ·I_D,corr`` is zero, and not clipped to ``[0, 1]``. It checks no
    factor: pass only the ``(α, γ)`` of a row that carries a valid correction
    ([`correction_factors`][]), never a withheld one.
    """
    from tether.fret.efficiency import corrected_fret as _corrected_fret  # noqa: PLC0415

    return _corrected_fret(donor, acceptor, alpha=alpha, gamma=gamma)


def cross_correlation(donor: Any, acceptor: Any, *, max_lag: int) -> CrossCorrelation:
    """Return the Pearson donor-acceptor cross-correlation of a trace for lags ``|k| <= max_lag``.

    This is [`cross_correlation`][tether.analysis.crosscorr.cross_correlation], with the
    same errors: it raises ``ValueError`` on a non-finite or too-short trace.
    """
    from tether.analysis.crosscorr import cross_correlation as _cross_correlation  # noqa: PLC0415

    return _cross_correlation(donor, acceptor, max_lag=max_lag)


# --- the service command that rejects with a reason (#1496, PRD §7.2) ----------------


def choosable_reject_reasons() -> tuple[str, ...]:
    """Return the reject reason codes a curator may choose, in the order of the list.

    Every code of [`REJECT_REASONS`][tether.project.labels.REJECT_REASONS] but
    ``"threshold"``: a score threshold writes that one, with the threshold value (#643).
    """
    from tether.project.labels import REJECT_REASON_THRESHOLD, REJECT_REASONS  # noqa: PLC0415

    return tuple(code for code in REJECT_REASONS if code != REJECT_REASON_THRESHOLD)


def reject_reason_meanings() -> dict[str, str]:
    """Return what each code of [`REJECT_REASONS`][tether.project.labels.REJECT_REASONS] means.

    Every code, ``"threshold"`` included, so a reader can show the reason of any reject.
    """
    from tether.project.labels import REJECT_REASONS  # noqa: PLC0415

    return dict(REJECT_REASONS)


@dataclass(frozen=True, kw_only=True)
class LabelRejectRequest(Request):
    """Reject ``molecule`` in ``project`` with the reason ``reason`` (#1496).

    ``reason`` is one of [`choosable_reject_reasons`][]; ``note`` says more, and the code
    ``"other"`` needs one. A molecule that is rejected already gets the new reason by a new
    reject, so the ``/labels`` log and the reject log only gain rows (PRD §5.1). ``by`` is
    the curator; ``None`` reads it as the ``labeler`` of a curation label is
    ([`default_labeler`][tether.project.labels.default_labeler]).
    """

    COMMAND: ClassVar[str] = "label reject"
    VERSION: ClassVar[int] = 1
    PATH_FIELDS: ClassVar[tuple[str, ...]] = ("project",)
    PROJECT_FIELD: ClassVar[str | None] = "project"

    project: str
    molecule: str
    reason: str
    note: str = ""
    by: str | None = None


@dataclass(frozen=True)
class LabelRejectResult:
    """The outcome of a ``label reject`` command.

    Attributes
    ----------
    project
        The project written.
    molecule
        The ``molecule_key`` of the molecule.
    reason, note
        The reason code and the note of the molecule's current reject.
    labeler
        The curator the reject is written for.
    was_rejected
        Whether the molecule was rejected before the command: the command then changed
        the reason of its reject.
    written
        Whether the command wrote. It writes nothing when the molecule's current reject
        already has ``reason`` and ``note``.
    """

    project: Path
    molecule: str
    reason: str
    note: str
    labeler: str
    was_rejected: bool
    written: bool


def _refuse_reason(reason: str, note: str) -> None:
    """Raise [`RequestRefused`][] for a reason a curator may not choose, before any read."""
    from tether.project.labels import (  # noqa: PLC0415
        REJECT_REASON_OTHER,
        REJECT_REASON_THRESHOLD,
        check_note,
    )

    codes = ", ".join(choosable_reject_reasons())
    if reason == REJECT_REASON_THRESHOLD:
        raise RequestRefused(
            "the reason 'threshold' is written by a score threshold, with its value; "
            f"choose one of: {codes}"
        )
    if reason not in choosable_reject_reasons():
        raise RequestRefused(f"unknown reject reason {reason!r}; the codes are: {codes}")
    try:
        check_note(note)
    except ValueError as exc:
        raise RequestRefused(str(exc)) from None
    if reason == REJECT_REASON_OTHER and not note.strip():
        raise RequestRefused("the reason 'other' needs a note that says the reason")


#: The two format characters a name may hold: scripts such as Persian need the zero-width
#: non-joiner and joiner inside ordinary names, as the application's curator name allows.
_NAME_JOINERS = frozenset("\u200c\u200d")


def _labeler_of(request: LabelRejectRequest) -> str:
    """Return the curator of ``request``: its ``by``, else the default labeler.

    Refused before any write: a blank name, and a name with a character in Unicode category
    ``C`` (a control or format character, a surrogate the store cannot encode, a private-use
    or unassigned code point) or a line or paragraph separator, the characters the
    application refuses in a curator name. A refused name would make the ``labeler`` column
    unreadable or misleading, or fail only after ``/labels`` had grown.
    """
    import unicodedata  # noqa: PLC0415

    from tether.project.labels import default_labeler  # noqa: PLC0415

    name = request.by if request.by is not None else default_labeler()
    if not name.translate({ord(ch): None for ch in _NAME_JOINERS}).strip():
        raise RequestRefused("a reject needs the name of the curator (--by)")
    if any(
        ch not in _NAME_JOINERS and (unicodedata.category(ch)[0] == "C" or ch in "\u2028\u2029")
        for ch in name
    ):
        raise RequestRefused(f"the curator name {name!r} has a control character; give another")
    return name


def run_held(request: LabelRejectRequest, project: Any) -> LabelRejectResult:
    """Run ``request`` on a ``project`` handle that already holds the project's lock.

    The application calls this with the session lock of the open project, so the command
    neither takes nor releases a lock; [`run`][] takes it for the command line. A request
    the command refuses raises [`RequestRefused`][] before any write, and a write that
    fails raises [`CommandFailed`][].
    """
    from tether.project.labels import (  # noqa: PLC0415
        CurationLabel,
        curation_label_of,
        reject_record_of,
    )

    _refuse_reason(request.reason, request.note)
    labeler = _labeler_of(request)
    key = request.molecule
    path = Path(project.path)
    try:
        was_rejected = curation_label_of(path, key) == CurationLabel.REJECT
        record = reject_record_of(path, key) if was_rejected else None
    except KeyError:
        raise RequestRefused(f"no molecule with molecule_key {key!r} in {path.name}") from None
    except (OSError, ValueError) as exc:
        raise CommandFailed(f"cannot read {path.name}: {exc}") from exc
    if (
        record is not None
        and _text(record["reason"]) == request.reason
        and _text(record["note"]) == request.note
    ):
        return LabelRejectResult(
            project=path,
            molecule=key,
            reason=request.reason,
            note=request.note,
            labeler=_text(record["labeler"]),
            was_rejected=True,
            written=False,
        )
    try:
        project.reject(key, reason=request.reason, note=request.note, labeler=labeler)
    except (OSError, ValueError, KeyError, RuntimeError) as exc:
        raise CommandFailed(str(exc)) from exc
    return LabelRejectResult(
        project=path,
        molecule=key,
        reason=request.reason,
        note=request.note,
        labeler=labeler,
        was_rejected=was_rejected,
        written=True,
    )


def run(request: LabelRejectRequest) -> LabelRejectResult:
    """Reject the molecule with its reason, under the project's lock (``tether label reject``).

    Refuses a reason a curator may not choose, an ``"other"`` with no note, a project that
    cannot be opened and a molecule the project does not hold, each before any write.
    """
    from tether.project.core import Project  # noqa: PLC0415
    from tether.project.lock import LockError  # noqa: PLC0415

    _refuse_reason(request.reason, request.note)
    _labeler_of(request)
    try:
        project = Project.open(request.project)
    except (OSError, ValueError) as exc:
        raise RequestRefused(f"cannot open {request.project}: {exc}") from exc
    try:
        project.acquire_lock()
    except (LockError, OSError) as exc:  # OSError: a folder that refuses the guard (#1809)
        raise CommandFailed(f"cannot take the lock of {request.project}: {exc}") from exc
    try:
        return run_held(request, project)
    finally:
        project.release_lock()


# --- free tags (#634, ADR-0165) ------------------------------------------------


def pipeline_tags() -> frozenset[str]:
    """Return the tags the pipeline writes, which a curator cannot add or remove (ADR-0165)."""
    from tether.project.molecule_edits import PIPELINE_TAGS  # noqa: PLC0415

    return PIPELINE_TAGS


def molecule_tags(project_path: str | Path, molecule_key: str) -> tuple[str, ...]:
    """Read the tags of ``molecule_key``, in stored order (read-only).

    Two rows can share a key; the result is every tag that one of them carries, each
    once, in the order of the first row that carries it. Raises ``KeyError`` when no row
    carries the key.
    """
    import h5py  # noqa: PLC0415

    from tether.io.schema import TABLE  # noqa: PLC0415
    from tether.project.molecule_edits import split_tags  # noqa: PLC0415

    path = Path(project_path)
    with h5py.File(path, "r") as f:
        table = f["molecules"][TABLE]
        keys = [_text(k) for k in table.fields("molecule_key")[:]]
        rows = [i for i, key in enumerate(keys) if key == molecule_key]
        if not rows:
            raise KeyError(f"no molecule with molecule_key {molecule_key!r} in {path.name}")
        cells = table.fields("tags")[:]
    out: dict[str, None] = {}
    for i in rows:
        out.update(dict.fromkeys(split_tags(cells[i])))
    return tuple(out)


def condition_tags(project_path: str | Path) -> dict[str, tuple[str, ...]]:
    """Read the tags of every ``/conditions`` row, by ``condition_id`` (read-only)."""
    import h5py  # noqa: PLC0415

    from tether.io.schema import TABLE  # noqa: PLC0415
    from tether.project.molecule_edits import split_tags  # noqa: PLC0415

    with h5py.File(Path(project_path), "r") as f:
        table = f["conditions"][TABLE]
        ids = [_text(v) for v in table.fields("condition_id")[:]]
        cells = table.fields("tags")[:]
    return {cid: split_tags(cell) for cid, cell in zip(ids, cells, strict=True)}


def condition_files(project_path: str | Path) -> dict[str, tuple[str, ...]]:
    """Read the source file name of each movie of every condition, by ``condition_id`` (#2038).

    One name for each movie, in stored order; ``""`` where none is recorded. Two movies can
    have one file name, so a name can come twice. An imported dataset has no movie and counts
    once by its name. Molecules with no condition are left out. Read-only.
    """
    import h5py  # noqa: PLC0415

    from tether.io.schema import TABLE  # noqa: PLC0415

    with h5py.File(Path(project_path), "r") as f:
        rows = f["molecules"][TABLE].fields(["condition_id", "movie_id", "source_filename"])[:]
    files: dict[str, dict[str, str]] = {}
    for row in rows:
        condition_id, movie_id, name = (_text(value) for value in row)
        if condition_id:
            files.setdefault(condition_id, {}).setdefault(movie_id or name, name)
    return {condition_id: tuple(names.values()) for condition_id, names in files.items()}


def project_tags(project_path: str | Path) -> tuple[str, ...]:
    """Every tag a molecule or a condition of the project carries, sorted (read-only).

    The tag field of the trace dock completes from it. The pipeline tags are left out:
    a curator cannot add them.
    """
    import h5py  # noqa: PLC0415

    from tether.io.schema import TABLE  # noqa: PLC0415
    from tether.project.molecule_edits import PIPELINE_TAGS, split_tags  # noqa: PLC0415

    found: set[str] = set()
    with h5py.File(Path(project_path), "r") as f:
        for group in ("molecules", "conditions"):
            for cell in f[group][TABLE].fields("tags")[:]:
                found.update(split_tags(cell))
    return tuple(sorted(found - PIPELINE_TAGS, key=lambda t: (t.casefold(), t)))


@contextmanager
def _tag_write_locks(project: Any) -> Iterator[None]:
    """Hold what a tag write needs, from its writer check to its last byte (#1871).

    First ``WINDOW_WRITE_GUARD``, which every ``/settings/tag_audit`` append of this process
    holds; the setter takes it again, and it is reentrant. Then the lock's own guard, so a
    takeover waits for the write to end, and one that came first refuses it: a project that
    holds the lock must still hold it
    ([`holding`][tether.project.lock.holding]), and one that holds none must find no other
    writer (``tether.project.lock.writing``). The lock's guard comes second because it
    must be held only briefly, and the first wait can be long.
    """
    from tether.project import lock  # noqa: PLC0415
    from tether.project.features import WINDOW_WRITE_GUARD  # noqa: PLC0415

    with WINDOW_WRITE_GUARD:
        identity = project._acting_identity()  # first: it drops a lock inherited by a fork
        held = project._held_lock
        if held is None:
            with lock.writing(project.path, identity=identity):
                yield
        else:
            with lock.holding(project.path, held):
                project._assert_writable()  # a reservation or a hard link's lock (§5.4)
                yield


def _write_tag(project: Any, write: Callable[[], np.ndarray], target: str) -> bool:
    """Run one tag ``write`` on ``project`` under its writer lock; return whether it wrote.

    A tag or a provenance value the store cannot hold and an unknown target raise
    [`RequestRefused`][] (the setters check them before any write). A project that another
    writer holds, or whose lock was taken since this handle got it, and a failed write
    raise [`CommandFailed`][].
    """
    from tether.project.lock import LockError  # noqa: PLC0415

    try:
        with _tag_write_locks(project):
            rows = write()
    except KeyError:
        raise RequestRefused(f"no {target} in {Path(project.path).name}") from None
    except (TypeError, ValueError) as exc:
        raise RequestRefused(str(exc)) from None
    except (OSError, LockError) as exc:
        raise CommandFailed(f"cannot write {Path(project.path).name}: {exc}") from exc
    return len(rows) > 0


def add_molecule_tag(
    project: Any, molecule_key: str, tag: str, *, labeler: str | None = None
) -> bool:
    """Add ``tag`` to the molecule ``molecule_key`` of the open ``project`` (#634).

    Writes through [`tether.project.molecule_edits.add_molecule_tag`][], with its
    ``/settings/tag_audit`` row. Returns whether it wrote: a molecule that carries the tag
    already writes nothing. Raises [`RequestRefused`][] for an unknown molecule, a tag with
    a comma or a control character, or a pipeline tag, and [`CommandFailed`][] when
    another writer holds the project or the write fails.
    """
    from tether.project import molecule_edits  # noqa: PLC0415

    return _write_tag(
        project,
        lambda: molecule_edits.add_molecule_tag(project.path, molecule_key, tag, labeler=labeler),
        f"molecule with molecule_key {molecule_key!r}",
    )


def remove_molecule_tag(
    project: Any, molecule_key: str, tag: str, *, labeler: str | None = None
) -> bool:
    """Remove ``tag`` from the molecule ``molecule_key`` of the open ``project`` (#634).

    As [`add_molecule_tag`][]; a molecule without the tag writes nothing, and a pipeline
    tag is refused.
    """
    from tether.project import molecule_edits  # noqa: PLC0415

    return _write_tag(
        project,
        lambda: molecule_edits.remove_molecule_tag(
            project.path, molecule_key, tag, labeler=labeler
        ),
        f"molecule with molecule_key {molecule_key!r}",
    )


def restore_molecule_tags(
    project: Any,
    molecule_key: str,
    tags: Mapping[str, Sequence[str]],
    *,
    labeler: str | None = None,
    reason: str = "",
) -> bool:
    """Give each row of ``molecule_key`` its own tags back, by ``molecule_id`` (#1939).

    The undo and redo of a tag edit, through
    [`tether.project.molecule_edits.restore_molecule_tags`][], with its
    ``/settings/tag_audit`` row, whose ``reason`` is ``reason``. Returns whether it wrote.
    Raises as [`add_molecule_tag`][], and [`RequestRefused`][] when a row differs by more
    than one tag.
    """
    from tether.project import molecule_edits  # noqa: PLC0415

    return _write_tag(
        project,
        lambda: molecule_edits.restore_molecule_tags(
            project.path, molecule_key, tags, labeler=labeler, reason=reason
        ),
        f"molecule with molecule_key {molecule_key!r}",
    )


def add_condition_tag(
    project: Any, condition_id: str, tag: str, *, labeler: str | None = None
) -> bool:
    """Add ``tag`` to the condition ``condition_id`` of the open ``project`` (#634).

    Writes through [`tether.project.conditions.add_condition_tag`][]. The same refusals
    as [`add_molecule_tag`][]; a condition with no ``/conditions`` row is refused too.
    """
    from tether.project import conditions  # noqa: PLC0415

    return _write_tag(
        project,
        lambda: conditions.add_condition_tag(project.path, condition_id, tag, labeler=labeler),
        f"condition row {condition_id!r}; confirm the condition first",
    )


def remove_condition_tag(
    project: Any, condition_id: str, tag: str, *, labeler: str | None = None
) -> bool:
    """Remove ``tag`` from the condition ``condition_id`` of the open ``project`` (#634)."""
    from tether.project import conditions  # noqa: PLC0415

    return _write_tag(
        project,
        lambda: conditions.remove_condition_tag(project.path, condition_id, tag, labeler=labeler),
        f"condition row {condition_id!r}; confirm the condition first",
    )
