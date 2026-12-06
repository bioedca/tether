# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""The standalone-tMAVEN hand-off, as the application runs it (#1504, PRD §7.4).

The application's **Hand-off** menu sends molecules to the standalone tMAVEN window as an
SMD file, and reads back the file tMAVEN saves (the *return leg*). The three steps are
those of [`tether.project.handoff`][], and the application reaches them only here
(ADR-0100):

* [`hand_off`][] writes the outbound SMD
  ([`hand_off_to_tmaven`][tether.project.handoff.hand_off_to_tmaven]). It reads the project
  and never writes it.
* [`preview_return_leg`][] reads what a return leg would change
  ([`read_return_leg`][tether.project.handoff.read_return_leg]), and writes nothing.
* [`apply_return_leg`][] writes the changes a person accepted
  ([`apply_reconcile`][tether.project.handoff.apply_reconcile]).

Each step passes the same intensity quantity to the core, so the outbound SMD and the
intensity match of the return leg read the same ``/traces`` layer (§5.3).

Like [`tether.services.movie_import`][], these are plain functions and not registered
service commands: none has a command-line subcommand. The command-line route of the
hand-off and its return leg is #1704. The core is imported only when a function runs.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Iterable
    from os import PathLike

    from tether.project.core import Project
    from tether.project.handoff import AppliedReconcile, HandoffManifest, ReconcileReport

__all__ = ["apply_return_leg", "hand_off", "preview_return_leg"]


def hand_off(
    project: Project | str | PathLike[str],
    molecule_keys: list[str] | None,
    *,
    out_path: str | PathLike[str],
    intensity_quantity: str = "corrected",
) -> HandoffManifest:
    """Write the molecules ``molecule_keys`` of ``project`` to the SMD file ``out_path``.

    ``None`` hands off every molecule. This is
    [`hand_off_to_tmaven`][tether.project.handoff.hand_off_to_tmaven], with its errors; it
    replaces the ``dataset`` group of an SMD that already holds one.
    """
    from tether.project.handoff import hand_off_to_tmaven  # noqa: PLC0415

    return hand_off_to_tmaven(
        project,
        molecule_keys,
        out_path=out_path,
        intensity_quantity=intensity_quantity,
    )


def preview_return_leg(
    project: Project | str | PathLike[str],
    smd_path: str | PathLike[str],
    *,
    model_path: str | PathLike[str] | None = None,
    intensity_quantity: str = "corrected",
    model_name: str | None = None,
) -> ReconcileReport:
    """Read what the return leg ``smd_path`` would change in ``project`` (a read).

    This is [`read_return_leg`][tether.project.handoff.read_return_leg]: the intensity
    match, the window and class change of each matched trace, and the unmatched rows.
    """
    from tether.project.handoff import read_return_leg  # noqa: PLC0415

    return read_return_leg(
        project,
        smd_path,
        model_path=model_path,
        intensity_quantity=intensity_quantity,
        model_name=model_name,
    )


def apply_return_leg(
    project: Project | str | PathLike[str],
    smd_path: str | PathLike[str],
    *,
    model_path: str | PathLike[str] | None = None,
    intensity_quantity: str = "corrected",
    model_name: str | None = None,
    accept_windows: bool | Iterable[str] = False,
    accept_classes: bool | Iterable[str] = False,
    import_idealization: bool = False,
    overwrite: bool = False,
) -> AppliedReconcile:
    """Write the changes of the return leg ``smd_path`` that a person accepted.

    This is [`apply_reconcile`][tether.project.handoff.apply_reconcile], with its
    arguments and errors. Given a [`Project`][tether.project.core.Project] handle, the
    write goes through the handle with ``require_held_lock=True``: each write is bound to
    the exact lock the handle holds, so a lock taken over and released again while the
    match is resolved is still refused. The application passes the handle of its open
    project. Given a path, the core takes the writer lock for the write.
    """
    from tether.project.core import Project as _Project  # noqa: PLC0415
    from tether.project.handoff import apply_reconcile  # noqa: PLC0415

    kwargs = {
        "model_path": model_path,
        "intensity_quantity": intensity_quantity,
        "model_name": model_name,
        "accept_windows": accept_windows,
        "accept_classes": accept_classes,
        "import_idealization": import_idealization,
        "overwrite": overwrite,
    }
    if isinstance(project, _Project):
        return project.apply_reconcile(smd_path, require_held_lock=True, **kwargs)
    return apply_reconcile(project, smd_path, **kwargs)
