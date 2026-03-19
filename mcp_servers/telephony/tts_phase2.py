"""Phase 2: TTS to mulaw 8 kHz for Twilio Media Stream. Uses gTTS + pydub; fallback: pyttsx3 (no ffmpeg)."""

from __future__ import annotations

import io
import os
import struct
import sys
import tempfile
import traceback
import wave
from pathlib import Path

_root = Path(__file__).resolve().parent.parent.parent
if str(_root) not in sys.path:
    sys.path.insert(0, str(_root))

import audioop  # stdlib; on Python 3.13+ install audioop-lts (provides audioop)

TARGET_RATE = 8000
# Silence between digit-words (ms). Set PHASE2_DIGIT_PAUSE_MS in .env to tune (e.g. 800 for slower).
DIGIT_PAUSE_MS = int(os.environ.get("PHASE2_DIGIT_PAUSE_MS", "750"))
# Mulaw silence: 0xFF is standard for silence in G.711 μ-law (zero amplitude)
MULAW_SILENCE = 0xFF

# Spoken words for digits 0-9 so TTS says them in the right language (e.g. "1 6 0 2 3" -> "uno seis cero dos tres")
_DIGIT_WORDS: dict[str, list[str]] = {
    "en": ["zero", "one", "two", "three", "four", "five", "six", "seven", "eight", "nine"],
    "es": ["cero", "uno", "dos", "tres", "cuatro", "cinco", "seis", "siete", "ocho", "nueve"],
}


def _digits_to_words(text: str, lang: str, slow: bool = True) -> tuple[str, bool]:
    """
    Convert digit sequences to spoken words. Returns (converted_text, had_digits).
    If slow=True, join digit-words with commas so TTS pauses between numbers.
    """
    if not text or not text.strip():
        return text, False
    lang_key = lang.split("-")[0].lower() if lang else "en"
    words = _DIGIT_WORDS.get(lang_key, _DIGIT_WORDS["en"])
    result = []
    had_digits = False
    for token in text.split():
        if token.isdigit():
            had_digits = True
            digit_words = [words[int(d)] for d in token]
            result.append(", ".join(digit_words) if slow else " ".join(digit_words))
        else:
            result.append(token)
    return " ".join(result), had_digits


def _pcm_16_to_mulaw_8k(pcm: bytes, sample_rate: int) -> bytes:
    """Convert 16-bit mono PCM at any rate to mulaw 8 kHz."""
    if not pcm or len(pcm) % 2 != 0:
        return b""
    n_samples = len(pcm) // 2
    if sample_rate == TARGET_RATE:
        resampled = pcm
    else:
        # Linear interpolation resample to 8 kHz
        new_n = int(n_samples * TARGET_RATE / sample_rate)
        samples = struct.unpack(f"<{n_samples}h", pcm)
        resampled_list = []
        for i in range(new_n):
            t = i * sample_rate / TARGET_RATE
            idx = int(t)
            frac = t - idx
            idx = min(idx, n_samples - 1)
            nxt = min(idx + 1, n_samples - 1)
            s = (1 - frac) * samples[idx] + frac * samples[nxt]
            resampled_list.append(int(s))
        resampled = struct.pack(f"<{len(resampled_list)}h", *resampled_list)
    mulaw_chunks = []
    chunk_size = 1024
    for i in range(0, len(resampled), chunk_size):
        chunk = resampled[i : i + chunk_size]
        if len(chunk) % 2 != 0:
            chunk = chunk + b"\x00"
        if chunk:
            mulaw_chunks.append(audioop.lin2ulaw(chunk, 2))
    return b"".join(mulaw_chunks)


def _tts_gtts_pydub(text: str, lang: str, slow: bool = False) -> bytes | None:
    """gTTS -> mp3 -> pydub -> 8 kHz PCM -> mulaw. slow=True makes speech slower (e.g. for digits)."""
    try:
        from gtts import gTTS
        from pydub import AudioSegment
    except ImportError:
        return None
    try:
        import warnings
        tts = gTTS(text=text, lang=lang, slow=slow)
        mp3_io = io.BytesIO()
        tts.write_to_fp(mp3_io)
        mp3_io.seek(0)
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", RuntimeWarning)
            seg = AudioSegment.from_mp3(mp3_io)
        seg = seg.set_channels(1)
        seg = seg.set_frame_rate(TARGET_RATE)
        pcm = seg.raw_data
        return _pcm_16_to_mulaw_8k(pcm, TARGET_RATE)
    except Exception:
        return None


def _tts_pyttsx3(text: str) -> bytes | None:
    """pyttsx3 -> temp WAV -> 8 kHz mulaw. No ffmpeg. Returns None if pyttsx3 not available or fails."""
    try:
        import pyttsx3
    except ImportError:
        return None
    if not text or not text.strip():
        return b""
    wav_path = None
    com_initialized = False
    try:
        # On Windows, COM must be initialized per-thread (Flask/WebSocket runs in background threads)
        if sys.platform == "win32":
            try:
                import pythoncom
                pythoncom.CoInitialize()
                com_initialized = True
            except Exception:
                pass
        with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as f:
            wav_path = f.name
        engine = pyttsx3.init()
        try:
            engine.save_to_file(text.strip(), wav_path)
            engine.runAndWait()
        finally:
            try:
                engine.stop()
            except Exception:
                pass
        with wave.open(wav_path, "rb") as wav:
            rate = wav.getframerate()
            nch = wav.getnchannels()
            pcm = wav.readframes(wav.getnframes())
            if nch == 2:
                # Stereo -> mono: average L/R (16-bit little-endian)
                n_samples = len(pcm) // 2
                samples = struct.unpack(f"<{n_samples}h", pcm)
                mono = [
                    (samples[i] + samples[i + 1]) // 2
                    for i in range(0, n_samples, 2)
                ]
                pcm = struct.pack(f"<{len(mono)}h", *mono)
            elif nch != 1:
                return None
        if not pcm:
            return b""
        return _pcm_16_to_mulaw_8k(pcm, rate)
    except Exception as e:
        try:
            msg = str(e).strip() or repr(e) or type(e).__name__
            print(f"TTS pyttsx3 fallback failed: {type(e).__name__}: {msg}", file=sys.stderr)
            tb = traceback.format_exc()
            if tb and tb.strip():
                print(tb, file=sys.stderr)
        except Exception:
            pass
        return None
    finally:
        if com_initialized:
            try:
                import pythoncom
                pythoncom.CoUninitialize()
            except Exception:
                pass
        if wav_path:
            try:
                Path(wav_path).unlink(missing_ok=True)
            except Exception:
                pass


def _tts_single_to_mulaw(text: str, lang: str, slow: bool) -> bytes | None:
    """Return mulaw bytes for one phrase. On Windows without ffmpeg, try pyttsx3 first to avoid pydub/ffmpeg."""
    # On Windows, try pyttsx3 first so we don't require ffmpeg (pydub will warn/fail without it)
    if sys.platform == "win32":
        out = _tts_pyttsx3(text)
        if out is not None:
            return out
    out = _tts_gtts_pydub(text, lang, slow=slow)
    if out is not None:
        return out
    if sys.platform != "win32":
        out = _tts_pyttsx3(text)
        if out is not None:
            return out
    return None


def text_to_mulaw_8k(text: str, lang: str = "en") -> bytes:
    """
    Convert text to mulaw 8 kHz mono audio suitable for Twilio Media Stream.
    Digits are converted to words in the target language; when the phrase contains digits,
    each digit-word is spoken separately with a pause in between (slower, clearer for Spanish etc.).
    """
    if not text or not text.strip():
        return b""
    text, had_digits = _digits_to_words(text.strip(), lang, slow=True)
    use_slow = had_digits

    # When we have digit-words (comma-separated), speak each segment with explicit silence between for a slower read
    if had_digits and "," in text:
        parts = [p.strip() for p in text.split(",") if p.strip()]
        if len(parts) > 1:
            pause_bytes = bytes([MULAW_SILENCE] * (TARGET_RATE * DIGIT_PAUSE_MS // 1000))
            chunks = []
            for i, part in enumerate(parts):
                mulaw = _tts_single_to_mulaw(part, lang, slow=True)
                if not mulaw:
                    break
                chunks.append(mulaw)
                if i < len(parts) - 1:
                    chunks.append(pause_bytes)
            else:
                # Loop completed without break: all segments succeeded
                try:
                    print(f"TTS: digits in {len(parts)} segments with {DIGIT_PAUSE_MS}ms pauses", file=sys.stderr)
                except Exception:
                    pass
                return b"".join(chunks)
            # fallback: one or more segments failed (e.g. gTTS needs ffmpeg for segment path)
            try:
                print("TTS: digit-segment path failed, speaking digits as single phrase", file=sys.stderr)
            except Exception:
                pass
        # single segment or fallback: treat as normal
    # Single phrase (no digits or one segment)
    if sys.platform == "win32":
        out = _tts_pyttsx3(text)
        if out is not None:
            return out
        out = _tts_gtts_pydub(text, lang, slow=use_slow)
        if out is not None:
            return out
    else:
        out = _tts_gtts_pydub(text, lang, slow=use_slow)
        if out is not None:
            return out
        out = _tts_pyttsx3(text)
        if out is not None:
            return out
    raise RuntimeError(
        "Phase 2 TTS failed (this is for playing user speech during the call; STT in .env is for transcription after). "
        "Install ffmpeg so gtts+pydub works, or fix pyttsx3 (see 'TTS pyttsx3 fallback failed' traceback above for the actual error). "
        "On Windows, pyttsx3 uses SAPI—ensure a voice is installed in Settings > Time & language > Speech."
    )
