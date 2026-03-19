"""Generate DTMF (touch-tone) audio as mulaw 8 kHz for Twilio Media Stream or Play."""

from __future__ import annotations

import math
import os
import sys
from pathlib import Path

_root = Path(__file__).resolve().parent.parent.parent
if str(_root) not in sys.path:
    sys.path.insert(0, str(_root))

import audioop  # stdlib; on Python 3.13+ use audioop-lts

SAMPLE_RATE = 8000
# Standard DTMF frequencies (Hz): (low, high) per key
DTMF_FREQS = {
    "1": (697, 1209), "2": (697, 1336), "3": (697, 1477),
    "4": (770, 1209), "5": (770, 1336), "6": (770, 1477),
    "7": (852, 1209), "8": (852, 1336), "9": (852, 1477),
    "*": (941, 1209), "0": (941, 1336), "#": (941, 1477),
}
# Default: tone length and pause between digits (ms). Pause ensures keys aren't sent continuously.
DEFAULT_TONE_MS = int(os.environ.get("DTMF_TONE_MS", "70"))
DEFAULT_PAUSE_MS = int(os.environ.get("DTMF_PAUSE_MS", "300"))
MULAW_SILENCE = 0xFF


def _make_tone(freq: int, duration_ms: int, sample_rate: int) -> bytes:
    """Generate a single sine wave as 16-bit mono PCM (little-endian)."""
    if isinstance(duration_ms, (list, tuple)):
        duration_ms = int(duration_ms[0]) if duration_ms else 70
    else:
        duration_ms = int(duration_ms)
    if isinstance(freq, (list, tuple)):
        freq = int(freq[0]) if freq else 697
    else:
        freq = int(freq)
    n_samples = int(sample_rate * duration_ms / 1000)
    scale = 0.3 * (2**14)  # amplitude to avoid clipping when mixing two tones
    pcm = []
    for i in range(n_samples):
        t = i / sample_rate
        sample = int(scale * math.sin(2 * math.pi * freq * t))
        pcm.append(max(-32768, min(32767, sample)))
    # bytes() needs iterable of ints 0-255; 16-bit little-endian = low byte then high byte
    return bytes(b for s in pcm for b in (s & 0xFF, (s >> 8) & 0xFF))


def _mix_pcm(a: bytes, b: bytes) -> bytes:
    """Mix two 16-bit mono PCM streams (same length)."""
    n = len(a) // 2
    out = []
    for i in range(n):
        s1 = int.from_bytes(a[i * 2 : i * 2 + 2], "little", signed=True)
        s2 = int.from_bytes(b[i * 2 : i * 2 + 2], "little", signed=True)
        mixed = max(-32768, min(32767, (s1 + s2) // 2))
        out.append(mixed & 0xFF)
        out.append((mixed >> 8) & 0xFF)
    return bytes(out)


def _pcm_to_mulaw(pcm: bytes) -> bytes:
    """Convert 16-bit PCM to mulaw."""
    out = []
    chunk_size = 1024
    for i in range(0, len(pcm), chunk_size):
        chunk = pcm[i : i + chunk_size]
        if len(chunk) % 2:
            chunk += b"\x00"
        if chunk:
            out.append(audioop.lin2ulaw(chunk, 2))
    return b"".join(out)


def dtmf_digits_from_user_says(user_says: str) -> str:
    """Extract DTMF-allowed characters (0-9, *, #) from user_says. Ignores spaces."""
    allowed = set("0123456789*#")
    return "".join(c for c in user_says if c in allowed)


def _coerce_ms(value: int | float | None, default: int) -> int:
    """Coerce to int (ms). Handle tuple/list from config by taking first element until scalar."""
    if value is None:
        return default
    while isinstance(value, (list, tuple)) and value:
        value = value[0]
    return max(0, int(value))


def dtmf_to_mulaw_8k(
    digits: str,
    tone_ms: int | None = None,
    pause_ms: int | None = None,
) -> bytes:
    """
    Generate DTMF audio as mulaw 8 kHz. Each digit is a tone burst followed by silence (pause).
    This avoids sending keypresses continuously without breaks.
    """
    if not isinstance(digits, str):
        digits = "".join(str(c) for c in digits) if digits else ""
    tone_ms = _coerce_ms(tone_ms, DEFAULT_TONE_MS)
    pause_ms = _coerce_ms(pause_ms, DEFAULT_PAUSE_MS)
    tone_ms = max(40, min(200, tone_ms))
    pause_ms = max(50, min(2000, pause_ms))

    digits = dtmf_digits_from_user_says(digits)
    if not digits:
        return b""

    silence_samples = int(SAMPLE_RATE * pause_ms / 1000)
    silence_mulaw = bytes([MULAW_SILENCE] * silence_samples)

    result = []
    for char in digits:
        if char not in DTMF_FREQS:
            continue
        low_f, high_f = DTMF_FREQS[char]
        low_pcm = _make_tone(low_f, tone_ms, SAMPLE_RATE)
        high_pcm = _make_tone(high_f, tone_ms, SAMPLE_RATE)
        mixed = _mix_pcm(low_pcm, high_pcm)
        result.append(_pcm_to_mulaw(mixed))
        result.append(silence_mulaw)

    if result:
        result.pop()  # no silence after last digit
    return b"".join(result)


def _dtmf_to_pcm_8k(digits: str, tone_ms: int, pause_ms: int) -> bytes:
    """Generate DTMF as 16-bit mono PCM 8 kHz (for WAV export)."""
    digits = dtmf_digits_from_user_says(digits)
    if not digits:
        return b""
    silence_samples = int(SAMPLE_RATE * pause_ms / 1000) * 2  # bytes
    silence_pcm = b"\x00\x00" * (silence_samples // 2)

    result = []
    for char in digits:
        if char not in DTMF_FREQS:
            continue
        low_f, high_f = DTMF_FREQS[char]
        low_pcm = _make_tone(low_f, tone_ms, SAMPLE_RATE)
        high_pcm = _make_tone(high_f, tone_ms, SAMPLE_RATE)
        result.append(_mix_pcm(low_pcm, high_pcm))
        result.append(silence_pcm)
    if result:
        result.pop()
    return b"".join(result)


def dtmf_to_wav_bytes(digits: str, tone_ms: int = 70, pause_ms: int = 300) -> bytes:
    """Return a WAV file (16-bit mono 8 kHz) containing DTMF with pauses. For Phase 1 <Play>."""
    tone_ms = max(40, min(200, tone_ms))
    pause_ms = max(50, min(2000, pause_ms))
    pcm = _dtmf_to_pcm_8k(digits, tone_ms, pause_ms)
    if not pcm:
        return b""
    # WAV header: 44 bytes
    n = len(pcm)
    import struct
    header = b"RIFF"
    header += struct.pack("<I", 36 + n)
    header += b"WAVE"
    header += b"fmt "
    header += struct.pack("<I", 16)
    header += struct.pack("<HH", 1, 1)  # PCM, mono
    header += struct.pack("<I", SAMPLE_RATE)
    header += struct.pack("<I", SAMPLE_RATE * 2)
    header += struct.pack("<HH", 2, 16)
    header += b"data"
    header += struct.pack("<I", n)
    return header + pcm
