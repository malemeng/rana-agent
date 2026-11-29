"""验证长期记忆：A 会话说出事实 → 入库 → B 会话（无历史）也能答出来。"""

from __future__ import annotations

import asyncio
import json
import sys
import time
from pathlib import Path

import httpx
import websockets

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

T0 = time.monotonic()


def ts() -> str:
    return f"{time.monotonic() - T0:6.2f}s"


async def turn(ws, text: str) -> tuple[str, list[str]]:
    await ws.send(json.dumps({"type": "text", "text": text}))
    tools: list[str] = []
    while True:
        event = json.loads(await asyncio.wait_for(ws.recv(), timeout=180))
        kind = event["kind"]
        if kind == "tool_call":
            tools.append(event.get("tool", ""))
            print(f"[{ts()}]   tool_call {event.get('agent','')} / {event.get('tool','')}")
        if kind in {"turn_finished", "turn_cancelled", "turn_failed"}:
            print(f"[{ts()}] {kind}: {event.get('text','')[:120]}")
            return event.get("text", ""), tools


async def main() -> None:
    base = "http://127.0.0.1:8087"
    async with httpx.AsyncClient(base_url=base, trust_env=False, timeout=30) as http:
        print("记忆条数（初始）:", (await http.get("/api/v1/memories")).json())

    async with websockets.connect(f"ws://127.0.0.1:8087/ws/chat?conversation_id=A", max_size=8 << 20) as ws:
        print(f"\n[{ts()}] A 会话：告诉它事实")
        await turn(ws, "记住这两件事：我对花生过敏；我住在杭州西湖区。")

    async with websockets.connect(f"ws://127.0.0.1:8087/ws/chat?conversation_id=B", max_size=8 << 20) as ws:
        print(f"\n[{ts()}] B 会话（全新，没有对话历史）：问回来")
        reply, tools = await turn(ws, "我住哪儿？我有什么饮食禁忌？")
        print("\nB 会话回答:", reply)
        print("B 会话工具:", tools)

    async with httpx.AsyncClient(base_url=base, trust_env=False, timeout=30) as http:
        data = (await http.get("/api/v1/memories")).json()
        print("\n记忆条数（结束）:", data["count"], "tokenizer:", data["tokenizer"])
        for item in data["items"]:
            print("  -", item)


if __name__ == "__main__":
    asyncio.run(main())
