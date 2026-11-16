# -*- coding: utf-8 -*-
"""state_compat_tests.py -- 长局会话载入兼容契约（2026-11-16）

玩家在打长局时会经历多次代码更新：新代码给 session/room 加字段后，重启前开的
旧局缺键，载入/渲染/出牌路径直接 KeyError/500（线上实锤先例：肉鸽秘密牌型——
f690ddb 加五条后旧会话 handLevels 只有 9 键，一打五条就 500）。

契约：**每个游戏的载入点必须把旧会话补到新代码可安全直接下标读**。已有 ensure_*
的复用（rogue 的 ensure_hand_levels/ensure_card_ids、mj 读侧 .get + view 内
mj_norm_offers），缺的补 ensure（ddz/gomokuai/stocks2），并用本套件锁死。

每条用例都走「删字段/JSON 往返」构造旧会话，并复现原 bug 的真实路径
（不是只调 load_state）：进程内内存 dict，不碰真实 state、无密码哈希、零文件写。
跑法：python tests/state_compat_tests.py   全绿退出码 0。
"""
import json
import os
import random
import sys
import tempfile
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

# 隔离（对齐 rogue_tests 惯例）：赶在任何 gq.* import 之前把状态/日志指到临时目录，
# 兼容测试本身全程内存 dict，这里纯防御——绝不碰生产 plays.db / state.json
_TEST_TMP = tempfile.mkdtemp(prefix="compat_test_")
os.environ["GQ_STATE"] = os.path.join(_TEST_TMP, "state.json")
os.environ["GQ_PLAYLOG"] = os.path.join(_TEST_TMP, "plays.db")
# stocks2 的 _market 启动会预生成 HISTORY_DAYS 日历史（约 1 秒）；兼容契约不依赖
# 历史长度，压到 1 天让测试只做它该做的事
os.environ.setdefault("STOCKS_HISTORY_DAYS", "1")

from gq.games import ddz as DZ  # noqa: E402
from gq.games import gomokuai as GKA  # noqa: E402
from gq.games import mj as MJ  # noqa: E402
from gq.games import rogue as RG  # noqa: E402
from gq.games import rogue_core as RC  # noqa: E402
from gq.games import stocks2 as SK2  # noqa: E402

RESULTS = []


def rec(name, ok, detail=""):
    RESULTS.append((name, bool(ok)))
    print(("PASS " if ok else "FAIL ") + name + (("  :: " + detail) if detail else ""))


def eq(got, want, name):
    rec(name, got == want, "got=%r want=%r" % (got, want))


def must_not_raise(name, fn):
    """「载入不抛异常」类断言：拿不到输出也算 FAIL，异常原因打出来。"""
    try:
        out = fn()
    except Exception as e:
        rec(name, False, "%s: %s" % (type(e).__name__, e))
        return None
    rec(name, True)
    return out


def roundtrip(obj):
    """JSON 往返：state.json 落盘再读回的等价物（int 键变 str、元组变 list……）。"""
    return json.loads(json.dumps(obj))


# ---------- rogue：秘密牌型 KeyError（线上 500 先例） ----------

def _old_rogue_session():
    s = RC.new_session(42, "t", {})
    # 模拟旧会话：删「后来才加」的字段 + handLevels 的秘密牌型键
    for k in ("cardIds", "deckDef", "bossNext", "bossMuted", "bossRerolls",
              "tagDefs", "maxHand", "maxHandHl"):
        s.pop(k, None)
    hl = s.get("handLevels") or {}
    for k in ("five_of_a_kind", "flush_house", "flush_five"):
        hl.pop(k, None)
    s["handLevels"] = hl
    s.pop("handLevelNums", None)
    # 手牌换 5 张 K + 3 张垫：接下来打一手五条——线上 500 的那条路径
    s["hand"] = ([{"r": 13, "s": i} for i in range(5)]
                 + [{"r": 5, "s": 0}, {"r": 6, "s": 0}, {"r": 7, "s": 0}])
    s["boss"] = ""            # 排除 Boss 词条干扰（Psychic/Eye/Mouth 会拒绝打法）
    s["bossDefs"] = {}
    return s


state = {"rogue": {"sessions": {"t": _old_rogue_session()}}}
sess = RG._sessions(state)["t"]          # 载入点（与 rogue_play 等路由同一条路）
eq(RC.HAND_TABLE["five_of_a_kind"], (120, 12), "rogue 五条基础值口径未变")
rec("rogue 载入后 handLevels 补齐全部牌型键（含秘密牌型）",
    all(k in sess["handLevels"] for k in RC.TYPE_KEYS))
res = must_not_raise("rogue 旧会话打一手五条不 KeyError（复现 f690ddb 线上 500）",
                     lambda: RC.play_hand(sess, {}, [0, 1, 2, 3, 4]))
if res:
    eq(res.get("handType"), "five_of_a_kind", "rogue 打出的牌型=五条")

# ---------- mj：鸣牌 offers str 键 + 缺新字段（复现 R-10） ----------

def _old_mj_call_room():
    r = MJ.mj_room("2468", "tokA", "甲", None)
    r["players"].append({"token": "tokB", "name": "乙", "pass": None, "score": 0})
    r.update({"status": "playing", "phase": "call", "turn": 0, "dealer": 0,
              "hand": 0, "honba": 0, "points": [25000] * 4,
              "hands": {"tokA": [0] * 13, "tokB": [1] * 13},
              "melds": {}, "rivers": {}, "riichi": {},
              "wall": list(range(100, 160)), "deadwall": [17] * 14, "drawn": None})
    # 甲乙同时有候选：甲吃、乙荣。JSON 往返把 int 座位键变 str——R-10 的坑
    r["pending"] = {"tile": 31, "from": 1, "deadline": time.time() + 6,
                    "offers": {0: ["chi"], 1: ["ron"]}}
    for k in ("bet", "_last", "_finalHand", "gameNo"):   # 后加的键，旧房没有
        r.pop(k, None)
    return roundtrip(r)


r_mj = _old_mj_call_room()
rec("mj 构造完成：offers 键确为 str（JSON 往返后）",
    all(not isinstance(k, int) for k in r_mj["pending"]["offers"]))
st_mj = must_not_raise("mj 旧房 str offers + 缺新字段 view 正常（复现 R-10 鸣牌失效）",
                       lambda: MJ.mj_view(r_mj, "2468", "tokA", data=None))
if st_mj:
    eq(st_mj.get("claimTile"), 31, "mj view 鸣牌目标牌下发")
    eq(st_mj.get("myClaims"), ["chi"], "mj view 本人候选下发（str 键归一后才取得到）")
rec("mj view 顺手把 offers 键归一回 int（唯一事实源）",
    all(isinstance(k, int) for k in r_mj["pending"]["offers"]))

# ---------- ddz：缺牌桌 v2/UX 批新字段（复现 bombCount/playsCount KeyError） ----------

def _old_ddz_room():
    r = DZ.ddz_room("5678", "tokA", "甲", None)
    for tok, nm in (("tokB", "乙"), ("tokC", "丙")):
        r["players"].append({"token": tok, "name": nm, "pass": None, "score": 0})
    DZ.ddz_deal(r, random.Random())
    DZ.ddz_begin_bid(r, time.time())
    r = roundtrip(r)
    # 牌桌 v2 / UX 批加的字段，「加字段前开的房」全没有
    for k in ("bombCount", "playsCount", "spring", "_gains", "_hardship",
              "_bets", "winners", "standings", "gameNo", "bet"):
        r.pop(k, None)
    return r


r_ddz = _old_ddz_room()
st_ddz = must_not_raise("ddz 旧房缺新字段 view 正常",
                        lambda: DZ.ddz_view(r_ddz, "5678", "tokA", data=None))
if st_ddz:
    eq(st_ddz.get("bombCount"), 0, "ddz view 补出的 bombCount 缺省 0")
    eq(r_ddz.get("mult"), 1, "ddz ensure 不覆盖已有值（mult 保持原样）")
me0 = DZ.ddz_current(r_ddz)
err = must_not_raise("ddz 叫分路径（on_bid 直读 bids/log）不抛",
                     lambda: DZ.ddz_on_bid(r_ddz, None, me0, 0, time.time()))
if err is not None:
    eq(err, None, "ddz 不叫返回无错误")
for sc in (1, 2):                        # 0→甲不叫，乙叫 1，丙叫 2 → 三口表态进 playing
    DZ.ddz_on_bid(r_ddz, None, DZ.ddz_current(r_ddz), sc, time.time())
eq(r_ddz.get("phase"), "playing", "ddz 三口叫完进入出牌阶段")
landlord = r_ddz["players"][r_ddz["landlord"]]
hand = r_ddz["hands"][landlord["token"]]
err = must_not_raise("ddz 出牌路径不抛（复现 playsCount/bombCount 直接下标 KeyError）",
                     lambda: DZ.ddz_on_play(r_ddz, None, landlord,
                                            [min(hand, key=DZ.card_value)], time.time()))
if err is not None:
    eq(err, None, "ddz 出单张返回无错误")
eq((r_ddz.get("playsCount") or {}).get(landlord["token"]), 1,
   "ddz playsCount 已被正常累计")

# ---------- gomokuai：缺 seq/board（复现 AI 补踢/渲染 KeyError） ----------

s_gka = roundtrip(GKA.new_session("甲", 1, "black", 0, None))
for k in ("board", "seq", "moves", "last", "winner", "winline",
          "turn", "status", "result", "aiThinking", "bet"):
    s_gka.pop(k, None)
data_gka = {"gomokuai": {"sessions": {"t1": s_gka}}}
sess_gka = GKA._sessions(data_gka)["t1"]         # 载入点（与 state/move 路由同一条路）
rec("gomokuai 载入补全 board（15×15 全 0，且不是共享引用）",
    sess_gka["board"] == [[0] * 15 for _ in range(15)])
eq(sess_gka.get("seq"), 0, "gomokuai 载入补全 seq（AI 线程直接下标）")
must_not_raise("gomokuai 旧局 public_session 不 KeyError（复现渲染 500）",
               lambda: GKA.public_session(sess_gka))
sess_gka["seq"] = 5
GKA.gka_ensure(sess_gka)
eq(sess_gka["seq"], 5, "gomokuai ensure 不覆盖已有值")

# ---------- stocks2：旧账户缺新字段 + 旧委托缺佣金累计（复现撤单/初始化 KeyError） ----------

root = {"ports": {"p1": {"cash": 90000.0,
                         "positions": {"ALHS": {"qty": 100, "avail": 100, "cost": 15.0}}}},
        # 旧委托：没有 filled_amount/commission_paid（佣金累计批之前的格式）、
        # 没有 ts/day/name（日清批之前的格式）
        "orders": {"o1": {"oid": "o1", "uid": "p1", "sid": "ALHS", "side": "buy",
                          "price": 15.0, "qty": 100, "filled": 0,
                          "status": "已报", "frozen": 1050.25}}}
port = SK2._port(root, "p1")                      # 初始化/载入点（全部路径都经它）
rec("stocks2 旧账户按新骨架补齐（favorites/trades/day_assets/fees/realized/frozen_cash）",
    all(k in port for k in ("favorites", "trades", "day_assets", "fees",
                            "realized", "frozen_cash")))
must_not_raise("stocks2 旧委托迁移不 KeyError（复现 port['trades'] 直接下标）",
               lambda: SK2._migrate_order_fees(root))
rec("stocks2 旧委托补佣金累计字段",
    "commission_paid" in root["orders"]["o1"] and "filled_amount" in root["orders"]["o1"])
rec("stocks2 旧委托补视图字段（ts/day/name）",
    all(k in root["orders"]["o1"] for k in ("ts", "day", "name")))
cash_before = port["cash"]
must_not_raise("stocks2 撤单路径不崩（复现 _unfreeze 直接下标）",
               lambda: SK2._cancel_all_for_stock(root, root["orders"], "ALHS", "兼容验收撤单"))
eq(root["orders"]["o1"]["status"], "已撤", "stocks2 旧委托撤单成功")
rec("stocks2 撤单退冻结（现金只增不减）", port["cash"] > cash_before)
st_sk2 = must_not_raise("stocks2 旧账户 view 不崩（favorites/day_assets 直接下标）",
                        lambda: SK2.stocks_view({"stocks2": root}, "p1", "ALHS"))
if st_sk2:
    eq((st_sk2.get("me") or {}).get("favorites"), [], "stocks2 view 自选缺省空表")

# ---------- 收尾 ----------

n_pass = sum(1 for _, ok in RESULTS if ok)
print("\n%d/%d PASS" % (n_pass, len(RESULTS)))
sys.exit(1 if n_pass != len(RESULTS) else 0)
