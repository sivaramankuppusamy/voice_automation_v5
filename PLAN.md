# Voice Bot QA Automation – Implementation Plan

## Goals (from discussion)

1. **Multi-turn conversation**: Place call to bot → listen to bot → wait for configurable silence → play user input (TTS) → repeat.
2. **STT**: Use **Deepgram** on call audio for transcript (better than local Vosk/Whisper on telephony).
3. **User input**: Prefer **Twilio built-in TTS** where possible; for stream-based flow we need TTS-as-audio (see below).
4. **QA**: Compare transcript to expected script; optional pronunciation scoring later.
5. **MCP server architecture**: The project is structured as **MCP servers** that expose tools; the test runner (or any MCP client) orchestrates by calling those tools.

---

## MCP Server Architecture

The project follows **Model Context Protocol (MCP)**:

- **Three MCP servers**, each exposing **tools** that the runner (or any MCP client) can call.
- The **test runner** is an MCP client: it invokes tools in sequence to run a test (place call → wait for recording → transcribe → compare).
- Cursor or other MCP clients can also call the same tools for ad-hoc use (e.g. “transcribe this recording”, “place a call”).

### Server 1: Telephony (Twilio)

| Tool | Purpose |
|------|--------|
| `place_call` | Start outbound call to bot number; optional test_case_id so TwiML uses the right script. Returns `call_sid`. |
| `get_call_status` | Given `call_sid`, return status (queued, ringing, in-progress, completed, etc.). |
| `get_call_recording` | Given `call_sid`, return recording URL (or null if not ready). Used after call completes. |
| `get_twiml_url` | Return the public URL for the TwiML webhook (e.g. `{BASE_URL}/voice?test_id=...`). |

**Implementation**: MCP server process that wraps Twilio REST API and (optionally) hosts or references the webhook app that serves TwiML and recording callback. The webhook app can be the same process or a separate HTTP server; the MCP server exposes the *control* tools (place_call, get_call_status, get_call_recording).

### Server 2: STT (Deepgram)

| Tool | Purpose |
|------|--------|
| `transcribe_audio_url` | Send a recording URL (e.g. from Twilio) to Deepgram; return full transcript and optional word-level data. |
| `transcribe_audio_file` | Send a local file path or bytes; return transcript. |

**Implementation**: MCP server that wraps Deepgram API (REST or SDK). One server, two tools.

### Server 3: QA (Assertions)

| Tool | Purpose |
|------|--------|
| `compare_transcript_to_script` | Given full transcript and expected bot phrases (from test case), return pass/fail and which phrases matched or failed. |
| `assert_phrases_present` | Given transcript and a list of required phrases (substring or fuzzy), return which are present/missing. |

**Implementation**: MCP server with pure logic (no external API); takes transcript + expected script, returns structured result.

### How the runner uses the servers

1. **Runner** (MCP client) loads test case (e.g. `config/sample_test_case.json`).
2. Calls **Telephony** `place_call(bot_number, twiml_url_with_test_id)`.
3. Polls **Telephony** `get_call_status(call_sid)` until status is `completed` (or timeout).
4. Calls **Telephony** `get_call_recording(call_sid)` to get recording URL.
5. Calls **STT** `transcribe_audio_url(recording_url)` → transcript.
6. Calls **QA** `compare_transcript_to_script(transcript, expected_bot_phrases)` → pass/fail report.
7. Prints or returns the report.

### MCP transport and layout

- Each server can be a **separate process** (e.g. stdio or SSE transport) so Cursor can run them as MCP servers.
- **Single-repo layout**: one repo with multiple server entrypoints (e.g. `python -m mcp_telephony`, `python -m mcp_stt`, `python -m mcp_qa`), or a single process that runs all three (simpler for local testing).
- **Config**: Cursor’s MCP config (e.g. in settings or `mcp.json`) points to these servers so they appear as tools in the IDE when needed.

---

## Important constraint: Stream vs TwiML Say

- **Twilio Media Streams**: To do **real-time silence detection** we must receive live audio. That means using `<Connect><Stream url="wss://..."/>` so our server gets the audio stream. In this mode we **send** audio by writing **mulaw 8 kHz** over the WebSocket. TwiML `<Say>` is **not** in the path—we cannot use it for “user” speech while in Stream mode.
- **Twilio TwiML only (no stream)**: We can use `<Say>` for user input, but we do **not** get a live audio stream, so we cannot do silence-based turn detection—only **fixed delays** (e.g. `<Pause length="8"/>` then `<Say>...</Say>`).

So we have two implementation paths:

| Approach | Silence-based turn detection | User input method |
|----------|------------------------------|-------------------|
| **A. Stream** | Yes (VAD on our server) | TTS API → mulaw 8 kHz → send over WebSocket (not TwiML Say) |
| **B. TwiML only** | No (fixed Pause only) | TwiML `<Say>` (Twilio built-in TTS) |

**Recommendation**: Implement **Approach B first** (TwiML + fixed delays) so we can validate end-to-end with Twilio TTS and a sample multi-turn test. Then add **Approach A** (Stream + VAD + TTS-as-audio) for real silence-based turn detection.

---

## Phase 1: MVP – TwiML + fixed delays (get something working)

### 1.1 High-level flow

1. **Test case**: List of turns, e.g.  
   `[{ "bot": "Welcome. How can I help?", "user": "I want to check my balance" }, { "bot": "Your balance is 100 dollars.", "user": "Thank you" }]`
2. **Orchestrator** (script or small app):
   - Create outbound call via Twilio REST (From=our number, To=bot number, Url=our TwiML endpoint).
   - Twilio requests our URL when the call connects; we return TwiML that:
     - Dials the bot (or the call is already to the bot—see 1.2).
   - Actually: when we **create** the call (REST) with To=bot number, the “call” is our number → bot. When bot answers, Twilio requests our `Url`. So we return TwiML that **controls** the call. We can return `<Say>user message 1</Say><Pause length="12"/><Say>user message 2</Say><Pause length="12"/><Hangup/>`. That way we speak, wait 12 s (listening to bot), speak again, wait, hang up. No Dial needed in TwiML if the call was already created to the bot.
3. **Recording**: Enable call recording (e.g. `Record=true` or use Twilio’s recording on the call) so we get a recording URL.
4. **After call**: Fetch recording, send to **Deepgram** (file or URL), get transcript.
5. **QA**: Compare transcript to expected bot utterances (and optionally user); report pass/fail.

So Phase 1 flow:

- REST Create Call (To=bot, From=our number, Url=our_twiml_url, StatusCallback=optional).
- Our TwiML: for each turn in order: `<Say>user text</Say><Pause length="N"/>` (N = seconds we assume bot needs to finish), then `<Hangup/>`.
- We need to **estimate** N per turn (e.g. 8–15 s) so the bot has time to finish before we send the next user line.

### 1.2 Twilio call setup (Phase 1)

- **Our number**: One Twilio number (buy or use trial) as caller ID.
- **Bot**: Bot’s phone number (or Twilio number that runs the bot).
- **Our TwiML URL**: Must be publicly reachable (ngrok for local dev).
- **Recording**: Use Twilio’s call recording (e.g. `record="record-from-answer"` and `recordingStatusCallback` to get the file URL when done).

### 1.3 Project structure (Phase 1) – MCP server layout

```
test_voice_temp/
├── PLAN.md
├── README.md
├── .env.example               # TWILIO_*, DEEPGRAM_*, BASE_URL, etc.
├── requirements.txt           # Python deps (mcp, twilio, deepgram, flask/fastapi, etc.)
├── config/
│   └── sample_test_case.json  # Multi-turn test case(s)
│
├── mcp_servers/               # MCP server implementations
│   ├── telephony/             # MCP server: Twilio (place_call, get_call_status, get_call_recording)
│   │   ├── server.py          # MCP server entrypoint; registers tools
│   │   ├── tools.py           # Tool handlers (place_call, get_call_status, get_call_recording)
│   │   ├── twiml.py           # Build TwiML (Say + Pause) from test case
│   │   └── webhook_app.py     # HTTP app: /voice (TwiML), /recording_callback (store recording URL)
│   │
│   ├── stt/                   # MCP server: Deepgram (transcribe_audio_url, transcribe_audio_file)
│   │   ├── server.py          # MCP server entrypoint; registers tools
│   │   └── tools.py           # Tool handlers calling Deepgram API
│   │
│   └── qa/                    # MCP server: QA (compare_transcript_to_script, assert_phrases_present)
│       ├── server.py          # MCP server entrypoint; registers tools
│       └── tools.py           # Tool handlers (compare, assert)
│
├── runner/                    # MCP client – orchestrates tools to run a test
│   └── run_test.py            # Load test case; call telephony → stt → qa tools; print report
│
└── shared/                    # Shared types/config (optional)
    └── test_case_schema.py    # Test case structure / validation
```

- **Telephony server**: Runs the MCP server (stdio or SSE). The webhook app (TwiML + recording callback) can be the same process (e.g. Flask in a thread) or a separate HTTP server; the MCP tools use Twilio REST and the stored recording URL from the callback.
- **STT server**: MCP server that exposes `transcribe_audio_url` and `transcribe_audio_file`.
- **QA server**: MCP server that exposes `compare_transcript_to_script` and `assert_phrases_present`.
- **Runner**: Connects to the three MCP servers (or calls the same Python functions if running in-process for simplicity) and runs the flow: place_call → wait → get_recording → transcribe → compare → report.

### 1.4 Sample multi-turn test case

**File**: `config/sample_test_case.json`

- **Bot number**: The number we call (the voice bot).
- **Turns**: Array of `{ "user_says": "…", "expected_bot_phrase": "…", "pause_after_bot_seconds": 10 }`.
- **Notes**: `pause_after_bot_seconds` is the fixed delay we use in TwiML after we play the user line, to let the bot respond before we play the next user line (or hang up).

Example:

```json
{
  "name": "Sample balance check",
  "bot_phone_number": "+15551234567",
  "turns": [
    {
      "user_says": "Hello",
      "expected_bot_phrase": "Welcome. How can I help you?",
      "pause_after_bot_seconds": 8
    },
    {
      "user_says": "I want to check my account balance",
      "expected_bot_phrase": "Your balance is",
      "pause_after_bot_seconds": 10
    },
    {
      "user_says": "Thank you, goodbye",
      "expected_bot_phrase": "Goodbye",
      "pause_after_bot_seconds": 5
    }
  ]
}
```

QA can do fuzzy or substring match (e.g. “Your balance is” in transcript) so we don’t depend on exact wording.

### 1.5 Implementation order (Phase 1) – MCP-first

1. **Shared**
   - Test case schema and sample `config/sample_test_case.json`.
2. **MCP server: Telephony**
   - TwiML builder (Say + Pause from test case); webhook app (`/voice`, `/recording_callback`); MCP server with tools `place_call`, `get_call_status`, `get_call_recording`.
3. **MCP server: STT**
   - Deepgram client; MCP server with tools `transcribe_audio_url`, `transcribe_audio_file`.
4. **MCP server: QA**
   - Compare logic (transcript vs expected phrases); MCP server with tools `compare_transcript_to_script`, `assert_phrases_present`.
5. **Runner**
   - MCP client (or in-process calls to the same tool logic): load test case → place_call → wait for completed → get_recording → transcribe → compare → report.
6. **Integration**
   - Wire BASE_URL, recording callback URL; run one end-to-end multi-turn test.

### 1.6 Getting TwiML per test case

- Option A: Single TwiML URL with query param, e.g. `https://our-server/voice?test_id=sample_balance`. Server loads `config/sample_test_case.json` (or by id), builds TwiML for that test, returns it.
- Option B: Generate TwiML at “run_test” time and host it (e.g. unique URL per run). Simpler for MVP: Option A with one test case is enough.

---

## Phase 2 (later): Silence-based turn detection (Stream + VAD)

1. **Twilio**: Return `<Connect><Stream url="wss://our-server/stream"/>` when the call connects (instead of only Say/Pause). Implement WebSocket server that receives Twilio media stream (mulaw 8 kHz).
2. **VAD**: On the received stream, run silence detection (e.g. energy-based: below threshold for N ms). Configurable silence duration (e.g. 800 ms or 1200 ms).
3. **State machine**: States: “listening_for_bot” → (silence detected for N ms) → “play_user_input” → send user utterance as audio → “listening_for_bot” → …
4. **User audio**: Use a TTS API (e.g. Google Cloud TTS, or Twilio’s API if we can get audio out) to generate the next “user” line, convert to mulaw 8 kHz, send over the same WebSocket.
5. **Recording**: Twilio can still record the call; we use that recording for Deepgram + QA as in Phase 1.

This keeps Phase 1 intact and adds a second path (Stream-based) for tests that need real silence detection.

### Phase 2 implementation steps

| Step | What | Where |
|------|------|--------|
| 1 | Add deps: flask-sockets, gevent, gevent-websocket, gtts, pydub | requirements.txt |
| 2 | TwiML for stream: `<Connect><Stream url="wss://.../stream?test_id=..."/>` | twiml.py |
| 3 | `/voice?mode=stream&test_id=...` returns stream TwiML | webhook_app.py |
| 4 | WebSocket `/stream`: receive connected/start/media/stop; send media (mulaw) | webhook_app.py + stream_handler.py |
| 5 | VAD: energy-based on inbound media; configurable silence_ms and threshold | stream_handler.py |
| 6 | State machine: LISTENING → (silence N ms) → PLAYING → (send TTS, wait mark) → LISTENING | stream_handler.py |
| 7 | TTS: text → mp3 (gTTS) → 8 kHz mono PCM → mulaw; send in chunks | tts_phase2.py |
| 8 | Runner: `--phase2` uses URL with `mode=stream`; rest unchanged (record, STT, QA) | run_test.py |
| 9 | Run webhook with gevent WSGI + WebSocketHandler so `/stream` works | webhook_app.py __main__ and runner |

---

## Preserving Phase 1 before starting Phase 2

Before changing code for Phase 2, keep a separate copy of the working Phase 1 so you can always run or revert to it.

### Option A: Git (recommended)

1. **Initialize and first commit** (from project root):
   ```bash
   git init
   git add .
   git commit -m "Phase 1 complete: TwiML + recording + Deepgram + QA"
   ```
2. **Tag the working state** so you can return to it anytime:
   ```bash
   git tag phase1-mvp-working
   ```
3. **Create a branch for Phase 2** and do all Stream/VAD work there:
   ```bash
   git checkout -b phase2-stream-vad
   ```
   - To return to Phase 1: `git checkout main` (or the commit before the branch).
   - To restore Phase 1 from the tag: `git checkout phase1-mvp-working` (detached HEAD) or `git checkout -b phase1 phase1-mvp-working`.

A `.gitignore` is in the repo so `.env`, `.venv`, and logs are not committed.

### Option B: Folder copy (no Git)

1. Copy the entire project folder to a new name, e.g.:
   - `test_voice_temp` → `test_voice_temp_phase1_backup`
2. Do Phase 2 work in the **original** folder (`test_voice_temp`).
3. The backup folder stays unchanged; run Phase 1 from there whenever you need the known-good version.

Use Option A if you want history and branches; use Option B if you prefer a one-time snapshot with no Git.

---

## What we need before coding

- [ ] **Twilio account**: Trial or paid; one phone number; bot’s number to call.
- [ ] **Deepgram API key**: For STT (recording URL or file).
- [ ] **Public URL** for Twilio webhooks (e.g. ngrok for local: `BASE_URL=https://xxx.ngrok.io`).
- [ ] **Bot**: A live voice bot (or test bot) that we can call and that responds to the sample script (e.g. “Hello” → “Welcome…”, “I want to check balance” → “Your balance is…”).

---

## Summary

| Item | Choice |
|------|--------|
| **Architecture** | **MCP servers**: Telephony (Twilio), STT (Deepgram), QA (compare). Runner is MCP client. |
| Turn detection (MVP) | Fixed `<Pause>` in TwiML (no stream) |
| User input (MVP) | Twilio built-in TTS via `<Say>` |
| STT | Deepgram (recording URL or file after call) |
| QA | Compare Deepgram transcript to expected bot phrases |
| Recording | Twilio call recording → URL → Deepgram |
| Next step | Implement Phase 1 with MCP layout: three servers under `mcp_servers/`, runner under `runner/`, then run one sample multi-turn test. |

**Cursor MCP config**: To use the servers from Cursor, add entries in MCP settings pointing to each server (e.g. `python -m mcp_servers.telephony.server` with stdio transport). The runner can use the same tool logic in-process or connect as an MCP client.
