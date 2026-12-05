import html
from datetime import UTC, datetime
from typing import Annotated

from pydantic import Field

from opencode_cli_mcp.client import OpencodeClient, get_client


async def _ensure(client: OpencodeClient) -> dict | None:
    if not await client.ensure_server():
        reason = client.last_error or "opencode serve is not running"
        return {"success": False, "message": f"opencode serve unavailable: {reason}", "data": {}}
    return None


async def opencode_list_sessions() -> dict:
    """List all active and recent opencode sessions.

    ## Return Format
    {"success": bool, "message": str, "data": {"sessions": [{"id": str}]}}

    ## Examples
    opencode_list_sessions()
    """

    client = get_client()
    err = await _ensure(client)
    if err:
        return err
    sessions = await client.list_sessions()
    return {
        "success": True,
        "message": f"Found {len(sessions)} sessions",
        "data": {"sessions": sessions},
    }


async def opencode_get_session(
    session_id: Annotated[str, Field(description="Session ID to retrieve")],
) -> dict:
    """Get detailed information about a specific opencode session.

    Returns its metadata and state.

    ## Return Format
    {"success": bool, "message": str, "data": {"session": dict}}

    ## Examples
    opencode_get_session(session_id="sess_01")
    """

    client = get_client()
    err = await _ensure(client)
    if err:
        return err
    session = await client.get_session(session_id)
    return {
        "success": True,
        "message": f"Retrieved session {session_id}",
        "data": {"session": session},
    }


async def opencode_send_message(
    session_id: Annotated[str, Field(description="Session ID to send message to")],
    message: Annotated[str, Field(description="Message text to send to the agent")],
) -> dict:
    """Send a message to an existing opencode session.

    Use this to continue a conversation with a running agent.

    ## Return Format
    {"success": bool, "message": str, "data": {"result": dict}}

    ## Examples
    opencode_send_message(session_id="sess_01", message="continue")
    """

    client = get_client()
    err = await _ensure(client)
    if err:
        return err
    result = await client.send_message(session_id, message)
    return {
        "success": True,
        "message": "Message sent to session",
        "data": {"result": result},
    }


async def opencode_session_diff(
    session_id: Annotated[str, Field(description="Session ID to diff")],
) -> dict:
    """Show files created, modified, and deleted in a session.

    Returns a diff summary with file paths and change types.

    ## Return Format
    {"success": bool, "message": str, "data": {"diff": dict}}

    ## Examples
    opencode_session_diff(session_id="sess_01")
    """

    client = get_client()
    err = await _ensure(client)
    if err:
        return err
    try:
        diff = await client.get_session_diff(session_id)
    except Exception as e:
        return {"success": False, "message": f"Diff failed: {e}", "data": {}}
    return {
        "success": True,
        "message": f"Session {session_id} diff retrieved",
        "data": {"diff": diff},
    }


async def opencode_rename_session(
    session_id: Annotated[str, Field(description="Session ID to rename")],
    title: Annotated[str, Field(description="New session title")],
) -> dict:
    """Rename an opencode session via the serve API (session.update).

    Uses the live server so the running opencode UI picks up the title
    immediately. For offline rename (serve down) use opencode_depot(action="rename").

    ## Return Format
    {"success": bool, "message": str, "data": {"session_id": str, "title": str, "result": dict}}

    ## Examples
    opencode_rename_session(session_id="sess_01", title="Refactor auth module")
    """

    title = (title or "").strip()
    if not title:
        return {"success": False, "message": "title is required", "data": {}}

    client = get_client()
    err = await _ensure(client)
    if err:
        return err
    result = await client.update_session(session_id, title)
    return {
        "success": True,
        "message": f"Renamed session {session_id}",
        "data": {"session_id": session_id, "title": title, "result": result},
    }


async def opencode_delete_session(
    session_id: Annotated[str, Field(description="Session ID to delete")],
    confirm: Annotated[bool, Field(description="Must be True - deletion is permanent")] = False,
) -> dict:
    """Delete an opencode session via the serve API (session.delete).

    Removes the session and all its messages/parts. Permanent - no recovery.
    Requires confirm=True. For offline delete (serve down) use
    opencode_depot(action="delete").

    ## Return Format
    {"success": bool, "message": str, "data": {"session_id": str, "result": dict}}

    ## Examples
    opencode_delete_session(session_id="sess_01", confirm=True)
    """

    if not confirm:
        return {
            "success": False,
            "message": "confirm=True required - deletion is permanent",
            "data": {},
            "recovery_options": ["Call again with confirm=True"],
        }

    client = get_client()
    err = await _ensure(client)
    if err:
        return err
    result = await client.delete_session(session_id)
    return {
        "success": True,
        "message": f"Deleted session {session_id} (permanent)",
        "data": {"session_id": session_id, "result": result},
    }


async def opencode_get_messages(
    session_id: Annotated[str, Field(description="Session ID to retrieve messages from")],
    limit: Annotated[int, Field(description="Maximum number of messages to retrieve")] = 50,
) -> dict:
    """Retrieve message history from an opencode session.

    Returns the conversation transcript between the user and the agent.

    ## Return Format
    {"success": bool, "message": str, "data": {"messages": [{"role": str}]}}

    ## Examples
    opencode_get_messages(session_id="sess_01", limit=100)
    """

    client = get_client()
    err = await _ensure(client)
    if err:
        return err
    messages = await client.get_messages(session_id, limit=limit)
    return {
        "success": True,
        "message": f"Retrieved {len(messages)} messages",
        "data": {"messages": messages},
    }


def _msg_role(msg: dict) -> str:
    # Modern opencode messages nest identity in `info` ({role, agent, model,
    # time:{created}}); older API versions put role at the top.
    role = msg.get("info", {}).get("role") if isinstance(msg.get("info"), dict) else None
    if role:
        return str(role)
    return str(msg.get("role", "unknown"))


def _msg_text(msg: dict) -> str:
    """Concatenated text-part content of a message (the actual prose)."""
    parts = msg.get("parts", msg.get("content", []))
    if not isinstance(parts, list):
        return str(parts) if parts else ""
    texts = [str(p.get("text", "")) for p in parts if isinstance(p, dict) and p.get("type") == "text" and p.get("text")]
    return "\n".join(t for t in texts if t.strip())


def _msg_ts(msg: dict) -> str:
    ts = None
    info = msg.get("info") if isinstance(msg.get("info"), dict) else None
    if info and isinstance(info.get("time"), dict):
        ts = info["time"].get("created")
    if ts is None:
        ts = msg.get("createdAt") or msg.get("timestamp") or ""
    if ts and isinstance(ts, (int, float)):
        return datetime.fromtimestamp(ts / 1000, tz=UTC).strftime("%Y-%m-%d %H:%M UTC")
    return str(ts) if ts else ""


async def opencode_session_grep(
    query: Annotated[str, Field(description="Text to search for in session messages")],
    session_limit: Annotated[int, Field(description="Max sessions to search", ge=1, le=200)] = 50,
    max_messages: Annotated[int, Field(description="Max messages to fetch per session", ge=1, le=500)] = 100,
) -> dict:
    """Search across all opencode sessions for a text string in messages.

    Returns sessions with matching message excerpts.

    ## Return Format
    {"success": bool, "message": str, "data": {"results": [{"session_id": str, "matches": list}], "sessions_with_matches": int}}

    ## Examples
    opencode_session_grep(query="refactor", session_limit=50)
    """
    client = get_client()
    err = await _ensure(client)
    if err:
        return err

    sessions = await client.list_sessions()
    query_lower = query.lower()
    matches = []

    for sess in (sessions or [])[:session_limit]:
        sid = sess.get("id") or sess.get("session_id")
        if not sid:
            continue
        try:
            messages = await client.get_messages(sid, limit=max_messages)
        except Exception:
            continue
        sess_matches = []
        for msg in messages or []:
            text = _msg_text(msg)
            if query_lower in text.lower():
                snippet = text[:300] + "..." if len(text) > 300 else text
                sess_matches.append(
                    {
                        "role": _msg_role(msg),
                        "ts": _msg_ts(msg),
                        "snippet": snippet,
                    }
                )
        if sess_matches:
            matches.append(
                {
                    "session_id": sid,
                    "title": sess.get("title") or sess.get("name", ""),
                    "created_at": sess.get("createdAt", ""),
                    "matches": sess_matches[:10],
                    "match_count": len(sess_matches),
                }
            )

    return {
        "success": True,
        "message": f"Searched {min(len(sessions or []), session_limit)} sessions, found matches in {len(matches)}",
        "data": {
            "query": query,
            "results": matches,
            "total_sessions_searched": min(len(sessions or []), session_limit),
            "sessions_with_matches": len(matches),
        },
    }


async def opencode_export_session(
    session_id: Annotated[str, Field(description="Session ID to export")],
    format: Annotated[str, Field(description="Export format: markdown or html")] = "markdown",
    max_messages: Annotated[int, Field(description="Max messages to export", ge=1, le=1000)] = 200,
) -> dict:
    """Export an opencode session transcript as markdown or HTML.

    ## Return Format
    {"success": bool, "message": str, "data": {"session_id": str, "format": str, "output": str, "filename": str}}

    ## Examples
    opencode_export_session(session_id="sess_01", format="markdown")
    """
    client = get_client()
    err = await _ensure(client)
    if err:
        return err

    session = await client.get_session(session_id)
    messages = await client.get_messages(session_id, limit=max_messages)

    title = session.get("title") or session.get("name") or f"opencode-session-{session_id[:8]}"

    if format == "html":
        ts = _msg_ts(session)
        lines = [
            "<!DOCTYPE html>",
            '<html><head><meta charset="utf-8">',
            f"<title>{html.escape(str(title))}</title>",
            "<style>",
            "body{max-width:800px;margin:2em auto;padding:0 1em;"
            "font:14px/1.6 system-ui;color:#e2e8f0;background:#0f172a}",
            "h1{color:#f59e0b}",
            ".msg{margin:1em 0;padding:1em;border-radius:8px}",
            ".user{background:#1e293b}",
            ".assistant{background:#1e293b;border-left:3px solid #f59e0b}",
            ".ts{color:#64748b;font-size:12px}",
            "pre{background:#020617;padding:1em;border-radius:4px;overflow-x:auto}",
            "code{font:13px/1.5 'JetBrains Mono',monospace}",
            "</style></head><body>",
            f"<h1>{html.escape(str(title))}</h1>",
            f"<p class='ts'>Session {html.escape(session_id)}</p>",
        ]
        for msg in messages or []:
            role = _msg_role(msg)
            text = html.escape(_msg_text(msg))
            ts = html.escape(_msg_ts(msg))
            lines.append(f"<div class='msg {role}'>")
            lines.append(f"  <p class='ts'>{role} &mdash; {ts}</p>")
            lines.append(f"  <pre>{text}</pre>" if "\n" in text else f"  <p>{text}</p>")
            lines.append("</div>")
        lines.append("</body></html>")
        output = "\n".join(lines)
        ext = "html"
    else:
        lines = [
            f"# {title}",
            "",
            f"Session: {session_id}",
            "",
            "---",
            "",
        ]
        for msg in messages or []:
            role = _msg_role(msg)
            text = _msg_text(msg)
            ts = _msg_ts(msg)
            lines.append(f"## {role}")
            if ts:
                lines.append(f"*{ts}*")
            lines.append("")
            lines.append(text)
            lines.append("")
            lines.append("---")
            lines.append("")
        output = "\n".join(lines)
        ext = "md"

    return {
        "success": True,
        "message": f"Exported session {session_id} as {format} ({len(output)} chars)",
        "data": {
            "session_id": session_id,
            "title": title,
            "format": format,
            "output": output,
            "message_count": len(messages or []),
            "filename": f"{title}.{ext}",
        },
    }
