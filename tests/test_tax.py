"""Tests for tax tools."""

from __future__ import annotations

import json

import httpx
import pytest

from mcp_server_check.tools.tax import (
    bulk_get_employee_tax_param_settings,
    bulk_update_employee_tax_param_settings,
    create_employee_tax_statement_overrides,
    delete_employee_tax_statement_override,
    get_company_tax_param_setting,
    get_company_tax_params,
    get_contractor_tax_statement,
    get_contractor_tax_statement_preview,
    get_contractor_tax_statement_preview_download,
    get_employee_tax_param_setting,
    get_employee_tax_params,
    get_employee_tax_statement_override,
    get_filing,
    get_tax,
    list_company_tax_elections,
    list_company_tax_param_settings,
    list_contractor_tax_statement_previews,
    list_contractor_tax_statements,
    list_employee_tax_elections,
    list_employee_tax_param_settings,
    list_employee_tax_params,
    list_employee_tax_statement_overrides,
    list_employee_tax_statements,
    list_filings,
    list_taxes,
    request_tax_package,
    simulate_publish_contractor_tax_statement,
    simulate_publish_employee_tax_statement,
    simulate_unpublish_contractor_tax_statement,
    simulate_unpublish_employee_tax_statement,
    update_company_tax_params,
    update_employee_tax_statement_override,
    update_employee_tax_elections,
)


_TAX_PARAM = {
    "id": "spa_001",
    "name": "EIN",
    "value": "12-3456789",
    "tax": "tax_fed",
    "jurisdiction": "US",
}


@pytest.mark.anyio
async def test_get_company_tax_params(mock_api, ctx):
    """A page with no cursor or limit, as before. ``next_cursor`` is derived
    from the full ``next`` URL the API returns, and ``next`` stays in place."""
    route = mock_api.get("/company_tax_params/com_001").mock(
        return_value=httpx.Response(
            200,
            json={
                "next": (
                    "https://api.checkhq.com/company_tax_params/com_001?cursor=cD0lNUIl"
                ),
                "previous": None,
                "results": [_TAX_PARAM],
            },
        )
    )
    result = await get_company_tax_params(ctx, company_id="com_001")
    assert result["results"] == [_TAX_PARAM]
    assert result["next_cursor"] == "cD0lNUIl"
    assert result["next"].endswith("?cursor=cD0lNUIl")
    assert "cursor" not in route.calls.last.request.url.params
    assert "limit" not in route.calls.last.request.url.params


@pytest.mark.anyio
async def test_get_company_tax_params_forwards_cursor_and_limit(mock_api, ctx):
    """The second page of a Pennsylvania employer's local tax params: the
    cursor and limit are forwarded as query params, and the last page's
    ``next_cursor`` is None."""
    route = mock_api.get("/company_tax_params/com_001").mock(
        return_value=httpx.Response(
            200,
            json={"next": None, "previous": None, "results": [_TAX_PARAM]},
        )
    )
    result = await get_company_tax_params(
        ctx, company_id="com_001", limit=50, cursor="cD0lNUIl"
    )
    params = route.calls.last.request.url.params
    assert params["cursor"] == "cD0lNUIl"
    assert params["limit"] == "50"
    assert result["next_cursor"] is None
    assert result["next"] is None


@pytest.mark.anyio
async def test_get_company_tax_params_error_has_no_cursor(mock_api, ctx):
    mock_api.get("/company_tax_params/com_404").mock(
        return_value=httpx.Response(404, json={"detail": "Not found."})
    )
    result = await get_company_tax_params(ctx, company_id="com_404")
    assert result["error"] is True
    assert "next_cursor" not in result


@pytest.mark.anyio
async def test_get_employee_tax_params_pages(mock_api, ctx):
    route = mock_api.get("/employee_tax_params/emp_001").mock(
        return_value=httpx.Response(
            200,
            json={
                "next": (
                    "https://api.checkhq.com/employee_tax_params/emp_001"
                    "?cursor=abc123&limit=10"
                ),
                "previous": None,
                "results": [{**_TAX_PARAM, "id": "spa_010"}],
            },
        )
    )
    result = await get_employee_tax_params(
        ctx, employee_id="emp_001", limit=10, cursor="prev"
    )
    params = route.calls.last.request.url.params
    assert params["cursor"] == "prev"
    assert params["limit"] == "10"
    assert result["results"] == [{**_TAX_PARAM, "id": "spa_010"}]
    assert result["next_cursor"] == "abc123"


@pytest.mark.anyio
async def test_get_employee_tax_params_last_page(mock_api, ctx):
    route = mock_api.get("/employee_tax_params/emp_001").mock(
        return_value=httpx.Response(
            200, json={"next": None, "previous": None, "results": []}
        )
    )
    result = await get_employee_tax_params(ctx, employee_id="emp_001")
    assert result["next_cursor"] is None
    assert "cursor" not in route.calls.last.request.url.params


@pytest.mark.anyio
async def test_update_company_tax_params(mock_api, ctx):
    mock_api.patch("/company_tax_params/com_001").mock(
        return_value=httpx.Response(200, json={"results": [{"id": "spa_001"}]})
    )
    result = await update_company_tax_params(
        ctx, company_id="com_001", data=[{"id": "spa_001", "value": "12-3456789"}]
    )
    assert result["results"] == [{"id": "spa_001"}]


@pytest.mark.anyio
async def test_list_employee_tax_params(mock_api, ctx):
    mock_api.get("/employee_tax_params").mock(
        return_value=httpx.Response(
            200,
            json={"next": None, "previous": None, "results": [{"id": "etp_001"}]},
        )
    )
    result = await list_employee_tax_params(ctx, company="com_456")
    assert result["results"] == [{"id": "etp_001"}]
    req = mock_api.get("/employee_tax_params").calls.last.request
    assert req.url.params["company"] == "com_456"


@pytest.mark.anyio
async def test_bulk_get_employee_tax_param_settings(mock_api, ctx):
    """GET /employee_tax_params/settings, the route the API serves. The old
    POST to /employee_tax_param_settings/bulk_get came back as a 302."""
    route = mock_api.get("/employee_tax_params/settings").mock(
        return_value=httpx.Response(
            200,
            json={
                "next": None,
                "previous": None,
                "results": [{"id": "spa_001", "employee": "emp_1", "value": "M"}],
            },
        )
    )
    result = await bulk_get_employee_tax_param_settings(
        ctx, company="com_1", employee=["emp_1", "emp_2"], as_of="2026-01-01"
    )
    assert result["results"] == [{"id": "spa_001", "employee": "emp_1", "value": "M"}]
    params = route.calls.last.request.url.params
    assert params["company"] == "com_1"
    assert params.get_list("employee") == ["emp_1", "emp_2"]
    assert params["as_of"] == "2026-01-01"


@pytest.mark.anyio
async def test_bulk_update_employee_tax_param_settings(mock_api, ctx):
    """PATCH /employee_tax_params/settings with a list body. The old POST to
    /employee_tax_param_settings/bulk_update is not a route (302 to the docs
    site), and the API rejects a non-list body with "Request body must be a
    list"."""
    route = mock_api.patch("/employee_tax_params/settings").mock(
        return_value=httpx.Response(
            200, json={"next": None, "previous": None, "results": [{"id": "spa_001"}]}
        )
    )
    update = {
        "id": "spa_001",
        "employee": "emp_1",
        "company": "com_1",
        "value": "0",
        "effective_start": "2026-01-01",
    }
    result = await bulk_update_employee_tax_param_settings(ctx, data=[update])
    assert result["results"] == [{"id": "spa_001"}]
    assert json.loads(route.calls.last.request.content) == [update]


def test_list_employee_tax_params_requires_company():
    """The API 400s without company, so the signature must not let it be left out."""
    import inspect

    param = inspect.signature(list_employee_tax_params).parameters["company"]
    assert param.default is inspect.Parameter.empty


@pytest.mark.anyio
async def test_list_company_tax_elections(mock_api, ctx):
    mock_api.get("/company_tax_elections").mock(
        return_value=httpx.Response(
            200,
            json={"next": None, "previous": None, "results": [{"id": "txe_001"}]},
        )
    )
    result = await list_company_tax_elections(ctx, company="com_001")
    assert result["results"] == [{"id": "txe_001"}]
    req = mock_api.get("/company_tax_elections").calls.last.request
    assert req.url.params["company"] == "com_001"


@pytest.mark.anyio
async def test_list_company_tax_elections_paginates(mock_api, ctx):
    mock_api.get("/company_tax_elections").mock(
        return_value=httpx.Response(
            200,
            json={"next": None, "previous": None, "results": [{"id": "txe_001"}]},
        )
    )
    await list_company_tax_elections(
        ctx, company="com_001", jurisdiction="pa", limit=100, cursor="abc123"
    )
    params = mock_api.get("/company_tax_elections").calls.last.request.url.params
    assert params["company"] == "com_001"
    assert params["jurisdiction"] == "pa"
    assert params["limit"] == "100"
    assert params["cursor"] == "abc123"


@pytest.mark.anyio
async def test_list_employee_tax_elections_with_filters(mock_api, ctx):
    mock_api.get("/employee_tax_elections").mock(
        return_value=httpx.Response(
            200,
            json={"next": None, "previous": None, "results": [{"id": "txe_001"}]},
        )
    )
    result = await list_employee_tax_elections(
        ctx,
        employee="emp_123",
        exemptible=True,
        jurisdiction="fed",
        limit=50,
        cursor="xyz789",
    )
    assert result["results"] == [{"id": "txe_001"}]
    req = mock_api.get("/employee_tax_elections").calls.last.request
    assert req.url.params["employee"] == "emp_123"
    assert req.url.params["exemptible"] == "true"
    assert req.url.params["jurisdiction"] == "fed"
    assert req.url.params["limit"] == "50"
    assert req.url.params["cursor"] == "xyz789"
    assert "as_of" not in req.url.params


@pytest.mark.anyio
async def test_update_employee_tax_elections(mock_api, ctx):
    route = mock_api.patch("/employee_tax_elections").mock(
        return_value=httpx.Response(200, json={"results": [{"id": "txe_001"}]})
    )
    election = {
        "id": "txe_001",
        "employee": "emp_123",
        "setting": {"exempt": True, "effective_start": "2026-01-01"},
    }
    result = await update_employee_tax_elections(ctx, data=[election])
    assert result["results"] == [{"id": "txe_001"}]
    assert json.loads(route.calls.last.request.content) == [election]


@pytest.mark.anyio
async def test_list_filings(mock_api, ctx):
    mock_api.get("/filings").mock(
        return_value=httpx.Response(
            200,
            json={
                "next": None,
                "previous": None,
                "results": [{"id": "com_fil_001"}],
            },
        )
    )
    result = await list_filings(ctx)
    assert result["results"] == [{"id": "com_fil_001"}]


@pytest.mark.anyio
async def test_list_filings_preserves_filing_fields(mock_api, ctx):
    # Filing IDs ("com_fil_...") must not be summarized with the company field
    # set, which would strip status/blocked_reasons/company. The longest-prefix
    # match in _detect_entity_prefix keeps the filing-specific fields.
    filing = {
        "id": "com_fil_001",
        "company": "com_123",
        "status": "blocked",
        "period": "q1",
        "year": 2025,
        "name": "CA DE 9 Q1 2025",
        "blocked_reasons": ["applied_for_tax_id"],
    }
    mock_api.get("/filings").mock(
        return_value=httpx.Response(
            200,
            json={"next": None, "previous": None, "results": [filing]},
        )
    )
    result = await list_filings(ctx)
    assert result["results"] == [filing]


@pytest.mark.anyio
async def test_list_employee_tax_params_with_filters(mock_api, ctx):
    mock_api.get("/employee_tax_params").mock(
        return_value=httpx.Response(
            200,
            json={"next": None, "previous": None, "results": [{"id": "etp_001"}]},
        )
    )
    result = await list_employee_tax_params(
        ctx, employee="emp_123", company="com_456", jurisdiction="CA"
    )
    assert result["results"] == [{"id": "etp_001"}]
    req = mock_api.get("/employee_tax_params").calls.last.request
    assert req.url.params["employee"] == "emp_123"
    assert req.url.params["company"] == "com_456"
    assert req.url.params["jurisdiction"] == "CA"
    assert "as_of" not in req.url.params


@pytest.mark.anyio
async def test_list_company_tax_param_settings_with_filters(mock_api, ctx):
    mock_api.get("/company_tax_params/com_001/settings").mock(
        return_value=httpx.Response(
            200,
            json={"next": None, "previous": None, "results": [{"id": "sps_001"}]},
        )
    )
    result = await list_company_tax_param_settings(
        ctx, company="com_001", as_of="2026-01-01", jurisdiction="CA"
    )
    assert result["results"] == [{"id": "sps_001"}]
    req = mock_api.get("/company_tax_params/com_001/settings").calls.last.request
    assert req.url.params["as_of"] == "2026-01-01"
    assert req.url.params["jurisdiction"] == "CA"


@pytest.mark.anyio
async def test_list_employee_tax_param_settings_with_filters(mock_api, ctx):
    mock_api.get("/employee_tax_params/emp_001/settings").mock(
        return_value=httpx.Response(
            200,
            json={"next": None, "previous": None, "results": [{"id": "sps_001"}]},
        )
    )
    result = await list_employee_tax_param_settings(
        ctx, employee="emp_001", jurisdiction="NY", submitter="employer"
    )
    assert result["results"] == [{"id": "sps_001"}]
    req = mock_api.get("/employee_tax_params/emp_001/settings").calls.last.request
    assert req.url.params["jurisdiction"] == "NY"
    assert req.url.params["submitter"] == "employer"


@pytest.mark.anyio
async def test_list_filings_with_filters(mock_api, ctx):
    mock_api.get("/filings").mock(
        return_value=httpx.Response(
            200,
            json={
                "next": None,
                "previous": None,
                "results": [{"id": "com_fil_001"}],
            },
        )
    )
    result = await list_filings(
        ctx,
        company="com_123",
        year=2025,
        period="q1",
        status="blocked",
        correction=["cor_abc", "cor_def"],
    )
    assert result["results"] == [{"id": "com_fil_001"}]
    req = mock_api.get("/filings").calls.last.request
    assert req.url.params["company"] == "com_123"
    assert req.url.params["year"] == "2025"
    assert req.url.params["period"] == "q1"
    assert req.url.params["status"] == "blocked"
    assert req.url.params.get_list("correction") == ["cor_abc", "cor_def"]


@pytest.mark.anyio
async def test_list_employee_tax_statement_overrides_with_filters(mock_api, ctx):
    mock_api.get("/employee_tax_statement_overrides").mock(
        return_value=httpx.Response(
            200,
            json={"next": None, "previous": None, "results": [{"id": "ets_ovr_001"}]},
        )
    )
    result = await list_employee_tax_statement_overrides(
        ctx, company="com_456", employee="emp_123", year=2026
    )
    assert result["results"] == [{"id": "ets_ovr_001"}]
    req = mock_api.get("/employee_tax_statement_overrides").calls.last.request
    assert req.url.params["company"] == "com_456"
    assert req.url.params["employee"] == "emp_123"
    assert req.url.params["year"] == "2026"


@pytest.mark.anyio
async def test_create_employee_tax_statement_overrides(mock_api, ctx):
    route = mock_api.post("/employee_tax_statement_overrides").mock(
        return_value=httpx.Response(
            200,
            json={
                "results": [
                    {
                        "id": "ets_ovr_001",
                        "company": "com_001",
                        "employee": "emp_001",
                        "year": 2026,
                    }
                ]
            },
        )
    )
    result = await create_employee_tax_statement_overrides(
        ctx,
        company="com_001",
        overrides=[
            {
                "employee": "emp_001",
                "year": 2026,
                "qualified_overtime_compensation": "900.00",
            }
        ],
        idempotency_key="idem-1",
    )
    assert result["results"][0]["id"] == "ets_ovr_001"
    req = route.calls.last.request
    assert req.headers["X-Idempotency-Key"] == "idem-1"
    assert json.loads(req.content) == {
        "company": "com_001",
        "overrides": [
            {
                "employee": "emp_001",
                "year": 2026,
                "qualified_overtime_compensation": "900.00",
            }
        ],
    }


@pytest.mark.anyio
async def test_update_employee_tax_statement_override(mock_api, ctx):
    route = mock_api.patch("/employee_tax_statement_overrides/ets_ovr_001").mock(
        return_value=httpx.Response(200, json={"id": "ets_ovr_001", "year": 2026})
    )
    result = await update_employee_tax_statement_override(
        ctx,
        override_id="ets_ovr_001",
        qualified_overtime_compensation="100.00",
        other_lines=[{"label": "PUCC", "amount": "50.00"}],
    )
    assert result["id"] == "ets_ovr_001"
    assert json.loads(route.calls.last.request.content) == {
        "qualified_overtime_compensation": "100.00",
        "other_lines": [{"label": "PUCC", "amount": "50.00"}],
    }


@pytest.mark.anyio
async def test_get_employee_tax_statement_override(mock_api, ctx):
    mock_api.get("/employee_tax_statement_overrides/ets_ovr_001").mock(
        return_value=httpx.Response(200, json={"id": "ets_ovr_001"})
    )
    result = await get_employee_tax_statement_override(ctx, override_id="ets_ovr_001")
    assert result["id"] == "ets_ovr_001"


@pytest.mark.anyio
async def test_delete_employee_tax_statement_override(mock_api, ctx):
    mock_api.delete("/employee_tax_statement_overrides/ets_ovr_001").mock(
        return_value=httpx.Response(200, json={"id": "ets_ovr_001"})
    )
    result = await delete_employee_tax_statement_override(
        ctx, override_id="ets_ovr_001"
    )
    assert result["id"] == "ets_ovr_001"


@pytest.mark.anyio
async def test_list_employee_tax_statements_with_filters(mock_api, ctx):
    mock_api.get("/employee_tax_statements").mock(
        return_value=httpx.Response(
            200,
            json={"next": None, "previous": None, "results": [{"id": "ets_001"}]},
        )
    )
    result = await list_employee_tax_statements(
        ctx,
        employee="emp_123",
        company="com_456",
        year=2025,
        form="vi_w2vi",
        published_from="2026-01-15T00:00:00Z",
    )
    assert result["results"] == [{"id": "ets_001"}]
    req = mock_api.get("/employee_tax_statements").calls.last.request
    assert req.url.params["employee"] == "emp_123"
    assert req.url.params["company"] == "com_456"
    assert req.url.params["year"] == "2025"
    assert req.url.params["form"] == "vi_w2vi"
    assert req.url.params["published_from"] == "2026-01-15T00:00:00Z"


@pytest.mark.anyio
async def test_list_employee_tax_statements_company_copy_bundle_filter(mock_api, ctx):
    mock_api.get("/employee_tax_statements").mock(
        return_value=httpx.Response(
            200,
            json={"next": None, "previous": None, "results": [{"id": "ets_001"}]},
        )
    )
    result = await list_employee_tax_statements(
        ctx,
        company_copy_bundle="doc_copy_d",
    )
    assert result["results"] == [{"id": "ets_001"}]
    req = mock_api.get("/employee_tax_statements").calls.last.request
    assert req.url.params["company_copy_bundle"] == "doc_copy_d"


@pytest.mark.anyio
async def test_list_employee_tax_statements_correction_filter(mock_api, ctx):
    mock_api.get("/employee_tax_statements").mock(
        return_value=httpx.Response(
            200,
            json={"next": None, "previous": None, "results": [{"id": "ets_001"}]},
        )
    )
    result = await list_employee_tax_statements(
        ctx,
        correction=["cor_abc", "cor_def"],
    )
    assert result["results"] == [{"id": "ets_001"}]
    req = mock_api.get("/employee_tax_statements").calls.last.request
    assert req.url.params.get_list("correction") == ["cor_abc", "cor_def"]


@pytest.mark.anyio
async def test_get_filing(mock_api, ctx):
    mock_api.get("/filings/com_fil_001").mock(
        return_value=httpx.Response(200, json={"id": "com_fil_001"})
    )
    result = await get_filing(ctx, filing_id="com_fil_001")
    assert result["id"] == "com_fil_001"


@pytest.mark.anyio
async def test_request_tax_package_statement_csv_format(mock_api, ctx):
    route = mock_api.post("/tax_packages").mock(
        return_value=httpx.Response(201, json={"id": "tax_pkg_002"})
    )
    await request_tax_package(
        ctx,
        company="com_001",
        employee_tax_statements=["ets_001"],
        statement_csv_format="with_ids",
    )
    assert json.loads(route.calls.last.request.content) == {
        "company": "com_001",
        "contents": {"employee_tax_statements": ["ets_001"]},
        "statement_csv_format": "with_ids",
    }


@pytest.mark.anyio
async def test_request_tax_package_with_filings(mock_api, ctx):
    route = mock_api.post("/tax_packages").mock(
        return_value=httpx.Response(
            201,
            json={
                "id": "tax_pkg_001",
                "company": "com_001",
                "contents": {
                    "employee_tax_statements": ["ets_001"],
                    "filings": ["com_fil_aaa", "com_fil_bbb"],
                },
            },
        )
    )
    result = await request_tax_package(
        ctx,
        company="com_001",
        employee_tax_statements=["ets_001"],
        filings=["com_fil_aaa", "com_fil_bbb"],
    )
    assert result["id"] == "tax_pkg_001"
    assert json.loads(route.calls.last.request.content) == {
        "company": "com_001",
        "contents": {
            "employee_tax_statements": ["ets_001"],
            "filings": ["com_fil_aaa", "com_fil_bbb"],
        },
    }


@pytest.mark.anyio
async def test_request_tax_package_with_contractor_statements(mock_api, ctx):
    route = mock_api.post("/tax_packages").mock(
        return_value=httpx.Response(
            201,
            json={
                "id": "tax_pkg_002",
                "company": "com_001",
                "contents": {
                    "employee_tax_statements": [],
                    "contractor_tax_statements": ["cts_001"],
                    "filings": [],
                },
            },
        )
    )
    result = await request_tax_package(
        ctx,
        company="com_001",
        contractor_tax_statements=["cts_001"],
    )
    assert result["id"] == "tax_pkg_002"
    assert json.loads(route.calls.last.request.content) == {
        "company": "com_001",
        "contents": {"contractor_tax_statements": ["cts_001"]},
    }


@pytest.mark.anyio
async def test_list_taxes(mock_api, ctx):
    mock_api.get("/taxes").mock(
        return_value=httpx.Response(
            200,
            json={
                "next": None,
                "previous": None,
                "results": [
                    {
                        "id": "tax_001",
                        "label": "Federal Income Tax",
                        "jurisdiction": "fed",
                        "payer": "employee",
                        "supported": True,
                        "remittable": True,
                        "effective_from": None,
                        "effective_to": None,
                    }
                ],
            },
        )
    )
    result = await list_taxes(ctx)
    assert result["result_count"] == 1
    assert result["results"][0]["id"] == "tax_001"
    assert result["results"][0]["payer"] == "employee"


@pytest.mark.anyio
async def test_list_taxes_with_filters(mock_api, ctx):
    route = mock_api.get("/taxes").mock(
        return_value=httpx.Response(
            200, json={"next": None, "previous": None, "results": []}
        )
    )
    await list_taxes(
        ctx,
        ids=["tax_001", "tax_002"],
        jurisdiction=["fed", "ny"],
        supported=True,
        remittable=False,
        effective=False,
        label_contains="unemployment",
        political_subdivision_code="461301",
        limit=100,
    )
    params = route.calls[0].request.url.params
    # Multi-value filters are sent as repeated params, not comma-joined.
    assert params.get_list("id") == ["tax_001", "tax_002"]
    assert params.get_list("jurisdiction") == ["fed", "ny"]
    assert params["supported"] == "true"
    assert params["remittable"] == "false"
    assert params["effective"] == "false"
    assert params["label_contains"] == "unemployment"
    assert params["political_subdivision_code"] == "461301"
    assert params["limit"] == "100"


@pytest.mark.anyio
async def test_get_tax(mock_api, ctx):
    mock_api.get("/taxes/tax_001").mock(
        return_value=httpx.Response(
            200,
            json={
                "id": "tax_001",
                "label": "Federal Income Tax",
                "jurisdiction": "fed",
                "payer": "employee",
                "supported": True,
                "remittable": True,
                "effective_from": None,
                "effective_to": None,
            },
        )
    )
    result = await get_tax(ctx, tax_id="tax_001")
    assert result["id"] == "tax_001"
    assert result["jurisdiction"] == "fed"


@pytest.mark.parametrize(
    "tool",
    [
        list_company_tax_param_settings,
        get_company_tax_param_setting,
        list_employee_tax_param_settings,
        get_employee_tax_param_setting,
    ],
)
def test_settings_tools_explain_value_versus_settings_history(tool):
    """An agent reading these descriptions must tell the in-force value apart
    from the write history, and know which same-date write is in force."""
    doc = " ".join(tool.__doc__.split())
    assert "``value`` and ``effective_start`` are the value in force" in doc
    assert "``settings[]`` lists every write" in doc
    assert "latest ``created_at`` is the one in force" in doc
    assert "not a change history" not in doc


# --- Tax statement publishing (sandbox simulation) ---


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("tool", "path"),
    [
        (
            simulate_publish_employee_tax_statement,
            "/employee_tax_statements/ets_001/simulate/publish",
        ),
        (
            simulate_unpublish_employee_tax_statement,
            "/employee_tax_statements/ets_001/simulate/unpublish",
        ),
    ],
)
async def test_simulate_employee_tax_statement_publishing(mock_api, ctx, tool, path):
    route = mock_api.post(path).mock(
        return_value=httpx.Response(
            200, json={"id": "ets_001", "publication_status": "draft"}
        )
    )
    result = await tool(ctx, statement_id="ets_001")
    assert route.called
    assert result["id"] == "ets_001"


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("tool", "path"),
    [
        (
            simulate_publish_contractor_tax_statement,
            "/contractor_tax_statements/cts_001/simulate/publish",
        ),
        (
            simulate_unpublish_contractor_tax_statement,
            "/contractor_tax_statements/cts_001/simulate/unpublish",
        ),
    ],
)
async def test_simulate_contractor_tax_statement_publishing(mock_api, ctx, tool, path):
    route = mock_api.post(path).mock(
        return_value=httpx.Response(
            200, json={"id": "cts_001", "publication_status": "draft"}
        )
    )
    result = await tool(ctx, statement_id="cts_001")
    assert route.called
    assert result["id"] == "cts_001"


# --- Contractor tax statements ---


@pytest.mark.anyio
async def test_list_contractor_tax_statements_with_filters(mock_api, ctx):
    mock_api.get("/contractor_tax_statements").mock(
        return_value=httpx.Response(
            200,
            json={"next": None, "previous": None, "results": [{"id": "cts_001"}]},
        )
    )
    result = await list_contractor_tax_statements(
        ctx,
        contractor="ctr_123",
        company="com_456",
        year=2025,
        publication_status="published",
        published_from="2026-01-15T00:00:00Z",
    )
    assert result["results"] == [{"id": "cts_001"}]
    req = mock_api.get("/contractor_tax_statements").calls.last.request
    assert req.url.params["contractor"] == "ctr_123"
    assert req.url.params["company"] == "com_456"
    assert req.url.params["year"] == "2025"
    assert req.url.params["publication_status"] == "published"
    assert req.url.params["published_from"] == "2026-01-15T00:00:00Z"


@pytest.mark.anyio
async def test_list_contractor_tax_statements_company_copy_bundle_filter(mock_api, ctx):
    mock_api.get("/contractor_tax_statements").mock(
        return_value=httpx.Response(
            200,
            json={"next": None, "previous": None, "results": [{"id": "cts_001"}]},
        )
    )
    result = await list_contractor_tax_statements(
        ctx,
        company_copy_bundle="doc_copy_d",
    )
    assert result["results"] == [{"id": "cts_001"}]
    req = mock_api.get("/contractor_tax_statements").calls.last.request
    assert req.url.params["company_copy_bundle"] == "doc_copy_d"


@pytest.mark.anyio
async def test_list_contractor_tax_statements_correction_filter(mock_api, ctx):
    mock_api.get("/contractor_tax_statements").mock(
        return_value=httpx.Response(
            200,
            json={"next": None, "previous": None, "results": [{"id": "cts_001"}]},
        )
    )
    result = await list_contractor_tax_statements(
        ctx,
        correction=["cor_abc", "cor_def"],
    )
    assert result["results"] == [{"id": "cts_001"}]
    req = mock_api.get("/contractor_tax_statements").calls.last.request
    assert req.url.params.get_list("correction") == ["cor_abc", "cor_def"]


@pytest.mark.anyio
async def test_get_contractor_tax_statement(mock_api, ctx):
    mock_api.get("/contractor_tax_statements/cts_001").mock(
        return_value=httpx.Response(
            200,
            json={
                "id": "cts_001",
                "contractor": "ctr_123",
                "company": "com_456",
                "year": 2025,
                "document": "doc_001",
                "published_at": None,
                "publication_status": "draft",
            },
        )
    )
    result = await get_contractor_tax_statement(ctx, statement_id="cts_001")
    assert result["id"] == "cts_001"
    assert result["publication_status"] == "draft"


# --- Contractor tax statement previews ---


@pytest.mark.anyio
async def test_list_contractor_tax_statement_previews_with_filters(mock_api, ctx):
    mock_api.get("/contractor_tax_statement_previews").mock(
        return_value=httpx.Response(
            200,
            json={"next": None, "previous": None, "results": [{"id": "cts_prv_001"}]},
        )
    )
    result = await list_contractor_tax_statement_previews(
        ctx,
        correction="cor_123",
        company="com_456",
        contractor="ctr_789",
        year=2025,
    )
    assert result["results"] == [{"id": "cts_prv_001"}]
    req = mock_api.get("/contractor_tax_statement_previews").calls.last.request
    assert req.url.params["correction"] == "cor_123"
    assert req.url.params["company"] == "com_456"
    assert req.url.params["contractor"] == "ctr_789"
    assert req.url.params["year"] == "2025"


@pytest.mark.anyio
async def test_get_contractor_tax_statement_preview(mock_api, ctx):
    mock_api.get("/contractor_tax_statement_previews/cts_prv_001").mock(
        return_value=httpx.Response(
            200,
            json={
                "id": "cts_prv_001",
                "contractor": "ctr_123",
                "company": "com_456",
                "year": 2025,
                "correction": "cor_789",
                "amends": None,
            },
        )
    )
    result = await get_contractor_tax_statement_preview(ctx, preview_id="cts_prv_001")
    assert result["id"] == "cts_prv_001"


@pytest.mark.anyio
async def test_get_contractor_tax_statement_preview_download(mock_api, ctx):
    mock_api.get("/contractor_tax_statement_previews/cts_prv_001/download").mock(
        return_value=httpx.Response(
            200,
            json={
                "download_url": "https://example.com/preview.pdf",
                "content_type": "application/pdf",
                "expires_at": "2026-01-01T00:00:00Z",
            },
        )
    )
    result = await get_contractor_tax_statement_preview_download(
        ctx, preview_id="cts_prv_001"
    )
    assert result["download_url"] == "https://example.com/preview.pdf"
