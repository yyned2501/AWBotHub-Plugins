# -*- coding: utf-8 -*-
# 天空游戏 · 十点半：hdsky 门户十点半自动参与
#
# 契约来源：GET /api/portal/tenhalf 实测（2026-08-17）；POST /action、/start
# 来自门户前端 portal-games.js（v20260806-19）源码，尚未实测——因此响应防御性解析、
# 失败收敛为日志 + 一次性通知，可配合全局设置的门户调试记录（hdsky_debug）核对实际请求。
#
# 牌局流程：signup(报名下注) → dealer_draw(庄家抓牌) → player_draw(玩家抓牌) → settled
# 规则：目标 10.5 点，超点爆牌，点数大于庄家即赢、赢面扣 1% 抽水；
# 开庄需备本局上限 10 倍本金且庄家不领游戏掉落。自动开庄默认关；无人开局达等待时间且
# 掉落未满才开庄，失败退避 60 秒。庄家仅按门户动作抓牌；平局庄家赢、五小赢 ×5。
# 庄家位用全局庄家画像代理对手，单玩家 EV 足够（N × 单玩家 EV 不改变最优动作）；
# 不做多玩家联合 EV、玩家画像或余额预检，不改玩家位原行为及掉落守卫语义。
# 开庄及庄家抓牌过程只记日志，失败按通知开关告警；自己的庄家局不写画像，按 dealerDelta 入账。
# 庄家空桌活跃期间清掉空闲计时，结束后的首次空闲轮询重新计时；重开仍等待配置的空闲秒数。
# 倍数机制（2026-08-18 实测）：结算文案带 ×N 倍数（如「下注 100 ×5」）——
# 「玩家/庄家 5 小」（5 张不爆）×5 坐实；爆牌/输局也出现过 ×2/×5，
# 推测倍数由手牌张数成就驱动且全桌适用（具体规则待更多样本确认）。
# 倍数放大了爆牌代价：线上输局 61% 是爆牌，其中五小倍数局一次输 5 倍下注。
#
# 每轮轮询决策链：
#   lastResult 出现新局 → 结算入账：通知 + 累计/当日战绩 + 庄家画像（按 roundId 去重）
#   signup 且可加入 → 按配置下注额报名（夹在门户最小下注与单桌人均上限之间）
#   「指定庄家」名单只在掉落配额满时收窄报名（v1.27.0）：配额未满时来者不拒（掉落才是
#   主要收益，多一局是一份）；满了之后领不到掉落，只打名单里值得用银元去打的庄家，
#   名单为空则满了就不再新报名。勾选「指定庄家始终生效」（tenhalf_dealer_always）则
#   回到 v1.24.0 专打语义：无论配额满不满都只打名单里的庄家。
# 推送策略：全程不推送（v1.28.5 停结算推送、v1.29.0 停报名推送），报名/决策/结算只记运行日志；
#   tenhalf_notify 只管报名失败、开庄失败与轮询异常告警
#   结算后若有本局决策轨迹，用平台 AI 在群聊总结「心路历程」（v1.23.15 起、v1.23.16 抽成
#   games/ai_review.py 通用模块）：赢了炫决策、输了吐槽庄家运气好（带庄家简称）；
#   prompt 只喂动作序列与输赢，绝不含 EV 数值；平台无 AI/失败静默跳过，不阻塞结算
#   player_draw 且轮到我方（已报名、未出局）：
#     庄家已爆（total>10.5 实锤；bust 字段轮询时不可见，v1.23.13）→ 停牌即赢
#     庄家点数可见 → 点质量分布进 EV；庄家 5 张 → 画像 EV 递推 + 首手认输门控
#     （v1.23.14：认输只在首手 0 张可选，停牌 EV ≤ -1 才认输止损；要牌奖惩按
#     条件分布加权：庄家五小必输×5——爆损 5-4p、五小互碰也输得 10p-5）
#     庄家画像样本足够 → EV 决策：停牌 EV（画像点数分布 + 爆率）对比要牌 EV
#     （52 张先验递推，含五小 ×5 收益与爆牌损失），择优（v1.21.0）——
#     全程 EV 决策，不再用点数阈值停牌（v1.23.7）；4 张时差一张成五小，
#     EV 递推自然包含（如 8.5 点 4 张：1/2/JQK 共 20 张可成五小 ×5）
#     画像不足 → 退 v1.20.0 阈值逻辑（画像推导阈值受爆牌红线 6.5 夹取）
#   fold（认输）是庄家 5 张时的止损通道（v1.23.14 用户实测）：只在首手（我方 0 张
#   未拿牌）可选——拿了牌就只有拿牌/停牌；停牌 EV ≤ -1（不优于认输 -1）才认输，
#   否则在拿牌/停牌间择优。
#   庄家 5 张≠五小已定（v1.23.13）：他可能继续补牌爆掉，停牌 EV 按「5张」桶条件分布
#   （爆×+0.99/五小×-5）算，五小概率大（爆率≤3/10）时停牌 EV ≤ -1 即首手认输止损
#   每次提交的动作记入本局决策轨迹（点数/手牌/拿牌EV/停牌EV/认输EV），结算推送时
#   每条决策单独一行展示（半角括号，动作在首；v1.23.7）
#
# 庄家画像：按庄家名统计结算点数/爆牌率（kv 持久化），并按庄家终局手牌张数分桶
# （结算只有点数没有张数，张数靠轮询观察 players[].cardCount 按 roundId 暂存配对）。
# 停牌阈值优先用「当前庄家张数」对应分桶（样本≥3），其次聚合画像（样本≥8）——
# 平局算输，目标需压过庄家均点；庄家爆率高则低点数即可停牌（赌庄家爆）。
# 点数样本按「最近 N 局有序窗口」归档（v1.25.0，上限可配 tenhalf_dealer_keep）：每庄家一条
# recent 总窗口 + 每种终局手牌张数各一条 recent_cards[c] 子窗口（v1.26.0，各留最近 N 局），
# 聚合 rounds/busts/counts 由 recent 派生、各张数桶由自己的子窗口派生——两个视图各自内部
# 一致（恒等「局数 = 爆数 + Σ点数 + 未详」在两个视图里都成立），桶的样本深度不再被总窗口
# 稀释（1 张打到 200 局也不会挤掉 5 张的旧样本）。庄家风格会变，只留近期样本避免长期失真；
# 旧版全量计数（v1.23.20）/单层窗口（v1.25.0）下次写入自动迁移。无牌面详情的局计「未详」。
# v1.20.0 起画像阈值夹在 4～6.5（爆牌红线）：追庄家均点到 7+ 的爆牌代价
# （>50% 爆率 × 倍数惩罚）大于压点收益，早停赌庄家自爆期望更优。
#
# 牌堆先验（未实测，按十点半系惯例）：标准 52 张，A=1、2-10 按面值、J/Q/K=0.5（12 张），
# 仅用于爆牌概率与反败牌数估算，供决策与通知展示。

from __future__ import annotations

import datetime
import json
import math
import re
from time import monotonic, time

from . import ai_review, drop_guard, hdsky_auth, ticker
from .hdsky import HdskyClient, _business_post, request_key, resolve_proxy

_TARGET = 10.5
_STATE_PATH = "/api/portal/tenhalf"
_ACTION_PATH = "/api/portal/tenhalf/action"
_START_PATH = "/api/portal/tenhalf/start"

# 牌堆先验：J/Q/K=0.5 共 12 张，A-10 各 4 张
_DECK = [0.5] * 12 + [float(v) for v in range(1, 11) for _ in range(4)]

_STATS_KEY = "tenhalf:stats"
# 已入账局号底账（最近 N 个）：同一局结算只入账一次。lastResult 滞后一局、
# 重载后标记丢失或 history 回扫都会重复送达同一局，按局号持久去重（v1.31.9）。
_SETTLED_ROUNDS_KEY = "tenhalf:settled_rounds"
_SETTLED_ROUNDS_CAP = 64
_DEALERS_KEY = "tenhalf:dealers"
_LAST_ROUND_KEY = "tenhalf:last_round"
_LAST_ACTION_KEY = "tenhalf:last_action"
_JOIN_FAIL_KEY = "tenhalf:join_fail_round"
# 最近一次报名成功的局号：停牌后若活跃局已翻篇而结算没被 lastResult 抓到
# （快速局 settled 窗口短于轮询间隔），按它去 history[] 补扫结算。
_JOINED_ROUND_KEY = "tenhalf:joined_round"
_IDLE_SINCE_KEY = "tenhalf:idle_since"
_DEALER_ROUND_KEY = "tenhalf:dealer_round"
_LAST_DEALER_ROUND_KEY = "tenhalf:last_dealer_round"
_DEALER_EMPTY_KEY = "tenhalf:dealer_empty"
_LAST_OTHER_ROUND_KEY = "tenhalf:last_other_round"  # 只用于连续空桌计数，不参与结算去重
_DEALER_PLAYERS_SEEN_KEY = "tenhalf:dealer_players_seen"
_DEALER_EMPTY_LIMIT_LOG_KEY = "tenhalf:dealer_empty_limit_log"
_DEALER_START_FAIL_KEY = "tenhalf:dealer_start_fail"
_DEALER_START_BACKOFF = 60
# history 补扫只看最近几条（漏掉的总是紧邻的上一局，不用全量扫）
_HISTORY_SCAN_CAP = 10
# 庄家手牌张数暂存：结算里只有点数没有张数，轮询时按 roundId 记观察到的最大张数，
# 结算时配对计入「按张数分桶」的画像（只增不减，最大值即终局张数）。
_DEALER_CARDS_KEY = "tenhalf:dealer_cards"
_CARDS_STASH_CAP = 30
# 本局决策轨迹暂存：每次要牌/停牌/认输提交成功后记一条（点数/手牌/动作/拿牌EV/停牌EV/认输EV），
# 结算时取出让平台 AI 生成群聊点评（游戏本身不推送，v1.29.0 起报名与结算均静默）。
_DECISION_LOG_KEY = "tenhalf:decision_log"
_DECISION_LOG_CAP = 30
_ACTION_LABELS = {"hit": "要牌", "stand": "停牌", "fold": "认输"}
# 庄家画像样本门槛：不足不采信，退阈值/配置逻辑（按张数桶样本更稀，门槛放低）
_MIN_DEALER_SAMPLES = 8
_MIN_CARD_SAMPLES = 3
# v1.23.20：点数样本由「最近 60 条滑动窗口」改为全量计数（counts）——旧窗口与
# rounds 全量累计口径不一致（线上实例「144 局 vs 明细 60」）；旧 totals 数据在
# 画像下次写入时自动迁移为 counts（见 _counts_of）
# v1.25.0：进一步改为「最近 N 局有序窗口」——庄家风格会变，长期全量累积会让画像
# 失真；每庄家存一条 recent 有序样本序列（上限 tenhalf_dealer_keep），rounds/busts/
# counts/分桶全由 recent 派生（口径单一、恒等天然成立）；旧 counts 下次写入自动展开为窗口代表。
# v1.26.0：张数桶改用自己的一条窗口 recent_cards[str(张数)]（同样上限 N 局）——旧格式桶
# 是总窗口的子集，罕见张数（如 5 张）在总窗口里只剩几条、桶画像长期样本不足；拆开后
# 每种张数各自留满 N 局，聚合视图仍源自 recent（保持真实频率权重）。
_DEALER_KEEP_DEFAULT = 100  # 每庄家（及各张数桶）保留的最近样本数（窗口上限，可配 tenhalf_dealer_keep）
_BUST_KEY = "__bust__"  # 迁移用伪档：旧格式爆牌数单存 entry["busts"]（不在 counts 内），等比抽样时并入
# 五小（5 张不爆）直接赢，倍数 ×5（2026-08-18 实测坐实）；EV 递推的收益项
_FIVE_SMALL_MULT = 5.0
# 赢 1 单位下注的净收益 0.99（扣 1% 抽水，与线上「赢 +99」口径一致）
_WIN_NET = 0.99
# 画像推导阈值的夹取范围：爆率再高也至少 4 点；上限 6.5 是爆牌红线（v1.20.0）——
# 7 点要牌爆率 >50%，且线上 61% 输局是爆牌（含五小倍数放大），早停赌庄家自爆
# 的期望全面优于追高点数（模拟：高爆庄家阈值 6 EV +0.10 vs 阈值 8 -0.16）。
_THRESHOLD_MIN = 4.0
_THRESHOLD_MAX = 6.5
# 爆率对阈值的让利系数：每 10% 爆率可少要 0.4 点（赌庄家爆）；
# 爆率 ≥37.5% 时即压到红线下限 6.5（旧系数 6.0 在均值 9 的庄家上推出 9.5，追牌爆率 68%）
_BUST_RATE_DISCOUNT = 4.0
_NUMBER_RE = re.compile(r"\d+(?:\.\d+)?")
# 庄家状态文本只信「数字+点」形式（如「9.5点」），避免把无关数字误当点数
_POINT_RE = re.compile(r"(\d+(?:\.\d+)?)\s*点")


def _hand_text(cards: object) -> str:
    """手牌显示文本（如「6♣ 3♣」）；格式未知的牌面元素忽略，空手牌返回空串。"""
    if not isinstance(cards, list) or not cards:
        return ""
    parts = []
    for c in cards:
        if isinstance(c, str) and c.strip():
            parts.append(c.strip())
        elif isinstance(c, dict):
            v = c.get("value") or c.get("symbol") or c.get("card") or ""
            if isinstance(v, (str, int, float)) and str(v).strip():
                parts.append(str(v).strip())
    return " ".join(parts)


def _decide_text(
    total: float,
    cards: object,
    action: str | None,
    ev_hit: float | None,
    ev_stand: float | None,
    ev_fold: float | None = None,
) -> str:
    """一条决策轨迹文本：动作为首、点数与手牌居中、EV 对比收尾（半角括号）。

    庄家5张（v1.23.11 起）追加认输 EV 第三值，如「认输 0：拿牌ev(-435)>停牌ev(-81) 认输ev(-100)」。
    """
    label = _ACTION_LABELS.get(action or "", str(action or ""))
    head = f"{label} {total:g}"
    hand = _hand_text(cards)
    if hand:
        head += f"({hand})"
    if ev_hit is None or ev_stand is None:
        return head
    cmp = ">" if ev_hit > ev_stand else ("<" if ev_hit < ev_stand else "=")
    text = f"{head}：拿牌ev({ev_hit * 100:.0f}){cmp}停牌ev({ev_stand * 100:.0f})"
    if ev_fold is not None:
        text += f" 认输ev({ev_fold * 100:.0f})"
    return text


def _record_decision(
    ctx: object,
    rid: object,
    total: float,
    cards: object,
    action: str,
    ev_hit: float | None,
    ev_stand: float | None,
    ev_fold: float | None = None,
) -> None:
    """暂存一手决策轨迹；同局同点数同动作的重复提交由 _LAST_ACTION_KEY 去重挡住。"""
    if rid in (None, ""):
        return
    log = _load_json(ctx.kv, _DECISION_LOG_KEY)
    steps = list(log.get(str(rid)) or [])
    steps.append([total, _hand_text(cards), action, ev_hit, ev_stand, ev_fold])
    log[str(rid)] = steps
    if len(log) > _DECISION_LOG_CAP:  # 防未结算局堆积，按插入顺序裁掉最旧
        for k in list(log)[: len(log) - _DECISION_LOG_CAP]:
            log.pop(k, None)
    ctx.kv.set(_DECISION_LOG_KEY, json.dumps(log, ensure_ascii=False))


def _pop_decision_log(ctx: object, rid: object) -> list[list[object]]:
    """取出并移除某局暂存的决策轨迹；未记录返回空列表。"""
    if rid in (None, ""):
        return []
    log = _load_json(ctx.kv, _DECISION_LOG_KEY)
    steps = log.pop(str(rid), None)
    if steps is not None:
        ctx.kv.set(_DECISION_LOG_KEY, json.dumps(log, ensure_ascii=False))
    return list(steps) if isinstance(steps, list) else []


def _bust_prob(total: float) -> float:
    """下一次要牌的爆牌概率（新牌堆先验）。"""
    safe = sum(1 for v in _DECK if total + v <= _TARGET)
    return 1 - safe / len(_DECK)


def _parse_total(text: object) -> float | None:
    """从 handLabel 等结算文本抠数字点数，解析不出返回 None。"""
    m = _NUMBER_RE.search(str(text or ""))
    return float(m.group(0)) if m else None


def _join_amount(cfg: dict, game: dict, limits: dict) -> int:
    """报名下注额：配置值夹在门户最小下注与本桌单人上限之间。"""
    bet = int(cfg.get("tenhalf_bet_amount", 100) or 100)
    lo = int(limits.get("minAmount", 100) or 100)
    hi = int(game.get("amount") or limits.get("maxAmount") or 10000)
    return max(lo, min(bet, hi))


def _decide(
    total: float,
    actions: list[str],
    dealer_bust: bool,
    dealer_total: float | None,
    threshold: float,
) -> tuple[str | None, str]:
    """要牌/停牌决策，返回 (action, reason)；action 为 None 表示本轮不动作。"""
    can_hit = "hit" in actions
    can_stand = "stand" in actions
    if not can_hit and not can_stand:
        return None, "门户未开放 hit/stand"
    if dealer_bust:
        if can_stand:
            return "stand", "庄家已爆牌，停牌即赢"
        return None, "庄家已爆牌但未开放停牌"
    if dealer_total is not None:
        if total > dealer_total:
            if can_stand:
                return "stand", f"点数 {total:g} 已超庄家 {dealer_total:g}"
            return None, "已领先庄家但未开放停牌"
        if can_hit:
            window = sum(1 for v in _DECK if dealer_total < total + v <= _TARGET)
            bust = sum(1 for v in _DECK if total + v > _TARGET)
            if window > bust:
                return "hit", f"落后庄家 {dealer_total:g}，反败牌数 {window} > 爆牌数 {bust}"
        if can_stand:
            return "stand", f"落后庄家 {dealer_total:g} 但要牌无反败优势，停牌"
        return None, "要牌无反败优势但未开放停牌"
    if total >= threshold:
        if can_stand:
            return "stand", f"点数 {total:g} ≥ 阈值 {threshold:g}，停牌（爆牌概率 {_bust_prob(total):.0%}）"
        return None, "达到阈值但未开放停牌"
    if not can_hit:
        if can_stand:
            return "stand", "未开放要牌，停牌"
        return None, "要牌/停牌均未开放"
    return "hit", f"点数 {total:g} < 阈值 {threshold:g}，爆牌概率 {_bust_prob(total):.0%}"


def _stand_ev(total: float, p_bust: float, samples: list[float], as_dealer: bool = False) -> float:
    """停牌 EV（单位下注）：对手爆牌或点数更低则赢，平局算庄家赢。"""
    p_win = p_bust  # 没有点数样本时，只有对手爆牌才赢
    if samples:
        below = sum(1 for x in samples if x < total or (as_dealer and x == total))
        p_win += (1.0 - p_bust) * below / len(samples)
    if as_dealer:
        return _WIN_NET * p_win - (1.0 - p_win)
    return 2.0 * p_win - 1.0


def _five_stand_ev(
    five_small: bool,
    five_bust_p: float | None,
    total: float,
    p_bust: float,
    samples: list[float],
    as_dealer: bool = False,
) -> float:
    """庄家 5 张时的停牌 EV（v1.23.13）：决策时庄家爆否不可知，与普通对局一样按
    「5张」桶条件分布赌：P(爆)×赢 +0.99 - P(五小)×输 -5；桶无样本才保守按五小
    定局 -5（此时认输 -1 兜底）；非五小场景回归 _stand_ev。"""
    if as_dealer or not five_small:
        return _stand_ev(total, p_bust, samples, as_dealer=as_dealer)
    if five_bust_p is not None:
        return _WIN_NET * five_bust_p - _FIVE_SMALL_MULT * (1.0 - five_bust_p)
    return -_FIVE_SMALL_MULT


def _ev_play(
    total: float,
    cards: int,
    p_bust: float,
    samples: list[float],
    memo: dict,
    five_small: bool = False,
    five_bust_p: float | None = None,
    as_dealer: bool = False,
) -> float:
    """状态 (total, cards) 起最优打法的 EV（单位下注），memo 记忆化。

    状态空间小（点数为 0.5 的整数倍、张数 ≤5），递推即精确解，
    等价于无限次蒙特卡洛且零随机、可测试；要牌按 52 张先验逐张期望：
    一般场景爆牌 -1（玩家爆牌只输本金 ×1）、拿到第 5 张未爆 → 五小 +5，
    否则递推下一状态。
    five_small（庄家 5 张，v1.23.11）：停牌判负走 _five_stand_ev；要牌奖惩按
    「5张」桶条件分布加权（v1.23.14，用户实测）：庄家五小时不管拿什么都是输
    ×5（爆牌损失 5-4×five_bust_p、五小互碰也输 5 倍得 10×five_bust_p-5），
    庄家爆才恢复正常（爆 -1、五小 +5）——p=1 退化普通、p=0 退化五小定局；
    five_bust_p=None（无样本）时爆牌/五小按普通、停牌保守五小定局 -5。
    """
    if as_dealer and total > _TARGET:
        return -1.0
    key = (round(total * 2), cards, as_dealer)
    if key in memo:
        return memo[key]
    if cards >= 5:
        memo[key] = _FIVE_SMALL_MULT  # 五小直接赢 ×5
        return _FIVE_SMALL_MULT
    ev_stand = _five_stand_ev(five_small, five_bust_p, total, p_bust, samples, as_dealer=as_dealer)
    conditioned = not as_dealer and five_small and five_bust_p is not None
    ev_hit = 0.0
    for v in _DECK:
        t2 = total + v
        if t2 > _TARGET:
            if conditioned:
                # 庄家五小必输 ×5、庄家爆才正常赔 ×1（5-4×p 是 1×p + 5×(1-p) 的归并）
                ev_hit -= 5.0 - 4.0 * five_bust_p
            else:
                ev_hit -= 1.0
        elif cards + 1 >= 5:
            if conditioned:
                # 成五小：庄家爆才 +5，五小互碰庄家通吃输 ×5（10×p-5 是 5×p - 5×(1-p)）
                ev_hit += 10.0 * five_bust_p - 5.0
            else:
                ev_hit += _FIVE_SMALL_MULT
        else:
            ev_hit += _ev_play(t2, cards + 1, p_bust, samples, memo, five_small, five_bust_p, as_dealer=as_dealer)
    ev_hit /= len(_DECK)
    best = max(ev_stand, ev_hit)
    memo[key] = best
    return best


def _dealer_lookup(dealers: dict, name: str, dealer_key: str) -> dict:
    """画像 entry 查询：稳定 id 键优先，displayName 兑底（老数据/未观察到 id 的局）。"""
    if dealer_key:
        entry = dealers.get(dealer_key) or {}
        if entry:
            return entry
    return dealers.get(name) or {}


def _global_dealer_entry(dealers: dict, dealer_key: str = "", name: str | None = None) -> dict:
    """其余所有庄家的画像合计（排除本人），样本不足的新庄家用它代表（v1.23.10）。

    庄家位不传身份，全量合并作玩家分布代理；点数计数按 counts 合并（兼容旧 totals）。
    """
    merged: dict = {}
    skip = dealer_key or name
    for key, entry in dealers.items():
        if name is not None and (key == skip or key == name or (entry.get("name") or "") == name):
            continue  # 排除本人（稳定 id 键 / displayName 键 / 展示名）
        merged["rounds"] = int(merged.get("rounds", 0) or 0) + int(entry.get("rounds", 0) or 0)
        merged["busts"] = int(merged.get("busts", 0) or 0) + int(entry.get("busts", 0) or 0)
        merged["counts"] = _merge_counts(merged.get("counts"), _holder_counts(entry))
        cards = dict(merged.get("cards") or {})
        for n, bucket in (entry.get("cards") or {}).items():
            b = dict(cards.get(n) or {})
            b["rounds"] = int(b.get("rounds", 0) or 0) + int(bucket.get("rounds", 0) or 0)
            b["busts"] = int(b.get("busts", 0) or 0) + int(bucket.get("busts", 0) or 0)
            b["counts"] = _merge_counts(b.get("counts"), _holder_counts(bucket))
            cards[n] = b
        merged["cards"] = cards
    return merged


def _counts_of(holder: dict, exclude_current: int = 0) -> dict:
    """旧版 totals 样本列表 → 全量点数计数（v1.23.20）。

    旧格式点数样本只留最近 _DEALER_TOTALS_CAP 条（滑动窗口）而 rounds 全量累计，
    明细与总局数对不上（线上实例「144 局 vs 明细 60」）；迁移成按点数归档的全量
    计数（0.5～10.5 共 21 档，体积恒定无需裁剪），并把窗口裁掉/缺失牌面详情的
    局补计 unseen（rounds = busts + Σcounts + unseen 恒等）。超点脏样本仍留在
    计数里，读取端（_dealer_effective）按 >10.5 归位 busts。
    exclude_current：调用方已把当前局计入 rounds 时传 1，gap 只反映旧数据缺口。"""
    counts: dict = {}
    for v in holder.get("totals") or []:
        try:
            t = float(v)
        except (TypeError, ValueError):
            continue  # 脏样本不计（与旧 _dealer_effective 清洗一致）
        key = f"{t:g}"
        counts[key] = int(counts.get(key, 0) or 0) + 1
    gap = int(holder.get("rounds", 0) or 0) - exclude_current - int(holder.get("busts", 0) or 0)
    gap -= sum(int(c) for c in counts.values())
    if gap > 0:
        counts["unseen"] = int(counts.get("unseen", 0) or 0) + gap
    return counts


def _holder_counts(holder: dict) -> dict:
    """画像/分桶的点数计数：新格式直接取 counts，旧格式（totals 列表）动态转换。"""
    counts = holder.get("counts")
    return counts if isinstance(counts, dict) else _counts_of(holder)


def _merge_counts(a: dict, b: dict) -> dict:
    """两个点数计数 dict 求和（unseen 一并合并）。"""
    out = dict(a or {})
    for k, c in (b or {}).items():
        out[k] = int(out.get(k, 0) or 0) + int(c or 0)
    return out


def _five_bust_prob(dealers: dict, name: str, dealer_key: str) -> float | None:
    """庄家「5张」桶的条件爆率（本庄 → 全局，样本≥3）：庄家 5 张后最终爆牌的经验概率。

    v1.23.13：HDSky 庄家 5 张≠五小已定（还会继续补牌），bust 字段在轮询中几乎
    不可见（5000 条日志 0 命中），只有画像「5张」桶的 busts/rounds 能给出这个
    条件分布；无样本返回 None（决策侧保守按五小定局计）。
    """
    for src in (_dealer_lookup(dealers, name, dealer_key), _global_dealer_entry(dealers, dealer_key, name)):
        bucket = (src.get("cards") or {}).get("5") or {}
        r, b, _t = _dealer_effective(bucket)
        if r >= _MIN_CARD_SAMPLES:
            return min(1.0, b / r)
    return None


def _dealer_dist(
    dealers: dict, name: str | None, cards: int | None, dealer_key: str = ""
) -> tuple[float, list[float]] | None:
    """庄家终局分布 (爆率, 非爆点数样本)：本庄桶(≥3) → 本庄聚合(≥8) → 全局桶(≥3) → 全局聚合(≥8)。

    本庄样本不足时用其余所有庄家的画像合计；庄家位传 name=None、cards=None，仅用全局聚合。
    """
    entry = _dealer_lookup(dealers, name, dealer_key) if name is not None else {}
    if isinstance(cards, int) and cards > 0:
        bucket = (entry.get("cards") or {}).get(str(cards)) or {}
        r, b, t = _dealer_effective(bucket)
        if r >= _MIN_CARD_SAMPLES and t:
            return min(1.0, b / r), list(t)
    r, b, t = _dealer_effective(entry)
    if r >= _MIN_DEALER_SAMPLES and t:
        return min(1.0, b / r), list(t)
    g = _global_dealer_entry(dealers, dealer_key, name)
    if isinstance(cards, int) and cards > 0:
        bucket = (g.get("cards") or {}).get(str(cards)) or {}
        r, b, t = _dealer_effective(bucket)
        if r >= _MIN_CARD_SAMPLES and t:
            return min(1.0, b / r), list(t)
    r, b, t = _dealer_effective(g)
    if r >= _MIN_DEALER_SAMPLES and t:
        return min(1.0, b / r), list(t)
    return None


def _decide_ev(
    total: float,
    cards: int,
    actions: list[str],
    dealer_bust: bool,
    dealer_total: float | None,
    dist: tuple[float, list[float]],
    dealer_five_small: bool = False,
    five_bust_p: float | None = None,
    as_dealer: bool = False,
) -> tuple[str | None, str, float | None, float | None, float | None]:
    """EV 决策（v1.21.0）：停牌 EV 对要牌 EV 递推择优，返回 (action, reason, ev_hit, ev_stand, ev_fold)。

    ev_* 为各选择的单位下注期望（供结算推送决策轨迹展示）；
    非 EV 路径（庄家已爆/我方已五小/门户未开放）无 EV 数值，返回 None。
    dist 是对手终局分布；庄家点数可见时退化为点质量分布（结果确定）。
    我方做庄时平局赢、不使用对手五小条件分布。
    dealer_five_small（庄家 5 张，v1.23.11）：停牌 EV 按「5张」桶条件分布
    （P(爆)×+0.99 - P(五小)×-5，v1.23.13）算；要牌递推奖惩同样按条件分布加权
    （v1.23.14：爆牌 5-4×p、成五小 10×p-5——五小互碰庄家通吃输 ×5）。
    认输是止损通道不是常规选项（v1.23.14 用户实测）：只在首手（我方 0 张未拿牌）
    可选——拿了牌就只有拿牌/停牌；且只有停牌 EV ≤ -1（不优于认输）才认输，
    停牌 EV > -1 时在拿牌/停牌间择优；five_bust_p=None（桶无样本）时停牌保守
    按五小定局 -5（≤ -1 → 首手认输 -1 兜底）、要牌按普通。
    """
    can_hit = "hit" in actions
    can_stand = "stand" in actions
    if not can_hit and not can_stand and "fold" not in actions:
        return None, "门户未开放任何动作", None, None, None
    if as_dealer and total > _TARGET:
        return None, "我方庄家已爆牌", None, None, None
    if dealer_bust:
        if can_stand:
            return "stand", "庄家已爆牌，停牌即赢", None, None, None
        return None, "庄家已爆牌但未开放停牌", None, None, None
    if cards >= 5:
        if can_stand:
            return "stand", "已五小（5张未爆），直接赢 ×5，停牌", None, None, None
        return None, "已五小但未开放停牌", None, None, None
    if dealer_total is not None:
        p_bust, samples = 0.0, [dealer_total]
    else:
        p_bust, samples = dist
    memo: dict = {}
    dealer_five_small = dealer_five_small and not as_dealer
    ev_stand = _five_stand_ev(dealer_five_small, five_bust_p, total, p_bust, samples, as_dealer=as_dealer)
    # v1.23.14 认输时机（用户实测规则）：①拿了牌就没有认输了（只有继续拿牌/停牌）
    # → 认输只在首手（我方 0 张）可选；②只有停牌 EV ≤ -1（不优于认输）才认输止损，
    # 停牌 EV > -1 时在拿牌/停牌间择优，认输不参与对比
    can_fold = dealer_five_small and cards == 0 and "fold" in actions
    ev_fold = -1.0 if can_fold else None
    conditioned = dealer_five_small and five_bust_p is not None
    ev_hit = 0.0
    for v in _DECK:
        t2 = total + v
        if t2 > _TARGET:
            if conditioned:
                # 庄家五小必输 ×5、庄家爆才正常赔 ×1（5-4×p 是 1×p + 5×(1-p) 的归并）
                ev_hit -= 5.0 - 4.0 * five_bust_p
            else:
                ev_hit -= 1.0
        elif cards + 1 >= 5:
            if conditioned:
                # 成五小：庄家爆才 +5，五小互碰庄家通吃输 ×5（10×p-5 是 5×p - 5×(1-p)）
                ev_hit += 10.0 * five_bust_p - 5.0
            else:
                ev_hit += _FIVE_SMALL_MULT
        else:
            ev_hit += _ev_play(
                t2, cards + 1, p_bust, samples, memo, dealer_five_small, five_bust_p, as_dealer=as_dealer
            )
    ev_hit /= len(_DECK)
    if can_fold and ev_stand <= -1.0:
        return (
            "fold",
            f"EV 认输 {ev_fold:+.2f} 最优：要牌 {ev_hit:+.2f}/停牌 {ev_stand:+.2f}"
            "（庄家5张五小概率大，认输只亏本金×1）",
            ev_hit,
            ev_stand,
            ev_fold,
        )
    # 停牌 EV > -1：拿牌/停牌择优（同分追牌优先；认输已门控不参与）
    options: list[tuple[float, str]] = [(ev_hit, "hit")] if can_hit else []
    if can_stand:
        options.append((ev_stand, "stand"))
    if not options:
        return None, "EV 无可用动作（要牌/停牌均未开放）", ev_hit, ev_stand, ev_fold
    # 元组比 max：EV 相同时 "hit" > "stand" → 同分追牌优先
    action = max(options)[1]
    fold_desc = f" 认输 {ev_fold:+.2f}" if ev_fold is not None else ""
    if action == "hit":
        tail = "·庄家5张，按画像赌爆，追五小）" if dealer_five_small else "）"
        return (
            "hit",
            f"EV 要牌 {ev_hit:+.2f} > 停牌 {ev_stand:+.2f}{fold_desc}（{cards}张·爆率 {_bust_prob(total):.0%}{tail}",
            ev_hit,
            ev_stand,
            ev_fold,
        )
    return (
        "stand",
        f"EV 停牌 {ev_stand:+.2f} ≥ 要牌 {ev_hit:+.2f}{fold_desc}（{cards}张）",
        ev_hit,
        ev_stand,
        ev_fold,
    )


def _load_json(kv: object, key: str) -> dict:
    raw = kv.get(key, None)
    if isinstance(raw, dict):
        return raw
    if isinstance(raw, str) and raw.strip():
        try:
            parsed = json.loads(raw)
            return parsed if isinstance(parsed, dict) else {}
        except (ValueError, TypeError):
            return {}
    return {}


def _dealer_key_of(dealer_p: dict | None) -> str:
    """庄家画像主键：服务端稳定 id（改名不丢统计）。accountId 优先，userId 兑底。"""
    if not dealer_p:
        return ""
    aid = dealer_p.get("accountId")
    if aid not in (None, ""):
        return f"id:{aid}"
    uid = dealer_p.get("userId")
    if uid not in (None, ""):
        return f"id:{uid}"
    return ""


def _dealer_whitelist(cfg: dict) -> list[str]:
    """「指定庄家」名单（逗号/换行分隔，displayName 或 id:xxx）；空=满了也不打。

    v1.27.0 起名单默认只在掉落配额满时生效：未满时来者不拒（掉落是主要收益，多一局是一份），
    满了领不到掉落、只花银元，才收窄到名单里的庄家。是否已满由 drop_guard.paused() 判定
    （/info 无数据或过期时按未满处理，宁可多打不误停）。配置 tenhalf_dealer_always 勾选
    「指定庄家始终生效」则名单不参与配额判断，任何时段都只打名单庄家（v1.24.0 专打语义）。
    """
    raw = str(cfg.get("tenhalf_dealer_whitelist", "") or "")
    return [p.strip() for p in re.split(r"[,\n，]+", raw) if p.strip()]


def _dealer_matches(dealer_p: dict | None, whitelist: list[str]) -> bool:
    """当前庄家是否命中名单：displayName / 稳定 id（id:xxx）/ 纯 accountId·userId，大小写不敏感。

    名单留空视为不限制（返回 True 由调用方短路，这里 whitelist 空直接 False 交由调用方判断）。
    """
    if not dealer_p or not whitelist:
        return False
    norm = {w.lower() for w in whitelist}
    name = str(dealer_p.get("displayName") or "").strip()
    if name and name.lower() in norm:
        return True
    key = _dealer_key_of(dealer_p)  # id:{accountId|userId}
    if key and key.lower() in norm:
        return True
    for field in ("accountId", "userId"):
        v = dealer_p.get(field)
        if v not in (None, "") and str(v).strip().lower() in norm:
            return True
    return False


def _dealer_keep(cfg: dict) -> int:
    """窗口上限（局数）：读 tenhalf_dealer_keep，clamp [20, 500]。总窗口与每个张数子窗口共用。"""
    try:
        n = int(cfg.get("tenhalf_dealer_keep", _DEALER_KEEP_DEFAULT) or _DEALER_KEEP_DEFAULT)
    except (TypeError, ValueError):
        n = _DEALER_KEEP_DEFAULT
    return min(500, max(20, n))


def _agg_of(samples: list) -> tuple[int, int, dict]:
    """一组有序样本 → (局数, 爆数, 点数计数)：爆牌归爆数、无点数归未详。

    样本编码 [bust, total, cards]（与 _record_dealer 写入一致），聚合视图与张数桶视图共用。
    """
    counts: dict = {}
    busts = 0
    for s in samples or []:
        bust, total = s[0], s[1]
        if bust:
            busts += 1
        elif total is not None:
            k = f"{total:g}"
            counts[k] = int(counts.get(k, 0) or 0) + 1
        else:
            counts["unseen"] = int(counts.get("unseen", 0) or 0) + 1
    return len(samples or []), busts, counts


def _group_recent_by_cards(recent: list, keep: int) -> dict:
    """把一条总窗口样本序列按张数拆成子窗口（v1.25.0 单层格式 → v1.26.0 拆桶迁移）。

    组内保持时间顺序，拆完各自取末 keep 条；未观察到张数的样本无桶可归（只留在总窗口）。
    """
    buckets: dict[str, list] = {}
    for s in recent or []:
        c = s[2] if len(s) > 2 else None
        if isinstance(c, int) and c > 0:
            buckets.setdefault(str(c), []).append(s)
    return {k: v[-keep:] if len(v) > keep else v for k, v in buckets.items()}


def _expand_legacy_to_recent(entry: dict, keep: int) -> list:
    """旧全量聚合计数（counts / 更早的 totals）→ recent 有序样本序列的初始代表（v1.25.0 迁移）。

    旧数据不含顺序，按各档点数的占比等比抽样出 keep 条作「最近 keep 局」的代表（保持旧
    分布形状；不能取展开尾部——尾部由 counts 键序主导，会把画像拉扁成单一档）；张数分桶
    不迁移（无顺序，旧桶只是总体的子集），拆出的子窗口随新局重建（v1.26.0）。旧格式的爆牌数
    存在 entry["busts"]（不在 counts 里），迁移时并入同一抽样口径，否则窗口会丢掉全部爆牌
    样本、爆率归零。超点脏样本归爆牌、无点数归未详，与 _agg_of 的样本编码一致。
    """
    src = entry.get("counts")
    if not isinstance(src, dict):
        src = _counts_of(entry)
    items: list[tuple[str, int]] = []
    for tstr, n in src.items():
        try:
            cnt = int(n)
        except (TypeError, ValueError):
            continue
        if cnt > 0:
            items.append((str(tstr), cnt))
    try:
        bust_n = int(entry.get("busts", 0) or 0)
    except (TypeError, ValueError):
        bust_n = 0
    if bust_n > 0:
        items.append((_BUST_KEY, bust_n))
    total = sum(c for _, c in items)
    if keep > 0 and total > keep:  # 最大余数法等比缩到 keep，保住旧分布形状
        orig = dict(items)
        quota = [[t, int(c * keep / total), (c * keep / total) % 1] for t, c in items]
        for row in sorted(quota, key=lambda r: -r[2])[: keep - sum(r[1] for r in quota)]:
            row[1] += 1
        items = [(t, min(n, orig[t])) for t, n, _ in quota if n > 0]
    recent: list = []
    for tstr, cnt in items:
        if tstr == _BUST_KEY:
            recent.extend([[1, None, None]] * cnt)
            continue
        if tstr == "unseen":
            recent.extend([[0, None, None]] * cnt)
            continue
        try:
            tv = float(tstr)
        except (TypeError, ValueError):
            continue
        recent.extend([[1, None, None]] * cnt if tv > _TARGET else [[0, tv, None]] * cnt)
    return recent


def _recompute_entry(entry: dict) -> None:
    """由两条窗口序列派生写回聚合字段与各张数桶（每个视图只源自身序列，v1.26.0）。

    聚合视图（rounds/busts/counts）源自总窗口 recent（最近 N 局，不分张数，保持真实频率
    权重）；张数桶视图源自 recent_cards[张数]（该张数最近 N 局，不被总窗口稀释）。两个视图
    内部的「局数 = 爆数 + Σ点数 + 未详」各自成立，但桶不再是总窗口的子集切片（Σ桶可大于总
    窗口局数），消费方从不跨视图相减。未观察到张数的局只进聚合视图（无桶可归）。
    """
    rounds, busts, counts = _agg_of(entry.get("recent") or [])
    entry["rounds"] = rounds
    entry["busts"] = busts
    entry["counts"] = counts
    cards_map: dict = {}
    for cstr, samples in (entry.get("recent_cards") or {}).items():
        br, bb, bc = _agg_of(samples or [])
        cards_map[cstr] = {"rounds": br, "busts": bb, "counts": bc}
    entry["cards"] = cards_map


def _record_dealer(ctx: object, settlement: dict, cards: int | None = None, dealer_key: str = "") -> str:
    """记录一条庄家结算，维护「总窗口 + 每种张数子窗口」，返回画像主键。

    爆牌判定：文案含「爆」或点数 > 10.5（实测爆牌局的 handLabel 常不含「爆」字、
    直接显示超点点数，如「11点」），爆牌不入点数计数。囊不到牌面（无点数且非爆）
    的局记为「未详」。每局 append 进总窗口 recent（超 keep 滚最旧），观察到张数时
    还 append 进该张数的子窗口 recent_cards[张数]（各自独立裁剪，罕见张数不被高频
    张数挤掉）；两个视图各自派生自己的字段（v1.26.0）。

    传入 cards（本局庄家终局手牌张数）时同时计入两个视图；只传 dealer_key（稳定 id）
    时以 id 为主键、displayName 仅作展示名（改名自动归并）；未传则兑底用 displayName
    做键（老数据兼容）。
    """
    name = str(settlement.get("dealerDisplayName") or settlement.get("dealer") or "").strip()
    if not name:
        return ""
    key = dealer_key or name
    label = settlement.get("dealerHandLabel")
    total = _parse_total(label)
    bust = "爆" in str(label or "") or (total is not None and total > _TARGET)
    dealers = _load_json(ctx.kv, _DEALERS_KEY)
    keep = _dealer_keep(ctx.config)
    entry = dealers.get(key) or {}
    entry["name"] = name
    recent = entry.get("recent")
    if recent is None:
        recent = _expand_legacy_to_recent(entry, keep)  # 旧全量 counts/totals 一次性迁移为窗口代表
        entry.pop("totals", None)  # 迁移后弃用旧 totals 列表，避免两口径混存
    buckets = entry.get("recent_cards")
    if not isinstance(buckets, dict):
        buckets = _group_recent_by_cards(recent, keep)  # v1.25.0 单层窗口 → 按张数拆窗（不含本局）
    sample = [1 if bust else 0, None if bust or total is None else total, cards]
    recent.append(sample)
    entry["recent"] = recent[-keep:] if len(recent) > keep else recent
    if isinstance(cards, int) and cards > 0:
        sub = buckets.setdefault(str(cards), [])
        sub.append(sample)
        if len(sub) > keep:
            buckets[str(cards)] = sub[-keep:]
    entry["recent_cards"] = buckets
    _recompute_entry(entry)  # 两个视图各自派生字段（供全部消费方读取）
    dealers[key] = entry
    ctx.kv.set(_DEALERS_KEY, json.dumps(dealers, ensure_ascii=False))
    return key


def _observe_dealer(ctx: object, rid: object, dealer_p: dict | None) -> None:
    """轮询中观察庄家（手牌张数 + 稳定 id），按 roundId 暂存：张数只增不减（终局
    张数）、id 直接写入。结算时 _pop_dealer_obs 取走配对（改名归并靠 id）。"""
    if rid in (None, "") or not dealer_p:
        return
    cc = dealer_p.get("cardCount")
    has_cards = isinstance(cc, (int, float)) and not isinstance(cc, bool) and cc > 0
    key = _dealer_key_of(dealer_p)
    if not has_cards and not key:
        return
    stash = _load_json(ctx.kv, _DEALER_CARDS_KEY)
    entry = dict(stash.get(str(rid)) or {})
    if has_cards and (not isinstance(entry.get("cards"), (int, float)) or int(cc) > entry["cards"]):
        entry["cards"] = int(cc)
    if key:
        entry["key"] = key
    stash[str(rid)] = entry
    if len(stash) > _CARDS_STASH_CAP:  # 防未结算局堆积，按插入顺序裁掉最旧
        for k in list(stash)[: len(stash) - _CARDS_STASH_CAP]:
            stash.pop(k, None)
    ctx.kv.set(_DEALER_CARDS_KEY, json.dumps(stash, ensure_ascii=False))


def _pop_dealer_obs(ctx: object, rid: object) -> tuple[int | None, str | None]:
    """取出并移除某局暂存的庄家观察（终局张数, 稳定 id 键）；未观察到返回 (None, None)。"""
    if rid in (None, ""):
        return None, None
    stash = _load_json(ctx.kv, _DEALER_CARDS_KEY)
    raw = stash.pop(str(rid), None)
    ctx.kv.set(_DEALER_CARDS_KEY, json.dumps(stash, ensure_ascii=False))
    if isinstance(raw, dict):
        cards = raw.get("cards")
        cc = int(cards) if isinstance(cards, (int, float)) and not isinstance(cards, bool) and cards > 0 else None
        return cc, (str(raw.get("key") or "") or None)
    if isinstance(raw, (int, float)) and not isinstance(raw, bool) and raw > 0:  # 兼容旧结构
        return int(raw), None
    return None, None


def _dealer_effective(entry: dict) -> tuple[int, int, list[float]]:
    """清洗后的庄家统计 (局数, 爆牌数, 点数样本)。

    counts 全量计数（v1.23.20）：unseen 计局不计点；爆点计数（旧版超点脏数据
    迁移而来）读出时归位 busts，避免均点虚高把阈值顶到上限。兼容旧版 totals
    列表：点数 > 10.5 的样本必是爆牌（当时爆牌局被误当高点点数），同口径清洗。
    """
    rounds = int(entry.get("rounds", 0) or 0)
    busts = int(entry.get("busts", 0) or 0)
    totals: list[float] = []
    counts = entry.get("counts")
    if isinstance(counts, dict):
        for raw, c in counts.items():
            if raw == "unseen":
                continue
            try:
                t = float(raw)
            except (TypeError, ValueError):
                continue
            n = int(c) if isinstance(c, (int, float)) and not isinstance(c, bool) else 0
            if t > _TARGET:
                busts += n
            else:
                totals.extend([t] * n)
    else:
        for v in entry.get("totals") or []:
            try:
                t = float(v)
            except (TypeError, ValueError):
                continue
            if t > _TARGET:
                busts += 1
            else:
                totals.append(t)
    return rounds, busts, totals


def _threshold_from_stats(rounds: int, busts: int, totals: list[float], min_samples: int) -> float | None:
    """由 (局数/爆牌数/点数样本) 推导停牌阈值；样本不足或无点数样本返回 None。

    平局算输：目标需压过庄家均点（+0.5）；爆率高则按比例降低点数要求，
    但夹取上限是爆牌红线 6.5：追庄家均点到 7+ 的爆牌成本（含五小倍数）
    大于压点收益，早停赌庄家自爆期望更优（v1.20.0）。
    """
    if rounds < min_samples or not totals:
        return None
    avg = sum(totals) / len(totals)
    bust_rate = busts / rounds
    threshold = avg + 0.5 - bust_rate * _BUST_RATE_DISCOUNT
    return max(_THRESHOLD_MIN, min(_THRESHOLD_MAX, round(threshold * 2) / 2))


def _threshold_for(
    cfg: dict, dealers: dict, dealer_name: str, dealer_cards: int | None = None, dealer_key: str = ""
) -> float:
    """停牌阈值：本庄桶 → 本庄聚合 → 全局桶 → 全局聚合，都不够才退配置基准（v1.23.10）。

    平局算输、爆率高可低停（赌庄家爆）的推导见 _threshold_from_stats；
    画像推导受爆牌红线夹取（≤6.5），配置基准不受红线限制（用户显式选择优先）。
    """
    base = float(cfg.get("tenhalf_stand_threshold", 8) or 8)
    entry = _dealer_lookup(dealers, dealer_name, dealer_key)
    if isinstance(dealer_cards, int) and dealer_cards > 0:
        bucket = (entry.get("cards") or {}).get(str(dealer_cards)) or {}
        r, b, t = _dealer_effective(bucket)
        v = _threshold_from_stats(r, b, t, _MIN_CARD_SAMPLES)
        if v is not None:
            return v
    r, b, t = _dealer_effective(entry)
    v = _threshold_from_stats(r, b, t, _MIN_DEALER_SAMPLES)
    if v is not None:
        return v
    g = _global_dealer_entry(dealers, dealer_key, dealer_name)
    if isinstance(dealer_cards, int) and dealer_cards > 0:
        bucket = (g.get("cards") or {}).get(str(dealer_cards)) or {}
        r, b, t = _dealer_effective(bucket)
        v = _threshold_from_stats(r, b, t, _MIN_CARD_SAMPLES)
        if v is not None:
            return v
    r, b, t = _dealer_effective(g)
    v = _threshold_from_stats(r, b, t, _MIN_DEALER_SAMPLES)
    return base if v is None else v


def _dealer_display_name(dealers: dict, name: str, dealer_key: str) -> str:
    """展示用庄家名：id 键画像记录的最新 displayName，无则用结算里带的。"""
    if dealer_key:
        shown = (dealers.get(dealer_key) or {}).get("name")
        if shown:
            return str(shown)
    return name


def _profile_core(rounds: int, busts: int, totals: list[float]) -> str:
    """单份画像文本：局数，有点数样本拼均点，有爆牌拼爆率。"""
    parts = [f"{rounds}局"]
    if totals:
        parts.append(f"均 {sum(totals) / len(totals):.1f} 点")
    if busts:
        parts.append(f"爆率 {busts / rounds:.0%}")
    return "·".join(parts)


def _points_dist_text(busts: int, totals: list[float], unseen: int = 0) -> str:
    """逐点数出现次数分布：7点×2/7.5点×1/8点×2…/爆×3/未详×2（从低到高，×1 省略）。

    unseen（v1.23.20）：结算没抓到牌面/旧窗口裁掉的局，只计局数不计点，补齐
    「局数 = 爆数 + Σ点数 + 未详」的恒等展示。"""
    counts: dict[float, int] = {}
    for t in totals:
        counts[t] = counts.get(t, 0) + 1
    items = [f"{p:g}点×{c}" if c > 1 else f"{p:g}点" for p, c in sorted(counts.items())]
    if busts:
        items.append(f"爆×{busts}")
    if unseen:
        items.append(f"未详×{unseen}")
    return "/".join(items)


def _profile_text_for(entry: dict, cards: int | None) -> str:
    """画像展示文本：只展示当前手牌张数分桶（点数分布+爆数+未详，v1.23.10/v1.23.20）；
    桶无样本退聚合画像。"""
    rounds, busts, totals = _dealer_effective(entry)
    if not rounds:
        return ""
    if isinstance(cards, int) and cards > 0:
        bucket = (entry.get("cards") or {}).get(str(cards)) or {}
        br, bb, bt = _dealer_effective(bucket)
        if br:
            bu = int(_holder_counts(bucket).get("unseen", 0) or 0)
            return f"{cards}张 {br}局：{_points_dist_text(bb, bt, bu)}"
    return _profile_core(rounds, busts, totals)


def _dealer_profile_text(dealers: dict, name: str, cards: int | None = None, dealer_key: str = "") -> str:
    """结算推送的庄家画像：本庄有样本用本庄；否则用其余用户合计代表并标注「全局画像」（v1.23.10）。"""
    text = _profile_text_for(_dealer_lookup(dealers, name, dealer_key), cards)
    if text:
        return text
    text = _profile_text_for(_global_dealer_entry(dealers, dealer_key, name), cards)
    return f"全局画像 {text}" if text else ""


def _bump(bucket: dict, delta: int) -> None:
    bucket["rounds"] = int(bucket.get("rounds", 0) or 0) + 1
    bucket["net"] = int(bucket.get("net", 0) or 0) + delta
    bucket["wins"] = int(bucket.get("wins", 0) or 0) + (1 if delta > 0 else 0)
    bucket["losses"] = int(bucket.get("losses", 0) or 0) + (1 if delta < 0 else 0)


def _stats_text(bucket: dict) -> str:
    rounds = int(bucket.get("rounds", 0) or 0)
    wins = int(bucket.get("wins", 0) or 0)
    losses = int(bucket.get("losses", 0) or 0)
    net = int(bucket.get("net", 0) or 0)
    return f"{rounds}局 {wins}胜/{losses}负 {'+' if net >= 0 else ''}{net:,}"


def _update_stats(ctx: object, delta: int) -> tuple[dict, dict]:
    """入账一局战绩（累计 + 当日，跨天重置当日），返回两份统计。"""
    stats = _load_json(ctx.kv, _STATS_KEY)
    total = dict(stats.get("total") or {})
    daily = dict(stats.get("daily") or {})
    today = datetime.date.today().isoformat()
    if daily.get("date") != today:
        daily = {"date": today}
    _bump(total, delta)
    _bump(daily, delta)
    ctx.kv.set(_STATS_KEY, json.dumps({"total": total, "daily": daily}, ensure_ascii=False))
    return total, daily


def _settled_round_nos(ctx: object) -> list[int]:
    """已入账局号列表（最近 N 个），兼容缺失或损坏的 KV。"""
    raw = ctx.kv.get(_SETTLED_ROUNDS_KEY, "")
    try:
        items = json.loads(raw) if raw else []
    except (TypeError, ValueError):
        items = []
    nos: list[int] = []
    for item in items if isinstance(items, list) else []:
        no = _round_no(item)
        if no >= 0 and no not in nos:
            nos.append(no)
    return nos


def _already_settled(ctx: object, rid_no: int) -> bool:
    """该局是否已入过账（重复送达/回扫的判据）。"""
    return rid_no >= 0 and rid_no in _settled_round_nos(ctx)


def _mark_settled(ctx: object, rid_no: int) -> None:
    """登记已入账局号（只留最近 N 个，防止 KV 膨胀）。"""
    if rid_no < 0:
        return
    nos = _settled_round_nos(ctx)
    if rid_no in nos:
        return
    nos.append(rid_no)
    ctx.kv.set(_SETTLED_ROUNDS_KEY, json.dumps(nos[-_SETTLED_ROUNDS_CAP:]))


async def _safe_notify(ctx: object, message: str, **kwargs: object) -> None:
    """通知失败只记日志不抛出：断网窗口通知渠道不可用时，避免异常冒泡到调度层触发降级。"""
    try:
        await ctx.notify(message, count_activity=False, **kwargs)
    except Exception as e:
        ctx.log.warning("十点半通知发送失败（渠道暂不可用）: %r", e)


def _dealer_empty_count(ctx: object) -> int:
    """读取连续空桌次数，兼容缺失或损坏的 KV。"""
    return max(0, _int_or(_load_json(ctx.kv, _DEALER_EMPTY_KEY).get("count")) or 0)


def _finish_dealer_round(ctx: object, rid: object, settlement: object) -> bool:
    """结束已确认的本方庄家局，按观察人数和结算结果更新连续空桌次数。

    返回是否空桌（无人报名）：空桌局不计入战绩局数（v1.31.9）。
    """
    seen = _int_or(ctx.kv.get(_DEALER_PLAYERS_SEEN_KEY, 0))
    results = settlement.get("results", []) if isinstance(settlement, dict) else None
    empty = False
    if (seen is not None and seen > 0) or (isinstance(results, list) and results):
        ctx.kv.set(_DEALER_EMPTY_KEY, json.dumps({"count": 0}))
        if settlement is None:
            ctx.log.warning("庄家局 #%s 未见结算", rid)
    elif (
        seen == 0
        and (settlement is None or results == [])
        and _round_no(rid) > _round_no(ctx.kv.get(_LAST_OTHER_ROUND_KEY))
    ):
        count = _dealer_empty_count(ctx) + 1
        ctx.kv.set(_DEALER_EMPTY_KEY, json.dumps({"count": count}))
        ctx.log.info("十点半 #%s 空桌结束（无人报名），连续空桌 %d 次", rid, count)
        empty = True
    ctx.kv.delete(_DEALER_ROUND_KEY)
    ctx.kv.delete(_DEALER_PLAYERS_SEEN_KEY)
    return empty


async def _settle_round(ctx: object, cfg: dict, rid: object, settlement: object) -> None:
    """入账一局结算：只记他人庄家画像；我方参局则累计战绩。

    v1.28.5：不再推送结算表格（此前重复推送根因是 V2 异步存储令去重失效，已由同步
    KV 外观层修复；用户明确要求结算不推送）。结算仍入账、记画像、写运行日志；本局
    有决策轨迹时交给 AI 评价生成心路历程（「AI 评价」分组独立开关）。

    v1.31.9：按局号持久幂等——同一局只入账一次（lastResult 滞后一局时曾被每轮轮询
    重复入账并把 last_round 回退，线上单局最多记了 6 次）；我方坐庄且无人报名的
    空桌局不计入战绩局数；结算自身标了 self.role=dealer 时按庄家口径入账，不把我方
    坐庄局误写成对手庄家画像。
    """
    rid_no = _round_no(rid)
    if _already_settled(ctx, rid_no):
        return  # 该局已入过账：重复送达直接跳过
    dealer_cards, observed_key = _pop_dealer_obs(ctx, rid)
    data = settlement if isinstance(settlement, dict) else {}
    me = data.get("self") if isinstance(data.get("self"), dict) else {}
    own_dealer = rid_no >= 0 and rid_no == _round_no(ctx.kv.get(_DEALER_ROUND_KEY))
    empty_round = False
    if own_dealer or me.get("role") == "dealer":
        if own_dealer:
            empty_round = _finish_dealer_round(ctx, rid, settlement)
        else:
            # 延迟送达或重载后 tenhalf:dealer_round 已清：按结算自带的 role 认庄家，
            # 有参局玩家（results）才算成功参与。
            empty_round = not (data.get("results") or [])
        delta = _int_or(data.get("dealerDelta"))
        if delta is None:
            delta = _int_or(me.get("delta"))
        if delta is None:
            if settlement is not None:
                ctx.log.warning("十点半 #%s 庄家结算缺少有效的 dealerDelta，不入账", rid)
            return
        opponent = "玩家"
        result_text = str(me.get("text") or "")
    else:
        _record_dealer(ctx, data, cards=dealer_cards, dealer_key=observed_key or "")
        if not me:
            return  # 本局未参与：只记庄家画像
        delta = int(me.get("delta", 0) or 0)
        opponent = str(data.get("dealerDisplayName") or data.get("dealer") or "").strip()
        result_text = str(me.get("resultText") or "")
    # 空桌 = 无人报名：庄家收支必为 0。有人参与但结算没带 results 时 delta 非 0，
    # 仍按成功参与入账。
    empty_table = empty_round and delta == 0
    _mark_settled(ctx, rid_no)
    if empty_table:
        _pop_decision_log(ctx, rid)  # 空桌无对手，清掉暂存轨迹
        ctx.log.info("十点半 #%s 空桌结算（无人报名），不计入战绩", rid)
        return
    _update_stats(ctx, delta)
    if hasattr(ctx, "record_activity"):
        ctx.record_activity()
    ctx.log.info("十点半 #%s 结算 %+d 银元（%s）", rid, delta, result_text)
    steps = _pop_decision_log(ctx, rid)  # 消费暂存，避免堆积
    if steps:
        # AI 评价：有决策轨迹才总结，赢/输/平各口吻，不含 EV；开关/目标群在「AI 评价」分组控制
        await ai_review.review(
            ctx,
            cfg,
            "tenhalf",
            delta,
            result_text,
            opponent=opponent,
            actions=steps,
            rid=rid,
            labels=_ACTION_LABELS,
        )


async def _handle_settlement(ctx: object, cfg: dict, game: dict) -> None:
    """lastResult 每局只处理一次（roundId 去重），委托 _settle_round 入账。"""
    last = game.get("lastResult")
    if not isinstance(last, dict):
        return
    rid = last.get("roundId")
    if rid in (None, ""):
        return
    rid_no = _round_no(rid)
    # 开庄前快照可能仍带上一局号；已结算的局不得换角色重记。
    seen = ctx.kv.get(_LAST_ROUND_KEY, "")
    if str(seen) == str(rid) or 0 <= rid_no == _round_no(ctx.kv.get(_LAST_DEALER_ROUND_KEY, "")):
        return
    if 0 <= rid_no == _round_no(ctx.kv.get(_DEALER_ROUND_KEY)):
        marker = _LAST_DEALER_ROUND_KEY
        if rid_no == _round_no(seen) or rid_no < _round_no(ctx.kv.get(marker, "")):
            return
    elif 0 <= rid_no <= max(_round_no(seen), _round_no(ctx.kv.get(_LAST_DEALER_ROUND_KEY, ""))):
        # 补扫可能已把标记推到更后的局号，滞后一局的 lastResult 不能把标记回退重记
        # （线上曾因此每轮轮询把同一局重复入账，单局最多记了 6 次，v1.31.9）
        return
    else:
        marker = _LAST_ROUND_KEY
    ctx.kv.set(marker, str(rid))
    await _settle_round(ctx, cfg, rid, last.get("settlement"))


def _round_no(v: object) -> int:
    """局号转数字（单调递增）；非法值返回 -1 不参与比较。"""
    try:
        return int(str(v))
    except (TypeError, ValueError):
        return -1


async def _catch_up_settlement(ctx: object, cfg: dict, game: dict, as_dealer: bool = False) -> None:
    """用 history[] 补扫被 lastResult 漏掉的结算（v1.19.1）。

    快速局停牌后 5 秒内就开下一局报名，settled 窗口可能短于轮询间隔：
    lastResult 只在窗口内可见，错过就永久错过（线上 08-18 连丢 5 局结算推送）。
    history[] 带完整结算数据，按最近报名或坐庄局号回查；缺少结算只记日志，不入账。
    """
    joined = ctx.kv.get(_DEALER_ROUND_KEY if as_dealer else _JOINED_ROUND_KEY, "")
    marker = _LAST_DEALER_ROUND_KEY if as_dealer else _LAST_ROUND_KEY
    joined_no = _round_no(joined)
    # 数字比较而非相等比较：_handle_settlement 可能已入账更大的局号（lastResult 推进），
    # 相等比较会永远不成立——history 里还有 joined 时每轮重复入账，
    # 翻篇后每轮兜底推送并把 last_round 回退成小值（v1.23.2 修复重复统计）
    if not joined or joined_no <= _round_no(ctx.kv.get(marker, "")):
        return
    active_rid = game.get("roundId") if game.get("active") else None
    last = game.get("lastResult") if as_dealer else None
    if as_dealer:
        if joined_no == _round_no(ctx.kv.get(_LAST_ROUND_KEY, "")):
            return  # 开庄前快照仍指向已处理的上一局
        last_rid = last.get("roundId") if isinstance(last, dict) else None
        if joined_no in (_round_no(active_rid), _round_no(last_rid)):
            return  # 庄家局还在进行中，或将由 lastResult 处理
    elif active_rid is not None and str(active_rid) == str(joined):
        return  # 报名的局还在进行中
    raw_history = game.get("history")
    history = raw_history if isinstance(raw_history, list) else []
    for entry in history if as_dealer else history[-_HISTORY_SCAN_CAP:]:
        if not isinstance(entry, dict):
            continue
        entry_rid = entry.get("roundId")
        matches = _round_no(entry_rid) == joined_no if as_dealer else str(entry_rid) == str(joined)
        if not matches:
            continue
        settled_rid = entry_rid if as_dealer else joined
        ctx.kv.set(marker, str(settled_rid))
        await _settle_round(ctx, cfg, settled_rid, entry.get("settlement"))
        return
    if as_dealer:
        # 只在明确空闲且两处都没有本局时收尾；畸形响应无法排除结算，留待下一轮。
        if (
            game.get("active") is False
            and (last is None or isinstance(last, dict))
            and (raw_history is None or isinstance(raw_history, list))
            and all(isinstance(entry, dict) and _round_no(entry.get("roundId")) >= 0 for entry in history)
        ):
            ctx.kv.set(marker, str(joined))
            _finish_dealer_round(ctx, joined, None)
        return
    # history 也没有该条（窗口太短/响应缺字段）：标记已处理，仅记日志（结算不推送）
    ctx.kv.set(marker, str(joined))
    ctx.log.warning("十点半 #%s 已翻篇但 lastResult/history 均未见结算", joined)


def _portal_action_result(response: object, *, include_transport_error: bool = False) -> tuple[bool, str]:
    """门户动作回包以 result.ok 为准，缺少时才回退顶层 ok。"""
    if not isinstance(response, dict):
        return False, "门户响应不是对象"
    nested = response.get("result")
    result = nested if isinstance(nested, dict) else {}
    ok = bool(result.get("ok", response.get("ok", False)))
    msg = result.get("message") or response.get("error")
    if not msg and include_transport_error:
        msg = response.get("_error")
    return ok, str(msg or "未知")


async def _try_join(ctx: object, cfg: dict, client: HdskyClient, game: dict, limits: dict) -> None:
    """报名下注。失败后本局不再重试（避免每轮轮询撞同一个拒绝）。"""
    rid = game.get("roundId")
    amount = _join_amount(cfg, game, limits)
    r = await _business_post(
        ctx,
        client,
        _ACTION_PATH,
        {"action": "join", "amount": amount, "requestKey": request_key()},
        report_activity=False,
    )
    ok, msg = _portal_action_result(r)
    if ok:
        ctx.kv.set(_JOINED_ROUND_KEY, str(rid))  # 记录报名局号，供结算补扫定位
        ctx.log.info("加入十点半 #%s（下注 %s，单桌上限 %s）", rid, amount, game.get("amount"))
        return
    ctx.kv.set(_JOIN_FAIL_KEY, str(rid))
    ctx.log.warning("十点半报名失败 #%s: %s", rid, msg)
    if cfg.get("tenhalf_notify", True):
        await _safe_notify(ctx, f"🎲 十点半报名失败: {msg}", level="warning", category="十点半")


def _finite_float(value: object) -> float | None:
    """读取门户数值或 KV 时间戳；缺失、布尔和非有限值均不可用。"""
    if not isinstance(value, (str, int, float)) or isinstance(value, bool):
        return None
    try:
        number = float(value)
    except (ValueError, OverflowError):
        return None
    return number if math.isfinite(number) else None


def _int_or(value: object, default: int | None = None) -> int | None:
    """配置或门户整数缺失、非法时取默认值。"""
    if not isinstance(value, (str, int, float)) or isinstance(value, bool):
        return default
    try:
        return int(value)
    except (ValueError, OverflowError):
        return default


async def _maybe_start_dealer(ctx: object, cfg: dict, client: HdskyClient, game: dict, quota_full: bool) -> None:
    """维护空闲计时，并在门户允许、掉落未满且退避已过时开庄。"""
    idle_raw = ctx.kv.get(_IDLE_SINCE_KEY)
    if game.get("active"):
        if idle_raw is not None:
            ctx.kv.delete(_IDLE_SINCE_KEY)
            ctx.kv.delete(_DEALER_EMPTY_LIMIT_LOG_KEY)
        return
    if game.get("active") is not False:
        return
    now = time()
    idle_since = _finite_float(idle_raw)
    if idle_since is None or not 0 <= idle_since <= now:
        ctx.kv.set(_IDLE_SINCE_KEY, now)
        return
    if not cfg.get("tenhalf_enabled") or not cfg.get("tenhalf_auto_dealer_enabled"):
        return
    if game.get("canStart") is not True or (quota_full and cfg.get("tenhalf_auto_dealer_ignore_quota") is not True):
        return
    creation = game.get("gameCreation")
    if not isinstance(creation, dict):
        creation = {}
    if "paused" not in creation or "canCreate" not in creation:
        ctx.log.debug("十点半开庄状态缺少 gameCreation 字段，以 canStart 为准")
    if creation.get("paused") or creation.get("canCreate") is False:
        return
    idle_cfg = _int_or(cfg.get("tenhalf_auto_dealer_idle") or 30)
    idle = max(10, min(idle_cfg if idle_cfg is not None else 30, 300))
    count = _dealer_empty_count(ctx)
    retry_cfg = _int_or(cfg.get("tenhalf_auto_dealer_max_retries"))
    retry_limit = max(0, min(retry_cfg if retry_cfg is not None else 3, 20))
    if count > 0 and count >= retry_limit:
        if ctx.kv.get(_DEALER_EMPTY_LIMIT_LOG_KEY) != str(idle_since):
            ctx.kv.set(_DEALER_EMPTY_LIMIT_LOG_KEY, str(idle_since))
            ctx.log.info("十点半连续空桌 %d 次已达上限，暂停自动开庄", count)
        return
    failed_at = _finite_float(_load_json(ctx.kv, _DEALER_START_FAIL_KEY).get("at"))
    if now - idle_since < idle or (failed_at is not None and 0 <= now - failed_at < _DEALER_START_BACKOFF):
        return

    limits = game.get("limits")
    if not isinstance(limits, dict):
        limits = {}
    lo = _int_or(limits.get("minAmount"), 100) or 100
    hi = _int_or(limits.get("maxAmount"), 10000) or 10000
    amount_cfg = _int_or(cfg.get("tenhalf_auto_dealer_amount") or 100)
    amount = max(lo, min(amount_cfg if amount_cfg is not None else 100, hi))
    response = await _business_post(
        ctx, client, _START_PATH, {"amount": amount, "requestKey": request_key()}, report_activity=False
    )
    ok, msg = _portal_action_result(response, include_transport_error=True)
    if ok:
        # 空闲快照可能指向别人的上一局，只用比快照及已结算局更新的回包局号。
        last = game.get("lastResult")
        previous = max(
            _round_no(game.get("roundId")),
            _round_no(last.get("roundId") if isinstance(last, dict) else None),
            _round_no(ctx.kv.get(_LAST_ROUND_KEY)),
            _round_no(ctx.kv.get(_LAST_DEALER_ROUND_KEY)),
        )
        rid = ""
        for item in (response.get("result"), response.get("game"), response):
            value = item.get("roundId") if isinstance(item, dict) else None
            if _round_no(value) > previous:
                rid = str(value)
                break
        ctx.kv.set(_DEALER_ROUND_KEY, rid)  # 未取到新局号时，等后续轮询确认庄家身份
        ctx.kv.set(_DEALER_PLAYERS_SEEN_KEY, 0)
        ctx.kv.delete(_IDLE_SINCE_KEY)
        ctx.kv.delete(_DEALER_EMPTY_LIMIT_LOG_KEY)
        ctx.log.info("十点半自动开庄成功（单人下注上限 %s）", amount)
        return
    ctx.log.warning("十点半自动开庄失败: %s", msg)
    ctx.kv.set(_DEALER_START_FAIL_KEY, json.dumps({"at": time(), "msg": msg}, ensure_ascii=False))
    if cfg.get("tenhalf_notify"):
        await _safe_notify(ctx, f"🎲 十点半自动开庄失败: {msg}", level="warning", category="十点半")


async def _submit_action(
    ctx: object,
    client: HdskyClient,
    game: dict,
    action: str,
    reason: str,
    total: float,
    ev_hit: float | None = None,
    ev_stand: float | None = None,
    ev_fold: float | None = None,
) -> bool:
    """提交要牌/停牌/认输；仅本次请求成功返回 True，同动作去重且只记日志与轨迹。"""
    rid = game.get("roundId")
    sig = f"{rid}:{action}:{total:g}"
    if ctx.kv.get(_LAST_ACTION_KEY, "") == sig:
        ctx.log.debug("十点半决策未变化（%s），不重复提交", sig)
        return False
    r = await _business_post(
        ctx, client, _ACTION_PATH, {"action": action, "requestKey": request_key()}, report_activity=False
    )
    ok, msg = _portal_action_result(r)
    if not ok:
        ctx.log.warning("十点半 %s 失败 #%s: %s", action, rid, msg)
        return False
    ctx.kv.set(_LAST_ACTION_KEY, sig)
    label = _ACTION_LABELS.get(action, action)
    ctx.log.info("十点半 #%s %s（点数 %g，%s）", rid, label, total, reason)
    self_info = game.get("self")
    cards = self_info.get("cards") if isinstance(self_info, dict) else None
    _record_decision(ctx, rid, total, cards, action, ev_hit, ev_stand, ev_fold)
    return True


async def _draw_as_dealer(
    ctx: object, cfg: dict, client: HdskyClient, game: dict, dealer: dict, actions: list[str]
) -> None:
    """庄家先抓牌，未知玩家手牌以全局分布代理；全过程只提交门户开放的动作。"""
    if game.get("phase") != "dealer_draw" or not isinstance(actions, list):
        return
    actions = [action for action in actions if action in ("hit", "stand")]
    if not actions:
        return
    rid = game.get("roundId")
    self_info = game.get("self")
    self_info = self_info if isinstance(self_info, dict) else {}
    total = _finite_float(self_info.get("total"))
    if total is None:
        total = _finite_float(dealer.get("total"))
    if total is None:
        match = _POINT_RE.search(str(dealer.get("status") or ""))
        total = _finite_float(match.group(1)) if match else None
    if total is None:
        ctx.log.debug("十点半 #%s 读不到我方庄家点数，跳过本轮", rid)
        return
    if total > _TARGET:
        if "stand" in actions and await _submit_action(
            ctx, client, game, "stand", "已爆牌，按门户要求停牌进入玩家阶段", total
        ):
            ctx.log.info("十点半 #%s 庄家爆牌（点数 %g），已停牌", rid, total)
        return
    raw_cards = self_info.get("cards")
    cards = len(raw_cards) if isinstance(raw_cards, list) else max(0, _int_or(dealer.get("cardCount")) or 0)
    dist = _dealer_dist(_load_json(ctx.kv, _DEALERS_KEY), None, None)
    if dist is not None or cards >= 5:
        action, reason, ev_hit, ev_stand, _ = _decide_ev(
            total, cards, actions, False, None, dist or (0.0, []), as_dealer=True
        )
    else:
        threshold = float(cfg.get("tenhalf_stand_threshold", 8) or 8)
        action, reason = _decide(total, actions, False, None, threshold)
        ev_hit = ev_stand = None
    if action is None:
        ctx.log.debug("十点半 #%s 庄家本轮不动作: %s", rid, reason)
        return
    await _submit_action(ctx, client, game, action, reason, total, ev_hit=ev_hit, ev_stand=ev_stand)


async def _once(ctx: object, cfg: dict, client: HdskyClient) -> None:
    """单次轮询：先消化上一局结算，再按当前阶段做一个动作。"""
    data = await client.get(_STATE_PATH)
    if not isinstance(data, dict):
        ctx.log.debug("十点半状态响应不是对象，跳过本轮")
        return
    if "_error" in data:
        ctx.log.warning("十点半状态请求失败: %s", data["_error"] or "未知网络错误")
        client.reset_csrf()
        return
    game = data.get("game")
    if not isinstance(game, dict):
        return
    raw_players = game.get("players")
    players = raw_players if isinstance(raw_players, list) else []
    self_p = next((p for p in players if isinstance(p, dict) and p.get("isSelf")), None)
    dealer_p = game.get("dealer")
    own_dealer = None
    if game.get("active") is True:
        if isinstance(dealer_p, dict) and (dealer_p.get("isSelf") or dealer_p.get("self")):
            own_dealer = dealer_p
        else:
            own_dealer = next((p for p in players if isinstance(p, dict) and p.get("isSelf") and p.get("dealer")), None)
    rid = game.get("roundId")
    rid_no = _round_no(rid) if own_dealer is not None else -1
    tracked = _round_no(ctx.kv.get(_DEALER_ROUND_KEY)) if rid_no >= 0 else -1
    count = 0
    if rid_no >= 0 and rid_no > _round_no(ctx.kv.get(_LAST_DEALER_ROUND_KEY)):
        count = sum(1 for p in players if isinstance(p, dict) and not (p.get("isSelf") or p.get("dealer")))
        if tracked < 0:
            ctx.kv.set(_DEALER_ROUND_KEY, str(rid))  # 回包无局号时，轮询中明确的庄家身份可校准
            ctx.kv.set(_DEALER_PLAYERS_SEEN_KEY, count)
        elif tracked == rid_no and count > (_int_or(ctx.kv.get(_DEALER_PLAYERS_SEEN_KEY)) or 0):
            # 同一快照可能同时包含玩家和结算，必须先记录人数。
            ctx.kv.set(_DEALER_PLAYERS_SEEN_KEY, count)
    # 只观察局号，不额外入账或记画像。先记录打断点，再结算我方局，迟到的旧空桌不会多计。
    current_no = _round_no(rid)
    last_dealer_no = _round_no(ctx.kv.get(_LAST_DEALER_ROUND_KEY))
    own_rounds = {-1, last_dealer_no, _round_no(ctx.kv.get(_DEALER_ROUND_KEY))}
    if own_dealer is not None:
        own_rounds.add(current_no)
    history = game.get("history")
    settlements = history if isinstance(history, list) else []
    other_rounds = set()
    for entry in [*settlements, game.get("lastResult")]:
        if not isinstance(entry, dict):
            continue
        settlement = entry.get("settlement")
        me = settlement.get("self") if isinstance(settlement, dict) else None
        round_no = _round_no(entry.get("roundId"))
        if isinstance(me, dict) and me.get("role") == "dealer":
            own_rounds.add(round_no)
        else:
            other_rounds.add(round_no)
    if game.get("active") is True and (
        (isinstance(dealer_p, dict) and dealer_p) or any(isinstance(p, dict) and p.get("dealer") for p in players)
    ):
        other_rounds.add(current_no)
    latest_other_no = max(other_rounds - own_rounds, default=-1)
    if latest_other_no > max(last_dealer_no, _round_no(ctx.kv.get(_LAST_OTHER_ROUND_KEY))):
        ctx.kv.set(_LAST_OTHER_ROUND_KEY, str(latest_other_no))
        if _dealer_empty_count(ctx):
            ctx.kv.set(_DEALER_EMPTY_KEY, json.dumps({"count": 0}))
    await _handle_settlement(ctx, cfg, game)
    # lastResult 漏掉的结算用 history[] 回查（快速局 settled 窗口短于轮询间隔）
    await _catch_up_settlement(ctx, cfg, game)
    await _catch_up_settlement(ctx, cfg, game, as_dealer=True)
    # 名单生效时机（v1.27.0）：默认只在掉落配额满时收窄（未满来者不拒，掉落才是主要收益）；
    # 勾选「指定庄家始终生效」则任何时段都只打名单庄家（v1.24.0 专打语义）
    whitelist = _dealer_whitelist(cfg)
    quota_full = drop_guard.paused(ctx)
    await _maybe_start_dealer(ctx, cfg, client, game, quota_full)
    if not game.get("active"):
        return
    if own_dealer is not None:
        if 0 <= tracked != rid_no and rid_no > _round_no(ctx.kv.get(_LAST_DEALER_ROUND_KEY)):
            # 旧局补扫结束后，再换局号及人数；不能把新桌人数算进上一局。
            ctx.kv.set(_DEALER_ROUND_KEY, str(rid))
            ctx.kv.set(_DEALER_PLAYERS_SEEN_KEY, count)
        await _draw_as_dealer(ctx, cfg, client, game, own_dealer, game.get("actions") or [])
        return  # 不报名、不观察自己的庄家牌面；配额满时仍打完已开的局
    always = bool(cfg.get("tenhalf_dealer_always", False))
    narrow_to = whitelist if (quota_full or always) else []
    if quota_full and self_p is None and not narrow_to:
        # 配额满、未参与当前局、又没有名单庄家可打：结算已消化完，停心跳（不再新报名）；
        # 已报名则照常打完本局。注意此检查必须在结算消化之后——否则刚结束那局切到
        # 新局后 self_p 为空，结算会被暂停检查吞掉永不入账（v1.23.3 修复）
        return
    phase = game.get("phase")
    actions = game.get("actions") or []
    limits = game.get("limits") or {}
    if not isinstance(dealer_p, dict):
        # 兼容旧结构：庄家作为 players 成员标记 dealer=True（线上实际是顶层 game.dealer）
        dealer_p = next((p for p in players if isinstance(p, dict) and p.get("dealer")), None)
    # 观察庄家手牌张数（按 roundId 取最大值暂存，供结算时配对计入按张数分桶的画像）
    _observe_dealer(ctx, rid, dealer_p)

    # 报名阶段：未报名且可加入 → 按配置下注
    if phase == "signup":
        if self_p is not None or "join" not in actions:
            return
        if narrow_to and not _dealer_matches(dealer_p, narrow_to):
            ctx.log.debug(
                "十点半 #%s 掉落配额已满且庄家 %s 不在指定名单，跳过报名",
                rid,
                (dealer_p or {}).get("displayName") or "未知",
            )
            return
        # 配额满时不新报名的拦截在 _once 顶部（paused 且未参与直接返回）
        if ctx.kv.get(_JOIN_FAIL_KEY, "") == str(rid):
            ctx.log.debug("十点半 #%s 本局报名失败过，不再重试", rid)
            return
        await _try_join(ctx, cfg, client, game, limits)
        return

    # 玩家抓牌阶段：已报名且未出局才决策
    if phase != "player_draw" or self_p is None or self_p.get("folded") or self_p.get("bust"):
        return
    self_info = game.get("self") or {}
    if self_info.get("total") in (None, ""):
        ctx.log.debug("十点半 #%s 读不到我方点数，跳过本轮", rid)
        return
    total = float(self_info.get("total") or 0)
    raw_self_cards = self_info.get("cards")
    if isinstance(raw_self_cards, list) and raw_self_cards:
        self_cards = len(raw_self_cards)
    else:
        cc = (self_p or {}).get("cardCount")
        self_cards = int(cc) if isinstance(cc, (int, float)) and not isinstance(cc, bool) and cc > 0 else 0
    dealers = _load_json(ctx.kv, _DEALERS_KEY)
    dealer_name = str((dealer_p or {}).get("displayName") or "")
    dealer_key = _dealer_key_of(dealer_p)
    raw_dealer_cards = (dealer_p or {}).get("cardCount")
    dealer_cards_now = (
        int(raw_dealer_cards)
        if isinstance(raw_dealer_cards, (int, float))
        and not isinstance(raw_dealer_cards, bool)
        and raw_dealer_cards > 0
        else None
    )
    dealer_bust = bool((dealer_p or {}).get("bust"))
    raw_dealer_total = (dealer_p or {}).get("total")
    if isinstance(raw_dealer_total, (int, float)):
        dealer_total: float | None = float(raw_dealer_total)
    else:
        m = _POINT_RE.search(str((dealer_p or {}).get("status") or ""))
        dealer_total = float(m.group(1)) if m else None
    # v1.23.13：bust 字段轮询时几乎不可见（5000 条日志 0 命中），total 可见且超
    # 10.5 才是实锤已爆；否则一律当「未知」按画像分布赌，与普通对局一致
    dealer_bust = dealer_bust or (dealer_total is not None and dealer_total > _TARGET)
    # 庄家 5 张（v1.23.13）：≠五小已定，他可能继续补牌爆掉（5822 实证 5小3/爆7）；
    # 唯一区别是停牌判负按「5张」桶条件分布（P(五小)×-5 + P(爆)×+0.99）；认输是
    # 止损通道（v1.23.14）：首手（0 张）且停牌 EV ≤ -1 才认输，否则拿牌/停牌择优
    five_small = dealer_cards_now == 5 and not dealer_bust
    five_bust_p = _five_bust_prob(dealers, dealer_name, dealer_key) if five_small else None
    dist = _dealer_dist(dealers, dealer_name, dealer_cards_now, dealer_key=dealer_key)
    if dist is not None or dealer_bust or dealer_total is not None or five_small:
        # 庄家信息足够（画像/已爆/点数可见/庄家 5 张）→ EV 递推决策（v1.21.0）
        action, reason, ev_hit, ev_stand, ev_fold = _decide_ev(
            total,
            self_cards,
            actions,
            dealer_bust,
            dealer_total,
            dist or (0.0, []),
            dealer_five_small=five_small,
            five_bust_p=five_bust_p,
        )
    else:
        # 画像与点数都不可见才退阈值（此路径无认输选项）
        threshold = _threshold_for(cfg, dealers, dealer_name, dealer_cards=dealer_cards_now, dealer_key=dealer_key)
        action, reason = _decide(total, actions, dealer_bust, dealer_total, threshold)
        ev_hit = ev_stand = ev_fold = None
    if action is None:
        ctx.log.debug("十点半 #%s 本轮不动作: %s", rid, reason)
        return
    await _submit_action(ctx, client, game, action, reason, total, ev_hit=ev_hit, ev_stand=ev_stand, ev_fold=ev_fold)


def start(ctx: object) -> None:
    """启用时注册十点半轮询，间隔与开关改动需重载生效。"""
    cfg = ctx.config
    if not cfg.get("tenhalf_enabled", False):
        ctx.log.info("十点半未启用")
        return
    interval = float(cfg.get("tenhalf_poll_interval", 5) or 5)
    backoff_until = 0.0
    backoff_delay = 0.0

    async def _tick() -> None:
        """单次轮询：未启用直接返回；启用则开客户端跑一轮（有限工作）。"""
        nonlocal backoff_until, backoff_delay
        cfg = ctx.config
        if not cfg.get("tenhalf_enabled", False) or monotonic() < backoff_until:
            return
        # 掉落配额满的暂停逻辑在 _once 内：未参与才停心跳，已报名的局照常打完
        try:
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
                await _once(ctx, cfg, client)
            backoff_until = backoff_delay = 0.0
        except Exception as e:
            first_failure = backoff_delay == 0
            backoff_delay = min((backoff_delay or interval) * 2, 60)
            backoff_until = monotonic() + backoff_delay
            ctx.log.error("十点半轮询异常，%.0f 秒后重试: %r", backoff_delay, e)
            if first_failure and cfg.get("tenhalf_notify", True):
                await _safe_notify(ctx, f"🎲 十点半轮询异常: {e}", level="warning")

    ticker.start(ctx, "tenhalf", _tick, interval=interval, name="天空游戏十点半")
    ctx.log.info("十点半已启动（每 %.0f 秒轮询）", interval)


def stop(ctx: object) -> None:
    """停止十点半轮询任务。"""
    ticker.stop(ctx, "tenhalf")
    ctx.log.info("十点半已停止")
