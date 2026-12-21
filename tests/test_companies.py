"""Tests for company tools."""

from __future__ import annotations

import json

import httpx
import pytest
from mcp_server_check.tools.companies import (
    create_company,
    get_company_benefit_aggregations,
    get_company_funding_wire_details,
    get_company_paydays,
    get_company_wire_drawdown_enrollment,
    get_company_report,
    list_companies,
    list_signatories,
    onboard_company,
    simulate_publish_contractor_tax_statements,
    simulate_publish_employee_tax_statements,
    simulate_unpublish_contractor_tax_statements,
    simulate_unpublish_employee_tax_statements,
    start_implementation,
    update_company,
)

BASE_URL = "https://sandbox.checkhq.com"


@pytest.mark.anyio
async def test_list_companies_with_implementation_status(mock_api, ctx):
    route = mock_api.get("/companies").mock(
        return_value=httpx.Response(
            200,
            json={
                "next": None,
                "previous": None,
                "results": [
                    {
                        "id": "com_001",
                        "legal_name": "Test Co",
                        "trade_name": "Test",
                        "pay_frequency": "biweekly",
                        "onboard": {"status": "blocking"},
                        "implementation": {"status": "needs_attention"},
                    }
                ],
            },
        )
    )
    result = await list_companies(ctx, implementation_status="needs_attention")
    assert result["result_count"] == 1
    assert result["results"][0]["onboard"] == {"status": "blocking"}
    assert result["results"][0]["implementation"] == {"status": "needs_attention"}
    assert "implementation_status=needs_attention" in str(route.calls[0].request.url)


@pytest.mark.anyio
async def test_list_companies_with_metadata_filter(mock_api, ctx):
    route = mock_api.get("/companies").mock(
        return_value=httpx.Response(
            200,
            json={"next": None, "previous": None, "results": [{"id": "com_001"}]},
        )
    )
    await list_companies(ctx, metadata={"external_id": "123"})
    assert "metadata%5Bexternal_id%5D=123" in str(route.calls[0].request.url)


@pytest.mark.anyio
async def test_create_company(mock_api, ctx):
    mock_api.post("/companies").mock(
        return_value=httpx.Response(201, json={"id": "com_new", "legal_name": "New Co"})
    )
    result = await create_company(ctx, legal_name="New Co")
    assert result["id"] == "com_new"


@pytest.mark.anyio
async def test_update_company(mock_api, ctx):
    mock_api.patch("/companies/com_001").mock(
        return_value=httpx.Response(
            200, json={"id": "com_001", "legal_name": "Updated"}
        )
    )
    result = await update_company(ctx, company_id="com_001", legal_name="Updated")
    assert result["legal_name"] == "Updated"


@pytest.mark.anyio
async def test_create_company_with_mailing_address(mock_api, ctx):
    mock_api.post("/companies").mock(
        return_value=httpx.Response(201, json={"id": "com_new", "legal_name": "New Co"})
    )
    mailing = {
        "line1": "PO Box 456",
        "city": "Albany",
        "state": "NY",
        "postal_code": "12201",
    }
    await create_company(ctx, legal_name="New Co", mailing_address=mailing)
    body = json.loads(mock_api.post("/companies").calls.last.request.content)
    assert body["mailing_address"] == mailing


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("kwargs", "expected"),
    [
        ({"clear_fields": ["mailing_address"]}, {"mailing_address": None}),
        ({"clear_fields": []}, {}),
    ],
)
async def test_update_company_clear_mailing_address(mock_api, ctx, kwargs, expected):
    route = mock_api.patch("/companies/com_001").mock(
        return_value=httpx.Response(200, json={"id": "com_001"})
    )
    await update_company(ctx, company_id="com_001", **kwargs)
    assert json.loads(route.calls.last.request.content) == expected


@pytest.mark.anyio
async def test_update_company_rejects_mailing_address_clear_conflict(mock_api, ctx):
    with pytest.raises(
        ValueError,
        match="Pass either a value or clear_fields for mailing_address, not both.",
    ):
        await update_company(
            ctx,
            company_id="com_001",
            mailing_address={"line1": "PO Box 456"},
            clear_fields=["mailing_address"],
        )


@pytest.mark.anyio
async def test_onboard_company(mock_api, ctx):
    mock_api.post("/companies/com_001/onboard").mock(
        return_value=httpx.Response(200, json={"id": "com_001", "status": "active"})
    )
    result = await onboard_company(ctx, company_id="com_001")
    assert result["status"] == "active"


@pytest.mark.anyio
async def test_onboard_company_field_permissions(mock_api, ctx):
    route = mock_api.post("/companies/com_001/onboard").mock(
        return_value=httpx.Response(
            200, json={"url": "https://onboard.checkhq.com/..."}
        )
    )
    await onboard_company(
        ctx,
        company_id="com_001",
        field_permissions={"company:legal_name": "read"},
    )
    assert route.calls[0].request.content is not None
    body = json.loads(route.calls[0].request.content)
    assert body["field_permissions"] == {"company:legal_name": "read"}


@pytest.mark.anyio
async def test_onboard_company_field_permissions_read_if_present(mock_api, ctx):
    route = mock_api.post("/companies/com_001/onboard").mock(
        return_value=httpx.Response(
            200, json={"url": "https://onboard.checkhq.com/..."}
        )
    )
    await onboard_company(
        ctx,
        company_id="com_001",
        field_permissions={"company:address": "read_if_present"},
    )
    body = json.loads(route.calls[0].request.content)
    assert body["field_permissions"] == {"company:address": "read_if_present"}


@pytest.mark.anyio
async def test_onboard_company_signatory(mock_api, ctx):
    route = mock_api.post("/companies/com_001/onboard").mock(
        return_value=httpx.Response(
            200, json={"url": "https://onboard.checkhq.com/..."}
        )
    )
    await onboard_company(ctx, company_id="com_001", signatory="sig_001")
    body = json.loads(route.calls[0].request.content)
    assert body == {"signatory": "sig_001"}


@pytest.mark.anyio
async def test_onboard_company_signer_fields(mock_api, ctx):
    route = mock_api.post("/companies/com_001/onboard").mock(
        return_value=httpx.Response(
            200, json={"url": "https://onboard.checkhq.com/..."}
        )
    )
    await onboard_company(
        ctx,
        company_id="com_001",
        signer_name="Tony Stark",
        signer_title="Officer",
        email="tony@example.com",
    )
    body = json.loads(route.calls[0].request.content)
    assert body == {
        "signer_name": "Tony Stark",
        "signer_title": "Officer",
        "email": "tony@example.com",
    }


@pytest.mark.anyio
async def test_get_company_wire_drawdown_enrollment(mock_api, ctx):
    route = mock_api.get("/companies/com_001/wire_drawdown_enrollment").mock(
        return_value=httpx.Response(
            200,
            json={
                "status": "authorized",
                "wire_details": {"account_number": "3081992471"},
                "bank_account": "bnk_wiredrawdown1",
                "signer_name": "Ada Lovelace",
                "signer_title": "CEO",
                "authorized_at": "2026-11-03T17:00:00Z",
            },
        )
    )
    result = await get_company_wire_drawdown_enrollment(ctx, company_id="com_001")
    assert result["status"] == "authorized"
    assert result["bank_account"] == "bnk_wiredrawdown1"
    assert route.calls[0].request.url.path.endswith(
        "/companies/com_001/wire_drawdown_enrollment"
    )


@pytest.mark.anyio
async def test_get_company_paydays(mock_api, ctx):
    route = mock_api.get("/companies/com_001/paydays").mock(
        return_value=httpx.Response(200, json={"paydays": ["2026-01-15"]})
    )
    result = await get_company_paydays(
        ctx, company_id="com_001", start_date="2026-01-01"
    )
    assert result["paydays"] == ["2026-01-15"]
    params = route.calls[0].request.url.params
    # The paydays endpoint reads `start` and has no end-date parameter.
    assert params["start"] == "2026-01-01"
    assert "start_date" not in params
    assert "end_date" not in params


@pytest.mark.anyio
async def test_get_company_paydays_sends_processing_period_and_funding_method(
    mock_api, ctx
):
    route = mock_api.get("/companies/com_001/paydays").mock(
        return_value=httpx.Response(200, json={"paydays": []})
    )
    await get_company_paydays(
        ctx,
        company_id="com_001",
        start_date="2026-01-01",
        processing_period="one_day",
        funding_payment_method="wire",
    )
    params = route.calls[0].request.url.params
    assert params["processing_period"] == "one_day"
    assert params["funding_payment_method"] == "wire"


def _payday_page(n: int) -> dict:
    return {
        "next": "https://api.checkhq.com/companies/com_001/paydays?start=2027-01-01",
        "previous": None,
        "results": [
            {
                "payday": f"2026-{1 + i // 28:02d}-{1 + i % 28:02d}",
                "approval_deadline": "x",
            }
            for i in range(n)
        ],
    }


@pytest.mark.anyio
async def test_get_company_paydays_keeps_the_first_30_by_default(mock_api, ctx):
    mock_api.get("/companies/com_001/paydays").mock(
        return_value=httpx.Response(200, json=_payday_page(252))
    )
    result = await get_company_paydays(ctx, company_id="com_001")
    assert len(result["results"]) == 30
    assert result["results_omitted"] == 222
    # The API's next link jumps a year ahead, past the dropped paydays.
    assert "next" not in result
    assert "previous" not in result
    last = result["results"][-1]["payday"]
    assert f"start_date after {last}" in result["hint"]


@pytest.mark.anyio
async def test_get_company_paydays_limit_none_returns_the_whole_window(mock_api, ctx):
    page = _payday_page(252)
    mock_api.get("/companies/com_001/paydays").mock(
        return_value=httpx.Response(200, json=page)
    )
    result = await get_company_paydays(ctx, company_id="com_001", limit=None)
    assert result == page


@pytest.mark.anyio
async def test_get_company_paydays_under_the_limit_is_untouched(mock_api, ctx):
    page = _payday_page(5)
    mock_api.get("/companies/com_001/paydays").mock(
        return_value=httpx.Response(200, json=page)
    )
    result = await get_company_paydays(ctx, company_id="com_001", limit=10)
    assert result == page


@pytest.mark.anyio
async def test_get_company_paydays_rejects_a_limit_below_one(mock_api, ctx):
    with pytest.raises(ValueError, match="limit"):
        await get_company_paydays(ctx, company_id="com_001", limit=0)


@pytest.mark.anyio
async def test_get_company_funding_wire_details(mock_api, ctx):
    wire_details = {
        "account_number": "3302826020",
        "routing_number": "121140399",
        "bank_name": "Silicon Valley Bank",
        "account_name": "SVB for benefit of CHECK TECHNOLOGIES",
        "account_address": "3003 Tasman Drive, Santa Clara, CA 95054",
    }
    route = mock_api.get("/companies/com_001/funding_wire_details").mock(
        return_value=httpx.Response(200, json=wire_details)
    )
    result = await get_company_funding_wire_details(ctx, company_id="com_001")
    assert result == wire_details
    assert route.called


@pytest.mark.anyio
async def test_get_company_benefit_aggregations_sends_start_end(mock_api, ctx):
    """benefit_aggregations reads `start`/`end`; `start_date` silently defaults to YTD."""
    route = mock_api.get("/companies/com_001/benefit_aggregations").mock(
        return_value=httpx.Response(200, json={"aggregations": []})
    )
    await get_company_benefit_aggregations(
        ctx, company_id="com_001", start_date="2026-01-01", end_date="2026-03-31"
    )
    params = route.calls[0].request.url.params
    assert params["start"] == "2026-01-01"
    assert params["end"] == "2026-03-31"
    assert "start_date" not in params


@pytest.mark.anyio
async def test_get_company_report_sends_start_end_not_start_date(mock_api, ctx):
    """The reports endpoints read `start`/`end`; `start_date` is silently ignored."""
    route = mock_api.get("/companies/com_001/reports/tax_liabilities").mock(
        return_value=httpx.Response(200, json={"report": "data"})
    )
    result = await get_company_report(
        ctx,
        company_id="com_001",
        report_type="tax_liabilities",
        start_date="2026-01-01",
        end_date="2026-01-31",
    )
    assert result["report"] == "data"
    params = route.calls[0].request.url.params
    assert params["start"] == "2026-01-01"
    assert params["end"] == "2026-01-31"
    assert "start_date" not in params
    assert "end_date" not in params


@pytest.mark.anyio
@pytest.mark.parametrize("report_type", ["payroll_journal", "payroll_summary"])
async def test_get_company_report_returns_directly_when_fast_enough(
    mock_api, ctx, report_type
):
    """Most journal/summary requests finish in seconds and must not be deferred."""
    route = mock_api.get(f"/companies/com_001/reports/{report_type}").mock(
        return_value=httpx.Response(200, json={"report": "data"})
    )
    result = await get_company_report(
        ctx,
        company_id="com_001",
        report_type=report_type,
        start_date="2026-01-01",
        end_date="2026-12-31",
    )
    assert result["report"] == "data"
    params = route.calls[0].request.url.params
    assert params["start"] == "2026-01-01"
    assert params["end"] == "2026-12-31"


@pytest.mark.anyio
async def test_get_company_report_returns_the_timeout_error(mock_api, ctx):
    """Remedies are added by RecoveryMiddleware or the CLI, which know the filter."""
    mock_api.get("/companies/com_001/reports/payroll_journal").mock(
        side_effect=httpx.ReadTimeout("timed out")
    )
    result = await get_company_report(
        ctx,
        company_id="com_001",
        report_type="payroll_journal",
        start_date="2020-01-01",
        end_date="2026-12-31",
    )
    assert result == {"error": True, "timeout": True, "detail": "timed out"}


@pytest.mark.anyio
async def test_get_company_report_csv_requests_csv_rendering(mock_api, ctx):
    """response_format='csv' asks the API for its CSV rendering and returns it as text."""
    csv_body = "Employee,Gross Pay\nJane Doe,1000.00\n"
    route = mock_api.get("/companies/com_001/reports/tax_liabilities").mock(
        return_value=httpx.Response(
            200, text=csv_body, headers={"Content-Type": "text/csv"}
        )
    )
    result = await get_company_report(
        ctx,
        company_id="com_001",
        report_type="tax_liabilities",
        start_date="2026-01-01",
        end_date="2026-03-31",
        response_format="csv",
    )
    assert result == {"csv": csv_body}
    assert route.calls[0].request.headers["Accept"] == "text/csv"
    assert route.calls[0].request.url.params["start"] == "2026-01-01"


@pytest.mark.anyio
async def test_get_company_report_csv_rejects_a_non_csv_response(mock_api, ctx):
    mock_api.get("/companies/com_001/reports/tax_liabilities").mock(
        return_value=httpx.Response(200, json={"results": []})
    )
    result = await get_company_report(
        ctx,
        company_id="com_001",
        report_type="tax_liabilities",
        response_format="csv",
    )
    assert result == {
        "error": True,
        "detail": "Expected a CSV response, got application/json.",
    }


@pytest.mark.anyio
async def test_get_company_report_json_is_the_default_format(mock_api, ctx):
    route = mock_api.get("/companies/com_001/reports/payroll_summary").mock(
        return_value=httpx.Response(200, json={"report": "data"})
    )
    await get_company_report(
        ctx,
        company_id="com_001",
        report_type="payroll_summary",
        start_date="2026-01-01",
        end_date="2026-01-31",
    )
    assert route.calls[0].request.headers["Accept"] != "text/csv"


@pytest.mark.anyio
async def test_get_company_report_rejects_unknown_format(mock_api, ctx):
    result = await get_company_report(
        ctx,
        company_id="com_001",
        report_type="payroll_journal",
        response_format="xml",
    )
    assert result["error"] is True
    assert "response_format" in result["detail"]


@pytest.mark.anyio
async def test_get_company_report_csv_error_keeps_status(mock_api, ctx):
    mock_api.get("/companies/com_001/reports/payroll_journal").mock(
        return_value=httpx.Response(400, text="Invalid date range")
    )
    result = await get_company_report(
        ctx,
        company_id="com_001",
        report_type="payroll_journal",
        response_format="csv",
    )
    assert result == {
        "error": True,
        "status_code": 400,
        "detail": "Invalid date range",
    }


@pytest.mark.anyio
async def test_get_company_report_passes_payroll_ids(mock_api, ctx):
    """Explicit payroll IDs are the fast path and must reach the wire."""
    route = mock_api.get("/companies/com_001/reports/payroll_journal").mock(
        return_value=httpx.Response(200, json={"report": "data"})
    )
    await get_company_report(
        ctx,
        company_id="com_001",
        report_type="payroll_journal",
        payroll=["pay_001", "pay_002"],
        include_contractor_id=True,
    )
    url = str(route.calls[0].request.url)
    assert "payroll=pay_001" in url
    assert "payroll=pay_002" in url
    assert route.calls[0].request.url.params["include_contractor_id"] == "true"


@pytest.mark.anyio
async def test_get_company_report_w2_preview(mock_api, ctx):
    mock_api.get("/companies/com_001/reports/w2_preview").mock(
        return_value=httpx.Response(200, json={"report": "w2"})
    )
    result = await get_company_report(
        ctx, company_id="com_001", report_type="w2_preview", year="2025"
    )
    assert result["report"] == "w2"


@pytest.mark.anyio
async def test_get_company_report_no_params(mock_api, ctx):
    mock_api.get("/companies/com_001/reports/w4_exemption_status").mock(
        return_value=httpx.Response(200, json={"report": "w4"})
    )
    result = await get_company_report(
        ctx, company_id="com_001", report_type="w4_exemption_status"
    )
    assert result["report"] == "w4"


@pytest.mark.anyio
async def test_get_company_report_omits_dates_for_non_range_reports(mock_api, ctx):
    """w2_preview takes `year`; a stray start_date must not reach the wire."""
    route = mock_api.get("/companies/com_001/reports/w2_preview").mock(
        return_value=httpx.Response(200, json={"report": "w2"})
    )
    await get_company_report(
        ctx,
        company_id="com_001",
        report_type="w2_preview",
        year="2025",
        start_date="2026-01-01",
    )
    params = route.calls[0].request.url.params
    assert params["year"] == "2025"
    assert "start" not in params
    assert "start_date" not in params


@pytest.mark.anyio
async def test_get_company_report_invalid_type(mock_api, ctx):
    result = await get_company_report(
        ctx, company_id="com_001", report_type="nonexistent"
    )
    assert result["error"] is True
    assert "Unknown report_type" in result["detail"]


@pytest.mark.anyio
async def test_list_signatories(mock_api, ctx):
    mock_api.get("/companies/com_001/signatories").mock(
        return_value=httpx.Response(
            200,
            json={"next": None, "previous": None, "results": [{"id": "sig_001"}]},
        )
    )
    result = await list_signatories(ctx, company="com_001")
    assert result["results"] == [{"id": "sig_001"}]


@pytest.mark.anyio
async def test_start_implementation(mock_api, ctx):
    mock_api.post("/companies/com_001/start_implementation").mock(
        return_value=httpx.Response(200, json={"id": "com_001"})
    )
    result = await start_implementation(ctx, company_id="com_001")
    assert result["id"] == "com_001"


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("tool", "action"),
    [
        (simulate_publish_employee_tax_statements, "publish_employee_tax_statements"),
        (
            simulate_unpublish_employee_tax_statements,
            "unpublish_employee_tax_statements",
        ),
        (
            simulate_publish_contractor_tax_statements,
            "publish_contractor_tax_statements",
        ),
        (
            simulate_unpublish_contractor_tax_statements,
            "unpublish_contractor_tax_statements",
        ),
    ],
)
async def test_simulate_tax_statement_publishing(mock_api, ctx, tool, action):
    """The company-level simulate actions answer 200 with an empty body."""
    route = mock_api.post(f"/companies/com_001/simulate/{action}").mock(
        return_value=httpx.Response(200, content=b"")
    )
    result = await tool(ctx, company_id="com_001")
    assert route.called
    assert result == {"success": True}


@pytest.mark.anyio
async def test_simulate_publish_employee_tax_statements_passes_errors_through(
    mock_api, ctx
):
    mock_api.post("/companies/com_001/simulate/publish_employee_tax_statements").mock(
        return_value=httpx.Response(
            400,
            json={
                "error": {
                    "type": "validation_error",
                    "message": "No draft employee tax statements to publish for 2026.",
                }
            },
        )
    )
    result = await simulate_publish_employee_tax_statements(ctx, company_id="com_001")
    assert result["error"] is True
    assert result["status_code"] == 400
    assert "No draft" in result["detail"]["error"]["message"]
