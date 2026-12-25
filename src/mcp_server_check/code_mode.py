"""Code mode: run model-written Python against the Check tools in a sandbox.

Instead of one tool call per API request, the model writes a short program.
``import check`` exposes one async function per Check tool; each call proxies
to the same tool function run_tool would run, through the same ToolFilter, and
the program's final value comes back as one result. Each program runs in
CPython in a fresh Lambda MicroVM (microvm_host.py), so code mode is available
only when CHECK_CODE_MICROVM_IMAGE names an image. The host functions here
answer every ``check.*`` call, and credentials never enter the MicroVM.
"""

from __future__ import annotations

import ast
import asyncio
import builtins
import inspect
import json
import logging
import os
import random
import re
import time
from collections.abc import Awaitable, Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from types import UnionType
from typing import Any, Literal, Union, get_args, get_origin, get_type_hints

from fastmcp.exceptions import ToolError, ValidationError
from fastmcp.tools import ToolResult
from typing_extensions import is_typeddict

from mcp_server_check import types as check_types
from mcp_server_check.errors import CheckToolError
from mcp_server_check.helpers import code_mode_full_records, format_wait
from mcp_server_check.microvm_runner import APIError
from mcp_server_check.middleware import ResultBudgetMiddleware
from mcp_server_check.tool_filter import PREVIEW_TOOLSETS, ToolFilter
from mcp_server_check.tool_index import ToolEntry, ToolIndex

logger = logging.getLogger(__name__)

MODULE_NAME = "check"

_CTX_ANNOTATIONS = frozenset({"Ctx", "Context"})

_STUB_HEADER = f'''\
"""The `{MODULE_NAME}` module, already imported in programs run with run_code.

Every function is async: `await {MODULE_NAME}.list_companies(limit=100)`. Use
asyncio.gather for independent calls; `asyncio` and `json` are already
imported, like `{MODULE_NAME}`. A program already runs inside an event loop
with top-level await, so do not call asyncio.run: await directly (the runtime
rewrites asyncio.run(x) to await x). A failed Check API call raises
{MODULE_NAME}.APIError (a RuntimeError) with `.status_code` (404, 403, 400),
`.type` (the API's error type: "not_found", "permission_denied",
"validation_error"), `.detail`, and `.payload`; str(e) is the JSON payload.
One uncaught failure ends the whole program and throws away every other
call's result. To keep a batch going, wrap the one call that may fail in
try/except {MODULE_NAME}.APIError, or use asyncio.gather(...,
return_exceptions=True) and check isinstance(r, Exception) per result.
Throttled calls, and reads whose connection dropped, are retried for you,
as long as the wait fits in the program's time budget. A call throttled for
longer, because the user's Check API rate limit is exhausted, raises
{MODULE_NAME}.APIError with status_code 429 at once, and so does every call
after it in the program; catch it to return what the program already has,
and start no new program making the same calls until the time its .detail
names. List results carry "results",
"result_count" and "next_cursor"; pass the cursor back to page. Write tools
are marked below and must be named in run_code's `writes` argument before a
program can call them.

Parameter names follow one rule: list_* tools take the entity itself
(`company=`, `employee=`, `contractor=`, `payment=`), whether it filters or
names the path; single-record tools (get_*, update_*, delete_*) take
`<entity>_id=`.

Make the answer the program's last expression; the server serializes it.
Programs run in CPython 3.13 with the standard library and no third-party
packages. The server already caps concurrent calls and retries throttled
ones that can wait, so do not throttle.

Read fields defensively. Use record.get("field") for any field you have not
already seen in a result from this session: a response can omit a field a
docstring lists (some vary by caller), and an uncaught KeyError ends the
program, throws away every call it already made, and costs a rerun. Prefer
record.get("x") or (record.get("a") or {{}}).get("b") over record["x"], and
wrap the one call you expect might fail in try/except {MODULE_NAME}.APIError.
A field can be present and null: record.get("taxes", []) still returns None
when taxes is null, so write record.get("taxes") or [] before iterating.

Each program starts empty. Nothing from an earlier program survives: not
its variables, not its imports, not the records it fetched. A NameError on
a name an earlier program defined is the commonest way a program dies. Put
the IDs and values you still need into the new program as literals, or
fetch them again, and when a task needs several steps prefer one program
that does them all.

List pages carry full records in programs: a record on a list_* page has
the fields its get_* tool returns, so filter and read them in the program
instead of calling get_* once per record. search_* results are thin: the
API returns only id and name fields, so anything else (pay_frequency,
status, onboarding, email) needs the get_* tool or a list_* page.

Composite get_* tools (get_company_overview, get_employee_snapshot,
get_payroll_details, diagnose_payment, get_contractor_snapshot,
get_company_tax_overview, get_onboarding_status) return one key per piece,
named under Returns in each docstring. The record sits under its own key
(overview["company"], snapshot["employee"]) and every list piece is a page:
overview["employees"]["results"], never overview["employees"]. Iterating a
page yields its key names as strings, which is what AttributeError: 'str'
object has no attribute 'get' means. Read the Returns block before indexing
a composite result instead of printing its keys in a program of its own.

Do the whole read chain in one program. When a lookup decides the next call,
branch on its result inside the program instead of returning to look:

    hits = (await {MODULE_NAME}.search_companies(query="Golden Crust"))["results"]
    if len(hits) == 1:
        company = await {MODULE_NAME}.get_company(company_id=hits[0]["id"])
    else:
        company = None  # return the hits so the user can pick one
    {{"matches": hits, "company": company}}
"""

from typing import Any
from typing_extensions import TypedDict
'''


_WRITE_NOTE = "# write tool: name it in run_code(writes=[...]) to call it"
_COMPACT_WRITE_NOTE = "# write tool"

# Closes a compact stub file. The one-line summaries settle which tool to
# call and what its arguments are named; the full docstring settles what an
# argument accepts and what the result contains, so the footer says where
# that lives rather than leaving the model to guess from a signature.
_COMPACT_FOOTER = """\
# Each stub above is a signature and a one-line summary. For a tool's full
# documentation (what each argument accepts, what the result contains, the
# Returns block of a composite) call get_stubs(tools=[...]) before using it
# in a way the summary does not settle.
"""


def _microvm():
    try:
        from mcp_server_check import microvm_host
    except ImportError as e:  # pragma: no cover - exercised only without the extra
        detail = "Code mode needs the code extra: uv sync --extra code."
        raise CheckToolError(
            {"error": True, "kind": "code_mode_unavailable", "detail": detail}
        ) from e
    return microvm_host


# ---------------------------------------------------------------------------
# Stub rendering
# ---------------------------------------------------------------------------


def _annotation_text(annotation: Any) -> str:
    """Render a parameter annotation as it should read in a stub."""
    if annotation is inspect.Parameter.empty:
        return "Any"
    if isinstance(annotation, str):
        return annotation
    if isinstance(annotation, type):
        return annotation.__name__
    origin = get_origin(annotation)
    args = get_args(annotation)
    if origin is Literal:
        return f"Literal[{', '.join(repr(value) for value in args)}]"
    # str() spells a factory-built Literal[...] | None as Optional[Literal[...]];
    # write it the way a module's own annotations read.
    if origin in (Union, UnionType) and any(get_origin(arg) is Literal for arg in args):
        return " | ".join(
            "None" if arg is type(None) else _annotation_text(arg) for arg in args
        )
    return str(annotation).replace("typing_extensions.", "").replace("typing.", "")


def _is_ctx(param: inspect.Parameter) -> bool:
    annotation = param.annotation
    name = (
        annotation
        if isinstance(annotation, str)
        else getattr(annotation, "__name__", "")
    )
    return param.name == "ctx" or name in _CTX_ANNOTATIONS


def _takes_string_list(hint: Any) -> bool:
    """Whether a resolved parameter type is a list of strings, optional or not.

    Covers list[str], Sequence[str] and unions of those with None. A list of
    anything else (dicts, TypedDicts) is not one: a bare string could not
    stand in for one of its elements.
    """
    origin = get_origin(hint)
    if origin in (Union, UnionType):
        return any(_takes_string_list(arg) for arg in get_args(hint))
    if origin in (list, Sequence):
        args = get_args(hint)
        return not args or _is_string_type(args[0])
    return False


def _is_string_type(hint: Any) -> bool:
    """str, or a Literal whose every value is a string: list_payrolls(type=...)
    takes a list of Literal strings, and a bare "regular" still means
    ["regular"]."""
    if hint is str:
        return True
    return get_origin(hint) is Literal and all(
        isinstance(value, str) for value in get_args(hint)
    )


def coerce_string_lists(
    arguments: Mapping[str, Any], hints: Mapping[str, Any]
) -> dict[str, Any]:
    """Wrap a bare string passed for a list-of-strings parameter.

    ``list_taxes(jurisdiction="nm")`` means ``["nm"]``. This is a lossless
    coercion of the kind pydantic's lax mode performs for other types (an int
    from ``"3"``, a list from a tuple), which it does not make for str to
    list[str]; and a validation error ends the whole program and discards
    every call it already made, so the one-element list is built here
    instead. Nothing is renamed and nothing else is converted: a string for a
    list of dicts, or for an int, is validated as given. Only code mode calls
    this; plain MCP tool calls are validated as given.
    """
    string_lists = {name for name, hint in hints.items() if _takes_string_list(hint)}
    return {
        name: [value] if name in string_lists and isinstance(value, str) else value
        for name, value in arguments.items()
    }


def tool_parameters(fn: Any) -> list[inspect.Parameter]:
    """The parameters a program passes to a tool: everything but the context."""
    return [
        p
        for p in inspect.signature(fn).parameters.values()
        if not _is_ctx(p)
        and p.kind
        in (inspect.Parameter.POSITIONAL_OR_KEYWORD, inspect.Parameter.KEYWORD_ONLY)
    ]


def render_signature(entry: ToolEntry) -> str:
    """One-line ``async def`` signature for a tool."""
    params = []
    for p in tool_parameters(entry.tool.fn):
        text = f"{p.name}: {_annotation_text(p.annotation)}"
        if p.default is not inspect.Parameter.empty:
            text += f" = {p.default!r}"
        params.append(text)
    # Results are untyped JSON.
    return f"async def {entry.name}({', '.join(params)}) -> Any"


def render_stub(entry: ToolEntry, *, mark_writes: bool = False) -> str:
    """A typed stub for one tool: signature plus its full docstring."""
    doc = inspect.cleandoc(entry.tool.fn.__doc__ or entry.description)
    body = "\n".join(f"    {line}".rstrip() for line in doc.splitlines())
    lines = []
    if mark_writes and entry.is_write:
        lines.append(_WRITE_NOTE)
    lines += [f"{render_signature(entry)}:", '    """', body, '    """', "    ..."]
    return "\n".join(lines) + "\n"


def render_compact_stub(entry: ToolEntry, *, mark_writes: bool = False) -> str:
    """A compact stub for one tool: signature plus a one-line summary.

    About a fifth the size of the full stub, so a whole toolset, or every
    tool a session can see, fits where the full docstrings would not.
    """
    summary = _first_line(entry.tool.fn.__doc__) or entry.description
    lines = []
    if mark_writes and entry.is_write:
        lines.append(_COMPACT_WRITE_NOTE)
    lines += [f"{render_signature(entry)}:", f'    """{summary}"""']
    return "\n".join(lines) + "\n"


def _first_line(docstring: str | None) -> str:
    for line in (docstring or "").splitlines():
        if line.strip():
            return line.strip()
    return ""


def _render_typed_dicts() -> str:
    """Stub definitions for the TypedDicts tool signatures refer to."""
    out: list[str] = []
    for name, obj in vars(check_types).items():
        if not is_typeddict(obj) or obj.__module__ != check_types.__name__:
            continue
        total = "" if getattr(obj, "__total__", True) else ", total=False"
        out.append(f"class {name}(TypedDict{total}):")
        hints = getattr(obj, "__annotations__", {})
        if not hints:
            out.append("    ...")
        for field_name, hint in hints.items():
            out.append(f"    {field_name}: {_annotation_text(hint)}")
        out.append("")
    return "\n".join(out)


# Strategy, not mechanics: the stub header says how to call a tool, this says
# how many calls belong in one program. The catalog is the first thing every
# code-mode client reads, including ones that opt in by header and so never
# see the server's code-mode instructions. Without it a model treats run_code
# as "run_tool with batching" and spends a model turn and a fresh sandbox on
# every hop of a read chain.
_CATALOG_GUIDANCE = (
    "Plan one program for the whole job, not one call per program: inside the",
    "program, follow IDs from one result into the next call, run independent",
    "calls with asyncio.gather, page with next_cursor, and return only what the",
    "answer needs. Every program costs a fresh sandbox and a model turn, so a",
    "read chain of several calls belongs in one program. Keep reads and writes",
    "apart: read and plan in one program, confirm with the user, then run the",
    "writes in a second program whose writes argument names them.",
)


# Taken by most list or write tools, so the catalog says so once instead of
# on every line.
_CATALOG_COMMON_ARGUMENTS = ("limit", "cursor", "idempotency_key")


def catalog_line(entry: ToolEntry) -> str:
    """A tool's name and argument names, optional ones marked with ``=``.

    Programs called tools they had picked from a names-only catalog without
    fetching their stubs, and guessed the arguments: 9 of the 13 such
    failures in production named a tool the catalog had listed. Names alone
    are enough to stop the guess; types and docstrings stay in the stubs.
    """
    arguments = [
        p.name + ("" if p.default is inspect.Parameter.empty else "=")
        for p in tool_parameters(entry.tool.fn)
        if p.name not in _CATALOG_COMMON_ARGUMENTS
    ]
    return f"{entry.name}({', '.join(arguments)})" + ("*" if entry.is_write else "")


def render_catalog(
    entries: Iterable[ToolEntry], descriptions: Mapping[str, str]
) -> str:
    """The toolsets of the `check` module, each tool with its argument names.

    Far fewer tokens than the stubs, so this is the starting point: pick
    tools, then fetch the stubs (types and docstrings) for just those.
    """
    by_toolset: dict[str, list[ToolEntry]] = {}
    for entry in entries:
        by_toolset.setdefault(entry.toolset, []).append(entry)
    lines = [
        f'"""Toolsets of the `{MODULE_NAME}` module: each tool with its argument',
        "names, optional ones marked name=. `*` marks a write tool, which",
        "run_code's writes argument must name. Most list tools also take limit=",
        "and cursor=, and most write tools idempotency_key=; they are left off",
        "the lines below. Pass arguments by these names. For types call",
        "get_stubs(toolset=...) or get_stubs(query=...), which give each tool's",
        "signature and a one-line summary, and get_stubs(tools=[...]) for a",
        "tool's full documentation.",
        "",
        *_CATALOG_GUIDANCE,
        '"""',
    ]
    for toolset, group in sorted(by_toolset.items()):
        lines.append("")
        lines.append(f"# ---- {toolset} ({len(group)} tools) ----")
        description = descriptions.get(toolset)
        if description:
            lines.append(f"# {description}")
        lines.extend(f"# {catalog_line(e)}" for e in group)
    return "\n".join(lines) + "\n"


def render_stubs(
    entries: Iterable[ToolEntry], *, mark_writes: bool = False, full: bool = True
) -> str:
    """The ``check`` module's stub file for the given tools, grouped by toolset.

    ``full`` carries every tool's whole docstring; otherwise each tool is a
    signature and a one-line summary, and a footer says where the full
    documentation is. Both open with the same header and TypedDicts.
    """
    by_toolset: dict[str, list[ToolEntry]] = {}
    for entry in entries:
        by_toolset.setdefault(entry.toolset, []).append(entry)
    render = render_stub if full else render_compact_stub
    parts = [_STUB_HEADER, _render_typed_dicts()]
    for toolset, toolset_entries in by_toolset.items():
        parts.append(f"# ---- {toolset} ----\n")
        parts.extend(render(e, mark_writes=mark_writes) for e in toolset_entries)
    if not full:
        parts.append(_COMPACT_FOOTER)
    return "\n".join(parts)


# ---------------------------------------------------------------------------
# Execution
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class CodeModeSettings:
    """Budgets for one program. Each has a CHECK_CODE_* environment variable."""

    timeout_secs: float = 60.0
    max_calls: int = 200
    concurrency: int = 8
    max_retries: int = 8
    max_programs: int = 4
    # The Lambda MicroVM image programs run in; code mode is off without one.
    microvm_image: str = ""
    # The result budget ResultBudgetMiddleware holds run_code to
    # (CHECK_MAX_RESULT_CHARS); the call log gets what the program's own
    # output leaves of it. 0 means no budget.
    max_result_chars: int = ResultBudgetMiddleware.DEFAULT_MAX_CHARS

    @classmethod
    def from_env(cls) -> CodeModeSettings:
        env = os.environ
        return cls(
            timeout_secs=float(env.get("CHECK_CODE_TIMEOUT_SECS", cls.timeout_secs)),
            max_calls=int(env.get("CHECK_CODE_MAX_CALLS", cls.max_calls)),
            concurrency=int(env.get("CHECK_CODE_CONCURRENCY", cls.concurrency)),
            max_retries=int(env.get("CHECK_CODE_MAX_RETRIES", cls.max_retries)),
            max_programs=int(env.get("CHECK_CODE_MAX_PROGRAMS", cls.max_programs)),
            microvm_image=env.get("CHECK_CODE_MICROVM_IMAGE", ""),
            max_result_chars=int(
                env.get(ResultBudgetMiddleware.ENV_VAR, cls.max_result_chars)
            ),
        )


# A call's arguments past this many characters of JSON are cut short in the
# call log. The log echoes arguments the model wrote itself, and one program
# that passed whole records back in echoed 562k characters for a 256-character
# result.
MAX_ARGUMENT_CHARS = 300

# The most characters the call log may add to a run_code response, its JSON
# and its trace lines together. Over it, the log first drops every call's
# arguments, then leaves out calls from the middle, keeping the first and the
# last. Production logs reached 923k characters on a timeout.
MAX_CALL_LOG_CHARS = 8_000

# Room kept in the result budget for the rest of the envelope: duration_ms,
# a hint, the trace header, and a failure's kind.
_ENVELOPE_CHARS = 500


def truncate_text(text: str, max_chars: int) -> str:
    """The text, or its first max_chars characters and how many were cut."""
    if len(text) <= max_chars:
        return text
    return f"{text[:max_chars]}... [truncated {len(text) - max_chars} chars]"


@dataclass
class CallRecord:
    """One tool call a program made, for the trace returned with the result."""

    tool: str
    # None in a record read back from a call log that omitted its arguments,
    # and the cut-short JSON text in one whose arguments were truncated.
    arguments: dict[str, Any] | str | None
    # "pending" until the tool returns, so a timeout trace shows calls that
    # had not finished (and, for writes, may still land).
    status: str = "pending"
    duration_ms: int = 0
    retries: int = 0
    error: Any = None

    def to_dict(self, arguments: bool = True) -> dict[str, Any]:
        record: dict[str, Any] = {"tool": self.tool}
        if arguments:
            record["arguments"] = self.arguments
            if isinstance(self.arguments, dict):
                text = json.dumps(self.arguments, default=str)
                if len(text) > MAX_ARGUMENT_CHARS:
                    record["arguments"] = truncate_text(text, MAX_ARGUMENT_CHARS)
        record["status"] = self.status
        record["duration_ms"] = self.duration_ms
        if self.retries:
            record["retries"] = self.retries
        if self.error is not None:
            record["error"] = self.error
        return record

    @classmethod
    def from_dict(cls, record: dict[str, Any]) -> CallRecord:
        """The inverse of to_dict; a record without arguments reads as None."""
        fields = {k: v for k, v in record.items() if k in cls.__dataclass_fields__}
        fields.setdefault("arguments", None)
        return cls(**fields)

    def summary(self, max_args_chars: int = 120) -> str:
        """One line for a progress message or trace: the call and its outcome."""
        if self.arguments is None:
            args = "…"
        elif isinstance(self.arguments, str):
            args = self.arguments
        else:
            args = ", ".join(f"{k}={v!r}" for k, v in self.arguments.items())
        if len(args) > max_args_chars:
            args = args[: max_args_chars - 1] + "…"
        line = f"{self.tool}({args}) {self.status}"
        if self.status != "pending":
            line += f" {self.duration_ms}ms"
        if self.retries:
            line += f" after {self.retries} retr{'y' if self.retries == 1 else 'ies'}"
        if self.error is not None:
            line += f": {_error_summary(self.error)}"
        return line


def _error_summary(error: Any) -> str:
    """The status code and detail of a call's error, on one short line."""
    if isinstance(error, dict):
        parts = [str(error[k]) for k in ("status_code", "detail") if k in error]
        text = " ".join(parts) or json.dumps(error)
    else:
        text = str(error)
    text = " ".join(text.split())
    return text if len(text) <= 160 else text[:159] + "…"


def _record_chars(record: dict[str, Any]) -> int:
    """Characters one call adds to a run_code response: its JSON, indented as
    the envelope nests it inside the calls list, and its line in the trace."""
    text = json.dumps(record, indent=2, default=str)
    nested = len(text) + 4 * (text.count("\n") + 1) + 2
    return nested + len(CallRecord.from_dict(record).summary()) + 6


# Room for calls_note and calls_omitted when the log leaves calls out.
_OMITTED_NOTE_CHARS = 300


def call_log(
    calls: Sequence[CallRecord], max_chars: int = MAX_CALL_LOG_CHARS
) -> dict[str, Any]:
    """The calls a program made, as the result or failure payload carries them.

    Each call's arguments are cut to MAX_ARGUMENT_CHARS (see
    CallRecord.to_dict). A log still over max_chars, counting its trace
    lines, drops every call's arguments; one over it even then keeps the
    first and the last calls that fit, and calls_omitted says how many were
    left out after which call. calls_note says what was dropped, so a long
    program's log cannot crowd out the result it produced.
    """
    records = [c.to_dict() for c in calls]
    if sum(_record_chars(r) for r in records) <= max_chars:
        return {"calls": records}
    records = [c.to_dict(arguments=False) for c in calls]
    sizes = [_record_chars(r) for r in records]
    if sum(sizes) <= max_chars:
        return {
            "calls": records,
            "calls_note": (
                "Arguments are omitted from the call log: with them it would "
                f"run past {max_chars} characters."
            ),
        }
    # Alternate between the first calls and the last, so the log shows how
    # the program began and where it ended (a failed or pending call).
    room = max_chars - _OMITTED_NOTE_CHARS
    head = tail = used = 0
    while head + tail < len(records):
        from_head = head <= tail
        size = sizes[head] if from_head else sizes[len(records) - 1 - tail]
        if used + size > room:
            break
        used += size
        if from_head:
            head += 1
        else:
            tail += 1
    omitted = len(records) - head - tail
    return {
        "calls": records[:head] + records[len(records) - tail :],
        "calls_omitted": {"after": head, "count": omitted},
        "calls_note": (
            f"The call log is capped at {max_chars} characters: arguments are "
            f"omitted, and calls {head + 1} to {head + omitted} of "
            f"{len(records)} are left out."
        ),
    }


def render_trace(
    calls: Sequence[CallRecord],
    duration_ms: int | None = None,
    omitted: Mapping[str, int] | None = None,
) -> str:
    """The calls a program made, as text for the client and the user.

    Returned beside the JSON result so the record of what ran is not buried
    inside it, and the model can repeat it to the user. omitted is a call
    log's calls_omitted: how many calls were left out after which one.
    """
    after = omitted["after"] if omitted else len(calls)
    count = omitted["count"] if omitted else 0
    if not calls and not count:
        return "Tool calls: none"
    header = f"Tool calls: {len(calls) + count}"
    if duration_ms is not None:
        header += f" in {duration_ms}ms"
    lines = [f"{i}. {call.summary()}" for i, call in enumerate(calls[:after], 1)]
    if count:
        lines.append(f"… {count} calls left out of the log")
    lines += [
        f"{i}. {call.summary()}"
        for i, call in enumerate(calls[after:], after + count + 1)
    ]
    return "\n".join([header, *lines])


CallListener = Callable[[CallRecord, int], Awaitable[None]]


_THROTTLE_HINT = re.compile(r"available in (\d+(?:\.\d+)?) second")
# The kind of a call failed for a throttle it could not wait out, and of a
# program that died of one.
RATE_LIMITED = "rate_limited"
# The last line of a traceback for a check.APIError of that kind the program
# did not catch.
_UNCAUGHT_RATE_LIMIT = re.compile(
    rf'^(?:{MODULE_NAME}\.)?APIError: .*"kind": "{RATE_LIMITED}"'
)
# Seconds before a program's time budget runs out after which a throttled
# call no longer waits; at most this share of the budget.
_DEADLINE_MARGIN_SECS = 2.0
_DEADLINE_MARGIN_SHARE = 0.1
_MISSING_MEMBER = re.compile(r"module '" + MODULE_NAME + r"' has no attribute '(\w+)'")
_UNDEFINED_NAME = re.compile(r"NameError: name '(\w+)' is not defined")
# The last line of a traceback for a check.APIError the program did not catch.
_UNCAUGHT_API_ERROR = re.compile(rf"^(?:{MODULE_NAME}\.)?APIError: ", re.MULTILINE)

API_ERROR_NOTE = (
    f"A failed Check API call raises {MODULE_NAME}.APIError (a RuntimeError) "
    "with .status_code and .type. To keep a batch going, wrap the one call "
    f"that may fail in try/except {MODULE_NAME}.APIError, or use "
    "asyncio.gather(..., return_exceptions=True) and check "
    "isinstance(r, Exception) per result."
)


def api_error_notes(errors: Iterable[str]) -> list[str]:
    """How to keep a program going when one call fails, for one that did not.

    In one week, seven of 26 failed production programs were a single 404,
    403, or 400 inside an asyncio.gather ending the whole program and
    discarding every other call's result. The stub header says how to catch
    it; this repeats the advice at the moment it matters.
    """
    if any(_UNCAUGHT_API_ERROR.search(line) for line in errors):
        return [API_ERROR_NOTE]
    return []


# The server's own tools. A model that has just called get_stubs as a tool
# sometimes calls it again from inside a program, where it does not exist.
_META_TOOLS = frozenset(
    {"get_stubs", "run_code", "run_tool", "search_tools", "list_toolsets"}
)


def undefined_name_notes(
    errors: Iterable[str], entries: Mapping[str, ToolEntry]
) -> list[str]:
    """What a NameError on a tool's name means inside a program.

    A NameError usually names a variable from an earlier program, which the
    stub header already covers. Two other causes have a fix worth stating: a
    server tool such as get_stubs, which a program cannot call, and a Check
    tool called without the `check.` prefix.
    """
    notes: list[str] = []
    for line in errors:
        match = _UNDEFINED_NAME.search(line)
        if not match:
            continue
        name = match.group(1)
        if name in _META_TOOLS:
            notes.append(
                f"{name}: a tool of this server, not a function a program can "
                f"call. Call {name} as its own tool, then put what you need from "
                "it into the program."
            )
        elif name in entries:
            notes.append(
                f"{name}: Check tools live on the `{MODULE_NAME}` module; call "
                f"await {MODULE_NAME}.{name}(...)."
            )
    return notes


def missing_member_notes(
    errors: Iterable[str],
    entries: Mapping[str, ToolEntry],
    tool_filter: ToolFilter,
    writes: Iterable[str],
) -> list[str]:
    """Why each tool a program could not find is absent from `check`.

    "module 'check' has no attribute 'create_correction'" is true for a tool
    that does not exist, one hidden by the server's configuration, and a
    write the program did not declare, and the fix is different for each.
    """
    errors = list(errors)
    declared = set(writes)
    notes: list[str] = undefined_name_notes(errors, entries)
    seen: set[str] = set()
    for line in errors:
        match = _MISSING_MEMBER.search(line)
        if not match or match.group(1) in seen:
            continue
        name = match.group(1)
        seen.add(name)
        entry = entries.get(name)
        if entry is None:
            notes.append(
                f"{name}: no such tool. Call get_stubs(query='{name}') to find "
                "the right name."
            )
        elif not tool_filter.is_tool_allowed(name, entry.toolset):
            if (
                entry.toolset in PREVIEW_TOOLSETS
                and entry.toolset not in tool_filter.preview_toolsets
            ):
                notes.append(
                    f"{name}: in the preview toolset '{entry.toolset}', which "
                    "this connection has not opted into."
                )
            else:
                notes.append(
                    f"{name}: hidden by the server's configuration (read-only "
                    "mode, toolset selection, or an exclusion)."
                )
        elif entry.is_write and name not in declared:
            notes.append(
                f"{name}: a write tool; name it in run_code's writes argument "
                "to call it."
            )
    return notes


_HINTS: tuple[tuple[re.Pattern[str], str], ...] = (
    (
        re.compile(r"exceeded its budget of (\d+) tool calls"),
        "The program made more than {name} tool calls, and the calls that "
        "succeeded before the limit are lost with it. Split the work across "
        "several run_code programs, or use a composite tool such as "
        "get_company_overview or get_employee_snapshot that bundles several "
        "API calls into one.",
    ),
    (
        re.compile(r"did not finish within (\d+(?:\.\d+)?) seconds"),
        "Calls that wait on each other add up: paging a list one cursor at a "
        "time costs a full call per page. To find a record by name use a "
        "search_* tool (search_companies, search_employees) or a filter "
        "instead of scanning pages, and gather independent calls with "
        "asyncio.gather.",
    ),
    (
        # What is left after await_asyncio_run: a call inside a plain def,
        # or a loop method such as run_until_complete.
        re.compile(
            r"cannot be called from a running event loop|"
            r"This event loop is already running"
        ),
        "A program already runs inside an event loop, with top-level await. "
        "Write await main() at the top level instead of asyncio.run(main()) "
        "or loop.run_until_complete(main()), and make any function that "
        "awaits an async def.",
    ),
)


def _is_asyncio_run(node: ast.AST) -> bool:
    return (
        isinstance(node, ast.Call)
        and isinstance(node.func, ast.Attribute)
        and node.func.attr == "run"
        and isinstance(node.func.value, ast.Name)
        and node.func.value.id == "asyncio"
        and len(node.args) == 1
    )


def await_asyncio_run(code: str) -> str:
    """Rewrite asyncio.run(x) as (await x) wherever the program may await.

    A program runs inside an event loop with top-level await, so
    asyncio.run(main()), the usual last line of an async script, raises
    "asyncio.run() cannot be called from a running event loop" before a
    single call is made. Awaiting the coroutine is what the program meant.
    Keyword arguments such as debug=True configure the loop asyncio.run would
    have created, so they are dropped. A call inside a plain def, lambda, or
    class body, where await is a SyntaxError, is left alone. Line numbers are
    kept, so a traceback still points at the program's own lines.
    """
    if "asyncio.run" not in code:
        return code
    try:
        tree = ast.parse(code)
    except SyntaxError:
        return code
    calls: list[ast.Call] = []

    def visit(node: ast.AST, can_await: bool) -> None:
        for child in ast.iter_child_nodes(node):
            if isinstance(child, (ast.FunctionDef, ast.Lambda, ast.ClassDef)):
                visit(child, False)
            elif isinstance(child, ast.AsyncFunctionDef):
                visit(child, True)
            elif can_await and isinstance(child, ast.Call) and _is_asyncio_run(child):
                calls.append(child)
            else:
                visit(child, can_await)

    visit(tree, True)
    if not calls:
        return code
    # ast offsets are UTF-8 byte columns.
    source = code.encode()
    starts = [0]
    for line in source.splitlines(keepends=True):
        starts.append(starts[-1] + len(line))

    def span(node: ast.expr) -> tuple[int, int]:
        end_line = node.end_lineno or node.lineno
        end_col = node.end_col_offset or node.col_offset
        return (
            starts[node.lineno - 1] + node.col_offset,
            starts[end_line - 1] + end_col,
        )

    for call in sorted(calls, key=lambda c: (c.lineno, c.col_offset), reverse=True):
        begin, end = span(call)
        arg_begin, arg_end = span(call.args[0])
        inner = source[arg_begin:arg_end]
        # Keep the newlines the call spanned, inside the parentheses.
        padding = b"\n" * (source[begin:end].count(b"\n") - inner.count(b"\n"))
        source = source[:begin] + b"(await " + inner + padding + b")" + source[end:]
    return source.decode()


def unawaited_coroutines(code: str) -> list[str]:
    """Top-level async functions the program defines but never calls.

    A program that ends in `async def main(): ...` without `await main()`
    returns None and makes no calls, which reads as an empty answer rather
    than a mistake.
    """
    try:
        tree = ast.parse(code)
    except SyntaxError:
        return []
    defined = [n.name for n in tree.body if isinstance(n, ast.AsyncFunctionDef)]
    if not defined:
        return []
    called = {
        node.func.id
        for node in ast.walk(tree)
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
    }
    return [name for name in defined if name not in called]


RATE_LIMITED_HINT = (
    "The program ended on the Check API rate limit, which is exhausted for "
    "this user. Do not rerun it or start new programs that make the same "
    "calls until the time in the detail; they will be throttled too. Wrap "
    f"each call in try/except {MODULE_NAME}.APIError (status_code 429) to "
    "return the results a program already has."
)


def died_of_rate_limit(detail: str) -> bool:
    """Whether a traceback ends in an uncaught rate-limit check.APIError.

    A program that caught it and died of something else did not.
    """
    lines = detail.strip().splitlines()
    return bool(lines) and bool(_UNCAUGHT_RATE_LIMIT.match(lines[-1]))


def sandbox_hint(detail: str) -> str | None:
    """Advice for a failure caused by a known limit of code mode."""
    for pattern, hint in _HINTS:
        match = pattern.search(detail)
        if match:
            name = next((g for g in match.groups() if g), "")
            return hint.format(name=name)
    return None


def _is_throttled(payload: dict[str, Any]) -> bool:
    return payload.get("status_code") == 429


def _is_transient(payload: dict[str, Any], *, is_write: bool) -> bool:
    """Whether a failed call is worth retrying.

    A throttled call always is. A transport error (the connection dropped
    before a response arrived) is for a read; a write may already have
    landed, so it is reported instead.
    """
    if _is_throttled(payload):
        return True
    return bool(payload.get("transport_error")) and not is_write


def _throttle_wait(payload: dict[str, Any]) -> float | None:
    """Seconds a throttled call's response asked to wait, if it named any.

    The body's "Expected available in N second" and the Retry-After header
    (retry_after_secs, see helpers) can both name one; the longer wins.
    """
    waits: list[float] = []
    match = _THROTTLE_HINT.search(json.dumps(payload.get("detail")))
    if match:
        waits.append(float(match.group(1)))
    header = payload.get("retry_after_secs")
    if isinstance(header, (int, float)) and not isinstance(header, bool):
        waits.append(float(header))
    return max(waits) if waits else None


def _retry_delay(payload: dict[str, Any], attempt: int) -> float:
    """Seconds to wait before retrying a throttled call.

    Honors the wait the Check API names (see _throttle_wait), otherwise backs
    off exponentially from one second; jitter spreads a gather's retries apart.
    """
    named = _throttle_wait(payload)
    base = named if named is not None else float(min(2**attempt, 8))
    return base + random.uniform(0, 0.25 * base)


def program_deadline(started: float, timeout_secs: float) -> float:
    """The monotonic time after which a program's throttled calls stop waiting.

    A little before the time budget runs out, so a call that fails instead of
    waiting reaches the program while it can still return what it has.
    """
    margin = min(_DEADLINE_MARGIN_SECS, timeout_secs * _DEADLINE_MARGIN_SHARE)
    return started + timeout_secs - margin


def rate_limit_detail(retry_after: float, timeout_secs: float | None) -> str:
    """The detail of a call failed for a throttle it could not wait out."""
    budget = (
        f"this program's {timeout_secs:g}-second time budget"
        if timeout_secs
        else "this program's time budget"
    )
    return (
        "The Check API rate limit is exhausted for this user. It accepts "
        f"requests again in about {format_wait(retry_after, minutes=True)}, "
        f"after {budget} runs out, so this call failed instead of waiting, "
        "and the program's other calls fail the same way. Do not start new "
        "programs that make the same calls until then: they will be "
        "throttled too. Return the results already fetched and tell the "
        "user when the limit resets."
    )


@dataclass
class ProgramRun:
    """Bookkeeping shared by the host functions of one program."""

    calls: list[CallRecord] = field(default_factory=list)
    # Told about each call as it finishes, with how many have finished. That
    # count, not the call's position, keeps progress increasing when parallel
    # calls finish out of order.
    on_call: CallListener | None = None
    finished_count: int = 0
    # Monotonic time before which no call may be sent. One throttled call
    # pauses every call of the program, so a gather stops hammering the API
    # the moment it says to wait instead of each call finding out for itself.
    resume_at: float = 0.0
    # Monotonic time after which a throttled call no longer waits (see
    # program_deadline), and the time budget it comes from, for the message.
    # None: wait as long as the API asks.
    deadline: float | None = None
    timeout_secs: float | None = None
    # Set when a throttle's wait would end past the deadline: until then
    # every call of the program fails at once instead of waiting.
    rate_limited_until: float | None = None
    _rate_limited: asyncio.Event = field(default_factory=asyncio.Event)
    # The tasks running host calls, so calls still in flight when the program
    # ends can be cancelled rather than left to finish in the background.
    tasks: set[asyncio.Task[Any]] = field(default_factory=set)
    closed: bool = False
    # Set when a call is refused for running past max_calls, so a program
    # that dies of it is reported as call_budget_exceeded.
    budget_exceeded: bool = False

    def throttle(self, delay: float) -> None:
        now = time.monotonic()
        if self.deadline is not None:
            # A jittered retry never sleeps past the deadline.
            delay = min(delay, max(0.0, self.deadline - now))
        self.resume_at = max(self.resume_at, now + delay)

    def can_wait(self, wait: float) -> bool:
        """Whether a wait of this many seconds ends before the deadline."""
        return self.deadline is None or time.monotonic() + wait <= self.deadline

    def exhaust(self, wait: float) -> CheckToolError:
        """Stop waiting out a throttle that ends past the deadline.

        Every call waiting for the window, and every call made later, fails
        with the returned error until the wait is over.
        """
        until = time.monotonic() + wait
        self.rate_limited_until = max(self.rate_limited_until or 0.0, until)
        self._rate_limited.set()
        return self._rate_limit_error(until - time.monotonic())

    def rate_limit_error(self) -> CheckToolError | None:
        """The error a call fails with while the rate limit is exhausted."""
        if self.rate_limited_until is None:
            return None
        left = self.rate_limited_until - time.monotonic()
        if left <= 0:
            self.rate_limited_until = None
            self._rate_limited.clear()
            return None
        return self._rate_limit_error(left)

    def _rate_limit_error(self, left: float) -> CheckToolError:
        return CheckToolError(
            {
                "error": True,
                "status_code": 429,
                "kind": RATE_LIMITED,
                "retry_after_secs": round(left),
                "detail": rate_limit_detail(left, self.timeout_secs),
            }
        )

    async def wait_for_window(self) -> None:
        """Sleep until the program may send a call again.

        Raises the rate-limit error at once, even mid-sleep, once a throttle
        too long to wait out has been seen.
        """
        while True:
            if error := self.rate_limit_error():
                raise error
            delay = self.resume_at - time.monotonic()
            if delay <= 0:
                return
            try:
                await asyncio.wait_for(self._rate_limited.wait(), delay)
            except asyncio.TimeoutError:
                pass

    def close(self) -> None:
        """Stop reporting calls and cancel those still in flight."""
        self.closed = True
        for task in list(self.tasks):
            task.cancel()
        self.tasks.clear()

    async def finished(self, record: CallRecord) -> None:
        if self.closed:
            return
        self.finished_count += 1
        if self.on_call is None:
            return
        try:
            await self.on_call(record, self.finished_count)
        except Exception:
            # Reporting a call must never fail the program that made it.
            logger.warning("run_code call listener failed", exc_info=True)


def _decode(result: ToolResult) -> Any:
    """Turn a tool's MCP result back into the Python value the tool returned."""
    values: list[Any] = []
    for block in result.content:
        text = getattr(block, "text", None)
        if text is None:
            values.append(block.model_dump())
            continue
        try:
            values.append(json.loads(text))
        except ValueError:
            values.append(text)
    if len(values) == 1:
        return values[0]
    return values


def _program_failure(
    kind: str,
    detail: str,
    logs: str,
    calls: Sequence[CallRecord],
    hint: str | None = None,
    max_result_chars: int = 0,
    exception: str | None = None,
) -> CheckToolError:
    if any(c.status == "pending" for c in calls):
        detail += (
            " Calls marked pending were still in flight when the"
            " program ended and were cancelled; a pending write may"
            " still have landed, so check before retrying it."
        )
    payload: dict[str, Any] = {
        "error": True,
        "kind": kind,
    }
    if exception:
        payload["exception"] = exception
    payload.update(detail=detail, logs=logs)
    if hint:
        payload["hint"] = hint
    room = call_log_room(len(json.dumps(payload, default=str)), max_result_chars)
    return CheckToolError({**payload, **call_log(calls, room)})


def call_log_room(output_chars: int, max_result_chars: int) -> int:
    """The characters a call log may take beside output_chars of other output.

    The call log counts toward the run_code result budget, so it gets what
    the rest of the response leaves of it, and never more than
    MAX_CALL_LOG_CHARS. A max_result_chars of 0 means no budget.
    """
    if not max_result_chars:
        return MAX_CALL_LOG_CHARS
    left = max_result_chars - output_chars - _ENVELOPE_CHARS
    return max(0, min(MAX_CALL_LOG_CHARS, left))


class ProgramFailed(Exception):
    """A program that did not finish, as a backend reports it to CodeRunner.run.

    exception is the class name of what ended it, when known: the program's
    own exception (see program_exception_name) or, for a sandbox_error, the
    host's. It is logged, so it never carries the exception's message.
    """

    def __init__(
        self, kind: str, detail: str, logs: str = "", exception: str | None = None
    ) -> None:
        super().__init__(detail)
        self.kind = kind
        self.detail = detail
        self.logs = logs
        self.exception = exception


# Not a built-in, but the class a failed check.* call raises in a program.
_PROGRAM_EXCEPTIONS = frozenset({"APIError"})


def program_exception_name(name: Any) -> str | None:
    """The class of a program's exception, as it is safe to log.

    A built-in exception class (KeyError, NameError, ...) or check.APIError
    keeps its name. Any other name, a class the program defined or one a
    program forged on the runner's socket, reads as "other": the program
    chooses those names, so they could hold anything. None when the runner
    did not say, as one built before it reported the class does not.
    """
    if not isinstance(name, str):
        return None
    if name in _PROGRAM_EXCEPTIONS:
        return name
    builtin = getattr(builtins, name, None)
    if isinstance(builtin, type) and issubclass(builtin, BaseException):
        return name
    return "other"


def timeout_detail(timeout: float) -> str:
    return (
        f"The program did not finish within {timeout:g} seconds. "
        "Make fewer or more parallel calls."
    )


class CodeRunner:
    """Runs programs against the tools in a ToolIndex, honoring a ToolFilter."""

    def __init__(
        self, index: ToolIndex, settings: CodeModeSettings | None = None
    ) -> None:
        self._index = index
        self._settings = settings or CodeModeSettings.from_env()
        # Each program holds a MicroVM; cap them across requests.
        self._programs = asyncio.Semaphore(self._settings.max_programs)

    @property
    def settings(self) -> CodeModeSettings:
        return self._settings

    def visible_entries(
        self,
        tool_filter: ToolFilter,
        *,
        toolset: str | None = None,
        tools: Sequence[str] | None = None,
    ) -> list[ToolEntry]:
        """Tools the caller may see, for get_stubs."""
        wanted = set(tools) if tools else None
        return [
            entry
            for entry in self._index.entries.values()
            if tool_filter.is_tool_allowed(entry.name, entry.toolset)
            and (toolset is None or entry.toolset == toolset)
            and (wanted is None or entry.name in wanted)
        ]

    def callable_entries(
        self, tool_filter: ToolFilter, writes: Sequence[str] = ()
    ) -> list[ToolEntry]:
        """Tools a program may call: every allowed read tool plus the declared writes."""
        declared = set(writes)
        unknown = declared - set(self._index.entries)
        if unknown:
            raise CheckToolError(
                {
                    "error": True,
                    "kind": "invalid_writes",
                    "detail": f"Unknown tool(s) in writes: {', '.join(sorted(unknown))}",
                }
            )
        entries: list[ToolEntry] = []
        for entry in self._index.entries.values():
            if not tool_filter.is_tool_allowed(entry.name, entry.toolset):
                if entry.name in declared:
                    raise CheckToolError(
                        {
                            "error": True,
                            "kind": "tool_unavailable",
                            "detail": (
                                f"Tool '{entry.name}' is not available in the "
                                "current configuration"
                            ),
                        }
                    )
                continue
            if entry.is_write and entry.name not in declared:
                continue
            entries.append(entry)
        return entries

    def _host_function(
        self,
        entry: ToolEntry,
        tool_filter: ToolFilter,
        semaphore: asyncio.Semaphore,
        run: ProgramRun,
    ):
        params = tool_parameters(entry.tool.fn)
        names = [p.name for p in params]
        try:
            hints = get_type_hints(entry.tool.fn)
        except Exception:  # an unresolvable annotation costs leniency, not the tool
            hints = {}
        max_calls = self._settings.max_calls
        max_retries = self._settings.max_retries

        async def call(*args: Any, **kwargs: Any) -> Any:
            if len(args) > len(names):
                raise TypeError(
                    f"{entry.name}() takes at most {len(names)} positional "
                    f"arguments ({len(args)} given)"
                )
            arguments = coerce_string_lists({**dict(zip(names, args)), **kwargs}, hints)
            if len(run.calls) >= max_calls:
                run.budget_exceeded = True
                raise RuntimeError(
                    json.dumps(
                        {
                            "error": True,
                            "detail": f"Program exceeded its budget of {max_calls} tool calls.",
                        }
                    )
                )
            record = CallRecord(tool=entry.name, arguments=arguments)
            run.calls.append(record)
            task = asyncio.current_task()
            if task is not None:
                run.tasks.add(task)
            started = time.monotonic()
            # The program filters the page inside the sandbox, so list tools
            # return full records to it rather than the summaries the plain
            # tool path gets (see check_api_list).
            full_records = code_mode_full_records.set(True)
            try:
                while True:
                    try:
                        async with semaphore:
                            # Waiting inside the semaphore keeps the burst
                            # after a pause no larger than the concurrency cap.
                            await run.wait_for_window()
                            result = await self._index.run(
                                entry.name, arguments, tool_filter
                            )
                        break
                    except CheckToolError as e:
                        # Throttled calls, and dropped connections on reads,
                        # are retried here so a program's gather does not
                        # have to know about rate limits. Retrying outside
                        # the semaphore puts the call at the back of the
                        # queue behind calls that have not had a turn.
                        if (
                            e.payload.get("kind") == RATE_LIMITED
                            or not _is_transient(e.payload, is_write=entry.is_write)
                            or record.retries >= max_retries
                        ):
                            raise
                        if _is_throttled(e.payload):
                            # A wait the program cannot sit out would only
                            # end in a timeout that throws every result
                            # away; fail now so the program can keep them.
                            wait = _throttle_wait(e.payload)
                            if wait is not None and not run.can_wait(wait):
                                raise run.exhaust(wait) from e
                        delay = _retry_delay(e.payload, record.retries)
                        record.retries += 1
                        if _is_throttled(e.payload):
                            run.throttle(delay)
                        else:
                            await asyncio.sleep(delay)
            except CheckToolError as e:
                record.status = "error"
                record.error = e.payload
                # check.APIError inside the program: a RuntimeError whose
                # message is still the JSON payload, with status_code and
                # type as attributes so a program can branch on a 404
                # without parsing the message.
                raise APIError(e.payload) from e
            except (ToolError, ValidationError, ValueError) as e:
                record.status = "error"
                record.error = str(e)
                message = str(e)
                if "validation error" in message:
                    # A wrong or missing argument name is fixed by reading the
                    # signature, so give it rather than a get_stubs round trip.
                    message += f"\n{entry.name} takes: {render_signature(entry)}"
                raise ValueError(message) from e
            else:
                record.status = "ok"
            finally:
                code_mode_full_records.reset(full_records)
                if task is not None:
                    run.tasks.discard(task)
                record.duration_ms = int((time.monotonic() - started) * 1000)
                await run.finished(record)
            return _decode(result)

        call.__name__ = entry.name
        call.__qualname__ = entry.name
        return call

    async def run(
        self,
        code: str,
        tool_filter: ToolFilter,
        writes: Sequence[str] = (),
        on_call: CallListener | None = None,
    ) -> dict[str, Any]:
        """Run a program and return its value, printed output, and call trace.

        on_call is awaited after each tool call finishes, with its record and
        the number of calls finished so far, so the caller can report progress
        while the program runs. Raises CheckToolError, with the trace so far,
        when the program raises or exhausts a budget. Waiting for a free
        program slot does not count against the time budget.
        """
        entries = self.callable_entries(tool_filter, writes)
        code = await_asyncio_run(code)
        program = ProgramRun(on_call=on_call)
        semaphore = asyncio.Semaphore(self._settings.concurrency)
        functions = {
            entry.name: self._host_function(entry, tool_filter, semaphore, program)
            for entry in entries
        }
        async with self._programs:
            started = time.monotonic()
            program.deadline = program_deadline(started, self._settings.timeout_secs)
            program.timeout_secs = self._settings.timeout_secs
            try:
                value, logs = await _microvm().execute(
                    code,
                    functions,
                    self._settings.microvm_image,
                    self._settings.timeout_secs,
                )
            except ProgramFailed as e:
                notes = missing_member_notes(
                    [e.detail], self._index.entries, tool_filter, writes
                ) + api_error_notes([e.detail])
                kind, hint = e.kind, sandbox_hint(e.detail)
                if (
                    kind == "runtime_error"
                    and program.rate_limited_until is not None
                    and died_of_rate_limit(e.detail)
                ):
                    kind, hint = RATE_LIMITED, RATE_LIMITED_HINT
                elif (
                    kind == "runtime_error"
                    and program.budget_exceeded
                    # The budget error reaches the program as a RuntimeError;
                    # a program that caught it and died of something else
                    # stays a runtime_error. A runner that does not name the
                    # class gets the benefit of the doubt.
                    and e.exception in (None, "RuntimeError")
                ):
                    kind = "call_budget_exceeded"
                raise _program_failure(
                    kind,
                    "\n".join([e.detail, *notes]),
                    e.logs,
                    program.calls,
                    hint,
                    self._settings.max_result_chars,
                    e.exception,
                ) from e
            finally:
                # Whatever ended the program, nothing it started may outlive
                # it: a call still in flight would otherwise finish in the
                # background and report progress to a request that has
                # already answered.
                program.close()

        output_chars = len(
            json.dumps({"result": value, "logs": logs}, indent=2, default=str)
        )
        room = call_log_room(output_chars, self._settings.max_result_chars)
        outcome: dict[str, Any] = {
            "result": value,
            "logs": logs,
            **call_log(program.calls, room),
            "duration_ms": int((time.monotonic() - started) * 1000),
        }
        if value is None and not program.calls:
            if names := unawaited_coroutines(code):
                outcome["hint"] = (
                    f"The program defines {', '.join(names)} but never calls "
                    f"it, so nothing ran. End the program with await "
                    f"{names[0]}()."
                )
        return outcome
