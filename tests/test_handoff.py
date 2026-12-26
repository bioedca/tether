# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""Bidirectional tMAVEN hand-off + non-destructive return-leg re-import (M2 S7; FR-IDEALIZE).

Locks the headless core of "Hand to tMAVEN" (PRD §7.4/§5.3):

* the outbound SMD export (superset coords/ids + analysis windows ride along);
* the return leg's **exact intensity-trace matching** against the retained store —
  robust to reordered / subset returning SMDs, unmatched rows reported not guessed;
* the per-trace reconcile diff (analysis-window + class), and its **non-destructive**
  commit — an imported tMAVEN model lands as a *new* ``/idealization/{model}`` (rows
  remapped by the match, additive so ``schema-guard`` holds), an accepted window edit
  re-stales that molecule's dependent idealizations, and a returning tMAVEN class
  resolves through its condition's persisted integer↔category lookup (class ``0`` ↔
  uncategorized, class ``k`` ↔ the ``k``-th category; #367, ADR-0125) while an
  unmapped class is surfaced as deferred and never written.

Wholly headless (no sidecar / Qt); the interactive reconcile dialog is the M2 S7
PR-B GUI follow-up.
"""

from __future__ import annotations

import os
import re
import stat
from pathlib import Path

import pytest

pytest.importorskip("numpy")
pytest.importorskip("scipy")
pytest.importorskip("h5py")

import h5py  # noqa: E402
import numpy as np  # noqa: E402

from _synth import step_traces as _step_trace  # noqa: E402
from tether.idealize import IdealizationResult, StateModel, read_smd  # noqa: E402
from tether.idealize.smd import write_smd  # noqa: E402
from tether.imaging.aperture import IntegratedTraces  # noqa: E402
from tether.imaging.calibrate import RegistrationMap  # noqa: E402
from tether.imaging.coloc import ColocalizedMolecules  # noqa: E402
from tether.imaging.extract import (  # noqa: E402
    MoleculeTraces,
    MovieMetadata,
    read_molecules,
    write_extraction,
)
from tether.imaging.register import PolyTransform2D  # noqa: E402
from tether.imaging.split import ChannelGeometry  # noqa: E402
from tether.io.filename import parse_filename  # noqa: E402
from tether.io.schema import build_manifest, create_project, diff_manifest, introspect  # noqa: E402
from tether.project import jobs  # noqa: E402
from tether.project.core import Project  # noqa: E402
from tether.project.handoff import (  # noqa: E402
    ClassChange,
    ReturnLegChanged,
    WindowChange,
    apply_reconcile,
    hand_off_to_tmaven,
    read_return_leg,
)
from tether.project.idealize import (  # noqa: E402
    idealize_molecules,
    list_idealizations,
    read_idealization,
    stale_molecule_keys,
    write_idealization_model,
)
from tether.project.snapshots import read_drawn_fit  # noqa: E402

_PARSED = parse_filename("Bla_UCKOPSB_T-box_35pM_tRNA_600nM_010.tif")
_WINDOW = 21


# --------------------------------------------------------------------------- #
# store builder (controlled trace values, no imaging pipeline)
# --------------------------------------------------------------------------- #
def _distinct_coords(n: int) -> np.ndarray:
    return np.array([[12.0 + 1.7 * i, 14.0 + 2.3 * (i % 7)] for i in range(n)], dtype="float64")


def _reg_map() -> RegistrationMap:
    poly = PolyTransform2D(
        a=np.array([0.0, 1.0, 0.0, 0.0, 0.0, 0.0]),
        b=np.array([0.0, 0.0, 1.0, 0.0, 0.0, 0.0]),
        norm_xy=np.eye(3),
        norm_uv=np.eye(3),
    )
    return RegistrationMap(
        reference_channel=1,
        moving_channel=2,
        ref_to_moving=poly,
        moving_to_ref=poly,
        rms_residual=0.1,
        n_control_points=100,
    )


def _integrated(intensity: np.ndarray) -> IntegratedTraces:
    intensity = np.asarray(intensity, dtype="float64")
    n = intensity.shape[0]
    background = np.full_like(intensity, 100.0)
    return IntegratedTraces(
        intensity=intensity,
        total=intensity + background,
        background=background,
        valid=np.ones(n, dtype=bool),
    )


def _build_store(
    path: Path,
    donor: np.ndarray,
    acceptor: np.ndarray,
    *,
    coords: np.ndarray | None = None,
    acceptor_coords: np.ndarray | None = None,
) -> tuple[Project, list[str]]:
    """A ``.tether`` whose ``/traces/{donor,acceptor}_corrected`` equal the inputs.

    ``coords`` are the donor coordinates; ``acceptor_coords`` defaults to the same
    array. Pass a different array to make a donor/acceptor swap visible.
    """
    donor = np.asarray(donor, dtype="float64")
    acceptor = np.asarray(acceptor, dtype="float64")
    n, t = donor.shape
    coords = _distinct_coords(n) if coords is None else np.asarray(coords, dtype="float64")
    acceptor_coords = (
        coords if acceptor_coords is None else np.asarray(acceptor_coords, dtype="float64")
    )
    mols = ColocalizedMolecules(
        donor_xy=coords,
        acceptor_xy=acceptor_coords,
        acceptor_detected=np.zeros(n, dtype=bool),
        donor_index=np.arange(n, dtype=np.intp),
        acceptor_index=np.full(n, -1, dtype=np.intp),
    )
    traces = MoleculeTraces(
        donor=_integrated(donor),
        acceptor=_integrated(acceptor),
        donor_patches=np.zeros((n, _WINDOW, _WINDOW), dtype="float32"),
        acceptor_patches=np.zeros((n, _WINDOW, _WINDOW), dtype="float32"),
        window=_WINDOW,
        disk_radius=3.0,
        ring_inner=6.0,
        ring_outer=8.0,
        bg_window=10,
    )
    movie = MovieMetadata(
        movie_id="mov-1",
        sha256="a" * 64,
        n_frames=t,
        height=64,
        width=64,
        donor_geometry=ChannelGeometry(crop=(1, 1, 64, 64)),
        acceptor_geometry=ChannelGeometry(crop=(1, 65, 64, 128)),
    )
    create_project(path, overwrite=True)
    write_extraction(
        path,
        movie=movie,
        molecules=mols,
        traces=traces,
        parsed=_PARSED,
        registration_map=_reg_map(),
    )
    proj = Project.open(path)
    keys = [
        k.decode() if isinstance(k, bytes) else str(k) for k in read_molecules(path)["molecule_key"]
    ]
    return proj, keys


def _write_tmaven_model(
    path: Path,
    *,
    idealized: np.ndarray,
    means: np.ndarray,
    model_type: str,
    ran: np.ndarray | None = None,
):
    """A minimal Appendix-D.2 ``model`` file (what a tMAVEN return leg brings back).

    ``ran`` records the SMD indices tMAVEN actually fit (default: all rows); pass a
    subset to model a deselected-before-fit trace (its ``idealized`` row stays NaN).
    """
    idealized = np.asarray(idealized, dtype="float64")
    means = np.asarray(means, dtype="float64")
    ran = np.arange(idealized.shape[0]) if ran is None else np.asarray(ran)
    with h5py.File(path, "w") as f:
        g = f.create_group("model")
        g.attrs["type"] = model_type
        g.create_dataset("nstates", data=means.shape[0])
        g.create_dataset("mean", data=means)
        g.create_dataset("var", data=np.full(means.shape[0], 0.01))
        g.create_dataset("tmatrix", data=np.eye(means.shape[0]))
        g.create_dataset("norm_tmatrix", data=np.eye(means.shape[0]) * 0.9)
        g.create_dataset("idealized", data=idealized)
        g.create_dataset("likelihood", data=np.array([[1.0, 0, 0, 0, 0], [3.5, 0, 0, 0, 0]]))
        g.create_dataset("ran", data=np.asarray(ran, dtype="int64"))
        g.create_dataset("dtype", data="FRET")
    return path


def _model_idealized(smd_raw_len: int, n: int, means: np.ndarray) -> np.ndarray:
    """A canned per-frame idealized path (constant at ``means[0]`` over the window)."""
    out = np.full((n, smd_raw_len), np.nan)
    out[:, :] = means[0]
    return out


def _fake_idealizer(nstates: int = 2):
    """A fake ``run_vbfret`` for seeding a prior in-app model over the store windows."""

    def _run(smd_path, **_kwargs):
        smd = read_smd(smd_path)
        nm, t = smd.n_molecules, smd.n_frames
        means = np.linspace(0.2, 0.8, nstates)
        pre = smd.pre_list if smd.pre_list is not None else np.zeros(nm, dtype=int)
        post = smd.post_list if smd.post_list is not None else np.full(nm, t, dtype=int)
        idealized = np.full((nm, t), np.nan)
        for i in range(nm):
            idealized[i, int(pre[i]) : int(post[i])] = means[0]
        model = StateModel(
            model_type="vbconhmm",
            nstates=nstates,
            means=means,
            variances=np.full(nstates, 0.01),
            tmatrix=np.eye(nstates),
            norm_tmatrix=np.eye(nstates) * 0.9,
            elbo=-10.0,
            dtype="FRET",
            idealized=idealized,
            ran=np.arange(nm, dtype="int64"),
        )
        return IdealizationResult(
            model=model, state_paths={}, dwells=[], model_path=Path(smd_path), status={}
        )

    return _run


# --------------------------------------------------------------------------- #
# outbound leg
# --------------------------------------------------------------------------- #
def test_hand_off_writes_smd_with_superset_and_windows(tmp_path):
    proj, _keys = _build_store(tmp_path / "p.tether", _step_trace(4, 30), _step_trace(4, 30) * 0.5)
    out = tmp_path / "handoff.hdf5"
    manifest = hand_off_to_tmaven(proj, out_path=out)

    assert out.exists()
    assert manifest.n_molecules == 4
    smd = read_smd(out)
    assert smd.raw.shape == (4, 30, 2)
    # superset coords + identities ride along (Tether->Tether recoverable, §5.3)
    assert smd.molecule_ids == manifest.molecule_ids
    assert smd.molecule_keys == manifest.molecule_keys
    assert smd.donor_xy is not None and smd.donor_xy.shape == (4, 2)
    # analysis windows ride along; every molecule is uncategorized, so class 0
    assert smd.pre_list is not None and smd.post_list is not None
    np.testing.assert_array_equal(smd.classes, np.zeros(4, dtype="int64"))
    assert manifest.classes == [0, 0, 0, 0] and manifest.unclassed == []
    # SMD raw == the store's corrected traces (donor, acceptor)
    np.testing.assert_allclose(smd.raw[:, :, 0], _step_trace(4, 30))
    np.testing.assert_allclose(smd.raw[:, :, 1], _step_trace(4, 30) * 0.5)


def test_hand_off_subset_in_requested_order(tmp_path):
    donor = _step_trace(5, 20)
    proj, keys = _build_store(tmp_path / "p.tether", donor, donor * 0.5)
    out = tmp_path / "sub.hdf5"
    manifest = hand_off_to_tmaven(proj, [keys[3], keys[1]], out_path=out)
    # exported in the *requested* key order, not store order
    assert manifest.molecule_keys == [keys[3], keys[1]]
    smd = read_smd(out)
    assert smd.raw.shape[0] == 2
    np.testing.assert_allclose(smd.raw[0, :, 0], donor[3])
    np.testing.assert_allclose(smd.raw[1, :, 0], donor[1])


def _set_window(path, *, row: int, window: tuple[int, int]) -> None:
    """Set one store molecule's ``analysis_window`` (as a curation edit would)."""
    from tether.io.schema import TABLE

    with h5py.File(path, "r+") as f:
        table = f["molecules"][TABLE]
        rec = table[row]
        rec["analysis_window"] = list(window)
        table[row] = rec


def test_hand_off_exports_each_molecules_analysis_window(tmp_path):
    """The SMD ``pre_list``/``post_list`` carry the store windows, not the full length.

    Without this, tMAVEN fits frames the user excluded (for example after the bleach
    step), #736 IDZ-F3.
    """
    donor = _step_trace(4, 30)
    proj, keys = _build_store(tmp_path / "p.tether", donor, donor * 0.5)
    windows = [(2, 30), (3, 25), (5, 20), (10, 28)]  # a different window per molecule
    for row, window in enumerate(windows):
        _set_window(proj.path, row=row, window=window)

    out = tmp_path / "all.hdf5"
    hand_off_to_tmaven(proj, out_path=out)
    smd = read_smd(out)
    np.testing.assert_array_equal(smd.pre_list, [w[0] for w in windows])
    np.testing.assert_array_equal(smd.post_list, [w[1] for w in windows])

    # A reordered subset carries the windows of the requested molecules, in order.
    sub = tmp_path / "sub.hdf5"
    hand_off_to_tmaven(proj, [keys[3], keys[1]], out_path=sub)
    smd = read_smd(sub)
    np.testing.assert_array_equal(smd.pre_list, [10, 3])
    np.testing.assert_array_equal(smd.post_list, [28, 25])


def test_hand_off_exports_the_coordinates_of_the_requested_rows(tmp_path):
    """The superset coordinates are the store rows of the requested keys, per channel.

    Donor and acceptor get different coordinates, so a channel swap is visible, and
    the subset is reordered, so rows taken in store order are visible (#736 IDZ-F4).
    """
    donor = _step_trace(5, 20)
    donor_xy = _distinct_coords(5)
    acceptor_xy = donor_xy + np.array([256.0, 0.5])
    proj, keys = _build_store(
        tmp_path / "p.tether", donor, donor * 0.5, coords=donor_xy, acceptor_coords=acceptor_xy
    )
    store = read_molecules(proj.path)
    store_donor_xy = np.asarray(store["donor_xy"], dtype="float64")
    store_acceptor_xy = np.asarray(store["acceptor_xy"], dtype="float64")
    # The store keeps the two channels apart; otherwise the checks below prove nothing.
    assert not np.array_equal(store_donor_xy, store_acceptor_xy)

    out = tmp_path / "all.hdf5"
    hand_off_to_tmaven(proj, out_path=out)
    smd = read_smd(out)
    np.testing.assert_array_equal(smd.donor_xy, store_donor_xy)
    np.testing.assert_array_equal(smd.acceptor_xy, store_acceptor_xy)

    sub = tmp_path / "sub.hdf5"
    hand_off_to_tmaven(proj, [keys[3], keys[1]], out_path=sub)
    smd = read_smd(sub)
    np.testing.assert_array_equal(smd.donor_xy, store_donor_xy[[3, 1]])
    np.testing.assert_array_equal(smd.acceptor_xy, store_acceptor_xy[[3, 1]])


def test_hand_off_overwrite_false_keeps_the_existing_export(tmp_path):
    """``overwrite=False`` refuses to replace an earlier export (#736 IDZ-F15)."""
    donor = _step_trace(3, 20)
    proj, keys = _build_store(tmp_path / "p.tether", donor, donor * 0.5)
    out = tmp_path / "handoff.hdf5"
    hand_off_to_tmaven(proj, out_path=out)

    with pytest.raises(FileExistsError, match="already exists"):
        hand_off_to_tmaven(proj, [keys[0]], out_path=out, overwrite=False)
    smd = read_smd(out)
    assert smd.molecule_keys == keys  # the first export, all three molecules
    np.testing.assert_allclose(smd.raw[:, :, 0], donor)


def test_hand_off_empty_store_raises(tmp_path):
    p = tmp_path / "empty.tether"
    create_project(p, overwrite=True)
    with pytest.raises(ValueError, match="no extracted molecules"):
        hand_off_to_tmaven(Project.open(p), out_path=tmp_path / "o.hdf5")


def test_hand_off_unknown_quantity_raises(tmp_path):
    proj, _ = _build_store(tmp_path / "p.tether", _step_trace(2, 10), _step_trace(2, 10))
    with pytest.raises(ValueError, match="intensity_quantity"):
        hand_off_to_tmaven(proj, out_path=tmp_path / "o.hdf5", intensity_quantity="bogus")


@pytest.mark.parametrize("alias_kind", ["source", "hardlink"])
def test_hand_off_rejects_source_project_and_file_aliases(tmp_path, alias_kind):
    proj, _ = _build_store(
        tmp_path / "p.tether",
        _step_trace(2, 10),
        _step_trace(2, 10),
    )
    out = proj.path
    if alias_kind == "hardlink":
        out = tmp_path / "project-alias.hdf5"
        os.link(proj.path, out)

    with pytest.raises(ValueError, match="source .tether project"):
        hand_off_to_tmaven(proj, out_path=out)

    with h5py.File(proj.path, "r") as h5:
        assert "dataset" not in h5


def _symlink_or_skip(target: Path, link: Path) -> None:
    try:
        os.symlink(target, link)
    except (OSError, NotImplementedError) as exc:  # Windows without the privilege
        pytest.skip(f"cannot create a symbolic link here: {exc}")


def _placing_read(monkeypatch, place) -> None:
    """Run ``place()`` when the hand-off reads the project: after its checks, before its write."""
    import tether.project.handoff as core

    real = core.read_molecules

    def read_then_place(path):
        result = real(path)
        place()
        return result

    monkeypatch.setattr(core, "read_molecules", read_then_place)


def test_hand_off_never_modifies_a_project_placed_at_the_output_during_the_run(
    tmp_path, monkeypatch
):
    """#1774: a project created at the output name after the check keeps its bytes."""
    proj, _ = _build_store(tmp_path / "p.tether", _step_trace(2, 10), _step_trace(2, 10))
    out = tmp_path / "out.hdf5"
    _placing_read(monkeypatch, lambda: create_project(out))

    with pytest.raises(FileExistsError, match=re.escape(str(out))):
        hand_off_to_tmaven(proj, out_path=out)
    with h5py.File(out, "r") as h5:
        assert "dataset" not in h5  # the placed project was left as it was
    assert not [p for p in tmp_path.iterdir() if p.name.startswith(".out.hdf5")]


def test_hand_off_never_modifies_a_project_put_over_an_earlier_export(tmp_path, monkeypatch):
    """#1774: replacing an earlier SMD with a project during the run is refused."""
    proj, _ = _build_store(tmp_path / "p.tether", _step_trace(2, 10), _step_trace(2, 10))
    out = tmp_path / "out.hdf5"
    hand_off_to_tmaven(proj, out_path=out)
    other = create_project(tmp_path / "other.tether")
    _placing_read(monkeypatch, lambda: os.replace(other, out))

    with pytest.raises(FileExistsError, match="changed while"):
        hand_off_to_tmaven(proj, out_path=out)
    with h5py.File(out, "r") as h5:
        assert "dataset" not in h5


def test_hand_off_never_follows_the_source_linked_at_the_output_during_the_run(
    tmp_path, monkeypatch
):
    """#1774: a symbolic link to the source placed during the run is not written through."""
    proj, _ = _build_store(tmp_path / "p.tether", _step_trace(2, 10), _step_trace(2, 10))
    out = tmp_path / "out.hdf5"
    _symlink_or_skip(tmp_path / "missing", tmp_path / "probe")  # skip early where links fail
    _placing_read(monkeypatch, lambda: os.symlink(proj.path, out))

    with pytest.raises(FileExistsError, match="appeared while"):
        hand_off_to_tmaven(proj, out_path=out)
    assert out.is_symlink()
    with h5py.File(proj.path, "r") as h5:
        assert "dataset" not in h5


def test_hand_off_refuses_a_symbolic_link_at_the_output(tmp_path):
    """#1774: a link at the output name is refused, and the file it names is not written."""
    proj, keys = _build_store(tmp_path / "p.tether", _step_trace(2, 10), _step_trace(2, 10))
    target = tmp_path / "target.hdf5"
    hand_off_to_tmaven(proj, [keys[0]], out_path=target)
    held = target.read_bytes()
    out = tmp_path / "link.hdf5"
    _symlink_or_skip(target, out)

    with pytest.raises(ValueError, match="symbolic link"):
        hand_off_to_tmaven(proj, out_path=out)
    assert target.read_bytes() == held


def test_hand_off_refuses_a_project_at_the_output_even_with_overwrite(tmp_path):
    """#1774: the core refuses a ``.tether`` output itself, for every caller."""
    proj, _ = _build_store(tmp_path / "p.tether", _step_trace(2, 10), _step_trace(2, 10))
    other = create_project(tmp_path / "other.hdf5")
    held = other.read_bytes()

    with pytest.raises(ValueError, match="is a .tether project"):
        hand_off_to_tmaven(proj, out_path=other, overwrite=True)
    assert other.read_bytes() == held


def _no_hard_links(monkeypatch) -> None:
    import tether.project.handoff as core

    def refuse(*_args, **_kwargs):
        raise PermissionError("no hard links on this file system")

    monkeypatch.setattr(core.os, "link", refuse)


def test_hand_off_without_hard_links_creates_the_output_exclusively(tmp_path, monkeypatch):
    proj, keys = _build_store(tmp_path / "p.tether", _step_trace(2, 10), _step_trace(2, 10))
    out = tmp_path / "out.hdf5"
    _no_hard_links(monkeypatch)

    hand_off_to_tmaven(proj, out_path=out)
    assert read_smd(out).molecule_keys == keys
    assert sorted(p.name for p in tmp_path.iterdir()) == ["out.hdf5", "p.tether"]


@pytest.mark.parametrize("copy_fails", [True, False])
def test_hand_off_without_hard_links_leaves_a_file_put_at_the_output_during_the_copy(
    tmp_path, monkeypatch, copy_fails
):
    """#1774: the fallback removes, or reports as written, only the file it created.

    Windows refuses to replace a file another handle holds open, so there the file is
    never put at the output during the copy, and the fallback's own file is removed or
    kept; elsewhere the replacement happens and must be left as it is.
    """
    import tether.project.handoff as core

    proj, keys = _build_store(tmp_path / "p.tether", _step_trace(2, 10), _step_trace(2, 10))
    out = tmp_path / "out.hdf5"
    other = create_project(tmp_path / "other.tether")
    held = other.read_bytes()
    _no_hard_links(monkeypatch)
    real_copy = core.shutil.copyfileobj
    replaced: list[bool] = []

    def copy_then_replace(src, dst, *args, **kwargs):
        real_copy(src, dst, *args, **kwargs)
        try:
            os.replace(other, out)
            replaced.append(True)
        except PermissionError:
            assert os.name == "nt"
            replaced.append(False)
        if copy_fails:
            raise OSError("disk full")

    monkeypatch.setattr(core.shutil, "copyfileobj", copy_then_replace)

    if replaced_expected := os.name != "nt":
        with pytest.raises(OSError, match="disk full" if copy_fails else "changed while"):
            hand_off_to_tmaven(proj, out_path=out)
        assert out.read_bytes() == held  # the other writer's file, left as it was
    elif copy_fails:
        with pytest.raises(OSError, match="disk full"):
            hand_off_to_tmaven(proj, out_path=out)
        assert out.stat().st_size == 0  # the fallback's own file, emptied
    else:
        hand_off_to_tmaven(proj, out_path=out)
        assert read_smd(out).molecule_keys == keys
    assert replaced == [replaced_expected]
    if not replaced_expected:
        assert other.read_bytes() == held


def test_hand_off_without_hard_links_never_unlinks_the_output_on_a_failed_copy(
    tmp_path, monkeypatch
):
    """#1774: a failed fallback copy empties its own file and removes no name.

    A name checked and then unlinked can hold another writer's file by the unlink, so the
    cleanup goes through the created file's own handle instead.
    """
    import tether.project.handoff as core

    proj, _ = _build_store(tmp_path / "p.tether", _step_trace(2, 10), _step_trace(2, 10))
    out = tmp_path / "out.hdf5"
    _no_hard_links(monkeypatch)
    real_copy = core.shutil.copyfileobj
    real_unlink = os.unlink
    unlinked: list[Path] = []

    def copy_then_fail(src, dst, *args, **kwargs):
        real_copy(src, dst, *args, **kwargs)
        raise OSError("disk full")

    def recording_unlink(path, *args, **kwargs):
        unlinked.append(Path(path))
        return real_unlink(path, *args, **kwargs)

    monkeypatch.setattr(core.shutil, "copyfileobj", copy_then_fail)
    monkeypatch.setattr(os, "unlink", recording_unlink)

    with pytest.raises(OSError, match="was emptied, and no other file was removed"):
        hand_off_to_tmaven(proj, out_path=out)
    assert out not in unlinked
    assert out.stat().st_size == 0


def test_hand_off_over_an_earlier_export_keeps_its_other_groups(tmp_path):
    """Replacing the ``dataset`` group of an SMD keeps the rest of the file."""
    proj, keys = _build_store(tmp_path / "p.tether", _step_trace(3, 10), _step_trace(3, 10))
    out = tmp_path / "out.hdf5"
    hand_off_to_tmaven(proj, [keys[0]], out_path=out)
    with h5py.File(out, "a") as h5:
        h5.create_group("notes").attrs["by"] = "tMAVEN"

    hand_off_to_tmaven(proj, out_path=out)
    assert read_smd(out).molecule_keys == keys
    with h5py.File(out, "r") as h5:
        assert h5["notes"].attrs["by"] == "tMAVEN"
    assert sorted(p.name for p in tmp_path.iterdir()) == ["out.hdf5", "p.tether"]


@pytest.fixture
def _umask_022():
    """Run under umask ``022``, the umask that turned a replaced ``0660`` export ``0644``."""
    old = os.umask(0o022)
    try:
        yield
    finally:
        os.umask(old)


def test_hand_off_over_an_earlier_export_keeps_its_permissions(tmp_path, _umask_022):
    """#1803: the replacement takes the replaced file's permission bits, not the umask's."""
    proj, keys = _build_store(tmp_path / "p.tether", _step_trace(3, 10), _step_trace(3, 10))
    out = tmp_path / "out.hdf5"
    hand_off_to_tmaven(proj, [keys[0]], out_path=out)
    os.chmod(out, 0o660)
    mode = stat.S_IMODE(os.stat(out).st_mode)  # Windows reports its read-only flag only

    hand_off_to_tmaven(proj, out_path=out)
    assert read_smd(out).molecule_keys == keys
    assert stat.S_IMODE(os.stat(out).st_mode) == mode
    if os.name != "nt":
        assert mode == 0o660


def test_hand_off_to_a_new_file_takes_the_umask(tmp_path, _umask_022):
    """#1803: a new SMD is created as before, under the process umask."""
    proj, _ = _build_store(tmp_path / "p.tether", _step_trace(2, 10), _step_trace(2, 10))
    out = tmp_path / "out.hdf5"
    hand_off_to_tmaven(proj, out_path=out)
    expected = 0o666 if os.name == "nt" else 0o644
    assert stat.S_IMODE(os.stat(out).st_mode) == expected


def test_hand_off_refuses_a_replacement_that_cannot_keep_the_permissions(
    tmp_path, monkeypatch, _umask_022
):
    """#1803: where the copy cannot take the bits, the earlier export is left as it was.

    Windows keeps only a read-only flag, which the hand-off leaves alone, so there the
    replacement goes ahead as before.
    """
    import tether.project.handoff as core

    proj, keys = _build_store(tmp_path / "p.tether", _step_trace(3, 10), _step_trace(3, 10))
    out = tmp_path / "out.hdf5"
    hand_off_to_tmaven(proj, [keys[0]], out_path=out)
    os.chmod(out, 0o660)
    before = out.read_bytes()

    def refuse(*args, **kwargs):
        raise PermissionError("operation not permitted")

    monkeypatch.setattr(core.os, "chmod", refuse)
    if os.name == "nt":
        hand_off_to_tmaven(proj, out_path=out)
        assert read_smd(out).molecule_keys == keys
    else:
        with pytest.raises(OSError, match="could not keep its permissions.*left as it was"):
            hand_off_to_tmaven(proj, out_path=out)
        assert out.read_bytes() == before
        assert stat.S_IMODE(os.stat(out).st_mode) == 0o660
    assert sorted(p.name for p in tmp_path.iterdir()) == ["out.hdf5", "p.tether"]


def _beside_long_names(tmp_path: Path) -> Path:
    """``tmp_path``, spelled so that Windows takes a path over 260 characters there.

    The extended-length prefix lifts Windows' whole-path limit whatever the registry
    says; the 255-unit limit of one component, the one under test, still holds.
    """
    if os.name == "nt":
        return Path("\\\\?\\" + str(tmp_path.resolve()))
    return tmp_path


def test_hand_off_to_a_250_byte_name(tmp_path):
    """#1804: an output name near the component limit hands off, as before #1774."""
    proj, keys = _build_store(tmp_path / "p.tether", _step_trace(3, 10), _step_trace(3, 10))
    name = "a" * 245 + ".hdf5"
    assert len(name.encode()) == 250
    out = _beside_long_names(tmp_path) / name

    hand_off_to_tmaven(proj, [keys[0]], out_path=out)  # a new file
    assert read_smd(out).molecule_keys == [keys[0]]
    hand_off_to_tmaven(proj, out_path=out)  # over the earlier export
    assert read_smd(out).molecule_keys == keys
    assert sorted(p.name for p in tmp_path.iterdir()) == sorted([name, "p.tether"])


@pytest.mark.parametrize(
    "name",
    ["a" * 250, "a" * 245 + ".hdf5", "\U0001d6fc" * 61 + ".hdf5", "x.hdf5"],
    ids=["ascii-250", "ascii-hdf5-250", "four-byte-249", "short"],
)
def test_hand_off_temporary_folder_name_is_bounded(tmp_path, name):
    """#1804: the temporary folder's name has a bound of its own, under 255 bytes."""
    from tether.project.handoff import _write_beside

    out = _beside_long_names(tmp_path) / name
    seen = []

    def write(written: Path) -> None:
        seen.append(written.parent.name)
        written.write_bytes(b"smd")

    _write_beside(out, None, write)
    (folder,) = seen
    assert len(folder.encode("utf-8")) <= 142
    assert len(folder.encode("utf-16-le")) // 2 <= 78
    assert folder.startswith("." + name[:32] + ".") and folder.endswith(".tmp")
    assert out.read_bytes() == b"smd"
    assert [p.name for p in tmp_path.iterdir()] == [name]


# --------------------------------------------------------------------------- #
# return leg — matching
# --------------------------------------------------------------------------- #
def test_return_leg_matches_reordered(tmp_path):
    donor, acceptor = _step_trace(4, 30), _step_trace(4, 30) * 0.5
    proj, _keys = _build_store(tmp_path / "p.tether", donor, acceptor)
    # a returning SMD in a scrambled order (coords/ids intentionally absent as a hint)
    perm = [2, 0, 3, 1]
    raw = np.stack([donor[perm], acceptor[perm]], axis=-1)
    ret = tmp_path / "ret.hdf5"
    write_smd(ret, raw, overwrite=True)

    report = read_return_leg(proj, ret)
    assert report.all_matched and report.n_matched == 4
    # returning row i resolves to the correct store row (== perm[i]) purely by intensity
    for tr in report.matched:
        assert tr.store_row == perm[tr.returned_index]


def test_return_leg_subset_and_unmatched(tmp_path):
    donor, acceptor = _step_trace(4, 30), _step_trace(4, 30) * 0.5
    proj, _keys = _build_store(tmp_path / "p.tether", donor, acceptor)
    # returning: two real store traces + one foreign trace that is in no store row
    foreign = np.full((1, 30), 111.0)
    raw = np.stack(
        [np.concatenate([donor[[1, 3]], foreign]), np.concatenate([acceptor[[1, 3]], foreign])],
        axis=-1,
    )
    ret = tmp_path / "ret.hdf5"
    write_smd(ret, raw, overwrite=True)

    report = read_return_leg(proj, ret)
    assert report.n_matched == 2
    assert report.unmatched_returned == [2]  # the foreign row, reported not guessed
    assert {tr.store_row for tr in report.matched} == {1, 3}


# --------------------------------------------------------------------------- #
# return leg — reconcile diff
# --------------------------------------------------------------------------- #
def _returning_smd(path, donor, acceptor, *, classes=None, pre=None, post=None, ids=None):
    raw = np.stack([np.asarray(donor), np.asarray(acceptor)], axis=-1)
    write_smd(
        path, raw, classes=classes, pre_list=pre, post_list=post, molecule_ids=ids, overwrite=True
    )
    return path


def test_reconcile_surfaces_window_edit(tmp_path):
    donor, acceptor = _step_trace(3, 40), _step_trace(3, 40) * 0.5
    proj, _keys = _build_store(tmp_path / "p.tether", donor, acceptor)
    n_frames = 40
    pre = np.zeros(3, dtype="int64")
    post = np.full(3, n_frames, dtype="int64")
    post[1] = 25  # edited a leading-frame trim on molecule 1 only
    ret = _returning_smd(tmp_path / "ret.hdf5", donor, acceptor, pre=pre, post=post)

    report = read_return_leg(proj, ret)
    changed = report.window_changes
    assert len(changed) == 1
    tr = changed[0]
    assert tr.store_row == 1
    assert tr.window_change == WindowChange(old=(0, n_frames), new=(0, 25))
    # the untouched traces carry no window change
    assert all(t.window_change is None for t in report.matched if t.store_row != 1)


def test_reconcile_degenerate_returning_window_no_change(tmp_path):
    """A degenerate returned window (post <= pre) normalizes to the store window — no diff."""
    donor, acceptor = _step_trace(3, 40), _step_trace(3, 40) * 0.5
    proj, _keys = _build_store(tmp_path / "p.tether", donor, acceptor)
    pre = np.zeros(3, dtype="int64")
    post = np.full(3, 40, dtype="int64")
    post[1] = 0  # degenerate window on molecule 1
    ret = _returning_smd(tmp_path / "ret.hdf5", donor, acceptor, pre=pre, post=post)

    report = read_return_leg(proj, ret)
    assert report.window_changes == []  # no spurious change from the degenerate window


def test_reconcile_class_zero_to_uncategorized(tmp_path):
    donor, acceptor = _step_trace(2, 20), _step_trace(2, 20) * 0.5
    proj, keys = _build_store(tmp_path / "p.tether", donor, acceptor)
    # give store molecule 0 a listed category so a returning class 0 is a real
    # clear-to-uncategorized (the hand-off would have written it as class 1)
    _seed_categories(proj.path, ["good"])
    _set_category(proj.path, row=0, value="good")
    ret = _returning_smd(tmp_path / "ret.hdf5", donor, acceptor, classes=np.zeros(2, dtype="int64"))

    report = read_return_leg(proj, ret)
    by_row = {t.store_row: t for t in report.matched}
    assert by_row[0].class_change == ClassChange(0, "good", proposed_category="", applicable=True)
    assert by_row[1].class_change is None  # already uncategorized -> no change


def test_reconcile_unmapped_class_is_deferred(tmp_path):
    """A class the condition's lookup does not hold is surfaced, never guessed."""
    donor, acceptor = _step_trace(2, 20), _step_trace(2, 20) * 0.5
    proj, _keys = _build_store(tmp_path / "p.tether", donor, acceptor)
    _seed_categories(proj.path, ["static"])  # only class 1 is mapped
    ret = _returning_smd(tmp_path / "ret.hdf5", donor, acceptor, classes=np.array([2, 0]))

    report = read_return_leg(proj, ret)
    by_row = {t.store_row: t for t in report.matched}
    cc = by_row[0].class_change
    assert cc is not None and cc.returned_class == 2
    assert cc.applicable is False and cc.proposed_category is None


def test_reconcile_nonzero_class_resolves_through_the_lookup(tmp_path):
    donor, acceptor = _step_trace(3, 20), _step_trace(3, 20) * 0.5
    proj, _keys = _build_store(tmp_path / "p.tether", donor, acceptor)
    _seed_categories(proj.path, ["static", "dynamic"])
    _set_category(proj.path, row=2, value="static")
    ret = _returning_smd(tmp_path / "ret.hdf5", donor, acceptor, classes=np.array([2, 1, 1]))

    report = read_return_leg(proj, ret)
    by_row = {t.store_row: t for t in report.matched}
    assert by_row[0].class_change == ClassChange(
        2, "", proposed_category="dynamic", applicable=True
    )
    assert by_row[1].class_change == ClassChange(1, "", proposed_category="static", applicable=True)
    assert by_row[2].class_change is None  # class 1 is already its category


def test_reconcile_class_zero_leaves_an_unlisted_category_alone(tmp_path):
    """A category the lookup cannot express went out as class 0; a 0 back is no edit."""
    donor, acceptor = _step_trace(2, 20), _step_trace(2, 20) * 0.5
    proj, _keys = _build_store(tmp_path / "p.tether", donor, acceptor)
    _seed_categories(proj.path, ["static"])
    _set_category(proj.path, row=0, value="removed-from-list")
    ret = _returning_smd(tmp_path / "ret.hdf5", donor, acceptor, classes=np.zeros(2, "int64"))

    report = read_return_leg(proj, ret)
    assert report.class_changes == []


def test_hand_off_writes_each_category_as_its_lookup_class(tmp_path):
    donor, acceptor = _step_trace(4, 20), _step_trace(4, 20) * 0.5
    proj, keys = _build_store(tmp_path / "p.tether", donor, acceptor)
    _seed_categories(proj.path, ["static", "dynamic"])
    _set_category(proj.path, row=0, value="dynamic")
    _set_category(proj.path, row=1, value="static")
    _set_category(proj.path, row=3, value="not-in-the-list")

    manifest = hand_off_to_tmaven(proj, out_path=tmp_path / "out.hdf5")
    smd = read_smd(tmp_path / "out.hdf5")
    np.testing.assert_array_equal(smd.classes, [2, 1, 0, 0])
    assert manifest.classes == [2, 1, 0, 0]
    assert manifest.unclassed == [keys[3]]


def test_untouched_round_trip_carries_no_class_diff(tmp_path):
    """Hand off categorized molecules and return the SMD unchanged: nothing to reconcile."""
    donor, acceptor = _step_trace(3, 20), _step_trace(3, 20) * 0.5
    proj, _keys = _build_store(tmp_path / "p.tether", donor, acceptor)
    _seed_categories(proj.path, ["static", "dynamic"])
    _set_category(proj.path, row=0, value="dynamic")
    _set_category(proj.path, row=1, value="static")
    out = tmp_path / "out.hdf5"
    hand_off_to_tmaven(proj, out_path=out)

    report = read_return_leg(proj, out)
    assert report.all_matched
    assert report.class_changes == []


def _seed_categories(path, names: list[str]) -> None:
    """Materialize the store's one condition and give it ``names`` as its list."""
    from tether.project.conditions import set_category_list, sync_conditions

    sync_conditions(path)
    set_category_list(path, _PARSED.condition_id, names)


def _set_category(path, *, row: int, value: str) -> None:
    from tether.io.schema import TABLE

    with h5py.File(path, "r+") as f:
        table = f["molecules"][TABLE]
        rec = table[row]
        rec["category"] = value
        table[row] = rec


# --------------------------------------------------------------------------- #
# return leg — apply (window / class)
# --------------------------------------------------------------------------- #
def test_apply_window_edit_updates_store_and_restales(tmp_path):
    donor, acceptor = _step_trace(3, 40), _step_trace(3, 40) * 0.5
    proj, keys = _build_store(tmp_path / "p.tether", donor, acceptor)
    # a prior in-app idealization over the ORIGINAL windows (fake sidecar)
    idealize_molecules(proj, model_name="prior", nstates=2, _runner=_fake_idealizer())
    assert stale_molecule_keys(proj, "prior") == []  # fresh: nothing stale

    pre = np.zeros(3, dtype="int64")
    post = np.full(3, 40, dtype="int64")
    post[1] = 25
    ret = _returning_smd(tmp_path / "ret.hdf5", donor, acceptor, pre=pre, post=post)

    applied = apply_reconcile(proj, ret, accept_windows=True)
    assert applied.windows_applied  # molecule 1's id
    # store window is now the edited one
    aw = read_molecules(proj.path)["analysis_window"][1]
    np.testing.assert_array_equal(aw, [0, 25])
    # the accepted window edit re-stales that molecule's prior idealization (§5.1)
    assert keys[1] in applied.stale_after
    assert keys[1] in stale_molecule_keys(proj, "prior")
    assert keys[0] not in stale_molecule_keys(proj, "prior")


def _has_features(path) -> bool:
    from tether.io.schema import TABLE

    with h5py.File(path, "r") as f:
        return "features" in f and TABLE in f["features"]


def _window_edit_return_leg(tmp_path, donor, acceptor, *, row: int = 1):
    """A returning SMD that trims molecule ``row``'s window to ``(0, 25)`` (40 frames)."""
    n = donor.shape[0]
    pre = np.zeros(n, dtype="int64")
    post = np.full(n, 40, dtype="int64")
    post[row] = 25
    return _returning_smd(tmp_path / "ret.hdf5", donor, acceptor, pre=pre, post=post)


def test_apply_window_edit_invalidates_the_feature_cache(tmp_path):
    """An accepted window edit makes the cached features stale (#1112).

    ``/features/table`` was sliced to the old window; the merge-back deletes it so the
    ranker reads "run compute_features first" instead of features from old frames.
    """
    from tether.project.features import compute_features, feature_matrix

    donor, acceptor = _step_trace(3, 40), _step_trace(3, 40) * 0.5
    proj, _keys = _build_store(tmp_path / "p.tether", donor, acceptor)
    compute_features(proj)
    assert _has_features(proj.path)

    ret = _window_edit_return_leg(tmp_path, donor, acceptor)
    assert apply_reconcile(proj, ret, accept_windows=True).windows_applied

    assert not _has_features(proj.path)
    with pytest.raises(KeyError, match="compute_features"):
        feature_matrix(proj)
    assert compute_features(proj).n_molecules == 3  # recompute works on the new window


def test_apply_reconcile_keeps_the_cache_when_no_featured_window_changes(tmp_path):
    from tether.project.features import compute_features

    donor, acceptor = _step_trace(3, 40), _step_trace(3, 40) * 0.5
    proj, keys = _build_store(tmp_path / "p.tether", donor, acceptor)
    compute_features(proj, molecule_keys=[keys[0]])  # molecule 1 has no feature row
    ret = _window_edit_return_leg(tmp_path, donor, acceptor, row=1)

    apply_reconcile(proj, ret, accept_windows=False)  # the edit is shown, not accepted
    assert _has_features(proj.path)
    assert apply_reconcile(proj, ret, accept_windows=True).windows_applied
    assert _has_features(proj.path)  # the edited molecule was never featured


def test_apply_reconcile_rechecks_ownership_after_the_window_guard(tmp_path, monkeypatch):
    """A lock stolen while the merge-back waits for ``WINDOW_WRITE_GUARD`` must not write.

    #1112 makes the store write wait for the in-process window guard; ownership is
    checked again once the guard is held, so a steal during that wait is refused.
    """
    from contextlib import contextmanager, suppress

    from tether.project import features as _features
    from tether.project import lock as _lock
    from tether.project.lock import LockedError, LockIdentity

    donor, acceptor = _step_trace(3, 40), _step_trace(3, 40) * 0.5
    proj, _keys = _build_store(tmp_path / "p.tether", donor, acceptor)
    ret = _window_edit_return_leg(tmp_path, donor, acceptor)
    real_guard = _features.WINDOW_WRITE_GUARD

    @contextmanager
    def _steal_while_waiting():
        foreign = _lock.acquire(
            proj.path, identity=LockIdentity(host="OTHER-HOST", user="other", pid=999), steal=True
        )
        assert _lock.release(proj.path, foreign)
        with real_guard:
            yield

    proj.acquire_lock()
    try:
        before = read_molecules(proj.path)["analysis_window"].copy()
        monkeypatch.setattr(_features, "WINDOW_WRITE_GUARD", _steal_while_waiting())
        with pytest.raises(LockedError):
            proj.apply_reconcile(ret, accept_windows=True, require_held_lock=True)
    finally:
        with suppress(Exception):
            proj.release_lock()

    np.testing.assert_array_equal(read_molecules(proj.path)["analysis_window"], before)


def test_apply_reconcile_refuses_a_steal_during_reconcile(tmp_path, monkeypatch):
    """A lock stolen while ``_reconcile`` runs must not reach the store (§5.4).

    The entry check cannot bound this write: ``_reconcile`` re-resolves the match and
    reads the returned model, and a foreign writer can steal ownership during that
    unbounded work. The steal is also *released* before the return leg persists, so an
    identity-only check at the point of write would still pass -- only the retained
    session's nonce reveals that the epoch changed.
    """
    from contextlib import suppress

    from tether.project import handoff as _handoff
    from tether.project import lock as _lock
    from tether.project.lock import LockedError, LockIdentity

    donor, acceptor = _step_trace(3, 40), _step_trace(3, 40) * 0.5
    proj, _keys = _build_store(tmp_path / "p.tether", donor, acceptor)
    pre = np.zeros(3, dtype="int64")
    post = np.full(3, 40, dtype="int64")
    post[1] = 25
    ret = _returning_smd(tmp_path / "ret.hdf5", donor, acceptor, pre=pre, post=post)

    # Every acquire is released in the matching `finally`: an abandoned lock leaks its
    # guard descriptor into the process-global `lock._ACTIVE_GUARD_FDS`, which outlives
    # this test's tmp_path and is walked by the after-fork child handler.
    proj.acquire_lock()
    try:
        before = read_molecules(proj.path)["analysis_window"].copy()
        real_reconcile = _handoff._reconcile

        def _steal_midway(*args, **kwargs):
            state = real_reconcile(*args, **kwargs)
            foreign = _lock.acquire(
                proj.path,
                identity=LockIdentity(host="OTHER-HOST", user="other", pid=999),
                steal=True,
            )
            assert _lock.release(proj.path, foreign)
            return state

        monkeypatch.setattr(_handoff, "_reconcile", _steal_midway)

        with pytest.raises(LockedError):
            proj.apply_reconcile(ret, accept_windows=True, require_held_lock=True)
    finally:
        # The steal replaced this session's epoch, so the retained handle no longer
        # owns the sidecar; release what is actually there rather than asserting.
        with suppress(Exception):
            proj.release_lock()

    # The canonical write never happened.
    np.testing.assert_array_equal(read_molecules(proj.path)["analysis_window"], before)

    # The boundary this fix draws (§5.4): the identity-only guard cannot see a
    # steal that was released again, so the default batch/CLI path still writes.
    # Only the retained-session nonce binding above refuses it -- which is exactly
    # why the GUI return leg opts in to `require_held_lock`.
    proj.acquire_lock()
    try:
        proj.apply_reconcile(ret, accept_windows=True)
    finally:
        proj.release_lock()
    np.testing.assert_array_equal(read_molecules(proj.path)["analysis_window"][1], [0, 25])


def test_apply_window_default_no_change(tmp_path):
    donor, acceptor = _step_trace(2, 30), _step_trace(2, 30) * 0.5
    proj, _keys = _build_store(tmp_path / "p.tether", donor, acceptor)
    post = np.full(2, 30, dtype="int64")
    post[0] = 15
    ret = _returning_smd(
        tmp_path / "ret.hdf5", donor, acceptor, pre=np.zeros(2, "int64"), post=post
    )

    applied = apply_reconcile(proj, ret)  # accept nothing by default
    assert applied.windows_applied == []
    np.testing.assert_array_equal(read_molecules(proj.path)["analysis_window"][0], [0, 30])


def test_apply_class_zero_clears_category(tmp_path):
    donor, acceptor = _step_trace(2, 20), _step_trace(2, 20) * 0.5
    proj, _keys = _build_store(tmp_path / "p.tether", donor, acceptor)
    _seed_categories(proj.path, ["good"])
    _set_category(proj.path, row=0, value="good")
    ret = _returning_smd(tmp_path / "ret.hdf5", donor, acceptor, classes=np.zeros(2, "int64"))

    applied = apply_reconcile(proj, ret, accept_classes=True)
    assert len(applied.classes_applied) == 1
    cats = [
        c.decode() if isinstance(c, bytes) else str(c)
        for c in read_molecules(proj.path)["category"]
    ]
    assert cats[0] == ""  # cleared to uncategorized


def test_apply_nonzero_class_is_deferred_not_written(tmp_path):
    donor, acceptor = _step_trace(2, 20), _step_trace(2, 20) * 0.5
    proj, _keys = _build_store(tmp_path / "p.tether", donor, acceptor)
    _set_category(proj.path, row=0, value="orig")
    ret = _returning_smd(tmp_path / "ret.hdf5", donor, acceptor, classes=np.array([2, 0]))

    applied = apply_reconcile(proj, ret, accept_classes=True)
    assert applied.classes_deferred  # molecule 0's id: class 2 is unmapped (no list)
    assert applied.classes_applied == []
    cats = [
        c.decode() if isinstance(c, bytes) else str(c)
        for c in read_molecules(proj.path)["category"]
    ]
    assert cats[0] == "orig"  # untouched: an unmapped class is never guessed


def test_apply_nonzero_class_writes_the_lookup_category(tmp_path):
    donor, acceptor = _step_trace(3, 20), _step_trace(3, 20) * 0.5
    proj, _keys = _build_store(tmp_path / "p.tether", donor, acceptor)
    _seed_categories(proj.path, ["static", "dynamic"])
    _set_category(proj.path, row=1, value="static")
    ret = _returning_smd(tmp_path / "ret.hdf5", donor, acceptor, classes=np.array([2, 2, 5]))
    ids = [
        m.decode() if isinstance(m, bytes) else str(m)
        for m in read_molecules(proj.path)["molecule_id"]
    ]

    applied = apply_reconcile(proj, ret, accept_classes=True)
    assert sorted(applied.classes_applied) == sorted(ids[:2])
    assert applied.classes_deferred == [ids[2]]  # class 5 is unmapped -> not written
    cats = [
        c.decode() if isinstance(c, bytes) else str(c)
        for c in read_molecules(proj.path)["category"]
    ]
    assert cats == ["dynamic", "dynamic", ""]
    # the lookup attribute and the written names are additive data: the freeze holds
    with h5py.File(proj.path, "r") as f:
        assert diff_manifest(build_manifest(), introspect(f)) == []


def _ids(path) -> list[str]:
    return [
        m.decode() if isinstance(m, bytes) else str(m) for m in read_molecules(path)["molecule_id"]
    ]


def _categories(path) -> list[str]:
    return [
        c.decode() if isinstance(c, bytes) else str(c) for c in read_molecules(path)["category"]
    ]


def test_apply_refuses_a_class_proposal_the_preview_did_not_show(tmp_path):
    """#1290: a list reordered between preview and apply must not write the new name."""
    from tether.project.conditions import set_category_list

    donor, acceptor = _step_trace(2, 20), _step_trace(2, 20) * 0.5
    proj, _keys = _build_store(tmp_path / "p.tether", donor, acceptor)
    _seed_categories(proj.path, ["A", "B"])
    ret = _returning_smd(tmp_path / "ret.hdf5", donor, acceptor, classes=np.array([1, 0]))
    ids = _ids(proj.path)

    report = read_return_leg(proj, ret)
    shown = {t.molecule_id: t.class_change for t in report.class_changes}
    assert shown[ids[0]].proposed_category == "A"

    set_category_list(proj.path, _PARSED.condition_id, ["B", "A"])
    # The Project facade forwards ``previewed`` to the module-level commit.
    applied = proj.apply_reconcile(ret, accept_classes=[ids[0]], previewed=report)
    assert applied.classes_applied == []
    assert applied.classes_stale == [ids[0]]
    assert _categories(proj.path)[0] == ""  # neither the shown "A" nor the stale "B"


def test_apply_refuses_a_class_the_preview_showed_as_unmapped(tmp_path):
    """#1290: ``accept_classes=True`` does not reach a class that became mapped after."""
    from tether.project.conditions import set_category_list

    donor, acceptor = _step_trace(2, 20), _step_trace(2, 20) * 0.5
    proj, _keys = _build_store(tmp_path / "p.tether", donor, acceptor)
    _seed_categories(proj.path, ["A"])
    ret = _returning_smd(tmp_path / "ret.hdf5", donor, acceptor, classes=np.array([2, 0]))
    ids = _ids(proj.path)

    report = read_return_leg(proj, ret)
    set_category_list(proj.path, _PARSED.condition_id, ["A", "B"])  # class 2 now maps to B
    applied = apply_reconcile(proj, ret, accept_classes=True, previewed=report)
    assert applied.classes_applied == []
    assert applied.classes_stale == [ids[0]]
    assert _categories(proj.path)[0] == ""


def test_apply_with_an_unchanged_lookup_writes_what_the_preview_showed(tmp_path):
    """#1290: passing the preview changes nothing while the lookup is unchanged."""
    donor, acceptor = _step_trace(3, 20), _step_trace(3, 20) * 0.5
    proj, _keys = _build_store(tmp_path / "p.tether", donor, acceptor)
    _seed_categories(proj.path, ["static", "dynamic"])
    ret = _returning_smd(tmp_path / "ret.hdf5", donor, acceptor, classes=np.array([2, 1, 0]))
    ids = _ids(proj.path)

    report = read_return_leg(proj, ret)
    applied = apply_reconcile(proj, ret, accept_classes=True, previewed=report)
    assert sorted(applied.classes_applied) == sorted(ids[:2])
    assert applied.classes_stale == []
    assert _categories(proj.path) == ["dynamic", "static", ""]


def _window_return_leg(tmp_path, donor, acceptor, post_1: int):
    post = np.full(donor.shape[0], donor.shape[1], dtype="int64")
    post[1] = post_1
    pre = np.zeros(donor.shape[0], dtype="int64")
    return _returning_smd(tmp_path / "ret.hdf5", donor, acceptor, pre=pre, post=post)


def test_apply_refuses_a_return_leg_rewritten_after_the_preview(tmp_path):
    """#1775: the values written are the values the preview showed, or nothing is."""
    donor, acceptor = _step_trace(3, 20), _step_trace(3, 20) * 0.5
    proj, _keys = _build_store(tmp_path / "p.tether", donor, acceptor)
    ids = _ids(proj.path)
    ret = _window_return_leg(tmp_path, donor, acceptor, 12)
    report = read_return_leg(proj, ret)
    assert report.window_changes[0].window_change.new == (0, 12)

    _window_return_leg(tmp_path, donor, acceptor, 7)  # tMAVEN saves the file again
    with pytest.raises(ReturnLegChanged, match=r"ret\.hdf5 changed after the preview"):
        apply_reconcile(proj, ret, accept_windows=[ids[1]], previewed=report)
    np.testing.assert_array_equal(read_molecules(proj.path)["analysis_window"][1], [0, 20])


def test_apply_refuses_a_named_change_the_rewritten_file_drops(tmp_path):
    """#1775: a named change that disappears is refused, never applied as ``written: 0``."""
    donor, acceptor = _step_trace(3, 20), _step_trace(3, 20) * 0.5
    proj, _keys = _build_store(tmp_path / "p.tether", donor, acceptor)
    ids = _ids(proj.path)
    ret = _window_return_leg(tmp_path, donor, acceptor, 12)
    report = read_return_leg(proj, ret)

    _window_return_leg(tmp_path, donor, acceptor, 20)  # the edit is gone from the file
    with pytest.raises(ReturnLegChanged, match="changed after the preview"):
        proj.apply_reconcile(ret, accept_windows=[ids[1]], previewed=report)
    np.testing.assert_array_equal(read_molecules(proj.path)["analysis_window"][1], [0, 20])


def test_apply_refuses_a_window_the_store_changed_after_the_preview(tmp_path):
    """#1775: an accepted window whose change now reads otherwise is refused by name."""
    donor, acceptor = _step_trace(3, 20), _step_trace(3, 20) * 0.5
    proj, _keys = _build_store(tmp_path / "p.tether", donor, acceptor)
    ids = _ids(proj.path)
    ret = _window_return_leg(tmp_path, donor, acceptor, 12)
    report = read_return_leg(proj, ret)

    _set_window(proj.path, row=1, window=(0, 12))  # the change is no longer a change
    _set_window(proj.path, row=2, window=(0, 9))  # and a change the preview did not show
    with pytest.raises(ReturnLegChanged, match="differs from the preview") as refused:
        apply_reconcile(proj, ret, accept_windows=True, previewed=report)
    assert ids[1] in str(refused.value) and ids[2] in str(refused.value)
    np.testing.assert_array_equal(read_molecules(proj.path)["analysis_window"][2], [0, 9])


def test_apply_refuses_a_model_rewritten_after_the_preview(tmp_path):
    """#1775: the model imported is the model the preview read, or none is."""
    donor, acceptor = _step_trace(3, 20), _step_trace(3, 20) * 0.5
    proj, _keys = _build_store(tmp_path / "p.tether", donor, acceptor)
    ret = _window_return_leg(tmp_path, donor, acceptor, 20)
    means = np.array([0.2, 0.8])
    model = _write_tmaven_model(
        tmp_path / "model.hdf5",
        idealized=_model_idealized(20, 3, means),
        means=means,
        model_type="vbFRET",
    )
    report = read_return_leg(proj, ret, model_path=model)

    other = np.array([0.1, 0.5, 0.9])
    _write_tmaven_model(
        model, idealized=_model_idealized(20, 3, other), means=other, model_type="vbFRET"
    )
    with pytest.raises(ReturnLegChanged, match=r"model\.hdf5 changed after the preview"):
        apply_reconcile(proj, ret, model_path=model, import_idealization=True, previewed=report)
    assert list_idealizations(proj) == []


def test_apply_with_unchanged_files_writes_what_the_preview_showed(tmp_path):
    """#1775: binding to the preview changes nothing while nothing changed."""
    donor, acceptor = _step_trace(3, 20), _step_trace(3, 20) * 0.5
    proj, _keys = _build_store(tmp_path / "p.tether", donor, acceptor)
    ids = _ids(proj.path)
    ret = _window_return_leg(tmp_path, donor, acceptor, 12)
    report = read_return_leg(proj, ret)

    applied = apply_reconcile(proj, ret, accept_windows=True, previewed=report)
    assert applied.windows_applied == [ids[1]]
    np.testing.assert_array_equal(read_molecules(proj.path)["analysis_window"][1], [0, 12])


# --------------------------------------------------------------------------- #
# return leg — non-destructive model import
# --------------------------------------------------------------------------- #
def test_import_model_writes_new_idealization(tmp_path):
    donor, acceptor = _step_trace(3, 30), _step_trace(3, 30) * 0.5
    proj, keys = _build_store(tmp_path / "p.tether", donor, acceptor)
    ret = _returning_smd(tmp_path / "ret.hdf5", donor, acceptor)
    means = np.array([0.3, 0.7])
    model = _write_tmaven_model(
        tmp_path / "model.hdf5",
        idealized=_model_idealized(30, 3, means),
        means=means,
        model_type="vb Consensus HMM",
    )

    applied = apply_reconcile(
        proj, ret, model_path=model, model_name="tmaven-import", import_idealization=True
    )
    assert applied.idealization_written == "tmaven-import"
    assert "tmaven-import" in list_idealizations(proj)
    stored = read_idealization(proj, "tmaven-import")
    assert stored.nstates == 2
    assert stored.nstates_selected_by == "imported"
    assert set(stored.molecule_keys) == set(keys)
    # return-leg provenance stamped on disk (§NFR-REPRO)
    with h5py.File(proj.path, "r") as f:
        g = f["idealization"]["tmaven-import"]
        assert g.attrs["source_model"] == "model.hdf5"
        assert int(g.attrs["reconcile_matched"]) == 3


def test_import_model_remaps_reordered_rows(tmp_path):
    donor, acceptor = _step_trace(3, 30), _step_trace(3, 30) * 0.5
    proj, keys = _build_store(tmp_path / "p.tether", donor, acceptor)
    perm = [2, 0, 1]
    raw = np.stack([donor[perm], acceptor[perm]], axis=-1)
    ret = tmp_path / "ret.hdf5"
    write_smd(ret, raw, overwrite=True)
    # a per-row-distinct idealized level so we can verify the remap by value
    means = np.array([0.10, 0.20, 0.30, 0.40])
    idealized = np.full((3, 30), np.nan)
    for i in range(3):
        idealized[i, :] = 0.10 * (i + 1)  # returning row i -> level 0.1*(i+1)
    model = _write_tmaven_model(
        tmp_path / "model.hdf5", idealized=idealized, means=means, model_type="vbFRET"
    )

    apply_reconcile(proj, ret, model_path=model, model_name="imp", import_idealization=True)
    stored = read_idealization(proj, "imp")
    key_to_level = dict(zip(stored.molecule_keys, stored.idealized[:, 0], strict=True))
    # store row perm[i] carries returning row i's level -> level 0.1*(i+1)
    for i, store_row in enumerate(perm):
        assert key_to_level[keys[store_row]] == pytest.approx(0.10 * (i + 1))
    # The per-row input hash is taken from each molecule's own store traces, so a fresh
    # import of a reordered return reads as fresh, not stale (#736 IDZ-F6).
    assert stale_molecule_keys(proj, "imp") == []


def test_import_model_non_destructive_refuses_clobber(tmp_path):
    donor, acceptor = _step_trace(2, 20), _step_trace(2, 20) * 0.5
    proj, _keys = _build_store(tmp_path / "p.tether", donor, acceptor)
    ret = _returning_smd(tmp_path / "ret.hdf5", donor, acceptor)
    means = np.array([0.5])
    model = _write_tmaven_model(
        tmp_path / "m.hdf5", idealized=_model_idealized(20, 2, means), means=means, model_type="vb"
    )
    apply_reconcile(proj, ret, model_path=model, model_name="dup", import_idealization=True)
    # The same model again is kept, never written twice (#1776)...
    again = apply_reconcile(proj, ret, model_path=model, model_name="dup", import_idealization=True)
    assert (again.idealization_written, again.idealization_kept) == (None, "dup")
    # ...and another model under the name is refused.
    other_means = np.array([0.4])
    other = _write_tmaven_model(
        tmp_path / "o.hdf5",
        idealized=_model_idealized(20, 2, other_means),
        means=other_means,
        model_type="vb",
    )
    with pytest.raises(FileExistsError, match="dup"):
        apply_reconcile(proj, ret, model_path=other, model_name="dup", import_idealization=True)
    # overwrite=True replaces it
    apply_reconcile(
        proj, ret, model_path=other, model_name="dup", import_idealization=True, overwrite=True
    )
    np.testing.assert_array_equal(read_idealization(proj, "dup").means, other_means)
    assert list_idealizations(proj) == ["dup"]


def test_import_model_over_a_drawn_one_marks_its_result_stale(tmp_path):
    """The import uses the one writer of a model, so it sets the mark of edge 25 (#2323)."""
    donor, acceptor = _step_trace(2, 20), _step_trace(2, 20) * 0.5
    proj, _keys = _build_store(tmp_path / "p.tether", donor, acceptor)
    ret = _returning_smd(tmp_path / "ret.hdf5", donor, acceptor)

    def import_model(means: list[float]) -> None:
        levels = np.array(means)
        model = _write_tmaven_model(
            tmp_path / "m.hdf5",
            idealized=_model_idealized(20, 2, levels),
            means=levels,
            model_type="vb",
        )
        apply_reconcile(
            proj, ret, model_path=model, model_name="imp", import_idealization=True, overwrite=True
        )

    import_model([0.5])
    drawn = read_drawn_fit(proj.path, "imp")
    jobs.record_inputs_in(
        proj.path, "result_snapshot", "res-1/v1", {("fit", drawn.instance): drawn.sha256}
    )
    import_model([0.4])  # the same identity: only the values differ
    assert jobs.read_stale_marks(proj.path) == []
    import_model([0.3, 0.7])
    (mark,) = jobs.read_stale_marks(proj.path)
    assert (mark.node, mark.instance, mark.edge) == ("result_snapshot", "res-1/v1", 25)


def test_import_model_drops_unmatched(tmp_path):
    donor, acceptor = _step_trace(3, 30), _step_trace(3, 30) * 0.5
    proj, keys = _build_store(tmp_path / "p.tether", donor, acceptor)
    # returning: 2 real store traces + 1 foreign -> only 2 import, foreign reported
    foreign = np.full((1, 30), 55.0)
    raw = np.stack(
        [np.concatenate([donor[[0, 2]], foreign]), np.concatenate([acceptor[[0, 2]], foreign])],
        axis=-1,
    )
    ret = tmp_path / "ret.hdf5"
    write_smd(ret, raw, overwrite=True)
    means = np.array([0.5])
    model = _write_tmaven_model(
        tmp_path / "m.hdf5", idealized=_model_idealized(30, 3, means), means=means, model_type="vb"
    )
    apply_reconcile(proj, ret, model_path=model, model_name="imp", import_idealization=True)
    stored = read_idealization(proj, "imp")
    assert set(stored.molecule_keys) == {keys[0], keys[2]}


def test_import_model_without_idealized_raises(tmp_path):
    donor, acceptor = _step_trace(2, 20), _step_trace(2, 20) * 0.5
    proj, _keys = _build_store(tmp_path / "p.tether", donor, acceptor)
    ret = _returning_smd(tmp_path / "ret.hdf5", donor, acceptor)
    bad = tmp_path / "bad.hdf5"
    with h5py.File(bad, "w") as f:
        g = f.create_group("model")
        g.create_dataset("mean", data=np.array([0.5]))  # no 'idealized'
    with pytest.raises(ValueError, match="idealized"):
        apply_reconcile(proj, ret, model_path=bad, model_name="x", import_idealization=True)


def test_import_model_empty_means_raises(tmp_path):
    donor, acceptor = _step_trace(2, 20), _step_trace(2, 20) * 0.5
    proj, _keys = _build_store(tmp_path / "p.tether", donor, acceptor)
    ret = _returning_smd(tmp_path / "ret.hdf5", donor, acceptor)
    bad = tmp_path / "nomeans.hdf5"
    with h5py.File(bad, "w") as f:
        g = f.create_group("model")
        g.create_dataset("mean", data=np.array([]))  # no state means
        g.create_dataset("idealized", data=np.full((2, 20), 0.5))
    with pytest.raises(ValueError, match="no state means"):
        apply_reconcile(proj, ret, model_path=bad, model_name="x", import_idealization=True)


def test_import_model_with_no_finite_mean_raises(tmp_path):
    """A per-trace model (NaN ensemble means) is refused, not imported as all-state-0."""
    donor, acceptor = _step_trace(2, 20), _step_trace(2, 20) * 0.5
    proj, _keys = _build_store(tmp_path / "p.tether", donor, acceptor)
    ret = _returning_smd(tmp_path / "ret.hdf5", donor, acceptor)
    bad = tmp_path / "pertrace.hdf5"
    with h5py.File(bad, "w") as f:
        g = f.create_group("model")
        g.create_dataset("mean", data=np.full(4, np.nan))
        g.create_dataset("idealized", data=np.full((2, 20), 0.5))
    with pytest.raises(ValueError, match="no finite state mean"):
        apply_reconcile(proj, ret, model_path=bad, model_name="x", import_idealization=True)


def test_import_model_from_another_session_raises(tmp_path):
    """A model with more rows than the returning SMD is refused, not attached by index.

    Such a model was fit on a different SMD; attaching its rows to the matched
    molecules by index would store a wrong idealization (#736 IDZ-F5).
    """
    donor, acceptor = _step_trace(3, 30), _step_trace(3, 30) * 0.5
    proj, _keys = _build_store(tmp_path / "p.tether", donor, acceptor)
    ret = _returning_smd(tmp_path / "ret.hdf5", donor, acceptor)  # 3 rows
    means = np.array([0.5])
    model = _write_tmaven_model(
        tmp_path / "m.hdf5",
        idealized=_model_idealized(30, 4, means),  # 4 rows: n + 1
        means=means,
        model_type="vb",
    )
    with pytest.raises(ValueError, match=r"model rows \(4\) do not match the returning SMD \(3\)"):
        apply_reconcile(proj, ret, model_path=model, model_name="imp", import_idealization=True)
    assert list_idealizations(proj) == []  # nothing was written


def test_import_model_with_no_matched_trace_raises(tmp_path):
    """A returning SMD with no trace from the store imports nothing (#736 IDZ-F5)."""
    donor, acceptor = _step_trace(2, 20), _step_trace(2, 20) * 0.5
    proj, _keys = _build_store(tmp_path / "p.tether", donor, acceptor)
    foreign = np.full((2, 20), 111.0) + np.arange(2)[:, None]  # in no store row
    ret = _returning_smd(tmp_path / "ret.hdf5", foreign, foreign * 0.5)
    means = np.array([0.5])
    model = _write_tmaven_model(
        tmp_path / "m.hdf5", idealized=_model_idealized(20, 2, means), means=means, model_type="vb"
    )
    with pytest.raises(ValueError, match="no returning trace matched the store"):
        apply_reconcile(proj, ret, model_path=model, model_name="imp", import_idealization=True)
    assert list_idealizations(proj) == []


def test_import_drops_traces_outside_ran(tmp_path):
    """A matched-but-not-fit trace (outside `ran`) is dropped + reported, not written NaN."""
    donor, acceptor = _step_trace(3, 30), _step_trace(3, 30) * 0.5
    proj, keys = _build_store(tmp_path / "p.tether", donor, acceptor)
    ret = _returning_smd(tmp_path / "ret.hdf5", donor, acceptor)
    means = np.array([0.5])
    idealized = _model_idealized(30, 3, means)
    idealized[1, :] = np.nan  # tMAVEN deselected molecule 1 before fitting
    model = _write_tmaven_model(
        tmp_path / "m.hdf5", idealized=idealized, means=means, model_type="vb", ran=[0, 2]
    )

    applied = apply_reconcile(
        proj, ret, model_path=model, model_name="imp", import_idealization=True
    )
    # molecule 1 dropped + reported, NOT written as an all-NaN idealization
    assert applied.import_unfit_dropped == [keys[1]]
    stored = read_idealization(proj, "imp")
    assert set(stored.molecule_keys) == {keys[0], keys[2]}
    assert keys[1] not in stored.molecule_keys
    with h5py.File(proj.path, "r") as f:
        g = f["idealization"]["imp"]
        assert int(g.attrs["reconcile_imported"]) == 2
        assert int(g.attrs["reconcile_unfit_dropped"]) == 1


def test_import_all_unfit_raises(tmp_path):
    donor, acceptor = _step_trace(2, 20), _step_trace(2, 20) * 0.5
    proj, _keys = _build_store(tmp_path / "p.tether", donor, acceptor)
    ret = _returning_smd(tmp_path / "ret.hdf5", donor, acceptor)
    means = np.array([0.5])
    idealized = np.full((2, 20), np.nan)  # nothing fit
    model = _write_tmaven_model(
        tmp_path / "m.hdf5", idealized=idealized, means=means, model_type="vb", ran=[]
    )
    with pytest.raises(ValueError, match="fit by the model"):
        apply_reconcile(proj, ret, model_path=model, model_name="imp", import_idealization=True)


def test_import_degenerate_returning_window_not_false_stale(tmp_path):
    """A degenerate returning window hashes over the same frames staleness uses (no false stale)."""
    donor, acceptor = _step_trace(3, 30), _step_trace(3, 30) * 0.5
    proj, keys = _build_store(tmp_path / "p.tether", donor, acceptor)
    pre = np.zeros(3, dtype="int64")
    post = np.full(3, 30, dtype="int64")
    post[1] = 0  # molecule 1: degenerate window (post <= pre)
    ret = _returning_smd(tmp_path / "ret.hdf5", donor, acceptor, pre=pre, post=post)
    means = np.array([0.5])
    model = _write_tmaven_model(
        tmp_path / "m.hdf5", idealized=_model_idealized(30, 3, means), means=means, model_type="vb"
    )
    # do NOT accept the degenerate window: store window stays full (0, 30)
    apply_reconcile(proj, ret, model_path=model, model_name="imp", import_idealization=True)
    # the imported model's hash for molecule 1 fell back to frame_range, matching the
    # store window recompute -> not falsely stale
    assert stale_molecule_keys(proj, "imp") == []
    assert keys  # sanity


def test_apply_classes_generator_spec_not_exhausted(tmp_path):
    """A single-use generator accept-spec is materialized once (deferred split intact)."""
    donor, acceptor = _step_trace(2, 20), _step_trace(2, 20) * 0.5
    proj, _keys = _build_store(tmp_path / "p.tether", donor, acceptor)
    ret = _returning_smd(tmp_path / "ret.hdf5", donor, acceptor, classes=np.array([2, 0]))
    mid0 = read_molecules(proj.path)["molecule_id"][0]
    mid0 = mid0.decode() if isinstance(mid0, bytes) else str(mid0)

    applied = apply_reconcile(proj, ret, accept_classes=(m for m in [mid0]))
    # molecule 0's class 2 is unmapped (no list); the generator must not be exhausted
    # before _deferred_class_ids reads it (finding: accept_classes consumed twice)
    assert applied.classes_deferred == [mid0]
    assert applied.classes_applied == []


# --------------------------------------------------------------------------- #
# shared /idealization writer guards
# --------------------------------------------------------------------------- #
def _writer_kwargs(**overrides):
    base = {
        "model_name": "m",
        "model_type": "vb",
        "nstates": 1,
        "dtype": "FRET",
        "means": np.array([0.5]),
        "variances": None,
        "tmatrix": None,
        "norm_tmatrix": None,
        "elbo": None,
        "idealized": np.full((1, 10), 0.5),
        "state_paths": np.zeros((1, 10), dtype="int64"),
        "molecule_keys": ["k0"],
        "molecule_ids": ["i0"],
        "input_hashes": ["h0"],
        "intensity_quantity": "corrected",
        "selected_by": "imported",
        "elbo_by_nstates": None,
        "app_version": "0",
        "created_utc": "2026-01-01T00:00:00+00:00",
        "overwrite": False,
    }
    base.update(overrides)
    return base


def test_writer_rejects_misaligned_rows(tmp_path):
    p = tmp_path / "p.tether"
    create_project(p, overwrite=True)
    with pytest.raises(ValueError, match="disagree with molecule_keys"):
        write_idealization_model(
            p,
            **_writer_kwargs(idealized=np.full((2, 10), 0.5)),  # 2 rows vs 1 key
        )


def test_writer_rejects_reserved_extra_attr(tmp_path):
    p = tmp_path / "p.tether"
    create_project(p, overwrite=True)
    with pytest.raises(ValueError, match="canonical model attrs"):
        write_idealization_model(p, **_writer_kwargs(extra_attrs={"nstates": 99}))


# --------------------------------------------------------------------------- #
# schema freeze
# --------------------------------------------------------------------------- #
def test_import_keeps_schema_additive(tmp_path):
    """An imported /idealization is additive data — schema-guard stays green."""
    donor, acceptor = _step_trace(2, 20), _step_trace(2, 20) * 0.5
    proj, _keys = _build_store(tmp_path / "p.tether", donor, acceptor)
    ret = _returning_smd(tmp_path / "ret.hdf5", donor, acceptor)
    means = np.array([0.5])
    model = _write_tmaven_model(
        tmp_path / "m.hdf5", idealized=_model_idealized(20, 2, means), means=means, model_type="vb"
    )
    apply_reconcile(proj, ret, model_path=model, model_name="imp", import_idealization=True)

    with h5py.File(proj.path, "r") as f:
        current = introspect(f)
    # the frozen skeleton is intact; the imported model subgroup is additive data only
    assert diff_manifest(build_manifest(), current) == []
