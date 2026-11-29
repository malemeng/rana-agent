"""探测 cancel() 在“子 agent 正在跑工具”时是否生效。

第一轮 demo 里 cancel 掐断的是主 agent 直挂的工具；
这一轮工具挂在 as_tool 子 agent 上，路径不同，必须单独验。
"""

from __future__ import annotations

import asyncio
import os
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from agents import Agent, OpenAIChatCompletionsModel, Runner, function_tool, set_tracing_disabled  # noqa: E402
from openai import AsyncOpenAI  # noqa: E402

T0 = time.monotonic()


def ts() -> str:
    return f"{time.monotonic() - T0:6.2f}s"


def load_env() -> None:
    for line in (ROOT / ".env").read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            k, v = line.split("=", 1)
            os.environ.setdefault(k.strip(), v.strip().strip("'\""))


@function_tool
async def slow_tool(seconds: int) -> str:
    """睡若干秒。"""
    print(f"[{ts()}] slow_tool 开始 {seconds}s")
    await asyncio.sleep(seconds)
    print(f"[{ts()}] slow_tool 结束 {seconds}s")
    return "done"


async def main() -> None:
    load_env()
    set_tracing_disabled(True)
    model = OpenAIChatCompletionsModel(
        model=os.environ.get("AGENT_MIMO_LLM_MODEL", "mimo-v2.6-flash"),
        openai_client=AsyncOpenAI(
            base_url=os.environ["AGENT_MIMO_BASE_URL"],
            api_key=os.environ["AGENT_MIMO_API_KEY"],
        ),
    )
    worker = Agent(
        name="执行员",
        instructions="用户要求等待时，调用 slow_tool，参数用用户给的秒数。",
        model=model,
        tools=[slow_tool],
    )
    boss = Agent(
        name="管家",
        instructions="把活派给执行员。",
        model=model,
        tools=[worker.as_tool(tool_name="派给执行员", tool_description="派活")],
    )

    streamed = Runner.run_streamed(boss, input="让执行员等 10 秒。", max_turns=8)

    async def canceller() -> None:
        await asyncio.sleep(6)
        print(f"[{ts()}] >>> cancel()")
        streamed.cancel()

    task = asyncio.create_task(canceller())
    try:
        async for event in streamed.stream_events():
            kind = getattr(event, "type", "")
            if kind == "run_item_stream_event":
                item_type = getattr(event.item, "type", "")
                if item_type == "tool_call_item":
                    print(f"[{ts()}] tool_call {getattr(event.item.raw_item, 'name', '?')}")
    except BaseException as exc:  # noqa: BLE001
        print(f"[{ts()}] 流异常结束: {type(exc).__name__}")
    finally:
        await task
    print(f"[{ts()}] 结束 cancel_requested={getattr(streamed, 'cancel_requested', '?')}")


if __name__ == "__main__":
    asyncio.run(main())
