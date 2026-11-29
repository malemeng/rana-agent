"""契约测试：把 docs/CONTRACT.md 写成断言。

用假的 turn / voice 替身，不打网络、不调模型——只验形状与语义。
"""

from __future__ import annotations

import base64
import json

import pytest
from fastapi.testclient import TestClient

from rana.api import create_app
from rana.events import TurnEvent
from rana.tools.executor import ExecutorSettings

EVENT_KEYS = {"kind", "agent", "text", "tool", "detail"}


class FakeTurn:
    def __init__(self, events: list[TurnEvent]) -> None:
        self.events = list(events)
        self.cancelled = False

    def __aiter__(self) -> FakeTurn:
        return self

    async def __anext__(self) -> TurnEvent:
        if self.events:
            return self.events.pop(0)
        raise StopAsyncIteration

    def cancel(self) -> None:
        self.cancelled = True


class FakeVoice:
    async def transcribe(self, audio: bytes, *, audio_format: str = "wav") -> str:
        return "看一下工作区"

    async def speak(self, text: str) -> bytes:
        return b"\x00\x00" * 1200


async def _no_tick():
    return None


@pytest.fixture
def client(tmp_path, monkeypatch):
    app = create_app(
        db_path=tmp_path / "sessions.sqlite",
        executor=ExecutorSettings(token="test", task_id="contract"),
    )
    runtime = app.state.runtime

    async def fake_turn(conversation_id: str, text: str, bus, *, channel: str = "chat"):
        return FakeTurn(
            [
                TurnEvent("turn_started", agent="管家"),
                TurnEvent("tool_call", agent="管家", tool="派给执行员", detail='{"input":"…"}'),
                TurnEvent("tool_result", agent="管家", detail="ok"),
                TurnEvent("turn_finished", agent="管家", text=f"收到：{text}"),
            ]
        )

    runtime.turn = fake_turn
    runtime.voice = FakeVoice()
    runtime.task_runner.tick = _no_tick
    with TestClient(app) as test_client:
        yield test_client


def test_healthz(client):
    assert client.get("/healthz").json() == {"status": "ok"}


def test_chat_shape(client):
    response = client.post("/api/v1/chat", json={"conversation_id": "c1", "text": "你好"})
    body = response.json()
    assert set(body) >= {"conversation_id", "reply", "events"}
    assert body["reply"] == "收到：你好"
    for event in body["events"]:
        assert set(event) == EVENT_KEYS
    kinds = [event["kind"] for event in body["events"]]
    assert kinds[0] == "turn_started" and kinds[-1] == "turn_finished"


def test_chat_socket_streams_events(client):
    with client.websocket_connect("/ws/chat?conversation_id=ws1") as ws:
        ws.send_json({"type": "text", "text": "列一下文件"})
        seen = []
        for _ in range(10):
            event = ws.receive_json()
            assert set(event) == EVENT_KEYS
            seen.append(event["kind"])
            if event["kind"] in {"turn_finished", "turn_cancelled", "turn_failed"}:
                break
        assert seen[-1] == "turn_finished"


def test_voice_socket_full_cycle(client):
    with client.websocket_connect("/ws/voice?conversation_id=v1&sample_rate=24000") as ws:
        ws.send_bytes(b"\x00\x00" * 480)
        ws.send_json({"type": "end"})
        transcript = None
        speaks = []
        ended = False
        for _ in range(20):
            message = ws.receive_json()
            if message["type"] == "transcript":
                transcript = message["text"]
            elif message["type"] == "speak":
                speaks.append(message)
            elif message["type"] == "speak_end":
                ended = True
                break
        assert transcript == "看一下工作区"
        assert ended
        assert speaks and base64.b64decode(speaks[0]["audio_base64"])


def test_voice_turn_rest_shape(client):
    response = client.post(
        "/api/v1/voice/turn",
        json={
            "conversation_id": "v2",
            "audio_base64": base64.b64encode(b"\x00\x00" * 240).decode(),
            "format": "pcm16",
            "sample_rate": 24000,
        },
    )
    body = response.json()
    assert body["transcript"] == "看一下工作区"
    assert body["reply"] == "收到：看一下工作区"
    assert body["utterances"][0]["audio_base64"]


def test_memory_endpoints(client):
    empty = client.get("/api/v1/memories").json()
    assert empty["count"] == 0

    created = client.post("/api/v1/memories", json={"content": "我对花生过敏"}).json()
    assert created["count"] == 1

    listed = client.get("/api/v1/memories").json()
    assert listed["items"] == ["我对花生过敏"]
    assert listed["tokenizer"] in {"trigram", "unicode61", "like"}


def test_task_queue_semantics(client):
    first = client.post("/api/v1/tasks", json={"prompt": "写个文件"}).json()
    assert first["status"] == "queued"
    assert set(first) == {"id", "status", "run_after"}

    again = client.post(
        "/api/v1/tasks", json={"prompt": "写个文件", "idempotency_key": "same"}
    ).json()
    twice = client.post(
        "/api/v1/tasks", json={"prompt": "写个文件", "idempotency_key": "same"}
    ).json()
    assert again["id"] == twice["id"]

    listed = client.get("/api/v1/tasks").json()
    assert listed["count"] >= 2
    task_keys = {
        "id", "status", "prompt", "attempts", "origin", "result", "last_error", "updated_at",
    }
    assert task_keys <= set(listed["items"][0])

    cancelled = client.post(f"/api/v1/tasks/{first['id']}/cancel").json()
    assert cancelled["status"] == "cancelled"
    assert client.post("/api/v1/tasks/nope/cancel").status_code == 404


def test_schedule_endpoints(client):
    created = client.post(
        "/api/v1/schedules",
        json={"title": "早报", "prompt": "汇报今天安排", "cron": "0 8 * * *"},
    ).json()
    assert created["cron"] == "0 8 * * *"
    assert created["next_run_at"]

    listed = client.get("/api/v1/schedules").json()
    assert listed["count"] == 1
    assert json.dumps(listed["items"][0], ensure_ascii=False)
