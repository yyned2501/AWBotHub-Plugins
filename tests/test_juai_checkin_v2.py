from __future__ import annotations

import asyncio
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, Mock

import httpx
import pytest

from plugins_v2.juai_checkin import __plugin__, core


class _Storage:
    def __init__(self, values: dict[str, Any] | None = None) -> None:
        self.values = dict(values or {})

    async def items(self) -> list[tuple[str, Any]]:
        return list(self.values.items())

    async def set(self, key: str, value: Any) -> None:
        self.values[key] = value


class _Log:
    def info(self, *args: Any) -> None:
        pass


class _Ctx:
    def __init__(self, config: dict[str, Any] | None = None, stored: dict[str, Any] | None = None) -> None:
        self.config = config or {}
        self.storage = _Storage(stored)
        self.log = _Log()
        self.actions: dict[str, Any] = {}
        self.schedules: list[dict[str, Any]] = []
        self.tasks: list[asyncio.Task[Any]] = []

    def action(self, name: str) -> Any:
        def register(callback: Any) -> Any:
            self.actions[name] = callback
            return callback

        return register

    def create_task(self, awaitable: Any, *, name: str, **kwargs: Any) -> asyncio.Task[Any]:
        task = asyncio.create_task(awaitable, name=name)
        self.tasks.append(task)
        return task

    def schedule_cron(self, name: str, callback: Any, *, hour: int | str, minute: int) -> None:
        self.schedules.append({"name": name, "callback": callback, "hour": hour, "minute": minute})


def test_v2_metadata_keeps_schema_configuration() -> None:
    assert __plugin__["plugin_api_version"] == 2
    assert __plugin__["resources"]["max_background_tasks"] == 8
    assert __plugin__["scope"] == "standalone"
    assert "render_mode" not in __plugin__
    assert __plugin__["requirements"] == ["httpx>=0.27", "beautifulsoup4>=4.12"]
    assert __plugin__["config_schema"]["accounts"]["fields"]["password"]["type"] == "password"
    assert __plugin__["version"] == "2.0.8"
    assert __plugin__["min_platform_version"] == "2.0.5.3"
    assert __plugin__["changelog"].startswith("v2.0.8 更新：\n")
    assert "v2.0.6 更新：\n- 换算系数固定为 500000/USD，不再请求 /api/status" in __plugin__["changelog"]
    assert "v2.0.5 更新：\n- 改用 access token 认证并复用平台代理" in __plugin__["changelog"]


@pytest.mark.parametrize("interval", range(1, 13))
async def test_setup_loads_storage_and_registers_native_cron(interval: int) -> None:
    ctx = _Ctx(
        {"auto_checkin": True, "checkin_interval_hours": interval, "checkin_minute": 7},
        {core.HISTORY_KEY: [{"time": "stored"}]},
    )

    await core.setup(ctx)

    assert core._stored(core.HISTORY_KEY) == [{"time": "stored"}]
    assert "run_now" in ctx.actions
    assert [(item["name"], item["hour"], item["minute"]) for item in ctx.schedules] == [
        ("JUAI 自动签到", f"*/{interval}", 7)
    ]
    await core.teardown(ctx)


async def test_auto_checkin_disabled_has_no_cron() -> None:
    ctx = _Ctx({"auto_checkin": False})
    await core.setup(ctx)
    assert ctx.schedules == []
    assert "run_now" in ctx.actions
    await core.teardown(ctx)


async def test_persist_uses_managed_storage_task() -> None:
    ctx = _Ctx()
    await core.setup(ctx)

    core._save_done_emails(ctx, "2026-09-14", {"User@Example.com"})
    await asyncio.gather(*ctx.tasks)

    assert ctx.storage.values[core.DONE_TODAY_KEY] == {
        "date": "2026-09-14",
        "emails": ["user@example.com"],
    }
    await core.teardown(ctx)


async def test_quota_unit_is_fixed_without_status_request() -> None:
    client = AsyncMock()

    assert await core._fetch_quota_unit(client) == (500_000.0, "USD")
    client.get.assert_not_awaited()


async def test_browser_checkin_fallback_preserves_result_semantics() -> None:
    class Browser:
        async def run(self, url: str, action: Any, **kwargs: Any) -> dict[str, Any]:
            assert url == core.BASE_URL
            assert kwargs["cookies"] == "session=token"
            return {
                "status": {
                    "success": True,
                    "data": {"enabled": True, "stats": {"checked_in_today": True, "total_checkins": 8}},
                },
                "checkin": None,
                "self": {"success": True, "data": {"quota": 1_000_000}},
                "quota": {"success": True, "data": {"quota_per_unit": 500_000, "quota_display_type": "USD"}},
            }

    ctx = _Ctx()
    ctx.browser = Browser()

    result = await core._checkin_with_browser(ctx, {"cookie": "session=token", "user_id": "42"})

    assert result == {
        "ok": True,
        "already": True,
        "message": "今日已签到，累计签到 8 次 · 剩余 $2.00",
        "balance": 1_000_000,
        "per_unit": 500_000.0,
        "display_type": "USD",
    }


async def test_cached_token_reuses_probe_status(monkeypatch: pytest.MonkeyPatch) -> None:
    session = {"token": "fake-access-token", "cookie": "session=fake", "user_id": "42"}
    status = {"success": True, "data": {"stats": {"checked_in_today": True}}}
    ctx = _Ctx(stored={core.SESSION_KEY: {"user@example.com": session}})
    ctx.browser = SimpleNamespace(run=AsyncMock())
    client = AsyncMock()
    client.__aenter__.return_value = client
    client.get.return_value = httpx.Response(200, json=status)
    factory = Mock(return_value=client)
    monkeypatch.setattr(core, "_juai_client", factory)
    await core.setup(ctx)
    try:
        assert await core._ensure_session(ctx, "user@example.com", "unused") == (session, status)
        factory.assert_called_once_with(ctx, {"New-Api-User": "42", "Authorization": "fake-access-token"})
        client.get.assert_awaited_once_with("/api/user/checkin")
        ctx.browser.run.assert_not_awaited()
    finally:
        await core.teardown(ctx)


async def test_token_probe_network_failure_does_not_login(monkeypatch: pytest.MonkeyPatch) -> None:
    ctx = _Ctx(stored={core.SESSION_KEY: {"u@example.com": {"token": "fake", "user_id": "42"}}})
    ctx.browser = SimpleNamespace(run=AsyncMock())
    client = AsyncMock()
    client.__aenter__.return_value = client
    client.get.side_effect = httpx.ConnectTimeout("network")
    monkeypatch.setattr(core, "_juai_client", Mock(return_value=client))
    await core.setup(ctx)
    try:
        with pytest.raises(core._CredentialNetworkError, match="ConnectTimeout"):
            await core._ensure_session(ctx, "u@example.com", "unused")
        ctx.browser.run.assert_not_awaited()
    finally:
        await core.teardown(ctx)


@pytest.mark.parametrize("fallback", [False, True])
async def test_run_reports_accounts_once_and_summary_never_counts(
    fallback: bool, monkeypatch: pytest.MonkeyPatch
) -> None:
    ctx = _Ctx({"accounts": [{"email": f"u{i}@example.com", "password": "fake"} for i in range(3)]})
    ctx.log = Mock()
    ctx.notify = AsyncMock()
    ctx.update_config = Mock()
    ctx.record_activity = Mock()
    ctx.browser = SimpleNamespace(
        run=AsyncMock(return_value={"status": {"success": True}, "checkin": {"success": True}})
    )
    statuses = [{"success": True, "data": {"stats": {"checked_in_today": i == 0}}} for i in range(3)]
    monkeypatch.setattr(
        core,
        "_ensure_session",
        AsyncMock(
            side_effect=[
                ({"token": "fake", "cookie": "session=fake", "user_id": str(i)}, statuses[i]) for i in range(3)
            ]
        ),
    )

    def transport(request: httpx.Request) -> httpx.Response:
        assert request.url.path != "/api/status"
        assert request.headers["Authorization"] == "fake"
        assert "Cookie" not in request.headers
        if request.method == "POST":
            if fallback and request.headers["New-Api-User"] == "1":
                raise httpx.ReadTimeout("network", request=request)
            return httpx.Response(200, json={"success": request.headers["New-Api-User"] == "1"})
        assert request.url.path == "/api/user/self"
        return httpx.Response(200, json={"success": True, "data": {"quota": 500_000}})

    monkeypatch.setattr(
        core,
        "_juai_client",
        lambda _ctx, headers: httpx.AsyncClient(
            base_url=core.BASE_URL, headers=headers, transport=httpx.MockTransport(transport)
        ),
    )
    await core.setup(ctx)
    try:
        result = await core._run(ctx, "测试")
        assert result["partial"] is True
        assert len(result["accounts"]) == 3
        assert [call.kwargs["success"] for call in ctx.record_activity.call_args_list] == (
            [False, False] if fallback else [True, False]
        )
        assert result["accounts"][0]["already"] is True
        ctx.notify.assert_awaited_once_with(
            result["message"], level="warning", category="JUAI 签到", count_activity=False
        )
        assert ctx.browser.run.await_count == int(fallback)
        assert "账号剩余额度合计：$" in result["message"]
    finally:
        await core.teardown(ctx)


async def test_empty_run_and_completed_schedule_never_count(monkeypatch: pytest.MonkeyPatch) -> None:
    ctx = _Ctx()
    ctx.notify = AsyncMock()
    ctx.update_config = Mock()
    ctx.record_activity = Mock()
    ensure_session = AsyncMock()
    monkeypatch.setattr(core, "_ensure_session", ensure_session)
    await core.setup(ctx)
    try:
        assert (await core._run(ctx, "测试"))["ok"] is False
        ctx.config["accounts"] = [{"email": "u@example.com", "password": "fake"}]
        core._save_done_emails(ctx, core._today_key(), {"u@example.com"})
        await core._scheduled_tick(ctx)
        ensure_session.assert_not_awaited()
        ctx.record_activity.assert_not_called()
        assert ctx.notify.await_args.kwargs["count_activity"] is False
    finally:
        await core.teardown(ctx)
