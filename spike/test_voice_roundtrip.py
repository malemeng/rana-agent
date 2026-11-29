"""语音闭环自测：TTS 合成 → 包 WAV → 喂给 ASR，看能不能还原文本。"""

from __future__ import annotations

import asyncio
import os
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from rana.config import env  # noqa: E402
from rana.voice import TTS_SAMPLE_RATE, VoiceClient, pcm16_to_wav  # noqa: E402


async def main() -> None:
    client = VoiceClient(
        base_url=env("AGENT_MIMO_BASE_URL"),
        api_key=env("AGENT_MIMO_API_KEY"),
        asr_model=env("AGENT_MIMO_ASR_MODEL", "mimo-v2.5-asr"),
        tts_model=env("AGENT_MIMO_TTS_MODEL", "mimo-v2.5-tts"),
        voice=env("AGENT_MIMO_VOICE", "mimo_default"),
    )
    sentence = "今天下午三点提醒我吃药。"
    try:
        started = time.monotonic()
        pcm = await client.speak(sentence)
        tts_s = time.monotonic() - started
        print(f"TTS: {len(pcm)} bytes PCM16 / {tts_s:.2f}s / 约 {len(pcm) / 2 / TTS_SAMPLE_RATE:.2f}s 音频")
        if not pcm:
            print("TTS 没返回音频，检查端点格式")
            return

        wav = pcm16_to_wav(pcm)
        Path("spike/_tts.wav").write_bytes(wav)

        started = time.monotonic()
        text = await client.transcribe(wav)
        asr_s = time.monotonic() - started
        print(f"ASR: {asr_s:.2f}s")
        print("原句:", sentence)
        print("还原:", text)
        print("一致:", text.replace("，", "").replace(",", "").strip("。") == sentence.rstrip("。"))
    finally:
        await client.aclose()


if __name__ == "__main__":
    asyncio.run(main())
