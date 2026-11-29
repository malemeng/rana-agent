"""常驻人设：把配置里的一段描述拼进主 agent 的指令。

边界（来自对齐结论）：
- 只作用于**主 agent 对外说的话**，子 agent 保持中性——执行层掺角色会让工具调用变得不可预测；
- 不编造个人经历，被问是不是 AI 如实承认；
- 存独立配置文件，不进记忆库（记忆只放用户的事实）；
- 改动下一轮立即生效，历史消息不改写。
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

DEFAULT_VOICE = "mimo_default"


@dataclass(frozen=True, slots=True)
class Persona:
    name: str
    tone: str = ""
    address: str = ""
    taboos: tuple[str, ...] = field(default_factory=tuple)
    voice: str = DEFAULT_VOICE

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Persona:
        name = str(data.get("name", "")).strip()
        if not name:
            raise ValueError("人设必须有 name")
        taboos = data.get("taboos") or ()
        if isinstance(taboos, str):
            taboos = [taboos]
        return cls(
            name=name,
            tone=str(data.get("tone", "")).strip(),
            address=str(data.get("address", "")).strip(),
            taboos=tuple(str(item).strip() for item in taboos if str(item).strip()),
            voice=str(data.get("voice") or DEFAULT_VOICE).strip() or DEFAULT_VOICE,
        )


def load_persona(path: str | Path | None) -> Persona | None:
    """读不到或读坏了就当没有——人设是增强项，不该因为它起不来服务。"""
    if not path:
        return None
    file = Path(path)
    if not file.is_file():
        return None
    try:
        data = json.loads(file.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict):
        return None
    try:
        return Persona.from_dict(data)
    except ValueError:
        return None


def persona_block(persona: Persona | None) -> str:
    """拼进主 agent instructions 的文本块。没有配置就返回空串。"""
    if persona is None:
        return ""
    lines = ["\n\n你的人设（整个会话保持一致，不要自行更改）：", f"- 名字：{persona.name}"]
    if persona.tone:
        lines.append(f"- 语气：{persona.tone}")
    if persona.address:
        lines.append(f"- 称呼用户：{persona.address}")
    if persona.taboos:
        lines.append(f"- 忌讳：{'；'.join(persona.taboos)}")
    lines.append(
        "- 硬规则：绝不编造自己的个人经历（今天做了什么、去过哪里、有什么私人关系）；"
        "被问到这些时直说你没有真实生活，只能陪聊。"
    )
    lines.append("- 硬规则：如果被问“你是 AI 吗”，如实承认，不要出戏否认。")
    return "\n".join(lines)
