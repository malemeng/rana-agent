"""任务运行时：持久队列 + 租约 + 重试 + 定时日程。

对旧 `tasks.py`(692) + `scheduler.py`(228) 的语义做了等价重写，但去掉了 SQLAlchemy/alembic：
- 队列：优先级 + 先到先跑，租约过期自动回收；
- 重试：指数退避，超过上限置 failed，错误原文留在 last_error；
- 幂等：idempotency_key 唯一约束，重复提交只留一条；
- 日程：croniter 计算下一次，到点生成一个任务，任务本身走同一条执行体。

**执行体已换成 harness 会话**：一个任务 = 一个 `Turn`，产出写回 tasks.result。
"""

from __future__ import annotations

import asyncio
import sqlite3
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from croniter import croniter

from .runtime import Bus, Turn

SCHEMA = """
CREATE TABLE IF NOT EXISTS tasks (
  id TEXT PRIMARY KEY,
  conversation_id TEXT NOT NULL,
  prompt TEXT NOT NULL,
  status TEXT NOT NULL DEFAULT 'queued',
  priority INTEGER NOT NULL DEFAULT 0,
  attempts INTEGER NOT NULL DEFAULT 0,
  max_attempts INTEGER NOT NULL DEFAULT 3,
  run_after TEXT NOT NULL,
  lease_until TEXT,
  idempotency_key TEXT UNIQUE,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL,
  last_error TEXT,
  result TEXT,
  origin TEXT NOT NULL DEFAULT 'api'
);
CREATE INDEX IF NOT EXISTS tasks_due ON tasks(status, run_after);
CREATE TABLE IF NOT EXISTS schedules (
  id TEXT PRIMARY KEY,
  title TEXT NOT NULL,
  prompt TEXT NOT NULL,
  conversation_id TEXT NOT NULL,
  cron TEXT NOT NULL,
  timezone TEXT NOT NULL DEFAULT 'Asia/Shanghai',
  enabled INTEGER NOT NULL DEFAULT 1,
  next_run_at TEXT NOT NULL,
  last_run_at TEXT
);
"""


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def next_cron_time(
    expression: str, timezone: str = "Asia/Shanghai", after: str | None = None
) -> str:
    if not croniter.is_valid(expression):
        raise ValueError(f"无效的 cron 表达式: {expression}")
    zone = ZoneInfo(timezone)
    base = datetime.fromisoformat(after) if after else datetime.now(UTC)
    if base.tzinfo is None:
        base = base.replace(tzinfo=UTC)
    following = croniter(expression, base.astimezone(zone)).get_next(datetime)
    return following.astimezone(UTC).isoformat(timespec="seconds")


@dataclass(slots=True)
class Task:
    id: str
    conversation_id: str
    prompt: str
    status: str
    priority: int
    attempts: int
    max_attempts: int
    run_after: str
    lease_until: str | None
    created_at: str
    updated_at: str
    last_error: str | None
    result: str | None
    origin: str

    @classmethod
    def from_row(cls, row: sqlite3.Row) -> Task:
        return cls(
            id=row["id"],
            conversation_id=row["conversation_id"],
            prompt=row["prompt"],
            status=row["status"],
            priority=row["priority"],
            attempts=row["attempts"],
            max_attempts=row["max_attempts"],
            run_after=row["run_after"],
            lease_until=row["lease_until"],
            created_at=row["created_at"],
            updated_at=row["updated_at"],
            last_error=row["last_error"],
            result=row["result"],
            origin=row["origin"],
        )


class TaskStore:
    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(self.path, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._conn.execute("PRAGMA journal_mode=WAL")
        self._conn.executescript(SCHEMA)
        self._conn.commit()

    def close(self) -> None:
        self._conn.close()

    # --- 任务 ---

    def create(
        self,
        prompt: str,
        *,
        conversation_id: str = "tasks",
        priority: int = 0,
        max_attempts: int = 3,
        run_after: str | None = None,
        idempotency_key: str | None = None,
        origin: str = "api",
    ) -> Task:
        task_id = uuid.uuid4().hex[:12]
        now = _now()
        try:
            self._conn.execute(
                "INSERT INTO tasks(id, conversation_id, prompt, priority, max_attempts, run_after,"
                " idempotency_key, created_at, updated_at, origin)"
                " VALUES (?,?,?,?,?,?,?,?,?,?)",
                (
                    task_id,
                    conversation_id,
                    prompt,
                    priority,
                    max_attempts,
                    run_after or now,
                    idempotency_key,
                    now,
                    now,
                    origin,
                ),
            )
        except sqlite3.IntegrityError:
            row = self._conn.execute(
                "SELECT * FROM tasks WHERE idempotency_key = ?", (idempotency_key,)
            ).fetchone()
            return Task.from_row(row)
        self._conn.commit()
        return self.get(task_id)

    def get(self, task_id: str) -> Task:
        row = self._conn.execute("SELECT * FROM tasks WHERE id = ?", (task_id,)).fetchone()
        if row is None:
            raise KeyError(task_id)
        return Task.from_row(row)

    def list(self, *, status: str | None = None, limit: int = 50) -> list[Task]:
        if status:
            rows = self._conn.execute(
                "SELECT * FROM tasks WHERE status = ? ORDER BY created_at DESC LIMIT ?",
                (status, limit),
            ).fetchall()
        else:
            rows = self._conn.execute(
                "SELECT * FROM tasks ORDER BY created_at DESC LIMIT ?", (limit,)
            ).fetchall()
        return [Task.from_row(row) for row in rows]

    def claim(self, *, lease_seconds: int = 300, now: str | None = None) -> Task | None:
        now = now or _now()
        lease = (datetime.fromisoformat(now) + timedelta(seconds=lease_seconds)).isoformat(
            timespec="seconds"
        )
        row = self._conn.execute(
            "UPDATE tasks SET status='running', attempts=attempts+1, lease_until=?, updated_at=?"
            " WHERE id = (SELECT id FROM tasks WHERE status='queued' AND run_after <= ?"
            " ORDER BY priority DESC, created_at ASC LIMIT 1)"
            " RETURNING *",
            (lease, now, now),
        ).fetchone()
        self._conn.commit()
        return Task.from_row(row) if row else None

    def heartbeat(self, task_id: str, *, lease_seconds: int = 300) -> None:
        lease = (datetime.now(UTC) + timedelta(seconds=lease_seconds)).isoformat(timespec="seconds")
        self._conn.execute(
            "UPDATE tasks SET lease_until=?, updated_at=? WHERE id=? AND status='running'",
            (lease, _now(), task_id),
        )
        self._conn.commit()

    def complete(self, task_id: str, result: str) -> None:
        self._conn.execute(
            "UPDATE tasks SET status='done', result=?, lease_until=NULL, updated_at=? WHERE id=?",
            (result, _now(), task_id),
        )
        self._conn.commit()

    def fail(self, task_id: str, error: str, *, backoff_seconds: int = 5) -> Task:
        task = self.get(task_id)
        if task.attempts >= task.max_attempts:
            self._conn.execute(
                "UPDATE tasks SET status='failed', last_error=?, lease_until=NULL, updated_at=?"
                " WHERE id=?",
                (error[:2000], _now(), task_id),
            )
        else:
            delay = backoff_seconds * (2 ** max(0, task.attempts - 1))
            resume = (datetime.now(UTC) + timedelta(seconds=delay)).isoformat(timespec="seconds")
            self._conn.execute(
                "UPDATE tasks SET status='queued', last_error=?, run_after=?, lease_until=NULL,"
                " updated_at=? WHERE id=?",
                (error[:2000], resume, _now(), task_id),
            )
        self._conn.commit()
        return self.get(task_id)

    def cancel(self, task_id: str) -> Task:
        self._conn.execute(
            "UPDATE tasks SET status='cancelled', lease_until=NULL, updated_at=?"
            " WHERE id=? AND status IN ('queued','running')",
            (_now(), task_id),
        )
        self._conn.commit()
        return self.get(task_id)

    def recover_stale(self, now: str | None = None) -> int:
        """租约过期的 running 任务退回队列——进程重启或执行体崩掉时用。"""
        now = now or _now()
        cursor = self._conn.execute(
            "UPDATE tasks SET status='queued', lease_until=NULL, updated_at=?"
            " WHERE status='running' AND (lease_until IS NULL OR lease_until < ?)",
            (now, now),
        )
        self._conn.commit()
        return cursor.rowcount

    # --- 日程 ---

    def create_schedule(
        self,
        *,
        title: str,
        prompt: str,
        cron: str,
        conversation_id: str = "tasks",
        timezone: str = "Asia/Shanghai",
    ) -> dict[str, Any]:
        schedule_id = uuid.uuid4().hex[:12]
        next_run_at = next_cron_time(cron, timezone)
        self._conn.execute(
            "INSERT INTO schedules(id, title, prompt, conversation_id, cron, timezone, next_run_at)"
            " VALUES (?,?,?,?,?,?,?)",
            (schedule_id, title, prompt, conversation_id, cron, timezone, next_run_at),
        )
        self._conn.commit()
        return self.get_schedule(schedule_id)

    def get_schedule(self, schedule_id: str) -> dict[str, Any]:
        row = self._conn.execute(
            "SELECT * FROM schedules WHERE id = ?", (schedule_id,)
        ).fetchone()
        if row is None:
            raise KeyError(schedule_id)
        return dict(row)

    def list_schedules(self) -> list[dict[str, Any]]:
        rows = self._conn.execute("SELECT * FROM schedules ORDER BY next_run_at").fetchall()
        return [dict(row) for row in rows]

    def due_schedules(self, now: str | None = None) -> list[dict[str, Any]]:
        now = now or _now()
        rows = self._conn.execute(
            "SELECT * FROM schedules WHERE enabled=1 AND next_run_at <= ? ORDER BY next_run_at",
            (now,),
        ).fetchall()
        return [dict(row) for row in rows]

    def advance_schedule(self, schedule_id: str, *, fired_at: str) -> None:
        schedule = self.get_schedule(schedule_id)
        upcoming = next_cron_time(schedule["cron"], schedule["timezone"], after=fired_at)
        self._conn.execute(
            "UPDATE schedules SET next_run_at=?, last_run_at=? WHERE id=?",
            (upcoming, fired_at, schedule_id),
        )
        self._conn.commit()


class TaskRunner:
    """把队列里的任务跑成一次 harness 会话。"""

    def __init__(self, runtime: Any, store: TaskStore, *, poll_seconds: float = 2.0) -> None:
        self.runtime = runtime
        self.store = store
        self.poll_seconds = poll_seconds
        self._task: asyncio.Task | None = None
        self._active: dict[str, Turn] = {}

    async def start(self) -> None:
        self._task = asyncio.create_task(self._loop())

    async def stop(self) -> None:
        if self._task:
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
            self._task = None

    async def _loop(self) -> None:
        while True:
            try:
                await self.tick()
            except Exception:  # noqa: BLE001 - 调度循环不能因为单次异常退出
                pass
            await asyncio.sleep(self.poll_seconds)

    async def tick(self) -> Task | None:
        """取一个到期任务并执行完；没有就返回 None。测试里可以直接调。"""
        task = self.store.claim()
        if task is None:
            return None
        await self.execute(task)
        return self.store.get(task.id)

    async def execute(self, task: Task) -> None:
        bus = Bus()
        heartbeat = asyncio.create_task(self._heartbeat(task.id))
        try:
            turn = await self.runtime.turn(task.conversation_id, task.prompt, bus, channel="task")
            self._active[task.id] = turn
            final = ""
            async for event in turn:
                if event.kind == "turn_finished":
                    final = event.text
                elif event.kind == "turn_failed":
                    raise RuntimeError(event.detail or "turn failed")
            self.store.complete(task.id, final)
        except asyncio.CancelledError:
            self.store.cancel(task.id)
            raise
        except Exception as exc:  # noqa: BLE001 - 失败要落库并重试
            self.store.fail(task.id, f"{type(exc).__name__}: {exc}")
        finally:
            self._active.pop(task.id, None)
            heartbeat.cancel()

    async def _heartbeat(self, task_id: str) -> None:
        while True:
            await asyncio.sleep(30)
            self.store.heartbeat(task_id)

    def cancel(self, task_id: str) -> Task:
        turn = self._active.get(task_id)
        if turn is not None:
            turn.cancel()
        return self.store.cancel(task_id)


class ScheduleRunner:
    """到点把日程变成一个任务；任务本身由 TaskRunner 执行。"""

    def __init__(self, store: TaskStore, *, poll_seconds: float = 30.0) -> None:
        self.store = store
        self.poll_seconds = poll_seconds
        self._task: asyncio.Task | None = None

    async def start(self) -> None:
        self._task = asyncio.create_task(self._loop())

    async def stop(self) -> None:
        if self._task:
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
            self._task = None

    async def _loop(self) -> None:
        while True:
            try:
                self.tick()
            except Exception:  # noqa: BLE001
                pass
            await asyncio.sleep(self.poll_seconds)

    def tick(self, now: str | None = None) -> int:
        fired = 0
        for schedule in self.store.due_schedules(now):
            fired_at = now or _now()
            self.store.create(
                schedule["prompt"],
                conversation_id=schedule["conversation_id"],
                idempotency_key=f"{schedule['id']}:{schedule['next_run_at']}",
                origin=f"schedule:{schedule['id']}",
            )
            self.store.advance_schedule(schedule["id"], fired_at=fired_at)
            fired += 1
        return fired
