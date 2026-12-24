"""养马异常通知、动作记账与结算幂等回归。"""

from __future__ import annotations

import datetime
import json

import pytest

from plugins_v2.skyGame.games import horse
from tests.test_skygame_horse import _active_match, _FakeClient, _FakeCtx, _horse_state


def _stats_today(ctx: object) -> dict:
    day = datetime.datetime.now(datetime.timezone(datetime.timedelta(hours=8))).date().isoformat()
    return json.loads(ctx.kv.get(f"horse:stats:day:{day}") or "{}")


@pytest.mark.parametrize("enabled", [True, False])
@pytest.mark.parametrize("action", ["feed", "walk", "join", "official_join"])
async def test_success_records_without_notification(action: str, enabled: bool) -> None:
    ctx = _FakeCtx()
    state = _horse_state(stamina=40, feed_today=0) if action == "feed" else _horse_state()
    result = {"ok": True, "message": "加入成功"}
    key, expected = "walks", {"walk_net": -3}
    cfg = {"horse_notify": enabled}
    if action == "feed":
        result.update(feedType="fine", feedLabel="精草", amount=300, profile={"stamina": 58})
        key, expected = "feeds", {"feed_cost": 300}
    elif action == "walk":
        result.update(expGain=20, bonusAmount=2, penaltyAmount=5)
    elif action == "join":
        state = _horse_state(match=_active_match())
        key, expected = "races", {}
    else:
        state = _horse_state(can_walk=False)
        state["horse"]["competitions"] = {"official": {"signupOpen": True, "eligibility": {"canRace": True}}}
        cfg["horse_auto_official_race"] = True
        key, expected = "official", {}
    client = _FakeClient(state, {"ok": True, "result": result})
    await horse._care_once(ctx, cfg, client)
    assert client.posts[0][1]["action"] == action
    assert ctx.notifications == [] and ctx.tables == []
    stats = _stats_today(ctx)
    assert stats[key] == 1
    assert all(stats[k] == value for k, value in expected.items())
    assert any(level == "INFO" and "成功" in msg for level, msg in ctx.log.records)


@pytest.mark.parametrize("fallback", ["喂精草失败", "遛马失败", "玩家赛加入失败", "官方赛报名失败", "复活失败"])
@pytest.mark.parametrize("enabled", [True, False])
async def test_failure_notification_switch(fallback: str, enabled: bool) -> None:
    ctx = _FakeCtx()
    await horse._notify_result(ctx, {"horse_notify": enabled}, {"result": {"ok": False}}, fallback)
    assert len(ctx.notifications) == int(enabled)
    if enabled:
        assert ctx.notifications[0][1] == "warning"
    assert _stats_today(ctx) == {}


@pytest.mark.parametrize("dead", [False, True])
async def test_no_horse_and_death_still_notify_once(dead: bool) -> None:
    ctx = _FakeCtx()
    state = _horse_state() if dead else {"horse": {}}
    if dead:
        state["horse"]["profile"]["state"]["isDead"] = True
    client = _FakeClient(state, {})
    await horse._care_once(ctx, {}, client)
    await horse._care_once(ctx, {}, client)
    assert len(ctx.notifications) == 1
    assert ("死亡" if dead else "没有马") in ctx.notifications[0][0]
    assert ctx.notifications[0][1] == ("error" if dead else "info")


async def test_success_warning_still_notifies() -> None:
    ctx = _FakeCtx()
    await horse._notify_result(ctx, {}, {"result": {"ok": True, "warning": "请留意体力"}}, "玩家赛加入失败")
    assert ctx.notifications == [("🐴 请留意体力", "warning")]


@pytest.mark.parametrize("fallback", ["喂精草失败", "遛马失败"])
async def test_success_warning_table_displays_warning(fallback: str) -> None:
    ctx = _FakeCtx()
    await horse._notify_result(
        ctx,
        {},
        {"result": {"ok": True, "warning": "请留意体力"}},
        fallback,
    )
    assert ctx.tables[0][2]["caption"] == "🐴 请留意体力"
    assert ctx.tables[0][2]["level"] == "warning"
    assert ctx.tables[0][2]["category"] == "养马"


async def test_walk_review_is_independent_of_horse_notify(monkeypatch: pytest.MonkeyPatch) -> None:
    ctx = _FakeCtx()
    reviews = []

    async def fake_review(ctx: object, cfg: dict, game: str, net: int, note: str, **kwargs: object) -> None:
        reviews.append((game, net, note, cfg["ai_review_enabled"]))

    monkeypatch.setattr(horse.ai_review, "review", fake_review)
    await horse._notify_result(
        ctx,
        {"horse_notify": False, "ai_review_enabled": False},
        {"result": {"ok": True, "bonusAmount": 20, "eventNote": "捡到银元"}},
        "遛马失败",
    )
    assert reviews == [("horse", 20, "捡到银元", False)]
    assert ctx.notifications == []


async def test_settlements_account_self_only_once_across_days(monkeypatch: pytest.MonkeyPatch) -> None:
    ctx = _FakeCtx()
    state = _horse_state(can_walk=False)
    state["horse"]["competitions"] = {
        "match": {
            "history": [
                {"roundId": 1, "selfDelta": 120, "ranking": [{"isSelf": True}]},
                {"roundId": 2, "selfDelta": -30, "ranking": [{"isSelf": True}]},
                {"roundId": 3, "selfDelta": None, "cancelled": True, "ranking": [{"isSelf": True}]},
                {"roundId": 4, "selfDelta": 999, "ranking": [{"isSelf": False}]},
                {"roundId": 5, "selfDelta": 999, "cancelled": True, "ranking": [{"isSelf": True}]},
                {"roundId": 6, "selfDelta": 0, "ranking": [{"isSelf": True}]},
            ]
        },
        "official": {
            "yesterday": {
                "date": "2026-12-23",
                "winners": [
                    {"isSelf": True, "rewardAmount": 500},
                    {"isSelf": False, "rewardAmount": 999},
                ],
            }
        },
    }
    client = _FakeClient(state, {})
    await horse._care_once(ctx, {}, client)
    assert _stats_today(ctx) == {"race_net": 90, "official_net": 500}
    await horse._care_once(ctx, {}, client)
    assert _stats_today(ctx) == {"race_net": 90, "official_net": 500}
    # 模拟跨日：昨天已入账的结算不能再次写入今天。
    real_datetime = datetime.datetime

    class NextDay(real_datetime):
        @classmethod
        def now(cls, tz: datetime.tzinfo | None = None) -> datetime.datetime:
            return real_datetime.now(tz) + datetime.timedelta(days=1)

    monkeypatch.setattr(horse.datetime, "datetime", NextDay)
    await horse._care_once(ctx, {}, client)
    assert _stats_today(ctx) == {}
    state["horse"]["competitions"]["match"]["history"].append(
        {"roundId": 7, "selfDelta": -20, "ranking": [{"isSelf": True}]}
    )
    state["horse"]["competitions"]["official"]["yesterday"]["date"] = "2026-12-24"
    await horse._care_once(ctx, {}, client)
    assert _stats_today(ctx) == {"race_net": -20, "official_net": 500}


@pytest.mark.parametrize("raw", [None, "not-json", "[]", '{"feeds": "bad"}'])
def test_daily_stats_missing_or_corrupt(raw: str | None) -> None:
    ctx = _FakeCtx()
    if raw is not None:
        ctx.kv.set("horse:stats:day:2026-12-24", raw)
    assert horse.daily_stats(ctx, "2026-12-24") == {}


async def test_stats_write_failure_does_not_interrupt_care(monkeypatch: pytest.MonkeyPatch) -> None:
    ctx = _FakeCtx()
    original_set = ctx.kv.set

    def fake_set(key: str, value: object) -> None:
        if key.startswith("horse:stats:"):
            raise OSError("存储不可用")
        original_set(key, value)

    monkeypatch.setattr(ctx.kv, "set", fake_set)
    client = _FakeClient(_horse_state(), {"result": {"ok": True}})
    await horse._care_once(ctx, {}, client)
    assert len(client.posts) == 1 and ctx.notifications == []
    assert any(level == "DEBUG" and "统计写入失败" in msg for level, msg in ctx.log.records)


async def test_settlement_attributed_to_settled_day() -> None:
    """history 里的陈年结算按原结算日入账，不能算进今天。"""
    ctx = _FakeCtx()
    tz = datetime.timezone(datetime.timedelta(hours=8))
    now = datetime.datetime.now(tz)
    old = now - datetime.timedelta(days=3)
    state = _horse_state(can_walk=False)
    state["horse"]["competitions"] = {
        "match": {
            "history": [
                {"roundId": 11, "selfDelta": 100, "settledAtMs": int(now.timestamp() * 1000),
                 "ranking": [{"isSelf": True}]},
                {"roundId": 12, "selfDelta": -100, "settledAtMs": int(old.timestamp() * 1000),
                 "ranking": [{"isSelf": True}]},
            ]
        }
    }
    await horse._care_once(ctx, {}, _FakeClient(state, {}))
    assert _stats_today(ctx) == {"race_net": 100}
    assert horse.daily_stats(ctx, old.date().isoformat()) == {"race_net": -100}


async def test_stats_use_beijing_day_and_missing_feed_cost(monkeypatch: pytest.MonkeyPatch) -> None:
    ctx = _FakeCtx()
    real_datetime = datetime.datetime

    class BeijingBoundary(real_datetime):
        @classmethod
        def now(cls, tz: datetime.tzinfo | None = None) -> datetime.datetime:
            utc = real_datetime(2026, 12, 24, 16, 5, tzinfo=datetime.timezone.utc)
            return utc.astimezone(tz) if tz else utc.replace(tzinfo=None)

    monkeypatch.setattr(horse.datetime, "datetime", BeijingBoundary)
    await horse._notify_result(ctx, {}, {"result": {"ok": True, "feedType": "fine"}}, "喂精草失败")
    assert horse.daily_stats(ctx, "2026-12-25") == {"feeds": 1, "feed_cost": 0}
    assert horse.daily_stats(ctx, "2026-12-24") == {}


async def test_settlement_write_failure_does_not_interrupt_care(monkeypatch: pytest.MonkeyPatch) -> None:
    ctx = _FakeCtx()
    state = _horse_state()
    state["horse"]["competitions"] = {
        "match": {"history": [{"roundId": 1, "selfDelta": 20, "ranking": [{"isSelf": True}]}]},
    }
    original_set = ctx.kv.set

    def fake_set(key: str, value: object) -> None:
        if key.startswith("horse:stats:"):
            raise OSError("存储不可用")
        original_set(key, value)

    monkeypatch.setattr(ctx.kv, "set", fake_set)
    client = _FakeClient(state, {"result": {"ok": True}})
    await horse._care_once(ctx, {}, client)
    assert len(client.posts) == 1 and client.posts[0][1]["action"] == "walk"
    assert any(level == "DEBUG" and "统计写入失败" in msg for level, msg in ctx.log.records)
