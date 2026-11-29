"""一次 turn 的执行器：把 Agents SDK 的外层流和子 agent 回调合并成一条 TurnEvent 流。

用法：
    turn = Turn(boss=boss, bus=bus, text="…", session=session)
    async for ev in turn:
        ...
    turn.cancel()   # 硬中断，语义见决策表（安全下沉到工具实现）

合并的必要性：子 agent 的工具执行期间，外层流是被阻塞的。若只消费外层流，
“文件员正在读 schedule.md”这类进度要等派活整个结束才看得到（实测最长 34s）。
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from typing import Any

from agents import Runner

from .events import TurnEvent, normalize


class Bus:
    """子 agent 的 on_stream 回调把事件塞进来，由 Turn 统一排进同一条流。"""

    def __init__(self) -> None:
        self.sink: Any = None

    def emit(self, event: Any) -> None:
        if self.sink is not None:
            self.sink(("nested", event))


class Turn:
    def __init__(
        self,
        *,
        boss: Any,
        bus: Bus,
        text: str,
        session: Any = None,
        context: Any = None,
        max_turns: int = 12,
    ) -> None:
        self._boss = boss
        self._bus = bus
        self._text = text
        self._session = session
        self._context = context
        self._max_turns = max_turns
        self._started = False
        self._finished = False
        self._streamed: Any = None
        self._cancel_requested = False
        self._agent = getattr(boss, "name", "")
        self._pump_task: asyncio.Task | None = None
        self._merged: asyncio.Queue | None = None
        self._buffer: list[TurnEvent] = []

    # ---- 对外 ----

    def __aiter__(self) -> AsyncIterator[TurnEvent]:
        return self

    async def __anext__(self) -> TurnEvent:
        if self._finished:
            raise StopAsyncIteration
        if not self._started:
            self._start()
        while not self._buffer:
            if not await self._pull():
                raise StopAsyncIteration
        return self._buffer.pop(0)

    def cancel(self) -> None:
        self._cancel_requested = True
        if self._streamed is not None:
            self._streamed.cancel()

    # ---- 内部 ----

    def _start(self) -> None:
        self._started = True
        self._merged = asyncio.Queue()
        self._bus.sink = self._merged.put_nowait
        self._streamed = Runner.run_streamed(
            self._boss,
            input=self._text,
            session=self._session,
            context=self._context,
            max_turns=self._max_turns,
        )
        self._pump_task = asyncio.create_task(self._pump())
        self._buffer.append(TurnEvent("turn_started", agent=getattr(self._boss, "name", "")))

    async def _pump(self) -> None:
        assert self._merged is not None
        try:
            async for event in self._streamed.stream_events():
                self._merged.put_nowait(("outer", event))
        except BaseException as exc:  # noqa: BLE001 - 需要把取消/超时也变成事件
            self._merged.put_nowait(("error", exc))
        finally:
            self._merged.put_nowait(("done", None))

    async def _pull(self) -> bool:
        """取下一批事件塞进 buffer。返回 False 表示这条流结束。"""
        assert self._merged is not None
        while True:
            tag, payload = await self._merged.get()

            if tag == "done":
                final = getattr(self._streamed, "final_output", None)
                was_cancelled = self._cancel_requested
                interruptions = list(getattr(self._streamed, "interruptions", None) or [])
                if was_cancelled:
                    self._buffer.append(TurnEvent("turn_cancelled"))
                elif interruptions:
                    names = [getattr(item, "tool_name", "") or "?" for item in interruptions]
                    self._buffer.append(
                        TurnEvent("approval_required", detail=",".join(names))
                    )
                else:
                    self._buffer.append(
                        TurnEvent("turn_finished", text=str(final) if final is not None else "")
                    )
                self._finished = True
                return True

            if tag == "error":
                name = type(payload).__name__
                if "Cancel" in name:
                    self._buffer.append(TurnEvent("turn_cancelled"))
                else:
                    self._buffer.append(TurnEvent("turn_failed", detail=f"{name}: {payload}"))
                self._finished = True
                return True

            events = normalize(payload, self._agent)
            if events:
                # 外层事件不带 agent 名（子 agent 回调才带），所以这里要自己记住当前是谁在说话，
                # 否则主 agent 的 text_delta 会被标成空 agent，语音层就认不出该念谁的句子。
                for event in events:
                    if event.kind == "agent_switch" and event.agent:
                        self._agent = event.agent
                self._buffer.extend(events)
                return True
