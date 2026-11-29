"""语音层：只消费 TurnEvent，自己决定“说什么、什么时候说”。

两个部分：
1. VoiceScript —— 纯策略，offline 可测：把事件流变成一句句要念出来的话；
2. VoiceClient  —— 传输层：MiMo 的 ASR / TTS，都是 OpenAI 兼容的 chat.completions。

硬规则（来自实测）：
- **只念主 agent 的话**。子 agent 的 text_delta 是内部思考，念出来等于噪音；
- 一个派活整轮实测 34s，语音不能干等，所以派活开始时先给一句进度；
- 打断是硬中断：turn_cancelled 立刻丢弃未念内容，不再吐字。
"""

from __future__ import annotations

import array
import base64
import io
import json
import re
import wave
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from typing import Any

import httpx

from .events import TurnEvent

TTS_SAMPLE_RATE = 24000
SENTENCE_END = "。！？!?；;\n"
MIN_CHUNK_CHARS = 6
MAX_HOLD_CHARS = 60
MAX_SPEECH_CHARS = 120

_MARKDOWN = re.compile(r"[*_`>#]+")
_WINDOWS_PATH = re.compile(r"[A-Za-z]:\\[^\s，。；、）)]*")
_POSIX_PATH = re.compile(r"(?<![\w])/(?:[\w.-]+/)+[\w.-]*")
_BULLET = re.compile(r"^\s*(?:[-*•]|\d+[.、)])\s*", re.MULTILINE)


def sanitize_for_speech(text: str) -> str:
    """把“写给人看的字”改成“念给人听的话。

    实测痛点：模型会原样念出 `F:\\dev\\...` 这种绝对路径和 markdown 反引号，
    一句话能占 11 秒音频。这里做四件事：去 markdown、路径换成“工作区”、
    去列表符号、超长截到句末。
    """
    cleaned = _MARKDOWN.sub("", text)
    cleaned = _WINDOWS_PATH.sub("工作区", cleaned)
    cleaned = _POSIX_PATH.sub("工作区", cleaned)
    cleaned = _BULLET.sub("", cleaned)
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    if len(cleaned) > MAX_SPEECH_CHARS:
        head = cleaned[:MAX_SPEECH_CHARS]
        cut = max(head.rfind(mark) for mark in "。！？；")
        cleaned = head[: cut + 1] if cut >= 20 else head.rstrip() + "…"
    return cleaned


def pcm16_to_wav(pcm: bytes, *, rate: int = TTS_SAMPLE_RATE, channels: int = 1) -> bytes:
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as handle:
        handle.setnchannels(channels)
        handle.setsampwidth(2)
        handle.setframerate(rate)
        handle.writeframes(pcm)
    return buffer.getvalue()


def split_sentences(buffer: str) -> tuple[list[str], str]:
    """切出可念的句子；末尾没有标点的残句留在 buffer 里等更多 token。"""
    sentences: list[str] = []
    start = 0
    for index, char in enumerate(buffer):
        if char in SENTENCE_END:
            piece = buffer[start : index + 1].strip()
            if piece:
                sentences.append(piece)
            start = index + 1
    rest = buffer[start:]
    if len(rest) >= MAX_HOLD_CHARS:
        cut = max(rest.rfind("，"), rest.rfind(","))
        cut = cut + 1 if cut > MIN_CHUNK_CHARS else MAX_HOLD_CHARS
        sentences.append(rest[:cut].strip())
        rest = rest[cut:]
    return [item for item in sentences if item], rest


@dataclass
class VoiceScript:
    """把一次 turn 的事件流翻成 TTS 台词序列。"""

    boss_name: str = "管家"
    delegated_once: bool = False
    buffer: str = ""
    sanitize: bool = True
    spoken: list[str] = field(default_factory=list)

    def feed(self, event: TurnEvent) -> list[str]:
        out: list[str] = []

        if event.kind == "turn_cancelled":
            self.buffer = ""
            return []

        if event.kind == "turn_failed":
            self.buffer = ""
            return ["抱歉，这一步出错了。"]

        if event.kind == "tool_call" and event.agent == self.boss_name and not self.delegated_once:
            self.delegated_once = True
            out.append("好，我去办。")

        if event.kind == "text_delta" and event.agent == self.boss_name:
            self.buffer += event.text
            sentences, self.buffer = split_sentences(self.buffer)
            out.extend(sentences)

        if event.kind == "turn_finished":
            tail = self.buffer.strip()
            self.buffer = ""
            if tail:
                out.append(tail)
            final = event.text.strip()
            # 短回复可能完全走 turn_finished（没有可切的句子），此时必须补念，
            # 否则用户只听到“好，我去办”却听不到答案。
            said = [*self.spoken, *out]
            if final and not any(final in line or line in final for line in said):
                out.append(final)

        result: list[str] = []
        for line in out:
            cleaned = sanitize_for_speech(line) if self.sanitize else line
            if cleaned:
                result.append(cleaned)
        self.spoken.extend(result)
        return result


def trim_silence(pcm: bytes, *, threshold: int = 300, keep_ms: int = 80) -> bytes:
    """掐掉首尾静音。实测每条 TTS 尾部有约 0.4s 空白，两句就白等近 1 秒。"""
    if not pcm:
        return b""
    samples = array.array("h")
    samples.frombytes(pcm[: len(pcm) // 2 * 2])
    if not samples:
        return pcm
    first = next((i for i, value in enumerate(samples) if abs(value) > threshold), 0)
    last = next(
        (i for i, value in enumerate(reversed(samples)) if abs(value) > threshold), 0
    )
    keep = int(keep_ms / 1000 * TTS_SAMPLE_RATE)
    start = max(0, first - keep)
    end = len(samples) - max(0, last - keep)
    if end <= start:
        return pcm
    return samples[start:end].tobytes()


class VoiceClient:
    """MiMo ASR / TTS。只为语音链路服务，不承载任何 agent 逻辑。"""

    def __init__(
        self,
        *,
        base_url: str,
        api_key: str,
        asr_model: str = "mimo-v2.5-asr",
        tts_model: str = "mimo-v2.5-tts",
        voice: str = "mimo_default",
        timeout: float = 60.0,
    ) -> None:
        self.endpoint = base_url.rstrip("/")
        if not self.endpoint.endswith("/chat/completions"):
            self.endpoint = f"{self.endpoint}/chat/completions"
        self.api_key = api_key
        self.asr_model = asr_model
        self.tts_model = tts_model
        self.voice = voice
        # trust_env=False：本机 NO_PROXY 里的 [::1] 会让 httpx 0.28 在构造 client 时直接崩
        self._http = httpx.AsyncClient(timeout=timeout, trust_env=False)

    async def aclose(self) -> None:
        await self._http.aclose()

    def _headers(self) -> dict[str, str]:
        return {"Authorization": f"Bearer {self.api_key}", "Content-Type": "application/json"}

    async def transcribe(self, audio: bytes, *, audio_format: str = "wav") -> str:
        payload = {
            "model": self.asr_model,
            "messages": [
                {
                    "role": "user",
                    "content": [
                        {
                            "type": "input_audio",
                            "input_audio": {
                                "data": base64.b64encode(audio).decode(),
                                "format": audio_format,
                            },
                        }
                    ],
                }
            ],
            "asr_options": {"language": "auto"},
        }
        response = await self._http.post(self.endpoint, json=payload, headers=self._headers())
        response.raise_for_status()
        body = response.json()
        choice = (body.get("choices") or [{}])[0]
        return str((choice.get("message") or {}).get("content") or "").strip()

    async def speak(self, text: str) -> bytes:
        """返回 PCM16 @24kHz 的音频字节。"""
        if not text.strip():
            return b""
        payload = {
            "model": self.tts_model,
            "messages": [{"role": "assistant", "content": text}],
            "audio": {"voice": self.voice, "format": "pcm16"},
            "stream": True,
        }
        chunks: list[bytes] = []
        async with self._http.stream(
            "POST", self.endpoint, json=payload, headers=self._headers()
        ) as response:
            if response.status_code >= 400:
                await response.aread()
                response.raise_for_status()
            async for line in response.aiter_lines():
                if not line.startswith("data:"):
                    continue
                data = line[5:].strip()
                if not data or data == "[DONE]":
                    continue
                try:
                    event = json.loads(data)
                except json.JSONDecodeError:
                    continue
                chunks.extend(_audio_chunks(event))
        return b"".join(chunks)


def _decode_audio(value: Any) -> bytes:
    if isinstance(value, str) and value.strip():
        data = value.strip()
        if data.startswith("data:"):
            data = data.partition(",")[2]
        data = "".join(data.split())
        data += "=" * (-len(data) % 4)
        try:
            return base64.b64decode(data)
        except (ValueError, TypeError):
            return b""
    return b""


def _audio_chunks(node: Any) -> Iterable[bytes]:
    if isinstance(node, str):
        audio = _decode_audio(node)
        if audio:
            yield audio
    elif isinstance(node, Mapping):
        # MiMo 把音频放在 choices[0].delta.audio.data，必须走 choices → delta → audio 这条链
        for key in (
            "choices",
            "delta",
            "message",
            "audio",
            "output_audio",
            "data",
            "b64_json",
            "base64",
        ):
            if key in node:
                yield from _audio_chunks(node[key])
    elif isinstance(node, list):
        for item in node:
            yield from _audio_chunks(item)


def utterance_lines(events: Iterable[TurnEvent], *, boss_name: str = "管家") -> list[str]:
    """一次性把整段事件流翻成台词，供测试与离线回放用。"""
    script = VoiceScript(boss_name=boss_name)
    lines: list[str] = []
    for event in events:
        lines.extend(script.feed(event))
    return lines

