from __future__ import annotations

from datetime import UTC, datetime, timedelta

from rana.tasks import ScheduleRunner, TaskStore, next_cron_time


def make_store(tmp_path) -> TaskStore:
    return TaskStore(tmp_path / "tasks.sqlite")


def future(seconds: int = 0) -> str:
    return (datetime.now(UTC) + timedelta(seconds=seconds)).isoformat(timespec="seconds")


def test_create_and_get(tmp_path):
    store = make_store(tmp_path)
    task = store.create("写个文件")
    assert task.status == "queued"
    assert task.attempts == 0
    assert store.get(task.id).prompt == "写个文件"
    store.close()


def test_idempotency_key_dedupes(tmp_path):
    store = make_store(tmp_path)
    first = store.create("写个文件", idempotency_key="k1")
    second = store.create("写个文件", idempotency_key="k1")
    assert first.id == second.id
    assert len(store.list()) == 1
    store.close()


def test_claim_respects_priority(tmp_path):
    store = make_store(tmp_path)
    store.create("低优先级", priority=0)
    high = store.create("高优先级", priority=9)
    claimed = store.claim()
    assert claimed is not None and claimed.id == high.id
    assert claimed.status == "running"
    assert claimed.attempts == 1
    store.close()


def test_claim_skips_future_tasks(tmp_path):
    store = make_store(tmp_path)
    store.create("还没到点", run_after=future(3600))
    assert store.claim() is None
    store.close()


def test_retry_then_failed(tmp_path):
    store = make_store(tmp_path)
    task = store.create("会失败", max_attempts=2)
    claimed = store.claim()
    assert claimed is not None

    requeued = store.fail(task.id, "RuntimeError: boom")
    assert requeued.status == "queued"
    assert requeued.last_error.startswith("RuntimeError")
    assert requeued.run_after > future(-1)

    claimed = store.claim(now=future(120))
    assert claimed is not None
    failed = store.fail(task.id, "RuntimeError: again")
    assert failed.status == "failed"
    assert failed.attempts == 2
    store.close()


def test_recover_stale_running(tmp_path):
    store = make_store(tmp_path)
    store.create("卡住的任务")
    store.claim()
    assert store.get(store.list()[0].id).status == "running"
    recovered = store.recover_stale(now=future(3600))
    assert recovered == 1
    assert store.list()[0].status == "queued"
    store.close()


def test_cancel_queued(tmp_path):
    store = make_store(tmp_path)
    task = store.create("取消我")
    assert store.cancel(task.id).status == "cancelled"
    assert store.claim() is None
    store.close()


def test_cron_next_time_is_future_and_valid():
    upcoming = next_cron_time("0 8 * * *", "Asia/Shanghai")
    parsed = datetime.fromisoformat(upcoming)
    assert parsed > datetime.now(UTC)
    hours = parsed.astimezone().hour
    assert isinstance(hours, int)


def test_schedule_tick_creates_task_once_per_occurrence(tmp_path):
    store = make_store(tmp_path)
    schedule = store.create_schedule(title="早报", prompt="汇报今天安排", cron="* * * * *")
    runner = ScheduleRunner(store)

    fired_at = future(120)
    assert runner.tick(now=fired_at) == 1
    created = store.list()
    assert len(created) == 1
    assert created[0].prompt == "汇报今天安排"
    assert created[0].origin == f"schedule:{schedule['id']}"

    # 同一个时刻再跑一次：next_run_at 已经推到后面，不该重复投递
    assert runner.tick(now=fired_at) == 0
    assert len(store.list()) == 1
    store.close()


def test_schedule_advances_next_run(tmp_path):
    store = make_store(tmp_path)
    schedule = store.create_schedule(title="早报", prompt="汇报", cron="0 8 * * *")
    before = store.get_schedule(schedule["id"])["next_run_at"]
    runner = ScheduleRunner(store)
    runner.tick(now=before)
    after = store.get_schedule(schedule["id"])["next_run_at"]
    assert after > before
    store.close()
