"""Tests for the Check MCP server."""

from __future__ import annotations

import json
import logging
from unittest import mock

import httpx
import pytest
from fastmcp import Client
from fastmcp.exceptions import ToolError
from mcp_server_check.helpers import (
    _extract_cursor,
    _format_list_response,
)
from mcp_server_check.server import (
    CheckMCP,
    _register_resources,
    _setup_dynamic_mode,
    lifespan,
    mcp,
    setup_tools,
)
from mcp_server_check.tool_filter import ToolFilter, is_write_tool
from mcp_server_check.tools import register_all
from mcp_server_check.tools.companies import get_company, list_companies
from mcp_server_check.tools.compensation import BENEFIT_TYPES
from mcp_server_check.tools.employees import get_employee, list_employees
from mcp_server_check.tools.payrolls import get_payroll, list_payrolls
from mcp_server_check.tools.workplaces import get_workplace, list_workplaces

from tests.test_code_mode import _attach_request, _FakeRequest

BASE_URL = "https://sandbox.checkhq.com"


# --- Helper to create servers with specific configurations ---


def _make_all_tools_server(tool_filter: ToolFilter | None = None) -> CheckMCP:
    """Create a CheckMCP instance in all-tools mode with the given static filter."""
    server = CheckMCP("Test")
    register_all(server, registry=server._registry)
    if tool_filter is not None:
        server._static_filter = tool_filter
    return server


def _make_dynamic_server(tool_filter: ToolFilter | None = None) -> CheckMCP:
    """Create a CheckMCP instance in dynamic mode."""
    server = CheckMCP("Test Dynamic", lifespan=lifespan)
    _setup_dynamic_mode(server)
    if tool_filter is not None:
        server._static_filter = tool_filter
    return server


# --- Unit tests for helpers ---


class TestExtractCursor:
    def test_extracts_cursor_from_url(self):
        url = "https://sandbox.checkhq.com/companies?cursor=abc123&limit=10"
        assert _extract_cursor(url) == "abc123"

    def test_returns_none_for_none(self):
        assert _extract_cursor(None) is None

    def test_returns_none_for_empty_string(self):
        assert _extract_cursor("") is None

    def test_returns_none_when_no_cursor_param(self):
        url = "https://sandbox.checkhq.com/companies?limit=10"
        assert _extract_cursor(url) is None


class TestFormatListResponse:
    def test_formats_paginated_response(self):
        data = {
            "next": "https://sandbox.checkhq.com/companies?cursor=next123",
            "previous": "https://sandbox.checkhq.com/companies?cursor=prev456",
            "results": [{"id": "com_1"}, {"id": "com_2"}],
        }
        result = _format_list_response(data)
        assert result == {
            "results": [{"id": "com_1"}, {"id": "com_2"}],
            "result_count": 2,
            "next_cursor": "next123",
            "previous_cursor": "prev456",
        }

    def test_handles_null_pagination(self):
        data = {
            "next": None,
            "previous": None,
            "results": [{"id": "com_1"}],
        }
        result = _format_list_response(data)
        assert result == {
            "results": [{"id": "com_1"}],
            "result_count": 1,
            "next_cursor": None,
            "previous_cursor": None,
        }

    def test_handles_missing_keys(self):
        result = _format_list_response({})
        assert result == {
            "results": [],
            "result_count": 0,
            "next_cursor": None,
            "previous_cursor": None,
        }

    def test_summarizes_known_entities(self):
        """Summary mode strips non-key fields from recognized entity types."""
        data = {
            "next": None,
            "previous": None,
            "results": [
                {
                    "id": "com_1",
                    "legal_name": "Acme",
                    "metadata": {"key": "val"},
                    "created_at": "2025-01-01",
                },
                {
                    "id": "com_2",
                    "legal_name": "Widget",
                    "metadata": {},
                    "ein": "12-3456789",
                },
            ],
        }
        result = _format_list_response(data, summarize=True)
        # Summarized results should only contain summary fields
        for r in result["results"]:
            assert "metadata" not in r
            assert "created_at" not in r
            assert "ein" not in r
            assert "id" in r
            assert "legal_name" in r

    def test_no_summarize_returns_full(self):
        """When summarize=False, all fields are preserved."""
        data = {
            "next": None,
            "previous": None,
            "results": [
                {"id": "com_1", "legal_name": "Acme", "metadata": {"key": "val"}},
            ],
        }
        result = _format_list_response(data, summarize=False)
        assert result["results"][0]["metadata"] == {"key": "val"}


# --- Integration tests calling tool functions directly ---


@pytest.mark.anyio
async def test_list_companies(mock_api, ctx):
    mock_api.get("/companies").mock(
        return_value=httpx.Response(
            200,
            json={
                "next": f"{BASE_URL}/companies?cursor=next_abc",
                "previous": None,
                "results": [
                    {"id": "com_001", "legal_name": "Acme Corp"},
                    {"id": "com_002", "legal_name": "Widget Inc"},
                ],
            },
        )
    )

    result = await list_companies(ctx)
    assert result["results"] == [
        {"id": "com_001", "legal_name": "Acme Corp"},
        {"id": "com_002", "legal_name": "Widget Inc"},
    ]
    assert result["next_cursor"] == "next_abc"
    assert result["previous_cursor"] is None


@pytest.mark.anyio
async def test_list_companies_with_params(mock_api, ctx):
    route = mock_api.get("/companies").mock(
        return_value=httpx.Response(
            200,
            json={"next": None, "previous": None, "results": [{"id": "com_001"}]},
        )
    )

    result = await list_companies(ctx, limit=5, active=True, cursor="abc")
    assert result["results"] == [{"id": "com_001"}]
    # Verify params were passed
    request = route.calls[0].request
    assert "limit=5" in str(request.url)
    assert "active=true" in str(request.url)
    assert "cursor=abc" in str(request.url)


@pytest.mark.anyio
async def test_get_company(mock_api, ctx):
    mock_api.get("/companies/com_001").mock(
        return_value=httpx.Response(
            200,
            json={"id": "com_001", "legal_name": "Acme Corp"},
        )
    )

    result = await get_company(ctx, company_id="com_001")
    assert result == {"id": "com_001", "legal_name": "Acme Corp"}


@pytest.mark.anyio
async def test_list_employees(mock_api, ctx):
    mock_api.get("/employees").mock(
        return_value=httpx.Response(
            200,
            json={
                "next": None,
                "previous": None,
                "results": [{"id": "emp_001", "first_name": "Jane"}],
            },
        )
    )

    result = await list_employees(ctx)
    assert result["results"] == [{"id": "emp_001", "first_name": "Jane"}]


@pytest.mark.anyio
async def test_get_employee(mock_api, ctx):
    mock_api.get("/employees/emp_001").mock(
        return_value=httpx.Response(
            200,
            json={"id": "emp_001", "first_name": "Jane"},
        )
    )

    result = await get_employee(ctx, employee_id="emp_001")
    assert result == {"id": "emp_001", "first_name": "Jane"}


@pytest.mark.anyio
async def test_list_workplaces(mock_api, ctx):
    mock_api.get("/workplaces").mock(
        return_value=httpx.Response(
            200,
            json={
                "next": None,
                "previous": None,
                "results": [{"id": "wrk_001"}],
            },
        )
    )

    result = await list_workplaces(ctx)
    assert result["results"] == [{"id": "wrk_001"}]
    # 100, not the API's max of 500: a company with a workplace per remote
    # employee returned more than a program's 50,000-character result budget.
    req = mock_api.get("/workplaces").calls.last.request
    assert req.url.params["limit"] == "100"


@pytest.mark.anyio
async def test_get_workplace(mock_api, ctx):
    mock_api.get("/workplaces/wrk_001").mock(
        return_value=httpx.Response(
            200,
            json={"id": "wrk_001", "name": "HQ"},
        )
    )

    result = await get_workplace(ctx, workplace_id="wrk_001")
    assert result == {"id": "wrk_001", "name": "HQ"}


@pytest.mark.anyio
async def test_list_payrolls(mock_api, ctx):
    mock_api.get("/payrolls").mock(
        return_value=httpx.Response(
            200,
            json={
                "next": None,
                "previous": None,
                "results": [{"id": "pay_001"}],
            },
        )
    )

    result = await list_payrolls(ctx)
    assert result["results"] == [{"id": "pay_001"}]


@pytest.mark.anyio
async def test_get_payroll(mock_api, ctx):
    mock_api.get("/payrolls/pay_001").mock(
        return_value=httpx.Response(
            200,
            json={"id": "pay_001", "period_start": "2026-01-01"},
        )
    )

    result = await get_payroll(ctx, payroll_id="pay_001")
    assert result == {"id": "pay_001", "period_start": "2026-01-01"}


@pytest.mark.anyio
async def test_api_error_returns_error_dict(mock_api, ctx):
    mock_api.get("/companies/com_nonexistent").mock(
        return_value=httpx.Response(
            404,
            json={"error": "Not found"},
        )
    )

    result = await get_company(ctx, company_id="com_nonexistent")
    assert result["error"] is True
    assert result["status_code"] == 404


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("tool_mode", "tool_name", "arguments"),
    [
        ("all", "get_company", {"company_id": "com_bad"}),
        (
            "dynamic",
            "run_tool",
            {"tool_name": "get_company", "arguments": {"company_id": "com_bad"}},
        ),
    ],
)
async def test_api_error_is_mcp_tool_error(
    mock_api, monkeypatch, tool_mode, tool_name, arguments
):
    """A failed Check API call reaches MCP clients with isError set."""
    monkeypatch.setenv("CHECK_API_KEY", "test-key")
    monkeypatch.delenv("CHECK_API_BASE_URL", raising=False)
    mock_api.get("/companies/com_bad").mock(
        return_value=httpx.Response(400, json={"error": {"message": "Bad company"}})
    )
    server = CheckMCP("Test", lifespan=lifespan)
    setup_tools(server, tool_mode=tool_mode)

    async with Client(server) as client:
        result = await client.call_tool(tool_name, arguments, raise_on_error=False)

    assert result.is_error is True
    assert json.loads(result.content[0].text) == {
        "error": True,
        "status_code": 400,
        "detail": {"error": {"message": "Bad company"}},
    }


# --- Resources ---


@pytest.mark.anyio
async def test_benefit_type_enum_resource(monkeypatch):
    monkeypatch.setenv("CHECK_API_KEY", "test-key")
    async with Client(mcp) as client:
        enums = json.loads((await client.read_resource("check://enums"))[0].text)
        benefit_type = json.loads(
            (await client.read_resource("check://enums/benefit_type"))[0].text
        )

    assert "benefit_type" in enums
    assert benefit_type["values"] == BENEFIT_TYPES
    assert len(BENEFIT_TYPES) == 22


# --- Tool registration and filtering tests (all-tools mode) ---


@pytest.mark.anyio
async def test_tools_registered():
    """All tools are registered in all-tools mode."""
    server = _make_all_tools_server()
    tools = await server.list_tools()
    tool_names = {t.name for t in tools}
    expected_core = {
        "list_companies",
        "get_company",
        "list_employees",
        "get_employee",
        "list_workplaces",
        "get_workplace",
        "list_payrolls",
        "get_payroll",
    }
    assert expected_core.issubset(tool_names), (
        f"Missing core tools: {expected_core - tool_names}"
    )
    assert len(tools) > 100, f"Expected 100+ tools, got {len(tools)}"


@pytest.mark.anyio
async def test_metadata_params_are_objects():
    """Every tool's `metadata` parameter is a JSON object, never a string."""
    server = _make_all_tools_server()
    tools = await server.list_tools()
    checked = []
    for tool in tools:
        prop = tool.parameters.get("properties", {}).get("metadata")
        if prop is None:
            continue
        types = {s.get("type") for s in prop.get("anyOf", [prop])} - {"null"}
        assert types == {"object"}, f"{tool.name}.metadata is typed {types}"
        checked.append(tool.name)
    assert {"create_employee", "create_benefit", "create_report_run"} <= set(checked)


@pytest.mark.anyio
async def test_registry_populated():
    """The registry maps every tool to its toolset."""
    server = _make_all_tools_server()
    assert len(server._registry) > 100
    assert server._registry["list_companies"] == "companies"
    assert server._registry["list_employees"] == "employees"
    assert server._registry["list_bank_accounts"] == "bank_accounts"


@pytest.mark.anyio
async def test_read_only_mode():
    """Verify read-only mode excludes all write/mutating tools."""
    server = _make_all_tools_server(ToolFilter(read_only=True))
    ro_tools = await server.list_tools()
    ro_names = {t.name for t in ro_tools}

    full_server = _make_all_tools_server(ToolFilter())
    full_tools = await full_server.list_tools()
    full_names = {t.name for t in full_tools}

    # Read-only should be a strict subset of full
    assert ro_names < full_names, (
        "Read-only tools should be a strict subset of full tools"
    )

    # Read-only should have no write tools
    for name in ro_names:
        assert not is_write_tool(name), (
            f"Write tool '{name}' should not be in read-only mode"
        )

    # Core read tools should still be present
    expected_read = {
        "list_companies",
        "get_company",
        "list_employees",
        "get_employee",
        "list_payrolls",
        "get_payroll",
        "preview_payroll",
        "list_workplaces",
        "get_workplace",
        "list_payments",
        "get_payment",
        "list_webhook_configs",
        "get_webhook_config",
        "list_forms",
        "get_form",
        "validate_address",
    }
    assert expected_read.issubset(ro_names), (
        f"Missing read tools in read-only mode: {expected_read - ro_names}"
    )


@pytest.mark.anyio
async def test_toolset_filtering():
    """Only tools from selected toolsets are listed."""
    server = _make_all_tools_server(
        ToolFilter(toolsets=frozenset({"companies", "employees"}))
    )
    tools = await server.list_tools()
    tool_names = {t.name for t in tools}

    assert "list_companies" in tool_names
    assert "get_company" in tool_names
    assert "list_employees" in tool_names
    assert "get_employee" in tool_names

    # Tools from other toolsets should be excluded
    assert "list_payrolls" not in tool_names
    assert "list_bank_accounts" not in tool_names
    assert "list_webhook_configs" not in tool_names


@pytest.mark.anyio
async def test_individual_tool_filtering():
    """Only individually named tools are listed when tools filter is set."""
    server = _make_all_tools_server(
        ToolFilter(tools=frozenset({"list_companies", "get_company"}))
    )
    tools = await server.list_tools()
    tool_names = {t.name for t in tools}

    assert tool_names == {"list_companies", "get_company"}


@pytest.mark.anyio
async def test_exclude_tools():
    """Excluded tools are hidden regardless of other settings."""
    server = _make_all_tools_server(
        ToolFilter(exclude_tools=frozenset({"create_company", "delete_payroll"}))
    )
    tools = await server.list_tools()
    tool_names = {t.name for t in tools}

    assert "create_company" not in tool_names
    assert "delete_payroll" not in tool_names
    assert "list_companies" in tool_names
    assert "get_payroll" in tool_names


@pytest.mark.anyio
async def test_exclude_overrides_tools_allowlist():
    """Exclude takes precedence over the tools allowlist."""
    server = _make_all_tools_server(
        ToolFilter(
            tools=frozenset({"list_companies", "create_company"}),
            exclude_tools=frozenset({"create_company"}),
        )
    )
    tools = await server.list_tools()
    tool_names = {t.name for t in tools}

    assert tool_names == {"list_companies"}


@pytest.mark.anyio
async def test_readonly_with_toolsets():
    """Read-only combined with toolsets filters both."""
    server = _make_all_tools_server(
        ToolFilter(toolsets=frozenset({"companies"}), read_only=True)
    )
    tools = await server.list_tools()
    tool_names = {t.name for t in tools}

    assert "list_companies" in tool_names
    assert "get_company" in tool_names
    assert "create_company" not in tool_names
    assert "update_company" not in tool_names
    # Tools from other toolsets should also be excluded
    assert "list_employees" not in tool_names


# --- Preview toolsets ---

CORRECTION_TOOLS = {
    "list_corrections",
    "get_correction",
    "get_correction_receipt",
    "get_correction_receipt_download",
    "create_correction",
    "update_correction",
    "delete_correction",
    "void_payroll",
    "add_payroll_to_correction",
    "add_external_payroll",
    "preview_correction",
    "create_correction_payroll_journal_run",
    "create_correction_payroll_summary_run",
    "approve_correction",
    "reopen_correction",
    "simulate_correction_start_processing",
    "simulate_correction_complete_funding",
    "simulate_correction_fail_funding",
}


@pytest.fixture
def corrections_in_preview():
    """Treat corrections as a preview toolset again, to exercise the opt-in."""
    with mock.patch(
        "mcp_server_check.tool_filter.PREVIEW_TOOLSETS", frozenset({"corrections"})
    ):
        yield


def _opted_in() -> ToolFilter:
    # Built inside a test, after the fixture above, or the unknown preview
    # toolset would be stripped.
    return ToolFilter(preview_toolsets=frozenset({"corrections"}))


@pytest.mark.anyio
async def test_correction_tools_listed_by_default():
    server = _make_all_tools_server(ToolFilter())
    tool_names = {t.name for t in await server.list_tools()}
    assert CORRECTION_TOOLS <= tool_names


@pytest.mark.anyio
@pytest.mark.usefixtures("corrections_in_preview")
async def test_preview_toolset_hidden_by_default():
    server = _make_all_tools_server(ToolFilter())
    tool_names = {t.name for t in await server.list_tools()}
    assert not tool_names & CORRECTION_TOOLS
    assert server._registry["list_corrections"] == "corrections"
    with pytest.raises(ToolError):
        await server.call_tool("list_corrections", {})


@pytest.mark.anyio
@pytest.mark.usefixtures("corrections_in_preview")
async def test_preview_toolset_listed_when_opted_in():
    server = _make_all_tools_server(_opted_in())
    tool_names = {t.name for t in await server.list_tools()}
    assert CORRECTION_TOOLS <= tool_names


@pytest.mark.anyio
async def test_destructive_correction_tools_annotated():
    server = _make_all_tools_server(ToolFilter())
    tools = {t.name: t for t in await server.list_tools()}
    for name in ("approve_correction", "reopen_correction", "delete_correction"):
        assert tools[name].annotations.destructiveHint is True, name
    for name in (
        "void_payroll",
        "add_payroll_to_correction",
        "add_external_payroll",
        "preview_correction",
    ):
        assert tools[name].annotations.readOnlyHint is False, name
        assert tools[name].annotations.destructiveHint is False, name
    assert tools["get_correction"].annotations.readOnlyHint is True


def _void_payroll_schema(tools) -> dict:
    tool = next(t for t in tools if t.name == "void_payroll")
    return tool.parameters


@pytest.mark.anyio
async def test_void_payroll_requires_subset():
    server = _make_all_tools_server(ToolFilter())
    schema = _void_payroll_schema(await server.list_tools())
    assert {"payroll_id", "correction", "subset"} <= set(schema["required"])


@pytest.mark.anyio
@pytest.mark.parametrize(
    "tool_name", ["create_payroll", "update_payroll", "add_payroll_to_correction"]
)
async def test_off_cycle_options_require_all_three_keys(tool_name):
    # Check API rejects an off_cycle_options object missing any key, so the
    # schema must not tell the model the keys are optional.
    server = _make_all_tools_server(ToolFilter())
    tool = next(t for t in await server.list_tools() if t.name == tool_name)
    prop = tool.parameters["properties"]["off_cycle_options"]
    options = next(o for o in prop["anyOf"] if "properties" in o)
    assert set(options["required"]) == {
        "force_supplemental_withholding",
        "apply_benefits",
        "apply_post_tax_deductions",
    }


@pytest.mark.anyio
@pytest.mark.usefixtures("corrections_in_preview")
async def test_dynamic_mode_hides_preview_toolset_by_default():
    server = _make_dynamic_server(ToolFilter())
    overview = json.loads((await server.call_tool("list_toolsets", {})).content[0].text)
    assert "corrections" not in {r["toolset"] for r in overview}
    found = json.loads(
        (await server.call_tool("search_tools", {"query": "correction"}))
        .content[0]
        .text
    )
    assert not {r["name"] for r in found} & CORRECTION_TOOLS
    with pytest.raises(ToolError, match="not available"):
        await server.call_tool(
            "run_tool",
            {"tool_name": "get_correction", "arguments": {"correction_id": "cor_1"}},
        )


@pytest.mark.anyio
@pytest.mark.usefixtures("corrections_in_preview")
async def test_dynamic_mode_runs_preview_tool_when_opted_in(mock_api, monkeypatch):
    monkeypatch.setenv("CHECK_API_KEY", "test-key")
    monkeypatch.delenv("CHECK_API_BASE_URL", raising=False)
    mock_api.get("/corrections/cor_1").mock(
        return_value=httpx.Response(200, json={"id": "cor_1", "status": "draft"})
    )
    server = _make_dynamic_server(_opted_in())

    async with Client(server) as client:
        overview = json.loads(
            (await client.call_tool("list_toolsets", {})).content[0].text
        )
        result = await client.call_tool(
            "run_tool",
            {"tool_name": "get_correction", "arguments": {"correction_id": "cor_1"}},
        )

    assert "corrections" in {r["toolset"] for r in overview}
    assert json.loads(result.content[0].text) == {"id": "cor_1", "status": "draft"}


@pytest.mark.anyio
async def test_dynamic_mode_exclude_destructive_blocks_approve_correction():
    server = _make_dynamic_server(ToolFilter(exclude_destructive=True))
    with pytest.raises(ToolError, match="not available"):
        await server.call_tool(
            "run_tool",
            {
                "tool_name": "approve_correction",
                "arguments": {"correction_id": "cor_1"},
            },
        )


@pytest.mark.anyio
@pytest.mark.usefixtures("corrections_in_preview")
@pytest.mark.parametrize("visible", [False, True])
async def test_toolsets_resource_follows_preview_opt_in(monkeypatch, visible):
    monkeypatch.setenv("CHECK_API_KEY", "test-key")
    server = _make_dynamic_server(_opted_in() if visible else ToolFilter())
    _register_resources(server)

    async with Client(server) as client:
        toolsets = json.loads((await client.read_resource("check://toolsets"))[0].text)

    assert "companies" in toolsets
    assert ("corrections" in toolsets) is visible


_OLD_CONNECTOR_REQUESTS = [
    pytest.param({"headers": {"x-mcp-preview-toolsets": "corrections"}}, id="header"),
    pytest.param(
        {"query_params": {"preview_toolsets": "corrections"}}, id="query_param"
    ),
]


@pytest.mark.anyio
@pytest.mark.parametrize("request_parts", _OLD_CONNECTOR_REQUESTS)
async def test_retired_corrections_opt_in_keeps_tools_quietly(
    mock_api, monkeypatch, caplog, request_parts
):
    """Connectors made while corrections was in preview still send its name."""
    monkeypatch.setenv("CHECK_API_KEY", "test-key")
    monkeypatch.delenv("CHECK_API_BASE_URL", raising=False)
    mock_api.get("/corrections/cor_1").mock(
        return_value=httpx.Response(200, json={"id": "cor_1", "status": "draft"})
    )
    _attach_request(monkeypatch, _FakeRequest(**request_parts))
    server = _make_dynamic_server(ToolFilter())

    with caplog.at_level(logging.WARNING, logger="mcp_server_check.tool_filter"):
        async with Client(server) as client:
            overview = json.loads(
                (await client.call_tool("list_toolsets", {})).content[0].text
            )
            result = await client.call_tool(
                "run_tool",
                {
                    "tool_name": "get_correction",
                    "arguments": {"correction_id": "cor_1"},
                },
            )

    assert "corrections" in {r["toolset"] for r in overview}
    assert json.loads(result.content[0].text) == {"id": "cor_1", "status": "draft"}
    assert not caplog.records


@pytest.mark.anyio
async def test_unknown_preview_toolset_warns_once_per_request(monkeypatch, caplog):
    """A request asks for its filter many times but builds it only once."""
    monkeypatch.setenv("CHECK_API_KEY", "test-key")
    server = _make_dynamic_server(ToolFilter())

    with caplog.at_level(logging.WARNING, logger="mcp_server_check.tool_filter"):
        async with Client(server) as client:
            for tool, arguments in (
                ("list_toolsets", {}),
                ("search_tools", {"query": "correction"}),
            ):
                _attach_request(
                    monkeypatch,
                    _FakeRequest(headers={"x-mcp-preview-toolsets": "bogus"}),
                )
                caplog.clear()
                await client.call_tool(tool, arguments)
                assert [r.getMessage() for r in caplog.records] == [
                    "Ignoring unknown preview toolset(s): bogus"
                ], tool


# --- Directory-safe profile (category exclusion flags) ---

_DIRECTORY_SAFE = ToolFilter(exclude_money_movement=True, exclude_destructive=True)

_EXCLUDED_ON_DIRECTORY = [
    "approve_payroll",
    "retry_payment",
    "refund_payment",
    "cancel_payment",
    "create_bank_account",
    "update_bank_account",
    "delete_bank_account",
    "delete_payroll",
    "bulk_delete_payroll_items",
]


@pytest.mark.anyio
async def test_directory_profile_hides_money_and_destructive_tools():
    server = _make_all_tools_server(_DIRECTORY_SAFE)
    tool_names = {t.name for t in await server.list_tools()}

    for name in _EXCLUDED_ON_DIRECTORY:
        assert name not in tool_names, f"'{name}' should be hidden"

    # Payroll preparation stays available: agents can build a run, not disburse it.
    for name in ("list_companies", "create_payroll", "create_payroll_item"):
        assert name in tool_names, f"'{name}' should remain available"


@pytest.mark.anyio
async def test_directory_profile_blocks_execution():
    """Hidden is not enough — calling the tool directly must fail too."""
    server = _make_all_tools_server(_DIRECTORY_SAFE)
    with pytest.raises(ToolError, match="not available in the current configuration"):
        await server.call_tool("approve_payroll", {"payroll_id": "pay_test"})


@pytest.mark.anyio
async def test_directory_profile_hides_tools_from_search():
    """Dynamic mode: excluded tools are absent from search_tools results."""
    server = _make_dynamic_server(_DIRECTORY_SAFE)
    result = await server.call_tool("search_tools", {"query": "approve payroll"})
    payload = result.content[0].text

    for name in _EXCLUDED_ON_DIRECTORY:
        assert f'"{name}"' not in payload, f"'{name}' should not appear in search"


@pytest.mark.anyio
async def test_directory_profile_blocks_run_tool():
    """Dynamic mode: run_tool refuses an excluded tool before any API call."""
    server = _make_dynamic_server(_DIRECTORY_SAFE)
    with pytest.raises(ToolError, match="not available in the current configuration"):
        await server.call_tool(
            "run_tool",
            {"tool_name": "approve_payroll", "arguments": {"payroll_id": "pay_test"}},
        )


def test_server_instructions_teach_real_id_prefixes():
    """The model learns ID prefixes from the instructions; they must be the
    ones the API issues, or it fabricates IDs like prl_... that never exist."""
    from mcp_server_check.server import SERVER_INSTRUCTIONS

    for prefix in ("`pay_`", "`itm_`", "`pyt_`"):
        assert prefix in SERVER_INSTRUCTIONS
    for prefix in ("prl_", "pit_", "pmt_"):
        assert prefix not in SERVER_INSTRUCTIONS


@pytest.mark.anyio
async def test_docstrings_carry_the_qa_findings():
    """Three gaps the Checkmate QA review traced to tool descriptions: a paid
    payment can hide a returned attempt, active is not a termination flag,
    and a company can go by either of two names."""
    server = _make_all_tools_server(ToolFilter())
    tools = {t.name: t for t in await server.list_tools()}
    assert "list_payment_attempts" in tools["list_payments"].description
    assert "returned" in tools["list_payments"].description
    assert "attempts" in tools["get_payment"].description
    assert "return code" in tools["list_payment_attempts"].description
    assert "no termination field" in tools["get_company"].description
    assert "active" in tools["get_company"].description
    assert "trade name" in tools["search_companies"].description
    assert "partner" in tools["search_companies"].description


@pytest.mark.anyio
async def test_descriptions_say_created_at_is_not_wire_receipt():
    """Checkmate QA (Payments / Wires / Confirm wire received): Checkmate read
    a wire attempt's created_at, which is payroll approval, as the time the
    wire arrived, and a payroll's processing status as proof the wire came
    in. Both led it to promise morning deposits for wires that landed on
    payday or later."""
    from mcp_server_check.server import SERVER_INSTRUCTIONS

    server = _make_all_tools_server(ToolFilter())
    tools = {t.name: t for t in await server.list_tools()}
    for name in ("get_payment", "list_payment_attempts"):
        description = tools[name].description
        assert "created_at" in description
        assert "approval" in description
    assert "not say whether its funding wire arrived" in (
        tools["get_payroll"].description
    )
    assert "not when it arrived" in SERVER_INSTRUCTIONS
    assert "does not say whether a wire arrived" in SERVER_INSTRUCTIONS


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("module", "tool", "path", "record"),
    [
        (
            "companies",
            "search_companies",
            "/companies/search",
            {"id": "com_1", "legal_name": "Golden Crust LLC", "trade_name": None},
        ),
        (
            "employees",
            "search_employees",
            "/employees/search",
            {"id": "emp_1", "company": "com_1", "first_name": "Ana", "last_name": "Li"},
        ),
        (
            "contractors",
            "search_contractors",
            "/contractors/search",
            {"id": "ctr_1", "company": "com_1", "first_name": "Bo", "last_name": "Ng"},
        ),
    ],
)
async def test_search_tools_take_query_and_send_term(
    mock_api, ctx, module, tool, path, record
):
    """The search tools take query, like get_stubs, because programs guessed
    query= for search_companies; the API's parameter is still term."""
    import importlib

    fn = getattr(importlib.import_module(f"mcp_server_check.tools.{module}"), tool)
    mock_api.get(path).mock(
        return_value=httpx.Response(
            200, json={"next": None, "previous": None, "results": [record]}
        )
    )
    result = await fn(ctx, query="Golden Crust")
    req = mock_api.get(path).calls.last.request
    assert req.url.params["term"] == "Golden Crust"
    assert "query" not in req.url.params
    # A search hit keeps its company, so a caller can narrow to one company
    # (the API has no company filter outside Console).
    if "company" in record:
        assert result["results"][0]["company"] == "com_1"
