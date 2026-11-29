"""对着真实的 uvicorn 进程测 WS 契约：多轮 + 打断。

TestClient 的 portal 在“边收边发”时不可靠，改用真端口。
"""

from __future__ import annotations

import asyncio
import json
import time

import websockets

T0 = time.monotonic()
URL = "ws://127.0.0.1:8082/ws/chat?conversation_id=live-1"


def ts() -> str:
    return f"{time.monotonic() - T0:6.2f}s"


async def main() -> None:
    async with websockets.connect(URL, max_size=8 * 1024 * 1024) as ws:
        print(f"[{ts()}] 已连接")

        async def turn(text: str, cancel_on: str | None = None, wait: float = 0.0) -> str:
            await ws.send(json.dumps({"type": "text", "text": text}))
            cancelled = False
            while True:
                raw = await asyncio.wait_for(ws.recv(), timeout=180)
                event = json.loads(raw)
                kind = event["kind"]
                if kind != "text_delta":
                    print(
                        f"[{ts()}] {kind:<16}{event.get('agent',''):<5}"
                        f"{event.get('tool','')} {event.get('text','')[:40]}"
                        f"{event.get('detail','')[:60]}"
                    )
                if cancel_on and not cancelled and cancel_on in event.get("tool", ""):
                    await asyncio.sleep(wait)
                    print(f"[{ts()}] >>> 发送 cancel")
                    await ws.send(json.dumps({"type": "cancel"}))
                    cancelled = True
                if kind in {"turn_finished", "turn_cancelled", "turn_failed"}:
                    return kind

        result = await turn("工作区里有哪些文件？列出来。")
        print(f"[{ts()}] 第一轮结束: {result}")

        result = await turn(
            "让执行员跑这条命令并等它结束：cmd /c ping -n 10 127.0.0.1",
            cancel_on="run_shell",
            wait=1.5,
        )
        print(f"[{ts()}] 第二轮结束: {result}")


if __name__ == "__main__":
    asyncio.run(main())
