"""Curated voice catalog for SwaraMP3 Telugu and English neural TTS."""

from __future__ import annotations

from typing import TypedDict


class VoiceDefinition(TypedDict):
    """Metadata and preview script for a curated edge-tts neural voice."""

    id: str
    language: str
    gender: str
    label: str
    region: str
    sample_text: str


VOICES: list[VoiceDefinition] = [
    {
        "id": "te-IN-MohanNeural",
        "language": "te",
        "gender": "male",
        "label": "Mohan",
        "region": "Telugu (India)",
        "sample_text": "నమస్కారం! నేను మోహన్. మీ తెలుగు వ్యాసాలు మరియు ట్రాన్స్‌క్రిప్ట్‌లను స్పష్టమైన ఆడియోగా మార్చడానికి నేను సిద్ధంగా ఉన్నాను.",
    },
    {
        "id": "te-IN-ShrutiNeural",
        "language": "te",
        "gender": "female",
        "label": "Shruti",
        "region": "Telugu (India)",
        "sample_text": "నమస్కారం! నేను శ్రుతి. మీరు చదవాలనుకునే తెలుగు పాఠ్యాన్ని సహజమైన మరియు మధురమైన స్వరంతో వినిపిస్తాను.",
    },
    {
        "id": "en-IN-PrabhatNeural",
        "language": "en",
        "gender": "male",
        "label": "Prabhat",
        "region": "English (India)",
        "sample_text": "Hello! I am Prabhat. I convert your English transcripts and study notes into clear, natural-sounding MP3 audio.",
    },
    {
        "id": "en-IN-NeerjaNeural",
        "language": "en",
        "gender": "female",
        "label": "Neerja",
        "region": "English (India)",
        "sample_text": "Hello! I am Neerja. Paste any lecture transcript or article, and I will narrate it smoothly for easy listening.",
    },
    {
        "id": "en-US-AndrewMultilingualNeural",
        "language": "en",
        "gender": "male",
        "label": "Andrew",
        "region": "English (US)",
        "sample_text": "Hi there! I am Andrew, a multilingual voice ready to deliver warm and articulate narration for your transcripts.",
    },
    {
        "id": "en-US-AvaMultilingualNeural",
        "language": "en",
        "gender": "female",
        "label": "Ava",
        "region": "English (US)",
        "sample_text": "Hi there! I am Ava, a multilingual voice designed to make long-form reading effortless and engaging.",
    },
]

VOICES_BY_ID: dict[str, VoiceDefinition] = {voice["id"]: voice for voice in VOICES}

DEFAULT_VOICE_BY_SCRIPT: dict[str, str] = {
    "telugu": "te-IN-MohanNeural",
    "english": "en-IN-PrabhatNeural",
    "mixed": "en-IN-PrabhatNeural",
}


def get_voice(voice_id: str) -> VoiceDefinition:
    """Return the voice metadata for ``voice_id`` or raise ``KeyError``."""
    if voice_id not in VOICES_BY_ID:
        raise KeyError(f"Unsupported voice_id: {voice_id}")
    return VOICES_BY_ID[voice_id]


def resolve_voice_id(voice_id: str | None, detected_script: str) -> str:
    """Resolve an explicit ``voice_id`` or pick a sensible default for the script."""
    if voice_id:
        if voice_id not in VOICES_BY_ID:
            raise ValueError(f"Unsupported voice_id: {voice_id}")
        return voice_id
    return DEFAULT_VOICE_BY_SCRIPT.get(detected_script, "en-IN-PrabhatNeural")
