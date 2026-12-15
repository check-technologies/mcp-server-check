"""Report run tools for the Check API."""

from __future__ import annotations

from typing import Literal

from fastmcp import FastMCP

from mcp_server_check.annotations import add_annotated_tool
from mcp_server_check.helpers import (
    Ctx,
    api_path,
    build_body,
    build_params,
    check_api_get,
    check_api_list,
    check_api_post,
)

REPORT_RUN_TYPES = [
    "payroll_journal",
    "payroll_summary",
    "loss_reimbursement",
]


async def list_report_runs(
    ctx: Ctx,
    company: str | None = None,
    report_type: Literal["payroll_journal", "payroll_summary", "loss_reimbursement"]
    | None = None,
    status: Literal["generating", "completed", "failed"] | None = None,
    limit: int | None = None,
    cursor: str | None = None,
) -> dict:
    """List report runs.

    Args:
        company: Filter to report runs scoped to this company ID.
        report_type: Filter by report: "payroll_journal", "payroll_summary", or
            "loss_reimbursement". create_report_run takes the same value as
            `report`.
        status: Filter by report run status: "generating", "completed", or
            "failed".
        limit: Maximum number of results to return.
        cursor: Pagination cursor from a previous response.
    """
    return await check_api_list(
        ctx,
        api_path("report_runs"),
        params=build_params(
            company=company,
            report_type=report_type,
            status=status,
            limit=limit,
            cursor=cursor,
        ),
    )


async def get_report_run(ctx: Ctx, report_run_id: str) -> dict:
    """Get a single report run by ID, including its current status.

    Poll this after create_report_run until `status` is terminal: "completed"
    or "failed". A run still working reads "generating". A completed run is
    ready for download_report_run.

    Args:
        report_run_id: The Check report run ID (e.g. "run_xxxxx").
    """
    return await check_api_get(ctx, api_path("report_runs", report_run_id))


async def download_report_run(ctx: Ctx, report_run_id: str) -> dict:
    """Get a download link for a completed report run.

    The returned `download_url` is presigned and expires after about 60
    seconds, so fetch it immediately rather than storing it. A "csv" run's link
    points at a ZIP archive of CSV files, and a "pdf" run's at the PDF itself;
    `extension` and `content_type` describe the file.

    Args:
        report_run_id: The Check report run ID (e.g. "run_xxxxx").
    """
    return await check_api_get(ctx, api_path("report_runs", report_run_id, "download"))


async def create_report_run(
    ctx: Ctx,
    report: Literal["payroll_journal", "payroll_summary", "loss_reimbursement"],
    parameters: dict,
    *,
    company: str | None = None,
    format: Literal["csv", "pdf"] | None = None,
    metadata: dict | None = None,
    idempotency_key: str | None = None,
) -> dict:
    """Start an asynchronous report run.

    Reports are generated in the background: this returns a report run with a
    `run_` ID and a "generating" status. Poll get_report_run until it reaches a
    terminal status, then call download_report_run for the file.

    Args:
        report: The report to generate: "payroll_journal", "payroll_summary",
            or "loss_reimbursement".
        parameters: Report parameters. For "payroll_journal" and
            "payroll_summary", "payday_from" and "payday_to" are required unless
            "correction" is set. Both are YYYY-MM-DD and bound the paydays the
            report covers. Optional "additional_columns" is a list of extra
            columns: both reports accept "employee.id" and "contractor.id", and
            "payroll_journal" also accepts "payroll.id". Optional "payroll" is
            one payroll ID that limits the report to that payroll. Optional
            "correction" is a correction ID (e.g. "cor_xxxxx") that reports on
            that correction's payrolls; it requires top-level `company` and
            needs no payday range, and a payday range sent with it adds that
            range's payrolls to the report. The correction must have a
            succeeded preview, or the run ends "failed" with no reason given.
            For "loss_reimbursement", "report_date_from" and "report_date_to"
            are required (YYYY-MM-DD) and bound which nightly loss
            reconciliation CSVs are zipped into the output. Omit other payroll
            journal/summary keys.
        company: Company ID to scope the report to. Omit to cover every company
            the API key can reach. Required with parameters "correction" and
            with format "pdf". Omit for "loss_reimbursement" (provider-scoped
            only; the API rejects `company`).
        format: The file to produce: "csv" (the default) or "pdf". Both
            "payroll_journal" and "payroll_summary" accept "pdf", which needs
            `company` and accepts only the "payday_from", "payday_to",
            "payroll", and "contractors" parameters. "loss_reimbursement" is
            CSV only; omit `format` or pass "csv". Providers need the
            ENABLE_LOSS_RECONCILIATION_PRODUCT feature flag for
            "loss_reimbursement", or the API returns a validation error on
            `report`.
        metadata: Arbitrary key-value object stored on the report run.
        idempotency_key: Sent as the X-Idempotency-Key header to make retries safe.
    """
    if report not in REPORT_RUN_TYPES:
        return {
            "error": True,
            "detail": (
                f"Unknown report: '{report}'. "
                f"Valid reports: {', '.join(REPORT_RUN_TYPES)}."
            ),
        }
    return await check_api_post(
        ctx,
        api_path("report_runs"),
        data=build_body(
            {"report": report, "parameters": parameters},
            company=company,
            format=format,
            metadata=metadata,
        ),
        headers={"X-Idempotency-Key": idempotency_key} if idempotency_key else None,
    )


def register(mcp: FastMCP, *, read_only: bool = False) -> None:
    add_annotated_tool(mcp, list_report_runs)
    add_annotated_tool(mcp, get_report_run)
    add_annotated_tool(mcp, download_report_run)
    if not read_only:
        add_annotated_tool(mcp, create_report_run)
