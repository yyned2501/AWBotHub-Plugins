# -*- coding: utf-8 -*-
# 天空游戏 · 幸运轮盘免费抽奖
#
# 门户幸运大转盘的免费次数由当日随机掉落累计兑换（/info 可见「免费抽奖次数」），
# 当天不用隔天作废。本模块每天到配置时刻（默认 23:50）把剩余免费次数一次性抽掉。
#
# API（2026-08-19 实测）：
#   GET  /api/portal/lucky        → lucky.freeSpins 剩余免费次数
#   POST /api/portal/lucky/spin   {count, requestKey} → 免费次数优先抵扣（costAmount=0），
#        result{spinCount/freeSpinCount/costAmount/silverGain/balanceAfter/summary[]}
#
# kv 键：
#   lucky:last_draw_date  最近一次成功抽奖的日期（YYYY-MM-DD，每日幂等）

from __future__ import annotations

import asyncio
import datetime

from . import ai_review, daily_report, hdsky_auth, ticker
from .hdsky import HdskyClient, request_key, resolve_proxy

_KV_LAST_DRAW_DATE = "lucky:last_draw_date"

_LUCKY_PATH = "/api/portal/lucky"
_SPIN_PATH = "/api/portal/lucky/spin"
_DEFAULT_DRAW_TIME = "23:50"


def _draw_minutes(cfg: dict) -> int:
    """解析每日抽奖时刻 lucky_draw_time（HH:MM）为分钟数；非法回退默认 23:50。"""
    raw = str(cfg.get("lucky_draw_time", _DEFAULT_DRAW_TIME) or _DEFAULT_DRAW_TIME).strip()
    try:
        hh, mm = raw.split(":")
        h, m = int(hh), int(mm)
        if 0 <= h <= 23 and 0 <= m <= 59:
            return h * 60 + m
    except ValueError:
        pass
    return 23 * 60 + 50


def should_draw(cfg: dict, kv: object, now: datetime.datetime | None = None) -> bool:
    """到了当日抽奖时刻且今天还没抽过 → True。"""
    if not bool(cfg.get("lucky_enabled", True)):
        return False
    now = now or datetime.datetime.now()
    if str(kv.get(_KV_LAST_DRAW_DATE, "") or "") == now.strftime("%Y-%m-%d"):
        return False
    cur = now.hour * 60 + now.minute
    return cur >= _draw_minutes(cfg)


async def draw_free_spins(ctx: object, cfg: dict, client: HdskyClient) -> bool:
    """查询剩余免费次数并一次抽完；成功返回 True（调用方负责记日期）。"""
    data = await client.get(_LUCKY_PATH)
    if "_error" in data:
        ctx.log.warning("幸运轮盘状态请求失败: %s", data["_error"] or "未知网络错误")
        client.reset_csrf()
        return False
    free = int((data.get("lucky") or {}).get("freeSpins") or 0)
    if free <= 0:
        ctx.log.info("幸运轮盘：今日无免费抽奖次数，跳过")
        return True  # 无次数也算处理完，记日期避免当天反复查询
    try:
        resp = await client.post(_SPIN_PATH, {"count": free, "requestKey": request_key()})
    except Exception:
        if hasattr(ctx, "record_activity"):
            ctx.record_activity(success=False)
        raise
    result = resp.get("result") if isinstance(resp, dict) else None
    success = bool(resp.get("ok") and isinstance(result, dict) and result.get("ok"))
    if hasattr(ctx, "record_activity"):
        ctx.record_activity(success=success)
    if not success:
        err = (result or {}).get("message") or resp.get("_error") or "未知错误"
        ctx.log.warning("幸运轮盘抽奖失败: %s", err)
        return False
    msg = daily_report.format_lucky_result(result)
    ctx.log.info("幸运轮盘：%s", msg.replace("\n", "；"))
    await daily_report.send_report(ctx, cfg, result)
    # AI 评价（v1.23.16）：抽奖结果有输有赢，开关在「AI 评价」配置
    await ai_review.review(ctx, cfg, "lucky", int(result.get("silverGain", 0) or 0), msg, actions="幸运轮盘免费抽奖")
    return True


async def _lucky_tick(ctx: object) -> bool:
    """每日到点抽掉免费次数；跳过和已处理返回 True，失败返回 False。"""
    cfg = ctx.config
    if not should_draw(cfg, ctx.kv):
        return True
    async with HdskyClient(log=ctx.log, cookie_provider=lambda: hdsky_auth.cookie_provider(ctx)) as client:
        if cfg.get("auth_auto_renew", True):
            client.set_renewer(hdsky_auth.renewer_for(ctx))  # 401 时自动续期并重试
        client.configure(
            str(cfg.get("hdsky_cookie_file", "") or ""),
            str(cfg.get("hdsky_base_url", "") or ""),
            debug_enabled=bool(cfg.get("hdsky_debug", False)),
            debug_file=str(cfg.get("hdsky_debug_file", "") or ""),
            proxy=resolve_proxy(ctx, cfg),
        )
        if await draw_free_spins(ctx, cfg, client):
            ctx.kv.set(_KV_LAST_DRAW_DATE, datetime.datetime.now().strftime("%Y-%m-%d"))
            return True
    return False


def start(ctx: object) -> None:
    """按配置时刻注册每日免费抽奖，失败有界重试，日期保证幂等。"""
    cfg = ctx.config
    if not bool(cfg.get("lucky_enabled", True)):
        ctx.log.info("幸运轮盘免费抽奖未启用")
        return

    async def _tick() -> None:
        for attempt in range(3):
            try:
                if await _lucky_tick(ctx):
                    return
            except Exception as e:
                ctx.log.error("幸运轮盘抽奖异常: %r", e)
            if attempt < 2:
                await asyncio.sleep(30)
        ctx.log.warning("幸运轮盘：今日自动抽奖连续 3 次失败，停止重试")

    hour, minute = divmod(_draw_minutes(cfg), 60)
    ticker.start(ctx, "lucky", _tick, interval=86400, cron_hour=hour, cron_minute=minute, name="天空游戏幸运轮盘")
    ctx.log.info(
        "幸运轮盘免费抽奖已启动（每天 %s 后抽掉当日免费次数）",
        str(cfg.get("lucky_draw_time", _DEFAULT_DRAW_TIME) or _DEFAULT_DRAW_TIME),
    )


def stop(ctx: object) -> None:
    """停止幸运轮盘检查循环。"""
    ticker.stop(ctx, "lucky")
