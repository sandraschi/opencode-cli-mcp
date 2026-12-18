# Changelog

## 0.2.12 - 2026-12-18

Requires OpenCode 2.x. 0.2.11 speaks the 1.x serve API and the frozen 1.x depot tables, so a current OpenCode install cannot use that release.

### Fixed
- Sessions page: opening a card asked the live serve and stayed on the overview tab, so the conversation never appeared. The transcript now comes from the offline depot and opens with the card.
- Desktop sidebar: the panel attaches to `opencode-desktop.exe` (OpenCode 2.6) and still matches an older `OpenCode.exe`. The session list reads the current 6-column helper row, the helper runs with the repo virtualenv Python when it exists, and the preview pass that stalled the panel on every refresh is off.
- "can't find opencode server" on opencode 2.x: the client spoke the v1 serve
  API, but v2 moved it under `/api/*`, wraps responses in `{"data": ...}`,
  always requires Basic auth, and answers every old path with the web UI
  (200 text/html), so health checks passed on HTML and real calls failed.
  `client.py` now speaks v2 (`/api/info`, `/api/session` with cursor paging,
  `/api/session/{id}/prompt`, `/api/location`, `/api/mcp`, `/api/config`) and
  normalizes responses to the shapes tools, routes and the webapp already
  use (messages gain `role`/`info`/`parts`; config documents merge into one
  dict with `mcp.servers` flattened and `disabled` mapped to `enabled`; MCP
  status keyed by server name).
- Serve auth: v2 serve picks a random password per run unless
  `OPENCODE_SERVER_PASSWORD` is set. The client now pins one (env
  `OPENCODE_SERVER_PASSWORD`, then `OPENCODE_CLI_MCP_SERVE_PASSWORD`, else a
  generated one persisted in `%LOCALAPPDATA%/opencode-cli-mcp/serve_password`,
  shared by the stdio server and the backend) and passes it to the serve it
  spawns. Spawned serve output goes to `serve.log` in the same folder instead
  of being discarded.
- Tools report why serve is unavailable (unreachable, 401 from a foreign
  serve, non-v2 API on the port, spawn exit) instead of "not running"; the
  client no longer tries to spawn over a serve it cannot authenticate.
- DB restore guard: a serve answering 401 now counts as running and blocks a
  restore (it is still a live writer of opencode.db).
- `opencode_runs start`: v2 `opencode run` dropped `--dir` and `--variant`.
  The project is now the process cwd, and the variant is sent as
  `--model provider/model#variant` (variant without model is rejected).
- `launch_ui` modes `serve`/`web` go through the shared client (v2 has no
  `web` subcommand; serve hosts the web UI) so the serve gets the known
  password.

- Depot on opencode 2.x (2026-12-06): every depot read used the 1.x tables
  `session` / `message` / `part`, which a 2.x database keeps frozen at the
  upgrade (on Goliath since 2026-11-17). List, get, transcript, search,
  stats, usage series and both RAG indexes therefore stopped at that date,
  and offline rename/archive/delete wrote to tables nothing reads any more.
  The depot now picks the 2.x tables (`session_v2`, `session_message`,
  `session_part`) whenever `session_v2` exists; 1.x databases still work.
  Transcripts and the indexes read assistant text inline from
  `session_message.data.content` or from `session_part` (newer rows), and
  the code index takes changed files from `snapshot.files`.
- Depot writes on opencode 2.x go through `opencode api` (PATCH / DELETE
  `/api/session/{id}`) to the running background service instead of the
  database, because 2.x keeps an event log beside the session rows. No
  password is read; a 404 reports "not found", any other failure raises a
  clear error. Verified live: rename, archive, unarchive and delete of a
  throwaway session.
- Transcript search on 2.x counts only prose hits (user text, assistant text
  entries) in SQL, so file paths and tool calls containing the term no
  longer crowd out real hits; without a time filter it widens newest-first
  (30 days, 180 days, all time) and stops at `limit`. On Goliath's 15 GB
  database common terms return 10 hits in about 0.4 s; a term with few or no
  hits still scans all 2.1 GB of message JSON (30 s warm, minutes cold).

### Changed
- `send_message` is asynchronous on v2: it returns the queued inbox entry,
  not the assistant reply; poll messages for the answer.
- Project custom tools are one OpenCode 2.4.5 plugin
  (`.opencode/plugins/opencode-cli-mcp-tools.ts`) instead of the v1
  `.opencode/tools/*.ts` files.
- Default DeepSeek model id is `deepseek-flash`. The retired
  `deepseek-chat` / `deepseek-reasoner` ids and the `deepseek-v4-flash`
  alias are gone from the defaults.
- The HTTP server binds `127.0.0.1` by default, and CORS origins are scoped.

### Docs
- README, INSTALL path, CLAUDE.md, llms(-full).txt, docs/ (CONFIGURATION,
  TROUBLESHOOTING, DEVELOPMENT, ONBOARDING, TOOLS), agent prompts and the
  webapp Help page updated for opencode 2.x: install via scoop
  `versions/opencode2` (npm `opencode-ai` is still 1.x), do not hand-start
  serve on :4097, new env vars `OPENCODE_CLI_MCP_SERVE_PASSWORD` /
  `OPENCODE_CLI_MCP_MAX_SESSIONS`, `serve.log`, async `send`, `run` flag
  changes, new troubleshooting entries (401, "not an opencode v2 API").
  The user guide no longer claims `just start` launches serve (the backend
  starts it on demand).

## 0.2.11 - 2026-10-21

### Added
- `GET /api/v1/request-log` plus an ASGI middleware that records every HTTP
  request (method, path, status, duration) in a bounded in-memory ring, with a
  cumulative count. This closes the last release-gate gap: CUA-NSIS's
  backend-receipt phase previously reported a vacuous pass because no such
  endpoint existed. It now measures real webview traffic during the nav walk.
  The endpoint exempts itself so polling cannot inflate the evidence; state is
  process-lifetime and intentionally not persisted.

### Notes
- 0.2.10 is superseded: its installer is functionally identical apart from this
  diagnostic endpoint, but its backend-receipt proof was vacuous. Use 0.2.11.

## 0.2.10 - 2026-10-21

First release since 0.2.3. Includes everything in the Unreleased sections
below, plus the changes that closed this release:

### Added
- `opencode_runs start` takes `model`, `agent`, `variant`, `thinking`, `auto`,
  `session_id` / `continue_session` / `fork`, and `files` attachments. Before
  this every run used opencode's default model and unattended runs stalled on
  permission prompts.
- Depot favourites: `star`/`unstar`, `tag_add`/`tag_remove`/`tags` on
  `opencode_depot`, backed by a sidecar DB (`~/.local/share/opencode-cli-mcp/meta.db`)
  that never writes `opencode.db`. Starred hits rank higher.
- `export` (md / html / docx via LibreOffice) and `memops` (frontmatter note
  into the advanced-memory inbox) depot actions, plus REST equivalents.
- Sessions and History pages: favourites filter, tag dropdown, tags-first sort,
  batch-free tag editor, export and memops buttons, grid/list toggle.
- `BIND_LAN` / `FLEET_BIND_HOST` for iPad over Tailscale, with CGNAT-scoped
  firewall guidance in `docs/CONFIGURATION.md`.

### Fixed
- The 0.2.10 installer's frozen backend was dead on arrival: PyInstaller ran
  from a standalone interpreter (no fastapi/uvicorn) and the spec stripped
  `.dist-info`, crashing pydantic and opentelemetry on metadata lookups. See
  `BUILD_LOG.md`.
- Packaged webapp called a relative `/api` inside Tauri and received
  `index.html`; every depot/backup/usage page showed "Unexpected token '<'".

### Release artifacts
- `opencode-cli-mcp-0.2.10.mcpb` (108 KB)
- `opencode-cli-mcp-0.2.10-setup.exe` (116.8 MB, unsigned - SmartScreen needs
  "More info -> Run anyway"). CUA-NSIS 12/12 on this exact installer.

---

## Unreleased - 2026-10-06 (serve-offline false alarms + event-loop wedge)

### Fixed
- Dashboard reported a healthy serve as permanently Offline: serve returns `{healthy: true}` with no `status` key, which the `health.status == "ok"` check could never match. `client.get_server_status` now normalizes to `status: "ok"` (also fixes the `.opencode` providers tool `Server:` line, which read the same missing key).
- Depot sqlite ran inline in async routes: 20s+ scans on an 11GB opencode.db wedged the single worker's event loop (`/health` took 16.8s mid-scan, frontend latched permanently Offline). All depot calls now run via `asyncio.to_thread` (health 104ms mid-scan).
- Serve autostart failed when scoop shims are off PATH (service shells): `fleet-start.config.ps1` pins `OPENCODE_BINARY` to the full shim path. A stale password-locked serve squatting :4097 after a desktop password rotation (401s, blocking respawn) is documented in TROUBLESHOOTING.md.
- Health heartbeat polled `/api/health` every 1s per tab (x2 under StrictMode), flooding the Vite/uvicorn consoles and drowning the Logs ring buffer. Steady-state is now 30s with fast backoff only while offline; health probes are excluded from the ring buffer.
- Dashboard depot stats load lazily with an honest placeholder (first scan of a multi-GB opencode.db takes ~20-30s) and an inline Retry instead of the page-wide amber "backend unreachable".
- Red serve banner no longer says "finish setup" (no such flow exists): it names the condition and the remedy (restart the backend, see Troubleshooting in Help).

## Unreleased - 2026-10-05 (fix: frontend finds backend on any hostname)

### Fixed
- `lib/api.ts` no longer hardcodes `http://127.0.0.1:10951`: same-origin (vite proxy) in every browser context, absolute only inside Tauri. Frontend on `http://goliath:10950` (or any LAN name) can reach the backend again - the old constant died on CORS for every non-localhost hostname.

## Unreleased - 2026-10-05 (share pages: unlisted session publishing)

### Added
- Unlisted share pages: `opencode_sessions(action="share"|"unshare")`, REST `POST|GET|DELETE /api/depot/sessions/{id}/share` + `GET /depot/shares`, public page `GET /share/{token}` (noindex, token URL, revocable). Works offline (renders from opencode.db, never writes it). History page detail view has Publish/Copy/Unshare with a LAN-visibility warning.
- `tests/test_share.py` (4 tests: roundtrip incl. HTML escaping, 404 path, token validation, unshare flows)

## Unreleased - 2026-10-05 (assfix: 78 -> 95 SOTA)

### Added
- Chat page is skill-first: loads GET /api/skills on mount, grounds the persona prompt with the live custom-tool inventory
- Settings GPU opportunity prompt (data-testid="gpu-opportunity"): shows when a real GPU is detected but no local LLM is running
- OpenCodeTools page testids (install section + tools list)

### Fixed
- Sidebar Depot entry renamed History (route /depot and depot namespaces unchanged)
- Logging page contrast: buttons, counts, timestamps bumped to readable slate tones
- justfile VER 0.2.3 -> 0.2.10 (was stale vs pyproject)

### Deferred (known gaps, not this run)
- No literal Inbox page (Sessions/History cover the function)
- No native/hooks.nsh NSIS hooks (revisit with a Tauri build pass)

## Unreleased - 2026-09-27 (assfix: canonical API paths, serve-port unification)

### Added
- Canonical REST aliases: `GET /api/skills`, `GET /api/llm/discover`, `GET /api/llm/models`, `POST /api/llm/chat`, `GET /api/llm/onboarding` (same handlers, no duplication)
- Shared `error_response()` helper with traceback logging; logged fallback probes
- `output_schema` (dialogic shape) on all 7 primary MCP tools
- Dashboard load-error banner with Retry; Antigravity session-start skill
- `renovate.json` (fleet dep auto-bump); justfile `fmt` alias

### Fixed
- Unified opencode serve port on 4097 across code, config, and docs (defaults said 4096 - the desktop app's password-locked serve)

## 0.2.10 - 2026-09-15 (startup reliability + desktop sidebar)

### Added
- **Desktop sidebar companion** (`sidebar/`): AHK docked session list over the
  depot path (palette jump, right-click rename/archive/delete, hover previews,
  cost column). Outside the `.mcpb`; see `docs/SIDEBAR.md`.
- **Docs stack**: `CONFIGURATION.md`, `DEVELOPMENT.md`, `TOOLS.md`,
  `TROUBLESHOOTING.md`. SessionStart hook content (`hooks/hooks.json`) now
  covers depot recall + backups.
- **Onboarding cue**: red under-hero banner when serve is offline
  (`data-testid="onboarding-cue"`).
- justfile aliases: `lint`, `mcpb-pack`, `cua-nsis-test`, `cua-webapp-test`;
  `nav_routes` in cua-nsis-config.json.

### Fixed
- Uvicorn target must be `api.main:app` (raw FastMCP object 500d everything).
- `start.ps1` standalone fallback: port clearing, `uv sync` guard, `/health`
  readiness gate, hidden backend window.
- Autobackup no longer freezes the event loop (5-min grace + worker thread).
- Serve binary re-resolved at spawn time (CLI installed while running now found).
- Web gates: `vite/client` types (tsc), biome format/import order, valid JSX
  suppression comments; `T20` print-ban enforced with CLI per-file-ignores.
- Version alignment: all pins 0.2.3 → 0.2.10 (pyproject, API, capabilities,
  glama, webapp, Tauri, manifest).

## 0.2.9 - 2026-08-02 (Usage page: token/cost time series)

### Added
- **Usage page** (`/usage`): daily token + cost series from assistant
  messages, with:
  - stat cards: tokens (in/out/reason + cache reads), cost (est + stored),
    messages, cumulative est. cost
  - hand-rolled SVG area charts (no chart dependency): tokens per day
    (stacked/layered, cache-read toggle), cost per day (est vs stored),
    cumulative cost dots
  - 7/30/90/365 day selector, **CSV export** of the daily buckets
- `depot.usage_series(days)` - per-message aggregation into daily buckets
  (time from message.data.time.created), gap-days zero-filled, restated
  cost via `_cost_from_parts` (new shared helper, reused by `_restate_cost`).
- REST `GET /api/depot/usage?days=N` (1-365).
- Dashboard: new **Lifetime Cost** KPI card (est at base rates + stored),
  next to the Eternal Memory card.
- Tests: usage_series buckets + restate-cost math, usage route (157 total).

## 0.2.8 - 2026-08-02 (readable session transcript viewer)

### Added
- Sessions page detail: raw JSON dump replaced with three tabs:
  - **Overview** - readable key/value metadata (agent, model, directory,
    timestamps, cost, tokens)
  - **Transcript** - message list with role badges, agent/model, timestamps,
    text parts; **inline search** filters messages; "reasoning/tools" toggle
    reveals non-text parts
  - **Diff** - created/modified/deleted file lists
- **Export button**: downloads the transcript as a markdown file
  (`{title}-transcript.md`) with roles + timestamps.
- REST `GET /api/opencode/sessions/{id}/messages` (drives the viewer).

### Fixed
- Message parsing (`_msg_role`/`_msg_ts`) read top-level `role`/`createdAt`
  that modern opencode messages no longer carry (identity lives in
  `info.role` / `info.time.created`) - grep + export showed "unknown" roles
  and no timestamps. Added `_msg_text` (the old `_msg_role` was misnamed and
  returned the message text; grep/export now use it correctly).
- Transcript model labels: `info.model` is an object `{providerID, modelID}`
  in current opencode - rendering it directly crashed React.

## 0.2.7 - 2026-08-02 (code recall index: when did an agent touch X)

### Added
- **Code index** (`session_code` LanceDB table): rows from `patch` parts
  (file paths opencode recorded) and `tool` parts (code-mutating edits with
  old/new content) - the evidence a refactor happened that the conversation
  text index never sees.
- `opencode_depot(action="code", query=..., path_filter=...)` - hybrid code
  recall: path-only = lexical path recall; query = vector search over edit
  bodies, optionally restricted to matching paths. `code_index` rebuilds the
  code table from all sessions (code-only backfill); `code_status`.
- REST `GET /api/depot/rag/code` + `POST /api/depot/rag/code/index`.
- Depot webapp page: **Code** search mode (query + path filter inputs,
  per-result kind/path/snippet, date, open-session).
- Auto-migration: `index_new_sessions` forces a full re-index pass when the
  text watermark advanced but the code table is missing.
- Tests: 5 new (patch+edit extraction incl. camelCase fleet keys
  filePath/newString/oldString, path recall, content recall, combined
  filter, re-index no-duplicates, code-only backfill) - 152 total.
- Docs: ETERNAL_MEMORY, README "What can you do?", llms-full updated.

### Fixed
- Code extraction read only snake_case input keys (`path`, `new_string`) -
  fleet tools pass camelCase (`filePath`, `newString`, `oldString`), so
  real edits were missed (14 rows vs ~5.2k real edit calls per 30k parts).
  Both key styles are now accepted.

## 0.2.6 - 2026-08-02 (RAG delete-then-add fix)

### Fixed
- **RAG re-index duplication**: `_add_session_chunks` now deletes a session's
  existing LanceDB chunks before re-adding (`table.delete` on `session_id`,
  `num_deleted_rows` count). Previously a session whose `time_updated` advanced
  (new messages) was re-embedded while its old chunks lingered - duplicate rows
  and skewed semantic recall. The module docstring always claimed this; it is
  now actually implemented.
- `tests/test_rag.py` (4 tests): incremental watermark (no re-process when
  unchanged), **re-index produces no duplicate chunk_ids** and exactly the
  per-part chunk count (MAX_PART_CHARS 8000 cap modeled), reset clears the
  table, status shape. Uses a throwaway DB + temp LanceDB dir with patched
  embeddings (no model download); `importorskip` when the rag extras are absent.

## 0.2.5 - 2026-08-02 (eternal session memory: backups + RAG + docs)

### Added
- `opencode_backups` portmanteau (7th primary tool): db + config snapshots,
  rotation (retention, default 10/kind), disk-space guard (min free, default
  500 MB), guarded restore (refuses while `opencode serve` runs unless
  force=True; pre-restore safeguard of the current state). DB snapshots use
  the SQLite online backup API - consistent while opencode runs, no stop.
- Autobackup: on backend startup + every `OPENCODE_CLI_MCP_BACKUP_INTERVAL_HOURS`
  (default 24, 0 disables); last result surfaced on the Backups page.
- REST: `/api/backups/status|list|create|prune|restore|{name}`.
- Webapp **Backups** page (`/backups`): DB/config/Storage/Latest stat cards,
  one-click DB + config backups, prune, per-backup restore/delete, autobackup
  status; nav entry + route.
- `opencode_depot` gains **RAG actions**: `rag` (semantic recall over indexed
  transcripts), `rag_index`, `rag_status` - the semantic complement to the
  FTS5 `search` wayback find. Same surface as the Depot webapp page.
- `docs/ETERNAL_MEMORY.md` - the flagship capability guide: opencode stores
  EVERY session since install in one searchable SQLite DB; no other agentic
  IDE can answer "what were we discussing last December about X?". Covers
  wayback find (search), semantic recall (rag), read/export, edit, backups.
  Auto-appears on the webapp Help page.
- README "What can you do?" capability table (wayback find, semantic recall,
  read/edit/protect the memory, run agents).
- `agent_instructions` prompt now teaches agents the eternal-memory workflow
  (search transcripts first when asked about past work, then read/export).
- Tests: 10 backup tests + 3 RAG-dispatch tests.
- Env: `OPENCODE_CLI_MCP_BACKUP_DIR/_RETENTION/_MIN_FREE_MB/_INTERVAL_HOURS`.

### Changed
- README + llms-full.txt: 22 tools (7 primary + 15 legacy), Eternal Session
  Memory sections incl. RAG, backup REST routes + env vars.
- Microsecond backup filenames fix rapid-consecutive snapshot collisions.

## 0.2.4 - 2026-08-02 (live session rename/delete)

### Added
- `opencode_sessions` gains `rename` + `delete` actions via the live `opencode serve`
  API (`client.update_session` PATCH /session/{id} {title}, `client.delete_session`
  DELETE /session/{id}, confirm=True guard). The running opencode UI picks the
  change up immediately and cannot overwrite a renamed title.
- REST: `PATCH /api/opencode/sessions/{id}` + `DELETE /api/opencode/sessions/{id}`
  (confirm=true required) in proxy.py.
- Webapp Sessions page: per-row Rename (inline prompt) + Delete (confirm dialog)
  buttons; action notice + busy states.
- Tests: `test_update_session` / `test_delete_session` (+ 404 paths) in test_client.py.
- Two-path guidance documented (README, llms-full.txt): live serve API preferred
  while opencode runs; depot direct-SQLite for offline (archive/unarchive there).

### Fixed
- `Depot.tsx` biome `noUselessFragments` error (blocked `biome check` gate).

## 0.2.3 - 2026-08-01 (session depot + unified backend)

### Added
- `opencode_depot` portmanteau (6th primary tool): list/get/archive/unarchive/rename/delete/search/stats directly over the opencode SQLite depot (`~/.local/share/opencode/opencode.db`). Works without `opencode serve`; adds unarchive (missing in opencode UI), permanent delete (FK cascade), global transcript search, depot stats. `OPENCODE_DB_PATH` env override for tests/alt installs.
- Experimental light-mode toggle (CSS invert hack, topbar Sun/Moon, persisted `ocmcp-light-mode`). Marked EXPERIMENTAL + reversible per `chat_skills_prefab_standard.md` §7.1.
- CI: `pyright` step (blocking, `src/` + `api/`) - five-gate standard.
- `tests/test_depot.py` (23 tests: filters, pagination, archive round-trip, delete cascade, search, stats, tool surface).
- `GET /api/v1/diagnostics` - CUA smoke-test Phase 7 contract (backend, system, tools, cua_status, errors) with real psutil stats and tool count.
- `just certify` - chains ruff + pytest + pyright + tsc + biome, abort on first failure.

### Fixed
- **Package never installed** (root cause): `pyproject.toml` had no `[build-system]` table, so `uv run python -m api.main` failed with `ModuleNotFoundError` and local dev was broken (only pytest's conftest and the PyInstaller spec worked around it). Added hatchling build config - `uv sync` now installs `opencode-cli-mcp==0.2.3`.
- **Unified backend**: `api.main:app` now serves BOTH REST (`/api/*`) and the FastMCP Streamable HTTP endpoint (`/mcp`, with its lifespan wired) on one port. `fleet-start.config.ps1` points at `api.main:app` - fixes the `/api/v1/health` 404 and the missing MCP mount on the PyInstaller path.
- **opencode serve autostart**: `OPENCODE_BINARY` now resolved via `shutil.which()` - npm-installed `opencode.CMD` shims were never found by `Popen` (CreateProcess only appends `.exe`), so autostart silently failed and the dashboard showed offline.
- Settings page SOTA rewrite: detection-driven provider select (Ollama/LM Studio/vLLM), localStorage persistence (`llm_provider`/`llm_model`), per-provider model lists, vLLM probe, DeepSeek cloud option. Light-mode toggle removed from Settings (it lives in the topbar now).
- pyright: 0 errors across `src/` + `api/` (incl. pre-existing prefab `Div()` runtime bug, `_job` helper typing, cua-smoke `cfg()` typing).
- Version alignment across pyproject.toml, glama.json, capabilities.py `SELF_VERSION`, `api/main.py` FastAPI app version, justfile `VER`, web_sota/package.json, native/tauri.conf.json, native/Cargo.toml - all were still on 0.2.1 or older after the depot release landed.
- `data-testid` sweep: all 15 webapp pages now carry testids (Sessions, StatusAudit, ToolsHub completed; KPIs use fleet `kpi-*` naming).
- Chat page reads the shared Zustand `llmProvider`/`llmModel` (Settings stays owner of detection) - header badge shows `Provider · Model` live.
- justfile `e2e` recipe used `&&` (invalid in the pinned PowerShell 5.1 shell) - now `;`.

## 0.2.2 - 2026-08-01 (assfix)

### Added
- `opencode_shutdown` MCP tool (confirm-guarded self-termination) + `POST /api/shutdown`.
- `GET /api/logs`, `GET /api/logs/export`, `DELETE /api/logs` - ring-buffer request log backing the Logs page (was a dead UI calling a nonexistent endpoint).
- Frontend: `useZoom()` Ctrl+Scroll zoom (Tauri, persisted to `tauri-zoom`), backend status dot with exponential-backoff health poll + Tauri `backend-status` listener + Restart Backend button, dashboard hero with onboarding CTAs.
- Session context injection: `.claude-plugin/`, `hooks/hooks.json`, `.opencode/skills/session-context/`, `.github/copilot-instructions.md`, `## Session Context` in `.cursorrules` + `.windsurfrules`.
- MCPB 3-4-100 prompts: `assets/prompts/system.md`, `user.md`, `examples.json` (103 entries).
- CI: `.github/workflows/ci.yml` (ruff, pytest with coverage, biome, tsc, build on windows-latest).
- Playwright e2e suite (4 tests) + `just e2e`; coverage threshold (`--cov-fail-under=30`, current 49%).
- Biome adoption: `biome.json`, `biome:ci` script, `.pre-commit-config.yaml` + `scripts/pre-commit-biome.ps1`, `.gitattributes` (LF).
- `docs/ONBOARDING.md`.

### Fixed
- CORS: `allow_origin_regex` in `api/main.py` now unconditional fleet regex (Tailscale + LAN), matching the `http_app` middleware on the MCP surface.
- Stale test assertions (tool count 17 → derived from registry; 91 tests green).
- tsc errors (unused `setSort`; `setZoom` moved to `getCurrentWebview`).
- 36 Biome lint violations (button types, label/control pairs, exhaustive deps, index keys, explicit any).
- `just bootstrap` recipe (tab indent, `pre-commit` added to dev deps).
- Version alignment: pyproject/glama/tauri/SELF_VERSION/webapp → 0.2.1.

## 0.2.1 - 2026-07-13

### Added
- `opencode_mcpb_install` tool: install an `.mcpb` bundle into `~/.config/opencode/opencode.json` (unpack manifest, merge server config, write). Supports dry-run, name override, file or directory source.

## 0.2.0 - 2026-07-09

### Added

- **Portmanteau tools** (fleet TOOL_DESIGN_STANDARDS): `opencode_runs` (start/status/list/cancel), `opencode_sessions` (list/get/messages/send/diff), `opencode_system` (status/providers/project/launch_ui). The 13 atomic tools remain mounted as legacy aliases through 0.2.x; removal planned for 0.3.0.
- **SQLite job store** at `%LOCALAPPDATA%\opencode-cli-mcp\jobs.db` (WAL) - shared between the MCP stdio server and the FastAPI backend; the webapp Runs page now shows MCP-launched runs; jobs survive restarts. Cross-process cancel via persisted child PID.
- **Startup probe** (fastmcp 3.2 fleet standard): lifespan pings opencode serve at start; result surfaced via `opencode_system(action="status")`.
- **Prefab UI cards** (SOTA §2.2): `show_runs_app`, `show_status_app`, `show_sessions_app` (`@tool(app=True)`, `ToolResult` + `PrefabApp`, plain-text fallback). `prefab-ui>=0.14.0` is now a core dependency; skip registration with `OPENCODE_CLI_MCP_PREFAB_APPS=0`.
- **Pagination** (limit/offset) on portmanteau list actions; `ToolAnnotations` (readOnly/destructive/idempotent hints) on every tool.
- `Require-Command` naked-PC preflight in `start.ps1` (uv, bun, opencode).

### Fixed

- **start.ps1 was dead on arrival** - `Resolve-FleetPortConflict` was called before `FleetStartMode.ps1` was dot-sourced.
- **Port schism**: Tauri/PyInstaller path used 10700 (virtualization-mcp's registered port). Now 10951 everywhere (run_server.py, backend.rs, Tauri CSP, NSIS config, cua-smoke). run_server.py now reads `OPENCODE_CLI_MCP_PORT`, the env var backend.rs actually sets.
- **Credential-leak trap**: `cloud_key` was persisted into git-visible `api/settings.json`. Settings now live in `%LOCALAPPDATA%\opencode-cli-mcp\settings.json`; `GET /api/settings` redacts the key.
- **Client lifecycle**: tools no longer cold-start and then kill `opencode serve` per call - shared `get_client()` singleton; autostart port derived from `OPENCODE_SERVE_URL`.
- **Job store races**: cancelled jobs no longer flip to "failed"; jobs cancelled while queued never spawn; the stuck-job reaper is lock-safe, respects per-job timeouts, and marks instead of deleting; fire-and-forget tasks hold strong references.
- LM Studio detection parses the endpoint port instead of a `"1234"` substring match.
- `registry.py` is now derived from the single-source `TOOL_REGISTRY` (the hand-maintained copy had drifted - 0.1.0's changelog claimed 14 tools; there were 13).
- `fleet.py` port list derived from the labels dict (probing had missed labeled ports 10769/10808).
- glama.json homepage corrected to `sandraschi`; `uv run python -m …` command form everywhere.

### Changed

- Frontend tooling: npm → **bun** in `start.ps1` (BUN_STANDARDS).
- Version identity: backend/Tauri port is **10951**; requires PyInstaller backend + Tauri rebuild.

## 0.1.0 - 2026-05-05

### Added

- 14 FastMCP tools wrapping opencode serve HTTP API
- FastAPI REST bridge backend (port 10951) with CORS for localhost:10950
- Vite/React/Tailwind webapp dashboard (port 10950) with 11 pages
- Shared tool registry (`registry.py`) as single source of truth for tool definitions
- `ensure_server()` auto-start and health check wired into all session/status tools
- OpenCode custom tools (`.opencode/tools/`) - 6 TypeScript definitions extending opencode with fleet, sessions, runs, system, providers, and tool discovery
- Backend endpoint `GET /api/opencode-tools` serving tool metadata and source
- Backend endpoint `GET /api/docs` and `GET /api/docs/{id}` for documentation serving
- Webapp pages: Dashboard, Sessions, Projects, Tools Hub, OC Tools, Apps Hub, Chat, Help, Settings, Status Audit, API Docs
- Docs endpoint serving markdown from filesystem with auto-discovery
- In-app Help page with document browsing, search, and rendered markdown
- Settings page with theme toggle (applied to document root), opencode URL config, local LLM detection, cloud provider config
- Fleet labels synced from `WEBAPP_PORTS.md` - all 90+ fleet ports now labeled
- `asyncio_mode = "auto"` in pytest config

### Fixed

- `ensure_server()` was dead code - now returns clean error if opencode serve is down
- `/api/tools` was hardcoded - now auto-derived from `registry.py`
- `fleet.py` had 20+ missing labels - all canonical entries from WEBAPP_PORTS.md now included
- GPU detection used deprecated `wmic` - replaced with `Get-CimInstance`
- `opencode_run_agent` blocked event loop with `subprocess.run` - rewritten to `asyncio.create_subprocess_exec`
- 24+ ruff lint errors fixed (imports, bare except, line length, unused variables, multiple statements on one line)
- Help page only showed 3 hardcoded docs as raw `<pre>` - now auto-discovers all docs and renders formatted markdown
- Settings page had mock labels ("Glom On") - replaced with proper labels and real theme application

### Changed

- Line length raised from 100 to 120 for Pillow drawing calls in icon generator
- Theme toggle in Settings applies `dark` class to `document.documentElement`
- Tool descriptions shortened to fit within line-length rules
- API service expanded with typed interfaces for docs, opencode tools
