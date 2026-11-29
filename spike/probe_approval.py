"""探测 needs_approval 的真实语义：直接持有 vs 藏在子 agent 里（as_tool）。

结论会决定 Q12（危险工具只在子 agent）能不能靠 needs_approval 落地。
"""

from __future__ import annotations

import asyncio
import os

from agents import (
    Agent,
    OpenAIChatCompletionsModel,
    Runner,
    function_tool,
    set_tracing_disabled,
)
from openai import AsyncOpenAI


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


async def deny_all(ctx, arguments, tool_name) -> bool:
    return True


async def allow_all(ctx, arguments, tool_name) -> bool:
    return False


@function_tool(needs_approval=deny_all)
async def danger_op(target: str) -> str:
    """执行一个需要审批的危险操作。"""
    return f"已执行：{target}"


async def case_direct(model) -> None:
    print("\n===== A. 主 agent 直接持有 needs_approval 工具 =====")
    boss = Agent(name="管家", instructions="用户要求时调用 danger_op。", model=model, tools=[danger_op])
    result = await Runner.run(boss, input="对 a.txt 执行 danger_op。", max_turns=6)
    print("interruptions:", getattr(result, "interruptions", None))
    print("final:", result.final_output)


async def case_nested(model) -> None:
    print("\n===== B. 危险工具藏在子 agent 里（as_tool）=====")
    worker = Agent(name="执行员", instructions="用户要求时调用 danger_op。", model=model, tools=[danger_op])
    boss = Agent(
        name="管家",
        instructions="把实际操作派给执行员，然后汇报。",
        model=model,
        tools=[worker.as_tool(tool_name="派给执行员", tool_description="派活")],
    )
    result = await Runner.run(boss, input="让执行员对 b.txt 执行 danger_op。", max_turns=6)
    print("interruptions:", getattr(result, "interruptions", None))
    print("final:", result.final_output)


async def case_granted(model) -> None:
    print("\n===== C. 同一个工具，谓词放行 =====")

    async def impl(target: str) -> str:
        return f"已执行：{target}"

    impl.__doc__ = "执行一个需要审批的危险操作。"
    allowed_tool = function_tool(needs_approval=allow_all)(impl)
    boss = Agent(name="管家", instructions="用户要求时调用 danger_op。", model=model, tools=[allowed_tool])
    result = await Runner.run(boss, input="对 c.txt 执行一次。", max_turns=6)
    print("interruptions:", getattr(result, "interruptions", None))
    print("final:", result.final_output)


async def main() -> None:
    load_env()
    set_tracing_disabled(True)
    model = build_model()
    await case_direct(model)
    await case_nested(model)
    await case_granted(model)


if __name__ == "__main__":
    asyncio.run(main())
