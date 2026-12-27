"""平台 2.0.5.3：轮询展示与真实业务计数回归。"""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import httpx
import pytest

from plugins_v2 import skyRedPacket
from plugins_v2.juai_checkin import core as juai
from plugins_v2.skyDropAnswer import trigger
from plugins_v2.skyGame.games import lucky, ticker


def test_ticker_registers_platform_jobs_without_background_loop() -> None:
    ctx = SimpleNamespace(schedule_interval=Mock(), schedule_cron=Mock(), create_task=Mock())
    callback = AsyncMock()
    ticker.start(ctx, "tenhalf", callback, interval=5, name="十点半")
    ctx.schedule_interval.assert_called_once_with("十点半", callback, seconds=5)
    ticker.start(ctx, "drop_guard", callback, interval=600, align_minutes=10, name="掉落守卫")
    ctx.schedule_cron.assert_called_once_with("掉落守卫", callback, minute="*/10", second=0)
    ctx.create_task.assert_not_called()
    ticker.stop(ctx, "tenhalf")
    ticker.stop(ctx, "drop_guard")


async def test_trigger_registers_interval_and_disabled_tick_is_idle() -> None:
    ctx = SimpleNamespace(
        config={"trig_enabled": True}, log=Mock(), schedule_interval=Mock(), create_task=Mock(), record_activity=Mock()
    )
    trigger.start_trigger(ctx)
    name, callback = ctx.schedule_interval.call_args.args
    assert name == "天空答题自动触发"
    assert ctx.schedule_interval.call_args.kwargs == {"seconds": 60}
    ctx.config["trig_enabled"] = False
    await callback()
    ctx.record_activity.assert_not_called()
    ctx.create_task.assert_not_called()
    trigger.stop_trigger(ctx)


@pytest.mark.parametrize("free,ok,expected", [(0, True, []), (2, True, [True]), (2, False, [False])])
async def test_lucky_only_reports_attempt(
    free: int, ok: bool, expected: list[bool], monkeypatch: pytest.MonkeyPatch
) -> None:
    ctx = SimpleNamespace(log=Mock(), record_activity=Mock())
    client = SimpleNamespace(
        get=AsyncMock(return_value={"lucky": {"freeSpins": free}}),
        post=AsyncMock(return_value={"ok": ok, "result": {"ok": ok}}),
    )
    monkeypatch.setattr(lucky.daily_report, "send_report", AsyncMock())
    monkeypatch.setattr(lucky.ai_review, "review", AsyncMock())
    await lucky.draw_free_spins(ctx, {}, client)
    assert [call.kwargs.get("success", True) for call in ctx.record_activity.call_args_list] == expected


@pytest.mark.parametrize("already,success", [(True, True), (False, True), (False, False)])
async def test_juai_per_account_only_after_post(already: bool, success: bool) -> None:
    ctx = SimpleNamespace(record_activity=Mock())

    def transport(request: httpx.Request) -> httpx.Response:
        if request.method == "POST":
            return httpx.Response(200, json={"success": success, "message": "完成" if success else "失败"})
        return httpx.Response(200, json={"success": True, "data": {"stats": {"checked_in_today": already}}})

    status_data = {"success": True, "data": {"stats": {"checked_in_today": already}}}
    async with httpx.AsyncClient(base_url=juai.BASE_URL, transport=httpx.MockTransport(transport)) as client:
        await juai._checkin_one(client, "1", status_data, ctx)
        await juai._checkin_one(client, "2", status_data, ctx)
    assert ctx.record_activity.call_count == (0 if already else 2)
    if not already:
        assert [call.kwargs["success"] for call in ctx.record_activity.call_args_list] == [success, success]


@pytest.mark.parametrize(
    "text,expected", [("恭喜，你抢到了 1 银元", [True]), ("红包已抢完", [False]), ("已经领取", [])]
)
async def test_packet_callback_counts_once(text: str, expected: list[bool]) -> None:
    ctx = SimpleNamespace(record_activity=Mock())
    message = SimpleNamespace(click=AsyncMock(return_value=SimpleNamespace(message=text)))
    await skyRedPacket._try_snatch(message, 0, 0, ctx=ctx)
    assert [call.kwargs.get("success", True) for call in ctx.record_activity.call_args_list] == expected


async def test_lucky_transport_failure_reports_failed_attempt() -> None:
    ctx = SimpleNamespace(record_activity=Mock(), log=Mock())
    client = SimpleNamespace(
        get=AsyncMock(return_value={"lucky": {"freeSpins": 1}}), post=AsyncMock(side_effect=RuntimeError("network"))
    )
    with pytest.raises(RuntimeError):
        await lucky.draw_free_spins(ctx, {}, client)
    ctx.record_activity.assert_called_once_with(success=False)


@pytest.mark.parametrize("ok", [True, False])
async def test_portal_action_reports_once(ok: bool) -> None:
    from plugins_v2.skyGame.games.hdsky import _business_post

    ctx = SimpleNamespace(record_activity=Mock())
    client = SimpleNamespace(post=AsyncMock(return_value={"ok": True, "result": {"ok": ok}}))
    await _business_post(ctx, client, "/api/portal/horse/action", {"action": "walk"})
    ctx.record_activity.assert_called_once_with(success=ok)


@pytest.mark.parametrize("ok", [True, False])
async def test_answer_callback_attempt_and_duplicate(ok: bool, monkeypatch: pytest.MonkeyPatch) -> None:
    from tests.test_skydropanswer_v2 import BOT_ID, _Event, _HandlerCtx, _Msg, answer_mod

    ctx = _HandlerCtx(config={"enable_reward_answer": True, "bot": str(BOT_ID), "use_ai_fallback": False})
    ctx.record_activity = Mock()
    tpl = {
        "id": "activity",
        "type": "math",
        "regex": r"小秘想给你 (\d+) 银元奖励",
        "status": "verified",
        "count": 0,
        "extract": lambda text: "23",
    }
    answer_mod.register_answer_handler(ctx, [tpl])
    monkeypatch.setattr(answer_mod.asyncio, "sleep", AsyncMock())
    msg = _Msg("小秘想给你 10 银元奖励。", clicks=[], reply_own="telethon")
    if not ok:
        msg.click = AsyncMock(side_effect=RuntimeError("click failed"))
    await ctx.handlers[0](_Event(msg))
    ctx.record_activity.assert_called_once_with(**({} if ok else {"success": False}))
    await ctx.handlers[0](_Event(msg))
    assert ctx.record_activity.call_count == 1


@pytest.mark.parametrize("action,ok,expected", [("get", True, []), ("open", True, [True]), ("open", False, [False])])
async def test_scratch_query_never_reports(action: str, ok: bool, expected: list[bool]) -> None:
    from plugins_v2.skyGame.games import scratch

    ctx = SimpleNamespace(record_activity=Mock(), log=Mock())
    client = SimpleNamespace(
        get=AsyncMock(return_value={"scratch": {}}),
        post=AsyncMock(return_value={"ok": ok, "scratch": {}}),
        reset_csrf=Mock(),
    )
    await scratch._call(ctx, client, action)
    assert [call.kwargs.get("success", True) for call in ctx.record_activity.call_args_list] == expected


async def test_portal_exception_reports_failure_once() -> None:
    from plugins_v2.skyGame.games.hdsky import _business_post

    ctx = SimpleNamespace(record_activity=Mock())
    client = SimpleNamespace(post=AsyncMock(side_effect=RuntimeError("network")))
    with pytest.raises(RuntimeError):
        await _business_post(ctx, client, "/api/portal/zhajinhua/join", {})
    ctx.record_activity.assert_called_once_with(success=False)


@pytest.mark.parametrize(
    "reply,expected",
    [
        (None, []),
        ({"success": True}, [True]),
        ({"success": False}, [False]),
        ({"success": False, "message": "今日已签到"}, []),
    ],
)
async def test_browser_checkin_result_counts_only_submission(reply: dict | None, expected: list[bool]) -> None:
    ctx = SimpleNamespace(
        record_activity=Mock(),
        browser=SimpleNamespace(
            run=AsyncMock(
                return_value={
                    "status": {"success": True, "data": {"stats": {"checked_in_today": reply is None}}},
                    "checkin": reply,
                }
            )
        ),
    )
    await juai._checkin_with_browser(ctx, {"user_id": "1", "cookie": "fake"})
    assert [call.kwargs["success"] for call in ctx.record_activity.call_args_list] == expected


async def test_tenhalf_duplicate_action_does_not_report() -> None:
    from plugins_v2.skyGame.games import tenhalf
    from tests.test_skygame_tenhalf import _FakeCtx

    ctx = _FakeCtx()
    ctx.record_activity = Mock()
    client = SimpleNamespace(post=AsyncMock(return_value={"ok": True}))
    game = {"roundId": 12}
    await tenhalf._submit_action(ctx, client, game, "stand", "测试", 8.0)
    await tenhalf._submit_action(ctx, client, game, "stand", "测试", 8.0)
    ctx.record_activity.assert_not_called()
    client.post.assert_awaited_once()


@pytest.mark.parametrize("outcome", [True, False, "error"])
async def test_portal_action_can_disable_activity_reporting(outcome: bool | str) -> None:
    from plugins_v2.skyGame.games.hdsky import _business_post

    ctx = SimpleNamespace(record_activity=Mock())
    error = RuntimeError("network")
    client = SimpleNamespace(post=AsyncMock(return_value={"ok": outcome}))
    if outcome == "error":
        client.post.side_effect = error
        with pytest.raises(RuntimeError) as raised:
            await _business_post(ctx, client, "/api/portal/tenhalf/action", {}, report_activity=False)
        assert raised.value is error
    else:
        result = await _business_post(ctx, client, "/api/portal/tenhalf/action", {}, report_activity=False)
        assert result == {"ok": outcome}
    client.post.assert_awaited_once_with("/api/portal/tenhalf/action", {})
    ctx.record_activity.assert_not_called()


@pytest.mark.parametrize("source", ["settlement", "history"])
@pytest.mark.parametrize("role", ["player", "dealer"])
@pytest.mark.parametrize("delta", [198, -100, 0])
async def test_tenhalf_settlement_reports_once(source: str, role: str, delta: int) -> None:
    from plugins_v2.skyGame.games import tenhalf
    from tests.test_skygame_tenhalf import _FakeCtx, _last_result

    ctx = _FakeCtx()
    ctx.record_activity = Mock()
    last = _last_result(rid=777)
    settlement = last["settlement"]
    settlement["self"]["delta"] = delta
    if role == "dealer":
        settlement["self"]["role"] = "dealer"
        settlement["dealerDelta"] = delta
        settlement["results"] = [{"delta": -delta}]
    if source == "history":
        ctx.kv.set(tenhalf._DEALER_ROUND_KEY if role == "dealer" else tenhalf._JOINED_ROUND_KEY, "777")
        await tenhalf._catch_up_settlement(ctx, {}, {"active": False, "history": [last]}, as_dealer=role == "dealer")
    else:
        await tenhalf._settle_round(ctx, {}, 777, settlement)
    ctx.record_activity.assert_called_once_with()
    # 直接重复、lastResult 与 history 补扫共享持久幂等，不依赖轮询内的去重变量。
    await tenhalf._settle_round(ctx, {}, 777, settlement)
    await tenhalf._handle_settlement(ctx, {}, {"lastResult": last})
    ctx.kv.set(tenhalf._JOINED_ROUND_KEY, "777")
    ctx.kv.delete(tenhalf._LAST_ROUND_KEY)
    await tenhalf._catch_up_settlement(ctx, {}, {"active": False, "history": [last]})
    ctx.record_activity.assert_called_once_with()
    assert tenhalf._load_json(ctx.kv, tenhalf._STATS_KEY)["total"]["rounds"] == 1


@pytest.mark.parametrize("role", ["empty_dealer", "spectator"])
async def test_tenhalf_nonparticipating_settlement_does_not_report(role: str) -> None:
    from plugins_v2.skyGame.games import tenhalf
    from tests.test_skygame_tenhalf import _FakeCtx, _last_result

    ctx = _FakeCtx()
    ctx.record_activity = Mock()
    settlement = _last_result(delta=0)["settlement"]
    if role == "empty_dealer":
        settlement["self"] = {"role": "dealer", "delta": 0}
        settlement["dealerDelta"] = 0
    await tenhalf._settle_round(ctx, {}, 777, settlement)
    await tenhalf._settle_round(ctx, {}, 777, settlement)
    ctx.record_activity.assert_not_called()
    assert tenhalf._load_json(ctx.kv, tenhalf._STATS_KEY).get("total", {}).get("rounds", 0) == 0


@pytest.mark.parametrize("joined", [True, False])
@pytest.mark.parametrize("delta", [500, -100, 0, None])
async def test_zjh_settlement_activity_is_persistent_and_participation_only(
    joined: bool, delta: int | None, monkeypatch: pytest.MonkeyPatch
) -> None:
    import importlib

    from tests.test_skygame_zhajinhua import _FakeHdsky, _FakeKV, _PollCtx

    zjh = importlib.import_module("plugins_v2.skyGame.games.zhajinhua.zhajinhua")
    kv = _FakeKV()
    ctx = _PollCtx(kv, {"auth_auto_renew": False, "zjh_profile_enabled": False})
    ctx.record_activity = Mock()
    ctx.log = Mock()
    playing = {"game": {"roundId": 12, "self": {"joined": joined}, "players": [], "actions": []}}
    settled = {"game": {"lastResult": {"roundId": 12, "selfDelta": delta}}}
    monkeypatch.setattr(zjh, "HdskyClient", lambda **kwargs: _FakeHdsky([playing, settled, settled]))
    monkeypatch.setattr(zjh, "get_store", Mock())
    monkeypatch.setattr(zjh.ai_review, "review", AsyncMock())
    monkeypatch.setattr(zjh, "_notify_game_result", AsyncMock())
    expected = int(joined and delta is not None)
    # 第二个生成器相当于重载：清空进程内局号，但复用持久 KV，再送同一 lastResult。
    for _ in range(2):
        rounds = zjh._poll_rounds(ctx)
        try:
            for _ in range(3):
                assert await anext(rounds) == 2.0
        finally:
            await rounds.aclose()
        assert ctx.record_activity.call_count == expected
        assert zjh._notify_game_result.await_count == expected
    if expected:
        ctx.record_activity.assert_called_once_with()
        assert kv.get("zjh:stats")["games"] == 1
    else:
        ctx.record_activity.assert_not_called()
        assert kv.get("zjh:stats") is None
    ctx.log.error.assert_not_called()


async def test_zjh_fold_action_does_not_report() -> None:
    import importlib

    from tests.test_skygame_zhajinhua import _RoundTracker

    zjh = importlib.import_module("plugins_v2.skyGame.games.zhajinhua.zhajinhua")
    ctx = SimpleNamespace(record_activity=Mock(), log=Mock())
    client = SimpleNamespace(post=AsyncMock(return_value={"ok": True}))
    assert await zjh._confirm_fold(ctx, client, {"zjh_notify_hand": False}, _RoundTracker()) is True
    client.post.assert_awaited_once_with("/api/portal/zhajinhua/action", {"action": "fold"})
    ctx.record_activity.assert_not_called()


async def test_horse_no_profile_does_not_report() -> None:
    from plugins_v2.skyGame.games import horse
    from tests.test_skygame_tenhalf import _FakeCtx

    ctx = _FakeCtx()
    ctx.record_activity = Mock()
    client = SimpleNamespace(get=AsyncMock(return_value={"horse": {}}), post=AsyncMock())
    await horse._care_once(ctx, {"horse_notify": False}, client)
    ctx.record_activity.assert_not_called()
    client.post.assert_not_awaited()


async def test_portal_outer_failure_overrides_inner_success() -> None:
    from plugins_v2.skyGame.games.hdsky import _business_post

    ctx = SimpleNamespace(record_activity=Mock())
    client = SimpleNamespace(post=AsyncMock(return_value={"ok": False, "result": {"ok": True}}))
    await _business_post(ctx, client, "/api/portal/horse/action", {"action": "walk"})
    ctx.record_activity.assert_called_once_with(success=False)


@pytest.mark.parametrize("checkin,expected", [(None, []), ({"success": False}, [False]), ({"success": True}, [True])])
async def test_browser_failure_preserves_attempt_outcome(checkin: dict | None, expected: list[bool]) -> None:
    ctx = SimpleNamespace(
        record_activity=Mock(),
        browser=SimpleNamespace(
            run=AsyncMock(
                return_value={
                    "checkin": checkin,
                    "error": "network failed",
                }
            )
        ),
    )
    with pytest.raises(RuntimeError, match="network failed"):
        await juai._checkin_with_browser(ctx, {"user_id": "1", "cookie": "fake"})
    assert [call.kwargs["success"] for call in ctx.record_activity.call_args_list] == expected


@pytest.mark.parametrize("user_id,enabled", [("", True), ("1", False)])
async def test_juai_without_submission_never_counts(user_id: str, enabled: bool) -> None:
    ctx = SimpleNamespace(record_activity=Mock())
    client = SimpleNamespace(post=AsyncMock(), get=AsyncMock())
    result = await juai._checkin_one(client, user_id, {"success": True, "data": {"enabled": enabled}}, ctx)
    assert result["ok"] is False
    client.post.assert_not_awaited()
    client.get.assert_not_awaited()
    ctx.record_activity.assert_not_called()


async def test_juai_post_already_checked_in_never_counts() -> None:
    ctx = SimpleNamespace(record_activity=Mock())
    client = SimpleNamespace(
        post=AsyncMock(return_value=httpx.Response(200, json={"success": False, "message": "今日已签到"})),
        get=AsyncMock(return_value=httpx.Response(200, json={"success": True, "data": {"quota": 500_000}})),
    )
    result = await juai._checkin_one(client, "1", {"success": True}, ctx)
    assert result["ok"] is True and result["already"] is True
    client.post.assert_awaited_once_with("/api/user/checkin", headers={"New-Api-User": "1"}, json={})
    ctx.record_activity.assert_not_called()


async def test_juai_post_network_failure_reports_once_and_propagates() -> None:
    ctx = SimpleNamespace(record_activity=Mock())
    error = httpx.ReadTimeout("network failed")
    client = SimpleNamespace(post=AsyncMock(side_effect=error), get=AsyncMock())
    with pytest.raises(httpx.ReadTimeout) as raised:
        await juai._checkin_one(client, "1", {"success": True}, ctx)
    assert raised.value is error
    client.post.assert_awaited_once()
    client.get.assert_not_awaited()
    ctx.record_activity.assert_called_once_with(success=False)
