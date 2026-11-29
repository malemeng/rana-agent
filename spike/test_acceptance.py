"""验收：一个真实多步任务「派活 → 并行 → 汇总」，连续两次不返工。

判据（每条都要过）：
  1. 主 agent 至少派活一次，自己不碰文件；
  2. 子 agent 至少写 3 个文件，并且读回确认；
  3. 磁盘上 3 个文件存在、各至少 3 行；
  4. 主 agent 给出非空汇总；
  5. 全程无需人工介入（脚本不修改任何东西）。
"""

from __future__ import annotations

import asyncio
import json
import re
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import websockets  # noqa: E402

PORT = 8093
WS_ROOT = ROOT / "spike" / "_ws" / "main"

PROMPT = (
    "在工作区 {folder} 目录下建三个文件：monday.md、tuesday.md、wednesday.md。"
    "每个文件写三行待办，内容分别是周一、周二、周三的事。"
    "写完把三个文件读回来确认内容都在，最后用一句话把三天各要做什么汇总给我。"
)


def ts(t0: float) -> str:
    return f"{time.monotonic() - t0:6.1f}s"


async def run_once(run: int) -> dict:
    folder = f"week-{run}"
    url = f"ws://127.0.0.1:{PORT}/ws/chat?conversation_id=acceptance-{run}"
    t0 = time.monotonic()
    tools: list[tuple[str, str, str]] = []  # (agent, tool, args)
    final = ""
    finished = False

    async with websockets.connect(url, max_size=16 << 20) as ws:
        await ws.send(json.dumps({"type": "text", "text": PROMPT.format(folder=folder)}))
        while True:
            event = json.loads(await asyncio.wait_for(ws.recv(), timeout=300))
            kind = event.get("kind")
            if kind == "tool_call":
                tools.append((event.get("agent", ""), event.get("tool", ""), event.get("detail", "")))
                print(f"[{ts(t0)}] {event.get('agent',''):<4} → {event.get('tool','')}")
            elif kind == "turn_finished":
                final = event.get("text", "")
                finished = True
                break
            elif kind in {"turn_failed", "turn_cancelled"}:
                final = f"<{kind}>"
                break

    files = sorted((WS_ROOT / folder).glob("*.md"))
    contents = {path.name: path.read_text(encoding="utf-8") for path in files}
    lines = {name: [line for line in text.splitlines() if line.strip()] for name, text in contents.items()}

    delegations = [item for item in tools if item[0] == "管家" and item[1] == "派给执行员"]
    writes = [item for item in tools if item[1] == "write_file"]
    reads = [item for item in tools if item[1] == "read_file"]

    checks = {
        "主 agent 有派活": len(delegations) >= 1,
        "主 agent 未直接动工具": all(item[0] == "执行员" for item in tools if item[1] not in {"派给执行员"}),
        "子 agent 写了 3 个文件": len(writes) >= 3,
        "子 agent 读回确认": len(reads) >= 1,
        "磁盘上 3 个文件": len(files) == 3,
        "每个文件至少 3 行": len(lines) == 3 and all(len(v) >= 3 for v in lines.values()),
        "有汇总输出": bool(final.strip()) and not final.startswith("<"),
    }

    print(f"\n运行 {run}: 工具 {len(tools)} 次（写 {len(writes)} / 读 {len(reads)} / 派活 {len(delegations)}）")
    for name, ok in checks.items():
        print(f"  {'✅' if ok else '❌'} {name}")
    print("汇总:", final[:200])
    print("文件行数:", {name: len(value) for name, value in lines.items()})

    return {
        "run": run,
        "passed": all(checks.values()),
        "checks": checks,
        "elapsed": round(time.monotonic() - t0, 1),
        "tools": len(tools),
        "final": final,
    }


async def main() -> None:
    results = []
    for run in (1, 2):
        print(f"\n===== 第 {run} 次 =====")
        results.append(await run_once(run))

    print("\n===== 结论 =====")
    for item in results:
        print(f"第 {item['run']} 次: {'PASS' if item['passed'] else 'FAIL'} "
              f"({item['elapsed']}s, {item['tools']} 次工具调用)")
    if all(item["passed"] for item in results):
        print("验收通过：连续两次无需返工。")
    else:
        failures = [f"run{item['run']}:{name}" for item in results for name, ok in item["checks"].items() if not ok]
        print("验收未通过:", "; ".join(failures))
        _ = re  # 保留导入以便后续扩展断言


if __name__ == "__main__":
    asyncio.run(main())
