# Voice Bot QA Automation

Automated QA for voice bots: place a call, play user prompts (TTS), record the call, transcribe with Deepgram, and compare the transcript to expected bot phrases.

## Architecture (MCP)

The project is structured as **MCP servers** plus a **runner** that orchestrates them:

| Component | Role |
|-----------|------|
| **Telephony (Twilio)** | Place call, TwiML webhook (Say + Pause), get recording |
| **STT (Deepgram)** | Transcribe recording URL or file |
| **QA** | Compare transcript to expected phrases |
| **Runner** | Load test case → place call → wait → transcribe → compare → report |

You can run the MCP servers as separate processes (e.g. for Cursor) or use the runner, which calls the same tool logic in-process.

## Prerequisites

- Python 3.10+
- Twilio account (phone number, Account SID, Auth Token)
- Deepgram API key
- Public URL for webhooks (e.g. [ngrok](https://ngrok.com/) for local dev)

## Setup

1. **Clone / open the project** and create a virtualenv:

   ```bash
   python -m venv .venv
   .venv\Scripts\activate   # Windows
   # or: source .venv/bin/activate  # macOS/Linux
   ```

2. **Install dependencies:**

   ```bash
   pip install -r requirements.txt
   ```

3. **Configure environment:** copy `.env.example` to `.env` and set:

   - `TWILIO_ACCOUNT_SID`, `TWILIO_AUTH_TOKEN`, `TWILIO_PHONE_NUMBER`
   - `BASE_URL` = your public URL (e.g. `https://xxxx.ngrok.io` without trailing slash)
   - **STT:** `DEEPGRAM_API_KEY` (default). To use AssemblyAI instead, set `STT_PROVIDER=assemblyai` and `ASSEMBLYAI_API_KEY`

4. **Expose the webhook:**  
   The runner can start the webhook server for you (see below). If you run the webhook yourself, start it and point ngrok to the same port:

   ```bash
   # Terminal 1: expose port 5000
   ngrok http 5000
   # Set BASE_URL in .env to the ngrok URL (e.g. https://abc123.ngrok.io)
   ```

## Running a test

1. **Start ngrok** (if not already) so `BASE_URL` is reachable:

   ```bash
   ngrok http 5000
   ```

2. **Run the test** (the runner starts the webhook on port 5000 by default):

   ```bash
   python -m runner.run_test
   ```

   Or with a specific test case and options:

   ```bash
   python -m runner.run_test config/sample_test_case.json --test-id sample --timeout 120
   ```

   For **Phase 2** (silence-based turn detection: stream + VAD + TTS), use:

   ```bash
   python -m runner.run_test --phase2
   ```

   Phase 2 requires the webhook to run with WebSocket support (flask-sock). The runner starts it automatically, or run `python -m mcp_servers.telephony.webhook_app` yourself. Optional: set `PHASE2_SILENCE_MS=800` (default) or `1200` in `.env` to tune how long silence must last before playing the next user line.

   If the webhook is already running elsewhere (e.g. you started it manually), use:

   ```bash
   python -m runner.run_test --no-webhook
   ```

   **If ngrok shows 502 for /voice:** Start the webhook in a separate terminal so it stays in the foreground, then run the test with `--no-webhook`:

   ```bash
   # Terminal 1
   ngrok http 5000
   # Terminal 2 (set BASE_URL in .env to your ngrok URL first)
   python -m mcp_servers.telephony.webhook_app
   # Terminal 3
   python -m runner.run_test --no-webhook
   ```

   The runner will wait until the webhook responds to `/voice` before placing the call. If the webhook fails to start (e.g. port in use), you’ll see an error and a suggestion to run the webhook separately.

3. **Interpret the output:**  
   The script places an outbound call from your Twilio number to the bot number in the test case, plays each user line (Twilio TTS), waits the configured pause, then hangs up. After the call it fetches the recording, transcribes with Deepgram, and prints a QA report (expected phrases found or missing). An **HTML report** is written to `results/report.html` and `results/report_{test_id}.html` with the overall result, score, pass %, turn-by-turn results, full transcript, and links to the recording. Open the HTML file in a browser to view the test suite results.

4. **Pronunciation/transcript validation (optional):**  
   Add `--pronunciation-check` to compare the transcript to the expected script using Gemini. It reports missing/wrong words and entity issues (numbers, currency pronunciation, account names, phone, address). Requires `google-generativeai` (`pip install -r requirements.txt`) and `GEMINI_API_KEY` in `.env`. Report is saved to `results/pronunciation_report_{test_id}.json`. When used, the test run fails (exit code 1) if either the substring QA or the pronunciation validation fails.

   ```bash
   python -m runner.run_test config/sample_test_case.json --pronunciation-check
   ```

   To run validation on an existing transcript without placing a new call:

   ```bash
   python -m analysis.pronunciation_agent.run_standalone results/transcript_sample.txt config/sample_test_case.json
   ```

## Test case format

See `config/sample_test_case.json`:

- `name`: Test name
- `bot_phone_number`: Number to call (your voice bot)
- `expected_full_transcript`: (optional) Complete expected bot transcript for the whole conversation (all turns in one string). Used by pronunciation/transcript validation when set; otherwise per-turn `expected_bot_phrase` is used.
- `turns`: List of turns; each has:
  - `user_says`: Text played as the “user” (TTS)
  - `expected_bot_phrase`: Substring that must appear in the transcript (case-insensitive)
  - `pause_after_bot_seconds`: Used for Phase 1 `<Pause>` and as timeout when `trigger_type` is `"timeout"` (if `timeout_seconds` is omitted)
  - **When to play user input (Phase 2, configurable per turn):**
    - `trigger_type`: `"timeout"` (default) or `"silence"`
    - **timeout**: play user text after a fixed delay. Set `timeout_seconds` (or rely on `pause_after_bot_seconds`).
    - **silence**: play user text after the bot has been silent for N ms. Set `silence_ms` (e.g. `1200`).
  - **Language (optional):** Put the text in the target language in `user_says` (e.g. Spanish: "Quiero ver mi saldo"). Set `language` at test case level (e.g. `"language": "es"`) or per turn so TTS speaks in that language. Twilio and Phase 2 TTS support e.g. `en`, `es`, `es-ES`, `es-MX`.
  - **DTMF (optional):** To send keypress tones instead of speech, set `"input_type": "dtmf"` and put digits in `user_says` (e.g. `"16023"` or `"1 6 0 2 3"`). Only `0-9`, `*`, `#` are sent. Use `dtmf_pause_ms` (e.g. `300`) to add a break between keypresses so keys aren’t sent continuously. Default pause is 300 ms.

The webhook loads test cases from the `config/` directory. The `test_id` in the TwiML URL (e.g. `?test_id=sample`) is used to find a file: `config/{test_id}.json` or `config/{test_id}_test_case.json`. So `test_id=sample` loads `config/sample_test_case.json`.

## Phase 2 (stream + VAD)

Phase 2 uses Twilio Media Streams: the call audio is streamed to our server over WebSocket. **When to play each user line is configurable per turn** in the test case:
- **`trigger_type: "timeout"`**: play user text after a fixed delay (`timeout_seconds` or `pause_after_bot_seconds`) from the previous user playback or from call start.
- **`trigger_type: "silence"`**: play user text after the bot has been silent for `silence_ms` milliseconds (VAD on inbound audio).

**No user recording is required.** Each `user_says` in the test case is **text that is played as speech** (TTS). The system converts that text to audio (using gTTS+pydub when ffmpeg is available, or **pyttsx3** on Windows when it is not) and sends it over the stream.

- **DTMF in Phase 2:** Set `"input_type": "dtmf"` on a turn to send touch-tone audio over the stream. For the turn that sends DTMF, use `trigger_type: "timeout"` with `timeout_seconds` so the DTMF is sent after a fixed delay (e.g. after the bot finishes prompting). If you use `trigger_type: "silence"`, the DTMF is sent only after the bot is silent for `silence_ms` ms, which may never happen if the bot keeps repeating.
- **Dependencies:** `flask-sock`, `gtts`, `pydub`, `pyttsx3`. On Windows without ffmpeg, **pyttsx3** is used automatically (no ffmpeg needed). For gTTS+pydub, install **ffmpeg** (e.g. `choco install ffmpeg` on Windows).
- **Run:** `python -m runner.run_test --phase2`. Ensure `BASE_URL` is your ngrok URL (wss:// is used for the stream).
- **Tuning:** `PHASE2_SILENCE_MS` (default 800), or adjust `energy_threshold` in `stream_handler.py` if VAD is too sensitive or not sensitive enough.

## Running MCP servers standalone

Each server can be run as an MCP process (e.g. for Cursor):

```bash
# Telephony
python -m mcp_servers.telephony.server

# STT
python -m mcp_servers.stt.server

# QA
python -m mcp_servers.qa.server
```

Configure your MCP client with stdio transport and the appropriate `command` and `args` (e.g. `python`, `-m`, `mcp_servers.telephony.server`). Ensure `.env` is loaded (e.g. via `env` in the MCP config or by running from the project root).

## Running the webhook only

To run just the Twilio webhook (e.g. behind ngrok):

```bash
python -m mcp_servers.telephony.webhook_app
```

Defaults to port 5000; override with `PORT=3000` if needed.

## Generate a test case from a transcript file

If you have a transcript in OUTPUT/INPUT format (e.g. `results/test.txt`), you can generate a test case JSON like `sample_test_case.json`:

```bash
python -m scripts.build_test_case_from_transcript results/test.txt --name "Transaction history flow"
```

Output is written to **`config/from_transcripts/<filename>_test_case.json`** (e.g. `config/from_transcripts/test_test_case.json`). The webhook loads test cases from `config/` and then `config/from_transcripts/`, so you can run the generated test with:

```bash
python -m runner.run_test config/from_transcripts/test_test_case.json --phase2
```

See `config/from_transcripts/README.md` for options (`--out-dir`, `--bot-phone`, `--language`).

## Run all test cases

To run every test case in `config/` and `config/from_transcripts/` in sequence (one webhook for the whole run):

```bash
python -m runner.run_all_tests --phase2
```

With pronunciation check:

```bash
python -m runner.run_all_tests --phase2 --pronunciation-check
```

The script discovers all JSON files that look like test cases (have `name`, `turns`, `bot_phone_number`), runs each via `run_test`, then prints a summary (passed/failed per test). Use `--no-webhook` if the webhook is already running elsewhere.

**Parallel runs:** The framework supports running test cases in parallel. Use `--parallel` and optionally `--jobs N`:

```bash
python -m runner.run_all_tests --parallel --jobs 3
python -m runner.run_all_tests --parallel -j 4 --phase2
```

One shared webhook serves all concurrent calls; each request is keyed by `test_id` (TwiML) or `call_sid` (recordings). Each runner process uses its own `call_sid` and writes to distinct result files (`result_{test_id}.json`, etc.), so there is no shared mutable state between runs. Keep `--jobs` modest (e.g. 3–5) to avoid overloading the bot or Twilio if many tests use the same number.

## Regenerate report from existing results

To (re)generate HTML report(s) from previously saved result files **without placing a new call**:

```bash
# Regenerate all reports from result_*.json (and pronunciation_report_*.json if present) in results/
python -m runner.build_report_from_results

# Single test
python -m runner.build_report_from_results --test-id check_balance

# Custom results directory
python -m runner.build_report_from_results --results-dir path/to/results

# Always write a suite report to report.html when multiple tests exist
python -m runner.build_report_from_results --suite
```

The script reads `results/result_<test_id>.json` and, when present, `results/pronunciation_report_<test_id>.json`. If `results/report_data_<test_id>.json` exists (written by a recent run), it is used so the report includes mode, STT provider, etc. Otherwise the report is built from the result and pronunciation JSONs. It writes `results/report_<test_id>.html` for each test and `results/report.html` (single-test report or suite summary).

## Project layout

```
config/                 # Test case JSON files
  from_transcripts/     # Generated test cases (from scripts.build_test_case_from_transcript)
scripts/
  build_test_case_from_transcript.py  # Build test case JSON from OUTPUT/INPUT transcript
analysis/
  pronunciation_agent/  # Compare transcript to expected (Gemini): missing/wrong words, entity checks
mcp_servers/
  telephony/            # Twilio: place_call, get_call_status, get_call_recording, TwiML webhook
  stt/                  # Deepgram: transcribe_audio_url, transcribe_audio_file
  qa/                   # compare_transcript_to_script, assert_phrases_present
runner/
  run_test.py           # Orchestrator: load test → call → record → transcribe → compare
  run_all_tests.py      # Run all test cases in config/ and config/from_transcripts/
  build_report_from_results.py  # Regenerate HTML report(s) from existing result_*.json
shared/
  test_case_schema.py   # TestCase, Turn types
```

See `PLAN.md` for the full design and Phase 2 (silence-based turn detection with Stream + VAD).
