"""
Pronunciation & transcript validation agent.

Compares actual STT transcript to expected bot response with focus on:
- Missing / wrong / extra words (possible mispronunciation)
- Entity correctness: numbers, currency (pronunciation only), account names,
  credit union names, phone numbers, ATM/address.
"""

from analysis.pronunciation_agent.analyzer import analyze_transcript

__all__ = ["analyze_transcript"]
