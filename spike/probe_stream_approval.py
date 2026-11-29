"""定位“为什么 demo 第二轮 run_shell 没有触发审批”。

变量拆开：run_streamed vs Runner.run、有没有 session、有没有 context。
"""

from __future__ import annotations

import asyncio
import os

from agents import Agent, OpenAIChatCompletionsModel, Runner, SQLiteSession, set_tracing_disabled
from openai import AsyncOpenAI

from rana.tools.executor import ExecutorClient, ExecutorSettings, build_executor_tools


def load_env() -> None:
    for line in open(".env", encoding="utf-8").read().splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            k, v = line.split("=", 1)
            os.environ.setdefault(k.strip(), v.strip().strip("'\""))


def build_model() -> OpenAIChatCompletionsModel:
    return OpenAIChatCompletionsModel(
        model=os.environ.get("AGENT_MIMO_LLM_MODEL", "mimo-v2.6-flash"),
        openai_client=AsyncOpenAI(
            base_url=os.environ["AGENT_MIMO_BASE_URL"],
            api_key=os.environ["AGENT_MIMO_API_KEY"],
        ),
    )


async def run_case(name: str, model, *, stream: bool, session=None, ctx=None) -> None:
    client = ExecutorClient(ExecutorSettings(token="dev-token", task_id="probe"))
    worker = Agent(
        name="执行员",
        instructions="用户要求跑命令时，直接调用 run_shell。",
        model=model,
        tools=build_executor_tools(client),
    )
    boss = Agent(
        name="管家",
        instructions="把实际操作派给执行员，然后汇报。",
        model=model,
        tools=[worker.as_tool(tool_name="派给执行员", tool_description="派活")],
    )
    prompt = "让执行员在工作区跑命令：pwd"
    try:
        if stream:
            result = Runner.run_streamed(boss, input=prompt, session=session, context=ctx, max_turns=8)
            async for _ in result.stream_events():
                pass
        else:
            result = await Runner.run(boss, input=prompt, session=session, context=ctx, max_turns=8)
        print(f"{name}: interruptions={len(getattr(result, 'interruptions', []) or [])} final={str(result.final_output)[:60]!r}")
    finally:
        await client.close()


async def main() -> None:
    load_env()
    set_tracing_disabled(True)
    model = build_model()
    session = SQLiteSession("probe", ":memory:")

    await run_case("1 run, 无session, 无context", model, stream=False)
    await run_case("2 stream, 无session, 无context", model, stream=True)
    await run_case("3 stream, 有session, 无context", model, stream=True, session=session)
    await run_case("4 stream, 有session, context空授权", model, stream=True, session=session, ctx={"approved_tools": set()})


if __name__ == "__main__":
    asyncio.run(main())
