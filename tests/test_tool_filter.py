"""Unit tests for ToolFilter."""

from __future__ import annotations

import logging
import os
from dataclasses import replace
from unittest import mock

import pytest
from mcp_server_check.tool_filter import (
    PREVIEW_TOOLSETS,
    RETIRED_PREVIEW_TOOLSETS,
    TOOLSETS,
    ToolFilter,
    is_destructive_tool,
    is_money_movement_tool,
    is_write_tool,
)


@pytest.fixture
def corrections_in_preview():
    """Treat corrections as a preview toolset again, to exercise the opt-in.

    Nothing is in preview right now, so the tests of the mechanism borrow a
    real toolset for it.
    """
    with mock.patch(
        "mcp_server_check.tool_filter.PREVIEW_TOOLSETS", frozenset({"corrections"})
    ):
        yield


# --- is_write_tool ---


class TestIsWriteTool:
    @pytest.mark.parametrize(
        "name",
        [
            "create_company",
            "update_employee",
            "delete_payroll",
            "bulk_update_payroll_items",
            "bulk_delete_payroll_items",
            "approve_payroll",
            "reopen_payroll",
            "onboard_company",
            "submit_employee_form",
            "sign_and_submit_employee_form",
            "authorize_integration_partner",
            "simulate_start_processing",
            "retry_payment",
            "refund_payment",
            "cancel_payment",
            "start_implementation",
            "cancel_implementation",
            "request_embedded_setup",
            "ping_webhook_config",
            "refresh_accounting_accounts",
            "toggle_accounting_mappings",
            "sync_accounting",
            "upload_company_provided_document_file",
            "add_filing_blockers",
            "remove_filing_blockers",
            "void_payroll",
            "add_payroll_to_correction",
            "add_external_payroll",
            "preview_correction",
            "start_external_payroll_preview",
            "approve_correction",
            "reopen_correction",
            "delete_correction",
            "request_tax_package",
            "request_embedded_setup",
        ],
    )
    def test_write_tools_detected(self, name):
        assert is_write_tool(name), f"{name} should be a write tool"

    @pytest.mark.parametrize(
        "name",
        [
            "list_companies",
            "get_company",
            "get_employee",
            "list_payrolls",
            "preview_payroll",
            "list_corrections",
            "get_correction",
            "download_company_tax_document",
            "validate_address",
            "list_webhook_configs",
            "get_enrollment_profile",
        ],
    )
    def test_read_tools_not_detected(self, name):
        assert not is_write_tool(name), f"{name} should NOT be a write tool"

    def test_classification_matches_registration(self):
        """A tool each module registers only when writes are allowed must be
        classified as a write, and the reverse: otherwise read-only sessions
        show it and its readOnlyHint is wrong (request_tax_package did)."""
        from mcp_server_check.tools import _TOOLSETS

        def registered(module, read_only):
            names = []

            class _Collector:
                _annotated_tool_supports_kwargs = True

                @staticmethod
                def add_tool(fn, **kwargs):
                    names.append(kwargs.get("name") or fn.__name__)

            module.register(_Collector(), read_only=read_only)
            return set(names)

        misclassified = []
        for module in _TOOLSETS.values():
            every, reads = registered(module, False), registered(module, True)
            misclassified += [n for n in every - reads if not is_write_tool(n)]
            misclassified += [n for n in reads if is_write_tool(n)]
        assert not misclassified


# --- ToolFilter.from_env ---


class TestFromEnv:
    def test_defaults(self):
        with mock.patch.dict(os.environ, {}, clear=True):
            tf = ToolFilter.from_env()
        assert tf.toolsets is None
        assert tf.tools is None
        assert tf.exclude_tools == frozenset()
        assert tf.read_only is False

    def test_toolsets(self):
        with mock.patch.dict(os.environ, {"CHECK_TOOLSETS": "companies, employees"}):
            tf = ToolFilter.from_env()
        assert tf.toolsets == frozenset({"companies", "employees"})

    def test_tools(self):
        with mock.patch.dict(os.environ, {"CHECK_TOOLS": "list_companies,get_company"}):
            tf = ToolFilter.from_env()
        assert tf.tools == frozenset({"list_companies", "get_company"})

    def test_exclude_tools(self):
        with mock.patch.dict(
            os.environ, {"CHECK_EXCLUDE_TOOLS": "create_company,delete_company"}
        ):
            tf = ToolFilter.from_env()
        assert tf.exclude_tools == frozenset({"create_company", "delete_company"})

    def test_read_only_true(self):
        for val in ("1", "true", "yes", "True", "YES"):
            with mock.patch.dict(os.environ, {"CHECK_READ_ONLY": val}):
                tf = ToolFilter.from_env()
            assert tf.read_only is True, f"CHECK_READ_ONLY={val} should be True"

    def test_read_only_false(self):
        for val in ("0", "false", "no", ""):
            with mock.patch.dict(os.environ, {"CHECK_READ_ONLY": val}):
                tf = ToolFilter.from_env()
            assert tf.read_only is False, f"CHECK_READ_ONLY={val} should be False"

    def test_empty_values_yield_none(self):
        with mock.patch.dict(os.environ, {"CHECK_TOOLSETS": "", "CHECK_TOOLS": ""}):
            tf = ToolFilter.from_env()
        assert tf.toolsets is None
        assert tf.tools is None

    @pytest.mark.usefixtures("corrections_in_preview")
    def test_preview_toolsets(self):
        with mock.patch.dict(os.environ, {"CHECK_PREVIEW_TOOLSETS": "corrections"}):
            tf = ToolFilter.from_env()
        assert tf.preview_toolsets == frozenset({"corrections"})

    def test_preview_toolsets_default_empty(self):
        with mock.patch.dict(os.environ, {}, clear=True):
            tf = ToolFilter.from_env()
        assert tf.preview_toolsets == frozenset()


# --- ToolFilter.from_headers ---


class TestFromHeaders:
    def test_all_headers(self):
        headers = {
            "x-mcp-toolsets": "companies,employees",
            "x-mcp-tools": "list_companies",
            "x-mcp-exclude-tools": "create_company",
            "x-mcp-readonly": "true",
        }
        tf = ToolFilter.from_headers(headers)
        assert tf.toolsets == frozenset({"companies", "employees"})
        assert tf.tools == frozenset({"list_companies"})
        assert tf.exclude_tools == frozenset({"create_company"})
        assert tf.read_only is True

    def test_empty_headers(self):
        tf = ToolFilter.from_headers({})
        assert tf == ToolFilter()

    def test_no_get_method(self):
        tf = ToolFilter.from_headers(42)  # type: ignore[arg-type]
        assert tf == ToolFilter()

    def test_case_insensitive_header_names(self):
        """Dict keys are already lowercase, matching HTTP header convention."""
        headers = {"x-mcp-readonly": "1"}
        tf = ToolFilter.from_headers(headers)
        assert tf.read_only is True

    @pytest.mark.usefixtures("corrections_in_preview")
    def test_preview_toolsets_header(self):
        tf = ToolFilter.from_headers({"x-mcp-preview-toolsets": "corrections"})
        assert tf.preview_toolsets == frozenset({"corrections"})


# --- ToolFilter.from_query_params ---


class TestFromQueryParams:
    def test_read_only_true(self):
        tf = ToolFilter.from_query_params({"read_only": "true"})
        assert tf.read_only is True

    def test_read_only_numeric(self):
        tf = ToolFilter.from_query_params({"read_only": "1"})
        assert tf.read_only is True

    def test_read_only_false(self):
        tf = ToolFilter.from_query_params({"read_only": "false"})
        assert tf.read_only is False

    def test_empty_query_params(self):
        tf = ToolFilter.from_query_params({})
        assert tf == ToolFilter()

    def test_no_get_method(self):
        tf = ToolFilter.from_query_params(42)  # type: ignore[arg-type]
        assert tf == ToolFilter()

    def test_unrelated_params_ignored(self):
        tf = ToolFilter.from_query_params({"foo": "bar", "baz": "1"})
        assert tf == ToolFilter()

    @pytest.mark.usefixtures("corrections_in_preview")
    def test_preview_toolsets(self):
        tf = ToolFilter.from_query_params({"preview_toolsets": "corrections"})
        assert tf.preview_toolsets == frozenset({"corrections"})

    def test_only_read_only_and_preview_toolsets_are_parsed(self):
        """Query params for other filter fields (toolsets, exclusion flags, etc.) are ignored."""
        tf = ToolFilter.from_query_params(
            {
                "read_only": "true",
                "exclude_money_movement": "true",
                "exclude_destructive": "true",
                "toolsets": "companies",
                "tools": "list_companies",
                "exclude_tools": "delete_company",
            }
        )
        assert tf.read_only is True
        assert tf.exclude_money_movement is False
        assert tf.exclude_destructive is False
        assert tf.toolsets is None
        assert tf.tools is None
        assert tf.exclude_tools == frozenset()


# --- is_tool_allowed precedence ---


class TestIsToolAllowed:
    def test_no_filter(self):
        tf = ToolFilter()
        assert tf.is_tool_allowed("create_company", "companies") is True

    def test_exclude_wins_over_everything(self):
        tf = ToolFilter(
            tools=frozenset({"create_company"}),
            exclude_tools=frozenset({"create_company"}),
        )
        assert tf.is_tool_allowed("create_company", "companies") is False

    def test_readonly_blocks_write(self):
        tf = ToolFilter(read_only=True)
        assert tf.is_tool_allowed("create_company", "companies") is False
        assert tf.is_tool_allowed("list_companies", "companies") is True

    def test_readonly_does_not_block_if_in_tools(self):
        """Read-only takes precedence over tools allowlist."""
        tf = ToolFilter(
            tools=frozenset({"create_company"}),
            read_only=True,
        )
        assert tf.is_tool_allowed("create_company", "companies") is False

    def test_tools_allowlist(self):
        tf = ToolFilter(tools=frozenset({"list_companies", "get_company"}))
        assert tf.is_tool_allowed("list_companies", "companies") is True
        assert tf.is_tool_allowed("get_company", "companies") is True
        assert tf.is_tool_allowed("create_company", "companies") is False
        assert tf.is_tool_allowed("list_employees", "employees") is False

    def test_tools_overrides_toolsets(self):
        """When tools is set, toolsets is ignored."""
        tf = ToolFilter(
            toolsets=frozenset({"employees"}),
            tools=frozenset({"list_companies"}),
        )
        assert tf.is_tool_allowed("list_companies", "companies") is True
        assert tf.is_tool_allowed("list_employees", "employees") is False

    def test_toolsets_filter(self):
        tf = ToolFilter(toolsets=frozenset({"companies"}))
        assert tf.is_tool_allowed("list_companies", "companies") is True
        assert tf.is_tool_allowed("create_company", "companies") is True
        assert tf.is_tool_allowed("list_employees", "employees") is False

    def test_exclude_with_toolsets(self):
        tf = ToolFilter(
            toolsets=frozenset({"companies"}),
            exclude_tools=frozenset({"create_company"}),
        )
        assert tf.is_tool_allowed("list_companies", "companies") is True
        assert tf.is_tool_allowed("create_company", "companies") is False

    def test_readonly_with_toolsets(self):
        tf = ToolFilter(
            toolsets=frozenset({"companies"}),
            read_only=True,
        )
        assert tf.is_tool_allowed("list_companies", "companies") is True
        assert tf.is_tool_allowed("create_company", "companies") is False
        assert tf.is_tool_allowed("list_employees", "employees") is False


# --- Preview toolsets ---


def test_nothing_is_in_preview():
    assert PREVIEW_TOOLSETS == frozenset()
    assert ToolFilter().is_tool_allowed("list_corrections", "corrections") is True
    assert ToolFilter().is_toolset_allowed("corrections") is True


@pytest.mark.usefixtures("corrections_in_preview")
class TestPreviewToolsets:
    def test_hidden_by_default(self):
        tf = ToolFilter()
        assert tf.is_tool_allowed("list_corrections", "corrections") is False
        assert tf.is_tool_allowed("list_companies", "companies") is True

    def test_visible_when_opted_in(self):
        tf = ToolFilter(preview_toolsets=frozenset({"corrections"}))
        assert tf.is_tool_allowed("list_corrections", "corrections") is True
        assert tf.is_tool_allowed("approve_correction", "corrections") is True

    def test_tools_allowlist_does_not_bypass_opt_in(self):
        tf = ToolFilter(tools=frozenset({"list_corrections"}))
        assert tf.is_tool_allowed("list_corrections", "corrections") is False

    def test_toolsets_allowlist_does_not_bypass_opt_in(self):
        tf = ToolFilter(toolsets=frozenset({"corrections"}))
        assert tf.is_tool_allowed("list_corrections", "corrections") is False

    def test_toolsets_allowlist_still_applies_when_opted_in(self):
        tf = ToolFilter(
            toolsets=frozenset({"companies"}),
            preview_toolsets=frozenset({"corrections"}),
        )
        assert tf.is_tool_allowed("list_corrections", "corrections") is False

    def test_read_only_still_applies_when_opted_in(self):
        tf = ToolFilter(read_only=True, preview_toolsets=frozenset({"corrections"}))
        assert tf.is_tool_allowed("list_corrections", "corrections") is True
        assert tf.is_tool_allowed("approve_correction", "corrections") is False
        assert tf.is_tool_allowed("preview_correction", "corrections") is False
        assert tf.is_tool_allowed("void_payroll", "corrections") is False

    def test_exclude_still_applies_when_opted_in(self):
        tf = ToolFilter(
            exclude_tools=frozenset({"approve_correction"}),
            preview_toolsets=frozenset({"corrections"}),
        )
        assert tf.is_tool_allowed("approve_correction", "corrections") is False
        assert tf.is_tool_allowed("get_correction", "corrections") is True

    def test_unknown_preview_toolsets_are_stripped(self):
        tf = ToolFilter(preview_toolsets=frozenset({"corrections", "companies"}))
        assert tf.preview_toolsets == frozenset({"corrections"})

    def test_is_toolset_allowed(self):
        assert ToolFilter().is_toolset_allowed("corrections") is False
        assert ToolFilter().is_toolset_allowed("companies") is True
        opted_in = ToolFilter(preview_toolsets=frozenset({"corrections"}))
        assert opted_in.is_toolset_allowed("corrections") is True

    def test_merge_unions_preview_toolsets(self):
        """Either the server or the request can opt in."""
        env = ToolFilter()
        header = ToolFilter(preview_toolsets=frozenset({"corrections"}))
        assert env.merge(header).preview_toolsets == frozenset({"corrections"})
        assert header.merge(env).preview_toolsets == frozenset({"corrections"})

    def test_server_toolsets_policy_keeps_preview_hidden(self):
        env = ToolFilter(toolsets=frozenset({"companies"}))
        header = ToolFilter(preview_toolsets=frozenset({"corrections"}))
        merged = env.merge(header)
        assert merged.is_tool_allowed("list_corrections", "corrections") is False


class TestRetiredPreviewToolsets:
    """Names that left preview are accepted quietly; old connector URLs send them."""

    def test_corrections_is_retired(self):
        assert "corrections" in RETIRED_PREVIEW_TOOLSETS
        assert not RETIRED_PREVIEW_TOOLSETS & PREVIEW_TOOLSETS
        assert RETIRED_PREVIEW_TOOLSETS <= TOOLSETS

    def test_retired_name_is_stripped_without_warning(self, caplog):
        with caplog.at_level(logging.DEBUG, logger="mcp_server_check.tool_filter"):
            tf = ToolFilter(preview_toolsets=frozenset({"corrections"}))
        assert tf.preview_toolsets == frozenset()
        assert not [r for r in caplog.records if r.levelno >= logging.WARNING]
        assert "corrections" in caplog.text

    def test_retired_name_leaves_its_tools_visible(self):
        tf = ToolFilter.from_query_params({"preview_toolsets": "corrections"})
        assert tf.is_toolset_allowed("corrections") is True
        assert tf.is_tool_allowed("list_corrections", "corrections") is True
        assert tf.is_tool_allowed("approve_correction", "corrections") is True

    def test_unknown_name_still_warns(self, caplog):
        with caplog.at_level(logging.WARNING, logger="mcp_server_check.tool_filter"):
            tf = ToolFilter(preview_toolsets=frozenset({"corrections", "bogus"}))
        assert tf.preview_toolsets == frozenset()
        [record] = caplog.records
        assert record.getMessage() == "Ignoring unknown preview toolset(s): bogus"


def test_exclude_destructive_for_correction_tools():
    tf = ToolFilter(exclude_destructive=True)
    assert tf.is_tool_allowed("approve_correction", "corrections") is False
    assert tf.is_tool_allowed("reopen_correction", "corrections") is False
    assert tf.is_tool_allowed("delete_correction", "corrections") is False
    assert tf.is_tool_allowed("preview_correction", "corrections") is True
    assert tf.is_tool_allowed("void_payroll", "corrections") is True


# --- Invalid toolset handling ---


class TestInvalidToolsets:
    def test_unknown_toolsets_are_stripped(self):
        tf = ToolFilter(toolsets=frozenset({"companies", "not_a_real_one"}))
        assert tf.toolsets == frozenset({"companies"})

    def test_all_unknown_yields_empty(self):
        tf = ToolFilter(toolsets=frozenset({"bogus"}))
        assert tf.toolsets == frozenset()
        # With empty toolsets, no tools should be allowed
        assert tf.is_tool_allowed("list_companies", "companies") is False


# --- TOOLSETS constant ---


# --- is_destructive_tool ---


class TestIsDestructiveTool:
    @pytest.mark.parametrize(
        "name",
        [
            "approve_payroll",
            "delete_payroll",
            "delete_company",
            "bulk_delete_payroll_items",
            "simulate_start_processing",
            "simulate_complete_funding",
            "refund_payment",
            "cancel_payment",
            "start_implementation",
            "cancel_implementation",
            "sync_accounting",
            "approve_correction",
            "reopen_correction",
            "delete_correction",
        ],
    )
    def test_destructive_detected(self, name):
        assert is_destructive_tool(name), f"{name} should be destructive"

    @pytest.mark.parametrize(
        "name",
        [
            "list_companies",
            "get_employee",
            "create_company",
            "update_employee",
            "preview_payroll",
            "onboard_company",
            "submit_employee_form",
            "reopen_payroll",
            "create_correction",
            "update_correction",
            "void_payroll",
            "add_payroll_to_correction",
            "add_external_payroll",
            "preview_correction",
        ],
    )
    def test_non_destructive(self, name):
        assert not is_destructive_tool(name), f"{name} should NOT be destructive"


# --- is_money_movement_tool ---


class TestIsMoneyMovementTool:
    @pytest.mark.parametrize(
        "name",
        [
            "approve_payroll",
            "retry_payment",
            "refund_payment",
            "cancel_payment",
            "create_bank_account",
            "update_bank_account",
            "delete_bank_account",
        ],
    )
    def test_money_movement_detected(self, name):
        assert is_money_movement_tool(name), f"{name} should be money movement"

    @pytest.mark.parametrize(
        "name",
        [
            # Reads that would match a naive *payment* substring rule
            "list_payments",
            "get_payment",
            "list_payment_attempts",
            "diagnose_payment",
            "list_bank_accounts",
            "get_bank_account",
            # Prefix lookalikes that move no money
            "retry_webhook_delivery",
            "cancel_implementation",
            "approve_external_payroll",
            # Amount-shaping tools that cannot disburse on their own
            "create_payroll",
            "create_payroll_item",
            "create_contractor_payment",
            "create_net_pay_split",
        ],
    )
    def test_not_money_movement(self, name):
        assert not is_money_movement_tool(name), f"{name} should NOT be money movement"


# --- category exclusion flags ---


class TestExcludeMoneyMovement:
    def test_disabled_by_default(self):
        tf = ToolFilter()
        assert tf.is_tool_allowed("approve_payroll", "payrolls") is True

    def test_hides_money_movement_tools(self):
        tf = ToolFilter(exclude_money_movement=True)
        assert tf.is_tool_allowed("approve_payroll", "payrolls") is False
        assert tf.is_tool_allowed("create_bank_account", "bank_accounts") is False

    def test_leaves_other_tools_visible(self):
        tf = ToolFilter(exclude_money_movement=True)
        assert tf.is_tool_allowed("list_companies", "companies") is True
        assert tf.is_tool_allowed("create_payroll", "payrolls") is True
        assert tf.is_tool_allowed("delete_payroll", "payrolls") is True

    def test_overrides_tools_allowlist(self):
        """Category exclusion is a floor: it beats an explicit allowlist."""
        tf = ToolFilter(
            tools=frozenset({"approve_payroll"}), exclude_money_movement=True
        )
        assert tf.is_tool_allowed("approve_payroll", "payrolls") is False

    def test_from_env(self):
        with mock.patch.dict(os.environ, {"CHECK_EXCLUDE_MONEY_MOVEMENT": "true"}):
            tf = ToolFilter.from_env()
        assert tf.exclude_money_movement is True

    def test_from_headers(self):
        tf = ToolFilter.from_headers({"x-mcp-exclude-money-movement": "1"})
        assert tf.exclude_money_movement is True


class TestExcludeDestructive:
    def test_disabled_by_default(self):
        tf = ToolFilter()
        assert tf.is_tool_allowed("delete_payroll", "payrolls") is True

    def test_hides_destructive_tools(self):
        tf = ToolFilter(exclude_destructive=True)
        assert tf.is_tool_allowed("delete_payroll", "payrolls") is False
        assert tf.is_tool_allowed("bulk_delete_payroll_items", "payroll_items") is False
        assert tf.is_tool_allowed("cancel_implementation", "companies") is False

    def test_leaves_other_writes_visible(self):
        tf = ToolFilter(exclude_destructive=True)
        assert tf.is_tool_allowed("create_payroll", "payrolls") is True
        assert tf.is_tool_allowed("update_employee", "employees") is True

    def test_overrides_tools_allowlist(self):
        tf = ToolFilter(tools=frozenset({"delete_payroll"}), exclude_destructive=True)
        assert tf.is_tool_allowed("delete_payroll", "payrolls") is False

    def test_from_env(self):
        with mock.patch.dict(os.environ, {"CHECK_EXCLUDE_DESTRUCTIVE": "true"}):
            tf = ToolFilter.from_env()
        assert tf.exclude_destructive is True

    def test_from_headers(self):
        tf = ToolFilter.from_headers({"x-mcp-exclude-destructive": "1"})
        assert tf.exclude_destructive is True


class TestDirectorySafeProfile:
    """Both flags together — the Anthropic directory deployment profile."""

    def test_money_and_destructive_tools_hidden(self):
        tf = ToolFilter(exclude_money_movement=True, exclude_destructive=True)
        for name, toolset in [
            ("approve_payroll", "payrolls"),
            ("cancel_payment", "payments"),
            ("refund_payment", "payments"),
            ("retry_payment", "payments"),
            ("reverse_payment", "payments"),
            ("create_bank_account", "bank_accounts"),
            ("update_bank_account", "bank_accounts"),
            ("delete_bank_account", "bank_accounts"),
            ("delete_payroll", "payrolls"),
            ("bulk_delete_payroll_items", "payroll_items"),
        ]:
            assert tf.is_tool_allowed(name, toolset) is False, name

    def test_payroll_preparation_still_possible(self):
        """Agents can still prepare a payroll run; they just cannot disburse it."""
        tf = ToolFilter(exclude_money_movement=True, exclude_destructive=True)
        for name, toolset in [
            ("list_companies", "companies"),
            ("create_payroll", "payrolls"),
            ("create_payroll_item", "payroll_items"),
            ("create_contractor_payment", "contractor_payments"),
            ("create_net_pay_split", "compensation"),
            ("preview_payroll", "payrolls"),
        ]:
            assert tf.is_tool_allowed(name, toolset) is True, name


# One value per ToolFilter field for each side of a merge. The client's
# allowlists name tools and toolsets outside the server's, so a merge that let
# a client widen the server shows up as an extra allowed probe.
SERVER_FIELDS: dict[str, object] = {
    "toolsets": frozenset({"companies"}),
    "tools": frozenset({"list_companies", "get_company"}),
    "exclude_tools": frozenset({"get_company"}),
    "read_only": True,
    "exclude_money_movement": True,
    "exclude_destructive": True,
    "preview_toolsets": frozenset({"corrections"}),
    "code_mode": True,
}
CLIENT_FIELDS: dict[str, object] = {
    "toolsets": frozenset({"employees", "payrolls", "corrections"}),
    "tools": frozenset(
        {
            "list_companies",
            "list_employees",
            "approve_payroll",
            "delete_company",
            "list_corrections",
        }
    ),
    "exclude_tools": frozenset({"list_companies"}),
    "read_only": True,
    "exclude_money_movement": True,
    "exclude_destructive": True,
    "preview_toolsets": frozenset({"corrections"}),
    "code_mode": True,
}
MERGE_PROBES = [
    ("list_companies", "companies"),
    ("get_company", "companies"),
    ("create_company", "companies"),
    ("delete_company", "companies"),
    ("list_employees", "employees"),
    ("approve_payroll", "payrolls"),
    ("list_corrections", "corrections"),
]


class TestMerge:
    @pytest.mark.usefixtures("corrections_in_preview")
    @pytest.mark.parametrize("client_field", sorted(CLIENT_FIELDS))
    @pytest.mark.parametrize("server_field", sorted(SERVER_FIELDS))
    def test_merge_allows_only_what_both_sides_allow(self, server_field, client_field):
        """For every pairing of fields, the merge allows a tool only when both
        sides do. Preview opt-ins are a union, so each side is judged with
        them; code_mode takes the client's value when it sets one."""
        server = ToolFilter(**{server_field: SERVER_FIELDS[server_field]})
        client = ToolFilter(**{client_field: CLIENT_FIELDS[client_field]})
        merged = server.merge(client)

        assert merged.preview_toolsets == (
            server.preview_toolsets | client.preview_toolsets
        )
        assert merged.code_mode == (
            server.code_mode if client.code_mode is None else client.code_mode
        )

        server = replace(server, preview_toolsets=merged.preview_toolsets)
        client = replace(client, preview_toolsets=merged.preview_toolsets)
        for tool, toolset in MERGE_PROBES:
            assert merged.is_tool_allowed(tool, toolset) == (
                server.is_tool_allowed(tool, toolset)
                and client.is_tool_allowed(tool, toolset)
            ), tool
        for toolset in sorted(TOOLSETS):
            assert merged.is_toolset_allowed(toolset) == (
                server.is_toolset_allowed(toolset)
                and client.is_toolset_allowed(toolset)
            ), toolset

    def test_header_tools_stay_inside_env_toolsets(self):
        env = ToolFilter(toolsets=frozenset({"companies"}))
        header = ToolFilter(tools=frozenset({"list_companies", "approve_payroll"}))
        for merged in (env.merge(header), header.merge(env)):
            assert merged.is_tool_allowed("list_companies", "companies") is True
            assert merged.is_tool_allowed("get_company", "companies") is False
            assert merged.is_tool_allowed("approve_payroll", "payrolls") is False
            assert merged.is_toolset_allowed("payrolls") is False

    def test_header_toolsets_narrow_env_tools(self):
        env = ToolFilter(tools=frozenset({"list_companies", "list_employees"}))
        header = ToolFilter(toolsets=frozenset({"companies"}))
        merged = env.merge(header)
        assert merged.is_tool_allowed("list_companies", "companies") is True
        assert merged.is_tool_allowed("list_employees", "employees") is False

    def test_env_tools_and_toolsets_keep_working_after_merge(self):
        """An env filter that sets both keeps tools independent of toolsets."""
        env = ToolFilter(
            toolsets=frozenset({"companies"}),
            tools=frozenset({"list_employees"}),
        )
        merged = env.merge(ToolFilter(read_only=True))
        assert merged.is_tool_allowed("list_employees", "employees") is True
        assert merged.is_tool_allowed("list_companies", "companies") is False

    def test_merge_defaults_returns_default(self):
        a = ToolFilter()
        b = ToolFilter()
        assert a.merge(b) == ToolFilter()

    def test_merge_preserves_read_only_from_env(self):
        """Env sets read_only; header does not -- result is read_only."""
        env = ToolFilter(read_only=True)
        header = ToolFilter(toolsets=frozenset({"companies"}))
        merged = env.merge(header)
        assert merged.read_only is True
        assert merged.is_toolset_allowed("companies") is True
        assert merged.is_toolset_allowed("employees") is False

    def test_merge_header_cannot_relax_read_only(self):
        """Header sending read_only=False cannot override env read_only=True."""
        env = ToolFilter(read_only=True)
        header = ToolFilter(read_only=False)
        assert env.merge(header).read_only is True

    def test_merge_unions_exclude_tools(self):
        env = ToolFilter(exclude_tools=frozenset({"delete_company"}))
        header = ToolFilter(exclude_tools=frozenset({"delete_payroll"}))
        merged = env.merge(header)
        assert merged.exclude_tools == frozenset({"delete_company", "delete_payroll"})

    def test_merge_intersects_toolsets(self):
        env = ToolFilter(toolsets=frozenset({"companies", "employees"}))
        header = ToolFilter(toolsets=frozenset({"companies", "payrolls"}))
        merged = env.merge(header)
        assert {t for t in TOOLSETS if merged.is_toolset_allowed(t)} == {"companies"}

    def test_merge_env_toolsets_restricts_when_header_none(self):
        env = ToolFilter(toolsets=frozenset({"companies"}))
        header = ToolFilter()  # toolsets=None means "all"
        merged = env.merge(header)
        assert {t for t in TOOLSETS if merged.is_toolset_allowed(t)} == {"companies"}

    def test_merge_header_toolsets_restricts_when_env_none(self):
        env = ToolFilter()  # toolsets=None means "all"
        header = ToolFilter(toolsets=frozenset({"companies"}))
        merged = env.merge(header)
        assert {t for t in TOOLSETS if merged.is_toolset_allowed(t)} == {"companies"}

    def test_merge_intersects_tools(self):
        env = ToolFilter(tools=frozenset({"list_companies", "get_company"}))
        header = ToolFilter(tools=frozenset({"list_companies", "create_company"}))
        merged = env.merge(header)
        assert merged.is_tool_allowed("list_companies", "companies") is True
        assert merged.is_tool_allowed("get_company", "companies") is False
        assert merged.is_tool_allowed("create_company", "companies") is False

    def test_merge_exclude_money_movement_or(self):
        """A client cannot relax an exclusion the server set."""
        env = ToolFilter(exclude_money_movement=True)
        header = ToolFilter(exclude_money_movement=False)
        assert env.merge(header).exclude_money_movement is True

    def test_merge_exclude_destructive_or(self):
        env = ToolFilter(exclude_destructive=True)
        header = ToolFilter(exclude_destructive=False)
        assert env.merge(header).exclude_destructive is True

    def test_merge_header_can_add_exclusions(self):
        """A client may tighten beyond the server policy."""
        env = ToolFilter()
        header = ToolFilter(exclude_money_movement=True, exclude_destructive=True)
        merged = env.merge(header)
        assert merged.exclude_money_movement is True
        assert merged.exclude_destructive is True

    def test_merge_three_way_env_header_query(self):
        """Env, header, and query-param filters combine correctly."""
        env = ToolFilter(toolsets=frozenset({"companies", "employees"}))
        header = ToolFilter(toolsets=frozenset({"companies", "payrolls"}))
        query = ToolFilter(read_only=True)
        merged = env.merge(header).merge(query)
        assert {t for t in TOOLSETS if merged.is_toolset_allowed(t)} == {"companies"}
        assert merged.read_only is True

    def test_merge_keeps_each_allowlist_through_chained_merges(self):
        """active_tool_filter merges headers, then query params, onto env."""
        env = ToolFilter(toolsets=frozenset({"companies"}))
        header = ToolFilter(tools=frozenset({"list_companies", "list_employees"}))
        query = ToolFilter(read_only=True)
        merged = env.merge(header).merge(query)
        assert merged.is_tool_allowed("list_companies", "companies") is True
        assert merged.is_tool_allowed("list_employees", "employees") is False
        assert merged.is_tool_allowed("get_company", "companies") is False

    def test_merge_query_param_cannot_relax_env(self):
        """read_only=False from query params cannot override read_only=True from env."""
        env = ToolFilter(read_only=True)
        query = ToolFilter(read_only=False)
        assert env.merge(query).read_only is True

    def test_merge_full_policy_scenario(self):
        """Realistic scenario: env locks down to read-only companies,
        header tries to request employees + write access."""
        env = ToolFilter(
            toolsets=frozenset({"companies"}),
            read_only=True,
            exclude_tools=frozenset({"some_sensitive_tool"}),
        )
        header = ToolFilter(
            toolsets=frozenset({"companies", "employees"}),
            read_only=False,
        )
        merged = env.merge(header)
        assert {t for t in TOOLSETS if merged.is_toolset_allowed(t)} == {"companies"}
        assert merged.is_tool_allowed("list_employees", "employees") is False
        assert merged.read_only is True
        assert merged.exclude_tools == frozenset({"some_sensitive_tool"})


class TestToolsets:
    def test_has_23_toolsets(self):
        assert len(TOOLSETS) == 23

    def test_known_toolsets(self):
        expected = {
            "agencies",
            "bank_accounts",
            "companies",
            "compensation",
            "components",
            "contractor_payments",
            "contractors",
            "corrections",
            "documents",
            "employees",
            "external_payrolls",
            "forms",
            "logs",
            "payments",
            "payroll_items",
            "payrolls",
            "platform",
            "report_runs",
            "tax",
            "time_off",
            "webhooks",
            "workflows",
            "workplaces",
        }
        assert TOOLSETS == expected

    def test_preview_toolsets_are_toolsets(self):
        assert PREVIEW_TOOLSETS <= TOOLSETS
