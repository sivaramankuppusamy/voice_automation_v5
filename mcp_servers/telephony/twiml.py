"""Build TwiML for multi-turn voice test: Say (user line) or Play (DTMF) + Pause per turn."""

from __future__ import annotations

import sys
from pathlib import Path

_root = Path(__file__).resolve().parent.parent.parent
if str(_root) not in sys.path:
    sys.path.insert(0, str(_root))

from shared.test_case_schema import TestCase
from mcp_servers.telephony.dtmf import dtmf_digits_from_user_says

# Twilio <Play digits="...">: w = 0.5s pause, W = 1s pause. Use for spacing between DTMF digits.
def _twilio_digits_string(digits: str, pause_ms: int) -> str:
    """Build string for <Play digits="...">: digits with w/W between them for proper DTMF."""
    if not digits:
        return ""
    # pause_ms: 500 -> one 'w', 1000 -> one 'W', 250 -> one 'w' (min), 1500 -> 'Ww'
    parts = []
    for i, c in enumerate(digits):
        if i > 0:
            if pause_ms >= 1000:
                parts.append("W" * (pause_ms // 1000))
            if pause_ms % 1000 >= 500 or (pause_ms < 1000 and pause_ms >= 250):
                parts.append("w")
        parts.append(c)
    return "".join(parts)

# Digit-to-words for TTS so numbers are spoken in the right language (Phase 1 <Say>)
_DIGIT_WORDS: dict[str, list[str]] = {
    "en": ["zero", "one", "two", "three", "four", "five", "six", "seven", "eight", "nine"],
    "es": ["cero", "uno", "dos", "tres", "cuatro", "cinco", "seis", "siete", "ocho", "nueve"],
}


def _digits_to_words(text: str, lang: str, slow: bool = True) -> str:
    """Convert digits to words; slow=True uses periods between digit-words so TTS pauses longer (e.g. 'uno. Seis. Cero.')."""
    if not text or not text.strip():
        return text
    key = lang.split("-")[0].lower() if lang else "en"
    words = _DIGIT_WORDS.get(key, _DIGIT_WORDS["en"])
    result = []
    for token in text.split():
        if token.isdigit():
            digit_words = [words[int(d)] for d in token]
            # Period + space = longer pause between digits for Twilio <Say>
            result.append(". ".join(digit_words) + "." if slow else " ".join(digit_words))
        else:
            result.append(token)
    return " ".join(result)


def build_twiml(test_case: TestCase, base_url: str = "") -> str:
    """
    Build TwiML for the test case.
    For each turn: if input_type is "dtmf", use <Play digits="..."> (native DTMF so the bot
    receives proper keypresses). Otherwise <Say> user_says. Then Pause, then Hangup at end.
    """
    parts = ['<?xml version="1.0" encoding="UTF-8"?><Response>']
    for turn in test_case.turns:
        input_type = getattr(turn, "input_type", "tts")
        if input_type == "dtmf":
            digits = dtmf_digits_from_user_says(turn.user_says)
            pause_ms = turn.get_dtmf_pause_ms()
            digits_attr = _twilio_digits_string(digits, pause_ms)
            if digits_attr:
                parts.append(f'<Play digits="{_escape(digits_attr)}"></Play>')
        else:
            # TTS
            lang = test_case.get_language_for_turn(turn)
            say_text = _digits_to_words(turn.user_says or "", lang, slow=True)
            if not (say_text and say_text.strip()):
                say_text = " "  # Twilio needs non-empty Say content
            escaped = _escape(say_text)
            lang_attr = f' language="{_escape(lang)}"' if lang and lang != "en" else ""
            parts.append(f'<Say voice="alice"{lang_attr}>{escaped}</Say>')
        parts.append(f'<Pause length="{int(turn.get_timeout_seconds())}"/>')
    parts.append("<Hangup/>")
    parts.append("</Response>")
    return "".join(parts)


def build_twiml_stream(base_url: str, test_id: str, case_index: int | None = None) -> str:
    """
    Phase 2: TwiML that connects the call to our Media Stream WebSocket.
    Twilio will stream audio to wss://base_url/stream and we can send audio back.
    Keep the stream URL to test_id only (no case_index in URL) so it matches single-test format and
    avoids tunnel/routing issues. case_index is passed via <Parameter> and appears in the "start" event customParameters.
    """
    base_url = base_url.rstrip("/").replace("http://", "ws://").replace("https://", "wss://")
    stream_url = f"{base_url}/stream?test_id={_escape(test_id)}"
    params = f'<Parameter name="test_id" value="{_escape(test_id)}"/>'
    if case_index is not None:
        params += f'<Parameter name="case_index" value="{case_index}"/>'
    return (
        '<?xml version="1.0" encoding="UTF-8"?><Response>'
        f'<Connect><Stream url="{stream_url}">'
        f"{params}"
        "</Stream></Connect></Response>"
    )


def _escape(s: str) -> str:
    """Escape for XML text content."""
    return (
        s.replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
        .replace('"', "&quot;")
        .replace("'", "&apos;")
    )
