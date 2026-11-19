#!/usr/bin/env python
"""游戏股批测试（2026-11-14 游戏股批）。

覆盖：信号去重口径（市场完整性红线）/ 价格确定性与热度驱动 / 随机股无信号 /
买卖与盈利过曲线的积分账目 / 做空-平空-强平账目 / 旧模拟盘迁移留档 / 摘牌清算 /
IPO 播报 / 匿名 403 / 真 HTTP 冒烟。

隔离红线：**GQ_PLAYLOG**——本文件全程用临时目录日志库（2026-11-13 生产库被测试行
污染的前科，信号库不隔离 = 市场操纵事件）。不读写真实 state.json / plays.db。

用法：python tests/stocks_tests.py   全绿退出码 0，任何 FAIL 退出码 1。
"""
import copy
import json
import os
import sys
import tempfile
import time
import traceback
from contextlib import contextmanager

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import scenario_tests as ST
from gq import playlog
import gq.games.stocks as SK
from gq.auth import sign

# ---------- 隔离：临时日志库 + 重置惰性连接（必须在任何 log_play/信号查询之前） ----------
_TMP = tempfile.mkdtemp(prefix="gq_sk_test_")
playlog.DB = os.path.join(_TMP, "plays.db")
playlog._conn = None

FACE = SK.E("face")
FEE_MIN = SK.E("feeMin")


def _today():
    return time.strftime("%Y-%m-%d")


class Clock:
    """只替换 stocks 模块的 time：控制小时桶，日期/时区保持真实（_hour_str 要用）。"""

    def __init__(self, t):
        self.t = t

    def time(self):
        return self.t

    def strftime(self, fmt, *args):
        return time.strftime(fmt, *args)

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


def _mk_data():
    """造一个注册通行证 p1（pts 10 万）+ 匿名环境的最小 state。"""
    return {"passes": {"p1": {"pts": 100000.0, "day": _today(), "st": {}, "ach": [],
                              "owned": [], "name": "P1", "cosmetics": {}}},
            "users": {"u1": {"pass": "p1", "name": "P1"}}}


@contextmanager
def _clock(t0):
    """整段测试固定在 t0 的小时桶里（交易/推进/强平共用同一时钟实例）。"""
    clock = Clock(t0)
    old = SK.time
    SK.time = clock
    try:
        yield clock
    finally:
        SK.time = old


def _log_at(game, pid, hour_k, result="win", minute=30):
    """往隔离日志库插一行指定小时的记录（测试信号查询，不是测试 log_play 本身）。"""
    ts = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(hour_k * 3600 + minute * 60))
    with playlog._lock:
        c = playlog._get()
        c.execute("INSERT INTO plays (ts, game, pid, name, result, score, extra)"
                  " VALUES (?,?,?,?,?,?,?)", (ts, game, pid, "T", result, None, None))
        c.commit()


def _trade(pid, sid, n, side, sig=None):
    h = ST.H("/api/stocks/trade")
    SK.stocks_trade(h, {"pass": pid, "sig": sig or sign(pid), "stock": sid, "n": n, "side": side})
    return h


# ============ 1. 信号口径（市场完整性红线） ============
def test_signal_dedup():
    _log_at("spy", "pa", 100, minute=10)
    _log_at("spy", "pa", 100, minute=20)          # 同一人同小时第二局 → 去重
    _log_at("spy", "pb", 100, minute=15)
    _log_at("spy", "", 100, minute=25)            # AI 补位空 pid → 不入信号
    _log_at("spy", "pc", 100, minute=30, result="void")   # 故障作废局 → 不入信号
    n = playlog.plays_hourly_pids(["spy"], SK._hour_str(100), SK._hour_str(101))
    ST.rec("信号=去重真实玩家数：同人去重/空pid剔除/void剔除",
           n == 2, "n=%r" % n)
    _log_at("mj_hand", "pd", 100, minute=40)
    _log_at("mj", "pa", 100, minute=50)           # pa 在 mj 与 mj_hand 各一行 → 跨 id 仍算 1 人
    n2 = playlog.plays_hourly_pids(["mj", "mj_hand"], SK._hour_str(100), SK._hour_str(101))
    ST.rec("信号源合并：mj+mj_hand 跨 id 去重计数", n2 == 2, "n=%r" % n2)
    n3 = playlog.plays_hourly_pids([], SK._hour_str(100), SK._hour_str(101))
    ST.rec("空 signal_ids 返回 0 不炸", n3 == 0, "n=%r" % n3)


# ============ 2. 初始化/确定性/热度驱动 ============
def _run_market(t0, hours, rows_for=None):
    persisted, saves = _use_memory_store(_mk_data())
    with _clock(t0) as clock:
        h = ST.H("/api/stocks/state")
        SK.stocks_state(h)
        clock.t += hours * 3600 + 1
        if rows_for:
            # 行插在「最后一个已走完的小时」（2026-11-19 起收盘只认完整小时）：
            # clock 落在 t0b+hours，已收盘的最后一个小时是 t0b+hours-1
            for game, pids in rows_for.items():
                k = t0 // 3600 + hours - 1
                for i, p in enumerate(pids):
                    _log_at(game, p, k, minute=10 + i)
        h2 = ST.H("/api/stocks/state")
        SK.stocks_state(h2)
        return persisted, saves, ST.body(h2)["state"]


def test_init_and_determinism():
    p1, s1, st1 = _run_market(100000.0, 3)
    p2, s2, st2 = _run_market(100000.0, 3)
    v1 = {m["id"]: m for m in st1["market"]}
    v2 = {m["id"]: m for m in st2["market"]}
    ST.rec("初始化：池子全量、面值开盘、首轮推进后历史有内容",
           len(st1["market"]) == len(SK._live()) and v1["spy"]["hist"][0] == FACE
           and len(v1["spy"]["hist"]) == 4,   # 3 小时推进 = 初始点 + 3 步（收盘落在已走完的小时）
           "n=%d/%d hist=%r" % (len(st1["market"]), len(SK._live()), v1["spy"]["hist"][:2]))
    same = all(v1[k]["price"] == v2[k]["price"] for k in v1)
    ST.rec("价格确定性：同 checkpoint 重放同序列（进程重启不改价）", same,
           "spy %.3f/%.3f" % (v1["spy"]["price"], v2["spy"]["price"]))
    ST.rec("gate 语义：registry 出现同 id 即自动上市（肉鸽赌坊随 rogue 合入开盘）",
           "rogue" in v1 and "肉鸽赌坊" in [m["name"] for m in st1["market"]],
           "ids=%r" % sorted(v1)[-3:])


def test_heat_driven_and_random():
    rows = {"spy": ["s1", "s2", "s3", "s4", "s5", "s6", "s7", "s8"],
            "lhzg": ["z1", "z2", "z3"]}          # lhzg 是 random 股：日志再多也不该动价
    pA, _s, stA = _run_market(100000.0, 4, rows_for=None)
    pB, _s2, stB = _run_market(100000.0, 4, rows_for=rows)
    a = {m["id"]: m for m in stA["market"]}
    b = {m["id"]: m for m in stB["market"]}
    ST.rec("热度驱动：多人异动抬高 spy 长期人气 hema（同种子对比无信号 run）",
           pB["stocks"]["market"]["spy"]["hema"] > pA["stocks"]["market"]["spy"]["hema"],
           "hema %.4f→%.4f" % (pA["stocks"]["market"]["spy"]["hema"],
                               pB["stocks"]["market"]["spy"]["hema"]))
    ST.rec("财报下发：活跃人数与基线进入行情视图",
           b["spy"]["actClosed"] == 8 and b["spy"]["base"] > 1.0,
           "actClosed=%r base=%r" % (b["spy"]["actClosed"], b["spy"]["base"]))
    ST.rec("随机股无信号：注入 lhzg 同名日志不改变其价格路径",
           a["lhzg"]["price"] == b["lhzg"]["price"],
           "lhzg %.3f/%.3f" % (a["lhzg"]["price"], b["lhzg"]["price"]))


# ============ 2b. 近1小时活跃：小时内实时可见，收盘只认完整小时（2026-11-19 线上修） ============
def test_live_act_and_closed_hour():
    """线上 bug：财报「近1小时活跃」恒为 0。

    根因：市场把「当前正在走的小时」当已收盘小时结算——推进发生在整点刚开始，
    库里还没有这一小时的行 → S 恒 0；而且这一小时内再有人玩也不会重算
    （bucket 已经到 now_b）。口径改为：act 实时（滚动 60 分钟）、收盘只认已走完的小时。
    """
    persisted, _saves = _use_memory_store(_mk_data())
    t0 = (100000.0 // 3600) * 3600          # 对齐到整点，便于算「滚动 60 分钟」窗口
    with _clock(t0 + 60) as clock:
        h = ST.H("/api/stocks/state")
        SK.stocks_state(h)                       # 建市：此刻无人玩
        m0 = {m["id"]: m for m in ST.body(h)["state"]["market"]}
        ST.rec("小时内无人：act=0", m0["spy"]["act"] == 0, "act=%r" % m0["spy"]["act"])
        k = int(t0 // 3600)
        for i in range(3):
            _log_at("spy", "q%d" % i, k, minute=20 + i)      # 本小时 3 人玩卧底
        clock.t = t0 + 40 * 60                   # 同一小时内再看行情
        h2 = ST.H("/api/stocks/state")
        SK.stocks_state(h2)
        m2 = {m["id"]: m for m in ST.body(h2)["state"]["market"]}
        ST.rec("小时内有人玩：act 实时可见（不用等收盘）", m2["spy"]["act"] == 3,
               "act=%r" % m2["spy"]["act"])
        ST.rec("小时没走完：不提前收盘（hist 长度不变）",
               len(m2["spy"]["hist"]) == len(m0["spy"]["hist"]),
               "hist=%d→%d" % (len(m0["spy"]["hist"]), len(m2["spy"]["hist"])))
        clock.t = t0 + 3600 + 60                 # 下一小时：上一个小时已走完 → 收盘
        h3 = ST.H("/api/stocks/state")
        SK.stocks_state(h3)
        m3 = {m["id"]: m for m in ST.body(h3)["state"]["market"]}
        ST.rec("走完的小时进收盘：hist +1，收盘口径 actClosed=3",
               len(m3["spy"]["hist"]) == len(m0["spy"]["hist"]) + 1
               and m3["spy"]["actClosed"] == 3,
               "hist=%d actClosed=%r" % (len(m3["spy"]["hist"]), m3["spy"]["actClosed"]))


# ============ 3. 买卖账目 + 盈利过曲线 ============
def _seed_market(persisted, t=100000.0):
    clock = Clock(t)
    old = SK.time
    SK.time = clock
    try:
        SK.stocks_tick(persisted)
    finally:
        SK.time = old


def test_buy_sell_accounting():
    persisted, saves = _use_memory_store(_mk_data())
    with _clock(100000.0):
        _seed_market(persisted)
        h = _trade("p1", "spy", 10, "buy")
        rec = persisted["passes"]["p1"]     # 每次 save 都会整体替换 persisted 内容，必须现取
        ST.rec("买入：pts 扣 股数×价+佣金（最低1分），佣金摊进成本",
               ST.status(h) == 200 and rec["pts"] == 100000.0 - 101
               and persisted["stocks"]["ports"]["p1"]["cost"]["spy"] == 10.1,
               "pts=%r cost=%r" % (rec["pts"], persisted["stocks"]["ports"]["p1"].get("cost")))
        persisted["stocks"]["market"]["spy"]["price"] = 12.0
        h2 = _trade("p1", "spy", 10, "sell")
        rec = persisted["passes"]["p1"]
        ST.rec("卖出盈利：本金返还不过曲线 + 盈利过曲线（新鲜档案全额到账）",
               rec["pts"] == 99899.0 + 119 and persisted["stocks"]["ports"]["p1"]["realized"] == 18.0,
               "pts=%r realized=%r" % (rec["pts"], persisted["stocks"]["ports"]["p1"]["realized"]))
        # 曲线顶档：盈利被收益递减曲线削到尾档 +1
        h3 = _trade("p1", "spy", 5, "buy")            # 价 12：61 分
        rec = persisted["passes"]["p1"]
        rec["earn_day"] = _today()
        rec["earn_nominal"] = 750                     # 当日名义已顶格
        persisted["stocks"]["market"]["spy"]["price"] = 20.0
        before = rec["pts"]
        _trade("p1", "spy", 5, "sell")                # 盈利 38 名义 → 尾档 1 分
        rec = persisted["passes"]["p1"]
        ST.rec("盈利走全站曲线：顶档后大额盈利只到账尾档 1 分（防股市印钞）",
               rec["pts"] == before + 62, "pts=%r delta=%r" % (rec["pts"], rec["pts"] - before))


def test_sell_over_have():
    persisted, saves = _use_memory_store(_mk_data())
    with _clock(100000.0):
        _seed_market(persisted)
        h = _trade("p1", "spy", 10, "sell")
        ST.rec("卖出超持股被拒", ST.status(h) == 400, "st=%r" % ST.status(h))


# ============ 4. 做空/平空/强平 ============
def test_short_cover():
    persisted, saves = _use_memory_store(_mk_data())
    with _clock(100000.0):
        _seed_market(persisted)
        h = _trade("p1", "spy", 10, "short")      # 冻结 100 + 佣金 1
        rec = persisted["passes"]["p1"]
        sh = persisted["stocks"]["ports"]["p1"]["shorts"]["spy"]
        ST.rec("开空：冻结等额保证金+佣金，均价记录",
               rec["pts"] == 99899.0 and sh == {"n": 10, "m": 100.0, "p0": 10.0},
               "pts=%r sh=%r" % (rec["pts"], sh))
        persisted["stocks"]["market"]["spy"]["price"] = 15.0
        h2 = _trade("p1", "spy", 10, "cover")
        rec = persisted["passes"]["p1"]
        ST.rec("平空亏损：payout=保证金-亏损，钳 ≥0 不欠账",
               rec["pts"] == 99899.0 + 49 and not persisted["stocks"]["ports"]["p1"]["shorts"]
               and persisted["stocks"]["ports"]["p1"]["realized"] == -51.0,
               "pts=%r realized=%r" % (rec["pts"], persisted["stocks"]["ports"]["p1"]["realized"]))
        # 贴着爆仓线手动平空：payout 也必须 ≥0
        persisted["stocks"]["market"]["spy"]["price"] = 19.9   # 2×10=20 之下但 pnl≈-99
        persisted["stocks"]["ports"]["p1"]["shorts"]["spy"] = {"n": 10, "m": 100.0, "p0": 10.0}
        before = persisted["passes"]["p1"]["pts"]
        h3 = _trade("p1", "spy", 10, "cover")
        ST.rec("贴线平空：payout 钳 0，积分不为负",
               persisted["passes"]["p1"]["pts"] == before and ST.status(h3) == 200,
               "pts=%r st=%r" % (persisted["passes"]["p1"]["pts"], ST.status(h3)))


def test_short_wipe():
    persisted, saves = _use_memory_store(_mk_data())
    with _clock(100000.0) as clock:
        _seed_market(persisted)
        rec = persisted["passes"]["p1"]
        _trade("p1", "spy", 10, "short")          # p0=10，保证金 100 已扣
        persisted["stocks"]["market"]["spy"]["price"] = 40.0
        clock.t += 3601
        SK.stocks_tick(persisted)                 # 推进一小时 → 40±8% 仍远超 2×p0
        ST.rec("强平：涨破 2×开仓价保证金归零、仓位清掉、战报播报",
               not persisted["stocks"]["ports"]["p1"]["shorts"]
               and any("强平" in r.get("txt", "") for r in persisted.get("reports", [])),
               "shorts=%r reports=%r" % (persisted["stocks"]["ports"]["p1"]["shorts"],
                                         [r.get("txt") for r in persisted.get("reports", [])[-3:]]))


# ============ 5. 迁移（旧模拟盘清零留档） ============
def test_migration():
    skroot = tempfile.mkdtemp(prefix="gq_sk_root_")
    old_root = SK.ROOT
    SK.ROOT = skroot
    try:
        legacy = {"stocks": {"market": {"lhzg": {"price": 888.0, "bucket": 3, "hist": [888.0]}},
                             "ports": {"p_old": {"cash": 99999.0, "shares": {}, "cost": {}}}}}
        persisted, saves = _use_memory_store({"passes": {}, "users": {}, "stocks": legacy["stocks"]})
        clock = Clock(100000.0)
        old = SK.time
        SK.time = clock
        try:
            h = ST.H("/api/stocks/state")
            SK.stocks_state(h)
        finally:
            SK.time = old
        backups = os.listdir(skroot + "/_backup") if os.path.isdir(skroot + "/_backup") else []
        mkt = persisted["stocks"]["market"]
        ST.rec("迁移：旧模拟盘留档 _backup/ + 清零重建（新条目带 bema）+ 战报播报",
               backups and backups[0].startswith("stocks-legacy-")
               and "bema" in mkt.get("lhzg", {})
               and any("退役" in r.get("txt", "") for r in persisted.get("reports", [])),
               "backup=%r mkt_ids=%d" % (backups, len(mkt)))
        with open(os.path.join(skroot, "_backup", backups[0]), encoding="utf-8") as f:
            dump = json.load(f)
        ST.rec("留档内容完整：旧 ports 的 cash 原样保存", dump["ports"]["p_old"]["cash"] == 99999.0,
               "ports=%r" % dump["ports"])
    finally:
        SK.ROOT = old_root


# ============ 6. 摘牌清算 / IPO 播报 ============
def test_delist_and_ipo():
    persisted, saves = _use_memory_store(_mk_data())
    with _clock(100000.0) as clock:
        _seed_market(persisted)
        _trade("p1", "spy", 10, "buy")            # 持 10 股 spy，成本 10.1
        rec = persisted["passes"]["p1"]
        persisted["stocks"]["market"]["spy"]["price"] = 12.0
        saved = SK.CFG["stocks"]
        SK.CFG["stocks"] = [s for s in saved if s["id"] != "spy"]
        try:
            clock.t += 3601
            SK.stocks_tick(persisted)
        finally:
            SK.CFG["stocks"] = saved
        ST.rec("摘牌清算：持仓按最后收盘价结清（本金+盈利过曲线）、条目移除、播报",
               "spy" not in persisted["stocks"]["market"]
               and rec["pts"] == 99899.0 + 120.0
               and any("摘牌" in r.get("txt", "") for r in persisted.get("reports", [])),
               "pts=%r mkt=%r" % (rec["pts"], list(persisted["stocks"]["market"])[:5]))
        # IPO：市场已在跑时新增配置条目 → 建条目 + 播报
        SK.CFG["stocks"] = saved + [{"id": "zztest", "name": "测试新股", "kind": "random"}]
        try:
            SK.stocks_tick(persisted)
        finally:
            SK.CFG["stocks"] = saved
        ST.rec("IPO：新增配置即建条目（面值开盘）+ 上市播报",
               "zztest" in persisted["stocks"]["market"]
               and persisted["stocks"]["market"]["zztest"]["price"] == FACE
               and any("上市" in r.get("txt", "") for r in persisted.get("reports", [])),
               "reports=%r" % [r.get("txt") for r in persisted.get("reports", [])[-3:]])


# ============ 7. 匿名 403 ============
def test_anon_403():
    persisted, saves = _use_memory_store(_mk_data())
    with _clock(100000.0):
        _seed_market(persisted)
        h = ST.H("/api/stocks/trade")
        SK.stocks_trade(h, {"stock": "spy", "n": 1, "side": "buy"})
        ST.rec("匿名交易 403 needRegister", ST.status(h) == 403
               and (ST.body(h) or {}).get("needRegister") is True, "st=%r" % ST.status(h))


# ============ 8. 排行口径：股市净盈亏（2026-11-14 用户拍板，与积分余额脱钩） ============
def test_top_net_pct():
    persisted, saves = _use_memory_store(_mk_data())
    with _clock(100000.0):
        _seed_market(persisted)
        _trade("p1", "spy", 10, "buy")            # invested 101（含佣金）
        persisted["stocks"]["market"]["spy"]["price"] = 12.0
        view = SK.stocks_view(persisted, "p1")
        row = view["top"][0]
        ST.rec("排行=股市净盈亏：浮动盈亏进榜、pct=净盈亏/累计投入",
               row["name"] == "P1" and abs(row["net"] - 19.0) < 0.01
               and abs(row["pct"] - 18.81) < 0.1,
               "row=%r" % row)
        _trade("p1", "mj", 5, "short")            # 保证金 50 + 佣金 1 → invested 152
        view2 = SK.stocks_view(persisted, "p1")
        row2 = view2["top"][0]
        ST.rec("开空的保证金计入投入本金（pct 分母）",
               abs(row2["net"] - 19.0) < 0.01 and abs(row2["pct"] - 19.0 / 152.0 * 100) < 0.2,
               "row=%r" % row2)


# ============ 8b. 亏爆榜（2026-11-19 用户要求：赚/亏两榜按符号对称） ============
def test_flop_board():
    data = _mk_data()
    for pid in ("p2", "p3"):
        data["passes"][pid] = {"pts": 100000.0, "day": _today(), "st": {}, "ach": [],
                               "owned": [], "name": pid.upper(), "cosmetics": {}}
        data["users"]["u_" + pid] = {"pass": pid, "name": pid.upper()}
    persisted, saves = _use_memory_store(data)
    with _clock(100000.0):
        _seed_market(persisted)
        _trade("p1", "spy", 10, "buy")
        _trade("p2", "mj", 10, "buy")
        _trade("p3", "mj", 20, "buy")
        mkt = persisted["stocks"]["market"]
        mkt["spy"]["price"] = round(mkt["spy"]["price"] * 1.2, 2)   # p1 赚
        mkt["mj"]["price"] = round(mkt["mj"]["price"] * 0.5, 2)     # p2/p3 亏，p3 更亏
        view = SK.stocks_view(persisted, "p1")
        flop, top = view.get("flop") or [], view["top"]
        ST.rec("亏爆榜只收净亏且最亏在前",
               [r["name"] for r in flop] == ["P3", "P2"]
               and all(r["net"] < 0 for r in flop)
               and flop[0]["net"] <= flop[1]["net"],
               "flop=%r" % flop)
        ST.rec("赚爆榜只收净盈利（亏钱的不挂赚榜）",
               [r["name"] for r in top] == ["P1"] and all(r["net"] > 0 for r in top),
               "top=%r" % top)
        ST.rec("两榜互斥：赚榜的不进亏榜、亏榜的不进赚榜",
               all(r["name"] != "P1" for r in flop)
               and all(r["name"] != "P2" for r in top), "flop=%r top=%r" % (flop, top))


# ============ 8c. 多信号批：饱和局数 + 役满事件（2026-11-14） ============
def test_sat_count():
    ST.rec("饱和局数：单人第 1/2/3 局计 1/0.5/0.25，第 4 局起 0（挂机上限 1.75 人当量）",
           SK._sat_count({"a": 1}, [1.0, 0.5, 0.25]) == 1.0
           and SK._sat_count({"a": 2}, [1.0, 0.5, 0.25]) == 1.5
           and SK._sat_count({"a": 3}, [1.0, 0.5, 0.25]) == 1.75
           and SK._sat_count({"a": 80}, [1.0, 0.5, 0.25]) == 1.75
           and SK._sat_count({"a": 1, "b": 3, "c": 2}, [1.0, 0.5, 0.25]) == 4.25,
           "caps=%r" % [SK._sat_count({"a": n}, [1.0, 0.5, 0.25]) for n in (1, 2, 3, 4, 80)])


def test_event_channel():
    # 役满行进事件通道、战报播报，且事件绝不进任何 EMA 基线
    persisted, saves = _use_memory_store(_mk_data())
    with _clock(100000.0) as clock:
        _seed_market(persisted)
        bema_before = list(persisted["stocks"]["market"]["mj"]["bema"])
        rema_before = list(persisted["stocks"]["market"]["mj"]["rema"])
        _log_at("mj_hand", "pl1", 100000 // 3600, minute=20, result="ron")
        with playlog._lock:
            cc = playlog._get()
            cc.execute("UPDATE plays SET extra=? WHERE pid='pl1'", ('{"han": 13, "ym": true}',))
            cc.commit()
        clock.t += 3601
        SK.stocks_tick(persisted)
        m = persisted["stocks"]["market"]["mj"]
        ST.rec("事件通道：役满行触发 evt=1+战报播报（evtName=役满者名字）",
               m["evt"] == 1 and m["evtName"] == "T"
               and any("役满" in r.get("txt", "") for r in persisted.get("reports", [])),
               "evt=%r name=%r reports=%r" % (m["evt"], m["evtName"],
                                              [r.get("txt") for r in persisted.get("reports", [])[-2:]]))
        ST.rec("事件不进基线：bema/rema 与事件前逐槽一致",
               m["bema"] == bema_before and m["rema"] == rema_before,
               "bema差=%r" % [round(a - b, 4) for a, b in zip(m["bema"], bema_before)][:6])


# ============ 8c. 老格式条目自愈（KeyError: 'rema' 线上回归，2026-11-14） ============
def test_heal_old_entry():
    """上一代条目（有 bema 无 rema/evt）不算 legacy、不走迁移——必须逐条自愈补键。"""
    persisted, saves = _use_memory_store(_mk_data())
    with _clock(100000.0) as clock:
        now_b = 100000 // 3600
        # 手工造一个多信号批之前的条目：没有 rema/evt/evtName
        persisted.setdefault("stocks", {})["market"] = {
            "spy": {"price": 10.0, "bucket": now_b, "day": _today(), "open": 10.0,
                    "hist": [10.0], "bema": [1.0] * 24, "hema": 0.0,
                    "anchor": 10.0, "act": 0, "base": 1.0}}
        h = ST.H("/api/stocks/state?pass=p1&sig=" + sign("p1"))   # 注册用户：查看即开户→落盘
        SK.stocks_state(h)                      # 修复前这里 KeyError: 'rema' → 500
        m = persisted["stocks"]["market"]["spy"]
        ST.rec("老格式条目自愈：rema/evt 等后加字段补齐并落盘、不 500",
               ST.status(h) == 200 and isinstance(m.get("rema"), list)
               and len(m["rema"]) == 24 and m.get("evt") == 0,
               "st=%s keys=%r" % (ST.status(h), sorted(m.keys())))
        # 推进到下一个整点之后：bucket 在 now_b，收盘要等这一小时走完（+2h）
        clock.t += 7201
        h2 = ST.H("/api/stocks/state?pass=p1&sig=" + sign("p1"))
        SK.stocks_state(h2)
        m = persisted["stocks"]["market"]["spy"]   # save 是整体替换，必须重新取引用
        ST.rec("自愈后推进一小时无异常", ST.status(h2) == 200
               and len(m["hist"]) == 2, "st=%s hist=%r" % (ST.status(h2), m["hist"]))


# ============ 9. 真 HTTP 冒烟（独立实例 + 独立端口 + 临时日志库） ============
def test_http_smoke():
    sv = ST.Srv()
    try:
        st, obj = sv.get("/api/stocks/state")
        mkt = ((obj.get("state") or {}).get("market") or [])
        st2, obj2 = sv.post("/api/stocks/trade", {"stock": "spy", "n": 1, "side": "buy"})
        ST.rec("HTTP：GET state 200（池子全量、字段齐）+ 匿名 trade 403 needRegister",
               st == 200 and len(mkt) == len(SK._live()) and "act" in mkt[0] and "base" in mkt[0]
               and st2 == 403 and (obj2 or {}).get("needRegister") is True,
               "st=%s n=%d/%d st2=%s" % (st, len(mkt), len(SK._live()), st2))
    finally:
        sv.close()


def main():
    for fn in (test_signal_dedup, test_sat_count, test_init_and_determinism,
               test_heat_driven_and_random, test_live_act_and_closed_hour,
               test_buy_sell_accounting, test_sell_over_have,
               test_short_cover, test_short_wipe, test_migration, test_delist_and_ipo,
               test_anon_403, test_event_channel, test_top_net_pct, test_flop_board, test_heal_old_entry,
               test_http_smoke):
        try:
            fn()
        except Exception:
            ST.rec(fn.__name__ + " 异常", False, traceback.format_exc())
    bad = [x for x in ST.RESULTS if not x[1]]
    print("\n%d/%d PASS" % (len(ST.RESULTS) - len(bad), len(ST.RESULTS)))
    return 1 if bad else 0


if __name__ == "__main__":
    raise SystemExit(main())
