"""轮询薄调度封装：平台展示任务，空回调不计业务次数。"""

from __future__ import annotations

import asyncio
import time
from collections.abc import AsyncIterator
from contextlib import aclosing

_fns: dict[str, object] = {}
_specs: dict[str, dict[str, object]] = {}


def start(
    ctx: object,
    key: str,
    fn: object,
    *,
    interval: float,
    align_minutes: int | None = None,
    name: str = "",
    cron_hour: int | None = None,
    cron_minute: int = 0,
) -> None:
    """注册平台 interval/cron；停用和重载时由平台移除调度。"""
    label = name or key
    _fns[key] = fn
    _specs[key] = {"interval": interval, "align_minutes": align_minutes, "name": label}
    if cron_hour is not None:
        _specs[key].update(cron_hour=cron_hour, cron_minute=cron_minute)
        ctx.schedule_cron(label, fn, hour=cron_hour, minute=cron_minute, second=0)
    elif align_minutes:
        if 60 % align_minutes:

            async def _aligned_tick() -> None:
                """非整除小时的周期沿用 Unix 时间对齐，不在小时边界重置。"""
                if int(time.time() // 60) % align_minutes == 0:
                    await fn()

            ctx.schedule_cron(label, _aligned_tick, minute="*", second=0)
            return
        minute = 0 if align_minutes == 60 else f"*/{align_minutes}"
        ctx.schedule_cron(label, fn, minute=minute, second=0)
    else:
        ctx.schedule_interval(label, fn, seconds=max(0.5, interval))


def stop(ctx: object, key: str) -> None:
    """释放本地登记；平台生命周期负责取消任务。"""
    _fns.pop(key, None)
    _specs.pop(key, None)


async def _run_polls(ctx: object, rounds: AsyncIterator[float]) -> None:
    """每轮单独受控执行；生成器保留连接和跨轮状态，等待在 execute 外。"""
    async with aclosing(rounds):
        while True:
            delay = await ctx.execute("poll", lambda: anext(rounds))
            await asyncio.sleep(delay)
