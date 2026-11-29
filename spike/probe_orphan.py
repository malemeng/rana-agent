"""验证：客户端断开后，executor 里的 shell 进程会不会继续跑（孤儿进程）。"""

from __future__ import annotations

import asyncio
import os
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import httpx  # noqa: E402

URL = "http://127.0.0.1:8081/api/v1/execute"
HEADERS = {"Authorization": "Bearer dev-token"}


async def main() -> None:
    payload = {
        "task_id": "orphan-test",
        "tool": "shell",
        "arguments": {"command": "cmd /c ping -n 30 127.0.0.1"},
        "timeout_seconds": 60,
    }
    async with httpx.AsyncClient(trust_env=False, timeout=90) as client:
        task = asyncio.create_task(client.post(URL, json=payload, headers=HEADERS))
        await asyncio.sleep(3)
        print("取消 HTTP 请求")
        task.cancel()
        try:
            await task
        except asyncio.CancelledError:
            print("请求已取消（客户端侧）")

    await asyncio.sleep(2)
    ps = await asyncio.create_subprocess_exec(
        "powershell", "-NoProfile", "-Command",
        "(Get-Process ping -ErrorAction SilentlyContinue | Measure-Object).Count",
        stdout=asyncio.subprocess.PIPE,
    )
    out, _ = await ps.communicate()
    count = out.decode(errors="replace").strip()
    print(f"取消后 2 秒仍在运行的 ping 进程数: {count}")
    print("结论:", "孤儿进程存在，取消没传到 executor" if count not in {"0", ""} else "已清理")


if __name__ == "__main__":
    asyncio.run(main())
