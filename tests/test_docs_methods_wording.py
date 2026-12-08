# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""The published pages never say that Tether corrected traces or efficiencies (#586).

Tether stores the leakage factor α and the γ ratio with each molecule. It applies them only
where **Corrected E** is selected under an approved correction (the trace panel, the A1
histogram and its plot export); every other value it shows or exports, and the hidden Markov
model it fits, uses apparent E (``docs/reproducibility.md``, "A sample Methods paragraph").
``docs/citing.md`` once offered a sample Methods sentence that began "Traces were corrected
for donor leakage (α) …", so a reader who copied it published a step the software did not
perform.

This module guards three things:

* no published page says that traces, trajectories, intensities or efficiencies *were* (or
  *are*) corrected;
* ``docs/citing.md`` keeps no second copy of the stamp list or the ``h5py`` read-back script,
  which ``docs/reproducibility.md`` owns, so the two pages cannot drift apart again;
* the ``#reporting-a-tether-analysis`` anchor that ``docs/reproducibility.md`` links to still
  exists, and the sample paragraph there still says the fit ran on apparent efficiency.

Since #362 the application can draw corrected E, so it also guards what #619 wrote about the
two modes:

* ``docs/citing.md`` and ``docs/reproducibility.md`` give the same two forms of the histogram
  sentence, one for apparent E and one for corrected E, and both pages warn the reader to
  match the word to the mode before reporting;
* the reproducibility page lists every plot that can draw corrected E
  (``tether.services.plots.EFFICIENCY_PLOTS``) and the axis labels that name the mode, as the
  code draws them;
* the provenance keys the page names, ``efficiency`` and ``n_uncorrected`` in each record of
  ``parameters.series`` (one level down, under ``histogram``, for the bootstrap band), are the
  keys ``export_figure`` writes.
"""

from __future__ import annotations

import json
import re
from dataclasses import replace
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
DOCS = ROOT / "docs"
CITING = DOCS / "citing.md"
REPRODUCIBILITY = DOCS / "reproducibility.md"

# mkdocs.yml `exclude_docs` keeps the PRD off the site.
_EXCLUDED = {DOCS / "PRD.md"}

# A subject naming the measured quantity, then up to 40 characters inside the same sentence,
# then a passive "were/was/are/is/been corrected". The window lets "Traces were corrected"
# and "FRET efficiencies of each molecule were corrected" both match, while "Correction
# factors were estimated" does not.
_CORRECTED_CLAIM = re.compile(
    r"\b(?:traces?|trajector(?:y|ies)|intensit(?:y|ies)|efficienc(?:y|ies))\b"
    r"[^.;:]{0,40}?\b(?:were|was|are|is|been)\s+corrected\b",
    re.IGNORECASE,
)


def _published_pages() -> list[Path]:
    return sorted(p for p in DOCS.rglob("*.md") if p not in _EXCLUDED)


def _flat(text: str) -> str:
    """Join wrapped lines and drop blockquote markers, so a sentence reads as one string."""
    lines = (re.sub(r"^\s*>\s?", "", line) for line in text.splitlines())
    return re.sub(r"\s+", " ", " ".join(lines))


def _section(text: str, heading: str) -> str:
    """The body of the level-2 section named ``heading``, up to the next level-2 heading."""
    match = re.search(rf"^## {re.escape(heading)}\n(.*?)(?=^## |\Z)", text, re.M | re.S)
    assert match, f"no '## {heading}' section"
    return match.group(1)


def test_pattern_catches_the_old_sentence() -> None:
    old = (
        "> (https://doi.org/10.5281/zenodo.23306397). Traces were corrected for donor "
        "leakage (α)\n> and for the detection-efficiency and quantum-yield ratio (γ)"
    )
    assert _CORRECTED_CLAIM.search(_flat(old))


@pytest.mark.parametrize(
    "sentence",
    [
        "Correction factors were estimated as described by McCann et al. (2010).",
        "Trajectories were idealized on the apparent FRET efficiency.",
        "the state means are therefore apparent efficiencies.",
    ],
)
def test_pattern_spares_the_true_wording(sentence: str) -> None:
    assert not _CORRECTED_CLAIM.search(sentence)


@pytest.mark.parametrize("page", _published_pages(), ids=lambda p: p.relative_to(DOCS).as_posix())
def test_no_page_says_tether_corrected_the_data(page: Path) -> None:
    hits = [m.group(0) for m in _CORRECTED_CLAIM.finditer(_flat(page.read_text("utf-8")))]
    assert not hits, (
        f"{page.relative_to(ROOT)} says data were corrected, which Tether does not do: {hits}. "
        "Say the correction factors were estimated, and that values are apparent E."
    )


def test_citing_keeps_the_anchor_reproducibility_links_to() -> None:
    assert re.search(r"^## Reporting a Tether analysis$", CITING.read_text("utf-8"), re.M)
    assert "citing.md#reporting-a-tether-analysis" in REPRODUCIBILITY.read_text("utf-8")


def test_citing_carries_no_second_copy_of_the_stamps() -> None:
    section = _section(CITING.read_text("utf-8"), "Reporting a Tether analysis")
    assert "```" not in section, "the read-back script belongs to reproducibility.md"
    assert "h5py" not in section
    for stamp in ("/settings/", "app_version", ".provenance.json", "nstates_selected_by"):
        assert stamp not in section, f"citing.md repeats the stamp list ({stamp!r})"
    assert "reproducibility.md#a-sample-methods-paragraph" in section


def test_sample_paragraph_names_apparent_efficiency() -> None:
    section = _flat(_section(REPRODUCIBILITY.read_text("utf-8"), "A sample Methods paragraph"))
    assert "idealized on the apparent FRET efficiency" in section
    assert "without the α and γ corrections" in section


# The two forms of the histogram sentence (#619). The maintainer signs off this wording, so a
# change to either page must change both and this test.
APPARENT_FORM = (
    "FRET efficiency histograms show the apparent FRET efficiency, `A / (D + A)`, of the "
    "background-subtracted donor (D) and acceptor (A) intensities, without the α and γ "
    "corrections."
)
CORRECTED_FORM = (
    "FRET efficiency histograms show the corrected FRET efficiency, "
    "`E = (A − αD) / ((A − αD) + γD)`, of the background-subtracted donor (D) and acceptor (A) "
    "intensities. It was computed frame by frame with the α and γ of each molecule. The "
    "histograms pool `<N>` molecules, and a further `<n>` molecules without a valid α and γ "
    "were left out."
)

_WHERE = "### Which E a view or a figure shows"


def _subsection(text: str, heading: str) -> str:
    """The body under the heading ``heading``, up to the next heading of any level."""
    start = text.index(heading + "\n") + len(heading) + 1
    following = re.search(r"^#{2,3} ", text[start:], re.M)
    return text[start : start + following.start()] if following else text[start:]


@pytest.mark.parametrize("page", [CITING, REPRODUCIBILITY], ids=lambda p: p.name)
@pytest.mark.parametrize("form", [APPARENT_FORM, CORRECTED_FORM], ids=["apparent", "corrected"])
def test_both_pages_give_both_forms_of_the_histogram_sentence(page: Path, form: str) -> None:
    assert form in _flat(page.read_text("utf-8")), (
        f"{page.relative_to(ROOT)} lost or changed a form of the histogram sentence. "
        "Change it on citing.md and reproducibility.md together."
    )


def test_both_forms_keep_the_wording_the_pattern_allows() -> None:
    for form in (APPARENT_FORM, CORRECTED_FORM):
        assert not _CORRECTED_CLAIM.search(form)


@pytest.mark.parametrize(
    ("page", "section"),
    [(CITING, "Reporting a Tether analysis"), (REPRODUCIBILITY, "A sample Methods paragraph")],
    ids=["citing", "reproducibility"],
)
def test_a_warning_before_the_report_matches_the_word_to_the_mode(page: Path, section: str) -> None:
    body = _section(page.read_text("utf-8"), section)
    first_warning = next(line for line in body.splitlines() if line.startswith("> **"))
    assert "*corrected*" in first_warning and "*apparent*" in first_warning
    sample = body.find("FRET efficiency histograms show")
    assert body.find(first_warning) < sample, "the warning must come before the sentences"
    assert "reproducibility.md#which-e-a-figure-used" in body or "(#which-e-a-figure-used)" in body


def test_the_page_lists_every_plot_that_can_draw_corrected_e() -> None:
    from tether.services.plots import EFFICIENCY_PLOTS, plot_spec

    table = _flat(_subsection(REPRODUCIBILITY.read_text("utf-8"), _WHERE))
    for plot_id in sorted(EFFICIENCY_PLOTS):
        title = plot_spec(plot_id).title
        assert title in table, f"{title!r} can draw corrected E but is not listed under {_WHERE}"


def _hist(efficiency: str):
    np = pytest.importorskip("numpy")
    from tether.analysis.histogram import apparent_e_histogram

    base = apparent_e_histogram(np.random.default_rng(3).uniform(0.0, 1.0, 200))
    return replace(base, n_molecules=4, efficiency=efficiency, n_uncorrected=1)


@pytest.mark.parametrize("efficiency", ["apparent", "corrected"])
def test_the_page_names_the_histogram_axis_as_drawn(efficiency: str) -> None:
    pytest.importorskip("matplotlib")
    from tether.analysis.plot_export import render_histogram1d

    label = render_histogram1d(_hist(efficiency)).axes[0].get_xlabel().replace("$", "")
    assert f"*{label}*" in _subsection(REPRODUCIBILITY.read_text("utf-8"), _WHERE)


def test_the_page_names_the_trace_panel_axis_as_drawn() -> None:
    pytest.importorskip("PySide6")
    from tether.gui import trace_dock

    table = _subsection(REPRODUCIBILITY.read_text("utf-8"), _WHERE)
    for label in (trace_dock._FRET_LABEL, trace_dock._CORRECTED_LABEL):
        assert f"`{label}`" in table


def test_the_provenance_keys_on_the_page_are_the_ones_export_figure_writes(tmp_path) -> None:
    pytest.importorskip("matplotlib")
    from tether.analysis.histogram import HistogramBootstrapCI
    from tether.analysis.plot_export import export_figure, render_histogram1d

    hist = _hist("corrected")
    band = HistogramBootstrapCI(
        histogram=hist,
        ci_low=hist.counts * 0.9,
        ci_high=hist.counts * 1.1,
        std=hist.counts * 0.05,
        n_resamples=10,
        ci_level=0.95,
        seed=1,
    )
    records = []
    for name, result in (("plain", hist), ("band", band)):
        export = export_figure(
            render_histogram1d([("all", result)]),  # a list of series, as Analyze draws it
            tmp_path / name,
            tether_export="plot:a1",
            source="s",
            parameters={},
            created_utc="2026-12-08T00:00:00Z",
        )
        sidecar = json.loads(export.provenance_path.read_text(encoding="utf-8"))
        (record,) = sidecar["parameters"]["series"]
        records.append(record["parameters"])
    plain, nested = records
    assert (plain["efficiency"], plain["n_uncorrected"]) == ("corrected", 1)
    assert (nested["histogram"]["efficiency"], nested["histogram"]["n_uncorrected"]) == (
        "corrected",
        1,
    )

    page = _flat(REPRODUCIBILITY.read_text("utf-8"))
    for key in ("`efficiency`", "`n_uncorrected`", "`parameters.series`"):
        assert key in page
    assert "`parameters.series[i].parameters.histogram`" in page
