# Tools — opencode-cli-mcp

Seven primary portmanteaus (plus 15 legacy aliases slated for removal in 0.3.0).
Every tool returns `{success, message, data}`.

| Tool | Purpose | Key actions |
|------|---------|-------------|
| `opencode_runs` | Delegate work to opencode agents | `start` (prompt; `project` (run cwd), `model` provider/model, `agent`, `variant` (needs `model`; sent as `provider/model#variant`), `thinking`, `auto` for unattended runs, `session_id` / `continue_session` / `fork` to iterate, `files` attachments; wait flag → job_id), `status`, `list`, `cancel` |
| `opencode_sessions` | Live session CRUD over `opencode serve` (2.x API) | `list`, `get`, `messages`, `send` (queues the prompt and returns; poll `messages` for the reply), `diff`, `rename`, `delete`, `export`, `share` / `unshare` (unlisted pages, offline-capable) |
| `opencode_depot` | Eternal memory over `opencode.db` (works offline) | `list`, `get`, `search` (LIKE over message JSON, ranked: recency + exact-project + title + star; filters `query`/`project`/`timeframe_days`/`date_from`/`date_to`/`starred`/`tag`/`include_archived`), `star` / `unstar`, `tag_add` / `tag_remove` / `tags`, `export` (md/html/docx), `memops` (frontmatter note -> advanced-memory inbox), `rag` / `rag_index` / `rag_status`, `archive`, `unarchive`, `rename`, `delete`, `stats` |
| `opencode_backups` | Depot + config safety | `create`, `list`, `prune`, `restore` (guarded while serve runs), `status` |
| `opencode_system` | Server self-knowledge | `status` (serve reachability, providers, counts), `providers`, `project`, `mcp_pulse`, `config_drift` |
| `opencode_mcpb_install` | Install `.mcpb` bundles into opencode config | unpack manifest, merge server entry, dry-run support |
| `opencode_shutdown` | Graceful self-termination | reason-tagged shutdown for agents |

Prefab cards (`app=True`) on runs/status/sessions list tools render in-chat.
MCP endpoint: `/mcp` on the unified backend (:10951) or stdio via `just serve`.
REST mirrors live under `/api/*` (see `docs/USAGE.md` and `GET /docs` on a running
backend).
