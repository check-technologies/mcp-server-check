"""Tests for payroll tools."""

from __future__ import annotations

import json

import httpx
import pytest

from mcp_server_check.tools.payrolls import (
    approve_payroll,
    create_payroll,
    delete_payroll,
    create_payroll_journal,
    get_payroll,
    get_payroll_journal,
    list_payrolls,
    preview_payroll,
    reopen_payroll,
    simulate_fulfill_wire_drawdown,
    simulate_refuse_wire_drawdown,
    simulate_start_processing,
    simulate_time_out_wire_drawdown,
    update_payroll,
)

BASE_URL = "https://sandbox.checkhq.com"


@pytest.mark.anyio
async def test_list_payrolls_filters_third_party_sick_pay(mock_api, ctx):
    route = mock_api.get("/payrolls").mock(
        return_value=httpx.Response(
            200, json={"next": None, "previous": None, "results": []}
        )
    )
    await list_payrolls(ctx, company="com_123", type=["third_party_sick_pay"])
    assert route.calls.last.request.url.params["type"] == "third_party_sick_pay"


@pytest.mark.anyio
async def test_list_payrolls_with_filters(mock_api, ctx):
    mock_api.get("/payrolls").mock(
        return_value=httpx.Response(
            200,
            json={"next": None, "previous": None, "results": [{"id": "pay_001"}]},
        )
    )
    result = await list_payrolls(
        ctx,
        company="com_123",
        type=["regular", "off_cycle"],
        status="paid",
        is_void=False,
        managed=True,
        approved=False,
        pay_schedule="psc_456",
        payday_after="2026-01-01",
        payday_before="2026-12-31",
        include_items=True,
        include_contractor_payments=False,
    )
    assert result["results"] == [{"id": "pay_001"}]
    req = mock_api.get("/payrolls").calls.last.request
    assert req.url.params["company"] == "com_123"
    assert req.url.params.get_list("type") == ["regular", "off_cycle"]
    assert req.url.params["status"] == "paid"
    assert req.url.params["is_void"] == "false"
    assert req.url.params["managed"] == "true"
    assert req.url.params["approved"] == "false"
    assert req.url.params["pay_schedule"] == "psc_456"
    assert req.url.params["payday_after"] == "2026-01-01"
    assert req.url.params["payday_before"] == "2026-12-31"
    assert req.url.params["include_items"] == "true"
    assert req.url.params["include_contractor_payments"] == "false"


@pytest.mark.anyio
async def test_create_payroll(mock_api, ctx):
    route = mock_api.post("/payrolls").mock(
        return_value=httpx.Response(201, json={"id": "pay_new"})
    )
    result = await create_payroll(
        ctx,
        company="com_001",
        period_start="2026-01-01",
        period_end="2026-01-15",
        payday="2026-01-17",
    )
    assert result["id"] == "pay_new"
    assert "X-Idempotency-Key" not in route.calls.last.request.headers


@pytest.mark.anyio
async def test_create_payroll_sends_idempotency_key(mock_api, ctx):
    route = mock_api.post("/payrolls").mock(
        return_value=httpx.Response(201, json={"id": "pay_new"})
    )
    await create_payroll(
        ctx,
        company="com_001",
        period_start="2026-01-01",
        period_end="2026-01-15",
        payday="2026-01-17",
        idempotency_key="idem-1",
    )
    assert route.calls.last.request.headers["X-Idempotency-Key"] == "idem-1"


@pytest.mark.anyio
async def test_update_payroll(mock_api, ctx):
    mock_api.patch("/payrolls/pay_001").mock(
        return_value=httpx.Response(200, json={"id": "pay_001", "type": "regular"})
    )
    result = await update_payroll(ctx, payroll_id="pay_001", type="regular")
    assert result["type"] == "regular"


@pytest.mark.anyio
async def test_create_payroll_without_lists_sends_no_include_params(mock_api, ctx):
    route = mock_api.post("/payrolls").mock(
        return_value=httpx.Response(201, json={"id": "pay_new"})
    )
    await create_payroll(
        ctx,
        company="com_001",
        period_start="2026-01-01",
        period_end="2026-01-15",
        payday="2026-01-17",
    )
    params = route.calls.last.request.url.params
    assert "include_items" not in params
    assert "include_contractor_payments" not in params


@pytest.mark.anyio
async def test_create_payroll_with_items_asks_the_api_to_write_them(mock_api, ctx):
    # Check API (2025-01-01+) drops inline items unless include_items=true.
    route = mock_api.post("/payrolls").mock(
        return_value=httpx.Response(
            201, json={"id": "pay_new", "items": [{"id": "itm_1"}]}
        )
    )
    items = [{"employee": "emp_001"}]
    result = await create_payroll(
        ctx,
        company="com_001",
        period_start="2026-01-01",
        period_end="2026-01-15",
        payday="2026-01-17",
        items=items,
    )
    request = route.calls.last.request
    assert json.loads(request.content)["items"] == items
    assert request.url.params["include_items"] == "true"
    assert "include_contractor_payments" not in request.url.params
    assert "items" not in result
    assert result["items_count"] == 1


@pytest.mark.anyio
async def test_create_payroll_with_contractor_payments_asks_the_api(mock_api, ctx):
    route = mock_api.post("/payrolls").mock(
        return_value=httpx.Response(201, json={"id": "pay_new"})
    )
    await create_payroll(
        ctx,
        company="com_001",
        period_start="2026-01-01",
        period_end="2026-01-15",
        payday="2026-01-17",
        contractor_payments=[{"contractor": "ctr_001"}],
    )
    params = route.calls.last.request.url.params
    assert params["include_contractor_payments"] == "true"
    assert "include_items" not in params


@pytest.mark.anyio
async def test_update_payroll_with_lists_asks_the_api_to_write_them(mock_api, ctx):
    route = mock_api.patch("/payrolls/pay_001").mock(
        return_value=httpx.Response(200, json={"id": "pay_001"})
    )
    await update_payroll(
        ctx,
        payroll_id="pay_001",
        items=[{"employee": "emp_001"}],
        contractor_payments=[{"contractor": "ctr_001"}],
    )
    params = route.calls.last.request.url.params
    assert params["include_items"] == "true"
    assert params["include_contractor_payments"] == "true"


@pytest.mark.anyio
async def test_update_payroll_without_lists_sends_no_include_params(mock_api, ctx):
    route = mock_api.patch("/payrolls/pay_001").mock(
        return_value=httpx.Response(200, json={"id": "pay_001"})
    )
    await update_payroll(ctx, payroll_id="pay_001", payday="2026-01-20")
    params = route.calls.last.request.url.params
    assert "include_items" not in params
    assert "include_contractor_payments" not in params


@pytest.mark.anyio
async def test_update_payroll_restate_correction(mock_api, ctx):
    route = mock_api.patch("/payrolls/pay_001").mock(
        return_value=httpx.Response(
            200, json={"id": "pay_001", "correction": "cor_001"}
        )
    )
    result = await update_payroll(ctx, payroll_id="pay_001", correction="cor_001")
    assert result["correction"] == "cor_001"
    assert route.calls.last.request.content == b'{"correction":"cor_001"}'


@pytest.mark.anyio
async def test_delete_payroll(mock_api, ctx):
    mock_api.delete("/payrolls/pay_001").mock(return_value=httpx.Response(204))
    result = await delete_payroll(ctx, payroll_id="pay_001")
    assert result == {"success": True}


@pytest.mark.anyio
async def test_preview_payroll(mock_api, ctx):
    mock_api.get("/payrolls/pay_001/preview").mock(
        return_value=httpx.Response(200, json={"id": "pay_001", "totals": {}})
    )
    result = await preview_payroll(ctx, payroll_id="pay_001")
    assert "totals" in result


@pytest.mark.anyio
async def test_get_payroll_journal(mock_api, ctx):
    mock_api.get("/payrolls/pay_001/journal").mock(
        return_value=httpx.Response(
            200,
            json={
                "status": "completed",
                "download_url": "https://files.example.test/journal.csv",
                "content_type": "text/csv",
            },
        )
    )
    result = await get_payroll_journal(
        ctx,
        payroll_id="pay_001",
        taxable_wages=True,
        contractors=True,
        additional_columns=["employee.id"],
        group_by="workplace",
    )
    assert result["status"] == "completed"
    req = mock_api.get("/payrolls/pay_001/journal").calls.last.request
    assert req.url.params["taxable_wages"] == "true"
    assert req.url.params["contractors"] == "true"
    assert req.url.params.get_list("additional_columns") == ["employee.id"]
    assert req.url.params["group_by"] == "workplace"


@pytest.mark.anyio
async def test_create_payroll_journal(mock_api, ctx):
    route = mock_api.post("/payrolls/pay_001/journal").mock(
        return_value=httpx.Response(
            200,
            json={
                "status": "generating",
                "download_url": None,
                "content_type": "text/csv",
            },
        )
    )
    result = await create_payroll_journal(
        ctx,
        payroll_id="pay_001",
        gross_taxable_wages=True,
        always_use_benefit_label=True,
    )
    assert result["status"] == "generating"
    body = json.loads(route.calls.last.request.content)
    assert body == {
        "gross_taxable_wages": True,
        "always_use_benefit_label": True,
    }


@pytest.mark.anyio
async def test_approve_payroll(mock_api, ctx):
    route = mock_api.post("/payrolls/pay_001/approve").mock(
        return_value=httpx.Response(
            200, json={"id": "pay_001", "approval_status": "approved"}
        )
    )
    result = await approve_payroll(ctx, payroll_id="pay_001")
    assert result["approval_status"] == "approved"
    assert "X-Idempotency-Key" not in route.calls.last.request.headers


@pytest.mark.anyio
async def test_approve_payroll_sends_idempotency_key(mock_api, ctx):
    route = mock_api.post("/payrolls/pay_001/approve").mock(
        return_value=httpx.Response(
            200, json={"id": "pay_001", "approval_status": "approved"}
        )
    )
    await approve_payroll(ctx, payroll_id="pay_001", idempotency_key="idem-1")
    assert route.calls.last.request.headers["X-Idempotency-Key"] == "idem-1"


@pytest.mark.anyio
async def test_approve_payroll_with_preview_started_at(mock_api, ctx):
    route = mock_api.post("/payrolls/pay_001/approve").mock(
        return_value=httpx.Response(
            200, json={"id": "pay_001", "approval_status": "approved"}
        )
    )
    preview_started_at = "2019-06-29T18:26:56.848920Z"
    result = await approve_payroll(
        ctx,
        payroll_id="pay_001",
        preview_started_at=preview_started_at,
    )
    assert result["approval_status"] == "approved"
    assert json.loads(route.calls.last.request.content) == {
        "preview_started_at": preview_started_at,
    }


@pytest.mark.anyio
async def test_reopen_payroll(mock_api, ctx):
    mock_api.post("/payrolls/pay_001/reopen").mock(
        return_value=httpx.Response(
            200, json={"id": "pay_001", "approval_status": "draft"}
        )
    )
    result = await reopen_payroll(ctx, payroll_id="pay_001")
    assert result["approval_status"] == "draft"


@pytest.mark.anyio
async def test_simulate_start_processing(mock_api, ctx):
    mock_api.post("/payrolls/pay_001/simulate/start_processing").mock(
        return_value=httpx.Response(200, json={"id": "pay_001"})
    )
    result = await simulate_start_processing(ctx, payroll_id="pay_001")
    assert result["id"] == "pay_001"


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("tool", "action"),
    [
        (simulate_fulfill_wire_drawdown, "simulate/fulfill_wire_drawdown"),
        (simulate_refuse_wire_drawdown, "simulate/refuse_wire_drawdown"),
        (simulate_time_out_wire_drawdown, "simulate/time_out_wire_drawdown"),
    ],
)
async def test_simulate_wire_drawdown_actions(mock_api, ctx, tool, action):
    route = mock_api.post(f"/payrolls/pay_001/{action}").mock(
        return_value=httpx.Response(200, json={})
    )
    result = await tool(ctx, payroll_id="pay_001")
    assert result == {}
    assert route.called


# --- Inlined items are opt-in ---

_INLINED = {
    "id": "pay_001",
    "status": "draft",
    "items": [{"id": "itm_001"}, {"id": "itm_002"}, {"id": "itm_003"}],
    "contractor_payments": [{"id": "cpm_001"}],
}


@pytest.mark.anyio
async def test_get_payroll_omits_inlined_items_by_default(mock_api, ctx):
    route = mock_api.get("/payrolls/pay_001").mock(
        return_value=httpx.Response(200, json=_INLINED)
    )
    result = await get_payroll(ctx, payroll_id="pay_001")
    assert result == {
        "id": "pay_001",
        "status": "draft",
        "items_count": 3,
        "contractor_payments_count": 1,
    }
    assert "include_items" not in route.calls.last.request.url.params


@pytest.mark.anyio
async def test_get_payroll_include_items_asks_the_api_and_keeps_them(mock_api, ctx):
    route = mock_api.get("/payrolls/pay_001").mock(
        return_value=httpx.Response(200, json=_INLINED)
    )
    result = await get_payroll(ctx, payroll_id="pay_001", include_items=True)
    assert result == _INLINED
    params = route.calls.last.request.url.params
    assert params["include_items"] == "true"
    assert params["include_contractor_payments"] == "true"


@pytest.mark.anyio
async def test_get_payroll_without_inlined_items_is_unchanged(mock_api, ctx):
    # API version 2025-01-01 and later omit both lists unless asked.
    mock_api.get("/payrolls/pay_001").mock(
        return_value=httpx.Response(200, json={"id": "pay_001", "status": "paid"})
    )
    result = await get_payroll(ctx, payroll_id="pay_001")
    assert result == {"id": "pay_001", "status": "paid"}


@pytest.mark.anyio
async def test_get_payroll_passes_errors_through(mock_api, ctx):
    mock_api.get("/payrolls/pay_404").mock(
        return_value=httpx.Response(404, json={"error": {"message": "nope"}})
    )
    result = await get_payroll(ctx, payroll_id="pay_404")
    assert result["error"] is True
    assert result["status_code"] == 404


@pytest.mark.anyio
async def test_preview_payroll_omits_item_previews_unless_asked(mock_api, ctx):
    route = mock_api.get("/payrolls/pay_001/preview").mock(
        return_value=httpx.Response(200, json={**_INLINED, "totals": {}})
    )
    result = await preview_payroll(ctx, payroll_id="pay_001")
    assert result["totals"] == {}
    assert result["items_count"] == 3
    assert "items" not in result
    assert "include_items" not in route.calls.last.request.url.params

    result = await preview_payroll(ctx, payroll_id="pay_001", include_items=True)
    assert len(result["items"]) == 3
    assert route.calls.last.request.url.params["include_items"] == "true"


@pytest.mark.anyio
async def test_write_tools_omit_inlined_items_from_their_responses(mock_api, ctx):
    mock_api.post("/payrolls").mock(return_value=httpx.Response(201, json=_INLINED))
    mock_api.patch("/payrolls/pay_001").mock(
        return_value=httpx.Response(200, json=_INLINED)
    )
    mock_api.post("/payrolls/pay_001/approve").mock(
        return_value=httpx.Response(200, json=_INLINED)
    )
    mock_api.post("/payrolls/pay_001/reopen").mock(
        return_value=httpx.Response(200, json=_INLINED)
    )
    mock_api.post("/payrolls/pay_001/simulate/start_processing").mock(
        return_value=httpx.Response(200, json=_INLINED)
    )

    results = [
        await create_payroll(
            ctx,
            company="com_001",
            period_start="2026-01-01",
            period_end="2026-01-15",
            payday="2026-01-17",
            items=[{"employee": "emp_1"}],
        ),
        await update_payroll(ctx, payroll_id="pay_001", payday="2026-01-18"),
        await approve_payroll(ctx, payroll_id="pay_001"),
        await reopen_payroll(ctx, payroll_id="pay_001"),
        await simulate_start_processing(ctx, payroll_id="pay_001"),
    ]
    for result in results:
        assert "items" not in result
        assert result["items_count"] == 3
        assert result["contractor_payments_count"] == 1


@pytest.mark.anyio
async def test_create_payroll_sends_simulation_mode(mock_api, ctx):
    route = mock_api.post("/payrolls").mock(
        return_value=httpx.Response(
            201, json={"id": "pay_new", "simulation_mode": "manual"}
        )
    )
    result = await create_payroll(
        ctx,
        company="com_001",
        period_start="2026-01-01",
        period_end="2026-01-15",
        payday="2026-01-17",
        simulation_mode="manual",
    )
    assert result["simulation_mode"] == "manual"
    assert json.loads(route.calls.last.request.content)["simulation_mode"] == "manual"


@pytest.mark.anyio
async def test_create_payroll_omits_simulation_mode_by_default(mock_api, ctx):
    route = mock_api.post("/payrolls").mock(
        return_value=httpx.Response(201, json={"id": "pay_new"})
    )
    await create_payroll(
        ctx,
        company="com_001",
        period_start="2026-01-01",
        period_end="2026-01-15",
        payday="2026-01-17",
    )
    assert "simulation_mode" not in json.loads(route.calls.last.request.content)


@pytest.mark.anyio
async def test_update_payroll_sends_simulation_mode(mock_api, ctx):
    route = mock_api.patch("/payrolls/pay_001").mock(
        return_value=httpx.Response(
            200, json={"id": "pay_001", "simulation_mode": "manual"}
        )
    )
    result = await update_payroll(ctx, payroll_id="pay_001", simulation_mode="manual")
    assert result["simulation_mode"] == "manual"
    assert json.loads(route.calls.last.request.content) == {"simulation_mode": "manual"}
