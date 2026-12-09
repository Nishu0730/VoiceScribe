import asyncio
import importlib.metadata as md
import os

from dotenv import load_dotenv
from google import genai
from google.genai import types

load_dotenv()
print("google-genai version:", md.version("google-genai"))

client = genai.Client(
    api_key=os.getenv("GEMINI_API_KEY"),
    http_options=types.HttpOptions(api_version="v1beta"),
)

print("\nModels on your key with 'transcribe' or 'live' in the name:")
try:
    for m in client.models.list():
        n = m.name or ""
        if "transcribe" in n or "live" in n:
            print(" ", n)
except Exception as e:
    print("  could not list models:", repr(e)[:200])


async def main():
    cfg = types.LiveConnectConfig(
        response_modalities=["TEXT"],
        input_audio_transcription=types.AudioTranscriptionConfig(language_codes=[]),
    )
    model = os.getenv("GEMINI_MODEL", "gemini-3.5-transcribe-live")
    async with client.aio.live.connect(model=model, config=cfg):
        print("\n✅ Connected to", model)


try:
    asyncio.run(main())
except Exception as e:
    print("\n❌ Failed:", repr(e)[:300])