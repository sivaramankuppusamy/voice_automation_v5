"""MCP server: QA - compare_transcript_to_script, assert_phrases_present."""

from __future__ import annotations

import sys
import json
from pathlib import Path

_root = Path(__file__).resolve().parent.parent.parent
if str(_root) not in sys.path:
    sys.path.insert(0, str(_root))

from mcp.server.fastmcp import FastMCP
from mcp_servers.qa import tools as qa_tools

mcp = FastMCP(
    "voice-bot-qa",
    instructions="QA tools for voice bot: compare a transcript to expected bot phrases (in order) or assert that required phrases are present.",
)


@mcp.tool()
def compare_transcript_to_script(transcript: str, expected_phrases: list[str]) -> str:
    """
    Compare full transcript to a list of expected bot phrases in order.
    Each phrase is checked as substring (case-insensitive). Returns pass/fail per phrase and overall.
    """
    result = qa_tools.compare_transcript_to_script(transcript=transcript, expected_phrases=expected_phrases)
    return json.dumps(result, indent=2)


@mcp.tool()
def assert_phrases_present(transcript: str, required_phrases: list[str]) -> str:
    """Check which required phrases appear in the transcript. Returns present/missing lists and all_found."""
    result = qa_tools.assert_phrases_present(transcript=transcript, required_phrases=required_phrases)
    return json.dumps(result, indent=2)


if __name__ == "__main__":
    mcp.run(transport="stdio")
