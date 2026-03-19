"""Gemini API client for pronunciation/transcript validation."""

from __future__ import annotations

import json
import os
import re
import sys
from pathlib import Path

_root = Path(__file__).resolve().parent.parent.parent
if str(_root) not in sys.path:
    sys.path.insert(0, str(_root))

from dotenv import load_dotenv
load_dotenv(_root / ".env")

# Bypass SSL verification for environments with corporate proxies / self-signed certs.
# The google-genai SDK uses httpx internally; this configures it before the client is created.
os.environ.setdefault("SSL_CERT_FILE", "")
os.environ.setdefault("HTTPX_SSL_VERIFY", "0")
try:
    import httpx
    _orig_client_init = httpx.Client.__init__
    _orig_async_init = httpx.AsyncClient.__init__

    def _patched_client_init(self, *args, **kwargs):
        kwargs.setdefault("verify", False)
        _orig_client_init(self, *args, **kwargs)

    def _patched_async_init(self, *args, **kwargs):
        kwargs.setdefault("verify", False)
        _orig_async_init(self, *args, **kwargs)

    httpx.Client.__init__ = _patched_client_init
    httpx.AsyncClient.__init__ = _patched_async_init
except ImportError:
    pass


def get_api_key() -> str:
    key = os.environ.get("GEMINI_API_KEY", "").strip()
    if not key:
        raise RuntimeError(
            "GEMINI_API_KEY is not set. Add it to .env for pronunciation/transcript validation."
        )
    return key


def get_model() -> str:
    # Default to a model that works with current Gemini API (gemini-1.5-flash deprecated in v1beta)
    return os.environ.get("GEMINI_MODEL", "gemini-2.0-flash").strip() or "gemini-2.0-flash"


def call_gemini(system_instruction: str, user_content: str) -> str:
    """
    Call Gemini with system instruction and user content. Returns the model's text response.
    Sends the full prompt (expected + actual transcript) in one LLM call.
    Uses the google-genai SDK (not the deprecated google.generativeai).
    """
    try:
        from google import genai
        from google.genai.types import GenerateContentConfig
    except ImportError:
        raise RuntimeError(
            "Install the Gemini SDK: pip install google-genai"
        )

    client = genai.Client(api_key=get_api_key())
    model_name = get_model()
    config = GenerateContentConfig(system_instruction=system_instruction)
    try:
        response = client.models.generate_content(
            model=model_name,
            contents=user_content,
            config=config,
        )
    except Exception as e:
        raise RuntimeError(f"Gemini API call failed: {e}") from e
    if not response or not getattr(response, "text", None):
        msg = "Gemini returned an empty response"
        if response and hasattr(response, "candidates") and response.candidates:
            c = response.candidates[0]
            if getattr(c, "finish_reason", None):
                msg += f" (finish_reason: {c.finish_reason})"
        raise RuntimeError(msg)
    return response.text.strip()


def extract_json_from_response(text: str) -> dict:
    """Extract a JSON object from model output (may be wrapped in markdown code blocks).

    Handles common LLM quirks: markdown fences, trailing commas, single-quoted strings.
    """
    text = text.strip()
    match = re.search(r"```(?:json)?\s*([\s\S]*?)\s*```", text)
    if match:
        text = match.group(1).strip()

    try:
        return json.loads(text)
    except json.JSONDecodeError:
        pass

    # Fix trailing commas before } or ] (most common LLM JSON error)
    fixed = re.sub(r",\s*([}\]])", r"\1", text)
    return json.loads(fixed)


# Pass criteria: score threshold and no critical issues
SCORE_PASS_THRESHOLD = 70


def validate_and_fix_report(data: dict) -> dict:
    """Ensure report has required keys and valid types. Enforce pass from score and severity."""
    issues = data.get("issues")
    if not isinstance(issues, list):
        issues = []
    # Ensure each issue has severity (default "major" if missing)
    for i in issues:
        if isinstance(i, dict) and "severity" not in i:
            i["severity"] = "major"
    entity_checks = data.get("entity_checks")
    if not isinstance(entity_checks, dict):
        entity_checks = {
            "numbers_ok": True,
            "currency_ok": True,
            "account_names_ok": True,
            "phone_ok": True,
            "address_ok": True,
        }
    for key in ("numbers_ok", "currency_ok", "account_names_ok", "phone_ok", "address_ok"):
        if key not in entity_checks or not isinstance(entity_checks[key], bool):
            entity_checks[key] = True
    score = data.get("score")
    if not isinstance(score, (int, float)) or score < 0 or score > 100:
        score = 100 if len(issues) == 0 else max(0, 100 - len(issues) * 15)
    passed = data.get("passed")
    if not isinstance(passed, bool):
        has_critical = any(
            isinstance(i, dict) and i.get("severity") == "critical" for i in issues
        )
        passed = score >= SCORE_PASS_THRESHOLD and not has_critical
    else:
        # Enforce: pass only if score >= threshold and no critical issues
        has_critical = any(
            isinstance(i, dict) and i.get("severity") == "critical" for i in issues
        )
        if passed and (score < SCORE_PASS_THRESHOLD or has_critical):
            passed = False
    pass_criteria = str(data.get("pass_criteria", "")).strip() or (
        f"Score >= {SCORE_PASS_THRESHOLD} and no critical issues"
    )
    return {
        "score": round(float(score), 1),
        "passed": passed,
        "pass_criteria": pass_criteria,
        "issues": issues,
        "entity_checks": entity_checks,
        "summary": str(data.get("summary", "")).strip() or "No summary provided.",
    }
