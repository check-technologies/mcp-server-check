"""Wire cutoff rules, checked against the Checkmate QA cases they came from."""

from __future__ import annotations

from datetime import date, datetime

import httpx
import pytest
from mcp_server_check import wire_timing
from mcp_server_check.tools import workflows
from mcp_server_check.tools.workflows import get_wire_funding_status

ET = wire_timing.ET


def _et(*args) -> datetime:
    return datetime(*args, tzinfo=ET)


def test_fed_holidays_2026():
    holidays = wire_timing.fed_holidays(2026)
    assert date(2026, 11, 26) in holidays  # Thanksgiving
    assert date(2026, 1, 19) in holidays  # MLK Day
    # July 4, 2026 is a Saturday: the Federal Reserve does not move it.
    assert date(2026, 7, 3) not in holidays
    assert date(2026, 7, 4) not in holidays


def test_sunday_holiday_is_observed_monday():
    # Christmas 2022 fell on a Sunday.
    assert date(2022, 12, 26) in wire_timing.fed_holidays(2022)


def test_prior_day_cutoff_skips_thanksgiving():
    # C10226: payday Fri Nov 27, 2026; the business day before is Wed Nov 25.
    cutoffs = wire_timing.cutoffs(date(2026, 11, 27))
    assert cutoffs["prior_day"] == _et(2026, 11, 25, 17, 0)
    assert cutoffs["payday"] == _et(2026, 11, 27, 16, 0)


def test_received_by_prior_day_cutoff_settles_payday_morning():
    result = wire_timing.settlement(date(2026, 11, 19), _et(2026, 11, 18, 16, 59))
    assert result["rule"] == "before_prior_day_cutoff"
    assert result["settles_by"] == _et(2026, 11, 19, 8, 30).isoformat()


def test_received_the_night_before_settles_payday_evening():
    # C9008: a wire "tonight" misses 5 PM today, so it is the 6 PM payday case.
    result = wire_timing.settlement(date(2026, 11, 19), _et(2026, 11, 18, 21, 0))
    assert result["rule"] == "before_payday_cutoff"
    assert result["settles_by"] == _et(2026, 11, 19, 18, 0).isoformat()


def test_received_payday_morning_settles_that_evening():
    # C10226: the wire landed 9:48 AM ET on payday, not the Monday before.
    result = wire_timing.settlement(date(2026, 11, 27), _et(2026, 11, 27, 9, 48))
    assert result["rule"] == "before_payday_cutoff"
    assert result["settles_by_label"] == "Fri Nov 27, 6:00 PM ET"


def test_received_after_payday_cutoff_settles_next_business_day():
    # C9686 / C9682: payday Mon Nov 23, wire at 4:50 PM ET; paid the next day.
    result = wire_timing.settlement(date(2026, 11, 23), _et(2026, 11, 23, 16, 50))
    assert result["rule"] == "after_payday_cutoff"
    assert result["settles_on"] == "2026-11-24"


def test_received_after_payday_settles_next_business_day_after_receipt():
    result = wire_timing.settlement(date(2026, 12, 4), _et(2026, 12, 8, 11, 0))
    assert result["settles_on"] == "2026-12-09"


def test_received_at_compares_in_et():
    # 20:30 UTC is 3:30 PM ET in November: before the 4 PM payday cutoff.
    received = datetime.fromisoformat("2026-11-30T20:30:00+00:00")
    result = wire_timing.settlement(date(2026, 11, 30), received)
    assert result["rule"] == "before_payday_cutoff"


def test_scenarios_on_payday_drop_the_morning_option():
    options = wire_timing.scenarios(date(2026, 11, 23), _et(2026, 11, 23, 14, 4))
    assert [o["rule"] for o in options] == [
        "before_payday_cutoff",
        "after_payday_cutoff",
    ]


def test_scenarios_before_prior_day_cutoff_list_all_three():
    options = wire_timing.scenarios(date(2026, 11, 23), _et(2026, 11, 19, 9, 0))
    assert [o["rule"] for o in options] == [
        "before_prior_day_cutoff",
        "before_payday_cutoff",
        "after_payday_cutoff",
    ]


def _payment(pid, type_, direction, status, attempts):
    return {
        "id": pid,
        "type": type_,
        "direction": direction,
        "status": status,
        "amount": "100.00",
        "payment_attempts": attempts,
    }


def _wire_payroll_mocks(mock_api, funding_status, attempt_status):
    mock_api.get("/payrolls/pay_1").mock(
        return_value=httpx.Response(
            200,
            json={
                "id": "pay_1",
                "payday": "2026-11-27",
                "status": "processing",
                "funding_payment_method": "wire",
            },
        )
    )
    payments = [
        _payment(
            "pyt_fund",
            "company_cash_requirement",
            "debit",
            funding_status,
            [
                {
                    "id": "pya_fund",
                    "status": attempt_status,
                    "payment_method": "wire",
                    "created_at": "2026-11-24T22:23:49Z",
                    "expected_completion_date": "2026-11-27",
                }
            ],
        ),
        _payment(
            "pyt_e1",
            "employee_net_pay",
            "credit",
            "processing",
            [{"id": "pya_e1", "expected_completion_date": "2026-11-27"}],
        ),
        _payment(
            "pyt_e2",
            "employee_net_pay",
            "credit",
            "processing",
            [{"id": "pya_e2", "expected_completion_date": "2026-11-30"}],
        ),
    ]
    mock_api.get("/payments").mock(
        return_value=httpx.Response(
            200, json={"next": None, "previous": None, "results": payments}
        )
    )


@pytest.mark.anyio
async def test_received_wire_does_not_infer_a_time_from_created_at(
    mock_api, ctx, monkeypatch
):
    """C10226: the attempt was created at approval (Nov 24); the tool must not
    turn that into a receipt time or a morning settlement."""
    monkeypatch.setattr(workflows, "_now", lambda: _et(2026, 11, 27, 9, 57))
    _wire_payroll_mocks(mock_api, "paid", "paid")

    result = await get_wire_funding_status(ctx, payroll_id="pay_1")

    assert result["funding"]["wire_received"] is True
    assert result["funding"]["received_at"] is None
    timing = result["deposit_timing"]
    assert timing["basis"] == "received_time_unknown"
    assert "settles_by" not in timing
    assert timing["prior_day_cutoff_label"] == "Wed Nov 25, 5:00 PM ET"
    assert result["employee_payments"]["by_status_and_date"] == [
        {"status": "processing", "expected_completion_date": "2026-11-27", "count": 1},
        {"status": "processing", "expected_completion_date": "2026-11-30", "count": 1},
    ]
    request = mock_api.get("/payments").calls.last.request
    assert request.url.params["payroll"] == "pay_1"


@pytest.mark.anyio
async def test_received_wire_with_user_supplied_time(mock_api, ctx, monkeypatch):
    monkeypatch.setattr(workflows, "_now", lambda: _et(2026, 11, 27, 10, 5))
    _wire_payroll_mocks(mock_api, "paid", "paid")

    result = await get_wire_funding_status(
        ctx, payroll_id="pay_1", wire_received_at="2026-11-27T09:48"
    )

    timing = result["deposit_timing"]
    assert timing["basis"] == "wire_received_at"
    assert timing["settles_by"] == _et(2026, 11, 27, 18, 0).isoformat()


@pytest.mark.anyio
async def test_pending_wire_lists_what_is_still_possible(mock_api, ctx, monkeypatch):
    """C9686 t3: a processing payroll whose wire has not arrived."""
    monkeypatch.setattr(workflows, "_now", lambda: _et(2026, 11, 27, 14, 0))
    _wire_payroll_mocks(mock_api, "pending", "processing")

    result = await get_wire_funding_status(ctx, payroll_id="pay_1")

    assert result["payroll"]["status"] == "processing"
    assert result["funding"]["wire_received"] is False
    timing = result["deposit_timing"]
    assert timing["basis"] == "not_yet_received"
    assert [s["rule"] for s in timing["scenarios"]] == [
        "before_payday_cutoff",
        "after_payday_cutoff",
    ]


@pytest.mark.anyio
async def test_ach_payroll_retried_by_wire_counts_as_wire_funded(
    mock_api, ctx, monkeypatch
):
    """C10464: an ACH payroll whose debit failed and was retried by wire."""
    monkeypatch.setattr(workflows, "_now", lambda: _et(2026, 11, 30, 11, 0))
    mock_api.get("/payrolls/pay_1").mock(
        return_value=httpx.Response(
            200,
            json={
                "id": "pay_1",
                "payday": "2026-11-30",
                "status": "failed",
                "funding_payment_method": "ach",
            },
        )
    )
    funding = _payment(
        "pyt_fund",
        "company_cash_requirement",
        "debit",
        "pending",
        [
            {
                "id": "pya_ach",
                "status": "failed",
                "payment_method": "ach",
                "created_at": "2026-11-26T15:00:00Z",
                "failure_code": "insufficient_funds",
            },
            {
                "id": "pya_wire",
                "status": "processing",
                "payment_method": "wire",
                "created_at": "2026-11-30T14:00:00Z",
            },
        ],
    )
    mock_api.get("/payments").mock(
        return_value=httpx.Response(
            200, json={"next": None, "previous": None, "results": [funding]}
        )
    )

    result = await get_wire_funding_status(ctx, payroll_id="pay_1")

    assert result["funding"]["funded_by_wire"] is True
    scenarios = result["deposit_timing"]["scenarios"]
    assert scenarios[0]["rule"] == "before_payday_cutoff"
    assert scenarios[0]["settles_by"] == _et(2026, 11, 30, 18, 0).isoformat()


@pytest.mark.anyio
async def test_follows_the_payments_cursor(mock_api, ctx, monkeypatch):
    monkeypatch.setattr(workflows, "_now", lambda: _et(2026, 11, 27, 9, 0))
    mock_api.get("/payrolls/pay_1").mock(
        return_value=httpx.Response(
            200,
            json={
                "id": "pay_1",
                "payday": "2026-11-27",
                "funding_payment_method": "wire",
            },
        )
    )
    credit = _payment("pyt_e", "employee_net_pay", "credit", "paid", [])
    mock_api.get("/payments").mock(
        side_effect=[
            httpx.Response(
                200,
                json={
                    "next": "https://sandbox.checkhq.com/payments?cursor=abc",
                    "previous": None,
                    "results": [credit],
                },
            ),
            httpx.Response(
                200, json={"next": None, "previous": None, "results": [credit]}
            ),
        ]
    )

    result = await get_wire_funding_status(ctx, payroll_id="pay_1")

    assert result["employee_payments"]["count"] == 2
    assert mock_api.get("/payments").calls.last.request.url.params["cursor"] == "abc"


@pytest.mark.anyio
async def test_what_if_without_a_payroll(ctx, monkeypatch):
    """C9686 t1: "If a wire is received at 4:30 PM today, when are funds paid?"
    on payday misses the 4 PM cutoff."""
    monkeypatch.setattr(workflows, "_now", lambda: _et(2026, 11, 23, 14, 4))

    result = await get_wire_funding_status(
        ctx, payday="2026-11-23", wire_received_at="2026-11-23T16:30"
    )

    assert result["deposit_timing"]["rule"] == "after_payday_cutoff"
    assert result["deposit_timing"]["settles_on"] == "2026-11-24"


@pytest.mark.anyio
async def test_needs_a_payroll_or_a_payday(ctx):
    result = await get_wire_funding_status(ctx)
    assert result["error"] is True
