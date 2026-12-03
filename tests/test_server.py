"""Talksign MCP server over the real MCP protocol (in-memory client), with the Talksign API mocked (respx).

No network, no API key, nothing billed.
"""

from __future__ import annotations

import json

import httpx
import respx
from mcp.client.client import Client

from talksign_mcp import build_server
from talksign_mcp.server import make_client

API = "https://api.test.invalid"


def make_server():
    return build_server(lambda: make_client(api_key="ts_test_key", base_url=API, max_retries=0))


def route(mock: respx.MockRouter, method: str, path: str):
    return mock.route(method=method, url__regex=rf"^{API}(/v1)?{path}(\?.*)?$")


def data(result):
    assert not result.is_error, result.content
    if result.structured_content is not None:
        sc = result.structured_content
        return sc.get("result", sc) if isinstance(sc, dict) and set(sc) == {"result"} else sc
    return json.loads(result.content[0].text)


def error_text(result) -> str:
    assert result.is_error
    return result.content[0].text


async def test_lists_every_tool_with_hints():
    async with Client(make_server()) as c:
        tools = {t.name: t for t in (await c.list_tools()).tools}
    assert set(tools) == {
        "text_to_sign",
        "render_sign_video",
        "text_to_gloss",
        "morph_video",
        "get_job",
        "cancel_job",
        "send_interpreter_to_meeting",
        "get_meeting",
        "stop_meeting",
        "list_avatars",
        "get_balance",
    }
    for free in ("get_job", "get_meeting", "list_avatars", "get_balance"):
        assert tools[free].annotations.read_only_hint is True
    for paid in ("text_to_sign", "render_sign_video", "morph_video", "send_interpreter_to_meeting"):
        assert tools[paid].annotations.read_only_hint is False
        assert "$" in tools[paid].description or "rate" in tools[paid].description
    assert set(tools["morph_video"].input_schema["required"]) >= {"video_path", "consent"}


@respx.mock
async def test_text_to_sign_returns_clips_and_cost():
    r = route(respx.mock, "POST", "/speech-to-sign/realtime").mock(
        return_value=httpx.Response(
            200,
            json={
                "success": True,
                "data": {
                    "language": "asl",
                    "avatar": "arthur",
                    "glosses": ["HELLO", "FRIEND"],
                    "playlist": [
                        {"gloss": "HELLO", "url": "https://cdn/x/hello.mp4"},
                        {"gloss": "FRIEND", "url": "https://cdn/x/friend.mp4"},
                    ],
                    "expires_at": "2026-12-05T00:00:00Z",
                    "has_missing": False,
                },
                "usage": {"costUsd": 0.002, "walletRemainingUsd": 9.5},
            },
        )
    )
    async with Client(make_server()) as c:
        out = data(await c.call_tool("text_to_sign", {"text": "Hello friend"}))
    assert out["glosses"] == ["HELLO", "FRIEND"]
    assert [x["url"] for x in out["clips"]] == ["https://cdn/x/hello.mp4", "https://cdn/x/friend.mp4"]
    assert out["costUsd"] == 0.002
    sent = r.calls.last.request
    assert sent.headers["authorization"] == "Bearer ts_test_key"
    assert sent.headers["x-talksign-client"].startswith("talksign-mcp/")
    assert json.loads(sent.content)["text"] == "Hello friend"


async def test_empty_and_too_long_text_rejected_without_api_call():
    async with Client(make_server()) as c:
        assert "empty" in error_text(await c.call_tool("text_to_sign", {"text": "   "}))
        assert "limit" in error_text(await c.call_tool("text_to_gloss", {"text": "a" * 5001}))


@respx.mock
async def test_render_sign_video_waits_for_job():
    route(respx.mock, "POST", "/speech-to-sign/studio").mock(
        return_value=httpx.Response(
            202, json={"id": "job_1", "object": "job", "type": "sign_video", "status": "queued"}
        )
    )
    route(respx.mock, "GET", "/jobs/job_1").mock(
        side_effect=[
            httpx.Response(200, json={"id": "job_1", "status": "running"}),
            httpx.Response(
                200,
                json={
                    "id": "job_1",
                    "type": "sign_video",
                    "status": "succeeded",
                    "result": {"video_url": "https://cdn/v.mp4", "download_url": None},
                },
            ),
        ]
    )
    async with Client(make_server()) as c:
        out = data(await c.call_tool("render_sign_video", {"text": "Thank you", "wait_seconds": 30}))
    assert out["status"] == "succeeded"
    assert out["result"] == {"video_url": "https://cdn/v.mp4"}


@respx.mock
async def test_render_sign_video_no_wait_returns_job_id():
    route(respx.mock, "POST", "/speech-to-sign/studio").mock(
        return_value=httpx.Response(202, json={"id": "job_2", "status": "queued"})
    )
    async with Client(make_server()) as c:
        out = data(await c.call_tool("render_sign_video", {"text": "Hi", "wait_seconds": 0}))
    assert out["id"] == "job_2" and out["status"] == "queued"


async def test_morph_refuses_without_consent_and_bad_inputs(tmp_path):
    v = tmp_path / "sign.mp4"
    v.write_bytes(b"x")
    async with Client(make_server()) as c:
        assert "consent is required" in error_text(
            await c.call_tool("morph_video", {"video_path": str(v), "consent": False, "avatar": "arthur"})
        )
        assert "exactly one" in error_text(await c.call_tool("morph_video", {"video_path": str(v), "consent": True}))
        assert "not found" in error_text(
            await c.call_tool(
                "morph_video", {"video_path": str(tmp_path / "nope.mp4"), "consent": True, "avatar": "arthur"}
            )
        )


@respx.mock
async def test_morph_uploads_files_with_consent(tmp_path):
    v = tmp_path / "sign.mp4"
    v.write_bytes(b"VIDEO")
    p = tmp_path / "me.jpg"
    p.write_bytes(b"PHOTO")
    r = route(respx.mock, "POST", "/jobs").mock(
        return_value=httpx.Response(202, json={"id": "job_m", "type": "morph", "status": "queued"})
    )
    async with Client(make_server()) as c:
        out = data(
            await c.call_tool(
                "morph_video", {"video_path": str(v), "photo_path": str(p), "consent": True, "quality": "720p"}
            )
        )
    assert out["id"] == "job_m"
    body = r.calls.last.request.content
    for part in (b'name="type"', b"morph", b'name="consent"', b"true", b"720p", b"VIDEO", b"PHOTO"):
        assert part in body


async def test_meeting_needs_disclosure():
    async with Client(make_server()) as c:
        msg = error_text(
            await c.call_tool(
                "send_interpreter_to_meeting",
                {"meeting_url": "https://meet.google.com/abc-defg-hij", "disclosure_accepted": False},
            )
        )
    assert "disclosure_accepted is required" in msg


@respx.mock
async def test_meeting_create_and_stop():
    r = route(respx.mock, "POST", "/meetings").mock(
        return_value=httpx.Response(
            201, json={"id": "mtg_1", "object": "meeting", "status": "requested", "platform": "meet"}
        )
    )
    route(respx.mock, "POST", "/meetings/mtg_1/stop").mock(
        return_value=httpx.Response(200, json={"id": "mtg_1", "status": "ended"})
    )
    async with Client(make_server()) as c:
        out = data(
            await c.call_tool(
                "send_interpreter_to_meeting",
                {"meeting_url": "https://meet.google.com/abc-defg-hij", "disclosure_accepted": True},
            )
        )
        stopped = data(await c.call_tool("stop_meeting", {"meeting_id": "mtg_1"}))
    assert out["id"] == "mtg_1" and stopped["status"] == "ended"
    assert json.loads(r.calls.last.request.content)["disclosure_accepted"] is True


@respx.mock
async def test_free_tools():
    route(respx.mock, "GET", "/avatars").mock(
        return_value=httpx.Response(
            200,
            json={
                "success": True,
                "data": {
                    "system_avatars": [
                        {
                            "id": "arthur",
                            "name": "Arthur",
                            "languages": ["asl"],
                            "status": "ready",
                            "idle": {"url": "x"},
                        }
                    ],
                    "custom_avatars": [],
                },
            },
        )
    )
    route(respx.mock, "GET", "/balance").mock(
        return_value=httpx.Response(
            200, json={"object": "balance", "currency": "usd", "available_usd": 12.5, "reserved_usd": 0.5}
        )
    )
    async with Client(make_server()) as c:
        av = data(await c.call_tool("list_avatars", {}))
        bal = data(await c.call_tool("get_balance", {}))
    assert av == {"preset": [{"id": "arthur", "name": "Arthur", "languages": ["asl"], "status": "ready"}], "custom": []}
    assert bal == {"currency": "usd", "available_usd": 12.5, "reserved_usd": 0.5}


@respx.mock
async def test_api_errors_become_readable_tool_errors():
    route(respx.mock, "GET", "/jobs/missing").mock(
        return_value=httpx.Response(
            404,
            json={
                "error": {"code": "not_found", "message": "No such job.", "type": "invalid_request_error"},
                "request_id": "req_9",
            },
        )
    )
    route(respx.mock, "GET", "/balance").mock(
        return_value=httpx.Response(
            401,
            json={"error": {"code": "invalid_api_key", "message": "Invalid API key.", "type": "authentication_error"}},
        )
    )
    async with Client(make_server()) as c:
        msg = error_text(await c.call_tool("get_job", {"job_id": "missing"}))
        auth = error_text(await c.call_tool("get_balance", {}))
    assert "not_found" in msg and "req_9" in msg
    assert "invalid_api_key" in auth
    assert "ts_test_key" not in msg + auth  # the key is never echoed


async def test_missing_api_key_message(monkeypatch):
    monkeypatch.delenv("TALKSIGN_API_KEY", raising=False)
    async with Client(build_server()) as c:
        msg = error_text(await c.call_tool("get_balance", {}))
    assert "TALKSIGN_API_KEY" in msg and "developer.talksign.co" in msg
