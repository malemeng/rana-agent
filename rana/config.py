"""最小配置加载：把仓库根的 .env 读进进程环境，不覆盖已存在的值。"""

from __future__ import annotations

import os
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
_loaded = False


def load_env(path: Path | None = None) -> None:
    global _loaded
    if _loaded:
        return
    _loaded = True
    env_file = path or REPO_ROOT / ".env"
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


def env(key: str, default: str | None = None) -> str:
    load_env()
    value = os.environ.get(key, default)
    if value is None:
        raise KeyError(f"缺少环境变量 {key}")
    return value
