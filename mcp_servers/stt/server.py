"""MCP server: STT (Deepgram or AssemblyAI) - transcribe_audio_url, transcribe_audio_file."""

from __future__ import annotations

import sys
import json
from pathlib import Path

_root = Path(__file__).resolve().parent.parent.parent
if str(_root) not in sys.path:
    sys.path.insert(0, str(_root))

from mcp.server.fastmcp import FastMCP
from mcp_servers.stt import tools as stt_tools

mcp = FastMCP(
    "voice-bot-stt",
    instructions="Speech-to-text via Deepgram or AssemblyAI (set STT_PROVIDER in .env). Transcribe from a public URL or from a local audio file (e.g. call recording).",
)


@mcp.tool()
def transcribe_audio_url(recording_url: str) -> str:
    """
    Send a recording URL to Deepgram and return the transcript.
    URL must be publicly reachable. For Twilio recordings (auth required), use transcribe_audio_file with a downloaded file.
    """
    result = stt_tools.transcribe_audio_url(recording_url)
    return json.dumps(result, indent=2)


@mcp.tool()
def transcribe_audio_file(file_path: str) -> str:
    """Send a local audio file to Deepgram and return the transcript (and optional word-level data)."""
    result = stt_tools.transcribe_audio_file(file_path)
    return json.dumps(result, indent=2)


if __name__ == "__main__":
    mcp.run(transport="stdio")
