"""Correction tools for the Check API."""

from __future__ import annotations

from typing import Literal

from fastmcp import FastMCP

from mcp_server_check.annotations import add_annotated_tool
from mcp_server_check.helpers import (
    Ctx,
    api_path,
    build_body,
    build_params,
    check_api_delete,
    check_api_get,
    check_api_list,
    check_api_patch,
    check_api_post,
    payroll_write_params,
    shape_payroll,
)
from mcp_server_check.types import OffCycleOptions, VoidSubset


async def list_corrections(
    ctx: Ctx,
    company: str | None = None,
    year: int | None = None,
    status: Literal["draft", "pending", "processing", "settled", "failed"]
    | None = None,
    payroll: str | None = None,
    limit: int | None = None,
    cursor: str | None = None,
) -> dict:
    """List corrections, optionally filtered by company, year, status, or payroll.

    Args:
        company: Filter to corrections for this Check company ID (e.g. "com_xxxxx").
        year: Filter to corrections for this tax year (e.g. 2026).
        status: Filter by status — "draft", "pending", "processing", "settled",
            or "failed".
        payroll: Filter to corrections that include this payroll ID (e.g. "pay_xxxxx").
        limit: Maximum number of results to return (default 25, max 100).
        cursor: Pagination cursor from a previous response.
    """
    return await check_api_list(
        ctx,
        api_path("corrections"),
        params=build_params(
            company=company,
            year=year,
            status=status,
            payroll=payroll,
            limit=limit,
            cursor=cursor,
        ),
    )


async def get_correction(ctx: Ctx, correction_id: str) -> dict:
    """Get a correction, including its operations, totals, and preview and approval state.

    Poll this after preview_correction or approve_correction: each runs in the
    background and reports progress on the correction's "preview" or "approval"
    object ("calculating", then "succeeded" or "failed"). On preview failure,
    "preview.messages" lists calculation messages (severity, code, message,
    additional_context); on approval failure, "approval.error_code" names the
    failure and "approval.messages" explains it in the same shape.

    When a void or a payroll calculation caused an approval failure,
    "additional_context.payroll" is the ID of the payroll on this correction
    that caused it. At most 100 messages are listed, then one with code
    "messages_not_listed" says how many were left out.

    Args:
        correction_id: The Check correction ID (e.g. "cor_xxxxx").
    """
    return await check_api_get(ctx, api_path("corrections", correction_id))


async def create_correction(
    ctx: Ctx,
    company: str,
    year: int,
    settlement_date: str | None = None,
    bank_account: str | None = None,
    description: str | None = None,
    metadata: dict | None = None,
    simulation_mode: Literal["automatic", "manual"] | None = None,
) -> dict:
    """Create a draft correction for a company and tax year.

    A correction groups changes to a company's past payrolls: void payrolls with
    void_payroll, add missing managed payrolls with add_payroll_to_correction,
    add historical external payrolls with add_external_payroll, then price the result with preview_correction and commit it with
    approve_correction.

    Args:
        company: The Check company ID.
        year: The tax year the correction applies to. Every payroll added to the
            correction must have a payday in this year.
        settlement_date: Date money moves for the correction (YYYY-MM-DD), a
            banking day. A correction that moves money cannot be approved
            without one (settlement_date_required); set it here or with
            update_correction. One that moves no money can leave it out.
        bank_account: ID of the company bank account to debit or credit. Defaults
            to the company's default bank account.
        description: Free-text explanation of why the correction exists.
        metadata: Arbitrary key-value object stored on the correction.
        simulation_mode: Sandbox only. How money moves after approval — "automatic"
            (default) or "manual" (step with simulate_correction_* tools). Null
            omits the field and uses automatic.
    """
    return await check_api_post(
        ctx,
        api_path("corrections"),
        data=build_body(
            {"company": company, "year": year},
            settlement_date=settlement_date,
            bank_account=bank_account,
            description=description,
            metadata=metadata,
            simulation_mode=simulation_mode,
        ),
    )


async def update_correction(
    ctx: Ctx,
    correction_id: str,
    settlement_date: str | None = None,
    bank_account: str | None = None,
    description: str | None = None,
    metadata: dict | None = None,
    simulation_mode: Literal["automatic", "manual"] | None = None,
) -> dict:
    """Update a draft correction's settlement date, bank account, description, metadata, or simulation mode.

    The payrolls in a correction can't be changed here; use void_payroll,
    add_payroll_to_correction, and add_external_payroll instead.

    Args:
        correction_id: The Check correction ID.
        settlement_date: Date money moves for the correction (YYYY-MM-DD).
        bank_account: ID of the company bank account to debit or credit.
        description: Free-text explanation of why the correction exists.
        metadata: Arbitrary key-value object stored on the correction.
        simulation_mode: Sandbox only. "automatic" or "manual". Settable while
            the correction is draft.
    """
    return await check_api_patch(
        ctx,
        api_path("corrections", correction_id),
        data=build_body(
            {},
            settlement_date=settlement_date,
            bank_account=bank_account,
            description=description,
            metadata=metadata,
            simulation_mode=simulation_mode,
        ),
    )


async def delete_correction(ctx: Ctx, correction_id: str) -> dict:
    """Delete a draft correction.

    Args:
        correction_id: The Check correction ID.
    """
    return await check_api_delete(ctx, api_path("corrections", correction_id))


async def void_payroll(
    ctx: Ctx,
    payroll_id: str,
    correction: str,
    subset: VoidSubset | None,
) -> dict:
    """Void a paid payroll, or part of it, as part of a draft correction.

    Creates a draft void payroll in the correction; nothing is voided until the
    correction is approved.

    Args:
        payroll_id: The Check payroll ID to void.
        correction: ID of the draft correction to add the void to (e.g. "cor_xxxxx").
            Its company and tax year must match the payroll's.
        subset: What to void. Required: pass null to void the entire payroll, or an
            object with "payroll_items" and/or "contractor_payments" lists of IDs
            to void only those.
    """
    return await check_api_post(
        ctx,
        api_path("payrolls", payroll_id, "void"),
        data={"correction": correction, "subset": subset},
    )


async def add_payroll_to_correction(
    ctx: Ctx,
    correction: str,
    company: str,
    period_start: str,
    period_end: str,
    payday: str,
    pay_frequency: Literal[
        "weekly", "biweekly", "semimonthly", "monthly", "quarterly", "annually"
    ]
    | None = None,
    pay_schedule: str | None = None,
    items: list[dict] | None = None,
    contractor_payments: list[dict] | None = None,
    metadata: dict | None = None,
    idempotency_key: str | None = None,
    type: Literal["regular", "off_cycle"] | None = None,
    off_cycle_options: OffCycleOptions | None = None,
) -> dict:
    """Add a new payroll to a draft correction, e.g. to replace a voided one or record a missed one.

    Use this tool when the payday is before today and on or after the company's
    start_date (get_company returns it as start_date). For a payday before the
    company's start_date, use add_external_payroll instead.

    The payroll is created in draft and is approved along with the correction.
    Check API writes inline items only when the request carries
    ?include_items=true, and inline contractor_payments only with
    ?include_contractor_payments=true; this tool adds whichever parameter applies
    when you pass items or contractor_payments.

    Args:
        correction: ID of the draft correction to add the payroll to (e.g. "cor_xxxxx").
        company: The Check company ID. Must match the correction's company.
        period_start: Pay period start date (YYYY-MM-DD).
        period_end: Pay period end date (YYYY-MM-DD).
        payday: Payday date (YYYY-MM-DD). Must be before today, on or after the
            company's start_date, and in the correction's tax year.
        pay_frequency: Pay frequency — "weekly", "biweekly", "semimonthly", "monthly",
            "quarterly", or "annually". Omit when passing pay_schedule.
        pay_schedule: ID of the pay schedule this payroll relates to. Pass this or
            pay_frequency, not both: Check API rejects a payroll that sets both
            ("Payroll may not have 'pay_frequency' and 'pay_schedule'"). The
            payroll takes its pay_frequency from the schedule, and payday must
            fall on the schedule.
        items: List of payroll item dicts (see create_payroll for shape). Each must
            use "payment_method": "manual". When set, the tool sends
            ?include_items=true so Check API writes them.
        contractor_payments: List of contractor payment dicts (see create_payroll for
            shape). Each must use "payment_method": "manual". When set, the tool
            sends ?include_contractor_payments=true so Check API writes them.
        metadata: Arbitrary key-value object stored on the payroll.
        idempotency_key: Sent as the X-Idempotency-Key header to make retries safe.
        type: Payroll type — "regular" or "off_cycle". Default: "regular". When
            replacing a voided payroll, pass the original's type and
            off_cycle_options. An "off_cycle" payroll must not have pay_schedule;
            pass pay_frequency instead.
        off_cycle_options: Off-cycle config dict with keys: force_supplemental_withholding
            (bool), apply_benefits (bool), apply_post_tax_deductions (bool). All
            three are required whenever the dict is passed; Check API rejects a
            partial one. Omit the dict to take the defaults, all false. Must be
            omitted for a "regular" payroll.

    The response omits the inlined items and contractor payments (see
    get_payroll); ``items_count`` confirms how many were written.
    """
    result = await check_api_post(
        ctx,
        api_path("payrolls"),
        data=build_body(
            {
                "correction": correction,
                "company": company,
                "period_start": period_start,
                "period_end": period_end,
                "payday": payday,
            },
            pay_frequency=pay_frequency,
            pay_schedule=pay_schedule,
            items=items,
            contractor_payments=contractor_payments,
            metadata=metadata,
            type=type,
            off_cycle_options=off_cycle_options,
        ),
        headers={"X-Idempotency-Key": idempotency_key} if idempotency_key else None,
        params=payroll_write_params(items, contractor_payments),
    )
    return shape_payroll(result)


async def add_external_payroll(
    ctx: Ctx,
    correction: str,
    company: str,
    period_start: str,
    period_end: str,
    payday: str,
    pay_frequency: Literal[
        "weekly", "biweekly", "semimonthly", "monthly", "quarterly", "annually"
    ]
    | None = None,
    type: Literal["regular", "third_party_sick_pay"] | None = None,
    items: list[dict] | None = None,
    contractor_payments: list[dict] | None = None,
    type: Literal["regular", "third_party_sick_pay"] | None = None,
    idempotency_key: str | None = None,
) -> dict:
    """Add a new external payroll to a draft correction.

    Use this tool when the payday is before today and strictly before the
    company's start_date (get_company returns it as start_date). For a payday on
    or after the company's start_date, use add_payroll_to_correction instead.
    Third-party sick pay (type "third_party_sick_pay") is the exception: it can
    have any payday before today in the correction's tax year.

    Creates a draft external payroll attached to the correction. The company
    must have run a managed payroll. Payday must also be within the correction's
    tax year. Approve, reopen, preview, and validate on the external payroll are
    unavailable once attached; use the correction workflow instead.

    Args:
        correction: ID of the draft correction to add the payroll to (e.g. "cor_xxxxx").
        company: The Check company ID. Must match the correction's company.
        period_start: Pay period start date (YYYY-MM-DD).
        period_end: Pay period end date (YYYY-MM-DD).
        payday: Payday date (YYYY-MM-DD). Must be before today, in the
            correction's tax year, and, unless type is "third_party_sick_pay",
            strictly before the company's start_date.
        pay_frequency: Frequency at which the external payroll was paid.
        type: The payroll's type. Defaults to ``regular``. Use
            ``third_party_sick_pay`` for sick pay paid by an insurance carrier,
            not the employer or its agent.
        items: List of external payroll item dicts. Each may include "employee",
            "earnings" (list), "reimbursements" (list), "taxes" (list of dicts
            with "tax" and "amount"; optionally "taxable_wages" and
            "gross_taxable_wages" as monetary strings; set both together, and
            on every tax in the item or on none), "benefits" (list),
            "post_tax_deductions" (list).
        contractor_payments: List of contractor payment dicts. Each may include
            "contractor", "amount", "reimbursement_amount".
        type: "regular" (the default), or "third_party_sick_pay" for sick pay
            paid by an insurance carrier, not the employer or its agent. Sick
            pay the employer or its agent paid goes on a regular payroll.
            A third_party_sick_pay payroll takes only earnings of type
            taxable_short_term_disability, non_taxable_short_term_disability,
            or long_term_disability, and no reimbursements, benefits,
            post-tax deductions, or contractor payments. Enter the taxes the
            insurer withheld and the employer's taxes in "taxes"; Check
            collects only the employer's. Not enabled for every account yet;
            until it is, the API rejects the type.
        idempotency_key: Sent as the X-Idempotency-Key header to make retries safe.

    The response omits the inlined items and contractor payments (see
    get_external_payroll); ``items_count`` confirms how many were written.
    """
    result = await check_api_post(
        ctx,
        api_path("external_payrolls"),
        data=build_body(
            {
                "correction": correction,
                "company": company,
                "period_start": period_start,
                "period_end": period_end,
                "payday": payday,
            },
            pay_frequency=pay_frequency,
            type=type,
            items=items,
            contractor_payments=contractor_payments,
            type=type,
        ),
        headers={"X-Idempotency-Key": idempotency_key} if idempotency_key else None,
    )
    return shape_payroll(result)


async def preview_correction(ctx: Ctx, correction_id: str) -> dict:
    """Price a draft correction without moving money.

    Runs in the background: poll get_correction until "preview.status" is
    "succeeded" or "failed" (see "preview.messages" on failure). Once
    get_correction shows non-null "totals", they hold the exact amounts
    approval will move — this can happen while "preview.status" is still
    "calculating", before tax document previews finish.

    Args:
        correction_id: The Check correction ID.
    """
    return await check_api_post(ctx, api_path("corrections", correction_id, "preview"))


async def approve_correction(ctx: Ctx, correction_id: str) -> dict:
    """Approve a draft correction, committing its payroll changes and moving money.

    Runs in the background: poll get_correction until "approval.status" is
    "succeeded" or "failed". If the amounts changed since the last preview,
    approval fails with "fulfillment_changed" and the correction's "totals" show
    the new amounts to review before approving again. If it fails with
    "payroll_item_already_voided" or "payroll_not_voidable", remove that void
    payroll with delete_payroll, preview again, then approve;
    "approval.messages" names each void payroll to remove in
    "additional_context.payroll" (see get_correction). A correction that moves
    money needs a settlement_date first (update_correction), or approval fails
    with "settlement_date_required".

    Approval can take longer than one run_code program may run, so do not
    poll in a loop inside the program that approves: return once it starts
    and read get_correction from a later program.

    Args:
        correction_id: The Check correction ID.
    """
    return await check_api_post(ctx, api_path("corrections", correction_id, "approve"))


async def reopen_correction(ctx: Ctx, correction_id: str) -> dict:
    """Cancel a pending correction's approval and return it to draft.

    Only possible before the correction's "reopen_deadline".

    Args:
        correction_id: The Check correction ID.
    """
    return await check_api_post(ctx, api_path("corrections", correction_id, "reopen"))


async def simulate_correction_start_processing(ctx: Ctx, correction_id: str) -> dict:
    """Simulate starting correction processing (sandbox only).

    For corrections with simulation_mode "manual". Returns an empty body on
    success; poll get_correction for the new status.

    Args:
        correction_id: The Check correction ID.
    """
    return await check_api_post(
        ctx,
        api_path("corrections", correction_id, "simulate", "start_processing"),
    )


async def simulate_correction_complete_funding(ctx: Ctx, correction_id: str) -> dict:
    """Simulate completing correction funding (sandbox only).

    For corrections with simulation_mode "manual". Returns an empty body on
    success; poll get_correction for the new status.

    Args:
        correction_id: The Check correction ID.
    """
    return await check_api_post(
        ctx,
        api_path("corrections", correction_id, "simulate", "complete_funding"),
    )


async def simulate_correction_fail_funding(ctx: Ctx, correction_id: str) -> dict:
    """Simulate failing correction funding (sandbox only).

    For corrections with simulation_mode "manual". Returns an empty body on
    success; poll get_correction for the new status.

    Args:
        correction_id: The Check correction ID.
    """
    return await check_api_post(
        ctx,
        api_path("corrections", correction_id, "simulate", "fail_funding"),
    )


async def get_correction_receipt(ctx: Ctx, correction_id: str) -> dict:
    """Get the tax rollup for a previewed correction.

    Available once get_correction shows non-null "totals" (during or after
    preview_correction, including while "preview.status" is "calculating").
    Returns totals and one entry per tax the correction moved, with each
    operation split into check and company amounts. Zeros when there is nothing
    to fulfill. Before totals are calculated, the API returns
    correction_not_previewed. Does not return a file URL; use
    get_correction_receipt_download for a PDF link.

    Args:
        correction_id: The Check correction ID.
    """
    return await check_api_get(ctx, api_path("corrections", correction_id, "receipt"))


async def get_correction_receipt_download(ctx: Ctx, correction_id: str) -> dict:
    """Get a short-lived presigned URL for the correction receipt PDF.

    Requires get_correction to show non-null "totals" and a generated receipt;
    otherwise the API returns correction_not_previewed. A missing generated file
    is 404. Each call mints a fresh URL with
    download_url, content_type, and expires_at.

    Args:
        correction_id: The Check correction ID.
    """
    return await check_api_get(
        ctx, api_path("corrections", correction_id, "receipt_download")
    )


async def _create_correction_report_run(
    ctx: Ctx, correction_id: str, report: str
) -> dict:
    # Check API requires top-level company with a correction, and a payday range
    # would add that range's payrolls to the report rather than narrow it.
    correction = await check_api_get(ctx, api_path("corrections", correction_id))
    if correction.get("error") is True:
        return correction
    return await check_api_post(
        ctx,
        api_path("report_runs"),
        data={
            "report": report,
            "company": correction["company"],
            "parameters": {"correction": correction_id},
        },
    )


async def create_correction_payroll_journal_run(ctx: Ctx, correction_id: str) -> dict:
    """Start a payroll journal report run for a previewed correction.

    Available any time after preview_correction succeeds (get_correction
    shows "preview.status" as "succeeded"); the report is optional and not a
    step required before approve_correction. Reads the correction for its company,
    then starts a report run covering the correction's payrolls. Poll
    get_report_run until "status" is "completed", then call
    download_report_run for the file. A run on a correction without a succeeded
    preview ends "failed", and the report run gives no reason.

    Args:
        correction_id: The Check correction ID (e.g. "cor_xxxxx").
    """
    return await _create_correction_report_run(ctx, correction_id, "payroll_journal")


async def create_correction_payroll_summary_run(ctx: Ctx, correction_id: str) -> dict:
    """Start a payroll summary report run for a previewed correction.

    Available any time after preview_correction succeeds (get_correction
    shows "preview.status" as "succeeded"); the report is optional and not a
    step required before approve_correction. Reads the correction for its company,
    then starts a report run covering the correction's payrolls. Poll
    get_report_run until "status" is "completed", then call
    download_report_run for the file. A run on a correction without a succeeded
    preview ends "failed", and the report run gives no reason.

    Args:
        correction_id: The Check correction ID (e.g. "cor_xxxxx").
    """
    return await _create_correction_report_run(ctx, correction_id, "payroll_summary")


def register(mcp: FastMCP, *, read_only: bool = False) -> None:
    add_annotated_tool(mcp, list_corrections)
    add_annotated_tool(mcp, get_correction)
    add_annotated_tool(mcp, get_correction_receipt)
    add_annotated_tool(mcp, get_correction_receipt_download)
    if not read_only:
        add_annotated_tool(mcp, create_correction)
        add_annotated_tool(mcp, update_correction)
        add_annotated_tool(mcp, delete_correction)
        add_annotated_tool(mcp, void_payroll)
        add_annotated_tool(mcp, add_payroll_to_correction)
        add_annotated_tool(mcp, add_external_payroll)
        add_annotated_tool(mcp, preview_correction)
        add_annotated_tool(mcp, create_correction_payroll_journal_run)
        add_annotated_tool(mcp, create_correction_payroll_summary_run)
        add_annotated_tool(mcp, approve_correction)
        add_annotated_tool(mcp, reopen_correction)
        add_annotated_tool(mcp, simulate_correction_start_processing)
        add_annotated_tool(mcp, simulate_correction_complete_funding)
        add_annotated_tool(mcp, simulate_correction_fail_funding)
