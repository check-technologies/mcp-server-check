"""Tests for compensation tools."""

from __future__ import annotations

import json

import httpx
import pytest

from mcp_server_check.tools.compensation import (
    create_benefit,
    create_pay_schedule,
    delete_pay_schedule,
    get_pay_schedule_paydays,
    list_benefits,
    list_company_benefits,
    list_earning_codes,
    list_earning_rates,
    list_net_pay_splits,
    list_pay_schedules,
    list_post_tax_deductions,
)


@pytest.mark.anyio
async def test_list_pay_schedules(mock_api, ctx):
    mock_api.get("/pay_schedules").mock(
        return_value=httpx.Response(
            200,
            json={"next": None, "previous": None, "results": [{"id": "psc_001"}]},
        )
    )
    result = await list_pay_schedules(ctx)
    assert result["results"] == [{"id": "psc_001"}]


@pytest.mark.anyio
async def test_list_pay_schedules_with_metadata_filter(mock_api, ctx):
    route = mock_api.get("/pay_schedules").mock(
        return_value=httpx.Response(
            200,
            json={"next": None, "previous": None, "results": []},
        )
    )
    await list_pay_schedules(ctx, metadata={"plan": "biweekly-a"})
    req = route.calls[0].request
    assert req.url.params["metadata[plan]"] == "biweekly-a"


@pytest.mark.anyio
async def test_create_pay_schedule(mock_api, ctx):
    route = mock_api.post("/pay_schedules").mock(
        return_value=httpx.Response(201, json={"id": "psc_new"})
    )
    result = await create_pay_schedule(
        ctx,
        company="com_001",
        pay_frequency="biweekly",
        first_payday="2026-01-15",
        first_period_end="2026-01-14",
    )
    assert result["id"] == "psc_new"
    assert "X-Idempotency-Key" not in route.calls.last.request.headers


@pytest.mark.anyio
async def test_create_pay_schedule_sends_period_end_days_of_month(mock_api, ctx):
    route = mock_api.post("/pay_schedules").mock(
        return_value=httpx.Response(201, json={"id": "psc_new"})
    )
    await create_pay_schedule(
        ctx,
        company="com_001",
        pay_frequency="monthly",
        first_payday="2026-01-31",
        first_period_end="2026-01-31",
        period_end_days_of_month=[31],
    )
    body = json.loads(route.calls.last.request.content)
    assert body["period_end_days_of_month"] == [31]


@pytest.mark.anyio
async def test_create_pay_schedule_sends_idempotency_key(mock_api, ctx):
    route = mock_api.post("/pay_schedules").mock(
        return_value=httpx.Response(201, json={"id": "psc_new"})
    )
    await create_pay_schedule(
        ctx,
        company="com_001",
        pay_frequency="biweekly",
        first_payday="2026-01-15",
        first_period_end="2026-01-14",
        idempotency_key="idem-1",
    )
    assert route.calls.last.request.headers["X-Idempotency-Key"] == "idem-1"
    # The key rides in the header; the factory must not also send it as a field.
    assert "idempotency_key" not in json.loads(route.calls.last.request.content)


@pytest.mark.anyio
async def test_delete_pay_schedule(mock_api, ctx):
    mock_api.delete("/pay_schedules/psc_001").mock(return_value=httpx.Response(204))
    result = await delete_pay_schedule(ctx, pay_schedule_id="psc_001")
    assert result == {"success": True}


@pytest.mark.anyio
async def test_get_pay_schedule_paydays_sends_start_end_and_funding_method(
    mock_api, ctx
):
    route = mock_api.get("/pay_schedules/psc_001/paydays").mock(
        return_value=httpx.Response(200, json={"paydays": []})
    )
    await get_pay_schedule_paydays(
        ctx,
        pay_schedule_id="psc_001",
        start_date="2026-01-01",
        end_date="2026-03-31",
        processing_period="two_day",
        funding_payment_method="square_banking",
    )
    params = route.calls[0].request.url.params
    assert params["start"] == "2026-01-01"
    assert params["end"] == "2026-03-31"
    assert params["processing_period"] == "two_day"
    assert params["funding_payment_method"] == "square_banking"
    assert "start_date" not in params


@pytest.mark.anyio
async def test_create_benefit(mock_api, ctx):
    route = mock_api.post("/benefits").mock(
        return_value=httpx.Response(201, json={"id": "ben_new"})
    )
    result = await create_benefit(
        ctx,
        employee="emp_001",
        company_benefit="cb_001",
        metadata={"plan_year": 2026},
    )
    assert result["id"] == "ben_new"
    body = json.loads(route.calls.last.request.content)
    assert body == {
        "employee": "emp_001",
        "company_benefit": "cb_001",
        "metadata": {"plan_year": 2026},
    }

    await create_benefit(ctx, employee="emp_001", benefit="125_medical")
    body = json.loads(route.calls.last.request.content)
    assert body == {"employee": "emp_001", "benefit": "125_medical"}


@pytest.mark.anyio
async def test_list_company_benefits(mock_api, ctx):
    mock_api.get("/company_benefits").mock(
        return_value=httpx.Response(
            200,
            json={"next": None, "previous": None, "results": [{"id": "cb_001"}]},
        )
    )
    result = await list_company_benefits(ctx)
    assert result["results"] == [{"id": "cb_001"}]


@pytest.mark.anyio
async def test_list_benefits_with_filters(mock_api, ctx):
    mock_api.get("/benefits").mock(
        return_value=httpx.Response(
            200,
            json={"next": None, "previous": None, "results": [{"id": "ben_001"}]},
        )
    )
    result = await list_benefits(
        ctx,
        company="com_123",
        employee="emp_456",
        include_external=True,
        include_deleted=True,
    )
    assert result["results"] == [{"id": "ben_001"}]
    req = mock_api.get("/benefits").calls.last.request
    assert req.url.params["company"] == "com_123"
    assert req.url.params["employee"] == "emp_456"
    assert req.url.params["include_external"] == "true"
    assert req.url.params["include_deleted"] == "true"


@pytest.mark.anyio
async def test_list_post_tax_deductions_with_filters(mock_api, ctx):
    mock_api.get("/post_tax_deductions").mock(
        return_value=httpx.Response(
            200,
            json={"next": None, "previous": None, "results": [{"id": "ptd_001"}]},
        )
    )
    result = await list_post_tax_deductions(
        ctx, company="com_123", include_external=True, include_deleted=True
    )
    assert result["results"] == [{"id": "ptd_001"}]
    req = mock_api.get("/post_tax_deductions").calls.last.request
    assert req.url.params["company"] == "com_123"
    assert req.url.params["include_external"] == "true"
    assert req.url.params["include_deleted"] == "true"


@pytest.mark.anyio
async def test_list_earning_rates_with_filters(mock_api, ctx):
    mock_api.get("/earning_rates").mock(
        return_value=httpx.Response(
            200,
            json={"next": None, "previous": None, "results": [{"id": "er_001"}]},
        )
    )
    result = await list_earning_rates(
        ctx, company="com_123", employee="emp_456", active=True
    )
    assert result["results"] == [{"id": "er_001"}]
    req = mock_api.get("/earning_rates").calls.last.request
    assert req.url.params["company"] == "com_123"
    assert req.url.params["employee"] == "emp_456"
    assert req.url.params["active"] == "true"


@pytest.mark.anyio
async def test_list_net_pay_splits_with_filters(mock_api, ctx):
    mock_api.get("/net_pay_splits").mock(
        return_value=httpx.Response(
            200,
            json={"next": None, "previous": None, "results": [{"id": "nps_001"}]},
        )
    )
    result = await list_net_pay_splits(ctx, company="com_123", contractor="ctr_456")
    assert result["results"] == [{"id": "nps_001"}]
    req = mock_api.get("/net_pay_splits").calls.last.request
    assert req.url.params["company"] == "com_123"
    assert req.url.params["contractor"] == "ctr_456"


@pytest.mark.anyio
async def test_list_earning_codes(mock_api, ctx):
    mock_api.get("/earning_codes").mock(
        return_value=httpx.Response(
            200,
            json={"next": None, "previous": None, "results": [{"id": "ec_001"}]},
        )
    )
    result = await list_earning_codes(ctx)
    assert result["results"] == [{"id": "ec_001"}]


@pytest.mark.parametrize("tool", [list_benefits, list_post_tax_deductions])
def test_exclusive_list_filters_are_documented(tool):
    """The API rejects company and employee together; the docstring must say so."""
    first_line = tool.__doc__.strip().splitlines()[0]
    assert "not both" in first_line
    assert "company:" in tool.__doc__ and "employee:" in tool.__doc__
