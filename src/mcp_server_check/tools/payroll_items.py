"""Payroll item tools for the Check API."""

from __future__ import annotations

from typing import Literal

from fastmcp import FastMCP

from mcp_server_check.annotations import add_annotated_tool
from mcp_server_check.helpers import (
    Ctx,
    api_path,
    check_api_delete,
    check_api_get,
    check_api_list,
    check_api_patch,
    check_api_post,
)


async def list_payroll_items(
    ctx: Ctx,
    company: str | None = None,
    employee: str | None = None,
    payroll: str | None = None,
    limit: int = 500,
    ids: list[str] | None = None,
    cursor: str | None = None,
) -> dict:
    """List payroll items, optionally filtered by company, employee, or payroll.

    Args:
        company: Filter to payroll items belonging to this Check company ID (e.g. "com_xxxxx").
        employee: Filter to payroll items for this Check employee ID (e.g. "emp_xxxxx").
        payroll: Filter to payroll items for this Check payroll ID (e.g. "pay_xxxxx").
        limit: Maximum number of results to return (max 500, default 500).
        ids: Filter to specific payroll item IDs.
        cursor: Pagination cursor from a previous response.
    """
    params: dict = {}
    if company is not None:
        params["company"] = company
    if employee is not None:
        params["employee"] = employee
    if payroll is not None:
        params["payroll"] = payroll
    params["limit"] = limit
    if ids:
        params["ids"] = ",".join(ids)
    if cursor:
        params["cursor"] = cursor
    return await check_api_list(ctx, api_path("payroll_items"), params=params or None)


async def get_payroll_item(ctx: Ctx, payroll_item_id: str) -> dict:
    """Get details for a specific payroll item.

    An item on a draft payroll has not been calculated: its taxes and net_pay
    are null, not empty. Read them as item.get("taxes") or [].

    Args:
        payroll_item_id: The Check payroll item ID.
    """
    return await check_api_get(ctx, api_path("payroll_items", payroll_item_id))


async def create_payroll_item(
    ctx: Ctx,
    payroll: str,
    employee: str,
    payment_method: Literal["direct_deposit", "manual", "cash_app"] | None = None,
    earnings: list[dict] | None = None,
    reimbursements: list[dict] | None = None,
    idempotency_key: str | None = None,
) -> dict:
    """Create a new payroll item.

    Args:
        payroll: The Check payroll ID.
        employee: The Check employee ID.
        payment_method: Payment method — "direct_deposit", "manual", or "cash_app"
            (Square only).
        earnings: List of earning dicts. Each requires "workplace" and may include
            "type", "earning_code", "description", "earning_rate", "amount", "hours",
            "piece_units", "metadata", "time_off_balance" (Check time off balance ID,
            e.g. "tob_xxxxx", when spending pto or sick hours from a balance; requires
            "hours" and earning type pto or sick), and "date" (YYYY-MM-DD; the day
            hours are spent when using time off, and must fall within the payroll pay
            period). Requires the provider's time off feature; otherwise those keys are
            rejected.
        reimbursements: List of reimbursement dicts. Each requires "amount" and may
            include "description", "code", "metadata".
        idempotency_key: Sent as the X-Idempotency-Key header to make retries safe.
    """
    body: dict = {"payroll": payroll, "employee": employee}
    if payment_method is not None:
        body["payment_method"] = payment_method
    if earnings is not None:
        body["earnings"] = earnings
    if reimbursements is not None:
        body["reimbursements"] = reimbursements
    return await check_api_post(
        ctx,
        api_path("payroll_items"),
        data=body,
        headers={"X-Idempotency-Key": idempotency_key} if idempotency_key else None,
    )


async def update_payroll_item(
    ctx: Ctx,
    payroll_item_id: str,
    payment_method: Literal["direct_deposit", "manual", "cash_app"] | None = None,
    earnings: list[dict] | None = None,
    reimbursements: list[dict] | None = None,
    benefit_overrides: list[dict] | None = None,
    post_tax_deduction_overrides: list[dict] | None = None,
    pto_balance_hours: float | None = None,
    sick_balance_hours: float | None = None,
    supplemental_tax_calc_method: Literal["flat", "aggregate"] | None = None,
    paper_check_number: str | None = None,
    metadata: dict | None = None,
) -> dict:
    """Update an existing payroll item.

    Args:
        payroll_item_id: The Check payroll item ID.
        payment_method: Payment method — "direct_deposit", "manual", or "cash_app"
            (Square only).
        earnings: List of earning dicts (see create_payroll_item for shape).
        reimbursements: List of reimbursement dicts (see create_payroll_item for shape).
        benefit_overrides: List of benefit override dicts. Each requires "benefit" and
            may include "employee_contribution_amount", "company_contribution_amount".
        post_tax_deduction_overrides: List of post-tax deduction override dicts. Each
            requires "post_tax_deduction" and "amount".
        pto_balance_hours: Employee's remaining PTO hour balance for paystub display.
        sick_balance_hours: Employee's remaining sick hour balance for paystub display.
        supplemental_tax_calc_method: Tax calculation method — "flat" or "aggregate".
        paper_check_number: Check number for printed checks.
        metadata: Arbitrary key-value object stored on the payroll item.
    """
    body: dict = {}
    if payment_method is not None:
        body["payment_method"] = payment_method
    if earnings is not None:
        body["earnings"] = earnings
    if reimbursements is not None:
        body["reimbursements"] = reimbursements
    if benefit_overrides is not None:
        body["benefit_overrides"] = benefit_overrides
    if post_tax_deduction_overrides is not None:
        body["post_tax_deduction_overrides"] = post_tax_deduction_overrides
    if pto_balance_hours is not None:
        body["pto_balance_hours"] = pto_balance_hours
    if sick_balance_hours is not None:
        body["sick_balance_hours"] = sick_balance_hours
    if supplemental_tax_calc_method is not None:
        body["supplemental_tax_calc_method"] = supplemental_tax_calc_method
    if paper_check_number is not None:
        body["paper_check_number"] = paper_check_number
    if metadata is not None:
        body["metadata"] = metadata
    return await check_api_patch(
        ctx, api_path("payroll_items", payroll_item_id), data=body
    )


async def bulk_update_payroll_items(ctx: Ctx, items: list[dict]) -> dict:
    """Update several payroll items in one request.

    The request body is a JSON array with one object per payroll item, not an
    object wrapping an array: the API rejects a dict with "Expected a list of
    items but got type dict". Each object requires "id" (the "itm_*" payroll
    item ID) and takes the same fields as update_payroll_item: payment_method,
    earnings, reimbursements, benefit_overrides, post_tax_deduction_overrides,
    pto_balance_hours, sick_balance_hours, supplemental_tax_calc_method,
    paper_check_number, metadata. Each ID may appear once, and a request holds
    at most 500 items.

    Example::

        await check.bulk_update_payroll_items(items=[
            {"id": "itm_111", "payment_method": "manual"},
            {"id": "itm_222", "earnings": [
                {"type": "regular", "amount": "1000.00", "workplace": "wrk_333"},
            ]},
        ])

    Args:
        items: One update dict per payroll item, each with "id" plus the fields
            to change.
    """
    return await check_api_patch(ctx, api_path("payroll_items"), data=items)


async def delete_payroll_item(ctx: Ctx, payroll_item_id: str) -> dict:
    """Delete a payroll item.

    Args:
        payroll_item_id: The Check payroll item ID.
    """
    return await check_api_delete(ctx, api_path("payroll_items", payroll_item_id))


async def bulk_delete_payroll_items(ctx: Ctx, ids: list[str]) -> dict:
    """Bulk delete payroll items.

    Args:
        ids: List of payroll item IDs to delete.
    """
    params = {"ids": ",".join(ids)}
    return await check_api_delete(ctx, api_path("payroll_items"), params=params)


async def get_payroll_item_paper_check(ctx: Ctx, payroll_item_id: str) -> dict:
    """Get paper check details for a payroll item.

    Args:
        payroll_item_id: The Check payroll item ID.
    """
    return await check_api_get(
        ctx, api_path("payroll_items", payroll_item_id, "paper_check")
    )


async def gross_up_payroll_item(
    ctx: Ctx,
    payroll_item_id: str,
    earnings: list[dict],
    idempotency_key: str | None = None,
) -> dict:
    """Gross up a payroll item earning so take-home pay equals the requested net amount.

    Requires the provider's payroll-item gross-up feature to be enabled. The payroll
    must be off-cycle with apply_benefits and apply_post_tax_deductions both false.

    Args:
        payroll_item_id: The Check payroll item ID (e.g. "itm_xxxxx").
        earnings: Exactly one earning dict. Requires "net_amount" (decimal string,
            minimum "0.01") and "workplace". Identify the earning with "type" or
            "earning_code" (same as update_payroll_item). Only include keys the payroll
            item PATCH accepts for earnings on your API version. Other keys are rejected.
            Omit "amount" and "earning_rate"; gross-up calculates the gross from
            net_amount.
        idempotency_key: Sent as the X-Idempotency-Key header to make retries safe.
    """
    body = {"earnings": earnings}
    return await check_api_post(
        ctx,
        api_path("payroll_items", payroll_item_id, "gross_up"),
        data=body,
        headers={"X-Idempotency-Key": idempotency_key} if idempotency_key else None,
    )


def register(mcp: FastMCP, *, read_only: bool = False) -> None:
    add_annotated_tool(mcp, list_payroll_items)
    add_annotated_tool(mcp, get_payroll_item)
    add_annotated_tool(mcp, get_payroll_item_paper_check)
    if not read_only:
        add_annotated_tool(mcp, create_payroll_item)
        add_annotated_tool(mcp, update_payroll_item)
        add_annotated_tool(mcp, bulk_update_payroll_items)
        add_annotated_tool(mcp, delete_payroll_item)
        add_annotated_tool(mcp, bulk_delete_payroll_items)
        add_annotated_tool(mcp, gross_up_payroll_item)
