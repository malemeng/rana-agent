from __future__ import annotations

import array

from rana.events import TurnEvent
from rana.voice import (
    VoiceScript,
    sanitize_for_speech,
    split_sentences,
    trim_silence,
    utterance_lines,
)


def pcm_of(samples: list[int]) -> bytes:
    buffer = array.array("h", samples)
    return buffer.tobytes()


def test_trim_silence_cuts_edges():
    silence = [0] * 2400  # 0.1s
    voiced = [2000] * 4800  # 0.2s
    pcm = pcm_of(silence + voiced + silence)
    trimmed = trim_silence(pcm)
    assert len(trimmed) < len(pcm)
    assert len(trimmed) >= len(pcm_of(voiced))


def test_trim_silence_leaves_all_silence_alone():
    pcm = pcm_of([0] * 4800)
    assert trim_silence(pcm)



def test_sanitize_strips_paths_and_markdown():
    raw = "工作区（`F:\\dev\\personal agent\\spike\\_ws\\main`）是空的。"
    cleaned = sanitize_for_speech(raw)
    assert "F:\\dev" not in cleaned
    assert "`" not in cleaned
    assert "工作区" in cleaned


def test_sanitize_caps_long_text_at_sentence_end():
    raw = "第一句话在这里。" * 20
    cleaned = sanitize_for_speech(raw)
    assert len(cleaned) <= 120
    assert cleaned.endswith("。")



def boss_delta(text: str) -> TurnEvent:
    return TurnEvent("text_delta", agent="管家", text=text)


def worker_delta(text: str) -> TurnEvent:
    return TurnEvent("text_delta", agent="执行员", text=text)


def test_split_sentences_keeps_tail():
    sentences, rest = split_sentences("好的。我这就去办")
    assert sentences == ["好的。"]
    assert rest == "我这就去办"


def test_split_sentences_hard_cut_long_tail():
    long_tail = "啊" * 80
    sentences, rest = split_sentences(long_tail)
    assert sentences and len(sentences[0]) >= 60
    assert len(rest) < 60


def test_only_boss_text_is_spoken():
    lines = utterance_lines(
        [
            boss_delta("我先看看。"),
            worker_delta("内部：我在读文件，读完了。"),
            boss_delta("看完了，两个文件。"),
            TurnEvent("turn_finished", text="看完了，两个文件。"),
        ]
    )
    joined = "".join(lines)
    assert "内部" not in joined
    assert "我先看看。" in joined
    assert "两个文件" in joined


def test_delegation_progress_spoken_once():
    events = [
        boss_delta("好。"),
        TurnEvent("tool_call", agent="管家", tool="派给执行员"),
        TurnEvent("tool_call", agent="管家", tool="派给执行员"),
        TurnEvent("turn_finished", text="办好了。"),
    ]
    lines = utterance_lines(events)
    assert lines.count("好，我去办。") == 1


def test_cancel_discards_buffer():
    script = VoiceScript()
    script.feed(boss_delta("我正在处"))
    assert script.feed(TurnEvent("turn_cancelled")) == []
    assert script.buffer == ""


def test_finish_flushes_tail():
    script = VoiceScript()
    assert script.feed(boss_delta("已经好了")) == []
    assert script.feed(TurnEvent("turn_finished", text="已经好了")) == ["已经好了"]


def test_finish_falls_back_to_final_text():
    """短回复可能整段没有句末标点，靠 turn_finished 的 text 兜底。"""
    script = VoiceScript()
    assert script.feed(TurnEvent("turn_finished", text="在杭州。")) == ["在杭州。"]


def test_final_text_spoken_even_after_progress_line():
    """实测回归：只有进度语、没有正文时，用户永远听不到答案。"""
    script = VoiceScript()
    script.feed(TurnEvent("tool_call", agent="管家", tool="派给执行员"))
    assert script.feed(boss_delta("好，我去办。")) == ["好，我去办。"]
    assert script.feed(TurnEvent("turn_finished", text="工作区是空的。")) == ["工作区是空的。"]


def test_final_text_not_repeated_when_already_spoken():
    script = VoiceScript()
    assert script.feed(boss_delta("工作区是空的。")) == ["工作区是空的。"]
    assert script.feed(TurnEvent("turn_finished", text="工作区是空的。")) == []


def test_failure_is_spoken():
    script = VoiceScript()
    assert script.feed(TurnEvent("turn_failed", detail="boom")) == ["抱歉，这一步出错了。"]
