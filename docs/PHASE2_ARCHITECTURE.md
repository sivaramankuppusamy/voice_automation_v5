# Phase 2 Architecture — Voice Bot QA Automation

This document explains the Phase 2 implementation of the Voice Bot QA Automation Framework. Phase 2 uses **Twilio Media Streams + WebSocket + VAD (Voice Activity Detection) + real-time TTS playback** for intelligent, silence-aware turn management.

---

## High-Level Flow

```
 1. Load test case JSON           (what the simulated user should say, turn by turn)
 2. Start local Flask webhook     (serves TwiML + WebSocket endpoint via ngrok)
 3. Place outbound call via Twilio (to the bot's phone number)
 4. Twilio fetches TwiML           -> told to open a Media Stream WebSocket back to us
 5. WebSocket streams live audio   <- bot speaks, we listen via VAD
 6. Detect silence (bot finished)  -> play TTS/DTMF of user's scripted reply
 7. Repeat for all turns           (state machine: LISTENING <-> PLAYING)
 8. Call ends                      -> download recording from Twilio
 9. Transcribe recording           (Deepgram or AssemblyAI)
10. QA: compare transcript to expected phrases (substring match)
11. Optional: Gemini AI deep analysis (pronunciation, entities, missing words)
12. Generate HTML + JSON reports
```

---

## Components In Detail

### 1. Test Case Configuration

**Files:** `config/*.json`, `shared/test_case_schema.py`

Each test case is a JSON file defining a multi-turn conversation. Example (`config/apply_loan.json`):

```json
{
  "name": "Personal loan application flow",
  "tags": ["sanity", "regression", "info"],
  "language": "en",
  "description": "User asks about applying for a personal loan.",
  "turns": [
    {
      "user_says": "i want to apply for personal loan, can you help me?",
      "trigger_type": "silence",
      "timeout_seconds": 45,
      "silence_ms": 3000,
      "pause_after_bot_seconds": 60
    },
    {
      "user_says": "online application",
      "trigger_type": "silence",
      "silence_ms": 4000
    }
  ]
}
```

**Key Phase 2 turn fields:**

| Field | Description |
|---|---|
| `trigger_type` | `"silence"` (wait for bot to stop talking) or `"timeout"` (wait N seconds then play) |
| `silence_ms` | Milliseconds of silence required after the bot speaks before the user responds (e.g., 3000 = 3 seconds) |
| `timeout_seconds` | Minimum wait before silence detection starts (gives the bot time to begin speaking) |
| `input_type` | `"tts"` (speak the text) or `"dtmf"` (send keypress tones) |
| `hangup_after_playback_seconds` | End call N seconds after this turn's audio finishes playing |
| `language` | Per-turn TTS language override (e.g., `"es"` for Spanish) |
| `dtmf_pause_ms` | Milliseconds of silence between DTMF digits (only when `input_type` is `"dtmf"`) |

The schema is defined in `shared/test_case_schema.py` with `TestCase` and `Turn` dataclasses.

---

### 2. Test Runner

**File:** `runner/run_test.py`

The orchestrator. When invoked with `--phase2`, it:

1. **Loads the test case** JSON into a `TestCase` object
2. **Starts the Flask webhook** in a background daemon thread (unless `--no-webhook`)
3. **Places an outbound call** via Twilio REST API with `stream=True`, which appends `&mode=stream` to the TwiML URL
4. **Polls call status** every 3 seconds until `completed`, `failed`, etc.
5. Supports **force-hangup** after a calculated timeout (sum of turn waits + buffer)
6. **Downloads the recording** from Twilio (MP3)
7. **Transcribes** via Deepgram or AssemblyAI
8. **QA comparison**: checks if expected bot phrases appear in the transcript
9. **Optional pronunciation check** via Gemini
10. **Generates reports**: per-test HTML, per-test JSON, report data JSON

---

### 3. Telephony Tools

**File:** `mcp_servers/telephony/tools.py`

Wraps all Twilio REST API operations:

| Function | Purpose |
|---|---|
| `place_call()` | Creates an outbound call. In Phase 2, the TwiML URL includes `&mode=stream` so the webhook returns Media Stream TwiML. |
| `get_call_status()` | Polls Twilio for call state (`ringing`, `in-progress`, `completed`, etc.) |
| `hang_up_call()` | Force-terminates the call |
| `get_call_recording()` / `get_recording_file()` | Retrieves the recording URL and downloads the audio file |
| `find_inbound_call()` / `get_child_calls()` | For call transfer verification scenarios |

---

### 4. Webhook Server

**File:** `mcp_servers/telephony/webhook_app.py`

A Flask app exposed via ngrok that Twilio calls back into. Key endpoints:

| Endpoint | Method | Purpose |
|---|---|---|
| `/voice` | GET/POST | When `mode=stream`, returns TwiML that tells Twilio to open a Media Stream WebSocket back to `/stream`. Built by `build_twiml_stream()`. |
| `/stream` | WebSocket | The WebSocket endpoint (via `flask-sock`). Instantiates a `StreamHandler` with the loaded test case and processes all WebSocket messages through it. |
| `/recording_callback` | POST | Twilio posts here when the recording is ready; stores the URL for later retrieval. |
| `/health` | GET | Readiness probe used by the runner before placing the call. |
| `/dtmf` | GET | Returns WAV audio of DTMF tones for given digits. |

---

### 5. TwiML Builder

**File:** `mcp_servers/telephony/twiml.py`

For Phase 2, `build_twiml_stream()` generates TwiML like:

```xml
<Response>
  <Connect>
    <Stream url="wss://your-ngrok.ngrok.io/stream?test_id=apply_loan">
      <Parameter name="test_id" value="apply_loan"/>
      <Parameter name="case_index" value="0"/>
    </Stream>
  </Connect>
</Response>
```

This tells Twilio: "Connect the call audio to a bidirectional WebSocket at our server." Twilio then streams the bot's audio to us in real-time, and we can stream audio back.

---

### 6. Stream Handler — The Core of Phase 2

**File:** `mcp_servers/telephony/stream_handler.py`

This is the **state machine** that manages the real-time conversation. It has two states: `LISTENING` and `PLAYING`.

**How it works:**

- Twilio sends `media` events containing base64-encoded **mulaw 8kHz audio** chunks (the bot's voice).
- The handler computes **RMS energy** of each chunk using `audioop` to determine if the bot is speaking or silent.
- **Per-turn trigger logic:**
  - **`trigger_type: "timeout"`** — After `timeout_seconds` elapse, immediately play the user's response. Simple timer-based.
  - **`trigger_type: "silence"`** — First waits `timeout_seconds` (minimum delay), then monitors audio energy. Once speech is detected (`energy > threshold`), it starts tracking silence. After `silence_ms` of continuous silence, it plays the user's response. This means the system **waits for the bot to finish talking** before responding.
- When it's time to respond, `_build_play_messages()` generates TTS audio (or DTMF tones) for the current turn's `user_says`, chunks it into base64-encoded media messages, and sends them back through the WebSocket with a trailing `mark` event.
- When Twilio echoes the `mark` back, playback is confirmed done, and the handler transitions back to `LISTENING` for the next turn.
- Supports **per-turn hangup**: if `hangup_after_playback_seconds` is set, a background thread waits that many seconds after playback, then terminates the call.

**State transitions:**

```
              silence detected / timeout elapsed
LISTENING ─────────────────────────────────────────► PLAYING
    ▲                                                   │
    │              mark echoed by Twilio                 │
    └───────────────────────────────────────────────────┘
```

---

### 7. TTS Engine for Phase 2

**File:** `mcp_servers/telephony/tts_phase2.py`

Converts the scripted `user_says` text into **mulaw 8kHz mono audio** that Twilio's Media Stream can play back to the bot.

**Pipeline:**

1. **Digit handling**: Numbers like `"16023"` are converted to spoken words (`"one, six, zero, two, three"`) in the test language, with configurable pauses between digits (`PHASE2_DIGIT_PAUSE_MS`).
2. **TTS providers** (tried in order):
   - On Windows: **pyttsx3** first (uses Windows SAPI, no ffmpeg needed), then gTTS+pydub as fallback
   - On Linux/Mac: **gTTS** (Google TTS) + **pydub** (converts MP3 to PCM), then pyttsx3 as fallback
3. **Audio conversion**: PCM 16-bit audio is resampled to 8kHz via linear interpolation, then converted to **G.711 mulaw** using `audioop.lin2ulaw()` — the exact format Twilio Media Streams expects.

---

### 8. STT — Speech-to-Text

**File:** `mcp_servers/stt/tools.py`

After the call completes, the recording is transcribed. Supports two providers (configurable via `STT_PROVIDER` env var):

| Provider | Model | Notes |
|---|---|---|
| **Deepgram** (default) | `nova-3` | Smart formatting. Supports multi-language (`STT_LANGUAGE=multi` for code-switching). |
| **AssemblyAI** | `universal-2` | Alternative provider. |

Both accept a local audio file (downloaded from Twilio) and return a transcript string with word-level timing.

---

### 9. QA Assertions

**File:** `mcp_servers/qa/tools.py`

Substring-based verification:

- **`compare_transcript_to_script()`** — For each turn, checks if the `expected_bot_phrase` appears (case-insensitive) in the full transcript. Also extracts a per-turn `bot_transcript` segment for granular validation.
- **`assert_phrases_present()`** — Checks a list of required phrases and reports which are present/missing.

Turns with empty `expected_bot_phrase` are skipped (no assertion).

---

### 10. Pronunciation / Transcript Validation Agent

**Directory:** `analysis/pronunciation_agent/`

An optional deep analysis layer powered by **Google Gemini** (LLM). Activated with `--pronunciation-check`.

| File | Purpose |
|---|---|
| `analyzer.py` | Orchestrates the analysis. Normalizes expected text (strips SSML, handles `OUTPUT:/INPUT:` mock API format), builds the prompt, calls Gemini, parses the JSON response. |
| `gemini_client.py` | Wraps the `google-genai` SDK. Sends system instruction + user prompt to `gemini-2.0-flash`. Extracts JSON from response (handles markdown fences, trailing commas). Enforces pass criteria: **score >= 70 and no critical issues**. |
| `prompts.py` | Contains the system instruction and prompt templates that tell Gemini how to compare actual vs. expected transcripts. |

**Report includes:**
- A **score** (0–100)
- **Issues** with severity levels (`critical`, `major`, `minor`)
- **Entity checks**: numbers, currency, account names, phone numbers, addresses
- A human-readable **summary**

---

### 11. Batch Runner

**File:** `runner/run_all_tests.py`

Runs all test cases (or a filtered subset) in sequence or parallel:

- **Auto-discovers** all JSON test case files in `config/` and `config/from_transcripts/`
- Supports **tag-based filtering** (`--tags sanity,regression`)
- Supports **parallel execution** (`--parallel --jobs 3`)
- Starts the webhook **once** for the entire suite
- Each test is run as a subprocess calling `runner.run_test`
- Collects all per-test report data and generates a **suite HTML report** (`results/suite_report.html`)

---

### 12. Reporting

**Files:** `runner/html_report.py`, `runner/build_report_from_results.py`

| Output | Description |
|---|---|
| Per-test HTML report | Shows transcript, expected phrases, pass/fail per turn, pronunciation analysis, recording link |
| Per-test JSON | Machine-readable result: `result_{test_id}.json` and `report_data_{test_id}.json` |
| Suite report | Aggregated HTML dashboard for all tests in a run (`results/suite_report.html`) |

---

## Environment Variables

| Variable | Purpose |
|---|---|
| `TWILIO_ACCOUNT_SID` / `TWILIO_AUTH_TOKEN` / `TWILIO_PHONE_NUMBER` | Twilio credentials and caller number |
| `BASE_URL` | Ngrok public URL (e.g., `https://abc123.ngrok.io`) |
| `BOT_PHONE_NUMBER` | Fallback bot number if not in test case JSON |
| `DEEPGRAM_API_KEY` or `ASSEMBLYAI_API_KEY` | STT provider key |
| `STT_PROVIDER` | `deepgram` or `assemblyai` |
| `STT_LANGUAGE` | Language for STT (e.g., `en`, `es`, `multi`) |
| `PHASE2_SILENCE_MS` | Default silence threshold for VAD (default: 800ms) |
| `PHASE2_DIGIT_PAUSE_MS` | Pause between spoken digits (default: 750ms) |
| `GEMINI_API_KEY` | For pronunciation analysis |
| `GEMINI_MODEL` | Gemini model to use (default: `gemini-2.0-flash`) |
| `MOCK_API_ENV` / `MOCK_API_AUTH_TOKEN` | For fetching expected transcripts from a mock API |

---

## How to Run

```bash
# Single test
python -m runner.run_test config/apply_loan.json --phase2 --pronunciation-check

# All tests
python -m runner.run_all_tests --phase2 --pronunciation-check

# Filtered by tag
python -m runner.run_all_tests --phase2 --tags sanity

# Parallel execution
python -m runner.run_all_tests --phase2 --parallel --jobs 3

# Without starting webhook (run it separately)
python -m runner.run_all_tests --phase2 --no-webhook
```

---

## Architecture Diagram

```
┌─────────────┐    HTTP/TwiML     ┌──────────────┐    Phone Call     ┌──────────┐
│  run_test.py │ ──────────────── │  webhook_app  │ ◄───────────────► │  Twilio  │
│  (runner)    │   place_call()   │  (Flask+Sock) │   Media Stream   │  Cloud   │
└──────┬──────┘                   └──────┬───────┘    WebSocket      └────┬─────┘
       │                                 │                                 │
       │                          ┌──────┴───────┐                   ┌────┴─────┐
       │                          │ StreamHandler │ ◄── audio ──────► │ Voice Bot│
       │                          │ (VAD+State)   │ ──  TTS/DTMF ──► │ (IVR)    │
       │                          └──────┬───────┘                   └──────────┘
       │                                 │
       │                          ┌──────┴───────┐
       │                          │ tts_phase2.py │
       │                          │ (gTTS/pyttsx3)│
       │                          └──────────────┘
       │
       ├──► Download Recording ──► STT (Deepgram/AssemblyAI) ──► Transcript
       │
       ├──► QA Tools (substring match per turn)
       │
       ├──► Pronunciation Agent (Gemini LLM) ──► Score + Issues
       │
       └──► HTML + JSON Reports
```

---

## Project Structure

```
test_voice_temp/
├── config/                          # Test case JSON files
│   ├── apply_loan.json
│   ├── check_balance.json
│   ├── check_balance_es.json
│   ├── ...
│   └── from_transcripts/            # Auto-generated test cases from transcripts
├── runner/                          # Test orchestration
│   ├── run_test.py                  # Single test runner
│   ├── run_all_tests.py             # Batch/suite runner
│   ├── html_report.py               # HTML report generation
│   └── build_report_from_results.py # Report builder from saved results
├── mcp_servers/
│   ├── telephony/                   # Twilio integration
│   │   ├── tools.py                 # Twilio REST API wrappers
│   │   ├── webhook_app.py           # Flask webhook + WebSocket server
│   │   ├── stream_handler.py        # VAD state machine (core of Phase 2)
│   │   ├── tts_phase2.py            # Text-to-mulaw-8kHz audio conversion
│   │   └── twiml.py                 # TwiML generation
│   ├── stt/
│   │   └── tools.py                 # Deepgram / AssemblyAI transcription
│   └── qa/
│       └── tools.py                 # Transcript assertion tools
├── analysis/
│   └── pronunciation_agent/         # Gemini-powered transcript validation
│       ├── analyzer.py              # Analysis orchestrator
│       ├── gemini_client.py         # Gemini API client
│       ├── prompts.py               # LLM prompt templates
│       └── run_standalone.py        # Standalone pronunciation analysis
├── shared/
│   ├── test_case_schema.py          # TestCase / Turn dataclasses
│   └── mock_api.py                  # Mock API for expected transcripts
├── results/                         # Output: reports, recordings, transcripts
├── docs/                            # Documentation
└── .env                             # Environment variables (not committed)
```
