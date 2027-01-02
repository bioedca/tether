# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""The ``batch`` service command: extract, correct and idealize many movies.

[`BatchRequest`][] holds what ``tether batch`` takes on its command line, with the same
defaults, and the extraction options of an extraction profile
([`tether.services.profile`][], #349); [`run`][] builds one
[`MovieJob`][tether.project.batch.MovieJob] for each movie and calls
[`tether.project.batch.run_batch`][] with the
[`ExtractOptions`][tether.project.extract.ExtractOptions] those options name. [`plan`][] builds
the same jobs and says what a run would do with each, writing nothing and reading no movie
except to hash one under ``into`` (``tether batch --dry-run``). A movie argument may be a
file, a folder or a pattern, and each movie's output name follows the rule of
[`tether.project.batch_inputs.output_stems`][] (#653). A movie pair (``pairs``, #1609) is a
donor file and an acceptor file of one acquisition, extracted as one movie and named by its
donor movie; ``adapter`` names the reader that must open every movie, as
``tether extract --adapter`` does. A map file, a condition and a frame time (#2644) go to every
movie of the run.
With ``into``, every movie goes into that one project instead
([`tether.project.batch.run_batch_into`][], #1151).
The core is imported when the command runs, not when this module is imported (ADR-0100).
"""

from __future__ import annotations

import contextlib
import dataclasses
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import TYPE_CHECKING, Any, ClassVar, Protocol

from tether.services.base import CommandFailed, Request, RequestRefused
from tether.services.profile import ExtractionFields, frame_steps_from_text

if TYPE_CHECKING:  # pragma: no cover - typing only
    from tether.idealize.supervisor import SidecarSupervision
    from tether.project.batch import BatchSummary, MovieJob, MovieResult
    from tether.project.extract import ExtractOptions

__all__ = [
    "BatchPlan",
    "BatchRequest",
    "BatchResult",
    "PlannedMovie",
    "movie_inputs",
    "only_the_sidecar_is_missing",
    "plan",
    "run",
]


@dataclasses.dataclass(frozen=True, kw_only=True)
class BatchRequest(ExtractionFields, Request):
    """Run the extract -> correct -> idealize pipeline over many movies.

    The fields are the options of ``tether batch`` (``docs/cli.md``) with the same
    defaults, and the
    [`ExtractionFields`][tether.services.profile.ExtractionFields] applied to every movie,
    which ``tether batch --profile`` sets. Only ``colocalization``, the colocalization rule
    of every movie's extraction (ADR-0127), also has a flag of its own,
    ``--colocalization``. Each of ``movies`` is a file, a folder or a pattern;
    ``recursive`` makes a folder include its sub-folders. Exactly one of ``out_dir`` (a
    project for each movie) and ``into`` (every movie appended to that one project, #1151)
    is given. ``pairs`` adds movie pairs to ``movies``; a batch needs at least one of
    either. Two flags are stated positively:
    ``--no-idealize`` is ``idealize=False`` and ``--no-defer`` is
    ``defer_if_unavailable=False``. ``None`` in a supervision field means the
    [`SidecarSupervision`][tether.idealize.supervisor.SidecarSupervision] default (§11.2).

    The extraction fields ``donor_side``, ``channel_layout``, ``channel_layout_donor``,
    ``channel_layout_donor_rect``, ``channel_layout_acceptor_rect``, ``detection_mode``,
    ``detection_threshold``, ``detection_block``, ``min_separation``, ``prealign``,
    ``prealign_upsample``, ``prealign_low_sigma``, ``prealign_high_sigma``, ``pair_tol``,
    ``rms_gate``, ``window``, ``coloc_distance``, ``colocalization``, ``disk_radius``,
    ``ring_inner``, ``ring_outer`` and ``bg_window`` are inherited and documented in
    [`ExtractionFields`][tether.services.profile.ExtractionFields].

    Attributes
    ----------
    movies
        The movies to process: each a file, a folder or a pattern. It may be empty when
        ``pairs`` holds a pair.
    pairs
        The movie pairs (``--pair DONOR ACCEPTOR``, #1609), the files of each pair in turn,
        the donor movie first, so an even number of paths; each is a file. A pair is
        extracted as one acquisition with each file one whole channel
        ([`tether.io.pair`][]), so it takes no ``tmap``, no ``channel_layout`` and no
        ``donor_side`` but ``left``. Its output name is that of its donor movie.
    adapter
        The name of the reader that must open each movie and both files of each pair
        (``--adapter``), as for
        [`ExtractRequest.adapter`][tether.services.extract.ExtractRequest]. A movie that
        another reader opens fails its extract stage, naming the movie and both readers,
        and the run goes on with the next; an unknown name is refused before the run.
        ``None`` accepts any reader.
    out_dir
        Directory for the per-movie ``.tether`` projects (created if absent).
    into
        Path to the single ``.tether`` project to create or append movies to.
    tmap
        Path to a shared imported Deep-LASI ``.tmap`` applied to every movie, or ``None``.
    tdat
        Path to a shared Deep-LASI ``.tdat`` detection configuration, or ``None``.
    policy
        Over-gate registration policy: ``warn`` or ``fail``.
    idealize
        Run the idealization stage; ``False`` is ``--no-idealize``.
    overwrite
        Re-extract incomplete outputs or those the ``fail`` policy rejects. Refused with
        ``into`` or when a rejected output has review or generation history.
    log
        Path of the JSONL log; ``None`` uses ``batch-log.jsonl`` in ``out_dir`` or
        ``<project stem>-batch-log.jsonl`` beside the ``into`` project.
    max_restarts
        Maximum restarts after transient sidecar failure (a count; ``0`` disables them).
    sidecar_timeout
        Sidecar timeout for one idealization call, in seconds.
    sidecar_python
        Path to the sidecar interpreter; ``None`` uses ``$TETHER_SIDECAR_PYTHON``.
    defer_if_unavailable
        Defer idealization when the sidecar is unavailable at startup; ``False`` is
        ``--no-defer``.
    recursive
        Make a folder in ``movies`` include its sub-folders.
    frame_steps
        One value of frame steps for every movie (``--frame-steps``, #1435), replacing the
        map's default; ``"none"`` is no steps. ``None`` uses the map's default.
    map_frame_steps
        With ``tmap``: the ``.tmap``'s default frame steps, or ``None``.
    donor_recipe, acceptor_recipe
        One channel recipe for each channel of every movie (``--donor-recipe``,
        ``--acceptor-recipe``, #1436), run after the cut; beside ``tmap`` or ``map_path``
        only turns and flips (ADR-0164). ``None`` is no recipe for that channel.
    map_path
        Path to a Tether ``.npz`` map file applied to every movie in place of a native fit
        (``--map``, #2644), or ``None``. It and ``tmap`` cannot be combined. Each movie gets
        the reuse check of the map, with no optics text of its own; a movie that it refuses
        fails its extract stage.
    condition
        The name of the condition of every movie (``--condition``, #2644), as for
        [`ExtractRequest.condition`][tether.services.extract.ExtractRequest]. ``None`` keeps
        the condition of each file name.
    frame_time
        Seconds per frame for each movie whose file records none (``--frame-time``, #2644),
        as for [`ExtractRequest.frame_time`][tether.services.extract.ExtractRequest]. A
        movie whose file records one keeps it. ``None`` gives none.
    """

    COMMAND: ClassVar[str] = "batch"
    VERSION: ClassVar[int] = 1
    PATH_FIELDS: ClassVar[tuple[str, ...]] = (
        "movies",
        "pairs",
        "out_dir",
        "into",
        "tmap",
        "tdat",
        "log",
        "sidecar_python",
        "map_path",
    )
    PROJECT_FIELD: ClassVar[str | None] = "into"

    movies: tuple[str, ...]
    out_dir: str | None = None
    into: str | None = None
    tmap: str | None = None
    tdat: str | None = None
    policy: str = "warn"
    idealize: bool = True
    overwrite: bool = False
    log: str | None = None
    max_restarts: int | None = None
    sidecar_timeout: float | None = None
    sidecar_python: str | None = None
    defer_if_unavailable: bool = True
    recursive: bool = False
    frame_steps: str | None = None
    map_frame_steps: str | None = None
    donor_recipe: str | None = None
    acceptor_recipe: str | None = None
    pairs: tuple[str, ...] = ()
    adapter: str | None = None
    map_path: str | None = None
    condition: str | None = None
    frame_time: float | None = None


@dataclasses.dataclass(frozen=True)
class BatchResult:
    """The outcome of a ``batch`` command: the run summary and the log it wrote."""

    summary: BatchSummary
    log_path: Path


@dataclasses.dataclass(frozen=True)
class PlannedMovie:
    """One movie of a dry run: where it goes and what a run would do with it.

    ``acceptor`` is the acceptor movie when ``movie`` is the donor of a pair (#1609).
    """

    movie: Path
    output: Path
    action: str
    acceptor: Path | None = None

    @property
    def files_text(self) -> str:
        """The movie, or both files of its pair as ``DONOR + ACCEPTOR``."""
        return str(self.movie) if self.acceptor is None else f"{self.movie} + {self.acceptor}"


@dataclasses.dataclass(frozen=True)
class BatchPlan:
    """What a ``batch`` request would do, found without writing a file.

    No movie is read, except that a movie is hashed when another movie has its size: with
    ``into``, a movie the project already holds, to find out whether it is already in the
    project, or an earlier movie of the run, to find out whether it is the same as that
    movie; without it, the movie an existing output project records, to find out whether
    that checkpoint was made from this movie (#1549). With ``adapter``, the start of each
    file is read as well, to check which reader opens it (#1609).
    """

    movies: tuple[PlannedMovie, ...]
    out_dir: Path
    log_path: Path
    settings: str
    sidecar: str
    #: The one project of an ``--into`` run, and what its correct and idealize stages
    #: would do (#1151); ``None`` and empty for a project for each movie.
    into: Path | None = None
    project_stages: str = ""
    #: The reader that ``--adapter`` names, or ``None``: the plan then reads the start of
    #: each file to check its reader (#1609).
    adapter: str | None = None

    def format_plan(self) -> str:
        """Format the dry-run report: one line for each movie, then the settings and the sidecar."""
        reader = (
            ", and the start of each file to check its reader" if self.adapter is not None else ""
        )
        if self.into is None:
            header = (
                f"Batch plan (dry run): {len(self.movies)} movie(s) into {self.out_dir}; "
                "nothing was written (a movie is read only to hash it, when its existing "
                f"output project records a movie of its size{reader})"
            )
        else:
            header = (
                f"Batch plan (dry run): {len(self.movies)} movie(s) into the one project "
                f"{self.into}; nothing was written (a movie is read only to hash it, when "
                f"the project or an earlier movie of the run has its size{reader})"
            )
        lines = [header]
        lines.extend(f"  {m.files_text} -> {m.output}  [{m.action}]" for m in self.movies)
        if self.into is not None:
            lines.append(f"Project: {self.project_stages}")
        lines.append(f"Settings: {self.settings}")
        lines.append(f"Structured log: {self.log_path}")
        lines.append(f"Sidecar: {self.sidecar}")
        return "\n".join(lines)


class _Progress(Protocol):
    """What ``run`` needs of a progress observer.

    [`BatchProgress`][tether.project.batch.BatchProgress] provides it. It is written out
    here so that this module imports no part of the core (ADR-0100). An observer that has
    ``extract_stage(name, done, total)`` too is told each stage of an extraction into one
    project (#645).
    """

    def run_started(
        self, *, n_movies: int, out_dir: str | Path, policy: str, idealize: bool
    ) -> None: ...

    def event(self, record: dict[str, Any]) -> None: ...

    def movie_started(self, index: int, total: int, job: MovieJob) -> None: ...

    def movie_finished(self, index: int, total: int, result: MovieResult) -> None: ...


def _settings(request: BatchRequest) -> tuple[ExtractOptions, SidecarSupervision | None]:
    """Validate the request's settings; return its extraction options and sidecar supervision."""
    from tether.project.batch import POLICIES

    # The core's own check of the two values, so that a run refuses what each movie would.
    from tether.project.extract import (  # noqa: PLC2701
        ExtractionError,
        _check_condition_and_frame_time,
    )

    if not request.movies and not request.pairs:
        raise RequestRefused("a batch needs at least one movie or movie pair (--pair)")
    if (request.out_dir is None) == (request.into is None):
        raise RequestRefused(
            "give exactly one of --out-dir (a project for each movie) and --into (every "
            "movie in one project)"
        )
    if request.into is not None and request.overwrite:
        raise RequestRefused(
            "--overwrite cannot be combined with --into: a movie already in the project is "
            "skipped, never replaced"
        )
    if request.policy not in POLICIES:
        raise RequestRefused(f"policy must be one of {POLICIES}, got {request.policy!r}")
    if request.tmap is not None and request.map_path is not None:
        raise RequestRefused(
            f"--tmap ({request.tmap}) and --map ({request.map_path}) cannot be combined (each "
            "one supplies the registration map); pass one or the other"
        )
    # A .tdat supplies the detection mode and threshold; a choice of either beside it is
    # ambiguous, so it is refused, as tether extract refuses it (#349).
    if request.tdat is not None and request.sets_detection():
        raise RequestRefused(
            "detection_mode/detection_threshold cannot be combined with --tdat (the .tdat "
            "supplies them); leave them null in the profile or drop --tdat"
        )
    try:
        extract_options = request.extract_options()
        frame_steps_from_text(request.frame_steps)
        frame_steps_from_text(request.map_frame_steps, "map_frame_steps")
        frame_steps_from_text(request.donor_recipe, "donor_recipe")
        frame_steps_from_text(request.acceptor_recipe, "acceptor_recipe")
        _check_condition_and_frame_time(request.condition, request.frame_time)
    except ExtractionError as exc:
        raise RequestRefused(str(exc)) from exc
    if request.map_frame_steps is not None and request.tmap is None:
        raise RequestRefused("--map-frame-steps is the default frame steps of a --tmap")
    # A .tmap or a map file splits each frame at its own crops, so extraction refuses a layout
    # beside it for every movie; refusing it here keeps the dry run from promising a run that
    # fails.
    if request.tmap is not None and extract_options.channel_layout is not None:
        raise RequestRefused(
            "channel_layout and --tmap both set the channel split (the .tmap splits at its "
            "own crops); leave channel_layout null in the profile or drop --tmap"
        )
    if request.map_path is not None and extract_options.channel_layout is not None:
        raise RequestRefused(
            "channel_layout and --map both set the channel split (the map file splits at its "
            "own channel geometry); leave channel_layout null in the profile or drop --map"
        )
    _check_pairs(request, extract_options)
    if request.adapter is not None:
        from tether.services.extract import check_adapter  # noqa: PLC0415

        try:
            check_adapter(request.adapter, ())  # the name alone; each movie is checked in turn
        except CommandFailed as exc:
            raise RequestRefused(str(exc)) from exc
    # The overnight batch tool supervises the idealization sidecar by default (PR7-B):
    # a startup liveness probe -> idealization-deferred mode when the sidecar env is
    # absent/corrupt, plus per-movie auto-restart on transient failures. Unset overrides
    # fall back to the SidecarSupervision (§11.2) defaults.
    if not request.idealize:
        return extract_options, None
    from tether.idealize.supervisor import SidecarSupervision

    sup_kwargs: dict[str, object] = {"defer_if_unavailable": request.defer_if_unavailable}
    if request.max_restarts is not None:
        sup_kwargs["max_restarts"] = request.max_restarts
    if request.sidecar_timeout is not None:
        sup_kwargs["timeout"] = request.sidecar_timeout
    if request.sidecar_python is not None:
        sup_kwargs["sidecar_python"] = request.sidecar_python
    try:
        return extract_options, SidecarSupervision(**sup_kwargs)
    except ValueError as exc:
        raise RequestRefused(str(exc)) from exc


def _check_pairs(request: BatchRequest, options: ExtractOptions) -> None:
    """Refuse the options that every pair of the run would refuse (#1609).

    Extraction refuses a ``.tmap``, a channel layout and a donor side but ``left`` for a
    movie pair (each file is one whole channel), so a run with pairs refuses them before it
    starts, as it refuses a layout beside a ``.tmap``; the dry run then promises no run
    that fails. An odd number of pair paths is refused too.
    """
    if not request.pairs:
        return
    if len(request.pairs) % 2:
        raise RequestRefused(
            "a movie pair is two files, the donor movie and then the acceptor movie; "
            f"{len(request.pairs)} files were given"
        )
    if request.tmap is not None:
        raise RequestRefused(
            "--pair cannot be combined with --tmap: a .tmap's channel crops are regions of "
            "one camera frame, and each file of a pair is one whole channel; run the pairs "
            "without --tmap"
        )
    if options.channel_layout is not None or options.donor_side != "left":
        raise RequestRefused(
            "--pair cannot be combined with a channel layout or a donor_side other than "
            "left: each file of a pair is one whole channel, named by its role; run the "
            "pairs in a batch of their own without them"
        )


def _jobs(request: BatchRequest, out_dir: Path, movie_root: Path | None = None) -> list[MovieJob]:
    """Expand the movie arguments and give each movie its own output project.

    Two movies that would write one output would make the checkpoint treat the second as
    already done with the first one's data, so their output names take parent folder names
    until they differ ([`output_stems`][tether.project.batch_inputs.output_stems]); a
    collision that no folder name resolves is refused. With ``into`` every job writes that
    project, and the same names tell the movies apart in the log and the summary. A pair
    is named by its donor movie and sorted among the movies by it
    ([`expand_inputs`][tether.project.batch_inputs.expand_inputs], #1609).
    """
    from tether.project.batch import MovieJob
    from tether.project.batch_inputs import (
        MovieArgumentError,
        OutputNameCollision,
        expand_inputs,
        output_stems,
    )

    try:
        inputs = expand_inputs(
            request.movies, request.pairs, recursive=request.recursive, root=movie_root
        )
        stems = output_stems([movie for movie, _ in inputs])
    except (MovieArgumentError, OutputNameCollision) as exc:
        raise RequestRefused(str(exc)) from exc
    if request.into is not None:
        return [
            MovieJob(
                movie_path=movie,
                output_path=Path(request.into),
                tmap=request.tmap,
                tdat=request.tdat,
                acceptor_path=acceptor,
                adapter=request.adapter,
                name=stem,
                frame_steps=request.frame_steps,
                map_frame_steps=request.map_frame_steps,
                donor_recipe=request.donor_recipe,
                acceptor_recipe=request.acceptor_recipe,
                map_path=request.map_path,
                condition=request.condition,
                frame_time=request.frame_time,
            )
            for (movie, acceptor), stem in zip(inputs, stems, strict=True)
        ]
    return [
        MovieJob(
            movie_path=movie,
            output_path=out_dir / f"{stem}.tether",
            tmap=request.tmap,
            tdat=request.tdat,
            acceptor_path=acceptor,
            adapter=request.adapter,
            frame_steps=request.frame_steps,
            map_frame_steps=request.map_frame_steps,
            donor_recipe=request.donor_recipe,
            acceptor_recipe=request.acceptor_recipe,
            map_path=request.map_path,
            condition=request.condition,
            frame_time=request.frame_time,
        )
        for (movie, acceptor), stem in zip(inputs, stems, strict=True)
    ]


def only_the_sidecar_is_missing(result: MovieResult) -> bool:
    """Whether the one stage left for this movie is an idealization with no sidecar to run it.

    The same run again defers it again, until the sidecar is available on this computer.
    """
    from tether.project.batch import NO_SIDECAR_DETAIL, STAGE_IDEALIZE

    return {name: result.stages[name].detail for name in result.deferred} == {
        STAGE_IDEALIZE: NO_SIDECAR_DETAIL
    }


def movie_inputs(
    arguments: Sequence[str], pairs: Sequence[str] = ()
) -> tuple[tuple[Path, Path | None], ...]:
    """Return the movies and the movie pairs of a run, once each, in its order (#645, #2761).

    Each is the movie and ``None``, or the donor and the acceptor file of a pair. An argument
    is a file, a folder or a pattern, read as ``movies`` of [`BatchRequest`][] is, and
    ``pairs`` is read as its ``pairs`` is. Raises
    [`RequestRefused`][tether.services.base.RequestRefused] for an argument that gives no
    movie, and for a file that is in two of them.
    """
    from tether.project.batch_inputs import MovieArgumentError, expand_inputs

    try:
        return expand_inputs(arguments, pairs)
    except MovieArgumentError as exc:
        raise RequestRefused(str(exc)) from exc


def _out_dir(request: BatchRequest) -> Path:
    """Where the run writes: ``out_dir``, or the folder of the ``into`` project."""
    if request.into is not None:
        return Path(request.into).parent
    return Path(str(request.out_dir))


def _log_path(request: BatchRequest, out_dir: Path) -> Path:
    if request.log:
        return Path(request.log)
    if request.into is not None:
        # Beside the project and named by it, so two projects in one folder keep two logs.
        return out_dir / f"{Path(request.into).stem}-batch-log.jsonl"
    return out_dir / "batch-log.jsonl"


def _sidecar_status(supervision: SidecarSupervision | None) -> str:
    """Whether the run would find a sidecar interpreter; nothing is launched."""
    if supervision is None:
        return "not needed (idealization not requested)"
    from tether.idealize.driver import SidecarError, resolve_sidecar_python

    try:
        found = resolve_sidecar_python(supervision.sidecar_python)
    except SidecarError as exc:
        then = (
            "idealization would be deferred"
            if supervision.defer_if_unavailable
            else "each movie's idealize stage would fail (--no-defer)"
        )
        return f"not found ({exc}); {then}"
    return f"found at {found} (the run checks that it starts before the first movie)"


def _rect_text(rect: tuple[int, ...] | None) -> str:
    return "[" + " ".join(str(v) for v in rect or ()) + "]"


def _frame_steps_settings(request: BatchRequest) -> tuple[str, ...]:
    """Return the frame-step and channel-recipe entries of the plan's settings line, if any.

    The frame steps are those of #1435 and the channel recipes those of #1436.
    """
    out = []
    if request.frame_steps is not None:
        out.append(f"frame-steps={request.frame_steps} (every movie)")
    if request.map_frame_steps is not None:
        out.append(f"map-frame-steps={request.map_frame_steps}")
    if request.donor_recipe is not None:
        out.append(f"donor-recipe={request.donor_recipe} (every movie)")
    if request.acceptor_recipe is not None:
        out.append(f"acceptor-recipe={request.acceptor_recipe} (every movie)")
    return tuple(out)


def _given_settings(request: BatchRequest) -> tuple[str, ...]:
    """Return the plan's entries for the map file, the condition and the frame time (#2644)."""
    out = []
    if request.map_path is not None:
        out.append(f"map={request.map_path}")
    if request.condition is not None:
        out.append(f"condition={request.condition} (every movie)")
    if request.frame_time is not None:
        out.append(f"frame-time={request.frame_time}s (each movie whose file records none)")
    return tuple(out)


def _extraction_settings(
    options: ExtractOptions, *, map_source: str | None, tdat: bool
) -> tuple[str, ...]:
    """Name the channel split and the detection the run would extract each movie with."""
    layout = options.channel_layout
    if map_source is not None:  # the file splits at its own crops, so donor_side is not used
        split: tuple[str, ...] = (f"channel-layout=from {map_source}",)
    elif layout is None:
        split = ("channel-layout=none", f"donor-side={options.donor_side}")
    elif layout.donor is None:  # a rectangles layout names its channels by rectangle
        split = (
            f"channel-layout={layout.kind}",
            f"donor-rect={_rect_text(layout.donor_rect)}",
            f"acceptor-rect={_rect_text(layout.acceptor_rect)}",
        )
    else:
        split = (f"channel-layout={layout.kind}", f"donor={layout.donor}")
    if tdat:  # the .tdat supplies both, and a choice beside it was refused
        return (*split, "detection-mode=from .tdat", "detection-threshold=from .tdat")
    threshold = options.detection_threshold
    return (
        *split,
        f"detection-mode={options.detection_mode}",
        f"detection-threshold={'mode default' if threshold is None else threshold}",
    )


def plan(request: BatchRequest) -> BatchPlan:
    """Say what [`run`][] would do with *request*, writing nothing.

    Raises [`RequestRefused`][tether.services.base.RequestRefused] for the same requests
    that [`run`][] refuses. An existing output project is opened read-only to read its
    checkpoint; the output directory is not created. With ``into``, a movie is hashed to
    find out whether it is already in the project, or the same as an earlier movie of the
    run, but only when the project or that earlier movie has its size. Without it, a
    movie is hashed to check that its existing output project was extracted from it, by
    the run's own identity check, but only when that project records a movie of its size.
    A pair is hashed as the run hashes it, both files, and is named by both files (#1609).
    With ``adapter``, a movie that another reader opens is planned to fail, as the run
    fails it; the check reads only the start of each file.
    """
    from tether.project.batch import _refused_reader
    from tether.project.batch_inputs import (
        describe_appends,
        describe_checkpoint,
        describe_project_stages,
    )

    extract_options, supervision = _settings(request)
    out_dir = _out_dir(request)
    jobs = _jobs(request, out_dir)
    into = Path(request.into) if request.into is not None else None
    refusals = [_refused_reader(job) for job in jobs]
    project_stages = ""
    if into is None:
        movies = tuple(
            PlannedMovie(
                movie=job.movie_path,
                output=job.output_path,
                acceptor=job.acceptor_path,
                action=f"will fail: {refusal}"
                if refusal is not None
                else describe_checkpoint(
                    job.output_path,
                    policy=request.policy,
                    overwrite=request.overwrite,
                    idealize=request.idealize,
                    movie=job.movie_path,
                    acceptor=job.acceptor_path,
                ),
            )
            for job, refusal in zip(jobs, refusals, strict=True)
        )
    else:
        actions = describe_appends(
            into,
            [job.movie_path for job in jobs],
            acceptors=[job.acceptor_path for job in jobs],
            refusals=refusals,
        )
        movies = tuple(
            PlannedMovie(
                movie=job.movie_path, output=into, action=action, acceptor=job.acceptor_path
            )
            for job, action in zip(jobs, actions, strict=True)
        )
        appending = any(
            m.action == "will be appended" or m.action.startswith("new project") for m in movies
        )
        if all(refusal is not None for refusal in refusals):
            # No movie reaches the project, so the run corrects and idealizes nothing.
            project_stages = "will not run: every movie fails the reader check (--adapter)"
        else:
            project_stages = describe_project_stages(
                into, idealize=request.idealize, appending=appending
            )
    map_source = None
    if request.tmap is not None:
        map_source = ".tmap"
    elif request.map_path is not None:
        map_source = "map file"
    settings = ", ".join(
        (
            f"policy={request.policy}",
            f"idealize={'on' if request.idealize else 'off'}",
            f"overwrite={'on' if request.overwrite else 'off'}",
            f"recursive={'on' if request.recursive else 'off'}",
            f"tmap={request.tmap or 'none'}",
            f"tdat={request.tdat or 'none'}",
            *((f"adapter={request.adapter}",) if request.adapter is not None else ()),
            *_given_settings(request),
            *_frame_steps_settings(request),
            *_extraction_settings(
                extract_options, map_source=map_source, tdat=request.tdat is not None
            ),
        )
    )
    if supervision is not None:
        settings += (
            f", max-restarts={supervision.max_restarts}, "
            f"sidecar-timeout={supervision.timeout}s, "
            f"defer={'on' if supervision.defer_if_unavailable else 'off'}"
        )
    return BatchPlan(
        movies=movies,
        out_dir=out_dir,
        log_path=_log_path(request, out_dir),
        settings=settings,
        sidecar=_sidecar_status(supervision),
        into=into,
        project_stages=project_stages,
        adapter=request.adapter,
    )


def run(
    request: BatchRequest,
    *,
    progress: _Progress | None = None,
    movie_root: Path | None = None,
    guard: Callable[[], None] | None = None,
    cancel: Any = None,
) -> BatchResult:
    """Run *request*.

    *progress*, when given, watches the run (#648): it is told the run's setup before the
    first movie is read, gets each structured-log event and is told when each movie starts
    and ends. It is a display, not part of the request, so it has no text form; an
    exception it raises is swallowed and costs no movie a stage.

    *movie_root* is the literal directory for relative movie arguments in a recipe.

    *guard* and *cancel* are for a run with ``into`` (#645). *guard* is the check of the
    writer lock that the caller holds on that project, and the run then takes no lock of its
    own. *cancel* is a token that stops the run between two stages of an extraction; the
    summary then says that the run was cancelled, and a later run of the same request does
    the rest. Both are as [`run_batch_into`][tether.project.batch.run_batch_into] takes them.

    Raises [`RequestRefused`][tether.services.base.RequestRefused] before any movie is read
    and before anything is written when the policy, the supervision settings or the
    extraction options are invalid, when a ``tdat`` comes with a ``detection_mode`` or
    ``detection_threshold``, when a ``tmap`` comes with a ``map_path``, when a
    ``channel_layout`` comes with either, when the ``condition`` or the ``frame_time`` cannot be
    recorded, when a movie argument gives no movie, or when two movies would write the same
    project and no parent folder name tells them apart; also when it gives both or neither
    of ``out_dir`` and ``into``, or ``overwrite`` with ``into``. It also refuses a ``pairs``
    that cannot be read as pairs of files (an odd count, a missing file or a folder, one file
    twice, or a file that is also a movie of ``movies``), ``pairs`` with a ``tmap``, a
    ``channel_layout`` or a ``donor_side`` but ``left``, and an ``adapter`` that names no
    reader. A movie that another reader opens than ``adapter`` names fails its extract
    stage. Raises
    [`CommandFailed`][tether.services.base.CommandFailed] when the output directory or the
    log cannot be written. A failed stage is not an error: it is in the summary.
    """
    from tether.project.batch import BatchLog, run_batch, run_batch_into

    extract_options, supervision = _settings(request)
    if request.into is None and (guard is not None or cancel is not None):
        raise RequestRefused("only a run with --into takes a writer-lock check or a cancel")
    out_dir = _out_dir(request)
    jobs = _jobs(request, out_dir, movie_root)
    try:
        out_dir.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        raise CommandFailed(f"cannot create output directory {out_dir}: {exc}") from exc
    log_path = _log_path(request, out_dir)
    if progress is not None:
        with contextlib.suppress(Exception):
            progress.run_started(
                n_movies=len(jobs),
                out_dir=out_dir if request.into is None else Path(request.into),
                policy=request.policy,
                idealize=request.idealize,
            )
    on_event = progress.event if progress is not None else None
    try:
        with BatchLog(path=log_path, on_event=on_event) as log:
            # The movie -> output mapping goes in the log first, so that a renamed output
            # (two movies with one file name) can be traced back to its movie (#653).
            for job in jobs:
                log.event(
                    movie=job.label,
                    stage="input",
                    status="mapped",
                    detail=f"{job.files_text} -> {job.output_path}",
                )
            if request.into is not None:
                summary = run_batch_into(
                    jobs,
                    request.into,
                    policy=request.policy,
                    extract_options=extract_options,
                    idealize=request.idealize,
                    supervision=supervision,
                    log=log,
                    progress=progress,
                    guard=guard,
                    cancel=cancel,
                )
            else:
                summary = run_batch(
                    jobs,
                    policy=request.policy,
                    extract_options=extract_options,
                    idealize=request.idealize,
                    supervision=supervision,
                    overwrite=request.overwrite,
                    log=log,
                    progress=progress,
                )
    except OSError as exc:
        raise CommandFailed(f"cannot write the batch output or log {log_path}: {exc}") from exc
    return BatchResult(summary=summary, log_path=log_path)
