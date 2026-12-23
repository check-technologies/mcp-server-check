"""Payroll tools for the Check API."""

from __future__ import annotations

from typing import Literal

from fastmcp import FastMCP

from mcp_server_check.annotations import add_annotated_tool
from mcp_server_check.types import OffCycleOptions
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
    shape_payroll_page,
)

# Query parameters that make API version 2025-01-01 and later inline items and
# contractor payments. Earlier versions inline both regardless; shape_payroll
# removes them unless asked.
_INLINE_PARAMS = {"include_items": "true", "include_contractor_payments": "true"}


async def list_payrolls(
    ctx: Ctx,
    company: str | None = None,
    limit: int | None = None,
    ids: list[str] | None = None,
    cursor: str | None = None,
    type: list[
        Literal[
            "regular", "off_cycle", "amendment", "balancing", "third_party_sick_pay"
        ]
    ]
    | None = None,
    status: Literal[
        "draft", "pending", "processing", "paid", "partially_paid", "failed"
    ]
    | None = None,
    is_void: bool | None = None,
    managed: bool | None = None,
    approved: bool | None = None,
    pay_schedule: str | None = None,
    payday_after: str | None = None,
    payday_before: str | None = None,
    include_items: bool | None = None,
    include_contractor_payments: bool | None = None,
) -> dict:
    """List payrolls, optionally filtered by company.

    Args:
        company: Filter to payrolls belonging to this Check company ID (e.g. "com_xxxxx").
        limit: Maximum number of results to return (default 25). Max 100 when
            items and contractor payments are not inlined; max 25 when either
            is included. A larger value returns a page of the maximum size.
        ids: Filter to specific payroll IDs.
        cursor: Pagination cursor from a previous response.
        type: Filter by payroll type(s) — "regular", "off_cycle", "amendment",
            "balancing", or "third_party_sick_pay". Multiple values are OR'd.
        status: Filter by payroll status — "draft", "pending", "processing", "paid", "partially_paid", or "failed".
        is_void: Filter to void payrolls (true) or non-void payrolls (false).
        managed: Filter by managed status.
        approved: Filter by approval status.
        pay_schedule: Filter by pay schedule ID.
        payday_after: Filter to payrolls with payday on or after this date (YYYY-MM-DD).
        payday_before: Filter to payrolls with payday on or before this date (YYYY-MM-DD).
        include_items: Return payroll items inline for every payroll on the
            page, which can be very large; prefer get_payroll or
            list_payroll_items(payroll=...) for one payroll's items.
        include_contractor_payments: Return contractor payments inline.
    """
    page = await check_api_list(
        ctx,
        api_path("payrolls"),
        params=build_params(
            company=company,
            limit=limit,
            ids=ids,
            cursor=cursor,
            type=type,
            status=status,
            is_void=is_void,
            managed=managed,
            approved=approved,
            pay_schedule=pay_schedule,
            payday_after=payday_after,
            payday_before=payday_before,
            include_items=include_items,
            include_contractor_payments=include_contractor_payments,
        ),
    )
    # Full records (code mode) from a pre-2025-01-01 key inline every item of
    # every payroll; keep counts unless the caller asked for the lists.
    return shape_payroll_page(
        page, include_items=bool(include_items or include_contractor_payments)
    )


async def get_payroll(ctx: Ctx, payroll_id: str, include_items: bool = False) -> dict:
    """Get details for a specific payroll.

    Payroll items and contractor payments are omitted by default. When the API
    inlined them, ``items_count`` and ``contractor_payments_count`` say how many
    there were. For the items themselves, page through
    ``list_payroll_items(payroll=...)``, call ``get_payroll_details``, or pass
    ``include_items=true`` here (every item comes back in one response, which
    can be very large for a big payroll).

    A payroll's status does not say whether its funding wire arrived. A
    wire-funded payroll moves to "processing" on its own schedule and can sit
    there while Check is still waiting for the money. To tell whether a wire
    was received, read the attempt on the payroll's company_cash_requirement
    payment (list_payments with payroll and type): "pending" or "processing"
    means not yet, "paid" means received.

    Args:
        payroll_id: The Check payroll ID (e.g. "pay_xxxxx").
        include_items: Return payroll items and contractor payments inline
            (default false).
    """
    result = await check_api_get(
        ctx,
        api_path("payrolls", payroll_id),
        params=_INLINE_PARAMS if include_items else None,
    )
    return shape_payroll(result, include_items=include_items)


async def create_payroll(
    ctx: Ctx,
    company: str,
    period_start: str,
    period_end: str,
    payday: str,
    type: Literal["regular", "off_cycle"] | None = None,
    processing_period: Literal["four_day", "three_day", "two_day", "one_day"]
    | None = None,
    pay_frequency: Literal[
        "weekly", "biweekly", "semimonthly", "monthly", "quarterly", "annually"
    ]
    | None = None,
    funding_payment_method: Literal["ach", "wire", "wire_drawdown", "square_banking"]
    | None = None,
    pay_schedule: str | None = None,
    off_cycle_options: OffCycleOptions | None = None,
    items: list[dict] | None = None,
    contractor_payments: list[dict] | None = None,
    metadata: dict | None = None,
    bank_account: str | None = None,
    simulation_mode: Literal["automatic", "manual"] | None = None,
    idempotency_key: str | None = None,
) -> dict:
    """Create a new payroll.

    Args:
        company: The Check company ID.
        period_start: Pay period start date (YYYY-MM-DD).
        period_end: Pay period end date (YYYY-MM-DD).
        payday: Payday date (YYYY-MM-DD).
        type: Payroll type — "regular" or "off_cycle" (the API creates no other
            type). Default: "regular".
        processing_period: Processing period — "four_day" (stored as
            "three_day"), "three_day", "two_day", or "one_day".
        pay_frequency: Pay frequency — "weekly", "biweekly", "semimonthly", "monthly",
            "quarterly", or "annually". Default: "biweekly". Omit when passing
            pay_schedule.
        funding_payment_method: Funding method — "ach", "wire", "wire_drawdown"
            (company must be enrolled), or "square_banking" (Square only).
            Default: "ach".
        pay_schedule: ID of the pay schedule this payroll relates to. Pass this or
            pay_frequency, not both: Check API rejects a payroll that sets both
            ("Payroll may not have 'pay_frequency' and 'pay_schedule'"). The
            payroll takes its pay_frequency from the schedule, and payday must
            fall on the schedule.
        off_cycle_options: Off-cycle config dict with keys: force_supplemental_withholding
            (bool), apply_post_tax_deductions (bool). All three are required whenever
            the dict is passed; Check API rejects a partial one. Omit the dict to take
            the defaults, all false.
        items: List of payroll item dicts. Each requires "employee" and may include
            "payment_method", "earnings" (list), "reimbursements" (list),
            "benefit_overrides" (list), "post_tax_deduction_overrides" (list),
            "pto_balance_hours", "sick_balance_hours", "metadata". When set, the
            tool sends ?include_items=true so Check API writes them.
        contractor_payments: List of contractor payment dicts. Each requires "contractor"
            and may include "payment_method", "amount", "reimbursement_amount",
            "workplace", "paper_check_number". When set, the tool sends
            ?include_contractor_payments=true so Check API writes them.
        metadata: Arbitrary key-value object stored on the payroll.
        bank_account: ID of the bank account to fund the payroll.
        simulation_mode: Sandbox only. "automatic" (the default) lets the sandbox
            move the payroll through processing and payment on its own after
            approval. "manual" holds it so you drive each step with
            simulate_start_processing, simulate_complete_funding or
            simulate_fail_funding, simulate_complete_disbursements, and the
            per-payment simulate_complete_payment / simulate_fail_payment tools;
            those simulate tools reject an "automatic" payroll. The field only
            exists for partners with payroll simulation enabled; otherwise it is
            ignored and the payroll shows no simulation_mode.
        idempotency_key: Sent as the X-Idempotency-Key header to make retries safe.

    The response omits inlined items and contractor payments (see get_payroll);
    ``items_count`` confirms how many were written.
    """
    result = await check_api_post(
        ctx,
        api_path("payrolls"),
        data=build_body(
            {
                "company": company,
                "period_start": period_start,
                "period_end": period_end,
                "payday": payday,
            },
            type=type,
            processing_period=processing_period,
            pay_frequency=pay_frequency,
            funding_payment_method=funding_payment_method,
            pay_schedule=pay_schedule,
            off_cycle_options=off_cycle_options,
            items=items,
            contractor_payments=contractor_payments,
            metadata=metadata,
            bank_account=bank_account,
            simulation_mode=simulation_mode,
        ),
        headers={"X-Idempotency-Key": idempotency_key} if idempotency_key else None,
        params=payroll_write_params(items, contractor_payments),
    )
    return shape_payroll(result)


async def update_payroll(
    ctx: Ctx,
    payroll_id: str,
    period_start: str | None = None,
    period_end: str | None = None,
    payday: str | None = None,
    type: Literal["regular", "off_cycle"] | None = None,
    processing_period: Literal["four_day", "three_day", "two_day", "one_day"]
    | None = None,
    pay_frequency: Literal[
        "weekly", "biweekly", "semimonthly", "monthly", "quarterly", "annually"
    ]
    | None = None,
    funding_payment_method: Literal["ach", "wire", "wire_drawdown", "square_banking"]
    | None = None,
    pay_schedule: str | None = None,
    off_cycle_options: OffCycleOptions | None = None,
    items: list[dict] | None = None,
    contractor_payments: list[dict] | None = None,
    metadata: dict | None = None,
    bank_account: str | None = None,
    correction: str | None = None,
    simulation_mode: Literal["automatic", "manual"] | None = None,
) -> dict:
    """Update an existing payroll.

    Args:
        payroll_id: The Check payroll ID.
        period_start: Pay period start date (YYYY-MM-DD).
        period_end: Pay period end date (YYYY-MM-DD).
        payday: Payday date (YYYY-MM-DD).
        type: Payroll type — "regular" or "off_cycle".
        processing_period: Processing period — "four_day" (stored as
            "three_day"), "three_day", "two_day", or "one_day".
        pay_frequency: Pay frequency — "weekly", "biweekly", "semimonthly", "monthly",
            "quarterly", or "annually". Omit when the payroll has or is given a
            pay_schedule.
        funding_payment_method: Funding method — "ach", "wire", "wire_drawdown"
            (company must be enrolled), or "square_banking" (Square only).
        pay_schedule: ID of the pay schedule this payroll relates to. Pass this or
            pay_frequency, not both: Check API rejects a payroll that sets both
            ("Payroll may not have 'pay_frequency' and 'pay_schedule'"). The
            payroll takes its pay_frequency from the schedule, and payday must
            fall on the schedule.
        off_cycle_options: Off-cycle config dict with keys: force_supplemental_withholding
            (bool), apply_post_tax_deductions (bool). All three are required whenever
            the dict is passed; Check API rejects a partial one. Omit the dict to take
            the defaults, all false.
        items: List of payroll item dicts (see create_payroll for shape). When
            set, the tool sends ?include_items=true so Check API writes them.
        contractor_payments: List of contractor payment dicts (see create_payroll
            for shape). When set, the tool sends ?include_contractor_payments=true
            so Check API writes them.
        metadata: Arbitrary key-value object stored on the payroll.
        bank_account: ID of the bank account to fund the payroll.
        correction: Check correction ID (e.g. "cor_xxxxx"). On update, send only to
            restate the payroll's current correction; a different value is rejected.
        simulation_mode: Sandbox only. "automatic" or "manual"; see create_payroll.
            Switch a payroll to "manual" before approving it to step its
            processing and payments with the simulate_* tools.

    The response omits inlined items and contractor payments (see get_payroll).
    """
    result = await check_api_patch(
        ctx,
        api_path("payrolls", payroll_id),
        data=build_body(
            {},
            period_start=period_start,
            period_end=period_end,
            payday=payday,
            type=type,
            processing_period=processing_period,
            pay_frequency=pay_frequency,
            funding_payment_method=funding_payment_method,
            pay_schedule=pay_schedule,
            off_cycle_options=off_cycle_options,
            items=items,
            contractor_payments=contractor_payments,
            metadata=metadata,
            bank_account=bank_account,
            correction=correction,
            simulation_mode=simulation_mode,
        ),
        params=payroll_write_params(items, contractor_payments),
    )
    return shape_payroll(result)


async def delete_payroll(ctx: Ctx, payroll_id: str) -> dict:
    """Delete a payroll.

    Args:
        payroll_id: The Check payroll ID.
    """
    return await check_api_delete(ctx, api_path("payrolls", payroll_id))


async def preview_payroll(
    ctx: Ctx, payroll_id: str, include_items: bool = False
) -> dict:
    """Preview a payroll before approval.

    Returns the payroll with its calculated totals. Per-item previews are
    omitted by default (``items_count`` says how many there are); pass
    ``include_items=true`` for every item's preview inline, or read individual
    items with ``get_payroll_item``.

    Args:
        payroll_id: The Check payroll ID.
        include_items: Return per-item and per-contractor-payment previews
            inline (default false).
    """
    result = await check_api_get(
        ctx,
        api_path("payrolls", payroll_id, "preview"),
        params=_INLINE_PARAMS if include_items else None,
    )
    return shape_payroll(result, include_items=include_items)


async def approve_payroll(
    ctx: Ctx,
    payroll_id: str,
    preview_started_at: str | None = None,
    idempotency_key: str | None = None,
) -> dict:
    """Approve a payroll for processing.

    Args:
        payroll_id: The Check payroll ID.
        preview_started_at: Optional ISO-8601 timestamp from a prior preview
            (e.g. "2019-06-29T18:26:56.848920Z"). When provided, approval
            fails with a ``preview_superseded`` error if the payroll was
            re-previewed after this timestamp.
        idempotency_key: Sent as the X-Idempotency-Key header to make retries safe.
    """
    result = await check_api_post(
        ctx,
        api_path("payrolls", payroll_id, "approve"),
        data=build_body({}, preview_started_at=preview_started_at),
        headers={"X-Idempotency-Key": idempotency_key} if idempotency_key else None,
    )
    return shape_payroll(result)


async def reopen_payroll(ctx: Ctx, payroll_id: str) -> dict:
    """Reopen a previously approved payroll.

    Args:
        payroll_id: The Check payroll ID.
    """
    return shape_payroll(
        await check_api_post(ctx, api_path("payrolls", payroll_id, "reopen"))
    )


async def get_payroll_paper_checks(ctx: Ctx, payroll_id: str) -> dict:
    """Get paper checks for a payroll.

    Args:
        payroll_id: The Check payroll ID.
    """
    return await check_api_get(ctx, api_path("payrolls", payroll_id, "paper_checks"))


async def get_payroll_cash_requirement_report(ctx: Ctx, payroll_id: str) -> dict:
    """Get a cash requirement report for a payroll.

    Args:
        payroll_id: The Check payroll ID.
    """
    return await check_api_get(
        ctx,
        api_path("payrolls", payroll_id, "reports", "cash_requirement"),
    )


async def get_payroll_paper_checks_report(ctx: Ctx, payroll_id: str) -> dict:
    """Get a paper checks report for a payroll.

    Args:
        payroll_id: The Check payroll ID.
    """
    return await check_api_get(
        ctx, api_path("payrolls", payroll_id, "reports", "paper_checks")
    )


async def get_payroll_journal(
    ctx: Ctx,
    payroll_id: str,
    taxable_wages: bool | None = None,
    gross_taxable_wages: bool | None = None,
    contractors: bool | None = None,
    additional_columns: list[str] | None = None,
    group_by: str | None = None,
    always_use_benefit_label: bool | None = None,
) -> dict:
    """Get payroll journal generation status for an approved payroll.

    Poll after create_payroll_journal with the same options until `status` is
    `completed` or `failed`. When `status` is `completed`, `download_url` is a
    short-lived CSV link (about one minute); call this again for a fresh URL.
    Returns 404 when no journal has been started for this payroll with these
    options, or the file expired 30 days after completion.

    Args:
        payroll_id: The Check payroll ID (e.g. "pay_xxxxx").
        taxable_wages: Include taxable wage columns.
        gross_taxable_wages: Include gross taxable wage columns.
        contractors: Include contractor payments.
        additional_columns: Extra columns: "employee.id", "contractor.id", or
            "payroll.id".
        group_by: When set to "workplace", groups rows by workplace.
        always_use_benefit_label: Name benefit columns by benefit type instead
            of benefit description.
    """
    return await check_api_get(
        ctx,
        api_path("payrolls", payroll_id, "journal"),
        params=build_params(
            taxable_wages=taxable_wages,
            gross_taxable_wages=gross_taxable_wages,
            contractors=contractors,
            additional_columns=additional_columns,
            group_by=group_by,
            always_use_benefit_label=always_use_benefit_label,
        ),
    )


async def create_payroll_journal(
    ctx: Ctx,
    payroll_id: str,
    taxable_wages: bool | None = None,
    gross_taxable_wages: bool | None = None,
    contractors: bool | None = None,
    additional_columns: list[str] | None = None,
    group_by: str | None = None,
    always_use_benefit_label: bool | None = None,
) -> dict:
    """Start generating a payroll journal CSV for an approved payroll.

    Returns `generating`, `completed`, or `failed` status. If generation is
    already in progress for the same options, returns that run. Poll
    get_payroll_journal with the same options until terminal. The payroll must
    be approved.

    Args:
        payroll_id: The Check payroll ID (e.g. "pay_xxxxx").
        taxable_wages: Include taxable wage columns.
        gross_taxable_wages: Include gross taxable wage columns.
        contractors: Include contractor payments.
        additional_columns: Extra columns: "employee.id", "contractor.id", or
            "payroll.id".
        group_by: When set to "workplace", groups rows by workplace.
        always_use_benefit_label: Name benefit columns by benefit type instead
            of benefit description.
    """
    return await check_api_post(
        ctx,
        api_path("payrolls", payroll_id, "journal"),
        data=build_body(
            {},
            taxable_wages=taxable_wages,
            gross_taxable_wages=gross_taxable_wages,
            contractors=contractors,
            additional_columns=additional_columns,
            group_by=group_by,
            always_use_benefit_label=always_use_benefit_label,
        ),
    )


# --- Simulation ---


async def simulate_start_processing(ctx: Ctx, payroll_id: str) -> dict:
    """Simulate starting payroll processing (sandbox only).

    Moves an approved, pending payroll to "processing". Only works on a
    payroll whose simulation_mode is "manual" (set it on create_payroll or
    update_payroll before approving); an "automatic" payroll advances on its
    own and this call is rejected with a 400.

    Args:
        payroll_id: The Check payroll ID (e.g. "pay_xxxxx").
    """
    return shape_payroll(
        await check_api_post(
            ctx,
            api_path("payrolls", payroll_id, "simulate", "start_processing"),
        )
    )


async def simulate_complete_funding(ctx: Ctx, payroll_id: str) -> dict:
    """Simulate completing payroll funding (sandbox only).

    Settles the funding debit of a "processing" payroll with simulation_mode
    "manual", so its employee and contractor payments become pending credits.
    From there, simulate_complete_disbursements settles every payment at once,
    or simulate_complete_payment / simulate_fail_payment settle or fail one
    payment at a time.

    Args:
        payroll_id: The Check payroll ID (e.g. "pay_xxxxx").
    """
    return shape_payroll(
        await check_api_post(
            ctx,
            api_path("payrolls", payroll_id, "simulate", "complete_funding"),
        )
    )


async def simulate_fail_funding(ctx: Ctx, payroll_id: str) -> dict:
    """Simulate failing payroll funding (sandbox only).

    Fails the funding debit of a "processing" payroll with simulation_mode
    "manual", moving the payroll to "failed".

    Args:
        payroll_id: The Check payroll ID (e.g. "pay_xxxxx").
    """
    return shape_payroll(
        await check_api_post(
            ctx, api_path("payrolls", payroll_id, "simulate", "fail_funding")
        )
    )


async def simulate_complete_disbursements(ctx: Ctx, payroll_id: str) -> dict:
    """Simulate completing payroll disbursements (sandbox only).

    Settles every outstanding payment of a funded payroll with simulation_mode
    "manual", moving it to "paid". To fail or settle a single employee or
    contractor payment instead, use simulate_fail_payment or
    simulate_complete_payment on that payment.

    Args:
        payroll_id: The Check payroll ID (e.g. "pay_xxxxx").
    """
    return shape_payroll(
        await check_api_post(
            ctx,
            api_path("payrolls", payroll_id, "simulate", "complete_disbursements"),
        )
    )


async def simulate_fulfill_wire_drawdown(ctx: Ctx, payroll_id: str) -> dict:
    """Simulate the employer's bank honoring a wire drawdown (sandbox only).

    Funds a processing wire drawdown payroll with simulation_mode "manual"
    whose drawdown request is still awaiting a response, as if the employer's
    bank wired the amount.

    Args:
        payroll_id: The Check payroll ID (e.g. "pay_xxxxx").
    """
    return shape_payroll(
        await check_api_post(
            ctx,
            api_path("payrolls", payroll_id, "simulate", "fulfill_wire_drawdown"),
        )
    )


async def simulate_refuse_wire_drawdown(ctx: Ctx, payroll_id: str) -> dict:
    """Simulate the employer's bank refusing a wire drawdown (sandbox only).

    Fails a processing wire drawdown payroll with simulation_mode "manual"
    whose drawdown request is still awaiting a response.

    Args:
        payroll_id: The Check payroll ID (e.g. "pay_xxxxx").
    """
    return shape_payroll(
        await check_api_post(
            ctx,
            api_path("payrolls", payroll_id, "simulate", "refuse_wire_drawdown"),
        )
    )


async def simulate_time_out_wire_drawdown(ctx: Ctx, payroll_id: str) -> dict:
    """Simulate a wire drawdown request timing out unanswered (sandbox only).

    Fails a processing wire drawdown payroll with simulation_mode "manual"
    when its drawdown request is still awaiting a response.

    Args:
        payroll_id: The Check payroll ID (e.g. "pay_xxxxx").
    """
    return shape_payroll(
        await check_api_post(
            ctx,
            api_path("payrolls", payroll_id, "simulate", "time_out_wire_drawdown"),
        )
    )


def register(mcp: FastMCP, *, read_only: bool = False) -> None:
    add_annotated_tool(mcp, list_payrolls)
    add_annotated_tool(mcp, get_payroll)
    add_annotated_tool(mcp, preview_payroll)
    add_annotated_tool(mcp, get_payroll_paper_checks)
    add_annotated_tool(mcp, get_payroll_cash_requirement_report)
    add_annotated_tool(mcp, get_payroll_paper_checks_report)
    add_annotated_tool(mcp, get_payroll_journal)
    if not read_only:
        add_annotated_tool(mcp, create_payroll)
        add_annotated_tool(mcp, update_payroll)
        add_annotated_tool(mcp, delete_payroll)
        add_annotated_tool(mcp, approve_payroll)
        add_annotated_tool(mcp, create_payroll_journal)
        add_annotated_tool(mcp, reopen_payroll)
        add_annotated_tool(mcp, simulate_start_processing)
        add_annotated_tool(mcp, simulate_complete_funding)
        add_annotated_tool(mcp, simulate_fail_funding)
        add_annotated_tool(mcp, simulate_complete_disbursements)
        add_annotated_tool(mcp, simulate_fulfill_wire_drawdown)
        add_annotated_tool(mcp, simulate_refuse_wire_drawdown)
        add_annotated_tool(mcp, simulate_time_out_wire_drawdown)
