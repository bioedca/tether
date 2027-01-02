# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""A ``matplotlibrc`` file of the computer changes no figure, export or report PNG (#2652, #2701).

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


def _correction_reports(tmp_path):
    from test_correction_versions import A, B, _conditions  # noqa: PLC2701
    from test_project_gamma import _gamma_store  # noqa: PLC2701
    from tether.project.gamma import compute_gamma
    from tether.services.correction_evidence import REPORT_KINDS, write_report

    path = tmp_path / "g.tether"
    _gamma_store(path, n_mol=15, gamma_true=1.2, alpha=0.1)
    _conditions(path, [A] * 12 + [B] * 3)
    compute_gamma(path)
    return lambda out: [p for kind in REPORT_KINDS for p in write_report(path, kind, out / kind)]


def _map_report(tmp_path):
    from test_cli_maps import _beads  # noqa: PLC2701
    from tether.imaging.map_asset import load_map_asset
    from tether.services import maps

    source, output = _beads(tmp_path / "b.tif"), tmp_path / "b.npz"
    evidence = maps.run(maps.MapCreateRequest(source=str(source), output=str(output))).evidence
    asset = load_map_asset(output)

    def write(out):
        paths = [out / "b.json", out / "b.png"]
        maps._write_report(asset, "0" * 64, "b.npz", evidence, *paths)
        return paths

    return write


def _aperture_review(tmp_path):
    from test_aperture_review import _OPTIONS, _movie  # noqa: PLC2701
    from tether.services.apertures import review_movie, write_report

    review, frame = review_movie(_movie(tmp_path / "m.tif"), _OPTIONS)
    return lambda out: write_report(review, frame, out / "r.json", out / "r.png")


@pytest.mark.parametrize("report", [_correction_reports, _map_report, _aperture_review])
def test_a_report_writes_the_same_files(files, tmp_path, report) -> None:
    """The PNG and the JSON of each report (#2701)."""
    write, written = report(tmp_path), {}
    for name, rc in files.items():
        (tmp_path / name).mkdir()
        with rc_context(fname=rc):
            written[name] = {p.name: p.read_bytes() for p in write(tmp_path / name)}
    assert any(file.endswith(".png") for file in written["empty"])
    for name in ("table", "late"):
        differ = [file for file, data in written[name].items() if data != written["empty"][file]]
        assert differ == [], f"changed by the file {name!r}"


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
