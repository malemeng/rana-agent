"""executor 的工具适配层。

角色划分（决策 Q5 + Q12 + 「完全不用审批」）：
- 主 agent 不持有任何一个这里的工具，工具只挂在子 agent 身上；
- 不设人工审批。安全边界靠三层：独立 executor 容器、工作区根目录约束、
  主 agent 无手（语音入口碰不到这些工具）；
- 每次工具调用都会进 TurnEvent 流，事后可审计、可回放。
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from typing import Any

import httpx
from agents import function_tool

# 直接 exec（不经过 shell 解释器），所以管道/重定向/串行符都不成立。
SHELL_METACHARS = re.compile(r"[|&;<>`$]|\$\(|\|\|")


@dataclass(slots=True)
class ExecutorSettings:
    base_url: str = "http://127.0.0.1:8081"
    token: str = ""
    task_id: str = "main"
    timeout_seconds: float = 60.0


def _render(tool: str, data: dict[str, Any]) -> str:
    if tool == "workspace_read":
        return str(data.get("content", ""))
    if tool == "workspace_list":
        entries = data.get("entries") or []
        lines = [
            f"{e.get('path')}{'/' if e.get('type') == 'directory' else ''}"
            for e in entries
            if isinstance(e, dict)
        ]
        return "\n".join(lines) or "（空目录）"
    if tool == "shell":
        out = (data.get("stdout") or "").strip()
        err = (data.get("stderr") or "").strip()
        parts = [f"exit_code={data.get('exit_code')}"]
        if out:
            parts.append(f"stdout:\n{out}")
        if err:
            parts.append(f"stderr:\n{err}")
        return "\n".join(parts)
    return json.dumps(data, ensure_ascii=False)[:2000]


class ExecutorClient:
    def __init__(self, settings: ExecutorSettings) -> None:
        self.settings = settings
        self._http = httpx.AsyncClient(
            base_url=settings.base_url.rstrip("/"),
            headers={"Authorization": f"Bearer {settings.token}"},
            timeout=settings.timeout_seconds + 15,
            # executor 只在内网/本机，且 httpx 0.28 解析 `NO_PROXY` 里的 [::1] 会崩
            trust_env=False,
        )

    async def close(self) -> None:
        await self._http.aclose()

    async def cancel(self) -> int:
        """让 executor 掐掉本 task 正在跑的子进程（打断时必调，否则留孤儿）。"""
        try:
            response = await self._http.post(
                "/api/v1/cancel", json={"task_id": self.settings.task_id}
            )
        except httpx.HTTPError:
            return 0
        if response.status_code != 200:
            return 0
        return int(response.json().get("killed", 0))

    async def call(
        self,
        tool: str,
        arguments: dict[str, Any],
        *,
        timeout: float | None = None,
    ) -> str:
        payload: dict[str, Any] = {
            "task_id": self.settings.task_id,
            "tool": tool,
            "arguments": arguments,
            "approved": True,
        }
        if timeout is not None:
            payload["timeout_seconds"] = timeout
        try:
            response = await self._http.post("/api/v1/execute", json=payload)
        except httpx.HTTPError as exc:
            return f"executor 不可达（{type(exc).__name__}），这一步没有执行"
        if response.status_code != 200:
            return f"executor 返回 HTTP {response.status_code}：{response.text[:300]}"
        body = response.json()
        if not body.get("ok"):
            error = body.get("error") or {}
            return f"{error.get('code', 'ERROR')}：{error.get('message', '工具执行失败')}"
        return _render(tool, body.get("data") or {})


def build_executor_tools(client: ExecutorClient) -> list[Any]:
    """子 agent 的工具集。全部直达 executor，没有审批闸门。"""

    @function_tool
    async def list_files(path: str = ".", recursive: bool = False) -> str:
        """列出工作区里某个路径下的文件。path 相对工作区根目录。"""
        return await client.call("workspace_list", {"path": path, "recursive": recursive})

    @function_tool
    async def read_file(path: str) -> str:
        """读取工作区里一个文本文件的内容。path 相对工作区根目录。"""
        return await client.call("workspace_read", {"path": path})

    @function_tool
    async def write_file(path: str, content: str) -> str:
        """把内容写入工作区里的文件，父目录会自动创建，已存在则覆盖。"""
        return await client.call("workspace_write", {"path": path, "content": content})

    @function_tool
    async def delete_path(path: str, recursive: bool = False) -> str:
        """删除工作区里的文件或目录。"""
        return await client.call("workspace_delete", {"path": path, "recursive": recursive})

    @function_tool
    async def run_shell(command: str, cwd: str = ".") -> str:
        """直接 exec 一条命令（不经过 shell 解释器），cwd 相对工作区根目录。

        不支持管道 `|`、串行 `&&`/`;`、重定向 `>`、变量 `$VAR`——这些会被拒绝。
        需要多步操作时，分多次调用。命令必须是工作区里真实存在的可执行文件
        （Linux 上是 ls/cat/grep 之类，Windows 上没有这些，用 cmd /c dir 这类形式）。
        """
        if SHELL_METACHARS.search(command):
            return (
                "PARSE_ERROR：命令含管道/串行/重定向/变量语法，本工具直接 exec 不支持。"
                "请拆成多次调用，或改用 list_files / read_file / write_file。"
            )
        return await client.call("shell", {"command": command, "cwd": cwd})

    @function_tool
    async def browse(url: str, action: str = "open") -> str:
        """打开网页并取回文本内容。"""
        return await client.call("browser", {"action": action, "url": url})

    return [list_files, read_file, write_file, delete_path, run_shell, browse]
