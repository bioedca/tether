# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""A saved composition keeps the Exclude rejected choice of the window (#1894).

Headless ``pytest-qt`` tests in the shell, on a real store with one rejected molecule of four.
They check that:

* a composition saved with rejected molecules drawn opens with them drawn, although **Exclude
  rejected** was set again, and the box, the project fit and an export follow;
* one saved with them left out sets the box, and says so;
* a file of an older format version opens with them left out;
* a file that is not opened leaves the choice as it was;
* what the notice says about the box goes away when the box is set by hand.
"""

from __future__ import annotations

import importlib.util
import json

import numpy as np
import pytest

pytest.importorskip("h5py")

_HAS_QT = all(importlib.util.find_spec(m) is not None for m in ("pyqtgraph", "PySide6"))
pytestmark = [
    pytest.mark.gui,
    pytest.mark.skipif(not _HAS_QT, reason="pyqtgraph/PySide6 not installed"),
]

HISTOGRAM = "population_apparent_e_histogram"


@pytest.fixture
def store(tmp_path):
    """The path of a four-molecule store whose last molecule is rejected."""
    from _analysis_store import build_store_with_channels

    rng = np.random.default_rng(1894)
    donor, acceptor = (rng.normal(m, 15.0, size=(4, 40)) for m in (600.0, 400.0))
    project, keys = build_store_with_channels(tmp_path, donor, acceptor, name="rejected.tether")
    project.reject(keys[3])
    return project.path


@pytest.fixture
def shell(qapp, qtbot, tmp_path, store):
    """The window on ``store``, with the histogram drawn over its default layer."""
    from tether.gui.shell import TetherShell

    s = TetherShell(preferences_file=tmp_path / "user" / "preferences.json")
    qtbot.addWidget(s.window)
    assert s.load_project(store) is not None
    s.analysis_section.set_plot(HISTOGRAM)
    yield s
    s.close()


def _drawn(page) -> int:
    ((_label, result),) = page.outcome.results
    return result.n_molecules


def _parameters(path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))["parameters"]


def test_a_composition_with_rejected_molecules_opens_with_them_drawn(shell, tmp_path) -> None:
    page, box = shell.analysis_section, shell.exclude_rejected_box
    assert _drawn(page) == 3
    box.click()  # off: the rejected molecule is drawn
    assert _drawn(page) == 4
    out = tmp_path / "all.json"
    assert page.save_composition(out) is not None, page.notice_text
    assert _parameters(out)["include_rejected"] is True

    box.click()  # on again
    assert _drawn(page) == 3
    assert page.open_composition(out) is not None, page.notice_text

    assert _drawn(page) == 4
    assert page.include_rejected
    assert not box.isChecked() and not shell.exclude_rejected  # the project fit reads this
    assert page.notice_text.splitlines() == [
        "Opened all.json.",
        "Exclude rejected (in Curate and correct) is now off: this file draws rejected "
        "molecules too.",
    ]
    assert page.populations[0].include_rejected
    exported = page.export_figure(tmp_path / "figure.pdf")
    assert exported is not None, page.notice_text
    assert _parameters(tmp_path / "figure.provenance.json")["include_rejected"] is True

    # Opened again, nothing of the box changes, so nothing is said about it.
    page.open_composition(out)
    assert page.notice_text == "Opened all.json."


@pytest.mark.parametrize("older", [False, True])
def test_a_composition_without_rejected_molecules_sets_the_box(shell, tmp_path, older) -> None:
    page, box = shell.analysis_section, shell.exclude_rejected_box
    if older:  # a file of version 4, which has a setting
        page.set_setting("bins", 20)
    out = tmp_path / "kept.json"
    assert page.save_composition(out) is not None, page.notice_text
    assert json.loads(out.read_text(encoding="utf-8"))["version"] == (4 if older else 1)
    box.click()
    assert _drawn(page) == 4

    assert page.open_composition(out) is not None, page.notice_text
    assert _drawn(page) == 3
    assert box.isChecked() and shell.exclude_rejected and not page.include_rejected
    assert page.notice_text.splitlines()[1:] == [
        "Exclude rejected (in Curate and correct) is now on: this file leaves rejected "
        "molecules out."
    ]


def test_a_composition_that_is_not_opened_leaves_the_choice(shell, tmp_path) -> None:
    from tether.services.compositions import PlotComposition
    from tether.services.plots import ALL_MOLECULES, PlotSeries

    page, box = shell.analysis_section, shell.exclude_rejected_box
    composition = PlotComposition(
        HISTOGRAM,
        str(tmp_path / "other.tether"),
        (PlotSeries(ALL_MOLECULES, None),),
        include_rejected=True,
    )
    out = tmp_path / "other.json"
    out.write_text(composition.to_text(), encoding="utf-8")
    page.open_composition(out)
    assert "open that project first" in page.notice_text
    assert box.isChecked() and not page.include_rejected
    assert _drawn(page) == 3


@pytest.mark.parametrize("rejected", [True, False])
def test_the_notice_says_nothing_of_the_box_after_a_click(shell, tmp_path, rejected) -> None:
    page, box = shell.analysis_section, shell.exclude_rejected_box
    if rejected:
        box.click()  # off: the file draws the rejected molecule
    out = tmp_path / "saved.json"
    assert page.save_composition(out) is not None, page.notice_text
    box.click()
    assert page.open_composition(out) is not None, page.notice_text
    assert f"is now {'off' if rejected else 'on'}" in page.notice_text

    box.click()  # by hand, to the state that the notice does not name
    assert box.isChecked() is rejected
    assert _drawn(page) == (3 if rejected else 4)
    assert page.notice_text == "Opened saved.json."

    # A notice of another action stays as it is.
    assert page.save_composition(out) is not None, page.notice_text
    box.click()
    assert page.notice_text == "Saved the composition to saved.json."
