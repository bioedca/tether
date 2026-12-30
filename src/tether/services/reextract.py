# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""The ``reextract`` service command: extract a movie of a project again (#923).

[`ReextractRequest`][] names a ``.tether`` project, a movie the project holds and the
extraction options of the new run. [`run`][] holds the project's writer lock and passes the
request to [`reextract_movie`][tether.project.extract.reextract_movie], which writes a new
trace generation: the molecules that did not move keep their key, and their labels,
category and window move to the new rows with the mark *carried*; every fit and correction
of the movie becomes stale; the previous generation stays readable (ADR-0136). The result
holds the reconciliation of the new generation with the one before it
([`tether.project.generation_reconcile`][]): the carried, new and lost molecules.

``tether reextract`` and a recipe step run this command, so the command line, a recipe
and the application make the same move. The application's [`exchange_halves`][] makes it for
a movie whose donor half and acceptor half were exchanged (#1953). The imaging and HDF5 stack
is imported when the command runs, not when this module is imported (ADR-0100).
"""

from __future__ import annotations

import dataclasses
from contextlib import suppress
from typing import TYPE_CHECKING, Any, ClassVar

from tether.services.base import CommandFailed, Request
from tether.services.profile import ExtractionFields, frame_steps_from_text

if TYPE_CHECKING:  # pragma: no cover - typing only
    from collections.abc import Callable
    from pathlib import Path

    from tether.project.extract import GenerationSummary
    from tether.project.generation_reconcile import GenerationReconciliation
    from tether.services.extract import PublishResult
    from tether.services.movies import ProjectMovie

__all__ = [
    "ReextractRequest",
    "ReextractResult",
    "exchange_halves",
    "exchange_refusal",
    "run",
]


@dataclasses.dataclass(frozen=True, kw_only=True)
class ReextractRequest(ExtractionFields, Request):
    """Extract a movie that a ``.tether`` project holds again, as a new trace generation.

    The extraction fields are those of
    [`ExtractionFields`][tether.services.profile.ExtractionFields], with the same defaults;
    ``tether reextract --profile`` sets them. The aperture fields (``disk_radius``,
    ``ring_inner``, ``ring_outer``, ``bg_window``) must equal the project's.

    Attributes
    ----------
    project
        Path to the ``.tether`` project that holds the movie.
    movie
        Path to the movie file; its bytes must be the ones the project recorded.
    tmap
        Path to an imported Deep-LASI ``.tmap`` to apply instead of a native fit, or
        ``None``.
    tdat
        Path to a Deep-LASI ``.tdat`` whose particle-detection mode is applied, or ``None``.
    map_path
        Path to a saved Tether ``.npz`` map file to apply instead of a native fit, or ``None``.
    match_px
        The "did not move" distance in pixels, or ``None`` for
        [`GENERATION_MATCH_PX`][tether.io.generations.GENERATION_MATCH_PX], or
        [`EXCHANGED_MATCH_PX`][tether.imaging.extract.EXCHANGED_MATCH_PX] when the profile
        exchanges the two halves.
    frame_steps
        The movie's own frame steps (#1435), or ``None`` to use again the steps the movie
        was last extracted with (a map's default gives way to the new map's own).
    map_frame_steps
        With ``tmap``: the ``.tmap``'s default frame steps, or ``None``.
    acceptor_movie
        The acceptor movie when the project holds ``movie`` as the donor of a movie pair
        (#909, ``--acceptor-movie``); both files must be the ones the project recorded.
        ``None`` for a movie with both channels in each frame.
    donor_recipe, acceptor_recipe
        The movie's channel recipes (#1436), each replacing the one recorded for its
        channel (``"none"`` clears it), or ``None`` to use the recorded one again, which is
        refused when this run uses another map or cuts that channel elsewhere.
    """

    COMMAND: ClassVar[str] = "reextract"
    VERSION: ClassVar[int] = 1
    PATH_FIELDS: ClassVar[tuple[str, ...]] = (
        "project",
        "movie",
        "tmap",
        "tdat",
        "map_path",
        "acceptor_movie",
    )
    PROJECT_FIELD: ClassVar[str | None] = "project"

    project: str
    movie: str
    tmap: str | None = None
    tdat: str | None = None
    map_path: str | None = None
    match_px: float | None = None
    frame_steps: str | None = None
    map_frame_steps: str | None = None
    acceptor_movie: str | None = None
    donor_recipe: str | None = None
    acceptor_recipe: str | None = None


@dataclasses.dataclass(frozen=True)
class ReextractResult:
    """The outcome of a ``reextract`` command.

    ``summary`` is the core's [`GenerationSummary`][tether.project.extract.GenerationSummary];
    ``reconciliation`` lists the carried, new and lost molecules of the new generation.
    """

    summary: GenerationSummary
    reconciliation: GenerationReconciliation


def run(request: ReextractRequest) -> ReextractResult:
    """Run *request*; raise [`CommandFailed`][tether.services.base.CommandFailed] on a user error.

    The message of the error is the message of the core's
    [`ExtractionError`][tether.project.extract.ExtractionError], of a
    [`LockError`][tether.project.lock.LockError] or of an `OSError`, unchanged.
    """
    from tether.project.extract import ExtractionError, reextract_movie
    from tether.project.generation_reconcile import reconcile_generation
    from tether.project.lock import LockError, publish_lock

    try:
        if request.tdat is not None and request.sets_detection():
            raise ExtractionError(
                "--detection-mode/--detection-threshold cannot be combined with --tdat "
                "(the .tdat supplies the detection mode); pass one or the other"
            )
        options = request.extract_options()
        with publish_lock(request.project) as guard:
            summary = reextract_movie(
                request.project,
                request.movie,
                options=options,
                tmap=request.tmap,
                tdat=request.tdat,
                map_path=request.map_path,
                publish_guard=guard,
                match_px=request.match_px,
                acceptor_movie=request.acceptor_movie,
                frame_steps=frame_steps_from_text(request.frame_steps),
                map_frame_steps=frame_steps_from_text(request.map_frame_steps, "map_frame_steps"),
                donor_recipe=frame_steps_from_text(request.donor_recipe, "donor_recipe"),
                acceptor_recipe=frame_steps_from_text(request.acceptor_recipe, "acceptor_recipe"),
            )
            # Read under the same lock, so the lists are those of this new generation.
            reconciliation = reconcile_generation(request.project, summary.extraction.movie_id)
    except (ExtractionError, LockError, OSError) as exc:
        raise CommandFailed(str(exc)) from exc
    assert reconciliation is not None  # a new generation always has a previous one
    return ReextractResult(summary=summary, reconciliation=reconciliation)


def exchange_refusal(project: str | Path, movie: ProjectMovie) -> str:
    """Return why the halves of ``movie`` cannot be exchanged, or an empty string (#1953).

    This reads the settings that the project records for the movie, and whether the file can be
    read now; it writes nothing. A movie pair has no halves, and a movie that Tether did not
    extract has no settings to use again. A file whose size or time differs from the record is
    no refusal here, because the extraction compares its content.
    """
    from tether.project.extract import ExtractionError, recorded_extraction
    from tether.services.movies import _unavailable  # noqa: PLC2701 - one definition of "why"

    try:
        recorded_extraction(project, movie.movie_id)
    except (ExtractionError, KeyError, OSError) as exc:
        return str(exc)
    return _unavailable(movie.path, 0, 0.0) or ""  # zeros: no size and no time to compare


def exchange_halves(
    project: str | Path,
    movie_id: str,
    movie: str | Path,
    *,
    publish_guard: Callable[[], None],
    cancel: Any = None,
    on_stage: Callable[[str, int, int], None] | None = None,
) -> PublishResult:
    """Extract ``movie_id`` again with its donor half and its acceptor half exchanged (#1953).

    Every other setting is the one that the project records for the movie. ``movie`` is its
    file, and ``publish_guard`` is the check of the writer lock that the caller holds, as in
    [`publish_into_project`][tether.services.extract.publish_into_project]. The result is a
    new trace generation with its reconciliation; a failure leaves the project as it was.
    ``cancel`` and ``on_stage`` are as for
    [`reextract_movie`][tether.project.extract.reextract_movie] (#354): a cancelled run raises
    what the token raises and leaves the project as it was.

    A native registration that is over its gate is refused with
    [`OverGateRefused`][tether.services.extract.OverGateRefused], unless the one before the
    exchange was over it too: that one was accepted. Any other failure is a
    [`CommandFailed`][tether.services.base.CommandFailed] with the core's message.
    """
    from tether.project.extract import (
        ExtractionError,
        OverGateError,
        recorded_extraction,
        reextract_movie,
    )
    from tether.project.generation_reconcile import reconcile_generation
    from tether.project.lock import LockError
    from tether.services.extract import OverGateRefused, PublishResult

    try:
        publish_guard()  # a lock that is gone already refuses before the long work
        accepted = recorded_extraction(project, movie_id).low_confidence
        summary = reextract_movie(
            project,
            movie,
            publish_guard=publish_guard,
            refuse_over_gate=not accepted,
            exchange_halves_of=movie_id,
            cancel=cancel,
            on_stage=on_stage,
        ).extraction
    except OverGateError as exc:
        raise OverGateRefused(exc.rms_residual, exc.gate_px, exc.n_control_points) from exc
    except (ExtractionError, LockError, KeyError, OSError) as exc:
        raise CommandFailed(str(exc)) from exc
    # The new generation is in the project from here on: nothing after this fails the call.
    reconciliation = None
    with suppress(OSError, KeyError, ValueError):
        reconciliation = reconcile_generation(project, movie_id)
    return PublishResult(summary=summary, appended=False, reconciliation=reconciliation)
