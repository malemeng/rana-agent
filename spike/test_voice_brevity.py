"""对比：语音通道下回答的长短与音频时长（改造前后同一问题）。"""

from __future__ import annotations

import asyncio
import base64
import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import websockets  # noqa: E402

from rana.config import env  # noqa: E402
from rana.voice import VoiceClient  # noqa: E402

CONV = sys.argv[1] if len(sys.argv) > 1 else "brevity"
URL = f"ws://127.0.0.1:8091/ws/voice?conversation_id={CONV}&sample_rate=24000"


async def main() -> None:
    client = VoiceClient(
        base_url=env("AGENT_MIMO_BASE_URL"),
        api_key=env("AGENT_MIMO_API_KEY"),
        asr_model=env("AGENT_MIMO_ASR_MODEL", "mimo-v2.5-asr"),
        tts_model=env("AGENT_MIMO_TTS_MODEL", "mimo-v2.5-tts"),
    )
    try:
        audio = await client.speak("工作区里现在有哪些文件？")
    finally:
        await client.aclose()

    async with websockets.connect(URL, max_size=16 << 20) as ws:
        for start in range(0, len(audio), 4096):
            await ws.send(audio[start : start + 4096])
        await ws.send(json.dumps({"type": "end"}))
        total_pcm = 0
        while True:
            message = json.loads(await asyncio.wait_for(ws.recv(), timeout=180))
            kind = message.get("type")
            if kind == "transcript":
                print("识别:", message["text"])
            elif kind == "event" and message.get("kind") == "turn_finished":
                print("回复原文:", message.get("text"))
                print("回复字数:", len(message.get("text") or ""))
            elif kind == "speak":
                pcm = base64.b64decode(message["audio_base64"])
                total_pcm += len(pcm)
                print(f"  念: {message['text']}  ({len(pcm) / 2 / 24000:.1f}s)")
            elif kind in {"speak_end", "cancelled"}:
                break
        print(f"音频总计: {total_pcm} bytes ≈ {total_pcm / 2 / 24000:.1f}s")


if __name__ == "__main__":
    asyncio.run(main())
