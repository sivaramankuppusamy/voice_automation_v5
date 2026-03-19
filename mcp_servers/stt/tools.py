"""STT tool implementations - Deepgram and AssemblyAI. Transcribe from URL or file."""

from __future__ import annotations

import os
import sys
from pathlib import Path

_root = Path(__file__).resolve().parent.parent.parent
if str(_root) not in sys.path:
    sys.path.insert(0, str(_root))

from dotenv import load_dotenv
load_dotenv(_root / ".env")

# Provider: "deepgram" | "assemblyai". Set STT_PROVIDER in .env to switch.
def _get_provider() -> str:
    p = (os.environ.get("STT_PROVIDER") or "deepgram").strip().lower()
    return p if p in ("deepgram", "assemblyai") else "deepgram"


def _get_deepgram_api_key() -> str:
    key = os.environ.get("DEEPGRAM_API_KEY")
    if not key:
        raise RuntimeError("DEEPGRAM_API_KEY must be set when STT_PROVIDER=deepgram")
    return key


def _get_assemblyai_api_key() -> str:
    key = os.environ.get("ASSEMBLYAI_API_KEY")
    if not key:
        raise RuntimeError("ASSEMBLYAI_API_KEY must be set when STT_PROVIDER=assemblyai")
    return key


def _get_deepgram_language() -> str:
    """Language for Deepgram: en, es, multi, etc. Use 'multi' for mixed English+Spanish (code-switching)."""
    lang = (os.environ.get("STT_LANGUAGE") or "en").strip().lower()
    return lang or "en"


def _transcribe_with_deepgram(audio_source: str, is_url: bool) -> dict:
    """Use Deepgram SDK to transcribe. audio_source is URL or file path. Compatible with deepgram-sdk v6."""
    try:
        from deepgram import DeepgramClient
    except ImportError:
        raise RuntimeError("Install deepgram-sdk: pip install deepgram-sdk")

    api_key = _get_deepgram_api_key()
    client = DeepgramClient(api_key=api_key)
    language = _get_deepgram_language()

    kwargs = {"model": "nova-3", "smart_format": True, "language": language}

    if is_url:
        response = client.listen.v1.media.transcribe_url(url=audio_source, **kwargs)
    else:
        with open(audio_source, "rb") as f:
            payload = f.read()
        response = client.listen.v1.media.transcribe_file(request=payload, **kwargs)

    # Parse response (deepgram-sdk v6; structure may vary)
    transcript = ""
    words = []
    confidence = None

    def _find_transcript_in(obj):
        """Recursively find first dict key 'transcript' with a string value."""
        if isinstance(obj, dict):
            if "transcript" in obj and isinstance(obj["transcript"], str) and obj["transcript"].strip():
                return obj["transcript"]
            for v in obj.values():
                out = _find_transcript_in(v)
                if out:
                    return out
        elif isinstance(obj, (list, tuple)):
            for v in obj:
                out = _find_transcript_in(v)
                if out:
                    return out
        elif hasattr(obj, "transcript") and isinstance(getattr(obj, "transcript", None), str):
            t = getattr(obj, "transcript", "")
            if t.strip():
                return t
        elif hasattr(obj, "model_dump"):
            return _find_transcript_in(obj.model_dump())
        return None

    try:
        if hasattr(response, "results") and response.results:
            channels = getattr(response.results, "channels", None)
            if not isinstance(channels, (list, tuple)) and channels is not None:
                channels = [channels]
            if channels and len(channels) > 0:
                channel = channels[0]
                alts = getattr(channel, "alternatives", None)
                if alts and len(alts) > 0:
                    alt = alts[0]
                    transcript = getattr(alt, "transcript", "") or ""
                    confidence = getattr(alt, "confidence", None)
                    word_list = getattr(alt, "words", None)
                    if word_list:
                        words = [
                            {"word": getattr(w, "word", str(w)), "start": getattr(w, "start", None), "end": getattr(w, "end", None)}
                            for w in word_list
                        ]
        if not transcript and hasattr(response, "model_dump"):
            data = response.model_dump()
            transcript = _find_transcript_in(data)
        if not transcript and hasattr(response, "to_dict"):
            transcript = _find_transcript_in(response.to_dict())
        if not transcript:
            transcript = _find_transcript_in(response) or ""
    except Exception:
        pass
    if not transcript:
        transcript = ""

    return {"transcript": transcript, "words": words, "confidence": confidence}


def _transcribe_with_assemblyai(audio_source: str, is_url: bool) -> dict:
    """Use AssemblyAI SDK to transcribe. audio_source is URL or file path. Returns same shape as Deepgram."""
    try:
        import assemblyai as aai
    except ImportError:
        raise RuntimeError("Install assemblyai: pip install assemblyai")

    aai.settings.api_key = _get_assemblyai_api_key()
    # API requires speech_models to be a non-empty list (e.g. "universal-2", "universal-3-pro")
    config = aai.TranscriptionConfig(speech_models=["universal-2"])
    transcriber = aai.Transcriber(config=config)
    transcript_obj = transcriber.transcribe(audio_source)

    transcript = ""
    words = []
    confidence = None

    status = getattr(transcript_obj, "status", None)
    err = getattr(transcript_obj, "error", None)
    if status == "error" or (hasattr(aai, "TranscriptStatus") and status == aai.TranscriptStatus.error) or err:
        return {
            "transcript": "",
            "words": [],
            "confidence": None,
            "error": err or "Transcription failed",
        }
    if hasattr(transcript_obj, "text") and transcript_obj.text:
        transcript = transcript_obj.text.strip()
    if hasattr(transcript_obj, "words") and transcript_obj.words:
        words = [
            {"word": getattr(w, "text", str(w)), "start": getattr(w, "start", None), "end": getattr(w, "end", None)}
            for w in transcript_obj.words
        ]
    if hasattr(transcript_obj, "confidence") and transcript_obj.confidence is not None:
        confidence = transcript_obj.confidence

    return {"transcript": transcript, "words": words, "confidence": confidence}


def _transcribe(audio_source: str, is_url: bool) -> dict:
    """Dispatch to configured STT provider (Deepgram or AssemblyAI)."""
    provider = _get_provider()
    if provider == "assemblyai":
        return _transcribe_with_assemblyai(audio_source, is_url)
    return _transcribe_with_deepgram(audio_source, is_url)


def transcribe_audio_url(recording_url: str) -> dict:
    """
    Send a recording URL to the configured STT provider and return transcript.
    URL must be publicly reachable. For Twilio recordings use transcribe_audio_file with a downloaded file.
    """
    return _transcribe(recording_url, is_url=True)


def transcribe_audio_file(file_path: str) -> dict:
    """Send a local audio file to the configured STT provider and return transcript."""
    path = Path(file_path)
    if not path.exists():
        return {"error": f"File not found: {file_path}", "transcript": ""}
    return _transcribe(str(path.resolve()), is_url=False)
