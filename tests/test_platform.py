"""Tests for platform tools."""

from __future__ import annotations

import json

import httpx
import pytest

from mcp_server_check.tools.platform import (
    authorize_integration_partner,
    create_communication,
    create_company_group,
    delete_company_group,
    get_company_group,
    list_company_groups,
    update_company_group,
    get_accounting_mappings,
    get_applied_for_ids_report,
    get_integration_partner,
    get_integration_permission,
    get_user,
    list_accounting_accounts,
    list_accounting_integrations,
    list_accounting_sync_attempts,
    list_communications,
    list_integration_accesses,
    list_integration_partners,
    list_integration_permissions,
    list_notifications,
    list_requirements,
    list_usage_records,
    list_usage_summaries,
    list_users,
    refresh_accounting_accounts,
    sync_accounting,
    validate_address,
)


@pytest.mark.anyio
async def test_list_notifications(mock_api, ctx):
    mock_api.get("/notifications").mock(
        return_value=httpx.Response(
            200,
            json={"next": None, "previous": None, "results": [{"id": "ntf_001"}]},
        )
    )
    result = await list_notifications(ctx)
    assert result["results"] == [{"id": "ntf_001"}]


@pytest.mark.anyio
async def test_list_notifications_with_filters(mock_api, ctx):
    mock_api.get("/notifications").mock(
        return_value=httpx.Response(
            200,
            json={"next": None, "previous": None, "results": [{"id": "ntf_001"}]},
        )
    )
    result = await list_notifications(
        ctx,
        company="com_123",
        topic="payroll.completed",
        start_date="2026-01-01",
        end_date="2026-06-30",
        recipient_type="employee",
        recipient="emp_456",
    )
    assert result["results"] == [{"id": "ntf_001"}]
    req = mock_api.get("/notifications").calls.last.request
    assert req.url.params["company"] == "com_123"
    assert req.url.params["topic"] == "payroll.completed"
    assert req.url.params["start_date"] == "2026-01-01"
    assert req.url.params["end_date"] == "2026-06-30"
    assert req.url.params["recipient_type"] == "employee"
    assert req.url.params["recipient"] == "emp_456"


@pytest.mark.anyio
async def test_list_communications_with_filters(mock_api, ctx):
    mock_api.get("/communications").mock(
        return_value=httpx.Response(
            200,
            json={"next": None, "previous": None, "results": [{"id": "comm_001"}]},
        )
    )
    result = await list_communications(
        ctx,
        company="com_123",
        start_date="2026-01-01",
        type="email",
        recipient="emp_456",
    )
    assert result["results"] == [{"id": "comm_001"}]
    req = mock_api.get("/communications").calls.last.request
    assert req.url.params["company"] == "com_123"
    assert req.url.params["start_date"] == "2026-01-01"
    assert req.url.params["type"] == "email"
    assert req.url.params["recipient"] == "emp_456"
    assert "end_date" not in req.url.params


@pytest.mark.anyio
async def test_create_communication(mock_api, ctx):
    mock_api.post("/communications").mock(
        return_value=httpx.Response(201, json={"id": "comm_new"})
    )
    result = await create_communication(ctx, company="com_001", type="email")
    assert result["id"] == "comm_new"


@pytest.mark.anyio
async def test_list_usage_summaries(mock_api, ctx):
    mock_api.get("/usage/summaries").mock(
        return_value=httpx.Response(
            200,
            json={"next": None, "previous": None, "results": [{"id": "us_001"}]},
        )
    )
    result = await list_usage_summaries(ctx)
    assert result["results"] == [{"id": "us_001"}]


@pytest.mark.anyio
async def test_list_usage_summaries_with_filters(mock_api, ctx):
    mock_api.get("/usage/summaries").mock(
        return_value=httpx.Response(
            200,
            json={"next": None, "previous": None, "results": [{"id": "us_001"}]},
        )
    )
    result = await list_usage_summaries(
        ctx, company="com_123", category="payroll", period_start="2026-01-01"
    )
    assert result["results"] == [{"id": "us_001"}]
    req = mock_api.get("/usage/summaries").calls.last.request
    assert req.url.params["company"] == "com_123"
    assert req.url.params["category"] == "payroll"
    assert req.url.params["period_start"] == "2026-01-01"
    assert "period_end" not in req.url.params


@pytest.mark.anyio
async def test_list_usage_records_with_filters(mock_api, ctx):
    mock_api.get("/usage/records").mock(
        return_value=httpx.Response(
            200,
            json={"next": None, "previous": None, "results": [{"id": "ur_001"}]},
        )
    )
    result = await list_usage_records(
        ctx, company="com_123", resource_type="employee", period_start="2026-01-01"
    )
    assert result["results"] == [{"id": "ur_001"}]
    req = mock_api.get("/usage/records").calls.last.request
    assert req.url.params["company"] == "com_123"
    assert req.url.params["resource_type"] == "employee"
    assert req.url.params["period_start"] == "2026-01-01"


# The Check API routes integration resources under /integrations/. The flat
# /integration_* paths do not exist, so the API redirected them to its docs.


@pytest.mark.anyio
async def test_list_integration_partners(mock_api, ctx):
    route = mock_api.get("/integrations/partners").mock(
        return_value=httpx.Response(
            200,
            json={"next": None, "previous": None, "results": [{"id": "ipt_001"}]},
        )
    )
    result = await list_integration_partners(ctx, limit=5)
    assert result["results"] == [{"id": "ipt_001"}]
    assert route.calls.last.request.url.params["limit"] == "5"


@pytest.mark.anyio
async def test_get_integration_partner(mock_api, ctx):
    mock_api.get("/integrations/partners/ipt_001").mock(
        return_value=httpx.Response(200, json={"id": "ipt_001"})
    )
    assert (await get_integration_partner(ctx, "ipt_001"))["id"] == "ipt_001"


@pytest.mark.anyio
async def test_authorize_integration_partner_puts(mock_api, ctx):
    route = mock_api.put("/integrations/partners/ipt_001/authorize").mock(
        return_value=httpx.Response(200, json={"id": "ia_001"})
    )
    data = {"company": "com_123", "integration_permission": "ip_001"}
    result = await authorize_integration_partner(ctx, "ipt_001", data=data)
    assert result["id"] == "ia_001"
    assert json.loads(route.calls.last.request.content) == data


@pytest.mark.anyio
async def test_get_integration_permission(mock_api, ctx):
    mock_api.get("/integrations/permissions/ip_001").mock(
        return_value=httpx.Response(200, json={"id": "ip_001"})
    )
    assert (await get_integration_permission(ctx, "ip_001"))["id"] == "ip_001"


@pytest.mark.anyio
async def test_list_integration_permissions_with_filters(mock_api, ctx):
    mock_api.get("/integrations/permissions").mock(
        return_value=httpx.Response(
            200,
            json={"next": None, "previous": None, "results": [{"id": "ip_001"}]},
        )
    )
    result = await list_integration_permissions(ctx, integration_partner="ipt_123")
    assert result["results"] == [{"id": "ip_001"}]
    req = mock_api.get("/integrations/permissions").calls.last.request
    assert req.url.params["integration_partner"] == "ipt_123"


@pytest.mark.anyio
async def test_list_integration_accesses_with_filters(mock_api, ctx):
    mock_api.get("/integrations/accesses").mock(
        return_value=httpx.Response(
            200,
            json={"next": None, "previous": None, "results": [{"id": "ia_001"}]},
        )
    )
    result = await list_integration_accesses(ctx, company="com_123")
    assert result["results"] == [{"id": "ia_001"}]
    req = mock_api.get("/integrations/accesses").calls.last.request
    assert req.url.params["company"] == "com_123"


@pytest.mark.anyio
async def test_list_requirements_with_filters(mock_api, ctx):
    mock_api.get("/requirements").mock(
        return_value=httpx.Response(
            200,
            json={"next": None, "previous": None, "results": [{"id": "req_001"}]},
        )
    )
    result = await list_requirements(
        ctx, company="com_123", category="tax", status="pending"
    )
    assert result["results"] == [{"id": "req_001"}]
    req = mock_api.get("/requirements").calls.last.request
    assert req.url.params["company"] == "com_123"
    assert req.url.params["category"] == "tax"
    assert req.url.params["status"] == "pending"
    assert "requirement" not in req.url.params


@pytest.mark.anyio
async def test_list_accounting_integrations(mock_api, ctx):
    mock_api.get("/integrations/accounting").mock(
        return_value=httpx.Response(
            200,
            json={
                "next": None,
                "previous": None,
                "results": [{"id": "ai_x", "valid_token": True}],
            },
        )
    )
    result = await list_accounting_integrations(ctx, company="com_123")
    assert result["results"] == [{"id": "ai_x", "valid_token": True}]
    req = mock_api.get("/integrations/accounting").calls.last.request
    assert req.url.params["company"] == "com_123"
    assert "limit" not in req.url.params


@pytest.mark.anyio
async def test_sync_accounting(mock_api, ctx):
    mock_api.post("/integrations/accounting/ai_x/sync").mock(
        return_value=httpx.Response(
            200,
            json={
                "next": None,
                "previous": None,
                "results": [
                    {"id": "ais_001", "payroll": "pay_1", "status": "pending"},
                    {"id": "ais_002", "payroll": "pay_2", "status": "pending"},
                ],
            },
        )
    )
    result = await sync_accounting(
        ctx, "ai_x", payrolls=["pay_1", "pay_2"], resync=True
    )
    assert [r["payroll"] for r in result["results"]] == ["pay_1", "pay_2"]
    req = mock_api.post("/integrations/accounting/ai_x/sync").calls.last.request
    assert json.loads(req.content) == {"payrolls": ["pay_1", "pay_2"], "resync": True}


@pytest.mark.anyio
async def test_sync_accounting_omits_resync_when_not_passed(mock_api, ctx):
    mock_api.post("/integrations/accounting/ai_x/sync").mock(
        return_value=httpx.Response(
            200,
            json={
                "next": None,
                "previous": None,
                "results": [{"id": "ais_001", "payroll": "pay_1", "status": "pending"}],
            },
        )
    )
    await sync_accounting(ctx, "ai_x", payrolls=["pay_1"])
    req = mock_api.post("/integrations/accounting/ai_x/sync").calls.last.request
    assert json.loads(req.content) == {"payrolls": ["pay_1"]}


@pytest.mark.anyio
async def test_list_accounting_sync_attempts(mock_api, ctx):
    mock_api.get("/integrations/accounting/ai_x/sync/attempts").mock(
        return_value=httpx.Response(
            200,
            json={
                "next": None,
                "previous": None,
                "results": [
                    {
                        "id": "ais_001",
                        "payroll": "pay_1",
                        "status": "failure",
                        "failure_reason": "Refresh Token is invalid.",
                    }
                ],
            },
        )
    )
    result = await list_accounting_sync_attempts(ctx, "ai_x", payroll="pay_1")
    assert result["results"][0]["failure_reason"] == "Refresh Token is invalid."
    req = mock_api.get("/integrations/accounting/ai_x/sync/attempts").calls.last.request
    assert req.url.params["payroll"] == "pay_1"
    assert "cursor" not in req.url.params


@pytest.mark.anyio
async def test_list_accounting_accounts(mock_api, ctx):
    route = mock_api.get("/integrations/accounting/ai_x/accounts").mock(
        return_value=httpx.Response(
            200,
            json={"next": None, "previous": None, "results": [{"id": "aia_001"}]},
        )
    )
    result = await list_accounting_accounts(ctx, "ai_x", limit=5)
    assert result["results"] == [{"id": "aia_001"}]
    assert route.calls.last.request.url.params["limit"] == "5"


@pytest.mark.anyio
async def test_refresh_accounting_accounts(mock_api, ctx):
    route = mock_api.post("/integrations/accounting/ai_x/accounts/refresh").mock(
        return_value=httpx.Response(
            200,
            json={"next": None, "previous": None, "results": [{"id": "aia_001"}]},
        )
    )
    result = await refresh_accounting_accounts(ctx, "ai_x")
    assert result["results"] == [{"id": "aia_001"}]
    assert route.called


@pytest.mark.anyio
async def test_get_accounting_mappings(mock_api, ctx):
    route = mock_api.get("/integrations/accounting/ai_x/mappings").mock(
        return_value=httpx.Response(200, json={"type": "basic", "active": True})
    )
    result = await get_accounting_mappings(ctx, "ai_x")
    assert result["type"] == "basic"
    assert route.called


@pytest.mark.anyio
async def test_validate_address(mock_api, ctx):
    mock_api.post("/addresses/validate").mock(
        return_value=httpx.Response(200, json={"valid": True})
    )
    result = await validate_address(
        ctx, line1="123 Main St", city="Anytown", state="CA", postal_code="12345"
    )
    assert result["valid"] is True


@pytest.mark.anyio
async def test_get_applied_for_ids_report(mock_api, ctx):
    mock_api.get("/reports/applied_for_ids_detailed").mock(
        return_value=httpx.Response(200, json={"results": [{"company": "com_001"}]})
    )
    result = await get_applied_for_ids_report(ctx)
    assert result == {"results": [{"company": "com_001"}]}


@pytest.mark.anyio
async def test_get_applied_for_ids_report_as_csv(mock_api, ctx):
    route = mock_api.get("/reports/applied_for_ids_detailed").mock(
        return_value=httpx.Response(
            200,
            text="company,ssn\ncom_001,applied\n",
            headers={"content-type": "text/csv"},
        )
    )
    result = await get_applied_for_ids_report(ctx, response_format="csv")
    assert result == {"csv": "company,ssn\ncom_001,applied\n"}
    assert route.calls.last.request.headers["accept"] == "text/csv"


@pytest.mark.anyio
async def test_get_applied_for_ids_report_rejects_unknown_format(mock_api, ctx):
    route = mock_api.get("/reports/applied_for_ids_detailed")
    result = await get_applied_for_ids_report(ctx, response_format="xml")
    assert result == {
        "error": True,
        "detail": "Unknown response_format: 'xml'. Valid values: json, csv.",
    }
    assert not route.called


USER = {
    "id": "usr_8Wd2LkXJ0yTq4mHvR3sN",
    "first_name": "Jane",
    "last_name": "Doe",
    "email": "jane.doe@example.com",
    "created_at": "2025-06-11T14:32:08.512946Z",
    "status": "active",
}


@pytest.mark.anyio
async def test_list_company_groups_users_filter(mock_api, ctx):
    route = mock_api.get("/company_groups").mock(
        return_value=httpx.Response(
            200, json={"next": None, "previous": None, "results": []}
        )
    )
    await list_company_groups(ctx, users=["usr_a", "usr_b"], limit=10)
    req = route.calls.last.request
    assert req.url.params.get_list("users") == ["usr_a", "usr_b"]
    assert req.url.params.get("limit") == "10"


@pytest.mark.anyio
async def test_create_company_group(mock_api, ctx):
    mock_api.post("/company_groups").mock(
        return_value=httpx.Response(
            201,
            json={
                "id": "company_group_abc",
                "label": "Ops",
                "created_at": "2025-06-11T14:32:08.512946Z",
                "companies": [],
                "users": [],
            },
        )
    )
    result = await create_company_group(
        ctx,
        "Ops",
        companies=["com_1"],
        users=["usr_1"],
        idempotency_key="idem-create",
    )
    assert result["label"] == "Ops"
    req = mock_api.post("/company_groups").calls.last.request
    assert json.loads(req.content) == {
        "label": "Ops",
        "companies": ["com_1"],
        "users": ["usr_1"],
    }
    assert req.headers["X-Idempotency-Key"] == "idem-create"


_GROUP = {
    "id": "company_group_abc",
    "label": "Ops",
    "created_at": "2025-06-11T14:32:08.512946Z",
    "companies": ["com_1"],
    "users": ["usr_1"],
}


@pytest.mark.anyio
async def test_get_company_group(mock_api, ctx):
    mock_api.get("/company_groups/company_group_abc").mock(
        return_value=httpx.Response(200, json=_GROUP)
    )
    result = await get_company_group(ctx, "company_group_abc")
    assert result["companies"] == ["com_1"]
    assert result["users"] == ["usr_1"]


@pytest.mark.anyio
async def test_delete_company_group(mock_api, ctx):
    route = mock_api.delete("/company_groups/company_group_abc").mock(
        return_value=httpx.Response(204)
    )
    await delete_company_group(ctx, "company_group_abc")
    assert route.called


def test_delete_company_group_is_destructive():
    from mcp_server_check.tool_filter import is_destructive_tool

    assert is_destructive_tool("delete_company_group")
    assert not is_destructive_tool("get_company_group")


@pytest.mark.anyio
async def test_update_company_group_label_only(mock_api, ctx):
    mock_api.patch("/company_groups/pcg_abc").mock(
        return_value=httpx.Response(
            200,
            json={
                "id": "pcg_abc",
                "name": "renamed",
                "companies": [],
                "users": [],
            },
        )
    )
    result = await update_company_group(
        ctx, "pcg_abc", label="renamed", idempotency_key="idem-1"
    )
    assert result["name"] == "renamed"
    req = mock_api.patch("/company_groups/pcg_abc").calls.last.request
    assert json.loads(req.content) == {"label": "renamed"}
    assert req.headers["X-Idempotency-Key"] == "idem-1"


@pytest.mark.anyio
async def test_update_company_group_omits_unset_fields(mock_api, ctx):
    mock_api.patch("/company_groups/pcg_abc").mock(
        return_value=httpx.Response(200, json={"id": "pcg_abc"})
    )
    await update_company_group(ctx, "pcg_abc", companies=["com_1", "com_2"])
    req = mock_api.patch("/company_groups/pcg_abc").calls.last.request
    assert json.loads(req.content) == {"companies": ["com_1", "com_2"]}
    assert "X-Idempotency-Key" not in req.headers


@pytest.mark.anyio
async def test_list_users(mock_api, ctx):
    route = mock_api.get("/users").mock(
        return_value=httpx.Response(
            200, json={"next": None, "previous": None, "results": [USER]}
        )
    )
    result = await list_users(ctx, limit=50, cursor="abc")

    # No summary shaping for usr_: the object is already six fields.
    assert result["results"] == [USER]
    assert route.calls.last.request.url.params["limit"] == "50"
    assert route.calls.last.request.url.params["cursor"] == "abc"


@pytest.mark.anyio
async def test_list_users_sends_no_params_by_default(mock_api, ctx):
    route = mock_api.get("/users").mock(
        return_value=httpx.Response(
            200, json={"next": None, "previous": None, "results": []}
        )
    )
    await list_users(ctx)

    assert dict(route.calls.last.request.url.params) == {}


@pytest.mark.anyio
async def test_get_user(mock_api, ctx):
    mock_api.get("/users/usr_8Wd2LkXJ0yTq4mHvR3sN").mock(
        return_value=httpx.Response(200, json=USER)
    )
    result = await get_user(ctx, "usr_8Wd2LkXJ0yTq4mHvR3sN")

    assert result == USER


@pytest.mark.anyio
async def test_get_user_accepts_a_legacy_uuid(mock_api, ctx):
    uuid = "3f2d1c0b-1234-4abc-9def-0123456789ab"
    mock_api.get(f"/users/{uuid}").mock(return_value=httpx.Response(200, json=USER))

    assert (await get_user(ctx, uuid))["id"] == USER["id"]


def test_users_docstrings_describe_the_public_user_object():
    """The stubs describe the public API representation (the-user-object in
    the docs) and nothing Console-specific."""
    for fn in (list_users, get_user):
        doc = fn.__doc__ or ""
        for field in ("id", "first_name", "last_name", "email", "created_at", "status"):
            assert field in doc, (fn.__name__, field)
        assert "Console sessions" not in doc
        assert "console_user_type" not in doc
