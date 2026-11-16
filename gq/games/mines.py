# -*- coding: utf-8 -*-
"""gq.games.mines -- 扫雷（单人，服务端权威）

防伪等级 = 硬：雷图只在服务端（首击后才生成，避开首击 3×3，保证首击必安全；
四角也永不布雷——2026-11-16 用户提出，有玩家习惯先点四个角），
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
                    # 雷图 / 已开格 / 开始时刻都只在内存：一局最多活 30 分钟，落盘收益为零。
                    # 进程重启 = 这一局作废（token 查不到 → 400 让玩家重开），
                    # 而分数只在 click 判定终局的那一刻一次性写 state.json，不会留下半局脏账。

# 三档 (cols, rows, mines)：初级 9×9/10、中级 16×16/40、高级 30×16/99
# 高级是宽屏比例而不是方阵（30 列 16 行），前端网格必须按 cols/rows 铺，别写成正方形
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
    """某难度最快通关秒数 → 段位名；secs=None 表示该难度还没通关过。"""
    if secs is None:
        return "还没排过雷"
    for th, name in TIER_THRESH.get(diff, TIER_THRESH["inter"]):
        if secs <= th:
            return name
    return "瑟瑟发抖"


def _sweep():
    """惰性回收过期会话：只在 new 里扫，没有后台线程。

    过期会话本身无害（只是内存），真正的判据是 click 里 SESSIONS.get 落空 → 400 重开。
    """
    now = time.time()
    for k in [k for k, v in SESSIONS.items() if now - v["last"] > TTL]:
        del SESSIONS[k]


def _neighbors(x, y, cols, rows):
    """8 邻（不含自身），越界的直接跳过——扫雷和求解器共用这一份邻域定义。"""
    for dy in (-1, 0, 1):
        for dx in (-1, 0, 1):
            if dx == 0 and dy == 0:
                continue
            nx, ny = x + dx, y + dy
            if 0 <= nx < cols and 0 <= ny < rows:
                yield nx, ny


def new(handler, payload):
    """开局：只记难度和空棋盘，雷留到首击才埋（见 _gen_mines）；diff 非法一律降级初级，不报错。"""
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


def _corners(cols, rows):
    """四角坐标。四角永不出雷（2026-11-16 用户要求：有玩家就爱先点四个角）。

    只从布雷池里剔掉，不改首击保护区，也不喂给 _solvable：求解器只认玩家看得见的
    数字推理，四角是「白给的安全格」这层信息不参与免猜判定——多剔几个候选格既不会
    让盘面变得必须猜（池子远大于雷数），最多偶尔多重掷一两次，代价可忽略。
    """
    return {(0, 0), (cols - 1, 0), (0, rows - 1), (cols - 1, rows - 1)}


def _gen_mines(s, fx, fy):
    """首击后才埋雷：首击及其 8 邻必安全（首开=0），四角也不布雷。
    I-09 免猜：随机布雷后用 _solvable 试推全盘，必须猜的重掷（上限兜底，
    极端连败时退回纯随机，绝不卡死接口）。"""
    cols, rows, n = s["cols"], s["rows"], s["n"]
    # 首击 3×3 保护区 + 四角先从候选池里剔掉：首开必是 0 格，一次 flood 就能展开一片
    safe = {(fx, fy)} | set(_neighbors(fx, fy, cols, rows)) | _corners(cols, rows)
    pool = [(x, y) for y in range(rows) for x in range(cols) if (x, y) not in safe]
    k = min(n, len(pool))
    tries = 0
    # 200 次是「免猜率 vs 响应延迟」的折中：_solvable 每次都跑整盘模拟，不能无限重掷；
    # 连败就退回纯随机（见下面兜底），绝不把请求卡死
    for tries in range(1, 201):
        mines = set(random.sample(pool, k))
        if _solvable(cols, rows, mines, fx, fy):
            s["mines"] = mines
            s["start"] = time.time()
            return
    s["mines"] = set(random.sample(pool, k))  # 200 连败兜底（概率上几乎不可能走到）
    s["start"] = time.time()


# ---------- I-09 免猜求解器（纯标准库；只认 100% 确定推理，卡住=判死） ----------
def _solve_round(cols, rows, mines, opened, known):
    """一轮推理：从已开格建约束，Tier0 基础计数 + Tier1 子集消元 + 全局雷数。
    返回 (新安全格列表, 新雷格集合)；无进展返回 ([], set())。"""
    # 建约束：每个已开的数字格 → (未知邻格集合, 剩余雷数)
    cons = []
    for (cx, cy) in opened:
        # P2-13：剩余雷数 = 该格提示数 - 已知邻雷，不能把已知邻雷直接当提示数
        unk, cnt = [], _adjacent_mines(mines, cols, rows, cx, cy)
        for nx, ny in _neighbors(cx, cy, cols, rows):
            if (nx, ny) in known:
                cnt -= 1
            elif (nx, ny) not in opened:
                unk.append((nx, ny))
        if unk:
            cons.append((frozenset(unk), cnt))
    # 全局约束：所有未开未定格合计 = 剩余雷数（Tier3 思想的廉价版）
    rest = [(x, y) for y in range(rows) for x in range(cols)
            if (x, y) not in opened and (x, y) not in known]
    if rest:
        cons.append((frozenset(rest), len(mines) - len(known)))
    safes, newmines = set(), set()
    # Tier0：cnt==0 → 全安全；cnt==len → 全雷
    for cells, cnt in cons:
        if cnt == 0:
            safes |= cells
        elif cnt == len(cells):
            newmines |= cells
    # Tier1：成对子集消元（A ⊂ B → B-A 生成新约束，再走 Tier0 判定）
    for i, (a_cells, a_cnt) in enumerate(cons):
        # 24 是性能闸：全局约束把「所有未开格」并成一个大集合，让它参与两两消元会退化成
        # O(格数²)，所以只允许它走 Tier0 判定
        if len(a_cells) > 24:      # 全局大集合只参与 Tier0，省 O(C²) 的集合运算
            continue
        for b_cells, b_cnt in cons:
            if b_cells is a_cells or len(b_cells) > 24:
                continue
            if a_cells < b_cells:
                d_cells, d_cnt = b_cells - a_cells, b_cnt - a_cnt
                if d_cnt == 0:
                    safes |= d_cells
                elif d_cnt == len(d_cells):
                    newmines |= d_cells
    return safes, newmines


def _solvable(cols, rows, mines, fx, fy):
    """免猜判定：从首开起模拟一局，只用确定推理；推完全部安全格 = 免猜。"""
    opened, known = set(), set()
    # 首开必然是 0（3×3 保护），flood 展开用真实棋盘
    stack = [(fx, fy)]
    while stack:
        cx, cy = stack.pop()
        if (cx, cy) in opened or (cx, cy) in mines:
            continue
        opened.add((cx, cy))
        if _adjacent_mines(mines, cols, rows, cx, cy) == 0:
            stack.extend(_neighbors(cx, cy, cols, rows))
    total_safe = cols * rows - len(mines)
    while len(opened) < total_safe:
        safes, newmines = _solve_round(cols, rows, mines, opened, known)
        known |= newmines
        progress = False
        for (cx, cy) in safes:
            if (cx, cy) in opened or (cx, cy) in mines:
                continue
            progress = True
            stack = [(cx, cy)]
            while stack:  # 安全格照游戏规则 flood 展开
                px, py = stack.pop()
                if (px, py) in opened or (px, py) in mines:
                    continue
                opened.add((px, py))
                if _adjacent_mines(mines, cols, rows, px, py) == 0:
                    stack.extend(_neighbors(px, py, cols, rows))
        if not progress:
            # 确定推理卡住 = 下一步只能猜 → 判「不可解」，这一局要重掷；
            # 例外是刚好在最后一轮推完了全部安全格，那种情况也算过
            return len(opened) >= total_safe
    return True


def _adjacent_mines(mines, cols, rows, x, y):
    return sum(1 for nx, ny in _neighbors(x, y, cols, rows) if (nx, ny) in mines)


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
    """一次点击：首击埋雷 → flood 展开 → 判胜负；踩雷/通关都在这里当场结算并消费 token。"""
    token = str(payload.get("token", ""))
    s = SESSIONS.get(token)
    if not s:
        handler._json({"error": "这一局已经过期，重新开一局吧"}, 400)
        return
    # 先打心跳再校验坐标：手滑发来的坏包不该把这一局的 TTL 提前耗光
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
    # 延时布雷：第一次有效点击才定雷图，同时把 start 定在此刻——所以「先想清楚再点第一下」
    # 不吃亏；而在首击之前，服务端根本没有可泄露的雷图
    if s["mines"] is None:
        _gen_mines(s, x, y)
    # 已开格直接拒：让 opened 保持单调只增，「通关 = opened 数 == 安全格数」才成立
    if (x, y) in s["opened"]:
        handler._json({"error": "这格已经翻开了"}, 400)
        return
    if (x, y) in s["mines"]:
        # 踩雷：全场雷亮出来，辛苦费 1 分
        SESSIONS.pop(token, None)
        pid = s["pid"]
        gain = 0
        flag = {}
        with LOCK:
            data = load_state()
            name = pass_display(data, pid) if pid else None
            if pid:
                rec = pass_record(data, pid)
                # 辛苦费也走 curve_award（名义 1 分）；R2 越过单人阈值后 ×0.3 向下取整 = 0
                gain = grant_solo(data, pid, 1, out=flag)
                st_inc(rec, "mines_n")          # 踩雷也计一局（胜率分母）
                st_inc(rec, "mines_n_" + s["diff"])  # I-18：分难度局数（榜单分口径用）
                save_state(data)
        log_play("mines", pid, name, "lose-" + s["diff"],
                 int((time.time() - s["start"]) * 1000))
        handler._json({"mine": True, "over": True, "win": False, "gain": gain,
                       "hardship": bool(flag.get("hardship")),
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
    flag = {}
    with LOCK:
        data = load_state()
        name = pass_display(data, pid) if pid else None
        if pid:
            rec = pass_record(data, pid)
            # 顺序依赖：先留旧纪录，下面 st_min 会就地覆盖它，而战报与回包都要用旧值比
            prev_best = rec.get("st", {}).get("mines_best_" + s["diff"])
            st_min(rec, "mines_best_" + s["diff"], secs)
            st_inc(rec, "mines_n")              # 局数/胜数：胜率用
            st_inc(rec, "mines_w")
            st_inc(rec, "mines_n_" + s["diff"])  # I-18：分难度局数/胜场
            st_inc(rec, "mines_w_" + s["diff"])
            gain = grant_solo(data, pid, WIN_PTS[s["diff"]], out=flag)
            # 只有中/高级且真破纪录才上战报：9×9 刷起来太快，全上会把 feed 占满
            if s["diff"] in ("inter", "exp") and (prev_best is None or secs < prev_best):
                add_report(data, "{} 扫雷{}通关，{}秒".format(
                    name, DIFF_NAME[s["diff"]], secs), pid)
            check_ach(data, pid, rec)
            pts_total = rec.get("pts", 0)
            save_state(data)
    log_play("mines", pid, name, "win-" + s["diff"], int(secs * 1000))
    # best 回的是**旧**纪录（新纪录已经写进 rec）：前端拿它做「破纪录了吗」的对比，
    # 别改成 st 里的新值——那样前端永远显示「没破」
    handler._json({"cells": cells, "mine": False, "over": True, "win": True,
                   "secs": secs, "gain": gain, "hardship": bool(flag.get("hardship")),
                   "pts": pts_total,
                   "best": prev_best, "tier": tier(secs, s["diff"])})
