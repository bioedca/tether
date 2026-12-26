# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""The deposit metadata record: its check, its JSON file and its place in the project (#955).

Headless (no Qt) and with no network: the check reads only the record.
"""

from __future__ import annotations

import ast
import json
from datetime import date
from pathlib import Path

import pytest

from tether.deposit import metadata as M
from tether.deposit.metadata import (
    PUBLIC_METADATA_NOTICE,
    Author,
    DepositMetadata,
    Grant,
    InvalidMetadata,
    RelatedRecord,
    check_metadata,
    read_metadata_file,
    to_zenodo,
    write_metadata_file,
)

_TODAY = date(2026, 12, 12)
_NIH = "10.13039/100000002"
_RECORD = DepositMetadata(
    title="smFRET of a riboswitch",
    description="Movies, maps and projects of the folding study.",
    authors=(
        Author("Doe, Jane", affiliation="A University", orcid="0000-0002-1825-0097"),
        Author("Roe, Rick"),
    ),
    licence="cc-by-4.0",
    funding=(Grant(_NIH, "R01GM000001"),),
    keywords=("smFRET", "riboswitch"),
    related=(RelatedRecord("10.1234/paper.5678", "isSupplementTo"),),
)


def _fields(record: DepositMetadata) -> list[str]:
    return [error.field for error in check_metadata(record, today=_TODAY).errors]


def _with(**changes: object) -> DepositMetadata:
    return DepositMetadata(**{**_RECORD.__dict__, **changes})


# --- the check --------------------------------------------------------------------------


def test_a_complete_record_gives_the_metadata_of_the_deposit_api() -> None:
    assert check_metadata(_RECORD, today=_TODAY) == M.MetadataCheck()
    assert to_zenodo(_RECORD, today=_TODAY) == {
        "upload_type": "dataset",
        "title": "smFRET of a riboswitch",
        "description": "Movies, maps and projects of the folding study.",
        "creators": [
            {"name": "Doe, Jane", "affiliation": "A University", "orcid": "0000-0002-1825-0097"},
            {"name": "Roe, Rick"},
        ],
        "access_right": "open",
        "license": "cc-by-4.0",
        "keywords": ["smFRET", "riboswitch"],
        "grants": [{"id": "10.13039/100000002::R01GM000001"}],
        "related_identifiers": [{"identifier": "10.1234/paper.5678", "relation": "isSupplementTo"}],
    }


def test_an_empty_record_names_each_missing_field_and_is_never_sent() -> None:
    assert _fields(DepositMetadata()) == ["title", "description", "authors", "licence"]
    with pytest.raises(InvalidMetadata, match="licence: select a licence") as caught:
        to_zenodo(DepositMetadata(title="t"), today=_TODAY)
    assert "title" not in [e.field for e in caught.value.check.errors]


@pytest.mark.parametrize("access", ["open", "embargoed"])
def test_no_licence_is_applied_by_default(access: str) -> None:
    # Zenodo gives such a dataset cc0-1.0; Tether sends none without the user's choice.
    record = _with(embargo_until="2027-06-01", licence="", access=access)
    assert "licence" in _fields(record)
    with pytest.raises(InvalidMetadata):
        to_zenodo(record, today=_TODAY)


def test_a_restricted_record_may_have_no_licence() -> None:
    record = _with(licence="", access="restricted", access_conditions="Ask the authors.")
    sent = to_zenodo(record, today=_TODAY)
    assert "license" not in sent
    assert sent["access_conditions"] == "Ask the authors."


@pytest.mark.parametrize(
    ("licence", "ok"),
    [
        ("cc0-1.0", True),
        ("odc-by-1.0", True),
        ("CC-BY-4.0", False),
        ("cc by", False),
        ("not-a-real-licence", False),  # the right form, but not in the vocabulary (#1995)
    ],
)
def test_the_licence_is_a_zenodo_licence_id(licence: str, ok: bool) -> None:
    assert ("licence" not in _fields(_with(licence=licence))) is ok


def test_the_licence_list_is_the_dated_copy_of_the_vocabulary() -> None:
    date.fromisoformat(M.LICENCES_READ_ON)
    ids = M._LICENCE_IDS.split()
    assert ids == sorted(set(ids)) and len(ids) == 444
    assert any(f"licenses ({len(ids)} licence ids)" in source for source in M.RULES_SOURCES)


def test_an_embargo_needs_a_future_end_date_and_shows_the_notice() -> None:
    assert _fields(_with(access="embargoed")) == ["embargo_until"]
    assert _fields(_with(access="embargoed", embargo_until="2026-12-12")) == ["embargo_until"]
    assert _fields(_with(access="embargoed", embargo_until="2026-02-30")) == ["embargo_until"]
    record = _with(access="embargoed", embargo_until="2026-12-13")
    check = check_metadata(record, today=_TODAY)
    assert check.ok and check.notices == (PUBLIC_METADATA_NOTICE,)
    sent = to_zenodo(record, today=_TODAY)
    assert (sent["access_right"], sent["embargo_date"]) == ("embargoed", "2026-12-13")


def test_restricted_access_needs_conditions_and_shows_the_notice() -> None:
    assert _fields(_with(access="restricted")) == ["access_conditions"]
    check = check_metadata(_with(access="restricted", access_conditions="Ask."), today=_TODAY)
    assert check.ok and check.notices == (PUBLIC_METADATA_NOTICE,)
    assert "public" in PUBLIC_METADATA_NOTICE


def test_open_access_has_no_notice_and_no_embargo_or_conditions() -> None:
    assert check_metadata(_RECORD, today=_TODAY).notices == ()
    assert _fields(_with(embargo_until="2027-01-01", access_conditions="x")) == [
        "embargo_until",
        "access_conditions",
    ]
    assert _fields(_with(access="closed")) == ["access"]


@pytest.mark.parametrize(
    ("orcid", "ok"),
    [
        ("0000-0002-1825-0097", True),
        ("0000-0002-1694-233X", True),
        ("0000-0002-1825-0098", False),  # the check character is wrong
        ("https://orcid.org/0000-0002-1825-0097", False),
        ("0000000218250097", False),
    ],
)
def test_an_orcid_id_is_checked_with_its_check_character(orcid: str, ok: bool) -> None:
    record = _with(authors=(Author("Doe, Jane"), Author("Roe, Rick", orcid=orcid)))
    assert (_fields(record) == []) is ok
    if not ok:
        assert _fields(record) == ["authors[1].orcid"]


def test_each_list_error_names_its_item() -> None:
    record = _with(
        authors=(Author(" "),),
        funding=(Grant("10.13039/999", "1"), Grant(_NIH, "")),
        keywords=("ok", " "),
        related=(RelatedRecord("", "cites"), RelatedRecord("10.1/x", "isAlternateIdentifier")),
    )
    assert _fields(record) == [
        "authors[0].name",
        "funding[0].funder",
        "funding[1].award",
        "keywords[1]",
        "related[0].identifier",
        "related[1].relation",
    ]
    assert str(check_metadata(record, today=_TODAY).errors[1]).startswith("funding[0].funder: ")


@pytest.mark.parametrize(
    "identifier",
    [
        "10.1234/paper.5678",
        "doi:10.1234/paper.5678",
        "https://doi.org/10.1234/paper.5678",
        "20.500.12345/678",  # Handle
        "hdl:2027/mdp.39015",
        "ark:/12148/btv1b8449691v",
        "http://purl.org/dc/terms/",
        "0317-8471",  # ISSN
        "1050-124X",
        "978-3-16-148410-0",  # ISBN-13
        "ISBN 0-306-40615-2",  # ISBN-10
        "0-8044-2957-X",
        "12345678",  # PubMed ID
        "pmid:12345678",
        "PMC2631623",
        "1998ApJ...500..525S",  # ADS bibliographic code
        "2101.00001",  # arXiv
        "arXiv:2101.00001v2",
        "arXiv:hep-th/9901001",
        "urn:lsid:ubio.org:namebank:11815",
        "4006381333931",  # EAN-13
        "A02-2009-000004BE-A",  # ISTC
        "A02 2009 000004BE A",
        "A022009000004BEA",
        "urn:nbn:de:101:1-201102033592",
        "https://example.org/data?id=1",
    ],
)
def test_an_identifier_of_each_listed_kind_passes(identifier: str) -> None:
    assert _fields(_with(related=(RelatedRecord(identifier, "cites"),))) == []


@pytest.mark.parametrize(
    "identifier",
    [
        "not an identifier",
        "paper",
        "10.1234",  # a DOI prefix with no name
        "www.example.org",  # no scheme, so no URL
        "https://",
        "https://example.org/a b",
        "see Fig. 3/4",
        "0317-8472",  # the check digit of the ISSN is wrong
        "978-3-16-148410-1",  # the check digit of the ISBN-13 is wrong
        "0-306-40615-3",  # the check digit of the ISBN-10 is wrong
        "A02-2009-000004BE-B",  # the check digit of the ISTC is wrong
        "0000-0002-1825-0097",  # an ORCID iD is not a kind that the deposit API lists
        "0000-0002-1826-5862",  # and its digits can also give the check character of an ISTC
        "0000 0002 1826 5862",
        "0840-8268-8668-4048",
        "0000-0001-5000-007X",
    ],
)
def test_an_identifier_of_no_listed_kind_is_refused(identifier: str) -> None:
    record = _with(related=(RelatedRecord("10.1/x", "cites"), RelatedRecord(identifier, "cites")))
    (error,) = check_metadata(record, today=_TODAY).errors
    assert error.field == "related[1].identifier"
    assert "DOI, Handle, ARK" in error.message
    with pytest.raises(InvalidMetadata, match="identifier: give an identifier"):
        to_zenodo(record, today=_TODAY)


def test_the_funders_and_relations_have_the_documented_form() -> None:
    assert all(doi.startswith("10.13039/") for doi in M.FUNDERS)
    assert len(M.FUNDERS) == 26 and len(set(M.RELATIONS)) == len(M.RELATIONS) == 31
    assert "isAlternateIdentifier" not in M.RELATIONS


# --- the JSON file ----------------------------------------------------------------------


def test_the_record_is_written_and_read_as_a_json_file(tmp_path: Path) -> None:
    path = write_metadata_file(_RECORD, tmp_path / "deposit.json")
    data = json.loads(path.read_text(encoding="utf-8"))
    assert (data["format"], data["version"]) == (M.FILE_FORMAT, M.FILE_VERSION)
    assert data["authors"][1] == {"name": "Roe, Rick", "affiliation": "", "orcid": ""}
    assert read_metadata_file(path) == _RECORD


def test_a_file_with_missing_keys_keeps_the_start_values(tmp_path: Path) -> None:
    path = tmp_path / "m.json"
    path.write_text(json.dumps({"format": M.FILE_FORMAT, "version": 1, "title": "T"}), "utf-8")
    assert read_metadata_file(path) == DepositMetadata(title="T")


@pytest.mark.parametrize(
    ("change", "message"),
    [
        ({"format": "other"}, "^format: "),
        ({"version": 2}, "^version: .* version 2, and this Tether reads up to version 1"),
        ({"version": "1"}, "^version: "),
        ({"license": "cc0-1.0"}, "^license: the metadata has no such key"),
        ({"title": 3}, "^title: give a text"),
        ({"keywords": "a"}, "^keywords: give a list"),
        ({"keywords": [1]}, r"^keywords\[0\]: give a text"),
        ({"authors": ["Doe"]}, r"^authors\[0\]: give a JSON object"),
        ({"authors": [{"name": "D", "email": "x"}]}, r"^authors\[0\]\.email: no such key"),
        ({"authors": [{"orcid": "x"}]}, r"^authors\[0\]\.name: give a value"),
        ({"funding": [{"funder": _NIH, "award": 7}]}, r"^funding\[0\]\.award: give a text"),
    ],
)
def test_a_file_that_is_not_a_record_is_refused_naming_its_key(
    tmp_path: Path, change: dict[str, object], message: str
) -> None:
    path = tmp_path / "m.json"
    path.write_text(json.dumps({**_RECORD.to_dict(), **change}), encoding="utf-8")
    with pytest.raises(ValueError, match=message):
        read_metadata_file(path)


def test_a_file_that_is_not_json_is_refused(tmp_path: Path) -> None:
    (tmp_path / "list.json").write_text("[]", encoding="utf-8")
    with pytest.raises(ValueError, match="not a JSON object"):
        read_metadata_file(tmp_path / "list.json")
    with pytest.raises(ValueError, match="cannot read the metadata file"):
        read_metadata_file(tmp_path / "missing.json")


# --- no name from the operating system --------------------------------------------------


def test_no_name_is_taken_from_the_operating_system_account(tmp_path, monkeypatch) -> None:
    sentinel = "osaccount4955"
    for variable in ("USER", "USERNAME", "LOGNAME"):
        monkeypatch.setenv(variable, sentinel)
    monkeypatch.setattr("getpass.getuser", lambda: sentinel)
    record = DepositMetadata()
    assert record.authors == ()
    text = write_metadata_file(record, tmp_path / "m.json").read_text(encoding="utf-8")
    assert sentinel not in text
    assert sentinel not in json.dumps(to_zenodo(_RECORD, today=_TODAY))
    # Neither module reads the account: no getpass, no os.getlogin, no environment, no home.
    root = Path(__file__).resolve().parents[1] / "src" / "tether"
    for module in (root / "deposit" / "metadata.py", root / "project" / "deposit_metadata.py"):
        names = {
            node.id if isinstance(node, ast.Name) else node.attr
            for node in ast.walk(ast.parse(module.read_text(encoding="utf-8")))
            if isinstance(node, ast.Name | ast.Attribute)
        }
        assert not names & {"getpass", "getuser", "getlogin", "environ", "getenv", "home"}


# --- the record in the project ----------------------------------------------------------

h5py = pytest.importorskip("h5py")
np = pytest.importorskip("numpy")


@pytest.fixture
def project(tmp_path: Path):
    from tether.io.schema import create_project
    from tether.project.core import Project

    path = tmp_path / "p.tether"
    create_project(path)
    proj = Project.open(path)
    proj.acquire_lock()
    yield proj
    proj.release_lock()


def _rows(path: Path) -> int:
    with h5py.File(path, "r") as f:
        return f["settings"]["deposit_metadata"].shape[0]


def test_the_record_is_kept_in_the_project_for_the_next_deposit(project) -> None:
    from tether.project.deposit_metadata import read_deposit_metadata, save_deposit_metadata

    assert read_deposit_metadata(project.path) is None
    with h5py.File(project.path, "r") as f:
        before = dict(f.attrs)
    saved = save_deposit_metadata(project, _RECORD)
    assert saved.record == _RECORD and saved.saved_utc and saved.app_version
    assert read_deposit_metadata(project.path) == saved
    with h5py.File(project.path, "r") as f:
        assert dict(f.attrs).keys() == before.keys()  # no root attribute added
        assert f.attrs["schema_version"] == before["schema_version"]


def test_a_save_of_the_same_record_writes_nothing_and_a_change_replaces_it(project) -> None:
    from tether.project.deposit_metadata import read_deposit_metadata, save_deposit_metadata

    first = save_deposit_metadata(project, _RECORD)
    before = project.path.read_bytes()
    assert save_deposit_metadata(project, _RECORD) == first
    assert project.path.read_bytes() == before
    draft = DepositMetadata(title="Only a title")  # a record with errors can be saved
    save_deposit_metadata(project, draft)
    assert _rows(project.path) == 1
    assert read_deposit_metadata(project.path).record == draft


def _by(tag: str, n_authors: int) -> DepositMetadata:
    """A record whose each author has ``tag`` in the name (with a letter outside ASCII)."""
    authors = tuple(
        Author(f"{tag}-Müller, Ana {i}", affiliation="A University", orcid="0000-0002-1825-0097")
        for i in range(n_authors)
    )
    return DepositMetadata(title="T", authors=authors)


def _append_as_before_1989(path: Path, record: DepositMetadata) -> None:
    """Add ``record`` as a new row, as a save did when the dataset was append-only."""
    string = h5py.string_dtype(encoding="utf-8")
    dtype = [(name, string) for name in ("record", "saved_utc", "app_version")]
    text = json.dumps(record.to_dict(), sort_keys=True, ensure_ascii=False)
    with h5py.File(path, "r+") as f:
        settings = f["settings"]
        if "deposit_metadata" not in settings:
            settings.create_dataset("deposit_metadata", (0,), maxshape=(None,), dtype=dtype)
        ds = settings["deposit_metadata"]
        ds.resize((ds.shape[0] + 1,))
        row = [(text, "2026-12-12T10:00:00.000000+00:00", "0.1.0")]
        ds[-1:] = np.array(row, dtype=ds.dtype)


# HDF5 keeps strings in blocks of 4096 bytes or more: a record that is short, one that fills
# most of a block, one that fills a block, and one that needs a larger block.
@pytest.mark.parametrize("n_new", [0, 40])
@pytest.mark.parametrize("n_old", [1, 25, 38, 39, 40, 41, 500])
def test_a_replaced_record_leaves_no_author_in_the_bytes_of_the_file(project, n_old, n_new) -> None:
    from tether.project.deposit_metadata import read_deposit_metadata, save_deposit_metadata

    save_deposit_metadata(project, _by("zq7old", n_old))
    assert b"zq7old" in project.path.read_bytes()  # the search can see a name
    for tag in ("xk4mid", "vb2new"):  # the second save has the space of the first to use
        save_deposit_metadata(project, _by(tag, n_new))
    data = project.path.read_bytes()
    assert b"zq7old" not in data and b"xk4mid" not in data
    assert read_deposit_metadata(project.path).record == _by("vb2new", n_new)


@pytest.mark.parametrize("sizes", [(1, 1), (30, 2, 45, 1, 500, 12)])
@pytest.mark.parametrize("change", [True, False], ids=["new-record", "same-record"])
def test_the_earlier_rows_of_an_older_project_go_at_the_next_save(project, sizes, change) -> None:
    from tether.project.deposit_metadata import read_deposit_metadata, save_deposit_metadata

    records = [_by(f"row{i}zq7", n) for i, n in enumerate(sizes)]
    for record in records:
        _append_as_before_1989(project.path, record)
    last = read_deposit_metadata(project.path)
    assert last.record == records[-1] and _rows(project.path) == len(sizes)

    saved = save_deposit_metadata(project, _RECORD if change else records[-1])

    assert _rows(project.path) == 1
    assert read_deposit_metadata(project.path) == saved
    assert saved.record == _RECORD if change else saved == last
    data = project.path.read_bytes()
    gone = range(len(sizes) if change else len(sizes) - 1)
    assert [i for i in gone if f"row{i}zq7".encode() in data] == []


@pytest.mark.parametrize("n_old", [0, 1, 3])
def test_a_save_that_stops_at_any_step_keeps_a_record(project, monkeypatch, n_old) -> None:
    """Each open of the file can fail: another program can open it between two of them."""
    from tether.project import deposit_metadata as D

    old = [_by(f"row{i}zq7", 25) for i in range(n_old)]
    new = _by("vb2new", 30)
    for record in old:
        _append_as_before_1989(project.path, record)
    start = project.path.read_bytes()
    real_file = h5py.File
    opens_left = 0

    def file(*args: object, **kwargs: object) -> object:
        nonlocal opens_left
        opens_left -= 1
        if opens_left < 0:
            raise BlockingIOError("unable to lock file")
        return real_file(*args, **kwargs)

    for allowed in range(20):
        project.path.write_bytes(start)
        opens_left = allowed
        with monkeypatch.context() as patch:
            patch.setattr(h5py, "File", file)
            try:
                D.save_deposit_metadata(project, new)
            except BlockingIOError:
                done = False
            else:
                done = True
        kept = D.read_deposit_metadata(project.path)
        if allowed < 2:  # the save reads the last record, then stores the new one
            assert (kept and kept.record) == (old[-1] if old else None)
        else:
            assert kept.record == new
        # The next save, of the same record, ends the work.
        assert D.save_deposit_metadata(project, new).record == new
        assert _rows(project.path) == 1
        assert b"zq7" not in project.path.read_bytes()
        if done:
            break
    assert done and allowed > n_old


@pytest.mark.parametrize("sizes", [(30, 8), (36, 3), (30, 8, 20, 14, 1)])
def test_a_text_that_hdf5_moves_leaves_no_part(project, sizes) -> None:
    """HDF5 moves the later strings of a block down and leaves the end of the last one."""
    from tether.project.deposit_metadata import save_deposit_metadata

    for i, n_authors in enumerate(sizes):
        save_deposit_metadata(project, _by(f"s{i}zq7", n_authors))
    save_deposit_metadata(project, _by("last", 1))
    assert b"zq7" not in project.path.read_bytes()


def test_a_save_needs_the_writer_lock(project) -> None:
    from tether.project.deposit_metadata import save_deposit_metadata
    from tether.project.lock import LockedError

    project.release_lock()
    with pytest.raises(LockedError):
        save_deposit_metadata(project, _RECORD)
    project.acquire_lock()


def test_a_record_that_a_newer_tether_saved_is_refused(project) -> None:
    from tether.project.deposit_metadata import read_deposit_metadata, save_deposit_metadata

    save_deposit_metadata(project, _RECORD)
    with h5py.File(project.path, "r+") as f:
        ds = f["settings"]["deposit_metadata"]
        row = ds[0]
        row["record"] = json.dumps({**_RECORD.to_dict(), "version": 2})
        ds[0] = row
    with pytest.raises(ValueError, match="version 2"):
        read_deposit_metadata(project.path)
    with h5py.File(project.path, "r+") as f:
        row = f["settings"]["deposit_metadata"][0]
        row["record"] = "{not json"
        f["settings"]["deposit_metadata"][0] = row
    with pytest.raises(ValueError, match="not JSON"):
        read_deposit_metadata(project.path)
