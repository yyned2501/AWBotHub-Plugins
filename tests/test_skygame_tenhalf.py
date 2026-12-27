# -*- coding: utf-8 -*-
# skyGame · 十点半报名/决策/结算入账单元测试
#
# POST 契约来自门户前端源码尚未实测，测试固化防御性解析与决策语义，
# 上线后对照门户调试记录（hdsky_debug）校准。

from __future__ import annotations

import asyncio
import inspect
import json
import time
from unittest.mock import AsyncMock, MagicMock, Mock

import pytest

from plugins_v2.skyGame.games import tenhalf, ticker
from plugins_v2.skyGame.games.tenhalf import (
    _bust_prob,
    _catch_up_settlement,
    _dealer_dist,
    _dealer_effective,
    _dealer_keep,
    _dealer_matches,
    _dealer_profile_text,
    _dealer_whitelist,
    _decide,
    _decide_ev,
    _decide_text,
    _ev_play,
    _global_dealer_entry,
    _join_amount,
    _observe_dealer,
    _once,
    _points_dist_text,
    _pop_dealer_obs,
    _pop_decision_log,
    _profile_text_for,
    _record_dealer,
    _record_decision,
    _stand_ev,
    _threshold_for,
    start,
)


def _game(
    active: bool = True,
    phase: str = "signup",
    actions: list[str] | None = None,
    players: list[dict[str, object]] | None = None,
    amount_cap: int = 500,
    round_id: int = 501,
    last_result: dict[str, object] | None = None,
    self_total: float | None = None,
    self_cards: list[str] | None = None,
    dealer: dict[str, object] | None = None,
) -> dict[str, object]:
    """构造 GET /api/portal/tenhalf 响应。"""
    game: dict[str, object] = {
        "active": active,
        "canStart": True,
        "limits": {"minAmount": 100, "maxAmount": 10000, "maxPlayers": 10},
        "roundId": round_id,
        "phase": phase,
        "amount": amount_cap,
        "actions": actions or [],
        "players": players or [],
    }
    if self_total is not None:
        game["self"] = {"cards": self_cards or [], "total": self_total, "status": ""}
    if last_result is not None:
        game["lastResult"] = last_result
    if dealer is not None:
        game["dealer"] = dealer
    return {"game": game}


def _last_result(rid: int = 777, delta: int = 198, dealer_label: str = "8.5点") -> dict[str, object]:
    return {
        "roundId": rid,
        "amount": 500,
        "dealer": "麦克格雷涛",
        "settlement": {
            "dealerDisplayName": "麦克格雷涛",
            "dealerHandLabel": dealer_label,
            "dealerDelta": -198,
            "rakeTotal": 2,
            "self": {"displayName": "Yy", "handLabel": "10点", "resultText": "胜", "delta": delta} if delta else {},
            "results": [],
        },
    }


class _FakeKV:
    def __init__(self) -> None:
        self._d: dict[str, object] = {}

    def get(self, key: str, default: object = None) -> object:
        return self._d.get(key, default)

    def set(self, key: str, value: object) -> None:
        self._d[key] = value

    def delete(self, key: str) -> None:
        self._d.pop(key, None)


class _FakeLog:
    def __init__(self) -> None:
        self.records: list[tuple[str, str]] = []

    def _fmt(self, msg: str, args: tuple[object, ...]) -> str:
        return msg % args if args else msg

    def debug(self, msg: str, *args: object) -> None:
        self.records.append(("DEBUG", self._fmt(msg, args)))

    def info(self, msg: str, *args: object) -> None:
        self.records.append(("INFO", self._fmt(msg, args)))

    def warning(self, msg: str, *args: object) -> None:
        self.records.append(("WARNING", self._fmt(msg, args)))

    def error(self, msg: str, *args: object) -> None:
        self.records.append(("ERROR", self._fmt(msg, args)))


class _FakeCtx:
    def __init__(self) -> None:
        self.kv = _FakeKV()
        self.log = _FakeLog()
        self.ai = None
        self.notifications: list[tuple[object, str]] = []
        self.tables: list[tuple[list[str], list[list[object]], dict[str, object]]] = []
        self.schedules: list[tuple[object, str, dict[str, object]]] = []
        self.tasks: list[tuple[str, object]] = []
        self.config: dict[str, object] = {}

    def schedule(self, fn: object, mode: str, **kwargs: object) -> None:
        self.schedules.append((fn, mode, dict(kwargs)))

    def schedule_interval(self, name: str, fn: object, **kwargs: object) -> None:
        self.schedules.append((fn, "interval", dict(kwargs)))

    def create_task(self, coro: object, name: str = "") -> object:
        """ticker 的后台循环走 ctx.create_task（不注册 ctx.schedule，不计平台活跃度）。"""
        self.tasks.append((name, coro))
        close = getattr(coro, "close", None)
        if callable(close):
            close()  # 不真跑无限循环，避免 coroutine never awaited 警告
        return _FakeTask()

    async def notify(self, message: object, *args: object, **kwargs: object) -> None:
        self.notifications.append((message, str(kwargs.get("level", "info"))))

    async def notify_table(
        self,
        headers: list[str],
        rows: list[list[object]],
        *args: object,
        **kwargs: object,
    ) -> None:
        self.tables.append((list(headers), [list(row) for row in rows], dict(kwargs)))
        table = ("table", list(headers), [list(row) for row in rows])
        self.notifications.append((table, str(kwargs.get("level", "info"))))


class _FakeTask:
    """ctx.create_task 返回的任务桩：已结束，cancel 无副作用。"""

    def done(self) -> bool:
        return True

    def cancel(self) -> None:
        pass


class _FakeAI:
    """平台 ctx.ai 桩：记录 prompt/system，返回固定回复；可配置抛异常。"""

    def __init__(self, reply: str = "还好我稳住了！", fail: Exception | None = None) -> None:
        self.reply = reply
        self.fail = fail
        self.calls: list[tuple[str, str | None, float | None]] = []

    async def chat(self, prompt: str, system: str | None = None, temperature: float = 0.9) -> str:
        self.calls.append((prompt, system, temperature))
        if self.fail is not None:
            raise self.fail
        return self.reply


class _FakeClient:
    def __init__(self, state: dict[str, object], action: dict[str, object] | list[dict[str, object]]) -> None:
        self._state = state
        # 传 list 时按请求顺序依次返回，否则所有 post 返回同一响应
        self._actions = list(action) if isinstance(action, list) else [action]
        self.posts: list[tuple[str, dict[str, object]]] = []

    async def get(self, path: str) -> dict[str, object]:
        return self._state

    async def post(self, path: str, body: dict[str, object]) -> dict[str, object]:
        self.posts.append((path, body))
        if len(self._actions) > 1:
            return self._actions.pop(0)
        return self._actions[0]

    def reset_csrf(self) -> None:
        pass


_OK = {"ok": True, "result": {"ok": True}}
_FAIL = {"ok": True, "result": {"ok": False, "message": "银元不足"}}


# ── 调度接线：回调必须零参可调 ──


def test_start_registers_zero_arg_tick() -> None:
    """2.0.5.3 恢复平台调度，回调零参。"""
    ctx = _FakeCtx()
    ctx.config = {"tenhalf_enabled": True, "tenhalf_poll_interval": 5}
    start(ctx)
    assert len(ctx.schedules) == 1
    assert ctx.schedules[0][1:] == ("interval", {"seconds": 5})
    assert ctx.tasks == []
    assert ticker._specs["tenhalf"]["interval"] == 5
    fn = ticker._fns["tenhalf"]
    assert len(inspect.signature(fn).parameters) == 0
    ctx.config["tenhalf_enabled"] = False
    asyncio.run(fn())  # 配置关闭后零参调用直接返回，不抛异常


def test_tenhalf_disabled_does_not_register() -> None:
    ctx = _FakeCtx()
    ticker.stop(ctx, "tenhalf")
    start(ctx)
    assert "tenhalf" not in ticker._specs
    assert ctx.schedules == []


async def test_tenhalf_failures_back_off_and_notify_once(monkeypatch: pytest.MonkeyPatch) -> None:
    ctx = _FakeCtx()
    ctx.config = {"tenhalf_enabled": True, "auth_auto_renew": False}
    ctx.notify = AsyncMock()
    clock = [100.0]
    monkeypatch.setattr(tenhalf, "monotonic", lambda: clock[0], raising=False)
    client = MagicMock()
    client.__aenter__ = AsyncMock(return_value=client)
    client.__aexit__ = AsyncMock(return_value=False)
    factory = Mock(return_value=client)
    once = AsyncMock(side_effect=[OSError("断网"), OSError("仍断网"), None, OSError("再次断网")])
    monkeypatch.setattr(tenhalf, "HdskyClient", factory)
    monkeypatch.setattr(tenhalf, "_once", once)
    start(ctx)
    fn = ticker._fns["tenhalf"]
    await fn()
    for _ in range(3):
        await fn()
    assert once.await_count == factory.call_count == 1
    assert ctx.notify.await_count == 1
    assert ctx.notify.call_args.kwargs["count_activity"] is False
    clock[0] = 110
    await fn()
    assert once.await_count == 2
    assert ctx.notify.await_count == 1
    clock[0] = 129
    await fn()
    assert once.await_count == 2
    clock[0] = 130
    await fn()  # 成功清除失败状态
    clock[0] = 135
    await fn()
    assert once.await_count == 4
    assert ctx.notify.await_count == 2


async def test_tenhalf_backoff_is_capped(monkeypatch: pytest.MonkeyPatch) -> None:
    ctx = _FakeCtx()
    ctx.config = {"tenhalf_enabled": True, "tenhalf_notify": False}
    clock = [100.0]
    monkeypatch.setattr(tenhalf, "monotonic", lambda: clock[0])
    factory = Mock(side_effect=OSError("断网"))
    monkeypatch.setattr(tenhalf, "HdskyClient", factory)
    start(ctx)
    fn = ticker._fns["tenhalf"]
    await fn()
    for attempt, delay in enumerate([10, 20, 40, 60, 60], start=2):
        clock[0] += delay - 1
        await fn()
        assert factory.call_count == attempt - 1
        clock[0] += 1
        await fn()
        assert factory.call_count == attempt
    assert ctx.notifications == []


async def test_tenhalf_backoff_is_instance_local(monkeypatch: pytest.MonkeyPatch) -> None:
    ctx = _FakeCtx()
    ctx.config = {"tenhalf_enabled": True}
    factory = Mock(side_effect=OSError("断网"))
    monkeypatch.setattr(tenhalf, "HdskyClient", factory)
    start(ctx)
    first = ticker._fns["tenhalf"]
    await first()
    other = _FakeCtx()
    other.config = {"tenhalf_enabled": True}
    start(other)
    await ticker._fns["tenhalf"]()
    assert factory.call_count == 2


# ── 纯函数：下注额夹取 / 爆牌概率 / 决策 / 阈值微调 ──


def test_join_amount_clamps_to_limits() -> None:
    game = {"amount": 500}
    limits = {"minAmount": 100, "maxAmount": 10000}
    assert _join_amount({"tenhalf_bet_amount": 50}, game, limits) == 100  # 低于最小下注
    assert _join_amount({"tenhalf_bet_amount": 99999}, game, limits) == 500  # 高于单桌上限
    assert _join_amount({"tenhalf_bet_amount": 300}, game, limits) == 300  # 区间内原样


def test_bust_prob_rises_with_total() -> None:
    # 牌堆先验：J/Q/K=0.5×12 + A-10×4。10 点只有 0.5 安全（12/52）
    assert _bust_prob(10) == pytest.approx(40 / 52)
    assert _bust_prob(8) == pytest.approx(32 / 52)
    assert _bust_prob(5) < _bust_prob(8) < _bust_prob(10)


def test_decide_threshold_hit_stand() -> None:
    actions = ["hit", "stand"]
    action, reason = _decide(8.5, actions, False, None, 8)
    assert action == "stand" and "阈值" in reason
    action, reason = _decide(5, actions, False, None, 8)
    assert action == "hit" and "爆牌概率" in reason


def test_decide_dealer_bust_stands() -> None:
    action, reason = _decide(1, ["hit", "stand"], True, None, 8)
    assert action == "stand" and "爆牌" in reason


def test_decide_chases_dealer_only_when_window_beats_bust() -> None:
    actions = ["hit", "stand"]
    # 总 4 vs 庄 4.5：反败牌 v∈(0.5,6.5] 共 24 张 > 爆牌 v>6.5 共 16 张 → 要牌
    action, reason = _decide(4, actions, False, 4.5, 8)
    assert action == "hit" and "反败" in reason
    # 总 8 vs 庄 9：反败牌仅 2 点×4 张 < 爆牌 32 张 → 停牌止损
    action, _ = _decide(8, actions, False, 9, 8)
    assert action == "stand"
    # 已领先庄家 → 直接停牌
    action, _ = _decide(9.5, actions, False, 9, 8)
    assert action == "stand"


def test_decide_no_available_actions() -> None:
    action, _ = _decide(5, ["status"], False, None, 8)
    assert action is None


def test_threshold_for_derived_from_dealer_profile() -> None:
    # 样本足够时由画像推导，但受爆牌红线夹取（≤6.5）：均点 9.5 无爆 → 10 夹到 6.5
    dealers = {"涛": {"rounds": 9, "totals": [9.5] * 9}}
    assert _threshold_for({"tenhalf_stand_threshold": 8}, dealers, "涛") == 6.5
    # 样本不足不采信，退回配置基准（基准不受红线限制，用户显式选择优先）
    assert _threshold_for({"tenhalf_stand_threshold": 8}, {"涛": {"rounds": 3, "totals": [9.5] * 3}}, "涛") == 8
    assert _threshold_for({"tenhalf_stand_threshold": 9}, {}, "涛") == 9
    # 爆率 50% 让利 2 点：均点 8 → 8+0.5-2 = 6.5
    dealers = {"涛": {"rounds": 10, "busts": 5, "totals": [8.0] * 8}}
    assert _threshold_for({"tenhalf_stand_threshold": 8}, dealers, "涛") == 6.5
    # 爆率 80%：8+0.5-3.2=5.3→5.5（爆率高 5.5 点就停，赌庄家爆）
    dealers = {"涛": {"rounds": 10, "busts": 8, "totals": [8.0] * 6}}
    assert _threshold_for({"tenhalf_stand_threshold": 8}, dealers, "涛") == 5.5
    # 只有爆牌样本（totals 为空）不推导，退回基准
    assert _threshold_for({"tenhalf_stand_threshold": 8}, {"涛": {"rounds": 12, "busts": 12}}, "涛") == 8
    # 旧版脏数据清洗：>10.5 的样本改计爆牌（爆率 20%）：均点 8 → 8+0.5-0.8=7.7→7.5 夹到 6.5
    dealers = {"涛": {"rounds": 10, "totals": [11.5, 11.0, 8.0, 8.0, 8.0, 8.0, 8.0, 8.0, 8.0, 8.0]}}
    assert _threshold_for({"tenhalf_stand_threshold": 8}, dealers, "涛") == 6.5


def test_record_dealer_counts_over_target_as_bust() -> None:
    """实测爆牌局 handLabel 不含「爆」字（如「11点」）：>10.5 计爆牌不入点数样本。"""
    ctx = _FakeCtx()
    _record_dealer(ctx, {"dealerDisplayName": "涛", "dealerHandLabel": "11点"})
    _record_dealer(ctx, {"dealerDisplayName": "涛", "dealerHandLabel": "爆牌"})
    _record_dealer(ctx, {"dealerDisplayName": "涛", "dealerHandLabel": "8.5点"})
    dealers = json.loads(str(ctx.kv.get("tenhalf:dealers")))
    entry = dealers["涛"]
    assert entry["name"] == "涛"
    assert entry["rounds"] == 3 and entry["busts"] == 2
    assert entry["counts"] == {"8.5": 1}
    assert len(entry["recent"]) == 3  # 每局一条有序样本 [爆?, 点数, 张数]


def test_record_dealer_missing_label_counts_unseen() -> None:
    """结算囊不到牌面（无点数且非爆）：只计局数，计入未详，明细与总局数恒等。"""
    ctx = _FakeCtx()
    _record_dealer(ctx, {"dealerDisplayName": "涛", "dealerHandLabel": "8点"})
    _record_dealer(ctx, {"dealerDisplayName": "涛", "dealerHandLabel": ""})
    dealers = json.loads(str(ctx.kv.get("tenhalf:dealers")))
    entry = dealers["涛"]
    assert entry["rounds"] == 2 and entry["counts"]["8"] == 1 and entry["counts"]["unseen"] == 1
    r, b, t = _dealer_effective(entry)
    assert r == b + len(t) + int(entry["counts"]["unseen"])


def test_record_dealer_window_tracks_recent_style() -> None:
    """v1.25.0 窗口化：只保留最近 keep 局，庄家风格变化时旧样本滚出、画像跟手。

    （v1.23.20 曾把窗口改全量以免「局数 vs 明细对不上」；v1.25.0 回归窗口但让
    rounds/busts/counts 全部由同一条 recent 派生，口径单一，恒等式仍成立。）"""
    ctx = _FakeCtx()
    ctx.config = {"tenhalf_dealer_keep": 30}
    for _ in range(40):  # 早期：频繁爆
        _record_dealer(ctx, {"dealerDisplayName": "涛", "dealerHandLabel": "11点"})
    for _ in range(60):  # 近期：转稳
        _record_dealer(ctx, {"dealerDisplayName": "涛", "dealerHandLabel": "8点"})
    entry = json.loads(str(ctx.kv.get("tenhalf:dealers")))["涛"]
    assert entry["rounds"] == 30 and len(entry["recent"]) == 30  # 窗口上限，超出滚最旧
    assert entry["busts"] == 0  # 早期 40 局爆牌已滚出，画像反映近期风格
    assert entry["counts"]["8"] == 30
    r, b, t = _dealer_effective(entry)
    assert r == b + len(t) == 30  # 恒等：局数 = 爆数 + Σ点数
    assert _profile_text_for(entry, None) == "30局·均 8.0 点"  # 展示也只反映窗口


def test_record_dealer_migrates_legacy_totals_into_window() -> None:
    """v1.25.0 迁移：旧 totals/rounds 聚合数据首次写入时展开为 recent 窗口代表
    （缺口补未详，keep 足够大则无损保留旧分布），旧字段不再两口径混存。"""
    ctx = _FakeCtx()
    ctx.config = {"tenhalf_dealer_keep": 500}  # 上限内 → 旧样本全保留
    legacy = {"name": "涛", "rounds": 144, "totals": [7.0] * 12 + [8.0] * 17 + [9.0] * 14 + [10.0] * 17}
    ctx.kv.set("tenhalf:dealers", json.dumps({"涛": legacy}, ensure_ascii=False))
    _record_dealer(ctx, {"dealerDisplayName": "涛", "dealerHandLabel": "8点"})
    entry = json.loads(str(ctx.kv.get("tenhalf:dealers")))["涛"]
    assert "totals" not in entry  # 旧窗口列表被迁移取代
    assert entry["rounds"] == 145  # 迁移 144 + 当前 1，未触 cap
    assert entry["counts"]["7"] == 12 and entry["counts"]["8"] == 18 and entry["counts"]["9"] == 14
    assert entry["counts"]["10"] == 17 and entry["counts"]["unseen"] == 84
    r, b, t = _dealer_effective(entry)
    assert r == b + len(t) + int(entry["counts"]["unseen"])  # 恒等成立
    assert _profile_text_for(entry, None) == "145局·均 8.6 点"  # keep 内无损 → 展示与旧全量一致


def test_record_dealer_legacy_migration_keeps_distribution_shape() -> None:
    """旧全量分布远大于 keep → 等比抽样迁移（保住形状，不被 counts 键序拉成单一档）。"""
    ctx = _FakeCtx()
    ctx.config = {"tenhalf_dealer_keep": 20}
    legacy = {"name": "涛", "rounds": 200, "counts": {"8": 150, "unseen": 50}}
    ctx.kv.set("tenhalf:dealers", json.dumps({"涛": legacy}, ensure_ascii=False))
    _record_dealer(ctx, {"dealerDisplayName": "涛", "dealerHandLabel": "9点"})
    entry = json.loads(str(ctx.kv.get("tenhalf:dealers")))["涛"]
    assert entry["rounds"] == 20 and len(entry["recent"]) == 20
    assert entry["counts"]["9"] == 1
    assert entry["counts"]["unseen"] == 5  # 50/200 占比 × keep 20
    assert entry["counts"]["8"] == 14  # 15 条等比代表 + 当前局滚掉最旧一条
    r, b, t = _dealer_effective(entry)
    assert r == b + len(t) + entry["counts"]["unseen"]  # 恒等成立


def test_record_dealer_legacy_migration_carries_bust_rate() -> None:
    """旧格式爆牌数单存在 busts（不在 counts 里）→ 迁移必须并入窗口，否则爆率归零、EV 失真。"""
    ctx = _FakeCtx()
    ctx.config = {"tenhalf_dealer_keep": 20}
    legacy = {"name": "涛", "rounds": 200, "busts": 100, "counts": {"8": 100}}
    ctx.kv.set("tenhalf:dealers", json.dumps({"涛": legacy}, ensure_ascii=False))
    _record_dealer(ctx, {"dealerDisplayName": "涛", "dealerHandLabel": "8点"})
    entry = json.loads(str(ctx.kv.get("tenhalf:dealers")))["涛"]
    assert entry["rounds"] == 20
    assert entry["busts"] == 10  # 100/200 占比 → 窗口内保留一半爆牌样本
    assert entry["counts"]["8"] == 10
    assert entry["busts"] + sum(entry["counts"].values()) == entry["rounds"]


def test_dealer_keep_clamps_and_defaults() -> None:
    """窗口上限读 tenhalf_dealer_keep，clamp [20, 500]、非法/缺省回退默认 100。"""
    assert _dealer_keep({}) == 100
    assert _dealer_keep({"tenhalf_dealer_keep": 50}) == 50
    assert _dealer_keep({"tenhalf_dealer_keep": 5}) == 20  # 低于下限
    assert _dealer_keep({"tenhalf_dealer_keep": 9999}) == 500  # 高于上限
    assert _dealer_keep({"tenhalf_dealer_keep": "abc"}) == 100  # 非法回退


def test_global_dealer_entry_merges_counts() -> None:
    """全局画像合并（v1.23.20）：counts 全量求和，unseen 一并合并；旧 totals 动态转换。"""
    dealers = {
        "甲": {
            "rounds": 10,
            "busts": 2,
            "totals": [8.0] * 8,
            "cards": {"4": {"rounds": 3, "busts": 1, "totals": [9.0] * 2}},
        },
        "乙": {"rounds": 5, "counts": {"7.5": 2, "unseen": 1}},
    }
    merged = _global_dealer_entry(dealers, "", "丙")
    assert merged["rounds"] == 15 and merged["busts"] == 2
    assert merged["counts"] == {"8": 8, "7.5": 2, "unseen": 1}
    assert merged["cards"]["4"]["counts"] == {"9": 2}


def test_record_dealer_keys_by_stable_id() -> None:
    """传稳定 id 时画像以 id 为主键，改名后自动归并同一画像（v1.23.5）。"""
    ctx = _FakeCtx()
    _record_dealer(ctx, {"dealerDisplayName": "老名字", "dealerHandLabel": "8点"}, dealer_key="id:201")
    _record_dealer(ctx, {"dealerDisplayName": "新名字", "dealerHandLabel": "8点"}, dealer_key="id:201")
    dealers = json.loads(str(ctx.kv.get("tenhalf:dealers")))
    assert set(dealers) == {"id:201"}  # 只有一个画像，没有按名字拆成两份
    entry = dealers["id:201"]
    assert entry["rounds"] == 2
    assert entry["name"] == "新名字"  # 展示名刷成最新
    assert sum(int(c) for c in entry["counts"].values()) == 2  # 改名后的局也计入同一画像


# ── 庄家画像按手牌张数分桶 ──


def test_record_dealer_buckets_by_card_count() -> None:
    """传 cards 时同步计入按张数分桶；爆牌计入桶的 busts、不入桶点数样本。"""
    ctx = _FakeCtx()
    _record_dealer(ctx, {"dealerDisplayName": "涛", "dealerHandLabel": "8点"}, cards=3, dealer_key="id:9")
    _record_dealer(ctx, {"dealerDisplayName": "涛", "dealerHandLabel": "11点"}, cards=3, dealer_key="id:9")  # 爆牌
    _record_dealer(ctx, {"dealerDisplayName": "涛", "dealerHandLabel": "9点"}, cards=4, dealer_key="id:9")
    entry = json.loads(str(ctx.kv.get("tenhalf:dealers")))["id:9"]
    assert entry["rounds"] == 3 and entry["busts"] == 1
    assert entry["cards"]["3"] == {"rounds": 2, "busts": 1, "counts": {"8": 1}}
    assert entry["cards"]["4"] == {"rounds": 1, "busts": 0, "counts": {"9": 1}}  # 桶由自己的窗口派生


def test_record_dealer_bucket_window_not_diluted_by_total_window() -> None:
    """v1.26.0：每种张数有自己的窗口，罕见张数不被高频张数从总窗口里挤掉。"""
    ctx = _FakeCtx()
    ctx.config = {"tenhalf_dealer_keep": 20}
    for i in range(200):  # 每 20 局出一次 5 张，其余 1 张
        _record_dealer(ctx, {"dealerDisplayName": "涛", "dealerHandLabel": "8点"}, cards=5 if i % 20 == 0 else 1)
    entry = json.loads(str(ctx.kv.get("tenhalf:dealers")))["涛"]
    assert entry["rounds"] == 20  # 总窗口仍只留最近 20 局（频率权重不变）
    assert entry["cards"]["5"]["rounds"] == 10  # 10 次 5 张全部留着（旧格式只会剩下 1 条）
    assert len(entry["recent_cards"]["5"]) == 10 and len(entry["recent_cards"]["1"]) == 20


def test_record_dealer_each_bucket_capped_at_keep() -> None:
    """各张数子窗口独立裁剪到上限，互不影响。"""
    ctx = _FakeCtx()
    ctx.config = {"tenhalf_dealer_keep": 20}
    for label in ["8点"] * 60 + ["11点"] * 60:  # 3 张 60 局 + 4 张 60 局
        _record_dealer(ctx, {"dealerDisplayName": "涛", "dealerHandLabel": label}, cards=3 if label == "8点" else 4)
    entry = json.loads(str(ctx.kv.get("tenhalf:dealers")))["涛"]
    assert entry["rounds"] == 20 and entry["busts"] == 20  # 总窗口已被后期的爆牌局占满
    assert entry["cards"]["3"] == {"rounds": 20, "busts": 0, "counts": {"8": 20}}
    assert entry["cards"]["4"] == {"rounds": 20, "busts": 20, "counts": {}}


def test_record_dealer_migrates_flat_window_into_buckets() -> None:
    """v1.25.0 单层窗口（无 recent_cards）首次写入：按张数拆窗，旧样本不丢、本局不重复计。"""
    ctx = _FakeCtx()
    flat = {
        "name": "涛",
        "recent": [[0, 8.0, 3], [1, None, 3], [0, 9.0, None]],
        "rounds": 3,
        "busts": 1,
        "counts": {"8": 1, "9": 1},
    }
    ctx.kv.set("tenhalf:dealers", json.dumps({"涛": flat}, ensure_ascii=False))
    _record_dealer(ctx, {"dealerDisplayName": "涛", "dealerHandLabel": "7点"}, cards=3)
    entry = json.loads(str(ctx.kv.get("tenhalf:dealers")))["涛"]
    assert entry["recent_cards"]["3"] == [[0, 8.0, 3], [1, None, 3], [0, 7.0, 3]]  # 拆窗 + 本局一条
    assert entry["rounds"] == 4 and entry["busts"] == 1
    assert entry["cards"]["3"]["rounds"] == 3 and entry["cards"]["3"]["busts"] == 1
    assert entry["counts"] == {"8": 1, "9": 1, "7": 1}


def test_threshold_prefers_card_bucket_then_aggregate() -> None:
    # 张数桶样本足（≥3）→ 用桶：3 张桶均 4 点 → 4.5（聚合均 5 → 5.5 不用）
    dealers = {"涛": {"rounds": 9, "totals": [5.0] * 9, "cards": {"3": {"rounds": 3, "totals": [4.0] * 3}}}}
    assert _threshold_for({"tenhalf_stand_threshold": 8}, dealers, "涛", dealer_cards=3) == 4.5
    # 该张数桶样本不足 → 退回聚合（均 5 → 5.5）
    dealers = {"涛": {"rounds": 9, "totals": [5.0] * 9, "cards": {"3": {"rounds": 1, "totals": [4.0]}}}}
    assert _threshold_for({"tenhalf_stand_threshold": 8}, dealers, "涛", dealer_cards=3) == 5.5
    # 未提供张数 → 直接用聚合
    assert _threshold_for({"tenhalf_stand_threshold": 8}, dealers, "涛") == 5.5


def test_dealer_profile_text_shows_card_bucket_only() -> None:
    """结算推送庄家行（v1.23.10）：只显示当前手牌张数分桶（点数分布+爆数），不再并列聚合。"""
    dealers = {
        "涛": {
            "rounds": 30,
            "busts": 10,
            "totals": [8.9] * 28,
            "cards": {"4": {"rounds": 3, "busts": 1, "totals": [9.0] * 2}},
        }
    }
    text = _dealer_profile_text(dealers, "涛", cards=4)
    assert text == "4张 3局：9点×2/爆×1"
    # 桶无样本 → 退回聚合画像
    plain = {"涛": {"rounds": 30, "busts": 10, "totals": [8.9] * 28}}
    assert _dealer_profile_text(plain, "涛", cards=4) == "30局·均 8.9 点·爆率 33%"
    assert _dealer_profile_text(plain, "涛") == "30局·均 8.9 点·爆率 33%"
    assert _dealer_profile_text({}, "涛") == ""


def test_points_dist_text_sorted_and_compacted() -> None:
    """逐点数分布：从低到高、同点数合并、×1 省略、爆牌殿后、未详最后、全爆只显爆。"""
    assert _points_dist_text(1, [7.5, 7.0, 9.0, 7.5]) == "7点/7.5点×2/9点/爆×1"
    assert _points_dist_text(1, []) == "爆×1"
    assert _points_dist_text(0, [8.0]) == "8点"
    assert _points_dist_text(2, [8.0], unseen=84) == "8点/爆×2/未详×84"
    assert _points_dist_text(0, [], unseen=3) == "未详×3"


def test_observe_and_pop_dealer_obs() -> None:
    """按 roundId 暂存观察：张数取最大（只增不减）、id 直接写入；弹出后清空。"""
    ctx = _FakeCtx()
    _observe_dealer(ctx, 777, {"cardCount": 2, "accountId": 201})
    _observe_dealer(ctx, 777, {"cardCount": 3, "accountId": 201})
    _observe_dealer(ctx, 777, {"cardCount": 1, "accountId": 201})  # 不回退
    assert _pop_dealer_obs(ctx, 777) == (3, "id:201")
    assert _pop_dealer_obs(ctx, 777) == (None, None)  # 已弹出
    _observe_dealer(ctx, 778, {})  # 无 cardCount 无 id 不记录
    assert _pop_dealer_obs(ctx, 778) == (None, None)
    _observe_dealer(ctx, 779, {"accountId": 202})  # 仅 id（无张数）也记录
    assert _pop_dealer_obs(ctx, 779) == (None, "id:202")


# ── EV 决策（v1.21.0）：停牌 EV 对要牌 EV 递推，庄家画像分布驱动 ──

# 样本庄家：爆率 30%、非爆样本全 8 点（停牌 EV 手算可验）
_EV_DEALER = {"rounds": 10, "busts": 3, "totals": [8.0] * 7}


def test_stand_ev_counts_bust_and_lower_totals() -> None:
    # 庄家爆牌或点数低于我赢，同点庄家赢；无样本时只看爆率
    assert _stand_ev(9, 0.3, [8.0] * 7) == pytest.approx(1.0)
    assert _stand_ev(8, 0.3, [8.0] * 7) == pytest.approx(-0.4)  # 同点输
    assert _stand_ev(7, 0.3, [8.0] * 7) == pytest.approx(-0.4)  # 只能赌庄家爆
    assert _stand_ev(5, 0.5, []) == pytest.approx(0.0)


def test_ev_play_five_small_and_optimality() -> None:
    assert _ev_play(4, 5, 0.0, [9.0], {}) == pytest.approx(5.0)  # 五小直接赢 ×5
    # 最优打法 EV 永不低于停牌 EV（递推取 max）
    assert _ev_play(2, 0, 0.3, [8.0] * 7, {}) >= _stand_ev(2, 0.3, [8.0] * 7)


def test_dealer_ev_wins_ties_and_ignores_opponent_five_small() -> None:
    dist = (0.0, [8.0] * 8)
    assert _stand_ev(8, *dist, as_dealer=True) == pytest.approx(0.99)
    assert _stand_ev(8, *dist) == -1.0
    assert _ev_play(8, 5, *dist, {}, as_dealer=True) == 5.0
    decision = _decide_ev(8, 2, ["hit", "stand", "fold"], False, None, dist, True, 0.0, as_dealer=True)
    assert decision[0] == "stand" and decision[3] == pytest.approx(0.99) and decision[4] is None


def test_dealer_dist_prefers_card_bucket_then_aggregate() -> None:
    dealers = {"涛": {**_EV_DEALER, "cards": {"3": {"rounds": 3, "busts": 1, "totals": [6.0] * 2}}}}
    p_bust, samples = _dealer_dist(dealers, "涛", 3)
    assert p_bust == pytest.approx(1 / 3) and samples == [6.0, 6.0]  # 桶样本足优先
    p_bust, samples = _dealer_dist(dealers, "涛", None)
    assert p_bust == pytest.approx(3 / 10) and samples == [8.0] * 7  # 退回聚合
    assert _dealer_dist({"涛": {"rounds": 2, "totals": [8.0, 8.0]}}, "涛", None) is None  # 样本不足
    assert _dealer_dist({}, "涛", 3) is None


def test_decide_ev_prefers_higher_ev_action() -> None:
    dist = (0.3, [8.0] * 7)
    action, reason, _, _, _ = _decide_ev(5, 0, ["hit", "stand"], True, None, dist)
    assert action == "stand" and "爆牌" in reason  # 庄家已爆优先
    action, _, _, _, _ = _decide_ev(5, 5, ["hit", "stand"], False, None, dist)
    assert action == "stand"  # 已五小直接赢 ×5
    action, _, ev_hit, ev_stand, _ = _decide_ev(5, 0, ["hit", "stand"], False, None, dist)
    assert action == "hit"  # 要牌 EV -0.37 > 停牌 -0.40
    assert ev_hit > ev_stand  # EV 数值随决策返回（供轨迹展示）
    action, _, _, _, _ = _decide_ev(9.5, 2, ["hit", "stand"], False, None, dist)
    assert action == "stand"  # 9.5 点几乎稳赢，要牌只会招爆
    action, _, _, _, _ = _decide_ev(4, 4, ["hit", "stand"], False, None, dist)
    assert action == "hit"  # 4 张低点数追五小 ×5（EV +3.15）
    action, _, ev_hit, ev_stand, _ = _decide_ev(8.5, 4, ["hit", "stand"], False, None, dist)
    # 4 张 8.5 差一张成五小：1/2/JQK 共 20 张可成（≈5/13），要牌 EV 为正
    assert action == "hit" and isinstance(ev_hit, float) and isinstance(ev_stand, float)
    action, _, _, _, _ = _decide_ev(10.5, 4, ["hit", "stand"], False, None, dist)
    assert action == "stand"  # 4 张 10.5 已至目标，再拿必爆
    action, _, _, _, _ = _decide_ev(4, 2, ["hit", "stand"], False, 9.0, dist)
    assert action == "hit"  # 庄家 9 点可见：点质量分布，反败优于停牌
    assert _decide_ev(5, 0, [], False, None, dist)[0] is None


def test_decide_ev_five_small_fold_gate() -> None:
    """庄家 5 张（v1.23.13+）：停牌 EV 按「5张」桶条件分布算；认输是止损通道（v1.23.14
    用户实测）——只在首手（0 张未拿牌）且停牌 EV ≤ -1 时认输，否则拿/停择优。"""
    # 无画像样本（five_bust_p=None）：停牌保守按五小定局 -5 ≤ -1 → 首手认输 -1 止损
    action, reason, ev_hit, ev_stand, ev_fold = _decide_ev(
        0, 0, ["hit", "stand", "fold"], False, None, (0.0, []), dealer_five_small=True
    )
    assert action == "fold" and ev_fold == -1.0 and ev_stand == -5.0 and "认输" in reason
    assert ev_hit == pytest.approx(-0.6095, abs=1e-4)
    # 4 张 4.5 点：已拿牌无认输，追五小 EV +3.15 最优（成五小牌 36/52 ≈ 69%）
    action, _, ev_hit, ev_stand, ev_fold = _decide_ev(
        4.5, 4, ["hit", "stand", "fold"], False, None, (0.0, []), dealer_five_small=True
    )
    assert action == "hit" and ev_hit == pytest.approx(3.1538, abs=1e-4) and ev_fold is None
    # 画像 5张桶（10 局 7 爆，5822 实证）：停牌 EV = 0.99×70% - 5×30% = -0.807 > -1，
    # 认输不参与对比，0 张在拿/停间择优：要牌 -0.79 最优——不再因「疑似五小」无谓认输
    five_dist = (0.7, [5.0, 5.0, 5.0])
    action, reason, ev_hit, ev_stand, ev_fold = _decide_ev(
        0, 0, ["hit", "stand", "fold"], False, None, five_dist, dealer_five_small=True, five_bust_p=0.7
    )
    assert action == "hit" and ev_hit == pytest.approx(-0.7918, abs=1e-4)
    assert ev_stand == pytest.approx(-0.8070, abs=1e-4) and ev_fold == -1.0
    assert "庄家5张" in reason
    # 五小概率大（爆率 30%）+ 首手 0 张：停牌 EV = 0.3×0.99 - 0.7×5 = -3.2 ≤ -1 → 认输止损
    action, _, ev_hit, ev_stand, ev_fold = _decide_ev(
        0,
        0,
        ["hit", "stand", "fold"],
        False,
        None,
        (0.3, [5.0, 5.0, 5.0]),
        dealer_five_small=True,
        five_bust_p=0.3,
    )
    assert action == "fold" and ev_fold == -1.0 and ev_stand == pytest.approx(-3.203, abs=1e-3)
    assert "认输" in reason
    # 同场景但已拿了 2 张牌（9.5 点）：认输入口关闭，只能拿/停择优 → 停牌 -3.20 ≥ 要牌 -3.62
    action, _, ev_hit, ev_stand, ev_fold = _decide_ev(
        9.5,
        2,
        ["hit", "stand", "fold"],
        False,
        None,
        (0.3, [5.0, 5.0, 5.0]),
        dealer_five_small=True,
        five_bust_p=0.3,
    )
    assert action == "stand" and ev_fold is None and ev_stand > ev_hit
    # 门户未开放认输：无第三选项，要牌/停牌照常择优（9 点 3 张：要牌 -0.47 > 停牌 -5）
    action, _, ev_hit, ev_stand, ev_fold = _decide_ev(
        9, 3, ["hit", "stand"], False, None, (0.0, []), dealer_five_small=True
    )
    assert action == "hit" and ev_fold is None and ev_hit > ev_stand
    # 庄家已爆（total>10.5 实锤）：停牌即赢，认输选项不生效
    action, _, _, _, ev_fold = _decide_ev(5, 0, ["hit", "stand", "fold"], True, None, (0.0, []), dealer_five_small=True)
    assert action == "stand" and ev_fold is None


def test_decide_text_appends_fold_ev() -> None:
    """决策轨迹追加认输 EV 第三值（半角括号、动态符号、×100 取整）；中态（已拿牌）无认输。"""
    # 5822 场景：拿牌 -79 最优、停牌 -81 优于认输 -100（认输在首手轨迹展示但未选用）
    assert _decide_text(0, [], "hit", -0.7918, -0.807, -1.0) == "要牌 0：拿牌ev(-79)>停牌ev(-81) 认输ev(-100)"
    assert _decide_text(4.5, ["A♥", "3♣", "J♥", "Q♣"], "hit", 3.1538, -5.0, None).endswith("拿牌ev(315)>停牌ev(-500)")
    # 常规路径（无认输选项）：保持两值对比，不带认输 EV
    assert _decide_text(5, [], "hit", -0.37, -0.4) == "要牌 5：拿牌ev(-37)>停牌ev(-40)"


@pytest.mark.asyncio
async def test_settlement_pairs_observed_card_count() -> None:
    """活跃局观察庄家 3 张 → 结算配对计入分桶并清空暂存。"""
    ctx = _FakeCtx()
    active = _game(
        active=True,
        phase="player_draw",
        round_id=777,
        players=[
            {"isSelf": True, "betAmount": 100, "cardCount": 2},
            {"dealer": True, "displayName": "麦克格雷涛", "cardCount": 3},
        ],
        self_total=9,
    )
    await _once(ctx, {}, _FakeClient(active, _OK))
    settled = _game(active=False, last_result=_last_result(rid=777, delta=198, dealer_label="11点"))
    await _once(ctx, {}, _FakeClient(settled, _OK))
    entry = json.loads(str(ctx.kv.get("tenhalf:dealers")))["麦克格雷涛"]
    assert entry["cards"]["3"]["busts"] == 1  # 11点>10.5 计爆
    assert json.loads(str(ctx.kv.get("tenhalf:dealer_cards"))) == {}


# ── AI 评价（v1.23.16 起由 games/ai_review.py 通用模块承担，集成链路见 test_skygame_ai_review.py）──


@pytest.mark.asyncio
async def test_settle_ai_commentary_pushes_win_and_loss_tones() -> None:
    """结算后有决策轨迹：AI 生成心路历程入群聊；输赢口吻不同，prompt 无 EV。"""
    # 赢局：炫耀决策
    ctx = _FakeCtx()
    ai = _FakeAI(reply="还好我稳住了没贪！")
    ctx.ai = ai
    _record_decision(ctx, 777, 9.0, ["6♣", "3♣"], "stand", None, None, None)
    settled = _game(active=False, last_result=_last_result(rid=777, delta=198, dealer_label="8.5点"))
    await _once(ctx, {}, _FakeClient(settled, _OK))
    assert ai.calls and "炫耀" in ai.calls[0][0] and "麦" in ai.calls[0][0]
    assert any(str(msg) == "还好我稳住了没贪！" for msg, _ in ctx.notifications)  # 纯内容，无前缀
    # 输局：吐槽庄家运气好（推荐正常 default cfg 也走 AI）
    ctx = _FakeCtx()
    ai = _FakeAI(reply="没办法，他运气太好了")
    ctx.ai = ai
    _record_decision(ctx, 778, 1.5, [], "hit", None, None, None)
    _record_decision(ctx, 778, 5.0, [], "stand", None, None, None)
    settled = _game(active=False, last_result=_last_result(rid=778, delta=-100, dealer_label="10点"))
    await _once(ctx, {}, _FakeClient(settled, _OK))
    assert ai.calls and "运气太好" in ai.calls[0][0]
    assert any("没办法" in str(msg) for msg, _ in ctx.notifications)


@pytest.mark.asyncio
async def test_ai_commentary_skips_without_ai_or_disabled() -> None:
    """平台无 AI、开关关闭 → 不调 AI、不推心路历程，结算照常。"""
    ctx = _FakeCtx()  # ctx.ai 为 None
    _record_decision(ctx, 777, 9.0, ["6♣", "3♣"], "stand", None, None, None)
    await _once(ctx, {}, _FakeClient(_game(active=False, last_result=_last_result(rid=777, delta=198)), _OK))
    assert not any("还好我稳住了！" in str(msg) for msg, _ in ctx.notifications)
    assert ctx.tables == []  # 结算不再推送表格（v1.28.5）
    ctx = _FakeCtx()
    ai = _FakeAI()
    ctx.ai = ai
    _record_decision(ctx, 777, 9.0, ["6♣", "3♣"], "stand", None, None, None)
    await _once(
        ctx,
        {"tenhalf_ai_comment": False},
        _FakeClient(_game(active=False, last_result=_last_result(rid=777, delta=198)), _OK),
    )
    assert not ai.calls


@pytest.mark.asyncio
async def test_ai_commentary_failure_does_not_block_settlement() -> None:
    """AI 调用抛异常 → 静默跳过，结算表格照常推送。"""
    ctx = _FakeCtx()
    ctx.ai = _FakeAI(fail=RuntimeError("ai down"))
    _record_decision(ctx, 777, 9.0, ["6♣", "3♣"], "stand", None, None, None)
    await _once(ctx, {}, _FakeClient(_game(active=False, last_result=_last_result(rid=777, delta=198)), _OK))
    assert ctx.tables == []  # 结算不推表格，AI 失败也不影响主流程
    assert not any("还好我稳住了！" in str(msg) for msg, _ in ctx.notifications)
    assert any("AI 评价失败" in msg for _, msg in ctx.log.records)


# ── 报名阶段 ──


@pytest.mark.asyncio
async def test_signup_joins_with_clamped_amount() -> None:
    ctx = _FakeCtx()
    client = _FakeClient(_game(phase="signup", actions=["join"]), _OK)

    await _once(ctx, {"tenhalf_bet_amount": 99999}, client)

    assert client.posts and client.posts[0][0] == "/api/portal/tenhalf/action"
    body = client.posts[0][1]
    assert body["action"] == "join" and body["amount"] == 500  # 夹到单桌上限
    assert "requestKey" in body
    assert ctx.notifications == []  # v1.29.0：报名不推送，只在运行日志留痕
    assert any("加入十点半" in msg for _, msg in ctx.log.records)


@pytest.mark.asyncio
async def test_signup_skipped_when_already_joined_or_not_joinable() -> None:
    ctx = _FakeCtx()
    joined = _game(phase="signup", actions=[], players=[{"isSelf": True, "betAmount": 100}])
    client = _FakeClient(joined, _OK)
    await _once(ctx, {}, client)
    assert client.posts == []

    # actions 无 join（满员/已截止）
    client = _FakeClient(_game(phase="signup", actions=["status"]), _OK)
    await _once(ctx, {}, client)
    assert client.posts == []


@pytest.mark.asyncio
async def test_join_failure_not_retried_same_round() -> None:
    # 报名失败后本局不再重试，避免每轮轮询撞同一个拒绝
    ctx = _FakeCtx()
    client = _FakeClient(_game(phase="signup", actions=["join"]), [_FAIL, _OK])

    await _once(ctx, {}, client)
    await _once(ctx, {}, client)

    assert len(client.posts) == 1
    assert any(level == "warning" for _, level in ctx.notifications)


# ── 指定庄家名单（v1.24.0 引入，v1.27.0 改为「掉落配额满时才收窄」）──


def test_dealer_whitelist_parses_separators() -> None:
    """逗号/换行/中文逗号混用都能拆；空白项丢弃；留空=不限。"""
    assert _dealer_whitelist({"tenhalf_dealer_whitelist": "甲, 乙\n丙，丁 "}) == ["甲", "乙", "丙", "丁"]
    assert _dealer_whitelist({"tenhalf_dealer_whitelist": ""}) == []
    assert _dealer_whitelist({}) == []


def test_dealer_matches_by_name_and_id() -> None:
    """命中 displayName / id:xxx / 纯 accountId，大小写不敏感；不匹配返回 False。"""
    dealer = {"displayName": "麦克格雷涛", "accountId": 123}
    assert _dealer_matches(dealer, ["麦克格雷涛"])
    assert _dealer_matches(dealer, ["id:123"])
    assert _dealer_matches(dealer, ["123"])
    assert _dealer_matches({"displayName": "ABC"}, ["abc"])  # 大小写不敏感
    assert not _dealer_matches(dealer, ["别人"])
    assert not _dealer_matches(None, ["甲"])  # 无庄家信息
    assert not _dealer_matches(dealer, [])  # 空名单


def _pause_drop_guard(ctx: _FakeCtx) -> None:
    """把掉落守卫置为暂停（配额满且 /info 新鲜）。"""
    ctx.kv.set("dropguard:remaining", 0)
    ctx.kv.set("dropguard:checked_ts", time.time())


# ── 自动开庄 ──


@pytest.mark.asyncio
async def test_auto_dealer_starts_at_idle_boundary(monkeypatch: pytest.MonkeyPatch) -> None:
    ctx = _FakeCtx()
    now = 1000.0
    monkeypatch.setattr(tenhalf, "time", lambda: now, raising=False)
    cfg = {"tenhalf_enabled": True, "tenhalf_auto_dealer_enabled": True, "tenhalf_auto_dealer_amount": 800}
    idle = _game(active=False, round_id=777)
    idle["game"]["limits"] = {"minAmount": 200, "maxAmount": 500}
    client = _FakeClient(idle, {"ok": True, "roundId": 778})
    ctx.kv.set("tenhalf:idle_since", "非法时间")

    await _once(ctx, cfg, client)
    assert float(ctx.kv.get("tenhalf:idle_since")) == now
    now += 29
    await _once(ctx, cfg, client)
    assert client.posts == []
    now += 1
    await _once(ctx, cfg, client)

    [(path, body)] = client.posts
    assert path == "/api/portal/tenhalf/start"
    assert body == {"amount": 500, "requestKey": body["requestKey"]} and body["requestKey"]
    assert ctx.kv.get("tenhalf:dealer_round") == "778"
    assert ctx.kv.get("tenhalf:idle_since") is None
    assert ctx.notifications == []


@pytest.mark.asyncio
async def test_auto_dealer_does_not_reclassify_previous_player_result() -> None:
    ctx = _FakeCtx()
    ctx.kv.set("tenhalf:idle_since", str(time.time() - 30))
    cfg = {"tenhalf_enabled": True, "tenhalf_auto_dealer_enabled": True}
    state = _game(active=False, round_id=777, last_result=_last_result())
    client = _FakeClient(state, {"ok": True, "game": {"roundId": 777}})

    await _once(ctx, cfg, client)
    assert ctx.kv.get("tenhalf:dealer_round") == ""
    await _once(ctx, cfg, client)  # 门户暂未刷新，仍返回开庄前的结算。

    stats = json.loads(str(ctx.kv.get("tenhalf:stats")))
    assert stats["total"] == {"rounds": 1, "net": 198, "wins": 1, "losses": 0}


@pytest.mark.asyncio
@pytest.mark.parametrize("reply", [{"ok": True}, {"result": {"ok": True, "roundId": 777}}])
async def test_auto_dealer_ignores_unprocessed_previous_round_in_history(reply: dict[str, object]) -> None:
    ctx = _FakeCtx()
    ctx.kv.set("tenhalf:idle_since", str(time.time() - 30))
    cfg = {"tenhalf_enabled": True, "tenhalf_auto_dealer_enabled": True}
    client = _FakeClient(_game(active=False, round_id=777), reply)
    await _once(ctx, cfg, client)

    later = _game(round_id=778)
    later["game"]["history"] = [_last_result()]
    await _once(ctx, cfg, _FakeClient(later, _OK))

    assert (ctx.kv.get("tenhalf:stats"), ctx.kv.get("tenhalf:dealers")) == (None, None)
    assert len(client.posts) == 1 and ctx.kv.get("tenhalf:dealer_round") == ""


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("reply", "expected"),
    [
        ({"result": {"ok": True, "roundId": "780"}}, "780"),
        ({"ok": True, "game": {"roundId": 780}}, "780"),
        ({"ok": True, "result": [], "game": "未知", "roundId": 780}, "780"),
        ({"ok": True, "roundId": 779}, ""),
        ({"ok": True, "roundId": 778}, ""),
    ],
)
async def test_auto_dealer_accepts_only_new_response_round(reply: dict[str, object], expected: str) -> None:
    ctx = _FakeCtx()
    ctx.kv.set("tenhalf:idle_since", str(time.time() - 30))
    ctx.kv.set("tenhalf:last_round", "779")
    ctx.kv.set("tenhalf:last_dealer_round", "778")
    cfg = {"tenhalf_enabled": True, "tenhalf_auto_dealer_enabled": True}
    client = _FakeClient(_game(active=False, round_id=777), reply)

    await _once(ctx, cfg, client)

    assert len(client.posts) == 1 and ctx.kv.get("tenhalf:dealer_round") == expected


@pytest.mark.asyncio
@pytest.mark.parametrize(("settlement", "expected"), [({"results": []}, 1), ({}, 1), ({"results": "未知"}, 0)])
async def test_empty_dealer_settlement_increments_empty_retry_count(settlement: dict, expected: int) -> None:
    ctx = _FakeCtx()
    ctx.kv.set("tenhalf:dealer_round", "777")
    ctx.kv.set("tenhalf:dealer_empty", '{"count": 0}')
    settled = _game(active=False, last_result={"roundId": 777, "settlement": settlement})

    await _once(ctx, {}, _FakeClient(settled, _OK))

    assert json.loads(str(ctx.kv.get("tenhalf:dealer_empty"))) == {"count": expected}
    assert ctx.kv.get("tenhalf:dealer_round") is None
    assert ctx.kv.get("tenhalf:dealer_players_seen") is None
    assert any("空桌结束" in msg for _, msg in ctx.log.records) == bool(expected)


@pytest.mark.asyncio
async def test_missing_dealer_settlement_counts_empty_round_only_once() -> None:
    ctx = _FakeCtx()
    ctx.kv.set("tenhalf:dealer_round", "777")
    state = _game(active=False, round_id=778)
    await _once(ctx, {}, _FakeClient(state, _OK))
    await _once(ctx, {}, _FakeClient(state, _OK))

    assert json.loads(str(ctx.kv.get("tenhalf:dealer_empty"))) == {"count": 1}
    assert ctx.kv.get("tenhalf:dealer_round") is None
    assert ctx.kv.get("tenhalf:dealer_players_seen") is None


@pytest.mark.asyncio
async def test_empty_round_retry_waits_full_idle_and_respects_quota(monkeypatch: pytest.MonkeyPatch) -> None:
    ctx = _FakeCtx()
    now = time.time()
    monkeypatch.setattr(tenhalf, "time", lambda: now)
    ctx.kv.set("tenhalf:idle_since", now - 60)
    cfg = {"tenhalf_enabled": True, "tenhalf_auto_dealer_enabled": True}
    await _once(ctx, cfg, _FakeClient(_game(round_id=777, dealer={"isSelf": True}), _OK))
    assert ctx.kv.get("tenhalf:idle_since") is None

    idle = _FakeClient(_game(active=False, round_id=777), {"ok": True, "roundId": 778})
    await _once(ctx, cfg, idle)
    assert ctx.kv.get("tenhalf:idle_since") == now
    now += 29
    await _once(ctx, cfg, idle)
    assert idle.posts == []
    now += 1
    _pause_drop_guard(ctx)
    await _once(ctx, cfg, idle)
    assert idle.posts == []
    ctx.kv.set("dropguard:remaining", 1)
    await _once(ctx, cfg, idle)
    assert len(idle.posts) == 1 and ctx.kv.get("tenhalf:dealer_round") == "778"
    assert ctx.kv.get("tenhalf:dealer_players_seen") == 0


@pytest.mark.asyncio
async def test_missing_settlement_after_players_clears_retry_count() -> None:
    ctx = _FakeCtx()
    ctx.kv.set("tenhalf:dealer_round", "777")
    ctx.kv.set("tenhalf:dealer_players_seen", "2")
    ctx.kv.set("tenhalf:dealer_empty", json.dumps({"count": 2}))
    state = _game(active=False, round_id=778)

    await _once(ctx, {}, _FakeClient(state, _OK))

    assert json.loads(str(ctx.kv.get("tenhalf:dealer_empty"))) == {"count": 0}
    assert ("WARNING", "庄家局 #777 未见结算") in ctx.log.records


@pytest.mark.asyncio
async def test_dealer_counts_players_visible_on_settlement_snapshot() -> None:
    ctx = _FakeCtx()
    ctx.kv.set("tenhalf:dealer_round", "777")
    ctx.kv.set("tenhalf:dealer_empty", '{"count": 2}')
    settled = _game(
        phase="settled",
        round_id=777,
        dealer={"isSelf": True},
        players=[{"displayName": "玩家"}],
        last_result=_last_result(),
    )

    await _once(ctx, {}, _FakeClient(settled, _OK))

    assert json.loads(str(ctx.kv.get("tenhalf:dealer_empty"))) == {"count": 0}
    assert ctx.kv.get("tenhalf:dealer_round") is None


@pytest.mark.asyncio
@pytest.mark.parametrize("reported_results", [[], [{"displayName": "玩家"}]])
async def test_dealer_player_observation_clears_empty_count_on_settlement(
    reported_results: list[dict[str, str]],
) -> None:
    ctx = _FakeCtx()
    ctx.kv.set("tenhalf:dealer_empty", json.dumps({"count": 2}))
    dealer: dict[str, object] = {"isSelf": True}
    if not reported_results:
        flags: list[dict[str, object]] = [{"isSelf": True}, {"dealer": True}]
        active = _game(round_id=777, dealer=dealer, players=[*flags, {"displayName": "甲"}, {"folded": True}])
        await _once(ctx, {}, _FakeClient(active, _OK))
        await _once(ctx, {}, _FakeClient(_game(round_id=777, dealer=dealer, players=flags), _OK))
        assert ctx.kv.get("tenhalf:dealer_players_seen") == 2
    else:
        await _once(ctx, {}, _FakeClient(_game(round_id=777, dealer=dealer), _OK))
        assert ctx.kv.get("tenhalf:dealer_players_seen") == 0
    settled = _game(active=False, last_result=_last_result(rid=777))
    settled["game"]["lastResult"]["settlement"]["results"] = reported_results

    await _once(ctx, {}, _FakeClient(settled, _OK))

    assert json.loads(str(ctx.kv.get("tenhalf:dealer_empty"))) == {"count": 0}
    assert ctx.kv.get("tenhalf:stats") is not None


@pytest.mark.asyncio
async def test_auto_dealer_pauses_when_empty_round_retry_limit_reached() -> None:
    ctx = _FakeCtx()
    ctx.kv.set("tenhalf:idle_since", str(time.time() - 60))
    ctx.kv.set("tenhalf:dealer_empty", json.dumps({"count": 2}))
    cfg = {"tenhalf_enabled": True, "tenhalf_auto_dealer_enabled": True, "tenhalf_auto_dealer_max_retries": 2}
    client = _FakeClient(_game(active=False), _OK)

    await _once(ctx, cfg, client)
    await _once(ctx, cfg, client)

    assert client.posts == []
    assert sum("连续空桌 2 次已达上限" in msg for _, msg in ctx.log.records) == 1


@pytest.mark.asyncio
async def test_zero_empty_round_retries_blocks_after_first_empty_table() -> None:
    ctx = _FakeCtx()
    ctx.kv.set("tenhalf:idle_since", str(time.time() - 60))
    cfg = {"tenhalf_enabled": True, "tenhalf_auto_dealer_enabled": True, "tenhalf_auto_dealer_max_retries": 0}
    client = _FakeClient(_game(active=False), {"ok": True, "roundId": 502})
    await _once(ctx, cfg, client)
    assert len(client.posts) == 1

    client = _FakeClient(_game(active=False, round_id=502), _OK)
    await _once(ctx, cfg, client)
    ctx.kv.set("tenhalf:idle_since", str(time.time() - 60))
    await _once(ctx, cfg, client)

    assert json.loads(str(ctx.kv.get("tenhalf:dealer_empty"))) == {"count": 1}
    assert client.posts == []


@pytest.mark.asyncio
async def test_player_settlement_now_clears_dealer_empty_retry_state() -> None:
    """新语义：玩家位结算也会打断我方连续空桌，不再保留旧计数。"""
    ctx = _FakeCtx()
    ctx.kv.set("tenhalf:joined_round", "777")
    ctx.kv.set("tenhalf:dealer_empty", json.dumps({"count": 1}))
    settled = _game(active=False, last_result=_last_result(rid=777))

    await _once(ctx, {}, _FakeClient(settled, _OK))

    assert json.loads(str(ctx.kv.get("tenhalf:dealer_empty"))) == {"count": 0}
    assert ctx.kv.get("tenhalf:dealer_players_seen") is None


@pytest.mark.asyncio
@pytest.mark.parametrize("source", ["lastResult", "history", "history_newest_first"])
async def test_other_dealer_settlement_without_self_clears_empty_streak(source: str) -> None:
    """未报名的他人庄家局同样打断连续空桌；历史补扫不额外入账或记画像。"""
    ctx = _FakeCtx()
    ctx.kv.set("tenhalf:dealer_empty", '{"count": 2}')
    ctx.kv.set("tenhalf:last_dealer_round", "776")
    state = _game(active=False, round_id=778)
    if source == "lastResult":
        state["game"]["lastResult"] = _last_result(delta=0)
    else:
        state["game"]["history"] = [_last_result(delta=0)]
        if source == "history_newest_first":
            state["game"]["history"].extend(_last_result(rid=rid, delta=0) for rid in range(776, 765, -1))

    await _once(ctx, {}, _FakeClient(state, _OK))

    assert json.loads(str(ctx.kv.get("tenhalf:dealer_empty"))) == {"count": 0}
    assert ctx.kv.get("tenhalf:stats") is None
    assert ctx.kv.get("tenhalf:joined_round") is None
    if source != "lastResult":
        assert ctx.kv.get("tenhalf:dealers") is None


@pytest.mark.asyncio
async def test_joined_history_settlement_clears_empty_streak() -> None:
    """已报名局的 history 原有补扫链路也遵守新计数语义。"""
    ctx = _FakeCtx()
    ctx.kv.set("tenhalf:dealer_empty", '{"count": 2}')
    ctx.kv.set("tenhalf:joined_round", "777")
    state = _game(active=False, round_id=778)
    state["game"]["history"] = [_last_result()]

    await _once(ctx, {}, _FakeClient(state, _OK))

    assert json.loads(str(ctx.kv.get("tenhalf:dealer_empty"))) == {"count": 0}
    assert json.loads(str(ctx.kv.get("tenhalf:stats")))["total"]["rounds"] == 1


@pytest.mark.asyncio
async def test_consecutive_own_empty_rounds_reach_limit_and_pause() -> None:
    """真实走过连续两局我方空桌后才暂停；重复快照不能清零或多计。"""
    ctx = _FakeCtx()
    cfg = {"tenhalf_enabled": True, "tenhalf_auto_dealer_enabled": True, "tenhalf_auto_dealer_max_retries": 2}
    for rid in (777, 778):
        await _once(ctx, cfg, _FakeClient(_game(round_id=rid, dealer={"isSelf": True}), _OK))
        settled = _game(active=False, round_id=rid, last_result=_last_result(rid=rid, delta=0))
        await _once(ctx, cfg, _FakeClient(settled, _OK))
        await _once(ctx, cfg, _FakeClient(settled, _OK))
    ctx.kv.set("tenhalf:idle_since", time.time() - 60)
    client = _FakeClient(settled, _OK)

    await _once(ctx, cfg, client)

    assert json.loads(str(ctx.kv.get("tenhalf:dealer_empty"))) == {"count": 2}
    assert client.posts == []
    assert any("连续空桌 2 次已达上限" in msg for _, msg in ctx.log.records)


@pytest.mark.asyncio
async def test_other_active_dealer_resets_empty_streak_and_allows_restart() -> None:
    """上限暂停后出现别人活跃局，清零并在下一段空闲等待后重新开庄。"""
    ctx = _FakeCtx()
    ctx.kv.set("tenhalf:dealer_empty", '{"count": 2}')
    ctx.kv.set("tenhalf:dealer_round", "777")
    ctx.kv.set("tenhalf:dealer_players_seen", 0)
    cfg = {"tenhalf_enabled": True, "tenhalf_auto_dealer_enabled": True, "tenhalf_auto_dealer_max_retries": 2}
    # 同一快照还带上一局我方空桌结算，必须先结算再按他人活跃局清零。
    active = _game(round_id=778, dealer={"displayName": "别人"}, last_result=_last_result(rid=777, delta=0))
    await _once(ctx, cfg, _FakeClient(active, _OK))
    assert json.loads(str(ctx.kv.get("tenhalf:dealer_empty"))) == {"count": 0}
    idle = _FakeClient(_game(active=False, round_id=778), {"ok": True, "roundId": 779})
    await _once(ctx, cfg, idle)
    assert idle.posts == []
    ctx.kv.set("tenhalf:idle_since", time.time() - 60)

    await _once(ctx, cfg, idle)

    assert [path for path, _ in idle.posts] == ["/api/portal/tenhalf/start"]
    assert ctx.kv.get("tenhalf:dealer_round") == "779"


@pytest.mark.asyncio
@pytest.mark.parametrize("source", ["history_between", "lastResult_after"])
async def test_other_settlement_interrupts_streak_in_round_order(source: str) -> None:
    """补扫顺序不等于局号顺序：他人局在前则新空桌从 1 起，在后则最终为 0。"""
    ctx = _FakeCtx()
    ctx.kv.set("tenhalf:dealer_empty", '{"count": 2}')
    ctx.kv.set("tenhalf:last_dealer_round", "775")
    ctx.kv.set("tenhalf:dealer_round", "777")
    ctx.kv.set("tenhalf:dealer_players_seen", 0)
    state = _game(active=False, round_id=778)
    if source == "history_between":
        state["game"]["history"] = [_last_result(rid=777, delta=0), _last_result(rid=776, delta=0)]
    else:
        state["game"]["lastResult"] = _last_result(rid=778, delta=0)
        state["game"]["history"] = [_last_result(rid=777, delta=0)]

    await _once(ctx, {}, _FakeClient(state, _OK))
    await _once(ctx, {}, _FakeClient(state, _OK))

    assert json.loads(str(ctx.kv.get("tenhalf:dealer_empty"))) == {"count": 1 if source == "history_between" else 0}
    assert ctx.kv.get("tenhalf:last_dealer_round") == "777"


@pytest.mark.asyncio
async def test_late_empty_settlement_cannot_revive_interrupted_streak() -> None:
    """他人活跃局先出现时，晚到的旧空桌结算不能恢复连空计数。"""
    ctx = _FakeCtx()
    ctx.kv.set("tenhalf:dealer_empty", '{"count": 2}')
    ctx.kv.set("tenhalf:dealer_round", "777")
    ctx.kv.set("tenhalf:dealer_players_seen", 0)
    active = _game(round_id=778, dealer={"displayName": "别人"})
    await _once(ctx, {}, _FakeClient(active, _OK))
    assert json.loads(str(ctx.kv.get("tenhalf:dealer_empty"))) == {"count": 0}

    settled = _game(active=False, round_id=778, last_result=_last_result(rid=777, delta=0))
    await _once(ctx, {}, _FakeClient(settled, _OK))

    assert ctx.kv.get("tenhalf:last_dealer_round") == "777"
    assert json.loads(str(ctx.kv.get("tenhalf:dealer_empty"))) == {"count": 0}


@pytest.mark.asyncio
@pytest.mark.parametrize("identity", ["isSelf", "self", "player", "tracked", "settled"])
async def test_known_own_active_round_preserves_empty_streak(identity: str) -> None:
    """当前身份或已知我方局号任一命中，都不能误当别人开庄而清零。"""
    ctx = _FakeCtx()
    ctx.kv.set("tenhalf:dealer_empty", '{"count": 2}')
    state = _game(round_id=777, dealer={"displayName": "自己"})
    if identity in ("isSelf", "self"):
        state["game"]["dealer"][identity] = True
    elif identity == "player":
        state["game"]["players"] = [{"isSelf": True, "dealer": True}]
    else:
        key = "tenhalf:dealer_round" if identity == "tracked" else "tenhalf:last_dealer_round"
        ctx.kv.set(key, "777")
    state["game"]["history"] = [_last_result(rid=777, delta=0)]

    await _once(ctx, {}, _FakeClient(state, _OK))

    assert json.loads(str(ctx.kv.get("tenhalf:dealer_empty"))) == {"count": 2}


@pytest.mark.asyncio
async def test_history_self_dealer_role_preserves_empty_streak_without_tracking() -> None:
    """门户结算明确标记我方为庄家时，缺少我方局号记录也不能当成别人局。"""
    ctx = _FakeCtx()
    ctx.kv.set("tenhalf:dealer_empty", '{"count": 2}')
    state = _game(active=False, round_id=778)
    entry = _last_result(rid=777)
    entry["settlement"]["self"] = {"role": "dealer"}
    state["game"]["history"] = [entry]

    await _once(ctx, {}, _FakeClient(state, _OK))

    assert json.loads(str(ctx.kv.get("tenhalf:dealer_empty"))) == {"count": 2}


@pytest.mark.asyncio
async def test_old_other_history_does_not_clear_newer_own_empty_streak() -> None:
    """旧他人局不属于最近连续空桌，重复出现在 history 不能每轮清零。"""
    ctx = _FakeCtx()
    ctx.kv.set("tenhalf:dealer_empty", '{"count": 2}')
    ctx.kv.set("tenhalf:last_dealer_round", "777")
    state = _game(active=False, last_result=_last_result(rid=776, delta=0))
    state["game"]["history"] = [_last_result(rid=776, delta=0), _last_result(rid=777, delta=0)]

    await _once(ctx, {}, _FakeClient(state, _OK))

    assert json.loads(str(ctx.kv.get("tenhalf:dealer_empty"))) == {"count": 2}


@pytest.mark.asyncio
async def test_own_dealer_results_with_players_clear_empty_streak() -> None:
    """回归：我方局结算有参局玩家时清零，且仍只入庄家战绩、不记自身画像。"""
    ctx = _FakeCtx()
    ctx.kv.set("tenhalf:dealer_empty", '{"count": 2}')
    ctx.kv.set("tenhalf:dealer_round", "777")
    last = _last_result()
    last["settlement"]["results"] = [{"displayName": "玩家", "delta": 198}]

    await _once(ctx, {}, _FakeClient(_game(active=False, last_result=last), _OK))

    assert json.loads(str(ctx.kv.get("tenhalf:dealer_empty"))) == {"count": 0}
    assert json.loads(str(ctx.kv.get("tenhalf:stats")))["total"]["net"] == -198
    assert ctx.kv.get("tenhalf:dealers") is None


@pytest.mark.asyncio
@pytest.mark.parametrize("gate", ["active", "canStart", "paused", "canCreate", "quota", "switch", "tenhalf"])
async def test_auto_dealer_respects_gates(gate: str) -> None:
    ctx = _FakeCtx()
    ctx.kv.set("tenhalf:idle_since", str(time.time() - 300))
    cfg = {"tenhalf_enabled": True, "tenhalf_auto_dealer_enabled": True}
    state = _game(active=gate == "active")
    state["game"]["canStart"] = gate != "canStart"
    state["game"]["gameCreation"] = {"paused": gate == "paused", "canCreate": gate != "canCreate"}
    if gate == "quota":
        _pause_drop_guard(ctx)
    elif gate == "switch":
        del cfg["tenhalf_auto_dealer_enabled"]
    elif gate == "tenhalf":
        cfg["tenhalf_enabled"] = False
    client = _FakeClient(state, _OK)

    await _once(ctx, cfg, client)

    assert client.posts == []
    if gate == "active":
        assert ctx.kv.get("tenhalf:idle_since") is None


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("ignore_quota", "can_start", "expected_paths"),
    [
        (True, True, ["/api/portal/tenhalf/start"]),
        (None, True, []),
        (False, True, []),
        (True, False, []),
    ],
)
async def test_auto_dealer_quota_bypass_requires_can_start(
    monkeypatch: pytest.MonkeyPatch, ignore_quota: bool | None, can_start: bool, expected_paths: list[str]
) -> None:
    monkeypatch.setattr(tenhalf.drop_guard, "paused", lambda _ctx: True)
    ctx = _FakeCtx()
    ctx.kv.set("tenhalf:idle_since", time.time() - 60)
    cfg = {"tenhalf_enabled": True, "tenhalf_auto_dealer_enabled": True}
    if ignore_quota is not None:
        cfg["tenhalf_auto_dealer_ignore_quota"] = ignore_quota
    state = _game(active=False)
    state["game"]["canStart"] = can_start
    state["game"]["gameCreation"] = {"paused": False, "canCreate": True}
    client = _FakeClient(state, _OK)

    await _once(ctx, cfg, client)

    assert [path for path, _body in client.posts] == expected_paths


@pytest.mark.asyncio
async def test_auto_dealer_quota_bypass_does_not_allow_player_signup(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(tenhalf.drop_guard, "paused", lambda _ctx: True)
    cfg = {"tenhalf_enabled": True, "tenhalf_auto_dealer_enabled": True, "tenhalf_auto_dealer_ignore_quota": True}
    client = _FakeClient(_game(phase="signup", actions=["join"], dealer={"displayName": "甲"}), _OK)

    await _once(_FakeCtx(), cfg, client)

    assert client.posts == []


@pytest.mark.asyncio
@pytest.mark.parametrize("notify", [True, False])
async def test_auto_dealer_backs_off_after_rejection(monkeypatch: pytest.MonkeyPatch, notify: bool) -> None:
    ctx = _FakeCtx()
    now = 1000.0
    monkeypatch.setattr(tenhalf, "time", lambda: now, raising=False)
    ctx.kv.set("tenhalf:idle_since", "970")
    cfg = {"tenhalf_enabled": True, "tenhalf_auto_dealer_enabled": True, "tenhalf_notify": notify}
    client = _FakeClient(_game(active=False), [_FAIL, {"result": {"ok": True, "roundId": 502}}])

    await _once(ctx, cfg, client)
    assert json.loads(str(ctx.kv.get("tenhalf:dealer_start_fail"))) == {"at": now, "msg": "银元不足"}
    assert ctx.kv.get("tenhalf:dealer_round") is None
    assert any(level == "WARNING" and "银元不足" in msg for level, msg in ctx.log.records)
    assert [level for _, level in ctx.notifications] == (["warning"] if notify else [])
    now += 59
    await _once(ctx, cfg, client)
    assert len(client.posts) == 1
    now += 1
    await _once(ctx, cfg, client)
    assert len(client.posts) == 2 and ctx.kv.get("tenhalf:dealer_round") == "502"


@pytest.mark.asyncio
async def test_signup_ignores_whitelist_while_quota_available() -> None:
    """v1.27.0 核心：掉落配额未满时名单不参与判断，非名单庄家照样报名。"""
    ctx = _FakeCtx()
    client = _FakeClient(
        _game(phase="signup", actions=["join"], dealer={"displayName": "乙", "accountId": 2}),
        _OK,
    )
    await _once(ctx, {"tenhalf_dealer_whitelist": "甲"}, client)
    assert client.posts and client.posts[0][1]["action"] == "join"


@pytest.mark.asyncio
async def test_full_quota_narrows_signup_to_whitelist() -> None:
    """配额满时才收窄：名单内庄家报名（掉落领不到也打），名单外庄家跳过。"""
    ctx = _FakeCtx()
    _pause_drop_guard(ctx)
    client = _FakeClient(_game(phase="signup", actions=["join"], dealer={"displayName": "甲"}), _OK)
    await _once(ctx, {"tenhalf_dealer_whitelist": "甲"}, client)
    assert client.posts and client.posts[0][1]["action"] == "join"

    ctx = _FakeCtx()
    _pause_drop_guard(ctx)
    client = _FakeClient(_game(phase="signup", actions=["join"], dealer={"displayName": "乙"}), _OK)
    await _once(ctx, {"tenhalf_dealer_whitelist": "甲"}, client)
    assert client.posts == []


@pytest.mark.asyncio
async def test_always_mode_filters_while_quota_available() -> None:
    """勾选「指定庄家始终生效」恢复旧专打语义：配额未满时名单也生效。"""
    ctx = _FakeCtx()
    client = _FakeClient(_game(phase="signup", actions=["join"], dealer={"displayName": "乙"}), _OK)
    await _once(ctx, {"tenhalf_dealer_whitelist": "甲", "tenhalf_dealer_always": True}, client)
    assert client.posts == []

    ctx = _FakeCtx()
    client = _FakeClient(_game(phase="signup", actions=["join"], dealer={"displayName": "甲"}), _OK)
    await _once(ctx, {"tenhalf_dealer_whitelist": "甲", "tenhalf_dealer_always": True}, client)
    assert client.posts and client.posts[0][1]["action"] == "join"


@pytest.mark.asyncio
async def test_always_mode_without_whitelist_still_pauses_on_full_quota() -> None:
    """勾选但名单为空：无庄家可收窄，配额满时照旧不新报名。"""
    ctx = _FakeCtx()
    _pause_drop_guard(ctx)
    client = _FakeClient(_game(phase="signup", actions=["join"], dealer={"displayName": "甲"}), _OK)
    await _once(ctx, {"tenhalf_dealer_always": True}, client)
    assert client.posts == []


@pytest.mark.asyncio
async def test_no_whitelist_respects_drop_guard_pause() -> None:
    """未配置名单时维持现状：配额满则不新报名。"""
    ctx = _FakeCtx()
    _pause_drop_guard(ctx)
    client = _FakeClient(_game(phase="signup", actions=["join"], dealer={"displayName": "甲"}), _OK)
    await _once(ctx, {}, client)
    assert client.posts == []


# ── 玩家抓牌阶段 ──


@pytest.mark.asyncio
@pytest.mark.parametrize("source", ["self_total", "dealer_total", "status", "player_flag"])
async def test_dealer_draw_uses_own_hand_and_records_once(source: str) -> None:
    ctx = _FakeCtx()
    # 必须合计两份画像（包括旧画像中同名、无 name 的记录）才能达到 8 局。
    entry = {"rounds": 4, "totals": [8.0] * 4}
    ctx.kv.set("tenhalf:dealers", json.dumps({"自己": entry, "其他": entry}))
    dealer = {"displayName": "自己", "accountId": 201, "isSelf": True, "cardCount": 2}
    state = _game(phase="dealer_draw", actions=["hit", "stand", "fold"], round_id=502, dealer=dealer)
    if source == "self_total":
        state["game"]["self"] = {"total": 8, "cards": ["7♣", "A♣"]}
        dealer["total"] = 3
    elif source == "status":
        dealer.update(isSelf=False, self=True, total="未知", status="8点")
    elif source == "player_flag":
        state["game"]["dealer"] = {"displayName": "自己"}
        state["game"]["players"] = [{**dealer, "dealer": True, "total": 8}]
    else:
        dealer["total"] = 8
    client = _FakeClient(state, _OK)
    ctx.kv.set("tenhalf:dealer_round", "501")  # 开庄前快照可能只有上一局局号。
    cfg = {"tenhalf_stand_threshold": 10}

    await _once(ctx, cfg, client)
    await _once(ctx, cfg, client)

    assert [body["action"] for _, body in client.posts] == ["stand"]
    assert ctx.kv.get("tenhalf:last_action") == "502:stand:8"
    assert ctx.kv.get("tenhalf:dealer_round") == "502"
    assert ctx.kv.get("tenhalf:dealer_cards") is None
    assert ctx.notifications == []
    [step] = _pop_decision_log(ctx, 502)
    assert step[4] == pytest.approx(0.99)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("phase", "dealer", "actions", "expected"),
    [
        ("dealer_draw", {"isSelf": True, "total": 8}, ["hit", "stand"], ["stand"]),
        ("dealer_draw", {"isSelf": True, "total": 5, "cardCount": 5}, ["hit", "stand"], ["stand"]),
        ("dealer_draw", {"isSelf": True, "total": 5, "cardCount": 5}, ["hit"], []),
        ("dealer_draw", {"isSelf": True, "status": "抓牌中"}, ["hit", "stand"], []),
        ("dealer_draw", {"total": 8}, ["hit", "stand"], []),
        ("dealer_draw", {"isSelf": True, "total": 8}, ["fold"], []),
        ("player_draw", {"isSelf": True, "total": 8}, ["hit", "stand"], []),
        ("signup", {"isSelf": True, "total": 0}, ["join"], []),
    ],
)
async def test_dealer_draw_only_uses_portal_actions(
    phase: str, dealer: dict[str, object], actions: list[str], expected: list[str]
) -> None:
    ctx = _FakeCtx()
    _pause_drop_guard(ctx)  # 配额满不新开庄，但已坐庄仍把牌打完。
    state = _game(phase=phase, dealer=dealer, actions=actions)
    client = _FakeClient(state, _OK)

    await _once(ctx, {"tenhalf_stand_threshold": 8}, client)

    assert [body["action"] for _, body in client.posts] == expected
    assert ctx.notifications == []


@pytest.mark.asyncio
@pytest.mark.parametrize("actions", [["hit", "stand", "status"], ["status"]])
async def test_busted_dealer_stands_only_when_available(actions: list[str]) -> None:
    ctx = _FakeCtx()
    state = _game(phase="dealer_draw", dealer={"isSelf": True}, actions=actions, round_id=77654)
    game = state["game"]
    assert isinstance(game, dict)
    game["self"] = {"total": "13", "status": "爆牌", "cards": ["A♦", "K♥", "Q♦", "4♠", "7♥"]}
    client = _FakeClient(state, _OK)

    await _once(ctx, {}, client)
    await _once(ctx, {}, client)

    success_log = ("INFO", "十点半 #77654 庄家爆牌（点数 13），已停牌")
    if "stand" in actions:
        assert [(path, body["action"]) for path, body in client.posts] == [("/api/portal/tenhalf/action", "stand")]
        assert ctx.log.records.count(success_log) == 1
        assert any("已爆牌，按门户要求停牌进入玩家阶段" in msg for _, msg in ctx.log.records)
    else:
        assert client.posts == []
        assert success_log not in ctx.log.records


def _draw_state(total: float, actions: list[str] | None = None) -> dict[str, object]:
    return _game(
        phase="player_draw",
        actions=actions or ["hit", "stand"],
        players=[
            {"isSelf": True, "betAmount": 100, "cardCount": 2},
            {"dealer": True, "displayName": "麦克格雷涛", "cardCount": 2},
        ],
        self_total=total,
    )


def _draw_state_top_dealer(total: float, dealer: dict[str, object]) -> dict[str, object]:
    """线上真实结构：庄家是顶层 game.dealer，players 里每人 dealer 都是 False。"""
    state = _draw_state(total)
    state["game"]["dealer"] = dealer
    state["game"]["players"] = [p for p in state["game"]["players"] if not p.get("dealer")]
    return state


@pytest.mark.asyncio
async def test_player_draw_uses_ev_with_top_level_dealer() -> None:
    """v1.23.4 回归：线上庄家在 game.dealer 顶层字段，必须能命中画像走 EV。"""
    ctx = _FakeCtx()
    ctx.kv.set("tenhalf:dealers", json.dumps({"麦克格雷涛": _EV_DEALER}))
    state = _draw_state_top_dealer(9.5, {"displayName": "麦克格雷涛", "cardCount": 2, "bust": False, "total": None})
    client = _FakeClient(state, _OK)

    await _once(ctx, {"tenhalf_stand_threshold": 20}, client)  # 阈值故意给高，验证没走阈值路径

    assert client.posts and client.posts[0][1]["action"] == "stand"
    assert any("EV" in msg for _, msg in ctx.log.records)


@pytest.mark.asyncio
async def test_player_draw_hits_below_threshold() -> None:
    ctx = _FakeCtx()
    client = _FakeClient(_draw_state(5), _OK)

    await _once(ctx, {"tenhalf_stand_threshold": 8}, client)

    assert client.posts and client.posts[0][1]["action"] == "hit"
    # 要牌/停牌过程不推送，每局只在结算时推一次（v1.17.2），动作只记日志
    assert ctx.notifications == []
    assert any("要牌" in msg for _, msg in ctx.log.records)


@pytest.mark.asyncio
async def test_player_draw_stands_above_threshold() -> None:
    ctx = _FakeCtx()
    client = _FakeClient(_draw_state(9), _OK)

    await _once(ctx, {"tenhalf_stand_threshold": 8}, client)

    assert client.posts and client.posts[0][1]["action"] == "stand"


@pytest.mark.asyncio
async def test_player_draw_uses_ev_when_profile_present() -> None:
    """画像样本足够时 EV 递推取代阈值（决策日志带 EV 理由）。"""
    ctx = _FakeCtx()
    ctx.kv.set("tenhalf:dealers", json.dumps({"麦克格雷涛": _EV_DEALER}))
    client = _FakeClient(_draw_state(9.5), _OK)

    await _once(ctx, {"tenhalf_stand_threshold": 20}, client)  # 阈值故意给高，验证没走阈值路径

    assert client.posts and client.posts[0][1]["action"] == "stand"
    assert any("EV" in msg for _, msg in ctx.log.records)


@pytest.mark.asyncio
async def test_notify_failure_does_not_break_poll() -> None:
    """通知渠道不可用（断网窗口）时吞异常只记日志，不冒泡到调度层（线上 08-18 事故）。"""

    class _BrokenCtx(_FakeCtx):
        async def notify(self, message: object, *args: object, **kwargs: object) -> None:
            raise RuntimeError("无可用通知渠道")

    ctx = _BrokenCtx()
    # 报名/结算都不推送了，用仍会推送的「报名失败告警」验证异常被吞、不打断轮询
    client = _FakeClient(_game(phase="signup", actions=["join"]), _FAIL)

    await _once(ctx, {}, client)  # 不抛异常

    assert any("通知发送失败" in msg for _, msg in ctx.log.records)
    assert any("十点半报名失败" in msg for _, msg in ctx.log.records)


@pytest.mark.asyncio
async def test_player_draw_same_decision_not_resubmitted() -> None:
    # 服务端状态未变化（同局同点数同动作）时不重复提交
    ctx = _FakeCtx()
    client = _FakeClient(_draw_state(5), _OK)

    await _once(ctx, {}, client)
    await _once(ctx, {}, client)

    assert len(client.posts) == 1


@pytest.mark.asyncio
async def test_player_draw_skipped_when_not_joined_or_out() -> None:
    ctx = _FakeCtx()
    # 未报名（players 无 isSelf）
    state = _game(phase="player_draw", actions=["hit", "stand"], self_total=5)
    client = _FakeClient(state, _OK)
    await _once(ctx, {}, client)
    assert client.posts == []

    # 已爆牌出局
    state = _game(
        phase="player_draw",
        actions=["hit", "stand"],
        players=[{"isSelf": True, "bust": True}],
        self_total=11,
    )
    client = _FakeClient(state, _OK)
    await _once(ctx, {}, client)
    assert client.posts == []


@pytest.mark.asyncio
async def test_player_draw_ev_choices_when_dealer_five_small() -> None:
    """庄家 5 张：认输是首手止损通道（v1.23.14）——无画像/五小概率大 → 首手认输，
    爆率大 → 拿/停择优赌爆；已拿牌则认输入口关闭。"""
    # 无画像样本 + 首手 0 张：停牌保守 -5 ≤ -1 → 认输 -1 止损
    ctx = _FakeCtx()
    client = _FakeClient(
        _game(
            phase="player_draw",
            actions=["fold", "hit", "stand"],
            players=[
                {"isSelf": True, "betAmount": 100, "cardCount": 0},
                {"dealer": True, "displayName": "涛", "cardCount": 5},
            ],
            self_total=0,
        ),
        _OK,
    )
    await _once(ctx, {}, client)
    assert client.posts and client.posts[0][1]["action"] == "fold"
    assert any("认输" in msg for _, msg in ctx.log.records)
    steps = _pop_decision_log(ctx, 501)
    assert steps and steps[0][2] == "fold" and steps[0][5] == -1.0  # 认输进轨迹
    # 画像 5张桶（10 局 7 爆，5822 实证）：停牌 EV -0.81 > -1，0 张拿/停择优 → 要牌赌爆
    ctx = _FakeCtx()
    ctx.kv.set(
        "tenhalf:dealers",
        json.dumps(
            {
                "涛": {
                    "name": "涛",
                    "rounds": 10,
                    "busts": 7,
                    "totals": [5.0] * 3,
                    "cards": {"5": {"rounds": 10, "busts": 7, "totals": [5.0] * 3}},
                }
            }
        ),
    )
    client = _FakeClient(
        _game(
            phase="player_draw",
            actions=["fold", "hit", "stand"],
            players=[
                {"isSelf": True, "betAmount": 100, "cardCount": 0},
                {"dealer": True, "displayName": "涛", "cardCount": 5},
            ],
            self_total=0,
        ),
        _OK,
    )
    await _once(ctx, {}, client)
    assert client.posts and client.posts[0][1]["action"] == "hit"
    steps = _pop_decision_log(ctx, 501)
    assert steps and steps[0][2] == "hit" and steps[0][5] == -1.0  # 认输未选用但进轨迹三值
    # 五小概率大（10 局 3 爆）+ 首手 0 张：停牌 EV -3.2 ≤ -1 → 认输止损
    ctx = _FakeCtx()
    ctx.kv.set(
        "tenhalf:dealers",
        json.dumps(
            {
                "涛": {
                    "name": "涛",
                    "rounds": 10,
                    "busts": 3,
                    "totals": [5.0] * 7,
                    "cards": {"5": {"rounds": 10, "busts": 3, "totals": [5.0] * 7}},
                }
            }
        ),
    )
    client = _FakeClient(
        _game(
            phase="player_draw",
            actions=["fold", "hit", "stand"],
            players=[
                {"isSelf": True, "betAmount": 100, "cardCount": 0},
                {"dealer": True, "displayName": "涛", "cardCount": 5},
            ],
            self_total=0,
        ),
        _OK,
    )
    await _once(ctx, {}, client)
    assert client.posts and client.posts[0][1]["action"] == "fold"
    assert any("认输" in msg for _, msg in ctx.log.records)
    # 已拿了 2 张（9.5 点必爆）：无认输入口，只能拿/停择优 → 停牌（-3.20 ≥ -3.62）
    ctx = _FakeCtx()
    ctx.kv.set(
        "tenhalf:dealers",
        json.dumps(
            {
                "涛": {
                    "name": "涛",
                    "rounds": 10,
                    "busts": 3,
                    "totals": [5.0] * 7,
                    "cards": {"5": {"rounds": 10, "busts": 3, "totals": [5.0] * 7}},
                }
            }
        ),
    )
    client = _FakeClient(
        _game(
            phase="player_draw",
            actions=["fold", "hit", "stand"],
            players=[
                {"isSelf": True, "betAmount": 100, "cardCount": 2},
                {"dealer": True, "displayName": "涛", "cardCount": 5},
            ],
            self_total=9.5,
        ),
        _OK,
    )
    await _once(ctx, {}, client)
    assert client.posts and client.posts[0][1]["action"] == "stand"
    # 庄家已爆（5 张 bust=True）：停牌即赢，认输选项不生效
    client = _FakeClient(
        _game(
            phase="player_draw",
            actions=["fold", "hit", "stand"],
            players=[
                {"isSelf": True, "betAmount": 100, "cardCount": 0},
                {"dealer": True, "displayName": "涛", "cardCount": 5, "bust": True},
            ],
            self_total=0,
        ),
        _OK,
    )
    await _once(ctx, {}, client)
    assert client.posts and client.posts[0][1]["action"] == "stand"
    assert any("爆牌" in msg for _, msg in ctx.log.records)


@pytest.mark.asyncio
async def test_player_draw_records_decision_trace() -> None:
    """EV 决策提交成功后记入本局决策轨迹（点数/手牌/拿牌EV/停牌EV）。"""
    ctx = _FakeCtx()
    ctx.kv.set("tenhalf:dealers", json.dumps({"麦克格雷涛": _EV_DEALER}))
    state = _draw_state_top_dealer(9.5, {"displayName": "麦克格雷涛", "cardCount": 2, "bust": False, "total": None})
    state["game"]["self"] = {"cards": ["6♣", "3♣"], "total": 9.5, "status": ""}
    client = _FakeClient(state, _OK)

    await _once(ctx, {"tenhalf_stand_threshold": 20}, client)

    steps = _pop_decision_log(ctx, 501)
    assert len(steps) == 1
    total, hand, action, ev_hit, ev_stand, ev_fold = steps[0]
    assert action == "stand" and total == 9.5 and hand == "6♣ 3♣"
    assert isinstance(ev_hit, float) and isinstance(ev_stand, float) and ev_fold is None
    text = _decide_text(total, hand.split(), action, ev_hit, ev_stand, ev_fold)
    assert text.startswith("停牌 9.5(6♣ 3♣)") and "拿牌ev(" in text and "停牌ev(" in text


@pytest.mark.asyncio
async def test_settlement_push_includes_decision_trace() -> None:
    """结算推送表格带本局决策轨迹，每条决策单独一行（动作在首、EV 对比收尾）。"""
    ctx = _FakeCtx()
    # 局 501：先走一手要牌（EV 路径），再走一手停牌（EV 路径），共两条轨迹
    ctx.kv.set("tenhalf:dealers", json.dumps({"麦克格雷涛": _EV_DEALER}))
    state = _draw_state_top_dealer(6, {"displayName": "麦克格雷涛", "cardCount": 2, "bust": False, "total": None})
    state["game"]["self"] = {"cards": ["3♣"], "total": 3, "status": ""}
    await _once(ctx, {"tenhalf_stand_threshold": 20}, _FakeClient(state, _OK))
    state["game"]["self"] = {"cards": ["6♣", "3♣"], "total": 9.5, "status": ""}
    await _once(ctx, {"tenhalf_stand_threshold": 20}, _FakeClient(state, _OK))
    settled = _game(active=False, last_result=_last_result(rid=501, delta=99))
    await _once(ctx, {}, _FakeClient(settled, _OK))

    assert ctx.tables == []  # 结算不再推送表格（v1.28.5）
    assert _pop_decision_log(ctx, 501) == []  # 决策轨迹在结算时已被取走消费


# ── 结算入账 ──


@pytest.mark.asyncio
@pytest.mark.parametrize("last_rid", [777, 778, 776])
async def test_dealer_settlement_uses_dealer_delta_without_self_profile(last_rid: int) -> None:
    ctx = _FakeCtx()
    ai = _FakeAI()
    ctx.ai = ai
    ctx.kv.set("tenhalf:dealer_round", "0777")  # 数字局号相同，文本可不同。
    _record_decision(ctx, 777, 8, ["8♣"], "stand", None, None)
    last = _last_result(delta=198)
    from_history = last_rid != 777
    if from_history:
        state = _game(round_id=779, last_result=_last_result(rid=last_rid, delta=0))
        state["game"]["history"] = [last]
    else:
        state = _game(active=False, last_result=last)
    client = _FakeClient(state, _OK)

    await _once(ctx, {}, client)
    await _once(ctx, {}, client)

    stats = json.loads(str(ctx.kv.get("tenhalf:stats")))
    assert stats["total"] == {"rounds": 1, "net": -198, "wins": 0, "losses": 1}
    dealers = json.loads(str(ctx.kv.get("tenhalf:dealers") or "{}"))
    assert sum(entry["rounds"] for entry in dealers.values()) == int(from_history)
    assert len(ai.calls) == 1 and "玩家" in ai.calls[0][0] and "停牌" in ai.calls[0][0]


@pytest.mark.asyncio
@pytest.mark.parametrize("text", ["庄家赢 +99", None])
async def test_dealer_settlement_log_uses_self_text(text: str | None) -> None:
    ctx = _FakeCtx()
    ctx.kv.set("tenhalf:dealer_round", "777")
    last = _last_result()
    settlement = last["settlement"]
    assert isinstance(settlement, dict)
    settlement["dealerDelta"] = 99
    settlement["self"] = {"role": "dealer", "delta": 99, "text": text} if text is not None else None

    await _once(ctx, {}, _FakeClient(_game(active=False, last_result=last), _OK))

    assert ("INFO", f"十点半 #777 结算 +99 银元（{text or ''}）") in ctx.log.records


@pytest.mark.asyncio
async def test_settlement_notifies_once_and_records_stats() -> None:
    ctx = _FakeCtx()
    state = _game(active=False, last_result=_last_result(delta=198))
    client = _FakeClient(state, _OK)

    await _once(ctx, {}, client)
    await _once(ctx, {}, client)  # 第二次轮询同一条 lastResult 不重复入账

    assert ctx.tables == []  # 结算不再推送表格
    stats = json.loads(str(ctx.kv.get("tenhalf:stats")))
    assert stats["total"] == {"rounds": 1, "net": 198, "wins": 1, "losses": 0}
    # 庄家画像入账：8.5 点一局（rounds/counts 由 recent 窗口派生）
    dealers = json.loads(str(ctx.kv.get("tenhalf:dealers")))
    entry = dealers["麦克格雷涛"]
    assert entry["name"] == "麦克格雷涛" and entry["rounds"] == 1 and entry["counts"] == {"8.5": 1}
    assert entry["recent"] == [[0, 8.5, None]]


@pytest.mark.asyncio
async def test_settlement_loss_records_without_push() -> None:
    """输局结算不推表格，但仍入账战绩（正常结算不算异常）。"""
    ctx = _FakeCtx()
    state = _game(active=False, last_result=_last_result(delta=-100))
    client = _FakeClient(state, _OK)

    await _once(ctx, {}, client)

    assert ctx.tables == []
    stats = json.loads(str(ctx.kv.get("tenhalf:stats")))
    assert stats["total"]["rounds"] == 1 and stats["total"]["net"] == -100


@pytest.mark.asyncio
async def test_settlement_logs_without_pushing_dealer_label() -> None:
    """结算不再推表格，但仍写运行日志（含盈亏），庄家牌面不再单独推送。"""
    ctx = _FakeCtx()
    last = _last_result(rid=888, delta=-50, dealer_label="11点")
    await _once(ctx, {}, _FakeClient(_game(active=False, last_result=last), _OK))

    assert ctx.tables == []
    assert any("#888" in msg and "结算" in msg for _, msg in ctx.log.records)
    assert json.loads(str(ctx.kv.get("tenhalf:stats")))["total"]["rounds"] == 1


@pytest.mark.asyncio
async def test_settlement_without_self_only_records_dealer() -> None:
    # 未参与的局（self 为空）：不通知不计战绩，仍记庄家画像
    ctx = _FakeCtx()
    last = _last_result(delta=0)
    last["settlement"]["dealerHandLabel"] = "爆牌"
    state = _game(active=False, last_result=last)
    client = _FakeClient(state, _OK)

    await _once(ctx, {}, client)

    assert ctx.tables == [] and ctx.kv.get("tenhalf:stats") is None
    dealers = json.loads(str(ctx.kv.get("tenhalf:dealers")))
    entry = dealers["麦克格雷涛"]
    assert entry["name"] == "麦克格雷涛" and entry["rounds"] == 1 and entry["busts"] == 1
    assert entry["counts"] == {} and entry["recent"] == [[1, None, None]]


@pytest.mark.asyncio
async def test_state_error_resets_csrf_and_skips() -> None:
    ctx = _FakeCtx()
    client = _FakeClient({"_error": "timeout"}, _OK)

    await _once(ctx, {}, client)

    assert client.posts == []
    assert any(level == "WARNING" for level, _ in ctx.log.records)


# ── 结算补扫：快速局 settled 窗口短于轮询间隔，lastResult 错过后用 history 回查（v1.19.1）──


def _history_entry(rid: int, delta: int = -100) -> dict[str, object]:
    return {
        "roundId": rid,
        "amount": 500,
        "dealer": "麦克格雷涛",
        "settledAtMs": 1,
        "settlement": {
            "dealerDisplayName": "麦克格雷涛",
            "dealerHandLabel": "9点",
            "self": {"displayName": "Yy", "handLabel": "8点", "resultText": "点数小于庄家", "delta": delta},
            "results": [],
        },
    }


@pytest.mark.asyncio
async def test_catch_up_settles_missed_round_from_history() -> None:
    """停牌后轮询直接撞上新开局（lastResult 已翻篇）：history 补扫入账并推送。"""
    ctx = _FakeCtx()
    ctx.kv.set("tenhalf:joined_round", "1903")
    new_round = _game(phase="signup", round_id=1904, actions=["join"])
    new_round["game"]["history"] = [_history_entry(1903, delta=-100)]

    await _once(ctx, {}, _FakeClient(new_round, _OK))

    assert ctx.tables == []  # 结算不再推送表格
    assert ctx.kv.get("tenhalf:last_round") == "1903"
    stats = json.loads(str(ctx.kv.get("tenhalf:stats")))
    assert stats["total"]["net"] == -100


@pytest.mark.asyncio
async def test_catch_up_once_then_no_duplicate() -> None:
    """补扫过一次后 last_round 已标记，后续轮询不重复入账。"""
    ctx = _FakeCtx()
    ctx.kv.set("tenhalf:joined_round", "1903")
    new_round = _game(phase="signup", round_id=1904, actions=["join"])
    new_round["game"]["history"] = [_history_entry(1903)]
    client = _FakeClient(new_round, _OK)

    await _once(ctx, {}, client)
    await _once(ctx, {}, client)

    assert ctx.tables == []
    stats = json.loads(str(ctx.kv.get("tenhalf:stats")))
    assert stats["total"]["rounds"] == 1  # 补扫去重：只入账一次


@pytest.mark.asyncio
async def test_catch_up_skipped_when_last_round_already_advanced() -> None:
    """v1.23.2 回归：_handle_settlement 已入账更大局号（lastResult 推进）后，
    joined 局号即使还在 history 里也不重复入账（旧相等比较每轮都会重记）。"""
    ctx = _FakeCtx()
    ctx.kv.set("tenhalf:joined_round", "1903")
    ctx.kv.set("tenhalf:last_round", "1905")
    state = _game(phase="signup", round_id=1906, actions=["join"])
    state["game"]["history"] = [_history_entry(1903)]

    await _catch_up_settlement(ctx, {}, state["game"])

    assert ctx.tables == [] and ctx.notifications == []
    assert ctx.kv.get("tenhalf:last_round") == "1905"  # 不回退成小值
    assert ctx.kv.get("tenhalf:stats") is None  # 不重复入账


@pytest.mark.asyncio
async def test_catch_up_no_repeated_fallback_after_advanced() -> None:
    """v1.23.2 回归：joined 局号已落后且不在 history —— 不每轮兜底推送。"""
    ctx = _FakeCtx()
    ctx.kv.set("tenhalf:joined_round", "1903")
    ctx.kv.set("tenhalf:last_round", "1905")

    await _catch_up_settlement(ctx, {}, _game(phase="signup", round_id=1906)["game"])

    assert ctx.notifications == []
    assert ctx.kv.get("tenhalf:last_round") == "1905"


@pytest.mark.asyncio
async def test_catch_up_fallback_when_history_empty() -> None:
    """history 也没有该条：降级推送兜底（盈亏未知），不重复触发。"""
    ctx = _FakeCtx()
    ctx.kv.set("tenhalf:joined_round", "1903")
    new_round = _game(phase="signup", round_id=1904, actions=["join"])

    await _once(ctx, {}, _FakeClient(new_round, _OK))

    assert ctx.tables == []  # 无详情不组表
    assert not any("盈亏未知" in str(m) for m, _ in ctx.notifications)  # 结算兜底不再推送
    assert ctx.kv.get("tenhalf:last_round") == "1903"
    assert ctx.kv.get("tenhalf:stats") is None  # 盈亏未知不入账战绩


@pytest.mark.asyncio
async def test_catch_up_waits_while_round_still_active() -> None:
    """报名的局还在进行中（active roundId == joined）不触发补扫。"""
    ctx = _FakeCtx()
    ctx.kv.set("tenhalf:joined_round", "1903")
    ongoing = _game(phase="player_draw", round_id=1903, actions=["hit", "stand"], self_total=5)

    await _catch_up_settlement(ctx, {}, ongoing["game"])

    assert ctx.notifications == [] and ctx.kv.get("tenhalf:last_round") is None


@pytest.mark.asyncio
async def test_join_records_round_for_catch_up() -> None:
    """报名成功时记下局号，供后续补扫定位。"""
    ctx = _FakeCtx()
    await _once(ctx, {}, _FakeClient(_game(phase="signup", actions=["join"]), _OK))
    assert ctx.kv.get("tenhalf:joined_round") == "501"


# ── 全局画像兜底（v1.23.10）：本庄样本不足用其余所有庄家的画像合计代表 ──


def test_dealer_dist_falls_back_to_global_aggregate() -> None:
    """新庄家（无画像）用全体庄家合计分布；本人样本不足查全局时排除本人。"""
    dealers = {
        "甲": {"rounds": 6, "busts": 1, "totals": [8.0] * 5},  # 聚合不足 8
        "乙": {"rounds": 7, "busts": 2, "totals": [9.0] * 5},  # 聚合不足 8
    }
    p_bust, samples = _dealer_dist(dealers, "丙", None)
    assert p_bust == pytest.approx(3 / 13) and sorted(samples) == sorted([8.0] * 5 + [9.0] * 5)
    # 查「甲」（本庄 6 局不足）→ 全局排除甲后只剩乙 7 局，仍不足 → None
    assert _dealer_dist(dealers, "甲", None) is None
    # 稳定 id 键 + 展示名都能正确排除本人
    dealers2 = {"id:9": {"name": "丙", "rounds": 6, "totals": [8.0] * 6}, "乙": {"rounds": 10, "totals": [9.0] * 8}}
    p_bust, samples = _dealer_dist(dealers2, "丙", None, dealer_key="id:9")
    assert p_bust == 0.0 and samples == [9.0] * 8


def test_dealer_dist_global_bucket_then_aggregate() -> None:
    """本庄无样本时全局分桶优先于全局聚合（桶样本≥3 用桶）。"""
    dealers = {
        "甲": {"rounds": 5, "totals": [7.0] * 5, "cards": {"3": {"rounds": 2, "totals": [6.0]}}},
        "乙": {"rounds": 5, "totals": [7.0] * 5, "cards": {"3": {"rounds": 2, "busts": 1, "totals": [6.0]}}},
    }
    p_bust, samples = _dealer_dist(dealers, "丙", 3)
    assert p_bust == pytest.approx(1 / 4) and samples == [6.0, 6.0]  # 全局 3 张桶合计 4 局
    p_bust, samples = _dealer_dist(dealers, "丙", None)
    assert p_bust == 0.0 and samples == [7.0] * 10  # 无张数 → 全局聚合


def test_threshold_for_falls_back_to_global() -> None:
    """本庄样本不足 → 全局画像推导阈值；全局也不足才退配置基准。"""
    dealers = {
        "甲": {"rounds": 10, "busts": 8, "totals": [9.0] * 2},
        "乙": {"rounds": 10, "busts": 8, "totals": [9.0] * 2},
    }
    # 全局合计 20 局爆 16：均 9 → 9+0.5-3.2=6.3 → 6.5（红线上限夹取后也到 6.5）
    assert _threshold_for({"tenhalf_stand_threshold": 8}, dealers, "丙") == 6.5
    # 全局只有本人 → 无兜底，退配置基准
    assert _threshold_for({"tenhalf_stand_threshold": 8}, {"甲": {"rounds": 3, "totals": [9.5] * 3}}, "甲") == 8


def test_threshold_global_bucket_lower_bound() -> None:
    """全局 3 张桶均 5 无爆 → 阈值 5.5（无红线问题，直接生效）。"""
    dealers = {
        "甲": {"rounds": 10, "totals": [9.5] * 9, "cards": {"3": {"rounds": 3, "totals": [5.0] * 3}}},
        "乙": {"rounds": 10, "totals": [9.5] * 9, "cards": {"3": {"rounds": 3, "totals": [5.0] * 3}}},
    }
    assert _threshold_for({"tenhalf_stand_threshold": 8}, dealers, "丙", dealer_cards=3) == 5.5


def test_dealer_profile_text_marks_global_representative() -> None:
    """本庄无画像时用全局当前张数桶代表并标注「全局画像」；全体为空返回空串。"""
    dealers = {
        "甲": {
            "rounds": 10,
            "busts": 3,
            "totals": [8.0] * 7,
            "cards": {"3": {"rounds": 3, "busts": 1, "totals": [6.0] * 2}},
        },
        "乙": {
            "rounds": 10,
            "busts": 3,
            "totals": [8.0] * 7,
            "cards": {"3": {"rounds": 3, "busts": 1, "totals": [6.0] * 2}},
        },
    }
    assert _dealer_profile_text(dealers, "丙", cards=3) == "全局画像 3张 6局：6点×4/爆×2"
    assert _dealer_profile_text(dealers, "丙") == "全局画像 20局·均 8.0 点·爆率 30%"
    assert _dealer_profile_text({}, "丙") == ""


def test_decide_text_uses_proper_comparison_symbol() -> None:
    """决策轨迹 EV 对比符号跟随大小：拿牌大用 >，停牌大用 <，相等用 =。"""
    assert "拿牌ev(50)>停牌ev(20)" in _decide_text(6, [], "hit", 0.5, 0.2)
    assert "拿牌ev(20)<停牌ev(50)" in _decide_text(6, [], "stand", 0.2, 0.5)
    assert "拿牌ev(40)=停牌ev(40)" in _decide_text(6, [], "stand", 0.4, 0.4)


# ── 统计口径去重（v1.31.9）──


@pytest.mark.asyncio
async def test_stale_last_result_after_catch_up_marker_does_not_repeat_settlement() -> None:
    """补扫把标记推到更新的局后，滞后一局的 lastResult 不再每轮重复入账同一局。

    线上复现：joined=81814（已翻篇无结算），lastResult 仍是 81813 → 旧逻辑每轮轮询
    都重记 81813 并把 last_round 回退成 81813，单局最多被记了 6 次。
    """
    ctx = _FakeCtx()
    ctx.kv.set("tenhalf:joined_round", "779")
    state = _game(active=False, round_id=779, last_result=_last_result(rid=778, delta=100))
    client = _FakeClient(state, _OK)

    for _ in range(3):
        await _once(ctx, {}, client)

    stats = json.loads(str(ctx.kv.get("tenhalf:stats")))
    assert stats["total"] == {"rounds": 1, "net": 100, "wins": 1, "losses": 0}
    assert ctx.kv.get("tenhalf:last_round") == "779"


@pytest.mark.asyncio
async def test_own_empty_dealer_settlement_not_counted_as_round() -> None:
    """我方坐庄空桌（无人报名、dealerDelta=0）不计入战绩局数，只推进连空计数。"""
    ctx = _FakeCtx()
    ctx.kv.set("tenhalf:dealer_round", "777")
    last = {
        "roundId": 777,
        "settlement": {"dealerDelta": 0, "results": [], "self": {"role": "dealer", "delta": 0}},
    }
    state = _game(active=False, last_result=last)
    client = _FakeClient(state, _OK)

    await _once(ctx, {}, client)
    await _once(ctx, {}, client)

    assert ctx.kv.get("tenhalf:stats") is None
    assert json.loads(str(ctx.kv.get("tenhalf:dealer_empty"))) == {"count": 1}
    assert ("INFO", "十点半 #777 空桌结算（无人报名），不计入战绩") in ctx.log.records


@pytest.mark.asyncio
async def test_own_dealer_settlement_with_players_still_counted() -> None:
    """我方坐庄有玩家参与（results 非空）仍按成功参与计 1 局。"""
    ctx = _FakeCtx()
    ctx.kv.set("tenhalf:dealer_round", "777")
    last = _last_result(rid=777, delta=99)
    settlement = last["settlement"]
    assert isinstance(settlement, dict)
    settlement["dealerDelta"] = 99
    settlement["results"] = [{"displayName": "玩家", "delta": -99}]
    settlement["self"] = {"role": "dealer", "delta": 99, "text": "庄家赢 +99"}

    await _once(ctx, {}, _FakeClient(_game(active=False, last_result=last), _OK))

    stats = json.loads(str(ctx.kv.get("tenhalf:stats")))
    assert stats["total"] == {"rounds": 1, "net": 99, "wins": 1, "losses": 0}
    assert ctx.kv.get("tenhalf:dealers") is None  # 不把我方坐庄写成对手画像


@pytest.mark.asyncio
async def test_dealer_role_settlement_without_tracking_skips_opponent_profile() -> None:
    """dealer_round 已清/重载后靠 self.role=dealer 认庄家：不写对手画像、不重复计局。"""
    ctx = _FakeCtx()
    last = _last_result(rid=777, delta=99)
    settlement = last["settlement"]
    assert isinstance(settlement, dict)
    settlement["dealerDelta"] = 99
    settlement["results"] = [{"displayName": "玩家", "delta": -99}]
    settlement["self"] = {"role": "dealer", "delta": 99, "text": "庄家赢 +99"}

    await _once(ctx, {}, _FakeClient(_game(active=False, last_result=last), _OK))

    assert ctx.kv.get("tenhalf:dealers") is None
    stats = json.loads(str(ctx.kv.get("tenhalf:stats")))
    assert stats["total"] == {"rounds": 1, "net": 99, "wins": 1, "losses": 0}


@pytest.mark.asyncio
async def test_settled_round_ledger_blocks_replay_after_markers_lost() -> None:
    """入账底账持久化：去重标记丢失后重放同一局仍只入账一次。"""
    ctx = _FakeCtx()
    state = _game(active=False, last_result=_last_result(rid=777, delta=198))

    await _once(ctx, {}, _FakeClient(state, _OK))
    ctx.kv.delete("tenhalf:last_round")
    ctx.kv.delete("tenhalf:last_dealer_round")
    await _once(ctx, {}, _FakeClient(state, _OK))

    stats = json.loads(str(ctx.kv.get("tenhalf:stats")))
    assert stats["total"]["rounds"] == 1
    assert json.loads(str(ctx.kv.get("tenhalf:settled_rounds"))) == [777]
