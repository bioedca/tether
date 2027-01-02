# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""The registry of service commands (ADR-0100).

[`COMMANDS`][] lists every service command, in the order the command line shows them.
The command-line routes ([`tether.cli`][]) and the command list on the reference page
(``docs/cli.md``) are made from it, and a test fails when a registered command has no
command-line route.
"""

from __future__ import annotations

import dataclasses
import json
from collections.abc import Callable
from typing import Any

from tether.services import (
    analysis_sets,
    approve,
    batch,
    bleach_windows,
    compositions,
    condition_fits,
    correction_commands,
    correction_events,
    curation,
    curation_finish,
    deeplasi,
    deposit,
    exports,
    extract,
    feature_values,
    handoff,
    idealize,
    import_movies,
    maps,
    package,
    reextract,
    review,
    scan,
    scan_compare,
    snapshots_read,
)
from tether.services.base import Request, RequestError, request_from_mapping

__all__ = [
    "COMMANDS",
    "ServiceCommand",
    "command",
    "reference_table",
    "request_from_text",
    "run",
]


@dataclasses.dataclass(frozen=True)
class ServiceCommand:
    """One registered service command.

    ``name`` is the command-line subcommand and the ``command`` key of the request's
    text form; ``summary`` is its one-line help. ``approval_steps`` names each approval
    step of ADR-0102 that the command can reach; a recipe run then passes the command an
    ``approvals`` gate ([`tether.services.recipe.ApprovalGate`][]), and a recipe may name
    a policy for those steps only.
    """

    name: str
    request_type: type[Request]
    result_type: type
    run: Callable[[Any], Any]
    summary: str
    approval_steps: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        """Refuse a name that is not the request type's ``COMMAND``."""
        if self.name != self.request_type.COMMAND:
            raise ValueError(
                f"{self.request_type.__name__}.COMMAND is {self.request_type.COMMAND!r}, "
                f"not {self.name!r}"
            )


COMMANDS: tuple[ServiceCommand, ...] = (
    ServiceCommand(
        name="extract",
        request_type=extract.ExtractRequest,
        result_type=extract.ExtractResult,
        run=extract.run,
        summary="extract traces from a dual-channel movie into a .tether project",
    ),
    ServiceCommand(
        name="reextract",
        request_type=reextract.ReextractRequest,
        result_type=reextract.ReextractResult,
        run=reextract.run,
        summary="extract a movie of a .tether project again, as a new trace generation",
    ),
    ServiceCommand(
        name="batch",
        request_type=batch.BatchRequest,
        result_type=batch.BatchResult,
        run=batch.run,
        summary="run the extract -> correct -> idealize pipeline over many movies",
    ),
    ServiceCommand(
        name="import",
        request_type=import_movies.ImportRequest,
        result_type=import_movies.ImportResult,
        run=import_movies.run,
        summary="append movies to a .tether project with extraction, and print their sources",
    ),
    ServiceCommand(
        name="idealize",
        request_type=idealize.IdealizeRequest,
        result_type=idealize.IdealizeResult,
        run=idealize.run,
        summary="fit the molecules of a .tether project, or refit its stale models",
    ),
    ServiceCommand(
        name="idealize --each-condition",
        request_type=condition_fits.ConditionFitsRequest,
        result_type=condition_fits.ConditionFitsResult,
        run=condition_fits.run,
        summary="fit each condition of a .tether project separately, as a model of its own",
    ),
    ServiceCommand(
        name="set create",
        request_type=analysis_sets.SetCreateRequest,
        result_type=analysis_sets.SetChangeResult,
        run=analysis_sets.run_change,
        summary="make an analysis set with no member in a .tether project",
    ),
    ServiceCommand(
        name="set edit",
        request_type=analysis_sets.SetEditRequest,
        result_type=analysis_sets.SetChangeResult,
        run=analysis_sets.run_change,
        summary="change the name or the settings of an analysis set",
    ),
    ServiceCommand(
        name="set add",
        request_type=analysis_sets.SetAddRequest,
        result_type=analysis_sets.SetChangeResult,
        run=analysis_sets.run_change,
        summary="add molecules of one or more .tether projects to an analysis set",
    ),
    ServiceCommand(
        name="set remove",
        request_type=analysis_sets.SetRemoveRequest,
        result_type=analysis_sets.SetChangeResult,
        run=analysis_sets.run_change,
        summary="remove molecules or a project from an analysis set",
    ),
    ServiceCommand(
        name="set group",
        request_type=analysis_sets.SetGroupRequest,
        result_type=analysis_sets.SetChangeResult,
        run=analysis_sets.run_change,
        summary="put conditions of an analysis set in a group that is analyzed as one",
    ),
    ServiceCommand(
        name="set replicates",
        request_type=analysis_sets.SetReplicatesRequest,
        result_type=analysis_sets.SetChangeResult,
        run=analysis_sets.run_change,
        summary="give the movies of an analysis set their biological replicates from a CSV file",
    ),
    ServiceCommand(
        name="set relink",
        request_type=analysis_sets.SetRelinkRequest,
        result_type=analysis_sets.SetChangeResult,
        run=analysis_sets.run_change,
        summary="give an analysis set the new path of a project that moved",
    ),
    ServiceCommand(
        name="set freeze",
        request_type=analysis_sets.SetFreezeRequest,
        result_type=analysis_sets.SetFreezeResult,
        run=analysis_sets.run_freeze,
        summary="freeze an analysis set as its next version",
    ),
    ServiceCommand(
        name="set show",
        request_type=analysis_sets.SetShowRequest,
        result_type=analysis_sets.SetShowResult,
        run=analysis_sets.run_show,
        summary="print an analysis set, its counts and its versions, or list the sets",
    ),
    ServiceCommand(
        name="scan run",
        request_type=scan.ScanRequest,
        result_type=scan.ScanResult,
        run=scan.run,
        summary="fit an analysis set with each of several model families and state counts",
    ),
    ServiceCommand(
        name="scan retry",
        request_type=scan.ScanRetryRequest,
        result_type=scan.ScanResult,
        run=scan.retry,
        summary="run again the fits of model scans that were not stored",
    ),
    ServiceCommand(
        name="scan list",
        request_type=scan_compare.ListFitsRequest,
        result_type=scan_compare.FitListResult,
        run=scan_compare.run_list,
        summary="list the scan candidates with their scores, their ranks and the active fit",
    ),
    ServiceCommand(
        name="scan report",
        request_type=scan_compare.ReportFitsRequest,
        result_type=scan_compare.FitReportResult,
        run=scan_compare.run_report,
        summary="write the comparison of the scan candidates to a report",
    ),
    ServiceCommand(
        name="scan select",
        request_type=scan_compare.SelectFitRequest,
        result_type=scan_compare.SelectFitResult,
        run=scan_compare.select,
        summary="select a scan candidate as the active fit of an analysis-set version",
        approval_steps=("fit.select",),
    ),
    ServiceCommand(
        name="results list",
        request_type=snapshots_read.ResultsListRequest,
        result_type=snapshots_read.ResultsListResult,
        run=snapshots_read.run_list,
        summary="list the result snapshots of a .tether project",
    ),
    ServiceCommand(
        name="results show",
        request_type=snapshots_read.ResultsShowRequest,
        result_type=snapshots_read.ResultsListResult,
        run=snapshots_read.run_show,
        summary="print the record of a result snapshot",
    ),
    ServiceCommand(
        name="results export",
        request_type=snapshots_read.ResultsExportRequest,
        result_type=snapshots_read.ResultsExportResult,
        run=snapshots_read.run_export,
        summary="write the data tables and the record of a result snapshot to a folder",
    ),
    ServiceCommand(
        name="compute-feature-values",
        request_type=feature_values.ComputeFeatureValuesRequest,
        result_type=feature_values.ComputeFeatureValuesResult,
        run=feature_values.run,
        summary="compute the feature values that the ranker and the similar-trace search read",
    ),
    ServiceCommand(
        name="map",
        request_type=maps.MapCreateRequest,
        result_type=maps.MapCreateResult,
        run=maps.run,
        summary="make a channel map file (.npz) from a bead video or image, with its report",
        approval_steps=(maps.MAP_ACCEPT,),
    ),
    ServiceCommand(
        name="map check",
        request_type=maps.MapCheckRequest,
        result_type=maps.MapCheckResult,
        run=maps.run_check,
        summary="check whether a map file may register a movie (the reuse check)",
    ),
    ServiceCommand(
        name="map show",
        request_type=maps.MapShowRequest,
        result_type=maps.MapShowResult,
        run=maps.run_show,
        summary="print the record of a map file",
    ),
    ServiceCommand(
        name="approve",
        request_type=approve.ApproveRequest,
        result_type=approve.ApproveResult,
        run=approve.run,
        summary="record that a person approved a step that needs a person",
    ),
    ServiceCommand(
        name="finish-review",
        request_type=review.FinishReviewRequest,
        result_type=review.FinishReviewResult,
        run=review.run,
        summary="finish the corrected review: store a review snapshot (ANALYSIS_READY)",
    ),
    ServiceCommand(
        name=correction_events.CALIBRATION_CHANGED,
        request_type=correction_events.CalibrationChangedRequest,
        result_type=correction_events.CalibrationChangedResult,
        run=correction_events.run_calibration_changed,
        summary="send calibration evidence changes when the applied correction version is stale",
    ),
    ServiceCommand(
        name=correction_events.CALCULATE_AGAIN,
        request_type=correction_events.CalculateAgainRequest,
        result_type=correction_events.CalculateAgainResult,
        run=correction_events.run_calculate_again,
        summary="calculate the correction factors again after the evidence changed",
    ),
    ServiceCommand(
        name=correction_commands.CORRECT_RUN,
        request_type=correction_commands.CorrectRunRequest,
        result_type=correction_commands.CorrectPassResult,
        run=correction_commands.run_correct,
        summary="run the correction pass over a .tether project under its writer lock",
    ),
    ServiceCommand(
        name=correction_commands.CORRECT_REPORT,
        request_type=correction_commands.CorrectReportRequest,
        result_type=correction_commands.CorrectReportResult,
        run=correction_commands.run_report,
        summary="write the report of a correction review page (JSON and PNG)",
    ),
    ServiceCommand(
        name=correction_commands.CORRECT_BLEEDTHROUGH,
        request_type=correction_commands.CorrectBleedthroughRequest,
        result_type=correction_commands.CorrectBleedthroughResult,
        run=correction_commands.run_bleedthrough,
        summary="set and confirm the bleedthrough factor of a condition with its source",
        approval_steps=("alpha.confirm",),
    ),
    ServiceCommand(
        name=correction_commands.CORRECT_CONTRIBUTOR,
        request_type=correction_commands.CorrectContributorRequest,
        result_type=correction_commands.CorrectContributorResult,
        run=correction_commands.run_contributor,
        summary="exclude a gamma contributor with a reason, or include it again",
    ),
    ServiceCommand(
        name=correction_commands.CORRECT_OVERRIDE,
        request_type=correction_commands.CorrectOverrideRequest,
        result_type=correction_commands.CorrectPassResult,
        run=correction_commands.run_override,
        summary="apply a manual alpha and gamma to a condition whose correction failed",
    ),
    ServiceCommand(
        name=correction_commands.CORRECT_APPROVE,
        request_type=correction_commands.CorrectApproveRequest,
        result_type=correction_commands.CorrectApproveResult,
        run=correction_commands.run_approve,
        summary="approve the correction factors as a frozen correction version",
    ),
    ServiceCommand(
        name=correction_commands.CORRECT_APPLY,
        request_type=correction_commands.CorrectApplyRequest,
        result_type=correction_commands.CorrectApplyResult,
        run=correction_commands.run_apply,
        summary="apply the approved correction version to the molecules",
    ),
    ServiceCommand(
        name="save-composition",
        request_type=compositions.SaveCompositionRequest,
        result_type=compositions.SaveCompositionResult,
        run=compositions.run_save,
        summary="save a plot composition of the plot builder to a file (no trace data)",
    ),
    ServiceCommand(
        name="open-composition",
        request_type=compositions.OpenCompositionRequest,
        result_type=compositions.OpenCompositionResult,
        run=compositions.run_open,
        summary="open a saved plot composition and name each series that cannot be found",
    ),
    ServiceCommand(
        name="plot",
        request_type=exports.PlotRequest,
        result_type=exports.PlotResult,
        run=exports.run_plot,
        summary="draw a saved plot composition and write it as a PDF, SVG or PNG file",
    ),
    ServiceCommand(
        name="hand-off",
        request_type=handoff.HandOffRequest,
        result_type=handoff.HandOffResult,
        run=handoff.run_hand_off,
        summary="write the molecules of a .tether project to an SMD file for standalone tMAVEN",
    ),
    ServiceCommand(
        name="return-leg",
        request_type=handoff.ReturnLegRequest,
        result_type=handoff.ReturnLegResult,
        run=handoff.run_return_leg,
        summary="read what a tMAVEN return leg changes, and write the changes a person names",
    ),
    ServiceCommand(
        name="deeplasi-import",
        request_type=deeplasi.DeepLasiImportRequest,
        result_type=deeplasi.DeepLasiImportResult,
        run=deeplasi.run_import,
        summary="import the Deep-LASI acquisitions of a folder into a .tether project",
    ),
    ServiceCommand(
        name="label reject",
        request_type=curation.LabelRejectRequest,
        result_type=curation.LabelRejectResult,
        run=curation.run,
        summary="reject a molecule of a .tether project with a reason, or give its reject another",
    ),
    ServiceCommand(
        name="mark-photobleach",
        request_type=bleach_windows.MarkPhotobleachRequest,
        result_type=bleach_windows.MarkPhotobleachResult,
        run=bleach_windows.run,
        summary="end each molecule's analysis window at its photobleach, as the P key does",
    ),
    ServiceCommand(
        name="finish-curation",
        request_type=curation_finish.FinishCurationRequest,
        result_type=curation_finish.FinishCurationResult,
        run=curation_finish.run,
        summary="record that the curation of a movie is finished, and its undecided rule",
    ),
    ServiceCommand(
        name="reopen-curation",
        request_type=curation_finish.ReopenCurationRequest,
        result_type=curation_finish.FinishCurationResult,
        run=curation_finish.run_reopen,
        summary="return a movie whose curation is finished to curation",
    ),
    ServiceCommand(
        name="package create",
        request_type=package.PackageCreateRequest,
        result_type=package.PackageCreateResult,
        run=package.run_create,
        summary="write the deposit package of one or more .tether projects into a new folder",
    ),
    ServiceCommand(
        name="package check",
        request_type=package.PackageCheckRequest,
        result_type=package.PackageCheckResult,
        run=package.run_check,
        summary="check the sources and the size of a deposit package before it is written",
    ),
    ServiceCommand(
        name="package verify",
        request_type=package.PackageVerifyRequest,
        result_type=package.PackageVerifyResult,
        run=package.run_verify,
        summary="read a written deposit package again and list each problem",
    ),
    ServiceCommand(
        name="deposit draft",
        request_type=deposit.DepositDraftRequest,
        result_type=deposit.DepositDraftResult,
        run=deposit.run_draft,
        summary="make or continue the Zenodo draft of a package and set its metadata",
    ),
    ServiceCommand(
        name="deposit upload",
        request_type=deposit.DepositUploadRequest,
        result_type=deposit.DepositUploadResult,
        run=deposit.run_upload,
        summary="upload each file of a package that its Zenodo draft does not hold complete",
    ),
    ServiceCommand(
        name="deposit reconcile",
        request_type=deposit.DepositReconcileRequest,
        result_type=deposit.DepositReconcileResult,
        run=deposit.run_reconcile,
        summary="compare the files of a Zenodo draft with the files of its package",
    ),
    ServiceCommand(
        name="deposit status",
        request_type=deposit.DepositStatusRequest,
        result_type=deposit.DepositStatusResult,
        run=deposit.run_status,
        summary="read the deposits of a project on Zenodo, and store a publication it shows",
    ),
)


def command(name: str) -> ServiceCommand:
    """Return the registered command called *name*; raise `KeyError` if none."""
    for entry in COMMANDS:
        if entry.name == name:
            return entry
    raise KeyError(name)


def run(request: Request, **observers: Any) -> Any:
    """Run *request* through its registered command and return the command's result.

    Keyword arguments go to the command unchanged and are not part of the request. Most
    watch the run, such as the ``progress`` of the ``batch`` command; the ``resume`` of
    ``deeplasi-import`` is how a resumed recipe continues the step (#1778).
    """
    entry = command(request.COMMAND)
    if type(request) is not entry.request_type:
        raise TypeError(f"expected {entry.request_type.__name__}, got {type(request).__name__}")
    return entry.run(request, **observers)


def request_from_text(text: str) -> Request:
    """Read a request from its text form; raise [`RequestError`][] if it is not one."""
    try:
        data = json.loads(text)
    except json.JSONDecodeError as exc:
        raise RequestError(f"a request is not valid JSON: {exc}") from exc
    if not isinstance(data, dict):
        raise RequestError("a request must be a JSON object")
    name = data.get("command")
    try:
        entry = command(name) if isinstance(name, str) else None
    except KeyError:
        entry = None
    if entry is None:
        known = ", ".join(c.name for c in COMMANDS)
        raise RequestError(f"unknown command {name!r} (known: {known})")
    return request_from_mapping(data, entry.request_type)


def reference_table() -> str:
    """Return the Markdown table of the registered commands for ``docs/cli.md``."""
    rows = [
        "| Command | Request | Result | What it does |",
        "|---|---|---|---|",
    ]
    for entry in COMMANDS:
        module = entry.run.__module__
        rows.append(
            f"| `tether {entry.name}` | `{module}.{entry.request_type.__name__}` "
            f"(version {entry.request_type.VERSION}) | `{module}.{entry.result_type.__name__}` "
            f"| {entry.summary} |"
        )
    return "\n".join(rows)
