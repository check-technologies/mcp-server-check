"""Payment tools for the Check API."""

from __future__ import annotations

import uuid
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


async def list_payments(
    ctx: Ctx,
    company: str | None = None,
    payroll: str | None = None,
    payroll_item: str | None = None,
    contractor_payment: str | None = None,
    direction: Literal["credit", "debit"] | None = None,
    amount_min: str | None = None,
    amount_max: str | None = None,
    type: Literal[
        "company_cash_requirement",
        "employee_net_pay",
        "net_pay_refund",
        "collection",
        "refund",
    ]
    | None = None,
    completion_date_after: str | None = None,
    completion_date_before: str | None = None,
    parent_id: list[str] | None = None,
    limit: int | None = None,
    cursor: str | None = None,
) -> dict:
    """List payments with optional filters.

    A payment's status is its current state, not its history. A payment that
    shows "paid" may still have had an earlier attempt returned (for example
    an ACH R01) and then a retry that settled; a company funding debit can
    look clean here and still have bounced once. When the question is
    whether anything was returned, bounced, or retried, read
    list_payment_attempts for each payment (or get_payment, which includes
    the attempts) rather than filtering this list on status.

    Filtering by company alone is slow for a company with a long payment
    history: several seconds for a small page, and a page of 100 can outrun
    a run_code program's time limit. Filter by payroll or parent_id when you
    know them, keep the limit small, and do not fan out over many companies
    in one program.

    Args:
        company: Filter to payments belonging to this Check company ID (e.g. "com_xxxxx").
        payroll: Filter by payroll ID (e.g. "pay_xxxxx").
        payroll_item: Filter by payroll item ID (e.g. "itm_xxxxx").
        contractor_payment: Filter by contractor payment ID (e.g. "cpa_xxxxx").
        direction: Filter by payment direction: "credit" or "debit".
        amount_min: Minimum payment amount (payments where amount >= this value).
        amount_max: Maximum payment amount (payments where amount <= this value).
        type: Filter by payment type: "company_cash_requirement", "employee_net_pay", "net_pay_refund", "collection", or "refund".
        completion_date_after: Filter to payments with completion date on or after this date (YYYY-MM-DD).
        completion_date_before: Filter to payments with completion date on or before this date (YYYY-MM-DD).
        parent_id: Filter to payments whose parent_id matches (e.g. "pay_xxxxx",
            "itm_xxxxx", "cpa_xxxxx", or "cor_xxxxx" for correction parents when
            your account has the corrections API). Multiple values are OR'd (max
            100 per request).
        limit: Maximum number of results to return (default 25, max 100).
        cursor: Pagination cursor.
    """
    return await check_api_list(
        ctx,
        api_path("payments"),
        params=build_params(
            company=company,
            payroll=payroll,
            payroll_item=payroll_item,
            contractor_payment=contractor_payment,
            direction=direction,
            amount_min=amount_min,
            amount_max=amount_max,
            type=type,
            completion_date_after=completion_date_after,
            completion_date_before=completion_date_before,
            parent_id=parent_id,
            limit=limit,
            cursor=cursor,
        ),
    )


async def get_payment(ctx: Ctx, payment_id: str) -> dict:
    """Get details for a specific payment, including its attempts.

    The attempts are the payment's history: a "paid" payment whose first
    attempt failed with a return code (R01 insufficient funds, R03 no
    account, ...) was returned and then retried. Report the return and the
    retry, not just the final status, when the user asks whether a payment
    bounced or what happened to it.

    No field says when money arrived. An attempt's created_at is when Check
    opened it: for a wire-funded payroll that is approval, while Check is
    still waiting for the wire, so it is not the time the wire was received.
    A "paid" attempt means the money has arrived by now, not when. Do not
    state a receipt time, or a deposit time worked out from wire cutoffs,
    from these fields; say the wire is received, that the record has no
    arrival time, and ask the user when it landed on their side.

    Args:
        payment_id: The Check payment ID.
    """
    return await check_api_get(ctx, api_path("payments", payment_id))


async def list_payment_attempts(
    ctx: Ctx,
    payment: str,
    limit: int | None = None,
    cursor: str | None = None,
) -> dict:
    """List payment attempts for a payment, oldest first.

    This is where returns live. Each attempt has its own status and, when it
    failed, the ACH return code and reason. A payment with a failed attempt
    followed by a paid one was returned and successfully retried; a payment
    with only a failed attempt is still unfunded.

    An attempt's created_at is when Check opened the attempt, not when money
    moved. A wire attempt is created at payroll approval and turns "paid"
    when the wire is received, which can be days later; the API exposes no
    time for that. Never report created_at as the time a wire arrived.

    Args:
        payment: The Check payment ID.
        limit: Maximum number of results to return.
        cursor: Pagination cursor.
    """
    return await check_api_list(
        ctx,
        api_path("payment_attempts"),
        params=build_params(payment=payment, limit=limit, cursor=cursor),
    )


async def get_payment_attempt(ctx: Ctx, payment_attempt_id: str) -> dict:
    """Get one payment attempt by its ID (pya_...).

    Use this when someone hands you a pya_ ID, for example a wire they say
    they sent: the attempt's status answers whether the money arrived
    ("pending" or "processing" means Check is still waiting, "paid" means
    received, "failed" carries failure_code). For a wire, wire_details gives
    the account and the exact amount Check expects.

    The attempt does not name its payment or payroll, and its created_at is
    when Check opened it (for a wire, at approval), not when money arrived.

    Args:
        payment_attempt_id: The Check payment attempt ID (e.g. "pya_xxxxx").
    """
    return await check_api_get(ctx, api_path("payment_attempts", payment_attempt_id))


async def retry_payment(
    ctx: Ctx,
    payment_id: str,
    bank_account: str | None = None,
    payment_type: Literal["ach", "instant", "wire", "wire_drawdown"] | None = None,
) -> dict:
    """Retry a failed payment.

    A failed credit to an employee or contractor can only be retried to a
    different bank account: add one for the worker (create_bank_account),
    then pass it as bank_account. Retrying without it fails with "Cannot retry
    a failed credit payment without a new bank account." A failed funding
    debit can be retried as is, as a wire with payment_type "wire", or on a
    wire drawdown payroll's funding payment with payment_type "wire_drawdown"
    to resend the drawdown request. Do not pass bank_account together with
    payment_type "wire" or "wire_drawdown".

    Args:
        payment_id: The Check payment ID (e.g. "pyt_xxxxx").
        bank_account: Bank account ID (e.g. "bnk_xxxxx") to send the retry to.
            Required for a failed credit; must belong to the same worker.
        payment_type: Rail for the retry: "ach", "instant", "wire", or
            "wire_drawdown".
    """
    return await check_api_post(
        ctx,
        api_path("payments", payment_id, "retry"),
        data=build_body({}, bank_account=bank_account, payment_type=payment_type)
        or None,
    )


async def refund_payment(ctx: Ctx, payment_id: str) -> dict:
    """Refund a payment.

    Args:
        payment_id: The Check payment ID.
    """
    return await check_api_post(ctx, api_path("payments", payment_id, "refund"))


# --- Sandbox simulation ---


async def simulate_complete_payment(ctx: Ctx, payment_id: str) -> dict:
    """Simulate one payment settling (sandbox only).

    Settles a single pending employee, contractor, or funding payment on a
    payroll whose simulation_mode is "manual", leaving the payroll's other
    payments untouched. The payment must be pending. Returns
    ``{"success": true}``; read the payment back with get_payment.

    Args:
        payment_id: The Check payment ID (e.g. "pyt_xxxxx"). Find a worker's
            credit with list_payments: the one whose parent is their payroll
            item or contractor payment.
    """
    return await check_api_post(
        ctx, api_path("payments", payment_id, "simulate", "complete")
    )


async def simulate_fail_payment(ctx: Ctx, payment_id: str) -> dict:
    """Simulate one payment failing (sandbox only).

    Fails a single pending payment on a payroll whose simulation_mode is
    "manual": the payment and its payroll item or contractor payment move to
    "failed" with ``can_retry`` true, and the payroll becomes "partially_paid"
    once its other payments settle. This is the explicit replacement for the
    "Barry BadAccount" sentinel. Returns ``{"success": true}``. To retry, add
    a new bank account for the worker and call retry_payment with it.

    Args:
        payment_id: The Check payment ID (e.g. "pyt_xxxxx").
    """
    return await check_api_post(
        ctx, api_path("payments", payment_id, "simulate", "fail")
    )


async def cancel_payment(ctx: Ctx, payment_id: str) -> dict:
    """Cancel a payment.

    Args:
        payment_id: The Check payment ID.
    """
    return await check_api_post(ctx, api_path("payments", payment_id, "cancel"))


async def reverse_payment(
    ctx: Ctx,
    payment_id: str,
    reason: Literal["duplicate", "incorrect_amount", "incorrect_receiving_account"],
    idempotency_key: str | None = None,
) -> dict:
    """Reverse a completed payout payment.

    Requires the corrections API for your Check account. Use GET payment to read
    can_reverse and reversal_deadline before calling.

    Args:
        payment_id: The Check payment ID (e.g. "pyt_xxxxx").
        reason: Why the payout is being reversed — "duplicate",
            "incorrect_amount", or "incorrect_receiving_account".
        idempotency_key: Sent as the X-Idempotency-Key header to make retries safe.
            The Check API requires one for this action; a random key is
            generated when omitted.
    """
    return await check_api_post(
        ctx,
        api_path("payments", payment_id, "reverse"),
        data={"reason": reason},
        headers={"X-Idempotency-Key": idempotency_key or str(uuid.uuid4())},
    )


def register(mcp: FastMCP, *, read_only: bool = False) -> None:
    add_annotated_tool(mcp, list_payments)
    add_annotated_tool(mcp, get_payment)
    add_annotated_tool(mcp, list_payment_attempts)
    add_annotated_tool(mcp, get_payment_attempt)
    if not read_only:
        add_annotated_tool(mcp, retry_payment)
        add_annotated_tool(mcp, refund_payment)
        add_annotated_tool(mcp, cancel_payment)
        add_annotated_tool(mcp, reverse_payment)
        add_annotated_tool(mcp, simulate_complete_payment)
        add_annotated_tool(mcp, simulate_fail_payment)
