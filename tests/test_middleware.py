"""Tests for the tool-call middleware."""

from __future__ import annotations

import json
import logging

import httpx
import pytest
from fastmcp import Client
from fastmcp.server.middleware import MiddlewareContext
from fastmcp.tools import ToolResult
from mcp.types import CallToolRequestParams, CallToolResult, TextContent
from mcp_server_check.code_mode import CallRecord, render_trace
from mcp_server_check.errors import CheckToolError, ResponseTooLargeError
from mcp_server_check.middleware import (
    ResponseSize,
    ResponseSizeLimitMiddleware,
    UNCLASSIFIED,
    ResultBudgetMiddleware,
    ToolCall,
    ToolErrorLogMiddleware,
    largest_parts,
)
from mcp_server_check.server import CheckMCP, lifespan, setup_tools
from mcp_server_check.tool_filter import ToolFilter

from tests.test_code_mode import _attach_request, _FakeRequest

JOURNAL_ARGUMENTS = {
    "company_id": "com_001",
    "report_type": "payroll_journal",
    "start_date": "2026-09-13",
    "end_date": "2026-09-19",
}
SMALL_LIMIT = "2000"
REMEDIES = ("alternatives", "hints")


def employees(count: int) -> dict:
    return {
        "results": [
            {
                "id": f"emp_{index:020d}",
                "first_name": "Jane",
                "last_name": "Doe",
                "email": f"jane{index}@example.com",
                "status": "active",
                "start_date": "2026-01-05",
            }
            for index in range(count)
        ],
        "next": "https://sandbox.checkhq.com/employees?cursor=abc",
        "previous": None,
    }


def journal(rows: int) -> dict:
    return {
        "results": [
            {"employee": f"emp_{row:06d}", "name": 'Jane "JD" Doe', "gross": "1000.00"}
            for row in range(rows)
        ]
    }


@pytest.fixture
def journal_route(mock_api):
    return mock_api.get("/companies/com_001/reports/payroll_journal")


@pytest.fixture
def make_server(monkeypatch):
    monkeypatch.setenv("CHECK_API_KEY", "test-key")
    monkeypatch.delenv("CHECK_API_BASE_URL", raising=False)
    monkeypatch.delenv(ResponseSizeLimitMiddleware.ENV_VAR, raising=False)
    monkeypatch.delenv(ResultBudgetMiddleware.ENV_VAR, raising=False)

    def make(tool_mode: str, tool_filter: ToolFilter | None = None) -> CheckMCP:
        server = CheckMCP("Test", lifespan=lifespan)
        if tool_filter is not None:
            server._static_filter = tool_filter
        setup_tools(server, tool_mode=tool_mode)
        return server

    return make


async def call(server: CheckMCP, tool_mode: str, name: str, arguments: dict):
    if tool_mode == "dynamic":
        name, arguments = ToolCall.RUN_TOOL, {"tool_name": name, "arguments": arguments}
    async with Client(server) as client:
        return await client.call_tool(name, arguments, raise_on_error=False)


def error_of(result) -> dict:
    assert result.is_error is True, "error_of: Expected a tool error"
    return json.loads(result.content[0].text)


def run_code_result(value, calls: list[CallRecord]) -> ToolResult:
    """A run_code result as the server builds it, with every call's arguments."""
    outcome = {
        "result": value,
        "logs": "",
        "calls": [c.to_dict() for c in calls],
        "duration_ms": 1234,
    }
    return ToolResult(
        content=[
            TextContent(type="text", text=json.dumps(outcome, indent=2, default=str)),
            TextContent(type="text", text=render_trace(calls, 1234)),
        ]
    )


async def budget_run_code(result: ToolResult) -> ToolResult:
    """Pass a run_code result through ResultBudgetMiddleware at its default budget."""
    context = MiddlewareContext(
        message=CallToolRequestParams(name="run_code", arguments={"code": "..."}),
        method="tools/call",
    )

    async def call_next(_context):
        return result

    return await ResultBudgetMiddleware().on_call_tool(context, call_next)


class TestToolCall:
    @pytest.mark.parametrize(
        "inner_arguments",
        [JOURNAL_ARGUMENTS, json.dumps(JOURNAL_ARGUMENTS)],
        ids=["dict", "json string"],
    )
    def test_unwraps_run_tool(self, inner_arguments):
        params = CallToolRequestParams(
            name="run_tool",
            arguments={"tool_name": "get_company_report", "arguments": inner_arguments},
        )

        assert ToolCall.from_request(params) == ToolCall(
            "get_company_report", JOURNAL_ARGUMENTS
        )

    def test_keeps_direct_call(self):
        params = CallToolRequestParams(
            name="get_company", arguments={"company_id": "com_001"}
        )

        assert ToolCall.from_request(params) == ToolCall(
            "get_company", {"company_id": "com_001"}
        )

    @pytest.mark.parametrize(
        ("arguments", "expected"),
        [
            pytest.param(
                {"tool_name": "get_company", "arguments": "{"},
                ToolCall("get_company", {}),
                id="malformed json",
            ),
            pytest.param(
                {"tool_name": "get_company", "arguments": "[1]"},
                ToolCall("get_company", {}),
                id="json array",
            ),
            pytest.param({}, ToolCall("run_tool", {}), id="no tool name"),
        ],
    )
    def test_request_with_bad_run_tool_arguments_reads_as_none(
        self, arguments, expected
    ):
        params = CallToolRequestParams(name="run_tool", arguments=arguments)

        assert ToolCall.from_request(params) == expected

    @pytest.mark.parametrize(
        ("arguments", "message"),
        [
            ("{", "Invalid JSON arguments"),
            ("[1]", "Arguments must be a JSON object"),
            (7, "Arguments must be a JSON string or object"),
        ],
    )
    def test_from_run_tool_rejects_bad_arguments(self, arguments, message):
        with pytest.raises(CheckToolError) as excinfo:
            ToolCall.from_run_tool("get_company", arguments)

        assert excinfo.value.payload["error"].startswith(message)
        assert excinfo.value.payload["kind"] == "invalid_arguments"


class TestToolErrorLog:
    """Every failure is logged with a kind, and run_code's with its shape only."""

    @staticmethod
    async def logged(caplog, name: str, error: CheckToolError) -> dict:
        context = MiddlewareContext(
            message=CallToolRequestParams(name=name, arguments={"code": "..."}),
            method="tools/call",
        )

        async def call_next(_context):
            raise error

        with caplog.at_level(logging.WARNING, logger="mcp_server_check.middleware"):
            with pytest.raises(CheckToolError):
                await ToolErrorLogMiddleware().on_call_tool(context, call_next)
        [record] = caplog.records
        assert "Jane Doe" not in record.getMessage()
        return record.error

    @pytest.mark.anyio
    async def test_run_code_failure_without_a_kind_logs_unclassified(self, caplog):
        error = CheckToolError({"error": True, "detail": "Jane Doe"})

        assert await self.logged(caplog, "run_code", error) == {
            "kind": UNCLASSIFIED,
            "calls": [],
        }

    @pytest.mark.anyio
    async def test_run_code_over_the_byte_limit_logs_size_limit_and_unit(self, caplog):
        error = ResponseTooLargeError("run_code", 7_000_000, 6_000_000)

        assert await self.logged(caplog, "run_code", error) == {
            "kind": "response_too_large",
            "size": 7_000_000,
            "limit": 6_000_000,
            "unit": "byte",
            "calls": [],
        }

    @pytest.mark.anyio
    async def test_run_code_call_error_type_must_look_like_one(self, caplog):
        """An API error type is logged only when it reads as one."""
        calls = [
            {
                "tool": "get_employee",
                "status": "error",
                "arguments": {"name": "Jane Doe"},
                "error": {
                    "status_code": 400,
                    "detail": {"error": {"type": "Jane Doe", "message": "Jane Doe"}},
                },
            }
        ]
        error = CheckToolError({"error": True, "kind": "runtime_error", "calls": calls})

        assert (await self.logged(caplog, "run_code", error))["calls"] == [
            {
                "tool": "get_employee",
                "status": "error",
                "status_code": 400,
                "error_type": None,
            }
        ]

    @pytest.mark.anyio
    @pytest.mark.parametrize(
        ("tool_name", "arguments", "kind"),
        [
            ("get_company", "{", "invalid_arguments"),
            ("get_company", {"company_id": ["com_1"]}, "invalid_arguments"),
            ("get_compnay", {}, "unknown_tool"),
        ],
    )
    async def test_run_tool_failures_carry_a_kind(
        self, make_server, caplog, tool_name, arguments, kind
    ):
        with caplog.at_level(logging.WARNING, logger="mcp_server_check.middleware"):
            result = await call(
                make_server("dynamic"),
                "all",
                ToolCall.RUN_TOOL,
                {"tool_name": tool_name, "arguments": arguments},
            )

        assert error_of(result)["kind"] == kind
        [record] = caplog.records
        assert record.error["kind"] == kind

    @pytest.mark.anyio
    async def test_run_tool_hidden_tool_is_tool_unavailable(self, make_server, caplog):
        server = make_server("dynamic", ToolFilter(read_only=True))
        arguments = {"tool_name": "create_company", "arguments": {"legal_name": "x"}}

        result = await call(server, "all", ToolCall.RUN_TOOL, arguments)

        assert error_of(result)["kind"] == "tool_unavailable"


class TestResponseSize:
    @pytest.mark.parametrize(
        "content", ['say "hi"', "back\\slash", "new\nline", "é", '{"a": [1]}']
    )
    def test_lambda_proxy_matches_escaping_the_body_again(self, content):
        result = ToolResult(content=content)
        body = CallToolResult(content=result.content).model_dump_json(
            by_alias=True, exclude_none=True
        )

        assert ResponseSize.lambda_proxy(result) == len(
            json.dumps(body, ensure_ascii=False).encode()
        )

    def test_non_ascii_counts_as_utf8(self):
        ascii_size = ResponseSize.lambda_proxy(ToolResult(content="e"))

        assert ResponseSize.lambda_proxy(ToolResult(content="é")) == ascii_size + 1


class TestResponseSizeLimitMiddleware:
    @pytest.mark.anyio
    @pytest.mark.parametrize("tool_mode", ["all", "dynamic"])
    async def test_oversized_report_is_explained_tool_error(
        self, journal_route, make_server, monkeypatch, caplog, tool_mode
    ):
        journal_route.mock(return_value=httpx.Response(200, json=journal(100)))
        monkeypatch.setenv(ResponseSizeLimitMiddleware.ENV_VAR, SMALL_LIMIT)

        with caplog.at_level(logging.WARNING, logger="mcp_server_check.middleware"):
            result = await call(
                make_server(tool_mode),
                tool_mode,
                "get_company_report",
                JOURNAL_ARGUMENTS,
            )

        error = error_of(result)
        logged = {key: value for key, value in error.items() if key not in REMEDIES}
        assert caplog.messages == [
            f"Tool call failed: tool=get_company_report error={json.dumps(logged)}"
        ]
        assert error["response_too_large"] is True
        assert error["size"] > error["limit"] == int(SMALL_LIMIT)
        assert [a["tool"] for a in error["alternatives"]] == [
            "create_report_run",
            "get_company_report",
        ]
        assert error["alternatives"][1]["arguments"] == {
            **JOURNAL_ARGUMENTS,
            "response_format": "csv",
        }
        assert len(error["hints"]) == 2

    @pytest.mark.anyio
    @pytest.mark.parametrize("tool_mode", ["all", "dynamic"])
    async def test_result_under_limit_is_returned(
        self, journal_route, make_server, tool_mode
    ):
        journal_route.mock(return_value=httpx.Response(200, json=journal(10)))

        result = await call(
            make_server(tool_mode), tool_mode, "get_company_report", JOURNAL_ARGUMENTS
        )

        assert result.is_error is False
        assert len(json.loads(result.content[0].text)["results"]) == 10

    @pytest.mark.anyio
    async def test_oversized_result_of_other_tool_has_no_remedies(
        self, mock_api, make_server, monkeypatch
    ):
        monkeypatch.setenv(ResponseSizeLimitMiddleware.ENV_VAR, "200")
        mock_api.get("/companies/com_001").mock(
            return_value=httpx.Response(200, json={"id": "com_001", "notes": "x" * 500})
        )

        result = await call(
            make_server("all"), "all", "get_company", {"company_id": "com_001"}
        )

        error = error_of(result)
        assert error["detail"].startswith("The get_company result is")
        assert "alternatives" not in error
        assert "hints" not in error

    def test_default_limit(self, make_server):
        limits = [
            middleware.max_bytes
            for middleware in make_server("all").middleware
            if isinstance(middleware, ResponseSizeLimitMiddleware)
        ]

        assert limits == [ResponseSizeLimitMiddleware.DEFAULT_MAX_BYTES]

    def test_zero_disables_the_limit(self, monkeypatch):
        monkeypatch.setenv(ResponseSizeLimitMiddleware.ENV_VAR, "0")

        assert ResponseSizeLimitMiddleware.from_env() is None

    def test_non_integer_limit_names_the_variable(self, monkeypatch):
        monkeypatch.setenv(ResponseSizeLimitMiddleware.ENV_VAR, "6MB")

        with pytest.raises(ValueError, match="CHECK_MAX_RESPONSE_BYTES must be"):
            ResponseSizeLimitMiddleware.from_env()

    def test_rejects_non_positive_limit(self):
        with pytest.raises(ValueError, match="max_bytes must be positive"):
            ResponseSizeLimitMiddleware(max_bytes=0)


class TestResultBudgetMiddleware:
    @pytest.mark.anyio
    @pytest.mark.parametrize("tool_mode", ["all", "dynamic"])
    async def test_list_over_budget_keeps_the_records_that_fit(
        self, mock_api, make_server, monkeypatch, tool_mode
    ):
        mock_api.get("/employees").mock(
            return_value=httpx.Response(200, json=employees(100))
        )
        monkeypatch.setenv(ResultBudgetMiddleware.ENV_VAR, "3000")

        result = await call(
            make_server(tool_mode), tool_mode, "list_employees", {"limit": 100}
        )

        assert result.is_error is False
        text = result.content[0].text
        page = json.loads(text)
        kept = len(page["results"])
        assert len(text) <= 3000
        assert 0 < kept < 100
        assert page["results"][0]["id"] == "emp_" + "0" * 20
        assert page["results_omitted"] == 100 - kept
        assert page["result_count"] == kept
        assert "next_cursor" not in page
        assert f"limit={kept}" in page["hint"]

    @pytest.mark.anyio
    @pytest.mark.parametrize("tool_mode", ["all", "dynamic"])
    async def test_opt_out_header_returns_the_whole_list(
        self, mock_api, make_server, monkeypatch, tool_mode
    ):
        mock_api.get("/employees").mock(
            return_value=httpx.Response(200, json=employees(100))
        )
        monkeypatch.setenv(ResultBudgetMiddleware.ENV_VAR, "3000")
        _attach_request(monkeypatch, _FakeRequest(headers={"x-mcp-result-budget": "0"}))

        result = await call(
            make_server(tool_mode), tool_mode, "list_employees", {"limit": 100}
        )

        page = json.loads(result.content[0].text)
        assert len(page["results"]) == page["result_count"] == 100
        assert page["next_cursor"] == "abc"
        assert "results_omitted" not in page

    @pytest.mark.anyio
    @pytest.mark.parametrize("value", ["1", "false", ""])
    async def test_other_header_values_keep_the_budget(
        self, mock_api, make_server, monkeypatch, value
    ):
        mock_api.get("/employees").mock(
            return_value=httpx.Response(200, json=employees(100))
        )
        monkeypatch.setenv(ResultBudgetMiddleware.ENV_VAR, "3000")
        _attach_request(
            monkeypatch, _FakeRequest(headers={"x-mcp-result-budget": value})
        )

        result = await call(make_server("all"), "all", "list_employees", {"limit": 100})

        assert json.loads(result.content[0].text)["results_omitted"] > 0

    @pytest.mark.anyio
    async def test_list_under_budget_is_unchanged(self, mock_api, make_server):
        mock_api.get("/employees").mock(
            return_value=httpx.Response(200, json=employees(10))
        )

        result = await call(make_server("all"), "all", "list_employees", {})

        page = json.loads(result.content[0].text)
        assert len(page["results"]) == 10
        assert page["next_cursor"] == "abc"
        assert "results_omitted" not in page

    @pytest.mark.anyio
    @pytest.mark.parametrize("tool_mode", ["all", "dynamic"])
    async def test_other_result_over_budget_is_explained_tool_error(
        self, mock_api, make_server, monkeypatch, tool_mode
    ):
        monkeypatch.setenv(ResultBudgetMiddleware.ENV_VAR, "200")
        mock_api.get("/companies/com_001").mock(
            return_value=httpx.Response(200, json={"id": "com_001", "notes": "x" * 500})
        )

        result = await call(
            make_server(tool_mode), tool_mode, "get_company", {"company_id": "com_001"}
        )

        error = error_of(result)
        assert error["response_too_large"] is True
        size = len(
            json.dumps({"id": "com_001", "notes": "x" * 500}, separators=(",", ":"))
        )
        assert error["detail"].startswith(
            f"The get_company result is {size} characters, over the 200-character"
        )
        assert error["limit"] == 200

    @pytest.mark.anyio
    async def test_list_whose_first_record_does_not_fit_is_tool_error(
        self, mock_api, make_server, monkeypatch
    ):
        monkeypatch.setenv(ResultBudgetMiddleware.ENV_VAR, "200")
        mock_api.get("/employees").mock(
            return_value=httpx.Response(200, json=employees(3))
        )

        result = await call(make_server("all"), "all", "list_employees", {})

        assert error_of(result)["response_too_large"] is True

    @pytest.mark.anyio
    async def test_size_limit_measures_the_trimmed_result(
        self, mock_api, make_server, monkeypatch
    ):
        mock_api.get("/employees").mock(
            return_value=httpx.Response(200, json=employees(100))
        )
        monkeypatch.setenv(ResponseSizeLimitMiddleware.ENV_VAR, "5000")
        monkeypatch.setenv(ResultBudgetMiddleware.ENV_VAR, "3000")

        result = await call(make_server("all"), "all", "list_employees", {"limit": 100})

        assert result.is_error is False
        assert json.loads(result.content[0].text)["results_omitted"] > 0

    @pytest.mark.anyio
    async def test_tool_catalog_is_exempt(self, make_server, monkeypatch):
        monkeypatch.setenv(ResultBudgetMiddleware.ENV_VAR, "200")

        async with Client(make_server("dynamic")) as client:
            result = await client.call_tool(
                "search_tools", {"query": "payroll"}, raise_on_error=False
            )

        assert result.is_error is False
        assert len(result.content[0].text) > 200

    @pytest.mark.anyio
    async def test_run_code_call_log_is_budgeted(self):
        """A 10k result with an uncapped log of 150 calls: the whole text is
        over the default budget, so it is too large. code_mode caps the log
        so a real run_code response never carries one this long."""
        calls = [
            CallRecord(
                tool="create_employee" if i % 7 else "list_employees",
                arguments={
                    "company_id": "com_00000000000000000001",
                    "first_name": "Jane",
                    "last_name": f"Doe {i}",
                    "email": f"jane.doe{i}@example.com",
                },
                status="ok",
                duration_ms=120 + i,
            )
            for i in range(150)
        ]
        result = run_code_result("x" * 10_000, calls)
        size = sum(len(b.text) for b in result.content)
        assert size > 50_000

        with pytest.raises(CheckToolError) as info:
            await budget_run_code(result)

        assert info.value.payload["size"] == size

    @pytest.mark.anyio
    async def test_run_code_result_over_budget_is_measured_whole(self):
        value = "x" * 50_001
        calls = [
            CallRecord(tool="get_company", arguments={"company_id": "com_1"})
            for _ in range(10)
        ]
        result = run_code_result(value, calls)

        with pytest.raises(CheckToolError) as info:
            await budget_run_code(result)

        error = info.value.payload
        assert error["response_too_large"] is True
        assert error["limit"] == 50_000
        assert error["size"] == sum(len(b.text) for b in result.content)
        assert error["detail"].startswith(
            f"The run_code result is {error['size']} characters, over the 50000-"
        )

    def test_default_budget(self, make_server):
        budgets = [
            middleware.max_chars
            for middleware in make_server("all").middleware
            if isinstance(middleware, ResultBudgetMiddleware)
        ]

        assert budgets == [ResultBudgetMiddleware.DEFAULT_MAX_CHARS]

    def test_zero_disables_the_budget(self, monkeypatch):
        monkeypatch.setenv(ResultBudgetMiddleware.ENV_VAR, "0")

        assert ResultBudgetMiddleware.from_env() is None

    def test_non_integer_budget_names_the_variable(self, monkeypatch):
        monkeypatch.setenv(ResultBudgetMiddleware.ENV_VAR, "50k")

        with pytest.raises(ValueError, match="CHECK_MAX_RESULT_CHARS must be"):
            ResultBudgetMiddleware.from_env()

    def test_rejects_non_positive_budget(self):
        with pytest.raises(ValueError, match="max_chars must be positive"):
            ResultBudgetMiddleware(max_chars=0)


class TestTooLargeShape:
    """A too-large run_code result describes itself, so the next program can
    pick its part instead of probing the keys and lengths first."""

    BUDGET = 500

    async def too_large(self, name: str, text: str) -> dict:
        middleware = ResultBudgetMiddleware(max_chars=self.BUDGET)
        context = MiddlewareContext(
            message=CallToolRequestParams(name=name, arguments={}),
            method="tools/call",
        )

        async def call_next(_context):
            return ToolResult(content=text)

        with pytest.raises(ResponseTooLargeError) as info:
            await middleware.on_call_tool(context, call_next)
        return info.value.payload

    @pytest.mark.anyio
    async def test_run_code_result_carries_the_shape_of_its_result(self):
        value = {
            "employees": [{"id": "emp_1", "first_name": "Jane"}] * 20,
            "count": 20,
        }
        envelope = {"result": value, "logs": "", "calls": [], "duration_ms": 3}

        payload = await self.too_large("run_code", json.dumps(envelope))

        assert payload["response_too_large"] is True
        assert payload["size"] == len(json.dumps(envelope))
        assert payload["limit"] == self.BUDGET
        assert payload["shape"]["type"] == "dict"
        assert payload["shape"]["keys"]["employees"] == {
            "type": "list",
            "size": len(json.dumps(value["employees"], separators=(",", ":"))),
            "length": 20,
            "item_keys": ["id", "first_name"],
        }
        assert payload["shape"]["keys"]["count"] == {"type": "int", "size": 2}
        assert '"shape" below describes the result' in payload["detail"]

    @pytest.mark.anyio
    async def test_run_code_text_without_an_envelope_is_shaped_whole(self):
        """Whatever JSON the budget measured is what gets described."""
        value = [{"id": f"log_{i}", "response_body": "x" * 300} for i in range(3)]

        payload = await self.too_large("run_code", json.dumps(value))

        assert payload["shape"] == {
            "type": "list",
            "size": len(json.dumps(value, separators=(",", ":"))),
            "length": 3,
            "item_keys": ["id", "response_body"],
        }

    @pytest.mark.anyio
    async def test_run_code_text_that_is_not_json_has_no_shape(self):
        payload = await self.too_large("run_code", "x" * 600)

        assert "shape" not in payload
        assert payload["response_too_large"] is True

    @pytest.mark.anyio
    async def test_other_tool_error_is_unchanged(self):
        value = {"id": "com_001", "notes": "x" * 600}

        payload = await self.too_large("get_company", json.dumps(value))

        assert payload == {
            "error": True,
            "kind": "response_too_large",
            "response_too_large": True,
            "detail": (
                f"The get_company result is {len(json.dumps(value))} characters, "
                f"over the {self.BUDGET}-character response limit. Narrow the "
                "request with filters, a lower limit, or specific IDs."
            ),
            "size": len(json.dumps(value)),
            "limit": self.BUDGET,
            "unit": "character",
        }


class TestLargestParts:
    def test_names_the_field_not_the_record(self):
        """Three API logs with big bodies: the bodies are what to cut."""
        logs = [{"id": f"log_{i}", "response_body": "x" * 5000} for i in range(3)]

        parts = largest_parts(logs, 1000, path="result")

        assert [where for where, _, _ in parts] == [
            "result[0]['response_body']",
            "result[1]['response_body']",
            "result[2]['response_body']",
        ]

    def test_a_page_of_small_records_is_named_as_the_page(self):
        page = {"results": [{"id": i, "note": "y" * 50} for i in range(100)]}

        [(where, size, items)] = largest_parts(page, 1000, path="result")

        assert where == "result['results']"
        assert items == 100
        assert size > 5000

    def test_nothing_over_the_floor(self):
        assert largest_parts({"a": "small"}, 1000) == []


class TestRecoveryMiddleware:
    @pytest.mark.anyio
    @pytest.mark.parametrize("tool_mode", ["all", "dynamic"])
    async def test_timeout_offers_report_run(
        self, journal_route, make_server, tool_mode
    ):
        journal_route.mock(side_effect=httpx.ReadTimeout("timed out"))

        result = await call(
            make_server(tool_mode), tool_mode, "get_company_report", JOURNAL_ARGUMENTS
        )

        error = error_of(result)
        assert error["timeout"] is True
        assert error["detail"] == "timed out"
        assert [a["tool"] for a in error["alternatives"]] == ["create_report_run"]
        assert len(error["hints"]) == 2

    @pytest.mark.anyio
    async def test_read_only_keeps_only_hints(self, journal_route, make_server):
        journal_route.mock(side_effect=httpx.ReadTimeout("timed out"))
        server = make_server("dynamic", ToolFilter(read_only=True))

        result = await call(server, "dynamic", "get_company_report", JOURNAL_ARGUMENTS)

        error = error_of(result)
        assert error["alternatives"] == []
        assert len(error["hints"]) == 2

    @pytest.mark.anyio
    async def test_timeout_without_remedies_is_unchanged(self, mock_api, make_server):
        mock_api.get("/companies/com_001/reports/applied_for_ids_detailed").mock(
            side_effect=httpx.ReadTimeout("timed out")
        )

        result = await call(
            make_server("all"),
            "all",
            "get_company_report",
            {"company_id": "com_001", "report_type": "applied_for_ids_detailed"},
        )

        assert error_of(result) == {
            "error": True,
            "timeout": True,
            "detail": "timed out",
        }

    @pytest.mark.anyio
    async def test_other_api_errors_pass_through(self, journal_route, make_server):
        journal_route.mock(
            return_value=httpx.Response(400, json={"error": "Bad range"})
        )

        result = await call(
            make_server("all"), "all", "get_company_report", JOURNAL_ARGUMENTS
        )

        assert error_of(result) == {
            "error": True,
            "status_code": 400,
            "detail": {"error": "Bad range"},
        }

    @pytest.mark.anyio
    @pytest.mark.parametrize("tool_mode", ["all", "dynamic"])
    async def test_redirected_applied_for_ids_report_points_to_company_report(
        self, mock_api, make_server, tool_mode
    ):
        mock_api.get("/reports/applied_for_ids_detailed").mock(
            return_value=httpx.Response(
                302, headers={"location": "https://docs.checkhq.com"}
            )
        )

        result = await call(
            make_server(tool_mode), tool_mode, "get_applied_for_ids_report", {}
        )

        error = error_of(result)
        assert error["endpoint_unavailable"] is True
        assert error["status_code"] == 302
        assert error["alternatives"] == []
        assert error["hints"] == [
            {
                "tool": "get_company_report",
                "description": (
                    "Request the report per company with report_type "
                    '"applied_for_ids_detailed".'
                ),
                "arguments": ["company_id"],
            }
        ]


class TestIsToolAvailable:
    @pytest.mark.parametrize("tool_mode", ["all", "dynamic"])
    @pytest.mark.parametrize(
        ("tool_filter", "tool", "expected"),
        [
            pytest.param(ToolFilter(), "create_report_run", True, id="allowed"),
            pytest.param(
                ToolFilter(read_only=True), "create_report_run", False, id="read-only"
            ),
            pytest.param(
                ToolFilter(toolsets=frozenset({"companies"})),
                "create_report_run",
                False,
                id="other toolset",
            ),
            pytest.param(ToolFilter(), "no_such_tool", False, id="unknown"),
        ],
    )
    def test_follows_the_active_filter(
        self, make_server, tool_mode, tool_filter, tool, expected
    ):
        server = make_server(tool_mode, tool_filter)

        assert server.is_tool_available(tool) is expected


class TestToolResultShape:
    @pytest.mark.anyio
    @pytest.mark.parametrize("tool_mode", ["all", "dynamic"])
    async def test_result_is_sent_once(self, journal_route, make_server, tool_mode):
        journal_route.mock(return_value=httpx.Response(200, json=journal(10)))

        result = await call(
            make_server(tool_mode), tool_mode, "get_company_report", JOURNAL_ARGUMENTS
        )

        assert result.structured_content is None
        assert len(result.content) == 1
        assert len(json.loads(result.content[0].text)["results"]) == 10

    @pytest.mark.anyio
    async def test_run_tool_invalid_arguments_are_a_json_error(self, make_server):
        result = await call(make_server("dynamic"), "dynamic", "get_company", {})

        assert "validation error" in error_of(result)["error"]

    @pytest.mark.anyio
    @pytest.mark.parametrize("tool_mode", ["all", "dynamic"])
    async def test_api_error_logged_once_with_the_check_tool(
        self, mock_api, make_server, caplog, tool_mode
    ):
        mock_api.get("/companies/com_404").mock(
            return_value=httpx.Response(404, json={"error": "Not found"})
        )
        # fastmcp's logger does not propagate to the root logger caplog watches.
        fastmcp_logger = logging.getLogger("fastmcp.server.server")
        fastmcp_logger.addHandler(caplog.handler)
        try:
            await call(
                make_server(tool_mode),
                tool_mode,
                "get_company",
                {"company_id": "com_404"},
            )
        finally:
            fastmcp_logger.removeHandler(caplog.handler)

        warnings = [
            r.getMessage() for r in caplog.records if r.levelno >= logging.WARNING
        ]
        payload = {"error": True, "status_code": 404, "detail": {"error": "Not found"}}
        assert warnings == [
            f"Tool call failed: tool=get_company error={json.dumps(payload)}"
        ]
