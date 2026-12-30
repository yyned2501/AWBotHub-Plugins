"""Muse 私聊签到协议：来自已验证的 @MusePromoteBot（9252411556）聊天记录。

仅发送 /start 并点击主菜单「每日签到」；解析成功、已签到与入群门槛，忽略补货通知。
会话直接存异步 ctx.kv；锁仅串行化状态迁移，后台任务由平台托管并在卸载时取消。
"""

from __future__ import annotations

import asyncio
import inspect
import re
from collections.abc import Coroutine
from datetime import datetime
from typing import Any

_run_lock: asyncio.Lock | None = None
_background_tasks: set[asyncio.Task[Any]] = set()


def _muse_buttons(message: Any) -> list[list[str]]:
    """兼容 Telethon rows 与 Pyrogram inline_keyboard，不跨插件导入。"""
    markup = getattr(message, "reply_markup", None)
    rows = getattr(markup, "inline_keyboard", None)
    if rows is None:
        rows = [getattr(row, "buttons", []) for row in getattr(markup, "rows", []) or []]
    return [[str(getattr(button, "text", "") or "").strip() for button in row] for row in rows]


async def _muse_click(message: Any, row: int, col: int) -> None:
    """按签名确定行列方向，仅在运行时支持时传入 timeout。"""
    try:
        params = set(inspect.signature(message.click).parameters)
    except (TypeError, ValueError):
        params = set()
    options = {"timeout": 10} if "timeout" in params else {}
    if {"i", "j"} & params:
        await message.click(i=row, j=col, **options)
    elif {"x", "y"} & params:
        await message.click(x=col, y=row, **options)
    else:
        await message.click(row, col, **options)


def _muse_already(text: str) -> bool:
    """已签到文案（中英）：bot 语言会中英切换，必须双语识别。"""
    lowered = text.casefold()
    return "今天已经签到过了" in text or "already checked in" in lowered


def _muse_has_menu_button(buttons: list[str]) -> bool:
    return any("主菜单" in button or "menu" in button.casefold() for button in buttons)


def _muse_result(text: str, buttons: list[list[str]], phase: str) -> dict[str, Any] | None:
    """按阶段解析已验证协议；不把补货等无关消息当成签到结果。"""
    flat = [button for row in buttons for button in row]
    lowered = text.casefold()
    if phase == "await_menu":
        if "请先加入" in text or "please join" in lowered or any("我已加入" in button for button in flat):
            return {"ok": False, "message": "需先加入官方社群（@MusePromote1 / @MusePromote2）", "level": "error"}
        if _muse_already(text):
            return {"ok": True, "message": text, "level": "warning"}
        return None
    if phase != "await_result":
        return None
    if "签到成功" in text or "check-in success" in lowered or "checked in successfully" in lowered:
        result: dict[str, Any] = {"ok": True, "message": text, "level": "success"}
        for key, pattern in (("streak", r"连续签到\s*(\d+)\s*天"), ("remaining", r"当前剩余\s*(\d+)\s*次机会")):
            match = re.search(pattern, text)
            if match:
                result[key] = int(match[1])
        return result
    if _muse_already(text):
        return {"ok": True, "message": text, "level": "warning"}
    if _muse_has_menu_button(flat):
        return {"ok": False, "message": f"未知签到回复：{text[:200]}", "level": "error"}
    return None


def _muse_number(value: Any, default: float, low: float, high: float) -> float:
    """容错读取数值配置：缺失/空串/非法值回退默认，并夹到上下界。"""
    try:
        number = float(value)
    except (TypeError, ValueError):
        number = default
    return max(low, min(high, number))


def _muse_bot(ctx: Any) -> str:
    return str(ctx.config.get("bot", "MusePromoteBot") or "MusePromoteBot").strip().lstrip("@")


# 与 config_schema 的 default 保持一致：平台表单只回显已落盘的键，缺键会让开关显示为关，
# 而后端按代码默认值运行（实测 auto_checkin 缺失时开关显示关、插件照样定时签到）。
_MUSE_DEFAULTS: dict[str, Any] = {
    "auto_checkin": True,
    "notify": True,
    "bot": "MusePromoteBot",
    "checkin_interval_hours": 4,
    "checkin_minute": 7,
    "reply_timeout": 45,
}


def _muse_materialize_defaults(ctx: Any) -> None:
    """把缺失的配置默认值落盘，保证界面开关与插件实际行为一致。"""
    missing = {key: value for key, value in _MUSE_DEFAULTS.items() if ctx.config.get(key) is None}
    if missing:
        ctx.update_config(missing)


async def _muse_send_start(ctx: Any) -> None:
    """依次尝试 user → user.raw → bot.raw，每个通道先 send 再 send_message。"""
    user = getattr(ctx, "user", None)
    candidates = (user, getattr(user, "raw", None), getattr(getattr(ctx, "bot", None), "raw", None))
    seen: set[int] = set()
    last_error: Exception | None = None
    for client in candidates:
        if client is None or id(client) in seen:
            continue
        seen.add(id(client))
        for name in ("send", "send_message"):
            send = getattr(client, name, None)
            if not callable(send):
                continue
            try:
                await send(f"@{_muse_bot(ctx)}", "/start")
                return
            except Exception as exc:  # 平台发送通道异常：保留原因并尝试下一个受支持通道
                last_error = exc
                ctx.log.warning("Muse /start 通道 %s 失败：%r", name, exc)
    raise RuntimeError(f"发送 /start 失败：{last_error or '无可用发送通道'}")


def _muse_spawn(ctx: Any, coro: Coroutine[Any, Any, None], name: str) -> None:
    task = ctx.create_task(coro, name=name)
    _background_tasks.add(task)
    task.add_done_callback(_background_tasks.discard)


async def _muse_finish(ctx: Any, result: dict[str, Any]) -> None:
    """先落盘完成状态和历史，再回填表单与通知；调用方持有状态锁。"""
    state = await ctx.kv.get("state", {})
    if state.get("phase") == "await_result" and not _muse_already(result["message"]):
        if hasattr(ctx, "record_activity"):
            ctx.record_activity(success=bool(result["ok"]))
    now = datetime.now()
    stamp = now.strftime("%Y-%m-%d %H:%M:%S")
    await ctx.kv.set("state", {})
    if result["ok"]:
        await ctx.kv.set("done", {"date": now.strftime("%Y-%m-%d"), "result": result})
    history = await ctx.kv.get("history", [])
    if not isinstance(history, list):
        history = []
    history = [*history, {"time": stamp, "ok": result["ok"], "message": result["message"]}][-30:]
    await ctx.kv.set("history", history)
    display = f"{stamp} · {result['message']}"
    ctx.update_config(
        {
            "last_result": display,
            "checkin_history": "\n\n".join(f"{item['time']} · {item['message']}" for item in reversed(history[-10:])),
        }
    )
    ctx.log.info("Muse 签到：%s", display)
    if ctx.config.get("notify", True):
        try:
            # 结果跨消息回调到达；按钮业务已上报，结果通知不再计数。
            await ctx.notify(display, level=result["level"], category="Muse 签到", count_activity=False)
        except Exception as exc:  # 通知失败不能撤销已经持久化的签到结果
            ctx.log.warning("Muse 签到结果通知失败：%r", exc)


async def _muse_timeout(ctx: Any, ts: str) -> None:
    await asyncio.sleep(_muse_number(ctx.config.get("reply_timeout"), 45, 0, 600))
    if _run_lock is None:
        return
    async with _run_lock:
        state = await ctx.kv.get("state", {})
        if state.get("ts") == ts and state.get("phase") in ("await_menu", "await_result"):
            await _muse_finish(ctx, {"ok": False, "message": "等待机器人响应超时", "level": "error"})


async def _start_checkin(ctx: Any, source: str) -> None:
    """发起签到；手动可越过当日完成标记，任何来源都不得并发启动。"""
    if _run_lock is None or _run_lock.locked():
        return
    async with _run_lock:
        if (await ctx.kv.get("state", {})).get("phase") in ("await_menu", "await_result"):
            return
        done = await ctx.kv.get("done", {})
        if source != "手动" and done.get("date") == datetime.now().strftime("%Y-%m-%d"):
            ctx.log.info("Muse 今日已完成签到，跳过%s任务", source)
            return
        ts = datetime.now().isoformat(timespec="microseconds")
        await ctx.kv.set("state", {"phase": "await_menu", "ts": ts, "source": source})
        try:
            await _muse_send_start(ctx)
        except Exception as exc:  # 发送失败收敛到可见结果，下一档定时可以重新发起
            await _muse_finish(ctx, {"ok": False, "message": str(exc), "level": "error"})
            return
        ctx.log.info("Muse %s签到已发送 /start", source)
        _muse_spawn(ctx, _muse_timeout(ctx, ts), "Muse 签到超时守卫")


def _muse_message(ctx: Any, args: tuple[Any, ...], kwargs: dict[str, Any]) -> Any | None:
    """提取两类运行时消息，严格限定私聊与配置机器人。"""
    event = (
        (args[1] if len(args) >= 2 else args[0])
        if args
        else (kwargs.get("event") or kwargs.get("message") or kwargs.get("update"))
    )
    if event is None or getattr(event, "is_private", None) is False:
        return None
    nested = getattr(event, "message", None)
    message = nested if nested is not None and not isinstance(nested, str) else event
    chat_type = str(getattr(getattr(message, "chat", None), "type", "") or "")
    if chat_type and chat_type.casefold() not in ("private", "chattype.private"):
        return None
    if getattr(event, "is_private", None) is not True and not chat_type:
        return None
    sender = getattr(message, "sender", None) or getattr(event, "sender", None) or getattr(message, "from_user", None)
    username = str(getattr(sender, "username", "") or "").lstrip("@").casefold()
    sender_id = getattr(message, "sender_id", None) or getattr(event, "sender_id", None) or getattr(sender, "id", None)
    configured = _muse_bot(ctx).casefold()
    if username == configured or (configured == "musepromotebot" and sender_id == 9252411556):
        return message
    return None


async def setup(ctx: Any) -> None:
    """注册裸消息回调、手动操作和每日分档 cron。"""
    global _run_lock
    _run_lock = asyncio.Lock()
    await ctx.kv.set("state", {})  # 热重载后的旧会话无法续接，完成标记和历史保留
    _muse_materialize_defaults(ctx)

    @ctx.on_message()
    async def _on_muse_message(*args: Any, **kwargs: Any) -> None:
        await _muse_handle(args, kwargs)

    # 实测：点击「每日签到」后 bot 原地编辑该消息，必须同时监听编辑事件才能拿到结果。
    @ctx.on_edited_message()
    async def _on_muse_edited(*args: Any, **kwargs: Any) -> None:
        await _muse_handle(args, kwargs)

    async def _muse_handle(args: tuple[Any, ...], kwargs: dict[str, Any]) -> None:
        message = _muse_message(ctx, args, kwargs)
        if message is None or _run_lock is None:
            return
        cell: tuple[int, int] | None = None
        async with _run_lock:
            state = await ctx.kv.get("state", {})
            phase = state.get("phase", "")
            buttons = _muse_buttons(message)
            text = str(getattr(message, "text", None) or getattr(message, "message", "") or "").strip()
            if phase == "await_menu":
                cell = next(
                    (
                        (r, c)
                        for r, row in enumerate(buttons)
                        for c, label in enumerate(row)
                        if "每日签到" in label or "daily check-in" in label.casefold()
                    ),
                    None,
                )
                if cell is not None:
                    await ctx.kv.set("state", {**state, "phase": "await_result"})
            if cell is None:
                result = _muse_result(text, buttons, phase)
                if result is not None:
                    await _muse_finish(ctx, result)
                return
        # 网络点击不能持有状态锁，否则看门狗和即时到达的结果都无法推进。
        try:
            async with asyncio.timeout(10):
                await _muse_click(message, *cell)
        except Exception as exc:
            ctx.log.error("Muse 签到按钮点击失败：%r", exc)
            if _run_lock is not None:
                async with _run_lock:
                    current = await ctx.kv.get("state", {})
                    if current.get("ts") == state.get("ts") and current.get("phase") == "await_result":
                        await _muse_finish(ctx, {"ok": False, "message": f"点击每日签到失败：{exc}", "level": "error"})

    @ctx.action("run_now")
    async def _muse_run_now() -> dict[str, Any]:
        active = (await ctx.kv.get("state", {})).get("phase") in ("await_menu", "await_result")
        if (_run_lock and _run_lock.locked()) or active:
            return {"ok": True, "message": "签到任务已在后台运行，请查看运行日志"}
        _muse_spawn(ctx, _start_checkin(ctx, "手动"), "Muse 手动签到")
        return {"ok": True, "message": "签到已在后台开始，请查看运行日志"}

    async def _muse_tick() -> None:
        if ctx.config.get("auto_checkin", True):
            await _start_checkin(ctx, "定时")

    if ctx.config.get("auto_checkin", True):
        interval = int(_muse_number(ctx.config.get("checkin_interval_hours"), 4, 1, 12))
        minute = int(_muse_number(ctx.config.get("checkin_minute"), 7, 0, 59))

        def _make_tick() -> Any:
            """生成自动签到调度的零参回调。"""

            async def _tick() -> None:
                await _muse_tick()

            return _tick

        ctx.schedule_cron("Muse 自动签到", _make_tick(), hour=f"*/{interval}", minute=minute)
        ctx.log.info("已注册 Muse 自动签到：从零点起每 %s 小时的第 %s 分", interval, minute)


async def teardown(ctx: Any) -> None:
    """取消并等待托管后台任务，清理会话及内存锁，保留完成记录。"""
    global _run_lock
    tasks = list(_background_tasks)
    for task in tasks:
        task.cancel()
    if tasks:
        await asyncio.gather(*tasks, return_exceptions=True)
    _background_tasks.clear()
    _run_lock = None
    await ctx.kv.set("state", {})
    ctx.log.info("Muse 自动签到插件已停用")
