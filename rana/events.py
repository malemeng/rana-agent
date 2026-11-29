"""把 Agents SDK 的两路事件（外层流 + 子 agent 回调）归一成一种事件，供语音/App/任务运行时消费。

设计约束来自拷问结果：
- 语音层是自研的，只认这里的 TurnEvent，不认 SDK 内部类型；
- 子 agent 的进度必须可播报（实测一个派活整轮 34s，静默不可接受）；
- 打断是硬中断，所以这里要能表达 cancelled。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Literal

Kind = Literal[
    "turn_started",
    "agent_switch",
    "text_delta",
    "tool_call",
    "tool_result",
    "approval_required",
    "turn_finished",
    "turn_cancelled",
    "turn_failed",
]


@dataclass(frozen=True, slots=True)
class TurnEvent:
    kind: Kind
    agent: str = ""
    text: str = ""
    tool: str = ""
    detail: str = ""


def _agent_name(agent: Any) -> str:
    return getattr(agent, "name", "") or ""


def _normalize_item(item: Any, agent: str) -> list[TurnEvent]:
    kind = getattr(item, "type", "")
    if kind == "tool_call_item":
        raw = getattr(item, "raw_item", None)
        return [
            TurnEvent(
                "tool_call",
                agent=agent,
                tool=getattr(raw, "name", "") or "",
                detail=(getattr(raw, "arguments", "") or "")[:400],
            )
        ]
    if kind == "tool_call_output_item":
        return [
            TurnEvent("tool_result", agent=agent, detail=str(getattr(item, "output", ""))[:400])
        ]
    return []


def normalize(event: Any, agent: str = "") -> list[TurnEvent]:
    """把一个 SDK 事件（外层 StreamEvent 或 on_stream 抛出的 dict）转成 TurnEvent 列表。"""

    # 子 agent 回调抛出的形状是 {"agent": …, "event": …, "tool_call": …}
    if isinstance(event, dict):
        inner = event.get("event", event)
        nested_agent = _agent_name(event.get("agent", {})) or agent
        return normalize(inner, nested_agent)

    etype = getattr(event, "type", "")

    if etype == "agent_updated_stream_event":
        return [TurnEvent("agent_switch", agent=_agent_name(getattr(event, "new_agent", None)))]

    if etype == "raw_response_event":
        data = getattr(event, "data", None)
        if getattr(data, "type", "") == "response.output_text.delta":
            return [TurnEvent("text_delta", agent=agent, text=getattr(data, "delta", ""))]
        return []

    if etype == "run_item_stream_event":
        item = getattr(event, "item", None)
        item_agent = _agent_name(getattr(item, "agent", None)) or agent
        return _normalize_item(item, item_agent)

    return []
