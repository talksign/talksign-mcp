"""Talksign MCP server.

Gives AI assistants (Claude, ChatGPT, Cursor, VS Code, agent frameworks) tools for the Talksign API:
text to sign language video (Echo 2.0), sign language gloss, Morph (animate a person with a signing
video), a live sign language interpreter in video meetings, avatars, jobs and balance.

Run: ``TALKSIGN_API_KEY=sk-live-... talksign-mcp`` (stdio). Paid tools say their price in their description;
the free ones are marked read-only.
"""

from __future__ import annotations

import argparse
import logging
import os
from collections.abc import Callable
from pathlib import Path
from typing import Any, Literal

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import ToolAnnotations
from talksign import AsyncTalksign, TalksignError

from ._version import __version__

INSTRUCTIONS = """Talksign turns text into sign language video with a photorealistic signing avatar.
- To show signing for some text: call text_to_sign (fast, a playlist of short clips) or render_sign_video
  (one MP4 file to download or share). Both cost a few cents; tell the user before large requests.
- To make a person in a photo sign: call morph_video with a short signing video and the photo. It needs the
  user's explicit confirmation that they have the rights and consent of every person shown.
- To bring a live sign language interpreter into a Google Meet / Zoom / Teams call: send_interpreter_to_meeting.
- Long work returns a job id: poll get_job until status is succeeded, failed or canceled.
- list_avatars, get_balance, get_job and get_meeting are free."""

LANGUAGES = "Sign language code, e.g. 'asl' (American), 'bsl' (British). Default: 'asl'."
AVATAR = "Avatar id from list_avatars, e.g. 'arthur'. Default: the account's default avatar."
READ_ONLY = ToolAnnotations(readOnlyHint=True, openWorldHint=True)
PAID = ToolAnnotations(readOnlyHint=False, destructiveHint=False, idempotentHint=False, openWorldHint=True)
MAX_TEXT = 5000

ClientFactory = Callable[[], AsyncTalksign]


def _client_factory() -> AsyncTalksign:
    if not os.environ.get("TALKSIGN_API_KEY"):
        raise ToolError(
            "No Talksign API key. Create one at https://developer.talksign.co and set TALKSIGN_API_KEY "
            "in this MCP server's configuration."
        )
    return make_client()


def make_client(**kwargs: Any) -> AsyncTalksign:
    """Async SDK client that identifies itself as talksign-mcp. Key/URL default to TALKSIGN_API_KEY/_BASE_URL."""
    headers = {"X-Talksign-Client": f"talksign-mcp/{__version__}", **kwargs.pop("default_headers", {})}
    return AsyncTalksign(default_headers=headers, **kwargs)


def _fail(e: TalksignError) -> ToolError:
    msg = str(e)
    code = getattr(e, "code", None)
    rid = getattr(e, "request_id", None)
    if rid and rid not in msg:
        msg += f" (request_id={rid})"
    return ToolError(f"Talksign API error{f' ({code})' if code else ''}: {msg}")


def _text(text: str) -> str:
    t = (text or "").strip()
    if not t:
        raise ToolError("text is empty.")
    if len(t) > MAX_TEXT:
        raise ToolError(f"text is {len(t)} characters; the limit per call is {MAX_TEXT}. Split it.")
    return t


def _file(path: str, what: str) -> Path:
    p = Path(path).expanduser()
    if not p.is_file():
        raise ToolError(f"{what} file not found: {path}. Give a path to a local file on this computer.")
    return p


def _cost(usage: dict[str, Any] | None) -> dict[str, Any]:
    u = usage or {}
    return {k: u[k] for k in ("costUsd", "walletRemainingUsd") if u.get(k) is not None}


def _job(job: dict[str, Any]) -> dict[str, Any]:
    out = {k: job.get(k) for k in ("id", "type", "status", "created_at", "finished_at")}
    if job.get("result"):
        out["result"] = {k: v for k, v in job["result"].items() if v is not None}
    if job.get("error"):
        out["error"] = job["error"]
    if job.get("usage"):
        out["usage"] = job["usage"]
    return out


def build_server(client_factory: ClientFactory = _client_factory) -> MCPServer:
    """The MCP server with every Talksign tool. ``client_factory`` is swappable for tests."""
    mcp = MCPServer(
        name="talksign",
        title="Talksign",
        description="Sign language video for AI assistants: text to sign (Echo 2.0), Morph, live meeting interpreter.",
        instructions=INSTRUCTIONS,
        website_url="https://talksign.co",
        version=__version__,
    )
    holder: dict[str, AsyncTalksign] = {}

    def client() -> AsyncTalksign:
        if "c" not in holder:
            holder["c"] = client_factory()
        return holder["c"]

    @mcp.tool(
        title="Text to sign language (clips)",
        annotations=PAID,
        description="Translate text into sign language as a playlist of short signed video clips (Echo 2.0), "
        "fast enough for live use. Costs the Speech-to-Sign rate (a few cents per sentence). Returns the "
        "gloss (sign order) and clip URLs to play back to back; URLs expire (see expires_at).",
    )
    async def text_to_sign(text: str, language: str = "asl", avatar: str | None = None) -> dict[str, Any]:
        try:
            res = await client().speech_to_sign.realtime(_text(text), language=language, avatar=avatar)
        except TalksignError as e:
            raise _fail(e) from e
        d = res.get("data", {})
        clips = [{"gloss": c.get("gloss"), "url": c.get("url")} for c in d.get("playlist", []) if c.get("url")]
        out = {
            "language": d.get("language"),
            "avatar": d.get("avatar"),
            "glosses": d.get("glosses", []),
            "clips": clips,
            "expires_at": d.get("expires_at"),
            "has_missing_signs": bool(d.get("has_missing")),
            **_cost(res.get("usage")),
        }
        if d.get("notice"):
            out["notice"] = d["notice"]
        return out

    @mcp.tool(
        title="Render a sign language video (MP4)",
        annotations=PAID,
        description="Render text as ONE downloadable MP4 of the avatar signing it. model: echo-2.0 (default; "
        "720p or 1080p) or echo-2.0-lite (720p only). Costs per second of rendered video: Echo 2.0 $0.044 at "
        "720p, $0.066 at 1080p; Echo 2.0 Lite $0.0083; minimum $0.01. Waits up to wait_seconds for the "
        "video; if it is not ready by then, returns a job id to pass to get_job.",
    )
    async def render_sign_video(
        text: str,
        language: str = "asl",
        avatar: str | None = None,
        model: Literal["echo-2.0", "echo-2.0-lite"] = "echo-2.0",
        resolution: Literal["720p", "1080p"] = "720p",
        wait_seconds: int = 90,
    ) -> dict[str, Any]:
        if model == "echo-2.0-lite" and resolution != "720p":
            raise ToolError("echo-2.0-lite makes 720p only. Use resolution 720p, or model echo-2.0 for 1080p.")
        try:
            job = await client().speech_to_sign.studio(
                _text(text), language=language, avatar=avatar, model=model, resolution=resolution, async_=True
            )
            job_id = job.get("id")
            if job_id and wait_seconds > 0:
                try:
                    job = await client().jobs.wait(job_id, poll_interval=2.0, timeout=float(min(wait_seconds, 300)))
                except TalksignError as e:
                    if getattr(e, "code", None) != "wait_timeout":
                        raise
        except TalksignError as e:
            raise _fail(e) from e
        return _job(dict(job))

    @mcp.tool(
        title="Text to sign gloss",
        annotations=PAID,
        description="Return only the sign language gloss (the signs in signing order, e.g. 'TOMORROW STORE I GO') "
        "for text, without video. Costs $0.0017 per second of the text's spoken length (fractions of a cent).",
    )
    async def text_to_gloss(text: str, language: str = "asl") -> dict[str, Any]:
        try:
            res = await client().speech_to_sign.gloss(_text(text), language=language)
        except TalksignError as e:
            raise _fail(e) from e
        d = res.get("data", {})
        return {
            "gloss": d.get("gloss"),
            "glosses": d.get("glosses", []),
            "language": d.get("language"),
            **_cost(res.get("usage")),
        }

    @mcp.tool(
        title="Morph: make a person sign",
        annotations=PAID,
        description="Animate the person in a photo (or a preset avatar) so they perform the signing in a short "
        "video. Inputs are LOCAL file paths. Costs $0.088/s of output at 720p or $0.132/s at 1080p, 10 s minimum. "
        "consent MUST be true and only when the user has explicitly confirmed they have the rights to the photo "
        "and video and the consent of every person in them; never assume it. Returns a job id; poll get_job. "
        "Output carries a machine-readable AI-generated label.",
    )
    async def morph_video(
        video_path: str,
        consent: bool,
        photo_path: str | None = None,
        avatar: Literal["arthur", "amara", "daniel", "elena"] | None = None,
        quality: Literal["720p", "1080p"] = "720p",
    ) -> dict[str, Any]:
        if consent is not True:
            raise ToolError(
                "consent is required: ask the user to confirm they have the rights to this photo and video and "
                "the consent of every person in them, then call again with consent=true."
            )
        if bool(photo_path) == bool(avatar):
            raise ToolError("Give exactly one of photo_path (a person's photo) or avatar (a preset avatar id).")
        video = _file(video_path, "Video")
        fields: dict[str, Any] = {"quality": quality, "consent": "true"}
        photo = None
        if photo_path:
            photo = _file(photo_path, "Photo")
        else:
            fields["avatar"] = avatar
        try:
            job = await client().jobs.create("morph", video=video, photo=photo, **fields)
        except TalksignError as e:
            raise _fail(e) from e
        return _job(dict(job))

    @mcp.tool(
        title="Get job status",
        annotations=READ_ONLY,
        description="Status and result of a job (sign video or Morph): queued, running, succeeded, failed or "
        "canceled. On success the result has video_url / download_url. Free.",
    )
    async def get_job(job_id: str) -> dict[str, Any]:
        try:
            return _job(dict(await client().jobs.get(job_id)))
        except TalksignError as e:
            raise _fail(e) from e

    @mcp.tool(
        title="Cancel a job",
        annotations=ToolAnnotations(readOnlyHint=False, destructiveHint=True, idempotentHint=True, openWorldHint=True),
        description="Cancel a queued or running job. A canceled job is not charged. Free.",
    )
    async def cancel_job(job_id: str) -> dict[str, Any]:
        try:
            return _job(dict(await client().jobs.cancel(job_id)))
        except TalksignError as e:
            raise _fail(e) from e

    @mcp.tool(
        title="Send a sign language interpreter to a meeting",
        annotations=PAID,
        description="Send the Talksign AI interpreter into a Google Meet, Zoom or Microsoft Teams "
        "call; once the host admits it, it signs what is said on its camera. Costs $0.0066 per "
        "second in the call. disclosure_accepted MUST be true only when the user confirms participants are "
        "told an AI interpreter is in the call. Returns a meeting id for get_meeting / stop_meeting.",
    )
    async def send_interpreter_to_meeting(
        meeting_url: str, disclosure_accepted: bool, avatar: str | None = None
    ) -> dict[str, Any]:
        if disclosure_accepted is not True:
            raise ToolError(
                "disclosure_accepted is required: confirm with the user that meeting participants will be told an "
                "AI interpreter is in the call, then call again with disclosure_accepted=true."
            )
        try:
            return dict(await client().meetings.create(meeting_url, disclosure_accepted=True, avatar=avatar))
        except TalksignError as e:
            raise _fail(e) from e

    @mcp.tool(
        title="Get meeting interpreter status",
        annotations=READ_ONLY,
        description="Status of a meeting interpreter: requested, joining, waiting_room, live, ended, failed. Free.",
    )
    async def get_meeting(meeting_id: str) -> dict[str, Any]:
        try:
            return dict(await client().meetings.get(meeting_id))
        except TalksignError as e:
            raise _fail(e) from e

    @mcp.tool(
        title="Remove the interpreter from a meeting",
        annotations=ToolAnnotations(readOnlyHint=False, destructiveHint=True, idempotentHint=True, openWorldHint=True),
        description="Make the interpreter leave the meeting now; billing stops. Free.",
    )
    async def stop_meeting(meeting_id: str) -> dict[str, Any]:
        try:
            return dict(await client().meetings.stop(meeting_id))
        except TalksignError as e:
            raise _fail(e) from e

    @mcp.tool(
        title="List avatars",
        annotations=READ_ONLY,
        description="Avatars this account can use (preset and custom), with their sign languages and status. Free.",
    )
    async def list_avatars(language: str | None = None) -> dict[str, Any]:
        try:
            d = (await client().avatars.list(language=language)).get("data", {})
        except TalksignError as e:
            raise _fail(e) from e

        def slim(a: dict[str, Any]) -> dict[str, Any]:
            return {k: a.get(k) for k in ("id", "name", "languages", "status") if a.get(k) is not None}

        return {
            "preset": [slim(a) for a in d.get("system_avatars", [])],
            "custom": [slim(a) for a in d.get("custom_avatars", [])],
        }

    @mcp.tool(
        title="Get balance",
        annotations=READ_ONLY,
        description="The account's prepaid API balance in USD (available and reserved). Free.",
    )
    async def get_balance() -> dict[str, Any]:
        try:
            b = await client().balance.retrieve()
        except TalksignError as e:
            raise _fail(e) from e
        return {k: b.get(k) for k in ("currency", "available_usd", "reserved_usd")}

    return mcp


def main() -> None:
    p = argparse.ArgumentParser(prog="talksign-mcp", description="Talksign MCP server (stdio by default).")
    p.add_argument("--transport", choices=["stdio", "streamable-http"], default="stdio")
    p.add_argument("--version", action="version", version=f"talksign-mcp {__version__}")
    a = p.parse_args()
    logging.getLogger("httpx").setLevel(logging.WARNING)  # no per-request lines on stderr
    build_server().run(transport=a.transport)


if __name__ == "__main__":
    main()
