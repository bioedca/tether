# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""``similar_traces``: the read behind "Find similar" (#641, PRD §7.5 "find traces like these").

The rules under test:

1. The result is ``similar_molecules``' ranking for the same molecule, with only the molecules
   of the scope kept, in the same order and with the same distances.
2. The scope ``"movie"`` keeps the reference's movie; ``"condition"`` keeps every movie of its
   condition. The reference is never in its own result.
3. The features that the distance reads, and the ones that add nothing, are named.
4. A project with no feature values, a reference with an undefined value, a row that is not
   there and an unknown scope each give a reason (or a ``ValueError`` for the scope).
5. The read stays well inside the two seconds of the acceptance criterion for a movie of
   2,000 molecules.
6. It writes nothing.
"""

from __future__ import annotations

import hashlib
import time
from pathlib import Path

import numpy as np
import pytest

pytest.importorskip("h5py")
pytest.importorskip("scipy")

from test_services_ranking import ranked_store  # noqa: E402


def _text(value: object) -> str:
    return value.decode() if isinstance(value, bytes) else str(value)


def _column(path: Path, name: str) -> list[str]:
    from tether.imaging.extract import read_molecules

    return [_text(v) for v in read_molecules(path)[name]]


# --- 1 and 2. the ranking and the scope -----------------------------------------------------


@pytest.mark.parametrize("scope", ["movie", "condition"])
def test_the_result_is_similar_molecules_inside_the_scope(tmp_path, scope) -> None:
    from tether.project.features import similar_molecules
    from tether.services.ranking import similar_traces

    project, keys = ranked_store(tmp_path, movies=2)
    ids = _column(project.path, "molecule_id")
    scope_of = _column(project.path, "movie_id" if scope == "movie" else "condition_id")
    row = 3
    result = similar_traces(project.path, row, scope=scope)

    assert result.reason is None
    assert result.row == row and result.scope == scope and result.scope_id == scope_of[row]
    expected = [
        n
        for n in similar_molecules(project.path, ids[row])
        if scope_of[ids.index(n.molecule_id)] == scope_of[row]
    ]
    assert [h.molecule_id for h in result.results] == [n.molecule_id for n in expected]
    assert [h.distance for h in result.results] == [n.distance for n in expected]
    assert [h.rank for h in result.results] == list(range(1, len(expected) + 1))
    assert [h.row for h in result.results] == [ids.index(n.molecule_id) for n in expected]
    assert [h.molecule_key for h in result.results] == [keys[h.row] for h in result.results]
    assert ids[row] not in {h.molecule_id for h in result.results}


def test_the_movie_scope_keeps_one_movie_and_the_condition_scope_both(tmp_path) -> None:
    from tether.services.ranking import similar_traces

    project, _ = ranked_store(tmp_path, movies=2, per_movie=10)
    movies = _column(project.path, "movie_id")
    movie = similar_traces(project.path, 0)
    condition = similar_traces(project.path, 0, scope="condition")

    assert movie.scope == "movie"  # the default
    assert {movies[h.row] for h in movie.results} == {movies[0]}
    assert len(movie.results) == 9
    assert {movies[h.row] for h in condition.results} == set(movies)
    assert len(condition.results) == 19
    # A molecule's distance does not change with the scope.
    by_id = {h.molecule_id: h.distance for h in condition.results}
    assert all(by_id[h.molecule_id] == h.distance for h in movie.results)


# --- 3. what "similar" reads ---------------------------------------------------------------


def test_the_features_of_the_distance_are_named(tmp_path) -> None:
    from tether.project.features import feature_matrix
    from tether.services.ranking import FEATURE_DISPLAY, similar_traces

    project, _ = ranked_store(tmp_path)
    stored = feature_matrix(project.path)
    std = stored.matrix[np.isfinite(stored.matrix).all(axis=1)].std(axis=0)
    labels = [FEATURE_DISPLAY[name][0] for name in stored.feature_names]
    result = similar_traces(project.path, 0)

    assert result.features == tuple(lab for lab, s in zip(labels, std, strict=True) if s > 0)
    assert result.constant_features == tuple(
        lab for lab, s in zip(labels, std, strict=True) if s == 0
    )
    assert set(result.features) | set(result.constant_features) == set(labels)
    assert result.features  # the store's features do vary


# --- 4. no result, and why -----------------------------------------------------------------


def test_no_feature_values_gives_a_reason(tmp_path) -> None:
    from tether.services.ranking import similar_traces

    project, _ = ranked_store(tmp_path, features=False)
    result = similar_traces(project.path, 0)
    assert result.results == ()
    assert result.reason is not None and "no feature values" in result.reason


def test_a_row_that_is_not_there_gives_a_reason(tmp_path) -> None:
    from tether.services.ranking import similar_traces

    project, keys = ranked_store(tmp_path)
    for row in (-1, len(keys)):
        result = similar_traces(project.path, row)
        assert result.results == () and result.reason == "the molecule is not in the project"


def test_an_unknown_scope_is_refused(tmp_path) -> None:
    from tether.services.ranking import similar_traces

    project, _ = ranked_store(tmp_path)
    with pytest.raises(ValueError, match="scope must be one of"):
        similar_traces(project.path, 0, scope="project")


def _set_feature(path: Path, row: int, name: str, value: float) -> None:
    import h5py

    with h5py.File(path, "r+") as f:
        table = f["features"]["table"]
        record = table[row]
        record[name] = value
        table[row] = record


def test_an_undefined_value_is_counted_and_a_reference_with_one_has_a_reason(tmp_path) -> None:
    from tether.services.ranking import similar_traces

    project, _ = ranked_store(tmp_path)
    _set_feature(Path(project.path), 2, "snr", float("nan"))

    result = similar_traces(project.path, 0)
    assert result.reason is None
    assert result.n_unsearchable == 1
    assert 2 not in {h.row for h in result.results}
    assert len(result.results) == 8  # 10 molecules: no reference, no undefined one

    reference = similar_traces(project.path, 2)
    assert reference.results == ()
    assert reference.reason is not None and "undefined feature value" in reference.reason


def test_a_molecule_with_no_feature_row_has_a_reason(tmp_path) -> None:
    from tether.services.ranking import similar_traces

    path = _big_store(tmp_path, 5, featured=4)
    assert len(similar_traces(path, 0).results) == 3
    result = similar_traces(path, 4)
    assert result.results == ()
    assert result.reason is not None and "has no feature values" in result.reason


def _set_molecule(path: Path, row: int, name: str, value: str) -> None:
    import h5py

    with h5py.File(path, "r+") as f:
        table = f["molecules"]["table"]
        record = table[row]
        record[name] = value
        table[row] = record


def test_the_molecules_of_the_scope_with_no_feature_row_are_counted(tmp_path) -> None:
    """A partial cache: they have no distance either, so the count holds them too (#1898)."""
    from tether.services.ranking import similar_traces

    path = _big_store(tmp_path, 9, featured=6)  # rows 6, 7 and 8 have no feature row
    _set_feature(path, 2, "snr", float("nan"))
    _set_molecule(path, 7, "movie_id", "mov-2")  # another movie, the same condition
    _set_molecule(path, 8, "movie_id", "mov-3")
    _set_molecule(path, 8, "condition_id", "cond-2")

    movie = similar_traces(path, 0)
    assert [movie.n_unsearchable, len(movie.results)] == [2, 4]  # rows 2 and 6
    condition = similar_traces(path, 0, scope="condition")
    assert [condition.n_unsearchable, len(condition.results)] == [3, 4]  # row 7 too


def test_a_molecule_with_no_condition_has_a_reason_for_that_scope(tmp_path) -> None:
    import h5py

    from tether.services.ranking import similar_traces

    path = _big_store(tmp_path, 5)
    with h5py.File(path, "r+") as f:
        table = f["molecules"]["table"]
        record = table[0]
        record["condition_id"] = ""
        table[0] = record
    assert similar_traces(path, 0).reason is None  # its movie is still searched
    result = similar_traces(path, 0, scope="condition")
    assert result.results == () and result.reason == "the molecule has no condition"


def test_feature_rows_that_do_not_match_give_a_reason(tmp_path) -> None:
    import h5py

    from tether.services.ranking import similar_traces

    path = _big_store(tmp_path, 5)
    with h5py.File(path, "r+") as f:  # two feature rows with one molecule_id
        table = f["features"]["table"]
        record = table[1]
        record["molecule_id"] = table[0]["molecule_id"]
        table[1] = record
    result = similar_traces(path, 0)
    assert result.results == ()
    assert result.reason is not None and result.reason.startswith("the feature values do not match")


def test_a_store_with_no_molecule_table_has_no_molecule(tmp_path) -> None:
    import h5py

    from tether.services.ranking import similar_traces

    path = _big_store(tmp_path, 3)
    with h5py.File(path, "r+") as f:
        del f["molecules"]["table"]
    assert similar_traces(path, 0).reason == "the molecule is not in the project"


# --- 5. the time bound of the acceptance criterion -----------------------------------------


def _big_store(tmp_path: Path, n: int, *, featured: int | None = None) -> Path:
    """A store of ``n`` molecules in one movie, with a feature cache of random values.

    ``featured`` gives only the first ``featured`` molecules a feature row.
    """
    import h5py

    from tether.io.schema import MOLECULES_DTYPE, TABLE, create_project
    from tether.ml.features import FEATURE_NAMES
    from tether.project.features import _feature_table_dtype

    path = tmp_path / "big.tether"
    create_project(path)
    rng = np.random.default_rng(641)
    molecules = np.zeros(n, dtype=MOLECULES_DTYPE)
    features = np.zeros(n, dtype=_feature_table_dtype())
    for table in (molecules, features):
        for field in table.dtype.names:
            if table.dtype[field].kind == "O":  # a variable-length string column
                table[field] = ""
    for i in range(n):
        mid = hashlib.sha256(f"m{i}".encode()).hexdigest()
        molecules[i]["molecule_id"] = mid
        molecules[i]["molecule_key"] = f"key-{i}"
        molecules[i]["movie_id"] = "mov-1"
        molecules[i]["condition_id"] = "cond-1"
        features[i]["molecule_id"] = mid
        features[i]["molecule_key"] = f"key-{i}"
    for name in FEATURE_NAMES:
        features[name] = rng.random(n) * 100
    with h5py.File(path, "r+") as f:
        del f["molecules"][TABLE]
        f["molecules"].create_dataset(TABLE, data=molecules, maxshape=(None,))
        f["features"].create_dataset(TABLE, data=features[: n if featured is None else featured])
    return path


def test_a_movie_of_2000_molecules_is_searched_well_inside_two_seconds(tmp_path) -> None:
    from tether.services.ranking import similar_traces

    path = _big_store(tmp_path, 2000)
    started = time.perf_counter()
    result = similar_traces(path, 0)
    elapsed = time.perf_counter() - started
    assert result.reason is None
    assert len(result.results) == 1999
    # The acceptance criterion's bound; the read takes well under a tenth of it here.
    assert elapsed < 2.0, elapsed


# --- 6. read-only --------------------------------------------------------------------------


def test_the_search_writes_nothing(tmp_path) -> None:
    from tether.services.ranking import similar_traces

    project, _ = ranked_store(tmp_path)
    path = Path(project.path)
    before = hashlib.sha256(path.read_bytes()).hexdigest()
    similar_traces(path, 0)
    similar_traces(path, 0, scope="condition")
    assert hashlib.sha256(path.read_bytes()).hexdigest() == before
