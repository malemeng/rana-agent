"""对外服务：把 TurnEvent 流变成 App / 语音能消费的契约。

- `POST /api/v1/chat`        一问一答，返回完整事件列表（调试、任务运行时用）
- `POST /api/v1/voice/turn`  一次语音回合：音频进、识别文本、回复语音出（非流式）
- `WS  /ws/chat?conversation_id=…`  长连接，一条连接内可连续多轮、可打断
- `GET  /healthz`

会话由 SQLiteSession 持久化，conversation_id 就是隔离边界；
同一连接里同一时刻只跑一个 turn，后来的输入排队，cancel 随时生效（硬中断）。
"""

from __future__ import annotations

import asyncio
import base64
from contextlib import asynccontextmanager
from dataclasses import asdict
from pathlib import Path
from typing import Any

from agents import SQLiteSession
from fastapi import FastAPI, HTTPException, WebSocket, WebSocketDisconnect
from pydantic import BaseModel

from .agents import build_boss, build_model
from .config import env
from .memory import MemoryStore
from .persona import load_persona
from .runtime import Bus, Turn
from .tasks import ScheduleRunner, TaskRunner, TaskStore
from .tools.executor import ExecutorClient, ExecutorSettings
from .voice import TTS_SAMPLE_RATE, VoiceClient, VoiceScript, pcm16_to_wav
from .voice_ws import serve_voice


class ChatRequest(BaseModel):
    conversation_id: str = "default"
    text: str


class VoiceRequest(BaseModel):
    conversation_id: str = "default"
    audio_base64: str
    format: str = "pcm16"
    sample_rate: int = TTS_SAMPLE_RATE


class TaskRequest(BaseModel):
    prompt: str
    conversation_id: str = "tasks"
    priority: int = 0
    max_attempts: int = 3
    run_after: str | None = None
    idempotency_key: str | None = None


class ScheduleRequest(BaseModel):
    title: str
    prompt: str
    cron: str
    conversation_id: str = "tasks"
    timezone: str = "Asia/Shanghai"


class MemoryRequest(BaseModel):
    content: str
    source: str = "user"


class Runtime:
    """进程内共享状态：模型、executor 客户端、每个会话的 SQLiteSession、长期记忆。"""

    def __init__(self, db_path: Path, executor: ExecutorSettings) -> None:
        self.db_path = db_path
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.model = build_model()
        self.executor = ExecutorClient(executor)
        self.memory = MemoryStore(env("RANA_MEMORY_DB", str(db_path.parent / "rana_memory.sqlite")))
        self.persona = load_persona(env("RANA_PERSONA", "data/persona.json"))
        self.tasks = TaskStore(env("RANA_TASKS_DB", str(db_path.parent / "rana_tasks.sqlite")))
        self.task_runner = TaskRunner(self, self.tasks)
        self.schedules = ScheduleRunner(self.tasks)
        self.voice = VoiceClient(
            base_url=env("AGENT_MIMO_BASE_URL"),
            api_key=env("AGENT_MIMO_API_KEY"),
            asr_model=env("AGENT_MIMO_ASR_MODEL", "mimo-v2.5-asr"),
            tts_model=env("AGENT_MIMO_TTS_MODEL", "mimo-v2.5-tts"),
            voice=self.persona.voice if self.persona else env("AGENT_MIMO_VOICE", "mimo_default"),
        )
        self._sessions: dict[str, SQLiteSession] = {}

    def session(self, conversation_id: str) -> SQLiteSession:
        if conversation_id not in self._sessions:
            self._sessions[conversation_id] = SQLiteSession(conversation_id, str(self.db_path))
        return self._sessions[conversation_id]

    async def turn(
        self, conversation_id: str, text: str, bus: Bus, *, channel: str = "chat"
    ) -> Turn:
        tools = self._tools()
        return Turn(
            boss=build_boss(
                self.model,
                bus,
                tools,
                memory=self.memory,
                recalled=self.memory.recall(text, k=6),
                channel=channel,
                persona=self.persona,
            ),
            bus=bus,
            text=text,
            session=self.session(conversation_id),
        )

    def _tools(self) -> list[Any]:
        from .tools.executor import build_executor_tools

        return build_executor_tools(self.executor)


def create_app(db_path: Path | None = None, executor: ExecutorSettings | None = None) -> FastAPI:
    executor = executor or ExecutorSettings(
        base_url=env("AGENT_EXECUTOR_BASE_URL", "http://127.0.0.1:8081"),
        token=env("EXECUTOR_TOKEN", "dev-token"),
        task_id="main",
    )
    db_path = db_path or Path(env("RANA_DB", "data/rana.sqlite"))
    runtime = Runtime(db_path, executor)

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> Any:
        # 进程重启后先把过期租约的 running 任务退回队列，再启动两个循环
        runtime.tasks.recover_stale()
        await runtime.task_runner.start()
        await runtime.schedules.start()
        try:
            yield
        finally:
            await runtime.schedules.stop()
            await runtime.task_runner.stop()

    app = FastAPI(title="Rana Agent (rebuild)", version="0.3.0", lifespan=lifespan)
    app.state.runtime = runtime

    @app.get("/healthz", tags=["system"])
    async def healthz() -> dict[str, str]:
        return {"status": "ok"}

    @app.get("/api/v1/memories", tags=["memory"])
    async def list_memories(k: int = 50) -> dict[str, Any]:
        return {
            "tokenizer": runtime.memory.tokenizer,
            "count": runtime.memory.count(),
            "items": runtime.memory.recent(k=k),
        }

    @app.post("/api/v1/memories", tags=["memory"])
    async def add_memory(request: MemoryRequest) -> dict[str, Any]:
        memory_id = runtime.memory.add(request.content, source=request.source)
        return {"id": memory_id, "count": runtime.memory.count()}

    @app.post("/api/v1/chat", tags=["chat"])
    async def chat(request: ChatRequest) -> dict[str, Any]:
        bus = Bus()
        turn = await runtime.turn(request.conversation_id, request.text, bus)
        events = [asdict(event) async for event in turn]
        final = next((e["text"] for e in reversed(events) if e["kind"] == "turn_finished"), "")
        return {"conversation_id": request.conversation_id, "reply": final, "events": events}

    @app.post("/api/v1/voice/turn", tags=["voice"])
    async def voice_turn(request: VoiceRequest) -> dict[str, Any]:
        """一次语音回合：音频进 → 识别文本 → 跑一个 turn → 按 VoiceScript 生成语音。

        非流式版本，用来验证链路与台词策略；流式与打断走 /ws/voice（下一步）。
        """
        audio = base64.b64decode(request.audio_base64)
        audio_format = request.format
        if audio_format in {"pcm16", "pcm"}:
            # ASR 只收 wav/mp3，裸 PCM 必须先封成 WAV 再告诉它是 wav
            audio = pcm16_to_wav(audio, rate=request.sample_rate)
            audio_format = "wav"
        transcript = await runtime.voice.transcribe(audio, audio_format=audio_format)
        if not transcript:
            return {"transcript": "", "reply": "", "utterances": []}

        bus = Bus()
        turn = await runtime.turn(request.conversation_id, transcript, bus)
        script = VoiceScript()
        utterances: list[dict[str, Any]] = []
        reply = ""
        async for event in turn:
            if event.kind == "turn_finished":
                reply = event.text
            for line in script.feed(event):
                utterances.append(
                    {
                        "text": line,
                        "audio_base64": base64.b64encode(await runtime.voice.speak(line)).decode(),
                    }
                )
        return {
            "conversation_id": request.conversation_id,
            "transcript": transcript,
            "reply": reply,
            "utterances": utterances,
        }

    @app.get("/api/v1/schedules", tags=["tasks"])
    async def list_schedules() -> dict[str, Any]:
        items = runtime.tasks.list_schedules()
        return {"items": items, "count": len(items)}

    @app.post("/api/v1/schedules", tags=["tasks"])
    async def add_schedule(request: ScheduleRequest) -> dict[str, Any]:
        return runtime.tasks.create_schedule(
            title=request.title,
            prompt=request.prompt,
            cron=request.cron,
            conversation_id=request.conversation_id,
            timezone=request.timezone,
        )

    @app.post("/api/v1/tasks", tags=["tasks"])
    async def add_task(request: TaskRequest) -> dict[str, Any]:
        task = runtime.tasks.create(
            request.prompt,
            conversation_id=request.conversation_id,
            priority=request.priority,
            max_attempts=request.max_attempts,
            run_after=request.run_after,
            idempotency_key=request.idempotency_key,
            origin="api",
        )
        return {"id": task.id, "status": task.status, "run_after": task.run_after}

    @app.get("/api/v1/tasks", tags=["tasks"])
    async def list_tasks(status: str | None = None, limit: int = 50) -> dict[str, Any]:
        items = [
            {
                "id": task.id,
                "status": task.status,
                "prompt": task.prompt,
                "attempts": task.attempts,
                "origin": task.origin,
                "result": (task.result or "")[:400],
                "last_error": task.last_error,
                "updated_at": task.updated_at,
            }
            for task in runtime.tasks.list(status=status, limit=limit)
        ]
        return {"items": items, "count": len(items)}

    @app.post("/api/v1/tasks/{task_id}/cancel", tags=["tasks"])
    async def cancel_task(task_id: str) -> dict[str, Any]:
        try:
            task = runtime.task_runner.cancel(task_id)
        except KeyError:
            raise HTTPException(status_code=404, detail="任务不存在") from None
        return {"id": task.id, "status": task.status}

    @app.websocket("/ws/voice")
    async def voice_socket(websocket: WebSocket) -> None:
        await serve_voice(websocket, runtime)

    @app.websocket("/ws/chat")
    async def chat_socket(websocket: WebSocket) -> None:
        await websocket.accept()
        conversation_id = websocket.query_params.get("conversation_id") or "default"
        inbox: asyncio.Queue[dict[str, Any]] = asyncio.Queue()
        active: dict[str, Turn | None] = {"turn": None}

        async def reader() -> None:
            try:
                while True:
                    message = await websocket.receive_json()
                    # cancel 必须在这里处理：主循环此时正阻塞在事件流上，
                    # 先把 cancel 排进队列会被“这一轮跑完”之后才读，等于没打断。
                    if message.get("type") == "cancel":
                        if active["turn"] is not None:
                            active["turn"].cancel()
                        # 硬中断只停本地循环；executor 里的子进程必须另外掐，否则留孤儿
                        asyncio.create_task(runtime.executor.cancel())
                        continue
                    await inbox.put(message)
            except (WebSocketDisconnect, RuntimeError):
                await inbox.put({"type": "__closed__"})

        reader_task = asyncio.create_task(reader())
        try:
            while True:
                message = await inbox.get()
                kind = message.get("type", "text")
                if kind == "__closed__":
                    break
                bus = Bus()
                turn = await runtime.turn(conversation_id, str(message.get("text", "")), bus)
                active["turn"] = turn
                try:
                    async for event in turn:
                        await websocket.send_json(asdict(event))
                finally:
                    active["turn"] = None
        except WebSocketDisconnect:
            pass
        finally:
            if active["turn"] is not None:
                active["turn"].cancel()
            reader_task.cancel()

    return app


app = create_app()
