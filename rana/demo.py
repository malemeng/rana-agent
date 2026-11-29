"""可运行的演示：会话持久化 + 派活 + 子 agent 进度播报 + 硬中断。

    python -m rana.demo
"""

from __future__ import annotations

import asyncio
import os
import time
from pathlib import Path

from agents import (
    Agent,
    OpenAIChatCompletionsModel,
    SQLiteSession,
    function_tool,
    set_tracing_disabled,
)
from openai import AsyncOpenAI

from .runtime import Bus, Turn

ROOT = Path(__file__).resolve().parent.parent
SANDBOX = ROOT / "spike" / "_sandbox"
DB = ROOT / "spike" / "rana_sessions.sqlite"
T0 = time.monotonic()


def ts() -> str:
    return f"{time.monotonic() - T0:6.2f}s"


def load_env() -> None:
    env_file = ROOT / ".env"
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
def list_files() -> str:
    """列出工作区里的所有文件。"""
    return "\n".join(sorted(p.name for p in SANDBOX.glob("*") if p.is_file()))


@function_tool
def read_file(name: str) -> str:
    """读取工作区里某个文件的内容。"""
    path = (SANDBOX / name).resolve()
    if SANDBOX.resolve() not in path.parents or not path.is_file():
        return f"无法读取：{name}"
    return path.read_text(encoding="utf-8")


@function_tool
async def slow_scan() -> str:
    """扫描工作区，需要 5 秒。"""
    await asyncio.sleep(5)
    return "扫描完成"


def build_agents(model: OpenAIChatCompletionsModel, bus: Bus) -> Agent:
    worker = Agent(
        name="文件员",
        instructions="你只负责查看本地工作区文件：先 list_files，再逐个 read_file，然后两三句汇总。",  # noqa: E501
        model=model,
        tools=[list_files, read_file, slow_scan],
    )
    return Agent(
        name="管家",
        instructions=(
            "你是调度者，自己不读文件。需要看文件时，把任务派给“派给文件员”。"
            "拿到结果后用一两句话向用户汇报；用户只是追问细节时直接答，不必再派活。"
        ),
        model=model,
        tools=[
            worker.as_tool(
                tool_name="派给文件员",
                tool_description="把查看工作区文件并汇总的任务派给文件员。",
                on_stream=bus.emit,
            )
        ],
    )


async def run_and_print(boss: Agent, bus: Bus, text: str, session: SQLiteSession) -> None:
    print(f"\n[{ts()}] 用户：{text}")
    turn = Turn(boss=boss, bus=bus, text=text, session=session)
    async for ev in turn:
        if ev.kind == "text_delta":
            continue
        extra = f" {ev.tool}" if ev.tool else ""
        detail = f" | {ev.detail[:80]}" if ev.detail else ""
        body = f" | {ev.text[:80]}" if ev.text and ev.kind != "text_delta" else ""
        print(f"[{ts()}] {ev.kind:<16} {ev.agent:<6}{extra}{body}{detail}")


async def main() -> None:
    load_env()
    set_tracing_disabled(True)
    if DB.exists():
        DB.unlink()
    model = build_model()

    session = SQLiteSession("demo-conversation", str(DB))
    bus = Bus()
    boss = build_agents(model, bus)

    await run_and_print(boss, bus, "看一下工作区里都有哪些文件，每个文件讲了什么？", session)
    await run_and_print(boss, bus, "那采购清单里猫粮要买几袋？", session)


if __name__ == "__main__":
    asyncio.run(main())
