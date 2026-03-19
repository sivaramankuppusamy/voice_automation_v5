"""
Run a single multi-turn voice bot test.

Flow:
  1. Start webhook server in background (so Twilio can reach /voice and /recording_callback).
  2. Load test case, place call to bot.
  3. Poll until call completes, then get recording (download to temp file).
  4. Transcribe with Deepgram, compare to expected phrases, print report.

Usage:
  - Set .env (TWILIO_*, DEEPGRAM_*, BASE_URL with your ngrok URL).
  - Run ngrok: ngrok http 5000
  - python -m runner.run_test [path_to_test_case_json]
  - Default test case: config/sample_test_case.json (test_id "sample" for TwiML).
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
from datetime import datetime
from pathlib import Path

# Project root
_root = Path(__file__).resolve().parent.parent
if str(_root) not in sys.path:
    sys.path.insert(0, str(_root))

from dotenv import load_dotenv
load_dotenv(_root / ".env")

from shared.test_case_schema import TestCase
from shared.mock_api import fetch_mock_body_lines
from mcp_servers.telephony import tools as telephony_tools
from mcp_servers.stt import tools as stt_tools
from mcp_servers.qa import tools as qa_tools


def run_webhook_in_background(port: int = 5000):
    """Start Flask webhook app in a daemon thread. Uses gevent+WebSocket when available (Phase 2)."""
    import threading
    import logging
    log = logging.getLogger("werkzeug")
    log.setLevel(logging.ERROR)

    def run():
        try:
            from mcp_servers.telephony import webhook_app
            webhook_app.app.run(host="0.0.0.0", port=port, use_reloader=False, threaded=True)
        except OSError as e:
            print(f"Webhook failed to start on port {port}: {e}", file=sys.stderr)
            if "10048" in str(e) or "Address already in use" in str(e) or "EADDRINUSE" in str(e):
                print("Port may be in use. Run with --no-webhook and start the webhook in another terminal.", file=sys.stderr)

    t = threading.Thread(target=run, daemon=True)
    t.start()
    return t


def wait_for_webhook_ready(port: int, timeout_seconds: float = 30.0) -> bool:
    """Poll localhost until /health returns 200 (server is up). Does not depend on test_id or config."""
    import urllib.request
    url = f"http://127.0.0.1:{port}/health"
    deadline = time.time() + timeout_seconds
    while time.time() < deadline:
        try:
            req = urllib.request.Request(url, method="GET")
            with urllib.request.urlopen(req, timeout=2) as r:
                code = getattr(r, "status", r.getcode())
                if code == 200:
                    return True
        except Exception:
            pass
        time.sleep(0.5)
    return False


def main():
    parser = argparse.ArgumentParser(description="Run a multi-turn voice bot QA test")
    parser.add_argument(
        "test_case",
        nargs="?",
        default=str(_root / "config" / "sample_test_case.json"),
        help="Path to test case JSON (default: config/sample_test_case.json)",
    )
    parser.add_argument("--no-webhook", action="store_true", help="Do not start webhook (you must run it separately)")
    parser.add_argument("--webhook-port", type=int, default=5000, help="Port for webhook server (default 5000)")
    parser.add_argument("--test-id", default="sample", help="test_id for reporting and result files (default: sample)")
    parser.add_argument("--case-index", type=int, default=None, help="When the JSON file is a suite (test_cases array), run only this 0-based case. Required by run_all_tests for suite files.")
    parser.add_argument("--phase2", action="store_true", help="Use Phase 2: stream + VAD + TTS (silence-based turns)")
    parser.add_argument(
        "--timeout",
        type=int,
        default=None,
        help="Max seconds to wait for call to complete (default: auto from test case, or 300)",
    )
    parser.add_argument(
        "--pronunciation-check",
        action="store_true",
        help="Run pronunciation/transcript validation (Gemini): compare transcript to expected, report missing/wrong words and entity issues. Requires GEMINI_API_KEY.",
    )
    args = parser.parse_args()

    test_case_path = Path(args.test_case)
    if not test_case_path.exists():
        print(f"Error: Test case not found: {test_case_path}", file=sys.stderr)
        sys.exit(1)

    test_case = TestCase.load_file(test_case_path, case_index=args.case_index)
    # test_id: used for result files and reporting. webhook_test_id: file stem, used so webhook loads the same JSON (and case_index picks the case in a suite).
    test_id = args.test_id
    if test_id == "sample":
        test_id = test_case_path.stem or "sample"
    webhook_test_id = test_case_path.stem  # webhook loads by file stem; case_index selects which case in a suite

    # Timeout: if not set, auto-calculate from sum of pauses + buffer so long tests don't time out
    if args.timeout is not None:
        timeout_seconds = args.timeout
    else:
        total_wait = sum(t.get_timeout_seconds() for t in test_case.turns)
        timeout_seconds = max(300, total_wait + 90)  # at least 5 min, or sum of per-turn waits + buffer

    results_dir = _root / "results"
    results_dir.mkdir(exist_ok=True)

    print(f"Test case: {test_case.name}")
    print(f"Bot number: {test_case.bot_phone_number}")
    print(f"Turns: {len(test_case.turns)}")
    print(f"Mode: {'Phase 2 (stream + VAD)' if args.phase2 else 'Phase 1 (TwiML + Pause)'}")
    print(f"Call timeout: {timeout_seconds}s")

    # Fetch expected transcript from mock API when MOCK_API_ENV is configured
    mock_env = os.environ.get("MOCK_API_ENV", "").strip()
    mock_token = os.environ.get("MOCK_API_AUTH_TOKEN", "").strip()
    expected_body_lines: list[str] | None = None  # structured OUTPUT/INPUT lines for pronunciation check
    if mock_env and mock_token:
        actions = [t.user_says for t in test_case.turns]
        print(f"\nFetching expected transcript from mock API (env: {mock_env})...")
        print(f"  Actions: {actions}")
        try:
            expected_body_lines = fetch_mock_body_lines(
                mock_env=mock_env,
                auth_token=mock_token,
                actions=actions,
            )
            # Flat transcript for backward compatibility and get_expected_transcript_for_validation
            mock_transcript = " ".join(
                (ln[7:].strip() if ln.startswith("OUTPUT:") else ln[6:].strip())
                for ln in expected_body_lines
            )
            test_case.expected_full_transcript = mock_transcript
            print(f"  Fetched transcript ({len(mock_transcript)} chars, {len(expected_body_lines)} OUTPUT/INPUT lines):")
            preview = mock_transcript[:300]
            print(f"  {preview}{'...' if len(mock_transcript) > 300 else ''}")
            mock_save_path = results_dir / f"mock_expected_{test_id}.txt"
            mock_save_path.write_text(mock_transcript, encoding="utf-8")
            print(f"  Full mock transcript saved to: {mock_save_path}")
        except Exception as e:
            print(f"Warning: Mock API fetch failed: {e}", file=sys.stderr)
            print("  Falling back to hardcoded expected_full_transcript (if any).", file=sys.stderr)
            expected_body_lines = None

    if not args.no_webhook:
        print("Starting webhook server in background...")
        run_webhook_in_background(port=args.webhook_port)
        # Give the server time to bind before polling (imports + Flask startup)
        time.sleep(4)
        print("Waiting for webhook to be ready...")
        if not wait_for_webhook_ready(args.webhook_port):
            print(
                "Error: Webhook did not respond in time. Check that port {} is free.\n"
                "Option: run webhook separately in another terminal:\n"
                "  python -m mcp_servers.telephony.webhook_app\n"
                "Then run this with: python -m runner.run_test --no-webhook".format(args.webhook_port),
                file=sys.stderr,
            )
            sys.exit(1)
        print(f"Webhook ready on port {args.webhook_port}. Ensure BASE_URL (ngrok) points here.")
    else:
        print("Skipping webhook (--no-webhook). Ensure webhook is running and BASE_URL is set.")

    # Place call
    print("\nPlacing call...")
    try:
        call_result = telephony_tools.place_call(
            to_number=test_case.bot_phone_number,
            test_id=webhook_test_id,
            record=True,
            stream=args.phase2,
            case_index=args.case_index,
        )
    except Exception as e:
        print(f"Failed to place call: {e}", file=sys.stderr)
        sys.exit(1)

    call_sid = call_result["call_sid"]
    print(f"Call SID: {call_sid}")
    twiml_url = call_result.get("twiml_url", "")
    if twiml_url and not args.phase2:
        print(f"TwiML URL (open in browser to verify Phase 1): {twiml_url}")

    # Wait for call to complete
    # force_hangup: N seconds after the *estimated* time when the last user input is triggered
    # (so we include timeout_seconds + silence wait + playback buffer per turn, then + force_hangup_seconds).
    # If any turn has hangup_after_playback_seconds, the webhook performs hangup after that turn's playback; skip runner hangup.
    hangup_at: float | None = None
    any_per_turn_hangup = any(
        getattr(t, "hangup_after_playback_seconds", None) is not None for t in test_case.turns
    )
    if test_case.force_hangup_seconds is not None and not any_per_turn_hangup:
        total_turn_wait = 0.0
        for t in test_case.turns:
            total_turn_wait += t.get_timeout_seconds()
            if getattr(t, "trigger_type", "timeout") == "silence":
                total_turn_wait += t.get_silence_ms() / 1000.0
            total_turn_wait += 5.0  # buffer for TTS/DTMF playback per turn
        hangup_at = total_turn_wait + test_case.force_hangup_seconds
        print(f"Force-hangup enabled: will terminate call ~{hangup_at:.0f}s after start "
              f"(estimated last input at ~{total_turn_wait:.0f}s + {test_case.force_hangup_seconds}s)")

    print("Waiting for call to complete...")
    start = time.time()
    force_hungup = False
    while time.time() - start < timeout_seconds:
        elapsed = time.time() - start
        if hangup_at is not None and elapsed >= hangup_at and not force_hungup:
            print(f"  Force-hanging up call (transfer detected, waited {elapsed:.0f}s)")
            try:
                telephony_tools.hang_up_call(call_sid)
            except Exception as e:
                print(f"  Warning: force hangup failed: {e}", file=sys.stderr)
            force_hungup = True
            time.sleep(2)
            continue

        status_result = telephony_tools.get_call_status(call_sid)
        status = status_result.get("status", "")
        print(f"  Status: {status}")
        if status == "completed":
            break
        if status in ("failed", "busy", "no-answer", "canceled"):
            print(f"Call ended with status: {status}", file=sys.stderr)
            sys.exit(1)
        time.sleep(3)
    else:
        print(
            f"Timeout waiting for call to complete (waited {timeout_seconds}s). "
            "Use --timeout N for longer runs.",
            file=sys.stderr,
        )
        sys.exit(1)

    # Give Twilio a moment to finalize recording
    time.sleep(5)

    # Transfer verification: child calls of our outbound leg (or of inbound if we received the call)
    transfer_result: dict | None = None
    if test_case.expected_transfer_to:
        print("\n--- Transfer Verification ---")
        print(f"Expected transfer to: {test_case.expected_transfer_to}")
        try:
            # When we place the call to the bot, our call_sid is the parent; <Dial> (transfer) creates children under it.
            # When the bot places the call to us, find_inbound_call finds that leg and we get children from it.
            children = telephony_tools.get_child_calls(call_sid)
            inbound_sid = None
            if not children:
                inbound = telephony_tools.find_inbound_call(call_sid)
                if inbound:
                    inbound_sid = inbound["call_sid"]
                    print(f"  Inbound leg (bot side): {inbound_sid}")
                    children = telephony_tools.get_child_calls(inbound_sid)
            if inbound_sid is None:
                print(f"  Inbound call SID (bot side): not found (using outbound as parent)")
            print(f"  Child calls (transfer legs): {len(children)}")
            transfer_result = {
                "expected_transfer_to": test_case.expected_transfer_to,
                "inbound_call_sid": inbound_sid,
                "child_calls": children,
                "transfer_detected": len(children) > 0,
                "transfer_to_match": False,
            }
            for child in children:
                child_to = child.get("to", "")
                print(f"    -> {child_to}  (status: {child.get('status')}, duration: {child.get('duration')}s)")
                if child_to == test_case.expected_transfer_to:
                    transfer_result["transfer_to_match"] = True
            if transfer_result["transfer_to_match"]:
                print(f"  PASS: Call was transferred to {test_case.expected_transfer_to}")
            elif transfer_result["transfer_detected"]:
                actual = ", ".join(c.get("to", "?") for c in children)
                print(f"  FAIL: Transfer detected but to wrong number(s): {actual}")
            else:
                print("  FAIL: No transfer (child call) detected")
        except Exception as e:
            print(f"  Transfer verification failed: {e}", file=sys.stderr)
            transfer_result = {
                "expected_transfer_to": test_case.expected_transfer_to,
                "inbound_call_sid": None,
                "child_calls": [],
                "transfer_detected": False,
                "transfer_to_match": False,
                "error": str(e),
            }
        print("-----------------------------")

    # Get recording (download to file so we can send to STT with auth)
    print("\nFetching recording...")
    rec = telephony_tools.get_call_recording(call_sid)
    recording_url = rec.get("recording_url")
    if not recording_url:
        print("No recording URL available. Check recording_status_callback or Twilio console.", file=sys.stderr)
        sys.exit(1)

    # Save recording URL for later (Twilio URL may require auth to open in browser; use Twilio Console or local file)
    recording_url_path = results_dir / f"recording_url_{test_id}.txt"
    recording_url_path.write_text(recording_url, encoding="utf-8")
    print(f"Recording URL: {recording_url}")
    print(f"Recording URL saved to: {recording_url_path}")

    try:
        local_path = telephony_tools.get_recording_file(call_sid)
    except Exception as e:
        print(f"Failed to download recording: {e}", file=sys.stderr)
        sys.exit(1)

    if not local_path:
        print("Could not download recording.", file=sys.stderr)
        sys.exit(1)

    # Save a copy of the recording so you can listen locally (e.g. results/recording_sample.mp3)
    recording_save_path = results_dir / f"recording_{test_id}.mp3"
    try:
        import shutil
        shutil.copy2(local_path, recording_save_path)
        print(f"Recording saved to: {recording_save_path}")
    except Exception:
        pass

    transcript_path = results_dir / f"transcript_{test_id}.txt"
    try:
        stt_provider = os.environ.get("STT_PROVIDER", "deepgram").strip().lower()
        if stt_provider not in ("deepgram", "assemblyai"):
            stt_provider = "deepgram"
        print(f"Transcribing with {stt_provider.capitalize()}...")
        stt_result = stt_tools.transcribe_audio_file(local_path)
        transcript = stt_result.get("transcript", "")
        if stt_result.get("error"):
            print(f"STT error: {stt_result['error']}", file=sys.stderr)
        print("Transcript (full):")
        print(transcript or "(empty)")
        transcript_path.write_text(transcript or "", encoding="utf-8")
        print(f"Full transcript saved to: {transcript_path}")
    finally:
        try:
            os.unlink(local_path)
        except Exception:
            pass

    # QA: compare to expected phrases
    expected = test_case.expected_bot_phrases()
    qa_result = qa_tools.compare_transcript_to_script(transcript=transcript, expected_phrases=expected)

    # Report
    print("\n--- QA Report ---")
    print(f"Overall: {'PASS' if qa_result['passed'] else 'FAIL'}")
    for pr in qa_result["phrase_results"]:
        if pr.get("skipped"):
            print(f"  Turn {pr['turn']} (SKIP): no assertion")
            continue
        mark = "OK" if pr["found"] else "MISSING"
        print(f"  Turn {pr['turn']} ({mark}): expected \"{pr['expected_phrase']}\"")
        bot_seg = pr.get("bot_transcript", "")
        if bot_seg:
            print(f"    Bot transcript (this turn): {bot_seg[:120]}{'...' if len(bot_seg) > 120 else ''}")
    print("-----------------")

    # JSON result (full transcript + per-turn bot transcript for validation)
    json_result_path = results_dir / f"result_{test_id}.json"
    json_result = {
        "test_id": test_id,
        "test_name": test_case.name,
        "description": (test_case.description or "").strip() or "",
        "timestamp": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "passed": qa_result["passed"],
        "transcript": transcript or "",
        "phrase_results": qa_result["phrase_results"],
        "recording_url": recording_url or "",
        "call_sid": call_sid or "",
        "transfer_verification": transfer_result,
    }
    with open(json_result_path, "w", encoding="utf-8") as f:
        json.dump(json_result, f, indent=2, ensure_ascii=False)
    print(f"JSON result (with per-turn bot transcript): {json_result_path}")

    # Optional: pronunciation/transcript validation (Gemini)
    pron_passed = True  # no pronunciation check run
    pron_summary = ""
    pron_issues: list = []
    pron_score: float | None = None
    pron_pass_criteria = ""
    pron_entity_checks: dict = {}
    if args.pronunciation_check:
        try:
            from analysis.pronunciation_agent import analyze_transcript
            expected_for_validation = test_case.get_expected_transcript_for_validation()
            user_interrupt_expected = any(
                getattr(t, "trigger_type", "timeout") == "timeout" for t in test_case.turns
            )
            print("\nRunning pronunciation/transcript validation (Gemini)...")
            pron_result = analyze_transcript(
                actual_transcript=transcript,
                expected=expected_for_validation,
                language=test_case.language or "en",
                user_interrupt_expected=user_interrupt_expected,
                expected_structured=expected_body_lines if expected_body_lines else None,
            )
            pron_passed = pron_result.get("passed", False)
            pron_summary = pron_result.get("summary", "")
            pron_issues = pron_result.get("issues", [])
            pron_score = pron_result.get("score")
            pron_pass_criteria = pron_result.get("pass_criteria", "")
            pron_entity_checks = pron_result.get("entity_checks", {})
            pron_path = results_dir / f"pronunciation_report_{test_id}.json"
            with open(pron_path, "w", encoding="utf-8") as f:
                json.dump(pron_result, f, indent=2)
            print(f"Pronunciation report saved to: {pron_path}")
            print("\n--- Pronunciation / Transcript Validation ---")
            print(f"Score: {pron_result.get('score', 'N/A')}/100  |  Pass criteria: {pron_result.get('pass_criteria', 'Score >= 70, no critical issues')}")
            print(f"Overall: {'PASS' if pron_passed else 'FAIL'}")
            print(pron_result.get("summary", ""))
            ec = pron_result.get("entity_checks", {})
            if ec:
                print("  Entity checks:", ", ".join(f"{k}={ec[k]}" for k in sorted(ec)))
            for issue in pron_issues[:15]:
                sev = issue.get("severity", "")
                print(f"  - [{issue.get('type', '?')}] {sev and f'({sev}) ' or ''}{issue.get('detail', issue)}")
            if len(pron_issues) > 15:
                print(f"  ... and {len(pron_issues) - 15} more (see JSON).")
            print("---------------------------------------------")
        except Exception as e:
            print(f"Pronunciation check failed: {e}", file=sys.stderr)
            pron_passed = False

    # HTML report
    stt_provider = os.environ.get("STT_PROVIDER", "deepgram").strip().lower()
    if stt_provider not in ("deepgram", "assemblyai"):
        stt_provider = "deepgram"
    report_data = {
        "test_id": test_id,
        "test_name": test_case.name,
        "description": (test_case.description or "").strip() or "",
        "bot_number": test_case.bot_phone_number,
        "mode": "Phase 2 (stream + VAD)" if args.phase2 else "Phase 1 (TwiML + Pause)",
        "stt_provider": stt_provider.capitalize(),
        "call_sid": call_sid,
        "recording_url": recording_url or "",
        "recording_filename": recording_save_path.name if recording_save_path else "",
        "transcript": transcript or "",
        "expected_transcript": test_case.expected_full_transcript or "",
        "transcript_filename": transcript_path.name if transcript_path else "",
        "json_result_filename": json_result_path.name,
        "passed": qa_result["passed"] and (not args.pronunciation_check or pron_passed) and (transfer_result is None or transfer_result.get("transfer_to_match", True)),
        "phrase_results": qa_result["phrase_results"],
        "pronunciation_summary": pron_summary,
        "pronunciation_issues": pron_issues,
        "pronunciation_score": pron_score,
        "pronunciation_passed": pron_passed if args.pronunciation_check else None,
        "pronunciation_pass_criteria": pron_pass_criteria,
        "pronunciation_entity_checks": pron_entity_checks,
        "transfer_verification": transfer_result,
        "timestamp": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
    }
    from runner.html_report import write_report as write_html_report
    report_path = write_html_report(report_data, results_dir / "report.html")
    report_per_test = results_dir / f"report_{test_id}.html"
    write_html_report(report_data, report_per_test)
    # Write report data as JSON so run_all_tests can collect and build a single suite report
    report_data_path = results_dir / f"report_data_{test_id}.json"
    with open(report_data_path, "w", encoding="utf-8") as f:
        json.dump(report_data, f, indent=2, default=str)
    print(f"\nHTML report: {report_path}")
    print(f"HTML report (this run): {report_per_test}")

    # Exit 1 if QA failed, pronunciation check failed, or transfer verification failed
    transfer_ok = transfer_result is None or transfer_result.get("transfer_to_match", True)
    overall_pass = qa_result["passed"] and (not args.pronunciation_check or pron_passed) and transfer_ok
    sys.exit(0 if overall_pass else 1)


if __name__ == "__main__":
    main()
