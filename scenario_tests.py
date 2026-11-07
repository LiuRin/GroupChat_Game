#!/usr/bin/env python
"""仓库内场景回归（秒级、不碰 state.json）：覆盖 2026-11-07 复核批次的修复。

覆盖：
  MJ 杠后总张数 15（加杠 / 抢杠窗口全员过 / 窗口期和牌 / 暗杠两路径）+ 流局清快照；
  五个房间游戏房主不悬空、房主不在场时开局 400（不是 403）；五子棋座位不残留；
  画猜 D-01 补笔（since=5 含 [5,6]、单间隔 12 笔、不重发、跨轮清理）；
  画猜作品白名单（拒 svg / 放行 png）；卧底 left 不算在场。

用法：python scenario_tests.py      全绿退出码 0，任何 FAIL 退出码 1。
load_state/save_state/LOCK 全部 monkeypatch 成内存字典，不读写真实 state.json。
"""
import contextlib
import sys
import time
import traceback

sys.path.insert(0, __file__.rsplit("\\", 1)[0])

import gq.rooms as R
import gq.games.draw as D
import gq.games.spy as SP
import gq.games.duel as DU
import gq.games.gomoku as GK
from gq.games import mj as MJ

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

    # 麻将（shell，4 座）：房主 left → 剩 3 人 → 400
    store, code, toks = _mk(MJ, 4)
    room = store["mj"]["rooms"][code]
    room["players"][0]["left"] = True
    st = _start(MJ, code, toks[1], "/api/mj/start")
    rec("麻将 host 不悬空且开局 400", room["host"] in _seats(room) and st == 400,
        "host ok=%s start=%s" % (room["host"] in _seats(room), st))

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


def main():
    for fn in (test_mj, test_host, test_touch, test_art, test_duel_cal):
        try:
            fn()
        except Exception:
            rec(fn.__name__ + " 异常", False, traceback.format_exc())
    bad = [x for x in RESULTS if not x[1]]
    print("\n%d/%d PASS" % (len(RESULTS) - len(bad), len(RESULTS)))
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
