# -*- coding: utf-8 -*-
"""gq.games.lianli -- 连连看（2~4 人，限时计分，服务端权威）

规则（需求拍板）：
  1. 开局随机生成 8×8 方块图案矩阵（16 种图案 × 每种 4 张），外圈视为空边可借道。
  2. 玩家**轮流**行动：轮到谁，谁点两块同图方块，连线最多 2 个拐点即消除；
     消除成功 +10 分并换下一位；图案不同=换选新块、连不起来=保留原选择，都不换人。
  3. 回合 20 秒超时/掉线自动过给下一位；整局限时 180 秒，时间到或棋盘清空即结算，
     分数最高者胜。死局（无可消方块）自动洗牌（保持图案多重集不变），仍无解则提前结算。
  4. 观战：满员（4 人）加入自动落观战位；对局中未满员可中途加入（顶替离场行/追加新行）。

并发与安全：
  - 所有读改写都在 `with LOCK` 内（与 ddz/duel 同约定），选中态 room["sel"] 只存
    服务端——「同一方块被多人同时选中」在服务端根本不存在：非当前回合玩家的点击一律拒绝。
  - 前端点击带 busy 锁 + 服务端「再点一次=取消选择」幂等语义，双击/连点不炸。
  - 棋盘状态全量随 view 下发（grid 二维数组），客户端零本地推演，全端一致。

边界说明（改这里之前先看）：
  - app.py 零编辑：本模块底部 register() 自注册（pkgutil 扫描即 import）。
    /api/lianli/{create,join,start,click} 走注册表兜底分发，GET /api/lianli/state 走 state_fn。
  - join 的注册门禁读取本模块注册的 max_players；大厅入座与局中补位都需要注册，
    满员观战保持放行。
  - 段位走 tier_fn（st.ll_w 生涯胜场），首页段位榜不在 /api/leaderboard 白名单里，不下发。
"""
import random
import time
import traceback
import uuid
from collections import deque
from urllib.parse import parse_qs, urlparse

from gq.auth import pass_id
from gq.playlog import log_play
from gq.points import (add_report, avatar_of, check_ach, grant_daily,
                       nameplate_of, honor_of, pass_record, st_inc)
from gq.registry import register
from gq.rooms import (MAX_NAME, PRESENCE, alloc_code, beat, clean_game_rooms,
                      ensure_host, find_player, game_rooms, is_gone,
                      live_shared_room, prune_members, resume_player,
                      settle_shared_room)
from gq.store import LOCK, load_state, save_state

# ---------- 常量（改数值要同步 js/lianli.js 顶部的 LL_TOTAL / LL_ICON） ----------
LL_ROWS = 8              # 棋盘内圈行数（外圈再包一层空边，共 (rows+2)x(cols+2)）
LL_COLS = 8
LL_PATTERNS = 16         # 图案种数：8×8=64 张 = 16 种 × 每种恰好 4 张（偶数张才可能消完）
LL_PLAYER_MIN = 1        # 单人也能开（自己玩通关）；2~4 人则轮流对局
LL_PLAYER_MAX = 4
LL_GAME_SECS = 180       # 整局限时
LL_TURN_SECS = 20        # 每回合限时（超时/掉线自动过人）
LL_MATCH_PTS = 10        # 每消除一对的局内分
LL_CAP = 10              # ll 每日记分局数（次数墙，实发走收益曲线）
LL_PTS_1 = 8             # 结算站内分：冠军
LL_PTS_2 = 4             # 亚军
LL_PTS_3 = 2             # 其余
LL_SHUFFLE_TRIES = 12    # 死局洗牌上限：全绑在 LOCK 里，必须有限次
LL_LOG_KEEP = 30         # room["log"] 留尾条数（state.json 里别让日志无限长）

_DIRS = ((-1, 0), (1, 0), (0, -1), (0, 1))   # 上 下 左 右


def _safe(fn):
    """单游戏异常隔离（硬约束：防止单游戏异常拖垮整个服务）。

    包住每条路由：连连看内部抛任何异常都只回 500 JSON + 打栈，不影响其它游戏；
    回包前连接可能已被 handler 关掉，所以 _json 本身也要再兜一层。
    """
    # *args 兼容两种签名：路由 fn(h, payload) 与 state_fn(h)（注册表调用形态不同）
    def wrap(*args):
        try:
            return fn(*args)
        except Exception:
            traceback.print_exc()
            try:
                args[0]._json({"error": "连连看开小差了，请稍后再试"}, 500)
            except Exception:
                pass
    return wrap


# ---------- 棋盘与连线 ----------
def lianli_gen_board(rng):
    """开局发板：16 种图案各 4 张洗进 8×8；grid 带一圈 None 空边（连线借道用）。"""
    vals = [i % LL_PATTERNS for i in range(LL_ROWS * LL_COLS)]
    rng.shuffle(vals)
    grid = [[None] * (LL_COLS + 2) for _ in range(LL_ROWS + 2)]
    k = 0
    for r in range(1, LL_ROWS + 1):
        for c in range(1, LL_COLS + 1):
            grid[r][c] = vals[k]
            k += 1
    return grid


def lianli_path(grid, a, b):
    """经典连连看连线判定：a、b 两格之间找一条最多 2 个拐点的通路。

    grid 是带一圈 None 空边的 (rows+2)x(cols+2)；坐标含边框。可通行 = 空格，
    只有终点 b 本身例外（它是待消的方块）。0-1 BFS：直线走 0 拐点代价、转向 +1，
    代价封顶 2。返回拐点序列 [[r,c],...]（首尾即 a/b，画连线用），连不上返回 None。
    """
    H, W = len(grid), len(grid[0])
    ar, ac, br, bc = a[0], a[1], b[0], b[1]

    def free(r, c):
        return (r == br and c == bc) or grid[r][c] is None

    seen, parent = {}, {}
    dq = deque()
    for d, (dr, dc) in enumerate(_DIRS):
        r, c = ar + dr, ac + dc
        if 0 <= r < H and 0 <= c < W and free(r, c):
            st = (r, c, d)
            seen[st] = 0
            parent[st] = None
            dq.append((st, 0))
    goal = None
    while dq:
        st, cost = dq.popleft()
        if cost > seen.get(st, 99):
            continue
        r, c, d = st
        if r == br and c == bc:
            goal = st
            break
        for d2, (dr, dc) in enumerate(_DIRS):
            nr, nc = r + dr, c + dc
            if not (0 <= nr < H and 0 <= nc < W) or not free(nr, nc):
                continue
            ncost = cost + (0 if d2 == d else 1)
            if ncost > 2:
                continue
            nst = (nr, nc, d2)
            if ncost < seen.get(nst, 99):
                seen[nst] = ncost
                parent[nst] = st
                (dq.appendleft if ncost == cost else dq.append)((nst, ncost))
    if goal is None:
        return None
    cells = []
    st = goal
    while st is not None:
        cells.append((st[0], st[1]))
        st = parent[st]
    cells.append((ar, ac))
    cells.reverse()
    # 压成拐点：只保留方向变化的格子
    pts = [cells[0]]
    for i in range(1, len(cells) - 1):
        if (cells[i][0] - cells[i - 1][0], cells[i][1] - cells[i - 1][1]) != \
           (cells[i + 1][0] - cells[i][0], cells[i + 1][1] - cells[i][1]):
            pts.append(cells[i])
    pts.append(cells[-1])
    return [[r, c] for r, c in pts]


def lianli_positions(grid):
    return [(r, c) for r in range(len(grid)) for c in range(len(grid[0]))
            if grid[r][c] is not None]


def lianli_has_pair(grid):
    """场上是否还存在至少一对可消方块（同图 + 连线成立）。找到了立刻返回，不扫全表。"""
    by_val = {}
    for r, c in lianli_positions(grid):
        by_val.setdefault(grid[r][c], []).append((r, c))
    for cells in by_val.values():
        for i in range(len(cells)):
            for j in range(i + 1, len(cells)):
                if lianli_path(grid, cells[i], cells[j]) is not None:
                    return True
    return False


def lianli_shuffle(grid, rng):
    """死局洗牌：图案多重集不变，位置随机重排。返回洗完后是否存在可消对。"""
    pos = lianli_positions(grid)
    if len(pos) < 2:
        return False
    vals = [grid[r][c] for r, c in pos]
    for _ in range(LL_SHUFFLE_TRIES):
        rng.shuffle(vals)
        for (r, c), v in zip(pos, vals):
            grid[r][c] = v
        # 快路径：洗出相邻同图必可消，别急着跑 BFS 全扫
        cells = {}
        for r, c in pos:
            cells.setdefault(grid[r][c], []).append((r, c))
        for cs in cells.values():
            if any(abs(a[0] - b[0]) + abs(a[1] - b[1]) == 1 for i, a in enumerate(cs) for b in cs[i + 1:]):
                return True
        if lianli_has_pair(grid):
            return True
    return lianli_has_pair(grid)


# ---------- 流程 ----------
def lianli_dedupe(names, name, pid0):
    """同房重名自动加尾缀（阿伟·x7k3）：分数面板按 name 展示，重名会看不出谁是谁。"""
    if name not in names:
        return name
    cand = "%s·%s" % (name, (pid0 or uuid.uuid4().hex)[-4:])
    while cand in names:
        cand = "%s·%s" % (name, uuid.uuid4().hex[-4:])
    return cand


def lianli_active(room, now=None):
    return [p for p in room["players"] if not is_gone(p, now)]


def lianli_new_round(room, now):
    """开局/再来一局：清分、发板、计时（这里之后调用方负责 save_state）。"""
    room["gameNo"] = room.get("gameNo", 0) + 1
    room["status"] = "playing"
    room["rows"], room["cols"] = LL_ROWS, LL_COLS
    room["grid"] = lianli_gen_board(random.Random())
    room["sel"] = None
    room["last"] = None
    room["matchNo"] = 0
    room["endsAt"] = now + LL_GAME_SECS
    room["turnEndsAt"] = now + LL_TURN_SECS
    room["turn"] = 0
    for p in room["players"]:
        p["score"] = 0
        p.pop("rank", None)
    room["standings"] = []
    room["winners"] = []
    room["_gains"] = {}
    room["_hardship"] = {}
    room["log"] = ["第 {} 局开始：{} 先手 · {} · 每对 {} 分 · 限时 {} 秒".format(
        room["gameNo"], room["players"][0]["name"],
        "单人局，自己玩通关" if len(room["players"]) == 1 else "轮流对局",
        LL_MATCH_PTS, LL_GAME_SECS)]


def lianli_next_turn(room, now):
    """把回合交给下一位未离场玩家（轮流）。没有可行动的人返回 False（调用方结算）。"""
    players = room["players"]
    n = len(players)
    for step in range(1, n + 1):
        idx = (room["turn"] + step) % n
        p = players[idx]
        if not is_gone(p, now):
            room["turn"] = idx
            room["sel"] = None
            room["turnEndsAt"] = now + LL_TURN_SECS
            return True
    return False


def lianli_settle(room, data, reason):
    """结算：排名、站内分（grant_daily 次数墙 + 收益曲线）、战报、游玩日志。

    幂等：status 已是 over 直接返回（tick 与 click 两条路径都调也不会重结）。
    """
    if room["status"] == "over":
        return
    room["status"] = "over"
    room["endsAt"] = None
    room["turnEndsAt"] = None
    room["sel"] = None
    ranked = sorted(lianli_active(room), key=lambda p: -p.get("score", 0))
    top = ranked[0].get("score", 0) if ranked else 0
    winners = [p["name"] for p in ranked if p.get("score", 0) == top] if top > 0 else []
    gains, hards = {}, {}
    for i, p in enumerate(ranked):
        # 无人得分不发名次奖励：全员零分局不能按入座顺序分出冠军档
        pts = 0 if top <= 0 else (LL_PTS_1 if i == 0 else (LL_PTS_2 if i == 1 else LL_PTS_3))
        flag = {}
        got = grant_daily(data, p.get("pass"), "ll", LL_CAP, pts, out=flag) if pts else 0
        if got:
            gains[p["token"]] = got
            if flag.get("hardship"):
                hards[p["token"]] = True
        rec = pass_record(data, p.get("pass")) if p.get("pass") else None
        if rec:
            won = top > 0 and p.get("score", 0) == top
            st_inc(rec, "ll_m")
            if won:
                st_inc(rec, "ll_w")
            check_ach(data, p.get("pass"), rec)
            log_play("lianli", p.get("pass"), p["name"],
                     "win" if won else "lose", p.get("score", 0))
    room["_gains"] = gains
    room["_hardship"] = hards
    room["standings"] = [{"name": p["name"], "score": p.get("score", 0), "rank": i + 1,
                          "win": top > 0 and p.get("score", 0) == top}
                         for i, p in enumerate(ranked)]
    room["winners"] = winners
    room["log"].append("终局（{}）：{} {} 分登顶".format(
        reason, "、".join(winners) if winners else "无人得分", top))
    champ = ranked[0] if ranked and top > 0 else None
    if champ and champ.get("pass"):
        # 战报每人每天限一条：单人可反复开局，不限流会把首页战报刷满（同 duel 口径）
        rec = pass_record(data, champ["pass"])
        day = time.strftime("%Y-%m-%d")
        if rec.get("ll_rep") != day:
            rec["ll_rep"] = day
            add_report(data, "{} 连连看登顶（{} 分）".format(champ["name"], top),
                       champ.get("pass"))


def lianli_on_click(room, data, me, r, c, now):
    """当前回合玩家点一块方块。返回错误文案（路由回 400）或 None（成功，调用方落盘）。

    全部判定只信服务端状态：轮次、坐标、是否已消、连线，客户端传的只是「申请」。
    选中语义：首点=选中；再点同一块=取消（双击兜底）；点不同图=改选；同图连不上=报错保留原选择。
    """
    if room["status"] != "playing":
        return "对局不在进行中"
    players = room["players"]
    if not (0 <= room["turn"] < len(players)):
        return "回合状态异常，等下一拍自动恢复"
    if players[room["turn"]]["token"] != me["token"]:
        return "还没轮到你"
    if not (1 <= r <= room["rows"] and 1 <= c <= room["cols"]):
        return "方块坐标超出棋盘"
    grid = room["grid"]
    if grid[r][c] is None:
        return "这个方块已经消掉了"
    sel = room.get("sel")
    if sel and sel[0] == r and sel[1] == c:
        room["sel"] = None
        return None
    if not sel:
        room["sel"] = [r, c]
        return None
    if grid[sel[0]][sel[1]] != grid[r][c]:
        room["sel"] = [r, c]      # 图案不同：改选新块（不耗回合，回合超时才换人）
        return None
    path = lianli_path(grid, sel, [r, c])
    if path is None:
        return "这两个方块连不起来（最多 2 个拐点）"
    a = [sel[0], sel[1]]
    grid[a[0]][a[1]] = None
    grid[r][c] = None
    room["sel"] = None
    me["score"] = me.get("score", 0) + LL_MATCH_PTS
    room["matchNo"] = room.get("matchNo", 0) + 1
    room["last"] = {"id": room["matchNo"], "a": a, "b": [r, c],
                    "pts": path, "name": me["name"]}
    room["log"].append("{} 消除一对 +{}".format(me["name"], LL_MATCH_PTS))
    del room["log"][:-LL_LOG_KEEP]
    remaining = len(lianli_positions(grid))
    if remaining == 0:
        lianli_settle(room, data, "棋盘清空")
        return None
    if not lianli_has_pair(grid):
        if lianli_shuffle(grid, random.Random()):
            room["log"].append("无可消方块，自动洗牌")
        else:
            room["log"].append("洗牌后仍无可消方块，提前结算")
            lianli_settle(room, data, "无解洗牌")
            return None
    lianli_next_turn(room, now)
    return None


def lianli_tick(room, data, now):
    """state 轮询的惰性推进（无后台线程，全靠轮询触发）：整局超时结算、
    回合超时/当前玩家掉线自动过人。返回 True = 房间有变化（调用方据此 save）。"""
    if room["status"] != "playing":
        return False
    if room.get("endsAt") and now >= room["endsAt"]:
        lianli_settle(room, data, "时间到")
        return True
    players = room["players"]
    if not (0 <= room["turn"] < len(players)):
        room["turn"] = 0
    cur = players[room["turn"]]
    if is_gone(cur, now) or (room.get("turnEndsAt") and now >= room["turnEndsAt"]):
        if is_gone(cur, now):
            room["log"].append("{} 离场，自动过回合".format(cur["name"]))
        if not lianli_next_turn(room, now):
            lianli_settle(room, data, "没有可行动的玩家")
        return True
    return False


# ---------- 视图 ----------
def lianli_view(r, code, token, now=None, data=None):
    """房间视图：棋盘全量下发（所有客户端同源一致）；sel/last 供高亮与连线动画。"""
    now = now or time.time()
    pres = PRESENCE.setdefault(code, {})
    if token:
        beat(pres, code, token)
    prune_members(pres)
    members = pres.get("members", {})
    me = find_player(r, token) if token else None
    cur = None
    if r["status"] == "playing" and 0 <= r["turn"] < len(r["players"]):
        cur = r["players"][r["turn"]]
    grid = r.get("grid") or []
    st = {"code": code, "status": r["status"], "gameNo": r.get("gameNo", 0),
          "host": bool(token and token == r.get("host")),   # 房主标记：开局/再来一局按钮靠它
          "rows": r.get("rows", LL_ROWS), "cols": r.get("cols", LL_COLS),
          "grid": grid, "sel": r.get("sel"), "last": r.get("last"),
          "remaining": len(lianli_positions(grid)) if grid else 0,
          "players": [{"name": p["name"], "av": avatar_of(data, p.get("pass")),
                       "pid": p.get("pass") or None,
                       "np": nameplate_of(data, p.get("pass")),
                       "h": honor_of(data, p.get("pass")),
                       "here": p["token"] in members, "left": bool(p.get("left")),
                       "score": p.get("score", 0), "rank": p.get("rank"),
                       "isTurn": bool(cur and cur["token"] == p["token"])}
                      for p in r["players"]],
          "turnName": cur["name"] if cur else "",
          "turnEndsAt": int(r["turnEndsAt"] * 1000) if r.get("turnEndsAt") else None,
          "endsAt": int(r["endsAt"] * 1000) if r.get("endsAt") else None,
          "log": r.get("log", [])[-8:], "serverNow": int(now * 1000)}
    if me:
        st["you"] = {"name": me["name"], "score": me.get("score", 0),
                     "isTurn": bool(cur and cur["token"] == token)}
    if r["status"] == "over":
        st["standings"] = r.get("standings", [])
        st["winners"] = r.get("winners", [])
        st["myGain"] = (r.get("_gains") or {}).get(token, 0)
        st["myHardship"] = bool((r.get("_hardship") or {}).get(token))
    return st


# ---------- 路由（create/join/start/click 全部 fn(h, payload)，注册表兜底分发） ----------

@_safe
def lianli_create(h, payload):
    """建房：抽房号、房主入座。整段在 LOCK 内，load→改→save 不给别的请求插队。"""
    name = str(payload.get("name", "")).strip()[:MAX_NAME]
    if not name:
        h._json({"error": "先起个名字"}, 400)
        return
    with LOCK:
        data = load_state()
        rooms = game_rooms(data, "lianli")
        clean_game_rooms(rooms, "lianli")
        code = alloc_code(data)
        if not code:
            h._json({"error": "房间号抽不出来了，再试一次"}, 400)
            return
        token = uuid.uuid4().hex
        pid0 = pass_id(payload)
        if pid0:
            pass_record(data, pid0)["name"] = name
        rooms[code] = {"code": code, "created": time.time(), "activity": time.time(),
                       "host": token, "status": "lobby", "gameNo": 0,
                       "rows": LL_ROWS, "cols": LL_COLS,
                       "players": [{"token": token, "name": name, "pass": pid0, "score": 0}],
                       "turn": 0, "grid": [], "sel": None, "last": None,
                       "endsAt": None, "turnEndsAt": None, "matchNo": 0,
                       "log": [], "standings": [], "winners": [],
                       "_gains": {}, "_hardship": {}}
        save_state(data)
        h._json({"room": code, "token": token,
                 "state": lianli_view(rooms[code], code, token, data=data)})
    return


@_safe
def lianli_join(h, payload):
    """进房。分支顺序不能乱：原 token 续座 → 同通行证还原 → 对局中补位/观战 → 大厅入座。

    连连看没有手牌，对局中中途加入 = 空位就上（分数从 0 起）、满 4 人落观战位（需求拍板）。
    """
    name = str(payload.get("name", "")).strip()[:MAX_NAME]
    code = str(payload.get("room", "")).strip()
    tok = str(payload.get("token", ""))
    if not name:
        h._json({"error": "先起个名字"}, 400)
        return
    with LOCK:
        data = load_state()
        room = live_shared_room(data, "lianli", code)
        if room is None:
            h._json({"error": "房间不存在，或已经过期"}, 404)
            return
        now = time.time()
        me = find_player(room, tok) if tok else None
        if me:
            # 刷新/断线回来：连连看没有「手牌要保」，直接 force 复活座位（分数还在）
            resume_player(me, room, now, force=True)
            room["activity"] = now
            save_state(data)
            h._json({"room": code, "token": tok, "state": lianli_view(room, code, tok, now, data=data)})
            return
        settle_shared_room(data, "lianli", room, code, now)   # 宽限已过的幽灵先转终态
        pid0 = pass_id(payload)
        # I-37 同款：同一通行证一间房只占一个位，绝不复制出第二个自己
        _same = next((p for p in room["players"] if pid0 and p.get("pass") == pid0), None)
        if _same is not None:
            resume_player(_same, room, now, force=True)
            token = uuid.uuid4().hex
            _same["token"] = token
            _same["name"] = lianli_dedupe(
                [p["name"] for p in room["players"] if p is not _same], name, pid0)
            room["activity"] = now
            save_state(data)
            h._json({"room": code, "token": token, "state": lianli_view(room, code, token, now, data=data)})
            return
        active = lianli_active(room, now)
        if len(active) >= LL_PLAYER_MAX:
            h._json({"spectator": True, "room": code,
                     "state": lianli_view(room, code, None, now, data=data)})
            return
        token = uuid.uuid4().hex
        if pid0:
            pass_record(data, pid0)["name"] = name
        name = lianli_dedupe([p["name"] for p in active], name, pid0)
        if room["status"] == "playing":
            # 对局中补位：优先顶替已离场的行（行数不涨，回合下标稳定），没有才追加
            vac = next((p for p in room["players"] if is_gone(p, now)), None)
            if vac is not None:
                vac.update({"token": token, "name": name, "pass": pid0, "score": 0})
                for k in ("left", "left_at", "grace_until", "was_host"):
                    vac.pop(k, None)
            else:
                room["players"].append({"token": token, "name": name, "pass": pid0, "score": 0})
            room["log"].append("{} 中途加入（{} 分起评）".format(name, LL_MATCH_PTS))
        else:
            room["players"].append({"token": token, "name": name, "pass": pid0, "score": 0})
        ensure_host(room, code)
        room["activity"] = now
        save_state(data)
        h._json({"room": code, "token": token, "state": lianli_view(room, code, token, now, data=data)})
    return


@_safe
def lianli_start(h, payload):
    """房主开局（或再来一局）。开局是唯一安全的清人点：宽限已过的离场行在这里删。"""
    code, token = str(payload.get("room", "")), str(payload.get("token", ""))
    with LOCK:
        data = load_state()
        room = live_shared_room(data, "lianli", code)
        me = find_player(room, token) if room else None
        if room is None or me is None:
            h._json({"error": "房间不存在，或你不在座位上"}, 404)
            return
        if is_gone(me):
            h._json({"error": "你已经离开这局了"}, 403)
            return
        if room["status"] == "playing":
            h._json({"error": "对局已经在进行中"}, 400)
            return
        if token != room["host"]:
            h._json({"error": "等房主开局"}, 403)
            return
        room["players"] = lianli_active(room)
        if len(room["players"]) < LL_PLAYER_MIN:
            h._json({"error": "房间里一个人都没有，先入座再开局"}, 400)
            return
        ensure_host(room, code)
        now = time.time()
        lianli_new_round(room, now)
        room["activity"] = now
        save_state(data)
        h._json({"state": lianli_view(room, code, token, now, data=data)})
    return


@_safe
def lianli_click(h, payload):
    """点方块。防并发三件套全在这里：LOCK 串行化 + 只认当前回合玩家 + sel 幂等语义。"""
    code, token = str(payload.get("room", "")), str(payload.get("token", ""))
    try:
        r, c = int(payload.get("r")), int(payload.get("c"))
    except (TypeError, ValueError):
        h._json({"error": "方块坐标不对"}, 400)
        return
    with LOCK:
        data = load_state()
        room = live_shared_room(data, "lianli", code)
        me = find_player(room, token) if room else None
        if room is None or me is None:
            h._json({"error": "房间不存在，或你不在座位上"}, 404)
            return
        if is_gone(me):
            h._json({"error": "你已经离开这局了"}, 403)
            return
        now = time.time()
        err = lianli_on_click(room, data, me, r, c, now)
        if err:
            h._json({"error": err}, 400)
            return
        room["activity"] = now
        save_state(data)
        h._json({"state": lianli_view(room, code, token, now, data=data)})
    return


@_safe
def lianli_state(h):
    """GET /api/lianli/state：轮询即心跳，顺手做三件惰性推进——回收过期房、
    撤销宽限期内的离开、结算/过回合到点的局。没有后台线程，全靠这一处触发。"""
    qs = parse_qs(urlparse(h.path).query)
    code, token = qs.get("room", [""])[0], qs.get("token", [""])[0]
    with LOCK:
        data = load_state()
        room = live_shared_room(data, "lianli", code)
        if room is None:
            PRESENCE.pop(code, None)
            h._json({"error": "房间不存在，或已经过期"}, 404)
            return
        me = find_player(room, token) if token else None
        now = time.time()
        settled = settle_shared_room(data, "lianli", room, code, now)
        # force 复活：连连看没有「手牌要保」，token 就是座位凭证——刷新后隔了宽限期
        # 才回到房间的玩家也直接续坐（带原分数），别让座位卡死在「离场」态点不了
        resumed = bool(me and resume_player(me, room, now, force=True))
        ticked = lianli_tick(room, data, now)
        # 只有真推进了才落盘：state 每秒被全站轮询，无条件 save 会把 state.json 写穿
        if ticked or resumed or settled:
            save_state(data)
        h._json({"state": lianli_view(room, code, token, now, data=data)})
    return


_routes = {"create": lianli_create, "join": lianli_join,
           "start": lianli_start, "click": lianli_click}


# ---------- 段位（st.ll_w 生涯胜场；进个人档案 tiers 视图由 app.py 查表调用） ----------
LL_TIERS = ((20, "眼疾手快"), (10, "火眼金睛"), (4, "连连好手"), (1, "初窥门径"), (0, "刚上桌"))

def lianli_tier(wins):
    """按生涯胜场出段位名；0 胜 = 还没赢过。"""
    for th, nm in LL_TIERS:
        if wins >= th:
            return nm
    return "刚上桌"


# import 即自注册（app.py 的 pkgutil 扫描兜底分发，app.py 零编辑）
register("lianli", routes=_routes, state_fn=lianli_state, room_game=True,
         tier_fn=lianli_tier, max_players=LL_PLAYER_MAX)
