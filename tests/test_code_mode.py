"""Tests for code mode: run_code, get_stubs, and stub rendering."""

from __future__ import annotations

import asyncio
import time
from collections.abc import Sequence
import json
import logging
import sys
from unittest import mock

import httpx
import pytest
from fastmcp import Client, Context
from mcp.server.lowlevel.server import Server
from mcp_server_check.code_mode import (
    MAX_ARGUMENT_CHARS,
    MAX_CALL_LOG_CHARS,
    CallRecord,
    CodeModeSettings,
    call_log,
    coerce_string_lists,
    render_compact_stub,
    render_signature,
    render_stub,
    render_stubs,
    render_trace,
)
from mcp_server_check.server import CheckMCP, lifespan, setup_tools
from mcp_server_check.tool_filter import ToolFilter
from mcp_server_check.tool_index import ToolIndex

COMPANIES = {
    "results": [
        {"id": "com_1", "legal_name": "Acme", "secret_field": "x"},
        {"id": "com_2", "legal_name": "Beta", "secret_field": "y"},
    ],
    "next": None,
    "previous": None,
}


@pytest.fixture(scope="module")
def index() -> ToolIndex:
    idx = ToolIndex()
    idx.build()
    return idx


@pytest.fixture(autouse=True)
def _runs_in_local_microvm(local_microvm):
    """Every program in this module runs in the local runner."""


@pytest.fixture
def code_server(monkeypatch):
    monkeypatch.setenv("CHECK_API_KEY", "test-key")
    monkeypatch.delenv("CHECK_API_BASE_URL", raising=False)
    monkeypatch.setenv("CHECK_CODE_TIMEOUT_SECS", "20")
    monkeypatch.setenv("CHECK_CODE_MODE", "1")
    server = CheckMCP("Test Code", lifespan=lifespan)
    setup_tools(server)
    return server


@pytest.fixture
def default_server(monkeypatch):
    """A server with a MicroVM image and no CHECK_CODE_MODE: code mode is on."""
    monkeypatch.setenv("CHECK_API_KEY", "test-key")
    monkeypatch.delenv("CHECK_API_BASE_URL", raising=False)
    monkeypatch.delenv("CHECK_CODE_MODE", raising=False)
    monkeypatch.delenv("CHECK_TOOL_MODE", raising=False)
    monkeypatch.setenv("CHECK_CODE_TIMEOUT_SECS", "20")
    server = CheckMCP("Test Default", lifespan=lifespan)
    setup_tools(server)
    return server


@pytest.fixture
def dynamic_server(monkeypatch):
    """A server with CHECK_CODE_MODE=0: code mode is off unless a request opts in."""
    monkeypatch.setenv("CHECK_API_KEY", "test-key")
    monkeypatch.delenv("CHECK_API_BASE_URL", raising=False)
    monkeypatch.setenv("CHECK_CODE_MODE", "0")
    monkeypatch.delenv("CHECK_TOOL_MODE", raising=False)
    monkeypatch.setenv("CHECK_CODE_TIMEOUT_SECS", "20")
    server = CheckMCP("Test Dynamic", lifespan=lifespan)
    setup_tools(server, tool_mode="dynamic")
    return server


class _FakeRequest:
    """The parts of a Starlette request the server and fastmcp read."""

    def __init__(self, headers=None, query_params=None):
        self.headers = headers or {}
        self.query_params = query_params or {}
        self.scope: dict = {}


class _WithRequest:
    """A real request context whose request is replaced."""

    def __init__(self, real, request):
        self._real = real
        self.request = request

    def __getattr__(self, name):
        return getattr(self._real, name)


def _attach_request(monkeypatch, request: _FakeRequest) -> None:
    """Make every request context in this test carry the given HTTP request."""
    real = Server.request_context
    monkeypatch.setattr(
        Server,
        "request_context",
        property(lambda self: _WithRequest(real.fget(self), request)),
    )


async def _run(server: CheckMCP, code: str, writes: list[str] | None = None):
    """Call run_code and return (is_error, parsed payload)."""
    arguments: dict = {"code": code}
    if writes is not None:
        arguments["writes"] = writes
    async with Client(server) as client:
        result = await client.call_tool("run_code", arguments, raise_on_error=False)
    return result.is_error, json.loads(result.content[0].text)


# --- stub rendering ---


class TestStubs:
    def test_signature_skips_context_and_keeps_defaults(self, index):
        sig = render_signature(index.get_entry("list_companies"))
        assert sig.startswith("async def list_companies(")
        assert "ctx" not in sig
        assert "limit: int | None = None" in sig
        assert sig.endswith(") -> Any")

    def test_factory_generated_tool_renders_real_types(self, index):
        sig = render_signature(index.get_entry("get_benefit"))
        assert "ctx" not in sig
        assert "benefit_id: str" in sig

    def test_stub_carries_docstring(self, index):
        stub = render_stub(index.get_entry("list_companies"))
        assert "List companies in your Check account." in stub
        assert "cursor: Pagination cursor" in stub
        assert stub.rstrip().endswith("...")

    def test_write_tools_are_marked_only_when_asked(self, index):
        entry = index.get_entry("create_company")
        assert "# write tool" in render_stub(entry, mark_writes=True)
        assert "# write tool" not in render_stub(entry)
        read = index.get_entry("get_company")
        assert "# write tool" not in render_stub(read, mark_writes=True)

    def test_stubs_group_by_toolset_and_declare_typed_dicts(self, index):
        stubs = render_stubs(index.entries.values())
        assert "# ---- companies ----" in stubs
        assert "class Address(TypedDict, total=False):" in stubs
        assert "from typing import Any" in stubs

    def test_compact_stub_is_the_signature_and_one_line(self, index):
        stub = render_compact_stub(index.get_entry("list_companies"))
        assert stub.startswith("async def list_companies(")
        assert '    """List companies in your Check account."""' in stub
        assert "cursor: Pagination cursor" not in stub
        assert len(stub) < len(render_stub(index.get_entry("list_companies")))
        write = index.get_entry("create_company")
        assert render_compact_stub(write, mark_writes=True).startswith("# write tool\n")
        assert "# write tool" not in render_compact_stub(write)

    def test_compact_stub_lists_the_allowed_values(self, index):
        """The summary line does not carry the Args text, so a closed set of
        values has to be in the signature: list_filings(period="Q3") was a
        guess at what the API spells "q3"."""
        stub = render_compact_stub(index.get_entry("list_filings"))
        assert (
            "period: Literal['annual', 'q1', 'q2', 'q3', 'q4', 'january', "
            "'february', 'march', 'april', 'may', 'june', 'july', 'august', "
            "'september', 'october', 'november', 'december'] | None = None"
        ) in stub
        assert (
            "status: Literal['pending', 'blocked', 'submitted', 'filed', "
            "'inapplicable'] | None = None"
        ) in stub
        assert "typing." not in stub

    def test_factory_generated_literal_reads_like_a_module_annotation(self, index):
        """A factory tool's Literal | None is a typing object, not source
        text; it still renders as Literal[...] | None, not Optional[...]."""
        values = (
            "'weekly', 'biweekly', 'semimonthly', 'monthly', 'quarterly', 'annually'"
        )
        create = render_signature(index.get_entry("create_pay_schedule"))
        assert f"pay_frequency: Literal[{values}]," in create
        update = render_signature(index.get_entry("update_pay_schedule"))
        assert f"pay_frequency: Literal[{values}] | None = None" in update
        for sig in (create, update):
            assert "typing." not in sig
            assert "Optional" not in sig

    def test_compact_stubs_keep_the_header_and_say_where_the_docs_are(self, index):
        """A client holding the compact file for a whole session still needs
        the program-writing rules, and must know a one-line summary is not the
        tool's documentation."""
        full = render_stubs(index.entries.values(), mark_writes=True)
        compact = render_stubs(index.entries.values(), mark_writes=True, full=False)
        assert "already imported in programs run with run_code" in compact
        assert "class Address(TypedDict, total=False):" in compact
        assert "# ---- companies ----" in compact
        assert "async def list_companies(" in compact
        assert "cursor: Pagination cursor" in full
        assert "cursor: Pagination cursor" not in compact
        assert "call get_stubs(tools=[...])" in compact
        assert len(compact) < len(full) / 2


# --- mode resolution ---


def test_settings_from_env(monkeypatch):
    monkeypatch.setenv("CHECK_CODE_TIMEOUT_SECS", "5")
    monkeypatch.setenv("CHECK_CODE_MAX_CALLS", "7")
    monkeypatch.setenv("CHECK_CODE_CONCURRENCY", "2")
    monkeypatch.setenv("CHECK_CODE_MAX_RETRIES", "1")
    monkeypatch.setenv("CHECK_CODE_MAX_PROGRAMS", "3")
    settings = CodeModeSettings.from_env()
    assert settings == CodeModeSettings(
        timeout_secs=5,
        max_calls=7,
        concurrency=2,
        max_retries=1,
        max_programs=3,
        microvm_image="arn:aws:lambda:us-east-1:123456789012:microvm-image:test",
    )


# --- server surface ---


@pytest.mark.anyio
async def test_code_mode_exposes_meta_tools(code_server):
    async with Client(code_server) as client:
        names = {t.name for t in await client.list_tools()}
    assert names == {"get_stubs", "run_code"}


@pytest.mark.anyio
async def test_code_mode_is_off_without_a_microvm_image(monkeypatch):
    """Programs only run in a MicroVM, so without an image the opt-ins do nothing."""
    monkeypatch.delenv("CHECK_CODE_MICROVM_IMAGE")
    monkeypatch.setenv("CHECK_API_KEY", "test-key")
    monkeypatch.setenv("CHECK_CODE_MODE", "1")
    server = CheckMCP("Test Code", lifespan=lifespan)
    setup_tools(server)
    _attach_request(monkeypatch, _FakeRequest(headers={"x-mcp-code-mode": "1"}))
    async with Client(server) as client:
        names = {t.name for t in await client.list_tools()}
        assert names == {"search_tools", "list_toolsets", "run_tool"}
        result = await client.call_tool("run_code", {"code": "1"}, raise_on_error=False)
        assert result.is_error
        assert "code mode is off" in result.content[0].text


@pytest.mark.anyio
async def test_code_mode_refuses_dynamic_tools(code_server):
    async with Client(code_server) as client:
        for name, arguments in (
            ("search_tools", {"query": "companies"}),
            ("list_toolsets", {}),
            ("run_tool", {"tool_name": "list_companies"}),
        ):
            result = await client.call_tool(name, arguments, raise_on_error=False)
            assert result.is_error
            assert "not available in code mode" in result.content[0].text
            assert "run_code" in result.content[0].text


# --- code mode by default, and switching it per request ---


class TestCodeModeFlag:
    def test_header(self):
        assert ToolFilter.from_headers({"x-mcp-code-mode": "1"}).code_mode is True
        assert ToolFilter.from_headers({"x-mcp-code-mode": "0"}).code_mode is False
        assert ToolFilter.from_headers({"x-mcp-code-mode": "off"}).code_mode is False
        assert ToolFilter.from_headers({}).code_mode is None

    def test_query_param(self):
        assert ToolFilter.from_query_params({"code_mode": "true"}).code_mode is True
        assert ToolFilter.from_query_params({"code_mode": "0"}).code_mode is False
        assert ToolFilter.from_query_params({}).code_mode is None

    def test_env(self, monkeypatch):
        monkeypatch.delenv("CHECK_CODE_MODE", raising=False)
        assert ToolFilter.from_env().code_mode is None
        monkeypatch.setenv("CHECK_CODE_MODE", "1")
        assert ToolFilter.from_env().code_mode is True
        monkeypatch.setenv("CHECK_CODE_MODE", "0")
        assert ToolFilter.from_env().code_mode is False

    def test_request_value_wins_in_either_direction(self):
        on = ToolFilter(code_mode=True)
        off = ToolFilter(code_mode=False)
        unset = ToolFilter()
        assert off.merge(on).code_mode is True
        assert on.merge(off).code_mode is False
        assert on.merge(unset).code_mode is True
        assert off.merge(unset).code_mode is False
        assert unset.merge(unset).code_mode is None


@pytest.mark.anyio
async def test_code_mode_is_the_default_with_a_microvm_image(default_server):
    async with Client(default_server) as client:
        names = {t.name for t in await client.list_tools()}
    assert names == {"get_stubs", "run_code"}


@pytest.mark.anyio
async def test_header_opts_out_of_default_code_mode(monkeypatch, default_server):
    _attach_request(monkeypatch, _FakeRequest(headers={"x-mcp-code-mode": "0"}))
    async with Client(default_server) as client:
        names = {t.name for t in await client.list_tools()}
        assert names == {"search_tools", "list_toolsets", "run_tool"}
        result = await client.call_tool("run_code", {"code": "1"}, raise_on_error=False)
    assert result.is_error
    assert "code mode is off" in result.content[0].text


@pytest.mark.anyio
async def test_query_param_opts_out_of_env_code_mode(monkeypatch, code_server):
    _attach_request(monkeypatch, _FakeRequest(query_params={"code_mode": "0"}))
    async with Client(code_server) as client:
        names = {t.name for t in await client.list_tools()}
    assert names == {"search_tools", "list_toolsets", "run_tool"}


def test_code_mode_instructions_follow_the_default(monkeypatch):
    from mcp_server_check import server as server_module

    monkeypatch.delenv("CHECK_TOOL_MODE", raising=False)
    monkeypatch.delenv("CHECK_CODE_MODE", raising=False)
    assert "## Code Mode" in server_module._create_server().instructions
    monkeypatch.setenv("CHECK_CODE_MODE", "0")
    assert "## Code Mode" not in server_module._create_server().instructions
    monkeypatch.delenv("CHECK_CODE_MICROVM_IMAGE")
    monkeypatch.delenv("CHECK_CODE_MODE")
    assert "## Code Mode" not in server_module._create_server().instructions

    def test_opt_in_does_not_relax_policy(self):
        policy = ToolFilter(read_only=True)
        merged = policy.merge(ToolFilter(code_mode=True))
        assert merged.read_only is True
        assert merged.code_mode is True


@pytest.mark.anyio
async def test_dynamic_mode_hides_code_tools_by_default(dynamic_server):
    async with Client(dynamic_server) as client:
        names = {t.name for t in await client.list_tools()}
        assert names == {"search_tools", "list_toolsets", "run_tool"}
        result = await client.call_tool("run_code", {"code": "1"}, raise_on_error=False)
        assert result.is_error
        assert "X-MCP-Code-Mode" in result.content[0].text
        result = await client.call_tool("get_stubs", {}, raise_on_error=False)
        assert result.is_error
        # Without the flag, search results are schemas, not stubs.
        result = await client.call_tool("search_tools", {"query": "list companies"})
        assert "parameters" in json.loads(result.content[0].text)[0]


@pytest.mark.anyio
async def test_header_enables_code_tools_per_request(
    mock_api, monkeypatch, dynamic_server
):
    mock_api.get("/companies").mock(return_value=httpx.Response(200, json=COMPANIES))
    _attach_request(monkeypatch, _FakeRequest(headers={"x-mcp-code-mode": "1"}))
    async with Client(dynamic_server) as client:
        names = {t.name for t in await client.list_tools()}
        assert names == {"get_stubs", "run_code"}
        result = await client.call_tool(
            "run_code",
            {"code": "page = await check.list_companies()\nlen(page['results'])"},
        )
        assert json.loads(result.content[0].text)["result"] == 2
        result = await client.call_tool(
            "search_tools", {"query": "list companies"}, raise_on_error=False
        )
        assert result.is_error


@pytest.mark.anyio
async def test_query_param_enables_code_tools_per_request(monkeypatch, dynamic_server):
    _attach_request(monkeypatch, _FakeRequest(query_params={"code_mode": "1"}))
    async with Client(dynamic_server) as client:
        result = await client.call_tool("get_stubs", {"toolset": "workplaces"})
    assert "async def list_workplaces(" in result.content[0].text


@pytest.mark.anyio
async def test_other_headers_leave_code_mode_off(monkeypatch, dynamic_server):
    _attach_request(monkeypatch, _FakeRequest(headers={"x-mcp-readonly": "1"}))
    async with Client(dynamic_server) as client:
        names = {t.name for t in await client.list_tools()}
        assert names == {"search_tools", "list_toolsets", "run_tool"}
        result = await client.call_tool("run_code", {"code": "1"}, raise_on_error=False)
    assert result.is_error
    assert "code mode is off" in result.content[0].text


# --- list pages in programs ---


@pytest.mark.anyio
async def test_run_code_list_pages_carry_full_records(mock_api, code_server):
    """A program filters list pages inside the sandbox and returns only its
    final value, so list tools give it full records. Summaries there forced
    an N+1: list, then get_* per record for the fields the summary dropped
    (one week of production traffic: 317 get_employee calls after
    list_employees in five programs)."""
    mock_api.get("/companies").mock(return_value=httpx.Response(200, json=COMPANIES))
    is_error, payload = await _run(
        code_server,
        "page = await check.list_companies()\n"
        '[c.get("secret_field") for c in page["results"]]',
    )
    assert not is_error, payload
    assert payload["result"] == ["x", "y"]
    assert [c["tool"] for c in payload["calls"]] == ["list_companies"]


@pytest.mark.anyio
async def test_run_tool_list_pages_stay_summaries_beside_run_code(
    mock_api, monkeypatch, dynamic_server
):
    """Full records are a code-mode affordance: the same list tool through
    run_tool, whose result reaches the model whole, still summarizes, before
    and after a code-mode program on the same server."""
    mock_api.get("/companies").mock(return_value=httpx.Response(200, json=COMPANIES))
    program = 'page = await check.list_companies()\nsorted(page["results"][0])'

    async def run_tool_fields(client) -> list[str]:
        _attach_request(monkeypatch, _FakeRequest())
        direct = await client.call_tool(
            "run_tool", {"tool_name": "list_companies", "arguments": {}}
        )
        return sorted(json.loads(direct.content[0].text)["results"][0])

    async with Client(dynamic_server) as client:
        assert await run_tool_fields(client) == ["id", "legal_name"]
        _attach_request(monkeypatch, _FakeRequest(headers={"x-mcp-code-mode": "1"}))
        result = await client.call_tool("run_code", {"code": program})
        assert json.loads(result.content[0].text)["result"] == [
            "id",
            "legal_name",
            "secret_field",
        ]
        assert await run_tool_fields(client) == ["id", "legal_name"]


@pytest.mark.anyio
async def test_run_code_composite_tools_carry_full_list_records(mock_api, code_server):
    """Composite tools build their list pieces with check_api_list, so a
    program gets full records from them too, with a payroll's inlined items
    replaced by a count the way get_payroll does."""
    mock_api.get("/companies/com_1").mock(
        return_value=httpx.Response(200, json={"id": "com_1", "legal_name": "Acme"})
    )
    mock_api.get("/employees").mock(
        return_value=httpx.Response(
            200,
            json={
                "results": [
                    {"id": "emp_1", "first_name": "Jane", "residence": {"state": "CA"}}
                ],
                "next": None,
                "previous": None,
            },
        )
    )
    mock_api.get("/payrolls").mock(
        return_value=httpx.Response(
            200,
            json={
                "results": [
                    {
                        "id": "pay_1",
                        "status": "paid",
                        "items": [{"id": "itm_1"}, {"id": "itm_2"}],
                    }
                ],
                "next": None,
                "previous": None,
            },
        )
    )
    mock_api.get("/bank_accounts").mock(
        return_value=httpx.Response(
            200, json={"results": [], "next": None, "previous": None}
        )
    )
    is_error, payload = await _run(
        code_server,
        'overview = await check.get_company_overview(company_id="com_1")\n'
        'employee = overview["employees"]["results"][0]\n'
        'payroll = overview["payrolls"]["results"][0]\n'
        '{"residence": employee.get("residence"), "payroll": payroll}',
    )
    assert not is_error, payload
    assert payload["result"] == {
        "residence": {"state": "CA"},
        "payroll": {"id": "pay_1", "status": "paid", "items_count": 2},
    }


@pytest.mark.anyio
async def test_run_code_list_payrolls_keeps_item_counts_unless_asked(
    mock_api, code_server
):
    """A key pinned before API version 2025-01-01 inlines every item of every
    payroll on a list page. Summaries used to hide that; full records keep
    the count instead, and the lists themselves only when the program asks."""
    mock_api.get("/payrolls").mock(
        return_value=httpx.Response(
            200,
            json={
                "results": [
                    {
                        "id": "pay_1",
                        "status": "paid",
                        "items": [{"id": "itm_1"}, {"id": "itm_2"}],
                        "contractor_payments": [],
                    }
                ],
                "next": None,
                "previous": None,
            },
        )
    )
    is_error, payload = await _run(
        code_server,
        'plain = await check.list_payrolls(company="com_1")\n'
        'full = await check.list_payrolls(company="com_1", include_items=True)\n'
        '{"plain": plain["results"][0], "full": full["results"][0]}',
    )
    assert not is_error, payload
    assert payload["result"]["plain"] == {
        "id": "pay_1",
        "status": "paid",
        "items_count": 2,
        "contractor_payments_count": 0,
    }
    assert payload["result"]["full"]["items"] == [{"id": "itm_1"}, {"id": "itm_2"}]


@pytest.mark.anyio
async def test_header_cannot_relax_server_policy(monkeypatch, dynamic_server):
    """Opting into code mode by header still runs under the env filter."""
    dynamic_server._static_filter = ToolFilter(read_only=True)
    _attach_request(monkeypatch, _FakeRequest(headers={"x-mcp-code-mode": "1"}))
    is_error, payload = await _run(dynamic_server, "1", writes=["create_workplace"])
    assert is_error
    assert "not available" in payload["detail"]


@pytest.mark.anyio
async def test_server_can_refuse_code_mode_opt_in(monkeypatch, dynamic_server):
    dynamic_server._static_filter = ToolFilter(
        exclude_tools=frozenset({"run_code", "get_stubs"})
    )
    _attach_request(monkeypatch, _FakeRequest(headers={"x-mcp-code-mode": "1"}))
    async with Client(dynamic_server) as client:
        names = {t.name for t in await client.list_tools()}
        assert names == {"search_tools", "list_toolsets", "run_tool"}
        result = await client.call_tool("run_code", {"code": "1"}, raise_on_error=False)
    assert result.is_error
    assert "not available" in result.content[0].text


# --- request headers narrow the env filter ---

TOOLS_HEADER = {"x-mcp-tools": "list_companies,approve_payroll,list_employees"}


def _env_server(monkeypatch, tool_mode: str, **env: str) -> CheckMCP:
    monkeypatch.setenv("CHECK_API_KEY", "test-key")
    monkeypatch.delenv("CHECK_API_BASE_URL", raising=False)
    monkeypatch.setenv("CHECK_CODE_TIMEOUT_SECS", "20")
    for name in (
        "CHECK_TOOLSETS",
        "CHECK_TOOLS",
        "CHECK_EXCLUDE_TOOLS",
        "CHECK_READ_ONLY",
        "CHECK_EXCLUDE_MONEY_MOVEMENT",
        "CHECK_EXCLUDE_DESTRUCTIVE",
        "CHECK_PREVIEW_TOOLSETS",
        "CHECK_CODE_MODE",
    ):
        monkeypatch.delenv(name, raising=False)
    # Code mode is the default with a MicroVM image; these tests opt in.
    monkeypatch.setenv("CHECK_CODE_MODE", "0")
    for name, value in env.items():
        monkeypatch.setenv(name, value)
    server = CheckMCP("Test Env Filter", lifespan=lifespan)
    setup_tools(server, tool_mode=tool_mode)
    return server


@pytest.mark.anyio
async def test_tools_header_stays_inside_env_toolsets_static_mode(monkeypatch):
    server = _env_server(monkeypatch, "all", CHECK_TOOLSETS="companies")
    _attach_request(monkeypatch, _FakeRequest(headers=TOOLS_HEADER))
    async with Client(server) as client:
        names = {t.name for t in await client.list_tools()}
        assert names == {"list_companies"}
        for name in ("approve_payroll", "list_employees"):
            result = await client.call_tool(name, {}, raise_on_error=False)
            assert result.is_error
            assert "not available in the current configuration" in (
                result.content[0].text
            )


@pytest.mark.anyio
async def test_tools_header_stays_inside_env_toolsets_dynamic_mode(monkeypatch):
    server = _env_server(monkeypatch, "dynamic", CHECK_TOOLSETS="companies")
    _attach_request(monkeypatch, _FakeRequest(headers=TOOLS_HEADER))
    async with Client(server) as client:
        for query in ("approve payroll", "list employees", "list companies"):
            result = await client.call_tool("search_tools", {"query": query})
            found = {r["name"] for r in json.loads(result.content[0].text)}
            assert found <= {"list_companies"}, query
        assert "list_companies" in found
        result = await client.call_tool("list_toolsets", {})
        toolsets = {r["toolset"] for r in json.loads(result.content[0].text)}
        assert toolsets == {"companies"}
        for name in ("approve_payroll", "list_employees"):
            result = await client.call_tool(
                "run_tool",
                {"tool_name": name, "arguments": {"payroll_id": "pay_1"}},
                raise_on_error=False,
            )
            assert result.is_error
            assert "not available in the current configuration" in (
                result.content[0].text
            )


@pytest.mark.anyio
async def test_tools_header_stays_inside_env_toolsets_code_mode(monkeypatch):
    server = _env_server(
        monkeypatch, "dynamic", CHECK_TOOLSETS="companies", CHECK_CODE_MODE="1"
    )
    _attach_request(monkeypatch, _FakeRequest(headers=TOOLS_HEADER))
    async with Client(server) as client:
        result = await client.call_tool(
            "get_stubs", {"tools": ["approve_payroll", "list_employees"]}
        )
        assert "def approve_payroll(" not in result.content[0].text
        assert "def list_employees(" not in result.content[0].text
        catalog = (await client.call_tool("get_stubs", {})).content[0].text
        assert "list_companies" in catalog
        assert "approve_payroll" not in catalog
        assert "list_employees" not in catalog
    is_error, payload = await _run(server, "1", writes=["approve_payroll"])
    assert is_error
    assert "not available" in payload["detail"]
    is_error, payload = await _run(server, "await check.list_employees()")
    assert is_error
    assert payload["calls"] == []
    assert "has no attribute 'list_employees'" in payload["detail"]


@pytest.mark.anyio
async def test_toolsets_header_narrows_env_tools(monkeypatch):
    server = _env_server(
        monkeypatch, "all", CHECK_TOOLS="list_companies,get_company,list_employees"
    )
    _attach_request(monkeypatch, _FakeRequest(headers={"x-mcp-toolsets": "companies"}))
    async with Client(server) as client:
        names = {t.name for t in await client.list_tools()}
        assert names == {"list_companies", "get_company"}
        result = await client.call_tool("list_employees", {}, raise_on_error=False)
        assert result.is_error
        assert "not available in the current configuration" in result.content[0].text


@pytest.mark.anyio
async def test_get_stubs_by_toolset(code_server):
    async with Client(code_server) as client:
        result = await client.call_tool("get_stubs", {"toolset": "workplaces"})
    stubs = result.content[0].text
    assert "async def list_workplaces(" in stubs
    assert "# write tool" in stubs  # create_workplace
    assert "async def list_companies(" not in stubs


@pytest.mark.anyio
async def test_get_stubs_toolset_and_query_are_compact_unless_asked(code_server):
    """A toolset fetch was the median get_stubs call and carried every
    docstring in the toolset to use one or two tools. The toolset and query
    forms now give signatures with one-line summaries; the full docstrings
    come with full=True."""
    async with Client(code_server) as client:
        by_toolset = (
            (await client.call_tool("get_stubs", {"toolset": "companies"}))
            .content[0]
            .text
        )
        by_query = (
            (await client.call_tool("get_stubs", {"query": "list companies"}))
            .content[0]
            .text
        )
        full = (
            (
                await client.call_tool(
                    "get_stubs", {"toolset": "companies", "full": True}
                )
            )
            .content[0]
            .text
        )
    for compact in (by_toolset, by_query):
        assert "async def list_companies(" in compact
        assert '"""List companies in your Check account."""' in compact
        assert "cursor: Pagination cursor" not in compact
        assert "call get_stubs(tools=[...])" in compact
    assert "cursor: Pagination cursor" in full
    assert len(by_toolset) < len(full) / 2


@pytest.mark.anyio
async def test_get_stubs_named_tools_carry_full_docstrings(code_server):
    """Naming a tool is asking for its documentation, with or without a query."""
    async with Client(code_server) as client:
        named = (
            (await client.call_tool("get_stubs", {"tools": ["list_companies"]}))
            .content[0]
            .text
        )
        queried = (
            (
                await client.call_tool(
                    "get_stubs",
                    {"query": "list companies", "tools": ["list_companies"]},
                )
            )
            .content[0]
            .text
        )
    for stubs in (named, queried):
        assert "async def list_companies(" in stubs
        assert "cursor: Pagination cursor" in stubs
        assert "call get_stubs(tools=[...])" not in stubs


@pytest.mark.anyio
async def test_stubs_resource_is_the_compact_file_for_every_visible_tool(code_server):
    """A harness reads check://stubs once per session and puts it in its
    system prompt, so it has to be the whole visible set, compact, with the
    header, and shaped by the same filter get_stubs honors."""
    async with Client(code_server) as client:
        stubs = (await client.read_resource("check://stubs"))[0].text
    assert "already imported in programs run with run_code" in stubs
    assert "# ---- workplaces ----" in stubs
    assert "# ---- companies ----" in stubs
    assert "async def list_workplaces(" in stubs
    assert "# write tool\nasync def create_workplace(" in stubs
    assert "cursor: Pagination cursor" not in stubs
    assert "call get_stubs(tools=[...])" in stubs

    code_server._static_filter = ToolFilter(read_only=True, code_mode=True)
    async with Client(code_server) as client:
        read_only = (await client.read_resource("check://stubs"))[0].text
    assert "async def list_workplaces(" in read_only
    assert "create_workplace" not in read_only


@pytest.mark.anyio
async def test_get_stubs_header_shows_search_then_get_in_one_program(code_server):
    """Every get_stubs answer, keyword queries included, opens with the header
    that tells the model search_* results are thin and shows the branch that
    chains into get_* inside the same program."""
    async with Client(code_server) as client:
        by_query = (
            (await client.call_tool("get_stubs", {"query": "list companies"}))
            .content[0]
            .text
        )
        by_toolset = (
            (await client.call_tool("get_stubs", {"toolset": "workplaces"}))
            .content[0]
            .text
        )
        named = (
            (await client.call_tool("get_stubs", {"tools": ["search_companies"]}))
            .content[0]
            .text
        )
    for stubs in (by_query, by_toolset, named):
        assert "search_* results are" in stubs
        assert 'hits = (await check.search_companies(query="Golden Crust"))' in stubs
        assert 'company = await check.get_company(company_id=hits[0]["id"])' in stubs
        assert '{"matches": hits, "company": company}' in stubs
        # Programs get full list records, so the header no longer tells the
        # model to call get_* per record or carries the summary field table.
        assert "List pages carry full records in programs" in stubs
        assert "List results are summaries" not in stubs
        assert "com_* ->" not in stubs
        assert "{summary_fields}" not in stubs
    # The thin-result warning is in search_companies' own docstring too, which
    # the compact query form leaves out and the named form carries.
    assert "Results carry only id, legal_name, and trade_name" in named


@pytest.mark.anyio
async def test_get_stubs_header_says_to_read_fields_defensively(code_server):
    """A program that indexes a field the response lacks dies on KeyError and
    costs a rerun; early runs had seven of those in 43 cases. The
    header tells the model to .get() fields it has not seen yet."""
    async with Client(code_server) as client:
        stubs = (
            (await client.call_tool("get_stubs", {"toolset": "platform"}))
            .content[0]
            .text
        )
    assert 'record.get("field")' in stubs
    assert "KeyError" in stubs
    assert "costs a rerun" in stubs


@pytest.mark.anyio
async def test_get_stubs_header_says_how_to_catch_a_failed_call(code_server):
    """Seven of 26 failed production programs in one week were one 404, 403,
    or 400 inside an asyncio.gather ending the whole program, and only 13 of
    347 programs used return_exceptions=True. The header names check.APIError,
    its attributes, and both ways to keep a batch going."""
    async with Client(code_server) as client:
        stubs = (
            (await client.call_tool("get_stubs", {"toolset": "platform"}))
            .content[0]
            .text
        )
    assert "check.APIError (a RuntimeError)" in stubs
    assert "`.status_code`" in stubs
    assert '`.type` (the API\'s error type: "not_found"' in stubs
    assert "try/except check.APIError" in stubs
    assert "return_exceptions=True) and check isinstance(r, Exception)" in stubs
    assert "try/except RuntimeError" not in stubs


@pytest.mark.anyio
async def test_get_stubs_header_says_each_program_starts_empty(code_server):
    """Six of the fourteen failed programs in the Nov 13 evening eval runs were
    a NameError on a variable an earlier program had defined: the model assumed
    state carries across run_code calls. The header and the run_code docstring
    both say it does not."""
    async with Client(code_server) as client:
        stubs = (
            (await client.call_tool("get_stubs", {"toolset": "platform"}))
            .content[0]
            .text
        )
        run_code = next(t for t in await client.list_tools() if t.name == "run_code")
    assert "Each program starts empty" in stubs
    assert "NameError" in stubs
    assert "Each program starts empty" in run_code.description


@pytest.mark.anyio
async def test_get_stubs_without_arguments_returns_catalog(code_server):
    async with Client(code_server) as client:
        result = await client.call_tool("get_stubs", {})
    catalog = result.content[0].text
    assert "# ---- workplaces (4 tools) ----" in catalog
    # Argument names, optional ones marked =, the common paging ones left off.
    assert "# list_workplaces(company=, metadata=)\n" in catalog
    assert "# get_employee(employee_id)\n" in catalog
    assert "# get_payroll(payroll_id, include_items=)\n" in catalog
    assert "create_workplace(" in catalog and ")*\n" in catalog  # writes marked
    assert "async def" not in catalog  # names, not typed signatures
    # The catalog opens every code-mode session, so it carries the planning
    # guidance header-opt-in clients never get from the server instructions.
    assert "Plan one program for the whole job" in catalog
    assert "asyncio.gather" in catalog
    assert "writes in a second program" in catalog
    # Argument names roughly doubled it (12k to 26k characters). Programs
    # fetch the catalog rarely (50 of 1,460 get_stubs calls in production),
    # but those that did and skipped the stubs guessed arguments.
    assert len(catalog) < 30_000


@pytest.mark.anyio
async def test_get_stubs_query_returns_matching_stubs(code_server):
    async with Client(code_server) as client:
        result = await client.call_tool("get_stubs", {"query": "list companies"})
        stubs = result.content[0].text
        assert "async def list_companies(" in stubs
        assert "async def list_workplaces(" not in stubs
        result = await client.call_tool(
            "get_stubs", {"query": "list companies", "toolset": "workplaces"}
        )
        assert "async def list_companies(" not in result.content[0].text
        result = await client.call_tool("get_stubs", {"query": "zzzz-nothing"})
        assert result.content[0].text.startswith("# No tools match")


@pytest.mark.anyio
async def test_get_stubs_catalog_respects_filter(code_server):
    code_server._static_filter = ToolFilter(read_only=True, code_mode=True)
    async with Client(code_server) as client:
        catalog = (await client.call_tool("get_stubs", {})).content[0].text
    assert "list_workplaces" in catalog
    assert "create_workplace" not in catalog


# --- run_code ---


@pytest.mark.anyio
async def test_run_code_chains_calls_in_one_turn(mock_api, code_server):
    mock_api.get("/companies").mock(return_value=httpx.Response(200, json=COMPANIES))
    for cid, state in (("com_1", "CA"), ("com_2", "NY")):
        mock_api.get(f"/companies/{cid}").mock(
            return_value=httpx.Response(
                200, json={"id": cid, "legal_name": "x", "address": {"state": state}}
            )
        )
    code = """
import asyncio
import check

page = await check.list_companies(limit=2)
details = await asyncio.gather(
    *[check.get_company(company_id=c["id"]) for c in page["results"]]
)
print("fetched", len(details))
{"count": page["result_count"], "states": sorted(d["address"]["state"] for d in details)}
"""
    is_error, payload = await _run(code_server, code)

    assert not is_error, payload
    assert payload["result"] == {"count": 2, "states": ["CA", "NY"]}
    assert payload["logs"] == "fetched 2\n"
    assert [c["tool"] for c in payload["calls"]] == [
        "list_companies",
        "get_company",
        "get_company",
    ]
    assert all(c["status"] == "ok" for c in payload["calls"])
    assert payload["calls"][0]["arguments"] == {"limit": 2}
    assert mock_api.calls.call_count == 3


# --- call trace and progress ---


def test_call_summary_and_trace():
    ok = CallRecord(
        tool="list_employees",
        arguments={"company": "com_1", "limit": 100},
        status="ok",
        duration_ms=340,
    )
    failed = CallRecord(
        tool="get_employee",
        arguments={"employee_id": "emp_9"},
        status="error",
        duration_ms=95,
        retries=1,
        error={"error": True, "status_code": 404, "detail": "Not found."},
    )
    pending = CallRecord(tool="get_company", arguments={"company_id": "com_1"})
    assert ok.summary() == "list_employees(company='com_1', limit=100) ok 340ms"
    assert failed.summary() == (
        "get_employee(employee_id='emp_9') error 95ms after 1 retry: 404 Not found."
    )
    assert pending.summary() == "get_company(company_id='com_1') pending"
    trace = render_trace([ok, failed, pending], 1912)
    assert trace.splitlines() == [
        "Tool calls: 3 in 1912ms",
        "1. " + ok.summary(),
        "2. " + failed.summary(),
        "3. " + pending.summary(),
    ]
    assert render_trace([]) == "Tool calls: none"
    long_args = CallRecord(tool="t", arguments={"ids": list(range(100))}).summary()
    assert len(long_args) < 160 and long_args.endswith("…) pending")
    assert CallRecord.from_dict(failed.to_dict()) == failed


def _log_size(log: dict) -> int:
    """The characters a call log adds to a response: its JSON and its trace."""
    calls = [CallRecord.from_dict(c) for c in log["calls"]]
    return len(json.dumps(log, indent=2)) + len(
        render_trace(calls, omitted=log.get("calls_omitted"))
    )


def test_call_log_truncates_a_huge_argument():
    """A program that passed whole records back in echoed 562k characters of
    arguments for a 256-character result; each call's arguments are cut."""
    huge = CallRecord(
        tool="update_employee",
        arguments={"employee_id": "emp_1", "records": ["x" * 100] * 5000},
        status="ok",
        duration_ms=5,
    )
    small = CallRecord(tool="get_company", arguments={"company_id": "com_1"})

    log = call_log([huge, small])

    assert set(log) == {"calls"}
    text = json.dumps(huge.arguments)
    arguments = log["calls"][0]["arguments"]
    assert arguments == (
        f"{text[:MAX_ARGUMENT_CHARS]}... [truncated "
        f"{len(text) - MAX_ARGUMENT_CHARS} chars]"
    )
    assert log["calls"][1]["arguments"] == {"company_id": "com_1"}
    assert _log_size(log) <= MAX_CALL_LOG_CHARS
    # The trace reads the truncated text as the arguments.
    summary = CallRecord.from_dict(log["calls"][0]).summary()
    assert summary.startswith('update_employee({"employee_id": "emp_1"')
    assert summary.endswith("…) ok 5ms")


def test_call_log_drops_arguments_before_calls():
    calls = [
        CallRecord(
            tool="create_employee",
            arguments={"company": "com_1", "first_name": "Jane", "notes": "n" * 250},
            status="ok",
            duration_ms=5,
        )
        for _ in range(30)
    ]

    log = call_log(calls)

    assert len(log["calls"]) == 30
    assert "calls_omitted" not in log
    assert log["calls"][0] == {
        "tool": "create_employee",
        "status": "ok",
        "duration_ms": 5,
    }
    assert "Arguments are omitted" in log["calls_note"]
    assert _log_size(log) <= MAX_CALL_LOG_CHARS
    record = CallRecord.from_dict(log["calls"][0])
    assert record.arguments is None
    assert record.summary() == "create_employee(…) ok 5ms"


def test_call_log_keeps_the_first_and_last_calls_and_counts_the_rest():
    calls = [
        CallRecord(
            tool="get_company",
            arguments={"company_id": f"com_{i}"},
            status="ok",
            duration_ms=5,
        )
        for i in range(199)
    ]
    failed = CallRecord(
        tool="get_employee",
        arguments={"employee_id": "emp_9"},
        status="error",
        duration_ms=95,
        retries=1,
        error={"error": True, "status_code": 404, "detail": "Not found."},
    )

    log = call_log([*calls, failed])

    omitted = log["calls_omitted"]
    kept = len(log["calls"])
    assert 0 < kept < 200
    assert omitted["count"] == 200 - kept
    assert omitted["after"] in (kept // 2, (kept + 1) // 2)
    assert log["calls"][0] == {"tool": "get_company", "status": "ok", "duration_ms": 5}
    assert log["calls"][-1] == {
        "tool": "get_employee",
        "status": "error",
        "duration_ms": 95,
        "retries": 1,
        "error": {"error": True, "status_code": 404, "detail": "Not found."},
    }
    first_left_out = omitted["after"] + 1
    assert log["calls_note"] == (
        f"The call log is capped at {MAX_CALL_LOG_CHARS} characters: arguments "
        f"are omitted, and calls {first_left_out} to "
        f"{omitted['after'] + omitted['count']} of 200 are left out."
    )
    assert _log_size(log) <= MAX_CALL_LOG_CHARS

    trace = render_trace(
        [CallRecord.from_dict(c) for c in log["calls"]], 40, log["calls_omitted"]
    ).splitlines()
    assert trace[0] == "Tool calls: 200 in 40ms"
    assert (
        trace[omitted["after"] + 1] == f"… {omitted['count']} calls left out of the log"
    )
    assert trace[-1].startswith("200. get_employee(…) error")

    # A smaller room keeps fewer calls; none at all still counts them.
    assert call_log(calls, 0)["calls_omitted"] == {"after": 0, "count": 199}
    assert render_trace([], omitted={"after": 0, "count": 3}).splitlines() == [
        "Tool calls: 3",
        "… 3 calls left out of the log",
    ]


@pytest.mark.anyio
async def test_run_code_returns_trace_block(mock_api, code_server):
    mock_api.get("/companies").mock(return_value=httpx.Response(200, json=COMPANIES))
    mock_api.get("/companies/com_1").mock(
        return_value=httpx.Response(404, json={"error": "Not found."})
    )
    code = """
page = await check.list_companies()
try:
    await check.get_company(company_id="com_1")
except RuntimeError:
    pass
len(page["results"])
"""
    async with Client(code_server) as client:
        result = await client.call_tool("run_code", {"code": code})
    assert len(result.content) == 2
    assert json.loads(result.content[0].text)["result"] == 2
    trace = result.content[1].text.splitlines()
    assert trace[0].startswith("Tool calls: 2 in ")
    assert trace[1].startswith("1. list_companies() ok ")
    assert trace[2].startswith("2. get_company(company_id='com_1') error ")
    assert "404" in trace[2]


@pytest.mark.anyio
async def test_run_code_reports_each_call_as_progress(mock_api, code_server):
    mock_api.get("/companies").mock(return_value=httpx.Response(200, json=COMPANIES))
    mock_api.get("/companies/com_1").mock(
        return_value=httpx.Response(200, json={"id": "com_1"})
    )
    seen: list[tuple[float, float | None, str | None]] = []

    async def on_progress(progress, total, message):
        seen.append((progress, total, message))

    code = """
await check.list_companies()
await check.get_company(company_id="com_1")
1
"""
    async with Client(code_server) as client:
        await client.call_tool("run_code", {"code": code}, progress_handler=on_progress)
    assert [p for p, _, _ in seen] == [1, 2]
    assert seen[0][2].startswith("list_companies() ok ")
    assert seen[1][2].startswith("get_company(company_id='com_1') ok ")


@pytest.mark.anyio
async def test_run_code_survives_a_failing_progress_report(
    mock_api, monkeypatch, code_server
):
    mock_api.get("/companies").mock(return_value=httpx.Response(200, json=COMPANIES))

    async def broken(self, *args, **kwargs):
        raise RuntimeError("client went away")

    monkeypatch.setattr(Context, "report_progress", broken)
    is_error, payload = await _run(
        code_server, "len((await check.list_companies())['results'])"
    )
    assert not is_error
    assert payload["result"] == 2
    assert payload["calls"][0]["status"] == "ok"


@pytest.mark.anyio
async def test_run_code_needs_no_import(mock_api, code_server):
    mock_api.get("/companies/com_1").mock(
        return_value=httpx.Response(200, json={"id": "com_1"})
    )
    is_error, payload = await _run(
        code_server, '(await check.get_company(company_id="com_1"))["id"]'
    )
    assert not is_error, payload
    assert payload["result"] == "com_1"


@pytest.mark.anyio
async def test_run_code_accepts_positional_arguments(mock_api, code_server):
    mock_api.get("/companies/com_1").mock(
        return_value=httpx.Response(200, json={"id": "com_1"})
    )
    is_error, payload = await _run(
        code_server, 'import check\n(await check.get_company("com_1"))["id"]'
    )
    assert not is_error, payload
    assert payload["result"] == "com_1"
    assert payload["calls"][0]["arguments"] == {"company_id": "com_1"}


@pytest.fixture
def corrections_in_preview():
    """Treat corrections as a preview toolset again, to exercise the opt-in.

    ``code_mode`` imports the constant by name, so it needs its own patch.
    """
    with (
        mock.patch(
            "mcp_server_check.tool_filter.PREVIEW_TOOLSETS", frozenset({"corrections"})
        ),
        mock.patch(
            "mcp_server_check.code_mode.PREVIEW_TOOLSETS", frozenset({"corrections"})
        ),
    ):
        yield


@pytest.mark.anyio
@pytest.mark.usefixtures("corrections_in_preview")
async def test_run_code_says_why_a_tool_is_missing_from_check(mock_api, code_server):
    for code, note in (
        (
            'await check.get_compny(company_id="com_1")',
            "get_compny: no such tool. Call get_stubs(query='get_compny')",
        ),
        (
            'await check.create_workplace(company="com_1", name="HQ", address={})',
            "create_workplace: a write tool; name it in run_code's writes",
        ),
        (
            'await check.create_correction(payroll="pay_1")',
            "create_correction: in the preview toolset 'corrections'",
        ),
    ):
        is_error, payload = await _run(code_server, code)
        assert is_error
        assert payload["kind"] == "runtime_error"
        assert payload["calls"] == []
        assert note in payload["detail"]


@pytest.mark.anyio
async def test_run_code_says_when_a_tool_is_hidden_by_configuration(
    mock_api, monkeypatch
):
    monkeypatch.setenv("CHECK_API_KEY", "test-key")
    monkeypatch.setenv("CHECK_READ_ONLY", "1")
    monkeypatch.setenv("CHECK_CODE_MODE", "1")
    server = CheckMCP("Test Code", lifespan=lifespan)
    setup_tools(server)
    is_error, payload = await _run(
        server, 'await check.create_workplace(company="com_1", name="HQ", address={})'
    )
    assert is_error
    assert payload["kind"] == "runtime_error"
    assert "create_workplace: hidden by the server's configuration" in payload["detail"]


# --- sandbox limits ---


def test_sandbox_hint():
    from mcp_server_check.code_mode import sandbox_hint

    assert "Split the work" in sandbox_hint(
        "Program exceeded its budget of 200 tool calls."
    )
    assert sandbox_hint("KeyError: 'x'") is None
    assert "search_companies" in sandbox_hint(
        "The program did not finish within 25 seconds. Make fewer or more "
        "parallel calls."
    )
    assert "await main()" in sandbox_hint(
        "RuntimeError: asyncio.run() cannot be called from a running event loop"
    )


def test_await_asyncio_run():
    from mcp_server_check.code_mode import await_asyncio_run

    assert await_asyncio_run("x = asyncio.run(main())") == "x = (await main())"
    # Subscripting the result keeps working: await binds looser than [].
    assert await_asyncio_run("asyncio.run(main())['a']") == "(await main())['a']"
    # Newlines the call spanned stay, so later line numbers do not move.
    code = "r = asyncio.run(\n    main()\n)\nboom"
    rewritten = await_asyncio_run(code)
    assert rewritten.count("\n") == code.count("\n")
    assert rewritten.startswith("r = (await main()")
    # Columns are UTF-8 bytes; a non-ASCII string before the call must not
    # shift the rewrite.
    assert (
        await_asyncio_run("print('é'); asyncio.run(main())")
        == "print('é'); (await main())"
    )
    # Inside a plain def, await would be a SyntaxError, so it is left alone.
    code = "def go():\n    return asyncio.run(main())\n"
    assert await_asyncio_run(code) == code
    code = "async def go():\n    return asyncio.run(main())\n"
    assert await_asyncio_run(code) == "async def go():\n    return (await main())\n"
    # Keyword arguments configure the loop asyncio.run would have made, which
    # the program never gets, so they are dropped (newlines kept).
    assert await_asyncio_run("asyncio.run(main(), debug=True)") == "(await main())"
    code = "r = asyncio.run(\n    main(),\n    debug=True,\n)\nboom"
    rewritten = await_asyncio_run(code)
    assert rewritten.startswith("r = (await main()")
    assert rewritten.count("\n") == code.count("\n")
    # Other asyncio calls, and programs without asyncio.run, are untouched.
    gather = "a, b = await asyncio.gather(main(), other())\nawait asyncio.sleep(0)\n"
    for untouched in (gather, "x = 1", "asyncio.run("):
        assert await_asyncio_run(untouched) == untouched


def test_asyncio_run_in_a_plain_def_still_compiles():
    """A call the rewrite must leave alone has to reach the runner as valid
    Python: an await inside a plain def would turn a runtime error the hint
    explains into a syntax error it does not."""
    from mcp_server_check.code_mode import await_asyncio_run
    from mcp_server_check.microvm_runner import compile_program

    code = "async def main():\n    return 1\n\ndef go():\n    return asyncio.run(main())\n\ngo()\n"
    assert await_asyncio_run(code) == code
    compile_program(code)


@pytest.mark.anyio
async def test_run_code_runs_a_program_that_calls_asyncio_run(mock_api, code_server):
    """asyncio.run(main()), the usual end of an async script, used to fail
    with "cannot be called from a running event loop" before any call."""
    mock_api.get("/companies/com_1").mock(
        return_value=httpx.Response(200, json={"id": "com_1"})
    )
    code = """
import asyncio

async def main():
    return await check.get_company(company_id="com_1")

company = asyncio.run(main())
company["id"]
"""
    is_error, payload = await _run(code_server, code)
    assert not is_error, payload
    assert payload["result"] == "com_1"


@pytest.mark.anyio
async def test_run_code_asyncio_run_as_last_line_is_the_result(mock_api, code_server):
    """The script shape that failed in production: the program ends with a
    bare asyncio.run(main()), so main()'s value is the result."""
    mock_api.get("/companies/com_1").mock(
        return_value=httpx.Response(200, json={"id": "com_1", "legal_name": "One"})
    )
    code = """
async def main():
    company = await check.get_company(company_id="com_1")
    return {"name": company.get("legal_name")}

asyncio.run(main())
"""
    is_error, payload = await _run(code_server, code)
    assert not is_error, payload
    assert payload["result"] == {"name": "One"}
    assert [c["tool"] for c in payload["calls"]] == ["get_company"]


@pytest.mark.anyio
async def test_run_code_asyncio_run_assigned_then_returned(mock_api, code_server):
    mock_api.get("/companies/com_1").mock(
        return_value=httpx.Response(200, json={"id": "com_1"})
    )
    code = """
async def main():
    return await check.get_company(company_id="com_1")

result = asyncio.run(main(), debug=True)
result
"""
    is_error, payload = await _run(code_server, code)
    assert not is_error, payload
    assert payload["result"] == {"id": "com_1"}


@pytest.mark.anyio
async def test_stub_header_says_not_to_call_asyncio_run(code_server):
    async with Client(code_server) as client:
        result = await client.call_tool("get_stubs", {"toolset": "platform"})
    stubs = result.content[0].text
    assert "do not call asyncio.run" in stubs
    assert "rewrites asyncio.run(x) to await x" in stubs


@pytest.mark.anyio
async def test_stub_header_states_the_parameter_naming_rule(code_server):
    async with Client(code_server) as client:
        result = await client.call_tool("get_stubs", {"toolset": "platform"})
    stubs = result.content[0].text
    assert "list_* tools take the entity itself" in stubs
    assert "single-record tools (get_*, update_*, delete_*) take" in stubs
    assert "`<entity>_id=`" in stubs


@pytest.mark.anyio
async def test_run_code_says_get_stubs_is_not_callable_in_a_program(code_server):
    is_error, payload = await _run(code_server, "await get_stubs()")
    assert is_error
    assert "NameError" in payload["detail"]
    assert "get_stubs: a tool of this server" in payload["detail"]


@pytest.mark.anyio
async def test_run_code_says_tools_need_the_check_prefix(code_server):
    is_error, payload = await _run(code_server, 'await get_company(company_id="com_1")')
    assert is_error
    assert "await check.get_company(...)" in payload["detail"]


@pytest.mark.anyio
async def test_run_code_gives_no_note_for_an_ordinary_undefined_name(code_server):
    is_error, payload = await _run(code_server, "payroll_rows")
    assert is_error
    assert "name 'payroll_rows' is not defined" in payload["detail"]
    assert "a tool of this server" not in payload["detail"]
    assert "live on the `check` module" not in payload["detail"]


@pytest.mark.anyio
async def test_run_code_wraps_a_string_passed_for_a_list(mock_api, code_server):
    """list_taxes(jurisdiction="nm") failed validation; it means ["nm"]."""
    route = mock_api.get("/taxes").mock(
        return_value=httpx.Response(200, json={"results": [], "next": None})
    )
    is_error, payload = await _run(
        code_server, 'await check.list_taxes(jurisdiction="nm")'
    )
    assert not is_error, payload
    assert route.calls.last.request.url.params.get_list("jurisdiction") == ["nm"]
    assert payload["calls"][0]["arguments"] == {"jurisdiction": ["nm"]}


@pytest.mark.anyio
async def test_run_code_wraps_a_string_passed_for_a_list_of_literals(
    mock_api, code_server
):
    """list_payrolls(type="regular") means ["regular"] when type is a list of
    Literal strings, as it does for a plain list[str]."""
    route = mock_api.get("/payrolls").mock(
        return_value=httpx.Response(200, json={"results": [], "next": None})
    )
    is_error, payload = await _run(
        code_server, 'await check.list_payrolls(type="regular")'
    )
    assert not is_error, payload
    assert route.calls.last.request.url.params.get_list("type") == ["regular"]


@pytest.mark.anyio
async def test_run_code_value_outside_a_literal_names_the_allowed_values(
    mock_api, code_server
):
    """A value the API would reject never leaves the server, and the error
    says which values are allowed."""
    route = mock_api.get("/filings")
    is_error, payload = await _run(
        code_server, 'await check.list_filings(company="com_1", period="Q3")'
    )
    assert is_error
    assert not route.called
    assert "ValueError: 1 validation error for call[list_filings]" in payload["detail"]
    assert "Input should be 'annual', 'q1', 'q2', 'q3'" in payload["detail"]
    assert "list_filings takes: async def list_filings(" in payload["detail"]
    assert payload["calls"][0]["status"] == "error"


@pytest.mark.anyio
async def test_run_code_wrong_argument_name_shows_the_signature(code_server):
    """get_company takes company_id where list tools take company."""
    is_error, payload = await _run(
        code_server, 'await check.get_company(company="com_1")'
    )
    assert is_error
    assert "Unexpected keyword argument" in payload["detail"]
    assert (
        "get_company takes: async def get_company(company_id: str" in payload["detail"]
    )


class TestCoerceStringLists:
    """The helper on its own: what it changes and what it leaves alone."""

    @staticmethod
    def _call(fn, **arguments):
        import typing

        return coerce_string_lists(arguments, typing.get_type_hints(fn))

    def test_wraps_a_string_for_every_string_list_spelling(self):
        async def tool(
            ctx,
            plain: list[str],
            optional: list[str] | None = None,
            seq: Sequence[str] | None = None,
        ): ...

        assert self._call(tool, plain="a", optional="b", seq="c") == {
            "plain": ["a"],
            "optional": ["b"],
            "seq": ["c"],
        }
        assert self._call(tool, plain=["a"]) == {"plain": ["a"]}

    def test_does_not_coerce_other_types_or_rename(self):
        async def tool(
            ctx,
            company_id: str,
            items: list[dict] | None = None,
            count: int | None = None,
        ): ...

        assert self._call(tool, company="c", items="x", count="3") == {
            "company": "c",
            "items": "x",
            "count": "3",
        }


@pytest.mark.anyio
async def test_run_code_list_tools_take_the_entity_name(mock_api, code_server):
    """A path-based list takes company=, like every other list tool."""
    route = mock_api.get("/companies/com_1/tax_deposits").mock(
        return_value=httpx.Response(200, json={"results": [], "next": None})
    )
    is_error, payload = await _run(
        code_server, 'await check.list_company_tax_deposits(company="com_1")'
    )
    assert not is_error, payload
    assert route.called


@pytest.mark.anyio
async def test_run_code_too_large_names_the_largest_parts(mock_api, monkeypatch):
    monkeypatch.setenv("CHECK_API_KEY", "test-key")
    monkeypatch.delenv("CHECK_API_BASE_URL", raising=False)
    monkeypatch.setenv("CHECK_CODE_MODE", "1")
    monkeypatch.setenv("CHECK_MAX_RESULT_CHARS", "5000")
    server = CheckMCP("Test Code", lifespan=lifespan)
    setup_tools(server)
    is_error, payload = await _run(
        server, '[{"id": "log_1", "response_body": "x" * 20000}]'
    )
    assert is_error
    assert payload["response_too_large"] is True
    detail = payload["detail"]
    assert "Largest parts: result[0]['response_body'] (20,002 characters)" in detail
    assert payload["shape"] == {
        "type": "list",
        "size": len(
            json.dumps(
                [{"id": "log_1", "response_body": "x" * 20000}], separators=(",", ":")
            )
        ),
        "length": 1,
        "item_keys": ["id", "response_body"],
    }


@pytest.mark.anyio
async def test_run_code_result_alone_over_the_budget_is_too_large(code_server):
    """The default budget still rejects a program whose own result is too big,
    and the size it reports is the whole response."""
    async with Client(code_server) as client:
        result = await client.call_tool(
            "run_code", {"code": '"x" * 60000'}, raise_on_error=False
        )
    assert result.is_error
    payload = json.loads(result.content[0].text)
    assert payload["response_too_large"] is True
    assert payload["limit"] == 50_000
    assert payload["size"] > len(
        json.dumps({"result": "x" * 60000, "logs": ""}, indent=2)
    )
    assert payload["detail"].startswith(
        f"The run_code result is {payload['size']} characters"
    )


def _budget_server(monkeypatch, budget: int, timeout: str = "20") -> CheckMCP:
    monkeypatch.setenv("CHECK_API_KEY", "test-key")
    monkeypatch.delenv("CHECK_API_BASE_URL", raising=False)
    monkeypatch.setenv("CHECK_CODE_MODE", "1")
    monkeypatch.setenv("CHECK_CODE_TIMEOUT_SECS", timeout)
    monkeypatch.setenv("CHECK_MAX_RESULT_CHARS", str(budget))
    server = CheckMCP("Test Code", lifespan=lifespan)
    setup_tools(server)
    return server


@pytest.mark.anyio
async def test_run_code_call_log_shrinks_to_fit_the_budget(mock_api, monkeypatch):
    """The call log counts toward the result budget: a small result with a
    long log passes, with the log cut to what the result leaves of the budget."""
    server = _budget_server(monkeypatch, 3000)
    mock_api.get("/companies/com_1").mock(
        return_value=httpx.Response(200, json={"id": "com_1"})
    )
    code = """
import asyncio
import check
for _ in range(6):
    await asyncio.gather(*[check.get_company(company_id="com_1") for _ in range(10)])
"x" * 1000
"""
    async with Client(server) as client:
        result = await client.call_tool(
            "run_code", {"code": code}, raise_on_error=False
        )

    assert result.is_error is False, result.content[0].text
    assert sum(len(block.text) for block in result.content) <= 3000
    payload = json.loads(result.content[0].text)
    assert payload["result"] == "x" * 1000
    assert len(payload["calls"]) < 60
    assert len(payload["calls"]) + payload["calls_omitted"]["count"] == 60
    trace = result.content[1].text.splitlines()
    assert trace[0].startswith("Tool calls: 60 in ")
    assert trace[1].startswith("1. get_company(…) ok ")
    assert any(line.endswith("calls left out of the log") for line in trace)


@pytest.mark.anyio
async def test_run_code_huge_arguments_stay_under_the_budget(mock_api, code_server):
    """Arguments the program passed in are cut in the log, so they cannot
    turn a short result into a long response."""
    mock_api.get("/companies").mock(return_value=httpx.Response(200, json=COMPANIES))
    code = """
import asyncio
import check
blob = "y" * 20_000
await asyncio.gather(*[check.list_companies(ids=[blob]) for _ in range(3)])
"done"
"""
    async with Client(code_server) as client:
        result = await client.call_tool(
            "run_code", {"code": code}, raise_on_error=False
        )

    payload = json.loads(result.content[0].text)
    assert sum(len(block.text) for block in result.content) < 50_000
    assert len(payload["calls"]) == 3
    arguments = payload["calls"][0]["arguments"]
    assert isinstance(arguments, str)
    assert "... [truncated " in arguments


@pytest.mark.anyio
async def test_run_code_timeout_log_stays_under_the_budget(mock_api, monkeypatch):
    """A timeout's failure payload carries the call log too; huge arguments
    and many calls still leave it under the budget."""
    server = _budget_server(monkeypatch, 50_000, timeout="2")
    mock_api.get("/companies").mock(return_value=httpx.Response(200, json=COMPANIES))
    code = """
import asyncio
import check
blob = "z" * 20_000
for _ in range(15):
    await asyncio.gather(*[check.list_companies(ids=[blob]) for _ in range(10)])
await asyncio.sleep(30)
"""
    async with Client(server) as client:
        result = await client.call_tool(
            "run_code", {"code": code}, raise_on_error=False
        )

    assert result.is_error
    text = "".join(block.text for block in result.content)
    assert len(text) < 50_000
    payload = json.loads(result.content[0].text)
    assert payload["kind"] == "timeout"
    assert len(payload["calls"]) + payload["calls_omitted"]["count"] == 150
    assert "left out" in payload["calls_note"]


def test_unawaited_coroutines():
    from mcp_server_check.code_mode import unawaited_coroutines

    assert unawaited_coroutines("async def main():\n    return 1\n") == ["main"]
    assert unawaited_coroutines("async def main():\n    return 1\nawait main()") == []
    # A helper called from the awaited entry point counts as called.
    code = "async def one():\n    return 1\nasync def main():\n    return await one()\nawait main()"
    assert unawaited_coroutines(code) == []
    assert unawaited_coroutines("x = 1\nx") == []
    assert unawaited_coroutines("async def (") == []


@pytest.mark.anyio
async def test_run_code_hints_at_an_uncalled_main(mock_api, code_server):
    """A program that defines main() and never awaits it returns None with no
    calls; the result says why instead of reading as an empty answer."""
    code = """
async def main():
    return await check.get_company(company_id="com_1")
"""
    is_error, payload = await _run(code_server, code)
    assert not is_error, payload
    assert payload["result"] is None
    assert "await main()" in payload["hint"]


@pytest.mark.anyio
async def test_run_code_result_has_no_hint_when_it_ran(mock_api, code_server):
    is_error, payload = await _run(code_server, "None")
    assert not is_error, payload
    assert "hint" not in payload


@pytest.mark.anyio
async def test_run_code_last_expression_needs_no_json(mock_api, code_server):
    """Dates and other objects in the last expression are serialized by the server."""
    is_error, payload = await _run(
        code_server,
        "from datetime import date\n{'day': date(2026, 1, 5), 'n': {1, 2}}",
    )
    assert not is_error
    assert payload["result"]["day"] == "2026-01-05"


@pytest.mark.anyio
async def test_run_code_api_error_is_catchable(mock_api, code_server):
    """`except RuntimeError` and json.loads(str(e)) keep working: that is what
    every program written before check.APIError existed does."""
    mock_api.get("/companies/com_missing").mock(
        return_value=httpx.Response(404, json={"error": "Not found"})
    )
    code = """
import json
import check
try:
    await check.get_company(company_id="com_missing")
    outcome = "found"
except RuntimeError as e:
    outcome = json.loads(str(e))["status_code"]
outcome
"""
    is_error, payload = await _run(code_server, code)
    assert not is_error, payload
    assert payload["result"] == 404
    assert payload["calls"][0]["status"] == "error"
    assert payload["calls"][0]["error"]["status_code"] == 404


NOT_FOUND = httpx.Response(
    404, json={"error": {"type": "not_found", "message": "No such company."}}
)


@pytest.mark.anyio
async def test_run_code_api_error_carries_status_code_and_type(mock_api, code_server):
    """A program branches on a 404 by attribute instead of parsing str(e),
    which stays the JSON text for programs that still do."""
    mock_api.get("/companies/com_missing").mock(return_value=NOT_FOUND)
    code = """
try:
    await check.get_company(company_id="com_missing")
except check.APIError as e:
    outcome = {
        "status_code": e.status_code,
        "type": e.type,
        "message": e.detail["error"]["message"],
        "payload_status": e.payload["status_code"],
        "text_status": json.loads(str(e))["status_code"],
        "is_runtime_error": isinstance(e, RuntimeError),
    }
outcome
"""
    is_error, payload = await _run(code_server, code)
    assert not is_error, payload
    assert payload["result"] == {
        "status_code": 404,
        "type": "not_found",
        "message": "No such company.",
        "payload_status": 404,
        "text_status": 404,
        "is_runtime_error": True,
    }
    assert payload["calls"][0]["error"]["status_code"] == 404


@pytest.mark.anyio
async def test_run_code_gather_with_return_exceptions_keeps_the_batch(
    mock_api, code_server
):
    """One 404 in a gather used to end the program and discard every other
    call's result. With return_exceptions=True the failure arrives as a
    check.APIError the program can tell apart from the records it fetched."""
    for cid in ("com_1", "com_2"):
        mock_api.get(f"/companies/{cid}").mock(
            return_value=httpx.Response(200, json={"id": cid})
        )
    mock_api.get("/companies/com_missing").mock(return_value=NOT_FOUND)
    code = """
results = await asyncio.gather(
    check.get_company(company_id="com_1"),
    check.get_company(company_id="com_missing"),
    check.get_company(company_id="com_2"),
    return_exceptions=True,
)
[
    {"status_code": r.status_code, "type": r.type, "api": isinstance(r, check.APIError)}
    if isinstance(r, Exception)
    else r["id"]
    for r in results
]
"""
    is_error, payload = await _run(code_server, code)
    assert not is_error, payload
    assert payload["result"] == [
        "com_1",
        {"status_code": 404, "type": "not_found", "api": True},
        "com_2",
    ]
    assert {c["arguments"]["company_id"]: c["status"] for c in payload["calls"]} == {
        "com_1": "ok",
        "com_missing": "error",
        "com_2": "ok",
    }


def test_api_error_notes():
    from mcp_server_check.code_mode import API_ERROR_NOTE, api_error_notes

    died = (
        "Traceback (most recent call last):\n"
        '  File "<program>", line 2, in <module>\n'
        'check.APIError: {"error": true, "status_code": 404}\n'
    )
    assert api_error_notes([died]) == [API_ERROR_NOTE]
    assert "return_exceptions=True" in API_ERROR_NOTE
    assert api_error_notes(["KeyError: 'x'"]) == []
    # A program that caught the call's error and died of something else.
    assert api_error_notes(['RuntimeError: {"status_code": 404}']) == []


THROTTLED = httpx.Response(
    429,
    json={
        "error": {
            "type": "throttled",
            "message": "Request was throttled. Expected available in 0 second.",
        }
    },
)


@pytest.mark.anyio
async def test_run_code_retries_throttled_calls(mock_api, code_server):
    mock_api.get("/companies/com_1").mock(
        side_effect=[THROTTLED, THROTTLED, httpx.Response(200, json={"id": "com_1"})]
    )
    is_error, payload = await _run(
        code_server, '(await check.get_company(company_id="com_1"))["id"]'
    )
    assert not is_error, payload
    assert payload["result"] == "com_1"
    assert payload["calls"] == [
        {
            "tool": "get_company",
            "arguments": {"company_id": "com_1"},
            "status": "ok",
            "duration_ms": payload["calls"][0]["duration_ms"],
            "retries": 2,
        }
    ]
    assert mock_api.calls.call_count == 3


@pytest.mark.anyio
async def test_run_code_pauses_every_call_when_one_is_throttled(mock_api, monkeypatch):
    monkeypatch.setenv("CHECK_API_KEY", "test-key")
    monkeypatch.setenv("CHECK_CODE_CONCURRENCY", "1")
    monkeypatch.setenv("CHECK_CODE_MODE", "1")
    arrivals: dict[str, list[float]] = {"com_1": [], "com_2": []}
    throttled_once = httpx.Response(
        429,
        json={"error": {"message": "Throttled. Expected available in 1 second."}},
    )

    def company(request):
        cid = request.url.path.rsplit("/", 1)[1]
        arrivals[cid].append(time.monotonic())
        if cid == "com_1" and len(arrivals[cid]) == 1:
            return throttled_once
        return httpx.Response(200, json={"id": cid})

    mock_api.get(url__regex=r"/companies/com_\d").mock(side_effect=company)
    server = CheckMCP("Test Code", lifespan=lifespan)
    setup_tools(server)
    code = """
import asyncio
rs = await asyncio.gather(
    check.get_company(company_id="com_1"), check.get_company(company_id="com_2")
)
[r["id"] for r in rs]
"""
    is_error, payload = await _run(server, code)
    assert not is_error, payload
    assert payload["result"] == ["com_1", "com_2"]
    # com_2 had not been sent when com_1 was throttled, so it waited out the
    # second the API asked for instead of being sent into the same limit.
    assert arrivals["com_2"][0] - arrivals["com_1"][0] >= 0.9
    assert [c.get("retries", 0) for c in payload["calls"]] == [1, 0]


@pytest.mark.anyio
async def test_run_code_retries_a_read_whose_connection_dropped(mock_api, code_server):
    mock_api.get("/companies/com_1").mock(
        side_effect=[httpx.ReadError(""), httpx.Response(200, json={"id": "com_1"})]
    )
    is_error, payload = await _run(
        code_server, '(await check.get_company(company_id="com_1"))["id"]'
    )
    assert not is_error, payload
    assert payload["result"] == "com_1"
    assert payload["calls"][0]["retries"] == 1
    assert mock_api.calls.call_count == 2


@pytest.mark.anyio
async def test_run_code_reports_a_write_whose_connection_dropped(mock_api, code_server):
    mock_api.post("/workplaces").mock(side_effect=httpx.ReadError(""))
    code = """
await check.create_workplace(
    company="com_1", name="HQ", address={"line1": "1 Main St", "city": "SF", "state": "CA", "postal_code": "94105"}
)
"""
    is_error, payload = await _run(code_server, code, writes=["create_workplace"])
    assert is_error
    assert payload["kind"] == "runtime_error"
    assert payload["calls"][0]["status"] == "error"
    assert "retries" not in payload["calls"][0]
    assert payload["calls"][0]["error"] == {
        "error": True,
        "transport_error": "ReadError",
        "detail": "ReadError",
    }
    assert mock_api.calls.call_count == 1


@pytest.mark.anyio
async def test_run_code_cancels_calls_in_flight_when_the_program_fails(
    mock_api, code_server
):
    completed: list[str] = []

    async def slow(request):
        await asyncio.sleep(1.5)
        completed.append(request.url.path)
        return httpx.Response(200, json={"id": "wrk_1"})

    mock_api.get("/workplaces/wrk_1").mock(side_effect=slow)
    mock_api.get("/companies/com_missing").mock(
        return_value=httpx.Response(404, json={"error": "nope"})
    )
    code = """
import asyncio
async def boom():
    await asyncio.sleep(0.1)
    return await check.get_company(company_id="com_missing")
await asyncio.gather(check.get_workplace(workplace_id="wrk_1"), boom())
"""
    is_error, payload = await _run(code_server, code)
    assert is_error
    assert payload["kind"] == "runtime_error"
    assert [(c["tool"], c["status"]) for c in payload["calls"]] == [
        ("get_workplace", "pending"),
        ("get_company", "error"),
    ]
    assert "pending" in payload["detail"]
    await asyncio.sleep(2)
    assert completed == []


@pytest.mark.anyio
async def test_run_code_gives_up_after_max_retries(mock_api, monkeypatch):
    monkeypatch.setenv("CHECK_API_KEY", "test-key")
    monkeypatch.setenv("CHECK_CODE_MAX_RETRIES", "1")
    monkeypatch.setenv("CHECK_CODE_MODE", "1")
    mock_api.get("/companies/com_1").mock(return_value=THROTTLED)
    server = CheckMCP("Test Code", lifespan=lifespan)
    setup_tools(server)
    is_error, payload = await _run(
        server, 'await check.get_company(company_id="com_1")'
    )
    assert is_error
    assert payload["kind"] == "runtime_error"
    assert payload["calls"][0]["retries"] == 1
    assert payload["calls"][0]["error"]["status_code"] == 429
    assert mock_api.calls.call_count == 2


# The per-user limit spent: the API asks for a wait far past any budget.
EXHAUSTED = httpx.Response(
    429,
    json={
        "error": {
            "type": "throttled",
            "message": "Request was throttled. Expected available in 1440 seconds.",
        }
    },
)


def test_program_deadline_leaves_a_margin():
    from mcp_server_check.code_mode import program_deadline

    assert program_deadline(100.0, 25.0) == 123.0
    # A short budget keeps most of itself.
    assert program_deadline(100.0, 5.0) == pytest.approx(104.5)


@pytest.mark.anyio
async def test_run_code_still_waits_out_a_short_retry_after(mock_api, code_server):
    """A wait that fits in the budget is retried, here named only by the
    Retry-After header."""
    mock_api.get("/companies/com_1").mock(
        side_effect=[
            httpx.Response(429, headers={"Retry-After": "0"}, json={"error": {}}),
            httpx.Response(200, json={"id": "com_1"}),
        ]
    )
    is_error, payload = await _run(
        code_server, '(await check.get_company(company_id="com_1"))["id"]'
    )
    assert not is_error, payload
    assert payload["result"] == "com_1"
    assert payload["calls"][0]["retries"] == 1


@pytest.mark.anyio
async def test_run_code_fails_fast_when_the_rate_limit_outlasts_the_budget(
    mock_api, code_server
):
    from mcp_server_check.code_mode import RATE_LIMITED_HINT

    mock_api.get("/companies/com_1").mock(return_value=EXHAUSTED)
    started = time.monotonic()
    is_error, payload = await _run(
        code_server, 'await check.get_company(company_id="com_1")'
    )
    assert time.monotonic() - started < 5
    assert is_error
    # Not a runtime_error or a timeout: the logs and the agent can tell.
    assert payload["kind"] == "rate_limited"
    assert payload["hint"] == RATE_LIMITED_HINT
    call = payload["calls"][0]
    assert call["status"] == "error"
    assert "retries" not in call
    error = call["error"]
    assert error["status_code"] == 429
    assert error["kind"] == "rate_limited"
    assert 1430 <= error["retry_after_secs"] <= 1440
    assert "rate limit is exhausted for this user" in error["detail"]
    assert "(24 minutes)" in error["detail"]
    assert "20-second time budget" in error["detail"]
    assert "Do not start new programs that make the same calls" in error["detail"]
    # Sent once, not retried into the limit.
    assert mock_api.calls.call_count == 1


@pytest.mark.anyio
async def test_run_code_program_can_catch_the_rate_limit_and_keep_results(
    mock_api, code_server
):
    """Once the limit is spent, later calls fail at once without being sent,
    and a program that catches check.APIError keeps what it already has."""
    mock_api.get("/companies/com_1").mock(
        return_value=httpx.Response(200, json={"id": "com_1"})
    )
    mock_api.get("/companies/com_2").mock(
        return_value=httpx.Response(
            429,
            headers={"Retry-After": "1440"},
            json={"error": {"message": "Request was throttled."}},
        )
    )
    com_3 = mock_api.get("/companies/com_3").mock(
        return_value=httpx.Response(200, json={"id": "com_3"})
    )
    code = """
out = {}
for cid in ["com_1", "com_2", "com_3"]:
    try:
        out[cid] = (await check.get_company(company_id=cid))["id"]
    except check.APIError as e:
        out[cid] = [e.status_code, e.payload["kind"], "minutes" in e.detail]
out
"""
    is_error, payload = await _run(code_server, code)
    assert not is_error, payload
    assert payload["result"] == {
        "com_1": "com_1",
        "com_2": [429, "rate_limited", True],
        "com_3": [429, "rate_limited", True],
    }
    assert not com_3.called
    assert [c["status"] for c in payload["calls"]] == ["ok", "error", "error"]


@pytest.mark.anyio
async def test_run_code_calls_waiting_on_the_window_fail_fast_too(
    mock_api, monkeypatch
):
    """A call sleeping out a short throttle wakes and fails as soon as another
    call finds the limit exhausted, instead of sleeping on."""
    monkeypatch.setenv("CHECK_API_KEY", "test-key")
    monkeypatch.setenv("CHECK_CODE_MODE", "1")
    monkeypatch.setenv("CHECK_CODE_TIMEOUT_SECS", "20")

    # Both calls are sent before either answers: com_1 is throttled briefly
    # first, and com_2 then finds the limit spent while com_1 sleeps.
    async def throttled_briefly(request):
        await asyncio.sleep(0.2)
        return httpx.Response(
            429, json={"error": {"message": "Expected available in 5 seconds."}}
        )

    async def exhausted_later(request):
        await asyncio.sleep(0.6)
        return EXHAUSTED

    mock_api.get("/companies/com_1").mock(side_effect=throttled_briefly)
    mock_api.get("/companies/com_2").mock(side_effect=exhausted_later)
    server = CheckMCP("Test Code", lifespan=lifespan)
    setup_tools(server)
    code = """
import asyncio
rs = await asyncio.gather(
    check.get_company(company_id="com_1"),
    check.get_company(company_id="com_2"),
    return_exceptions=True,
)
[[type(r).__name__, r.status_code, r.payload["kind"]] for r in rs]
"""
    started = time.monotonic()
    is_error, payload = await _run(server, code)
    assert not is_error, payload
    # com_1 would otherwise have slept its 5 seconds before failing.
    assert time.monotonic() - started < 3
    assert payload["result"] == [
        ["APIError", 429, "rate_limited"],
        ["APIError", 429, "rate_limited"],
    ]
    assert [c.get("retries", 0) for c in payload["calls"]] == [1, 0]
    assert mock_api.calls.call_count == 2


@pytest.mark.anyio
async def test_run_code_caught_rate_limit_then_other_error_is_runtime_error(
    mock_api, code_server
):
    mock_api.get("/companies/com_1").mock(return_value=EXHAUSTED)
    code = """
try:
    await check.get_company(company_id="com_1")
except check.APIError:
    pass
{}["missing"]
"""
    is_error, payload = await _run(code_server, code)
    assert is_error
    assert payload["kind"] == "runtime_error"
    assert "KeyError" in payload["detail"]


@pytest.mark.anyio
async def test_run_code_forged_rate_limit_error_is_runtime_error(mock_api, code_server):
    """Only a program whose calls hit the limit is reported as rate_limited."""
    code = 'raise check.APIError({"status_code": 429, "kind": "rate_limited"})'
    is_error, payload = await _run(code_server, code)
    assert is_error
    assert payload["kind"] == "runtime_error"


@pytest.mark.anyio
async def test_run_code_uncaught_error_reports_trace(mock_api, code_server):
    """An uncaught failed call is a runtime_error whose traceback names
    check.APIError, followed by how to keep the next program going."""
    mock_api.get("/companies/com_missing").mock(return_value=NOT_FOUND)
    is_error, payload = await _run(
        code_server,
        'import check\nprint("before")\nawait check.get_company(company_id="com_missing")',
    )
    assert is_error
    assert payload["kind"] == "runtime_error"
    assert 'check.APIError: {"error": true, "status_code": 404' in payload["detail"]
    assert "try/except check.APIError" in payload["detail"]
    assert "asyncio.gather(..., return_exceptions=True)" in payload["detail"]
    assert payload["logs"] == "before\n"
    assert payload["calls"][0]["tool"] == "get_company"
    assert payload["calls"][0]["error"]["status_code"] == 404


@pytest.mark.anyio
async def test_run_code_write_must_be_declared(mock_api, code_server):
    mock_api.post("/workplaces").mock(
        return_value=httpx.Response(201, json={"id": "wrk_1", "name": "HQ"})
    )
    code = """
import check
await check.create_workplace(
    company="com_1", name="HQ", address={"line1": "1 Main St", "city": "SF", "state": "CA", "postal_code": "94105"}
)
"""
    is_error, payload = await _run(code_server, code)
    assert is_error
    assert payload["kind"] == "runtime_error"
    assert "create_workplace: a write tool" in payload["detail"]
    assert mock_api.calls.call_count == 0

    is_error, payload = await _run(code_server, code, writes=["create_workplace"])
    assert not is_error, payload
    assert payload["result"] == {"id": "wrk_1", "name": "HQ"}
    assert mock_api.calls.call_count == 1


@pytest.mark.anyio
async def test_run_code_read_only_blocks_declared_write(code_server):
    code_server._static_filter = ToolFilter(read_only=True, code_mode=True)
    is_error, payload = await _run(
        code_server, "import check\n1", writes=["create_workplace"]
    )
    assert is_error
    assert "not available" in payload["detail"]


@pytest.mark.anyio
async def test_run_code_rejects_unknown_write(code_server):
    is_error, payload = await _run(code_server, "1", writes=["launch_rocket"])
    assert is_error
    assert "launch_rocket" in payload["detail"]


@pytest.mark.anyio
async def test_run_code_times_out(monkeypatch):
    monkeypatch.setenv("CHECK_API_KEY", "test-key")
    monkeypatch.setenv("CHECK_CODE_TIMEOUT_SECS", "1")
    monkeypatch.setenv("CHECK_CODE_MODE", "1")
    server = CheckMCP("Test Code", lifespan=lifespan)
    setup_tools(server)
    is_error, payload = await _run(server, "import asyncio\nawait asyncio.sleep(30)")
    assert is_error
    assert payload["kind"] == "timeout"


@pytest.mark.anyio
async def test_run_code_enforces_call_budget(mock_api, monkeypatch):
    monkeypatch.setenv("CHECK_API_KEY", "test-key")
    monkeypatch.setenv("CHECK_CODE_MAX_CALLS", "2")
    mock_api.get("/companies/com_1").mock(
        return_value=httpx.Response(200, json={"id": "com_1"})
    )
    monkeypatch.setenv("CHECK_CODE_MODE", "1")
    server = CheckMCP("Test Code", lifespan=lifespan)
    setup_tools(server)
    code = """
import check
for _ in range(3):
    await check.get_company(company_id="com_1")
"""
    is_error, payload = await _run(server, code)
    assert is_error
    assert payload["kind"] == "call_budget_exceeded"
    assert payload["exception"] == "RuntimeError"
    assert "budget" in payload["detail"]
    assert "Split the work" in payload["hint"]
    assert mock_api.calls.call_count == 2


@pytest.mark.anyio
async def test_run_code_caught_call_budget_then_other_failure_is_runtime_error(
    mock_api, monkeypatch
):
    """A program that survives the budget error and dies of something else
    is reported as what killed it."""
    monkeypatch.setenv("CHECK_API_KEY", "test-key")
    monkeypatch.setenv("CHECK_CODE_MAX_CALLS", "1")
    mock_api.get("/companies/com_1").mock(
        return_value=httpx.Response(200, json={"id": "com_1"})
    )
    monkeypatch.setenv("CHECK_CODE_MODE", "1")
    server = CheckMCP("Test Code", lifespan=lifespan)
    setup_tools(server)
    code = """
for _ in range(2):
    try:
        await check.get_company(company_id="com_1")
    except RuntimeError:
        pass
{}["missing"]
"""
    is_error, payload = await _run(server, code)
    assert is_error
    assert payload["kind"] == "runtime_error"
    assert payload["exception"] == "KeyError"


@pytest.mark.anyio
async def test_run_code_timeout_marks_unfinished_calls_pending(mock_api, monkeypatch):
    monkeypatch.setenv("CHECK_API_KEY", "test-key")
    monkeypatch.setenv("CHECK_CODE_TIMEOUT_SECS", "1")
    monkeypatch.setenv("CHECK_CODE_MODE", "1")

    async def slow(request):
        await asyncio.sleep(3)
        return httpx.Response(201, json={"id": "wrk_1"})

    mock_api.post("/workplaces").mock(side_effect=slow)
    server = CheckMCP("Test Code", lifespan=lifespan)
    setup_tools(server)
    code = """
await check.create_workplace(
    company="com_1", name="HQ", address={"line1": "1 Main St", "city": "SF", "state": "CA", "postal_code": "94105"}
)
"""
    is_error, payload = await _run(server, code, writes=["create_workplace"])
    assert is_error
    assert payload["kind"] == "timeout"
    assert payload["calls"][0]["status"] == "pending"
    assert "pending write" in payload["detail"]


@pytest.mark.anyio
async def test_run_code_failure_log_leaves_out_program_data(
    mock_api, code_server, caplog
):
    mock_api.get("/companies/com_1").mock(
        return_value=httpx.Response(
            400,
            json={"error": {"type": "validation_error", "message": "bad Jane Doe"}},
        )
    )
    code = """
print("SSN 123-45-6789")
await check.get_company(company_id="com_1")
"""
    with caplog.at_level(logging.WARNING, logger="mcp_server_check.middleware"):
        is_error, payload = await _run(code_server, code)
    assert is_error
    assert "123-45-6789" in payload["logs"]
    [record] = caplog.records
    for secret in ("123-45-6789", "com_1", "Jane Doe", "Traceback"):
        assert secret not in record.getMessage()
        assert secret not in json.dumps(record.error)
    assert record.error == {
        "kind": "runtime_error",
        "exception": "APIError",
        "calls": [
            {
                "tool": "get_company",
                "status": "error",
                "status_code": 400,
                "error_type": "validation_error",
            }
        ],
    }


# --- failure kinds in the run_code failure log ---

# Program data that must never reach the log, whatever the failure.
_PII = ("Jane Doe", "123-45-6789")


async def _logged_failure(
    caplog, server: CheckMCP, code: str, writes: list[str] | None = None
) -> tuple[dict, dict]:
    """Run a failing program; return its payload and the one logged shape."""
    with caplog.at_level(logging.WARNING, logger="mcp_server_check.middleware"):
        is_error, payload = await _run(server, code, writes)
    assert is_error
    [record] = [r for r in caplog.records if r.name == "mcp_server_check.middleware"]
    for secret in _PII:
        assert secret not in record.getMessage()
        assert secret not in json.dumps(record.error)
    for field in ("detail", "logs", "hint", "arguments", "result"):
        assert field not in record.error
    for call in record.error["calls"]:
        assert set(call) == {"tool", "status", "status_code", "error_type"}
    return payload, record.error


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("code", "exception"),
    [
        ('{"name": "Jane Doe"}["ssn"]', "KeyError"),
        ("print('Jane Doe')\nundefined_123_45_6789", "NameError"),
        ("len(5, 'Jane Doe')", "TypeError"),
        ("1 / 0  # Jane Doe", "ZeroDivisionError"),
        # A class the program names could say anything, so its name is not logged.
        (
            "class Jane_Doe_123_45_6789(Exception): pass\n"
            "raise Jane_Doe_123_45_6789('Jane Doe')",
            "other",
        ),
    ],
)
async def test_run_code_runtime_error_logs_exception_class_only(
    code_server, caplog, code, exception
):
    payload, logged = await _logged_failure(caplog, code_server, code)
    assert payload["kind"] == "runtime_error"
    assert payload["exception"] == exception
    assert logged == {"kind": "runtime_error", "exception": exception, "calls": []}


@pytest.mark.anyio
async def test_run_code_syntax_error_logs_its_class(code_server, caplog):
    payload, logged = await _logged_failure(caplog, code_server, "x = ('Jane Doe'")
    assert payload["kind"] == "syntax_error"
    assert logged == {"kind": "syntax_error", "exception": "SyntaxError", "calls": []}


@pytest.mark.anyio
async def test_run_code_too_large_result_logs_size_and_limit(
    mock_api, monkeypatch, caplog
):
    """A result over the budget is raised by ResultBudgetMiddleware, inside
    the log middleware, with no program failure behind it."""
    monkeypatch.setenv("CHECK_API_KEY", "test-key")
    monkeypatch.setenv("CHECK_CODE_MODE", "1")
    monkeypatch.setenv("CHECK_MAX_RESULT_CHARS", "2000")
    mock_api.get("/companies").mock(return_value=httpx.Response(200, json=COMPANIES))
    server = CheckMCP("Test Code", lifespan=lifespan)
    setup_tools(server)
    code = "await check.list_companies()\n['Jane Doe 123-45-6789'] * 200"

    payload, logged = await _logged_failure(caplog, server, code)

    assert payload["kind"] == "response_too_large"
    assert logged == {
        "kind": "response_too_large",
        "size": payload["size"],
        "limit": 2000,
        "unit": "character",
        "calls": [],
    }
    assert payload["size"] > 2000


@pytest.mark.anyio
async def test_run_code_unknown_write_logs_invalid_writes(code_server, caplog):
    payload, logged = await _logged_failure(
        caplog, code_server, "1", writes=["create_jane_doe"]
    )
    assert payload["kind"] == "invalid_writes"
    assert logged == {"kind": "invalid_writes", "calls": []}


@pytest.mark.anyio
async def test_run_code_hidden_write_logs_tool_unavailable(monkeypatch, caplog):
    monkeypatch.setenv("CHECK_API_KEY", "test-key")
    monkeypatch.setenv("CHECK_READ_ONLY", "1")
    monkeypatch.setenv("CHECK_CODE_MODE", "1")
    server = CheckMCP("Test Code", lifespan=lifespan)
    setup_tools(server)
    payload, logged = await _logged_failure(
        caplog, server, "1", writes=["create_workplace"]
    )
    assert payload["kind"] == "tool_unavailable"
    assert logged == {"kind": "tool_unavailable", "calls": []}


@pytest.mark.anyio
async def test_run_code_without_the_code_extra_logs_code_mode_unavailable(
    code_server, caplog, monkeypatch
):
    import mcp_server_check

    # A None entry makes the import fail, as it does without the extra.
    monkeypatch.delattr(mcp_server_check, "microvm_host")
    monkeypatch.setitem(sys.modules, "mcp_server_check.microvm_host", None)
    payload, logged = await _logged_failure(caplog, code_server, "1")
    assert payload["kind"] == "code_mode_unavailable"
    assert logged == {"kind": "code_mode_unavailable", "calls": []}


@pytest.mark.anyio
async def test_run_code_call_budget_logs_call_budget_exceeded(
    mock_api, monkeypatch, caplog
):
    monkeypatch.setenv("CHECK_API_KEY", "test-key")
    monkeypatch.setenv("CHECK_CODE_MODE", "1")
    monkeypatch.setenv("CHECK_CODE_MAX_CALLS", "1")
    mock_api.get("/companies/com_1").mock(
        return_value=httpx.Response(200, json={"id": "com_1"})
    )
    server = CheckMCP("Test Code", lifespan=lifespan)
    setup_tools(server)
    code = (
        "print('Jane Doe')\n"
        "for _ in range(2):\n"
        "    await check.get_company(company_id='com_1')"
    )
    payload, logged = await _logged_failure(caplog, server, code)
    assert payload["kind"] == "call_budget_exceeded"
    assert logged == {
        "kind": "call_budget_exceeded",
        "exception": "RuntimeError",
        "calls": [
            {
                "tool": "get_company",
                "status": "ok",
                "status_code": None,
                "error_type": None,
            }
        ],
    }


@pytest.mark.anyio
async def test_run_code_failed_call_logs_api_error_type(mock_api, code_server, caplog):
    mock_api.get("/employees/emp_1").mock(
        return_value=httpx.Response(
            404,
            json={"error": {"type": "not_found", "message": "No Jane Doe here"}},
        )
    )
    payload, logged = await _logged_failure(
        caplog, code_server, "await check.get_employee(employee_id='emp_1')"
    )
    assert logged == {
        "kind": "runtime_error",
        "exception": "APIError",
        "calls": [
            {
                "tool": "get_employee",
                "status": "error",
                "status_code": 404,
                "error_type": "not_found",
            }
        ],
    }


def test_program_exception_name():
    from mcp_server_check.code_mode import program_exception_name

    assert program_exception_name("KeyError") == "KeyError"
    assert program_exception_name("APIError") == "APIError"
    assert program_exception_name("SystemExit") == "SystemExit"
    assert program_exception_name("Jane Doe") == "other"
    # A built-in that is not an exception class is a name the program chose.
    assert program_exception_name("print") == "other"
    assert program_exception_name(None) is None
    assert program_exception_name(42) is None


@pytest.mark.anyio
async def test_get_stubs_header_and_stubs_say_how_composites_nest(code_server):
    """A program iterated get_company_overview's "employees" page as a list
    and died on "'str' object has no attribute 'get'"; the next one printed
    keys; the snapshot's fields were read at the top level. The header names
    the nesting rule and each composite's stub carries its Returns block."""
    async with Client(code_server) as client:
        stubs = (
            (
                await client.call_tool(
                    "get_stubs", {"toolset": "workflows", "full": True}
                )
            )
            .content[0]
            .text
        )
    assert 'overview["employees"]["results"], never overview["employees"]' in stubs
    assert "'str'\nobject has no attribute 'get'" in stubs
    assert "Returns:" in stubs
    assert 'Read overview["employees"]["results"]' in stubs
    assert 'under snapshot["employee"], not at the top' in stubs
