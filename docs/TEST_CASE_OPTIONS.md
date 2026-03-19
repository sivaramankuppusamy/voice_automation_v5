# Test Case Options Reference

All keywords you can use in test case JSON files (`config/*.json`). Options are either **test-level** (top-level in the JSON) or **per-turn** (inside each object in `turns`).

You can put **one test case per file** (single JSON with `name`, `turns`, etc.) or **multiple test cases in one file** (suite) by using a top-level **`test_cases`** array. Each item in `test_cases` is a full test case (same schema as a single file). Use a suite to group related scenarios (e.g. different transfer destinations) in one JSON.

---

## Multiple test cases in one file (suite)

Use a top-level **`test_cases`** array to define several test cases in a single JSON file. Each element has the same structure as a single test case (`name`, `bot_phone_number`, `turns`, etc.).

- **Discovery:** `run_all_tests` treats the file as one suite and runs each case separately (test_id becomes `filename_0`, `filename_1`, …).
- **Single run:** Use `run_test path/to/file.json --test-id mytest_0 --case-index 0` to run the first case only.
- **Webhook:** When a call is placed for a suite case, the runner passes `case_index` so the webhook and stream handler load the correct case.

**Example (transfer to different numbers by user input):** Each case can set `bot_phone_number` or rely on `BOT_PHONE_NUMBER` in `.env`.

```json
{
  "test_cases": [
    {
      "name": "Call Transfer to Loans",
      "bot_phone_number": "+12135218702",
      "expected_transfer_to": "+13163132809",
      "turns": [
        {
          "user_says": "Credit card loan department",
          "trigger_type": "silence",
          "timeout_seconds": 45,
          "silence_ms": 3000,
          "hangup_after_playback_seconds": 20
        }
      ]
    },
    {
      "name": "Call Transfer to Support",
      "bot_phone_number": "+12135218702",
      "expected_transfer_to": "+15551234567",
      "turns": [
        {
          "user_says": "Customer support",
          "trigger_type": "silence",
          "timeout_seconds": 45,
          "silence_ms": 3000,
          "hangup_after_playback_seconds": 20
        }
      ]
    }
  ]
}
```

If the file is `config/call_transfer.json`, running all tests will execute both cases as `call_transfer_0` and `call_transfer_1`.

---

## Test-level options (top-level)

| Keyword | Type | Required | Purpose | When to use |
|--------|------|----------|---------|-------------|
| **`name`** | string | Yes | Display name of the test case. | Every test; shown in reports and logs. |
| **`bot_phone_number`** | string | Yes* | Phone number to call (E.164). | Every test. Can be overridden by env `BOT_PHONE_NUMBER`. |
| **`turns`** | array | Yes | List of conversation turns (see per-turn options below). | Every test; order matters. |
| **`language`** | string | No | Default language for TTS (e.g. `"en"`, `"es"`). Default: `"en"`. | When user phrases are in a specific language; can be overridden per turn. |
| **`description`** | string | No | Short description of what the test covers. | Shown in HTML reports (single and suite); helps readers understand the test. |
| **`expected_full_transcript`** | string | No | Full expected bot transcript for the whole conversation. | When you have one complete expected script; used for QA and pronunciation/LLM comparison. If unset, per-turn `expected_bot_phrase` is used. |
| **`force_hangup_seconds`** | number | No | Force-hangup the call N seconds after the **estimated** time when the last user input is triggered (see “Force-hangup timing” below). | When the bot doesn’t hang up (e.g. transfer, hold); avoids long waits. |
| **`expected_transfer_to`** | string | No | Expected transfer destination phone number (E.164). | When the test expects a transfer; runner checks Twilio child call and reports PASS/FAIL. |

---

## Per-turn options (inside each item in `turns`)

| Keyword | Type | Required | Purpose | When to use |
|--------|------|----------|---------|-------------|
| **`user_says`** | string | Yes | What the “user” says this turn: either spoken (TTS) or digits (DTMF). | Every turn. |
| **`expected_bot_phrase`** | string | No | Phrase(s) you expect the bot to have said before or around this turn. | When you want phrase-based QA (turn N: bot should contain this text). Empty = no assertion for this turn. |
| **`trigger_type`** | `"timeout"` \| `"silence"` | No | How to decide when to play `user_says`. Default: `"timeout"`. | See below. |
| **`timeout_seconds`** | number | No | Used differently by trigger type (see below). | Set explicitly when you don’t want the default from `pause_after_bot_seconds`. |
| **`pause_after_bot_seconds`** | number | No | Default: `10`. Fallback when `timeout_seconds` is not set; also used by Phase 1 TwiML `<Pause>`. | When you’re okay with a single default wait; or for Phase 1 pause length. |
| **`silence_ms`** | number | No | Milliseconds of silence required (only when `trigger_type` is `"silence"`). Default: `800`. | When using `trigger_type: "silence"` to wait for the bot to stop talking before playing user. |
| **`language`** | string | No | TTS language for this turn’s `user_says`. Overrides test-level `language`. | Mixed-language tests (e.g. one turn in English, one in Spanish). |
| **`input_type`** | `"tts"` \| `"dtmf"` | No | How to play `user_says`: speech (TTS) or keypad digits. Default: `"tts"`. | Use `"dtmf"` for menu navigation (e.g. “press 1”), or when you want digits sent as tones. |
| **`dtmf_pause_ms`** | number | No | Pause between DTMF keypresses in ms. Default: `300`. Only when `input_type` is `"dtmf"`. | When DTMF is too fast or too slow for the bot. |
| **`hangup_after_playback_seconds`** | number | No | **Phase 2 only.** End the call N seconds after this turn’s `user_says` playback completes (Twilio mark). | When you want the call to end a fixed time after a specific turn’s user input is played (e.g. after transfer request). If any turn sets this, test-level `force_hangup_seconds` is not used for that run. |

---

## Trigger types and timing (Phase 2 stream)

**`trigger_type: "timeout"`** (default)

- **When:** Wait a fixed time from “start of this turn” (stream start for turn 0, or after the previous turn’s playback mark), then play `user_says`.
- **Timing:** `timeout_seconds` (or, if unset, `pause_after_bot_seconds`) = seconds to wait.
- **Use when:** You want “wait N seconds, then say/play X” (e.g. user speaks after 45 s).

**`trigger_type: "silence"`**

- **When:** After (optionally) an initial delay, wait for the bot to speak and then for a period of silence, then play `user_says`.
- **Timing:**
  - **Initial delay:** `timeout_seconds` (or `pause_after_bot_seconds`) = minimum seconds to wait before starting to listen for silence. Omit or set to `0` for “no delay”.
  - **Silence:** `silence_ms` = required milliseconds of silence (on inbound audio) after speech before playing.
- **Use when:** You want “wait for the bot to finish (silence), then say/play X”. Add `timeout_seconds` when you also want “wait at least N seconds first, then wait for silence, then play”.

**Examples**

- Wait 45 s then play: `"trigger_type": "timeout", "timeout_seconds": 45`
- Wait for 6 s silence then play: `"trigger_type": "silence", "silence_ms": 6000`
- Wait 45 s, then wait for 6 s silence, then play: `"trigger_type": "silence", "timeout_seconds": 45, "silence_ms": 6000`

---

## Phase 1 (TwiML) vs Phase 2 (stream)

- **Phase 1:** Uses `<Pause length="N"/>` per turn; N comes from `get_timeout_seconds()` (`timeout_seconds` or `pause_after_bot_seconds`). No silence detection; `trigger_type` and `silence_ms` don’t affect Phase 1.
- **Phase 2:** Uses `trigger_type`, `timeout_seconds`/`pause_after_bot_seconds`, and `silence_ms` in the stream handler as described above.

---

## Force-hangup timing

**Two mechanisms:**

1. **Per-turn hangup after playback** (Phase 2 only): If any turn sets `hangup_after_playback_seconds`, the **webhook** ends the call N seconds after that turn’s `user_says` playback completes (when Twilio sends the “mark” for that turn). For that run, test-level `force_hangup_seconds` is **not** used, so only one timer runs.
2. **Test-level force hangup:** If no turn sets `hangup_after_playback_seconds`, the runner uses `force_hangup_seconds` as below.

**When does the test-level force-hangup timer start?**

The runner computes an **estimated** “last user input time” from call start, then hangs up at that time **plus** `force_hangup_seconds`.

- **Per turn:** the “trigger time” for that turn is estimated as:
  - **`trigger_type: "timeout"`:** `timeout_seconds` (or `pause_after_bot_seconds`).
  - **`trigger_type: "silence"`:** `timeout_seconds` (initial delay) + `silence_ms / 1000` (silence wait). A small buffer (~5s) is added for TTS/DTMF playback.
- **Total:** sum of these trigger times over all turns, then **+ force_hangup_seconds** = hangup time from call start.

**Example (test-level):** One turn with `timeout_seconds: 45`, `silence_ms: 6000`, `force_hangup_seconds: 15`.

- User input is triggered at ~45s + 6s = **51s** (then playback runs).
- Estimated “last user input” time ≈ 51s + 5s buffer = **56s**.
- Hangup at 56s + 15s = **71s** from call start → the bot has about **15 seconds** after the user input is played before we force-hangup.

If the runner did *not* add the silence and buffer, hangup would be 45 + 15 = **60s**, i.e. only ~9s after the user speaks, which is usually too early for transfer tests.

---

## Expected transcript sources

- **Inline:** Set `expected_full_transcript` in the JSON (full bot script as one string).
- **Mock API:** Set env `MOCK_API_ENV` and `MOCK_API_AUTH_TOKEN`; the runner will call the mock API with the test’s `user_says` (as `actions`) and overwrite `expected_full_transcript` with the API response. No extra test-case keyword; same test case can be run with or without mock.

---

## Minimal example

```json
{
  "name": "My Test",
  "bot_phone_number": "+15551234567",
  "turns": [
    {
      "user_says": "Hello",
      "trigger_type": "timeout",
      "timeout_seconds": 10
    }
  ]
}
```

## Example with common options

```json
{
  "name": "Call Transfer",
  "description": "User requests transfer after initial menu.",
  "bot_phone_number": "+15551234567",
  "language": "en",
  "force_hangup_seconds": 10,
  "expected_transfer_to": "+13163132809",
  "turns": [
    {
      "user_says": "Credit card loan department",
      "trigger_type": "silence",
      "timeout_seconds": 45,
      "silence_ms": 6000
    }
  ]
}
```
