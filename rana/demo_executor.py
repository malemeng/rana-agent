"""演示：子 agent 通过独立 executor 干活，危险工具走审批。

    python -m rana.demo_executor

需要本地 executor 在 8081 上跑着（EXECUTOR_TOKEN=dev-token, WORKSPACE_ROOT=spike/_ws）。
"""

from __future__ import annotations

import asyncio
import os
import time
from pathlib import Path

from agents import Agent, OpenAIChatCompletionsModel, SQLiteSession, set_tracing_disabled
from openai import AsyncOpenAI

from .runtime import Bus, Turn
from .tools.executor import ExecutorClient, ExecutorSettings, build_executor_tools

ROOT = Path(__file__).resolve().parent.parent
WS = ROOT / "spike" / "_ws"
DB = ROOT / "spike" / "rana_executor_sessions.sqlite"
T0 = time.monotonic()


def ts() -> str:
    return f"{time.monotonic() - T0:6.2f}s"


def load_env() -> None:
    for line in (ROOT / ".env").read_text(encoding="utf-8").splitlines():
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


def build_boss(model: OpenAIChatCompletionsModel, bus: Bus, client: ExecutorClient) -> Agent:
    worker = Agent(
        name="执行员",
        instructions=(
            "你在工作区里干活：需要看文件就 list_files/read_file，要写就 write_file，"
            "需要确认结果可以 run_shell。做完用一句话汇报你实际做了什么。"
        ),
        model=model,
        tools=build_executor_tools(client),
    )
    return Agent(
        name="管家",
        instructions=(
            "你是调度者，自己不动手。需要落地操作时派给“派给执行员”，"
            "拿到结果后一两句话向用户汇报。"
        ),
        model=model,
        tools=[
            worker.as_tool(
                tool_name="派给执行员",
                tool_description="把需要在工作区实际操作的活派给执行员。",
                on_stream=bus.emit,
            )
        ],
    )


async def run_turn(boss: Agent, bus: Bus, text: str, session: SQLiteSession, ctx: dict) -> None:
    print(f"\n[{ts()}] 用户：{text}")
    turn = Turn(boss=boss, bus=bus, text=text, session=session, context=ctx)
    async for ev in turn:
        if ev.kind == "text_delta":
            continue
        body = f" | {ev.text[:100]}" if ev.text else ""
        extra = f" {ev.tool}" if ev.tool else ""
        detail = f" | {ev.detail[:110]}" if ev.detail else ""
        print(f"[{ts()}] {ev.kind:<17}{ev.agent:<6}{extra}{body}{detail}")


def dump_workspace() -> None:
    print(f"\n[{ts()}] 磁盘上的工作区：")
    for path in sorted(WS.rglob("*")):
        if path.is_file():
            print(f"  {path.relative_to(WS)}  ({path.stat().st_size} bytes)")


async def main() -> None:
    load_env()
    set_tracing_disabled(True)
    WS.mkdir(parents=True, exist_ok=True)
    if DB.exists():
        DB.unlink()

    client = ExecutorClient(ExecutorSettings(token="dev-token", task_id="demo"))
    model = build_model()
    session = SQLiteSession("executor-demo", str(DB))
    bus = Bus()
    boss = build_boss(model, bus, client)

    try:
        await run_turn(
            boss,
            bus,
            "在工作区 notes 目录下建 today.md，写三条今天要做的事，然后用 ls 确认文件在。",
            session,
            None,
        )
        dump_workspace()
        await run_turn(
            boss,
            bus,
            "再在工作区根目录跑一次 ls，看看现在有什么。",
            session,
            None,
        )
    finally:
        await client.close()


if __name__ == "__main__":
    asyncio.run(main())
