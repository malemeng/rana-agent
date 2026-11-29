"""Spike 2：测两件会影响架构的事。

A. 子 agent 的内部事件能不能透出来（`as_tool(on_stream=...)`）——语音层要不要播报“文件员正在读 X”。
B. `cancel()` 在工具执行中间调用时会怎样——决定 barge-in 是“工具边界停”还是“工具跑完才停”。

用法：python spike/probe_signals.py [a|b|ab]，带时间戳，只读本地，不打印密钥。
"""

from __future__ import annotations

import asyncio
import os
import sys
import time
from pathlib import Path

from agents import (
    Agent,
    OpenAIChatCompletionsModel,
    Runner,
    function_tool,
    set_tracing_disabled,
)
from openai import AsyncOpenAI

ROOT = Path(__file__).resolve().parent
T0 = time.monotonic()


def ts() -> str:
    return f"{time.monotonic() - T0:6.2f}s"


def load_env() -> None:
    env_file = ROOT.parent / ".env"
    for line in env_file.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key, value = key.strip(), value.strip().strip("'\"")
        if key and value:
            os.environ.setdefault(key, value)


def build_model() -> OpenAIChatCompletionsModel:
    client = AsyncOpenAI(
        base_url=os.environ["AGENT_MIMO_BASE_URL"],
        api_key=os.environ["AGENT_MIMO_API_KEY"],
    )
    return OpenAIChatCompletionsModel(
        model=os.environ.get("AGENT_MIMO_LLM_MODEL", "mimo-v2.6-flash"),
        openai_client=client,
    )


@function_tool
async def slow_check(name: str) -> str:
    """检查一个文件，需要 4 秒。"""
    print(f"[{ts()}]   └─ slow_check({name}) 开始")
    await asyncio.sleep(4)
    print(f"[{ts()}]   └─ slow_check({name}) 结束")
    return f"{name}: 内容正常"


async def test_nested_events(model: OpenAIChatCompletionsModel) -> None:
    print(f"\n===== A. 子 agent 事件能否透出 =====\n[{ts()}] 开始")
    worker = Agent(
        name="文件员",
        instructions="先用 slow_check 检查 a.md，再检查 b.md，然后一句话汇报。",
        model=model,
        tools=[slow_check],
    )

    seen: set[str] = set()

    def on_stream(ev: object) -> None:
        if isinstance(ev, dict):
            inner = ev.get("event", ev)
            outer_keys = sorted(ev.keys())
        else:
            inner = getattr(ev, "event", ev)
            outer_keys = sorted(vars(ev).keys()) if hasattr(ev, "__dict__") else []
        kind = inner.get("type") if isinstance(inner, dict) else getattr(inner, "type", "")
        tag = str(kind)
        if tag in seen:
            return
        seen.add(tag)
        print(f"[{ts()}] 透出事件 outer={outer_keys} inner_type={kind!r} sample={str(inner)[:180]}")

    boss = Agent(
        name="管家",
        instructions="把检查任务派给文件员，然后一句话转述结果。",
        model=model,
        tools=[worker.as_tool(tool_name="派给文件员", tool_description="派活", on_stream=on_stream)],
    )

    streamed = Runner.run_streamed(boss, input="检查一下工作区的两个文件。", max_turns=10)
    async for event in streamed.stream_events():
        if event.type == "run_item_stream_event":
            kind = getattr(event.item, "type", "")
            if kind == "tool_call_item":
                print(f"[{ts()}] 外层 tool_call: {getattr(event.item.raw_item, 'name', '?')}")
            elif kind == "tool_call_output_item":
                print(f"[{ts()}] 外层 tool_result 返回")
    print(f"[{ts()}] A 结束，final={str(streamed.final_output)[:80]}")


async def test_cancel(model: OpenAIChatCompletionsModel) -> None:
    print(f"\n===== B. 工具执行中 cancel() =====\n[{ts()}] 开始")
    boss = Agent(
        name="管家",
        instructions="用户让你检查文件时，用 slow_check 逐个检查，全部检查完再汇报。",
        model=model,
        tools=[slow_check],
    )

    streamed = Runner.run_streamed(boss, input="检查 a.md 和 b.md 两个文件。", max_turns=10)

    async def canceller() -> None:
        await asyncio.sleep(2.5)
        print(f"[{ts()}] >>> 调用 cancel()")
        streamed.cancel()

    task = asyncio.create_task(canceller())
    try:
        async for event in streamed.stream_events():
            if event.type == "run_item_stream_event":
                kind = getattr(event.item, "type", "")
                if kind == "tool_call_item":
                    print(f"[{ts()}] tool_call: {getattr(event.item.raw_item, 'name', '?')}")
                elif kind == "tool_call_output_item":
                    print(f"[{ts()}] tool_result 返回")
    except BaseException as exc:  # noqa: BLE001
        print(f"[{ts()}] 流以异常结束: {type(exc).__name__}: {exc}")
    finally:
        await task
    print(f"[{ts()}] B 结束; cancelled={getattr(streamed, 'cancel_requested', '?')}")


async def main() -> None:
    load_env()
    set_tracing_disabled(True)
    model = build_model()
    which = sys.argv[1] if len(sys.argv) > 1 else "ab"
    if "a" in which:
        await test_nested_events(model)
    if "b" in which:
        await test_cancel(model)


if __name__ == "__main__":
    asyncio.run(main())
