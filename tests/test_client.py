from unittest.mock import AsyncMock, MagicMock, patch

import httpx
import pytest

from opencode_cli_mcp import client as client_mod
from opencode_cli_mcp.client import (
    OpencodeClient,
    _serve_auth,
    _serve_password,
    merge_config_documents,
    normalize_message,
)


@pytest.fixture(autouse=True)
def _isolated_password(monkeypatch, tmp_path):
    """Never touch the real %LOCALAPPDATA% password file from tests."""
    monkeypatch.delenv("OPENCODE_SERVER_PASSWORD", raising=False)
    monkeypatch.delenv("OPENCODE_CLI_MCP_SERVE_PASSWORD", raising=False)
    monkeypatch.setattr(client_mod, "_state_dir", lambda: tmp_path)


def test_serve_auth_with_password(monkeypatch):
    monkeypatch.setenv("OPENCODE_SERVER_PASSWORD", "sekret")
    monkeypatch.setenv("OPENCODE_SERVER_USERNAME", "opencode")
    auth = _serve_auth()
    req = httpx.Request("GET", "http://127.0.0.1:4097/api/info")
    flow = list(auth.auth_flow(req))
    assert flow[0].headers.get("Authorization") == "Basic b3BlbmNvZGU6c2VrcmV0"


def test_serve_password_persisted_when_no_env(tmp_path):
    first = _serve_password()
    assert first
    assert (tmp_path / "serve_password").read_text(encoding="utf-8").strip() == first
    assert _serve_password() == first  # stable across calls / processes


def test_serve_password_cli_mcp_env(monkeypatch):
    monkeypatch.setenv("OPENCODE_CLI_MCP_SERVE_PASSWORD", "fleet")
    assert _serve_password() == "fleet"


def _mock_response(status_code=200, json_data=None, content_type="application/json"):
    mock = MagicMock(spec=httpx.Response)
    mock.status_code = status_code
    mock.is_success = 200 <= status_code < 300
    mock.headers = {"content-type": content_type}
    mock.json.return_value = {} if json_data is None else json_data
    mock.raise_for_status = MagicMock()
    if status_code >= 400:
        mock.raise_for_status.side_effect = httpx.HTTPStatusError("error", request=MagicMock(), response=mock)
    return mock


@pytest.fixture
def client():
    return OpencodeClient("http://127.0.0.1:4097")


@pytest.mark.asyncio
async def test_ping_success(client):
    with patch.object(client._http, "get", AsyncMock(return_value=_mock_response(200, {"version": "2.2.5"}))) as g:
        assert await client._ping() is True
    g.assert_called_once_with("/api/info", timeout=3.0)
    assert client.last_error == ""


@pytest.mark.asyncio
async def test_ping_rejects_web_ui_html(client):
    """v2 serve answers unknown paths with the web UI (200 text/html)."""
    html = _mock_response(200, None, content_type="text/html")
    with patch.object(client._http, "get", AsyncMock(return_value=html)):
        assert await client._ping() is False
    assert "not an opencode v2 API" in client.last_error


@pytest.mark.asyncio
async def test_ping_401_foreign_serve(client):
    with patch.object(client._http, "get", AsyncMock(return_value=_mock_response(401))):
        assert await client._ping() is False
    assert client.last_error.startswith("401")


@pytest.mark.asyncio
async def test_ensure_server_does_not_spawn_over_foreign_serve(client):
    async def ping():
        client.last_error = "401 from x"
        return False

    with patch.object(client, "_ping", AsyncMock(side_effect=ping)):
        with patch.object(client, "_start_server", AsyncMock(return_value=True)) as start:
            assert await client.ensure_server() is False
    start.assert_not_called()


@pytest.mark.asyncio
async def test_ping_failure(client):
    with patch.object(client._http, "get", AsyncMock(side_effect=Exception("refused"))):
        assert await client._ping() is False
    assert "no opencode serve reachable" in client.last_error


@pytest.mark.asyncio
async def test_get_health(client):
    with patch.object(client._http, "get", AsyncMock(return_value=_mock_response(200, {"version": "2.2.5"}))):
        result = await client.get_health()
    assert result == {"healthy": True, "version": "2.2.5"}


@pytest.mark.asyncio
async def test_get_health_error(client):
    with patch.object(client._http, "get", AsyncMock(return_value=_mock_response(500))):
        with pytest.raises(httpx.HTTPStatusError):
            await client.get_health()


@pytest.mark.asyncio
async def test_list_sessions_unwraps_and_follows_cursor(client):
    full_page = [{"id": f"s{i}"} for i in range(200)]
    p1 = _mock_response(200, {"data": full_page, "cursor": {"next": "c2"}})
    p2 = _mock_response(200, {"data": [{"id": "last"}], "cursor": {"next": "c3"}})
    with patch.object(client._http, "get", AsyncMock(side_effect=[p1, p2])) as g:
        result = await client.list_sessions()
    assert len(result) == 201 and result[-1] == {"id": "last"}
    assert g.call_args_list[1].kwargs["params"]["cursor"] == "c2"


@pytest.mark.asyncio
async def test_list_sessions_empty(client):
    with patch.object(client._http, "get", AsyncMock(return_value=_mock_response(200, {"data": [], "cursor": {}}))):
        assert await client.list_sessions() == []


@pytest.mark.asyncio
async def test_get_session(client):
    resp = _mock_response(200, {"data": {"id": "abc", "title": "test"}})
    with patch.object(client._http, "get", AsyncMock(return_value=resp)) as mock_get:
        result = await client.get_session("abc")
    assert result == {"id": "abc", "title": "test"}
    mock_get.assert_called_once_with("/api/session/abc")


def test_merge_config_documents():
    docs = [
        {"type": "document", "path": "global", "info": {"model": "a", "mcp": {"x": {"type": "local"}}}},
        {"type": "document", "path": "project", "info": {"model": "b", "mcp": {"y": {"type": "remote"}}}},
    ]
    merged = merge_config_documents(docs)
    assert merged["model"] == "b"
    assert set(merged["mcp"]) == {"x", "y"}


def test_merge_config_flattens_v2_mcp_servers():
    docs = [
        {
            "info": {
                "mcp": {
                    "servers": {
                        "fileops": {"type": "remote", "url": "http://x/mcp", "disabled": False},
                        "old": {"type": "local", "command": ["x"], "disabled": True},
                    }
                }
            }
        },
        {"type": "directory", "info": {}},
    ]
    mcp = merge_config_documents(docs)["mcp"]
    assert set(mcp) == {"fileops", "old"}
    assert mcp["fileops"]["enabled"] is True
    assert mcp["old"]["enabled"] is False


@pytest.mark.asyncio
async def test_get_config(client):
    resp = _mock_response(200, [{"type": "document", "info": {"provider": {"openai": {}}}}])
    with patch.object(client._http, "get", AsyncMock(return_value=resp)):
        assert await client.get_config() == {"provider": {"openai": {}}}


@pytest.mark.asyncio
async def test_list_providers(client):
    resp = _mock_response(200, {"location": {}, "data": [{"id": "openai"}]})
    with patch.object(client._http, "get", AsyncMock(return_value=resp)):
        assert await client.list_providers() == [{"id": "openai"}]


@pytest.mark.asyncio
async def test_get_project(client):
    loc = {"directory": "D:\\Dev\\repos", "project": {"id": "p1", "canonical": "D:\\Dev\\repos"}}
    with patch.object(client._http, "get", AsyncMock(return_value=_mock_response(200, loc))) as g:
        result = await client.get_project()
    g.assert_called_once_with("/api/location")
    assert result["id"] == "p1" and result["worktree"] == "D:\\Dev\\repos"


@pytest.mark.asyncio
async def test_send_message(client):
    resp = _mock_response(200, {"data": {"id": "msg_1", "type": "user"}})
    with patch.object(client._http, "post", AsyncMock(return_value=resp)) as mock_post:
        result = await client.send_message("abc", "hello")
    assert result == {"id": "msg_1", "type": "user"}
    mock_post.assert_called_once_with("/api/session/abc/prompt", json={"text": "hello"})


@pytest.mark.asyncio
async def test_get_messages_normalized_oldest_first(client):
    newest_first = [
        {"id": "m2", "type": "assistant", "time": {"created": 2}, "content": [{"type": "text", "text": "Done."}]},
        {"id": "m1", "type": "user", "time": {"created": 1}, "text": "hi"},
    ]
    resp = _mock_response(200, {"data": newest_first, "cursor": {}})
    with patch.object(client._http, "get", AsyncMock(return_value=resp)) as mock_get:
        result = await client.get_messages("abc", limit=10)
    mock_get.assert_called_once_with("/api/session/abc/message", params={"limit": 10, "order": "desc"})
    assert [m["id"] for m in result] == ["m1", "m2"]
    assert result[0]["role"] == "user" and result[0]["parts"] == [{"type": "text", "text": "hi"}]
    assert result[1]["info"]["role"] == "assistant"


def test_normalized_messages_work_with_session_helpers():
    from opencode_cli_mcp.tools.sessions import _msg_role, _msg_text, _msg_ts

    msg = normalize_message(
        {
            "type": "assistant",
            "time": {"created": 1785630300000},
            "content": [{"type": "reasoning", "text": "thinking..."}, {"type": "text", "text": "Done."}],
        }
    )
    assert _msg_role(msg) == "assistant"
    assert _msg_text(msg) == "Done."
    assert "2026" in _msg_ts(msg)


@pytest.mark.asyncio
async def test_get_session_diff(client):
    diff = [{"file": "a.py", "patch": "", "additions": 1, "deletions": 0, "status": "added"}]
    with patch.object(client._http, "get", AsyncMock(return_value=_mock_response(200, {"data": diff}))):
        assert await client.get_session_diff("abc") == diff


@pytest.mark.asyncio
async def test_get_mcp_status_keyed_by_name(client):
    data = {
        "location": {},
        "data": [
            {"name": "fileops", "status": {"status": "connected"}},
            {"name": "broken", "status": {"status": "failed", "error": "boom"}, "title": "Broken"},
        ],
    }
    with patch.object(client._http, "get", AsyncMock(return_value=_mock_response(200, data))):
        result = await client.get_mcp_status()
    assert result["fileops"] == {"status": "connected"}
    assert result["broken"] == {"status": "failed", "error": "boom", "title": "Broken"}


@pytest.mark.asyncio
async def test_get_server_status(client):
    health = _mock_response(200, {"version": "2.2.5"})
    sessions = _mock_response(200, {"data": [{"id": "s1"}, {"id": "s2"}], "cursor": {}})
    config = _mock_response(200, [{"info": {"default_agent": "build"}}])
    with patch.object(client._http, "get", AsyncMock(side_effect=[health, sessions, config])):
        result = await client.get_server_status()
    assert result["health"]["status"] == "ok"
    assert result["sessions"] == 2
    assert result["config"]["default_agent"] == "build"


@pytest.mark.asyncio
async def test_get_server_status_partial_failure(client):
    health = _mock_response(200, {"version": "2.2.5"})
    with patch.object(client._http, "get", AsyncMock(side_effect=[health, Exception("fail"), Exception("fail")])):
        result = await client.get_server_status()
    assert result["health"]["status"] == "ok"
    assert result["sessions"] == -1
    assert result["config"] == {}


@pytest.mark.asyncio
async def test_base_url_trailing_slash():
    c = OpencodeClient("http://127.0.0.1:4097/")
    assert c.base_url == "http://127.0.0.1:4097"


@pytest.mark.asyncio
async def test_ensure_server_when_running(client):
    with patch.object(client, "_ping", AsyncMock(return_value=True)):
        assert await client.ensure_server() is True


@pytest.mark.asyncio
async def test_ensure_server_starts_when_down(client):
    with patch.object(client, "_ping", AsyncMock(side_effect=[False, False])):
        with patch.object(client, "_start_server", AsyncMock(return_value=True)) as start:
            assert await client.ensure_server() is True
    start.assert_called_once()


@pytest.mark.asyncio
async def test_ensure_server_fails(client):
    with patch.object(client, "_ping", AsyncMock(return_value=False)):
        with patch.object(client, "_start_server", AsyncMock(return_value=False)):
            assert await client.ensure_server() is False


@pytest.mark.asyncio
async def test_start_server_passes_password_env(client, tmp_path):
    proc = MagicMock()
    proc.poll.return_value = None
    with patch.object(client_mod.subprocess, "Popen", return_value=proc) as popen:
        with patch.object(client, "_ping", AsyncMock(return_value=True)):
            assert await client._start_server() is True
    env = popen.call_args.kwargs["env"]
    assert env["OPENCODE_SERVER_PASSWORD"] == _serve_password()
    assert popen.call_args.args[0][1:] == ["serve", "--port", "4097"]


@pytest.mark.asyncio
async def test_close(client):
    client._process = MagicMock()
    await client.close()
    client._process.terminate.assert_called_once()


@pytest.mark.asyncio
async def test_update_session(client):
    resp = _mock_response(200, {})
    with patch.object(client._http, "patch", AsyncMock(return_value=resp)) as mock_patch:
        assert await client.update_session("abc", "new title") == {}
    mock_patch.assert_called_once_with("/api/session/abc", json={"title": "new title"})


@pytest.mark.asyncio
async def test_update_session_raises(client):
    with patch.object(client._http, "patch", AsyncMock(return_value=_mock_response(404))):
        with pytest.raises(httpx.HTTPStatusError):
            await client.update_session("missing", "title")


@pytest.mark.asyncio
async def test_delete_session_empty_body(client):
    resp = _mock_response(204)
    resp.json.side_effect = ValueError("no body")
    with patch.object(client._http, "delete", AsyncMock(return_value=resp)) as mock_del:
        assert await client.delete_session("abc") == {}
    mock_del.assert_called_once_with("/api/session/abc")


@pytest.mark.asyncio
async def test_delete_session_raises(client):
    with patch.object(client._http, "delete", AsyncMock(return_value=_mock_response(404))):
        with pytest.raises(httpx.HTTPStatusError):
            await client.delete_session("missing")


def test_msg_role_ts_legacy_shape():
    from opencode_cli_mcp.tools.sessions import _msg_role, _msg_text, _msg_ts

    msg = {"role": "user", "createdAt": 1785630300000, "content": [{"type": "text", "text": "hi"}]}
    assert _msg_role(msg) == "user"
    assert _msg_text(msg) == "hi"
    assert "2026" in _msg_ts(msg)
