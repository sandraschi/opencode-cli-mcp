"""Direct SQLite access to the opencode session depot.

The opencode serve HTTP API (client.py) is the live-interaction surface: it
can list, read, message, diff, and export sessions, but it has no
archive/unarchive/rename/delete/stats, and it dies when ``opencode serve``
is not running. The SQLite database opencode writes (``opencode.db``) is the
full source of truth and works offline.

Two schemas:

- opencode 1.x: ``session`` / ``message`` / ``part``.
- opencode 2.x: ``session_v2`` / ``session_message`` / ``session_part``.
  A 2.x database still contains the 1.x tables, frozen at the moment of the
  upgrade (on Goliath: 2026-11-17), so reading them silently shows old data.
  ``is_v2()`` picks the 2.x tables whenever ``session_v2`` exists. In 2.x an
  assistant message keeps its entries (text, reasoning, tool) inline in
  ``session_message.data.content``; newer rows leave ``content`` empty and
  store them as ``session_part`` rows. ``iter_entries()`` reads both.

Safety model:

- Reads use a read-only URI connection (``mode=ro``) - it is impossible to
  corrupt the depot through a query.
- 1.x writes are narrow: only the ``session`` table columns ``time_archived``
  and ``title`` are ever modified; deletes rely on the schema's ON DELETE
  CASCADE foreign keys. Short transactions with a busy timeout.
- 2.x writes never touch the database: 2.x keeps an event log beside the
  session rows, so a direct UPDATE would diverge from it. Rename, archive and
  delete go through ``opencode api`` (the CLI talks to the running server
  with its own credentials) and fail cleanly when no server answers.
"""

import json
import os
import sqlite3
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

# Overridable so tests and exotic installs can point elsewhere.
DB_PATH_ENV = "OPENCODE_DB_PATH"

# Current USD-per-1M-token prices for restating the stale `cost` column.
# The stored cost was computed at session time with older pricing data and
# overcounts cache reads (~2.5x for deepseek-v4-flash). Restate on read with
# the live models.json rates. Keyed by model id from session.model JSON.
_MODEL_PRICES: dict[str, tuple[float, float, float, float]] = {
    # (input, output, reasoning, cache_read) per 1M tokens
    "deepseek-flash": (0.15, 0.60, 0.60, 0.003),  # V4.1 Flash, off-peak
    "deepseek-v4-flash": (0.14, 0.28, 0.28, 0.0028),
    "deepseek-v4-pro": (0.435, 0.87, 0.87, 0.003625),
    "deepseek-chat": (0.14, 0.28, 0.28, 0.0028),
    "deepseek-reasoner": (0.14, 0.28, 0.28, 0.0028),
}


def _model_id(model_json: Any) -> str | None:
    """Extract the model id from session.model (JSON string or plain)."""
    if not model_json:
        return None
    if isinstance(model_json, str):
        try:
            data = json.loads(model_json)
            if isinstance(data, dict) and data.get("id"):
                return str(data["id"])
        except json.JSONDecodeError:
            return model_json.strip() or None
    elif isinstance(model_json, dict) and model_json.get("id"):
        return str(model_json["id"])
    return None


def _cost_from_parts(model_id: str | None, t_in: float, t_out: float, t_reason: float, t_cache: float) -> float | None:
    """Cost at current base rates for a model's token buckets. None when unpriceable."""
    prices = _MODEL_PRICES.get(model_id) if model_id else None
    if prices is None:
        return None
    p_in, p_out, p_reason, p_cache = prices
    return round((t_in * p_in + t_out * p_out + t_reason * p_reason + t_cache * p_cache) / 1_000_000, 4)


def _restate_cost(row: Any) -> float | None:
    """Estimate session cost at current pricing. None when unpriceable."""
    model_id = _model_id(row["model"])
    return _cost_from_parts(
        model_id,
        row["tokens_input"] or 0,
        row["tokens_output"] or 0,
        row["tokens_reasoning"] or 0,
        row["tokens_cache_read"] or 0,
    )


def _cache_hit_ratio(t_in: float, t_cache: float) -> float | None:
    """Fraction of input tokens billed at cache rate (0.0-1.0). None when no input.

    opencode records cache reads as a separate bucket from tokens.input, so
    the ratio is cache_read / (cache_read + input). A low ratio on a big
    session means prefix drift - something volatile at the front of the
    prompt (see mcd llms/models/deepseek/CONTEXT_CACHING.md).
    """
    denom = (t_in or 0) + (t_cache or 0)
    if denom <= 0:
        return None
    return round(min(1.0, (t_cache or 0) / denom), 4)


# Columns we map from the session table into depot dicts.
_SESSION_COLUMNS = [
    "id",
    "project_id",
    "parent_id",
    "slug",
    "directory",
    "title",
    "version",
    "share_url",
    "summary_additions",
    "summary_deletions",
    "summary_files",
    "time_created",
    "time_updated",
    "time_compacting",
    "time_archived",
    "workspace_id",
    "path",
    "agent",
    "model",
    "cost",
    "tokens_input",
    "tokens_output",
    "tokens_reasoning",
    "tokens_cache_read",
    "tokens_cache_write",
]


class DepotError(Exception):
    """Raised when the opencode depot cannot be opened or is corrupt."""


def default_db_path() -> Path:
    """Locate opencode.db. Env override wins, then XDG data home, then ~/.local/share."""
    env = os.environ.get(DB_PATH_ENV)
    if env:
        return Path(env)
    data_home = os.environ.get("XDG_DATA_HOME")
    if data_home:
        return Path(data_home) / "opencode" / "opencode.db"
    return Path.home() / ".local" / "share" / "opencode" / "opencode.db"


def _connect(db_path: Path | None = None, read_only: bool = True) -> sqlite3.Connection:
    path = Path(db_path) if db_path else default_db_path()
    if not path.exists():
        raise DepotError(f"opencode depot not found at {path} - run opencode once to create it")
    if read_only:
        conn = sqlite3.connect(f"file:{path.as_posix()}?mode=ro", uri=True)
    else:
        conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA busy_timeout = 5000")
    if not read_only:
        # Without this, ON DELETE CASCADE is a no-op (SQLite default is OFF).
        conn.execute("PRAGMA foreign_keys = ON")
    return conn


def is_v2(conn: sqlite3.Connection) -> bool:
    """True for an opencode 2.x database (the ``session_v2`` table exists)."""
    row = conn.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'session_v2'").fetchone()
    return row is not None


def session_table(conn: sqlite3.Connection) -> str:
    """Name of the live session table for this database."""
    return "session_v2" if is_v2(conn) else "session"


def _loads(data: Any) -> dict[str, Any]:
    try:
        value = json.loads(data) if isinstance(data, (str, bytes)) else data
    except (json.JSONDecodeError, TypeError):
        return {}
    return value if isinstance(value, dict) else {}


def iter_entries(
    conn: sqlite3.Connection,
    session_id: str,
    *,
    kinds: tuple[str, ...] = ("text",),
) -> Any:
    """Yield ``(role, ts_ms, entry)`` for one session, oldest first.

    ``entry`` is the opencode part/content dict (``type`` in ``kinds``:
    ``text``, ``tool``, ``reasoning``, and in 1.x ``patch``). Roles are
    ``user`` and ``assistant``. User prose is yielded as a ``text`` entry.
    Callers bound the work with ``itertools.islice``.
    """
    marks = ",".join("?" * len(kinds))
    if not is_v2(conn):
        rows = conn.execute(
            f"""
            SELECT json_extract(m.data, '$.role'), json_extract(m.data, '$.time.created'), p.data
            FROM part p LEFT JOIN message m ON p.message_id = m.id
            WHERE p.session_id = ? AND json_extract(p.data, '$.type') IN ({marks})
            ORDER BY p.time_created ASC
            """,
            (session_id, *kinds),
        )
        for role, ts_ms, data in rows:
            entry = _loads(data)
            if entry:
                yield (role or "unknown"), ts_ms, entry
        return

    parts: dict[str, list[dict[str, Any]]] = {}
    for message_id, data in conn.execute(
        f"""
        SELECT message_id, data FROM session_part
        WHERE session_id = ? AND type IN ({marks})
        ORDER BY message_id, ordinal
        """,
        (session_id, *kinds),
    ):
        entry = _loads(data)
        if entry:
            parts.setdefault(message_id, []).append(entry)
    for message_id, mtype, ts_ms, data in conn.execute(
        """
        SELECT id, type, time_created, data FROM session_message
        WHERE session_id = ? AND type IN ('user', 'assistant')
        ORDER BY seq
        """,
        (session_id,),
    ):
        msg = _loads(data)
        if mtype == "user":
            text = msg.get("text")
            if "text" in kinds and isinstance(text, str) and text.strip():
                yield "user", ts_ms, {"type": "text", "text": text}
            continue
        content = msg.get("content")
        entries = content if isinstance(content, list) and content else parts.get(message_id, [])
        for entry in entries:
            if isinstance(entry, dict) and entry.get("type") in kinds:
                yield "assistant", ts_ms, entry


def snapshot_files(conn: sqlite3.Connection, session_id: str, limit: int = 500) -> list[str]:
    """Files a session changed: 2.x ``snapshot.files`` on assistant messages,
    1.x ``patch`` parts. Deduplicated, first-seen order."""
    seen: dict[str, None] = {}
    if is_v2(conn):
        rows = conn.execute(
            """
            SELECT json_extract(data, '$.snapshot.files') FROM session_message
            WHERE session_id = ? AND type = 'assistant'
              AND json_extract(data, '$.snapshot.files') IS NOT NULL
            ORDER BY seq LIMIT ?
            """,
            (session_id, limit),
        )
        lists = []
        for (raw,) in rows:
            try:
                lists.append(json.loads(raw) if raw else [])
            except (json.JSONDecodeError, TypeError):
                continue
    else:
        rows = conn.execute(
            "SELECT data FROM part WHERE session_id = ? AND json_extract(data, '$.type') = 'patch' LIMIT ?",
            (session_id, limit),
        )
        lists = [_loads(r[0]).get("files") for r in rows]
    for files in lists:
        for f in files or []:
            if isinstance(f, str) and f.strip():
                seen.setdefault(f.strip(), None)
    return list(seen)


def _fmt_ts(ms: int | None) -> str | None:
    if not ms:
        return None
    try:
        return datetime.fromtimestamp(ms / 1000, tz=UTC).strftime("%Y-%m-%d %H:%M UTC")
    except (OverflowError, OSError, ValueError):
        return None


def _date_bound(date_str: str | None, end_of_day: bool) -> int | None:
    """YYYY-MM-DD → ms epoch (UTC), start or end of day. None when blank/invalid.

    Invalid input yields None (no filter) rather than an error - date inputs
    come from UI pickers and tool params where a 500/400 on a typo helps
    nobody. Explicit dates take precedence over timeframe_days.
    """
    if not date_str or not str(date_str).strip():
        return None
    try:
        day = datetime.strptime(str(date_str).strip(), "%Y-%m-%d").replace(tzinfo=UTC)
    except ValueError:
        return None
    ms = int(day.timestamp() * 1000)
    return ms + 86_400_000 - 1 if end_of_day else ms


def _row_to_session(row: sqlite3.Row) -> dict[str, Any]:
    s: dict[str, Any] = {}
    for col in _SESSION_COLUMNS:
        s[col] = row[col]
    s["archived"] = row["time_archived"] is not None
    s["time_created_display"] = _fmt_ts(row["time_created"])
    s["time_updated_display"] = _fmt_ts(row["time_updated"])
    s["time_archived_display"] = _fmt_ts(row["time_archived"])
    s["cost_est"] = _restate_cost(row)
    s["cache_hit_ratio"] = _cache_hit_ratio(row["tokens_input"], row["tokens_cache_read"])
    return s


def list_sessions(
    *,
    status: str = "all",
    project: str | None = None,
    agent: str | None = None,
    search: str | None = None,
    limit: int = 50,
    offset: int = 0,
    sort: str = "updated",
    timeframe_days: int | None = None,
    date_from: str | None = None,
    date_to: str | None = None,
    starred: bool | None = None,
    tag: str | None = None,
    db_path: Path | None = None,
) -> dict[str, Any]:
    """List sessions from the depot with filters. Returns page + totals.

    ``timeframe_days`` restricts to sessions updated within the last N days
    (for "what did I work on 3 weeks ago" style browsing). ``date_from`` /
    ``date_to`` (YYYY-MM-DD, inclusive, on time_updated) select an explicit
    range and take precedence over ``timeframe_days``.

    ``starred`` / ``tag`` filter on the curation sidecar (see
    :mod:`opencode_cli_mcp.meta`): True = only starred, False = only
    unstarred, None = no constraint. Every returned session always carries
    ``starred`` and ``tags`` so the UI needs no extra round-trip.
    """
    clauses: list[str] = []
    params: list[Any] = []
    if status == "active":
        clauses.append("time_archived IS NULL")
    elif status == "archived":
        clauses.append("time_archived IS NOT NULL")
    if project:
        clauses.append("(directory LIKE ? OR project_id LIKE ?)")
        params.extend([f"%{project}%", f"%{project}%"])
    if agent:
        clauses.append("agent = ?")
        params.append(agent)
    if search:
        clauses.append("title LIKE ?")
        params.append(f"%{search}%")
    if starred is not None or tag:
        from opencode_cli_mcp import meta as meta_store

        if starred is False:
            # The sidecar cannot enumerate the unstarred universe, so invert:
            # resolve the tag (if any) here, then exclude starred ids.
            excluded = set(meta_store.session_ids(starred=True))
            curated = [i for i in meta_store.session_ids(tag=tag)] if tag else []
            curated = [i for i in curated if i not in excluded]
            if curated:
                clauses.append(f"id IN ({','.join('?' * len(curated))})")
                params.extend(curated)
            elif tag:
                return {"sessions": [], "total": 0, "limit": limit, "offset": offset, "next_offset": None}
            elif excluded:
                clauses.append(f"id NOT IN ({','.join('?' * len(excluded))})")
                params.extend(excluded)
        else:
            curated = meta_store.session_ids(starred=starred, tag=tag)
            if not curated:
                return {"sessions": [], "total": 0, "limit": limit, "offset": offset, "next_offset": None}
            clauses.append(f"id IN ({','.join('?' * len(curated))})")
            params.extend(curated)
    from_ms = _date_bound(date_from, False)
    to_ms = _date_bound(date_to, True)
    if from_ms is not None:
        clauses.append("time_updated >= ?")
        params.append(from_ms)
    if to_ms is not None:
        clauses.append("time_updated <= ?")
        params.append(to_ms)
    if from_ms is None and to_ms is None and timeframe_days and timeframe_days > 0:
        clauses.append("time_updated > ?")
        params.append(int(datetime.now(UTC).timestamp() * 1000) - timeframe_days * 86_400_000)
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    order = {
        "updated": "time_updated DESC",
        "created": "time_created DESC",
        "archived": "time_archived DESC",
        "cost": "cost DESC",
        "tokens": "tokens_input + tokens_output DESC",
        "title": "title ASC",
    }.get(sort, "time_updated DESC")

    conn = _connect(db_path, read_only=True)
    try:
        table = session_table(conn)
        total = conn.execute(f"SELECT COUNT(*) FROM {table} {where}", params).fetchone()[0]
        rows = conn.execute(
            f"SELECT * FROM {table} {where} ORDER BY {order} LIMIT ? OFFSET ?",
            [*params, limit, offset],
        ).fetchall()
    finally:
        conn.close()

    sessions = [_row_to_session(r) for r in rows]
    if sessions:
        from opencode_cli_mcp import meta as meta_store

        curation = meta_store.get_many([s["id"] for s in sessions])
        for s in sessions:
            m = curation.get(s["id"]) or {}
            s["starred"] = bool(m.get("starred"))
            s["tags"] = list(m.get("tags") or [])
            s["note"] = m.get("note") or ""
    if sort == "starred":
        # Stable: within each group the SQL order (newest first) survives.
        sessions.sort(key=lambda s: not s.get("starred"))
    return {
        "sessions": sessions,
        "total": total,
        "limit": limit,
        "offset": offset,
        "next_offset": offset + limit if offset + limit < total else None,
    }


def get_session(session_id: str, *, db_path: Path | None = None) -> dict[str, Any] | None:
    """Full session record plus message/part counts."""
    conn = _connect(db_path, read_only=True)
    try:
        v2 = is_v2(conn)
        table, msg_table, part_table = (
            ("session_v2", "session_message", "session_part") if v2 else ("session", "message", "part")
        )
        row = conn.execute(f"SELECT * FROM {table} WHERE id = ?", (session_id,)).fetchone()
        if row is None:
            return None
        session = _row_to_session(row)
        session["message_count"] = conn.execute(
            f"SELECT COUNT(*) FROM {msg_table} WHERE session_id = ?", (session_id,)
        ).fetchone()[0]
        session["part_count"] = conn.execute(
            f"SELECT COUNT(*) FROM {part_table} WHERE session_id = ?", (session_id,)
        ).fetchone()[0]
        return session
    finally:
        conn.close()


def get_session_transcript(session_id: str, *, limit: int = 200, db_path: Path | None = None) -> list[dict[str, Any]]:
    """Text parts of a session with roles and timestamps, oldest first.

    Reads straight from opencode.db so it works offline, unlike the live
    serve-API transcript. Used by the Depot page detail view.
    """
    cap = max(1, min(limit, 1000))
    conn = _connect(db_path, read_only=True)
    try:
        out: list[dict[str, Any]] = []
        for role, ts_ms, entry in iter_entries(conn, session_id, kinds=("text",)):
            text = entry.get("text")
            if not isinstance(text, str) or not text.strip():
                continue
            out.append({"role": role, "ts": ts_ms, "text": text})
            if len(out) >= cap:
                break
        return out
    finally:
        conn.close()


def _centered_snippet(text: str, query: str, width: int = 300) -> str:
    """Snippet centered on the first case-insensitive match, ~width chars.

    "Show me that chat snippet" is only useful when the keyword is visible -
    a head-300 cut of a long part usually buries it. Falls back to head
    truncation when the query is not found (defensive; LIKE matched it).
    """
    if len(text) <= width:
        return text
    idx = text.lower().find(query.lower())
    if idx < 0:
        return text[:width] + "..."
    half = width // 2
    start = max(0, idx - half)
    end = min(len(text), start + width)
    start = max(0, end - width)  # re-anchor when clamped at the tail
    snippet = text[start:end]
    if start > 0:
        snippet = "..." + snippet
    if end < len(text):
        snippet = snippet + "..."
    return snippet


def _empty_search(query, include_archived, timeframe_days, project, date_from, date_to, starred, tag) -> dict[str, Any]:
    """Shared empty envelope for a curation filter that matches no session."""
    return {
        "results": [],
        "count": 0,
        "query": query,
        "filters": {
            "include_archived": include_archived,
            "timeframe_days": timeframe_days,
            "project": project,
            "date_from": date_from,
            "date_to": date_to,
            "starred": starred,
            "tag": tag,
        },
    }


def _rank_score(
    text_ts_ms: int | None,
    title: str,
    directory: str,
    query: str,
    project: str | None,
    starred: bool = False,
) -> float:
    """Rank a transcript hit: recency + exact-project + title match + star.

    LIKE search returns newest-first, which buries the right chat when the
    current session mentions the keyword a lot. Score (all 0..~2.3):

    - recency ``1 / (1 + age_days)`` — a 6-day-old hit scores ~0.14, an
      hour-old one ~0.96. Dominant signal, but not the only one.
    - exact-project ``+0.5`` — when a ``project`` filter is set, a session
      whose directory *basename* equals it (``.../chitchat``) outranks
      substring siblings (``.../chitchat-archive``).
    - title match ``+0.3`` — query in the session title means the whole
      session was about it, not a passing mention in one part.
    - starred ``+0.5`` — favourites are what you keep coming back to; the
      boost outranks ~2 weeks of recency without hiding fresh hits entirely.

    Ranking re-orders the filtered page (SQL still applies LIMIT first),
    so it never widens the result set - it only fixes the order.
    """
    now_ms = int(datetime.now(UTC).timestamp() * 1000)
    age_days = max(0.0, ((now_ms - (text_ts_ms or now_ms)) / 86_400_000))
    score = 1.0 / (1.0 + age_days)
    if project:
        basename = (directory or "").replace("\\", "/").rsplit("/", 1)[-1].lower()
        if basename == project.lower():
            score += 0.5
    if query.lower() in (title or "").lower():
        score += 0.3
    if starred:
        score += 0.5
    return round(score, 4)


def search_transcripts(
    query: str,
    *,
    limit: int = 20,
    include_archived: bool = True,
    timeframe_days: int | None = None,
    project: str | None = None,
    date_from: str | None = None,
    date_to: str | None = None,
    starred: bool | None = None,
    tag: str | None = None,
    db_path: Path | None = None,
) -> dict[str, Any]:
    """Full-text search across message parts (JSON $.text) and session titles.

    Uses SQLite LIKE on json_extract - FTS5 is overkill for a single-user
    depot and LIKE is fast enough at this scale (thousands of sessions).

    ``timeframe_days`` restricts to parts written within the last N days
    ("last week we talked about X"). ``project`` matches session directory
    or project_id as a substring (same predicate as list_sessions).
    ``date_from`` / ``date_to`` (YYYY-MM-DD, inclusive, on part time)
    select an explicit range and take precedence over ``timeframe_days``.
    ``starred`` / ``tag`` filter on the curation sidecar and starred hits
    rank higher. Results are ranked by recency + exact-project + title
    match (see _rank_score) rather than pure newest-first.
    """
    from opencode_cli_mcp import meta as meta_store

    # Always resolve stars: they drive both the displayed flag and the score
    # boost, not just the filter.
    starred_ids: set[str] = set(meta_store.session_ids(starred=True))
    if starred is not None or tag:
        if starred is False:
            curated = [i for i in (meta_store.session_ids(tag=tag) if tag else []) if i not in starred_ids]
            if tag and not curated:
                return _empty_search(query, include_archived, timeframe_days, project, date_from, date_to, starred, tag)
        elif starred is True:
            curated = meta_store.session_ids(starred=True, tag=tag)
        else:
            curated = meta_store.session_ids(tag=tag)
        if not curated:
            return _empty_search(query, include_archived, timeframe_days, project, date_from, date_to, starred, tag)
        filter_ids = set(curated)
    else:
        filter_ids = None
    from_ms = _date_bound(date_from, False)
    to_ms = _date_bound(date_to, True)
    since_ms = None
    if from_ms is None and to_ms is None and timeframe_days and timeframe_days > 0:
        since_ms = int(datetime.now(UTC).timestamp() * 1000) - timeframe_days * 86_400_000

    def _filters(ts_col: str, lo: int | None = None, hi: int | None = None) -> tuple[str, list[Any]]:
        """Session, time, project and curation clauses for one hit source.

        ``lo`` (exclusive) / ``hi`` (inclusive) bound one widening window.
        """
        sql = "" if include_archived else "AND s.time_archived IS NULL "
        args: list[Any] = []
        if lo is not None:
            sql += f"AND {ts_col} > ? "
            args.append(lo)
        if hi is not None:
            sql += f"AND {ts_col} <= ? "
            args.append(hi)
        if from_ms is not None:
            sql += f"AND {ts_col} >= ? "
            args.append(from_ms)
        if to_ms is not None:
            sql += f"AND {ts_col} <= ? "
            args.append(to_ms)
        if since_ms is not None:
            sql += f"AND {ts_col} > ? "
            args.append(since_ms)
        if project:
            sql += "AND (s.directory LIKE ? OR s.project_id LIKE ?) "
            args.extend([f"%{project}%", f"%{project}%"])
        if filter_ids is not None:
            sql += f"AND s.id IN ({','.join('?' * len(filter_ids))}) "
            args.extend(filter_ids)
        return sql, args

    like = f"%{query}%"
    needle = query.lower()
    conn = _connect(db_path, read_only=True)
    try:
        # (session row fields, hit text, hit time) newest first.
        hits: list[tuple[sqlite3.Row, str, int | None]] = []
        if is_v2(conn):
            # A full pass over session_message reads every row's JSON (about
            # 300k rows, several GB on Goliath): minutes, disk-bound. Without
            # an explicit time filter, search newest-first in widening windows
            # over the time_created index and stop once `limit` hits are found;
            # only rare or absent terms pay for the full pass.
            now_ms = int(datetime.now(UTC).timestamp() * 1000)
            if from_ms is None and to_ms is None and since_ms is None:
                edges = [now_ms - 30 * 86_400_000, now_ms - 180 * 86_400_000, None]
            else:
                edges = [None]
            hi: int | None = None
            for lo in edges:
                msg_sql, msg_args = _filters("m.time_created", lo, hi)
                part_sql, part_args = _filters("p.time_created", lo, hi)
                # The raw `m.data LIKE` is a cheap pre-filter; the prose test
                # after it (user text, or a text entry in assistant content)
                # makes every row a real hit, so LIMIT counts hits and not
                # tool calls or file paths that happen to contain the term.
                rows = conn.execute(
                    f"""
                    SELECT * FROM (
                        SELECT s.id AS session_id, s.title, s.time_archived, s.directory, s.agent,
                               m.type AS kind, m.data AS data, m.time_created AS hit_ts
                        FROM session_message m JOIN session_v2 s ON s.id = m.session_id
                        WHERE m.type IN ('user', 'assistant') AND m.data LIKE ?
                          AND (
                            (m.type = 'user' AND json_extract(m.data, '$.text') LIKE ?)
                            OR (m.type = 'assistant' AND EXISTS (
                                SELECT 1 FROM json_each(m.data, '$.content') e
                                WHERE json_extract(e.value, '$.type') = 'text'
                                  AND json_extract(e.value, '$.text') LIKE ?))
                          )
                          {msg_sql}
                        UNION ALL
                        SELECT s.id, s.title, s.time_archived, s.directory, s.agent,
                               'part' AS kind, p.data, p.time_created
                        FROM session_part p JOIN session_v2 s ON s.id = p.session_id
                        WHERE p.type = 'text' AND json_extract(p.data, '$.text') LIKE ? {part_sql}
                    )
                    ORDER BY hit_ts DESC
                    LIMIT ?
                    """,
                    [like, like, like, *msg_args, like, *part_args, max(limit, 1) * 2],
                ).fetchall()
                for r in rows:
                    data = _loads(r["data"])
                    if r["kind"] == "assistant":
                        texts = [
                            e.get("text")
                            for e in data.get("content") or []
                            if isinstance(e, dict) and e.get("type") == "text"
                        ]
                    else:
                        texts = [data.get("text")]
                    text = next((t for t in texts if isinstance(t, str) and needle in t.lower()), None)
                    if text is not None:
                        hits.append((r, text, r["hit_ts"]))
                    if len(hits) >= limit:
                        break
                if len(hits) >= limit or lo is None:
                    break
                hi = lo
        else:
            part_sql, part_args = _filters("p.time_created")
            rows = conn.execute(
                f"""
                SELECT s.id AS session_id, s.title, s.time_archived, s.directory, s.agent,
                       p.data AS part_data, p.time_created AS part_ts
                FROM part p
                JOIN session s ON s.id = p.session_id
                WHERE (json_extract(p.data, '$.type') = 'text'
                       AND json_extract(p.data, '$.text') LIKE ?)
                      {part_sql}
                ORDER BY p.time_created DESC
                LIMIT ?
                """,
                [like, *part_args, limit],
            ).fetchall()
            for r in rows:
                text = _loads(r["part_data"]).get("text", "")
                hits.append((r, text if isinstance(text, str) else "", r["part_ts"]))

        results = []
        for r, text, hit_ts in hits:
            is_starred = r["session_id"] in starred_ids and starred is not False
            results.append(
                {
                    "session_id": r["session_id"],
                    "title": r["title"],
                    "archived": r["time_archived"] is not None,
                    "directory": r["directory"],
                    "agent": r["agent"],
                    "timestamp": _fmt_ts(hit_ts),
                    "snippet": _centered_snippet(text, query),
                    "starred": is_starred,
                    "score": _rank_score(hit_ts, r["title"], r["directory"], query, project, is_starred),
                }
            )
        # Stable sort: equal scores keep the SQL newest-first order.
        results.sort(key=lambda h: -h["score"])
        return {
            "results": results,
            "count": len(results),
            "query": query,
            "filters": {
                "include_archived": include_archived,
                "timeframe_days": timeframe_days,
                "project": project,
                "date_from": date_from,
                "date_to": date_to,
                "starred": starred,
                "tag": tag,
            },
        }
    finally:
        conn.close()


def _db_is_v2(db_path: Path | None) -> bool:
    conn = _connect(db_path, read_only=True)
    try:
        return is_v2(conn)
    finally:
        conn.close()


def _opencode_api(method: str, path: str, body: dict[str, Any] | None = None) -> bool:
    """Call the running opencode server through ``opencode api``.

    The CLI finds the background service and authenticates itself, so no
    password is read here. Returns True on success and False when the server
    answers 404 (no such session). Raises DepotError when the CLI is missing
    or the call fails for any other reason (server down, auth, 5xx).
    """
    import shutil
    import subprocess
    import tempfile

    binary = os.environ.get("OPENCODE_BINARY") or shutil.which("opencode")
    if not binary:
        raise DepotError("opencode CLI not found (set OPENCODE_BINARY) - needed for writes on an opencode 2.x depot")
    cmd = [binary, "api", method, path]
    if body is not None:
        cmd += ["--data", json.dumps(body)]
    try:
        proc = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=60,
            cwd=tempfile.gettempdir(),
            creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
        )
    except (OSError, subprocess.TimeoutExpired) as e:
        raise DepotError(f"opencode api {method} {path} failed: {e}") from e
    if proc.returncode == 0:
        return True
    detail = f"{proc.stderr.strip()} {proc.stdout.strip()}".strip()
    if "HTTP 404" in proc.stderr or "NotFound" in proc.stdout:
        return False
    raise DepotError(f"opencode api {method} {path} failed (exit {proc.returncode}): {detail[:400]}")


def archive_session(session_id: str, *, db_path: Path | None = None) -> bool:
    """Archive a session. Returns False when it does not exist."""
    if _db_is_v2(db_path):
        return _opencode_api("PATCH", f"/api/session/{session_id}", {"archived": True})
    return _update_session(session_id, {"time_archived": int(datetime.now(UTC).timestamp() * 1000)}, db_path)


def unarchive_session(session_id: str, *, db_path: Path | None = None) -> bool:
    """Restore an archived session to active."""
    if _db_is_v2(db_path):
        return _opencode_api("PATCH", f"/api/session/{session_id}", {"archived": False})
    return _update_session(session_id, {"time_archived": None}, db_path)


def rename_session(session_id: str, title: str, *, db_path: Path | None = None) -> bool:
    """Update the session title."""
    if _db_is_v2(db_path):
        return _opencode_api("PATCH", f"/api/session/{session_id}", {"title": title})
    return _update_session(session_id, {"title": title}, db_path)


def delete_session(session_id: str, *, db_path: Path | None = None) -> bool:
    """Delete a session permanently (2.x: through the server; 1.x: FK cascade)."""
    if _db_is_v2(db_path):
        return _opencode_api("DELETE", f"/api/session/{session_id}")
    conn = _connect(db_path, read_only=False)
    try:
        cur = conn.execute("DELETE FROM session WHERE id = ?", (session_id,))
        conn.commit()
        return cur.rowcount > 0
    finally:
        conn.close()


def _update_session(session_id: str, fields: dict[str, Any], db_path: Path | None) -> bool:
    if not fields:
        return False
    conn = _connect(db_path, read_only=False)
    try:
        cols = ", ".join(f"{k} = ?" for k in fields)
        cur = conn.execute(f"UPDATE session SET {cols} WHERE id = ?", [*fields.values(), session_id])
        conn.commit()
        return cur.rowcount > 0
    finally:
        conn.close()


def depot_stats(*, db_path: Path | None = None) -> dict[str, Any]:
    """Aggregate stats across the whole depot."""
    conn = _connect(db_path, read_only=True)
    try:
        v2 = is_v2(conn)
        table = "session_v2" if v2 else "session"
        totals = conn.execute(
            f"""
            SELECT COUNT(*) AS total,
                   SUM(CASE WHEN time_archived IS NOT NULL THEN 1 ELSE 0 END) AS archived,
                   SUM(CASE WHEN time_archived IS NULL THEN 1 ELSE 0 END) AS active,
                   COALESCE(SUM(cost), 0) AS total_cost,
                   COALESCE(SUM(tokens_input), 0) AS tokens_input,
                   COALESCE(SUM(tokens_output), 0) AS tokens_output,
                   COALESCE(SUM(tokens_reasoning), 0) AS tokens_reasoning,
                   COALESCE(SUM(tokens_cache_read), 0) AS tokens_cache_read
            FROM {table}
            """
        ).fetchone()

        by_agent = conn.execute(
            f"""
            SELECT COALESCE(agent, 'unknown') AS agent, COUNT(*) AS count,
                   COALESCE(SUM(cost), 0) AS cost,
                   COALESCE(SUM(tokens_input), 0) AS tokens_input,
                   COALESCE(SUM(tokens_output), 0) AS tokens_output,
                   COALESCE(SUM(tokens_reasoning), 0) AS tokens_reasoning,
                   COALESCE(SUM(tokens_cache_read), 0) AS tokens_cache_read,
                   MIN(model) AS model
            FROM {table} GROUP BY agent ORDER BY count DESC LIMIT 10
            """
        ).fetchall()

        by_project = conn.execute(
            f"""
            SELECT project_id, COUNT(*) AS count, COALESCE(SUM(cost), 0) AS cost,
                   COALESCE(SUM(tokens_input), 0) AS tokens_input,
                   COALESCE(SUM(tokens_output), 0) AS tokens_output,
                   COALESCE(SUM(tokens_reasoning), 0) AS tokens_reasoning,
                   COALESCE(SUM(tokens_cache_read), 0) AS tokens_cache_read,
                   MIN(model) AS model
            FROM {table} GROUP BY project_id ORDER BY count DESC LIMIT 10
            """
        ).fetchall()

        top_cost = conn.execute(
            f"""
            SELECT id, title, cost, model, tokens_input, tokens_output,
                   tokens_reasoning, tokens_cache_read
            FROM {table} ORDER BY cost DESC LIMIT 5
            """
        ).fetchall()

        all_cost_rows = conn.execute(
            f"SELECT model, cost, tokens_input, tokens_output, tokens_reasoning, tokens_cache_read FROM {table}"
        ).fetchall()
        est_total = 0.0
        est_known = 0
        for r in all_cost_rows:
            est = _restate_cost(r)
            if est is not None:
                est_total += est
                est_known += 1

        def _est_for_row(r: sqlite3.Row) -> float:
            est = _restate_cost(r)
            return est if est is not None else round(r["cost"] or 0, 4)

        db_path_resolved = db_path or default_db_path()
        db_size = db_path_resolved.stat().st_size if db_path_resolved.exists() else 0
        if v2:
            messages = conn.execute("SELECT COUNT(*) FROM session_message").fetchone()[0]
            parts = conn.execute("SELECT COUNT(*) FROM session_part").fetchone()[0]
            type_sql = "SELECT type AS t, COUNT(*) AS c FROM session_part GROUP BY t ORDER BY c DESC LIMIT 8"
        else:
            messages = conn.execute("SELECT COUNT(*) FROM message").fetchone()[0]
            parts = conn.execute("SELECT COUNT(*) FROM part").fetchone()[0]
            type_sql = (
                "SELECT json_extract(data, '$.type') AS t, COUNT(*) AS c FROM part GROUP BY t ORDER BY c DESC LIMIT 8"
            )
        part_types = {str(r[0]): r[1] for r in conn.execute(type_sql).fetchall()}
        last_updated = conn.execute(f"SELECT MAX(time_updated) FROM {table}").fetchone()[0]

        return {
            "totals": {
                "total": totals["total"],
                "archived": totals["archived"] or 0,
                "active": totals["active"] or 0,
                "total_cost": round(totals["total_cost"] or 0, 4),
                "estimated_cost": round(est_total, 2),
                "estimated_cost_known_sessions": est_known,
                "tokens_input": totals["tokens_input"] or 0,
                "tokens_output": totals["tokens_output"] or 0,
                "tokens_reasoning": totals["tokens_reasoning"] or 0,
                "tokens_cache_read": totals["tokens_cache_read"] or 0,
                "cache_hit_ratio": _cache_hit_ratio(totals["tokens_input"], totals["tokens_cache_read"]),
            },
            "db": {
                "schema": "v2" if v2 else "v1",
                "path": str(db_path_resolved),
                "size_bytes": db_size,
                "messages": messages,
                "parts": parts,
                "part_types": part_types,
                "last_updated_ms": last_updated,
            },
            "by_agent": [
                {
                    **dict(r),
                    "cost_est": _est_for_row(r),
                    "cache_hit_ratio": _cache_hit_ratio(r["tokens_input"], r["tokens_cache_read"]),
                }
                for r in by_agent
            ],
            "by_project": [
                {
                    **dict(r),
                    "cost_est": _est_for_row(r),
                    "cache_hit_ratio": _cache_hit_ratio(r["tokens_input"], r["tokens_cache_read"]),
                }
                for r in by_project
            ],
            "top_cost": [
                {
                    "id": r["id"],
                    "title": r["title"],
                    "cost": round(r["cost"] or 0, 4),
                    "cost_est": _est_for_row(r),
                }
                for r in top_cost
            ],
        }
    finally:
        conn.close()


def usage_series(*, days: int = 30, db_path: Path | None = None) -> dict[str, Any]:
    """Daily buckets of tokens + cost from assistant messages.

    Time source is the message's own ``time.created`` (provider usage arrives
    per completion). Cost comes in two flavors: ``cost_stored`` (what opencode
    recorded at message time, variant pricing included) and ``cost_est``
    (restated at current base rates; only summed for priceable models, see
    ``cost_est_known``). Gap days are filled with zero buckets so charts
    render continuously.
    """
    conn = _connect(db_path, read_only=True)
    try:
        cutoff_ms = int(datetime.now(UTC).timestamp() * 1000) - days * 86_400_000
        if is_v2(conn):
            # 2.x: one row per assistant message, model as {id, providerID}.
            sql = """
            SELECT json_extract(data, '$.model.id') AS model_id,
                   json_extract(data, '$.tokens.input') AS t_in,
                   json_extract(data, '$.tokens.output') AS t_out,
                   json_extract(data, '$.tokens.reasoning') AS t_reason,
                   json_extract(data, '$.tokens.cache.read') AS t_cache,
                   json_extract(data, '$.tokens.cache.write') AS t_cache_w,
                   json_extract(data, '$.cost') AS cost,
                   time_created AS ts
            FROM session_message
            WHERE type = 'assistant'
              AND time_created >= ?
              AND json_extract(data, '$.tokens.input') IS NOT NULL
            """
        else:
            sql = """
            SELECT json_extract(data, '$.modelID') AS model_id,
                   json_extract(data, '$.tokens.input') AS t_in,
                   json_extract(data, '$.tokens.output') AS t_out,
                   json_extract(data, '$.tokens.reasoning') AS t_reason,
                   json_extract(data, '$.tokens.cache.read') AS t_cache,
                   json_extract(data, '$.tokens.cache.write') AS t_cache_w,
                   json_extract(data, '$.cost') AS cost,
                   json_extract(data, '$.time.created') AS ts
            FROM message
            WHERE json_extract(data, '$.role') = 'assistant'
              AND json_extract(data, '$.tokens.input') IS NOT NULL
              AND json_extract(data, '$.time.created') >= ?
            """
        rows = conn.execute(sql, (cutoff_ms,)).fetchall()

        raw: dict[str, dict[str, Any]] = {}
        for model_id, t_in, t_out, t_reason, t_cache, t_cache_w, cost, ts in rows:
            if not ts:
                continue
            day = datetime.fromtimestamp(int(ts) / 1000, tz=UTC).strftime("%Y-%m-%d")
            b = raw.setdefault(
                day,
                {
                    "messages": 0,
                    "tokens_input": 0,
                    "tokens_output": 0,
                    "tokens_reasoning": 0,
                    "tokens_cache_read": 0,
                    "tokens_cache_write": 0,
                    "cost_stored": 0.0,
                    "cost_est": 0.0,
                    "cost_est_known": 0,
                },
            )
            b["messages"] += 1
            b["tokens_input"] += t_in or 0
            b["tokens_output"] += t_out or 0
            b["tokens_reasoning"] += t_reason or 0
            b["tokens_cache_read"] += t_cache or 0
            b["tokens_cache_write"] += t_cache_w or 0
            b["cost_stored"] += cost or 0
            est = _cost_from_parts(model_id, t_in or 0, t_out or 0, t_reason or 0, t_cache or 0)
            if est is not None:
                b["cost_est"] += est
                b["cost_est_known"] += 1

        # Fill gap days so charts are continuous.
        if raw:
            first = min(raw)
            last = max(raw)
            cursor = datetime.strptime(first, "%Y-%m-%d")
            end = datetime.strptime(last, "%Y-%m-%d")
            while cursor < end:
                key = cursor.strftime("%Y-%m-%d")
                raw.setdefault(
                    key,
                    {
                        "messages": 0,
                        "tokens_input": 0,
                        "tokens_output": 0,
                        "tokens_reasoning": 0,
                        "tokens_cache_read": 0,
                        "tokens_cache_write": 0,
                        "cost_stored": 0.0,
                        "cost_est": 0.0,
                        "cost_est_known": 0,
                    },
                )
                cursor += timedelta(days=1)

        buckets = [
            {
                "day": day,
                "cache_hit_ratio": _cache_hit_ratio(raw[day]["tokens_input"], raw[day]["tokens_cache_read"]),
                **raw[day],
            }
            for day in sorted(raw)
        ]
        totals = {
            "messages": sum(b["messages"] for b in buckets),
            "tokens_input": sum(b["tokens_input"] for b in buckets),
            "tokens_output": sum(b["tokens_output"] for b in buckets),
            "tokens_reasoning": sum(b["tokens_reasoning"] for b in buckets),
            "tokens_cache_read": sum(b["tokens_cache_read"] for b in buckets),
            "tokens_cache_write": sum(b["tokens_cache_write"] for b in buckets),
            "cost_stored": round(sum(b["cost_stored"] for b in buckets), 4),
            "cost_est": round(sum(b["cost_est"] for b in buckets), 4),
            "cache_hit_ratio": _cache_hit_ratio(
                sum(b["tokens_input"] for b in buckets), sum(b["tokens_cache_read"] for b in buckets)
            ),
        }
        return {"days": days, "buckets": buckets, "totals": totals}
    finally:
        conn.close()
