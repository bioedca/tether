# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""``tether label reject`` and the registered ``label reject`` command (#1496, PRD §7.2).

The acceptance criteria of #1496 that the command line meets alone, one test or more each:

* the route writes a reject with its reason, and the output names the molecule and the code;
* an unknown code is refused, and the message names the codes the command accepts;
* ``other`` with no note is refused, and nothing is written.

Plus the edges of the route: ``threshold`` is refused (a score threshold writes it, with its
value), a molecule the project does not hold is refused, a reason change appends one reject
and one reason row, the same code and note again write nothing, and a lock that cannot be
taken exits 1. The comparison with the application window is in
``tests/test_shell_reject_reason.py``. The stores are built here; nothing is an oracle.
"""

from __future__ import annotations

from pathlib import Path

import pytest

pytest.importorskip("h5py")
pytest.importorskip("numpy")

import h5py  # noqa: E402
import numpy as np  # noqa: E402

from tether import cli  # noqa: E402
from tether.cli import main  # noqa: E402
from tether.io.schema import MOLECULES_DTYPE, TABLE, create_project  # noqa: E402
from tether.project import Project, lock  # noqa: E402
from tether.project import labels as L  # noqa: E402
from tether.services import (
    RequestRefused,  # noqa: E402
    curation,  # noqa: E402
)

_CODES = "unspecified, no-anticorrelation, multiple-molecules, artifact, low-signal, other"


def _seed(tmp_path: Path, keys: tuple[str, ...] = ("k1", "k2")) -> Path:
    """A ``.tether`` whose ``/molecules`` holds ``keys`` (uncurated, one condition)."""
    path = create_project(tmp_path / "exp.tether")
    rows = np.zeros(len(keys), dtype=MOLECULES_DTYPE)
    for field in MOLECULES_DTYPE.names:
        if MOLECULES_DTYPE[field].kind == "O":
            rows[field] = ""
    rows["molecule_key"] = keys
    rows["condition_id"] = "cond"
    with h5py.File(path, "r+") as f:
        table = f["molecules"][TABLE]
        table.resize((len(keys),))
        table[:] = rows
    return path


def _reject(path: Path, *extra: str) -> int:
    return main(["label", "reject", str(path), "--molecule", "k1", *extra])


def _record(path: Path) -> dict[str, str]:
    record = L.reject_record_of(path, "k1")
    assert record is not None
    return {name: L._to_str(record[name]) for name in ("reason", "note", "labeler")}


def _counts(path: Path) -> tuple[int, int]:
    return L.read_labels(path).shape[0], L.read_reject_log(path).shape[0]


def test_the_route_writes_a_reject_with_its_reason(tmp_path: Path, capsys) -> None:
    path = _seed(tmp_path)
    code = _reject(path, "--reason", "artifact", "--note", "drift at 40 s", "--by", "ana")
    assert code == 0
    assert L.curation_label_of(path, "k1") == int(L.CurationLabel.REJECT)
    assert L.curation_label_of(path, "k2") == int(L.CurationLabel.UNCURATED)
    assert _record(path) == {"reason": "artifact", "note": "drift at 40 s", "labeler": "ana"}
    out = capsys.readouterr().out
    assert out.strip() == f"{path}: rejected k1 with the reason artifact (drift at 40 s)"


def test_the_curator_is_the_login_when_no_name_is_given(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr(L, "default_labeler", lambda: "login-name")
    path = _seed(tmp_path)
    assert _reject(path, "--reason", "low-signal") == 0
    assert _record(path)["labeler"] == "login-name"


@pytest.mark.parametrize("reason", ["bogus", "Artifact", ""])
def test_an_unknown_code_is_refused_and_the_codes_are_named(
    tmp_path: Path, capsys, reason: str
) -> None:
    path = _seed(tmp_path)
    assert _reject(path, "--reason", reason) == 2
    err = capsys.readouterr().err
    assert f"unknown reject reason {reason!r}" in err
    assert _CODES in err
    assert _counts(path) == (0, 0)


def test_threshold_is_refused_because_a_threshold_writes_it(tmp_path: Path, capsys) -> None:
    path = _seed(tmp_path)
    assert _reject(path, "--reason", "threshold") == 2
    err = capsys.readouterr().err
    assert "the reason 'threshold' is written by a score threshold" in err
    assert _CODES in err
    assert _counts(path) == (0, 0)


@pytest.mark.parametrize("note", [None, "", "   "])
def test_other_with_no_note_is_refused_and_writes_nothing(
    tmp_path: Path, capsys, note: str | None
) -> None:
    path = _seed(tmp_path)
    extra = () if note is None else ("--note", note)
    assert _reject(path, "--reason", "other", *extra) == 2
    assert "the reason 'other' needs a note that says the reason" in capsys.readouterr().err
    assert _counts(path) == (0, 0)
    assert L.curation_label_of(path, "k1") == int(L.CurationLabel.UNCURATED)


def test_other_with_a_note_is_written(tmp_path: Path) -> None:
    path = _seed(tmp_path)
    assert _reject(path, "--reason", "other", "--note", "two spots merge", "--by", "ana") == 0
    assert _record(path) == {"reason": "other", "note": "two spots merge", "labeler": "ana"}


def test_a_note_hdf5_cannot_store_is_refused(tmp_path: Path, capsys) -> None:
    path = _seed(tmp_path)
    assert _reject(path, "--reason", "artifact", "--note", "drift\x00at 40 s") == 2
    assert "note" in capsys.readouterr().err
    assert _counts(path) == (0, 0)


def test_a_molecule_the_project_does_not_hold_is_refused(tmp_path: Path, capsys) -> None:
    path = _seed(tmp_path)
    code = main(["label", "reject", str(path), "--molecule", "nope", "--reason", "artifact"])
    assert code == 2
    assert "no molecule with molecule_key 'nope'" in capsys.readouterr().err
    assert _counts(path) == (0, 0)


def test_a_project_that_cannot_be_opened_is_refused(tmp_path: Path, capsys) -> None:
    code = main(
        ["label", "reject", str(tmp_path / "absent.tether"), "--molecule", "k1"]
        + ["--reason", "artifact"]
    )
    assert code == 2
    assert "cannot open" in capsys.readouterr().err


def test_a_reason_change_appends_one_reject_and_one_reason_row(tmp_path: Path, capsys) -> None:
    path = _seed(tmp_path)
    assert _reject(path, "--reason", "artifact", "--by", "ana") == 0
    capsys.readouterr()
    assert _reject(path, "--reason", "multiple-molecules", "--by", "ana") == 0
    out = capsys.readouterr().out
    assert "the reject of k1 now has the reason multiple-molecules" in out
    assert _counts(path) == (2, 2)
    assert _record(path)["reason"] == "multiple-molecules"


def test_the_same_reason_and_note_again_write_nothing(tmp_path: Path, capsys) -> None:
    path = _seed(tmp_path)
    assert _reject(path, "--reason", "artifact", "--note", "drift", "--by", "ana") == 0
    capsys.readouterr()
    assert _reject(path, "--reason", "artifact", "--note", "drift", "--by", "bob") == 0
    out = capsys.readouterr().out
    assert "k1 is rejected already with the reason artifact" in out
    assert "nothing written" in out
    assert _counts(path) == (1, 1)
    assert _record(path)["labeler"] == "ana"


def test_a_new_note_with_the_same_code_is_a_change(tmp_path: Path) -> None:
    path = _seed(tmp_path)
    assert _reject(path, "--reason", "artifact", "--note", "drift", "--by", "ana") == 0
    assert _reject(path, "--reason", "artifact", "--note", "bleed-through", "--by", "ana") == 0
    assert _counts(path) == (2, 2)
    assert _record(path)["note"] == "bleed-through"


def test_a_lock_another_session_holds_exits_one(tmp_path: Path, capsys) -> None:
    path = _seed(tmp_path)
    other = Project(path, identity=lock.LockIdentity("other-host", "someone", 4242))
    other.acquire_lock()
    try:
        assert _reject(path, "--reason", "artifact") == 1
    finally:
        other.release_lock()
    assert "cannot take the lock" in capsys.readouterr().err
    assert _counts(path) == (0, 0)


def test_the_command_takes_and_gives_back_the_lock(tmp_path: Path) -> None:
    path = _seed(tmp_path)
    assert _reject(path, "--reason", "artifact") == 0
    assert not lock.lock_path(path).exists()


def test_the_codes_the_parser_names_are_the_codes_a_curator_may_choose() -> None:
    # The parser keeps its own tuple so that ``tether --version`` imports no store code.
    assert curation.choosable_reject_reasons() == cli._REJECT_REASON_CODES
    assert ", ".join(curation.choosable_reject_reasons()) == _CODES
    assert "threshold" in curation.reject_reason_meanings()


@pytest.mark.parametrize(
    ("fields", "match"),
    [
        ({"reason": "bogus"}, "unknown reject reason"),
        ({"reason": "threshold"}, "score threshold"),
        ({"reason": "other"}, "needs a note"),
        ({"reason": "artifact", "by": "  "}, "curator"),
        ({"reason": "artifact", "by": "\u200d"}, "curator"),
        ({"reason": "artifact", "by": "a\x00b"}, "control character"),
        ({"reason": "artifact", "by": "a\nb"}, "control character"),
        ({"reason": "artifact", "by": "ana\u202e"}, "control character"),
        ({"reason": "artifact", "by": "\udcff"}, "control character"),
        ({"reason": "artifact", "by": "line\u2028break"}, "control character"),
    ],
)
def test_the_service_refuses_before_it_opens_the_project(fields: dict, match: str) -> None:
    request = curation.LabelRejectRequest(project="never-opened.tether", molecule="k1", **fields)
    with pytest.raises(RequestRefused, match=match):
        curation.run(request)


def test_a_curator_name_the_store_cannot_hold_is_refused_before_any_write(
    tmp_path: Path, capsys
) -> None:
    # An argument that is not valid UTF-8 reaches Python as a lone surrogate. Written, it
    # failed only after /labels had grown by a blank row.
    path = _seed(tmp_path)
    assert _reject(path, "--reason", "artifact", "--by", "\udcff") == 2
    assert "control character" in capsys.readouterr().err
    assert _counts(path) == (0, 0)


def test_a_name_with_a_joiner_is_a_curator_name(tmp_path: Path) -> None:
    # Persian and other scripts need the zero-width non-joiner inside ordinary names.
    path = _seed(tmp_path)
    assert _reject(path, "--reason", "artifact", "--by", "\u0645\u06cc\u200c\u0631\u0627") == 0
    assert _record(path)["labeler"] == "\u0645\u06cc\u200c\u0631\u0627"


def test_a_project_that_cannot_be_read_exits_one(tmp_path: Path, capsys, monkeypatch) -> None:
    path = _seed(tmp_path)

    def unreadable(_path, _key):
        raise OSError("the store cannot be read")

    monkeypatch.setattr(L, "curation_label_of", unreadable)
    assert _reject(path, "--reason", "artifact") == 1
    assert "cannot read exp.tether: the store cannot be read" in capsys.readouterr().err
    assert not lock.lock_path(path).exists()


def test_a_write_that_fails_exits_one(tmp_path: Path, capsys, monkeypatch) -> None:
    path = _seed(tmp_path)

    def failing(self, key, **_kwargs):
        raise OSError("disk full")

    monkeypatch.setattr(Project, "reject", failing)
    assert _reject(path, "--reason", "artifact") == 1
    assert "disk full" in capsys.readouterr().err
    assert _counts(path) == (0, 0)
    assert not lock.lock_path(path).exists()
