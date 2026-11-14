#!/usr/bin/env python
"""P2-10/11/12 经济修复的隔离行为测试（2026-11-11 审查批次）。

覆盖：
  P2-10 连连看 ll 每日次数跨天清零：旧日期 ll=10，次日首局发 8 分、计数 1；同日仍降速；
  P2-11 无人得分不发名次奖励：单人不消除、多人全零分都不发奖，正常名次奖励不变；
  P2-12 新市场初始化必须落盘、仅最高资产刷新时也落盘。

隔离：复用 scenario_tests 的 rec / patch / H 工具，状态与存档用内存模型（load_state
每次从「已落盘」快照深拷贝，save_state 才更新快照），游玩日志写 :memory:。
不启动 scenario_tests.main，不读写真实 state.json / plays.db。

用法：python p2_economy_tests.py   全绿退出码 0，任何 FAIL 退出码 1。
"""
import copy
import os
import sys
import time
import traceback

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import scenario_tests as ST

from gq import playlog
import gq.games.lianli as LL
import gq.games.stocks as SK
from gq.auth import sign

playlog.DB = ":memory:"          # 进程内结算的游玩日志不落盘


def _today():
    return time.strftime("%Y-%m-%d")


def _ll_room(rows):
    """rows: (token, name, pass, score)。结算只读分数与座位顺序，其余字段给足即可。"""
    return {"status": "playing", "gameNo": 1, "log": [], "winners": [], "standings": [],
            "_gains": {}, "_hardship": {}, "endsAt": None, "turnEndsAt": None, "sel": None,
            "players": [{"token": t, "name": n, "pass": p, "score": s} for t, n, p, s in rows]}


def _settle(rows, passes, users):
    data = {"passes": passes, "users": users}
    room = _ll_room(rows)
    LL.lianli_settle(room, data, "测试")
    return data, room


# ============ P2-10 跨天清零 ============
def test_ll_daily_reset():
    data, room = _settle([("t1", "A", "p1", 10)],
                         {"p1": {"pts": 0, "day": "2020-01-01", "ll": 10, "st": {}}},
                         {"u1": {"pass": "p1"}})
    rec = data["passes"]["p1"]
    ST.rec("P2-10 跨天：旧日期 ll=10，次日首局发 8 分、计数 1",
           rec["pts"] == 8 and rec["ll"] == 1 and rec["day"] == _today()
           and room["_gains"] == {"t1": 8},
           "pts=%r ll=%r day=%r gains=%r" %
           (rec["pts"], rec["ll"], rec["day"], room["_gains"]))

    data, room = _settle([("t1", "A", "p2", 10)],
                         {"p2": {"pts": 0, "day": _today(), "ll": 10, "st": {}}},
                         {"u1": {"pass": "p2"}})
    rec = data["passes"]["p2"]
    ST.rec("P2-10 同日：ll 已满 10 局，仍按 0.3 降速发 2 分、计数 11",
           rec["pts"] == 2 and rec["ll"] == 11 and room["_gains"] == {"t1": 2}
           and room["_hardship"] == {"t1": True},
           "pts=%r ll=%r gains=%r hards=%r" %
           (rec["pts"], rec["ll"], room["_gains"], room["_hardship"]))


# ============ P2-11 零分不发名次奖励 ============
def test_ll_zero_no_award():
    data, room = _settle([("t1", "A", "p1", 0)],
                         {"p1": {"pts": 50, "day": _today(), "ll": 0, "st": {}}},
                         {"u1": {"pass": "p1"}})
    ST.rec("P2-11 单人不消除零分：积分不动、无奖励、无冠军",
           data["passes"]["p1"]["pts"] == 50 and room["_gains"] == {}
           and room["winners"] == [] and room["standings"][0]["win"] is False,
           "pts=%r gains=%r winners=%r standings=%r" %
           (data["passes"]["p1"]["pts"], room["_gains"], room["winners"], room["standings"]))

    passes = {"p%d" % i: {"pts": 10 * i, "day": _today(), "ll": 0, "st": {}} for i in (1, 2, 3)}
    users = {"u%d" % i: {"pass": "p%d" % i} for i in (1, 2, 3)}
    data, room = _settle([("t1", "A", "p1", 0), ("t2", "B", "p2", 0), ("t3", "C", "p3", 0)],
                         passes, users)
    pts = [data["passes"]["p%d" % i]["pts"] for i in (1, 2, 3)]
    ST.rec("P2-11 多人全零分：按入座顺序也不分奖励差",
           pts == [10, 20, 30] and room["_gains"] == {} and room["winners"] == []
           and [s["rank"] for s in room["standings"]] == [1, 2, 3]
           and not any(s["win"] for s in room["standings"]),
           "pts=%r gains=%r winners=%r standings=%r" %
           (pts, room["_gains"], room["winners"], room["standings"]))


# ============ P2-11 正常名次奖励保留 ============
def test_ll_normal_award():
    passes = {"p%d" % i: {"pts": 0, "day": _today(), "ll": 0, "st": {}} for i in (1, 2, 3)}
    users = {"u%d" % i: {"pass": "p%d" % i} for i in (1, 2, 3)}
    data, room = _settle([("t1", "A", "p1", 30), ("t2", "B", "p2", 20), ("t3", "C", "p3", 10)],
                         passes, users)
    pts = [data["passes"]["p%d" % i]["pts"] for i in (1, 2, 3)]
    counters = [data["passes"]["p%d" % i]["ll"] for i in (1, 2, 3)]
    st = [(s["rank"], s["win"]) for s in room["standings"]]
    ST.rec("P2-11 正常结算：30/20/10 分 → 8/4/2，ll 各计 1 局",
           pts == [8, 4, 2] and counters == [1, 1, 1]
           and room["_gains"] == {"t1": 8, "t2": 4, "t3": 2}
           and room["winners"] == ["A"] and st == [(1, True), (2, False), (3, False)],
           "pts=%r ll=%r gains=%r winners=%r standings=%r" %
           (pts, counters, room["_gains"], room["winners"], room["standings"]))
    reps = [r["txt"] for r in data.get("reports", [])]
    ST.rec("P2-11 正常结算仍写冠军战报",
           len(reps) == 1 and "A 连连看登顶（30 分）" in reps[0], "reports=%r" % (reps,))


# ============ P2-12 行情落盘 ============
class Clock:
    """只替换 stocks 模块的 time：控制 bucket，同时保留真实日期/时区给 _today()/_hour_str()。"""

    def __init__(self, t):
        self.t = t

    def time(self):
        return self.t

    def strftime(self, fmt, *args):
        return time.strftime(fmt, *args) if args else time.strftime(fmt)

    def localtime(self, secs):
        return time.localtime(secs)


def _persist(initial=None):
    """模拟「每次从未落盘的空账本读取」：load 深拷贝快照，save 才更新快照。"""
    persisted = copy.deepcopy(initial or {})
    saves = []

    def load():
        return copy.deepcopy(persisted)

    def save(data):
        snap = copy.deepcopy(data)
        saves.append(snap)
        persisted.clear()
        persisted.update(snap)

    return persisted, saves, load, save


def _use_memory_store(initial=None):
    persisted, saves, load, save = _persist(initial)
    ST.patch(SK, persisted)
    SK.load_state = load
    SK.save_state = save
    return persisted, saves


def test_stocks_init_persisted():
    persisted, saves = _use_memory_store()
    clock = Clock(100000.0)
    old_time = SK.time
    SK.time = clock
    try:
        h = ST.H("/api/stocks/state")
        SK.stocks_state(h)
        b0 = int(clock.t // SK.BUCKET)
        live = SK._live()
        mkt = persisted.get("stocks", {}).get("market", {})
        ST.rec("P2-12 新市场首次初始化即落盘（全量、面值/桶/历史/基线种子）",
               ST.status(h) == 200 and len(saves) == 1 and len(mkt) == len(live)
               and all(mkt[s["id"]]["price"] == SK.E("face") and mkt[s["id"]]["bucket"] == b0
                       and mkt[s["id"]]["hist"] == [SK.E("face")] and "bema" in mkt[s["id"]]
                       for s in live),
               "saves=%d mkt=%r" % (len(saves), mkt))

        clock.t += SK.BUCKET + 1
        h2 = ST.H("/api/stocks/state")
        SK.stocks_state(h2)
        mkt = persisted["stocks"]["market"]
        m1 = mkt["spy"]
        b1 = int(clock.t // SK.BUCKET)
        view = {r["id"]: r for r in ST.body(h2)["state"]["market"]}
        ST.rec("P2-12 未落盘的空账本不会反复初始化：下一小时推进并落盘",
               len(saves) == 2 and m1["bucket"] == b1 and len(m1["hist"]) == 2
               and m1["hist"][-1] == m1["price"]
               and all(view[s["id"]]["price"] == mkt[s["id"]]["price"] for s in live),
               "saves=%d spy=%r" % (len(saves), m1))
    finally:
        SK.time = old_time


def test_stocks_peak_saved():
    clock = Clock(200000.0)
    old_time = SK.time
    SK.time = clock
    try:
        seed = {"passes": {"p_reg": {"pts": 120000.0, "day": _today(), "st": {"sk_peak": 90000},
                                     "ach": [], "owned": [], "name": "P1", "cosmetics": {}}},
                "users": {"u_reg": {"pass": "p_reg", "name": "P1"}},
                "stocks": {}}
        SK.stocks_market(seed)    # 新格式市场（带 bema，不会误触发迁移）
        persisted, saves = _use_memory_store(seed)
        sig = sign("p_reg")
        path = "/api/stocks/state?pass=p_reg&sig=" + sig

        h = ST.H(path)
        SK.stocks_state(h)
        ST.rec("P2-12 查看即开户落盘、峰值随总资产刷新（积分直连）",
               ST.status(h) == 200 and len(saves) == 1
               and persisted["stocks"]["ports"]["p_reg"].get("opened") is True
               and persisted["passes"]["p_reg"]["st"]["sk_peak"] == 120000
               and ST.body(h)["state"]["me"]["total"] == 120000.0,
               "saves=%d rec=%r me=%r" %
               (len(saves), persisted["passes"]["p_reg"]["st"],
                (ST.body(h).get("state") or {}).get("me")))

        h2 = ST.H(path)
        SK.stocks_state(h2)
        ST.rec("P2-12 行情与峰值都无变化时不重复落盘",
               len(saves) == 1, "saves=%d" % len(saves))
    finally:
        SK.time = old_time


def main():
    for fn in (test_ll_daily_reset, test_ll_zero_no_award, test_ll_normal_award,
               test_stocks_init_persisted, test_stocks_peak_saved):
        try:
            fn()
        except Exception:
            ST.rec(fn.__name__ + " 异常", False, traceback.format_exc())
    bad = [x for x in ST.RESULTS if not x[1]]
    print("\n%d/%d PASS" % (len(ST.RESULTS) - len(bad), len(ST.RESULTS)))
    return 1 if bad else 0


if __name__ == "__main__":
    raise SystemExit(main())
