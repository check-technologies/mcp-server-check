"""Platform and admin tools for the Check API."""

from __future__ import annotations

from typing import Literal

from fastmcp import FastMCP

from mcp_server_check.annotations import add_annotated_tool
from mcp_server_check.recovery import recoverable
from mcp_server_check.reports import AppliedForIdsReportRequest
from mcp_server_check.types import EmailDetails
from mcp_server_check.helpers import (
    Ctx,
    api_path,
    build_body,
    build_params,
    check_api_delete,
    check_api_get,
    check_api_list,
    check_api_patch,
    check_api_post,
    check_api_put,
)


# --- Notifications ---


async def list_notifications(
    ctx: Ctx,
    company: str | None = None,
    limit: int | None = None,
    cursor: str | None = None,
    topic: str | None = None,
    start_date: str | None = None,
    end_date: str | None = None,
    recipient_type: str | None = None,
    recipient: str | None = None,
) -> dict:
    """List notifications, optionally filtered by company.

    Args:
        company: Filter to notifications belonging to this Check company ID (e.g. "com_xxxxx").
        limit: Maximum number of results to return.
        cursor: Pagination cursor.
        topic: Filter by notification topic.
        start_date: Filter to notifications on or after this date (YYYY-MM-DD).
        end_date: Filter to notifications on or before this date (YYYY-MM-DD).
        recipient_type: Filter by recipient type.
        recipient: Filter by recipient ID.
    """
    return await check_api_list(
        ctx,
        api_path("notifications"),
        params=build_params(
            company=company,
            limit=limit,
            cursor=cursor,
            topic=topic,
            start_date=start_date,
            end_date=end_date,
            recipient_type=recipient_type,
            recipient=recipient,
        ),
    )


async def get_notification(ctx: Ctx, notification_id: str) -> dict:
    """Get a specific notification.

    Args:
        notification_id: The notification ID.
    """
    return await check_api_get(ctx, api_path("notifications", notification_id))


# --- Communications ---


async def list_communications(
    ctx: Ctx,
    company: str | None = None,
    limit: int | None = None,
    cursor: str | None = None,
    start_date: str | None = None,
    end_date: str | None = None,
    type: str | None = None,
    recipient: str | None = None,
    recipient_type: str | None = None,
) -> dict:
    """List communications, optionally filtered by company.

    Args:
        company: Filter to communications belonging to this Check company ID (e.g. "com_xxxxx").
        limit: Maximum number of results to return.
        cursor: Pagination cursor.
        start_date: Filter to communications on or after this date (YYYY-MM-DD).
        end_date: Filter to communications on or before this date (YYYY-MM-DD).
        type: Filter by communication type.
        recipient: Filter by recipient ID.
        recipient_type: Filter by recipient type.
    """
    return await check_api_list(
        ctx,
        api_path("communications"),
        params=build_params(
            company=company,
            limit=limit,
            cursor=cursor,
            start_date=start_date,
            end_date=end_date,
            type=type,
            recipient=recipient,
            recipient_type=recipient_type,
        ),
    )


async def get_communication(ctx: Ctx, communication_id: str) -> dict:
    """Get a specific communication.

    Args:
        communication_id: The communication ID.
    """
    return await check_api_get(ctx, api_path("communications", communication_id))


async def create_communication(
    ctx: Ctx,
    company: str,
    type: str | None = None,
    email: EmailDetails | None = None,
    idempotency_key: str | None = None,
) -> dict:
    """Create a new communication.

    Args:
        company: The Check company ID the communication is in reference to.
        type: Communication type. Default: "email".
        email: Email details dict with keys: to (list of emails, required),
            from (sender email, required), cc (list of emails), subject (required),
            message (required).
        idempotency_key: Sent as the X-Idempotency-Key header to make retries safe.
    """
    return await check_api_post(
        ctx,
        api_path("communications"),
        data=build_body({"company": company}, type=type, email=email),
        headers={"X-Idempotency-Key": idempotency_key} if idempotency_key else None,
    )


# --- Usage ---


async def list_usage_summaries(
    ctx: Ctx,
    limit: int | None = None,
    cursor: str | None = None,
    company: str | None = None,
    category: str | None = None,
    period_start: str | None = None,
    period_end: str | None = None,
) -> dict:
    """List usage summaries.

    Args:
        limit: Maximum number of results to return.
        cursor: Pagination cursor.
        company: Filter by company ID.
        category: Filter by usage category.
        period_start: Filter to summaries with period starting on or after this date (YYYY-MM-DD).
        period_end: Filter to summaries with period ending on or before this date (YYYY-MM-DD).
    """
    return await check_api_list(
        ctx,
        api_path("usage", "summaries"),
        params=build_params(
            limit=limit,
            cursor=cursor,
            company=company,
            category=category,
            period_start=period_start,
            period_end=period_end,
        ),
    )


async def list_usage_records(
    ctx: Ctx,
    limit: int | None = None,
    cursor: str | None = None,
    company: str | None = None,
    category: str | None = None,
    resource_type: str | None = None,
    period_start: str | None = None,
    period_end: str | None = None,
) -> dict:
    """List usage records.

    Args:
        limit: Maximum number of results to return.
        cursor: Pagination cursor.
        company: Filter by company ID.
        category: Filter by usage category.
        resource_type: Filter by resource type.
        period_start: Filter to records with period starting on or after this date (YYYY-MM-DD).
        period_end: Filter to records with period ending on or before this date (YYYY-MM-DD).
    """
    return await check_api_list(
        ctx,
        api_path("usage", "records"),
        params=build_params(
            limit=limit,
            cursor=cursor,
            company=company,
            category=category,
            resource_type=resource_type,
            period_start=period_start,
            period_end=period_end,
        ),
    )


# --- Integrations ---


async def list_integration_partners(
    ctx: Ctx, limit: int | None = None, cursor: str | None = None
) -> dict:
    """List integration partners.

    Args:
        limit: Maximum number of results to return.
        cursor: Pagination cursor.
    """
    return await check_api_list(
        ctx,
        api_path("integrations", "partners"),
        params=build_params(limit=limit, cursor=cursor),
    )


async def get_integration_partner(ctx: Ctx, partner_id: str) -> dict:
    """Get a specific integration partner.

    Args:
        partner_id: The integration partner ID.
    """
    return await check_api_get(ctx, api_path("integrations", "partners", partner_id))


async def authorize_integration_partner(
    ctx: Ctx, partner_id: str, data: dict | None = None
) -> dict:
    """Authorize an integration partner to access a company.

    Args:
        partner_id: The integration partner ID.
        data: Authorization details: company (the company ID) and
            integration_permission (the integration permission ID), plus any
            fields that permission requires.
    """
    return await check_api_put(
        ctx,
        api_path("integrations", "partners", partner_id, "authorize"),
        data=data or {},
    )


async def list_integration_permissions(
    ctx: Ctx,
    limit: int | None = None,
    cursor: str | None = None,
    integration_partner: str | None = None,
) -> dict:
    """List integration permissions.

    Args:
        limit: Maximum number of results to return.
        cursor: Pagination cursor.
        integration_partner: Filter by integration partner ID.
    """
    return await check_api_list(
        ctx,
        api_path("integrations", "permissions"),
        params=build_params(
            limit=limit, cursor=cursor, integration_partner=integration_partner
        ),
    )


async def get_integration_permission(ctx: Ctx, permission_id: str) -> dict:
    """Get a specific integration permission.

    Args:
        permission_id: The integration permission ID.
    """
    return await check_api_get(
        ctx, api_path("integrations", "permissions", permission_id)
    )


async def list_integration_accesses(
    ctx: Ctx,
    limit: int | None = None,
    cursor: str | None = None,
    company: str | None = None,
) -> dict:
    """List integration accesses.

    Args:
        limit: Maximum number of results to return.
        cursor: Pagination cursor.
        company: Filter by company ID.
    """
    return await check_api_list(
        ctx,
        api_path("integrations", "accesses"),
        params=build_params(limit=limit, cursor=cursor, company=company),
    )


# --- Accounting Integrations ---


async def list_accounting_integrations(
    ctx: Ctx,
    company: str | None = None,
    limit: int | None = None,
    cursor: str | None = None,
) -> dict:
    """List accounting integrations (QuickBooks Online connections).

    Start here: every other accounting tool takes the integration ID
    ("ai_xxxxx") this returns, so look it up from the company ID
    ("com_xxxxx") first. Each result reports whether the connection still
    works: "valid_token" is false once QuickBooks expires or revokes the
    refresh token, and every sync fails until someone reconnects QuickBooks.

    Args:
        company: Filter to the integration for this Check company ("com_xxxxx").
        limit: Maximum number of results to return.
        cursor: Pagination cursor.
    """
    return await check_api_list(
        ctx,
        api_path("integrations", "accounting"),
        params=build_params(company=company, limit=limit, cursor=cursor),
    )


async def list_accounting_accounts(
    ctx: Ctx,
    accounting_integration: str,
    limit: int | None = None,
    cursor: str | None = None,
) -> dict:
    """List the QuickBooks chart of accounts for an accounting integration.

    Args:
        accounting_integration: The accounting integration ID
            (e.g. "ai_xxxxx"), from list_accounting_integrations.
        limit: Maximum number of results to return.
        cursor: Pagination cursor.
    """
    return await check_api_list(
        ctx,
        api_path("integrations", "accounting", accounting_integration, "accounts"),
        params=build_params(limit=limit, cursor=cursor),
    )


async def refresh_accounting_accounts(ctx: Ctx, accounting_integration_id: str) -> dict:
    """Re-pull the chart of accounts from QuickBooks.

    Args:
        accounting_integration_id: The accounting integration ID
            (e.g. "ai_xxxxx"), from list_accounting_integrations.
    """
    return await check_api_post(
        ctx,
        api_path(
            "integrations",
            "accounting",
            accounting_integration_id,
            "accounts",
            "refresh",
        ),
    )


async def get_accounting_mappings(ctx: Ctx, accounting_integration_id: str) -> dict:
    """Get the category mappings for an accounting integration.

    Args:
        accounting_integration_id: The accounting integration ID
            (e.g. "ai_xxxxx"), from list_accounting_integrations.
    """
    return await check_api_get(
        ctx,
        api_path("integrations", "accounting", accounting_integration_id, "mappings"),
    )


async def update_accounting_mappings(ctx: Ctx, company_id: str, data: dict) -> dict:
    """Update accounting mappings for a company.

    The payload is a complex structure — pass the full request body as a dict.

    Args:
        company_id: The Check company ID.
        data: Mapping fields to update.
    """
    return await check_api_patch(
        ctx,
        api_path("companies", company_id, "accounting_mappings"),
        data=data,
    )


async def toggle_accounting_mappings(ctx: Ctx, company_id: str, data: dict) -> dict:
    """Toggle accounting mappings for a company.

    The payload is a complex structure — pass the full request body as a dict.

    Args:
        company_id: The Check company ID.
        data: Toggle configuration.
    """
    return await check_api_post(
        ctx,
        api_path("companies", company_id, "accounting_mappings", "toggle"),
        data=data,
    )


async def sync_accounting(
    ctx: Ctx,
    accounting_integration_id: str,
    payrolls: list[str],
    resync: bool | None = None,
) -> dict:
    """Queue payrolls to sync to QuickBooks.

    Returns one sync attempt per payroll, each "pending" because the sync runs
    on a queue. Call list_accounting_sync_attempts afterwards for the outcome.

    Args:
        accounting_integration_id: The accounting integration ID
            (e.g. "ai_xxxxx"), from list_accounting_integrations.
        payrolls: Check payroll IDs to sync (e.g. ["pay_xxxxx"]).
        resync: Sync payrolls that already reached QuickBooks. Default: false.
    """
    return await check_api_post(
        ctx,
        api_path("integrations", "accounting", accounting_integration_id, "sync"),
        data=build_body({"payrolls": payrolls}, resync=resync),
    )


async def list_accounting_sync_attempts(
    ctx: Ctx,
    accounting_integration: str,
    payroll: str | None = None,
    limit: int | None = None,
    cursor: str | None = None,
) -> dict:
    """List sync attempts, with the status and failure reason of each.

    Args:
        accounting_integration: The accounting integration ID
            (e.g. "ai_xxxxx"), from list_accounting_integrations.
        payroll: Filter to attempts for this Check payroll ("pay_xxxxx").
        limit: Maximum number of results to return.
        cursor: Pagination cursor.
    """
    return await check_api_list(
        ctx,
        api_path(
            "integrations",
            "accounting",
            accounting_integration,
            "sync",
            "attempts",
        ),
        params=build_params(payroll=payroll, limit=limit, cursor=cursor),
    )


# --- Company Groups ---


async def list_company_groups(
    ctx: Ctx,
    users: list[str] | None = None,
    limit: int | None = None,
    cursor: str | None = None,
) -> dict:
    """List company groups.

    Args:
        users: Only groups that include one of these Console user IDs (e.g.
            "usr_xxxxx"). Repeat for multiple users (logical OR).
        limit: Maximum number of results to return.
        cursor: Pagination cursor.
    """
    return await check_api_list(
        ctx,
        api_path("company_groups"),
        params=build_params(users=users, limit=limit, cursor=cursor),
    )


async def get_company_group(ctx: Ctx, company_group_id: str) -> dict:
    """Get a company group: its label, created_at, and member company and user IDs.

    Args:
        company_group_id: The company group ID (e.g. "company_group_xxxxx").
    """
    return await check_api_get(ctx, api_path("company_groups", company_group_id))


async def create_company_group(
    ctx: Ctx,
    label: str,
    companies: list[str] | None = None,
    users: list[str] | None = None,
    idempotency_key: str | None = None,
) -> dict:
    """Create a company group with a label and optional member companies and users.

    Args:
        label: The group's display name.
        companies: Company IDs (e.g. "com_xxxxx") in the group. Defaults to none.
        users: Console user IDs (e.g. "usr_xxxxx") in the group. Defaults to none.
        idempotency_key: Sent as the X-Idempotency-Key header to make retries safe.
    """
    return await check_api_post(
        ctx,
        api_path("company_groups"),
        data=build_body({}, label=label, companies=companies, users=users),
        headers={"X-Idempotency-Key": idempotency_key} if idempotency_key else None,
    )


async def update_company_group(
    ctx: Ctx,
    company_group_id: str,
    label: str | None = None,
    companies: list[str] | None = None,
    users: list[str] | None = None,
    idempotency_key: str | None = None,
) -> dict:
    """Update a company group's label, companies, or users.

    A field left out stays unchanged. A list replaces the current membership;
    an empty list removes all companies or users in that field.

    Args:
        company_group_id: The company group ID (e.g. "company_group_xxxxx").
        label: The group's display name. Omit to leave unchanged.
        companies: Company IDs (e.g. "com_xxxxx") that replace the group's
            companies. An empty list removes all companies.
        users: Console user IDs (e.g. "usr_xxxxx") that replace the group's
            users. An empty list removes all users.
        idempotency_key: Sent as the X-Idempotency-Key header to make retries safe.
    """
    return await check_api_patch(
        ctx,
        api_path("company_groups", company_group_id),
        data=build_body({}, label=label, companies=companies, users=users),
        headers={"X-Idempotency-Key": idempotency_key} if idempotency_key else None,
    )


async def delete_company_group(ctx: Ctx, company_group_id: str) -> dict:
    """Delete a company group.

    The companies and Console users in it are not deleted, but the group's
    users lose the access to its companies that the group gave them.

    Args:
        company_group_id: The company group ID (e.g. "company_group_xxxxx").
    """
    return await check_api_delete(ctx, api_path("company_groups", company_group_id))


# --- Users ---


async def list_users(
    ctx: Ctx, limit: int | None = None, cursor: str | None = None
) -> dict:
    """List the Console users for your organization, newest first.

    These are the people who sign in to Check Console for your organization,
    not a company's employees. Inactive users are included with status
    "inactive"; Check staff are not included. Each user has id (usr_*),
    first_name, last_name, email, created_at, and status.

    Args:
        limit: Maximum number of users to return per page (default 25, max 1000).
        cursor: Pagination cursor from a previous response.
    """
    return await check_api_list(
        ctx, api_path("users"), params=build_params(limit=limit, cursor=cursor)
    )


async def get_user(ctx: Ctx, user_id: str) -> dict:
    """Get a Console user for your organization.

    Returns id, first_name, last_name, email, created_at, and status.

    Args:
        user_id: The Check user ID (e.g. "usr_xxxxx"). The user's legacy UUID
            is also accepted.
    """
    return await check_api_get(ctx, api_path("users", user_id))


# --- Addresses ---


async def validate_address(
    ctx: Ctx,
    line1: str,
    city: str,
    state: str,
    postal_code: str,
    line2: str | None = None,
    country: str | None = None,
) -> dict:
    """Validate an address.

    Args:
        line1: Street address or PO Box.
        city: City, district, suburb, town, or village.
        state: 2-digit state code.
        postal_code: 5-digit postal code or zip code.
        line2: Apartment, suite, unit, or building.
        country: Country code. Default: "US".
    """
    return await check_api_post(
        ctx,
        api_path("addresses", "validate"),
        data=build_body(
            {"line1": line1, "city": city, "state": state, "postal_code": postal_code},
            line2=line2,
            country=country,
        ),
    )


# --- Setups ---


async def list_setups(
    ctx: Ctx,
    company: str | None = None,
    limit: int | None = None,
    cursor: str | None = None,
) -> dict:
    """List setups, optionally filtered by company.

    Args:
        company: Filter to setups belonging to this Check company ID (e.g. "com_xxxxx").
        limit: Maximum number of results to return.
        cursor: Pagination cursor.
    """
    return await check_api_list(
        ctx,
        api_path("setups"),
        params=build_params(company=company, limit=limit, cursor=cursor),
    )


async def get_setup(ctx: Ctx, setup_id: str) -> dict:
    """Get a specific setup.

    Args:
        setup_id: The setup ID.
    """
    return await check_api_get(ctx, api_path("setups", setup_id))


# --- Requirements ---


async def list_requirements(
    ctx: Ctx,
    company: str | None = None,
    limit: int | None = None,
    cursor: str | None = None,
    category: str | None = None,
    requirement: str | None = None,
    status: str | None = None,
) -> dict:
    """List requirements, optionally filtered by company.

    On API version 2026-10-01 and later, tax parameter requirements (requirement
    values beginning with tax_parameters_, such as tax_parameters_fed or
    tax_parameters_ca) are omitted from list results. Filtering by those
    requirement values on 2026-10-01 or later returns a validation error.

    Args:
        company: Filter to requirements belonging to this Check company ID (e.g. "com_xxxxx").
        limit: Maximum number of results to return.
        cursor: Pagination cursor.
        category: Filter by requirement category.
        requirement: Filter by requirement type.
        status: Filter by requirement status.
    """
    return await check_api_list(
        ctx,
        api_path("requirements"),
        params=build_params(
            company=company,
            limit=limit,
            cursor=cursor,
            category=category,
            requirement=requirement,
            status=status,
        ),
    )


async def get_requirement(ctx: Ctx, requirement_id: str) -> dict:
    """Get a specific requirement.

    Args:
        requirement_id: The requirement ID.
    """
    return await check_api_get(ctx, api_path("requirements", requirement_id))


# --- Reports ---


@recoverable(AppliedForIdsReportRequest.recover)
async def get_applied_for_ids_report(
    ctx: Ctx, response_format: Literal["json", "csv"] = "json"
) -> dict:
    """Get the applied-for IDs report (by individual tax ID) for every company of the provider.

    Only Console sessions can read the provider-wide report. When it fails as
    endpoint_unavailable, use get_company_report with report_type
    "applied_for_ids_detailed" for each company instead.

    Args:
        response_format: "json" (default) returns rows as objects; "csv" returns
            the smaller CSV rendering as a string under the csv key.
    """
    try:
        request = AppliedForIdsReportRequest.parse(response_format=response_format)
    except ValueError as e:
        return {"error": True, "detail": str(e)}
    return await request.response_format.fetch(ctx, request.path)


def register(mcp: FastMCP, *, read_only: bool = False) -> None:
    # Notifications
    add_annotated_tool(mcp, list_notifications)
    add_annotated_tool(mcp, get_notification)
    # Communications
    add_annotated_tool(mcp, list_communications)
    add_annotated_tool(mcp, get_communication)
    # Usage
    add_annotated_tool(mcp, list_usage_summaries)
    add_annotated_tool(mcp, list_usage_records)
    # Integrations
    add_annotated_tool(mcp, list_integration_partners)
    add_annotated_tool(mcp, get_integration_partner)
    add_annotated_tool(mcp, list_integration_permissions)
    add_annotated_tool(mcp, get_integration_permission)
    add_annotated_tool(mcp, list_integration_accesses)
    # Accounting Integrations
    add_annotated_tool(mcp, list_accounting_integrations)
    add_annotated_tool(mcp, list_accounting_accounts)
    add_annotated_tool(mcp, get_accounting_mappings)
    add_annotated_tool(mcp, list_accounting_sync_attempts)
    # Company Groups
    add_annotated_tool(mcp, list_company_groups)
    add_annotated_tool(mcp, get_company_group)
    # Users
    add_annotated_tool(mcp, list_users)
    add_annotated_tool(mcp, get_user)
    # Addresses
    add_annotated_tool(mcp, validate_address)
    # Setups
    add_annotated_tool(mcp, list_setups)
    add_annotated_tool(mcp, get_setup)
    # Requirements
    add_annotated_tool(mcp, list_requirements)
    add_annotated_tool(mcp, get_requirement)
    # Reports
    add_annotated_tool(mcp, get_applied_for_ids_report)
    if not read_only:
        add_annotated_tool(mcp, create_communication)
        add_annotated_tool(mcp, authorize_integration_partner)
        add_annotated_tool(mcp, refresh_accounting_accounts)
        add_annotated_tool(mcp, update_accounting_mappings)
        add_annotated_tool(mcp, toggle_accounting_mappings)
        add_annotated_tool(mcp, sync_accounting)
        add_annotated_tool(mcp, create_company_group)
        add_annotated_tool(mcp, update_company_group)
        add_annotated_tool(mcp, delete_company_group)
