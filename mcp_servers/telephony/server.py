"""MCP server: Telephony (Twilio) - place_call, get_call_status, get_call_recording, get_twiml_url."""

from __future__ import annotations

import sys
from pathlib import Path

_root = Path(__file__).resolve().parent.parent.parent
if str(_root) not in sys.path:
    sys.path.insert(0, str(_root))

from mcp.server.fastmcp import FastMCP
from mcp_servers.telephony import tools as telephony_tools

mcp = FastMCP(
    "voice-bot-telephony",
    instructions="Tools for placing and managing Twilio voice calls (outbound to a bot) and retrieving call recordings.",
)


@mcp.tool()
def place_call(to_number: str, test_id: str = "sample", record: bool = True) -> str:
    """
    Start an outbound call from our Twilio number to the given number (e.g. voice bot).
    TwiML is loaded from BASE_URL/voice?test_id=<test_id>. Use record=True to get a recording URL after the call.
    Returns JSON with call_sid, status, to, twiml_url.
    """
    result = telephony_tools.place_call(to_number=to_number, test_id=test_id, record=record)
    import json
    return json.dumps(result, indent=2)


@mcp.tool()
def get_call_status(call_sid: str) -> str:
    """Return current status of a call (queued, ringing, in-progress, completed, etc.)."""
    result = telephony_tools.get_call_status(call_sid=call_sid)
    import json
    return json.dumps(result, indent=2)


@mcp.tool()
def get_call_recording(call_sid: str) -> str:
    """
    Return recording URL for the call. Uses callback store if available; otherwise fetches from Twilio API.
    Note: Twilio URLs require auth; use transcribe_audio_file with a downloaded file if your STT cannot fetch with auth.
    """
    result = telephony_tools.get_call_recording(call_sid=call_sid)
    import json
    return json.dumps(result, indent=2)


@mcp.tool()
def get_twiml_url(test_id: str = "sample") -> str:
    """Return the public URL for the TwiML webhook (voice) for the given test_id."""
    return telephony_tools.get_twiml_url(test_id=test_id)


if __name__ == "__main__":
    mcp.run(transport="stdio")
