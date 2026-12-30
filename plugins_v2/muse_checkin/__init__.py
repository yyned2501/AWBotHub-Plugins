"""Muse 自动签到的 V2 静态声明与生命周期入口。"""

from __future__ import annotations

from typing import Any

from .core import setup as _core_setup
from .core import teardown as _core_teardown

__plugin__ = {
    "name": "Muse 自动签到",
    "id": "muse_checkin",
    "version": "1.0.5",
    "min_platform_version": "2.0.5.3",
    "author": "Yy",
    "description": "定时私聊 @MusePromoteBot 发 /start，自动点击主菜单「📅 每日签到」按钮并解析结果。",
    "changelog": (
        "v1.0.5 更新：\n"
        "- 启动时把缺失的配置默认值落盘，修复界面「启用自动签到」开关显示为关、后台却照常定时签到\n"
        "v1.0.4 更新：\n"
        "- 自动签到合并为单个业务命名 cron，保留从零点起每 N 小时的触发时刻与每日幂等\n"
        "v1.0.3 更新：\n"
        "- 支持英文菜单（📅 Daily Check-in）与英文结果文案，修复 bot 切英文后一直超时\n"
        "v1.0.2 更新：\n"
        "- 适配平台 2.0.5.3：实际签到按钮结果单独上报，已签到和结果通知不计数\n"
        "- /start 消息由平台自动统计，不额外手工上报\n"
        "v1.0.0 更新：\n"
        "- 新增 Muse 自动签到：定时私聊 @MusePromoteBot 发 /start，"
        "自动点击主菜单「📅 每日签到」按钮并解析结果\n"
        "v1.0.1 更新：\n"
        "- 同时监听消息编辑事件（点签到后 bot 原地改写该消息），修复结果丢失导致超时\n"
        "- 菜单阶段容忍机器人直接回「今天已经签到过了」\n"
        "- 数值配置容错与每档 cron 独立回调"
    ),
    "icon": "https://raw.githubusercontent.com/yyned2501/AWBotHub-Plugins/main/icons/muse_checkin.svg",
    "tags": ["自动签到", "Muse", "Telegram 机器人", "定时任务"],
    "scope": "user",
    "default_enabled": False,
    "plugin_api_version": 2,
    "config_schema": {
        "auto_checkin": {
            "type": "boolean",
            "default": True,
            "label": "启用自动签到",
            "section": "功能开关",
        },
        "notify": {
            "type": "boolean",
            "default": True,
            "label": "推送签到结果",
            "section": "功能开关",
        },
        "bot": {
            "type": "string",
            "default": "MusePromoteBot",
            "label": "机器人用户名",
            "help": "不带 @；默认 MusePromoteBot",
            "section": "功能开关",
        },
        "checkin_interval_hours": {
            "type": "slider",
            "min": 1,
            "max": 12,
            "step": 1,
            "default": 4,
            "label": "重试间隔（小时）",
            "help": "每天从 0 点起每 N 小时重试一次；今日已成功自动跳过",
            "section": "定时",
        },
        "checkin_minute": {
            "type": "slider",
            "min": 0,
            "max": 59,
            "step": 1,
            "default": 7,
            "label": "触发分钟",
            "section": "定时",
        },
        "reply_timeout": {
            "type": "slider",
            "min": 10,
            "max": 120,
            "step": 1,
            "default": 45,
            "label": "等待回复超时（秒）",
            "section": "定时",
        },
        "run_now": {
            "type": "action",
            "label": "立即签到",
            "action": "run_now",
            "section": "操作",
        },
        "last_result": {
            "type": "info",
            "default": "尚未运行",
            "label": "最近结果",
            "section": "运行状态",
        },
        "checkin_history": {
            "type": "info",
            "default": "暂无记录",
            "label": "最近签到记录",
            "section": "运行状态",
        },
    },
}


async def setup(ctx: Any) -> None:
    """转发平台初始化。"""
    await _core_setup(ctx)


async def teardown(ctx: Any) -> None:
    """转发平台卸载。"""
    await _core_teardown(ctx)
