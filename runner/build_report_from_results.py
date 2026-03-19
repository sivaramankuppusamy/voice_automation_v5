"""
Generate HTML report(s) from previously saved result files (no new test run).

Reads result_<test_id>.json (and optionally pronunciation_report_<test_id>.json
and report_data_<test_id>.json) from the results directory and writes
report_<test_id>.html for each, plus report.html (single test or suite summary).

Usage:
  python -m runner.build_report_from_results
  python -m runner.build_report_from_results --results-dir results
  python -m runner.build_report_from_results --test-id check_balance
  python -m runner.build_report_from_results --suite   # always write suite report as report.html
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

_root = Path(__file__).resolve().parent.parent
if str(_root) not in sys.path:
    sys.path.insert(0, str(_root))


def _load_json(path: Path) -> dict | None:
    if not path.exists():
        return None
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return None


def _build_report_data_from_results(
    result: dict,
    pron: dict | None,
    results_dir: Path,
    test_id: str,
) -> dict:
    """Build full report_data dict from result JSON and optional pronunciation JSON."""
    data = {
        "test_id": test_id,
        "test_name": result.get("test_name", test_id),
        "description": result.get("description", ""),
        "bot_number": result.get("bot_number", ""),
        "mode": result.get("mode", ""),
        "stt_provider": result.get("stt_provider", ""),
        "call_sid": result.get("call_sid", ""),
        "recording_url": result.get("recording_url", ""),
        "recording_filename": f"recording_{test_id}.mp3" if (results_dir / f"recording_{test_id}.mp3").exists() else "",
        "transcript": result.get("transcript", ""),
        "transcript_filename": f"transcript_{test_id}.txt" if (results_dir / f"transcript_{test_id}.txt").exists() else "",
        "json_result_filename": f"result_{test_id}.json",
        "passed": result.get("passed", False),
        "phrase_results": result.get("phrase_results", []),
        "timestamp": result.get("timestamp", ""),
        "pronunciation_summary": "",
        "pronunciation_issues": [],
        "pronunciation_score": None,
        "pronunciation_passed": None,
        "pronunciation_pass_criteria": "",
        "pronunciation_entity_checks": {},
    }
    if pron:
        data["pronunciation_summary"] = pron.get("summary", "")
        data["pronunciation_issues"] = pron.get("issues", [])
        data["pronunciation_score"] = pron.get("score")
        data["pronunciation_passed"] = pron.get("passed")
        data["pronunciation_pass_criteria"] = pron.get("pass_criteria", "")
        data["pronunciation_entity_checks"] = pron.get("entity_checks", {})
    return data


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Generate HTML report(s) from existing result JSON in the results directory.",
    )
    parser.add_argument(
        "--results-dir",
        type=Path,
        default=_root / "results",
        help="Directory containing result_*.json and optional pronunciation_report_*.json (default: results/)",
    )
    parser.add_argument(
        "--test-id",
        type=str,
        default=None,
        help="Generate report only for this test_id (default: all result_*.json)",
    )
    parser.add_argument(
        "--suite",
        action="store_true",
        help="Always write a suite report to report.html when multiple tests are found",
    )
    args = parser.parse_args()

    results_dir = args.results_dir.resolve()
    if not results_dir.exists():
        print(f"Results directory does not exist: {results_dir}", file=sys.stderr)
        return 1

    # Prefer report_data_*.json when present (has all fields); else use result_*.json
    if args.test_id:
        test_ids = [args.test_id]
        result_path = results_dir / f"result_{args.test_id}.json"
        report_data_path = results_dir / f"report_data_{args.test_id}.json"
        if not result_path.exists() and not report_data_path.exists():
            print(f"No result or report_data found for test_id={args.test_id!r}", file=sys.stderr)
            return 1
    else:
        result_files = sorted(results_dir.glob("result_*.json"))
        test_ids = [f.stem.replace("result_", "", 1) for f in result_files]
        if not test_ids:
            print("No result_*.json files found in results directory.", file=sys.stderr)
            return 1

    tests_data: list[dict] = []
    for test_id in test_ids:
        report_data_path = results_dir / f"report_data_{test_id}.json"
        result_path = results_dir / f"result_{test_id}.json"
        pron_path = results_dir / f"pronunciation_report_{test_id}.json"

        report_data = _load_json(report_data_path)
        if report_data is not None:
            # Ensure filenames point to existing files for links
            if not report_data.get("recording_filename") and (results_dir / f"recording_{test_id}.mp3").exists():
                report_data["recording_filename"] = f"recording_{test_id}.mp3"
            if not report_data.get("transcript_filename") and (results_dir / f"transcript_{test_id}.txt").exists():
                report_data["transcript_filename"] = f"transcript_{test_id}.txt"
            if not report_data.get("json_result_filename"):
                report_data["json_result_filename"] = f"result_{test_id}.json"
            tests_data.append(report_data)
            continue

        result = _load_json(result_path)
        if result is None:
            if args.test_id:
                print(f"Could not load result file: {result_path}", file=sys.stderr)
                return 1
            continue
        pron = _load_json(pron_path)
        data = _build_report_data_from_results(result, pron, results_dir, test_id)
        tests_data.append(data)

    if not tests_data:
        print("No report data to write.", file=sys.stderr)
        return 1

    from runner.html_report import write_report, write_suite_report
    from datetime import datetime

    for data in tests_data:
        tid = data.get("test_id", "unknown")
        out = results_dir / f"report_{tid}.html"
        write_report(data, out)
        print(f"Wrote {out}")

    # report.html: single test -> that report; multiple -> suite (or single if only one and not --suite)
    if len(tests_data) == 1 and not args.suite:
        write_report(tests_data[0], results_dir / "report.html")
        print(f"Wrote {results_dir / 'report.html'} (single test)")
    else:
        passed = sum(1 for d in tests_data if d.get("passed", False))
        failed = len(tests_data) - passed
        suite_summary = {
            "total": len(tests_data),
            "passed": passed,
            "failed": failed,
            "suite_passed": failed == 0,
            "timestamp": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        }
        write_suite_report(tests_data, suite_summary, results_dir / "report.html")
        print(f"Wrote {results_dir / 'report.html'} (suite: {passed}/{len(tests_data)} passed)")

    return 0


if __name__ == "__main__":
    sys.exit(main())
