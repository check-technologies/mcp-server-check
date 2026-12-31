"""Shared helpers for the Check MCP server."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from contextvars import ContextVar
from dataclasses import dataclass, field
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from importlib.metadata import PackageNotFoundError, version
from io import BytesIO
from urllib.parse import parse_qs, unquote, urlparse

import httpx
from fastmcp import Context

from mcp_server_check.recovery import Failure

try:
    _VERSION = version("mcp-server-check")
except PackageNotFoundError:
    _VERSION = "dev"

_USER_AGENT = f"mcp-server-check/{_VERSION}"
_API_PATH_TOKEN = object()


class ApiPath(str):
    """An absolute Check API path validated and created by :func:`api_path`."""

    def __new__(cls, value: str, *, _token: object | None = None) -> ApiPath:
        if _token is not _API_PATH_TOKEN:
            raise TypeError("ApiPath values must be created with api_path().")
        return super().__new__(cls, value)


def _fully_unquote(value: str) -> str:
    """Decode nested percent escapes so path checks cannot be bypassed."""
    decoded = value
    for _ in range(len(value) + 1):
        next_value = unquote(decoded)
        if next_value == decoded:
            return decoded
        decoded = next_value
    return decoded


def _validate_api_segment(position: int, value: str) -> None:
    """Require a path value to remain exactly one segment after decoding."""
    decoded = _fully_unquote(value)
    if (
        not value
        or any(char in decoded for char in "/\\?#")
        or decoded in {".", ".."}
        or any(ord(char) < 32 or ord(char) == 127 for char in decoded)
    ):
        raise ValueError(
            f"Check API path segment {position} must be exactly one URL segment."
        )


def api_path(*segments: str) -> ApiPath:
    """Build an absolute Check API path from individually validated segments."""
    for position, segment in enumerate(segments, 1):
        _validate_api_segment(position, segment)
    path = "/" + "/".join(segments)
    _validate_api_path(path)
    return ApiPath(path, _token=_API_PATH_TOKEN)


def _validate_api_path(path: str) -> None:
    """Reject paths that could be normalized or interpreted as another route."""
    decoded = _fully_unquote(path)
    if (
        not path.startswith("/")
        or path.startswith("//")
        or any(char in decoded for char in "\\?#")
        or any(segment in {".", ".."} for segment in decoded.split("/"))
        or any(ord(char) < 32 or ord(char) == 127 for char in decoded)
    ):
        raise ValueError("Check API path must be an absolute, traversal-free path.")


@dataclass
class CheckContext:
    client: httpx.AsyncClient
    base_url: str
    token_resolver: Callable[[], str] | None = field(default=None, repr=False)
    user_agent: str = field(default_factory=lambda: _USER_AGENT)


Ctx = Context

# Default max results for list endpoints to avoid blowing context windows.
DEFAULT_LIST_LIMIT = 10

# True while the code-mode runner is serving a program's tool call. A list
# page a program fetches stays inside the sandbox, where the program filters
# it and only its final value reaches the model, so check_api_list returns
# full records there instead of the summaries below; otherwise a program
# lists records and then calls get_* once per record for the fields the
# summary dropped. The plain tool path and the CLI never set it.
code_mode_full_records: ContextVar[bool] = ContextVar(
    "code_mode_full_records", default=False
)

# Fields to keep in summary mode per entity type (by ID prefix or path hint).
# When a list response contains many records, only these fields are returned
# unless the caller explicitly requests full details.
_SUMMARY_FIELDS: dict[str, Sequence[str]] = {
    "com_": (
        "id",
        "legal_name",
        "trade_name",
        "pay_frequency",
        "onboard",
        "implementation",
    ),
    "emp_": (
        "id",
        "company",
        "first_name",
        "last_name",
        "email",
        "status",
        "start_date",
    ),
    "ctr_": (
        "id",
        "company",
        "first_name",
        "last_name",
        "business_name",
        "type",
        "status",
    ),
    "pay_": (
        "id",
        "status",
        "payday",
        "period_start",
        "period_end",
        "type",
        "approval_status",
    ),
    "itm_": ("id", "employee", "payment_method", "status"),
    "pyt_": ("id", "status", "amount", "payment_method", "direction"),
    "bnk_": ("id", "institution_name", "subtype", "status", "last_four"),
    "wrk_": ("id", "name", "active", "address"),
    # Logs carry request/response bodies; keep the list view compact and let
    # get_log return the full record (headers, query params, bodies).
    "log_": (
        "id",
        "method",
        "path",
        "status_code",
        "created_at",
        "processing_duration",
    ),
    "ben_": (
        "id",
        "benefit",
        "description",
        "employee",
        "effective_start",
        "effective_end",
    ),
    "nps_": ("id", "employee", "contractor", "is_default"),
    "psc_": ("id", "name", "pay_frequency", "company"),
    "run_": (
        "id",
        "report",
        "format",
        "status",
        "company",
        "created_at",
        "completed_at",
    ),
    # Filings are prefixed "com_fil_". This entry must be matched before the
    # bare "com_" company entry — see _detect_entity_prefix for the longest-
    # prefix logic that makes that happen.
    "com_fil_": (
        "id",
        "company",
        "status",
        "period",
        "year",
        "name",
        "blocked_reasons",
    ),
    "flc_": (
        "id",
        "name",
        "form_type",
        "jurisdiction",
        "status",
        "applicability_rules",
    ),
}


def _detect_entity_prefix(results: list[dict]) -> str | None:
    """Detect the entity type prefix from the first result's ID.

    Returns the longest known ``_SUMMARY_FIELDS`` prefix that the ID starts
    with. Matching longest-first is essential for multi-segment prefixes like
    ``com_fil_`` (filings), which would otherwise collide with ``com_``
    (companies) and get summarized with the wrong field set.
    """
    if not results:
        return None
    first_id = results[0].get("id", "")
    if not isinstance(first_id, str):
        return None
    for prefix in sorted(_SUMMARY_FIELDS, key=len, reverse=True):
        if first_id.startswith(prefix):
            return prefix
    return None


def _summarize_record(record: dict, fields: Sequence[str]) -> dict:
    """Return only the specified fields from a record."""
    return {k: v for k, v in record.items() if k in fields}


def _summarize_results(results: list[dict]) -> list[dict]:
    """Return summary views of list results to reduce context size.

    If the entity type is recognized (by ID prefix), only key fields are kept.
    Unrecognized entities are returned as-is.
    """
    prefix = _detect_entity_prefix(results)
    if prefix and prefix in _SUMMARY_FIELDS:
        fields = _SUMMARY_FIELDS[prefix]
        return [_summarize_record(r, fields) for r in results]
    return results


def _extract_cursor(url: str | None) -> str | None:
    """Extract the cursor parameter from a Check API pagination URL."""
    if not url:
        return None
    parsed = urlparse(url)
    cursor_values = parse_qs(parsed.query).get("cursor")
    return cursor_values[0] if cursor_values else None


def _format_list_response(data: dict, *, summarize: bool = True) -> dict:
    """Normalize a paginated Check API response.

    Args:
        data: Raw API response dict with results, next, previous.
        summarize: If True, return only key fields per entity to save context.
    """
    results = data.get("results", [])
    formatted_results = _summarize_results(results) if summarize else results
    return {
        "results": formatted_results,
        "result_count": len(results),
        "next_cursor": _extract_cursor(data.get("next")),
        "previous_cursor": _extract_cursor(data.get("previous")),
    }


def with_next_cursor(data: dict) -> dict:
    """Add ``next_cursor`` to a paged response that keeps the API's raw shape.

    Some detail endpoints (``/company_tax_params/{id}``,
    ``/employee_tax_params/{id}``) page like list endpoints but are fetched
    with :func:`check_api_get` so their full records come through. Their
    ``next`` is a full URL whose ``cursor`` query value is what the API wants
    back; this pulls it out into ``next_cursor`` (``None`` on the last page)
    so callers page the same way they do with every list tool. ``next`` and
    ``previous`` stay in place. Error payloads pass through untouched.
    """
    if not isinstance(data, dict) or data.get("error"):
        return data
    return {**data, "next_cursor": _extract_cursor(data.get("next"))}


_INLINE_PAYROLL_LISTS = (
    ("items", "items_count"),
    ("contractor_payments", "contractor_payments_count"),
)


def shape_payroll(payroll: dict, *, include_items: bool = False) -> dict:
    """Replace a payroll's inlined ``items`` and ``contractor_payments`` with counts.

    The MCP sends no Check-Version header, so a key pinned before API version
    2025-01-01 gets every payroll item inlined on every payroll response (a
    single payroll with a few hundred items is about a megabyte). Later
    versions omit both lists unless the request asks with ``include_items`` /
    ``include_contractor_payments``.

    When ``include_items`` is false, each inlined list is removed and
    ``<field>_count`` records how many entries it held. A response that never
    carried the list is returned unchanged, with no count, so the caller can
    tell "omitted by the API" from "removed here". Error payloads and
    non-dict values pass through untouched.
    """
    if include_items or not isinstance(payroll, dict) or payroll.get("error"):
        return payroll
    shaped = dict(payroll)
    for name, count_field in _INLINE_PAYROLL_LISTS:
        value = shaped.get(name)
        if isinstance(value, list):
            del shaped[name]
            shaped[count_field] = len(value)
    return shaped


def payroll_write_params(
    items: list | None, contractor_payments: list | None
) -> dict | None:
    """Query params a payroll POST or PATCH needs to write inline lists.

    On API version 2025-01-01 and later, Check API drops ``items`` from a
    payroll write unless the request carries ``include_items=true``, and
    ``contractor_payments`` unless it carries
    ``include_contractor_payments=true``. Earlier versions write both either
    way and ignore the params.
    """
    return build_params(
        include_items=True if items is not None else None,
        include_contractor_payments=True if contractor_payments is not None else None,
    )


def shape_payroll_page(page: dict, *, include_items: bool = False) -> dict:
    """Apply :func:`shape_payroll` to every record of a payroll list page.

    A summarized page already lacks the inlined lists, so this matters for the
    full records code mode returns: a page of payrolls from a key pinned
    before API version 2025-01-01 would otherwise carry every item of every
    payroll. Error payloads pass through untouched.
    """
    results = page.get("results")
    if not isinstance(results, list):
        return page
    return {
        **page,
        "results": [shape_payroll(p, include_items=include_items) for p in results],
    }


def build_body(required: dict, **optional: object) -> dict:
    """Build a request body from required fields and optional keyword arguments.

    Required fields are included unconditionally. Optional keyword arguments
    are included only when their value is not ``None``.

    Example::

        build_body({"company": company}, trade_name=trade_name, email=email)
    """
    body: dict = dict(required)
    for key, val in optional.items():
        if val is not None:
            body[key] = val
    return body


def apply_clear_fields(
    body: dict,
    clear_fields: Sequence[str] | None,
    clearable: frozenset[str],
) -> None:
    """Add explicit nulls for requested fields after validating them."""
    if not clear_fields:
        return

    fields = set(clear_fields)
    invalid = sorted(fields - clearable)
    if invalid:
        raise ValueError(
            f"clear_fields cannot clear {', '.join(invalid)}. "
            f"Clearable fields: {', '.join(sorted(clearable))}."
        )

    conflicts = sorted(fields & body.keys())
    if conflicts:
        raise ValueError(
            f"Pass either a value or clear_fields for {', '.join(conflicts)}, not both."
        )

    for field_name in clear_fields:
        body[field_name] = None


def build_params(**kwargs: object) -> dict | None:
    """Build query parameters from keyword arguments, dropping ``None`` values.

    Booleans are lowercased (``True`` → ``"true"``). Lists are passed through so
    httpx serializes them as repeated params (``ids=a&ids=b``) — the convention
    the Check API uses for multi-value filters. All other values pass through.
    Returns ``None`` when no parameters remain (avoids sending an empty ``?``).

    Example::

        build_params(company=company, limit=limit, active=active, ids=ids)
    """
    params: dict = {}
    for key, val in kwargs.items():
        if val is None:
            continue
        if isinstance(val, bool):
            params[key] = str(val).lower()
        else:
            params[key] = val
    return params or None


def merge_metadata_filter_params(
    params: dict | None, metadata: dict[str, str] | None
) -> dict | None:
    """Add metadata[key]=value query params for list metadata filtering."""
    if not metadata:
        return params
    merged = dict(params or {})
    for key, value in metadata.items():
        merged[f"metadata[{key}]"] = value
    return merged


async def _check_api_request(
    ctx: Ctx,
    method: str,
    path: ApiPath,
    params: dict | None = None,
    data: dict | list | None = None,
    extra_headers: dict[str, str] | None = None,
    parse: Callable[[httpx.Response], dict] = lambda response: response.json(),
) -> dict:
    """Make a request to the Check API with shared error handling.

    parse turns a successful response into the tool result; the default decodes
    a JSON body. A 204 or an empty 200 body (the sandbox simulate actions on
    companies answer that way) becomes ``{"success": True}``.
    """
    if not isinstance(path, ApiPath):
        raise TypeError("Check API request paths must be created with api_path().")
    _validate_api_path(path)
    check_ctx = ctx.request_context.lifespan_context
    headers: dict[str, str] = {"User-Agent": check_ctx.user_agent}
    if extra_headers:
        headers.update(extra_headers)
    if check_ctx.token_resolver is not None:
        headers["Authorization"] = f"Bearer {check_ctx.token_resolver()}"
    try:
        response = await check_ctx.client.request(
            method, path, params=params, json=data, headers=headers or None
        )
        if response.is_redirect:
            return _unavailable(response)
        response.raise_for_status()
        if response.status_code == 204 or not response.content:
            return {"success": True}
        return parse(response)
    except httpx.HTTPStatusError as e:
        try:
            error_body = e.response.json()
        except Exception:
            error_body = e.response.text
        payload = {
            "error": True,
            "status_code": e.response.status_code,
            "detail": error_body,
        }
        if e.response.status_code == 429:
            retry_after = parse_retry_after(e.response.headers.get("retry-after"))
            if retry_after is not None:
                payload["retry_after_secs"] = retry_after
                payload["hint"] = rate_limit_hint(retry_after)
        return payload
    except httpx.TimeoutException as e:
        # Surfaced separately so callers can offer an asynchronous alternative
        # instead of reporting an opaque transport error.
        return {"error": True, Failure.TIMED_OUT.value: True, "detail": str(e)}
    except httpx.RequestError as e:
        # A dropped connection or similar. httpx often leaves the message
        # empty, so the class name stands in; transport_error lets code mode
        # retry a read without parsing the message.
        return {
            "error": True,
            "transport_error": type(e).__name__,
            "detail": str(e) or type(e).__name__,
        }


def parse_retry_after(value: str | None) -> float | None:
    """Seconds a Retry-After header asks to wait: delta-seconds or an HTTP date."""
    if not value:
        return None
    value = value.strip()
    try:
        return max(0.0, float(value))
    except ValueError:
        pass
    try:
        when = parsedate_to_datetime(value)
    except (TypeError, ValueError):
        return None
    if when.tzinfo is None:
        when = when.replace(tzinfo=timezone.utc)
    return max(0.0, (when - datetime.now(timezone.utc)).total_seconds())


def format_wait(seconds: float, *, minutes: bool = False) -> str:
    """A wait in seconds, with minutes past one minute or when asked.

    "1440 seconds (24 minutes)", "45 seconds", or with minutes=True
    "45 seconds (under a minute)".
    """
    whole = max(0, round(seconds))
    text = f"{whole} second{'' if whole == 1 else 's'}"
    if whole >= 60:
        count = round(whole / 60, 1)
        text += f" ({count:g} minute{'' if count == 1 else 's'})"
    elif minutes:
        text += " (under a minute)"
    return text


# A throttled call asked to wait at least this long has met the per-user
# request limit, not a momentary burst limit.
RATE_LIMIT_EXHAUSTED_SECS = 60.0


def rate_limit_hint(retry_after: float) -> str:
    """Advice for a throttled (429) call whose wait the API named."""
    if retry_after < RATE_LIMIT_EXHAUSTED_SECS:
        return (
            "The Check API throttled this call. Retry it after about "
            f"{format_wait(retry_after)}."
        )
    return (
        "The Check API rate limit for this user is exhausted. It accepts "
        f"requests again in about {format_wait(retry_after)}. Calls made "
        "before then are throttled too, so do not retry or repeat them until "
        "then; tell the user when the limit resets."
    )


def _unavailable(response: httpx.Response) -> dict:
    return {
        "error": True,
        Failure.UNAVAILABLE.value: True,
        "status_code": response.status_code,
        "detail": (
            f"The Check API redirected to {response.headers.get('location')} "
            "instead of answering: the route does not exist or this credential "
            "cannot call it."
        ),
    }


async def check_api_get(ctx: Ctx, path: ApiPath, params: dict | None = None) -> dict:
    """Make a GET request to the Check API."""
    return await _check_api_request(ctx, "GET", path, params=params)


async def check_api_get_csv(
    ctx: Ctx, path: ApiPath, params: dict | None = None
) -> dict:
    """Make a GET request for a CSV rendering, returned under the csv key."""
    return await _check_api_request(
        ctx,
        "GET",
        path,
        params=params,
        extra_headers={"Accept": "text/csv"},
        parse=_csv_body,
    )


def _csv_body(response: httpx.Response) -> dict:
    content_type = response.headers.get("content-type", "")
    if not content_type.startswith("text/csv"):
        return {
            "error": True,
            "detail": f"Expected a CSV response, got {content_type or 'no content type'}.",
        }
    return {"csv": response.text}


# Downloaded documents are returned as text so the model can read them; this
# bounds how much of one lands in its context. It sits under
# ResultBudgetMiddleware's default of 50,000 characters, with room for the
# JSON envelope and page markers: a document result over that budget is not a
# list, so the middleware would reject it whole instead of trimming it.
DOWNLOAD_TEXT_LIMIT = 40_000

_READABLE_DOWNLOADS = "PDF, CSV, plain text, or JSON"


async def check_api_download(ctx: Ctx, path: ApiPath) -> dict:
    """GET a document download and return it as text, by content type.

    The document download routes return the file itself, not JSON. A PDF comes
    back as its text layer, page by page; a CSV or plain-text file as-is; a
    JSON body (for example one carrying a URL) decoded. Text longer than
    ``DOWNLOAD_TEXT_LIMIT`` characters is cut, with ``truncated`` set and a
    ``note`` saying what was left out. Anything else is a structured error.
    """
    return await _check_api_request(ctx, "GET", path, parse=_download_body)


def _download_body(response: httpx.Response) -> dict:
    raw_type = response.headers.get("content-type", "")
    content_type = raw_type.split(";", 1)[0].strip().lower()
    filename = _content_disposition_filename(response)
    if content_type == "application/json" or content_type.endswith("+json"):
        return response.json()
    if content_type == "application/pdf":
        return _pdf_download(response.content, filename)
    if content_type == "text/csv" or content_type.startswith("text/"):
        result = _capped_text(response.text)
        result.update(content_type=content_type, filename=filename)
        return result
    return {
        "error": True,
        "content_type": content_type or None,
        "size_bytes": len(response.content),
        "filename": filename,
        "detail": (
            f"Cannot read a {content_type or 'untyped'} download "
            f"({len(response.content)} bytes) here; only a {_READABLE_DOWNLOADS} "
            "download is readable."
        ),
    }


def _content_disposition_filename(response: httpx.Response) -> str | None:
    """Pull the filename out of a Content-Disposition header, if any."""
    header = response.headers.get("content-disposition", "")
    for part in header.split(";")[1:]:
        key, _, value = part.strip().partition("=")
        key = key.strip().lower()
        value = value.strip().strip('"')
        if key == "filename*":
            # RFC 5987: charset'lang'percent-encoded-name
            _, _, encoded = value.rpartition("'")
            return unquote(encoded) or None
        if key == "filename" and value:
            return value
    return None


def _capped_text(text: str) -> dict:
    """Return text under the download limit, flagging what was cut."""
    if len(text) <= DOWNLOAD_TEXT_LIMIT:
        return {"text": text, "truncated": False}
    omitted = len(text) - DOWNLOAD_TEXT_LIMIT
    return {
        "text": text[:DOWNLOAD_TEXT_LIMIT],
        "truncated": True,
        "note": (
            f"Showing the first {DOWNLOAD_TEXT_LIMIT:,} of {len(text):,} characters; "
            f"{omitted:,} were omitted."
        ),
    }


def _pdf_download(data: bytes, filename: str | None) -> dict:
    """Extract a PDF's text layer, page by page, under the download limit."""
    from pypdf import PdfReader  # imported here: only downloads need it
    from pypdf.errors import PyPdfError

    try:
        reader = PdfReader(BytesIO(data))
        page_texts = [(page.extract_text() or "").strip() for page in reader.pages]
    except PyPdfError as e:
        return {
            "error": True,
            "content_type": "application/pdf",
            "filename": filename,
            "detail": f"Could not parse the PDF: {e}",
        }
    total_pages = len(page_texts)
    if not any(page_texts):
        return {
            "error": True,
            "content_type": "application/pdf",
            "filename": filename,
            "pages": total_pages,
            "detail": (
                "The PDF has no text layer (it is a scan or an image), so it "
                "cannot be read here."
            ),
        }
    chunks: list[str] = []
    length = 0
    pages_shown = 0
    page_cut = False
    for number, text in enumerate(page_texts, 1):
        chunk = f"--- page {number} ---\n{text}"
        if chunks:
            chunk = "\n\n" + chunk
        if length + len(chunk) > DOWNLOAD_TEXT_LIMIT:
            room = DOWNLOAD_TEXT_LIMIT - length
            if room > 0 and not chunks:
                # One page alone is over the limit; show what fits of it.
                chunks.append(chunk[:room])
                pages_shown = 1
                page_cut = True
            break
        chunks.append(chunk)
        length += len(chunk)
        pages_shown = number
    result: dict = {
        "content_type": "application/pdf",
        "filename": filename,
        "pages": total_pages,
        "text": "".join(chunks),
        "truncated": page_cut or pages_shown < total_pages,
    }
    if page_cut:
        result["note"] = (
            f"Page 1 alone is over the {DOWNLOAD_TEXT_LIMIT:,}-character "
            f"limit; showing its first {DOWNLOAD_TEXT_LIMIT:,} characters"
            + (
                f" and omitting {total_pages - 1} more pages."
                if total_pages > 1
                else "."
            )
        )
    elif result["truncated"]:
        result["note"] = (
            f"Showing {pages_shown} of {total_pages} pages, under the "
            f"{DOWNLOAD_TEXT_LIMIT:,}-character limit; "
            f"{total_pages - pages_shown} pages were omitted."
        )
    return result


async def check_api_post(
    ctx: Ctx,
    path: ApiPath,
    data: dict | list | None = None,
    headers: dict[str, str] | None = None,
    params: dict | None = None,
) -> dict:
    """Make a POST request to the Check API."""
    return await _check_api_request(
        ctx, "POST", path, params=params, data=data, extra_headers=headers
    )


async def check_api_patch(
    ctx: Ctx,
    path: ApiPath,
    data: dict | list,
    headers: dict[str, str] | None = None,
    params: dict | None = None,
) -> dict:
    """Make a PATCH request to the Check API."""
    return await _check_api_request(
        ctx, "PATCH", path, params=params, data=data, extra_headers=headers
    )


async def check_api_put(ctx: Ctx, path: ApiPath, data: dict) -> dict:
    """Make a PUT request to the Check API."""
    return await _check_api_request(ctx, "PUT", path, data=data)


async def check_api_delete(ctx: Ctx, path: ApiPath, params: dict | None = None) -> dict:
    """Make a DELETE request to the Check API."""
    return await _check_api_request(ctx, "DELETE", path, params=params)


async def check_api_list(
    ctx: Ctx,
    path: ApiPath,
    params: dict | None = None,
    *,
    summarize: bool = True,
) -> dict:
    """GET a list endpoint and return a normalized paginated response.

    Args:
        ctx: MCP context.
        path: API path.
        params: Query parameters.
        summarize: If True (default), return summary views of results. A call
            made for a code-mode program (``code_mode_full_records`` is set)
            returns full records regardless.
    """
    data = await check_api_get(ctx, path, params=params)
    if "error" in data:
        return data
    if code_mode_full_records.get():
        summarize = False
    return _format_list_response(data, summarize=summarize)
