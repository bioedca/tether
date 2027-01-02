# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""The ``map`` service command: a channel map file made from a bead video or image.

[`MapCreateRequest`][] holds what ``tether map create`` takes on its command line, with
the same defaults; [`run`][] makes the map with
[`tether.imaging.beadmap.bead_map_from_file`][] and saves it with
[`tether.imaging.map_asset.save_map_asset`][], with the channel layout, the optics text
and the pixel size the request gives (#916). The saved ``.npz`` is the file that
``tether extract --map`` applies to a later movie (#353). The application's
calibration action runs this same command, so the two cannot drift (ADR-0100).

``tether map create`` also writes the map's report beside it (#918): ``<name>.json``
and ``<name>.png`` for ``<name>.npz``, the evidence an acceptance of the map records.
With ``accept`` a person accepts the map in ``project``; in a recipe run a ``map.accept``
policy accepts it (ADR-0102). Either way one ``map.accept`` row of
``/settings/approvals`` records it, with the map id as its subject
([`tether.project.approvals`][]), as an acceptance in the application does. The mapping
page of the application runs this same command for each fit, with the same report, and
[`accept_map`][] for an acceptance in the open project (#917).

[`MapCheckRequest`][] (``tether map check``) runs the reuse check of #916 on a map and a
movie, as extraction runs it; [`MapShowRequest`][] (``tether map show``) reads a map's
record. The imaging stack is imported when a command runs, not when this module is
imported.
"""

from __future__ import annotations

import contextlib
import dataclasses
import hashlib
import json
import math
import os
from pathlib import Path
from typing import TYPE_CHECKING, Any, ClassVar

from tether.services.base import CommandFailed, Request, RequestRefused

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable, Iterator

    import numpy as np

    from tether.imaging.beadmap import BeadEvidence
    from tether.imaging.map_asset import MapAsset
    from tether.project.approvals import Approval
    from tether.project.core import Project
    from tether.services.recipe import ApprovalGate

__all__ = [
    "EVIDENCE_COLORS",
    "MAP_ACCEPT",
    "RESIDUAL_SCALE",
    "MapCheckRequest",
    "MapCheckResult",
    "MapCreateRequest",
    "MapCreateResult",
    "MapShowRequest",
    "MapShowResult",
    "accept_map",
    "bead_frame_count",
    "bead_image",
    "channel_rectangles",
    "current_names",
    "is_accepted",
    "map_summary",
    "pair_names",
    "report_paths",
    "run",
    "run_check",
    "run_show",
]

#: The approval step of a map (ADR-0102 §1).
MAP_ACCEPT = "map.accept"

#: The colors of the bead evidence on the bead image, in the report and on the mapping page:
#: they differ for a reader with a color vision deficiency too (the Okabe-Ito colors, #917).
#: The bead image is dark in every theme, so they do not follow the theme. ``ground`` is the
#: background of the legend, and ``text`` its words and the mark of a selected pair.
EVIDENCE_COLORS: dict[str, str] = {
    "donor": "#56b4e9",
    "acceptor": "#e69f00",
    "residual": "#f0e442",
    "removed": "#cc79a7",
    "ground": "#202020",
    "text": "#ffffff",
}
#: How many times its length the residual of a pair is drawn, in the report and on the page.
RESIDUAL_SCALE = 20.0


@dataclasses.dataclass(frozen=True, kw_only=True)
class MapCreateRequest(Request):
    """Make a channel map file from a bead video or one bead image.

    The fields are the options of ``tether map create`` (``docs/cli.md``) under their
    ``argparse`` destination names, with the same defaults. ``frame_start`` and
    ``frame_stop`` are the 0-based half-open frame range of a video, given together or
    not at all (``None`` = every frame); with an image both stay ``None`` and
    ``projection`` stays ``"max"``. ``optics`` is the user's text for the optics
    (objective, filters, camera, binning) and ``pixel_size_um`` the camera pixel size in
    micrometres (``None`` = not known); both go into the map file, and the reuse check
    compares them with a later movie's (#916). ``frame_steps`` is the map's default frame
    steps in their text form (#1435), such as ``"rotate 90"``, or ``None`` for no default.
    ``donor_side`` is the donor half: ``"left"`` or ``"right"`` of a side-by-side frame,
    ``"top"`` or ``"bottom"`` of a stacked one. ``detection_mode`` and
    ``detection_threshold`` are those of ``tether extract``. ``removed_pairs`` names each
    bead pair that a person left out of the fit by its donor position, ``"X,Y"`` in pixels
    of the donor channel ([`pair_key`][tether.imaging.beadmap.pair_key]). The name means the
    nearest matched pair within the pairing tolerance (2 px, PRD §11.2); one with no pair
    there changes nothing (#917), and with ``accept`` the acceptance is not recorded (#2349).

    ``project`` is the ``.tether`` project that records the map's acceptance. With
    ``accept`` the person ``by`` accepts the map there (``None`` reads the name as
    [`default_labeler`][tether.project.labels.default_labeler] does). In a recipe run
    ``accept`` stays false and the step's ``map.accept`` policy decides; without
    ``project`` nothing is accepted.
    """

    COMMAND: ClassVar[str] = "map"
    VERSION: ClassVar[int] = 1
    PATH_FIELDS: ClassVar[tuple[str, ...]] = ("source", "output", "project")
    # A recipe run stores the step's job in the project that records the acceptance, so
    # Save as recipe keeps the step and an approval of its stop names the recipe (#1536).
    PROJECT_FIELD: ClassVar[str | None] = "project"

    source: str
    output: str
    overwrite: bool = False
    frame_start: int | None = None
    frame_stop: int | None = None
    projection: str = "max"
    donor_side: str = "left"
    rms_gate: float = 0.5
    optics: str = ""
    pixel_size_um: float | None = None
    frame_steps: str | None = None
    detection_mode: str = "wavelet"
    detection_threshold: float | None = None
    removed_pairs: tuple[str, ...] = ()
    project: str | None = None
    accept: bool = False
    by: str | None = None


@dataclasses.dataclass(frozen=True)
class MapCreateResult:
    """The outcome of a ``map`` command: the files written and the map's quality record.

    ``report`` and ``report_png`` are the map's report; ``accepted_by`` is ``"person"``
    or ``"policy"`` when an acceptance was recorded, else ``""``. ``evidence`` holds the
    spots, the pairs and their residuals of the fit (#917); it is ``None`` when a resumed
    recipe run went on with the map that was there and fitted nothing.
    """

    path: Path
    rms_residual: float
    n_pairs: int
    coverage: float
    low_confidence: bool
    source_id: str
    map_id: str = ""
    report: Path | None = None
    report_png: Path | None = None
    accepted_by: str = ""
    evidence: BeadEvidence | None = None


def report_paths(output: str | os.PathLike[str]) -> tuple[Path, Path]:
    """Return the JSON and PNG report paths of the map file ``output``: beside it, same stem."""
    path = Path(output)
    return path.with_suffix(".json"), path.with_suffix(".png")


def run(request: MapCreateRequest, *, approvals: Any = None) -> MapCreateResult:
    """Run *request*; raise [`CommandFailed`][tether.services.base.CommandFailed] on a user error.

    The map is written to a sibling temporary file and moved into place in one step, so
    a failed run leaves no partial file and an existing map is replaced only by a
    complete one (and only with ``overwrite``). Without ``overwrite`` the move never
    replaces a file, so a map another session saves at ``output`` while this one is
    fitted is kept, and this run is refused. A map over the RMS gate is still saved:
    it carries its low-confidence verdict, as the native fit does (§7.1). The report
    ([`report_paths`][]) is moved into place after the map, by the same rule. With
    ``accept`` and a removed pair that the fit does not have, both are written for the
    person to look at, and the run then fails with no acceptance recorded (#2349).

    An ``overwrite`` replacement holds the output's writer lock
    ([`publish_lock`][tether.project.lock.publish_lock]) as ``tether extract
    --overwrite`` does, so it is refused while another writer holds that lock.

    ``approvals`` is the gate of a recipe run (ADR-0102): with ``project`` set, the
    step's ``map.accept`` policy decides, and with no policy the run stops
    ([`ApprovalStop`][tether.services.recipe.ApprovalStop]) once the map and its report
    are written. A resumed run finds the map at ``output`` and goes on from it, without
    fitting again, once it is accepted; with ``overwrite`` too, when the run resumes the
    attempt that stopped at that map (``ApprovalGate.stopped_at``, #1536). That check and
    the resume use one read of ``output``, and a stopped map that was replaced since fails
    the run rather than being fitted again (#1618), as does one removed after that check
    (#1639).
    """
    import warnings
    from uuid import uuid4

    import tether
    from tether.imaging.beadmap import BeadMapError, bead_channel_layout, bead_map_from_file
    from tether.imaging.calibrate import MapFileError, OverGateRegistrationWarning
    from tether.imaging.map_asset import MapAsset, load_map_asset, save_map_asset
    from tether.imaging.recipe import ChannelRecipe, ChannelRecipeError
    from tether.project.lock import LockError, publish_lock

    output = Path(request.output)
    report, png = report_paths(output)
    if output.suffix.lower() != ".npz":
        raise CommandFailed(f"the map file must end in .npz, got {output.name!r}")
    gate = approvals if request.project else None
    actor = _check_acceptance(request, approvals)
    # One read of the output both decides the resume and is what it goes on with (#1618).
    stopped = _resumes_stop(request, gate, output) if request.overwrite else None
    if stopped is not None and not output.exists():
        # The stopped map was found, so the run never fits again: a new fit would give a
        # new map id in place of the one a person was asked to review (#1639).
        raise CommandFailed(
            f"the map at {output}, {stopped[1].map_id}, the map this run stopped at, was "
            "removed since the stop check; the run does not fit again"
        )
    if stopped is not None or (output.exists() and not request.overwrite):
        if gate is None:
            raise CommandFailed(f"output exists: {output} (use --overwrite)")
        if stopped is not None:
            content, asset = stopped
        else:
            try:  # a resumed recipe run: the map of the stopped run is at output
                content = output.read_bytes()
                asset = load_map_asset(output, content=content)
            except (MapFileError, OSError) as exc:
                raise CommandFailed(f"output exists: {output}: {exc}") from exc
        # Only a map this very request made, with its own report, is the stopped run's.
        differs = _differs(asset, request, output, report)
        if differs:
            raise CommandFailed(
                f"output exists: {output} (use --overwrite); it is not the map of this "
                f"request: {differs}"
            )
        digest = hashlib.sha256(content).hexdigest()
        accepted = _accept(request, asset, report, gate=gate, actor=actor, map_sha256=digest)
        return _result(asset, output, report, png, accepted)
    for path in (report, png):
        if path.exists() and not request.overwrite:
            raise CommandFailed(f"the map's report exists: {path} (use --overwrite)")
    if (request.frame_start is None) != (request.frame_stop is None):
        raise CommandFailed("--frames takes a start and a stop; pass both or neither")
    if request.pixel_size_um is not None and not request.pixel_size_um > 0:
        raise CommandFailed(f"--pixel-size must be > 0, got {request.pixel_size_um}")
    try:
        frame_steps = (
            None if request.frame_steps is None else ChannelRecipe.parse(request.frame_steps)
        )
    except ChannelRecipeError as exc:
        raise CommandFailed(f"--frame-steps {request.frame_steps!r}: {exc}") from exc
    frames = None if request.frame_start is None else (request.frame_start, request.frame_stop)
    token = uuid4().hex
    tmp = output.with_name(f"{output.stem}.{token}.tmp.npz")
    tmp_report = output.with_name(f"{output.stem}.{token}.tmp.json")
    tmp_png = output.with_name(f"{output.stem}.{token}.tmp.png")
    try:
        with warnings.catch_warnings():
            # The verdict is reported once, in the result; mute the library's warning.
            warnings.simplefilter("ignore", OverGateRegistrationWarning)
            result = bead_map_from_file(
                request.source,
                frames=frames,
                projection=request.projection,
                donor_side=request.donor_side,
                detection_mode=request.detection_mode,
                detection_threshold=request.detection_threshold,
                removed_pairs=request.removed_pairs,
                gate_px=request.rms_gate,
                on_over_gate="warn",
                app_version=tether.__version__,
            )
        # The layout that the bead map split the frame with goes with it (#915, #917).
        asset = MapAsset.from_registration_map(
            result.registration_map,
            channel_layout=bead_channel_layout(request.donor_side),
            optics=request.optics,
            pixel_size_um=request.pixel_size_um,
            app_version=tether.__version__,
            frame_steps=frame_steps,
        )
        written = save_map_asset(asset, tmp)
        digest = _sha256(written)
        _write_report(asset, digest, output.name, result.evidence, tmp_report, tmp_png)
        if request.overwrite:
            # One writer lock over the map and its report, so two replacing sessions
            # cannot leave one session's map beside the other's report.
            with publish_lock(output) as guard:
                for source, target in ((written, output), (tmp_report, report), (tmp_png, png)):
                    guard()  # refuses if the lock was taken over since it was acquired
                    os.replace(source, target)
        else:
            _publish(written, output, overwrite=False)
            try:
                _publish(tmp_report, report, overwrite=False)
                _publish(tmp_png, png, overwrite=False)
            except FileExistsError as exc:
                raise CommandFailed(
                    f"the map is written to {output}, but its report exists: {exc.filename}"
                ) from exc
    except FileExistsError as exc:  # another session made the file while this one fitted
        raise CommandFailed(f"output exists: {output} (use --overwrite)") from exc
    except (BeadMapError, LockError, OSError, ValueError) as exc:
        raise CommandFailed(str(exc)) from exc
    finally:
        for path in (tmp, tmp_report, tmp_png):
            path.unlink(missing_ok=True)
    if request.accept:
        _refuse_lost_pairs(request, result.evidence)
    accepted = _accept(request, asset, report, gate=gate, actor=actor, map_sha256=digest)
    made = _result(asset, output, report, png, accepted)
    return dataclasses.replace(made, evidence=result.evidence)


def bead_image(
    source: str | os.PathLike[str],
    *,
    frames: tuple[int, int] | None = None,
    projection: str = "max",
) -> np.ndarray:
    """Return the image that a map of the bead file ``source`` is made on, before any fit (#917).

    It is read as [`run`][] reads it. For a video, ``frames`` is the ``frame_start`` and the
    ``frame_stop`` of a [`MapCreateRequest`][] (``None`` = every frame) and ``projection`` its
    ``projection`` (#2762). Raises [`CommandFailed`][tether.services.base.CommandFailed] for a
    file that gives no map, and for frames that the video does not hold.
    """
    from tether.imaging.beadmap import BeadMapError, bead_image_from_file  # noqa: PLC0415

    try:
        return bead_image_from_file(source, frames=frames, projection=projection)
    except (BeadMapError, OSError, ValueError) as exc:
        raise CommandFailed(str(exc)) from exc


def bead_frame_count(source: str | os.PathLike[str]) -> int:
    """Return how many frames the bead file ``source`` holds, ``1`` for one image (#2762).

    For a file that [`bead_image`][] reads; only such a file has frames to choose.
    """
    import tifffile  # noqa: PLC0415

    try:
        with tifffile.TiffFile(source) as tif:
            shape = tif.series[0].shape
    except (OSError, ValueError, tifffile.TiffFileError) as exc:
        raise CommandFailed(f"could not read the bead file {Path(source).name}: {exc}") from exc
    return int(shape[0]) if len(shape) == 3 else 1


def channel_rectangles(
    donor_side: str, height: int, width: int
) -> dict[str, tuple[int, ...]] | None:
    """Return where a map puts the donor and the acceptor channel in a bead frame (#917).

    Each is ``(y1, x1, y2, x2)`` with 1-based inclusive bounds; ``None`` when the frame is too
    small to cut in two.
    """
    from tether.imaging.beadmap import bead_channel_layout  # noqa: PLC0415
    from tether.imaging.layout import ChannelLayoutError  # noqa: PLC0415

    try:
        donor, acceptor = bead_channel_layout(donor_side).rectangles(height, width)
    except ChannelLayoutError:
        return None
    return {"donor": donor, "acceptor": acceptor}


def pair_names(evidence: BeadEvidence) -> list[str]:
    """Return the name of each pair, as ``removed_pairs`` of a request takes it (#917)."""
    from tether.imaging.beadmap import pair_key  # noqa: PLC0415

    return [pair_key(position) for position in evidence.donor_pairs]


def current_names(
    evidence: BeadEvidence, names: Iterable[str]
) -> tuple[tuple[str, ...], tuple[str, ...]]:
    """Return ``names`` as the pairs of ``evidence`` are named now, and those not found (#917).

    A name from an earlier fit can be a little off the position of the same bead in this one
    ([`named_pairs`][tether.imaging.beadmap.named_pairs]). A name that finds its pair becomes
    the name of that pair; any other stays as it is, and is in the second tuple too. Of two
    names for one pair, the closest one finds it.
    """
    from tether.imaging.beadmap import named_pairs  # noqa: PLC0415

    names = set(names)
    found, now = (
        named_pairs(names, evidence.donor_pairs, tol=evidence.pair_tol),
        pair_names(evidence),
    )
    lost = names - found.keys()
    return tuple(sorted(lost | {now[index] for index in found.values()})), tuple(sorted(lost))


def is_accepted(project: str | os.PathLike[str], map_path: str | os.PathLike[str]) -> bool:
    """Return whether ``project`` records the map in the file ``map_path`` as accepted (#917).

    ``False`` too when there is no map in that file or the project cannot be read.
    """
    from tether.imaging.calibrate import MapFileError  # noqa: PLC0415
    from tether.imaging.map_asset import load_map_asset  # noqa: PLC0415
    from tether.project.approvals import find_approval  # noqa: PLC0415

    try:
        map_id = load_map_asset(Path(map_path)).map_id
        return find_approval(Path(project), MAP_ACCEPT, map_id) is not None
    except (MapFileError, OSError):
        return False


def accept_map(
    project: Project,
    map_path: str | os.PathLike[str],
    *,
    map_id: str,
    by: str | None = None,
    write_guard: Callable[[], None] | None = None,
) -> Approval:
    """Record that a person accepts the map file ``map_path`` in ``project``, and return it.

    For a caller that holds the writer lock of ``project``, as the application does for the
    open one (#917). The ``map.accept`` row is the one that ``accept`` of
    [`MapCreateRequest`][] writes: its subject is the map id, its evidence is the report
    beside the map, and the file and the report must still be one generation. ``map_id`` is
    the map that the person looked at: another map at ``map_path`` is refused. ``by`` is the
    person (``None`` reads the name as
    [`default_labeler`][tether.project.labels.default_labeler] does), and ``write_guard`` is
    the caller's check of its lock, run just before the write. Raises
    [`CommandFailed`][tether.services.base.CommandFailed] when nothing was recorded.
    """
    from tether.imaging.calibrate import MapFileError  # noqa: PLC0415
    from tether.imaging.map_asset import load_map_asset  # noqa: PLC0415
    from tether.project.approvals import record_approval  # noqa: PLC0415
    from tether.project.labels import default_labeler  # noqa: PLC0415
    from tether.project.lock import LockError  # noqa: PLC0415

    path = Path(map_path)
    report = report_paths(path)[0]
    try:
        content = path.read_bytes()
        found = load_map_asset(path, content=content).map_id
    except (MapFileError, OSError) as exc:
        raise CommandFailed(f"cannot read the map {path}: {exc}") from exc
    if found != map_id:
        raise CommandFailed(f"the map at {path} is {found}, not {map_id}; it was replaced")
    with _bound(path, report, hashlib.sha256(content).hexdigest()):
        try:
            if write_guard is not None:
                write_guard()
            return record_approval(
                project,
                step=MAP_ACCEPT,
                subject=map_id,
                by="person",
                actor=default_labeler() if by is None else by,
                report=report,
            )
        except (LockError, OSError, ValueError) as exc:
            raise CommandFailed(f"cannot record the acceptance in {project.path}: {exc}") from exc


def _resumes_stop(
    request: MapCreateRequest, gate: ApprovalGate | None, output: Path
) -> tuple[bytes, MapAsset] | None:
    """Return the read of ``output`` to go on from when this run resumes the stop at it.

    An ``overwrite`` step fits again, except when ``--resume`` goes on with the attempt
    that stopped at ``map.accept`` for that very map: fitting again would give a new map
    id and replace the evidence a person was asked to review (#1536). The output is read
    once, and the stopped subject is checked against that read, which the resume then
    goes on with: a second read could find a map another writer put there since (#1618).
    When the run's checkpoint keeps a stop at ``map.accept`` for another map, the map at
    ``output`` replaced the stopped one, and the run fails rather than fitting again.
    Return ``None`` when the run does not resume a stop at the map at ``output``.
    """
    from tether.imaging.calibrate import MapFileError  # noqa: PLC0415
    from tether.imaging.map_asset import load_map_asset  # noqa: PLC0415

    stopped_at = getattr(gate, "stopped_at", None)
    if stopped_at is None or not request.project or not output.exists():
        return None
    try:
        content = output.read_bytes()
        asset = load_map_asset(output, content=content)
    except (MapFileError, OSError):
        return None  # not a map this run can go on from; overwrite replaces it
    if stopped_at(request.project, MAP_ACCEPT, asset.map_id):
        return content, asset
    stop = getattr(gate, "stopped", None)
    if isinstance(stop, tuple) and len(stop) == 2 and stop[0] == MAP_ACCEPT:
        raise CommandFailed(
            f"the map at {output} is {asset.map_id}, not {stop[1]}, the map this run "
            "stopped at; it was replaced since the stop, so the run does not fit again"
        )
    return None


def _check_acceptance(request: MapCreateRequest, approvals: ApprovalGate | None) -> str:
    """Refuse an acceptance that cannot be recorded, before any work; return the person."""
    if request.accept and approvals is not None:
        raise RequestRefused("a recipe accepts a map only with a map.accept policy, not 'accept'")
    policy = getattr(getattr(approvals, "step", None), "policy", None)
    if not request.project and getattr(policy, "step", None) == MAP_ACCEPT:
        # The policy would have nowhere to record its approval; never drop it silently.
        raise RequestRefused(
            "a map.accept policy needs the step's project, which records the acceptance"
        )
    if request.accept and not request.project:
        raise RequestRefused("an acceptance needs the project that records it (--accept PROJECT)")
    if request.project and not request.accept and approvals is None:
        raise RequestRefused("a project records an acceptance only with 'accept' (--accept)")
    if request.project and not Path(request.project).is_file():
        raise RequestRefused(
            f"the project that records the acceptance is not a file: {request.project}"
        )
    if not request.accept:
        return ""
    from tether.project.labels import default_labeler  # noqa: PLC0415

    name = request.by if request.by is not None else default_labeler()
    if not name.strip():
        raise RequestRefused("an acceptance needs the name of the person (--by)")
    return name


def _refuse_lost_pairs(request: MapCreateRequest, evidence: BeadEvidence) -> None:
    """Refuse to accept a map that still holds a pair the person asked to remove (#2349)."""
    from tether.imaging.beadmap import pair_key  # noqa: PLC0415

    # One pair can be written in two ways ("12,7.5" and "12, 7.50"); the fit takes it once.
    lost = current_names(evidence, {pair_key(name) for name in request.removed_pairs})[1]
    if lost:
        raise CommandFailed(
            f"the map is written to {request.output}, but its acceptance is not recorded: "
            f"the fit has no matched pair to remove at {' or '.join(lost)}"
        )


def _accept(
    request: MapCreateRequest,
    asset: MapAsset,
    report: Path,
    *,
    gate: ApprovalGate | None,
    actor: str,
    map_sha256: str,
) -> str:
    """Record the map's acceptance as ``request`` asks; return ``person``, ``policy`` or ``""``.

    ``map_sha256`` is the sha256 of the bytes ``asset`` was read from or written as. The
    subject and the residual a policy reads come from ``asset``, so the approval is
    recorded only while the map at the output is still those very bytes and its report
    names them, checked and recorded under the output's writer lock, which every
    replacing ``map create`` takes (``_bound``).
    """
    from tether.services.recipe import ApprovalStop  # noqa: PLC0415

    project = request.project
    if not project or (gate is None and not request.accept):
        return ""
    subject = asset.map_id
    if gate is not None:
        policy = gate.decide(MAP_ACCEPT, subject, project=project, report=str(report))
        if policy is None:  # accepted already, by a person or an earlier run's policy
            _check_recorded(project, subject, Path(request.output), report, map_sha256)
            return ""
        rms = float(asset.registration_map.rms_residual)
        gate_px = float(policy.values["gate_px"])
        if not math.isfinite(rms):
            approve = policy.values["no_residual"] == "approve"
            found = "the map has no measured RMS residual"
        else:
            approve = rms <= gate_px or policy.otherwise == "flag"
            found = f"the map's RMS residual {rms:.3f} px is over the policy's {gate_px:g} px"
        if not approve:
            if policy.otherwise == "fail":
                raise CommandFailed(f"{found} (map.accept otherwise: fail)")
            raise ApprovalStop(
                MAP_ACCEPT, subject, project=project, report=str(report), reason=found
            )
    with _bound(Path(request.output), report, map_sha256):
        _record(project, subject, report, gate=gate, actor=actor)
    return "policy" if gate is not None else "person"


def _check_recorded(
    project: str, subject: str, output: Path, report: Path, map_sha256: str
) -> None:
    """Refuse to go on from an approval whose recorded evidence is not the report now there.

    An approval names the report files it was given with their sha256; the map at
    ``output`` and its report must still be those files, checked under the output's lock.
    """
    from tether.project.approvals import find_approval, report_files  # noqa: PLC0415

    approval = find_approval(project, MAP_ACCEPT, subject)
    recorded = {} if approval is None else dict(approval.report)
    with _bound(output, report, map_sha256):
        try:
            current = report_files(report)
        except ValueError as exc:  # pragma: no cover - _bound has just read the report
            raise CommandFailed(f"the approved report cannot be read: {exc}") from exc
    changed = sorted(
        name for name in set(recorded) | set(current) if recorded.get(name) != current.get(name)
    )
    if changed:
        raise CommandFailed(
            f"the map {subject} was approved on other evidence: {', '.join(changed)} "
            "changed since; approve it again on the report now there"
        )


@contextlib.contextmanager
def _bound(output: Path, report: Path, map_sha256: str) -> Iterator[None]:
    """Hold ``output``'s writer lock while the map and its report are still this snapshot.

    Raises [`CommandFailed`][tether.services.base.CommandFailed] when the lock is held by
    another writer, or when the map at ``output`` is not the bytes ``map_sha256`` names
    or its report names other bytes: another session replaced one of them.
    """
    from tether.project.lock import LockError, publish_lock  # noqa: PLC0415

    try:
        with publish_lock(output) as guard:
            guard()
            if (
                _sha256(output) != map_sha256
                or _report_map_sha256(report) != map_sha256
                or _png_differs(report)
            ):
                raise CommandFailed(
                    f"the map at {output} or its report {report} is no longer the one this "
                    "run checked; another session replaced it, so the acceptance is not "
                    "recorded"
                )
            yield
    except (LockError, OSError) as exc:
        raise CommandFailed(f"cannot hold the map {output} for the acceptance: {exc}") from exc


def _report_value(report: Path, key: str) -> str | None:
    """Return the text ``key`` of a map report, or ``None`` when it cannot be read."""
    try:
        value = json.loads(report.read_text(encoding="utf-8")).get(key)
    except (OSError, ValueError, AttributeError):
        return None
    return value if isinstance(value, str) else None


def _report_map_sha256(report: Path) -> str | None:
    """Return the ``map_sha256`` a map report names, or ``None`` when it cannot be read."""
    return _report_value(report, "map_sha256")


def _png_differs(report: Path) -> bool:
    """Whether the PNG beside ``report`` is missing or is not the one the report names."""
    png = report.with_suffix(".png")
    try:
        return _report_value(report, "png_sha256") != _sha256(png)
    except OSError:
        return True


def _differs(asset: MapAsset, request: MapCreateRequest, output: Path, report: Path) -> str:
    """Name what makes the map at ``output`` not the one ``request`` makes, or ``""``.

    The map must come from the same bead file (its sha256), with the same frames,
    projection, donor side, detection, removed pairs, RMS gate, optics, pixel size and
    frame steps, and its report must name that very map file.
    """
    from tether.imaging.beadmap import BeadMapError, pair_key  # noqa: PLC0415
    from tether.imaging.recipe import ChannelRecipe, ChannelRecipeError  # noqa: PLC0415

    try:
        source_id = f"sha256:{_sha256(Path(request.source))}"
    except OSError as exc:
        return f"the bead file cannot be read: {exc}"
    try:
        steps = None if request.frame_steps is None else ChannelRecipe.parse(request.frame_steps)
    except ChannelRecipeError:
        return "the frame steps differ"
    try:
        removed = sorted({pair_key(name) for name in request.removed_pairs})
    except BeadMapError as exc:
        return str(exc)
    settings = asset.registration_map.provenance.get("bead_settings")
    settings = settings if isinstance(settings, dict) else {}
    detection = (settings.get("detection_mode"), settings.get("detection_threshold"))
    prov = asset.registration_map.provenance.get("bead_source")
    bead = prov if isinstance(prov, dict) else {}
    if bead.get("kind") == "video":
        start = 0 if request.frame_start is None else request.frame_start
        stop = bead.get("n_frames") if request.frame_stop is None else request.frame_stop
        frames_differ = (bead.get("frame_start"), bead.get("frame_stop")) != (start, stop)
        frames_differ = frames_differ or bead.get("projection") != request.projection
    else:
        frames_differ = request.frame_start is not None or request.projection != "max"
    layout = asset.channel_layout
    checks = (
        (source_id not in asset.source_ids, "the bead file differs"),
        (frames_differ, "the frames or the projection differ"),
        (layout is None or layout.donor != request.donor_side, "the donor side differs"),
        (
            detection != (request.detection_mode, request.detection_threshold),
            "the detection method or threshold differs",
        ),
        # A map from before #917 names no removed pairs, and none were.
        ((settings.get("removed_pairs") or []) != removed, "the removed pairs differ"),
        (float(asset.registration_map.gate_px) != request.rms_gate, "the RMS gate differs"),
        (asset.optics != request.optics, "the optics differ"),
        (asset.pixel_size_um != request.pixel_size_um, "the pixel size differs"),
        (str(asset.frame_steps) != str(steps), "the frame steps differ"),
        (_report_map_sha256(report) != _sha256(output), "its report does not name it"),
        (_png_differs(report), "its PNG is missing or is not the one its report names"),
    )
    return "; ".join(reason for failed, reason in checks if failed)


def _record(
    project_path: str, subject: str, report: Path, *, gate: ApprovalGate | None, actor: str
) -> None:
    """Append the ``map.accept`` row to ``project_path`` under its writer lock."""
    from tether.project.approvals import record_approval  # noqa: PLC0415
    from tether.project.core import Project  # noqa: PLC0415
    from tether.project.lock import LockError  # noqa: PLC0415

    try:
        project = Project.open(project_path)
        project.acquire_lock()
    except (LockError, OSError, ValueError) as exc:
        raise CommandFailed(f"cannot record the acceptance in {project_path}: {exc}") from exc
    try:
        if gate is not None:
            gate.record(project, step=MAP_ACCEPT, subject=subject, report=str(report))
        else:
            record_approval(
                project, step=MAP_ACCEPT, subject=subject, by="person", actor=actor, report=report
            )
    except (LockError, OSError, ValueError) as exc:
        raise CommandFailed(f"cannot record the acceptance in {project_path}: {exc}") from exc
    finally:
        project.release_lock()


def _result(
    asset: MapAsset, output: Path, report: Path, png: Path, accepted_by: str
) -> MapCreateResult:
    reg_map = asset.registration_map
    quality = asset.quality or {}
    return MapCreateResult(
        path=output,
        rms_residual=float(reg_map.rms_residual),
        n_pairs=int(quality.get("n_pairs", reg_map.n_control_points)),
        coverage=float(quality.get("coverage", math.nan)),
        low_confidence=bool(reg_map.low_confidence),
        source_id=asset.source_ids[0] if asset.source_ids else "",
        map_id=asset.map_id,
        report=report,
        report_png=png,
        accepted_by=accepted_by,
    )


def _number(value: float) -> float | None:
    """``value`` for JSON: a number, or ``None`` for one that is not finite."""
    return float(value) if math.isfinite(value) else None


def map_summary(asset: MapAsset) -> dict[str, Any]:
    """Return what ``tether map show`` prints and the map report holds: the map's record.

    It is [`MapAsset.record`][tether.imaging.map_asset.MapAsset.record] with the quality
    record, the RMS residual and its gate, the low-confidence verdict, the number of
    control points, the channel geometry and the Tether version that saved the map. A
    residual that is not a number (an imported ``.tmap`` without control points) is
    ``null``. The transform itself is not in it.
    """
    from tether.imaging.recipe import ChannelRecipe  # noqa: PLC0415

    reg_map = asset.registration_map
    geometry = asset.geometry
    return {
        **asset.record(),
        "app_version": asset.app_version,
        "rms_residual": _number(float(reg_map.rms_residual)),
        "gate_px": _number(float(reg_map.gate_px)),
        "low_confidence": bool(reg_map.low_confidence),
        "n_control_points": int(reg_map.n_control_points),
        "geometry": None
        if geometry is None
        else {
            "donor": str(ChannelRecipe.from_geometry(geometry[0])),
            "acceptor": str(ChannelRecipe.from_geometry(geometry[1])),
        },
        "quality": asset.quality,
    }


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as fh:
        for block in iter(lambda: fh.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def _draw_evidence(axes: Any, evidence: BeadEvidence) -> None:
    """Draw the bead image with the spots, the pairs and the residuals, as the page shows them."""
    import numpy as np  # noqa: PLC0415
    from matplotlib.collections import LineCollection  # noqa: PLC0415

    frame = np.asarray(evidence.image, dtype=np.float64)
    low, high = np.percentile(frame, [1, 99.5]) if frame.size else (0.0, 1.0)
    axes.imshow(frame, cmap="gray", vmin=low, vmax=max(high, low + 1e-9), origin="upper")
    axes.set_axis_off()
    for channel, spots, pairs in (
        ("donor", evidence.donor_spots, evidence.donor_pairs),
        ("acceptor", evidence.acceptor_spots, evidence.acceptor_pairs),
    ):
        color = EVIDENCE_COLORS[channel]
        x, y = evidence.in_frame(channel, spots).T
        axes.scatter(x, y, s=8, marker=".", color=color, linewidths=0, label=f"{channel} spot")
        x, y = evidence.in_frame(channel, pairs[evidence.used]).T
        ring = {"facecolors": "none", "edgecolors": color, "linewidths": 0.5}
        axes.scatter(x, y, s=16, **ring, label=f"{channel} spot of a pair")
        if not evidence.used.all():
            x, y = evidence.in_frame(channel, pairs[~evidence.used]).T
            label = "removed pair" if channel == "acceptor" else None
            removed = EVIDENCE_COLORS["removed"]
            axes.scatter(x, y, s=16, marker="x", color=removed, linewidths=0.6, label=label)
    start, end = evidence.residual_lines(RESIDUAL_SCALE)
    lines = np.stack([start, end], axis=1)[evidence.used]
    label = f"pair residual, {RESIDUAL_SCALE:g} times as long"
    # Over the image and under the dots, or a line hides the dot that it ends on.
    residual = {"colors": EVIDENCE_COLORS["residual"], "linewidths": 0.7, "zorder": 0.5}
    axes.add_collection(LineCollection(lines, **residual, label=label))
    axes.legend(
        fontsize=5.5,
        ncols=3,
        loc="upper center",
        bbox_to_anchor=(0.5, 0.0),
        facecolor=EVIDENCE_COLORS["ground"],
        framealpha=1.0,
        labelcolor=EVIDENCE_COLORS["text"],
    )


def _draw_report(
    asset: MapAsset, summary: dict[str, Any], name: str, evidence: BeadEvidence, png_path: Path
) -> None:
    """Draw the PNG of the map's report: the pairs on the bead image, and residuals."""
    from matplotlib.figure import Figure  # noqa: PLC0415

    figure = Figure(figsize=(9.0, 4.2), dpi=150)
    left, right = figure.subplots(1, 2, width_ratios=(2, 1))
    _draw_evidence(left, evidence)
    left.set_title(f"{name}: {asset.map_id}", fontsize=8)
    residuals = [r for r in (asset.quality or {}).get("pair_residuals") or [] if math.isfinite(r)]
    gate = summary["gate_px"]
    upper = max([*residuals, gate or 0.0, 1e-3]) * 1.05
    right.hist(residuals, bins=max(5, min(30, len(residuals))), range=(0.0, upper), color="0.4")
    if gate is not None:
        right.axvline(gate, color="tab:red", lw=1, label=f"gate {gate:g} px")
        right.legend(fontsize=7, frameon=False)
    rms = summary["rms_residual"]
    rms_text = "no residual" if rms is None else f"RMS {rms:.3f} px"
    right.set_title(f"{rms_text}, {summary['n_control_points']} pair(s)", fontsize=8)
    right.set_xlabel("pair residual (px)", fontsize=8)
    right.set_ylabel("pairs", fontsize=8)
    right.tick_params(labelsize=7)
    figure.tight_layout()
    figure.savefig(png_path, format="png", metadata={"Software": None})


def _write_report(
    asset: MapAsset,
    map_sha256: str,
    name: str,
    evidence: BeadEvidence,
    json_path: Path,
    png_path: Path,
) -> None:
    """Write the map's JSON report and its PNG."""
    from tether.services.plots import matplotlib_defaults  # noqa: PLC0415

    summary = map_summary(asset)
    with matplotlib_defaults():  # no matplotlibrc file changes the PNG (#2701)
        _draw_report(asset, summary, name, evidence, png_path)
    # The JSON names the map and the PNG by their bytes, so the three are one generation.
    data = {
        "report": "tether-map",
        "version": 1,
        "map_file": name,
        "map_sha256": map_sha256,
        "png_file": Path(name).with_suffix(".png").name,
        "png_sha256": _sha256(png_path),
    }
    data.update(summary)
    json_path.write_text(json.dumps(data, indent=2, allow_nan=False) + "\n", encoding="utf-8")


def _publish(written: Path, output: Path, *, overwrite: bool) -> None:
    """Move the complete map file *written* to *output*; without *overwrite*, never replace.

    ``os.replace`` replaces a file at *output* in one step, under *output*'s writer
    lock ([`publish_lock`][tether.project.lock.publish_lock]). Without *overwrite* a
    hard link is made instead, which fails with [`FileExistsError`][] if *output*
    exists, also when it appeared after the first check. Where the file system has no
    hard links, the bytes are copied to a file opened with ``"xb"``, which refuses an
    existing file the same way. That copy runs under the same lock, taken before the
    file is made, so a failed copy can remove its own file without writing anything
    first (the lock's files exist before a full disk can refuse them), and no
    replacement can land between its check and its removal (#1240).
    """
    from tether.project.lock import publish_lock

    if overwrite:
        with publish_lock(output) as guard:
            guard()  # refuses if the lock was taken over since it was acquired
            os.replace(written, output)
        return
    try:
        os.link(written, output)
        return
    except FileExistsError:
        raise
    except OSError:  # no hard links here (a FAT drive, some network shares)
        pass
    with publish_lock(output):
        f = open(output, "xb")  # noqa: SIM115 - FileExistsError if another session made it
        made = os.fstat(f.fileno())  # which file is this call's, for the cleanup below
        try:
            with f:  # the close flushes, and a failed flush is a failed write
                f.write(written.read_bytes())
        except BaseException:
            _unlink_if_made(output, made)
            raise


def _unlink_if_made(output: Path, made: os.stat_result) -> None:
    """Remove *output* only while it is still the file this call created.

    The caller holds *output*'s writer lock, which an ``--overwrite`` publish holds
    across its ``os.replace``, so that replacement cannot land between this check and
    the removal. The removal writes nothing, so it still runs on a full disk.
    """
    try:
        if os.path.samestat(os.stat(output), made):
            output.unlink()
    except FileNotFoundError:
        pass


# --- tether map check and tether map show (#918) -------------------------------------


@dataclasses.dataclass(frozen=True, kw_only=True)
class MapCheckRequest(Request):
    """Check whether the map file ``map_path`` may register ``movie`` (the reuse check, #916).

    The checks are the ones ``tether extract --map`` runs: the movie's frames, after its
    frame steps, must hold the map's channel geometry
    ([`check_frame_fits`][tether.imaging.recipe.check_frame_fits]); the movie's pixel size,
    read from its file, is compared with the map's, and ``optics`` (the movie's optics
    text, as ``--optics`` of ``tether extract``) with the map's. ``confirm_optics``
    confirms an optics text that differs, as ``--confirm-optics`` does. ``frame_steps``
    is the movie's own frame steps in their text form, as ``tether extract
    --frame-steps`` gives them; ``None`` uses the map's default steps, as extraction does.
    """

    COMMAND: ClassVar[str] = "map check"
    VERSION: ClassVar[int] = 1
    PATH_FIELDS: ClassVar[tuple[str, ...]] = ("map_path", "movie")

    map_path: str
    movie: str
    optics: str | None = None
    confirm_optics: bool = False
    frame_steps: str | None = None


@dataclasses.dataclass(frozen=True)
class MapCheckResult:
    """The verdict of a ``map check``: ``usable``, and each difference the check found.

    ``refusals`` refuse the map; ``warnings`` are optics differences, which refuse it
    unless ``optics_confirmed``; ``not_compared`` names each field one side does not know.
    """

    map_id: str
    usable: bool
    refusals: tuple[str, ...]
    warnings: tuple[str, ...]
    not_compared: tuple[str, ...]
    optics_confirmed: bool
    movie_pixel_size_um: float | None

    def problem(self) -> str | None:
        """Return why the map may not register the movie, or ``None`` when it may (#2654)."""
        if self.usable:
            return None
        return "; ".join(self.refusals) or "the optics differ and are not confirmed"


def run_check(request: MapCheckRequest) -> MapCheckResult:
    """Run the reuse check on the map and the movie of *request*.

    Raises [`CommandFailed`][tether.services.base.CommandFailed] when the map or the movie
    cannot be read. A map that may not be used is a result, not an error.
    """
    from tether.imaging.calibrate import MapFileError  # noqa: PLC0415
    from tether.imaging.map_asset import MapFacts, check_map_reuse, load_map_asset  # noqa: PLC0415
    from tether.imaging.recipe import (  # noqa: PLC0415
        ChannelRecipe,
        ChannelRecipeError,
        check_frame_fits,
        frame_view_shape,
    )
    from tether.project.extract import _is_pair_map  # noqa: PLC0415, PLC2701

    try:
        steps = None if request.frame_steps is None else ChannelRecipe.parse(request.frame_steps)
    except ChannelRecipeError as exc:
        raise CommandFailed(f"--frame-steps {request.frame_steps!r}: {exc}") from exc
    try:
        asset = load_map_asset(request.map_path)
    except MapFileError as exc:
        raise CommandFailed(str(exc)) from exc
    try:
        pixel_size, height, width = _movie_facts(request.movie)
    except Exception as exc:  # noqa: BLE001 - any reader refusal is "cannot be read"
        raise CommandFailed(f"cannot read the movie {request.movie}: {exc}") from exc
    # The movie carries no layout or geometry of its own: extraction splits it with the map's.
    check = check_map_reuse(
        asset.facts(), MapFacts(pixel_size_um=pixel_size, optics=request.optics or "")
    )
    refusals = list(check.refusals)
    # Extraction splits the frames after their steps (the movie's own, else the map's
    # default) at the map's geometry, and refuses frames that cannot hold it (#887, #910).
    steps = steps if steps is not None else asset.frame_steps
    geometry = asset.geometry
    if geometry is None:
        refusals.append("the map has no channel geometry, so it cannot split the movie")
    elif _is_pair_map(asset.registration_map):
        # Extraction refuses this map for one movie: its channels are two files (#909),
        # also when the recipes of its native fit made the two geometries differ (#1436).
        refusals.append(
            "the map was made for a movie pair (donor and acceptor in two files) and this "
            "is one movie"
        )
    else:
        try:
            if steps is not None:
                height, width = frame_view_shape(steps, height, width)
            check_frame_fits(height, width, *geometry)
        except ChannelRecipeError as exc:
            refusals.append(f"frame size: {exc}")
    confirmed = bool(check.warnings) and request.confirm_optics
    return MapCheckResult(
        map_id=asset.map_id,
        usable=not refusals and (not check.warnings or confirmed),
        refusals=tuple(refusals),
        warnings=check.warnings,
        not_compared=check.not_compared,
        optics_confirmed=confirmed,
        movie_pixel_size_um=pixel_size,
    )


def _movie_facts(path: str) -> tuple[float | None, int, int]:
    """Return the pixel size and the frame height and width of the movie at ``path``.

    They come from the movie's adapter, as
    [`open_extraction_movie`][tether.io.frames.open_extraction_movie] reads them, but no
    frame is read: the reuse check needs only the metadata and the frame shape, so a
    container that extraction would copy to a temporary file (ND2, CZI) is not copied
    (#1536). A movie of a container that extraction does not read is refused, as
    extraction refuses it.
    """
    from tether.io.adapters import UnsupportedContainerError, select_adapter  # noqa: PLC0415
    from tether.io.movie import EXTRACTED_CONTAINERS, MovieReader  # noqa: PLC0415

    movie = Path(path)
    adapter = select_adapter(movie)
    if adapter.name not in EXTRACTED_CONTAINERS:
        raise UnsupportedContainerError(
            f"{movie}: this {adapter.name} movie opens, but extraction does not "
            f"read {adapter.name} yet; export the movie to uncompressed TIFF."
        )
    with contextlib.closing(adapter.open(movie)) as source:
        # The TIFF reader's own property, as extraction reads it; else the metadata.
        if isinstance(source, MovieReader):
            pixel_size = source.pixel_size_um
        else:
            pixel_size = source.metadata.pixel_size.value
        height, width = (int(n) for n in source.shape[-2:])
    return pixel_size, height, width


@dataclasses.dataclass(frozen=True, kw_only=True)
class MapShowRequest(Request):
    """Read the record of the map file ``map_path``."""

    COMMAND: ClassVar[str] = "map show"
    VERSION: ClassVar[int] = 1
    PATH_FIELDS: ClassVar[tuple[str, ...]] = ("map_path",)

    map_path: str


@dataclasses.dataclass(frozen=True)
class MapShowResult:
    """The map file read and its record ([`map_summary`][])."""

    path: Path
    record: dict[str, Any]


def run_show(request: MapShowRequest) -> MapShowResult:
    """Read the map; raise [`CommandFailed`][tether.services.base.CommandFailed] if it cannot be."""
    from tether.imaging.calibrate import MapFileError  # noqa: PLC0415
    from tether.imaging.map_asset import load_map_asset  # noqa: PLC0415

    try:
        asset = load_map_asset(request.map_path)
    except MapFileError as exc:
        raise CommandFailed(str(exc)) from exc
    return MapShowResult(path=Path(request.map_path), record=map_summary(asset))
