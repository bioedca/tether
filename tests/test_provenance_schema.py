# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""Real provenance sidecars validate against the published JSON Schema (#612).

``docs/reference/tether-provenance-schema.json`` is served so that a reader can check the
``<file>.provenance.json`` beside an export without Tether. It is written from the keys the
exporters write. Each export writes a sidecar into ``tmp_path`` and that sidecar must validate,
including subset exports with curator aliases. The negative cases reject a missing or unknown
top-level key, an unknown store-export parameter, a table ``analysis_mode`` other than
``apparent``, a non-UTC store timestamp, incomplete or invalid
curator alias metadata, and a figure sidecar missing its three merged keys.

``jsonschema`` (Draft 2020-12) is in the locked base stack as a transitive dependency; the module
skips where it is absent rather than pretend to validate.
"""

from __future__ import annotations

import copy
import json
from pathlib import Path

import pytest

pytest.importorskip("numpy")
pytest.importorskip("h5py")
jsonschema = pytest.importorskip("jsonschema")

import numpy as np  # noqa: E402

from _analysis_store import MEANS, build_store_with_model  # noqa: E402
from tether.analysis import plot_export  # noqa: E402
from tether.analysis.histogram import apparent_e_histogram  # noqa: E402
from tether.project.export import (  # noqa: E402
    export_deeplasi_txt,
    export_molecule_table_csv,
    export_subset_tether,
)

SCHEMA_PATH = (
    Path(__file__).resolve().parents[1] / "docs" / "reference" / "tether-provenance-schema.json"
)

_STATES = np.array(
    [
        [0, 0, 0, 0, 0, 0, 1, 1, 1, 1, 1, 1],
        [1, 1, 1, 2, 2, 2, 2, 1, 1, 1, 0, 0],
        [2, 2, 1, 1, 0, 0, 0, 1, 1, 2, 2, 2],
    ],
    dtype="int64",
)


@pytest.fixture(scope="module")
def validator() -> jsonschema.Draft202012Validator:
    schema = json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))
    jsonschema.Draft202012Validator.check_schema(schema)
    return jsonschema.Draft202012Validator(schema)


@pytest.fixture
def sidecars(tmp_path: Path) -> dict[str, dict]:
    """One freshly written sidecar per export kind, read back as JSON."""
    project, _keys = build_store_with_model(tmp_path, _STATES, MEANS)
    out = tmp_path / "out"
    out.mkdir()
    rng = np.random.default_rng(0)
    figure = plot_export.render_histogram1d(apparent_e_histogram(rng.uniform(0.0, 1.0, 200)))
    results = {
        "molecule-table-csv": export_molecule_table_csv(project, out / "molecules.csv"),
        "deeplasi-txt": export_deeplasi_txt(project, out / "traces.txt"),
        "subset-tether": export_subset_tether(project, out / "subset.tether"),
        "plot:a1": plot_export.export_figure(
            figure,
            out / "a1",
            tether_export="plot:a1",
            source="exp.tether",
            parameters={"bins": 151},
        ),
    }
    return {
        kind: json.loads(result.provenance_path.read_text(encoding="utf-8"))
        for kind, result in results.items()
    }


def _errors(validator: jsonschema.Draft202012Validator, payload: dict) -> list[str]:
    return [error.message for error in validator.iter_errors(payload)]


def test_every_export_writes_a_sidecar_that_validates(validator, sidecars) -> None:
    assert set(sidecars) == {"molecule-table-csv", "deeplasi-txt", "subset-tether", "plot:a1"}
    for kind, payload in sidecars.items():
        assert payload["tether_export"] == kind
        assert _errors(validator, payload) == [], kind


@pytest.mark.parametrize("curator_alias", [None, "curator"])
def test_subset_sidecars_validate_before_and_after_reject_log_count(
    validator, tmp_path, curator_alias
) -> None:
    # Captured from a pre-count subset export of a synthetic project on main (9d2efe0).
    previous = {
        "app_version": "0.0.1.dev541+g9d2efe066",
        "created_utc": "2026-11-20T01:09:33.162056+00:00",
        "parameters": {
            "idealization_models": ["vbconhmm"],
            "include_raw": False,
            "include_rejected": True,
            "molecule_keys": ["e3a092a2734a94583257c5b1d1e7f9b529149f83bdc7f68cf08a842b357d3e54"],
            "n_idealization_models": 1,
            "n_label_rows": 3,
            "n_molecules": 1,
            "n_trace_layers": 2,
            "skipped_idealization_models": [],
            "trace_layers": ["donor_corrected", "acceptor_corrected"],
        },
        "source_project": "exp.tether",
        "tether_export": "subset-tether",
    }
    project, keys = build_store_with_model(tmp_path, _STATES, MEANS)
    project.reject(keys[0], labeler="synthetic-reviewer", reason="multiple-molecules")
    result = export_subset_tether(
        project, tmp_path / "subset.tether", include_rejected=True, curator_alias=curator_alias
    )
    current = json.loads(result.provenance_path.read_text(encoding="utf-8"))

    assert current["parameters"]["n_reject_log_rows"] == 1
    assert _errors(validator, current) == []
    assert _errors(validator, previous) == []


@pytest.fixture
def aliased_subset_sidecar(tmp_path: Path) -> dict:
    """Write a subset with one synthetic user name replaced."""
    project, keys = build_store_with_model(tmp_path, _STATES, MEANS)
    project.accept(keys[0], labeler="example-user")
    result = export_subset_tether(project, tmp_path / "shared.tether", curator_alias="curator")
    return json.loads(result.provenance_path.read_text(encoding="utf-8"))


def test_aliased_subset_sidecar_validates(validator, aliased_subset_sidecar) -> None:
    parameters = aliased_subset_sidecar["parameters"]
    assert parameters["curator_alias"] == "curator"
    assert parameters["names_aliased"] is True
    assert parameters["n_aliased_names"] == 1
    validator.validate(aliased_subset_sidecar)


def test_subset_alias_metadata_is_complete_and_valid(validator, aliased_subset_sidecar) -> None:
    invalid_values = {"curator_alias": "", "names_aliased": False, "n_aliased_names": -1}
    for key, invalid in invalid_values.items():
        changed = copy.deepcopy(aliased_subset_sidecar)
        changed["parameters"].pop(key)
        assert _errors(validator, changed), key

        changed["parameters"][key] = invalid
        assert _errors(validator, changed), key


def test_a_missing_or_unknown_top_level_key_is_rejected(validator, sidecars) -> None:
    missing = copy.deepcopy(sidecars["molecule-table-csv"])
    del missing["app_version"]
    assert _errors(validator, missing)

    extra = copy.deepcopy(sidecars["molecule-table-csv"])
    extra["unexpected"] = 1
    assert _errors(validator, extra)


def test_store_export_parameters_are_closed(validator, sidecars) -> None:
    for kind in ("molecule-table-csv", "deeplasi-txt", "subset-tether"):
        changed = copy.deepcopy(sidecars[kind])
        changed["parameters"]["unexpected"] = True
        assert _errors(validator, changed), kind

        dropped = copy.deepcopy(sidecars[kind])
        dropped["parameters"].pop("n_molecules")
        assert _errors(validator, dropped), kind


def test_the_table_sidecar_records_apparent_e_and_validates(validator, sidecars) -> None:
    """#1763: the table export names the E it reads, and the schema checks the value."""
    stamp = sidecars["molecule-table-csv"]
    assert stamp["parameters"]["analysis_mode"] == "apparent"
    assert not _errors(validator, stamp)

    corrected = copy.deepcopy(stamp)
    corrected["parameters"]["analysis_mode"] = "corrected"
    assert _errors(validator, corrected)

    # A sidecar written before the key existed still validates: its E was apparent too.
    older = copy.deepcopy(stamp)
    older["parameters"].pop("analysis_mode")
    assert not _errors(validator, older)


def test_the_table_sidecar_records_the_text_form_and_validates(validator, sidecars) -> None:
    """#1872: the table export records whether its text cells are spreadsheet-safe."""
    stamp = sidecars["molecule-table-csv"]
    assert stamp["parameters"]["spreadsheet_safe"] is False

    safe = copy.deepcopy(stamp)
    safe["parameters"]["spreadsheet_safe"] = True
    assert not _errors(validator, safe)

    wrong = copy.deepcopy(stamp)
    wrong["parameters"]["spreadsheet_safe"] = "yes"
    assert _errors(validator, wrong)

    # A sidecar written before the key existed still validates: its text was as stored.
    older = copy.deepcopy(stamp)
    older["parameters"].pop("spreadsheet_safe")
    assert not _errors(validator, older)


def test_a_store_timestamp_must_be_utc(validator, sidecars) -> None:
    changed = copy.deepcopy(sidecars["deeplasi-txt"])
    changed["created_utc"] = changed["created_utc"].replace("+00:00", "+02:00")
    assert _errors(validator, changed)


def test_a_figure_sidecar_needs_its_merged_keys(validator, sidecars) -> None:
    for key in ("formats", "dpi", "outputs"):
        changed = copy.deepcopy(sidecars["plot:a1"])
        changed["parameters"].pop(key)
        assert _errors(validator, changed), key


def _schema_store_kinds() -> set[str]:
    """The ``tether_export`` values the schema reads as store exports, not as figures."""
    schema = json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))
    for rule in schema["allOf"]:
        kind = rule.get("if", {}).get("properties", {}).get("tether_export", {})
        if "not" in kind:
            return set(kind["not"]["enum"])
    raise AssertionError("the schema names no store-export kinds")


@pytest.mark.parametrize("kind", ["deeplasi-txt", "molecule-table-csv", "subset-tether"])
def test_a_figure_cannot_take_a_store_export_kind(tmp_path: Path, kind: str) -> None:
    # #1248: the schema reads these three kinds as store exports, so a figure sidecar under
    # one of them would fail it. The export is refused before any file is written.
    rng = np.random.default_rng(0)
    figure = plot_export.render_histogram1d(apparent_e_histogram(rng.uniform(0.0, 1.0, 50)))
    with pytest.raises(ValueError, match=kind):
        plot_export.export_figure(
            figure, tmp_path / "fig", tether_export=kind, source="x", parameters={}
        )
    assert list(tmp_path.iterdir()) == []


def test_the_refused_figure_kinds_are_the_schemas_store_kinds() -> None:
    assert _schema_store_kinds() == {"deeplasi-txt", "molecule-table-csv", "subset-tether"}
    assert set(plot_export._STORE_EXPORT_KINDS) == _schema_store_kinds()


def _with_series(sidecar: dict, **record: object) -> dict:
    """The figure sidecar with one series record that holds ``record``."""
    changed = copy.deepcopy(sidecar)
    changed["parameters"]["series"] = [{"label": "all", **record}]
    return changed


def test_a_figure_sidecar_reads_with_and_without_the_molecule_identity(validator, sidecars) -> None:
    """#2121: the identity is new, so a file written before it still validates."""
    figure = sidecars["plot:a1"]
    limit = plot_export.MOLECULE_LIST_LIMIT
    listed = plot_export.molecule_identity(f"mol-{i}" for i in range(limit))
    unlisted = plot_export.molecule_identity(f"mol-{i}" for i in range(limit + 1))
    assert "molecule_ids" in listed and "molecule_ids" not in unlisted

    assert _errors(validator, _with_series(figure)) == []
    for identity in (plot_export.molecule_identity([]), listed, unlisted):
        assert _errors(validator, _with_series(figure, molecule_identity=identity)) == []
        both = _with_series(figure, molecule_identity=identity, uncorrected_identity=identity)
        assert _errors(validator, both) == []


def test_the_schema_checks_the_form_of_a_molecule_identity(validator, sidecars) -> None:
    figure = sidecars["plot:a1"]
    good = plot_export.molecule_identity(["mol-a", "mol-b"])
    schema = json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))
    ids = schema["$defs"]["molecule_identity"]["properties"]["molecule_ids"]
    assert ids["maxItems"] == plot_export.MOLECULE_LIST_LIMIT

    bad = [
        {k: v for k, v in good.items() if k != "sha256"},
        {k: v for k, v in good.items() if k != "count"},
        {k: v for k, v in good.items() if k != "molecule_ids"},  # 2 molecules: a list is due
        {**good, "count": plot_export.MOLECULE_LIST_LIMIT + 1},  # above the limit: no list
        {**good, "sha256": "abc"},
        {**good, "molecule_ids": ["mol-a", "mol-a"]},
        {**good, "unexpected": 1},
    ]
    for identity in bad:
        for name in ("molecule_identity", "uncorrected_identity"):
            assert _errors(validator, _with_series(figure, **{name: identity})), identity


def test_the_digest_of_a_molecule_identity_is_the_documented_one() -> None:
    # sha256 of the 17 bytes ["mol-a","mol-b"], computed with sha256sum.
    assert plot_export.molecule_identity(["mol-b", "mol-a", "mol-b"]) == {
        "count": 2,
        "sha256": "31d228788077f2797d8c489768beb775fcecf0aa8f64e66734cda4490c29ec5a",
        "molecule_ids": ["mol-a", "mol-b"],
    }


@pytest.mark.parametrize("shown", [None, "Wild type, 25 °C.", ""])
def test_a_figure_with_a_footer_validates(validator, tmp_path: Path, shown: str | None) -> None:
    """#946: the default text and the text on the figure are both in the file."""
    rng = np.random.default_rng(0)
    figure = plot_export.render_histogram1d(apparent_e_histogram(rng.uniform(0.0, 1.0, 50)))
    plot_export.set_figure_footer(figure, "The plot shows apparent E.", shown)
    result = plot_export.export_figure(
        figure, tmp_path / "fig", tether_export="plot:a1", source="x", parameters={}
    )
    sidecar = json.loads(result.provenance_path.read_text(encoding="utf-8"))
    assert _errors(validator, sidecar) == []
    for bad in ({"default": "x"}, {"default": None, "shown": "x"}, "x"):
        changed = copy.deepcopy(sidecar)
        changed["parameters"]["footer"] = bad
        assert _errors(validator, changed), bad
