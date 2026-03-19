"""
Run all test cases (config/ and config/from_transcripts/).

Discovers every test-case JSON, runs each via runner.run_test in sequence.
Starts the webhook once for the whole run (unless --no-webhook).

Usage:
  python -m runner.run_all_tests [--phase2] [--pronunciation-check]
  python -m runner.run_all_tests config/call_transfer2.json   # run only that file (all cases in it)
  python -m runner.run_all_tests --no-webhook --phase2   # webhook already running
  python -m runner.run_all_tests --tags sanity             # run only tests tagged "sanity"
  python -m runner.run_all_tests --tags sanity,regression  # union: tests matching either tag
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime
from pathlib import Path

_root = Path(__file__).resolve().parent.parent
if str(_root) not in sys.path:
    sys.path.insert(0, str(_root))

from dotenv import load_dotenv
load_dotenv(_root / ".env")

# Reuse webhook helpers from run_test
from runner.run_test import run_webhook_in_background, wait_for_webhook_ready

# Directories to scan for test case JSON files (same as webhook lookup order)
CONFIG_DIRS = [_root / "config", _root / "config" / "from_transcripts"]
RESULTS_DIR = _root / "results"
SUITE_REPORT_PATH = RESULTS_DIR / "suite_report.html"


def is_test_case_file(path: Path) -> bool:
    """Return True if path looks like a test case JSON (single: name+turns, or suite: test_cases array)."""
    if path.suffix.lower() != ".json":
        return False
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
        if isinstance(data.get("test_cases"), list):
            return len(data["test_cases"]) > 0 and all(
                isinstance(c.get("turns"), list) and c.get("name") for c in data["test_cases"]
            )
        return isinstance(data.get("turns"), list) and data.get("name")
    except Exception:
        return False


def discover_test_cases_from_path(path: Path) -> list[tuple[Path, str, int | None]]:
    """Return list of (path, test_id, case_index) for a single file. Single-test: one item with case_index None. Suite: one per case."""
    path = path.resolve()
    if not path.is_file() or path.suffix.lower() != ".json":
        return []
    if not is_test_case_file(path):
        return []
    stem = path.stem
    with open(path, encoding="utf-8") as f:
        data = json.load(f)
    if isinstance(data.get("test_cases"), list):
        return [(path, f"{stem}_{i}", i) for i in range(len(data["test_cases"]))]
    return [(path, stem, None)]


def discover_test_cases(only_path: Path | None = None) -> list[tuple[Path, str, int | None]]:
    """Return list of (path, test_id, case_index). If only_path is set, run only that file's cases; else scan CONFIG_DIRS."""
    if only_path is not None:
        return discover_test_cases_from_path(only_path)
    seen_stems: set[str] = set()
    out: list[tuple[Path, str, int | None]] = []
    for dir_path in CONFIG_DIRS:
        if not dir_path.exists():
            continue
        for path in sorted(dir_path.glob("*.json")):
            if not path.is_file():
                continue
            stem = path.stem
            if stem in seen_stems:
                continue
            if not is_test_case_file(path):
                continue
            seen_stems.add(stem)
            with open(path, encoding="utf-8") as f:
                data = json.load(f)
            if isinstance(data.get("test_cases"), list):
                for i in range(len(data["test_cases"])):
                    out.append((path, f"{stem}_{i}", i))
            else:
                out.append((path, stem, None))
    return out


def _load_tags(path: Path, case_index: int | None) -> list[str]:
    """Load the tags list from a test case JSON file."""
    with open(path, encoding="utf-8") as f:
        data = json.load(f)
    if isinstance(data.get("test_cases"), list) and case_index is not None:
        data = data["test_cases"][case_index]
    raw = data.get("tags", [])
    if not isinstance(raw, list):
        return []
    return [t.strip().lower() for t in raw if isinstance(t, str) and t.strip()]


def _parse_tags_arg(raw: list[str] | None) -> set[str]:
    """Parse --tags values (supports comma-separated and repeated) into a normalized set."""
    if not raw:
        return set()
    out: set[str] = set()
    for item in raw:
        for part in item.split(","):
            tag = part.strip().lower()
            if tag:
                out.add(tag)
    return out


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Run all test cases in config/ and config/from_transcripts/. Pass a JSON path to run only that file (all cases in it).",
    )
    parser.add_argument(
        "test_file",
        nargs="?",
        default=None,
        help="Optional: path to a single test-case JSON (e.g. config/call_transfer2.json). If set, run only that file's cases.",
    )
    parser.add_argument("--no-webhook", action="store_true", help="Do not start webhook (run it separately)")
    parser.add_argument("--webhook-port", type=int, default=5000, help="Port for webhook (default 5000)")
    parser.add_argument("--phase2", action="store_true", help="Use Phase 2 (stream + VAD)")
    parser.add_argument("--pronunciation-check", action="store_true", help="Run pronunciation validation (Gemini) per test")
    parser.add_argument("--timeout", type=int, default=None, help="Max seconds per call (default: auto)")
    parser.add_argument("--parallel", action="store_true", help="Run test cases in parallel (uses one shared webhook)")
    parser.add_argument("--jobs", "-j", type=int, default=3, help="Max parallel jobs when --parallel (default: 3)")
    parser.add_argument(
        "--tags",
        action="append",
        default=None,
        help="Run only tests matching these tags (comma-separated or repeated). E.g. --tags sanity or --tags sanity,regression",
    )
    args = parser.parse_args()

    only_path = None
    if args.test_file is not None:
        only_path = Path(args.test_file)
        if not only_path.is_absolute():
            only_path = (_root / only_path).resolve()
        if not only_path.exists():
            print(f"Error: Test file not found: {only_path}", file=sys.stderr)
            return 1
        if not only_path.is_file():
            print(f"Error: Not a file: {only_path}", file=sys.stderr)
            return 1

    requested_tags = _parse_tags_arg(args.tags)

    items = discover_test_cases(only_path=only_path)
    if not items:
        if only_path is not None:
            print(f"No test cases found in {only_path}. Check that it has 'name' and 'turns' or a 'test_cases' array.", file=sys.stderr)
        else:
            print("No test cases found in config/ or config/from_transcripts/.", file=sys.stderr)
        return 1

    if requested_tags:
        items = [
            (p, tid, ci) for p, tid, ci in items
            if not (tags := _load_tags(p, ci)) or requested_tags & set(tags)
        ]
        if not items:
            print(f"No test cases match tags: {', '.join(sorted(requested_tags))}", file=sys.stderr)
            return 1

    if requested_tags:
        print(f"Tag filter: {', '.join(sorted(requested_tags))}")
    print(f"Found {len(items)} test case(s):")
    for path, test_id, case_index in items:
        tags = _load_tags(path, case_index)
        suffix = f" (case {case_index})" if case_index is not None else ""
        tag_str = f" [{', '.join(tags)}]" if tags else ""
        print(f"  - {path.relative_to(_root)} -> {test_id}{suffix}{tag_str}")
    print()

    if not args.no_webhook:
        print("Starting webhook server once for all tests...")
        run_webhook_in_background(port=args.webhook_port)
        time.sleep(4)
        if not wait_for_webhook_ready(args.webhook_port):
            print("Error: Webhook did not respond in time.", file=sys.stderr)
            return 1
        print("Webhook ready. Ensure BASE_URL (ngrok) points here.\n")

    run_args = [
        sys.executable, "-m", "runner.run_test",
        "--no-webhook",
        "--webhook-port", str(args.webhook_port),
    ]
    if args.phase2:
        run_args.append("--phase2")
    if args.pronunciation_check:
        run_args.append("--pronunciation-check")
    if args.timeout is not None:
        run_args.extend(["--timeout", str(args.timeout)])

    def run_one(index_item: tuple[int, tuple[Path, str, int | None]]) -> tuple[int, str, int]:
        """Run a single test; returns (original_index, test_id, returncode)."""
        i, (path, test_id, case_index) = index_item
        cmd = run_args + [str(path), "--test-id", test_id]
        if case_index is not None:
            cmd.extend(["--case-index", str(case_index)])
        proc = subprocess.run(cmd, cwd=str(_root))
        return (i, test_id, proc.returncode)

    results: list[tuple[str, int]] = []
    if args.parallel:
        jobs = max(1, min(args.jobs, len(items)))
        print(f"Running {len(items)} test(s) in parallel (max {jobs} jobs)...\n")
        indexed = list(enumerate(items))
        completed: list[tuple[int, str, int]] = []
        with ThreadPoolExecutor(max_workers=jobs) as executor:
            futures = {executor.submit(run_one, item): item for item in indexed}
            for fut in as_completed(futures):
                i, test_id, code = fut.result()
                completed.append((i, test_id, code))
                status = "PASS" if code == 0 else "FAIL"
                print(f"  [{test_id}] {status}")
        completed.sort(key=lambda x: x[0])
        results = [(test_id, code) for _, test_id, code in completed]
    else:
        for i, (path, test_id, case_index) in enumerate(items):
            print(f"\n[{i + 1}/{len(items)}] Running: {path.relative_to(_root)} (test_id={test_id})")
            print("-" * 60)
            cmd = run_args + [str(path), "--test-id", test_id]
            if case_index is not None:
                cmd.extend(["--case-index", str(case_index)])
            proc = subprocess.run(cmd, cwd=str(_root))
            results.append((test_id, proc.returncode))

    # Summary
    passed = sum(1 for _, code in results if code == 0)
    failed = len(results) - passed
    print("\n" + "=" * 60)
    print("SUMMARY")
    print("=" * 60)
    for test_id, code in results:
        status = "PASS" if code == 0 else "FAIL"
        print(f"  {test_id}: {status}")
    print(f"\nTotal: {passed} passed, {failed} failed, {len(results)} total")

    # Build a map of test_id -> tags from the discovered items for the report
    tags_by_test_id: dict[str, list[str]] = {}
    for path, test_id, case_index in items:
        tags_by_test_id[test_id] = _load_tags(path, case_index)

    # Collect report data from each test and write a single suite HTML report
    tests_data: list[dict] = []
    for test_id, code in results:
        report_data_file = RESULTS_DIR / f"report_data_{test_id}.json"
        if report_data_file.exists():
            try:
                with open(report_data_file, encoding="utf-8") as f:
                    data = json.load(f)
                data.setdefault("tags", tags_by_test_id.get(test_id, []))
                tests_data.append(data)
            except Exception:
                tests_data.append({
                    "test_id": test_id,
                    "test_name": test_id,
                    "passed": code == 0,
                    "phrase_results": [],
                    "tags": tags_by_test_id.get(test_id, []),
                    "error": "Could not load report data",
                })
        else:
            tests_data.append({
                "test_id": test_id,
                "test_name": test_id,
                "passed": code == 0,
                "phrase_results": [],
                "tags": tags_by_test_id.get(test_id, []),
                "error": "Test did not produce report data (e.g. crashed or failed before completion).",
            })
    suite_summary = {
        "total": len(results),
        "passed": passed,
        "failed": failed,
        "suite_passed": failed == 0,
        "timestamp": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "tags_filter": sorted(requested_tags) if requested_tags else [],
    }
    from runner.html_report import write_suite_report
    write_suite_report(tests_data, suite_summary, SUITE_REPORT_PATH)
    print(f"\nSuite HTML report: {SUITE_REPORT_PATH}")

    return 0 if failed == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
