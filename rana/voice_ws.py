"""流式语音回合：/ws/voice。

客户端（App）发裸 PCM16 帧 + 控制帧，服务端边识别边答、边播边被打断。

协议
  客户端 → 服务端
    二进制帧            一段 PCM16（按 query 里的 sample_rate，默认 24 kHz）
    {"type":"end"}      一句话说完了，开始识别
    {"type":"cancel"}   用户打断：停生成、停后续播报、掐 executor 里的命令
  服务端 → 客户端
    {"type":"transcript","text":…}
    {"type":"event", …}         归一化后的 TurnEvent（App 可据此显示）
    {"type":"speak","text":…,"audio_base64":…}   一句要念的话 + PCM16 音频
    {"type":"speak_end"}        本回合语音播报结束
    {"type":"cancelled"}

打断语义（决策 Q7）：**硬中断**。cancel 到达时立即取消 turn、取消 executor 里的子进程、
并放弃正在生成的 TTS；客户端负责立刻停掉本地播放。
"""

from __future__ import annotations

import asyncio
import base64
import contextlib
import json
from dataclasses import asdict
from typing import Any

from fastapi import WebSocket, WebSocketDisconnect

from .runtime import Bus
from .voice import VoiceScript, pcm16_to_wav


async def _speak_or_cancel(
    voice: Any, text: str, cancel: asyncio.Event
) -> bytes | None:
    """生成一句 TTS，但允许被 cancel 抢先打断。"""
    speak = asyncio.create_task(voice.speak(text))
    interrupted = asyncio.create_task(cancel.wait())
    done, _ = await asyncio.wait({speak, interrupted}, return_when=asyncio.FIRST_COMPLETED)
    if interrupted in done and speak not in done:
        speak.cancel()
        with contextlib.suppress(asyncio.CancelledError, Exception):
            await speak
        return None
    interrupted.cancel()
    return speak.result()


async def serve_voice(websocket: WebSocket, runtime: Any) -> None:
    await websocket.accept()
    conversation_id = websocket.query_params.get("conversation_id") or "default"
    sample_rate = int(websocket.query_params.get("sample_rate") or 24000)

    buffers: dict[str, Any] = {"pcm": bytearray(), "closed": False}
    commands: asyncio.Queue[tuple[str, bytes]] = asyncio.Queue()
    cancel = asyncio.Event()
    active: dict[str, Any] = {"turn": None}

    async def reader() -> None:
        try:
            while True:
                message = await websocket.receive()
                if message.get("type") == "websocket.disconnect":
                    break
                chunk = message.get("bytes")
                if chunk:
                    buffers["pcm"].extend(chunk)
                    continue
                text = message.get("text")
                if not text:
                    continue
                try:
                    command = json.loads(text)
                except ValueError:
                    continue
                kind = command.get("type")
                if kind == "end":
                    audio = bytes(buffers["pcm"])
                    buffers["pcm"].clear()
                    await commands.put(("end", audio))
                elif kind == "cancel":
                    cancel.set()
                    if active["turn"] is not None:
                        active["turn"].cancel()
                    asyncio.create_task(runtime.executor.cancel())
        except (WebSocketDisconnect, RuntimeError):
            pass
        finally:
            await commands.put(("closed", b""))

    reader_task = asyncio.create_task(reader())
    try:
        while True:
            kind, audio = await commands.get()
            if kind == "closed":
                break

            cancel.clear()
            wav = pcm16_to_wav(audio, rate=sample_rate)
            transcript = await runtime.voice.transcribe(wav)
            if cancel.is_set():
                await websocket.send_json({"type": "cancelled"})
                continue
            if not transcript:
                await websocket.send_json({"type": "transcript", "text": ""})
                continue
            await websocket.send_json({"type": "transcript", "text": transcript})

            bus = Bus()
            turn = await runtime.turn(conversation_id, transcript, bus, channel="voice")
            active["turn"] = turn
            script = VoiceScript()
            try:
                async for event in turn:
                    await websocket.send_json({"type": "event", **asdict(event)})
                    for line in script.feed(event):
                        if cancel.is_set():
                            break
                        pcm = await _speak_or_cancel(runtime.voice, line, cancel)
                        if pcm is None:
                            break
                        await websocket.send_json(
                            {
                                "type": "speak",
                                "text": line,
                                "audio_base64": base64.b64encode(pcm).decode(),
                            }
                        )
                    if cancel.is_set():
                        break
            finally:
                active["turn"] = None

            if cancel.is_set():
                await websocket.send_json({"type": "cancelled"})
            else:
                await websocket.send_json({"type": "speak_end"})
    finally:
        if active["turn"] is not None:
            active["turn"].cancel()
        reader_task.cancel()
