"""Test case structure for voice bot QA."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
import json
import os
from typing import Literal

TriggerType = Literal["timeout", "silence"]
InputType = Literal["tts", "dtmf"]


@dataclass
class Turn:
    """
    One conversation turn: user says X (or sends DTMF), optionally expect bot to say something containing Y.
    - input_type "tts": play user_says as speech (TTS). "dtmf": send user_says as DTMF keypresses (digits 0-9*#).
    - When DTMF, use dtmf_pause_ms to add a break between keypresses (default 300ms).
    - expected_bot_phrase is optional: if empty or missing, no assertion is made for this turn.
    """
    user_says: str
    expected_bot_phrase: str = ""  # empty = no assertion for this turn
    pause_after_bot_seconds: int = 10  # Phase 1 <Pause>; when trigger_type is timeout: wait before playing; when silence: min wait before listening for silence
    trigger_type: TriggerType = "timeout"
    timeout_seconds: float | None = None  # when timeout: wait this long then play; when silence: wait this long then start silence detection
    silence_ms: int | None = None  # when trigger_type is silence: require this many ms of silence (after any initial delay) before playing
    language: str | None = None  # TTS language when input_type is tts
    input_type: InputType = "tts"  # "tts" = speak user_says; "dtmf" = send as DTMF digits
    dtmf_pause_ms: int | None = None  # ms of silence between DTMF digits (default 300); only when input_type is dtmf
    hangup_after_playback_seconds: int | None = None  # Phase 2 only: end call N seconds after this turn's user_says playback completes

    def get_timeout_seconds(self) -> float:
        """Seconds to wait: when trigger_type is timeout, then play; when silence, min wait before listening for silence."""
        if self.timeout_seconds is not None:
            return float(self.timeout_seconds)
        return float(self.pause_after_bot_seconds)

    def get_silence_ms(self) -> int:
        """Milliseconds of silence required (after any initial delay) when trigger_type is silence."""
        if self.silence_ms is not None:
            return int(self.silence_ms)
        return 800

    def get_dtmf_pause_ms(self) -> int:
        """Milliseconds of silence between DTMF digits (only when input_type is dtmf)."""
        val = self.dtmf_pause_ms
        if val is None:
            return 300
        while isinstance(val, (list, tuple)) and val:
            val = val[0]
        return max(50, int(val))


def _turn_from_dict(t: dict) -> Turn:
    pause = int(t.get("pause_after_bot_seconds", 10))
    trigger = t.get("trigger_type", "timeout")
    if trigger not in ("timeout", "silence"):
        trigger = "timeout"
    timeout_sec = t.get("timeout_seconds")
    if timeout_sec is not None:
        timeout_sec = float(timeout_sec)
    silence = t.get("silence_ms")
    if silence is not None:
        silence = int(silence)
    elif trigger == "silence":
        silence = 800
    lang = t.get("language")
    input_type = t.get("input_type", "tts")
    if input_type not in ("tts", "dtmf"):
        input_type = "tts"
    dtmf_pause = t.get("dtmf_pause_ms")
    if dtmf_pause is not None:
        if isinstance(dtmf_pause, (list, tuple)):
            dtmf_pause = dtmf_pause[0] if dtmf_pause else 300
        dtmf_pause = max(50, int(dtmf_pause))
    hangup_after = t.get("hangup_after_playback_seconds")
    if hangup_after is not None:
        try:
            hangup_after = max(0, int(hangup_after))
        except (TypeError, ValueError):
            hangup_after = None
    return Turn(
        user_says=t["user_says"],
        expected_bot_phrase=t.get("expected_bot_phrase", ""),
        pause_after_bot_seconds=pause,
        trigger_type=trigger,
        timeout_seconds=timeout_sec,
        silence_ms=silence,
        language=lang if isinstance(lang, str) and lang.strip() else None,
        input_type=input_type,
        dtmf_pause_ms=dtmf_pause,
        hangup_after_playback_seconds=hangup_after,
    )


@dataclass
class TestCase:
    """
    Multi-turn test case.
    - description: optional short description of what this test case covers (included in reports).
    - expected_full_transcript: optional full expected bot transcript for the whole conversation (all turns).
      Use this to provide the complete expected transcript in one place. Pronunciation/QA agents use it
      when set; otherwise they fall back to per-turn expected_bot_phrase. When using this, issue reports
      may be global (no turn number) unless the agent segments by expected_bot_phrase to infer turn boundaries.
    """
    name: str
    bot_phone_number: str
    turns: list[Turn]
    language: str = "en"  # default TTS language for user_says (e.g. "en", "es")
    description: str | None = None  # optional: short description of the test (shown in reports)
    expected_full_transcript: str | None = None  # optional: complete expected bot transcript for all turns
    tags: list[str] = field(default_factory=list)  # optional: grouping tags (e.g. "sanity", "regression")
    force_hangup_seconds: int | None = None  # optional: force-terminate call N seconds after last turn completes
    expected_transfer_to: str | None = None  # optional: expected phone number the bot transfers to

    def get_language_for_turn(self, turn: Turn) -> str:
        """Language to use for TTS for this turn (turn override or test case default)."""
        if turn.language and turn.language.strip():
            return turn.language.strip().lower()
        return (self.language or "en").strip().lower()

    @classmethod
    def from_dict(cls, d: dict) -> TestCase:
        turns = [_turn_from_dict(t) for t in d["turns"]]
        lang = d.get("language", "en")
        desc = d.get("description")
        if desc is not None and isinstance(desc, str) and not desc.strip():
            desc = None
        elif desc is not None and not isinstance(desc, str):
            desc = None
        full_transcript = d.get("expected_full_transcript")
        if full_transcript is not None and isinstance(full_transcript, str) and not full_transcript.strip():
            full_transcript = None
        elif full_transcript is not None and not isinstance(full_transcript, str):
            full_transcript = None
        bot_phone = d.get("bot_phone_number") or os.environ.get("BOT_PHONE_NUMBER", "")
        if not bot_phone.strip():
            raise ValueError(
                "bot_phone_number is required: set it in the test case JSON or as BOT_PHONE_NUMBER in .env"
            )
        raw_tags = d.get("tags", [])
        if not isinstance(raw_tags, list):
            raw_tags = []
        tags = [t.strip().lower() for t in raw_tags if isinstance(t, str) and t.strip()]
        force_hangup = d.get("force_hangup_seconds")
        if force_hangup is not None:
            force_hangup = int(force_hangup)
        transfer_to = d.get("expected_transfer_to")
        if transfer_to is not None:
            transfer_to = str(transfer_to).strip() or None
        return cls(
            name=d["name"],
            bot_phone_number=bot_phone.strip(),
            turns=turns,
            language=lang if isinstance(lang, str) else "en",
            description=desc.strip() if desc else None,
            expected_full_transcript=full_transcript,
            tags=tags,
            force_hangup_seconds=force_hangup,
            expected_transfer_to=transfer_to,
        )

    @classmethod
    def load_file(cls, path: str | Path, case_index: int | None = None) -> TestCase:
        """Load one test case from a JSON file.
        If the file is a suite (has top-level "test_cases" array), case_index selects which case (0-based).
        When case_index is None and file is a suite, returns the first case.
        """
        path = Path(path)
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
        if isinstance(data.get("test_cases"), list):
            cases = data["test_cases"]
            if not cases:
                raise ValueError(f"Suite in {path} has empty test_cases")
            idx = 0 if case_index is None else int(case_index)
            if idx < 0 or idx >= len(cases):
                raise ValueError(f"case_index {case_index} out of range for suite ({len(cases)} cases) in {path}")
            return cls.from_dict(cases[idx])
        return cls.from_dict(data)

    @classmethod
    def load_file_cases(cls, path: str | Path) -> list[tuple[str, TestCase]]:
        """Load all test cases from a JSON file. Returns [(test_id_suffix, TestCase), ...].
        For a single-test file, returns [(stem, TestCase)]. For a suite, returns [(stem_0, tc0), (stem_1, tc1), ...].
        test_id_suffix is meant to be used as the full test_id (e.g. call_transfer1_0)."""
        path = Path(path)
        stem = path.stem
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
        if isinstance(data.get("test_cases"), list):
            cases = data["test_cases"]
            return [(f"{stem}_{i}", cls.from_dict(c)) for i, c in enumerate(cases)]
        return [(stem, cls.from_dict(data))]

    def expected_bot_phrases(self) -> list[str]:
        """Ordered list of expected bot phrases (one per turn). Empty string for turns with no assertion."""
        return [t.expected_bot_phrase for t in self.turns]

    def has_any_assertions(self) -> bool:
        """True if at least one turn has a non-empty expected_bot_phrase."""
        return any(t.expected_bot_phrase.strip() for t in self.turns)

    def get_expected_transcript_for_validation(self) -> str | list[str]:
        """
        Get the expected bot transcript for pronunciation/transcript validation.
        - If expected_full_transcript is set, returns that single string (full conversation).
        - Otherwise returns a list of per-turn expected phrases (expected_bot_phrase for each turn).
        Agents can use the single string for one global comparison, or the list for per-turn comparison.
        """
        if self.expected_full_transcript and self.expected_full_transcript.strip():
            return self.expected_full_transcript.strip()
        return self.expected_bot_phrases()
