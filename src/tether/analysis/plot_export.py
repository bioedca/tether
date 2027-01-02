# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""tether.analysis.plot_export — vector (PDF/SVG) + raster (PNG) plot export (PRD §7.9).

FR-EXPORT §7.9: *"every plot [exports] as vector PDF/SVG + PNG ... all exports are
stamped with provenance and parameters."* This module renders the M6 analysis
plot-data dataclasses (the tMAVEN Appendix-C plot types the ``tether.analysis``
functions produce) to Matplotlib figures and writes each figure to a **vector PDF**,
a **vector SVG**, and a **raster PNG**, each carrying a provenance stamp.

Design
------
- **Headless, Qt-free.** Rendering uses Matplotlib's object-oriented
  `matplotlib.figure.Figure` API directly (never ``pyplot``), so no GUI
  backend is ever selected — this keeps the base environment free of PyQt5/Tk
  (the §4.1 no-PyQt5 base invariant that motivated shipping ``matplotlib-base``,
  ADR-0044). ``Figure.savefig`` attaches the format-appropriate canvas (Agg for
  PNG, ``backend_pdf`` for PDF, ``backend_svg`` for SVG) on demand.
- **Rendering is separate from IO.** Each ``render_*`` returns a bare
  `Figure` (no stamp, no file); [`export_figure`][]
  adds the visible provenance footer and writes the three files + the sidecar.
  A caller can therefore embed the same figure in the GUI and export it
  identically.
- **Provenance travels three ways** (§8 NFR-REPRO, invariant §1.3(4)): a
  ``<stem>.provenance.json`` sidecar (reusing
  [`tether.project.export.write_provenance_sidecar`][], the single stamping
  convention shared with the table/subset exports); a **visible on-figure footer**
  (``Tether <version> · <utc> · <kind>``) so the stamp travels *on the plot* a
  reader sees; and **embedded file metadata** (PDF/SVG/PNG document metadata).
- **Deterministic output.** The timestamp is threaded once through the sidecar,
  footer, and embedded metadata so they agree exactly; SVG element ids use a fixed
  ``svg.hashsalt`` and the auto-generated SVG/PDF creation date is pinned to the
  stamp time, so a re-export of the same figure at the same ``created_utc`` is
  reproducible.

This module is **lazily re-exported** by the ``tether.analysis`` package: its
``__init__`` resolves ``plot_export`` and every name in this module's ``__all__`` on
first attribute access through a module ``__getattr__``
([PEP 562](https://peps.python.org/pep-0562/)), and
``dir(tether.analysis)`` lists them. A plain ``import tether.analysis`` therefore
still does not import Matplotlib, which the lightweight headless paths do not need.
Either spelling works, and both import Matplotlib at that point::

    from tether.analysis import export_figure, render_histogram1d
    from tether.analysis.plot_export import export_figure, render_histogram1d

The names are not in ``tether.analysis.__all__``, so ``from tether.analysis import *``
stays Matplotlib-free.
"""

from __future__ import annotations

import copy
import functools
import hashlib
import inspect
import json
import math
import os
import threading
from collections.abc import Callable, Iterable, Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, field, fields, is_dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import numpy as np
from matplotlib import colormaps, rc_context, style
from matplotlib.cm import ScalarMappable
from matplotlib.collections import LineCollection
from matplotlib.colors import LogNorm, Normalize
from matplotlib.figure import Figure
from matplotlib.layout_engine import ConstrainedLayoutEngine
from matplotlib.offsetbox import VPacker
from matplotlib.patheffects import withStroke
from matplotlib.text import Annotation, Text
from matplotlib.transforms import Bbox, IdentityTransform, ScaledTranslation

from tether.analysis.anticorrelation import PopulationAnticorrelation
from tether.analysis.capabilities import parity_statement
from tether.analysis.cloud import AlphaShape, RawFretCloud, StateNumberElbow
from tether.analysis.crosscorr import CrossCorrelation
from tether.analysis.dwell import DwellTimeAnalysis
from tether.analysis.footer import LayerFit, fit_lines
from tether.analysis.histogram import (
    Histogram1D,
    Histogram2D,
    HistogramBootstrapCI,
    ModelGaussianOverlay,
    PerConditionHistograms,
    TransitionSyncHistogram2D,
)
from tether.analysis.plot_data import PlottedData, data_tables, write_data_tables
from tether.analysis.state_number import StateNumberCounts
from tether.analysis.successive import SuccessiveFrameCloud
from tether.analysis.tdp import SmoothedTransitionDensity, TransitionDensityPlot
from tether.analysis.transition_prob import TransitionProbHistogram
from tether.project.export import write_provenance_sidecar

__all__ = [
    "DEFAULT_EXPORT_DPI",
    "DEFAULT_FIGSIZE",
    "DEFAULT_PLOT_FORMATS",
    "DEFAULT_TDP_COLOR_SCALE",
    "MOLECULE_LIST_LIMIT",
    "SERIES_COLORS",
    "SERIES_COLOR_CYCLE",
    "SERIES_LINESTYLES",
    "TDP_COLOR_SCALES",
    "PlotExportResult",
    "SeriesStyle",
    "export_figure",
    "molecule_identity",
    "render_alpha_shape",
    "render_cross_correlation",
    "render_dwell_survival",
    "render_histogram1d",
    "render_histogram2d",
    "render_per_condition_histograms",
    "render_population_anticorrelation",
    "render_raw_fret_cloud",
    "render_state_number",
    "render_state_number_elbow",
    "render_successive_frame_cloud",
    "render_transition_density",
    "render_transition_prob",
    "render_transition_sync_histogram2d",
    "series_style",
    "set_figure_footer",
]

#: Raster resolution in dots-per-inch: of the PNG, and of the heatmap cells in the PDF and
#: SVG. Each ``pcolormesh`` is drawn with ``rasterized=True``, because cells written as
#: separate shapes show the background between them in programs that smooth each edge
#: (#2317). Text, axes and lines stay vector shapes. A named default (not hardcoded per
#: call), following the ``tether.analysis`` module-constant convention — a cosmetic output
#: knob, not a §11.2 scientific/algorithmic tunable.
DEFAULT_EXPORT_DPI = 200

#: Default figure size (inches). Single-panel analysis plots.
DEFAULT_FIGSIZE: tuple[float, float] = (6.4, 4.8)

#: The three export formats §7.9 mandates: vector PDF, vector SVG, raster PNG.
DEFAULT_PLOT_FORMATS: tuple[str, ...] = ("pdf", "svg", "png")

#: Fixed SVG id hash-salt so re-exports are byte-reproducible (matplotlib otherwise
#: salts element ids per process).
_SVG_HASHSALT = "tether.analysis.plot_export"

#: The ``tether_export`` kinds of the three project (store) exports. The published
#: provenance schema reads a sidecar under one of these as a store export, with closed
#: parameters, so `export_figure` refuses them: a figure sidecar under such a kind would
#: fail the schema (#1248).
_STORE_EXPORT_KINDS: frozenset[str] = frozenset(
    {"deeplasi-txt", "molecule-table-csv", "subset-tether"}
)

#: The colour scales `render_transition_density` can draw the B1 TDP with.
TDP_COLOR_SCALES: tuple[str, ...] = ("log", "linear")

#: PRD Appendix C B1 names the TDP *log-normalized* [McKinney2006], as tMAVEN draws it
#: (``data_tdp.py`` ``hist_log = True``), so the export defaults to a log colour scale
#: (#556). Display only: the stored histogram is never transformed, and the scale is
#: recorded in the plot provenance. A cosmetic output knob, not a §11.2 tunable.
DEFAULT_TDP_COLOR_SCALE = "log"

#: How many decades the TDP log colour scale's floor sits below the smallest non-empty
#: bin. At zero the weakest transition would share the floor colour with an empty bin,
#: which is the "low-count transitions vanish" failure #556 fixes; one decade lifts it
#: clear of the floor while the scale still spans the data. Display only.
_TDP_LOG_FLOOR_DECADES = 1.0

#: The log colour floor of a *smoothed* TDP, as a fraction of its peak: ``checkTDP.py``'s
#: and tMAVEN ``data_tdp.py``'s ``color_floor = 0.0001`` on their peak-normalized array.
#: A spline view has no smallest non-empty bin to anchor the floor to — its tail decays
#: smoothly toward 0 — so the floor is fixed below the peak instead. Display only.
_TDP_SMOOTH_LOG_FLOOR = 1e-4

#: Figure attribute a ``render_*`` helper sets to tell `export_figure` how it
#: drew the data (for example the TDP colour scale), so the provenance sidecar records
#: what the reader actually sees without the caller having to repeat it.
_DISPLAY_ATTR = "_tether_display_parameters"

_STATE_COLORS = ("#1f77b4", "#ff7f0e", "#2ca02c", "#d62728", "#9467bd", "#8c564b")

#: Line styles the per-condition overlay steps through once it has used every colour of
#: the ``tab10`` palette, so condition 11 is never drawn identical to condition 1. Ten
#: colours by four styles give 40 distinct curves; condition 41 repeats condition 1.
_CONDITION_LINESTYLES = ("-", "--", "-.", ":")

#: The most molecule rows the anticorrelation event raster labels by ``molecule_key``;
#: above it the rows are labelled by store-order index, so the tick labels stay legible.
_ANTICORR_MAX_KEY_LABELS = 30

#: The name of the one colour cycle every figure of two or more series draws them with
#: (#371). It is recorded in the provenance file as ``parameters.display.series_cycle``,
#: so a reader of the file knows which colours meant which series.
SERIES_COLOR_CYCLE = "okabe-ito-4"

#: The colours of `SERIES_COLOR_CYCLE`, in the order series take them: blue, vermilion,
#: bluish green and reddish purple of the Okabe–Ito set (Wong 2011,
#: doi:10.1038/nmeth.1618; the set ``tether.gui.theme`` already cites for its dark
#: ``safe`` palette). Its orange, sky blue, yellow and black are left out: the first three
#: reach less than 3 : 1 against the white export background (WCAG 2.x 1.4.11), and black
#: is the colour of the reference lines and model curves. ``tests/test_plot_export_series.py``
#: checks both the 3 : 1 floor and a CIEDE2000 difference of at least 10 between every two
#: of the four under simulated protanopia, deuteranopia and tritanopia, the check
#: ``tests/test_gui_theme.py`` applies to the trace palette. A cosmetic output choice, not
#: a §11.2 tunable.
SERIES_COLORS: tuple[str, ...] = ("#0072b2", "#d55e00", "#009e73", "#cc79a7")

#: The line styles the cycle steps through once every colour of `SERIES_COLORS` is
#: used, so series 5 is never drawn like series 1. Four colours by four styles give 16
#: distinct series; series 17 repeats series 1, and only its legend label tells them apart.
SERIES_LINESTYLES: tuple[str, ...] = ("-", "--", "-.", ":")

#: The bar hatches that stand in for `SERIES_LINESTYLES` where a series is drawn as bars
#: (the C1 state-number chart), one per line style.
_SERIES_HATCHES: tuple[str, ...] = ("", "//", "..", "xx")

#: The point markers that stand in for `SERIES_LINESTYLES` where a series may be drawn
#: as points alone (the B2 survival markers of an unfitted series), one per line style.
_SERIES_MARKERS: tuple[str, ...] = ("o", "s", "^", "D")

#: The most molecules whose IDs a provenance file lists for one series (#2121); above it
#: `molecule_identity` gives the count and the digest alone. It is a constant of the file
#: format, which ``tether-provenance-schema.json`` states too, and not a §11.2 tunable.
MOLECULE_LIST_LIMIT = 1000

#: The size of the footer text of a figure, in points (#946): the smallest that journals
#: commonly take. A cosmetic output choice, not a §11.2 tunable.
_FOOTER_FONTSIZE = 7
#: The margin on each side of the footer text, as a share of the width of the figure.
_FOOTER_MARGIN = 0.01

#: Figure attribute `set_figure_footer` sets: the ``default`` footer text and the text
#: ``shown`` on the figure (`None` for a hidden footer). `export_figure` writes both to
#: ``parameters.footer``.
_FOOTER_ATTR = "_tether_footer"

#: Figure attribute that holds the drawn text of the footer. It is an artist of its own, so
#: the shared x label of a figure (`Figure.supxlabel`) stays as it is.
_FOOTER_TEXT_ATTR = "_tether_footer_text"

#: Figure attribute a ``render_*`` helper sets when it was given a sequence of series:
#: one record per series, which `export_figure` writes to ``parameters.series``.
_SERIES_ATTR = "_tether_series"

#: Figure attribute a ``render_*`` helper sets when it drew a bare result that carries
#: its own analysis provenance (the successive-frame cloud, #1418): `export_figure`
#: writes it to ``parameters.analysis``, as a series record holds it under ``"analysis"``.
_ANALYSIS_ATTR = "_tether_analysis"

#: Array fields of a result that are parameters of the series (its grid, a smoothed
#: transition density's interpolation ``grid`` included, its probed values, and the
#: parameters of a model drawn with it: the Gaussian overlay's means,
#: variances and weights, a dwell fit's rates and amplitudes with their errors), and so
#: travel into the provenance file. Every other array is data, including a model's
#: sampled curve (``components``, ``total``, ``model_survival``).
_PARAMETER_ARRAYS = frozenset(
    {
        "bin_edges",
        "edges",
        "time_edges",
        "signal_edges",
        "grid",
        "states",
        "lags",
        "k_values",
        "hdr_coverages",
        "means",
        "variances",
        "frac",
        "rates",
        "amplitudes",
        "rate_stderr",
        "amplitude_stderr",
        "rate_ci",
        "amplitude_ci",
    }
)


@dataclass(frozen=True)
class SeriesStyle:
    """How one series of a several-series figure is drawn (#371).

    Attributes
    ----------
    color
        The series colour, from `SERIES_COLORS`.
    linestyle
        The Matplotlib line style, from `SERIES_LINESTYLES`.
    hatch
        The bar hatch that stands in for the line style where the series is drawn as bars.
    """

    color: str
    linestyle: str
    hatch: str


def series_style(index: int) -> SeriesStyle:
    """The style of the series at position ``index`` of a figure (`SERIES_COLOR_CYCLE`).

    The cycle is deterministic: the same position always gets the same style, so
    re-rendering one composition gives the same figure. Colors change first, then the
    line style. After 16 series the cycle starts again.

    Parameters
    ----------
    index : int
        The zero-based position of the series in the ordered sequence of the figure.

    Returns
    -------
    SeriesStyle
        The color (from [`SERIES_COLORS`][]), the line style (from
        [`SERIES_LINESTYLES`][]) and the bar hatch of that series.

    Raises
    ------
    ValueError
        If ``index`` is negative.

    Examples
    --------
    >>> from tether.analysis.plot_export import series_style
    >>> style = series_style(4)
    >>> style.color == series_style(0).color, style.linestyle
    (True, '--')
    """
    if index < 0:
        raise ValueError(f"a series index cannot be negative, got {index}")
    n_colors = len(SERIES_COLORS)
    k = index % (n_colors * len(SERIES_LINESTYLES))
    return SeriesStyle(
        SERIES_COLORS[k % n_colors],
        SERIES_LINESTYLES[k // n_colors],
        _SERIES_HATCHES[k // n_colors],
    )


def _app_version() -> str:
    """Best-effort Tether version for the provenance stamp (NFR-REPRO).

    Mirrors the ``_app_version`` helper deliberately duplicated across the
    ``tether.project`` writers (leakage/gamma/correct/export/…) rather than shared:
    resolve the git-derived package version, never raising from a stamp.
    """
    try:
        from tether import __version__

        return str(__version__)
    except Exception:  # pragma: no cover - defensive; __version__ has its own fallback
        return "0.0.0+unknown"


@dataclass(frozen=True)
class PlotExportResult:
    """The artifacts a plot export wrote.

    ``paths`` maps each requested format (``"pdf"``/``"svg"``/``"png"``) to the file
    written; ``provenance_path`` is the single ``<stem>.provenance.json`` sidecar
    describing all of them. ``data_paths`` maps each data table written with
    ``data_csv=True`` (``"data"``, ``"model"``, ``"fit"``, …) to its CSV file, and is
    empty otherwise.
    """

    stem: Path
    paths: dict[str, Path]
    provenance_path: Path
    formats: tuple[str, ...]
    data_paths: dict[str, Path] = field(default_factory=dict)


#: Figure attribute every public ``render_*`` helper sets to the result it drew and the
#: companions drawn beside it (a `tether.analysis.plot_data.PlottedData`), so that
#: `export_figure` can write the numbers behind the figure from the same object (#661).
_PLOTTED_ATTR = "_tether_plotted"

#: The keyword arguments of a renderer that are drawn beside its data.
_COMPANION_ARGS = ("overlay", "cloud", "time_dt")


def _records_plotted(render: Callable[..., Figure]) -> Callable[..., Figure]:
    """Make the ``render_*`` helper ``render`` record what it drew on its figure.

    The record is the data argument as given (one result or its series) and the
    companions the caller passed, so the data tables of `export_figure` are the values
    plotted rather than a second computation of them. Both are deep copies taken when
    the figure is drawn: a series list or result the caller changes afterwards does not
    change the tables, which always match the figure.
    """
    signature = inspect.signature(render)
    data_arg = next(iter(signature.parameters))

    @functools.wraps(render)
    def wrapper(*args: Any, **kwargs: Any) -> Figure:
        figure = render(*args, **kwargs)
        bound = signature.bind(*args, **kwargs).arguments
        companions = {
            k: copy.deepcopy(bound[k]) for k in _COMPANION_ARGS if k in bound and k != data_arg
        }
        data = copy.deepcopy(bound[data_arg])
        setattr(figure, _PLOTTED_ATTR, PlottedData(render.__name__, data, companions))
        return figure

    return wrapper


def _model_types(plotted: object) -> list[str]:
    """The stored types of the fits a figure was drawn from, sorted, each named once.

    ``plotted`` is what the ``render_*`` helper recorded. A result names its fit in
    ``model_type``; one that wraps another (a smoothed TDP) is followed to its source.
    """
    if isinstance(plotted, PlottedData):
        parts: list[object] = [plotted.data, *plotted.companions.values()]
    elif isinstance(plotted, SmoothedTransitionDensity):
        parts = [plotted.source]
    elif isinstance(plotted, Sequence) and not isinstance(plotted, str | bytes):
        parts = list(plotted)
    else:
        found = getattr(plotted, "model_type", None)
        return [] if found is None else [found]
    return sorted({found for part in parts for found in _model_types(part)})


def _with_parity_evidence(parameters: dict[str, object], plotted: object) -> dict[str, object]:
    """``parameters`` with the parity check, or the mark, of each fit drawn (#938).

    A figure drawn from no stored fit gets no such key. A caller's own value is refused
    unless it is what the record of the figure gives. A figure that no ``render_*`` helper
    drew has no record (``plotted`` is `None`), so its parameters are returned as they are.
    """
    if plotted is None:
        return parameters
    evidence = {name: parity_statement(name) for name in _model_types(plotted)}
    if parameters.get("parity_evidence", evidence) != evidence:
        raise ValueError(
            "parameters['parity_evidence'] contradicts the fits the figure was drawn from"
        )
    return {**parameters, "parity_evidence": evidence} if evidence else parameters


def _resolve_created(created_utc: str | None) -> tuple[str, datetime]:
    """Return ``(iso_string, datetime)`` for the stamp, from a caller-supplied ISO
    timestamp or *now* (offset-aware UTC). The datetime feeds the PDF/SVG document
    date; the string feeds the sidecar, footer, and PNG metadata — so all agree."""
    if created_utc is None:
        now = datetime.now(UTC)
        return now.isoformat(), now
    try:
        parsed = datetime.fromisoformat(created_utc)
    except ValueError:  # pragma: no cover - defensive; a stamp must never crash export
        parsed = datetime.now(UTC)
    return created_utc, parsed


def _embedded_metadata(
    fmt: str, *, title: str, kind: str, version: str, created_iso: str, created: datetime
) -> dict[str, object]:
    """Per-format document metadata embedded in the file (§7.9 provenance-in-file).

    Each backend accepts a different metadata schema, so the dict is built per format:
    the PDF/SVG *creation date* is pinned to the stamp time (reproducible re-export),
    and the Tether version + export kind travel in the standard document fields.
    """
    creator = f"Tether {version}"
    if fmt == "pdf":
        # matplotlib PDF backend: Title/Author/Subject/Creator/CreationDate (datetime).
        return {
            "Title": title,
            "Author": "Tether",
            "Subject": kind,
            "Creator": creator,
            "CreationDate": created,
        }
    if fmt == "svg":
        # matplotlib SVG backend: Dublin-Core keys; Date pins the otherwise auto-now date.
        return {"Title": title, "Description": f"{kind} — {creator}", "Date": created_iso}
    if fmt == "png":
        # matplotlib Agg PNG: latin-1 text chunks; the PNG "Creation Time" keyword.
        return {
            "Software": creator,
            "Title": title,
            "Description": kind,
            "Creation Time": created_iso,
        }
    return {}


_defaults_lock = threading.Lock()
_defaults_users = 0
_defaults: Any = None


@contextmanager
def _matplotlib_defaults() -> Iterator[None]:
    """Use Matplotlib's own default settings until the block ends (#2652).

    Matplotlib reads its settings from a ``matplotlibrc`` file of the computer or of the user.
    A figure takes some of them when it is made and others each time it is drawn or saved. So
    Tether composes, draws and exports the plots of Analyze inside this block, and the same
    project gives the same figure on each computer. The public functions of this module do not
    use the block by themselves: a script that calls them keeps the settings that it chose.

    The settings are those of the whole process. Blocks that overlap, also in different
    threads, share them: the first sets the defaults, and the last gives back what was there.
    """
    global _defaults, _defaults_users
    with _defaults_lock:
        if not _defaults_users:
            _defaults = style.context("default")
            _defaults.__enter__()
        _defaults_users += 1
    try:
        yield
    finally:
        with _defaults_lock:
            _defaults_users -= 1
            if not _defaults_users:
                _defaults.__exit__(None, None, None)


class _FooterText(Text):
    """A wrapped text that stays inside the figure at each width (#946).

    Matplotlib wraps a text at the very edge of the figure, never breaks a word that is wider
    than the figure, and reads dollar signs as math when it measures a line. It has no public
    setting for these. A Matplotlib that no longer calls these methods wraps in its own way.
    """

    def _get_wrap_line_width(self) -> float:
        width: float = super()._get_wrap_line_width()
        return width * (1 - 2 * _FOOTER_MARGIN) / (1 - _FOOTER_MARGIN)

    def _get_rendered_text_width(self, text: str) -> float:
        # Each draw measures the same words again, so keep the widths, as Matplotlib does.
        widths: dict[tuple[object, ...], float] = self.__dict__.setdefault("_widths", {})
        key = (text, type(self._renderer), self.get_figure(root=True).dpi)
        if key not in widths:
            font = self.get_fontproperties()
            size = self._renderer.get_text_width_height_descent(text, font, False)
            widths[key] = float(size[0])
        return widths[key]

    def _get_wrapped_text(self) -> str:
        room = self._get_wrap_line_width()
        text = self._text
        lines = [
            " ".join(self._broken(word, room) for word in line.split(" "))
            for line in text.split("\n")
        ]
        self._text = "\n".join(lines)
        try:
            return str(super()._get_wrapped_text())
        finally:
            self._text = text

    def _broken(self, word: str, room: float) -> str:
        """Return ``word`` with line breaks where it is wider than ``room`` pixels."""
        pieces = []
        while len(word) > 1 and self._get_rendered_text_width(word) > room:
            fits, over = 1, len(word)
            while over - fits > 1:
                half = (fits + over) // 2
                if self._get_rendered_text_width(word[:half]) > room:
                    over = half
                else:
                    fits = half
            pieces.append(word[:fits])
            word = word[fits:]
        return "\n".join([*pieces, word])


class _NoteText(_FooterText, Annotation):
    """The lines under a title, wrapped at the width of the figure (#2321)."""

    fit_lines = 0  # the lines that name fits, which the page gives the plot height for (#2225)

    def _get_wrap_line_width(self) -> float:
        width: float = self.get_figure(root=True).bbox.width
        return width * (1 - 2 * _FOOTER_MARGIN)

    def added_lines(self) -> int:
        """Return how many lines the wrapping adds at the present width of the figure."""
        self.get_window_extent(self.get_figure(root=True)._get_renderer())
        return self._get_wrapped_text().count("\n") - self.get_text().count("\n")

    def draw(self, renderer: Any) -> None:
        """Draw the lines in the color of the title: a window theme leaves the text of a heatmap."""
        if self.get_color() != (color := self.axes.title.get_color()):
            self.set_color(color)
        super().draw(renderer)

    def lift_title(self) -> None:
        """Put the title above the lines. It changes nothing else that a caller set on it."""
        figure = self.get_figure(root=True)
        lines = self.get_text().count("\n") + 1 + self.added_lines()
        pad = ScaledTranslation(0, (6.0 + _NOTE_LINE * lines) / 72, figure.dpi_scale_trans)
        self.axes.title.set_transform(self.axes.transAxes + pad)

    def move_inside(self) -> None:
        """Center the lines over the axes, or as near to that as the edges of the figure let."""
        figure = self.get_figure(root=True)
        self.xyann = (0, _NOTE_GAP)
        box = self.get_window_extent(figure._get_renderer())
        margin = _FOOTER_MARGIN * figure.bbox.width
        shift = max(margin - box.x0, 0.0) or min(figure.bbox.width - margin - box.x1, 0.0)
        self.xyann = (shift * 72 / figure.dpi, _NOTE_GAP)


#: Width in points of the outline of a text in two lines inside a panel: half lies outside it.
_PANEL_TEXT_OUTLINE = 1.5


class _PanelText(Annotation):
    """A text inside a panel: in two lines where the panel is narrow, else not drawn (#2586).

    It is white on the colors of the panel, so a part that lies outside cannot be seen, and
    "N = 64" then reads as "N = 6". Each draw chooses again, at the size that the panel has.
    The second line can lie on a bright spot, so a text in two lines has a dark outline.
    """

    _second = ""  # the words that go to the second line
    _in_two = False

    def _get_wrapped_text(self) -> str:
        text: str = self.get_text()
        if self._in_two:
            return f"{text.removesuffix(self._second).rstrip(' ·')}\n{self._second}"
        return text

    def _fits(self, renderer: Any) -> bool:
        """Take one line or two, and say whether the text has room in its panel."""
        panel = self.axes.bbox
        # The texts of a panel share its height, so the one at the top never meets the other.
        height = 0.92 * panel.height / sum(isinstance(t, _PanelText) for t in self.axes.texts)
        for in_two in (False, True):
            self._set_lines(in_two)
            box = self.get_window_extent(renderer)
            if box.width <= 0.94 * panel.width and box.height <= height:
                # In a low panel, a letter such as "p" would hang under the edge.
                edge = _PANEL_TEXT_OUTLINE / 2 * self.get_figure(root=True).dpi / 72
                under = max(panel.y0 + edge - box.y0, 0.0)
                self.xyann = (self.xy[0], self.xy[1] + under / panel.height)
                return True
        return False

    def _set_lines(self, in_two: bool) -> None:
        self._in_two = in_two
        self.xyann = self.xy
        outlined = in_two and self.get_color() == "white"  # on an empty panel it is black
        stroke = withStroke(linewidth=_PANEL_TEXT_OUTLINE, foreground="black")
        self.set_path_effects([stroke] if outlined else [])

    def draw(self, renderer: Any) -> None:
        if self._fits(renderer):
            super().draw(renderer)

    def get_tightbbox(self, renderer: Any = None) -> Any:
        """Give the layout the box of the whole line, so the panels do not move with it."""
        self._set_lines(False)
        return super().get_tightbbox(renderer)


def _write_in_panel(ax: Any, first: str, second: str, *, top: bool, fontsize: float) -> None:
    """Write ``first second`` in white at the left of a panel, at its top or its bottom.

    Where the panel is too narrow for one line, ``second`` is the second line (`_PanelText`).
    """
    text = ax.annotate(
        f"{first} {second}",
        xy=(0.03, 0.95 if top else 0.03),
        xycoords="axes fraction",
        ha="left",
        va="top" if top else "baseline",
        color="white",
        fontsize=fontsize,
    )
    text.__class__ = _PanelText
    text._second = second


def _notes_under_titles(figure: Figure) -> list[_NoteText]:
    return [text for ax in figure.axes for text in ax.texts if isinstance(text, _NoteText)]


class _FitText(_FooterText):
    """The lines about the fits of several panels, under the title of the figure (#2225)."""

    def draw(self, renderer: Any) -> None:
        """Draw the lines in the color of the title."""
        self.set_color(self.get_figure(root=True)._suptitle.get_color())
        super().draw(renderer)


class _TitleOverFits(Text):
    """The title of several panels, which takes the lines about the fits along (#2225)."""

    fits: _FitText

    def get_tightbbox(self, renderer: Any = None) -> Any:
        """Put the lines under the title, and give the layout the box of both."""
        box = super().get_tightbbox(renderer)
        figure = self.get_figure(root=True)
        top = box.y0 - _NOTE_GAP * figure.dpi / 72
        self.fits.set_position((0.5, top / figure.bbox.height))
        return Bbox.union([box, self.fits.get_window_extent(renderer)])


class _FigureLayout(ConstrainedLayoutEngine):
    """The constrained layout, with room for the footer (#946) and the lines under a title."""

    def execute(self, fig: Figure) -> Any:
        """Lay the figure out, with the lines under each title inside it at the first draw."""
        notes = _notes_under_titles(fig)
        for note in notes:
            note.lift_title()
        result = self._above_the_footer(fig)
        for note in notes:
            note.move_inside()
        under = getattr(fig, _UNDER_ATTR, None)
        if under is not None:
            under.move_title_inside()
        return result

    def _above_the_footer(self, fig: Figure) -> Any:
        """Put the footer at the bottom, and lay the panels and the shared label out above it.

        The texts that the preview puts under the plot lie between the two (#2641).
        """
        footer = _footer_height(fig)
        under = getattr(fig, _UNDER_ATTR, None)
        room = (footer + (under.place(footer) if under is not None else 0)) / fig.bbox.height
        if not room:
            return super().execute(fig)
        left, low, width, height = given = self.get()["rect"]
        bottom = min(max(low, room), 0.95)  # a footer with no room for a panel is no error here
        if footer:
            text = getattr(fig, _FOOTER_TEXT_ATTR)
            text.set_position((_FOOTER_MARGIN, self.get()["h_pad"] / fig.get_figheight()))
        self.set(rect=(left, bottom, width, max(low + height - bottom, 0.01)))
        try:
            return super().execute(fig)
        finally:
            self.set(rect=given)
            # The layout keeps room for this label above the footer and draws it at the bottom.
            label = getattr(fig, "_supxlabel", None)
            if label is not None and getattr(label, "_autopos", False):
                x, y = label.get_position()
                label.set_position((x, y + bottom))


def _use_own_layout(figure: Figure) -> None:
    """Give a figure with the constrained layout the one that knows Tether's own texts."""
    engine = figure.get_layout_engine()
    if isinstance(engine, ConstrainedLayoutEngine) and not isinstance(engine, _FigureLayout):
        compress = getattr(engine, "_compress", False)
        figure.set_layout_engine(_FigureLayout(compress=compress, **engine.get()))


def set_figure_footer(figure: Figure, default: str, shown: str | None = None) -> None:
    """Draw the footer of ``figure`` under its panels, and record its text (#946).

    The text wraps at the width of the figure and the layout keeps room for it, so it stays
    clear of the panels at each size of the figure. A word that is wider than the figure is
    broken. A shared x label of the figure stays, above the footer. A second call replaces the
    footer of the first. [`export_figure`][] writes both texts to the provenance file, and the
    default text to each data table.

    Parameters
    ----------
    figure : matplotlib.figure.Figure
        The figure to change.
    default : str
        The full default text ([`tether.analysis.footer.figure_footer`][]).
    shown : str or None, optional
        The text to draw in place of the default. ``""`` hides the footer. The default
        ``None`` draws the default text.

    Returns
    -------
    None
        The figure is changed in place.

    Examples
    --------
    >>> import numpy as np
    >>> from tether.analysis.histogram import apparent_e_histogram
    >>> from tether.analysis.plot_export import render_histogram1d, set_figure_footer
    >>> fig = render_histogram1d(apparent_e_histogram(np.array([0.2, 0.3, 0.7, 0.8])))
    >>> set_figure_footer(fig, "The plot shows apparent E.")
    >>> fig.texts[-1].get_text()
    'The plot shows apparent E.'
    """
    text = default if shown is None else shown
    setattr(figure, _FOOTER_ATTR, {"default": default, "shown": text or None})
    _draw_footer(figure, text)


def _draw_footer(figure: Figure, text: str) -> None:
    """Draw ``text`` under the panels in place of the footer that is there; ``""`` draws none."""
    old = getattr(figure, _FOOTER_TEXT_ATTR, None)
    if old is not None and old in figure.texts:
        old.remove()
    setattr(figure, _FOOTER_TEXT_ATTR, None)
    if not text:
        return
    drawn = figure.text(
        _FOOTER_MARGIN,
        0.01,
        text,
        ha="left",
        va="bottom",
        fontsize=_FOOTER_FONTSIZE,
        wrap=True,
        parse_math=False,
    )
    drawn.__class__ = _FooterText
    setattr(figure, _FOOTER_TEXT_ATTR, drawn)
    _use_own_layout(figure)


def _footer_height(figure: Figure) -> float:
    """Return the height of the drawn footer with the space around it, in pixels, or ``0.0``."""
    text = getattr(figure, _FOOTER_TEXT_ATTR, None)
    if text is None or text not in figure.texts:
        return 0.0
    engine = figure.get_layout_engine()
    pad = 0.0 if engine is None else engine.get().get("h_pad", 0.0)
    extent = text.get_window_extent(figure._get_renderer())  # type: ignore[attr-defined]
    return float(extent.height + 2 * pad * figure.dpi)


def _wrapped_height(figure: Figure) -> float:
    """Return the height that wrapping adds to the lines under the titles, in pixels (#2321).

    The lines that name fits count whole, so that they take nothing from the panels (#2225).
    """
    notes = _notes_under_titles(figure)
    added = max((note.added_lines() + note.fit_lines for note in notes), default=0)
    height = added * _NOTE_LINE * figure.dpi / 72
    title = figure._suptitle  # type: ignore[attr-defined]
    if isinstance(title, _TitleOverFits):
        height += title.fits.get_window_extent(figure._get_renderer()).height  # type: ignore[attr-defined]
    return height


#: Figure attribute with the texts that the preview can put under the plot (#2641).
_UNDER_ATTR = "_tether_under_the_plot"

#: Figure attribute with the panels that the preview can put in fewer columns (#2641).
_DENSITY_ATTR = "_tether_density_panels"

#: Figure attribute with what `_measure_panels` found.
_PANELS_ATTR = "_tether_panel_room"

#: The least size of a panel with equal axes in the preview, in inches: 120 pixels on a screen of
#: the usual scale. An axis label is shorter, so the labels of two such panels do not touch.
_LEAST_PANEL = 1.2

#: The least height of a plot with a lower panel in the preview, in inches. The panel of the
#: residuals is then 45 pixels high on such a screen, and its three numbers do not touch.
_LEAST_WITH_LOWER_PANEL = 2.7


class _LegendEntry(_FooterText):
    """A line of a legend under the plot, wrapped at ``room`` pixels (#2641)."""

    room = 0.0

    def _get_wrap_line_width(self) -> float:
        return self.room

    def _get_wrapped_text(self) -> str:
        return super()._get_wrapped_text() if self.get_wrap() else self.get_text()


class _LineUnderPlot(_FooterText, Annotation):
    """A text of the axes that is under the plot, wrapped at the width of the figure (#2641)."""

    def _get_wrap_line_width(self) -> float:
        width: float = self.get_figure(root=True).bbox.width
        return width * (1 - 2 * _FOOTER_MARGIN)


class _UnderThePlot:
    """The legend and the other texts of an axes, inside it or under it (#2641).

    Only the preview of the window uses it, so an export has these texts where they always were.
    They go together: in a small window one of them alone seldom has room.
    """

    def __init__(self, ax: Any) -> None:
        self.ax, self.legend = ax, ax.get_legend()
        self.texts = [text for text in ax.texts if type(text) is Annotation]
        self.out = False
        self._place = self.legend._loc_real, self.legend.borderaxespad
        self._anchor = self.legend._bbox_to_anchor  # one layer alone has it under the rate
        self._columns = self.legend._legend_handle_box.get_children()
        self._places = [(t.xyann, t.anncoords, t.get_ha(), t.get_va()) for t in self.texts]

    def put(self, out: bool) -> None:
        """Put the texts under the plot, or where the plot has them."""
        self.out = out
        entries = self.legend.get_texts()
        for entry in entries:
            entry.__class__ = _LegendEntry if out else Text
            entry.set_wrap(False)  # to measure the whole line
        for text, (at, coords, ha, va) in zip(self.texts, self._places, strict=True):
            text.__class__ = _LineUnderPlot if out else Annotation
            text.set_wrap(out)
            text.xyann, text.anncoords = at, "figure pixels" if out else coords
            text.set(ha="left" if out else ha, va="bottom" if out else va)
        loc, pad = self._place
        self.legend.set_loc("lower left" if out else loc)
        self.legend.borderaxespad = 0 if out else pad
        self.legend._bbox_to_anchor = None if out else self._anchor
        self.legend._legend_handle_box._children = self._columns
        if out:
            room = self.ax.figure.bbox.width * (1 - 2 * _FOOTER_MARGIN)
            for columns in range(len(entries), 0, -1):  # as many as fit, all of one length
                if len(entries) % columns == 0:
                    self._set_columns(columns)
                    if self._box(self.legend).width <= room:
                        return
            widest = max(self._box(entry).width for entry in entries)
            beside = self._box(self.legend).width - widest  # the handles and the space
            for entry in entries:
                entry.room = room - beside
                entry.set_wrap(True)

    def _set_columns(self, columns: int) -> None:
        """Lay the entries of the legend out in ``columns`` columns, each from the top down."""
        first = self._columns[0]
        items = [item for column in self._columns for item in column.get_children()]
        rows = len(items) // columns
        made = [
            VPacker(pad=0, sep=first.sep, align=first.align, children=items[k : k + rows])
            for k in range(0, len(items), rows)
        ]
        for column in made:
            column.set_figure(self.ax.figure)
        self.legend._legend_handle_box._children = made

    def _box(self, artist: Any) -> Any:
        return artist.get_window_extent(self.ax.figure._get_renderer())

    def place(self, bottom: float) -> float:
        """Stack the texts from ``bottom`` up, and return their height, both in pixels."""
        if not self.out:
            return 0.0
        figure = self.ax.figure
        gap = _NOTE_GAP * figure.dpi / 72
        left, top = _FOOTER_MARGIN * figure.bbox.width, bottom + gap
        for text in sorted(self.texts, key=lambda text: text.xy[1]):  # the highest one on top
            text.xyann = (left, top)
            top += self._box(text).height + gap
        self.legend.set_bbox_to_anchor((left, top), IdentityTransform())
        return float(top + self._box(self.legend).height - bottom)

    def move_title_inside(self) -> None:
        """Move the title to the left where its end would be outside the figure."""
        title, figure = self.ax.title, self.ax.figure
        title.set_x(0.5)
        box = self._box(title)
        over = box.x1 - (1 - _FOOTER_MARGIN) * figure.bbox.width
        if over > 0:
            title.set_x(0.5 - min(over, box.x0) / self.ax.bbox.width)

    def has_room(self) -> bool:
        """Whether each text is inside the axes, off the curves and clear of the others."""
        size = self.legend.prop.get_size_in_points() * self.ax.figure.dpi / 72
        entries = self._box(self.legend).padded(-self.legend.borderpad * size)  # no empty border
        boxes = [entries, *(self._box(text) for text in self.texts)]
        panel = self.ax.bbox.padded(1)
        if any(
            Bbox.union([box, panel]).extents.tolist() != panel.extents.tolist() for box in boxes
        ):
            return False
        if any(a.overlaps(b) for k, a in enumerate(boxes) for b in boxes[:k]):
            return False
        return not any(_covers(box, line) for box in boxes for line in self.ax.lines)


def _covers(box: Any, line: Any) -> bool:
    """Whether ``box``, in pixels, lies on a part of ``line`` or on one of its markers."""
    path = line.get_transform().transform_path(line.get_path())
    if line.get_linestyle() != "None":
        return bool(path.intersects_bbox(box, filled=False))
    size = line.get_markersize() / 2 * line.get_figure(root=True).dpi / 72
    return bool(box.padded(size).count_contains(path.vertices))


def _stack_panels(figure: Figure, panels: list[Any], columns: int) -> None:
    """Put ``panels`` in ``columns`` columns.

    As in the figure of an export, the panels at the left and at the bottom have the tick labels.
    In fewer columns than there, the labels of the x axes are at the bottom only, because the color
    bar covers the end of a label beside it.
    """
    if panels[0].get_gridspec().ncols == columns:
        return
    rows, most = _panel_shape(len(panels))
    grid = figure.add_gridspec(math.ceil(len(panels) / columns), columns)
    for k, ax in enumerate(panels):
        bottom = k // columns == grid.nrows - 1
        ax.set_subplotspec(grid[k])
        ax.tick_params(axis="x", which="both", labelbottom=bottom)
        ax.tick_params(axis="y", which="both", labelleft=k % columns == 0)
        ax.xaxis.label.set_visible(bottom or columns == most)
    for bar in panels[0]._colorbars:  # a higher bar is no wider than before
        bar._colorbar_info["aspect"] = 20 * max(grid.nrows / max(rows, 2), 1)


def _measure_panels(figure: Figure, panels: list[Any], columns: int) -> tuple[float, ...]:
    """Return what the labels and the color bar of ``panels`` take in ``columns`` columns.

    In pixels: the width and the height that all the panels leave, without the texts of the
    figure, and the least height of a row, so that the y labels of two rows do not touch. The
    layout gives them in a figure that has the least room for its panels, whatever size it has
    now. They do not depend on the size but for a tick label, so a figure is measured once.
    """
    found: dict[tuple[float, ...], tuple[float, ...]]
    found = figure.__dict__.setdefault(_PANELS_ATTR, {})
    key = (columns, figure.dpi)
    if key in found:
        return found[key]
    size, aspects = figure.get_size_inches().copy(), [ax.get_aspect() for ax in panels]
    places = [(ax, ax.get_position(original=True).frozen()) for ax in figure.axes]
    rows = math.ceil(len(panels) / columns)
    try:
        for ax in panels:
            ax.set_aspect("auto")  # the layout then sees each label outside the panel
        width = (_LEAST_PANEL + 0.5) * columns + 1
        figure.set_size_inches(width, size[1], forward=False)
        texts = _footer_height(figure) + _wrapped_height(figure)
        height = (_LEAST_PANEL + 0.6) * rows + 1 + texts / figure.dpi
        figure.set_size_inches(width, height, forward=False)
        figure.get_layout_engine().execute(figure)  # type: ignore[union-attr]
        cells = [ax.get_position(original=True) for ax in panels]
        wide = min(cell.width for cell in cells) * figure.bbox.width
        tall = min(cell.height for cell in cells) * figure.bbox.height
        pitch = (cells[0].y0 - cells[-1].y0) * figure.bbox.height / max(rows - 1, 1)
        renderer = figure._get_renderer()  # type: ignore[attr-defined]
        label = max(ax.yaxis.label.get_window_extent(renderer).height for ax in panels)
        row = label + _NOTE_GAP * figure.dpi / 72 - (pitch - tall) if rows > 1 else 0.0
        found[key] = (
            figure.bbox.width - columns * wide,
            figure.bbox.height - texts - rows * tall,
            row,
        )
    finally:
        for ax, aspect in zip(panels, aspects, strict=True):
            ax.set_aspect(aspect)
        for ax, place in places:  # a layout starts from the last one
            ax._set_position(place)
        figure.set_size_inches(size, forward=False)
    return found[key]


def _fit_panels(figure: Figure, panels: list[Any]) -> float:
    """Choose the columns of ``panels`` for the width of ``figure``, and return their height.

    A panel is at least `_LEAST_PANEL` high and wide, or as large as the width of the figure lets
    it be in one column. Its two axes have one scale, so its shape is that of their limits. A panel
    that is much higher than wide takes two times that height, and is narrower.
    """
    _, most = _panel_shape(len(panels))
    least, height = _LEAST_PANEL * figure.dpi, 0.0
    (left, right), (low, high) = panels[0].get_xlim(), panels[0].get_ylim()
    shape = abs((high - low) / (right - left))  # the height of a panel for its width
    wanted = least * max(1, 1 / shape)
    for columns in range(most, 0, -1):
        _stack_panels(figure, panels, columns)
        beside, around, row = _measure_panels(figure, panels, columns)
        width = (figure.bbox.width - beside) / columns
        rows = math.ceil(len(panels) / columns)
        height = around + rows * max(min(min(width, wanted) * shape, 2 * least), row)
        if width >= wanted:
            break
    return height


def _prepare_preview(figure: Figure, *, legend: bool, density: bool) -> None:
    """Make ``figure``, which only a window shows, ready for `_preview_height`.

    With ``legend``, the legend and the texts of the first axes can go under the plot. With
    ``density``, the panels can take fewer columns.

    The writing inside the axes takes no part in the layout. In a narrow window it is wider than
    the axes, and the layout then made the axes narrower to give it room, and again at each draw
    (#662).
    """
    for ax in figure.axes:
        for writing in (*ax.texts, ax.get_legend()):
            if writing is not None:
                writing.set_in_layout(False)
    if legend:
        setattr(figure, _UNDER_ATTR, _UnderThePlot(figure.axes[0]))
        _use_own_layout(figure)
    if density:
        panels = [ax for ax in figure.axes if ax.get_subplotspec()]  # the color bar has none
        setattr(figure, _DENSITY_ATTR, panels)


def _preview_height(figure: Figure, plot: float) -> float:
    """Arrange a preview for its width, and return its least height (#2641), both in pixels.

    It gives the plot ``plot`` pixels, and its texts what they need under it. That is the same
    whether they are there or inside the axes now, so the height never changes back and forth.
    """
    panels = getattr(figure, _DENSITY_ATTR, None)
    if panels:
        plot = max(plot, _fit_panels(figure, panels))
    ratios = figure.axes[0].get_gridspec().get_height_ratios()
    if min(ratios) < max(ratios):
        plot = max(plot, _LEAST_WITH_LOWER_PANEL * figure.dpi)
    height = plot + _footer_height(figure) + _wrapped_height(figure)
    under = getattr(figure, _UNDER_ATTR, None)
    if under is not None:
        was = under.out
        under.put(True)
        height += under.place(0)
        under.put(was)
    return height


def _place_preview_texts(figure: Figure) -> None:
    """Put the texts of a preview under the plot where the axes have no room for them (#2641).

    An axis keeps the ticks of a larger layout, and the colors of a window theme do not reach them.
    So each axis keeps its first tick only, and the draw makes the others from it.
    """
    under = getattr(figure, _UNDER_ATTR, None)
    if under is not None:
        under.put(False)
        figure.get_layout_engine().execute(figure)  # type: ignore[union-attr]
        under.put(not under.has_room())
    elif hasattr(figure, _DENSITY_ATTR):
        # A layout starts from the last one. From that of a wide window, the labels of a small one
        # leave the figure, so each size starts from the grid. The draw lays the panels out again:
        # after one layout, a label still touches a title.
        for ax in getattr(figure, _DENSITY_ATTR):
            ax._set_position(ax.get_subplotspec().get_position(figure))
        figure.get_layout_engine().execute(figure)  # type: ignore[union-attr]
    for axis in (axis for ax in figure.axes for axis in (ax.xaxis, ax.yaxis)):
        for ticks in (axis.majorTicks, axis.minorTicks):
            del ticks[1:]


@contextmanager
def _room_for_the_footer(figure: Figure) -> Iterator[None]:
    """Make ``figure`` higher while its files are written, when its footer needs it (#946).

    The panels keep at least half of the height that the figure has. So a long footer is
    written in full, and a figure with a footer of the usual length keeps its size.
    """
    width, height = figure.get_size_inches()
    needed = height / 2 + (_footer_height(figure) + _wrapped_height(figure)) / figure.dpi
    if needed <= height:
        yield
        return
    figure.set_size_inches(width, needed, forward=False)
    try:
        yield
    finally:
        figure.set_size_inches(width, height, forward=False)


def _add_footer(figure: Figure, *, version: str, created_iso: str, kind: str) -> None:
    """Draw the visible provenance stamp in the figure's bottom margin.

    A figure that shows a footer (`set_figure_footer`) gets the stamp as its last line, so
    the two never overlap. The version is left out of the stamp when the footer names it.
    """
    footer = (getattr(figure, _FOOTER_ATTR, None) or {}).get("shown")
    if footer:
        stamp = f"{kind} · {created_iso}"
        if f"Tether {version}" not in footer:
            stamp = f"Tether {version} · {stamp}"
        _draw_footer(figure, f"{footer}\n{stamp}")
        return
    figure.text(
        0.01,
        0.005,
        f"Tether {version} · {kind}",
        fontsize=6,
        ha="left",
        va="bottom",
        alpha=0.55,
    )
    figure.text(
        0.99,
        0.005,
        created_iso,
        fontsize=6,
        ha="right",
        va="bottom",
        alpha=0.55,
    )
    # The layout does not count a text of the figure, so the axis label would lie on the
    # stamp (#2150): keep a line of 6-point text free under the panels.
    engine = figure.get_layout_engine()
    if isinstance(engine, ConstrainedLayoutEngine):
        line = 0.005 + 8 / (72 * figure.get_figheight())
        engine.set(rect=(0, line, 1, 1 - line))


def _merged_display_parameters(figure: Figure, parameters: dict[str, object]) -> dict[str, object]:
    """The figure's own display record, checked against any the caller passed.

    A ``render_*`` helper records how it drew the data on the figure; the caller may
    repeat it under ``parameters["display"]`` but may not contradict it, or the
    provenance would describe a picture other than the one written.
    """
    drawn = dict(getattr(figure, _DISPLAY_ATTR, None) or {})
    given = parameters.get("display")
    if given is None:
        return drawn
    if not isinstance(given, dict):
        raise ValueError(f"parameters['display'] must be a dict, got {type(given).__name__}")
    clashes = sorted(k for k in given.keys() & drawn.keys() if given[k] != drawn[k])
    if clashes:
        detail = ", ".join(f"{k}: given {given[k]!r}, drawn {drawn[k]!r}" for k in clashes)
        raise ValueError(f"parameters['display'] contradicts how the figure was drawn ({detail})")
    return {**given, **drawn}


def _merged_series(figure: Figure, parameters: dict[str, object]) -> list[dict[str, object]] | None:
    """The figure's per-series records, each merged with what the caller gave for it.

    A ``render_*`` helper given a sequence of series records each one (its label, its
    result type and the parameters the result carries) on the figure. The caller may add
    keys of its own per series under ``parameters["series"]`` (the selection, the levers,
    the frame time), one dict per series in figure order, but may not contradict a key the
    figure recorded. A figure drawn from a bare result records nothing, and the caller's
    ``"series"`` entry, if any, passes through as given.
    """
    drawn = getattr(figure, _SERIES_ATTR, None)
    given = parameters.get("series")
    if drawn is None:
        return None
    if given is None:
        return [dict(record) for record in drawn]
    if not isinstance(given, list | tuple) or len(given) != len(drawn):
        count = len(given) if isinstance(given, list | tuple) else type(given).__name__
        raise ValueError(
            f"parameters['series'] must be a list of one dict per drawn series ({len(drawn)}), "
            f"got {count}"
        )
    merged: list[dict[str, object]] = []
    for k, (extra, record) in enumerate(zip(given, drawn, strict=True)):
        if not isinstance(extra, dict):
            raise ValueError(
                f"parameters['series'][{k}] must be a dict, got {type(extra).__name__}"
            )
        extra = _finite_record(extra)  # a caller's NaN would otherwise reach the file as NaN
        clashes = sorted(key for key in extra.keys() & record.keys() if extra[key] != record[key])
        if clashes:
            raise ValueError(
                f"parameters['series'][{k}] contradicts series {record['label']!r} as drawn "
                f"(keys {', '.join(clashes)})"
            )
        merged.append({**extra, **record})
    return merged


def molecule_identity(molecule_ids: Iterable[str]) -> dict[str, object]:
    """Identify the molecules that a series was read from, as a provenance file does (#2121).

    Equal records identify the same read cohort, not necessarily the same event contributors
    or figure data. A plot can count only the molecules that add to it, and which ones do can
    change with the fit. The order of ``molecule_ids`` does not matter.

    Parameters
    ----------
    molecule_ids : iterable of str
        The ``molecule_id`` of each molecule. An ID given twice counts once.

    Returns
    -------
    dict of str to object
        ``count``, the number of molecules, and ``sha256``, the SHA-256 of the sorted IDs as
        a JSON list with no spaces, in hexadecimal. For at most [`MOLECULE_LIST_LIMIT`][]
        molecules, also ``molecule_ids``, the sorted IDs.

    Examples
    --------
    >>> from tether.analysis.plot_export import molecule_identity
    >>> molecule_identity(["mol-b", "mol-a"]) == molecule_identity(["mol-a", "mol-b"])
    True
    >>> molecule_identity(["mol-b", "mol-a"])["molecule_ids"]
    ['mol-a', 'mol-b']
    """
    ids = sorted(set(molecule_ids))
    text = json.dumps(ids, separators=(",", ":"))
    record: dict[str, object] = {
        "count": len(ids),
        "sha256": hashlib.sha256(text.encode("utf-8")).hexdigest(),
    }
    if len(ids) <= MOLECULE_LIST_LIMIT:
        record["molecule_ids"] = ids
    return record


def export_figure(
    figure: Figure,
    out_stem: str | os.PathLike[str],
    *,
    tether_export: str,
    source: str,
    parameters: dict[str, object],
    title: str | None = None,
    formats: tuple[str, ...] = DEFAULT_PLOT_FORMATS,
    dpi: int = DEFAULT_EXPORT_DPI,
    stamp: bool = True,
    created_utc: str | None = None,
    data_csv: bool = False,
) -> PlotExportResult:
    """Write ``figure`` to a vector PDF, a vector SVG, and a raster PNG, all stamped.

    Parameters
    ----------
    figure : matplotlib.figure.Figure
        The figure to write, usually from one of the ``render_*`` functions.
    out_stem : str or os.PathLike
        The output path with no extension. Each format adds its own extension
        (``<stem>.pdf``, ``<stem>.svg``, ``<stem>.png``). The provenance file is
        ``<stem>.provenance.json``.
    tether_export : str
        The export kind, for example ``"plot:tdp"``. The stamp and the file metadata
        record it. It may not be one of the three project export kinds
        (``"deeplasi-txt"``, ``"molecule-table-csv"``, ``"subset-tether"``), which the
        provenance schema reads as a store export.
    source : str
        The name of the source project or data set, recorded in the provenance file.
    parameters : dict of str to object
        The plot parameters to record, such as the bins, the ranges and the model name.
        This is the *"stamped with provenance and parameters"* record of PRD §7.9. The
        function adds how the ``render_*`` function drew the data (for example the TDP
        ``color_scale``) under ``"display"``, read from the figure itself. A
        ``"display"`` entry given here may repeat that record but not contradict it.
        A figure drawn from a sequence of ``(label, result)`` series adds
        ``"series"``: one record for each series, in figure order, with its ``label``,
        its ``result`` type, the ``parameters`` that result carries and its ``display``
        record. To record more for each series (the selection, its levers, its frame
        time, the [`molecule_identity`][] of its molecules), pass ``parameters["series"]``
        as one dict per series in a list or tuple.
        Each dict is merged into the record of its series and may not contradict it.
        A figure drawn from a bare result that carries its own analysis provenance (the
        successive-frame cloud) adds it under ``"analysis"``; a ``parameters["analysis"]``
        given here may repeat it but not contradict it.
        A figure with a footer ([`set_figure_footer`][]) adds ``"footer"``: the ``default``
        text and the text ``shown``, which is ``None`` for a hidden footer. Each data table
        shows the default text.
        A figure drawn from a stored fit adds ``"parity_evidence"``: for each model type,
        the check that its family cites or the mark ``"no parity evidence"``
        ([`tether.analysis.capabilities`][]). Each data table shows it too.
    title : str or None, optional
        The title in the document metadata. The default ``None`` uses
        ``tether_export``.
    formats : tuple of str, optional
        The formats to write, a subset of ``("pdf", "svg", "png")``. The default
        [`DEFAULT_PLOT_FORMATS`][] writes all three.
    dpi : int, optional
        The resolution in dots per inch for PNG and rasterized content within PDF or SVG.
        The default is [`DEFAULT_EXPORT_DPI`][] (200 dots per inch).
    stamp : bool, optional
        Whether to draw the visible provenance stamp on the figure: the Tether version, the
        export kind and the time. The default is ``True``. On a figure with a footer
        ([`set_figure_footer`][]) the stamp is the last line of the footer in the files, and
        the figure itself does not change.
    created_utc : str or None, optional
        A fixed ISO-8601 UTC timestamp for the stamp. With it, the export of a freshly
        rendered, equal figure gives the same files again. Export each figure once: with
        ``stamp=True`` a figure that shows no footer gets one more stamp from each call, so
        a second export of the same figure differs. The default ``None`` uses the current time.
    data_csv : bool, optional
        Whether to also write the numbers behind the figure (#661): the main table to
        ``<stem>.csv`` and each further table (a model curve, fit parameters, a density
        surface) to ``<stem>.<name>.csv``, from the result the ``render_*`` function
        drew. Each file starts with ``#`` lines naming the Tether version, the plot kind,
        the provenance file, the source, the selection and each column's unit, and the
        provenance file lists the tables under ``"data_tables"``. The figure files are
        the same with or without it. The default is ``False``.

    Returns
    -------
    PlotExportResult
        The stem, the map of each format to the path written, the path of the
        provenance file, and the map of each data table to the CSV file written.

    Raises
    ------
    ValueError
        If ``formats`` is empty or names a format other than ``"pdf"``, ``"svg"`` or
        ``"png"``. A non-``None`` ``parameters["display"]`` value must be a dict and
        agree with the figure. For a named-series figure, ``parameters["series"]``
        must be ``None`` or a list or tuple with one dict per drawn series.
        Each dict must agree with that series as drawn. A ``parameters["analysis"]``
        must agree with the analysis provenance the figure records, and a
        ``parameters["parity_evidence"]`` with the fits it was drawn from.
        ``data_csv=True`` needs a figure drawn by a ``render_*`` function.
        ``tether_export`` may not name a project export kind.

    Examples
    --------
    >>> import tempfile
    >>> from pathlib import Path
    >>> import numpy as np
    >>> from tether.analysis.histogram import apparent_e_histogram
    >>> from tether.analysis.plot_export import export_figure, render_histogram1d
    >>> fig = render_histogram1d(apparent_e_histogram(np.array([0.2, 0.3, 0.7, 0.8])))
    >>> with tempfile.TemporaryDirectory() as tmp:
    ...     result = export_figure(
    ...         fig,
    ...         Path(tmp) / "a1",
    ...         tether_export="plot:a1",
    ...         source="demo",
    ...         parameters={"bins": 50},
    ...         created_utc="2026-01-01T00:00:00+00:00",
    ...     )
    ...     print(result.formats, result.provenance_path.name)
    ('pdf', 'svg', 'png') a1.provenance.json
    """
    if tether_export in _STORE_EXPORT_KINDS:
        raise ValueError(
            f"tether_export {tether_export!r} names a project export, not a figure; "
            'use a figure kind such as "plot:tdp"'
        )
    unknown = set(formats) - set(DEFAULT_PLOT_FORMATS)
    if unknown:
        raise ValueError(
            f"unknown plot export format(s) {sorted(unknown)}; expected a subset of "
            f"{list(DEFAULT_PLOT_FORMATS)}"
        )
    if not formats:
        raise ValueError("at least one export format is required")
    plotted = getattr(figure, _PLOTTED_ATTR, None)
    if data_csv and not isinstance(plotted, PlottedData):
        raise ValueError(
            "data_csv needs a figure drawn by a render_* helper, which records the result "
            "it drew; this figure carries no such record"
        )

    display = _merged_display_parameters(figure, parameters)
    series = _merged_series(figure, parameters)
    if series is None and "series" in parameters:
        # A bare-result figure passes the caller's series entry through; it is held to
        # the same strict-JSON rule as the records a figure makes.
        parameters = {**parameters, "series": _finite(parameters["series"])}
    analysis = getattr(figure, _ANALYSIS_ATTR, None)
    if analysis is not None:
        given = parameters.get("analysis")
        if given is not None and _finite(given) != analysis:
            raise ValueError(
                "parameters['analysis'] contradicts the analysis provenance of the result drawn"
            )
        parameters = {**parameters, "analysis": copy.deepcopy(analysis)}
    parameters = _with_parity_evidence(parameters, plotted)
    footer = getattr(figure, _FOOTER_ATTR, None)
    if footer is not None:
        if parameters.get("footer", footer) != footer:
            raise ValueError("parameters['footer'] contradicts the footer of the figure")
        parameters = {**parameters, "footer": dict(footer)}

    stem = Path(out_stem)
    version = _app_version()
    created_iso, created = _resolve_created(created_utc)
    kind = tether_export
    doc_title = title if title is not None else tether_export

    paths: dict[str, Path] = {}
    try:
        if stamp:
            _add_footer(figure, version=version, created_iso=created_iso, kind=kind)
        with rc_context({"svg.hashsalt": _SVG_HASHSALT}), _room_for_the_footer(figure):
            for fmt in DEFAULT_PLOT_FORMATS:
                if fmt not in formats:
                    continue
                out_path = stem.with_name(stem.name + f".{fmt}")
                figure.savefig(
                    out_path,
                    format=fmt,
                    dpi=dpi,
                    metadata=_embedded_metadata(
                        fmt,
                        title=doc_title,
                        kind=kind,
                        version=version,
                        created_iso=created_iso,
                        created=created,
                    ),
                )
                paths[fmt] = out_path
    finally:
        if footer is not None and stamp:
            _draw_footer(figure, footer["shown"] or "")  # the stamp is of these files alone

    data_paths: dict[str, Path] = {}
    if data_csv:
        data_paths = _write_figure_data(
            stem,
            plotted,  # type: ignore[arg-type]
            version=version,
            kind=kind,
            created_iso=created_iso,
            source=source,
            parameters=parameters,
            series=series,
            footer=None if footer is None else footer["default"],
        )

    provenance = write_provenance_sidecar(
        stem,
        tether_export=tether_export,
        source=source,
        parameters={
            **parameters,
            **({"display": display} if display else {}),
            **({"series": series} if series is not None else {}),
            "formats": [f for f in DEFAULT_PLOT_FORMATS if f in formats],
            "dpi": int(dpi),
            "outputs": {f: p.name for f, p in paths.items()},
            **({"data_tables": {n: p.name for n, p in data_paths.items()}} if data_csv else {}),
        },
        created_utc=created_iso,
    )
    return PlotExportResult(
        stem=stem,
        paths=paths,
        provenance_path=provenance,
        formats=tuple(f for f in DEFAULT_PLOT_FORMATS if f in formats),
        data_paths=data_paths,
    )


def _write_figure_data(
    stem: Path,
    plotted: PlottedData,
    *,
    version: str,
    kind: str,
    created_iso: str,
    source: str,
    parameters: dict[str, object],
    series: list[dict[str, object]] | None,
    footer: str | None,
) -> dict[str, Path]:
    """Write the data tables of a figure, each headed so that a file found alone traces back.

    The header names the provenance file the same call writes, so the CSV and the JSON
    agree by construction.
    """
    header: list[tuple[str, object]] = [
        ("tether_version", version),
        ("plot", kind),
        ("provenance", stem.name + ".provenance.json"),
        ("created_utc", created_iso),
        ("source", source),
        ("selection", json.dumps(_finite(parameters.get("selection")))),
    ]
    for k, record in enumerate(series or []):
        entry = {"label": record["label"]}
        for name in ("selection", "model"):
            if name in record:
                entry[name] = record[name]
        header.append((f"series {k + 1}", entry))
    if "parity_evidence" in parameters:
        header.append(("parity_evidence", parameters["parity_evidence"]))
    if footer is not None:
        header.append(("footer", footer))
    return write_data_tables(stem, data_tables(plotted), header=header)


def _new_figure(figsize: tuple[float, float] | None) -> Figure:
    """A constrained-layout `Figure` (no pyplot, so no GUI backend)."""
    return Figure(figsize=figsize or DEFAULT_FIGSIZE, layout="constrained")


def _bin_centers(edges: np.ndarray) -> np.ndarray:
    edges = np.asarray(edges, dtype="float64")
    return 0.5 * (edges[:-1] + edges[1:])


# ------------------------------------------------------------ several series (#371)


def _as_series(data: object, types: tuple[type, ...], what: str) -> list[tuple[str, Any]] | None:
    """``data`` as a validated list of ``(label, result)`` pairs, or ``None`` when bare.

    A bare result (an instance of ``types``) is ``None``, so the caller draws it exactly as
    before. Anything else must be a non-empty ordered sequence of pairs whose labels are
    distinct non-empty strings and whose results are instances of ``types``.
    """
    if isinstance(data, types):
        return None
    if isinstance(data, str | bytes) or not isinstance(data, Sequence):
        raise TypeError(
            f"expected a {what} or an ordered sequence of (label, {what}) pairs, "
            f"got {type(data).__name__}"
        )
    series = list(data)
    if not series:
        raise ValueError("at least one series is required")
    seen: set[str] = set()
    for i, item in enumerate(series):
        if not (isinstance(item, tuple) and len(item) == 2):
            raise TypeError(f"series {i} must be a (label, {what}) pair, got {type(item).__name__}")
        label, result = item
        if not isinstance(label, str) or not label.strip():
            raise ValueError(f"series {i} needs a non-empty string label, got {label!r}")
        if label in seen:
            raise ValueError(f"two series are labelled {label!r}; each series needs its own label")
        if not isinstance(result, types):
            raise TypeError(f"series {label!r} is a {type(result).__name__}, not a {what}")
        seen.add(label)
    return series


def _aligned(given: object, n: int, kind: type, what: str, *, bare: bool) -> list[Any]:
    """A per-series companion argument (an overlay, a cloud) as one entry per series.

    ``None`` is ``None`` for every series. A single ``kind`` belongs to one series only, so
    it is accepted for a bare result or a one-series sequence. Otherwise ``given`` must be
    a sequence of ``n`` entries, each a ``kind`` or ``None``.
    """
    if given is None:
        return [None] * n
    if isinstance(given, kind):
        if n == 1:
            return [given]
        raise ValueError(
            f"one {what} cannot belong to {n} series; pass a sequence of one {what} "
            "(or None) per series, in series order"
        )
    if bare or isinstance(given, str | bytes) or not isinstance(given, Sequence):
        raise TypeError(f"{what} must be a {kind.__name__} or None, got {type(given).__name__}")
    entries = list(given)
    if len(entries) != n:
        raise ValueError(f"{len(entries)} {what}s were given for {n} series; give one per series")
    for i, entry in enumerate(entries):
        if entry is not None and not isinstance(entry, kind):
            raise TypeError(
                f"{what} {i} must be a {kind.__name__} or None, got {type(entry).__name__}"
            )
    return entries


def _same(a: object, b: object) -> bool:
    """Whether two grid values are identical (arrays element for element, no tolerance)."""
    if isinstance(a, np.ndarray) or isinstance(b, np.ndarray):
        a_arr, b_arr = np.asarray(a), np.asarray(b)
        return a_arr.shape == b_arr.shape and bool(np.array_equal(a_arr, b_arr))
    return a == b


def _shown(value: object) -> str:
    """A grid value as the refusal message names it."""
    if isinstance(value, np.ndarray):
        flat = np.asarray(value).ravel()
        if flat.size == 0:
            return "no values"
        return f"{flat.size} values from {flat[0]:g} to {flat[-1]:g}"
    return repr(value)


def _difference(name: str, ours: object, theirs: object) -> str:
    """How one grid value differs from the first series', as the refusal states it.

    Two arrays of one shape are told apart by their first unequal entry, since a summary
    of their size and ends can read the same for both; anything else by its summary. The
    entries are written in full (``repr``), because a shortened form can print two
    unequal values alike.
    """
    if isinstance(ours, np.ndarray) and isinstance(theirs, np.ndarray):
        a, b = np.asarray(ours), np.asarray(theirs)
        if a.shape == b.shape:
            index = tuple(int(i) for i in np.argwhere(a != b)[0])
            at = index[0] if len(index) == 1 else index
            return f"{name} has {b[index].item()!r} at index {at}, not {a[index].item()!r}"
    return f"{name} is {_shown(theirs)}, not {_shown(ours)}"


#: A grid key: the name a refusal gives it, and how to read it off a result.
_GridKey = tuple[str, Callable[[Any], object]]


def _require_shared_grid(series: Sequence[tuple[str, Any]], keys: Sequence[_GridKey]) -> None:
    """Refuse two series that are not on one grid; never resample either.

    Every series is compared with the first. The first key that differs is named with
    both values, so the reason says what to change.
    """
    first_label, first = series[0]
    for label, result in series[1:]:
        for name, read in keys:
            ours, theirs = read(first), read(result)
            if not _same(ours, theirs):
                raise ValueError(
                    f"series {label!r} is not on the grid of series {first_label!r}: its "
                    f"{_difference(name, ours, theirs)}. Series on one figure "
                    "must share their grid, and Tether does not resample one onto another"
                )


def _range(value: tuple[float, float]) -> tuple[float, float]:
    """A ``(low, high)`` range as plain floats, so a NumPy and a Python pair compare equal."""
    low, high = value
    return float(low), float(high)


#: The marker `_parameter_value` returns for a field that is data, not a parameter.
_SKIP = object()


def _finite(value: object) -> object:
    """``value`` with every NaN or infinity, at any depth of a list or dict, set to ``None``.

    A result may carry a non-finite parameter on purpose (the ``alpha`` of an empty alpha
    shape, the parameters of a failed fit). JSON has no token for it, and a provenance
    file must stay readable by a strict JSON reader, so it is recorded as ``null``.
    """
    if isinstance(value, dict):
        return {key: _finite(v) for key, v in value.items()}
    if isinstance(value, list | tuple):
        return [_finite(v) for v in value]
    if isinstance(value, np.generic):
        return _finite(value.item())
    if isinstance(value, float) and not math.isfinite(value):
        return None
    return value


def _finite_record(record: dict[Any, object]) -> dict[Any, object]:
    """A caller's per-series dict with every non-finite value, at any depth, set to ``None``."""
    return {key: _finite(value) for key, value in record.items()}


def _parameter_value(name: str, value: object) -> object:
    """``value`` as a provenance entry, or `_SKIP` when it is data rather than a parameter."""
    if value is None or isinstance(value, bool | str):
        return value
    if isinstance(value, np.generic):
        return _finite(value.item())
    if isinstance(value, int | float):
        return _finite(value)
    if isinstance(value, np.ndarray):
        return _finite(np.asarray(value).tolist()) if name in _PARAMETER_ARRAYS else _SKIP
    if is_dataclass(value) and not isinstance(value, type):
        return _result_parameters(value)
    if isinstance(value, tuple) and all(
        isinstance(v, bool | str | int | float | np.generic) for v in value
    ):
        return _finite([v.item() if isinstance(v, np.generic) else v for v in value])
    return _SKIP


def _result_parameters(result: object) -> dict[str, object]:
    """The parameters a result carries: its scalars, ranges and grid, never its data.

    A nested result (the histogram of a bootstrap, the fit of a dwell analysis) is
    recorded as its own dict. A per-condition overlay also names its conditions and their
    molecule counts, which it holds only inside its histograms.
    """
    out: dict[str, object] = {}
    for f in fields(result):  # type: ignore[arg-type]
        entry = _parameter_value(f.name, getattr(result, f.name))
        if entry is not _SKIP:
            out[f.name] = entry
    if isinstance(result, PerConditionHistograms):
        out["condition_ids"] = list(result.condition_ids)
        out["molecule_counts"] = dict(result.molecule_counts)
    return out


def _record_series(
    figure: Figure,
    series: Sequence[tuple[str, Any]],
    *,
    display: Sequence[dict[str, object]] | None = None,
    companions: Sequence[dict[str, object]] | None = None,
) -> None:
    """Record each drawn series on ``figure`` for `export_figure` (``parameters.series``).

    ``display`` gives each series' colour and line style, or its panel. Without it the
    figure is a one-series sequence drawn as the bare result, in that result's own
    colours, and its record says so (``{"as_bare_result": True}``).
    """
    records: list[dict[str, object]] = []
    for k, (label, result) in enumerate(series):
        record: dict[str, object] = {
            "label": label,
            "result": type(result).__name__,
            "parameters": _result_parameters(result),
        }
        if companions is not None and companions[k]:
            record.update(companions[k])
        record["display"] = {"as_bare_result": True} if display is None else dict(display[k])
        records.append(record)
    setattr(figure, _SERIES_ATTR, records)


def _series_marker(index: int) -> str:
    """The point marker of series ``index``: it steps with the line style, never the colour.

    A series drawn as points alone has no line to show its style, so its marker carries
    the style slot instead, and series 5 is never drawn like series 1.
    """
    n_colors = len(SERIES_COLORS)
    return _SERIES_MARKERS[(index % (n_colors * len(SERIES_LINESTYLES))) // n_colors]


def _set_display(figure: Figure, **entries: object) -> None:
    """Add ``entries`` to the figure's display record (see `_DISPLAY_ATTR`)."""
    setattr(figure, _DISPLAY_ATTR, {**(getattr(figure, _DISPLAY_ATTR, None) or {}), **entries})


def _overlay_style(k: int) -> dict[str, object]:
    """The display record of the ``k``-th overlaid series (its colour and line style)."""
    style = series_style(k)
    return {"color": style.color, "linestyle": style.linestyle}


def _drawn(label: str) -> str:
    r"""A series label as it is drawn: literal text, never Matplotlib math text.

    A label is the caller's name for a selection, so a ``$`` in it is a character, not
    the start of math: ``$\unknown$`` would otherwise be parsed as math text and fail
    when the figure is saved. Each ``$`` is escaped, which Matplotlib draws as a plain
    dollar sign both in plain text and beside intended math such as a fit's ``$R^2$``.
    The provenance keeps the label as given.
    """
    return label.replace("$", r"\$")


def _labelled(label: str, n_molecules: int | None, n_uncorrected: int = 0) -> str:
    """A legend entry: the series label and, when known, its molecule count.

    A corrected histogram that left molecules out for want of a valid correction says how
    many beside its ``N`` (#362), so a smaller count is never unexplained.
    """
    if n_molecules is None:
        return _drawn(label)
    if n_uncorrected:
        return f"{_drawn(label)} (N = {n_molecules}; {_uncorrected_note(n_uncorrected)})"
    return f"{_drawn(label)} (N = {n_molecules})"


#: The x-axis label of a 1-D FRET-efficiency histogram, by the E it holds (#362).
_E_AXIS_LABELS: dict[str, str] = {
    "apparent": "Apparent FRET efficiency $E$",
    "corrected": "Corrected FRET efficiency $E$",
}


def _e_axis_label(hist: Histogram1D) -> str:
    """The x label of ``hist``: it names the FRET efficiency the histogram holds."""
    return _E_AXIS_LABELS[hist.efficiency]


def _uncorrected_note(n: int) -> str:
    """The words for the molecules a corrected histogram left out: no valid correction."""
    return f"{n} molecule{'s' if n != 1 else ''} without a valid correction left out"


def _series_legend(ax: Any, handles: list[Any], **kwargs: Any) -> None:
    """Draw a legend of exactly ``handles``, under the labels they were drawn with.

    Matplotlib's automatic legend leaves out every artist whose label starts with an
    underscore, which would drop a series a caller named ``_control`` while its curve is
    still drawn. The handles are passed explicitly, in drawing order, so every series
    keeps its entry under the name the caller gave it.
    """
    ax.legend(handles=handles, labels=[h.get_label() for h in handles], **kwargs)


def _panel_shape(n: int) -> tuple[int, int]:
    """``(rows, columns)`` of a near-square grid of ``n`` small multiples."""
    cols = math.ceil(math.sqrt(n))
    return math.ceil(n / cols), cols


def _panels(figure: Figure, n: int, *, sharey: bool = True) -> list[Any]:
    """``n`` small-multiple axes in reading order, sharing their axes; spare cells removed."""
    rows, cols = _panel_shape(n)
    grid = figure.subplots(rows, cols, sharex=True, sharey=sharey, squeeze=False).ravel()
    for spare in grid[n:]:
        spare.remove()
    return list(grid[:n])


def _panels_figsize(figsize: tuple[float, float] | None, n: int) -> tuple[float, float]:
    """The caller's ``figsize``, else one that gives each small multiple a readable panel."""
    if figsize is not None:
        return figsize
    rows, cols = _panel_shape(n)
    return (4.2 * cols + 1.2, 3.6 * rows + 0.6)


def _shared_norm(arrays: Sequence[np.ndarray]) -> Normalize:
    """One linear colour scale over every panel, so a colour means one value on all."""
    finite = [a[np.isfinite(a)] for a in arrays]
    values = np.concatenate([f.ravel() for f in finite]) if finite else np.empty(0)
    if values.size == 0:
        return Normalize(vmin=0.0, vmax=1.0)
    return Normalize(vmin=float(values.min()), vmax=float(values.max()))


def _small_multiples_display(
    figure: Figure, n: int, *, color_scale: bool = True
) -> list[dict[str, object]]:
    """Mark ``figure`` as small multiples and return each series' panel record.

    ``color_scale`` says the panels share one colour scale (every heatmap and raster
    does); panels without one, the per-condition overlay or clouds with no density
    surface, record none.
    """
    entries: dict[str, object] = {"series_layout": "small_multiples"}
    if color_scale:
        entries["series_color_scale"] = "shared"
    _set_display(figure, **entries)
    return [{"panel": k} for k in range(n)]


def _overlay_display(figure: Figure, n: int) -> list[dict[str, object]]:
    """Mark ``figure`` as an overlay drawn with the cycle and return each series' style."""
    _set_display(figure, series_layout="overlay", series_cycle=SERIES_COLOR_CYCLE)
    return [_overlay_style(k) for k in range(n)]


@_records_plotted
def render_histogram1d(
    hist: Histogram1D
    | HistogramBootstrapCI
    | Sequence[tuple[str, Histogram1D | HistogramBootstrapCI]],
    *,
    overlay: ModelGaussianOverlay | Sequence[ModelGaussianOverlay | None] | None = None,
    title: str = "FRET-efficiency histogram",
    figsize: tuple[float, float] | None = None,
) -> Figure:
    """Render the A1 1-D population FRET-efficiency histogram (Appendix C A1).

    The x axis names the E the histograms hold, apparent or corrected (#362), and series
    that hold different ones are refused: one figure never mixes the two. A corrected
    histogram that left molecules out for want of a valid correction says how many on the
    plot, beside its ``N``.

    **Several series** are overlaid on one axis. Each is an unfilled step outline in its
    [`series_style`][], labeled with its label and, when it is known, ``N``, and a
    bootstrap band is shaded in the series color. The model overlay of a series is
    drawn as its total only, dotted in the series color. The per-state components are
    left out, because their state colors would read as more series.

    Parameters
    ----------
    hist : Histogram1D or HistogramBootstrapCI, or sequence of (str, histogram)
        The histogram to draw: a bare
        [`Histogram1D`][tether.analysis.histogram.Histogram1D], or a
        [`HistogramBootstrapCI`][tether.analysis.histogram.HistogramBootstrapCI], whose
        per-bin percentile band is drawn as a shaded region. Or an ordered sequence of
        ``(label, histogram)`` series: a one-series sequence draws the same figure as
        the bare histogram. FRET efficiency, apparent or corrected, is unitless.
    overlay : ModelGaussianOverlay or None, or sequence of them, optional
        A [`ModelGaussianOverlay`][tether.analysis.histogram.ModelGaussianOverlay] to draw
        over the histogram: the Gaussian of each state of the idealized model, and their
        sum. With a series sequence, pass one overlay (or ``None``) per series,
        in series order. The default ``None`` draws no overlay.
    title : str, optional
        The axes title. The default is ``"FRET-efficiency histogram"``.
    figsize : tuple of float or None, optional
        The figure size ``(width, height)``, in inches. The default ``None`` uses
        [`DEFAULT_FIGSIZE`][] (6.4 by 4.8 inches).

    Returns
    -------
    matplotlib.figure.Figure
        A bare figure: it carries no provenance stamp, and no file is written. Pass it to
        [`export_figure`][] to stamp it and write it.

    Raises
    ------
    ValueError
        If the series sequence is empty, a label is blank, repeated or not a string, or
        bin edges, value ranges, or density normalization differ. An overlay sequence
        must have one entry per series. One overlay cannot serve several series. A model
        overlay is refused on a corrected-E histogram: its states were fitted on apparent E.
    TypeError
        If ``hist`` is neither a histogram nor an ordered sequence of ``(label, histogram)``
        pairs, or ``overlay`` is outside the types described above.

    Examples
    --------
    >>> import numpy as np
    >>> from tether.analysis.histogram import apparent_e_histogram
    >>> from tether.analysis.plot_export import render_histogram1d
    >>> hist = apparent_e_histogram(np.array([0.2, 0.3, 0.3, 0.7, 0.8]))
    >>> fig = render_histogram1d(hist)
    >>> len(fig.axes)
    1
    >>> other = apparent_e_histogram(np.array([0.6, 0.7, 0.7, 0.8]))
    >>> fig = render_histogram1d([("before", hist), ("after", other)])
    >>> [text.get_text() for text in fig.axes[0].get_legend().get_texts()]
    ['before', 'after']
    """
    series = _as_series(
        hist, (Histogram1D, HistogramBootstrapCI), "Histogram1D or HistogramBootstrapCI"
    )
    overlays = _aligned(
        overlay,
        1 if series is None else len(series),
        ModelGaussianOverlay,
        "overlay",
        bare=series is None,
    )
    _refuse_corrected_overlay([hist] if series is None else [h for _, h in series], overlays)  # type: ignore[list-item]
    if series is None or len(series) == 1:
        one = hist if series is None else series[0][1]
        fig = _one_histogram1d(one, overlay=overlays[0], title=title, figsize=figsize)  # type: ignore[arg-type]
        if series is not None:
            _record_series(fig, series, companions=_overlay_records(overlays))
        return fig
    bases = [
        (label, h.histogram if isinstance(h, HistogramBootstrapCI) else h) for label, h in series
    ]
    _require_shared_grid(
        bases,
        (
            ("bin edges", lambda h: h.bin_edges),
            ("value range", lambda h: _range(h.value_range)),
            ("density normalization", lambda h: h.density),
            # One figure never mixes apparent and corrected E (PRD §7.2, #362).
            ("FRET efficiency", lambda h: h.efficiency),
        ),
    )
    fig = _new_figure(figsize)
    ax = fig.add_subplot()
    handles: list[Any] = []
    for k, ((label, h), (_, base), model) in enumerate(zip(series, bases, overlays, strict=True)):
        style = series_style(k)
        edges = np.asarray(base.bin_edges, dtype="float64")
        handle = ax.stairs(
            np.asarray(base.counts, dtype="float64"),
            edges,
            fill=False,
            color=style.color,
            linestyle=style.linestyle,
            lw=1.5,
            label=_labelled(label, base.n_molecules, base.n_uncorrected),
        )
        handles.append(handle)
        if isinstance(h, HistogramBootstrapCI):
            band = ax.fill_between(
                _bin_centers(edges),
                np.asarray(h.ci_low, dtype="float64"),
                np.asarray(h.ci_high, dtype="float64"),
                step="mid",
                color=style.color,
                alpha=0.2,
                linewidth=0,
                label=f"{_drawn(label)}: {h.ci_level:.0%} CI",
            )
            handles.append(band)
        if model is not None:
            (line,) = ax.plot(
                np.asarray(model.x, dtype="float64"),
                np.asarray(model.total, dtype="float64"),
                color=style.color,
                lw=1.0,
                ls=(0, (1, 1)),
                label=f"{_drawn(label)}: model",
            )
            handles.append(line)
    first = bases[0][1]
    ax.set_xlim(first.value_range)
    ax.set_xlabel(_e_axis_label(first))
    ax.set_ylabel("Density" if first.density else "Counts")
    ax.set_title(title)
    _note_molecule_bands(ax, [h for _, h in series])
    _series_legend(ax, handles, loc="upper left", fontsize=8, frameon=False)
    _record_series(
        fig,
        series,
        display=_overlay_display(fig, len(series)),
        companions=_overlay_records(overlays),
    )
    return fig


def _refuse_corrected_overlay(
    hists: Sequence[Histogram1D | HistogramBootstrapCI],
    overlays: Sequence[ModelGaussianOverlay | None],
) -> None:
    """Refuse a model overlay on a corrected-E histogram (PRD §7.2, #362).

    The overlay is the idealized model's state Gaussians, fitted on apparent E: drawn on a
    corrected-E axis it would mix the two in one figure.
    """
    for h, model in zip(hists, overlays, strict=True):
        base = h.histogram if isinstance(h, HistogramBootstrapCI) else h
        if model is not None and base.efficiency == "corrected":
            raise ValueError(
                "a model overlay cannot be drawn on a corrected-E histogram: "
                "the model's states were fitted on apparent E"
            )


#: The font size of the lines under a title, and the height of one of them, in points.
_NOTE_SIZE, _NOTE_LINE = 7.0, 10.5
#: The distance from the axes to the lowest of these lines, in points.
_NOTE_GAP = 3


def _note_under_title(ax: Any, lines: Iterable[str]) -> None:
    """Add small ``lines`` between the title and the axes, where they cover no data.

    They wrap at the width of the figure and stay inside it (`_FigureLayout`).
    """
    lines = list(lines)
    if not lines:
        return
    note = next((t for t in ax.texts if isinstance(t, _NoteText)), None)
    if note is None:
        note = ax.annotate(
            "",
            xy=(0.5, 1.0),
            xycoords="axes fraction",
            xytext=(0, _NOTE_GAP),
            textcoords="offset points",
            ha="center",
            va="bottom",
            fontsize=_NOTE_SIZE,
            wrap=True,
            in_layout=False,  # the title keeps the room, and a long line must not narrow the axes
        )
        note.__class__ = _NoteText
        _use_own_layout(ax.figure)
    else:
        lines = [*note.get_text().split("\n"), *lines]
    note.set_text("\n".join(lines))
    ax.set_title(ax.get_title(), pad=6.0 + _NOTE_LINE * len(lines))


def _note_fits(figure: Figure, ax: Any, fits: Sequence[LayerFit]) -> None:
    """Name the fit of each series under the title of ``ax``, or of the figure of several panels.

    A panel is too narrow for the lines, and those of two panels would touch (#2225).
    """
    lines = [_drawn(line) for line in fit_lines(fits)]
    title = figure._suptitle  # type: ignore[attr-defined]
    if title is None:
        _note_under_title(ax, lines)
        note = next(t for t in ax.texts if isinstance(t, _NoteText))
        note.fit_lines = len(lines)
        return
    text = figure.text(0.5, 1, "\n".join(lines), ha="center", va="top", wrap=True)
    text.set_fontsize(_NOTE_SIZE)
    text.__class__ = _FitText
    title.__class__ = _TitleOverFits
    title.fits = text
    _use_own_layout(figure)


def _note_molecule_bands(ax: Any, hists: Iterable[Histogram1D | HistogramBootstrapCI]) -> None:
    """Say what a bootstrap band is an interval of: it knows nothing of replicates (ADR-0180)."""
    levels = dict.fromkeys(h.ci_level for h in hists if isinstance(h, HistogramBootstrapCI))
    if levels:
        said = ", ".join(f"{level:.0%}" for level in levels)
        _note_under_title(ax, [f"Pointwise {said} CI of molecules (technical variation only)"])


def _overlay_records(overlays: Sequence[ModelGaussianOverlay | None]) -> list[dict[str, object]]:
    """The model overlay of each series, as its provenance record (``None`` when none).

    A series drawn without a model still records ``overlay: None``, so a caller key
    claiming a model that was never drawn contradicts the figure and is refused.
    """
    return [{"overlay": None if o is None else _result_parameters(o)} for o in overlays]


def _one_histogram1d(
    hist: Histogram1D | HistogramBootstrapCI,
    *,
    overlay: ModelGaussianOverlay | None = None,
    title: str = "FRET-efficiency histogram",
    figsize: tuple[float, float] | None = None,
) -> Figure:
    """Draw a single result, the figure ``render_histogram1d`` has always drawn."""
    if isinstance(hist, HistogramBootstrapCI):
        ci = hist
        base = hist.histogram
    else:
        ci = None
        base = hist
    edges = np.asarray(base.bin_edges, dtype="float64")
    counts = np.asarray(base.counts, dtype="float64")
    centers = _bin_centers(edges)

    fig = _new_figure(figsize)
    ax = fig.add_subplot()
    ax.stairs(counts, edges, fill=True, color="#4c72b0", alpha=0.7, label="histogram")
    if ci is not None:
        ax.fill_between(
            centers,
            np.asarray(ci.ci_low, dtype="float64"),
            np.asarray(ci.ci_high, dtype="float64"),
            step="mid",
            color="#4c72b0",
            alpha=0.25,
            linewidth=0,
            label=f"{ci.ci_level:.0%} CI",
        )
    if overlay is not None:
        x = np.asarray(overlay.x, dtype="float64")
        ax.plot(x, np.asarray(overlay.total, dtype="float64"), color="k", lw=1.5, label="model")
        components = np.asarray(overlay.components, dtype="float64")
        for k in range(components.shape[0]):
            ax.plot(
                x,
                components[k],
                color=_STATE_COLORS[k % len(_STATE_COLORS)],
                lw=1.0,
                ls="--",
                alpha=0.8,
            )
    ax.set_xlim(base.value_range)
    ax.set_xlabel(_e_axis_label(base))
    ax.set_ylabel("Density" if base.density else "Counts")
    ax.set_title(title)
    if ci is not None:
        _note_molecule_bands(ax, [ci])
    n_mol = base.n_molecules
    if n_mol is not None:
        ax.annotate(
            f"N = {n_mol}",
            xy=(0.97, 0.95),
            xycoords="axes fraction",
            ha="right",
            va="top",
            fontsize=9,
        )
    if base.n_uncorrected:
        # A corrected histogram says on the plot whom it left out (#362): those molecules
        # carry no valid correction, and their apparent E is never pooled in.
        ax.annotate(
            _uncorrected_note(base.n_uncorrected),
            xy=(0.97, 0.89),
            xycoords="axes fraction",
            ha="right",
            va="top",
            fontsize=8,
        )
    ax.legend(loc="upper left", fontsize=8, frameon=False)
    return fig


@_records_plotted
def render_histogram2d(
    hist: Histogram2D | Sequence[tuple[str, Histogram2D]],
    *,
    title: str = "Time-vs-signal heatmap",
    figsize: tuple[float, float] | None = None,
) -> Figure:
    """Render the A2 2-D time-vs-signal occupancy heatmap (Appendix C A2).

    **Several series** are drawn as small multiples, one panel per series in series
    order, each titled with its label: one heatmap drawn over another hides both. The
    panels share their axes and one color scale, so a color means the same value in
    every panel, and one color bar serves them all.

    Parameters
    ----------
    hist : Histogram2D or sequence of (str, Histogram2D)
        The heatmap to draw, from
        [`time_signal_histogram2d`][tether.analysis.histogram.time_signal_histogram2d] or
        [`population_time_signal_histogram2d`][tether.analysis.histogram.population_time_signal_histogram2d],
        or an ordered sequence of ``(label, heatmap)`` series. A one-series sequence
        draws the same figure as the bare heatmap. The time axis is drawn in seconds
        when its ``time_dt`` (seconds per frame) is not ``1.0``, and in frames
        otherwise. Apparent FRET efficiency is unitless.
    title : str, optional
        The axes title, or for several series the figure title above the panels. The
        default is ``"Time-vs-signal heatmap"``.
    figsize : tuple of float or None, optional
        The figure size ``(width, height)``, in inches. The default ``None`` uses
        [`DEFAULT_FIGSIZE`][] (6.4 by 4.8 inches) for one heatmap, and a size that fits
        the panels for several series.

    Returns
    -------
    matplotlib.figure.Figure
        A bare figure: it carries no provenance stamp, and no file is written. Pass it to
        [`export_figure`][] to stamp it and write it. The figure has the heatmap axes (one
        per series) and one color bar.

    Raises
    ------
    ValueError
        If ``hist`` is an empty sequence, or a series label is empty or used twice, or if
        two series differ in their time or signal bin edges, frame time, signal range or
        density normalization.
    TypeError
        If ``hist`` is neither a heatmap nor an ordered sequence of ``(label, heatmap)``
        pairs.

    Examples
    --------
    >>> import numpy as np
    >>> from tether.analysis.histogram import time_signal_histogram2d
    >>> from tether.analysis.plot_export import render_histogram2d
    >>> hist = time_signal_histogram2d([np.array([0.2, 0.2, 0.8, 0.8])])
    >>> fig = render_histogram2d(hist)
    >>> len(fig.axes), fig.axes[0].get_xlabel()
    (2, 'Frame')
    """
    series = _as_series(hist, (Histogram2D,), "Histogram2D")
    if series is None or len(series) == 1:
        fig = _one_histogram2d(
            hist if series is None else series[0][1], title=title, figsize=figsize
        )  # type: ignore[arg-type]
        if series is not None:
            _record_series(fig, series)
        return fig
    _require_shared_grid(
        series,
        (
            ("time bin edges", lambda h: h.time_edges),
            ("signal bin edges", lambda h: h.signal_edges),
            ("frame time (time_dt)", lambda h: float(h.time_dt)),
            ("signal range", lambda h: _range(h.signal_range)),
            ("density normalization", lambda h: h.density),
        ),
    )
    norm = _shared_norm([np.asarray(h.counts, dtype="float64") for _, h in series])
    fig = _new_figure(_panels_figsize(figsize, len(series)))
    axes = _panels(fig, len(series))
    mesh = None
    for ax, (label, h) in zip(axes, series, strict=True):
        counts = np.asarray(h.counts, dtype="float64")
        mesh = ax.pcolormesh(
            np.asarray(h.time_edges, dtype="float64"),
            np.asarray(h.signal_edges, dtype="float64"),
            counts.T,
            cmap="magma",
            norm=norm,
            shading="flat",
            rasterized=True,
        )
        ax.set_xlabel("Time (s)" if h.time_dt != 1.0 else "Frame")
        ax.set_ylabel("Apparent FRET efficiency $E$")
        ax.set_ylim(h.signal_range)
        ax.set_title(_drawn(label))
        ax.annotate(
            f"N = {h.n_molecules}",
            xy=(0.97, 0.95),
            xycoords="axes fraction",
            ha="right",
            va="top",
            color="white",
            fontsize=9,
        )
    fig.colorbar(mesh, ax=axes, label="Density" if series[0][1].density else "Counts")
    fig.suptitle(title)
    _record_series(fig, series, display=_small_multiples_display(fig, len(series)))
    return fig


def _one_histogram2d(
    hist: Histogram2D,
    *,
    title: str = "Time-vs-signal heatmap",
    figsize: tuple[float, float] | None = None,
) -> Figure:
    """Draw a single result, the figure ``render_histogram2d`` has always drawn."""
    counts = np.asarray(hist.counts, dtype="float64")  # (time_bins, signal_bins)
    time_edges = np.asarray(hist.time_edges, dtype="float64")
    signal_edges = np.asarray(hist.signal_edges, dtype="float64")

    fig = _new_figure(figsize)
    ax = fig.add_subplot()
    # counts is [time, signal]; show time on x, signal on y → transpose so rows=signal.
    mesh = ax.pcolormesh(
        time_edges, signal_edges, counts.T, cmap="magma", shading="flat", rasterized=True
    )
    fig.colorbar(mesh, ax=ax, label="Density" if hist.density else "Counts")
    ax.set_xlabel("Time (s)" if hist.time_dt != 1.0 else "Frame")
    ax.set_ylabel("Apparent FRET efficiency $E$")
    ax.set_ylim(hist.signal_range)
    ax.set_title(title)
    ax.annotate(
        f"N = {hist.n_molecules}",
        xy=(0.97, 0.95),
        xycoords="axes fraction",
        ha="right",
        va="top",
        color="white",
        fontsize=9,
    )
    return fig


def _tdp_norm(counts: np.ndarray, color_scale: str, *, smoothed: bool = False) -> Normalize:
    """The colour normalization for a TDP ``counts`` array.

    ``"log"`` is zero-safe: `LogNorm` masks every bin
    ``<= 0`` instead of taking ``log(0) = -inf``, and its limits come from the positive
    finite bins only. The floor sits `_TDP_LOG_FLOOR_DECADES` below the smallest
    non-empty bin, so the weakest transition is drawn visibly above the floor colour
    that marks an empty bin — or, for a ``smoothed`` view, `_TDP_SMOOTH_LOG_FLOOR` times
    its peak. With no positive bin at all (an empty TDP) there is no magnitude to span,
    so the limits are a nominal ``[1, 10]`` and every bin is masked.
    """
    positive = counts[np.isfinite(counts) & (counts > 0)]
    if color_scale == "log":
        if positive.size == 0:
            return LogNorm(vmin=1.0, vmax=10.0)
        peak = float(positive.max())
        if smoothed:
            floor = peak * _TDP_SMOOTH_LOG_FLOOR
        else:
            floor = float(positive.min()) / 10.0**_TDP_LOG_FLOOR_DECADES
        return LogNorm(vmin=floor, vmax=peak)
    finite = counts[np.isfinite(counts)]
    vmax = float(finite.max()) if finite.size else 1.0
    return Normalize(vmin=0.0, vmax=vmax if vmax > 0 else 1.0)


@_records_plotted
def render_transition_density(
    tdp: (
        TransitionDensityPlot
        | SmoothedTransitionDensity
        | Sequence[tuple[str, TransitionDensityPlot | SmoothedTransitionDensity]]
    ),
    *,
    title: str = "Transition-density plot",
    figsize: tuple[float, float] | None = None,
    color_scale: str = DEFAULT_TDP_COLOR_SCALE,
) -> Figure:
    """Render the B1 real transition-density plot: initial vs final idealized E.

    **Several series** are drawn as small multiples, one panel per series in series
    order, each titled with its label, because one density drawn over another hides
    both. The panels share their axes and one color scale (log or linear, over the bins
    of every panel), so a color means the same density in every panel, and one color
    bar serves them all.

    Parameters
    ----------
    tdp : TransitionDensityPlot or SmoothedTransitionDensity, or sequence of (str, density)
        The binned transition density to draw, from
        [`transition_density`][tether.analysis.tdp.transition_density] or
        [`population_transition_density`][tether.analysis.tdp.population_transition_density],
        or its smoothed view from
        [`smooth_transition_density`][tether.analysis.tdp.smooth_transition_density]. The
        counts are drawn bin by bin. The smoothed view is drawn as an image on its
        interpolation grid, as the published ``checkTDP.py`` draws it, and
        [`export_figure`][] records its smoothing settings in the provenance file under
        ``parameters["display"]["smoothing"]``. Or an ordered sequence of
        ``(label, density)`` series: a one-series sequence draws the same figure as the
        bare density, and several series must all be binned densities. Apparent FRET
        efficiency is unitless.
    title : str, optional
        The axes title, or for several series the figure title above the panels. The
        default is ``"Transition-density plot"``.
    figsize : tuple of float or None, optional
        The figure size ``(width, height)``, in inches. The default ``None`` uses
        [`DEFAULT_FIGSIZE`][] (6.4 by 4.8 inches) for one density, and a size that fits
        the panels for several series.
    color_scale : str, optional
        ``"log"`` or ``"linear"``. The default is [`DEFAULT_TDP_COLOR_SCALE`][]
        (``"log"``). PRD Appendix C B1 names the TDP log-normalized, so a rare
        transition stays visible beside a dominant one. The log scale is zero-safe: an
        empty bin is drawn in the floor color of the color map, never as ``-inf`` or a
        hole. The scale changes only the display: the drawn array is ``tdp.counts`` (or
        the smoothed ``tdp.values``) unchanged. [`export_figure`][] records the scale in
        the provenance file under
        ``parameters["display"]["color_scale"]``.

    Returns
    -------
    matplotlib.figure.Figure
        A bare figure: it carries no provenance stamp, and no file is written. Pass it to
        [`export_figure`][] to stamp it and write it. The figure has the plot axes (one per
        series) and one color bar.

    Raises
    ------
    ValueError
        If ``tdp`` is an empty sequence, or a series label is empty or used twice, or if
        ``color_scale`` is not one of [`TDP_COLOR_SCALES`][], two series differ in their
        signal bin edges, signal range or density normalization, or one of several series is
        a smoothed view.
    TypeError
        If ``tdp`` is neither a density nor an ordered sequence of ``(label, density)``
        pairs.

    Examples
    --------
    >>> import numpy as np
    >>> from tether.analysis.plot_export import render_transition_density
    >>> from tether.analysis.tdp import transition_density
    >>> tdp = transition_density([np.array([0.2, 0.2, 0.8, 0.8, 0.2])])
    >>> fig = render_transition_density(tdp, color_scale="linear")
    >>> len(fig.axes)
    2
    """
    series = _as_series(
        tdp, (TransitionDensityPlot, SmoothedTransitionDensity), "TransitionDensityPlot"
    )
    if series is None or len(series) == 1:
        one = tdp if series is None else series[0][1]
        fig = _one_transition_density(one, title=title, figsize=figsize, color_scale=color_scale)  # type: ignore[arg-type]
        if series is not None:
            _record_series(fig, series)
        return fig
    if color_scale not in TDP_COLOR_SCALES:
        raise ValueError(
            f"unknown TDP color_scale {color_scale!r}; expected one of {list(TDP_COLOR_SCALES)}"
        )
    for label, d in series:
        if isinstance(d, SmoothedTransitionDensity):
            raise ValueError(
                f"series {label!r} is a smoothed transition density. Several series are drawn "
                "as binned densities on one shared colour scale, and a smoothed view is not "
                "binned, so draw it on its own figure"
            )
    _require_shared_grid(
        series,
        (
            ("signal bin edges", lambda d: d.signal_edges),
            ("signal range", lambda d: _range(d.signal_range)),
            ("density normalization", lambda d: d.density),
        ),
    )
    pooled = np.concatenate([np.asarray(d.counts, dtype="float64").ravel() for _, d in series])
    norm = _tdp_norm(pooled, color_scale)
    cmap = colormaps["viridis"]
    cmap = cmap.with_extremes(bad=cmap(0.0), under=cmap(0.0))
    fig = _new_figure(_panels_figsize(figsize, len(series)))
    axes = _panels(fig, len(series))
    mesh = None
    for ax, (label, d) in zip(axes, series, strict=True):
        edges = np.asarray(d.signal_edges, dtype="float64")
        mesh = ax.pcolormesh(
            edges,
            edges,
            np.asarray(d.counts, dtype="float64").T,
            cmap=cmap,
            norm=norm,
            shading="flat",
            rasterized=True,
        )
        lo, hi = d.signal_range
        ax.plot([lo, hi], [lo, hi], color="w", lw=0.8, ls=":", alpha=0.7)
        ax.set_xlim(d.signal_range)
        ax.set_ylim(d.signal_range)
        ax.set_xlabel("Initial apparent $E$")
        ax.set_ylabel("Final apparent $E$")
        ax.set_aspect("equal")
        ax.set_title(_drawn(label))
        counted = f"{d.n_transitions} transitions ·"
        _write_in_panel(ax, counted, f"N = {d.n_molecules}", top=True, fontsize=8)
    fig.colorbar(mesh, ax=axes, label="Density" if series[0][1].density else "Counts")
    fig.suptitle(title)
    _set_display(fig, color_scale=color_scale)
    _record_series(fig, series, display=_small_multiples_display(fig, len(series)))
    return fig


def _one_transition_density(
    tdp: TransitionDensityPlot | SmoothedTransitionDensity,
    *,
    title: str = "Transition-density plot",
    figsize: tuple[float, float] | None = None,
    color_scale: str = DEFAULT_TDP_COLOR_SCALE,
) -> Figure:
    """Draw a single result, the figure ``render_transition_density`` has always drawn."""
    if color_scale not in TDP_COLOR_SCALES:
        raise ValueError(
            f"unknown TDP color_scale {color_scale!r}; expected one of {list(TDP_COLOR_SCALES)}"
        )
    smoothed = isinstance(tdp, SmoothedTransitionDensity)
    counts_tdp = tdp.source if smoothed else tdp

    fig = _new_figure(figsize)
    ax = fig.add_subplot()
    # Empty (masked) bins take the colour map's floor colour, as a zero does on the
    # linear scale, so the white annotation and diagonal stay readable on both.
    cmap = colormaps["viridis"]
    cmap = cmap.with_extremes(bad=cmap(0.0), under=cmap(0.0))
    display: dict[str, object] = {"color_scale": color_scale}
    if smoothed:
        values = np.asarray(tdp.values, dtype="float64")  # (n, n) [initial, final]
        grid = np.asarray(tdp.grid, dtype="float64")
        lo, hi = counts_tdp.signal_range
        # Each grid point is a pixel centre; the image spans half a step past the ends. A
        # one-point grid (one bin, not interpolated) is that bin, which spans the range.
        half = 0.5 * (grid[-1] - grid[0]) / (grid.size - 1) if grid.size > 1 else 0.5 * (hi - lo)
        # values is [initial, final]; x=initial, y=final → transpose so rows=final.
        mesh = ax.imshow(
            values.T,
            cmap=cmap,
            norm=_tdp_norm(values, color_scale, smoothed=True),
            origin="lower",
            interpolation="none",
            extent=(grid[0] - half, grid[-1] + half, grid[0] - half, grid[-1] + half),
        )
        display["smoothing"] = {
            "smooth": [float(tdp.smooth[0]), float(tdp.smooth[1])],
            "interp_res": int(tdp.interp_res),
            "normalized": bool(tdp.normalized),
        }
        if tdp.normalized:
            label = "Normalized density"
        else:
            label = "Smoothed density" if counts_tdp.density else "Smoothed counts"
    else:
        counts = np.asarray(tdp.counts, dtype="float64")  # (bins, bins) [init, final]
        edges = np.asarray(tdp.signal_edges, dtype="float64")
        # counts is [initial, final]; x=initial, y=final → transpose so rows=final.
        mesh = ax.pcolormesh(
            edges,
            edges,
            counts.T,
            cmap=cmap,
            norm=_tdp_norm(counts, color_scale),
            shading="flat",
            rasterized=True,
        )
        label = "Density" if tdp.density else "Counts"
    setattr(fig, _DISPLAY_ATTR, display)
    fig.colorbar(mesh, ax=ax, label=label)
    lo, hi = counts_tdp.signal_range
    ax.plot([lo, hi], [lo, hi], color="w", lw=0.8, ls=":", alpha=0.7)
    ax.set_xlim(counts_tdp.signal_range)
    ax.set_ylim(counts_tdp.signal_range)
    ax.set_xlabel("Initial apparent $E$")
    ax.set_ylabel("Final apparent $E$")
    ax.set_aspect("equal")
    ax.set_title(title)
    counted = f"{counts_tdp.n_transitions} transitions ·"
    _write_in_panel(ax, counted, f"N = {counts_tdp.n_molecules}", top=True, fontsize=8)
    return fig


@_records_plotted
def render_dwell_survival(
    analysis: DwellTimeAnalysis | Sequence[tuple[str, DwellTimeAnalysis]],
    *,
    title: str | None = None,
    figsize: tuple[float, float] | None = None,
) -> Figure:
    """Render the B2 dwell-time survival curve of one state, with its exponential fit.

    When the fit succeeded, a second axes below the curve shows the fit residuals.

    **Several series** are overlaid on one log axis. The survival markers and the fit
    curve of each series take its color, the fit takes its line style, and the markers
    (survival and residual) take a shape that steps with the line style, so an unfitted
    fifth series is not drawn like the first. The residuals of every fitted series share
    the residual panel. The legend names the state and ``N`` of each series, and the
    note lists the rates of each fit and the dwell count and idealized FRET level of
    each series.

    Parameters
    ----------
    analysis : DwellTimeAnalysis or sequence of (str, DwellTimeAnalysis)
        The dwell-time analysis of one state, from
        [`population_dwell_times`][tether.analysis.dwell.population_dwell_times], or an
        ordered sequence of ``(label, analysis)`` series. A one-series sequence draws
        the same figure as the bare analysis. The time axis is drawn in seconds when its
        ``dt`` (seconds per frame) is not ``1.0``, and in frames otherwise. The survival
        is unitless, and each fitted rate ``k`` is in s⁻¹ or per frame to match, and says
        which.
    title : str or None, optional
        The axes title. The default ``None`` uses
        ``"Dwell survival — state <state>"``, or ``"Dwell survival"`` for
        several series.
    figsize : tuple of float or None, optional
        The figure size ``(width, height)``, in inches. The default ``None`` uses
        [`DEFAULT_FIGSIZE`][] (6.4 by 4.8 inches).

    Returns
    -------
    matplotlib.figure.Figure
        A bare figure: it carries no provenance stamp, and no file is written. Pass it to
        [`export_figure`][] to stamp it and write it. The figure has two axes when a fit
        succeeded, and one otherwise.

    Raises
    ------
    ValueError
        If ``analysis`` is an empty sequence, or a series label is empty or used twice, or
        if two series differ in their frame time ``dt``, so that their dwell times are not
        on one axis.
    TypeError
        If ``analysis`` is neither a dwell analysis nor an ordered sequence of ``(label,
        dwell analysis)`` pairs.

    Examples
    --------
    >>> import numpy as np
    >>> from tether.analysis.dwell import DwellTimeAnalysis, fit_survival, survival_curve
    >>> from tether.analysis.plot_export import render_dwell_survival
    >>> lengths = np.array([1, 2, 2, 3, 5])
    >>> tau, survival = survival_curve(lengths)
    >>> analysis = DwellTimeAnalysis(
    ...     state=0,
    ...     level=0.2,
    ...     dt=1.0,
    ...     dwell_lengths=lengths,
    ...     n_dwells=5,
    ...     n_molecules=2,
    ...     tau=tau,
    ...     survival=survival,
    ...     fit=fit_survival(tau, survival),
    ... )
    >>> fig = render_dwell_survival(analysis)
    >>> len(fig.axes), fig.axes[-1].get_xlabel()
    (2, 'Dwell time (frames)')
    """
    series = _as_series(analysis, (DwellTimeAnalysis,), "DwellTimeAnalysis")
    if series is None or len(series) == 1:
        fig = _one_dwell_survival(
            analysis if series is None else series[0][1], title=title, figsize=figsize
        )  # type: ignore[arg-type]
        if series is not None:
            _record_series(fig, series)
        return fig
    _require_shared_grid(series, (("frame time (dt)", lambda a: float(a.dt)),))
    fitted = [a.fit is not None and a.fit.success for _, a in series]
    fig = _new_figure(figsize)
    if any(fitted):
        ax, ax_res = fig.subplots(2, 1, height_ratios=[3, 1], sharex=True)
        ax_res.axhline(0.0, color="k", lw=0.6)
    else:
        ax = fig.add_subplot()
        ax_res = None
    notes: list[str] = []
    handles: list[Any] = []
    markers = [_series_marker(k) for k in range(len(series))]
    for k, ((label, a), ok) in enumerate(zip(series, fitted, strict=True)):
        style = series_style(k)
        (points,) = ax.semilogy(
            np.asarray(a.tau, dtype="float64"),
            np.clip(np.asarray(a.survival, dtype="float64"), 1e-6, None),
            marker=markers[k],
            ls="none",
            ms=3,
            color=style.color,
            label=f"{_drawn(label)} · state {a.state} (N = {a.n_molecules})",
        )
        handles.append(points)
        note = f"{_drawn(label)}: {a.n_dwells} dwells · apparent E level {a.level:.2f}"
        if ok and a.fit is not None:
            fit = a.fit
            (curve,) = ax.semilogy(
                np.asarray(fit.tau, dtype="float64"),
                np.clip(np.asarray(fit.model_survival, dtype="float64"), 1e-6, None),
                color=style.color,
                ls=style.linestyle,
                lw=1.5,
                label=f"{_drawn(label)}: {fit.model} exp fit ($R^2$={fit.r_squared:.3f})",
            )
            handles.append(curve)
            rates = ", ".join(f"{r:.3g}" for r in np.asarray(fit.rates, dtype="float64"))
            note += f" · k = {rates} {_rate_words(a.dt)}"
            if ax_res is not None:
                ax_res.plot(
                    np.asarray(fit.tau, dtype="float64"),
                    np.asarray(fit.residuals, dtype="float64"),
                    marker=markers[k],
                    ls="none",
                    ms=2,
                    color=style.color,
                )
        notes.append(note)
    unit = "Dwell time (s)" if series[0][1].dt != 1.0 else "Dwell time (frames)"
    ax.set_ylabel("Survival $S(t)$")
    ax.set_title(title if title is not None else "Dwell survival")
    _series_legend(ax, handles, loc="upper right", fontsize=7, frameon=False)
    ax.annotate(
        "\n".join(notes),
        xy=(0.03, 0.03),
        xycoords="axes fraction",
        ha="left",
        va="bottom",
        fontsize=7,
    )
    if ax_res is not None:
        ax_res.set_ylabel("Resid.")
        ax_res.set_xlabel(unit)
    else:
        ax.set_xlabel(unit)
    _record_series(
        fig,
        series,
        display=[
            {**style, "marker": marker}
            for style, marker in zip(_overlay_display(fig, len(series)), markers, strict=True)
        ],
    )
    return fig


#: The words after a fitted rate on a figure, by the unit of its time axis (#941).
_RATE_WORDS = {"s": "s$^{-1}$", "frames": "per frame"}


def _rate_words(dt: float) -> str:
    """The unit of a rate drawn at frame time ``dt``: s⁻¹ unless ``dt`` is 1."""
    return _RATE_WORDS["s" if float(dt) != 1.0 else "frames"]


def _one_dwell_survival(
    analysis: DwellTimeAnalysis,
    *,
    title: str | None = None,
    figsize: tuple[float, float] | None = None,
) -> Figure:
    """Draw a single result, the figure ``render_dwell_survival`` has always drawn."""
    tau = np.asarray(analysis.tau, dtype="float64")
    survival = np.asarray(analysis.survival, dtype="float64")
    fit = analysis.fit
    heading = title if title is not None else f"Dwell survival — state {analysis.state}"

    fig = _new_figure(figsize)
    if fit is not None and fit.success:
        axes = fig.subplots(2, 1, height_ratios=[3, 1], sharex=True)
        ax, ax_res = axes
    else:
        ax = fig.add_subplot()
        ax_res = None

    ax.semilogy(tau, np.clip(survival, 1e-6, None), "o", ms=3, color="#4c72b0", label="survival")
    if fit is not None and fit.success:
        ax.semilogy(
            np.asarray(fit.tau, dtype="float64"),
            np.clip(np.asarray(fit.model_survival, dtype="float64"), 1e-6, None),
            "-",
            color="k",
            lw=1.5,
            label=f"{fit.model} exp fit ($R^2$={fit.r_squared:.3f})",
        )
        rates = ", ".join(f"{r:.3g}" for r in np.asarray(fit.rates, dtype="float64"))
        ax.annotate(
            f"k = {rates} {_rate_words(analysis.dt)}",
            xy=(0.97, 0.95),
            xycoords="axes fraction",
            ha="right",
            va="top",
            fontsize=9,
        )
    ax.set_ylabel("Survival $S(t)$")
    ax.set_title(heading)
    ax.legend(loc="upper right", fontsize=8, frameon=False)
    ax.annotate(
        f"{analysis.n_dwells} dwells · N = {analysis.n_molecules}"
        f" · apparent E level {analysis.level:.2f}",
        xy=(0.03, 0.03),
        xycoords="axes fraction",
        ha="left",
        va="bottom",
        fontsize=8,
    )

    if ax_res is not None and fit is not None:
        ax_res.axhline(0.0, color="k", lw=0.6)
        ax_res.plot(
            np.asarray(fit.tau, dtype="float64"),
            np.asarray(fit.residuals, dtype="float64"),
            ".",
            ms=3,
            color="#c44e52",
        )
        ax_res.set_ylabel("Resid.")
        ax_res.set_xlabel("Dwell time (s)" if analysis.dt != 1.0 else "Dwell time (frames)")
    else:
        ax.set_xlabel("Dwell time (s)" if analysis.dt != 1.0 else "Dwell time (frames)")
    return fig


@_records_plotted
def render_transition_prob(
    hist: TransitionProbHistogram | Sequence[tuple[str, TransitionProbHistogram]],
    *,
    title: str | None = None,
    figsize: tuple[float, float] | None = None,
    own_states: bool = False,
) -> Figure:
    """Render the B3 histogram of the transition probability per frame of one state pair.

    When the histogram carries a Gaussian kernel density estimate (KDE), the estimate is
    drawn over the bars.

    **Several series** are overlaid on one axis as unfilled step outlines in their
    [`series_style`][], each labeled with its label and ``N``, and the KDE of a series
    is drawn in its color. The series must be histograms of the same pair, because the
    figure names one. With ``own_states``, the legend names the pair of each series instead.

    Parameters
    ----------
    hist : TransitionProbHistogram or sequence of (str, TransitionProbHistogram)
        The per-molecule transition probabilities to draw, from
        [`transition_prob_histogram`][tether.analysis.transition_prob.transition_prob_histogram]
        or
        [`population_transition_prob_histogram`][tether.analysis.transition_prob.population_transition_prob_histogram],
        or an ordered sequence of ``(label, histogram)`` series. A one-series sequence
        draws the same figure as the bare histogram. A probability is unitless, and it is
        the probability of one frame.
    title : str or None, optional
        The axes title. The default ``None`` uses
        ``"Transition probability per frame, P(init → final)"``. With a title of your own, the
        x axis names the pair.
    figsize : tuple of float or None, optional
        The figure size ``(width, height)``, in inches. The default ``None`` uses
        [`DEFAULT_FIGSIZE`][] (6.4 by 4.8 inches).
    own_states : bool, optional
        Whether each of several series reads a fit of its own, so that its pair is one of
        that fit. The default is `False`.

    Returns
    -------
    matplotlib.figure.Figure
        A bare figure: it carries no provenance stamp, and no file is written. Pass it to
        [`export_figure`][] to stamp it and write it. It names no frame time, because a
        histogram does not hold one: give this function only series of one frame time.

    Raises
    ------
    ValueError
        If ``hist`` is an empty sequence, or a series label is empty or used twice, or if
        two series differ in their bin edges, probability range, density normalization or,
        without ``own_states``, ``init → final`` pair.
    TypeError
        If ``hist`` is neither a histogram nor an ordered sequence of ``(label, histogram)``
        pairs.

    Examples
    --------
    >>> import numpy as np
    >>> from tether.analysis.plot_export import render_transition_prob
    >>> from tether.analysis.transition_prob import transition_prob_histogram
    >>> paths = [np.array([0, 0, 1, 1, 0]), np.array([0, 1, 1, 0, 0])]
    >>> hist = transition_prob_histogram(paths, init_state=0, final_state=1)
    >>> fig = render_transition_prob(hist)
    >>> len(fig.axes)
    1
    """
    series = _as_series(hist, (TransitionProbHistogram,), "TransitionProbHistogram")
    if series is None or len(series) == 1:
        fig = _one_transition_prob(
            hist if series is None else series[0][1], title=title, figsize=figsize
        )  # type: ignore[arg-type]
        if series is not None:
            _record_series(fig, series)
        return fig
    keys: list[_GridKey] = [
        ("bin edges", lambda h: h.edges),
        ("probability range", lambda h: _range(h.prob_range)),
        ("density normalization", lambda h: h.density),
    ]
    if not own_states:
        keys.append(("init → final pair", lambda h: (int(h.init_state), int(h.final_state))))
    _require_shared_grid(series, keys)
    first = series[0][1]
    heading, x_label = _transition_prob_words(None if own_states else first, title)
    fig = _new_figure(figsize)
    ax = fig.add_subplot()
    handles: list[Any] = []
    for k, (label, h) in enumerate(series):
        style = series_style(k)
        handle = ax.stairs(
            np.asarray(h.counts, dtype="float64"),
            np.asarray(h.edges, dtype="float64"),
            fill=False,
            color=style.color,
            linestyle=style.linestyle,
            lw=1.5,
            label=_labelled(f"{label} · {h.init_state} → {h.final_state}", h.n_molecules)
            if own_states
            else _labelled(label, h.n_molecules),
        )
        handles.append(handle)
        if h.kde_x is not None and h.kde_y is not None:
            ax.plot(
                np.asarray(h.kde_x, dtype="float64"),
                np.asarray(h.kde_y, dtype="float64"),
                color=style.color,
                ls=style.linestyle,
                lw=1.0,
                alpha=0.8,
            )
    ax.set_xlim(first.prob_range)
    ax.set_xlabel(x_label)
    ax.set_ylabel("Density" if first.density else "Counts")
    ax.set_title(heading)
    _series_legend(ax, handles, loc="upper left", fontsize=8, frameon=False)
    _record_series(fig, series, display=_overlay_display(fig, len(series)))
    return fig


#: What a transition-probability histogram draws: the probability of one frame (#2669).
_PER_FRAME = "Transition probability per frame"


def _transition_prob_words(
    hist: TransitionProbHistogram | None, title: str | None
) -> tuple[str, str]:
    """Return the title and the x label, one of which names the state pair of ``hist``.

    ``hist`` is ``None`` when each series has a pair of its own, which the legend names.
    """
    pair = "" if hist is None else f", $P({hist.init_state}\\to{hist.final_state})$"
    if title is None:
        return f"{_PER_FRAME}{pair}", _PER_FRAME
    return title, f"{_PER_FRAME}{pair}"


def _note_frame_time(figure: Figure, seconds: float | None) -> None:
    """Say under the title which frame time a probability per frame is of (#2669)."""
    said = "Frame time not verified" if seconds is None else f"Frame time {seconds:g} s, verified"
    _note_under_title(figure.axes[0], [said])


def _one_transition_prob(
    hist: TransitionProbHistogram,
    *,
    title: str | None = None,
    figsize: tuple[float, float] | None = None,
) -> Figure:
    """Draw a single result, the figure ``render_transition_prob`` has always drawn."""
    counts = np.asarray(hist.counts, dtype="float64")
    edges = np.asarray(hist.edges, dtype="float64")
    heading, x_label = _transition_prob_words(hist, title)

    fig = _new_figure(figsize)
    ax = fig.add_subplot()
    ax.stairs(counts, edges, fill=True, color="#55a868", alpha=0.7, label="histogram")
    if hist.kde_x is not None and hist.kde_y is not None:
        ax.plot(
            np.asarray(hist.kde_x, dtype="float64"),
            np.asarray(hist.kde_y, dtype="float64"),
            color="k",
            lw=1.5,
            label="KDE",
        )
    ax.set_xlim(hist.prob_range)
    ax.set_xlabel(x_label)
    ax.set_ylabel("Density" if hist.density else "Counts")
    ax.set_title(heading)
    ax.annotate(
        f"N = {hist.n_molecules}",
        xy=(0.97, 0.95),
        xycoords="axes fraction",
        ha="right",
        va="top",
        fontsize=9,
    )
    ax.legend(loc="upper left", fontsize=8, frameon=False)
    return fig


@_records_plotted
def render_state_number(
    counts: StateNumberCounts | Sequence[tuple[str, StateNumberCounts]],
    *,
    title: str = "State-number distribution",
    figsize: tuple[float, float] | None = None,
) -> Figure:
    """Render the C1 state-number bar chart: molecules by number of occupied states.

    **Several series** are drawn as grouped bars: at each state count, one bar per
    series side by side in series order, in the color of its [`series_style`][] (and
    its hatch past the fourth series), each series labeled with its label and ``N``.

    Parameters
    ----------
    counts : StateNumberCounts or sequence of (str, StateNumberCounts)
        The molecule count of each number of occupied states, from
        [`state_number_counts`][tether.analysis.state_number.state_number_counts] or
        [`population_state_number`][tether.analysis.state_number.population_state_number],
        or an ordered sequence of ``(label, distribution)`` series. A one-series
        sequence draws the same figure as the bare distribution.
    title : str, optional
        The axes title. The default is ``"State-number distribution"``.
    figsize : tuple of float or None, optional
        The figure size ``(width, height)``, in inches. The default ``None`` uses
        [`DEFAULT_FIGSIZE`][] (6.4 by 4.8 inches).

    Returns
    -------
    matplotlib.figure.Figure
        A bare figure: it carries no provenance stamp, and no file is written. Pass it to
        [`export_figure`][] to stamp it and write it.

    Raises
    ------
    ValueError
        If ``counts`` is an empty sequence, or a series label is empty or used twice, or if
        two series count different state numbers (their ``states`` differ).
    TypeError
        If ``counts`` is neither a distribution nor an ordered sequence of ``(label,
        distribution)`` pairs.

    Examples
    --------
    >>> import numpy as np
    >>> from tether.analysis.plot_export import render_state_number
    >>> from tether.analysis.state_number import state_number_counts
    >>> counts = state_number_counts([np.array([0, 1, 1]), np.array([0, 0, 0])])
    >>> fig = render_state_number(counts)
    >>> len(fig.axes)
    1
    """
    series = _as_series(counts, (StateNumberCounts,), "StateNumberCounts")
    if series is None or len(series) == 1:
        fig = _one_state_number(
            counts if series is None else series[0][1], title=title, figsize=figsize
        )  # type: ignore[arg-type]
        if series is not None:
            _record_series(fig, series)
        return fig
    _require_shared_grid(
        series, (("state numbers", lambda c: np.asarray(c.states, dtype="int64")),)
    )
    states = np.asarray(series[0][1].states, dtype="int64")
    width = 0.8 / len(series)
    fig = _new_figure(figsize)
    ax = fig.add_subplot()
    handles: list[Any] = []
    for k, (label, c) in enumerate(series):
        style = series_style(k)
        name = _labelled(label, c.n_molecules)
        if c.n_out_of_range:
            name += f", {c.n_out_of_range} out of range"
        bars = ax.bar(
            states + (k - (len(series) - 1) / 2) * width,
            np.asarray(c.counts, dtype="int64"),
            width=width,
            color=style.color,
            hatch=style.hatch,
            edgecolor="white",
            linewidth=0.5,
            label=name,
        )
        handles.append(bars)
    ax.set_xticks(states)
    ax.set_xlabel("Number of occupied states")
    ax.set_ylabel("Molecules")
    ax.set_title(title)
    _series_legend(ax, handles, loc="best", fontsize=8, frameon=False)
    _set_display(fig, series_layout="grouped_bars", series_cycle=SERIES_COLOR_CYCLE)
    bars = [series_style(k) for k in range(len(series))]
    _record_series(fig, series, display=[{"color": b.color, "hatch": b.hatch} for b in bars])
    return fig


def _one_state_number(
    counts: StateNumberCounts,
    *,
    title: str = "State-number distribution",
    figsize: tuple[float, float] | None = None,
) -> Figure:
    """Draw a single result, the figure ``render_state_number`` has always drawn."""
    states = np.asarray(counts.states, dtype="int64")
    bar_counts = np.asarray(counts.counts, dtype="int64")

    fig = _new_figure(figsize)
    ax = fig.add_subplot()
    ax.bar(states, bar_counts, color="#8172b3", alpha=0.85, width=0.8)
    ax.set_xticks(states)
    ax.set_xlabel("Number of occupied states")
    ax.set_ylabel("Molecules")
    ax.set_title(title)
    note = f"N = {counts.n_molecules}"
    if counts.n_out_of_range:
        note += f" ({counts.n_out_of_range} out of range)"
    # Not in a corner of the axes, where the highest bar can be (#2321).
    _note_under_title(ax, [note])
    return fig


@_records_plotted
def render_raw_fret_cloud(
    cloud: RawFretCloud | Sequence[tuple[str, RawFretCloud]],
    *,
    title: str = "Raw FRET cloud (QC)",
    max_points: int = 20000,
    figsize: tuple[float, float] | None = None,
) -> Figure:
    """Render the raw FRET cloud QC view: the pooled ``(time, apparent-E)`` scatter.

    When the cloud carries them, the kernel density estimate (KDE) surface and the
    highest-density-region contours are drawn under the scatter.

    **Several series** are drawn as small multiples, one panel per series in series
    order, each titled with its label: two clouds and two density surfaces drawn over
    each other hide each other. The panels share their axes and one color scale for
    the density surfaces.

    Parameters
    ----------
    cloud : RawFretCloud or sequence of (str, RawFretCloud)
        The pooled cloud to draw, from
        [`raw_fret_cloud`][tether.analysis.cloud.raw_fret_cloud] or
        [`population_raw_fret_cloud`][tether.analysis.cloud.population_raw_fret_cloud],
        or an ordered sequence of ``(label, cloud)`` series. A one-series sequence draws
        the same figure as the bare cloud. The time axis is drawn in seconds when its
        ``time_dt`` (seconds per frame) is not ``1.0``, and in frames otherwise.
        Apparent FRET efficiency is unitless.
    title : str, optional
        The axes title, or for several series the figure title above the panels. The
        default is ``"Raw FRET cloud (QC)"``.
    max_points : int, optional
        The most points the scatter draws, so that a vector file stays a manageable
        size. Above it the scatter shows every n-th point. For several series the cap
        applies to the scatter of each panel. The cap does not change the density
        surface, which [`raw_fret_cloud`][tether.analysis.cloud.raw_fret_cloud] fit on
        the in-range points only (``n_out_of_range`` counts the rest). The default is
        20000.
    figsize : tuple of float or None, optional
        The figure size ``(width, height)``, in inches. The default ``None`` uses
        [`DEFAULT_FIGSIZE`][] (6.4 by 4.8 inches) for one cloud, and a size that fits
        the panels for several series.

    Returns
    -------
    matplotlib.figure.Figure
        A bare figure: it carries no provenance stamp, and no file is written. Pass it to
        [`export_figure`][] to stamp it and write it. The figure has the scatter axes (one
        per series), and a color bar when a cloud carries a density surface.

    Raises
    ------
    ValueError
        If ``cloud`` is an empty sequence, or a series label is empty or used twice, or if
        two series differ in their time or signal bin edges, their time or signal range, or
        their frame time.
    TypeError
        If ``cloud`` is neither a cloud nor an ordered sequence of ``(label, cloud)`` pairs.

    Examples
    --------
    >>> import numpy as np
    >>> from tether.analysis.cloud import raw_fret_cloud
    >>> from tether.analysis.plot_export import render_raw_fret_cloud
    >>> traces = [np.array([0.2, 0.3, 0.7, 0.8]), np.array([0.25, 0.75, 0.7, 0.3])]
    >>> fig = render_raw_fret_cloud(raw_fret_cloud(traces, kde=False))
    >>> len(fig.axes)
    1
    """
    series = _as_series(cloud, (RawFretCloud,), "RawFretCloud")
    if series is None or len(series) == 1:
        one = cloud if series is None else series[0][1]
        fig = _one_raw_fret_cloud(one, title=title, max_points=max_points, figsize=figsize)  # type: ignore[arg-type]
        if series is not None:
            _record_series(fig, series)
        return fig
    _require_shared_grid(
        series,
        (
            ("time bin edges", lambda c: c.time_edges),
            ("signal bin edges", lambda c: c.signal_edges),
            ("time range", lambda c: _range(c.time_range)),
            ("signal range", lambda c: _range(c.signal_range)),
            ("frame time (time_dt)", lambda c: float(c.time_dt)),
        ),
    )
    surfaces = [np.asarray(c.density, dtype="float64") for _, c in series if c.density is not None]
    norm = _shared_norm(surfaces)
    fig = _new_figure(_panels_figsize(figsize, len(series)))
    axes = _panels(fig, len(series))
    mesh = None
    for ax, (label, c) in zip(axes, series, strict=True):
        time_edges = np.asarray(c.time_edges, dtype="float64")
        signal_edges = np.asarray(c.signal_edges, dtype="float64")
        if c.density is not None:
            density = np.asarray(c.density, dtype="float64")
            mesh = ax.pcolormesh(
                time_edges,
                signal_edges,
                density.T,
                cmap="Blues",
                norm=norm,
                shading="flat",
                rasterized=True,
            )
            if c.hdr_levels is not None:
                levels = np.asarray(c.hdr_levels, dtype="float64")
                levels = np.unique(levels[np.isfinite(levels) & (levels > 0)])
                if levels.size:
                    ax.contour(
                        _bin_centers(time_edges),
                        _bin_centers(signal_edges),
                        density.T,
                        levels=levels,
                        colors="k",
                        linewidths=0.7,
                        alpha=0.7,
                    )
        points = np.asarray(c.points, dtype="float64")
        n = points.shape[0]
        if n:
            shown = points[:: int(np.ceil(n / max_points))] if n > max_points else points
            ax.scatter(shown[:, 0], shown[:, 1], s=2, color="#c44e52", alpha=0.25, linewidths=0)
        ax.set_xlim(c.time_range)
        ax.set_ylim(c.signal_range)
        ax.set_xlabel("Time (s)" if c.time_dt != 1.0 else "Frame")
        ax.set_ylabel("Apparent FRET efficiency $E$")
        ax.set_title(_drawn(label))
        ax.annotate(
            f"{c.n_samples} points · N = {c.n_molecules}",
            xy=(0.03, 0.95),
            xycoords="axes fraction",
            ha="left",
            va="top",
            fontsize=8,
        )
    if mesh is not None:
        fig.colorbar(mesh, ax=axes, label="KDE density")
    fig.suptitle(title)
    _record_series(
        fig,
        series,
        # A shared scale is recorded only when a density surface drew one.
        display=_small_multiples_display(fig, len(series), color_scale=mesh is not None),
    )
    return fig


def _one_raw_fret_cloud(
    cloud: RawFretCloud,
    *,
    title: str = "Raw FRET cloud (QC)",
    max_points: int = 20000,
    figsize: tuple[float, float] | None = None,
) -> Figure:
    """Draw a single result, the figure ``render_raw_fret_cloud`` has always drawn."""
    points = np.asarray(cloud.points, dtype="float64")
    time_edges = np.asarray(cloud.time_edges, dtype="float64")
    signal_edges = np.asarray(cloud.signal_edges, dtype="float64")

    fig = _new_figure(figsize)
    ax = fig.add_subplot()
    if cloud.density is not None:
        density = np.asarray(cloud.density, dtype="float64")  # (time_bins, signal_bins)
        mesh = ax.pcolormesh(
            time_edges, signal_edges, density.T, cmap="Blues", shading="flat", rasterized=True
        )
        fig.colorbar(mesh, ax=ax, label="KDE density")
        if cloud.hdr_levels is not None:
            centers_t = _bin_centers(time_edges)
            centers_s = _bin_centers(signal_edges)
            levels = np.asarray(cloud.hdr_levels, dtype="float64")
            levels = np.unique(levels[np.isfinite(levels) & (levels > 0)])
            if levels.size:
                ax.contour(
                    centers_t,
                    centers_s,
                    density.T,
                    levels=levels,
                    colors="k",
                    linewidths=0.7,
                    alpha=0.7,
                )
    n = points.shape[0]
    if n:
        if n > max_points:
            step = int(np.ceil(n / max_points))
            shown = points[::step]
        else:
            shown = points
        ax.scatter(shown[:, 0], shown[:, 1], s=2, color="#c44e52", alpha=0.25, linewidths=0)
    ax.set_xlim(cloud.time_range)
    ax.set_ylim(cloud.signal_range)
    ax.set_xlabel("Time (s)" if cloud.time_dt != 1.0 else "Frame")
    ax.set_ylabel("Apparent FRET efficiency $E$")
    ax.set_title(title)
    ax.annotate(
        f"{cloud.n_samples} points · N = {cloud.n_molecules}",
        xy=(0.03, 0.95),
        xycoords="axes fraction",
        ha="left",
        va="top",
        fontsize=8,
    )
    return fig


@_records_plotted
def render_cross_correlation(
    xc: CrossCorrelation | Sequence[tuple[str, CrossCorrelation]],
    *,
    title: str = "Donor–acceptor cross-correlation",
    figsize: tuple[float, float] | None = None,
) -> Figure:
    """Render the donor–acceptor cross-correlation curve against the lag.

    **Several series** are overlaid on one axis, each curve in its [`series_style`][]
    and labeled with its label and, when it is known, ``N``.

    Parameters
    ----------
    xc : CrossCorrelation or sequence of (str, CrossCorrelation)
        The cross-correlation to draw, from
        [`cross_correlation`][tether.analysis.crosscorr.cross_correlation] or
        [`population_cross_correlation`][tether.analysis.crosscorr.population_cross_correlation],
        or an ordered sequence of ``(label, cross-correlation)`` series. A one-series
        sequence draws the same figure as the bare curve. The lag is in frames, and the
        Pearson-normalized correlation is unitless.
    title : str, optional
        The axes title. The default is ``"Donor–acceptor cross-correlation"``.
    figsize : tuple of float or None, optional
        The figure size ``(width, height)``, in inches. The default ``None`` uses
        [`DEFAULT_FIGSIZE`][] (6.4 by 4.8 inches).

    Returns
    -------
    matplotlib.figure.Figure
        A bare figure: it carries no provenance stamp, and no file is written. Pass it to
        [`export_figure`][] to stamp it and write it.

    Raises
    ------
    ValueError
        If ``xc`` is an empty sequence, or a series label is empty or used twice, or if two
        series differ in their lags or their normalization.
    TypeError
        If ``xc`` is neither a cross-correlation nor an ordered sequence of ``(label,
        cross-correlation)`` pairs.

    Examples
    --------
    >>> import numpy as np
    >>> from tether.analysis.crosscorr import cross_correlation
    >>> from tether.analysis.plot_export import render_cross_correlation
    >>> donor = np.array([1.0, 2.0, 3.0, 2.0, 1.0])
    >>> acceptor = np.array([3.0, 2.0, 1.0, 2.0, 3.0])
    >>> fig = render_cross_correlation(cross_correlation(donor, acceptor, max_lag=2))
    >>> fig.axes[0].get_xlabel()
    'Lag (frames)'
    """
    series = _as_series(xc, (CrossCorrelation,), "CrossCorrelation")
    if series is None or len(series) == 1:
        fig = _one_cross_correlation(
            xc if series is None else series[0][1], title=title, figsize=figsize
        )  # type: ignore[arg-type]
        if series is not None:
            _record_series(fig, series)
        return fig
    _require_shared_grid(
        series,
        (("lags", lambda c: np.asarray(c.lags)), ("normalization", lambda c: c.normalize)),
    )
    fig = _new_figure(figsize)
    ax = fig.add_subplot()
    ax.axhline(0.0, color="k", lw=0.6)
    ax.axvline(0.0, color="k", lw=0.6, ls=":")
    handles: list[Any] = []
    for k, (label, c) in enumerate(series):
        style = series_style(k)
        (line,) = ax.plot(
            np.asarray(c.lags, dtype="float64"),
            np.asarray(c.values, dtype="float64"),
            color=style.color,
            ls=style.linestyle,
            lw=1.2,
            label=f"{_labelled(label, c.n_molecules)} · {c.n_frames} frames",
        )
        handles.append(line)
    ax.set_xlabel("Lag (frames)")
    ax.set_ylabel(f"Cross-correlation ({series[0][1].normalize})")
    ax.set_title(title)
    _series_legend(ax, handles, loc="upper right", fontsize=8, frameon=False)
    _record_series(fig, series, display=_overlay_display(fig, len(series)))
    return fig


def _one_cross_correlation(
    xc: CrossCorrelation,
    *,
    title: str = "Donor–acceptor cross-correlation",
    figsize: tuple[float, float] | None = None,
) -> Figure:
    """Draw a single result, the figure ``render_cross_correlation`` has always drawn."""
    lags = np.asarray(xc.lags, dtype="float64")
    values = np.asarray(xc.values, dtype="float64")

    fig = _new_figure(figsize)
    ax = fig.add_subplot()
    ax.axhline(0.0, color="k", lw=0.6)
    ax.axvline(0.0, color="k", lw=0.6, ls=":")
    ax.plot(lags, values, "-", color="#4c72b0", lw=1.2)
    ax.set_xlabel("Lag (frames)")
    ax.set_ylabel(f"Cross-correlation ({xc.normalize})")
    ax.set_title(title)
    note = f"{xc.n_frames} frames"
    if xc.n_molecules is not None:
        note += f" · N = {xc.n_molecules}"
    ax.annotate(
        note,
        xy=(0.97, 0.95),
        xycoords="axes fraction",
        ha="right",
        va="top",
        fontsize=8,
    )
    return fig


def _count(n: int, noun: str) -> str:
    """``n`` and ``noun``, plural unless ``n`` is one (``"1 event"``, ``"3 events"``)."""
    return f"{n} {noun}" if n == 1 else f"{n} {noun}s"


@_records_plotted
def render_per_condition_histograms(
    overlay: PerConditionHistograms | Sequence[tuple[str, PerConditionHistograms]],
    *,
    title: str = "Per-condition FRET-efficiency histograms",
    figsize: tuple[float, float] | None = None,
) -> Figure:
    """Render the §7.7 per-condition overlay: every condition's A1 histogram on one axis.

    Each condition is drawn as an unfilled step outline on the shared
    [`bin_edges`][tether.analysis.histogram.PerConditionHistograms.bin_edges] grid of the
    overlay, in the overlay's own (deterministic) order. Its legend label gives its
    condition id and its molecule count ``N``. Colors follow the ``tab10`` palette. Past
    ten conditions the line style changes too, so that up to 40 conditions no two curves
    share both a color and a line style. Past 40 the pairs repeat (condition 41 is drawn
    like condition 1), and only the legend labels tell those curves apart.

    **Several series** are drawn as small multiples, one panel per series in series
    order, each titled with its label: each series is already an overlay of conditions,
    so a second overlay on the same axis would need a second visual channel to tell
    selection from condition. A condition keeps one color and line style in every
    panel, assigned in the order the conditions first appear across the series, and the
    panels share their axes.

    Parameters
    ----------
    overlay : PerConditionHistograms or sequence of (str, PerConditionHistograms)
        The per-condition histograms to draw, from
        [`per_condition_apparent_e_histograms`][tether.analysis.histogram.per_condition_apparent_e_histograms],
        or an ordered sequence of ``(label, overlay)`` series. A one-series sequence
        draws the same figure as the bare overlay. Apparent FRET efficiency is unitless.
    title : str, optional
        The axes title, or for several series the figure title above the panels. The
        default is ``"Per-condition FRET-efficiency histograms"``.
    figsize : tuple of float or None, optional
        The figure size ``(width, height)``, in inches. The default ``None`` uses
        [`DEFAULT_FIGSIZE`][] (6.4 by 4.8 inches) for one overlay, and a size that fits
        the panels for several series.

    Returns
    -------
    matplotlib.figure.Figure
        A bare figure: it carries no provenance stamp, and no file is written. Pass it to
        [`export_figure`][] to stamp it and write it.

    Raises
    ------
    ValueError
        If ``overlay`` is an empty sequence, or a series label is empty or used twice, or if
        the histogram of a condition is not binned on the shared grid of its overlay, so
        that it cannot be drawn on the same axis without misplacing its bins, or two series
        differ in their bin edges, value range or density normalization.
    TypeError
        If ``overlay`` is neither a overlay nor an ordered sequence of ``(label, overlay)``
        pairs.

    Examples
    --------
    >>> from dataclasses import replace
    >>> import numpy as np
    >>> from tether.analysis.histogram import (
    ...     ConditionHistogram,
    ...     PerConditionHistograms,
    ...     apparent_e_histogram,
    ... )
    >>> from tether.analysis.plot_export import render_per_condition_histograms
    >>> low = replace(apparent_e_histogram(np.array([0.2, 0.3, 0.3])), n_molecules=2)
    >>> high = replace(apparent_e_histogram(np.array([0.7, 0.7, 0.8])), n_molecules=3)
    >>> overlay = PerConditionHistograms(
    ...     histograms=(ConditionHistogram("low", low), ConditionHistogram("high", high)),
    ...     bin_edges=low.bin_edges,
    ...     value_range=low.value_range,
    ...     density=True,
    ...     per_molecule_equal_weight=False,
    ...     intensity_quantity="corrected",
    ... )
    >>> fig = render_per_condition_histograms(overlay)
    >>> [text.get_text() for text in fig.axes[0].get_legend().get_texts()]
    ['low (N = 2)', 'high (N = 3)']
    """
    series = _as_series(overlay, (PerConditionHistograms,), "PerConditionHistograms")
    if series is None or len(series) == 1:
        one = overlay if series is None else series[0][1]
        fig = _one_per_condition_histograms(one, title=title, figsize=figsize)  # type: ignore[arg-type]
        if series is not None:
            _record_series(fig, series)
        return fig
    _require_shared_grid(
        series,
        (
            ("bin edges", lambda o: o.bin_edges),
            ("value range", lambda o: _range(o.value_range)),
            ("density normalization", lambda o: o.density),
        ),
    )
    slot: dict[str, int] = {}
    for _, o in series:
        for condition in o.condition_ids:
            slot.setdefault(condition, len(slot))
    fig = _new_figure(_panels_figsize(figsize, len(series)))
    axes = _panels(fig, len(series))
    for ax, (label, o) in zip(axes, series, strict=True):
        _condition_panel(ax, o, [slot[c] for c in o.condition_ids], title=_drawn(label))
    fig.suptitle(title)
    _record_series(
        fig, series, display=_small_multiples_display(fig, len(series), color_scale=False)
    )
    return fig


def _one_per_condition_histograms(
    overlay: PerConditionHistograms,
    *,
    title: str = "Per-condition FRET-efficiency histograms",
    figsize: tuple[float, float] | None = None,
) -> Figure:
    """Draw a single result, the figure ``render_per_condition_histograms`` has always drawn."""
    fig = _new_figure(figsize)
    ax = fig.add_subplot()
    _condition_panel(ax, overlay, range(overlay.n_conditions), title=title)
    return fig


def _condition_panel(
    ax: Any, overlay: PerConditionHistograms, slots: Sequence[int] | range, *, title: str
) -> None:
    """Draw one per-condition overlay on ``ax``; condition ``i`` takes style ``slots[i]``.

    The style of a slot is a ``tab10`` colour and, past ten, the next line style. One
    overlay alone gives each condition its own position; small multiples give a condition
    the same slot in every panel.
    """
    edges = np.asarray(overlay.bin_edges, dtype="float64")
    palette = colormaps["tab10"].colors
    for k, ch in zip(slots, overlay.histograms, strict=True):
        own = np.asarray(ch.histogram.bin_edges, dtype="float64")
        if own.shape != edges.shape or not np.array_equal(own, edges):
            raise ValueError(
                f"condition {ch.condition_id!r} is not binned on the overlay's shared grid"
            )
        ax.stairs(
            np.asarray(ch.histogram.counts, dtype="float64"),
            edges,
            fill=False,
            color=palette[k % len(palette)],
            linestyle=_CONDITION_LINESTYLES[(k // len(palette)) % len(_CONDITION_LINESTYLES)],
            lw=1.5,
            label=f"{ch.condition_id} (N = {ch.n_molecules})",
        )
    ax.set_xlim(overlay.value_range)
    ax.set_xlabel("Apparent FRET efficiency $E$")
    ax.set_ylabel("Density" if overlay.density else "Counts")
    ax.set_title(title)
    if overlay.n_conditions:
        ax.legend(loc="upper left", fontsize=8, frameon=False)
    else:
        ax.annotate(
            "No condition has a queried molecule",
            xy=(0.5, 0.5),
            xycoords="axes fraction",
            ha="center",
            va="center",
            fontsize=9,
        )
    ax.annotate(
        f"{_count(overlay.n_conditions, 'condition')} · N = {overlay.total_molecules}",
        xy=(0.97, 0.95),
        xycoords="axes fraction",
        ha="right",
        va="top",
        fontsize=9,
    )


def _sync_state_label(state: int) -> str:
    """A post-sync state selector as a reader sees it: ``-1`` selects any state."""
    return "any" if int(state) < 0 else str(int(state))


@_records_plotted
def render_transition_sync_histogram2d(
    hist: TransitionSyncHistogram2D | Sequence[tuple[str, TransitionSyncHistogram2D]],
    *,
    title: str = "Transition-synchronized heatmap",
    figsize: tuple[float, float] | None = None,
) -> Figure:
    """Render the A2 post-synchronized heatmap: occupancy around the selected transitions.

    The time axis is **relative to the transition**: the heatmap's
    [`time_edges`][tether.analysis.histogram.TransitionSyncHistogram2D.time_edges] run
    negative before it, and a dotted vertical line marks relative time zero, the
    [`sync_preframe`][tether.analysis.histogram.TransitionSyncHistogram2D.sync_preframe]
    column. The annotation names the selected ``from → to`` states (``any`` for ``-1``)
    and the transition and molecule counts.

    **Several series** are drawn as small multiples, one panel per series in series
    order, each titled with its label: one heatmap drawn over another hides both. The
    panels share their axes and one color scale, and one color bar serves them all.

    Parameters
    ----------
    hist : TransitionSyncHistogram2D or sequence of (str, TransitionSyncHistogram2D)
        The transition-aligned heatmap to draw, from
        [`transition_sync_histogram2d`][tether.analysis.histogram.transition_sync_histogram2d]
        or
        [`population_transition_sync_histogram2d`][tether.analysis.histogram.population_transition_sync_histogram2d],
        or an ordered sequence of ``(label, heatmap)`` series. A one-series sequence
        draws the same figure as the bare heatmap. The time axis is drawn in seconds
        when its ``time_dt`` (seconds per frame) is not ``1.0``, and in frames
        otherwise. Apparent FRET efficiency is unitless.
    title : str, optional
        The axes title, or for several series the figure title above the panels. The
        default is ``"Transition-synchronized heatmap"``.
    figsize : tuple of float or None, optional
        The figure size ``(width, height)``, in inches. The default ``None`` uses
        [`DEFAULT_FIGSIZE`][] (6.4 by 4.8 inches) for one heatmap, and a size that fits
        the panels for several series.

    Returns
    -------
    matplotlib.figure.Figure
        A bare figure: it carries no provenance stamp, and no file is written. Pass it to
        [`export_figure`][] to stamp it and write it. The figure has the heatmap axes (one
        per series) and one color bar.

    Raises
    ------
    ValueError
        If ``hist`` is an empty sequence, or a series label is empty or used twice, or if
        two series differ in their time or signal bin edges, frame time, signal range or
        density normalization.
    TypeError
        If ``hist`` is neither a heatmap nor an ordered sequence of ``(label, heatmap)``
        pairs.

    Examples
    --------
    >>> import numpy as np
    >>> from tether.analysis.histogram import transition_sync_histogram2d
    >>> from tether.analysis.plot_export import render_transition_sync_histogram2d
    >>> path = np.array([0, 0, 0, 1, 1, 1])
    >>> signal = np.where(path == 0, 0.2, 0.8)
    >>> hist = transition_sync_histogram2d([(path, signal)], from_state=0, to_state=1)
    >>> fig = render_transition_sync_histogram2d(hist)
    >>> fig.axes[0].get_xlabel()
    'Frames from transition'
    """
    series = _as_series(hist, (TransitionSyncHistogram2D,), "TransitionSyncHistogram2D")
    if series is None or len(series) == 1:
        one = hist if series is None else series[0][1]
        fig = _one_transition_sync_histogram2d(one, title=title, figsize=figsize)  # type: ignore[arg-type]
        if series is not None:
            _record_series(fig, series)
        return fig
    _require_shared_grid(
        series,
        (
            ("time bin edges", lambda h: h.time_edges),
            ("signal bin edges", lambda h: h.signal_edges),
            ("frame time (time_dt)", lambda h: float(h.time_dt)),
            ("signal range", lambda h: _range(h.signal_range)),
            ("density normalization", lambda h: h.density),
        ),
    )
    norm = _shared_norm([np.asarray(h.counts, dtype="float64") for _, h in series])
    fig = _new_figure(_panels_figsize(figsize, len(series)))
    axes = _panels(fig, len(series))
    mesh = None
    for ax, (label, h) in zip(axes, series, strict=True):
        time_edges = np.asarray(h.time_edges, dtype="float64")
        mesh = ax.pcolormesh(
            time_edges,
            np.asarray(h.signal_edges, dtype="float64"),
            np.asarray(h.counts, dtype="float64").T,
            cmap="magma",
            norm=norm,
            shading="flat",
            rasterized=True,
        )
        ax.axvline(0.0, color="w", lw=0.8, ls=":", alpha=0.8)
        seconds = h.time_dt != 1.0
        ax.set_xlabel("Time from transition (s)" if seconds else "Frames from transition")
        ax.set_ylabel("Apparent FRET efficiency $E$")
        ax.set_xlim(float(time_edges[0]), float(time_edges[-1]))
        ax.set_ylim(h.signal_range)
        ax.set_title(_drawn(label))
        window = "single dwell" if h.single_dwell else "fixed window"
        ax.annotate(
            f"{_sync_state_label(h.from_state)} → {_sync_state_label(h.to_state)} ({window})"
            f" · {_count(h.n_transitions, 'transition')} · N = {h.n_molecules}",
            xy=(0.03, 0.95),
            xycoords="axes fraction",
            ha="left",
            va="top",
            color="white",
            fontsize=8,
        )
    fig.colorbar(mesh, ax=axes, label="Density" if series[0][1].density else "Counts")
    fig.suptitle(title)
    _record_series(fig, series, display=_small_multiples_display(fig, len(series)))
    return fig


def _one_transition_sync_histogram2d(
    hist: TransitionSyncHistogram2D,
    *,
    title: str = "Transition-synchronized heatmap",
    figsize: tuple[float, float] | None = None,
) -> Figure:
    """Draw a single result, the figure ``render_transition_sync_histogram2d`` has always drawn."""
    counts = np.asarray(hist.counts, dtype="float64")  # (time_columns, signal_bins)
    time_edges = np.asarray(hist.time_edges, dtype="float64")
    signal_edges = np.asarray(hist.signal_edges, dtype="float64")

    fig = _new_figure(figsize)
    ax = fig.add_subplot()
    # counts is [time, signal]; show time on x, signal on y → transpose so rows=signal.
    mesh = ax.pcolormesh(
        time_edges, signal_edges, counts.T, cmap="magma", shading="flat", rasterized=True
    )
    fig.colorbar(mesh, ax=ax, label="Density" if hist.density else "Counts")
    ax.axvline(0.0, color="w", lw=0.8, ls=":", alpha=0.8)
    seconds = hist.time_dt != 1.0
    ax.set_xlabel("Time from transition (s)" if seconds else "Frames from transition")
    ax.set_ylabel("Apparent FRET efficiency $E$")
    ax.set_xlim(float(time_edges[0]), float(time_edges[-1]))
    ax.set_ylim(hist.signal_range)
    ax.set_title(title)
    window = "single dwell" if hist.single_dwell else "fixed window"
    ax.annotate(
        f"{_sync_state_label(hist.from_state)} → {_sync_state_label(hist.to_state)} ({window})"
        f" · {_count(hist.n_transitions, 'transition')} · N = {hist.n_molecules}",
        xy=(0.03, 0.95),
        xycoords="axes fraction",
        ha="left",
        va="top",
        color="white",
        fontsize=8,
    )
    return fig


@_records_plotted
def render_alpha_shape(
    shape: AlphaShape | Sequence[tuple[str, AlphaShape]],
    *,
    cloud: RawFretCloud | Sequence[RawFretCloud | None] | None = None,
    time_dt: float | None = None,
    title: str = "FRET-cloud support (alpha shape)",
    max_points: int = 20000,
    figsize: tuple[float, float] | None = None,
) -> Figure:
    """Render the α-shape support boundary of the raw FRET cloud (§7.7).

    Draws [`boundary_edges`][tether.analysis.cloud.AlphaShape.boundary_edges] as line
    segments in the original ``(time, E)`` coordinates, optionally over the cloud's
    scatter. A shape with nothing to bound is drawn **empty** — no segment at all — and
    the annotation says which of the two empty states it is: the cloud spans no 2-D
    region ([`no_region`][tether.analysis.cloud.AlphaShape.no_region]), or ``alpha``
    was too small to keep any triangle. A boundary is never fabricated.

    **Several series** are overlaid on one axis, because comparing where two
    populations have support is what the boundary is for: each boundary in its
    [`series_style`][], the cloud of each series (when given) scattered faintly in its
    color, and one note line per series.

    Parameters
    ----------
    shape : AlphaShape or sequence of (str, AlphaShape)
        The α-shape to draw, from
        [`alpha_shape`][tether.analysis.cloud.alpha_shape] or
        [`population_fret_cloud_alpha_shape`][tether.analysis.cloud.population_fret_cloud_alpha_shape],
        or an ordered sequence of ``(label, shape)`` series. A one-series sequence draws
        the same figure as the bare shape. Apparent FRET efficiency is unitless.
    cloud : RawFretCloud or None, or sequence of them, optional
        The [`RawFretCloud`][tether.analysis.cloud.RawFretCloud] that the shape was
        computed from. When it is given, its points are drawn underneath (thinned to
        ``max_points``), its ranges set the axis limits, and its ``time_dt`` sets the
        time unit. With a series sequence, pass one cloud (or ``None``) per series,
        in series order. The default ``None`` draws the boundary alone.
    time_dt : float or None, optional
        The frame duration of the time coordinate of the shape, in seconds per frame.
        It sets the axis label when no ``cloud`` is given: ``Time (s)`` when it is not
        ``1.0``, and ``Frame`` otherwise. The default ``None`` uses the ``time_dt`` of
        ``cloud``, or ``1.0`` when there is no cloud.
    title : str, optional
        The axes title. The default is ``"FRET-cloud support (alpha shape)"``.
    max_points : int, optional
        The most points of ``cloud`` that the scatter draws. The boundary is never
        thinned. The default is 20000.
    figsize : tuple of float or None, optional
        The figure size ``(width, height)``, in inches. The default ``None`` uses
        [`DEFAULT_FIGSIZE`][] (6.4 by 4.8 inches).

    Returns
    -------
    matplotlib.figure.Figure
        A bare figure: it carries no provenance stamp, and no file is written. Pass it to
        [`export_figure`][] to stamp it and write it.

    Raises
    ------
    ValueError
        If the series sequence is empty, a label is blank, repeated or not a string, or
        ``time_dt`` contradicts a cloud. A cloud sequence must match the series count,
        and a single cloud cannot serve several series. Series must share a frame time.
        Any two series with clouds must also share time and signal ranges.
    TypeError
        If ``shape`` or ``cloud`` is outside the types described above.

    Examples
    --------
    >>> import numpy as np
    >>> from tether.analysis.cloud import alpha_shape
    >>> from tether.analysis.plot_export import render_alpha_shape
    >>> t, e = np.meshgrid(np.linspace(0.0, 1.0, 5), np.linspace(0.0, 1.0, 5))
    >>> shape = alpha_shape(np.column_stack([t.ravel(), e.ravel()]), alpha=1.0)
    >>> fig = render_alpha_shape(shape, time_dt=0.1)
    >>> fig.axes[0].get_xlabel()
    'Time (s)'
    """
    series = _as_series(shape, (AlphaShape,), "AlphaShape")
    clouds = _aligned(
        cloud, 1 if series is None else len(series), RawFretCloud, "cloud", bare=series is None
    )
    if series is None or len(series) == 1:
        one = shape if series is None else series[0][1]
        fig = _one_alpha_shape(
            one,  # type: ignore[arg-type]
            cloud=clouds[0],
            time_dt=time_dt,
            title=title,
            max_points=max_points,
            figsize=figsize,
        )
        if series is not None:
            _record_series(fig, series, companions=_cloud_records(clouds, [time_dt]))
        return fig
    dts: list[float] = []
    for (label, _), c in zip(series, clouds, strict=True):
        if c is not None and time_dt is not None and float(time_dt) != float(c.time_dt):
            raise ValueError(
                f"time_dt={time_dt!r} contradicts the cloud of series {label!r}, "
                f"whose time_dt is {c.time_dt!r}"
            )
        dts.append(float(c.time_dt) if c is not None else float(time_dt or 1.0))
    _require_shared_grid(
        [(label, dt) for (label, _), dt in zip(series, dts, strict=True)],
        (("frame time", lambda dt: dt),),
    )
    with_cloud = [(label, c) for (label, _), c in zip(series, clouds, strict=True) if c is not None]
    if with_cloud:
        _require_shared_grid(
            with_cloud,
            (
                ("cloud time range", lambda c: _range(c.time_range)),
                ("cloud signal range", lambda c: _range(c.signal_range)),
            ),
        )
    fig = _new_figure(figsize)
    ax = fig.add_subplot()
    notes: list[str] = []
    handles: list[Any] = []
    for k, ((label, s), c) in enumerate(zip(series, clouds, strict=True)):
        style = series_style(k)
        if c is not None:
            points = np.asarray(c.points, dtype="float64")
            n = points.shape[0]
            if n:
                shown = points[:: int(np.ceil(n / max_points))] if n > max_points else points
                ax.scatter(
                    shown[:, 0], shown[:, 1], s=2, color=style.color, alpha=0.15, linewidths=0
                )
        if not s.is_empty:
            boundary = LineCollection(
                np.asarray(s.boundary_edges, dtype="float64"),
                colors=style.color,
                linestyles=style.linestyle,
                linewidths=1.2,
                label=_drawn(label),
            )
            ax.add_collection(boundary)
            handles.append(boundary)
        notes.append(f"{_drawn(label)}: {_alpha_note(s)} · {s.n_points} points")
    if with_cloud:
        (x_lo, x_hi), (y_lo, y_hi) = (
            _range(with_cloud[0][1].time_range),
            _range(with_cloud[0][1].signal_range),
        )
        for (_, s), c in zip(series, clouds, strict=True):
            if c is None and not s.is_empty:
                # A cloudless boundary has no range of its own to agree with, so the
                # limits widen to hold it rather than cut it off.
                ends = np.asarray(s.boundary_edges, dtype="float64").reshape(-1, 2)
                x_lo, x_hi = min(x_lo, float(ends[:, 0].min())), max(x_hi, float(ends[:, 0].max()))
                y_lo, y_hi = min(y_lo, float(ends[:, 1].min())), max(y_hi, float(ends[:, 1].max()))
        ax.set_xlim(x_lo, x_hi)
        ax.set_ylim(y_lo, y_hi)
    else:
        ax.autoscale_view()
    ax.set_xlabel("Time (s)" if dts[0] != 1.0 else "Frame")
    ax.set_ylabel("Apparent FRET efficiency $E$")
    _title_over_note(ax, title, "\n".join(notes), fontsize=7)
    if handles:
        _series_legend(ax, handles, loc="lower right", fontsize=8, frameon=False)
    _record_series(
        fig,
        series,
        display=_overlay_display(fig, len(series)),
        companions=_cloud_records(clouds, dts),
    )
    return fig


def _title_over_note(ax: Any, title: str, note: str, *, fontsize: int) -> None:
    """Write ``note`` between the title and the axes, clear of an outline that fills them.

    The outline reaches each side of its axes, so no corner is free for a note (#2150). The
    title's distance to the axes is in points, as the note is, so the two stay clear of each
    other at each size of the figure.
    """
    note_height = 1.25 * fontsize * (note.count("\n") + 1)
    ax.set_title(title, pad=note_height + 8)
    ax.annotate(
        note,
        xy=(0, 1),
        xycoords="axes fraction",
        xytext=(0, 4),
        textcoords="offset points",
        ha="left",
        va="bottom",
        fontsize=fontsize,
        in_layout=False,  # the title keeps the room, and a long note must not narrow the axes
    )


def _alpha_note(shape: AlphaShape) -> str:
    """What an α-shape bounds, or which of its two empty states it is in."""
    if not shape.spans_region:
        return f"No 2-D region: {shape.n_points} points cannot be triangulated"
    if shape.n_kept == 0:
        return f"No support at α = {shape.alpha:.3g}: no triangle kept"
    return (
        f"α = {shape.alpha:.3g} · {shape.n_kept} of {shape.n_triangles} triangles"
        f" · area {shape.area:.3g}"
    )


def _cloud_records(
    clouds: Sequence[RawFretCloud | None], dts: Sequence[float | None]
) -> list[dict[str, object]]:
    """Each series' cloud and frame time, as its provenance record.

    A series drawn without a cloud still records ``cloud: None``, so a caller key
    claiming a cloud that was never drawn contradicts the figure and is refused.
    """
    records: list[dict[str, object]] = []
    for c, dt in zip(clouds, dts, strict=True):
        record: dict[str, object] = {"cloud": None if c is None else _result_parameters(c)}
        if dt is not None:
            record["time_dt"] = float(dt)
        records.append(record)
    return records


def _one_alpha_shape(
    shape: AlphaShape,
    *,
    cloud: RawFretCloud | None = None,
    time_dt: float | None = None,
    title: str = "FRET-cloud support (alpha shape)",
    max_points: int = 20000,
    figsize: tuple[float, float] | None = None,
) -> Figure:
    """Draw a single result, the figure ``render_alpha_shape`` has always drawn."""
    if cloud is not None and time_dt is not None and float(time_dt) != float(cloud.time_dt):
        raise ValueError(f"time_dt={time_dt!r} contradicts the cloud's time_dt={cloud.time_dt!r}")
    dt = float(cloud.time_dt) if cloud is not None else float(time_dt or 1.0)

    fig = _new_figure(figsize)
    ax = fig.add_subplot()
    if cloud is not None:
        points = np.asarray(cloud.points, dtype="float64")
        n = points.shape[0]
        if n:
            shown = points[:: int(np.ceil(n / max_points))] if n > max_points else points
            ax.scatter(shown[:, 0], shown[:, 1], s=2, color="#c44e52", alpha=0.25, linewidths=0)
        ax.set_xlim(cloud.time_range)
        ax.set_ylim(cloud.signal_range)
    if not shape.is_empty:
        segments = np.asarray(shape.boundary_edges, dtype="float64")
        ax.add_collection(LineCollection(segments, colors="k", linewidths=1.0))
        if cloud is None:
            ax.autoscale_view()
    note = _alpha_note(shape)
    ax.set_xlabel("Time (s)" if dt != 1.0 else "Frame")
    ax.set_ylabel("Apparent FRET efficiency $E$")
    _title_over_note(ax, title, f"{note}\n{shape.n_points} points", fontsize=8)
    return fig


@_records_plotted
def render_state_number_elbow(
    elbow: StateNumberElbow | Sequence[tuple[str, StateNumberElbow]],
    *,
    title: str = "State-number hint (k-vs-RMSE elbow)",
    figsize: tuple[float, float] | None = None,
) -> Figure:
    """Render the k-vs-RMSE elbow curve and the state count it suggests (§7.7).

    Draws the within-cluster RMSE at each probed ``k``, the first-to-last chord that the
    knee criterion measures from, and — when there is one — the elbow point with a
    vertical guide at ``elbow_k``. The elbow is a heuristic **hint**, not a state count
    of record (the HMM model view is that), and the annotation says so. A curve with no
    interior elbow is drawn without a marker and annotated "no elbow".

    **Several series** are overlaid on one axis, each curve in its [`series_style`][]
    with its elbow (when it has one) circled in its color, and one note line per series.
    The chords are left out, because a dashed chord per series would read as more
    series. The probed ``k`` may differ between series: ``k`` is a count, not a binned
    grid, so the axis carries every ``k`` that any series probed.

    Parameters
    ----------
    elbow : StateNumberElbow or sequence of (str, StateNumberElbow)
        The elbow curve to draw, from
        [`k_rmse_elbow`][tether.analysis.cloud.k_rmse_elbow] or
        [`population_fret_cloud_state_number_elbow`][tether.analysis.cloud.population_fret_cloud_state_number_elbow],
        or an ordered sequence of ``(label, curve)`` series. A one-series sequence draws
        the same figure as the bare curve. The RMSE is in apparent FRET efficiency,
        which is unitless.
    title : str, optional
        The axes title. The default is ``"State-number hint (k-vs-RMSE elbow)"``.
    figsize : tuple of float or None, optional
        The figure size ``(width, height)``, in inches. The default ``None`` uses
        [`DEFAULT_FIGSIZE`][] (6.4 by 4.8 inches).

    Returns
    -------
    matplotlib.figure.Figure
        A bare figure: it carries no provenance stamp, and no file is written. Pass it to
        [`export_figure`][] to stamp it and write it.

    Raises
    ------
    ValueError
        If ``elbow`` is an empty sequence, or a series label is empty or used twice.
    TypeError
        If ``elbow`` is neither a curve nor an ordered sequence of ``(label, curve)`` pairs.

    Examples
    --------
    >>> import numpy as np
    >>> from tether.analysis.cloud import k_rmse_elbow
    >>> from tether.analysis.plot_export import render_state_number_elbow
    >>> values = np.array([0.2, 0.21, 0.19, 0.5, 0.51, 0.49, 0.8, 0.81, 0.79])
    >>> elbow = k_rmse_elbow(values, k_max=5)
    >>> fig = render_state_number_elbow(elbow)
    >>> len(fig.axes)
    1
    """
    series = _as_series(elbow, (StateNumberElbow,), "StateNumberElbow")
    if series is None or len(series) == 1:
        one = elbow if series is None else series[0][1]
        fig = _one_state_number_elbow(one, title=title, figsize=figsize)  # type: ignore[arg-type]
        if series is not None:
            _record_series(fig, series)
        return fig
    fig = _new_figure(figsize)
    ax = fig.add_subplot()
    notes: list[str] = []
    probed: set[int] = set()
    handles: list[Any] = []
    for k, (label, e) in enumerate(series):
        style = series_style(k)
        ks = np.asarray(e.k_values, dtype="int64")
        rmse = np.asarray(e.rmse, dtype="float64")
        probed.update(int(v) for v in ks)
        if ks.size:
            (line,) = ax.plot(
                ks,
                rmse,
                marker="o",
                color=style.color,
                ls=style.linestyle,
                ms=4,
                lw=1.2,
                label=_drawn(label),
            )
            handles.append(line)
        if e.elbow_k is not None:
            (at,) = np.flatnonzero(ks == int(e.elbow_k))
            ax.plot([ks[at]], [rmse[at]], "o", ms=9, mfc="none", mec=style.color, mew=1.5)
            notes.append(
                f"{_drawn(label)}: suggested k = {e.elbow_k} · {e.n_samples} samples"
                f" · seed {e.seed}"
            )
        else:
            notes.append(f"{_drawn(label)}: no elbow · {e.n_samples} samples · seed {e.seed}")
    if probed:
        ax.set_xticks(sorted(probed))
        _series_legend(ax, handles, loc="upper right", fontsize=8, frameon=False)
    ax.set_xlabel("Number of clusters $k$")
    ax.set_ylabel("Within-cluster RMSE of apparent $E$")
    ax.set_title(title)
    notes.append("The elbow is a hint; the HMM state count is of record")
    ax.annotate(
        "\n".join(notes),
        xy=(0.97, 0.70),
        xycoords="axes fraction",
        ha="right",
        va="top",
        fontsize=7,
    )
    _record_series(fig, series, display=_overlay_display(fig, len(series)))
    return fig


def _one_state_number_elbow(
    elbow: StateNumberElbow,
    *,
    title: str = "State-number hint (k-vs-RMSE elbow)",
    figsize: tuple[float, float] | None = None,
) -> Figure:
    """Draw a single result, the figure ``render_state_number_elbow`` has always drawn."""
    ks = np.asarray(elbow.k_values, dtype="int64")
    rmse = np.asarray(elbow.rmse, dtype="float64")

    fig = _new_figure(figsize)
    ax = fig.add_subplot()
    if ks.size:
        ax.plot(ks, rmse, "o-", color="#4c72b0", ms=4, lw=1.2, label="RMSE")
        ax.set_xticks(ks)
    if ks.size >= 2:
        ax.plot(
            [ks[0], ks[-1]],
            [rmse[0], rmse[-1]],
            color="0.5",
            lw=0.8,
            ls="--",
            label="chord",
        )
    if elbow.elbow_k is not None:
        (at,) = np.flatnonzero(ks == int(elbow.elbow_k))
        ax.axvline(float(elbow.elbow_k), color="#c44e52", lw=0.8, ls=":")
        ax.plot(
            [ks[at]],
            [rmse[at]],
            "o",
            ms=9,
            mfc="none",
            mec="#c44e52",
            mew=1.5,
            label=f"elbow k = {elbow.elbow_k}",
        )
        note = f"Suggested k = {elbow.elbow_k} (hint; the HMM state count is of record)"
    else:
        note = "No elbow (fewer than three k, or a flat curve)"
    ax.set_xlabel("Number of clusters $k$")
    ax.set_ylabel("Within-cluster RMSE of apparent $E$")
    ax.set_title(title)
    if ks.size:
        ax.legend(loc="upper right", fontsize=8, frameon=False)
    ax.annotate(
        f"{note}\n{elbow.n_samples} samples · seed {elbow.seed}",
        xy=(0.97, 0.70),
        xycoords="axes fraction",
        ha="right",
        va="top",
        fontsize=8,
    )
    return fig


@_records_plotted
def render_population_anticorrelation(
    population: PopulationAnticorrelation | Sequence[tuple[str, PopulationAnticorrelation]],
    *,
    title: str = "Donor–acceptor anticorrelation events",
    figsize: tuple[float, float] | None = None,
) -> Figure:
    """Render the population's anticorrelation events as a per-molecule raster (§7.7).

    The raster has one row for each scanned molecule, in the store order of the
    population (top to bottom). Each event is drawn as a bar over its ``[start, stop)``
    frame span, colored by its peak strength ``|lag-0|``, and a tick marks the peak frame
    of each event. A molecule scanned with no event keeps its empty row, so the raster
    shows how many molecules had none. Up to 30 molecules, each row is labeled by its
    ``molecule_key``. Above 30, the rows are labeled by index.

    **Several series** are drawn as small multiples stacked top to bottom in series
    order, one raster per series, each titled with its label: a row is one molecule of
    one series, so two rasters cannot share rows. The panels share the frame axis and
    the one ``|lag-0|`` color bar.

    Parameters
    ----------
    population : PopulationAnticorrelation or sequence of (str, PopulationAnticorrelation)
        The per-molecule scans to draw, from
        [`population_anticorrelation_events`][tether.analysis.anticorrelation.population_anticorrelation_events],
        or an ordered sequence of ``(label, population)`` series. A one-series sequence
        draws the same figure as the bare population. The frame axis is in frames of
        the analysis window, and the correlation is unitless.
    title : str, optional
        The axes title, or for several series the figure title above the panels. The
        default is ``"Donor–acceptor anticorrelation events"``.
    figsize : tuple of float or None, optional
        The figure size ``(width, height)``, in inches. The default ``None`` uses
        [`DEFAULT_FIGSIZE`][] (6.4 by 4.8 inches) for one population, and a size that fits
        the panels for several series.

    Returns
    -------
    matplotlib.figure.Figure
        A bare figure: it carries no provenance stamp, and no file is written. Pass it to
        [`export_figure`][] to stamp it and write it. The figure has the raster axes (one
        per series) and one color bar.

    Raises
    ------
    ValueError
        If ``population`` is an empty sequence, or a series label is empty or used twice.
    TypeError
        If ``population`` is neither a population nor an ordered sequence of ``(label,
        population)`` pairs.

    Examples
    --------
    >>> import numpy as np
    >>> from tether.analysis.anticorrelation import (
    ...     MoleculeAnticorrelation,
    ...     PopulationAnticorrelation,
    ...     find_anticorrelation_events,
    ... )
    >>> from tether.analysis.plot_export import render_population_anticorrelation
    >>> donor = 500.0 + np.arange(60.0)
    >>> scan = find_anticorrelation_events(donor, 0.5 * donor)
    >>> population = PopulationAnticorrelation(
    ...     molecules=(MoleculeAnticorrelation("m0", scan),),
    ...     window=scan.window,
    ...     step=scan.step,
    ...     min_magnitude=scan.min_magnitude,
    ...     min_windows=scan.min_windows,
    ...     n_molecules=1,
    ...     n_events=scan.n_events,
    ... )
    >>> fig = render_population_anticorrelation(population)
    >>> [label.get_text() for label in fig.axes[0].get_yticklabels()]
    ['m0']
    """
    series = _as_series(population, (PopulationAnticorrelation,), "PopulationAnticorrelation")
    if series is None or len(series) == 1:
        one = population if series is None else series[0][1]
        fig = _one_population_anticorrelation(one, title=title, figsize=figsize)  # type: ignore[arg-type]
        if series is not None:
            _record_series(fig, series)
        return fig
    n = len(series)
    fig = _new_figure(figsize or (DEFAULT_FIGSIZE[0], 2.4 * n + 0.8))
    axes = list(fig.subplots(n, 1, sharex=True, squeeze=False).ravel())
    cmap = colormaps["viridis"]
    norm = Normalize(vmin=0.0, vmax=1.0)
    longest = max((m.scan.n_frames for _, p in series for m in p.molecules), default=0)
    for ax, (label, p) in zip(axes, series, strict=True):
        _anticorrelation_rows(ax, p, cmap, norm)
        ax.set_xlim(0.0, float(max(longest, 1)))
        ax.set_ylabel("Molecule")
        ax.set_title(_drawn(label))
    axes[-1].set_xlabel("Frame (analysis window)")
    fig.colorbar(ScalarMappable(norm=norm, cmap=cmap), ax=axes, label="Peak |lag-0| correlation")
    fig.suptitle(title)
    _record_series(fig, series, display=_small_multiples_display(fig, n))
    return fig


def _one_population_anticorrelation(
    population: PopulationAnticorrelation,
    *,
    title: str = "Donor–acceptor anticorrelation events",
    figsize: tuple[float, float] | None = None,
) -> Figure:
    """Draw a single result, the figure ``render_population_anticorrelation`` has always drawn."""
    molecules = population.molecules
    cmap = colormaps["viridis"]
    norm = Normalize(vmin=0.0, vmax=1.0)

    fig = _new_figure(figsize)
    ax = fig.add_subplot()
    _anticorrelation_rows(ax, population, cmap, norm)
    fig.colorbar(ScalarMappable(norm=norm, cmap=cmap), ax=ax, label="Peak |lag-0| correlation")
    longest = max((mol.scan.n_frames for mol in molecules), default=0)
    ax.set_xlim(0.0, float(max(longest, 1)))
    ax.set_xlabel("Frame (analysis window)")
    ax.set_ylabel("Molecule")
    ax.set_title(title)
    return fig


def _anticorrelation_rows(
    ax: Any, population: PopulationAnticorrelation, cmap: Any, norm: Normalize
) -> None:
    """Draw one population's event raster on ``ax``: its rows, ticks and notes."""
    molecules = population.molecules
    peaks_x: list[float] = []
    peaks_y: list[float] = []
    for row, mol in enumerate(molecules):
        events = mol.scan.events
        if not events:
            continue
        ax.broken_barh(
            [(float(e.start), float(e.n_frames)) for e in events],
            (row - 0.35, 0.7),
            facecolors=[cmap(norm(e.peak_magnitude)) for e in events],
            edgecolors="none",
        )
        peaks_x.extend(float(e.peak_frame) for e in events)
        peaks_y.extend(float(row) for _ in events)
    if peaks_x:
        ax.plot(peaks_x, peaks_y, "|", color="k", ms=8, mew=1.0, ls="none", label="peak")
    n_rows = len(molecules)
    ax.set_ylim(n_rows - 0.5 if n_rows else 0.5, -0.5)
    if n_rows <= _ANTICORR_MAX_KEY_LABELS:
        ax.set_yticks(range(n_rows))
        ax.set_yticklabels([mol.molecule_key for mol in molecules], fontsize=6)
    if not n_rows:
        ax.annotate(
            "No molecule was long enough to scan",
            xy=(0.5, 0.5),
            xycoords="axes fraction",
            ha="center",
            va="center",
            fontsize=9,
        )
    ax.annotate(
        f"{_count(population.n_events, 'event')} · N = {population.n_molecules}"
        f" · window {population.window}",
        xy=(0.97, 0.02),
        xycoords="axes fraction",
        ha="right",
        va="bottom",
        fontsize=8,
    )


@_records_plotted
def render_successive_frame_cloud(
    cloud: SuccessiveFrameCloud | Sequence[tuple[str, SuccessiveFrameCloud]],
    *,
    title: str = "Successive-frame FRET cloud",
    max_points: int = 20000,
    figsize: tuple[float, float] | None = None,
) -> Figure:
    """Render the successive-frame FRET cloud: E at frame *i* against E at frame *i* + 1.

    The figure draws the density surface, the highest-density-region contours at the
    cloud's coverages, the ``(E(i), E(i+1))`` pairs as points, the k-means centroids as
    crosses and the diagonal ``E(i+1) = E(i)`` as a dashed line (#1085, PRD §7.7). A
    molecule that stays in one state puts its pairs on the diagonal; a transition puts one
    pair off it. This is not the raw FRET cloud of
    [`render_raw_fret_cloud`][], which draws E against time.

    **Several series** are drawn as small multiples, one panel per series in series
    order, each titled with its label: two clouds and two density surfaces drawn over
    each other hide each other. The panels share their axes and one color scale for
    the density surfaces. The record of each series in the provenance file also holds
    the analysis provenance of its cloud under ``"analysis"``: the analysis name, the
    Tether version and every parameter that made it, the ``molecule_key`` list included.
    A **bare cloud** records the same analysis provenance on the figure, and
    [`export_figure`][] writes it to the provenance file under ``parameters.analysis``,
    so the integer ``molecule`` positions of the ``data`` table can be traced back to
    their molecules (#1418).

    Parameters
    ----------
    cloud : SuccessiveFrameCloud or sequence of (str, SuccessiveFrameCloud)
        The cloud to draw, from
        [`successive_frame_cloud`][tether.analysis.successive.successive_frame_cloud] or
        [`population_successive_frame_cloud`][tether.analysis.successive.population_successive_frame_cloud],
        or an ordered sequence of ``(label, cloud)`` series. A one-series sequence draws
        the same figure as the bare cloud. Apparent FRET efficiency is unitless.
    title : str, optional
        The axes title, or for several series the figure title above the panels. The
        default is ``"Successive-frame FRET cloud"``.
    max_points : int, optional
        The most pairs the scatter draws, so that a vector file stays a manageable size.
        Above it the scatter shows every n-th pair. For several series the cap applies to
        the scatter of each panel. The cap changes neither the density surface nor the
        centroids, which were computed from every pair. The default is 20000.
    figsize : tuple of float or None, optional
        The figure size ``(width, height)``, in inches. The default ``None`` uses
        [`DEFAULT_FIGSIZE`][] (6.4 by 4.8 inches) for one cloud, and a size that fits
        the panels for several series.

    Returns
    -------
    matplotlib.figure.Figure
        A bare figure: it carries no provenance stamp, and no file is written. Pass it to
        [`export_figure`][] to stamp it and write it. The figure has the cloud axes (one
        per series), and a color bar when a cloud carries a density surface.

    Raises
    ------
    ValueError
        If ``cloud`` is an empty sequence, or a series label is empty or used twice, or if
        two series differ in their density grid.
    TypeError
        If ``cloud`` is neither a cloud nor an ordered sequence of ``(label, cloud)`` pairs.

    Examples
    --------
    >>> import numpy as np
    >>> from tether.analysis.successive import successive_frame_cloud
    >>> from tether.analysis.plot_export import render_successive_frame_cloud
    >>> traces = [np.array([0.2, 0.25, 0.8, 0.75]), np.array([0.8, 0.2, 0.25, 0.2])]
    >>> fig = render_successive_frame_cloud(successive_frame_cloud(traces, grid_points=20))
    >>> [ax.get_label() for ax in fig.axes]
    ['', '<colorbar>']
    """
    series = _as_series(cloud, (SuccessiveFrameCloud,), "SuccessiveFrameCloud")
    if series is None or len(series) == 1:
        one = cloud if series is None else series[0][1]
        fig = _new_figure(figsize)
        ax = fig.add_subplot()
        mesh = _successive_panel(ax, one, max_points=max_points, norm=None)  # type: ignore[arg-type]
        if mesh is not None:
            fig.colorbar(mesh, ax=ax, label="KDE density")
        ax.set_title(title)
        if series is not None:
            _record_series(fig, series, companions=_successive_records(series))
        else:
            setattr(fig, _ANALYSIS_ATTR, _finite(copy.deepcopy(one.provenance)))  # type: ignore[union-attr]
        return fig
    _require_shared_grid(series, (("density grid", lambda c: np.asarray(c.grid)),))
    surfaces = [np.asarray(c.density, dtype="float64") for _, c in series if c.density is not None]
    norm = _shared_norm(surfaces)
    fig = _new_figure(_panels_figsize(figsize, len(series)))
    axes = _panels(fig, len(series))
    mesh = None
    for ax, (label, c) in zip(axes, series, strict=True):
        mesh = _successive_panel(ax, c, max_points=max_points, norm=norm) or mesh
        ax.set_title(_drawn(label))
    if mesh is not None:
        fig.colorbar(mesh, ax=axes, label="KDE density")
    fig.suptitle(title)
    _record_series(
        fig,
        series,
        display=_small_multiples_display(fig, len(series), color_scale=mesh is not None),
        companions=_successive_records(series),
    )
    return fig


def _successive_records(
    series: Sequence[tuple[str, SuccessiveFrameCloud]],
) -> list[dict[str, object]]:
    """Each series' analysis provenance, as its provenance record (``"analysis"``)."""
    return [{"analysis": _finite(copy.deepcopy(c.provenance))} for _, c in series]


def _successive_panel(
    ax: Any, cloud: SuccessiveFrameCloud, *, max_points: int, norm: Normalize | None
) -> Any:
    """Draw one successive-frame cloud on ``ax``; return its density mesh, or ``None``."""
    grid = np.asarray(cloud.grid, dtype="float64")
    lo, hi = float(grid[0]), float(grid[-1])
    mesh = None
    if cloud.density is not None:
        density = np.asarray(cloud.density, dtype="float64")  # [E(i), E(i+1)]
        # Rasterized, so a 200 x 200 surface stays one image in a vector file.
        mesh = ax.pcolormesh(
            grid, grid, density.T, cmap="Blues", norm=norm, shading="nearest", rasterized=True
        )
        if cloud.hdr_levels is not None:
            levels = np.asarray(cloud.hdr_levels, dtype="float64")
            levels = np.unique(levels[np.isfinite(levels) & (levels > 0)])
            if levels.size:
                ax.contour(
                    grid, grid, density.T, levels=levels, colors="k", linewidths=0.7, alpha=0.7
                )
    pairs = np.asarray(cloud.pairs.pairs, dtype="float64").reshape(-1, 2)
    n = pairs.shape[0]
    if n:
        shown = pairs[:: int(np.ceil(n / max_points))] if n > max_points else pairs
        ax.scatter(shown[:, 0], shown[:, 1], s=2, color="#c44e52", alpha=0.25, linewidths=0)
    ax.plot([lo, hi], [lo, hi], ls="--", color="0.4", lw=0.8)
    if cloud.centroids is not None:
        centroids = np.asarray(cloud.centroids, dtype="float64")
        ax.plot(
            centroids[:, 0],
            centroids[:, 1],
            "X",
            ms=8,
            color="#e69f00",
            mec="k",
            mew=0.8,
            ls="none",
        )
    ax.set_xlim(lo, hi)
    ax.set_ylim(lo, hi)
    ax.set_aspect("equal")
    ax.set_xlabel("Apparent FRET efficiency $E$ at frame $i$")
    ax.set_ylabel("Apparent FRET efficiency $E$ at frame $i + 1$")
    ax.annotate(
        f"{_count(cloud.n_pairs, 'pair')} · N = {cloud.n_molecules}"
        f" · {_count(cloud.n_centroids, 'centroid')}",
        xy=(0.03, 0.97),
        xycoords="axes fraction",
        ha="left",
        va="top",
        fontsize=8,
    )
    return mesh
