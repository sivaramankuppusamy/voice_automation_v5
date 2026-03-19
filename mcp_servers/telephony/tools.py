"""Telephony (Twilio) tool implementations - callable by runner or MCP."""

from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path

_root = Path(__file__).resolve().parent.parent.parent
if str(_root) not in sys.path:
    sys.path.insert(0, str(_root))

from dotenv import load_dotenv
load_dotenv(_root / ".env")

from twilio.rest import Client
from mcp_servers.telephony.store import get_recording_url
import requests


def _get_client() -> Client:
    sid = os.environ.get("TWILIO_ACCOUNT_SID")
    token = os.environ.get("TWILIO_AUTH_TOKEN")
    if not sid or not token:
        raise RuntimeError("TWILIO_ACCOUNT_SID and TWILIO_AUTH_TOKEN must be set")
    return Client(sid, token)


def _get_from_number() -> str:
    n = os.environ.get("TWILIO_PHONE_NUMBER")
    if not n:
        raise RuntimeError("TWILIO_PHONE_NUMBER must be set")
    return n


def _get_base_url() -> str:
    url = os.environ.get("BASE_URL", "").rstrip("/")
    if not url:
        raise RuntimeError("BASE_URL must be set (e.g. ngrok URL)")
    return url


def place_call(
    to_number: str,
    test_id: str = "sample",
    record: bool = True,
    stream: bool = False,
    case_index: int | None = None,
) -> dict:
    """
    Start an outbound call from our Twilio number to the bot.
    TwiML is fetched from BASE_URL/voice?test_id=<test_id>. If stream=True (Phase 2), adds &mode=stream.
    When case_index is set (suite file), adds &case_index=N so the webhook loads the Nth test case.
    Returns dict with call_sid and status.
    """
    client = _get_client()
    from_number = _get_from_number()
    base_url = _get_base_url()
    twiml_url = f"{base_url}/voice?test_id={test_id}"
    if stream:
        twiml_url += "&mode=stream"
    if case_index is not None:
        twiml_url += f"&case_index={case_index}"
    recording_callback = f"{base_url}/recording_callback" if record else None

    call = client.calls.create(
        to=to_number,
        from_=from_number,
        url=twiml_url,
        record=record,  # Twilio REST API expects True/False
        recording_status_callback=recording_callback if record else None,
        recording_status_callback_event=["completed"] if record else None,
    )
    return {
        "call_sid": call.sid,
        "status": call.status,
        "to": to_number,
        "twiml_url": twiml_url,
    }


def hang_up_call(call_sid: str) -> dict:
    """Force-terminate a call by setting its status to 'completed'."""
    client = _get_client()
    call = client.calls(call_sid).update(status="completed")
    return {"call_sid": call_sid, "status": call.status}


def get_call_status(call_sid: str) -> dict:
    """Return current status of the call."""
    client = _get_client()
    call = client.calls(call_sid).fetch()
    return {
        "call_sid": call_sid,
        "status": call.status,
        "duration": getattr(call, "duration", None),
    }


def get_call_recording(call_sid: str) -> dict:
    """
    Return recording URL for the call.
    Uses our store (filled by Twilio recording_status_callback); if missing, fetches from Twilio.
    """
    url = get_recording_url(call_sid)
    if url:
        return {"call_sid": call_sid, "recording_url": url, "source": "callback"}

    client = _get_client()
    recordings = client.recordings.list(call_sid=call_sid)
    if not recordings:
        return {"call_sid": call_sid, "recording_url": None, "message": "No recording yet"}
    rec = recordings[0]
    base = f"https://api.twilio.com/2010-04-01/Accounts/{client.account_sid}/Recordings/{rec.sid}"
    return {
        "call_sid": call_sid,
        "recording_url": f"{base}.mp3",
        "recording_sid": rec.sid,
        "source": "api",
    }


def get_recording_file(call_sid: str) -> str | None:
    """
    Download the call recording to a temp file and return its path.
    Uses Twilio auth for api.twilio.com URLs. Returns None if no recording.
    """
    out = get_call_recording(call_sid)
    url = out.get("recording_url")
    if not url:
        return None
    sid = os.environ.get("TWILIO_ACCOUNT_SID")
    token = os.environ.get("TWILIO_AUTH_TOKEN")
    auth = (sid, token) if sid and token else None
    resp = requests.get(url, auth=auth, timeout=60)
    resp.raise_for_status()
    suffix = ".mp3" if "mp3" in url else ".wav"
    fd, path = tempfile.mkstemp(suffix=suffix)
    try:
        with open(fd, "wb") as f:
            f.write(resp.content)
        return path
    except Exception:
        import os as os_mod
        os_mod.unlink(path)
        raise


def _call_from(call) -> str:
    """Get the 'from' number from a Twilio Call instance. SDK uses _from (not from_) in recent versions."""
    return getattr(call, "_from", None) or getattr(call, "from_", None) or ""


def find_inbound_call(outbound_call_sid: str, search_window_seconds: int = 30) -> dict | None:
    """
    Given an outbound API call SID, find the corresponding inbound call leg
    on the bot's side.  Both calls share the same from/to numbers and start
    within seconds of each other but have opposite directions.
    Returns None if no matching inbound call is found.
    """
    from datetime import timedelta

    client = _get_client()
    outbound = client.calls(outbound_call_sid).fetch()
    outbound_from = _call_from(outbound)

    start = outbound.start_time or outbound.date_created
    if start is None:
        return None

    candidates = client.calls.list(
        to=outbound.to,
        from_=outbound_from,
        start_time_after=start - timedelta(seconds=search_window_seconds),
        start_time_before=start + timedelta(seconds=search_window_seconds),
    )

    for c in candidates:
        if c.sid != outbound_call_sid and c.direction == "inbound":
            return {
                "call_sid": c.sid,
                "direction": c.direction,
                "from": _call_from(c),
                "to": c.to,
                "status": c.status,
                "start_time": str(c.start_time),
            }
    return None


def get_child_calls(parent_call_sid: str) -> list[dict]:
    """List child calls (e.g. created by <Dial>) for a given parent call SID."""
    client = _get_client()
    children = client.calls.list(parent_call_sid=parent_call_sid)
    return [
        {
            "call_sid": c.sid,
            "direction": c.direction,
            "from": _call_from(c),
            "to": c.to,
            "status": c.status,
            "duration": c.duration,
            "start_time": str(c.start_time),
        }
        for c in children
    ]


def get_twiml_url(test_id: str = "sample") -> str:
    """Return the public URL for TwiML webhook (voice)."""
    base = _get_base_url()
    return f"{base}/voice?test_id={test_id}"
