"""Workflow-level composite tools for common multi-step operations.

These tools compose multiple API calls server-side, saving the LLM
3-4 round-trips per operation.
"""

from __future__ import annotations

import asyncio
from collections.abc import Coroutine
from datetime import date, datetime
from typing import Any

from fastmcp import FastMCP

from mcp_server_check import wire_timing
from mcp_server_check.annotations import add_annotated_tool
from mcp_server_check.tools.employees import EMPLOYEE_LIST_REPRESENTATION
from mcp_server_check.helpers import (
    Ctx,
    api_path,
    check_api_get,
    check_api_list,
    shape_payroll,
    shape_payroll_page,
)


async def _gather_named(
    calls: dict[str, Coroutine[Any, Any, Any]],
) -> dict[str, Any]:
    """Run named coroutines concurrently, returning {name: result}.

    Python 3.10-compatible alternative to asyncio.TaskGroup.
    """
    keys = list(calls.keys())
    results = await asyncio.gather(*calls.values())
    return dict(zip(keys, results))


async def get_company_overview(
    ctx: Ctx,
    company_id: str,
    include_employees: bool = True,
    include_payrolls: bool = True,
    include_bank_accounts: bool = True,
    employee_limit: int = 10,
    payroll_limit: int = 5,
) -> dict:
    """Get a comprehensive overview of a company in a single call.

    Returns the company details along with its employees, recent payrolls,
    and bank accounts. This replaces 4 separate API calls.

    Args:
        company_id: The Check company ID (e.g. "com_xxxxx").
        include_employees: Include the company's employees (default true).
        include_payrolls: Include recent payrolls (default true).
        include_bank_accounts: Include bank accounts (default true).
        employee_limit: Max employees to return (default 10).
        payroll_limit: Max payrolls to return (default 5).

    Returns:
        A dict with one key per piece, not a company record: "company" (the
        full company, with start_date and pay_frequency), "employees",
        "payrolls" and "bank_accounts". The last three are list pages,
        {"results": [...], "result_count", "next_cursor"}: full records in a
        run_code program, list summaries elsewhere (an employee summary has
        id, first_name, last_name, email, status, start_date).
        Read overview["employees"]["results"]; iterating overview["employees"]
        itself yields its key names.
    """
    calls: dict[str, Coroutine[Any, Any, Any]] = {
        "company": check_api_get(ctx, api_path("companies", company_id)),
    }
    if include_employees:
        calls["employees"] = check_api_list(
            ctx,
            api_path("employees"),
            params={
                "company": company_id,
                "limit": employee_limit,
                "representation": EMPLOYEE_LIST_REPRESENTATION,
            },
        )
    if include_payrolls:
        calls["payrolls"] = check_api_list(
            ctx,
            api_path("payrolls"),
            params={"company": company_id, "limit": payroll_limit},
        )
    if include_bank_accounts:
        calls["bank_accounts"] = check_api_list(
            ctx,
            api_path("bank_accounts"),
            params={"company": company_id},
        )

    overview = await _gather_named(calls)
    if "payrolls" in overview:
        overview["payrolls"] = shape_payroll_page(overview["payrolls"])
    return overview


async def get_employee_snapshot(
    ctx: Ctx,
    employee_id: str,
    include_tax_params: bool = True,
    include_paystubs: bool = True,
    paystub_limit: int = 5,
) -> dict:
    """Get a comprehensive snapshot of an employee in a single call.

    Returns employee details along with their tax parameters and recent
    paystubs. This replaces 3 separate API calls.

    Args:
        employee_id: The Check employee ID (e.g. "emp_xxxxx").
        include_tax_params: Include employee tax parameters (default true).
        include_paystubs: Include recent paystubs (default true).
        paystub_limit: Max paystubs to return (default 5).

    Returns:
        A dict with "employee" (the full employee record: first_name,
        last_name, workplaces as a list of wrk_ IDs, primary_workplace,
        residence, start_date, ...), "tax_params" (the employee tax params
        object) and "paystubs" (a list page, {"results": [...]}). The
        employee's fields are under snapshot["employee"], not at the top.
    """
    calls: dict[str, Coroutine[Any, Any, Any]] = {
        "employee": check_api_get(ctx, api_path("employees", employee_id)),
    }
    if include_tax_params:
        calls["tax_params"] = check_api_get(
            ctx, api_path("employee_tax_params", employee_id)
        )
    if include_paystubs:
        calls["paystubs"] = check_api_list(
            ctx,
            api_path("employees", employee_id, "paystubs"),
            params={"limit": paystub_limit},
        )

    return await _gather_named(calls)


async def diagnose_payment(
    ctx: Ctx,
    payment_id: str,
) -> dict:
    """Get a diagnostic view of a payment with its attempts and related payroll item.

    Useful for debugging failed or stuck payments. Returns the payment,
    its payment attempts, and (if linked) the originating payroll item.
    This replaces 3 separate API calls.

    Args:
        payment_id: The Check payment ID (e.g. "pyt_xxxxx").

    Returns:
        A dict with "payment" (the full payment), "payment_attempts" (a list
        page, {"results": [...]}) and, when the payment funds a payroll
        item, "payroll_item" (the full item).
    """
    fetched = await _gather_named(
        {
            "payment": check_api_get(ctx, api_path("payments", payment_id)),
            "payment_attempts": check_api_list(
                ctx, api_path("payment_attempts"), params={"payment": payment_id}
            ),
        }
    )

    payment = fetched["payment"]
    result: dict = {
        "payment": payment,
        "payment_attempts": fetched["payment_attempts"],
    }

    payroll_item_id = None
    if isinstance(payment, dict) and "error" not in payment:
        payroll_item_id = payment.get("payroll_item")
    if payroll_item_id:
        result["payroll_item"] = await check_api_get(
            ctx, api_path("payroll_items", payroll_item_id)
        )

    return result


async def get_payroll_details(
    ctx: Ctx,
    payroll_id: str,
    include_items: bool = True,
    include_contractor_payments: bool = True,
    item_limit: int = 50,
) -> dict:
    """Get a complete view of a payroll with its items and contractor payments.

    Returns the payroll details along with all payroll items (employee pay stubs)
    and contractor payments in a single call. This replaces 3 separate API calls.
    Items and contractor payments come from their paginated list endpoints,
    capped by ``item_limit``; any copies the API inlined on the payroll itself
    are replaced with ``items_count`` / ``contractor_payments_count``.

    Args:
        payroll_id: The Check payroll ID (e.g. "pay_xxxxx").
        include_items: Include payroll items / employee stubs (default true).
        include_contractor_payments: Include contractor payments (default true).
        item_limit: Max payroll items to return (default 50).

    Returns:
        A dict with "payroll" (the payroll; its inlined items are replaced by
        items_count), "payroll_items" (a list page, {"results": [...]}, each a
        full item with earnings, taxes, benefits, net_pay) and
        "contractor_payments" (a list page).
    """
    calls: dict[str, Coroutine[Any, Any, Any]] = {
        "payroll": check_api_get(ctx, api_path("payrolls", payroll_id)),
    }
    if include_items:
        calls["payroll_items"] = check_api_list(
            ctx,
            api_path("payroll_items"),
            params={"payroll": payroll_id, "limit": item_limit},
        )
    if include_contractor_payments:
        calls["contractor_payments"] = check_api_list(
            ctx,
            api_path("contractor_payments"),
            params={"payroll": payroll_id},
        )

    result = await _gather_named(calls)
    result["payroll"] = shape_payroll(result["payroll"])
    return result


_MAX_PAYMENT_PAGES = 20


def _now() -> datetime:
    """The current time in ET; a seam for tests."""
    return datetime.now(wire_timing.ET)


def _parse_received_at(value: str) -> datetime:
    """Parse an ISO time; one without an offset is read as ET."""
    moment = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=wire_timing.ET)
    return moment


def _attempt_view(attempt: dict) -> dict:
    keys = (
        "id",
        "status",
        "payment_method",
        "created_at",
        "expected_completion_date",
        "failure_code",
    )
    return {k: attempt.get(k) for k in keys if k in attempt}


def _latest_attempt(payment: dict) -> dict | None:
    attempts = [a for a in payment.get("payment_attempts") or [] if isinstance(a, dict)]
    if not attempts:
        return None
    return max(attempts, key=lambda a: a.get("created_at") or "")


async def _payroll_payments(ctx: Ctx, payroll_id: str) -> list[dict] | dict:
    """Every payment on a payroll, full records, following the cursor."""
    payments: list[dict] = []
    cursor = None
    for _ in range(_MAX_PAYMENT_PAGES):
        params: dict[str, Any] = {"payroll": payroll_id, "limit": 100}
        if cursor:
            params["cursor"] = cursor
        page = await check_api_list(
            ctx, api_path("payments"), params=params, summarize=False
        )
        if "error" in page:
            return page
        payments.extend(page["results"])
        cursor = page.get("next_cursor")
        if not cursor:
            break
    return payments


def _deposit_timing(
    payday: date, now: datetime, received: bool | None, received_at: str | None
) -> dict:
    deadline = wire_timing.cutoffs(payday)
    rules = {
        "prior_day_cutoff": deadline["prior_day"].isoformat(),
        "prior_day_cutoff_label": wire_timing.label(deadline["prior_day"]),
        "payday_cutoff": deadline["payday"].isoformat(),
        "payday_cutoff_label": wire_timing.label(deadline["payday"]),
    }
    if received_at:
        return {
            "basis": "wire_received_at",
            **rules,
            **wire_timing.settlement(payday, _parse_received_at(received_at)),
        }
    if received:
        return {
            "basis": "received_time_unknown",
            **rules,
            "explanation": (
                "The wire has been received, but the API records no time it "
                "arrived, so which cutoff it met cannot be read from Check's "
                "data. Do not infer it from created_at or approval time. Use "
                "employee_payments for the dates on record, or ask when the "
                "wire landed and call again with wire_received_at."
            ),
        }
    return {
        "basis": "not_yet_received",
        **rules,
        "scenarios": wire_timing.scenarios(payday, now),
    }


async def get_wire_funding_status(
    ctx: Ctx,
    payroll_id: str | None = None,
    payday: str | None = None,
    wire_received_at: str | None = None,
) -> dict:
    """Whether a payroll's funding wire arrived, and when employees get paid.

    Use this for any wire timing question instead of working out the cutoffs
    yourself: "was the wire received?", "when will employees be paid?", "if
    the wire lands at 4:30 PM today, when do deposits go out?". It applies
    Check's wire rules in code, in ET, on business days (weekdays that are
    not Federal Reserve holidays):

    - received by 11:59 PM ET the day before payday: payments settle by
      8:30 AM ET on payday;
    - received on or after payday, by 4 PM ET on a business day: by 6 PM ET
      that day;
    - received later than that, or on a non-business day: by 8:30 AM ET the
      next business day.

    The rules are the same for a wire that retries a failed payroll. A single
    payment over $1,000,000 can't settle the same day; it settles the next
    business day.

    With payroll_id it reads the payroll and all its payments. The wire
    counts as received when the company_cash_requirement payment is paid.
    The API has no time the wire arrived, so for a received wire the
    settlement window is only computed when you pass wire_received_at (from
    the user); otherwise employee_payments gives the dates on record. Without
    payroll_id, pass payday (and wire_received_at for a "what if").

    Args:
        payroll_id: The Check payroll ID (e.g. "pay_xxxxx").
        payday: Payday as YYYY-MM-DD, when there is no payroll_id. Ignored
            when payroll_id is given.
        wire_received_at: When the wire arrived or would arrive, as an ISO
            date-time (e.g. "2026-11-27T09:48"); a time without an offset is
            read as ET.

    Returns:
        A dict with "now" (the current ET time) and "deposit_timing": its
        "basis" is "wire_received_at", "received_time_unknown" or
        "not_yet_received"; it carries both cutoffs (with *_label forms to
        quote), then either "settles_by" with "explanation", or
        "scenarios", one per outcome still possible. With payroll_id it
        also has "payroll" (id, payday, status, funding_payment_method),
        "funding" (the company_cash_requirement payments with their attempts,
        "wire_received", "funded_by_wire") and "employee_payments" (counts of
        credit payments by status and expected_completion_date).
    """
    now = _now()
    result: dict[str, Any] = {"now": now.isoformat()}

    if not payroll_id:
        if not payday:
            return {"error": True, "detail": "Pass payroll_id, or payday."}
        result["deposit_timing"] = _deposit_timing(
            date.fromisoformat(payday), now, None, wire_received_at
        )
        return result

    fetched = await _gather_named(
        {
            "payroll": check_api_get(ctx, api_path("payrolls", payroll_id)),
            "payments": _payroll_payments(ctx, payroll_id),
        }
    )
    payroll, payments = fetched["payroll"], fetched["payments"]
    if "error" in payroll:
        return payroll
    if isinstance(payments, dict):
        return payments

    result["payroll"] = {
        k: payroll.get(k)
        for k in ("id", "payday", "status", "funding_payment_method", "approved_at")
    }

    funding = [p for p in payments if p.get("type") == "company_cash_requirement"]
    latest = [a for a in (_latest_attempt(p) for p in funding) if a]
    funded_by_wire = payroll.get("funding_payment_method") in (
        "wire",
        "wire_drawdown",
    ) or any(a.get("payment_method") in ("wire", "wire_drawdown") for a in latest)
    received = all(p.get("status") == "paid" for p in funding) if funding else None
    result["funding"] = {
        "payments": [
            {
                "id": p.get("id"),
                "status": p.get("status"),
                "amount": p.get("amount"),
                "attempts": [
                    _attempt_view(a)
                    for a in p.get("payment_attempts") or []
                    if isinstance(a, dict)
                ],
            }
            for p in funding
        ],
        "wire_received": received,
        "funded_by_wire": funded_by_wire,
        "received_at": None,
    }

    groups: dict[tuple[Any, Any], int] = {}
    credits = [p for p in payments if p.get("direction") == "credit"]
    for p in credits:
        attempt = _latest_attempt(p) or {}
        key = (p.get("status"), attempt.get("expected_completion_date"))
        groups[key] = groups.get(key, 0) + 1
    result["employee_payments"] = {
        "count": len(credits),
        "by_status_and_date": [
            {"status": s, "expected_completion_date": d, "count": n}
            for (s, d), n in sorted(groups.items(), key=lambda kv: str(kv[0]))
        ],
    }

    if not funded_by_wire:
        result["deposit_timing"] = {
            "basis": "not_wire_funded",
            "explanation": (
                "This payroll is not funded by wire, so the wire cutoffs do "
                "not apply. Use employee_payments for the dates on record."
            ),
        }
        return result
    if not payroll.get("payday"):
        result["deposit_timing"] = {"error": True, "detail": "Payroll has no payday."}
        return result
    result["deposit_timing"] = _deposit_timing(
        date.fromisoformat(payroll["payday"]), now, received, wire_received_at
    )
    return result


async def get_contractor_snapshot(
    ctx: Ctx,
    contractor_id: str,
    include_payments: bool = True,
    include_forms: bool = True,
    payment_limit: int = 10,
) -> dict:
    """Get a comprehensive snapshot of a contractor in a single call.

    Returns contractor details along with their recent payments and forms.
    This replaces 3 separate API calls.

    Args:
        contractor_id: The Check contractor ID (e.g. "ctr_xxxxx").
        include_payments: Include recent contractor payments (default true).
        include_forms: Include contractor forms (default true).
        payment_limit: Max payments to return (default 10).

    Returns:
        A dict with "contractor" (the full contractor), "payments" (a list
        page, {"results": [...]}) and "forms" (a list page).
    """
    calls: dict[str, Coroutine[Any, Any, Any]] = {
        "contractor": check_api_get(ctx, api_path("contractors", contractor_id)),
    }
    if include_payments:
        calls["payments"] = check_api_list(
            ctx,
            api_path("contractors", contractor_id, "payments"),
            params={"limit": payment_limit},
        )
    if include_forms:
        calls["forms"] = check_api_list(
            ctx,
            api_path("contractors", contractor_id, "forms"),
        )

    return await _gather_named(calls)


async def get_company_tax_overview(
    ctx: Ctx,
    company_id: str,
    include_elections: bool = True,
    include_filings: bool = True,
    filing_limit: int = 10,
) -> dict:
    """Get a comprehensive tax overview for a company in a single call.

    Returns company tax parameters, tax elections, and recent tax filings.
    This replaces 3 separate API calls.

    Args:
        company_id: The Check company ID (e.g. "com_xxxxx").
        include_elections: Include tax elections (default true).
        include_filings: Include recent tax filings (default true).
        filing_limit: Max tax filings to return (default 10).

    Returns:
        A dict with "tax_params" (the company tax params object),
        "tax_elections" (a list page, {"results": [...]}) and "filings" (a
        list page).
    """
    calls: dict[str, Coroutine[Any, Any, Any]] = {
        "tax_params": check_api_get(ctx, api_path("company_tax_params", company_id)),
    }
    if include_elections:
        calls["tax_elections"] = check_api_list(
            ctx,
            api_path("company_tax_elections"),
            params={"company": company_id},
        )
    if include_filings:
        calls["filings"] = check_api_list(
            ctx,
            api_path("filings"),
            params={"company": company_id, "limit": filing_limit},
        )

    return await _gather_named(calls)


async def get_onboarding_status(
    ctx: Ctx,
    company_id: str,
) -> dict:
    """Check the onboarding readiness of a company.

    Returns the company details, its workplaces, employees, bank accounts,
    and any outstanding setup requirements. Useful for determining what
    steps remain before a company can run payroll. This replaces 5 separate
    API calls.

    Args:
        company_id: The Check company ID (e.g. "com_xxxxx").

    Returns:
        A dict with "company" (the full company), "readiness" (has_workplaces,
        has_employees, has_bank_accounts, outstanding_requirements,
        total_requirements, ready) and "workplaces", "employees",
        "bank_accounts", "requirements", each a list page
        ({"results": [...]}); "employees" holds at most 5.
    """
    fetched = await _gather_named(
        {
            "company": check_api_get(ctx, api_path("companies", company_id)),
            "workplaces": check_api_list(
                ctx, api_path("workplaces"), params={"company": company_id}
            ),
            "employees": check_api_list(
                ctx,
                api_path("employees"),
                params={
                    "company": company_id,
                    "limit": 5,
                    "representation": EMPLOYEE_LIST_REPRESENTATION,
                },
            ),
            "bank_accounts": check_api_list(
                ctx, api_path("bank_accounts"), params={"company": company_id}
            ),
            "requirements": check_api_list(
                ctx, api_path("requirements"), params={"company": company_id}
            ),
        }
    )

    workplaces = fetched["workplaces"]
    employees = fetched["employees"]
    bank_accounts = fetched["bank_accounts"]
    requirements = fetched["requirements"]

    req_results = requirements.get("results", [])
    outstanding = [r for r in req_results if r.get("status") != "met"]
    readiness: dict = {
        "has_workplaces": bool(workplaces.get("results")),
        "has_employees": bool(employees.get("results")),
        "has_bank_accounts": bool(bank_accounts.get("results")),
        "outstanding_requirements": len(outstanding),
        "total_requirements": len(req_results),
    }
    readiness["ready"] = (
        readiness["has_workplaces"]
        and readiness["has_employees"]
        and readiness["has_bank_accounts"]
        and readiness["outstanding_requirements"] == 0
    )

    return {
        "company": fetched["company"],
        "readiness": readiness,
        "workplaces": workplaces,
        "employees": employees,
        "bank_accounts": bank_accounts,
        "requirements": requirements,
    }


def register(mcp: FastMCP, *, read_only: bool = False) -> None:
    add_annotated_tool(mcp, get_company_overview)
    add_annotated_tool(mcp, get_employee_snapshot)
    add_annotated_tool(mcp, diagnose_payment)
    add_annotated_tool(mcp, get_wire_funding_status)
    add_annotated_tool(mcp, get_payroll_details)
    add_annotated_tool(mcp, get_contractor_snapshot)
    add_annotated_tool(mcp, get_company_tax_overview)
    add_annotated_tool(mcp, get_onboarding_status)
