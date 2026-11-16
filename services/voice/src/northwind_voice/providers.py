"""Speech-to-text and text-to-speech, behind LiveKit's own interfaces (ADR 0009).

`openai` uses the existing key; another provider is another branch here, nothing else
changes. Without it (`scripted`), the worker cannot hear or speak: for running the
pipeline's code paths without a key.
"""

from typing import Any

from livekit.agents import stt, tts
from livekit.plugins import openai

from northwind_voice.config import VoiceSettings


class SpeechNotConfiguredError(RuntimeError):
    pass


def speech(settings: VoiceSettings) -> tuple[stt.STT[Any], tts.TTS[Any]]:
    if settings.voice_speech_provider != "openai":
        raise SpeechNotConfiguredError("the scripted provider exists only in tests")
    if settings.openai_api_key is None:
        raise SpeechNotConfiguredError("OPENAI_API_KEY is not set")
    key = settings.openai_api_key.get_secret_value()
    return (
        openai.STT(model=settings.voice_stt_model, language="en", api_key=key),
        openai.TTS(model=settings.voice_tts_model, voice=settings.voice_tts_voice, api_key=key),
    )
