# Talksign MCP server

<!-- mcp-name: io.github.talksign/talksign-mcp -->

[![PyPI](https://img.shields.io/pypi/v/talksign-mcp)](https://pypi.org/project/talksign-mcp/)

Give Claude, ChatGPT, Cursor, VS Code and any other [MCP](https://modelcontextprotocol.io) client
sign language superpowers: turn text into sign language video with a photorealistic signing avatar,
make a person in a photo sign, or bring a live AI sign language interpreter into a meeting.

Built on the [Talksign API](https://developer.talksign.co) and the
[Talksign Python SDK](https://github.com/talksign/talksign-python).

## Tools

| Tool | What it does | Price |
|---|---|---|
| `text_to_sign` | Text → playlist of short signed clips (Echo 2.0), fast enough for live use | $0.0083 per second of signing |
| `render_sign_video` | Text → one downloadable MP4 of the avatar signing | Echo 2.0 $0.044/s (720p), $0.066/s (1080p); Echo 2.0 Lite $0.0083/s (720p) |
| `text_to_gloss` | Text → sign language gloss (signs in signing order) | fractions of a cent |
| `morph_video` | Make the person in a photo (or a preset avatar) perform a signing video | $0.088/s (720p), $0.132/s (1080p), 10 s min |
| `send_interpreter_to_meeting` | AI interpreter joins Google Meet, Zoom or Teams and signs what is said | $0.0066 per second |
| `get_meeting`, `stop_meeting` | Meeting interpreter status / make it leave | free |
| `get_job`, `cancel_job` | Status and result of a render; cancel (not charged) | free |
| `list_avatars` | Avatars you can use | free |
| `get_balance` | Your prepaid API balance | free |

Free tools are marked read-only, so clients can run them without asking. Morph needs `consent=true`
(you confirm you have the rights to the photo and video and the consent of every person in them) and the
meeting interpreter needs `disclosure_accepted=true` (participants are told an AI interpreter is present).
Morph output carries a machine-readable "AI-generated" label.

## Get an API key

Create a key at **https://developer.talksign.co** and add API credit.

## Install

You need [uv](https://docs.astral.sh/uv/) (`uvx`) or Python 3.10+.

### Claude Desktop

Settings → Developer → Edit config, then add:

```json
{
  "mcpServers": {
    "talksign": {
      "command": "uvx",
      "args": ["talksign-mcp"],
      "env": { "TALKSIGN_API_KEY": "sk-live-..." }
    }
  }
}
```

### Claude Code

```bash
claude mcp add talksign --env TALKSIGN_API_KEY=sk-live-... -- uvx talksign-mcp
```

### Cursor

`~/.cursor/mcp.json` (or `.cursor/mcp.json` in a project): same block as Claude Desktop.

### VS Code

`.vscode/mcp.json`:

```json
{
  "servers": {
    "talksign": {
      "command": "uvx",
      "args": ["talksign-mcp"],
      "env": { "TALKSIGN_API_KEY": "sk-live-..." }
    }
  }
}
```

### Without uv

```bash
pip install talksign-mcp
TALKSIGN_API_KEY=sk-live-... talksign-mcp
```

## Try it

> "Show me how to sign 'Nice to meet you' in ASL."
>
> "Make an ASL video of this paragraph and give me the link."
>
> "Send a sign language interpreter to https://meet.google.com/abc-defg-hij. Everyone knows it's an AI."

## Configuration

| Variable | Default | |
|---|---|---|
| `TALKSIGN_API_KEY` | (required) | Your API key |
| `TALKSIGN_BASE_URL` | `https://api.talksign.co` | Override the API URL |

`talksign-mcp --transport streamable-http` serves over HTTP instead of stdio.

## Development

```bash
pip install -e ".[dev]"
pytest
```

Tests run the real MCP protocol against a mocked API: no key, no network, nothing billed.

## License

Apache-2.0
