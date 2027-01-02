# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""The ``tether`` command-line entry point (PRD §7.11, NFR-REPRO).

A thin headless front door over the service commands of [`tether.services`][]
(ADR-0100) and over [`tether.project`][]. ``tether --version`` reports the git-derived app
version (NFR-REPRO: "the app version is derived from git"). ``tether extract`` and
``tether batch`` are the command-line routes of two registered service commands: each
builds the command's request from its options, runs the command, and prints the result.
``tether extract`` runs the M1 native extraction pipeline (movie -> ``.tether``) — see
[`tether.services.extract`][]; ``tether batch`` runs the extract -> correct -> idealize
pipeline over many movies — see [`tether.services.batch`][]; ``tether idealize`` fits the
molecules of one project, or refits its stale models — see [`tether.services.idealize`][];
``tether map create``, ``check`` and ``show`` make, check and print a channel map file
for ``tether extract --map`` — see [`tether.cli_maps`][]; ``tether hand-off`` and
``tether return-leg`` run the standalone-tMAVEN round trip — see [`tether.services.handoff`][];
``tether deeplasi-import`` makes a project from a folder of Deep-LASI files — see
[`tether.services.deeplasi`][]; ``tether label reject`` rejects a molecule with a reason, or
gives its reject another — see [`tether.services.curation`][]; ``tether plot`` draws a saved
plot composition to a file — see [`tether.services.exports`][]; ``tether calibration-changed``
and ``tether calculate-again`` lead back from a stale correction version — see
[`tether.services.correction_events`][]; ``tether correct`` runs the correction pass and the
actions of the correction pages — see [`tether.cli_correct`][]; ``tether package`` writes,
checks and verifies a deposit package, and ``tether deposit`` makes, uploads and publishes its
Zenodo deposit — see [`tether.cli_deposit`][]; ``tether scan`` fits an analysis set with
several model families and state counts — see [`tether.cli_scan`][]. Their subcommands are made
from [`tether.services.registry.COMMANDS`][], and [`unrouted_commands`][] names any
registered command that has no route here. ``tether info`` prints a read-only summary of
what a project holds — see [`tether.project.summary`][]. ``tether metadata`` shows and
gives a project's movie metadata with its origin — see
[`tether.project.movie_metadata`][]. ``tether export`` writes the molecule table, the
trace text file or a subset project — see [`tether.cli_export`][]. ``tether status`` prints
the readiness of each stage of a project and its next step — see
[`tether.project.readiness`][]. ``tether lock recover`` removes a writer lock that a stopped
Tether process of this user left on this computer — see [`tether.cli_lock`][].

The CLI deliberately uses the standard-library `argparse` rather than a
third-party framework: a base ``conda-lock`` regeneration to add click/typer is
not justified by the current command surface (the pin-and-hold invariant). The
heavy imaging/IO stack is imported only when a service command runs, so that
``tether --version`` stays dependency-light.
"""

from __future__ import annotations

import argparse
import contextlib
import dataclasses
import os
import re
import shlex
import sys
from collections.abc import Callable, Mapping, Sequence
from typing import TYPE_CHECKING, Any

from tether import __version__
from tether.cli_apertures import add_apertures_parser, run_apertures
from tether.cli_correct import (
    CORRECT_ROUTE,
    add_correct_apply_parser,
    add_correct_approve_parser,
    add_correct_bleedthrough_parser,
    add_correct_contributor_parser,
    add_correct_override_parser,
    add_correct_report_parser,
    add_correct_run_parser,
    add_correct_show_parser,
    correct_apply_request,
    correct_approve_request,
    correct_bleedthrough_request,
    correct_contributor_request,
    correct_override_request,
    correct_report_request,
    correct_run_problems,
    correct_run_request,
    run_correct_apply,
    run_correct_approve,
    run_correct_bleedthrough,
    run_correct_contributor,
    run_correct_override,
    run_correct_report,
    run_correct_run,
    run_correct_show,
)
from tether.cli_deeplasi import (
    add_deeplasi_import_parser,
    deeplasi_import_request,
    deeplasi_import_warnings,
    run_deeplasi_import,
)
from tether.cli_deposit import (
    DEPOSIT_ROUTE,
    PACKAGE_ROUTE,
    add_deposit_draft_parser,
    add_deposit_publish_parser,
    add_deposit_reconcile_parser,
    add_deposit_status_parser,
    add_deposit_upload_parser,
    add_package_check_parser,
    add_package_create_parser,
    add_package_verify_parser,
    deposit_draft_request,
    deposit_reconcile_request,
    deposit_status_request,
    deposit_upload_request,
    escaped_draft_error,
    package_check_request,
    package_create_request,
    package_verify_request,
    run_deposit_draft,
    run_deposit_publish,
    run_deposit_reconcile,
    run_deposit_status,
    run_deposit_upload,
    run_package_check,
    run_package_create,
    run_package_verify,
)
from tether.cli_export import add_export_parser, run_export
from tether.cli_forms import FORM_ROUTE, build_request
from tether.cli_handoff import (
    add_hand_off_parser,
    add_return_leg_parser,
    hand_off_request,
    return_leg_request,
    run_hand_off,
    run_return_leg,
)
from tether.cli_lock import add_lock_parser, recover_hint, run_lock
from tether.cli_maps import (
    MAP_ROUTE,
    add_map_check_parser,
    add_map_create_parser,
    add_map_show_parser,
    map_check_problems,
    map_check_request,
    map_check_warnings,
    map_create_request,
    map_create_warnings,
    map_show_request,
    run_map_check,
    run_map_create,
    run_map_show,
)
from tether.cli_plot import add_plot_parser, plot_request, plot_warnings, run_plot
from tether.cli_results import (
    add_results_export_parser,
    add_results_list_parser,
    add_results_show_parser,
    run_results_export,
    run_results_list,
    run_results_show,
)
from tether.cli_scan import (
    add_scan_list_parser,
    add_scan_report_parser,
    add_scan_retry_parser,
    add_scan_run_parser,
    add_scan_select_parser,
    run_scan_list,
    run_scan_report,
    run_scan_retry,
    run_scan_run,
    run_scan_select,
    scan_retry_request,
    scan_run_request,
)
from tether.cli_sets import (
    add_set_add_parser,
    add_set_create_parser,
    add_set_edit_parser,
    add_set_freeze_parser,
    add_set_group_parser,
    add_set_relink_parser,
    add_set_remove_parser,
    add_set_replicates_parser,
    add_set_show_parser,
    run_set_change,
    run_set_freeze,
    run_set_show,
)
from tether.extract_choices import (
    COLOCALIZATION_POLICIES,
    DEFAULT_COLOCALIZATION_POLICY,
    DETECTION_MODES,
    DONOR_SIDES,
    PREALIGN_MODES,
)
from tether.idealize_choices import IDEALIZE_METHODS
from tether.services import (
    COMMANDS,
    ApproveRequest,
    ApproveResult,
    BatchRequest,
    BatchResult,
    CalculateAgainRequest,
    CalculateAgainResult,
    CalibrationChangedRequest,
    CalibrationChangedResult,
    CommandFailed,
    ConditionFitsRequest,
    ConditionFitsResult,
    ExtractRequest,
    ExtractResult,
    FinishReviewRequest,
    FinishReviewResult,
    IdealizeRequest,
    IdealizeResult,
    ImportRequest,
    ImportResult,
    LabelRejectRequest,
    LabelRejectResult,
    OpenCompositionRequest,
    OpenCompositionResult,
    ReextractRequest,
    ReextractResult,
    Request,
    RequestError,
    RequestRefused,
    SaveCompositionRequest,
    SaveCompositionResult,
    SidecarUnavailable,
)
from tether.services import run as run_service
from tether.services.correction_events import CALCULATE_AGAIN, CALIBRATION_CHANGED
from tether.services.deposit import DepositDraftRequest
from tether.services.profile import read_profile

if TYPE_CHECKING:
    # Annotation-only: the summary module pulls in h5py, which ``--version`` must not.
    from tether.project.batch import BatchSummary
    from tether.project.deposits import DepositRecord
    from tether.project.extract import ExtractionSummary
    from tether.project.readiness import ProjectReadiness
    from tether.project.summary import CurationCounts, ProjectSummary
    from tether.services.correction_commands import (
        CorrectBleedthroughRequest,
        CorrectBleedthroughResult,
    )
    from tether.services.import_movies import ImportedMovie
    from tether.services.recipe import ApprovalStop, StepOutcome


#: The attribute of the parsed namespace that names the extraction flags given on the
#: command line (``_ExplicitStore``), so ``--profile`` can refuse them (#349).
_EXPLICIT = "explicit_extraction_flags"

#: What ``--profile`` and ``--tdat`` say about each other, in the help of both commands.
_TDAT_RULE = (
    "a .tdat sets detection_mode and detection_threshold, and no other option; it is "
    "refused with --detection-mode/--detection-threshold or with a --profile that sets "
    "either, and every other option keeps its value"
)


class _ExplicitStore(argparse.Action):
    """Store an option's value and remember that the option was given (#349).

    argparse calls an action only for an option on the command line, so this tells a flag
    given at its default from a flag left out, which a default cannot.
    """

    def __call__(
        self,
        parser: argparse.ArgumentParser,
        namespace: argparse.Namespace,
        values: object,
        option_string: str | None = None,
    ) -> None:
        setattr(namespace, self.dest, values)
        given = getattr(namespace, _EXPLICIT, frozenset())
        setattr(namespace, _EXPLICIT, given | {option_string or self.dest})


def build_parser() -> argparse.ArgumentParser:
    """Construct the top-level ``tether`` argument parser."""
    parser = argparse.ArgumentParser(
        prog="tether",
        description="Tether - a single-molecule FRET desktop suite (headless core).",
    )
    parser.add_argument(
        "--version",
        action="version",
        version=f"tether {__version__}",
        help="show the git-derived Tether version and exit",
    )
    subparsers = parser.add_subparsers(dest="command", metavar="<command>")
    for entry in COMMANDS:
        # A registered command with no route fails here, for every CLI call, as well as
        # in the test that names it (unrouted_commands).
        _ROUTES[entry.name].add_parser(subparsers, entry.summary)
    add_correct_show_parser(subparsers)
    add_deposit_publish_parser(subparsers)
    _add_run_parser(subparsers)
    _add_info_parser(subparsers)
    _add_metadata_parser(subparsers)
    add_export_parser(subparsers)
    add_apertures_parser(subparsers)
    _add_status_parser(subparsers)
    add_lock_parser(subparsers)
    return parser


def _warn_conflict_copies(project_path: str | os.PathLike[str]) -> None:
    """Print one stderr warning when ``project_path`` has sync-conflict siblings (§5.4).

    The CLI's half of detect-and-surface: the same text the GUI's open-project banner
    shows ([`tether.services.notices.conflict_copy_warning`][]). Advisory only — it never
    changes the exit code and never touches the conflict copies.

    Every command that prints the warning, ``tether export`` included, prints it here, so
    the file names in it are escaped in one place where they are not printable, by the
    rule ``tether batch`` uses for a movie name (#1616, #1727): a name holding a line break
    or a terminal control sequence must not split the line or act on the terminal. A
    printable name is unchanged.
    """
    from tether.services.notices import conflict_copy_warning

    warning = conflict_copy_warning(project_path)
    if warning is not None:
        from tether.project.batch import _printable  # noqa: PLC0415, PLC2701 - one escaping rule

        print(_printable(f"  warning: {warning}."), file=sys.stderr)


def _warn_apparent_e() -> None:
    """Print the apparent-E warning on stderr, after a command analyzed apparent E (#933).

    It is the sentence of [`tether.services.notices.apparent_e_warning`][], which the Analyze
    section shows above each plot of apparent E: no command applies the leakage factor α or
    γ to what it fits or summarizes. Here it names the guide's file, where the application
    links its page. Advisory only: stdout and the exit code are unchanged.
    """
    from tether.services.notices import apparent_e_warning

    print(f"  warning: {apparent_e_warning()}.", file=sys.stderr)


def _result_warnings(request: Request, result: object) -> list[str]:
    """The warning lines about the result of a command, each escaped where not printable (#2561).

    The one rule for the command alone and for a step of ``tether run``, so the two texts
    cannot differ: ``warnings`` of the command's [`_Route`][] makes the lines. A command with
    no such rule, and a step with no result, have none.
    """
    route = _ROUTES.get(request.COMMAND)
    if route is None or route.warnings is None or result is None:
        return []
    return _printable_lines(route.warnings(request, result))


def _print_result_warnings(request: Request, result: object) -> None:
    """Print the warning lines of a command that runs alone, on stderr."""
    for line in _result_warnings(request, result):
        print(line, file=sys.stderr)


def _result_problems(request: Request, result: object) -> list[str]:
    """The lines that say why the exit code of a command that gave ``result`` is not ``0`` (#2654).

    The rule of [`_result_warnings`][], for ``problems`` of the command's [`_Route`][]: one text
    for the command alone and for a step of ``tether run``, which ends as failed.
    """
    route = _ROUTES.get(request.COMMAND)
    if route is None or route.problems is None or result is None:
        return []
    return _printable_lines(route.problems(request, result))


def _print_result_problems(request: Request, result: object) -> bool:
    """Print the problem lines of a command that runs alone; return whether it has one."""
    lines = _result_problems(request, result)
    for line in lines:
        print(line, file=sys.stderr)
    return bool(lines)


#: The ``--frame-steps`` help text of ``extract``, ``reextract`` and ``batch`` (#1435).
_FRAME_STEPS_HELP = (
    "steps applied to the whole of every frame before the channel split, in order, "
    "separated by commas: 'rotate 90|180|270' (clockwise; 'rotate 90' is ImageJ's Rotate "
    "90 Degrees Right), 'flip h|v|vh', 'translate DOWN RIGHT' (whole pixels) and 'crop "
    "Y1 X1 Y2 X2' (1-based, inclusive); no pixel is resampled. The map's or layout's cut "
    "is read in the frame after them. They replace the map's default; 'none' is no steps"
)
_MAP_FRAME_STEPS_HELP = (
    "with --tmap: the .tmap's default frame steps (it holds none of its own), kept with "
    "the map's record in the project; a movie's --frame-steps replaces it"
)


def _add_frame_steps_arguments(parser: argparse.ArgumentParser, *, batch: bool = False) -> None:
    """Add ``--frame-steps`` and ``--map-frame-steps`` to an extraction command (#1435)."""
    parser.add_argument(
        "--frame-steps",
        default=None,
        metavar="STEPS",
        help=_FRAME_STEPS_HELP + (" (one value for every movie)" if batch else ""),
    )
    parser.add_argument(
        "--map-frame-steps", default=None, metavar="STEPS", help=_MAP_FRAME_STEPS_HELP
    )


#: The ``--donor-recipe`` and ``--acceptor-recipe`` help text (#1436, ADR-0164).
_RECIPE_HELP = (
    "a recipe for the {channel} channel, run on it after the channel split (the cut of "
    "{split}): steps as for --frame-steps, such as 'flip h' or 'rotate 90'. Beside {maps} "
    "it may only turn and flip the channel, back into the orientation the map was made in; "
    "'none' is no recipe"
)


def _add_recipe_arguments(
    parser: argparse.ArgumentParser, *, batch: bool = False, reextract: bool = False
) -> None:
    """Add ``--donor-recipe`` and ``--acceptor-recipe`` to an extraction command (#1436).

    They are a movie's channel recipes, not extraction options, so like the frame steps they
    are not fields of an extraction profile and may be given beside ``--profile``.
    """
    maps = "--tmap or --map"
    split = f"{maps}, the layout or the pair file"
    if batch:
        suffix = " (one value for every movie)"
    elif reextract:
        suffix = (
            "; without it, the recipe the movie was last extracted with, refused beside "
            "another map or on another cut"
        )
    else:
        suffix = ""
    for channel in ("donor", "acceptor"):
        parser.add_argument(
            f"--{channel}-recipe",
            default=None,
            metavar="RECIPE",
            help=_RECIPE_HELP.format(channel=channel, maps=maps, split=split) + suffix,
        )


#: The channel layout kinds (#908) and the donor positions of a half layout, as
#: [`tether.imaging.layout`][] names them; kept here so that the parser imports no imaging
#: code, and a test checks that the two agree.
_LAYOUT_KINDS = ("side-by-side", "top-bottom", "rectangles")
_LAYOUT_DONORS = ("left", "right", "top", "bottom")


def _rect(text: str) -> tuple[int, ...]:
    """Parse ``Y1,X1,Y2,X2`` (commas or spaces) into the four integers of a rectangle."""
    parts = text.replace(",", " ").split()
    try:
        values = tuple(int(part) for part in parts)
    except ValueError:
        values = ()
    if len(values) != 4:
        raise argparse.ArgumentTypeError(
            f"{text!r} is not a rectangle: give four whole numbers Y1,X1,Y2,X2 (1-based, inclusive)"
        )
    return values


def _add_layout_arguments(parser: argparse.ArgumentParser) -> None:
    """Add the four channel layout options (#908, #914) to an extraction command.

    They are the four layout fields of an extraction profile, so they are refused beside
    ``--profile`` as the other extraction flags are.
    """
    parser.add_argument(
        "--channel-layout",
        action=_ExplicitStore,
        default=None,
        choices=_LAYOUT_KINDS,
        help=(
            "where the two channels are in each frame: 'side-by-side', 'top-bottom' or "
            "'rectangles' (with --donor-rect and --acceptor-rect); unset is the left/right "
            "split that --donor-side gives. Refused with --tmap or --map, which split at "
            "their own geometry"
        ),
    )
    parser.add_argument(
        "--layout-donor",
        dest="channel_layout_donor",
        action=_ExplicitStore,
        default=None,
        choices=_LAYOUT_DONORS,
        help=(
            "with --channel-layout side-by-side or top-bottom: the donor half, left or "
            "right, or top or bottom (default: the first)"
        ),
    )
    parser.add_argument(
        "--donor-rect",
        dest="channel_layout_donor_rect",
        action=_ExplicitStore,
        type=_rect,
        default=None,
        metavar="Y1,X1,Y2,X2",
        help="with --channel-layout rectangles: the donor rectangle, 1-based and inclusive",
    )
    parser.add_argument(
        "--acceptor-rect",
        dest="channel_layout_acceptor_rect",
        action=_ExplicitStore,
        type=_rect,
        default=None,
        metavar="Y1,X1,Y2,X2",
        help="with --channel-layout rectangles: the acceptor rectangle, 1-based and inclusive",
    )


def _add_extract_parser(subparsers: argparse._SubParsersAction, summary: str) -> None:
    """Register the ``extract`` subcommand (movie -> ``.tether``)."""
    extract = subparsers.add_parser(
        "extract",
        help=summary,
        description=(
            "Run the native extraction pipeline (split -> detect -> register -> "
            "colocalize -> integrate) on a dual-channel movie (TIFF, CZI, ND2 or cellSens .vsi) "
            "and write a new .tether project."
        ),
    )
    extract.add_argument(
        "movie", help="path to the dual-channel movie (TIFF, CZI, ND2 or cellSens .vsi)"
    )
    extract.add_argument(
        "-o", "--output", required=True, help="path to the .tether project to create"
    )
    extract.add_argument(
        "--overwrite", action="store_true", help="overwrite an existing output project"
    )
    extract.add_argument(
        "--donor-side",
        action=_ExplicitStore,
        default="left",
        choices=DONOR_SIDES,
        help="which horizontal half is the donor channel (default: left)",
    )
    _add_layout_arguments(extract)
    extract.add_argument(
        "--acceptor-movie",
        default=None,
        metavar="PATH",
        help=(
            "the acceptor movie of a movie pair: movie is then the donor movie, and each "
            "file is one whole channel of one acquisition, so no layout or --donor-side "
            "applies"
        ),
    )
    extract.add_argument(
        "--adapter",
        default=None,
        metavar="NAME",
        help=(
            "the reader that must open the movie, such as TIFF, CZI, ND2, SIF, "
            "'cellSens VSI', SIRA or AVI; a movie that another reader opens is refused. "
            "The file's content picks the reader, so this checks it and never overrides it"
        ),
    )
    extract.add_argument(
        "--detection-mode",
        action=_ExplicitStore,
        # None, not "wavelet": an explicit choice must stay distinguishable from no
        # flag, for the --tdat conflict check in _run_extract.
        default=None,
        choices=DETECTION_MODES,
        help=(
            "particle-detection method (Deep-LASI findPart mode; default: wavelet). "
            "'intensity'/'bandpass'/'zmw' also honor --detection-threshold. "
            "Mutually exclusive with --tdat, which supplies the mode"
        ),
    )
    extract.add_argument(
        "--detection-threshold",
        action=_ExplicitStore,
        type=float,
        default=None,
        metavar="FRAC",
        help=(
            "detection threshold as a fraction of the detection-image max, in [0, 1) "
            "(intensity/bandpass/zmw modes only; default: each mode's own — intensity 0.5, "
            "bandpass 0.98, zmw 0.5; ignored by wavelet). Mutually exclusive with --tdat"
        ),
    )
    extract.add_argument(
        "--window",
        action=_ExplicitStore,
        type=int,
        default=21,
        help="aperture / crop-box side length in px, odd (default: 21)",
    )
    extract.add_argument(
        "--min-separation",
        action=_ExplicitStore,
        type=float,
        default=None,
        help=(
            "minimum spot separation in px; unset uses each detection mode's faithful "
            "default (wavelet 8, intensity/bandpass/zmw 3)"
        ),
    )
    extract.add_argument(
        "--detection-block",
        action=_ExplicitStore,
        type=int,
        default=50,
        help="moving-average block size for the detection image (default: 50)",
    )
    extract.add_argument(
        "--prealign",
        action=_ExplicitStore,
        default="translation",
        choices=PREALIGN_MODES,
        help="registration prealign degrees of freedom (default: translation)",
    )
    extract.add_argument(
        "--pair-tol",
        action=_ExplicitStore,
        type=float,
        default=2.0,
        help="control-point pairing tolerance in px (default: 2)",
    )
    extract.add_argument(
        "--coloc-distance",
        action=_ExplicitStore,
        type=float,
        default=3.0,
        help="acceptor colocalization distance in px (default: 3)",
    )
    extract.add_argument(
        "--colocalization",
        action=_ExplicitStore,
        default=DEFAULT_COLOCALIZATION_POLICY,
        choices=COLOCALIZATION_POLICIES,
        help=(
            "which molecules to keep: 'partner-in-both' keeps a donor spot only when an "
            "acceptor spot was detected at its mapped position (Deep-LASI's rule); "
            "'donor-anchored' keeps every donor spot, for weak-acceptor and low-FRET "
            "samples (default: partner-in-both)"
        ),
    )
    extract.add_argument(
        "--count-only",
        action="store_true",
        help=(
            "run detection, registration and colocalization, print the molecule count "
            "of each colocalization rule, and write nothing"
        ),
    )
    extract.add_argument(
        "--rms-gate",
        action=_ExplicitStore,
        type=float,
        default=0.5,
        help="registration RMS-residual gate in px (default: 0.5)",
    )
    extract.add_argument(
        "--tmap",
        default=None,
        metavar="PATH",
        help=(
            "apply an imported Deep-LASI .tmap instead of a native fit; splits at "
            "the .tmap's own channel geometry (--donor-side is then ignored); "
            "cannot be combined with --map"
        ),
    )
    extract.add_argument(
        "--map",
        dest="map_path",
        default=None,
        metavar="PATH",
        help=(
            "apply a saved Tether .npz map file (from 'tether map create') instead "
            "of a native fit; splits at the map's own channel geometry (--donor-side is "
            "then ignored). Precedence: the native fit runs only when neither --tmap nor "
            "--map is given, and the two cannot be combined; --tdat sets detection only "
            "and composes with any of them"
        ),
    )
    extract.add_argument(
        "--optics",
        dest="map_optics",
        default=None,
        metavar="TEXT",
        help=(
            "with --map: the optics text of this movie; a map whose own optics text "
            "differs is refused unless --confirm-optics is given"
        ),
    )
    extract.add_argument(
        "--confirm-optics",
        action="store_true",
        help="with --map: use the map although its optics text differs from --optics",
    )
    extract.add_argument(
        "--tdat",
        default=None,
        metavar="PATH",
        help=(
            "auto-apply the particle-detection mode decoded from a Deep-LASI .tdat "
            "(temp/ParticleDetectionMode), so extraction matches the method the movie "
            f"was detected with; {_TDAT_RULE}"
        ),
    )
    extract.add_argument(
        "--profile",
        default=None,
        metavar="PATH",
        help=(
            "read every extraction option from an extraction profile (a JSON "
            "file; see docs/cli.md); an option the file leaves out keeps its default. "
            "It cannot be combined with an option flag (--donor-side ... --rms-gate, "
            "and the four layout options)"
        ),
    )
    _add_frame_steps_arguments(extract)
    _add_recipe_arguments(extract)
    extract.add_argument(
        "--condition",
        default=None,
        metavar="NAME",
        help=(
            "the name of the movie's condition: its molecules take the condition the file "
            "name parses to with this name, and the condition's row is written, so it is "
            "not left dangling (default: the condition the file name parses to)"
        ),
    )
    extract.add_argument(
        "--frame-time",
        type=float,
        default=None,
        metavar="SECONDS",
        help=(
            "seconds per frame for a movie whose file records none, recorded with origin "
            "user and not verified (tether metadata --confirm-frame-time verifies it); a "
            "movie whose file records one keeps it"
        ),
    )


class _ProfileRefused(Exception):
    """The ``--profile`` of a command line cannot be used; the message says why."""


def _profile_values(args: argparse.Namespace) -> dict[str, object] | None:
    """Read ``--profile`` into the extraction fields, or ``None`` without one.

    Raises [`_ProfileRefused`][] when the file is not a valid profile, when an extraction
    flag is given beside it, or when it sets a detection field beside ``--tdat``.
    """
    if args.profile is None:
        return None
    given = sorted(getattr(args, _EXPLICIT, frozenset()))
    if given:
        raise _ProfileRefused(
            f"--profile cannot be combined with {', '.join(given)}: the profile sets every "
            "extraction option; change the value in the profile instead"
        )
    try:
        profile = read_profile(args.profile)
    except RequestError as exc:
        raise _ProfileRefused(str(exc)) from exc
    if args.tdat is not None and profile.sets_detection():
        raise _ProfileRefused(
            f"extraction profile {args.profile} sets detection_mode/detection_threshold, "
            "which cannot be combined with --tdat (the .tdat supplies them); set them to "
            "null in the profile or drop --tdat"
        )
    return profile.extraction_values()


def _extract_request(args: argparse.Namespace) -> ExtractRequest:
    """Build the ``extract`` request from the parsed options or the ``--profile``.

    Raises [`_ProfileRefused`][] for a ``--profile`` that cannot be used.
    """
    values = _profile_values(args)
    if values is None:
        # The seven fields with no flag keep their request defaults.
        values = {
            **_layout_values(args),
            "donor_side": args.donor_side,
            "detection_mode": args.detection_mode,
            "detection_threshold": args.detection_threshold,
            "window": args.window,
            "min_separation": args.min_separation,
            "detection_block": args.detection_block,
            "prealign": args.prealign,
            "pair_tol": args.pair_tol,
            "coloc_distance": args.coloc_distance,
            "colocalization": args.colocalization,
            "rms_gate": args.rms_gate,
        }
    return ExtractRequest(
        movie=args.movie,
        output=args.output,
        overwrite=args.overwrite,
        tmap=args.tmap,
        tdat=args.tdat,
        map_path=args.map_path,
        map_optics=args.map_optics,
        confirm_optics=args.confirm_optics,
        count_only=args.count_only,
        frame_steps=args.frame_steps,
        map_frame_steps=args.map_frame_steps,
        acceptor_movie=args.acceptor_movie,
        adapter=args.adapter,
        donor_recipe=args.donor_recipe,
        acceptor_recipe=args.acceptor_recipe,
        condition=args.condition,
        frame_time=args.frame_time,
        **values,  # type: ignore[arg-type]
    )


def _describe_condition_and_frame_time(summary: ExtractionSummary) -> str:
    """One line naming the movie's condition and its frame time with the origin (#1951)."""
    if summary.condition_name is not None:
        condition = f"condition {summary.condition_name} ({summary.condition_id})"
    else:
        condition = f"condition {summary.condition_id} (from the file name)"
    if summary.frame_time_origin == "unknown":
        time = (
            "frame time not given: the time axis is in frames and rates in s^-1 are not "
            "available (tether metadata --frame-time gives one)"
        )
    elif summary.frame_time_origin == "user":
        time = f"frame time {summary.frame_time:g} s, from you, not verified"
    else:
        time = f"frame time {summary.frame_time:g} s, from the file"
    return f"{condition}; {time}"


def _layout_values(args: argparse.Namespace) -> dict[str, object]:
    """The four channel layout fields from their options (``None`` for each one left out)."""
    return {
        "channel_layout": args.channel_layout,
        "channel_layout_donor": args.channel_layout_donor,
        "channel_layout_donor_rect": args.channel_layout_donor_rect,
        "channel_layout_acceptor_rect": args.channel_layout_acceptor_rect,
    }


def _describe_rule_counts(chosen: str, counts: Mapping[str, int]) -> str:
    """One line naming the rule that ran and what the other rule would have kept."""
    others = ", ".join(f"{rule} would keep {n}" for rule, n in counts.items() if rule != chosen)
    return f"{chosen} kept {counts.get(chosen, 0)}" + (f" ({others})" if others else "")


def _donor_side_note(request: ExtractRequest, summary: ExtractionSummary) -> str:
    """The sentence of the donor-side check of an extraction, with its remedy (#646, ADR-0070)."""
    check = summary.donor_side_check
    assert check is not None  # the callers ask only for a run that made the check
    if check.swapped and request.acceptor_movie is not None:
        from tether.imaging.side_check import exchanged_recipe_flags  # noqa: PLC0415

        # A pair takes no --donor-side and no layout: its channels are its two files,
        # so the remedy is to exchange them (#914), and each file's recipe with it.
        note = (
            f"{check.n_swapped} of {check.n_events} bleach events are consistent with "
            "swapped donor and acceptor files; extract the pair again with the two files "
            f"exchanged ({os.path.basename(request.acceptor_movie)} as the movie and "
            f"{os.path.basename(request.movie)} as --acceptor-movie)"
        )
        flags = exchanged_recipe_flags(summary.donor_recipe, summary.acceptor_recipe)
        return f"{note}, and with {flags}" if flags else note
    return check.describe(
        donor_side=request.donor_side,
        # A .tmap or a map file sets the channel split, not --donor-side.
        imported_map=summary.registration_source != "native",
        # A --map run names its map file, never the .tmap it did not use.
        map_file=None if request.map_path is None else os.path.basename(request.map_path),
        channel_layout=summary.channel_layout,
        # A recipe follows its channel, so the remedy exchanges the flags too (#1730).
        donor_recipe=summary.donor_recipe,
        acceptor_recipe=summary.acceptor_recipe,
    )


def _extract_warnings(request: ExtractRequest, result: ExtractResult) -> list[str]:
    """The ``warning:`` lines of an ``extract``: its registration, and halves that look swapped."""
    summary = result.summary
    if summary is None:  # --count-only writes nothing
        return []
    lines = []
    if summary.low_confidence_registration:
        # A map file is judged against its own gate, not --rms-gate (#353).
        gate = request.rms_gate if summary.rms_gate is None else summary.rms_gate
        lines.append(
            f"  warning: registration RMS {summary.rms_residual:.3f} px exceeds the "
            f"{gate:g} px gate ({summary.n_control_points} control points); "
            "molecules tagged 'low-confidence-registration'."
        )
    if summary.donor_side_check is not None and summary.donor_side_check.swapped:
        lines.append(f"  warning: {_donor_side_note(request, summary)}.")
    return lines


def _run_extract(args: argparse.Namespace) -> int:
    """Handle ``tether extract``; a failed extraction or an unusable profile is exit code 1."""
    try:
        request = _extract_request(args)
    except _ProfileRefused as exc:
        print(f"tether extract: {exc}", file=sys.stderr)
        return 1
    try:
        result: ExtractResult = run_service(request)
    except CommandFailed as exc:
        print(f"tether extract: {exc}", file=sys.stderr)
        # A lock that a stopped Tether of this user left here refuses the overwrite: name
        # the command that recovers it (#1721).
        hint = recover_hint(request.output, exc.__cause__) if request.overwrite else None
        if hint is not None:
            print(hint, file=sys.stderr)
        return 1

    summary = result.summary
    if summary is None:  # --count-only: the counts before a run, nothing written
        movie = request.movie
        if request.acceptor_movie is not None:  # a movie pair is counted as one (#1609)
            movie = f"the movie pair {request.movie} + {request.acceptor_movie}"
        print(f"Molecules in {movie} under each colocalization rule (nothing written):")
        for rule, count in result.rule_counts.items():
            chosen = " (selected)" if rule == request.colocalization else ""
            print(f"  {rule}: {count}{chosen}")
        return 0
    print(f"Extracted {summary.n_molecules} molecule(s) -> {summary.output_path}")
    if request.condition is not None or request.frame_time is not None:
        print(f"  {_describe_condition_and_frame_time(summary)}")
    print(f"  colocalization: {_describe_rule_counts(summary.colocalization, result.rule_counts)}")
    if request.acceptor_movie is not None:
        print(f"  movie pair: acceptor movie {os.path.basename(request.acceptor_movie)}")
    if summary.registration_source == "imported":
        print(f"  registration: imported from {request.tmap}")
    elif summary.registration_source == "map-file":
        print(f"  registration: map file {request.map_path}")
    if request.tdat is not None:
        print(f"  detection: mode '{summary.detection_mode}' from {request.tdat}")
    if summary.frame_steps_source is not None:
        print(f"  frame steps: {summary.frame_steps} (from the {summary.frame_steps_source})")
    if summary.donor_recipe is not None or summary.acceptor_recipe is not None:
        donor, acceptor = (
            "none" if recipe is None else str(recipe)
            for recipe in (summary.donor_recipe, summary.acceptor_recipe)
        )
        print(f"  channel recipes: donor {donor}, acceptor {acceptor}")
    _print_result_warnings(request, result)
    # A donor-side check that does not warn is one informational line (#646, ADR-0070).
    if summary.donor_side_check is not None and not summary.donor_side_check.swapped:
        print(f"  donor side: {_donor_side_note(request, summary)}.")
    _warn_conflict_copies(summary.output_path)
    return 0


def _add_reextract_parser(subparsers: argparse._SubParsersAction, summary: str) -> None:
    """Register the ``reextract`` subcommand (a movie of a project, as a new generation)."""
    reextract = subparsers.add_parser(
        "reextract",
        help=summary,
        description=(
            "Extract a movie that a .tether project holds again, as a new trace generation "
            "(ADR-0136). The molecules that did not move keep their key, labels, category "
            "and window, marked carried; every fit and correction of the movie becomes "
            "stale; the previous generation stays readable. Prints the carried, new and "
            "lost molecules."
        ),
    )
    reextract.add_argument("project", help="the .tether project that holds the movie")
    reextract.add_argument(
        "movie", help="the movie file; its bytes must be the ones the project recorded"
    )
    reextract.add_argument(
        "--acceptor-movie",
        default=None,
        metavar="PATH",
        help=(
            "the acceptor movie, when the project holds movie as the donor of a movie pair; "
            "both files must be the ones the project recorded"
        ),
    )
    reextract.add_argument(
        "--map",
        dest="map_path",
        default=None,
        metavar="PATH",
        help=(
            "apply a saved Tether .npz map file instead of a native fit; cannot be "
            "combined with --tmap"
        ),
    )
    reextract.add_argument(
        "--tmap",
        default=None,
        metavar="PATH",
        help="apply an imported Deep-LASI .tmap instead of a native fit",
    )
    reextract.add_argument(
        "--tdat",
        default=None,
        metavar="PATH",
        help=f"apply the particle-detection mode decoded from a Deep-LASI .tdat; {_TDAT_RULE}",
    )
    reextract.add_argument(
        "--profile",
        default=None,
        metavar="PATH",
        help=(
            "read every extraction option from an extraction profile (a JSON file); "
            "without one, each option has the default of tether extract"
        ),
    )
    reextract.add_argument(
        "--match-px",
        type=float,
        default=None,
        metavar="PX",
        help=('the "did not move" distance in pixels (default: GENERATION_MATCH_PX, 0.5)'),
    )
    _add_frame_steps_arguments(reextract)
    _add_recipe_arguments(reextract, reextract=True)


def _reextract_request(args: argparse.Namespace) -> ReextractRequest:
    """Build the ``reextract`` request; raise [`_ProfileRefused`][] for a bad ``--profile``."""
    values = _profile_values(args) or {}
    return ReextractRequest(
        project=args.project,
        movie=args.movie,
        tmap=args.tmap,
        tdat=args.tdat,
        map_path=args.map_path,
        match_px=args.match_px,
        frame_steps=args.frame_steps,
        map_frame_steps=args.map_frame_steps,
        acceptor_movie=args.acceptor_movie,
        donor_recipe=args.donor_recipe,
        acceptor_recipe=args.acceptor_recipe,
        **values,  # type: ignore[arg-type]
    )


def _run_reextract(args: argparse.Namespace) -> int:
    """Handle ``tether reextract``; a failed run or an unusable profile is exit code 1."""
    try:
        request = _reextract_request(args)
    except _ProfileRefused as exc:
        print(f"tether reextract: {exc}", file=sys.stderr)
        return 1
    try:
        result: ReextractResult = run_service(request)
    except CommandFailed as exc:
        print(f"tether reextract: {exc}", file=sys.stderr)
        return 1
    generation = result.summary.generation
    counts = result.reconciliation.counts
    print(
        f"Extracted {result.summary.extraction.n_molecules} molecule(s) as generation "
        f"{generation.generation} of movie {generation.movie_id} -> {request.project}"
    )
    print(
        f"  {counts.carried} carried ({counts.waiting} waiting for confirmation), "
        f"{counts.new} new, "
        f"{counts.lost} lost. The fits and corrections of the movie are stale"
    )
    _warn_conflict_copies(request.project)
    return 0


#: ``tether batch`` exit codes (#647). ``1`` takes precedence over ``3``: a run with a
#: failed movie exits ``1`` whether or not a stage was also deferred.
BATCH_EXIT_OK = 0
BATCH_EXIT_FAILED = 1
BATCH_EXIT_USAGE = 2
BATCH_EXIT_DEFERRED = 3

BATCH_EXIT_MEANINGS: dict[int, str] = {
    BATCH_EXIT_OK: "every requested stage ran for every movie",
    BATCH_EXIT_FAILED: "at least one movie had a failed stage, or the output could not be written",
    BATCH_EXIT_USAGE: "a usage error: bad arguments, or the run refused to start",
    BATCH_EXIT_DEFERRED: (
        "no movie failed, but a requested stage was deferred for at least one movie"
    ),
}


def _batch_exit_code_epilog() -> str:
    """The ``exit codes:`` block of ``tether batch --help``, one code per line."""
    lines = ["exit codes:"]
    for code, meaning in sorted(BATCH_EXIT_MEANINGS.items()):
        lines.append(f"  {code}  {meaning}")
    lines.append(f"  {BATCH_EXIT_FAILED} takes precedence over {BATCH_EXIT_DEFERRED}.")
    return "\n".join(lines)


def batch_exit_code(summary: BatchSummary) -> int:
    """The exit code for a finished batch run: ``1``, then ``3``, then ``0``.

    A stage the user did not ask for is recorded
    ``not-requested``, never ``deferred``, so ``--no-idealize`` alone never yields ``3``.
    """
    if summary.n_failed > 0:
        return BATCH_EXIT_FAILED
    if summary.n_deferred > 0:
        return BATCH_EXIT_DEFERRED
    return BATCH_EXIT_OK


def _add_batch_parser(subparsers: argparse._SubParsersAction, summary: str) -> None:
    """Register the ``batch`` subcommand (many movies -> per-movie ``.tether``)."""
    batch = subparsers.add_parser(
        "batch",
        help=summary,
        # Raw, so that the exit-code table in the epilog keeps one code per line; the
        # description is wrapped by hand for the same reason.
        formatter_class=argparse.RawDescriptionHelpFormatter,
        description=(
            "Headless batch runner (FR-BATCH): process each movie into its own\n"
            ".tether under --out-dir, or every movie into one project with --into,\n"
            "isolating failures (continue-on-error) and checkpointing per stage so a\n"
            "re-run resumes only the incomplete stages. Prints an end-of-run summary\n"
            "and writes a JSONL structured log."
        ),
        epilog=_batch_exit_code_epilog(),
    )
    batch.add_argument(
        "movies",
        nargs="*",
        help=(
            "dual-channel movies (TIFF, CZI, ND2 or cellSens .vsi): files, folders (the movies "
            "directly inside) or quoted patterns such as 'data/*.tif', which Tether expands "
            "in every shell; one or more, unless --pair gives a movie pair"
        ),
    )
    batch.add_argument(
        "--pair",
        nargs=2,
        action="append",
        default=None,
        metavar=("DONOR", "ACCEPTOR"),
        help=(
            "a movie pair: the donor movie and the acceptor movie of one acquisition, each "
            "file one whole channel, extracted as one movie and named by the donor movie; "
            "repeat it for each pair. A pair takes no --tmap and no layout option"
        ),
    )
    batch.add_argument(
        "--adapter",
        default=None,
        metavar="NAME",
        help=(
            "the reader that must open every movie and both files of every pair; a movie "
            "that another reader opens fails its extract stage. See tether extract --adapter"
        ),
    )
    batch.add_argument(
        "--recursive",
        action="store_true",
        help="a folder argument also includes the movies in its sub-folders",
    )
    batch.add_argument(
        "--dry-run",
        action="store_true",
        help=(
            "print each movie, its output and what the run would do, then exit 0; "
            "nothing is written, and no movie is read except to hash it under --into "
            "and, with --adapter, to read the start of each file"
        ),
    )
    destination = batch.add_mutually_exclusive_group(required=True)
    destination.add_argument(
        "-d",
        "--out-dir",
        default=None,
        help="directory for the per-movie .tether projects (created if absent)",
    )
    destination.add_argument(
        "--into",
        default=None,
        metavar="PROJECT.tether",
        help=(
            "append every movie to this one project (created by the first movie if "
            "absent); a movie already in it is skipped, and correct and idealize run "
            "once over the whole project"
        ),
    )
    batch.add_argument(
        "--tmap",
        default=None,
        metavar="PATH",
        help=(
            "a shared imported Deep-LASI .tmap applied to every movie; cannot be combined "
            "with --map"
        ),
    )
    batch.add_argument(
        "--map",
        dest="map_path",
        default=None,
        metavar="PATH",
        help=(
            "a saved Tether .npz map file (from 'tether map create') applied to every movie "
            "instead of a native fit; cannot be combined with --tmap or a layout option"
        ),
    )
    batch.add_argument(
        "--tdat",
        default=None,
        metavar="PATH",
        help=f"a shared Deep-LASI .tdat detection config applied to every movie; {_TDAT_RULE}",
    )
    _add_frame_steps_arguments(batch, batch=True)
    _add_recipe_arguments(batch, batch=True)
    batch.add_argument(
        "--condition",
        default=None,
        metavar="NAME",
        help=(
            "the name of the condition of every movie the run extracts (default: the "
            "condition each file name parses to); see tether extract --condition"
        ),
    )
    batch.add_argument(
        "--frame-time",
        type=float,
        default=None,
        metavar="SECONDS",
        help=(
            "seconds per frame for each movie whose file records none; a movie whose file "
            "records one keeps it. See tether extract --frame-time"
        ),
    )
    batch.add_argument(
        "--profile",
        default=None,
        metavar="PATH",
        help=(
            "extract every movie with the extraction options of an extraction "
            "profile (a JSON file; see docs/cli.md); an option the file leaves out keeps "
            "its default, and without a profile every option but --colocalization and the "
            "layout options is at its default. It cannot be combined with --colocalization "
            "or a layout option"
        ),
    )
    batch.add_argument(
        "--policy",
        default="warn",
        choices=("warn", "fail"),
        help=(
            "over-gate registration policy: 'warn' (default) keeps an over-gate "
            "movie with a flag; 'fail' fails it"
        ),
    )
    batch.add_argument(
        "--colocalization",
        action=_ExplicitStore,
        default=DEFAULT_COLOCALIZATION_POLICY,
        choices=COLOCALIZATION_POLICIES,
        help=(
            "which molecules each extraction keeps: 'partner-in-both' (default) or "
            "'donor-anchored'; see tether extract --colocalization"
        ),
    )
    # One channel layout for every movie (#914); see tether extract --channel-layout.
    _add_layout_arguments(batch)
    batch.add_argument(
        "--no-idealize",
        action="store_true",
        help="skip the idealization stage (extract + correct only)",
    )
    batch.add_argument(
        "--overwrite",
        action="store_true",
        help=(
            "re-extract an incomplete output or a completed extraction rejected by "
            "the current fail policy; accepted completed checkpoints still skip"
        ),
    )
    batch.add_argument(
        "--log",
        default=None,
        metavar="PATH",
        help=(
            "write a JSONL structured log here (default: <out-dir>/batch-log.jsonl, or "
            "<project>-batch-log.jsonl beside the --into project)"
        ),
    )
    # --- Sidecar supervision (FR-BATCH PR7-B) --------------------------------
    batch.add_argument(
        "--max-restarts",
        type=int,
        default=None,
        metavar="N",
        help=(
            "auto-restart a movie's idealization up to N times on a transient sidecar "
            "failure (crash/timeout); default 3 (§11.2). 0 disables restarts"
        ),
    )
    batch.add_argument(
        "--sidecar-timeout",
        type=float,
        default=None,
        metavar="SECONDS",
        help="per-idealization-call sidecar timeout in seconds (default 1800)",
    )
    batch.add_argument(
        "--sidecar-python",
        default=None,
        metavar="PATH",
        help="sidecar interpreter for idealization (default: $TETHER_SIDECAR_PYTHON)",
    )
    batch.add_argument(
        "--no-defer",
        action="store_true",
        help=(
            "do not defer idealization when the sidecar is unavailable at startup; "
            "let each movie's idealize stage fail in isolation instead"
        ),
    )
    # --- Progress on stderr (#648) -------------------------------------------
    chatter = batch.add_mutually_exclusive_group()
    chatter.add_argument(
        "--quiet",
        action="store_true",
        help="print no progress lines on stderr; the summary on stdout is unchanged",
    )
    chatter.add_argument(
        "--verbose",
        action="store_true",
        help="also print every stage event on stderr, as the structured log records it",
    )


def _batch_request(args: argparse.Namespace) -> BatchRequest:
    """Build the ``batch`` request from the parsed options and the ``--profile``.

    Raises [`_ProfileRefused`][] for a ``--profile`` that cannot be used.
    """
    values = _profile_values(args)
    if values is None:
        # Without a profile, --colocalization and the four layout options are the
        # extraction fields with a flag.
        values = {"colocalization": args.colocalization, **_layout_values(args)}
    return BatchRequest(
        movies=tuple(args.movies),
        pairs=tuple(path for pair in args.pair or () for path in pair),
        adapter=args.adapter,
        out_dir=args.out_dir,
        into=args.into,
        tmap=args.tmap,
        tdat=args.tdat,
        policy=args.policy,
        idealize=not args.no_idealize,
        overwrite=args.overwrite,
        log=args.log,
        max_restarts=args.max_restarts,
        sidecar_timeout=args.sidecar_timeout,
        sidecar_python=args.sidecar_python,
        defer_if_unavailable=not args.no_defer,
        recursive=args.recursive,
        frame_steps=args.frame_steps,
        map_frame_steps=args.map_frame_steps,
        donor_recipe=args.donor_recipe,
        acceptor_recipe=args.acceptor_recipe,
        map_path=args.map_path,
        condition=args.condition,
        frame_time=args.frame_time,
        **values,  # type: ignore[arg-type]
    )


def _idealized_any(summary: BatchSummary) -> bool:
    """Whether a batch run idealized at least one movie: fitted states on apparent E (#933)."""
    from tether.project.batch import STAGE_IDEALIZE, STATUS_DONE  # noqa: PLC0415

    return any(
        (stage := r.stages.get(STAGE_IDEALIZE)) is not None and stage.status == STATUS_DONE
        for r in summary.results
    )


def _batch_warnings(_request: BatchRequest, result: BatchResult) -> list[str]:
    """The ``warning:`` lines of a ``batch`` step of a recipe.

    They name each stage that kept its movie with a flag (#2654) and the movies that look swapped
    (#646). ``tether batch`` alone names the first in its progress on stderr, and prints the
    sentences of the second in its report on stdout, under one heading.
    """
    from tether.project.batch import (  # noqa: PLC0415 - one text
        _FLAG_MARK,  # noqa: PLC2701
        _describe_donor_side,  # noqa: PLC2701
    )

    flagged = [
        f"  warning: {r.job.label}: flagged: {stage.stage} "
        f"({stage.detail.replace(f' {_FLAG_MARK}', '')})."
        for r in result.summary.results
        for stage in r.stages.values()
        if stage.ok and _FLAG_MARK in stage.detail
    ]
    return flagged + [
        f"  warning: {r.job.label}: {_describe_donor_side(r.donor_side, r.job)}."
        for r in result.summary.donor_side_flagged
    ]


def _run_batch(args: argparse.Namespace) -> int:
    """Handle ``tether batch``; exit 2 if it refused to start, 1 if it or a stage failed.

    A finished run's code is [`batch_exit_code`][]'s, so it is ``3`` when no movie failed and
    a requested stage was deferred (#647).
    """
    if args.dry_run:
        from tether.services.batch import plan  # noqa: PLC0415

        try:
            print(plan(_batch_request(args)).format_plan())
        except (RequestRefused, _ProfileRefused) as exc:
            print(f"tether batch: {exc}", file=sys.stderr)
            return 2
        return 0
    from tether.project.batch import TextProgress

    # Progress goes to stderr so that stdout keeps only the summary (#648).
    progress = None if args.quiet else TextProgress(sys.stderr, verbose=args.verbose)
    try:
        result: BatchResult = run_service(_batch_request(args), progress=progress)
    except (RequestRefused, _ProfileRefused) as exc:
        print(f"tether batch: {exc}", file=sys.stderr)
        return 2
    except CommandFailed as exc:
        print(f"tether batch: {exc}", file=sys.stderr)
        return 1
    code = batch_exit_code(result.summary)
    print(result.summary.format_report())
    print(f"Exit code {code}: {BATCH_EXIT_MEANINGS[code]}.")
    # Check the projects the run actually used: folders and patterns are expanded, and
    # colliding movie names get longer output names (output_stems), so the raw arguments
    # do not name them.
    for movie_result in result.summary.results:
        _warn_conflict_copies(movie_result.job.output_path)
    if _idealized_any(result.summary):
        _warn_apparent_e()
    print(f"  structured log: {result.log_path}", file=sys.stderr)
    return code


def _add_import_parser(subparsers: argparse._SubParsersAction, summary: str) -> None:
    """Register the ``import`` subcommand (movies appended to one project, #1610)."""
    imp = subparsers.add_parser(
        "import",
        help=summary,
        description=(
            "Append each movie to one .tether project with extraction, as tether batch "
            "--into does, and print the source registry record of each file it added. "
            "The first movie creates the project when it does not exist; a movie that "
            "cannot be appended leaves the project as it was, and the next one is tried."
        ),
    )
    imp.add_argument(
        "movies",
        nargs="+",
        help="the movies to append, in order (TIFF, CZI, ND2 or cellSens .vsi)",
    )
    imp.add_argument(
        "--into",
        required=True,
        metavar="PROJECT.tether",
        help="the project to append to (created by the first movie if absent)",
    )
    imp.add_argument(
        "--acceptor-movie",
        default=None,
        metavar="PATH",
        help=(
            "the acceptor movie of a movie pair: give exactly one MOVIE, the donor movie; "
            "both files are recorded as sources with their roles"
        ),
    )
    imp.add_argument(
        "--adapter",
        default=None,
        metavar="NAME",
        help="the reader that must open every movie; see tether extract --adapter",
    )
    imp.add_argument(
        "--donor-side",
        action=_ExplicitStore,
        default="left",
        choices=DONOR_SIDES,
        help="which horizontal half is the donor channel (default: left)",
    )
    _add_layout_arguments(imp)
    imp.add_argument(
        "--colocalization",
        action=_ExplicitStore,
        default=DEFAULT_COLOCALIZATION_POLICY,
        choices=COLOCALIZATION_POLICIES,
        help="which molecules to keep; see tether extract --colocalization",
    )
    imp.add_argument(
        "--tmap", default=None, metavar="PATH", help="a Deep-LASI .tmap applied to every movie"
    )
    imp.add_argument(
        "--map",
        dest="map_path",
        default=None,
        metavar="PATH",
        help="a Tether .npz map file applied to every movie; cannot be combined with --tmap",
    )
    imp.add_argument(
        "--optics", dest="map_optics", default=None, metavar="TEXT", help="as tether extract"
    )
    imp.add_argument("--confirm-optics", action="store_true", help="as tether extract")
    imp.add_argument(
        "--tdat",
        default=None,
        metavar="PATH",
        help=f"a Deep-LASI .tdat detection config applied to every movie; {_TDAT_RULE}",
    )
    imp.add_argument(
        "--profile",
        default=None,
        metavar="PATH",
        help=(
            "read every extraction option from an extraction profile (see docs/cli.md); "
            "it cannot be combined with --donor-side, --colocalization or a layout option"
        ),
    )
    _add_frame_steps_arguments(imp, batch=True)
    imp.add_argument(
        "--frame-time",
        type=float,
        default=None,
        metavar="SECONDS",
        help=(
            "seconds per frame for each movie whose file records none, recorded with "
            "origin user and not verified (tether metadata --confirm-frame-time "
            "verifies it); a movie whose file records one keeps it"
        ),
    )
    imp.add_argument("--json", action="store_true", help="print the result as JSON")


def _import_request(args: argparse.Namespace) -> ImportRequest:
    """Build the ``import`` request from the parsed options or the ``--profile``.

    Raises [`_ProfileRefused`][] for a ``--profile`` that cannot be used.
    """
    values = _profile_values(args)
    if values is None:
        values = {
            **_layout_values(args),
            "donor_side": args.donor_side,
            "colocalization": args.colocalization,
        }
    return ImportRequest(
        movies=tuple(args.movies),
        into=args.into,
        acceptor_movie=args.acceptor_movie,
        tmap=args.tmap,
        tdat=args.tdat,
        map_path=args.map_path,
        map_optics=args.map_optics,
        confirm_optics=args.confirm_optics,
        frame_steps=args.frame_steps,
        map_frame_steps=args.map_frame_steps,
        adapter=args.adapter,
        frame_time=args.frame_time,
        **values,  # type: ignore[arg-type]
    )


def _source_role(record: object) -> str:
    """The role of a source record: a pair file's donor or acceptor, else its own role."""
    acquisition = getattr(record, "acquisition", {}) or {}
    return str(acquisition.get("pair_role") or getattr(record, "role", ""))


def _check_json(movie: ImportedMovie) -> dict[str, object] | None:
    """The donor-side check of an imported movie as JSON data, or ``None`` (#1631)."""
    check = movie.donor_side_check
    if check is None:
        return None
    return {
        **dataclasses.asdict(check),
        "n_events": check.n_events,
        "swapped": check.swapped,
        "text": movie.donor_side_note,
    }


def _printable_lines(lines: list[str]) -> list[str]:
    """The lines of a report or of warnings, each escaped where it is not printable.

    A file name reaches the lines of ``tether import`` in many places: the movie, a source's
    name and path, a failure's error, the remedy for a swapped pair (which names both files)
    and the project. A name may hold a line break or a terminal control sequence, which would
    split a line in two or act on the terminal, so every line is escaped here, from one place,
    as ``tether batch`` escapes a recorded movie name (#1616). A printable line is unchanged
    (#1671). The warnings come here in both modes; the ``--json`` document does not, since
    ``json.dumps`` escapes its names already.
    """
    from tether.project.batch import _printable  # noqa: PLC0415, PLC2701 - one escaping rule

    return [_printable(line) for line in lines]


def _import_warnings(_request: ImportRequest, result: ImportResult) -> list[str]:
    """The ``warning:`` lines of ``tether import`` for stderr (#1631).

    One for each appended movie whose donor-side check reads swapped, and one for each
    whose registration is over its gate, worded as ``tether extract`` words them.
    """
    lines = []
    for movie in result.imported:
        name = os.path.basename(movie.movie)
        reg = movie.registration
        if reg is not None and reg.low_confidence:
            rms = "unknown" if reg.rms_residual is None else f"{reg.rms_residual:.3f} px"
            gate = "its" if reg.rms_gate is None else f"the {reg.rms_gate:g} px"
            lines.append(
                f"warning: {name}: registration RMS {rms} exceeds {gate} gate "
                f"({reg.n_control_points} control points); "
                "molecules tagged 'low-confidence-registration'."
            )
        if movie.donor_side_swapped:
            lines.append(f"warning: {name}: {movie.donor_side_note}.")
    return lines


def _import_json(result: ImportResult) -> dict[str, object]:
    """The result of ``tether import`` as plain JSON data."""
    movies = []
    for movie in result.imported:
        time = movie.frame_time
        movies.append(
            {
                "movie": movie.movie,
                "movie_id": movie.movie_id,
                "n_molecules": movie.n_molecules,
                "created_project": movie.created,
                "skipped": movie.skipped,
                "sources": [
                    {**dataclasses.asdict(r), "pair_role": _source_role(r)} for r in movie.sources
                ],
                "frame_time": None
                if time is None
                else {"seconds": time.seconds, "origin": time.origin, "verified": time.verified},
                "note": movie.note,
                "donor_side_check": _check_json(movie),
                "registration": None
                if movie.registration is None
                else dataclasses.asdict(movie.registration),
            }
        )
    return {
        "project": result.project,
        "imported": movies,
        "failed": [{"movie": f.movie, "error": f.error} for f in result.failed],
    }


def _format_import(result: ImportResult) -> str:
    """The text report of ``tether import``: each movie, its sources and its frame time.

    Each line is escaped where it is not printable (``_printable_lines``, #1671).
    """
    lines = []
    for movie in result.imported:
        name = os.path.basename(movie.movie)
        if movie.skipped:
            lines.append(
                f"Skipped {name}: already in {result.project} as movie {movie.movie_id} "
                "(same content; a movie is appended once)"
            )
        else:
            made = "; created the project" if movie.created else ""
            lines.append(
                f"Imported {name} -> {result.project} as movie "
                f"{movie.movie_id} ({movie.n_molecules} molecule(s){made})"
            )
        for r in movie.sources:
            checksum = r.sha256 or "not calculated"
            lines.append(
                f"  source {r.source_id}: {_source_role(r)}, "
                f"{r.original_name or os.path.basename(r.relative_path)}, "
                f"{r.file_size} bytes, reader {r.adapter or 'unknown'}, checksum {checksum}, "
                f"path {r.relative_path}"
            )
        if movie.frame_time is not None:
            lines.append(f"  frame time: {movie.frame_time.seconds:g} s, {movie.frame_time.state}")
        if movie.donor_side_note and not movie.donor_side_swapped:
            # A check that does not warn is one informational line, as tether extract.
            lines.append(f"  donor side: {movie.donor_side_note}.")
        if movie.note:
            lines.append(f"  note: {movie.note}")
    for failure in result.failed:
        lines.append(f"Not imported {os.path.basename(failure.movie)}: {failure.error}")
    return "\n".join(_printable_lines(lines))


def _run_import(args: argparse.Namespace) -> int:
    """Handle ``tether import``; exit 2 if it refused to start, 1 if a movie failed."""
    try:
        request = _import_request(args)
        result: ImportResult = run_service(request)
    except (RequestRefused, _ProfileRefused) as exc:
        print(f"tether import: {exc}", file=sys.stderr)
        return 2
    except CommandFailed as exc:
        print(f"tether import: {exc}", file=sys.stderr)
        return 1
    if args.json:
        import json  # noqa: PLC0415

        print(json.dumps(_import_json(result), indent=2, default=str))
    else:
        print(_format_import(result))
    # On stderr in both modes, so stdout stays one JSON document with --json.
    _print_result_warnings(request, result)
    if result.imported:
        _warn_conflict_copies(result.project)
    return 0 if result.ok else 1


#: ``tether idealize`` exit code when the sidecar cannot start (#657); 1 and 2 are the
#: shared "failed" and "usage" codes.
EXIT_SIDECAR_UNAVAILABLE = 3


def _add_idealize_parser(subparsers: argparse._SubParsersAction, summary: str) -> None:
    """Register the ``idealize`` subcommand (fit a project, or refit its stale models)."""
    idealize = subparsers.add_parser(
        "idealize",
        help=summary,
        description=(
            "Fit a hidden Markov model to the molecules of a .tether project (FR-IDEALIZE) "
            "and store it under /idealization/<model>. Rejected molecules are left out. "
            "With --stale-only, refit each stored model that has a molecule whose inputs "
            "changed since its fit. With --each-condition, fit each condition separately, as "
            "a model of its own. The fit runs in the tMAVEN sidecar; the command holds "
            "the project's lock while it runs. Exit codes: 0 fitted (or nothing stale), "
            "1 failed, 2 usage, 3 the sidecar was not available (nothing written)."
        ),
    )
    idealize.add_argument("project", help="the .tether project to fit")
    idealize.add_argument(
        "--method",
        default=None,
        choices=IDEALIZE_METHODS,
        help=f"the fit: consensus VB-HMM or ebFRET (default {IDEALIZE_METHODS[0]})",
    )
    states = idealize.add_mutually_exclusive_group()
    states.add_argument(
        "--nstates",
        type=int,
        default=None,
        metavar="N",
        help="fit exactly N states (default: choose the state count by the largest ELBO)",
    )
    states.add_argument(
        "--nstates-grid",
        default=None,
        metavar="LIST",
        help="the state counts the ELBO choice tries, comma-separated (default 1,2,3,4)",
    )
    idealize.add_argument(
        "--model-name",
        default=None,
        metavar="NAME",
        help=(
            "store the fit as /idealization/NAME (default: the method, and with "
            "--each-condition the condition and the method); with --stale-only, refit only "
            "this model"
        ),
    )
    idealize.add_argument(
        "--condition",
        action="append",
        default=None,
        dest="conditions",
        metavar="ID",
        help="fit only the molecules of this condition ID (repeat for more; default: all)",
    )
    idealize.add_argument(
        "--include-rejected",
        action="store_true",
        help="also fit the molecules marked rejected",
    )
    idealize.add_argument(
        "--overwrite",
        action="store_true",
        help=(
            "replace a model of the same name (default: refuse); with --each-condition, only an "
            "earlier fit of the same condition with the same method"
        ),
    )
    idealize.add_argument(
        "--seed",
        type=int,
        default=None,
        metavar="N",
        help="seed every fit, so the same inputs and seed give the same model (default: unseeded)",
    )
    idealize.add_argument(
        "--stale-only",
        action="store_true",
        help=(
            "refit, with its stored settings, each model that has a stale molecule, and "
            "report how many molecules were stale and how many current"
        ),
    )
    # --- Sidecar supervision: the options tether batch has -------------------
    idealize.add_argument(
        "--max-restarts",
        type=int,
        default=None,
        metavar="N",
        help=(
            "restart a fit up to N times on a sidecar crash or timeout; default 3 (§11.2). "
            "0 disables restarts"
        ),
    )
    idealize.add_argument(
        "--sidecar-timeout",
        type=float,
        default=None,
        metavar="SECONDS",
        help="per-fit sidecar timeout in seconds (default 1800)",
    )
    idealize.add_argument(
        "--sidecar-python",
        default=None,
        metavar="PATH",
        help="sidecar interpreter (default: $TETHER_SIDECAR_PYTHON)",
    )


#: The namespace attribute that ``--each-condition`` sets to its registered command.
IDEALIZE_ROUTE = "idealize_service_command"


def _add_each_condition_options(subparsers: argparse._SubParsersAction, summary: str) -> None:
    """Add ``--each-condition`` and its own option to the parser of ``tether idealize`` (#2222)."""
    idealize = subparsers.choices["idealize"]
    idealize.add_argument(
        "--each-condition",
        action="store_const",
        const=ConditionFitsRequest.COMMAND,
        dest=IDEALIZE_ROUTE,
        help=(
            f"{summary}, named for the condition and the method; with --condition, only those "
            "conditions, each by its ID or its label"
        ),
    )
    idealize.add_argument(
        "--keep-both",
        action="store_true",
        help=(
            "with --each-condition, give a new model the next free number when its name is in "
            "use (default: refuse)"
        ),
    )


def _each_condition_request(args: argparse.Namespace) -> ConditionFitsRequest:
    """Build the ``idealize --each-condition`` request from the parsed options."""
    if args.stale_only:
        raise RequestRefused(
            "--stale-only refits each stored model as it was fitted, so it does not go with "
            "--each-condition"
        )
    if args.keep_both and args.overwrite:
        raise RequestRefused("give --keep-both or --overwrite, not both")
    if args.model_name is not None and len(args.conditions or ()) != 1:
        raise RequestRefused("with --each-condition, --model-name needs exactly one --condition")
    return ConditionFitsRequest(
        project=args.project,
        conditions=tuple(args.conditions or ()),
        model_names=() if args.model_name is None else (args.model_name,),
        on_existing="keep_both" if args.keep_both else "replace" if args.overwrite else "",
        method=args.method,
        nstates=args.nstates,
        nstates_grid=args.nstates_grid,
        include_rejected=args.include_rejected,
        seed=args.seed,
        max_restarts=args.max_restarts,
        sidecar_timeout=args.sidecar_timeout,
        sidecar_python=args.sidecar_python,
    )


def _format_each_condition(result: ConditionFitsResult) -> str:
    """The table of an ``idealize --each-condition`` result, one line for each condition."""
    heads = ("condition", "state", "molecules", "states", "model")
    rows = [
        (
            c.label,
            c.state,
            str(c.n_molecules) if c.state == "saved" else "-",
            "-" if c.nstates is None else str(c.nstates),
            c.model_name if c.state == "saved" else "-",
        )
        for c in result.conditions
    ]
    widths = [max(map(len, column)) for column in zip(heads, *rows, strict=True)]
    saved = len(result.in_state("saved"))
    lines = [f"{result.project}: {saved} of {len(rows)} conditions fitted ({result.method})"]
    for row in (heads, *rows):
        cells = (cell.ljust(width) for cell, width in zip(row, widths, strict=True))
        lines.append(("  " + "  ".join(cells)).rstrip())
    if result.n_no_condition:
        lines.append(f"  not fitted: {result.n_no_condition} molecule(s) with no condition")
    return "\n".join(lines)


def _each_condition_warnings(
    _request: ConditionFitsRequest, result: ConditionFitsResult
) -> list[str]:
    """The ``warning:`` lines of an ``idealize --each-condition``: mixed frame times."""
    return [f"  warning: {warning}." for warning in result.warnings]


def _run_each_condition(args: argparse.Namespace) -> int:
    """Handle ``tether idealize --each-condition``: the exit codes of ``tether idealize``.

    ``1`` when a condition that has molecules was not saved. The saved models stay.
    """
    try:
        request = _each_condition_request(args)
        result: ConditionFitsResult = run_service(request)
    except (RequestRefused, SidecarUnavailable, CommandFailed) as exc:
        print(f"tether idealize: {exc}", file=sys.stderr)
        if isinstance(exc, RequestRefused):
            return 2
        return EXIT_SIDECAR_UNAVAILABLE if isinstance(exc, SidecarUnavailable) else 1
    print(_format_each_condition(result))
    _print_result_warnings(request, result)
    for c in result.conditions:
        if c.reason:
            print(f"tether idealize: {c.label} {c.state}: {c.reason}", file=sys.stderr)
    if result.stopped:
        print(f"tether idealize: the run stopped: {result.stopped}", file=sys.stderr)
    if result.in_state("saved"):
        _warn_apparent_e()
    return 1 if result.unsaved else 0


def _idealize_request(args: argparse.Namespace) -> IdealizeRequest:
    """Build the ``idealize`` request from the parsed options."""
    if args.keep_both:
        raise RequestRefused("--keep-both needs --each-condition")
    return IdealizeRequest(
        project=args.project,
        method=args.method,
        nstates=args.nstates,
        nstates_grid=args.nstates_grid,
        model_name=args.model_name,
        conditions=tuple(args.conditions or ()),
        include_rejected=args.include_rejected,
        overwrite=args.overwrite,
        seed=args.seed,
        stale_only=args.stale_only,
        max_restarts=args.max_restarts,
        sidecar_timeout=args.sidecar_timeout,
        sidecar_python=args.sidecar_python,
    )


def _format_elbo(value: float | None) -> str:
    return "not recorded" if value is None else f"{value:.6g}"


def _format_idealize(result: IdealizeResult) -> str:
    """The text report of an ``idealize`` result."""
    lines = [str(result.project)]
    fitted = result.fitted
    if fitted is not None:
        lines.append(f"  model: {fitted.model_name}")
        lines.append(f"  method: {fitted.model_type}")
        how = "largest ELBO" if fitted.nstates_selected_by == "max-elbo" else "fixed"
        lines.append(f"  states: {fitted.nstates} ({how})")
        if fitted.elbo_by_nstates:
            lines.append("  ELBO by state count:")
            for k in sorted(fitted.elbo_by_nstates):
                lines.append(f"    {k}: {_format_elbo(fitted.elbo_by_nstates[k])}")
        else:
            lines.append(f"  ELBO: {_format_elbo(fitted.elbo)}")
        lines.append(f"  molecules fitted: {fitted.n_molecules}")
        if result.undecided_left_out:
            lines.append(
                f"  undecided left out: {result.undecided_left_out} (their movies' curation "
                "is finished with the rule to leave them out)"
            )
        return "\n".join(lines)
    if not result.refits:
        lines.append("  no idealization model to check")
    for refit in result.refits:
        if refit.imported:
            verdict = "imported from tMAVEN, not refitted"
        elif refit.refit is not None:
            verdict = "refitted"
        else:
            verdict = "current, not refitted"
        lines.append(
            f"  {refit.model_name}: {refit.n_stale} stale, {refit.n_current} current; {verdict}"
        )
        if refit.moved_keys:
            lines.append(
                f"    {len(refit.moved_keys)} moved in a new trace generation, not refitted: "
                + ", ".join(refit.moved_keys)
            )
    return "\n".join(lines)


def _run_idealize(args: argparse.Namespace) -> int:
    """Handle ``tether idealize``; exit 2 on a refused request, 3 without a sidecar."""
    try:
        result: IdealizeResult = run_service(_idealize_request(args))
    except RequestRefused as exc:
        print(f"tether idealize: {exc}", file=sys.stderr)
        return 2
    except SidecarUnavailable as exc:
        print(f"tether idealize: {exc}", file=sys.stderr)
        return EXIT_SIDECAR_UNAVAILABLE
    except CommandFailed as exc:
        print(f"tether idealize: {exc}", file=sys.stderr)
        return 1
    print(_format_idealize(result))
    if result.fitted is not None or any(r.refit is not None for r in result.refits):
        _warn_apparent_e()
    return 0


def _add_compute_feature_values_parser(
    subparsers: argparse._SubParsersAction, summary: str
) -> None:
    """Register ``tether compute-feature-values`` (the ranker's feature values, #1967)."""
    compute = subparsers.add_parser(
        "compute-feature-values",
        help=summary,
        description=(
            "Compute the feature values of every molecule of a project: the input of the "
            "quality ranker and of the similar-trace search. The values come from the "
            "background-subtracted traces, each in its analysis window, rejected molecules "
            "included. Exit codes: 0 done (also when nothing was missing with "
            "--missing-only); 1 failed; 2 refused (nothing written)."
        ),
    )
    compute.add_argument("project", help="the .tether project of the molecules")
    compute.add_argument(
        "--missing-only",
        action="store_true",
        help=(
            "write nothing when every molecule has its values already (default: compute "
            "them all again)"
        ),
    )


def _compute_feature_values_request(args: argparse.Namespace) -> Request:
    """Build the ``compute-feature-values`` request from the parsed options."""
    from tether.services.feature_values import ComputeFeatureValuesRequest  # noqa: PLC0415

    return ComputeFeatureValuesRequest(project=args.project, missing_only=args.missing_only)


def _run_compute_feature_values(args: argparse.Namespace) -> int:
    """Handle ``tether compute-feature-values``; exit 2 on a refusal, 1 on a failed write."""
    from tether.services.feature_values import ComputeFeatureValuesResult  # noqa: PLC0415

    try:
        result: ComputeFeatureValuesResult = run_service(_compute_feature_values_request(args))
    except RequestRefused as exc:
        print(f"tether compute-feature-values: {exc}", file=sys.stderr)
        return 2
    except CommandFailed as exc:
        print(f"tether compute-feature-values: {exc}", file=sys.stderr)
        return 1
    if not result.written:
        print(f"{result.project}: every molecule has its feature values; nothing written")
    else:
        noun = "molecule" if result.n_computed == 1 else "molecules"
        print(f"{result.project}: computed the feature values of {result.n_computed} {noun}")
    return 0


def _add_approve_parser(subparsers: argparse._SubParsersAction, summary: str) -> None:
    """Register the ``approve`` subcommand (a person approves an approval step, ADR-0102)."""
    from tether.services.recipe import APPROVAL_STEPS  # noqa: PLC0415

    approve = subparsers.add_parser(
        "approve",
        help=summary,
        description=(
            "Record that a person approved a step that needs a person, on the evidence of "
            "its report (ADR-0102). When 'tether run' stopped at the step (exit code 4), "
            "the record names that recipe, and 'tether run RECIPE --resume' goes on past "
            "the step. Exit codes: 0 recorded, 1 failed, 2 refused (nothing written)."
        ),
    )
    approve.add_argument("project", help="the .tether project to record the approval in")
    approve.add_argument("step", choices=APPROVAL_STEPS, help="the approval step")
    approve.add_argument(
        "--subject", required=True, help="what is approved: the map, the condition or the set"
    )
    approve.add_argument(
        "--report",
        required=True,
        help="the report that is the evidence (.json; its PNG images beside it are recorded too)",
    )
    approve.add_argument(
        "--by",
        default=None,
        metavar="NAME",
        help=(
            "the name of the person (default: your operating-system login name, as for the "
            "labeler of a label written from the command line; the curator name set in the "
            "application is not read)"
        ),
    )


def _approve_request(args: argparse.Namespace) -> ApproveRequest:
    """Build the ``approve`` request from the parsed options."""
    return ApproveRequest(
        project=args.project,
        step=args.step,
        subject=args.subject,
        report=args.report,
        by=args.by,
    )


def _run_approve(args: argparse.Namespace) -> int:
    """Handle ``tether approve``; exit 2 on a refused request, 1 on a failed write."""
    try:
        result: ApproveResult = run_service(_approve_request(args))
    except RequestRefused as exc:
        print(f"tether approve: {exc}", file=sys.stderr)
        return 2
    except CommandFailed as exc:
        print(f"tether approve: {exc}", file=sys.stderr)
        return 1
    approval = result.approval
    print(
        f"{result.project}: {approval.step} for {approval.subject!r} approved by {approval.actor}"
    )
    if approval.recipe_sha256:
        print(f"  for the recipe {approval.recipe_sha256[:12]}; continue it with --resume")
    return 0


#: The namespace attribute that names the registered command of a ``label`` action, as
#: ``MAP_ROUTE`` does for ``map`` (#1496).
LABEL_ROUTE = "label_service_command"

#: The reject reason codes a curator may choose, as
#: [`choosable_reject_reasons`][tether.services.curation.choosable_reject_reasons] gives
#: them; kept here so that the parser imports no HDF5 code, and a test checks that the two
#: agree.
_REJECT_REASON_CODES = (
    "unspecified",
    "no-anticorrelation",
    "multiple-molecules",
    "artifact",
    "low-signal",
    "other",
)


def _label_actions(subparsers: argparse._SubParsersAction) -> argparse._SubParsersAction:
    """Return the actions of the ``label`` subcommand, adding the subcommand the first time."""
    existing = subparsers.choices.get("label")
    if existing is not None:
        return next(
            a
            for a in existing._actions  # noqa: SLF001 - argparse has no public accessor
            if isinstance(a, argparse._SubParsersAction)  # noqa: SLF001
        )
    label = subparsers.add_parser(
        "label",
        help="write the curation label of a molecule",
        description="The curation labels of the molecules of a .tether project.",
    )
    return label.add_subparsers(dest="label_action", metavar="<action>", required=True)


def _add_label_reject_parser(subparsers: argparse._SubParsersAction, summary: str) -> None:
    """Register ``tether label reject`` (a reject with a reason, #1496, PRD §7.2)."""
    reject = _label_actions(subparsers).add_parser(
        "reject",
        help=summary,
        description=(
            "Reject a molecule with a reason, as the trace dock of the application does. "
            "A molecule that is rejected already gets the new reason by a new reject: the "
            "label log and the reject log only gain rows. Exit codes: 0 "
            "written, or the reject already has this reason and note; 1 failed; 2 refused "
            "(nothing written)."
        ),
    )
    reject.add_argument("project", help="the .tether project of the molecule")
    reject.add_argument(
        "--molecule", required=True, metavar="KEY", help="the molecule_key of the molecule"
    )
    reject.add_argument(
        "--reason",
        required=True,
        metavar="CODE",
        help=(
            f"the reason: {', '.join(_REJECT_REASON_CODES)}. 'threshold' is refused: a "
            "score threshold writes it, with its value"
        ),
    )
    reject.add_argument(
        "--note",
        default=None,
        metavar="TEXT",
        help="more about the reason; the reason 'other' needs one",
    )
    reject.add_argument(
        "--by",
        default=None,
        metavar="NAME",
        help=(
            "the name of the curator (default: your login name; the command line does not "
            "read the curator name set in the application)"
        ),
    )
    reject.set_defaults(**{LABEL_ROUTE: "label reject"})


def _label_reject_request(args: argparse.Namespace) -> LabelRejectRequest:
    """Build the ``label reject`` request from the parsed options."""
    return LabelRejectRequest(
        project=args.project,
        molecule=args.molecule,
        reason=args.reason,
        note="" if args.note is None else args.note,
        by=args.by,
    )


def _run_label_reject(args: argparse.Namespace) -> int:
    """Handle ``tether label reject``; exit 2 on a refused request, 1 on a failed write."""
    try:
        result: LabelRejectResult = run_service(_label_reject_request(args))
    except RequestRefused as exc:
        print(f"tether label reject: {exc}", file=sys.stderr)
        return 2
    except CommandFailed as exc:
        print(f"tether label reject: {exc}", file=sys.stderr)
        return 1
    reason = result.reason + (f" ({result.note})" if result.note else "")
    if not result.written:
        print(
            f"{result.project}: {result.molecule} is rejected already with the reason "
            f"{reason}; nothing written"
        )
    elif result.was_rejected:
        print(f"{result.project}: the reject of {result.molecule} now has the reason {reason}")
    else:
        print(f"{result.project}: rejected {result.molecule} with the reason {reason}")
    return 0


def _add_mark_photobleach_parser(subparsers: argparse._SubParsersAction, summary: str) -> None:
    """Register ``tether mark-photobleach`` (the P key over a movie, #1959, PRD §7.3)."""
    mark = subparsers.add_parser(
        "mark-photobleach",
        help=summary,
        description=(
            "End the analysis window of each molecule at its summed-intensity photobleach, "
            "with the detection the P key of the application runs on one molecule. A molecule "
            "whose window is already narrower than its trace is skipped, and one with no "
            "bleach step keeps its window. Exit codes: 0 done (also when nothing changed); 1 "
            "failed; 2 refused (nothing written)."
        ),
    )
    mark.add_argument("project", help="the .tether project of the molecules")
    mark.add_argument(
        "--movie",
        default=None,
        metavar="ID",
        help="mark only the molecules of this movie_id (default: every molecule)",
    )
    mark.add_argument(
        "--by",
        default=None,
        metavar="NAME",
        help=(
            "the name of the curator the window edits are written for (default: your login name)"
        ),
    )


def _mark_photobleach_request(args: argparse.Namespace) -> Request:
    """Build the ``mark-photobleach`` request from the parsed options."""
    from tether.services.bleach_windows import MarkPhotobleachRequest  # noqa: PLC0415

    return MarkPhotobleachRequest(project=args.project, movie=args.movie, by=args.by)


def _run_mark_photobleach(args: argparse.Namespace) -> int:
    """Handle ``tether mark-photobleach``; exit 2 on a refused request, 1 on a failed write."""
    from tether.services.bleach_windows import MarkPhotobleachResult  # noqa: PLC0415

    try:
        result: MarkPhotobleachResult = run_service(_mark_photobleach_request(args))
    except RequestRefused as exc:
        print(f"tether mark-photobleach: {exc}", file=sys.stderr)
        return 2
    except CommandFailed as exc:
        print(f"tether mark-photobleach: {exc}", file=sys.stderr)
        return 1
    print(
        f"{result.project}: {len(result.marked)} windows set, {len(result.skipped)} skipped "
        f"(window already set), {len(result.not_found)} with no photobleach found"
    )
    return 0


# --- tether finish-curation and tether reopen-curation (#1927, ADR-0171) ---------------------


def _add_curation_actor_options(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--movie",
        default=None,
        metavar="MOVIE",
        help=(
            "the movie, by its movie_id or its file name (default: the one movie of the "
            "project that has molecules)"
        ),
    )
    parser.add_argument(
        "--by",
        default=None,
        metavar="NAME",
        help=(
            "the name of the person (default: your operating-system login name, as for the "
            "labeler of a label written from the command line)"
        ),
    )


def _add_finish_curation_parser(subparsers: argparse._SubParsersAction, summary: str) -> None:
    """Register the ``finish-curation`` subcommand (#1927)."""
    from tether.services.curation_finish import UNDECIDED_CHOICES  # noqa: PLC0415

    finish = subparsers.add_parser(
        "finish-curation",
        help=summary,
        description=(
            "Record that the curation of one movie is finished for now, with who finished and "
            "when. When undecided molecules remain, --undecided says what happens to them: "
            "leave-out leaves them out of idealization and plots, keep keeps them. The next "
            "step of tether status then moves on. A later accept or reject of one of the "
            "movie's molecules, or tether reopen-curation, returns the movie to curation. "
            "Exit codes: 0 finished, 1 failed, 2 refused (nothing written)."
        ),
    )
    finish.add_argument("project", help="the .tether project")
    _add_curation_actor_options(finish)
    finish.add_argument(
        "--undecided",
        default=None,
        choices=tuple(UNDECIDED_CHOICES),
        help=(
            "what happens to the undecided molecules of the movie: leave them out of "
            "idealization and plots, or keep them (needed when any remain)"
        ),
    )


def _finish_curation_request(args: argparse.Namespace) -> Request:
    """Build the ``finish-curation`` request from the parsed options."""
    from tether.services.curation_finish import FinishCurationRequest  # noqa: PLC0415

    return FinishCurationRequest(
        project=args.project, movie=args.movie, undecided=args.undecided, by=args.by
    )


def _add_reopen_curation_parser(subparsers: argparse._SubParsersAction, summary: str) -> None:
    """Register the ``reopen-curation`` subcommand (#1927)."""
    reopen = subparsers.add_parser(
        "reopen-curation",
        help=summary,
        description=(
            "Return a movie whose curation is finished to curation: the next step of tether "
            "status names curation again, and its undecided molecules follow no finished "
            "rule. Exit codes: 0 reopened, 1 failed, 2 refused (nothing written)."
        ),
    )
    reopen.add_argument("project", help="the .tether project")
    _add_curation_actor_options(reopen)


def _reopen_curation_request(args: argparse.Namespace) -> Request:
    """Build the ``reopen-curation`` request from the parsed options."""
    from tether.services.curation_finish import ReopenCurationRequest  # noqa: PLC0415

    return ReopenCurationRequest(project=args.project, movie=args.movie, by=args.by)


def _run_curation_finish(name: str, request: Request) -> int:
    try:
        result = run_service(request)
    except RequestRefused as exc:
        print(f"tether {name}: {exc}", file=sys.stderr)
        return 2
    except CommandFailed as exc:
        print(f"tether {name}: {exc}", file=sys.stderr)
        return 1
    finish = result.finish
    if finish.event.value == "reopen":
        print(f"{result.project}: the curation of {result.movie_name} is open again")
        return 0
    counts = (
        f"{finish.n_accepted} accepted, {finish.n_rejected} rejected, "
        f"{finish.n_undecided} undecided"
    )
    rule = {
        "leave_out": f"; the {finish.n_undecided} undecided are left out of idealization and plots",
        "keep": f"; the {finish.n_undecided} undecided are kept in idealization and plots",
    }.get(finish.undecided.value, "")
    print(
        f"{result.project}: the curation of {result.movie_name} is finished by "
        f"{finish.by.name} ({counts}){rule}"
    )
    return 0


def _run_finish_curation(args: argparse.Namespace) -> int:
    """Handle ``tether finish-curation``; exit 2 on a refused request, 1 on a failed write."""
    return _run_curation_finish("finish-curation", _finish_curation_request(args))


def _run_reopen_curation(args: argparse.Namespace) -> int:
    """Handle ``tether reopen-curation``; exit 2 on a refused request, 1 on a failed write."""
    return _run_curation_finish("reopen-curation", _reopen_curation_request(args))


def _add_finish_review_parser(subparsers: argparse._SubParsersAction, summary: str) -> None:
    """Register the ``finish-review`` subcommand (G03 *finish review*, #931)."""
    finish = subparsers.add_parser(
        "finish-review",
        help=summary,
        description=(
            "Finish the review of a project in corrected E: store a review snapshot (the "
            "applied correction version, the versions of the labels, the analysis windows and "
            "the bleach boundaries, who finished and when) and move the correction state from "
            "CORRECTED_REVIEW to ANALYSIS_READY. Exit codes: 0 finished, 1 failed, 2 refused "
            "(nothing written)."
        ),
    )
    finish.add_argument("project", help="the .tether project whose review is finished")
    finish.add_argument(
        "--by",
        default=None,
        metavar="NAME",
        help=(
            "the name of the person who finished (default: your operating-system login name, "
            "as for the labeler of a label written from the command line)"
        ),
    )


def _finish_review_request(args: argparse.Namespace) -> FinishReviewRequest:
    """Build the ``finish-review`` request from the parsed options."""
    return FinishReviewRequest(project=args.project, by=args.by)


def _run_finish_review(args: argparse.Namespace) -> int:
    """Handle ``tether finish-review``; exit 2 on a refused request, 1 on a failed write."""
    try:
        result: FinishReviewResult = run_service(_finish_review_request(args))
    except RequestRefused as exc:
        print(f"tether finish-review: {exc}", file=sys.stderr)
        return 2
    except CommandFailed as exc:
        print(f"tether finish-review: {exc}", file=sys.stderr)
        return 1
    snapshot = result.snapshot
    print(
        f"{result.project}: review snapshot {snapshot.snapshot} of correction version "
        f"{snapshot.correction_version} finished by {snapshot.finished_by.name}; "
        "the correction state is ANALYSIS_READY"
    )
    return 0


# --- tether calibration-changed and tether calculate-again: the way back (#1840) ---------


_BY_HELP = (
    "the name of the person who sends the event (default: your operating-system login name, "
    "as for the labeler of a label written from the command line)"
)


def _add_calibration_changed_parser(subparsers: argparse._SubParsersAction, summary: str) -> None:
    """Register the ``calibration-changed`` subcommand (G03 *calibration evidence changes*)."""
    changed = subparsers.add_parser(
        CALIBRATION_CHANGED,
        help=summary,
        description=(
            "Send calibration evidence changes: move the correction state from "
            "CORRECTED_REVIEW to CALIBRATION_STALE, after a correction version whose evidence "
            "is stale was applied. Tether allows it only while a version the review depends "
            "on is stale. Exit codes: 0 sent, 1 failed, 2 refused (nothing written)."
        ),
    )
    changed.add_argument("project", help="the .tether project whose calibration evidence changed")
    changed.add_argument("--by", default=None, metavar="NAME", help=_BY_HELP)


def _calibration_changed_request(args: argparse.Namespace) -> CalibrationChangedRequest:
    """Build the ``calibration-changed`` request from the parsed options."""
    return CalibrationChangedRequest(project=args.project, by=args.by)


def _run_calibration_changed(args: argparse.Namespace) -> int:
    """Handle ``tether calibration-changed``; exit 2 on a refused request, 1 on a failed write."""
    try:
        result: CalibrationChangedResult = run_service(_calibration_changed_request(args))
    except RequestRefused as exc:
        print(f"tether {CALIBRATION_CHANGED}: {exc}", file=sys.stderr)
        return 2
    except CommandFailed as exc:
        print(f"tether {CALIBRATION_CHANGED}: {exc}", file=sys.stderr)
        return 1
    print(
        f"{result.project}: calibration evidence changes sent ({result.reason}); the correction "
        f"state is {result.state}. Next: tether {CALCULATE_AGAIN}"
    )
    return 0


def _add_calculate_again_parser(subparsers: argparse._SubParsersAction, summary: str) -> None:
    """Register the ``calculate-again`` subcommand (G03 *calculate again*)."""
    again = subparsers.add_parser(
        CALCULATE_AGAIN,
        help=summary,
        description=(
            "Send calculate again: move the correction state from CALIBRATION_STALE to "
            "GAMMA_REVIEW, or to BLEEDTHROUGH_REQUIRED while a bleedthrough factor is missing "
            "or not confirmed. Exit codes: 0 sent, 1 failed, 2 refused (nothing written)."
        ),
    )
    again.add_argument("project", help="the .tether project whose factors are calculated again")
    again.add_argument("--by", default=None, metavar="NAME", help=_BY_HELP)


def _calculate_again_request(args: argparse.Namespace) -> CalculateAgainRequest:
    """Build the ``calculate-again`` request from the parsed options."""
    return CalculateAgainRequest(project=args.project, by=args.by)


def _run_calculate_again(args: argparse.Namespace) -> int:
    """Handle ``tether calculate-again``; exit 2 on a refused request, 1 on a failed write."""
    try:
        result: CalculateAgainResult = run_service(_calculate_again_request(args))
    except RequestRefused as exc:
        print(f"tether {CALCULATE_AGAIN}: {exc}", file=sys.stderr)
        return 2
    except CommandFailed as exc:
        print(f"tether {CALCULATE_AGAIN}: {exc}", file=sys.stderr)
        return 1
    print(f"{result.project}: the correction state is {result.state} ({result.note})")
    return 0


def _add_save_composition_parser(subparsers: argparse._SubParsersAction, summary: str) -> None:
    """Register the ``save-composition`` subcommand (a plot composition to a file, #1438)."""
    save = subparsers.add_parser(
        "save-composition",
        help=summary,
        description=(
            "Write a plot composition of the plot builder to a file: the plot, the project, "
            "the series in order and the plot parameters, and no trace data. Each preset "
            "series is frozen against the project now. Exit codes: 0 written, 1 the write "
            "failed, 2 refused (nothing written)."
        ),
    )
    save.add_argument("path", help="the composition file to write (.json)")
    save.add_argument("--project", required=True, help="the .tether project the plot reads")
    save.add_argument("--plot", required=True, help="the plot: the name of a population function")
    save.add_argument(
        "--series",
        action="append",
        required=True,
        metavar="SPEC",
        help=(
            "a series, in drawing order: all, condition=VALUE, movie=VALUE or "
            "source_file=VALUE; put stale: before it to include its stale fits"
        ),
    )
    save.add_argument("--model", default=None, help="the idealization model the plot reads")
    save.add_argument(
        "--state",
        action="append",
        default=None,
        metavar="NAME=K",
        help="a state option of the plot: state, init_state or final_state",
    )
    save.add_argument(
        "--efficiency",
        choices=("apparent", "corrected"),
        default="apparent",
        help="the FRET efficiency a FRET-efficiency histogram is drawn in (default: apparent)",
    )
    save.add_argument(
        "--rate-unit",
        choices=("s", "frame"),
        default=None,
        help=(
            "the unit of the rates of a dwell-time plot: s for s^-1, refused while the frame "
            "time of its movies is not verified, or frame (default: s^-1 where it is verified, "
            "else per frame)"
        ),
    )
    save.add_argument("--force", action="store_true", help="replace an existing file")


def _save_composition_request(args: argparse.Namespace) -> SaveCompositionRequest:
    """Build the ``save-composition`` request from the parsed options."""
    return SaveCompositionRequest(
        path=args.path,
        project=args.project,
        plot=args.plot,
        series=tuple(args.series),
        model=args.model,
        states=tuple(args.state or ()),
        overwrite=args.force,
        efficiency=args.efficiency,
        settings=() if args.rate_unit is None else (f'rate_unit="{args.rate_unit}"',),
    )


def _run_save_composition(args: argparse.Namespace) -> int:
    """Handle ``tether save-composition``; exit 2 on a refused request, 1 on a failed write.

    Each line is escaped where it is not printable (``_printable_lines``, #2626).
    """
    try:
        result: SaveCompositionResult = run_service(_save_composition_request(args))
    except (RequestRefused, CommandFailed) as exc:
        print(*_printable_lines([f"tether save-composition: {exc}"]), file=sys.stderr)
        return 2 if isinstance(exc, RequestRefused) else 1
    labels = ", ".join(s.label for s in result.composition.series)
    print(*_printable_lines([f"{result.path}: {result.composition.plot} over {labels}"]))
    return 0


def _add_open_composition_parser(subparsers: argparse._SubParsersAction, summary: str) -> None:
    """Register the ``open-composition`` subcommand (read a plot composition, #1438)."""
    opened = subparsers.add_parser(
        "open-composition",
        help=summary,
        description=(
            "Read a plot composition file, print its plot, project, parameters and layer "
            "list, and name each series whose project or molecules cannot be found. "
            "Exit codes: 0 every series can be drawn, 1 at least one cannot or the plot "
            "cannot be drawn in corrected E or with rates in s^-1 as saved, 2 the file was "
            "refused (unreadable, not a composition, or of another format version)."
        ),
    )
    opened.add_argument("path", help="the composition file to read")


def _open_composition_request(args: argparse.Namespace) -> OpenCompositionRequest:
    """Build the ``open-composition`` request from the parsed options."""
    return OpenCompositionRequest(path=args.path)


def _open_composition_warnings(
    _request: OpenCompositionRequest, result: OpenCompositionResult
) -> list[str]:
    """The ``warning:`` line of an ``open-composition``: the model was fitted again (#2578)."""
    return [] if result.refit is None else [f"  warning: {result.refit}"]


def _open_composition_problems(
    _request: OpenCompositionRequest, result: OpenCompositionResult
) -> list[str]:
    """The lines of an ``open-composition`` that cannot draw the plot as saved (#2654).

    Each series that cannot be drawn keeps its own line.
    """
    problems = [f"{label}: {reason}" for label, reason in result.missing]
    if problems:
        problems[0] = f"tether open-composition: {problems[0]}"
    refusals = (result.efficiency_refusal, result.rate_refusal)
    return problems + [f"tether open-composition: {r}" for r in refusals if r is not None]


def _run_open_composition(args: argparse.Namespace) -> int:
    """Handle ``tether open-composition``; exit 1 when a series cannot be drawn.

    Each line is escaped where it is not printable (``_printable_lines``, #2626).
    """
    try:
        request = _open_composition_request(args)
        result: OpenCompositionResult = run_service(request)
    except RequestRefused as exc:
        print(*_printable_lines([f"tether open-composition: {exc}"]), file=sys.stderr)
        return 2
    composition = result.composition
    lines = [f"{result.path}: {composition.plot} of {composition.project_path}"]
    if composition.model_name is not None:
        lines.append(f"  model: {composition.model_name}")
    for name, value in composition.states:
        lines.append(f"  {name}: {value}")
    if composition.efficiency != "apparent":
        lines.append(f"  efficiency: {composition.efficiency} E")
    rate_unit = dict(composition.settings).get("rate_unit")
    if rate_unit is not None:
        lines.append(f"  rates: {'per frame' if rate_unit == 'frame' else 'in s^-1'}")
    if composition.include_rejected:
        lines.append("  rejected molecules: included")
    gone = dict(result.missing)
    for series in composition.series:
        n = (
            "all molecules"
            if series.selection is None
            else f"{series.selection.n_molecules} molecule(s)"
        )
        if series.include_stale:
            n += ", stale fits included"
        if series.model is not None:
            states = "".join(f", {name} {value}" for name, value in series.model.states)
            n += f", model {series.model.name}{states}"
        note = f"  (missing: {gone[series.label]})" if series.label in gone else ""
        lines.append(f"  series {series.label}: {n}{note}")
    print("\n".join(_printable_lines(lines)))
    _print_result_warnings(request, result)
    return 1 if _print_result_problems(request, result) else 0


#: Exit code of every ``tether`` command that stopped because a person must act
#: (ADR-0102 §2); no command uses ``4`` for another meaning.
EXIT_APPROVAL_NEEDED = 4


def _add_run_parser(subparsers: argparse._SubParsersAction) -> None:
    """Register the ``run`` subcommand (run a recipe file, #899)."""
    run = subparsers.add_parser(
        "run",
        help="run the steps of a recipe file, each as a stored job",
        description=(
            "Run a recipe: a JSON file that lists service requests "
            "(ADR-0100). Each step runs through its service command as a job stored in the "
            "project it writes. At a step that needs a person, a policy that the recipe "
            "names decides; with no policy the run stops (exit code 4) and names the "
            "command that approves and the one that continues. Exit codes: 0 every step "
            "ran, 1 a step failed, 2 the recipe was refused (nothing ran), 3 no step failed "
            "but a stage was deferred, 4 stopped at a step that needs a person."
        ),
    )
    run.add_argument("recipe", help="the recipe file (.json)")
    run.add_argument(
        "--dry-run",
        action="store_true",
        help="print the steps, the inputs of each and each approval step; change nothing",
    )
    run.add_argument(
        "--resume",
        action="store_true",
        help="skip the steps that a run of this recipe completed and go on from there",
    )


#: A word that the shell of the platform reads as itself, so it is printed with no quotes.
_PLAIN_WINDOWS_WORD = re.compile(r"[\w+=:,./\\-]+")


def _windows_word(word: str) -> str:
    """Quote ``word`` for the Tether Command Prompt (``cmd.exe``) of Windows (#1310, #1354).

    A word with a space or a sign that the console reads (``&``, ``|``, ``<``, ``>``, ``^``)
    goes in double quotes, so ``cmd.exe`` passes those signs on. The quotes must stay in step
    between ``cmd.exe``, which turns its quote state on and off at each ``"``, and the
    Windows rule by which a program splits its command line into words. Two signs need more:

    - A ``"`` in the word is written ``""``. Inside quotes the program reads ``""`` as one
      ``"``, and ``cmd.exe`` turns its quote state off and on again, so the rest of the word
      stays quoted for both. A backslash before the ``"`` would put ``cmd.exe`` outside the
      quotes, where it would split the command at an ``&`` that follows.
    - A ``%`` is written outside the quotes as ``^%``, between two quoted parts. Inside
      quotes ``cmd.exe`` expands a ``%NAME%`` of the environment; outside them the caret
      stops it, and ``cmd.exe`` then takes the caret away.

    These forms read the same again when ``tether.bat`` passes the words on with ``%*``, so
    the program gets the word unchanged. The backslashes before each quote are doubled, so
    the program reads them as written. A ``!`` stays as it is, because the console expands
    ``!NAME!`` only with delayed expansion, which is off unless a person turns it on.
    """
    if _PLAIN_WINDOWS_WORD.fullmatch(word):
        return word
    quoted, backslashes = ['"'], 0
    for char in word:
        if char == "\\":
            backslashes += 1
            continue
        if char == '"':
            quoted.append("\\" * (2 * backslashes) + '""')
        elif char == "%":
            quoted.append("\\" * (2 * backslashes) + '"^%"')
        else:
            quoted.append("\\" * backslashes + char)
        backslashes = 0
    quoted.append("\\" * (2 * backslashes) + '"')
    return "".join(quoted)


def _command_line(
    *words: str,
    path: str | None = None,
    options: Sequence[str] = (),
    windows: bool | None = None,
) -> str:
    """Write ``words`` as one command that a person can copy and run as printed (#1310).

    ``path`` is a path argument of the command, and ``options`` are the options that go with
    it. They follow ``words`` in that order. A path that starts with ``-`` reads as an option,
    and quotes do not change that. So it comes last, after the options and a ``--`` (#1882).

    A path or a subject with a space stays one word: in quotes for ``cmd.exe`` on Windows,
    the shell the install guide gives there, and in POSIX shell quotes on macOS and Linux.
    A plain word is printed as it is. ``windows`` is the platform, ``None`` for this one.
    """
    if windows is None:
        windows = os.name == "nt"
    if path is not None and path.startswith("-"):
        words = (*words, *options, "--", path)
    else:
        words = (*words, *(() if path is None else (path,)), *options)
    if windows:
        return " ".join(_windows_word(word) for word in words)
    return shlex.join(words)


def _resume_line(args: argparse.Namespace) -> str:
    """The command that continues the recipe of ``tether run``."""
    return _command_line("tether", "run", path=args.recipe, options=("--resume",))


def _print_select(args: argparse.Namespace, stop: ApprovalStop) -> None:
    """Print the ``tether scan select`` command of a run that stopped at ``fit.select``.

    The subject is ``<set id>/v<version>``, and ``/<condition key>`` for one condition. The person
    writes one of the names that are listed for ``CANDIDATE``.
    """
    import json  # noqa: PLC0415

    set_id, _, rest = stop.subject.partition("/v")
    version, _, part = rest.partition("/")
    options = [f"--set-version={version}", *([f"--condition={part}"] if part else [])]
    select = ("tether", "scan", "select", stop.project, set_id, "CANDIDATE", *options)
    names = []
    with contextlib.suppress(OSError, ValueError, KeyError, TypeError):
        with open(stop.report, "rb") as fh:
            fits = json.load(fh)["fits"]
        names = [fit["name"] for fit in fits if not fit["stale"]]
    if names:
        print(*_printable_lines([f"  candidates: {', '.join(names)}"]), file=sys.stderr)
    print(f"  select:   {_command_line(*select, '--report', stop.report)}", file=sys.stderr)
    print("            (write the name of one candidate for CANDIDATE)", file=sys.stderr)
    print(f"  continue: {_resume_line(args)}", file=sys.stderr)


def _print_confirm(args: argparse.Namespace, stop: ApprovalStop) -> None:
    """Print the ``tether correct bleedthrough`` command of a run that stopped at ``alpha.confirm``.

    It confirms the estimate that the report of the stop shows. With no estimate there, the
    person writes α, its source and the reference.
    """
    import json  # noqa: PLC0415

    from tether.project.leakage_factors import UNASSIGNED_SUBJECT  # noqa: PLC0415
    from tether.services.correction_factors import estimate_reference  # noqa: PLC0415

    condition = "" if stop.subject == UNASSIGNED_SUBJECT else stop.subject
    factor = ["--alpha=ALPHA", "--source=SOURCE", "--reference=REFERENCE"]
    note = "(the report has no estimate: write α, its source and the reference)"
    with contextlib.suppress(OSError, ValueError, KeyError, TypeError, StopIteration):
        with open(stop.report, "rb") as fh:
            rows = json.load(fh)["conditions"]
        row = next(r for r in rows if r["condition_id"] == condition)
        # Every digit: the approval of γ compares α with no tolerance (#1795).
        alpha, reference = repr(float(row["estimate"])), estimate_reference(row["n_qualifying"])
        factor = [f"--alpha={alpha}", "--source=estimated", f"--reference={reference}"]
        note = "(this confirms the estimate in the report; another α needs its own source)"
    words = ["tether", "correct", "bleedthrough"]
    # argparse reads a separate word that starts with "-" as an option (#2183).
    if stop.project.startswith("-") or condition.startswith("-"):
        words += [*factor, "--", stop.project, condition]
    else:
        words += [stop.project, condition, *factor]
    print(f"  approve:  {_command_line(*words)}", file=sys.stderr)
    print(f"            {note}", file=sys.stderr)
    print(f"  continue: {_resume_line(args)}", file=sys.stderr)


def _bleedthrough_warnings(
    request: CorrectBleedthroughRequest, result: CorrectBleedthroughResult
) -> list[str]:
    """Return a line for each condition that the policy of a recipe step keeps in apparent E."""
    return [
        f"  warning: {subject} stays in apparent E, by the policy of the recipe: {reason}."
        for subject, reason in result.apparent
    ]


def _print_stop(args: argparse.Namespace, stop: object) -> None:
    from tether.services.recipe import ApprovalStop  # noqa: PLC0415

    assert isinstance(stop, ApprovalStop)
    print(*_printable_lines([f"tether run: {stop}."]), file=sys.stderr)
    if stop.report:
        print(f"  evidence: {stop.report}", file=sys.stderr)
    if stop.step == "fit.select" and stop.report:  # an approval names no fit (#944)
        _print_select(args, stop)
        return
    if stop.step == "alpha.confirm" and stop.report:  # an approval names no α (#2658)
        _print_confirm(args, stop)
        return
    report = stop.report or "REPORT.json"
    # argparse reads a separate word that starts with "-" as an option (#2183).
    dashed = stop.subject.startswith("-")
    subject = (f"--subject={stop.subject}",) if dashed else ("--subject", stop.subject)
    approve = ("tether", "approve", stop.project, stop.step, *subject, "--report", report)
    print(f"  approve:  {_command_line(*approve)}", file=sys.stderr)
    print(f"  continue: {_resume_line(args)}", file=sys.stderr)


def _step_idealized(outcome: StepOutcome) -> bool:
    """Whether a step of a recipe idealized in this run, fitting states on apparent E (#933).

    That is the step's ``fitted`` flag (#1773): an ``idealize`` step that fitted or refit a
    model, or a ``batch`` step that idealized a movie. The flag follows the fit and not the
    step's state, so a step that fitted and then could not record its checkpoint counts,
    although it is ``failed`` and a resumed run runs it again. A ``stale_only`` step that
    refit nothing does not, nor does a step whose command failed. A step skipped as done
    before ran in an earlier run, which printed the warning then.
    """
    return outcome.fitted


def _warn_apparent_e_advisory() -> None:
    """Print the apparent-E warning of ``tether run``, best-effort (#1773).

    A stderr that cannot take the line costs nothing: a closed stream (``ValueError``), one
    that cannot encode it (``UnicodeEncodeError``, a ``ValueError``) or a reader that has
    gone (``OSError``). The error is swallowed, as ``BatchLog`` swallows a failing progress
    display, so the recipe goes on with its next step and keeps its exit code.
    """
    with contextlib.suppress(OSError, ValueError):
        _warn_apparent_e()


def _print_step_warnings(request: Request, outcome: StepOutcome) -> None:
    """Print the warnings and the problems of the command of a step on stderr, best-effort.

    They are the lines that the command prints alone (#2561, #2654), also for a step that ended as
    failed after its command gave a result. The line of the step is flushed first, so that a log
    that takes both streams keeps the order. As with the apparent-E warning, a stderr that
    cannot take a line does not stop the recipe.
    """
    lines = _result_warnings(request, outcome.result) + _result_problems(request, outcome.result)
    if lines:
        with contextlib.suppress(OSError, ValueError):
            print(end="", flush=True)
    for line in lines:
        with contextlib.suppress(OSError, ValueError):
            print(line, file=sys.stderr)


def _step_message(request: Request, message: str) -> str:
    """Return the message of a recipe step as one line of text that cannot act on the terminal.

    A message can hold an answer of Zenodo or a value of a project from another person
    (#2454). The command that can end the error of a ``deposit draft`` step stays on its own
    line, as it is quoted, because an escape in it would name another path.
    """
    if isinstance(request, DepositDraftRequest):
        return escaped_draft_error(request, message)
    return _printable_lines([message])[0]


def _run_recipe(args: argparse.Namespace) -> int:
    """Handle ``tether run``: ``0``, ``1`` failed, ``2`` refused, ``3`` deferred, ``4`` stop."""
    from tether.services.recipe import (  # noqa: PLC0415
        RecipeError,
        plan_recipe,
        read_recipe,
        run_recipe,
    )

    try:
        recipe = read_recipe(args.recipe)
        if args.dry_run:
            for line in _printable_lines(plan_recipe(recipe, resume=args.resume)):
                print(line)
            return 0
        total = len(recipe.steps)
        warned = False

        def report(outcome: StepOutcome) -> None:
            nonlocal warned
            text = f"step {outcome.number}/{total} {outcome.command}: {outcome.state}"
            request = recipe.steps[outcome.number - 1].request
            message = _step_message(request, outcome.message)
            print(text + (f": {message}" if message else ""))
            _print_step_warnings(request, outcome)
            # Once a run, as soon as a step idealized: a run stopped later still warned.
            if not warned and _step_idealized(outcome):
                warned = True
                _warn_apparent_e_advisory()

        result = run_recipe(recipe, resume=args.resume, progress=report)
    except RecipeError as exc:
        print(f"tether run: {exc}", file=sys.stderr)
        return 2
    if result.failed:
        resume = _resume_line(args)
        print(f"tether run: a step failed; fix it and continue with {resume}", file=sys.stderr)
        return 1
    if result.stop is not None:
        _print_stop(args, result.stop)
        return EXIT_APPROVAL_NEEDED
    return BATCH_EXIT_DEFERRED if result.deferred else 0


@dataclasses.dataclass(frozen=True)
class _Route:
    """The command-line route of one service command.

    ``warnings`` makes the warning lines about the result of the command, for the command
    alone and for a step of ``tether run`` (#2561). ``problems`` makes the lines that give the
    reason of an exit code that is not ``0`` in the same way (#2654); ``_result_outcome`` of
    [`tether.services.recipe`][] then fails the step. ``None``: the command has none.
    """

    add_parser: Callable[[argparse._SubParsersAction, str], None]
    to_request: Callable[[argparse.Namespace], Request]
    invoke: Callable[[argparse.Namespace], int]
    warnings: Callable[[Any, Any], list[str]] | None = None
    problems: Callable[[Any, Any], list[str]] | None = None


_ROUTES: dict[str, _Route] = {
    "extract": _Route(_add_extract_parser, _extract_request, _run_extract, _extract_warnings),
    "reextract": _Route(_add_reextract_parser, _reextract_request, _run_reextract),
    "batch": _Route(_add_batch_parser, _batch_request, _run_batch, _batch_warnings),
    "import": _Route(_add_import_parser, _import_request, _run_import, _import_warnings),
    "idealize": _Route(_add_idealize_parser, _idealize_request, _run_idealize),
    ConditionFitsRequest.COMMAND: _Route(
        _add_each_condition_options,
        _each_condition_request,
        _run_each_condition,
        _each_condition_warnings,
    ),
    "set create": _Route(add_set_create_parser, build_request, run_set_change),
    "set edit": _Route(add_set_edit_parser, build_request, run_set_change),
    "set add": _Route(add_set_add_parser, build_request, run_set_change),
    "set remove": _Route(add_set_remove_parser, build_request, run_set_change),
    "set group": _Route(add_set_group_parser, build_request, run_set_change),
    "set replicates": _Route(add_set_replicates_parser, build_request, run_set_change),
    "set relink": _Route(add_set_relink_parser, build_request, run_set_change),
    "set freeze": _Route(add_set_freeze_parser, build_request, run_set_freeze),
    "set show": _Route(add_set_show_parser, build_request, run_set_show),
    "scan run": _Route(add_scan_run_parser, scan_run_request, run_scan_run),
    "scan retry": _Route(add_scan_retry_parser, scan_retry_request, run_scan_retry),
    "scan list": _Route(add_scan_list_parser, build_request, run_scan_list),
    "scan report": _Route(add_scan_report_parser, build_request, run_scan_report),
    "scan select": _Route(add_scan_select_parser, build_request, run_scan_select),
    "results list": _Route(add_results_list_parser, build_request, run_results_list),
    "results show": _Route(add_results_show_parser, build_request, run_results_show),
    "results export": _Route(add_results_export_parser, build_request, run_results_export),
    "compute-feature-values": _Route(
        _add_compute_feature_values_parser,
        _compute_feature_values_request,
        _run_compute_feature_values,
    ),
    "map": _Route(add_map_create_parser, map_create_request, run_map_create, map_create_warnings),
    "map check": _Route(
        add_map_check_parser,
        map_check_request,
        run_map_check,
        map_check_warnings,
        map_check_problems,
    ),
    "map show": _Route(add_map_show_parser, map_show_request, run_map_show),
    "approve": _Route(_add_approve_parser, _approve_request, _run_approve),
    "finish-review": _Route(_add_finish_review_parser, _finish_review_request, _run_finish_review),
    "calibration-changed": _Route(
        _add_calibration_changed_parser, _calibration_changed_request, _run_calibration_changed
    ),
    "calculate-again": _Route(
        _add_calculate_again_parser, _calculate_again_request, _run_calculate_again
    ),
    "correct run": _Route(
        add_correct_run_parser,
        correct_run_request,
        run_correct_run,
        problems=correct_run_problems,
    ),
    "correct report": _Route(add_correct_report_parser, correct_report_request, run_correct_report),
    "correct bleedthrough": _Route(
        add_correct_bleedthrough_parser,
        correct_bleedthrough_request,
        run_correct_bleedthrough,
        _bleedthrough_warnings,
    ),
    "correct contributor": _Route(
        add_correct_contributor_parser, correct_contributor_request, run_correct_contributor
    ),
    "correct override": _Route(
        add_correct_override_parser, correct_override_request, run_correct_override
    ),
    "correct approve": _Route(
        add_correct_approve_parser, correct_approve_request, run_correct_approve
    ),
    "correct apply": _Route(add_correct_apply_parser, correct_apply_request, run_correct_apply),
    "save-composition": _Route(
        _add_save_composition_parser, _save_composition_request, _run_save_composition
    ),
    "open-composition": _Route(
        _add_open_composition_parser,
        _open_composition_request,
        _run_open_composition,
        _open_composition_warnings,
        _open_composition_problems,
    ),
    "plot": _Route(add_plot_parser, plot_request, run_plot, plot_warnings),
    "hand-off": _Route(add_hand_off_parser, hand_off_request, run_hand_off),
    "return-leg": _Route(add_return_leg_parser, return_leg_request, run_return_leg),
    "deeplasi-import": _Route(
        add_deeplasi_import_parser,
        deeplasi_import_request,
        run_deeplasi_import,
        deeplasi_import_warnings,
    ),
    "label reject": _Route(_add_label_reject_parser, _label_reject_request, _run_label_reject),
    "mark-photobleach": _Route(
        _add_mark_photobleach_parser, _mark_photobleach_request, _run_mark_photobleach
    ),
    "finish-curation": _Route(
        _add_finish_curation_parser, _finish_curation_request, _run_finish_curation
    ),
    "reopen-curation": _Route(
        _add_reopen_curation_parser, _reopen_curation_request, _run_reopen_curation
    ),
    "package create": _Route(add_package_create_parser, package_create_request, run_package_create),
    "package check": _Route(add_package_check_parser, package_check_request, run_package_check),
    "package verify": _Route(add_package_verify_parser, package_verify_request, run_package_verify),
    "deposit draft": _Route(add_deposit_draft_parser, deposit_draft_request, run_deposit_draft),
    "deposit upload": _Route(add_deposit_upload_parser, deposit_upload_request, run_deposit_upload),
    "deposit reconcile": _Route(
        add_deposit_reconcile_parser, deposit_reconcile_request, run_deposit_reconcile
    ),
    "deposit status": _Route(add_deposit_status_parser, deposit_status_request, run_deposit_status),
}


def unrouted_commands() -> list[str]:
    """Name each registered service command that has no command-line route."""
    return [entry.name for entry in COMMANDS if entry.name not in _ROUTES]


def _add_info_parser(subparsers: argparse._SubParsersAction) -> None:
    """Register the ``info`` subcommand (a read-only project summary, #655)."""
    info = subparsers.add_parser(
        "info",
        help="summarize what a .tether project holds, without opening it for writing",
        description=(
            "Print, for each project: the schema version, the movies, the conditions, the "
            "molecule, curation and category counts, the correction state, the "
            "idealization models, the ranker model reference and the lock holder. The "
            "project is opened read-only and no lock is taken, so this works on a project "
            "another user holds. Movie files are never read, and trace arrays are read "
            "only for --stale."
        ),
    )
    info.add_argument("projects", nargs="+", help="one or more .tether projects")
    info.add_argument(
        "--json",
        action="store_true",
        help="print one JSON document (a documented, versioned layout) instead of text",
    )
    info.add_argument(
        "--stale",
        action="store_true",
        help=(
            "also count each idealization's stale molecules; this reads the trace arrays "
            "the models were fit on, so it is slower on a large project"
        ),
    )


def _format_curation(counts: CurationCounts) -> str:
    """``3 accepted, 1 rejected, 1 undecided`` for a [`CurationCounts`][]."""
    return f"{counts.accepted} accepted, {counts.rejected} rejected, {counts.undecided} undecided"


def _format_summary(s: ProjectSummary) -> str:
    """The text form of one [`ProjectSummary`][tether.project.summary.ProjectSummary]."""
    lines = [s.path]
    written = f", written by Tether {s.written_by}" if s.written_by else ""
    lines.append(f"  schema version {s.schema_version}{written}")
    lines.append(f"  movies: {len(s.movies)}")
    for m in s.movies:
        frame_time = f"{m.frame_time_s:g} s/frame" if m.frame_time_s else "frame time not recorded"
        lines.append(f"    {m.name}: {m.n_frames} frames, {frame_time}, {m.n_molecules} molecules")
        lines.append(f"      curation: {_format_curation(m.curation)}")
    lines.append(f"  conditions: {len(s.conditions)}")
    for c in s.conditions:
        note = "" if c.materialized else " (not yet in /conditions)"
        lines.append(f"    {c.condition_id}: {c.n_molecules} molecules{note}")
    lines.append(f"  molecules: {s.n_molecules}")
    lines.append(f"  curation: {_format_curation(s.curation)}")
    if s.categories:
        parts = [f"{name} {n}" for name, n in s.categories.items()]
        lines.append(f"  categories: {', '.join(parts)}; {s.uncategorized} uncategorized")
    else:
        lines.append(f"  categories: none set ({s.uncategorized} uncategorized)")
    corrections = s.corrections
    if corrections.ran:
        parts = [f"{method or 'none'} {n}" for method, n in corrections.methods.items()]
        lines.append(f"  corrections: ran ({', '.join(parts)})")
    else:
        lines.append("  corrections: not run")
    lines.append(f"  idealizations: {len(s.idealizations)}")
    for i in s.idealizations:
        states = "? states" if i.n_states is None else f"{i.n_states} states"
        stale = "stale not checked (use --stale)" if i.stale is None else f"{i.stale} stale"
        lines.append(
            f"    {i.name}: method {i.method or 'unknown'}, {states}, "
            f"{i.n_molecules} molecules, {stale}"
        )
    models = ", ".join(s.models) if s.models else "none"
    lines.append(f"  ranker model: {models}")
    lock = s.lock
    if not lock.held:
        lines.append("  lock: not held")
    elif lock.corrupt:
        lines.append("  lock: present but unreadable (owner unknown)")
    else:
        state = "stale" if lock.stale else "active"
        lines.append(
            f"  lock: held by {lock.user}@{lock.host} (pid {lock.pid}) since "
            f"{lock.acquired_utc}, {state}"
        )
    return "\n".join(lines)


def _run_info(args: argparse.Namespace) -> int:
    """Handle ``tether info``; exit 1 if any project could not be read."""
    # Lazy: keep the HDF5 stack off the ``--version`` path.
    import json

    from tether.project.summary import (
        SUMMARY_FORMAT_VERSION,
        ProjectSummaryError,
        read_project_summary,
    )

    failed = False
    documents: list[dict[str, object]] = []
    texts: list[str] = []
    for project in args.projects:
        try:
            summary = read_project_summary(project, check_stale=args.stale)
        except ProjectSummaryError as exc:
            failed = True
            print(f"tether info: {exc}", file=sys.stderr)
            documents.append({"path": project, "error": str(exc)})
            continue
        documents.append(summary.to_dict())
        texts.append(_format_summary(summary))
        # Detect-and-surface (§5.4, #560): stderr, so a --json document stays clean.
        _warn_conflict_copies(project)
    if args.json:
        print(
            json.dumps(
                {
                    "format": "tether-info",
                    "format_version": SUMMARY_FORMAT_VERSION,
                    "tether_version": __version__,
                    "projects": documents,
                },
                indent=2,
            )
        )
    elif texts:
        print("\n\n".join(texts))
    return 1 if failed else 0


def _add_metadata_parser(subparsers: argparse._SubParsersAction) -> None:
    """Register the ``metadata`` subcommand (show or give movie metadata, #911)."""
    meta = subparsers.add_parser(
        "metadata",
        help="show or give a project's frame time, pixel size and channel roles",
        description=(
            "Print each movie's frame time, pixel size and channel roles with their "
            "origin (file, user or unknown) and whether the frame time is verified. "
            "--frame-time and --pixel-size give a value (origin user); a given frame "
            "time is verified only by a separate --confirm-frame-time call."
        ),
    )
    meta.add_argument("project", help="path to the .tether project")
    meta.add_argument(
        "--movie",
        default=None,
        metavar="MOVIE_ID",
        help="the movie to change (default: the only movie of the project)",
    )
    meta.add_argument(
        "--frame-time", type=float, default=None, metavar="SECONDS", help="give the frame time"
    )
    meta.add_argument(
        "--pixel-size", type=float, default=None, metavar="UM", help="give the pixel size in um"
    )
    meta.add_argument(
        "--confirm-frame-time",
        action="store_true",
        help="mark the movie's frame time as verified (a separate call from --frame-time)",
    )
    meta.add_argument("--json", action="store_true", help="print the records as JSON")


def _run_metadata(args: argparse.Namespace) -> int:
    """Handle ``tether metadata``; exit 1 on a refused change, 2 on bad arguments."""
    import json

    from tether.project.core import Project
    from tether.project.lock import LockedError

    if args.confirm_frame_time and args.frame_time is not None:
        print(
            "tether metadata: --confirm-frame-time is a separate action; "
            "give --frame-time first, then confirm it in a second call",
            file=sys.stderr,
        )
        return 2
    try:
        project = Project.open(args.project)
        records = project.movie_metadata()
        changes = args.frame_time is not None or args.pixel_size is not None
        if changes or args.confirm_frame_time:
            movie_id = args.movie
            if movie_id is None:
                if len(records) != 1:
                    raise ValueError(
                        f"the project has {len(records)} movies; name one with --movie"
                    )
                (movie_id,) = records
            # One all-or-nothing write: a refused command (exit 1) leaves the
            # project as it was.
            project.update_movie_metadata(
                movie_id,
                frame_time=args.frame_time,
                pixel_size_um=args.pixel_size,
                confirm_frame_time=args.confirm_frame_time,
            )
            records = project.movie_metadata()
    except (KeyError, ValueError, OSError, LockedError) as exc:
        print(f"tether metadata: {exc}", file=sys.stderr)
        return 1
    _warn_conflict_copies(args.project)
    if args.json:
        print(json.dumps([r.to_dict() for r in records.values()], indent=2))
        return 0
    for r in records.values():
        state = "verified" if r.frame_time_verified else "not verified"
        print(f"{r.movie_id}:")
        print(f"  frame time: {r.frame_time:g} s ({r.frame_time_origin}, {state})")
        print(f"  pixel size: {r.pixel_size_um:g} um ({r.pixel_size_origin})")
        print(f"  channel roles: {r.channel_roles_origin}")
    return 0


#: The stages ``tether status --require`` accepts; ``tether.project.readiness.STAGES`` keys.
#: A literal, so ``build_parser`` stays off the HDF5 stack; a test pins the two equal.
_STATUS_STAGES = (
    "sources",
    "map",
    "traces",
    "curation",
    "corrections",
    "analysis_sets",
    "fits",
    "results",
    "deposit",
)

#: ``tether status`` exits with this code when a ``--require`` stage is not ready.
STATUS_NOT_READY_EXIT = 3


def _add_status_parser(subparsers: argparse._SubParsersAction) -> None:
    """Register the ``status`` subcommand (the readiness of each stage, #896)."""
    status = subparsers.add_parser(
        "status",
        help="print the readiness of each stage of a .tether project and the next step",
        description=(
            "Print each stage of the project in workflow order with its state, each stale "
            "item with the reason, the stored jobs, and the next step. The project is opened "
            "read-only and no lock is taken, as for tether info. Exit codes: 0 read, 1 the "
            f"project could not be read, 2 bad arguments, {STATUS_NOT_READY_EXIT} a --require "
            "stage is not ready."
        ),
    )
    status.add_argument("project", help="the .tether project")
    status.add_argument(
        "--json",
        action="store_true",
        help="print one JSON document (a documented, versioned layout) instead of text",
    )
    status.add_argument(
        "--require",
        action="append",
        choices=_STATUS_STAGES,
        metavar="STAGE",
        help=(
            f"exit {STATUS_NOT_READY_EXIT} unless STAGE is ready (or not needed); give it "
            f"again for more stages. One of: {', '.join(_STATUS_STAGES)}"
        ),
    )


def _format_readiness(r: ProjectReadiness) -> str:
    """The text form of one [`ProjectReadiness`][tether.project.readiness.ProjectReadiness].

    The project can come from another party, so each line is escaped where it is not
    printable (``_printable_lines``, #1996, #2454).
    """
    from tether.project.readiness import SECTIONS  # noqa: PLC0415

    lines = [r.path]
    for section, title in SECTIONS:
        lines.append(f"  {title}")
        for stage in (s for s in r.stages if s.section == section):
            detail = f" ({stage.detail})" if stage.detail else ""
            lines.append(f"    {stage.name}: {stage.state.text}{detail}")
    counts = r.reconciliation
    if counts is not None and counts.movies:
        lines.append(
            f"  new trace generations: {counts.movies} movie(s), {counts.carried} carried "
            f"({counts.waiting} waiting for confirmation), {counts.new} new, {counts.lost} lost"
        )
    if r.correction_versions:
        applied = r.applied_correction_version
        named = f"version {applied} applied" if applied is not None else "none applied"
        lines.append(f"  correction versions: {len(r.correction_versions)} ({named})")
        for v in r.correction_versions:
            mark = " (applied)" if v.applied else ""
            lines.append(
                f"    version {v.version}: approved by {v.approved_by}, {v.approved_at}{mark}"
            )
    else:
        lines.append("  correction versions: none")
    if r.deposits:
        published = sum(d.is_publication for d in r.deposits)
        lines.append(f"  deposits: {len(r.deposits)} ({published} published)")
        lines.extend(f"    {_deposit_line(d)}" for d in r.deposits)
    else:
        lines.append("  deposits: none")
    if r.stale:
        lines.append(f"  stale: {len(r.stale)}")
        lines.extend(f"    {s.item}: {s.reason}" for s in r.stale)
    else:
        lines.append("  stale: none")
    if r.jobs:
        lines.append(f"  jobs: {len(r.jobs)}")
        for j in r.jobs:
            error = f"; {j.error}" if j.error else ""
            lines.append(
                f"    {j.job_id[:8]} {j.command}: {j.state}, "
                f"{j.n_completed} of {j.n_parts} parts complete{error}"
            )
    else:
        lines.append("  jobs: none")
    lines.append(f"  next step: {r.next_step.action}")
    return "\n".join(_printable_lines(lines))


def _deposit_line(d: DepositRecord) -> str:
    """One deposit record (#957) for ``tether status``; a sandbox one is never a publication."""
    head = f"{d.site} {d.deposit_id}"
    if d.is_sandbox:
        kind = "test draft" if d.is_draft else "test record"
        link = f", {d.record_url}" if d.record_url else ""
        return f"{head}: {kind} on the sandbox, not a publication{link}"
    if d.is_draft:
        return f"{head}: draft, made {d.created_utc}"
    version = f", version {d.record_version}" if d.record_version else ""
    return f"{head}: published {d.publication_date}{version}, {d.doi_url}"


def _run_status(args: argparse.Namespace) -> int:
    """Handle ``tether status``: 0 read, 1 unreadable, 3 a ``--require`` stage not ready."""
    import json  # noqa: PLC0415

    from tether.project.readiness import (  # noqa: PLC0415
        READINESS_FORMAT_VERSION,
        ProjectReadinessError,
    )
    from tether.services.status import project_status  # noqa: PLC0415

    try:
        readiness = project_status(args.project)
    except ProjectReadinessError as exc:
        print(f"tether status: {exc}", file=sys.stderr)
        return 1
    if args.json:
        document = {
            "format": "tether-status",
            "format_version": READINESS_FORMAT_VERSION,
            "tether_version": __version__,
            **readiness.to_dict(),
        }
        print(json.dumps(document, indent=2))
    else:
        print(_format_readiness(readiness))
    _warn_conflict_copies(args.project)
    code = 0
    for key in args.require or ():
        stage = readiness.stage(key)
        if not stage.state.done:
            print(f"tether status: {key} is {stage.state.text}", file=sys.stderr)
            code = STATUS_NOT_READY_EXIT
    return code


def main(argv: Sequence[str] | None = None) -> int:
    """Run the CLI. Returns a process exit code (``0`` on success).

    ``--version`` is handled by argparse (which exits ``0``). With no subcommand
    this prints help and returns ``0`` — a no-op success, not an error.
    """
    parser = build_parser()
    args = parser.parse_args(argv)
    command = getattr(args, "command", None)
    if command is None:
        parser.print_help()
        return 0
    route = _ROUTES.get(
        getattr(args, MAP_ROUTE, None)
        or getattr(args, LABEL_ROUTE, None)
        or getattr(args, CORRECT_ROUTE, None)
        or getattr(args, PACKAGE_ROUTE, None)
        or getattr(args, DEPOSIT_ROUTE, None)
        or getattr(args, FORM_ROUTE, None)
        or getattr(args, IDEALIZE_ROUTE, None)
        or command
    )
    if route is not None:
        return route.invoke(args)
    if command == "correct":  # the one form with no registered command
        return run_correct_show(args)
    if command == "deposit":  # publish: no registered command, so no recipe publishes
        return run_deposit_publish(args)
    if command == "run":
        return _run_recipe(args)
    if command == "info":
        return _run_info(args)
    if command == "metadata":
        return _run_metadata(args)
    if command == "export":
        return run_export(args)
    if command == "apertures":
        return run_apertures(args)
    if command == "status":
        return _run_status(args)
    if command == "lock":
        return run_lock(args)
    parser.error(f"unknown command: {command}")  # pragma: no cover
    return 2  # pragma: no cover


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
