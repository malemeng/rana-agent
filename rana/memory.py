"""长期记忆：SQLite FTS5，中文用 trigram 分词，取不到就退回 unicode61/LIKE。

为什么自己留：轻量 harness 只做会话历史，不做跨会话记忆（决策 Q14）；
旧实现里 FTS5 + 中文拆词已经是能用资产，这里用 sqlite3 直接重写，去掉 SQLAlchemy。
"""

from __future__ import annotations

import re
import sqlite3
import time
from pathlib import Path

_SCHEMA = """
CREATE TABLE IF NOT EXISTS memories (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    content TEXT NOT NULL,
    source TEXT NOT NULL DEFAULT 'user',
    created_at TEXT NOT NULL
);
"""

_FTS_TRIGGERS = """
CREATE TRIGGER IF NOT EXISTS memories_fts_insert AFTER INSERT ON memories BEGIN
  INSERT INTO memory_fts(rowid, content) VALUES (new.rowid, new.content);
END;
CREATE TRIGGER IF NOT EXISTS memories_fts_delete AFTER DELETE ON memories BEGIN
  INSERT INTO memory_fts(memory_fts, rowid, content) VALUES ('delete', old.rowid, old.content);
END;
CREATE TRIGGER IF NOT EXISTS memories_fts_update AFTER UPDATE OF content ON memories BEGIN
  INSERT INTO memory_fts(memory_fts, rowid, content) VALUES ('delete', old.rowid, old.content);
  INSERT INTO memory_fts(rowid, content) VALUES (new.rowid, new.content);
END;
"""


def _terms(query: str) -> list[str]:
    """中文按二元组切，英文/数字按词切——unicode61 会把整句中文当成一个 token。"""
    words = re.findall(r"[^\W_]+", query, flags=re.UNICODE)[:16]
    terms: list[str] = []
    for word in words:
        terms.append(word)
        if re.search(r"[\u3400-\u9fff]", word) and len(word) > 2:
            terms.extend(word[i : i + 2] for i in range(len(word) - 1))
    return list(dict.fromkeys(terms))


class MemoryStore:
    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(self.path, check_same_thread=False)
        self._conn.execute("PRAGMA journal_mode=WAL")
        self._conn.executescript(_SCHEMA)
        self.tokenizer = self._init_fts()
        self._conn.commit()

    def _init_fts(self) -> str:
        for tokenizer in ("trigram", "unicode61"):
            clause = f", tokenize='{tokenizer}'" if tokenizer else ""
            try:
                self._conn.execute(
                    "CREATE VIRTUAL TABLE IF NOT EXISTS memory_fts USING fts5("
                    f"content, content='memories', content_rowid='rowid'{clause})"
                )
                self._conn.executescript(_FTS_TRIGGERS)
                self._conn.execute("INSERT INTO memory_fts(memory_fts) VALUES ('rebuild')")
                return tokenizer
            except sqlite3.OperationalError:
                continue
        return "like"

    def add(self, content: str, *, source: str = "user") -> int:
        text = content.strip()
        if not text:
            raise ValueError("记忆内容不能为空")
        cursor = self._conn.execute(
            "INSERT INTO memories(content, source, created_at) VALUES (?, ?, ?)",
            (text, source, time.strftime("%Y-%m-%dT%H:%M:%S")),
        )
        self._conn.commit()
        return int(cursor.lastrowid or 0)

    def recall(self, query: str, *, k: int = 6, fill_recent: bool = True) -> list[str]:
        """整句先查一遍，再按标点拆成小段分别查——多问题的一句话里，
        整句 trigram 往往命中不了任何一条记忆（实测“我住哪儿？我有什么饮食禁忌？”
        只能召回住址，漏掉过敏）。"""
        query = query.strip()
        if not query:
            return []
        segments = [part for part in re.split(r"[，。？！；、,\.?!;\s]+", query) if len(part) >= 2]
        results: list[str] = []
        for candidate in [query, *segments]:
            for hit in self._recall_one(candidate, k):
                if hit not in results:
                    results.append(hit)
            if len(results) >= k:
                break
        if fill_recent and len(results) < k:
            # 词面检索救不了同义改写（“饮食禁忌” vs “花生过敏”），
            # 个人记忆量小，用最近条目补位，让模型自己判断相关性。
            for item in self.recent(k=k):
                if item not in results:
                    results.append(item)
                if len(results) >= k:
                    break
        return results[:k]

    def _recall_one(self, query: str, k: int) -> list[str]:
        if not query.strip():
            return []
        if self.tokenizer != "like":
            phrase = query.replace('"', '""')
            try:
                rows = self._conn.execute(
                    "SELECT m.content FROM memory_fts f JOIN memories m ON m.id = f.rowid "
                    "WHERE memory_fts MATCH ? ORDER BY bm25(memory_fts) LIMIT ?",
                    (f'"{phrase}"', k),
                ).fetchall()
                if rows:
                    return [row[0] for row in rows]
            except sqlite3.OperationalError:
                pass
        # 没有精确命中时退回二元组 LIKE：trigram 只认 3 字以上的连续片段
        return self._like_recall(query, k)

    def _like_recall(self, query: str, k: int) -> list[str]:
        terms = _terms(query)
        if not terms:
            return []
        where = " OR ".join("content LIKE ?" for _ in terms)
        rows = self._conn.execute(
            f"SELECT content FROM memories WHERE {where} ORDER BY id DESC LIMIT ?",
            (*[f"%{term}%" for term in terms], k),
        ).fetchall()
        return [row[0] for row in rows]

    def recent(self, *, k: int = 20) -> list[str]:
        rows = self._conn.execute(
            "SELECT content FROM memories ORDER BY id DESC LIMIT ?", (k,)
        ).fetchall()
        return [row[0] for row in rows]

    def count(self) -> int:
        return int(self._conn.execute("SELECT COUNT(*) FROM memories").fetchone()[0])

    def close(self) -> None:
        self._conn.close()


def memory_block(memories: list[str]) -> str:
    """把召回结果拼成给主 agent 的上下文块。"""
    if not memories:
        return ""
    lines = "\n".join(f"- {item}" for item in memories)
    return f"\n\n你已经知道的长期记忆（与本次问题相关，可直接引用，不必再问用户）：\n{lines}"
