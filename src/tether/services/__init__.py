# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""Application services: one Qt-free command for each action (PRD §7.11, FR-WORKFLOW-7).

The application, the command line and a recipe file drive the workflow through the same
*service commands* (ADR-0100). A command takes a *request*, which is plain data with one
text form ([`request_to_text`][], [`request_from_text`][]), and returns a result. The
command line builds the same request from its options, so each action has one
implementation and the command line cannot fall behind the application.

This package imports no Qt module and no part of [`tether.gui`][]; a test checks it. The
imaging and HDF5 stack is imported only when a command runs.

>>> from tether.services import ExtractRequest, request_from_text, request_to_text
>>> req = ExtractRequest(movie="m.tif", output="m.tether")
>>> request_from_text(request_to_text(req)) == req
True
"""

from __future__ import annotations

from tether.services.analysis_sets import (
    SetAddRequest,
    SetChangeResult,
    SetCreateRequest,
    SetFreezeRequest,
    SetFreezeResult,
    SetGroupRequest,
    SetRemoveRequest,
    SetReplicatesRequest,
    SetShowRequest,
    SetShowResult,
)
from tether.services.approve import ApproveRequest, ApproveResult
from tether.services.base import (
    CommandFailed,
    Request,
    RequestError,
    RequestRefused,
    ServiceError,
    request_to_text,
)
from tether.services.batch import BatchRequest, BatchResult
from tether.services.compositions import (
    OpenCompositionRequest,
    OpenCompositionResult,
    SaveCompositionRequest,
    SaveCompositionResult,
)
from tether.services.condition_fits import ConditionFitsRequest, ConditionFitsResult
from tether.services.correction_commands import (
    CorrectApplyRequest,
    CorrectApplyResult,
    CorrectApproveRequest,
    CorrectApproveResult,
    CorrectBleedthroughRequest,
    CorrectBleedthroughResult,
    CorrectContributorRequest,
    CorrectContributorResult,
    CorrectOverrideRequest,
    CorrectPassResult,
    CorrectReportRequest,
    CorrectReportResult,
    CorrectRunRequest,
)
from tether.services.correction_events import (
    CalculateAgainRequest,
    CalculateAgainResult,
    CalibrationChangedRequest,
    CalibrationChangedResult,
    FinishInitialCurationRequest,
    FinishInitialCurationResult,
)
from tether.services.curation import LabelRejectRequest, LabelRejectResult
from tether.services.deeplasi import DeepLasiImportRequest, DeepLasiImportResult
from tether.services.deposit import (
    DepositDraftRequest,
    DepositDraftResult,
    DepositReconcileRequest,
    DepositReconcileResult,
    DepositStatusRequest,
    DepositStatusResult,
    DepositUploadRequest,
    DepositUploadResult,
)
from tether.services.exports import PlotRequest, PlotResult
from tether.services.extract import ExtractRequest, ExtractResult
from tether.services.handoff import (
    HandOffRequest,
    HandOffResult,
    ReturnLegRequest,
    ReturnLegResult,
)
from tether.services.idealize import IdealizeRequest, IdealizeResult, SidecarUnavailable
from tether.services.import_movies import ImportRequest, ImportResult
from tether.services.maps import (
    MapCheckRequest,
    MapCheckResult,
    MapCreateRequest,
    MapCreateResult,
    MapShowRequest,
    MapShowResult,
)
from tether.services.package import (
    PackageCheckRequest,
    PackageCheckResult,
    PackageCreateRequest,
    PackageCreateResult,
    PackageVerifyRequest,
    PackageVerifyResult,
)
from tether.services.profile import (
    ExtractionFields,
    ExtractionProfile,
    profile_from_text,
    profile_to_text,
    read_profile,
    write_profile,
)
from tether.services.reextract import ReextractRequest, ReextractResult
from tether.services.registry import (
    COMMANDS,
    ServiceCommand,
    command,
    request_from_text,
    run,
)
from tether.services.review import FinishReviewRequest, FinishReviewResult
from tether.services.scan import ScanRequest, ScanResult, ScanRetryRequest
from tether.services.scan_compare import (
    FitListResult,
    FitReportResult,
    ListFitsRequest,
    ReportFitsRequest,
    SelectFitRequest,
    SelectFitResult,
)
from tether.services.snapshots_read import (
    ResultsExportRequest,
    ResultsExportResult,
    ResultsListRequest,
    ResultsListResult,
    ResultsShowRequest,
)

__all__ = [
    "COMMANDS",
    "ApproveRequest",
    "ApproveResult",
    "BatchRequest",
    "BatchResult",
    "CalculateAgainRequest",
    "CalculateAgainResult",
    "CalibrationChangedRequest",
    "CalibrationChangedResult",
    "CommandFailed",
    "ConditionFitsRequest",
    "ConditionFitsResult",
    "CorrectApplyRequest",
    "CorrectApplyResult",
    "CorrectApproveRequest",
    "CorrectApproveResult",
    "CorrectBleedthroughRequest",
    "CorrectBleedthroughResult",
    "CorrectContributorRequest",
    "CorrectContributorResult",
    "CorrectOverrideRequest",
    "CorrectPassResult",
    "CorrectReportRequest",
    "CorrectReportResult",
    "CorrectRunRequest",
    "DeepLasiImportRequest",
    "DeepLasiImportResult",
    "DepositDraftRequest",
    "DepositDraftResult",
    "DepositReconcileRequest",
    "DepositReconcileResult",
    "DepositStatusRequest",
    "DepositStatusResult",
    "DepositUploadRequest",
    "DepositUploadResult",
    "ExtractRequest",
    "ExtractResult",
    "ExtractionFields",
    "ExtractionProfile",
    "FinishInitialCurationRequest",
    "FinishInitialCurationResult",
    "FinishReviewRequest",
    "FinishReviewResult",
    "FitListResult",
    "FitReportResult",
    "HandOffRequest",
    "HandOffResult",
    "IdealizeRequest",
    "IdealizeResult",
    "ImportRequest",
    "ImportResult",
    "LabelRejectRequest",
    "LabelRejectResult",
    "ListFitsRequest",
    "MapCheckRequest",
    "MapCheckResult",
    "MapCreateRequest",
    "MapCreateResult",
    "MapShowRequest",
    "MapShowResult",
    "OpenCompositionRequest",
    "OpenCompositionResult",
    "PackageCheckRequest",
    "PackageCheckResult",
    "PackageCreateRequest",
    "PackageCreateResult",
    "PackageVerifyRequest",
    "PackageVerifyResult",
    "PlotRequest",
    "PlotResult",
    "ReextractRequest",
    "ReextractResult",
    "ReportFitsRequest",
    "Request",
    "RequestError",
    "RequestRefused",
    "ResultsExportRequest",
    "ResultsExportResult",
    "ResultsListRequest",
    "ResultsListResult",
    "ResultsShowRequest",
    "ReturnLegRequest",
    "ReturnLegResult",
    "SaveCompositionRequest",
    "SaveCompositionResult",
    "ScanRequest",
    "ScanResult",
    "ScanRetryRequest",
    "SelectFitRequest",
    "SelectFitResult",
    "ServiceCommand",
    "ServiceError",
    "SetAddRequest",
    "SetChangeResult",
    "SetCreateRequest",
    "SetFreezeRequest",
    "SetFreezeResult",
    "SetGroupRequest",
    "SetRemoveRequest",
    "SetReplicatesRequest",
    "SetShowRequest",
    "SetShowResult",
    "SidecarUnavailable",
    "command",
    "profile_from_text",
    "profile_to_text",
    "read_profile",
    "request_from_text",
    "request_to_text",
    "run",
    "write_profile",
]
