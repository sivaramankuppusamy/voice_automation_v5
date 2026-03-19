"""Fetch expected bot transcript from the mock API.

The mock API simulates a conversation with the bot and returns the full
INPUT/OUTPUT sequence.  This module calls the API, strips SSML/XML tags
from the bot responses, and returns a clean transcript string suitable
for use as ``expected_full_transcript``.
"""

from __future__ import annotations

import re
from typing import Sequence

import urllib3
import requests

urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)


_SSML_BREAK_RE = re.compile(r"<break\b[^>]*/?>")
_XML_TAG_RE = re.compile(r"<[^>]+>")
_MULTI_SPACE_RE = re.compile(r"\s+")


def fetch_mock_transcript(
    mock_env: str,
    auth_token: str,
    actions: Sequence[str],
    *,
    timeout: float = 60,
) -> str:
    """Call the mock API and return a cleaned expected transcript.

    Parameters
    ----------
    mock_env:
        Environment slug (e.g. ``"delivery-release2-aicc-dev"``).
        Used to build the URL ``https://{mock_env}-bot.interface.ai/admin/mock``.
    auth_token:
        Bearer token for the ``Authorization`` header.
    actions:
        Ordered user inputs (``user_says`` from test-case turns).
    timeout:
        HTTP request timeout in seconds.

    Returns
    -------
    str
        Cleaned transcript with both bot OUTPUT and user INPUT text,
        all SSML tags removed.
    """
    url = f"https://{mock_env}-bot.interface.ai/admin/mock"
    headers = {
        "Content-Type": "application/json",
        "Authorization": f"Bearer {auth_token}",
    }
    payload = {
        "type": "twilio",
        "ignoreParseResults": True,
        "actions": list(actions),
    }

    resp = requests.post(url, json=payload, headers=headers, timeout=timeout, verify=False)
    resp.raise_for_status()

    data = resp.json()
    if data.get("status") != "success":
        raise ValueError(f"Mock API returned status: {data.get('status')}")

    return _parse_mock_body(data.get("body", []))


def _strip_ssml(text: str) -> str:
    """Remove SSML/XML tags, replacing ``<break …/>`` with a space."""
    text = _SSML_BREAK_RE.sub(" ", text)
    text = _XML_TAG_RE.sub("", text)
    return _MULTI_SPACE_RE.sub(" ", text).strip()


def _parse_mock_body_to_lines(body: list[str]) -> list[str]:
    """Turn the raw body lines into a list of OUTPUT/INPUT lines (structured format).

    Lines are either ``"OUTPUT: …"`` (bot) or ``"INPUT:  …"`` (user).
    OUTPUT lines that start with ``TRANSFER>`` or ``SMS>`` are filtered out
    because they are not spoken by the bot. Returns list of strings like
    ``"OUTPUT: <cleaned>"`` or ``"INPUT: <text>"`` for use in turn-based comparison.
    """
    lines_out: list[str] = []
    for line in body:
        line = line.strip()
        if line.startswith("OUTPUT:"):
            text = line[len("OUTPUT:"):].strip()
            if text.startswith("TRANSFER>") or text.startswith("SMS>"):
                continue
            cleaned = _strip_ssml(text)
            if cleaned:
                lines_out.append(f"OUTPUT: {cleaned}")
        elif line.startswith("INPUT:"):
            text = line[len("INPUT:"):].strip()
            if text:
                lines_out.append(f"INPUT: {text}")
    return lines_out


def _parse_mock_body(body: list[str]) -> str:
    """Turn the raw body lines into a single cleaned transcript string.

    Lines are either ``"OUTPUT: …"`` (bot) or ``"INPUT:  …"`` (user).
    OUTPUT lines that start with ``TRANSFER>`` or ``SMS>`` are filtered out
    because they are not spoken by the bot.
    """
    lines_out = _parse_mock_body_to_lines(body)
    parts: list[str] = []
    for ln in lines_out:
        if ln.startswith("OUTPUT:"):
            parts.append(ln[7:].strip())
        elif ln.startswith("INPUT:"):
            parts.append(ln[6:].strip())
    return " ".join(parts)


def fetch_mock_body_lines(
    mock_env: str,
    auth_token: str,
    actions: Sequence[str],
    *,
    timeout: float = 60,
) -> list[str]:
    """Call the mock API and return structured OUTPUT/INPUT lines (no flattening).

    Same request as ``fetch_mock_transcript``; returns a list of strings like
    ``"OUTPUT: <text>"`` and ``"INPUT: <text>"`` with TRANSFER>/SMS> filtered out.
    Use this for turn-based comparison with the recording transcript.
    """
    url = f"https://{mock_env}-bot.interface.ai/admin/mock"
    headers = {
        "Content-Type": "application/json",
        "Authorization": f"Bearer {auth_token}",
    }
    payload = {
        "type": "twilio",
        "ignoreParseResults": True,
        "actions": list(actions),
    }
    resp = requests.post(url, json=payload, headers=headers, timeout=timeout, verify=False)
    resp.raise_for_status()
    data = resp.json()
    if data.get("status") != "success":
        raise ValueError(f"Mock API returned status: {data.get('status')}")
    return _parse_mock_body_to_lines(data.get("body", []))
