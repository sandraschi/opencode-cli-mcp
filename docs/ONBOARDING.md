# Onboarding - opencode-cli-mcp

The server delegates implementation work to **opencode**, so the
onboarding goal is: opencode serve running, MCP client connected,
first agent run green.

## 1. Prerequisites

| Requirement | Check |
|---|---|
| Python 3.12+ | `python --version` |
| opencode CLI | `opencode --version` (install: `scoop install opencode` or `npm i -g opencode-ai`) |
| MCP client | Claude Desktop / Cursor / Windsurf, or the desktop app |

## 2. Quick start (5 minutes)

```powershell
git clone https://github.com/sandraschi/opencode-cli-mcp
cd opencode-cli-mcp
just bootstrap
just start
```

`just start` brings up three processes:

| Process | Port | Purpose |
|---|---|---|
| opencode serve | 4097 | opencode HTTP API (dedicated; autostarted) |
| FastAPI backend | 10951 | REST bridge + MCP HTTP |
| Vite frontend | 10950 | dashboard (opens in browser) |

## 3. First-run verification

1. Dashboard shows **opencode Server: Online** (top KPI).
2. Topbar dot is green (backend connected).
3. Run a first agent:
   - `opencode_system(action="status")` → `startup_probe.opencode_serve: true`
   - `opencode_runs(action="start", prompt="Hello, create hello.txt", wait=true)`
   - `opencode_sessions(action="diff", session_id=...)` → see `hello.txt`

First dashboard load: the DB / cost cards take ~20-30s on a large
opencode.db (multi-GB) - the scan runs lazily and everything else renders
first. That wait is normal, not a hang.

## 4. Desktop app (no dev tools)

Download the NSIS installer. First launch copies `.env.example` to
`%LOCALAPPDATA%\com.sandraschi.opencode-cli-mcp\.env` and opens the
dashboard. The opencode 2.x CLI must be installed separately (the operator
shell does not bundle it: `scoop bucket add versions`, then
`scoop install versions/opencode2`); the backend then starts its own serve.
Do not start `opencode serve` by hand on :4097: 2.x picks a random password
for a serve started without `OPENCODE_SERVER_PASSWORD`, and the backend cannot
log in to it.

## 5. LLM chat

The Chat page auto-detects Ollama (:11434) or LM Studio (:1234).
Start one to enable chat; otherwise set a cloud provider (OpenAI,
Anthropic, Gemini, OpenRouter) in Settings.

## 6. Troubleshooting

- Backend red dot → topbar restart button (desktop shell), `just api`, or `.\start.ps1`.
- `opencode serve` unreachable in status → the backend autospawns its own
  serve on :4097, so restart the backend (`.\\start.ps1`). The status message
  names the cause. If it persists, see docs/TROUBLESHOOTING.md (opencode 2.x
  required, binary resolution, foreign serve squatting the port with 401s).
- See docs/integration-guide.md and docs/USAGE.md for depth.
