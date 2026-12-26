"""平台调度恢复与后台每轮独立治理回归。"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator, Iterator
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest

from plugins_v2.skyGame.games import ticker


@pytest.fixture(autouse=True)
def _clean_registry() -> Iterator[None]:
    ticker._fns.clear()
    ticker._specs.clear()
    yield
    ticker._fns.clear()
    ticker._specs.clear()


@pytest.mark.parametrize("interval", [0.1, 5, 60])
def test_interval_uses_platform_not_create_task(interval: float) -> None:
    ctx = SimpleNamespace(schedule_interval=Mock(), create_task=Mock())
    callback = AsyncMock()
    ticker.start(ctx, "demo", callback, interval=interval, name="演示")
    ctx.schedule_interval.assert_called_once_with("演示", callback, seconds=max(0.5, interval))
    ctx.create_task.assert_not_called()
    assert ticker._fns["demo"] is callback
    ticker.stop(ctx, "demo")
    ticker.stop(ctx, "demo")
    assert "demo" not in ticker._fns


@pytest.mark.parametrize("minutes,cron", [(5, "*/5"), (10, "*/10"), (30, "*/30"), (60, 0)])
def test_aligned_poll_uses_cron(minutes: int, cron: object) -> None:
    ctx = SimpleNamespace(schedule_cron=Mock(), create_task=Mock())
    callback = AsyncMock()
    ticker.start(ctx, "demo", callback, interval=minutes * 60, align_minutes=minutes)
    ctx.schedule_cron.assert_called_once_with("demo", callback, minute=cron, second=0)
    ctx.create_task.assert_not_called()


async def test_background_rounds_execute_independently_and_close_on_cancel(monkeypatch: pytest.MonkeyPatch) -> None:
    in_execute = False
    rounds = []
    closed = []
    operations = []

    async def execute(operation: str, callback: object) -> float:
        nonlocal in_execute
        assert not in_execute
        in_execute = True
        operations.append(operation)
        try:
            return await callback()
        finally:
            in_execute = False

    async def source() -> AsyncIterator[float]:
        try:
            for n in range(10):
                assert in_execute
                rounds.append(n)
                yield 5
        finally:
            closed.append(True)

    async def sleep(delay: float) -> None:
        assert not in_execute
        assert delay == 5
        if len(rounds) == 2:
            raise asyncio.CancelledError

    monkeypatch.setattr(ticker.asyncio, "sleep", sleep)
    with pytest.raises(asyncio.CancelledError):
        await ticker._run_polls(SimpleNamespace(execute=execute), source())
    assert operations == ["poll", "poll"]
    assert rounds == [0, 1]
    assert closed == [True]


async def test_authorization_rejection_never_advances_rounds() -> None:
    attempted = []

    async def source() -> AsyncIterator[float]:
        attempted.append(True)
        yield 5

    ctx = SimpleNamespace(execute=AsyncMock(side_effect=PermissionError("未授权")))
    with pytest.raises(PermissionError):
        await ticker._run_polls(ctx, source())
    assert attempted == []
    ctx.execute.assert_awaited_once()


async def test_non_divisor_minutes_keep_epoch_alignment(monkeypatch: pytest.MonkeyPatch) -> None:
    ctx = SimpleNamespace(schedule_cron=Mock(), create_task=Mock())
    callback = AsyncMock()
    ticker.start(ctx, "demo", callback, interval=420, align_minutes=7)
    ctx.schedule_cron.assert_called_once_with("demo", ctx.schedule_cron.call_args.args[1], minute="*", second=0)
    scheduled = ctx.schedule_cron.call_args.args[1]
    monkeypatch.setattr(ticker.time, "time", lambda: 420.0)
    await scheduled()
    callback.assert_awaited_once()
    monkeypatch.setattr(ticker.time, "time", lambda: 480.0)
    await scheduled()
    callback.assert_awaited_once()
    ctx.create_task.assert_not_called()
