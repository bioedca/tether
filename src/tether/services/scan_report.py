# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""The figures of a model scan: the scores, and the data with the states of a fit (#940).

[`draw_scores`][] draws the score against the state count, and [`draw_states`][] the histogram of
the data of one fit with its states, as the maintainer's script ``tmaven_state_scan.py`` draws
them. [`report_png`][] puts them into the image of the report that ``tether scan report`` and
``tether scan select`` write. The model scan page of #940 draws with the same functions.

A state is named by its level of E ([`state_texts`][]). The fits read apparent E, and so does the
histogram: it holds the frames that the model was fitted to, and no others.
"""

from __future__ import annotations

import io
import math
from collections.abc import Sequence
from pathlib import Path
from typing import TYPE_CHECKING, Any

import numpy as np

if TYPE_CHECKING:  # pragma: no cover - typing only
    from matplotlib.axes import Axes
    from matplotlib.figure import Figure

    from tether.services.scan_compare import ComparedFit

__all__ = [
    "draw_scores",
    "draw_states",
    "fitted_values",
    "new_figure",
    "report_png",
    "state_texts",
    "values_or_reason",
]

_COLUMNS = 3
#: Inches for each panel of the report, and its dots for each inch.
_PANEL = (4.0, 3.2)
_DPI = 120
_SMALL = 7


def state_texts(fit: ComparedFit) -> tuple[str, ...]:
    """Return each state of ``fit`` by its level: ``E 0.23 ± 0.10 (45 %)``.

    The values are the mean, the standard deviation and the population. A family that gives each
    molecule states of its own has none.
    """
    states = fit.candidate.facts.states
    return tuple(
        f"E {mean:.2f} ± {f'{sd:.2f}' if math.isfinite(sd) else '—'} ({100 * part:.0f} %)"
        for mean, sd, part in zip(states.means, states.sds, states.populations, strict=True)
    )


def _fitted_molecules(path: str | Path, fit: ComparedFit) -> frozenset[tuple[str, str]]:
    """Return the project reference and the id of each molecule that the model was fitted to.

    A fit can leave out a molecule that it was given, for example one with too few frames. Such
    a molecule has no state in any frame. ``ValueError`` when the stored paths do not say which
    molecules were left out.
    """
    from tether.idealize import NO_STATE
    from tether.project.scan import read_scan_model

    given = [(ref, molecule_id) for ref, molecule_id, _ in fit.candidate.molecules]
    n_fitted = fit.candidate.facts.states.n_molecules
    if n_fitted == len(given):
        return frozenset(given)
    paths = read_scan_model(path, fit.name).state_paths
    found = frozenset(m for m, row in zip(given, paths, strict=True) if (row != NO_STATE).any())
    if len(found) != n_fitted:
        raise ValueError(
            f"the fit took {n_fitted} of {len(given)} molecules, and does not say which"
        )
    return found


def fitted_values(
    path: str | Path,
    fit: ComparedFit,
    known: dict[frozenset[tuple[str, str]], np.ndarray] | None = None,
) -> np.ndarray:
    """Return the apparent E of each frame that ``fit`` was fitted to (a read).

    Parameters
    ----------
    path : str or Path
        The project file.
    fit : ComparedFit
        The fit.
    known : dict, optional
        The values that earlier calls read, by the molecules of their fit. Fits of the same
        molecules then read the files once. Use it only while the project does not change.

    Returns
    -------
    numpy.ndarray
        The values, without the frames that have none.

    Raises
    ------
    ValueError
        The fit is stale: the project then has other data than the fit read. Or the fit left out
        molecules and does not say which.
    """
    from tether.project.analysis_sets import read_project_links
    from tether.project.idealize import _resolve_quantity
    from tether.project.scan import _QUANTITY, _open_store, _text

    if fit.stale:
        raise ValueError(f"the fit is stale: {'; '.join(fit.stale)}")
    molecules = _fitted_molecules(path, fit)
    if known is not None and molecules in known:
        return known[molecules]
    wanted: dict[str, set[str]] = {}
    for ref, molecule_id in sorted(molecules):
        wanted.setdefault(ref, set()).add(molecule_id)
    links = read_project_links(path)
    donor, acceptor = _resolve_quantity(_QUANTITY)
    found = []
    for ref, ids in wanted.items():
        name, data = _open_store(Path(path), ref, links, ids)
        if isinstance(data, str):
            raise ValueError(f"{name} {data}")
        table, layers = data
        for n, row in enumerate(table):
            if _text(row["molecule_id"]) not in ids:
                continue
            first, last = (int(v) for v in row["analysis_window"])
            if last <= first:  # as the check of the fit reads a molecule with no window
                first, last = (int(v) for v in row["frame_range"])
            d, a = (np.asarray(layers[k][n, first:last], "float64") for k in (donor, acceptor))
            with np.errstate(divide="ignore", invalid="ignore"):
                found.append(a / (d + a))
    values = np.concatenate(found) if found else np.empty(0)
    values = values[np.isfinite(values)]
    if known is not None:
        known[molecules] = values
    return values


def _say(ax: Axes, text: str) -> None:
    ax.set_axis_off()
    ax.text(0.5, 0.5, text, ha="center", va="center", wrap=True, transform=ax.transAxes)


def _score_name(fit: ComparedFit) -> str:
    return fit.context.score_type.split(" (")[0]


def draw_states(
    ax: Axes, fit: ComparedFit, values: np.ndarray | str, *, brief: bool = False
) -> None:
    """Draw the histogram of ``values`` with the states of ``fit``.

    Parameters
    ----------
    ax : matplotlib.axes.Axes
        The axes to draw in.
    fit : ComparedFit
        The fit.
    values : numpy.ndarray or str
        The values of [`fitted_values`][], or the reason that there are none, which is then
        written in place of the histogram.
    brief : bool, optional
        Give the title one line, for a low figure. ``False`` also gives the score, the counts
        and where the standard deviations come from.
    """
    from tether.analysis.histogram import apparent_e_histogram
    from tether.analysis.plot_export import SERIES_COLORS, SERIES_LINESTYLES

    states = fit.candidate.facts.states
    family = fit.context.family
    title = f"{family}, K = {fit.nstates}"
    # The mark stays when there is no histogram to draw.
    marked = f"{title}, {fit.parity}" if fit.parity else title
    score = "no score" if fit.score is None else f"{_score_name(fit)}: {fit.score:.6g}"
    ax.set_title(marked if brief else f"{marked}\n{score}", fontsize=_SMALL)
    if isinstance(values, str):
        _say(ax, f"No histogram: {values}")
        return
    hist = apparent_e_histogram(values)
    edges = np.asarray(hist.bin_edges)
    ax.stairs(hist.counts, edges, fill=True, color="0.75")
    x = np.linspace(edges[0], edges[-1], 1000)
    # The histogram has an area of 1 over the drawn range, so the states are scaled to it too.
    inside = np.mean((values >= edges[0]) & (values <= edges[-1])) if values.size else 1.0
    total = np.zeros_like(x)
    levels: list[tuple[float, dict[str, str]]] = []
    texts = state_texts(fit)
    for k, (mean, sd, part) in enumerate(
        zip(states.means, states.sds, states.populations, strict=True)
    ):
        color = SERIES_COLORS[k % len(SERIES_COLORS)]
        line = SERIES_LINESTYLES[k // len(SERIES_COLORS) % len(SERIES_LINESTYLES)]
        if not (math.isfinite(sd) and sd > 0):  # the level alone, with no width to draw
            levels.append((mean, {"color": color, "label": texts[k]}))
            continue
        y = part * np.exp(-0.5 * ((x - mean) / sd) ** 2) / (math.sqrt(2 * math.pi) * sd)
        y /= max(inside, 1e-12)
        levels.append((mean, {"color": color}))
        total += y
        ax.plot(x, y, color=color, ls=line, lw=1.3, label=texts[k])
    if len(levels) > 1 and total.any():
        ax.plot(x, total, color="black", lw=1.0, label="sum of the states")
    if levels:
        top = max(float(np.max(hist.counts, initial=0)), float(total.max()))
        for mean, look in levels:
            ax.plot([mean, mean], [0, 1.05 * top], ls="--", lw=0.8, **look)
        lines = len(levels) + 1  # the legend stands above the histogram
        ax.set_ylim(0, top * (1.1 + (0.18 if brief else 0.12) * lines))
        ax.legend(fontsize=_SMALL, frameon=False, loc="upper right")
    ax.set_xlim(edges[0], edges[-1])
    ax.set_xlabel("Apparent FRET efficiency $E$", fontsize=8)
    ax.set_ylabel("Probability density", fontsize=8)
    ax.tick_params(labelsize=_SMALL)
    if brief:
        return
    source = f"SD from: {states.sd_source}" if states.means else states.sd_source
    counts = f"{states.n_molecules} molecules, {states.n_frames} frames; {source}"
    ax.set_title(f"{marked}\n{score}\n{counts}", fontsize=_SMALL)


def draw_scores(ax: Axes, fits: Sequence[ComparedFit], *, shown: str = "") -> None:
    """Draw the score of each of ``fits`` against its state count.

    Parameters
    ----------
    ax : matplotlib.axes.Axes
        The axes to draw in.
    fits : sequence of ComparedFit
        The fits of one score context. A red ring marks the best one, when the fits are ranked.
    shown : str, optional
        The name of the fit that a person looks at, which gets a filled point.
    """
    first = fits[0]
    scored = sorted(
        (f for f in fits if f.score is not None and math.isfinite(f.score)),
        key=lambda f: (f.nstates, f.score),
    )
    ax.set_title(f"{first.context.family}, {first.context.part_label}", fontsize=9)
    if not scored:
        _say(ax, f"No scores: {first.unranked or 'no fit has a score'}")
        return
    # Two scans can have a fit with one state count: the line goes through the better one.
    best = {f.nstates: f.score for f in scored}
    ax.plot(list(best), list(best.values()), "-", color="black", lw=1.2)
    for f in scored:
        face = "black" if f.name == shown or not shown else "white"
        ax.plot([f.nstates], [f.score], "o-", color="black", ms=5, mfc=face)
        if f.rank == 1:
            ax.plot([f.nstates], [f.score], "o-", color="#d55e00", ms=11, mfc="none", mew=1.5)
    if first.unranked and not any(f.rank for f in fits):
        ax.set_title(f"{first.context.family}, {first.context.part_label}\nnot ranked", fontsize=9)
    ax.margins(0.1)
    ax.set_xticks(list(best))
    ax.set_xlabel("Number of states K", fontsize=8)
    ax.set_ylabel(_score_name(first), fontsize=8)
    ax.tick_params(labelsize=_SMALL)


def new_figure(size: tuple[float, float] = _PANEL, *, dpi: int = _DPI) -> Figure:
    """Return an empty figure for one of the drawings, with no window of its own."""
    from matplotlib.figure import Figure

    return Figure(figsize=size, dpi=dpi, layout="constrained")


def report_png(path: str | Path, fits: Sequence[ComparedFit], chosen: str = "") -> bytes:
    """Return the image of the report of ``fits``, a PNG (a read).

    Each score context has the panel of its scores and then one panel for each of its fits.

    Parameters
    ----------
    path : str or Path
        The project file.
    fits : sequence of ComparedFit
        The fits of one version, or of one condition of it.
    chosen : str, optional
        The name of the fit that the report selects.

    Returns
    -------
    bytes
        The PNG. The same fits of the same project give the same bytes.
    """
    contexts: dict[Any, list[ComparedFit]] = {}
    for fit in fits:
        contexts.setdefault(fit.context, []).append(fit)
    rows = sum(math.ceil((1 + len(members)) / _COLUMNS) for members in contexts.values())
    figure = new_figure((_COLUMNS * _PANEL[0], rows * _PANEL[1] + 0.4))
    panels = figure.subplots(rows, _COLUMNS, squeeze=False)
    for ax in panels.flat:
        ax.set_axis_off()
    row = 0
    known: dict[frozenset[tuple[str, str]], np.ndarray] = {}
    for members in contexts.values():
        for n, ax in enumerate(panels[row:].flat):
            if n > len(members):
                break
            ax.set_axis_on()
            if not n:
                draw_scores(ax, members)
                continue
            fit = members[n - 1]
            draw_states(ax, fit, values_or_reason(path, fit, known))
            if fit.name == chosen:
                ax.set_title("SELECTED: " + ax.get_title(), fontsize=_SMALL, fontweight="bold")
        row += math.ceil((1 + len(members)) / _COLUMNS)
    first = fits[0].candidate
    where = "the whole version" if not first.part.key else f"the condition {first.part.label}"
    figure.suptitle(f"Model scan: version {first.version}, {where}", fontsize=10)
    out = io.BytesIO()
    figure.savefig(out, format="png", dpi=_DPI, metadata={"Software": None})
    return out.getvalue()


def values_or_reason(
    path: str | Path,
    fit: ComparedFit,
    known: dict[frozenset[tuple[str, str]], np.ndarray] | None = None,
) -> np.ndarray | str:
    """Return the values of [`fitted_values`][], or why there are none."""
    try:
        return fitted_values(path, fit, known)
    except (OSError, ValueError, KeyError) as exc:
        return str(exc)
