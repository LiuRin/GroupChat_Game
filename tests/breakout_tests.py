#!/usr/bin/env python
"""弹球消砖块测试（2026-11-15 breakout-dev）。

覆盖：服务端权威分数重算 / dirty 物理闸 / **通关判定不信客户端**（报 cleared 但砖块
没消完 → 零定额、零胜场、首胜成就不可得，P1 回归锁定）/ 一局一销 / 成就阈值可达。

隔离：GQ_PLAYLOG 临时库（不写生产 plays.db）；load_state/save_state/LOCK 内存替身，
不读写真实 state.json。

用法：python tests/breakout_tests.py   全绿退出码 0，任何 FAIL 退出码 1。
"""
import contextlib
import os
import sys
import tempfile
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from gq import playlog

_TMP = tempfile.mkdtemp(prefix="gq_bk_test_")
playlog.DB = os.path.join(_TMP, "plays.db")
playlog._conn = None

import gq.games.breakout as BK
from gq.auth import sign

PID = "pid-bk-test"
PID2 = "pid-bk-anon"
DATA = {}
RESULTS = []


def rec(name, ok, detail=""):
    RESULTS.append(ok)
    print(("PASS " if ok else "FAIL ") + name + (("  :: " + str(detail)) if detail and not ok else ""))


class H:
    """最小 handler 桩：只收 _json 的回包。"""

    def __init__(self):
        self.body, self.code = None, None

    def _json(self, body, code=200):
        self.body, self.code = body, code


def _fresh():
    global DATA
    DATA = {"users": {"tester": {"display": "Tester", "name": "Tester", "pass": PID}},
            "passes": {}, "feed": [], "notices": []}
    BK.SESSIONS.clear()
    BK.load_state = lambda: DATA
    BK.save_state = lambda data: None
    BK.LOCK = contextlib.nullcontext()


def _payload(**kw):
    p = {"pass": PID, "sig": sign(PID)}
    p.update(kw)
    return p


def _new(diff, pid=PID):
    h = H()
    BK.new(h, {"pass": pid, "sig": sign(pid), "diff": diff}) if pid else BK.new(h, {"diff": diff})
    return h


def _end(token, **kw):
    h = H()
    p = _payload(token=token)
    p.update(kw)
    BK.end(h, p)
    return h


def main():
    _fresh()

    # ① P1 回归：报 cleared=true 但砖块只消 1 块（参数全部合法、不 dirty）→ 零定额
    h = _new("easy")
    tok = h.body["token"]
    h = _end(tok, bricksN=1, bricksH=0, maxCombo=1, livesLeft=5, secs=3.0, cleared=True)
    st = DATA["passes"].get(PID, {}).get("st", {})
    rec("P1 回归：cleared 但砖数不足 → 不发定额、不记胜场、不给首胜成就",
        h.code == 200 and h.body["gain"] == 0 and h.body["cleared"] is False
        and h.body["dirty"] is False and st.get("bkn_w", 0) == 0
        and not any(a == "bkn_first" for a in (h.body.get("achNew") or [])),
        "gain=%r cleared=%r st=%r" % (h.body.get("gain"), h.body.get("cleared"), st))

    # ② 合法通关（砖数消满 + 用时过物理下限）→ 定额 5 分 + 胜场 + 首胜成就
    h = _new("easy")
    tok = h.body["token"]
    h = _end(tok, bricksN=35, bricksH=0, maxCombo=5, livesLeft=5, secs=4.1, cleared=True)
    st = DATA["passes"].get(PID, {}).get("st", {})
    rec("合法通关 → 定额 5 分 / 胜场 +1 / 首胜成就 / 分数=砖分+连击+通关+剩命",
        h.body["gain"] == BK.WIN_PTS["easy"] and h.body["cleared"] is True
        and st.get("bkn_w") == 1 and st.get("bkn_best_easy") == 1075
        and "破壁首胜" in (h.body.get("achNew") or []),
        "gain=%r st=%r ach=%r" % (h.body.get("gain"), st, h.body.get("achNew")))

    # ③ dirty（用时低于物理下限）→ 分数判 0、不占榜、不发分
    h = _new("normal")
    tok = h.body["token"]
    h = _end(tok, bricksN=10, bricksH=0, maxCombo=2, livesLeft=3, secs=1.0, cleared=True)
    st = DATA["passes"].get(PID, {}).get("st", {})
    rec("dirty 局（秒数物理不可能）→ 分数 0 / 不发分 / 不记最高分",
        h.body["dirty"] is True and h.body["score"] == 0 and h.body["gain"] == 0
        and st.get("bkn_best_normal") is None,
        "body=%r" % (h.body,))

    # ④ 失败辛苦费：≥100 分给 1 分
    h = _new("easy")
    tok = h.body["token"]
    h = _end(tok, bricksN=10, bricksH=0, maxCombo=0, livesLeft=5, secs=2.6, cleared=False)
    rec("未通关但分数 ≥100 → 辛苦费 1 分",
        h.body["gain"] == 1 and h.body["score"] == 100 and h.body["cleared"] is False,
        "body=%r" % (h.body,))

    # ⑤ 一局一销：重复结算 400
    h = _new("easy")
    tok = h.body["token"]
    _end(tok, bricksN=0, bricksH=0, maxCombo=0, livesLeft=5, secs=2.0, cleared=False)
    h2 = _end(tok, bricksN=1, bricksH=0, maxCombo=0, livesLeft=5, secs=3.0, cleared=False)
    rec("token 一局一销：重复结算 400", h2.code == 400, "code=%r" % (h2.code,))

    # ⑥ 疯狂满分可达 2000 成就（阈值 2500 不可达的修复验证）
    h = _new("hard")
    tok = h.body["token"]
    max_secs = BK.MIN_SECS_BASE + 77 * BK.MIN_SECS_PER_BRICK
    h = _end(tok, bricksN=55, bricksH=22, maxCombo=20, livesLeft=3,
             secs=max_secs, cleared=True)
    st = DATA["passes"].get(PID, {}).get("st", {})
    rec("疯狂满分 2390：分数/定额/段位/高分选手成就（2000 阈值可达、2500 不可能）",
        h.body["score"] == 2390 and h.body["gain"] == BK.WIN_PTS["hard"]
        and h.body["tier"] == "弹球之神"
        and "高分选手" in (h.body.get("achNew") or [])
        and st.get("bkn_best_hard") == 2390,
        "body=%r ach=%r" % (h.body, h.body.get("achNew")))

    # ⑦ 未注册通行证：结算 403（R1 口径）
    h = _new("easy", pid=PID2)
    tok = h.body["token"]
    hh = H()
    BK.end(hh, {"pass": PID2, "sig": sign(PID2), "token": tok,
                "bricksN": 1, "bricksH": 0, "maxCombo": 0, "livesLeft": 5,
                "secs": 3.0, "cleared": False})
    rec("未注册通行证结算 → 403 needRegister", hh.code == 403, "code=%r" % (hh.code,))

    passed = sum(1 for x in RESULTS if x)
    print("%d/%d PASS" % (passed, len(RESULTS)))
    return 0 if passed == len(RESULTS) else 1


if __name__ == "__main__":
    sys.exit(main())
