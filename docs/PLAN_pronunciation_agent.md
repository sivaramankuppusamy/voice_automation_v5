# Plan: Pronunciation & Transcript Validation Agent

## Goal

Build an agent that analyzes the **recording transcript** (what the STT heard the bot say) and compares it to the **expected bot response** with a focus on:

- **Missing words** – bot skipped part of the script  
- **Misspellings / wrong words** – likely **mispronunciation** (STT wrote what it heard)  
- **Entity-level correctness** – numbers, **currency (pronunciation only)**, account names, credit union names, phone numbers, ATM addresses  

For **currency**: when validating transaction-related content, **ignore the numeric value** (e.g. don’t fail if “$100” was said as “$100.50”), but **do validate** that the **currency word** (e.g. “dollars”, "cents") is present and pronounced correctly in the transcript.

---

## Current State

- **Runner** produces: full transcript (and optionally word-level data from Deepgram/AssemblyAI), saved to `results/transcript_{test_id}.txt`.
- **Expected content** comes from test case `turns[].expected_bot_phrase` (substring that must appear).
- **Existing QA** (`mcp_servers/qa`) only does **substring presence** (case-insensitive); it does **not** check pronunciation, missing words, or entity-level accuracy.

---

## Inputs the Agent Needs

| Input | Source | Notes |
|-------|--------|--------|
| **Full transcript** | `results/transcript_{test_id}.txt` or STT output | What the bot was heard saying (STT output). |
| **Expected bot phrases** | Test case `turns[].expected_bot_phrase` | Current “expected” is a substring; for full pronunciation check we may want a **canonical script** per turn (see below). |
| **Optional: word-level STT** | STT `words` (word + start/end) | Useful for aligning transcript to expected and for confidence. |
| **Optional: test case metadata** | e.g. language, test name | For LLM context (e.g. “en” vs “es”). |

**Canonical script (optional enhancement):**  
If we want to validate “every word” and not just “this substring exists”, we can extend the test case with an optional **full expected script** per turn (e.g. `expected_bot_script`) and use that for alignment; if absent, fall back to `expected_bot_phrase` as the reference.

---

## How to Provide the Complete Expected Transcript

You can provide it in one place at **test case level**, or per turn.

### Test-case-level: `expected_full_transcript` (single field for all turns)

Add an optional **`expected_full_transcript`** at the **test case** level (same level as `name`, `bot_phone_number`, `turns`). It is the **entire expected bot output** for the whole conversation (all turns in one string).

**Example:**

```json
{
  "name": "Sample balance check",
  "bot_phone_number": "+12133972254",
  "language": "en",
  "expected_full_transcript": "Please wait while I read the instructions. I can help you with your balance. Please say your Account Number...",
  "turns": [ ... ]
}
```

- **Pros:** One place to edit; easy to paste a full script or export from your bot design.
- **Cons:** The agent compares the whole expected text to the whole STT transcript. Issue reports are **global** (e.g. "missing word X") unless the agent segments by `expected_bot_phrase` to attribute issues to a turn.

**Usage in code:** `TestCase.get_expected_transcript_for_validation()` returns this single string when set; otherwise it returns the list of per-turn `expected_bot_phrase` values.

### Per-turn (fallback)

If `expected_full_transcript` is not set, the agent uses the list of **`expected_bot_phrase`** (one per turn) as the expected content. Optional per-turn **`expected_bot_script`** can be added later for full script per turn with turn-level attribution.

### Priority

- If **`expected_full_transcript`** is set, validation uses that (one global expected string).
- Otherwise it uses the per-turn list (`expected_bot_phrase` for each turn).

---

## Validation Dimensions

### 1. Presence & wording (missing / wrong words)

- **Missing:** Expected words not present in transcript (or only a very different word nearby).
- **Wrong / substituted:** Transcript has a different word where we expect another (e.g. “fifty” vs “fifteen”, “account” vs “accounts”) – treated as possible **mispronunciation** or **misspeaking**.
- **Extra words:** Less critical but can be reported (e.g. filler, repeats).

### 2. Entity-focused checks (pronunciation / correctness)

Compare **expected entities** vs **what appears in the transcript**:

| Entity type | What to validate | Ignore / normalize |
|-------------|------------------|---------------------|
| **Numbers** | Digit sequences, ordinals, “hundred”, “thousand”, etc. | Exact numeric value can be relaxed for “experience” flows if desired; still flag if number is wrong or missing. |
| **Currency** | **Pronunciation of the currency name** (e.g. “dollars”, “euros”, “cents”). | **Numeric amount** in transaction-style phrases (so “one hundred dollars” vs “one hundred five dollars” can be ignored for “value” but we still require “dollars” to be present and correctly transcribed). |
| **Account names** | Correct name as in script (e.g. “Checking”, “Savings”, product name). | — |
| **Credit union / institution name** | Correct name in transcript. | — |
| **Phone numbers** | Digits or digit groups (e.g. “1-800-…”) present and correct. | Format (spaces, dashes) can be normalized. |
| **ATM / address** | Street, city, or address snippet as in script. | — |

Implementation can **extract** these from the expected phrase/script (regex + optional LLM) and then **check** the transcript for a matching or acceptably similar form (allowing for “said correctly” → same or phonetically similar STT output).

---

## Proposed Architecture

### Option A: LLM-based agent (recommended for v1)

Use **Gemini** (user provides `GEMINI_API_KEY`) to:

1. **Input:** Expected phrase/script (per turn or full) + full transcript (+ optional “this turn’s segment” if we have turn boundaries).
2. **Prompt:** Ask the model to:
   - Compare expected vs transcript from a **pronunciation / wording** perspective.
   - List: **missing words**, **wrong or substituted words** (possible mispronunciation), **extra words**.
   - For **entities**: confirm or flag numbers, **currency (pronunciation of “dollars”/“euros” etc., not the amount value)**, account names, credit union name, phone numbers, ATM/address.
   - Explicit instruction: “Ignore the numeric value of currency in transaction descriptions; only check that the currency word (e.g. dollars, euros) is present and correctly stated.”
3. **Output:** Structured report (e.g. JSON): per-turn or global list of issues (missing, wrong, entity failures), plus overall pass/fail.

**Pros:** Handles paraphrases, multiple ways to say numbers/currency, and fuzzy matching without heavy rule design.  
**Cons:** API cost, need to design prompt and output schema.

### Option B: Rule-based + alignment

1. **Normalize** expected and transcript (lowercase, expand numbers to words or vice versa for alignment).
2. **Align** (e.g. diff / sequence alignment) to find insertions, deletions, substitutions.
3. **Entity extraction** on expected text (regex + patterns for phone, currency, numbers, known account/credit union names).
4. **Rules:** Flag missing expected words, substitutions; for entities, check transcript contains equivalent (e.g. same digits for phone, same currency word for currency).

**Pros:** No API, deterministic.  
**Cons:** More work to maintain patterns; less good at “said correctly but different wording”.

### Option C: Hybrid

- **Rule-based** for clear-cut entities (phone numbers, digit sequences, known labels).
- **LLM** for “expected phrase vs transcript” wording and for currency/account name pronunciation when phrasing varies.

---

## Recommended Path: LLM-based agent (Option A) with clear contract

1. **New module** (e.g. `mcp_servers/pronunciation` or `analysis/pronunciation_agent/`):
   - **Input:** Transcript (string), list of expected phrases or list of `{ expected_phrase, optional expected_script }` per turn, language.
   - **Config:** `GEMINI_API_KEY` (env), model name (e.g. `gemini-1.5-flash` or `gemini-1.5-pro`).
   - **Call Gemini** with a structured prompt; parse JSON response.
   - **Output:** Same shape whether used from runner or CLI: e.g. `{ "passed": bool, "turn_results": [ { "turn": 1, "expected_phrase": "...", "issues": [ {"type": "missing_word"|"wrong_word"|"currency"|"number"|"account_name"|"phone"|"address", "detail": "..." } ], "entity_checks": { "currency_ok": true, "numbers_ok": true, ... } } ], "summary": "..." }`.

2. **Prompt design:**
   - Include “expected bot response” and “actual transcript (from STT)”.
   - Ask for: missing words, wrong/substituted words (possible mispronunciation), and entity checks (numbers, **currency pronunciation only**, account names, credit union name, phone numbers, ATM/address).
   - Explicit: “For currency in transaction or balance contexts, ignore whether the numeric amount matches; only verify that the currency term (e.g. dollars, euros, cents) is present and correctly pronounced (correct in transcript).”
   - Request output as JSON matching the schema above.

3. **Runner integration:**
   - After existing QA (phrase presence), optionally run **pronunciation agent** when e.g. `--pronunciation-check` is set (or always run and add a second section in the report).
   - Pass: transcript, `test_case.expected_bot_phrases()` (and optional per-turn script), language.
   - Write pronunciation report to e.g. `results/pronunciation_report_{test_id}.json` (and optionally a short summary in console).

4. **Standalone use:**
   - CLI or MCP tool: `analyze_pronunciation(transcript_path, test_case_path)` so you can re-run analysis on saved transcript without re-calling.

---

## Data Flow (target)

```
Test case (expected_bot_phrase per turn, or expected_full_transcript at test level)
         +
Results: transcript_{test_id}.txt (and optionally words from STT)
         ↓
Pronunciation Agent (Gemini)
         ↓
Report: missing words, wrong words, entity checks (currency pronunciation, numbers, account names, phone, address)
         ↓
Runner report + results/pronunciation_report_{test_id}.json
```

---

## Config / Env

- `GEMINI_API_KEY` – required for the LLM-based agent.
- Optional: `GEMINI_MODEL` (default e.g. `gemini-1.5-flash` for cost/speed, or `gemini-1.5-pro` for harder cases).

---

## File Layout (suggested)

```
analysis/                          # or mcp_servers/pronunciation
  pronunciation_agent/
    __init__.py
    prompts.py                     # Prompt templates
    gemini_client.py               # Call Gemini, parse JSON
    analyzer.py                    # analyze(transcript, expected_phrases, ...) → report
    entities.py                    # (optional) entity extraction for hybrid
runner/
  run_test.py                      # Optional: call pronunciation agent after QA
config/
  sample_test_case.json            # Optional: add expected_bot_script per turn
results/
  transcript_*.txt                 # Existing
  pronunciation_report_*.json      # New
```

Or keep under `mcp_servers/` if you want this as an MCP server (e.g. `pronunciation/server.py` + tools).

---

## Summary

- **Purpose:** Validate that the voice bot’s **transcript** matches the **expected response** from a **pronunciation and wording** perspective (no missing/wrong words, correct entity handling).
- **Currency:** Ignore numeric amount in transaction-style content; **do** validate that the **currency word** is present and correctly pronounced.
- **Focus entities:** Numbers, currency (word), account names, credit union names, phone numbers, ATM/address.
- **Approach:** LLM-based agent using **Gemini** (with `GEMINI_API_KEY`), structured prompt, JSON report; optional later: rule-based entity layer (hybrid).
- **Integration:** New module + optional runner flag to run after QA and write `pronunciation_report_{test_id}.json`.

If you want to proceed, next steps are: (1) add `analysis/pronunciation_agent` (or `mcp_servers/pronunciation`) with Gemini client and prompt, (2) implement `analyze(transcript, expected_phrases, ...)` and report schema, (3) wire runner to call it and save the report, (4) add `GEMINI_API_KEY` to `.env.example`.
