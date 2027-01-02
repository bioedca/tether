# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""Embedded napari movie panel — the FR-ROUNDTRIP movie surface (PRD §4.1, §7.3).

[`NapariMoviePanel`][] wraps a single `napari.Viewer` that displays a
lazy TIRF movie (any [`tether.io.adapters.MovieSource`][]) as a 2-D image layer with
**donor/acceptor spot points + integration-aperture overlays**, and switches
between **multiple movies** for a multi-movie experiment (PRD §7.3: "an embedded
napari movie panel showing the lazy movie + donor/acceptor points + aperture
overlays, with a movie switcher for multi-movie experiments").

* [`set_movie`][tether.gui.movie_panel.NapariMoviePanel.set_movie] displays one movie (the M0
  single-movie contract, unchanged).
* [`add_movie`][tether.gui.movie_panel.NapariMoviePanel.add_movie] registers a movie — optionally
  with a [`MovieOverlay`][] of
  donor/acceptor spot coordinates — and
  [`set_active_movie`][tether.gui.movie_panel.NapariMoviePanel.set_active_movie] switches which is
  shown; [`switcher`][tether.gui.movie_panel.NapariMoviePanel.switcher] is a ready
  `QComboBox` a host can
  place to drive the switch. The napari Qt window is exposed as
  [`qt_window`][tether.gui.movie_panel.NapariMoviePanel.qt_window]
  so the Tether shell can embed it: the shell docks it in Curate and correct and drives
  [`set_active_movie`][tether.gui.movie_panel.NapariMoviePanel.set_active_movie] from its own
  movie switcher, so it never builds this one (#356).
* [`center_on`][tether.gui.movie_panel.NapariMoviePanel.center_on] and
  [`connect_spot_click`][tether.gui.movie_panel.NapariMoviePanel.connect_spot_click] are the napari
  half of the trace↔movie round-trip (PRD §7.3, §5.2; the shell wires it in #357):
  centre the camera on a spot (trace → movie) and receive a canvas click (movie → trace).
  The resolver that drives them lives in [`tether.gui.roundtrip`][].
* [`current_frame`][tether.gui.movie_panel.NapariMoviePanel.current_frame],
  [`set_frame`][tether.gui.movie_panel.NapariMoviePanel.set_frame] and
  [`connect_frame_changed`][tether.gui.movie_panel.NapariMoviePanel.connect_frame_changed]
  are the napari half of the synchronized scrubbing between the trace dock's frame cursor
  and the movie's time slider (#366; [`FrameLink`][tether.gui.roundtrip.FrameLink]). A movie
  switch keeps the frame shown.

**Overlays.** Molecule spot positions are frame-independent, so a plain **2-D**
Points layer (``[row, col]``) rides over every frame of the ``(T, H, W)`` movie as
it is scrubbed. Each channel gets a small centre marker (donor green / acceptor
red, matching the pyqtgraph trace dock, PRD Appendix C D1) plus a ring drawn at the
integration-aperture PSF-disk radius (default 3 px, PRD Appendix E / §11.2). A
movie switch replaces the single image layer and updates the overlay layers in
place, so switching never piles up layers and only the active movie's ``memmap``
is displayed. Resolving a molecule to a displayed spot (and back) is the
round-trip resolver's job ([`tether.gui.roundtrip`][]); the panel stays
presentational, exposing only the camera-centre / click seam it drives.

**Byte order.** The reference acquisitions are big-endian ``>u2`` (PRD Appendix A);
[`tether.io.movie.MovieReader`][] preserves that on-disk order so the lazy ``memmap`` stays
zero-copy. GL textures, however, interpret 16-bit pixel bytes in the host's
**native** order, so uploading big-endian bytes would render garbled. The panel
therefore converts to native order **at the display boundary**, and does so
**lazily, one frame at a time** (`_NativeDisplayArray`): napari slices a
single frame per redraw, so only that frame is byte-swapped and the ≈0.9 GB stack
never materializes. Movies already in native order are passed through untouched
(zero copy). Explicit ``contrast_limits`` (sampled from the first frame) keep
napari from scanning the whole array to auto-range it.

**Detail level** (#1949). napari's own window carries a menu bar, a layer list, layer
controls, a console, hints in its status bar and buttons for 3-D, grid and a new layer. None of
that is Tether's, and with it a user could delete or restyle the overlays. The panel hides it
all and adds a bar of its own: a **Contrast** slider, which sets the white point of the image,
and **Fit to view**. At the **Simple** level (the default) that is all there is: the overlay
layers cannot be edited, and the keys napari binds on the canvas do nothing there except the
arrow keys, which step the frame. A refused key goes on to the dock that holds the panel, so a
curation key still reaches the Tether window. At the **Expert** level
([`set_expert`][tether.gui.movie_panel.NapariMoviePanel.set_expert]) a **Layer controls**
button of the bar shows napari's layer list, layer controls and status bar, and napari's keys
act as in napari. The menu bar stays hidden at both levels: its actions carry shortcuts
(``Ctrl+W``, ``Ctrl+Q``) that would collide with the File menu's.

**Surround.** napari draws the canvas around the image in its theme's colour, white in the light
theme. The panel draws it in the Tether window colour of the active theme instead, so the movie
sits on the window as the trace plots do. With no movie the canvas is that colour alone: napari's
welcome screen, with its logo and shortcuts, never shows (#2648).

**Qt binding.** This module is the boundary with napari, so its one Qt import, the
[`switcher`][tether.gui.movie_panel.NapariMoviePanel.switcher] combo box, comes from
``qtpy``, not ``pyqtgraph.Qt`` (the convention of the rest of [`tether.gui`][]).
napari builds its window and widgets through ``qtpy``, and the switcher is placed next
to them, so it must come from the binding napari selected.
"""

from __future__ import annotations

import math
import sys
import weakref
from dataclasses import dataclass
from typing import TYPE_CHECKING

import numpy as np

from tether.gui import theme
from tether.services.movies import movie_frames

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator

    import napari
    from qtpy.QtWidgets import QAbstractButton, QComboBox, QSlider, QWidget

    from tether.io.adapters import MovieSource

__all__ = ["MovieOverlay", "NapariMoviePanel"]

_MOVIE_LAYER_NAME = "movie"
_DONOR_LAYER_NAME = "donor"
_ACCEPTOR_LAYER_NAME = "acceptor"
_DONOR_APERTURE_LAYER_NAME = "donor aperture"
_ACCEPTOR_APERTURE_LAYER_NAME = "acceptor aperture"

# Familiar smFRET channel colours: the donor and acceptor tokens of tether.gui.theme,
# so they match the pyqtgraph trace dock (PRD §7.3 / Appendix C D1). The tokens are
# hex strings, which napari/vispy parses unambiguously as a single colour.
_TRANSPARENT = theme.TRANSPARENT

# Overlay marker sizes, in movie pixels (napari Points ``size`` is the marker
# **diameter**). The centre marker is a small dot; the aperture ring is drawn at
# the PSF-disk diameter (2 × radius).
_CENTER_MARKER_DIAMETER = 3.0
_DEFAULT_APERTURE_RADIUS = 3.0  # Deep-LASI PSF disk radius (PRD Appendix E, §11.2)

#: The names of the panel's own bar and its controls (#1949).
TOOLBAR_TITLE = "Movie controls"
CONTRAST_LABEL = "Contrast"
FIT_LABEL = "Fit to view"
LAYER_CONTROLS_LABEL = "Layer controls"
#: How far above the first frame's brightest value the Contrast slider reaches, as a multiple of
#: that frame's range: a white point up to twice the range dims a bright movie.
_CONTRAST_REACH = 2
#: The Contrast slider's positions, 1 to this; each maps to a white point in the movie's units, so
#: a movie of any intensity range fits a Qt slider, whose bounds are 32-bit ints.
_CONTRAST_STEPS = 1000


class _NativeDisplayArray:
    """Lazy native-byte-order adapter over a movie array for GL display.

    Presents the same ``(n_frames, H, W)`` shape as the wrapped array but reports
    a **native**-order dtype; indexing returns the touched slice converted to
    native order. Used only when the source is non-native (big-endian); native
    sources are passed through directly. Supports the array-like protocol napari
    needs (``shape``/``dtype``/``ndim``/``__getitem__``), the same way napari
    accepts dask/zarr lazy arrays.
    """

    def __init__(self, base: np.ndarray) -> None:
        self._base = base
        self.shape: tuple[int, ...] = tuple(base.shape)
        self.ndim: int = base.ndim
        self.dtype: np.dtype = base.dtype.newbyteorder("=")

    @property
    def size(self) -> int:
        return int(np.prod(self.shape)) if self.shape else 1

    def __len__(self) -> int:
        return self.shape[0]

    def __getitem__(self, index: object) -> np.ndarray:
        # ``astype`` to the native-order dtype performs a value-preserving byte
        # swap on just the sliced data (typically one frame), not the whole stack.
        return np.asarray(self._base[index]).astype(self.dtype)

    def __array__(self, dtype: np.dtype | None = None, copy: bool | None = None) -> np.ndarray:
        # Fallback only; the per-frame ``__getitem__`` path is what napari uses
        # for slicing. This adapter always byte-swaps to native order, so it can
        # never return a no-copy view — honour the NumPy 2.x ``copy`` contract by
        # rejecting ``copy=False`` (NumPy 1.x never passes ``copy``).
        if copy is False:
            raise ValueError(
                "_NativeDisplayArray.__array__ always byte-swaps to native order; "
                "a zero-copy array (copy=False) is not possible."
            )
        out = np.asarray(self._base).astype(self.dtype)
        return out if dtype is None else out.astype(dtype, copy=False)

    def __iter__(self) -> Iterator[np.ndarray]:
        for i in range(self.shape[0]):
            yield self[i]


def _display_array(data: np.ndarray) -> np.ndarray | _NativeDisplayArray:
    """Return ``data`` in native byte order for GL display, lazily if non-native."""
    if data.dtype.byteorder in ("=", "|"):
        return data
    # Resolve explicit '<'/'>' against the host so the platform's own order is a
    # pass-through (zero copy); only a genuinely foreign order is wrapped.
    native = "<" if sys.byteorder == "little" else ">"
    if data.dtype.byteorder == native:
        return data
    return _NativeDisplayArray(data)


def _first_frame_contrast(data: np.ndarray) -> list[int]:
    """Cheap [lo, hi] contrast limits sampled from the first frame (native order).

    Reading one frame keeps the auto-range off the full ≈0.9 GB stack. A flat
    first frame (lo == hi) is widened by one so napari gets a valid range.
    """
    frame = np.asarray(data[0]).astype(data.dtype.newbyteorder("="))
    lo, hi = int(frame.min()), int(frame.max())
    if hi <= lo:
        hi = lo + 1
    return [lo, hi]


def _validate_xy(xy: object, name: str) -> np.ndarray:
    """Validate an ``(N, 2)`` ``[x, y]`` spot-coordinate array (empty allowed).

    Returns a read-only ``float64`` copy so the immutable [`MovieOverlay`][]
    never aliases the caller's buffer. An empty 1-D input (e.g. ``[]``) normalises
    to a read-only ``(0, 2)``; any other non-``(N, 2)`` shape — including a
    malformed empty like ``(0, 3)`` — is rejected rather than silently normalised.
    """
    arr = np.asarray(xy, dtype=np.float64)
    if arr.ndim == 1 and arr.size == 0:
        arr = np.empty((0, 2), dtype=np.float64)
    elif arr.ndim != 2 or arr.shape[1] != 2:
        raise ValueError(f"{name} must be an (N, 2) [x, y] array, got shape {arr.shape}")
    if not np.isfinite(arr).all():
        raise ValueError(f"{name} must be finite")
    out = arr.copy()
    out.setflags(write=False)
    return out


def _hide_idle_marker(layer, marker) -> None:
    """Draw ``marker``, napari's highlight of the spots of ``layer``, only while it has one.

    With no spot highlighted, napari 0.5.6 still draws one marker of size 0 with an edge above 0.
    At some canvas sizes and with some graphics drivers that came out as a large blue square over
    the movie (#2475). A new slice changes the highlight without a ``highlight`` event, so
    ``set_data``, which follows it, is watched too.
    """

    def follow(_event: object = None) -> None:
        marker.visible = len(layer._highlight_index) > 0

    layer.events.highlight.connect(follow)
    layer.events.set_data.connect(follow)
    follow()


def _free_gl_objects(native, gl_context) -> None:
    """Delete all that vispy made in the OpenGL context of ``native``, its canvas widget (#2430).

    vispy deletes a texture with a command that the next draw runs, and a canvas that closes draws
    no more. Nor does the end of the context free it, because Qt shares the contexts of an
    application: a texture lives as long as any of them. So each closed viewer kept its image, in
    the memory of the process or of the graphics card. A canvas that never drew has no context.

    A framebuffer is the one kind that contexts do not share: it ends with the context that made
    it, and in the new context of a viewer that floated its name can be a framebuffer of Qt.
    """
    from qtpy.QtGui import QOpenGLContext
    from vispy.gloo.glir import GlirFrameBuffer

    if not native.isValid():
        return
    native.makeCurrent()
    if QOpenGLContext.currentContext() is None:
        return
    try:
        gl_context.glir.clear()  # commands for a draw that will not come
        parser = gl_context.shared.parser
        made = list(parser._objects.items())
        parser.parse([("DELETE", i) for i, ob in made if not isinstance(ob, GlirFrameBuffer)])
    finally:
        native.doneCurrent()


def _hide_welcome_screen(qt_viewer) -> None:
    """Keep napari's welcome screen out of ``qt_viewer``, so that a viewer with no layer is empty.

    napari 0.5.6 shows that screen each time the last layer goes: its logo and shortcuts of its
    own window, which do not do that in Tether (#2648).
    """
    qt_viewer.set_welcome_visible(False)


def _to_rowcol(xy: np.ndarray) -> np.ndarray:
    """Convert ``(N, 2)`` ``[x, y]`` = ``[col, row]`` to napari ``(N, 2)`` ``[row, col]``.

    napari Points live in ``[row, col]`` order, the transpose of the ``[x, y]``
    convention the imaging layer uses (``detect_spots`` / ``donor_xy``). An empty
    input maps to a ``(0, 2)`` array so an empty Points layer stays 2-D.
    """
    arr = np.asarray(xy, dtype=np.float64)
    if arr.size == 0:
        return np.empty((0, 2), dtype=np.float64)
    return arr[:, ::-1].astype(np.float64, copy=True)


@dataclass(frozen=True)
class MovieOverlay:
    """Donor/acceptor spot positions to overlay on one movie (PRD §7.3, §5.2).

    Coordinates are ``[x, y]`` = ``[column, row]`` in the **displayed movie's**
    pixel frame (the full dual-channel frame the panel shows) — the same ``[x, y]``
    convention as [`tether.imaging.detect.detect_spots`][] and the ``/molecules``
    ``donor_xy`` / ``acceptor_xy`` fields (§5.1). The panel draws a small centre
    marker at each spot plus a ring at the integration-aperture (PSF-disk) radius.

    Parameters
    ----------
    donor_xy, acceptor_xy:
        ``(N, 2)`` ``[x, y]`` spot centres (each may be empty).
    aperture_radius:
        PSF-disk radius in px for the aperture ring (default 3, the Deep-LASI disk
        radius; PRD Appendix E / §11.2).
    """

    donor_xy: np.ndarray
    acceptor_xy: np.ndarray
    aperture_radius: float = _DEFAULT_APERTURE_RADIUS

    def __post_init__(self) -> None:
        object.__setattr__(self, "donor_xy", _validate_xy(self.donor_xy, "donor_xy"))
        object.__setattr__(self, "acceptor_xy", _validate_xy(self.acceptor_xy, "acceptor_xy"))
        if not (math.isfinite(self.aperture_radius) and float(self.aperture_radius) > 0.0):
            raise ValueError(
                f"aperture_radius must be a finite positive number, got {self.aperture_radius!r}"
            )


@dataclass(frozen=True)
class _MovieEntry:
    """One registered movie: its GL-ready display array, contrast, overlay, label."""

    display: object  # np.ndarray or _NativeDisplayArray (array-like napari accepts)
    contrast: list[int]
    overlay: MovieOverlay | None
    name: str


class NapariMoviePanel:
    """A napari viewer showing lazy TIRF movies with donor/acceptor overlays.

    Create the panel (optionally headless with ``show=False``), then either
    [`set_movie`][] a single movie source or [`add_movie`][] several
    (each optionally with a [`MovieOverlay`][]) and [`set_active_movie`][]
    between them. Use as a context manager or call [`close`][]. The napari Qt
    main window is exposed as [`qt_window`][], which the Tether shell docks (#356).

    ``expert`` is the detail level the panel starts at (#1949): ``False``, the Simple level,
    hides napari's own controls and locks the overlays; [`set_expert`][] changes it.
    """

    def __init__(
        self, *, title: str = "Tether — movie", show: bool = False, expert: bool = False
    ) -> None:
        # napari (and the Qt stack) is imported lazily so the pure-numpy display
        # helpers above stay importable without a GUI environment, and a headless
        # ``import tether.gui.movie_panel`` does not drag in Qt.
        import napari

        # show=False keeps the panel from popping a stray top-level window; a host
        # (the M2 shell, or a smoke launcher) calls .show()/embeds qt_window.
        self._viewer = napari.Viewer(title=title, ndisplay=2, show=show)
        self._theme = theme.current()
        self._movies: list[_MovieEntry] = []
        self._active_index: int = -1
        # One reusable layer each — swapped in place on a movie switch.
        self._movie_layer = None
        self._donor_layer = None
        self._acceptor_layer = None
        self._donor_aperture_layer = None
        self._acceptor_aperture_layer = None
        self._switcher: QComboBox | None = None  # lazily created on first access
        # Viewer-level mouse-drag callbacks registered by connect_spot_click, kept
        # so they can be detached on close (the pytest-qt QApplication is shared).
        self._spot_click_callbacks: list = []
        # The frame link (#366): callbacks told the displayed frame each time it
        # changes, the (movie index, frame) last told (``None``: none), and whether a
        # movie switch or a clear is under way (its layer swap passes through frames
        # nobody chose).
        self._frame_callbacks: list[Callable[[int], object]] = []
        self._told: tuple[int, int] | None = None
        self._swapping = False
        # The part in view as `fit_to_view` left it: while it is the same, nobody has moved the
        # camera, and a canvas of another size gets the whole movie again (#2145).
        self._fitted: tuple[float, ...] | None = None
        self._viewer.dims.events.current_step.connect(self._on_dims_step)
        self._expert = bool(expert)
        # The layers whose editable state the Simple level holds (#1949); weak, so a movie
        # layer removed by a switch is not kept alive by it.
        self._watched_layers: weakref.WeakSet = weakref.WeakSet()
        self._build_chrome()
        self.set_expert(self._expert)
        self.apply_theme(self._theme)
        theme.subscribe(self.apply_theme)

    def apply_theme(self, active: theme.Theme) -> None:
        """Give the viewer the ``light`` or ``dark`` napari theme and re-colour the spots.

        napari 0.5.6 has the two built-in themes ``"light"`` and ``"dark"``
        (``napari.utils.theme.available_themes``), the two bases of Tether's themes. The
        surround of the image takes the theme's own window colour.
        """
        self._theme = active
        self._viewer.theme = active.base
        # The surround of the image in the window colour, not napari's white or black (#1949).
        self._qt_viewer.canvas.bgcolor = active.color("window")
        for layer, token, filled in (
            (self._donor_layer, "donor", True),
            (self._acceptor_layer, "acceptor", True),
            (self._donor_aperture_layer, "donor", False),
            (self._acceptor_aperture_layer, "acceptor", False),
        ):
            if layer is None:
                continue
            colour = active.trace(token)
            # Set both the existing points and the colour of points a later movie
            # switch adds, so a switch after a theme change keeps the new colour.
            layer.border_color = layer.current_border_color = colour
            if filled:
                layer.face_color = layer.current_face_color = colour

    # --- accessors -----------------------------------------------------------

    @property
    def viewer(self) -> napari.Viewer:
        """The underlying `napari.Viewer`."""
        return self._viewer

    @property
    def layers(self):  # napari LayerList (untyped to keep napari off the import path)
        """The viewer's layer list."""
        return self._viewer.layers

    @property
    def movie_layer(self):  # napari Image layer or None
        """The image layer for the active movie, or None before any movie is set."""
        return self._movie_layer

    @property
    def donor_layer(self):  # napari Points layer or None
        """The donor spot-centre Points layer (None until an overlay is shown)."""
        return self._donor_layer

    @property
    def acceptor_layer(self):  # napari Points layer or None
        """The acceptor spot-centre Points layer (None until an overlay is shown)."""
        return self._acceptor_layer

    @property
    def donor_aperture_layer(self):  # napari Points layer or None
        """The donor aperture-ring Points layer (None until an overlay is shown)."""
        return self._donor_aperture_layer

    @property
    def acceptor_aperture_layer(self):  # napari Points layer or None
        """The acceptor aperture-ring Points layer (None until an overlay is shown)."""
        return self._acceptor_aperture_layer

    @property
    def n_movies(self) -> int:
        """Number of registered movies."""
        return len(self._movies)

    @property
    def active_index(self) -> int:
        """Index of the movie currently shown, or ``-1`` when none is set."""
        return self._active_index

    @property
    def n_frames(self) -> int:
        """Number of frames of the movie shown, or ``0`` when none is shown."""
        if self._movie_layer is None:
            return 0
        return int(self._movie_layer.data.shape[0])

    @property
    def current_frame(self) -> int:
        """The frame shown (napari's time slider, axis 0 of ``(T, H, W)``), or ``-1``."""
        if self._movie_layer is None:
            return -1
        return int(self._viewer.dims.current_step[0])

    @property
    def movie_names(self) -> list[str]:
        """The registered movies' switcher labels, in registration order."""
        return [entry.name for entry in self._movies]

    @property
    def active_overlay(self) -> MovieOverlay | None:
        """The [`MovieOverlay`][] of the active movie (``None`` if none/plain)."""
        if 0 <= self._active_index < len(self._movies):
            return self._movies[self._active_index].overlay
        return None

    @property
    def qt_window(self):  # qtpy QMainWindow
        """The napari Qt main window, for embedding/showing in the Tether shell."""
        return self._viewer.window._qt_window

    @property
    def _qt_viewer(self):  # napari QtViewer: the canvas, the dims slider and the layer docks
        return self._viewer.window._qt_viewer

    @property
    def expert(self) -> bool:
        """Whether the panel is at the Expert detail level (#1949)."""
        return self._expert

    @property
    def toolbar(self) -> QWidget:
        """The panel's own bar: **Contrast**, **Fit to view** and, at Expert, **Layer controls**."""
        return self._toolbar

    @property
    def contrast_slider(self) -> QSlider:
        """The **Contrast** slider: its position sets the white point of the image.

        Positions run from 1 to 1000;
        [`white_point`][tether.gui.movie_panel.NapariMoviePanel.white_point] is the value a
        position stands for, in the movie's units.
        """
        return self._contrast

    def white_point(self, position: int | None = None) -> float:
        """Return the white point that **Contrast** at ``position`` (default: now) stands for.

        Position 500 is the brightest value of the movie's first frame; 1000 is twice that
        frame's range above its darkest value. A flat frame gets a range of one.
        """
        lo, hi = self._contrast_span
        at = self._contrast.value() if position is None else int(position)
        return lo + max(1.0, at * _CONTRAST_REACH * (hi - lo) / _CONTRAST_STEPS)

    @property
    def fit_button(self) -> QAbstractButton:
        """The **Fit to view** button: it frames the whole movie."""
        return self._fit_button

    @property
    def layer_controls_button(self) -> QAbstractButton:
        """The checkable **Layer controls** button; shown at the Expert level only."""
        return self._layers_button

    @property
    def layer_controls_shown(self) -> bool:
        """Whether napari's layer list, layer controls and status bar are shown."""
        return self._expert and self._layers_button.isChecked()

    @property
    def switcher(self) -> QComboBox:
        """A `QComboBox` that switches the active movie.

        Lazily created and kept in sync with [`add_movie`][] /
        [`set_active_movie`][]; selecting an entry calls [`set_active_movie`][].
        A host without a switcher of its own can place it in its chrome. The Tether
        shell does not: its browser panel's switcher drives [`set_active_movie`][]
        (#356), so the shell never builds this one.
        """
        from qtpy.QtWidgets import QComboBox

        if self._switcher is None:
            combo = QComboBox()
            combo.addItems(self.movie_names)
            if 0 <= self._active_index < combo.count():
                combo.setCurrentIndex(self._active_index)
            combo.currentIndexChanged.connect(self._on_switcher_changed)
            self._switcher = combo
        return self._switcher

    # --- movies --------------------------------------------------------------

    def set_movie(self, movie: MovieSource, *, name: str = _MOVIE_LAYER_NAME):
        """Display ``movie`` as the sole movie, replacing any previous ones.

        The single-movie M0 contract: shows one image layer (no overlays). Returns
        the napari image layer. To overlay spots or hold several movies, use
        [`add_movie`][] + [`set_active_movie`][] instead.
        """
        movie_frames(movie)  # a TypeError before the current movies are cleared
        self.clear_movies()
        self.add_movie(movie, name=name)
        return self._movie_layer

    def add_movie(
        self,
        movie: MovieSource,
        *,
        overlay: MovieOverlay | None = None,
        name: str | None = None,
    ) -> int:
        """Register ``movie`` (optionally with ``overlay``); return its index.

        The movie's lazy frames (a TIFF's ``memmap``, or a
        [`tether.io.frames.FrameView`][] of any other reader) are prepared for
        native-order display and its first-frame contrast is sampled now, so a later
        switch is a cheap layer swap. The **first** movie added becomes active
        immediately. The source must stay open (the caller owns its lifetime, as with
        [`set_movie`][]).
        """
        if overlay is not None and not isinstance(overlay, MovieOverlay):
            raise TypeError(f"overlay must be a MovieOverlay or None, got {type(overlay).__name__}")
        # A TIFF shows its memory map; any other reader a lazy view that reads only the
        # frame napari asks for (#1388). A value that is not a movie source raises TypeError.
        frames = movie_frames(movie)
        index = len(self._movies)
        entry = _MovieEntry(
            display=_display_array(frames),
            contrast=_first_frame_contrast(frames),
            overlay=overlay,
            name=name if name is not None else f"movie-{index}",
        )
        self._movies.append(entry)
        if self._switcher is not None:
            self._switcher.blockSignals(True)
            self._switcher.addItem(entry.name)
            self._switcher.blockSignals(False)
        if self._active_index < 0:
            try:
                self.set_active_movie(index)
            except Exception:
                # A movie that cannot be shown leaves no trace: no movie was active, so it
                # is the only one registered, and clearing removes it with any image or
                # overlay layer it got as far as drawing. The next movie added becomes the
                # active one.
                self.clear_movies()
                raise
        return index

    def set_active_movie(self, index: int):
        """Switch the displayed movie to ``index`` (swaps image + overlays).

        Re-frames the view when the movie shape changes. Returns the image layer.
        """
        if not 0 <= index < len(self._movies):
            raise IndexError(f"movie index {index} out of range (have {len(self._movies)})")
        entry = self._movies[index]
        shape_changed = self._movie_layer is None or tuple(self._movie_layer.data.shape) != tuple(
            entry.display.shape
        )
        # A switch keeps the frame shown (#366): napari resets its slider when the image
        # layer is swapped, so the frame is put back, moved to the new movie's last frame
        # if it is shorter. The frame callbacks hear only the frame the switch ends on.
        frame = self.current_frame
        self._swapping = True
        try:
            self._set_image(entry.display, entry.contrast)
            self._render_overlay(entry.overlay)
            self._lock_layers()
            self._sync_contrast(entry.contrast)
            self._active_index = index
            if self._switcher is not None and self._switcher.currentIndex() != index:
                self._switcher.blockSignals(True)
                self._switcher.setCurrentIndex(index)
                self._switcher.blockSignals(False)
            if shape_changed:
                # Re-fit the camera so a differently-sized movie is fully framed.
                self.fit_to_view()
            if frame >= 0:
                self._viewer.dims.set_current_step(0, min(frame, self.n_frames - 1))
        finally:
            self._swapping = False
        self._tell_frame()
        return self._movie_layer

    def clear_movies(self) -> None:
        """Forget every registered movie and remove the panel-owned layers.

        Removing the image + overlay layers (not just blanking them) resets the
        viewer to a pristine state, so [`set_movie`][] after an overlay session
        restores the M0 single-image-layer contract rather than leaving empty
        Points layers behind.
        """
        self._movies.clear()
        self._active_index = -1
        if self._switcher is not None:
            self._switcher.blockSignals(True)
            self._switcher.clear()
            self._switcher.blockSignals(False)
        self._swapping = True
        try:
            for layer in (
                self._movie_layer,
                self._donor_layer,
                self._acceptor_layer,
                self._donor_aperture_layer,
                self._acceptor_aperture_layer,
            ):
                if layer is not None and layer in self._viewer.layers:
                    self._viewer.layers.remove(layer)
        finally:
            self._swapping = False
        self._told = None
        self._contrast.setEnabled(False)
        self._movie_layer = None
        self._donor_layer = None
        self._acceptor_layer = None
        self._donor_aperture_layer = None
        self._acceptor_aperture_layer = None

    # --- the detail level (#1949) ---------------------------------------------

    def set_expert(self, expert: bool) -> None:
        """Set the detail level: ``True`` is Expert, ``False`` is Simple.

        At Simple napari's layer list, layer controls and status bar are hidden, the
        **Layer controls** button with them, the overlay layers cannot be edited, nothing
        can be dropped on the viewer, and napari's canvas keys do nothing but step the
        frame. At Expert the button shows; napari's controls show while it is checked, and
        the layers and keys behave as in napari. Going back to Simple hides them again.
        """
        self._expert = bool(expert)
        if not self._expert:
            self._layers_button.blockSignals(True)
            self._layers_button.setChecked(False)
            self._layers_button.blockSignals(False)
        self._qt_viewer.setAcceptDrops(self._expert)
        self._show_layer_controls()
        self._lock_layers()

    def _build_chrome(self) -> None:
        """Hide napari's own window chrome and add the panel's bar (#1949)."""
        from qtpy.QtCore import QEvent, QObject, Qt
        from qtpy.QtWidgets import (
            QHBoxLayout,
            QLabel,
            QSlider,
            QToolButton,
            QVBoxLayout,
            QWidget,
        )

        window = self.qt_window
        # On macOS, and on a Linux desktop with a global menu, a window that is docked with a
        # native menu bar puts that bar in the place of Tether's, and the shortcuts of a native
        # bar act also while it is hidden. So the bar stops being native before napari's window
        # is docked. Qt shows a bar that stops being native: hide it after that (#2590).
        window.menuBar().setNativeMenuBar(False)
        window.menuBar().hide()
        # napari's window takes the focus on a click on any part of it that does not. A click on
        # Fit to view must leave the focus where it was, as on each tool button (#1937, #2512);
        # a click on the canvas still gives the canvas the focus.
        window.setFocusPolicy(Qt.FocusPolicy.TabFocus)
        qt_viewer = self._qt_viewer
        _hide_welcome_screen(qt_viewer)
        qt_viewer.dockConsole.hide()
        # The layer list's row of buttons holds napari's console button; the console stays out
        # of reach at both levels.
        qt_viewer.viewerButtons.consoleButton.hide()
        # napari's own toggle of a dock, the View menu entry, stays out of reach.
        for dock in (qt_viewer.dockConsole, qt_viewer.dockLayerList, qt_viewer.dockLayerControls):
            dock.toggleViewAction().setVisible(False)

        # The bar sits above napari's viewer in the window's central widget: a widget row, not
        # a QToolBar, which would fold the slider into an overflow menu in a narrow dock.
        bar = QWidget()
        bar.setObjectName("tether-movie-controls")
        bar.setAccessibleName(TOOLBAR_TITLE)
        row = QHBoxLayout(bar)
        row.setContentsMargins(4, 2, 4, 2)
        label = QLabel(CONTRAST_LABEL)
        row.addWidget(label)
        contrast = QSlider(Qt.Orientation.Horizontal)
        contrast.setAccessibleName(CONTRAST_LABEL)
        contrast.setToolTip("The brightness shown as white: slide left to brighten the movie")
        contrast.setEnabled(False)
        contrast.valueChanged.connect(self._on_contrast)
        label.setBuddy(contrast)
        row.addWidget(contrast, 1)
        fit = QToolButton()
        fit.setText(FIT_LABEL)
        fit.setAccessibleName(FIT_LABEL)
        fit.setToolTip("Show the whole movie")
        fit.clicked.connect(self.fit_to_view)
        row.addWidget(fit)
        layers = QToolButton()
        layers.setText(LAYER_CONTROLS_LABEL)
        layers.setAccessibleName(LAYER_CONTROLS_LABEL)
        layers.setToolTip("Show napari's layer list and layer controls (Expert)")
        layers.setCheckable(True)
        layers.toggled.connect(self._show_layer_controls)
        row.addWidget(layers)
        for button in (fit, layers):  # napari's style sheet shows no focus on a tool button
            theme.show_focus(button)
        # napari's central widget lays out its viewer alone in a row; the bar goes above it.
        central = window.centralWidget().layout()
        central.removeWidget(qt_viewer)
        column = QVBoxLayout()
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(0)
        column.addWidget(bar)
        column.addWidget(qt_viewer, 1)
        central.addLayout(column)
        self._toolbar = bar
        self._contrast = contrast
        self._contrast_span = (0.0, 1.0)  # the first frame's darkest and brightest values
        self._fit_button = fit
        self._layers_button = layers

        # A weak reference: the filter lives with napari's window, and a strong one would keep
        # this panel, its viewer and its GL canvas alive after close().
        panel_ref = weakref.ref(self)

        class _CanvasKeys(QObject):
            """Refuse napari's canvas keys at the Simple level, and pass them on."""

            def eventFilter(self, watched: object, event: QEvent) -> bool:  # noqa: N802
                if event.type() not in (QEvent.Type.KeyPress, QEvent.Type.KeyRelease):
                    return False
                panel = panel_ref()
                if panel is None or panel._expert or panel._allowed_key(event):
                    return False
                # Ignored and filtered: napari never sees it, and Qt passes it to the parent
                # widget, so the dock and the Tether window still get it.
                event.ignore()
                return True

        # Last, so after napari has read the new size of the canvas.
        qt_viewer.canvas._scene_canvas.events.resize.connect(
            self._on_canvas_resize, position="last"
        )

        self._key_filter = _CanvasKeys(window)
        # The canvas, the viewer and napari's main window each hand a key to napari's keymap.
        self._key_targets = (qt_viewer.canvas.native, qt_viewer, window)
        for target in self._key_targets:
            target.installEventFilter(self._key_filter)
        self._tame_frame_fields()

    def _tame_frame_fields(self) -> None:
        """Let Tab leave the fields of the frame slider, and keep their Enter (#2246).

        napari 0.5.6 ends each edit of the frame number and of the axis name with
        ``qt_dims.setFocus()``. Qt also ends the edit of a field that loses the focus, so the
        dims widget took the focus back from the next control, and Tab went round in the dock.
        Now it takes the focus only while no widget has it: after Enter, for which napari
        clears the focus of the field first.
        """
        from qtpy.QtCore import QEvent, QObject, Qt
        from qtpy.QtWidgets import QApplication, QWidget

        qt_dims = self._qt_viewer.dims

        def _focus_when_free() -> None:
            if QApplication.focusWidget() is None:
                QWidget.setFocus(qt_dims)

        qt_dims.setFocus = _focus_when_free

        class _FieldEnter(QObject):
            """Give Enter to the field alone.

            A line edit ignores Enter after its edit ends, so Qt passes the key to the parent
            widget. The field has lost the focus by then, and the Tether window took the key as
            **Jump to movie spot**.
            """

            def eventFilter(self, watched: object, event: QEvent) -> bool:  # noqa: N802
                if event.type() != QEvent.Type.KeyPress or event.key() not in (
                    Qt.Key.Key_Return,
                    Qt.Key.Key_Enter,
                ):
                    return False
                watched.event(event)
                event.accept()
                return True

        self._field_filter = _FieldEnter(self.qt_window)
        self._watch_frame_fields()
        # Last, so after napari has built the fields again for the new number of axes.
        self._viewer.dims.events.ndim.connect(self._watch_frame_fields, position="last")

    def _watch_frame_fields(self, _event: object = None) -> None:
        for slider in self._qt_viewer.dims.slider_widgets:
            for field in (slider.curslice_label, slider.axis_label):
                field.installEventFilter(self._field_filter)

    @staticmethod
    def _allowed_key(event: object) -> bool:
        """Whether napari may have ``event`` at Simple: a bare Left or Right arrow, a frame step."""
        from qtpy.QtCore import Qt

        key = event.key()  # type: ignore[attr-defined]
        bare = event.modifiers() & ~Qt.KeyboardModifier.KeypadModifier  # type: ignore[attr-defined]
        arrows = (Qt.Key.Key_Left, Qt.Key.Key_Right)
        return key in arrows and bare == Qt.KeyboardModifier.NoModifier

    def _show_layer_controls(self, _checked: bool = False) -> None:
        """Show napari's layer list, controls and status bar exactly while they are wanted."""
        self._layers_button.setVisible(self._expert)
        shown = self.layer_controls_shown
        qt_viewer = self._qt_viewer
        for dock in (qt_viewer.dockLayerList, qt_viewer.dockLayerControls):
            dock.setVisible(shown)
        qt_viewer.dockConsole.setVisible(False)
        self.qt_window.statusBar().setVisible(shown)

    def _lock_layers(self) -> None:
        """Make the panel's layers editable only at Expert (an uneditable layer only pans).

        napari makes a layer editable again whenever its data is set, so at Simple each
        layer is watched and locked again at once.
        """
        for layer in (
            self._movie_layer,
            self._donor_layer,
            self._acceptor_layer,
            self._donor_aperture_layer,
            self._acceptor_aperture_layer,
        ):
            if layer is None:
                continue
            if layer not in self._watched_layers:
                layer.events.editable.connect(self._keep_locked)
                self._watched_layers.add(layer)
            layer.editable = self._expert

    def _keep_locked(self, event: object) -> None:
        layer = event.source  # type: ignore[attr-defined]
        if not self._expert and layer.editable:
            layer.editable = False

    def _sync_contrast(self, contrast: list[int]) -> None:
        """Range the **Contrast** slider for a movie whose first frame spans ``contrast``."""
        self._contrast_span = (float(contrast[0]), float(contrast[1]))
        slider = self._contrast
        slider.blockSignals(True)
        # Positions, not intensities: a uint32 movie's values overflow a Qt slider's int bounds.
        slider.setRange(1, _CONTRAST_STEPS)
        slider.setSingleStep(_CONTRAST_STEPS // (100 * _CONTRAST_REACH))
        slider.setPageStep(_CONTRAST_STEPS // (10 * _CONTRAST_REACH))
        slider.setValue(_CONTRAST_STEPS // _CONTRAST_REACH)
        slider.blockSignals(False)
        slider.setEnabled(True)

    def _on_contrast(self, value: int) -> None:
        layer = self._movie_layer
        if layer is not None:
            layer.contrast_limits = [self._contrast_span[0], self.white_point(value)]

    # --- internals -----------------------------------------------------------

    def _on_switcher_changed(self, index: int) -> None:
        if 0 <= index < len(self._movies) and index != self._active_index:
            self.set_active_movie(index)

    def _set_image(self, display: object, contrast: list[int]):
        """Replace the movie image layer with ``display`` (kept beneath overlays).

        The image layer is removed and re-added rather than having its ``.data``
        swapped: a fresh `add_image` sets ``contrast_limits`` for the new
        movie atomically at creation, sidestepping napari's thumbnail update
        clipping the new (differently-scaled) data against the previous movie's
        limits. The re-added layer lands on top of the layer stack, so it is moved
        back to index 0 to stay under the spot/aperture overlays.
        """
        if self._movie_layer is not None and self._movie_layer in self._viewer.layers:
            self._viewer.layers.remove(self._movie_layer)
        self._movie_layer = self._viewer.add_image(
            display, name=_MOVIE_LAYER_NAME, colormap="gray", contrast_limits=contrast
        )
        index = self._viewer.layers.index(self._movie_layer)
        if index != 0:
            self._viewer.layers.move(index, 0)
        return self._movie_layer

    def _render_overlay(self, overlay: MovieOverlay | None) -> None:
        """Create/update the four overlay layers for ``overlay`` (or blank them).

        A plain movie (``overlay is None``) that has never had overlays creates no
        overlay layers (the M0 single-image contract). Once any movie carried an
        overlay, a subsequent plain movie blanks the layers rather than removing
        them, so the reusable set stays stable across switches.
        """
        if overlay is None:
            if self._donor_layer is None:
                return  # no overlay layers ever created — stay a single image layer
            donor = acceptor = np.empty((0, 2), dtype=np.float64)
            radius = _DEFAULT_APERTURE_RADIUS
        else:
            donor, acceptor, radius = overlay.donor_xy, overlay.acceptor_xy, overlay.aperture_radius

        diameter = 2.0 * float(radius)
        self._donor_layer = self._set_points(
            self._donor_layer,
            _DONOR_LAYER_NAME,
            _to_rowcol(donor),
            symbol="disc",
            face=self._theme.trace("donor"),
            border=self._theme.trace("donor"),
            size=_CENTER_MARKER_DIAMETER,
        )
        self._acceptor_layer = self._set_points(
            self._acceptor_layer,
            _ACCEPTOR_LAYER_NAME,
            _to_rowcol(acceptor),
            symbol="disc",
            face=self._theme.trace("acceptor"),
            border=self._theme.trace("acceptor"),
            size=_CENTER_MARKER_DIAMETER,
        )
        self._donor_aperture_layer = self._set_points(
            self._donor_aperture_layer,
            _DONOR_APERTURE_LAYER_NAME,
            _to_rowcol(donor),
            symbol="ring",
            face=_TRANSPARENT,
            border=self._theme.trace("donor"),
            size=diameter,
        )
        self._acceptor_aperture_layer = self._set_points(
            self._acceptor_aperture_layer,
            _ACCEPTOR_APERTURE_LAYER_NAME,
            _to_rowcol(acceptor),
            symbol="ring",
            face=_TRANSPARENT,
            border=self._theme.trace("acceptor"),
            size=diameter,
        )

    def _set_points(
        self,
        layer,
        name: str,
        data: np.ndarray,
        *,
        symbol: str,
        face: str,
        border: str,
        size: float,
    ):
        """Create a Points overlay layer, or swap its data + size in place.

        Colour/symbol are fixed per layer (set once at creation); only ``data`` and
        the (per-movie) aperture ``size`` change on a switch.
        """
        if layer is not None and layer in self._viewer.layers:
            layer.data = data
            layer.size = size
            return layer
        layer = self._viewer.add_points(
            data,
            name=name,
            symbol=symbol,
            size=size,
            face_color=face,
            border_color=border,
        )
        visual = self._qt_viewer.canvas.layer_to_visual[layer]
        _hide_idle_marker(layer, visual.node.selection_markers)
        return layer

    # --- the whole movie in view (#2145) ----------------------------------------

    def fit_to_view(self, _checked: bool = False) -> None:
        """Show the whole movie, in the middle of the canvas and as large as it fits.

        It stays so while the canvas changes its size, until the user, [`center_on`][] or
        napari moves the camera.
        """
        self._viewer.reset_view()
        # napari passes on only a zoom that differs from its last one, which the canvas had at
        # another size. So the zoom goes to the canvas in any case.
        self._qt_viewer.canvas.camera._on_zoom_change()
        self._fitted = self._part_in_view()

    def _part_in_view(self) -> tuple[float, ...]:
        """Return the part of the movie that the camera shows: its left, bottom, width and height.

        A pan or a zoom changes it, and a new size of the canvas does not.
        """
        rect = self._qt_viewer.canvas.view.camera.rect
        return (rect.left, rect.bottom, rect.width, rect.height)

    def _on_canvas_resize(self, _event: object = None) -> None:
        """Fit the movie to the new size, if the camera is where the last fit left it.

        A dock gets its height after its movie loads, and napari does not fit the movie again.
        """
        if self._fitted is None or min(self._viewer._canvas_size) < 1:
            return
        if np.allclose(self._part_in_view(), self._fitted):
            self.fit_to_view()

    # --- round-trip navigation (#357, PRD §7.3, §5.2) ------------------------

    def center_on(self, row: float, col: float, *, zoom: float | None = None) -> None:
        """Centre the camera on a ``(row, col)`` world coordinate (trace → movie jump).

        The napari half of the trace → movie leg: given a molecule's spot in napari
        ``[row, col]`` world coordinates (from
        [`camera_target`][tether.gui.roundtrip.RoundTripIndex.camera_target]), pan the camera
        so the spot is centred, optionally setting ``zoom`` (canvas px per world px).

        ``napari.components.Camera.center`` is always a 3-tuple ``(depth, row, col)``
        even in the 2-D display; the leading depth component is preserved and only
        the in-plane ``(row, col)`` is replaced, so this works whether the viewer is
        2-D or 3-D without assuming the tuple length.
        """
        center = tuple(float(v) for v in self._viewer.camera.center)
        self._viewer.camera.center = (*center[:-2], float(row), float(col))
        if zoom is not None:
            self._viewer.camera.zoom = float(zoom)

    def connect_spot_click(self, callback: Callable[[tuple[float, float]], None]) -> None:
        """Call ``callback((row, col))`` on a canvas **click** (movie → trace leg).

        Registers a viewer-level napari ``mouse_drag`` callback — at the viewer, not
        a layer, so it survives the image/overlay layer swaps of a movie switch. The
        callback fires only on a **click** (press with no drag): the generator yields
        once on press, consumes any ``mouse_move`` events, and invokes ``callback``
        on release **iff** the pointer never moved — so panning the movie never
        selects a molecule. ``event.position`` is the napari ``(…, row, col)`` world
        coordinate; its last two components are passed on.
        """

        def _on_mouse_drag(_viewer: object, event: object) -> object:
            start = tuple(float(v) for v in event.position)  # type: ignore[attr-defined]
            dragged = False
            yield
            while event.type == "mouse_move":  # type: ignore[attr-defined]
                dragged = True
                yield
            if not dragged:
                callback((start[-2], start[-1]))

        self._viewer.mouse_drag_callbacks.append(_on_mouse_drag)
        self._spot_click_callbacks.append(_on_mouse_drag)

    def disconnect_spot_clicks(self) -> None:
        """Detach every callback registered by [`connect_spot_click`][]."""
        for cb in self._spot_click_callbacks:
            if cb in self._viewer.mouse_drag_callbacks:
                self._viewer.mouse_drag_callbacks.remove(cb)
        self._spot_click_callbacks.clear()

    # --- the trace↔movie frame link (#366, PRD §7.3) ---------------------------

    def set_frame(self, frame: int) -> None:
        """Show frame ``frame`` of the active movie (moves napari's time slider).

        Raises ``RuntimeError`` when no movie is shown and ``IndexError`` when ``frame``
        is not a frame of it. The frame callbacks hear the new frame, as they do when
        the user moves the slider.
        """
        if self._movie_layer is None:
            raise RuntimeError("no movie is shown")
        if isinstance(frame, bool) or not isinstance(frame, int | np.integer):
            raise TypeError(f"frame must be an integer, got {frame!r}")
        if not 0 <= int(frame) < self.n_frames:
            raise IndexError(f"frame {frame} out of range (the movie has {self.n_frames})")
        self._viewer.dims.set_current_step(0, int(frame))

    def connect_frame_changed(self, callback: Callable[[int], object]) -> None:
        """Call ``callback(frame)`` each time the frame shown changes.

        That is a move of napari's time slider by the user or by [`set_frame`][], and
        the end of each switch to another movie, even one that keeps the frame number:
        another movie on screen is another frame shown. A switch calls it once, with the
        frame it ends on.
        """
        self._frame_callbacks.append(callback)

    def disconnect_frame_changed(self) -> None:
        """Detach every callback registered by [`connect_frame_changed`][]."""
        self._frame_callbacks.clear()

    def _on_dims_step(self, _event: object = None) -> None:
        if not self._swapping:
            self._tell_frame()

    def _tell_frame(self) -> None:
        """Tell the frame callbacks the frame shown, unless they were last told this one.

        A frame is a frame **of a movie**: the same frame number of another movie is told
        again, so a follower that ignored the other movie gets back in step (#366).
        """
        frame = self.current_frame
        told = (self._active_index, frame)
        if told == self._told:
            return
        self._told = told
        if frame < 0:
            return
        for callback in list(self._frame_callbacks):
            callback(frame)

    # --- lifecycle -----------------------------------------------------------

    def show(self) -> None:
        """Show the napari window (no-op under an offscreen Qt platform)."""
        self._viewer.window.show()

    def screenshot(self, *, canvas_only: bool = True) -> np.ndarray:
        """Return an RGBA screenshot of the canvas as a numpy array."""
        return self._viewer.screenshot(canvas_only=canvas_only)

    def stop_drawing(self) -> None:
        """Stop the canvas for good: the first step of taking the panel down (#2196).

        A host that has docked [`qt_window`][] calls this before it takes the window out for
        good, not when its dock only floats. In an application that does not share its OpenGL
        contexts ([`make_application`][tether.gui.app.make_application] does), Qt destroys the
        context of the canvas when its window goes to another top-level window, and it can draw
        the canvas again at once with a new context. The programs, buffers and textures of vispy
        belong to the old one, so on macOS that draw ended the process. A canvas backend of vispy
        with no canvas ignores each draw, resize and input event. Calling this again does nothing.

        The textures, buffers and programs of the canvas are deleted first, while its context is
        still there: nothing deletes them later (#2430).
        """
        native = self._qt_viewer.canvas.native
        canvas = native._vispy_canvas
        if canvas is None:
            return
        try:
            _free_gl_objects(native, canvas.context)
        finally:
            native._vispy_canvas = None

    def close(self) -> None:
        """Close the viewer and release its window (and the switcher, if built)."""
        try:
            self._close_viewer()
        finally:
            # vispy makes the OpenGL context of its canvas current and never releases it. The
            # garbage collector can free that context on a worker thread, and Qt then keeps a
            # pointer to it on this thread and crashes at the next window it destroys (#2037).
            from qtpy.QtGui import QOpenGLContext

            context = QOpenGLContext.currentContext()
            if context is not None:
                context.doneCurrent()

    def _close_viewer(self) -> None:
        self.stop_drawing()
        theme.unsubscribe(self.apply_theme)
        self.disconnect_spot_clicks()
        self.disconnect_frame_changed()
        self._viewer.dims.events.current_step.disconnect(self._on_dims_step)
        self._viewer.dims.events.ndim.disconnect(self._watch_frame_fields)
        for target in self._key_targets:
            target.removeEventFilter(self._key_filter)
        self._key_filter.deleteLater()
        self._field_filter.deleteLater()
        if self._switcher is not None:
            self._switcher.deleteLater()
            self._switcher = None
        # napari's status thread queues the text for the place of the pointer. What waits now
        # arrives after the close, when napari's Window has no status bar to show it on (#2791).
        self._viewer.events.status.disconnect(self._viewer.window._status_changed)
        self._viewer.close()

    def __enter__(self) -> NapariMoviePanel:
        return self

    def __exit__(self, exc_type: object, exc: object, tb: object) -> None:
        self.close()
