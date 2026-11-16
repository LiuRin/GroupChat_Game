#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""P2 规则修复回归（2026-11-11 审查批 P2-13 / P2-17 / P2-19 / P2-20）

隔离方式：导入 gq 前把 GQ_STATE / GQ_PLAYLOG 指到本进程专属临时目录
用法：python p2_rules_tests.py，全绿退出码 0，任何 FAIL 退出码 1
"""
import os
import random
import shutil
import sys
import tempfile
import time
import traceback

TMP = tempfile.mkdtemp(prefix="gq-p2-rules-")
os.environ["GQ_STATE"] = os.path.join(TMP, "state.json")
os.environ["GQ_PLAYLOG"] = os.path.join(TMP, "plays.db")

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))  # 项目根（本文件在 tests/）
sys.path.insert(0, ROOT)

from gq import playlog
from gq.games import draw as D
from gq.games import mj as MJ
from gq.games import mines as M
from gq.registry import GAMES

RESULTS = []


def rec(name, ok, detail=""):
    RESULTS.append((name, bool(ok), detail))
    print(("PASS " if ok else "FAIL ") + name + ("  :: " + detail if detail else ""))


def check(name, fn):
    try:
        fn()
    except AssertionError as e:
        rec(name, False, str(e) or "assert failed")
    except Exception:
        rec(name, False, traceback.format_exc().splitlines()[-1])
    else:
        rec(name, True)


# ---------- P2-13 扫雷求解器 ----------
def t_mines_clue_one_not_all_safe():
    mines = {(1, 0)}
    safes, _ = M._solve_round(3, 3, mines, {(0, 0)}, set())
    assert not (safes & mines), safes
    assert (1, 0) not in safes, safes
    # 全局只剩 1 雷且已被这格提示占满，其余 5 格才是确定安全
    assert safes == {(2, 0), (2, 1), (0, 2), (1, 2), (2, 2)}, safes


def t_mines_known_neighbor_subtracted():
    mines = {(0, 0), (2, 0)}
    safes, newmines = M._solve_round(3, 3, mines, {(1, 0)}, set(mines))
    assert not (safes & mines), safes
    assert safes == {(0, 1), (0, 2), (1, 1), (1, 2), (2, 1), (2, 2)}, safes
    assert newmines == set(), newmines


def t_mines_clue_fills_unknown_as_mines():
    mines = {(1, 0), (0, 1), (1, 1)}
    safes, newmines = M._solve_round(2, 2, mines, {(0, 0)}, set())
    assert safes == set(), safes
    assert newmines == mines, newmines


def t_mines_solvable_legal_first_click():
    mines = {(x, 0) for x in range(9)}
    assert M._solvable(9, 9, mines, 4, 8)


def t_mines_guess_board_rejected():
    # 固定雷图：首击 3×3 无雷，但确定推理会卡住，只能猜
    mines = {(0, 8), (3, 6), (3, 7), (6, 0), (6, 1), (6, 7),
             (8, 0), (8, 1), (8, 2), (8, 3)}
    zone = {(4, 4)} | set(M._neighbors(4, 4, 9, 9))
    assert not (mines & zone)
    assert not M._solvable(9, 9, mines, 4, 4)


def t_mines_gen_keeps_first_click_safe():
    random.seed(1)
    s = {"cols": 9, "rows": 9, "n": 10, "mines": None, "start": None}
    M._gen_mines(s, 4, 4)
    zone = {(4, 4)} | set(M._neighbors(4, 4, 9, 9))
    assert len(s["mines"]) == 10
    assert not (s["mines"] & zone)
    assert M._solvable(9, 9, s["mines"], 4, 4)


def t_mines_gen_corners_never_mined():
    """四角永不出雷（2026-11-16 用户要求）：三档 × 多局都不能在角上埋雷。"""
    random.seed(7)
    # 高级单局 _gen_mines 约 0.4s（_solvable 全盘试推），局数按下料时间收着给
    for diff, runs in (("beg", 20), ("inter", 5), ("exp", 2)):
        cols, rows, n = M.DIFFS[diff]
        corner = {(0, 0), (cols - 1, 0), (0, rows - 1), (cols - 1, rows - 1)}
        for _ in range(runs):
            s = {"cols": cols, "rows": rows, "n": n, "mines": None, "start": None}
            M._gen_mines(s, cols // 2, rows // 2)
            assert len(s["mines"]) == n, (diff, len(s["mines"]))
            assert not (s["mines"] & corner), (diff, sorted(s["mines"] & corner))


# ---------- P2-17 画猜首中战报 ----------
def t_draw_first_hit_report_hides_word():
    data = {"users": {"u1": {"name": "甲", "pass": "p1"},
                      "u2": {"name": "乙", "pass": "p2"}}, "passes": {}}
    room = {"players": [
                {"token": "t0", "name": "画师", "pass": "p2", "score": 0},
                {"token": "t1", "name": "猜一", "pass": "p1", "score": 0},
                {"token": "t2", "name": "猜二", "pass": None, "score": 0}],
            "painterIdx": 0, "hits": [], "feed": [], "word": "测试答案",
            "phase": "draw", "_gains": {}, "_hardship": {}}
    n, iscore = D.draw_on_guess(room, data, room["players"][1])
    assert (n, iscore) == (1, 8), (n, iscore)
    assert room["phase"] == "draw"
    assert len(room["hits"]) == 1
    reports = [r["txt"] for r in (data.get("reports") or [])]
    assert any("猜中了" in t for t in reports), reports
    assert all("测试答案" not in t for t in reports), reports
    assert all("测试答案" not in f["t"] for f in room["feed"]), room["feed"]


# ---------- 麻将公共构造 ----------
def mj_first_round_room():
    room = MJ.mj_room("1234", "t0", "A", "p0")
    for i in range(1, 4):
        room["players"].append({"token": "t%d" % i, "name": chr(65 + i),
                                "pass": "p%d" % i, "score": 0})
    MJ.mj_deal_hand(room, time.time(), random.Random(7))
    room["status"] = "playing"
    room["phase"] = "discard"
    room["turn"] = 0
    room["firstAround"] = 0
    room["firstDiscards"] = []
    room["points"] = [MJ.START_PTS] * 4
    room["kyoutaku"] = 0
    room["deadwall"] = list(range(14))
    room["wall"] = list(range(100, 136))
    base = [4, 13, 22, 31, 33, 44, 53, 62, 71, 80, 89, 98, 107]
    for i in range(4):
        room["hands"]["t%d" % i] = base[:]
        room["riichi"]["t%d" % i] = False
        room["ippatsu"]["t%d" % i] = False
        room["daburu"]["t%d" % i] = False
        room["furiten"]["t%d" % i] = False
    return room


def t_mj_four_winds_abort():
    room = mj_first_round_room()
    room["drawn"] = 108
    for i, tile in enumerate((108, 109, 110, 111)):
        if i:
            MJ.mj_advance(room, {}, time.time())
            room["hands"]["t%d" % i][0] = tile
        MJ.mj_discard(room, {}, room["players"][i], tile, now=time.time())
    assert room["honba"] == 1, room["honba"]
    assert any("四风连打" in x for x in room["log"]), room["log"][-3:]


def t_mj_same_number_not_four_winds():
    room = mj_first_round_room()
    room["drawn"] = 3
    for i, tile in enumerate((3, 0, 1, 2)):
        if i:
            MJ.mj_advance(room, {}, time.time())
            room["hands"]["t%d" % i][0] = tile
        MJ.mj_discard(room, {}, room["players"][i], tile, now=time.time())
    assert room["honba"] == 0, room["honba"]
    assert room["firstDiscards"] == [0, 0, 0, 0], room["firstDiscards"]
    assert not any("四风连打" in x for x in room["log"]), room["log"][-3:]


# ---------- P2-20 摸牌后立直 ----------
def t_mj_riichi_after_draw():
    room = mj_first_round_room()
    room["hands"]["t0"] = [0, 4, 8, 36, 40, 44, 72, 76, 80, 108, 109, 12, 32]
    room["drawn"] = 19
    room["wall"] = list(range(20, 100))
    # 旧 13 张不听，摸入 5m 并拟打 9m 后才听牌，旧前置检查会误拒
    assert not MJ.mj_is_tenpai(room, "t0")
    err = MJ.mj_discard(room, {}, room["players"][0], 32, riichi=True, now=time.time())
    assert err is None, err
    assert room["riichi"]["t0"] is True
    assert room["points"][0] == MJ.START_PTS - 1000
    assert room["kyoutaku"] == 1
    assert room["rivers"]["t0"][-1] == {"t": 32, "riichi": True}
    assert room["drawn"] is None
    assert 19 in room["hands"]["t0"]
    assert 32 not in room["hands"]["t0"]
    assert MJ.mj_is_tenpai(room, "t0")


def t_mj_riichi_without_tenpai_rejected():
    room = mj_first_round_room()
    room["drawn"] = 20
    before = (room["hands"]["t0"][:], room["drawn"], dict(room["riichi"]),
              dict(room["ippatsu"]), list(room["points"]), room["kyoutaku"],
              len(room["rivers"]["t0"]), list(room["firstDiscards"]), room["phase"])
    err = MJ.mj_discard(room, {}, room["players"][0], 4, riichi=True, now=time.time())
    after = (room["hands"]["t0"][:], room["drawn"], dict(room["riichi"]),
             dict(room["ippatsu"]), list(room["points"]), room["kyoutaku"],
             len(room["rivers"]["t0"]), list(room["firstDiscards"]), room["phase"])
    assert err is not None
    assert before == after
    assert not room["riichi"]["t0"]


def t_register_max_players():
    assert GAMES["draw"]["max_players"] == 8
    assert GAMES["mj"]["max_players"] == 4


TESTS = [
    ("扫雷 1 提示不再把三个未知邻格全判安全", t_mines_clue_one_not_all_safe),
    ("扫雷 提示数扣除已知邻雷后推出安全格", t_mines_known_neighbor_subtracted),
    ("扫雷 提示数等于未知邻格数时判全雷", t_mines_clue_fills_unknown_as_mines),
    ("扫雷 合法首击棋盘判可解", t_mines_solvable_legal_first_click),
    ("扫雷 确定推理卡住的盘判不可解", t_mines_guess_board_rejected),
    ("扫雷 布雷保留首击 3×3 安全且可解", t_mines_gen_keeps_first_click_safe),
    ("扫雷 四角永不出雷", t_mines_gen_corners_never_mined),
    ("画猜 首中战报不含答案且继续本轮", t_draw_first_hit_report_hides_word),
    ("麻将 四家首打风牌触发四风连打", t_mj_four_winds_abort),
    ("麻将 四家首打相同数字牌不触发四风连打", t_mj_same_number_not_four_winds),
    ("麻将 摸牌成听后拟打可立直", t_mj_riichi_after_draw),
    ("麻将 不听立直被拒且状态不变", t_mj_riichi_without_tenpai_rejected),
    ("注册表 draw/mj 座位上限与原有容量一致", t_register_max_players),
]

for name, fn in TESTS:
    check(name, fn)

if playlog._conn is not None:
    playlog._conn.close()
shutil.rmtree(TMP, ignore_errors=True)

failed = [r for r in RESULTS if not r[1]]
print("\n%d/%d passed" % (len(RESULTS) - len(failed), len(RESULTS)))
sys.exit(1 if failed else 0)
