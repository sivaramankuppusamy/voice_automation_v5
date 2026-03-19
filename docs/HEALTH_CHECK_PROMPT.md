# Voice Bot Health Check — Standalone Development Prompt

> Give this entire document to Cursor as a prompt. It contains everything needed to build the
> application from scratch on a fresh machine — no external codebase dependencies.

---

## 1. What You Are Building

A **lightweight voice bot health check application** with a web UI for operations teams.

**Purpose:** Quickly verify that a client's voice bot is alive, answering calls, and responding
correctly. The operator selects a client (CU), clicks "Run Health Check", and the system:

1. Calls the bot's phone number via Twilio
2. Waits a configurable initial period (default 45 seconds) for the bot to greet/IVR
3. Detects 5 seconds of silence (bot finished speaking)
4. Speaks a user-provided utterance (e.g., "check my balance") via TTS
5. Waits for the bot's response, then detects 5 seconds of silence again
6. Ends the call
7. Downloads the call recording, transcribes it with Deepgram
8. Validates the transcript against an expected phrase
9. Shows PASS/FAIL result in the UI with the full transcript and audio playback

This is a single-turn smoke test — not a full regression suite.

---

## 2. Tech Stack

| Component | Technology | Purpose |
|-----------|-----------|---------|
| Language | Python 3.10+ | Everything |
| Web framework | Flask + flask-sock | UI server + Twilio WebSocket |
| Telephony | Twilio (twilio SDK) | Place calls, record, Media Streams |
| Silence detection | audioop (stdlib, or audioop-lts for 3.13+) | RMS energy for VAD |
| TTS (text-to-speech) | gTTS + pydub | Generate mulaw audio to send to Twilio stream |
| TTS fallback | pyttsx3 | Windows fallback when ffmpeg is not available |
| Transcription | Deepgram (deepgram-sdk) | Speech-to-text on recording |
| Config | python-dotenv | Load .env credentials |
| HTTP | requests | Download Twilio recordings |

---

## 3. Project Structure

Create the entire project from scratch with this structure:

```
voice-bot-healthcheck/
├── app.py                    # Main Flask app: UI routes + API endpoints + webhook
├── engine.py                 # Health check orchestration (call, record, transcribe, validate)
├── webhook.py                # Twilio webhook routes: /voice, /stream, /recording_callback
├── stream_handler.py         # WebSocket Media Stream handler with VAD + TTS playback
├── tts.py                    # Text-to-speech: convert text to mulaw 8kHz bytes
├── transcribe.py             # Deepgram transcription
├── validate.py               # Transcript validation (substring matching)
├── config/
│   └── clients.json          # CU name -> phone number + defaults
├── templates/
│   └── index.html            # Single-page health check dashboard
├── static/
│   ├── style.css             # Dark professional theme
│   └── app.js                # Frontend: form handling, status polling, result display
├── results/                  # Auto-created: JSON results + saved recordings
├── requirements.txt          # All Python dependencies
├── .env.example              # Template for credentials
└── README.md                 # Setup and usage instructions
```

---

## 4. Environment Variables (`.env.example`)

```env
# Twilio credentials (from console.twilio.com)
TWILIO_ACCOUNT_SID=ACxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx
TWILIO_AUTH_TOKEN=your_auth_token
TWILIO_PHONE_NUMBER=+15551234567

# Public URL for Twilio webhooks (must be reachable from internet, e.g. ngrok)
BASE_URL=https://xxxx.ngrok-free.app

# Deepgram API key (from console.deepgram.com)
DEEPGRAM_API_KEY=your_deepgram_api_key

# Ports
WEBHOOK_PORT=5000
UI_PORT=8080
```

---

## 5. `requirements.txt`

```
twilio>=9.0.0
flask>=3.0.0
flask-sock>=0.7.0
deepgram-sdk>=3.0.0
gtts>=2.5.0
pydub>=0.25.1
pyttsx3>=2.90
audioop-lts>=0.2.0
python-dotenv>=1.0.0
requests>=2.31.0
```

Note: `audioop-lts` provides the `audioop` module for Python 3.13+ where it was removed from
stdlib. On Python 3.10-3.12 the stdlib `audioop` works, but installing `audioop-lts` is harmless.
`pydub` requires `ffmpeg` on PATH for audio conversion; `pyttsx3` is the fallback on Windows
without ffmpeg.

---

## 6. Call Flow — Detailed

This is the core of the application. It uses **Twilio Media Streams** (bidirectional WebSocket)
so we can listen to the bot's audio in real-time, detect silence, and inject TTS audio at the
right moment.

### Sequence Diagram

```
Operator clicks "Run Health Check"
        │
        ▼
   engine.py: run_health_check()
        │
        ├── 1. Write temp test config JSON to config/ (for webhook to load)
        ├── 2. Ensure webhook server is running on port 5000
        ├── 3. Call Twilio REST API: client.calls.create(
        │         to=bot_phone_number,
        │         from_=twilio_phone_number,
        │         url=BASE_URL/voice?run_id=xxx,
        │         record=True,
        │         recording_status_callback=BASE_URL/recording_callback
        │       )
        │
        │   Twilio dials the bot, bot answers, Twilio requests /voice
        │
        ├── 4. webhook.py /voice returns TwiML:
        │       <Response>
        │         <Connect>
        │           <Stream url="wss://BASE_URL/stream">
        │             <Parameter name="run_id" value="xxx"/>
        │           </Stream>
        │         </Connect>
        │       </Response>
        │
        │   Twilio opens WebSocket to /stream
        │
        ├── 5. stream_handler.py processes the WebSocket:
        │
        │       State: INITIAL_WAIT
        │       ├── Wait N seconds (configurable, default 45)
        │       ├── Ignore all audio, just count time
        │       │
        │       ▼
        │       State: LISTENING_FOR_SILENCE
        │       ├── Monitor inbound audio via VAD (RMS energy)
        │       ├── Track: heard_speech (energy > threshold)
        │       ├── Track: silence_start (energy <= threshold after speech)
        │       ├── When silence lasts >= 5000ms after speech detected → advance
        │       │
        │       ▼
        │       State: SPEAKING
        │       ├── Generate TTS audio (user utterance → mulaw 8kHz)
        │       ├── Send audio chunks as Media Stream "media" events
        │       ├── Send "mark" event after last chunk
        │       ├── On mark echo from Twilio → playback complete
        │       │
        │       ▼
        │       State: LISTENING_FOR_RESPONSE
        │       ├── Same VAD logic: wait for speech, then 5s silence
        │       ├── When silence detected → advance
        │       │
        │       ▼
        │       State: DONE
        │       └── Hang up the call via Twilio REST API
        │
        ├── 6. engine.py polls get_call_status() until "completed"
        ├── 7. Download recording via Twilio Recordings API
        ├── 8. Send recording to Deepgram for transcription
        ├── 9. Validate transcript (substring match on expected phrase)
        └── 10. Save result JSON, return to UI
```

---

## 7. Module Specifications

### 7.1 `stream_handler.py` — WebSocket Media Stream Handler with VAD

This is the most critical module. It handles the real-time bidirectional audio with Twilio.

**Twilio Media Stream protocol:**

- Twilio sends JSON messages over WebSocket with these events:
  - `connected` — WebSocket connected
  - `start` — Stream started; payload has `streamSid`, `callSid`, `customParameters`
  - `media` — Audio chunk; payload has `media.payload` (base64-encoded mulaw 8kHz) and `media.track` ("inbound" = audio from bot)
  - `mark` — Echo of a mark we sent (playback complete)
  - `stop` / `closed` — Stream ended

- To send audio back to the call, send JSON:
  ```json
  {"event": "media", "streamSid": "...", "media": {"payload": "<base64 mulaw>"}}
  ```
- To know when playback is done, send a mark after the audio:
  ```json
  {"event": "mark", "streamSid": "...", "mark": {"name": "utterance_done"}}
  ```

**VAD (Voice Activity Detection):**

Use `audioop` to compute RMS energy on each inbound audio chunk:
```python
import audioop

def compute_energy(mulaw_bytes: bytes) -> float:
    linear = audioop.ulaw2lin(mulaw_bytes, 2)  # convert mulaw to 16-bit PCM
    return float(audioop.rms(linear, 2))
```

- Energy above threshold (e.g., 300) = speech detected
- Energy at or below threshold = silence
- Track `heard_speech` flag: only start counting silence after speech has been heard
- Track `silence_start_ms`: timestamp when silence began
- Trigger when `(now - silence_start_ms) >= silence_ms` (5000ms)

**State machine:**

```python
class StreamHandler:
    """
    States:
      INITIAL_WAIT          - Timer-based wait (45s default), ignore audio
      LISTENING_FOR_SILENCE  - VAD: wait for bot speech then 5s silence
      SPEAKING              - Playing TTS audio to the stream
      LISTENING_FOR_RESPONSE - VAD: wait for bot response then 5s silence
      DONE                  - Call complete, hang up
    """

    def __init__(self, config: dict):
        self.config = config
        self.state = "INITIAL_WAIT"
        self.stream_sid: str | None = None
        self.call_sid: str | None = None
        self.wait_start_ms: float | None = None
        self.heard_speech = False
        self.silence_start_ms: float | None = None
        self.energy_threshold = 300
        self.initial_wait_seconds = config.get("initial_wait_seconds", 45)
        self.silence_ms = config.get("silence_ms", 5000)
        self.user_says = config.get("user_says", "")

    def handle_message(self, data: dict, ws_send) -> None:
        """Process one WebSocket message from Twilio."""
        event = data.get("event")

        if event == "start":
            start_info = data.get("start", {})
            self.stream_sid = start_info.get("streamSid")
            self.call_sid = start_info.get("callSid")
            self.wait_start_ms = time.time() * 1000
            return

        if event == "media":
            media = data.get("media", {})
            if media.get("track") != "inbound":
                return
            payload_b64 = media.get("payload", "")
            self._on_media(payload_b64, ws_send)
            return

        if event == "mark":
            mark_name = (data.get("mark") or {}).get("name", "")
            if mark_name == "utterance_done" and self.state == "SPEAKING":
                # TTS playback complete, start listening for bot response
                self.state = "LISTENING_FOR_RESPONSE"
                self.heard_speech = False
                self.silence_start_ms = None
            return

    def _on_media(self, payload_b64: str, ws_send) -> None:
        """Process one inbound audio chunk."""
        import base64
        raw = base64.b64decode(payload_b64)
        energy = compute_energy(raw)
        now_ms = time.time() * 1000

        if self.state == "INITIAL_WAIT":
            # Just wait for the initial period to elapse
            if self.wait_start_ms and (now_ms - self.wait_start_ms) >= self.initial_wait_seconds * 1000:
                self.state = "LISTENING_FOR_SILENCE"
                self.heard_speech = False
                self.silence_start_ms = None
            return

        if self.state == "LISTENING_FOR_SILENCE":
            if self._check_silence(energy, now_ms):
                self.state = "SPEAKING"
                self._play_tts(ws_send)
            return

        if self.state == "SPEAKING":
            # Ignore audio while we are sending TTS
            return

        if self.state == "LISTENING_FOR_RESPONSE":
            if self._check_silence(energy, now_ms):
                self.state = "DONE"
                self._hangup()
            return

    def _check_silence(self, energy: float, now_ms: float) -> bool:
        """Returns True when speech followed by silence_ms of silence is detected."""
        if energy > self.energy_threshold:
            self.heard_speech = True
            self.silence_start_ms = None
            return False

        if self.heard_speech and energy <= self.energy_threshold:
            if self.silence_start_ms is None:
                self.silence_start_ms = now_ms
            elif (now_ms - self.silence_start_ms) >= self.silence_ms:
                self.silence_start_ms = None
                self.heard_speech = False
                return True

        return False

    def _play_tts(self, ws_send) -> None:
        """Generate TTS and send as media events."""
        from tts import text_to_mulaw_8k
        import base64, json

        mulaw_bytes = text_to_mulaw_8k(self.user_says)
        if not mulaw_bytes or not self.stream_sid:
            self.state = "LISTENING_FOR_RESPONSE"
            return

        # Send audio in chunks of 320 bytes (20ms at 8kHz mulaw, 2 Twilio frames)
        chunk_size = 320
        for i in range(0, len(mulaw_bytes), chunk_size):
            chunk = mulaw_bytes[i:i + chunk_size]
            b64 = base64.b64encode(chunk).decode("ascii")
            ws_send(json.dumps({
                "event": "media",
                "streamSid": self.stream_sid,
                "media": {"payload": b64},
            }))

        # Send mark to know when playback is done
        ws_send(json.dumps({
            "event": "mark",
            "streamSid": self.stream_sid,
            "mark": {"name": "utterance_done"},
        }))

    def _hangup(self) -> None:
        """Hang up the call via Twilio REST API in a background thread."""
        import threading
        def do_hangup():
            try:
                from twilio.rest import Client
                import os
                client = Client(
                    os.environ["TWILIO_ACCOUNT_SID"],
                    os.environ["TWILIO_AUTH_TOKEN"],
                )
                client.calls(self.call_sid).update(status="completed")
            except Exception as e:
                print(f"Hangup failed: {e}")
        threading.Thread(target=do_hangup, daemon=True).start()
```

### 7.2 `tts.py` — Text to Mulaw 8kHz

Convert text to mulaw 8kHz audio bytes for Twilio Media Streams.

```python
def text_to_mulaw_8k(text: str, lang: str = "en") -> bytes | None:
    """
    Convert text to mulaw 8kHz audio bytes.
    
    Primary method: gTTS (Google TTS) + pydub (requires ffmpeg).
    Fallback: pyttsx3 (offline, no ffmpeg needed).
    
    Returns raw mulaw bytes or None on failure.
    """
```

**Primary path (gTTS + pydub):**
1. `gtts.gTTS(text, lang=lang)` → save to temp MP3 file
2. `pydub.AudioSegment.from_mp3(temp_file)` → set frame rate to 8000, mono
3. Export as raw format with codec `mulaw`
4. Return the raw bytes

**Fallback path (pyttsx3):**
1. `pyttsx3.init()` → `engine.save_to_file(text, temp_wav)` → `engine.runAndWait()`
2. Read the WAV, resample to 8000 Hz mono
3. Convert PCM to mulaw using `audioop.lin2ulaw(pcm_bytes, 2)`
4. Return the raw bytes

### 7.3 `transcribe.py` — Deepgram Transcription

```python
def transcribe_file(file_path: str) -> dict:
    """
    Transcribe a local audio file using Deepgram.
    
    Returns: {"transcript": str, "confidence": float | None, "error": str | None}
    """
```

Implementation:
1. Import `DeepgramClient` from `deepgram`
2. Create client with `DEEPGRAM_API_KEY`
3. Read the audio file as bytes
4. Call `client.listen.rest.v("1").transcribe_file({"buffer": payload, "mimetype": "audio/mp3"}, {"model": "nova-3", "smart_format": True})`
5. Parse the response to extract `transcript`, `confidence`
6. Return the result dict

**Important:** The Deepgram SDK v4 changed its API. Use the pattern:
```python
from deepgram import DeepgramClient, FileSource, PrerecordedOptions

client = DeepgramClient(api_key)
with open(file_path, "rb") as f:
    payload = {"buffer": f.read()}

options = PrerecordedOptions(model="nova-3", smart_format=True)
response = client.listen.rest.v("1").transcribe_file(payload, options)

transcript = response.results.channels[0].alternatives[0].transcript
```

### 7.4 `validate.py` — Transcript Validation

Simple substring matching:

```python
def validate_transcript(transcript: str, expected_phrase: str) -> dict:
    """
    Check if expected_phrase appears in the transcript (case-insensitive).
    
    If expected_phrase is empty, passes if transcript is non-empty.
    
    Returns: {
        "passed": bool,
        "expected_phrase": str,
        "found": bool,
        "transcript_length": int,
    }
    """
    if not expected_phrase or not expected_phrase.strip():
        passed = bool(transcript and transcript.strip())
        return {
            "passed": passed,
            "expected_phrase": "",
            "found": passed,
            "transcript_length": len(transcript),
        }

    transcript_lower = " ".join(transcript.lower().split())
    phrase_lower = " ".join(expected_phrase.lower().split())
    found = phrase_lower in transcript_lower
    return {
        "passed": found,
        "expected_phrase": expected_phrase,
        "found": found,
        "transcript_length": len(transcript),
    }
```

### 7.5 `webhook.py` — Twilio Webhook Routes

Flask routes that Twilio calls during a call:

```python
from flask import Flask, request, Response
from flask_sock import Sock
import json, os

# This module is imported by app.py — it receives the Flask app instance

def register_webhook_routes(app: Flask):
    sock = Sock(app)

    # In-memory store for recording URLs (populated by Twilio callback)
    _recording_urls: dict[str, str] = {}  # call_sid -> recording_url

    # In-memory store for run configs (populated by engine before placing call)
    _run_configs: dict[str, dict] = {}  # run_id -> config dict

    @app.route("/voice", methods=["GET", "POST"])
    def voice():
        """
        Twilio requests this URL when the call is answered.
        Returns TwiML that connects the call to our WebSocket for Media Streams.
        """
        run_id = request.args.get("run_id", "default")
        base_url = os.environ.get("BASE_URL", "").rstrip("/")
        ws_url = base_url.replace("https://", "wss://").replace("http://", "ws://")

        twiml = (
            '<?xml version="1.0" encoding="UTF-8"?>'
            "<Response>"
            f'<Connect><Stream url="{ws_url}/stream">'
            f'<Parameter name="run_id" value="{run_id}"/>'
            "</Stream></Connect>"
            "</Response>"
        )
        return Response(twiml, mimetype="application/xml")

    @app.route("/recording_callback", methods=["POST"])
    def recording_callback():
        """Twilio POSTs here when a recording is ready."""
        call_sid = request.form.get("CallSid", "")
        recording_url = request.form.get("RecordingUrl", "")
        if call_sid and recording_url:
            _recording_urls[call_sid] = recording_url
        return Response("", status=204)

    @app.route("/health", methods=["GET"])
    def health():
        return Response("OK", status=200)

    @sock.route("/stream")
    def stream_ws(ws):
        """
        Twilio Media Stream WebSocket endpoint.
        Receives audio from the call and sends TTS audio back.
        """
        from stream_handler import StreamHandler
        handler = None

        def send(msg):
            try:
                ws.send(msg)
            except Exception:
                pass

        while True:
            try:
                message = ws.receive()
            except Exception:
                break
            if message is None:
                continue

            data = json.loads(message)

            if data.get("event") == "start" and handler is None:
                params = (data.get("start") or {}).get("customParameters") or {}
                run_id = params.get("run_id", "default")
                config = _run_configs.get(run_id, {})
                handler = StreamHandler(config)

            if handler:
                handler.handle_message(data, send)

    # Expose stores so engine.py can use them
    app._recording_urls = _recording_urls
    app._run_configs = _run_configs
```

### 7.6 `engine.py` — Health Check Orchestration

```python
def run_health_check(
    cu_id: str,
    bot_phone_number: str,
    user_says: str,
    expected_phrase: str = "",
    language: str = "en",
    initial_wait_seconds: int = 45,
    silence_ms: int = 5000,
    on_status: Callable[[str], None] | None = None,
) -> dict:
    """
    Execute a complete health check:
    1. Register run config so webhook/stream_handler can find it
    2. Place Twilio call
    3. Poll until call completes
    4. Download recording
    5. Transcribe with Deepgram
    6. Validate transcript
    7. Save and return result
    
    on_status: optional callback for status updates
      ("starting", "calling", "in_progress", "downloading", "transcribing",
       "validating", "done", "error")
    
    Returns dict with: run_id, cu_id, passed, transcript, call_sid,
      recording_url, recording_path, duration_seconds, timestamp, error,
      status ("pass"/"fail"/"error"), validation
    """
```

**Implementation steps:**

```python
import uuid, time, os, json, shutil
from pathlib import Path
from datetime import datetime
from twilio.rest import Client

def run_health_check(...):
    run_id = f"hc_{cu_id}_{uuid.uuid4().hex[:8]}"
    start_time = time.time()

    def notify(status):
        if on_status:
            on_status(status)

    try:
        # 1. Register config for the stream handler to pick up
        notify("starting")
        from flask import current_app
        # The run_configs dict is on the app object (set by webhook.py)
        # For thread safety, this works because dict operations are atomic in CPython
        current_app._run_configs[run_id] = {
            "user_says": user_says,
            "language": language,
            "initial_wait_seconds": initial_wait_seconds,
            "silence_ms": silence_ms,
        }

        # 2. Place call
        notify("calling")
        client = Client(
            os.environ["TWILIO_ACCOUNT_SID"],
            os.environ["TWILIO_AUTH_TOKEN"],
        )
        base_url = os.environ["BASE_URL"].rstrip("/")

        call = client.calls.create(
            to=bot_phone_number,
            from_=os.environ["TWILIO_PHONE_NUMBER"],
            url=f"{base_url}/voice?run_id={run_id}",
            record=True,
            recording_status_callback=f"{base_url}/recording_callback",
            recording_status_callback_event=["completed"],
        )
        call_sid = call.sid

        # 3. Poll until call completes
        notify("in_progress")
        timeout = initial_wait_seconds + 120  # generous timeout
        poll_start = time.time()
        while time.time() - poll_start < timeout:
            status = client.calls(call_sid).fetch().status
            if status == "completed":
                break
            if status in ("failed", "busy", "no-answer", "canceled"):
                return _build_result(run_id, cu_id, error=f"Call failed: {status}", ...)
            time.sleep(3)
        else:
            return _build_result(run_id, cu_id, error="Timeout waiting for call", ...)

        time.sleep(5)  # let Twilio finalize recording

        # 4. Download recording
        notify("downloading")
        recording_url = current_app._recording_urls.get(call_sid)
        if not recording_url:
            recordings = client.recordings.list(call_sid=call_sid)
            if recordings:
                rec = recordings[0]
                recording_url = (
                    f"https://api.twilio.com/2010-04-01/Accounts/"
                    f"{client.account_sid}/Recordings/{rec.sid}.mp3"
                )
        if not recording_url:
            return _build_result(run_id, cu_id, error="No recording available", ...)

        import requests as req
        resp = req.get(
            recording_url,
            auth=(os.environ["TWILIO_ACCOUNT_SID"], os.environ["TWILIO_AUTH_TOKEN"]),
            timeout=60,
        )
        resp.raise_for_status()

        results_dir = Path(__file__).parent / "results"
        results_dir.mkdir(exist_ok=True)
        recording_path = results_dir / f"{run_id}.mp3"
        recording_path.write_bytes(resp.content)

        # 5. Transcribe
        notify("transcribing")
        from transcribe import transcribe_file
        stt_result = transcribe_file(str(recording_path))
        transcript = stt_result.get("transcript", "")

        # 6. Validate
        notify("validating")
        from validate import validate_transcript
        validation = validate_transcript(transcript, expected_phrase)

        # 7. Build result
        notify("done")
        result = {
            "run_id": run_id,
            "cu_id": cu_id,
            "bot_phone_number": bot_phone_number,
            "user_says": user_says,
            "expected_phrase": expected_phrase,
            "passed": validation["passed"],
            "transcript": transcript,
            "call_sid": call_sid,
            "recording_url": recording_url,
            "recording_path": str(recording_path),
            "duration_seconds": round(time.time() - start_time, 1),
            "timestamp": datetime.now().isoformat(),
            "error": None,
            "status": "pass" if validation["passed"] else "fail",
            "validation": validation,
        }

        # Save result JSON
        result_path = results_dir / f"{run_id}.json"
        result_path.write_text(json.dumps(result, indent=2), encoding="utf-8")

        return result

    except Exception as e:
        notify("error")
        return {
            "run_id": run_id,
            "cu_id": cu_id,
            "bot_phone_number": bot_phone_number,
            "user_says": user_says,
            "expected_phrase": expected_phrase,
            "passed": False,
            "transcript": "",
            "call_sid": "",
            "recording_url": "",
            "recording_path": "",
            "duration_seconds": round(time.time() - start_time, 1),
            "timestamp": datetime.now().isoformat(),
            "error": str(e),
            "status": "error",
            "validation": None,
        }

    finally:
        # Clean up run config
        try:
            from flask import current_app
            current_app._run_configs.pop(run_id, None)
        except Exception:
            pass
```

### 7.7 `app.py` — Main Flask Application

This is the entry point. It serves the web UI and API, starts the webhook server in the same
Flask app (on port 5000), and exposes the health check UI on the same server.

**Architecture decision:** Run everything in one Flask app on one port (5000). The webhook
routes (`/voice`, `/stream`, `/recording_callback`) and the UI routes (`/`, `/api/*`) all
live in the same app. This simplifies deployment — only one server process, one ngrok tunnel.

```python
import os, json, threading
from pathlib import Path
from flask import Flask, render_template, jsonify, request, send_from_directory
from dotenv import load_dotenv

load_dotenv()

app = Flask(__name__)

# Register Twilio webhook routes (/voice, /stream, /recording_callback, /health)
from webhook import register_webhook_routes
register_webhook_routes(app)

# In-memory state for the currently running health check
_current_run: dict = {"run_id": None, "status": "idle", "result": None}
_lock = threading.Lock()

# ── UI Routes ──

@app.route("/")
def index():
    return render_template("index.html")

@app.route("/api/clients")
def api_clients():
    config_path = Path(__file__).parent / "config" / "clients.json"
    if config_path.exists():
        return jsonify(json.loads(config_path.read_text(encoding="utf-8")))
    return jsonify({"clients": []})

@app.route("/api/healthcheck", methods=["POST"])
def api_start_healthcheck():
    """Start a health check. Returns run_id for status polling."""
    global _current_run

    with _lock:
        if _current_run["status"] not in ("idle", "done", "error"):
            return jsonify({"error": "A health check is already running"}), 409

    body = request.json or {}
    cu_id = body.get("cu_id", "unknown")
    bot_phone = body.get("bot_phone_number", "")
    user_says = body.get("user_says", "")
    expected_phrase = body.get("expected_phrase", "")
    language = body.get("language", "en")
    initial_wait = int(body.get("initial_wait_seconds", 45))
    silence_ms = int(body.get("silence_ms", 5000))

    if not bot_phone:
        return jsonify({"error": "bot_phone_number is required"}), 400
    if not user_says:
        return jsonify({"error": "user_says is required"}), 400

    import uuid
    run_id = f"hc_{cu_id}_{uuid.uuid4().hex[:8]}"

    with _lock:
        _current_run = {"run_id": run_id, "status": "starting", "result": None}

    def run_in_background():
        from engine import run_health_check
        with app.app_context():
            def on_status(status):
                with _lock:
                    _current_run["status"] = status

            result = run_health_check(
                cu_id=cu_id,
                bot_phone_number=bot_phone,
                user_says=user_says,
                expected_phrase=expected_phrase,
                language=language,
                initial_wait_seconds=initial_wait,
                silence_ms=silence_ms,
                on_status=on_status,
            )
            with _lock:
                _current_run["status"] = "done" if result.get("error") is None else "error"
                _current_run["result"] = result

    t = threading.Thread(target=run_in_background, daemon=True)
    t.start()

    return jsonify({"run_id": run_id})

@app.route("/api/healthcheck/status")
def api_healthcheck_status():
    """Poll current health check status."""
    with _lock:
        return jsonify(_current_run)

@app.route("/api/history")
def api_history():
    """Return recent health check results from saved JSON files."""
    results_dir = Path(__file__).parent / "results"
    if not results_dir.exists():
        return jsonify({"results": []})

    results = []
    for f in sorted(results_dir.glob("hc_*.json"), key=lambda p: p.stat().st_mtime, reverse=True)[:50]:
        try:
            data = json.loads(f.read_text(encoding="utf-8"))
            results.append(data)
        except Exception:
            pass
    return jsonify({"results": results})

@app.route("/recordings/<path:filename>")
def serve_recording(filename):
    """Serve saved recordings for audio playback in UI."""
    return send_from_directory(Path(__file__).parent / "results", filename)


if __name__ == "__main__":
    port = int(os.environ.get("WEBHOOK_PORT", 5000))
    print(f"Voice Bot Health Check running on http://0.0.0.0:{port}")
    print(f"  Dashboard: http://localhost:{port}")
    print(f"  Make sure ngrok is running: ngrok http {port}")
    print(f"  Set BASE_URL in .env to your ngrok URL")
    app.run(host="0.0.0.0", port=port, debug=False)
```

---

## 8. Client Configuration (`config/clients.json`)

```json
{
  "clients": [
    {
      "cu_name": "Acme Credit Union",
      "cu_id": "acme_cu",
      "bot_phone_number": "+18001234567",
      "default_user_says": "check my balance",
      "default_expected_phrase": "account",
      "language": "en"
    },
    {
      "cu_name": "Beacon Federal CU",
      "cu_id": "beacon_fcu",
      "bot_phone_number": "+18009876543",
      "default_user_says": "routing number",
      "default_expected_phrase": "routing",
      "language": "en"
    },
    {
      "cu_name": "Summit CU",
      "cu_id": "summit_cu",
      "bot_phone_number": "+18005551234",
      "default_user_says": "what are your hours",
      "default_expected_phrase": "hours",
      "language": "en"
    }
  ]
}
```

Operations team edits this file to add/remove clients. The UI reads it via `/api/clients`.

---

## 9. Web UI (`templates/index.html`, `static/style.css`, `static/app.js`)

### Design Requirements

Build a single HTML page with inline or linked CSS/JS. Professional dark theme.

**Color palette:**
- Background: `#0f0f1a`
- Surface/cards: `#1a1a2e`
- Accent: `#4361ee`
- Pass/success: `#00b894`
- Fail/error: `#e17055`
- Text: `#e0e0e0`
- Muted text: `#8892b0`

**Layout (top to bottom):**

1. **Header bar** — "Voice Bot Health Check" title, subtle branding

2. **Health Check Form** (card):
   - **Client (CU)** — `<select>` dropdown, populated from `/api/clients`. On change, auto-fill phone number, user utterance, expected phrase from the selected client's defaults
   - **Bot Phone Number** — text input, editable (pre-filled from selected client)
   - **User Utterance** — text input (pre-filled), what to say after the bot's greeting
   - **Expected Bot Phrase** — text input (pre-filled), optional substring to validate
   - **Advanced** (collapsible): Initial wait (default 45s), Silence threshold (default 5000ms)
   - **[Run Health Check]** button — large, prominent. Disabled while running.

3. **Status Panel** (appears when running):
   - Step indicators: Starting → Calling → In Progress → Downloading → Transcribing → Validating → Done
   - Current step highlighted/animated
   - Elapsed time counter
   - Poll `/api/healthcheck/status` every 2 seconds

4. **Result Panel** (appears when done):
   - Large **PASS** (green) or **FAIL** (red) or **ERROR** (orange) badge
   - Transcript in a scrollable `<pre>` or `<textarea readonly>`
   - If validation: "Expected: [phrase]" — "Found: Yes/No"
   - Audio player: `<audio controls src="/recordings/{run_id}.mp3">`
   - Call SID, duration, timestamp
   - Error message (if any)

5. **History Table**:
   - Columns: Time, Client, Phone, Status, Transcript (first 80 chars), Duration
   - Loaded from `/api/history` on page load and after each run completes
   - Most recent first
   - Clicking a row could expand to show full details (nice-to-have)

### Frontend JS Behavior (`static/app.js`)

```javascript
// On page load:
// 1. Fetch /api/clients → populate the <select> dropdown
// 2. Fetch /api/history → populate the history table
// 3. Set up form submit handler

// On client select change:
// - Auto-fill phone, user_says, expected_phrase from selected client's defaults

// On form submit:
// 1. POST /api/healthcheck with form data as JSON
// 2. Get back run_id
// 3. Start polling /api/healthcheck/status every 2 seconds
// 4. Update status panel on each poll
// 5. When status is "done" or "error", stop polling, show result panel
// 6. Refresh history table

// Status polling:
// - GET /api/healthcheck/status
// - Response: {run_id, status, result}
// - Update the step indicators based on status string
// - When result is not null, display it
```

---

## 10. Running the Application

### First-time setup:

```bash
# 1. Clone/create the project
mkdir voice-bot-healthcheck && cd voice-bot-healthcheck

# 2. Create virtual environment
python -m venv venv
source venv/bin/activate  # or venv\Scripts\activate on Windows

# 3. Install dependencies
pip install -r requirements.txt

# 4. Copy .env.example to .env and fill in credentials
cp .env.example .env
# Edit .env: set TWILIO_ACCOUNT_SID, TWILIO_AUTH_TOKEN, TWILIO_PHONE_NUMBER,
#            DEEPGRAM_API_KEY, BASE_URL

# 5. Start ngrok (in separate terminal)
ngrok http 5000

# 6. Update BASE_URL in .env with the ngrok URL (e.g., https://xxxx.ngrok-free.app)

# 7. Run the application
python app.py
# Open http://localhost:5000 in your browser
```

### Daily usage:

```bash
# Terminal 1: ngrok
ngrok http 5000

# Terminal 2: app (update BASE_URL in .env if ngrok URL changed)
python app.py

# Open http://localhost:5000
# Select a client, click "Run Health Check", wait ~2 minutes for result
```

---

## 11. Error Handling

Handle these failure modes gracefully (show clear message in UI, never crash the server):

| Scenario | How to Handle |
|----------|---------------|
| Bot doesn't answer | Twilio returns status "no-answer" — show "Bot did not answer" |
| Call fails | Twilio returns status "failed" — show "Call failed" |
| Bot hangs up immediately | Short/empty recording — show "Bot hung up, no response" |
| No recording available | Twilio callback missing — try Twilio Recordings API, then show error |
| Transcription fails | Deepgram error — show "Transcription failed: [error]" |
| Empty transcript | Bot responded but STT returned nothing — show "Empty transcript (bot may have been silent)" |
| Ngrok not running | Twilio can't reach webhook — show "Webhook unreachable, check ngrok" |
| Already running | Second click while running — show "A health check is already running" (HTTP 409) |
| Timeout | Call exceeds max wait — hang up, show "Timeout: call took too long" |

---

## 12. Acceptance Criteria

1. Operator opens `http://localhost:5000` and sees the dashboard
2. Dropdown lists all clients from `config/clients.json`
3. Selecting a client pre-fills the form
4. Clicking "Run Health Check" starts the process and shows real-time status
5. The system calls the bot number, waits ~45 seconds, speaks the user's utterance after silence, waits for bot response, hangs up after 5s silence
6. Recording is transcribed and validated against expected phrase
7. Result shows PASS/FAIL with transcript and audio playback
8. History shows previous runs
9. Errors are displayed clearly without crashing the server
10. No dependency on any external codebase — fully self-contained

---

## 13. Notes for the Developer

- **One Flask app, one port** — webhook routes and UI routes coexist. Only one ngrok tunnel needed.
- **Media Streams require WSS** — ngrok provides HTTPS/WSS automatically. The `/stream` WebSocket endpoint must be reachable via `wss://`.
- **flask-sock vs flask-socketio** — Use `flask-sock`. It works with `app.run()` (threaded mode) without needing gevent or eventlet. Do NOT use flask-socketio (different protocol, not compatible with Twilio Media Streams).
- **Recording timing** — After the call ends, Twilio takes a few seconds to finalize the recording. Wait ~5 seconds before trying to download.
- **gTTS needs internet** — It calls Google Translate TTS. If running offline, use pyttsx3 fallback.
- **pydub needs ffmpeg** — Install ffmpeg and add to PATH. On Windows without ffmpeg, the pyttsx3 fallback handles it.
- **audioop on Python 3.13+** — Install `audioop-lts` which provides the same `audioop` module.
- **Only one health check at a time** — The current design uses a single `_current_run` dict. To support concurrent checks, use a dict keyed by run_id and a thread pool. Start simple.
