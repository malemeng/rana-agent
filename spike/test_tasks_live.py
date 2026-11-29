"""验证任务运行时：投递任务 → runner 用 harness 会话执行 → 落盘 + 状态 done。"""

from __future__ import annotations

import asyncio
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import httpx  # noqa: E402

BASE = "http://127.0.0.1:8092"
WS = ROOT / "spike" / "_ws"


async def main() -> None:
    async with httpx.AsyncClient(base_url=BASE, trust_env=False, timeout=60) as http:
        created = (await http.post(
            "/api/v1/tasks",
            json={
                "prompt": "在工作区新建 tasks/demo.md，写入三行：a、b、c。写完确认一下文件内容。",
                "conversation_id": "task-demo",
            },
        )).json()
        print("已投递:", created)
        task_id = created["id"]

        # 幂等：同样的 key 再投一次，应该还是同一个任务
        first = (await http.post(
            "/api/v1/tasks",
            json={"prompt": "幂等测试", "idempotency_key": "demo-key"},
        )).json()
        second = (await http.post(
            "/api/v1/tasks",
            json={"prompt": "幂等测试", "idempotency_key": "demo-key"},
        )).json()
        print("幂等:", first["id"], second["id"], "一致" if first["id"] == second["id"] else "不一致")

        schedule = (await http.post(
            "/api/v1/schedules",
            json={"title": "早报", "prompt": "汇报今天安排", "cron": "0 8 * * *"},
        )).json()
        print("日程:", schedule["title"], "下次:", schedule["next_run_at"])

        status = "queued"
        started = time.monotonic()
        while time.monotonic() - started < 180:
            items = (await http.get("/api/v1/tasks", params={"limit": 10})).json()["items"]
            current = next((item for item in items if item["id"] == task_id), None)
            if current is None:
                break
            status = current["status"]
            print(f"  [{time.monotonic() - started:5.1f}s] {status} attempts={current['attempts']}")
            if status in {"done", "failed", "cancelled"}:
                print("结果:", (current["result"] or "")[:200])
                print("错误:", current["last_error"])
                break
            await asyncio.sleep(5)

    target = WS / "main" / "tasks" / "demo.md"
    print("落盘:", target.exists(), target)
    if target.exists():
        print(target.read_text(encoding="utf-8"))


if __name__ == "__main__":
    asyncio.run(main())
