"""Flask app for Twilio webhooks: /voice (TwiML), /stream (WebSocket Phase 2), /recording_callback."""

from __future__ import annotations

import json
import os
import sys
import traceback
from pathlib import Path

# Project root on path
_root = Path(__file__).resolve().parent.parent.parent
if str(_root) not in sys.path:
    sys.path.insert(0, str(_root))

from flask import Flask, request, Response
from shared.test_case_schema import TestCase
from mcp_servers.telephony.twiml import build_twiml, build_twiml_stream
from mcp_servers.telephony.store import set_recording_url

app = Flask(__name__)

# Phase 2: WebSocket support (flask-sock; works with app.run, avoids gevent WebsocketMismatch)
try:
    from flask_sock import Sock
    sock = Sock(app)
    HAS_SOCKETS = True
except ImportError:
    HAS_SOCKETS = False
    sock = None

# Test cases loaded by test_id (e.g. "sample" -> path to config/sample_test_case.json)
TEST_CASES_DIR = _root / "config"
FROM_TRANSCRIPTS_DIR = TEST_CASES_DIR / "from_transcripts"


def _load_test_case(test_id: str, case_index: int | None = None) -> TestCase | None:
    """Load test case by id; try config/, then config/from_transcripts/. When file is a suite (test_cases array), case_index selects the case (0-based)."""
    for directory in (TEST_CASES_DIR, FROM_TRANSCRIPTS_DIR):
        if not directory.exists():
            continue
        path = directory / f"{test_id}.json"
        if path.exists():
            return TestCase.load_file(path, case_index=case_index)
        path = directory / f"{test_id}_test_case.json"
        if path.exists():
            return TestCase.load_file(path, case_index=case_index)
    return None


@app.route("/", methods=["GET"])
def index():
    """Root route so opening http://localhost:5000 in browser shows the server is running."""
    return Response(
        "Voice bot QA webhook is running.\n\n"
        "Endpoints: /voice (TwiML), /dtmf (DTMF WAV), /health, /recording_callback, /stream (WebSocket).\n"
        "Use ngrok http 5000 and set BASE_URL in .env to your ngrok URL.",
        status=200,
        mimetype="text/plain",
    )


@app.route("/voice", methods=["GET", "POST"])
def voice():
    """Return TwiML for the call. Query params: test_id, mode=(twiml|stream). mode=stream = Phase 2."""
    # Twilio requests this URL when the call is answered; must return valid TwiML with XML content-type
    content_type = "application/xml; charset=utf-8"
    try:
        test_id = request.args.get("test_id") or "sample"
        mode = (request.args.get("mode") or "twiml").lower()
        case_index_arg = request.args.get("case_index")
        case_index = int(case_index_arg) if case_index_arg is not None and str(case_index_arg).strip() != "" else None

        if mode == "stream":
            base_url = os.environ.get("BASE_URL", "").rstrip("/")
            if not base_url:
                return Response("BASE_URL not set (required for Phase 2 stream)", status=500, mimetype="text/plain")
            test_case = _load_test_case(test_id, case_index=case_index)
            if not test_case:
                print(f"Voice: test_id={test_id!r} not found (stream)", file=sys.stderr)
                return Response(f"Unknown test_id: {test_id}", status=404, mimetype="text/plain")
            twiml = build_twiml_stream(base_url, test_id, case_index=case_index)
            stream_url = base_url.rstrip("/").replace("http://", "ws://").replace("https://", "wss://")
            stream_url = f"{stream_url}/stream?test_id={test_id}"
            print(f"Voice: stream TwiML for test_id={test_id!r} case_index={case_index} -> Twilio will connect to {stream_url}", file=sys.stderr)
            return Response(twiml, mimetype=content_type)
        else:
            test_case = _load_test_case(test_id, case_index=case_index)
            if not test_case:
                print(f"Voice: test_id={test_id!r} not found (Phase 1)", file=sys.stderr)
                return Response(f"Unknown test_id: {test_id}", status=404, mimetype="text/plain")
            base_url = os.environ.get("BASE_URL", "").rstrip("/")
            twiml = build_twiml(test_case, base_url=base_url)
            print(f"Voice: Phase 1 TwiML for test_id={test_id!r}, {len(test_case.turns)} turns", file=sys.stderr)
            return Response(twiml, mimetype=content_type)
    except Exception as e:
        msg = f"Voice webhook error: {e}\n{traceback.format_exc()}"
        print(msg, file=sys.stderr)
        return Response(msg, status=500, mimetype="text/plain")


@app.route("/dtmf", methods=["GET"])
def dtmf_play():
    """Return WAV audio of DTMF tones for the given digits, with pause between keys (for Phase 1 <Play>)."""
    digits = request.args.get("digits", "")
    pause_ms = int(request.args.get("pause_ms", 300))
    pause_ms = max(50, min(2000, pause_ms))
    try:
        from mcp_servers.telephony.dtmf import dtmf_to_wav_bytes
        wav = dtmf_to_wav_bytes(digits, pause_ms=pause_ms)
    except Exception as e:
        print(f"DTMF generation error: {e}", file=sys.stderr)
        return Response("DTMF error", status=500, mimetype="text/plain")
    if not wav:
        return Response("No digits", status=400, mimetype="text/plain")
    return Response(wav, mimetype="audio/wav")


@app.route("/health", methods=["GET"])
def health():
    """Health check for readiness (e.g. runner or ngrok)."""
    return Response("OK", status=200, mimetype="text/plain")


@app.route("/recording_callback", methods=["POST"])
def recording_callback():
    """Twilio calls this when recording is ready. Store RecordingUrl by CallSid."""
    call_sid = request.form.get("CallSid")
    recording_url = request.form.get("RecordingUrl")
    if call_sid and recording_url:
        set_recording_url(call_sid, recording_url)
    return Response("", status=204)


if HAS_SOCKETS:
    from mcp_servers.telephony.stream_handler import StreamHandler, load_test_case_for_stream

    @sock.route("/stream")
    def stream_ws(ws):
        """Phase 2: Twilio Media Stream WebSocket. VAD + TTS playback."""
        print("Stream: WebSocket client connected to /stream", file=sys.stderr)
        handler = None
        test_id = "sample"

        def send(msg):
            try:
                ws.send(msg)
            except Exception as e:
                print(f"Stream WebSocket send error: {e}", file=sys.stderr)

        while True:
            try:
                message = ws.receive()
            except Exception:
                break
            if message is None:
                continue
            try:
                data = json.loads(message)
                if data.get("event") == "start" and handler is None:
                    params = (data.get("start") or {}).get("customParameters") or {}
                    test_id = params.get("test_id") or test_id
                    case_index_val = params.get("case_index")
                    case_index = int(case_index_val) if case_index_val is not None and str(case_index_val).strip() != "" else None
                    if os.environ.get("VOICE_DEBUG_STREAM"):
                        print(f"Stream start: test_id={test_id!r} case_index={case_index} customKeys={list(params.keys())}", file=sys.stderr)
                    test_case = load_test_case_for_stream(test_id, TEST_CASES_DIR, case_index=case_index)
                    if not test_case:
                        test_case = load_test_case_for_stream(test_id, FROM_TRANSCRIPTS_DIR, case_index=case_index)
                    if not test_case:
                        continue
                    silence_ms = int(os.environ.get("PHASE2_SILENCE_MS", "800"))
                    handler = StreamHandler(test_case, silence_duration_ms=silence_ms)
                if handler:
                    handler.handle_message(data, send)
            except Exception as e:
                print(f"Stream message error: {e}", file=sys.stderr)


def create_app():
    return app


if __name__ == "__main__":
    port = int(os.environ.get("PORT", 5000))
    print(f"Starting webhook on http://0.0.0.0:{port} (keep this terminal open)")
    print(f"  Open http://localhost:{port} in browser to confirm. Then run: ngrok http {port}")
    app.run(host="0.0.0.0", port=port, threaded=True)
