"""Depot on an opencode 2.x database.

A 2.x opencode.db keeps the 1.x tables (session/message/part) frozen at the
moment of the upgrade and writes session_v2/session_message/session_part.
The fixture holds both: stale 1.x rows with "STALE" titles that must never
show, and live 2.x rows in the shapes seen on Goliath (2026-12-06):

- user messages carry their prose in data.text
- older assistant messages keep entries inline in data.content
- newer assistant messages leave content empty and use session_part rows
- assistant data carries model {id}, tokens, cost and snapshot.files
"""

import json
import sqlite3
import subprocess
from datetime import UTC, datetime
from itertools import islice
from pathlib import Path
from unittest.mock import MagicMock

import pytest

from opencode_cli_mcp import depot

V1 = """
CREATE TABLE session (
    id text PRIMARY KEY, project_id text, parent_id text, slug text, directory text, title text,
    version text, share_url text, summary_additions integer, summary_deletions integer,
    summary_files integer, summary_diffs text, revert text, permission text,
    time_created integer, time_updated integer, time_compacting integer, time_archived integer,
    workspace_id text, path text, agent text, model text, cost real, tokens_input integer,
    tokens_output integer, tokens_reasoning integer, tokens_cache_read integer,
    tokens_cache_write integer, metadata text
);
CREATE TABLE message (id text PRIMARY KEY, session_id text, time_created integer, time_updated integer, data text);
CREATE TABLE part (id text PRIMARY KEY, message_id text, session_id text, time_created integer,
    time_updated integer, data text);
"""

V2 = """
CREATE TABLE session_v2 (
    id text PRIMARY KEY, project_id text, workspace_id text, parent_id text, fork_session_id text,
    fork_boundary text, slug text, directory text, path text, title text, version text, share_url text,
    summary_additions integer, summary_deletions integer, summary_files integer, summary_diffs text,
    metadata text, cost real, tokens_input integer, tokens_output integer, tokens_reasoning integer,
    tokens_cache_read integer, tokens_cache_write integer, revert text, permission text, agent text,
    model text, time_created integer, time_updated integer, time_compacting integer,
    time_archived integer
);
CREATE TABLE session_message (id text PRIMARY KEY, session_id text, type text, seq integer,
    time_created integer, time_updated integer, data text);
CREATE TABLE session_part (message_id text, session_id text, ordinal integer, type text, call_id text,
    time_created integer, time_updated integer, data text, PRIMARY KEY (message_id, ordinal));
CREATE TABLE account (id text PRIMARY KEY, access_token text);
"""

NOW = int(datetime.now(UTC).timestamp() * 1000)
DAY = 86_400_000


def _session(conn, table, sid, title, *, archived=False, cost=0.5, updated=NOW):
    conn.execute(
        f"""INSERT INTO {table} (id, project_id, slug, directory, title, version, time_created, time_updated,
            time_archived, agent, model, cost, tokens_input, tokens_output, tokens_reasoning,
            tokens_cache_read, tokens_cache_write)
            VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
        (
            sid,
            "proj1",
            sid,
            r"D:\Dev\repos\splatcraft",
            title,
            "2",
            updated - DAY,
            updated,
            updated if archived else None,
            "build",
            json.dumps({"id": "deepseek-v4-flash", "providerID": "deepseek"}),
            cost,
            1000,
            200,
            50,
            4000,
            0,
        ),
    )


def _msg(conn, mid, sid, mtype, seq, ts, data):
    conn.execute(
        "INSERT INTO session_message (id, session_id, type, seq, time_created, time_updated, data) "
        "VALUES (?,?,?,?,?,?,?)",
        (mid, sid, mtype, seq, ts, ts, json.dumps(data)),
    )


def _part(conn, mid, sid, ordinal, ptype, ts, data):
    conn.execute(
        "INSERT INTO session_part (message_id, session_id, ordinal, type, time_created, time_updated, data) "
        "VALUES (?,?,?,?,?,?,?)",
        (mid, sid, ordinal, ptype, ts, ts, json.dumps(data)),
    )


@pytest.fixture()
def v2_db(tmp_path: Path, monkeypatch) -> Path:
    from opencode_cli_mcp import meta

    monkeypatch.setenv(meta.META_DB_ENV, str(tmp_path / "meta.db"))
    db = tmp_path / "opencode.db"
    conn = sqlite3.connect(db)
    conn.executescript(V1 + V2)
    # Frozen 1.x data: same ids, stale titles, must never be read.
    _session(conn, "session", "ses_a", "STALE A", updated=NOW - 30 * DAY)
    conn.execute(
        "INSERT INTO part (id, message_id, session_id, time_created, time_updated, data) VALUES (?,?,?,?,?,?)",
        ("p_old", "m_old", "ses_a", NOW - 30 * DAY, NOW - 30 * DAY, json.dumps({"type": "text", "text": "gaussian"})),
    )
    conn.execute("INSERT INTO account VALUES ('acc', 'SECRET-TOKEN-MARKER')")

    _session(conn, "session_v2", "ses_a", "Splat pipeline", cost=1.25)
    _session(conn, "session_v2", "ses_b", "Archived chat", archived=True, updated=NOW - 2 * DAY)
    t = NOW - 3_600_000
    _msg(conn, "m1", "ses_a", "user", 1, t, {"time": {"created": t}, "text": "Train a gaussian splat please"})
    _msg(
        conn,
        "m2",
        "ses_a",
        "assistant",
        2,
        t + 1000,
        {
            "time": {"created": t + 1000},
            "agent": "build",
            "model": {"id": "deepseek-v4-flash", "providerID": "deepseek"},
            "content": [
                {"type": "reasoning", "text": "secret plan mentions gaussian too"},
                {"type": "text", "text": "Starting ns-train splatfacto now."},
                {
                    "type": "tool",
                    "id": "c1",
                    "name": "edit",
                    "state": {
                        "status": "completed",
                        "input": {"path": "src/train.py", "oldString": "a = 1", "newString": "a = 2"},
                    },
                },
            ],
            "tokens": {"input": 100, "output": 20, "reasoning": 5, "cache": {"read": 300, "write": 0}},
            "cost": 0.01,
            "snapshot": {"files": ["src/train.py", "README.md"]},
        },
    )
    # Newer shape: empty content, entries in session_part.
    _msg(
        conn,
        "m3",
        "ses_a",
        "assistant",
        3,
        t + 2000,
        {
            "time": {"created": t + 2000},
            "content": [],
            "tokens": {"input": 50, "output": 10, "reasoning": 0, "cache": {"read": 100, "write": 0}},
            "cost": 0.02,
            "model": {"id": "deepseek-v4-flash"},
            "snapshot": {"files": ["README.md", "docs/SPLAT.md"]},
        },
    )
    _part(conn, "m3", "ses_a", 0, "reasoning", t + 2000, {"type": "reasoning", "text": "think"})
    _part(conn, "m3", "ses_a", 1, "text", t + 2001, {"type": "text", "text": "Done: the splat is exported."})
    _part(
        conn,
        "m3",
        "ses_a",
        2,
        "tool",
        t + 2002,
        {"type": "tool", "name": "write", "state": {"input": {"path": "out.ply", "content": "ply data"}}},
    )
    _msg(conn, "m4", "ses_a", "idle", 4, t + 3000, {"time": {"created": t + 3000}, "outcome": "succeeded"})
    _msg(conn, "m5", "ses_b", "user", 1, NOW - 2 * DAY, {"text": "old archived gaussian question"})
    _msg(conn, "m6", "ses_b", "user", 2, NOW - 40 * DAY, {"text": "forty days: ancient relic"})
    _msg(conn, "m7", "ses_b", "user", 3, NOW - 200 * DAY, {"text": "two hundred days: ancient relic"})
    conn.commit()
    conn.close()
    monkeypatch.setenv(depot.DB_PATH_ENV, str(db))
    return db


def test_detects_v2(v2_db):
    conn = sqlite3.connect(v2_db)
    try:
        assert depot.is_v2(conn)
        assert depot.session_table(conn) == "session_v2"
    finally:
        conn.close()


def test_list_reads_v2_not_frozen_v1(v2_db):
    page = depot.list_sessions()
    titles = {s["id"]: s["title"] for s in page["sessions"]}
    assert titles == {"ses_a": "Splat pipeline", "ses_b": "Archived chat"}
    assert page["total"] == 2
    active = depot.list_sessions(status="active")
    assert [s["id"] for s in active["sessions"]] == ["ses_a"]


def test_get_session_counts_v2_tables(v2_db):
    s = depot.get_session("ses_a")
    assert s is not None
    assert s["title"] == "Splat pipeline"
    assert s["message_count"] == 4
    assert s["part_count"] == 3


def test_transcript_merges_inline_content_and_parts(v2_db):
    rows = depot.get_session_transcript("ses_a")
    assert [(r["role"], r["text"]) for r in rows] == [
        ("user", "Train a gaussian splat please"),
        ("assistant", "Starting ns-train splatfacto now."),
        ("assistant", "Done: the splat is exported."),
    ]


def test_iter_entries_tools(v2_db):
    conn = sqlite3.connect(v2_db)
    try:
        tools = [e["name"] for _r, _t, e in depot.iter_entries(conn, "ses_a", kinds=("tool",))]
        assert tools == ["edit", "write"]
        first = list(islice(depot.iter_entries(conn, "ses_a"), 1))
        assert first[0][0] == "user"
    finally:
        conn.close()


def test_snapshot_files_dedup(v2_db):
    conn = sqlite3.connect(v2_db)
    try:
        assert depot.snapshot_files(conn, "ses_a") == ["src/train.py", "README.md", "docs/SPLAT.md"]
    finally:
        conn.close()


def test_search_hits_user_inline_and_part_text(v2_db):
    r = depot.search_transcripts("splat")
    snippets = sorted(h["snippet"] for h in r["results"])
    assert snippets == [
        "Done: the splat is exported.",
        "Starting ns-train splatfacto now.",
        "Train a gaussian splat please",
    ]
    assert all(h["title"] == "Splat pipeline" for h in r["results"])


def test_search_ignores_reasoning_only_matches_and_frozen_v1(v2_db):
    # "secret plan" only occurs in a reasoning entry.
    assert depot.search_transcripts("secret plan")["count"] == 0
    hits = depot.search_transcripts("gaussian")["results"]
    texts = {h["snippet"] for h in hits}
    assert texts == {"Train a gaussian splat please", "old archived gaussian question"}
    assert depot.search_transcripts("gaussian", include_archived=False)["count"] == 1


def test_search_timeframe(v2_db):
    assert depot.search_transcripts("gaussian", timeframe_days=1)["count"] == 1


def test_search_widens_to_all_time_without_duplicates(v2_db):
    r = depot.search_transcripts("ancient relic", limit=10)
    assert sorted(h["snippet"] for h in r["results"]) == [
        "forty days: ancient relic",
        "two hundred days: ancient relic",
    ]
    # limit reached inside the 30-day window: no older hit is needed.
    assert depot.search_transcripts("splat", limit=1)["count"] == 1


def test_stats_v2(v2_db):
    st = depot.depot_stats()
    assert st["db"]["schema"] == "v2"
    assert st["totals"]["total"] == 2
    assert st["db"]["messages"] == 7
    assert st["db"]["part_types"] == {"tool": 1, "text": 1, "reasoning": 1}
    assert "SECRET-TOKEN-MARKER" not in json.dumps(st)


def test_usage_series_v2(v2_db):
    u = depot.usage_series(days=7)
    assert u["totals"]["messages"] == 2
    assert u["totals"]["tokens_input"] == 150
    assert u["totals"]["tokens_cache_read"] == 400
    assert u["totals"]["cost_stored"] == pytest.approx(0.03)


def _run_ok(stdout="{}"):
    return subprocess.CompletedProcess(args=[], returncode=0, stdout=stdout, stderr="")


def test_v2_writes_go_through_opencode_api(v2_db, monkeypatch):
    calls = []

    def fake_run(cmd, **kw):
        calls.append(cmd)
        return _run_ok()

    monkeypatch.setenv("OPENCODE_BINARY", "opencode-test")
    monkeypatch.setattr(subprocess, "run", fake_run)
    assert depot.rename_session("ses_a", "New title")
    assert depot.archive_session("ses_a")
    assert depot.unarchive_session("ses_a")
    assert depot.delete_session("ses_a")
    assert [c[1:4] for c in calls] == [
        ["api", "PATCH", "/api/session/ses_a"],
        ["api", "PATCH", "/api/session/ses_a"],
        ["api", "PATCH", "/api/session/ses_a"],
        ["api", "DELETE", "/api/session/ses_a"],
    ]
    bodies = [json.loads(c[c.index("--data") + 1]) for c in calls[:3]]
    assert bodies == [{"title": "New title"}, {"archived": True}, {"archived": False}]
    assert "--data" not in calls[3]
    # The database itself was not modified.
    assert depot.get_session("ses_a")["title"] == "Splat pipeline"


def test_v2_write_not_found_and_failure(v2_db, monkeypatch):
    monkeypatch.setenv("OPENCODE_BINARY", "opencode-test")
    not_found = subprocess.CompletedProcess(
        args=[], returncode=1, stdout='{"_tag":"SessionNotFoundError"}', stderr="HTTP 404 Not Found"
    )
    monkeypatch.setattr(subprocess, "run", MagicMock(return_value=not_found))
    assert depot.rename_session("ses_missing", "x") is False

    down = subprocess.CompletedProcess(args=[], returncode=1, stdout="", stderr="connection refused")
    monkeypatch.setattr(subprocess, "run", MagicMock(return_value=down))
    with pytest.raises(depot.DepotError, match="connection refused"):
        depot.delete_session("ses_a")


def test_rag_collectors_on_v2(v2_db):
    from opencode_cli_mcp import rag

    conn = sqlite3.connect(v2_db)
    conn.row_factory = sqlite3.Row
    try:
        texts = rag._collect_session_texts(conn, "ses_a", "Splat pipeline")
        assert "Done: the splat is exported." in texts
        rows = rag._collect_code_rows(conn, {"id": "ses_a", "title": "Splat pipeline"})
        kinds = {(r["kind"], r["path"]) for r in rows}
        assert ("patch", "docs/SPLAT.md") in kinds
        assert ("edit", "src/train.py") in kinds
        assert ("edit", "out.ply") in kinds
    finally:
        conn.close()
