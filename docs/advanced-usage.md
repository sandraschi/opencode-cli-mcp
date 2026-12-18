# Advanced Usage

> All examples use the portmanteau tools (`opencode_runs`, `opencode_sessions`,
> `opencode_system`). The legacy atomic aliases (`opencode_run_agent`,
> `opencode_get_run_status`, …) are deprecated and will be removed in 0.3.0.

## Async Agent Workflows

### Pattern 1: Launch → Poll → Review

```python
# Step 1: Launch agent in background
result = await opencode_runs(
    action="start",
    prompt="Add error handling to all API routes in src/api/",
    wait=False,
)
job_id = result["data"]["job_id"]
# → { success: true, data: { job_id: "abc123", status: "running" } }

# Step 2: Poll until done (5-10s cadence - tighter polling adds load only)
import asyncio

while True:
    status = await opencode_runs(action="status", job_id=job_id)
    if status["data"]["status"] in ("completed", "failed"):
        break
    await asyncio.sleep(5)

# Step 3: Review what changed
sessions = await opencode_sessions(action="list")
latest = sessions["data"]["sessions"][0]["id"]
diff = await opencode_sessions(action="diff", session_id=latest)
```

### Pattern 2: Multi-Agent Parallel

```python
# Launch multiple agents concurrently
tasks = [opencode_runs(action="start", prompt=f"Implement feature {f}", wait=False) for f in ["auth", "logging", "tests"]]
results = await asyncio.gather(*tasks)
job_ids = [r["data"]["job_id"] for r in results]

# Poll all
while True:
    statuses = await asyncio.gather(*[opencode_runs(action="status", job_id=j) for j in job_ids])
    if all(s["data"]["status"] in ("completed", "failed") for s in statuses):
        break
    await asyncio.sleep(5)
```

### Pattern 3: Plan with Claude, Implement with opencode

```mermaid
sequenceDiagram
    Claude->>opencode: opencode_runs(action="start", "fix the bug in parser.py")
    opencode-->>Claude: { job_id: "abc" }
    loop poll
        Claude->>opencode: opencode_runs(action="status", "abc")
        opencode-->>Claude: { status: "running", stdout: "..." }
    end
    Claude->>opencode: opencode_sessions(action="diff", "session-xyz")
    opencode-->>Claude: { diff: files changed }
    Note over Claude: Reviews code, then continues
    Claude->>opencode: opencode_sessions(action="send", "session-xyz", "Now add tests")
```

## Session Analysis

```python
# See raw diff
diff = await opencode_sessions(action="diff", session_id="session-xyz")

# Review message history
messages = await opencode_sessions(action="messages", session_id="session-xyz")
for m in messages["data"]["messages"]:
    print(f"{m['info']['role']}: {m['parts']}")
```

## Batch Operations

```python
# Cancel all running runs
runs = await opencode_runs(action="list")
for run in runs["data"]["runs"]:
    if run["status"] == "running":
        await opencode_runs(action="cancel", job_id=run["job_id"])
```

## Multiple Projects

```python
# Run agent in specific project
result = await opencode_runs(
    action="start",
    prompt="Update dependencies",
    project="D:/projects/myapp",
)

# Check current project context
project = await opencode_system(action="project")
```

## Session Management Between Projects

OpenCode sessions are scoped to the project directory where you start them. To move session context between projects:

### Export / Import

```bash
# 1. Export a session from the current project
opencode export <session-id>   # → writes session.json

# 2. Switch to target project
cd /path/to/other/project

# 3. Import and resume
opencode import session.json
```

### Share URL → Import

```bash
# Share a session first (or copy an existing share URL)
opencode run --share "Explain this codebase"
# → https://opncd.ai/s/abc123

# From another project, import the share
opencode import https://opncd.ai/s/abc123
```

### MCP Tool: Continue Sessions Cross-Project

```python
import subprocess, json

# Export current session
out = subprocess.run(["opencode", "export", session_id], capture_output=True, text=True)
session_data = json.loads(out.stdout)

# Import into another project (via shell - opencode import reads from file)
with open("/tmp/session.json", "w") as f:
    json.dump(session_data, f)
subprocess.run(["opencode", "import", "/tmp/session.json"], cwd="D:/other/project")
```

Sessions preserve conversation history and tool output but re-initialize against the target project's codebase structure on import. Useful for handing off context between repos without losing the reasoning chain.

## OpenCode Custom Tools

`.opencode/plugins/opencode-cli-mcp-tools.ts` is one OpenCode 2.4.5 plugin. Copied into an opencode project's `.opencode/plugins/` directory, it gives the LLM direct access to MCP fleet management, session inspection, and system diagnostics.

### Available Tools

| Tool Name | Call Pattern |
|-----------|-------------|
| `fleet_status` | `"Check which fleet servers are running"` |
| `fleet_launch` | `"Launch the app on port 10770"` |
| `sessions_list` | `"List my opencode sessions"` |
| `sessions_diff` | `"Show what files changed in session abc"` |
| `sessions_files` | `"Show files touched in session abc"` |
| `runs_list` | `"List recent agent runs"` |
| `runs_status` | `"Check status of run abc123"` |
| `system` | `"Show system resources"` |
| `providers` | `"List configured LLM providers"` |
| `tools` | `"List all MCP tools"` |

### Installation

```powershell
Copy-Item .opencode\plugins\opencode-cli-mcp-tools.ts your-project\.opencode\plugins\
```

Restart opencode. The plugin registers its tools on startup, and the LLM calls them by name when the task matches.

### How They Work

The plugin uses `@opencode/plugin` (`Plugin.define` and `ctx.tool.transform`). On invocation, the tools call `http://127.0.0.1:10951/api/*` on the FastAPI backend, which either proxies to opencode serve or queries the local job store. The backend must be running (`.\start.ps1` or `uv run python -m api.main`).

### Viewing Tool Source

Browse all tools with source code at `http://localhost:10950/oc-tools` in the webapp, or query the API directly:

```bash
curl http://127.0.0.1:10951/api/opencode-tools       # list all
curl http://127.0.0.1:10951/api/opencode-tools/fleet_status  # single tool source
```
