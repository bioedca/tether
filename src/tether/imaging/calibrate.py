# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""Registration calibration: polynomial map + RMS gate + persistence (M1 S6).

This is the home for PRD Appendix E **Stages 9-10** and the FR-EXTRACT §7.1
registration contract ("support both a native bead/grid fit *and* an imported
``.tmap``", with a numeric RMS-residual gate). It sits one level above the raw
fit/decode primitives in [`tether.imaging.register`][] (which M0.5 S5/S6 landed:
[`fit_polynomial_transform`][tether.imaging.register.fit_polynomial_transform],
[`point_rms`][tether.imaging.register.point_rms],
[`read_tmap`][tether.imaging.register.read_tmap],
[`PolyTransform2D`][tether.imaging.register.PolyTransform2D]) and turns them into a single,
persistable calibration object shared by the native and imported paths.

What S6 adds on top of the M0.5 primitives
-------------------------------------------
* [`RegistrationMap`][] -- a frozen, serialisable per-movie donor<->acceptor
  calibration: the degree-2 polynomial coefficients **in both directions**, the
  numeric **RMS residual**, the control-point count, the gate, the per-channel
  split geometry, and provenance (source = native | imported, bead/map file, app
  version). It carries the **over-gate verdict**
  ([`low_confidence`][tether.imaging.calibrate.RegistrationMap.low_confidence])
  and the molecule tag that verdict implies
  ([`molecule_tags`][tether.imaging.calibrate.RegistrationMap.molecule_tags]).
* [`fit_registration_map`][] -- the native fit orchestration (Stage 9): a
  degree-2 polynomial map (with a 4-DOF *similarity fallback* when fewer than six
  control points are available), a numeric per-point RMS residual, and the
  **over-gate branch** (§7.1): a fit ``<=`` the gate (default 0.5 px, §11.2)
  proceeds; a fit ``>`` the gate marks the calibration *low-confidence* and tags
  every molecule it produces ``low-confidence-registration`` -- **never** silently
  dropped. The action is mode-aware; this headless seam implements the batch
  policy (``"warn"`` accept-with-flag-and-warn, the default, vs ``"fail"``
  fail-the-movie). The blocking GUI confirm-dialog is a later (M2) layer over this
  same verdict.
* [`registration_map_from_tmap`][] -- the imported path (§7.1, §9 M1's
  conjunctive "native calibration **and** apply imported ``.tmap``"): build the
  *same* [`RegistrationMap`][] from a decoded ``.tmap`` (skip the native fit),
  stamping ``source = "imported"``. Because both paths yield one type, an imported
  map and a native fit are directly comparable (the apply-both parity check, §7.1).
* [`save_map`][] / [`load_map`][] -- Stage-10 map-file persistence to ``.npz``
  (explicit coefficients both directions + geometry + provenance; **no raw images,
  no pickled transform objects**), kept separate from the session ``.tether``
  (mirroring Deep-LASI's ``.tmap`` vs ``.tdat`` split). The file carries a
  ``format_version`` ([`MAP_FORMAT_VERSION`][]) so a later reader can add fields
  without breaking a file written now (#353); a map file is applied at extraction
  with ``extract_movie(map_path=...)``.
* [`write_calibration`][] / [`read_calibration`][] -- persist the calibration
  *into* a project's frozen ``/calibration`` container group as **additive data**
  (the M0 schema freeze allows data, not structure; the group is forward-declared
  empty in [`tether.io.schema`][]).

Deferred to a follow-up (logged in ADR-0014): the degree-3 polynomial *retry* rung
of the fit-failure ladder (it needs [`PolyTransform2D`][] to become
degree-aware). The imported ``.tmap``'s per-channel rotation/flip, the other
ADR-0014 deferral, is decoded and carried into the map's channel geometry (#559).

Coordinate convention follows the rest of [`tether.imaging`][]: points are
``(N, 2)`` arrays of ``[x, y] = [col, row]`` in 0-based pixels.
"""

from __future__ import annotations

import io
import warnings
import zipfile
import zlib
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any, Literal

import numpy as np

from tether.imaging.register import (
    PolyTransform2D,
    TmapChannel,
    fit_polynomial_transform,
    point_rms,
)
from tether.imaging.split import ChannelGeometry

__all__ = [
    "DEFAULT_RMS_GATE_PX",
    "LOW_CONFIDENCE_TAG",
    "MAP_FORMAT_VERSION",
    "MapFileError",
    "NewerMapFileError",
    "OverGateRegistrationWarning",
    "RegistrationMap",
    "RegistrationOverGateError",
    "fit_registration_map",
    "load_map",
    "read_calibration",
    "registration_map_from_tmap",
    "save_map",
    "write_calibration",
]

#: Registration RMS-residual gate (PRD §11.2; Tether's numeric improvement over
#: Deep-LASI's visual-only QA). A fit with RMS residual ``> gate`` is flagged
#: low-confidence; the molecules it produces are tagged, never dropped (§7.1).
DEFAULT_RMS_GATE_PX = 0.5

#: The molecule tag a low-confidence (over-gate) calibration imprints on every
#: molecule it extracts (§7.1; applied at integration, M1 S8).
LOW_CONFIDENCE_TAG = "low-confidence-registration"

#: The newest version of the ``.npz`` map file that [`load_map`][] reads (#353). A file
#: written before the field existed reads as version ``0``; it holds the same
#: arrays. [`load_map`][] refuses a file whose version is newer than this one,
#: because it may hold fields this Tether would silently drop. ADR-0128 records
#: this rule. Version 2 adds the map asset record (#916, ADR-0146): map id, origin,
#: source ids, channel layout, quality record, optics text, pixel size, time and
#: Tether version ([`tether.imaging.map_asset`][]). Version 3 adds the map's default
#: frame steps (#1435, ADR-0157). Version 4 adds the pair flag (#1725, ADR-0168), and
#: [`save_map`][] writes it only for a map that carries the flag: every other map is
#: written at version 3, which each reader of version 3 still reads.
MAP_FORMAT_VERSION = 4

#: The version a map file that carries the pair flag is written at (#1725, ADR-0168).
_MAP_PAIR_FLAG_VERSION = 4

#: The version every other map file is written at: it holds no array of version 4, so
#: a reader of version 3 reads it as before (ADR-0168).
_MAP_VERSION_WITHOUT_PAIR_FLAG = 3

#: The provenance key whose ``movie_pair`` entry is the pair flag: a native fit with
#: channel recipes records them there, with whether it was fitted on a movie pair (#1436,
#: ADR-0164).
_PAIR_FLAG_RECORD = "channel_recipes"

#: The provenance key of a map whose donor and acceptor were exchanged after it was made
#: ([`RegistrationMap.exchanged`][], #1953).
HALVES_EXCHANGED = "halves_exchanged"

#: The arrays every map file holds, whatever its version (each geometry prefix
#: adds its own arrays only when that geometry is present).
_MAP_REQUIRED_KEYS = (
    "reference_channel",
    "moving_channel",
    "rms_residual",
    "n_control_points",
    "gate_px",
    "degree",
    "source",
    "provenance_json",
    *(
        f"{direction}_{part}"
        for direction in ("ref_to_moving", "moving_to_ref")
        for part in ("a", "b", "norm_xy", "norm_uv")
    ),
    "reference_geometry_present",
    "moving_geometry_present",
)

#: The arrays format version 2 adds to every map file: the map asset record (#916,
#: ADR-0146). A file of version 2 or newer that lacks one is refused by [`load_map`][]
#: as well as by [`tether.imaging.map_asset.load_map_asset`][] (#1414).
_MAP_ASSET_KEYS = (
    "map_id",
    "map_origin",
    "source_ids_json",
    "channel_layout_json",
    "quality_json",
    "optics",
    "pixel_size_um",
    "created_utc",
    "app_version",
)

#: The array format version 3 adds: the map's default frame steps (#1435, ADR-0157), the
#: JSON of their text form or ``null`` for no default.
_MAP_FRAME_STEPS_KEYS = ("frame_steps_json",)

#: The array format version 4 adds (#1725, ADR-0168): ``movie_pair``, a 0-d ``int64`` that
#: is ``1`` for a map made for a movie pair. Only a map that carries the pair flag is
#: written at version 4, so the array is ``1`` in every file Tether writes; a reader also
#: takes ``0``. In a file of version 4 the array, not the provenance, says whether the map
#: is a pair map.
_MAP_PAIR_FLAG_KEYS = ("movie_pair",)

#: Minimum control points for a degree-2 polynomial fit; below this a 4-DOF
#: similarity is fitted instead (Stage 9 "similarity fallback if < ~6 points").
_MIN_POLY_POINTS = 6

#: The frozen empty container group calibrations are written into (PRD §5.1).
_CALIBRATION_GROUP = "calibration"

_DEGREE_POLYNOMIAL = 2  #: degree-2 native/imported polynomial map.
_DEGREE_SIMILARITY = 1  #: a 4-DOF similarity, stored as a degree-1 polynomial.


class RegistrationOverGateError(RuntimeError):
    """Raised by [`fit_registration_map`][] when a fit exceeds the RMS gate.

    Only raised under the ``on_over_gate="fail"`` batch policy (§7.1 fail-movie);
    the default ``"warn"`` policy returns the (flagged) map instead.
    """


class MapFileError(ValueError):
    """A ``.npz`` map file that cannot be read as a [`RegistrationMap`][].

    Raised by [`load_map`][] for a file that is not an ``.npz`` archive, holds a
    pickled object, lacks an array every map file has, or was written by a newer
    map-file version than [`MAP_FORMAT_VERSION`][].
    """


class NewerMapFileError(MapFileError):
    """A map file of a newer version than [`MAP_FORMAT_VERSION`][]: update Tether to read it."""


class OverGateRegistrationWarning(UserWarning):
    """Warned by [`fit_registration_map`][] when a fit exceeds the RMS gate.

    The structured per-movie warning of the headless ``on_over_gate="warn"``
    (accept-with-flag) policy (§7.1). Its own category so callers/tests can target
    it with `warnings.catch_warnings` / `pytest.warns`.
    """


# --- the calibration object --------------------------------------------------


@dataclass(frozen=True, eq=False)
class RegistrationMap:
    """A persistable donor<->acceptor registration calibration (Stages 9-10).

    One movie's channel-to-channel map: the degree-2 polynomial coefficients in
    **both** directions (``reference -> moving`` and ``moving -> reference``,
    independently fitted, mirroring the decoded ``.tmap``), the numeric RMS
    residual and the gate it was judged against, the control-point count, optional
    per-channel split geometry, and provenance. Built by [`fit_registration_map`][]
    (native) or [`registration_map_from_tmap`][] (imported); both yield this one
    type so the two are directly comparable (§7.1 apply-both parity).

    "reference" is the donor half (the registration anchor); "moving" is the
    acceptor half mapped onto it. [`apply_reference_to_moving`][] warps a 0-based
    reference ``[x, y]`` into acceptor coordinates (the donor-anchored read of
    Stage 11), [`apply_moving_to_reference`][] the inverse.
    """

    reference_channel: int
    moving_channel: int
    ref_to_moving: PolyTransform2D
    moving_to_ref: PolyTransform2D
    rms_residual: float
    n_control_points: int
    gate_px: float = DEFAULT_RMS_GATE_PX
    degree: int = _DEGREE_POLYNOMIAL
    source: Literal["native", "imported"] = "native"
    reference_geometry: ChannelGeometry | None = None
    moving_geometry: ChannelGeometry | None = None
    provenance: dict[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if self.reference_channel == self.moving_channel:
            raise ValueError(
                f"reference and moving channel must differ (both {self.reference_channel})"
            )
        for name, tf in (
            ("ref_to_moving", self.ref_to_moving),
            ("moving_to_ref", self.moving_to_ref),
        ):
            if not isinstance(tf, PolyTransform2D):
                raise TypeError(f"{name} must be a PolyTransform2D, got {type(tf).__name__}")
        if self.n_control_points < 0:
            raise ValueError(f"n_control_points must be >= 0, got {self.n_control_points}")
        if not (self.gate_px > 0):
            raise ValueError(f"gate_px must be > 0, got {self.gate_px}")
        if self.source not in ("native", "imported"):
            raise ValueError(f"source must be 'native' or 'imported', got {self.source!r}")

    @property
    def low_confidence(self) -> bool:
        """Whether the residual exceeds the gate (the §7.1 over-gate verdict).

        A non-finite residual (e.g. an imported map with no control points to
        measure against) is **not** treated as low-confidence -- the gate only
        fires on a finite residual strictly above it.
        """
        return bool(np.isfinite(self.rms_residual) and self.rms_residual > self.gate_px)

    @property
    def molecule_tags(self) -> tuple[str, ...]:
        """Tags every molecule this calibration extracts must carry (§7.1).

        ``(LOW_CONFIDENCE_TAG,)`` for an over-gate calibration, else empty. The
        integration step (M1 S8) imprints these onto ``/molecules.tags`` so a
        low-confidence registration is visible downstream and **never** silently
        drops a molecule.
        """
        return (LOW_CONFIDENCE_TAG,) if self.low_confidence else ()

    def exchanged(self) -> RegistrationMap:
        """Return this map with the donor and the acceptor exchanged (#1953).

        The two transforms and the two channel geometries change places, so nothing is fitted
        again and the residual, its gate and the control-point count stay as they were
        measured. The provenance says ``halves_exchanged`` until the map is exchanged back.
        Its bead quality record is left out, because it names positions in the former donor
        channel; the channel layout of its map file's record is exchanged too.
        """
        provenance = {k: v for k, v in self.provenance.items() if k != "map_quality"}
        if not provenance.pop(HALVES_EXCHANGED, False):
            provenance[HALVES_EXCHANGED] = True
        recipes = provenance.get(_PAIR_FLAG_RECORD)
        if isinstance(recipes, dict) and {"donor", "acceptor"} <= recipes.keys():
            provenance[_PAIR_FLAG_RECORD] = {
                **recipes,
                "donor": recipes["acceptor"],
                "acceptor": recipes["donor"],
            }
        record = provenance.get("map_file")
        if isinstance(record, dict) and record.get("channel_layout") is not None:
            from tether.imaging.layout import ChannelLayout  # noqa: PLC0415

            layout = ChannelLayout.from_dict(record["channel_layout"]).exchanged()
            provenance["map_file"] = {**record, "channel_layout": layout.to_dict()}
        return replace(
            self,
            reference_channel=self.moving_channel,
            moving_channel=self.reference_channel,
            ref_to_moving=self.moving_to_ref,
            moving_to_ref=self.ref_to_moving,
            reference_geometry=self.moving_geometry,
            moving_geometry=self.reference_geometry,
            provenance=provenance,
        )

    def apply_reference_to_moving(self, points: np.ndarray) -> np.ndarray:
        """Warp 0-based reference (donor) ``[x, y]`` into moving (acceptor) coords."""
        return self.ref_to_moving.apply(points)

    def apply_moving_to_reference(self, points: np.ndarray) -> np.ndarray:
        """Warp 0-based moving (acceptor) ``[x, y]`` into reference (donor) coords."""
        return self.moving_to_ref.apply(points)


# --- native fit (Stage 9) ----------------------------------------------------


def _fit_similarity(src: np.ndarray, dst: np.ndarray) -> PolyTransform2D:
    """Least-squares 4-DOF similarity (scale + rotation + translation) as a poly.

    The Stage-9 "similarity fallback" for fewer than six control points, solved in
    closed form (Umeyama, reflection excluded) and expressed as a degree-2
    [`PolyTransform2D`][] with zero quadratic terms, so the calibration stays a
    single uniform type regardless of which rung produced it. Settled linear
    algebra (no FRET/biophysics fact -> no Consensus gate).
    """
    n = len(src)
    mu_src = src.mean(axis=0)
    mu_dst = dst.mean(axis=0)
    src_c = src - mu_src
    dst_c = dst - mu_dst
    var_src = float((src_c**2).sum() / n)
    if var_src <= 0:  # all source points coincide -> rotation/scale undefined
        raise ValueError("similarity fallback needs non-coincident control points")
    cov = (dst_c.T @ src_c) / n  # 2x2 cross-covariance
    u, d, vt = np.linalg.svd(cov)
    s_corr = np.eye(2)
    if np.linalg.det(u) * np.linalg.det(vt) < 0:  # exclude a reflection
        s_corr[-1, -1] = -1.0
    rot = u @ s_corr @ vt  # 2x2 rotation
    scale = float((d * np.diag(s_corr)).sum() / var_src)
    linear = scale * rot  # maps src -> dst as out = linear @ pt + offset
    offset = mu_dst - linear @ mu_src
    # Polynomial basis is [1, x, y, x*y, x**2, y**2]; the affine part fills the
    # first three coefficients (constant, x, y), the quadratic terms are zero.
    a = np.array([offset[0], linear[0, 0], linear[0, 1], 0.0, 0.0, 0.0])
    b = np.array([offset[1], linear[1, 0], linear[1, 1], 0.0, 0.0, 0.0])
    return PolyTransform2D(a=a, b=b, norm_xy=np.eye(3), norm_uv=np.eye(3))


def _fit_both(src: np.ndarray, dst: np.ndarray) -> tuple[PolyTransform2D, PolyTransform2D, int]:
    """Fit ``src->dst`` and ``dst->src``; return (forward, inverse, degree)."""
    if len(src) >= _MIN_POLY_POINTS:
        return (
            fit_polynomial_transform(src, dst),
            fit_polynomial_transform(dst, src),
            _DEGREE_POLYNOMIAL,
        )
    if len(src) < 2:
        raise ValueError(
            f"registration needs >= 2 control points for a similarity fallback, got {len(src)}"
        )
    return _fit_similarity(src, dst), _fit_similarity(dst, src), _DEGREE_SIMILARITY


def fit_registration_map(
    reference_points: np.ndarray,
    moving_points: np.ndarray,
    *,
    reference_channel: int,
    moving_channel: int,
    reference_geometry: ChannelGeometry | None = None,
    moving_geometry: ChannelGeometry | None = None,
    gate_px: float = DEFAULT_RMS_GATE_PX,
    on_over_gate: Literal["warn", "fail"] = "warn",
    app_version: str | None = None,
    bead_file: str | None = None,
) -> RegistrationMap:
    """Fit a native degree-2 registration map with the RMS gate (Stages 9, §7.1).

    Fits the donor(reference)<->acceptor(moving) polynomial map in both directions
    from matched control points (e.g. the mutual-NN pairs of
    [`tether.imaging.register.pair_control_points`][]), computes the numeric
    per-point RMS residual of the forward map, and applies the over-gate branch.

    Parameters
    ----------
    reference_points, moving_points:
        Matched ``(N, 2)`` ``[x, y]`` control points in the reference (donor) and
        moving (acceptor) frames. ``N >= 6`` fits a degree-2 polynomial; ``2 <= N
        < 6`` falls back to a 4-DOF similarity (Stage 9).
    reference_channel, moving_channel:
        The two distinct channel ids (e.g. donor 1, acceptor 2).
    reference_geometry, moving_geometry:
        Optional per-channel split geometry (crop/rotation/flip), persisted with
        the map (Stage 10). Not required to fit the transform.
    gate_px:
        RMS-residual gate in px (PRD §11.2 default 0.5).
    on_over_gate:
        Batch policy when the residual exceeds the gate (§7.1): ``"warn"`` (the
        default headless accept-with-flag-and-warn -- returns the map flagged
        [`low_confidence`][tether.imaging.calibrate.RegistrationMap.low_confidence] and emits an
        [`OverGateRegistrationWarning`][]) or ``"fail"`` (raise
        [`RegistrationOverGateError`][], the fail-the-movie policy). A fit
        within the gate proceeds identically under either policy.
    app_version, bead_file:
        Provenance stamps (the Tether version, the bead/grid source file).

    Returns
    -------
    RegistrationMap
        ``source="native"``. A within-gate fit has
        [`low_confidence`][tether.imaging.calibrate.RegistrationMap.low_confidence] ``False``; an
        over-gate fit (under
        ``"warn"``) is returned flagged, **never** dropped.
    """
    reference_points = np.atleast_2d(np.asarray(reference_points, dtype=np.float64))
    moving_points = np.atleast_2d(np.asarray(moving_points, dtype=np.float64))
    if (
        reference_points.shape != moving_points.shape
        or reference_points.ndim != 2
        or reference_points.shape[1] != 2
    ):
        raise ValueError(
            "reference_points and moving_points must be matching (N, 2) arrays of [x, y]"
        )
    if not (np.isfinite(reference_points).all() and np.isfinite(moving_points).all()):
        # Non-finite coords yield non-finite coefficients/RMS, and a non-finite
        # residual reads as "unknown" (never over-gate) -- which would silently
        # accept an invalid calibration. Reject up front.
        raise ValueError("reference_points and moving_points must contain only finite values")
    if on_over_gate not in ("warn", "fail"):
        raise ValueError(f"on_over_gate must be 'warn' or 'fail', got {on_over_gate!r}")

    ref_to_moving, moving_to_ref, degree = _fit_both(reference_points, moving_points)
    rms = point_rms(ref_to_moving.apply(reference_points), moving_points)
    if not np.isfinite(rms):
        raise ValueError("registration fit produced a non-finite RMS residual")

    reg_map = RegistrationMap(
        reference_channel=int(reference_channel),
        moving_channel=int(moving_channel),
        ref_to_moving=ref_to_moving,
        moving_to_ref=moving_to_ref,
        rms_residual=float(rms),
        n_control_points=int(len(reference_points)),
        gate_px=float(gate_px),
        degree=degree,
        source="native",
        reference_geometry=reference_geometry,
        moving_geometry=moving_geometry,
        provenance={
            "app_version": app_version,
            "bead_file": bead_file,
            "fit": "polynomial-deg2" if degree == _DEGREE_POLYNOMIAL else "similarity",
        },
    )

    _emit_over_gate(reg_map, on_over_gate)
    return reg_map


def _emit_over_gate(reg_map: RegistrationMap, on_over_gate: Literal["warn", "fail"]) -> None:
    """Apply the §7.1 over-gate batch policy to an already-built calibration.

    A no-op for a within-gate (or unknown-residual) calibration. For a
    low-confidence one, ``"fail"`` raises [`RegistrationOverGateError`][]
    (fail-the-movie) and ``"warn"`` emits a structured
    [`OverGateRegistrationWarning`][] (accept-with-flag); the calibration is
    returned flagged either way by the caller -- this never drops a molecule.
    Shared by the native ([`fit_registration_map`][]) and imported
    ([`registration_map_from_tmap`][]) paths so both behave identically in a
    batch run.
    """
    if not reg_map.low_confidence:
        return
    message = (
        f"registration RMS residual {reg_map.rms_residual:.3f} px exceeds the "
        f"{reg_map.gate_px:.3f} px gate (channels {reg_map.reference_channel}->"
        f"{reg_map.moving_channel}, {reg_map.n_control_points} control points, "
        f"source {reg_map.source}): calibration flagged low-confidence; molecules "
        f"will be tagged {LOW_CONFIDENCE_TAG!r}."
    )
    if on_over_gate == "fail":
        raise RegistrationOverGateError(message)
    warnings.warn(message, OverGateRegistrationWarning, stacklevel=3)


# --- imported path (§7.1; §9 M1 conjunctive deliverable) ---------------------


def registration_map_from_tmap(
    channels: dict[int, TmapChannel],
    *,
    moving_channel: int | None = None,
    reference_channel: int | None = None,
    reference_points: np.ndarray | None = None,
    moving_points: np.ndarray | None = None,
    gate_px: float = DEFAULT_RMS_GATE_PX,
    on_over_gate: Literal["warn", "fail"] = "warn",
    app_version: str | None = None,
    source_file: str | None = None,
) -> RegistrationMap:
    """Build a [`RegistrationMap`][] from a decoded ``.tmap`` (the imported path).

    Reuses Deep-LASI's stored polynomial transforms instead of fitting natively
    (§7.1 "support both ... and an imported ``.tmap``"; §9 M1). ``channels`` is the
    output of [`tether.imaging.register.read_tmap`][]. The reference channel
    defaults to the lowest id (the donor half, whose own map is identity); the
    moving channel defaults to the single other channel when there is exactly one.

    The imported transforms are the ``.tmap``'s ``reference -> channel`` and
    ``channel -> reference`` maps (0-based via the [`TmapChannel`][] helpers).
    Each channel's split geometry is carried from the ``.tmap`` (reference + moving):
    its crop and its decoded ``Rotation`` / ``Flip``, applied in ``processImage``
    order (rotate -> flip -> crop) when the movie is split (#559). Crops require
    real, finite whole numbers. An invalid crop raises `ValueError` naming the
    channel (#1190). An invalid rotation or flip also raises `ValueError`. When
    matched control points
    (``reference_points`` / ``moving_points``, e.g. colocalized molecule pairs) are
    supplied, the imported map's RMS residual is measured at them and the same
    over-gate policy as the native path applies (``on_over_gate``: ``"warn"`` flags
    + emits [`OverGateRegistrationWarning`][], ``"fail"`` raises
    [`RegistrationOverGateError`][]); otherwise the residual is non-finite
    ("unknown", which never trips the over-gate flag).

    Returns
    -------
    RegistrationMap
        ``source="imported"``, directly comparable to a native fit of the same
        movie (§7.1 apply-both parity).
    """
    if not channels:
        raise ValueError("channels is empty (decode a .tmap with read_tmap first)")
    if on_over_gate not in ("warn", "fail"):
        raise ValueError(f"on_over_gate must be 'warn' or 'fail', got {on_over_gate!r}")
    if reference_channel is None:
        reference_channel = min(channels)
    if reference_channel not in channels:
        raise ValueError(
            f"reference_channel {reference_channel} not in decoded .tmap {sorted(channels)}"
        )
    if moving_channel is None:
        others = [cid for cid in channels if cid != reference_channel]
        if len(others) != 1:
            raise ValueError(
                f"moving_channel is ambiguous ({len(others)} non-reference "
                f"channels); pass it explicitly"
            )
        moving_channel = others[0]
    if moving_channel not in channels:
        raise ValueError(f"moving_channel {moving_channel} not in decoded .tmap {sorted(channels)}")
    if reference_channel == moving_channel:
        raise ValueError(f"reference and moving channel must differ (both {reference_channel})")

    reference = channels[reference_channel]
    moving = channels[moving_channel]
    # The TmapChannel transforms warp channel-local 1-based coords; wrap them in
    # 0-based PolyTransform2Ds (forward = reference -> moving) so the RegistrationMap
    # API is identical to the native path. The +-1 boundary is folded into norm_xy.
    ref_to_moving = _shift_poly(moving.ref_to_channel, shift_in=1.0, shift_out=-1.0)
    moving_to_ref = _shift_poly(moving.channel_to_ref, shift_in=1.0, shift_out=-1.0)

    n_pts = 0
    rms = float("nan")
    if (reference_points is None) != (moving_points is None):
        # A lone array would silently leave rms=NaN (never over-gate) and
        # n_control_points=0 -- disabling the gate. Require both or neither.
        raise ValueError("reference_points and moving_points must be provided together")
    if reference_points is not None:
        reference_points = np.atleast_2d(np.asarray(reference_points, dtype=np.float64))
        moving_points = np.atleast_2d(np.asarray(moving_points, dtype=np.float64))
        if (
            reference_points.shape != moving_points.shape
            or reference_points.ndim != 2
            or reference_points.shape[1] != 2
        ):
            raise ValueError(
                "reference_points and moving_points must be matching (N, 2) arrays of [x, y]"
            )
        if not (np.isfinite(reference_points).all() and np.isfinite(moving_points).all()):
            raise ValueError("reference_points and moving_points must contain only finite values")
        n_pts = int(len(reference_points))
        rms = float(point_rms(ref_to_moving.apply(reference_points), moving_points))

    reference_geometry = _tmap_channel_geometry(reference)
    moving_geometry = _tmap_channel_geometry(moving)

    reg_map = RegistrationMap(
        reference_channel=int(reference_channel),
        moving_channel=int(moving_channel),
        ref_to_moving=ref_to_moving,
        moving_to_ref=moving_to_ref,
        rms_residual=rms,
        n_control_points=n_pts,
        gate_px=float(gate_px),
        degree=_DEGREE_POLYNOMIAL,
        source="imported",
        reference_geometry=reference_geometry,
        moving_geometry=moving_geometry,
        provenance={"app_version": app_version, "source_file": source_file, "fit": "imported-tmap"},
    )
    _emit_over_gate(reg_map, on_over_gate)
    return reg_map


def _tmap_channel_geometry(channel: TmapChannel) -> ChannelGeometry:
    """Return the split geometry a decoded ``.tmap`` channel stores: rotation, flip, crop.

    Deep-LASI registers the channel sub-images that ``processImage`` makes (rotate,
    then flip, then crop), so the stored polynomials are in that processed frame.
    Splitting the movie with the same three steps puts the detections in the frame
    the polynomials expect (PRD Appendix E Stages 1 and 12).
    """
    crop = np.asarray(channel.crop)
    kind = crop.dtype.kind
    if kind not in "biu" and (
        kind != "f" or not np.isfinite(crop).all() or not (crop == np.trunc(crop)).all()
    ):
        raise ValueError(
            f"channel {channel.channel_id} crop values must be real, finite whole numbers, "
            f"got {crop.tolist()}"
        )
    return ChannelGeometry(
        crop=tuple(int(v) for v in crop.ravel()),
        rotation_deg=channel.rotation_deg,
        flip=channel.flip_vh,
    )


def _shift_poly(poly: PolyTransform2D, *, shift_in: float, shift_out: float) -> PolyTransform2D:
    """Pre/post-shift a polynomial's pixel frame by folding offsets into the norms.

    ``TmapChannel`` maps are in MATLAB 1-based pixels; ``reference_to_channel``
    composes ``+1`` (Tether 0-based -> MATLAB 1-based) before and ``-1`` after the
    raw transform. To expose a transform that consumes/produces 0-based pixels
    directly, fold a ``+shift_in`` translation into ``norm_xy`` (applied to the
    input before the polynomial) and a ``+shift_out`` into ``norm_uv`` (applied to
    the output after it). With ``shift_in=+1, shift_out=-1`` this is exactly the
    0-based wrapper the [`TmapChannel`][] helpers apply at call time, baked into
    the coefficients so the resulting [`PolyTransform2D`][] is self-contained.
    """
    pre = np.eye(3)
    pre[2, 0], pre[2, 1] = shift_in, shift_in  # [x, y, 1] @ pre = [x + shift_in, y + shift_in, 1]
    post = np.eye(3)
    post[2, 0], post[2, 1] = shift_out, shift_out
    # apply(): xn = ([pt, 1] @ inv(norm_xy))[:2]; out = [P(xn), 1] @ norm_uv.
    # Prepending +shift_in to the input means inv(new_norm_xy) = pre @ inv(norm_xy),
    # i.e. new_norm_xy = norm_xy @ inv(pre); appending +shift_out means new_norm_uv
    # = norm_uv @ post.
    return PolyTransform2D(
        a=poly.a,
        b=poly.b,
        norm_xy=poly.norm_xy @ np.linalg.inv(pre),
        norm_uv=poly.norm_uv @ post,
    )


# --- map-file persistence (Stage 10) -----------------------------------------


def _geometry_to_arrays(prefix: str, geom: ChannelGeometry | None) -> dict[str, np.ndarray]:
    """Flatten an optional ChannelGeometry to npz-safe arrays (no pickling)."""
    if geom is None:
        return {f"{prefix}_present": np.array(0, dtype=np.int64)}
    crop = (
        np.array([], dtype=np.int64) if geom.crop is None else np.asarray(geom.crop, dtype=np.int64)
    )
    return {
        f"{prefix}_present": np.array(1, dtype=np.int64),
        f"{prefix}_crop": crop,
        f"{prefix}_rotation_deg": np.array(geom.rotation_deg, dtype=np.int64),
        f"{prefix}_flip": np.asarray(geom.flip, dtype=np.int64),
    }


def _geometry_from_arrays(prefix: str, data: Any) -> ChannelGeometry | None:
    if int(data[f"{prefix}_present"]) == 0:
        return None
    crop_arr = np.asarray(data[f"{prefix}_crop"], dtype=np.int64)
    crop = None if crop_arr.size == 0 else tuple(crop_arr.tolist())
    return ChannelGeometry(
        crop=crop,
        rotation_deg=int(data[f"{prefix}_rotation_deg"]),
        flip=tuple(np.asarray(data[f"{prefix}_flip"], dtype=np.int64).tolist()),
    )


def _poly_arrays(prefix: str, poly: PolyTransform2D) -> dict[str, np.ndarray]:
    return {
        f"{prefix}_a": np.asarray(poly.a, dtype=np.float64),
        f"{prefix}_b": np.asarray(poly.b, dtype=np.float64),
        f"{prefix}_norm_xy": np.asarray(poly.norm_xy, dtype=np.float64),
        f"{prefix}_norm_uv": np.asarray(poly.norm_uv, dtype=np.float64),
    }


def _poly_from_arrays(prefix: str, data: Any) -> PolyTransform2D:
    return PolyTransform2D(
        a=np.asarray(data[f"{prefix}_a"], dtype=np.float64),
        b=np.asarray(data[f"{prefix}_b"], dtype=np.float64),
        norm_xy=np.asarray(data[f"{prefix}_norm_xy"], dtype=np.float64),
        norm_uv=np.asarray(data[f"{prefix}_norm_uv"], dtype=np.float64),
    )


def _carries_pair_flag(reg_map: RegistrationMap) -> bool:
    """Whether ``reg_map``'s provenance says that it was made for a movie pair (ADR-0164).

    The flag is ``movie_pair: true`` under ``channel_recipes``; any other value, or no
    record, is no flag. A map whose two channel geometries are equal is a pair map with no
    flag too (#909): each reader of a map file tells it by its geometries.
    """
    record = reg_map.provenance.get(_PAIR_FLAG_RECORD)
    return isinstance(record, dict) and record.get("movie_pair") is True


def _map_file_version(reg_map: RegistrationMap) -> int:
    """Return the version a map file of ``reg_map`` is written at (#1725, ADR-0168).

    Version 4 for a map that carries the pair flag, so that a reader of version 3, which
    tells a pair map by its geometries alone, refuses it rather than using it for one
    movie. Version 3 for every other map, so that each reader of version 3 still uses it.
    """
    if _carries_pair_flag(reg_map):
        return _MAP_PAIR_FLAG_VERSION
    return _MAP_VERSION_WITHOUT_PAIR_FLAG


def _map_arrays(reg_map: RegistrationMap) -> dict[str, np.ndarray]:
    """Return the arrays of a map file that hold ``reg_map``, with its ``format_version``.

    Every version holds these. A map that carries the pair flag adds ``movie_pair`` and is
    version 4 (``_map_file_version``); the asset record adds the arrays of versions 2
    and 3 (``tether.imaging.map_asset``).
    """
    version = _map_file_version(reg_map)
    arrays: dict[str, np.ndarray] = {
        "format_version": np.array(version, dtype=np.int64),
        "reference_channel": np.array(reg_map.reference_channel, dtype=np.int64),
        "moving_channel": np.array(reg_map.moving_channel, dtype=np.int64),
        "rms_residual": np.array(reg_map.rms_residual, dtype=np.float64),
        "n_control_points": np.array(reg_map.n_control_points, dtype=np.int64),
        "gate_px": np.array(reg_map.gate_px, dtype=np.float64),
        "degree": np.array(reg_map.degree, dtype=np.int64),
        "source": np.array(reg_map.source),
        "provenance_json": np.array(_provenance_to_json(reg_map.provenance)),
    }
    arrays.update(_poly_arrays("ref_to_moving", reg_map.ref_to_moving))
    arrays.update(_poly_arrays("moving_to_ref", reg_map.moving_to_ref))
    arrays.update(_geometry_to_arrays("reference_geometry", reg_map.reference_geometry))
    arrays.update(_geometry_to_arrays("moving_geometry", reg_map.moving_geometry))
    if version >= _MAP_PAIR_FLAG_VERSION:
        arrays["movie_pair"] = np.array(1, dtype=np.int64)
    return arrays


def save_map(reg_map: RegistrationMap, path: str | Path) -> Path:
    """Persist a [`RegistrationMap`][] to a ``.npz`` map file (Stage 10).

    Stores explicit coefficients (both directions), geometry, the RMS residual and
    gate, the control-point count, source, degree, provenance, and the map-file
    ``format_version`` ([`MAP_FORMAT_VERSION`][]). **No raw images and no pickled
    objects** -- everything is a plain array or a 0-d string, so the file reloads
    with ``allow_pickle=False`` (the default). Map files are kept separate from
    session ``.tether`` files (mirroring ``.tmap`` vs ``.tdat``).

    The file is a full map asset (#916, ADR-0146): a new map id, the origin, source
    ids and quality record that the provenance gives, the time and the Tether version
    ([`MapAsset.from_registration_map`][tether.imaging.map_asset.MapAsset.from_registration_map]).
    To record a channel layout, an optics text or a pixel size as well, save a
    [`MapAsset`][tether.imaging.map_asset.MapAsset] with
    [`save_map_asset`][tether.imaging.map_asset.save_map_asset].
    """
    from tether.imaging.map_asset import MapAsset, save_map_asset  # noqa: PLC0415

    return save_map_asset(MapAsset.from_registration_map(reg_map), path)


def load_map(path: str | Path, *, content: bytes | None = None) -> RegistrationMap:
    """Load a [`RegistrationMap`][] from a ``.npz`` map file ([`save_map`][]).

    The file is read with ``allow_pickle=False``, so no pickled object enters the
    map: an archive that holds one is refused. A file without ``format_version``
    (written before #353) reads as version ``0``; a version newer than
    [`MAP_FORMAT_VERSION`][] is refused (ADR-0128).

    In a file of version 4 the array ``movie_pair`` says whether the map was made for a
    movie pair, and the map's provenance takes its value as ``movie_pair`` under
    ``channel_recipes`` (#1725, ADR-0168). In an older file the provenance says it, as
    the file holds it.

    ``content`` is the file's bytes when the caller has already read them, for
    example to hash them: the map is then decoded from those bytes and ``path`` only
    names the file in messages, so the digest and the map come from one snapshot.

    Raises
    ------
    MapFileError
        The file is not a readable ``.npz`` archive, holds a pickled object, lacks an
        array of a map file (for version 2 or newer, an array of the map asset record
        too; for version 4, ``movie_pair``), holds a value a map cannot take, or has a
        newer ``format_version``.
    """
    path = Path(path)
    source: Path | io.BytesIO = path if content is None else io.BytesIO(content)
    try:
        archive = np.load(source, allow_pickle=False)
    except (OSError, ValueError, zipfile.BadZipFile) as exc:  # missing, unreadable, truncated,
        # not an .npz, or a pickle
        raise MapFileError(f"{path.name} is not a readable .npz map file: {exc}") from exc
    if not isinstance(archive, np.lib.npyio.NpzFile):  # a bare .npy array
        raise MapFileError(f"{path.name} is not a .npz map file (it holds one bare array)")
    with archive as data:
        try:
            version = _map_format_version(data)
        except MapFileError as exc:
            raise type(exc)(f"{path.name}: {exc}") from exc
        missing = [key for key in _MAP_REQUIRED_KEYS if key not in data.files]
        if missing:
            raise MapFileError(f"{path.name} is not a Tether map file: it lacks {missing}")
        if version >= 2:
            missing = [key for key in _MAP_ASSET_KEYS if key not in data.files]
            if missing:
                raise MapFileError(
                    f"{path.name} is a version-{version} map file that lacks {missing}"
                )
        if version >= 3:
            missing = [key for key in _MAP_FRAME_STEPS_KEYS if key not in data.files]
            if missing:
                raise MapFileError(
                    f"{path.name} is a version-{version} map file that lacks {missing}"
                )
        if version >= _MAP_PAIR_FLAG_VERSION:
            missing = [key for key in _MAP_PAIR_FLAG_KEYS if key not in data.files]
            if missing:
                raise MapFileError(
                    f"{path.name} is a version-{version} map file that lacks {missing}"
                )
        try:
            provenance = _provenance_from_json(str(data["provenance_json"]))
            if not isinstance(provenance, dict):
                raise TypeError(
                    f"provenance_json must hold one JSON object, not {type(provenance).__name__}"
                )
            if version >= _MAP_PAIR_FLAG_VERSION:
                provenance = _with_pair_flag(provenance, _read_pair_flag(data))
            return RegistrationMap(
                reference_channel=int(data["reference_channel"]),
                moving_channel=int(data["moving_channel"]),
                ref_to_moving=_poly_from_arrays("ref_to_moving", data),
                moving_to_ref=_poly_from_arrays("moving_to_ref", data),
                rms_residual=float(data["rms_residual"]),
                n_control_points=int(data["n_control_points"]),
                gate_px=float(data["gate_px"]),
                degree=int(data["degree"]),
                source=str(data["source"]),
                reference_geometry=_geometry_from_arrays("reference_geometry", data),
                moving_geometry=_geometry_from_arrays("moving_geometry", data),
                provenance=provenance,
            )
        except Exception as exc:  # a pickled array, a bad value, a missing geometry part
            raise MapFileError(
                f"{path.name} is not a usable map file (format_version {version}): {exc}"
            ) from exc


def _map_format_version(data: Any) -> int:
    """Return the map file's ``format_version`` (``0`` when absent), refusing a newer one."""
    if "format_version" not in data.files:
        return 0
    try:
        raw = np.asarray(data["format_version"])
    except ValueError as exc:  # an object array: allow_pickle=False refuses to read it
        raise MapFileError(
            f"format_version must be one integer, not a pickled object: {exc}"
        ) from exc
    except (OSError, EOFError, zipfile.BadZipFile, zlib.error) as exc:  # a damaged member
        raise MapFileError(
            f"format_version could not be read, the archive is damaged: {exc}"
        ) from exc
    if raw.shape != () or raw.dtype.kind not in "iu":
        raise MapFileError(f"format_version must be one integer, got {raw!r}")
    version = int(raw)
    if version > MAP_FORMAT_VERSION:
        raise NewerMapFileError(
            f"map file format_version {version} is newer than this Tether reads "
            f"({MAP_FORMAT_VERSION}); update Tether to use it"
        )
    if version < 0:
        raise MapFileError(f"format_version must not be negative, got {version}")
    return version


def _read_pair_flag(data: Any) -> bool:
    """Return the ``movie_pair`` array of a version-4 map file: one integer, ``0`` or ``1``."""
    raw = np.asarray(data["movie_pair"])  # an object array: allow_pickle=False refuses it
    if raw.shape != () or raw.dtype.kind not in "iu" or int(raw) not in (0, 1):
        raise ValueError(f"movie_pair must be one integer, 0 or 1, got {raw!r}")
    return bool(int(raw))


def _with_pair_flag(provenance: dict[str, Any], flag: bool) -> dict[str, Any]:
    """Return ``provenance`` whose pair flag is ``flag``, the array's (ADR-0168).

    The flag is ``movie_pair`` under ``channel_recipes``; the record's other keys are kept.
    A map with no record and no flag is returned unchanged.
    """
    record = provenance.get(_PAIR_FLAG_RECORD)
    if not isinstance(record, dict):
        if not flag:
            return provenance
        record = {}
    return {**provenance, _PAIR_FLAG_RECORD: {**record, "movie_pair": flag}}


def _provenance_to_json(provenance: dict[str, Any]) -> str:
    import json  # noqa: PLC0415

    return json.dumps(provenance, sort_keys=True)


def _provenance_from_json(blob: str) -> dict[str, Any]:
    import json  # noqa: PLC0415

    return json.loads(blob)


# --- project /calibration persistence (additive data, M0 freeze) -------------


def write_calibration(
    project_path: str | Path, reg_map: RegistrationMap, *, calibration_id: str
) -> str:
    """Write a calibration into a project's ``/calibration`` group as additive data.

    Persists ``reg_map`` under ``/calibration/<calibration_id>`` of an existing
    ``.tether`` store: a subgroup per direction holding the coefficient arrays, plus
    group attributes for the scalar provenance (RMS residual, gate, control-point
    count, degree, source, channels, ``low_confidence`` verdict, and the geometry).
    This is **additive data** -- the frozen ``/calibration`` container group itself
    is untouched, so the M0 schema freeze (``schema-guard``) stays green.

    The target **must already be a compatible ``.tether`` project**
    ([`tether.io.schema.assert_is_compatible_project`][]); the file is opened
    ``r+`` (never ``a``) so this can neither create a fresh store nor graft a
    ``/calibration`` group onto a foreign HDF5 file, and it writes into the
    pre-declared frozen group rather than conjuring one. Calibrations are
    write-once per ``calibration_id``.

    Returns the ``/calibration/<calibration_id>`` path written.
    """
    import h5py  # noqa: PLC0415

    from tether.io.schema import assert_is_compatible_project  # noqa: PLC0415

    project_path = Path(project_path)
    assert_is_compatible_project(project_path)  # refuse non-/foreign/future stores
    str_dt = h5py.string_dtype(encoding="utf-8")
    with h5py.File(project_path, "r+") as f:
        cal = f[_CALIBRATION_GROUP]  # frozen skeleton guarantees this exists
        if calibration_id in cal:
            raise ValueError(
                f"calibration '{calibration_id}' already exists in {project_path} "
                f"(calibrations are write-once; use a fresh id)"
            )
        grp = cal.create_group(calibration_id, track_order=True)
        for name, poly in (
            ("ref_to_moving", reg_map.ref_to_moving),
            ("moving_to_ref", reg_map.moving_to_ref),
        ):
            sub = grp.create_group(name, track_order=True)
            sub.create_dataset("a", data=np.asarray(poly.a, dtype=np.float64))
            sub.create_dataset("b", data=np.asarray(poly.b, dtype=np.float64))
            sub.create_dataset("norm_xy", data=np.asarray(poly.norm_xy, dtype=np.float64))
            sub.create_dataset("norm_uv", data=np.asarray(poly.norm_uv, dtype=np.float64))
        grp.attrs["reference_channel"] = reg_map.reference_channel
        grp.attrs["moving_channel"] = reg_map.moving_channel
        grp.attrs["rms_residual"] = reg_map.rms_residual
        grp.attrs["n_control_points"] = reg_map.n_control_points
        grp.attrs["gate_px"] = reg_map.gate_px
        grp.attrs["degree"] = reg_map.degree
        grp.attrs["low_confidence"] = bool(reg_map.low_confidence)
        grp.attrs["source"] = np.array(reg_map.source, dtype=str_dt)
        grp.attrs["provenance_json"] = np.array(
            _provenance_to_json(reg_map.provenance), dtype=str_dt
        )
        _write_geometry_attrs(grp, "reference_geometry", reg_map.reference_geometry)
        _write_geometry_attrs(grp, "moving_geometry", reg_map.moving_geometry)
    return f"/{_CALIBRATION_GROUP}/{calibration_id}"


def read_calibration(project_path: str | Path, calibration_id: str) -> RegistrationMap:
    """Read a calibration from ``/calibration/<calibration_id>`` (see [`write_calibration`][])."""
    import h5py  # noqa: PLC0415

    project_path = Path(project_path)
    with h5py.File(project_path, "r") as f:
        try:
            grp = f[f"{_CALIBRATION_GROUP}/{calibration_id}"]
        except KeyError as exc:
            raise KeyError(f"no calibration '{calibration_id}' in {project_path}") from exc
        polys = {}
        for name in ("ref_to_moving", "moving_to_ref"):
            sub = grp[name]
            polys[name] = PolyTransform2D(
                a=np.asarray(sub["a"], dtype=np.float64),
                b=np.asarray(sub["b"], dtype=np.float64),
                norm_xy=np.asarray(sub["norm_xy"], dtype=np.float64),
                norm_uv=np.asarray(sub["norm_uv"], dtype=np.float64),
            )
        return RegistrationMap(
            reference_channel=int(grp.attrs["reference_channel"]),
            moving_channel=int(grp.attrs["moving_channel"]),
            ref_to_moving=polys["ref_to_moving"],
            moving_to_ref=polys["moving_to_ref"],
            rms_residual=float(grp.attrs["rms_residual"]),
            n_control_points=int(grp.attrs["n_control_points"]),
            gate_px=float(grp.attrs["gate_px"]),
            degree=int(grp.attrs["degree"]),
            source=_attr_str(grp.attrs["source"]),
            reference_geometry=_read_geometry_attrs(grp, "reference_geometry"),
            moving_geometry=_read_geometry_attrs(grp, "moving_geometry"),
            provenance=_provenance_from_json(_attr_str(grp.attrs["provenance_json"])),
        )


def _attr_str(value: Any) -> str:
    """Normalise an HDF5 string attribute (str or bytes) to ``str``."""
    return value.decode("utf-8") if isinstance(value, bytes) else str(value)


def _write_geometry_attrs(grp: Any, prefix: str, geom: ChannelGeometry | None) -> None:
    if geom is None:
        grp.attrs[f"{prefix}_present"] = False
        return
    grp.attrs[f"{prefix}_present"] = True
    grp.attrs[f"{prefix}_has_crop"] = geom.crop is not None
    if geom.crop is not None:
        grp.attrs[f"{prefix}_crop"] = np.asarray(geom.crop, dtype=np.int64)
    grp.attrs[f"{prefix}_rotation_deg"] = int(geom.rotation_deg)
    grp.attrs[f"{prefix}_flip"] = np.asarray(geom.flip, dtype=np.int64)


def _read_geometry_attrs(grp: Any, prefix: str) -> ChannelGeometry | None:
    if not bool(grp.attrs[f"{prefix}_present"]):
        return None
    crop = None
    if bool(grp.attrs[f"{prefix}_has_crop"]):
        crop = tuple(np.asarray(grp.attrs[f"{prefix}_crop"], dtype=np.int64).tolist())
    return ChannelGeometry(
        crop=crop,
        rotation_deg=int(grp.attrs[f"{prefix}_rotation_deg"]),
        flip=tuple(np.asarray(grp.attrs[f"{prefix}_flip"], dtype=np.int64).tolist()),
    )
