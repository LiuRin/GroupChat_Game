#!/usr/bin/env python
"""仓库内场景回归（秒级、不碰 state.json）：覆盖 2026-11-07 复核批次的修复。

覆盖：
  MJ 杠后总张数 15（加杠 / 抢杠窗口全员过 / 窗口期和牌 / 暗杠两路径）+ 流局清快照；
  五个房间游戏房主不悬空、房主不在场时开局 400（不是 403）；五子棋座位不残留；
  画猜 D-01 补笔（since=5 含 [5,6]、单间隔 12 笔、不重发、跨轮清理）；
  画猜作品白名单（拒 svg / 放行 png）；卧底 left 不算在场。

用法：python scenario_tests.py      全绿退出码 0，任何 FAIL 退出码 1。
进程内状态使用内存字典、游玩日志使用内存库；HTTP 子进程的状态与日志均写临时目录。
"""
import contextlib
import http.client
import io
import json
import os
import shutil
import socket
import sqlite3
import subprocess
import sys
import tempfile
import time
import traceback
from unittest.mock import Mock, patch as mock_patch

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))  # 项目根（本文件在 tests/）

sys.path.insert(0, ROOT)

import gq.rooms as R
import gq.games.draw as D
import gq.games.spy as SP
import gq.games.duel as DU
import gq.games.gomoku as GK
import gq.games.memory as MEM
import gq.games.hongbao as HB
from gq.games import mj as MJ
import app
from gq import playlog

RESULTS = []


def rec(name, ok, detail=""):
    RESULTS.append((name, bool(ok), detail))
    print(("PASS " if ok else "FAIL ") + name + ("  :: " + detail if detail else ""))


class H:
    """路由处理器的假接收端：只记最后一次 _json/_send；path 供 start 类路由分流。"""

    def __init__(self, path="/api/x/start"):
        self.path = path
        self.resp = None

    def _json(self, obj, status=200):
        self.resp = (status, obj)

    def _send(self, status, body, ctype=None):
        self.resp = (status, body)


def status(h, default=0):
    return (h.resp or (default, {}))[0]


def body(h):
    return (h.resp or (0, {}))[1]


def patch(mod, store):
    """把模块的存盘入口换成内存字典（LOCK 换成无锁上下文）。"""
    mod.load_state = lambda: store
    mod.save_state = lambda data: None
    if hasattr(mod, "LOCK"):
        mod.LOCK = contextlib.nullcontext()


class Alloc:
    def __init__(self):
        self.used = set()

    def take(self, ty, n=1):
        out = []
        for k in range(4):
            t = ty * 4 + k
            if t not in self.used:
                self.used.add(t)
                out.append(t)
                if len(out) == n:
                    return out
        raise RuntimeError("type %d exhausted" % ty)

    def hand(self, types):
        out = []
        for ty in types:
            out += self.take(ty)
        return out

    def free(self, n):
        out = []
        for t in range(136):
            if t not in self.used:
                self.used.add(t)
                out.append(t)
                if len(out) == n:
                    return out
        raise RuntimeError("no free ids")


DATA = {"passes": {}, "profiles": {}, "users": {}, "messages": [], "scores": [], "hidden": []}


def now():
    return time.time()


# ============ 1. 麻将：杠后张数 / 抢杠快照 ============
def base_room(tokens, code="9999"):
    room = MJ.mj_room(code, tokens[0], "P0", None)
    for i, t in enumerate(tokens[1:], 1):
        room["players"].append({"token": t, "name": "P%d" % i, "pass": None, "score": 0})
    room.update({"status": "playing", "phase": "discard", "turn": 0, "points": [25000] * 4,
                 "hands": {t: [] for t in tokens}, "melds": {t: [] for t in tokens},
                 "rivers": {t: [] for t in tokens}, "riichi": {t: False for t in tokens},
                 "ippatsu": {t: False for t in tokens}, "furiten": {t: False for t in tokens},
                 "daburu": {t: False for t in tokens}, "firstDiscards": [], "firstAround": 0,
                 "log": [], "standings": [], "_gains": {}, "honba": 0, "kyoutaku": 0,
                 "dealer": 0, "totalHands": 8, "wall": [], "deadwall": [], "gameNo": 1,
                 "hand": 0, "rinshan": False, "turnDeadline": time.time() + 900})
    return room


def m04_room(al, with_ron):
    room = base_room(("t0", "t1", "t2", "t3"))
    x = al.take(1, 1)[0]
    d0 = al.take(33, 1)[0]
    room["melds"]["t0"] = [{"type": "pon", "tiles": al.take(1, 3), "opened": True, "from": 2}]
    room["hands"]["t0"] = al.hand([2, 3, 10, 11, 12, 19, 20, 21, 23]) + [x]
    room["drawn"] = d0
    room["hands"]["t1"] = al.hand([2, 3, 10, 11, 12, 19, 20, 21, 23, 24, 25, 22, 22] if with_ron
                                  else [4, 5, 6, 7, 8, 13, 14, 15, 16, 26, 27, 28, 29])
    room["hands"]["t2"] = al.hand([4, 5, 6, 7, 8, 13, 14, 15, 16, 26, 27, 28, 29])
    room["hands"]["t3"] = al.hand([5, 6, 7, 8, 13, 14, 15, 16, 18, 26, 27, 28, 29])
    room["wall"] = al.free(20)
    room["deadwall"] = al.free(14)
    return room, x, d0


def total_tiles(room):
    """杠后该玩家总张数 = 手牌 + 摸牌 + 副露（应 15 = 13 + 杠 +1 岭上）。"""
    meld = sum(len(m["tiles"]) for m in (room["melds"].get("t0") or []))
    return len(room["hands"]["t0"]) + (1 if room.get("drawn") is not None else 0) + meld


def test_mj():
    # 1a 加杠直通道（没人能抢，直接 _finish_kakan）
    al = Alloc(); room, x, d0 = m04_room(al, with_ron=False)
    err = MJ.mj_kakan(room, DATA, room["players"][0], x, now())
    rec("MJ 加杠后总张数=15", err is None and d0 in room["hands"]["t0"] and total_tiles(room) == 15,
        "err=%r total=%d" % (err, total_tiles(room)))

    # 1b 抢杠窗口全员过（M-04 核心）
    al = Alloc(); room, x, d0 = m04_room(al, with_ron=True)
    MJ.mj_kakan(room, DATA, room["players"][0], x, now())
    for seat in list(room["pending"]["offers"].keys()):
        MJ.mj_act(room, DATA, room["players"][seat], {"kind": "pass"}, now())
    rec("MJ 抢杠窗口全员过：总张数=15", d0 in room["hands"]["t0"] and total_tiles(room) == 15,
        "total=%d stash=%r" % (total_tiles(room), room.get("_kakanDrawn")))

    # 1c 抢杠窗口被和：手局结束、快照清空、点数守恒
    al = Alloc(); room, x, d0 = m04_room(al, with_ron=True)
    MJ.mj_kakan(room, DATA, room["players"][0], x, now())
    ok = [s for s in room["pending"]["offers"] if "ron" in room["pending"]["offers"][s]]
    won = False
    if ok:
        MJ.mj_act(room, DATA, room["players"][ok[0]], {"kind": "ron"}, now())
        won = room["status"] != "playing" or room["phase"] != "call"
    rec("MJ 抢杠窗口和牌：快照清空+点数守恒", bool(ok) and won and room.get("_kakanDrawn") is None
        and sum(room["points"]) == 100000,
        "offers=%s won=%s stash=%r total=%d" % (ok, won, room.get("_kakanDrawn"), sum(room["points"])))

    # 1d 暗杠两条路径：第 4 张来自摸牌 / 四张全在手
    for from_drawn in (True, False):
        al = Alloc(); room = base_room(("t0", "t1", "t2", "t3"))
        if from_drawn:
            room["hands"]["t0"] = al.hand([2, 3, 10, 11, 12, 19, 20, 21, 23, 24]) + al.take(1, 3)
            tile = al.take(1, 1)[0]
            room["drawn"] = tile
        else:
            x4 = al.take(1, 4)
            room["hands"]["t0"] = al.hand([2, 3, 10, 11, 12, 19, 20, 21, 23]) + x4
            room["drawn"] = al.take(33, 1)[0]
            tile = x4[0]
        for t in ("t1", "t2", "t3"):
            room["hands"][t] = al.hand([5, 6, 7, 8, 13, 14, 15, 16, 25, 26, 27, 28, 29])
        room["wall"] = al.free(20); room["deadwall"] = al.free(14)
        err = MJ.mj_ankan(room, DATA, room["players"][0], tile, now())
        rec("MJ 暗杠(%s)总张数=15" % ("摸第4张" if from_drawn else "4张在手"),
            err is None and total_tiles(room) == 15, "err=%r total=%d" % (err, total_tiles(room)))

    # 1e 流局/荒牌流局必须丢弃抢杠快照
    for name, fn in (("途中流局", lambda r: MJ.mj_abortive(r, DATA, "test", now())),
                     ("荒牌流局", lambda r: MJ.mj_ryuukyoku(r, DATA, now()))):
        room = base_room(("t0", "t1", "t2", "t3"))
        room["_kakanDrawn"] = 132
        try:
            fn(room)
            rec("MJ %s后 _kakanDrawn 为空" % name, room.get("_kakanDrawn") is None,
                "stash=%r" % room.get("_kakanDrawn"))
        except Exception as exc:
            rec("MJ %s后 _kakanDrawn 为空" % name, False, repr(exc))


# ============ 1.5 麻将 AI 补位（2026-11-12 拍板：1 人 + 3 AI、启发式 v1） ============
def ai_base_room():
    """座 0 人类 + 座 1-3 AI 的四座房（形状同 base_room，键按各座位 token）。"""
    room = MJ.mj_room("8888", "h", "人类", None)
    room["players"] += [MJ.mj_bot_player(i) for i in range(3)]
    toks = [p["token"] for p in room["players"]]
    room.update({"status": "playing", "phase": "discard", "turn": 0, "points": [25000] * 4,
                 "hands": {t: [] for t in toks}, "melds": {t: [] for t in toks},
                 "rivers": {t: [] for t in toks}, "riichi": {t: False for t in toks},
                 "ippatsu": {t: False for t in toks}, "furiten": {t: False for t in toks},
                 "daburu": {t: False for t in toks}, "firstDiscards": [], "firstAround": 0,
                 "log": [], "standings": [], "_gains": {}, "honba": 0, "kyoutaku": 0,
                 "dealer": 0, "totalHands": 8, "wall": [], "deadwall": [], "gameNo": 1,
                 "hand": 0, "rinshan": False, "turnDeadline": time.time() + 900})
    return room


# ============ 1.4 麻将界面报障批（2026-11-15）：加杠幽灵按钮 / 荣和同屏碰 / 结算副露 / 末局结算页 ============
def test_mj_ui_fixes():
    # 3a 加杠候选曾经拿 34 型比 136 id：碰六萬(34型=5) + 手里单张二萬(id=5) 会亮「加杠 2万」
    al = Alloc()
    room = base_room(("t0", "t1", "t2", "t3"))
    room["melds"]["t0"] = [{"type": "pon", "tiles": al.take(5, 3), "opened": True, "from": 2}]
    room["hands"]["t0"] = al.hand([2, 3, 10, 11, 12, 19, 20, 21, 23]) + [al.take(1, 1)[0]]
    room["drawn"] = al.take(33, 1)[0]
    st = MJ.mj_view(room, "9999", "t0")
    rec("MJ 加杠候选不再拿 34 型撞 136 id（碰六萬+单张二萬没按钮）",
        st["you"]["opts"]["kakan"] == [], "kakan=%r" % (st["you"]["opts"]["kakan"],))

    # 3b 真加杠（碰 8m + 手里第 4 张）仍然要给按钮，且给的是 136 id
    al = Alloc()
    room = base_room(("t0", "t1", "t2", "t3"))
    room["melds"]["t0"] = [{"type": "pon", "tiles": al.take(7, 3), "opened": True, "from": 2}]
    last = al.take(7, 1)[0]
    room["hands"]["t0"] = al.hand([0, 1, 2, 10, 11, 12, 19, 20, 21, 23]) + [last]
    room["drawn"] = al.take(33, 1)[0]
    st = MJ.mj_view(room, "9999", "t0")
    rec("MJ 真加杠候选仍在（碰 8m + 第 4 张）", st["you"]["opts"]["kakan"] == [last],
        "kakan=%r want=%r" % (st["you"]["opts"]["kakan"], last))

    # 3c 立直后不给加杠按钮（mj_kakan 会拒，别摆死按钮）
    room["riichi"]["t0"] = True
    st = MJ.mj_view(room, "9999", "t0")
    rec("MJ 立直后不亮加杠按钮", st["you"]["opts"]["kakan"] == [],
        "kakan=%r" % (st["you"]["opts"]["kakan"],))

    # 3d 能荣和的那家只给荣和：碰/吃/杠按钮一起收掉（2026-11-15 用户报障）
    al = Alloc()
    room = base_room(("t0", "t1", "t2", "t3"))
    room["hands"]["t1"] = al.hand([5, 5, 6, 7]) + al.hand([1, 2, 3, 10, 11, 12, 19, 20, 21])
    tile = al.take(5, 1)[0]
    with mock_patch.object(MJ, "mj_eval", return_value=object()), \
            mock_patch.object(MJ, "mj_furiten_block", return_value=False):
        offers = MJ.mj_claims_for(room, tile, 0, now())
    rec("MJ 荣和与碰同屏时只留荣和", offers.get(1) == ["ron"], "offers=%r" % (offers,))
    with mock_patch.object(MJ, "mj_eval", return_value=None), \
            mock_patch.object(MJ, "mj_furiten_block", return_value=False):
        offers2 = MJ.mj_claims_for(room, tile, 0, now())
    rec("MJ 不能荣和时碰照常给", "pon" in (offers2.get(1) or []), "offers=%r" % (offers2,))

    # 3e 结算页带副露：荣和者手牌 10 张闭门 + 一组碰，_result.melds 必须原样下发
    al = Alloc()
    room = base_room(("t0", "t1", "t2", "t3"))
    pon = al.take(33, 3)          # 碰中：役牌保底役，开着手也能和
    room["melds"]["t1"] = [{"type": "pon", "tiles": pon, "opened": True, "from": 0}]
    room["hands"]["t1"] = al.hand([0, 1, 2, 3, 4, 5, 6, 7, 8, 9])
    win_tile = al.take(9, 1)[0]
    room["phase"] = "call"
    room["pending"] = {"tile": win_tile, "from": 0, "offers": {1: ["ron"]},
                       "houtei": False, "chankan": False, "deadline": now() + 8}
    try:
        MJ.mj_resolve_rons(room, DATA, now())
        res = room.get("_result") or {}
        rec("MJ 结算页下发副露（碰不再消失）", res.get("melds") == [pon],
            "melds=%r want=%r" % (res.get("melds"), [pon]))
    except Exception:
        rec("MJ 结算页下发副露（碰不再消失）", False, traceback.format_exc())

    # 3f 最后一局也要先看结算页，点继续/超时才进终局分数页
    room = base_room(("t0", "t1", "t2", "t3"))
    room["hand"] = 7               # totalHands=8：这局打完就是终局
    room["_result"] = {"kind": "win", "head": "末局"}
    MJ.mj_end_hand(room, DATA, renchan=False, now=now())
    ok = room["phase"] == "result" and room.get("_finalHand") is True and room.get("_result")
    rec("MJ 末局先停结算页（不再直接跳终局分数）", ok,
        "phase=%r final=%r" % (room.get("phase"), room.get("_finalHand")))
    try:
        MJ.mj_resume_hand(room, DATA, now())
        rec("MJ 末局点继续才进终局", room["phase"] == "over" and room.get("_finalHand") is None,
            "phase=%r final=%r" % (room.get("phase"), room.get("_finalHand")))
    except Exception:
        rec("MJ 末局点继续才进终局", False, traceback.format_exc())


def test_mj_ai():
    # 2a 开局补位：1 人 + ai=3 → 四座齐；AI 不设底注；补位不足拒开；4 人局不受影响
    store, code, toks = _mk(MJ, 1)
    import gq.points as PT
    PT.pass_record(store, "ph")["pts"] = 100000   # 垫余额，让「AI 局拒底注」走到 AI 分支
    store["mj"]["rooms"][code]["players"][0]["pass"] = "ph"
    h = H(); MJ._routes["start"](h, {"room": code, "token": toks[0], "ai": 3, "bet": 5})
    rec("MJ AI 局拒底注", status(h) == 400 and "AI" in (body(h).get("error") or ""),
        "st=%s %s" % (status(h), body(h)))
    h = H(); MJ._routes["start"](h, {"room": code, "token": toks[0], "ai": 1})
    room = store["mj"]["rooms"][code]
    bots = [p for p in room["players"] if p.get("bot")]
    # 2026-11-12 用户拍板：补位不足不再拒开——缺几个自动补几个（单人点「再来一局」直接进游戏）
    rec("MJ 补位不足自动补齐开局", status(h) == 200 and len(bots) == 3 and len(room["players"]) == 4
        and all(p["pass"] is None for p in bots),
        "st=%s seats=%s" % (status(h), [p["name"] for p in room["players"]]))
    rec("MJ AI 座位 view 带 ai/av 标记",
        all(s["ai"] for s in body(h)["state"]["seats"] if s["name"].startswith("AI·"))
        and all(not s["ai"] for s in body(h)["state"]["seats"] if not s["name"].startswith("AI·")))

    store4, code4, toks4 = _mk(MJ, 4)
    h = H(); MJ._routes["start"](h, {"room": code4, "token": toks4[0]})
    rec("MJ 4 人无 AI 开局不受影响",
        status(h) == 200 and not any(p.get("bot") for p in store4["mj"]["rooms"][code4]["players"]))

    # 2b 房主补偿不落 bot 头上：人类全走光 → host 悬空而不是「AI·白」当房主
    room = store["mj"]["rooms"][code]
    room["players"][0]["left"] = True
    R.ensure_host(room, code)
    rec("MJ host 不落到 AI", room["host"] is None, "host=%r" % room.get("host"))

    # 2c 只剩 AI 判过期：人类宽限内不算，宽限过了/主动退立即过期；纯人类房不受影响
    room2 = ai_base_room()
    room2["players"][0]["left"] = True
    room2["players"][0]["grace_until"] = now() + 60
    rec("MJ 只剩AI：宽限内不回收", not R.shared_expired("mj", room2, "8888", now()))
    room2["players"][0]["grace_until"] = now() - 1
    rec("MJ 只剩AI：宽限过即回收", R.shared_expired("mj", room2, "8888", now()))
    human_room = base_room(("t0", "t1", "t2", "t3"))
    human_room["players"][0].update({"left": True, "grace_until": now() - 1})
    rec("MJ 纯人类房回收口径不变", not R.shared_expired("mj", human_room, "9999", now()))

    # 2d bot 打牌：孤张字牌先走；有立直对手时孤张里打现物
    al = Alloc(); room = ai_base_room()
    room["hands"]["bot:0"] = al.hand([1, 2, 3, 4, 5, 6, 10, 11, 12, 19, 20, 21, 33])
    pick = MJ.mj_ai.bot_discard(room, "bot:0")
    rec("MJ AI 打孤张字牌", pick is not None and pick // 4 == 33, "pick=%s" % MJ.tile_zh(pick or 0))
    al = Alloc(); room = ai_base_room()
    room["hands"]["bot:0"] = al.hand([1, 2, 3, 4, 10, 11, 12, 14, 19, 20, 21, 27, 33])
    room["riichi"]["bot:1"] = True
    room["rivers"]["bot:1"] = [{"t": 27 * 4, "riichi": True}]
    pick = MJ.mj_ai.bot_discard(room, "bot:0")
    rec("MJ AI 对立直打现物", pick is not None and pick // 4 == 27, "pick=%s" % MJ.tile_zh(pick or 0))

    # 2e bot 鸣牌：荣和必和；碰只要向听变好；听牌后碰不改善就过；吃取对的两张
    al = Alloc(); room = ai_base_room()
    room["hands"]["bot:0"] = al.hand([1, 2, 3, 4, 5, 6, 10, 11, 12, 19, 20, 21, 31])
    dec = MJ.mj_ai.bot_claim(room, 1, {"tile": al.take(31)[0], "offers": {1: ["ron"]}})
    rec("MJ AI 荣和必和", dec == ("ron", None), "dec=%r" % (dec,))
    al = Alloc(); room = ai_base_room()
    hand = al.hand([0, 0, 1, 2, 3, 4, 5, 6, 10, 11, 12, 26, 26])   # 1m1m + 三组 + 9s9s：碰完成型
    room["hands"]["bot:0"] = hand
    dec = MJ.mj_ai.bot_claim(room, 1, {"tile": al.take(0)[0], "offers": {1: ["pon"]}})
    rec("MJ AI 碰向听变好就碰", dec is not None and dec[0] == "pon"
        and all(t // 4 == 0 for t in dec[1]) and len(dec[1]) == 2, "dec=%r" % (dec,))
    al = Alloc(); room = ai_base_room()
    room["hands"]["bot:0"] = al.hand([0, 0, 1, 2, 3, 4, 5, 6, 10, 11, 12, 24, 25])  # 已听牌
    dec = MJ.mj_ai.bot_claim(room, 1, {"tile": al.take(0)[0], "offers": {1: ["pon"]}})
    rec("MJ AI 听牌碰不改善就过", dec is None, "dec=%r" % (dec,))
    al = Alloc(); room = ai_base_room()
    room["hands"]["bot:0"] = al.hand([1, 2, 4, 5, 6, 10, 11, 12, 26, 26, 31, 32, 33])  # 2m3m 搭子
    dec = MJ.mj_ai.bot_claim(room, 1, {"tile": al.take(3)[0], "offers": {1: ["chi"]}})    # 鸣 4m
    rec("MJ AI 吃取成顺两张", dec is not None and dec[0] == "chi"
        and sorted(t // 4 for t in dec[1]) == [1, 2], "dec=%r" % (dec,))

    # 2f 鸣牌窗口到点：人类没应答按过，AI 照常碰
    al = Alloc(); room = ai_base_room()
    room["hands"]["bot:0"] = al.hand([0, 0, 1, 2, 3, 4, 5, 6, 10, 11, 12, 26, 26])
    room["hands"]["h"] = al.hand([7, 8, 9, 13, 14, 15, 16, 17, 18, 22, 23, 24, 25])
    x = al.take(0)[0]
    room["pending"] = {"tile": x, "from": 0, "offers": {1: ["pon"], 2: ["pon"]},
                       "houtei": False, "chankan": False, "deadline": now() - 1}
    room["phase"] = "call"
    MJ.mj_resolve_claims(room, DATA, now())
    rec("MJ 窗口到点 AI 碰人类过",
        room["phase"] == "discard" and room["turn"] == 1
        and room["melds"]["bot:0"] and not room["melds"]["h"]
        and room["pending"] is None,
        "phase=%s turn=%s melds=%s" % (room["phase"], room["turn"],
                                       {k: len(v) for k, v in room["melds"].items()}))

    # 2g 抢杠窗口 AI 全过 → 加杠成立（R-6 口径在 resolver 里不能丢）
    al = Alloc(); room = ai_base_room()
    pon = al.take(26, 3)
    room["melds"]["bot:0"] = [{"type": "pon", "tiles": pon, "opened": True, "from": 3}]
    room["hands"]["bot:0"] = al.hand([1, 2, 3, 4, 5, 6, 10, 11, 12, 19, 20, 21, 25])
    # 人类立直听 7s8s 两面（等 6s/9s，手里无 9s）——同型只有 4 张，碰 3 + 杠 1 + 听 0 刚好分完
    room["hands"]["h"] = al.hand([1, 2, 3, 4, 5, 6, 10, 11, 12, 27, 27, 24, 25])
    room["riichi"]["h"] = True          # 抢杠荣和的役 = 立直
    x = al.take(26)[0]                  # 第 4 张 9s：加杠
    room["drawn"] = x
    room["turn"] = 1
    room["wall"] = al.free(20); room["deadwall"] = al.free(14)
    dora_before = room["doraCount"]
    err = MJ.mj_kakan(room, DATA, room["players"][1], x, now())
    rec("MJ 加杠开出抢杠窗口", err is None and room["phase"] == "call"
        and (room.get("pending") or {}).get("chankan") is True, "err=%r" % (err,))
    MJ.mj_resolve_claims(room, DATA, now())
    meld0 = room["melds"]["bot:0"][0]
    rec("MJ 抢杠全过加杠成立", meld0["type"] == "shouminkan" and len(meld0["tiles"]) == 4
        and room["doraCount"] == dora_before + 1 and room["phase"] == "discard"
        and room["rinshan"] is True and room["furiten"]["h"] is True,
        "type=%s dora=%s phase=%s" % (meld0["type"], room["doraCount"], room["phase"]))

    # 2h AI 手番：到点才出手、首拍把思考窗收成拟人延迟；然后摸打（白/中两张孤字，无役可走）
    al = Alloc(); room = ai_base_room()
    room["hands"]["h"] = al.hand([1, 2, 3, 4, 5, 6, 10, 11, 12, 19, 20, 21, 33])
    # 三组顺 + 四张孤张：非听牌（sh=2），不触发立直/自摸分支，纯验摸打
    room["hands"]["bot:0"] = al.hand([1, 2, 3, 4, 5, 6, 10, 11, 12, 19, 25, 31, 33])
    room["hands"]["bot:1"] = al.hand([1, 2, 3, 4, 5, 6, 10, 11, 12, 19, 20, 21, 32])
    room["hands"]["bot:2"] = al.hand([1, 2, 3, 4, 5, 6, 10, 11, 12, 19, 20, 21, 33])
    room["turn"] = 1
    room["drawn"] = al.take(27)[0]     # bot:0 摸东 → 四组顺 + 白东孤张，无役不可和，只能打
    room["wall"] = al.free(20); room["deadwall"] = al.free(14)
    room["turnDeadline"] = now() + MJ.DISCARD_SECS
    ticked = MJ.mj_tick(room, DATA, now())
    rec("MJ AI 首拍收思考窗", ticked and room["phase"] == "discard"
        and (room["turnDeadline"] - now()) <= MJ.MJ_BOT_THINK + 0.01
        and len(room["rivers"]["bot:0"]) == 0,
        "deadline_delta=%.2f" % (room["turnDeadline"] - now()))
    MJ.mj_tick(room, DATA, now() + MJ.MJ_BOT_THINK + 0.1)
    rec("MJ AI 到点摸打", len(room["rivers"]["bot:0"]) == 1, "river=%s" % room["rivers"]["bot:0"])

    # 2i 全流程：1 人挂机 + 3 AI 打完东风战，点数守恒、各座位张数 13、人类独占发分
    store, code, toks = _mk(MJ, 1)
    PT.pass_record(store, "ph")["pts"] = 100000
    store["users"]["u1"] = {"pass": "ph", "name": "A"}   # registered_pass 只认 users 绑定
    store["mj"]["rooms"][code]["players"][0]["pass"] = "ph"
    h = H(); MJ._routes["start"](h, {"room": code, "token": toks[0], "ai": 3, "eastOnly": True})
    room = store["mj"]["rooms"][code]
    t = time.time() + 100
    for _ in range(60000):
        if room.get("phase") == "over":
            break
        t += 2.0
        MJ.mj_tick(room, store, t)   # 发分走同一份 store（registered_pass 查 users）
    # 张数不变式（总张 = 闭手+副露牌数+手番摸牌）∈ [13+杠组数, 15+杠组数]：
    # 下界=正常手数，上界=吃碰后等打（进张盈余）/ 杠后岭上未打；k 只对杠组放宽
    counts = [len(room["hands"].get(p["token"]) or [])
              + sum(len(m["tiles"]) for m in room["melds"].get(p["token"]) or [])
              + (1 if room.get("drawn") is not None and i == room["turn"] else 0)
              - sum(1 for m in room["melds"].get(p["token"]) or [] if m["type"] in ("kan", "shouminkan"))
              for i, p in enumerate(room["players"])]
    rec("MJ AI 全流程打完东风战", room.get("phase") == "over"
        and sum(room["points"]) == 100000 and all(13 <= c <= 15 for c in counts)
        and len(room["standings"]) == 4,
        "phase=%s pts=%s counts=%s" % (room.get("phase"), sum(room["points"]), counts))
    rec("MJ 结算名单带 AI 标注",
        any(s.get("ai") for s in room["standings"]) and not all(s.get("ai") for s in room["standings"]),
        "standings=%s" % [(s["name"], s.get("ai")) for s in room["standings"]])
    rec("MJ AI 不领积分", room.get("_gains") and set(room["_gains"]) == {toks[0]},
        "gains=%r" % (room.get("_gains"),))

    # 2j 存量 P0 回归（2026-11-12 E2E 首次暴露）：pending 跨存盘（JSON 往返）后
    # offers 的 int 座位键变 str——修复前按钮消失、act 全拒、荣和窗口过期 500
    al = Alloc(); room = ai_base_room()
    room["hands"]["bot:0"] = al.hand([0, 0, 1, 2, 3, 4, 5, 6, 10, 11, 12, 26, 26])
    room["hands"]["h"] = al.hand([7, 8, 9, 13, 14, 15, 16, 17, 18, 22, 23, 24, 25])
    x = al.take(0)[0]
    room["pending"] = {"tile": x, "from": 0, "offers": {0: ["pon"], 1: ["pon"]},
                       "houtei": False, "chankan": False, "deadline": now() - 1}
    room["phase"] = "call"
    rt = json.loads(json.dumps(room))   # 模拟存盘→读取：键全变 str
    st = MJ.mj_view(rt, "8888", "h", now(), DATA)
    rec("MJ 跨存盘后鸣牌按钮恢复", st.get("myClaims") == ["pon"], "myClaims=%r" % st.get("myClaims"))
    MJ.mj_resolve_claims(rt, DATA, now())
    rec("MJ 跨存盘后过期结算不 500",
        rt["phase"] == "discard" and rt["melds"]["bot:0"] and rt["pending"] is None,
        "phase=%s melds=%s" % (rt["phase"], bool(rt["melds"]["bot:0"])))


# ============ 2. 房主不悬空 + 开局 400 而非 403 ============
def _store():
    return {"passes": {}, "profiles": {}, "users": {}, "messages": [], "scores": [], "hidden": []}


def _mk(mod, n, name="A"):
    """建房 + 补齐 n 个座位，返回 (store, code, tokens)，store 里是同一份内存状态。"""
    store = _store()
    patch(R, store); patch(mod, store)
    h = H(); mod._routes["create"](h, {"name": name})
    code, tok = body(h)["room"], body(h)["token"]
    toks = [tok]
    for i in range(1, n):
        h = H(); mod._routes["join"](h, {"room": code, "name": "P%d" % i})
        if status(h) != 200:
            raise RuntimeError("join #%d failed: %s %s" % (i, status(h), body(h)))
        toks.append(body(h)["token"])
    return store, code, toks


def _start(mod, code, token, path):
    # 模拟进程重启/无人轮询：PRESENCE 是纯内存态，清掉后房主候选按座位顺序取第一位
    # （否则 create/join 时的 view 心跳会让房主固定落在最后一个入座的人，断言不确定）
    R.PRESENCE.pop(code, None)
    h = H(path)
    mod._routes["start"](h, {"room": code, "token": token})
    return status(h)


def _seats(room):
    return {p["token"] for p in room["players"] if not p.get("left")}


def test_host():
    # 手速（duel）：房主 left 后 arm → 人数错误 400；房主键落在在场座位
    store, code, toks = _mk(DU, 2)
    room = store["duel"]["rooms"][code]
    room["players"][0]["left"] = True
    h = H(); DU._routes["arm"](h, {"room": code, "token": toks[1]})
    rec("手速 host 不悬空且开局 400", room["host"] in _seats(room) and status(h) == 400,
        "host=%s seats=%s arm=%s" % (room["host"] == toks[0], sorted(_seats(room)), status(h)))

    # 手速 join 删行（已彻底离场者被踢掉）后房主不悬空
    store, code, toks = _mk(DU, 3)
    room = store["duel"]["rooms"][code]
    room["players"][0]["left"] = True          # 主动退出 = 无宽限，is_gone 立即为真
    h = H(); DU._routes["join"](h, {"room": code, "token": toks[0], "name": "D"})
    rec("手速 join 删行后 host 落回在场座位", room["host"] in _seats(room) and room["host"] != toks[0],
        "host in seats=%s seats=%s" % (room["host"] in _seats(room), len(_seats(room))))

    # 卧底（spy）：left 玩家不算在场（只剩 3 人 → 400），房主键不悬空
    store, code, toks = _mk(SP, 4)
    room = store["spy"]["rooms"][code]
    room["players"][0]["left"] = True
    st = _start(SP, code, toks[1], "/api/spy/start")
    rec("卧底 left 不算在场且 host 不悬空", room["host"] in _seats(room) and st == 400
        and len(room["players"]) == 3,
        "host ok=%s start=%s players=%d" % (room["host"] in _seats(room), st, len(room["players"])))

    # 卧底 join 新座：房主补偿不能把 left 幽灵继续当房主
    store, code, toks = _mk(SP, 2)
    room = store["spy"]["rooms"][code]
    room["players"][0]["left"] = True
    h = H(); SP._routes["join"](h, {"room": code, "name": "C"})
    rec("卧底 join 新座后 host 不在 left 座位", room["host"] != toks[0] and room["host"] in _seats(room),
        "host is left=%s host in seats=%s" % (room["host"] == toks[0], room["host"] in _seats(room)))

    # 画猜（draw）：房主 left 后只剩 1 人 → start 400
    store, code, toks = _mk(D, 2)
    room = store["draw"]["rooms"][code]
    room["players"][0]["left"] = True
    st = _start(D, code, toks[1], "/api/draw/start")
    rec("画猜 host 不悬空且开局 400", room["host"] in _seats(room) and st == 400,
        "host ok=%s start=%s" % (room["host"] in _seats(room), st))

    # 麻将（shell，4 座）：房主 left → 剩 3 人 → bot_fill 自动补 1 AI 直接开
    # （2026-11-12 用户拍板：补位不足自动补齐；host 先落回在场座位再开）
    store, code, toks = _mk(MJ, 4)
    room = store["mj"]["rooms"][code]
    room["players"][0]["left"] = True
    st = _start(MJ, code, toks[1], "/api/mj/start")
    bots = [p for p in room["players"] if p.get("bot")]
    rec("麻将 host 不悬空且自动补位开局", room["host"] in _seats(room) and st == 200
        and len(bots) == 1 and len(_seats(room)) == 4,
        "host ok=%s start=%s bots=%s" % (room["host"] in _seats(room), st, len(bots)))

    # 斗地主（shell，3 座）：房主 left → 剩 2 人 → 400
    import gq.games.ddz as DD
    store, code, toks = _mk(DD, 3)
    room = store["ddz"]["rooms"][code]
    room["players"][0]["left"] = True
    st = _start(DD, code, toks[1], "/api/ddz/start")
    rec("斗地主 host 不悬空且开局 400", room["host"] in _seats(room) and st == 400,
        "host ok=%s start=%s" % (room["host"] in _seats(room), st))

    # 五子棋：没有 host 字段，房主=黑位；让位后必须清空、白位不受影响
    store = _store(); patch(GK, store)
    h = H(); GK._routes["create"](h, {"name": "A"}); code, tb = body(h)["room"], body(h)["token"]
    h = H(); GK._routes["join"](h, {"room": code, "name": "B"}); tw = body(h)["token"]
    h = H(); GK._routes["stepdown"](h, {"room": code, "token": tb})
    room = store["gomoku"]["rooms"][code]
    rec("五子棋 黑位让位后座位清空", room["black"] is None and room["white"] == tw
        and room["status"] == "waiting",
        "black=%r white ok=%s status=%s" % (room["black"], room["white"] == tw, room["status"]))


# ============ 3. 画猜补笔（D-01）============
def _draw_room(nseq=16):
    r = {"code": "8888", "created": now(), "activity": now(), "host": "p", "round": 1,
         "status": "playing", "phase": "draw", "painterIdx": 0, "word": "猫",
         "strokes": [], "clearSeq": 0, "roundEndsAt": None, "feed": [], "log": [],
         "correctToken": None, "correctName": None, "hits": [],
         "players": [{"token": "p", "name": "P", "pass": None, "score": 0},
                     {"token": "v", "name": "V", "pass": None, "score": 0}]}
    r["strokes"] = [{"seq": i, "points": [[0, 0]], "c": "#000", "w": 1} for i in range(1, nseq + 1)]
    return r


def test_touch():
    # since=5：增量切片只剩 seq6，被改写的 seq5 必须补回
    r = _draw_room(6)
    D.draw_view(r, "8888", "v", 5, data={})          # 先把观众游标压到当前 tick
    for s in (5, 6):
        D._mark_touch(r, s)
    st = D.draw_view(r, "8888", "v", 5, data={})
    got = sorted(x["seq"] for x in st["strokes"])
    rec("D-01 since=5 回包含 [5,6]", got == [5, 6], "got=%s" % got)

    # 一个轮询间隔内 12 笔：不能按「最近 N 笔」裁剪，未达 since 的必须全部补回
    r = _draw_room(16)
    D.draw_view(r, "8888", "v", 5, data={})
    for s in range(5, 17):
        D._mark_touch(r, s)
    st = D.draw_view(r, "8888", "v", 5, data={})
    seqs = sorted(x["seq"] for x in st["strokes"])
    rec("D-01 单间隔 12 笔全部补回", set(seqs) == set(range(5, 17)), "count=%d seqs=%s" % (len(seqs), seqs))

    # 拉过之后同一批改写不再重发（否则旧 seq 会叠加重复下发）
    st2 = D.draw_view(r, "8888", "v", 5, data={})
    dup = [x["seq"] for x in st2["strokes"] if x["seq"] <= 5]
    rec("D-01 拉过之后不重复下发旧 seq", not dup, "dup=%s" % dup)

    # 换轮（清板）后上一轮的改写记录不能留到下一轮
    r = _draw_room(8)
    D.draw_view(r, "8888", "v", 8, data={})
    D._mark_touch(r, 3)
    D.draw_view(r, "8888", "v", 8, data={})
    D.draw_start_round(r, "狗")
    st3 = D.draw_view(r, "8888", "v", 0, data={})
    rec("D-01 换轮后旧改写记录清空", not (r.get("_touchLog") or []) and not st3["strokes"],
        "log=%r strokes=%s" % (r.get("_touchLog"), len(st3["strokes"])))


# ============ 4. 画猜作品白名单（F-01）============
def test_art():
    store = _store(); patch(R, store); patch(D, store)
    h = H(); D._routes["create"](h, {"name": "A"}); code, tok = body(h)["room"], body(h)["token"]
    room = store["draw"]["rooms"][code]
    room.update({"status": "playing", "phase": "reveal", "round": 1, "painterIdx": 0})
    h = H(); D._routes["art"](h, {"room": code, "token": tok, "round": 1,
                                  "img": "data:image/svg+xml;base64,PHN2Zy8+"})
    svg_st = status(h)
    h = H(); D._routes["art"](h, {"room": code, "token": tok, "round": 1,
                                  "img": "data:image/png;base64,iVBORw0KGgo="})
    png_st = status(h)
    rec("F-01 作品白名单：svg 拒 / png 放行", svg_st == 400 and png_st == 200,
        "svg=%s png=%s" % (svg_st, png_st))


# ============ 5. 手速纪录口径（duel_best_cal）============
def test_duel_cal():
    """老纪录（无 cal 标记）与新纪录（rt 口径）共存：都显示、都带口径、排序不误导。"""
    data = _store()
    data["passes"]["p_old"] = {"pts": 0, "st": {"duel_best": 420}}   # 补偿上线前的老纪录，无标记
    data["passes"]["p_new"] = {"pts": 0, "st": {}}
    data["passes"]["p_rt0"] = {"pts": 0, "st": {}}
    patch(DU, data)
    old_log = DU.log_play
    DU.log_play = lambda *a, **k: None                     # 不写真实 plays.db
    try:
        t0 = now()
        room = {"code": "7777", "status": "armed", "round": 1, "goAt": t0 - 5,
                "clicks": {"old": {"t": t0 - 5 + 0.43, "rt": None},
                           "new": {"t": t0 - 5 + 0.35, "rt": 180},
                           "rt0": {"t": t0 - 5 + 0.20, "rt": 0}},
                "results": None, "_gains": {}, "_hardship": {},
                "players": [{"token": "old", "name": "Old", "pass": "p_old"},
                            {"token": "new", "name": "New", "pass": "p_new"},
                            {"token": "rt0", "name": "Rt0", "pass": "p_rt0"}]}
        DU.duel_finalize(room, data)
    finally:
        DU.log_play = old_log
    old_st, new_st, rt0_st = (data["passes"][p]["st"] for p in ("p_old", "p_new", "p_rt0"))

    rec("手速 老纪录不重写、不补标记", old_st.get("duel_best") == 420
        and "duel_best_cal" not in old_st and "duel_best_rt" not in old_st,
        "old=%s" % old_st)
    rec("手速 新纪录写 rt 口径标记 + rt 副字段", new_st.get("duel_best") == 180
        and new_st.get("duel_best_cal") == "rt" and new_st.get("duel_best_rt") == 180,
        "new=%s" % new_st)
    rec("手速 rt=0 只落到包口径", rt0_st.get("duel_best") == 200
        and rt0_st.get("duel_best_cal") == "arrival" and "duel_best_rt" not in rt0_st,
        "rt0=%s" % rt0_st)

    row_old, row_new = DU.duel_board_row(old_st), DU.duel_board_row(new_st)
    rows = sorted([dict(name="Old", **row_old), dict(name="New", **row_new)], key=lambda r: r["ms"])
    rec("手速榜 老/新两条都能显示且口径可辨", row_old["ms"] == 420 and row_old["cal"] == "arrival"
        and row_new["ms"] == 180 and row_new["cal"] == "rt"
        and [r["name"] for r in rows] == ["New", "Old"] and all(r.get("cal") for r in rows),
        "old=%s new=%s order=%s" % (row_old, row_new, [r["name"] for r in rows]))
    w_old, w_new = DU.duel_board_row(old_st, "week"), DU.duel_board_row(new_st, "week")
    rec("手速本周榜同口径标记", w_old["cal"] == "arrival" and w_new["cal"] == "rt"
        and w_old["ms"] == 430 and w_new["ms"] == 180,
        "week old=%s new=%s" % (w_old, w_new))


# ============ 6. 记忆游戏：结算后该局立即失效（chimp/num/seq）============
def test_memory_once():
    wrong = {"chimp": [-1] * 7, "num": "9999999", "seq": [-1] * 7}
    right = {"chimp": [0] * 7, "num": "0000000", "seq": [0] * 7}
    for game in ("chimp", "num", "seq"):
        store = _store()
        store["passes"]["p_mem"] = {"pts": 0, "st": {}}
        store["users"]["u_mem"] = {"pass": "p_mem"}   # R1：匿名不再发分，这里要注册身份
        patch(MEM, store)
        old_log = MEM.log_play
        MEM.log_play = lambda *a, **k: None
        token = "tok_" + game
        MEM.SESSIONS[token] = {"game": game, "pid": "p_mem", "level": 7, "lives": 1,
                               "best": 6, "lv_start": now() - 10, "last": now(),
                               "answer": right[game]}
        try:
            h = H(); MEM.clear(h, game, {"token": token, "answer": wrong[game]})
            pts1 = store["passes"]["p_mem"]["pts"]
            popped = token not in MEM.SESSIONS
            h2 = H(); MEM.clear(h2, game, {"token": token, "answer": wrong[game]})
            h3 = H(); MEM.end(h3, game, {"token": token})
            rec("记忆 %s 自然结算后会话被摘除" % game, popped and pts1 > 0,
                "pts=%r popped=%r" % (pts1, popped))
            rec("记忆 %s 结算后 /clear 400 且不再加分" % game,
                status(h2) == 400 and store["passes"]["p_mem"]["pts"] == pts1,
                "status=%r pts=%r" % (status(h2), store["passes"]["p_mem"]["pts"]))
            rec("记忆 %s 结算后 /end 400 且不再加分" % game,
                status(h3) == 400 and store["passes"]["p_mem"]["pts"] == pts1,
                "status=%r pts=%r" % (status(h3), store["passes"]["p_mem"]["pts"]))
        finally:
            MEM.log_play = old_log
            MEM.SESSIONS.pop(token, None)


# ============ 7. 小测：结果卡以最近一次为准（P2）============
def test_quiz_card_latest():
    data = _store()
    data["passes"]["p_q"] = {"pts": 0, "st": {}}
    data["users"]["u_q"] = {"pass": "p_q"}      # R1：匿名不产生收益
    old_log = app.log_play
    app.log_play = lambda *a, **k: None
    try:
        n = len(app.QUESTIONS_DATA)
        g1, r1, _ = app.quiz_done_accounting(data, "p_q", [0] * n, "10.0.0.1")
        card1 = data["passes"]["p_q"].get("quiz_card")
        g2, r2, _ = app.quiz_done_accounting(data, "p_q", [1] * n, "10.0.0.1")
        card2 = data["passes"]["p_q"].get("quiz_card")
        rec("小测 重测覆盖结果卡（以最近一次为准）",
            r1["main"] != r2["main"] and card1 == r1["main"] and card2 == r2["main"],
            "r1=%s card1=%s r2=%s card2=%s" % (r1["main"], card1, r2["main"], card2))
        rec("小测 同 IP 周奖：首测 10、越阈重测降速为 3（R2）", g1 == 10 and g2 == 3
            and data["passes"]["p_q"]["pts"] == 13,
            "g1=%r g2=%r pts=%r" % (g1, g2, data["passes"]["p_q"]["pts"]))
    finally:
        app.log_play = old_log


# ============ 8. 小测收起不重发 /api/quiz/done（P3，前端静态护栏）============
def test_quiz_hide_no_resubmit():
    src = open("js/boot.js", encoding="utf-8").read()
    rec("小测 收起卡片走 renderResult(true) 且交卷有 skipDone 护栏",
        "renderResult(true)" in src and "function renderResult(skipDone)" in src
        and "if(!skipDone&&" in src, "boot.js 静态检查")


# ============ 9. 红包注释对齐实现（P4）============
def test_hongbao_doc():
    doc = HB.__doc__ or ""
    rec("红包 注释=在线人数 × 8~12（不再是 20-30）",
        "在线人数 × 8~12" in doc and "20-30" not in doc and HB.PACKET_CAP == 120,
        "doc_ok=%r cap=%r" % ("在线人数 × 8~12" in doc, HB.PACKET_CAP))


# ============ 10. 首访 +5 只给注册账号（P5）============
def test_visit_registered_only():
    data = _store()
    data["passes"]["p_anon"] = {"pts": 100, "st": {}}
    rec1, b1, reg1 = app.pass_boot_accounting(data, "p_anon")
    rec("首访 匿名不发分且既有分不动", b1 == 0 and reg1 is False
        and rec1["pts"] == 100 and "lastVisit" not in rec1, "bonus=%r reg=%r pts=%r" % (b1, reg1, rec1["pts"]))
    data["users"]["u_reg"] = {"pass": "p_reg"}
    data["passes"]["p_reg"] = {"pts": 0, "st": {}}
    rec2, b2, reg2 = app.pass_boot_accounting(data, "p_reg")
    rec3, b3, _ = app.pass_boot_accounting(data, "p_reg")
    rec("首访 注册账号发 5、同日重复 boot 降速为 1（R2）", b2 == 5 and b3 == 1 and reg2 is True
        and rec3["pts"] == 6, "b2=%r b3=%r pts=%r" % (b2, b3, rec3["pts"]))
    # 老匿名 pass 当天注册（link 同一 pid）后仍能领到今天这一次
    data["passes"]["p_late"] = {"pts": 50, "st": {}}
    app.pass_boot_accounting(data, "p_late")
    data["users"]["u_late"] = {"pass": "p_late"}
    rec4, b4, _ = app.pass_boot_accounting(data, "p_late")
    rec("首访 当天注册的老匿名 pass 可领且历史分保留", b4 == 5 and rec4["pts"] == 55,
        "bonus=%r pts=%r" % (b4, rec4["pts"]))


# ============ 11. 抢红包必须注册账号（P6）============
def test_hb_register_only():
    data = _store()
    data["passes"]["p_anon"] = {"pts": 0}
    data["passes"]["p_reg"] = {"pts": 0}
    data["users"]["u_reg"] = {"pass": "p_reg"}
    patch(HB, data)
    old_pid, old_log, old_pkt, old_pool = HB.pass_id, HB.log_play, HB.PACKET, HB._POOL
    HB.pass_id = lambda p: p.get("pass") or None
    HB.log_play = lambda *a, **k: None
    HB._POOL = None
    HB.PACKET = {"id": "pk", "ends_at": now() + 30, "pieces": [10, 10], "i": 0, "grabbed": {}}
    try:
        # 匿名的 403 在统一门禁（do_POST）里，直调 HB.grab 到不了那里——真实 HTTP 断言见 R1 节
        h2 = H(); HB.grab(h2, {"pass": "p_reg"})
        rec("红包 注册账号可抢", status(h2) == 200 and body(h2).get("amt") == 10
            and data["passes"]["p_reg"]["pts"] == 10,
            "status=%r resp=%r" % (status(h2), body(h2)))
    finally:
        HB.pass_id, HB.log_play, HB.PACKET, HB._POOL = old_pid, old_log, old_pkt, old_pool


# ============ 12. 批 3：真实 HTTP 全链路（不直调内部函数）============
# 上一轮「假绿」的教训：函数内存正确、落盘为空，断言照样绿。本节的每条断言都
# 起一个真实 app.py 子进程（独立端口 + 临时 GQ_STATE），走 HTTP 拿响应/读落盘 state。
from gq.auth import ACCESS_CODE


class Srv:
    """临时实例：独立端口 + 临时 state.json / plays.db。"""

    def __init__(self, env_extra=None):
        self.dir = tempfile.mkdtemp(prefix="gq_http_")
        self.state = os.path.join(self.dir, "state.json")
        s = socket.socket()
        s.bind(("127.0.0.1", 0))
        self.port = s.getsockname()[1]
        s.close()
        env = dict(os.environ, HOST="127.0.0.1", PORT=str(self.port), GQ_STATE=self.state,
                   GQ_PLAYLOG=os.path.join(self.dir, "plays.db"))
        env.update(env_extra or {})
        self.proc = subprocess.Popen([sys.executable, "app.py"], cwd=ROOT, env=env,
                                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        self.cookie = self._boot()

    def _boot(self):
        # 轮询到服务就绪，并按真实门禁路径（?k=）换 cookie
        deadline = time.time() + 30
        last = None
        while time.time() < deadline:
            try:
                c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=2)
                c.request("GET", "/?k=" + ACCESS_CODE)
                r = c.getresponse()
                r.read()
                sc = r.getheader("Set-Cookie") or ""
                c.close()
                return sc.split(";")[0]
            except OSError as e:
                last = e
                time.sleep(0.05)
        raise RuntimeError("HTTP 服务未就绪: %r" % (last,))

    def _conn(self):
        return http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)

    def post(self, path, payload):
        body = json.dumps(payload).encode("utf-8")
        c = self._conn()
        c.request("POST", path, body=body,
                  headers={"Content-Type": "application/json", "Content-Length": str(len(body)),
                           "Cookie": self.cookie})
        r = c.getresponse()
        raw = r.read()
        c.close()
        try:
            obj = json.loads(raw.decode("utf-8") or "{}")
        except ValueError:
            obj = {}
        return r.status, obj

    def get(self, path):
        c = self._conn()
        c.request("GET", path, headers={"Cookie": self.cookie})
        r = c.getresponse()
        raw = r.read()
        c.close()
        try:
            obj = json.loads(raw.decode("utf-8") or "{}")
        except ValueError:
            obj = {}
        return r.status, obj

    def read_state(self):
        with open(self.state, encoding="utf-8") as f:
            return json.load(f)

    def close(self):
        try:
            self.proc.terminate()
            self.proc.wait(5)
        except Exception:
            self.proc.kill()
        shutil.rmtree(self.dir, ignore_errors=True)


def _acc(sv, uid, name):
    _, r = sv.post("/api/auth/register", {"id": uid, "password": "pw123456", "name": name})
    return r


def _spy_room(sv, prefix, n):
    accs = [_acc(sv, "%s%d" % (prefix, i), "%s%d" % (prefix, i)) for i in range(n)]
    _, a = sv.post("/api/spy/create", {"name": accs[0]["name"], "pass": accs[0]["pass"], "sig": accs[0]["sig"]})
    code, toks = a["room"], [a["token"]]
    for x in accs[1:]:
        _, b = sv.post("/api/spy/join", {"room": code, "name": x["name"], "pass": x["pass"], "sig": x["sig"]})
        toks.append(b["token"])
    return accs, code, toks


def _draw_http_room(sv, prefix, word):
    a = _acc(sv, "%s_a" % prefix, "%sA" % prefix)
    b = _acc(sv, "%s_b" % prefix, "%sB" % prefix)
    _, r1 = sv.post("/api/draw/create", {"name": "%sA" % prefix, "pass": a["pass"], "sig": a["sig"]})
    code, ta = r1["room"], r1["token"]
    _, r2 = sv.post("/api/draw/join", {"room": code, "name": "%sB" % prefix,
                                       "pass": b["pass"], "sig": b["sig"]})
    tb = r2["token"]
    sv.post("/api/draw/start", {"room": code, "token": ta})
    sv.post("/api/draw/word", {"room": code, "token": ta, "word": word})
    return code, ta, tb


def http_draw_touch(sv):
    """P1/P2：连续两次覆盖同一笔 → HTTP 增量必须拿到终态；再拉不重发；日志折叠不膨胀。"""
    code, ta, tb = _draw_http_room(sv, "dr", "猫")
    stroke = {"room": code, "token": ta, "kind": "add", "seq": 1,
              "points": [[10, 10], [20, 20]], "c": "#000000", "w": 2}
    sv.post("/api/draw/stroke", stroke)
    # 观众先拉一次全量：让 tb 的游标落在 tick1
    st, g0 = sv.get("/api/draw/state?room=%s&token=%s&since=0" % (code, tb))
    rec("HTTP 画猜 首拉含 seq1", st == 200 and [x["seq"] for x in g0["state"]["strokes"]] == [1],
        "status=%s strokes=%s" % (st, [x["seq"] for x in g0["state"]["strokes"]]))
    # 同一 seq 覆盖：重发终态
    stroke["points"] = [[30, 30], [40, 40]]
    sv.post("/api/draw/stroke", stroke)
    st, g1 = sv.get("/api/draw/state?room=%s&token=%s&since=1" % (code, tb))
    got = g1["state"]["strokes"]
    rec("P1 HTTP 同 seq 覆盖后 since=1 拿到终态", st == 200 and len(got) == 1
        and got[0]["seq"] == 1 and got[0]["points"] == [[30, 30], [40, 40]],
        "status=%s strokes=%s" % (st, got))
    # 再拉一次：不重发
    st, g2 = sv.get("/api/draw/state?room=%s&token=%s&since=1" % (code, tb))
    rec("P1 HTTP 再拉不重发旧 seq", st == 200 and g2["state"]["strokes"] == [],
        "strokes=%s" % (g2["state"]["strokes"],))
    disk = sv.read_state()
    room = disk["draw"]["rooms"][code]
    rec("P1 落盘 _touchSeen 非空且跟随 tick", room.get("_touchSeen", {}).get(tb) == room.get("_touchTick"),
        "seen=%r tick=%r" % (room.get("_touchSeen"), room.get("_touchTick")))
    # 两个座位都拉过之后，旧改写条目被游标裁剪掉
    sv.get("/api/draw/state?room=%s&token=%s&since=0" % (code, ta))
    sv.get("/api/draw/state?room=%s&token=%s&since=1" % (code, tb))
    disk = sv.read_state()
    room = disk["draw"]["rooms"][code]
    rec("P1 HTTP 游标裁剪后落盘日志清空", room.get("_touchLog") == [],
        "log=%r" % (room.get("_touchLog"),))

    # P2：同一 seq 反复覆盖 10 次 vs 100 次，日志条数与 state 体积都不线性增长
    def overwrite(times):
        for i in range(times):
            sv.post("/api/draw/stroke", {"room": code, "token": ta, "kind": "add", "seq": 1,
                                         "points": [[50 + i, 50 + i]], "c": "#000000", "w": 2})

    overwrite(10)
    d10 = sv.read_state()
    log10 = len(d10["draw"]["rooms"][code].get("_touchLog") or [])
    size10 = os.path.getsize(sv.state)
    overwrite(90)
    d100 = sv.read_state()
    log100 = len(d100["draw"]["rooms"][code].get("_touchLog") or [])
    size100 = os.path.getsize(sv.state)
    rec("P2 HTTP 100 次覆盖日志折叠为 1 条、体积不膨胀",
        log10 == 1 and log100 == 1 and size100 - size10 < 300,
        "log10=%d log100=%d size10=%d size100=%d delta=%d" % (log10, log100, size10, size100, size100 - size10))


def http_draw_leave_guess(sv):
    """P5：已离场（主动）的玩家再猜中 → 403，不再记分。"""
    code, ta, tb = _draw_http_room(sv, "dl", "苹果")
    st0, _ = sv.post("/api/draw/guess", {"room": code, "token": tb, "text": "错的"})
    sv.post("/api/room/leave", {"game": "draw", "room": code, "token": tb, "mode": "active"})
    st1, b1 = sv.post("/api/draw/guess", {"room": code, "token": tb, "text": "苹果"})
    rec("P5 HTTP 画猜离场后猜中 403", st0 == 200 and st1 == 403,
        "before=%s after=%s err=%r" % (st0, st1, b1.get("error")))


def http_spy_settle(sv):
    """P3：结算只给在场者发分；主动/宽限内被动离场者完全不发。"""
    accs, code, toks = _spy_room(sv, "st", 5)
    st, _ = sv.post("/api/spy/start", {"room": code, "token": toks[0]})
    if st != 200:
        rec("P3 HTTP 开局 5 人", False, "start=%s" % st)
        return
    rec("P3 HTTP 开局 5 人（含离场前）", True, "start=200 seats=5")
    disk = sv.read_state()
    room = disk["spy"]["rooms"][code]
    pl = room["players"]
    spy_i = next(i for i, p in enumerate(pl) if p["role"] == "spy")
    spy = pl[spy_i]
    civs = [p for p in pl if p["role"] == "civilian"]
    l1, l2 = civs[0]["token"], civs[1]["token"]
    before = {p["pass"]: disk["passes"][p["pass"]]["pts"] for p in pl if p.get("pass")}
    sv.post("/api/room/leave", {"game": "spy", "room": code, "token": l1, "mode": "active"})
    sv.post("/api/room/leave", {"game": "spy", "room": code, "token": l2, "mode": "passive"})
    active = [p["token"] for p in pl if p["token"] not in (l1, l2)]
    for i, t in enumerate(active):
        sv.post("/api/spy/describe", {"room": code, "token": t, "text": "说法%d" % i})
    for t in active:
        sv.post("/api/spy/vote", {"room": code, "token": t,
                                 "target": "abstain" if t == spy["token"] else spy_i})
    st, v = sv.get("/api/spy/state?room=%s&token=%s" % (code, toks[0]))
    vs = v.get("state", {})
    after = sv.read_state()
    room2 = after["spy"]["rooms"][code]
    gains = room2.get("_gains") or {}
    leaver_pts_ok = all(after["passes"][p["pass"]]["pts"] == before[p["pass"]]
                        and "sp_n" not in after["passes"][p["pass"]].get("st", {})
                        for p in room2["players"] if p["token"] in (l1, l2))
    gains_ok = (all(gains.get(t) == 0 or gains.get(t) is None for t in (l1, l2))
                and all(gains.get(p["token"]) == (8 if p["role"] == "civilian" else 2)
                        for p in room2["players"] if p["token"] not in (l1, l2)))
    # 离场者通过 HTTP 看到的 myGain 也必须是 0
    mg_ok = True
    for t in (l1, l2):
        _, lv = sv.get("/api/spy/state?room=%s&token=%s" % (code, t))
        mg_ok = mg_ok and lv.get("state", {}).get("myGain") == 0
    rec("P3 HTTP 结算：在场者 8/2、离场者 0（含被动宽限内）",
        st == 200 and vs.get("status") == "over" and vs.get("winner") == "civilian"
        and leaver_pts_ok and gains_ok and mg_ok,
        "status=%s winner=%s gains=%r leaver_pts_ok=%s myGain0=%s"
        % (vs.get("status"), vs.get("winner"), gains, leaver_pts_ok, mg_ok))


def http_spy_ghost_seat(sv):
    """P4：宽限内被动离开的人不算开局人数——4 座只剩 3 个真在场 → start 400。"""
    accs, code, toks = _spy_room(sv, "gh", 4)
    sv.post("/api/room/leave", {"game": "spy", "room": code, "token": toks[3], "mode": "passive"})
    st, b = sv.post("/api/spy/start", {"room": code, "token": toks[0]})
    room = sv.read_state()["spy"]["rooms"][code]
    present = len([p for p in room["players"] if not p.get("left")])
    rec("P4 HTTP again/start 按真正在场算人（幽灵不凑数）",
        st == 400 and present == 3 and "人不够" in str(b.get("error", "")),
        "start=%s present=%d err=%r" % (st, present, b.get("error")))


def http_spy_desc_retry(sv):
    """P6：改稿后旧词释放；判重只针对当前有效提交。"""
    accs, code, toks = _spy_room(sv, "de", 4)
    sv.post("/api/spy/start", {"room": code, "token": toks[0]})
    sv.post("/api/spy/describe", {"room": code, "token": toks[0], "text": "红"})
    sv.post("/api/spy/describe", {"room": code, "token": toks[0], "text": "绿"})
    st, b = sv.post("/api/spy/describe", {"room": code, "token": toks[1], "text": "红"})
    disk = sv.read_state()
    room = disk["spy"]["rooms"][code]
    rec("P6 HTTP 改稿后旧值释放（B 可用「红」）", st == 200
        and room["desc"].get(toks[1]) == "红",
        "status=%s desc=%r err=%r" % (st, room["desc"].get(toks[1]), b.get("error")))


def http_spy_skip_vote(sv):
    """P7：房主 skip 不得覆盖已提交的有效票（用计票结果做可观测断言）。"""
    accs, code, toks = _spy_room(sv, "sk", 4)
    sv.post("/api/spy/start", {"room": code, "token": toks[0]})
    disk = sv.read_state()
    room = disk["spy"]["rooms"][code]
    pl = room["players"]
    spy_i = next(i for i, p in enumerate(pl) if p["role"] == "spy")
    spy_tok = pl[spy_i]["token"]
    civs = [p for p in pl if p["role"] == "civilian"]
    b_tok, c_tok, d_tok = civs[0]["token"], civs[1]["token"], civs[2]["token"]
    b_i = next(i for i, p in enumerate(pl) if p["token"] == b_tok)
    for i, t in enumerate(toks):
        sv.post("/api/spy/describe", {"room": code, "token": t, "text": "说法%d" % i})
    # B 先投 spy；房主 skip B（已投）；C 投 spy，D 投 B，spy 弃权
    sv.post("/api/spy/vote", {"room": code, "token": b_tok, "target": spy_i})
    sv.post("/api/spy/skip", {"room": code, "token": toks[0], "target": b_i})
    sv.post("/api/spy/vote", {"room": code, "token": c_tok, "target": spy_i})
    sv.post("/api/spy/vote", {"room": code, "token": d_tok, "target": b_i})
    sv.post("/api/spy/vote", {"room": code, "token": spy_tok, "target": "abstain"})
    st, v = sv.get("/api/spy/state?room=%s&token=%s" % (code, toks[0]))
    vs = v.get("state", {})
    rec("P7 HTTP skip 不覆盖已投票：卧底仍被 2 票放逐", st == 200
        and vs.get("status") == "over" and vs.get("winner") == "civilian",
        "status=%s phase=%s winner=%s" % (vs.get("status"), vs.get("phase"), vs.get("winner")))


def http_spy_tie_end(sv):
    """P8：连续两轮平票 → endReason=tie；前端文案有专属分支。"""
    accs, code, toks = _spy_room(sv, "ti", 4)
    sv.post("/api/spy/start", {"room": code, "token": toks[0]})
    for rnd in (1, 2):
        for i, t in enumerate(toks):
            sv.post("/api/spy/describe", {"room": code, "token": t, "text": "第%d轮说法%d" % (rnd, i)})
        for i, t in enumerate(toks):
            sv.post("/api/spy/vote", {"room": code, "token": t, "target": (i + 1) % 4})
    st, v = sv.get("/api/spy/state?room=%s&token=%s" % (code, toks[0]))
    vs = v.get("state", {})
    src = open(os.path.join(ROOT, "js", "spy.js"), encoding="utf-8").read()
    rec("P8 HTTP 平票解散带 endReason=tie + 专属文案", st == 200
        and vs.get("status") == "over" and vs.get("winner") is None
        and vs.get("endReason") == "tie"
        and "endReason==='tie'" in src and "连续两轮平票" in src,
        "status=%s winner=%r reason=%r" % (vs.get("status"), vs.get("winner"), vs.get("endReason")))


def _gk_room(sv, prefix):
    a = _acc(sv, prefix + "_a", prefix + "A")
    b = _acc(sv, prefix + "_b", prefix + "B")
    _, r = sv.post("/api/gomoku/create", {"name": prefix + "A",
                                          "pass": a["pass"], "sig": a["sig"]})
    code, ta = r["room"], r["token"]
    _, j = sv.post("/api/gomoku/join", {"room": code, "name": prefix + "B",
                                        "pass": b["pass"], "sig": b["sig"]})
    tb = j["token"]
    sv.get("/api/gomoku/state?room=%s&token=%s" % (code, ta))
    sv.get("/api/gomoku/state?room=%s&token=%s" % (code, tb))
    return a, b, code, ta, tb


def _pts_of(sv, pid, key="pts"):
    return sv.read_state()["passes"][pid].get(key, 0)


def http_gomoku_offline_resign(sv):
    """P2 基线：对手主动离线 → 投降 400 且双方分数不动。"""
    a, b, code, ta, tb = _gk_room(sv, "go")
    base_a, base_b = _pts_of(sv, a["pass"]), _pts_of(sv, b["pass"])
    sv.post("/api/gomoku/leave", {"room": code, "token": tb, "mode": "active"})
    st, r = sv.post("/api/gomoku/resign", {"room": code, "token": ta})
    _, v = sv.get("/api/gomoku/state?room=%s&token=%s" % (code, ta))
    rec("HTTP 五子棋 对手离线 → 投降 400、分数不动", st == 400 and "对面" in str(r.get("error", ""))
        and v["state"]["status"] == "playing"
        and _pts_of(sv, a["pass"]) == base_a and _pts_of(sv, b["pass"]) == base_b,
        "status=%s err=%r game=%s" % (st, r.get("error"), v["state"].get("status")))


def http_gomoku_present_resign(sv):
    """P2 基线：对手在场 → 投降正常生效，胜方 +15、负方 +3（现有败方参与分，不是扣分）。"""
    a, b, code, ta, tb = _gk_room(sv, "gp")
    base_a, base_b = _pts_of(sv, a["pass"]), _pts_of(sv, b["pass"])
    st, r = sv.post("/api/gomoku/resign", {"room": code, "token": ta})
    rec("HTTP 五子棋 对手在场 → 投降 200、胜方 +15", st == 200
        and _pts_of(sv, b["pass"]) - base_b == 15
        and _pts_of(sv, a["pass"]) - base_a == 3,
        "status=%s B=%d A=%d" % (st, _pts_of(sv, b["pass"]) - base_b,
                                 _pts_of(sv, a["pass"]) - base_a))


def http_gomoku_swap_then_resign(sv):
    """P2 关键路径：一手交换后，投降者执黑、离线者在白座——必须 400（旧实现会放行）。"""
    a, b, code, ta, tb = _gk_room(sv, "gs")
    sv.post("/api/gomoku/move", {"room": code, "token": ta, "r": 7, "c": 7})
    st_sw, sw = sv.post("/api/gomoku/swap", {"room": code, "token": tb, "act": "swap"})
    assert st_sw == 200, sw
    # 换边后：B 黑（投降者），A 白（对手）；A 主动离线
    sv.post("/api/gomoku/leave", {"room": code, "token": ta, "mode": "active"})
    base_b = _pts_of(sv, b["pass"])
    st, r = sv.post("/api/gomoku/resign", {"room": code, "token": tb})
    rec("HTTP 五子棋 换边后立刻投降 → 离线对手被识别、400", st == 400
        and "对面" in str(r.get("error", "")) and _pts_of(sv, b["pass"]) == base_b,
        "swap=%s resign=%s err=%r" % (st_sw, st, r.get("error")))


def http_gomoku_rematch_then_resign(sv):
    """P2 关键路径：再来一局（座位对调）后投降，离线对手同样必须 400。"""
    a, b, code, ta, tb = _gk_room(sv, "gr")
    st0, _ = sv.post("/api/gomoku/resign", {"room": code, "token": ta})
    assert st0 == 200, st0
    st_rm, rm = sv.post("/api/gomoku/rematch", {"room": code, "token": tb})
    assert st_rm == 200, rm
    # rematch 对调：B 黑（投降者）、A 白（对手）；A 主动离线
    sv.post("/api/gomoku/leave", {"room": code, "token": ta, "mode": "active"})
    base_b = _pts_of(sv, b["pass"])
    st, r = sv.post("/api/gomoku/resign", {"room": code, "token": tb})
    rec("HTTP 五子棋 rematch 换座后投降 → 离线对手被识别、400", st == 400
        and "对面" in str(r.get("error", "")) and _pts_of(sv, b["pass"]) == base_b,
        "rematch=%s resign=%s err=%r" % (st_rm, st, r.get("error")))


def test_gacha_pity():
    cases = [
        ("首张 SSR 后保留九抽", 0, ["SSR"] + ["N"] * 9, ["SSR"] + ["N"] * 9, 9),
        ("199 抽后首张兑现，末张自然 SSR", 199, ["N"] * 9 + ["SSR"], ["SSR"] + ["N"] * 8 + ["SSR"], 0),
        ("十连中途保底", 195, ["N"] * 10, ["N"] * 4 + ["SSR"] + ["N"] * 4 + ["SR"], 5),
        ("十连末张保底", 190, ["N"] * 10, ["N"] * 9 + ["SSR"], 0),
        ("自然 SSR 重置将到期保底", 198, ["SSR"] + ["N"] * 9, ["SSR"] + ["N"] * 9, 9),
        ("多张 SSR 后保留末尾抽数", 0, ["SSR"] + ["N"] * 4 + ["SSR"] + ["N"] * 4,
         ["SSR"] + ["N"] * 4 + ["SSR"] + ["N"] * 4, 4),
        ("单抽保底", 199, ["N"], ["SSR"], 0),
        ("十连 SR 保底", 0, ["N"] * 10, ["N"] * 9 + ["SR"], 10),
    ]
    for name, initial, rolls, expected, final in cases:
        data = _store()
        account = app.pass_record(data, "pity-test")
        account["pts"] = 1000
        account["st"]["gacha_pity"] = initial
        h = H("/api/gacha/draw")
        raw = json.dumps({"n": len(rolls)}).encode("utf-8")
        h.headers = {"Content-Length": str(len(raw))}
        h.rfile = io.BytesIO(raw)
        save, log = Mock(), Mock()
        with mock_patch.multiple(app, load_state=lambda: data, save_state=save, log_play=log,
                                 scan_count_ok=lambda: None, gate_cookie_ok=lambda value: True,
                                 _reg_gate=lambda *args: True, pass_id=lambda payload: "pity-test",
                                 GACHA_RECENT={}), mock_patch.object(app.gacha, "pick_rarity", side_effect=rolls):
            app.Handler._do_post(h)
        actual = [card["rarity"] for card in body(h)["cards"]]
        rec("P2 抽卡逐抽保底：" + name,
            status(h) == 200 and actual == expected
            and account["st"]["gacha_pity"] == final
            and account["st"]["gacha_n"] == len(rolls)
            and [call.args[3] for call in log.call_args_list] == expected
            and save.call_count == 1,
            "rarities=%r pity=%s" % (actual, account["st"]["gacha_pity"]))


def http_rx_week(sv):
    sv.post("/api/pass/boot", {})
    wk = app.week_key()
    stats = {
        "RxOld": {"rx_wk": "2020-W01", "rx_week_best": 123, "rx_best": 100},
        "RxSlow": {"rx_wk": wk, "rx_week_best": 280, "rx_best": 90},
        "RxFast": {"rx_wk": wk, "rx_week_best": 230, "rx_best": 180},
        "RxMissingWeek": {"rx_week_best": 150, "rx_best": 130},
        "RxEmptyWeek": {"rx_wk": wk, "rx_week_best": None, "rx_best": 160},
        "RxCareerOnly": {"rx_best": 140},
    }
    _edit_state(sv, lambda data: data["passes"].update(
        {pid: {"name": pid, "st": st} for pid, st in stats.items()}))
    st_week, week = sv.get("/api/leaderboard?board=rx&span=week")
    week_rows = [(row["name"], row["ms"]) for row in week["rows"]]
    rec("P2 HTTP 反应周榜只含本周成绩，按耗时升序",
        st_week == 200 and week_rows == [("RxFast", 230), ("RxSlow", 280)],
        "rows=%r" % (week_rows,))
    st_all, all_time = sv.get("/api/leaderboard?board=rx&span=all")
    all_rows = [(row["name"], row["ms"]) for row in all_time["rows"]]
    rec("P2 HTTP 反应生涯榜保留跨周及无周标记成绩",
        st_all == 200 and all_rows == [
            ("RxSlow", 90), ("RxOld", 100), ("RxMissingWeek", 130),
            ("RxCareerOnly", 140), ("RxEmptyWeek", 160), ("RxFast", 180)],
        "rows=%r" % (all_rows,))


def http_rogue_board(sv):
    """P2/P11：肉鸽榜 board=rogue 按 st.rogue_best_depth 降序；没有纪录的通行证不占位。"""
    _edit_state(sv, lambda data: data["passes"].update({
        "p_rb_low": {"name": "RbLow", "st": {"rogue_best_depth": 4,
                                             "rogue_max_hand": 100,
                                             "rogue_cc_risk_best": 3,
                                             "rogue_stake_clear": 2,
                                             "rogue_challenge_done_n": 4,
                                             "rogue_max_hand_hl": {"score": 100, "handType": "pair"}}},
        "p_rb_high": {"name": "RbHigh", "st": {"rogue_best_depth": 15,
                                               "rogue_max_hand": 9000,
                                               "rogue_cc_risk_best": 9,
                                               "rogue_stake_clear": 7,
                                               "rogue_challenge_done_n": 12,
                                               "rogue_max_hand_hl": {"score": 9000, "handType": "flush_five",
                                               "jokers": [{"id": "rg_jolly"}]}}},
        "p_rb_mid": {"name": "RbMid", "st": {"rogue_best_depth": 9,
                                             "rogue_max_hand": 500,
                                             "rogue_cc_risk_best": 5,
                                             "rogue_stake_clear": 5,
                                             "rogue_challenge_done_n": 7}},
        "p_rb_none": {"name": "RbNone", "st": {}},
    }))
    st, d = sv.get("/api/leaderboard?board=rogue")
    rows = [(r["name"], r["depth"]) for r in d.get("rows", [])]
    rec("P2 HTTP 肉鸽榜按最深层数降序、无纪录不占位",
        st == 200 and rows == [("RbHigh", 15), ("RbMid", 9), ("RbLow", 4)],
        "rows=%r" % (rows,))
    st2, d2 = sv.get("/api/leaderboard?board=rogue_hand")
    rows2 = [(r["name"], r["score"], bool(r.get("hl"))) for r in d2.get("rows", [])]
    expect2 = [("RbHigh", 9000, True), ("RbMid", 500, False),
               ("RbLow", 100, True)]
    rec("P2 HTTP 肉鸽最高伤害榜按分数降序、带构筑快照",
        st2 == 200 and rows2 == expect2, "rows=%r" % (rows2,))
    j0 = (d2.get("rows") or [{}])[0].get("hl", {}).get("jokers") or [{}]
    rec("旧构筑快照读取时补全小丑效果文案",
        bool(j0[0].get("name")) and bool(j0[0].get("desc")), repr(j0[0])[:120])
    # 2026-11-19：三条子榜（危机合约 / 赌注 / 挑战）
    _, dc = sv.get("/api/leaderboard?board=rogue_cc")
    rcc = [(r["name"], r["risk"], r["depth"]) for r in dc.get("rows", [])]
    rec("P2 HTTP 肉鸽危机合约榜按风险降序、同分按深度",
        rcc == [("RbHigh", 9, 15), ("RbMid", 5, 9), ("RbLow", 3, 4)],
        "rows=%r" % (rcc,))
    _, ds = sv.get("/api/leaderboard?board=rogue_stake")
    rsk = [(r["name"], r["stake"], r["depth"]) for r in ds.get("rows", [])]
    rec("P2 HTTP 肉鸽赌注榜按赌注降序、同档按深度",
        rsk == [("RbHigh", 7, 15), ("RbMid", 5, 9), ("RbLow", 2, 4)],
        "rows=%r" % (rsk,))
    _, dch = sv.get("/api/leaderboard?board=rogue_chal")
    rch = [(r["name"], r["done"]) for r in dch.get("rows", [])]
    rec("P2 HTTP 肉鸽挑战榜按完成数降序",
        rch == [("RbHigh", 12), ("RbMid", 7), ("RbLow", 4)],
        "rows=%r" % (rch,))


def http_gacha_double_click(sv):
    """P3：同一请求连发两次只扣一次；1 秒后窗过期可继续抽。"""
    _acc(sv, "gd_seed", "gdSeed")
    a = _acc(sv, "gd_a", "gdA")
    pid = a["pass"]
    data = sv.read_state()
    data["passes"][pid]["pts"] = 100
    with open(sv.state, "w", encoding="utf-8") as f:
        json.dump(data, f)
    payload = {"pass": a["pass"], "sig": a["sig"], "n": 1}
    # 单价从配置现读：关服福利把 cost 改成 0 后，这里不能写死 20
    cost1 = app.gacha.cost(app.gacha.pool(None)[1], 1)
    st1, r1 = sv.post("/api/gacha/draw", payload)
    st2, r2 = sv.post("/api/gacha/draw", payload)
    ids1 = [c["id"] for c in r1.get("cards", [])]
    ids2 = [c["id"] for c in r2.get("cards", [])]
    after2 = _pts_of(sv, pid)
    n2 = sv.read_state()["passes"][pid]["st"].get("gacha_n", 0)
    time.sleep(1.15)
    st3, r3 = sv.post("/api/gacha/draw", payload)
    n3 = sv.read_state()["passes"][pid]["st"].get("gacha_n", 0)
    rec("HTTP 抽卡双击只扣一次（1 秒内幂等回放，窗口后恢复）",
        st1 == 200 and st2 == 200 and st3 == 200
        and r2.get("dedupe") is True and ids1 == ids2
        and 100 - after2 == cost1 and n2 == 1 and n3 == 2 and not r3.get("dedupe"),
        "st=%s/%s/%s dedupe=%r pts2=%d cost=%d gacha_n=%s→%s ids=%r" %
        (st1, st2, st3, r2.get("dedupe"), after2, cost1, n2, n3, ids1))
    with sqlite3.connect(os.path.join(sv.dir, "plays.db")) as con:
        logged = con.execute("SELECT COUNT(*) FROM plays WHERE pid=?", (pid,)).fetchone()[0]
    st_profile, profile = sv.post("/api/pass/profile", payload)
    social = profile.get("social", {})
    rec("P2 HTTP 游玩日志写入临时库，档案读取同一库",
        logged == n3 and st_profile == 200 and social.get("plays") == logged
        and social.get("activeDays") == 1 and social.get("favGame") == "gacha",
        "logged=%s social=%r" % (logged, social))


def _today_str():
    return time.strftime("%Y-%m-%d")


def _edit_state(sv, fn):
    st = sv.read_state()
    fn(st)
    with open(sv.state, "w", encoding="utf-8", newline="") as f:
        json.dump(st, f, ensure_ascii=False)


def _anon(sv):
    _, b = sv.post("/api/pass/boot", {})
    return b


def http_r1_gate(sv):
    anon = _anon(sv)
    ap, asig = anon["pass"], anon["sig"]
    pts0 = 0
    cases = (
        ("/api/gomoku/create", {"name": "anon", "pass": ap, "sig": asig}, "匿名建房"),
        ("/api/gacha/draw", {"n": 1, "pass": ap, "sig": asig}, "匿名抽卡"),
        ("/api/hb/grab", {"pass": ap, "sig": asig}, "匿名抢红包"),
        ("/api/mines/new", {"diff": "beg", "pass": ap, "sig": asig}, "匿名单人开局"),
        ("/api/gomokuai/new", {"diff": 1, "pass": ap, "sig": asig}, "匿名人机开局"),
    )
    for path, body, label in cases:
        st, r = sv.post(path, body)
        rec("R1 HTTP %s → 403 needRegister" % label,
            st == 403 and r.get("needRegister") is True, "st=%s body=%r" % (st, r))

    a = _acc(sv, "r1a", "R1A")
    _, g = sv.post("/api/gomoku/create", {"name": "R1A", "pass": a["pass"], "sig": a["sig"]})
    code = g["room"]
    # 空位 join = 占座 → 匿名 403；注册 B 加入后再用 spec 观战 → 200
    st, r = sv.post("/api/gomoku/join", {"room": code, "name": "anon", "pass": ap, "sig": asig})
    rec("R1 HTTP 匿名加入空位（占座）→ 403 needRegister",
        st == 403 and r.get("needRegister") is True, "st=%s body=%r" % (st, r))
    b = _acc(sv, "r1b", "R1B")
    st, jb = sv.post("/api/gomoku/join", {"room": code, "name": "R1B", "pass": b["pass"], "sig": b["sig"]})
    st, sp = sv.post("/api/gomoku/join", {"room": code, "name": "anon", "pass": ap, "sig": asig, "spec": 1})
    st2, view = sv.get("/api/gomoku/state?room=%s&token=%s" % (code, sp.get("spec", "")))
    pts_after_spectate = sv.read_state()["passes"][ap]["pts"]
    rec("R1 HTTP 匿名观战 200 且不发分",
        st == 200 and sp.get("spectator") is True and st2 == 200
        and pts_after_spectate == pts0,
        "join=%s spec=%r view=%s pts=%r" % (st, sp.get("spectator"), st2, pts_after_spectate))

    # 老匿名 pts 保留；link 注册后同一「想进的目标」重发成功（= 原地回去）
    _edit_state(sv, lambda st: st["passes"][ap].__setitem__("pts", 37))
    st, reg = sv.post("/api/auth/register", {"id": "r1late", "password": "pw123456",
                                             "name": "R1Late", "link": True,
                                             "pass": ap, "sig": asig})
    pts_after_reg = sv.read_state()["passes"][ap]["pts"]
    st2, g2 = sv.post("/api/gomoku/create", {"name": "anon", "pass": ap, "sig": asig})
    st3, boot = sv.post("/api/pass/boot", {"pass": ap, "sig": asig})
    rec("R1 HTTP link 注册后老分 37 无损、同请求重发 200、首访 +5",
        st == 200 and reg.get("pass") == ap and pts_after_reg == 37
        and st2 == 200 and g2.get("room") and boot.get("bonus") == 5
        and boot.get("pts") == 42,
        "reg=%s pts=%r create=%s bonus=%r pts=%r" %
        (st, pts_after_reg, st2, boot.get("bonus"), boot.get("pts")))


def http_r2_econ(sv):
    d = _acc(sv, "r2d", "R2D")
    _, b1 = sv.post("/api/pass/boot", {"pass": d["pass"], "sig": d["sig"]})
    _, b2 = sv.post("/api/pass/boot", {"pass": d["pass"], "sig": d["sig"]})
    rec("R2 HTTP 首访阈值前 5 / 阈值后 1",
        b1.get("bonus") == 5 and b2.get("bonus") == 1,
        "before=%r after=%r" % (b1.get("bonus"), b2.get("bonus")))

    q = _acc(sv, "r2q", "R2Q")
    n = len(app.QUESTIONS_DATA)
    _, q1 = sv.post("/api/quiz/done", {"answers": [0] * n, "pass": q["pass"], "sig": q["sig"]})
    _, q2 = sv.post("/api/quiz/done", {"answers": [0] * n, "pass": q["pass"], "sig": q["sig"]})
    rec("R2 HTTP 小测阈值前 10 / 阈值后 3",
        q1.get("gain") == 10 and q2.get("gain") == 3,
        "before=%r after=%r" % (q1.get("gain"), q2.get("gain")))

    a, b = _acc(sv, "r2a", "R2A"), _acc(sv, "r2b", "R2B")
    pts_a0 = sv.read_state()["passes"][a["pass"]]["pts"]
    pts_b0 = sv.read_state()["passes"][b["pass"]]["pts"]
    _, g1 = sv.post("/api/gomoku/create", {"name": "R2A", "pass": a["pass"], "sig": a["sig"]})
    _, j1 = sv.post("/api/gomoku/join", {"room": g1["room"], "name": "R2B", "pass": b["pass"], "sig": b["sig"]})
    _, r1 = sv.post("/api/gomoku/resign", {"room": g1["room"], "token": j1["token"]})
    pts_a1 = sv.read_state()["passes"][a["pass"]]["pts"]
    pts_b1 = sv.read_state()["passes"][b["pass"]]["pts"]
    rec("R2 HTTP 次数阈值前：赢家 +15、投降参与分 +3",
        pts_a1 - pts_a0 == 15 and pts_b1 - pts_b0 == 3 and r1.get("ptsGain") == 3,
        "winner=%r loser=%r ptsGain=%r" % (pts_a1 - pts_a0, pts_b1 - pts_b0, r1.get("ptsGain")))

    pts_b_before = pts_b1

    def seed(st):
        st["passes"][a["pass"]]["gk"] = 15
        st["passes"][b["pass"]]["gk"] = 15
    _edit_state(sv, seed)
    _, g2 = sv.post("/api/gomoku/create", {"name": "R2A", "pass": a["pass"], "sig": a["sig"]})
    _, j2 = sv.post("/api/gomoku/join", {"room": g2["room"], "name": "R2B", "pass": b["pass"], "sig": b["sig"]})
    _, r2 = sv.post("/api/gomoku/resign", {"room": g2["room"], "token": j2["token"]})
    pts_a2 = sv.read_state()["passes"][a["pass"]]["pts"]
    pts_b_after = sv.read_state()["passes"][b["pass"]]["pts"]
    rec("R2 HTTP 次数阈值后：赢家 15→4、投降参与分 3→0 且 hardship",
        pts_a2 - pts_a1 == 4 and r2.get("ptsGain") == 0 and r2.get("hardship") is True
        and pts_b_after == pts_b_before,
        "winner=%r ptsGain=%r hardship=%r loser_delta=%r" %
        (pts_a2 - pts_a1, r2.get("ptsGain"), r2.get("hardship"), pts_b_after - pts_b_before))

    c = _acc(sv, "r2m", "R2M")
    _edit_state(sv, lambda st: st["passes"][c["pass"]].update(
        {"earn_day": _today_str(), "earn_nominal": 750}))
    _, m = sv.post("/api/mines/new", {"diff": "beg", "pass": c["pass"], "sig": c["sig"]})
    last = None
    for y in range(m["rows"]):
        for x in range(m["cols"]):
            st, last = sv.post("/api/mines/click", {"token": m["token"], "x": x, "y": y})
            if last.get("over"):
                break
        if last.get("over"):
            break
    rec("R2 HTTP 单人越顶档：踩雷 gain=0 且 hardship",
        last and last.get("mine") is True and last.get("gain") == 0
        and last.get("hardship") is True,
        "last=%r" % ({k: last.get(k) for k in ("mine", "gain", "hardship")} if last else None))


def http_hb_decay(sv):
    accs = [_acc(sv, "hb%d" % i, "HB%d" % i) for i in range(6)]
    # 3 人在线 + GQ_HB_FAST 立刻开包
    for a in accs[:3]:
        sv.get("/api/state?pass=%s&sig=%s" % (a["pass"], a["sig"]))
    _, stt = sv.get("/api/state?pass=%s&sig=%s" % (accs[0]["pass"], accs[0]["sig"]))
    active = (stt.get("hb") or {}).get("active")
    rec("R2 HTTP 红包阈值前开包", bool(active) and active.get("decayed") is False,
        "active=%r" % (active and {k: active.get(k) for k in ("total", "left", "decayed")},))
    if not active:
        return
    first = None
    for a in accs:
        st, r = sv.post("/api/hb/grab", {"pass": a["pass"], "sig": a["sig"]})
        if first is None and st == 200:
            first = r
        if st != 200:
            break
    rec("R2 HTTP 红包阈值前金额 = nominal",
        first and first.get("decayed") is False and first.get("amt") == first.get("nominal"),
        "first=%r" % (first,))
    _edit_state(sv, lambda st: st.setdefault("hb", {}).update(
        {"day": _today_str(), "left": 0}))
    sv.get("/api/state?pass=%s&sig=%s" % (accs[0]["pass"], accs[0]["sig"]))
    sv.get("/api/state?pass=%s&sig=%s" % (accs[1]["pass"], accs[1]["sig"]))
    sv.get("/api/state?pass=%s&sig=%s" % (accs[2]["pass"], accs[2]["sig"]))
    _, stt2 = sv.get("/api/state?pass=%s&sig=%s" % (accs[0]["pass"], accs[0]["sig"]))
    act2 = (stt2.get("hb") or {}).get("active")
    st, g = sv.post("/api/hb/grab", {"pass": accs[0]["pass"], "sig": accs[0]["sig"]})
    rec("R2 HTTP 红包阈值后金额 = int(nominal×0.3)",
        act2 and act2.get("decayed") is True and st == 200
        and g.get("decayed") is True and g.get("amt") == int(g.get("nominal", 0) * 0.3),
        "active=%r grab=%r" % (act2 and act2.get("decayed"), g))


def http_account_edit(sv):
    """账号自助改资料（2026-11-14）：改名同时写 users.name 与 passes[pid].name
    （pass_display 先读档案名，只改一处会出现「改完名字没变」）；改密码验旧密码、
    复用 AUTH_FAILS 限流，pass 不变所以别处登录不掉。"""
    u = _acc(sv, "edituser", "旧名")
    pw = {"pass": u["pass"], "sig": u["sig"]}

    # 建房会把昵称写进 passes[pid].name，先制造「档案名与账号名一致」的现场
    sv.post("/api/gomoku/create", dict(pw, name="旧名"))
    sv.post("/api/message", dict(pw, text="改资料测试"))
    _, bd = sv.get("/api/board")
    before = next((m.get("name") for m in reversed(bd.get("messages", []))
                   if m.get("pid") == u["pass"]), None)

    st, b = sv.post("/api/auth/profile", dict(pw, name="新名"))
    rec("改资料 HTTP 改名成功", st == 200 and b.get("name") == "新名", "st=%r %r" % (st, b))
    _, boot = sv.post("/api/pass/boot", dict(pw))
    rec("改资料 HTTP 改名后 boot 下发新名字", boot.get("name") == "新名",
        "name=%r" % (boot.get("name"),))
    _, lg = sv.post("/api/auth/login", {"id": "edituser", "password": "pw123456"})
    rec("改资料 HTTP 改名后登录回新名字", lg.get("name") == "新名", "name=%r" % (lg.get("name"),))
    _, bd2 = sv.get("/api/board")
    after = next((m.get("name") for m in reversed(bd2.get("messages", []))
                  if m.get("pid") == u["pass"]), None)
    rec("改资料 HTTP 改名覆盖通行证档案名（历史留言署名跟着变）",
        before == "旧名" and after == "新名", "before=%r after=%r" % (before, after))

    st, b = sv.post("/api/auth/profile", dict(pw, name="   "))
    rec("改资料 HTTP 空名字 400", st == 400 and b.get("error"), "st=%r %r" % (st, b))
    st, b = sv.post("/api/auth/profile", dict(pw, name="x" * 17))
    rec("改资料 HTTP 超长名字 400（不静默截断）", st == 400, "st=%r %r" % (st, b))
    st, b = sv.post("/api/auth/profile", {"name": "黑客", "pass": u["pass"], "sig": "bad"})
    rec("改资料 HTTP 假签名 403", st == 403, "st=%r %r" % (st, b))
    _, anon = sv.post("/api/pass/boot", {})
    st, b = sv.post("/api/auth/profile", {"name": "匿名改名", "pass": anon["pass"], "sig": anon["sig"]})
    rec("改资料 HTTP 匿名通行证 403 needRegister", st == 403 and b.get("needRegister") is True,
        "st=%r %r" % (st, b))

    st, b = sv.post("/api/auth/password", dict(pw, old="wrongpw", new="newpw123"))
    rec("改密码 HTTP 旧密码错 403", st == 403 and "当前密码" in (b.get("error") or ""),
        "st=%r %r" % (st, b))
    st, b = sv.post("/api/auth/password", dict(pw, old="pw123456", new="123"))
    rec("改密码 HTTP 新密码太短 400", st == 400, "st=%r %r" % (st, b))
    st, b = sv.post("/api/auth/password", dict(pw, old="pw123456", new="newpw123"))
    rec("改密码 HTTP 改成功", st == 200 and b.get("ok") is True, "st=%r %r" % (st, b))
    st, lg2 = sv.post("/api/auth/login", {"id": "edituser", "password": "newpw123"})
    rec("改密码 HTTP 新密码可登录且 pass 不变",
        st == 200 and lg2.get("pass") == u["pass"], "st=%r pass=%r" % (st, lg2.get("pass")))
    st, lg3 = sv.post("/api/auth/login", {"id": "edituser", "password": "pw123456"})
    rec("改密码 HTTP 旧密码已失效 403", st == 403, "st=%r %r" % (st, lg3))

    # 限流与登录共用一套计数：连错 8 次锁 5 分钟（否则这里就是免限流的爆破口）
    u2 = _acc(sv, "bruteuser", "爆破")
    sts = [sv.post("/api/auth/password", dict(u2, old="nope%d" % i, new="abcdef1"))[0]
           for i in range(8)]
    rec("改密码 HTTP 旧密码连错 8 次后 429", sts[:7] == [403] * 7 and sts[-1] == 429,
        "sts=%r" % (sts,))


def test_http_account():
    sv = Srv()
    try:
        http_account_edit(sv)
    except Exception:
        rec("http_account_edit HTTP 异常", False, traceback.format_exc())
    finally:
        sv.close()


def http_boot_identity(sv):
    u = _acc(sv, "bootid", "BootId")
    _, b = sv.post("/api/pass/boot", {"pass": u["pass"], "sig": u["sig"]})
    rec("HTTP 注册通行证 boot 回传服务端身份（刷新可恢复登录态）",
        b.get("reg") is True and b.get("name") == "BootId" and b.get("uid") == "bootid",
        "reg=%r name=%r uid=%r" % (b.get("reg"), b.get("name"), b.get("uid")))
    _, ab = sv.post("/api/pass/boot", {})
    rec("HTTP 匿名 boot 不回传账号身份",
        ab.get("reg") is False and ab.get("name") is None and ab.get("uid") is None,
        "reg=%r name=%r uid=%r" % (ab.get("reg"), ab.get("name"), ab.get("uid")))


def test_http_econ():
    sv = Srv()
    try:
        for fn in (http_r1_gate, http_r2_econ, http_boot_identity):
            try:
                fn(sv)
            except Exception:
                rec(fn.__name__ + " HTTP 异常", False, traceback.format_exc())
    finally:
        sv.close()
    sv2 = Srv(env_extra={"GQ_HB_FAST": "1"})
    try:
        http_hb_decay(sv2)
    except Exception:
        rec("http_hb_decay HTTP 异常", False, traceback.format_exc())
    finally:
        sv2.close()
    src_http = open(os.path.join(ROOT, "js", "http.js"), encoding="utf-8").read()
    src_boot = open(os.path.join(ROOT, "js", "boot.js"), encoding="utf-8").read()
    rec("R1 前端 403 needRegister 原地重发 + 注册后 flush",
        "GQ_REG_GATE" in src_http and "_post(url,b,false)" in src_http
        and "REG_WAITERS" in src_boot and "flushRegWaiters()" in src_boot,
        "http.js/boot.js 未见重发或 flush 钩子")


def test_crash_safe_silences_disconnect():
    """断连不应污染日志（2026-11-13）：客户端关页/切网导致写响应抛 BrokenPipe，
    以前会打完整栈，一天 40+ 条把 journalctl 淹没，真错误要翻半天才找到。
    真实异常仍必须打栈 + 回 500。"""
    h = app.Handler.__new__(app.Handler)      # 不走 __init__，不建 socket
    sent = []
    h._json = lambda obj, status=200: sent.append(status)

    def boom(exc):
        def fn():
            raise exc
        return fn

    with mock_patch("app.traceback.print_exc") as pe:
        h._crash_safe(boom(BrokenPipeError(32, "Broken pipe")))
        quiet = pe.call_count == 0 and sent == []
        h._crash_safe(boom(ConnectionResetError(104, "Connection reset by peer")))
        quiet = quiet and pe.call_count == 0 and sent == []

    with mock_patch("app.traceback.print_exc") as pe:
        h._crash_safe(boom(ValueError("真错误")))
        loud = pe.call_count == 1 and sent == [500]

    rec("断连（BrokenPipe/ConnectionReset）不进日志也不回 500", quiet)
    rec("真实异常仍打栈并回 500", loud, "sent=%r" % sent)


def test_static_whitelist():
    """静态白名单收口（2026-11-13）：vendor/ 子目录只放行 .svg/.js。

    背景：原规则 `vendor/<子目录>/<任意文件>` 全放行，导致 vendor/rapfi/ 的引擎二进制、
    10MB 权重、config.toml 以及部署侧 compat/ 的 libc 都能被公网直接下载（白耗流量包）。
    """
    ok_paths = [
        "vendor/mahjong/Man1.svg",          # 牌面：必须继续可下载
        "vendor/mahjong/Back.svg",
        "vendor/rapfi/panel.js",            # 子目录里的前端脚本仍放行
        "vendor/echarts.min.js",            # 顶层 vendor 文件走原规则
        "js/gomokuai.js",
    ]
    bad_paths = [
        "vendor/rapfi/config.toml",
        "vendor/rapfi/pbrain-rapfi-linux-clang-avx2",
        "vendor/rapfi/pbrain-rapfi-windows-avx2.exe",
        "vendor/rapfi/mix9svqfreestyle_bsmix.bin.lz4",
        "vendor/rapfi/model210901.bin",
        "vendor/rapfi/AUTHORS",
        "vendor/rapfi/README.md",
        "vendor/mahjong/LICENSE.md",
        "vendor/mahjong/README.md",
        "vendor/rapfi/run-rapfi.sh",        # 部署侧包装脚本，不该对外
        "vendor/rapfi/compat/libc.so.6",    # 4 段路径，本就拒
        "vendor/../state.json",
        "state.json",
        "app.py",
    ]
    leaked = [p for p in bad_paths if app.static_allowed(p)]
    missing = [p for p in ok_paths if not app.static_allowed(p)]
    rec("静态白名单：vendor 子目录只放行 svg/js", not leaked and not missing,
        "误放行=%r 误拦截=%r" % (leaked, missing))


def test_http_batch3():
    sv = Srv()
    try:
        for fn in (http_draw_touch, http_draw_leave_guess, http_spy_settle,
                   http_spy_ghost_seat, http_spy_desc_retry, http_spy_skip_vote,
                   http_spy_tie_end, http_gomoku_offline_resign, http_gomoku_present_resign,
                   http_gomoku_swap_then_resign, http_gomoku_rematch_then_resign,
                   http_gacha_double_click, http_rx_week, http_rogue_board):
            try:
                fn(sv)
            except Exception:
                rec(fn.__name__ + " HTTP 异常", False, traceback.format_exc())
    finally:
        sv.close()


def main():
    playlog.DB = ":memory:"  # 进程内场景的游玩日志不落盘
    for fn in (test_mj, test_mj_ui_fixes, test_mj_ai, test_host, test_touch, test_art, test_duel_cal,
               test_memory_once, test_quiz_card_latest, test_quiz_hide_no_resubmit,
               test_hongbao_doc, test_visit_registered_only, test_hb_register_only,
               test_gacha_pity, test_http_econ, test_http_account,
               test_crash_safe_silences_disconnect,
               test_static_whitelist, test_http_batch3):
        try:
            fn()
        except Exception:
            rec(fn.__name__ + " 异常", False, traceback.format_exc())
    bad = [x for x in RESULTS if not x[1]]
    print("\n%d/%d PASS" % (len(RESULTS) - len(bad), len(RESULTS)))
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
