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

Two registered service commands run these functions from the command line and from a
recipe (the parity rule, #1704):

* ``tether hand-off`` ([`HandOffRequest`][], [`run_hand_off`][]) runs [`hand_off`][].
* ``tether return-leg`` ([`ReturnLegRequest`][], [`run_return_leg`][]) runs
  [`preview_return_leg`][], and with ``apply`` also [`apply_return_leg`][], through a
  [`Project`][tether.project.core.Project] handle that holds the writer lock, as the
  application's open project does.

The core is imported only when a function runs.
"""

from __future__ import annotations

import dataclasses
from pathlib import Path
from typing import TYPE_CHECKING, ClassVar

from tether.services.base import CommandFailed, Request, RequestRefused

if TYPE_CHECKING:
    from collections.abc import Iterable
    from os import PathLike

    from tether.project.core import Project
    from tether.project.handoff import AppliedReconcile, HandoffManifest, ReconcileReport

__all__ = [
    "ALL",
    "HandOffRequest",
    "HandOffResult",
    "PartialReturnLeg",
    "ReturnLegRequest",
    "ReturnLegResult",
    "apply_return_leg",
    "hand_off",
    "preview_return_leg",
    "run_hand_off",
    "run_return_leg",
]

#: The word that names every change of one kind in [`ReturnLegRequest.windows`][] and
#: [`ReturnLegRequest.classes`][]. A ``molecule_id`` is ``mol-`` and a hex string, so it is
#: never this word.
ALL = "all"


class PartialReturnLeg(CommandFailed):
    """An apply wrote its model, then could not write the window and class changes.

    [`apply_return_leg`][] raises it for the core's
    [`ReturnLegIncomplete`][tether.project.handoff.ReturnLegIncomplete], which it chains
    as ``__cause__``. ``applied`` is what the project holds from the apply: it names the
    model, and its window and class lists are empty. The same apply again keeps the
    model, since it is identical, and writes the rest (#1776).
    """

    def __init__(self, message: str, applied: AppliedReconcile) -> None:
        super().__init__(message)
        self.applied = applied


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
    replaces the ``dataset`` group of an SMD that already holds one. It refuses a
    ``.tether`` project or a symbolic link at ``out_path``, and an output that appears or
    changes while the SMD is written, which it leaves as it was (#1774).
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
    previewed: ReconcileReport | None = None,
) -> AppliedReconcile:
    """Write the changes of the return leg ``smd_path`` that a person accepted.

    This is [`apply_reconcile`][tether.project.handoff.apply_reconcile], with its
    arguments and errors, but one: when the window and class write after the model fails,
    [`PartialReturnLeg`][] is raised and names the model that stays in the project
    (#1776). Pass the report the person accepted from as ``previewed``:
    the write is then bound to it, and an SMD or model file rewritten since, or a
    window change that now reads otherwise, is refused with
    [`ReturnLegChanged`][tether.project.handoff.ReturnLegChanged] (#1775).

    Given a [`Project`][tether.project.core.Project] handle, the write goes through
    the handle with ``require_held_lock=True``: each write is bound to the exact lock
    the handle holds, so a lock taken over and released again while the
    match is resolved is still refused. The application passes the handle of its open
    project. Given a path, the core takes the writer lock for the write.
    """
    from tether.project.core import Project as _Project  # noqa: PLC0415
    from tether.project.handoff import ReturnLegIncomplete, apply_reconcile  # noqa: PLC0415

    kwargs = {
        "model_path": model_path,
        "intensity_quantity": intensity_quantity,
        "model_name": model_name,
        "accept_windows": accept_windows,
        "accept_classes": accept_classes,
        "import_idealization": import_idealization,
        "overwrite": overwrite,
        "previewed": previewed,
    }
    try:
        if isinstance(project, _Project):
            return project.apply_reconcile(smd_path, require_held_lock=True, **kwargs)
        return apply_reconcile(project, smd_path, **kwargs)
    except ReturnLegIncomplete as exc:
        raise PartialReturnLeg(str(exc), exc.applied) from exc


# --- the registered commands (#1704) ----------------------------------------------------


@dataclasses.dataclass(frozen=True, kw_only=True)
class HandOffRequest(Request):
    """Hand the molecules ``molecules`` of ``project`` to tMAVEN as the SMD file ``output``.

    ``molecules`` holds ``molecule_key`` values, in the order of the SMD rows; empty hands
    off every molecule, as the application's **Hand-off** menu does. An ``output`` that
    exists is refused unless ``overwrite`` is set, the answer to the application's replace
    prompt; [`hand_off`][] then replaces the SMD's ``dataset`` group. An ``output`` that is
    a ``.tether`` project is refused even with ``overwrite``, since the hand-off would
    write into it without its writer lock. The command reads the project and never
    writes it, so a recipe stores no job in it.
    """

    COMMAND: ClassVar[str] = "hand-off"
    VERSION: ClassVar[int] = 1
    PATH_FIELDS: ClassVar[tuple[str, ...]] = ("project", "output")

    project: str
    output: str
    molecules: tuple[str, ...] = ()
    overwrite: bool = False


@dataclasses.dataclass(frozen=True)
class HandOffResult:
    """The outcome of ``hand-off``: the project read and the manifest of the SMD written."""

    project: Path
    manifest: HandoffManifest


def run_hand_off(request: HandOffRequest) -> HandOffResult:
    """Write the SMD of ``request``; refuse a missing project or an output that exists.

    The project must open as a compatible ``.tether`` project, as the application opens
    it. The errors of [`hand_off`][] that come before its write (an unknown
    ``molecule_key``, a project with no molecules, the project itself or another
    ``.tether`` project as the output, a symbolic link as the output) are refusals, and so
    is an output that appears or changes while the SMD is written; another error of the
    file system is a failed command.
    """
    from tether.io.schema import assert_is_compatible_project  # noqa: PLC0415
    from tether.project.handoff import _is_project  # noqa: PLC0415, PLC2701

    project = Path(request.project)
    output = Path(request.output)
    if not project.is_file():
        raise RequestRefused(f"no project {request.project}")
    try:
        assert_is_compatible_project(project)
    except (OSError, ValueError) as exc:
        raise RequestRefused(f"cannot open {request.project}: {exc}") from exc
    if output.is_dir():
        raise RequestRefused(f"{request.output} is a folder; give the SMD file to write")
    if output.exists() and not request.overwrite:
        raise RequestRefused(
            f"{request.output} exists; pass overwrite to replace its dataset or name another file"
        )
    if output.exists() and _is_project(output):
        raise RequestRefused(f"{request.output} is a .tether project; name an SMD file to write")
    try:
        manifest = hand_off(project, list(request.molecules) or None, out_path=output)
    except (FileExistsError, KeyError, ValueError) as exc:
        raise RequestRefused(_reason(exc)) from exc
    except OSError as exc:
        raise CommandFailed(f"cannot write {request.output}: {exc}") from exc
    return HandOffResult(project=project, manifest=manifest)


@dataclasses.dataclass(frozen=True, kw_only=True)
class ReturnLegRequest(Request):
    """Read the return leg ``smd`` of ``project``, and with ``apply`` write what it names.

    Without ``apply`` the command only reads: it matches each returning trace to its
    molecule and reports each window and class change and the model of ``model``
    ([`preview_return_leg`][]). With ``apply`` it writes the changes that the person named
    ([`apply_return_leg`][]): the window change of each ``molecule_id`` in ``windows``, the
    class change of each in ``classes`` (the word [`ALL`][] names every change of its
    kind), and with ``idealization`` the model of ``model`` as the new idealization
    ``model_name`` (``None`` is ``tmaven-import``). A name the project already holds is
    refused, as the application refuses it, unless it holds this same model: that model
    is kept, so the request can be run again after a write that failed (#1776). A
    ``molecule_id`` that matches no returning trace is refused, since the application
    offers only the changes it shows. A matched one whose molecule already reads as the
    return leg has it writes nothing, so the same request can complete a partial write.
    """

    COMMAND: ClassVar[str] = "return-leg"
    VERSION: ClassVar[int] = 1
    PATH_FIELDS: ClassVar[tuple[str, ...]] = ("project", "smd", "model")
    PROJECT_FIELD: ClassVar[str | None] = "project"

    project: str
    smd: str
    model: str | None = None
    model_name: str | None = None
    apply: bool = False
    windows: tuple[str, ...] = ()
    classes: tuple[str, ...] = ()
    idealization: bool = False

    def writes_project(self) -> bool:
        """Whether the request writes ``project``: only with ``apply`` (#1755)."""
        return self.apply


@dataclasses.dataclass(frozen=True)
class ReturnLegResult:
    """The outcome of ``return-leg``: the report it read, and what ``apply`` wrote.

    ``applied`` is ``None`` when the request did not ``apply``.
    """

    project: Path
    report: ReconcileReport
    applied: AppliedReconcile | None = None


def _reason(exc: BaseException) -> str:
    """Return the message of ``exc``, a `KeyError` without the quotes it adds."""
    if isinstance(exc, KeyError) and exc.args:
        return str(exc.args[0])
    return str(exc)


def _accepted_ids(field: str, ids: tuple[str, ...]) -> bool | tuple[str, ...]:
    """Return ``True`` for [`ALL`][], else the ``molecule_id`` values; refuse a mix."""
    if ALL in ids:
        if len(set(ids)) > 1:
            raise RequestRefused(f"{field}: give {ALL} or molecule ids, not both")
        return True
    return tuple(dict.fromkeys(ids))


def _check_return_leg(request: ReturnLegRequest) -> None:
    """Refuse what ``request`` gets wrong before any file is read."""
    named = [
        name
        for name, given in (
            ("windows", request.windows),
            ("classes", request.classes),
            ("idealization", request.idealization),
        )
        if given
    ]
    if named and not request.apply:
        raise RequestRefused(f"{', '.join(named)} name changes to write; pass apply to write them")
    if request.apply and not named:
        raise RequestRefused("apply writes the changes that windows, classes or idealization name")
    if request.idealization and request.model is None:
        raise RequestRefused("idealization imports the model of model; name the model file")
    if request.model_name is not None:
        from tether.project import idealize as core  # noqa: PLC0415
        from tether.services.idealize import _refuse_bad_model_name  # noqa: PLC0415, PLC2701

        _refuse_bad_model_name(request.model_name, core)  # the rule of tether idealize
    for name in ("project", "smd", "model"):
        value = getattr(request, name)
        if value is not None and not Path(value).is_file():
            raise RequestRefused(f"no {name} file {value}")


def _refuse_unknown_ids(
    report: ReconcileReport,
    windows: bool | tuple[str, ...],
    classes: bool | tuple[str, ...],
) -> None:
    """Refuse a named ``molecule_id`` that has no change of that kind in ``report``.

    A matched molecule that already reads as the return leg has it is not refused: it
    has nothing to write, and a retry after a partial write names it again (#1776).
    """
    matched = {t.molecule_id for t in report.matched}
    for kind, ids, changed in (
        ("window", windows, {t.molecule_id for t in report.window_changes}),
        ("class", classes, {t.molecule_id for t in report.class_changes}),
    ):
        if isinstance(ids, bool):
            continue
        unknown = [mid for mid in ids if mid not in changed and mid not in matched]
        if unknown:
            raise RequestRefused(
                f"the return leg has no {kind} change for {', '.join(unknown)}; "
                "run without apply to see the changes"
            )


def run_return_leg(request: ReturnLegRequest) -> ReturnLegResult:
    """Preview the return leg of ``request``, and with ``apply`` write what it names.

    With ``apply`` the command opens the project, takes its writer lock, reads the return
    leg again under the lock and writes through the handle with
    [`apply_return_leg`][], so each write is refused once another writer has taken the
    lock over. The write is bound to the report read under the lock, the one the named
    ``molecule_id`` values were checked against: an SMD or model file rewritten after
    that read, which the lock does not cover, is refused and nothing is written (#1775).

    A model the project already holds under ``model_name`` is refused before any write
    when it differs from the model of ``model``, and kept when it is identical. So when
    the window and class write after the model is refused or fails, the command fails
    naming the model that stays in the project, and the same request again keeps that
    model and writes the rest (#1776).
    """
    from tether.project.core import Project  # noqa: PLC0415
    from tether.project.handoff import IdealizationExists, ReturnLegChanged  # noqa: PLC0415
    from tether.project.lock import LockError  # noqa: PLC0415

    _check_return_leg(request)
    windows = _accepted_ids("windows", request.windows)
    classes = _accepted_ids("classes", request.classes)
    try:
        project = Project.open(request.project)
    except (OSError, ValueError) as exc:
        raise RequestRefused(f"cannot open {request.project}: {exc}") from exc
    options = {
        "model_path": request.model,
        "model_name": request.model_name,
    }
    if not request.apply:
        try:
            report = preview_return_leg(project.path, request.smd, **options)
        except (KeyError, OSError, ValueError) as exc:
            raise CommandFailed(
                f"cannot read the return leg {request.smd}: {_reason(exc)}"
            ) from exc
        return ReturnLegResult(project=project.path, report=report)
    try:
        project.acquire_lock()
    except (LockError, OSError) as exc:
        raise CommandFailed(f"cannot take the lock of {request.project}: {exc}") from exc
    try:
        try:
            report = preview_return_leg(project.path, request.smd, **options)
        except (KeyError, OSError, ValueError) as exc:
            raise CommandFailed(
                f"cannot read the return leg {request.smd}: {_reason(exc)}"
            ) from exc
        _refuse_unknown_ids(report, windows, classes)
        try:
            applied = apply_return_leg(
                project,
                request.smd,
                **options,
                accept_windows=windows,
                accept_classes=classes,
                import_idealization=request.idealization,
                previewed=report,
            )
        except ReturnLegChanged as exc:
            raise RequestRefused(str(exc)) from exc
        except IdealizationExists as exc:
            # Raised before any write, for another model under the name (#1776).
            raise RequestRefused(
                f"{request.project} already has the model {report.model_name!r}, and it "
                "differs from this one; name another with model_name"
            ) from exc
        except (KeyError, LockError, OSError, ValueError) as exc:
            raise CommandFailed(_reason(exc)) from exc
    finally:
        project.release_lock()
    return ReturnLegResult(project=project.path, report=report, applied=applied)
