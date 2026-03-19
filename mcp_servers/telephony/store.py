"""In-memory store for call recording URLs (filled by Twilio webhook callback)."""

from __future__ import annotations

_recording_by_call_sid: dict[str, str] = {}


def set_recording_url(call_sid: str, recording_url: str) -> None:
    _recording_by_call_sid[call_sid] = recording_url


def get_recording_url(call_sid: str) -> str | None:
    return _recording_by_call_sid.get(call_sid)


def clear_recording(call_sid: str) -> None:
    _recording_by_call_sid.pop(call_sid, None)
