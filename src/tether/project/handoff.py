# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""Bidirectional tMAVEN hand-off + non-destructive return-leg re-import (PRD §7.4, §5.3).

This is the **headless** core of the M2 "Hand to tMAVEN" round trip (PRD §7.4,
FR-IDEALIZE); the interactive per-trace reconcile *dialog* is a thin GUI layer over
it and lands separately.

Outbound leg — [`hand_off_to_tmaven`][]
    Export the selected molecules to an SMD-HDF5 file the standalone tMAVEN GUI opens
    directly ([`tether.idealize.smd`][]). Tether's own coordinates + identities ride
    along in the superset group; the per-trace analysis windows ride along as the
    tMAVEN ``pre_list``/``post_list``; and each molecule's free-text ``category`` rides
    along as its tMAVEN integer ``classes`` entry through its condition's persisted
    integer↔category lookup ([`tether.project.conditions.ClassLookup`][]; class ``0``
    = uncategorized), so an untouched round trip carries no class diff. A stored
    category its condition's lookup does not hold is written as class ``0`` and named
    in [`HandoffManifest.unclassed`][] (ADR-0125).

Return leg — [`read_return_leg`][] (preview) + [`apply_reconcile`][] (commit)
    tMAVEN's writer has no per-molecule slot and its exporter may subset/reorder by the
    GUI selection mask (Appendix D.1), so the returning SMD's coordinates are **not
    trusted**. Each returning trace is re-resolved to its store molecule by **exact
    intensity-trace matching** of the SMD ``raw`` series against the retained store
    ([`tether.idealize.match_return_leg`][]), with the molecule id / row order as a
    hint only; unmatched returning traces are **reported, never guessed** (§5.3).

    The return leg is **non-destructive**: an imported tMAVEN model is written as a
    *new* ``/idealization/{model}`` entry (via
    [`tether.project.idealize.write_idealization_model`][]), and an edited analysis
    window or class is surfaced as a **per-trace reconcile
    diff** the caller accepts or rejects — never a silent overwrite. An accepted
    analysis-window change is written to ``/molecules.analysis_window``, which
    **re-stales** that molecule's dependent idealizations (their input-provenance hash
    was computed over the old window; §5.1, [`tether.project.idealize.stale_molecule_keys`][])
    and deletes ``/features/table`` when that table holds the molecule's row
    (``tether.project.features.invalidate_features``).
    tMAVEN's integer ``classes`` map onto Tether's free-text per-condition ``category``
    through the persisted integer↔category lookup of each molecule's condition
    ([`tether.project.conditions.read_class_lookups`][]): class ``0`` ↔ uncategorized,
    class ``k`` ↔ the condition's ``k``-th category. A class the lookup does not hold
    is surfaced as **unmapped** and never written — reported, never guessed (§7.4,
    ADR-0025, ADR-0125).
"""

from __future__ import annotations

import dataclasses
import hashlib
import os
import shutil
import stat
import tempfile
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any

import numpy as np

from tether.idealize.driver import read_model, states_from_idealized
from tether.idealize.matcher import match_return_leg
from tether.idealize.smd import read_smd, write_smd
from tether.imaging.extract import read_molecules, read_traces
from tether.io.schema import TABLE
from tether.project.conditions import UNCATEGORIZED_CLASS, ClassLookup, read_class_lookups
from tether.project.idealize import (
    IDEALIZATION_GROUP,
    MODEL_TYPE_DEFAULT,
    input_provenance_hash,
    read_idealization,
    write_idealization_model,
)
from tether.project.trace_layers import INTENSITY_QUANTITY_LAYERS

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable
    from os import PathLike

    from tether.idealize.driver import StateModel
    from tether.idealize.matcher import MatchResult
    from tether.idealize.smd import SMDData
    from tether.project.core import Project

__all__ = [
    "DEFAULT_MATCH_ATOL",
    "DEFAULT_MATCH_RTOL",
    "UNCATEGORIZED_CLASS",
    "AppliedReconcile",
    "ClassChange",
    "HandoffManifest",
    "IdealizationExists",
    "ReconcileReport",
    "ReturnLegChanged",
    "ReturnLegIncomplete",
    "TraceReconcile",
    "WindowChange",
    "apply_reconcile",
    "hand_off_to_tmaven",
    "read_return_leg",
]

#: Match tolerance defaults. The return-leg identity test is **exact** (tMAVEN
#: preserves the SMD ``raw`` byte-for-byte across a save — corrections/idealization
#: live in separate arrays), so this is an equality test with a tight float guard,
#: not a scientific tunable (hence no PRD §11.2 row); see `match_return_leg`.
DEFAULT_MATCH_ATOL = 1e-6
DEFAULT_MATCH_RTOL = 0.0

#: ``/traces`` layer keys per ``intensity_quantity`` (the canonical mapping shared
#: with idealization and analysis).
_QUANTITY_KEYS = INTENSITY_QUANTITY_LAYERS


# --------------------------------------------------------------------------- #
# Public result types
# --------------------------------------------------------------------------- #
@dataclass(frozen=True)
class HandoffManifest:
    """What [`hand_off_to_tmaven`][] exported, in SMD-row (export) order.

    ``molecule_keys[i]`` / ``molecule_ids[i]`` identify the store molecule written to
    SMD row ``i``; ``path`` is the SMD the standalone tMAVEN GUI opens. ``classes[i]``
    is the tMAVEN integer class written for that row. ``unclassed`` lists the
    ``molecule_key`` values whose stored category their condition's lookup does not
    hold (the name was removed from the list), written as class ``0``: tMAVEN has no
    way to carry them, and the return leg leaves their category alone on a returning
    class ``0``.
    """

    path: Path
    intensity_quantity: str
    molecule_keys: list[str]
    molecule_ids: list[str]
    classes: list[int] = field(default_factory=list)
    unclassed: list[str] = field(default_factory=list)

    @property
    def n_molecules(self) -> int:
        """Count of molecules exported, one per SMD row."""
        return len(self.molecule_ids)


@dataclass(frozen=True)
class WindowChange:
    """A returning analysis-window edit vs the store's current window (half-open)."""

    old: tuple[int, int]
    new: tuple[int, int]


@dataclass(frozen=True)
class ClassChange:
    """A returning tMAVEN integer class vs the store's current ``category``.

    ``proposed_category`` is the free-text value an accept would write (``""`` =
    uncategorized for ``class 0``, else the category the molecule's condition lookup
    maps the class to); it is ``None`` when the class is **unmapped** (its
    condition's lookup holds no such class) and ``applicable`` is then ``False`` —
    such a change is surfaced for the user but never committed (ADR-0125).
    """

    returned_class: int
    store_category: str
    proposed_category: str | None
    applicable: bool


@dataclass(frozen=True)
class TraceReconcile:
    """The per-trace return-leg diff for one matched molecule.

    ``returned_index`` is the row in the returning SMD; ``store_row`` the matched row
    in ``/molecules``. A ``None`` change means that facet is unchanged.
    """

    returned_index: int
    store_row: int
    molecule_key: str
    molecule_id: str
    window_change: WindowChange | None
    class_change: ClassChange | None

    @property
    def has_changes(self) -> bool:
        """True when this trace carries an analysis-window or class diff to reconcile."""
        return self.window_change is not None or self.class_change is not None


@dataclass(frozen=True)
class ReconcileReport:
    """The full return-leg preview: per-trace diffs + the unmatched report.

    This is what the GUI reconcile prompt renders. ``unmatched_returned`` lists the
    returning-SMD rows that matched no store molecule (reported, never guessed).
    ``model_name`` is the ``/idealization`` entry an [`apply_reconcile`][] with
    ``import_idealization=True`` would write.

    ``smd_digest`` and ``model_digest`` fingerprint what was read from the returning SMD
    and from the model file (``None`` without one). An [`apply_reconcile`][] given this
    report as ``previewed`` compares them with its own read, so a file rewritten in
    between is refused rather than applied (#1775).
    """

    matched: list[TraceReconcile]
    unmatched_returned: list[int]
    intensity_quantity: str
    smd_path: Path
    model_path: Path | None
    model_name: str
    imported_model_type: str | None
    imported_nstates: int | None
    smd_digest: str = ""
    model_digest: str | None = None

    @property
    def n_matched(self) -> int:
        """Count of returning traces re-resolved to a store molecule."""
        return len(self.matched)

    @property
    def n_unmatched(self) -> int:
        """Count of returning-SMD rows that matched no store molecule."""
        return len(self.unmatched_returned)

    @property
    def all_matched(self) -> bool:
        """True when every returning-SMD row resolved to a store molecule."""
        return not self.unmatched_returned

    @property
    def has_idealization(self) -> bool:
        """True when a tMAVEN model file accompanies this return leg."""
        return self.model_path is not None

    @property
    def window_changes(self) -> list[TraceReconcile]:
        """The matched traces whose returned analysis window differs from the store's."""
        return [t for t in self.matched if t.window_change is not None]

    @property
    def class_changes(self) -> list[TraceReconcile]:
        """The matched traces carrying a class diff, applicable or unmapped."""
        return [t for t in self.matched if t.class_change is not None]


@dataclass(frozen=True)
class AppliedReconcile:
    """What [`apply_reconcile`][] committed. Molecule identities are ``molecule_id``.

    ``classes_deferred`` are accepted class changes whose class the molecule's
    condition lookup does not hold (unmapped) and were **not** written.
    ``classes_stale`` are accepted class changes that were **not** written because
    the category they would write now differs from the one the ``previewed`` report
    showed (the condition's category list changed in between); preview again and
    accept again to write them. It is always empty when no ``previewed`` report is
    passed. ``stale_after`` are the
    ``molecule_key`` values whose dependent idealizations are now stale because their
    analysis window changed (§5.1). ``import_unfit_dropped`` are the ``molecule_key``
    values that matched by intensity but were **excluded from the tMAVEN fit** (outside
    the model's ``ran`` mask), so they were reported and left out of the imported model
    rather than written as an all-NaN idealization.

    ``idealization_kept`` names a model that the project already held under the name,
    identical to the one this call would import, so it was kept and not written again;
    ``idealization_written`` is then ``None``. A retry of an apply whose edit write
    failed after its model landed reads so ([`ReturnLegIncomplete`][], #1776).
    """

    windows_applied: list[str] = field(default_factory=list)
    classes_applied: list[str] = field(default_factory=list)
    classes_deferred: list[str] = field(default_factory=list)
    classes_stale: list[str] = field(default_factory=list)
    idealization_written: str | None = None
    stale_after: list[str] = field(default_factory=list)
    import_unfit_dropped: list[str] = field(default_factory=list)
    idealization_kept: str | None = None


class ReturnLegChanged(ValueError):
    """The return leg reads otherwise at the apply than in the preview it was bound to.

    Raised by [`apply_reconcile`][] given ``previewed`` when the returning SMD or the model
    file was rewritten after that preview, or when an accepted window change now reads
    otherwise. Nothing is written; preview the return leg again (#1775).
    """


class IdealizationExists(FileExistsError):
    """The project holds another model under the name that an import would write.

    Raised by [`apply_reconcile`][] without ``overwrite``, before anything is written.
    A model identical to the one the import would write is kept instead (#1776).
    """


class ReturnLegIncomplete(RuntimeError):
    """The model is in the project, but the window and class edits were not written.

    Raised by [`apply_reconcile`][] when the edit write after the model import is refused
    (another writer took the lock over) or fails. ``applied`` is what the project holds
    from this apply: its ``idealization_written`` (or ``idealization_kept``) names the
    model, and its window and class lists name the accepted changes that the project
    reads as written after the failure (HDF5 has no transaction, so a write that fails
    can still have changed rows). ``edits_read`` is ``False`` when the project could not
    be read back, and those lists are then empty. The refusal or failure is chained as
    ``__cause__``. Running the same apply again keeps that model, since it is identical,
    and writes the changes that are still to write (#1776).
    """

    def __init__(
        self, applied: AppliedReconcile, cause: BaseException, *, edits_read: bool = True
    ) -> None:
        name = applied.idealization_written or applied.idealization_kept
        n_windows, n_classes = len(applied.windows_applied), len(applied.classes_applied)
        if not edits_read:
            landed = (
                "but the accepted window and class changes failed, and the project could "
                "not be read back to see which were written"
            )
        elif n_windows or n_classes:
            landed = (
                f"and {n_windows} window(s) and {n_classes} class(es) of the accepted "
                "changes read as written, but not the rest"
            )
        else:
            landed = "but the accepted window and class changes were not written"
        super().__init__(
            f"the idealization {name!r} is in the project, {landed}: {cause}; apply the "
            "same return leg again to write the rest (the model is kept, not imported twice)"
        )
        self.applied = applied
        self.edits_read = edits_read


# --------------------------------------------------------------------------- #
# Internal helpers
# --------------------------------------------------------------------------- #
def _digest_into(update: Callable[[bytes], object], value: object) -> None:
    """Feed ``value`` (arrays, dataclasses, mappings, sequences, scalars) to ``update``."""
    if isinstance(value, np.ndarray):
        update(f"a{value.dtype.str}{value.shape}".encode())
        if value.dtype.hasobject:
            update(repr(value.tolist()).encode())
        else:
            update(np.ascontiguousarray(value).tobytes())
    elif dataclasses.is_dataclass(value) and not isinstance(value, type):
        update(f"d{type(value).__name__}".encode())
        for f in dataclasses.fields(value):
            update(f.name.encode())
            _digest_into(update, getattr(value, f.name))
    elif isinstance(value, dict):
        update(f"m{len(value)}".encode())
        for key in sorted(value, key=repr):
            update(repr(key).encode())
            _digest_into(update, value[key])
    elif isinstance(value, (list, tuple)):
        update(f"s{len(value)}".encode())
        for item in value:
            _digest_into(update, item)
    else:
        update(f"v{value!r}".encode())


def _digest(value: object) -> str:
    """The SHA-256 of what was read from a file (an SMD or a model), as hex."""
    h = hashlib.sha256()
    _digest_into(h.update, value)
    return h.hexdigest()


def _to_str(value: object) -> str:
    return value.decode() if isinstance(value, bytes) else str(value)


def _resolve_quantity(quantity: str) -> tuple[str, str]:
    try:
        return _QUANTITY_KEYS[quantity]
    except KeyError:
        raise ValueError(
            f"intensity_quantity must be one of {sorted(_QUANTITY_KEYS)}, got {quantity!r}"
        ) from None


def _project_path(project: Project | str | PathLike[str]) -> Path:
    from tether.project.core import Project as _Project

    return project.path if isinstance(project, _Project) else Path(project)


def _same_file(left: Path, right: Path) -> bool:
    """Return whether two paths identify one file, including links and path aliases."""
    try:
        return left.samefile(right)
    except OSError:
        # ``right`` commonly does not exist yet. Resolve parent symlinks and apply
        # platform case-folding so a differently-spelled path to ``left`` still
        # fails closed before write_smd can modify the canonical project.
        return os.path.normcase(str(left.resolve(strict=False))) == os.path.normcase(
            str(right.resolve(strict=False))
        )


def _store_window(molecules: np.ndarray, row: int) -> tuple[int, int]:
    """The molecule's current analysis window, falling back to its native extent."""
    aw = molecules["analysis_window"][row]
    lo, hi = int(aw[0]), int(aw[1])
    if hi <= lo:  # window never set -> the native frame_range
        fr = molecules["frame_range"][row]
        lo, hi = int(fr[0]), int(fr[1])
    return lo, hi


def _store_raw(project_path: Path, intensity_quantity: str) -> tuple[np.ndarray, np.ndarray]:
    """The store's ``(N, T)`` donor / acceptor arrays for the given quantity."""
    donor_key, acceptor_key = _resolve_quantity(intensity_quantity)
    traces = read_traces(project_path)
    for key in (donor_key, acceptor_key):
        if key not in traces:
            raise ValueError(
                f"{project_path.name}/traces has no {key!r} layer "
                f"(intensity_quantity={intensity_quantity!r})"
            )
    return (
        np.asarray(traces[donor_key], dtype="float64"),
        np.asarray(traces[acceptor_key], dtype="float64"),
    )


def _class_change(
    returned_class: int, store_category: str, lookup: ClassLookup
) -> ClassChange | None:
    """Diff a returning integer class against the store's free-text ``category``.

    The returning class resolves through the molecule's condition ``lookup``
    (ADR-0125). A class the lookup holds is applicable when it names a different
    category; one it does not hold is surfaced as unmapped (``applicable=False``,
    ``proposed_category=None``) and never guessed. A returning class ``0`` against a
    stored category the lookup cannot express is **no change**: the outbound leg
    wrote such a molecule as class ``0`` itself (see [`HandoffManifest.unclassed`][]),
    so the ``0`` coming back carries no edit, and proposing a clear would be a diff
    Tether's own encoding invented.
    """
    rc = int(returned_class)
    proposed = lookup.category_of(rc)
    if proposed is None:
        return ClassChange(rc, store_category, proposed_category=None, applicable=False)
    if proposed == store_category:
        return None
    if rc == UNCATEGORIZED_CLASS and lookup.class_of(store_category) is None:
        return None
    return ClassChange(rc, store_category, proposed_category=proposed, applicable=True)


def _condition_ids(molecules: np.ndarray) -> list[str]:
    """Each store row's ``condition_id`` (``""`` when the field is absent)."""
    if molecules.dtype.names is None or "condition_id" not in molecules.dtype.names:
        return [""] * molecules.shape[0]
    return [_to_str(c) for c in molecules["condition_id"]]


def _selection_rows(molecules: np.ndarray, molecule_keys: list[str] | None) -> list[int]:
    """Store rows to hand off (``None`` = all extracted; duplicate keys take every row)."""
    keys = [_to_str(k) for k in molecules["molecule_key"]]
    if molecule_keys is None:
        return list(range(len(keys)))
    wanted = list(dict.fromkeys(molecule_keys))
    by_key: dict[str, list[int]] = {}
    for i, k in enumerate(keys):
        by_key.setdefault(k, []).append(i)
    missing = [k for k in wanted if k not in by_key]
    if missing:
        raise KeyError(f"no molecule with molecule_key(s) {missing} in the store")
    rows: list[int] = []
    for k in wanted:
        rows.extend(by_key[k])
    return rows


@dataclass
class _ReconcileState:
    """The full return-leg resolution: the public report plus the arrays apply needs."""

    report: ReconcileReport
    smd: SMDData
    match: MatchResult
    molecules: np.ndarray
    donor_all: np.ndarray
    acceptor_all: np.ndarray
    model: StateModel | None = None


# --------------------------------------------------------------------------- #
def _is_project(path: Path) -> bool:
    """Tell whether ``path`` is an HDF5 file that carries the ``.tether`` format marker."""
    import h5py

    from tether.io.schema import FORMAT_TAG

    try:
        with h5py.File(path, "r") as store:
            marker = store.attrs.get("format")
    except OSError:
        return False
    if isinstance(marker, bytes):
        marker = marker.decode("utf-8", "replace")
    return marker == FORMAT_TAG


def _not_a_project(path: Path, shown: Path) -> None:
    if _is_project(path):
        raise ValueError(f"{shown} is a .tether project; name an SMD file to write")


def _identity(st: os.stat_result) -> tuple[object, int, int]:
    """The fields that tell one file, and one version of it, from another.

    The file part is the canonical identity of ``tether.project.lock`` (ADR-0112), the
    one place Tether builds it; on a file system with no inode numbers it is ``None``,
    and only the size and modification time are compared.
    """
    from tether.project.lock import _stat_identity  # noqa: PLC2701

    return (_stat_identity(st), st.st_size, st.st_mtime_ns)


def _output_state(out: Path) -> os.stat_result | None:
    """Return what is at ``out`` without following a link; ``None`` when nothing is.

    A symbolic link, or anything that is not a regular file, is refused: the hand-off
    writes the SMD file itself and never through a link into another file (#1774).
    """
    try:
        st = os.lstat(out)
    except FileNotFoundError:
        return None
    if stat.S_ISLNK(st.st_mode):
        raise ValueError(f"{out} is a symbolic link; name the SMD file itself")
    if not stat.S_ISREG(st.st_mode):
        raise ValueError(f"{out} is not a file; name the SMD file to write")
    return st


def _changed(out: Path) -> FileExistsError:
    return FileExistsError(
        f"{out} changed while the hand-off was written; it was left as it was. Hand off again"
    )


def _copy_unchanged(out: Path, before: os.stat_result, copy: Path) -> None:
    """Copy the file at ``out`` to ``copy``, refusing if it is not the file ``before`` saw."""
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_BINARY", 0)
    try:
        fd = os.open(out, flags)
    except OSError as exc:
        try:
            now = os.lstat(out)
        except FileNotFoundError:
            raise _changed(out) from exc
        if _identity(now) != _identity(before) or stat.S_ISLNK(now.st_mode):
            raise _changed(out) from exc
        raise
    with os.fdopen(fd, "rb") as src:
        opened = os.fstat(src.fileno())
        if os.name == "nt":
            # Windows may report the file id of an open file differently from lstat's,
            # so compare what both report alike, and read the name again.
            same = (opened.st_size, opened.st_mtime_ns) == (before.st_size, before.st_mtime_ns)
            same = same and _identity(os.lstat(out)) == _identity(before)
        else:
            same = _identity(opened) == _identity(before)
        if not same:
            raise _changed(out)
        with copy.open("xb") as dst:
            shutil.copyfileobj(src, dst)


def _publish_new(written: Path, out: Path) -> None:
    """Give ``written`` the name ``out``, refusing if anything is at ``out`` by then.

    A hard link is created only where the name is free, and never follows a link at
    ``out``. Where the file system has no hard links, ``_copy_to_new`` creates ``out``
    exclusively instead.
    """
    try:
        os.link(written, out)
    except FileExistsError as exc:
        raise _appeared(out) from exc
    except OSError:
        _copy_to_new(written, out)


def _names(out: Path, created: os.stat_result | None) -> bool | None:
    """Tell whether ``out`` still names the file ``created``; ``None`` when it cannot be told.

    Windows reports the file id of an open file differently from lstat's, and does not
    let another process rename or delete a file this one holds open, so there the answer
    is ``None``.
    """
    if created is None or os.name == "nt":
        return None
    try:
        now = os.lstat(out)
    except FileNotFoundError:
        return False
    mine, there = _identity(created)[0], _identity(now)[0]
    if mine is None or there is None:
        return None
    return mine == there


def _copy_to_new(written: Path, out: Path) -> None:
    """Create ``out`` exclusively and copy ``written`` into it (no hard links here).

    The exclusive create does not open a file that was there. If the name stops holding
    the created file during the copy, the copy is refused. A failed copy empties the
    created file through its own handle and leaves the name alone, since a name checked
    before an unlink may hold another writer's file by the time of the unlink (#1774).
    """
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0)
    try:
        fd = os.open(out, flags, 0o666)
    except FileExistsError as exc:
        raise _appeared(out) from exc
    dst = os.fdopen(fd, "wb", buffering=0)  # unbuffered, so emptying it leaves nothing
    try:
        created = os.fstat(fd)
        with written.open("rb") as src:
            shutil.copyfileobj(src, dst)
        if _names(out, created) is False:
            raise _changed(out)
    except FileExistsError:
        os.ftruncate(fd, 0)
        raise
    except Exception as exc:
        try:
            os.ftruncate(fd, 0)
        except OSError:
            emptied = "could not be emptied"
        else:
            emptied = "was emptied"
        raise OSError(
            f"{out} could not be written: {exc}. The file this hand-off created there "
            f"{emptied}, and no other file was removed"
        ) from exc
    finally:
        dst.close()


def _appeared(out: Path) -> FileExistsError:
    return FileExistsError(
        f"{out} appeared while the hand-off was written; it was left as it was. "
        "Name another file, or hand off again to replace it"
    )


def _keep_mode(written: Path, before: os.stat_result, out: Path) -> None:
    """Give ``written`` the permission bits of the file at ``out`` that it replaces (#1803).

    The copy is created under the process umask, so without this a replaced ``0660``
    export would come back ``0644`` under umask ``022``. The bits are set after ``write``,
    so a read-only file is still edited in its copy. Windows keeps only a read-only flag
    there, and the copy is left as before. A copy that cannot take the bits is refused.
    """
    if os.name == "nt":
        return
    try:
        os.chmod(written, stat.S_IMODE(before.st_mode))
    except OSError as exc:
        raise OSError(
            f"{out} could not keep its permissions in the hand-off ({exc}); it was left as it was"
        ) from exc


_WORKDIR_NAME_CHARS = 32
"""How many characters of the output's name the temporary folder's name keeps (#1804)."""


def _workdir_prefix(out: Path) -> str:
    """The temporary folder's name prefix: a dot and the start of ``out``'s name.

    The prefix keeps at most ``_WORKDIR_NAME_CHARS`` characters of the name, so the
    folder's name stays within the 255-byte limit of one path component whatever the
    length of the output's name. With ``mkdtemp``'s 8 random characters and the
    ``.tmp`` suffix, it is at most 142 bytes in UTF-8 and 78 units in UTF-16.
    """
    return f".{out.name[:_WORKDIR_NAME_CHARS]}."


def _write_beside(out: Path, before: os.stat_result | None, write: Callable[[Path], None]) -> None:
    """Run ``write`` on a file beside ``out``, then publish it under the name ``out``.

    ``before`` is what was at ``out`` when the hand-off started. With nothing there, the
    written file takes the name only while it is still free. With a file there, ``write``
    edits a copy of it, and the name is checked again right before the copy replaces the
    file: a different or changed file there is refused, and the copy takes the file's
    permission bits (#1803). The rename swaps the name and does not write into the file
    that held it, so a file put there in the instant between the check and the rename
    loses the name but keeps its bytes (#1774).
    """
    workdir = Path(tempfile.mkdtemp(prefix=_workdir_prefix(out), suffix=".tmp", dir=out.parent))
    try:
        written = workdir / out.name
        if before is not None:
            _copy_unchanged(out, before, written)
            _not_a_project(written, out)
        write(written)
        if before is None:
            _publish_new(written, out)
            return
        _keep_mode(written, before, out)
        try:
            now = os.lstat(out)
        except FileNotFoundError as exc:
            raise _changed(out) from exc
        if _identity(now) != _identity(before) or stat.S_ISLNK(now.st_mode):
            raise _changed(out)
        os.replace(written, out)
    finally:
        shutil.rmtree(workdir, ignore_errors=True)


# Outbound leg
# --------------------------------------------------------------------------- #
def hand_off_to_tmaven(
    project: Project | str | PathLike[str],
    molecule_keys: list[str] | None = None,
    *,
    out_path: str | PathLike[str],
    intensity_quantity: str = "corrected",
    overwrite: bool = True,
) -> HandoffManifest:
    """Export selected molecules to an SMD the standalone tMAVEN GUI opens directly.

    The SMD is written under a temporary name in the folder of ``out_path`` and then
    takes that name (#1774). With nothing at ``out_path`` when the hand-off starts, it
    takes the name only while the name is still free. With a file there, a copy of that
    file is edited, and the name is checked again right before the copy replaces it. A
    file that appeared, or a different or changed file, raises `FileExistsError`, which
    names the path, and what is there is left as it was. A symbolic link at ``out_path``,
    or a ``.tether`` project, is refused with `ValueError`.

    Parameters
    ----------
    project:
        A [`Project`][tether.project.core.Project] or a path to a ``.tether`` store.
    molecule_keys:
        Molecules to export. ``None`` = every extracted molecule in store order; a list
        is exported in the **requested key order**, with a duplicate ``molecule_key``
        (§7.10) expanding to each matching store row (those in store order).
    out_path:
        Destination ``.hdf5`` SMD path.
    intensity_quantity:
        Which ``/traces`` layer feeds the SMD ``raw`` (``"corrected"`` default —
        background-subtracted, the apparent-E input — or ``"raw"``). The **same**
        quantity must be passed to the return leg for the intensity match to hold.
    overwrite:
        Replace the SMD's ``dataset`` group if the file already holds one.

    Returns
    -------
    HandoffManifest
        The written path + the exported molecules' identities in SMD-row order.
    """
    path = _project_path(project)
    out = Path(out_path)
    if _same_file(path, out):
        raise ValueError("hand-off destination must not be the source .tether project")
    before = _output_state(out)
    if before is not None:
        _not_a_project(out, out)
    molecules = read_molecules(path)
    if molecules.shape[0] == 0:
        raise ValueError(f"{path.name} has no extracted molecules to hand off")
    donor_all, acceptor_all = _store_raw(path, intensity_quantity)

    rows = _selection_rows(molecules, molecule_keys)
    if not rows:
        raise ValueError("no molecules selected to hand off")

    raw = np.stack([donor_all[rows], acceptor_all[rows]], axis=-1)  # (n_sel, T, 2)
    pre = np.empty(len(rows), dtype="int64")
    post = np.empty(len(rows), dtype="int64")
    for j, i in enumerate(rows):
        pre[j], post[j] = _store_window(molecules, i)

    sel_keys = [_to_str(molecules["molecule_key"][i]) for i in rows]
    sel_ids = [_to_str(molecules["molecule_id"][i]) for i in rows]
    cond_ids = _condition_ids(molecules)
    lookups = read_class_lookups(path, [cond_ids[i] for i in rows])
    classes = np.empty(len(rows), dtype="int64")
    unclassed: list[str] = []
    for j, i in enumerate(rows):
        cls = lookups[cond_ids[i]].class_of(_to_str(molecules["category"][i]))
        if cls is None:
            unclassed.append(sel_keys[j])
            cls = UNCATEGORIZED_CLASS
        classes[j] = cls
    donor_xy = np.stack([molecules["donor_xy"][i] for i in rows]).astype("float64")
    acceptor_xy = np.stack([molecules["acceptor_xy"][i] for i in rows]).astype("float64")

    def write(target: Path) -> None:
        write_smd(
            target,
            raw,
            source_names=[path.name],
            # Each molecule's category rides along as its tMAVEN class through its
            # condition's lookup, and the per-trace analysis windows ride along, so the
            # GUI opens with both set (§7.4, ADR-0125).
            classes=classes,
            pre_list=pre,
            post_list=post,
            donor_xy=donor_xy,
            acceptor_xy=acceptor_xy,
            molecule_keys=sel_keys,
            molecule_ids=sel_ids,
            overwrite=overwrite,
        )

    _write_beside(out, before, write)
    return HandoffManifest(
        path=out,
        intensity_quantity=intensity_quantity,
        molecule_keys=sel_keys,
        molecule_ids=sel_ids,
        classes=classes.tolist(),
        unclassed=unclassed,
    )


# --------------------------------------------------------------------------- #
# Return leg — resolution
# --------------------------------------------------------------------------- #
def _reconcile(
    project: Project | str | PathLike[str],
    smd_path: str | PathLike[str],
    *,
    model_path: str | PathLike[str] | None,
    intensity_quantity: str,
    model_name: str | None,
    atol: float,
    rtol: float,
) -> _ReconcileState:
    """Read the returning SMD, intensity-match it to the store, and build the diff."""
    path = _project_path(project)
    smd = read_smd(smd_path)
    molecules = read_molecules(path)
    donor_all, acceptor_all = _store_raw(path, intensity_quantity)
    store_raw = np.stack([donor_all, acceptor_all], axis=-1)  # (N, T, 2)

    # molecule-id / row order is a hint only; intensity identity decides (§5.3).
    id_hint = None
    if smd.molecule_ids is not None:
        row_by_id = {_to_str(mid): i for i, mid in enumerate(molecules["molecule_id"])}
        id_hint = np.array([row_by_id.get(mid, -1) for mid in smd.molecule_ids], dtype="int64")

    match = match_return_leg(smd.raw, store_raw, atol=atol, rtol=rtol, id_hint=id_hint)

    categories = [_to_str(c) for c in molecules["category"]]
    cond_ids = _condition_ids(molecules)
    lookups = (
        read_class_lookups(path, [cond_ids[s] for _, s in match.matched])
        if smd.classes is not None
        else {}
    )
    matched: list[TraceReconcile] = []
    for i, s in match.matched:
        window_change = None
        if smd.pre_list is not None and smd.post_list is not None:
            old_win = _store_window(molecules, s)
            # Normalize the returned window through the same hi<=lo -> frame_range
            # fallback the hash/apply use, so a degenerate returned window is treated as
            # the effective store window (no spurious change, no no-op degenerate write).
            new_win = _returning_window(smd, i, molecules, s)
            if new_win != old_win:
                window_change = WindowChange(old=old_win, new=new_win)
        class_change = None
        if smd.classes is not None:
            class_change = _class_change(int(smd.classes[i]), categories[s], lookups[cond_ids[s]])
        matched.append(
            TraceReconcile(
                returned_index=int(i),
                store_row=int(s),
                molecule_key=_to_str(molecules["molecule_key"][s]),
                molecule_id=_to_str(molecules["molecule_id"][s]),
                window_change=window_change,
                class_change=class_change,
            )
        )

    model = None if model_path is None else read_model(model_path)
    resolved_name, model_type, nstates = _resolve_import_model(model, model_name)
    report = ReconcileReport(
        matched=matched,
        unmatched_returned=list(match.unmatched),
        intensity_quantity=intensity_quantity,
        smd_path=Path(smd_path),
        model_path=None if model_path is None else Path(model_path),
        model_name=resolved_name,
        imported_model_type=model_type,
        imported_nstates=nstates,
        smd_digest=_digest(smd),
        model_digest=None if model is None else _digest(model),
    )
    return _ReconcileState(
        report=report,
        smd=smd,
        match=match,
        molecules=molecules,
        donor_all=donor_all,
        acceptor_all=acceptor_all,
        model=model,
    )


def _resolve_import_model(
    model: StateModel | None, model_name: str | None
) -> tuple[str, str | None, int | None]:
    """The ``/idealization`` name + summary an import of ``model`` would carry."""
    if model is None:
        # No model to import; a name is only meaningful for an idealization write.
        return (model_name or "tmaven-import"), None, None
    name = model_name or "tmaven-import"
    return name, (model.model_type or MODEL_TYPE_DEFAULT), int(model.nstates)


def read_return_leg(
    project: Project | str | PathLike[str],
    smd_path: str | PathLike[str],
    *,
    model_path: str | PathLike[str] | None = None,
    intensity_quantity: str = "corrected",
    model_name: str | None = None,
    atol: float = DEFAULT_MATCH_ATOL,
    rtol: float = DEFAULT_MATCH_RTOL,
) -> ReconcileReport:
    """Preview the return leg: intensity-match + per-trace reconcile diff + unmatched.

    Read-only — computes what [`apply_reconcile`][] *would* change so the GUI can
    render the per-trace reconcile prompt. ``intensity_quantity`` must match the
    outbound [`hand_off_to_tmaven`][]. When ``model_path`` is given the report notes
    the model type / state count an ``import_idealization`` apply would write.
    """
    return _reconcile(
        project,
        smd_path,
        model_path=model_path,
        intensity_quantity=intensity_quantity,
        model_name=model_name,
        atol=atol,
        rtol=rtol,
    ).report


# --------------------------------------------------------------------------- #
# Return leg — commit
# --------------------------------------------------------------------------- #
def _accepted(spec: bool | Iterable[str], candidates: set[str]) -> set[str]:
    """Resolve an accept spec (``True`` = all candidates; an iterable = its members)."""
    if spec is True:
        return set(candidates)
    if not spec:
        return set()
    return set(spec) & candidates


def apply_reconcile(
    project: Project | str | PathLike[str],
    smd_path: str | PathLike[str],
    *,
    model_path: str | PathLike[str] | None = None,
    intensity_quantity: str = "corrected",
    model_name: str | None = None,
    accept_windows: bool | Iterable[str] = False,
    accept_classes: bool | Iterable[str] = False,
    import_idealization: bool = False,
    overwrite: bool = False,
    atol: float = DEFAULT_MATCH_ATOL,
    rtol: float = DEFAULT_MATCH_RTOL,
    writer_guard: Callable[[], object] | None = None,
    previewed: ReconcileReport | None = None,
) -> AppliedReconcile:
    """Commit accepted return-leg changes (non-destructive).

    Re-resolves the match (deterministic; the intensity identity does not depend on
    windows/classes). The match and the returned windows and classes are what a prior
    [`read_return_leg`][] read, but a **category** is resolved through each
    condition's class lookup as it reads *now*: if the category list was reordered or
    edited after the preview, the same returned class can name another category.

    Pass that preview as ``previewed`` to bind the class leg to it. An accepted class
    change is then written only when the category it would write is the one
    ``previewed`` showed for that molecule as an applicable change; any other is not
    written and is reported in ``AppliedReconcile.classes_stale`` (#1290). With an
    unchanged lookup every accepted change still writes. Without ``previewed`` the
    commit writes what the lookup resolves at apply time, with no such check.

    ``previewed`` also binds the files and the windows to that preview (#1775). The
    project lock does not cover the returning SMD or the model file, so either can be
    rewritten after the preview. When what this call reads from either differs from
    what ``previewed`` read, or when an accepted window change differs from the one
    ``previewed`` showed (it changed, vanished, or was not shown), [`ReturnLegChanged`][]
    is raised, naming what changed, and nothing is written. The model is read once per
    call, so the model imported is the model compared.
    Then, in order:

    1. If ``import_idealization`` and ``model_path`` is given, write the tMAVEN model
       as a **new** ``/idealization/{model_name}`` (matched rows remapped to store
       molecules; unmatched dropped and reported). Refuses to clobber an existing
       model unless ``overwrite=True``; a model the project already holds under the
       name, identical to the one this call would write, is kept and reported in
       ``AppliedReconcile.idealization_kept`` (#1776).
    2. Apply accepted analysis-window edits to ``/molecules.analysis_window`` — which
       re-stales those molecules' dependent idealizations (§5.1).
    3. Apply accepted class changes through each molecule's condition lookup:
       ``class 0`` → clear ``category`` to uncategorized, ``class k`` → the
       condition's ``k``-th category; a class the lookup does not hold is recorded as
       deferred and not written (ADR-0125); with ``previewed``, a change whose
       category differs from the previewed one is reported stale and not written.

    ``accept_windows`` / ``accept_classes`` are ``True`` (accept every applicable
    change) or an iterable of ``molecule_id`` to accept.

    The model and the edits are two writes. When the edit write is refused or fails
    after the model is in the project, [`ReturnLegIncomplete`][] is raised: it names the
    model, and the refusal or failure is its ``__cause__``. The same call again then
    keeps the model, since it is identical, and writes the edits (#1776). When no model
    is in the project, the refusal or failure is raised as it is.

    ``writer_guard`` is re-invoked at each point of persistence, immediately before
    `_import_model` and again before `_commit_store_edits`. A caller's
    entry check is not sufficient on its own: ``_reconcile`` re-resolves the match and
    reads the returned model, which is unbounded work, and a foreign writer can steal
    the lock during it. Re-checking here binds each canonical write to ownership that
    is still valid *at that write*, mirroring the retained-session guard threaded
    through `tether.project.idealize.idealize`.
    """
    path = _project_path(project)
    # Materialize an iterable accept-spec once: ``accept_classes`` is consumed by two
    # passes (``_accepted`` + ``_deferred_class_ids``), so a single-use generator must
    # not be exhausted by the first — likewise ``accept_windows`` for symmetry.
    if not isinstance(accept_windows, bool):
        accept_windows = tuple(accept_windows)
    if not isinstance(accept_classes, bool):
        accept_classes = tuple(accept_classes)
    state = _reconcile(
        project,
        smd_path,
        model_path=model_path,
        intensity_quantity=intensity_quantity,
        model_name=model_name,
        atol=atol,
        rtol=rtol,
    )
    report = state.report
    if previewed is not None:
        _refuse_changed(report, previewed, accept_windows)

    window_candidates = {t.molecule_id for t in report.window_changes}
    class_candidates = {t.molecule_id for t in report.class_changes if t.class_change.applicable}
    accept_win_ids = _accepted(accept_windows, window_candidates)
    accept_cls_ids = _accepted(accept_classes, class_candidates)
    stale_ids = _stale_class_ids(report, previewed, accept_cls_ids)
    accept_cls_ids -= stale_ids
    # An unmapped class accepted by the caller is surfaced as deferred, never written.
    deferred_ids = _deferred_class_ids(report, accept_classes)

    written = None
    kept = None
    unfit_dropped: list[str] = []
    if writer_guard is not None:
        writer_guard()
    if import_idealization and model_path is not None:
        name, unfit_dropped, already = _import_model(
            path,
            state=state,
            model_path=Path(model_path),
            model_name=report.model_name,
            intensity_quantity=intensity_quantity,
            overwrite=overwrite,
            write_guard=writer_guard,
        )
        if already:
            kept = name
        else:
            written = name

    try:
        if writer_guard is not None:
            # Re-checked separately from the pre-import guard: `_import_model` reads and
            # remaps the returned model, so ownership can lapse between the two writes.
            writer_guard()
        windows_applied, classes_applied, stale_after = _commit_store_edits(
            path,
            report=report,
            accept_win_ids=accept_win_ids,
            accept_cls_ids=accept_cls_ids,
            writer_guard=writer_guard,
        )
    except Exception as exc:
        if written is None and kept is None:
            raise
        # The model stays in the project: say so, and what of the edits now reads as
        # written, rather than leave a retry to be refused for the name it took (#1776).
        edits = _landed_edits(path, report, accept_win_ids, accept_cls_ids)
        windows_landed, classes_landed, stale_landed = edits or ([], [], [])
        landed = AppliedReconcile(
            windows_applied=windows_landed,
            classes_applied=classes_landed,
            classes_deferred=deferred_ids,
            classes_stale=sorted(stale_ids),
            idealization_written=written,
            stale_after=stale_landed,
            import_unfit_dropped=unfit_dropped,
            idealization_kept=kept,
        )
        raise ReturnLegIncomplete(landed, exc, edits_read=edits is not None) from exc
    return AppliedReconcile(
        windows_applied=windows_applied,
        classes_applied=classes_applied,
        classes_deferred=deferred_ids,
        classes_stale=sorted(stale_ids),
        idealization_written=written,
        stale_after=stale_after,
        import_unfit_dropped=unfit_dropped,
        idealization_kept=kept,
    )


def _landed_edits(
    path: Path, report: ReconcileReport, accept_win_ids: set[str], accept_cls_ids: set[str]
) -> tuple[list[str], list[str], list[str]] | None:
    """The accepted edits that ``/molecules`` reads as written, or ``None`` if unreadable.

    Read after an edit write failed: HDF5 has no transaction, so a write that raised can
    still have changed rows. Returns ``(windows, classes, stale_after keys)``.
    """
    try:
        molecules = read_molecules(path)
    except Exception:  # noqa: BLE001 - reported as unreadable, the write's own error stands
        return None
    by_id = {t.molecule_id: t for t in report.matched}
    windows: list[str] = []
    stale: list[str] = []
    for mid in sorted(accept_win_ids):
        trace = by_id[mid]
        stored = tuple(int(x) for x in molecules["analysis_window"][trace.store_row])
        if trace.window_change is not None and stored == tuple(trace.window_change.new):
            windows.append(mid)
            stale.append(trace.molecule_key)
    classes = [
        mid
        for mid in sorted(accept_cls_ids)
        if (change := by_id[mid].class_change) is not None
        and _to_str(molecules["category"][by_id[mid].store_row]) == change.proposed_category
    ]
    return windows, classes, stale


def _refuse_changed(
    report: ReconcileReport, previewed: ReconcileReport, accept_windows: bool | Iterable[str]
) -> None:
    """Raise [`ReturnLegChanged`][] when ``report`` does not read as ``previewed`` did."""
    if report.smd_digest != previewed.smd_digest:
        raise ReturnLegChanged(
            f"the return leg {report.smd_path.name} changed after the preview; "
            "preview it again before applying"
        )
    if report.model_digest != previewed.model_digest:
        name = (report.model_path or previewed.model_path or Path("model")).name
        raise ReturnLegChanged(
            f"the model {name} changed after the preview; preview it again before applying"
        )
    shown = {t.molecule_id: t.window_change for t in previewed.window_changes}
    now = {t.molecule_id: t.window_change for t in report.window_changes}
    accepted = (shown.keys() | now.keys()) if accept_windows is True else set(accept_windows or ())
    differ = sorted(mid for mid in accepted if shown.get(mid) != now.get(mid))
    if differ:
        raise ReturnLegChanged(
            f"the window change of {', '.join(differ)} differs from the preview; "
            "preview the return leg again before applying"
        )


def _stale_class_ids(
    report: ReconcileReport, previewed: ReconcileReport | None, accepted: set[str]
) -> set[str]:
    """Accepted molecule_ids whose category now differs from what ``previewed`` showed.

    A molecule the preview did not show as an applicable class change (none at all,
    or an unmapped one) is stale too: its category was never shown to the caller.
    """
    if previewed is None:
        return set()
    shown = {
        t.molecule_id: t.class_change.proposed_category
        for t in previewed.class_changes
        if t.class_change is not None and t.class_change.applicable
    }
    return {
        t.molecule_id
        for t in report.class_changes
        if t.molecule_id in accepted
        and t.class_change is not None
        and (t.molecule_id not in shown or shown[t.molecule_id] != t.class_change.proposed_category)
    }


def _deferred_class_ids(report: ReconcileReport, accept_classes: bool | Iterable[str]) -> list[str]:
    """molecule_ids the caller accepted whose returning class is unmapped."""
    deferred = {
        t.molecule_id
        for t in report.class_changes
        if t.class_change is not None and not t.class_change.applicable
    }
    if accept_classes is True:
        return sorted(deferred)
    if not accept_classes:
        return []
    return sorted(set(accept_classes) & deferred)


def _import_model(
    path: Path,
    *,
    state: _ReconcileState,
    model_path: Path,
    model_name: str,
    intensity_quantity: str,
    overwrite: bool,
    write_guard: Callable[[], object] | None = None,
) -> tuple[str, list[str], bool]:
    """Write a matched tMAVEN model as a new non-destructive ``/idealization`` entry.

    Only rows the model **actually fit** are imported. tMAVEN's exported ``idealized``
    is full length with **NaN rows for traces excluded from the fit**, and ``ran``
    records the SMD indices that were fit (driver.py). A matched returning trace that is
    outside ``ran`` **or** whose idealized row carries no state path at all (entirely
    non-finite) is treated as unfit — **dropped and reported**, never written as an
    all-NaN idealization with a valid-looking input hash (which ``stale_molecule_keys``
    would then read as fresh, masking that no fit exists). The all-NaN check is the
    authoritative signal: an *absent* and an *explicitly empty* ``ran`` are
    indistinguishable after [`read_model`][], so a model that fit nothing (ran empty,
    all rows NaN) is correctly rejected rather than imported as empty state paths.
    Without ``overwrite``, a model the project already holds under ``model_name`` is
    compared with the one this call would write: an identical one is kept and nothing
    is written (a retry after a refused edit write, #1776), and any other is refused
    with [`IdealizationExists`][] before any write.
    Returns ``(model_name, unfit_dropped_keys, kept)``.
    """
    model = state.model if state.model is not None else read_model(model_path)
    if model.idealized is None:
        raise ValueError(
            f"{model_path.name} has no 'idealized' array; nothing to import as an "
            "/idealization state path"
        )
    means = np.asarray(model.means, dtype="float64").reshape(-1)
    if means.size == 0:
        # Match the in-app persistence guard (idealize._idealized_and_paths): a model
        # with no state means is degenerate — states_from_idealized cannot assign states.
        raise ValueError(
            f"{model_path.name} has no state means; refusing to import a degenerate model"
        )
    if not np.isfinite(means).any():
        # A per-trace model (ensemble means NaN, states per trace): nearest-NaN would put
        # every frame in state 0, so it is refused like the in-app path (ADR-0110).
        raise ValueError(
            f"{model_path.name} has no finite state mean (a per-trace model); refusing "
            "to import state paths that would all read state 0"
        )
    idealized_src = np.asarray(model.idealized, dtype="float64")
    if idealized_src.shape[0] != state.smd.n_molecules:
        raise ValueError(
            f"model rows ({idealized_src.shape[0]}) do not match the returning SMD "
            f"({state.smd.n_molecules}); the model and SMD must be the same session"
        )
    if not state.match.matched:
        raise ValueError("no returning trace matched the store; nothing to import")

    ran = np.asarray(model.ran, dtype="int64").reshape(-1)
    fit_set = set(ran.tolist()) if ran.size else None  # None => rely on the state-path check

    kept: list[tuple[int, int]] = []  # (returned_index, store_row) actually fit
    unfit_dropped: list[str] = []
    for i, s in state.match.matched:
        excluded_by_ran = fit_set is not None and i not in fit_set
        has_state_path = bool(np.isfinite(idealized_src[i]).any())
        if excluded_by_ran or not has_state_path:
            unfit_dropped.append(_to_str(state.molecules["molecule_key"][s]))
            continue
        kept.append((i, s))
    if not kept:
        raise ValueError(
            "no matched returning trace was fit by the model (every match falls outside "
            "the model's `ran` mask); nothing to import"
        )

    store_n_frames = state.donor_all.shape[1]
    idealized_rows = np.full((len(kept), store_n_frames), np.nan, dtype="float64")
    keys: list[str] = []
    ids: list[str] = []
    hashes: list[str] = []
    for j, (i, s) in enumerate(kept):
        _align_row(idealized_rows[j], idealized_src[i])
        keys.append(_to_str(state.molecules["molecule_key"][s]))
        ids.append(_to_str(state.molecules["molecule_id"][s]))
        # The model was fit over the returning window, so hash the store trace over
        # that window (== the returning raw over it, since a match means raw is equal).
        # The composite provenance hash also folds the molecule's effective applied
        # α/γ + window bounds, so a fresh import matches stale_molecule_keys' recompute
        # exactly and never reads as stale (§5.1; ADR-0029).
        lo, hi = _returning_window(state.smd, i, state.molecules, s)
        hashes.append(
            input_provenance_hash(
                state.donor_all[s, lo:hi],
                state.acceptor_all[s, lo:hi],
                quantity=intensity_quantity,
                alpha=float(state.molecules["alpha"][s]),
                gamma=float(state.molecules["gamma"][s]),
                correction_method=_to_str(state.molecules["correction_method"][s]),
                pre=lo,
                post=hi,
            )
        )

    state_paths = states_from_idealized(idealized_rows, means)
    elbo = float(model.elbo) if model.elbo is not None and np.isfinite(model.elbo) else None
    fields: dict[str, Any] = {
        "model_type": model.model_type or MODEL_TYPE_DEFAULT,
        "nstates": int(model.nstates),
        "dtype": model.dtype,
        "means": means,
        "variances": model.variances,
        "tmatrix": model.tmatrix,
        "norm_tmatrix": model.norm_tmatrix,
        "elbo": elbo,
        "idealized": idealized_rows,
        "state_paths": state_paths,
        "molecule_keys": keys,
        "molecule_ids": ids,
        "input_hashes": hashes,
        "intensity_quantity": intensity_quantity,
        # Carry the Appendix-D.2 population-model members from the returned tMAVEN
        # model (PRD §10) so an imported model is as complete as an in-app fit.
        "rates": model.rates,
        "pi": model.pi,
        "frac": model.frac,
        "priors": model.priors,
    }
    extra_attrs: dict[str, object] = {
        "source_smd": state.report.smd_path.name,
        "source_model": model_path.name,
        "reconcile_matched": state.match.n_matched,
        "reconcile_unmatched": state.match.n_unmatched,
        "reconcile_imported": len(kept),
        "reconcile_unfit_dropped": len(unfit_dropped),
    }
    if not overwrite and _holds_model(path, model_name):
        if _same_model(path, model_name, fields, extra_attrs):
            return model_name, unfit_dropped, True
        raise IdealizationExists(
            f"/idealization/{model_name} already exists in {path.name}, and the model "
            f"{model_name!r} differs from the one this return leg imports "
            "(pass overwrite=True to replace it)"
        )

    write_idealization_model(
        path,
        model_name=model_name,
        selected_by="imported",
        elbo_by_nstates=None,
        app_version=_app_version(),
        created_utc=datetime.now(UTC).isoformat(),
        overwrite=overwrite,
        extra_attrs=extra_attrs,
        # Reading and remapping the returned model above is unbounded work, so the
        # caller's pre-import check cannot bind this write. Re-check at the write
        # itself, exactly as `idealize_molecules` does.
        write_guard=write_guard,
        **fields,
    )
    return model_name, unfit_dropped, False


def _holds_model(path: Path, model_name: str) -> bool:
    """Whether the project at ``path`` holds ``/idealization/{model_name}``."""
    import h5py

    with h5py.File(path, "r") as f:
        return IDEALIZATION_GROUP in f and model_name in f[IDEALIZATION_GROUP]


def _same_array(stored: np.ndarray | None, new: object) -> bool:
    """Whether a stored array equals ``new`` (both absent, or equal with NaN = NaN)."""
    if stored is None or new is None:
        return stored is None and new is None
    new_array = np.asarray(new, dtype="float64")
    return stored.shape == new_array.shape and bool(
        np.array_equal(stored, new_array, equal_nan=True)
    )


def _same_model(
    path: Path, model_name: str, fields: dict[str, Any], extra_attrs: dict[str, object]
) -> bool:
    """Whether ``/idealization/{model_name}`` holds what an import of ``fields`` writes.

    Compares every field the import writes, the provenance attributes included, and
    ignores only the write's own time and application version.
    """
    import h5py

    stored = read_idealization(path, model_name)
    with h5py.File(path, "r") as f:
        attrs = f[IDEALIZATION_GROUP][model_name].attrs
        stored_attrs = {name: attrs.get(name) for name in extra_attrs}
        stored_dtype = attrs.get("dtype")
    if (
        _to_str(stored_dtype) != _to_str(fields["dtype"])
        or stored.nstates_selected_by != "imported"
        or stored.model_type != fields["model_type"]
        or stored.nstates != fields["nstates"]
        or stored.intensity_quantity != fields["intensity_quantity"]
        or stored.elbo != fields["elbo"]
        or stored.molecule_keys != fields["molecule_keys"]
        or stored.molecule_ids != fields["molecule_ids"]
        or stored.input_hashes != fields["input_hashes"]
        or not np.array_equal(stored.state_paths, np.asarray(fields["state_paths"]))
    ):
        return False
    arrays = ("means", "variances", "tmatrix", "norm_tmatrix", "idealized", "rates", "pi", "frac")
    if not all(_same_array(getattr(stored, name), fields[name]) for name in arrays):
        return False
    priors = fields["priors"] or None
    if (stored.priors is None) != (priors is None):
        return False
    if priors is not None and (
        set(stored.priors) != set(priors)
        or not all(_same_array(stored.priors[k], priors[k]) for k in priors)
    ):
        return False
    return all(_to_str(stored_attrs[name]) == _to_str(value) for name, value in extra_attrs.items())


def _align_row(dst: np.ndarray, src: np.ndarray) -> None:
    """Copy a model's idealized row into a store-length row (trim / NaN-pad the tail)."""
    n = min(dst.shape[0], src.shape[0])
    dst[:n] = src[:n]  # dst is pre-filled with NaN, so a shorter src leaves NaN padding


def _returning_window(
    smd: SMDData, returned_index: int, molecules: np.ndarray, store_row: int
) -> tuple[int, int]:
    """The window the returning trace was idealized over (SMD window, else store).

    Applies the same ``hi <= lo`` → native ``frame_range`` fallback as
    `_store_window` and [`tether.project.idealize.stale_molecule_keys`][], so a
    degenerate returning window (``post <= pre``) hashes over the *same* frames the
    staleness recomputation later uses — a freshly imported model never reads as stale.
    """
    if smd.pre_list is not None and smd.post_list is not None:
        lo, hi = int(smd.pre_list[returned_index]), int(smd.post_list[returned_index])
        if hi > lo:
            return lo, hi
    return _store_window(molecules, store_row)


def _commit_store_edits(
    path: Path,
    *,
    report: ReconcileReport,
    accept_win_ids: set[str],
    accept_cls_ids: set[str],
    writer_guard: Callable[[], object] | None = None,
) -> tuple[list[str], list[str], list[str]]:
    """Write accepted window / class edits to ``/molecules`` (one write of the changed rows).

    An accepted window edit that changes a row ``/features/table`` holds deletes that
    table first (``tether.project.features.invalidate_features``), under
    ``WINDOW_WRITE_GUARD``, so the ranker never reads features from the old frames.
    ``writer_guard`` is checked again once that guard is held, because the wait for it
    is time in which the project lock can change owners.

    In ANALYSIS_READY, an edit that changes a row's window or category first appends
    G03's *edit analysis windows or curation* transition, back to CORRECTED_REVIEW
    ([`curation_edited_in`][tether.project.correction_states.curation_edited_in], #1820),
    with the person running the return leg as its actor: the review snapshot no longer
    describes those windows and classes. The transition lock is taken before
    ``WINDOW_WRITE_GUARD``, as ``molecule_edits`` takes them.
    """
    import h5py

    from tether.project import correction_states as cs
    from tether.project.features import WINDOW_WRITE_GUARD, invalidate_features

    windows_applied: list[str] = []
    classes_applied: list[str] = []
    stale_after: list[str] = []
    if not accept_win_ids and not accept_cls_ids:
        return windows_applied, classes_applied, stale_after

    def _open_checked() -> h5py.File:
        if writer_guard is not None:
            writer_guard()
        return h5py.File(path, "r+")

    by_id = {t.molecule_id: t for t in report.matched}
    # The open (and its ownership check) runs only once both locks are held. The transition
    # lock comes first, as molecule_edits takes it: a finished review reads the windows and
    # categories and stores its transition under it (#931).
    with cs._transition_lock(path), WINDOW_WRITE_GUARD, _open_checked() as f:
        table = f["molecules"][TABLE]
        stored = table["analysis_window"]
        window_moved = {
            mid
            for mid in accept_win_ids
            if (change := by_id[mid].window_change) is not None
            and tuple(int(x) for x in stored[by_id[mid].store_row]) != tuple(change.new)
        }
        stored_categories = table["category"]
        class_moved = {
            mid
            for mid in accept_cls_ids
            if (change := by_id[mid].class_change) is not None
            and change.proposed_category is not None
            and _to_str(stored_categories[by_id[mid].store_row]) != change.proposed_category
        }
        # 0) A change in ANALYSIS_READY first returns the project to CORRECTED_REVIEW (#1820),
        #    before any row or the features table changes.
        if window_moved or class_moved:
            cs.curation_edited_in(
                f,
                actor=cs.Actor.person(),
                note=(
                    f"return leg changed the analysis window of {len(window_moved)} and the "
                    f"category of {len(class_moved)} row(s)"
                ),
            )
        invalidate_features(f, window_moved)
        # The changed rows are built in memory and written in one dataset write, not
        # row by row, so a write that raises leaves no row half the set (#1776).
        changed: dict[int, np.void] = {}
        for mid in sorted(accept_win_ids | accept_cls_ids):
            trace = by_id[mid]
            rec = changed.get(trace.store_row)
            if rec is None:
                rec = table[trace.store_row]  # a mutable np.void copy of the row
            if mid in accept_win_ids and trace.window_change is not None:
                rec["analysis_window"] = list(trace.window_change.new)
                windows_applied.append(mid)
                stale_after.append(trace.molecule_key)
            if mid in accept_cls_ids and trace.class_change is not None:
                # Candidates were filtered to applicable class changes, so the
                # proposal is the name the condition lookup resolved ("" = class 0).
                proposed = trace.class_change.proposed_category
                if proposed is None:  # pragma: no cover - excluded by the candidate filter
                    raise AssertionError("an unmapped class change reached the writer")
                rec["category"] = proposed
                classes_applied.append(mid)
            changed[trace.store_row] = rec
        if changed:
            rows = sorted(changed)
            table[rows] = np.array([changed[row] for row in rows], dtype=table.dtype)
    return windows_applied, classes_applied, stale_after


def _app_version() -> str:
    from tether import __version__

    return str(__version__)
