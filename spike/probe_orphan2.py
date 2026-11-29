"""验证 cancel 是否真的打到了 executor：客户端断开后，孤儿进程必须被掐掉。"""

from __future__ import annotations

import asyncio
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import httpx  # noqa: E402

URL = "http://127.0.0.1:8081"
HEADERS = {"Authorization": "Bearer dev-token"}


async def ping_count() -> str:
    ps = await asyncio.create_subprocess_exec(
        "powershell", "-NoProfile", "-Command",
        "(Get-Process ping -ErrorAction SilentlyContinue | Measure-Object).Count",
        stdout=asyncio.subprocess.PIPE,
    )
    out, _ = await ps.communicate()
    return out.decode(errors="replace").strip()


async def main() -> None:
    async with httpx.AsyncClient(trust_env=False, timeout=90, base_url=URL) as client:
        task = asyncio.create_task(
            client.post(
                "/api/v1/execute",
                json={
                    "task_id": "orphan-test",
                    "tool": "shell",
                    "arguments": {"command": "cmd /c ping -n 30 127.0.0.1"},
                    "timeout_seconds": 60,
                },
                headers=HEADERS,
            )
        )
        await asyncio.sleep(3)
        task.cancel()
        try:
            await task
        except asyncio.CancelledError:
            pass
        print("连接已断开，2 秒后检查孤儿:", await (lambda: asyncio.sleep(2))() or await ping_count())

        killed = (await client.post("/api/v1/cancel", json={"task_id": "orphan-test"}, headers=HEADERS)).json()
        print("cancel 返回:", killed)
        await asyncio.sleep(1.5)
        print("cancel 之后仍在跑的 ping:", await ping_count())


if __name__ == "__main__":
    asyncio.run(main())
