from __future__ import annotations

import json

import pytest
from agents import OpenAIChatCompletionsModel
from openai import AsyncOpenAI

from rana.agents import VOICE_STYLE, build_boss, build_worker
from rana.persona import Persona, load_persona, persona_block
from rana.runtime import Bus


def make_model() -> OpenAIChatCompletionsModel:
    return OpenAIChatCompletionsModel(
        model="dummy", openai_client=AsyncOpenAI(api_key="test-key", base_url="http://localhost")
    )


def sample_persona() -> Persona:
    return Persona(
        name="小满",
        tone="简洁、略带冷幽默",
        address="老板",
        taboos=("不谈股票",),
    )


def test_persona_requires_name():
    with pytest.raises(ValueError):
        Persona.from_dict({"tone": "随便"})


def test_load_missing_file_returns_none(tmp_path):
    assert load_persona(tmp_path / "nope.json") is None
    assert load_persona(None) is None


def test_load_broken_json_returns_none(tmp_path):
    file = tmp_path / "persona.json"
    file.write_text("{not json", encoding="utf-8")
    assert load_persona(file) is None


def test_load_full_persona(tmp_path):
    file = tmp_path / "persona.json"
    file.write_text(
        json.dumps(
            {
                "name": "小满",
                "tone": "冷幽默",
                "address": "老板",
                "taboos": ["不谈股票"],
                "voice": "mimo_default",
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    persona = load_persona(file)
    assert persona is not None
    assert persona.name == "小满"
    assert persona.taboos == ("不谈股票",)
    assert persona.voice == "mimo_default"


def test_block_contains_fields_and_hard_rules():
    block = persona_block(sample_persona())
    assert "小满" in block
    assert "冷幽默" in block
    assert "老板" in block
    assert "不谈股票" in block
    # 两条硬规则必须同时在：不编经历、被问 AI 如实承认
    assert "绝不编造自己的个人经历" in block
    assert "你是 AI 吗" in block


def test_block_empty_without_persona():
    assert persona_block(None) == ""


def test_boss_gets_persona_but_worker_does_not():
    model = make_model()
    boss = build_boss(model, Bus(), tools=[], persona=sample_persona())
    worker = build_worker(model, tools=[])
    assert "小满" in boss.instructions
    assert "老板" in boss.instructions
    assert "小满" not in worker.instructions
    assert "老板" not in worker.instructions


def test_voice_style_still_applied_with_persona():
    model = make_model()
    boss = build_boss(model, Bus(), tools=[], persona=sample_persona(), channel="voice")
    assert "小满" in boss.instructions
    assert VOICE_STYLE.strip() in boss.instructions


def test_memory_block_still_appended():
    model = make_model()
    boss = build_boss(
        model,
        Bus(),
        tools=[],
        persona=sample_persona(),
        recalled=["我对花生过敏"],
    )
    assert "小满" in boss.instructions
    assert "我对花生过敏" in boss.instructions
