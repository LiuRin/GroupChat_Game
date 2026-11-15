# -*- coding: utf-8 -*-
"""gq.games.breakout -- 弹球消砖块（单人，分数服务端权威）

防伪思路（动作游戏没法逐帧上报，权威放在「结算重算」上）：
  - new 时服务端记下该难度的砖块配置（行×列、硬砖行数），token 只发参数不发答案；
  - 客户端只上报**计数**（普通砖/硬砖消了多少、最大连击、剩余生命、用时），
    分数由服务端按固定公式重算——客户端报多少分都没有用；
  - 合理性闸：消砖数 ≤ 砖总数、用时 ≥ 物理下限（每砖 0.06s + 2s 起步）、
    ≤ TTL 上限、连击 ≤ 消砖数；超界一律按上限截断并打 dirty 标记，
    dirty 的局只给辛苦费 1 分（想靠刷分器白嫖定额是拿不到的）。
  - token 一局一销（结算即删），重复上报 400。

流程：
  POST /api/breakout/new {diff: easy|normal|hard} → {token, cols, rows, ...参数}
  POST /api/breakout/end {token, bricksN, bricksH, maxCombo, livesLeft, secs, cleared}
      → {gain, hardship, score, best?, tier, achNew?, pts?}
发分（参照 mines 定额制 + R2 曲线）：通关 初 5 / 中 10 / 高 15；
失败但分数 ≥100 给 1 分辛苦费；dirty 局无论输赢都只按失败处理。
成就（points.ACH_DEFS）：bkn_first / bkn_m / bkn_h / bkn_2000。
"""
import time
import uuid

from gq.auth import pass_id
from gq.playlog import log_play
from gq.points import (add_report, check_ach, grant_solo, pass_display,
                       pass_record, st_inc, st_max)
from gq.registry import register
from gq.store import LOCK, load_state, registered_pass, save_state

TTL = 1800.0          # 一局上限 30 分钟（挂机/去吃饭都够）
SESSIONS = {}         # token -> 局内配置（服务端内存；重启 = 本局作废重开）

# 三难度砖阵与参数：cols×rows、硬砖行数（顶排高分行）、球速 px/s、挡板宽、生命数
DIFFS = {
    "easy":   {"cols": 7,  "rows": 5, "hard_rows": 0, "speed": 250, "paddle": 130, "lives": 5},
    "normal": {"cols": 9,  "rows": 6, "hard_rows": 1, "speed": 330, "paddle": 95,  "lives": 3},
    "hard":   {"cols": 11, "rows": 7, "hard_rows": 2, "speed": 430, "paddle": 72,  "lives": 3},
}
DIFF_NAME = {"easy": "悠闲", "normal": "标准", "hard": "疯狂"}
BRICK_PTS_N = 10        # 普通砖分值
BRICK_PTS_H = 20        # 硬砖（高分行）分值
COMBO_BONUS = 5         # 每级最大连击奖励
COMBO_CAP = 100         # 连击奖励封顶
CLEAR_BONUS = {"easy": 200, "normal": 500, "hard": 1000}
LIFE_BONUS = 100        # 通关时每条剩命奖励
WIN_PTS = {"easy": 5, "normal": 10, "hard": 15}   # 通关定额发分（grant_solo 曲线）
MIN_SECS_PER_BRICK = 0.06   # 物理下限：每消一砖至少 0.06s（球飞不到更快）
MIN_SECS_BASE = 2.0
FAIL_PTS_SCORE = 100        # 失败辛苦费的最低分数门槛


def tier(score, diff="normal"):
    """某难度最高分 → 段位名；score=None 表示该难度还没玩过。阈值按满分构成推算。"""
    if score is None:
        return "还没玩过"
    th = TIER_THRESH.get(diff, TIER_THRESH["normal"])
    for t, name in th:
        if score >= t:
            return name
    return th[-1][1]


# 段位按各难度最高分排（满分构成见 DIFFS 注释块：砖分+通关奖+剩命奖+连击奖）
TIER_THRESH = {
    "easy":   ((1100, "弹球之神"), (900, "砖厂厂长"), (650, "破壁老手"), (400, "初窥门径"), (0, "弹球学徒")),
    "normal": ((1400, "弹球之神"), (1150, "砖厂厂长"), (850, "破壁老手"), (500, "初窥门径"), (0, "弹球学徒")),
    "hard":   ((2100, "弹球之神"), (1700, "砖厂厂长"), (1250, "破壁老手"), (700, "初窥门径"), (0, "弹球学徒")),
}


def _sweep():
    """惰性回收过期会话：只在 new 里扫，没有后台线程（mines 同款）。"""
    now = time.time()
    for k in [k for k, v in SESSIONS.items() if now - v["start"] > TTL]:
        del SESSIONS[k]


def new(handler, payload):
    """开局：发参数与 token，砖阵配置留在服务端（结算重算的依据）。"""
    diff = str(payload.get("diff", "easy"))
    if diff not in DIFFS:
        diff = "easy"
    pid = pass_id(payload)
    _sweep()
    cfg = DIFFS[diff]
    token = uuid.uuid4().hex
    n_total = cfg["cols"] * cfg["rows"]
    n_hard = cfg["hard_rows"] * cfg["cols"]
    SESSIONS[token] = {"diff": diff, "pid": pid, "start": time.time(),
                       "n_total": n_total, "n_hard": n_hard,
                       "n_normal": n_total - n_hard}
    handler._json({"ok": True, "token": token, "diff": diff,
                   "cols": cfg["cols"], "rows": cfg["rows"],
                   "hardRows": cfg["hard_rows"], "speed": cfg["speed"],
                   "paddle": cfg["paddle"], "lives": cfg["lives"],
                   "brickPtsN": BRICK_PTS_N, "brickPtsH": BRICK_PTS_H,
                   "comboBonus": COMBO_BONUS, "comboCap": COMBO_CAP,
                   "clearBonus": CLEAR_BONUS[diff], "lifeBonus": LIFE_BONUS})


def _recalc(s, bricks_n, bricks_h, max_combo, lives_left, cleared, dirty):
    """分数服务端重算：客户端只报计数，分值/公式全在服务端。

    返回 (score, counts_truncated)。计数先按服务端砖数截断（防虚报），
    dirty 局（物理不可能的用时/参数）分数直接判 0——只有辛苦费可拿。
    """
    bricks_n = max(0, min(int(bricks_n), s["n_normal"]))
    bricks_h = max(0, min(int(bricks_h), s["n_hard"]))
    max_combo = max(0, min(int(max_combo), bricks_n + bricks_h))
    lives_left = max(0, min(int(lives_left), DIFFS[s["diff"]]["lives"]))
    if dirty:
        return 0, True
    score = bricks_n * BRICK_PTS_N + bricks_h * BRICK_PTS_H
    score += min(max_combo * COMBO_BONUS, COMBO_CAP)
    if cleared and bricks_n + bricks_h >= s["n_total"]:
        score += CLEAR_BONUS[s["diff"]] + lives_left * LIFE_BONUS
    return score, False


def end(handler, payload):
    """结算：重算分数 → 发分/成就/榜 → 销 token。注册玩家才有分（R1）。"""
    token = str(payload.get("token", ""))
    s = SESSIONS.pop(token, None)          # 一局一销：重复上报自然 400
    if not s:
        handler._json({"error": "这一局已结算或过期，重新开一局吧"}, 400)
        return
    pid = s["pid"]
    if not pid or not registered_pass(load_state(), pid):
        handler._json({"error": "注册后才能记录成绩，注册后会自动回到这里",
                       "needRegister": True}, 403)
        return
    try:
        bricks_n = int(payload.get("bricksN"))
        bricks_h = int(payload.get("bricksH"))
        max_combo = int(payload.get("maxCombo", 0))
        lives_left = int(payload.get("livesLeft", 0))
        secs = float(payload.get("secs", 0))
        cleared = bool(payload.get("cleared"))
    except (TypeError, ValueError):
        handler._json({"error": "结算参数不对"}, 400)
        return
    # 物理合理性：消一砖至少 0.06s（球飞不到更快），起步 2s；超 TTL 也不认
    floor_secs = MIN_SECS_BASE + (bricks_n + bricks_h) * MIN_SECS_PER_BRICK
    dirty = (secs < floor_secs or secs > TTL
             or bricks_n < 0 or bricks_h < 0
             or bricks_n > s["n_normal"] or bricks_h > s["n_hard"])
    score, was_dirty = _recalc(s, bricks_n, bricks_h, max_combo, lives_left, cleared, dirty)
    # 通关以服务端判定为准：客户端报 cleared 还必须砖块真消完（口径同 _recalc 的
    # 通关奖条件）。否则 new→3 秒→end{cleared:true, bricksN:1} 就能白嫖定额发分/
    # 胜场/首胜成就——dirty 闸只拦「物理不可能」，拦不住「参数合法但没通关」。
    cleared_ok = bool(cleared and not was_dirty
                      and bricks_n + bricks_h >= s["n_total"])
    diff = s["diff"]
    secs = round(secs, 1)
    gain, pts_total, prev_best = 0, None, None
    flag = {}
    with LOCK:
        data = load_state()
        name = pass_display(data, pid)
        rec = pass_record(data, pid)
        prev_best = rec.get("st", {}).get("bkn_best_" + diff)
        st_inc(rec, "bkn_n")                    # 总局数（胜率分母）
        st_inc(rec, "bkn_n_" + diff)            # 分难度局数
        if score > 0:
            st_max(rec, "bkn_best_" + diff, score)  # 分难度最高分（榜/段位）；dirty 0 分局不占榜
        if cleared_ok:
            # 通关 = 客户端报 cleared 且砖块消满且不 dirty（服务器判定，见上方
            # cleared_ok）；否则刷分器只要报 cleared=True 就白嫖 5/10/15 分与胜场。
            st_inc(rec, "bkn_w")
            st_inc(rec, "bkn_w_" + diff)
            gain = grant_solo(data, pid, WIN_PTS[diff], out=flag)
            # 疯狂通关 / 任何难度破个人最高（旧纪录非空且真破）上战报
            if diff == "hard" or (prev_best is not None and score > prev_best):
                add_report(data, "{} 弹球消砖{}通关，{}分".format(
                    name, DIFF_NAME[diff], score), pid)
        elif score >= FAIL_PTS_SCORE:
            gain = grant_solo(data, pid, 1, out=flag)   # 辛苦费（curve 名义 1 分）
        ach_new = check_ach(data, pid, rec)
        pts_total = rec.get("pts", 0)
        save_state(data)
    log_play("breakout", pid, name,
             ("win-" if cleared_ok else "lose-") + diff, int(secs * 1000),
             extra={"score": score, "bricks": bricks_n + bricks_h})
    best_now = pass_record(load_state(), pid).get("st", {}).get("bkn_best_" + diff)
    handler._json({"ok": True, "score": score, "gain": gain,
                   "hardship": bool(flag.get("hardship")),
                   "cleared": cleared_ok, "dirty": was_dirty,
                   "secs": secs, "pts": pts_total,
                   "achNew": ach_new or [],
                   "best": prev_best, "isBest": score > (prev_best or 0),
                   "tier": tier(score, diff)})


_routes = {"new": new, "end": end}
register("breakout", routes=_routes, tier_fn=tier)
