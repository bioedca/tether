# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""The extraction page of the Prepare section: movie, options, stage preview, spot overlays (#350).

[`ExtractionSection`][] is the central page of the Prepare section of the shell. The user
chooses one movie and its registration source (a native fit, a saved channel map file or a
Deep-LASI ``.tmap``), sets the extraction options, and then:

* the line under the movie chooser says what the movie is: its file name, frames, frame
  size, bit depth and frame time, or why no reader opens it (#1947). The Import dock's
  **Use in extraction** fills the same chooser and the same layout rows of the form, so the
  page holds one control for each setting. A movie pair, the geometry steps and the channel map
  applied there come too: a line names the pair and the steps, **Extract…** and the queue use
  them, and a preview, which cannot read them yet, is refused (#2761). A frame time typed
  there for a movie whose file records none comes with it: the line names it *from you*, and
  **Extract…** records it in the new project as *from you, not verified* (#1944);
* **Preview** runs every stage of the headless stage preview
  ([`iter_extraction_stages`][tether.project.preview.iter_extraction_stages], #348) on a
  background worker. It reads the movie through the extraction reader, so any movie that
  **Extract…** reads previews too, and a movie it refuses gives the same message (#1415);
  the movie on show stays open until the page clears the preview, previews another movie
  or closes. The stage table shows the outcome of each stage, and the reason when a
  stage fails. The movie viewer then shows the detected spots and the control-point
  residuals, each as a [`MovieOverlay`][tether.gui.movie_panel.MovieOverlay] on the
  [`NapariMoviePanel`][tether.gui.movie_panel.NapariMoviePanel]; there is no new overlay type.
  The **Overlay** chooser names the colours the active trace palette draws (#1949), and the
  viewer is at the page's detail level
  ([`set_detail_level`][tether.gui.extraction.ExtractionSection.set_detail_level]): at Simple,
  napari's own menus, layer list and layer controls are hidden.
* **Extract…** runs the ``extract`` service command into a **new** ``.tether`` project, the
  same command as ``tether extract`` (ADR-0100). The page then shows the summary and the
  result of the advisory donor-side check (#646, ADR-0070): a warning with the evidence and
  the remedy when the halves look swapped, and a note otherwise. The check never changes the
  data and never blocks. When it cannot decide (too few bleach events, no clear majority, or
  not run), the note reads *inconclusive* and adds the next check: what to look at in Curate,
  with a link to the guide (#1952). The **Extraction result** panel gives the molecules, the
  registration in plain words ([`registration_text`][]), that check, and each tag the run
  applied with what it is for ([`tag_lines`][]); **Open in Curate** opens the project in
  Curate with its first molecule selected. Before the run, one line says what it will make
  ([`plan_text`][], #1950): the save dialog's title, and under **Extract…** while the dialog
  asks and the run goes. With **Compute the
  feature values after the extraction** on (the default), the page then runs the
  ``compute-feature-values`` command on the new project, so the ranker and **Find similar
  traces** can read it at once (#1967).
* With a writable project open, **Add to the open project** is chosen and **Extract…** puts
  the movie into that project, with no save dialog (#352). The window runs that write under
  its session lock (``publish``), and the molecule list and the plots then show the grown
  project. A movie that the project holds already gets a new trace generation there, and the
  window opens the reconciliation of #923. **New project** keeps the run described above. A
  project that can take no movie, such as an analysis-only import, leaves **New project** as
  the one choice, and the page says why.
* The **Project** group also asks once for the two
  values the project needs from the user (#1951): the **Condition** name, required, which the
  run writes as the condition's row so it is never *dangling*, and the **Frame time**, filled
  from the movie's file or from the Import dock with its origin, typed otherwise, and allowed
  empty; the result line says what stays unavailable without one.
* A registration over its gate stops **Extract…** before anything is written. The blocking
  [`OverGateDialog`][tether.gui.registration_dialog.OverGateDialog] then asks what to do with
  the movie: import a ``.tmap``, accept it with a flag, or abort it (PRD §7.1, #351). The page
  is busy until the user answers.
* The **Apertures and background** view
  ([`ApertureSection`][tether.gui.apertures.ApertureSection], #922) draws the signal aperture
  and the background ring of every spot, marks the spots at an edge and the overlapping ones,
  and shows the preview traces of the molecules the user selects, before the run.
* The **Queue** view ([`ExtractionQueue`][tether.gui.extraction_queue.ExtractionQueue], #645)
  runs many movies into one project with the registration, the options, the condition and the
  frame time of the page, one after another, and shows the state of each on its row.
* While a preview or an extraction runs, the action bar shows a busy mark with **Cancel**, and
  **Preview** and **Extract…** are disabled, so a second click starts no second run (#1948).
  **Cancel** of a preview frees the page at once and nothing of that preview is shown. Its
  work ends with the stage it is in, runs no later stage and closes its movie (#2054), so a
  preview or an extraction started meanwhile waits for that stage only, and says so.
  The **Preview result** panel then gives the spots of each channel, the control-point pairs
  and the molecule count of both colocalization rules, the rule in use named, each with one
  line of explanation ([`preview_result_lines`][]), then the mean intensity of each half of
  the previewed frames ([`half_lines`][]), with one line that says these describe the halves
  and are no verdict on which half is the donor (#1952). An over-gate registration adds what the
  number means and the two choices, and decides nothing ([`over_gate_text`][]). A click on
  the movie gives the position and the intensity of the nearest detected spot.
* While an extraction runs, a line under the bar names its stage and counts the stages done
  ([`stage_text`][], #354), and its job in the **Jobs** panel shows the same count. **Cancel**
  asks the work to stop between two stages: it then writes nothing, removes its temporary
  file, and the result panel says so. A cancel that comes after the project is written
  stops the feature values only. Closing the window cancels it the same way.

The options form has one row for each field of
[`ExtractionFields`][tether.services.profile.ExtractionFields], the fields of an extraction
profile (#349): every field of [`ExtractOptions`][tether.project.extract.ExtractOptions], with
the channel layout as its four profile fields. Each row has a label in plain words with its
unit, and a tooltip with one sentence and the field's code name ([`OPTION_TEXTS`][]); the
rows sit in the groups of [`OPTION_GROUPS`][] (#1946). At the Simple detail level the form
shows the [`BASIC_OPTIONS`][] and one line on the others; at Expert, every option with its
code name. The level changes only what shows: both read the same profile. An option the
channel layout does not use ([`unused_options`][]) is not offered, a line says why, and the
run reads it at its default. **Reset to defaults** sets every option back to its default,
and a changed option is marked ([`CHANGED_MARK`][]). A value is checked by the same
[`ExtractionError`][tether.project.extract.ExtractionError] path as the command line, and the
error shows beside **Preview** and **Extract…**; it is never a raw traceback.

**Preview** and **Extract…** sit in a bar under the scrolled content, so they stay in view
before and after a run (#1947). The stage table shows every stage with no scroll bar of its
own, and each reads "not run yet" until a preview runs.

[`correct_swapped_halves`][] is the action for a movie of the open project whose donor half and
acceptor half were exchanged (#1953). The window's Curation menu starts it on the movie of the
selected molecule. It asks first ([`swapped_halves_question`][]) and then extracts the movie
again with the settings of the project and the halves exchanged.

The page calls the core only through [`tether.services`][] (ADR-0100): the ``extract`` command
for the run, the ``import`` command for a frame time typed on the Import dock, and the read-only
helpers of [`tether.services.preview`][] for the form, the preview, the stage rows, the spot
views and the donor-side note, and
[`describe_movie`][tether.services.movie_import.describe_movie] for the summary line.

The module imports no Qt at import time; the class imports it when it is built.
"""

from __future__ import annotations

import os
import threading
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from functools import cache, partial
from os import PathLike
from pathlib import Path
from types import SimpleNamespace
from typing import TYPE_CHECKING, Any

from tether.gui.messages import EmptyState, Level
from tether.gui.preferences import DialogFolders
from tether.gui.registration_dialog import (
    OVER_GATE_MEANING,
    WAITING_TEXT,
    OverGateChoice,
    OverGateDialog,
    aborted_text,
    answered_request,
    waiting_text,
    without_layout,
)
from tether.services import preview as preview_service

if TYPE_CHECKING:
    from tether.gui.extraction_queue import ExtractionQueue, QueueRow, QueueWatch
    from tether.gui.movie_panel import MovieOverlay
    from tether.gui.tasks import BackgroundTask, CancelToken, JobLog, ProgressReport, TaskOutcome
    from tether.project.extract import ExtractionSummary, ExtractOptions
    from tether.project.preview import ExtractionPreview
    from tether.services import ExtractRequest, ExtractResult
    from tether.services.batch import BatchRequest
    from tether.services.extract import OverGateRefused, PublishResult
    from tether.services.movie_import import GeometryChoice, MovieDescription
    from tether.services.movies import ProjectMovie
    from tether.services.preview import PreviewMovie
    from tether.services.profile import ExtractionProfile

__all__ = [
    "BASIC_OPTIONS",
    "CHANGED_MARK",
    "COLOUR_WORDS",
    "DONOR_SIDE_GUIDE",
    "HALF_TEXTS",
    "HALVES_NOTE",
    "INCONCLUSIVE_VERDICTS",
    "MAKE_MAP_MENU",
    "NEXT_CHECK_TEXT",
    "NOT_RUN_YET",
    "NO_PREVIEW_TEXT",
    "OPTION_GROUPS",
    "OPTION_TEXTS",
    "OTHERS_AT_DEFAULTS",
    "OVER_GATE_TEXTS",
    "REGISTRATION_SOURCES",
    "RESULT_TEXTS",
    "RULE_TEXTS",
    "STAGE_TEXTS",
    "SWAPPED_HALVES",
    "SWAPPED_HALVES_MENU",
    "SWAPPED_HALVES_QUESTION",
    "TAG_TEXTS",
    "VIEW_NAMES",
    "ExtractionSection",
    "OptionText",
    "half_lines",
    "half_means",
    "mapped_acceptor_half",
    "correct_swapped_halves",
    "movie_filter",
    "movie_summary",
    "option_label",
    "option_tooltip",
    "over_gate_text",
    "preview_overlays",
    "plan_text",
    "preview_result_lines",
    "publish_level",
    "publish_text",
    "registration_text",
    "stage_text",
    "steps_text",
    "swapped_halves_question",
    "swapped_remedy",
    "tag_lines",
    "unused_options",
    "unused_text",
    "view_label",
    "with_next_check",
]

#: The registration sources the page offers: a native fit, a map file, a ``.tmap``.
REGISTRATION_SOURCES: tuple[str, ...] = ("native", "map-file", "tmap")
_SOURCE_LABELS = {
    "native": "Native fit from the movie's own spots",
    "map-file": "Channel map file (.npz)",
    "tmap": "Deep-LASI .tmap",
}
#: The menu entry that makes a channel map, as a text of the page names it (#2503).
MAKE_MAP_MENU = "Calibration → Make channel map…"
_SOURCE_FILTERS = {"map-file": "Channel map (*.npz)", "tmap": "Deep-LASI map (*.tmap)"}
_TETHER_FILTER = "Tether project (*.tether)"
#: The interval of the main-thread poll of a running preview or extraction, in ms.
_POLL_MS = 50
#: What the page says of each stage of a running extraction (#354): the stages of
#: [`EXTRACTION_STAGES`][tether.project.extract.EXTRACTION_STAGES], then
#: [`FEATURES_STAGE`][tether.services.extract.FEATURES_STAGE], then the two stages of the
#: project after the last movie of a queue (#645).
STAGE_TEXTS: Mapping[str, str] = {
    "read": "Reading the movie",
    "split": "Splitting the two channels",
    "detect": "Finding the spots",
    "prealign": "Aligning the two channels",
    "pair": "Matching the spots into pairs",
    "register": "Fitting the channel map",
    "colocalize": "Choosing the molecules",
    "extract": "Reading the traces",
    "write": "Writing the project",
    "features": "Computing the feature values",
    "correct": "Correcting the project",
    "idealize": "Idealizing the project",
}
_CANCELLING = "Cancelling… The stage that runs now goes to its end first."
_CANCELLING_FEATURES = "Cancelling… The movie is in the project. Only its feature values stop."
_WAITING_FOR_PREVIEW = "Waiting for the cancelled preview to stop…"
#: How long the movie field waits for typing to settle before it reads the movie, in ms.
_SUMMARY_WAIT_MS = 300
#: The room that a text of **Preview result** needs beside its label, in characters.
_TEXT_CHARS = 30
#: The height that the movie viewer always has, in px: a square movie fills it in the narrowest
#: column. A taller page gives it more.
_VIEWER_PX = 360
#: The summary line before a movie is chosen.
_NO_MOVIE = "No movie chosen yet."
#: The words under **Frame time** for each origin of its value (#1951).
_FRAME_TIME_FROM_FILE = "From the movie's file."
_FRAME_TIME_FROM_DOCK = "From you, typed in the Import dock: recorded as not verified."
_FRAME_TIME_FROM_YOU = "From you: recorded as not verified."
_FRAME_TIME_NOT_GIVEN = (
    "Not given: you may leave it empty, but the time axis is then in frames and rates in s⁻¹ "
    "are not available until a frame time is given."
)
_CONDITION_PLACEHOLDER = "Required: the name of the movie's condition"
#: The outcome of every stage before a preview ran, or after its inputs were refused (#1947).
NOT_RUN_YET = "not run yet"

#: The empty state above the stage table until a preview runs (#1924).
NO_PREVIEW_TEXT = (
    "No preview has run. Press Preview to run each stage and see its outcome here. Nothing "
    "is written."
)
#: The names of the overlay views of the movie viewer, by the key of ``spot_views``.
VIEW_NAMES = {
    preview_service.SPOTS: "Detected spots",
    preview_service.RESIDUALS: "Control-point residuals",
}
#: What each view's two colours mark, by view name: ``{donor}`` and ``{acceptor}`` are colours.
_VIEW_LEGENDS = {
    VIEW_NAMES[preview_service.SPOTS]: "{donor}: donor, {acceptor}: acceptor",
    VIEW_NAMES[preview_service.RESIDUALS]: (
        "{donor}: donor mapped by the fit, {acceptor}: acceptor found"
    ),
}
#: The donor and the acceptor colour of each trace palette
#: ([`TRACE_PALETTES`][tether.gui.theme.TRACE_PALETTES]) in words, the same in both themes
#: (#1949): ``classic`` draws green and red, ``safe`` green and magenta.
COLOUR_WORDS: Mapping[str, Mapping[str, str]] = {
    "classic": {"donor": "green", "acceptor": "red"},
    "safe": {"donor": "green", "acceptor": "magenta"},
}


def view_label(name: str, trace_palette: str) -> str:
    """Return the **Overlay** chooser's text of view ``name`` under ``trace_palette`` (#1949).

    The text names the colours the palette draws, for example
    ``Detected spots (green: donor, magenta: acceptor)``. A palette with no words in
    [`COLOUR_WORDS`][] gives the bare name: no colour is named rather than a wrong one.
    """
    words = COLOUR_WORDS.get(trace_palette)
    legend = _VIEW_LEGENDS.get(name)
    if words is None or legend is None:
        return name
    return f"{name} ({legend.format(**words)})"


# The texts of the Preview result panel (#1948). The extraction guide quotes each one, and
# ``tests/test_gui_extraction.py`` binds the guide to them.
#: The explanation of each count of the Preview result panel, by the count it explains.
RESULT_TEXTS = {
    "donor": "The spots that detection found in the donor half.",
    "acceptor": "The spots that detection found in the acceptor half.",
    "pairs": "Donor and acceptor spots matched to each other, to fit the channel map.",
    "no-pairs": "An imported map needs no pairs: nothing is fitted.",
    "in-use": "Extract… keeps these molecules.",
    "not-in-use": "Choose this rule in colocalization to keep these molecules instead.",
}
#: What each colocalization rule keeps, one sentence each.
RULE_TEXTS = {
    "partner-in-both": (
        "A donor spot is a molecule only when an acceptor spot is found where the map puts it."
    ),
    "donor-anchored": (
        "Every donor spot whose window fits in both halves is a molecule, with an acceptor "
        "spot found or not."
    ),
}
#: What an over-gate registration means, and the two choices the user has.
OVER_GATE_TEXTS = (
    OVER_GATE_MEANING,
    "Choose one: use a channel map file or a Deep-LASI .tmap in Registration, or click "
    "Extract… to continue.",
    "Extract… asks you again before it writes. If you accept, it keeps every molecule and tags "
    "each one low-confidence-registration. Nothing later in Tether removes a tagged molecule.",
)

# The two halves of the previewed frames (#1952). The extraction guide quotes each text.
#: The explanation of the mean intensity of each half, by the half it explains.
HALF_TEXTS = {
    "donor": "The mean intensity of the previewed frames in the half set as donor.",
    "acceptor": "The mean intensity of the previewed frames in the half set as acceptor.",
}
#: The line under the two means: they describe the halves and are never a verdict.
HALVES_NOTE = "These numbers describe the two halves. They do not say which half is the donor."

# The next check when the donor-side check cannot decide (#1952). No new verdict: the text
# names what to look at, as the extraction guide's "check a trace yourself" does.
#: The verdicts of the donor-side check that decide nothing, as the core names them.
INCONCLUSIVE_VERDICTS = ("insufficient", "mixed", "not-run")
#: What to look at in Curate when the donor-side check cannot decide.
#: Only a whole bleach sequence settles it: a FRET change can also move the two traces
#: apart, but it is not followed by both traces at background (side_check's rule).
NEXT_CHECK_TEXT = (
    "Next check: open the project in Curate. Look at a few molecules whose two traces "
    "both end at background. See which channel falls first. When the acceptor bleaches "
    "first, the acceptor trace falls and stays at background, and the donor trace rises "
    "before it falls too. When the donor bleaches first, both traces fall together."
)
#: The guide, and its section, that the next check links to.
DONOR_SIDE_GUIDE = "docs/how-to/extract-traces.md"
_NEXT_CHECK_SECTION = "#when-the-donor-side-check-cannot-decide"

# The result panel of an extraction (#1950). The extraction guide quotes each tag's text.
#: What each tag that an extraction can apply is for, by the tag. The registration's
#: ``molecule_tags`` (`tether.imaging.calibrate`) are the only tags an extraction applies.
TAG_TEXTS = {
    "low-confidence-registration": (
        "The registration was over the gate, so an acceptor may be read beside its spot. "
        "Check a few of these molecules in Curate. Nothing later in Tether removes a "
        "tagged molecule."
    ),
}
#: The line of a tag with no text in [`TAG_TEXTS`][].
_OTHER_TAG = "A tag of the extraction. Curate shows it on each molecule."
#: The tags line when the extraction applied no tag.
_NO_TAGS = "Tags: none. The extraction applied no tag to the molecules."
#: The registration sources in words, by ``ExtractionSummary.registration_source``.
_REGISTRATION_WORDS = {
    "native": "a native fit from the movie's own spots",
    "map-file": "the channel map file",
    "imported": "the Deep-LASI .tmap",
}


@dataclass(frozen=True)
class OptionText:
    """The words of one extraction option on the page (#1946).

    ``label`` names the option in plain words and ``unit`` is its unit, empty for a choice or
    a plain number. ``tip`` is one sentence on what it does; the tooltip adds the code name.
    ``group`` is one of [`OPTION_GROUPS`][].
    """

    label: str
    unit: str
    tip: str
    group: str


#: The groups of the options form, in their order (#1946).
OPTION_GROUPS: tuple[str, ...] = (
    "Channels",
    "Detection",
    "Registration",
    "Colocalization",
    "Apertures and background",
)

_CHANNELS, _DETECTION, _REGISTRATION, _COLOC, _APERTURES = OPTION_GROUPS

#: The label, unit, tooltip and group of each option, by its code name (#1946). A test fails
#: when a field of the extraction profile has no entry. The units are those of
#: ``ExtractionFields``; the documentation lists each label beside its code name.
OPTION_TEXTS: dict[str, OptionText] = {
    "donor_side": OptionText(
        "Donor half",
        "",
        "Which half of a side-by-side frame holds the donor, when no channel layout is set.",
        _CHANNELS,
    ),
    "channel_layout": OptionText(
        "Channel layout",
        "",
        "Where the two channels are in each frame: side by side, top and bottom, or two "
        "rectangles.",
        _CHANNELS,
    ),
    "channel_layout_donor": OptionText(
        "Donor half of the layout",
        "",
        "Which half of the channel layout holds the donor.",
        _CHANNELS,
    ),
    "channel_layout_donor_rect": OptionText(
        "Donor rectangle",
        "px",
        "The donor rectangle of a rectangles layout as y1, x1, y2, x2, counted from 1.",
        _CHANNELS,
    ),
    "channel_layout_acceptor_rect": OptionText(
        "Acceptor rectangle",
        "px",
        "The acceptor rectangle of a rectangles layout as y1, x1, y2, x2, counted from 1.",
        _CHANNELS,
    ),
    "detection_mode": OptionText(
        "Detection method",
        "",
        "How spots are found; empty uses wavelet.",
        _DETECTION,
    ),
    "detection_threshold": OptionText(
        "Detection threshold",
        "fraction of the maximum",
        "The share of the detection image's maximum that a spot must reach, from 0 to below 1; "
        "the intensity, bandpass and zmw methods use it, and empty uses the method's own.",
        _DETECTION,
    ),
    "detection_block": OptionText(
        "Frames averaged for detection",
        "frames",
        "How many frames are averaged into the image that spots are found in.",
        _DETECTION,
    ),
    "min_separation": OptionText(
        "Minimum spot separation",
        "px",
        "The smallest distance between two spots; empty uses the method's own.",
        _DETECTION,
    ),
    "prealign": OptionText(
        "Prealignment",
        "",
        "How the two halves are first lined up: a shift only, or a shift, a turn and a scale.",
        _REGISTRATION,
    ),
    "prealign_upsample": OptionText(
        "Prealignment upsampling",
        "",
        "How finely the first lining-up resolves a shift: 10 resolves a tenth of a pixel.",
        _REGISTRATION,
    ),
    "prealign_low_sigma": OptionText(
        "Prealignment low sigma",
        "px",
        "The smaller blur of the filter applied before the first lining-up.",
        _REGISTRATION,
    ),
    "prealign_high_sigma": OptionText(
        "Prealignment high sigma",
        "px",
        "The larger blur of the filter applied before the first lining-up.",
        _REGISTRATION,
    ),
    "pair_tol": OptionText(
        "Pairing tolerance",
        "px",
        "How far apart a donor and an acceptor spot may be to pair them for the channel map.",
        _REGISTRATION,
    ),
    "rms_gate": OptionText(
        "Registration gate",
        "px",
        "The largest RMS residual of the channel map that passes; over it, Extract… asks you "
        "first and tags every molecule it keeps low-confidence-registration.",
        _REGISTRATION,
    ),
    "coloc_distance": OptionText(
        "Colocalization distance",
        "px",
        "How far from where the map puts it an acceptor spot may be found.",
        _COLOC,
    ),
    "colocalization": OptionText(
        "Colocalization rule",
        "",
        "Which donor spots are molecules: only those with an acceptor spot where the map puts "
        "it, or every donor spot.",
        _COLOC,
    ),
    "window": OptionText(
        "Aperture window",
        "px",
        "The side of the square cut around each spot; an odd number.",
        _APERTURES,
    ),
    "disk_radius": OptionText(
        "Signal disk radius",
        "px",
        "The radius of the disk whose pixels are summed as the signal of a spot.",
        _APERTURES,
    ),
    "ring_inner": OptionText(
        "Background ring inner radius",
        "px",
        "The inner radius of the ring whose pixels give the background of a spot.",
        _APERTURES,
    ),
    "ring_outer": OptionText(
        "Background ring outer radius",
        "px",
        "The outer radius of the ring whose pixels give the background of a spot.",
        _APERTURES,
    ),
    "bg_window": OptionText(
        "Background window",
        "frames",
        "How many frames the moving average of the background spans.",
        _APERTURES,
    ),
}

#: The options the Simple detail level shows: the ones a first extraction needs (#1946).
#: The layout and its donor, the detection method and its threshold (only three methods use
#: the threshold), and the colocalization rule. The others keep their values when hidden.
BASIC_OPTIONS: frozenset[str] = frozenset(
    {
        "donor_side",
        "channel_layout",
        "channel_layout_donor",
        "channel_layout_donor_rect",
        "channel_layout_acceptor_rect",
        "detection_mode",
        "detection_threshold",
        "colocalization",
    }
)

#: The line under the basic options at the Simple level when the others are at their defaults.
OTHERS_AT_DEFAULTS = (
    "Other options at their defaults. Choose Expert in Preferences to see every option."
)
#: The mark before the label of an option that differs from its default (#1946).
CHANGED_MARK = "• "

# Why the chosen channel layout does not use an option (#1946).
_LAYOUT_NAMES_DONOR = "the channel layout names the donor"
_NEEDS_LAYOUT = "only a channel layout with two halves uses it"
_RECTANGLES_ONLY = "only a rectangles layout uses it"
_RECTANGLES_NAME = "the two rectangles name the channels"
_RECTS = ("channel_layout_donor_rect", "channel_layout_acceptor_rect")


#: What each field of the geometry steps changes, as the page names it (#2761).
_STEP_WORDS = {
    "frame_steps": "whole frame",
    "donor_recipe": "donor channel",
    "acceptor_recipe": "acceptor channel",
}
_PAIR_UNUSED = "Not offered for a movie pair: each file is one whole channel."
_PAIR_NO_TMAP = (
    "a Deep-LASI .tmap splits one camera frame, so it is not for a movie pair. Choose a native "
    "fit or a channel map file that was made from a pair of bead files"
)
#: Why no preview runs, and what the user can do in place of it (#2761).
_NO_PREVIEW = (
    "Preview and Review apertures cannot read a movie pair or geometry steps yet. Check the "
    "channels on the frame view of the Import dock, then click Extract…, which reads them"
)


def steps_text(steps: Mapping[str, Any]) -> str:
    """Return the geometry steps of a request in words, ``""`` for none (#2761).

    ``steps`` holds the fields ``frame_steps``, ``donor_recipe`` and ``acceptor_recipe`` of an
    ``extract`` or a ``batch`` request; other fields are not read.
    """
    return "; ".join(f"{words}: {steps[n]}" for n, words in _STEP_WORDS.items() if steps.get(n))


def unused_options(layout: str, *, pair: bool = False) -> dict[str, str]:
    """Return the options the channel ``layout`` does not use, each with why (#1946).

    A movie ``pair`` uses no option of the channels: each file is one whole channel (#2761).
    ``layout`` is the text of ``channel_layout``: empty for none, which is the side-by-side
    split ``donor_side`` names, or ``side-by-side``, ``top-bottom`` or ``rectangles``. A
    layout names its own donor, so ``donor_side`` is unused beside one; the donor half needs
    a half layout, and the two rectangles a rectangles layout. An unknown kind uses all.
    """
    if pair:
        names = [name for name, text in OPTION_TEXTS.items() if text.group == _CHANNELS]
        return dict.fromkeys(names, _PAIR_UNUSED)
    if not layout:
        return {"channel_layout_donor": _NEEDS_LAYOUT, **dict.fromkeys(_RECTS, _RECTANGLES_ONLY)}
    if layout in ("side-by-side", "top-bottom"):
        return {"donor_side": _LAYOUT_NAMES_DONOR, **dict.fromkeys(_RECTS, _RECTANGLES_ONLY)}
    if layout == "rectangles":
        return {"donor_side": _LAYOUT_NAMES_DONOR, "channel_layout_donor": _RECTANGLES_NAME}
    return {}


def unused_text(unused: Mapping[str, str]) -> str:
    """Return the line that names each option the layout does not use and why, or ``""``."""
    if not unused:
        return ""
    if _PAIR_UNUSED in unused.values():
        return _PAIR_UNUSED
    lines = [f"{OPTION_TEXTS[name].label}: {why}." for name, why in unused.items()]
    return "\n".join(["Not offered with this channel layout:", *lines])


def option_label(name: str, *, expert: bool = False, changed: bool = False) -> str:
    """Return the label of option ``name``: plain words and unit, at Expert its code name.

    An option that differs from its default starts with [`CHANGED_MARK`][] (#1946).
    """
    words = OPTION_TEXTS[name]
    text = f"{words.label} ({words.unit})" if words.unit else words.label
    if expert:
        text = f"{text} · {name}"
    return f"{CHANGED_MARK}{text}" if changed else text


def option_tooltip(name: str, default: str | None = None) -> str:
    """Return the tooltip of option ``name``: its sentence and its code name (#1946).

    With ``default``, the option differs from it, and the tooltip says so.
    """
    text = f"{OPTION_TEXTS[name].tip} Code name: {name}."
    if default is not None:
        text += f" Changed from its default, {default or 'none'}."
    return text


# The stage outcomes the panel reads, as the stage table shows them; the page reaches the
# core only through tether.services (ADR-0100), and a test keeps these equal to the core's.
_FAILED, _SKIPPED, _OVER_GATE = "failed", "skipped", "over-gate"


def preview_result_lines(preview: ExtractionPreview) -> list[tuple[str, str, str]]:
    """Return the ``(label, count, explanation)`` lines of the Preview result panel (#1948).

    The spots that detection found in each channel, the control-point pairs, and the
    molecules of both colocalization rules: the rule in use first, named, then what the
    other rule would keep. A line whose stage did not run is left out.
    """
    lines: list[tuple[str, str, str]] = []
    detect = preview.stage("detect")
    if detect is not None and detect.outcome != _FAILED:
        for side in ("donor", "acceptor"):
            count = str(len(detect.outputs[f"{side}_spots"]))
            lines.append((f"{side.capitalize()} spots", count, RESULT_TEXTS[side]))
    pair = preview.stage("pair")
    if pair is not None and pair.outcome == _SKIPPED:
        lines.append(("Control-point pairs", "not used", RESULT_TEXTS["no-pairs"]))
    elif pair is not None and "n_pairs" in pair.outputs:
        pairs = str(pair.outputs["n_pairs"])
        lines.append(("Control-point pairs", pairs, RESULT_TEXTS["pairs"]))
    coloc = preview.stage("colocalize")
    if coloc is not None and coloc.outcome != _FAILED:
        chosen = coloc.parameters["policy"]
        counts = coloc.outputs["rule_counts"]
        for rule in sorted(counts, key=lambda r: r != chosen):
            use, explain = ("in use", "in-use") if rule == chosen else ("not in use", "not-in-use")
            text = f"{RULE_TEXTS[rule]} {RESULT_TEXTS[explain]}"
            lines.append((f"Molecules, {rule} ({use})", str(counts[rule]), text))
    return lines


def half_means(preview: ExtractionPreview) -> tuple[float, float] | None:
    """Return the mean intensity of the donor and the acceptor half of the previewed frames.

    The halves are the ``split`` stage's two stacks, as the layout of the preview sets them
    (#1952). ``None`` when that stage did not split the movie. The page computes this on the
    background worker, since it reads every previewed frame.
    """
    import numpy as np

    split = preview.stage("split")
    if split is None or split.outcome == _FAILED:
        return None
    stacks = [split.outputs.get(f"{side}_stack") for side in ("donor", "acceptor")]
    if any(stack is None for stack in stacks):
        return None
    donor, acceptor = (float(np.mean(stack, dtype=np.float64)) for stack in stacks)
    return donor, acceptor


def half_lines(means: tuple[float, float] | None) -> list[tuple[str, str, str]]:
    """Return the ``(label, mean, explanation)`` lines of the two halves, or none (#1952)."""
    if means is None:
        return []
    return [
        (f"{side.capitalize()} half, mean intensity", f"{mean:.4g}", HALF_TEXTS[side])
        for side, mean in zip(("donor", "acceptor"), means, strict=True)
    ]


def with_next_check(text: str) -> str:
    """Return the donor-side ``text`` and the next check after it, as rich text (#1952).

    ``text`` is escaped, so a file name in it shows as typed. The next check names what to
    look at in Curate and links to the guide's section on it.
    """
    import html

    from tether.gui import about

    url = f"{about.docs_page_url(DONOR_SIDE_GUIDE)}{_NEXT_CHECK_SECTION}"
    return (
        f"{html.escape(text)}<br>{html.escape(NEXT_CHECK_TEXT)} "
        f'<a href="{url}">Open the guide: when the donor-side check cannot decide</a>'
    )


def registration_text(summary: ExtractionSummary) -> str:
    """Return the registration of an extraction in plain words (#1950).

    The line names where the channel map came from, its residual and the gate it was judged
    against, and what an over-gate residual means for the molecules.
    """
    import math

    source = _REGISTRATION_WORDS.get(summary.registration_source, summary.registration_source)
    if not math.isfinite(summary.rms_residual):
        return f"Registration: {source}, with no control points to measure a residual."
    rms = f"a residual of {summary.rms_residual:.3f} px"
    gate = "" if summary.rms_gate is None else f" the {summary.rms_gate:g} px gate"
    if summary.low_confidence_registration:
        over = f", over{gate}" if gate else ", over the gate"
        return (
            f"Registration: {source}, with {rms}{over}. The two halves may not line up. "
            "Every molecule is kept and tagged low-confidence-registration."
        )
    within = f", within{gate}" if gate else ""
    return f"Registration: {source}, with {rms}{within}. The two halves line up."


def tag_lines(tags: tuple[str, ...]) -> list[str]:
    """Return one line for each tag that an extraction applied: the tag and what it is for.

    The text of a tag is in [`TAG_TEXTS`][]; another tag gets a generic line (#1950).
    """
    return [f"{tag}: {TAG_TEXTS.get(tag, _OTHER_TAG)}" for tag in tags]


def plan_text(
    movie: str,
    source: str,
    source_path: str | None,
    options: ExtractOptions,
    *,
    into: str | None = None,
    acceptor: str | None = None,
    steps: Mapping[str, str] | None = None,
) -> str:
    """Return the one line that says what **Extract…** will make (#1950).

    ``into`` is the file name of the open project that the movie goes into (#352), or
    ``None`` for a new project. ``acceptor`` is the acceptor file of a movie pair, and
    ``steps`` are the geometry steps, by the field of the request (#2761).

    ``movie`` and ``source_path`` are paths, ``source`` is one of [`REGISTRATION_SOURCES`][]
    and ``options`` are the options the run is given. The line names the movie, the channel
    layout the run applies and the channel map. A native fit splits by
    ``options.channel_layout``, or side by side with the donor on ``options.donor_side``
    when that is ``None``; a map file or a ``.tmap`` splits by its own stored geometry and
    ignores both, so the line says so rather than name a layout the run does not use.
    """
    makes = "A new project from" if into is None else f"Into {into} from"
    of = Path(movie).name if acceptor is None else f"{Path(movie).name} + {Path(acceptor).name}"
    found = steps_text(steps or {})
    after = f"; geometry steps ({found})" if found else ""
    if source == "native":
        layout = _layout_words(options) if acceptor is None else "a movie pair"
        return f"{makes} {of}: {layout}; a native fit{after}"
    name = Path(source_path).name if source_path else "not chosen"
    kind = "channel map" if source == "map-file" else ".tmap"
    return f"{makes} {of}: the layout of the {kind} {name}{after}"


def _layout_words(options: ExtractOptions) -> str:
    """Return the channel layout of a native-fit run with ``options`` in words (#1950)."""
    layout = options.channel_layout
    if layout is None:
        return f"side-by-side layout, donor {options.donor_side}"
    if layout.kind == "rectangles":
        donor = ",".join(str(v) for v in layout.donor_rect or ())
        acceptor = ",".join(str(v) for v in layout.acceptor_rect or ())
        return f"rectangles layout, donor {donor}, acceptor {acceptor}"
    # A half layout fills in its default donor (top, left) when none is given.
    return f"{layout.kind} layout, donor {layout.donor}"


def over_gate_text(preview: ExtractionPreview) -> str | None:
    """Return what an over-gate registration means and the two choices, else ``None`` (#1948).

    The first sentence gives the residual and the gate of the map; the others are
    [`OVER_GATE_TEXTS`][]. Nothing is chosen for the user.
    """
    register = preview.stage("register")
    if register is None or register.outcome != _OVER_GATE:
        return None
    reg = register.outputs["registration"]
    first = (
        f"Registration over the gate: the channel map's residual is RMS {reg.rms_residual:.3f} "
        f"px, larger than the {reg.gate_px:g} px gate (rms_gate)."
    )
    return " ".join((first, *OVER_GATE_TEXTS))


def movie_filter() -> str:
    """Return the movie file filter of the page: every container extraction reads (#1415).

    The patterns are the file suffixes of the readers in
    [`EXTRACTED_CONTAINERS`][tether.io.movie.EXTRACTED_CONTAINERS]
    ([`movie_file_suffixes`][tether.services.movies.movie_file_suffixes]), so a container
    that joins that list joins the filter; "All files" follows.
    """
    from tether.services.movies import movie_file_suffixes

    patterns = " ".join(f"*{suffix}" for suffix in movie_file_suffixes())
    return f"Movie ({patterns});;All files (*)"


def movie_summary(movie: MovieDescription, given: float | None = None) -> str:
    """Return the one-line summary of a movie that the page shows under its chooser (#1947).

    The file name, the number of frames, the frame size (width × height, in pixels), the bit
    depth of the pixels, and the frame time, or "not given" when the file does not record it.
    A frame time ``given`` by the user for a file that records none reads "from you" (#1944).
    """
    import numpy as np

    height, width = movie.frame_shape
    try:
        dtype = np.dtype(movie.pixel_type)
    except TypeError:
        depth = movie.pixel_type
    else:
        kind = {"u": "", "i": " signed", "f": " float"}.get(dtype.kind)
        depth = movie.pixel_type if kind is None else f"{dtype.itemsize * 8}-bit{kind}"
    if movie.frame_time is not None:
        frame_time = f"{movie.frame_time:g} s"
    else:
        frame_time = "not given" if given is None else f"{given:g} s, from you"
    frames = "1 frame" if movie.shape[0] == 1 else f"{movie.shape[0]} frames"
    return f"{movie.name}: {frames}, {width} × {height} px, {depth}, frame time {frame_time}"


def preview_overlays(
    preview: ExtractionPreview, frame_shape: tuple[int, int], *, aperture_radius: float
) -> dict[str, MovieOverlay]:
    """Return one [`MovieOverlay`][tether.gui.movie_panel.MovieOverlay] per view, by view name.

    The views are those of
    [`spot_views`][tether.services.preview.spot_views]: the detected spots, and the
    control-point residuals of a native fit, in the raw camera frame.
    """
    from tether.gui.movie_panel import MovieOverlay

    return {
        VIEW_NAMES[key]: MovieOverlay(
            donor_xy=green, acceptor_xy=red, aperture_radius=aperture_radius
        )
        for key, (green, red) in preview_service.spot_views(preview, frame_shape).items()
    }


class _Stage:
    """The stage a running extraction is in (#354): its work writes it and the page reads it.

    ``now`` is one tuple that the worker replaces whole, so the main thread needs no lock.
    """

    now: tuple[str, int, int] | None = None

    def report(self, progress: ProgressReport | None, name: str, done: int, total: int) -> None:
        """Record the stage that starts, and count the stages done for the job's progress."""
        self.now = (name, done, total)
        if progress is not None:
            progress.report(done, total)


@dataclass
class _Running:
    """The preview or the extraction that the page shows as running."""

    text: str
    #: The stage of an extraction; ``None`` for a preview, which shows no stage.
    stage: _Stage | None
    #: Whether it waits for the stage in which a cancelled preview ends (#354).
    waiting: bool
    task: BackgroundTask | None = None


@dataclass
class _Inputs:
    """The inputs of one preview or extraction, kept to read its outcome."""

    movie: str
    source: str
    source_path: str | None
    profile: ExtractionProfile
    #: The open project that the movie goes into (#352), or ``None`` for a new project.
    into: Path | None = None
    #: The acceptor file of a movie pair, whose donor file is ``movie`` (#2761).
    acceptor: str | None = None
    #: The geometry steps, by the field of the request.
    steps: dict[str, str] = field(default_factory=dict)

    def request_values(self) -> dict[str, Any]:
        """Return the fields of the ``extract`` request that these inputs give."""
        return {
            "movie": self.movie,
            "acceptor_movie": self.acceptor,
            **self.steps,
            **_source_kwargs(self),
            **self.profile.extraction_values(),
        }

    def plan(self, *, into: str | None) -> str:
        """Return the [`plan_text`][] of these inputs."""
        return plan_text(
            self.movie,
            self.source,
            self.source_path,
            self.profile.extract_options(),
            into=into,
            acceptor=self.acceptor,
            steps=self.steps,
        )


def _has_steps(inputs: _Inputs) -> bool:
    """Return whether a run of ``inputs`` changes the frame or a channel by geometry steps.

    The default frame steps of a channel map file count, unless the movie has its own (#1435).
    """
    from tether.services import RequestRefused
    from tether.services.movie_import import read_channel_map

    if any(text != "none" for text in inputs.steps.values()):
        return True
    if inputs.source != "map-file" or "frame_steps" in inputs.steps:
        return False
    try:
        return bool(read_channel_map(str(inputs.source_path)).frame_steps)
    except RequestRefused:  # the preview gives the reason
        return False


def stage_text(name: str, done: int, total: int) -> str:
    """Return the line of an extraction in stage ``name``, after ``done`` of ``total`` (#354)."""
    return f"{STAGE_TEXTS[name]}… {done} of {total} stages done"


class ExtractionSection:
    """The page of the Prepare section: one movie, its options, a preview and a run.

    ``status`` shows one line in the window's status bar; ``open_project`` opens a
    ``.tether`` in the shell; ``window`` parents the file dialogs; ``folders`` is the
    [`DialogFolders`][tether.gui.preferences.DialogFolders] the save dialog of **Extract…**
    starts in (#1945), one that remembers nothing by default. ``panel_factory`` makes
    the movie viewer, a [`NapariMoviePanel`][tether.gui.movie_panel.NapariMoviePanel] by
    default; it is called on the first preview that has spots to show. With ``jobs``, a
    [`JobLog`][tether.gui.tasks.JobLog], each preview and extraction is a job of the
    session's **Jobs** panel (#1926): **Go to result** of a preview opens ``section``, the
    id of the section that shows this page, and of an extraction the new project. ``detail``
    is the shell's [`DetailLevel`][tether.gui.preferences.DetailLevel]: the options form
    shows its level and follows a change (#1946); without one it shows the Simple level.
    ``open_in_curate`` opens a ``.tether`` and shows it in Curate: **Open in Curate** calls
    it, else ``open_project`` (#1950). ``publish(label, work, done)`` runs a write into the
    open project (#352): it calls ``work(guard, cancel=token, progress=report)`` on the window's
    worker with the check of the session lock, then ``done(outcome)`` on the main thread, which
    returns the result line; it returns the task, or ``None`` after a status message when the
    write did not start. Without it the
    page makes new projects only. ``open_mapping`` opens the mapping
    page: with it, the dialog of an over-gate registration offers that page too (#917).
    ``import_movies`` returns the movies of the Import dock, each with the acceptor file of a
    pair or ``None``, for the [`queue`][] (#645).
    Create this on the main thread, after the ``QApplication``. The page is [`widget`][].
    """

    # The movie that **Use in extraction** gave with a frame time typed for it, and that
    # frame time (#1944); ``None`` when no frame time came with the movie.
    _given_frame_time: tuple[str, float] | None = None
    # The donor and the acceptor file of the pair that the Import dock gave, and the map file
    # that it gave, or ``None`` (#2761).
    _pair: tuple[str, str] | None = None
    _given_map: str | None = None
    # The mean intensity of the two halves of the preview on show (#1952), or ``None``.
    _half_means: tuple[float, float] | None = None

    def __init__(
        self,
        *,
        status: Callable[..., None],
        open_project: Callable[[Path], object] | None = None,
        window: Any = None,
        folders: DialogFolders | None = None,
        panel_factory: Callable[[], Any] | None = None,
        jobs: JobLog | None = None,
        section: str | None = None,
        detail: Any = None,
        open_in_curate: Callable[[Path], object] | None = None,
        publish: Callable[..., BackgroundTask | None] | None = None,
        open_mapping: Callable[[], object] | None = None,
        import_movies: Callable[[], Sequence[tuple[Path, Path | None]]] | None = None,
    ) -> None:
        from tether.gui.task_service import TaskService

        # The options form follows the detail level (#1946): the shell's DetailLevel, read
        # now and followed on its ``changed``; Simple, the default level, without one.
        self._expert = detail is not None and bool(detail.expert)
        self._status = status  # with a publish, it takes the level of a line too (#2650)
        self._open_project = open_project
        self._open_in_curate = open_in_curate
        # The open project as the window last gave it (#352): its path, whether this window
        # can write it, and why nothing can be added to it now.
        self._publish = publish
        self._publishing = False
        # The preview or extraction on show as running, or None, and what is set once the
        # work of the last cancelled preview has ended (#354).
        self._running: _Running | None = None
        self._preview_ended: threading.Event | None = None
        self._open_path: Path | None = None
        self._open_writable = False
        self._open_refusal: str | None = None
        # Why its file can take no movie at all, read when it opens: an analysis-only import.
        self._no_movie_reason: str | None = None
        self._destination_gate: Any = None
        self._open_mapping = open_mapping
        self._import_movies = import_movies
        # The dialog that waits for the answer on an over-gate registration (#351), or None.
        self._over_gate_dialog: OverGateDialog | None = None
        self._window = window
        self._folders = folders if folders is not None else DialogFolders()
        self._panel_factory = panel_factory or _napari_panel
        self._section = section
        self._tasks = TaskService(poll_ms=_POLL_MS, jobs=jobs)
        self._panel: Any = None
        self._reader: PreviewMovie | None = None
        self._preview: ExtractionPreview | None = None
        self._result: ExtractResult | PublishResult | None = None
        self._overlay_views: tuple[str, ...] = ()
        self._inputs: dict[str, Any] = {}
        # The geometry steps that the Import dock gave, by the field of the request (#2761).
        self._steps: dict[str, str] = {}
        self._build()
        self._detail = detail
        if detail is not None:
            detail.changed.connect(self.set_detail_level)

    # --- widgets ------------------------------------------------------------------

    def _build(self) -> None:
        from pyqtgraph.Qt import QtCore, QtWidgets

        from tether.gui import theme
        from tether.gui.task_service import TaskService

        # What the result panel and a click on the movie read (#1948): the lines shown, the
        # frame shape of the movie on show and the inputs of the preview on show.
        self._result_lines: list[tuple[str, str, str]] = []
        self._frame_shape: tuple[int, int] | None = None
        self._inputs_shown: _Inputs | None = None
        page = self._widget = QtWidgets.QWidget()
        page.setAccessibleName("Prepare section")
        # The content scrolls inside the page, so the page does not raise the minimum size
        # of the window: a small screen still shows the other sections whole.
        page_layout = QtWidgets.QVBoxLayout(page)
        page_layout.setContentsMargins(0, 0, 0, 0)
        page_scroll = self._page_scroll = QtWidgets.QScrollArea()
        page_scroll.setWidgetResizable(True)
        page_scroll.setFrameShape(QtWidgets.QFrame.Shape.NoFrame)
        page_layout.addWidget(page_scroll, 1)
        content = QtWidgets.QWidget()
        page_scroll.setWidget(content)
        outer = QtWidgets.QVBoxLayout(content)
        heading = QtWidgets.QLabel("Prepare")
        heading.setFont(theme.heading_font())
        intro = QtWidgets.QLabel(
            "Choose a movie and its options, preview each extraction stage, then extract the "
            "movie into the open project or a new one. To make a project from a folder of "
            "Deep-LASI files, choose Deep-LASI bundle… in the Import menu."
        )
        intro.setWordWrap(True)
        outer.addWidget(heading)
        outer.addWidget(intro)
        splitter = QtWidgets.QSplitter(QtCore.Qt.Orientation.Horizontal)
        outer.addWidget(splitter, 1)

        left = QtWidgets.QWidget()
        left_layout = QtWidgets.QVBoxLayout(left)
        movie_box = QtWidgets.QGroupBox("Movie")
        movie_form = _form_widgets().Form(movie_box)
        self._movie_field = QtWidgets.QLineEdit()
        self._movie_field.setAccessibleName("Movie file")
        movie_form.addRow("Movie", _with_button(self._movie_field, "Choose…", self._choose_movie))
        # One line under the chooser says what the movie is, or why it cannot be read (#1947).
        self._summary_label = QtWidgets.QLabel(_NO_MOVIE)
        self._summary_label.setWordWrap(True)
        self._summary_label.setAccessibleName("Movie summary")
        movie_form.addRow(self._summary_label)
        # The movie pair and the geometry steps of the Import dock, shown while there are any.
        self._geometry_label = QtWidgets.QLabel()
        self._geometry_label.setWordWrap(True)
        self._geometry_label.setTextFormat(QtCore.Qt.TextFormat.PlainText)
        self._geometry_label.setAccessibleName("Movie pair and geometry steps")
        self._geometry_button = QtWidgets.QPushButton("Remove the pair and the steps")
        self._geometry_button.clicked.connect(self.remove_geometry)
        movie_form.addRow(self._geometry_label)
        movie_form.addRow(self._geometry_button)
        self._movie_form = movie_form
        self._summary_tasks = TaskService(poll_ms=_POLL_MS)
        # Typing waits for the text to settle before the movie is read.
        self._summary_timer = QtCore.QTimer(page)
        self._summary_timer.setSingleShot(True)
        self._summary_timer.setInterval(_SUMMARY_WAIT_MS)
        self._summary_timer.timeout.connect(self.refresh_summary)
        self._movie_field.textChanged.connect(self._summary_timer.start)
        self._source_combo = QtWidgets.QComboBox()
        self._source_combo.setAccessibleName("Registration source")
        for source in REGISTRATION_SOURCES:
            self._source_combo.addItem(_SOURCE_LABELS[source], source)
        movie_form.addRow("Registration", self._source_combo)
        self._source_field = QtWidgets.QLineEdit()
        self._source_field.setAccessibleName("Registration file")
        movie_form.addRow("Map file", _with_button(self._source_field, "Choose…", self._choose_map))
        left_layout.addWidget(movie_box)
        left_layout.addWidget(self._build_project_box())

        left_layout.addWidget(self._build_options(), 1)
        self._build_feature_option(left_layout)
        splitter.addWidget(left)
        # Preview and Extract… sit in a bar under the scrolled content, so they stay in view
        # whatever the content holds and however far it is scrolled (#1947). The line that
        # says why an input is refused, or why a preview failed, is in the bar beside them.
        self._action_bar = QtWidgets.QFrame()
        self._action_bar.setAccessibleName("Extraction actions")
        self._action_bar.setFrameShape(QtWidgets.QFrame.Shape.StyledPanel)
        bar_layout = QtWidgets.QHBoxLayout(self._action_bar)
        self._preview_button = QtWidgets.QPushButton("&Preview")
        self._preview_button.clicked.connect(self.preview)
        self._extract_button = QtWidgets.QPushButton("&Extract…")
        self._extract_button.clicked.connect(self._extract_dialog)
        self._error_label = QtWidgets.QLabel()
        self._error_label.setWordWrap(True)
        self._error_label.setAccessibleName("Options error")
        # A running preview or extraction shows the busy mark and its Cancel here, beside the
        # buttons it disables (#1948, #354).
        from tether.gui.indicators import BusyIndicator

        self._preview_busy = BusyIndicator()
        # What Extract… will make, shown under the bar while its save dialog asks and the run
        # goes (#1950): a native dialog may not show its title, as on macOS.
        self._plan_label = QtWidgets.QLabel()
        self._plan_label.setWordWrap(True)
        self._plan_label.setTextFormat(QtCore.Qt.TextFormat.PlainText)
        self._plan_label.setAccessibleName("What Extract makes")
        bar_layout.addWidget(self._preview_button)
        bar_layout.addWidget(self._extract_button)
        bar_layout.addWidget(self._preview_busy)
        bar_layout.addWidget(self._error_label, 1)
        page_layout.addWidget(self._action_bar)
        # The stage of a running extraction, or what a run waits for (#354). A line of its own
        # that wraps, so it never widens the bar; its text is its accessible name.
        self._stage_label = QtWidgets.QLabel()
        self._stage_label.setWordWrap(True)
        self._stage_label.setHidden(True)
        page_layout.addWidget(self._stage_label)
        self._stage_timer = QtCore.QTimer(page)
        self._stage_timer.setInterval(_POLL_MS)
        self._stage_timer.timeout.connect(self._show_running)
        page_layout.addWidget(self._plan_label)

        right = _form_widgets().Column()
        right_layout = QtWidgets.QVBoxLayout(right)
        self._stage_table = QtWidgets.QTableWidget(0, 3)
        self._stage_table.setAccessibleName("Extraction stages")
        self._stage_table.setHorizontalHeaderLabels(["Stage", "Outcome", "Detail"])
        self._stage_table.horizontalHeader().setStretchLastSection(True)
        self._stage_table.verticalHeader().setVisible(False)
        self._stage_table.setEditTriggers(QtWidgets.QAbstractItemView.EditTrigger.NoEditTriggers)
        self._stage_table.setTabKeyNavigation(False)  # Tab leaves the table (#2634)
        # Every stage shows, with no scroll bar of the table's own: the table is as tall as
        # its rows (#1947), and a long detail is cut, whole in its tooltip.
        header = self._stage_table.horizontalHeader()
        for column in (0, 1):
            header.setSectionResizeMode(column, QtWidgets.QHeaderView.ResizeMode.ResizeToContents)
        for set_policy in (
            self._stage_table.setVerticalScrollBarPolicy,
            self._stage_table.setHorizontalScrollBarPolicy,
        ):
            set_policy(QtCore.Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        # The empty state of the table, until a preview runs (#1924). Preview itself stays at
        # the foot of the page, so it offers no second one.
        self._no_preview = EmptyState("No preview yet")
        right_layout.addWidget(self._no_preview.widget)
        right_layout.addWidget(self._stage_table)
        # What the preview found, each count with one line on what it means (#1948).
        self._result_box = QtWidgets.QGroupBox("Preview result")
        self._result_box.setAccessibleName("Preview result")
        self._result_form = _form_widgets().Form(self._result_box)
        self._result_form.setRowWrapPolicy(QtWidgets.QFormLayout.RowWrapPolicy.WrapLongRows)
        self._result_box.setHidden(True)
        right_layout.addWidget(self._result_box)
        self._over_gate_box = QtWidgets.QFrame()
        self._over_gate_box.setAccessibleName("Registration over the gate")
        self._over_gate_box.setFrameShape(QtWidgets.QFrame.Shape.StyledPanel)
        over_gate_layout = QtWidgets.QVBoxLayout(self._over_gate_box)
        self._over_gate_label = QtWidgets.QLabel()
        self._over_gate_label.setWordWrap(True)
        self._over_gate_label.setTextFormat(QtCore.Qt.TextFormat.PlainText)
        over_gate_layout.addWidget(self._over_gate_label)
        self._map_button = QtWidgets.QPushButton("Use a channel &map file")
        self._map_button.clicked.connect(self.use_map_file)
        over_gate_layout.addWidget(self._map_button, 0, QtCore.Qt.AlignmentFlag.AlignLeft)
        self._over_gate_box.setHidden(True)
        right_layout.addWidget(self._over_gate_box)
        self._spot_label = QtWidgets.QLabel()
        self._spot_label.setWordWrap(True)
        self._spot_label.setAccessibleName("Clicked spot")
        right_layout.addWidget(self._spot_label)
        self._residual_label = QtWidgets.QLabel()
        self._residual_label.setWordWrap(True)
        right_layout.addWidget(self._residual_label)
        # The result panel of an extraction (#1950): the molecules, the registration in
        # plain words, the donor-side check, the tags applied, and Open in Curate.
        self._extract_box = QtWidgets.QGroupBox("Extraction result")
        self._extract_box.setAccessibleName("Extraction result panel")
        extract_layout = QtWidgets.QVBoxLayout(self._extract_box)
        self._extract_box.setHidden(True)
        right_layout.addWidget(self._extract_box)
        self._result_label = QtWidgets.QLabel()
        self._result_label.setWordWrap(True)
        self._result_label.setAccessibleName("Extraction result")
        self._registration_label = QtWidgets.QLabel()
        self._registration_label.setWordWrap(True)
        self._registration_label.setAccessibleName("Registration result")
        self._donor_side_label = QtWidgets.QLabel()
        self._donor_side_label.setWordWrap(True)
        self._donor_side_label.setAccessibleName("Donor-side check")
        self._tags_label = QtWidgets.QLabel()
        self._tags_label.setWordWrap(True)
        self._tags_label.setTextFormat(QtCore.Qt.TextFormat.PlainText)
        self._tags_label.setAccessibleName("Tags applied")
        for label in (
            self._result_label,
            self._registration_label,
            self._donor_side_label,
            self._tags_label,
        ):
            extract_layout.addWidget(label)
        self._open_button = QtWidgets.QPushButton("Open in &Curate")
        # Shown only once an extraction has made a project: hidden, not disabled, since no
        # readiness stage is missing for it to name (#898).
        self._open_button.setHidden(True)
        self._open_button.clicked.connect(self.open_result)
        extract_layout.addWidget(self._open_button, 0, QtCore.Qt.AlignmentFlag.AlignLeft)
        self._view_combo = QtWidgets.QComboBox()
        self._view_combo.setAccessibleName("Overlay")
        self._view_combo.currentIndexChanged.connect(self._show_view)
        right_layout.addWidget(self._view_combo)
        # The chooser names the colours drawn, so a palette change renames its views.
        theme.subscribe(self._relabel_views)
        self._viewer_host = QtWidgets.QVBoxLayout()
        self._viewer_note = QtWidgets.QLabel("Run a preview to see the spots on the movie.")
        self._viewer_note.setWordWrap(True)
        self._viewer_host.addWidget(self._viewer_note)
        right_layout.addLayout(self._viewer_host, 1)
        # The Apertures and background view (#922) reviews the inputs of this page.
        from tether.gui.apertures import ApertureSection

        self._apertures = ApertureSection(
            status=self._status, inputs=self.review_inputs, window=self._window
        )
        # The Queue view (#645) extracts many movies with the options of this page.
        from tether.gui.extraction_queue import ExtractionQueue

        self._queue = ExtractionQueue(
            status=self._status,
            settings=self._queue_settings,
            destination=self._queue_destination,
            run=self._run_queue,
            import_movies=self._import_movies,
            open_project=self._opener(),
            folders=self._folders,
            window=self._window,
        )
        # The views on the right, chosen by exclusive buttons over a stack. A tab
        # widget would add tab-bar scroll buttons that are disabled with no requirement.
        views = QtWidgets.QWidget()
        views_layout = QtWidgets.QVBoxLayout(views)
        views_layout.setContentsMargins(0, 0, 0, 0)
        self._views = QtWidgets.QStackedWidget()
        self._views.setAccessibleName("Prepare views")
        self._view_buttons = QtWidgets.QButtonGroup(views)
        self._view_buttons.setExclusive(True)
        for index, (text, view) in enumerate(
            (
                ("&Stages", right),
                ("&Apertures and background", self._apertures.widget),
                ("&Queue", self._queue.widget),
            )
        ):
            button = QtWidgets.QPushButton(text)
            button.setCheckable(True)
            button.setChecked(index == 0)
            self._view_buttons.addButton(button, index)
            self._views.addWidget(view)
        self._view_buttons.idClicked.connect(self._views.setCurrentIndex)
        views_layout.addWidget(_form_widgets().Buttons(*self._view_buttons.buttons()))
        views_layout.addWidget(self._views, 1)
        splitter.addWidget(views)
        # The movie and the map file change by typing or by their file pickers, which set
        # the text: textChanged sees both (the review waits for typing to settle).
        for widget in (self._movie_field, self._source_field):
            widget.textChanged.connect(self._apertures.inputs_changed)
        for widget in self._fields.values():
            if hasattr(widget, "findData"):
                widget.currentIndexChanged.connect(self._apertures.inputs_changed)
            else:
                widget.editingFinished.connect(self._apertures.inputs_changed)
        self._source_combo.currentIndexChanged.connect(self._apertures.inputs_changed)
        self._movie_field.textChanged.connect(self._show_geometry)
        self._show_geometry()
        self._show_stages(None)

    def _build_project_box(self) -> Any:
        """Build the **Project** group: where the movie goes and what the project needs.

        The two choices of the destination (#352), then the condition name and the frame
        time (#1951).
        """
        from pyqtgraph.Qt import QtCore, QtWidgets

        box = QtWidgets.QGroupBox("Project")
        form = _form_widgets().Form(box)
        self._add_choice = QtWidgets.QRadioButton("Add to the open project")
        self._new_choice = QtWidgets.QRadioButton("New project")
        self._new_choice.setChecked(True)
        self._add_choice.toggled.connect(self._show_destination)
        self._destination_note = QtWidgets.QLabel()
        self._destination_note.setWordWrap(True)
        self._destination_note.setTextFormat(QtCore.Qt.TextFormat.PlainText)
        self._destination_note.setAccessibleName("Where the movie goes")
        for widget in (self._add_choice, self._new_choice, self._destination_note):
            form.addRow(widget)
        self._condition_combo = QtWidgets.QComboBox()
        self._condition_combo.setEditable(True)
        self._condition_combo.setInsertPolicy(QtWidgets.QComboBox.InsertPolicy.NoInsert)
        self._condition_combo.setAccessibleName("Condition name")
        self._condition_combo.lineEdit().setPlaceholderText(_CONDITION_PLACEHOLDER)
        form.addRow("Condition", self._condition_combo)
        self._frame_time_field = QtWidgets.QLineEdit()
        self._frame_time_field.setAccessibleName("Frame time (s)")
        self._frame_time_field.setPlaceholderText("seconds per frame, or empty")
        self._frame_time_field.textEdited.connect(self._frame_time_typed)
        form.addRow("Frame time (s)", self._frame_time_field)
        self._frame_time_origin = QtWidgets.QLabel()
        self._frame_time_origin.setWordWrap(True)
        self._frame_time_origin.setAccessibleName("Frame time origin")
        form.addRow(self._frame_time_origin)
        # The movie the Frame time field was filled for, and whether the user typed it.
        self._frame_time_movie: str | None = None
        self._frame_time_typed_by_user = False
        self._show_frame_time(None, None)
        self._sync_destination()
        return box

    def gate_destination(self, require: Callable[..., Any]) -> None:
        """Hand **Add to the open project** to the window's requirement gates (#898).

        ``require`` is [`TetherShell.require`][tether.gui.shell.TetherShell.require]: the
        choice needs an open project, then one that this window can write now.
        """
        from tether.gui.requirements import PROJECT_OPEN

        # The gate keeps the texts it finds as those of the enabled control.
        self._add_choice.setToolTip("")
        self._add_choice.setAccessibleDescription("")
        self._destination_gate = require(
            self._add_choice, PROJECT_OPEN, rule=self._destination_refusal
        )

    def _destination_refusal(self) -> str | None:
        """Why the open project takes no movie now, or ``None``."""
        if self._publish is None:
            return "Not available: this window adds no movie to a project."
        return None if self._open_refusal is None else f"Not available: {self._open_refusal}"

    def set_project(
        self, path: str | PathLike[str] | None, *, writable: bool, refusal: str | None = None
    ) -> None:
        """Take the project that is open in the window (#352).

        ``path`` is ``None`` with no project open. ``writable`` says whether this window can
        write it. ``refusal`` is why no movie can be added to it now: the read-only reason, or
        that a background task runs; ``None`` when one can. A project that opens writable
        chooses **Add to the open project**; without one, **New project** is chosen, and also
        with a project whose file can take no movie
        ([`no_movie_reason`][tether.services.extract.no_movie_reason]). A task that runs
        changes no choice.
        """
        from tether.services.extract import no_movie_reason

        path = None if path is None else Path(path)
        changed = (path, writable) != (self._open_path, self._open_writable)
        self._open_path, self._open_writable = path, writable
        if changed:
            # Read here only: a task that runs can be replacing the file.
            self._no_movie_reason = no_movie_reason(path) if path and writable else None
        self._open_refusal = refusal or self._no_movie_reason
        if changed:
            into = path is not None and writable and self._publish is not None
            into = into and self._no_movie_reason is None
            (self._add_choice if into else self._new_choice).setChecked(True)
        self._sync_destination()

    def _sync_destination(self) -> None:
        """Enable **Add to the open project** when it can act, and say where the movie goes."""
        if self._destination_gate is not None:
            self._destination_gate.recheck()
        else:
            from tether.gui.requirements import NO_PROJECT_TEXT

            reason = NO_PROJECT_TEXT if self._open_path is None else self._destination_refusal()
            self._add_choice.setEnabled(reason is None)
            self._add_choice.setToolTip(reason or "")
            self._add_choice.setAccessibleDescription(reason or "")
        self._show_destination()

    def _show_destination(self, *_args: object) -> None:
        """Say under the two choices where the movie goes, or why not into the open project."""
        name = None if self._open_path is None else self._open_path.name
        if self.adds_to_open_project:
            text = (
                f"The movie goes into {name}. If {name} holds it already, it gets a new trace "
                "generation, and the molecules that did not move keep their labels."
            )
        elif self._no_movie_reason is not None:
            text = self._no_movie_reason
        elif name is not None and not self._open_writable and self._open_refusal is not None:
            text = f"Not into {name}: {self._open_refusal}"
        else:
            text = ""
        self._destination_note.setText(text)
        self._destination_note.setHidden(not text)

    def _build_options(self) -> Any:
        """Build the options form: one group per [`OPTION_GROUPS`][], one row per option (#1946).

        Each row has the label of [`option_label`][] and the tooltip of
        [`option_tooltip`][], on the label and on the input. Over the groups sit **Reset to
        defaults** and, at the Simple level, the line on the options it hides.
        """
        from pyqtgraph.Qt import QtCore, QtWidgets

        options_box = QtWidgets.QGroupBox("Options")
        options_box.setAccessibleName("Extraction options")
        options_layout = QtWidgets.QVBoxLayout(options_box)
        top = QtWidgets.QHBoxLayout()
        self._reset_button = QtWidgets.QPushButton("Reset to defaults")
        self._reset_button.setToolTip("Set every option back to its default.")
        self._reset_button.clicked.connect(self.reset_options)
        top.addWidget(self._reset_button)
        top.addStretch(1)
        options_layout.addLayout(top)
        self._others_label = QtWidgets.QLabel()
        self._others_label.setWordWrap(True)
        self._others_label.setAccessibleName("Other options")
        options_layout.addWidget(self._others_label)
        self._fields: dict[str, Any] = {}
        self._labels: dict[str, Any] = {}
        self._defaults = preview_service.default_texts()
        self._group_boxes: dict[str, Any] = {}
        self._group_forms: dict[str, Any] = {}
        for group in OPTION_GROUPS:
            box = QtWidgets.QGroupBox(group)
            box.setAccessibleName(f"{group} options")
            self._group_boxes[group] = box
            form = self._group_forms[group] = _form_widgets().Form(box)
            # A long label (Expert adds the code name) puts its input under it, and a label
            # longer than the column wraps, so the input is never cut off at the side of a
            # narrow column.
            form.setRowWrapPolicy(QtWidgets.QFormLayout.RowWrapPolicy.WrapLongRows)
            options_layout.addWidget(box)
            if group == _CHANNELS:
                # Which options the layout leaves out, and why, under the Channels rows.
                self._unused_label = QtWidgets.QLabel()
                self._unused_label.setWordWrap(True)
                self._unused_label.setAccessibleName("Options not offered with this layout")
        for spec in preview_service.FORM_FIELDS:
            if spec.kind == "choice":
                widget = QtWidgets.QComboBox()
                if spec.optional:
                    widget.addItem("(none)", "")
                for choice in spec.choices:
                    widget.addItem(choice, choice)
                widget.setCurrentIndex(max(widget.findData(self._defaults[spec.name]), 0))
                widget.currentIndexChanged.connect(self._refresh_options)
            else:
                widget = _form_widgets().Field(self._defaults[spec.name])
                if spec.optional:
                    widget.setPlaceholderText("(none)")
                widget.textChanged.connect(self._refresh_options)
            widget.setAccessibleName(spec.name)
            label = _form_widgets().Label(option_label(spec.name))
            label.setBuddy(widget)
            self._group_forms[OPTION_TEXTS[spec.name].group].addRow(label, widget)
            self._fields[spec.name] = widget
            self._labels[spec.name] = label
        self._group_forms[_CHANNELS].addRow(self._unused_label)
        options_layout.addStretch(1)
        scroll = QtWidgets.QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setWidget(options_box)
        scroll.setHorizontalScrollBarPolicy(QtCore.Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self._refresh_options()
        return scroll

    # --- the detail level and the options form (#1946) ------------------------------

    @property
    def detail_level(self) -> str:
        """The detail level the options form shows: ``"simple"`` or ``"expert"`` (#1946)."""
        return "expert" if self._expert else "simple"

    def set_detail_level(self, level: str) -> None:
        """Show the basic options (``"simple"``) or every option with its code name (``"expert"``).

        Only what shows changes: every option keeps its value, so a preview and **Extract…**
        read the same profile at both levels. The shell calls this when its detail level
        changes. The movie viewer follows the same level: at Simple, napari's own menus, layer
        list and layer controls are hidden and the overlays cannot be edited
        ([`NapariMoviePanel.set_expert`][tether.gui.movie_panel.NapariMoviePanel.set_expert]).
        Raises `ValueError` for another value.
        """
        if level not in ("simple", "expert"):
            raise ValueError(f"the detail level must be 'simple' or 'expert', not {level!r}")
        self._expert = level == "expert"
        self._refresh_options()
        self._level_viewer()

    def reset_options(self) -> None:
        """Set every option back to its registered default, as **Reset to defaults** does.

        The defaults are those of the extraction profile, the defaults of the command line.
        The movie, the registration and the **Project** group are not options and stay.
        The Apertures and background view is told once, as an edit of an option tells it:
        a line edit set here emits no ``editingFinished``, so a review on show is redone.
        """
        for name, text in self._defaults.items():
            self.set_field(name, text)
        self._apertures.inputs_changed()
        self._status("Extraction options reset to their defaults")

    def changed_options(self) -> list[str]:
        """Return the options whose value differs from its default, in form order (#1946)."""
        texts = self.form_texts()
        return [name for name in self._fields if texts[name].strip() != self._defaults[name]]

    def shown_options(self) -> list[str]:
        """Return the options the form offers now, in form order (#1946).

        At Simple, the [`BASIC_OPTIONS`][]; at Expert, every option. Neither offers an
        option that the channel layout does not use ([`unused_options`][]).
        """
        layout = self.form_texts()["channel_layout"]
        unused = unused_options(layout, pair=self.acceptor_movie() is not None)
        return [
            name
            for name in self._fields
            if (self._expert or name in BASIC_OPTIONS) and name not in unused
        ]

    def option_texts(self, *, pair: bool | None = None) -> dict[str, str]:
        """Return the text of each option as a preview and **Extract…** read it (#1946).

        The text of each form row ([`form_texts`][]), except that an option the channel
        layout does not use reads as its default, so a value left in a row the form no
        longer offers cannot clash with the layout. ``pair`` says whether the options are for a
        movie pair, by default whether the page holds one (#2761).
        """
        texts = self.form_texts()
        pair = self.acceptor_movie() is not None if pair is None else pair
        for name in unused_options(texts["channel_layout"], pair=pair):
            texts[name] = self._defaults[name]
        return texts

    @property
    def option_labels(self) -> Mapping[str, Any]:
        """The label of each form row, by option name (#1946)."""
        return dict(self._labels)

    @property
    def others_label(self) -> Any:
        """The line on the options the Simple level hides, empty at Expert (#1946)."""
        return self._others_label

    @property
    def unused_label(self) -> Any:
        """The line that names the options the channel layout does not use, and why."""
        return self._unused_label

    @property
    def reset_button(self) -> Any:
        """**Reset to defaults** over the options (#1946)."""
        return self._reset_button

    def _refresh_options(self, *_args: object) -> None:
        """Show the rows of the level and layout, and mark each option that was changed."""
        shown = set(self.shown_options())
        changed = set(self.changed_options())
        for name, widget in self._fields.items():
            mark = name in changed
            self._labels[name].setText(option_label(name, expert=self._expert, changed=mark))
            tip = option_tooltip(name, self._defaults[name] if mark else None)
            self._labels[name].setToolTip(tip)
            widget.setToolTip(tip)
            group = OPTION_TEXTS[name].group
            self._group_forms[group].setRowVisible(widget, name in shown)
        for group, box in self._group_boxes.items():
            box.setHidden(not any(OPTION_TEXTS[name].group == group for name in shown))
        pair = self.acceptor_movie() is not None
        unused = unused_text(unused_options(self.form_texts()["channel_layout"], pair=pair))
        self._unused_label.setText(unused)
        self._group_forms[_CHANNELS].setRowVisible(self._unused_label, bool(unused))
        hidden_changed = [name for name in changed if name not in BASIC_OPTIONS]
        if self._expert:
            others = ""
        elif hidden_changed:
            n = len(hidden_changed)
            others = (
                f"{n} other option{'s' if n > 1 else ''} not at {'their' if n > 1 else 'its'} "
                "default. Choose Expert in Preferences to see every option."
            )
        else:
            others = OTHERS_AT_DEFAULTS
        self._others_label.setText(others)
        self._others_label.setHidden(not others)

    # --- the state a test reads ---------------------------------------------------

    @property
    def widget(self) -> Any:
        """The page: the ``QWidget`` the shell places in the Prepare section."""
        return self._widget

    @property
    def fields(self) -> Mapping[str, Any]:
        """The input widget of each form row, by field name."""
        return dict(self._fields)

    @property
    def apertures(self) -> Any:
        """The Apertures and background view (#922).

        An [`ApertureSection`][tether.gui.apertures.ApertureSection].
        """
        return self._apertures

    @property
    def view_names(self) -> list[str]:
        """The names of the views on the right of the page, in order (#922)."""
        return [button.text() for button in self._view_buttons.buttons()]

    @property
    def views(self) -> Any:
        """The ``QStackedWidget`` of the views: Stages, Apertures and background, and Queue."""
        return self._views

    @property
    def queue(self) -> ExtractionQueue:
        """The Queue view, which extracts many movies one after another (#645)."""
        return self._queue

    def show_view(self, index: int) -> None:
        """Show view ``index`` of [`view_names`][], as its button does."""
        self._view_buttons.button(index).setChecked(True)
        self._views.setCurrentIndex(index)

    @property
    def stage_table(self) -> Any:
        """The ``QTableWidget`` of the stages: stage, outcome, detail."""
        return self._stage_table

    @property
    def summary_label(self) -> Any:
        """The line under the movie chooser: what the movie is, or why it cannot be read."""
        return self._summary_label

    @property
    def action_bar(self) -> Any:
        """The bar under the scrolled content that holds **Preview** and **Extract…**."""
        return self._action_bar

    @property
    def features_box(self) -> Any:
        """**Compute the feature values after the extraction**, on by default (#1967)."""
        return self._features_box

    @property
    def summary_busy(self) -> bool:
        """Whether the movie of the chooser is being read for its summary line."""
        return self._summary_tasks.busy

    @property
    def error_label(self) -> Any:
        """The label beside the buttons that says why the options or the inputs are refused."""
        return self._error_label

    @property
    def result_label(self) -> Any:
        """The label with the summary of the last extraction."""
        return self._result_label

    @property
    def extract_box(self) -> Any:
        """The result panel of the last extraction (#1950); hidden before the first one."""
        return self._extract_box

    @property
    def registration_label(self) -> Any:
        """The label with the registration of the last extraction in plain words (#1950)."""
        return self._registration_label

    @property
    def tags_label(self) -> Any:
        """The label with the tags the last extraction applied, one line each (#1950)."""
        return self._tags_label

    @property
    def plan_label(self) -> Any:
        """The line under **Extract…** that says what it makes, while it asks and runs (#1950)."""
        return self._plan_label

    @property
    def open_button(self) -> Any:
        """**Open in Curate**: shown once an extraction has made a project (#1950)."""
        return self._open_button

    @property
    def add_choice(self) -> Any:
        """**Add to the open project** (a ``QRadioButton``, #352)."""
        return self._add_choice

    @property
    def new_choice(self) -> Any:
        """**New project** (a ``QRadioButton``)."""
        return self._new_choice

    @property
    def destination_note(self) -> Any:
        """The label under the two choices: where the movie goes (#352)."""
        return self._destination_note

    @property
    def adds_to_open_project(self) -> bool:
        """Whether **Extract…** puts the movie into the open project (#352)."""
        return self._open_path is not None and self._add_choice.isChecked()

    @property
    def condition_combo(self) -> Any:
        """The **Condition** name of the new project: an editable list of names (#1951)."""
        return self._condition_combo

    @property
    def frame_time_field(self) -> Any:
        """The **Frame time** of the new project, in seconds per frame (#1951)."""
        return self._frame_time_field

    @property
    def frame_time_origin(self) -> Any:
        """The line under **Frame time** that names where its value comes from (#1951)."""
        return self._frame_time_origin

    @property
    def donor_side_label(self) -> Any:
        """The label with the donor-side check of the last extraction."""
        return self._donor_side_label

    @property
    def overlay_views(self) -> tuple[str, ...]:
        """The names of the overlay views the movie viewer holds, in switcher order."""
        return self._overlay_views

    @property
    def panel(self) -> Any:
        """The movie viewer, or ``None`` before a preview had spots to show."""
        return self._panel

    @property
    def preview_button(self) -> Any:
        """The **Preview** button, disabled while a preview or an extraction runs (#1948)."""
        return self._preview_button

    @property
    def extract_button(self) -> Any:
        """The **Extract…** button, disabled while a preview or an extraction runs (#1948)."""
        return self._extract_button

    @property
    def preview_busy(self) -> Any:
        """The busy mark of a running preview or extraction, with its **Cancel** (#1948, #354).

        A ``BusyIndicator`` of [`tether.gui.indicators`][].
        """
        return self._preview_busy

    @property
    def stage_label(self) -> Any:
        """The line on the stage of a running extraction or what a run waits for, else hidden."""
        return self._stage_label

    @property
    def result_box(self) -> Any:
        """The **Preview result** panel, hidden until a preview shows a result (#1948)."""
        return self._result_box

    @property
    def result_lines(self) -> list[tuple[str, str, str]]:
        """The ``(label, count, explanation)`` lines the result panel shows (#1948)."""
        return list(self._result_lines)

    @property
    def half_lines(self) -> list[tuple[str, str, str]]:
        """The ``(label, mean, explanation)`` lines of the two halves of the preview (#1952)."""
        return [] if self._preview is None else half_lines(self._half_means)

    @property
    def over_gate_label(self) -> Any:
        """The text of an over-gate registration: what it means and the two choices (#1948)."""
        return self._over_gate_label

    @property
    def over_gate_box(self) -> Any:
        """The frame of the over-gate text and its **Use a channel map file**, else hidden."""
        return self._over_gate_box

    @property
    def spot_label(self) -> Any:
        """The line on the spot last clicked in the movie viewer (#1948)."""
        return self._spot_label

    @property
    def last_preview(self) -> ExtractionPreview | None:
        """The last preview, or ``None``."""
        return self._preview

    @property
    def last_result(self) -> ExtractResult | PublishResult | None:
        """The result of the last extraction that finished, ``None`` when it failed."""
        return self._result

    @property
    def busy(self) -> bool:
        """Whether a preview or an extraction runs, its outcome not yet applied.

        An extraction that waits for the answer on its over-gate registration counts (#351).
        """
        waits = self._over_gate_dialog is not None
        return self._tasks.busy or self._publishing or waits

    @property
    def over_gate_dialog(self) -> OverGateDialog | None:
        """The dialog that asks about an over-gate registration, ``None`` when none waits.

        An [`OverGateDialog`][tether.gui.registration_dialog.OverGateDialog] (#351).
        """
        return self._over_gate_dialog

    # --- inputs -------------------------------------------------------------------

    def set_movie(self, path: str | PathLike[str], *, frame_time: float | None = None) -> None:
        """Set the movie file, and read it for the summary line at once.

        ``frame_time`` is seconds per frame that the user typed for a movie whose file
        records none (#1944): **Extract…** of this movie records it in the new project, with
        origin ``user`` and not verified. It is kept only while the chooser holds ``path``.
        """
        self._given_frame_time = None if frame_time is None else (str(path), float(frame_time))
        self._movie_field.setText(str(path))
        self.refresh_summary()

    def use_movie(
        self,
        path: str | PathLike[str],
        geometry: GeometryChoice,
        frame_time: float | None = None,
        acceptor: str | PathLike[str] | None = None,
    ) -> None:
        """Take a movie of the Import dock with each choice applied to it (#2761).

        ``acceptor`` is the acceptor file of a movie pair; the pair holds while the chooser
        holds ``path``. The steps stay for the next movie, as the options do, until the dock
        gives others or [`remove_geometry`][] drops them. A channel map goes to **Registration**
        in place of the layout. Without one, **Registration** keeps what the user chose on this
        page, and a map that the dock gave before goes.
        """
        self._pair = None if acceptor is None else (str(path), str(acceptor))
        steps = {name: getattr(geometry, name) for name in _STEP_WORDS}
        self._steps = {name: text for name, text in steps.items() if text}
        self.set_movie(path, frame_time=frame_time)
        channel_map = geometry.channel_map
        if channel_map is not None:
            ((kind, file),) = channel_map.fields().items()
            self.set_registration("tmap" if kind == "tmap" else "map-file", file)
        elif self._given_map is not None and self._source_field.text() == self._given_map:
            self.set_registration("native")
        self._given_map = None if channel_map is None else str(channel_map.path)
        if acceptor is None:  # a pair leaves the rows of the channels as they are
            for name, text in geometry.layout.profile_texts().items():
                self.set_field(name, text if channel_map is None else "")
        self._show_geometry()
        self._apertures.inputs_changed()

    def acceptor_movie(self) -> str | None:
        """Return the acceptor file of the pair whose donor the chooser holds, or ``None``."""
        pair = self._pair
        return pair[1] if pair is not None and pair[0] == self._movie_field.text().strip() else None

    def remove_geometry(self) -> None:
        """Drop the movie pair and the geometry steps, as the button under the movie does."""
        self._pair, self._steps = None, {}
        self._show_geometry()
        self._apertures.inputs_changed()

    @property
    def geometry_label(self) -> Any:
        """The line that names the movie pair and the geometry steps; empty for none (#2761)."""
        return self._geometry_label

    def _show_geometry(self, *_args: object) -> None:
        """Name the movie pair and the geometry steps under the movie, and offer its options."""
        acceptor, steps = self.acceptor_movie(), steps_text(self._steps)
        lines = []
        if acceptor is not None:
            lines.append(
                "Movie pair: this movie is the donor file, and "
                f"{Path(acceptor).name} is the acceptor file."
            )
        if steps:
            lines.append(f"Geometry steps from the Import dock ({steps}).")
        self._geometry_label.setText("\n".join(lines))
        for row in (self._geometry_label, self._geometry_button):
            self._movie_form.setRowVisible(row, bool(lines))
        self._refresh_options()

    def show_movie_choice(self) -> None:
        """Scroll the page up, so the movie chooser and the project choice are in view (#665).

        On a page too low for both from the top, the page goes down to the project choice, and
        the movie chooser stays in view.
        """
        scroll = self._page_scroll
        scroll.widget().layout().activate()
        scroll.horizontalScrollBar().setValue(0)
        scroll.verticalScrollBar().setValue(0)
        scroll.ensureWidgetVisible(self._new_choice)
        scroll.ensureWidgetVisible(self._movie_field)

    def given_frame_time(self) -> float | None:
        """Return the frame time typed for the movie the chooser holds, or ``None`` (#1944)."""
        given = self._given_frame_time
        movie = self._movie_field.text().strip()
        return given[1] if given is not None and given[0] == movie else None

    def refresh_summary(self) -> None:
        """Read the movie of the chooser on a worker and show its summary line (#1947).

        The movie is opened once and no pixel is read. A movie that no reader opens shows
        the reader's refusal on the same line. A read for a movie the chooser no longer
        holds is not shown, and one that has not started is dropped (#2022).
        """
        self._summary_timer.stop()
        movie = self._movie_field.text().strip()
        last_read = self._summary_tasks.abandon()
        if last_read is not None:
            # The worker runs one read at a time. A read still in its queue is taken out, so
            # the new one waits at most for the read that runs, which this does not stop.
            last_read.future.cancel()
        if not movie:
            self._summary_label.setText(_NO_MOVIE)
            return
        self._summary_label.setText(f"Reading {Path(movie).name}…")
        self._summary_tasks.start(
            _describe_movie, movie, context=movie, on_finished=self._finish_summary
        )

    def _finish_summary(self, outcome: TaskOutcome) -> None:
        from tether.gui.tasks import TaskState

        if outcome.context != self._movie_field.text().strip():
            return  # the chooser holds another movie now; its own read follows
        if outcome.state is TaskState.DONE:
            self._summary_label.setText(movie_summary(outcome.value, self.given_frame_time()))
            self._show_frame_time(outcome.value.frame_time, outcome.context)
        else:
            self._summary_label.setText(f"Cannot read this movie: {outcome.error}")
            self._show_frame_time(None, outcome.context)

    def set_condition(self, name: str) -> None:
        """Type ``name`` as the **Condition** of the movie (#1951)."""
        self._condition_combo.setEditText(name)

    def _remember_condition(self, name: str | None) -> None:
        """Put a condition that an extraction used in the list of **Condition** (#1951)."""
        if name and self._condition_combo.findText(name) < 0:
            self._condition_combo.addItem(name)

    def set_frame_time(self, text: str) -> None:
        """Type ``text`` as the **Frame time**, as the user does; not once the file gives one."""
        if self._frame_time_field.isReadOnly():
            return
        self._frame_time_field.setText(text)
        self._frame_time_typed(text)

    def _show_frame_time(self, file_time: float | None, movie: str | None) -> None:
        """Fill **Frame time** for ``movie``: the file's, else the Import dock's, else empty.

        A frame time the file records is shown read-only, since extraction keeps it. One the
        user typed for the same movie is kept when its summary is read again.
        """
        field = self._frame_time_field
        if file_time is not None:
            field.setText(f"{file_time:g}")
            field.setReadOnly(True)
            self._frame_time_origin.setText(_FRAME_TIME_FROM_FILE)
            self._frame_time_movie = movie
            return
        field.setReadOnly(False)
        typed = self._frame_time_movie == movie and self._frame_time_typed_by_user
        if typed:
            return
        given = self.given_frame_time()
        self._frame_time_movie = movie
        self._frame_time_typed_by_user = False
        # repr, not :g: the field is read back into the request, so it keeps every digit.
        field.setText("" if given is None else repr(given))
        self._frame_time_origin.setText(
            _FRAME_TIME_NOT_GIVEN if given is None else _FRAME_TIME_FROM_DOCK
        )

    def _frame_time_typed(self, text: str) -> None:
        self._frame_time_typed_by_user = True
        self._frame_time_movie = self._movie_field.text().strip() or None
        self._frame_time_origin.setText(
            _FRAME_TIME_FROM_YOU if text.strip() else _FRAME_TIME_NOT_GIVEN
        )

    def _project_values(self) -> dict[str, Any] | None:
        """Read the **Project** group into request fields, or say why not (#1951)."""
        name = self._condition_combo.currentText().strip()
        if not name:
            self._error_label.setText("Not extracted: name the condition under Project first")
            return None
        try:
            return {"condition": name, "frame_time": self._frame_time_value()}
        except ValueError as exc:
            self._error_label.setText(f"Not extracted: {exc}")
            return None

    def _frame_time_value(self, *, typed_only: bool = False) -> float | None:
        """Return the frame time that the user gave, or ``None``; `ValueError` says why not.

        ``typed_only`` leaves out the one that the Import dock gave with its movie.
        """
        import math

        # The field counts only for the movie it was filled or typed for: one chosen since
        # then, its summary not yet read, takes the Import dock's value, else none.
        own = self._frame_time_movie == (self._movie_field.text().strip() or None)
        typed = own and self._frame_time_typed_by_user
        # A frame time typed in the Import dock counts before the movie's summary is read.
        frame_time = None if typed or typed_only else self.given_frame_time()
        text = self._frame_time_field.text().strip()
        counts = typed if typed_only else own
        if counts and text and not self._frame_time_field.isReadOnly():
            try:
                frame_time = float(text)
            except ValueError:
                frame_time = math.nan
            if not (math.isfinite(frame_time) and frame_time > 0.0):
                raise ValueError(
                    f"the frame time must be a number of seconds above zero, or empty, not {text!r}"
                )
        return frame_time

    def set_registration(self, source: str, path: str | PathLike[str] | None = None) -> None:
        """Set the registration source (one of [`REGISTRATION_SOURCES`][]) and its file."""
        if source not in REGISTRATION_SOURCES:
            raise ValueError(f"source must be one of {REGISTRATION_SOURCES}, got {source!r}")
        self._source_combo.setCurrentIndex(REGISTRATION_SOURCES.index(source))
        self._source_field.setText("" if path is None else str(path))

    def set_field(self, name: str, text: str) -> None:
        """Set the text of one form row (for a choice, the choice; ``""`` for none)."""
        widget = self._fields[name]
        if hasattr(widget, "findData"):
            index = widget.findData(text)
            if index < 0:  # a value the list does not offer; ExtractOptions refuses it
                widget.addItem(text, text)
                index = widget.count() - 1
            widget.setCurrentIndex(index)
        else:
            widget.setText(text)

    def form_texts(self) -> dict[str, str]:
        """Return the text of each form row."""
        return {
            name: widget.currentData() if hasattr(widget, "findData") else widget.text()
            for name, widget in self._fields.items()
        }

    def _read_inputs(self, movie: str | None = None, *, pair: bool = False) -> _Inputs | None:
        """Return the checked inputs, or ``None`` after showing why they are refused.

        ``movie`` stands for the movie of the form, for a run of other movies (#645), and
        ``pair`` then says that each of them is a movie pair.
        """
        from tether.services import RequestError

        acceptor = self.acceptor_movie() if movie is None else None
        pair = pair or acceptor is not None
        movie = self._movie_field.text().strip() if movie is None else movie
        source = self._source_combo.currentData()
        source_path = self._source_field.text().strip() or None
        try:
            if not movie:
                raise RequestError("choose a movie first")
            if source != "native" and source_path is None:
                raise RequestError(f"choose the {_SOURCE_LABELS[source]} first")
            if pair and source == "tmap":
                raise RequestError(_PAIR_NO_TMAP)
            profile = preview_service.profile_from_texts(self.option_texts(pair=pair))
        except RequestError as exc:
            self._error_label.setText(f"Not started: {exc}")
            return None
        self._error_label.setText("")
        source_path = source_path if source != "native" else None
        steps = dict(self._steps)
        return _Inputs(movie, source, source_path, profile, acceptor=acceptor, steps=steps)

    def _read_preview_inputs(self) -> _Inputs | None:
        """Return the inputs of a preview, or ``None`` after showing why they are refused."""
        inputs = self._read_inputs()
        if inputs is not None and (inputs.acceptor is not None or _has_steps(inputs)):
            self._error_label.setText(f"Not started: {_NO_PREVIEW}")
            return None
        return inputs

    def review_inputs(self) -> tuple[str, ExtractOptions, dict[str, str | None]] | None:
        """Return the movie, the options and the registration source of the form, or ``None``.

        The inputs of the Apertures and background view (#922), checked as a preview checks
        them: ``None`` after the label beside the buttons says why they are refused.
        """
        inputs = self._read_preview_inputs()
        if inputs is None:
            return None
        return inputs.movie, inputs.profile.extract_options(), _source_kwargs(inputs)

    # --- preview ------------------------------------------------------------------

    def preview(self) -> bool:
        """Start the stage preview of the movie; return whether it started."""
        if self._refuse_while_busy("Preview"):
            return False
        inputs = self._read_preview_inputs()
        if inputs is None:
            # Refused before it started: the last preview describes other inputs.
            self._clear_preview()
            return False
        options = inputs.profile.extract_options()
        kwargs = _source_kwargs(inputs)
        text = f"Previewing the extraction of {Path(inputs.movie).name}…"
        # The busy mark starts before the work is submitted, as the task service's does.
        running = self._start_running(text, self.cancel_preview, waits=self._preview_ending())
        running.task = task = self._tasks.start(
            _preview_task(preview_service.run_preview, inputs.movie, options, kwargs),
            context=inputs,
            label=f"Preview of {Path(inputs.movie).name}",
            on_finished=self._finish_preview,
            cancellable=True,
            # The Jobs panel's Cancel does what the page's own Cancel does (#1926).
            cancel=self.cancel_preview,
            go_to=self._section,
        )
        if task is None:  # pragma: no cover - the busy check above refuses first
            self._end_running()
        return task is not None

    def cancel_preview(self) -> bool:
        """Cancel the running preview, as its **Cancel** does; return whether one ran (#1948).

        The page is free at once: its buttons come back and nothing of the preview is shown.
        The service asks the task's token between the stages, so the work ends with the stage
        it is in and closes its movie (#2054); a preview or an extraction started meanwhile
        waits for that stage only on the page's one worker, and says so.
        """
        running = self._running
        if running is None or running.stage is not None or running.task is None:
            return False
        self._tasks.cancel()
        self._tasks.abandon()
        # The event and not the future is kept: a future holds its error, whose traceback
        # holds the frames of the movie.
        ended = self._preview_ended = threading.Event()
        running.task.future.add_done_callback(lambda _done: ended.set())
        self._end_running()
        self._clear_preview()
        self._status("Preview cancelled")
        return True

    def _preview_ending(self) -> bool:
        """Whether the page's one worker still ends the stage of a cancelled preview (#354)."""
        return self._preview_ended is not None and not self._preview_ended.is_set()

    def _start_running(
        self,
        text: str,
        cancel: Callable[[], object],
        *,
        stage: _Stage | None = None,
        waits: bool = False,
        says: bool = True,
    ) -> _Running:
        """Show the busy state of a run called ``text``; ``waits`` says that it waits first.

        With ``says`` off, no message says that the run started: the window's own line does.

        The caller gives the returned record the task once it is submitted. While the run
        waits for a cancelled preview, the page says that, and ``text`` only once it starts.
        """
        running = self._running = _Running(text, stage, waits)
        self._preview_button.setEnabled(False)
        self._extract_button.setEnabled(False)
        shown = _WAITING_FOR_PREVIEW if waits else text
        if says:
            self._status(shown)
        self._preview_busy.start(shown)
        self._preview_busy.offer_cancel(cancel)
        self._show_running()
        self._stage_timer.start()
        return running

    def _end_running(self) -> None:
        """End the busy state of `_start_running`."""
        self._running = None
        self._stage_timer.stop()
        self._stage_label.clear()
        self._stage_label.setHidden(True)
        self._preview_busy.stop()
        self._preview_button.setEnabled(True)
        self._extract_button.setEnabled(True)

    def _show_running(self) -> None:
        """Show where the run is: it waits, the stage it is in, or that it is being cancelled.

        A timer calls this while a run is on show. The **Cancel** of the status bar and of the
        **Jobs** panel reach the task too, so the page's own follows the task (#354).
        """
        running = self._running
        if running is None:
            return
        busy = self._preview_busy
        if running.waiting and not self._preview_ending():
            running.waiting = False
            self._status(running.text)
            # Not start(): it reads the reduced-motion setting, which forks a process on Linux
            # while the worker may have a project open (#1785).
            busy.label.setText(running.text)
            busy.mark.setAccessibleName(running.text)
            busy.cancel_button.setAccessibleName(f"Cancel {running.text}")
        cancelling = running.task is not None and running.task.cancel_requested
        if cancelling:
            busy.cancel_button.setEnabled(False)
            busy.cancel_button.setText("Cancelling…")
        line = ""
        if running.stage is not None:
            now = running.stage.now
            if cancelling:
                # The feature values come after the publish, and stop at once.
                late = now is not None and now[0] == "features"
                line = _CANCELLING_FEATURES if late else _CANCELLING
            elif not running.waiting:
                line = f"{STAGE_TEXTS['read']}…" if now is None else stage_text(*now)
        if self._stage_label.text() != line:
            self._stage_label.setText(line)
        self._stage_label.setHidden(not line)

    def _finish_preview(self, outcome: TaskOutcome) -> None:
        from tether.gui.tasks import TaskState

        self._end_running()
        if outcome.state is not TaskState.DONE:
            # The last preview's movie and residuals belong to other inputs: clear them.
            self._clear_preview()
            error = preview_service.window_error(outcome.error)
            self._error_label.setText(f"Preview failed: {error}")
            self._status(f"Preview failed: {error}")
            return
        reader, preview, self._half_means = outcome.value
        self._preview = preview
        self._show_stages(preview)
        self._show_result(preview)
        self._residual_label.setText(preview_service.residual_summary(preview))
        inputs: _Inputs = outcome.context
        self._inputs_shown = inputs
        self._show_overlays(reader, preview, inputs.profile.disk_radius)
        verdict = "completed" if preview.completed else f"stopped at {preview.stages[-1].name}"
        self._status(f"Preview of {Path(inputs.movie).name} {verdict}")

    def _clear_preview(self) -> None:
        """Clear the last preview's stages, residual line, movie and overlays."""
        self._preview = None
        self._show_stages(None)
        self._show_result(None)
        self._residual_label.setText("")
        self._clear_movie()

    def _show_result(self, preview: ExtractionPreview | None) -> None:
        """Fill the result panel and the over-gate text from ``preview``; clear for ``None``."""
        from pyqtgraph.Qt import QtWidgets

        form = self._result_form
        while form.rowCount():
            form.removeRow(0)
        lines = self._result_lines = [] if preview is None else preview_result_lines(preview)
        for label, count, explanation in lines:
            field = QtWidgets.QLabel(f"{count}. {explanation}")
            field.setWordWrap(True)
            form.addRow(f"{label}:", field)
        halves = [] if preview is None else half_lines(self._half_means)
        for label, mean, explanation in halves:
            field = QtWidgets.QLabel(f"{mean}. {explanation}")
            field.setWordWrap(True)
            form.addRow(f"{label}:", field)
        if halves:
            note = QtWidgets.QLabel(HALVES_NOTE)
            note.setWordWrap(True)
            form.addRow(note)
        self._keep_result_width()
        self._result_box.setHidden(not lines and not halves)
        over_gate = None if preview is None else over_gate_text(preview)
        self._over_gate_label.setText(over_gate or "")
        self._over_gate_box.setHidden(over_gate is None)
        self._spot_label.setText("")

    def _keep_result_width(self) -> None:
        """Let a text of **Preview result** go under its label where the column is narrow (#2318).

        Beside a long label it would be a word or two wide, and the group about twice as high.
        The smallest width of the group stays the one with every text beside its label.
        """
        form, box = self._result_form, self._result_box
        # Not the size hint of the form: it leaves out the rows added since the last event.
        labels = [form.itemAt(row, form.ItemRole.LabelRole) for row in range(form.rowCount())]
        names = [label.widget() for label in labels if label is not None]
        texts = [form.itemAt(row, form.ItemRole.FieldRole).widget() for row in range(len(names))]
        width = form.horizontalSpacing()
        for widgets in (names, texts):
            width += max((widget.minimumSizeHint().width() for widget in widgets), default=0)
        for margins in (form.contentsMargins(), box.contentsMargins()):
            width += margins.left() + margins.right()
        box.setMinimumWidth(width)
        for text in texts:
            text.setMinimumWidth(_TEXT_CHARS * text.fontMetrics().averageCharWidth())

    def use_map_file(self) -> None:
        """Choose a channel map file as the registration, as **Use a channel map file** does.

        The registration source becomes **Channel map file (.npz)** and **Map file** takes
        the focus; the user then chooses the file and previews again. Nothing else changes.
        """
        self._source_combo.setCurrentIndex(REGISTRATION_SOURCES.index("map-file"))
        self._source_field.setFocus()
        self._status("Choose the channel map file in Map file, then preview again")

    def show_spot(self, row: float, col: float) -> str:
        """Show the detected spot nearest ``(row, col)`` of the raw frame; return the line.

        The movie viewer calls this on a click (#1948). The line gives the channel of the
        spot, its position in the raw camera frame, and the value of its pixel in the frame
        the viewer shows. A click farther than ``disk_radius`` from every spot names none.
        """
        import numpy as np

        preview, shape, inputs = self._preview, self._frame_shape, self._inputs_shown
        if preview is None or shape is None or inputs is None or self._reader is None:
            return ""
        spots = preview_service.spot_views(preview, shape).get(preview_service.SPOTS)
        if spots is None:
            return ""
        radius = inputs.profile.disk_radius
        best: tuple[float, int, int] | None = None  # (distance, channel, spot)
        for channel, xy in enumerate(spots):
            if len(xy):
                distances = np.hypot(xy[:, 0] - col, xy[:, 1] - row)
                index = int(np.argmin(distances))
                if best is None or distances[index] < best[0]:
                    best = (float(distances[index]), channel, index)
        if best is None or best[0] > radius:
            text = f"No detected spot within {radius:g} px of the click."
        else:
            _distance, channel, index = best
            x, y = spots[channel][index]
            frame = max(int(getattr(self._panel, "current_frame", 0)), 0)
            r = min(max(round(float(y)), 0), shape[0] - 1)
            c = min(max(round(float(x)), 0), shape[1] - 1)
            value = float(self._reader.read_frames(frame, frame + 1)[0, r, c])
            text = (
                f"{('Donor', 'Acceptor')[channel]} spot at x {x:.1f} px, y {y:.1f} px of the "
                f"frame; intensity {value:g} in frame {frame + 1}."
            )
        self._spot_label.setText(text)
        return text

    def _show_stages(self, preview: ExtractionPreview | None) -> None:
        from pyqtgraph.Qt import QtWidgets

        rows = preview_service.stage_rows(preview)
        if preview is None:
            # Nothing ran: no stage waits on an earlier one, so none says so (#1947).
            rows = [(name, NOT_RUN_YET, "") for name, _outcome, _detail in rows]
            self._no_preview.show(NO_PREVIEW_TEXT)
        else:
            self._no_preview.hide()
        table = self._stage_table
        table.setRowCount(len(rows))
        for row, values in enumerate(rows):
            for column, text in enumerate(values):
                item = QtWidgets.QTableWidgetItem(text)
                item.setToolTip(text)
                table.setItem(row, column, item)
        # As tall as its header and its rows, so every stage shows with no scroll bar.
        table.resizeRowsToContents()
        height = table.horizontalHeader().sizeHint().height() + 2 * table.frameWidth()
        height += sum(table.rowHeight(row) for row in range(table.rowCount()))
        table.setFixedHeight(height)

    def _show_overlays(
        self, reader: PreviewMovie, preview: ExtractionPreview, radius: float
    ) -> None:
        """Show the preview's overlays on the movie, replacing the last preview's."""
        frame_shape = tuple(int(n) for n in reader.shape[-2:])
        views = preview_overlays(preview, frame_shape, aperture_radius=radius)  # type: ignore[arg-type]
        self._clear_movie()
        self._frame_shape = frame_shape  # type: ignore[assignment]
        if not views:
            reader.close()
            self._viewer_note.setText("No stage found spots to show.")
            return
        try:
            if self._panel is None:
                self._panel = self._panel_factory()
                self._level_viewer()
                self._viewer_host.addWidget(_viewer_area(self._panel.qt_window))
                # A click on the movie names the nearest detected spot (#1948).
                connect = getattr(self._panel, "connect_spot_click", None)
                if connect is not None:
                    connect(lambda rowcol: self.show_spot(*rowcol))
            for name, overlay in views.items():
                self._panel.add_movie(reader, overlay=overlay, name=name)
        except Exception as exc:  # noqa: BLE001 - a viewer that cannot show must not fail the page
            reader.close()
            self._viewer_note.setText(f"Movie viewer unavailable: {type(exc).__name__}: {exc}")
            return
        self._reader = reader
        self._overlay_views = tuple(views)
        self._viewer_note.setText("")
        from tether.gui import theme

        palette = theme.trace_palette()
        self._view_combo.blockSignals(True)
        self._view_combo.addItems([view_label(name, palette) for name in views])
        self._view_combo.blockSignals(False)

    def _show_view(self, index: int) -> None:
        if self._panel is not None and 0 <= index < len(self._overlay_views):
            self._panel.set_active_movie(index)

    def _level_viewer(self) -> None:
        """Put the movie viewer at the page's detail level (#1949), if it has one."""
        set_expert = getattr(self._panel, "set_expert", None)
        if set_expert is not None:
            set_expert(self._expert)

    def _relabel_views(self, active: Any) -> None:
        """Name in the **Overlay** chooser the colours of the palette now drawn (#1949)."""
        for index, name in enumerate(self._overlay_views):
            self._view_combo.setItemText(index, view_label(name, active.trace_palette))

    def _clear_movie(self) -> None:
        self._view_combo.blockSignals(True)
        self._view_combo.clear()
        self._view_combo.blockSignals(False)
        self._overlay_views = ()
        self._frame_shape = None
        if self._panel is not None:
            self._panel.clear_movies()
        if self._reader is not None:
            self._reader.close()
            self._reader = None

    # --- extraction ---------------------------------------------------------------

    def extract(self, output: str | PathLike[str]) -> bool:
        """Start extracting the movie into a new ``output`` project; return whether it started.

        The ``extract`` service command runs on a background worker, with its stage on show
        and **Cancel** ([`cancel_extraction`][], #354); an existing ``output`` is refused,
        never replaced. When it finishes, the result panel shows the summary, the
        registration, the donor-side check and the tags applied, and **Open in Curate**
        opens the project in Curate (#1950). A registration over its gate writes nothing and
        asks the user first (#351):
        [`over_gate_dialog`][tether.gui.extraction.ExtractionSection.over_gate_dialog].
        """
        from tether.services import ExtractRequest

        if self._refuse_while_busy("Extract"):
            return False
        inputs = self._read_inputs()
        if inputs is None:
            return False
        project = self._project_values()
        if project is None:
            return False
        request = ExtractRequest(
            output=str(output), refuse_over_gate=True, **inputs.request_values(), **project
        )
        return self._run_extraction(inputs, request)

    def add_to_project(self) -> bool:
        """Start extracting the movie into the open project; return whether it started (#352).

        [`publish_into_project`][tether.services.extract.publish_into_project] runs on the
        window's worker under its session lock, so it is refused while the project is
        read-only or a background task runs. When it finishes, the result panel shows the
        summary as [`extract`][] does, and the window shows the grown project.
        """
        from tether.services import ExtractRequest

        if self._refuse_while_busy("Extract"):
            return False
        into = self._open_path
        if into is None or self._publish is None or self._open_refusal is not None:
            why = self._open_refusal or "no project is open"
            self._status(f"Extract into the open project unavailable: {why}")
            return False
        inputs = self._read_inputs()
        if inputs is None:
            return False
        project = self._project_values()
        if project is None:
            return False
        inputs.into = into
        request = ExtractRequest(
            output=str(into), refuse_over_gate=True, **inputs.request_values(), **project
        )
        return self._run_extraction(inputs, request)

    def _run_extraction(self, inputs: _Inputs, request: ExtractRequest) -> bool:
        """Clear the result panel and start ``request``; return whether it started."""
        self._result = None
        self._open_button.setHidden(True)
        self._extract_box.setHidden(True)
        for label in (
            self._result_label,
            self._registration_label,
            self._donor_side_label,
            self._tags_label,
        ):
            label.setText("")
        if inputs.into is not None:
            return self._start_publish(inputs, request)
        from tether.services import run as run_service

        output = Path(request.output)
        opened = None if self._open_project is None else partial(self._open_project, output)
        stage = _Stage()
        running = self._start_running(
            f"Extracting {Path(inputs.movie).name}…",
            self.cancel_extraction,
            stage=stage,
            waits=self._preview_ending(),
        )
        running.task = task = self._tasks.start(
            _extract_work,
            run_service,
            request,
            stage,
            context=(inputs, request),
            label=f"Extraction of {Path(inputs.movie).name}",
            on_finished=self._finish_extract,
            cancellable=True,
            reports_progress=True,
            cancel=self.cancel_extraction,
            go_to=opened,
        )
        if task is None:  # pragma: no cover - the busy check refused before
            self._end_running()
        return task is not None

    def cancel_extraction(self) -> bool:
        """Ask the running extraction to stop, as its **Cancel** does; return whether one ran.

        The work asks its token between two stages, for the last time just before the project
        is written (#354). It then writes nothing and removes its temporary file. The page
        stays busy until the work has ended, so what it says then is what happened: a cancel
        that comes too late leaves the finished extraction, and only its feature values are
        not computed.
        """
        running = self._running
        if running is None or running.stage is None or running.task is None:
            return False
        if not running.task.cancel():
            return False
        self._show_running()
        return True

    def _start_publish(self, inputs: _Inputs, request: ExtractRequest) -> bool:
        """Start the write of ``request`` into the open project through the window (#352)."""
        from tether.services.extract import publish_into_project

        assert self._publish is not None  # noqa: S101 - add_to_project checked it
        if self._open_path != inputs.into:
            # The answer on an over-gate registration can come after a change of project.
            self._plan_label.setText("")
            self._status(f"Extraction not started: {Path(request.output).name} is not open now")
            return False
        stage = _Stage()
        compute_features = self._features_box.isChecked()
        work = partial(_publish_work, publish_into_project, request, compute_features, stage)
        started = self._write_through_window(
            f"Extracting {Path(inputs.movie).name}…",
            f"Extraction of {Path(inputs.movie).name}",
            stage,
            work,
            partial(self._finish_publish, inputs, request),
        )
        if not started:
            self._plan_label.setText("")
        return started

    def _finish_publish(
        self, inputs: _Inputs, request: ExtractRequest, outcome: TaskOutcome
    ) -> str:
        """Show the outcome of a write into the open project; return its result line (#352).

        A registration over its gate wrote nothing: it asks the user first, as a new project
        does (#351).
        """
        from tether.services.extract import OverGateRefused

        self._publishing = False
        self._end_running()
        assert inputs.into is not None  # noqa: S101 - set by add_to_project
        if isinstance(outcome.error, OverGateRefused):
            self._ask_over_gate(inputs, request, outcome.error)
            return waiting_text(inputs.movie)
        self._extract_box.setHidden(False)
        self._plan_label.setText("")
        from tether.gui.tasks import TaskState

        if outcome.state is not TaskState.DONE:
            if outcome.state is TaskState.CANCELLED:
                line = f"Extraction cancelled: {inputs.into.name} is as it was"
            else:
                error = preview_service.window_error(outcome.error)
                line = f"Extraction failed: {error} ({inputs.into.name} is as it was)"
            self._result_label.setText(line)
            self._status(line)
            return line
        result: PublishResult = outcome.value
        line = publish_text(Path(inputs.movie).name, result)
        self._show_extraction(result, inputs, line, publish_level(result))
        return line

    def _ask_over_gate(
        self, inputs: _Inputs, request: ExtractRequest, refused: OverGateRefused
    ) -> None:
        """Ask what to do with the movie, whose registration is over the gate (#351)."""
        self._status(waiting_text(inputs.movie))
        dialog = self._over_gate_dialog = OverGateDialog(
            refused,
            inputs.movie,
            on_choice=partial(self._answer_over_gate, inputs, request, refused),
            open_mapping=self._open_mapping,
            parent=self._window if self._window is not None else self._widget,
        )
        dialog.open()

    def _answer_over_gate(
        self,
        inputs: _Inputs,
        request: ExtractRequest,
        refused: OverGateRefused,
        choice: OverGateChoice,
        tmap: str | None,
    ) -> None:
        """Carry out the user's choice: run the changed request, or say why nothing ran."""
        self._over_gate_dialog = None
        answered = answered_request(request, choice, tmap)
        for_pair = choice is OverGateChoice.IMPORT_TMAP and inputs.acceptor is not None
        if answered is None or for_pair:
            self._plan_label.setText("")
            text = aborted_text(inputs.movie, refused)
            if for_pair:
                text = f"Not extracted: {_PAIR_NO_TMAP}"
            self._extract_box.setHidden(False)
            self._result_label.setText(text)
            self._status(text)
            return
        if choice is OverGateChoice.IMPORT_TMAP:
            profile = without_layout(inputs.profile)
            inputs = replace(inputs, source="tmap", source_path=answered.tmap, profile=profile)
            if self._movie_field.text().strip() == inputs.movie:
                # The page shows what the run applies, so a later preview does the same. A
                # movie chosen while the refused run went keeps its own settings.
                self.set_registration("tmap", answered.tmap)
                self.set_field("channel_layout", "")
            into = None if inputs.into is None else inputs.into.name
            self._plan_label.setText(inputs.plan(into=into))
        self._run_extraction(inputs, answered)

    def _finish_extract(self, outcome: TaskOutcome) -> None:
        from tether.gui.tasks import TaskState
        from tether.services.extract import OverGateRefused

        # A cancel that came after the project was written still stops its feature values.
        running = self._running
        cancelled = (
            running is not None and running.task is not None and running.task.cancel_requested
        )
        self._end_running()
        inputs, request = outcome.context
        if isinstance(outcome.error, OverGateRefused):
            self._ask_over_gate(inputs, request, outcome.error)
            return
        self._extract_box.setHidden(False)
        self._plan_label.setText("")  # the result panel now says what was made
        if outcome.state is not TaskState.DONE:
            self._result = None
            if outcome.state is TaskState.CANCELLED:
                line = "Extraction cancelled: nothing was written"
            else:
                line = f"Extraction failed: {preview_service.window_error(outcome.error)}"
            self._result_label.setText(line)
            self._status(line)
            return
        result: ExtractResult = outcome.value
        summary = result.summary
        assert summary is not None  # noqa: S101 - the page never asks for count_only
        text = (
            f"Extracted {summary.n_molecules} molecule(s) into {summary.output_path.name}. "
            f"{_project_note(summary)}"
        )
        self._show_extraction(result, inputs, text)
        self._after_extract(result, cancelled=cancelled)

    def _show_extraction(
        self,
        result: ExtractResult | PublishResult,
        inputs: _Inputs,
        text: str,
        line_level: Level | None = None,
    ) -> None:
        """Fill the result panel for ``result``, ``text`` its first line, and offer to open it.

        ``line_level`` is the level of the line in the window, or ``None`` to read it from ``text``.
        """
        self._result = result
        summary = result.summary
        assert summary is not None  # noqa: S101 - the page never asks for count_only
        self._remember_condition(summary.condition_name)
        self._result_label.setText(text)
        self._registration_label.setText(registration_text(summary))
        lines = tag_lines(summary.molecule_tags)
        self._tags_label.setText(
            "\n".join(("Tags applied to every molecule:", *lines)) if lines else _NO_TAGS
        )
        note = preview_service.donor_side_note(summary)
        if note is None:
            self._donor_side_label.setText("")
        else:
            level, sentence = note
            if level == "warning":
                map_file = Path(inputs.source_path).name if inputs.source == "map-file" else None
                remedy = swapped_remedy(
                    summary,
                    donor_side=inputs.profile.donor_side,
                    map_file=map_file,
                    acceptor_half=mapped_acceptor_half(summary),
                    added=inputs.into is not None,
                    pair=inputs.acceptor is not None,
                    channel_steps=bool(inputs.steps.keys() - {"frame_steps"}),
                )
                sentence = f"{sentence}; {remedy}"
            self._show_donor_side(f"{_donor_side_prefix(level, summary)}{sentence}.", summary)
        self._open_button.setHidden(self._opener() is None)
        if line_level is None:
            self._status(text)
        else:
            self._status(text, line_level)

    def _build_feature_option(self, layout: Any) -> None:
        """Add the check box that computes the feature values after an extraction (#1967)."""
        from pyqtgraph.Qt import QtWidgets

        box = self._features_box = QtWidgets.QCheckBox(
            "Compute the feature values after the extraction"
        )
        box.setChecked(True)
        box.setToolTip(
            "The ranker and Find similar traces read the feature values. Without them, "
            "Compute now in Curate and correct computes them later."
        )
        layout.addWidget(box)

    def _after_extract(self, result: ExtractResult, *, cancelled: bool = False) -> None:
        """Compute the new project's feature values when the option is on (#1967).

        The ``compute-feature-values`` command runs on the page's worker; **Open in Curate**
        waits for it, so the project opens with its values. A failure leaves the
        project as the extraction wrote it and says so on the result line. So does a
        ``cancelled`` extraction, whose cancel came after the project was written (#354).
        """
        from tether.services.feature_values import ComputeFeatureValuesRequest
        from tether.services.feature_values import run as compute

        if not self._features_box.isChecked() or result.summary is None:
            return
        text = self._result_label.text().rstrip(".")
        if cancelled:
            self._show_features(text, _features_missing("cancelled"))
            return
        request = ComputeFeatureValuesRequest(project=str(result.summary.output_path))
        self._open_button.setHidden(True)
        self._result_label.setText(f"{text}. Computing the feature values…")
        self._tasks.start(compute, request, context=text, on_finished=self._finish_features)

    def _finish_features(self, outcome: TaskOutcome) -> None:
        """Show how the feature values of the new project went, and offer to open it."""
        from tether.gui.tasks import TaskState

        if outcome.state is TaskState.DONE:
            note = f"Computed the feature values of {outcome.value.n_computed} molecule(s)"
        else:
            note = _features_missing(str(outcome.error))
        self._show_features(outcome.context, note)

    def _show_features(self, text: str, note: str) -> None:
        """Show ``note`` on the feature values after the result ``text``, and offer to open it."""
        line = f"{text}. {note}"
        self._result_label.setText(line)
        self._open_button.setHidden(self._opener() is None or self._result is None)
        self._status(line)

    def _show_donor_side(self, text: str, summary: ExtractionSummary) -> None:
        """Show the donor-side ``text``; a check that decides nothing adds the next check.

        A conclusive verdict shows ``text`` as before, as plain text (#1952).
        """
        from pyqtgraph.Qt import QtCore

        label = self._donor_side_label
        check = summary.donor_side_check
        if check is None or check.verdict not in INCONCLUSIVE_VERDICTS:
            label.setTextFormat(QtCore.Qt.TextFormat.PlainText)
            label.setText(text)
            return
        label.setTextFormat(QtCore.Qt.TextFormat.RichText)
        label.setOpenExternalLinks(True)
        label.setText(with_next_check(text))

    def open_result(self) -> object:
        """Open the project of the last extraction in Curate; return what the shell returns.

        **Open in Curate** calls this: ``open_in_curate`` when the page has one, which opens
        the project and shows the Curate section (#1950), else ``open_project``.
        """
        opener = self._opener()
        if self._result is None or self._result.summary is None or opener is None:
            return None
        return opener(self._result.summary.output_path)

    def _opener(self) -> Callable[[Path], object] | None:
        """Return what **Open in Curate** calls: ``open_in_curate``, else ``open_project``."""
        return self._open_in_curate or self._open_project

    def _extract_plan(self) -> str | None:
        """Return the one line of the save step, what **Extract…** makes, or ``None`` (#1950)."""
        inputs = self._read_inputs()
        if inputs is None:
            return None
        into = self._open_path.name if self.adds_to_open_project and self._open_path else None
        return inputs.plan(into=into)

    # --- the queue ------------------------------------------------------------------

    def _queue_settings(self, rows: Sequence[QueueRow]) -> dict[str, Any] | None:
        """Return the ``batch`` fields of the form, or ``None`` after saying why not (#645).

        The geometry steps are for each movie of the queue, as the options are. Where each of
        ``rows`` is a movie pair, the options of the channels are at their defaults (#2761).
        The condition and the frame time are those of each movie of the queue (#2644). Without
        a name in **Condition**, each movie keeps the condition of its file name. A frame time
        counts only if the user typed it on this page: the Import dock gives one for its own
        movie, and another movie of the queue can have another. The path of a map file or a
        ``.tmap`` is absolute, so that the kept queue finds it from any folder.
        """
        pairs = all(row.acceptor is not None for row in rows)
        mixed = not pairs and any(row.acceptor is not None for row in rows)
        inputs = self._read_inputs(str(rows[0].movie), pair=pairs)
        if inputs is None:
            why = self._error_label.text().removeprefix("Not started: ")
        elif inputs.source != "native" and inputs.profile.channel_layout is not None:
            why = (
                f"the {_SOURCE_LABELS[inputs.source]} sets where the two channels are. Set "
                f"{OPTION_TEXTS['channel_layout'].label} to (none)"
            )
        else:
            try:
                frame_time = self._frame_time_value(typed_only=True)
            except ValueError as exc:
                why = str(exc)
            else:
                maps = _source_kwargs(inputs).items()
                given = inputs.profile.extraction_values()
                if mixed and (given["channel_layout"], given["channel_layout_donor"]) in (
                    ("side-by-side", None),
                    ("side-by-side", "left"),
                ):
                    # The default split by its name: a pair takes no layout, and the movies of
                    # one file get the same halves without it.
                    given.update(channel_layout=None, channel_layout_donor=None)
                return {
                    **{
                        name: None if path is None else os.path.abspath(path) for name, path in maps
                    },
                    "condition": self._condition_combo.currentText().strip() or None,
                    "frame_time": frame_time,
                    **inputs.steps,
                    **given,
                }
        self._status(f"Extraction queue not started: {why}")
        return None

    def _queue_destination(self) -> Path | None:
        """Return the project for the movies of the queue: the open one, or one the user names.

        A project that exists is a valid answer: the queue adds its movies to it.
        """
        from pyqtgraph.Qt import QtWidgets

        if self.adds_to_open_project:
            return self._open_path
        path, _ = QtWidgets.QFileDialog.getSaveFileName(
            self._window,
            "Project for the movies of the queue",
            self._folders.suggest("project", "experiment.tether"),
            _TETHER_FILTER,
            options=QtWidgets.QFileDialog.Option.DontConfirmOverwrite,
        )
        if not path:
            return None
        if not path.lower().endswith(".tether"):
            path += ".tether"
        self._folders.remember("project", path)
        return Path(path)

    def _run_queue(
        self, request: BatchRequest, watch: QueueWatch, done: Callable[[TaskOutcome], str]
    ) -> bool:
        """Start a run of the queue; return whether it started (#645).

        One into the open project runs on the window's worker, under the session lock that
        the window holds: no second claim is taken. Any other project takes its own claim for
        each write, on the page's worker.
        """
        from tether.gui.extraction_queue import run_queue

        if self._refuse_while_busy("Extraction queue"):
            return False
        into = Path(str(request.into))
        opened = self._open_path
        is_open = opened is not None and os.path.realpath(opened) == os.path.realpath(into)
        if is_open and (self._publish is None or self._open_refusal is not None):
            why = self._open_refusal or "this window adds no movie to a project"
            self._status(f"Extraction queue not started: {why}")
            return False
        self._remember_condition(request.condition)
        stage = _Stage()
        watch.on_stage = partial(stage.report, None)
        number = len(request.movies) + len(request.pairs) // 2
        text = f"Extracting {number} movie(s)…"
        label = f"Extraction queue of {number} movie(s)"
        finish = partial(self._finish_queue, done)
        if is_open:
            return self._write_through_window(
                text, label, stage, partial(run_queue, request, watch), finish
            )
        opener = self._opener()
        running = self._start_running(
            text, self.cancel_extraction, stage=stage, waits=self._preview_ending()
        )
        running.task = self._tasks.start(
            run_queue,
            request,
            watch,
            label=label,
            on_finished=finish,
            cancellable=True,
            reports_progress=True,
            cancel=self.cancel_extraction,
            go_to=None if opener is None else partial(opener, into),
        )
        if running.task is None:  # pragma: no cover - the busy check refused before
            self._end_running()
        return running.task is not None

    def _write_through_window(
        self,
        text: str,
        label: str,
        stage: _Stage,
        work: Callable[..., Any],
        done: Callable[[TaskOutcome], str],
    ) -> bool:
        """Start ``work`` as a write into the open project; return whether it started.

        It runs on the window's worker, not on the page's: no cancelled preview keeps it
        waiting. The window names the write in the messages, or says why it refuses it (#2551).
        """
        assert self._publish is not None  # noqa: S101 - the caller checked it
        # Set first: the window reports the state of the project while the write starts.
        self._publishing = True
        running = self._start_running(text, self.cancel_extraction, stage=stage, says=False)
        try:
            running.task = self._publish(label, work, done)
        finally:
            self._publishing = running.task is not None
            if not self._publishing:
                self._end_running()
        return self._publishing

    def _finish_queue(self, done: Callable[[TaskOutcome], str], outcome: TaskOutcome) -> str:
        """Show the end of a run of the queue, and return its line."""
        self._publishing = False
        self._end_running()
        line = done(outcome)
        self._status(line)
        return line

    # --- lifecycle ----------------------------------------------------------------

    def _refuse_while_busy(self, feature: str) -> bool:
        if not self.busy:
            return False
        if self._over_gate_dialog is not None:
            self._status(f"{feature} unavailable: {WAITING_TEXT}")
            return True
        self._status(f"{feature} unavailable: wait for the running preview or extraction")
        return True

    def close(self) -> None:
        """Cancel a running task, stop the worker, and close the movie and the viewer.

        The last preview is cleared too: its stages hold views of the movie's frames, so
        keeping it would keep the movie's memory map or temporary copy (#1415).
        """
        from tether.gui import theme

        theme.unsubscribe(self._relabel_views)
        if self._detail is not None:
            # The shell's level outlives the page: it no longer reaches a closed form.
            self._detail.changed.disconnect(self.set_detail_level)
            self._detail = None
        if self._over_gate_dialog is not None:
            self._over_gate_dialog.dismiss()  # nothing was written, and nothing is
            self._over_gate_dialog = None
        # The work then stops after the stage it is in: a preview closes its movie, and an
        # extraction writes nothing and removes its temporary file (#354). One into the open
        # project runs on the window's worker, whose session lock waits for its end.
        if self._running is not None and self._running.task is not None:
            self._running.task.cancel()
        self._tasks.abandon()
        self._end_running()
        self._tasks.shutdown()
        self._summary_timer.stop()
        self._summary_tasks.abandon()
        self._summary_tasks.shutdown()
        self._apertures.close()
        self._queue.close()
        self._clear_preview()
        if self._panel is not None:
            self._panel.close()
            self._panel = None

    # --- dialogs ------------------------------------------------------------------

    def _choose_movie(self) -> None:  # pragma: no cover - interactive file dialog
        from pyqtgraph.Qt import QtWidgets

        path, _ = QtWidgets.QFileDialog.getOpenFileName(
            self._window, "Movie to extract", "", movie_filter()
        )
        if path:
            self.set_movie(path)

    def _choose_map(self) -> None:  # pragma: no cover - interactive file dialog
        from pyqtgraph.Qt import QtWidgets

        source = self._source_combo.currentData()
        if source == "native":
            self._status("A native fit needs no map file; choose a map file or .tmap first")
            return
        path, _ = QtWidgets.QFileDialog.getOpenFileName(
            self._window, _SOURCE_LABELS[source], "", _SOURCE_FILTERS[source]
        )
        if path:
            self._source_field.setText(path)

    def _extract_dialog(self) -> None:
        """**Extract…**: add the movie to the open project, or name the new one.

        With **Add to the open project** chosen the run starts at once (#352). Else the dialog
        names the new project, in the folder of ``folders`` (#1945).

        The line of [`plan_text`][] (the movie, the layout and the map) is the dialog's title
        and shows under **Extract…** while the dialog asks and the run goes, since a native
        dialog may not show its title. A cancelled dialog clears it.
        """
        from pyqtgraph.Qt import QtWidgets

        # The save step states in one line what it will make (#1950); refused inputs say
        # why beside the buttons and ask for no name.
        plan = self._extract_plan()
        if plan is None:
            return
        movie = self._movie_field.text().strip()
        name = Path(movie).with_suffix(".tether").name if movie else ""
        self._status(plan)
        self._plan_label.setText(plan)
        if self.adds_to_open_project:
            if not self.add_to_project():
                self._plan_label.setText("")
            return
        output, _ = QtWidgets.QFileDialog.getSaveFileName(
            self._window, plan, self._folders.suggest("project", name), _TETHER_FILTER
        )
        if not output:
            self._plan_label.setText("")
            self._status("Extract cancelled")
            return
        if not output.lower().endswith(".tether"):
            output += ".tether"
        self._folders.remember("project", output)
        self.extract(output)


def _source_kwargs(inputs: _Inputs) -> dict[str, str | None]:
    """Return the ``tmap`` and ``map_path`` arguments of the source of ``inputs``."""
    return {
        "tmap": inputs.source_path if inputs.source == "tmap" else None,
        "map_path": inputs.source_path if inputs.source == "map-file" else None,
    }


def _donor_side_prefix(level: str, summary: ExtractionSummary) -> str:
    """Return the lead of the donor-side line: a warning, an inconclusive check or a note."""
    if level == "warning":
        return "Warning: "
    check = summary.donor_side_check
    if check is not None and check.verdict in INCONCLUSIVE_VERDICTS:
        return "Donor side, inconclusive: "
    return "Donor side: "


def mapped_acceptor_half(summary: ExtractionSummary) -> str | None:
    """Return the half of the frame that a run with a map read the acceptor from (#2650).

    ``"left"``, ``"right"``, ``"top"`` or ``"bottom"``, from the spots that the project of
    ``summary`` holds for its movie, in the camera frame: a map's own crops can be read after a
    turn or a flip. ``None`` for a native fit, whose options name the half, and when the spots
    do not tell: they or the movie file cannot be read, or the middle of the frame, where a
    native fit cuts it, does not part the two channels.
    """
    if summary.registration_source == "native":
        return None
    from tether.services.base import RequestRefused
    from tether.services.movie_import import describe_movie
    from tether.services.movies import read_project_movies

    try:
        movies = read_project_movies(summary.output_path).movies
        movie = next((m for m in movies if m.movie_id == summary.movie_id), None)
        if movie is None or not movie.available or not len(movie.donor_xy):
            return None
        height, width = describe_movie(movie.path).frame_shape  # opens the file, reads no pixel
    except (OSError, KeyError, ValueError, RequestRefused):
        return None
    donor, acceptor = movie.donor_xy, movie.acceptor_xy
    # The channels are apart along the axis on which the acceptor lies farthest from its donor.
    apart = abs((acceptor - donor).mean(axis=0))
    axis, size, names = (
        (0, width, ("left", "right")) if apart[0] > apart[1] else (1, height, ("top", "bottom"))
    )
    # A native fit cuts an even number of pixels in two; pixel centres count from 0.
    middle = size // 2 - 0.5
    if acceptor[:, axis].max() < middle < donor[:, axis].min():
        return names[0]
    if donor[:, axis].max() < middle < acceptor[:, axis].min():
        return names[1]
    return None


def swapped_remedy(
    summary: ExtractionSummary,
    *,
    donor_side: str,
    map_file: str | None = None,
    acceptor_half: str | None = None,
    added: bool = False,
    pair: bool = False,
    channel_steps: bool = False,
) -> str:
    """Return how to correct swapped halves, in the names of the page's controls (#2503).

    ``tether extract`` prints the same remedies with its own options
    ([`describe`][tether.imaging.side_check.DonorSideCheck.describe]). ``donor_side`` is the
    **Donor half** of the run and ``map_file`` the name of its channel map file.
    ``acceptor_half`` is where a run with a map read the acceptor
    ([`mapped_acceptor_half`][]), which is the donor half of a native fit; without it, the text
    says where to see it (#2650). ``added`` says that the movie is in the open project:
    **Curation → The halves are swapped…** then corrects it with its labels kept (#1953), and
    the controls are for the next movie. A movie ``pair`` exchanges its two files, and a movie
    with ``channel_steps`` its halves with the steps of each, both in the Import dock (#2761).
    """
    layout = summary.channel_layout
    if pair or (channel_steps and summary.registration_source == "native"):
        change = (
            f"in the Import dock, select this {'pair' if pair else 'movie'}, click Swap donor "
            "and acceptor, check the frame view, and click Apply and Use in extraction"
        )
        if pair:
            return f"{change}. Then extract the pair again"
    elif summary.registration_source != "native":
        wrong = "check the channel order of the .tmap"
        if map_file is not None:
            # A new fit alone leaves the old file in Map file. The Import dock has controls of
            # the same two names, so the window is named first. That window opens with no bead
            # file when the map was made in an earlier session (#2650).
            wrong = (
                f"check the channel order of the channel map {map_file}. If it is wrong, choose "
                f"{MAKE_MAP_MENU}; in that window, first choose the bead file with Choose… if "
                "Bead file shows None chosen, then set Channels to the other order, fit again "
                "and click Use in extraction"
            )
        half = OPTION_TEXTS["donor_side"].label
        if acceptor_half in ("left", "right"):
            native = f"set {half} to {acceptor_half}"
        elif acceptor_half is not None:  # Donor half is for two halves side by side
            native = (
                f"set {OPTION_TEXTS['channel_layout'].label} to top-bottom and "
                f"{OPTION_TEXTS['channel_layout_donor'].label} to {acceptor_half}"
            )
        else:
            native = (
                f"set {half} to the half where the Movie panel of Curate shows the acceptor "
                "spots of this movie. If that half has donor spots too, set "
                f"{OPTION_TEXTS['channel_layout'].label} to top-bottom or rectangles instead"
            )
        change = f"{wrong}. Or choose {_SOURCE_LABELS['native']} in Registration and {native}"
    elif layout is None:
        other = "right" if donor_side == "left" else "left"
        change = f"set {OPTION_TEXTS['donor_side'].label} to {other}"
    elif layout.donor_rect is not None and layout.acceptor_rect is not None:
        donor, acceptor = (
            ", ".join(str(v) for v in rect) for rect in (layout.acceptor_rect, layout.donor_rect)
        )
        change = (
            f"exchange the two rectangles: set {OPTION_TEXTS['channel_layout_donor_rect'].label} "
            f"to {donor} and {OPTION_TEXTS['channel_layout_acceptor_rect'].label} to {acceptor}"
        )
    else:
        change = f"set {OPTION_TEXTS['channel_layout_donor'].label} to {layout.acceptor}"
    if added:
        return (
            f"in Curate, select a molecule of this movie and choose {SWAPPED_HALVES_MENU} to "
            f"exchange them. Before the next movie, {change}"
        )
    return f"{change}. Then extract this movie again"


def _project_note(summary: ExtractionSummary) -> str:
    """Return the sentence of the result line on the condition and the frame time (#1951).

    The frame time is named with its origin; without one, the sentence says what is not
    available until a frame time is given. That is a normal result, and the window holds a line
    as a warning when "not" comes before its first ": " (`tether.gui.messages.classify`), so
    the sentence has no ": " (#2503). A reason after it, such as that of feature values that
    were not computed, then still counts.
    """
    if summary.frame_time_origin == "file":
        time = f"frame time {summary.frame_time:g} s, from the file"
    elif summary.frame_time_origin == "user":
        time = f"frame time {summary.frame_time:g} s, from you, not verified"
    else:
        time = (
            "frame time not given, so the time axis is in frames and rates in s⁻¹ are not "
            "available until one is given in the Import dock's Open project group"
        )
    name = summary.condition_name or summary.condition_id
    return time[0].upper() + time[1:] if name is None else f"Condition {name}; {time}"


def publish_text(movie: str, result: PublishResult) -> str:
    """Return the result line of a write of ``movie`` into the open project (#352).

    A new movie gives its molecules, its condition and its frame time. A movie that the
    project held gives the counts of its reconciliation (#923), and says that its condition
    and frame time are the ones it had. A last sentence says how the feature values went.
    """
    summary = result.summary
    project = summary.output_path.name
    if result.appended:
        text = (
            f"Added {movie} to {project}: {summary.n_molecules} molecule(s). "
            f"{_project_note(summary)}"
        )
    else:
        text = f"Extracted {movie} again in {project}"
        if result.reconciliation is not None:
            counts = result.reconciliation.counts
            text += (
                f": {counts.carried} molecule(s) carried with their labels, {counts.new} new, "
                f"{counts.lost} lost"
            )
        text += ". Its condition and frame time are kept"
    if result.n_feature_values is not None:
        return f"{text}. Computed the feature values of {result.n_feature_values} molecule(s)"
    if result.feature_error:
        return f"{text}. {_features_missing(result.feature_error)}"
    return text


def publish_level(result: PublishResult) -> Level:
    """Return the level of the line of [`publish_text`][] in the window (#2650).

    Feature values that were not computed are a warning, which the window holds. It is not read
    from the text, whose start only says that the movie is in the project and names files. A
    write that computes no feature values may return a result with no ``feature_error``.
    """
    return Level.WARNING if getattr(result, "feature_error", "") else Level.INFO


def _features_missing(why: str) -> str:
    """Return the sentence on feature values that an extraction did not compute."""
    return f"Feature values not computed: {why}. Compute now in Curate and correct computes them"


def _extract_work(
    run: Callable[..., ExtractResult],
    request: ExtractRequest,
    stage: _Stage,
    *,
    cancel: CancelToken,
    progress: ProgressReport,
) -> ExtractResult:
    """Run ``request`` into a new project, its stages told to ``stage`` (worker thread, #354)."""
    return run(request, cancel=cancel, on_stage=partial(stage.report, progress))


def _publish_work(
    publish: Callable[..., PublishResult],
    request: ExtractRequest,
    compute_features: bool,
    stage: _Stage,
    guard: Callable[[], None],
    *,
    cancel: CancelToken,
    progress: ProgressReport,
) -> PublishResult:
    """Run one write into the open project under ``guard`` (worker thread, #352)."""
    return publish(
        request,
        publish_guard=guard,
        compute_features=compute_features,
        cancel=cancel,
        on_stage=partial(stage.report, progress),
    )


#: The title of the question on a movie whose two halves were exchanged, and what a refusal of
#: its menu entry calls it (#1953).
SWAPPED_HALVES = "The halves are swapped"
#: That entry, as a text of the page names it (#2503).
SWAPPED_HALVES_MENU = f"Curation → {SWAPPED_HALVES}…"
#: What that question says under its first line: what is made, what is kept, what is stale.
SWAPPED_HALVES_QUESTION = (
    "The half that is the acceptor now becomes the donor, and the donor half becomes the "
    "acceptor. All other settings are the ones that the project records for this movie.\n\n"
    "These become stale: each idealization that has a molecule of this movie, and the "
    "corrections of this movie. Do them again after this step.\n\n"
    "The labels, categories and analysis windows go with their molecules, marked as carried, "
    "and wait for you to confirm them. The extraction that you have now stays in the project."
)
#: What a refusal and the running task call the action.
_SWAPPED_HALVES_FEATURE = "Extraction with the halves exchanged"


def swapped_halves_question(parent: Any, movie_name: str) -> tuple[Any, Any]:
    """Return the question box of [`correct_swapped_halves`][], and its button that goes on.

    The box names the movie and what becomes stale. **Cancel** is the default (#1953).
    """
    from pyqtgraph.Qt import QtCore, QtWidgets

    box = QtWidgets.QMessageBox(parent)
    box.setWindowTitle(SWAPPED_HALVES)
    box.setIcon(QtWidgets.QMessageBox.Icon.Question)
    box.setTextFormat(QtCore.Qt.TextFormat.PlainText)  # a file name can hold any character
    box.setText(f"Extract {movie_name} again with its two halves exchanged?")
    box.setInformativeText(SWAPPED_HALVES_QUESTION)
    again = box.addButton("Extract again", QtWidgets.QMessageBox.ButtonRole.AcceptRole)
    cancel = box.addButton(QtWidgets.QMessageBox.StandardButton.Cancel)
    box.setDefaultButton(cancel)
    box.setEscapeButton(cancel)
    return box, again


def _ask_swapped_halves(parent: Any, movie_name: str) -> bool:  # pragma: no cover - modal
    """Show the question and return whether the user goes on."""
    box, again = swapped_halves_question(parent, movie_name)
    box.exec()
    return box.clickedButton() is again


def correct_swapped_halves(
    project: Path,
    movie: ProjectMovie,
    *,
    publish: Callable[..., BackgroundTask | None],
    status: Callable[[str], None],
    parent: Any = None,
    ask: Callable[[Any, str], bool] | None = None,
) -> bool:
    """Extract ``movie`` of the open ``project`` again with its halves exchanged (#1953).

    ``publish`` is the window's write into the open project
    ([`publish_extraction`][tether.gui.shell.TetherShell.publish_extraction]): it refuses a
    read-only project and a project on which a task runs, offers **Cancel**, shows the new
    generation and opens its reconciliation. A movie whose file is missing, a movie pair and a
    movie with no recorded settings are refused here, before the question, with the reason in
    ``status``. ``ask`` stands in for the question. Returns whether the extraction started.
    """
    from tether.services.reextract import exchange_halves, exchange_refusal

    refusal = exchange_refusal(project, movie)
    if refusal:
        hint = ""
        if refusal == "file missing" and movie.unavailable is None:
            # Locate movie… offers the movies that were gone when the project was opened.
            hint = ". If it moved, open the project again, then choose Locate movie…"
        elif refusal == "file missing":
            hint = ". If it moved, choose Locate movie…"
        status(f"{_SWAPPED_HALVES_FEATURE} unavailable: {movie.name}: {refusal}{hint}")
        return False
    if not (ask or _ask_swapped_halves)(parent, movie.name):
        return False

    def work(
        guard: Callable[[], None], *, cancel: CancelToken, progress: ProgressReport
    ) -> PublishResult:
        return exchange_halves(
            project,
            movie.movie_id,
            movie.path,
            publish_guard=guard,
            cancel=cancel,
            on_stage=lambda _name, done, total: progress.report(done, total),
        )

    task = publish(
        f"{_SWAPPED_HALVES_FEATURE} of {movie.name}",
        work,
        partial(_swapped_halves_line, project, movie, status),
    )
    return task is not None


def _swapped_halves_line(
    project: Path, movie: ProjectMovie, status: Callable[[str], None], outcome: TaskOutcome
) -> str:
    """Return the result line of [`correct_swapped_halves`][]; show it when nothing was made."""
    from tether.gui.tasks import TaskState

    if outcome.state is TaskState.DONE:
        return f"Halves exchanged. {publish_text(movie.name, outcome.value)}"
    if outcome.state is TaskState.CANCELLED:
        line = f"{_SWAPPED_HALVES_FEATURE} cancelled: {project.name} is as it was"
    else:
        error = preview_service.window_error(outcome.error)
        line = f"{_SWAPPED_HALVES_FEATURE} failed: {error} ({project.name} is as it was)"
    status(line)
    return line


def _describe_movie(movie: str) -> MovieDescription:
    """Describe the movie at ``movie`` for the summary line (worker thread)."""
    from tether.services.movie_import import describe_movie

    return describe_movie(movie)


def _preview_task(
    fn: Callable[..., Any], movie: str, options: ExtractOptions, kwargs: dict[str, Any]
) -> Callable[..., Any]:
    """Return the preview work as one cancellable call, for the background worker.

    ``fn`` gets the task's token as ``cancel`` and stops between two stages on a cancel
    (#2054). A cancel that comes after its last check closes the movie here, so a page that
    no longer waits for the preview keeps no movie open (#1948).
    """
    from tether.gui.tasks import TaskCancelled

    def work(*, cancel: CancelToken | None = None) -> Any:
        reader, preview = fn(movie, options, cancel=cancel, **kwargs)
        if cancel is not None and cancel.cancelled:
            reader.close()
            raise TaskCancelled
        # The two means read every previewed frame, so they are taken here (#1952).
        return reader, preview, half_means(preview)

    return work


def _napari_panel() -> Any:
    from tether.gui.movie_panel import NapariMoviePanel

    return NapariMoviePanel(title="Tether — extraction preview", show=False)


@cache
def _form_widgets() -> Any:
    """Return the widgets that show the texts and fields of the page whole.

    ``Form``, ``Label`` and ``Field`` are for the left column (#2479); ``Column`` is the right
    one, whose **Preview result** is a ``Form`` too (#2318). ``Buttons`` is a row of buttons
    that takes a second line rather than make the page wider (#645).
    """
    from pyqtgraph.Qt import QtCore, QtWidgets

    class Label(QtWidgets.QLabel):
        """A row label that is one line where the form has room for it, and wraps where not."""

        def __init__(self, text: str) -> None:
            super().__init__(text)
            self.setWordWrap(True)
            self.room = self.maximumWidth()

        def sizeHint(self) -> QtCore.QSize:  # noqa: N802 - the Qt name
            line = self.fontMetrics().horizontalAdvance(self.text()) + 2
            width = min(line, self.room)
            return QtCore.QSize(width, self.heightForWidth(width))

    class Field(QtWidgets.QLineEdit):
        """A text field with room for its first text, its placeholder and a short number.

        ``QFormLayout`` puts a field under its label only when the smallest width of the field
        does not fit beside it, and Qt's own smallest width is about one character.
        """

        def __init__(self, text: str) -> None:
            super().__init__(text)
            self._first = text

        def minimumSizeHint(self) -> QtCore.QSize:  # noqa: N802 - the Qt name
            least = super().minimumSizeHint()
            metrics = self.fontMetrics()
            texts = (self._first, self.placeholderText(), "0.98")
            # One more character for the margins and the cursor that Qt keeps in the field.
            text = max(map(metrics.horizontalAdvance, texts)) + metrics.horizontalAdvance("0")
            option = QtWidgets.QStyleOptionFrame()
            self.initStyleOption(option)
            size = QtCore.QSize(text, metrics.height())
            style = self.style()
            kind = QtWidgets.QStyle.ContentsType.CT_LineEdit
            whole = style.sizeFromContents(kind, option, size, self).width()
            # QFormLayout leaves the space between a label and its field out of that sum, and
            # takes it from the field.
            gap = style.pixelMetric(QtWidgets.QStyle.PixelMetric.PM_LayoutHorizontalSpacing)
            return least.expandedTo(QtCore.QSize(whole + max(gap, 0), 0))

    class Form(QtWidgets.QFormLayout):
        """A form that lays its rows out again at each new size.

        Qt's own can keep the row heights of the width before, so a text that wraps is cut.
        """

        # Not ``geometry()``, which ``invalidate`` empties: the form would never come to rest.
        _size: QtCore.QSize | None = None

        def setGeometry(self, rect: QtCore.QRect) -> None:  # noqa: N802 - the Qt name
            margins = self.contentsMargins()
            if rect.size() != self._size:
                self._size = rect.size()
                for row in range(self.rowCount()):
                    item = self.itemAt(row, self.ItemRole.LabelRole)
                    if item is not None and isinstance(item.widget(), Label):
                        item.widget().room = rect.width() - margins.left() - margins.right()
                        item.widget().updateGeometry()
                self.invalidate()
            super().setGeometry(rect)
            # With every field under its label, Qt still moves the fields in by the space beside
            # a label.
            gap = self.horizontalSpacing()
            for row in range(self.rowCount()):
                field = self.itemAt(row, self.ItemRole.FieldRole)
                if field and field.geometry().left() == rect.left() + margins.left() + gap:
                    field.setGeometry(field.geometry().adjusted(-gap, 0, 0, 0))

    class Column(QtWidgets.QWidget):
        """A column of a splitter that is never lower than its wrapped texts need.

        A ``QSplitter`` passes on the smallest height of a column, but not a height that
        depends on the width, so the page stayed too short and the layout cut the texts.
        """

        def event(self, event: QtCore.QEvent) -> bool:
            done = super().event(event)
            kinds = QtCore.QEvent.Type
            if event.type() in (kinds.Resize, kinds.LayoutRequest, kinds.Show, kinds.Hide):
                # Hidden itself, another view of the page is in its place and keeps its own
                # height. With the whole page out of view the height stays, and so does the
                # place that the page is scrolled to.
                height = 0 if self.isHidden() else self.layout().totalHeightForWidth(self.width())
                self.setMinimumHeight(height)
            return done

    class Buttons(QtWidgets.QWidget):
        """Buttons side by side, or two on a line where the row has no room for all of them."""

        def __init__(self, *buttons: QtWidgets.QAbstractButton) -> None:
            super().__init__()
            self._buttons = buttons
            for button in buttons:  # one with no parent counts as hidden
                button.setParent(self)
            self._placed: tuple[int, list[QtWidgets.QAbstractButton]] = (0, [])
            self._grid = QtWidgets.QGridLayout(self)
            self._grid.setContentsMargins(0, 0, 0, 0)
            self._grid.setColumnStretch(len(buttons), 1)
            self._place()

        def _shown(self) -> list[QtWidgets.QAbstractButton]:
            return [button for button in self._buttons if not button.isHidden()]

        def _needs(self, columns: int) -> int:
            """Return the width of the row with ``columns`` buttons on a line."""
            widths = [button.sizeHint().width() for button in self._shown()]
            used = [max(widths[column::columns]) for column in range(min(columns, len(widths)))]
            return sum(used) + max(self._grid.horizontalSpacing(), 0) * (len(used) - 1)

        def _place(self) -> None:
            shown = self._shown()
            fits = (n for n in range(len(shown), 2, -1) if self._needs(n) <= self.width())
            columns = next(fits, 2)
            if (columns, shown) == self._placed:
                return
            self._placed = (columns, shown)
            for button in self._buttons:
                self._grid.removeWidget(button)
            for index, button in enumerate(shown):
                self._grid.addWidget(button, *divmod(index, columns))
            self.updateGeometry()

        def event(self, event: QtCore.QEvent) -> bool:
            done = super().event(event)
            if event.type() in (QtCore.QEvent.Type.Resize, QtCore.QEvent.Type.LayoutRequest):
                self._place()
            return done

        def sizeHint(self) -> QtCore.QSize:  # noqa: N802 - the Qt name
            return QtCore.QSize(self._needs(len(self._buttons)), super().sizeHint().height())

        def minimumSizeHint(self) -> QtCore.QSize:  # noqa: N802 - the Qt name
            return QtCore.QSize(self._needs(2), super().minimumSizeHint().height())

    return SimpleNamespace(Form=Form, Label=Label, Field=Field, Column=Column, Buttons=Buttons)


def _viewer_area(viewer: Any) -> Any:
    """``viewer`` in a widget that asks for `_VIEWER_PX` of height, and stretches from there.

    napari asks for the height that it has, so a column that follows its texts could grow with
    the viewer and never become lower again (#2318).
    """
    from pyqtgraph.Qt import QtWidgets

    area = QtWidgets.QWidget()
    layout = QtWidgets.QVBoxLayout(area)
    layout.setContentsMargins(0, 0, 0, 0)
    policy = viewer.sizePolicy()
    policy.setVerticalPolicy(QtWidgets.QSizePolicy.Policy.Ignored)
    viewer.setSizePolicy(policy)
    layout.addWidget(viewer)
    area.setMinimumHeight(_VIEWER_PX)
    return area


def _with_button(field: Any, text: str, slot: Callable[[], None]) -> Any:
    """``field`` and a push button beside it, in one row widget."""
    from pyqtgraph.Qt import QtWidgets

    row = QtWidgets.QWidget()
    layout = QtWidgets.QHBoxLayout(row)
    layout.setContentsMargins(0, 0, 0, 0)
    layout.addWidget(field, 1)
    button = QtWidgets.QPushButton(text)
    button.clicked.connect(slot)
    layout.addWidget(button)
    return row
