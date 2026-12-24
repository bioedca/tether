# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""The ``extract`` service command: one movie to a new ``.tether`` project.

[`ExtractRequest`][] holds what ``tether extract`` takes on its command line, with the
same defaults, and every extraction option of an extraction profile
([`tether.services.profile`][], #349); [`run`][] passes it to
[`tether.project.extract.extract_movie`][].
The imaging and HDF5 stack is imported when the command runs, not when this module is
imported (ADR-0100).
"""

from __future__ import annotations

import dataclasses
from collections.abc import Mapping
from typing import TYPE_CHECKING, ClassVar

from tether.services.base import CommandFailed, Request
from tether.services.profile import ExtractionFields, frame_steps_from_text

if TYPE_CHECKING:  # pragma: no cover - typing only
    from tether.project.extract import ExtractionSummary

__all__ = ["ExtractRequest", "ExtractResult", "OverGateRefused", "check_adapter", "run"]


class OverGateRefused(CommandFailed):  # noqa: N818 - a refusal the user answers
    """An ``extract`` with ``refuse_over_gate`` whose registration is over the gate (#351).

    Nothing was written. The application asks the user what to do with the movie and shows
    these numbers; the message gives them too.

    Attributes
    ----------
    rms_residual : float
        The RMS residual of the registration, in pixels.
    gate_px : float
        The gate it was judged against, in pixels: ``rms_gate``, or a map file's own gate.
    n_control_points : int
        The control-point pairs the residual was measured on.
    """

    def __init__(self, rms_residual: float, gate_px: float, n_control_points: int) -> None:
        super().__init__(rms_residual, gate_px, n_control_points)
        self.rms_residual = rms_residual
        self.gate_px = gate_px
        self.n_control_points = n_control_points

    def __str__(self) -> str:
        """Return the residual, the gate and the number of pairs in one line."""
        return (
            f"registration over the gate: RMS {self.rms_residual:.3f} px, larger than the "
            f"{self.gate_px:g} px gate, on {self.n_control_points} control-point pair(s)"
        )


@dataclasses.dataclass(frozen=True, kw_only=True)
class ExtractRequest(ExtractionFields, Request):
    """Extract traces from one dual-channel movie into a new ``.tether`` project.

    The fields are the options of ``tether extract`` (``docs/cli.md``) under their ``argparse``
    destination names, with the same defaults, and the
    [`ExtractionFields`][tether.services.profile.ExtractionFields]. The four channel layout
    fields have the flags ``--channel-layout``, ``--layout-donor``, ``--donor-rect`` and
    ``--acceptor-rect`` (#914). Seven fields have no flag of their own
    (``prealign_upsample``, ``prealign_low_sigma``, ``prealign_high_sigma``,
    ``disk_radius``, ``ring_inner``, ``ring_outer``, ``bg_window``):
    ``tether extract --profile`` sets them. ``detection_mode=None`` means "no explicit choice":
    the library default applies, or the mode decoded from ``tdat``. ``count_only`` runs the
    stages up to colocalization, writes nothing and returns the molecule count of each
    colocalization rule (#920). ``map_path`` is a Tether ``.npz`` map file (``--map``); it and
    ``tmap`` are the two ways to replace the native fit, and passing both is refused (#353).

    The extraction fields ``donor_side``, ``channel_layout``, ``channel_layout_donor``,
    ``channel_layout_donor_rect``, ``channel_layout_acceptor_rect``, ``detection_mode``,
    ``detection_threshold``, ``detection_block``, ``min_separation``, ``prealign``,
    ``prealign_upsample``, ``prealign_low_sigma``, ``prealign_high_sigma``, ``pair_tol``,
    ``rms_gate``, ``window``, ``coloc_distance``, ``colocalization``, ``disk_radius``,
    ``ring_inner``, ``ring_outer`` and ``bg_window`` are inherited from
    [`ExtractionFields`][tether.services.profile.ExtractionFields]. The
    ``Attributes`` section of that class gives the meaning and the unit of each; the
    section below names the fields of this class.

    Attributes
    ----------
    movie
        Path to the dual-channel movie (TIFF, CZI or ND2).
    output
        Path to the ``.tether`` project to create.
    overwrite
        Overwrite an existing output project.
    tmap
        Path to an imported Deep-LASI ``.tmap`` to apply instead of a native fit, or
        ``None``.
    tdat
        Path to a Deep-LASI ``.tdat`` whose particle-detection mode is applied, or ``None``.
    map_path
        Path to a saved Tether ``.npz`` map file to apply instead of a native fit, or ``None``.
    map_optics
        With ``map_path``: the optics text of this movie (``--optics``), compared with the
        map's own by the reuse check (#916), or ``None``.
    confirm_optics
        With ``map_path``: use the map although its optics text differs (``--confirm-optics``).
    count_only
        Count the molecules of each colocalization rule and write nothing.
    frame_steps
        The movie's own frame steps (``--frame-steps``, #1435), applied to every frame
        before the channel split, such as ``"rotate 90"``; ``"none"`` is no steps and
        still replaces the map's default. ``None`` uses the map's default.
    map_frame_steps
        With ``tmap``: the ``.tmap``'s default frame steps (``--map-frame-steps``), which
        the project keeps with the map's record, or ``None``.
    acceptor_movie
        The acceptor movie of a movie pair (``--acceptor-movie``, #909): ``movie`` is then
        the donor movie and each file one whole channel, or ``None`` for one movie with
        both channels in each frame. With ``count_only`` the pair is counted (#1609).
    adapter
        The name of the reader that must open the movie (``--adapter``), compared without
        regard to case with the reader that the file's content selects
        ([`select_adapter`][tether.io.adapters.select_adapter]); a different reader is
        refused before the run opens the movie, which selects the reader again (#1619). It
        checks the choice and never overrides it. ``None`` accepts any reader.
    donor_recipe, acceptor_recipe
        The movie's channel recipes (``--donor-recipe``, ``--acceptor-recipe``, #1436), such
        as ``"flip h"``: each runs on its channel after the cut of the map, the layout or
        the pair file. Beside ``tmap`` or ``map_path`` a recipe may only turn and flip its
        channel (ADR-0164). ``None`` is no recipe for that channel.
    condition
        The name of the movie's condition (``--condition``, #1951): the molecules take the
        condition the file name parses to with this name, and its ``/conditions`` row is
        written ([`extract_movie`][tether.project.extract.extract_movie]). ``None`` keeps
        the file name's condition.
    frame_time
        Seconds per frame for a movie whose file records no frame time (``--frame-time``,
        #1951), recorded with origin ``user`` and not verified (#911); a frame time the
        file records is kept. ``None`` leaves an unrecorded frame time unknown.
    refuse_over_gate
        Write nothing when the registration is over its gate, and raise
        [`OverGateRefused`][tether.services.extract.OverGateRefused] (#351). The desktop
        application sets it, so that the user chooses what to do. It has no flag: ``tether
        extract`` keeps the default, which writes the movie with every molecule tagged
        ``low-confidence-registration`` and warns. Not used with ``count_only``.
    """

    COMMAND: ClassVar[str] = "extract"
    VERSION: ClassVar[int] = 1
    PATH_FIELDS: ClassVar[tuple[str, ...]] = (
        "movie",
        "output",
        "tmap",
        "tdat",
        "map_path",
        "acceptor_movie",
    )
    PROJECT_FIELD: ClassVar[str | None] = "output"

    movie: str
    output: str
    overwrite: bool = False
    tmap: str | None = None
    tdat: str | None = None
    map_path: str | None = None
    map_optics: str | None = None
    confirm_optics: bool = False
    count_only: bool = False
    frame_steps: str | None = None
    map_frame_steps: str | None = None
    acceptor_movie: str | None = None
    adapter: str | None = None
    donor_recipe: str | None = None
    acceptor_recipe: str | None = None
    condition: str | None = None
    frame_time: float | None = None
    refuse_over_gate: bool = False

    def writes_project(self) -> bool:
        """Whether the request writes ``output``: not with ``count_only`` (#1755)."""
        return not self.count_only


@dataclasses.dataclass(frozen=True)
class ExtractResult:
    """The outcome of an ``extract`` command.

    ``summary`` is the core's extraction summary, or ``None`` for a ``count_only``
    request, which writes nothing. ``rule_counts`` is ``{rule: n_molecules}``, the
    molecules each colocalization rule keeps from the movie's spots (#920).
    """

    summary: ExtractionSummary | None
    rule_counts: Mapping[str, int] = dataclasses.field(default_factory=dict)


def check_adapter(name: str, movies: tuple[str, ...]) -> None:
    """Refuse each of ``movies`` that the reader called ``name`` does not open (#914).

    The file's content selects the reader ([`select_adapter`][tether.io.adapters.select_adapter]),
    so this compares that choice with ``name``, without regard to case, and never changes it.
    It reads only the start of each file and is a check made before the run: the run selects
    the reader again when it opens the movie (#1619).
    Raises [`CommandFailed`][tether.services.base.CommandFailed] naming the movie and both
    readers, an unknown ``name`` with the names of the registered readers, and a file no
    reader opens with the reader's message.
    """
    from pathlib import Path

    from tether.io.adapters import (
        UnsupportedContainerError,
        registered_adapters,
        select_adapter,
    )

    names = [adapter.name for adapter in registered_adapters()]
    if name.casefold() not in {n.casefold() for n in names}:
        raise CommandFailed(
            f"--adapter {name!r}: no such reader; the readers are {', '.join(names)}"
        )
    for movie in movies:
        try:
            chosen = select_adapter(movie)
        except (UnsupportedContainerError, OSError) as exc:
            raise CommandFailed(str(exc)) from exc
        if chosen.name.casefold() != name.casefold():
            raise CommandFailed(
                f"{Path(movie).name} is opened by the {chosen.name} reader, not {name}; "
                "the file's content picks the reader, so check the file or drop --adapter"
            )


def run(request: ExtractRequest) -> ExtractResult:
    """Run *request*; raise [`CommandFailed`][tether.services.base.CommandFailed] on a user error.

    The message of the error is the message of the core's
    [`ExtractionError`][tether.project.extract.ExtractionError], of a
    [`LockError`][tether.project.lock.LockError] or of an `OSError`, unchanged. An over-gate
    registration under ``refuse_over_gate`` raises
    [`OverGateRefused`][tether.services.extract.OverGateRefused], whose message gives the
    residual and the gate.
    """
    from contextlib import nullcontext

    from tether.project.extract import (
        ExtractionError,
        OverGateError,
        count_molecules_by_rule,
        extract_movie,
    )
    from tether.project.lock import LockError, publish_lock

    try:
        # The detection mode and threshold, and a .tdat, are two ways to set the same
        # detection settings; combining them is ambiguous (which wins?), so refuse it
        # rather than silently letting one override the other.
        if request.tdat is not None and request.sets_detection():
            raise ExtractionError(
                "--detection-mode/--detection-threshold cannot be combined with --tdat "
                "(the .tdat supplies the detection mode); pass one or the other"
            )
        if request.adapter is not None:
            movies = (request.movie,)
            if request.acceptor_movie is not None:
                movies += (request.acceptor_movie,)
            check_adapter(request.adapter, movies)
        # None tells "no explicit choice" from a choice; extract_options resolves it to
        # the library default. With a .tdat, extract_movie overrides it with the decoded mode.
        options = request.extract_options()
        steps = {
            "frame_steps": frame_steps_from_text(request.frame_steps),
            "map_frame_steps": frame_steps_from_text(request.map_frame_steps, "map_frame_steps"),
            "donor_recipe": frame_steps_from_text(request.donor_recipe, "donor_recipe"),
            "acceptor_recipe": frame_steps_from_text(request.acceptor_recipe, "acceptor_recipe"),
        }
        if request.count_only:
            counts = count_molecules_by_rule(
                request.movie,
                options=options,
                tmap=request.tmap,
                tdat=request.tdat,
                map_path=request.map_path,
                map_optics=request.map_optics,
                confirm_optics=request.confirm_optics,
                acceptor_movie=request.acceptor_movie,
                **steps,
            )
            return ExtractResult(summary=None, rule_counts=counts)
        # An overwrite replaces a project another writer may hold open, so it holds the
        # destination's writer lock across the run and publishes under it (#346).
        with publish_lock(request.output) if request.overwrite else nullcontext() as guard:
            summary = extract_movie(
                request.movie,
                request.output,
                options=options,
                tmap=request.tmap,
                tdat=request.tdat,
                map_path=request.map_path,
                overwrite=request.overwrite,
                map_optics=request.map_optics,
                confirm_optics=request.confirm_optics,
                publish_guard=guard,
                acceptor_movie=request.acceptor_movie,
                condition=request.condition,
                frame_time=request.frame_time,
                refuse_over_gate=request.refuse_over_gate,
                **steps,
            )
    except OverGateError as exc:
        raise OverGateRefused(exc.rms_residual, exc.gate_px, exc.n_control_points) from exc
    except (ExtractionError, LockError, OSError) as exc:
        # OSError: publish_lock opens the destination's guard file before
        # extract_movie runs, so a missing or unwritable directory fails there.
        raise CommandFailed(str(exc)) from exc
    return ExtractResult(summary=summary, rule_counts=dict(summary.rule_counts))
