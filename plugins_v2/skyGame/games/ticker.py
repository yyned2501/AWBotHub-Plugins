# -*- coding: utf-8 -*-
"""轮询循环：统一用 ctx.create_task，不用 ctx.schedule。

平台「活跃度」统计按 ctx.schedule 的每次回调计 1 次（实测：skyDropAnswer 60s
tick → 60/h 精确相等；skyGame 846/h = 十点半 656 + 刮奖兜底 60 + 轮盘 60 +
掉落守卫 60），十点半 5 秒一轮询一天就记 2 万次。养马/炸金花本来就用
ctx.create_task 循环，不计活跃度；四个轮询统一走这里（v1.32.0）。

任务由 ctx.create_task 创建，平台停用/重载时随插件任务取消；stop() 也显式取消，
避免重复 start 出现双份轮询。
"""

from __future__ import annotations

import asyncio
import time

_loops: dict[str, object] = {}
_fns: dict[str, object] = {}
_specs: dict[str, dict[str, object]] = {}


def _next_delay(interval: float, align_minutes: int | None) -> float:
    """下一次执行前等多久：cron 模式对齐整分钟边界，否则用固定间隔。"""
    if align_minutes:
        period = align_minutes * 60
        return max(1.0, period - (time.time() % period))
    return max(0.5, interval)


async def _run(
    ctx: object,
    fn: object,
    interval: float,
    align_minutes: int | None,
    name: str,
) -> None:
    while True:
        await asyncio.sleep(_next_delay(interval, align_minutes))
        try:
            await fn()  # type: ignore[misc]
        except asyncio.CancelledError:
            raise
        except Exception as e:  # noqa: BLE001 - 单轮异常不拖垮循环
            ctx.log.error("%s 轮询异常: %r", name, e)


def start(
    ctx: object,
    key: str,
    fn: object,
    *,
    interval: float,
    align_minutes: int | None = None,
    name: str = "",
) -> None:
    """启动（或重启）名为 key 的后台轮询循环。"""
    stop(ctx, key)
    label = name or key
    _fns[key] = fn
    _specs[key] = {"interval": interval, "align_minutes": align_minutes, "name": label}
    _loops[key] = ctx.create_task(  # type: ignore[attr-defined]
        _run(ctx, fn, interval, align_minutes, label), name=label
    )


def stop(ctx: object, key: str) -> None:
    """取消名为 key 的循环（不存在时静默）。"""
    task = _loops.pop(key, None)
    _fns.pop(key, None)
    _specs.pop(key, None)
    if task is not None and not task.done():  # type: ignore[union-attr]
        task.cancel()  # type: ignore[union-attr]
