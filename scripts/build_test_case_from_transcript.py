"""
Build a test case JSON from a transcript file in OUTPUT/INPUT format.

Reads a file like results/test.txt (lines with "OUTPUT: ..." and "INPUT: ..."),
and writes config/from_transcripts/<name>_test_case.json with:
  - expected_full_transcript: full script (all lines)
  - turns: one turn per INPUT, with user_says and expected_bot_phrase from the next OUTPUT(s)

Usage:
  python -m scripts.build_test_case_from_transcript results/test.txt
  python -m scripts.build_test_case_from_transcript results/test.txt --name "Transaction history" --out-dir config/from_transcripts
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

_root = Path(__file__).resolve().parent.parent
if str(_root) not in sys.path:
    sys.path.insert(0, str(_root))


def _strip_quotes_and_comma(line: str) -> str:
    """Remove leading/trailing whitespace, optional quotes and trailing comma."""
    line = line.strip()
    if line.startswith('"') and line.endswith('",'):
        line = line[1:-2]
    elif line.startswith('"') and line.endswith('"'):
        line = line[1:-1]
    return line.strip()


def _strip_ssml(text: str) -> str:
    """Remove SSML tags, keep inner text."""
    text = re.sub(r"<[^>]+/\s*>", " ", text)
    text = re.sub(r"<[^>]+>", " ", text)
    return " ".join(text.split())


def _first_phrase(text: str, max_words: int = 12) -> str:
    """First sentence or first max_words for expected_bot_phrase."""
    text = _strip_ssml(text)
    text = text.strip()
    if not text:
        return ""
    # First sentence (up to . ! ?) or first max_words
    for sep in (". ", "! ", "? "):
        idx = text.find(sep)
        if idx != -1:
            phrase = text[: idx + 1].strip()
            if len(phrase.split()) <= max_words * 2:
                return phrase
    words = text.split()
    if len(words) <= max_words:
        return text
    return " ".join(words[:max_words]).strip()


def parse_transcript_lines(content: str) -> tuple[list[tuple[str, str]], str]:
    """
    Parse transcript text into (list of (type, content)), and full transcript string.
    type is "OUTPUT" or "INPUT".
    """
    full_lines: list[str] = []
    segments: list[tuple[str, str]] = []
    for raw in content.splitlines():
        line = _strip_quotes_and_comma(raw)
        if not line:
            continue
        if line.upper().startswith("OUTPUT:"):
            rest = line[7:].strip()
            full_lines.append(f"OUTPUT: {rest}")
            segments.append(("OUTPUT", rest))
        elif line.upper().startswith("INPUT:"):
            rest = line[6:].strip()
            full_lines.append(f"INPUT: {rest}")
            segments.append(("INPUT", rest))
    full_transcript = "\n".join(full_lines)
    return segments, full_transcript


def build_turns(segments: list[tuple[str, str]]) -> list[dict]:
    """Build list of turn dicts: one per INPUT, with user_says and expected_bot_phrase from next OUTPUT(s)."""
    turns: list[dict] = []
    i = 0
    while i < len(segments):
        typ, content = segments[i]
        if typ != "INPUT":
            i += 1
            continue
        user_says = content.strip()
        # Normalize digits-only for DTMF: "16023" -> "1 6 0 2 3"
        if user_says.isdigit() and len(user_says) >= 2:
            user_says_spaced = " ".join(user_says)
        else:
            user_says_spaced = user_says
        # Collect next OUTPUT(s) until next INPUT
        bot_parts: list[str] = []
        j = i + 1
        while j < len(segments) and segments[j][0] == "OUTPUT":
            bot_parts.append(segments[j][1])
            j += 1
        expected_bot_phrase = ""
        if bot_parts:
            first_output = bot_parts[0]
            expected_bot_phrase = _first_phrase(first_output)
        if not expected_bot_phrase and bot_parts:
            expected_bot_phrase = _strip_ssml(bot_parts[0])[:80]
        input_type = "dtmf" if user_says.replace(" ", "").isdigit() and len(user_says.replace(" ", "")) >= 2 else "tts"
        turn: dict = {
            "user_says": user_says_spaced,
            "expected_bot_phrase": expected_bot_phrase or "(bot response)",
            "trigger_type": "silence",
            "silence_ms": 6000,
            "pause_after_bot_seconds": 15,
        }
        if input_type == "dtmf":
            turn["input_type"] = "dtmf"
            turn["dtmf_pause_ms"] = 300
        turns.append(turn)
        i = j
    return turns


def build_test_case(
    transcript_path: Path,
    name: str | None = None,
    bot_phone_number: str = "+12133972254",
    language: str = "en",
) -> dict:
    """Build test case dict from transcript file."""
    content = transcript_path.read_text(encoding="utf-8")
    segments, full_transcript = parse_transcript_lines(content)
    turns = build_turns(segments)
    test_name = name or transcript_path.stem.replace("_", " ").replace("-", " ").title()
    return {
        "name": test_name,
        "bot_phone_number": bot_phone_number,
        "language": language,
        "expected_full_transcript": full_transcript,
        "turns": turns,
    }


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Build a test case JSON from a transcript file (OUTPUT/INPUT format).",
    )
    parser.add_argument(
        "transcript_file",
        type=Path,
        help="Path to transcript file (e.g. results/test.txt)",
    )
    parser.add_argument(
        "--name",
        type=str,
        default=None,
        help="Test case name (default: from filename)",
    )
    parser.add_argument(
        "--out-dir",
        type=Path,
        default=_root / "config" / "from_transcripts",
        help="Output directory for generated test case JSON (default: config/from_transcripts)",
    )
    parser.add_argument(
        "--bot-phone",
        type=str,
        default="+12133972254",
        help="Bot phone number (default: +12133972254)",
    )
    parser.add_argument(
        "--language",
        type=str,
        default="en",
        help="Language code (default: en)",
    )
    args = parser.parse_args()

    if not args.transcript_file.exists():
        print(f"Error: File not found: {args.transcript_file}", file=sys.stderr)
        sys.exit(1)

    test_case = build_test_case(
        args.transcript_file,
        name=args.name,
        bot_phone_number=args.bot_phone,
        language=args.language,
    )
    args.out_dir.mkdir(parents=True, exist_ok=True)
    out_name = args.transcript_file.stem + "_test_case.json"
    out_path = args.out_dir / out_name
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump(test_case, f, indent=2)
    print(f"Wrote: {out_path}")
    print(f"  Name: {test_case['name']}")
    print(f"  Turns: {len(test_case['turns'])}")
    sys.exit(0)


if __name__ == "__main__":
    main()
