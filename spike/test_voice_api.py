"""验证 /api/v1/voice/turn：用 TTS 造一段用户语音，走完整语音回合。"""

from __future__ import annotations

import asyncio
import base64
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import httpx  # noqa: E402

from rana.config import env  # noqa: E402
from rana.voice import VoiceClient  # noqa: E402

BASE = "http://127.0.0.1:8089"


async def main() -> None:
    client = VoiceClient(
        base_url=env("AGENT_MIMO_BASE_URL"),
        api_key=env("AGENT_MIMO_API_KEY"),
        asr_model=env("AGENT_MIMO_ASR_MODEL", "mimo-v2.5-asr"),
        tts_model=env("AGENT_MIMO_TTS_MODEL", "mimo-v2.5-tts"),
    )
    try:
        user_audio = await client.speak("工作区里现在有哪些文件？")
    finally:
        await client.aclose()

    payload = {
        "conversation_id": "voice-1",
        "audio_base64": base64.b64encode(user_audio).decode(),
        "format": "pcm16",
        "sample_rate": 24000,
    }
    async with httpx.AsyncClient(base_url=BASE, trust_env=False, timeout=300) as http:
        response = await http.post("/api/v1/voice/turn", json=payload)
        response.raise_for_status()
        data = response.json()
        print("transcript:", data["transcript"])
        print("reply     :", data["reply"])
        for index, item in enumerate(data["utterances"]):
            size = len(base64.b64decode(item["audio_base64"]))
            print(f"  utterance[{index}] {size:>7} bytes  {item['text']}")

        if data["utterances"]:
            wav = base64.b64decode(data["utterances"][0]["audio_base64"])
            Path("spike/_reply_utt0.pcm").write_bytes(wav)


if __name__ == "__main__":
    asyncio.run(main())
