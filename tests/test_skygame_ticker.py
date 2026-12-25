# -*- coding: utf-8 -*-
# skyGame · 轮询循环（games/ticker.py）单元测试
#
# 覆盖：固定间隔/整分钟对齐的延时计算、start 用 ctx.create_task 注册并取消旧循环、
# 单轮异常不拖垮循环。核心回归：轮询不得走 ctx.schedule（平台活跃度按 tick 计次）。

from __future__ import annotations

import asyncio

import pytest

from plugins_v2.skyGame.games import ticker


class _Task:
    def __init__(self) -> None:
        self.cancelled = False
        self._done = False

    def done(self) -> bool:
        return self._done

    def cancel(self) -> None:
        self.cancelled = True
        self._done = True


class _Log:
    def __init__(self) -> None:
        self.records: list[tuple[str, str]] = []

    def error(self, msg: str, *args: object) -> None:
        self.records.append(("ERROR", msg % args if args else msg))


class _Ctx:
    def __init__(self) -> None:
        self.log = _Log()
        self.created: list[tuple[str, object, _Task]] = []

    def create_task(self, coro: object, name: str = "") -> _Task:
        task = _Task()
        self.created.append((name, coro, task))
        close = getattr(coro, "close", None)
        if callable(close):
            close()  # 不真跑无限循环，避免 coroutine never awaited 警告
        return task


@pytest.fixture(autouse=True)
def _clean_loops() -> object:
    ticker._loops.clear()
    ticker._fns.clear()
    ticker._specs.clear()
    yield
    ticker._loops.clear()
    ticker._fns.clear()
    ticker._specs.clear()


def test_next_delay_fixed_interval() -> None:
    assert ticker._next_delay(5, None) == 5
    assert ticker._next_delay(0.1, None) == 0.5  # 下限 0.5s，防止空转


def test_next_delay_aligns_to_minute_boundary(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(ticker.time, "time", lambda: 1_000_030.0)
    # 1_000_030 % 600 = 430 → 等 170 秒到下一个 10 分边界
    assert ticker._next_delay(600, 10) == 170


def test_start_uses_create_task_and_stop_cancels(monkeypatch: pytest.MonkeyPatch) -> None:
    ctx = _Ctx()

    async def fn() -> None:
        pass

    ticker.start(ctx, "demo", fn, interval=5, name="演示")
    assert [name for name, _, _ in ctx.created] == ["演示"]
    assert ticker._fns["demo"] is fn
    assert ticker._specs["demo"] == {"interval": 5, "align_minutes": None, "name": "演示"}

    ticker.stop(ctx, "demo")
    assert ctx.created[0][2].cancelled is True
    assert "demo" not in ticker._fns
    ticker.stop(ctx, "demo")  # 重复 stop 静默


def test_start_replaces_previous_loop(monkeypatch: pytest.MonkeyPatch) -> None:
    ctx = _Ctx()

    async def fn() -> None:
        pass

    ticker.start(ctx, "demo", fn, interval=5)
    ticker.start(ctx, "demo", fn, interval=5)
    assert len(ctx.created) == 2
    assert ctx.created[0][2].cancelled is True  # 旧循环被取消，不会出现双份轮询


@pytest.mark.asyncio
async def test_run_survives_exception_and_keeps_looping() -> None:
    ctx = _Ctx()
    calls = 0

    async def boom() -> None:
        nonlocal calls
        calls += 1
        raise RuntimeError("单轮失败")

    with pytest.raises(asyncio.TimeoutError):
        await asyncio.wait_for(ticker._run(ctx, boom, 0.5, None, "演示"), timeout=0.8)
    assert calls >= 1
    assert any("演示 轮询异常" in msg for _, msg in ctx.log.records)
