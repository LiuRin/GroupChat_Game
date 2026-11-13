# -*- coding: utf-8 -*-
"""gomokuai_tests.py -- 五子棋人机模式场景回归（秒级、不碰 state.json）

2026-11-13 简化版四档口径：
  D1/D2 内置启发式；D3=玩家执黑/AI 白/3s/1T；D4=**AI 固定执黑**/玩家执白/3s/2T。
  原 D5（12s/深算 30s）已撤，旧数据 diff=5 由 _cfg 映射到 D4。

覆盖：
  D1/D2 启发式关键行为（必拿五连 / 必堵四连）；
  档位表结构（四档、D4 固定执子/2T、倍率）；
  押注流：托管扣款 → 赢退押金+倍数 / 输沉没 / 次数闸 / 门槛校验 / D4 暂关；
  奖励结算：gkai 次数墙+曲线、匿名不发、超限降速、执白 ×2；
  固定执子：D4 强制玩家执白（客户端选择被归一）；
  成就：D1~D4 首胜各一枚 + 金铭牌「执白传说」（新 D4 白胜，含旧键兜底）；
  战报口径：赢 D4 或押注局赢上战报；
  AI 补踢线程 / 引擎兜底 / 押注局引擎故障作废退款 / 过期回收；
  引擎冒烟：rapfi 在位时一手合法落子（二进制缺失自动跳过）。

用法：python tests/gomokuai_tests.py   全绿退出码 0。
"""
import contextlib
import os
import sys
import time
import traceback

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))  # 项目根（本文件在 tests/）
sys.path.insert(0, ROOT)

# 本套件曾在服务器上直接写进生产 plays.db（胜利行 moves=5 / 投降 moves=0 等特征行被
# 误读成"内测数据"）。根因 = log_play 在 import 时读 GQ_PLAYLOG，本套件没隔离——
# 必须赶在 gq.* 任何 import 之前把日志指到临时库。
import tempfile
os.environ["GQ_PLAYLOG"] = os.path.join(tempfile.mkdtemp(prefix="gqai_test_"), "plays.db")

import gq.auth as A
import gq.games.gomokuai as GA
from gq.games.gomoku_ai import ai_move, DIFFS

_REAL_KICK = GA._ai_kick     # 后面有测试把 _ai_kick 换成 no-op，这里留真身以便还原

RESULTS = []


def rec(name, ok, detail=""):
    RESULTS.append((name, bool(ok), detail))
    print(("PASS " if ok else "FAIL ") + name + ("  :: " + detail if detail else ""))


class H:
    def __init__(self, path="/api/x/start"):
        self.path = path
        self.resp = None

    def _json(self, obj, status=200):
        self.resp = (status, obj)


def status(h, default=0):
    return (h.resp or (default, {}))[0]


def body(h):
    return (h.resp or (0, {}))[1]


def patch(mod, store):
    mod.load_state = lambda: store
    mod.save_state = lambda data: None
    mod.LOCK = contextlib.nullcontext()


def fresh_store(pts=0):
    """带一个已注册通行证 ph（积分 pts）的内存 store。"""
    s = {}
    s["users"] = {"u1": {"pass": "ph", "name": "A"}}
    s["passes"] = {"ph": {"name": "A", "pts": pts}}
    return s


def five_in_row(store, token, color="black", row=0):
    """把玩家五连走满（AI 补踢已 no-op，每手后手动把回合拨回玩家）。"""
    for c in range(5):
        store["gomokuai"]["sessions"][token]["turn"] = color
        h = H()
        GA.gomokuai_move(h, {"token": token, "r": row, "c": c})
        assert status(h) == 200, body(h)


def test_bot():
    b = [[0] * 15 for _ in range(15)]
    rec("D1 空盘落天元", ai_move(b, 1, 1) == (7, 7))
    b2 = [[0] * 15 for _ in range(15)]
    for c in range(3, 7):
        b2[7][c] = 1
    mv = ai_move(b2, 1, 1)
    rec("D1 自己四连必拿五连", mv[0] == 7 and mv[1] in (2, 7), repr(mv))
    b3 = [[0] * 15 for _ in range(15)]
    for c in range(3, 7):
        b3[7][c] = 2
    mv = ai_move(b3, 1, 2)
    rec("D2 对方四连必堵", mv[0] == 7 and mv[1] in (2, 7), repr(mv))
    # 档位表口径：四档，D3/D4 走引擎
    rec("难度表四档引擎分配", [DIFFS[i]["kind"] for i in (1, 2, 3, 4)]
        == ["py", "py", "rapfi", "rapfi"])
    rec("D3=3s/1T、D4=3s/2T", DIFFS[3]["ms"] == 3000 and DIFFS[3]["th"] == 1
        and DIFFS[4]["ms"] == 3000 and DIFFS[4]["th"] == 2)
    rec("D4 固定执白 + 押注暂关", DIFFS[4].get("fixedColor") == "white"
        and DIFFS[4].get("betClosed") is True)
    rec("倍率：D3 ×5 / D4 白 ×50", DIFFS[3]["mult"] == 5
        and DIFFS[4]["mult"] == 25 and DIFFS[4]["whiteMult"] == 50)


def test_win_reward():
    store = fresh_store()
    patch(GA, store)
    GA._ai_kick = lambda data, token: None        # no-op：玩家连走不被 AI 打断
    h = H()
    GA.gomokuai_new(h, {"name": "A", "diff": 1, "bet": 0, "pass": "ph", "sig": A.sign("ph")})
    rec("开局 200", status(h) == 200 and body(h).get("token"))
    tok = body(h)["token"]
    five_in_row(store, tok)
    s = store["gomokuai"]["sessions"][tok]
    r = s["result"]
    rec("D1 赢：难度奖励到账 2 分（曲线未衰减全额）", r["gain"] == 2 and s["winner"] == "black",
        repr(r))
    rec("赢局档案 gkai_w+1 且 pts=2", store["passes"]["ph"].get("st", {}).get("gkai_w") == 1
        and store["passes"]["ph"]["pts"] == 2)


def test_bet_win():
    store = fresh_store(pts=500)
    patch(GA, store)
    GA._ai_kick = lambda data, token: None
    h = H()
    GA.gomokuai_new(h, {"name": "A", "diff": 3, "bet": 50, "pass": "ph", "sig": A.sign("ph")})
    tok = body(h)["token"]
    rec("押注托管：开局即扣 50", store["passes"]["ph"]["pts"] == 450)
    rec("押注局计数 +1", store["passes"]["ph"].get("gkaiBetN") == 1)
    five_in_row(store, tok)
    r = store["gomokuai"]["sessions"][tok]["result"]
    p = store["passes"]["ph"]
    # D3 赢 = 退押金 50 + 净赚 50×5 + 难度奖励 30（新号曲线全额）→ 450+300+30=780
    rec("D3 押注赢：押金+倍数+奖励分", p["pts"] == 780 and r["betChg"] == 250 and r["gain"] == 30,
        "pts=%s r=%r" % (p["pts"], r))


def test_bet_lose():
    store = fresh_store(pts=100)
    patch(GA, store)
    GA._ai_kick = lambda data, token: None
    h = H()
    GA.gomokuai_new(h, {"name": "A", "diff": 3, "bet": 20, "pass": "ph", "sig": A.sign("ph")})
    tok = body(h)["token"]
    h2 = H()
    GA.gomokuai_resign(h2, {"token": tok})
    r = store["gomokuai"]["sessions"][tok]["result"]
    p = store["passes"]["ph"]
    # 投降=押金沉没（只剩难度辛苦分 1）→ 100-20+1=81
    rec("D3 押注投降：押金沉没+辛苦分 1", p["pts"] == 81 and r["betChg"] == -20 and r["gain"] == 1,
        "pts=%s r=%r" % (p["pts"], r))
    rec("负局档案 gkai_l+1", p.get("st", {}).get("gkai_l") == 1)


def test_bet_guards():
    store = fresh_store(pts=200)
    patch(GA, store)
    GA._ai_kick = lambda data, token: None
    sig = A.sign("ph")
    cases = [
        ({"name": "A", "diff": 2, "bet": 50, "pass": "ph", "sig": sig}, "难度 2 不可押"),
        ({"name": "A", "diff": 3, "bet": 33, "pass": "ph", "sig": sig}, "非 5 倍数拒"),
        ({"name": "A", "diff": 3, "bet": 150, "pass": "ph", "sig": sig}, "超上限拒"),
        ({"name": "A", "diff": 3, "bet": 50}, "匿名押注拒"),
    ]
    for payload, label in cases:
        h = H()
        GA.gomokuai_new(h, payload)
        rec("押注门槛：%s" % label, status(h) == 400, repr(body(h)))
    # 次数闸：连开 3 局押注后第 4 局拒
    ok_n = 0
    for i in range(3):
        h = H()
        GA.gomokuai_new(h, {"name": "A", "diff": 3, "bet": 10, "pass": "ph", "sig": sig})
        ok_n += status(h) == 200
    h = H()
    GA.gomokuai_new(h, {"name": "A", "diff": 3, "bet": 10, "pass": "ph", "sig": sig})
    rec("押注次数闸：3 局后第 4 局 400", ok_n == 3 and status(h) == 400,
        "ok=%s st=%s" % (ok_n, status(h)))
    # 余额不足
    store["passes"]["ph"]["pts"] = 5
    h = H()
    GA.gomokuai_new(h, {"name": "A", "diff": 4, "bet": 10, "pass": "ph", "sig": sig})
    rec("押注门槛：余额不足拒", status(h) == 400, repr(body(h)))


def test_fixed_color():
    """D4 固定执子：玩家必须执白（AI 黑先手）；D3 仍可选。"""
    store = fresh_store()
    patch(GA, store)
    GA._ai_kick = lambda data, token: None
    sig = A.sign("ph")
    h = H()
    GA.gomokuai_new(h, {"name": "A", "diff": 4, "bet": 0, "color": "black", "pass": "ph", "sig": sig})
    tok = body(h)["token"]
    s = store["gomokuai"]["sessions"][tok]
    rec("D4 客户端选黑被归一为白", status(h) == 200 and s["color"] == "white"
        and s["turn"] == "black", "color=%s turn=%s" % (s.get("color"), s.get("turn")))
    rec("D4 视图带 fixedColor", body(h)["state"].get("fixedColor") == "white")
    h = H()
    GA.gomokuai_new(h, {"name": "A", "diff": 3, "bet": 0, "color": "black", "pass": "ph", "sig": sig})
    rec("D3 执黑照常", body(h)["state"].get("color") == "black")
    h = H()
    GA.gomokuai_new(h, {"name": "A", "diff": 3, "bet": 0, "color": "white", "pass": "ph", "sig": sig})
    rec("D3 执白照常", body(h)["state"].get("color") == "white")


def test_daily_wall_and_anon():
    store = fresh_store()
    store["passes"]["ph"]["gkai"] = 15       # 次数墙已满：应得值 ×0.3
    patch(GA, store)
    GA._ai_kick = lambda data, token: None
    h = H()
    GA.gomokuai_new(h, {"name": "A", "diff": 3, "bet": 0, "pass": "ph", "sig": A.sign("ph")})
    five_in_row(store, body(h)["token"])
    r = store["gomokuai"]["sessions"][body(h)["token"]]["result"]
    # 名义 30 超限 → int(30*0.3)=9，hardship 标记
    rec("次数墙满后 D3 赢降速到 9 分", r["gain"] == 9 and r["hardship"] is True, repr(r))
    # 匿名：结算不发分但局面照常终结
    h = H()
    GA.gomokuai_new(h, {"name": "anon", "diff": 1, "bet": 0})
    tok = body(h)["token"]
    h2 = H()
    GA.gomokuai_resign(h2, {"token": tok})
    rec("匿名局可玩可认输但不发分", status(h2) == 200
        and store["gomokuai"]["sessions"][tok]["result"]["gain"] == 0)


def test_ai_kick_and_recovery():
    GA._ai_kick = _REAL_KICK      # 还原真身：前面测试把它换成了 no-op
    store = fresh_store()
    patch(GA, store)
    h = H()
    GA.gomokuai_new(h, {"name": "A", "diff": 1, "color": "white", "bet": 0,
                        "pass": "ph", "sig": A.sign("ph")})
    tok = body(h)["token"]
    # 玩家执白 → AI 执黑先走：worker 线程 0.6~1.5s 内落天元
    deadline = time.time() + 6
    opened = False
    while time.time() < deadline:
        s = store["gomokuai"]["sessions"][tok]
        if s["board"][7][7] == 1 and s["turn"] == "white":
            opened = True
            break
        time.sleep(0.2)
    rec("玩家执白：AI 执黑自动开局", opened)
    # 惰性补踢：把会话伪造成「轮到 AI 但没人算」（模拟重启丢线程），state GET 应补算
    s = store["gomokuai"]["sessions"][tok]
    s["turn"] = "black"
    s["status"] = "playing"
    GA._JOBS.clear()
    h2 = H("/api/gomokuai/state?token=" + tok)
    GA.gomokuai_state(h2)
    deadline = time.time() + 6
    moved = False
    while time.time() < deadline:
        s = store["gomokuai"]["sessions"][tok]
        if s["seq"] >= 2:
            moved = True
            break
        time.sleep(0.2)
    rec("重启丢线程后 state 轮询补踢 AI 接着下", moved)


def test_expiry():
    store = fresh_store(pts=50)
    patch(GA, store)
    GA._ai_kick = lambda data, token: None
    h = H()
    GA.gomokuai_new(h, {"name": "A", "diff": 3, "bet": 10, "pass": "ph", "sig": A.sign("ph")})
    tok = body(h)["token"]
    store["gomokuai"]["sessions"][tok]["activity"] -= GA.GKA_TTL + 1
    h2 = H("/api/gomokuai/state")
    GA.gomokuai_state(h2)
    rec("过期会话回收（押注已托管，过期=认输）", status(h2) == 404
        and tok not in store["gomokuai"]["sessions"])


def test_engine_smoke():
    from gq.games.gomoku_ai import _engine_bin
    exe = os.path.join(os.path.join(ROOT, "vendor", "rapfi"), _engine_bin())
    if not os.path.exists(exe):
        rec("引擎冒烟（rapfi 不在位，跳过）", True)
        return
    b = [[0] * 15 for _ in range(15)]
    b[7][7] = 1
    t = time.time()
    mv = ai_move(b, 2, 3)
    ok = mv is not None and b[mv[0]][mv[1]] == 0
    rec("rapfi D3 一手合法落子（%.1fs 含权重加载）" % (time.time() - t), ok, repr(mv))


def test_white_boost():
    """执白加成：D3/D4 白局赢局奖励 ×2（倍率：D3 白 = mult×2 = ×10；D4 白 = whiteMult ×50）。"""
    from gq.games.gomoku_ai import WHITE_BOOST
    rec("执白加成常量=2", WHITE_BOOST == 2)
    store = fresh_store(pts=500)
    patch(GA, store)
    GA._ai_kick = lambda data, token: None
    h = H()
    GA.gomokuai_new(h, {"name": "A", "diff": 3, "color": "white", "bet": 50,
                        "pass": "ph", "sig": A.sign("ph")})
    tok = body(h)["token"]
    rec("执白押注托管照扣 50", store["passes"]["ph"]["pts"] == 450)
    five_in_row(store, tok, color="white")
    r = store["gomokuai"]["sessions"][tok]["result"]
    p = store["passes"]["ph"]
    # 赢 = 退押金 50 + 50×5×2 = 500 净赚 + 奖励 30×2=60 → 450+550+60=1060
    rec("D3 执白押注赢：倍率 ×10、奖励 ×2", p["pts"] == 1060 and r["betChg"] == 500 and r["gain"] == 60,
        "pts=%s r=%r" % (p["pts"], r))
    # D1 执白赢：不翻（弱 AI 执白不算必输）
    h = H()
    GA.gomokuai_new(h, {"name": "A", "diff": 1, "color": "white", "bet": 0,
                        "pass": "ph", "sig": A.sign("ph")})
    five_in_row(store, body(h)["token"], color="white")
    r1 = store["gomokuai"]["sessions"][body(h)["token"]]["result"]
    rec("D1 执白赢不加成（+2）", r1["gain"] == 2, repr(r1))


def test_achievements():
    """成就（2026-11-13 简化版）：D1~D4 首胜各有普通成就；执白掀翻必胜级 =
    金铭牌「执白传说」（新 D4 白胜；历史键 gkai_w_d5_white 也兜底）。"""
    store = fresh_store(pts=100)
    patch(GA, store)
    GA._ai_kick = lambda data, token: None
    sig = A.sign("ph")
    rec_ = lambda: store["passes"]["ph"]       # 档案访问器（别和断言函数 rec 撞名）
    # D1 首胜 → 普通成就「人机热身」
    h = H()
    GA.gomokuai_new(h, {"name": "A", "diff": 1, "bet": 0, "pass": "ph", "sig": sig})
    five_in_row(store, body(h)["token"])
    rec("D1 首胜解锁人机热身", "gkai_d1" in rec_().get("ach", []),
        repr(rec_().get("ach", [])))
    # 再胜不重复解锁
    h = H()
    GA.gomokuai_new(h, {"name": "A", "diff": 1, "bet": 0, "pass": "ph", "sig": sig})
    five_in_row(store, body(h)["token"])
    rec("重复胜不重复解锁", rec_().get("ach", []).count("gkai_d1") == 1)
    # D4（固定执白）首胜 → 「必胜级破壁人」+ 金铭牌「执白传说」+ 金色播报置顶
    h = H()
    GA.gomokuai_new(h, {"name": "A", "diff": 4, "bet": 0, "pass": "ph", "sig": sig})
    five_in_row(store, body(h)["token"], color="white")
    ach = rec_().get("ach", [])
    rec("D4 首胜解锁破壁人", "gkai_d4" in ach, repr(ach))
    rec("执白掀翻解锁金铭牌执白传说", "gkai_d5_white" in ach, repr(ach))
    pinned = [r for r in store.get("reports", []) if r.get("pin_until")]
    rec("金铭牌走金色播报置顶(解锁铭牌「执白传说」)",
        any("执白传说" in (r.get("txt") or "") for r in pinned))
    # 埋点核对：分难度胜场 + 执白胜场
    st = rec_().get("st", {})
    rec("分难度埋点齐(1/4/4白)", st.get("gkai_w_d1") == 2 and st.get("gkai_w_d4") == 1
        and st.get("gkai_w_d4_white") == 1, repr({k: v for k, v in st.items() if "gkai" in k}))
    # 历史键兜底：老玩家 st 里有 gkai_w_d5_white 也应保住金铭牌
    rec2 = store["passes"]["ph"]
    rec2["ach"] = [k for k in rec2.get("ach", []) if k != "gkai_d5_white"]
    rec2["st"]["gkai_w_d5_white"] = 1
    from gq.points import check_ach
    check_ach(store, "ph", rec2)
    rec("历史键 gkai_w_d5_white 兜底金铭牌", "gkai_d5_white" in rec2.get("ach", []))


def test_win_reports_scope():
    """战报口径：赢 D4 或押注局赢上战报；D3 及以下白打工赢不上（防刷屏）。"""
    store = fresh_store(pts=500)
    patch(GA, store)
    GA._ai_kick = lambda data, token: None
    sig = A.sign("ph")

    def win_reps():
        return [r for r in store.get("reports") or [] if "击败" in (r.get("txt") or "")]

    h = H()
    GA.gomokuai_new(h, {"name": "A", "diff": 1, "bet": 0, "pass": "ph", "sig": sig})
    five_in_row(store, body(h)["token"])
    rec("D1 赢不上战报", len(win_reps()) == 0)
    h = H()
    GA.gomokuai_new(h, {"name": "A", "diff": 3, "bet": 0, "pass": "ph", "sig": sig})
    five_in_row(store, body(h)["token"])
    rec("D3 白打工赢不上战报", len(win_reps()) == 0)
    h = H()
    GA.gomokuai_new(h, {"name": "A", "diff": 3, "bet": 10, "pass": "ph", "sig": sig})
    five_in_row(store, body(h)["token"])
    txts = [r.get("txt") or "" for r in win_reps()]
    rec("D3 押注赢上战报(带金额)", len(win_reps()) == 1 and "押 10" in txts[-1]
        and "净赚 +50" in txts[-1], txts[-1])
    h = H()
    GA.gomokuai_new(h, {"name": "A", "diff": 4, "bet": 0, "pass": "ph", "sig": sig})
    five_in_row(store, body(h)["token"], color="white")
    txts = [r.get("txt") or "" for r in win_reps()]
    rec("D4 白打工赢上战报(执白+必胜级)", len(win_reps()) == 2 and "（执白）" in txts[-1]
        and "必胜级AI" in txts[-1], txts[-1])
    # 输局不上战报
    h = H()
    GA.gomokuai_new(h, {"name": "A", "diff": 4, "bet": 0, "pass": "ph", "sig": sig})
    GA.gomokuai_resign(H(), {"token": body(h)["token"]})
    rec("输局不上战报", len(win_reps()) == 2)


def test_d4_bet_closed():
    """D4 押注暂关（2026-11-13 拍板）：白局实测样本不足，按实测胜率重新定价后再开。
    白打工照常；D3 押注不受影响；重开 = 去掉 DIFFS[4].betClosed。"""
    store = fresh_store(pts=500)
    patch(GA, store)
    GA._ai_kick = lambda data, token: None
    sig = A.sign("ph")
    h = H()
    GA.gomokuai_new(h, {"name": "A", "diff": 4, "bet": 20, "pass": "ph", "sig": sig})
    rec("D4 押注暂关 → 400 校准文案", status(h) == 400
        and "校准" in (body(h).get("error") or ""), repr(body(h)))
    # 白打工照常
    h = H()
    GA.gomokuai_new(h, {"name": "A", "diff": 4, "bet": 0, "pass": "ph", "sig": sig})
    rec("D4 白打工不受暂关影响", status(h) == 200 and body(h).get("token"))
    # D3 押注不受影响
    h = H()
    GA.gomokuai_new(h, {"name": "A", "diff": 3, "bet": 10, "pass": "ph", "sig": sig})
    rec("D3 押注不受暂关影响", status(h) == 200)


def test_engine_void():
    """押注局引擎故障 → 作废退款（2026-11-13 拍板）：不给随机 AI 送头奖。

    引擎两连败（重拉重算也不出招）才算真挂：押注局 _void_game（退押金+退次数+
    补偿 10、不结算胜负/成就/战报、log 记 void）；白打工局随机垫手续玩（fb 记号）。"""
    store = fresh_store(pts=500)
    patch(GA, store)
    GA._ai_kick = _REAL_KICK
    real_ai = GA.ai_move
    GA.ai_move = lambda *a, **k: None          # 引擎彻底罢工
    from gq.games.gomoku_ai import DIFFS as AI_DIFFS
    AI_DIFFS[4]["betClosed"] = False           # 作废退款测试需要 D4 押注可开
    rec_ = lambda: store["passes"]["ph"]       # 档案访问器（别和断言函数 rec 撞名）
    try:
        sig = A.sign("ph")
        h = H()
        GA.gomokuai_new(h, {"name": "A", "diff": 4, "bet": 20,
                            "pass": "ph", "sig": sig})
        tok = body(h)["token"]
        rec("押注局创建：押金托管", status(h) == 200 and store["passes"]["ph"]["pts"] == 480
            and store["passes"]["ph"].get("gkaiBetN") == 1,
            "st=%s pts=%s" % (status(h), store["passes"]["ph"]["pts"]))
        deadline = time.time() + 8
        while time.time() < deadline:
            s = store["gomokuai"]["sessions"][tok]
            if s.get("status") == "over":
                break
            time.sleep(0.2)
        s = store["gomokuai"]["sessions"][tok]
        rec("押注局作废（不落随机子）", s["status"] == "over" and s["moves"] == 0
            and (s.get("result") or {}).get("outcome") == "void"
            and (s.get("result") or {}).get("comp") == 10,
            repr(s.get("result")))
        rec("作废退款：押金+次数都还+补偿 10", store["passes"]["ph"]["pts"] == 510
            and store["passes"]["ph"].get("gkaiBetN") == 0,
            "pts=%s n=%s" % (store["passes"]["ph"]["pts"], store["passes"]["ph"].get("gkaiBetN")))
        rec("作废局不解锁成就不上战报", "gkai_d4" not in rec_().get("ach", [])
            and not any("击败" in (r.get("txt") or "") for r in store.get("reports") or []))
        # 白打工局：随机垫手续玩（fbCount 记号）——D4 固定执白、AI 黑先走
        h = H()
        GA.gomokuai_new(h, {"name": "A", "diff": 4, "bet": 0, "pass": "ph", "sig": sig})
        tok = body(h)["token"]
        deadline = time.time() + 8
        while time.time() < deadline:
            s = store["gomokuai"]["sessions"][tok]
            if s.get("moves", 0) >= 1 and not s.get("aiThinking"):
                break
            time.sleep(0.2)
        s = store["gomokuai"]["sessions"][tok]
        rec("白打工引擎故障：随机垫手续玩且 fb 记号", s.get("moves", 0) >= 1
            and s.get("fbCount", 0) >= 1 and s["status"] == "playing",
            "moves=%s fb=%s" % (s.get("moves"), s.get("fbCount")))
    finally:
        GA.ai_move = real_ai
        AI_DIFFS[4]["betClosed"] = True        # 还原暂关


def test_legacy_diff5():
    """旧数据兼容：diff=5（已撤档）会话/请求不炸——_cfg 映射到 D4。"""
    rec("_cfg(5) 映射到最高档", GA._cfg(5)["name"] == "必胜级" and GA._cfg(5).get("fixedColor") == "white")
    store = fresh_store()
    patch(GA, store)
    GA._ai_kick = lambda data, token: None
    # 伪造一条旧 D5 会话，public_session 不 KeyError
    s = {"token": "legacy", "pid": None, "name": "old", "diff": 5, "color": "black",
         "bet": 0, "board": [[0] * 15 for _ in range(15)], "turn": "black",
         "status": "playing", "winner": None, "winline": None, "last": None, "moves": 0,
         "seq": 0, "aiThinking": False, "created": 0, "activity": time.time(), "result": None}
    store["gomokuai"] = {"sessions": {"legacy": s}}
    v = GA.public_session(s)
    rec("旧 D5 会话视图不炸", v.get("diffName") == "必胜级")
    # 新开 D5 请求（旧前端残留）应被归一为 D1
    h = H()
    GA.gomokuai_new(h, {"name": "A", "diff": 5, "bet": 0, "pass": "ph", "sig": A.sign("ph")})
    rec("新开 diff=5 请求归一到 D1", status(h) == 200 and body(h)["state"]["diff"] == 1)


def test_name_not_clobbered():
    """2026-11-13 实况 bug 回归：客户端发兜底名「无名氏」不许覆盖注册真名；
    已被污染的档案与历史战报在下一次开局时自愈（手机端 S.PASS.name 未就绪触发）。"""
    store = fresh_store()
    store["users"]["u1"]["name"] = "琉小凜"      # 绑定账号真名
    patch(GA, store)
    GA._ai_kick = lambda data, token: None
    sig = A.sign("ph")
    store["passes"]["ph"]["name"] = "琉小凜"
    h = H()
    GA.gomokuai_new(h, {"name": "无名氏", "diff": 4, "bet": 0, "pass": "ph", "sig": sig})
    rec("兜底名不覆盖真名", store["passes"]["ph"]["name"] == "琉小凜")
    five_in_row(store, body(h)["token"], color="white")
    txts = [r.get("txt") or "" for r in store.get("reports") or [] if "击败" in (r.get("txt") or "")]
    rec("战报用注册真名", bool(txts) and "琉小凜" in txts[-1], repr(txts[-1:]))
    # 已污染：档案名「无名氏」+ 旧战报 → 下一次开局自愈（含置顶播报改写）
    store2 = fresh_store()
    store2["users"]["u1"]["name"] = "琉小凜"
    store2["passes"]["ph"]["name"] = "无名氏"
    store2["reports"] = [{"t": "11-13 20:00", "txt": "无名氏 解锁铭牌「执白传说」",
                          "pid": "ph", "pin_until": time.time() + 86400}]
    patch(GA, store2)
    h = H()
    GA.gomokuai_new(h, {"name": "无名氏", "diff": 1, "bet": 0, "pass": "ph", "sig": sig})
    rec("污染档案自愈为真名", store2["passes"]["ph"]["name"] == "琉小凜")
    rec("历史战报前缀一并改写", store2["reports"][0]["txt"].startswith("琉小凜"))


def main():
    for fn in (test_bot, test_win_reward, test_bet_win, test_bet_lose,
               test_bet_guards, test_fixed_color, test_daily_wall_and_anon,
               test_white_boost, test_d4_bet_closed, test_win_reports_scope,
               test_achievements, test_engine_void, test_legacy_diff5,
               test_name_not_clobbered, test_ai_kick_and_recovery,
               test_expiry, test_engine_smoke):
        try:
            fn()
        except Exception:
            rec(fn.__name__ + " 异常", False, traceback.format_exc()[-400:])
    fails = [r for r in RESULTS if not r[1]]
    print("\n{} checks, {} FAIL".format(len(RESULTS), len(fails)))
    sys.exit(1 if fails else 0)


if __name__ == "__main__":
    main()
