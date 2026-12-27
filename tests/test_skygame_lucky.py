# -*- coding: utf-8 -*-
# 幸运轮盘免费抽奖测试：时刻解析/每日幂等、免费次数批量抽取、错误容错。
#
# 宿主依赖全部用 fake 隔离（复用 tenhalf 测试的 _FakeClient/_FakeCtx），不触碰真实门户。

from __future__ import annotations

import asyncio
import datetime
import inspect
import json
from pathlib import Path
from unittest.mock import AsyncMock, Mock

import pytest

import plugins_v2.skyGame.games.lucky as lucky
from plugins_v2.skyGame.games import scratch, ticker
from tests.test_skygame_tenhalf import _FakeClient, _FakeCtx

# ── 时刻解析 ──


def test_draw_minutes_parsing_and_fallback() -> None:
    assert lucky._draw_minutes({}) == 23 * 60 + 50
    assert lucky._draw_minutes({"lucky_draw_time": "00:05"}) == 5
    assert lucky._draw_minutes({"lucky_draw_time": "22:30"}) == 22 * 60 + 30
    # 非法格式/越界 → 回退默认 23:50
    assert lucky._draw_minutes({"lucky_draw_time": "abc"}) == 23 * 60 + 50
    assert lucky._draw_minutes({"lucky_draw_time": "24:00"}) == 23 * 60 + 50
    assert lucky._draw_minutes({"lucky_draw_time": ""}) == 23 * 60 + 50


def test_should_draw_time_window_and_daily_idempotent() -> None:
    ctx = _FakeCtx()
    at_2349 = datetime.datetime(2026, 8, 19, 23, 49)
    at_2350 = datetime.datetime(2026, 8, 19, 23, 50)
    assert not lucky.should_draw({}, ctx.kv, now=at_2349)  # 未到点
    assert lucky.should_draw({}, ctx.kv, now=at_2350)  # 到点且今日未抽
    # 今天已抽过 → 不再抽
    ctx.kv.set(lucky._KV_LAST_DRAW_DATE, "2026-08-19")
    assert not lucky.should_draw({}, ctx.kv, now=at_2350)
    # 隔天 → 恢复可抽
    assert lucky.should_draw({}, ctx.kv, now=datetime.datetime(2026, 8, 20, 23, 50))
    # 禁用 → 不抽
    assert not lucky.should_draw({"lucky_enabled": False}, ctx.kv, now=at_2350)
    # 自定义时刻
    assert lucky.should_draw({"lucky_draw_time": "12:00"}, _FakeCtx().kv, now=at_2349)


# ── 抽奖执行 ──


def _spin_ok(count: int) -> dict[str, object]:
    return {
        "ok": True,
        "result": {
            "ok": True,
            "spinCount": count,
            "freeSpinCount": count,
            "costAmount": 0,
            "silverGain": 810,
            "balanceAfter": 117730,
            "summary": [{"label": "🤙 TG铁牌勋章 ×1（折算810银元）", "count": 1}],
        },
    }


@pytest.mark.asyncio
async def test_draw_free_spins_draws_all_in_one_batch(tmp_path: Path) -> None:
    ctx = _FakeCtx()
    ctx.data_dir = str(tmp_path)
    client = _FakeClient({"ok": True, "lucky": {"freeSpins": 3}}, _spin_ok(3))

    assert await lucky.draw_free_spins(ctx, {}, client)

    assert len(client.posts) == 1
    path, body = client.posts[0]
    assert path == lucky._SPIN_PATH and body["count"] == 3  # 一次批量抽完
    assert "requestKey" in body
    assert ctx.notifications and "免费抽奖 ×3" in ctx.notifications[0][0]
    assert "TG铁牌勋章" in ctx.notifications[0][0] and "117,730" in ctx.notifications[0][0]


@pytest.mark.asyncio
async def test_draw_free_spins_no_free_returns_true_without_post(tmp_path: Path) -> None:
    ctx = _FakeCtx()
    ctx.data_dir = str(tmp_path)
    client = _FakeClient({"ok": True, "lucky": {"freeSpins": 0}}, {})

    assert await lucky.draw_free_spins(ctx, {}, client)

    assert client.posts == []  # 无免费次数不请求 spin，但记日期避免当天反复查询
    assert ctx.notifications == []


@pytest.mark.asyncio
async def test_draw_free_spins_state_error_returns_false(tmp_path: Path) -> None:
    ctx = _FakeCtx()
    ctx.data_dir = str(tmp_path)
    client = _FakeClient({"_error": "门户 Cookie 已过期"}, {})

    assert not await lucky.draw_free_spins(ctx, {}, client)
    assert client.posts == []


@pytest.mark.asyncio
async def test_draw_free_spins_spin_failure_returns_false_no_notify(tmp_path: Path) -> None:
    ctx = _FakeCtx()
    ctx.data_dir = str(tmp_path)
    fail = {"ok": True, "result": {"ok": False, "message": "服务繁忙"}}
    client = _FakeClient({"ok": True, "lucky": {"freeSpins": 2}}, fail)

    assert not await lucky.draw_free_spins(ctx, {}, client)
    assert ctx.notifications == []  # 失败不推送，也不记日期（下分钟重试）


@pytest.mark.asyncio
async def test_draw_free_spins_notify_failure_swallowed(tmp_path: Path) -> None:
    ctx = _FakeCtx()
    ctx.data_dir = str(tmp_path)

    async def _boom(*args: object, **kwargs: object) -> None:
        raise RuntimeError("渠道不可用")

    ctx.notify = _boom
    client = _FakeClient({"ok": True, "lucky": {"freeSpins": 1}}, _spin_ok(1))

    assert await lucky.draw_free_spins(ctx, {}, client)  # 通知失败不影响抽奖结果


async def test_draw_sends_one_daily_report_with_all_games(tmp_path: Path) -> None:
    ctx = _FakeCtx()
    ctx.data_dir = str(tmp_path)
    day = scratch._day_key()
    ctx.kv.set(
        "tenhalf:stats",
        json.dumps(
            {
                "total": {"net": 99999},
                "daily": {"date": day, "rounds": 3, "wins": 2, "losses": 1, "net": -100},
            }
        ),
    )
    scratch.record_card(ctx, {}, {"card_id": 1, "cells": 2, "cost": 200, "payout": 250, "net": 40})
    scratch.record_card(ctx, {}, {"card_id": 2, "cells": 1, "cost": 100, "payout": 0, "net": -100})
    ctx.kv.set(
        f"horse:stats:day:{day}",
        json.dumps(
            {
                "races": 1,
                "official": 1,
                "feeds": 5,
                "walks": 3,
                "feed_cost": 300,
                "walk_net": 20,
                "race_net": -50,
                "official_net": 100,
            }
        ),
    )
    response = _spin_ok(3)
    response["result"]["summary"].append({"label": "小奖品", "count": 2})
    client = _FakeClient({"lucky": {"freeSpins": 3}}, response)

    assert await lucky.draw_free_spins(ctx, {}, client)

    assert len(ctx.notifications) == 1
    text = ctx.notifications[0][0]
    assert f"📊 天空游戏 · 每日战况（{day}）" in text
    assert "免费抽奖 ×3" in text and "TG铁牌勋章" in text
    assert "- 小奖品 ×2" in text and "获得银元 810，余额 117,730" in text
    assert "十点半" in text and "3局 2胜/1负 -100" in text
    assert "刮奖" in text and "2 张" in text
    assert "派奖 250 / 成本 300 → 净 -60" in text
    assert "回本 1 张 · 亏损 1 张" in text
    assert "🐴 养马" in text
    assert "参赛 2 场（玩家赛 1 / 官方赛 1）· 喂食 5 次 · 遛马 3 次" in text
    assert "净 -230 银元" in text
    assert text.endswith("合计净 +420 银元")


@pytest.mark.parametrize("daily", [None, {"date": "2000-01-01", "net": 99999}])
async def test_daily_report_treats_missing_or_old_day_as_zero(tmp_path: Path, daily: object) -> None:
    ctx = _FakeCtx()
    ctx.data_dir = str(tmp_path)
    if daily is not None:
        ctx.kv.set("tenhalf:stats", json.dumps({"daily": daily}))
    client = _FakeClient({"lucky": {"freeSpins": 1}}, _spin_ok(1))
    assert await lucky.draw_free_spins(ctx, {}, client)
    assert len(ctx.notifications) == 1
    text = ctx.notifications[0][0]
    assert "0局 0胜/0负 +0" in text
    assert "当日无卡片结算" in text
    assert "🐴 养马" in text and "今日无养马动作" in text
    assert text.endswith("合计净 +810 银元")


async def test_notify_failure_still_records_draw_date_and_runs_ai_review(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    ctx = _FakeCtx()
    ctx.data_dir = str(tmp_path)
    ctx.config = {"lucky_draw_time": "00:00", "auth_auto_renew": False}
    client = _FakeClient({"lucky": {"freeSpins": 1}}, _spin_ok(1))
    reviews = []

    class FakeLuckyClient:
        def __init__(self, **kwargs: object) -> None:
            pass

        async def __aenter__(self) -> FakeLuckyClient:
            return self

        async def __aexit__(self, *args: object) -> None:
            pass

        def configure(self, *args: object, **kwargs: object) -> None:
            pass

        async def get(self, path: str) -> dict:
            return await client.get(path)

        async def post(self, path: str, body: dict) -> dict:
            return await client.post(path, body)

    async def fake_notify(*args: object, **kwargs: object) -> None:
        raise RuntimeError("渠道不可用")

    async def fake_review(ctx: object, cfg: dict, game: str, net: int, text: str, **kwargs: object) -> None:
        reviews.append((game, net, text))

    ctx.notify = fake_notify
    monkeypatch.setattr(lucky, "HdskyClient", FakeLuckyClient)
    monkeypatch.setattr(lucky.ai_review, "review", fake_review)
    await lucky._lucky_tick(ctx)
    assert ctx.kv.get(lucky._KV_LAST_DRAW_DATE) == datetime.date.today().isoformat()
    assert len(reviews) == 1 and reviews[0][:2] == ("lucky", 810)
    assert "免费抽奖 ×1" in reviews[0][2] and "十点半" not in reviews[0][2]
    assert any("汇总推送失败" in msg for _, msg in ctx.log.records)


@pytest.mark.parametrize("stats_enabled", [True, False])
async def test_daily_report_prunes_only_when_stats_enabled(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, stats_enabled: bool
) -> None:
    ctx = _FakeCtx()
    ctx.data_dir = str(tmp_path)
    days = []
    monkeypatch.setattr(scratch, "prune", lambda ctx, retention: days.append(retention))
    client = _FakeClient({"lucky": {"freeSpins": 1}}, _spin_ok(1))
    assert await lucky.draw_free_spins(
        ctx,
        {
            "scratch_stats_enabled": stats_enabled,
            "scratch_stats_retention_days": 7,
        },
        client,
    )
    assert days == ([7] if stats_enabled else [])
    assert len(ctx.notifications) == 1


async def test_daily_report_prune_failure_does_not_fail_draw(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    ctx = _FakeCtx()
    ctx.data_dir = str(tmp_path)

    def fake_prune(ctx: object, days: int) -> None:
        raise OSError("磁盘不可用")

    monkeypatch.setattr(scratch, "prune", fake_prune)
    client = _FakeClient({"lucky": {"freeSpins": 1}}, _spin_ok(1))
    assert await lucky.draw_free_spins(ctx, {}, client)
    assert len(ctx.notifications) == 1
    assert any("流水裁剪异常" in msg for _, msg in ctx.log.records)


# ── 调度接线 ──


@pytest.mark.parametrize(
    "draw_time,hour,minute", [("23:50", 23, 50), ("07:12", 7, 12), ("00:00", 0, 0), ("bad", 23, 50)]
)
def test_start_registers_zero_arg_tick(draw_time: str, hour: int, minute: int) -> None:
    ctx = _FakeCtx()
    ctx.config = {"lucky_draw_time": draw_time}
    ctx.schedule_cron = Mock()
    lucky.start(ctx)

    ctx.schedule_cron.assert_called_once_with(
        "天空游戏幸运轮盘", ticker._fns["lucky"], hour=hour, minute=minute, second=0
    )
    assert ctx.schedules == []
    assert ctx.tasks == []
    assert ticker._specs["lucky"]["cron_hour"] == hour
    assert ticker._specs["lucky"]["cron_minute"] == minute
    assert inspect.signature(ticker._fns["lucky"]).parameters == {}  # 零参调用


def test_start_skips_schedule_when_disabled() -> None:
    ctx = _FakeCtx()
    ctx.config = {"lucky_enabled": False}
    ticker.stop(ctx, "lucky")

    lucky.start(ctx)

    assert ctx.schedules == []
    assert ctx.tasks == []
    assert "lucky" not in ticker._specs


@pytest.mark.parametrize("outcomes,attempts", [([False, False, False], 3), ([False, True], 2), ([True], 1)])
async def test_daily_draw_retries_are_bounded(
    monkeypatch: pytest.MonkeyPatch, outcomes: list[bool], attempts: int
) -> None:
    ctx = _FakeCtx()
    ctx.config = {}
    ctx.schedule_cron = Mock()
    callback = AsyncMock(side_effect=outcomes)
    sleep = AsyncMock()
    monkeypatch.setattr(lucky, "_lucky_tick", callback)
    monkeypatch.setattr(lucky.asyncio, "sleep", sleep)
    lucky.start(ctx)
    await ticker._fns["lucky"]()
    assert callback.await_count == attempts
    assert sleep.await_args_list == [((30,),)] * (attempts - 1)
    warnings = [msg for level, msg in ctx.log.records if level == "WARNING"]
    assert len(warnings) == (1 if not outcomes[-1] else 0)
    assert ctx.notifications == []


async def test_daily_draw_retries_exceptions(monkeypatch: pytest.MonkeyPatch) -> None:
    ctx = _FakeCtx()
    ctx.config = {}
    ctx.schedule_cron = Mock()
    callback = AsyncMock(side_effect=[OSError("网络异常"), True])
    sleep = AsyncMock()
    monkeypatch.setattr(lucky, "_lucky_tick", callback)
    monkeypatch.setattr(lucky.asyncio, "sleep", sleep)
    lucky.start(ctx)
    await ticker._fns["lucky"]()
    assert callback.await_count == 2
    sleep.assert_awaited_once_with(30)


async def test_daily_draw_cancellation_does_not_retry(monkeypatch: pytest.MonkeyPatch) -> None:
    ctx = _FakeCtx()
    ctx.config = {}
    ctx.schedule_cron = Mock()
    callback = AsyncMock(side_effect=asyncio.CancelledError)
    sleep = AsyncMock()
    monkeypatch.setattr(lucky, "_lucky_tick", callback)
    monkeypatch.setattr(lucky.asyncio, "sleep", sleep)
    lucky.start(ctx)
    with pytest.raises(asyncio.CancelledError):
        await ticker._fns["lucky"]()
    callback.assert_awaited_once_with(ctx)
    sleep.assert_not_awaited()
    assert ctx.notifications == []
