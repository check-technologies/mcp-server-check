"""External payroll tools for the Check API."""

from __future__ import annotations

from typing import Literal

from fastmcp import FastMCP

from mcp_server_check.annotations import add_annotated_tool
from mcp_server_check.helpers import (
    Ctx,
    api_path,
    build_params,
    check_api_delete,
    check_api_get,
    check_api_list,
    check_api_patch,
    check_api_post,
    shape_payroll,
)


async def list_external_payrolls(
    ctx: Ctx,
    company: str | None = None,
    limit: int | None = None,
    ids: list[str] | None = None,
    cursor: str | None = None,
    pay_schedule: str | None = None,
    include_items: bool = False,
) -> dict:
    """List external payrolls, optionally filtered by company.

    Line items are omitted by default (the API would include every item of
    every payroll otherwise, which is slow for large companies and very large
    in context). Use get_external_payroll for one payroll's items, or pass
    include_items=true to get them inline for the whole page.

    Args:
        company: Filter to external payrolls belonging to this Check company ID (e.g. "com_xxxxx").
        limit: Maximum number of results to return (default 25, max 25; a larger value still returns 25).
        ids: Filter to specific external payroll IDs.
        cursor: Pagination cursor from a previous response.
        pay_schedule: Filter by pay schedule ID.
        include_items: Return each payroll's line items and contractor payments
            inline (default false).
    """
    params: dict = {}
    if company is not None:
        params["company"] = company
    if limit is not None:
        params["limit"] = limit
    if ids:
        params["ids"] = ",".join(ids)
    if cursor:
        params["cursor"] = cursor
    if pay_schedule is not None:
        params["pay_schedule"] = pay_schedule
    params["include_items"] = str(include_items).lower()
    return await check_api_list(ctx, api_path("external_payrolls"), params=params)


async def get_external_payroll(
    ctx: Ctx, payroll_id: str, include_items: bool = False
) -> dict:
    """Get details for a specific external payroll.

    The API always inlines the payroll's items and contractor payments; by
    default this tool replaces them with ``items_count`` and
    ``contractor_payments_count``. Pass ``include_items=true`` to get them.

    Args:
        payroll_id: The Check external payroll ID.
        include_items: Return line items and contractor payments inline
            (default false).
    """
    result = await check_api_get(ctx, api_path("external_payrolls", payroll_id))
    return shape_payroll(result, include_items=include_items)


async def create_external_payroll(
    ctx: Ctx,
    company: str,
    period_start: str,
    period_end: str,
    payday: str,
    pay_frequency: Literal[
        "weekly", "biweekly", "semimonthly", "monthly", "quarterly", "annually"
    ]
    | None = None,
    items: list[dict] | None = None,
    contractor_payments: list[dict] | None = None,
    type: Literal["regular", "third_party_sick_pay"] | None = None,
    idempotency_key: str | None = None,
) -> dict:
    """Create a new external payroll.

    Args:
        company: The Check company ID.
        period_start: Pay period start date (YYYY-MM-DD).
        period_end: Pay period end date (YYYY-MM-DD).
        payday: Payday date (YYYY-MM-DD).
        pay_frequency: Frequency at which the external payroll was paid.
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
            Third-party sick pay is created here only before the company has
            run a payroll on Check, with a payday before today; approve it
            with approve_external_payroll. Once the company has run a payroll
            on Check, add it to a correction with add_external_payroll instead.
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
    body: dict = {
        "company": company,
        "period_start": period_start,
        "period_end": period_end,
        "payday": payday,
    }
    if pay_frequency is not None:
        body["pay_frequency"] = pay_frequency
    if items is not None:
        body["items"] = items
    if contractor_payments is not None:
        body["contractor_payments"] = contractor_payments
    if type is not None:
        body["type"] = type
    result = await check_api_post(
        ctx,
        api_path("external_payrolls"),
        data=body,
        headers={"X-Idempotency-Key": idempotency_key} if idempotency_key else None,
    )
    return shape_payroll(result)


async def update_external_payroll(
    ctx: Ctx,
    payroll_id: str,
    period_start: str | None = None,
    period_end: str | None = None,
    payday: str | None = None,
    pay_frequency: Literal[
        "weekly", "biweekly", "semimonthly", "monthly", "quarterly", "annually"
    ]
    | None = None,
    items: list[dict] | None = None,
    contractor_payments: list[dict] | None = None,
) -> dict:
    """Update an existing external payroll.

    Args:
        payroll_id: The Check external payroll ID.
        period_start: Pay period start date (YYYY-MM-DD).
        period_end: Pay period end date (YYYY-MM-DD).
        payday: Payday date (YYYY-MM-DD). For third_party_sick_pay payrolls,
            any past payday is allowed, including on or after the company's
            start_date (get_company).
        pay_frequency: Frequency at which the external payroll was paid.
        items: List of external payroll item dicts (see create_external_payroll).
        contractor_payments: List of contractor payment dicts (see create_external_payroll).

    The response omits the inlined items and contractor payments (see
    get_external_payroll).
    """
    body: dict = {}
    if period_start is not None:
        body["period_start"] = period_start
    if period_end is not None:
        body["period_end"] = period_end
    if payday is not None:
        body["payday"] = payday
    if pay_frequency is not None:
        body["pay_frequency"] = pay_frequency
    if items is not None:
        body["items"] = items
    if contractor_payments is not None:
        body["contractor_payments"] = contractor_payments
    result = await check_api_patch(
        ctx, api_path("external_payrolls", payroll_id), data=body
    )
    return shape_payroll(result)


async def delete_external_payroll(ctx: Ctx, payroll_id: str) -> dict:
    """Delete an external payroll.

    Args:
        payroll_id: The Check external payroll ID.
    """
    return await check_api_delete(ctx, api_path("external_payrolls", payroll_id))


async def approve_external_payroll(
    ctx: Ctx, payroll_id: str, idempotency_key: str | None = None
) -> dict:
    """Approve an external payroll.

    Args:
        payroll_id: The Check external payroll ID.
        idempotency_key: Sent as the X-Idempotency-Key header to make retries safe.
    """
    result = await check_api_post(
        ctx,
        api_path("external_payrolls", payroll_id, "approve"),
        headers={"X-Idempotency-Key": idempotency_key} if idempotency_key else None,
    )
    return shape_payroll(result)


async def reopen_external_payroll(ctx: Ctx, payroll_id: str) -> dict:
    """Reopen an external payroll.

    Args:
        payroll_id: The Check external payroll ID.
    """
    return shape_payroll(
        await check_api_post(ctx, api_path("external_payrolls", payroll_id, "reopen"))
    )


async def preview_external_payroll(
    ctx: Ctx,
    external_payroll_id: str,
    include_items: bool = False,
    item: list[str] | None = None,
) -> dict:
    """Preview an external payroll synchronously.

    On API versions before 2026-10-01, computes the preview inline and returns
    the preview totals (and optionally per-item previews). On 2026-10-01 and
    later, GET is not allowed — use start_external_payroll_preview instead and
    poll get_external_payroll until ``preview.status`` is ``succeeded`` or
    ``failed``.

    Per-item previews are omitted by default (``items_count`` says how many
    there are); pass ``include_items=true`` to get them inline.

    Args:
        external_payroll_id: The Check external payroll ID.
        include_items: Return per-item and per-contractor-payment previews
            inline (default false).
        item: Limit the preview to specific external payroll item IDs (repeat
            for multiple items). Not supported for async preview on 2026-10-01+.
    """
    result = await check_api_get(
        ctx,
        api_path("external_payrolls", external_payroll_id, "preview"),
        params=build_params(item=item),
    )
    return shape_payroll(result, include_items=include_items)


async def start_external_payroll_preview(
    ctx: Ctx,
    external_payroll_id: str,
    idempotency_key: str,
    include_items: bool = False,
) -> dict:
    """Start an asynchronous external payroll preview (API 2026-10-01+).

    Starts payroll calculation in the background. The response matches
    get_external_payroll and includes ``preview.status`` ``calculating``. Poll
    get_external_payroll until ``preview.status`` is ``succeeded`` or
    ``failed`` (see ``preview.messages`` on failure). Partial per-item preview
    is not supported.

    Args:
        external_payroll_id: The Check external payroll ID.
        idempotency_key: Sent as the X-Idempotency-Key header (required).
        include_items: Return line items and contractor payments inline on the
            response (default false).
    """
    result = await check_api_post(
        ctx,
        api_path("external_payrolls", external_payroll_id, "preview"),
        headers={"X-Idempotency-Key": idempotency_key},
    )
    return shape_payroll(result, include_items=include_items)


def register(mcp: FastMCP, *, read_only: bool = False) -> None:
    add_annotated_tool(mcp, list_external_payrolls)
    add_annotated_tool(mcp, get_external_payroll)
    add_annotated_tool(mcp, preview_external_payroll)
    if not read_only:
        add_annotated_tool(mcp, create_external_payroll)
        add_annotated_tool(mcp, update_external_payroll)
        add_annotated_tool(mcp, delete_external_payroll)
        add_annotated_tool(mcp, approve_external_payroll)
        add_annotated_tool(mcp, reopen_external_payroll)
        add_annotated_tool(mcp, start_external_payroll_preview)
