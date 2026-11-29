"""验证 rana.api：POST 一问一答 + WS 多轮 + 打断。"""

from __future__ import annotations

import json
import os
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from fastapi.testclient import TestClient  # noqa: E402

from rana.api import create_app  # noqa: E402
from rana.tools.executor import ExecutorSettings  # noqa: E402


def load_env() -> None:
    for line in (ROOT / ".env").read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            k, v = line.split("=", 1)
            os.environ.setdefault(k.strip(), v.strip().strip("'\""))


T0 = time.monotonic()


def ts() -> str:
    return f"{time.monotonic() - T0:6.2f}s"


def main() -> None:
    load_env()
    db = ROOT / "spike" / "_api_test.sqlite"
    if db.exists():
        db.unlink()
    app = create_app(
        db_path=db,
        executor=ExecutorSettings(token="dev-token", task_id="api-test"),
    )
    client = TestClient(app)

    print(f"[{ts()}] healthz:", client.get("/healthz").json())

    with client.websocket_connect("/ws/chat?conversation_id=ws-1") as ws:
        ws.send_json({"type": "text", "text": "看下工作区里有什么文件，列出来。"})
        for _ in range(60):
            event = ws.receive_json()
            print(f"[{ts()}] {event['kind']:<17}{event.get('agent',''):<6}"
                  f"{event.get('tool','')} {event.get('text','')[:50]}{event.get('detail','')[:60]}")
            if event["kind"] in {"turn_finished", "turn_cancelled", "turn_failed"}:
                break

        print(f"\n[{ts()}] ---- 打断测试 ----")
        ws.send_json({"type": "text", "text": "跑一条命令：cmd /c timeout /t 12 /nobreak"})
        cancelled = False
        for step in range(80):
            event = ws.receive_json()
            print(f"[{ts()}] {event['kind']:<17}{event.get('agent',''):<6}"
                  f"{event.get('tool','')} {event.get('text','')[:40]}{event.get('detail','')[:50]}")
            if event["kind"] == "tool_call" and not cancelled and "run_shell" in event.get("tool", ""):
                print(f"[{ts()}] >>> 发送 cancel")
                ws.send_json({"type": "cancel"})
                cancelled = True
            if event["kind"] in {"turn_finished", "turn_cancelled", "turn_failed"}:
                print(f"[{ts()}] 结束原因: {event['kind']}")
                break


if __name__ == "__main__":
    main()
