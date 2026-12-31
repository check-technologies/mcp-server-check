"""Compensation tools for the Check API (pay schedules, benefits, deductions, etc.).

Uses the declarative tool factory for standard CRUD operations,
with manual functions for non-standard endpoints.
"""

from __future__ import annotations

from typing import Literal

from fastmcp import FastMCP

from mcp_server_check.annotations import add_annotated_tool
from mcp_server_check.helpers import (
    Ctx,
    api_path,
    build_params,
    check_api_get,
    check_api_list,
    merge_metadata_filter_params,
)
from mcp_server_check.tool_factory import Field, Resource, generate_tools

# ---------------------------------------------------------------------------
# Pay Schedules
# ---------------------------------------------------------------------------

_pay_schedules = Resource(
    name="pay_schedules",
    path=api_path("pay_schedules"),
    id_param="pay_schedule_id",
    id_description="The Check pay schedule ID.",
    description="pay schedules",
    list_filters=["company"],
    fields=[
        Field("company", str, required_for="create", doc="The Check company ID."),
        Field(
            "pay_frequency",
            Literal[
                "weekly", "biweekly", "semimonthly", "monthly", "quarterly", "annually"
            ],
            required_for="create",
            doc='Pay frequency — "weekly", "biweekly", "semimonthly", "monthly", "quarterly", or "annually".',
        ),
        Field(
            "first_payday",
            str,
            required_for="create",
            doc="Payday date of the first payroll on this schedule (YYYY-MM-DD).",
        ),
        Field(
            "first_period_end",
            str,
            required_for="create",
            doc="Period end date of the first payroll on this schedule (YYYY-MM-DD).",
        ),
        Field(
            "period_end_days_of_month",
            list[int],
            doc=(
                "For monthly pay_frequency only: a one-element list with a day from 1 "
                "to 31 when each pay period ends (for example [31] for the last day of "
                "each month). first_period_end must match that day or the month's last "
                "day when the month is shorter. Omit unless setting month-end periods; "
                "send null to clear when changing pay_frequency away from monthly."
            ),
        ),
        Field(
            "second_payday",
            str,
            doc="Second payday date (semimonthly only; must be between one day and one month after first_payday).",
        ),
        Field("name", str, doc="Human-readable name for the pay schedule."),
        Field(
            "metadata",
            dict,
            doc="Arbitrary key-value object stored on the pay schedule.",
        ),
    ],
)
_pay_schedule_tools = generate_tools(_pay_schedules)


async def list_pay_schedules(
    ctx: Ctx,
    company: str | None = None,
    limit: int | None = None,
    cursor: str | None = None,
    metadata: dict[str, str] | None = None,
) -> dict:
    """List pay schedules, optionally filtered by company.

    Args:
        company: The Check company ID.
        limit: Maximum number of results to return.
        cursor: Pagination cursor from a previous response.
        metadata: Return only pay schedules whose metadata contains every given key and value
            (for example {"external_id": "123"}). Multiple keys are combined with AND.
    """
    return await check_api_list(
        ctx,
        api_path("pay_schedules"),
        params=merge_metadata_filter_params(
            build_params(company=company, limit=limit, cursor=cursor),
            metadata,
        ),
    )


get_pay_schedule = _pay_schedule_tools.get_fn
create_pay_schedule = _pay_schedule_tools.create_fn
update_pay_schedule = _pay_schedule_tools.update_fn
delete_pay_schedule = _pay_schedule_tools.delete_fn


# Custom: get_pay_schedule_paydays is not a standard CRUD endpoint
async def get_pay_schedule_paydays(
    ctx: Ctx,
    pay_schedule_id: str,
    start_date: str | None = None,
    end_date: str | None = None,
    processing_period: Literal["four_day", "three_day", "two_day", "one_day"]
    | None = None,
    funding_payment_method: Literal["ach", "wire", "wire_drawdown", "square_banking"]
    | None = None,
) -> dict:
    """Get paydays for a pay schedule.

    Approval deadlines in the response reflect the ``funding_payment_method`` and
    ``processing_period`` you pass (the API defaults ``funding_payment_method`` to
    ``ach`` when omitted).

    Args:
        pay_schedule_id: The Check pay schedule ID.
        start_date: Start of date range (YYYY-MM-DD).
        end_date: End of date range (YYYY-MM-DD).
        processing_period: Processing period — "four_day" (stored as
            "three_day"), "three_day", "two_day", or "one_day". Some funding
            methods require a specific period; the API returns a validation error
            when the pair is invalid.
        funding_payment_method: Quote approval deadlines for this funding
            method — "ach", "wire", "wire_drawdown" (company must be enrolled),
            or "square_banking" (Square only). Default on the API: "ach".
    """
    return await check_api_get(
        ctx,
        api_path("pay_schedules", pay_schedule_id, "paydays"),
        params=build_params(
            start=start_date,
            end=end_date,
            processing_period=processing_period,
            funding_payment_method=funding_payment_method,
        ),
    )


# ---------------------------------------------------------------------------
# Benefits (employee-level)
# ---------------------------------------------------------------------------

BENEFIT_TYPES = [
    "125_accident",
    "125_cancer",
    "125_critical_illness",
    "125_dental",
    "125_disability",
    "125_hospital",
    "125_life",
    "125_medical",
    "125_medical_other",
    "125_vision",
    "401k",
    "403b",
    "457",
    "custom",
    "fsa_dependent_care",
    "fsa_medical",
    "hsa",
    "roth_401k",
    "roth_403b",
    "roth_457",
    "roth_simple_ira",
    "simple_ira",
]

_benefits = Resource(
    name="benefits",
    path=api_path("benefits"),
    id_param="benefit_id",
    id_description="The Check benefit ID.",
    description="employee benefits",
    list_filters=["company", "employee", "include_external", "include_deleted"],
    list_doc=(
        "List employee benefits for a company or for one employee. Pass company "
        "or employee, not both: the API rejects the pair with a 400."
    ),
    fields=[
        Field("employee", str, required_for="create", doc="The Check employee ID."),
        Field(
            "company_benefit",
            str,
            doc=(
                "Optional Check company benefit ID. Omit it to create a standalone "
                "employee benefit."
            ),
            create_only=True,
        ),
        Field(
            "include_external",
            bool,
            doc="Include external benefits. Defaults to false.",
        ),
        Field(
            "include_deleted",
            bool,
            doc=(
                "Include soft-deleted benefits in list results. Applies to list "
                "requests only; set to true. Requires the provider feature flag "
                "ALLOW_INCLUDE_DELETED_DEDUCTIONS_API. When true, each result may "
                "include a read-only deleted_at timestamp."
            ),
        ),
        Field(
            "benefit",
            str,
            doc="Type of supported benefit. Valid values: check://enums/benefit_type.",
        ),
        Field(
            "period",
            Literal["monthly"],
            doc='Period over which a period amount is distributed — "monthly" or null.',
        ),
        Field(
            "description",
            str,
            doc="Description to distinguish the benefit within a plan (max 255 chars).",
        ),
        Field(
            "company_contribution_amount",
            str,
            doc="Company contribution amount per payroll.",
        ),
        Field(
            "company_contribution_percent",
            float,
            doc="Company contribution as percent of gross pay (0-100).",
        ),
        Field(
            "company_period_amount", str, doc="Company contribution over the period."
        ),
        Field(
            "employee_contribution_amount",
            str,
            doc="Employee contribution amount per payroll.",
        ),
        Field(
            "employee_contribution_percent",
            float,
            doc="Employee contribution as percent of gross pay (0-100).",
        ),
        Field(
            "employee_period_amount", str, doc="Employee contribution over the period."
        ),
        Field("effective_start", str, doc="Start date for the benefit (YYYY-MM-DD)."),
        Field("effective_end", str, doc="End date for the benefit (YYYY-MM-DD)."),
        Field("hsa_contribution_limit", str, doc="HSA contribution limit."),
        Field(
            "metadata", dict, doc="Arbitrary key-value object stored on the benefit."
        ),
    ],
)
_benefit_tools = generate_tools(_benefits)

list_benefits = _benefit_tools.list_fn
get_benefit = _benefit_tools.get_fn
create_benefit = _benefit_tools.create_fn
update_benefit = _benefit_tools.update_fn
delete_benefit = _benefit_tools.delete_fn


# ---------------------------------------------------------------------------
# Post-Tax Deductions
# ---------------------------------------------------------------------------

_post_tax_deductions = Resource(
    name="post_tax_deductions",
    path=api_path("post_tax_deductions"),
    id_param="deduction_id",
    id_description="The Check post-tax deduction ID.",
    description="post-tax deductions",
    list_filters=["company", "employee", "include_external", "include_deleted"],
    list_doc=(
        "List post-tax deductions for a company or for one employee. Pass "
        "company or employee, not both: the API rejects the pair with a 400."
    ),
    fields=[
        Field("employee", str, required_for="create", doc="The Check employee ID."),
        Field(
            "type",
            Literal["miscellaneous", "child_support", "miscellaneous_garnishment"],
            required_for="create",
            doc='Deduction type — "miscellaneous", "child_support", or "miscellaneous_garnishment".',
            create_only=True,
        ),
        Field(
            "description",
            str,
            required_for="create",
            doc="Description of the deduction (max 255 chars).",
        ),
        Field(
            "effective_start",
            str,
            required_for="create",
            doc="Start date for the deduction (YYYY-MM-DD).",
        ),
        Field("effective_end", str, doc="End date for the deduction (YYYY-MM-DD)."),
        Field(
            "miscellaneous",
            dict,
            doc="Config dict for miscellaneous type with keys: total_amount, amount, percent, annual_limit.",
        ),
        Field(
            "child_support",
            dict,
            doc=(
                "Config dict for child_support type with keys: external_id, agency "
                "(two-letter child support disbursement unit — US states, DC, PR, VI), "
                "fips_code, issue_date, amount, max_percent."
            ),
        ),
        Field(
            "miscellaneous_garnishment",
            dict,
            doc="Config dict for miscellaneous_garnishment type with keys: amount, percent, total_amount, annual_limit, priority, max_percent.",
        ),
        Field(
            "metadata",
            dict,
            doc="Arbitrary key-value object stored on the post-tax deduction.",
        ),
        Field(
            "managed",
            bool,
            doc="Whether the deduction should be remitted by Check (child support only).",
        ),
        Field(
            "include_external",
            bool,
            doc="Include external deductions. Defaults to false.",
        ),
        Field(
            "include_deleted",
            bool,
            doc=(
                "Include soft-deleted post-tax deductions in list results. Applies "
                "to list requests only; set to true. Requires the provider feature "
                "flag ALLOW_INCLUDE_DELETED_DEDUCTIONS_API. When true, each result may "
                "include a read-only deleted_at timestamp."
            ),
        ),
    ],
)
_post_tax_deduction_tools = generate_tools(_post_tax_deductions)

list_post_tax_deductions = _post_tax_deduction_tools.list_fn
get_post_tax_deduction = _post_tax_deduction_tools.get_fn
create_post_tax_deduction = _post_tax_deduction_tools.create_fn
update_post_tax_deduction = _post_tax_deduction_tools.update_fn
delete_post_tax_deduction = _post_tax_deduction_tools.delete_fn


# ---------------------------------------------------------------------------
# Company Benefits
# ---------------------------------------------------------------------------

_company_benefits = Resource(
    name="company_benefits",
    path=api_path("company_benefits"),
    id_param="company_benefit_id",
    id_description="The Check company benefit ID.",
    description="company-level benefits",
    list_filters=["company"],
    fields=[
        Field(
            "company",
            str,
            required_for="create",
            doc="The Check company ID.",
            create_only=True,
        ),
        Field(
            "benefit",
            str,
            required_for="create",
            doc="Type of supported benefit. Valid values: check://enums/benefit_type.",
        ),
        Field(
            "description",
            str,
            required_for="create",
            doc="Description to distinguish the benefit (max 255 chars).",
        ),
        Field(
            "period",
            Literal["monthly"],
            doc='Period over which a period amount is distributed — "monthly" or null.',
        ),
        Field(
            "company_contribution_amount",
            str,
            doc="Default company contribution per payroll.",
        ),
        Field(
            "company_contribution_percent",
            str,
            doc="Default company contribution as percent of gross (0-100).",
        ),
        Field(
            "company_period_amount",
            str,
            doc="Default company contribution over the period.",
        ),
        Field(
            "employee_contribution_amount",
            str,
            doc="Default employee contribution per payroll.",
        ),
        Field(
            "employee_contribution_percent",
            str,
            doc="Default employee contribution as percent of gross (0-100).",
        ),
        Field(
            "employee_period_amount",
            str,
            doc="Default employee contribution over the period.",
        ),
        Field("effective_start", str, doc="Start date for the benefit (YYYY-MM-DD)."),
        Field("effective_end", str, doc="End date for the benefit (YYYY-MM-DD)."),
        Field(
            "metadata",
            dict,
            doc="Arbitrary key-value object stored on the company benefit.",
        ),
    ],
)
_company_benefit_tools = generate_tools(_company_benefits)

list_company_benefits = _company_benefit_tools.list_fn
get_company_benefit = _company_benefit_tools.get_fn
create_company_benefit = _company_benefit_tools.create_fn
update_company_benefit = _company_benefit_tools.update_fn
delete_company_benefit = _company_benefit_tools.delete_fn


# ---------------------------------------------------------------------------
# Earning Rates
# ---------------------------------------------------------------------------

_earning_rates = Resource(
    name="earning_rates",
    path=api_path("earning_rates"),
    id_param="earning_rate_id",
    id_description="The Check earning rate ID.",
    description="earning rates",
    list_filters=["company", "employee", "active"],
    has_delete=False,
    default_limit=500,
    fields=[
        Field(
            "employee",
            str,
            required_for="create",
            doc="The Check employee ID.",
            create_only=True,
        ),
        Field(
            "amount",
            str,
            required_for="create",
            doc='The earning rate amount (e.g. "25.00" or "52000.00").',
            create_only=True,
        ),
        Field(
            "period",
            Literal["hourly", "annually", "piece"],
            required_for="create",
            doc='Period type — "hourly", "annually", or "piece".',
            create_only=True,
        ),
        Field("name", str, doc="Name of the earning rate."),
        Field(
            "workweek_hours",
            float,
            doc="Hours per week the employee works. Default: 40.",
            create_only=True,
        ),
        Field(
            "active", bool, doc="Whether the earning rate is active.", update_only=True
        ),
        Field(
            "metadata",
            dict,
            doc="Arbitrary key-value object stored on the earning rate.",
            update_only=True,
        ),
    ],
)
_earning_rate_tools = generate_tools(_earning_rates)

list_earning_rates = _earning_rate_tools.list_fn
get_earning_rate = _earning_rate_tools.get_fn
create_earning_rate = _earning_rate_tools.create_fn
update_earning_rate = _earning_rate_tools.update_fn


# ---------------------------------------------------------------------------
# Earning Codes
# ---------------------------------------------------------------------------

_earning_codes = Resource(
    name="earning_codes",
    path=api_path("earning_codes"),
    id_param="earning_code_id",
    id_description="The Check earning code ID.",
    description="earning codes",
    list_filters=["company"],
    has_delete=False,
    fields=[
        Field(
            "company",
            str,
            required_for="create",
            doc="The Check company ID.",
            create_only=True,
        ),
        Field(
            "name",
            str,
            required_for="create",
            doc="Name of the earning code.",
            create_only=True,
        ),
        Field(
            "type",
            str,
            required_for="create",
            doc="Type of earning code.",
            create_only=True,
        ),
        Field("active", bool, doc="Whether the code is active."),
        Field(
            "calculation_overrides",
            dict,
            doc='Tax calculation overrides dict. May include "wa_risk_class_code" (format "####-##" for WA L&I).',
            create_only=True,
        ),
        Field(
            "metadata",
            dict,
            doc="Arbitrary key-value object stored on the earning code.",
        ),
    ],
)
_earning_code_tools = generate_tools(_earning_codes)

list_earning_codes = _earning_code_tools.list_fn
get_earning_code = _earning_code_tools.get_fn
create_earning_code = _earning_code_tools.create_fn
update_earning_code = _earning_code_tools.update_fn


# ---------------------------------------------------------------------------
# Net Pay Splits
# ---------------------------------------------------------------------------

_net_pay_splits = Resource(
    name="net_pay_splits",
    path=api_path("net_pay_splits"),
    id_param="net_pay_split_id",
    id_description="The Check net pay split ID.",
    description="net pay splits",
    list_filters=["company", "employee", "contractor"],
    has_delete=False,
    fields=[
        Field(
            "splits",
            list,
            required_for="create",
            doc='Prioritized list of split dicts. Each may include "bank_account", "priority" (int), "amount", "percentage".',
        ),
        Field("employee", str, doc="The Check employee ID."),
        Field("contractor", str, doc="The Check contractor ID."),
        Field("is_default", bool, doc="Whether this is the default net pay split."),
    ],
)
_net_pay_split_tools = generate_tools(_net_pay_splits)

list_net_pay_splits = _net_pay_split_tools.list_fn
get_net_pay_split = _net_pay_split_tools.get_fn
create_net_pay_split = _net_pay_split_tools.create_fn


# ---------------------------------------------------------------------------
# Registration
# ---------------------------------------------------------------------------


def register(mcp: FastMCP, *, read_only: bool = False) -> None:
    # Pay Schedules
    add_annotated_tool(mcp, list_pay_schedules)
    add_annotated_tool(mcp, get_pay_schedule)
    add_annotated_tool(mcp, get_pay_schedule_paydays)
    # Benefits
    add_annotated_tool(mcp, list_benefits)
    add_annotated_tool(mcp, get_benefit)
    # Post-Tax Deductions
    add_annotated_tool(mcp, list_post_tax_deductions)
    add_annotated_tool(mcp, get_post_tax_deduction)
    # Company Benefits
    add_annotated_tool(mcp, list_company_benefits)
    add_annotated_tool(mcp, get_company_benefit)
    # Earning Rates
    add_annotated_tool(mcp, list_earning_rates)
    add_annotated_tool(mcp, get_earning_rate)
    # Earning Codes
    add_annotated_tool(mcp, list_earning_codes)
    add_annotated_tool(mcp, get_earning_code)
    # Net Pay Splits
    add_annotated_tool(mcp, list_net_pay_splits)
    add_annotated_tool(mcp, get_net_pay_split)
    if not read_only:
        # Pay Schedules
        add_annotated_tool(mcp, create_pay_schedule)
        add_annotated_tool(mcp, update_pay_schedule)
        add_annotated_tool(mcp, delete_pay_schedule)
        # Benefits
        add_annotated_tool(mcp, create_benefit)
        add_annotated_tool(mcp, update_benefit)
        add_annotated_tool(mcp, delete_benefit)
        # Post-Tax Deductions
        add_annotated_tool(mcp, create_post_tax_deduction)
        add_annotated_tool(mcp, update_post_tax_deduction)
        add_annotated_tool(mcp, delete_post_tax_deduction)
        # Company Benefits
        add_annotated_tool(mcp, create_company_benefit)
        add_annotated_tool(mcp, update_company_benefit)
        add_annotated_tool(mcp, delete_company_benefit)
        # Earning Rates
        add_annotated_tool(mcp, create_earning_rate)
        add_annotated_tool(mcp, update_earning_rate)
        # Earning Codes
        add_annotated_tool(mcp, create_earning_code)
        add_annotated_tool(mcp, update_earning_code)
        # Net Pay Splits
        add_annotated_tool(mcp, create_net_pay_split)
