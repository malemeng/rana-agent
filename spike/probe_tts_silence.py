"""量一下 TTS 音频里的静音占比（前后静音直接影响首字延迟）。"""

from __future__ import annotations

import asyncio
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from rana.config import env  # noqa: E402
from rana.voice import VoiceClient  # noqa: E402


def silence_edges(pcm: bytes, threshold: int = 300) -> tuple[float, float]:
    import struct

    samples = struct.unpack(f"<{len(pcm) // 2}h", pcm[: len(pcm) // 2 * 2])
    first = next((i for i, s in enumerate(samples) if abs(s) > threshold), len(samples))
    last = next((i for i, s in enumerate(reversed(samples)) if abs(s) > threshold), len(samples))
    return first / 24000, last / 24000


async def main() -> None:
    client = VoiceClient(
        base_url=env("AGENT_MIMO_BASE_URL"),
        api_key=env("AGENT_MIMO_API_KEY"),
        tts_model=env("AGENT_MIMO_TTS_MODEL", "mimo-v2.5-tts"),
    )
    try:
        for text in ("工作区目前是空的，没有任何文件或目录。", "好，我去办。"):
            pcm = await client.speak(text)
            total = len(pcm) / 2 / 24000
            head, tail = silence_edges(pcm)
            print(f"{text!r}: 总 {total:.2f}s  头部静音 {head:.2f}s  尾部静音 {tail:.2f}s")
    finally:
        await client.aclose()


if __name__ == "__main__":
    asyncio.run(main())
