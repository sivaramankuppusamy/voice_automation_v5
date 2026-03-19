"""
Pronunciation/transcript analyzer: compare actual transcript to expected (full or per-turn).
"""

from __future__ import annotations

import json
import re

from analysis.pronunciation_agent.prompts import (
    SYSTEM_INSTRUCTION,
    build_user_prompt,
    build_user_prompt_structured,
)
from analysis.pronunciation_agent.gemini_client import (
    call_gemini,
    extract_json_from_response,
    validate_and_fix_report,
)


def _strip_ssml(text: str) -> str:
    """Remove SSML tags but keep inner text, so we compare spoken content only."""
    # Remove self-closing tags: <break ... />, <break/>
    text = re.sub(r"<[^>]+/\s*>", " ", text)
    # Remove opening/closing tags but keep content: <prosody ...>content</prosody> -> content
    text = re.sub(r"<[^>]+>", " ", text)
    # Collapse whitespace
    return " ".join(text.split())


def _normalize_script_with_output_prefix(raw: str) -> str:
    """
    If expected transcript uses 'OUTPUT:' / 'INPUT:' lines (bot script format),
    keep only OUTPUT lines (what the bot says), strip the prefix, and strip SSML.
    """
    raw = raw.strip()
    lines = [ln.strip() for ln in raw.splitlines() if ln.strip()]
    out_parts = []
    for line in lines:
        if line.upper().startswith("OUTPUT:"):
            content = line[7:].strip()  # drop "OUTPUT:"
            content = _strip_ssml(content)
            if content:
                out_parts.append(content)
        # Skip INPUT lines (user); they are not part of expected bot speech
    if out_parts:
        return " ".join(out_parts)
    # No OUTPUT lines: treat whole thing as one block and just strip SSML
    return _strip_ssml(raw)


def _normalize_expected(expected: str | list[str]) -> str:
    """Convert expected to a single string for the prompt. Strips OUTPUT/INPUT prefix and SSML if present."""
    if isinstance(expected, list):
        combined = " ".join(str(s).strip() for s in expected if s)
        combined = _normalize_script_with_output_prefix(combined)
        return combined
    raw = str(expected).strip()
    return _normalize_script_with_output_prefix(raw)


def analyze_transcript(
    actual_transcript: str,
    expected: str | list[str],
    language: str = "en",
    user_interrupt_expected: bool = False,
    expected_structured: list[str] | None = None,
) -> dict:
    """
    Compare actual STT transcript to expected bot response.

    Args:
        actual_transcript: Full transcript from STT (what was heard).
        expected: Either the full expected transcript (str) or list of per-turn expected phrases.
        language: Language code for context (e.g. "en", "es").
        user_interrupt_expected: If True, the test has the user speak after a timeout; the bot may
            be cut off mid-script. Tell the model not to flag expected content after interrupt as missing.
        expected_structured: Optional list of "OUTPUT: ..." / "INPUT: ..." lines from the Mock API.
            When provided, EXPECTED is shown in OUTPUT/INPUT format so the model can distinguish
            bot output vs user input, identify the welcome message (all OUTPUT before first INPUT),
            and use INPUT lines to find where the user spoke in the actual Deepgram transcript.
            ACTUAL is always sent as the full Deepgram transcript (single continuous block).

    Returns:
        Report dict with keys: score (0-100), passed (bool), pass_criteria (str), issues (list),
        entity_checks (dict), summary (str). Each issue may have severity: critical | major | minor.
    """
    expected_text = _normalize_expected(expected)
    if not expected_text:
        return {
            "score": 100,
            "passed": True,
            "pass_criteria": "Score >= 70 and no critical issues",
            "expected_type": "empty",
            "issues": [],
            "entity_checks": {
                "numbers_ok": True,
                "currency_ok": True,
                "account_names_ok": True,
                "phone_ok": True,
                "address_ok": True,
            },
            "summary": "No expected transcript provided; nothing to validate.",
        }
    actual = (actual_transcript or "").strip()
    if not actual:
        return {
            "score": 0,
            "passed": False,
            "pass_criteria": "Score >= 70 and no critical issues",
            "expected_type": "full_transcript" if isinstance(expected, str) else "per_turn_phrases",
            "issues": [
                {
                    "type": "missing_word",
                    "severity": "critical",
                    "expected": expected_text[:200] + ("..." if len(expected_text) > 200 else ""),
                    "actual": "",
                    "detail": "Actual transcript is empty.",
                }
            ],
            "entity_checks": {
                "numbers_ok": False,
                "currency_ok": False,
                "account_names_ok": False,
                "phone_ok": False,
                "address_ok": False,
            },
            "summary": "Actual transcript is empty; cannot validate.",
        }

    # Use structured expected (OUTPUT/INPUT from Mock API) when available.
    # ACTUAL is always the full Deepgram transcript (single block, mixing bot + user speech).
    use_structured = bool(expected_structured and len(expected_structured) > 0)
    if use_structured:
        user_prompt = build_user_prompt_structured(
            expected_lines=expected_structured,
            actual_transcript=actual,
            language=language,
            user_interrupt_expected=user_interrupt_expected,
        )
    else:
        user_prompt = build_user_prompt(
            expected_text, actual, language=language, user_interrupt_expected=user_interrupt_expected
        )

    raw_response = call_gemini(SYSTEM_INSTRUCTION, user_prompt)
    try:
        data = extract_json_from_response(raw_response)
    except json.JSONDecodeError as e:
        return {
            "score": 0,
            "passed": False,
            "pass_criteria": "Score >= 70 and no critical issues",
            "expected_type": "full_transcript" if isinstance(expected, str) else "per_turn_phrases",
            "issues": [{"type": "wrong_word", "severity": "critical", "expected": "", "actual": "", "detail": f"Failed to parse model output: {e}"}],
            "entity_checks": {
                "numbers_ok": False,
                "currency_ok": False,
                "account_names_ok": False,
                "phone_ok": False,
                "address_ok": False,
            },
            "summary": "Analysis failed: could not parse model response as JSON.",
        }
    report = validate_and_fix_report(data)
    if use_structured:
        report["expected_type"] = "structured_output_input"
    else:
        report["expected_type"] = "full_transcript" if isinstance(expected, str) else "per_turn_phrases"
    return report
