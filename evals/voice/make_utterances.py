"""Records the customer's side of the voice measurement once (evals/voice/measure.py).

    uv run python evals/voice/make_utterances.py   # PAID: one text-to-speech call per line

Reads evals/voice/utterances.json and writes evals/voice/utterances/<n>.pcm: 24 kHz,
16-bit, mono, as OpenAI's text-to-speech returns it. The voice differs from the
agent's, so the two are easy to tell apart. Fictional words only; the files are
committed, so every run plays the same audio.
"""

import json
from pathlib import Path

from openai import OpenAI

from northwind_voice.config import VoiceSettings

HERE = Path(__file__).parent


def main() -> None:
    script = json.loads((HERE / "utterances.json").read_text())
    settings = VoiceSettings()
    assert settings.openai_api_key is not None, "OPENAI_API_KEY is not set"  # noqa: S101
    client = OpenAI(api_key=settings.openai_api_key.get_secret_value())
    out = HERE / "utterances"
    out.mkdir(exist_ok=True)
    lines = [*script["turns"], script["interruption"]]
    for number, text in enumerate(lines):
        audio = client.audio.speech.create(
            model=settings.voice_tts_model,
            voice=script["voice"],
            input=text,
            response_format="pcm",
        )
        (out / f"{number}.pcm").write_bytes(audio.content)
        print(number, len(audio.content) // 48_000, "s")  # noqa: T201 - progress


if __name__ == "__main__":
    main()
