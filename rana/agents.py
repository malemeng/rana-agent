"""agent 组装：模型、主 agent（无手）、子 agent（工具全在这）。

主 agent 只持有“派活”这一个工具，这是决策 Q12 的落地方式，不是配置项。
"""

from __future__ import annotations

from typing import Any

from agents import Agent, OpenAIChatCompletionsModel, function_tool
from openai import AsyncOpenAI

from .config import env
from .memory import MemoryStore, memory_block
from .persona import Persona, persona_block
from .runtime import Bus


def build_model() -> OpenAIChatCompletionsModel:
    """MiMo / MiniMax 都走 OpenAI 兼容端点，切换只换 base_url + 模型名。"""
    provider = env("AGENT_AI_PROVIDER", "mimo").lower()
    if provider == "minimax":
        base_url = env("AGENT_MINIMAX_BASE_URL", "https://api.minimax.chat/v1")
        api_key = env("AGENT_MINIMAX_API_KEY")
        model_name = env("AGENT_MINIMAX_LLM_MODEL", "MiniMax-M3.1-Flash")
    else:
        base_url = env("AGENT_MIMO_BASE_URL")
        api_key = env("AGENT_MIMO_API_KEY")
        model_name = env("AGENT_MIMO_LLM_MODEL", "mimo-v2.6-flash")
    return OpenAIChatCompletionsModel(
        model=model_name,
        openai_client=AsyncOpenAI(base_url=base_url, api_key=api_key),
    )


VOICE_STYLE = (
    "\n\n用户是通过语音在和你说话，你的回答会被念出来（约 5 个字 1 秒）："
    "整条回答控制在 40 字以内，先给结论，最多追问一句；"
    "不要念文件路径、不要用 markdown 或反引号、不要罗列清单、不要复述同义句。"
)


WORKER_INSTRUCTIONS = (
    "你在工作区里干活。看文件用 list_files / read_file，写文件用 write_file，"
    "需要跑命令用 run_shell。做完用一两句话汇报你实际做了什么、结果是什么。\n"
    "注意：多个工具会被并行执行，所以“先写后读”这类有依赖的步骤要分两轮做，"
    "不要在同一轮里同时发出。"
)


def build_worker(model: OpenAIChatCompletionsModel, tools: list[Any]) -> Agent:
    """子 agent 恒为中性：人设不注入这里，否则执行行为会被角色语气带偏。"""
    return Agent(name="执行员", instructions=WORKER_INSTRUCTIONS, model=model, tools=tools)


def build_boss(
    model: OpenAIChatCompletionsModel,
    bus: Bus,
    tools: list[Any],
    *,
    memory: MemoryStore | None = None,
    recalled: list[str] | None = None,
    channel: str = "chat",
    persona: Persona | None = None,
) -> Agent:
    worker = build_worker(model, tools)

    base = (
        "你是调度者，自己不碰文件、不跑命令。用户的任何落地操作都派给“派给执行员”。"
        "拿到结果后用一两句话向用户汇报；用户只是追问细节时直接答，不必再派活。\n"
        "当用户说出长期有效的事实或偏好（过敏、住址、重要日期、称呼习惯），调用 remember 记下来；"
        "一次只记一条，不要记录临时任务细节。"
    )

    tool_list: list[Any] = [
        worker.as_tool(
            tool_name="派给执行员",
            tool_description="把需要在工作区实际操作的活派给执行员。",
            on_stream=bus.emit,
        )
    ]

    if memory is not None:

        @function_tool
        async def remember(content: str) -> str:
            """记下一条长期有效的用户事实或偏好。"""
            memory.add(content, source="agent")
            return f"已记住：{content}"

        tool_list.append(remember)

    style = VOICE_STYLE if channel == "voice" else ""
    return Agent(
        name="管家",
        instructions=base + persona_block(persona) + style + memory_block(recalled or []),
        model=model,
        tools=tool_list,
    )
