# Development — opencode-cli-mcp

## Layout

| Path | Purpose |
|------|---------|
| `src/opencode_cli_mcp/` | FastMCP server (`server.py`), depot (`depot.py`), RAG (`rag.py`), backups (`backup.py`), serve client (`client.py`), tools (`tools/`) |
| `api/` | Unified FastAPI backend (`main.py` + `routes/`); mounts the MCP app at `/` |
| `web_sota/` | Vite/React dashboard (npm shop: `npm ci`, `npm run biome:ci`, `npx tsc --noEmit`) |
| `native/` | Tauri shell (NSIS target) |
| `sidebar/` | AHK desktop companion (outside the `.mcpb`; see `docs/SIDEBAR.md`) |
| `mcpb/` | Bundle staging (`pack.ps1` wipes + recopies `src/` before pack) |

## Gates (all must pass)

```powershell
uv run ruff check src api
uv run ruff format src api --check
uv run pyright src api
uv run pytest tests -q          # 158 tests, coverage gate 30%
```

Web: `npm run biome:ci`, `npx tsc --noEmit` in `web_sota/`. Full pass: `just certify`.

## Running

- `just serve` — MCP server (stdio, for Claude Desktop).
- `just api` — unified backend on :10951.
- `just web` — frontend on :10950.
- `.\start.ps1` — full stack (engine or standalone fallback with port clearing,
  `uv sync` guard, and `/api/v1/health` readiness gate).

## Backend debugging

- Health: `GET /api/v1/health`, diagnostics: `GET /api/v1/diagnostics`.
- The backend autostarts its own `opencode serve` on :4097 on first serve-dependent
  call. If status shows Offline, check the `opencode` CLI resolves:
  `fleet-start.config.ps1` pins `OPENCODE_BINARY` to the scoop shim
  (`shutil.which` fallback) since service shells lack shims on PATH, and that it
  is opencode 2.x (`opencode --version`). A serve the MCP did not start
  squatting :4097 (401s) blocks respawn - kill the holder. The tool message
  names the cause (`client.last_error`); spawned serve output is in
  `%LOCALAPPDATA%\opencode-cli-mcp\serve.log`.
- `client.py` speaks the opencode 2.x API (`/api/*`, `{"data": ...}`
  envelopes, cursor paging, mandatory Basic auth) and normalizes responses to
  the shapes tools, routes and the webapp were written against: health from
  `/api/info` as `{healthy, version, ...}` (`get_server_status` adds
  `status: "ok"`), messages gain `role` / `info` / `parts`, config documents
  merge into one dict with `mcp.servers` flattened to `mcp.<name>`, MCP status
  keyed by name. Change the normalizers there, not the consumers. The live
  OpenAPI spec is `GET /openapi.json` on the serve (authenticated).
- `send_message` is async in 2.x (`POST /api/session/{id}/prompt` returns the
  queued inbox entry); poll messages for the reply.
- Autobackup runs deferred (5-min grace) in a worker thread — never inline in the
  event loop (a 9GB synchronous copy once froze all request handling). Same rule
  for every depot/DB-touching route: `asyncio.to_thread` (2026-10-05: inline
  depot scans on an 11GB DB wedged health to 16.8s).
- Tests run against `src/` (editable-install guard in CI); if pytest passes but the
  app misbehaves, re-check which `opencode_cli_mcp` gets imported.
