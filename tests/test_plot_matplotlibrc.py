# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""A ``matplotlibrc`` file of the computer changes no figure of Analyze and no export (#2652).

Each test reads the files that it compares with ``rc_context(fname=...)``, which starts from
Matplotlib's defaults as Matplotlib does at its import. So the file of the computer that runs the
tests counts for nothing, also not as the empty one.
"""

from __future__ import annotations

import threading

import numpy as np
import pytest

from tether.services.exports import export_plot
from tether.services.plots import (
    PLOTS,
    PlotSeries,
    compose_plot,
    footer_height,
    matplotlib_defaults,
)

pytest.importorskip("matplotlib")

from matplotlib import font_manager, rc_context, rcParams  # noqa: E402

MODEL = "vbconhmm"
HISTOGRAM = "population_apparent_e_histogram"
STAMP = "2026-11-24T00:00:00+00:00"

#: The file of the table in #2652.
TABLE = "font.size: 20\nfigure.dpi: 200\naxes.spines.top: False\nfont.family: serif\n"

#: Settings that Matplotlib reads when it lays out, draws or saves a figure, not when it makes it.
LATE = """\
axes.autolimit_mode: round_numbers
axes.formatter.use_mathtext: True
axes.xmargin: 0.3
font.sans-serif: DejaVu Sans Mono
mathtext.fontset: stix
pdf.fonttype: 42
savefig.bbox: tight
savefig.facecolor: yellow
savefig.transparent: True
svg.fonttype: none
text.antialiased: False
text.hinting: no_hinting
"""


@pytest.fixture(scope="module")
def project(tmp_path_factory):
    from _analysis_store import build_store_with_model

    states = np.array([[(j // (5 + i)) % 2 for j in range(60)] for i in range(6)])
    built, _keys = build_store_with_model(
        tmp_path_factory.mktemp("rc"), states, np.array([0.2, 0.8]), model_name=MODEL
    )
    return built.path


@pytest.fixture(scope="module")
def files(tmp_path_factory):
    """The path of each ``matplotlibrc``, by name."""
    folder = tmp_path_factory.mktemp("matplotlibrc")
    texts = {"empty": "", "table": TABLE, "late": TABLE + LATE}
    for name, text in texts.items():
        (folder / name).write_text(text, encoding="utf-8")
    return {name: folder / name for name in texts}


def _compose(project, plot_id=HISTOGRAM):
    model = MODEL if next(s for s in PLOTS if s.id == plot_id).needs_model else None
    outcome = compose_plot(project, plot_id, [PlotSeries("All molecules")], model_name=model)
    assert outcome.drawn, outcome.missing
    return outcome


def _look(figure) -> dict[str, object]:
    """What the table of #2652 names. The ticks are made at the draw, so an export shows them."""
    ax = figure.axes[0]
    texts = [ax.title, ax.xaxis.label, ax.yaxis.label, *figure.texts]
    return {
        "fonts": [font_manager.findfont(text.get_fontproperties()) for text in texts],
        "sizes": [text.get_fontsize() for text in texts],
        "lines": {side: (s.get_visible(), s.get_linewidth()) for side, s in ax.spines.items()},
        "pixels": tuple(figure.bbox.size),
    }


def test_a_plot_has_the_same_fonts_sizes_lines_and_pixels(project, files) -> None:
    looks = {}
    for name in ("empty", "table"):
        with rc_context(fname=files[name]):
            looks[name] = _look(_compose(project).figure)
    assert looks["table"] == looks["empty"]
    # The values of the table for the empty file: Matplotlib's own, so no figure changes there.
    assert looks["empty"]["fonts"][0].endswith("DejaVuSans.ttf")
    assert looks["empty"]["sizes"][0] == 12
    assert looks["empty"]["lines"]["top"][0]
    assert looks["empty"]["pixels"] == (640, 480)


@pytest.mark.parametrize("plot_id", [spec.id for spec in PLOTS])
def test_an_export_writes_the_same_files(project, files, tmp_path, plot_id) -> None:
    written = {}
    for name in ("empty", "late"):
        (tmp_path / name).mkdir()
        with rc_context(fname=files[name]):
            outcome = _compose(project, plot_id)
            result = export_plot(project, outcome, tmp_path / name / "plot", created_utc=STAMP)
        written[name] = {fmt: path.read_bytes() for fmt, path in result.paths.items()}
    assert set(written["empty"]) == {"pdf", "svg", "png"}
    for fmt, data in written["empty"].items():
        assert written["late"][fmt] == data, f"the {fmt} file differs"


def test_an_export_of_an_analysis_set_writes_the_same_files(files, tmp_path) -> None:
    from test_analysis_sets import ME, _definition, _frozen, _store  # noqa: PLC2701
    from tether.services.compositions import PlotComposition
    from tether.services.snapshots import export_result

    owner, keys = _store(tmp_path / "day1", "one")
    owner.acquire_lock()
    written = {}
    try:
        series = (PlotSeries("All molecules", _frozen(owner, _definition(keys))),)
        composition = PlotComposition(HISTOGRAM, str(owner.path), series)
        for name in ("empty", "late"):
            stem = tmp_path / name
            with rc_context(fname=files[name]):
                export_result(
                    owner, composition, stem, ME, formats=("svg", "png"), created_utc=STAMP
                )
            written[name] = [stem.with_suffix(end).read_bytes() for end in (".svg", ".png")]
    finally:
        owner.release_lock()
    assert written["late"] == written["empty"]


def test_the_settings_of_the_process_come_back(project, files, tmp_path) -> None:
    with rc_context(fname=files["late"]):
        before = dict(rcParams)
        outcome = _compose(project)
        footer_height(outcome.figure)
        export_plot(project, outcome, tmp_path / "plot", formats=("png",))
        assert dict(rcParams) == before


def test_blocks_of_two_threads_share_the_defaults() -> None:
    """The block that ends first must not take the defaults from the other one."""
    entered, leave = threading.Event(), threading.Event()

    def hold() -> None:
        with matplotlib_defaults():
            entered.set()
            leave.wait(30)

    with rc_context({"font.size": 20}):
        other = threading.Thread(target=hold)
        other.start()
        try:
            assert entered.wait(30)
            with matplotlib_defaults():
                leave.set()
                other.join(30)
                assert rcParams["font.size"] == 10
        finally:
            leave.set()
            other.join(30)
        assert rcParams["font.size"] == 20


@pytest.mark.gui
def test_the_preview_has_the_same_pixels(qtbot, project, files, tmp_path) -> None:
    from tether.gui.analysis_section import AnalysisSection

    pixels, exported = {}, {}
    for name in ("empty", "late"):
        with rc_context(fname=files[name]):
            page = AnalysisSection()
            qtbot.addWidget(page.widget)
            try:
                page.set_project(project)
                page.set_plot(HISTOGRAM)
                page.widget.resize(900, 900)
                with qtbot.waitExposed(page.widget):
                    page.widget.show()
                page.canvas.draw()  # the height that the footer asked for
                page.canvas.draw()
                pixels[name] = np.asarray(page.canvas.buffer_rgba()).copy()
                result = page.export_figure(tmp_path / name, created_utc=STAMP)
                exported[name] = result.paths["png"].read_bytes()
            finally:
                page.close()
    assert pixels["empty"].shape == pixels["late"].shape
    assert (pixels["empty"] == pixels["late"]).all()
    assert exported["empty"] == exported["late"]
