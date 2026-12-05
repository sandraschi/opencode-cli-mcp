# Troubleshooting — opencode-cli-mcp

## Every request 500s with `TypeError: 'FastMCP' object is not callable`

Uvicorn is pointed at the raw FastMCP object (`opencode_cli_mcp.server:app`).
The only valid target is the unified app: `api.main:app`
(`fleet-start.config.ps1` → `UvicornTarget`). Fixed 2026-09-15; the config now
carries a comment explaining why.

## Dashboard stuck at "Connecting..." / everything Offline

The backend is up but its event loop is blocked or serve never started:

1. `GET /api/v1/health` — instant `ok`? If it hangs, the loop is blocked
   (fixed 2026-10-05: all depot sqlite calls run in worker threads; earlier
   the 2026-09-15 autobackup freeze: 9GB sync copy in-loop).
2. `opencode serve` unreachable with `Sessions ?` — the backend autostarts its
   own serve on :4097, so this means autostart failed or the serve died:
   - no `opencode` CLI on PATH (scoop shims are missing from service shells).
     Fixed 2026-10-05: `fleet-start.config.ps1` pins `OPENCODE_BINARY` to the
     full shim path. `scoop install opencode`, then restart the backend.
   - a serve the MCP did not start is squatting :4097 (401s): started by hand,
     by an older backend, or under a different `OPENCODE_SERVER_PASSWORD`. The
     client will not spawn over it (the port is taken) and says so in the tool
     message. Kill the :4097 holder; the next serve-dependent call respawns it
     with the MCP's own password.
   - the spawned serve exited: its output is in
     `%LOCALAPPDATA%\opencode-cli-mcp\serve.log`.
3. Port squatting — an old backend still holds :10951 (`start.ps1` clears ports;
   otherwise stop the owning PID).

## `EADDRINUSE` on restart

Kill the holder: `Get-NetTCPConnection -LocalPort 10951` → `Stop-Process`.
`start.ps1` does this automatically.

## "can't find opencode server" / "not an opencode v2 API"

opencode-cli-mcp requires opencode **2.x** (since 2026-12-05). The 2.x serve
API lives under `/api/*` and answers every other path, including all v1 paths
such as `/global/health` and `/session`, with the web UI as `200 text/html`.

- Message says `not an opencode v2 API (opencode < 2.0 on this port?)`: a v1
  serve owns the port, or `OPENCODE_BINARY` points at a v1 CLI. Check
  `opencode --version`; the npm package `opencode-ai` is still 1.x, v2 comes
  from scoop (`scoop bucket add versions`, `scoop install versions/opencode2`).
  Kill the v1 serve on :4097 and restart the backend.
- Running an older opencode-cli-mcp against a v2 serve gives the reverse
  symptom: health "passes" on the HTML page and every real call fails. Update
  opencode-cli-mcp and restart the stdio server and the backend.

## Serve returns 401

opencode 2.x serve always requires Basic auth (user `opencode`). Without
`OPENCODE_SERVER_PASSWORD` it generates a random password per run and prints it
once on stdout, so a serve started by hand (`opencode serve --port 4097`) cannot
be used by the MCP. The MCP starts its own serve with a pinned password
(`OPENCODE_SERVER_PASSWORD`, else `OPENCODE_CLI_MCP_SERVE_PASSWORD`, else the
generated one in `%LOCALAPPDATA%\opencode-cli-mcp\serve_password`). Either stop
the foreign serve, or set `OPENCODE_CLI_MCP_SERVE_PASSWORD` to its password.

The desktop app's serve on :4096 is the same story: to talk to it instead, point
`OPENCODE_SERVE_URL` at it and set `OPENCODE_SERVER_PASSWORD` (+ optional
`OPENCODE_SERVER_USERNAME`).

## `opencode_runs start` fails with an unknown flag

opencode 2.x `run` dropped `--dir` and `--variant`. The MCP runs the CLI in the
project directory (cwd) and sends the variant as `--model provider/model#variant`.
A `variant` without a `model` is rejected because 2.x has no flag for it.

## RAG endpoints 503 / `RAGUnavailableError`

`fastembed`/`lancedb`/`pyarrow` missing or disabled (`OPENCODE_CLI_MCP_RAG_ENABLED`).
`uv sync --extra rag`. First index downloads the embedding model (slow once).

## Restore refused while serve runs

By design (a live server resurrects rows). Stop serve first or pass force — see
`opencode_backups(action="restore")`.
