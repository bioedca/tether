# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""``tether return-leg``: read, and apply, a standalone-tMAVEN return leg (#1704).

Without ``--apply`` the route only reads, through
[`tether.services.handoff.preview_return_leg`][]. With ``--apply`` it writes what
``--windows``, ``--classes`` and ``--idealization`` name, through
[`tether.services.handoff.apply_return_leg`][] on a held project handle: the functions and
the lock contract of the application's reconcile prompt. These tests pin each refusal
before a write as well.
"""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pytest

pytest.importorskip("h5py")
pytest.importorskip("scipy")

from _analysis_store import PARSED, build_store_with_channels  # noqa: E402
from test_handoff import _write_tmaven_model  # noqa: E402, PLC2701
from tether.cli import main  # noqa: E402
from tether.idealize.smd import read_smd, write_smd  # noqa: E402
from tether.imaging.extract import read_molecules  # noqa: E402
from tether.project import lock  # noqa: E402
from tether.project.conditions import set_category_list, sync_conditions  # noqa: E402
from tether.project.core import Project  # noqa: E402
from tether.project.handoff import AppliedReconcile  # noqa: E402
from tether.project.idealize import list_idealizations  # noqa: E402
from tether.services import handoff  # noqa: E402

_N, _T = 3, 20


def _store(tmp_path: Path) -> Path:
    rng = np.random.default_rng(1704)
    donor = rng.uniform(400.0, 800.0, size=(_N, _T))
    acceptor = rng.uniform(200.0, 600.0, size=(_N, _T))
    project, _ = build_store_with_channels(tmp_path, donor, acceptor)
    sync_conditions(project.path)
    set_category_list(project.path, PARSED.condition_id, ["static", "dynamic"])
    return project.path


def _ids(project: Path) -> list[str]:
    return [
        v.decode() if isinstance(v, bytes) else str(v)
        for v in read_molecules(project)["molecule_id"]
    ]


def _return_leg(
    tmp_path: Path, project: Path, *, post: list[int] | None = None, classes=None
) -> Path:
    """Hand ``project`` off, then save the SMD back as tMAVEN would with these edits."""
    handed = tmp_path / "handed.hdf5"
    handoff.hand_off(project, None, out_path=handed)
    smd = read_smd(handed)
    returned = tmp_path / "ret.hdf5"
    write_smd(
        returned,
        smd.raw,
        classes=None if classes is None else np.asarray(classes, dtype="int64"),
        pre_list=np.zeros(_N, dtype="int64"),
        post_list=np.asarray(post if post is not None else [_T] * _N, dtype="int64"),
        molecule_ids=smd.molecule_ids,
        overwrite=True,
    )
    return returned


def _model(tmp_path: Path) -> Path:
    means = np.array([0.3, 0.7])
    return _write_tmaven_model(
        tmp_path / "model.hdf5",
        idealized=np.full((_N, _T), means[0]),
        means=means,
        model_type="vb Consensus HMM",
    )


def test_without_apply_it_prints_the_changes_and_writes_nothing(tmp_path: Path, capsys) -> None:
    project = _store(tmp_path)
    ids = _ids(project)
    ret = _return_leg(tmp_path, project, post=[_T, 12, _T], classes=[2, 0, 7])
    before = project.read_bytes()

    assert main(["return-leg", str(project), str(ret), "--model", str(_model(tmp_path))]) == 0

    out = capsys.readouterr().out
    assert f"ret.hdf5: 3 returning trace(s) matched to molecules of {project}" in out
    assert f"  window {ids[1]}: frames 0-{_T} -> 0-12" in out
    assert f"  class {ids[0]}: '' -> 'dynamic' (class 2)" in out
    assert f"  class {ids[2]}: class 7 is not on the list of its condition" in out
    assert "  model model.hdf5: vb Consensus HMM, 2 state(s), written as 'tmaven-import'" in out
    assert "nothing written" in out
    assert project.read_bytes() == before


def test_the_preview_is_the_service_preview(tmp_path: Path, monkeypatch) -> None:
    project = _store(tmp_path)
    ret = _return_leg(tmp_path, project)
    seen: dict = {}
    real = handoff.preview_return_leg

    def recording(project_arg, smd_path, **kwargs):
        seen.update(project=project_arg, smd=smd_path, kwargs=kwargs)
        return real(project_arg, smd_path, **kwargs)

    monkeypatch.setattr(handoff, "preview_return_leg", recording)
    assert main(["return-leg", str(project), str(ret)]) == 0
    assert seen == {
        "project": project,
        "smd": str(ret),
        "kwargs": {"model_path": None, "model_name": None},
    }


def test_apply_writes_only_the_window_named(tmp_path: Path, capsys) -> None:
    project = _store(tmp_path)
    ids = _ids(project)
    ret = _return_leg(tmp_path, project, post=[10, 12, _T], classes=[2, 0, 0])

    argv = ["return-leg", str(project), str(ret), "--apply", "--windows", ids[1]]
    assert main(argv) == 0

    molecules = read_molecules(project)
    np.testing.assert_array_equal(molecules["analysis_window"][0], [0, _T])  # not named
    np.testing.assert_array_equal(molecules["analysis_window"][1], [0, 12])
    assert [c.decode() if isinstance(c, bytes) else c for c in molecules["category"]] == [""] * 3
    assert "written: 1 window(s), 0 class(es)" in capsys.readouterr().out


def test_apply_all_writes_every_change_of_its_kind(tmp_path: Path, capsys) -> None:
    project = _store(tmp_path)
    ret = _return_leg(tmp_path, project, post=[10, 12, _T], classes=[2, 1, 7])

    argv = ["return-leg", str(project), str(ret), "--apply", "--windows", "all"]
    assert main([*argv, "--classes", "all"]) == 0

    molecules = read_molecules(project)
    assert [tuple(w) for w in molecules["analysis_window"]] == [(0, 10), (0, 12), (0, _T)]
    categories = [c.decode() if isinstance(c, bytes) else c for c in molecules["category"]]
    assert categories == ["dynamic", "static", ""]  # class 7 is unmapped: not written
    out = capsys.readouterr().out
    assert "written: 2 window(s), 2 class(es)" in out
    assert "not written: 1 class(es) not on the list of their condition" in out


def test_apply_writes_through_a_held_project_handle(tmp_path: Path, monkeypatch) -> None:
    project = _store(tmp_path)
    ret = _return_leg(tmp_path, project, post=[10, _T, _T])
    seen: dict = {}

    def recording(project_arg, smd_path, **kwargs):
        seen.update(handle=project_arg, smd=smd_path, kwargs=kwargs)
        seen["held"] = project_arg.lock_path.exists()
        return AppliedReconcile()

    monkeypatch.setattr(handoff, "apply_return_leg", recording)
    argv = ["return-leg", str(project), str(ret), "--apply", "--windows", "all"]
    assert main(argv) == 0

    assert isinstance(seen["handle"], Project) and seen["handle"].path == project
    assert seen["held"] is True  # the writer lock is held for the write
    assert seen["kwargs"]["accept_windows"] is True
    assert seen["kwargs"]["accept_classes"] == ()
    assert seen["kwargs"]["import_idealization"] is False
    assert not seen["handle"].lock_path.exists()  # and released after it


def test_apply_imports_the_model_as_a_new_idealization(tmp_path: Path, capsys) -> None:
    project = _store(tmp_path)
    ret = _return_leg(tmp_path, project)
    model = str(_model(tmp_path))

    argv = ["return-leg", str(project), str(ret), "--model", model, "--apply", "--idealization"]
    assert main([*argv, "--model-name", "from-tmaven"]) == 0
    assert list_idealizations(project) == ["from-tmaven"]
    assert "written: 0 window(s), 0 class(es), the idealization 'from-tmaven'" in (
        capsys.readouterr().out
    )

    # The same model under the name is kept, never written twice (#1776).
    before = project.read_bytes()
    assert main([*argv, "--model-name", "from-tmaven"]) == 0
    out = capsys.readouterr().out
    assert "written: 0 window(s), 0 class(es)\n" in out
    assert "kept: the idealization 'from-tmaven'" in out
    assert project.read_bytes() == before

    # Another model under that name is refused before any write.
    means = np.array([0.2, 0.8])
    other = _write_tmaven_model(
        tmp_path / "other.hdf5",
        idealized=np.full((_N, _T), means[0]),
        means=means,
        model_type="vb Consensus HMM",
    )
    argv[4] = str(other)
    assert main([*argv, "--model-name", "from-tmaven"]) == 2
    assert "already has the model 'from-tmaven', and it differs" in capsys.readouterr().err
    assert project.read_bytes() == before


def test_a_refused_edit_write_names_the_model_and_the_same_request_completes(
    tmp_path: Path, capsys, monkeypatch
) -> None:
    """#1776: a lock taken over between the model write and the window write."""
    from tether.project import handoff as core

    project = _store(tmp_path)
    ret = _return_leg(tmp_path, project, post=[10, _T, _T])
    model = str(_model(tmp_path))
    real_import = core._import_model
    other = lock.LockIdentity(host="OTHER-HOST", user="other", pid=999)

    def import_then_steal(*args, **kwargs):
        result = real_import(*args, **kwargs)
        assert lock.release(project, lock.acquire(project, identity=other, steal=True))
        return result

    monkeypatch.setattr(core, "_import_model", import_then_steal)
    argv = [
        "return-leg",
        str(project),
        str(ret),
        "--model",
        model,
        "--apply",
        "--idealization",
        "--windows",
        "all",
    ]
    assert main(argv) == 1
    err = capsys.readouterr().err
    assert "the idealization 'tmaven-import' is in the project" in err
    assert "apply the same return leg again" in err
    assert list_idealizations(project) == ["tmaven-import"]
    np.testing.assert_array_equal(read_molecules(project)["analysis_window"][0], [0, _T])
    assert lock.read_lock(project) is None

    monkeypatch.undo()
    assert main(argv) == 0
    out = capsys.readouterr().out
    assert "written: 1 window(s), 0 class(es)\n" in out
    assert "kept: the idealization 'tmaven-import'" in out
    np.testing.assert_array_equal(read_molecules(project)["analysis_window"][0], [0, 10])


@pytest.mark.parametrize(
    ("extra", "message"),
    [
        (["--windows", "all"], "windows name changes to write; pass apply to write them"),
        (["--idealization"], "idealization name changes to write; pass apply"),
        (["--apply"], "apply writes the changes that windows, classes or idealization name"),
        (["--apply", "--idealization"], "idealization imports the model of model"),
        (["--apply", "--windows", "all", "--windows", "mol-1"], "give all or molecule ids"),
        (["--apply", "--classes", "mol-none"], "the return leg has no class change for mol-none"),
        (["--model-name", "a/b"], "model name 'a/b' is not allowed"),
        (["--model", "no-such-model.hdf5"], "no model file no-such-model.hdf5"),
    ],
)
def test_a_bad_request_is_refused_before_any_write(
    tmp_path: Path, capsys, extra: list[str], message: str
) -> None:
    project = _store(tmp_path)
    ret = _return_leg(tmp_path, project, post=[10, _T, _T], classes=[1, 0, 0])
    before = project.read_bytes()

    assert main(["return-leg", str(project), str(ret), *extra]) == 2
    assert message in capsys.readouterr().err
    assert project.read_bytes() == before


def test_a_project_another_writer_holds_fails_with_1(tmp_path: Path, capsys) -> None:
    project = _store(tmp_path)
    ret = _return_leg(tmp_path, project, post=[10, _T, _T])
    other = Project(project, identity=lock.LockIdentity("other-host", "someone", 4242))
    other.acquire_lock()
    try:
        argv = ["return-leg", str(project), str(ret), "--apply", "--windows", "all"]
        assert main(argv) == 1
    finally:
        other.release_lock()
    assert "cannot take the lock of" in capsys.readouterr().err
    np.testing.assert_array_equal(read_molecules(project)["analysis_window"][0], [0, _T])


def test_a_return_leg_that_cannot_be_read_fails_with_1(tmp_path: Path, capsys) -> None:
    project = _store(tmp_path)
    broken = tmp_path / "broken.hdf5"
    broken.write_bytes(b"not an hdf5 file")

    assert main(["return-leg", str(project), str(broken)]) == 1
    assert "cannot read the return leg" in capsys.readouterr().err


def test_a_lock_the_file_system_refuses_fails_with_1(tmp_path: Path, capsys, monkeypatch) -> None:
    project = _store(tmp_path)
    ret = _return_leg(tmp_path, project, post=[10, _T, _T])

    def refused(path, **_kwargs):
        raise PermissionError(13, "Permission denied", f"{path}.lock")

    monkeypatch.setattr(lock, "acquire", refused)

    assert main(["return-leg", str(project), str(ret), "--apply", "--windows", "all"]) == 1
    assert "cannot take the lock of" in capsys.readouterr().err
    np.testing.assert_array_equal(read_molecules(project)["analysis_window"][0], [0, _T])


def test_the_lines_it_prints_are_escaped(tmp_path: Path, capsys, monkeypatch) -> None:
    import tether.cli_handoff as route  # noqa: PLC0415

    project = _store(tmp_path)
    ret = _return_leg(tmp_path, project)
    monkeypatch.setattr(route, "_format_report", lambda _report, _project: ["model \x1b[31mred"])

    assert main(["return-leg", str(project), str(ret)]) == 0
    out = capsys.readouterr().out
    assert "\x1b" not in out
    assert "model \\x1b[31mred" in out


def test_a_file_that_is_not_a_project_is_refused(tmp_path: Path, capsys) -> None:
    project = _store(tmp_path)
    ret = _return_leg(tmp_path, project)
    text = tmp_path / "text.tether"
    text.write_text("hello", encoding="utf-8")

    assert main(["return-leg", str(text), str(ret)]) == 2
    assert f"cannot open {text}" in capsys.readouterr().err


def test_a_return_leg_unreadable_under_the_lock_fails_and_releases_it(
    tmp_path: Path, capsys
) -> None:
    project = _store(tmp_path)
    broken = tmp_path / "broken.hdf5"
    broken.write_bytes(b"not an hdf5 file")

    assert main(["return-leg", str(project), str(broken), "--apply", "--windows", "all"]) == 1
    assert "cannot read the return leg" in capsys.readouterr().err
    assert lock.read_lock(project) is None


def test_a_write_that_fails_is_reported_and_releases_the_lock(
    tmp_path: Path, capsys, monkeypatch
) -> None:
    project = _store(tmp_path)
    ret = _return_leg(tmp_path, project, post=[10, _T, _T])

    def failing(*_args, **_kwargs):
        raise ValueError("the write failed")

    monkeypatch.setattr(handoff, "apply_return_leg", failing)

    assert main(["return-leg", str(project), str(ret), "--apply", "--windows", "all"]) == 1
    assert "the write failed" in capsys.readouterr().err
    assert lock.read_lock(project) is None
    np.testing.assert_array_equal(read_molecules(project)["analysis_window"][0], [0, _T])


def test_the_service_given_a_path_writes_under_the_core_lock(tmp_path: Path) -> None:
    project = _store(tmp_path)
    ret = _return_leg(tmp_path, project, post=[10, _T, _T])

    applied = handoff.apply_return_leg(project, ret, accept_windows=True)

    assert len(applied.windows_applied) == 1
    np.testing.assert_array_equal(read_molecules(project)["analysis_window"][0], [0, 10])
    assert lock.read_lock(project) is None


def test_a_conflict_copy_is_named_escaped(tmp_path: Path, capsys, monkeypatch) -> None:
    project = _store(tmp_path)
    ret = _return_leg(tmp_path, project)
    monkeypatch.setattr(lock, "conflict_copies", lambda p: [Path(p).with_name("c-\x1b[2J.tether")])

    assert main(["return-leg", str(project), str(ret)]) == 0
    err = capsys.readouterr().err
    assert "\x1b" not in err
    assert "conflict copy beside" in err and "c-\\x1b[2J.tether" in err


def _rewritten_after_the_check(monkeypatch, rewrite) -> None:
    """Run ``rewrite`` right after the preview the named ids are checked against."""
    real = handoff.preview_return_leg

    def preview_then_rewrite(*args, **kwargs):
        report = real(*args, **kwargs)
        rewrite()
        return report

    monkeypatch.setattr(handoff, "preview_return_leg", preview_then_rewrite)


def test_a_return_leg_rewritten_after_the_check_is_refused(
    tmp_path: Path, capsys, monkeypatch
) -> None:
    """#1775: an SMD saved again between the check and the write is refused, not applied."""
    project = _store(tmp_path)
    ids = _ids(project)
    ret = _return_leg(tmp_path, project, post=[_T, 12, _T])
    _rewritten_after_the_check(
        monkeypatch, lambda: _return_leg(tmp_path, project, post=[_T, 7, _T])
    )
    before = project.read_bytes()

    assert main(["return-leg", str(project), str(ret), "--apply", "--windows", ids[1]]) == 2
    assert "the return leg ret.hdf5 changed after the preview" in capsys.readouterr().err
    assert project.read_bytes() == before
    assert lock.read_lock(project) is None


def test_a_model_rewritten_after_the_check_is_refused(tmp_path: Path, capsys, monkeypatch) -> None:
    """#1775: the model imported is the model read under the lock, or none is."""
    project = _store(tmp_path)
    ret = _return_leg(tmp_path, project)
    model = _model(tmp_path)

    def rewrite_model() -> None:
        means = np.array([0.1, 0.5, 0.9])
        _write_tmaven_model(
            model, idealized=np.full((_N, _T), means[0]), means=means, model_type="vbFRET"
        )

    _rewritten_after_the_check(monkeypatch, rewrite_model)
    argv = ["return-leg", str(project), str(ret), "--model", str(model), "--apply"]

    assert main([*argv, "--idealization"]) == 2
    assert "the model model.hdf5 changed after the preview" in capsys.readouterr().err
    assert list_idealizations(project) == []
    assert lock.read_lock(project) is None


def test_a_retry_naming_ids_completes_a_write_that_partly_landed(
    tmp_path: Path, capsys, monkeypatch
) -> None:
    """#1776: a change that landed before the write failed is named again on the retry."""
    import h5py

    project = _store(tmp_path)
    ret = _return_leg(tmp_path, project, post=[10, 12, _T])
    ids = _ids(project)
    model = str(_model(tmp_path))
    real_setitem = h5py.Dataset.__setitem__

    def write_then_fail(self, key, value):
        real_setitem(self, key, value)
        if self.name.startswith("/molecules/"):
            raise OSError("closing failed")

    monkeypatch.setattr(h5py.Dataset, "__setitem__", write_then_fail)
    argv = ["return-leg", str(project), str(ret), "--model", model, "--apply", "--idealization"]
    argv += ["--windows", ids[0], "--windows", ids[1]]
    assert main(argv) == 1
    assert "2 window(s) and 0 class(es) of the accepted changes read as written" in (
        capsys.readouterr().err
    )

    monkeypatch.undo()
    assert main(argv) == 0
    out = capsys.readouterr().out
    assert "written: 0 window(s), 0 class(es)\n" in out
    assert "kept: the idealization 'tmaven-import'" in out
    np.testing.assert_array_equal(
        read_molecules(project)["analysis_window"][:2], [[0, 10], [0, 12]]
    )
