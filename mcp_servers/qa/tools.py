"""QA tool implementations: compare transcript to expected script, assert phrases present."""

from __future__ import annotations


def _normalize(s: str) -> str:
    """Lowercase and collapse whitespace for fuzzy matching."""
    return " ".join(s.lower().split())


def _find_phrase_bounds(transcript: str, phrase: str) -> tuple[int | None, int | None]:
    """Find start and end indices of phrase in transcript (case-insensitive). Returns (start, end) or (None, None)."""
    if not transcript or not phrase:
        return (None, None)
    t_lower = transcript.lower()
    p_lower = phrase.lower()
    idx = t_lower.find(p_lower)
    if idx < 0:
        return (None, None)
    return (idx, idx + len(phrase))


def compare_transcript_to_script(transcript: str, expected_phrases: list[str]) -> dict:
    """
    Compare full transcript to a list of expected bot phrases (in order).
    Each expected phrase is checked as substring (case-insensitive) in the transcript.
    Turns with an empty expected phrase are skipped (no assertion).
    Returns pass/fail per phrase, overall, and a bot_transcript segment per turn for validation.
    """
    transcript_n = _normalize(transcript)
    matches: list[tuple[int | None, int | None]] = []
    for phrase in expected_phrases:
        if not phrase or not phrase.strip():
            matches.append((None, None))
            continue
        phrase_n = _normalize(phrase)
        found = phrase_n in transcript_n
        if found:
            start, end = _find_phrase_bounds(transcript, phrase)
            matches.append((start, end))
        else:
            matches.append((None, None))

    n = len(expected_phrases)
    results = []
    all_passed = True
    for i, phrase in enumerate(expected_phrases):
        is_skipped = not phrase or not phrase.strip()

        if is_skipped:
            results.append({
                "turn": i + 1,
                "expected_phrase": "",
                "found": None,
                "skipped": True,
                "bot_transcript": "",
            })
            continue

        phrase_n = _normalize(phrase)
        found = phrase_n in transcript_n
        if not found:
            all_passed = False

        seg_start = 0
        if i > 0 and matches[i - 1][1] is not None:
            seg_start = matches[i - 1][1]
        seg_end = len(transcript)
        if matches[i][1] is not None:
            seg_end = matches[i][1]
        elif i + 1 < n and matches[i + 1][0] is not None:
            seg_end = matches[i + 1][0]
        bot_transcript = transcript[seg_start:seg_end].strip() if seg_start < seg_end else ""

        results.append({
            "turn": i + 1,
            "expected_phrase": phrase,
            "found": found,
            "skipped": False,
            "bot_transcript": bot_transcript,
        })
    return {
        "passed": all_passed,
        "phrase_results": results,
        "transcript_length": len(transcript),
    }


def assert_phrases_present(transcript: str, required_phrases: list[str]) -> dict:
    """
    Check which required phrases appear in the transcript (substring, case-insensitive).
    Returns which are present and which are missing.
    """
    transcript_n = _normalize(transcript)
    present = []
    missing = []
    for phrase in required_phrases:
        phrase_n = _normalize(phrase)
        if phrase_n in transcript_n:
            present.append(phrase)
        else:
            missing.append(phrase)
    return {
        "present": present,
        "missing": missing,
        "all_found": len(missing) == 0,
    }
