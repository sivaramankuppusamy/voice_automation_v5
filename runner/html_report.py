"""
Generate an HTML report for voice bot QA test results.
Single run: one test case with turn-by-turn results, score, transcript, and recording link.
Suite run: one combined HTML with suite-level summary and all test case details.
"""

from __future__ import annotations

import html
from datetime import datetime
from pathlib import Path


def _esc(s: str) -> str:
    return html.escape(str(s), quote=True)


def _build_transfer_section(transfer: dict | None) -> str:
    """Build the Transfer Verification HTML card. Returns empty string when not applicable."""
    if not transfer:
        return ""
    expected = transfer.get("expected_transfer_to", "")
    detected = transfer.get("transfer_detected", False)
    matched = transfer.get("transfer_to_match", False)
    children = transfer.get("child_calls", [])
    inbound_sid = transfer.get("inbound_call_sid", "")
    error = transfer.get("error", "")

    if matched:
        badge = '<span class="badge badge-ok">PASS</span>'
    else:
        badge = '<span class="badge badge-fail">FAIL</span>'

    rows = ""
    for c in children:
        c_to = c.get("to", "")
        is_match = c_to == expected
        rows += (
            f'<tr class="{"row-ok" if is_match else "row-fail"}">'
            f'<td>{_esc(c.get("call_sid", ""))}</td>'
            f'<td>{_esc(c_to)}</td>'
            f'<td>{_esc(c.get("status", ""))}</td>'
            f'<td>{_esc(str(c.get("duration", "")))}</td>'
            f'<td><span class="badge badge-{"ok" if is_match else "fail"}">{"MATCH" if is_match else "MISMATCH"}</span></td>'
            f'</tr>'
        )

    child_table = ""
    if rows:
        child_table = f"""
            <table>
                <thead><tr><th>Child SID</th><th>Transferred To</th><th>Status</th><th>Duration</th><th>Match</th></tr></thead>
                <tbody>{rows}</tbody>
            </table>"""

    error_line = f'<p style="color:var(--fail);">{_esc(error)}</p>' if error else ""

    return f"""
        <details class="collapsible card" open>
            <summary class="collapsible-header"><h2>Transfer Verification {badge}</h2></summary>
            <p><strong>Expected transfer to:</strong> {_esc(expected)}</p>
            <p><strong>Inbound call SID (bot side):</strong> {_esc(inbound_sid or "not found")}</p>
            <p><strong>Transfer detected:</strong> {"Yes" if detected else "No"} · <strong>Destination match:</strong> {"Yes" if matched else "No"}</p>
            {error_line}
            {child_table}
        </details>"""


def _build_one_test_body(data: dict) -> str:
    """
    Build the inner HTML body for a single test (cards, meta, table, transcript, pronunciation).
    Used by both build_report_html and build_suite_report_html.
    """
    test_id = data.get("test_id", "unknown")
    test_name = data.get("test_name", "Voice Bot QA Test")
    description = (data.get("description") or "").strip()
    bot_number = data.get("bot_number", "")
    mode = data.get("mode", "Phase 1")
    stt_provider = data.get("stt_provider", "Deepgram")
    call_sid = data.get("call_sid", "")
    recording_filename = data.get("recording_filename", "")
    transcript = data.get("transcript", "")
    expected_transcript = data.get("expected_transcript", "")
    transcript_filename = data.get("transcript_filename", "")
    passed = data.get("passed", False)
    phrase_results = data.get("phrase_results", [])
    pronunciation_summary = data.get("pronunciation_summary", "")
    pronunciation_issues = data.get("pronunciation_issues", [])
    pronunciation_score = data.get("pronunciation_score")
    pronunciation_passed = data.get("pronunciation_passed")
    pronunciation_pass_criteria = data.get("pronunciation_pass_criteria", "")
    pronunciation_entity_checks = data.get("pronunciation_entity_checks", {})
    timestamp = data.get("timestamp", datetime.now().isoformat())

    asserted = [pr for pr in phrase_results if not pr.get("skipped")]
    total = len(asserted)
    passed_count = sum(1 for pr in asserted if pr.get("found"))
    score_pct = round(100 * passed_count / total, 1) if total else 0

    rows = ""
    for pr in phrase_results:
        turn = pr.get("turn", 0)
        if pr.get("skipped"):
            rows += f"""
        <tr class="row-skip">
            <td>{turn}</td>
            <td class="phrase"><em>(no assertion)</em></td>
            <td><span class="badge badge-skip">SKIP</span></td>
        </tr>"""
            continue
        expected = pr.get("expected_phrase", "")
        found = pr.get("found", False)
        status = "OK" if found else "MISSING"
        row_class = "row-ok" if found else "row-fail"
        rows += f"""
        <tr class="{row_class}">
            <td>{turn}</td>
            <td class="phrase">{_esc(expected)}</td>
            <td><span class="badge badge-{'ok' if found else 'fail'}">{status}</span></td>
        </tr>"""

    pron_score_card = ""
    if pronunciation_score is not None:
        score_val = pronunciation_score if isinstance(pronunciation_score, (int, float)) else 0
        pron_passed_badge = ""
        if pronunciation_passed is not None:
            pron_passed_badge = f' <span class="badge badge-{"ok" if pronunciation_passed else "fail"}">{"PASS" if pronunciation_passed else "FAIL"}</span>'
        pron_score_card = f"""
            <div class="card">
                <h2>LLM comparison score</h2>
                <div class="value">{score_val:.0f} / 100</div>
                <p class="pron-criteria">{_esc(pronunciation_pass_criteria)}{pron_passed_badge}</p>
            </div>"""

    pron_section = ""
    if pronunciation_summary or pronunciation_issues or pronunciation_score is not None:
        score_block = ""
        if pronunciation_score is not None:
            score_val = pronunciation_score if isinstance(pronunciation_score, (int, float)) else 0
            criteria_str = f" Pass criteria: {_esc(pronunciation_pass_criteria)}" if pronunciation_pass_criteria else ""
            score_block = f"<p class=\"pron-score-line\"><strong>Score: {score_val:.0f}/100</strong> ({'PASS' if pronunciation_passed else 'FAIL'}){criteria_str}</p>"
        entity_block = ""
        if pronunciation_entity_checks and isinstance(pronunciation_entity_checks, dict):
            entity_parts = [f"{k}={pronunciation_entity_checks[k]}" for k in sorted(pronunciation_entity_checks)]
            entity_block = f"<p class=\"pron-entity-checks\">Entity checks: {_esc(', '.join(entity_parts))}</p>"
        issues_html = "".join(
            f'<li class="issue-item">[{_esc(i.get("type", "?"))}] {i.get("severity", "") and _esc(f"({i.get("severity")}) ") or ""}{_esc(str(i.get("detail", i)))}</li>'
            for i in pronunciation_issues[:50]
        )
        if len(pronunciation_issues) > 50:
            issues_html += f"<li class=\"issue-more\">... and {len(pronunciation_issues) - 50} more</li>"
        pron_section = f"""
        <details class="collapsible card">
            <summary class="collapsible-header"><h2>Pronunciation / Transcript Validation (LLM comparison)</h2></summary>
            {score_block}
            {entity_block}
            <p class="pron-summary">{_esc(pronunciation_summary)}</p>
            <ul class="issues-list">{issues_html}</ul>
        </details>"""

    recording_links = ""
    if recording_filename:
        recording_links += f'<a href="{_esc(recording_filename)}" class="link">Listen to recording ({_esc(recording_filename)})</a>'

    transcript_link = f'<a href="{_esc(transcript_filename)}" class="link">{_esc(transcript_filename)}</a>' if transcript_filename else ""

    all_skipped = total == 0
    turn_results_section = ""
    if not all_skipped:
        turn_results_section = f"""
        <details class="collapsible card">
            <summary class="collapsible-header"><h2>Turn Results</h2></summary>
            <table>
                <thead>
                    <tr><th>Turn</th><th>Expected phrase</th><th>Status</th></tr>
                </thead>
                <tbody>
                    {rows}
                </tbody>
            </table>
        </details>"""

    return f"""
        <div class="cards">
            <div class="card">
                <h2>Result</h2>
                <div class="value">{'PASS' if passed else 'FAIL'}</div>
            </div>
            {"" if all_skipped else f'''<div class="card">
                <h2>Score</h2>
                <div class="value">{passed_count} / {total} turns</div>
            </div>
            <div class="card">
                <h2>Pass %</h2>
                <div class="value">{score_pct}%</div>
            </div>'''}
            {pron_score_card}
        </div>

        <div class="meta">
            <span><strong>Test ID:</strong> {_esc(test_id)}</span>
            <span><strong>Bot:</strong> {_esc(bot_number)}</span>
            <span><strong>STT:</strong> {_esc(stt_provider)}</span>
            <span><strong>Call SID:</strong> {_esc(call_sid)}</span>
        </div>
        {f'<p class="test-description">{_esc(description)}</p>' if description else ''}

        <details class="collapsible card">
            <summary class="collapsible-header"><h2>Recording &amp; Transcript</h2></summary>
            <p>{recording_links}</p>
            <p>Transcript file: {transcript_link}</p>
        </details>

        {turn_results_section}

        <details class="collapsible card">
            <summary class="collapsible-header"><h2>Full transcript (actual)</h2></summary>
            <div class="transcript-box">{_esc(transcript) if transcript else "(empty)"}</div>
        </details>
        {"" if not expected_transcript else f'''<details class="collapsible card">
            <summary class="collapsible-header"><h2>Expected transcript (Mock API)</h2></summary>
            <div class="transcript-box">{_esc(expected_transcript)}</div>
        </details>'''}
        {_build_transfer_section(data.get("transfer_verification"))}
        {pron_section}"""


def build_report_html(data: dict) -> str:
    """
    Build a self-contained HTML report from test run data.

    data should contain:
      - test_id, test_name, description (optional), bot_number, mode (Phase 1/2), stt_provider
      - call_sid, recording_filename (e.g. recording_foo.mp3)
      - transcript, transcript_filename
      - passed (bool), phrase_results ([{turn, expected_phrase, found}])
      - pronunciation_summary (optional), pronunciation_issues (optional list)
      - pronunciation_score (optional 0-100), pronunciation_passed (optional bool),
        pronunciation_pass_criteria (optional str), pronunciation_entity_checks (optional dict)
    """
    test_id = data.get("test_id", "unknown")
    test_name = data.get("test_name", "Voice Bot QA Test")
    description = (data.get("description") or "").strip()
    bot_number = data.get("bot_number", "")
    mode = data.get("mode", "Phase 1")
    stt_provider = data.get("stt_provider", "Deepgram")
    call_sid = data.get("call_sid", "")
    recording_filename = data.get("recording_filename", "")
    transcript = data.get("transcript", "")
    expected_transcript = data.get("expected_transcript", "")
    transcript_filename = data.get("transcript_filename", "")
    json_result_filename = data.get("json_result_filename", "")
    passed = data.get("passed", False)
    phrase_results = data.get("phrase_results", [])
    pronunciation_summary = data.get("pronunciation_summary", "")
    pronunciation_issues = data.get("pronunciation_issues", [])
    pronunciation_score = data.get("pronunciation_score")
    pronunciation_passed = data.get("pronunciation_passed")
    pronunciation_pass_criteria = data.get("pronunciation_pass_criteria", "")
    pronunciation_entity_checks = data.get("pronunciation_entity_checks", {})
    timestamp = data.get("timestamp", datetime.now().isoformat())

    asserted = [pr for pr in phrase_results if not pr.get("skipped")]
    total = len(asserted)
    passed_count = sum(1 for pr in asserted if pr.get("found"))
    score_pct = round(100 * passed_count / total, 1) if total else 0

    def esc(s: str) -> str:
        return html.escape(str(s), quote=True)

    rows = ""
    for pr in phrase_results:
        turn = pr.get("turn", 0)
        if pr.get("skipped"):
            rows += f"""
        <tr class="row-skip">
            <td>{turn}</td>
            <td class="phrase"><em>(no assertion)</em></td>
            <td><span class="badge badge-skip">SKIP</span></td>
        </tr>"""
            continue
        expected = pr.get("expected_phrase", "")
        found = pr.get("found", False)
        status = "OK" if found else "MISSING"
        row_class = "row-ok" if found else "row-fail"
        rows += f"""
        <tr class="{row_class}">
            <td>{turn}</td>
            <td class="phrase">{esc(expected)}</td>
            <td><span class="badge badge-{'ok' if found else 'fail'}">{status}</span></td>
        </tr>"""

    # LLM comparison score card (when pronunciation check was run)
    pron_score_card = ""
    if pronunciation_score is not None:
        score_val = pronunciation_score if isinstance(pronunciation_score, (int, float)) else 0
        pron_passed_badge = ""
        if pronunciation_passed is not None:
            pron_passed_badge = f' <span class="badge badge-{"ok" if pronunciation_passed else "fail"}">{"PASS" if pronunciation_passed else "FAIL"}</span>'
        pron_score_card = f"""
            <div class="card">
                <h2>LLM comparison score</h2>
                <div class="value">{score_val:.0f} / 100</div>
                <p class="pron-criteria">{esc(pronunciation_pass_criteria) if pronunciation_pass_criteria else ''}{pron_passed_badge}</p>
            </div>"""

    pron_section = ""
    if pronunciation_summary or pronunciation_issues or pronunciation_score is not None:
        score_block = ""
        if pronunciation_score is not None:
            score_val = pronunciation_score if isinstance(pronunciation_score, (int, float)) else 0
            criteria_str = f" Pass criteria: {esc(pronunciation_pass_criteria)}" if pronunciation_pass_criteria else ""
            score_block = f"<p class=\"pron-score-line\"><strong>Score: {score_val:.0f}/100</strong> ({'PASS' if pronunciation_passed else 'FAIL'}){criteria_str}</p>"
        entity_block = ""
        if pronunciation_entity_checks and isinstance(pronunciation_entity_checks, dict):
            entity_parts = [f"{k}={pronunciation_entity_checks[k]}" for k in sorted(pronunciation_entity_checks)]
            entity_block = f"<p class=\"pron-entity-checks\">Entity checks: {esc(', '.join(entity_parts))}</p>"
        issues_html = "".join(
            f'<li class="issue-item">[{esc(i.get("type", "?"))}] {(esc(f"({i.get("severity", "")}) ") if i.get("severity") else "")}{esc(str(i.get("detail", i)))}</li>'
            for i in pronunciation_issues[:50]
        )
        if len(pronunciation_issues) > 50:
            issues_html += f"<li class=\"issue-more\">... and {len(pronunciation_issues) - 50} more</li>"
        pron_section = f"""
        <details class="collapsible card">
            <summary class="collapsible-header"><h2>Pronunciation / Transcript Validation (LLM comparison)</h2></summary>
            {score_block}
            {entity_block}
            <p class="pron-summary">{esc(pronunciation_summary)}</p>
            <ul class="issues-list">{issues_html}</ul>
        </details>"""

    recording_links = ""
    if recording_filename:
        recording_links += f'<a href="{esc(recording_filename)}" class="link">Listen to recording ({esc(recording_filename)})</a>'

    transcript_link = f'<a href="{esc(transcript_filename)}" class="link">{esc(transcript_filename)}</a>' if transcript_filename else ""

    all_skipped = total == 0
    turn_results_section = ""
    if not all_skipped:
        turn_results_section = f"""
        <details class="collapsible card">
            <summary class="collapsible-header"><h2>Turn Results</h2></summary>
            <table>
                <thead>
                    <tr><th>Turn</th><th>Expected phrase</th><th>Status</th></tr>
                </thead>
                <tbody>
                    {rows}
                </tbody>
            </table>
        </details>"""

    return f"""<!DOCTYPE html>
<html lang="en">
<head>
    <meta charset="UTF-8">
    <meta name="viewport" content="width=device-width, initial-scale=1">
    <title>Voice Bot QA Report — {esc(test_name)}</title>
    <style>
        :root {{
            --bg: #0f1419;
            --surface: #1a2332;
            --surface2: #243044;
            --text: #e6edf3;
            --text-muted: #8b949e;
            --pass: #3fb950;
            --fail: #f85149;
            --accent: #58a6ff;
            --border: #30363d;
        }}
        * {{ box-sizing: border-box; }}
        body {{
            font-family: 'Segoe UI', system-ui, -apple-system, sans-serif;
            background: var(--bg);
            color: var(--text);
            margin: 0;
            padding: 1.5rem;
            line-height: 1.5;
        }}
        .container {{ max-width: 900px; margin: 0 auto; }}
        h1 {{ font-size: 1.5rem; margin: 0 0 0.5rem; color: var(--text); }}
        .subtitle {{ color: var(--text-muted); font-size: 0.9rem; margin-bottom: 1.5rem; }}
        .test-description {{ color: var(--text-muted); font-size: 0.9rem; margin: 0 0 1rem; max-width: 60ch; }}
        .cards {{ display: flex; flex-wrap: wrap; gap: 1rem; margin-bottom: 1.5rem; }}
        .card {{
            background: var(--surface);
            border: 1px solid var(--border);
            border-radius: 8px;
            padding: 1rem 1.25rem;
            flex: 1;
            min-width: 140px;
        }}
        .card h2 {{ font-size: 0.85rem; color: var(--text-muted); margin: 0 0 0.5rem; text-transform: uppercase; letter-spacing: 0.05em; }}
        .card .value {{ font-size: 1.25rem; font-weight: 600; }}
        .badge {{
            display: inline-block;
            padding: 0.2rem 0.5rem;
            border-radius: 4px;
            font-size: 0.8rem;
            font-weight: 600;
        }}
        .badge-ok {{ background: rgba(63, 185, 80, 0.2); color: var(--pass); }}
        .badge-fail {{ background: rgba(248, 81, 73, 0.2); color: var(--fail); }}
        .badge-skip {{ background: rgba(139, 148, 158, 0.2); color: var(--text-muted); }}
        .row-skip {{ color: var(--text-muted); }}
        .overall-pass .card .value {{ color: var(--pass); }}
        .overall-fail .card .value {{ color: var(--fail); }}
        table {{
            width: 100%;
            border-collapse: collapse;
            background: var(--surface);
            border-radius: 8px;
            overflow: hidden;
            border: 1px solid var(--border);
        }}
        th, td {{ padding: 0.6rem 0.75rem; text-align: left; border-bottom: 1px solid var(--border); }}
        th {{ background: var(--surface2); color: var(--text-muted); font-size: 0.8rem; text-transform: uppercase; }}
        tr:last-child td {{ border-bottom: none; }}
        .phrase {{ max-width: 320px; word-break: break-word; }}
        .row-ok {{ color: var(--text); }}
        .row-fail {{ color: var(--fail); }}
        .transcript-box {{
            background: var(--surface);
            border: 1px solid var(--border);
            border-radius: 8px;
            padding: 1rem;
            white-space: pre-wrap;
            word-break: break-word;
            max-height: 280px;
            overflow-y: auto;
            font-size: 0.9rem;
            color: var(--text-muted);
        }}
        .link {{ color: var(--accent); text-decoration: none; }}
        .link:hover {{ text-decoration: underline; }}
        .meta {{ font-size: 0.85rem; color: var(--text-muted); margin-bottom: 1rem; }}
        .meta span {{ margin-right: 1rem; }}
        .issues-list {{ margin: 0.5rem 0 0; padding-left: 1.25rem; }}
        .issue-item {{ margin: 0.25rem 0; }}
        .pron-summary {{ margin: 0; }}
        .pron-score-line {{ margin: 0 0 0.5rem; }}
        .pron-criteria {{ font-size: 0.8rem; color: var(--text-muted); margin: 0.25rem 0 0; }}
        .pron-entity-checks {{ font-size: 0.85rem; color: var(--text-muted); margin: 0.25rem 0 0; }}
        .collapsible {{ margin-bottom: 1rem; }}
        .collapsible-header {{ cursor: pointer; list-style: none; display: flex; align-items: center; gap: 0.5rem; }}
        .collapsible-header::-webkit-details-marker {{ display: none; }}
        .collapsible-header::before {{ content: "▸"; font-size: 0.9rem; color: var(--text-muted); transition: transform 0.15s; }}
        details[open] > .collapsible-header::before {{ transform: rotate(90deg); }}
        .collapsible-header h2 {{ margin: 0; }}
        details.collapsible > *:not(summary) {{ margin-top: 0.75rem; }}
    </style>
</head>
<body>
    <div class="container {'overall-pass' if passed else 'overall-fail'}">
        <h1>Voice Bot QA Report</h1>
        <p class="subtitle">{esc(test_name)} · {esc(timestamp)}</p>
        {f'<p class="test-description">{esc(description)}</p>' if description else ''}

        <div class="cards">
            <div class="card">
                <h2>Result</h2>
                <div class="value">{'PASS' if passed else 'FAIL'}</div>
            </div>
            {"" if all_skipped else f'''<div class="card">
                <h2>Score</h2>
                <div class="value">{passed_count} / {total} turns</div>
            </div>
            <div class="card">
                <h2>Pass %</h2>
                <div class="value">{score_pct}%</div>
            </div>'''}
            {pron_score_card}
        </div>

        <div class="meta">
            <span><strong>Test ID:</strong> {esc(test_id)}</span>
            <span><strong>Bot:</strong> {esc(bot_number)}</span>
            <span><strong>STT:</strong> {esc(stt_provider)}</span>
            <span><strong>Call SID:</strong> {esc(call_sid)}</span>
        </div>

        <details class="collapsible card">
            <summary class="collapsible-header"><h2>Recording &amp; Transcript</h2></summary>
            <p>{recording_links}</p>
            <p>Transcript file: {transcript_link}</p>
            {f'<p>JSON result: <a href="{esc(json_result_filename)}" class="link">{esc(json_result_filename)}</a></p>' if json_result_filename else ''}
        </details>

        {turn_results_section}

        <details class="collapsible card">
            <summary class="collapsible-header"><h2>Full transcript (actual)</h2></summary>
            <div class="transcript-box">{esc(transcript) if transcript else "(empty)"}</div>
        </details>
        {"" if not expected_transcript else f'''<details class="collapsible card">
            <summary class="collapsible-header"><h2>Expected transcript (Mock API)</h2></summary>
            <div class="transcript-box">{esc(expected_transcript)}</div>
        </details>'''}
        {_build_transfer_section(data.get("transfer_verification"))}
        {pron_section}
    </div>
</body>
</html>"""


def write_report(data: dict, out_path: Path) -> Path:
    """Build HTML report and write to out_path. Returns out_path."""
    html_content = build_report_html(data)
    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(html_content, encoding="utf-8")
    return out_path


def build_suite_report_html(tests_data: list[dict], suite_summary: dict) -> str:
    """
    Build a single HTML report for a suite run: suite-level summary at top,
    then each test case with full details (turn results, transcript, recording, etc.).

    tests_data: list of per-test report dicts (same shape as for build_report_html).
    suite_summary: total (int), passed (int), failed (int), suite_passed (bool), timestamp (str, optional).
    """
    total = suite_summary.get("total", 0)
    passed = suite_summary.get("passed", 0)
    failed = suite_summary.get("failed", 0)
    suite_passed = suite_summary.get("suite_passed", failed == 0)
    timestamp = suite_summary.get("timestamp", datetime.now().strftime("%Y-%m-%d %H:%M:%S"))
    tags_filter = suite_summary.get("tags_filter", [])

    test_sections = ""
    for data in tests_data:
        test_name = data.get("test_name", data.get("test_id", "Unknown"))
        test_id = data.get("test_id", "unknown")
        description = (data.get("description") or "").strip()
        test_tags = data.get("tags", [])
        passed_test = data.get("passed", False)
        error = data.get("error")
        if error:
            body = f"""
        <div class="cards">
            <div class="card">
                <h2>Result</h2>
                <div class="value">FAIL</div>
            </div>
        </div>
        <p class="error-msg">{_esc(error)}</p>"""
        else:
            body = _build_one_test_body(data)
        desc_line = f'<p class="test-case-desc-summary">{_esc(description)}</p>' if description else ""
        tags_badges = " ".join(f'<span class="badge badge-tag">{_esc(t)}</span>' for t in test_tags)
        tags_line = f' {tags_badges}' if tags_badges else ""
        test_sections += f"""
    <details class="test-case {'test-pass' if passed_test else 'test-fail'}" id="test-{_esc(test_id)}">
        <summary class="test-case-header"><h2 class="test-case-title">{_esc(test_name)} <span class="badge badge-{'ok' if passed_test else 'fail'}">{'PASS' if passed_test else 'FAIL'}</span>{tags_line}</h2>{desc_line}</summary>
        {body}
    </details>"""

    return f"""<!DOCTYPE html>
<html lang="en">
<head>
    <meta charset="UTF-8">
    <meta name="viewport" content="width=device-width, initial-scale=1">
    <title>Voice Bot QA — Suite Report</title>
    <style>
        :root {{
            --bg: #0f1419;
            --surface: #1a2332;
            --surface2: #243044;
            --text: #e6edf3;
            --text-muted: #8b949e;
            --pass: #3fb950;
            --fail: #f85149;
            --accent: #58a6ff;
            --border: #30363d;
        }}
        * {{ box-sizing: border-box; }}
        body {{
            font-family: 'Segoe UI', system-ui, -apple-system, sans-serif;
            background: var(--bg);
            color: var(--text);
            margin: 0;
            padding: 1.5rem;
            line-height: 1.5;
        }}
        .container {{ max-width: 900px; margin: 0 auto; }}
        h1 {{ font-size: 1.5rem; margin: 0 0 0.5rem; color: var(--text); }}
        .subtitle {{ color: var(--text-muted); font-size: 0.9rem; margin-bottom: 1.5rem; }}
        .test-description {{ color: var(--text-muted); font-size: 0.9rem; margin: 0 0 1rem; max-width: 60ch; }}
        .suite-summary {{ margin-bottom: 2rem; }}
        .cards {{ display: flex; flex-wrap: wrap; gap: 1rem; margin-bottom: 1.5rem; }}
        .card {{
            background: var(--surface);
            border: 1px solid var(--border);
            border-radius: 8px;
            padding: 1rem 1.25rem;
            flex: 1;
            min-width: 140px;
        }}
        .card h2 {{ font-size: 0.85rem; color: var(--text-muted); margin: 0 0 0.5rem; text-transform: uppercase; letter-spacing: 0.05em; }}
        .card .value {{ font-size: 1.25rem; font-weight: 600; }}
        .badge {{ display: inline-block; padding: 0.2rem 0.5rem; border-radius: 4px; font-size: 0.8rem; font-weight: 600; }}
        .badge-ok {{ background: rgba(63, 185, 80, 0.2); color: var(--pass); }}
        .badge-fail {{ background: rgba(248, 81, 73, 0.2); color: var(--fail); }}
        .badge-skip {{ background: rgba(139, 148, 158, 0.2); color: var(--text-muted); }}
        .badge-tag {{ background: rgba(88, 166, 255, 0.15); color: var(--accent); font-size: 0.7rem; font-weight: 500; padding: 0.15rem 0.4rem; }}
        .row-skip {{ color: var(--text-muted); }}
        .suite-pass .suite-summary .card .value {{ color: var(--pass); }}
        .suite-fail .suite-summary .card .value {{ color: var(--fail); }}
        .test-case {{ border: 1px solid var(--border); border-radius: 8px; padding: 1.25rem; margin-bottom: 1.5rem; background: var(--surface); }}
        .test-case-title {{ font-size: 1.1rem; margin: 0; color: var(--text); }}
        .test-case-title .badge {{ margin-left: 0.5rem; }}
        .test-case-desc-summary {{ font-size: 0.85rem; color: var(--text-muted); font-weight: normal; }}
        table {{ width: 100%; border-collapse: collapse; background: var(--surface2); border-radius: 8px; overflow: hidden; border: 1px solid var(--border); }}
        th, td {{ padding: 0.6rem 0.75rem; text-align: left; border-bottom: 1px solid var(--border); }}
        th {{ background: var(--surface2); color: var(--text-muted); font-size: 0.8rem; text-transform: uppercase; }}
        .phrase {{ max-width: 320px; word-break: break-word; }}
        .row-ok {{ color: var(--text); }}
        .row-fail {{ color: var(--fail); }}
        .transcript-box {{ background: var(--surface2); border: 1px solid var(--border); border-radius: 8px; padding: 1rem; white-space: pre-wrap; word-break: break-word; max-height: 280px; overflow-y: auto; font-size: 0.9rem; color: var(--text-muted); }}
        .link {{ color: var(--accent); text-decoration: none; }}
        .link:hover {{ text-decoration: underline; }}
        .meta {{ font-size: 0.85rem; color: var(--text-muted); margin-bottom: 1rem; }}
        .meta span {{ margin-right: 1rem; }}
        .issues-list {{ margin: 0.5rem 0 0; padding-left: 1.25rem; }}
        .pron-summary {{ margin: 0; }}
        .pron-score-line {{ margin: 0 0 0.5rem; }}
        .pron-criteria {{ font-size: 0.8rem; color: var(--text-muted); margin: 0.25rem 0 0; }}
        .pron-entity-checks {{ font-size: 0.85rem; color: var(--text-muted); margin: 0.25rem 0 0; }}
        .error-msg {{ color: var(--fail); margin: 1rem 0; }}
        .collapsible {{ margin-bottom: 1rem; }}
        .collapsible-header {{ cursor: pointer; list-style: none; display: flex; align-items: center; gap: 0.5rem; }}
        .collapsible-header::-webkit-details-marker {{ display: none; }}
        .collapsible-header::before {{ content: "▸"; font-size: 0.9rem; color: var(--text-muted); transition: transform 0.15s; }}
        details[open] > .collapsible-header::before {{ transform: rotate(90deg); }}
        .collapsible-header h2 {{ margin: 0; }}
        details.collapsible > *:not(summary) {{ margin-top: 0.75rem; }}
        details.test-case {{ cursor: default; }}
        .test-case-header {{ cursor: pointer; list-style: none; display: flex; flex-wrap: wrap; align-items: center; gap: 0.5rem; }}
        .test-case-header::-webkit-details-marker {{ display: none; }}
        .test-case-header::before {{ content: "▸"; font-size: 1rem; color: var(--text-muted); transition: transform 0.15s; }}
        .test-case-desc-summary {{ width: 100%; margin: 0.25rem 0 0; padding-left: 0; }}
        details.test-case[open] > .test-case-header::before {{ transform: rotate(90deg); }}
        details.test-case > *:not(summary) {{ margin-top: 0.75rem; }}
    </style>
</head>
<body>
    <div class="container suite-report {'suite-pass' if suite_passed else 'suite-fail'}">
        <h1>Voice Bot QA — Suite Report</h1>
        <p class="subtitle">{f"Tags: {_esc(', '.join(tags_filter))} · " if tags_filter else ""}{_esc(timestamp)} · {total} test(s)</p>

        <div class="suite-summary">
            <div class="cards">
                <div class="card">
                    <h2>Suite result</h2>
                    <div class="value">{'PASS' if suite_passed else 'FAIL'}</div>
                </div>
                <div class="card">
                    <h2>Total</h2>
                    <div class="value">{total}</div>
                </div>
                <div class="card">
                    <h2>Passed</h2>
                    <div class="value">{passed}</div>
                </div>
                <div class="card">
                    <h2>Failed</h2>
                    <div class="value">{failed}</div>
                </div>
            </div>
        </div>
        {test_sections}
    </div>
</body>
</html>"""


def write_suite_report(tests_data: list[dict], suite_summary: dict, out_path: Path) -> Path:
    """Build suite HTML report and write to out_path. Returns out_path."""
    html_content = build_suite_report_html(tests_data, suite_summary)
    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(html_content, encoding="utf-8")
    return out_path
