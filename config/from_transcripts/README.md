# Test cases generated from transcript files

This folder holds test case JSON files generated from OUTPUT/INPUT transcript scripts (e.g. `results/test.txt`).

**Generate a test case from a transcript file:**

```bash
python -m scripts.build_test_case_from_transcript results/test.txt --name "Transaction history flow"
```

Output: `config/from_transcripts/test_test_case.json`

**Options:**

- `--name "My test"` – test case name
- `--out-dir path` – output directory (default: `config/from_transcripts`)
- `--bot-phone +1...` – bot phone number
- `--language en` – language code

**Input format:** Plain text with lines like `OUTPUT: ...` and `INPUT: ...` (with or without surrounding quotes and commas). One turn is created per `INPUT`; `expected_bot_phrase` is derived from the following `OUTPUT` line(s).

**Run a generated test case:**

The webhook loads test cases from `config/` and then `config/from_transcripts/`. Use the test case file stem as `test_id` (e.g. `test_test_case` for `test_test_case.json`). The runner derives `test_id` from the file path when you pass the path:

```bash
python -m runner.run_test config/from_transcripts/test_test_case.json --phase2
```

This uses `test_id` = `test_test_case` so the webhook finds `config/from_transcripts/test_test_case.json`.
