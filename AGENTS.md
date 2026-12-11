# AGENTS.md

## Cursor Cloud specific instructions

This repo is `mcp-server-check`: a Python (>=3.10) package providing both an **MCP server**
(`mcp-server-check`) and a **CLI** (`check`) for the Check Payroll API. It is managed with
[`uv`](https://docs.astral.sh/uv/); dependencies are locked in `uv.lock`. There is no
database, frontend, or other service — the only "backend" it talks to is the remote Check API
(`https://sandbox.checkhq.com` by default).

The update script runs `uv sync --frozen`, so dependencies and the `.venv` are already in place
when a session starts. Run all commands through `uv run` (they execute inside `.venv`).

### Lint / test / build (see `.github/workflows/ci.yml`)
- Lint: `uv run ruff check src/ tests/` and `uv run ruff format --check src/ tests/`
- Tests: `uv run pytest tests/` — about 1,200 tests. Tests need **no** API key or network; HTTP is
  mocked with `respx`.
- Optional git hooks mirroring CI lint: `uv run pre-commit install` (config in `.pre-commit-config.yaml`).

### Running the services
- MCP server: `uv run mcp-server-check`. **Requires `CHECK_API_KEY`** (exits with an error
  otherwise). Defaults to stdio transport. Code mode (`get_stubs` and `run_code`) is the
  default wherever `CHECK_CODE_MICROVM_IMAGE` names an image, since `run_code` runs each
  program in CPython in a Lambda MicroVM (needs `uv sync --extra code`). Without an image,
  as on any local run, the server falls back to dynamic mode (3 meta-tools: `search_tools`,
  `list_toolsets`, `run_tool`). Env knobs: `CHECK_TOOL_MODE=all` (legacy all-tools),
  `CHECK_CODE_MODE=0` (serve dynamic mode even with an image; the `x-mcp-code-mode` header or
  `code_mode` query parameter switches it either way per request); budgets via
  `CHECK_CODE_TIMEOUT_SECS`, `CHECK_CODE_MAX_CALLS`, `CHECK_CODE_CONCURRENCY`,
  `CHECK_CODE_MAX_RETRIES`, `CHECK_CODE_MAX_PROGRAMS`; tests run programs in a local runner,
  the `local_microvm` fixture in `tests/conftest.py`, which sets an image, so a test that
  wants dynamic mode there sets `CHECK_CODE_MODE=0`), `CHECK_TRANSPORT`, `CHECK_API_BASE_URL`, `CHECK_READ_ONLY`,
  `CHECK_TOOLSETS`, `CHECK_TOOLS`, `CHECK_EXCLUDE_TOOLS`, `CHECK_EXCLUDE_MONEY_MOVEMENT`,
  `CHECK_EXCLUDE_DESTRUCTIVE`, `CHECK_PREVIEW_TOOLSETS`.
- Preview toolsets are hidden unless opted into via
  `CHECK_PREVIEW_TOOLSETS`, the `x-mcp-preview-toolsets` header, the `preview_toolsets`
  query parameter, or the CLI's `--preview-toolsets`.
- CLI: `uv run check ...` (see `CLI.md`). The CLI picks its environment with `--env` or
  `CHECK_ENV`; the MCP server ignores `CHECK_ENV`. `check --help`, `check --version`, and
  `check init <target>` work without a key; any command that hits the API needs `CHECK_API_KEY`
  (passed via `--api-key` or env). Defaults to the **sandbox** environment.

### Non-obvious notes
- Tests and `--help`/`init` work offline; live API calls (and starting the MCP server) require a
  valid `CHECK_API_KEY` secret.
- **Prefer a sandbox key for testing.** Sandbox (`https://sandbox.checkhq.com`) is the default
  environment for both the CLI and MCP server, supports the `simulate-*` endpoints, and write
  operations there move no real money. A production key (`--env production` /
  `https://api.checkhq.com`) touches real payroll data — only use it for read-only checks.
- To exercise tool round-trips without any key, mock the HTTP layer with `respx` (as the tests do)
  and drive the in-memory server via `fastmcp`'s `Client(mcp)`.
- `pyproject.toml` requires `fastmcp>=3.4.4` (tool errors rely on its per-error
  `log_level`), and `uv.lock` pins the version the hosted connector runs; use
  `uv sync --frozen` to stay consistent with CI.
