"""Muse 真实协议的离线回归，所有平台与 Telegram 能力均由 fake 隔离。"""

from __future__ import annotations

import asyncio
import importlib
import logging
from collections.abc import Callable, Coroutine
from copy import deepcopy
from types import SimpleNamespace
from typing import Any

import pytest


def test_muse_module_available() -> None:
    """插件必须能作为独立目录包加载。"""
    from importlib.util import find_spec

    assert find_spec("plugins_v2.muse_checkin") is not None


class FakeKV:
    def __init__(self) -> None:
        self.data: dict[str, Any] = {}

    async def get(self, key: str, default: Any = None) -> Any:
        return deepcopy(self.data.get(key, default))

    async def set(self, key: str, value: Any) -> None:
        self.data[key] = deepcopy(value)


class FakeCtx:
    def __init__(self, **config: Any) -> None:
        self.config = config
        self.kv = FakeKV()
        self.log = logging.getLogger("test_muse")
        self.handlers: list[Callable[..., Any]] = []
        self.edited_handlers: list[Callable[..., Any]] = []
        self.actions: dict[str, Callable[..., Any]] = {}
        self.crons: list[tuple[str, Callable[..., Any], dict[str, int | str]]] = []
        self.tasks: list[asyncio.Task[Any]] = []
        self.sent: list[tuple[str, str]] = []
        self.notifications: list[tuple[str, dict[str, Any]]] = []
        self.activities: list[bool] = []
        self.user = SimpleNamespace(send=self.fake_send)
        self.bot = None

    async def fake_send(self, target: str, text: str) -> None:
        self.sent.append((target, text))

    def record_activity(self, success: bool = True) -> None:
        self.activities.append(success)

    def on_message(self) -> Callable[..., Any]:
        def register(fn: Callable[..., Any]) -> Callable[..., Any]:
            self.handlers.append(fn)
            return fn

        return register

    def on_edited_message(self) -> Callable[..., Any]:
        def register(fn: Callable[..., Any]) -> Callable[..., Any]:
            self.edited_handlers.append(fn)
            return fn

        return register

    def action(self, name: str) -> Callable[..., Any]:
        def register(fn: Callable[..., Any]) -> Callable[..., Any]:
            self.actions[name] = fn
            return fn

        return register

    def schedule_cron(self, name: str, tick: Callable[..., Any], **params: int | str) -> None:
        self.crons.append((name, tick, params))

    def create_task(self, coro: Coroutine[Any, Any, Any], **kwargs: Any) -> asyncio.Task[Any]:
        task = asyncio.create_task(coro, **kwargs)
        self.tasks.append(task)
        return task

    def update_config(self, patch: dict[str, Any]) -> None:
        self.config.update(patch)

    async def notify(self, text: str, **kwargs: Any) -> None:
        self.notifications.append((text, kwargs))


class FakeMessage:
    def __init__(self, text: str, rows: list[list[str]], *, telethon: bool = True) -> None:
        self.text = text
        self.chat = SimpleNamespace(type="private")
        self.sender = SimpleNamespace(id=9252411556, username="MusePromoteBot")
        self.sender_id = self.sender.id
        buttons = [[SimpleNamespace(text=text) for text in row] for row in rows]
        self.reply_markup = (
            SimpleNamespace(rows=[SimpleNamespace(buttons=row) for row in buttons])
            if telethon
            else SimpleNamespace(inline_keyboard=buttons)
        )
        self.clicks: list[tuple[int, int]] = []

    async def click(self, i: int, j: int) -> None:
        self.clicks.append((i, j))


async def test_muse_checkin_end_to_end() -> None:
    core = importlib.import_module("plugins_v2.muse_checkin.core")
    ctx = FakeCtx()
    await core.setup(ctx)
    try:
        await core._start_checkin(ctx, "定时")
        assert ctx.sent == [("@MusePromoteBot", "/start")]
        assert ctx.activities == []
        menu = FakeMessage(
            "👋 欢迎使用 MusePromote 助力机器人", [["🚀 提交邀请码助力"], ["👥 邀请好友", "📅 每日签到"]]
        )
        await ctx.handlers[0](SimpleNamespace(message=menu, is_private=True))
        assert menu.clicks == [(1, 1)]
        assert ctx.kv.data["state"]["phase"] == "await_result"
        text = "✅ 签到成功！连续签到 1 天，再签到 2 天就能领 1 次机会，当前剩余 0 次机会。"
        await ctx.handlers[0](SimpleNamespace(message=FakeMessage(text, [["🔙 主菜单"]]), is_private=True))
        done = ctx.kv.data["done"]
        assert done["date"] == core.datetime.now().strftime("%Y-%m-%d")
        assert done["result"]["streak"] == 1
        assert done["result"]["remaining"] == 0
        assert ctx.kv.data["history"][-1]["ok"] is True
        assert ctx.notifications[-1][1] == {"level": "success", "category": "Muse 签到", "count_activity": False}
        assert text in ctx.config["last_result"]
        assert text in ctx.config["checkin_history"]
        assert ctx.kv.data["state"] == {}
        assert ctx.activities == [True]
        await ctx.edited_handlers[0](SimpleNamespace(message=FakeMessage(text, [["🔙 主菜单"]]), is_private=True))
        assert ctx.activities == [True]
    finally:
        await core.teardown(ctx)


@pytest.fixture
async def muse_ctx() -> Any:
    """每条测试独立初始化和卸载，不能遗留看门狗。"""
    core = importlib.import_module("plugins_v2.muse_checkin.core")
    ctx = FakeCtx()
    await core.setup(ctx)
    try:
        yield core, ctx
    finally:
        await core.teardown(ctx)


@pytest.mark.parametrize("telethon", [True, False])
def test_muse_button_rows(telethon: bool) -> None:
    core = importlib.import_module("plugins_v2.muse_checkin.core")
    rows = [["👥 邀请好友", "📅 每日签到"], ["🔙 主菜单"]]
    assert core._muse_buttons(FakeMessage("", rows, telethon=telethon)) == rows
    assert core._muse_buttons(object()) == []


async def test_muse_click_signatures() -> None:
    core = importlib.import_module("plugins_v2.muse_checkin.core")
    calls: list[tuple[int, ...]] = []

    class FakeIJ:
        async def click(self, i: int, j: int, timeout: int) -> None:
            calls.append((i, j, timeout))

    class FakeXY:
        async def click(self, x: int, y: int) -> None:
            calls.append((x, y))

    class FakePositional:
        async def click(self, *args: int) -> None:
            calls.append(args)

    for message in (FakeIJ(), FakeXY(), FakePositional()):
        await core._muse_click(message, 1, 3)
    assert calls == [(1, 3, 10), (3, 1), (1, 3)]


@pytest.mark.parametrize(
    "text,streak,remaining",
    [
        ("✅ 签到成功！连续签到 1 天，再签到 2 天就能领 1 次机会，当前剩余 0 次机会。", 1, 0),
        ("✅ 签到成功！+1 次机会，当前剩余 1 次机会。（连续签到 1 天）", 1, 1),
        ("签到成功，文案无数字", None, None),
    ],
)
def test_muse_success_variants(text: str, streak: int | None, remaining: int | None) -> None:
    core = importlib.import_module("plugins_v2.muse_checkin.core")
    result = core._muse_result(text, [], "await_result")
    assert result["ok"] is True
    assert result.get("streak") == streak
    assert result.get("remaining") == remaining
    if streak is None:
        assert "streak" not in result and "remaining" not in result


@pytest.mark.parametrize(
    "text,buttons,phase,ok,level",
    [
        ("今天已经签到过了，明天再来吧 📅", [], "await_result", True, "warning"),
        ("使用机器人之前，请先加入以下 2 个官方社群", [], "await_menu", False, "error"),
        ("欢迎", [["✅ 我已加入，重新检查"]], "await_menu", False, "error"),
        ("意外回复", [["🔙 主菜单"]], "await_result", False, "error"),
    ],
)
def test_muse_other_results(text: str, buttons: list[list[str]], phase: str, ok: bool, level: str) -> None:
    core = importlib.import_module("plugins_v2.muse_checkin.core")
    result = core._muse_result(text, buttons, phase)
    assert result["ok"] is ok and result["level"] == level
    if phase == "await_menu":
        assert result["message"] == "需先加入官方社群（@MusePromote1 / @MusePromote2）"
    assert len(core._muse_result("长" * 250, [["主菜单"]], "await_result")["message"]) == 207


@pytest.mark.parametrize("phase", ["await_menu", "await_result", ""])
async def test_muse_ignores_restock(muse_ctx: Any, phase: str) -> None:
    core, ctx = muse_ctx
    assert core._muse_result("补货通知", [["🎁 一次机会换10亿成品号"]], phase) is None
    await ctx.kv.set("state", {"phase": phase, "ts": "same"})
    await ctx.handlers[0](
        SimpleNamespace(
            message=FakeMessage("补货通知", [["🎁 一次机会换10亿成品号"]]),
            is_private=True,
        )
    )
    assert ctx.kv.data["state"]["ts"] == "same"
    assert "history" not in ctx.kv.data


@pytest.mark.parametrize("case", ["group", "chat_group", "stranger", "custom_id", "unknown_chat"])
async def test_muse_message_filters(muse_ctx: Any, case: str) -> None:
    core, ctx = muse_ctx
    await core._start_checkin(ctx, "手动")
    msg = FakeMessage("欢迎", [["📅 每日签到"]])
    event = SimpleNamespace(message=msg, is_private=True)
    if case == "group":
        event.is_private = False
    elif case == "chat_group":
        msg.chat.type = "group"
    elif case == "stranger":
        msg.sender = SimpleNamespace(id=123, username="stranger")
        msg.sender_id = 123
    elif case == "custom_id":
        ctx.config["bot"] = "OtherBot"
    else:
        del event.is_private
        msg.chat = None
    await ctx.handlers[0](event)
    assert msg.clicks == []
    assert ctx.kv.data["state"]["phase"] == "await_menu"


@pytest.mark.parametrize("shape", ["event", "pair", "keyword", "update"])
async def test_muse_callback_shapes_and_id_fallback(muse_ctx: Any, shape: str) -> None:
    core, ctx = muse_ctx
    await core._start_checkin(ctx, "手动")
    msg = FakeMessage("欢迎", [["📅 每日签到"]], telethon=False)
    msg.sender = None
    if shape == "event":
        await ctx.handlers[0](SimpleNamespace(message=msg, is_private=True))
    elif shape == "pair":
        await ctx.handlers[0](object(), msg)
    else:
        await ctx.handlers[0](**{shape if shape != "keyword" else "message": msg})
    assert msg.clicks == [(0, 0)]


async def test_muse_custom_bot_username(muse_ctx: Any) -> None:
    core, ctx = muse_ctx
    ctx.config["bot"] = "@OtherBot"
    await core._start_checkin(ctx, "手动")
    assert ctx.sent == [("@OtherBot", "/start")]
    msg = FakeMessage("欢迎", [["📅 每日签到"]])
    msg.sender = SimpleNamespace(id=123, username="oThErBoT")
    await ctx.handlers[0](object(), msg)
    assert msg.clicks == [(0, 0)]


@pytest.mark.parametrize("already", [True, False])
async def test_muse_done_skips_ticks_but_not_manual(muse_ctx: Any, already: bool) -> None:
    core, ctx = muse_ctx
    await core._start_checkin(ctx, "定时")
    await ctx.handlers[0](object(), FakeMessage("", [["每日签到"]]))
    text = "今天已经签到过了，明天再来吧 📅" if already else "签到成功！连续签到 2 天，当前剩余 5 次机会"
    await ctx.handlers[0](object(), FakeMessage(text, [["主菜单"]]))
    assert ctx.kv.data["done"]["result"]["ok"] is True
    assert ctx.notifications[-1][1]["level"] == ("warning" if already else "success")
    assert ctx.activities == ([] if already else [True])
    await ctx.crons[0][1]()
    await core._start_checkin(ctx, "定时")
    assert len(ctx.sent) == 1
    reply = await ctx.actions["run_now"]()
    assert reply == {"ok": True, "message": "签到已在后台开始，请查看运行日志"}
    await ctx.tasks[-1]
    assert len(ctx.sent) == 2
    assert ctx.kv.data["state"]["source"] == "手动"


async def test_muse_watchdog_timeout_and_stale_guard(muse_ctx: Any) -> None:
    core, ctx = muse_ctx
    ctx.config["reply_timeout"] = 0
    await core._start_checkin(ctx, "定时")
    await ctx.tasks[-1]
    assert ctx.kv.data["state"] == {}
    assert ctx.kv.data["history"][-1]["message"] == "等待机器人响应超时"
    assert ctx.notifications[-1][1]["level"] == "error"
    assert "done" not in ctx.kv.data
    await ctx.kv.set("state", {"phase": "await_menu", "ts": "new"})
    await core._muse_timeout(ctx, "old")
    assert ctx.kv.data["state"]["ts"] == "new"
    assert len(ctx.kv.data["history"]) == 1


@pytest.mark.parametrize(
    "phase,text,rows",
    [
        ("await_menu", "请先加入社群", [["✅ 我已加入，重新检查"]]),
        ("await_result", "暂不可用", [["🔙 主菜单"]]),
    ],
)
async def test_muse_failure_results_reset_state(muse_ctx: Any, phase: str, text: str, rows: list[list[str]]) -> None:
    _, ctx = muse_ctx
    await ctx.kv.set("state", {"phase": phase, "ts": "failure"})
    await ctx.handlers[0](object(), FakeMessage(text, rows))
    assert ctx.kv.data["state"] == {}
    assert ctx.kv.data["history"][-1]["ok"] is False
    assert ctx.notifications[-1][1]["level"] == "error"
    assert "done" not in ctx.kv.data


async def test_muse_send_failure_and_fallback(muse_ctx: Any) -> None:
    core, ctx = muse_ctx

    async def fake_fail(*args: Any) -> None:
        raise RuntimeError("账号离线")

    ctx.user = SimpleNamespace(send=fake_fail)
    await core._start_checkin(ctx, "定时")
    assert ctx.kv.data["state"] == {}
    assert "账号离线" in ctx.config["last_result"]
    ctx.user.send_message = ctx.fake_send
    await core._start_checkin(ctx, "定时")
    assert ctx.sent == [("@MusePromoteBot", "/start")]


@pytest.mark.parametrize("channel", ["user.raw", "bot.raw", "none"])
async def test_muse_sender_chain(muse_ctx: Any, channel: str) -> None:
    core, ctx = muse_ctx
    ctx.user = SimpleNamespace()
    sender = SimpleNamespace(send_message=ctx.fake_send)
    if channel == "user.raw":
        ctx.user.raw = sender
    elif channel == "bot.raw":
        ctx.bot = SimpleNamespace(raw=sender)
    await core._start_checkin(ctx, "定时")
    if channel == "none":
        assert "无可用发送通道" in ctx.config["last_result"]
    else:
        assert ctx.sent == [("@MusePromoteBot", "/start")]


async def test_muse_concurrency_and_action_busy(muse_ctx: Any) -> None:
    core, ctx = muse_ctx
    await asyncio.gather(core._start_checkin(ctx, "定时"), core._start_checkin(ctx, "手动"))
    assert len(ctx.sent) == 1
    assert (await ctx.actions["run_now"]())["message"] == "签到任务已在后台运行，请查看运行日志"
    await ctx.kv.set("state", {})
    async with core._run_lock:
        assert (await ctx.actions["run_now"]())["message"] == "签到任务已在后台运行，请查看运行日志"


@pytest.mark.parametrize("interval", range(1, 13))
async def test_muse_cron_schedule_and_teardown(interval: int) -> None:
    plugin = importlib.import_module("plugins_v2.muse_checkin")
    core = importlib.import_module("plugins_v2.muse_checkin.core")
    ctx = FakeCtx(checkin_interval_hours=interval, checkin_minute=13)
    await plugin.setup(ctx)
    assert [(name, params) for name, _, params in ctx.crons] == [
        ("Muse 自动签到", {"hour": f"*/{interval}", "minute": 13})
    ]
    await core._start_checkin(ctx, "手动")
    await plugin.teardown(ctx)
    assert all(task.done() for task in ctx.tasks)
    assert not core._background_tasks and core._run_lock is None
    assert ctx.kv.data["state"] == {}
    ctx = FakeCtx(auto_checkin=False)
    await plugin.setup(ctx)
    assert ctx.crons == [] and "run_now" in ctx.actions
    await plugin.teardown(ctx)


async def test_muse_history_limit_and_notification_switch(muse_ctx: Any) -> None:
    core, ctx = muse_ctx
    ctx.config["notify"] = False
    await ctx.kv.set("history", [{"time": "old", "ok": False, "message": str(i)} for i in range(35)])
    await core._muse_finish(ctx, {"ok": False, "message": "最新失败", "level": "error"})
    assert len(ctx.kv.data["history"]) == 30
    display = ctx.config["checkin_history"].split("\n\n")
    assert len(display) == 10 and display[0].endswith("最新失败") and display[-1].endswith(" · 26")
    assert not ctx.notifications


async def test_muse_click_failure(muse_ctx: Any) -> None:
    core, ctx = muse_ctx
    await core._start_checkin(ctx, "定时")
    msg = FakeMessage("欢迎", [["每日签到"]])

    async def fake_fail(i: int, j: int) -> None:
        raise RuntimeError("按钮过期")

    msg.click = fake_fail
    await ctx.handlers[0](object(), msg)
    assert ctx.kv.data["state"] == {}
    assert "按钮过期" in ctx.config["last_result"]
    assert ctx.activities == [False]


async def test_muse_watchdog_not_blocked_by_click(muse_ctx: Any) -> None:
    """Telegram 点击请求卡住时，回复超时仍必须能清理会话。"""
    core, ctx = muse_ctx
    ctx.config["reply_timeout"] = 0
    entered = asyncio.Event()
    release = asyncio.Event()
    msg = FakeMessage("欢迎", [["每日签到"]])

    async def fake_slow_click(i: int, j: int) -> None:
        entered.set()
        await release.wait()

    msg.click = fake_slow_click
    await core._start_checkin(ctx, "手动")
    watchdog = ctx.tasks[-1]
    handler = asyncio.create_task(ctx.handlers[0](object(), msg))
    try:
        await entered.wait()
        await asyncio.wait_for(asyncio.shield(watchdog), 0.5)
        assert ctx.kv.data["state"] == {}
        assert ctx.kv.data["history"][-1]["message"] == "等待机器人响应超时"
    finally:
        release.set()
        await handler


def test_muse_manifest_metadata_literal_and_icon() -> None:
    import ast
    import json
    from pathlib import Path
    from xml.etree import ElementTree

    plugin = importlib.import_module("plugins_v2.muse_checkin")
    root = Path(__file__).resolve().parents[1]
    entry = json.loads((root / "manifest_v2.json").read_text())["plugins"]["muse_checkin"]
    meta = plugin.__plugin__
    for key in ("name", "version", "author", "description", "icon", "tags", "scope", "plugin_api_version"):
        assert entry[key] == meta[key]
    assert meta["id"] == "muse_checkin" and meta["scope"] == "user" and meta["version"] == "1.0.5"
    assert meta["default_enabled"] is False and not meta.get("requirements")
    assert "render_mode" not in meta
    schema = meta["config_schema"]
    assert schema["bot"]["default"] == "MusePromoteBot"
    assert schema["run_now"]["action"] == "run_now"
    assert schema["reply_timeout"]["default"] == 45
    tree = ast.parse(Path(plugin.__file__).read_text())
    declaration = next(node for node in tree.body if isinstance(node, ast.Assign))
    assert ast.literal_eval(declaration.value) == meta
    svg = ElementTree.parse(root / "icons/muse_checkin.svg").getroot()
    assert svg.attrib["viewBox"] == "0 0 128 128"


async def test_muse_bad_numeric_config_falls_back() -> None:
    """清空/非法数值配置不能让 setup 崩掉；回退配置仍只注册一个业务 cron。"""
    plugin = importlib.import_module("plugins_v2.muse_checkin")
    core = importlib.import_module("plugins_v2.muse_checkin.core")
    ctx = FakeCtx(auto_checkin=True, checkin_interval_hours="", checkin_minute=None, reply_timeout="abc")
    await plugin.setup(ctx)
    assert [(name, params) for name, _, params in ctx.crons] == [("Muse 自动签到", {"hour": "*/4", "minute": 7})]
    assert len({id(tick) for _, tick, _ in ctx.crons}) == len(ctx.crons)
    assert core._muse_number("abc", 45, 0, 600) == 45
    await plugin.teardown(ctx)


async def test_muse_result_via_edited_message(muse_ctx: Any) -> None:
    """实测：点击每日签到后 bot 原地编辑消息，编辑事件必须能收尾。"""
    core, ctx = muse_ctx
    await core._start_checkin(ctx, "定时")
    menu = FakeMessage("👋 欢迎使用 MusePromote 助力机器人", [["📅 每日签到"]])
    await ctx.handlers[0](SimpleNamespace(message=menu, is_private=True))
    assert menu.clicks == [(0, 0)]
    edited = FakeMessage("今天已经签到过了，明天再来吧 📅", [["🔙 主菜单"]])
    await ctx.edited_handlers[0](SimpleNamespace(message=edited, is_private=True))
    assert ctx.kv.data["state"] == {}
    assert ctx.kv.data["done"]["date"] == core.datetime.now().strftime("%Y-%m-%d")
    assert "今天已经签到过了" in ctx.config["last_result"]


async def test_muse_already_text_in_await_menu(muse_ctx: Any) -> None:
    """/start 直接回「今天已经签到过了」时也要记当日完成，不能等超时。"""
    core, ctx = muse_ctx
    await core._start_checkin(ctx, "定时")
    msg = FakeMessage("今天已经签到过了，明天再来吧 📅", [["🔙 主菜单"]])
    await ctx.handlers[0](SimpleNamespace(message=msg, is_private=True))
    assert ctx.kv.data["state"] == {}
    assert ctx.kv.data["done"]["date"] == core.datetime.now().strftime("%Y-%m-%d")


EN_MENU_ROWS = [
    ["🚀 Submit Invite Code"],
    ["📅 Daily Check-in"],
    ["👥 Invite Friends"],
    ["👥 Group Check-in"],
    ["💰 Buy Chances"],
]


async def test_muse_english_menu_clicks_daily_checkin(muse_ctx: Any) -> None:
    """bot 回英文菜单时点「📅 Daily Check-in」，不能被「👥 Group Check-in」抢匹配。"""
    core, ctx = muse_ctx
    await core._start_checkin(ctx, "定时")
    menu = FakeMessage("👋 Welcome to MusePromote", EN_MENU_ROWS)
    await ctx.handlers[0](SimpleNamespace(message=menu, is_private=True))
    assert menu.clicks == [(1, 0)]
    assert ctx.kv.data["state"]["phase"] == "await_result"
    edited = FakeMessage("✅ Check-in successful! Streak 3 days, 1 chances left.", [["🔙 Main Menu"]])
    await ctx.edited_handlers[0](SimpleNamespace(message=edited, is_private=True))
    assert ctx.kv.data["state"] == {}
    assert ctx.kv.data["done"]["date"] == core.datetime.now().strftime("%Y-%m-%d")
    assert ctx.kv.data["done"]["result"]["level"] == "success"


async def test_muse_english_already_and_gate(muse_ctx: Any) -> None:
    core, ctx = muse_ctx
    await core._start_checkin(ctx, "定时")
    gate = FakeMessage("Please join the 2 official groups first", [["➕ Muse Promote"], ["✅ I have joined"]])
    await ctx.handlers[0](SimpleNamespace(message=gate, is_private=True))
    assert ctx.kv.data["state"] == {}
    assert "官方社群" in ctx.config["last_result"]
    await core._start_checkin(ctx, "手动")
    menu = FakeMessage("👋 Welcome to MusePromote", EN_MENU_ROWS)
    await ctx.handlers[0](SimpleNamespace(message=menu, is_private=True))
    already = FakeMessage("You already checked in today, come back tomorrow 📅", [["🔙 Main Menu"]])
    await ctx.edited_handlers[0](SimpleNamespace(message=already, is_private=True))
    assert ctx.kv.data["state"] == {}
    assert ctx.kv.data["done"]["result"]["level"] == "warning"


async def test_muse_setup_materializes_missing_defaults() -> None:
    """缺键的开关必须落盘默认值：平台表单只回显已存键，缺键会显示为关。"""
    core = importlib.import_module("plugins_v2.muse_checkin.core")
    ctx = FakeCtx(checkin_interval_hours=2, checkin_minute=6, reply_timeout=60)
    await core.setup(ctx)
    try:
        assert ctx.config["auto_checkin"] is True
        assert ctx.config["notify"] is True
        assert ctx.config["bot"] == "MusePromoteBot"
        assert ctx.config["checkin_interval_hours"] == 2  # 已有值不被覆盖
    finally:
        await core.teardown(ctx)
