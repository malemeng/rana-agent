"""Spike: 主 agent 派活给临时子 agent（OpenAI Agents SDK + MiMo 端点）。

验证三件事：
1. MiMo 的 OpenAI 兼容端点能不能直接喂给 Agents SDK；
2. `agent.as_tool()` 的派活链路（主 agent 无手，子 agent 持工具）能不能跑通；
3. 流式事件流里能不能稳定拿到 tool_call / message 事件（语音层要靠它做进度播报）。

只读本地 spike 工作区，不碰宿主目录，不打印任何密钥。
"""

from __future__ import annotations

import asyncio
import os
import sys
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
SANDBOX = ROOT / "_sandbox"


def load_env() -> None:
    env_file = ROOT.parent / ".env"
    if not env_file.exists():
        return
    for line in env_file.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key, value = key.strip(), value.strip().strip("'\"")
        if key and value:
            os.environ.setdefault(key, value)


def seed_sandbox() -> None:
    SANDBOX.mkdir(exist_ok=True)
    (SANDBOX / "shopping.md").write_text(
        "# 采购清单\n- 猫粮 2 袋\n- 咖啡豆 500g\n- 洗衣液\n", encoding="utf-8"
    )
    (SANDBOX / "schedule.md").write_text(
        "# 本周安排\n- 周二 14:00 体检\n- 周四 交房租\n", encoding="utf-8"
    )


@function_tool
def list_files() -> str:
    """列出工作区里的所有文件。"""
    return "\n".join(sorted(p.name for p in SANDBOX.glob("*") if p.is_file()))


@function_tool
def read_file(name: str) -> str:
    """读取工作区里某个文件的内容。"""
    path = (SANDBOX / name).resolve()
    if SANDBOX.resolve() not in path.parents:
        return f"拒绝访问：{name} 不在工作区内"
    if not path.is_file():
        return f"没有这个文件：{name}"
    return path.read_text(encoding="utf-8")


def build_model() -> OpenAIChatCompletionsModel:
    base_url = os.environ["AGENT_MIMO_BASE_URL"]
    client = AsyncOpenAI(base_url=base_url, api_key=os.environ["AGENT_MIMO_API_KEY"])
    model_name = os.environ.get("AGENT_MIMO_LLM_MODEL", "mimo-v2.6-flash")
    return OpenAIChatCompletionsModel(model=model_name, openai_client=client)


async def main() -> int:
    load_env()
    seed_sandbox()
    set_tracing_disabled(True)
    model = build_model()

    worker = Agent(
        name="文件员",
        instructions=(
            "你只负责查看本地工作区文件。先用 list_files 看有哪些文件，"
            "再逐个 read_file，最后用两三句话汇总每个文件讲了什么。"
        ),
        model=model,
        tools=[list_files, read_file],
    )

    boss = Agent(
        name="管家",
        instructions=(
            "你是一个调度者，自己不直接读文件。任何需要看文件的需求，"
            "都派给下面这个工具去做，拿到结果后用一两句话向用户汇总。"
        ),
        model=model,
        tools=[
            worker.as_tool(
                tool_name="派给文件员",
                tool_description="把“查看工作区文件并汇总”的任务派给文件员执行。",
            )
        ],
    )

    task = "看一下工作区里都有哪些文件，每个文件讲了什么，给我一句话总结。"
    print(f"== 用户 → {boss.name}: {task}\n")

    streamed = Runner.run_streamed(boss, input=task, max_turns=12)
    tool_calls: list[str] = []
    async for event in streamed.stream_events():
        if event.type == "agent_updated_stream_event":
            print(f"[agent ] → {event.new_agent.name}")
        elif event.type == "raw_response_event":
            if getattr(event.data, "type", "") == "response.output_text.delta":
                sys.stdout.write(event.data.delta)
                sys.stdout.flush()
        elif event.type == "run_item_stream_event":
            item = event.item
            kind = getattr(item, "type", "")
            if kind == "tool_call_item":
                raw = getattr(item, "raw_item", None)
                name = getattr(raw, "name", "?")
                tool_calls.append(name)
                print(f"\n[tool  ] {name} {getattr(raw, 'arguments', '')[:160]}")
            elif kind == "tool_call_output_item":
                print(f"[result] {str(getattr(item, 'output', ''))[:200]}")

    print("\n\n== 结束 ==")
    print("最终输出:", streamed.final_output)
    print("工具调用序列:", tool_calls)
    print("turns 用了:", getattr(streamed, "usage", None))
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
