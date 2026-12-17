"""Company tools for the Check API."""

from __future__ import annotations

from typing import Literal

from fastmcp import FastMCP

from mcp_server_check.annotations import add_annotated_tool
from mcp_server_check.recovery import recoverable
from mcp_server_check.reports import ReportRequest
from mcp_server_check.types import Address
from mcp_server_check.helpers import (
    Ctx,
    api_path,
    build_body,
    build_params,
    check_api_get,
    check_api_list,
    check_api_patch,
    check_api_post,
    check_api_put,
    merge_metadata_filter_params,
)


async def list_companies(
    ctx: Ctx,
    limit: int | None = None,
    active: bool | None = None,
    ids: list[str] | None = None,
    cursor: str | None = None,
    implementation_status: Literal["needs_attention", "in_review", "completed"]
    | None = None,
    metadata: dict[str, str] | None = None,
) -> dict:
    """List companies in your Check account.

    To find a company by name, use search_companies: this list has no name
    filter, and paging through every company one page at a time takes
    longer than a code-mode program may run.

    Args:
        limit: Maximum number of results to return (default 25, max 25; a
            larger value still returns 25).
        active: Filter by active status.
        ids: Filter to specific company IDs.
        cursor: Pagination cursor from a previous response.
        implementation_status: Filter by implementation status — "needs_attention",
            "in_review", or "completed".
        metadata: Return only companies whose metadata contains every given key and value
            (for example {"external_id": "123"}). Multiple keys are combined with AND.
    """
    return await check_api_list(
        ctx,
        api_path("companies"),
        params=merge_metadata_filter_params(
            build_params(
                limit=limit,
                active=active,
                ids=ids,
                cursor=cursor,
                implementation_status=implementation_status,
            ),
            metadata,
        ),
    )


async def search_companies(
    ctx: Ctx,
    query: str,
    limit: int | None = None,
    cursor: str | None = None,
) -> dict:
    """Search companies by name.

    Searches across legal name, trade name, and company ID using
    case-insensitive matching. A company's legal name and trade name can
    differ ("Viviana MD LLC" trading as "Viviana Wellness"), so when the
    first search misses, try the other name the user might mean, and offer
    the closest match to either rather than the first result.

    This searches the partner's companies, so the partner's own name is not
    a company here: a user who names their own platform means the partner
    you are assisting, not an employer to look up.

    Results carry only id, legal_name, and trade_name. Anything else about
    the company (pay_frequency, onboard status, address) needs get_company
    on the returned id; in code mode, chain it in the same program.

    Args:
        query: Text to match against company legal name, trade name, or ID.
        limit: Maximum number of results to return.
        cursor: Pagination cursor from a previous response.
    """
    return await check_api_list(
        ctx,
        api_path("companies", "search"),
        params=build_params(term=query, limit=limit, cursor=cursor),
    )


async def get_company(ctx: Ctx, company_id: str) -> dict:
    """Get details for a specific company.

    The company object has no termination field. `active` is not it: a
    terminated company can still show active, so never tell a user a company
    is not terminated because active is true. Termination is a separate
    record that this tool does not return; if the user says the company is
    terminated, or a payroll action fails with company_terminated_error, take
    that as the fact and do not argue from this object. `in_good_standing`,
    `onboard`, and `implementation` describe setup and funding standing, not
    termination.

    Args:
        company_id: The Check company ID (e.g. "com_xxxxx").
    """
    return await check_api_get(ctx, api_path("companies", company_id))


async def create_company(
    ctx: Ctx,
    legal_name: str,
    trade_name: str | None = None,
    other_business_name: str | None = None,
    business_type: Literal[
        "sole_proprietorship",
        "partnership",
        "c_corporation",
        "s_corporation",
        "llc",
        "government_entity",
    ]
    | None = None,
    industry_type: str | None = None,
    website: str | None = None,
    email: str | None = None,
    phone: str | None = None,
    address: Address | None = None,
    pay_frequency: Literal[
        "weekly", "biweekly", "semimonthly", "monthly", "quarterly", "annually"
    ]
    | None = None,
    start_date: str | None = None,
    credit_limit: str | None = None,
    metadata: dict | None = None,
    idempotency_key: str | None = None,
) -> dict:
    """Create a new company.

    Args:
        legal_name: The legal name of the company.
        trade_name: Trade name (DBA) of the company.
        other_business_name: Other business name used by the company.
        business_type: One of "sole_proprietorship", "partnership", "c_corporation",
            "s_corporation", "llc", or "government_entity".
        industry_type: Industry classification (e.g. "health_care", "restaurant",
            "financial_services", "general_construction_or_general_contracting", etc.).
        website: Company website URL.
        email: Email of the payroll department or administrator.
        phone: Company phone number.
        address: Address with keys: line1, line2, city, state, postal_code, country.
        pay_frequency: Default pay frequency — "weekly", "biweekly", "semimonthly",
            "monthly", "quarterly", or "annually".
        start_date: Date matching first payday using Check (YYYY-MM-DD).
        credit_limit: Weekly company credit limit as a fixed-point decimal string
            (e.g. "125000.00"). Must be between "0.01" and "1500000.00" inclusive.
            Cannot be cleared with null once set. Setting the limit is allowed only
            for partners Check has enabled for credit-limit writes; others receive
            a validation error on this field.
        metadata: Arbitrary key-value object stored on the company.
        idempotency_key: Sent as the X-Idempotency-Key header to make retries safe.
    """
    return await check_api_post(
        ctx,
        api_path("companies"),
        data=build_body(
            {"legal_name": legal_name},
            trade_name=trade_name,
            other_business_name=other_business_name,
            business_type=business_type,
            industry_type=industry_type,
            website=website,
            email=email,
            phone=phone,
            address=address,
            pay_frequency=pay_frequency,
            start_date=start_date,
            credit_limit=credit_limit,
            metadata=metadata,
        ),
        headers={"X-Idempotency-Key": idempotency_key} if idempotency_key else None,
    )


async def update_company(
    ctx: Ctx,
    company_id: str,
    legal_name: str | None = None,
    trade_name: str | None = None,
    other_business_name: str | None = None,
    business_type: Literal[
        "sole_proprietorship",
        "partnership",
        "c_corporation",
        "s_corporation",
        "llc",
        "government_entity",
    ]
    | None = None,
    industry_type: str | None = None,
    website: str | None = None,
    email: str | None = None,
    phone: str | None = None,
    address: Address | None = None,
    principal_place_of_business: str | None = None,
    pay_frequency: Literal[
        "weekly", "biweekly", "semimonthly", "monthly", "quarterly", "annually"
    ]
    | None = None,
    processing_period: Literal["four_day", "three_day", "two_day", "one_day"]
    | None = None,
    start_date: str | None = None,
    credit_limit: str | None = None,
    metadata: dict | None = None,
    default_bank_account: str | None = None,
) -> dict:
    """Update an existing company.

    Args:
        company_id: The Check company ID.
        legal_name: The legal name of the company.
        trade_name: Trade name (DBA) of the company.
        other_business_name: Other business name used by the company.
        business_type: One of "sole_proprietorship", "partnership", "c_corporation",
            "s_corporation", "llc", or "government_entity".
        industry_type: Industry classification.
        website: Company website URL.
        email: Email of the payroll department or administrator.
        phone: Company phone number.
        address: Address with keys: line1, line2, city, state, postal_code, country.
        principal_place_of_business: Workplace ID whose address prints on paystubs.
        pay_frequency: Default pay frequency — "weekly", "biweekly", "semimonthly",
            "monthly", "quarterly", or "annually".
        processing_period: Processing period — "four_day", "three_day", "two_day",
            or "one_day".
        start_date: Date the company will start using Check (YYYY-MM-DD).
        credit_limit: Weekly company credit limit as a fixed-point decimal string
            (e.g. "125000.00"). Must be between "0.01" and "1500000.00" inclusive.
            Cannot be cleared with null once set. Setting the limit is allowed only
            for partners Check has enabled for credit-limit writes; others receive
            a validation error on this field.
        metadata: Arbitrary key-value object stored on the company.
        default_bank_account: ID of the company's default bank account.
    """
    return await check_api_patch(
        ctx,
        api_path("companies", company_id),
        data=build_body(
            {},
            legal_name=legal_name,
            trade_name=trade_name,
            other_business_name=other_business_name,
            business_type=business_type,
            industry_type=industry_type,
            website=website,
            email=email,
            phone=phone,
            address=address,
            principal_place_of_business=principal_place_of_business,
            pay_frequency=pay_frequency,
            processing_period=processing_period,
            start_date=start_date,
            credit_limit=credit_limit,
            metadata=metadata,
            default_bank_account=default_bank_account,
        ),
    )


async def onboard_company(
    ctx: Ctx,
    company_id: str,
    signatory: str | None = None,
    signer_name: str | None = None,
    signer_title: str | None = None,
    email: str | None = None,
    field_permissions: dict[str, str] | None = None,
) -> dict:
    """Mint an onboarding link for a company.

    The API requires a signer for the link: pass either `signatory` (an
    existing signatory ID from list_signatories) or all three of
    `signer_name`, `signer_title`, and `email`, never both. Existing
    signatories on the company are not picked up automatically.

    Args:
        company_id: The Check company ID.
        signatory: ID of an existing signatory (sig_xxxxx) who will sign in
            the onboarding flow. Find one with list_signatories.
        signer_name: Full name of the signer, when not passing `signatory`.
        signer_title: Signer's title with the company (e.g. "Officer"), when
            not passing `signatory`.
        email: Signer's email address, when not passing `signatory`.
        field_permissions: Optional map of lockable fields to access levels for
            the minted onboard link. Keys must be one of "company:legal_name",
            "company:trade_name", "company:address", "company:phone", or
            "company_tax_param:federal_ein"; values are "read", "read_if_present",
            or "read_write" ("read_write" is a no-op; "read_if_present" locks
            only when the company already has a value for that field). Omitted
            fields remain editable in the embedded flow.
    """
    return await check_api_post(
        ctx,
        api_path("companies", company_id, "onboard"),
        data=build_body(
            {},
            signatory=signatory,
            signer_name=signer_name,
            signer_title=signer_title,
            email=email,
            field_permissions=field_permissions,
        ),
    )


async def get_company_paydays(
    ctx: Ctx,
    company_id: str,
    start_date: str | None = None,
    limit: int | None = 30,
    processing_period: Literal["four_day", "three_day", "two_day", "one_day"]
    | None = None,
    funding_payment_method: Literal["ach", "wire", "wire_drawdown", "square_banking"]
    | None = None,
) -> dict:
    """List the days a company could pay on, each with its approval deadline.

    These are eligible paydays (every banking day), not the company's
    scheduled payroll runs. To find when the next payroll runs, use
    get_pay_schedule_paydays for the company's pay schedule (list_pay_schedules
    finds it), or list_payrolls for payrolls already created. Use this tool to
    see which dates an off-cycle payroll could use and the deadline for each.

    The API returns every eligible payday in the 365 days from ``start_date``
    (about 250 entries), so this tool keeps the first ``limit`` of them. When
    it drops some, ``results_omitted`` says how many and ``hint`` says how to
    continue. Approval deadlines reflect the ``funding_payment_method`` and
    ``processing_period`` you pass (the API defaults ``funding_payment_method``
    to ``ach`` when omitted).

    Args:
        company_id: The Check company ID.
        start_date: First day to list (YYYY-MM-DD). Defaults to today.
        limit: How many paydays to return, from start_date on. Default 30.
            Pass null for the full 365-day window.
        processing_period: Processing period — "four_day" (stored as
            "three_day"), "three_day", "two_day", or "one_day". Some funding
            methods require a specific period; the API returns a validation error
            when the pair is invalid.
        funding_payment_method: Quote approval deadlines for this funding
            method — "ach", "wire", "wire_drawdown" (company must be enrolled),
            or "square_banking" (Square only). Default on the API: "ach".
    """
    if limit is not None and limit < 1:
        raise ValueError(f"limit must be at least 1, or null for all, got {limit}")
    result = await check_api_get(
        ctx,
        api_path("companies", company_id, "paydays"),
        params=build_params(
            start=start_date,
            processing_period=processing_period,
            funding_payment_method=funding_payment_method,
        ),
    )
    results = result.get("results") if isinstance(result, dict) else None
    if limit is None or not isinstance(results, list) or len(results) <= limit:
        return result
    kept = results[:limit]
    # The API's next link starts a year after start_date, so following it
    # would skip the paydays dropped here.
    trimmed = {k: v for k, v in result.items() if k not in ("next", "previous")}
    trimmed["results"] = kept
    trimmed["results_omitted"] = len(results) - limit
    last = kept[-1].get("payday") if isinstance(kept[-1], dict) else None
    trimmed["hint"] = (
        f"Showing the first {limit} of {len(results)} eligible paydays. "
        + (
            f"Call again with start_date after {last} for later ones, or "
            if last
            else ""
        )
        + "pass a larger limit."
    )
    return trimmed


async def list_company_tax_deposits(
    ctx: Ctx,
    company: str,
    limit: int | None = None,
    cursor: str | None = None,
) -> dict:
    """List tax deposits for a company.

    Args:
        company: The Check company ID.
        limit: Maximum number of results to return.
        cursor: Pagination cursor.
    """
    return await check_api_list(
        ctx,
        api_path("companies", company, "tax_deposits"),
        params=build_params(limit=limit, cursor=cursor),
    )


async def get_company_benefit_aggregations(
    ctx: Ctx,
    company_id: str,
    start_date: str | None = None,
    end_date: str | None = None,
) -> dict:
    """Get benefit aggregations for a company.

    Args:
        company_id: The Check company ID.
        start_date: Start of date range (YYYY-MM-DD).
        end_date: End of date range (YYYY-MM-DD).
    """
    return await check_api_get(
        ctx,
        api_path("companies", company_id, "benefit_aggregations"),
        params=build_params(start=start_date, end=end_date),
    )


async def get_company_funding_wire_details(ctx: Ctx, company_id: str) -> dict:
    """Get wire routing details for funding a company through Check.

    Returns Check's debit-blocked receiving account (account number, routing
    number, bank name, account name, and account address). The first successful
    call may create the company's persistent receiving route.

    Args:
        company_id: The Check company ID (for example, "com_xxxxx").
    """
    return await check_api_get(
        ctx,
        api_path("companies", company_id, "funding_wire_details"),
    )


# --- Reports ---


@recoverable(ReportRequest.recover)
async def get_company_report(
    ctx: Ctx,
    company_id: str,
    report_type: Literal[
        "payroll_journal",
        "payroll_summary",
        "tax_liabilities",
        "contractor_payments",
        "child_support_payments",
        "w4_exemption_status",
        "applied_for_ids_detailed",
        "w2_preview",
    ],
    start_date: str | None = None,
    end_date: str | None = None,
    year: str | None = None,
    payroll: list[str] | None = None,
    include_contractor_id: bool | None = None,
    response_format: Literal["json", "csv"] = "json",
) -> dict:
    """Get a report for a company.

    Args:
        company_id: The Check company ID.
        report_type: One of: "payroll_journal", "payroll_summary",
            "tax_liabilities", "contractor_payments", "child_support_payments",
            "w4_exemption_status", "applied_for_ids_detailed", "w2_preview".
        start_date: Report start date (YYYY-MM-DD). Required for payroll_journal,
            payroll_summary, tax_liabilities, contractor_payments, and
            child_support_payments.
        end_date: Report end date (YYYY-MM-DD). Required for the same reports as start_date.
        year: Tax year (e.g. "2025"). Used by w2_preview and w4_exemption_status.
        payroll: Restrict payroll_journal, tax_liabilities, or
            contractor_payments to these payroll IDs. Much faster than a date
            range when you already know which payrolls you want. The other
            report types ignore it.
        include_contractor_id: For payroll_journal and payroll_summary reports,
            include the Contractor ID column in CSV output.
        response_format: "json" (default) returns the report rows as objects;
            "csv" returns the smaller CSV rendering as a string under the csv key.
    """
    try:
        request = ReportRequest.parse(
            company_id=company_id,
            report_type=report_type,
            response_format=response_format,
            start_date=start_date,
            end_date=end_date,
            year=year,
            payroll=payroll,
            include_contractor_id=include_contractor_id,
        )
    except ValueError as e:
        return {"error": True, "detail": str(e)}
    return await request.response_format.fetch(
        ctx, request.path, params=request.query_params
    )


# --- Federal EIN Verifications ---


async def list_federal_ein_verifications(
    ctx: Ctx, company: str, limit: int | None = None, cursor: str | None = None
) -> dict:
    """List federal EIN verifications for a company.

    Args:
        company: The Check company ID.
        limit: Maximum number of results to return.
        cursor: Pagination cursor.
    """
    return await check_api_list(
        ctx,
        api_path("companies", company, "federal_ein_verifications"),
        params=build_params(limit=limit, cursor=cursor),
    )


async def get_federal_ein_verification(
    ctx: Ctx, company_id: str, verification_id: str
) -> dict:
    """Get a specific federal EIN verification.

    Args:
        company_id: The Check company ID.
        verification_id: The verification ID.
    """
    return await check_api_get(
        ctx,
        api_path(
            "companies",
            company_id,
            "federal_ein_verifications",
            verification_id,
        ),
    )


# --- Signatories ---


async def list_signatories(
    ctx: Ctx, company: str, limit: int | None = None, cursor: str | None = None
) -> dict:
    """List signatories for a company.

    Args:
        company: The Check company ID.
        limit: Maximum number of results to return.
        cursor: Pagination cursor.
    """
    return await check_api_list(
        ctx,
        api_path("companies", company, "signatories"),
        params=build_params(limit=limit, cursor=cursor),
    )


async def create_signatory(
    ctx: Ctx,
    company_id: str,
    first_name: str,
    last_name: str,
    title: str,
    email: str,
    middle_name: str | None = None,
    idempotency_key: str | None = None,
) -> dict:
    """Create a signatory for a company.

    Args:
        company_id: The Check company ID.
        first_name: Signatory's first name.
        last_name: Signatory's last name.
        title: Title representing the signer's relationship to the company
            (e.g. "Officer", "Manager").
        email: Signatory's email address.
        middle_name: Signatory's middle name.
        idempotency_key: Sent as the X-Idempotency-Key header to make retries safe.
    """
    return await check_api_post(
        ctx,
        api_path("companies", company_id, "signatories"),
        data=build_body(
            {
                "first_name": first_name,
                "last_name": last_name,
                "title": title,
                "email": email,
            },
            middle_name=middle_name,
        ),
        headers={"X-Idempotency-Key": idempotency_key} if idempotency_key else None,
    )


# --- Enrollment Profile ---


async def get_enrollment_profile(ctx: Ctx, company_id: str) -> dict:
    """Get the enrollment profile for a company.

    Args:
        company_id: The Check company ID.
    """
    return await check_api_get(
        ctx, api_path("companies", company_id, "enrollment_profile")
    )


async def get_company_wire_drawdown_enrollment(ctx: Ctx, company_id: str) -> dict:
    """Get a company's wire drawdown enrollment for partner API access.

    Returns enrollment status, Check's wire receiving account when available,
    the company's wire drawdown bank account ID (fetch full bank details from
    the bank accounts API), and authorization metadata. Status is one of
    not_started, draft, account_details_available, or authorized.

    Args:
        company_id: The Check company ID (e.g. "com_xxxxx").
    """
    return await check_api_get(
        ctx, api_path("companies", company_id, "wire_drawdown_enrollment")
    )


async def create_enrollment_profile(
    ctx: Ctx,
    company_id: str,
    employee_count: int | None = None,
    contractor_count: int | None = None,
    pay_period_amount: str | None = None,
    previous_payroll_provider: str | None = None,
    previous_payroll_provider_other: str | None = None,
    first_payroll: bool | None = None,
    first_payroll_of_year: bool | None = None,
    user_since: str | None = None,
    expected_first_payday: str | None = None,
    approved_for_payment_processing: bool | None = None,
    existing_payroll_customer_processing_period: Literal[
        "four_day", "three_day", "two_day", "one_day"
    ]
    | None = None,
    average_monthly_revenue: float | None = None,
    earliest_known_revenue: str | None = None,
    months_on_previous_payroll_provider: int | None = None,
    social_media: list[str] | None = None,
    products_actively_used: list[
        Literal["timetracking", "payments", "scheduling", "tax_services"]
    ]
    | None = None,
    account_contacts: list[str] | None = None,
    fraud_score: float | None = None,
    predicted_fraud: bool | None = None,
    paying_user: bool | None = None,
    missed_payments_count: int | None = None,
    payroll_history_access_method: Literal[
        "authorized_access_to_previous_provider",
        "provided_credentials",
        "provided_reports",
        "provided_previous_payroll_provider_account_id",
        "other",
    ]
    | None = None,
    implementation_services_submission_comment: str | None = None,
) -> dict:
    """Create the enrollment profile for a company.

    Args:
        company_id: The Check company ID.
        employee_count: Number of W2 employees.
        contractor_count: Number of 1099 contractors.
        pay_period_amount: Estimated total pay per period (e.g. "50000.00").
        previous_payroll_provider: Previous provider (e.g. "gusto", "adp_run", "manual").
        previous_payroll_provider_other: Custom label if provider not in enum.
        first_payroll: Whether the company has ever paid people before.
        first_payroll_of_year: Whether this is the first payroll of the calendar year.
        user_since: Date company joined your platform (YYYY-MM-DD).
        expected_first_payday: Expected first payday on Check (YYYY-MM-DD).
        approved_for_payment_processing: Whether approved for payment processing.
        existing_payroll_customer_processing_period: Current processing period —
            "four_day", "three_day", "two_day", or "one_day".
        average_monthly_revenue: Average monthly revenue.
        earliest_known_revenue: Earliest revenue date (YYYY-MM-DD).
        months_on_previous_payroll_provider: Months using previous provider.
        social_media: List of social media URLs.
        products_actively_used: Products used — "timetracking", "payments",
            "scheduling", or "tax_services".
        account_contacts: Partner employee emails associated with the company.
        fraud_score: Fraud risk value between 0 and 100.
        predicted_fraud: Whether company is predicted fraudulent.
        paying_user: Whether company pays your platform for services.
        missed_payments_count: Number of failed payments to your platform.
        payroll_history_access_method: One of "authorized_access_to_previous_provider",
            "provided_credentials", "provided_reports",
            "provided_previous_payroll_provider_account_id", or "other".
        implementation_services_submission_comment: Optional comment for submission.
    """
    return await check_api_put(
        ctx,
        api_path("companies", company_id, "enrollment_profile"),
        data=build_body(
            {},
            employee_count=employee_count,
            contractor_count=contractor_count,
            pay_period_amount=pay_period_amount,
            previous_payroll_provider=previous_payroll_provider,
            previous_payroll_provider_other=previous_payroll_provider_other,
            first_payroll=first_payroll,
            first_payroll_of_year=first_payroll_of_year,
            user_since=user_since,
            expected_first_payday=expected_first_payday,
            approved_for_payment_processing=approved_for_payment_processing,
            existing_payroll_customer_processing_period=existing_payroll_customer_processing_period,
            average_monthly_revenue=average_monthly_revenue,
            earliest_known_revenue=earliest_known_revenue,
            months_on_previous_payroll_provider=months_on_previous_payroll_provider,
            social_media=social_media,
            products_actively_used=products_actively_used,
            account_contacts=account_contacts,
            fraud_score=fraud_score,
            predicted_fraud=predicted_fraud,
            paying_user=paying_user,
            missed_payments_count=missed_payments_count,
            payroll_history_access_method=payroll_history_access_method,
            implementation_services_submission_comment=implementation_services_submission_comment,
        ),
    )


async def update_enrollment_profile(
    ctx: Ctx,
    company_id: str,
    employee_count: int | None = None,
    contractor_count: int | None = None,
    pay_period_amount: str | None = None,
    previous_payroll_provider: str | None = None,
    previous_payroll_provider_other: str | None = None,
    first_payroll: bool | None = None,
    first_payroll_of_year: bool | None = None,
    user_since: str | None = None,
    expected_first_payday: str | None = None,
    approved_for_payment_processing: bool | None = None,
    existing_payroll_customer_processing_period: Literal[
        "four_day", "three_day", "two_day", "one_day"
    ]
    | None = None,
    average_monthly_revenue: float | None = None,
    earliest_known_revenue: str | None = None,
    months_on_previous_payroll_provider: int | None = None,
    social_media: list[str] | None = None,
    products_actively_used: list[
        Literal["timetracking", "payments", "scheduling", "tax_services"]
    ]
    | None = None,
    account_contacts: list[str] | None = None,
    fraud_score: float | None = None,
    predicted_fraud: bool | None = None,
    paying_user: bool | None = None,
    missed_payments_count: int | None = None,
    payroll_history_access_method: Literal[
        "authorized_access_to_previous_provider",
        "provided_credentials",
        "provided_reports",
        "provided_previous_payroll_provider_account_id",
        "other",
    ]
    | None = None,
    implementation_services_submission_comment: str | None = None,
) -> dict:
    """Update the enrollment profile for a company.

    Args:
        company_id: The Check company ID.
        employee_count: Number of W2 employees.
        contractor_count: Number of 1099 contractors.
        pay_period_amount: Estimated total pay per period.
        previous_payroll_provider: Previous provider name.
        previous_payroll_provider_other: Custom label if provider not in enum.
        first_payroll: Whether the company has ever paid people before.
        first_payroll_of_year: Whether this is the first payroll of the calendar year.
        user_since: Date company joined your platform (YYYY-MM-DD).
        expected_first_payday: Expected first payday on Check (YYYY-MM-DD).
        approved_for_payment_processing: Whether approved for payment processing.
        existing_payroll_customer_processing_period: Current processing period.
        average_monthly_revenue: Average monthly revenue.
        earliest_known_revenue: Earliest revenue date (YYYY-MM-DD).
        months_on_previous_payroll_provider: Months using previous provider.
        social_media: List of social media URLs.
        products_actively_used: Products used — "timetracking", "payments",
            "scheduling", or "tax_services".
        account_contacts: Partner employee emails.
        fraud_score: Fraud risk value between 0 and 100.
        predicted_fraud: Whether company is predicted fraudulent.
        paying_user: Whether company pays your platform for services.
        missed_payments_count: Number of failed payments.
        payroll_history_access_method: One of "authorized_access_to_previous_provider",
            "provided_credentials", "provided_reports",
            "provided_previous_payroll_provider_account_id", or "other".
        implementation_services_submission_comment: Optional comment.
    """
    return await check_api_patch(
        ctx,
        api_path("companies", company_id, "enrollment_profile"),
        data=build_body(
            {},
            employee_count=employee_count,
            contractor_count=contractor_count,
            pay_period_amount=pay_period_amount,
            previous_payroll_provider=previous_payroll_provider,
            previous_payroll_provider_other=previous_payroll_provider_other,
            first_payroll=first_payroll,
            first_payroll_of_year=first_payroll_of_year,
            user_since=user_since,
            expected_first_payday=expected_first_payday,
            approved_for_payment_processing=approved_for_payment_processing,
            existing_payroll_customer_processing_period=existing_payroll_customer_processing_period,
            average_monthly_revenue=average_monthly_revenue,
            earliest_known_revenue=earliest_known_revenue,
            months_on_previous_payroll_provider=months_on_previous_payroll_provider,
            social_media=social_media,
            products_actively_used=products_actively_used,
            account_contacts=account_contacts,
            fraud_score=fraud_score,
            predicted_fraud=predicted_fraud,
            paying_user=paying_user,
            missed_payments_count=missed_payments_count,
            payroll_history_access_method=payroll_history_access_method,
            implementation_services_submission_comment=implementation_services_submission_comment,
        ),
    )


# --- Implementation ---


async def start_implementation(ctx: Ctx, company_id: str) -> dict:
    """Start implementation for a company.

    Args:
        company_id: The Check company ID.
    """
    return await check_api_post(
        ctx, api_path("companies", company_id, "start_implementation")
    )


async def cancel_implementation(ctx: Ctx, company_id: str) -> dict:
    """Cancel implementation for a company.

    Args:
        company_id: The Check company ID.
    """
    return await check_api_post(
        ctx, api_path("companies", company_id, "cancel_implementation")
    )


async def request_embedded_setup(ctx: Ctx, company_id: str) -> dict:
    """Request embedded setup for a company.

    Args:
        company_id: The Check company ID.
    """
    return await check_api_post(
        ctx, api_path("companies", company_id, "request_embedded_setup")
    )


# --- Sandbox simulation: tax statements ---


async def simulate_publish_employee_tax_statements(ctx: Ctx, company_id: str) -> dict:
    """Publish a company's draft employee tax statements (W-2s) in the sandbox.

    Sandbox only. Starts the publish workflow for every draft employee tax
    statement the company has for the current tax statement season, with
    mailing skipped, and returns ``{"success": true}``. Publishing runs in the
    background: list_employee_tax_statements shows each statement's
    ``published_at`` once it lands, and its W-2 then appears under
    list_employee_tax_documents. Fails with a validation error when the
    company has no draft statements for the season. To publish one statement
    instead, use simulate_publish_employee_tax_statement with its ``ets_`` ID.

    Args:
        company_id: The Check company ID (e.g. "com_xxxxx").
    """
    return await check_api_post(
        ctx,
        api_path(
            "companies",
            company_id,
            "simulate",
            "publish_employee_tax_statements",
        ),
    )


async def simulate_unpublish_employee_tax_statements(ctx: Ctx, company_id: str) -> dict:
    """Revert a company's published employee tax statements (W-2s) to draft.

    Sandbox only. Unpublishes every employee tax statement the company has
    published for the current tax statement season, removing their W-2
    documents, so the publish flow can be exercised again. Returns
    ``{"success": true}``, or a validation error when nothing is published.

    Args:
        company_id: The Check company ID (e.g. "com_xxxxx").
    """
    return await check_api_post(
        ctx,
        api_path(
            "companies",
            company_id,
            "simulate",
            "unpublish_employee_tax_statements",
        ),
    )


async def simulate_publish_contractor_tax_statements(ctx: Ctx, company_id: str) -> dict:
    """Publish a company's draft contractor tax statements (1099s) in the sandbox.

    Sandbox only. Starts the publish workflow for every draft contractor tax
    statement the company has for the current tax statement season and
    returns ``{"success": true}``. Publishing runs in the background: check
    list_contractor_tax_statements for ``published_at``. Fails with a
    validation error when the company has nothing publishable, and 404s for
    partners without contractor tax statements enabled. To publish one
    statement instead, use simulate_publish_contractor_tax_statement.

    Args:
        company_id: The Check company ID (e.g. "com_xxxxx").
    """
    return await check_api_post(
        ctx,
        api_path(
            "companies",
            company_id,
            "simulate",
            "publish_contractor_tax_statements",
        ),
    )


async def simulate_unpublish_contractor_tax_statements(
    ctx: Ctx, company_id: str
) -> dict:
    """Revert a company's published contractor tax statements (1099s) to draft.

    Sandbox only. Unpublishes every contractor tax statement the company has
    published for the current tax statement season. Returns
    ``{"success": true}``, a validation error when nothing is published, or
    404 for partners without contractor tax statements enabled.

    Args:
        company_id: The Check company ID (e.g. "com_xxxxx").
    """
    return await check_api_post(
        ctx,
        api_path(
            "companies",
            company_id,
            "simulate",
            "unpublish_contractor_tax_statements",
        ),
    )


def register(mcp: FastMCP, *, read_only: bool = False) -> None:
    add_annotated_tool(mcp, list_companies)
    add_annotated_tool(mcp, search_companies)
    add_annotated_tool(mcp, get_company)
    add_annotated_tool(mcp, get_company_paydays)
    add_annotated_tool(mcp, list_company_tax_deposits)
    add_annotated_tool(mcp, get_company_benefit_aggregations)
    add_annotated_tool(mcp, get_company_funding_wire_details)
    add_annotated_tool(mcp, get_company_report)
    add_annotated_tool(mcp, list_federal_ein_verifications)
    add_annotated_tool(mcp, get_federal_ein_verification)
    add_annotated_tool(mcp, list_signatories)
    add_annotated_tool(mcp, get_enrollment_profile)
    add_annotated_tool(mcp, get_company_wire_drawdown_enrollment)
    if not read_only:
        add_annotated_tool(mcp, create_company)
        add_annotated_tool(mcp, update_company)
        add_annotated_tool(mcp, onboard_company)
        add_annotated_tool(mcp, create_signatory)
        add_annotated_tool(mcp, create_enrollment_profile)
        add_annotated_tool(mcp, update_enrollment_profile)
        add_annotated_tool(mcp, start_implementation)
        add_annotated_tool(mcp, cancel_implementation)
        add_annotated_tool(mcp, request_embedded_setup)
        add_annotated_tool(mcp, simulate_publish_employee_tax_statements)
        add_annotated_tool(mcp, simulate_unpublish_employee_tax_statements)
        add_annotated_tool(mcp, simulate_publish_contractor_tax_statements)
        add_annotated_tool(mcp, simulate_unpublish_contractor_tax_statements)
