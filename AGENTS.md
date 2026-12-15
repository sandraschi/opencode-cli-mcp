# opencode-cli-mcp - Agent Guide

## Overview

MCP server wrapping the [opencode](https://opencode.ai) CLI (`opencode serve`) for AI agent
orchestration: launch/poll/review agent runs, session CRUD + diff, offline session depot over
the opencode SQLite DB, `.mcpb` installs, and graceful shutdown. Ships a unified FastAPI backend
(REST `/api/*` + FastMCP `/mcp` on one port) and a Vite/React fleet-standard dashboard.

## Quick-Ref Commands

| Command | What it does |
|---------|--------------|
| `just serve` | Run MCP server (stdio) |
| `just api` | Run unified backend (`api.main`, :10951) |
| `just web` | Run Vite frontend (:10950) |
| `just certify` | All gates: ruff, pytest, pyright, tsc, biome |
| `just test` / `just check` | pytest / ruff check + format |
| `.\start.ps1` | Full stack: opencode serve + backend + frontend |

## Ports

| Port | Service |
|------|---------|
| 10950 | Frontend (Vite) |
| 10951 | Unified backend (REST `/api/*` + MCP `/mcp`) |
| 4097 | backend-owned opencode serve (NOT 4096 — the desktop app's password-locked serve lives there) |

## Standards

- FastMCP 3.2+ portmanteau tool pattern - tools use `operation` enum param; responses are
  structured dicts with `success`, `message`, domain-specific fields.
- 6 primary tools (`opencode_runs`, `opencode_sessions`, `opencode_depot`, `opencode_system`,
  `opencode_mcpb_install`, `opencode_shutdown`) + 15 legacy atomic aliases (0.3.0 removes them).
- Dual transport: stdio (Claude Desktop) + unified HTTP backend (`api.main`).
- See [mcp-central-docs](https://github.com/sandraschi/mcp-central-docs) for fleet-wide standards.

## Key Files

| File | Purpose |
|------|---------|
| `src/opencode_cli_mcp/server.py` | FastMCP app + `http_app` (CORS-wrapped ASGI) |
| `src/opencode_cli_mcp/client.py` | httpx client → opencode 2.x serve (`/api/*`, Basic auth, pinned serve password); `OPENCODE_BINARY` resolution |
| `src/opencode_cli_mcp/depot.py` | Session depot (direct SQLite reads on opencode.db, 1.x and 2.x schemas; 2.x writes via `opencode api`) |
| `src/opencode_cli_mcp/registry.py` | Shared tool definitions |
| `api/main.py` | Unified ASGI app (REST + MCP `/mcp`) |
| `api/routes/capabilities.py` | `/api/health`, `/api/v1/health`, `/api/v1/diagnostics` |
| `web_sota/src/store.ts` | Zustand store (incl. shared `llmProvider`/`llmModel`) |
| `run_server.py` | PyInstaller entry point (`OPENCODE_CLI_MCP_PORT` → HTTP) |


## Fleet rules: line endings and branches

- Line endings are LF only (UTF-8, no BOM); only `.bat` and `.cmd` keep CRLF. The repo's
  `.gitattributes` (`* text=auto eol=lf`) and `.editorconfig` enforce this; do not remove or
  loosen them. If a tool wrote CRLF, convert your own files back to LF before committing, and
  never commit a whole-file line-ending diff.
- One trunk: work on the default branch. Do not leave `agent/*`, feature or WIP branches behind.
  If a risky change needs isolation, use a short-lived branch or worktree, rebase it onto the
  trunk, merge it and delete it before you finish.
- Before pushing, `git fetch` and rebase onto the remote trunk. Never force-push the trunk.
- Full rules: `mcp-central-docs/templates/agent_kit/AGENTS.md` and
  `mcp-central-docs/standards/GIT_AND_GITHUB.md`.
