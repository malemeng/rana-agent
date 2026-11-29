"""验证 /ws/voice：PCM 帧进 → 识别 → 事件 → 语音出；以及中途打断。"""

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

BASE = "ws://127.0.0.1:8090/ws/voice?conversation_id=voice-ws&sample_rate=24000"
T0 = time.monotonic()


def ts() -> str:
    return f"{time.monotonic() - T0:6.2f}s"


async def synth(client: VoiceClient, sentence: str) -> bytes:
    return await client.speak(sentence)


async def send_audio(ws, pcm: bytes, chunk: int = 4096) -> None:
    for start in range(0, len(pcm), chunk):
        await ws.send(pcm[start : start + chunk])
    await ws.send(json.dumps({"type": "end"}))


async def drain(ws, *, cancel_after_first_speak: bool = False) -> dict:
    speaks, events, transcript, cancelled, ended = [], 0, None, False, False
    while True:
        raw = await asyncio.wait_for(ws.recv(), timeout=180)
        message = json.loads(raw)
        kind = message.get("type")
        if kind == "transcript":
            transcript = message["text"]
            print(f"[{ts()}] transcript: {transcript}")
        elif kind == "event":
            events += 1
            if message.get("kind") in {"turn_finished", "turn_cancelled"}:
                print(f"[{ts()}] event: {message.get('kind')} {str(message.get('text',''))[:60]}")
        elif kind == "speak":
            speaks.append(message)
            size = len(base64.b64decode(message["audio_base64"]))
            print(f"[{ts()}] speak[{len(speaks)}] {size} bytes: {message['text'][:40]}")
            if cancel_after_first_speak and len(speaks) == 1:
                print(f"[{ts()}] >>> 发 cancel（打断）")
                await ws.send(json.dumps({"type": "cancel"}))
        elif kind == "speak_end":
            ended = True
            break
        elif kind == "cancelled":
            cancelled = True
            break
    return {
        "transcript": transcript,
        "events": events,
        "speaks": speaks,
        "cancelled": cancelled,
        "ended": ended,
    }


async def main() -> None:
    client = VoiceClient(
        base_url=env("AGENT_MIMO_BASE_URL"),
        api_key=env("AGENT_MIMO_API_KEY"),
        asr_model=env("AGENT_MIMO_ASR_MODEL", "mimo-v2.5-asr"),
        tts_model=env("AGENT_MIMO_TTS_MODEL", "mimo-v2.5-tts"),
    )
    try:
        audio = await synth(client, "工作区里现在有哪些文件？")
        print(f"[{ts()}] 用户音频 {len(audio)} bytes")

        async with websockets.connect(BASE, max_size=16 << 20) as ws:
            await send_audio(ws, audio)
            result = await drain(ws)
            print(f"[{ts()}] 第一回合: transcript={result['transcript']!r} "
                  f"speaks={len(result['speaks'])} 正常结束={result['ended']}")

            long_audio = await synth(client, "把你刚才做的事情一件一件详细说清楚。")
            await send_audio(ws, long_audio)
            result2 = await drain(ws, cancel_after_first_speak=True)
            print(f"[{ts()}] 第二回合: speaks={len(result2['speaks'])} 被打断={result2['cancelled']}")
    finally:
        await client.aclose()


if __name__ == "__main__":
    asyncio.run(main())
