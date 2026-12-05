"""HTTP client for the opencode v2 serve API (opencode >= 2.0).

opencode 2.x moved the HTTP API under /api/*, wraps responses in
{"data": ...} and always requires Basic auth (serve generates a random
password per run unless OPENCODE_SERVER_PASSWORD is set). Every
non-API path falls through to the web UI and answers 200 text/html.

This client talks v2 and normalizes responses back to the shapes the
tools, REST routes and webapp were written against (bare session dicts,
messages with role/parts, config as one merged dict, MCP status keyed by
server name), so nothing above this module had to change.
"""

import asyncio
import atexit
import logging
import os
import secrets
import shutil
import subprocess
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import httpx

logger = logging.getLogger(__name__)

# Dedicated backend-owned serve port (NOT 4096 - the official OpenCode
# desktop app owns 4096 with a per-session password). fleet-start.config.ps1
# exports OPENCODE_SERVE_URL=http://127.0.0.1:4097 for the managed stack;
# this default covers unmanaged (stdio) use.
DEFAULT_SERVE_URL = os.environ.get("OPENCODE_SERVE_URL", "http://127.0.0.1:4097")

# Upper bound when following session-list cursors (v2 pages 50 at a time).
MAX_SESSIONS = int(os.environ.get("OPENCODE_CLI_MCP_MAX_SESSIONS", "2000"))


def _state_dir() -> Path:
    base = os.environ.get("LOCALAPPDATA") or str(Path.home() / ".local" / "share")
    path = Path(base) / "opencode-cli-mcp"
    path.mkdir(parents=True, exist_ok=True)
    return path


def _serve_password() -> str:
    """Password for the serve this package talks to (and spawns).

    Order: OPENCODE_SERVER_PASSWORD (desktop-app env, inherited by children),
    OPENCODE_CLI_MCP_SERVE_PASSWORD, else a random password persisted in
    %LOCALAPPDATA%/opencode-cli-mcp/serve_password. The file is shared by the
    stdio server and the HTTP backend, so whichever process spawns serve, the
    other can still authenticate against it.
    """
    for var in ("OPENCODE_SERVER_PASSWORD", "OPENCODE_CLI_MCP_SERVE_PASSWORD"):
        value = os.environ.get(var, "")
        if value:
            return value
    pw_file = _state_dir() / "serve_password"
    try:
        value = pw_file.read_text(encoding="utf-8").strip()
        if value:
            return value
    except FileNotFoundError:
        pass
    value = secrets.token_urlsafe(32)
    pw_file.write_text(value + "\n", encoding="utf-8")
    return value


def _serve_auth() -> httpx.BasicAuth:
    """Basic auth for opencode v2 serve (auth is mandatory in v2)."""
    username = os.environ.get("OPENCODE_SERVER_USERNAME", "opencode")
    return httpx.BasicAuth(username, _serve_password())


def _resolve_binary() -> str:
    """Resolve the opencode CLI binary to a runnable path.

    Windows CreateProcess only appends .exe when resolving a bare name, so
    npm-installed shims (opencode.cmd / opencode.ps1) were never found and
    autostart silently failed. shutil.which() honors PATHEXT (.exe/.cmd/.bat)
    and returns the actual runnable file.
    """
    env_override = os.environ.get("OPENCODE_BINARY")
    if env_override:
        return env_override
    resolved = shutil.which("opencode")
    if resolved:
        return resolved
    return "opencode"  # last resort; Popen will raise FileNotFoundError


OPENCODE_BINARY = _resolve_binary()


def _unwrap(payload: Any) -> Any:
    """v2 wraps most responses as {"data": ...}; return the inner value."""
    if isinstance(payload, dict) and "data" in payload:
        return payload["data"]
    return payload


def _json_or_empty(r: httpx.Response) -> Any:
    """Some v2 mutations answer 200/204 with an empty body."""
    try:
        return r.json()
    except ValueError:
        return {}


def normalize_message(msg: dict[str, Any]) -> dict[str, Any]:
    """Add v1-style role/info/parts keys to a v2 message, keeping v2 fields.

    v2 messages are typed ("user", "assistant", "shell", "system", ...). User
    messages carry their prose in `text`; assistant messages in `content`
    (a list of text/reasoning/tool entries).
    """
    if not isinstance(msg, dict):
        return msg
    out = dict(msg)
    role = msg.get("type") or msg.get("role") or "unknown"
    out.setdefault("role", role)
    out.setdefault("info", {"role": role, "time": msg.get("time", {}), "agent": msg.get("agent")})
    if "parts" not in out:
        if isinstance(msg.get("content"), list):
            out["parts"] = msg["content"]
        elif isinstance(msg.get("text"), str):
            out["parts"] = [{"type": "text", "text": msg["text"]}]
        else:
            out["parts"] = []
    return out


def merge_config_documents(docs: Any) -> dict[str, Any]:
    """v2 GET /api/config returns [{type, path, info}, ...] (one entry per
    config file, lowest precedence first). Merge the `info` dicts into the
    single config dict v1 returned; dict-valued keys (mcp, provider, agent)
    merge one level deep so a project file can add servers without hiding
    the global ones.
    """
    if isinstance(docs, dict):
        return _normalize_mcp(docs)
    merged: dict[str, Any] = {}
    for doc in docs or []:
        info = doc.get("info") if isinstance(doc, dict) else None
        if not isinstance(info, dict):
            continue
        info = _normalize_mcp(info)
        for key, value in info.items():
            if isinstance(value, dict) and isinstance(merged.get(key), dict):
                merged[key] = {**merged[key], **value}
            else:
                merged[key] = value
    return merged


def _normalize_mcp(info: dict[str, Any]) -> dict[str, Any]:
    """v2 config nests MCP servers as mcp.servers.<name> and marks them
    `disabled: true`; flatten to v1's mcp.<name> with `enabled: false` so
    mcp_pulse / config_drift keep working.
    """
    mcp = info.get("mcp")
    if not (isinstance(mcp, dict) and isinstance(mcp.get("servers"), dict)):
        return info
    servers = {}
    for name, cfg in mcp["servers"].items():
        if isinstance(cfg, dict):
            cfg = dict(cfg)
            if "enabled" not in cfg and "disabled" in cfg:
                cfg["enabled"] = not cfg["disabled"]
        servers[name] = cfg
    return {**info, "mcp": servers}


class OpencodeClient:
    """HTTP client for the opencode v2 serve API.

    Prefer the module-level get_client() singleton in tools and routes: it
    reuses one HTTP connection pool and spawns at most one `opencode serve`
    process per Python process.
    """

    def __init__(self, base_url: str = DEFAULT_SERVE_URL):
        self.base_url = base_url.rstrip("/")
        self._http = httpx.AsyncClient(base_url=self.base_url, timeout=30.0, auth=_serve_auth())
        self._process: subprocess.Popen | None = None
        self._start_lock: asyncio.Lock | None = None
        # Human-readable reason for the last failed ensure_server(); surfaced
        # by the tools instead of a generic "not running".
        self.last_error: str = ""

    @property
    def port(self) -> int:
        """Port derived from base_url so autostart honors OPENCODE_SERVE_URL."""
        try:
            return urlsplit(self.base_url).port or 4097
        except ValueError:
            return 4097

    async def ensure_server(self) -> bool:
        if await self._ping():
            return True
        if self._start_lock is None:
            self._start_lock = asyncio.Lock()
        async with self._start_lock:
            # Re-check: another caller may have started serve while we waited.
            if await self._ping():
                return True
            if self.last_error.startswith("401"):
                # A serve we cannot authenticate owns the port; spawning a
                # second one would only fail with "port in use".
                return False
            return await self._start_server()

    async def _ping(self) -> bool:
        try:
            r = await self._http.get("/api/info", timeout=3.0)
        except Exception as e:
            self.last_error = f"no opencode serve reachable at {self.base_url} ({e.__class__.__name__})"
            logger.debug("[client] serve ping %s failed: %s", self.base_url, e)
            return False
        if r.status_code == 401:
            self.last_error = (
                f"401 from {self.base_url}: an opencode serve is running there with a different password "
                "(not started by opencode-cli-mcp). Stop it so the MCP can start its own, or set "
                "OPENCODE_CLI_MCP_SERVE_PASSWORD to its password."
            )
            logger.warning("[client] %s", self.last_error)
            return False
        if not r.is_success or "json" not in r.headers.get("content-type", ""):
            self.last_error = (
                f"{self.base_url}/api/info answered {r.status_code} {r.headers.get('content-type')!r}: "
                "not an opencode v2 API (opencode < 2.0 on this port?)"
            )
            logger.warning("[client] %s", self.last_error)
            return False
        self.last_error = ""
        return True

    async def _start_server(self) -> bool:
        creationflags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
        # Re-resolve at spawn time, not import time: a CLI installed after the
        # backend started (or a PATH change) is otherwise invisible until the
        # next backend restart.
        binary = os.environ.get("OPENCODE_BINARY") or shutil.which("opencode") or OPENCODE_BINARY
        env = dict(os.environ)
        # v2 serve generates a random password per run unless this is set;
        # pin it so this client (and its sibling process) can authenticate.
        env["OPENCODE_SERVER_PASSWORD"] = _serve_password()
        log_path = _state_dir() / "serve.log"
        try:
            log_fh = open(log_path, "ab")  # noqa: SIM115 - handed to the child
            self._process = subprocess.Popen(
                [binary, "serve", "--port", str(self.port)],
                stdout=log_fh,
                stderr=subprocess.STDOUT,
                env=env,
                creationflags=creationflags,
            )
        except FileNotFoundError as e:
            self.last_error = f"opencode binary not found ({binary}): {e}"
            logger.warning("[client] %s", self.last_error)
            return False
        atexit.register(self._terminate_spawned)
        for _ in range(40):
            if await self._ping():
                return True
            if self._process.poll() is not None:
                self.last_error = (
                    f"opencode serve exited with code {self._process.returncode} "
                    f"(port {self.port} in use?); see {log_path}"
                )
                logger.warning("[client] %s", self.last_error)
                return False
            await asyncio.sleep(0.5)
        self.last_error = f"opencode serve did not answer within 20s; see {log_path}"
        return False

    def _terminate_spawned(self):
        """atexit hook: don't leave a spawned opencode serve orphaned."""
        proc = self._process
        if proc is not None and proc.poll() is None:
            try:
                proc.terminate()
            except OSError as e:
                logger.debug("[client] terminate spawned serve failed: %s", e)

    async def close(self):
        """Explicit teardown: close the HTTP pool and stop a spawned serve.

        Do NOT call this per tool call on the shared client - it exists for
        tests and deliberate shutdown only.
        """
        await self._http.aclose()
        if self._process:
            self._process.terminate()

    async def get_health(self) -> dict[str, Any]:
        r = await self._http.get("/api/info")
        r.raise_for_status()
        info = r.json()
        return {"healthy": True, **info} if isinstance(info, dict) else {"healthy": True, "raw": info}

    async def list_sessions(self) -> list[dict[str, Any]]:
        """All sessions, newest first (follows v2 cursors up to MAX_SESSIONS)."""
        sessions: list[dict[str, Any]] = []
        params: dict[str, Any] = {"limit": 200, "order": "desc"}
        while len(sessions) < MAX_SESSIONS:
            r = await self._http.get("/api/session", params=params)
            r.raise_for_status()
            payload = r.json()
            page = _unwrap(payload)
            if not isinstance(page, list) or not page:
                break
            sessions.extend(page)
            cursor = payload.get("cursor", {}) if isinstance(payload, dict) else {}
            nxt = cursor.get("next") if isinstance(cursor, dict) else None
            if not nxt or len(page) < params.get("limit", 200):
                break
            params = {"cursor": nxt, "limit": 200}
        return sessions[:MAX_SESSIONS]

    async def get_session(self, session_id: str) -> dict[str, Any]:
        r = await self._http.get(f"/api/session/{session_id}")
        r.raise_for_status()
        return _unwrap(r.json())

    async def update_session(self, session_id: str, title: str) -> dict[str, Any]:
        """Rename a session via the serve API (PATCH /api/session/{id} {title}).

        Preferred over direct-DB title writes while opencode is running: the
        server applies the change to its in-memory state AND the DB.
        """
        r = await self._http.patch(f"/api/session/{session_id}", json={"title": title})
        r.raise_for_status()
        return _unwrap(_json_or_empty(r))

    async def delete_session(self, session_id: str) -> dict[str, Any]:
        """Delete a session via the serve API (DELETE /api/session/{id})."""
        r = await self._http.delete(f"/api/session/{session_id}")
        r.raise_for_status()
        return _unwrap(_json_or_empty(r))

    async def get_config(self) -> dict[str, Any]:
        r = await self._http.get("/api/config")
        r.raise_for_status()
        return merge_config_documents(r.json())

    async def list_providers(self) -> list[dict[str, Any]]:
        r = await self._http.get("/api/provider")
        r.raise_for_status()
        data = _unwrap(r.json())
        return data if isinstance(data, list) else []

    async def get_project(self) -> dict[str, Any]:
        """Current project of the serve's location (v1: GET /project/current)."""
        r = await self._http.get("/api/location")
        r.raise_for_status()
        loc = r.json() or {}
        project = dict(loc.get("project") or {})
        project.setdefault("worktree", project.get("canonical") or loc.get("directory"))
        project["location"] = loc
        return project

    async def send_message(self, session_id: str, message: str) -> dict[str, Any]:
        """Queue a prompt on a session (POST /api/session/{id}/prompt).

        v2 is asynchronous: this returns the queued inbox entry, not the
        assistant reply. Poll get_messages() for the answer.
        """
        r = await self._http.post(f"/api/session/{session_id}/prompt", json={"text": message})
        r.raise_for_status()
        return _unwrap(r.json())

    async def get_messages(self, session_id: str, limit: int = 50) -> list[dict[str, Any]]:
        """The newest `limit` messages, oldest first, in v1-compatible shape."""
        r = await self._http.get(
            f"/api/session/{session_id}/message",
            params={"limit": limit, "order": "desc"},
        )
        r.raise_for_status()
        data = _unwrap(r.json())
        if not isinstance(data, list):
            return []
        return [normalize_message(m) for m in reversed(data)]

    async def get_session_diff(self, session_id: str) -> list[dict[str, Any]]:
        """Per-file diffs: [{file, patch, additions, deletions, status}]."""
        r = await self._http.get(f"/api/session/{session_id}/diff")
        r.raise_for_status()
        data = _unwrap(r.json())
        return data if isinstance(data, list) else []

    async def get_server_status(self) -> dict[str, Any]:
        result = {}
        try:
            health = await self.get_health()
            # The webapp checks health.status in {"ok", "running"}.
            health = {"status": "ok", **health} if health.get("healthy", True) else {"status": "degraded", **health}
            result["health"] = health
        except Exception:
            result["health"] = {"status": "unreachable"}
        try:
            result["sessions"] = len(await self.list_sessions())
        except Exception:
            result["sessions"] = -1
        try:
            result["config"] = await self.get_config()
        except Exception:
            result["config"] = {}
        return result

    async def get_mcp_status(self) -> dict[str, Any]:
        """Per-server MCP connection status from opencode serve (GET /api/mcp).

        Returns {name: {"status": "connected" | "pending" | "failed" | ...}}.
        Serve probes each configured server, so this can take tens of seconds
        when many servers are down - use a long per-request timeout.
        """
        r = await self._http.get("/api/mcp", timeout=45.0)
        r.raise_for_status()
        data = _unwrap(r.json())
        if isinstance(data, dict):
            return data
        out: dict[str, Any] = {}
        for server in data or []:
            if not isinstance(server, dict) or "name" not in server:
                continue
            status = server.get("status")
            entry = dict(status) if isinstance(status, dict) else {"status": status}
            if server.get("title"):
                entry["title"] = server["title"]
            out[server["name"]] = entry
        return out


_shared_client: OpencodeClient | None = None


def get_client() -> OpencodeClient:
    """Process-wide shared client (lazy). Use this in tools and API routes."""
    global _shared_client
    if _shared_client is None:
        _shared_client = OpencodeClient()
    return _shared_client
