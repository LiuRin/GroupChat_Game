# -*- coding: utf-8 -*-
"""gq.games.mines -- 扫雷（单人，服务端权威）

防伪等级 = 硬：雷图只在服务端（首击后才生成，避开首击 3×3，保证首击必安全），
客户端每次点击上报坐标，服务端 flood fill 返回翻开的格子；计时也在服务端
（首击到最后一击）。插旗纯前端显示，不影响判卷。

流程：
  POST /api/mines/new   {diff: beg|inter|exp} → {token, cols, rows, mines}
  POST /api/mines/click {token, x, y} → {cells:[{x,y,n}], mine, over, win?, secs?, gain?, best?}
胜利/踩雷都在服务端当场结算：grant_solo（初 5 / 中 10 / 高 15，踩雷 1 分辛苦费）、
st_min 记各难度最快、check_ach、log_play。
"""
import random
import time
import uuid

from gq.auth import pass_id
from gq.playlog import log_play
from gq.points import (add_report, check_ach, grant_solo, pass_display,
                       pass_record, st_inc, st_min)
from gq.store import LOCK, load_state, save_state

TTL = 1800.0        # 一局扫雷可能挂机想很久，30 分钟
SESSIONS = {}       # token -> 局内状态

DIFFS = {"beg": (9, 9, 10), "inter": (16, 16, 40), "exp": (30, 16, 99)}
WIN_PTS = {"beg": 5, "inter": 10, "exp": 15}
DIFF_NAME = {"beg": "初级", "inter": "中级", "exp": "高级"}


# 段位按各难度最快通关时间排（阈值各难度独立标定）
TIER_THRESH = {
    "beg":   ((5, "扫雷机器人"), (10, "雷区老手"), (20, "小心翼翼"), (45, "步步惊心"), (10 ** 9, "瑟瑟发抖")),
    "inter": ((12, "扫雷机器人"), (30, "雷区老手"), (60, "小心翼翼"), (120, "步步惊心"), (10 ** 9, "瑟瑟发抖")),
    "exp":   ((70, "扫雷机器人"), (150, "雷区老手"), (280, "小心翼翼"), (480, "步步惊心"), (10 ** 9, "瑟瑟发抖")),
}


def tier(secs, diff="inter"):
    if secs is None:
        return "还没排过雷"
    for th, name in TIER_THRESH.get(diff, TIER_THRESH["inter"]):
        if secs <= th:
            return name
    return "瑟瑟发抖"


def _sweep():
    now = time.time()
    for k in [k for k, v in SESSIONS.items() if now - v["last"] > TTL]:
        del SESSIONS[k]


def _neighbors(x, y, cols, rows):
    for dy in (-1, 0, 1):
        for dx in (-1, 0, 1):
            if dx == 0 and dy == 0:
                continue
            nx, ny = x + dx, y + dy
            if 0 <= nx < cols and 0 <= ny < rows:
                yield nx, ny


def new(handler, payload):
    diff = str(payload.get("diff", "beg"))
    if diff not in DIFFS:
        diff = "beg"
    pid = pass_id(payload)
    _sweep()
    cols, rows, n_mines = DIFFS[diff]
    token = uuid.uuid4().hex
    SESSIONS[token] = {"diff": diff, "cols": cols, "rows": rows, "n": n_mines,
                       "mines": None, "opened": set(), "start": None,
                       "pid": pid, "last": time.time()}
    handler._json({"token": token, "diff": diff, "cols": cols, "rows": rows,
                   "mines": n_mines})


def _gen_mines(s, fx, fy):
    """首击后才埋雷：首击及其 8 邻必安全。"""
    cols, rows, n = s["cols"], s["rows"], s["n"]
    safe = {(fx, fy)} | set(_neighbors(fx, fy, cols, rows))
    pool = [(x, y) for y in range(rows) for x in range(cols) if (x, y) not in safe]
    s["mines"] = set(random.sample(pool, min(n, len(pool))))
    s["start"] = time.time()


def _adjacent(s, x, y):
    return sum(1 for nx, ny in _neighbors(x, y, s["cols"], s["rows"]) if (nx, ny) in s["mines"])


def _flood(s, x, y):
    """BFS 翻开：从 (x,y) 起，0 格自动扩到邻居。返回本次翻开的格子列表。"""
    out, stack = [], [(x, y)]
    while stack:
        cx, cy = stack.pop()
        if (cx, cy) in s["opened"] or (cx, cy) in s["mines"]:
            continue
        s["opened"].add((cx, cy))
        n = _adjacent(s, cx, cy)
        out.append({"x": cx, "y": cy, "n": n})
        if n == 0:
            stack.extend(_neighbors(cx, cy, s["cols"], s["rows"]))
    return out


def click(handler, payload):
    token = str(payload.get("token", ""))
    s = SESSIONS.get(token)
    if not s:
        handler._json({"error": "这一局已经过期，重新开一局吧"}, 400)
        return
    s["last"] = time.time()
    try:
        x, y = int(payload.get("x")), int(payload.get("y"))
    except (TypeError, ValueError):
        handler._json({"error": "坐标不对"}, 400)
        return
    cols, rows = s["cols"], s["rows"]
    if not (0 <= x < cols and 0 <= y < rows):
        handler._json({"error": "坐标不对"}, 400)
        return
    if s["mines"] is None:
        _gen_mines(s, x, y)
    if (x, y) in s["opened"]:
        handler._json({"error": "这格已经翻开了"}, 400)
        return
    if (x, y) in s["mines"]:
        # 踩雷：全场雷亮出来，辛苦费 1 分
        SESSIONS.pop(token, None)
        pid = s["pid"]
        gain = 0
        with LOCK:
            data = load_state()
            name = pass_display(data, pid) if pid else None
            if pid:
                rec = pass_record(data, pid)
                gain = grant_solo(data, pid, 1)
                st_inc(rec, "mines_n")          # 踩雷也计一局（胜率分母）
                st_inc(rec, "mines_n_" + s["diff"])  # I-18：分难度局数（榜单分口径用）
                save_state(data)
        log_play("mines", pid, name, "lose-" + s["diff"],
                 int((time.time() - s["start"]) * 1000))
        handler._json({"mine": True, "over": True, "win": False, "gain": gain,
                       "mines": [{"x": mx, "y": my} for mx, my in s["mines"]]})
        return
    cells = _flood(s, x, y)
    won = len(s["opened"]) == cols * rows - s["n"]
    if not won:
        handler._json({"cells": cells, "mine": False, "over": False})
        return
    # 通关：服务端计时（首击 → 此刻）
    secs = round(time.time() - s["start"], 2)
    SESSIONS.pop(token, None)
    pid = s["pid"]
    gain, pts_total, prev_best = 0, None, None
    with LOCK:
        data = load_state()
        name = pass_display(data, pid) if pid else None
        if pid:
            rec = pass_record(data, pid)
            prev_best = rec.get("st", {}).get("mines_best_" + s["diff"])
            st_min(rec, "mines_best_" + s["diff"], secs)
            st_inc(rec, "mines_n")              # 局数/胜数：胜率用
            st_inc(rec, "mines_w")
            st_inc(rec, "mines_n_" + s["diff"])  # I-18：分难度局数/胜场
            st_inc(rec, "mines_w_" + s["diff"])
            gain = grant_solo(data, pid, WIN_PTS[s["diff"]])
            if s["diff"] in ("inter", "exp") and (prev_best is None or secs < prev_best):
                add_report(data, "{} 扫雷{}通关，{}秒".format(
                    name, DIFF_NAME[s["diff"]], secs), pid)
            check_ach(data, pid, rec)
            pts_total = rec.get("pts", 0)
            save_state(data)
    log_play("mines", pid, name, "win-" + s["diff"], int(secs * 1000))
    handler._json({"cells": cells, "mine": False, "over": True, "win": True,
                   "secs": secs, "gain": gain, "pts": pts_total,
                   "best": prev_best, "tier": tier(secs, s["diff"])})
