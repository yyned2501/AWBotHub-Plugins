# -*- coding: utf-8 -*-
"""天空游戏每日战况：轮盘抽奖后统一拼装、推送并裁剪刮奖流水。"""

from __future__ import annotations

import datetime


def format_lucky_result(result: dict) -> str:
    """把轮盘 spin 响应格式化，供汇总和 AI 评价复用。"""
    lines = [f"🎰 幸运轮盘免费抽奖 ×{result.get('freeSpinCount', 0)} 已执行"]
    for item in result.get("summary") or []:
        label = item.get("label") or "未知奖品"
        count = item.get("count", 1)
        lines.append(f"- {label} ×{count}" if "×" not in label else f"- {label}")
    silver = result.get("silverGain", 0)
    balance = result.get("balanceAfter")
    tail = f"获得银元 {silver:,}" if silver else "未获得银元"
    if balance is not None:
        tail += f"，余额 {balance:,}"
    lines.append(tail)
    return "\n".join(lines)


def build_report(ctx: object, result: dict) -> str:
    """合并本次轮盘结果及当天十点半、刮奖和养马战绩；缺失记录按零计算。"""
    from . import horse, scratch, tenhalf

    day = datetime.datetime.now(datetime.timezone(datetime.timedelta(hours=8))).date().isoformat()
    daily = tenhalf._load_json(ctx.kv, tenhalf._STATS_KEY).get("daily")
    if not isinstance(daily, dict) or daily.get("date") != day:
        daily = {}
    bucket = scratch.daily_bucket(ctx, day)
    net = int(daily.get("net", 0) or 0) + int(bucket.get("net", 0) or 0) + int(result.get("silverGain", 0) or 0)
    lines = [
        f"📊 天空游戏 · 每日战况（{day}）",
        "",
        format_lucky_result(result),
        "",
        f"🎲 十点半：{tenhalf._stats_text(daily)}",
        "",
        "🎫 刮奖",
        f"  {int(bucket.get('cards', 0) or 0)} 张 · 刮 {int(bucket.get('cells', 0) or 0)} 格",
        f"  派奖 {int(bucket.get('payout', 0) or 0)} / 成本 {int(bucket.get('cost', 0) or 0)}"
        f" → 净 {int(bucket.get('net', 0) or 0):+d} 银元",
        f"  回本 {int(bucket.get('breakeven', 0) or 0)} 张 · 亏损 {int(bucket.get('loss', 0) or 0)} 张",
    ]
    if not bucket.get("cards"):
        lines.append("  （当日无卡片结算）")
    horse_stats = horse.daily_stats(ctx, day)
    horse_net = sum(horse_stats.get(key, 0) for key in ("walk_net", "race_net", "official_net"))
    horse_net -= horse_stats.get("feed_cost", 0)
    lines.extend(["", "🐴 养马"])
    if horse_stats:
        races = horse_stats.get("races", 0)
        official = horse_stats.get("official", 0)
        lines.extend(
            [
                f"  参赛 {races + official} 场（玩家赛 {races} / 官方赛 {official}）"
                f"· 喂食 {horse_stats.get('feeds', 0)} 次 · 遛马 {horse_stats.get('walks', 0)} 次",
                f"  净 {horse_net:+d} 银元",
            ]
        )
    else:
        lines.append("  今日无养马动作")
    lines.extend(["", f"合计净 {net + horse_net:+d} 银元"])
    return "\n".join(lines)


async def send_report(ctx: object, cfg: dict, result: dict) -> None:
    """推送唯一每日汇总；通知或流水裁剪失败不影响抽奖成功入账。"""
    from . import scratch

    try:
        text = build_report(ctx, result)
        ctx.log.info("📊 每日战况 %s", text.replace("\n", " ｜ ")[:600])
        await ctx.notify(text, level="info", category="每日战况", count_activity=False)
    except Exception as exc:  # 汇总或渠道异常不能让抽奖重试
        ctx.log.warning("每日战况汇总推送失败: %r", exc)
    if bool(cfg.get("scratch_stats_enabled", True)):
        try:
            scratch.prune(ctx, int(cfg.get("scratch_stats_retention_days", 90) or 90))
        except Exception as exc:
            ctx.log.warning("刮奖流水裁剪异常: %r", exc)
