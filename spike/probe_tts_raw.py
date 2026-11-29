"""看 MiMo TTS 端点到底回什么：状态码、content-type、前几行。"""

from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import httpx  # noqa: E402

from rana.config import env  # noqa: E402


async def main() -> None:
    endpoint = env("AGENT_MIMO_BASE_URL").rstrip("/") + "/chat/completions"
    payload = {
        "model": env("AGENT_MIMO_TTS_MODEL", "mimo-v2.5-tts"),
        "messages": [{"role": "assistant", "content": "你好。"}],
        "audio": {"voice": env("AGENT_MIMO_VOICE", "mimo_default"), "format": "pcm16"},
        "stream": True,
    }
    headers = {"Authorization": f"Bearer {env('AGENT_MIMO_API_KEY')}"}
    async with httpx.AsyncClient(timeout=60, trust_env=False) as client:
        async with client.stream("POST", endpoint, json=payload, headers=headers) as response:
            print("status:", response.status_code)
            print("content-type:", response.headers.get("content-type"))
            count = 0
            async for line in response.aiter_lines():
                if not line.strip():
                    continue
                print(f"[line {count}] {line[:220]}")
                count += 1
                if count >= 6:
                    break


if __name__ == "__main__":
    asyncio.run(main())
