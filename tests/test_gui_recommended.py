# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""The active-learning "recommended next" badge in the molecule list (#642, PRD §7.5).

The rules under test, one or more tests each:

1. With a model, the badged molecules of the open movie are those that ``recommend_next``
   names in turn for the same store and model, ``DEFAULT_RECOMMEND_COUNT`` of them; each
   badge is a star on the row's mark, words in the row, a tooltip, and a header count.
2. The list order is the same with and without the badges.
3. The badges do not change during a movie's pass: a labelled badged row keeps its badge,
   shown as done. The next movie gets its own badges when it opens.
4. **Go to recommended** (key ``N``) selects the next badged, undecided row, or says that
   none is left or that the filter hides them; it never reorders the list.
5. With no model, no row is badged and the action is off with its reason.

All tests run headless over real ``.tether`` stores (``ranked_store`` of
``tests/test_services_ranking.py``).
"""

from __future__ import annotations

import importlib.util

import numpy as np
import pytest

pytest.importorskip("h5py")
pytest.importorskip("sklearn")

from test_services_ranking import ranked_store  # noqa: E402

_HAS_QT = all(importlib.util.find_spec(m) is not None for m in ("pyqtgraph", "PySide6"))
_needs_qt = pytest.mark.skipif(not _HAS_QT, reason="pyqtgraph/PySide6 not installed")
pytestmark = [pytest.mark.gui, _needs_qt]


def _text(value: object) -> str:
    return value.decode() if isinstance(value, bytes) else str(value)


@pytest.fixture
def shell(qapp, qtbot):
    from tether.gui.shell import TetherShell

    s = TetherShell()
    qtbot.addWidget(s.window)
    yield s
    s.close()


def _open(qtbot, shell, path) -> None:
    assert shell.load_project(path) is not None
    qtbot.waitUntil(lambda: not shell.ranker_busy, timeout=20000)


def _press(qtbot, shell, key: str) -> None:
    from pyqtgraph.Qt import QtCore

    shell.molecule_list.setFocus()
    qtbot.keyClick(shell.molecule_list, getattr(QtCore.Qt.Key, key))


def _molecules(path) -> tuple[list[str], list[str]]:
    from tether.imaging.extract import read_molecules

    table = read_molecules(path)
    return [_text(m) for m in table["molecule_id"]], [_text(m) for m in table["movie_id"]]


def _expected(path, movie: str, count: int, model=None) -> list[str]:
    """``recommend_next`` in turn over ``score_molecules`` for the undecided rows of ``movie``.

    ``model`` is the ``score_molecules`` of the project as it opened: the model the
    application holds until a retrain. The labels are read from the store as it is now.
    """
    from tether.ml.active import recommend_next
    from tether.project.gbranking import score_molecules

    ids, movies = _molecules(path)
    movie_of = dict(zip(ids, movies, strict=True))
    data = score_molecules(path).dataset
    scored = model if model is not None else score_molecules(path)
    assert list(scored.dataset.molecule_ids) == list(data.molecule_ids)
    own = [i for i, mid in enumerate(data.molecule_ids) if movie_of[mid] == movie]
    own_ids = [data.molecule_ids[i] for i in own]
    mask = np.asarray([bool(data.labeled_mask[i]) for i in own])
    out: list[str] = []
    while len(out) < count:
        badge = recommend_next(own_ids, [float(scored.scores[i]) for i in own], curated=mask)
        if badge is None:
            break
        out.append(badge.molecule_id)
        mask[own_ids.index(badge.molecule_id)] = True
    return out


def _badged_ids(shell, path) -> list[str]:
    ids, _ = _molecules(path)
    return [ids[r] for r in shell.recommended_store_rows]


def _row_text(shell, store_row: int) -> str:
    return shell.molecule_list.item(shell._list_row(store_row)).text()


# --- 1 and 2. the badged molecules, and the order -----------------------------------------


def test_the_badges_are_recommend_next_for_the_same_store_and_model(qtbot, shell, tmp_path) -> None:
    from tether.gui.molecule_list import RECOMMENDED_TIP
    from tether.ml.active import DEFAULT_RECOMMEND_COUNT

    project, _ = ranked_store(tmp_path, movies=2, per_movie=12, labeled=4)
    _open(qtbot, shell, project.path)
    first_movie = shell._traces[shell.molecule_list.currentRow()].movie_id

    expected = _expected(project.path, first_movie, DEFAULT_RECOMMEND_COUNT)
    assert len(expected) == DEFAULT_RECOMMEND_COUNT  # 8 undecided rows, 5 badges
    assert _badged_ids(shell, project.path) == expected
    view = shell.molecule_view
    badged_list_rows = {shell._list_row(r) for r in shell.recommended_store_rows}
    assert set(view.recommended_rows) == badged_list_rows
    for row in range(shell.molecule_list.count()):
        item = shell.molecule_list.item(row)
        on = row in badged_list_rows
        assert ("· recommended next" in item.text()) is on
        assert (item.toolTip() == RECOMMENDED_TIP) is on
        assert shell._traces[row].movie_id == first_movie or not on  # this movie only
    assert "Recommended next in this movie: 5 (★), 0 done, 5 left" in view.header.text()


def test_the_list_order_is_the_same_with_and_without_badges(
    qtbot, shell, tmp_path, monkeypatch
) -> None:
    import tether.ml.active as active

    project, _ = ranked_store(tmp_path, movies=2, per_movie=12, labeled=4)
    _open(qtbot, shell, project.path)
    with_badges = shell.list_store_rows
    assert shell.recommended_store_rows

    shell.molecule_view.set_recommended((), None)
    assert shell.list_store_rows == with_badges
    texts = [shell.molecule_list.item(i).text() for i in range(shell.molecule_list.count())]
    assert not any("recommended next" in t for t in texts)

    # A list sorted with a one-badge count has the same order as one with five.
    monkeypatch.setattr(active, "DEFAULT_RECOMMEND_COUNT", 1)
    _open(qtbot, shell, project.path)
    assert len(shell.recommended_store_rows) == 1
    assert shell.list_store_rows == with_badges


# --- 3. the badges hold for the pass ------------------------------------------------------


def test_badges_hold_for_the_pass_and_the_next_movie_gets_its_own(qtbot, shell, tmp_path) -> None:
    from tether.ml.active import DEFAULT_RECOMMEND_COUNT
    from tether.project.gbranking import score_molecules

    project, _ = ranked_store(tmp_path, movies=2, per_movie=12, labeled=4)
    _open(qtbot, shell, project.path)
    at_open = score_molecules(project.path)
    first_movie = shell._traces[shell.molecule_list.currentRow()].movie_id
    badged = shell.recommended_store_rows
    order = shell.list_store_rows

    # Label two badged rows and two others of the movie: nothing moves, nothing is re-picked.
    # A label moves the selection on, so the rows labelled here are not the movie's last.
    def inside(store_row: int) -> bool:
        return shell._traces[shell._list_row(store_row) + 1].movie_id == first_movie

    labelled = [r for r in badged if inside(r)][:2]
    others = [
        r
        for i, r in enumerate(order)
        if shell._traces[i].movie_id == first_movie
        and r not in badged
        and inside(r)
        and shell.molecule_view.state(i).curation == "undecided"
    ][:2]
    for store_row, key in zip(labelled + others, ("Key_Space", "Key_Backspace") * 2, strict=True):
        shell.molecule_list.setCurrentRow(shell._list_row(store_row))
        _press(qtbot, shell, key)
        assert shell._traces[shell.molecule_list.currentRow()].movie_id == first_movie
    shell._refresh_states_if_due()
    assert shell.recommended_store_rows == badged
    assert shell.list_store_rows == order
    waiting = [r for r in badged if r not in labelled]
    for store_row in labelled:
        assert _row_text(shell, store_row).count("recommended next, done") == 1
    assert "recommended next, done" not in _row_text(shell, waiting[0])
    assert "recommended next" in _row_text(shell, waiting[0])
    shell.molecule_list.setCurrentRow(shell._list_row(waiting[0]))
    assert "5 (★), 2 done, 3 left" in shell.molecule_view.header.text()

    # The video boundary: the next movie opens with its own badges, from the labels so far
    # and the model the list was sorted by (no retrain has run).
    second = next(i for i, t in enumerate(shell._traces) if t.movie_id != first_movie)
    second_movie = shell._traces[second].movie_id
    shell.molecule_list.setCurrentRow(second)
    assert _badged_ids(shell, project.path) == _expected(
        project.path, second_movie, DEFAULT_RECOMMEND_COUNT, at_open
    )
    assert not set(shell.recommended_store_rows) & set(badged)
    # Back in the first movie: a new pass picks again, without the rows labelled since.
    shell.molecule_list.setCurrentRow(shell._list_row(waiting[0]))
    again = _badged_ids(shell, project.path)
    assert again == _expected(project.path, first_movie, DEFAULT_RECOMMEND_COUNT, at_open)
    assert len(again) == 4  # 12 - 4 labelled at open - 4 labelled in the pass


# --- 4. Go to recommended -----------------------------------------------------------------


def test_go_to_recommended_selects_the_next_badge_and_says_when_none_is_left(
    qtbot, shell, tmp_path
) -> None:
    from tether.gui.curation import Command, CurationAction

    project, _ = ranked_store(tmp_path, movies=1, per_movie=12, labeled=4)
    _open(qtbot, shell, project.path)
    assert shell.keymap.chords_for(Command(CurationAction.NEXT_RECOMMENDED)) == [(ord("N"), 0)]
    action = shell._act_go_recommended
    assert action.isEnabled()
    badged = sorted(shell._list_row(r) for r in shell.recommended_store_rows)
    order = shell.list_store_rows
    shell.molecule_list.setCurrentRow(badged[1])

    _press(qtbot, shell, "Key_N")
    assert shell.molecule_list.currentRow() == badged[2]
    shell.molecule_list.setCurrentRow(badged[-1])
    action.trigger()  # after the last row the search goes on from the top
    assert shell.molecule_list.currentRow() == badged[0]
    assert shell.status_message.endswith("(from the top of the list)")
    assert shell.list_store_rows == order

    shell.molecule_view.set_filter("accepted")
    assert shell.select_next_recommended() is None
    assert shell.status_message == "No recommended molecule is shown; the filter hides 5"
    shell.molecule_view.set_filter("all")

    for row in badged:
        shell.molecule_list.setCurrentRow(row)
        _press(qtbot, shell, "Key_Space")
    assert shell.select_next_recommended() is None
    assert shell.status_message.startswith("No recommended molecule is left in this movie")
    assert shell.list_store_rows == order
    assert "5 (★), 5 done, none left" in shell.molecule_view.header.text()


# --- 5. no model --------------------------------------------------------------------------


def test_with_no_model_nothing_is_badged_and_the_action_says_why(qtbot, shell, tmp_path) -> None:
    project, _ = ranked_store(tmp_path, one_class=True)
    _open(qtbot, shell, project.path)
    assert shell.recommended_store_rows == ()
    assert shell.molecule_view.recommended_rows == ()
    action = shell._act_go_recommended
    assert not action.isEnabled()
    assert "no ranker model has scored this list" in action.toolTip()
    assert "Recommended next" not in shell.molecule_view.header.text()
    row = shell.molecule_list.currentRow()
    assert shell.select_next_recommended() is None
    assert "no ranker model has scored this list" in shell.status_message
    assert shell.molecule_list.currentRow() == row


def test_the_badge_is_drawn_on_the_mark(qapp) -> None:
    from tether.gui.molecule_list import state_icon
    from tether.services.curation import ACCEPTED, UNDECIDED

    def pixels(icon) -> bytes:
        image = icon.pixmap(32, 32).toImage()
        return bytes(image.constBits())

    for curation in (UNDECIDED, ACCEPTED):
        assert pixels(state_icon(curation, recommended=True)) != pixels(state_icon(curation))
    # Undecided: a filled star; labelled: a hollow one.
    filled = state_icon(UNDECIDED, recommended=True).pixmap(32, 32).toImage()
    hollow = state_icon(ACCEPTED, recommended=True).pixmap(32, 32).toImage()
    assert filled.pixelColor(24, 8).alpha() > 0
    assert hollow.pixelColor(24, 8).alpha() == 0
