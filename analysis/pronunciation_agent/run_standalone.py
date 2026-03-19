"""
Standalone pronunciation/transcript validation.

Run without placing a call: load a saved transcript and test case, compare with Gemini, save report.

Usage:
  python -m analysis.pronunciation_agent.run_standalone <transcript_file> <test_case_json> [--output report.json]

Example:
  python -m analysis.pronunciation_agent.run_standalone results/transcript_sample.txt config/sample_test_case.json
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

_root = Path(__file__).resolve().parent.parent.parent
if str(_root) not in sys.path:
    sys.path.insert(0, str(_root))

from dotenv import load_dotenv
load_dotenv(_root / ".env")

from shared.test_case_schema import TestCase
from analysis.pronunciation_agent.analyzer import analyze_transcript


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Compare a saved transcript to expected (from test case) using Gemini.",
    )
    parser.add_argument("transcript_file", type=Path, help="Path to transcript text file (e.g. results/transcript_sample.txt)")
    parser.add_argument("test_case", type=Path, help="Path to test case JSON (e.g. config/sample_test_case.json)")
    parser.add_argument("--output", "-o", type=Path, default=None, help="Output JSON report path (default: pronunciation_report_<test_id>.json in same dir as transcript)")
    parser.add_argument("--language", "-l", type=str, default=None, help="Override language (default: from test case)")
    args = parser.parse_args()

    if not args.transcript_file.exists():
        print(f"Error: Transcript file not found: {args.transcript_file}", file=sys.stderr)
        sys.exit(1)
    if not args.test_case.exists():
        print(f"Error: Test case not found: {args.test_case}", file=sys.stderr)
        sys.exit(1)

    transcript = args.transcript_file.read_text(encoding="utf-8").strip()
    test_case = TestCase.load_file(args.test_case)
    expected = test_case.get_expected_transcript_for_validation()
    language = args.language or test_case.language or "en"

    print("Running pronunciation/transcript validation (Gemini)...")
    result = analyze_transcript(
        actual_transcript=transcript,
        expected=expected,
        language=language,
    )

    out_path = args.output
    if out_path is None:
        out_path = args.transcript_file.parent / "pronunciation_report.json"
    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump(result, f, indent=2)
    print(f"Report saved to: {out_path}")

    print("\n--- Pronunciation / Transcript Validation ---")
    print(f"Score: {result.get('score', 'N/A')}/100  |  Pass criteria: {result.get('pass_criteria', 'Score >= 70, no critical issues')}")
    print(f"Overall: {'PASS' if result.get('passed') else 'FAIL'}")
    print(result.get("summary", ""))
    ec = result.get("entity_checks", {})
    if ec:
        print("  Entity checks:", ", ".join(f"{k}={ec[k]}" for k in sorted(ec)))
    for issue in result.get("issues", [])[:20]:
        sev = issue.get("severity", "")
        print(f"  - [{issue.get('type', '?')}] {sev and f'({sev}) ' or ''}{issue.get('detail', issue)}")
    if len(result.get("issues", [])) > 20:
        print(f"  ... and {len(result['issues']) - 20} more (see JSON).")
    print("---------------------------------------------")

    sys.exit(0 if result.get("passed") else 1)


if __name__ == "__main__":
    main()
