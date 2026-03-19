"""
Phase 2: WebSocket handler for Twilio Media Stream.
VAD (silence detection) on inbound audio; state machine; play TTS when silence detected.
"""

from __future__ import annotations

import base64
import json
import os
import sys
import threading
import time
from pathlib import Path

_root = Path(__file__).resolve().parent.parent.parent
if str(_root) not in sys.path:
    sys.path.insert(0, str(_root))

import audioop  # stdlib; on Python 3.13+ install audioop-lts (provides audioop)

from shared.test_case_schema import TestCase
from mcp_servers.telephony.tts_phase2 import text_to_mulaw_8k
from mcp_servers.telephony.dtmf import dtmf_to_mulaw_8k
from mcp_servers.telephony.tools import hang_up_call

# Chunk duration at 8kHz mulaw: 1 byte per sample, 8000 bytes/sec -> 160 bytes = 20ms
CHUNK_MS = 20
BYTES_PER_MS = 8  # 8000 samples/sec, 1 byte/sample -> 8 bytes/ms


class StreamHandler:
    """Handles one Twilio Media Stream: per-turn trigger (timeout or silence), TTS playback."""

    def __init__(
        self,
        test_case: TestCase,
        silence_duration_ms: int = 800,
        energy_threshold: int = 300,
    ):
        self.test_case = test_case
        self.silence_duration_ms = silence_duration_ms
        self.energy_threshold = energy_threshold
        self.stream_sid: str | None = None
        self.call_sid: str | None = None
        self.turn_index = 0
        self.state = "LISTENING"  # LISTENING | PLAYING
        self.silence_start_ms: float | None = None
        self.wait_start_ms: float | None = None  # when we started waiting (for timeout trigger)
        self.last_media_ms = 0.0
        self.heard_speech = False  # for silence trigger: only play after bot has spoken

    def _energy(self, mulaw_bytes: bytes) -> float:
        """RMS energy of mulaw chunk (convert to linear then compute)."""
        if not mulaw_bytes:
            return 0.0
        try:
            linear = audioop.ulaw2lin(mulaw_bytes, 2)  # 2 = 16-bit linear output
            rms = audioop.rms(linear, 2)
            return float(rms)
        except Exception:
            return 0.0

    def _on_media(self, payload_b64: str, track: str) -> list[dict] | None:
        """
        Process inbound media. Returns list of Twilio media/mark messages to send, or None.
        Per-turn trigger: "timeout" (play after N seconds) or "silence" (play after N ms of silence).
        """
        if track != "inbound":
            return None
        try:
            raw = base64.b64decode(payload_b64)
        except Exception:
            return None
        energy = self._energy(raw)
        now_ms = time.time() * 1000

        if self.state == "PLAYING":
            return None
        if self.turn_index >= len(self.test_case.turns):
            return None

        turn = self.test_case.turns[self.turn_index]

        if turn.trigger_type == "timeout":
            # Play user input after specified seconds from wait_start_ms
            if self.wait_start_ms is not None:
                elapsed_ms = now_ms - self.wait_start_ms
                if elapsed_ms >= turn.get_timeout_seconds() * 1000:
                    self.state = "PLAYING"
                    self.wait_start_ms = None
                    return self._build_play_messages()
            return None

        # trigger_type == "silence": optionally wait timeout_seconds first, then play after speech + silence_ms.
        # Track speech/silence even during the initial delay so we don't miss the bot speaking.
        past_initial_delay = True
        if self.wait_start_ms is not None:
            elapsed_ms = now_ms - self.wait_start_ms
            min_wait_ms = turn.get_timeout_seconds() * 1000
            if elapsed_ms < min_wait_ms:
                past_initial_delay = False

        if energy > self.energy_threshold:
            self.heard_speech = True
            self.silence_start_ms = None
        elif self.heard_speech and energy <= self.energy_threshold:
            silence_ms = turn.get_silence_ms()
            if self.silence_start_ms is None:
                self.silence_start_ms = now_ms
            elif past_initial_delay and (now_ms - self.silence_start_ms) >= silence_ms:
                self.state = "PLAYING"
                self.silence_start_ms = None
                self.heard_speech = False
                self.wait_start_ms = None
                return self._build_play_messages()
        else:
            self.silence_start_ms = None

        return None

    def _build_play_messages(self) -> list[dict]:
        """Generate media + mark messages for the next turn (TTS or DTMF)."""
        turn = self.test_case.turns[self.turn_index]
        self.turn_index += 1
        if getattr(turn, "input_type", "tts") == "dtmf":
            try:
                pause_ms = int(turn.get_dtmf_pause_ms())
                digits_str = turn.user_says if isinstance(turn.user_says, str) else "".join(str(c) for c in turn.user_says)
                mulaw = dtmf_to_mulaw_8k(digits_str, pause_ms=pause_ms)
            except Exception as e:
                print(f"DTMF failed for turn {self.turn_index}: {e}", file=sys.stderr)
                self.state = "LISTENING"
                return []
        else:
            lang = self.test_case.get_language_for_turn(turn)
            try:
                mulaw = text_to_mulaw_8k(turn.user_says, lang=lang)
            except Exception as e:
                print(f"TTS failed for turn {self.turn_index}: {e}", file=sys.stderr)
                self.state = "LISTENING"
                return []
        if not mulaw or not self.stream_sid:
            self.state = "LISTENING"
            return []

        # Send audio: one media message per chunk. For DTMF use a single payload so Twilio
        # reliably plays it (some setups drop or misorder many small messages).
        is_dtmf = getattr(turn, "input_type", "tts") == "dtmf"
        if is_dtmf:
            # Single media message for full DTMF (matches Twilio bidirectional examples)
            payload_b64 = base64.b64encode(mulaw).decode("ascii")
            messages = [
                {"event": "media", "streamSid": self.stream_sid, "media": {"payload": payload_b64}},
            ]
            print(f"Stream: sending DTMF ({len(mulaw)} bytes, 1 media + 1 mark)", file=sys.stderr)
        else:
            if os.environ.get("VOICE_DEBUG_STREAM"):
                preview = (turn.user_says or "")[:60] + ("..." if len(turn.user_says or "") > 60 else "")
                print(f"Stream: playing TTS for turn (user_says={preview!r})", file=sys.stderr)
            chunk_size = 320
            messages = []
            for i in range(0, len(mulaw), chunk_size):
                chunk = mulaw[i : i + chunk_size]
                b64 = base64.b64encode(chunk).decode("ascii")
                messages.append({
                    "event": "media",
                    "streamSid": self.stream_sid,
                    "media": {"payload": b64},
                })
        mark_name = f"turn_{self.turn_index}"
        messages.append({
            "event": "mark",
            "streamSid": self.stream_sid,
            "mark": {"name": mark_name},
        })
        return messages

    def on_mark(self, name: str) -> None:
        """Twilio echoed our mark -> playback done -> back to LISTENING."""
        if self.state == "PLAYING":
            # Turn that just finished is turn_index - 1 (turn_index was incremented in _build_play_messages)
            just_finished = self.turn_index - 1
            if just_finished >= 0 and just_finished < len(self.test_case.turns):
                turn = self.test_case.turns[just_finished]
                sec = getattr(turn, "hangup_after_playback_seconds", None)
                if sec is not None and sec >= 0 and self.call_sid:
                    def _hangup_later():
                        time.sleep(sec)
                        try:
                            hang_up_call(self.call_sid)
                        except Exception as e:
                            print(f"Stream: hangup after playback failed: {e}", file=sys.stderr)
                    t = threading.Thread(target=_hangup_later, daemon=True)
                    t.start()
            self.state = "LISTENING"
            self.wait_start_ms = time.time() * 1000  # start timer for next turn (timeout trigger)

    def handle_message(self, data: dict, ws_send) -> None:
        """Process one WebSocket message from Twilio; send responses via ws_send(message)."""
        event = data.get("event")
        if event == "connected":
            pass
        elif event == "start":
            start_payload = data.get("start") or {}
            self.stream_sid = start_payload.get("streamSid") or data.get("streamSid")
            self.call_sid = start_payload.get("callSid") or data.get("callSid")
            self.wait_start_ms = time.time() * 1000  # for turn 0 timeout trigger
            if os.environ.get("VOICE_DEBUG_STREAM"):
                turn0 = self.test_case.turns[0] if self.test_case.turns else None
                timeout_s = turn0.get_timeout_seconds() if turn0 else 0
                print(f"Stream started: test_case={self.test_case.name!r} turns={len(self.test_case.turns)} timeout_seconds={timeout_s} call_sid={self.call_sid}", file=sys.stderr)
        elif event == "media":
            payload = (data.get("media") or {}).get("payload")
            track = (data.get("media") or {}).get("track", "inbound")
            if payload and self.stream_sid:
                to_send = self._on_media(payload, track)
                if to_send:
                    for msg in to_send:
                        ws_send(json.dumps(msg))
        elif event == "mark":
            name = (data.get("mark") or {}).get("name", "")
            self.on_mark(name)
        elif event in ("stop", "closed"):
            pass


def load_test_case_for_stream(test_id: str, config_dir: Path, case_index: int | None = None) -> TestCase | None:
    """Load test case by test_id (same logic as webhook). When file is a suite (test_cases array), case_index selects the case."""
    path = config_dir / f"{test_id}.json"
    if not path.exists():
        path = config_dir / f"{test_id}_test_case.json"
    if not path.exists():
        return None
    return TestCase.load_file(path, case_index=case_index)
