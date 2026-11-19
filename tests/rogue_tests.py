# -*- coding: utf-8 -*-
"""rogue_tests.py -- 肉鸽牌局引擎黄金向量回归（P1-2，2026-11-14 红队定稿版）

覆盖：
  牌型判定全表（9 类型 × 典型牌例，含 A 低顺 / A 高顺 / 四条只计 4 张）；
  算分顺序专项（加法先于乘法、小丑槽序、card_scored 先于 xmult、retrigger
  归出牌段且同序复跑、held 类在 joker 段之后、hands_left 先扣后算……）；
  每个机制位 ≥1 条黄金向量（growth 数组逐项/decay/reset_on、destroy、
  chance 卡段与关底 held、target、random、score_all、free_rerolls、mod、
  held_lowest_mult、retrigger、scaler 全家族、双 Ride the Bus 实例独立），
  期望值全部手算写死，不用实现算期望；
  data/rogue_jokers.json（51 张 Common + P8 8 张 + P9 9 张 + P10a 8 张 +
  P10b 8 张）
  词表合法性校验 + 附录 A 数值抽查（28 张，给定手牌 + 该小丑 → 精确分）+ 逐张触发冒烟；
  洗牌确定性 / 商店确定性 / 利息上限 / 无尽层曲线 / 经济流。
  S2 幻灵全量（19 行）+ C2 挑战全量（21 行）的黄金值/引用真实性/坏引用容错。

用法：python tests/rogue_tests.py   全绿退出码 0。
进程环境先设 GQ_PLAYLOG / GQ_STATE 指向临时文件，避免污染生产 plays.db 与 state.json
（P7-6 起本套件直接调 rogue_new，需要一份隔离 state）。
"""
import json
import os
import sqlite3
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))  # 项目根
sys.path.insert(0, ROOT)

# 必须赶在任何 gq.* import 之前把日志库/状态文件指到临时目录（历史教训见 ISSUES §八）
_TEST_TMP = tempfile.mkdtemp(prefix="rogue_test_")
os.environ["GQ_PLAYLOG"] = os.path.join(_TEST_TMP, "plays.db")
os.environ["GQ_STATE"] = os.path.join(_TEST_TMP, "state.json")

from gq.games import rogue_core as RC  # noqa: E402
from gq.games import rogue as RG  # noqa: E402  P7-6 门槛/池计算
from gq.auth import sign  # noqa: E402
from gq.points import check_ach, pass_record  # noqa: E402  RW 成就判定用
from gq.store import LOCK, load_state, save_state  # noqa: E402

RESULTS = []


def rec(name, ok, detail=""):
    RESULTS.append((name, bool(ok)))
    print(("PASS " if ok else "FAIL ") + name + (("  :: " + detail) if detail else ""))


def eq(got, want, name):
    rec(name, got == want, "got=%r want=%r" % (got, want))


def skip(name, why):
    RESULTS.append((name, True))
    print("SKIP " + name + "  :: " + why)


# ---------- 真实小丑配置（data/rogue_jokers.json，引擎以此为校验对象） ----------

def _load_jokers():
    p = os.path.join(ROOT, "data", "rogue_jokers.json")
    if not os.path.exists(p):
        return None
    with open(p, encoding="utf-8") as f:
        raw = json.load(f)
    rows = raw["jokers"] if isinstance(raw, dict) and "jokers" in raw else raw
    return {r["id"]: r for r in rows if isinstance(r, dict) and r.get("id")}


FILE = _load_jokers()
JCFG = FILE if FILE else {}


def _load_tags():
    p = os.path.join(ROOT, "data", "rogue_tags.json")
    if not os.path.exists(p):
        return None
    with open(p, encoding="utf-8") as f:
        raw = json.load(f)
    rows = raw["tags"] if isinstance(raw, dict) and "tags" in raw else raw
    return {r["id"]: r for r in rows if isinstance(r, dict) and r.get("id")}


FILE_T = _load_tags()
TCFG = FILE_T if FILE_T else {}
TAG_EFFECTS = {
    # P7-1 原 8 个（效果语义保持零漂移）
    "investment": "money_boss", "coupon": "shop_free",
    "juggler": "hand_size", "d6": "reroll_free",
    "orbital": "hand_level", "economy": "money_double",
    "double": "double_tag", "speed": "money_speed",
    # T2 补齐 Balatro 全量 24 个
    "voucher": "voucher_extra", "boss": "boss_free_reroll",
    "standard": "free_pack", "charm": "free_pack",
    "meteor": "free_pack", "buffoon": "free_pack",
    "handy": "money_per_played", "garbage": "money_per_unused_discard",
    "ethereal": "free_pack", "topup": "topup",
    "uncommon": "free_joker", "rare": "free_joker",
    "foil": "free_edition", "holo": "free_edition",
    "poly": "free_edition", "negative": "free_edition",
}


def _load_consumables():
    p = os.path.join(ROOT, "data", "rogue_consumables.json")
    if not os.path.exists(p):
        return None
    with open(p, encoding="utf-8") as f:
        raw = json.load(f)
    rows = []
    if isinstance(raw, dict):
        rows = (list(raw.get("planets") or []) + list(raw.get("tarots") or [])
                + list(raw.get("spectrals") or []))
    return {r["id"]: r for r in rows if isinstance(r, dict) and r.get("id")}


FILE_C = _load_consumables()
CCFG = FILE_C if FILE_C else {}


def _load_enhancements():
    p = os.path.join(ROOT, "data", "rogue_enhancements.json")
    if not os.path.exists(p):
        return None
    with open(p, encoding="utf-8") as f:
        return json.load(f)


FILE_E = _load_enhancements()
ECFG = FILE_E if FILE_E else {}
EDEF = RC.enhancement_defs(ECFG)


def _load_decks():
    p = os.path.join(ROOT, "data", "rogue_decks.json")
    if not os.path.exists(p):
        return None
    with open(p, encoding="utf-8") as f:
        raw = json.load(f)
    rows = raw["decks"] if isinstance(raw, dict) and "decks" in raw else raw
    return [r for r in rows if isinstance(r, dict) and r.get("id")]


FILE_D = _load_decks()
DCFG = {d["id"]: d for d in FILE_D} if FILE_D else {}


def _load_vouchers():
    p = os.path.join(ROOT, "data", "rogue_vouchers.json")
    if not os.path.exists(p):
        return None
    with open(p, encoding="utf-8") as f:
        raw = json.load(f)
    rows = raw["vouchers"] if isinstance(raw, dict) and "vouchers" in raw else raw
    return [r for r in rows if isinstance(r, dict) and r.get("id")]


FILE_V = _load_vouchers()
VCFG = {v["id"]: v for v in FILE_V} if FILE_V else {}


def _load_stakes():
    p = os.path.join(ROOT, "data", "rogue_stakes.json")
    if not os.path.exists(p):
        return None
    with open(p, encoding="utf-8") as f:
        raw = json.load(f)
    rows = raw["stakes"] if isinstance(raw, dict) and "stakes" in raw else raw
    return [r for r in rows if isinstance(r, dict) and r.get("id")]


FILE_S = _load_stakes()
SCFG = {s["id"]: s for s in FILE_S} if FILE_S else {}


def _load_packs():
    p = os.path.join(ROOT, "data", "rogue_packs.json")
    if not os.path.exists(p):
        return None
    with open(p, encoding="utf-8") as f:
        raw = json.load(f)
    rows = raw["packs"] if isinstance(raw, dict) and "packs" in raw else raw
    return {r["id"]: r for r in rows if isinstance(r, dict) and r.get("id")}


FILE_P = _load_packs()
PCFG = FILE_P if FILE_P else {}
# PC 包 id 常量（数据表顺序 = wiki 原表 5 类 × 3 尺寸）
PACK_IDS = ["arcane", "arcane_jumbo", "arcane_mega",
            "celestial", "celestial_jumbo", "celestial_mega",
            "standard", "standard_jumbo", "standard_mega",
            "buffoon", "buffoon_jumbo", "buffoon_mega",
            "spectral", "spectral_jumbo", "spectral_mega"]


def _load_challenges():
    p = os.path.join(ROOT, "data", "rogue_challenges.json")
    if not os.path.exists(p):
        return None
    with open(p, encoding="utf-8") as f:
        raw = json.load(f)
    rows = raw["challenges"] if isinstance(raw, dict) and "challenges" in raw else raw
    return [r for r in rows if isinstance(r, dict) and r.get("id")]


def _load_bosses():
    p = os.path.join(ROOT, "data", "rogue_bosses.json")
    if not os.path.exists(p):
        return None
    with open(p, encoding="utf-8") as f:
        raw = json.load(f)
    rows = raw["bosses"] if isinstance(raw, dict) and "bosses" in raw else raw
    return [r for r in rows if isinstance(r, dict) and r.get("id")]


FILE_CH = _load_challenges()
CHCFG = {c["id"]: c for c in FILE_CH} if FILE_CH else {}
# C1/C2 挑战 id 常量在 t_challenges_file 前定义（全 20 wiki + 本站 long_night）
FILE_B = _load_bosses()
BCFG_T = {b["id"]: b for b in FILE_B} if FILE_B else {}
BOSS_IDS = set(BCFG_T)


def _load_cc():
    """危机合约原始整包（data/rogue_cc.json，{meta, debuffs, buffs}）；
    坏文件回落 None（CC 组全部 skip，其余不受影响）。"""
    p = os.path.join(ROOT, "data", "rogue_cc.json")
    if not os.path.exists(p):
        return None
    try:
        with open(p, encoding="utf-8") as f:
            raw = json.load(f)
    except (ValueError, OSError):
        return None
    return raw if isinstance(raw, dict) else None


FILE_K = _load_cc()
KCFG = FILE_K if FILE_K else {}
# CC 首批条目 id（行序锁死，与任务表一一对应）
CC_DEBUFF_IDS = ["cc_blind_small_zero", "cc_money_zero", "cc_discard_down",
                 "cc_hand_down", "cc_shop_up", "cc_boss_up",
                 "cc_hand_play_down", "cc_joker_slot_down", "cc_bias_tax",
                 "cc_pair_tax", "cc_flush_tax",
                 # ---- CC2 第二批（2026-11-18）----
                 "cc_cons_slot_down", "cc_reroll_up", "cc_interest_down",
                 "cc_reward_down", "cc_pack_up25", "cc_cons_up40",
                 "cc_fd_start", "cc_blind_tax", "cc_stone5",
                 "cc_straight_tax", "cc_full_house_tax", "cc_trips_tax",
                 "cc_hands_down2", "cc_boss_up30", "cc_pack_clear"]
CC_BUFF_IDS = ["cc_start_money", "cc_interest_up", "cc_love_all",
               "cc_discard_up", "cc_hand_up", "cc_random_common",
               "cc_consumable_slot", "cc_joker_slot_up", "cc_specialty",
               # ---- CC2 第二批（2026-11-18）----
               "cc_start_cons", "cc_pack_choose", "cc_reroll_down",
               "cc_shop_down", "cc_boss_money", "cc_ante_money",
               "cc_skip_money", "cc_use_rebate", "cc_type_reward",
               "cc_streak_money", "cc_uncommon_joker", "cc_start_steel",
               "cc_pack_refresh"]
# CC effect 词表（与 rogue_core「危机合约 CC」段注释一致；数据先行，词表外
# effect 的条目照常入选但挂点全部忽略——t_cc_file 校验当前表全部在词表内）
CC_EFFECT_VOCAB = {"mod", "money_start", "blind_reward", "shop_price_pct",
                   "boss_scale", "hand_type_mult", "reroll_free",
                   "interest_cap", "hand_type_money", "start_joker",
                   "start_hand_level",
                   # ---- CC2 第二批（2026-11-18）----
                   "reroll_price", "pack_price_pct", "consumable_price_pct",
                   "start_fd", "first_play_mult", "start_enh",
                   "start_consumable", "pack_discount_once",
                   "boss_kill_money", "ante_money", "first_skip_money",
                   "pack_reroll",
                   "first_use_money", "hand_type_reward", "streak_type_money",
                   # ---- CC3 一次性词条替换批（2026-11-18）----
                   "all_blind_scale", "pack_choose_plus", "skip_money_each",
                   "use_money_each"}


def _load_items():
    """道具原始整包（data/rogue_items.json，{meta, items}）；坏文件回落 None
    （道具组全部 skip，其余不受影响）。"""
    p = os.path.join(ROOT, "data", "rogue_items.json")
    if not os.path.exists(p):
        return None
    try:
        with open(p, encoding="utf-8") as f:
            raw = json.load(f)
    except (ValueError, OSError):
        return None
    return raw if isinstance(raw, dict) else None


FILE_IT = _load_items()
ICFG = FILE_IT if FILE_IT else {}
# ITEM 首批条目 id（行序锁死，与任务表一一对应）
ITEM_IDS = ["item_recycle_bag", "item_extra_discard", "item_free_reroll",
            "item_random_common", "item_hand_size"]
# effect 词表（与 rogue_core「道具 ITEM」段注释一致）
ITEM_EFFECT_VOCAB = {"mod", "sell_bonus", "reroll_free", "reroll_free_shop",
                     "start_joker"}

# S1 贴纸掷骰种子：扫描 seed 使 _shop_stickers 在 (shopNo=1, 槽0) 命中指定贴纸。
# 掷骰锚点 = rand(seed,'stk',shopNo,槽位,贴纸序)（STICKER_ORDER：eternal=0 /
# perishable=1 / rental=2；率 0 的贴纸不消耗锚点，所以各档只掷自己那类）。
STK_IDX = {"eternal": 0, "perishable": 1, "rental": 2}


def _stk_seed(name, shop_no=1, slot=0, pct=30):
    return _scan_seed(lambda sd: RC.rand(sd, "stk", shop_no, slot,
                                         STK_IDX[name]) % 100 < pct)

# Voucher 测试用迷你消耗品池：1 星球 + 2 塔罗（加权黄金向量可控）
CCFG_MINI = {
    "planets": [{"id": "m1", "name": "小星球", "kind": "planet",
                 "effect": "hand_level",
                 "param": {"handType": "pair", "chips": 10, "mult": 1},
                 "icon": "✦"}],
    "tarots": [{"id": "t1", "name": "小塔罗甲", "kind": "tarot",
                "effect": "money_double", "param": {"cap": 20}, "icon": "✧"},
               {"id": "t2", "name": "小塔罗乙", "kind": "tarot",
                "effect": "money_double", "param": {"cap": 20}, "icon": "✧"}],
}

# 合成小丑（只为本套件的顺序/机制位测试；数值虚构，不进商店池）
SYN = {
    "joker4": {"trigger": "static", "ops": [["mult", 4]]},
    "joker5": {"trigger": "static", "ops": [["mult", 5]]},
    "mult10": {"trigger": "static", "ops": [["mult", 10]]},
    "cav":    {"trigger": "static", "ops": [["xmult", 3]]},
    "cav2":   {"trigger": "static", "ops": [["xmult", 2]]},
    "hl":     {"trigger": "scaler", "key": "hands_left", "ops": [["chips", 10]]},
    "moneys": {"trigger": "scaler", "key": "money", "div": 5, "ops": [["chips", 1]]},
    # S1 贴纸测试用：自毁骰 1/1（每关必毁）+ mod 弃牌，验证永恒豁免/易逝停摆
    "boom":   {"trigger": "static", "ops": [["mult", 5]],
               "destroy": {"denom": 1, "when": "round_end"}},
    "modj":   {"mod": {"discards": 2}},
    "rentj":  {"trigger": "static", "ops": [["mult", 2]]},
}
CFG = dict(JCFG)
CFG.update(SYN)


def C(r, s):
    return {"r": r, "s": s}      # s: 0♠摸鱼 1♥加班 2♣整活 3♦潜水


def EC(r, s, enh=None, seal=None, ed=None):
    """P7-4 带强化字段的牌（字段缺省即普通牌，与线上牌结构 {r,s,enh?,seal?,ed?} 同）。"""
    d = {"r": r, "s": s}
    if enh:
        d["enh"] = enh
    if seal:
        d["seal"] = seal
    if ed:
        d["ed"] = ed
    return d


H_PAIR7 = [C(7, 0), C(7, 1), C(3, 2), C(5, 3), C(9, 0)]
H_PAIR8 = [C(8, 0), C(8, 1), C(3, 2), C(5, 3), C(9, 0)]
H_PAIRJ = [C(11, 0), C(11, 1), C(3, 2), C(5, 3), C(9, 0)]
H_PAIRA = [C(14, 0), C(14, 1), C(3, 2), C(5, 3), C(9, 0)]
H_PAIR10 = [C(10, 0), C(10, 1), C(3, 2), C(5, 3), C(9, 0)]
H_HIGH = [C(11, 0), C(9, 1), C(7, 2), C(5, 3), C(2, 0)]
H_TWOPAIR = [C(7, 0), C(7, 1), C(3, 2), C(3, 3), C(9, 0)]
H_TRIPS = [C(7, 0), C(7, 1), C(7, 2), C(5, 3), C(9, 0)]
H_QUADS = [C(7, 0), C(7, 1), C(7, 2), C(7, 3), C(5, 0)]
H_FULL = [C(7, 0), C(7, 1), C(7, 2), C(5, 3), C(5, 0)]
H_STRAIGHT = [C(4, 0), C(5, 1), C(6, 2), C(7, 3), C(8, 0)]
H_FLUSH = [C(4, 1), C(5, 1), C(9, 1), C(11, 1), C(2, 1)]
H_SF = [C(5, 1), C(6, 1), C(7, 1), C(8, 1), C(9, 1)]
H_QQ = [C(7, 0), C(7, 1), C(3, 2), C(12, 3), C(12, 0), C(9, 1), C(2, 2), C(5, 3)]
H_3FACES = [C(11, 0), C(12, 1), C(13, 2), C(7, 3), C(9, 0), C(2, 1), C(4, 2), C(6, 0)]
FILL = [C(2, 1), C(2, 2), C(2, 3), C(3, 1), C(3, 2), C(3, 3), C(4, 0), C(5, 2), C(6, 1), C(8, 3)]


def rehand(s, hand, deck=None):
    """多手序列测试用：每手前重设手牌/牌堆（growth 等槽位状态保留）。"""
    s["hand"] = [dict(c) for c in hand]
    s["deck"] = [dict(c) for c in (FILL if deck is None else deck)]


def mk(hand, jokers=(), deck=(), seed=12345, jcfg=CFG, ccfg=None, ecfg=None,
       pcfg=None, **over):
    """造一个手牌/牌堆/小丑完全受控的会话（绕开洗牌，黄金向量要确定性）。
    jokers 元素为 id（自动建 uid/g）或完整槽位 dict。ccfg = 消耗品池
    （P7-3 用例传 CCFG；不传 = 旧会话无消耗品，兼容基线）。
    ecfg = 增强/版本/蜡封池（P7-4 用例传 ECFG；不传 = 引擎内建兜底）。
    pcfg = 补充包池（PC 用例传 PCFG；不传 = 引擎内建三包兜底，旧口径零漂移）。"""
    s = RC.new_session(seed, "t", jcfg, ccfg=ccfg, ecfg=ecfg, pcfg=pcfg)
    s["hand"] = [dict(c) for c in hand]
    s["deck"] = [dict(c) for c in deck]
    js = []
    for n, j in enumerate(jokers, 1):
        if isinstance(j, str):
            g_n = len((jcfg.get(j) or {}).get("growth") or [])
            js.append({"uid": n, "id": j, "g": [0] * g_n})
        else:
            d = dict(j)
            d.setdefault("uid", n)
            js.append(d)
    s["jokers"] = js
    s["jokerSeq"] = len(js) + 1
    over.setdefault("blindReq", 10 ** 9)   # C.2 清单：黄金向量默认隔离开关，免得高分手误击破进商店
    for k, v in over.items():
        s[k] = v
    # 黄金向量只保留受控牌区，完整旧局的迁移另用存档回归覆盖
    for n, c in enumerate(s.get("extraCards") or [], 1):
        c["cid"] = "x:%d" % n
    return s


def play(s, cards=None, jcfg=CFG):
    if cards is None:
        cards = list(range(len(s["hand"])))
    return RC.play_hand(s, jcfg, cards)


def mk_tag(tags=(), seed=12345, hand=None, jokers=(), jcfg=CFG, **over):
    """带标签池的受控会话（P7-1）：tagDefs 快照 + 预置持有标签。"""
    s = mk(hand if hand is not None else [C(7, 0)], jokers=jokers,
           seed=seed, jcfg=jcfg, **over)
    s["tagDefs"] = RC.tag_defs(TCFG)
    s["tags"] = list(tags)
    return s


def mk_cons(hand, ids=("mercury",), jokers=(), seed=12345, jcfg=CFG,
            money=10, **over):
    """带消耗品槽的受控会话（P7-3）：cdefs 快照 + 指定槽内消耗品（uid 1 起）。"""
    s = mk(hand, jokers=jokers, seed=seed, jcfg=jcfg, ccfg=CCFG,
           money=money, **over)
    s["consumables"] = [{"uid": i + 1, "id": cid} for i, cid in enumerate(ids)]
    s["consumableSeq"] = len(ids) + 1
    return s


def tag_seed(tid, blind_index=1, salt=0, ante=1):
    """扫一个 seed：draw_tag 在当前 Ante 可用池恰好抽到 tid。"""
    return _scan_seed(lambda sd: RC.draw_tag(sd, ante, blind_index, TCFG, salt) == tid)


def _need_tags(tag):
    if not TCFG:
        skip(tag, "data/rogue_tags.json 尚未产出")
        return True
    return False


def discard(s, cards, jcfg=CFG):
    return RC.discard_cards(s, jcfg, cards)


def mk_v(vouchers=(), hand=None, jokers=(), seed=12345, vcfg=None, **over):
    """带 Voucher 的受控会话（V1）：vdefs 快照 + 预置已持有列表（买了即生效）。
    其余参数同 mk()。"""
    s = mk(hand if hand is not None else [C(7, 0)], jokers=jokers, seed=seed, **over)
    s["vdefs"] = RC.voucher_defs(vcfg if vcfg is not None else VCFG)
    s["vouchers"] = list(vouchers)
    return s


def mk_st(stake="white", hand=None, jokers=(), seed=12345, scfg=None, jcfg=CFG,
          **over):
    """带赌注难度的受控会话（S1）：new_session(scfg=…, stake=…) 真开局（赌注
    修正/贴纸管线全生效），再按 mk() 口径接管手牌/牌堆/槽位做黄金向量。
    over 默认补 blindReq=10**9 隔离（同 mk 纪律；要看真实曲线就显式传）。"""
    s = RC.new_session(seed, "t", jcfg, scfg=scfg if scfg is not None else SCFG,
                       stake=stake)
    s["hand"] = [dict(c) for c in (hand if hand is not None else [C(7, 0)])]
    s["deck"] = []
    js = []
    for n, j in enumerate(jokers, 1):
        if isinstance(j, str):
            g_n = len((jcfg.get(j) or {}).get("growth") or [])
            js.append({"uid": n, "id": j, "g": [0] * g_n})
        else:
            d = dict(j)
            d.setdefault("uid", n)
            js.append(d)
    s["jokers"] = js
    s["jokerSeq"] = len(js) + 1
    over.setdefault("blindReq", 10 ** 9)
    for k, v in over.items():
        s[k] = v
    for n, c in enumerate(s.get("extraCards") or [], 1):
        c["cid"] = "x:%d" % n
    return s


def mk_syn_stake(param, sid="synth", num=8):
    """合成赌注定义（S1 扩展性/挂点测试用）：走真实数据文件同一条词表。"""
    return {sid: {"id": sid, "num": num, "name": "合成赌注", "desc": "测试",
                  "effect": "stake_mods", "param": param, "color": "#FF00FF"}}


def _need_vouchers():
    if not VCFG:
        skip("voucher 全组", "data/rogue_vouchers.json 尚未产出")
        return True
    return False


def _need_packs():
    if not PCFG:
        skip("packs 全组", "data/rogue_packs.json 尚未产出")
        return True
    return False


def _force_slot(s, pid, slot=0, jcfg=CFG):
    """测试脚手架：把会话的某个包位定格成指定包（内容用引擎同一生成函数，
    保持「包定义 → 内容」口径真实）；其余位保持原样（多次调用互不覆盖）。"""
    n = RC.pack_slots_of(s)
    slots = s.get("shopPacks")
    if not (isinstance(slots, list) and len(slots) == n):
        slots = [{"key": "", "items": []} for _ in range(n)]
        s["shopPacks"] = slots
    slots[slot] = {"key": pid,
                   "items": RC._pack_items(s, pid, slot, jcfg)}
    return slots[slot]


def _weighted_expect(items, weights, r):
    """加权挑选的期望值（测试侧按引擎语义重走一遍）：r 已对 total 取模。"""
    for wid, w in zip(items, weights):
        if r < w:
            return wid
        r -= w
    return items[-1]


def all5():
    return [0, 1, 2, 3, 4]


def kinds(br):
    return [(e["kind"], e["ref"]) for e in br]


def force_shop(s, jcfg=CFG):
    """直接把会话推到商店阶段（走 _settle_blind：round_end+入账，与真实过关同路径；
    2026-11-14 经济流重构——进店时钱已含本关入账）。"""
    s["phase"] = "shop"
    RC._settle_blind(s, jcfg)
    RC._open_shop(s, jcfg)


def _scan_seed(pred, limit=20000):
    for sd in range(limit):
        if pred(sd):
            return sd
    raise AssertionError("scan_seed: %d 个 seed 内没找到满足条件的" % limit)


# ================================================================
# 1. 牌型判定全表
# ================================================================

def t_hand_types():
    cases = [
        (H_HIGH, "high_card", [0]),
        (H_PAIR7, "pair", [0, 1]),
        (H_TWOPAIR, "two_pair", [0, 1, 2, 3]),
        (H_TRIPS, "trips", [0, 1, 2]),
        (H_STRAIGHT, "straight", [0, 1, 2, 3, 4]),
        (H_FLUSH, "flush", [0, 1, 2, 3, 4]),
        (H_FULL, "full_house", [0, 1, 2, 3, 4]),
        (H_QUADS, "quads", [0, 1, 2, 3]),
        (H_SF, "straight_flush", [0, 1, 2, 3, 4]),
        ([C(9, 0), C(9, 1), C(9, 2), C(9, 3), C(9, 0)],
         "five_of_a_kind", [0, 1, 2, 3, 4]),
        ([C(9, 0), C(9, 0), C(9, 0), C(4, 0), C(4, 0)],
         "flush_house", [0, 1, 2, 3, 4]),
        ([C(12, 0), C(12, 0), C(12, 0), C(12, 0), C(12, 0)],
         "flush_five", [0, 1, 2, 3, 4]),
    ]
    for i, (cards, want_t, want_idx) in enumerate(cases):
        t, idx = RC.hand_type(cards)
        eq((t, idx), (want_t, want_idx), "handtype[%d] %s" % (i, want_t))
    t, _ = RC.hand_type([C(14, 0), C(2, 1), C(3, 2), C(4, 3), C(5, 0)])
    eq(t, "straight", "handtype A低顺 A2345")
    t, _ = RC.hand_type([C(10, 0), C(11, 1), C(12, 2), C(13, 3), C(14, 0)])
    eq(t, "straight", "handtype A高顺 10JQKA")
    t, _ = RC.hand_type([C(5, 1), C(6, 1), C(7, 1), C(8, 1), C(9, 1)])
    eq(t, "straight_flush", "handtype 同花顺优先于顺子/同花")
    t, _ = RC.hand_type([C(4, 1), C(5, 1), C(6, 1)])
    eq(t, "high_card", "handtype 3张同花不算同花")
    # 四条计分：只有 4 张组成牌计牌面筹码
    s = mk(H_QUADS)
    eq(play(s)["score"], (60 + 7 * 4) * 7, "handtype 四条只计4张牌面 616")
    # 2026-11-15 秘密牌型（Balatro 原表）
    s = mk([C(9, 0), C(9, 1), C(9, 2), C(9, 3), C(9, 0)])
    eq(play(s)["score"], (120 + 9 * 5) * 12, "handtype 五条 120×12（含5张牌面）")
    s = mk([C(9, 0), C(9, 0), C(9, 0), C(4, 0), C(4, 0)])
    eq(play(s)["score"], (140 + 9 * 3 + 4 * 2) * 14, "handtype 同花葫芦 140×14")
    s = mk([C(12, 0), C(12, 0), C(12, 0), C(12, 0), C(12, 0)])
    eq(play(s)["score"], (160 + 10 * 5) * 16, "handtype 同花五条 160×16")


# ================================================================
# 2. 算分顺序专项（≥10 条；合成小丑控序）
# ================================================================

def t_order():
    # O1 加法先于乘法 + 事件序：base → card → joker
    s = mk(H_PAIR7, jokers=["joker4"])
    r = play(s)
    eq(r["score"], 144, "O1 (10+7+7)×(2+4)=144")
    eq(kinds(r["breakdown"]), [("hand", "pair"), ("card", 0), ("card", 1), ("joker", 0)],
       "O1 breakdown 事件序 hand→card→joker")
    eq([e["after"] for e in r["breakdown"]],
       [{"chips": 10, "mult": 2, "bp": 10000, "score": 20},
        {"chips": 17, "mult": 2, "bp": 10000, "score": 34},
        {"chips": 24, "mult": 2, "bp": 10000, "score": 48},
        {"chips": 24, "mult": 6, "bp": 10000, "score": 144}],
       "O1 after 快照逐步正确（含 bp/score）")

    # O2/O3 小丑槽序：xmult 位置决定结果
    s = mk(H_PAIR7, jokers=["cav", "mult10"])
    eq(play(s)["score"], 24 * ((2 * 3) + 10), "O2 xmult在前 (2×3+10)×24=384")
    s = mk(H_PAIR7, jokers=["mult10", "cav"])
    eq(play(s)["score"], 24 * ((2 + 10) * 3), "O3 xmult在后 (2+10)×3×24=864")

    # O4 card_scored 在小丑槽之前触发（Even Steven 的 +4 被 Cavendish ×3 吃到）
    s = mk(H_PAIR8, jokers=["rg_even_steven", "cav"])
    eq(play(s)["score"], 26 * ((2 + 4 + 4) * 3), "O4 card_scored先于xmult 780")

    # O5 retrigger 归出牌段：首张计分牌结算完立即同序复跑（红队定稿）
    s = mk([C(8, 0), C(8, 1)], jokers=["rg_hanging_chad"])
    r = play(s, [0, 1])
    eq(r["score"], 84, "O5 Chad (10+8×3+8)×2=84")
    eq(kinds(r["breakdown"]),
       [("hand", "pair"), ("card", 0), ("card", 0), ("card", 0), ("card", 1)],
       "O5 复跑紧跟首张、事件序 hand→card×3→card")
    eq(r["breakdown"][-1]["after"],
       {"chips": 42, "mult": 2, "bp": 10000, "score": 84},
       "O5 after 终值")

    # O6 held 类在 joker 段之后（Raised Fist 的 mult 不被 xmult 放大）
    s = mk([C(7, 0), C(7, 1), C(3, 2), C(5, 3), C(2, 0), C(12, 3), C(9, 1), C(4, 2)],
           jokers=["cav", "rg_raised_fist"])
    eq(play(s, [0, 1])["score"], 24 * (2 * 3 + 4), "O6 held最后 (2×3+4)×24=240")

    # O7 两个加法小丑按槽序进 breakdown
    s = mk(H_PAIR7, jokers=["joker4", "joker5"])
    r = play(s)
    eq(r["score"], 264, "O7 双小丑 24×11=264")
    eq(kinds(r["breakdown"])[-2:], [("joker", 0), ("joker", 1)], "O7 槽序 0→1")

    # O8 Splash：不满 5 张也计全部牌面筹码（J=10 面值）
    s = mk(H_HIGH)
    eq(play(s)["score"], 15, "O8 无Splash 高牌只计J 5+10=15")
    s = mk(H_HIGH, jokers=["rg_splash"])
    eq(play(s)["score"], 5 + 10 + 9 + 7 + 5 + 2, "O8 Splash 计全部 38")

    # O9 双乘倍率连乘
    s = mk(H_PAIR7, jokers=["cav", "cav2"])
    eq(play(s)["score"], 24 * 2 * 3 * 2, "O9 ×3×2=288")

    # O10 hands_left scaler：手数先扣再算分
    s = mk(H_PAIR7, jokers=["hl"])
    eq(play(s)["score"], (10 + 14 + 10 * 3) * 2, "O10 hands先扣 4→3 计30 (108)")

    # O11 money 类 chance 只进钱不动分（Business Card，无 trigger 也能跑）
    sd = _scan_seed(lambda x: RC.rand(x, "chance", 1, 0) % 2 == 0
                    and RC.rand(x, "chance", 1, 1) % 2 == 0)
    s = mk(H_PAIRJ, jokers=["rg_business_card"], seed=sd, money=10)
    eq(play(s)["score"], 60, "O11 chance不影响分 60")
    eq(s["money"], 14, "O11 只进钱 +4")

    # O12 face_first 只吃首个计分人头牌（Photograph）
    s = mk(H_PAIRJ, jokers=["rg_photograph"])
    eq(play(s)["score"], (10 + 10 + 10) * (2 * 2), "O12 Photograph 只首个×2 120")


# ================================================================
# 3. 机制位黄金向量（真实 jokers.json 为主，期望手算写死）
# ================================================================

def _need_file(tag):
    if FILE is None:
        skip(tag, "data/rogue_jokers.json 尚未产出")
        return True
    return False


def t_growth():
    if _need_file("growth 家族"):
        return
    # Square Joker（cards_eq:4）：恰好 4 张的手 +4，第二手才吃到
    s = mk([C(7, 0), C(7, 1), C(3, 2), C(9, 3)], jokers=["rg_square_joker"])
    eq(play(s, [0, 1, 2, 3])["score"], (10 + 7 + 7) * 2, "growth/square 第1手 48")
    rehand(s, [C(8, 0), C(8, 1), C(4, 2), C(6, 3)])
    eq(play(s, [0, 1, 2, 3])["score"], (10 + 8 + 8 + 4) * 2, "growth/square 第2手 60")

    # Runner（on:hand_contains cond:straight）：顺子后永久 +15
    s = mk(H_STRAIGHT, jokers=["rg_runner"])
    eq(play(s)["score"], (30 + 30) * 4, "growth/runner 第1手 240")
    rehand(s, H_PAIR7)
    eq(play(s)["score"], (10 + 14 + 15) * 2, "growth/runner 第2手 78")

    # Ride the Bus：连续不出人头 +1；出人头清零且当手不贡献
    s = mk(H_PAIR7, jokers=["rg_ride_the_bus"])
    eq(play(s)["score"], 24 * 2, "growth/bus 第1手 48")
    rehand(s, H_PAIR8)
    eq(play(s)["score"], 26 * 3, "growth/bus 第2手 +1 78")
    rehand(s, H_PAIRJ)
    eq(play(s)["score"], (10 + 10 + 10) * 2, "growth/bus 出人头清零当手0 60")
    eq(s["jokers"][0]["g"], [0], "growth/bus 计数已清零")

    # 双 Ride the Bus：同 id 两张实例计数独立（红队点名黄金向量）
    s = mk(H_PAIR7, jokers=["rg_ride_the_bus", "rg_ride_the_bus"])
    eq(play(s)["score"], 24 * 2, "growth/double-bus 第1手 48")
    rehand(s, H_PAIR8)
    eq(play(s)["score"], 26 * (2 + 1 + 1), "growth/double-bus 第2手 ×4 104")
    rehand(s, H_PAIRJ)
    eq(play(s)["score"], (10 + 10 + 10) * 2, "growth/double-bus 出人头双双清零 60")
    eq([j["uid"] for j in s["jokers"]], [1, 2], "growth/double-bus uid 独立")

    # Green Joker（growth 数组两项：+1/手 与 -1/弃，逐项计数）
    s = mk(H_PAIR7, jokers=["rg_green_joker"])
    eq(play(s)["score"], 24 * 2, "growth/green 第1手 48")
    eq(s["jokers"][0]["g"], [1, 0], "growth/green 项0 +1")
    rehand(s, H_PAIR8)
    eq(play(s)["score"], 26 * 3, "growth/green 第2手 +1 78")
    discard(s, [0])
    eq(s["jokers"][0]["g"], [2, -1], "growth/green 项1 -1")

    # Ice Cream（static +100 与 growth op:-5 分离；净值 clamp ≥ 0）
    s = mk(H_PAIR7, jokers=["rg_ice_cream"])
    eq(play(s)["score"], (24 + 100) * 2, "growth/decay icecream 第1手 248")
    rehand(s, H_PAIR8)
    eq(play(s)["score"], (26 + 95) * 2, "growth/decay icecream 第2手 242")

    # Popcorn（growth on:round_end op:-4；衰减从买入后的下一个关底起算）
    s = mk(H_PAIR7, jokers=["rg_popcorn"])
    eq(play(s)["score"], 24 * 22, "growth/decay popcorn 第1手 528")
    eq(s["jokers"][0]["g"], [0], "growth/decay popcorn 当手不衰减")
    force_shop(s)
    RC.shop_action(s, JCFG, "cashout")
    eq(s["jokers"][0]["g"], [-4], "growth/decay popcorn 关底 -4")
    # 衰到 0 为止、归零占槽不消失（红队 pin）
    for _ in range(6):
        force_shop(s)
        RC.shop_action(s, JCFG, "cashout")
    eq(s["jokers"][0]["g"], [-28], "growth/decay popcorn g 继续累减")
    eq(len(s["jokers"]), 1, "growth/decay 归零占槽不消失")

    # Supernova（scaler hand_type_plays）：当前手也计入
    s = mk(H_PAIR7, jokers=["rg_supernova"])
    eq(play(s)["score"], 24 * 3, "growth/supernova 第1次对子 72")
    rehand(s, H_PAIR8)
    eq(play(s)["score"], 26 * 4, "growth/supernova 第2次对子 104")


def t_destroy():
    if _need_file("destroy"):
        return
    hit = _scan_seed(lambda sd: RC.rand(sd, "destroy", 1, 0) % 6 == 0)
    miss = _scan_seed(lambda sd: RC.rand(sd, "destroy", 1, 0) % 6 != 0)
    for sd, want_n, tag in ((hit, 0, "自毁"), (miss, 1, "存活")):
        s = mk([C(7, 0)], jokers=["rg_gros_michel"], seed=sd)
        force_shop(s, JCFG)
        RC.shop_action(s, JCFG, "cashout")
        eq(len(s["jokers"]), want_n, "destroy Gros Michel 1/6 %s (seed=%d)" % (tag, sd))


def t_chance():
    if _need_file("chance"):
        return
    # 复跑不重掷（红队 pin）：Chad + Business Card，roll0 中、roll1 不中、
    # roll3 中——若复跑重掷了 roll 序会变成 +4
    sd = _scan_seed(lambda x: RC.rand(x, "chance", 1, 0) % 2 == 0
                    and RC.rand(x, "chance", 1, 1) % 2 == 1
                    and RC.rand(x, "chance", 1, 3) % 2 == 0)
    s = mk([C(11, 0), C(11, 1)], jokers=["rg_hanging_chad", "rg_business_card"],
           seed=sd, money=10)
    eq(play(s, [0, 1])["score"], (10 + 10 * 3 + 10) * 2, "chance 复跑不重掷 分100")
    eq(s["money"], 12, "chance 复跑不重掷 只掷2次 +$2")

    # chance on:"held" 关底一次（红队 pin），出牌阶段不进钱
    hit = _scan_seed(lambda x: RC.rand(x, "heldchance", 1, 1, 0) % 2 == 0
                     and RC.rand(x, "heldchance", 1, 1, 1) % 2 == 0)
    miss = _scan_seed(lambda x: RC.rand(x, "heldchance", 1, 1, 0) % 2 == 1
                      and RC.rand(x, "heldchance", 1, 1, 1) % 2 == 1)
    for sd, bonus in ((hit, 2), (miss, 0)):
        s = mk(H_QQ, jokers=["rg_reserved_parking"], seed=sd, money=10)
        play(s, [0, 1])
        eq(s["money"], 10, "chance/held 出牌阶段不进钱 (seed=%d)" % sd)
        s["hands"] = 0
        force_shop(s, JCFG)
        RC.shop_action(s, JCFG, "cashout")
        # 关底对手中两张 Q 各掷 1/2 → +$2；利息/奖励随后
        eq(s["money"], 10 + bonus + min((10 + bonus) // 5, 5) + 3,
           "chance/held 关底一次 +$%d (seed=%d)" % (bonus, sd))


def t_target():
    if _need_file("target"):
        return
    # To Do List：目标每关由 seed 换；打中 +$4
    seed_pair = _scan_seed(lambda sd: RC.rand(sd, "target", 1, 0) % 9 == 1)
    seed_high = _scan_seed(lambda sd: RC.rand(sd, "target", 1, 0) % 9 == 0)
    s = mk(H_PAIR7, deck=H_HIGH, jokers=["rg_to_do_list"], seed=seed_pair, money=10)
    play(s)
    eq(s["money"], 14, "target/todolist 打中 +$4 (seed=%d)" % seed_pair)
    s = mk(H_PAIR7, deck=H_HIGH, jokers=["rg_to_do_list"], seed=seed_high, money=10)
    play(s)
    eq(s["money"], 10, "target/todolist 未打中不加钱 (seed=%d)" % seed_high)
    s2 = mk(H_PAIR7, jokers=["rg_to_do_list"], seed=seed_pair)
    eq(RC.current_target(s2, JCFG["rg_to_do_list"]),
       RC.current_target(s2, JCFG["rg_to_do_list"]), "target 同关重复取值一致")

    # Mail-In Rebate：弃掉指定点数每张 +$5
    seed_r5 = _scan_seed(lambda sd: RC.rand(sd, "target", 1, 0) % 13 == 3)
    s = mk([C(5, 0), C(5, 1), C(7, 2), C(9, 3), C(2, 0)],
           deck=[C(3, 1), C(4, 2), C(6, 0)], jokers=["rg_mail_in_rebate"],
           seed=seed_r5, money=10)
    discard(s, [0, 1])
    eq(s["money"], 20, "target/mailin 弃两张目标点数 +$10 (seed=%d)" % seed_r5)
    eq(len(s["hand"]), 8, "target/mailin 弃后补手牌（补到手牌上限 8）")
    eq(s["discards"], 2, "target/mailin 弃牌次数 -1")


def t_random():
    if _need_file("random"):
        return
    seed17 = _scan_seed(lambda sd: RC.rand(sd, "misprint", 1, 0) % 24 == 17)
    s = mk(H_PAIR7, jokers=["rg_misprint"], seed=seed17)
    eq(play(s)["score"], 24 * (2 + 17), "random/misprint 闭区间抽中17 456 (seed=%d)" % seed17)
    seed0 = _scan_seed(lambda sd: RC.rand(sd, "misprint", 1, 0) % 24 == 0)
    s = mk(H_PAIR7, jokers=["rg_misprint"], seed=seed0)
    eq(play(s)["score"], 24 * 2, "random/misprint 抽中0 48 (seed=%d)" % seed0)


def t_score_all():
    if _need_file("score_all"):
        return
    s = mk(H_HIGH)
    eq(play(s)["score"], 15, "score_all 关闭 15")
    s = mk(H_HIGH, jokers=["rg_splash"])
    eq(play(s)["score"], 38, "score_all Splash 38")


def t_free_rerolls():
    if _need_file("free_rerolls"):
        return
    s = mk([C(7, 0)], jokers=["rg_chaos_the_clown"], money=10)
    force_shop(s, JCFG)
    s["money"] = 10                       # 结账后固定本金（重掷测试只关心扣钱）
    eq(s["freeRerolls"], 1, "free_rerolls 进店带 1 次免费")
    RC.shop_action(s, JCFG, "reroll")
    eq((s["money"], s["rerollCost"], s["freeRerolls"]), (10, 5, 0),
       "free_rerolls 免费重掷不推高 rerollCost（红队 pin）")
    RC.shop_action(s, JCFG, "reroll")
    eq((s["money"], s["rerollCost"]), (5, 6), "free_rerolls 第2次 $5、价格 +1")
    s = mk([C(7, 0)], money=10)
    force_shop(s, JCFG)
    s["money"] = 10
    RC.shop_action(s, JCFG, "reroll")
    eq((s["money"], s["rerollCost"]), (5, 6), "free_rerolls 无卡首掷 $5")
    s["jokers"] = [{"uid": 9, "id": "rg_chaos_the_clown", "g": []}]
    force_shop(s, JCFG)
    eq(s["freeRerolls"], 1, "free_rerolls 换店重置")


def t_mod():
    if _need_file("mod"):
        return
    s = mk([C(7, 0)], jokers=["rg_juggler"])
    eq(RC.effective_hand_size(s, JCFG), 9, "mod/juggler 手牌上限 +1")
    s = mk([C(7, 0)], jokers=["rg_drunkard"])
    eq(RC.effective_discards(s, JCFG), 4, "mod/drunkard 弃牌 +1")
    s = mk([C(7, 0)], jokers=["rg_drunkard"], deck=[C(2, 0)] * 20)
    force_shop(s, JCFG)
    RC.shop_action(s, JCFG, "cashout")
    eq(s["discards"], 4, "mod/drunkard 过关后仍是 4")
    s = mk([C(7, 0), C(7, 1), C(3, 2), C(5, 3), C(9, 0), C(2, 1), C(4, 2), C(6, 0)],
           deck=[C(8, 1), C(10, 2)], jokers=["rg_juggler"])
    discard(s, [0])
    eq(len(s["hand"]), 9, "mod/juggler 弃后补到 9 张")


def t_held_family():
    if _need_file("held"):
        return
    # Raised Fist：手中最小点数 r ×2（同点取最左；A=14 → +28）
    s = mk([C(7, 0), C(7, 1), C(2, 3), C(2, 2), C(9, 1), C(5, 2), C(12, 0), C(3, 1)],
           jokers=["rg_raised_fist"])
    r = play(s, [0, 1])
    eq(r["score"], 24 * (2 + 4), "held/raised_fist 最小2 ×2=+4 144")
    eq(r["breakdown"][-1]["ref"], 2, "held/raised_fist 同点取最左 ref=2")
    # A 要成为"最小"只能让手持全是 A（A=14 → +28，红队 pin）
    s = mk([C(7, 0), C(7, 1), C(14, 3), C(14, 1), C(14, 2), C(14, 0), C(14, 1), C(14, 2)],
           jokers=["rg_raised_fist"])
    eq(play(s, [0, 1])["score"], 24 * (2 + 28), "held/raised_fist A=14 → +28 720")
    s = mk([C(7, 0), C(7, 1)], jokers=["rg_raised_fist"])
    eq(play(s, [0, 1])["score"], 48, "held/raised_fist 无手持牌不触发 48")
    # Shoot the Moon：手中每张 Q +13
    s = mk(H_QQ, jokers=["rg_shoot_the_moon"])
    eq(play(s, [0, 1])["score"], 24 * (2 + 13 + 13), "held/moon 两张Q +26 672")

    # Chad 连带 card_scored 小丑同序复跑（红队定稿：出牌段）
    s = mk([C(8, 0), C(8, 1)], jokers=["rg_hanging_chad", "rg_even_steven"])
    r = play(s, [0, 1])
    eq(r["score"], 42 * 18, "held/retrigger 连带 even_steven 复跑 756")
    eq(kinds(r["breakdown"]),
       [("hand", "pair"), ("card", 0), ("joker", 1), ("card", 0), ("joker", 1),
        ("card", 0), ("joker", 1), ("card", 1), ("joker", 1)],
       "held/retrigger 复跑序：牌→丑→牌→丑→牌→丑→牌→丑")
    # Chad + Photograph：face_first 复跑照样吃 ×2
    s = mk([C(11, 0), C(11, 1)], jokers=["rg_hanging_chad", "rg_photograph"])
    r = play(s, [0, 1])
    eq(r["score"], (10 + 10 * 3 + 10) * 16, "held/retrigger photograph ×2×2×2 800")


def t_scalers():
    if _need_file("scaler"):
        return
    s = mk(H_PAIR7, jokers=["rg_banner"])
    eq(play(s)["score"], (10 + 14 + 90) * 2, "scaler/banner 3弃 ×30 228")
    s = mk(H_PAIR7, jokers=["rg_mystic_summit"], discards=0)
    eq(play(s)["score"], 24 * 17, "scaler/mystic static discards_zero 408")
    s = mk(H_PAIR7, jokers=["rg_mystic_summit"], discards=1)
    eq(play(s)["score"], 48, "scaler/mystic 未弃尽不触发 48")
    s = mk(H_PAIR7, jokers=["rg_blue_joker"], deck=[C(2, 0)] * 20)
    eq(play(s)["score"], (10 + 14 + 40) * 2, "scaler/blue 20张每张+2 = +40 128（审计修正：Balatro 原值无 div）")
    s = mk(H_PAIR7, jokers=["joker4", "joker5", "rg_abstract"])
    eq(play(s)["score"], 24 * (2 + 4 + 5 + 9), "scaler/abstract 3丑(含自身) ×3 480")
    s = mk(H_PAIR7, jokers=["moneys"], money=12)
    eq(play(s)["score"], (10 + 14 + 2) * 2, "scaler/money $12→+2 52")


# ================================================================
# 4. 附录 A 数值抽查（真实 jokers.json，28 张精确分）
# ================================================================

def t_appendix_a():
    if _need_file("appendixA 抽查"):
        return
    v = [
        (H_TRIPS, "rg_joker", all5(), {}, (30 + 21) * 7, "Joker +4倍率 357"),
        ([C(7, 3), C(7, 1), C(3, 3), C(5, 3), C(9, 0)], "rg_greedy", all5(), {},
         24 * 5, "Greedy ♦+3（仅7♦计分）120"),
        ([C(7, 3), C(7, 1), C(3, 3), C(5, 3), C(9, 0)], "rg_lusty", all5(), {},
         24 * 5, "Lusty ♥+3 120"),
        (H_PAIR7, "rg_wrathful", all5(), {}, 24 * 5, "Wrathful ♠+3 120"),
        ([C(7, 2), C(7, 1), C(3, 0), C(5, 3), C(9, 2)], "rg_gluttonous", all5(), {},
         24 * 5, "Gluttonous ♣+3 120"),
        (H_PAIR7, "rg_jolly", all5(), {}, 24 * 10, "Jolly 对子 +8倍率 240"),
        (H_TRIPS, "rg_zany", all5(), {}, 51 * 15, "Zany 三条 +12倍率 765"),
        (H_TWOPAIR, "rg_mad", all5(), {}, 40 * 12, "Mad 两对 +10倍率 480"),
        (H_STRAIGHT, "rg_crazy", all5(), {}, 60 * 16, "Crazy 顺子 +12倍率 960"),
        (H_FLUSH, "rg_droll", all5(), {}, 65 * 14, "Droll 同花 +10倍率 910"),
        (H_PAIR7, "rg_sly", all5(), {}, (24 + 50) * 2, "Sly 对子 +50筹码 148"),
        (H_TRIPS, "rg_wily", all5(), {}, (51 + 100) * 3, "Wily 三条 +100筹码 453"),
        (H_TWOPAIR, "rg_clever", all5(), {}, (40 + 80) * 2, "Clever 两对 +80筹码 240"),
        (H_STRAIGHT, "rg_devious", all5(), {}, (60 + 100) * 4, "Devious 顺子 +100筹码 640"),
        (H_FLUSH, "rg_crafty", all5(), {}, (65 + 80) * 4, "Crafty 同花 +80筹码 580"),
        ([C(7, 0), C(7, 1)], "rg_half", [0, 1], {}, 24 * 22, "Half Joker ≤3张 +20倍率 528"),
        (H_PAIRJ, "rg_scary_face", all5(), {}, (10 + 20 + 60) * 2, "Scary Face 人头 +30筹码 180"),
        (H_PAIR7, "rg_odd_todd", all5(), {}, (10 + 14 + 62) * 2, "Odd Todd 奇数 +31筹码 172"),
        (H_PAIRA, "rg_scholar", all5(), {}, (10 + 22 + 40) * 10, "Scholar A +20筹码+4倍率 720"),
        (H_PAIR10, "rg_walkie_talkie", all5(), {}, 50 * 10, "Walkie Talkie 10 +10筹码+4倍率 500"),
        (H_PAIRJ, "rg_smiley_face", all5(), {}, 30 * 12, "Smiley Face 人头 +5倍率 360"),
        (H_PAIR7, "rg_gros_michel", all5(), {}, 24 * 17, "Gros Michel +15倍率 408"),
        (H_PAIR7, "rg_cavendish", all5(), {}, 24 * 6, "Cavendish ×3 144"),
        (H_PAIR8, "rg_even_steven", all5(), {}, 26 * 10, "Even Steven 偶数 +4倍率 260"),
        (H_PAIRJ, "rg_photograph", all5(), {}, 120, "Photograph face_first ×2 120"),
        ([C(8, 0), C(8, 1)], "rg_hanging_chad", [0, 1], {}, 84, "Hanging Chad 复跑×2 84"),
        (H_QQ, "rg_shoot_the_moon", [0, 1], {}, 24 * 28, "Shoot the Moon 双Q 672"),
        ([C(7, 0), C(7, 1), C(3, 2), C(5, 3), C(2, 0)], "rg_raised_fist", [0, 1], {},
         24 * 6, "Raised Fist 最小2 ×2 240"),
    ]
    for hand, j, cards, over, want, tag in v:
        s = mk(hand, jokers=[j], jcfg=JCFG, **over)
        eq(play(s, cards, jcfg=JCFG)["score"], want, "appendixA %s" % tag)


# ================================================================
# 5. 洗牌 / 商店 / 经济 / 无尽层 / 流程
# ================================================================

def t_shuffle():
    d1 = RC.shuffle_deck(42, 1)
    d2 = RC.shuffle_deck(42, 1)
    eq(d1, d2, "shuffle 同 seed 同 extra 同序")
    eq(len(d1), 52, "shuffle 52 张")
    eq(sorted((c["r"], c["s"]) for c in d1),
       [(r, s) for r in range(2, 15) for s in range(4)], "shuffle 全副无重无漏")
    rec("shuffle 异 extra 异序", RC.shuffle_deck(42, 2) != d1)
    rec("shuffle 异 seed 异序", RC.shuffle_deck(43, 1) != d1)
    # P7-3.5：出牌/弃牌进弃牌堆（不立刻回堆），牌堆抽空才洗回
    s = RC.new_session(42, "t", {})
    c0 = dict(s["hand"][0])
    deck_before = len(s["deck"])
    RC.discard_cards(s, {}, [0])
    eq(s["discardPile"][-1], c0, "shuffle 弃牌进弃牌堆")
    eq(c0 in s["deck"], False, "shuffle 弃牌不立刻回堆")
    eq(len(s["deck"]), deck_before - 1, "shuffle 弃牌后牌堆净减 1（补牌从牌堆抽）")
    played = [dict(s["hand"][0]), dict(s["hand"][1])]
    RC.play_hand(s, {}, [0, 1])
    eq(s["discardPile"][-2:], played, "shuffle 出牌进弃牌堆")
    # 洗回：把牌堆打到不足一手 → 弃牌堆洗回、确定性
    s2 = RC.new_session(42, "t", {})
    for _ in range(3):                       # 3 次弃牌用光（不越界）
        if s2["phase"] != "blind" or s2["discards"] <= 0:
            break
        RC.discard_cards(s2, {}, [0])
    # 直接清空牌堆与手牌模拟抽空（保留弃牌堆 3 张），触发洗回
    pile_n = len(s2.get("discardPile") or [])
    s2["deck"] = []
    s2["hand"] = []
    RC._deal(s2, {})
    eq(s2["reshuffleNo"], 1, "shuffle 抽空洗回一次")
    eq(s2["discardPile"], [], "shuffle 洗回后弃牌堆清空")
    eq(len(s2["hand"]), pile_n, "shuffle 洗回后把弃牌堆的牌全部摸上来")
    eq(sorted((c["r"], c["s"]) for c in s2["hand"]),
       sorted((c["r"], c["s"]) for c in
              [{"r": 14, "s": 2}, {"r": 7, "s": 0}, {"r": 12, "s": 0}]),
       "shuffle 洗回后牌集合 = 原弃牌堆多重集")
    # 洗回确定性：同 seed 同洗回序号同序
    def _reshuffle_seq(seed):
        t = RC.new_session(seed, "t", {})
        t["deck"] = []
        t["discardPile"] = [{"r": 2, "s": 0}, {"r": 3, "s": 1}, {"r": 4, "s": 2},
                            {"r": 5, "s": 3}, {"r": 6, "s": 0}, {"r": 7, "s": 1},
                            {"r": 8, "s": 2}, {"r": 9, "s": 3}]
        RC._deal(t, {})
        return [(c["r"], c["s"]) for c in t["hand"]]
    eq(_reshuffle_seq(7), _reshuffle_seq(7), "shuffle 洗回同 seed 同序")
    eq(_reshuffle_seq(7) != _reshuffle_seq(8), True, "shuffle 洗回异 seed 异序")


def t_reorder():
    """P7-3.6：小丑槽排序——槽序影响总分（乘区位置）、校验、growth 随实例移动。"""
    # 乘区位置影响总分：Jolly +8 与 Cavendish ×3 的先后（两者都在小丑段触发；
    # 注意 Photograph 是 card_scored 段触发、与槽序无关，不能用来测这个）
    H = [C(11, 0), C(11, 1)]                      # JJ 对子：chips 10+11+11=30, mult 2
    a = mk(H, jokers=["rg_jolly", "rg_cavendish"])
    sa = play(a)["score"]
    b = mk(H, jokers=["rg_cavendish", "rg_jolly"])
    sb = play(b)["score"]
    eq(sa, 30 * 30, "reorder 加算先：(2+8)×3=30 → 900")
    eq(sb, 30 * 14, "reorder 乘区先：2×3+8=14 → 420")
    rec("reorder 槽序影响总分", sa != sb)
    # 移动：交换两个槽位后 uid 顺序变化、集合不变
    s = mk(H, jokers=["rg_photograph", "rg_jolly"])
    uids = [j["uid"] for j in s["jokers"]]
    RC.reorder_joker(s, 0, 1)
    eq([j["uid"] for j in s["jokers"]], [uids[1], uids[0]], "reorder 交换 uid 顺序")
    eq(sorted(j["uid"] for j in s["jokers"]), sorted(uids), "reorder 集合不变")
    # 越界/非整数拒绝
    for bad in ((0, 5), (-1, 0), ("x", 0)):
        try:
            RC.reorder_joker(mk(H, jokers=["rg_jolly"]), bad[0], bad[1])
            rec("reorder 拒绝 %r" % (bad,), False, "未抛错")
        except ValueError:
            rec("reorder 拒绝 %r" % (bad,), True)
    # growth 计数器随实例移动
    g = mk(H, jokers=["rg_ride_the_bus", "rg_jolly"])
    g["jokers"][0]["g"] = [7]
    RC.reorder_joker(g, 0, 1)
    eq(g["jokers"][1]["id"], "rg_ride_the_bus", "reorder growth 卡随实例移动")
    eq(g["jokers"][1]["g"], [7], "reorder growth 计数保留")

    slots = [{"id": "rg_ride_the_bus", "ed": "negative", "g": [i]} for i in range(20)]
    s = mk(H, jokers=slots)
    order = [20, *range(2, 20), 1]
    RC.reorder_jokers(s, order)
    eq([j["uid"] for j in s["jokers"]], order, "reorder 批量移动 20 张同名负片")
    eq([j["g"][0] for j in s["jokers"]], [uid - 1 for uid in order], "reorder 批量移动保留实例成长")
    for invalid in (order[:-1], order[:-1] + [20], order[:-1] + [21], order[:-1] + [True]):
        try:
            RC.reorder_jokers(s, invalid)
        except ValueError:
            eq([j["uid"] for j in s["jokers"]], order, "reorder 无效批量顺序不修改牌局")
        else:
            rec("reorder 拒绝无效批量顺序", False, str(invalid))


def t_shop():
    s1 = RC.new_session(99, "a", CFG)
    s2 = RC.new_session(99, "b", CFG)
    for s in (s1, s2):
        force_shop(s, CFG)
    eq(s1["shopJokers"], s2["shopJokers"], "shop 同 seed 同商店")
    p1 = list(s1["shopJokers"])
    s1["money"] = 20
    RC.shop_action(s1, CFG, "reroll")
    rec("shop 重掷换候选", s1["shopJokers"] != p1)
    s2["shopNo"] += 1
    s2["shopJokers"] = RC._shop_pair(s2, CFG)
    eq(s1["shopJokers"], s2["shopJokers"], "shop 重掷后仍确定")
    eq((s1["rerollCost"], s1["money"]), (6, 15), "shop 重掷 $5 起、+$1")
    # 升级牌型：$6 起、每级 +$2、+10筹码+1倍率
    s = mk([C(7, 0)], money=20)
    force_shop(s, CFG)
    s["money"] = 20                       # 结账后固定本金（升级扣 $6 → 14）
    eq(RC.shop_view(s, CFG)["upgradeCost"]["pair"], 6, "shop 升级首级 $6")
    RC.shop_action(s, CFG, "upgrade", "pair")
    eq((s["handLevels"]["pair"], s["money"]), ({"chips": 20, "mult": 3}, 14),
       "shop 升级 pair +10/+1 扣 $6")
    eq(RC.shop_view(s, CFG)["upgradeCost"]["pair"], 8, "shop 升级次级 $8")
    s["phase"] = "blind"
    s["hand"] = [C(7, 0), C(7, 1)]
    eq(play(s, [0, 1])["score"], (20 + 14) * 3, "shop 升级后打对子用现值 102")
    # 买小丑：扣钱、进槽（带 uid/g）、在售移除
    s = mk([C(7, 0)], money=6)
    force_shop(s, CFG)
    s["money"] = 6                        # force_shop 走真实结账，测试意图固定本金
    jid = s["shopJokers"][0]
    cost = CFG[jid].get("cost", 2)
    RC.shop_action(s, CFG, "buy", jid)
    eq([j["id"] for j in s["jokers"]], [jid], "shop buy 进槽")
    eq(s["jokers"][0]["uid"], 1, "shop buy 分配 uid")
    eq(s["money"], 6 - cost, "shop buy 扣钱")
    rec("shop buy 移出在售", jid not in s["shopJokers"])
    # 非法拒绝
    for exc_case, kw in (("槽满", dict(jokers=["a", "b", "c", "d", "e"], money=99)),
                         ("钱不够", dict(money=0))):
        s2_ = mk([C(7, 0)], **kw)
        force_shop(s2_, CFG)
        s2_["money"] = kw.get("money", 0)   # 同上：结账后固定回测试意图本金
        try:
            RC.shop_action(s2_, CFG, "buy", s2_["shopJokers"][0])
            rec("shop buy %s 拒绝" % exc_case, False, "未抛错")
        except ValueError:
            rec("shop buy %s 拒绝" % exc_case, True)


def t_economy():
    eq(RC.START_MONEY, 4, "economy 起始 $4")
    for money, hands, blind_no, want in ((100, 0, 0, 3 + 0 + 5),
                                         (24, 0, 1, 4 + 0 + 4),
                                         (4, 2, 2, 5 + 2 + 0)):
        s = mk([C(7, 0)], money=money, hands=hands, blindNo=blind_no)
        force_shop(s, CFG)
        eq(RC.shop_view(s, CFG)["gain"]["total"], want,
           "economy 入账 m=%d h=%d bn=%d → $%d" % (money, hands, blind_no, want))
    # 完整兑现流：round_end 钱 → 利息 → 奖励 → 推进
    s = mk([C(7, 0)], jokers=["rg_golden_joker"], money=10, hands=0)
    force_shop(s, JCFG)
    RC.shop_action(s, JCFG, "cashout")
    eq(s["money"], 19, "economy golden 过关 $4 计入后利息 19")
    eq((s["ante"], s["blindNo"]), (1, 1), "economy 推进到大盲注")
    eq((s["hands"], s["roundScore"], s["discardsUsed"]), (4, 0, 0), "economy 新关重置")
    # Delayed Gratification：本关没用过弃牌 → 每剩 1 次弃 +$2（红队定稿 desc）
    s = mk([C(7, 0)], jokers=["rg_delayed_gratification"], money=10, hands=0,
           discards=3, discardsUsed=0)
    force_shop(s, JCFG)
    RC.shop_action(s, JCFG, "cashout")
    eq(s["money"], 22, "economy delayed 每剩弃 +$2×3 22")
    s = mk([C(7, 0)], jokers=["rg_delayed_gratification"], money=10, hands=0,
           discards=2, discardsUsed=1)
    force_shop(s, JCFG)
    RC.shop_action(s, JCFG, "cashout")
    eq(s["money"], 10 + 2 + 3, "economy delayed 用过弃牌不发（仅利息+奖励）15")
    # Faceless：单次弃牌动作内 3 张人头 → 关底 $5（红队 pin：单次口径）
    s = mk(H_3FACES, jokers=["rg_faceless"], money=10, hands=0)
    discard(s, [0, 1, 2])
    eq(s["maxDiscardFaces"], 3, "economy/faceless 单次人头计数")
    force_shop(s, JCFG)
    RC.shop_action(s, JCFG, "cashout")
    eq(s["money"], 21, "economy/faceless 一次弃3人头 +$5 21")
    s = mk(H_3FACES, jokers=["rg_faceless"], money=10, hands=0)
    discard(s, [0])            # 分三次弃，每次 1 张人头
    discard(s, [0])
    discard(s, [0])
    eq(s["maxDiscardFaces"], 1, "economy/faceless 分次弃不累计")
    force_shop(s, JCFG)
    RC.shop_action(s, JCFG, "cashout")
    eq(s["money"], 15, "economy/faceless 非单次不触发 15")


def t_shop_settle():
    """2026-11-14 经济流重构：领钱再开商店 + 商店卖小丑（用户报障两个修复）。"""
    # 进店钱已到账：利息按结账时手上钱计、明细四件落 shop_view.gain
    s = mk([C(7, 0)], money=10, hands=2, blindNo=0)
    force_shop(s, CFG)
    eq(s["money"], 17, "settle 进店钱已含本关入账（10+3+2+2=17）")
    eq(RC.shop_view(s, CFG)["gain"],
       {"base": 3, "hands": 2, "interest": 2, "ccTypeReward": 0, "total": 7},
       "settle gain 明细四件 + CC2 专型奖位（无合约恒 0）")
    # sell：uid 定位、半价向下最低 $1、卖后离槽、重复卖拒绝
    s = mk([C(7, 0)], money=10)
    force_shop(s, CFG)
    s["money"] = 10
    jid = s["shopJokers"][0]
    cost = CFG[jid].get("cost", 2)
    RC.shop_action(s, CFG, "buy", jid)
    uid = s["jokers"][0]["uid"]
    m0 = s["money"]
    RC.shop_action(s, CFG, "sell", uid)
    eq(len(s["jokers"]), 0, "sell 卖后离槽")
    eq(s["money"], m0 + max(1, cost // 2), "sell 卖价=买入价半价向下最低1")
    try:
        RC.shop_action(s, CFG, "sell", uid)
        rec("sell 重复卖拒绝", False, "未抛错")
    except ValueError:
        rec("sell 重复卖拒绝", True)
    # next：推进盲注且不再发钱（钱在进店时已结）
    m1 = s["money"]
    RC.shop_action(s, CFG, "next")
    eq((s["phase"], s["blindNo"]), ("blind", 1), "next 推进大盲注")
    eq(s["money"], m1, "next 不发钱（进店时已结）")


def t_endless():
    eq([RC.blind_req(a, b) for a in (1, 2, 3) for b in (0, 1, 2)],
       [240, 360, 480, 640, 960, 1280, 1600, 2400, 3200], "endless 三章 9 关（BLIND_MULT=0.8 档，附录 C.2）")
    eq([RC.blind_req(4, b) for b in (0, 1, 2)], [4000, 6000, 8000],
       "B8 主局第4章（Balatro A4 真实表 ×0.8）")
    eq([RC.blind_req(a, 0) for a in (5, 6, 7, 8)], [8800, 16000, 28000, 40000],
       "B8 主局 5~8 章小盲（Balatro A5-A8 真实表 ×0.8）")
    eq(RC.blind_req(5, 1), 13200, "B8 第5章大盲 = 16500×0.8（0.8 档）")
    eq(RC.blind_req(8, 2), 80000, "B8 主局末章 Boss = 100000×0.8（终局位）")
    eq(RC.blind_req(9, 0), 88000, "v4 无尽层 Ante 9 小盲 = 原版公式 110000×0.8（2.5× 旧口径废弃）")
    s = RC.new_session(7, "t", {})
    for _ in range(9):
        s["phase"] = "shop"
        RC._open_shop(s, {})
        RC.shop_action(s, {}, "cashout")
    eq((s["ante"], s["endless"], s["blindIndex"], s["blindReq"]),
       (4, False, 10, 4000), "B8 第 9 关打穿仍在主局（Ante 4，不再立刻进无尽）")
    for _ in range(12):
        s["phase"] = "shop"
        RC._open_shop(s, {})
        RC.shop_action(s, {}, "cashout")
    eq((s["ante"], s["endless"], s["blindIndex"], s["blindReq"]),
       (8, False, 22, 40000), "B8 主局 Ante 8 小盲（blindIndex 22，仍未无尽）")
    for _ in range(2):
        s["phase"] = "shop"
        RC._open_shop(s, {})
        RC.shop_action(s, {}, "cashout")
    eq((s["ante"], s["blindNo"], s["endless"]), (8, 2, False),
       "B8 Ante 8 Boss 关仍在主局（endless=False；终局词条在 B8 组用真实文件测）")
    for _ in range(1):
        s["phase"] = "shop"
        RC._open_shop(s, {})
        RC.shop_action(s, {}, "cashout")
    eq((s["ante"], s["endless"], s["blindIndex"], s["blindReq"]),
       (9, True, 25, 88000), "B8 Ante 8 Boss 打穿后 cashout 进无尽层（Ante 9 起，v4 原版曲线）")
    eq(s["depth"], 25, "endless depth=最深盲注序号")


def t_flow():
    s = RC.new_session(2024, "t", CFG)
    eq((s["phase"], s["money"], s["hands"], s["discards"]), ("blind", 4, 4, 3),
       "flow 开局状态")
    cleared = False
    r = None
    for _ in range(4):
        r = play(s, [0, 1, 2, 3, 4])
        if r["blindCleared"]:
            cleared = True
            break
    eq(cleared, bool(r and r["blindCleared"]), "flow blindCleared 一致")
    if cleared:
        eq(s["phase"], "shop", "flow 击破进商店")
        out = RC.shop_action(s, CFG, "cashout")
        rec("flow 兑现回包带 shop 与否合理", ("shop" in out) == (s["phase"] == "shop"))
        eq(s["phase"], "blind", "flow 兑现后进下一关")
    for bad_cards, tag in (([], "空出牌"), ([0, 1, 2, 3, 4, 5], "超5张")):
        try:
            RC.play_hand(s, CFG, bad_cards)
            rec("flow %s拒绝" % tag, False, "未抛错")
        except ValueError:
            rec("flow %s拒绝" % tag, True)
    s2 = mk([C(7, 0)])
    s2["phase"] = "shop"
    try:
        RC.play_hand(s2, CFG, [0])
        rec("flow 商店阶段出牌拒绝", False, "未抛错")
    except ValueError:
        rec("flow 商店阶段出牌拒绝", True)
    s3 = mk(H_PAIR7, hands=1, blindReq=10 ** 9)
    r = play(s3)
    eq((s3["phase"], s3["over"], r["over"]), ("over", True, True), "flow 手尽 over")
    # 会话 JSON 可序列化（P2 要塞 state.json）
    import json as _json
    try:
        _json.dumps(s3)
        rec("flow 会话可 JSON 化", True)
    except (TypeError, ValueError) as e:
        rec("flow 会话可 JSON 化", False, str(e))


# ================================================================
# 6.5 P7-2 Boss 词条（合成池不受 data 文件影响；真实文件在 6.7 校验）
# ================================================================

BOSS_EFF = {"the_eye": "eye", "the_mouth": "mouth", "the_psychic": "psychic",
            "the_arm": "arm", "the_flint": "flint", "the_water": "water",
            "the_manacle": "manacle", "the_wall": "hp", "the_needle": "hp",
            "the_tooth": "tooth", "the_goad": "debuff_suit",
            "the_head": "debuff_suit", "the_plant": "debuff_face"}
BOSS_PARAM = {"the_wall": {"hp_mult": 4}, "the_needle": {"hp_mult": 1, "hands": 1},
              "the_goad": {"suit": 0}, "the_head": {"suit": 1},
              "the_plant": {"min_ante": 4}}
BOS = {k: {"id": k, "name": k, "effect": v, "param": dict(BOSS_PARAM.get(k, {}))}
       for k, v in BOSS_EFF.items()}
# B8（2026-11-17）：data/rogue_bosses.json 全量 28 条的文件口径（合成池 BOS 仍是
# 上面 13 条旧词条，机制测试用不受文件影响）。effect/param 与 wiki 原表逐字对齐，
# showdown = 终局 Boss 标记（Ante 8 与无尽层每 8 章的 Boss 池）。v4（2026-11-18）
# 追加无尽专属 the_hydra（phases，29 条；引擎词表新增 phases，见 rogue_core）。
FILE_BOSS_EFF = dict(BOSS_EFF)
FILE_BOSS_EFF.update({
    "the_hook": "hook", "the_ox": "ox", "the_house": "facedown",
    "the_wheel": "facedown", "the_club": "debuff_suit", "the_fish": "facedown",
    "the_window": "debuff_suit", "the_serpent": "serpent", "the_pillar": "pillar",
    "the_mark": "facedown",
    "amber_acorn": "acorn", "verdant_leaf": "leaf", "violet_vessel": "hp",
    "crimson_heart": "crimson", "cerulean_bell": "bell",
    "the_hydra": "phases"})
FILE_BOSS_PARAM = dict(BOSS_PARAM)
FILE_BOSS_PARAM.update({
    "the_hook": {}, "the_ox": {"min_ante": 6},
    "the_house": {"fd": "first", "min_ante": 2},
    "the_wall": {"hp_mult": 4, "min_ante": 2},
    "the_wheel": {"fd": "chance", "denom": 7, "min_ante": 2},
    "the_arm": {"min_ante": 2}, "the_club": {"suit": 2},
    "the_fish": {"fd": "after_play", "min_ante": 2},
    "the_water": {"min_ante": 2}, "the_window": {"suit": 3},
    "the_eye": {"min_ante": 3}, "the_mouth": {"min_ante": 2},
    "the_serpent": {"min_ante": 5}, "the_pillar": {},
    "the_needle": {"hp_mult": 1, "hands": 1, "min_ante": 2},
    "the_tooth": {"min_ante": 3}, "the_flint": {"min_ante": 2},
    "the_mark": {"fd": "face", "min_ante": 2},
    "amber_acorn": {"reward": 8}, "verdant_leaf": {"reward": 8},
    "violet_vessel": {"hp_mult": 6, "reward": 8},
    "crimson_heart": {"reward": 8}, "cerulean_bell": {"reward": 8},
    "the_hydra": {"n": 3, "min_ante": 9}})
SHOWDOWN_IDS = {"amber_acorn", "verdant_leaf", "violet_vessel",
                "crimson_heart", "cerulean_bell"}


def raises_ve(fn, *a, **kw):
    """调用并捕获 ValueError：返回错误文案（未抛错返回 None）。"""
    try:
        fn(*a, **kw)
        return None
    except ValueError as e:
        return str(e)


def t_bosses():
    pool = sorted(BOS)
    # 抽取：seed 派生确定性 + exhaustion（同一词条不重复直到池轮完）
    a = RC.new_session(99, "t", {}, bcfg=BOS)
    a["blindIndex"] = 3
    b = RC.new_session(99, "t", {}, bcfg=BOS)
    b["blindIndex"] = 3
    eq(RC._pick_boss(a), RC._pick_boss(b), "boss 抽取确定性（同 seed 同状态同结果）")
    s = RC.new_session(7, "t", {}, bcfg=BOS)
    s["ante"] = 4                    # P8：The Plant 最低 Ante 4，全池在 Ante4 才齐
    s["bossSeen"] = []               # 2026-11-16：新局开场已预告一次（进了 bossSeen），
                                     # 这里从空 beginning 测 exhaustion，先清掉
    picks = []
    for k in range(len(pool) + 1):
        s["blindIndex"] = 3 + k
        picks.append(RC._pick_boss(s))
    eq(len(set(picks[:len(pool)])), len(pool),
       "boss exhaustion 前 %d 抽全异（池 %d 个）" % (len(pool), len(pool)))
    eq(len(s["bossSeen"]), 1, "boss exhaustion 池轮完清空重抽")
    rec("boss exhaustion 第 %d 抽开新一轮" % (len(pool) + 1),
        picks[len(pool)] in picks[:len(pool)])
    eq(RC.new_session(7, "t", {}).get("bossDefs"), {}, "boss 无 bcfg 池空（旧调用兼容）")

    # 只挂 Boss 关：开局与推进到小盲/大盲都无词条
    s = RC.new_session(7, "t", {}, bcfg=BOS)
    eq(s["boss"], "", "boss 开局小盲无词条")
    s["phase"] = "shop"
    RC._open_shop(s, {})
    RC.shop_action(s, {}, "cashout")
    eq((s["blindNo"], s["boss"]), (1, ""), "boss 推进到大盲仍无词条")
    eq(s["blindTypes"], [], "boss blindTypes 大盲清零")

    # The Wall / The Needle：血量系数经真实推进生效（blindIndex3 首个 Boss 关）
    def _boss_at(sd, bi=3):
        # 2026-11-16 起 Boss 在「进 Ante」时定下（预告口径），所以这里也走真实推进，
        # 而不是把 blindIndex 直接掰到 bi 再现抽——否则测的是旧口径。
        z = RC.new_session(sd, "t", {}, bcfg=BOS)
        while int(z.get("blindIndex") or 0) < bi:
            RC._advance_blind(z, {})
        return z.get("boss") or ""

    sd_wall = _scan_seed(lambda x: _boss_at(x) == "the_wall", limit=50000)
    s = RC.new_session(sd_wall, "t", {}, bcfg=BOS)
    for _ in range(2):
        s["phase"] = "shop"
        RC._open_shop(s, {})
        RC.shop_action(s, {}, "cashout")
    eq((s["boss"], s["blindReq"], s["hands"]), ("the_wall", 960, 4),
       "boss/wall 推进后 4×（300×4×0.8=960）手数不变")
    sd_needle = _scan_seed(lambda x: _boss_at(x) == "the_needle", limit=50000)
    s = RC.new_session(sd_needle, "t", {}, bcfg=BOS)
    for _ in range(2):
        s["phase"] = "shop"
        RC._open_shop(s, {})
        RC.shop_action(s, {}, "cashout")
    eq((s["boss"], s["blindReq"], s["hands"]), ("the_needle", 240, 1),
       "boss/needle 推进后 1 手 + 血量 1×（300×1×0.8=240）")
    # 血量系数纯函数：默认曲线不变（2× 已烘进 480/1280/3200），词条整体替换
    eq(RC.blind_req(1, 2), 480, "boss 默认曲线不变（0.8 档 480）")
    eq(RC.blind_req(2, 2, 4), 2560, "boss/wall 第2章 4×（800×4×0.8）")
    eq(RC.blind_req(4, 2, 4), 16000, "boss/wall 无尽层 4×（5000×4×0.8）")
    eq(RC.blind_req(4, 2, 1), 4000, "boss/needle 无尽层 1×（5000×1×0.8）")

    # The Eye：2026-11-17 用户拍板——同型不再硬拒绝，改成「打出＝0 分空过」：
    # 照扣手数、牌进弃牌堆，但不结算、不记 blindTypes/handTypeCounts（否则等于
    # 把 Eye 的限制自己洗白一次）。异型照常计分。
    s = mk(H_PAIR7, boss="the_eye", bossDefs=BOS)
    play(s, [0, 1])
    eq(s["blindTypes"], ["pair"], "boss/eye 首手登记 blindTypes")
    rehand(s, H_PAIR7)
    before_rs = s["roundScore"]
    r = play(s, [0, 1])
    rec("boss/eye 同型打出＝0 分空过（voidReason 带词条名）",
        r.get("voided") is True and "the_eye" in str(r.get("voidReason")),
        str(r.get("voidReason")))
    eq((r["score"], s["roundScore"]), (0, before_rs), "boss/eye 空过不加分")
    eq(s["hands"], 2, "boss/eye 空过照扣手数")
    eq(s["blindTypes"], ["pair"], "boss/eye 空过不重复登记")
    eq(s["handTypeCounts"]["pair"], 1, "boss/eye 空过不计牌型统计")
    rehand(s, H_TWOPAIR)
    play(s, [0, 1, 2, 3])
    eq(s["blindTypes"], ["pair", "two_pair"], "boss/eye 异型可打")
    s = mk(H_PAIR7)
    play(s, [0, 1])
    rehand(s, H_PAIR8)
    play(s, [0, 1])
    eq(s["handTypeCounts"]["pair"], 2, "boss/eye 无词条同型可重复")

    # The Mouth：首手登记后异型＝0 分空过（同上口径）、同型可打、无词条异型随便打
    s = mk(H_PAIR7, boss="the_mouth", bossDefs=BOS)
    play(s, [0, 1])
    rehand(s, H_TRIPS)
    before_rs = s["roundScore"]
    r = play(s, [0, 1, 2])
    rec("boss/mouth 异型打出＝0 分空过（voidReason 带词条名）",
        r.get("voided") is True and "the_mouth" in str(r.get("voidReason")),
        str(r.get("voidReason")))
    eq((r["score"], s["roundScore"]), (0, before_rs), "boss/mouth 空过不加分")
    eq(s["hands"], 2, "boss/mouth 空过照扣手数")
    rehand(s, H_PAIR8)
    play(s, [0, 1])
    eq(s["blindTypes"], ["pair", "pair"], "boss/mouth 同型可打")
    # 2026-11-15 用户实报：隐生复制出同点同花（A♠×3）后，前端按 r*4+s 会
    # 一次选中全部副本，把两对推成葫芦；服务端按手牌下标收牌时 A A 8 8 仍是两对。
    s = mk([C(14, 0), C(8, 2), C(8, 3), C(14, 0), C(14, 0), C(6, 1)],
           boss="the_mouth", bossDefs=BOS)
    play(s, [0, 1, 2, 3])
    eq(s["blindTypes"][0], "two_pair", "boss/mouth 重复 A♠ 取两张仍判两对")
    # 2026-11-15 死局提示：2026-11-17 起 The Mouth 异型改 0 分空过 → 永远有牌可出，
    # 不再算死局（no_legal_play=false）；真正会卡的只剩 Psychic/挑战禁用牌型/手牌空。
    s = mk(H_PAIR7, boss="the_mouth", bossDefs=BOS)
    play(s, [0, 1])
    rehand(s, [C(2, 0), C(4, 1), C(6, 2), C(8, 3), C(10, 0)])
    s["discards"] = 0
    rec("boss/mouth 无解时 no_legal_play=false（可 0 分空过）",
        RC.no_legal_play(s, CFG) is False, "hand=%r" % (s["hand"],))
    rehand(s, [C(7, 0), C(7, 1), C(8, 2), C(8, 3), C(2, 0)])
    rec("boss/mouth 有两对时 no_legal_play=false", RC.no_legal_play(s, CFG) is False,
        "hand=%r" % (s["hand"],))
    s = mk([C(2, 0)], boss="the_psychic", bossDefs=BOS)
    s["discards"] = 0
    rec("boss/psychic 手牌不足 5 时 no_legal_play=true",
        RC.no_legal_play(s, CFG) is True, "hand=%r" % (s["hand"],))
    s = mk(H_PAIR7)
    play(s, [0, 1])
    rehand(s, H_TRIPS)
    play(s, [0, 1, 2])
    eq(s["handTypeCounts"]["trips"], 1, "boss/mouth 无词条异型可打")

    # The Psychic：非 5 张拒绝（不计手数）、满 5 张可打、无词条 2 张可打
    s = mk(H_PAIR7, boss="the_psychic", bossDefs=BOS)
    msg = raises_ve(play, s, [0, 1])
    rec("boss/psychic 非 5 张拒绝带词条名", msg is not None and "the_psychic" in msg,
        str(msg))
    eq(s["hands"], 4, "boss/psychic 拒绝不计手数")
    s = mk([C(7, 0), C(7, 1), C(3, 2), C(5, 3), C(9, 0)],
           boss="the_psychic", bossDefs=BOS)
    eq(play(s, [0, 1, 2, 3, 4])["handType"], "pair", "boss/psychic 满 5 张可打")
    s = mk(H_PAIR7)
    eq(play(s, [0, 1])["handType"], "pair", "boss/psychic 无词条 2 张可打")

    # The Arm：升级过的牌型降 1 级计分、不落盘、L1 不再降、非词条不修正
    s = mk(H_PAIR7, boss="the_arm", bossDefs=BOS)
    s["handLevels"]["pair"] = {"chips": 30, "mult": 4}       # L3
    eq(play(s, [0, 1])["score"], (20 + 14) * 3, "boss/arm L3 降 1 级计分 102")
    eq(s["handLevels"]["pair"], {"chips": 30, "mult": 4}, "boss/arm 不落盘")
    s = mk(H_PAIR7, boss="the_arm", bossDefs=BOS)            # L1：无更低压
    eq(play(s, [0, 1])["score"], (10 + 14) * 2, "boss/arm L1 不再降 48")
    eq(s["handLevels"]["pair"], {"chips": 10, "mult": 2}, "boss/arm L1 不落盘")
    s = mk(H_PAIR7, boss="the_eye", bossDefs=BOS)
    s["handLevels"]["pair"] = {"chips": 30, "mult": 4}
    eq(play(s, [0, 1])["score"], (30 + 14) * 4, "boss/arm 非词条不修正 176")

    # The Flint：基础筹码倍率减半（向下取整）、不落盘、无词条原值
    s = mk(H_PAIR7, boss="the_flint", bossDefs=BOS)
    eq(play(s, [0, 1])["score"], (5 + 14) * 1, "boss/flint 基础减半 (5+14)×1 19")
    eq(s["handLevels"]["pair"], {"chips": 10, "mult": 2}, "boss/flint 不落盘")
    s = mk(H_PAIR7, boss="the_flint", bossDefs=BOS)
    s["handLevels"]["pair"] = {"chips": 20, "mult": 3}       # 奇数倍率 3//2=1
    eq(play(s, [0, 1])["score"], (10 + 14) * 1, "boss/flint 奇数向下取整 24")
    s = mk(H_PAIR7)
    eq(play(s, [0, 1])["score"], 48, "boss/flint 无词条原值 48")

    # The Water / The Manacle：有效值口径 + 与小丑 mod 叠加 + 非词条不减
    s = mk(H_PAIR7, boss="the_water", bossDefs=BOS)
    eq(RC.effective_discards(s, JCFG), 0, "boss/water 有效弃牌 0")
    s = mk(H_PAIR7, boss="the_manacle", bossDefs=BOS)
    eq(RC.effective_hand_size(s, JCFG), 7, "boss/manacle 手牌上限 -1")
    s = mk(H_PAIR7, boss="the_manacle", bossDefs=BOS, jokers=["rg_juggler"])
    eq(RC.effective_hand_size(s, JCFG), 8, "boss/manacle 与 mod 叠加（9-1）")
    s = mk(H_PAIR7, boss="the_eye", bossDefs=BOS)
    eq(RC.effective_discards(s, JCFG), 3, "boss/water 非词条不减")
    eq(RC.effective_hand_size(s, JCFG), 8, "boss/manacle 非词条不减")
    sd_water = _scan_seed(lambda x: _boss_at(x) == "the_water", limit=50000)
    s = RC.new_session(sd_water, "t", {}, bcfg=BOS)
    for _ in range(2):
        s["phase"] = "shop"
        RC._open_shop(s, {})
        RC.shop_action(s, {}, "cashout")
    eq((s["boss"], s["discards"]), ("the_water", 0), "boss/water 真实推进后弃牌 0")

    # The Tooth：每打出 1 张 -$1、夹 0、非词条不扣
    s = mk(H_PAIR7, boss="the_tooth", bossDefs=BOS, money=10)
    play(s, [0, 1])
    eq(s["money"], 8, "boss/tooth 2 张 -$2")
    s = mk(H_PAIR7, boss="the_tooth", bossDefs=BOS, money=1)
    play(s, [0, 1, 2, 3, 4])
    eq(s["money"], 0, "boss/tooth 夹 0（$1 扣 5 张 → 0 不可为负）")
    s = mk(H_PAIR7, boss="the_eye", bossDefs=BOS, money=10)
    play(s, [0, 1])
    eq(s["money"], 10, "boss/tooth 非词条不扣钱")

    # blindTypes 每关清零 + 过关进小盲词条卸下
    s = mk(H_PAIR7, boss="the_eye", bossDefs=BOS)
    play(s, [0, 1])
    s["phase"] = "shop"
    RC._open_shop(s, {})
    RC.shop_action(s, {}, "cashout")
    eq((s["blindTypes"], s["boss"]), ([], ""), "boss 过关词条卸下 + blindTypes 清零")


def t_bosses_file():
    path = os.path.join(ROOT, "data", "rogue_bosses.json")
    with open(path, encoding="utf-8") as f:
        raw = json.load(f)
    rows = raw["bosses"] if isinstance(raw, dict) and "bosses" in raw else raw
    rec("bosses.json 是 dict{bosses:[...]} 且含 meta", isinstance(raw, dict)
        and isinstance(rows, list) and isinstance(raw.get("meta"), dict),
        "n=%d" % (len(rows) if isinstance(rows, list) else -1))
    ids = [r.get("id") for r in rows if isinstance(r, dict)]
    rec("bosses.json B8 全量 28 词条 + v4 the_hydra，id 齐全无重复（24 普通 + 5 终局）",
        sorted(ids) == sorted(FILE_BOSS_EFF) and len(set(ids)) == len(ids),
        "n=%d" % len(ids))
    bad = []
    for r in rows:
        jid = r.get("id", "?")
        if r.get("effect") != FILE_BOSS_EFF.get(jid):
            bad.append("%s effect=%r" % (jid, r.get("effect")))
        if r.get("param") != FILE_BOSS_PARAM.get(jid, {}):
            bad.append("%s param=%r" % (jid, r.get("param")))
        if bool(r.get("showdown")) != (jid in SHOWDOWN_IDS):
            bad.append("%s showdown=%r" % (jid, r.get("showdown")))
        for k in ("name", "desc"):
            if not isinstance(r.get(k), str) or not r[k]:
                bad.append("%s %s 缺失" % (jid, k))
    rec("bosses.json effect/param/showdown 与 wiki 口径一致"
        "（Wall 4×/Needle 1×1手/终局 reward $8/min_ante 照 wiki）",
        not bad, "; ".join(bad[:8]))
    # G7 预览含 Boss 修正组（gen_vectors 生成，preview_conformance 对拍）
    pv = os.path.join(ROOT, "tools", "preview_vectors.json")
    if os.path.exists(pv):
        with open(pv, encoding="utf-8") as f:
            vecs = json.load(f)["vectors"]
        bv = [v for v in vecs if v.get("boss")]
        rec("G7 向量含 Boss 修正组（≥6 条）", len(bv) >= 6, "n=%d" % len(bv))
    else:
        skip("G7 向量含 Boss 修正组", "tools/preview_vectors.json 未生成")


# ================================================================
# 6.6 P7-1 跳关 + 标签（真实 data/rogue_tags.json；全部 seed 派生）
# ================================================================

def t_skip_gate():
    """跳过动作门禁 + 不结算不拿钱 + 抽取确定性。"""
    if _need_tags("skip 门禁"):
        return
    sd = tag_seed("investment")
    a = RC.new_session(sd, "t", CFG, tcfg=TCFG)
    b = RC.new_session(sd, "t", CFG, tcfg=TCFG)
    a["jokers"] = [{"uid": 1, "id": "rg_golden_joker", "g": []}]
    a["money"] = 10
    ra = RC.skip_blind(a, CFG)
    rb = RC.skip_blind(b, CFG)
    eq(ra["tags"], rb["tags"], "skip 抽取确定性（同 seed 同序列）")
    eq(a["tags"], ["investment"], "skip 抽到 seed 指定标签")
    eq((a["money"], a["blindNo"], a["blindIndex"], a["depth"], a["skipCount"],
        a["roundScore"], a["phase"]), (10, 1, 2, 2, 1, 0, "blind"),
       "skip 不结算不拿钱（round_end 小丑也不触发）")
    rec("skip 不写 lastGain", a.get("lastGain") is None)
    rec("skip 后新关可继续跳过", RC.can_skip(a))

    s = mk_tag(tags=["investment"], blindNo=2)
    msg = raises_ve(RC.skip_blind, s, CFG)
    rec("skip Boss 关拒绝", msg is not None and "Boss" in msg, str(msg))
    eq((s["blindNo"], s["skipCount"]), (2, 0), "skip Boss 拒绝不推进")

    s = mk_tag(phase="shop")
    msg = raises_ve(RC.skip_blind, s, CFG)
    rec("skip 非盲注阶段拒绝", msg is not None, str(msg))

    s = mk_tag(hand=H_PAIR7)
    rec("skip 开局可跳过", RC.can_skip(s))
    play(s, [0, 1])
    rec("skip 出过牌不可跳", not RC.can_skip(s))
    msg = raises_ve(RC.skip_blind, s, CFG)
    rec("skip 出过牌拒绝", msg is not None, str(msg))

    s = mk_tag(hand=H_PAIR7, discards=3)
    discard(s, [0])
    rec("skip 弃过牌不可跳", not RC.can_skip(s))
    msg = raises_ve(RC.skip_blind, s, CFG)
    rec("skip 弃过牌拒绝", msg is not None, str(msg))

    s = mk_tag(hand=H_PAIR7)
    RC.skip_blind(s, CFG)
    eq(s["blindTouched"], False, "skip 推进后新关 blindTouched 清零")
    rec("skip 推进后新关可跳过", RC.can_skip(s))


def t_tag_investment():
    """投资：抽到持有；Boss 关结算 +$25；非 Boss 不加；可叠加；持久常驻。"""
    if _need_tags("tag/investment"):
        return
    sd = tag_seed("investment")
    s = RC.new_session(sd, "t", CFG, tcfg=TCFG)
    RC.skip_blind(s, CFG)
    eq(s["tags"], ["investment"], "investment 跳过获得")
    eq(s["skipCount"], 1, "investment skipCount 记 1")

    base = mk_tag(tags=[], blindNo=2, money=0, hands=0)
    base["phase"] = "shop"
    RC._settle_blind(base, CFG)
    eq(base["money"], 5, "investment 无标签 Boss 结算只有奖励 5")
    s = mk_tag(tags=["investment"], blindNo=2, money=0, hands=0)
    s["phase"] = "shop"
    RC._settle_blind(s, CFG)
    eq(s["money"], 30, "investment Boss 结算 +$25（5+25）")
    eq(s["tags"], ["investment"], "investment 持久常驻不消耗")

    s = mk_tag(tags=["investment"], blindNo=1, money=0, hands=0)
    s["phase"] = "shop"
    RC._settle_blind(s, CFG)
    eq(s["money"], 4, "investment 非 Boss 关不加钱")

    s = mk_tag(tags=["investment", "investment"], blindNo=2, money=0, hands=0)
    s["phase"] = "shop"
    RC._settle_blind(s, CFG)
    eq(s["money"], 55, "investment 两张各 +$25（5+50）")


def t_tag_coupon():
    """优惠券：下一店小丑免费（buy cost 0）；消费移除；只影响 buy。"""
    if _need_tags("tag/coupon"):
        return
    s = mk_tag(tags=["coupon"], money=0)
    s["phase"] = "shop"
    RC._open_shop(s, CFG)
    sv = RC.shop_view(s, CFG)
    eq((s["shopFree"], s["tags"]), (True, []), "coupon 进店消费移除 + 本店免费")
    rec("coupon shop.free 下发", sv.get("free") is True)
    rec("coupon 商品 cost 按 0 下发", all(j["cost"] == 0 for j in sv["jokers"]))
    jid = s["shopJokers"][0]
    RC.shop_action(s, CFG, "buy", jid)
    eq(s["money"], 0, "coupon $0 也能买")
    eq([j["id"] for j in s["jokers"]], [jid], "coupon 买到进槽")

    # 下一家店恢复收费（消费后不残留）
    s["money"] = 0
    RC.shop_action(s, CFG, "next")
    force_shop(s, CFG)
    s["money"] = 0
    eq(s.get("shopFree"), False, "coupon 只作用于下一家店")
    # 固定货架为真实小丑（CFG 含 SYN 合成卡无 cost，商店随机命中会让 $0 可买）
    s["shopJokers"] = ["rg_joker"]
    s["shopEds"] = {}
    jid2 = s["shopJokers"][0]
    msg = raises_ve(RC.shop_action, s, CFG, "buy", jid2)
    rec("coupon 过期后 $0 买不了", msg is not None, str(msg))

    # 无标签 $0 买不了（对照）
    s = mk_tag(tags=[], money=0)
    s["phase"] = "shop"
    RC._open_shop(s, CFG)
    s["shopJokers"] = ["rg_joker"]
    s["shopEds"] = {}
    msg = raises_ve(RC.shop_action, s, CFG, "buy", s["shopJokers"][0])
    rec("无 coupon $0 买不了", msg is not None, str(msg))

    # 升级/重掷不受优惠券影响
    s = mk_tag(tags=["coupon"], money=10)
    s["phase"] = "shop"
    RC._open_shop(s, CFG)
    RC.shop_action(s, CFG, "reroll")
    eq((s["money"], s["rerollCost"]), (5, 6), "coupon 不免费重掷")
    s2 = mk_tag(tags=["coupon"], money=10)
    s2["phase"] = "shop"
    RC._open_shop(s2, CFG)
    RC.shop_action(s2, CFG, "upgrade", "pair")
    eq(s2["money"], 4, "coupon 不免费升级")


def t_tag_juggler():
    """杂耍：下一关手牌 +3（整关有效），再下一关失效并移出。"""
    if _need_tags("tag/juggler"):
        return
    s = mk_tag(tags=["juggler"], hand=H_PAIR7)
    RC._advance_blind(s, CFG)
    eq((s["handBonus"], RC.effective_hand_size(s, CFG), len(s["hand"])),
       (3, 11, 8 + 3), "juggler 下一关手牌 +3 且起手补到 11")
    eq(s["tags"], [], "juggler 消费后移除")
    s["deck"] = [C(2, 0)] * 20
    discard(s, [0])
    eq(len(s["hand"]), 11, "juggler 整关补牌保持 11")
    RC._advance_blind(s, CFG)
    eq((s["handBonus"], RC.effective_hand_size(s, CFG), len(s["hand"])),
       (0, 8, 8), "juggler 只活一关，下一关恢复 8")

    s = mk_tag(tags=["juggler"], jokers=["rg_juggler"])
    RC._advance_blind(s, CFG)
    eq(RC.effective_hand_size(s, CFG), 12, "juggler 与 Juggler 小丑叠加 8+3+1")


def t_tag_d6():
    """D6：下一店重掷从 $0 起，之后每次 +$1；消费移除。"""
    if _need_tags("tag/d6"):
        return
    s = mk_tag(tags=["d6"], money=0)
    s["phase"] = "shop"
    RC._open_shop(s, CFG)
    eq((s["rerollCost"], s["tags"]), (0, []), "d6 进店 rerollCost=0 并消费移除")
    RC.shop_action(s, CFG, "reroll")
    eq((s["rerollCost"], s["money"]), (1, 0), "d6 首次重掷免费、下次 $1")
    msg = raises_ve(RC.shop_action, s, CFG, "reroll")
    rec("d6 第二次重掷钱不够拒绝", msg is not None, str(msg))

    s = mk_tag(tags=["d6"], money=3)
    s["phase"] = "shop"
    RC._open_shop(s, CFG)
    RC.shop_action(s, CFG, "reroll")
    eq((s["rerollCost"], s["money"]), (1, 3), "d6 免费重掷不扣钱")
    RC.shop_action(s, CFG, "reroll")
    eq((s["rerollCost"], s["money"]), (2, 2), "d6 第二次 $1、价格继续 +1")

    # 下一家店恢复 $5 起
    RC.shop_action(s, CFG, "next")
    force_shop(s, CFG)
    eq(s["rerollCost"], 5, "d6 只作用于下一家店")

    # D6 不影响买价
    s = mk_tag(tags=["d6"], money=0)
    s["phase"] = "shop"
    RC._open_shop(s, CFG)
    msg = raises_ve(RC.shop_action, s, CFG, "buy", s["shopJokers"][0])
    rec("d6 不免费买小丑", msg is not None, str(msg))


def t_tag_orbital():
    """轨道：立即随机牌型升 3 级（+30 筹码 +3 倍率），seed 派生确定性。
    T2：wiki 为 Ante2+ 标签，测试在 Ante2 的小盲（blindIndex=4）抽取。"""
    if _need_tags("tag/orbital"):
        return
    want_type = RC.TYPE_KEYS.index("pair")
    sd = _scan_seed(lambda x: RC.draw_tag(x, 2, 4, TCFG, 0) == "orbital"
                    and RC.rand(x, "tag_level", 4, 0) % 9 == want_type)
    a = RC.new_session(sd, "t", CFG, tcfg=TCFG)
    a["ante"], a["blindNo"], a["blindIndex"] = 2, 0, 4
    before = {t: dict(v) for t, v in a["handLevels"].items()}
    RC.skip_blind(a, CFG)
    eq(a["handLevels"]["pair"], {"chips": 40, "mult": 5},
       "orbital 随机到对子 +30 筹码 +3 倍率")
    eq(a["tags"], ["orbital"], "orbital 持有（即时效果不消耗）")
    unchanged = all(a["handLevels"][t] == before[t]
                    for t in before if t != "pair")
    rec("orbital 其他牌型不受影响", unchanged)
    b = RC.new_session(sd, "t", CFG, tcfg=TCFG)
    b["ante"], b["blindNo"], b["blindIndex"] = 2, 0, 4
    RC.skip_blind(b, CFG)
    eq(a["handLevels"], b["handLevels"], "orbital 同 seed 同牌型确定性")


def t_tag_economy():
    """经济：钱翻倍、上限 $40；跳过获得时立即生效。"""
    if _need_tags("tag/economy"):
        return
    sd = tag_seed("economy")
    s = RC.new_session(sd, "t", CFG, tcfg=TCFG)
    s["money"] = 25
    RC.skip_blind(s, CFG)
    eq(s["money"], 40, "economy $25 翻倍夹到上限 40")
    eq(s["tags"], ["economy"], "economy 持有（即时效果不消耗）")

    s = mk_tag(tags=[], money=4)
    RC.gain_tag(s, "economy")
    eq(s["money"], 8, "economy $4 → $8")
    s["money"] = 40
    RC.gain_tag(s, "economy")
    eq(s["money"], 40, "economy $40 封顶不再涨")
    for balance in (65, -5):
        s["money"] = balance
        RC.gain_tag(s, "economy")
        eq(s["money"], balance, "economy 不减少原有余额 $%d" % balance)


def t_tag_double():
    """双倍：标记下一次获得标签时额外再抽一个；复制用流序号 1。"""
    if _need_tags("tag/double"):
        return
    sd = _scan_seed(
        lambda x: RC.draw_tag(x, 1, 1, TCFG, 0) == "double"
        and RC.draw_tag(x, 1, 2, TCFG, 0) != "double"
        and RC.draw_tag(x, 1, 2, TCFG, 1) != "double")
    s = RC.new_session(sd, "t", CFG, tcfg=TCFG)
    r1 = RC.skip_blind(s, CFG)
    eq(r1["tags"], ["double"], "double 跳过获得")
    eq(s["doubleTag"], True, "double 标记生效")
    r2 = RC.skip_blind(s, CFG)
    eq(len(r2["tags"]), 2, "double 下一次获得标签额外再抽 1 个")
    eq(s["doubleTag"], False, "double 用完清除标记")
    eq(r2["tags"][0], RC.draw_tag(sd, 1, 2, TCFG, 0),
       "double 主标签来自流序号 0")
    eq(r2["tags"][1], RC.draw_tag(sd, 1, 2, TCFG, 1),
       "double 额外标签来自流序号 1")

    s = RC.new_session(tag_seed("investment"), "t", CFG, tcfg=TCFG)
    r = RC.skip_blind(s, CFG)
    eq(len(r["tags"]), 1, "无 double 时一次只给 1 个标签")
    eq(s["doubleTag"], False, "无 double 不置标记")


def t_tag_speed():
    """速度：按 skipCount 计价，至少 $5。"""
    if _need_tags("tag/speed"):
        return
    sd = tag_seed("speed")
    s = RC.new_session(sd, "t", CFG, tcfg=TCFG)
    s["money"] = 4
    RC.skip_blind(s, CFG)
    eq((s["money"], s["skipCount"]), (9, 1), "speed 首次跳过 +$5（4→9）")
    eq(s["tags"], ["speed"], "speed 持有（即时效果不消耗）")

    s = RC.new_session(sd, "t", CFG, tcfg=TCFG)
    s["skipCount"] = 2
    s["money"] = 10
    RC.skip_blind(s, CFG)
    eq((s["money"], s["skipCount"]), (25, 3), "speed 第 3 次跳过 +$15（10→25）")

    s = mk_tag(tags=[], money=10)
    s["skipCount"] = 0
    RC.gain_tag(s, "speed")
    eq(s["money"], 15, "speed 保底 +$5（skipCount=0）")


# ================================================================
# 6.7b D2 牌组 6→15（Balatro 全量；normal + 15 套）
# ================================================================

def _nd(did, seed=12345, **over):
    s = RC.new_session(seed, "t", CFG, tcfg=TCFG, ccfg=CCFG, vcfg=VCFG,
                       pcfg=PCFG, dcfg=DCFG, deck=did)
    for k, v in over.items():
        s[k] = v
    return s


def t_deck_d2_data():
    """D2 数据表：normal + Balatro 15 套全齐、字段词表合法、都有展示色。"""
    if not FILE_D:
        rec("D2 decks 配置可用", False, "DCFG 为空")
        return
    ids = [d["id"] for d in FILE_D]
    eq(len(ids), 16, "D2 牌组共 16 行（normal + Balatro 15）")
    bal = set(ids) - {"normal"}
    eq(sorted(bal), sorted(["red", "blue", "yellow", "green", "black", "magic",
                            "nebula", "ghost", "abandoned", "checkered",
                            "zodiac", "painted", "anaglyph", "plasma",
                            "erratic"]),
       "D2 Balatro 15 套 id 全表")
    allowed = {"id", "name", "desc", "effect", "param", "color",
               "start_vouchers", "start_consumables", "start_tags",
               "boss_tag", "build", "no_interest", "round_end_hand_money",
               "round_end_discard_money", "plasma", "shop_spectral",
               "blind_scale"}
    bad = []
    for d in FILE_D:
        extra = set(d) - allowed
        if extra:
            bad.append("%s 超纲字段 %r" % (d.get("id"), sorted(extra)))
        if d.get("build") not in (None, "abandoned", "checkered", "erratic"):
            bad.append("%s build=%r" % (d.get("id"), d.get("build")))
        for v in d.get("start_vouchers") or []:
            if v not in VCFG:
                bad.append("%s 信物坏引用 %s" % (d.get("id"), v))
        for c in d.get("start_consumables") or []:
            if c not in CCFG:
                bad.append("%s 消耗品坏引用 %s" % (d.get("id"), c))
        for t in d.get("start_tags") or []:
            if t not in TCFG:
                bad.append("%s 标签坏引用 %s" % (d.get("id"), t))
        if d.get("boss_tag") and d["boss_tag"] not in TCFG:
            bad.append("%s boss_tag 坏引用 %s" % (d.get("id"), d["boss_tag"]))
    rec("D2 牌组字段/引用全表合法", not bad, "; ".join(bad[:8]))


def t_deck_d2_start():
    """D2 起始物：Magic 水晶球+2 愚者 / Nebula 望远镜-1 槽 / Ghost 幻灵+幻灵货架 /
    Zodiac 三信物；坏引用静默忽略。"""
    if not FILE_D:
        return
    s = _nd("magic")
    eq(s["vouchers"], ["crystal_ball"], "D2/magic 起始水晶球信物")
    eq([c["id"] for c in s["consumables"]], ["the_fool", "the_fool"],
       "D2/magic 起始 2 张愚者")
    eq(RC.effective_consumable_slots(s), 3, "D2/magic 水晶球 +1 消耗品槽")

    s = _nd("nebula")
    eq(s["vouchers"], ["telescope"], "D2/nebula 起始望远镜信物")
    eq(RC.effective_consumable_slots(s), 1, "D2/nebula 消耗品槽 2→1")

    s = _nd("ghost")
    eq([c["id"] for c in s["consumables"]], ["hex"],
       "D2/ghost 起始 1 张幻灵（咒术）")
    pool = RC._shelf_pool(s)
    rec("D2/ghost 幻灵进入 $3 货架池",
        all(x in pool for x in ("immolate", "sigil", "cryptid", "mute",
                                "black_hole", "hex", "familiar")),
        "n=%d" % len(pool))
    plain = _nd("normal")
    eq(len(RC._shelf_pool(plain)), 31, "D2/normal 货架池仍 31（无幻灵）")

    s = _nd("zodiac")
    eq(s["vouchers"], ["tarot_merchant", "planet_merchant", "overstock"],
       "D2/zodiac 起始三信物")

    bad = {"id": "syn", "name": "合成", "desc": "", "effect": "deck_stats",
           "param": {}, "start_vouchers": ["nope"],
           "start_consumables": ["nope"], "start_tags": ["nope"],
           "boss_tag": "nope"}
    s = RC.new_session(12345, "t", CFG, dcfg={"syn": bad}, deck="syn")
    eq((s["vouchers"], s["consumables"], s["tags"]), ([], [], []),
       "D2 起始物坏引用静默忽略")
    s = RC.new_session(12345, "t", CFG, dcfg=DCFG, deck="magic")
    eq((s["vouchers"], s["consumables"]), ([], []),
       "D2 未传 vcfg/ccfg 时起始物不生成（旧测试零漂移）")


def t_deck_d2_build():
    """D2 牌堆构成：废弃 40 张无人头 / 棋盘 26♠+26♥ / 混沌 seed 派生稳定。"""
    if not FILE_D:
        return
    s = _nd("abandoned")
    eq(RC.deck_total(s), 40, "D2/abandoned 牌组 40 张")
    faces = [c for c in s["hand"] + s["deck"] if c["r"] in (11, 12, 13)]
    eq(faces, [], "D2/abandoned 起手/牌堆无人头牌")
    eq(RC.cards_removed(s), 0, "D2/abandoned 不污染 removed_n（Erosion 零误算）")
    RC._advance_blind(s, CFG)
    eq(RC.deck_total(s), 40, "D2/abandoned 下一关仍 40 张")
    rec("D2/abandoned 跨关无人头",
        not any(c["r"] in (11, 12, 13) for c in s["hand"] + s["deck"]))

    s = _nd("checkered")
    cards = s["hand"] + s["deck"]
    eq(RC.deck_total(s), 52, "D2/checkered 牌组 52 张")
    eq((sum(1 for c in cards if c["s"] == 0),
        sum(1 for c in cards if c["s"] == 1)), (26, 26),
       "D2/checkered 26 黑桃 + 26 红桃")
    rec("D2/checkered 无其他花色",
        all(c["s"] in (0, 1) for c in cards))
    rank = cards[0]["r"]
    eq(sum(1 for c in cards if c["r"] == rank), 4,
       "D2/checkered 同点数 4 张（每种花色 2 副本）")
    eq(len({c["cid"] for c in cards}), 52, "D2/checkered cid 全唯一")
    one = next(c for c in cards if c["s"] == 0)
    same = [c for c in s["deck"] if c["r"] == one["r"] and c["s"] == 0]
    if same:
        RC._remove_card_forever(s, same[0])
        eq(RC.deck_total(s), 51, "D2/checkered 销毁 1 张只扣 1（副本不连坐）")
        left = [c for c in RC._new_deck(s, 2)
                if (c["r"], c["s"]) == (one["r"], 0)]
        rec("D2/checkered 同面另一副本仍在", len(left) == 1, "n=%d" % len(left))

    a = _nd("erratic", seed=777)
    b = _nd("erratic", seed=777)
    c = _nd("erratic", seed=778)
    faces_a = sorted((x["r"], x["s"]) for x in a["hand"] + a["deck"])
    faces_b = sorted((x["r"], x["s"]) for x in b["hand"] + b["deck"])
    faces_c = sorted((x["r"], x["s"]) for x in c["hand"] + c["deck"])
    eq(RC.deck_total(a), 52, "D2/erratic 牌组 52 张")
    eq(faces_a, faces_b, "D2/erratic 同 seed 牌面完全一致")
    rec("D2/erratic 异 seed 牌面不同", faces_a != faces_c)
    eq(len({x["cid"] for x in a["hand"] + a["deck"]}), 52,
       "D2/erratic 52 个物理 cid 唯一")
    RC._advance_blind(a, CFG)
    faces_a2 = sorted((x["r"], x["s"]) for x in a["hand"] + a["deck"])
    eq(faces_a2, faces_a, "D2/erratic 跨关重洗牌面不变（seed 定格）")


def t_deck_d2_economy():
    """D2 绿牌组：无利息，每关剩手 +$2、剩弃牌 +$1；普通牌组零漂移。"""
    if not FILE_D:
        return
    s = _nd("green", money=10, hands=2, discards=3, blindNo=0)
    g = RC._payout(s)
    eq(g, {"base": 3, "hands": 4, "discards": 3, "interest": 0,
           "ccTypeReward": 0, "total": 10},
       "D2/green 结账：$3 奖励 + 剩手 $4 + 剩弃牌 $3 + 无利息（含 CC2 奖位）")
    s2 = _nd("normal", money=10, hands=2, discards=3, blindNo=0)
    eq(RC._payout(s2),
       {"base": 3, "hands": 2, "interest": 2, "ccTypeReward": 0, "total": 7},
       "D2/normal 结账口径零漂移（含 CC2 奖位）")
    s["hands"], s["discards"] = 0, 0
    eq(RC._payout(s)["total"], 3, "D2/green 0 手 0 弃牌只剩奖励")
    RC._advance_blind(s, CFG)
    eq(RC._payout(s)["interest"], 0, "D2/green 下一关仍无利息")


def t_deck_d2_plasma():
    """D2 等离子：筹码/倍率取平均后相乘（黄金值）+ 基础盲注目标 ×2。"""
    if not FILE_D:
        return
    hand = [C(7, 0), C(7, 1), C(3, 2)]
    out = {}
    for did in ("normal", "plasma"):
        s = _nd(did, seed=1)
        s["hand"] = [dict(x) for x in hand]
        out[did] = RC.score_play(s, {}, s["hand"][:2], {0, 1})
    eq(out["normal"][0], 48, "D2/plasma 对照：普通牌组对子 7 得 48")
    eq(out["plasma"][0], 169, "D2/plasma 对子 7：(24+2)/2=13 → 13×13=169")
    last = out["plasma"][1][-1]
    eq((last["kind"], last["ref"], last["after"]["chips"],
        last["after"]["mult"]),
       ("deck", "plasma", 13, 13), "D2/plasma breakdown 末条可读")
    s = _nd("plasma")
    eq(RC.stake_blind_req(s, 1, 0), 480, "D2/plasma 小盲目标 240→480")
    eq(RC.stake_blind_req(s, 1, 2), 960, "D2/plasma Boss 目标 480→960")
    eq(_nd("normal")["blindReq"], 240, "D2/normal 目标分零漂移")


def t_deck_d2_compat():
    """D2 兼容：旧会话/未知 id/挑战覆盖/服务端下发/与赌注同链不冲突。"""
    if not FILE_D:
        return
    old = RC.new_session(12345, "t", CFG)
    eq((RC.deck_info(old)["id"], RC.deck_total(old),
        RC.deck_param(old, "hands")), ("normal", 52, 0),
       "D2/旧会话默认普通牌组 52 张")
    unk = RC.new_session(12345, "t", CFG, dcfg=DCFG, deck="bogus")
    eq(unk["deckId"], "normal", "D2/未知牌组回落普通")
    s = _nd("plasma")
    ps = RG.public_state(s)
    eq((ps["deck"]["id"], ps["deck"].get("plasma"),
        ps["deck"].get("blind_scale")), ("plasma", True, 2),
       "D2/public_state 下发牌组扩展字段")
    s = RC.new_session(12345, "t", CFG, dcfg=DCFG, deck="green",
                       scfg=SCFG, stake="green")
    eq((RC.effective_hands(s, CFG), RC._payout(s)["interest"]),
       (RC.effective_hands(_nd("green"), CFG), 0),
       "D2/绿牌组与绿赌注同链不冲突")
    # 挑战 deck 覆盖仍生效（long_night 未指定 deck → 玩家选择保留）
    ch = CHCFG.get("long_night") or {}
    s = RC.new_session(12345, "t", CFG, dcfg=DCFG, deck="magic",
                       chcfg=CHCFG, challenge="long_night")
    eq(s["deckId"], ch.get("deck") or "magic",
       "D2/挑战 deck 覆盖规则不变")
    # 六套旧牌组效果零漂移（抽样红/黑/彩绘）
    eq((_nd("red")["discards"], _nd("black")["hands"],
        len(_nd("painted")["hand"])), (4, 3, 10),
       "D2/旧六套牌组实际效果零漂移")
    # 前端最小静态检查：15 套动态渲染（不写死六套）+ 新字段摘要 + 第二信物/免费包
    src = open(os.path.join(ROOT, "js", "rogue.js"), encoding="utf-8").read()
    rec("D2 ui 牌组弹层按服务端列表动态渲染",
        "var decks=RG.decks||[]" in src and "decks.map(function(d)" in src
        and "rg2-deckgrid" in src)
    rec("D2 ui 牌组摘要读 consumable_slots/起始物字段",
        "consumable_slots" in src and "start_vouchers" in src
        and "start_consumables" in src)
    rec("T2 ui 第二信物位与免费包价格",
        "[sh.voucher, sh.voucher2]" in src and "p.free" in src)
    rec("D2 ui 绿牌组提现屏按牌组口径展示",
        "剩余出牌奖励（绿牌组 $2/手）" in src and "剩余弃牌奖励" in src)
    html = open(os.path.join(ROOT, "index.html"), encoding="utf-8").read()
    rec("D2 css 牌组格移动端单列不溢出",
        "@media(max-width:520px){.rg2-deckgrid{grid-template-columns:1fr}" in html)
    rec("D2 css 牌组选项沿用 deckopt、不撞 deckcard",
        "rg2-deckopt" in src and ".rg2-deckcard" in html
        and "rg2-deckopt" in html)


# ================================================================
# 6.7c T2 标签 8→24（Balatro 全量）
# ================================================================

def _mk_tag_full(tags=(), seed=12345, hand=None, jokers=(), **over):
    """带完整标签池的受控会话（T2）：与 mk_tag 同口径，但显式传入真实
    tagDefs/消耗品/信物/补充包池，供新标签挂点测试用。"""
    s = mk_tag(tags=tags, seed=seed, hand=hand, jokers=jokers, **over)
    s["cdefs"] = RC.consumable_defs(CCFG)
    s["vdefs"] = RC.voucher_defs(VCFG)
    s["pdefs"] = RC.pack_defs(PCFG)
    return s


def t_tag_d2_pool():
    """T2 抽取池：24 标签、Ante 门槛、权重、确定性、无非法项。"""
    if _need_tags("tag/pool"):
        return
    eq(len(TCFG), 24, "T2 标签表 24 个")
    s1 = _mk_tag_full(ante=1)
    p1 = dict(RC.tag_pool(s1))
    rec("T2 Ante1 池排除 Ante2+ 标签",
        all(x not in p1 for x in ("standard", "meteor", "buffoon", "handy",
                                  "garbage", "ethereal", "topup", "negative")),
        "n=%d" % len(p1))
    rec("T2 Ante1 池含 Ante1 可用新标签",
        all(x in p1 for x in ("voucher", "boss", "charm", "uncommon", "rare",
                              "foil", "holo", "poly")))
    s2 = _mk_tag_full(ante=2)
    p2 = dict(RC.tag_pool(s2))
    eq(len(p2), 24, "T2 Ante2 池全量 24")
    eq(sorted(p2), sorted(TCFG), "T2 池 id 与数据表一致")
    rec("T2 池按 id 排序稳定",
        [x for x, _ in RC.tag_pool(s2)] == sorted(TCFG))
    eq(RC.draw_tag(999, 2, 1, TCFG, 0), RC.draw_tag(999, 2, 1, TCFG, 0),
       "T2 draw_tag 同 seed 同结果")
    # 权重：0 权重永不出现；3 倍权重在 400 个 seed 里明显更多
    syn = {"a": {"effect": "money_boss", "param": {}, "weight": 1,
                 "min_ante": 1},
           "b": {"effect": "money_boss", "param": {}, "weight": 3,
                 "min_ante": 1},
           "c": {"effect": "money_boss", "param": {}, "weight": 0,
                 "min_ante": 1}}
    got = [RC.draw_tag(x, 1, 1, syn, 0) for x in range(400)]
    rec("T2 权重 0 永不抽到", "c" not in got, repr(set(got)))
    rec("T2 权重 3 明显多于 1", got.count("b") > got.count("a") * 2,
        "a=%d b=%d" % (got.count("a"), got.count("b")))
    # Ante 门槛：Ante1 池里抽 300 个 seed，绝不出现 Ante2+ 标签
    banned = {"standard", "meteor", "buffoon", "handy", "garbage", "ethereal",
              "topup", "negative"}
    hits = {RC.draw_tag(x, 1, 1, TCFG, 0) for x in range(300)}
    rec("T2 Ante1 抽取不越池", not (hits & banned), repr(sorted(hits & banned)))
    # 旧会话无 tagDefs：抽取返回空、跳过明确报错
    old = mk([C(7, 0)])
    old["tagDefs"] = {}
    eq(RC._draw_tag(old), "", "T2 旧会话无标签池抽取为空")
    msg = raises_ve(RC.skip_blind, old, CFG)
    rec("T2 旧会话跳过明确报错", msg is not None and "标签池" in msg, str(msg))


def t_tag_d2_packs():
    """T2 免费包标签：Standard/Charm/Meteor/Buffoon 超级包、Ethereal 幻灵包，
    全部 cost=0 且 $0 可买。"""
    if _need_tags("tag/packs"):
        return
    want = {"standard": ("card", True), "charm": ("tarot", True),
            "meteor": ("planet", True), "buffoon": ("joker", True),
            "ethereal": ("spectral", False)}
    for tid, (kind, mega) in want.items():
        s = _mk_tag_full(money=0, phase="shop")
        RC.gain_tag(s, tid, 0, CFG)
        RC._open_shop(s, CFG)
        sv = RC.shop_view(s, CFG)
        frees = [p for p in sv["packs"] if p.get("free")]
        if not frees:
            rec("T2/%s 免费包上架" % tid, False, repr(sv["packs"]))
            continue
        p = frees[-1]
        eq((p["kind"], p["cost"], p["choose"] > 1 if mega else p["choose"] == 1),
           (kind, 0, True), "T2/%s 免费包 kind/cost/尺寸" % tid)
        slot = [i for i, x in enumerate(RC._shop_pack_slots(s))
                if x.get("free")][-1]
        money = s["money"]
        out = RC.shop_action(s, CFG, "buy_pack", slot)
        eq((s["money"], len(out.get("pack") or []), s["pendingPackKind"] != ""),
           (money, p["size"], True), "T2/%s 免费包 $0 可买且内容满额" % tid)
        RC.open_pack(s, None)             # 清 pending，避免影响下一轮
    # 第二家店不重复：tagFreePacks 已消费
    s = _mk_tag_full(money=0, phase="shop")
    RC.gain_tag(s, "standard", 0, CFG)
    RC._open_shop(s, CFG)
    eq(len(s.get("tagFreePacks") or []), 0, "T2 免费包标签一次性消费")
    RC.shop_action(s, CFG, "next")
    s["phase"] = "shop"
    RC._open_shop(s, CFG)
    eq(len([p for p in RC.shop_view(s, CFG)["packs"] if p.get("free")]), 0,
       "T2 下一家店不再有免费包")


def t_tag_d2_jokers():
    """T2 免费小丑/版本标签：罕见/稀有/箔光/全息/多彩/负片，cost=0 可买。"""
    if _need_tags("tag/jokers"):
        return
    for tid in ("uncommon", "rare"):
        s = _mk_tag_full(money=0, phase="shop")
        RC.gain_tag(s, tid, 0, CFG)
        RC._open_shop(s, CFG)
        sv = RC.shop_view(s, CFG)
        free = [j for j in sv["jokers"] if j["cost"] == 0]
        rec("T2/%s 免费小丑上架" % tid, bool(free), repr(sv["jokers"]))
        if free:
            j = free[0]
            eq(_rarity_probe(j["id"]), tid, "T2/%s 免费小丑稀有度正确" % tid)
            m0 = s["money"]
            RC.shop_action(s, CFG, "buy", j["id"])
            eq((s["money"], [x["id"] for x in s["jokers"]]), (m0, [j["id"]]),
               "T2/%s $0 买到免费小丑" % tid)
    for tid, ed in (("foil", "foil"), ("holo", "holo"),
                    ("poly", "poly"), ("negative", "negative")):
        s = _mk_tag_full(money=0, phase="shop")
        RC.gain_tag(s, tid, 0, CFG)
        RC._open_shop(s, CFG)
        sv = RC.shop_view(s, CFG)
        free = [j for j in sv["jokers"] if j["cost"] == 0]
        rec("T2/%s 免费版本小丑上架" % tid, bool(free), repr(sv["jokers"]))
        if free:
            j = free[0]
            eq(j.get("ed"), ed, "T2/%s 版本正确" % tid)
            m0 = s["money"]
            RC.shop_action(s, CFG, "buy", j["id"])
            eq((s["money"], s["jokers"][0].get("ed")), (m0, ed),
               "T2/%s $0 买到带版本小丑" % tid)
            if tid == "negative":
                eq(RC.effective_joker_slots(s), 6,
                   "T2/negative 负片小丑额外 +1 槽")


def t_tag_d2_voucher_boss():
    """T2 信物标签（额外 Voucher）与 Boss 标签（免费重骰不占次数）。"""
    if _need_tags("tag/voucher_boss"):
        return
    s = _mk_tag_full(money=100, phase="shop")
    RC.gain_tag(s, "voucher", 0, CFG)
    RC._open_shop(s, CFG)
    sv = RC.shop_view(s, CFG)
    rec("T2/voucher 额外信物上架", bool(sv.get("voucher2")),
        repr(sv.get("voucher2")))
    if sv.get("voucher2"):
        vid = sv["voucher2"]["id"]
        m0 = s["money"]
        RC.shop_action(s, CFG, "buy", vid)
        rec("T2/voucher 第二张信物可买", vid in s["vouchers"],
            repr(s["vouchers"]))
        eq(s["money"] < m0, True, "T2/voucher 第二张信物照常扣钱")
        eq(s.get("shopVoucher2") or "", "", "T2/voucher 买后清空第二信物位")
    # Boss 免费重骰（2026-11-17：只能在商店里换**预告**，故 phase=shop + bossNext）
    s = _mk_tag_full(tags=[], blindNo=1, bossRerolls=2)
    s["phase"] = "shop"
    s["bossNext"] = "the_eye"
    s["bossDefs"] = {"the_eye": {"name": "眼", "effect": "eye", "param": {}},
                     "the_mouth": {"name": "嘴", "effect": "mouth", "param": {}}}
    s["tags"] = []
    RC.gain_tag(s, "boss", 0, CFG)
    eq((RC.boss_reroll_cost(s), RC.can_reroll_boss(s)), (0, True),
       "T2/boss 次数用尽仍可免费重骰")
    r = RC.reroll_boss(s)
    eq((r["cost"], s["bossRerolls"], s["bossFreeRerolls"]), (0, 2, 0),
       "T2/boss 免费重骰不占次数")
    eq(s["bossNext"] != "the_eye", True, "T2/boss 换了词条")
    eq((RC.boss_reroll_cost(s), RC.can_reroll_boss(s)), (35, False),
       "T2/boss 免费用完恢复原价/次数上限")
    # 非 Boss 关（没有预告）不生效
    s = _mk_tag_full(tags=["boss"], blindNo=1)
    s["phase"] = "shop"
    rec("T2/boss 没有预告时不可用", not RC.can_reroll_boss(s))


def t_tag_d2_money():
    """T2 钱类标签：熟手按出牌数、废料按未用弃牌、Top-up 造 2 张普通小丑。"""
    if _need_tags("tag/money"):
        return
    s = _mk_tag_full(money=0)
    s["playCount"] = 7
    RC.gain_tag(s, "handy", 0, CFG)
    eq(s["money"], 7, "T2/handy 本局 7 手 → +$7")
    s["money"] = 0
    s["unusedDiscards"] = 4
    RC.gain_tag(s, "garbage", 0, CFG)
    eq(s["money"], 4, "T2/garbage 4 次未用弃牌 → +$4")
    # 结算累计：本关剩 3 弃牌 → unusedDiscards +3
    s = _mk_tag_full(money=0, hands=0, discards=3, blindNo=0, phase="shop")
    RC._settle_blind(s, CFG)
    eq(s["unusedDiscards"], 3, "T2 结算累计未用弃牌 3")
    s["money"] = 0
    RC.gain_tag(s, "garbage", 0, CFG)
    eq(s["money"], 3, "T2/garbage 吃结算累计值 +$3")
    # Top-up
    s = _mk_tag_full(money=0)
    n0 = len(s["jokers"])
    RC.gain_tag(s, "topup", 0, CFG)
    eq(len(s["jokers"]), n0 + 2, "T2/topup 造 2 张普通小丑")
    rec("T2/topup 全是 common",
        all(_rarity_probe(j["id"]) == "common" for j in s["jokers"]))
    s = _mk_tag_full(money=0)
    s["jokers"] = [{"uid": i + 1, "id": "rg_joker", "g": []} for i in range(5)]
    s["jokerSeq"] = 6
    n0 = len(s["jokers"])
    RC.gain_tag(s, "topup", 0, CFG)
    eq(len(s["jokers"]), n0, "T2/topup 槽满不再造卡")


def t_tag_d2_compat():
    """T2 兼容：原 8 标签零漂移、立体 Boss 双倍、双倍复制新标签、旧会话/跨系统。"""
    if _need_tags("tag/compat"):
        return
    # 原 8 标签抽样零漂移
    s = _mk_tag_full(tags=["investment"], blindNo=2, money=0, hands=0,
                     phase="shop")
    RC._settle_blind(s, CFG)
    eq(s["money"], 30, "T2/compat investment 仍 +$25")
    s = _mk_tag_full(tags=["juggler"], handBonus=0)
    RC._advance_blind(s, CFG)
    eq((s["handBonus"], s["tags"]), (3, []), "T2/compat juggler 仍 +3 手牌")
    s = _mk_tag_full(tags=["d6"], money=0, phase="shop")
    RC._open_shop(s, CFG)
    eq(s["rerollCost"], 0, "T2/compat d6 仍免费重掷")
    s = _mk_tag_full(tags=["economy"], money=10)
    RC.gain_tag(s, "economy", 0, CFG)
    eq(s["money"], 20, "T2/compat economy 仍翻倍")
    # 立体牌组：Boss 结算后获得双倍标签
    s = _nd("anaglyph")
    s["blindNo"], s["hands"], s["phase"] = 2, 0, "shop"
    s["tags"] = []
    RC._settle_blind(s, CFG)
    eq(s["tags"], ["double"], "T2/立体 Boss 击败获得双倍标签")
    eq(s["doubleTag"], True, "T2/立体双倍标签标记生效")
    # 双倍复制 T2 新标签：先拿到双倍标记，再跳过必得 2 个（主+复制）
    s = _mk_tag_full(tags=[])
    RC.gain_tag(s, "double", 0, CFG)
    r = RC.skip_blind(s, CFG)
    eq(len(r["tags"]), 2, "T2/double 复制新标签池有效")
    rec("T2/double 两个标签都来自 24 全表",
        all(x in TCFG for x in r["tags"]), repr(r["tags"]))
    # 旧会话（无 tagDefs/新计数）载入/读取不炸
    old = mk([C(7, 0)])
    old.pop("tagDefs", None)
    eq((RC.tag_pool(old), RC._draw_tag(old)), ([], ""),
       "T2/旧会话无标签池安全兜底")
    # 与 Voucher/Stake/补充包同场：新标签 + 各系统一起开店不冲突
    s = RC.new_session(4242, "t", CFG, tcfg=TCFG, ccfg=CCFG, vcfg=VCFG,
                       scfg=SCFG, stake="purple", pcfg=PCFG,
                       dcfg=DCFG, deck="magic")
    RC.gain_tag(s, "standard", 0, CFG)
    RC.gain_tag(s, "voucher", 0, CFG)
    s["phase"] = "shop"
    RC._open_shop(s, CFG)
    sv = RC.shop_view(s, CFG)
    rec("T2 与 Voucher/Stake/包同场不冲突",
        bool(sv["packs"]) and bool(sv.get("voucher")),
        "packs=%d vouch=%r" % (len(sv["packs"]),
                               bool(sv.get("voucher"))))
    # public_state 下发新标签（icon/name 可读）
    s = _mk_tag_full(tags=["standard", "negative"])
    ps = RG.public_state(s)
    eq([t["id"] for t in ps["tags"]], ["standard", "negative"],
       "T2/public_state 下发新标签")
    rec("T2 标签 pub 有名字/图标",
        all(t.get("name") and t.get("icon") is not None for t in ps["tags"]))


def _rarity_probe(jid):
    return str((CFG.get(jid) or {}).get("rarity") or "common")


def t_decks_file():
    if not FILE_D:
        rec("decks 文件可读", False, "data/rogue_decks.json 缺失/损坏")
        return
    rec("decks 文件可读", True)
    eq([d.get("id") for d in FILE_D],
       ["normal", "red", "yellow", "blue", "black", "painted", "green",
        "magic", "nebula", "ghost", "abandoned", "checkered", "zodiac",
        "anaglyph", "plasma", "erratic"],
       "decks normal + Balatro 15 套 ID 与顺序")
    want = {
        "normal": {}, "red": {"discards": 1}, "yellow": {"money_start": 10},
        "blue": {"hands": 1}, "black": {"joker_slots": 1, "hands": -1},
        "painted": {"hand_size": 2, "joker_slots": -1}, "green": {},
        "magic": {}, "nebula": {"consumable_slots": -1}, "ghost": {},
        "abandoned": {}, "checkered": {}, "zodiac": {}, "anaglyph": {},
        "plasma": {}, "erratic": {},
    }
    for d in FILE_D:
        did = d.get("id")
        eq(d.get("effect"), "deck_stats", "deck/%s effect=deck_stats" % did)
        eq(d.get("param") or {}, want.get(did), "deck/%s param 原值" % did)
        rec("deck/%s 有名称/说明/颜色" % did,
            bool(d.get("name")) and bool(d.get("desc"))
            and str(d.get("color", "")).startswith("#"))
    # D2 扩展字段词表逐套锁死（id → 必含字段）
    flame = {
        "green": {"no_interest": True, "round_end_hand_money": 2,
                  "round_end_discard_money": 1},
        "magic": {"start_vouchers": ["crystal_ball"],
                  "start_consumables": ["the_fool", "the_fool"]},
        "nebula": {"start_vouchers": ["telescope"]},
        "ghost": {"shop_spectral": True, "start_consumables": ["hex"]},
        "abandoned": {"build": "abandoned"},
        "checkered": {"build": "checkered"},
        "zodiac": {"start_vouchers": ["tarot_merchant", "planet_merchant",
                                      "overstock"]},
        "anaglyph": {"boss_tag": "double"},
        "plasma": {"plasma": True, "blind_scale": 2},
        "erratic": {"build": "erratic"},
    }
    bad = []
    for did, fields in flame.items():
        d = DCFG.get(did) or {}
        for k, v in fields.items():
            if d.get(k) != v:
                bad.append("%s.%s=%r" % (did, k, d.get(k)))
    rec("decks D2 扩展字段全表合法", not bad, "; ".join(bad[:8]))


def t_decks():
    """六套牌组的引擎效果：红/蓝/黄/黑/彩绘 + 普通/旧会话/未知 ID 兜底。"""
    if not DCFG:
        rec("decks 配置可用", False, "DCFG 为空")
        return
    def nd(did):
        return RC.new_session(12345, "t", CFG, dcfg=DCFG, deck=did)

    s = nd("normal")
    eq((s["money"], s["hands"], s["discards"], len(s["hand"]),
        RC.effective_joker_slots(s)),
       (4, 4, 3, 8, 5), "deck/normal 基础 4钱4手3弃8牌5槽")
    eq(s["deckId"], "normal", "deck/normal deckId")

    s = nd("red")
    eq(s["discards"], 4, "deck/red 首关弃牌 4")
    RC._advance_blind(s, CFG)
    eq(s["discards"], 4, "deck/red 下一关仍 4 弃牌")

    s = nd("blue")
    eq(s["hands"], 5, "deck/blue 首关出牌 5")
    RC._advance_blind(s, CFG)
    eq(s["hands"], 5, "deck/blue 下一关仍 5 出牌")

    s = nd("yellow")
    eq(s["money"], 14, "deck/yellow 开局 $14")

    s = nd("black")
    eq((s["hands"], RC.effective_joker_slots(s)), (3, 6),
       "deck/black 3 手 / 6 槽")
    s["jokers"] = [{"uid": i + 1, "id": "x", "g": []} for i in range(5)]
    rec("deck/black 5 张时还能再收 1 张", RC._can_add_joker(s))
    s["jokers"].append({"uid": 6, "id": "x", "g": []})
    rec("deck/black 6 张时槽满", not RC._can_add_joker(s))

    s = nd("painted")
    eq((len(s["hand"]), RC.effective_joker_slots(s)), (10, 4),
       "deck/painted 开局 10 手牌 / 4 槽")
    s["jokers"] = [{"uid": i + 1, "id": "x", "g": []} for i in range(3)]
    rec("deck/painted 3 张时还能再收 1 张", RC._can_add_joker(s))
    s["jokers"].append({"uid": 4, "id": "x", "g": []})
    rec("deck/painted 4 张时槽满", not RC._can_add_joker(s))
    RC._advance_blind(s, CFG)
    eq(len(s["hand"]), 10, "deck/painted 下一关仍 10 手牌")

    old = RC.new_session(12345, "t", CFG)
    eq((old["deckId"], old["hands"], old["discards"],
        RC.effective_joker_slots(old), RC.deck_info(old)["id"]),
       ("normal", 4, 3, 5, "normal"), "deck/旧会话默认普通牌组")
    unk = RC.new_session(12345, "t", CFG, dcfg=DCFG, deck="bogus")
    eq((unk["deckId"], unk["hands"], unk["discards"]), ("normal", 4, 3),
       "deck/未知 ID 回落普通牌组")

    ps = RG.public_state(nd("red"))
    eq((ps["deck"]["id"], ps["deck"]["name"], ps["deck"]["param"]),
       ("red", "红牌组", {"discards": 1}), "deck/public_state 下发红牌组")

    class _H(object):
        def _json(self, obj, status=200):
            self.obj = obj
            self.status = status
    h = _H()
    RG.rogue_decks(h, {})
    eq([d["id"] for d in h.obj["decks"]],
       ["normal", "red", "yellow", "blue", "black", "painted", "green",
        "magic", "nebula", "ghost", "abandoned", "checkered", "zodiac",
        "anaglyph", "plasma", "erratic"],
       "deck/decks 列表接口 normal + 15 套顺序")


def t_tags_file():
    """data/rogue_tags.json 全量 24 标签词表校验 + G7 标签向量存在性。"""
    if _need_tags("tags.json 校验"):
        return
    path = os.path.join(ROOT, "data", "rogue_tags.json")
    with open(path, encoding="utf-8") as f:
        raw = json.load(f)
    rows = raw["tags"] if isinstance(raw, dict) and "tags" in raw else raw
    rec("tags.json 是 dict{tags:[...]} 且含 meta", isinstance(raw, dict)
        and isinstance(rows, list) and isinstance(raw.get("meta"), dict),
        "n=%d" % (len(rows) if isinstance(rows, list) else -1))
    ids = [r.get("id") for r in rows if isinstance(r, dict)]
    rec("tags.json 24 标签 id 齐全无重复", sorted(ids) == sorted(TAG_EFFECTS),
        "n=%d" % len(ids))
    bad = []
    for r in rows:
        tid = r.get("id", "?")
        if r.get("effect") != TAG_EFFECTS.get(tid):
            bad.append("%s effect=%r" % (tid, r.get("effect")))
        for k in ("name", "desc"):
            if not isinstance(r.get(k), str) or not r[k]:
                bad.append("%s %s 缺失" % (tid, k))
        if not isinstance(r.get("param"), dict):
            bad.append("%s param 非 dict" % tid)
        if "icon" in r and not isinstance(r["icon"], str):
            bad.append("%s icon=%r" % (tid, r["icon"]))
        if "min_ante" in r and (not isinstance(r["min_ante"], int)
                                or r["min_ante"] < 1):
            bad.append("%s min_ante=%r" % (tid, r["min_ante"]))
        if "weight" in r and (not isinstance(r["weight"], int)
                              or r["weight"] < 0):
            bad.append("%s weight=%r" % (tid, r["weight"]))
    rec("tags.json effect/字段合法", not bad, "; ".join(bad[:8]))
    eq((TCFG["investment"].get("param", {}).get("money"),
        TCFG["juggler"].get("param", {}).get("amount"),
        TCFG["orbital"].get("param", {}).get("chips"),
        TCFG["orbital"].get("param", {}).get("mult"),
        TCFG["economy"].get("param", {}).get("cap"),
        TCFG["speed"].get("param", {}).get("per"),
        TCFG["speed"].get("param", {}).get("min")),
       (25, 3, 30, 3, 40, 5, 5), "tags.json 原八标签参数与拍板口径一致")
    eq((TCFG["standard"].get("param", {}).get("kind"),
        TCFG["standard"].get("param", {}).get("mega"),
        TCFG["charm"].get("param", {}).get("kind"),
        TCFG["meteor"].get("param", {}).get("kind"),
        TCFG["buffoon"].get("param", {}).get("kind"),
        TCFG["ethereal"].get("param", {}).get("kind"),
        TCFG["ethereal"].get("param", {}).get("mega"),
        TCFG["topup"].get("param", {}).get("n"),
        TCFG["uncommon"].get("param", {}).get("rarity"),
        TCFG["rare"].get("param", {}).get("rarity"),
        TCFG["negative"].get("param", {}).get("ed")),
       ("card", True, "tarot", "planet", "joker", "spectral", False,
        2, "uncommon", "rare", "negative"),
       "tags.json T2 包/造卡/稀有度/版本参数照 wiki")
    snap = RC.tag_defs(TCFG)
    rec("tag_defs 快照含 effect/param/min_ante/weight",
        all(snap[i].get("effect") == TAG_EFFECTS[i]
            and isinstance(snap[i].get("param"), dict)
            and isinstance(snap[i].get("min_ante"), int)
            and isinstance(snap[i].get("weight"), int)
            for i in TAG_EFFECTS), "n=%d" % len(snap))
    # G7：gen_vectors 产出 ≥2 条标签后状态向量（轨道升级改 handLevels）
    pv = os.path.join(ROOT, "tools", "preview_vectors.json")
    if os.path.exists(pv):
        with open(pv, encoding="utf-8") as f:
            vecs = json.load(f)["vectors"]
        tv = [v for v in vecs if "标签" in str(v.get("name", ""))]
        rec("G7 向量含标签后状态组（≥2 条）", len(tv) >= 2, "n=%d" % len(tv))
    else:
        skip("G7 向量含标签后状态组", "tools/preview_vectors.json 未生成")


# ================================================================
# 6.8 P7-3 消耗品（星球/塔罗 ×2 槽 + 补充包）
# ================================================================

PLANET_SPEC = {
    "pluto": ("high_card", 10, 1), "mercury": ("pair", 15, 1),
    "uranus": ("two_pair", 20, 1), "venus": ("trips", 20, 2),
    "saturn": ("straight", 30, 3), "jupiter": ("flush", 15, 2),
    "earth": ("full_house", 25, 2), "mars": ("quads", 30, 3),
    "neptune": ("straight_flush", 40, 4),
}
TAROT_SPEC = {
    "the_star": ("suit_convert", {"suit": 3, "max": 3}),
    "the_moon": ("suit_convert", {"suit": 2, "max": 3}),
    "the_sun": ("suit_convert", {"suit": 1, "max": 3}),
    "the_world": ("suit_convert", {"suit": 0, "max": 3}),
    "strength": ("rank_up", {"max": 2}),
    "the_hermit": ("money_double", {"cap": 20}),
    "temperance": ("sell_value", {"cap": 50}),
    "the_fool": ("copy_last", {}),
    "the_hanged_man": ("destroy_cards", {"max": 2}),
    # P7-4 增强类塔罗 9 张（wiki 原表）+ 蜡封类 4 张
    "the_magician": ("apply_enh", {"enh": "lucky", "max": 2}),
    "the_empress": ("apply_enh", {"enh": "mult", "max": 2}),
    "the_hierophant": ("apply_enh", {"enh": "bonus", "max": 2}),
    "the_lovers": ("apply_enh", {"enh": "wild", "max": 1}),
    "the_chariot": ("apply_enh", {"enh": "steel", "max": 1}),
    "justice": ("apply_enh", {"enh": "glass", "max": 1}),
    "the_devil": ("apply_enh", {"enh": "gold", "max": 1}),
    "the_tower": ("apply_enh", {"enh": "stone", "max": 1}),
    "wheel_of_fortune": ("wheel_edition", {}),
    "talisman": ("apply_seal", {"seal": "gold", "max": 1}),
    "deja_vu": ("apply_seal", {"seal": "red", "max": 1}),
    "trance": ("apply_seal", {"seal": "blue", "max": 1}),
    "medium": ("apply_seal", {"seal": "purple", "max": 1}),
}
# S2 幻灵全表（Balatro 18 + 本站静音键 = 19 行；wiki 2026-11-17 复核）
# Talisman/Deja Vu/Trance/Medium 因塔罗表已有同名本地卡，幻灵版用 sp_ 前缀 id。
SPECTRAL_SPEC = {
    "immolate": ("destroy_random", {"count": 5, "money": 20}),
    "sigil": ("suit_random", {}),
    "cryptid": ("copy_card", {"copies": 2, "max": 1}),
    "mute": ("boss_null", {}),
    "black_hole": ("hand_level_all", {"levels": 1}),
    "familiar": ("random_enhanced",
                  {"destroy": 1, "add": 3, "ranks": "face"}),
    "grim": ("random_enhanced", {"destroy": 1, "add": 2, "ranks": "ace"}),
    "incantation": ("random_enhanced",
                     {"destroy": 1, "add": 4, "ranks": "numbered"}),
    "sp_talisman": ("apply_seal", {"seal": "gold", "max": 1}),
    "aura": ("apply_edition", {"editions": ["foil", "holo", "poly"], "max": 1}),
    "wraith": ("create_joker", {"rarity": "rare", "money_set": 0}),
    "ouija": ("rank_random", {"hand_size": -1}),
    "ectoplasm": ("joker_negative", {"hand_size": -1}),
    "ankh": ("copy_joker_wipe", {}),
    "sp_deja_vu": ("apply_seal", {"seal": "red", "max": 1}),
    "hex": ("joker_edition_wipe", {"ed": "poly"}),
    "sp_trance": ("apply_seal", {"seal": "blue", "max": 1}),
    "sp_medium": ("apply_seal", {"seal": "purple", "max": 1}),
    "the_soul": ("create_joker",
                  {"rarity": "legendary", "must_have_room": True,
                   "ignore_pool": True}),
}
# PC：包 id/kind 映射收进 PACK_IDS（文件顶部）与 data/rogue_packs.json 权威，
# 旧 PACK_KIND_ORDER/PACK_KIND_KIND 常量随之退役。


def _need_cons(tag):
    if FILE_C is None:
        skip(tag, "data/rogue_consumables.json 尚未产出")
        return True
    return False


def t_consumables_file():
    if _need_cons("consumables.json 词表校验"):
        return
    path = os.path.join(ROOT, "data", "rogue_consumables.json")
    with open(path, encoding="utf-8") as f:
        raw = json.load(f)
    rec("consumables.json 是 dict{planets,tarots,spectrals} 且含 meta",
        isinstance(raw, dict) and isinstance(raw.get("meta"), dict)
        and isinstance(raw.get("planets"), list) and isinstance(raw.get("tarots"), list)
        and isinstance(raw.get("spectrals"), list))
    planets = {r.get("id"): r for r in raw.get("planets") or []}
    tarots = {r.get("id"): r for r in raw.get("tarots") or []}
    spectrals = {r.get("id"): r for r in raw.get("spectrals") or []}
    eq(sorted(planets), sorted(PLANET_SPEC), "consumables 星球 9 张 id 全表")
    eq(sorted(tarots), sorted(TAROT_SPEC), "consumables 塔罗 22 张 id 全表")
    eq(sorted(spectrals), sorted(SPECTRAL_SPEC), "consumables 幻灵 19 行 id 全表（Balatro 18 + mute）")
    allowed = {"id", "name", "desc", "kind", "effect", "param", "icon",
               "weight", "requires"}
    bad = []
    for rows, kind, spec in ((planets, "planet", PLANET_SPEC),
                             (tarots, "tarot", TAROT_SPEC),
                             (spectrals, "spectral", SPECTRAL_SPEC)):
        for cid in spec:
            if kind == "planet":
                ht, ch, mu = spec[cid]
                eff = "hand_level"
                param = {"handType": ht, "chips": ch, "mult": mu}
            else:
                eff, param = spec[cid]
            r = rows.get(cid) or {}
            if set(r) - allowed:
                bad.append("%s 超纲字段 %r" % (cid, sorted(set(r) - allowed)))
            for k in ("id", "name", "desc", "kind", "effect", "param", "icon"):
                if k not in r:
                    bad.append("%s 缺 %s" % (cid, k))
            if r.get("kind") != kind:
                bad.append("%s kind=%r" % (cid, r.get("kind")))
            if r.get("effect") != eff or r.get("param") != param:
                bad.append("%s effect/param=%r/%r" % (cid, r.get("effect"), r.get("param")))
            if not isinstance(r.get("icon"), str) or not r["icon"]:
                bad.append("%s icon 空" % cid)
    rec("consumables.json 字段/effect/param 全表合法", not bad, "; ".join(bad[:8]))
    # S2：总池 = 星球 9 + 塔罗 22 + 幻灵 19（幻灵只进幻灵包，货架池仍 31）
    pool = RC._cpool(mk([C(7, 0)], ccfg=CCFG))
    eq(len(pool), 50, "consumables 总池 50 张（9 星球 + 22 塔罗 + 19 幻灵）")
    rec("consumables 总池含新塔罗",
        all(x in pool for x in ("wheel_of_fortune", "the_empress", "medium")))
    eq(len(RC._shelf_pool(mk([C(7, 0)], ccfg=CCFG))), 31,
       "consumables $3 货架池 31 张（幻灵不进单张货架）")
    vp = os.path.join(ROOT, "tools", "preview_vectors.json")
    if os.path.exists(vp):
        with open(vp, encoding="utf-8") as f:
            vecs = json.load(f).get("vectors") or []
        cs = [v for v in vecs if isinstance(v, dict) and v.get("consumableState")]
        pl = [v for v in cs
              if (CCFG.get(v["consumableState"].get("used")) or {}).get("kind") == "planet"]
        ta = [v for v in cs
              if (CCFG.get(v["consumableState"].get("used")) or {}).get("kind") == "tarot"]
        rec("G7 向量含星球升级后预览（≥2 条）", len(pl) >= 2, "n=%d" % len(pl))
        rec("G7 向量含塔罗改牌后预览（≥2 条）", len(ta) >= 2, "n=%d" % len(ta))


def t_consumable_sell():
    """2026-11-15 用户问「塔罗能卖么」：Balatro 同款——盲注/商店随时可卖，
    卖价 = 基础买价÷2 向下最低 $1（塔罗/星球 $1、幻灵 $2），只腾槽不触发效果。"""
    if _need_cons("消耗品卖出"):
        return
    s = mk_cons([C(2, 0)], ids=["mercury", "cryptid"], money=5)
    r = RC.sell_consumable(s, 1)
    eq((r["id"], r["gain"], s["money"], len(s["consumables"])),
       ("mercury", 1, 6, 1), "sell 塔罗卖 $1 并离槽")
    eq((s["tarotsUsed"], s["planetsUsed"], s.get("lastConsumable")),
       (0, 0, ""), "sell 不记使用计数/不覆盖 lastConsumable")
    r = RC.sell_consumable(s, 2)
    eq((r["id"], r["gain"], s["money"], len(s["consumables"])),
       ("cryptid", 2, 8, 0), "sell 幻灵卖 $2 并离槽")
    for ph in ("blind", "shop"):
        s = mk_cons([C(2, 0)], ids=["mercury"], money=0)
        s["phase"] = ph
        RC.sell_consumable(s, 1)
        eq(s["money"], 1, "sell %s 阶段可卖" % ph)
    s = mk_cons([C(2, 0)], ids=["mercury"], money=0)
    RC.sell_consumable(s, 1)
    if raises_ve(RC.sell_consumable, s, 1) is None:
        rec("sell 已卖 uid 拒绝", False, "未抛错")
    else:
        rec("sell 已卖 uid 拒绝", True)
    s = mk_cons([C(2, 0)], ids=["mercury"])
    s["phase"] = "over"
    if raises_ve(RC.sell_consumable, s, 1) is None:
        rec("sell 终局拒绝", False, "未抛错")
    else:
        rec("sell 终局拒绝", True)
    s = mk([C(2, 0)])                          # 旧会话无 cdefs
    s["consumables"] = [{"uid": 1, "id": "mercury"}]
    if raises_ve(RC.sell_consumable, s, 1) is None:
        rec("sell 旧会话无 cdefs 拒绝", False, "未抛错")
    else:
        rec("sell 旧会话无 cdefs 拒绝", True)


def t_planet_cards():
    if _need_cons("星球 9 张"):
        return
    hand = [C(2, 0), C(3, 1), C(4, 2), C(5, 3), C(6, 0)]
    for cid, (ht, ch, mu) in sorted(PLANET_SPEC.items()):
        s = mk_cons(hand, ids=[cid])
        base = dict(s["handLevels"][ht])
        res = RC.use_consumable(s, JCFG, 1)
        eq(s["handLevels"][ht], {"chips": base["chips"] + ch,
                                 "mult": base["mult"] + mu},
           "planet/%s %s +%d 筹码 +%d 倍率" % (cid, ht, ch, mu))
        eq(s["handLevelNums"][ht], 2, "planet/%s 等级号 +1" % cid)
        eq(len(s["consumables"]), 0, "planet/%s 用后离槽" % cid)
        eq(res["detail"]["handType"], ht, "planet/%s detail.handType" % cid)
    # 星球在商店阶段可用（Balatro 同款：随时升级）
    s = mk_cons(hand, ids=["mercury"])
    s["phase"] = "shop"
    RC.use_consumable(s, JCFG, 1)
    eq(s["handLevels"]["pair"]["chips"], 10 + 15,
       "planet 商店阶段可用")
    # 未知 uid / 旧会话无 cdefs 的兼容拒绝
    if raises_ve(RC.use_consumable, mk_cons(hand, ids=["pluto"]), JCFG, 99) is None:
        rec("planet 未知 uid 拒绝", False, "未抛错")
    else:
        rec("planet 未知 uid 拒绝", True)
    s = mk(hand)                                  # 不带 ccfg（旧会话）
    s["consumables"] = [{"uid": 1, "id": "mercury"}]
    if raises_ve(RC.use_consumable, s, JCFG, 1) is None:
        rec("planet 旧会话无 cdefs 拒绝", False, "未抛错")
    else:
        rec("planet 旧会话无 cdefs 拒绝", True)


def t_tarot_suits():
    if _need_cons("塔罗改花色"):
        return
    hand = [C(2, 0), C(3, 1), C(4, 2), C(9, 3)]
    for cid, (_, param) in sorted(TAROT_SPEC.items()):
        if param.get("suit") is None:
            continue
        s = mk_cons(hand, ids=[cid])
        RC.use_consumable(s, JCFG, 1, [0, 1, 2])
        eq([c["s"] for c in s["hand"]], [param["suit"]] * 3 + [3],
           "tarot/%s 最多 3 张转花色 %d" % (cid, param["suit"]))
        if raises_ve(RC.use_consumable, mk_cons(hand, ids=[cid]), JCFG, 1,
                     [0, 1, 2, 3]) is None:
            rec("tarot/%s 超过 3 张拒绝" % cid, False, "未抛错")
        else:
            rec("tarot/%s 超过 3 张拒绝" % cid, True)
        s = mk_cons(hand, ids=[cid])
        s["phase"] = "shop"
        if raises_ve(RC.use_consumable, s, JCFG, 1, [0]) is None:
            rec("tarot/%s 商店阶段拒绝" % cid, False, "未抛错")
        else:
            rec("tarot/%s 商店阶段拒绝" % cid, True)


def t_tarot_strength():
    if _need_cons("塔罗升点"):
        return
    s = mk_cons([C(13, 0), C(14, 1), C(7, 2), C(2, 3)], ids=["strength"])
    RC.use_consumable(s, JCFG, 1, [0, 1])
    eq([c["r"] for c in s["hand"]], [14, 2, 7, 2], "tarot/strength K→A、A→2 回绕")
    if raises_ve(RC.use_consumable, mk_cons([C(13, 0), C(14, 1), C(7, 2)],
                                            ids=["strength"]), JCFG, 1,
                 [0, 1, 2]) is None:
        rec("tarot/strength 超过 2 张拒绝", False, "未抛错")
    else:
        rec("tarot/strength 超过 2 张拒绝", True)
    s = mk_cons([C(7, 0)], ids=["strength"])
    s["phase"] = "shop"
    if raises_ve(RC.use_consumable, s, JCFG, 1, [0]) is None:
        rec("tarot/strength 商店阶段拒绝", False, "未抛错")
    else:
        rec("tarot/strength 商店阶段拒绝", True)


def t_tarot_money():
    if _need_cons("塔罗钱类"):
        return
    for money, want in ((5, 10), (15, 30), (30, 50), (0, 0)):
        s = mk_cons([C(7, 0)], ids=["the_hermit"], money=money)
        RC.use_consumable(s, JCFG, 1)
        eq(s["money"], want, "tarot/hermit $%d→$%d（增量上限 20）" % (money, want))
    s = mk_cons([C(7, 0)], ids=["the_hermit"], money=7)
    s["phase"] = "shop"
    RC.use_consumable(s, JCFG, 1)
    eq(s["money"], 14, "tarot/hermit 商店阶段可用")
    # Temperance：卖价总和；用高价假配置验证 $50 上限
    s = mk_cons([C(7, 0)], ids=["temperance"], jokers=["rg_joker"], money=10)
    RC.use_consumable(s, JCFG, 1)
    eq(s["money"], 11, "tarot/temperance 卖价总和 +$1")
    fake = {"rg_joker": {"id": "rg_joker", "cost": 2},
            "big": {"id": "big", "cost": 200}}
    s = mk_cons([C(7, 0)], ids=["temperance"], jokers=["rg_joker"], money=10)
    s["jokers"].append({"uid": 2, "id": "big", "g": []})
    RC.use_consumable(s, fake, 1)
    eq(s["money"], 60, "tarot/temperance 上限 $50（卖价 1+100→50）")


def t_tarot_fool():
    if _need_cons("愚者"):
        return
    # 2026-11-15 按 Balatro 原版：愚者复制上一张塔罗/星球「卡」到槽，不立即执行效果
    s = mk_cons([C(7, 0), C(7, 1), C(3, 2)], ids=["mercury", "the_fool"])
    b = dict(s["handLevels"]["pair"])
    RC.use_consumable(s, JCFG, 1)                     # 水星 +15/+1
    after = dict(s["handLevels"]["pair"])
    r = RC.use_consumable(s, JCFG, 2)                 # 愚者复制水星（不执行）
    eq(s["handLevels"]["pair"], after, "tarot/fool 不立即执行星球效果")
    eq([c["id"] for c in s["consumables"]], ["mercury"], "tarot/fool 复制水星进槽")
    eq(r["detail"].get("copied"), "mercury", "tarot/fool detail.copied=mercury")
    eq(s["lastConsumable"], "mercury", "tarot/fool 不覆盖 lastConsumable")
    uid = s["consumables"][0]["uid"]
    RC.use_consumable(s, JCFG, uid)                   # 用副本
    eq(s["handLevels"]["pair"], {"chips": after["chips"] + 15, "mult": after["mult"] + 1},
       "tarot/fool 复制出的水星可用（+15/+1）")
    eq(s["handLevelNums"]["pair"], 3, "tarot/fool 副本升级后 L3")
    # 复制目标类塔罗：先复制，再用副本选牌
    s = mk_cons([C(2, 0), C(3, 1), C(4, 2), C(5, 3)], ids=["the_sun", "the_fool"])
    RC.use_consumable(s, JCFG, 1, [0, 1])
    RC.use_consumable(s, JCFG, 2)                     # 复制太阳
    eq([c["s"] for c in s["hand"]], [1, 1, 2, 3], "tarot/fool 不立即执行改花色")
    uid = s["consumables"][0]["uid"]
    RC.use_consumable(s, JCFG, uid, [2, 3])
    eq([c["s"] for c in s["hand"]], [1, 1, 1, 1], "tarot/fool 副本可改花色")
    # 不能复制幻灵（隐生）；幻灵也不覆盖 lastConsumable
    s = mk_cons([C(2, 0), C(3, 1)], ids=["cryptid", "the_fool"])
    RC.use_consumable(s, JCFG, 1, [0])
    eq(s.get("lastConsumable") or "", "", "spectral 不覆盖 lastConsumable")
    s["lastConsumable"] = "cryptid"                   # 模拟旧会话脏值
    msg = raises_ve(RC.use_consumable, s, JCFG, 2)
    rec("tarot/fool 不能复制幻灵", msg is not None and "幻灵" in msg, str(msg))
    # 无上一张 / 上一张是愚者 → 拒绝
    if raises_ve(RC.use_consumable, mk_cons([C(7, 0)], ids=["the_fool"]),
                 JCFG, 1) is None:
        rec("tarot/fool 无上一张拒绝", False, "未抛错")
    else:
        rec("tarot/fool 无上一张拒绝", True)
    s = mk_cons([C(2, 0)], ids=["the_fool"])
    s["lastConsumable"] = "the_fool"
    if raises_ve(RC.use_consumable, s, JCFG, 1) is None:
        rec("tarot/fool 不复制自身", False, "未抛错")
    else:
        rec("tarot/fool 不复制自身", True)


def t_tarot_hanged_man():
    if _need_cons("倒吊人"):
        return
    hand8 = [C(3, 0), C(4, 1), C(7, 2), C(7, 3), C(9, 0), C(10, 1), C(2, 2), C(5, 3)]
    s = mk_cons(hand8, ids=["the_hanged_man"], deck=[])
    RC.use_consumable(s, JCFG, 1, [0, 1])
    eq(len(s["hand"]), 6, "tarot/hanged_man 手牌变少 8→6")
    eq(s["deck"], [], "tarot/hanged_man 牌堆不回收")
    r = play(s, [0, 1])                       # 余牌 [7,7,9,10,2,5] 出对子
    eq(r["score"], (10 + 7 + 7) * 2, "tarot/hanged_man 后续计分正确 48")
    if raises_ve(RC.use_consumable, mk_cons(hand8, ids=["the_hanged_man"]),
                 JCFG, 1, [0, 1, 2]) is None:
        rec("tarot/hanged_man 超过 2 张拒绝", False, "未抛错")
    else:
        rec("tarot/hanged_man 超过 2 张拒绝", True)
    s = mk_cons([C(7, 0)], ids=["the_hanged_man"])
    s["phase"] = "shop"
    if raises_ve(RC.use_consumable, s, JCFG, 1, [0]) is None:
        rec("tarot/hanged_man 商店阶段拒绝", False, "未抛错")
    else:
        rec("tarot/hanged_man 商店阶段拒绝", True)


def t_consumable_slots():
    if _need_cons("消耗品槽上限"):
        return
    # 槽满：买消耗品 / 买补充包 / 开包 三入口全拒绝
    s = mk_cons([C(7, 0)], ids=["pluto", "mercury"])
    force_shop(s, JCFG)
    s["money"] = 100
    cid = (RC.shop_view(s, JCFG)["consumables"] or [{}])[0].get("id")
    if cid and raises_ve(RC.shop_action, s, JCFG, "buy", cid) is None:
        rec("slots 槽满买消耗品拒绝", False, "未抛错")
    else:
        rec("slots 槽满买消耗品拒绝", bool(cid))
    if raises_ve(RC.shop_action, s, JCFG, "buy_pack", 0) is None:
        rec("slots 槽满买补充包拒绝", False, "未抛错")
    else:
        rec("slots 槽满买补充包拒绝", True)
    s["pendingPack"] = [{"cid": cid or "pluto"}]
    if raises_ve(RC.open_pack, s, 0) is None:
        rec("slots 槽满开补充包拒绝", False, "未抛错")
    else:
        rec("slots 槽满开补充包拒绝", True)
    # 正常购买：$3、进槽、货架移除
    s = mk([C(7, 0)], ccfg=CCFG, money=10)
    force_shop(s, JCFG)
    s["money"] = 10
    c = (RC.shop_view(s, JCFG)["consumables"] or [None])[0]
    if not c:
        rec("slots 商店有消耗品在售", False, "无")
        return
    rec("slots 商店有消耗品在售", True)
    eq(c["cost"], 3, "slots 消耗品定价 $3")
    RC.shop_action(s, JCFG, "buy", c["id"])
    eq(s["money"], 7, "slots 买消耗品扣 $3")
    eq([x["id"] for x in s["consumables"]], [c["id"]], "slots 买消耗品进槽")
    eq(s["shopConsumable"], "", "slots 买后货架移除")
    if raises_ve(RC.shop_action, s, JCFG, "buy", "nope") is None:
        rec("slots 未知商品拒绝", False, "未抛错")
    else:
        rec("slots 未知商品拒绝", True)
    # 商店消耗品/补充包 seed 派生：同 seed 同状态同货
    a = RC.new_session(777, "a", JCFG, ccfg=CCFG)
    b = RC.new_session(777, "b", JCFG, ccfg=CCFG)
    force_shop(a, JCFG)
    force_shop(b, JCFG)
    eq((a["shopConsumable"], a["shopPacks"]), (b["shopConsumable"], b["shopPacks"]),
       "slots 消耗品/补充包同 seed 确定性")


def t_pack():
    """P7-3 补充包基础流（PC 适配：包位 = shopPacks 数组；3 张选 1 的旧口径
    语义不变）。包位内容用 _force_slot 定格，消除随机抽包干扰。"""
    if _need_cons("补充包"):
        return
    s = mk([C(7, 0)], ccfg=CCFG, pcfg=PCFG, money=100)
    force_shop(s, JCFG)
    s["money"] = 100
    slot = _force_slot(s, "arcane", 0, JCFG)
    items = [x["cid"] for x in slot["items"]]
    sv = RC.shop_view(s, JCFG)
    rec("pack packs 数组有这一位",
        any(p["key"] == "arcane" and p["slot"] == 0 for p in sv["packs"]),
        repr([p["key"] for p in sv["packs"]]))
    p0 = sv["packs"][0]
    eq(set(p0), {"key", "slot", "name", "desc", "kind", "icon", "cost",
                 "size", "choose"}, "pack 未购前只下发元信息/价格/张数/选数")
    eq(p0["cost"], 4, "pack 定价 $4")
    eq((p0["key"], p0["kind"], p0["choose"]), ("arcane", "tarot", 1),
       "pack 类型/内容池/选张数对齐")
    eq(p0["size"], 3, "pack 内容 3 张")
    eq(len(set(items)), 3, "pack 内容不重复")
    eq({(CCFG.get(x) or {}).get("kind") for x in items}, {"tarot"},
       "pack 内容与包类型一致")
    res = RC.shop_action(s, JCFG, "buy_pack", 0)
    eq([x["cid"] for x in res.get("pack") or []], items,
       "pack 购买回包带 3 张内容（条目展开）")
    eq(s["money"], 96, "pack 购买扣 $4")
    eq([x["cid"] for x in s["pendingPack"]], items, "pack 待选暂存")
    eq(s["pendingPackKind"], "arcane", "pack 待选包 id 定格")
    eq([p["key"] for p in RC.shop_view(s, JCFG)["packs"]],
       [p["key"] for p in sv["packs"] if p["slot"] != 0],
       "pack 买后该包位从货架消失（另一位不受影响）")
    sv = RC.shop_view(s, JCFG)
    eq([x["id"] for x in sv["pendingPack"]], items, "pack 待选态下发 3 张（恢复用）")
    eq((sv["pendingPackKind"], sv["pendingPackName"], sv["pendingPackChoose"]),
       ("arcane", "奥术包", 1), "pack 待选态下发包 id/名/最多选 1")
    if raises_ve(RC.shop_action, s, JCFG, "next") is None:
        rec("pack 待选时不许离店", False, "未抛错")
    else:
        rec("pack 待选时不许离店", True)
    picked = RC.open_pack(s, 1)
    eq(picked["id"], items[1], "pack 3 选 1 选中第 2 张")
    eq([x["id"] for x in s["consumables"]], [items[1]], "pack 选中进槽")
    eq(s["pendingPack"], [], "pack 其余弃掉/待选清空")
    eq(picked.get("skipped"), False, "pack 拿了 1 张不算跳包")
    if raises_ve(RC.open_pack, s, 0) is None:
        rec("pack 重复开包拒绝", False, "未抛错")
    else:
        rec("pack 重复开包拒绝", True)
    if raises_ve(RC.open_pack, s, 9) is None:
        rec("pack 下标越界拒绝", False, "未抛错")
    else:
        rec("pack 下标越界拒绝", True)
    RC.shop_action(s, JCFG, "next")
    eq(s["phase"], "blind", "pack 选完后可正常离店")
    # 同 seed 补充包内容确定
    a = RC.new_session(888, "a", JCFG, ccfg=CCFG, pcfg=PCFG)
    b = RC.new_session(888, "b", JCFG, ccfg=CCFG, pcfg=PCFG)
    force_shop(a, JCFG)
    force_shop(b, JCFG)
    eq(a["shopPacks"], b["shopPacks"], "pack 同 seed 包位/内容确定性")
    # 旧形状镜像：pack = 第一个在售包位（旧前端兼容位）
    s2 = mk([C(7, 0)], ccfg=CCFG, pcfg=PCFG, money=100)
    force_shop(s2, JCFG)
    _force_slot(s2, "spectral", 0, JCFG)
    s2["shopPacks"][1] = {"key": "", "items": []}
    sv2 = RC.shop_view(s2, JCFG)
    rec("pack 旧形状镜像指向在售位", bool(sv2["pack"])
        and sv2["pack"]["key"] == "spectral", repr(sv2["pack"]))


def t_reroll_keeps_pack():
    """2026-11-15 用户发现无限幻灵包：重掷只换商店卡牌，补充包不刷新
    （Balatro 同款）。否则同一家店可无限刷幻灵包/复制。PC：包位同样不刷新。"""
    if _need_cons("重掷不刷新补充包"):
        return
    s = mk([C(7, 0)], ccfg=CCFG, pcfg=PCFG, money=100)
    force_shop(s, JCFG)
    s["money"] = 100
    slots = [dict(x) for x in s["shopPacks"]]
    RC.shop_action(s, JCFG, "reroll")
    eq(s["shopPacks"], slots,
       "reroll 不刷新补充包（包位/内容原样）")
    # 买掉后重掷也不能重生（买走的位置保持空）
    RC.shop_action(s, JCFG, "buy_pack", 0)
    eq(s["shopPacks"][0], {"key": "", "items": []}, "买包后该包位为空")
    pending = [dict(x) for x in s["pendingPack"]]
    RC.shop_action(s, JCFG, "reroll")
    eq((s["shopPacks"][0], s["pendingPack"]),
       ({"key": "", "items": []}, pending), "买包后 reroll 不重生、待选内容不变")


def t_spectrals():
    """P7-5 幻灵 4 张：效果精确、目标校验、销毁持久化、确定性。"""
    if _need_cons("幻灵 4 张"):
        return

    # ---- Immolate 献祭：随机毁 5 张 +$20（seed 派生不放回） ----
    hand8 = [C(2, 0), C(3, 1), C(4, 2), C(5, 3), C(6, 0), C(7, 1), C(8, 2), C(9, 3)]
    s = mk_cons(hand8, ids=["immolate"], money=10)
    r = RC.use_consumable(s, JCFG, 1)
    left, picks = list(range(8)), []
    for k in range(5):
        j = RC.rand(12345, "spectral", 1, 1, k) % len(left)
        picks.append(left.pop(j))
    eq(r["detail"]["cards"], sorted(picks), "spectral/immolate 选牌 seed 派生精确")
    eq(len(s["hand"]), 3, "spectral/immolate 手牌 8→3")
    eq(s["money"], 30, "spectral/immolate +$20")
    eq(r["detail"]["destroyed"], 5, "spectral/immolate 销毁 5 张")
    kept = sorted((c["r"], c["s"]) for i, c in enumerate(hand8) if i not in picks)
    eq(sorted((c["r"], c["s"]) for c in s["hand"]), kept,
       "spectral/immolate 余牌正确")
    removed = {(hand8[i]["r"], hand8[i]["s"]) for i in picks}
    eq(RC.deck_total(s), 47, "spectral/immolate 牌组 52→47（永久移除）")
    nd = RC._new_deck(s, 99)
    eq(any((c["r"], c["s"]) in removed for c in nd), False,
       "spectral/immolate 重洗后销毁牌不再出现")
    rec("spectral/immolate 销毁写 cardMods.removed",
        all((s["cardMods"].get("%d:%d" % k) or {}).get("removed") for k in removed))
    s2 = mk_cons(hand8, ids=["immolate"], money=10)
    R2 = RC.use_consumable(s2, JCFG, 1)
    eq((r["detail"]["cards"], s2["hand"], s2["money"]),
       (R2["detail"]["cards"], s["hand"], s["money"]),
       "spectral/immolate 同 seed 确定性")
    if raises_ve(RC.use_consumable, mk_cons([], ids=["immolate"]), JCFG, 1) is None:
        rec("spectral/immolate 空手牌拒绝", False, "未抛错")
    else:
        rec("spectral/immolate 空手牌拒绝", True)
    sp = mk_cons(hand8, ids=["immolate"])
    sp["phase"] = "shop"
    if raises_ve(RC.use_consumable, sp, JCFG, 1) is None:
        rec("spectral/immolate 商店阶段拒绝", False, "未抛错")
    else:
        rec("spectral/immolate 商店阶段拒绝", True)
    small = mk_cons([C(2, 0), C(3, 1), C(4, 2)], ids=["immolate"])
    RS = RC.use_consumable(small, JCFG, 1)
    eq((RS["detail"]["destroyed"], len(small["hand"]), small["money"]), (3, 0, 30),
       "spectral/immolate 手牌不足 5 张时全毁且照给 $20")

    # ---- Sigil 印记：全部手牌转随机一种花色（石头牌除外） ----
    hand_s = [C(2, 0), EC(3, 1, enh="stone"), C(4, 2), C(5, 3)]
    s = mk_cons(hand_s, ids=["sigil"])
    r = RC.use_consumable(s, JCFG, 1)
    want_suit = RC.rand(12345, "spectral", 1, 1, 0) % 4
    eq(r["detail"]["suit"], want_suit, "spectral/sigil 花色 seed 派生精确")
    eq([c["s"] for c in s["hand"]], [want_suit, 1, want_suit, want_suit],
       "spectral/sigil 石头牌跳过、其余同花色")
    s = mk_cons(hand_s, ids=["sigil"])
    r2 = RC.use_consumable(s, JCFG, 1)
    eq(r2["detail"]["suit"], want_suit, "spectral/sigil 同 seed 确定性")
    if raises_ve(RC.use_consumable, mk_cons([], ids=["sigil"]), JCFG, 1) is None:
        rec("spectral/sigil 空手牌拒绝", False, "未抛错")
    else:
        rec("spectral/sigil 空手牌拒绝", True)
    sp = mk_cons(hand_s, ids=["sigil"])
    sp["phase"] = "shop"
    if raises_ve(RC.use_consumable, sp, JCFG, 1) is None:
        rec("spectral/sigil 商店阶段拒绝", False, "未抛错")
    else:
        rec("spectral/sigil 商店阶段拒绝", True)

    # ---- Cryptid 隐生：复制选中 1 张 2 份进手牌，牌组允许 >52 ----
    s = mk_cons([C(2, 0), C(3, 1), C(4, 2)], ids=["cryptid"])
    r = RC.use_consumable(s, JCFG, 1, [1])
    eq(len(s["hand"]), 5, "spectral/cryptid 手牌 3→5")
    eq([(c["r"], c["s"]) for c in s["hand"][-2:]], [(3, 1), (3, 1)],
       "spectral/cryptid 副本追加到手牌尾")
    eq(s["extraCards"], s["hand"][-2:], "spectral/cryptid 副本完整牌面记入 extraCards")
    eq(RC.deck_total(s), 54, "spectral/cryptid 牌组 52→54（允许超 52）")
    eq(r["detail"]["copies"], 2, "spectral/cryptid detail.copies=2")
    RC._advance_blind(s, {})
    eq(sorted((c["r"], c["s"]) for c in s["deck"] + s["hand"]).count((3, 1)), 3,
       "spectral/cryptid 下一关重洗后 3 份仍在牌组")
    eq(RC.deck_total(s), 54, "spectral/cryptid 跨关牌组仍 54")
    s2 = mk_cons([C(2, 0), C(3, 1)], ids=["cryptid", "cryptid"])
    RC.use_consumable(s2, JCFG, 1, [1])
    RC.use_consumable(s2, JCFG, 2, [3])
    eq(RC.deck_total(s2), 56, "spectral/cryptid 连续复制同一张牌组 56")
    # 2026-11-15 复核原版：Balatro 没有手牌硬上限，Cryptid 可超过 hand size；
    # 无限复制由「愚者只复制塔罗/星球卡」修复，不靠隐藏 cap。
    s3 = mk_cons([C(2, 0)] + [C(13, 0)] * 19, ids=["cryptid"])
    RC.use_consumable(s3, JCFG, 1, [0])
    eq(len(s3["hand"]), 22, "cryptid 无手牌上限（20→22）")
    for bad, why in ((None, "无选牌"), ([0, 1], "多选")):
        try:
            RC.use_consumable(mk_cons([C(2, 0), C(3, 1)], ids=["cryptid"]),
                              JCFG, 1, bad)
            rec("spectral/cryptid %s拒绝" % why, False, "未抛错")
        except ValueError:
            rec("spectral/cryptid %s拒绝" % why, True)
    sp = mk_cons([C(2, 0)], ids=["cryptid"])
    sp["phase"] = "shop"
    if raises_ve(RC.use_consumable, sp, JCFG, 1, [0]) is None:
        rec("spectral/cryptid 商店阶段拒绝", False, "未抛错")
    else:
        rec("spectral/cryptid 商店阶段拒绝", True)

    # ---- Black Hole 黑洞：全 9 型各升 1 级（按各型星球步长） ----
    s = mk_cons([C(7, 0)], ids=["black_hole"])
    before = {t: dict(v) for t, v in s["handLevels"].items()}
    r = RC.use_consumable(s, JCFG, 1)
    bad = []
    for t in RC.TYPE_KEYS:
        ch, mu = RC._planet_step(s, t)
        want = {"chips": before[t]["chips"] + ch, "mult": before[t]["mult"] + mu}
        if s["handLevels"][t] != want:
            bad.append("%s=%r≠%r" % (t, s["handLevels"][t], want))
        if s["handLevelNums"][t] != 2:
            bad.append("%s L%s" % (t, s["handLevelNums"][t]))
    rec("spectral/black_hole 全 9 型 +1 级（步长按星球）", not bad, "; ".join(bad[:4]))
    eq(r["detail"]["levels"], 1, "spectral/black_hole detail.levels=1")
    sp = mk_cons([C(7, 0)], ids=["black_hole"])
    sp["phase"] = "shop"
    RC.use_consumable(sp, JCFG, 1)
    rec("spectral/black_hole 商店阶段可用", all(v == 2 for v in sp["handLevelNums"].values()))


def t_immolate_repeat():
    """2026-11-15 用户实报：连续两张献祭把 8 张手牌烧空 → 死局。
    Balatro 口径：销毁到「手里最后一张也没了」时自动补回手牌；还有牌则不补。"""
    if _need_cons("献祭连发"):
        return
    hand8 = [C(2, 0), C(3, 1), C(4, 2), C(5, 3), C(6, 0), C(7, 1), C(8, 2), C(9, 3)]
    s = mk_cons(hand8, ids=["immolate", "immolate"], deck=FILL, money=10)
    r1 = RC.use_consumable(s, JCFG, 1)
    eq((len(s["hand"]), r1["detail"]["destroyed"]), (3, 5),
       "immolate 第一张：8→3，不补牌")
    r2 = RC.use_consumable(s, JCFG, 2)
    eq((r2["detail"]["destroyed"], len(s["hand"])),
       (3, 8), "immolate 第二张烧空后自动补回 8 张（不死局）")
    eq(s["money"], 50, "immolate 两张共 +$40")
    # 空手牌 + 有弃牌次数也必须判死局（否则没有可点的操作）
    s2 = mk([C(2, 0)])
    s2["hand"] = []
    s2["hands"] = 4
    s2["discards"] = 3
    rec("空手牌 no_legal_play=true", RC.no_legal_play(s2, JCFG))


def t_glass_copies():
    """2026-11-15 用户实报：5 张同点同花玻璃牌，用了 3 张却 5 张全碎。
    根因：销毁按 r:s 把整组副本标 removed。修复：按副本数 removed_n 逐张扣，
    同 r:s 的剩余副本保留玻璃；烧到最后一张才整组 removed。"""
    A = C(14, 1)
    hand = [A, A, A, A, A] + FILL[:3]
    s = mk(hand, deck=FILL[3:], extraCards=[dict(A) for _ in range(4)],
           cardMods={"14:1": {"enh": "glass"}})
    for c in s["hand"]:
        c["enh"] = "glass"
    # 不改模块级兜底（会污染后续 wiki 一致性测试），深拷贝后把概率改成必碎
    s["edefs"] = json.loads(json.dumps(s["edefs"]))
    s["edefs"]["enhancements"]["glass"]["param"]["destroy"] = 1
    RC.play_hand(s, JCFG, [0, 1, 2])
    eq(sum(bool(m.get("removed")) for m in s["cardMods"].values()), 3,
       "glass 5 张碎 3 张：只销毁 3 个独立物理身份")
    eq(s["glassBroken"], 3, "glassBroken 只记实际碎的 3 张")
    eq(sum(1 for c in s["hand"] if (c["r"], c["s"]) == (14, 1)), 2,
       "手牌里未打出的 2 张 A♥ 还在")
    eq(RC.deck_total(s), 53, "glass 副本牌组 56→53（只少 3 张）")
    nd = RC._new_deck(s, 2)
    eq(sum(1 for c in nd if (c["r"], c["s"]) == (14, 1)), 2,
       "下关重洗只重建剩余 2 张 A♥")
    eq(all((c.get("enh") or "") == "glass" for c in nd
           if (c["r"], c["s"]) == (14, 1)), True,
       "剩余 A♥ 仍是玻璃")


def _pack_seed_for(pid, slot=1, limit=20000):
    """扫 seed：shopNo=1 的包位 slot 恰刷出 pid（PC）。用 _pick_pack_id 直接扫，
    一个会话反复改 seed，不必逐 seed 重开局（快）。"""
    s = mk([C(7, 0)], ccfg=CCFG, pcfg=PCFG)
    for seed in range(limit):
        s["seed"] = seed
        if RC._pick_pack_id(s, slot, JCFG) == pid:
            s["seed"] = seed
            return seed
    raise AssertionError("pack_seed_for: %d seed 内没找到 %s" % (limit, pid))


def t_pack_kinds():
    """P7-5/PC 补充包内容池映射：奥术=塔罗 / 天界=星球 / 幻灵=幻灵（幻灵仍只从
    幻灵包出）；内容与包 kind 一致、互不重复。"""
    if _need_cons("补充包三类型") or _need_packs():
        return
    bad_shelf = []
    bad_pack = []
    for seed in range(60):
        s = mk([C(7, 0)], ccfg=CCFG, pcfg=PCFG, seed=seed)
        force_shop(s, JCFG)
        if CCFG.get(s["shopConsumable"], {}).get("kind") == "spectral":
            bad_shelf.append((seed, s["shopConsumable"]))
        for ps in s["shopPacks"]:
            meta = RC._pack_def_of(s, ps.get("key") or "")
            if not meta:
                continue
            for it in ps["items"]:
                if "card" in it:
                    kind = "card"
                elif it.get("cid") in CCFG:
                    kind = CCFG[it["cid"]].get("kind")
                elif it.get("cid") in JCFG:
                    kind = "joker"
                else:
                    kind = None
                if kind != meta.get("kind"):
                    bad_pack.append((seed, ps["key"], it))
    rec("pack 内容与类型一致（60 seed 全部包位）", not bad_pack, repr(bad_pack[:3]))
    rec("pack 幻灵不进 $3 单张货架（60 seed）", not bad_shelf, repr(bad_shelf[:3]))
    # 幻灵包内容只含幻灵（J2 起 5 张传奇落库 → The Soul 点亮，可用池 19；
    # 加大包 4 张互不相同）
    seed = _pack_seed_for("spectral_jumbo")
    s = mk([C(7, 0)], ccfg=CCFG, pcfg=PCFG, seed=seed)
    items = RC._pack_items(s, "spectral_jumbo", 1, JCFG)
    eq({CCFG[x["cid"]]["kind"] for x in items}, {"spectral"},
       "pack 幻灵包内容只含幻灵")
    eq(len({x["cid"] for x in items}), 4, "pack 幻灵加大包 4 张不重复")
    avail = set(RC._kind_pool(s, "spectral"))
    eq({x["cid"] for x in items} <= avail, True,
       "pack 幻灵包内容来自可用幻灵池（J2 起 19 张）")
    eq("the_soul" in avail, True, "pack The Soul 有传奇池时点亮")
    # 天界/奥术（含加大/超级）不含幻灵、幻灵包不含塔罗
    for pid, kind in (("arcane_jumbo", "tarot"), ("celestial_jumbo", "planet")):
        seed = _pack_seed_for(pid)
        s = mk([C(7, 0)], ccfg=CCFG, pcfg=PCFG, seed=seed)
        items = RC._pack_items(s, pid, 1, JCFG)
        eq({CCFG[x["cid"]]["kind"] for x in items}, {kind},
           "pack %s 内容只有 %s" % (pid, kind))
        rec("pack %s 不含幻灵" % pid,
            not any((CCFG.get(x["cid"]) or {}).get("kind") == "spectral"
                    for x in items))


def t_joker_pool():
    """P7-6 局内池：只出已拥有映射 / 无放回（含重掷）/ 耗尽回退 / 卖出不回收。"""
    names = sorted(JCFG)
    # 池过滤：池内 10 张，重掷 30 次都不出池外
    pool = names[:10]
    s = mk([C(7, 0)], money=100000, seed=777)
    s["jokerPool"], s["jokerSeen"] = list(pool), []
    force_shop(s, JCFG)
    s["money"] = 100000
    shown = list(s["shopJokers"])
    for _ in range(30):
        RC.shop_action(s, JCFG, "reroll")
        shown.extend(s["shopJokers"])
    eq(sorted(set(shown)), sorted(pool), "pool 30 次重掷只出池内且池全见")
    rec("pool 未拥有小丑重掷 30 次不出现", not (set(shown) - set(pool)))
    eq(RC.joker_pool_left(s, JCFG), 0, "poolLeft 池耗尽归 0")
    eq(len(s["jokerSeen"]), len(pool), "jokerSeen 记录全池")
    # 无放回：池 30 张可上架牌，前 10 次重掷（22 个上架）无重复
    pool = [jid for jid in names if JCFG[jid]["rarity"] != "legendary"][:30]
    s = mk([C(7, 0)], money=100000, seed=778)
    s["jokerPool"], s["jokerSeen"] = list(pool), []
    force_shop(s, JCFG)
    s["money"] = 100000
    shown = list(s["shopJokers"])
    for _ in range(10):
        RC.shop_action(s, JCFG, "reroll")
        shown.extend(s["shopJokers"])
    eq(len(shown), len(set(shown)), "pool 无放回：同 joker 一局只出一次（含重掷）")
    eq(RC.joker_pool_left(s, JCFG), len(pool) - len(shown),
       "poolLeft 随上架递减")
    # 耗尽回退：池只有 2 张，第二店起允许重复但货架不空
    pool = names[:2]
    s = mk([C(7, 0)], money=100000, seed=779)
    s["jokerPool"], s["jokerSeen"] = list(pool), []
    force_shop(s, JCFG)
    s["money"] = 100000
    eq(sorted(s["shopJokers"]), sorted(pool), "pool 2 张首店全出")
    RC.shop_action(s, JCFG, "reroll")
    eq(len(s["shopJokers"]), 2, "pool 耗尽回退仍上满 2 张")
    eq(set(s["shopJokers"]), set(pool), "pool 回退只从全拥有池取")
    # 奇数池最后一张：只剩 1 张未见时只上 1 张（不提前重复），下一店才回退
    pool = names[:3]
    s = mk([C(7, 0)], money=100000, seed=781)
    s["jokerPool"], s["jokerSeen"] = list(pool), []
    force_shop(s, JCFG)
    s["money"] = 100000
    first = list(s["shopJokers"])
    RC.shop_action(s, JCFG, "reroll")
    eq(len(s["shopJokers"]), 1, "pool 只剩 1 张未见时本店上 1 张")
    eq(len(first + s["shopJokers"]), len(set(first + s["shopJokers"])),
       "pool 最后一张仍不重复")
    eq(RC.joker_pool_left(s, JCFG), 0, "pool 奇数池最后一张后 poolLeft=0")
    RC.shop_action(s, JCFG, "reroll")
    eq(len(s["shopJokers"]), 2, "pool 真耗尽后下一店回退上满 2 张")
    # 卖出不回收：卖掉的小丑留在 jokerSeen，后续重掷仍不出
    pool = names[:20]
    s = mk([C(7, 0)], money=100000, seed=780)
    s["jokerPool"], s["jokerSeen"] = list(pool), []
    force_shop(s, JCFG)
    s["money"] = 100000
    jid = s["shopJokers"][0]
    RC.shop_action(s, JCFG, "buy", jid)
    RC.shop_action(s, JCFG, "sell", str(s["jokers"][0]["uid"]))
    rec("pool 卖出后仍在 jokerSeen", jid in s["jokerSeen"])
    seen_again = []
    for _ in range(5):
        RC.shop_action(s, JCFG, "reroll")
        if jid in s["shopJokers"]:
            seen_again.append(jid)
    rec("pool 卖出的小丑重掷 5 次不回收上架", not seen_again)
    # 旧会话（无 jokerPool/jokerSeen）：按全池，兼容
    s = mk([C(7, 0)], money=100)
    s.pop("jokerPool", None)
    s.pop("jokerSeen", None)
    force_shop(s, JCFG)
    rec("pool 旧会话无池字段按全池兼容", len(s["shopJokers"]) == 2)
    # 空池：不上架不炸
    s = mk([C(7, 0)], money=100)
    s["jokerPool"], s["jokerSeen"] = [], []
    force_shop(s, JCFG)
    eq(s["shopJokers"], [], "pool 空池货架无小丑")
    eq(RC.joker_pool_left(s, JCFG), 0, "pool 空池 poolLeft=0")


def t_shop_joker_weighted_exhaustion():
    """最后一张可上架牌仍独占货架，下一次重掷才允许已见牌补货"""
    pool = ["rg_jolly", "rg_joker", "rg_canio"]
    cfg = {jid: dict(JCFG[jid]) for jid in pool}
    cfg["disabled"] = {"id": "disabled", "rarity": "common", "weight": 0}
    pool.append("disabled")
    s = mk([C(7, 0)], money=100, seed=779)
    s["jokerPool"] = pool
    s["jokerSeen"] = ["rg_jolly"]
    eq(RC.joker_pool_left(s, cfg), 1, "shop 未出现计数排除传奇和卡级 0 权重")
    force_shop(s, cfg)
    eq(s["shopJokers"], ["rg_joker"], "shop 最后一张可上架牌仍保持无放回")
    eq(RC.joker_pool_left(s, cfg), 0, "shop 只剩零权重牌时可上架池计为耗尽")
    for _ in range(2):
        out = RC.shop_action(s, cfg, "reroll")
        eq(sorted(j["id"] for j in out["shop"]["jokers"]), ["rg_joker", "rg_jolly"],
           "shop 可上架牌耗尽后重掷正常补货")
    force_shop(s, cfg)
    eq(sorted(s["shopJokers"]), ["rg_joker", "rg_jolly"], "shop 下一家也从可上架牌补货")

    RC.shop_action(s, cfg, "buy", "rg_jolly")
    RC.shop_action(s, cfg, "reroll")
    eq(s["shopJokers"], ["rg_joker"], "shop 补货仍排除持有的小丑")
    RC.shop_action(s, cfg, "buy", "rg_joker")
    RC.shop_action(s, cfg, "reroll")
    eq(s["shopJokers"], [], "shop 可上架牌全部持有时留空")

    s["rarityW"] = {"legendary": 1}
    eq(RC.joker_pool_left(s, cfg), 1, "shop 传奇是否计入取决于会话稀有度权重")
    RC.shop_action(s, cfg, "reroll")
    eq(s["shopJokers"], ["rg_canio"], "shop 显式正权重的传奇可上架")


class _FakeHandler(object):
    """rogue_new / rogue_dex 的 _json 收集器（不经过 HTTP）。"""

    def __init__(self):
        self.path = ""
        self.code = None
        self.body = None

    def _json(self, obj, code=200):
        self.body, self.code = obj, code


def _sticker_ids():
    with open(os.path.join(ROOT, "data", "stickers.json"), encoding="utf-8") as f:
        raw = json.load(f)
    return [str(c["id"]) for c in raw if isinstance(c, dict) and c.get("id")]


def _write_gate_state(pid, owned):
    save_state({"users": {"u_" + pid: {"pass": pid}},
                "passes": {pid: {"pts": 0, "owned": sorted(owned), "st": {}}}})


def _call_new(pid):
    h = _FakeHandler()
    RG.rogue_new(h, {"pass": pid, "sig": sign(pid)})
    return h


def t_rogue_gate():
    """P7-6 进场门槛 X=40：39 拒 / 40 过 / GQ_ROGUE_GATE=0 放行 + dex 门槛字段。"""
    old_env = os.environ.get("GQ_ROGUE_GATE")
    ids = _sticker_ids()
    try:
        os.environ["GQ_ROGUE_GATE"] = "1"
        _write_gate_state("gate39", ids[:39])
        h = _call_new("gate39")
        eq(h.code, 403, "gate 39 张拒绝（403）")
        rec("gate 39 张文案含拥有/还差/门槛",
            "你已有 39 张" in str(h.body.get("error"))
            and "还差 1 张" in str(h.body.get("error"))
            and "至少 40 张" in str(h.body.get("error")),
            repr(h.body))
        eq((h.body.get("owned"), h.body.get("need")), (39, 40),
           "gate 403 回包带 owned/need")
        owned40 = ids[:40]
        _write_gate_state("gate40", owned40)
        h = _call_new("gate40")
        eq(h.code, 200, "gate 40 张放行（200）")
        st = (h.body or {}).get("state") or {}
        want_pool = RG._joker_pool_for(owned40)
        eq(st.get("poolLeft"), len(want_pool), "gate 放行后 poolLeft=映射池大小")
        rec("gate 40 张映射池非空", len(want_pool) > 0, "n=%d" % len(want_pool))
        # dex 回包（开局页门槛提示数据源）
        hd = _FakeHandler()
        RG.rogue_dex(hd, {"pass": "gate40", "sig": sign("gate40")})
        me = (hd.body or {}).get("me") or {}
        eq((me.get("owned"), me.get("need"), me.get("gate")), (40, 40, True),
           "gate dex.me 下发 owned/need/gate")
        eq(me.get("poolN"), len(want_pool), "gate dex.me.poolN=映射池大小")
        # 环境变量关闭：0 张也放行
        os.environ["GQ_ROGUE_GATE"] = "0"
        _write_gate_state("gate0", [])
        h = _call_new("gate0")
        eq(h.code, 200, "gate GQ_ROGUE_GATE=0 放行 0 张")
        eq(((h.body or {}).get("state") or {}).get("poolLeft"), 0,
           "gate 关门槛时池仍按 owned（空池）")
        hd = _FakeHandler()
        RG.rogue_dex(hd, {"pass": "gate0", "sig": sign("gate0")})
        eq(((hd.body or {}).get("me") or {}).get("gate"), False,
           "gate dex.me.gate 反映开关")
    finally:
        if old_env is None:
            os.environ.pop("GQ_ROGUE_GATE", None)
        else:
            os.environ["GQ_ROGUE_GATE"] = old_env


def t_owned_filter():
    """任务 A（用户实报）：已拥有小丑不再上架；重掷同样过滤。"""
    s = mk([C(7, 0)], ccfg=CCFG, money=100000)
    force_shop(s, JCFG)
    s["money"] = 100000
    jid = s["shopJokers"][0]
    RC.shop_action(s, JCFG, "buy", jid)
    bad = [i for i in range(20)
           if (RC.shop_action(s, JCFG, "reroll") or True) and jid in s["shopJokers"]]
    rec("owned 买了 %s 后重掷 20 次不再上架" % jid, not bad,
        "出现于第 %r 次" % bad[:3])
    # 开局已拥有的小丑在开店时直接过滤
    pre = sorted(JCFG)[:3]
    s2 = mk([C(7, 0)], jokers=pre, ccfg=CCFG, money=100)
    force_shop(s2, JCFG)
    owned = {j["id"] for j in s2["jokers"]}
    rec("owned 开店池过滤已拥有", not (set(s2["shopJokers"]) & owned),
        "在售=%r owned=%r" % (s2["shopJokers"], sorted(owned)))
    rec("owned 在售不重复且 ≤2", len(s2["shopJokers"]) == len(set(s2["shopJokers"]))
        and len(s2["shopJokers"]) <= 2, repr(s2["shopJokers"]))


def t_shop_chrome():
    """用户实报修复：击破动画/提现屏期间不许露商店专属控件（卖按钮）。"""
    src = open(os.path.join(ROOT, "js", "rogue.js"), encoding="utf-8").read()
    rec("ui 卖按钮条件走 rgShopChrome(st,anim,played,cashing)",
        "rgShopChrome(st,RG.anim,RG.played,RG.cashing)" in src)
    rec("ui 卖按钮不再只看 st.phase==='shop'",
        "st.phase==='shop'?'<button type=\"button\" class=\"rg2-jsell\""
        not in src)
    prev = open(os.path.join(ROOT, "js", "rogue_preview.js"), encoding="utf-8").read()
    rec("ui rgShopChrome 已导出（G7 状态机可测）",
        "export function rgShopChrome" in prev)


def t_sell_confirm():
    """2026-11-19 用户拍板：卖小丑/消耗品要二次确认（跳关同款），防手机误触
    造成永久损失。纯前端契约，用源码静态检查锁住（同 t_shop_chrome 纪律）。"""
    src = open(os.path.join(ROOT, "js", "rogue.js"), encoding="utf-8").read()
    rec("ui 卖小丑走 confirmAction 二次确认（含卖价与不可撤销说明）",
        "if(action==='sell'&&!confirmed)" in src
        and "卖掉「'+sold.name+'」？" in src
        and "不能撤销" in src)
    rec("ui 确认后才执行且只执行一次（Now 分支不再弹框）",
        "return rgShopActNow(action,arg,anchor);" in src
        and "function rgShopActNow(action,arg,anchor){" in src)
    rec("ui 卖消耗品同样二次确认",
        "卖掉「'+c.name+'」？" in src
        and "function rgSellConsumableNow(uid){" in src
        and "confirmAction({" in src)


def t_hand_levels_compat():
    """2026-11-15 线上 KeyError：f690ddb 加秘密牌型后，旧会话 handLevels
    只有 9 键；打出五条/星球升级直接下标崩 500。载入与核心访问都要自愈。"""
    secret = ("five_of_a_kind", "flush_house", "flush_five")
    s = mk([C(9, 0), C(9, 1), C(9, 2), C(9, 3), C(9, 0)])
    for t in secret:
        s["handLevels"].pop(t, None)
        s["handLevelNums"].pop(t, None)
    from gq.games import rogue as RG
    out = RG._sessions({"rogue": {"sessions": {"tok": s}}})["tok"]
    eq(sorted(out["handLevels"]), sorted(RC.TYPE_KEYS),
       "compat 载入补齐 12 牌型 handLevels")
    eq(out["handLevels"]["five_of_a_kind"], {"chips": 120, "mult": 12},
       "compat 五条补基础值 120×12")
    eq(out["handLevelNums"]["five_of_a_kind"], 1,
       "compat 五条等级号补 1")
    RC._gain_hand_level(out, "five_of_a_kind", 15, 1, 1)
    eq(out["handLevels"]["five_of_a_kind"], {"chips": 135, "mult": 13},
       "compat 补键后可正常升级五条")
    # score_play 不经过 _sessions 也要自愈（直接打五条）
    s2 = mk([C(9, 0), C(9, 1), C(9, 2), C(9, 3), C(9, 0)])
    for t in secret:
        s2["handLevels"].pop(t, None)
        s2["handLevelNums"].pop(t, None)
    r = play(s2)
    eq((r["handType"], r["score"]), ("five_of_a_kind", (120 + 9 * 5) * 12),
       "compat 旧会话直接打五条不再 KeyError")
    # _gain_hand_level 不经过载入层也自愈
    s3 = mk([C(9, 0)])
    s3["handLevels"].pop("flush_house", None)
    s3["handLevelNums"].pop("flush_house", None)
    RC._gain_hand_level(s3, "flush_house", 10, 1, 1)
    eq(s3["handLevels"]["flush_house"], {"chips": 150, "mult": 15},
       "compat 旧会话直接升同花葫芦不再 KeyError")


def t_consumable_compat():
    """旧会话（P7-3 上线前开的局）无 cdefs/consumables 字段：商店/推进/拒绝都干净。
    PC：旧会话同时没有 pdefs/shopPacks——读取兜底内建三包（空池 → 包位空）。"""
    s = RC.new_session(42, "t", JCFG)
    for k in ("cdefs", "consumables", "consumableSeq", "lastConsumable",
              "shopConsumable", "shopPacks", "pendingPack", "handLevelNums"):
        s.pop(k, None)
    force_shop(s, JCFG)
    sv = RC.shop_view(s, JCFG)
    eq((sv["consumables"], sv["pack"], sv["packs"], sv["pendingPack"]),
       ([], None, [], []),
       "compat 旧会话商店无消耗品/补充包（pdefs 兜底但空池无包可开）")
    eq(len(s["handLevelNums"]), 12, "compat 旧会话按需补等级号表（12 型）")
    RC.shop_action(s, JCFG, "next")
    eq(s["phase"], "blind", "compat 旧会话可正常推进")
    s["consumables"] = [{"uid": 1, "id": "mercury"}]
    if raises_ve(RC.use_consumable, s, JCFG, 1) is None:
        rec("compat 旧会话使用消耗品明确拒绝", False, "未抛错")
    else:
        rec("compat 旧会话使用消耗品明确拒绝", True)
    if raises_ve(RC.open_pack, s, 0) is None:
        rec("compat 旧会话开包明确拒绝", False, "未抛错")
    else:
        rec("compat 旧会话开包明确拒绝", True)




TRIGGERS = {"static", "hand_contains", "card_scored", "held_card", "round_end", "scaler"}
OP_KEYS = {"chips", "mult", "xmult", "money"}
SCALER_KEYS = {"hands_left", "discards_left", "money", "joker_count",
               "deck_left", "hand_type_plays", "rerolls", "cards_removed",
               "packs_skipped", "tarots_used", "steel_cards", "stone_cards",
               "enhanced_cards", "blinds_skipped"}
J2_EXTRA_FIELDS = {"xmult", "xmult_if", "xmult_empty", "xmult_per_rarity",
                   "xmult_target", "xmult_cycle", "xmult_decay",
                   "per_blind_xmult", "sell_sum_mult", "strip_enh",
                   "convert_played", "card_growth", "play_once", "death_save",
                   "allow_dupes", "free_planets", "debt_limit", "boss_mute",
                   "shop_exit_negative", "round_end_make", "round_end_money",
                   "boss_kill_money", "jokers_sell_value", "mod_decay",
                   "discard_hook", "on_sell", "copy", "extra_interest",
                   "obelisk"}
COND_EXACT = {"pair", "two_pair", "trips", "straight", "flush", "full_house",
              "quads", "straight_flush", "face", "face_first", "even", "odd",
              "discards_zero", "no_discards_used", "no_face_scored",
              "boss_blind", "four_suits", "suit_target"}
COND_PREFIX = ("rank:", "rank_any:", "suit:", "cards_le:", "cards_eq:",
               "discarded_face_ge:", "enh:", "held_suits:")


def _cond_ok(cond):
    return cond in COND_EXACT or (isinstance(cond, str)
                                  and cond.startswith(COND_PREFIX))


# ================================================================
# 6. data/rogue_jokers.json 词表校验 + 76 张逐张冒烟
# ================================================================

# ================================================================
# 6.9 P7-4 增强 / 版本 / 蜡封
# ================================================================

def _need_enh(tag):
    if not ECFG:
        skip(tag, "data/rogue_enhancements.json 尚未产出")
        return True
    return False


def t_enhancements():
    """8 种增强：计分精确值 / 持有 / 关底 / 销毁概率确定性（各 ≥2 条）。"""
    if _need_enh("增强 8 种"):
        return
    # Bonus +30 筹码
    s = mk([EC(7, 0, enh="bonus"), C(7, 1), C(3, 2), C(5, 3), C(9, 0)],
           ecfg=ECFG)
    r = play(s, [0, 1])
    eq(r["score"], (10 + 7 + 30 + 7) * 2, "enh/bonus 计分 +30 筹码 108")
    ev = [e for e in r["breakdown"] if e.get("enh") == "bonus"]
    eq((len(ev), ev[0]["chips"], ev[0]["src"]), (1, 30, "enh"),
       "enh/bonus breakdown 事件（chips=30 src=enh）")
    s = mk([EC(7, 0, enh="bonus"), EC(7, 1, enh="bonus")], ecfg=ECFG)
    eq(play(s, [0, 1])["score"], (10 + 37 + 37) * 2,
       "enh/bonus 两张各 +30 筹码 168")

    # Mult +4 倍率
    s = mk([EC(7, 0, enh="mult"), C(7, 1)], ecfg=ECFG)
    eq(play(s, [0, 1])["score"], 24 * (2 + 4), "enh/mult 计分 +4 倍率 144")
    s = mk([EC(7, 0, enh="mult"), EC(7, 1, enh="mult")], ecfg=ECFG)
    eq(play(s, [0, 1])["score"], 24 * (2 + 8), "enh/mult 两张各 +4 倍率 240")

    # Wild 万能花色：参与同花 + 匹配任意花色的小丑（♠ 每张 +3）
    s = mk([C(4, 0), C(5, 0), C(9, 0), C(11, 0), EC(2, 1, enh="wild")],
           jokers=["rg_wrathful"], ecfg=ECFG)
    r = play(s, [0, 1, 2, 3, 4])
    eq(r["handType"], "flush", "enh/wild 参与同花（5 张同花）")
    eq(r["score"], (35 + 4 + 5 + 9 + 10 + 2) * (4 + 3 * 5),
       "enh/wild 四张♠+万能全吃 Wrathful 1235")
    # Wild + Stone 不能凑同花（石头无花色）
    t, _ = RC.hand_type([C(4, 0), C(5, 0), C(9, 0), EC(2, 1, enh="wild"),
                         EC(7, 2, enh="stone")])
    eq(t, "high_card", "enh/wild+stone 石头破同花")

    # Glass ×2 倍率
    s = mk([EC(7, 0, enh="glass"), C(7, 1)], ecfg=ECFG)
    eq(play(s, [0, 1])["score"], 24 * 4, "enh/glass 计分 ×2 倍率 96")
    # 玻璃销毁 1/4：seed 派生（playCount=1、cardIdx=0）
    hit = _scan_seed(lambda sd: RC.rand(sd, "glass", 1, 1, 0) % 4 == 0)
    miss = _scan_seed(lambda sd: RC.rand(sd, "glass", 1, 1, 0) % 4 != 0)
    s = mk([EC(7, 0, enh="glass"), C(7, 1)], seed=hit, deck=FILL, ecfg=ECFG)
    play(s, [0, 1])
    eq((s["cardMods"].get("7:0") or {}).get("removed"), True,
       "enh/glass 破碎标记 removed (seed=%d)" % hit)
    eq([(c["r"], c["s"]) for c in s["discardPile"]], [(7, 1)],
       "enh/glass 破碎牌不进弃牌堆")
    eq(RC.deck_total(s), 51, "enh/glass 牌组总数 52→51")
    # 下一关重洗不再出现（永久移除）
    s["phase"] = "shop"
    rec("enh/glass 破碎后下一关重洗缺席",
        all((c["r"], c["s"]) != (7, 0) for c in RC._new_deck(s, 2)),
        "deck n=%d" % len(RC._new_deck(s, 2)))
    s = mk([EC(7, 0, enh="glass"), C(7, 1)], seed=miss, deck=FILL, ecfg=ECFG)
    play(s, [0, 1])
    rec("enh/glass 未破碎留在弃牌堆 (seed=%d)" % miss,
        sorted((c["r"], c["s"]) for c in s["discardPile"]) == [(7, 0), (7, 1)])
    eq(RC.deck_total(s), 52, "enh/glass 未破碎牌组仍 52")

    # Steel 持有在手 ×1.5（不打出）；分数级乘区累积 bp，最终一次取整
    s = mk([C(7, 0), C(7, 1), EC(3, 2, enh="steel"), C(5, 3), C(9, 0)],
           ecfg=ECFG)
    eq(play(s, [0, 1])["score"], 24 * 2 * 15000 // 10000,
       "enh/steel 持有 ×1.5（bp 15000）→ 72")
    s = mk([C(7, 0), C(7, 1), EC(3, 2, enh="steel"),
            EC(5, 3, enh="steel"), C(9, 0)], ecfg=ECFG)
    eq(play(s, [0, 1])["score"], 24 * 2 * 22500 // 10000,
       "enh/steel 两张累积 bp 22500 → 108")
    s = mk([EC(7, 0, enh="steel"), C(7, 1)], ecfg=ECFG)
    eq(play(s, [0, 1])["score"], 48, "enh/steel 打出不触发 48")

    # Stone +50 / 无点数花色 / 不参与组合
    s = mk([C(7, 0), C(7, 1), EC(7, 2, enh="stone"), C(5, 3), C(9, 0)],
           ecfg=ECFG)
    r = play(s, [0, 1, 2])
    eq(r["handType"], "pair", "enh/stone 不参与对子判定（仍是对子）")
    eq(r["score"], (10 + 7 + 7 + 50) * 2, "enh/stone 只贡献 +50 筹码 148")
    eq([e["ref"] for e in r["breakdown"] if e.get("enh") == "stone"], [2],
       "enh/stone 自身计分事件 ref=2")
    eq(RC.hand_type([EC(3, 0, enh="stone"), EC(9, 1, enh="stone")]),
       ("high_card", []), "enh/stone 全石头=高牌且无组合下标")
    s = mk([EC(3, 0, enh="stone"), EC(9, 1, enh="stone")], ecfg=ECFG)
    eq(play(s)["score"], 5 + 50 + 50, "enh/stone 全石头 5+100=105")
    s = mk([C(4, 0), C(5, 1), C(6, 2), C(7, 3), EC(2, 0, enh="stone")],
           ecfg=ECFG)
    r = play(s)
    eq((r["handType"], r["score"]), ("high_card", 5 + 7 + 50),
       "enh/stone 不参与顺子（高牌 7 + 50）")

    # Gold：关底仍在手 +$3（打出不触发）
    s = mk([C(7, 0), EC(3, 1, enh="gold")], money=10, hands=0, blindNo=0,
           ecfg=ECFG)
    force_shop(s, JCFG)
    eq(s["money"], 18, "enh/gold 关底持有 +$3（10+3+利息2+奖励3）")
    s = mk([EC(7, 0, enh="gold"), C(7, 1)], money=10, hands=1, blindNo=0,
           ecfg=ECFG)
    play(s, [0, 1])
    force_shop(s, JCFG)
    eq(s["money"], 15, "enh/gold 打出（不在手）不触发 15")
    s = mk([EC(3, 0, enh="gold"), EC(5, 1, enh="gold")], money=10, hands=0,
           blindNo=0, ecfg=ECFG)
    force_shop(s, JCFG)
    eq(s["money"], 22, "enh/gold 两张关底 +$6（10+6+利息3+奖励3）")

    # Lucky 1/5 +20 倍率、1/15 +$20（每次触发独立掷，seed 派生）
    sd_mult = _scan_seed(lambda sd: RC.rand(sd, "lucky", 1, 1, 0, 0, 0) % 5 == 0
                         and RC.rand(sd, "lucky", 1, 1, 0, 0, 1) % 15 != 0)
    s = mk([EC(7, 0, enh="lucky"), C(7, 1)], seed=sd_mult, money=10, ecfg=ECFG)
    eq(play(s, [0, 1])["score"], 24 * (2 + 20),
       "enh/lucky 1/5 命中 +20 倍率 528 (seed=%d)" % sd_mult)
    eq(s["money"], 10, "enh/lucky 倍率命中不进钱")
    sd_money = _scan_seed(lambda sd: RC.rand(sd, "lucky", 1, 1, 0, 0, 0) % 5 != 0
                          and RC.rand(sd, "lucky", 1, 1, 0, 0, 1) % 15 == 0)
    s = mk([EC(7, 0, enh="lucky"), C(7, 1)], seed=sd_money, money=10,
           ecfg=ECFG)
    eq(play(s, [0, 1])["score"], 48, "enh/lucky 只中钱不进分 48")
    eq(s["money"], 30, "enh/lucky 1/15 命中 +$20 (seed=%d)" % sd_money)
    sd_miss = _scan_seed(lambda sd: RC.rand(sd, "lucky", 1, 1, 0, 0, 0) % 5 != 0
                         and RC.rand(sd, "lucky", 1, 1, 0, 0, 1) % 15 != 0)
    s = mk([EC(7, 0, enh="lucky"), C(7, 1)], seed=sd_miss, money=10,
           ecfg=ECFG)
    eq((play(s, [0, 1])["score"], s["money"]), (48, 10),
       "enh/lucky 双双未中 48 / $10 (seed=%d)" % sd_miss)


def t_editions():
    """4 种版本：Foil/Holo/Poly 加成 + Negative 不占槽（各 ≥1）。"""
    if _need_enh("版本 4 种"):
        return
    cases = (("foil", (24 + 50) * 6, "ed/foil 小丑 +50 筹码 444"),
             ("holo", 24 * (2 + 10 + 4), "ed/holo 小丑 +10 倍率 384"),
             ("poly", 24 * (2 + 4) * 15000 // 10000,
              "ed/poly 小丑先 ×1.5（bp）再自身 +4 → 216"))
    for ed, want, tag in cases:
        s = mk(H_PAIR7, jokers=["rg_joker"], ecfg=ECFG)
        s["jokers"][0]["ed"] = ed
        eq(play(s)["score"], want, tag)
    # 牌的版本（结构 ed?）同样在触发序列内生效
    s = mk([EC(7, 0, ed="foil"), C(7, 1)], ecfg=ECFG)
    eq(play(s, [0, 1])["score"], (10 + 7 + 50 + 7) * 2, "ed/foil 牌 +50 筹码 148")
    # Negative：有效槽位 = 5 + 负片数；负片自身不占槽
    s = mk([C(7, 0)], jokers=["rg_joker"], ecfg=ECFG)
    s["jokers"][0]["ed"] = "negative"
    eq(RC.effective_joker_slots(s), 6, "ed/negative 有效槽位 6")
    s = mk([C(7, 0)], jokers=["rg_joker", "rg_jolly", "rg_cavendish",
                              "rg_sly", "rg_wily"], money=100, ecfg=ECFG)
    force_shop(s, JCFG)
    s["money"] = 100
    jid = s["shopJokers"][0]
    s["shopEds"] = {jid: "negative"}
    RC.shop_action(s, JCFG, "buy", jid)
    eq((len(s["jokers"]), RC.effective_joker_slots(s)), (6, 6),
       "ed/negative 槽满仍可买负片（6/6）")
    eq(s["jokers"][-1].get("ed"), "negative", "ed/negative 实例带 ed")
    # 5 张普通占满时买普通仍拒绝（既有语义不变）
    s = mk([C(7, 0)], jokers=["rg_joker", "rg_jolly", "rg_cavendish",
                              "rg_sly", "rg_wily"], money=100, ecfg=ECFG)
    force_shop(s, JCFG)
    s["money"] = 100
    s["shopEds"] = {}
    if raises_ve(RC.shop_action, s, JCFG, "buy", s["shopJokers"][0]) is None:
        rec("ed/negative 普通槽满仍拒绝", False, "未抛错")
    else:
        rec("ed/negative 普通槽满仍拒绝", True)


def t_seals():
    """4 种蜡封：金=计分 +$3 / 红=重触发（含 card_scored）/ 蓝=关底星球 /
    紫=弃牌生成塔罗（槽满则弃）——各 ≥2 条。"""
    if _need_enh("蜡封 4 种"):
        return
    # 金封：每次触发 +$3；与 Chad 连乘 3 次 +$9
    s = mk([EC(7, 0, seal="gold"), C(7, 1)], money=10, ecfg=ECFG)
    eq(play(s, [0, 1])["score"], 48, "seal/gold 不影响分 48")
    eq(s["money"], 13, "seal/gold 计分 +$3")
    s = mk([EC(7, 0, seal="gold"), C(7, 1)], jokers=["rg_hanging_chad"],
           money=10, ecfg=ECFG)
    play(s, [0, 1])
    eq(s["money"], 19, "seal/gold 复跑每触发 +$3（3 次 +$9）")

    # 红封：额外重触发 1 次，复跑含增强与小丑 card_scored
    s = mk([EC(14, 0, seal="red"), C(14, 1)], jokers=["rg_scholar"],
           ecfg=ECFG)
    r = play(s, [0, 1])
    eq(r["score"], (10 + (11 + 20) * 3) * (2 + 4 * 3),
       "seal/red 复跑含 Scholar +20/+4 1442")
    eq([(e["kind"], e["ref"]) for e in r["breakdown"]],
       [("hand", "pair"), ("card", 0), ("joker", 0), ("joker", 0),
        ("card", 0), ("joker", 0), ("joker", 0),
        ("card", 1), ("joker", 0), ("joker", 0)],
       "seal/red 复跑紧跟本牌（与 Chad 同序）")
    s = mk([EC(7, 0, seal="red"), C(7, 1)], jokers=["rg_hanging_chad"],
           ecfg=ECFG)
    eq(play(s, [0, 1])["score"], (10 + 7 * 4 + 7) * 2,
       "seal/red + Chad 首牌共 4 次 90")

    # 蓝封：关底仍在手 → 本关最终牌型的星球卡（槽位）
    s = mk([C(7, 0), C(7, 1), EC(3, 2, seal="blue")], ccfg=CCFG,
           ecfg=ECFG, blindReq=10)
    r = play(s, [0, 1])
    rec("seal/blue 打出对子过关", r["blindCleared"])
    eq([c["id"] for c in s.get("consumables") or []], ["mercury"],
       "seal/blue 关底生成对子星球 水星")
    # 槽满则弃
    s = mk([C(7, 0), C(7, 1), EC(3, 2, seal="blue")], ccfg=CCFG,
           ecfg=ECFG, blindReq=10)
    s["consumables"] = [{"uid": 1, "id": "pluto"}, {"uid": 2, "id": "mars"}]
    s["consumableSeq"] = 3
    play(s, [0, 1])
    eq([c["id"] for c in s["consumables"]], ["pluto", "mars"],
       "seal/blue 槽满不生成（保持原两张）")
    # 蓝封不在手（打出去了）不生成
    s = mk([C(7, 0), EC(7, 1, seal="blue")], ccfg=CCFG, ecfg=ECFG,
           blindReq=10)
    play(s, [0, 1])
    eq(s.get("consumables") or [], [], "seal/blue 被打出不在手不生成")

    # 紫封：被弃掉时生成随机塔罗（入槽，槽满则弃）
    s = mk([EC(7, 0, seal="purple"), C(7, 1), C(3, 2)], ccfg=CCFG,
           ecfg=ECFG)
    discard(s, [0])
    eq(len(s.get("consumables") or []), 1, "seal/purple 弃牌生成一张塔罗")
    cid = s["consumables"][0]["id"]
    eq((CCFG.get(cid) or {}).get("kind"), "tarot",
       "seal/purple 生成的是塔罗（%s）" % cid)
    s = mk([EC(7, 0, seal="purple"), C(7, 1), C(3, 2)], ccfg=CCFG,
           ecfg=ECFG)
    s["consumables"] = [{"uid": 1, "id": "pluto"}, {"uid": 2, "id": "mars"}]
    s["consumableSeq"] = 3
    discard(s, [0])
    eq(len(s["consumables"]), 2, "seal/purple 槽满则弃（仍两张）")
    # 非紫封弃牌不生成
    s = mk([EC(7, 0, seal="gold"), C(7, 1), C(3, 2)], ccfg=CCFG, ecfg=ECFG)
    discard(s, [0])
    eq(s.get("consumables") or [], [], "seal/非紫封弃牌不生成塔罗")


def t_stone_wild_boundary():
    """Stone/Wild 边界语义（牌型判定 + 条件匹配 + 顺子/同花）。"""
    # 石头不参与顺子
    eq(RC.hand_type([C(4, 0), C(5, 1), C(6, 2), C(7, 3),
                     EC(2, 0, enh="stone")])[0], "high_card",
       "stone 不参与顺子")
    # 万能参与同花（5 张全万能也同花）
    eq(RC.hand_type([EC(2, 0, enh="wild"), EC(4, 1, enh="wild"),
                     EC(7, 2, enh="wild"), EC(9, 3, enh="wild"),
                     EC(11, 0, enh="wild")])[0], "flush",
       "stone/wild 五张万能=同花")
    # 石头不吃任何具名条件（rank/face/even/odd/suit 全 false）
    st = EC(14, 1, enh="stone")
    eq([RC.card_match(st, c) for c in ("face", "even", "odd", "rank:14",
                                      "suit:1")],
       [False, False, False, False, False], "stone 不匹配任何具名条件")
    eq(RC.card_match(EC(5, 2, enh="wild"), "suit:0"), True,
       "wild 匹配任意花色条件")
    # 石头不算人头（Ride the Bus 不因石头重置）
    s = mk([EC(11, 0, enh="stone"), EC(11, 1, enh="stone")],
           jokers=["rg_ride_the_bus"], ecfg=ECFG)
    play(s, [0, 1])
    eq(s["jokers"][0]["g"], [1], "stone 不计人头（Ride the Bus 正常 +1）")
    # 万能点数照常参与对子
    eq(RC.hand_type([EC(7, 0, enh="wild"), C(7, 1)])[0], "pair",
       "wild 点数照常参与对子")


def t_enhancements_file():
    """data/rogue_enhancements.json 8/4/4 词表合法 + 内建兜底无漂移 + G7 向量数。"""
    if _need_enh("enhancements.json 词表校验"):
        return
    raw = FILE_E
    rec("enhancements.json 是 dict{enhancements,editions,seals} 且含 meta",
        isinstance(raw, dict) and isinstance(raw.get("meta"), dict)
        and isinstance(raw.get("enhancements"), list)
        and isinstance(raw.get("editions"), list)
        and isinstance(raw.get("seals"), list))
    enh = {r.get("id"): r for r in raw.get("enhancements") or []}
    eds = {r.get("id"): r for r in raw.get("editions") or []}
    sels = {r.get("id"): r for r in raw.get("seals") or []}
    eq(sorted(enh), sorted(["bonus", "mult", "wild", "glass", "steel",
                            "stone", "gold", "lucky"]),
       "增强 8 种 id 全表")
    eq(sorted(eds), sorted(["foil", "holo", "poly", "negative"]),
       "版本 4 种 id 全表")
    eq(sorted(sels), sorted(["gold", "red", "blue", "purple"]),
       "蜡封 4 种 id 全表")
    want_enh = {
        "bonus": ("chips", {"chips": 30}),
        "mult": ("mult", {"mult": 4}),
        "wild": ("wild", {}),
        "glass": ("glass", {"xmult": 2, "destroy": 4}),
        "steel": ("steel", {"xmult": 1.5}),
        "stone": ("stone", {"chips": 50}),
        "gold": ("gold_held", {"money": 3}),
        "lucky": ("lucky", {"mult": 20, "mult_denom": 5,
                            "money": 20, "money_denom": 15}),
    }
    want_ed = {
        "foil": ("chips", {"chips": 50}), "holo": ("mult", {"mult": 10}),
        "poly": ("xmult", {"xmult": 1.5}), "negative": ("negative", {}),
    }
    want_seal = {
        "gold": ("seal_gold", {"money": 3}), "red": ("seal_red", {"times": 1}),
        "blue": ("seal_blue", {}), "purple": ("seal_purple", {}),
    }
    bad = []
    for rows, spec in ((enh, want_enh), (eds, want_ed), (sels, want_seal)):
        for eid, (eff, param) in spec.items():
            r = rows.get(eid) or {}
            if r.get("effect") != eff or r.get("param") != param:
                bad.append("%s effect/param=%r/%r" % (eid, r.get("effect"),
                                                      r.get("param")))
            for k in ("name", "desc", "icon"):
                if not isinstance(r.get(k), str) or not r[k]:
                    bad.append("%s %s 缺失" % (eid, k))
    rec("enhancements.json 8/4/4 effect/param 与 wiki 原值一致", not bad,
        "; ".join(bad[:8]))
    eq((eds["foil"].get("rate"), eds["holo"].get("rate"),
        eds["poly"].get("rate"), eds["negative"].get("rate")),
       (15, 15, 15, 5), "商店版本概率 1.5%/1.5%/1.5%/0.5%（千分比）")
    # 引擎内建兜底与数据文件无漂移
    snapshot = RC.enhancement_defs(raw)
    drift = []
    for kind, spec in (("enhancements", want_enh), ("editions", want_ed),
                       ("seals", want_seal)):
        for eid, (eff, param) in spec.items():
            d = snapshot[kind].get(eid) or {}
            fb = RC.ENH_DEFAULTS[kind].get(eid) or {}
            if (d.get("effect"), d.get("param")) != (eff, param):
                drift.append("%s/%s 数据文件" % (kind, eid))
            if (fb.get("effect"), fb.get("param")) != (eff, param):
                drift.append("%s/%s 内建兜底" % (kind, eid))
    rec("enhancement_defs/ENH_DEFAULTS 与 wiki 原值无漂移", not drift,
        "; ".join(drift[:8]))
    # G7：增强/版本/蜡封向量 ≥10 条（gen_vectors 产出后校验）
    pv = os.path.join(ROOT, "tools", "preview_vectors.json")
    if os.path.exists(pv):
        with open(pv, encoding="utf-8") as f:
            vecs = json.load(f).get("vectors") or []
        n = 0
        for v in vecs:
            hs = v.get("hand") or []
            js = v.get("jokers") or []
            if any(isinstance(c, dict) and (c.get("enh") or c.get("seal")
                                            or c.get("ed")) for c in hs) \
                    or any(isinstance(j, dict) and j.get("ed") for j in js):
                n += 1
        rec("G7 向量含强化组（增强/版本/蜡封 ≥10 条）", n >= 10, "n=%d" % n)
    else:
        skip("G7 向量含强化组", "tools/preview_vectors.json 未生成")


def t_tarot_enhancements():
    """P7-4 增强类塔罗 9 张 + 蜡封类 4 张（13 张各 ≥1）+ 轮盘概率确定性。"""
    if _need_cons("增强/蜡封塔罗"):
        return
    if _need_enh("增强/蜡封塔罗"):
        return
    hand = [C(7, 0), C(7, 1), C(3, 2), C(5, 3), C(9, 0), C(2, 1), C(4, 2),
            C(6, 3)]
    enh_rows = [(cid, p["enh"], p["max"]) for cid, (eff, p) in TAROT_SPEC.items()
                if eff == "apply_enh"]
    for cid, eid, maxn in sorted(enh_rows):
        s = mk_cons(hand, ids=[cid], ecfg=ECFG)
        RC.use_consumable(s, JCFG, 1, [0])
        eq(s["hand"][0].get("enh"), eid, "tarot/%s 附加增强 %s" % (cid, eid))
        eq((s["cardMods"].get("7:0") or {}).get("enh"), eid,
           "tarot/%s 增强整局持久化" % cid)
        if maxn >= 2:      # 魔术师/女皇/教皇 各 2 张
            s2 = mk_cons(hand, ids=[cid], ecfg=ECFG)
            RC.use_consumable(s2, JCFG, 1, [0, 1])
            eq([s2["hand"][0].get("enh"), s2["hand"][1].get("enh")],
               [eid, eid], "tarot/%s 可作用 2 张" % cid)
    seal_rows = [(cid, p["seal"]) for cid, (eff, p) in TAROT_SPEC.items()
                 if eff == "apply_seal"]
    for cid, sid in sorted(seal_rows):
        s = mk_cons(hand, ids=[cid], ecfg=ECFG)
        RC.use_consumable(s, JCFG, 1, [1])
        eq(s["hand"][1].get("seal"), sid, "tarot/%s 附加蜡封 %s" % (cid, sid))
        eq((s["cardMods"].get("7:1") or {}).get("seal"), sid,
           "tarot/%s 蜡封整局持久化" % cid)
    # 目标类塔罗仅盲注阶段；商店阶段拒绝
    s = mk_cons(hand, ids=["the_empress"], ecfg=ECFG)
    s["phase"] = "shop"
    if raises_ve(RC.use_consumable, s, JCFG, 1, [0]) is None:
        rec("tarot/增强类商店阶段拒绝", False, "未抛错")
    else:
        rec("tarot/增强类商店阶段拒绝", True)
    # 愚者复制增强类塔罗（上一张 = 女皇）：先复制，再用副本
    s = mk_cons(hand, ids=["the_empress", "the_fool"], ecfg=ECFG)
    RC.use_consumable(s, JCFG, 1, [0])
    RC.use_consumable(s, JCFG, 2)
    eq(s["hand"][1].get("enh"), None, "tarot/fool 不立即执行女皇")
    uid = s["consumables"][0]["uid"]
    RC.use_consumable(s, JCFG, uid, [1])
    eq(s["hand"][1].get("enh"), "mult", "tarot/fool 复制女皇副本可增强")

    # 命运之轮：1/4 概率确定性
    hit = _scan_seed(lambda sd: RC.rand(sd, "wheel", 1, 0) % 4 == 0)
    miss = _scan_seed(lambda sd: RC.rand(sd, "wheel", 1, 0) % 4 != 0)
    s = mk_cons([C(7, 0)], ids=["wheel_of_fortune"], jokers=["rg_joker"],
                seed=hit, ecfg=ECFG)
    res = RC.use_consumable(s, JCFG, 1)
    eq(res["detail"].get("success"), True,
       "wheel 1/4 命中（seed=%d）" % hit)
    ed = s["jokers"][0].get("ed")
    eq(ed, ["foil", "holo", "poly"][RC.rand(hit, "wheel", 1, 2) % 3],
       "wheel 版本由 seed 派生（%r）" % ed)
    eq(len(s["consumables"]), 0, "wheel 用后离槽")
    s = mk_cons([C(7, 0)], ids=["wheel_of_fortune"], jokers=["rg_joker"],
                seed=miss, ecfg=ECFG)
    res = RC.use_consumable(s, JCFG, 1)
    eq((res["detail"].get("success"), s["jokers"][0].get("ed")), (False, None),
       "wheel 未命中不改小丑（seed=%d）" % miss)
    eq(len(s["consumables"]), 0, "wheel 未命中仍消耗")
    # 无小丑/都有版本 → 拒绝（不浪费卡）
    s = mk_cons([C(7, 0)], ids=["wheel_of_fortune"], ecfg=ECFG)
    if raises_ve(RC.use_consumable, s, JCFG, 1) is None:
        rec("wheel 无小丑拒绝", False, "未抛错")
    else:
        rec("wheel 无小丑拒绝", True)
    s = mk_cons([C(7, 0)], ids=["wheel_of_fortune"], jokers=["rg_joker"],
                ecfg=ECFG)
    s["jokers"][0]["ed"] = "foil"
    if raises_ve(RC.use_consumable, s, JCFG, 1) is None:
        rec("wheel 全部已有版本拒绝", False, "未抛错")
    else:
        rec("wheel 全部已有版本拒绝", True)


def t_shop_editions():
    """商店版本：seed 派生确定性、shop_view 下发 ed、买后实例带 ed。"""
    if _need_enh("商店版本"):
        return
    def _shop_ed_of(seed, shop_no, slot=0):
        s = mk([C(7, 0)], seed=seed, ecfg=ECFG)
        s["shopNo"] = shop_no
        return RC._shop_ed(s, slot)
    for ed, prob in (("foil", 15), ("holo", 15), ("poly", 15),
                     ("negative", 5)):
        lo = {"foil": 0, "holo": 15, "poly": 30, "negative": 45}[ed]
        sd = _scan_seed(lambda x: lo <= RC.rand(x, "shoped", 1, 0) % 1000
                        < lo + prob)
        eq(_shop_ed_of(sd, 1), ed, "shop/ed %s 千分比区间命中（seed=%d）"
           % (ed, sd))
    sd = _scan_seed(lambda x: RC.rand(x, "shoped", 1, 0) % 1000 >= 50)
    eq(_shop_ed_of(sd, 1), "", "shop/ed 5%% 之外无版本（seed=%d）" % sd)
    # shop_view 下发 ed；买后 jokers 实例保留 ed
    s = mk([C(7, 0)], seed=1, ecfg=ECFG, money=100)
    force_shop(s, JCFG)
    s["money"] = 100
    jid = s["shopJokers"][0]
    s["shopEds"] = {jid: "poly"}
    sv = RC.shop_view(s, JCFG)
    item = [x for x in sv["jokers"] if x["id"] == jid][0]
    eq(item.get("ed"), "poly", "shop/ed shop_view 下发 ed")
    RC.shop_action(s, JCFG, "buy", jid)
    eq(s["jokers"][-1].get("ed"), "poly", "shop/ed 买后实例带 ed")
    rec("shop/ed 买后 shopEds 移除", jid not in (s.get("shopEds") or {}))


# ================================================================
# 6.10 P8 八张新卡（wiki 原值；成长精确/触发时机/无触发对照）
# ================================================================

def t_p8_jokers():
    """P8：Bootstraps / Flash Card / Glass Joker / Campfire / Four Fingers /
    The Tribe / Baron / Mime。期望值全部手算写死。"""
    # --- 基点乘区 helper：1.5 类与成长乘区都是 integer basis points ---
    eq((RC._xmul_bp(2, 175), RC._xmul_bp(2, 150), RC._xmul_bp(3, 150)),
       (3, 3, 4), "P8 xmul_bp 基点数：2×1.75=3 / 2×1.5=3 / 3×1.5=4")
    eq(RC._xmult_int(7, 1.5), 10, "P8 _xmult_int(7,1.5) 仍为 10（行为不变）")
    st = {"chips": 24, "mult": 2, "score_bp": 10000}
    eq(RC._apply_xmult(st, RC._xmul_pct(1.5)), "bp",
       "P8 _apply_xmult ×1.5 归分数级")
    eq((st["mult"], st["score_bp"]), (2, 15000),
       "P8 ×1.5 不动 mult，score_bp 10000→15000")
    eq(RC._apply_xmult(st, RC._xmul_pct(2)), "mult",
       "P8 _apply_xmult ×2 归整数级")
    eq((st["mult"], st["score_bp"]), (4, 15000),
       "P8 ×2 只乘 mult，score_bp 保持 15000")

    # --- Bootstraps：每 $5 +2 倍率（向下取整阶梯） ---
    bh = [C(11, 0), C(9, 1), C(7, 2), C(5, 3), C(2, 0)]
    for money, want in ((4, 15), (5, 45), (9, 45), (10, 75), (14, 75)):
        s = mk(bh, jokers=["rg_bootstraps"], money=money)
        eq(play(s)["score"], want, "P8 bootstraps $%d → %d" % (money, want))
    s = mk(bh, money=10)
    eq(play(s)["score"], 15, "P8 bootstraps 无卡对照 $10 → 15")

    # --- Flash Card：本局累计重掷数 ×2 倍率 ---
    for rerolls, want in ((0, 15), (1, 45), (3, 105)):
        s = mk(bh, jokers=["rg_flash_card"], rerolls=rerolls)
        eq(play(s)["score"], want, "P8 flash_card rerolls=%d → %d"
           % (rerolls, want))
    s = mk([C(7, 0)], money=100)
    force_shop(s, JCFG)
    s["money"] = 100
    RC.shop_action(s, JCFG, "reroll")
    eq(s["rerolls"], 1, "P8 flash_card 付费重掷计数 +1")
    s["freeRerolls"] = 1
    before_money = s["money"]
    RC.shop_action(s, JCFG, "reroll")
    eq((s["rerolls"], s["money"]), (2, before_money),
       "P8 flash_card 免费重掷也计数且不花钱")

    # --- Glass Joker：每碎一张玻璃 ×0.75（bp 累积：100+75n） ---
    gh = [C(7, 0), C(7, 1), C(3, 2), C(5, 3), C(9, 0)]
    for broken, want in ((0, 48), (1, 84), (2, 120), (3, 156)):
        s = mk(gh, jokers=["rg_glass_joker"], glassBroken=broken)
        eq(play(s, [0, 1])["score"], want,
           "P8 glass_joker glassBroken=%d → %d" % (broken, want))
    hit = _scan_seed(lambda sd: RC.rand(sd, "glass", 1, 1, 0) % 4 == 0)
    s = mk([EC(7, 0, enh="glass"), C(7, 1)], jokers=["rg_glass_joker"],
           seed=hit, deck=FILL, ecfg=ECFG)
    eq(play(s, [0, 1])["score"], 96,
       "P8 glass_joker 碎前本手按旧计数计分 96 (seed=%d)" % hit)
    eq(s["glassBroken"], 1, "P8 glass_joker 碎玻璃计数进 session（1）")

    # --- Campfire：每卖出一张牌 ×0.25（bp 累积 100+25n，wiki 原值；Boss 击败重置） ---
    for sold, want in ((0, 48), (1, 60), (2, 72), (3, 84)):
        s = mk(gh, jokers=["rg_campfire"], jokersSold=sold)
        eq(play(s, [0, 1])["score"], want,
           "P8 campfire jokersSold=%d → %d" % (sold, want))
    s = mk([C(7, 0)], jokers=["rg_joker", "rg_campfire"], money=100)
    force_shop(s, JCFG)
    RC.shop_action(s, JCFG, "sell", "1")
    eq(s["jokersSold"], 1, "P8 campfire 卖小丑计数进 session（1）")
    s["phase"] = "blind"
    rehand(s, gh)
    r = play(s, [0, 1])
    eq(r["score"], 60, "P8 campfire 卖掉一张后本手 ×1.25 → 60")
    eq((r["breakdown"][-1]["after"]["mult"],
        r["breakdown"][-1]["after"]["bp"],
        r["breakdown"][-1]["after"]["score"]), (2, 12500, 60),
       "P8 campfire after 快照 mult=2 / bp=12500 / score=60（分数级不动 mult）")

    # --- Four Fingers：4 张同花/顺子/同花顺（5 张照旧） ---
    eq(RC.hand_type([C(4, 1), C(7, 1), C(9, 1), C(11, 1)], True),
       ("flush", [0, 1, 2, 3]), "P8 four_fingers 4 张同花成立")
    eq(RC.hand_type([C(4, 1), C(7, 1), C(9, 1), C(11, 1)], False),
       ("high_card", [3]), "P8 four_fingers 无卡 4 张同花不成立")
    eq(RC.hand_type([C(5, 0), C(6, 1), C(7, 2), C(8, 3)], True),
       ("straight", [0, 1, 2, 3]), "P8 four_fingers 4 张顺子成立")
    eq(RC.hand_type([C(5, 1), C(6, 1), C(7, 1), C(8, 1)], True),
       ("straight_flush", [0, 1, 2, 3]), "P8 four_fingers 4 张同花顺成立")
    eq(RC.hand_type([C(14, 0), C(2, 1), C(3, 2), C(4, 3)], True),
       ("straight", [0, 1, 2, 3]), "P8 four_fingers A234 低顺成立")
    eq(RC.hand_type(H_FLUSH, True), ("flush", [0, 1, 2, 3, 4]),
       "P8 four_fingers 5 张同花判定不变")
    eq(RC.hand_type([C(4, 1), C(5, 1), C(9, 1), C(11, 1), C(2, 2)], True)[0],
       "high_card", "P8 four_fingers 5 张里有杂色仍不判同花")
    s = mk([C(4, 1), C(7, 1), C(9, 1), C(11, 1)],
           jokers=["rg_four_fingers"])
    eq(play(s)["score"], (35 + 4 + 7 + 9 + 10) * 4,
       "P8 four_fingers 4 张同花计分 260")
    s = mk([C(4, 1), C(7, 1), C(9, 1), C(11, 1)])
    eq(play(s)["score"], 15, "P8 four_fingers 无卡对照 4 张同花 15")
    s = mk([C(5, 0), C(6, 1), C(7, 2), C(8, 3)],
           jokers=["rg_four_fingers"])
    eq(play(s)["score"], (30 + 5 + 6 + 7 + 8) * 4,
       "P8 four_fingers 4 张顺子计分 224")
    s = mk([C(5, 1), C(6, 1), C(7, 1), C(8, 1)],
           jokers=["rg_four_fingers"])
    eq(play(s)["score"], (100 + 5 + 6 + 7 + 8) * 8,
       "P8 four_fingers 4 张同花顺计分 1008")
    s = mk([C(14, 0), C(2, 1), C(3, 2), C(4, 3)],
           jokers=["rg_four_fingers"])
    eq(play(s)["score"], (30 + 11 + 2 + 3 + 4) * 4,
       "P8 four_fingers A234 低顺计分 200")
    s = mk([C(4, 1), C(7, 1), C(9, 1), C(11, 1)],
           jokers=["rg_four_fingers", "rg_the_tribe"])
    eq(play(s)["score"], (35 + 4 + 7 + 9 + 10) * 8,
       "P8 four_fingers 4 张同花触发 The Tribe ×2 → 520")
    s = mk([C(4, 1), C(7, 1), C(9, 1), C(11, 1)],
           jokers=["rg_four_fingers", "rg_droll"])
    eq(play(s)["score"], (35 + 4 + 7 + 9 + 10) * (4 + 10),
       "P8 four_fingers 4 张同花触发 hand_contains +10 → 910")
    s = mk([C(4, 1), C(7, 1), C(9, 1), C(11, 1)], jokers=["rg_droll"])
    eq(play(s)["score"], 15, "P8 four_fingers 无卡时 hand_contains 不触发 15")

    # --- The Tribe：打同花 ×2；非同一手不触发 ---
    s = mk(H_FLUSH, jokers=["rg_the_tribe"])
    eq(play(s)["score"], (35 + 4 + 5 + 9 + 10 + 2) * 8,
       "P8 the_tribe 同花 ×2 → 520")
    s = mk(H_FLUSH)
    eq(play(s)["score"], (35 + 4 + 5 + 9 + 10 + 2) * 4,
       "P8 the_tribe 无卡对照 260")
    s = mk(H_STRAIGHT, jokers=["rg_the_tribe"])
    eq(play(s)["score"], (30 + 4 + 5 + 6 + 7 + 8) * 4,
       "P8 the_tribe 顺子不触发 240")

    # --- Baron：手中每张 K 逐张 ×1.5（bp 累积，最终一次取整） ---
    b0 = [C(7, 0), C(7, 1), C(3, 2), C(5, 3), C(9, 0)]
    b1 = [C(7, 0), C(7, 1), C(13, 2), C(5, 3), C(9, 0)]
    b2 = [C(7, 0), C(7, 1), C(13, 2), C(13, 3), C(9, 0)]
    b4 = [C(7, 0), C(7, 1), C(13, 2), C(13, 3), C(13, 0), C(13, 1)]
    for hand, want, tag in ((b0, 48, "0 张"),
                            (b1, 24 * 2 * 15000 // 10000, "1 张"),
                            (b2, 24 * 2 * 22500 // 10000, "2 张"),
                            (b4, 24 * 2 * 50625 // 10000, "4 张")):
        s = mk(hand, jokers=["rg_baron"])
        eq(play(s, [0, 1])["score"], want, "P8 baron 手中 %s K → %d"
           % (tag, want))

    # --- Mime：held 效果额外触发 1 次（Shoot the Moon / Baron / Steel / Gold） ---
    mh = [C(7, 0), C(7, 1), C(12, 2), C(12, 3), C(2, 0)]
    s = mk(mh, jokers=["rg_shoot_the_moon"])
    eq(play(s, [0, 1])["score"], 24 * (2 + 26),
       "P8 mime 对照 Shoot the Moon 两张 Q +26 → 672")
    s = mk(mh, jokers=["rg_shoot_the_moon", "rg_mime"])
    eq(play(s, [0, 1])["score"], 24 * (2 + 52),
       "P8 mime 重触发 Shoot the Moon 两张 Q 各两次 → 1296")
    s = mk(b2, jokers=["rg_baron", "rg_mime"])
    eq(play(s, [0, 1])["score"], 24 * 2 * 50625 // 10000,
       "P8 mime 重触发 Baron（2 K ×4 次 → bp 50625）243")
    sh = [C(7, 0), C(7, 1), EC(5, 2, enh="steel"), C(3, 3), C(9, 0)]
    s = mk(sh, jokers=[], ecfg=ECFG)
    eq(play(s, [0, 1])["score"], 24 * 2 * 15000 // 10000,
       "P8 mime 对照 Steel 一次 ×1.5 → 72")
    s = mk(sh, jokers=["rg_mime"], ecfg=ECFG)
    eq(play(s, [0, 1])["score"], 24 * 2 * 22500 // 10000,
       "P8 mime 重触发 Steel 两次（bp 22500）→ 108")
    s = mk([EC(3, 1, enh="gold")], jokers=[], money=10, ecfg=ECFG)
    RC._round_end(s, CFG)
    eq(s["money"], 13, "P8 mime 对照 黄金关底 +$3")
    s = mk([EC(3, 1, enh="gold")], jokers=["rg_mime"], money=10, ecfg=ECFG)
    RC._round_end(s, CFG)
    eq(s["money"], 16, "P8 mime 重触发黄金增强关底 +$6")
    rf = [C(7, 0), C(7, 1), C(5, 2), C(3, 3), C(9, 0)]
    s = mk(rf, jokers=["rg_raised_fist"])
    eq(play(s, [0, 1])["score"], 24 * (2 + 6),
       "P8 mime 对照 Raised Fist 最小点 3 ×2 → 192")
    s = mk(rf, jokers=["rg_raised_fist", "rg_mime"])
    eq(play(s, [0, 1])["score"], 24 * (2 + 12),
       "P8 mime 重触发 Raised Fist → 336")

    # P7-6 抽卡联动：8 张新卡的 up2 SSR 贴纸（抽到即进本局小丑池）
    owned = ["51", "52", "53", "55", "60", "61", "65", "74"]
    want = {"rg_glass_joker", "rg_flash_card", "rg_baron", "rg_four_fingers",
            "rg_the_tribe", "rg_campfire", "rg_bootstraps", "rg_mime"}
    got = set(RG._joker_pool_for(owned))
    rec("P8 抽卡池映射：8 张新卡贴纸全部接上", want <= got,
        "missing=%r" % sorted(want - got))


# ================================================================
# 6.11 P8 反制 Boss（Goad/Head/Plant 削弱语义 + Plant 最低 Ante）
# ================================================================

def t_p8_bosses():
    """削弱 = 出牌段与 held 段都不产生数值/触发，但牌型判定照常。"""
    spade_flush = [C(4, 0), C(5, 0), C(9, 0), C(11, 0), C(2, 0)]
    heart_flush = [C(4, 1), C(5, 1), C(9, 1), C(11, 1), C(2, 1)]
    # The Goad：♠ 全削弱但仍是同花；非目标花色正常
    s = mk(spade_flush, boss="the_goad", bossDefs=BOS)
    r = play(s)
    eq((r["handType"], r["score"]), ("flush", 35 * 4),
       "P8 goad ♠同花仍判同花但五张不计分 140")
    s = mk(spade_flush)
    eq(play(s)["score"], (35 + 4 + 5 + 9 + 10 + 2) * 4,
       "P8 goad 无词条对照 260")
    s = mk(heart_flush, boss="the_goad", bossDefs=BOS)
    eq(play(s)["score"], 260, "P8 goad ♥非目标牌正常 260")
    s = mk(spade_flush, jokers=["rg_wrathful"],
           boss="the_goad", bossDefs=BOS)
    eq(play(s)["score"], 140,
       "P8 goad 削弱牌不触发 card_scored（Wrathful +15 失效）")
    s = mk(spade_flush, jokers=["rg_wrathful"])
    eq(play(s)["score"], 65 * 19, "P8 goad 无词条 Wrathful 正常 1235")

    # The Head：♥ 等价语义
    s = mk(heart_flush, boss="the_head", bossDefs=BOS)
    eq((play(s)["handType"], s["roundScore"]), ("flush", 140),
       "P8 head ♥同花仍判同花但五张不计分 140")
    s = mk(spade_flush, boss="the_head", bossDefs=BOS)
    eq(play(s)["score"], 260, "P8 head ♠非目标牌正常 260")
    # held 段：♥ Q 被削 → Shoot the Moon 不触发（对子用 ♣/♦，避开词条花色）
    hq = [C(7, 2), C(7, 3), C(12, 1), C(2, 0)]
    s = mk(hq, jokers=["rg_shoot_the_moon"],
           boss="the_head", bossDefs=BOS)
    eq(play(s, [0, 1])["score"], 48,
       "P8 head 削弱 held ♥Q：Shoot the Moon 不触发 48")
    s = mk(hq, jokers=["rg_shoot_the_moon"],
           boss="the_goad", bossDefs=BOS)
    eq(play(s, [0, 1])["score"], 360,
       "P8 goad 不削 ♥Q：Shoot the Moon 正常 360")

    # The Plant：人头牌削弱；非人头牌照常；Baron 的 K 被削
    ph = [C(13, 0), C(12, 1), C(11, 3), C(7, 2), C(2, 0)]
    s = mk(ph, boss="the_plant", bossDefs=BOS)
    eq((play(s)["handType"], s["roundScore"]), ("high_card", 5),
       "P8 plant 高牌 K 被削后只剩基础 5")
    s = mk(ph)
    eq(play(s)["score"], 15, "P8 plant 无词条 K 高牌 15")
    fl = [C(13, 1), C(12, 1), C(11, 1), C(4, 1), C(6, 1)]
    s = mk(fl, boss="the_plant", bossDefs=BOS)
    eq(play(s)["score"], (35 + 4 + 6) * 4,
       "P8 plant 同花里非人头 4/6 照常计分 180")
    s = mk(fl)
    eq(play(s)["score"], (35 + 10 + 10 + 10 + 4 + 6) * 4,
       "P8 plant 无词条同花 300")
    s = mk([C(7, 0), C(7, 1), C(13, 2), C(5, 3), C(9, 0)],
           jokers=["rg_baron"], boss="the_plant", bossDefs=BOS)
    eq(play(s, [0, 1])["score"], 48,
       "P8 plant 削弱 held K：Baron 不触发 48")
    s = mk([EC(13, 1, enh="stone"), C(7, 2)],
           boss="the_plant", bossDefs=BOS, ecfg=ECFG)
    eq(play(s)["score"], 5 + 50 + 7,
       "P8 plant 石头牌无点数不被削（仍 +50 筹码）62")
    # Plant 最低 Ante 4：未到 Ante 不进抽取池
    only = {"the_plant": BOS["the_plant"]}
    s = RC.new_session(1, "t", {}, bcfg=only)
    s["ante"] = 1
    s["blindIndex"] = 3
    eq(RC._pick_boss(s), "", "P8 plant Ante1 不出现")
    s = RC.new_session(1, "t", {}, bcfg=only)
    s["ante"] = 3
    s["blindIndex"] = 9
    eq(RC._pick_boss(s), "", "P8 plant Ante3 不出现")
    s = RC.new_session(1, "t", {}, bcfg=only)
    s["ante"] = 4
    s["blindIndex"] = 10
    eq(RC._pick_boss(s), "the_plant", "P8 plant Ante4 才出现")


# ================================================================
# 6.12 P9 九张新卡（卡池3 贴纸：Matador/Erosion/Lucky Cat/Stuntman/
# Flower Pot/Cloud 9/Merry Andy/Smeared Joker/Shortcut）
# ================================================================

def t_p9_jokers():
    """P9：9 张 wiki 原值新卡，每张 ≥2 条（生效/不生效 + 边界）。
    期望值全部手算写死。"""
    if _need_file("P9 新卡"):
        return

    # --- Matador：Boss 关 +8 倍率；小盲/大盲不触发 ---
    s = mk(H_PAIR7, jokers=["rg_matador"], blindNo=2)
    eq(play(s, [0, 1])["score"], 24 * (2 + 8), "P9 matador Boss 关 +8 倍率 240")
    for bn, tag in ((0, "小盲"), (1, "大盲")):
        s = mk(H_PAIR7, jokers=["rg_matador"], blindNo=bn)
        eq(play(s, [0, 1])["score"], 48, "P9 matador %s不触发 48" % tag)
    s = mk(H_PAIR7, jokers=["rg_matador"], blindNo=2,
           boss="the_wall", bossDefs=BOS)
    eq(play(s, [0, 1])["score"], 240,
       "P9 matador Boss 关带词条（Wall 不改分）仍 240")

    # --- Erosion：每销毁 1 张 +4 倍率（removed 集合计数） ---
    s = mk(H_PAIR7, jokers=["rg_erosion"])
    eq(play(s, [0, 1])["score"], 48, "P9 erosion 零销毁 48")
    s = mk(H_PAIR7, jokers=["rg_erosion"],
           cardMods={"2:0": {"removed": True}, "3:0": {"removed": True}})
    eq(RC.cards_removed(s), 2, "P9 erosion 销毁计数 2")
    eq(play(s, [0, 1])["score"], 24 * (2 + 8), "P9 erosion 2 张 +8 倍率 240")
    s = mk([C(3, 0), C(4, 1), C(7, 2)])
    RC._remove_card_forever(s, C(3, 0))
    RC._remove_card_forever(s, C(4, 1))
    RC._remove_card_forever(s, C(3, 0))          # 同一张重复销毁只算一次
    eq(RC.cards_removed(s), 2, "P9 erosion 真引擎销毁累计 2（重复不叠加）")

    # --- Lucky Cat：每次 Lucky 触发 ×0.25（会话累计；双效果各算一次） ---
    s = mk(H_PAIR7, jokers=["rg_lucky_cat"])
    eq(play(s, [0, 1])["score"], 48, "P9 lucky_cat 零触发 48")
    s = mk(H_PAIR7, jokers=["rg_lucky_cat"], luckyTriggers=2)
    eq(play(s, [0, 1])["score"], 72, "P9 lucky_cat 已触发 2 次 ×1.5 72")
    hit_m = _scan_seed(lambda sd: RC.rand(sd, "lucky", 1, 1, 0, 0, 0) % 5 == 0
                       and RC.rand(sd, "lucky", 1, 1, 0, 0, 1) % 15 != 0)
    s = mk([EC(7, 0, enh="lucky"), C(7, 1)], jokers=["rg_lucky_cat"],
           seed=hit_m, money=10, ecfg=ECFG)
    r = play(s, [0, 1])
    eq((s["luckyTriggers"], r["score"]), (1, 660),
       "P9 lucky_cat Lucky +倍率触发 1 次 → 660")
    hit_y = _scan_seed(lambda sd: RC.rand(sd, "lucky", 1, 1, 0, 0, 0) % 5 != 0
                       and RC.rand(sd, "lucky", 1, 1, 0, 0, 1) % 15 == 0)
    s = mk([EC(7, 0, enh="lucky"), C(7, 1)], jokers=["rg_lucky_cat"],
           seed=hit_y, money=10, ecfg=ECFG)
    r = play(s, [0, 1])
    eq((s["luckyTriggers"], r["score"], s["money"]), (1, 60, 30),
       "P9 lucky_cat Lucky +$ 触发 1 次 → 分 60 / 钱 30")
    hit_b = _scan_seed(lambda sd: RC.rand(sd, "lucky", 1, 1, 0, 0, 0) % 5 == 0
                       and RC.rand(sd, "lucky", 1, 1, 0, 0, 1) % 15 == 0)
    s = mk([EC(7, 0, enh="lucky"), C(7, 1)], jokers=["rg_lucky_cat"],
           seed=hit_b, money=10, ecfg=ECFG)
    r = play(s, [0, 1])
    eq((s["luckyTriggers"], r["score"]), (2, 792),
       "P9 lucky_cat 双触发计 2 次 → ×1.5 792")

    # --- Stuntman：+250 筹码 / 手牌上限 -2 ---
    s = mk(H_PAIR7, jokers=["rg_stuntman"])
    eq(RC.effective_hand_size(s, JCFG), 6, "P9 stuntman 手牌上限 8-2=6")
    eq(play(s, [0, 1])["score"], (10 + 14 + 250) * 2,
       "P9 stuntman +250 筹码 548")
    s = mk([C(7, 0)], jokers=["rg_stuntman"])
    force_shop(s, JCFG)
    RC.shop_action(s, JCFG, "next")
    eq(len(s["hand"]), 6, "P9 stuntman 进下一关只发 6 张")

    # --- Flower Pot：打出牌含 ♠♥♣♦ 四色 ×3 ---
    four = [C(7, 0), C(7, 1), C(3, 2), C(3, 3)]
    s = mk(four, jokers=["rg_flower_pot"])
    eq(play(s, [0, 1, 2, 3])["score"], (20 + 7 + 7 + 3 + 3) * 2 * 3,
       "P9 flower_pot 四花色 ×3 240")
    s = mk(four)
    eq(play(s, [0, 1, 2, 3])["score"], 80, "P9 flower_pot 无卡对照 80")
    three = [C(7, 0), C(7, 1), C(3, 2), C(3, 0)]
    s = mk(three, jokers=["rg_flower_pot"])
    eq(play(s, [0, 1, 2, 3])["score"], 80, "P9 flower_pot 三花色不触发 80")
    wild = [C(7, 0), C(7, 1), C(3, 2), EC(3, 1, enh="wild")]
    s = mk(wild, jokers=["rg_flower_pot"], ecfg=ECFG)
    eq(play(s, [0, 1, 2, 3])["score"], 240,
       "P9 flower_pot wild 补第四色 240")
    stone = [C(7, 0), C(7, 1), C(3, 2), EC(9, 3, enh="stone")]
    s = mk(stone, jokers=["rg_flower_pot"], ecfg=ECFG)
    eq(play(s, [0, 1, 2, 3])["score"], (10 + 7 + 7 + 50) * 2,
       "P9 flower_pot stone 无花色不计 148")

    # --- Cloud 9：关底全牌组每张 9 给 $1 ---
    s = mk([C(9, 0), C(9, 1), C(2, 2)], jokers=["rg_cloud_9"], money=10)
    s["deck"] = [C(9, 2), C(3, 0)]
    s["discardPile"] = [C(9, 3)]
    RC._round_end(s, JCFG)
    eq(s["money"], 14, "P9 cloud_9 全牌组 4 张 9 → +$4")
    s = mk([C(2, 0)], jokers=["rg_cloud_9"], money=10)
    s["deck"] = []
    RC._round_end(s, JCFG)
    eq(s["money"], 10, "P9 cloud_9 无 9 → +$0")
    s = mk([EC(9, 0, enh="stone"), C(9, 1)], jokers=["rg_cloud_9"],
           money=10, ecfg=ECFG)
    s["deck"] = []
    RC._round_end(s, JCFG)
    eq(s["money"], 11, "P9 cloud_9 石头 9 不计，只算普通 9 +$1")
    s = mk([C(9, 0), C(9, 0)], jokers=["rg_cloud_9"], money=10)
    s["deck"] = []
    RC._round_end(s, JCFG)
    eq(s["money"], 12, "P9 cloud_9 同点副本按张计数 +$2")

    # --- Merry Andy：弃牌 +3 / 手牌 -1 ---
    s = mk(H_PAIR7, jokers=["rg_merry_andy"])
    eq((RC.effective_discards(s, JCFG), RC.effective_hand_size(s, JCFG)),
       (6, 7), "P9 merry_andy 弃牌 6 / 手牌 7")
    force_shop(s, JCFG)
    RC.shop_action(s, JCFG, "next")
    eq((s["discards"], len(s["hand"])), (6, 7),
       "P9 merry_andy 进关后 6 弃 7 手")
    discard(s, [0])
    eq(len(s["hand"]), 7, "P9 merry_andy 弃 1 张后补回 7")
    s = mk(H_PAIR7, jokers=["rg_merry_andy"],
           boss="the_water", bossDefs=BOS)
    eq(RC.effective_discards(s, JCFG), 0,
       "P9 merry_andy The Water 覆盖为 0 弃")

    # --- Smeared Joker：♥♦ 同组、♠♣ 同组（只改同花判定） ---
    hd = [C(4, 1), C(5, 3), C(9, 1), C(11, 3), C(2, 1)]
    eq(RC.hand_type(hd, False, True)[0], "flush", "P9 smeared ♥♦ 跨组同花")
    eq(RC.hand_type(hd)[0], "high_card", "P9 smeared 无卡不判同花")
    sc = [C(4, 0), C(5, 2), C(9, 0), C(11, 2), C(2, 0)]
    eq(RC.hand_type(sc, False, True)[0], "flush", "P9 smeared ♠♣ 跨组同花")
    cross = [C(4, 1), C(5, 0), C(9, 1), C(11, 0), C(2, 1)]
    eq(RC.hand_type(cross, False, True)[0], "high_card",
       "P9 smeared ♥♠ 不合并")
    s = mk(hd, jokers=["rg_smeared"])
    eq(play(s)["score"], (35 + 4 + 5 + 9 + 10 + 2) * 4,
       "P9 smeared 跨组同花计分 260")
    s = mk(hd, jokers=["rg_smeared", "rg_the_tribe"])
    eq(play(s)["score"], (35 + 4 + 5 + 9 + 10 + 2) * 8,
       "P9 smeared 跨组同花触发 The Tribe ×2 520")
    s = mk([C(4, 1), C(5, 3), C(9, 1), C(11, 3)],
           jokers=["rg_smeared", "rg_four_fingers"])
    eq(play(s)["score"], (35 + 4 + 5 + 9 + 10) * 4,
       "P9 smeared + four_fingers 4 张跨组同花 252")

    # --- Shortcut：顺子跳点（5 张仍需 5 张；A 高低照旧） ---
    gap = [C(2, 0), C(4, 1), C(6, 2), C(8, 3), C(10, 0)]
    eq(RC.hand_type(gap, False, False, True)[0], "straight",
       "P9 shortcut 2-4-6-8-10 跳点顺")
    eq(RC.hand_type(gap)[0], "high_card", "P9 shortcut 无卡高牌")
    s = mk(gap, jokers=["rg_shortcut"])
    eq(play(s)["score"], (30 + 2 + 4 + 6 + 8 + 10) * 4,
       "P9 shortcut 跳点顺计分 240")
    alow = [C(14, 0), C(3, 1), C(5, 2), C(7, 3), C(9, 0)]
    eq(RC.hand_type(alow, False, False, True)[0], "straight",
       "P9 shortcut A-3-5-7-9 A 低顺")
    s = mk(alow, jokers=["rg_shortcut"])
    eq(play(s)["score"], (30 + 11 + 3 + 5 + 7 + 9) * 4,
       "P9 shortcut A 低跳点计分 260")
    bad = [C(2, 0), C(4, 1), C(6, 2), C(8, 3), C(11, 0)]
    eq(RC.hand_type(bad, False, False, True)[0], "high_card",
       "P9 shortcut 差 3 不算跳点顺")
    eq(RC.hand_type([C(2, 0), C(4, 1), C(6, 2)], False, False, True)[0],
       "high_card", "P9 shortcut 3 张不成顺")
    eq(RC.hand_type([C(2, 0), C(4, 1), C(6, 2), C(8, 3)],
                    False, False, True)[0], "high_card",
       "P9 shortcut 4 张无 Four Fingers 不成立")
    eq(RC.hand_type([C(2, 0), C(4, 1), C(6, 2), C(8, 3)],
                    True, False, True)[0], "straight",
       "P9 shortcut 配 four_fingers 4 张跳点顺成立")
    s = mk(gap, jokers=["rg_shortcut", "rg_crazy"])
    eq(play(s)["score"], (30 + 2 + 4 + 6 + 8 + 10) * (4 + 12),
       "P9 shortcut 触发 hand_contains 顺子 +12 倍率 960")

    # --- 卡池3 贴纸映射（P7-6：抽到即进本局小丑池） ---
    want = {"rg_matador": "92", "rg_erosion": "96", "rg_lucky_cat": "87",
            "rg_stuntman": "82", "rg_flower_pot": "79", "rg_cloud_9": "81",
            "rg_merry_andy": "85", "rg_smeared": "83", "rg_shortcut": "95"}
    for jid, sid in sorted(want.items()):
        eq(JCFG.get(jid, {}).get("sticker"), sid,
           "P9 贴纸映射 %s→%s" % (jid, sid))
    got = set(RG._joker_pool_for(sorted(want.values())))
    rec("P9 抽卡池映射：9 张新卡贴纸全部接上", set(want) <= got,
        "missing=%r" % sorted(set(want) - got))
    all_stickers = [r.get("sticker") for r in FILE.values()]
    rec("P9 全池贴纸无重复（%d 张）" % len(all_stickers),
        len(all_stickers) == len(set(all_stickers)),
        "n=%d uniq=%d" % (len(all_stickers), len(set(all_stickers))))


def t_p10a_jokers():
    """P10a：8 张补卡（7 Common + Cartomancer Uncommon），每张 ≥2 条
    （生效/边界）+ 跳过补充包流程回归 + 造卡时机（槽满/过滤/确定性）。
    期望值全部手算写死；随机类全部 seed 派生后精确断言。"""
    if _need_file("P10a 新卡"):
        return
    tarot_pool = sorted(cid for cid, d in CCFG.items() if d.get("kind") == "tarot")
    rec("P10a 塔罗池非空（%d 张）" % len(tarot_pool), bool(tarot_pool))

    # ================= 8 Ball：计分的 8 每张 1/4 造塔罗（槽满不造） =================
    hit = _scan_seed(lambda sd: RC.rand(sd, "chance", 1, 0) % 4 == 0)
    miss = _scan_seed(lambda sd: RC.rand(sd, "chance", 1, 0) % 4 != 0)
    one8 = [C(8, 0), C(3, 1), C(5, 2)]
    s = mk(one8, jokers=["rg_8_ball"], ccfg=CCFG, seed=hit)
    r = play(s, [0])
    want_tarot = tarot_pool[RC.rand(hit, "make_tarot", 1, 0) % len(tarot_pool)]
    eq([x["id"] for x in s["consumables"]], [want_tarot],
       "P10a 8ball 命中 1/4 → 塔罗入槽（seed 派生精确）")
    eq(r["score"], 13, "P10a 8ball 计分不变（高牌 8 = 13）")
    eq(s["makeSeq"], 1, "P10a 8ball 造卡成功 makeSeq=1")
    s = mk([C(8, 0), C(3, 1), C(5, 2)], jokers=["rg_8_ball"], ccfg=CCFG,
           seed=miss)
    play(s, [0])
    eq(s["consumables"], [], "P10a 8ball 单张 8 未命中 → 不造塔罗")
    s = mk(H_PAIR7, jokers=["rg_8_ball"], ccfg=CCFG, seed=hit)
    play(s, [0, 1])
    eq(s["consumables"], [], "P10a 8ball 非 8 不掷/不造")
    s = mk_cons(one8, ids=["mercury", "venus"], jokers=["rg_8_ball"],
                seed=hit)
    play(s, [0])
    eq([x["id"] for x in s["consumables"]], ["mercury", "venus"],
       "P10a 8ball 槽满不生成（原有两张不动）")
    eq(s["makeSeq"], 0, "P10a 8ball 槽满不消耗随机流")
    s2 = mk(one8, jokers=["rg_8_ball"], ccfg=CCFG, seed=hit)
    play(s2, [0])
    eq([x["id"] for x in s2["consumables"]], [want_tarot],
       "P10a 8ball 同 seed 同塔罗（确定性）")

    # ================= Superposition：顺子 + 手中 A → 塔罗 =================
    sup_hand = [C(14, 0), C(5, 1), C(6, 2), C(7, 3), C(8, 0),
                C(9, 1), C(2, 2), C(3, 3)]
    s = mk(sup_hand, jokers=["rg_superposition"], ccfg=CCFG)
    r = play(s, [1, 2, 3, 4, 5])
    eq(r["handType"], "straight", "P10a superposition 5-9 顺子")
    eq(len(s["consumables"]), 1, "P10a superposition 手中 A + 顺子 → 塔罗")
    eq(CCFG[s["consumables"][0]["id"]]["kind"], "tarot",
       "P10a superposition 生成的是塔罗")
    eq(r["score"], (30 + 5 + 6 + 7 + 8 + 9) * 4,
       "P10a superposition 塔罗不影响本手分 260")
    no_ace = [C(2, 0), C(5, 1), C(6, 2), C(7, 3), C(8, 0),
              C(9, 1), C(3, 2), C(4, 3)]
    s = mk(no_ace, jokers=["rg_superposition"], ccfg=CCFG)
    play(s, [1, 2, 3, 4, 5])
    eq(s["consumables"], [], "P10a superposition 手里没 A 不造")
    ace_played = [C(14, 0), C(2, 1), C(3, 2), C(4, 3), C(5, 0),
                  C(7, 1), C(8, 2), C(9, 3)]
    s = mk(ace_played, jokers=["rg_superposition"], ccfg=CCFG)
    r = play(s, [0, 1, 2, 3, 4])
    eq(r["handType"], "straight", "P10a superposition A2345 低顺")
    eq(s["consumables"], [], "P10a superposition A 打出不算「手中」不造")
    s = mk(H_PAIR7, jokers=["rg_superposition"], ccfg=CCFG)
    play(s, [0, 1])
    eq(s["consumables"], [], "P10a superposition 非顺子不造")
    s = mk_cons(sup_hand, ids=["mercury", "venus"],
                jokers=["rg_superposition"])
    play(s, [1, 2, 3, 4, 5])
    eq(len(s["consumables"]), 2, "P10a superposition 槽满不造（仍 2）")

    # ================= Hallucination：开包 1/2 造塔罗 =================
    pack_hit = _scan_seed(lambda sd: RC.rand(sd, "packchance", 1, 0) % 2 == 0)
    pack_miss = _scan_seed(lambda sd: RC.rand(sd, "packchance", 1, 0) % 2 != 0)

    def _buy_and_open(seed, idx=0, ids=None):
        s = mk([C(7, 0)], jokers=["rg_hallucination"], ccfg=CCFG,
               money=100, seed=seed)
        if ids:
            s["consumables"] = [{"uid": i + 1, "id": cid}
                                for i, cid in enumerate(ids)]
            s["consumableSeq"] = len(ids) + 1
        force_shop(s, JCFG)
        RC.shop_action(s, JCFG, "buy_pack")
        return s, RC.open_pack(s, idx, JCFG)

    s, res = _buy_and_open(pack_hit, 0)
    eq(len(s["consumables"]), 2, "P10a hallucination 命中 1/2 → 选 1 + 塔罗")
    eq(CCFG[s["consumables"][1]["id"]]["kind"], "tarot",
       "P10a hallucination 第二张是塔罗")
    s, res = _buy_and_open(pack_miss, 0)
    eq(len(s["consumables"]), 1, "P10a hallucination 未命中 → 只有选中的 1 张")
    s, res = _buy_and_open(pack_hit, 0, ids=["mercury"])
    eq(len(s["consumables"]), 2, "P10a hallucination 选中后槽满 → 塔罗不生成")
    s, res = _buy_and_open(pack_hit, None)
    eq(res.get("skipped"), True, "P10a hallucination 跳过开包也算开包")
    eq(len(s["consumables"]), 1, "P10a hallucination 跳过时命中 → 塔罗入槽")
    eq(CCFG[s["consumables"][0]["id"]]["kind"], "tarot",
       "P10a hallucination 跳过生成的也是塔罗")

    # ================= Red Card：跳过补充包 +3 倍率 =================
    s = mk(H_PAIR7, jokers=["rg_red_card"], packsSkipped=0)
    eq(play(s, [0, 1])["score"], 48, "P10a red_card 跳过 0 次 48")
    s = mk(H_PAIR7, jokers=["rg_red_card"], packsSkipped=3)
    eq(play(s, [0, 1])["score"], 24 * (2 + 9),
       "P10a red_card 跳过 3 次 +9 倍率 264")
    s = mk([C(7, 0)], jokers=["rg_red_card"], ccfg=CCFG, money=100)
    force_shop(s, JCFG)
    RC.shop_action(s, JCFG, "buy_pack")
    eq(s["packsSkipped"], 0, "P10a red_card 买包不计数")
    res = RC.open_pack(s, None, JCFG)
    eq(res.get("skipped"), True, "P10a red_card 跳过返回 skipped")
    eq(s["packsSkipped"], 1, "P10a red_card 跳过计数 +1")
    eq(s["pendingPack"], [], "P10a red_card 跳过后待选清空")
    eq(RC.shop_view(s, JCFG)["pendingPack"], [],
       "P10a red_card 跳过后断线恢复不重开 3 选 1")
    eq(raises_ve(RC.shop_action, s, JCFG, "next"), None,
       "P10a red_card 跳过后可正常离店")
    s["hand"] = [dict(c) for c in H_PAIR7]
    s["deck"] = []
    eq(RC.play_hand(s, JCFG, [0, 1])["score"], 24 * (2 + 3),
       "P10a red_card 跳过 1 次后下一关对子 120")
    s = mk([C(7, 0)], jokers=["rg_red_card"], ccfg=CCFG, money=100)
    force_shop(s, JCFG)
    RC.shop_action(s, JCFG, "buy_pack")
    RC.open_pack(s, 0, JCFG)
    eq(s["packsSkipped"], 0, "P10a red_card 选卡不计数")
    s = mk_cons([C(7, 0)], ids=["mercury", "venus"],
                jokers=["rg_red_card"], money=10)
    s["phase"] = "shop"
    s["pendingPack"] = ["the_star", "the_moon", "the_sun"]
    s["pendingPackKind"] = "arcane"
    RC.open_pack(s, None, JCFG)
    eq(s["packsSkipped"], 1, "P10a red_card 消耗品槽满也能跳过")
    s2 = mk([C(7, 0)], jokers=["rg_red_card"], ccfg=CCFG)
    force_shop(s2, JCFG)
    if raises_ve(RC.open_pack, s2, None, JCFG) is None:
        rec("P10a red_card 无待选包跳过拒绝", False, "未抛错")
    else:
        rec("P10a red_card 无待选包跳过拒绝", True)

    # ================= Golden Ticket：金增强计分每张 +$4 =================
    s = mk([EC(7, 0, enh="gold"), C(7, 1), C(3, 2), C(5, 3), C(9, 0)],
           jokers=["rg_golden_ticket"], money=10, ecfg=ECFG)
    r = play(s, [0, 1])
    eq((r["score"], s["money"]), (48, 14),
       "P10a golden_ticket 1 张金牌计分 +$4")
    s = mk([EC(7, 0, enh="gold"), EC(7, 1, enh="gold")],
           jokers=["rg_golden_ticket"], money=10, ecfg=ECFG)
    play(s, [0, 1])
    eq((s["money"], s["consumables"]), (18, []),
       "P10a golden_ticket 2 张金牌 +$8")
    s = mk([C(7, 0), C(7, 1), EC(9, 2, enh="gold")],
           jokers=["rg_golden_ticket"], money=10, ecfg=ECFG)
    play(s, [0, 1])
    eq(s["money"], 10, "P10a golden_ticket 金牌留在手里不计分不给钱")
    s = mk(H_PAIR7, jokers=["rg_golden_ticket"], money=10, ecfg=ECFG)
    play(s, [0, 1])
    eq(s["money"], 10, "P10a golden_ticket 无金牌不给钱")
    s = mk([EC(7, 0, enh="mult"), C(7, 1)], jokers=["rg_golden_ticket"],
           money=10, ecfg=ECFG)
    play(s, [0, 1])
    eq(s["money"], 10, "P10a golden_ticket 非金增强不给钱")

    # ================= Riff-Raff：选盲注造 2 张 Common =================
    s = mk([C(7, 0)], jokers=["rg_riff_raff"], seed=777)
    RC._advance_blind(s, JCFG)
    riff_ids = [j["id"] for j in s["jokers"][1:]]
    eq(len(s["jokers"]), 3, "P10a riff_raff 新盲注造 2 张（槽位够）")
    eq(len(riff_ids), 2, "P10a riff_raff 恰好 2 张")
    rec("P10a riff_raff 只造 Common",
        all((JCFG.get(x) or {}).get("rarity") == "common" for x in riff_ids),
        repr(riff_ids))
    rec("P10a riff_raff 造卡无重复且非自身",
        len(set(riff_ids)) == 2 and "rg_riff_raff" not in riff_ids,
        repr(riff_ids))
    eq([j["uid"] for j in s["jokers"][1:]], [2, 3],
       "P10a riff_raff 造卡 uid 连续")
    rec("P10a riff_raff 造出的卡记入 jokerSeen（无放回）",
        all(x in (s.get("jokerSeen") or []) for x in riff_ids),
        repr(s.get("jokerSeen")))
    a = mk([C(7, 0)], jokers=["rg_riff_raff"], seed=777)
    b = mk([C(7, 0)], jokers=["rg_riff_raff"], seed=777)
    RC._advance_blind(a, JCFG)
    RC._advance_blind(b, JCFG)
    eq([j["id"] for j in a["jokers"]], [j["id"] for j in b["jokers"]],
       "P10a riff_raff 同 seed 同两张（确定性）")
    s = mk([C(7, 0)], jokers=["rg_riff_raff", "rg_joker", "rg_jolly",
                              "rg_crazy", "rg_mad"], seed=777)
    RC._advance_blind(s, JCFG)
    eq(len(s["jokers"]), 5, "P10a riff_raff 槽满一张也造不下")
    s = mk([C(7, 0)], jokers=["rg_riff_raff", "rg_joker", "rg_jolly",
                              "rg_crazy"], seed=777)
    RC._advance_blind(s, JCFG)
    eq(len(s["jokers"]), 5, "P10a riff_raff 只剩 1 槽 → 只造 1 张")
    s = mk([C(7, 0)], jokers=["rg_riff_raff", "rg_joker", "rg_jolly"],
           seed=777)
    s["jokerPool"] = ["rg_riff_raff", "rg_joker", "rg_jolly"]
    RC._advance_blind(s, JCFG)
    eq(len(s["jokers"]), 3, "P10a riff_raff 池内 Common 已拥有 → 不造")
    s = mk([C(7, 0)], jokers=["rg_riff_raff"], seed=777)
    s["jokerPool"] = ["rg_riff_raff", "rg_drunkard"]
    RC._advance_blind(s, JCFG)
    eq([j["id"] for j in s["jokers"]], ["rg_riff_raff", "rg_drunkard"],
       "P10a riff_raff 池过滤后只造可用的 Drunkard")
    eq(s["discards"], 4, "P10a riff_raff 造出的 Drunkard 本关立即 +1 弃牌")
    s = mk([C(7, 0)], jokers=["rg_riff_raff"], seed=777)
    s["jokerPool"] = ["rg_riff_raff", "rg_juggler"]
    RC._advance_blind(s, JCFG)
    eq(len(s["hand"]), 9, "P10a riff_raff 造出的 Juggler 本关手牌立即 +1")

    # ================= Cartomancer：选盲注造 1 张塔罗 =================
    s = mk([C(7, 0)], jokers=["rg_cartomancer"], ccfg=CCFG, seed=777)
    RC._advance_blind(s, JCFG)
    eq(len(s["consumables"]), 1, "P10a cartomancer 新盲注造 1 张消耗品")
    eq(CCFG[s["consumables"][0]["id"]]["kind"], "tarot",
       "P10a cartomancer 造的是塔罗")
    s2 = mk([C(7, 0)], jokers=["rg_cartomancer"], ccfg=CCFG, seed=777)
    RC._advance_blind(s2, JCFG)
    eq([x["id"] for x in s2["consumables"]],
       [x["id"] for x in s["consumables"]],
       "P10a cartomancer 同 seed 同塔罗（确定性）")
    s = mk_cons([C(7, 0)], ids=["mercury", "venus"],
                jokers=["rg_cartomancer"])
    RC._advance_blind(s, JCFG)
    eq(len(s["consumables"]), 2, "P10a cartomancer 槽满不造（仍 2）")

    # ================= Fortune Teller：每用 1 张塔罗 +1 倍率 =================
    s = mk(H_PAIR7, jokers=["rg_fortune_teller"], tarotsUsed=0)
    eq(play(s, [0, 1])["score"], 48, "P10a fortune_teller 未用塔罗 48")
    s = mk(H_PAIR7, jokers=["rg_fortune_teller"], tarotsUsed=2)
    eq(play(s, [0, 1])["score"], 24 * (2 + 2),
       "P10a fortune_teller 用过 2 张 +2 倍率 96")
    s = mk_cons(H_PAIR7, ids=["the_hermit"], jokers=["rg_fortune_teller"],
                money=10)
    RC.use_consumable(s, JCFG, 1)
    eq(s["tarotsUsed"], 1, "P10a fortune_teller 用塔罗计数 +1")
    eq(play(s, [0, 1])["score"], 24 * (2 + 1),
       "P10a fortune_teller 用过 1 张后对子 72")
    s = mk_cons(H_PAIR7, ids=["mercury"], jokers=["rg_fortune_teller"])
    RC.use_consumable(s, JCFG, 1)
    eq(s["tarotsUsed"], 0, "P10a fortune_teller 用星球不计数")
    s = mk_cons(H_PAIR7, ids=["the_hermit"], jokers=["rg_fortune_teller"])
    s["phase"] = "shop"
    RC.use_consumable(s, JCFG, 1)
    eq(s["tarotsUsed"], 1, "P10a fortune_teller 商店里用塔罗也计数")
    s = mk_cons(H_PAIR7, ids=["the_fool", "the_hermit"],
                jokers=["rg_fortune_teller"], money=10)
    RC.use_consumable(s, JCFG, 2)          # 先用隐士，记录 lastConsumable
    RC.use_consumable(s, JCFG, 1)          # 愚者复制隐士，本身仍是塔罗
    eq(s["tarotsUsed"], 2, "P10a fortune_teller 愚者也按塔罗计数")

    # ================= 贴纸映射（P7-6：抽到即进本局小丑池） =================
    want = {"rg_8_ball": "21", "rg_superposition": "32",
            "rg_hallucination": "78", "rg_red_card": "97",
            "rg_golden_ticket": "91", "rg_riff_raff": "104",
            "rg_fortune_teller": "43", "rg_cartomancer": "56"}
    for jid, sid in sorted(want.items()):
        eq(JCFG.get(jid, {}).get("sticker"), sid,
           "P10a 贴纸映射 %s→%s" % (jid, sid))
    got = set(RG._joker_pool_for(sorted(want.values())))
    rec("P10a 抽卡池映射：8 张新卡贴纸全部接上", set(want) <= got,
        "missing=%r" % sorted(set(want) - got))
    rec("P10a 全池贴纸无重复（%d 张）" % len(FILE),
        len({r.get("sticker") for r in FILE.values()}) == len(FILE),
        "n=%d" % len(FILE))
    rec("P10a 全部卡 rarity 字段合法（J2 起含 legendary）",
        all(r.get("rarity") in ("common", "uncommon", "rare", "legendary")
            for r in FILE.values()),
        "bad=%r" % [jid for jid, r in FILE.items()
                    if r.get("rarity") not in ("common", "uncommon", "rare",
                                               "legendary")])


def t_p10b_jokers():
    """P10b：8 张 Uncommon 深度卡（Blackboard/Hack/Oops! All 6s/Pareidolia/
    Space Joker/Troubadour/Seeing Double/Constellation），每张 ≥2 条（生效/
    边界）+ 全局开关隔离性回归（无该卡的局口径逐位不变）。"""
    if _need_file("P10b 新卡"):
        return

    # ================= Blackboard：手中全 ♠/♣ ×3（static held_suits 门） =================
    black = [C(7, 0), C(7, 2), C(9, 0), C(10, 2), C(2, 0)]
    s = mk(black, jokers=["rg_blackboard"])
    eq(play(s, [0, 1])["score"], 144,
       "P10b blackboard 手中全♠♣ ×3（对子 144）")
    s = mk([C(7, 0), C(7, 2), C(9, 0), C(10, 2), C(2, 1)],
           jokers=["rg_blackboard"])
    eq(play(s, [0, 1])["score"], 48,
       "P10b blackboard 手中含 ♦/♥ 不触发（48）")
    s = mk([C(7, 0), C(7, 2), C(9, 0), C(10, 2), EC(2, 3, enh="wild")],
           jokers=["rg_blackboard"], ecfg=ECFG)
    eq(play(s, [0, 1])["score"], 144,
       "P10b blackboard Wild 算任意花色（144）")
    s = mk([C(7, 0), C(7, 2), C(9, 0), C(10, 2), EC(2, 3, enh="stone")],
           jokers=["rg_blackboard"], ecfg=ECFG)
    eq(play(s, [0, 1])["score"], 144,
       "P10b blackboard Stone 无花色不计（144）")
    s = mk(black)
    eq(play(s, [0, 1])["score"], 48, "P10b blackboard 无卡对照（48）")
    s = mk([C(7, 0), C(7, 2)], jokers=["rg_blackboard"])
    eq(play(s, [0, 1])["score"], 144,
       "P10b blackboard 手中空（全出）= 全称空真（144）")
    # 直接校验 static 门（held_suits 不认 smeared：Smeared 只合并同花判定）
    s = mk(black, jokers=["rg_blackboard"])
    eq(RC._static_cond_ok(s, black[:2], "held_suits:0,2", held_cards=black[2:]),
       True, "P10b blackboard held_suits 全♠♣ true")
    eq(RC._static_cond_ok(s, black[:2], "held_suits:0,2",
                          held_cards=[C(3, 1)]), False,
       "P10b blackboard held_suits 含♥ false")

    # ================= Hack：打出的 2/3/4/5 每张额外触发 1 次 =================
    hack_straight = [C(2, 0), C(3, 1), C(4, 2), C(5, 3), C(6, 0)]
    s = mk(hack_straight, jokers=["rg_hack"])
    eq(play(s, [0, 1, 2, 3, 4])["score"], 256,
       "P10b hack 顺子 2-6 重触发 2/3/4/5（256）")
    s = mk(hack_straight)
    eq(play(s, [0, 1, 2, 3, 4])["score"], 200,
       "P10b hack 无卡对照顺子（200）")
    s = mk([C(7, 0), C(8, 1), C(9, 2), C(10, 3), C(11, 0)],
           jokers=["rg_hack"])
    eq(play(s, [0, 1, 2, 3, 4])["score"], 296,
       "P10b hack 7-J 顺子无 2-5 不重触发（296）")
    for r in (2, 3, 4, 5):
        s = mk([C(r, 0), C(r, 1), C(9, 2), C(10, 3), C(6, 0)],
               jokers=["rg_hack"])
        eq(play(s, [0, 1])["score"], 20 + 8 * r,
           "P10b hack 对子 %d 两张各重触发 1 次（%d）" % (r, 20 + 8 * r))
    s = mk([C(2, 0), C(2, 1), C(9, 2), C(10, 3), C(6, 0)])
    eq(play(s, [0, 1])["score"], 28,
       "P10b hack 对子 2 无卡对照（28）")
    s = mk([C(11, 0), C(11, 1), C(9, 2), C(10, 3), C(6, 0)],
           jokers=["rg_hack"])
    eq(play(s, [0, 1])["score"], 60,
       "P10b hack 人头牌 J 不重触发（60）")
    s = mk(hack_straight, jokers=["rg_hanging_chad", "rg_hack"])
    eq(play(s, [0, 1, 2, 3, 4])["score"], 272,
       "P10b hack 与 Chad 同序叠加（首张 2 复跑 4 次，272）")
    s = mk(hack_straight, jokers=["rg_hack", "rg_hanging_chad"])
    eq(play(s, [0, 1, 2, 3, 4])["score"], 272,
       "P10b hack 槽序互换结果一致（272）")

    # ================= Oops! All 6s：所有概率翻倍 =================
    # 1) chance denom：Business Card 1/2，原本 miss 的 seed 在 Oops 下必中
    bc_miss = _scan_seed(lambda sd: RC.rand(sd, "chance", 1, 0) % 2 != 0)
    s = mk([C(11, 0), C(3, 1)], jokers=["rg_business_card"], seed=bc_miss,
           money=10)
    play(s, [0])
    eq(s["money"], 10, "P10b oops chance 无卡 miss 不给钱（10）")
    s = mk([C(11, 0), C(3, 1)],
           jokers=["rg_business_card", "rg_oops_all_6s"], seed=bc_miss,
           money=10)
    play(s, [0])
    eq(s["money"], 12, "P10b oops chance 1/2→2/2 必中（+$2）")
    # 2) Lucky 1/5→2/5：余数 1 的 seed 原本 miss，Oops 下命中 +20 倍率
    lk = _scan_seed(lambda sd: RC.rand(sd, "lucky", 1, 1, 0, 0, 0) % 5 == 1)
    s = mk([EC(7, 0, enh="lucky"), C(3, 1)], seed=lk, ecfg=ECFG)
    eq(play(s, [0])["score"], 12, "P10b oops lucky 无卡 1/5 miss（12）")
    s = mk([EC(7, 0, enh="lucky"), C(3, 1)],
           jokers=["rg_oops_all_6s"], seed=lk, ecfg=ECFG)
    r = play(s, [0])
    eq(r["score"], 12 * 21, "P10b oops lucky 1/5→2/5 命中 +20 倍率（252）")
    # 3) 玻璃 1/4→1/2：余数 1 的 seed 原本不碎，Oops 下碎
    gl = _scan_seed(lambda sd: RC.rand(sd, "glass", 1, 1, 0) % 4 == 1)
    s = mk([EC(7, 0, enh="glass"), C(3, 1)], seed=gl, ecfg=ECFG)
    r = play(s, [0])
    eq((r["score"], RC.cards_removed(s)), (24, 0),
       "P10b oops 玻璃无卡 1/4 不碎（24/0）")
    s = mk([EC(7, 0, enh="glass"), C(3, 1)],
           jokers=["rg_oops_all_6s"], seed=gl, ecfg=ECFG)
    r = play(s, [0])
    eq((r["score"], RC.cards_removed(s)), (24, 1),
       "P10b oops 玻璃 1/4→1/2 碎（24/1）")
    # 4) 命运之轮 1/4→1/2
    wh = _scan_seed(lambda sd: RC.rand(sd, "wheel", 1, 0) % 4 == 1)
    s = mk_cons([C(7, 0)], ids=["wheel_of_fortune"], jokers=["rg_joker"], seed=wh)
    eq(RC.use_consumable(s, JCFG, 1)["detail"].get("success"), False,
       "P10b oops 轮盘无卡 1/4 失败")
    s = mk_cons([C(7, 0)], ids=["wheel_of_fortune"],
                jokers=["rg_joker", "rg_oops_all_6s"], seed=wh)
    eq(RC.use_consumable(s, JCFG, 1)["detail"].get("success"), True,
       "P10b oops 轮盘 1/4→1/2 成功")
    # 5) 自毁 1/6→2/6：余数 1 的 seed 原本不毁，Oops 下毁
    ds = _scan_seed(lambda sd: RC.rand(sd, "destroy", 1, 0) % 6 == 1)
    s = mk([C(7, 0)], jokers=["rg_gros_michel"], seed=ds)
    RC._round_end(s, JCFG)
    eq([j["id"] for j in s["jokers"]], ["rg_gros_michel"],
       "P10b oops 自毁无卡 1/6 不毁")
    s = mk([C(7, 0)], jokers=["rg_gros_michel", "rg_oops_all_6s"], seed=ds)
    RC._round_end(s, JCFG)
    eq([j["id"] for j in s["jokers"]], ["rg_oops_all_6s"],
       "P10b oops 自毁 1/6→2/6 毁（Gros Michel 消失）")

    # ================= Pareidolia：所有牌视为人头牌（全局开关） =================
    pair7 = [C(7, 0), C(7, 1), C(3, 2), C(5, 3), C(9, 0)]
    s = mk(pair7, jokers=["rg_pareidolia", "rg_scary_face"])
    eq(play(s, [0, 1])["score"], 168,
       "P10b pareidolia Scary Face 对所有人头（168）")
    s = mk(pair7, jokers=["rg_scary_face"])
    eq(play(s, [0, 1])["score"], 48,
       "P10b pareidolia 无卡 Scary Face 不触发（48）")
    s = mk(pair7, jokers=["rg_pareidolia", "rg_smiley_face"])
    eq(play(s, [0, 1])["score"], 288,
       "P10b pareidolia Smiley Face 每张 +5（288）")
    s = mk(pair7, jokers=["rg_pareidolia", "rg_photograph"])
    eq(play(s, [0, 1])["score"], 96,
       "P10b pareidolia Photograph 首张非人头也 ×2（96）")
    s = mk(pair7, jokers=["rg_ride_the_bus", "rg_pareidolia"])
    s["jokers"][0]["g"] = [3]
    eq(play(s, [0, 1])["score"], 48,
       "P10b pareidolia Ride the Bus 每手清零不贡献（48）")
    s = mk(pair7, jokers=["rg_ride_the_bus"])
    s["jokers"][0]["g"] = [3]
    eq(play(s, [0, 1])["score"], 120,
       "P10b pareidolia 无卡 Ride the Bus 保留 +3（120）")
    # The Plant：Pareidolia 下所有非石头牌被削（牌型基础仍计）
    def _plant(s):
        s["blindNo"] = 2
        s["boss"] = "the_plant"
        s["bossDefs"] = {"the_plant": {"name": "The Plant",
                                       "effect": "debuff_face",
                                       "param": {"min_ante": 4}}}
    s = mk(pair7, jokers=["rg_pareidolia"])
    _plant(s)
    eq(play(s, [0, 1])["score"], 20,
       "P10b pareidolia Plant 词条全削（只剩牌型基础 20）")
    s = mk(pair7)
    _plant(s)
    eq(play(s, [0, 1])["score"], 48,
       "P10b pareidolia Plant 无卡只削真·人头（对子7 48）")
    # held face：Reserved Parking 关底对「手中人头」掷骰（直接跑关底，避免补牌）
    hp = _scan_seed(lambda sd: RC.rand(sd, "heldchance", 1, 1, 0) % 2 == 0)
    s = mk([C(3, 1)], jokers=["rg_reserved_parking"], seed=hp, money=10)
    m0 = s["money"]
    RC._round_end(s, JCFG)
    eq(s["money"] - m0, 0, "P10b pareidolia 无卡手中 3 不算人头（$0）")
    s = mk([C(3, 1)], jokers=["rg_reserved_parking", "rg_pareidolia"],
           seed=hp, money=10)
    m0 = s["money"]
    RC._round_end(s, JCFG)
    eq(s["money"] - m0, 1, "P10b pareidolia 手中 3 也算人头（+$1）")
    # 弃牌人头计数：Faceless 一次弃 3 张「人头」
    dhand = [C(2, 0), C(3, 1), C(4, 2), C(9, 3), C(10, 0)]
    s = mk(dhand, jokers=["rg_faceless"])
    discard(s, [0, 1, 2])
    eq(s["maxDiscardFaces"], 0, "P10b pareidolia 无卡弃 3 张非人头（0）")
    m0 = s["money"]
    RC._round_end(s, JCFG)
    eq(s["money"] - m0, 0, "P10b pareidolia 无卡 Faceless 不给钱")
    s = mk(dhand, jokers=["rg_faceless", "rg_pareidolia"])
    discard(s, [0, 1, 2])
    eq(s["maxDiscardFaces"], 3, "P10b pareidolia 弃 3 张全算人头（3）")
    m0 = s["money"]
    RC._round_end(s, JCFG)
    eq(s["money"] - m0, 5, "P10b pareidolia Faceless 弃 3 人头 +$5")
    # card_match face 直接口径（stone 仍不匹配）
    eq(RC.card_match(C(7, 0), "face", True), True,
       "P10b pareidolia card_match face 全局 true")
    eq(RC.card_match(C(7, 0), "face"), False,
       "P10b pareidolia 无开关 card_match face false")
    eq(RC.card_match(EC(7, 0, enh="stone"), "face", True), False,
       "P10b pareidolia stone 仍不算人头")

    # ================= Space Joker：打出牌型 1/4 概率升 1 级 =================
    up_hit = _scan_seed(lambda sd: RC.rand(sd, "handup", 1, 1, 0) % 4 == 0)
    up_miss = _scan_seed(lambda sd: RC.rand(sd, "handup", 1, 1, 0) % 4 != 0)
    s = mk(pair7, jokers=["rg_space_joker"], seed=up_hit, ccfg=CCFG)
    r = play(s, [0, 1])
    eq((r["score"], s["handLevels"]["pair"], s["handLevelNums"]["pair"]),
       (48, {"chips": 25, "mult": 3}, 2),
       "P10b space_joker 命中升对子 L2（本手仍 48，25×3）")
    rehand(s, pair7)
    eq(play(s, [0, 1])["score"], 117,
       "P10b space_joker 升级后下一手对子 117")
    s = mk(pair7, jokers=["rg_space_joker"], seed=up_miss, ccfg=CCFG)
    eq((play(s, [0, 1])["score"], s["handLevels"]["pair"],
        s["handLevelNums"]["pair"]),
       (48, {"chips": 10, "mult": 2}, 1),
       "P10b space_joker 未命中不升级")
    a = mk(pair7, jokers=["rg_space_joker"], seed=up_hit, ccfg=CCFG)
    b = mk(pair7, jokers=["rg_space_joker"], seed=up_hit, ccfg=CCFG)
    play(a, [0, 1])
    play(b, [0, 1])
    eq(a["handLevels"], b["handLevels"],
       "P10b space_joker 同 seed 同升级结果（确定性）")
    # 命中发生在算分之后：本手 breakdown 的 hand 事件仍是升级前等级
    s = mk(pair7, jokers=["rg_space_joker"], seed=up_hit, ccfg=CCFG)
    br = play(s, [0, 1])["breakdown"]
    eq((br[0]["chips"], br[0]["mult"]), (10, 2),
       "P10b space_joker 本手 hand 事件仍 L1（10×2）")

    # ================= Troubadour：手牌 +2、出牌 -1 =================
    s = mk([C(7, 0)])
    eq((RC.effective_hand_size(s, JCFG), RC.effective_hands(s, JCFG)), (8, 4),
       "P10b troubadour 无卡基线 8 手牌 / 4 手")
    s = mk([C(7, 0)], jokers=["rg_troubadour"])
    eq((RC.effective_hand_size(s, JCFG), RC.effective_hands(s, JCFG)), (10, 3),
       "P10b troubadour 手牌 10 / 出牌 3")
    RC._advance_blind(s, JCFG)
    eq((len(s["hand"]), s["hands"], s["discards"]), (10, 3, 3),
       "P10b troubadour 新盲注实际发 10 张、3 手")
    s = mk([C(7, 0)], jokers=["rg_troubadour"])
    s["bossNo"] = 2
    s["blindNo"] = 2
    s["boss"] = "the_needle"
    s["bossDefs"] = {"the_needle": {"name": "The Needle", "effect": "hp",
                                    "param": {"hands": 1}}}
    eq(RC.effective_hands(s, JCFG), 1,
       "P10b troubadour 配 The Needle 夹到 1 手（不为 0）")
    s = mk([C(7, 0)])
    RC._advance_blind(s, JCFG)
    eq((len(s["hand"]), s["hands"]), (8, 4),
       "P10b troubadour 无卡新盲注仍 8 张 / 4 手")

    # ================= Seeing Double：打出含 ♣ ×2 =================
    s = mk([C(7, 2), C(7, 1), C(3, 0), C(5, 0), C(9, 0)],
           jokers=["rg_seeing_double"])
    eq(play(s, [0, 1])["score"], 96,
       "P10b seeing_double 含♣ ×2（对子 96）")
    s = mk([C(7, 0), C(7, 1), C(3, 2), C(5, 0), C(9, 0)],
           jokers=["rg_seeing_double"])
    eq(play(s, [0, 1])["score"], 48,
       "P10b seeing_double 无♣ 对照（48）")
    s = mk([EC(7, 0, enh="wild"), C(7, 1)], jokers=["rg_seeing_double"],
           ecfg=ECFG)
    eq(play(s, [0, 1])["score"], 96,
       "P10b seeing_double Wild 算♣（96）")
    eq(RC.contains([C(7, 1)], "suit:2", False, True, False), False,
       "P10b seeing_double Smeared 不把♥当♣（只合并同花）")
    eq(RC.contains([EC(3, 2, enh="stone")], "suit:2"), False,
       "P10b seeing_double Stone 无花色不算♣")

    # ================= Constellation：本局每用 1 张星球 ×0.1 =================
    s = mk(pair7, jokers=["rg_constellation"], planetsUsed=0)
    eq(play(s, [0, 1])["score"], 48,
       "P10b constellation 未用星球 ×1（48）")
    s = mk(pair7, jokers=["rg_constellation"], planetsUsed=1)
    eq(play(s, [0, 1])["score"], 52,
       "P10b constellation 用 1 张 ×1.1（52）")
    s = mk(pair7, jokers=["rg_constellation"], planetsUsed=3)
    eq(play(s, [0, 1])["score"], 62,
       "P10b constellation 用 3 张 ×1.3（62）")
    s = mk_cons([C(9, 0), C(3, 1)], ids=["mercury"],
                jokers=["rg_constellation"])
    RC.use_consumable(s, JCFG, 1)
    eq((s["planetsUsed"], s["tarotsUsed"]), (1, 0),
       "P10b constellation 用星球计数 +1（塔罗不串）")
    eq(play(s, [0])["score"], 15,
       "P10b constellation 用星球后高牌 9 ×1.1（15）")
    s = mk_cons([C(7, 0)], ids=["the_hermit"],
                jokers=["rg_constellation"], money=10)
    RC.use_consumable(s, JCFG, 1)
    eq(s["planetsUsed"], 0, "P10b constellation 用塔罗不计数")
    s = mk_cons([C(7, 0)], ids=["mercury", "mercury"],
                jokers=["rg_constellation"])
    RC.use_consumable(s, JCFG, 1)
    RC.use_consumable(s, JCFG, 2)
    eq(s["planetsUsed"], 2, "P10b constellation 两张星球累计 2")

    # ================= 全局开关隔离性：无该卡的局口径逐位不变 =================
    s = mk(pair7, jokers=["rg_joker"])
    eq((RC._pareidolia(s, JCFG), RC._double_odds(s, JCFG)), (False, False),
       "P10b 隔离：无卡时两个全局开关都是 False")
    eq(play(s, [0, 1])["score"], 144,
       "P10b 隔离：普通对子+rg_joker 仍 144")
    # Oops 只在卡在场时改变概率：同 seed 同局面，无卡走旧口径
    s = mk([C(11, 0), C(3, 1)], jokers=["rg_business_card"], seed=bc_miss,
           money=10)
    play(s, [0])
    eq(s["money"], 10, "P10b 隔离：Business Card 旧口径 miss 不变")
    # Pareidolia 不在场时 Ride the Bus 的 face 判定与旧版一致（前面已测 120）

    # ================= 贴纸映射与稀有度/价格 =================
    want = {"rg_blackboard": "69", "rg_hack": "94", "rg_oops_all_6s": "77",
            "rg_pareidolia": "93", "rg_space_joker": "101",
            "rg_troubadour": "80", "rg_seeing_double": "75",
            "rg_constellation": "71"}
    for jid, sid in sorted(want.items()):
        eq(JCFG.get(jid, {}).get("sticker"), sid,
           "P10b 贴纸映射 %s→%s" % (jid, sid))
        eq(JCFG.get(jid, {}).get("rarity"), "uncommon",
           "P10b %s 稀有度 uncommon" % jid)
    eq({jid: JCFG[jid]["cost"] for jid in want},
       {"rg_blackboard": 7, "rg_hack": 6, "rg_oops_all_6s": 5,
        "rg_pareidolia": 5, "rg_space_joker": 5, "rg_troubadour": 6,
        "rg_seeing_double": 6, "rg_constellation": 6},
       "P10b 8 张价格照 wiki 原值")
    got = set(RG._joker_pool_for(sorted(want.values())))
    rec("P10b 抽卡池映射：8 张新卡贴纸全部接上", set(want) <= got,
        "missing=%r" % sorted(set(want) - got))


def t_jokers_file():
    if FILE is None:
        skip("jokers.json 词表校验", "data/rogue_jokers.json 尚未产出")
        skip("jokers.json 逐张触发冒烟", "同上")
        return
    path = os.path.join(ROOT, "data", "rogue_jokers.json")
    with open(path, encoding="utf-8") as f:
        raw = json.load(f)
    rows = raw["jokers"] if isinstance(raw, dict) else raw
    rec("jokers.json 是 dict{jokers:[...]} 且含 meta", isinstance(raw, dict)
        and isinstance(rows, list) and isinstance(raw.get("meta"), dict),
        "n=%d" % len(rows))
    ids = [r.get("id") for r in rows if isinstance(r, dict)]
    rec("jokers.json id 无重复", len(ids) == len(set(ids)) and all(ids),
        "n=%d" % len(ids))
    # 贴图编号必须落在 data/stickers.json（75 张）
    sticker_ids = None
    sp = os.path.join(ROOT, "data", "stickers.json")
    if os.path.exists(sp):
        with open(sp, encoding="utf-8") as f:
            sticker_ids = {x["id"] for x in json.load(f)}
    bad = []
    for r in rows:
        jid = r.get("id", "?")
        if not (r.get("trigger") is None or r.get("trigger") in TRIGGERS):
            bad.append("%s trigger=%r" % (jid, r.get("trigger")))
        cost = r.get("cost")
        # §0 Common $2–6；P8 Uncommon/Rare 按 wiki 原价（最高 Campfire $9）；
        # J2：Credit Card $1、Blueprint/Brainstorm $10、Legendary $20
        if not isinstance(cost, int) or not (1 <= cost <= 20):
            bad.append("%s cost=%r" % (jid, cost))
        if sticker_ids is not None and r.get("sticker") not in sticker_ids:
            bad.append("%s sticker=%r 不在 stickers.json" % (jid, r.get("sticker")))
        for k in ("name", "desc", "note"):
            if not isinstance(r.get(k), str) or not r[k]:
                bad.append("%s %s 缺失" % (jid, k))
        if r.get("cond") is not None and not _cond_ok(r["cond"]):
            bad.append("%s cond=%r" % (jid, r["cond"]))
        ops = r.get("ops") or []
        if not isinstance(ops, list):
            bad.append("%s ops 非列表" % jid)
        for op in ops:
            ok_num = isinstance(op[1], (int, float)) and not isinstance(op[1], bool)
            if not (isinstance(op, list) and len(op) == 2 and op[0] in OP_KEYS
                    and ok_num and (op[0] == "xmult" or isinstance(op[1], int))):
                bad.append("%s op=%r" % (jid, op))
        if r.get("key") is not None and r["key"] not in SCALER_KEYS:
            bad.append("%s key=%r" % (jid, r["key"]))
        if r.get("div") is not None and (not isinstance(r["div"], int) or r["div"] < 1):
            bad.append("%s div=%r" % (jid, r["div"]))
        extra = set(r) - ({"id", "sticker", "cost", "name", "desc", "note",
                          "trigger", "cond", "ops", "key", "div", "per",
                          "growth", "mod", "chance", "target", "random",
                          "score_all", "free_rerolls", "destroy", "retrigger",
                          "held_lowest_mult", "xgrowth", "four_fingers",
                          "retrigger_held", "smeared", "shortcut",
                          "rarity", "held_cond", "make", "pack_chance",
                          "blind_start", "pareidolia", "double_odds",
                          "hand_upgrade_chance", "weight"} | J2_EXTRA_FIELDS)
        if extra:
            bad.append("%s 超纲字段 %r" % (jid, sorted(extra)))
        if r.get("per") is not None and r["per"] not in ("discards", "nines",
                                                         "planets_used"):
            bad.append("%s per=%r" % (jid, r["per"]))
        xg = r.get("xgrowth")
        if xg is not None and (not isinstance(xg, dict)
                               or set(xg) - {"on", "bp", "div"}
                               or xg.get("on") not in (
                                   "glass_broken", "joker_sold",
                                   "lucky_triggers", "planets_used",
                                   "enhanced_scored", "cards_added",
                                   "discarded_jacks", "destroyed_faces",
                                   "discards", "obelisk", "steel_cards",
                                   "stone_cards", "enhanced_cards",
                                   "blinds_skipped")
                               or not isinstance(xg.get("bp"), int)
                               or xg["bp"] < 1
                               or (xg.get("div") is not None
                                   and (not isinstance(xg["div"], int)
                                        or xg["div"] < 1))):
            bad.append("%s xgrowth=%r" % (jid, xg))
        ff = r.get("four_fingers")
        if ff is not None and not isinstance(ff, bool):
            bad.append("%s four_fingers=%r" % (jid, ff))
        sm = r.get("smeared")
        if sm is not None and not isinstance(sm, bool):
            bad.append("%s smeared=%r" % (jid, sm))
        sc = r.get("shortcut")
        if sc is not None and not isinstance(sc, bool):
            bad.append("%s shortcut=%r" % (jid, sc))
        pd = r.get("pareidolia")
        if pd is not None and not isinstance(pd, bool):
            bad.append("%s pareidolia=%r" % (jid, pd))
        do = r.get("double_odds")
        if do is not None and not isinstance(do, bool):
            bad.append("%s double_odds=%r" % (jid, do))
        hup = r.get("hand_upgrade_chance")
        if hup is not None and (not isinstance(hup, dict)
                                or set(hup) != {"denom"}
                                or not isinstance(hup.get("denom"), int)
                                or hup["denom"] < 1):
            bad.append("%s hand_upgrade_chance=%r" % (jid, hup))
        rh = r.get("retrigger_held")
        if rh is not None and (not isinstance(rh, int) or rh < 1):
            bad.append("%s retrigger_held=%r" % (jid, rh))
        gl = r.get("growth")
        if gl is not None:
            if not isinstance(gl, list) or not gl:
                bad.append("%s growth 应为非空数组" % jid)
                continue
            for it in gl:
                if not isinstance(it, dict) or set(it) - {"on", "cond", "op", "reset_on"}:
                    bad.append("%s growth item=%r" % (jid, it))
                    continue
                if it.get("on") not in ("hand_played", "hand_contains",
                                        "discard", "round_end",
                                        "neighbor_sell", "card_scored"):
                    bad.append("%s growth on=%r" % (jid, it.get("on")))
                op = it.get("op")
                if not (isinstance(op, list) and len(op) == 2
                        and op[0] in ("chips", "mult", "sell_value")
                        and isinstance(op[1], int)
                        and (op[0] != "sell_value"
                             or it.get("on") == "round_end")):
                    bad.append("%s growth op=%r" % (jid, op))
                if it.get("cond") is not None and not _cond_ok(it["cond"]):
                    bad.append("%s growth cond=%r" % (jid, it["cond"]))
                if it.get("reset_on") not in (None, "face_scored"):
                    bad.append("%s growth reset_on=%r" % (jid, it["reset_on"]))
        m = r.get("mod")
        if m is not None and (not isinstance(m, dict)
                              or set(m) - {"hand_size", "discards", "hands"}):
            bad.append("%s mod=%r" % (jid, m))
        ch = r.get("chance")
        if ch is not None and (not isinstance(ch, dict)
                               or set(ch) - {"denom", "money", "on", "cond",
                                             "make", "xmult"}
                               or ch.get("on") not in ("card_scored", "held")
                               or not isinstance(ch.get("denom"), int)
                               or ch["denom"] < 1
                               or ch.get("make") not in (None, "tarot")
                               or (ch.get("xmult") is not None
                                   and not isinstance(ch["xmult"], (int, float)))):
            bad.append("%s chance=%r" % (jid, ch))
        rar = r.get("rarity")
        if rar is not None and rar not in ("common", "uncommon", "rare",
                                           "legendary"):
            bad.append("%s rarity=%r" % (jid, rar))
        hc = r.get("held_cond")
        if hc is not None and not _cond_ok(hc):
            bad.append("%s held_cond=%r" % (jid, hc))
        mk = r.get("make")
        if mk is not None and mk not in ("tarot", "spectral"):
            bad.append("%s make=%r" % (jid, mk))
        pc = r.get("pack_chance")
        if pc is not None and (not isinstance(pc, dict)
                               or set(pc) - {"denom", "make"}
                               or not isinstance(pc.get("denom"), int)
                               or pc["denom"] < 1
                               or pc.get("make") not in (None, "tarot")):
            bad.append("%s pack_chance=%r" % (jid, pc))
        bs = r.get("blind_start")
        if bs is not None and (not isinstance(bs, dict)
                               or set(bs) - {"tarot", "jokers", "rarity",
                                             "mod", "discards_zero", "add_card",
                                             "destroy_right", "destroy_random"}
                               or (not any(bs.get(k) for k in (
                                   "tarot", "jokers", "mod", "discards_zero",
                                   "add_card", "destroy_right",
                                   "destroy_random")))
                               or bs.get("rarity") not in
                               (None, "common", "uncommon", "rare",
                                "legendary")
                               or any(not isinstance(bs.get(k), int) or bs[k] < 1
                                      for k in ("tarot", "jokers") if bs.get(k))
                               or (bs.get("mod") is not None
                                   and (not isinstance(bs["mod"], dict)
                                        or set(bs["mod"]) - {"hands", "discards"}
                                        or any(not isinstance(v, int)
                                               for v in bs["mod"].values())))
                               or (bs.get("add_card") is not None
                                   and (not isinstance(bs["add_card"], dict)
                                        or set(bs["add_card"]) -
                                        {"random", "r", "s", "enh", "seal",
                                         "count", "ed"}))):
            bad.append("%s blind_start=%r" % (jid, bs))
        tg = r.get("target")
        if tg is not None and (not isinstance(tg, dict)
                               or set(tg) - {"kind", "money", "per"}
                               or tg.get("kind") not in ("hand_type", "rank")
                               or tg.get("per") not in (None, "discarded")):
            bad.append("%s target=%r" % (jid, tg))
        rd = r.get("random")
        if rd is not None and (not isinstance(rd, dict)
                               or set(rd) - {"op", "lo", "hi"}
                               or rd.get("op") not in ("chips", "mult")
                               or not isinstance(rd.get("lo"), int)
                               or not isinstance(rd.get("hi"), int)):
            bad.append("%s random=%r" % (jid, rd))
        ds = r.get("destroy")
        if ds is not None and (not isinstance(ds, dict)
                               or set(ds) - {"denom", "when"}
                               or ds.get("when") != "round_end"
                               or not isinstance(ds.get("denom"), int)
                               or ds["denom"] < 1):
            bad.append("%s destroy=%r" % (jid, ds))
        rt = r.get("retrigger")
        if rt is not None and (not isinstance(rt, dict)
                               or set(rt) - {"on", "times", "cond",
                                             "expire_hands"}
                               or rt.get("on") not in ("first_scored", "face_scored",
                                                        "card_match",
                                                        "final_hand", "all_scored")
                               or not isinstance(rt.get("times"), int)
                               or rt["times"] < 1
                               or (rt.get("expire_hands") is not None
                                   and (not isinstance(rt["expire_hands"], int)
                                        or rt["expire_hands"] < 1))
                               or (rt.get("on") == "card_match"
                                   and not _cond_ok(rt.get("cond")))):
            bad.append("%s retrigger=%r" % (jid, rt))
        hlm = r.get("held_lowest_mult")
        if hlm is not None and (not isinstance(hlm, int) or hlm < 1):
            bad.append("%s held_lowest_mult=%r" % (jid, hlm))
        # ---- J2 新增字段的形状校验（拼错会被引擎静默跳过，必须挡在数据层）
        def num(v):
            return isinstance(v, (int, float)) and not isinstance(v, bool)
        xif = r.get("xmult_if")
        if xif is not None and (not isinstance(xif, str)
                               or not (xif in ("final_hand",
                                               "hand_type_repeated",
                                               "boss_blind")
                                       or xif.startswith("enhanced_deck_ge:"))
                               or not num(r.get("xmult"))
                               or r["xmult"] <= 1):
            bad.append("%s xmult_if/xmult=%r/%r" % (jid, xif, r.get("xmult")))
        xe = r.get("xmult_empty")
        if xe is not None and (not isinstance(xe, dict)
                               or set(xe) - {"base", "per"}
                               or not all(num(v) for v in xe.values())):
            bad.append("%s xmult_empty=%r" % (jid, xe))
        xpr = r.get("xmult_per_rarity")
        if xpr is not None and (not isinstance(xpr, dict)
                                or set(xpr) != {"rarity", "xmult"}
                                or xpr.get("rarity") not in
                                ("common", "uncommon", "rare", "legendary")
                                or not num(xpr.get("xmult"))):
            bad.append("%s xmult_per_rarity=%r" % (jid, xpr))
        xt = r.get("xmult_target")
        if xt is not None and (not isinstance(xt, dict)
                               or set(xt) != {"kind", "xmult"}
                               or xt.get("kind") not in ("suit", "card")
                               or not num(xt.get("xmult"))):
            bad.append("%s xmult_target=%r" % (jid, xt))
        xc = r.get("xmult_cycle")
        if xc is not None and (not isinstance(xc, dict)
                               or set(xc) != {"every", "xmult"}
                               or not isinstance(xc.get("every"), int)
                               or xc["every"] < 1 or not num(xc.get("xmult"))):
            bad.append("%s xmult_cycle=%r" % (jid, xc))
        xd = r.get("xmult_decay")
        if xd is not None and (not isinstance(xd, dict)
                               or set(xd) != {"base", "step"}
                               or not num(xd.get("base")) or not num(xd.get("step"))):
            bad.append("%s xmult_decay=%r" % (jid, xd))
        pb = r.get("per_blind_xmult")
        if pb is not None and (not num(pb) or pb <= 0):
            bad.append("%s per_blind_xmult=%r" % (jid, pb))
        for k in ("sell_sum_mult", "strip_enh", "allow_dupes", "free_planets",
                  "boss_mute", "shop_exit_negative", "jokers_sell_value",
                  "obelisk"):
            if r.get(k) is not None and not isinstance(r[k], bool):
                bad.append("%s %s=%r" % (jid, k, r[k]))
        cpv = r.get("convert_played")
        if cpv is not None and (not isinstance(cpv, dict)
                                or set(cpv) - {"cond", "enh"}
                                or not cpv.get("enh")
                                or (cpv.get("cond") is not None
                                    and not _cond_ok(cpv["cond"]))):
            bad.append("%s convert_played=%r" % (jid, cpv))
        cg = r.get("card_growth")
        if cg is not None and (not isinstance(cg, dict)
                               or set(cg) - {"chips", "mult", "cond"}
                               or not any(num(cg.get(k)) for k in ("chips", "mult"))
                               or (cg.get("cond") is not None
                                   and not _cond_ok(cg["cond"]))):
            bad.append("%s card_growth=%r" % (jid, cg))
        po = r.get("play_once")
        if po is not None and (not isinstance(po, dict)
                               or set(po) - {"once_per_blind", "single", "rank",
                                             "destroy", "copy_card", "make"}
                               or po.get("make") not in (None, "tarot", "spectral")):
            bad.append("%s play_once=%r" % (jid, po))
        dsav = r.get("death_save")
        if dsav is not None and (not isinstance(dsav, dict)
                                 or set(dsav) - {"pct"}
                                 or not isinstance(dsav.get("pct"), int)
                                 or not (0 < dsav["pct"] <= 100)):
            bad.append("%s death_save=%r" % (jid, dsav))
        dl = r.get("debt_limit")
        if dl is not None and (not isinstance(dl, int) or dl < 1):
            bad.append("%s debt_limit=%r" % (jid, dl))
        rm = r.get("round_end_make")
        if rm is not None and (not isinstance(rm, dict)
                               or set(rm) - {"cond", "kind"}
                               or rm.get("kind") not in (None, "tarot", "spectral")):
            bad.append("%s round_end_make=%r" % (jid, rm))
        for k in ("round_end_money", "boss_kill_money"):
            if r.get(k) is not None and (not isinstance(r[k], int) or r[k] < 0):
                bad.append("%s %s=%r" % (jid, k, r[k]))
        md = r.get("mod_decay")
        if md is not None and (not isinstance(md, dict)
                               or set(md) - {"hand_size", "start", "per_round"}
                               or not isinstance(md.get("start"), int)
                               or not isinstance(md.get("per_round"), int)):
            bad.append("%s mod_decay=%r" % (jid, md))
        dh = r.get("discard_hook")
        if dh is not None and (not isinstance(dh, dict)
                               or set(dh) - {"once_per_blind", "single",
                                             "destroy", "money",
                                             "upgrade_hand_type"}):
            bad.append("%s discard_hook=%r" % (jid, dh))
        osl = r.get("on_sell")
        if osl is not None and not (
                osl in ("boss_mute", "double_tag")
                or (isinstance(osl, dict)
                    and osl.get("kind") == "duplicate_joker"
                    and isinstance(osl.get("rounds"), int)
                    and osl["rounds"] >= 1)):
            bad.append("%s on_sell=%r" % (jid, osl))
        cp = r.get("copy")
        if cp is not None and cp not in (1, -1):
            bad.append("%s copy=%r" % (jid, cp))
        ei = r.get("extra_interest")
        if ei is not None and (not isinstance(ei, int) or ei < 1):
            bad.append("%s extra_interest=%r" % (jid, ei))
    rec("jokers.json 全部字段在定稿词表内（%d 张）" % len(rows), not bad,
        "; ".join(bad[:8]))
    # 逐张触发冒烟：给定手牌 + 该小丑，出牌 + 弃牌各一次不炸、分为整数
    smoke_hand = [C(7, 0), C(7, 1), C(11, 2), C(12, 3), C(14, 0), C(4, 1), C(9, 2), C(2, 3)]
    smoke_deck = [C(6, 0), C(8, 1), C(5, 2), C(10, 3), C(3, 0), C(13, 1)]
    errs = []
    for jid in sorted(FILE):
        try:
            s = RC.new_session(314159, "smoke", JCFG)
            s["hand"] = [dict(c) for c in smoke_hand]
            s["deck"] = [dict(c) for c in smoke_deck]
            s["jokers"] = [{"uid": 1, "id": jid,
                            "g": [0] * len(JCFG[jid].get("growth") or [])}]
            r = RC.play_hand(s, JCFG, [0, 1])
            if not isinstance(r["score"], int) or r["score"] < 0:
                errs.append("%s: score=%r" % (jid, r["score"]))
            if s["phase"] == "blind":      # 高分小丑直接击破进商店，属正常
                RC.discard_cards(s, JCFG, [0, 1])
        except Exception as e:  # noqa: BLE001 -- 冒烟收集一切异常
            errs.append("%s: %r" % (jid, e))
    rec("jokers.json 每张能被引擎触发一次不炸（%d 张）" % len(FILE), not errs,
        "; ".join(errs[:8]))


# ================================================================
# V1 Voucher 信物（2026-11-16：数据驱动，data/rogue_vouchers.json 32 张）
# ================================================================

def t_vouchers_file():
    """Voucher 表：32 张（16 对）、全 $10（Balatro 1.0.0h 口径）、up/req 成对
    互指、effect 全在引擎词表或已登记休眠表、休眠卡恰为 4 张。"""
    if not VCFG:
        rec("vouchers 配置可用", False, "data/rogue_vouchers.json 缺失/损坏")
        return
    eq(len(VCFG), 32, "vouchers 32 张（16 对）")
    bases = [v for v in VCFG.values() if int(v.get("tier") or 1) == 1]
    ups = [v for v in VCFG.values() if int(v.get("tier") or 1) == 2]
    eq((len(bases), len(ups)), (16, 16), "vouchers 基础 16 + 升级 16")
    rec("vouchers 全部 $10", all(v.get("cost") == 10 for v in VCFG.values()),
        str(sorted({v.get("cost") for v in VCFG.values()})))
    ok = True
    for v in VCFG.values():
        if int(v.get("tier") or 1) == 2:
            base = VCFG.get(str(v.get("req") or ""))
            if not base or base.get("up") != v["id"]:
                ok = False
        elif v.get("up") and not VCFG.get(v["up"]):
            ok = False
    rec("vouchers up/req 成对互指", ok)
    known = set(RC._VOUCH_EFFECTS) | {"magic_trick", "illusion", "ante_offset"}
    bad = [vid for vid, v in VCFG.items() if v.get("effect") not in known]
    rec("vouchers effect 全在词表/休眠表", not bad, repr(bad))
    dormant = sorted(vid for vid, v in VCFG.items()
                     if v.get("effect") not in RC._VOUCH_EFFECTS)
    eq(dormant, ["hieroglyph", "illusion", "magic_trick", "petroglyph"],
       "vouchers 休眠卡恰 4 张（引擎未实现不上架）")
    for vid, v in VCFG.items():
        rec("voucher/%s 有名称/说明" % vid,
            bool(v.get("name")) and bool(v.get("desc")))
    # 快照函数：坏行忽略 + 字段归一
    snap = RC.voucher_defs(VCFG)
    eq(sorted(snap), sorted(VCFG), "voucher_defs 快照保全体")
    eq(snap["overstock"]["cost"], 10, "voucher_defs cost 归一")
    eq(snap["antimatter"]["req"], "blank", "voucher_defs req 透传")
    eq(RC.voucher_defs({"bad": {"id": "x"}}), {}, "voucher_defs 坏行（无 effect）忽略")


def t_voucher_mod():
    """mod 家族：Grabber/Nacho Tong（手）、Wasteful/Recyclomancy（弃）、
    Paint Brush/Palette（手牌上限）、Antimatter（小丑槽）、Crystal Ball
    （消耗品槽）；与牌组修正同源叠加；容量修正走单一口径。"""
    if _need_vouchers():
        return
    s = mk_v(["grabber"])
    eq(RC.effective_hands(s, CFG), 5, "voucher/grabber 每关 +1 手")
    RC._advance_blind(s, CFG)
    eq(s["hands"], 5, "voucher/grabber 下一关仍 +1 手")
    s = mk_v(["grabber", "nacho_tong"])
    eq(RC.effective_hands(s, CFG), 6, "voucher/nacho_tong 与基础版加算 = +2 手")
    s = mk_v(["wasteful", "recyclomancy"])
    eq(RC.effective_discards(s, CFG), 5, "voucher/wasteful 家族 +2 弃牌")
    s = mk_v(["paint_brush", "palette"])
    eq(RC.effective_hand_size(s, CFG), 10, "voucher/paint_brush 家族手牌上限 10")
    RC._advance_blind(s, CFG)
    eq(len(s["hand"]), 10, "voucher/paint_brush 实际发 10 张")
    s = mk_v(["antimatter"])
    eq(RC.effective_joker_slots(s), 6, "voucher/antimatter 小丑槽 6")
    s["jokers"] = [{"uid": i + 1, "id": "x", "g": []} for i in range(5)]
    rec("voucher/antimatter 5 张时还能再收", RC._can_add_joker(s))
    s["jokers"].append({"uid": 6, "id": "x", "g": []})
    rec("voucher/antimatter 6 张时槽满", not RC._can_add_joker(s))
    # 与牌组同源叠加（D1 门票纪律：_can_add_joker 与 effective_joker_slots 同源）
    s = RC.new_session(12345, "t", CFG, dcfg=DCFG, deck="black", vcfg=VCFG)
    s["vouchers"] = ["grabber"]
    eq((RC.effective_hands(s, CFG), RC.effective_joker_slots(s)), (4, 6),
       "voucher/black 牌组与 Voucher 同源叠加（-1+1 手 / +1+1 槽）")
    s = RC.new_session(12345, "t", CFG, dcfg=DCFG, deck="painted", vcfg=VCFG)
    s["vouchers"] = ["antimatter"]
    eq(RC.effective_joker_slots(s), 5, "voucher/painted -1 槽 + 反物质 +1 = 5")
    # 水晶球：消耗品槽 3；容量走 effective_consumable_slots 单一口径
    s = mk_v(["crystal_ball"], ccfg=CCFG, money=100000)
    eq(RC.effective_consumable_slots(s), 3, "voucher/crystal_ball 消耗品槽 3")
    force_shop(s, JCFG)
    cid = s["shopConsumable"]
    rec("voucher/crystal_ball 商店有消耗品货架", bool(cid), repr(cid))
    if cid:
        RC.shop_action(s, JCFG, "buy", cid)
    rec("voucher/crystal_ball 第 2 张入槽", RC._give_random_tarot(s))
    rec("voucher/crystal_ball 第 3 张入槽", RC._give_random_tarot(s))
    rec("voucher/crystal_ball 第 4 张拒绝", not RC._give_random_tarot(s))
    s0 = mk([], ccfg=CCFG)
    rec("voucher/无卡基础槽 2：第 3 张拒绝",
        RC._give_random_tarot(s0) and RC._give_random_tarot(s0)
        and not RC._give_random_tarot(s0))
    # The Water 词条压制仍在（词条 > Voucher 的既有语义不变）
    s = mk_v(["wasteful"])
    s["boss"] = "the_water"
    s["bossDefs"] = {"the_water": {"name": "The Water", "effect": "water",
                                   "param": {}}}
    eq(RC.effective_discards(s, CFG), 0, "voucher/The Water 压制仍清零弃牌")


def t_voucher_economy():
    """经济家族：Seed Money/Money Tree 利息上限（取最大）、Reroll Surplus/
    Glut 重掷起价（加算）+ 每次付费重掷仍 +$1。"""
    if _need_vouchers():
        return
    s = mk_v(["seed_money"], money=100)
    eq(RC._payout(s)["interest"], 10, "voucher/seed_money 利息上限 $10")
    s = mk_v(["money_tree"], money=100)
    eq(RC._payout(s)["interest"], 20, "voucher/money_tree 利息上限 $20")
    s = mk_v(["seed_money", "money_tree"], money=100)
    eq(RC.voucher_best(s, "interest_cap", "cap", 0), 20,
       "voucher/利息上限取最大（升级覆盖基础）")
    s = mk([], money=100)
    eq(RC._payout(s)["interest"], 5, "voucher/无卡利息上限仍 $5")
    s = mk_v(["reroll_surplus"], money=100)
    force_shop(s, JCFG)
    eq(s["rerollCost"], 3, "voucher/reroll_surplus 重掷起价 $3")
    eq(RC.shop_view(s, JCFG)["rerollBase"], 3, "voucher/shop 下发 rerollBase")
    RC.shop_action(s, JCFG, "reroll")
    eq(s["rerollCost"], 4, "voucher/reroll_surplus 重掷后仍 +$1")
    s = mk_v(["reroll_surplus", "reroll_glut"], money=100)
    force_shop(s, JCFG)
    eq(s["rerollCost"], 1, "voucher/reroll_glut 与基础版加算起价 $1")


def t_voucher_shop():
    """商店家族：Overstock/Plus 货架扩容；Clearance Sale/Liquidation 全场
    折扣（小丑/消耗品/补充包/Voucher 自身）+ Liquidation 压低卖价。"""
    if _need_vouchers():
        return
    s = mk_v(["overstock"], money=100000)
    force_shop(s, JCFG)
    eq(len(s["shopJokers"]), 3, "voucher/overstock 货架 3 张小丑")
    s = mk_v(["overstock", "overstock_plus"], money=100000)
    force_shop(s, JCFG)
    eq(len(s["shopJokers"]), 4, "voucher/overstock_plus 货架 4 张（加算）")
    s = mk([], money=100000)
    force_shop(s, JCFG)
    eq(len(s["shopJokers"]), 2, "voucher/无卡货架仍 2 张")
    # 清仓甩卖 75 折
    s = mk_v(["clearance_sale"], ccfg=CCFG, money=100000)
    force_shop(s, JCFG)
    sv = RC.shop_view(s, JCFG)
    jid = s["shopJokers"][0]
    eq(sv["jokers"][0]["cost"], max(1, JCFG[jid]["cost"] * 75 // 100),
       "voucher/clearance_sale 小丑 75 折")
    rec("voucher/clearance_sale 消耗品 $2",
        bool(sv["consumables"]) and sv["consumables"][0]["cost"] == 2,
        repr([c.get("cost") for c in sv["consumables"]]))
    rec("voucher/clearance_sale 补充包 $3",
        bool(sv["pack"]) and sv["pack"]["cost"] == 3,
        repr((sv["pack"] or {}).get("cost")))
    rec("voucher/clearance_sale Voucher 自身 $7",
        bool(sv["voucher"]) and sv["voucher"]["cost"] == 7,
        repr((sv["voucher"] or {}).get("cost")))
    # 清算 5 折 + 卖价同步减半
    s = mk_v(["liquidation"], ccfg=CCFG, money=100000)
    force_shop(s, JCFG)
    sv = RC.shop_view(s, JCFG)
    jid = s["shopJokers"][0]
    eq(sv["jokers"][0]["cost"], max(1, JCFG[jid]["cost"] * 50 // 100),
       "voucher/liquidation 小丑 5 折")
    eq(RC.sell_value_for(s, JCFG[jid]),
       max(1, max(1, JCFG[jid]["cost"] * 50 // 100) // 2),
       "voucher/liquidation 卖价 = 折后价÷2")
    cost = sv["jokers"][0]["cost"]
    money0 = s["money"]
    RC.shop_action(s, JCFG, "buy", jid)
    eq(s["money"], money0 - cost, "voucher/liquidation 扣款按折后价")
    rec("voucher/无折扣卖价与旧口径一致",
        RC.sell_value_for(mk([]), JCFG[jid]) == RC.sell_value(JCFG[jid]))


def t_voucher_hone():
    """Hone/Glow Up：版本频率 ×2/×4（取最大不叠乘）——确定性黄金向量：
    找一个基线 roll ∈ [50,100) 的 seed，基线不出、×2 出。"""
    if _need_vouchers():
        return
    sd = _scan_seed(lambda v: 50 <= (RC.rand(v, "shoped", 0, 0) % 1000) < 100)
    s = mk([C(7, 0)], seed=sd)
    eq(RC._shop_ed(s, 0), "", "voucher/hone 基线不出版本")
    s = mk_v(["hone"], seed=sd)
    rec("voucher/hone ×2 后出版本", RC._shop_ed(s, 0) != "")
    s = mk_v(["hone", "glow_up"], seed=sd)
    rec("voucher/glow_up 同 seed 也出版本", RC._shop_ed(s, 0) != "")
    eq(RC.voucher_best(s, "edition_rate", "mult", 1), 4,
       "voucher/edition_rate 取最大（×4 覆盖 ×2 而非叠乘）")


def t_voucher_merchant():
    """Merchant/Tycoon：$3 货架与补充包类型的加权（升级版覆盖基础版）。
    迷你池 [m1, t1, t2]，塔罗 ×2 → 权重 [1,2,2]，黄金向量逐 seed 对拍。"""
    if _need_vouchers():
        return
    s = mk_v(["tarot_merchant", "tarot_tycoon"])
    eq(RC._kind_weight(s, "tarot"), 4, "voucher/kind_weight 取最大")
    eq(RC._kind_weight(s, "planet"), 1, "voucher/kind_weight 不串类")
    eq(RC._kind_weight(mk([]), "tarot"), 1, "voucher/无卡权重 1")
    bad = []
    for sd in range(60):
        # 无卡：均匀三分
        s0 = mk([C(7, 0)], seed=sd)
        s0["cdefs"] = RC.consumable_defs(CCFG_MINI)
        want0 = _weighted_expect(["m1", "t1", "t2"], [1, 1, 1],
                                 RC.rand(sd, "shopc", 0, 0) % 3)
        if RC._shop_consumable(s0) != want0:
            bad.append(("uniform", sd))
        # 塔罗 ×2：权重 [1,2,2]
        s1 = mk_v(["tarot_merchant"], seed=sd)
        s1["cdefs"] = RC.consumable_defs(CCFG_MINI)
        want1 = _weighted_expect(["m1", "t1", "t2"], [1, 2, 2],
                                 RC.rand(sd, "shopc", 0, 0) % 5)
        if RC._shop_consumable(s1) != want1:
            bad.append(("weighted", sd))
    rec("voucher/货架加权黄金向量 60 seed 全对", not bad, repr(bad[:4]))
    # 补充包加权（PC）：星球商人 → 天界族（3 个尺寸变体）权重 ×2。
    # 期望值按引擎同一条公式重走：weight × kind_weight 对全部可上架包。
    bad2 = []
    for sd in range(60):
        s2 = mk_v(["planet_merchant"], ccfg=CCFG, pcfg=PCFG, seed=sd)
        s2["seed"] = sd
        pairs = RC._eligible_packs(s2, JCFG)
        pids = [pid for pid, _ in pairs]
        weights = [max(1, int(d.get("weight") or 0))
                   * RC._kind_weight(s2, str(d.get("kind") or ""))
                   for _, d in pairs]
        want = _weighted_expect(pids, weights,
                                RC.rand(sd, "packkind", 0, 1) % sum(weights))
        if RC._pick_pack_id(s2, 1, JCFG) != want:
            bad2.append(sd)
    rec("voucher/补充包加权黄金向量 60 seed 全对（天界族 ×2）", not bad2, repr(bad2[:4]))
    rec("voucher/星球商人让天界族总权重翻倍",
        sum(int(d.get("weight") or 0) for pid, d in
            RC._eligible_packs(mk_v(["planet_merchant"], ccfg=CCFG, pcfg=PCFG), JCFG)
            if d.get("family") == "celestial") * 2
        == sum(max(1, int(d.get("weight") or 0)) * RC._kind_weight(
            mk_v(["planet_merchant"], ccfg=CCFG, pcfg=PCFG), str(d.get("kind") or ""))
            for pid, d in RC._eligible_packs(
                mk_v(["planet_merchant"], ccfg=CCFG, pcfg=PCFG), JCFG)
            if d.get("family") == "celestial"))


def t_voucher_pack():
    """补充包家族：Omen Globe（奥术族池并入幻灵，全系生效）、Telescope（天界族
    首张钉最常打牌型的星球，全系生效）、pack_size/pack_cost 引擎位（后续 JSON
    只改数据即可用）。"""
    if _need_vouchers():
        return
    s = mk_v(["omen_globe"], ccfg=CCFG, pcfg=PCFG)
    sp = {cid for cid, d in RC._cdefs(s).items()
          if d.get("kind") == "spectral" and RC._cons_available(s, cid)}
    for pid in ("arcane", "arcane_jumbo", "arcane_mega"):
        pool = {x["cid"] for x in RC._pack_pool_for(s, pid, JCFG)}
        rec("voucher/omen_globe %s 池并入幻灵" % pid, sp <= pool,
            "缺 %r" % sorted(sp - pool))
    found = []
    for sd in range(60):
        s2 = mk_v(["omen_globe"], ccfg=CCFG, pcfg=PCFG, seed=sd)
        s2["seed"] = sd
        if any((x.get("cid") or "") in sp for x in RC._pack_items(s2, "arcane", 1, JCFG)):
            found.append(sd)
    rec("voucher/omen_globe 奥术包开得出幻灵", bool(found),
        "60 seed 命中 %d 次" % len(found))
    # Telescope：天界包第一张 = 本局最常打牌型的星球（mercury = 对子）
    s = mk_v(["telescope"], ccfg=CCFG, pcfg=PCFG)
    s["handTypeCounts"] = {"pair": 2}
    items = RC._pack_items(s, "celestial", 1, JCFG)
    eq(items[0].get("cid"), "mercury", "voucher/telescope 天界包首张钉星球")
    eq(len(items), 3, "voucher/telescope 包仍 3 张")
    items_j = RC._pack_items(s, "celestial_mega", 1, JCFG)
    eq(items_j[0].get("cid"), "mercury", "voucher/telescope 超级天界包同族生效")
    eq(len(items_j), 5, "voucher/telescope 超级包 5 张")
    s = mk_v([], ccfg=CCFG, pcfg=PCFG)
    s["handTypeCounts"] = {"pair": 2}
    eq(len(RC._pack_items(s, "celestial", 1, JCFG)), 3,
       "voucher/无望远镜包结构不变（3 张）")
    # pack_size / pack_cost：合成引擎位（32 张正式表没有，验证「补 JSON 即生效」）
    SYN_V = {"big_pack": {"id": "big_pack", "name": "大包", "desc": "",
                          "cost": 10, "effect": "pack_size", "param": {"n": 1},
                          "tier": 1, "up": "", "req": ""},
             "cheap_pack": {"id": "cheap_pack", "name": "包便宜", "desc": "",
                            "cost": 10, "effect": "pack_cost", "param": {"n": -1},
                            "tier": 1, "up": "", "req": ""}}
    s = mk_v(["big_pack"], vcfg=SYN_V, ccfg=CCFG, pcfg=PCFG)
    d = RC._pack_def_of(s, "celestial")
    eq(len(RC._pack_items(s, "celestial", 1, JCFG)), 4,
       "voucher/pack_size 引擎位 +1 张")
    eq(RC.pack_size_of(s, d), 4, "voucher/pack_size_of")
    s = mk_v(["cheap_pack"], vcfg=SYN_V, ccfg=CCFG, pcfg=PCFG)
    eq(RC.pack_cost_of(s, RC._pack_def_of(s, "arcane")), 3,
       "voucher/pack_cost 引擎位 -1 价")
    eq(RC.pack_cost_of(mk_v([]), None), 4, "voucher/无 pack_cost 卡价格仍 $4")


def t_voucher_observatory():
    """Observatory：消耗品槽里的星球卡给对应牌型每手 ×1.5（分数级乘区）；
    不对应牌型的星球不触发。"""
    if _need_vouchers():
        return
    s = mk_cons(H_PAIR7, ids=("mercury",), jokers=())
    eq(play(s)["score"], (10 + 7 + 7) * 2, "voucher/obs 基线对子 48 分")
    s = mk_cons(H_PAIR7, ids=("mercury",), jokers=())
    s["vdefs"] = RC.voucher_defs(VCFG)
    s["vouchers"] = ["observatory"]
    res = play(s)
    eq(res["score"], (10 + 7 + 7) * 2 * 150 // 100,
       "voucher/obs 对子+持有对子星球 ×1.5 = 72 分")
    rec("voucher/obs breakdown 带 voucher 事件",
        any(e.get("kind") == "voucher" for e in res["breakdown"]),
        repr(kinds(res["breakdown"])[:6]))
    # 星球不对应牌型：不触发
    s = mk_cons(H_PAIR7, ids=("pluto",), jokers=())   # pluto = 高牌
    s["vdefs"] = RC.voucher_defs(VCFG)
    s["vouchers"] = ["observatory"]
    eq(play(s)["score"], (10 + 7 + 7) * 2, "voucher/obs 星球不对应则不触发")
    # 两张同牌型星球可叠（×1.5×1.5 = ×2.25；分数级乘区逐次累积）
    s = mk_cons(H_PAIR7, ids=("mercury",), jokers=())
    s["consumables"].append({"uid": 9, "id": "mercury"})
    s["vdefs"] = RC.voucher_defs(VCFG)
    s["vouchers"] = ["observatory"]
    bp = 10000 * 150 // 100        # _apply_xmult 基点累积：10000 → 15000
    bp = bp * 150 // 100           # → 22500
    eq(play(s)["score"], (10 + 7 + 7) * 2 * bp // 10000,
       "voucher/obs 两张星球叠 ×2.25 = 108 分")


def t_voucher_boss():
    """Director's Cut/Retcon：Boss 重骰价格钉 $10、次数上限 +99（实际无限）。
    本站自带每 Ante 2 次重骰为基线。"""
    if _need_vouchers():
        return
    s = mk_v(["directors_cut"], money=1000)
    s["blindNo"] = 1
    s["phase"] = "shop"            # 2026-11-17：只在进关前的商店换预告
    s["bossNext"] = "the_eye"
    s["bossDefs"] = {"the_eye": {"name": "The Eye", "effect": "eye", "param": {}},
                     "the_mouth": {"name": "The Mouth", "effect": "mouth", "param": {}}}
    eq(RC.boss_reroll_cost(s), 10, "voucher/directors_cut 重骰价 $10")
    rec("voucher/directors_cut 基线可重骰", RC.can_reroll_boss(s))
    r1 = RC.reroll_boss(s)
    eq(r1["cost"], 10, "voucher/directors_cut 第一次扣 $10")
    s["bossRerolls"] = 2
    rec("voucher/directors_cut 基线上限 2 次后不可", not RC.can_reroll_boss(s))
    s = mk_v(["retcon"], money=10000)
    s["blindNo"] = 1
    s["phase"] = "shop"
    s["bossNext"] = "the_eye"
    s["bossDefs"] = {"the_eye": {"name": "The Eye", "effect": "eye", "param": {}},
                     "the_mouth": {"name": "The Mouth", "effect": "mouth", "param": {}}}
    s["bossRerolls"] = 2
    rec("voucher/retcon 2 次后仍可重骰", RC.can_reroll_boss(s))
    eq(RC.boss_reroll_cost(s), 10, "voucher/retcon 重骰价 $10")
    for _ in range(5):
        RC.reroll_boss(s)
    rec("voucher/retcon 连骰 5 次不炸", RC.can_reroll_boss(s))
    # 非关 Boss 关价格不受影响
    s = mk_v(["directors_cut"], money=1000)
    s["blindNo"] = 0
    eq(RC.boss_reroll_cost(s), 10, "voucher/重骰价与小盲/大盲无关（基线就是钉价）")


def t_voucher_eligible_buy():
    """上架规则与购买流：未持有 + 基础版已持有 + effect 在词表；休眠卡不上架；
    买了即出池、效果立即生效；付费重掷不换 Voucher。"""
    if _need_vouchers():
        return
    s = mk_v([], ccfg=CCFG, money=100000)
    force_shop(s, JCFG)
    elig = RC._eligible_vouchers(s)
    rec("voucher/休眠卡不上架",
        "magic_trick" not in elig and "hieroglyph" not in elig
        and "illusion" not in elig and "petroglyph" not in elig, repr(elig[:6]))
    rec("voucher/升级版未解锁不上架",
        "antimatter" not in elig and "liquidation" not in elig)
    rec("voucher/基础版可上架",
        "blank" in elig and "crystal_ball" in elig and "overstock" in elig)
    rec("voucher/上架位来自 eligible 池",
        s["shopVoucher"] in elig, repr(s["shopVoucher"]))
    # 买下水晶球：出池 + 效果立即生效 + 商店位清空
    s["shopVoucher"] = "crystal_ball"
    money0 = s["money"]
    RC.shop_action(s, JCFG, "buy", "crystal_ball")
    eq(s["vouchers"], ["crystal_ball"], "voucher/买下进持有列表")
    eq(s["money"], money0 - 10, "voucher/扣 $10")
    eq(RC.effective_consumable_slots(s), 3, "voucher/买后效果立即生效")
    eq(RC.shop_view(s, JCFG)["voucher"], None, "voucher/买后商店位清空")
    rec("voucher/买过的不再上架", "crystal_ball" not in RC._eligible_vouchers(s))
    # 付费重掷不换 Voucher
    s2 = mk_v([], ccfg=CCFG, money=100000)
    force_shop(s2, JCFG)
    vid = s2["shopVoucher"]
    RC.shop_action(s2, JCFG, "reroll")
    eq(s2["shopVoucher"], vid, "voucher/付费重掷不换 Voucher")
    # 换店重新派生（vouchNo 只在开店时 +1）
    RC._open_shop(s2, JCFG)
    rec("voucher/下一家店重新上架",
        s2["shopVoucher"] in RC._eligible_vouchers(s2))
    # 升级版解锁：持有 blank 后 antimatter 进池
    s3 = mk_v(["blank"], ccfg=CCFG, money=100000)
    rec("voucher/持有基础版后升级版上架",
        "antimatter" in RC._eligible_vouchers(s3))
    # 钱不够拒绝（force_shop 会发过关奖励，扣款前先把钱包清零）
    s4 = mk_v([], money=0)
    force_shop(s4, JCFG)
    s4["money"] = 0
    s4["shopVoucher"] = "crystal_ball"
    try:
        RC.shop_action(s4, JCFG, "buy", "crystal_ball")
        rec("voucher/钱不够拒绝", False, "没有 raise")
    except ValueError:
        rec("voucher/钱不够拒绝", True)


def t_voucher_route_state():
    """服务端编排层：buy 走既有 /api/rogue/shop 路由（无新路由）；
    public_state 下发 vouchers/consCap；shop 对象带 voucher。"""
    if _need_vouchers():
        return
    s = mk([C(7, 0)], ccfg=CCFG, money=1000)
    s["vdefs"] = RC.voucher_defs(VCFG)
    s["vouchers"] = []
    force_shop(s, JCFG)
    s["shopVoucher"] = "crystal_ball"
    save_state({"rogue": {"sessions": {"vtok": s}}})
    h = _FakeHandler()
    RG.rogue_shop(h, {"token": "vtok", "action": "buy", "arg": "crystal_ball"})
    eq(h.code, 200, "voucher 路由 buy 200")
    st = (h.body or {}).get("state") or {}
    eq([v.get("id") for v in st.get("vouchers") or []], ["crystal_ball"],
       "voucher 路由 state.vouchers 下发")
    eq(st.get("consCap"), 3, "voucher 路由 state.consCap=3")
    eq((h.body.get("shop") or {}).get("voucher"), None, "voucher 路由买后位清空")
    rec("voucher 路由展开带机器读集",
        all(("effect" in v and "param" in v) for v in st.get("vouchers") or []))
    # 非法 arg：不在售 → 400
    h = _FakeHandler()
    RG.rogue_shop(h, {"token": "vtok", "action": "buy", "arg": "crystal_ball"})
    eq(h.code, 400, "voucher 重复购买拒绝 400")


def t_voucher_compat():
    """旧会话兼容（上线前开的局无 vdefs/vouchers/vouchNo/shopVoucher）：
    商店无 Voucher 位、有效值不变；载入层补快照后下次开店有位。"""
    s = RC.new_session(42, "t", JCFG, ccfg=CCFG)
    for k in ("vdefs", "vouchers", "vouchNo", "shopVoucher"):
        s.pop(k, None)
    force_shop(s, JCFG)
    eq(s["shopVoucher"], "", "compat 旧会话开店无 Voucher 位")
    eq(RC.shop_view(s, JCFG)["voucher"], None, "compat 旧会话 shop.voucher=None")
    eq((RC.effective_hands(s, JCFG), RC.effective_discards(s, JCFG),
        RC.effective_hand_size(s, JCFG), RC.effective_joker_slots(s)),
       (4, 3, 8, 5), "compat 旧会话有效值全部无漂移")
    eq(RC.effective_consumable_slots(s), 2, "compat 旧会话消耗品槽仍 2")
    eq(RC._payout(s)["interest"], min(s["money"] // 5, 5),
       "compat 旧会话利息口径不变")
    # 载入层补快照（同 tagDefs 兜底口径）→ 下次开店有 Voucher 位
    out = RG._sessions({"rogue": {"sessions": {"tok": s}}})["tok"]
    rec("compat 载入补 vdefs 快照", isinstance(out.get("vdefs"), dict)
        and len(out["vdefs"]) == len(VCFG))
    eq(out.get("vouchers"), [], "compat 载入补空持有列表")
    RC._open_shop(out, JCFG)
    rec("compat 补快照后开店有 Voucher 位",
        out["shopVoucher"] in RC._eligible_vouchers(out), repr(out["shopVoucher"]))
    # new_session 不传 vcfg = 无 Voucher 系统（引擎单测/模拟器零漂移）
    s2 = RC.new_session(42, "t", JCFG)
    eq(s2["vdefs"], {}, "compat 无 vcfg = 空池")
    eq(s2["shopVoucher"] if "shopVoucher" in s2 else "", "", "compat 会话字段齐")


def t_voucher_ui():
    """前端最小入口的静态检查（同 t_shop_chrome 纪律）：货架信物卡 / 持有
    面板 / 点按气泡 / 消耗品容量与重掷起价读服务端字段。"""
    if _need_vouchers():
        return
    src = open(os.path.join(ROOT, "js", "rogue.js"), encoding="utf-8").read()
    rec("ui 商店信物卡读 shop.voucher/voucher2 并走 buy 动作",
        "[sh.voucher, sh.voucher2]" in src and 'data-rgact="buy" data-rgarg' in src)
    rec("ui 已持有信物面板（盲注+商店两处）",
        src.count("rgVouchersPanelHtml(") >= 3)
    rec("ui 信物徽章悬浮/点按气泡",
        "data-rgvouch" in src and "rgVoucherTipHtml" in src)
    rec("ui 消耗品容量读服务端 consCap",
        "Number(st.consCap)||2" in src and "Number(RG.st.consCap)||2" in src)
    rec("ui 重掷起价读 shop.rerollBase", "sh.rerollBase" in src)
    html = open(os.path.join(ROOT, "index.html"), encoding="utf-8").read()
    rec("css 信物徽章/货架卡样式", ".rg2-vbadge" in html and ".rg2-vouch-shop" in html
        and ".rg2-vtier" in html)


# ==================== S1 Stake 赌注难度（2026-11-17） ====================

def t_stakes_file():
    """赌注表（data/rogue_stakes.json）：八档、num 0..7 顺序、effect=stake_mods、
    param 词表逐项锁死；快照函数坏行忽略 + 字段归一。"""
    if not FILE_S:
        rec("stakes 文件可读", False, "data/rogue_stakes.json 缺失/损坏")
        return
    rec("stakes 文件可读", True)
    eq([s.get("id") for s in FILE_S],
       ["white", "red", "green", "black", "blue", "purple", "orange", "gold"],
       "stakes 八档 ID 与顺序（Balatro 原表）")
    eq([int(s["num"]) if s.get("num") is not None else -1 for s in FILE_S],
       list(range(8)), "stakes num 0..7 连续")
    for s in FILE_S:
        sid = s.get("id")
        eq(s.get("effect"), "stake_mods", "stake/%s effect=stake_mods" % sid)
        rec("stake/%s 有名称/说明/颜色" % sid,
            bool(s.get("name")) and bool(s.get("desc"))
            and str(s.get("color", "")).startswith("#"))
    want = {
        "white": {},
        "red": {"blind_reward": {"small": 0}},
        "blue": {"discards": -1},
        "black": {"stickers": {"eternal": {"pct": 30}}},
        "orange": {"stickers": {"perishable": {"pct": 30, "rounds": 5}}},
        "gold": {"stickers": {"rental": {"pct": 30}}},
    }
    for sid, p in want.items():
        eq(SCFG[sid].get("param") or {}, p, "stake/%s param 原值" % sid)
    eq(sorted(SCFG["green"]["param"]["blind_scale"]),
       ["2", "3", "4", "5", "6", "7", "8"], "stake/green 加压键 = Ante2..8")
    eq(sorted(SCFG["purple"]["param"]["blind_scale"]),
       ["2", "3", "4", "5", "6", "7", "8"], "stake/purple 加压键 = Ante2..8")
    # 快照函数：坏行忽略（无 id / effect 不对）+ num 归一 + 字段齐全
    snap = RC.stake_defs(SCFG)
    eq(sorted(snap), sorted(SCFG), "stake_defs 快照保全体")
    eq(snap["blue"]["num"], 4, "stake_defs num 归一")
    eq(snap["gold"]["param"]["stickers"]["rental"]["pct"], 30, "stake_defs param 透传")
    eq(RC.stake_defs({"bad": {"id": "x"}, "bad2": {"id": "y", "effect": "other"}}),
       {}, "stake_defs 坏行（无 id / effect 词表外）忽略")


def t_stake_white():
    """白色档 = 零漂移基线：曲线/奖励/弃牌/起始金与无赌注逐位一致。"""
    if not FILE_S:
        rec("stakes 配置可用", False, "SCFG 为空")
        return
    s = mk_st("white")
    eq((s["stakeId"], RC.stake_num(s)), ("white", 0), "white/默认档与序号")
    eq(RC.stake_blind_req(s, 2, 0), 640, "white/ante2 目标分 640（无加压）")
    eq(RC._payout(mk_st("white", blindNo=0))["base"], 3, "white/小盲奖励 $3")
    eq(RC._payout(mk_st("white", blindNo=1))["base"], 4, "white/大盲奖励 $4")
    eq(RC._payout(mk_st("white", blindNo=2))["base"], 5, "white/Boss 奖励 $5")
    eq((s["discards"], s["money"], RC.effective_hand_size(s, CFG)), (3, 4, 8),
       "white/弃牌 3 / 起始 $4 / 手牌 8")
    eq(RC._shop_stickers(mk_st("white", seed=99)), {},
       "white/无贴纸（阶梯没有贴纸率）")


def t_stake_red():
    """红色档：小盲过关奖励清零（blind_reward 覆盖），大盲/Boss 不受影响。"""
    s = mk_st("red")
    eq(RC._payout(s)["base"], 0, "red/小盲奖励 0")
    eq(RC._payout(mk_st("red", blindNo=1))["base"], 4, "red/大盲奖励仍 $4")
    eq(RC._payout(mk_st("red", blindNo=2))["base"], 5, "red/Boss 奖励仍 $5")
    s2 = mk_st("red")
    RC._settle_blind(s2, CFG)                 # 真实过关路径（blindNo=0）
    eq((s2.get("lastGain") or {}).get("base"), 0, "red/关底结算 lastGain.base=0")
    # 覆盖语义：合成档把小盲奖励改回 3，后档覆盖前档
    cfg = dict(SCFG)
    cfg.update(mk_syn_stake({"blind_reward": {"small": 3}}, sid="synth", num=8))
    s3 = RC.new_session(5, "t", CFG, scfg=cfg, stake="synth")
    eq(RC._payout(s3)["base"], 3, "red/后档 blind_reward 覆盖前档")


def t_stake_green():
    """绿色档：目标分曲线加压——乘比分数逐档复现 Balatro 需求表（÷0.8 后）。
    注：本站 9 关三章 = Ante1-3 各三关，ante2 小盲 = blindIndex 4（推进 3 次）。"""
    s = RC.new_session(777, "t", CFG, scfg=SCFG, stake="green")
    eq(s["blindReq"], 240, "green/ante1 小盲无加压（240）")
    for _ in range(3):
        RC._advance_blind(s, CFG)              # → ante2 小盲（blindIndex 4）
    eq((s["ante"], s["blindNo"]), (2, 0), "green/推进到 ante2 小盲")
    eq(s["blindReq"], 720, "green/ante2 640×9/8=720（Balatro 800→900）")
    eq(RC.stake_blind_req(s, 3, 1), 3120, "green/ante3 大盲 2400×13/10=3120")
    eq(RC.stake_blind_req(s, 4, 0), 6400, "green/ante4 4000×8/5=6400")
    eq(RC.stake_blind_req(s, 5, 0), 16000, "green/ante5 8800×20/11=16000（Balatro 11000→20000）")
    eq(RC.stake_blind_req(s, 8, 0), 80000, "green/ante8 40000×2=80000（Balatro 50000→100000）")
    eq(RC.stake_blind_req(s, 9, 0), 176000,
       "green/ante9 无尽原版曲线 88000×2（乘比照乘，基数换 v4 原版公式）")
    eq(s["discards"], 3, "green/弃牌不受影响")


def t_stake_black():
    """黑色档：永恒贴纸——30% 上架（seed 派生可复现）、不能卖、自毁豁免。"""
    # 上架掷骰：扫描 seed 使槽 0 命中（锚点 rand('stk',shopNo,槽,贴纸序)）
    sd = _stk_seed("eternal")
    s = mk_st("black", seed=sd)
    s["shopNo"], s["shopJokers"] = 1, ["boom", "rentj"]
    eq(RC._shop_stickers(s), {"boom": ["eternal"]},
       "black/贴纸表按锚点定格（槽0 永恒）")
    s2 = mk_st("black", seed=sd, money=100000)
    force_shop(s2, CFG)                       # shopNo 0→1，同锚点可复现
    eq((s2.get("shopStickers") or {}).get(s2["shopJokers"][0]), ["eternal"],
       "black/真实开店贴纸上架")
    # 不能卖
    s3 = mk_st("white", jokers=[{"uid": 1, "id": "joker4", "g": [],
                                 "stk": ["eternal"]}])
    force_shop(s3, CFG)
    msg = raises_ve(RC.shop_action, s3, CFG, "sell", 1)
    rec("black/永恒小丑卖出被拒", msg is not None and "永恒" in msg, repr(msg))
    # 自毁豁免（boom 1/1 必毁；带永恒的活下来，不带的原地消失）
    s4 = mk_st("white", jokers=[{"uid": 1, "id": "boom", "g": [],
                                 "stk": ["eternal"]},
                                {"uid": 2, "id": "boom", "g": []}])
    RC._round_end(s4, CFG)
    eq(len(s4["jokers"]), 1, "black/永恒豁免自毁（无贴纸的自毁照常）")
    rec("black/幸存的就是永恒那张", (s4["jokers"] or [{}])[0].get("stk") == ["eternal"],
        repr(s4["jokers"]))
    # 白色档不掷贴纸（率 0 → 不消耗锚点 → 恒空表）
    eq(RC._shop_stickers(mk_st("white", seed=sd, shopNo=1,
                               shopJokers=["boom"])), {}, "black/白档无贴纸")


def t_stake_blue():
    """蓝色档：每关 -1 弃牌；与红牌组同源叠加互抵；The Water 压制仍在。"""
    s = mk_st("blue")
    eq(s["discards"], 2, "blue/首关弃牌 2")
    RC._advance_blind(s, CFG)
    eq(s["discards"], 2, "blue/下一关仍 2")
    s2 = RC.new_session(12345, "t", CFG, dcfg=DCFG, deck="red",
                         scfg=SCFG, stake="blue")
    eq(s2["discards"], 3, "blue/红牌组 +1 与蓝档 -1 同源互抵 = 3")
    s3 = mk_st("blue")
    s3["boss"] = "the_water"
    s3["bossDefs"] = {"the_water": {"name": "The Water", "effect": "water",
                                    "param": {}}}
    eq(RC.effective_discards(s3, CFG), 0, "blue/The Water 压制仍清零")


def t_stake_purple():
    """紫色档：绿色之上继续加压——累积相乘逐位复现 Purple+ 需求表，并继承
    前面全部档位（含蓝档 -1 弃牌）。"""
    s = RC.new_session(777, "t", CFG, scfg=SCFG, stake="purple")
    for _ in range(3):
        RC._advance_blind(s, CFG)              # → ante2 小盲
    eq(s["blindReq"], 800, "purple/ante2 640×9/8×10/9=800（Balatro Purple 1000/800）")
    eq(RC.stake_blind_req(s, 3, 0), 2560,
       "purple/ante3 小盲 1600×13/10×16/13=2560（Balatro 3200/2000）")
    eq(RC.stake_blind_req(s, 4, 0), 7200,
       "purple/ante4 4000×8/5×9/8=7200（Balatro 9000/5000）")
    eq(RC.stake_blind_req(s, 6, 0), 48000,
       "purple/ante6 16000×9/5×5/3=48000（Balatro 3 倍：20000→60000，B8 曲线）")
    eq(s["discards"], 2, "purple/继承蓝档 -1 弃牌")
    sd = _stk_seed("eternal")
    s2 = mk_st("purple", seed=sd, shopNo=1, shopJokers=["boom"])
    eq(RC._shop_stickers(s2), {"boom": ["eternal"]},
       "purple/继承黑档永恒贴纸")


def t_stake_orange():
    """橙色档：易逝贴纸——30% 上架、倒计时每关 -1、归零后全部效果停摆
    （仍占槽/可卖/可毁；负片扩容照旧），与永恒互斥。"""
    sd = _stk_seed("perishable")
    s = mk_st("orange", seed=sd, shopNo=1, shopJokers=["boom"])
    eq(RC._shop_stickers(s), {"boom": ["perishable"]}, "orange/易逝 30% 上架")
    # 互斥：给永恆率 + 易逝率，命中永恒的槽不再掷易逝
    cfg = dict(SCFG)
    cfg.update(mk_syn_stake({"stickers": {"eternal": {"pct": 100},
                                          "perishable": {"pct": 100, "rounds": 5}}},
                            sid="synth", num=8))
    s2 = RC.new_session(9, "t", CFG, scfg=cfg, stake="synth")
    s2["shopNo"], s2["shopJokers"] = 1, ["boom", "rentj"]
    st2 = RC._shop_stickers(s2)
    rec("orange/永恒与易逝互斥",
        all(not ("eternal" in v and "perishable" in v) for v in st2.values()),
        repr(st2))
    # 倒计时与效果停摆：joker4（+4 倍率）带易逝，5 关后 pair7 从 144 分跌回 48
    s3 = mk_st("orange", hand=H_PAIR7,
               jokers=[{"uid": 1, "id": "joker4", "g": [],
                        "stk": ["perishable"], "pr": 5}])
    res = play(s3)
    eq(res["score"], 144, "orange/倒计时内 joker4 生效（pair 144）")
    eq(s3["jokers"][0]["pr"], 5, "orange/当手不倒扣（关底才 -1）")
    for want in (4, 3, 2, 1, 0):
        RC._round_end(s3, CFG)
        eq(s3["jokers"][0]["pr"], want, "orange/关底倒计时 -1 → %d" % want)
    rehand(s3, H_PAIR7)
    res = play(s3)
    eq(res["score"], 48, "orange/归零后效果停摆（pair 48）")
    # mod 家族一并停摆：modj（+2 弃牌）pr=0 → 橙档阶梯含蓝档 -1 → 回 2
    s4 = mk_st("orange", jokers=[{"uid": 1, "id": "modj", "g": [],
                                  "stk": ["perishable"], "pr": 0}])
    eq(RC.effective_discards(s4, CFG), 2,
       "orange/失效后 mod 停摆（基础 3 + 蓝档 -1 = 2）")
    s4b = mk_st("orange", jokers=[{"uid": 1, "id": "modj", "g": [],
                                   "stk": ["perishable"], "pr": 2}])
    eq(RC.effective_discards(s4b, CFG), 4,
       "orange/倒计时内 mod 生效（3+2-1=4）")
    # 仍占槽、仍算持有、可卖
    s5 = mk_st("orange", jokers=[{"uid": i + 1, "id": "joker4", "g": [],
                                  "stk": ["perishable"], "pr": 0}
                                 for i in range(5)])
    rec("orange/失效小丑仍占槽", not RC._can_add_joker(s5))
    s5.pop("jokers")
    s5["jokers"] = [{"uid": 1, "id": "joker4", "g": [],
                     "stk": ["perishable"], "pr": 0}]
    force_shop(s5, CFG)
    before = s5["money"]
    RC.shop_action(s5, CFG, "sell", 1)
    rec("orange/失效小丑仍可卖", s5["money"] > before,
        "%d→%d" % (before, s5["money"]))
    # rounds 参数走数据：合成档 rounds=2 → 倒计时起值 2
    cfg2 = dict(SCFG)
    cfg2.update(mk_syn_stake({"stickers": {"perishable": {"pct": 100,
                                                          "rounds": 2}}},
                             sid="synth", num=8))
    s6 = RC.new_session(9, "t", CFG, scfg=cfg2, stake="synth")
    s6["shopNo"], s6["shopJokers"] = 1, ["boom"]
    eq(RC._sticker_rounds(s6, "perishable"), 2, "orange/rounds 参数可调（缺省 5）")


def t_stake_gold():
    """金色档：租借贴纸——30% 上架、买入价钉 $1、每关结束 -$3（先扣租费再算
    利息），并继承红色档（小盲 0 奖励）。"""
    sd = _stk_seed("rental")
    s = mk_st("gold", seed=sd, shopNo=1, shopJokers=["boom"])
    eq(RC._shop_stickers(s), {"boom": ["rental"]}, "gold/租借 30% 上架")
    # 买入价钉 $1（合成 joker4 无 cost——没有贴纸时免费，带租借反而要 $1）
    s2 = mk_st("gold", money=10)
    s2["phase"] = "shop"                      # 商店阶段才读 shop_view/shop_action
    s2["shopJokers"] = ["joker4"]
    s2["shopStickers"] = {"joker4": ["rental"]}
    sv = RC.shop_view(s2, CFG)
    eq(sv["jokers"][0]["cost"], 1, "gold/租借买入价 $1（服务端算好下发）")
    RC.shop_action(s2, CFG, "buy", "joker4")
    eq(s2["money"], 9, "gold/买入扣 $1")
    eq(s2["jokers"][0].get("stk"), ["rental"], "gold/贴纸随卡进槽")
    # 每关结束 -$3，钱夹 ≥0；两租并存逐张扣
    s3 = mk_st("gold", money=10, jokers=[{"uid": 1, "id": "rentj", "g": [],
                                          "stk": ["rental"]}])
    RC._round_end(s3, CFG)
    eq(s3["money"], 7, "gold/一张租借 -$3")
    s3["jokers"].append({"uid": 2, "id": "rentj", "g": [], "stk": ["rental"]})
    RC._round_end(s3, CFG)
    eq(s3["money"], 1, "gold/两张租借逐张 -$3")
    s3["jokers"].append({"uid": 3, "id": "rentj", "g": [], "stk": ["rental"]})
    RC._round_end(s3, CFG)
    eq(s3["money"], 0, "gold/扣到 0 为止（不可为负）")
    # 关底账序：先扣租费再算利息（$12 → 扣 3 → $9 → 利息 $1）；小盲奖励 0（继承红档）
    s4 = mk_st("gold", money=12, jokers=[{"uid": 1, "id": "rentj", "g": [],
                                          "stk": ["rental"]}])
    force_shop(s4, CFG)
    eq((s4.get("lastGain") or {}).get("base"), 0, "gold/继承红档小盲 0 奖励")
    eq((s4.get("lastGain") or {}).get("interest"), 1,
       "gold/租费先扣、利息按扣后余额算（$9 → $1）")


def t_stake_flow():
    """开局选择流程（服务端编排层）：/api/rogue/new 带 stake、未知 id 400、
    缺省白色；/api/rogue/stakes 列表；state 下发当前档；引擎无 scfg 兜底。"""
    _write_gate_state("stk1", _sticker_ids()[:40])
    h = _FakeHandler()
    RG.rogue_new(h, {"pass": "stk1", "sig": sign("stk1"), "stake": "gold"})
    eq(h.code, 200, "stake/开局 gold 200")
    st = (h.body or {}).get("state") or {}
    eq((st.get("stake") or {}).get("id"), "gold", "stake/state.stake 下发 gold")
    eq((st.get("stake") or {}).get("name"), "金色赌注", "stake/state 下发档名")
    eq((st.get("stake") or {}).get("num"), 7, "stake/state 下发 num")
    rec("stake/state 下发带机器读集",
        "effect" in (st.get("stake") or {}) and "param" in (st.get("stake") or {}))
    h2 = _FakeHandler()
    RG.rogue_new(h2, {"pass": "stk1", "sig": sign("stk1"), "stake": "bogus"})
    eq(h2.code, 400, "stake/未知难度 400")
    rec("stake/未知难度文案", "未知赌注难度" in str((h2.body or {}).get("error")),
        repr(h2.body))
    h3 = _FakeHandler()
    RG.rogue_new(h3, {"pass": "stk1", "sig": sign("stk1")})
    eq(((h3.body or {}).get("state") or {}).get("stake", {}).get("id"), "white",
       "stake/缺省白色档")
    hd = _FakeHandler()
    RG.rogue_stakes(hd, {})
    eq(hd.code, 200, "stake/列表接口 200")
    rows = (hd.body or {}).get("stakes") or []
    eq([r.get("id") for r in rows],
       ["white", "red", "green", "black", "blue", "purple", "orange", "gold"],
       "stake/列表八档按 num 升序")
    rec("stake/列表行带展示字段",
        all(r.get("name") and r.get("desc") and str(r.get("color", "")).startswith("#")
            for r in rows))
    # 引擎兜底：无 scfg = 无难度系统（引擎单测/模拟器零漂移）
    s = RC.new_session(42, "t", CFG)
    eq((s["stakeDefs"], s["stakeId"]), ({}, "white"), "stake/无 scfg 空池白色")
    eq(RC.stake_info(s)["id"], "white", "stake/stake_info 兜底白档")
    eq(RC.stake_blind_req(s, 2, 0), 640, "stake/无 scfg 曲线零漂移")


def t_stake_no_conflict():
    """与牌组/Voucher 同源叠加不冲突 + 合成赌注证明「新增只改数据文件」。"""
    # 牌组 × 赌注（同一条加算链）
    s = RC.new_session(12345, "t", CFG, dcfg=DCFG, deck="black",
                       scfg=SCFG, stake="blue")
    eq((s["hands"], s["discards"]), (3, 2),
       "conflict/黑牌组 -1 手 + 蓝档 -1 弃牌 各自生效")
    cfg = dict(SCFG)
    cfg.update(mk_syn_stake({"money_start": 5, "hands": -1, "hand_size": 1,
                             "joker_slots": 1, "reroll_base": 2,
                             "shop_price_pct": 25, "interest_cap": 0},
                            sid="synth", num=8))
    s2 = RC.new_session(12345, "t", CFG, dcfg=DCFG, deck="yellow",
                         scfg=cfg, stake="synth")
    eq(s2["money"], 19, "conflict/黄牌组 +$10 与合成档 +$5 同源叠加")
    eq((RC.effective_hand_size(s2, CFG), RC.effective_joker_slots(s2)), (9, 6),
       "conflict/合成档 hand_size+joker_slots 加算生效")
    # Voucher × 赌注：grabber +1 手 vs 合成档 -1 手；种子基金 vs 利息上限 0
    s3 = RC.new_session(12345, "t", CFG, scfg=cfg, stake="synth", vcfg=VCFG)
    s3["vouchers"] = ["grabber"]
    eq(RC.effective_hands(s3, CFG), 4, "conflict/Voucher +1 手与赌注 -1 手互抵")
    s3["vouchers"] = ["seed_money"]
    eq(RC._payout(mk_st("synth", scfg=cfg, money=100,
                        vouchers=["seed_money"]))["interest"], 0,
       "conflict/赌注 interest_cap=0 压过 Voucher（min 语义）")
    # 商店价格加价：先加价后折扣；卖价不吃加价
    s4 = mk_st("synth", scfg=cfg)
    eq(RC.discounted_cost(s4, 10), 12, "conflict/购入价 10×(100+25)%=12")
    eq(RC.sell_value_for(s4, {"cost": 10}), 5, "conflict/卖价不吃加价（10÷2）")
    s4["vdefs"] = RC.voucher_defs(VCFG)       # mk_st 不带 Voucher 池，补快照
    s4["vouchers"] = ["clearance_sale"]
    eq(RC.discounted_cost(s4, 10), 9, "conflict/加价后再吃清仓 75 折（12→9）")
    # 重掷起价加算
    s5 = mk_st("synth", scfg=cfg, money=100)
    force_shop(s5, CFG)
    eq(s5["rerollCost"], 7, "conflict/重掷起价 5+2=7")
    # 彩绘牌组 -1 槽 + 合成档 +1 槽 = 5；_can_add_joker 同源（D1 门票纪律）
    s6 = RC.new_session(12345, "t", CFG, dcfg=DCFG, deck="painted",
                        scfg=cfg, stake="synth")
    eq(RC.effective_joker_slots(s6), 5, "conflict/彩绘 -1 与合成 +1 同源互抵")


def t_stake_compat():
    """旧会话兼容（上线前开的局无 stakeDefs/stakeId/shopStickers）：全部挂点
    原样、state.stake 兜底白档、开店无贴纸。"""
    s = RC.new_session(42, "t", JCFG, ccfg=CCFG)
    for k in ("stakeDefs", "stakeId", "shopStickers"):
        s.pop(k, None)
    force_shop(s, JCFG)
    eq(s.get("shopStickers") or {}, {}, "compat/旧会话开店无贴纸")
    rec("compat/货架无 stk 字段",
        all("stk" not in j for j in RC.shop_view(s, JCFG)["jokers"]))
    eq((RC.effective_hands(s, JCFG), RC.effective_discards(s, JCFG),
        RC.effective_hand_size(s, JCFG), RC.effective_joker_slots(s)),
       (4, 3, 8, 5), "compat/旧会话有效值全部无漂移")
    eq(RC._payout(s)["base"], 3, "compat/小盲奖励口径不变")
    eq(RC._payout(s)["interest"], min(s["money"] // 5, 5),
       "compat/利息口径不变")
    st = RG.public_state(s)
    eq((st.get("stake") or {}).get("id"), "white", "compat/state.stake 兜底白档")
    rec("compat/jokers 展开无 stk/pr",
        all("stk" not in j and "pr" not in j for j in st.get("jokers") or []))
    eq(RC.stake_blind_req(s, 2, 0), 640, "compat/曲线零漂移")


def t_stake_ui():
    """前端最小入口的静态检查（同 t_voucher_ui 纪律）：开局页难度入口/弹层/
    局内徽章/终局行/new 提交带 stake/贴纸角标与 CSS。"""
    if not FILE_S:
        rec("ui stakes 配置可用", False, "SCFG 为空")
        return
    src = open(os.path.join(ROOT, "js", "rogue.js"), encoding="utf-8").read()
    rec("ui 开局页难度入口（pick + 弹层）",
        "act:'stakepick'" in src and "data-rgstake=" in src
        and "rgPaintStakes(" in src)
    rec("ui 局内当前难度徽章（盲注面板 + 终局行）",
        "rgStakeBadge(" in src and src.count("rgStakeBadge(") >= 2)
    rec("ui new 提交带 stake",
        "stake:RG.stakeSel||'white'" in src)
    rec("ui 难度列表缓存加载", "rgLoadStakes(" in src and "gq-rogue-stake" in src)
    rec("ui 贴纸角标与提示", "rg2-jstk" in src and "rgStkTipHtml" in src
        and "rg2-shopstk" in src)
    html = open(os.path.join(ROOT, "index.html"), encoding="utf-8").read()
    rec("css 贴纸标识/失效态样式", ".rg2-jstk" in html and ".rg2-jdead" in html
        and ".rg2-shopstk" in html and ".rg2-tipstk" in html)


# ==================== PC 补充包完整化（2026-11-17） ====================

def t_packs_file():
    """包表（data/rogue_packs.json）：15 包 = 5 类 × 3 尺寸、wiki 原值
    （cost $4/$6/$8、内容张数、选 1/2、权重 ×100）、快照函数坏行忽略 +
    字段归一；词表外 kind 不上架（数据先行）。"""
    if not FILE_P:
        rec("packs 文件可读", False, "data/rogue_packs.json 缺失/损坏")
        return
    rec("packs 文件可读", True)
    eq(sorted(FILE_P), sorted(PACK_IDS), "packs 15 包 id 齐全（5 类 × 3 尺寸）")
    for pid in PACK_IDS:
        d = FILE_P[pid]
        rec("pack/%s 有名称/说明/图标/family" % pid,
            bool(d.get("name")) and bool(d.get("desc"))
            and bool(d.get("icon")) and bool(d.get("family")))
    # wiki 原值抽查（balatrowiki.org Booster_Packs 表，2026-11-17）
    want = {
        "arcane": (4, 3, 1, "tarot", 400), "arcane_jumbo": (6, 5, 1, "tarot", 200),
        "arcane_mega": (8, 5, 2, "tarot", 50),
        "celestial": (4, 3, 1, "planet", 400), "celestial_jumbo": (6, 5, 1, "planet", 200),
        "celestial_mega": (8, 5, 2, "planet", 50),
        "standard": (4, 3, 1, "card", 400), "standard_jumbo": (6, 5, 1, "card", 200),
        "standard_mega": (8, 5, 2, "card", 50),
        "buffoon": (4, 2, 1, "joker", 120), "buffoon_jumbo": (6, 4, 1, "joker", 60),
        "buffoon_mega": (8, 4, 2, "joker", 15),
        "spectral": (4, 2, 1, "spectral", 60), "spectral_jumbo": (6, 4, 1, "spectral", 30),
        "spectral_mega": (8, 4, 2, "spectral", 7),
    }
    for pid, (cost, size, choose, kind, weight) in want.items():
        d = FILE_P[pid]
        eq((d.get("cost"), d.get("size"), d.get("choose"), d.get("kind"),
            d.get("weight")), (cost, size, choose, kind, weight),
           "pack/%s wiki 原值" % pid)
    eq(FILE_P["buffoon"].get("first_run"), True, "pack/buffoon first_run（wiki 首包规则）")
    rec("pack/其他包不带 first_run",
        not any(FILE_P[pid].get("first_run") for pid in PACK_IDS if pid != "buffoon"))
    # 快照函数：字段归一 + 坏行忽略 + 空表回落内建三包
    snap = RC.pack_defs(FILE_P)
    eq(sorted(snap), sorted(PACK_IDS), "pack_defs 快照保全体")
    eq((snap["arcane_mega"]["cost"], snap["arcane_mega"]["choose"]), (8, 2),
       "pack_defs 数值透传")
    eq(snap["arcane_mega"]["family"], "arcane", "pack_defs family 缺省=包 id 兜底")
    eq(sorted(RC.pack_defs({"bad": {"id": "x"}, "good": {"id": "y", "kind": "tarot"}})),
       ["y"], "pack_defs 坏行（无 kind）忽略、好行保留")
    eq(RC.pack_defs({"bad": {"id": "x"}, "bad2": {}}),
       {k: dict(v) for k, v in RC.PACK_DEF_FALLBACK.items()},
       "pack_defs 全坏行 → 内建三包兜底")
    eq(sorted(RC.pack_defs(None)), ["arcane", "celestial", "spectral"],
       "pack_defs(None) = 内建三包（旧会话/单测零漂移）")
    eq(RC.pack_defs(None)["arcane"]["weight"], 400,
       "pack_defs(None) 三包等权重（旧均匀口径）")
    # 词表外 kind 不上架（数据先行）
    s = mk([C(7, 0)], pcfg={"weird": {"id": "weird", "name": "?", "cost": 4,
                                      "size": 2, "choose": 1, "kind": "alien",
                                      "weight": 900, "family": "weird"}})
    rec("pack/词表外 kind 不上架",
        all(pid != "weird" for pid, _ in RC._eligible_packs(s, JCFG)))
    rec("pack/weight 0 不上架",
        all(pid != "zero" for pid, _ in RC._eligible_packs(
            mk([C(7, 0)], pcfg={"zero": {"id": "zero", "kind": "tarot",
                                         "weight": 0, "size": 2}}), JCFG)))


def t_pack_slots():
    """多包位：基础 2 位、各位独立抽包/独立买入（arg=包位下标）、买走即空、
    同一时刻至多一个待选包、重掷不刷新、待选拦截离店、pack_slots 引擎位。"""
    if _need_cons("多包位") or _need_packs():
        return
    s = mk([C(7, 0)], ccfg=CCFG, pcfg=PCFG, money=1000)
    force_shop(s, JCFG)
    eq(len(s["shopPacks"]), 2, "pack 基础 2 包位")
    rec("pack 两位各自有包与内容",
        all(p.get("key") and len(p.get("items") or []) >= 2 for p in s["shopPacks"]),
        repr([(p.get("key"), len(p.get("items") or [])) for p in s["shopPacks"]]))
    sv = RC.shop_view(s, JCFG)
    eq(len(sv["packs"]), 2, "pack 商店下发 2 包位")
    eq([p["slot"] for p in sv["packs"]], [0, 1], "pack 包位带 slot 下标")
    # 定格两位成不同包，分别买入
    a = _force_slot(s, "arcane", 0, JCFG)
    b = _force_slot(s, "celestial_mega", 1, JCFG)
    sv = RC.shop_view(s, JCFG)
    eq([(p["key"], p["choose"]) for p in sv["packs"]],
       [("arcane", 1), ("celestial_mega", 2)], "pack 两位类型/选数独立下发")
    eq((sv["packs"][0]["cost"], sv["packs"][1]["cost"]), (4, 8), "pack 两位价格独立")
    RC.shop_action(s, JCFG, "buy_pack", 0)
    eq(s["pendingPackKind"], "arcane", "pack 买位 0 待选奥术包")
    # 待选期间买另一位 → 拒绝
    if raises_ve(RC.shop_action, s, JCFG, "buy_pack", 1) is None:
        rec("pack 待选期间不能买下一包", False, "未抛错")
    else:
        rec("pack 待选期间不能买下一包", True)
    RC.open_pack(s, None, JCFG)          # 跳过奥术包（不占槽，腾出容量）
    RC.shop_action(s, JCFG, "buy_pack", 1)
    eq(s["pendingPackKind"], "celestial_mega", "pack 选完再买位 1")
    RC.open_pack(s, [0, 1], JCFG)
    eq(len(s["consumables"]), 2, "pack 超级包 2 张都进槽")
    # 买走的位清空且重掷不补
    eq(s["shopPacks"], [{"key": "", "items": []}, {"key": "", "items": []}],
       "pack 两位买完都空")
    slots_before = [dict(x) for x in s["shopPacks"]]
    RC.shop_action(s, JCFG, "reroll")
    eq(s["shopPacks"], slots_before, "pack 重掷不补货（Balatro 同款）")
    # arg 越界 / 空位买入拒绝
    s = mk([C(7, 0)], ccfg=CCFG, pcfg=PCFG, money=1000)
    force_shop(s, JCFG)
    if raises_ve(RC.shop_action, s, JCFG, "buy_pack", 9) is None:
        rec("pack 包位越界拒绝", False, "未抛错")
    else:
        rec("pack 包位越界拒绝", True)
    s["shopPacks"] = [{"key": "arcane", "items": RC._pack_items(s, "arcane", 0, JCFG)},
                      {"key": "", "items": []}]
    if raises_ve(RC.shop_action, s, JCFG, "buy_pack", 1) is None:
        rec("pack 空位买入拒绝", False, "未抛错")
    else:
        rec("pack 空位买入拒绝", True)
    if raises_ve(RC.shop_action, s, JCFG, "buy_pack", "bogus") is None:
        rec("pack 包位参数非法拒绝", False, "未抛错")
    else:
        rec("pack 包位参数非法拒绝", True)
    # pack_slots 引擎位（32 张正式表没有，验证「补 JSON 即生效」）
    SYN_V = {"more_packs": {"id": "more_packs", "name": "包位+", "desc": "",
                            "cost": 10, "effect": "pack_slots", "param": {"n": 1},
                            "tier": 1, "up": "", "req": ""}}
    s = mk_v(["more_packs"], vcfg=SYN_V, ccfg=CCFG, pcfg=PCFG, money=1000)
    force_shop(s, JCFG)
    eq(RC.pack_slots_of(s), 3, "voucher/pack_slots 引擎位 3 包位")
    eq(len(s["shopPacks"]), 3, "voucher/pack_slots 商店生成 3 位")
    # 小丑槽满 → 小丑包买入拒绝（消耗品包不受影响）
    s = mk([C(7, 0)], ccfg=CCFG, pcfg=PCFG, money=1000,
           jokers=["joker4", "joker5", "mult10", "cav", "hl"])
    force_shop(s, JCFG)
    _force_slot(s, "buffoon", 0, JCFG)
    if raises_ve(RC.shop_action, s, JCFG, "buy_pack", 0) is None:
        rec("pack 小丑槽满拒买小丑包", False, "未抛错")
    else:
        rec("pack 小丑槽满拒买小丑包", True)
    s["shopPacks"][0] = {"key": "arcane", "items": RC._pack_items(s, "arcane", 0, JCFG)}
    rec("pack 小丑槽满不影响奥术包买入",
        RC.shop_action(s, JCFG, "buy_pack", 0).get("pack") is not None)


def t_pack_choose():
    """选张数：choose=1 旧口径（多选拒绝）；choose=2 全拿/少拿（计跳包）/
    超拿拒绝/下标去重；槽位夹紧（消耗品槽 1 空 → 只能拿 1）。"""
    if _need_cons("选张数") or _need_packs():
        return
    # choose=1：数组 arg 多选拒绝
    s = mk([C(7, 0)], ccfg=CCFG, pcfg=PCFG, money=1000)
    force_shop(s, JCFG)
    _force_slot(s, "arcane", 0, JCFG)
    RC.shop_action(s, JCFG, "buy_pack", 0)
    if raises_ve(RC.open_pack, s, [0, 1], JCFG) is None:
        rec("choose/选 1 包多选拒绝", False, "未抛错")
    else:
        rec("choose/选 1 包多选拒绝", True)
    RC.open_pack(s, 0, JCFG)
    eq(len(s["consumables"]), 1, "choose/选 1 包正常拿 1 张")
    # choose=2：全拿 2 张
    s = mk([C(7, 0)], ccfg=CCFG, pcfg=PCFG, money=1000)
    force_shop(s, JCFG)
    _force_slot(s, "arcane_mega", 0, JCFG)
    eq(len(s["shopPacks"][0]["items"]), 5, "choose/超级奥术包 5 张内容")
    RC.shop_action(s, JCFG, "buy_pack", 0)
    res = RC.open_pack(s, [0, 1], JCFG)
    eq(sorted(res["picked"], key=str),
       sorted([{"cid": s["consumables"][0]["id"]}, {"cid": s["consumables"][1]["id"]}],
              key=str), "choose/Mega 数组 arg 拿 2 张")
    eq(len(s["consumables"]), 2, "choose/Mega 2 张都进槽")
    eq(s["pendingPack"], [], "choose/Mega 拿满其余弃掉")
    eq(s["packsSkipped"], 0, "choose/拿满不计跳包")
    # 下标去重：[0,0] 只算 1 张
    s = mk([C(7, 0)], ccfg=CCFG, pcfg=PCFG, money=1000)
    force_shop(s, JCFG)
    _force_slot(s, "arcane_mega", 0, JCFG)
    RC.shop_action(s, JCFG, "buy_pack", 0)
    RC.open_pack(s, [0, 0], JCFG)
    eq(len(s["consumables"]), 1, "choose/重复下标去重只拿 1 张")
    # 超拿拒绝
    s = mk([C(7, 0)], ccfg=CCFG, pcfg=PCFG, money=1000)
    force_shop(s, JCFG)
    _force_slot(s, "arcane_mega", 0, JCFG)
    RC.shop_action(s, JCFG, "buy_pack", 0)
    if raises_ve(RC.open_pack, s, [0, 1, 2], JCFG) is None:
        rec("choose/超 choose 拒绝", False, "未抛错")
    else:
        rec("choose/超 choose 拒绝", True)
    # 少拿：Mega 只拿 1 张 → packsSkipped+1（wiki Red Card 口径）
    s = mk([C(7, 0)], ccfg=CCFG, pcfg=PCFG, money=1000)
    force_shop(s, JCFG)
    _force_slot(s, "arcane_mega", 0, JCFG)
    RC.shop_action(s, JCFG, "buy_pack", 0)
    RC.open_pack(s, [2], JCFG)
    eq(len(s["consumables"]), 1, "choose/少拿也落位")
    eq(s["packsSkipped"], 1, "choose/Mega 没拿满计一次跳包")
    # skip：全部跳过
    s = mk([C(7, 0)], ccfg=CCFG, pcfg=PCFG, money=1000)
    force_shop(s, JCFG)
    _force_slot(s, "arcane_mega", 0, JCFG)
    RC.shop_action(s, JCFG, "buy_pack", 0)
    res = RC.open_pack(s, None, JCFG)
    eq(res.get("skipped"), True, "choose/skip 回包 skipped")
    eq(s["packsSkipped"], 1, "choose/skip 计一次跳包")
    eq(s["consumables"], [], "choose/skip 不拿卡")
    # 槽位夹紧：消耗品槽只剩 1 空 → 拿 2 张拒绝、拿 1 张放行
    s = mk([C(7, 0)], ccfg=CCFG, pcfg=PCFG, money=1000)
    force_shop(s, JCFG)
    _force_slot(s, "arcane_mega", 0, JCFG)
    RC.shop_action(s, JCFG, "buy_pack", 0)
    s["consumables"] = [{"uid": 1, "id": "mercury"}]   # 槽 2 占 1
    s["consumableSeq"] = 2
    if raises_ve(RC.open_pack, s, [0, 1], JCFG) is None:
        rec("choose/槽位不够拿 2 张拒绝", False, "未抛错")
    else:
        rec("choose/槽位不够拿 2 张拒绝", True)
    RC.open_pack(s, [0], JCFG)
    eq(len(s["consumables"]), 2, "choose/槽位不够少拿 1 张放行")


def t_pack_standard():
    """标准包（kind=card）：内容是 52 张里的不同牌面、选中经 extraCards 加入
    本局牌组（下一关洗入、牌组 >52 合法）、同 seed 确定性。"""
    if _need_cons("标准包") or _need_packs():
        return
    s = mk([C(7, 0)], ccfg=CCFG, pcfg=PCFG, money=1000)
    force_shop(s, JCFG)
    _force_slot(s, "standard", 0, JCFG)
    items = s["shopPacks"][0]["items"]
    eq(len(items), 3, "standard/内容 3 张")
    faces = {tuple(sorted(x["card"].items())) for x in items}
    eq(len(faces), 3, "standard/3 张互不重复")
    rec("standard/牌面都在 52 张内",
        all(2 <= x["card"]["r"] <= 14 and 0 <= x["card"]["s"] <= 3 for x in items))
    RC.shop_action(s, JCFG, "buy_pack", 0)
    sv = RC.shop_view(s, JCFG)
    rec("standard/待选条目带 card 字段与牌面名",
        all("card" in x and x.get("kind") == "card" and x.get("name")
            for x in sv["pendingPack"]), repr([x.get("name") for x in sv["pendingPack"]]))
    before = RC.deck_total(s)
    picked = RC.open_pack(s, 1, JCFG)
    eq(s["pendingPack"], [], "standard/其余弃掉")
    eq(len(s["extraCards"]), 1, "standard/选中进 extraCards")
    eq((s["extraCards"][0]["r"], s["extraCards"][0]["s"]),
       (picked["picked"][0]["card"]["r"], picked["picked"][0]["card"]["s"]),
       "standard/extraCards 牌面与选中一致")
    eq(RC.deck_total(s), before + 1, "standard/牌组总数 +1（>52 合法）")
    # 下一关重洗后新牌在牌堆里
    RC._advance_blind(s, JCFG)
    have = {(c["r"], c["s"]) for c in s["deck"]}
    want = (picked["picked"][0]["card"]["r"], picked["picked"][0]["card"]["s"])
    rec("standard/下一关牌堆含新牌", want in have, repr(sorted(have)[:4]))
    eq(RC.deck_total(s), before + 1, "standard/重洗后牌组总数保持")
    # 确定性：同 seed 内容一致
    a = mk([C(7, 0)], ccfg=CCFG, pcfg=PCFG, seed=777)
    b = mk([C(7, 0)], ccfg=CCFG, pcfg=PCFG, seed=777)
    eq(RC._pack_items(a, "standard_mega", 1, JCFG),
       RC._pack_items(b, "standard_mega", 1, JCFG), "standard/同 seed 内容确定性")
    eq(len(RC._pack_items(a, "standard_mega", 1, JCFG)), 5,
       "standard/超级标准包 5 张")


def t_pack_buffoon():
    """小丑包（kind=joker）：内容来自本局小丑池、排除已持有、买下直接进小丑槽
    （带 uid/g 实例）、小丑槽满时开包拒绝。"""
    if _need_packs():
        return
    names = sorted(JCFG)
    s = mk([C(7, 0)], pcfg=PCFG, money=1000)
    s["jokerPool"] = names[:12]
    force_shop(s, JCFG)
    _force_slot(s, "buffoon_jumbo", 0, JCFG)
    items = [x["cid"] for x in s["shopPacks"][0]["items"]]
    eq(len(items), 4, "buffoon/加大包 4 张")
    eq(len(set(items)), 4, "buffoon/4 张不重复")
    eq(set(items) <= set(names[:12]), True, "buffoon/内容来自本局池")
    RC.shop_action(s, JCFG, "buy_pack", 0)
    RC.open_pack(s, 0, JCFG)
    eq([j["id"] for j in s["jokers"]], [items[0]], "buffoon/选中直接进小丑槽")
    rec("buffoon/实例带 uid 与 g 数组",
        s["jokers"][0].get("uid") and isinstance(s["jokers"][0].get("g"), list))
    # 已持有排除
    s = mk([C(7, 0)], pcfg=PCFG, money=1000, jokers=[names[0]])
    s["jokerPool"] = names[:12]
    pool = {x["cid"] for x in RC._pack_pool_for(s, "buffoon", CFG)}
    rec("buffoon/已持有不在包池", names[0] not in pool and len(pool) == 11,
        repr(sorted(pool))[:60])
    # 小丑槽满：买入拒绝 + 直接置待选后开包也拒绝
    s = mk([C(7, 0)], pcfg=PCFG, money=1000,
           jokers=["joker4", "joker5", "mult10", "cav", "hl"])
    s["jokerPool"] = names[:12]
    force_shop(s, JCFG)
    _force_slot(s, "buffoon", 0, JCFG)
    if raises_ve(RC.shop_action, s, JCFG, "buy_pack", 0) is None:
        rec("buffoon/小丑槽满买入拒绝", False, "未抛错")
    else:
        rec("buffoon/小丑槽满买入拒绝", True)
    s["pendingPack"] = list(s["shopPacks"][0]["items"])
    s["pendingPackKind"] = "buffoon"
    if raises_ve(RC.open_pack, s, 0, JCFG) is None:
        rec("buffoon/小丑槽满开包拒绝", False, "未抛错")
    else:
        rec("buffoon/小丑槽满开包拒绝", True)
    # 池不足该尺寸 → 包不上架（2 张池开不了 4 张加大包）
    s = mk([C(7, 0)], pcfg=PCFG, money=1000)
    s["jokerPool"] = names[:2]
    elig = [pid for pid, _ in RC._eligible_packs(s, CFG)]
    rec("buffoon/池不足下架（2 张池开不了加大包）",
        "buffoon_jumbo" not in elig and "buffoon_mega" not in elig
        and "buffoon" in elig, repr(elig))


def t_pack_first_run():
    """wiki 首包规则：每局第一家商店（shopNo==1）包位 0 必出小丑包
    （first_run）；下一家店恢复加权抽取。"""
    if _need_packs():
        return
    hits = 0
    for sd in range(40):
        s = mk([C(7, 0)], ccfg=CCFG, pcfg=PCFG, seed=sd)
        force_shop(s, JCFG)
        hits += (s["shopPacks"][0]["key"] == "buffoon")
    eq(hits, 40, "first_run/shopNo=1 包位 0 恒小丑包（40 seed 全命中）")
    rec("first_run/包位 1 不受规则约束",
        any((RC._pick_pack_id(mk([C(7, 0)], ccfg=CCFG, pcfg=PCFG, seed=sd), 1, JCFG)
             != "buffoon") for sd in range(40)))
    # 第二家店（shopNo=2）不再钉包位 0
    s = mk([C(7, 0)], ccfg=CCFG, pcfg=PCFG, seed=9)
    force_shop(s, JCFG)                       # shopNo 1
    RC._open_shop(s, JCFG)                    # shopNo 2
    eq(s["shopNo"], 2, "first_run/推进到第二家店")
    rec("first_run/第二家店包位 0 恢复加权",
        RC._pick_pack_id(s, 0, JCFG) in RC._pdefs(s))
    non_buffoon = 0
    for sd in range(60):
        s["seed"] = sd
        if RC._pick_pack_id(s, 0, JCFG) != "buffoon":
            non_buffoon += 1
    rec("first_run/第二家店包位 0 可出其他包", non_buffoon > 0,
        "60 seed 非小丑包 %d 次" % non_buffoon)


def t_pack_hooks():
    """Voucher/赌注挂点与包框架的交界：清仓甩卖作用于包价、赌注加价 +
    折扣同一条 discounted_cost 链（先加价后折扣）、包系统不碰计分。"""
    if _need_vouchers() or _need_packs():
        return
    # 清仓甩卖：奥术包 $4 → $3
    s = mk_v(["clearance_sale"], ccfg=CCFG, pcfg=PCFG, money=1000)
    force_shop(s, JCFG)
    _force_slot(s, "arcane", 0, JCFG)
    eq(RC.shop_view(s, JCFG)["packs"][0]["cost"], 3, "hooks/清仓甩卖包价 75 折")
    # 赌注加价 + 折扣链（先加价后折扣，与商店小丑同一条 discounted_cost）：
    # $4 ×(100+50)% = $6 → ×(100-25)% = $4（整数向下取整）
    cfg = dict(SCFG)
    cfg.update(mk_syn_stake({"shop_price_pct": 50}, sid="synth", num=8))
    s = mk_st("synth", scfg=cfg, ccfg=None)
    s["pdefs"] = RC.pack_defs(PCFG)
    s["vdefs"] = RC.voucher_defs(VCFG)
    s["vouchers"] = ["clearance_sale"]
    s["cdefs"] = RC.consumable_defs(CCFG)
    s["money"] = 1000
    force_shop(s, CFG)
    _force_slot(s, "arcane", 0, JCFG)
    eq(RC.shop_view(s, CFG)["packs"][0]["cost"], 4, "hooks/加价 50% 再清仓 75 折（4→6→4）")
    eq(RC.discounted_cost(s, 4), 4, "hooks/同一条链与商店小丑口径一致")


def t_packs_compat():
    """旧会话兼容（上线前开的局无 pdefs/shopPacks、双字段旧形状）：读取不炸、
    流程可走完；载入层迁移补快照后下次开店用新框架；无 pcfg = 内建三包零漂移。"""
    if _need_cons("packs 兼容") or _need_packs():
        return
    # ① 引擎读兼容：legacy 双字段直接买/开
    s = RC.new_session(42, "t", JCFG, ccfg=CCFG)          # 未传 pcfg = 内建三包
    for k in ("pdefs", "shopPacks"):
        s.pop(k, None)
    s["phase"] = "shop"
    RC._settle_blind(s, JCFG)
    RC._open_shop(s, JCFG)
    s.pop("shopPacks", None)                              # 还原 legacy 形状
    s["shopPackKind"] = "spectral"
    s["shopPack"] = ["immolate", "sigil"]
    sv = RC.shop_view(s, JCFG)
    eq([p["key"] for p in sv["packs"]], ["spectral"], "compat/legacy 包位可读")
    eq(sv["packs"][0]["choose"], 1, "compat/legacy 包位选 1")
    RC.shop_action(s, JCFG, "buy_pack", 0)
    eq(s["pendingPackKind"], "spectral", "compat/legacy 买入待选")
    rec("compat/legacy pending 规范化为条目",
        all(isinstance(x, dict) and "cid" in x for x in s["pendingPack"]),
        repr(s["pendingPack"]))
    res = RC.open_pack(s, 0, JCFG)
    eq(res["picked"][0]["cid"], "immolate", "compat/legacy 开包选 1")
    eq(len(s["consumables"]), 1, "compat/legacy 开包落槽")
    eq(s["shopPacks"][0], {"key": "", "items": []},
       "compat/legacy 买后写回规范化 shopPacks")
    # ② 载入层迁移：pdefs 补快照 + 双字段 → shopPacks 单包位补齐位
    s = RC.new_session(42, "t", JCFG, ccfg=CCFG)
    for k in ("pdefs", "shopPacks"):
        s.pop(k, None)
    s["shopPackKind"] = "celestial"
    s["shopPack"] = ["mercury", "venus", "earth"]
    out = RG._sessions({"rogue": {"sessions": {"tok": s}}})["tok"]
    eq(len(out["pdefs"]), len(PCFG), "compat/载入补 pdefs 快照（15 包）")
    eq(len(out["shopPacks"]), RC.pack_slots_of(out), "compat/迁移后包位数补齐")
    eq(out["shopPacks"][0],
       {"key": "celestial",
        "items": [{"cid": "mercury"}, {"cid": "venus"}, {"cid": "earth"}]},
       "compat/双字段迁移成单包位")
    rec("compat/旧 pendingPack cid 列表规范化",
        (not out.get("pendingPack"))
        or all(isinstance(x, dict) for x in out["pendingPack"]))
    # ③ 无 pcfg：内建三包等权（均匀三选一零漂移）+ 无 pdefs 快照读取兜底
    s = RC.new_session(42, "t", JCFG, ccfg=CCFG)
    eq(sorted(s["pdefs"]), ["arcane", "celestial", "spectral"],
       "compat/无 pcfg 内建三包")
    s.pop("pdefs", None)
    eq(sorted(RC._pdefs(s)), ["arcane", "celestial", "spectral"],
       "compat/pdefs 缺失读取兜底三包")
    # ④ 有效值零漂移：包系统不碰手数/弃牌/槽位/利息
    eq((RC.effective_hands(s, JCFG), RC.effective_discards(s, JCFG),
        RC.effective_hand_size(s, JCFG), RC.effective_joker_slots(s),
        RC.effective_consumable_slots(s)), (4, 3, 8, 5, 2),
       "compat/有效值全部无漂移")


def t_packs_route():
    """服务端编排层：/api/rogue/packs 一览；shop buy_pack 带 arg=包位；open_pack
    数组 arg（Mega 选 2）与 skip；shop 对象 packs/pendingPackChoose 下发。"""
    if _need_cons("packs 路由") or _need_packs():
        return
    # 一览接口（公开只读）
    h = _FakeHandler()
    RG.rogue_packs(h, {})
    eq(h.code, 200, "packs 路由列表 200")
    rows = (h.body or {}).get("packs") or []
    eq(sorted(r.get("id") for r in rows), sorted(PACK_IDS), "packs 路由 15 包")
    rec("packs 路由行带展示字段",
        all(r.get("name") and r.get("kind") and r.get("cost") for r in rows))
    # 会话流：买包位 + Mega 数组开包
    s = mk([C(7, 0)], ccfg=CCFG, pcfg=PCFG, money=1000)
    force_shop(s, JCFG)
    _force_slot(s, "arcane_mega", 0, JCFG)
    _force_slot(s, "standard_jumbo", 1, JCFG)
    save_state({"rogue": {"sessions": {"ptok": s}}})
    h = _FakeHandler()
    RG.rogue_shop(h, {"token": "ptok", "action": "buy_pack", "arg": 0})
    eq(h.code, 200, "packs 路由 buy_pack 位 0 200")
    body = h.body or {}
    rec("packs 路由 buy_pack 回包带内容与选数",
        len(body.get("pack") or []) == 5 and body.get("packChoose") == 2,
        repr(body.get("packChoose")))
    h2 = _FakeHandler()
    RG.rogue_open_pack(h2, {"token": "ptok", "arg": [0, 2]})
    eq(h2.code, 200, "packs 路由 open_pack 数组 arg 200")
    st = (h2.body or {}).get("state") or {}
    eq(len(st.get("consumables") or []), 2, "packs 路由 Mega 2 张进槽")
    rec("packs 路由 picked 展开列表带 kind",
        all(p.get("kind") == "tarot" for p in (h2.body or {}).get("picked") or []))
    # 标准包：picked 条目带 card
    s["pendingPack"] = []
    s["pendingPackKind"] = ""
    h3 = _FakeHandler()
    RG.rogue_shop(h3, {"token": "ptok", "action": "buy_pack", "arg": 1})
    h4 = _FakeHandler()
    RG.rogue_open_pack(h4, {"token": "ptok", "arg": 0})
    eq(h4.code, 200, "packs 路由标准包开包 200")
    pk = ((h4.body or {}).get("picked") or [{}])[0]
    rec("packs 路由标准包条目带 card/kind",
        "card" in pk and pk.get("kind") == "card", repr(pk))
    st = (h4.body or {}).get("state") or {}
    eq(st.get("deckTotal"), 53, "packs 路由 standard 牌组 53")
    # shop 对象形状
    sv = (h4.body or {}).get("shop") or {}
    rec("packs 路由 shop.packs 数组与 pending 字段",
        isinstance(sv.get("packs"), list) and "pendingPackChoose" in sv
        and "pendingPackName" in sv)


def t_packs_ui():
    """前端最小入口的静态检查（同 t_voucher_ui/t_stake_ui 纪律）：货架多包位
    循环、尺寸/选数徽章、buy_pack 带包位下标、弹层选 1/选 2 双模式、CSS。"""
    if _need_packs():
        return
    src = open(os.path.join(ROOT, "js", "rogue.js"), encoding="utf-8").read()
    rec("ui 货架循环读 sh.packs 并带 slot 下标",
        "(sh.packs||[]).forEach" in src and "data-rgarg=\"'+Number(p.slot||0)" in src)
    rec("ui 尺寸/选数徽章与包位卡样式类",
        "rg2-pksize" in src and ("rg2-pack-jumbo" in src or "rg2-pack-mega" in src))
    rec("ui 买包走 buy_pack 动作", "data-rgact=\"buy_pack\"" in src)
    rec("ui 弹层选 1（点卡即选）与选 2（多选 + 确认）双模式",
        "rgPackToggle(" in src and "rgPackTake(" in src
        and "data-rgact=\"packtake\"" in src)
    rec("ui 选数夹紧读槽位余量", "rgPackItemMax(" in src)
    rec("ui 待选态读 pendingPackChoose", "pendingPackChoose" in src)
    rec("ui 跳包按钮保留（packskip）", 'data-rgact="packskip"' in src)
    html = open(os.path.join(ROOT, "index.html"), encoding="utf-8").read()
    rec("css 包位徽章/选中态/牌面样式",
        ".rg2-pksize" in html and ".rg2-packcard.sel" in html
        and ".rg2-pccard" in html and ".rg2-packgrid.wide" in html)


# ==================== C1 挑战牌组（2026-11-17） ====================

def mk_ch(chid, hand=None, jokers=(), seed=12345, chcfg=None, jcfg=CFG,
          ccfg=None, bcfg=None, dcfg=None, vcfg=None, scfg=None,
          pcfg=None, tcfg=None, ecfg=None, **over):
    """带挑战的受控会话（C1）：new_session(chcfg=…, challenge=…) 真开局
    （起始注入/规则管线全生效），再按 mk_st 口径接管手牌/牌堆/槽位做黄金向量。
    over 默认补 blindReq=10**9 隔离（同 mk 纪律）。C2 起透传 pcfg/tcfg/ecfg。"""
    s = RC.new_session(seed, "t", jcfg, bcfg=bcfg, ccfg=ccfg, dcfg=dcfg,
                       vcfg=vcfg, scfg=scfg, pcfg=pcfg, tcfg=tcfg,
                       ecfg=ecfg,
                       chcfg=chcfg if chcfg is not None else CHCFG,
                       challenge=chid)
    s["hand"] = [dict(c) for c in (hand if hand is not None else [C(7, 0)])]
    s["deck"] = []
    js = []
    for n, j in enumerate(jokers, 1):
        if isinstance(j, str):
            g_n = len((jcfg.get(j) or {}).get("growth") or [])
            js.append({"uid": n, "id": j, "g": [0] * g_n})
        else:
            d = dict(j)
            d.setdefault("uid", n)
            js.append(d)
    s["jokers"] = js
    s["jokerSeq"] = len(js) + 1
    over.setdefault("blindReq", 10 ** 9)
    for k, v in over.items():
        s[k] = v
    for n, c in enumerate(s.get("extraCards") or [], 1):
        c["cid"] = "x:%d" % n
    return s


def mk_syn_challenge(rules, goal=None, start=None, sid="synch"):
    """合成挑战定义（C1 扩展性/挂点测试用）：走真实数据文件同一条词表。"""
    d = {"id": sid, "name": "合成挑战", "desc": "测试", "icon": "✦",
         "color": "#FF00FF", "rules": rules}
    if goal:
        d["goal"] = goal
    if start:
        d["start"] = start
    return {sid: d}


def _need_challenges():
    if not CHCFG:
        skip("challenges 全组", "data/rogue_challenges.json 尚未产出")
        return True
    return False


_CH_RULE_VOCAB = ({"hands", "discards", "hand_size", "joker_slots",
                   "money_start", "reroll_base", "interest_cap",
                   "blind_reward", "ban_hand_types", "ban_jokers",
                   "ban_vouchers", "force_boss",
                   "no_skip", "no_sell", "no_reroll",
                   # C2 全 20 挑战新增（全部数据驱动，见 rogue_core C1/C2 段）
                   "hand_size_base", "hand_size_money_div",
                   "hand_size_money_step", "discard_cost", "price_step",
                   "face_down_chance", "joker_lock_ante",
                   "no_hand_money", "no_shop_jokers", "all_jokers_eternal",
                   "debuff_played", "chips_cap_money",
                   "ban_bosses", "ban_tags", "ban_packs", "ban_consumables",
                   "card_enh", "card_seal", "card_enh_face",
                   # v4 挑战机制批（2026-11-18）：牌堆构成按点数删/复制
                   "deck_ranks"})
_CH_GOAL_VOCAB = {"clear3", "depth", "hand_score"}
# 全 20 个 wiki 挑战 + 本站样例 long_night（列表行序 = 文件行序）
CH_IDS = ["the_omelette", "fifteen_minute_city", "rich_get_richer",
          "on_a_knifes_edge", "x_ray_vision", "mad_world", "luxury_tax",
          "non_perishable", "medusa", "double_or_nothing", "typecast",
          "inflation", "bram_poker", "fragile", "monolith", "blast_off",
          "five_card_draw", "golden_needle", "cruelty", "jokerless",
          "long_night"]


def t_challenges_file():
    """挑战表（data/rogue_challenges.json）：21 行（wiki 20 + 本站样例）id/顺序
    锁死、展示字段齐、rules/goal 键在词表内、全部引用 id 真实存在（C2 收紧：
    未实现机制写 note，不写坏引用）。"""
    if not FILE_CH:
        rec("challenges 文件可读", False, "data/rogue_challenges.json 缺失/损坏")
        return
    rec("challenges 文件可读", True)
    eq([c.get("id") for c in FILE_CH], CH_IDS,
       "challenges 21 行 ID 与顺序（wiki 20 + 本站 long_night）")
    for c in FILE_CH:
        cid = c.get("id")
        rec("challenge/%s 有名称/说明/图标/颜色" % cid,
            bool(c.get("name")) and bool(c.get("desc"))
            and bool(c.get("icon")) and str(c.get("color", "")).startswith("#"))
        rules = c.get("rules") or {}
        rec("challenge/%s rules 键都在引擎词表内" % cid,
            set(rules) <= _CH_RULE_VOCAB, repr(sorted(set(rules) - _CH_RULE_VOCAB)))
        goal = c.get("goal") or {}
        if goal:
            rec("challenge/%s goal.type 在词表内" % cid,
                goal.get("type") in _CH_GOAL_VOCAB, repr(goal))
            if goal.get("type") in ("depth", "hand_score"):
                rec("challenge/%s depth/hand_score 目标带 n>0" % cid,
                    int(goal.get("n") or 0) > 0, repr(goal))
        deck = str(c.get("deck") or "")
        stake = str(c.get("stake") or "")
        rec("challenge/%s 引用的牌组/赌注 id 真实存在" % cid,
            (not deck or deck in DCFG) and (not stake or stake in SCFG),
            "deck=%r stake=%r" % (deck, stake))
        st = c.get("start") or {}
        rec("challenge/%s 起始小丑/信物/消耗品 id 真实存在" % cid,
            all(str(j.get("id")) in JCFG for j in (st.get("jokers") or []))
            and all(v in VCFG for v in (st.get("vouchers") or []))
            and all(x in CCFG for x in (st.get("consumables") or [])),
            repr(st))
        rec("challenge/%s 禁用牌型都在 12 型表内" % cid,
            all(t in RC.TYPE_KEYS for t in (rules.get("ban_hand_types") or [])),
            repr(rules.get("ban_hand_types")))
        rec("challenge/%s 禁用小丑/信物 id 真实存在" % cid,
            all(j in JCFG for j in (rules.get("ban_jokers") or []))
            and all(v in VCFG for v in (rules.get("ban_vouchers") or [])),
            "jokers=%r vouchers=%r" % (rules.get("ban_jokers"),
                                       rules.get("ban_vouchers")))
        rec("challenge/%s 禁用 Boss/标签/包/消耗品 id 真实存在" % cid,
            all(b in BOSS_IDS for b in (rules.get("ban_bosses") or []))
            and all(t in TCFG for t in (rules.get("ban_tags") or []))
            and all(p in PCFG for p in (rules.get("ban_packs") or []))
            and all(x in CCFG for x in (rules.get("ban_consumables") or [])),
            "bosses=%r tags=%r packs=%r cons=%r"
            % (rules.get("ban_bosses"), rules.get("ban_tags"),
               rules.get("ban_packs"), rules.get("ban_consumables")))
        rec("challenge/%s card_enh/card_seal 引用真实定义" % cid,
            (not rules.get("card_enh")
             or (rules["card_enh"] in (EDEF.get("enhancements") or {})))
            and (not rules.get("card_seal")
                 or (rules["card_seal"] in (EDEF.get("seals") or {})))
            and (not rules.get("card_enh_face")
                 or (rules["card_enh_face"] in (EDEF.get("enhancements") or {}))),
            repr((rules.get("card_enh"), rules.get("card_seal"),
                  rules.get("card_enh_face"))))
        rec("challenge/%s force_boss 指向真实词条" % cid,
            (not rules.get("force_boss")) or rules["force_boss"] in BOSS_IDS,
            repr(rules.get("force_boss")))
    # wiki 原值抽查（balatrowiki.org/w/Challenges，2026-11-17）
    eq(CHCFG["cruelty"]["rules"],
       {"blind_reward": {"small": 0, "big": 0}, "joker_slots": -2},
       "challenge/cruelty rules 照 wiki #19（小盲大盲 0 奖励 + 3 槽）")
    eq(CHCFG["five_card_draw"]["rules"],
       {"discards": 3, "hand_size": -3, "joker_slots": 2,
        "ban_jokers": ["rg_juggler", "rg_troubadour"]},
       "challenge/five_card_draw rules 照 wiki #17（6 弃 5 起手 7 槽 + 禁 Juggler/Troubadour）")
    eq(CHCFG["blast_off"]["rules"],
       {"hands": -2, "discards": -1, "joker_slots": -1,
        "ban_vouchers": ["grabber", "nacho_tong"]},
       "challenge/blast_off rules 照 wiki #16（2 手 2 弃 4 槽 + 禁 Grabber/Nacho Tong）")
    eq(CHCFG["blast_off"].get("start", {}).get("vouchers"),
       ["planet_merchant", "planet_tycoon"],
       "challenge/blast_off 起始信物 = 星球商人/大亨")
    eq(CHCFG["long_night"].get("goal"), {"type": "depth", "n": 12},
       "challenge/long_night 目标 = 第 12 层（本站样例）")


def t_challenge_parse():
    """challenge_defs 归一化：坏行忽略、rules 词表外键丢弃、goal 非法整条丢、
    禁用列表去重保序；challenge_info/rules 没选挑战 = None/{}。"""
    cfg = {
        "ok": {"id": "ok", "name": "好的", "desc": "", "icon": "✦", "color": "#112233",
               "rules": {"hands": 1, "bogus_key": 9, "ban_jokers": ["a", "a", "b", ""],
                         "blind_reward": {"small": 0, "bad": "x"},
                         "interest_cap": -3},
               "goal": {"type": "depth", "n": 5}, "start": {"jokers": "bad"}},
        "badgoal": {"id": "badgoal", "goal": {"type": "nope"}, "rules": {}},
        "nangoal": {"id": "nangoal", "goal": {"type": "depth", "n": 0}},
        "norow": {"name": "没有 id"},
        "badjoker": {"id": "badjoker", "start": {"jokers": [{"nope": 1}]}},
    }
    snap = RC.challenge_defs(cfg)
    eq(sorted(snap), ["badgoal", "badjoker", "nangoal", "ok"],
       "parse/坏行（无 id）忽略，其余保底")
    r = snap["ok"]["rules"]
    eq(r.get("hands"), 1, "parse/加算键 int 归一")
    rec("parse/词表外 rules 键丢弃", "bogus_key" not in r, repr(r))
    eq(r.get("ban_jokers"), ["a", "b"], "parse/禁用列表去重保序且滤空")
    eq(r.get("blind_reward"), {"small": 0}, "parse/blind_reward 只留合法键")
    eq(r.get("interest_cap"), 0, "parse/interest_cap 夹 ≥0")
    eq(snap["ok"]["goal"], {"type": "depth", "n": 5}, "parse/goal 合法保留")
    eq(snap["badgoal"]["goal"], {}, "parse/goal 词表外整条丢弃")
    eq(snap["nangoal"]["goal"], {}, "parse/depth 目标缺 n>0 丢弃（宁缺勿假）")
    eq(snap["badjoker"]["start"], {}, "parse/坏起始条目忽略（jokers 非列表）")
    # 会话侧：没选挑战 = info None / rules {}（全部挂点零漂移的根）
    s = RC.new_session(42, "t", CFG)
    eq(RC.challenge_info(s), None, "parse/没选挑战 challenge_info=None")
    eq(RC.challenge_rules(s), {}, "parse/没选挑战 challenge_rules={}")
    s2 = RC.new_session(42, "t", CFG, chcfg=cfg, challenge="ok")
    eq(RC.challenge_info(s2)["name"], "好的", "parse/选中挑战下发快照")
    eq(RC.challenge_sum(s2, "hands"), 1, "parse/challenge_sum 读归一值")
    eq(RC.challenge_goal(s2), {"type": "depth", "n": 5}, "parse/challenge_goal 透传")
    s3 = RC.new_session(42, "t", CFG, chcfg=cfg, challenge="幽灵")
    eq(s3["challengeId"], "", "parse/未知挑战 id 兜底普通开局")


def t_challenge_start():
    """起始注入：信物→小丑→消耗品顺序、贴纸随卡、槽容量按同一口径夹紧、
    坏 id 静默忽略、起始金走 rules.money_start 同链。"""
    if _need_challenges():
        return
    # blast_off：起始小丑带永恒贴纸 + 起始双信物（kind_weight 取最大 = 4）
    s = RC.new_session(42, "t", JCFG, bcfg=BCFG_T, dcfg=DCFG, vcfg=VCFG,
                       chcfg=CHCFG, challenge="blast_off")
    eq([j["id"] for j in s["jokers"]], ["rg_constellation"],
       "start/blast_off 起始小丑 = 樱花星座")
    eq(s["jokers"][0].get("stk"), ["eternal"], "start/起始小丑贴纸随卡（永恒）")
    eq(s["vouchers"], ["planet_merchant", "planet_tycoon"],
       "start/blast_off 起始信物已持有")
    eq(RC._kind_weight(s, "planet"), 4, "start/星球大亨 kind_weight=4（取最大）")
    eq((RC.effective_hands(s, JCFG), RC.effective_discards(s, JCFG),
        RC.effective_joker_slots(s)), (2, 2, 4), "start/blast_off 手/弃/槽照 wiki")
    # five_card_draw：起始哦璃璃 + 加算链（6 弃 / 5 起手 / 7 槽）
    s2 = RC.new_session(42, "t", JCFG, chcfg=CHCFG, challenge="five_card_draw")
    eq([j["id"] for j in s2["jokers"]], ["rg_joker"], "start/five_card 起始哦璃璃")
    eq((RC.effective_discards(s2, JCFG), RC.effective_hand_size(s2, JCFG),
        RC.effective_joker_slots(s2)), (6, 5, 7), "start/five_card 6 弃 5 起手 7 槽")
    # 槽容量夹紧：注入超过槽位的起始小丑只放进得下的（_can_add_joker 同一口径）
    many = mk_syn_challenge({}, start={"jokers": [{"id": "joker4"},
                                                  {"id": "joker5"},
                                                  {"id": "mult10"},
                                                  {"id": "cav"},
                                                  {"id": "cav2"},
                                                  {"id": "hl"},
                                                  {"id": "moneys"}]})
    s3 = RC.new_session(42, "t", CFG, chcfg=many, challenge="synch")
    eq(len(s3["jokers"]), 5, "start/起始小丑按槽容量夹紧（5/7）")
    # 坏 id 静默忽略 + 起始消耗品进槽（按槽容量夹紧）
    cons = mk_syn_challenge({}, start={"jokers": [{"id": "ghost"}, {"id": "joker4"}],
                                       "consumables": ["mercury", "mercury", "mercury"]})
    s4 = RC.new_session(42, "t", CFG, ccfg=CCFG, chcfg=cons, challenge="synch")
    eq([j["id"] for j in s4["jokers"]], ["joker4"], "start/未知小丑 id 忽略")
    eq(len(s4["consumables"]), 2, "start/起始消耗品按槽容量夹紧（2 槽）")
    # 起始金：rules.money_start 与牌组/赌注同一条加算链
    money = mk_syn_challenge({"money_start": 96})
    s5 = RC.new_session(42, "t", CFG, chcfg=money, challenge="synch")
    eq(s5["money"], 100, "start/money_start 加算（$4+$96）")
    s6 = RC.new_session(42, "t", CFG, dcfg=DCFG, deck="yellow",
                         chcfg=money, challenge="synch")
    eq(s6["money"], 110, "start/与黄牌组 +$10 同链叠加（$4+$10+$96）")


def t_challenge_rules():
    """规则修饰挂点逐个锁死：禁牌型（出牌拒绝 + no_legal_play 计入）、禁小丑
    （商店/造卡全池过滤）、禁信物（不上架）、强制 Boss（重骰关闭）、禁跳/卖/掷、
    blind_reward 覆盖（挑战压过赌注）、interest_cap 取 min、reroll_base 加算。"""
    if _need_challenges():
        return
    # 禁牌型：long_night 禁同花——打同花拒绝（文案带挑战名），其它牌型照常
    s = mk_ch("long_night", hand=H_FLUSH, bcfg=BCFG_T, dcfg=DCFG)
    msg = raises_ve(RC.play_hand, s, JCFG, [0, 1, 2, 3, 4])
    rec("rules/禁同花出牌被拒（文案带挑战名与牌型）",
        msg is not None and "长夜漫漫" in msg and "同花" in msg, repr(msg))
    s2 = mk_ch("long_night", hand=H_PAIR7, bcfg=BCFG_T, dcfg=DCFG)
    res = RC.play_hand(s2, JCFG, [0, 1])
    rec("rules/非禁牌型照常出牌", res["handType"] == "pair" and res["score"] > 0)
    # no_legal_play：高牌+对子都被禁 + 0 弃牌 = 死局提示（配认输入口）
    allban = mk_syn_challenge(
        {"ban_hand_types": ["high_card", "pair", "two_pair", "trips",
                            "straight", "flush", "full_house", "quads",
                            "straight_flush"]})
    s3 = mk_ch("synch", hand=H_PAIR7, chcfg=allban, discards=0)
    eq(RC.no_legal_play(s3, CFG), True, "rules/禁光牌型 = no_legal_play 死局提示")
    s3b = mk_ch("synch", hand=H_PAIR7, chcfg=allban, discards=1)
    eq(RC.no_legal_play(s3b, CFG), False, "rules/还有弃牌不算死局")
    # 禁小丑：单点过滤（商店货架/Riff-Raff/池剩余全走 joker_pool_ids）
    s4 = mk_ch("five_card_draw")
    pool = RC.joker_pool_ids(s4, JCFG)
    rec("rules/禁用小丑出池",
        "rg_juggler" not in pool and "rg_troubadour" not in pool
        and "rg_joker" in pool, repr(pool[:6]))
    s4["shopNo"] = 1
    s4["shopJokers"] = RC._shop_pair(s4, JCFG)
    rec("rules/商店货架不出现禁用小丑",
        "rg_juggler" not in s4["shopJokers"])
    # 禁信物：grabber/nacho_tong 不上架（blast_off）
    s5 = mk_ch("blast_off", vcfg=VCFG)
    elig = RC._eligible_vouchers(s5)
    rec("rules/禁用信物不上架",
        "grabber" not in elig and "nacho_tong" not in elig and "crystal_ball" in elig,
        repr(elig[:6]))
    # 强制 Boss：每个 Ante 都出 the_wall，重骰关闭
    s6 = RC.new_session(42, "t", JCFG, bcfg=BCFG_T, dcfg=DCFG,
                        chcfg=CHCFG, challenge="long_night")
    eq(s6["bossNext"], "the_wall", "rules/强制 Boss 预告 = The Wall")
    for _ in range(2):
        RC._advance_blind(s6, JCFG)
    eq(s6["boss"], "the_wall", "rules/Boss 关词条 = 强制值")
    s6["blindNo"] = 2
    s6["phase"] = "shop"           # 进关前才可能重骰；这里补一个预告专测 force_boss
    s6["bossNext"] = "the_wall"
    eq(RC.can_reroll_boss(s6), False, "rules/强制 Boss 重骰不可用")
    msg6 = raises_ve(RC.reroll_boss, s6)
    rec("rules/强制 Boss 重骰被拒", msg6 is not None and "挑战" in msg6, repr(msg6))
    # 禁跳关：can_skip 唯一口径
    s7 = mk_ch("long_night")
    eq(RC.can_skip(s7), False, "rules/no_skip 跳关不可用")
    s7b = mk_ch("cruelty")
    eq(RC.can_skip(s7b), True, "rules/无 no_skip 的挑战照常可跳")
    # 禁卖 / 禁重掷：shop_action 入口拒绝
    s8 = mk_ch("synch", chcfg=mk_syn_challenge({"no_sell": True, "no_reroll": True}),
               jokers=["joker4"])
    force_shop(s8, CFG)
    msg8 = raises_ve(RC.shop_action, s8, CFG, "sell", 1)
    rec("rules/no_sell 卖出被拒", msg8 is not None and "挑战" in msg8, repr(msg8))
    msg8b = raises_ve(RC.shop_action, s8, CFG, "reroll")
    rec("rules/no_reroll 重掷被拒", msg8b is not None and "挑战" in msg8b, repr(msg8b))
    # blind_reward 覆盖：挑战压过赌注（red 小盲 0 → cruelty 大盲也 0；Boss 照旧 $5）
    s9 = RC.new_session(42, "t", CFG, scfg=SCFG, stake="red",
                        chcfg=CHCFG, challenge="cruelty")
    eq(RC._payout(s9)["base"], 0, "rules/挑战×红档 小盲奖励 0")
    s9b = RC.new_session(42, "t", CFG, scfg=SCFG, stake="red",
                         chcfg=CHCFG, challenge="cruelty")
    s9b["blindNo"] = 1
    eq(RC._payout(s9b)["base"], 0, "rules/挑战×红档 大盲奖励也被挑战清 0")
    s9c = RC.new_session(42, "t", CFG, scfg=SCFG, stake="red",
                         chcfg=CHCFG, challenge="cruelty")
    s9c["blindNo"] = 2
    eq(RC._payout(s9c)["base"], 5, "rules/Boss 奖励不受影响")
    # interest_cap：挑战 0 压过 Voucher Seed Money $10（层层取 min）
    ic = mk_syn_challenge({"interest_cap": 0})
    s10 = RC.new_session(42, "t", CFG, chcfg=ic, challenge="synch")
    s10["vdefs"] = RC.voucher_defs(VCFG)
    s10["vouchers"] = ["seed_money"]
    s10["money"] = 100
    eq(RC._payout(s10)["interest"], 0, "rules/interest_cap=0 压过信物（min）")
    ic2 = mk_syn_challenge({"interest_cap": 9})
    s10b = RC.new_session(42, "t", CFG, chcfg=ic2, challenge="synch")
    s10b["vdefs"] = RC.voucher_defs(VCFG)
    s10b["vouchers"] = ["seed_money"]
    s10b["money"] = 100
    eq(RC._payout(s10b)["interest"], 9, "rules/interest_cap=9 与信物 $10 取 min")
    # reroll_base 加算（与 Voucher/Stake 同链）
    rb = mk_syn_challenge({"reroll_base": 2})
    s11 = RC.new_session(42, "t", CFG, chcfg=rb, challenge="synch")
    s11["money"] = 100
    force_shop(s11, CFG)
    eq(s11["rerollCost"], 7, "rules/reroll_base +2（$5→$7）")
    # 加算 stats（five_card_draw）与 mod 类小丑同链
    s12 = mk_ch("five_card_draw", jokers=["modj"])
    eq(RC.effective_discards(s12, CFG), 8,
       "rules/挑战 +3 弃与 mod 小丑 +2 弃同链（3+3+2）")


def t_challenge_no_conflict():
    """与牌组 / Voucher / Stake / 补充包系统同源叠加不冲突 + 证明「新增只改
    数据文件」：合成挑战的加算/覆盖/过滤与既有系统同一条链逐位对账。"""
    if _need_challenges():
        return
    syn = mk_syn_challenge({"hands": 1, "discards": 1, "hand_size": -1,
                            "joker_slots": 1, "money_start": 5})
    # 牌组（黑 -1 手 / 蓝 -1 弃）× 赌注（蓝 -1 弃）× 挑战（+1 手/+1 弃）
    s = RC.new_session(12345, "t", CFG, dcfg=DCFG, deck="black",
                       scfg=SCFG, stake="blue",
                       chcfg=syn, challenge="synch")
    eq(RC.effective_hands(s, CFG), 4, "conflict/黑牌组 -1 手与挑战 +1 手互抵")
    eq(RC.effective_discards(s, CFG), 3, "conflict/蓝档 -1 弃与挑战 +1 弃互抵")
    eq((s["money"], RC.effective_joker_slots(s)), (9, 7),
       "conflict/起始金 $4+5 与黑牌组+挑战双 +1 槽同链（5+1+1）")
    # Voucher × 挑战：反物质 +1 槽 / 抓手 +1 手
    s2 = RC.new_session(12345, "t", CFG, chcfg=syn, challenge="synch", vcfg=VCFG)
    s2["vouchers"] = ["antimatter", "grabber"]
    eq((RC.effective_joker_slots(s2), RC.effective_hands(s2, CFG)), (7, 6),
       "conflict/挑战与 Voucher（反物质/抓手）同链叠加")
    # 禁小丑不破坏补充包货架生成（小丑包内容同池过滤；包位照常抽签）
    ban = mk_syn_challenge({"ban_jokers": ["rg_juggler", "rg_troubadour"]})
    s3 = mk_ch("synch", chcfg=ban, ccfg=CCFG, pcfg=PCFG, money=1000)
    force_shop(s3, JCFG)
    slots = s3.get("shopPacks") or []
    rec("conflict/禁小丑不影响包位生成",
        isinstance(slots, list) and len(slots) == RC.pack_slots_of(s3),
        repr([x.get("key") for x in slots]))
    # 禁用信物不影响其它信物上架与购买（买非禁的照常扣钱）
    banv = mk_syn_challenge({"ban_vouchers": ["overstock"]})
    s4 = mk_ch("synch", chcfg=banv, vcfg=VCFG, money=100)
    s4["vdefs"] = RC.voucher_defs(VCFG)
    force_shop(s4, CFG)
    s4["shopVoucher"] = "crystal_ball"
    res = RC.shop_action(s4, CFG, "buy", "crystal_ball")
    rec("conflict/禁 A 信物不妨碍买 B 信物",
        "crystal_ball" in s4["vouchers"] and res.get("shop") is not None)


def t_challenge_goal():
    """目标/胜利条件纯派生：clear3 读 cleared3 / depth 读 depth / hand_score
    读 maxHand；没配目标恒 False；state.challenge/chWon 下发。"""
    if _need_challenges():
        return
    s = mk_ch("long_night")
    eq(RC.challenge_goal(s), {"type": "depth", "n": 12}, "goal/长夜漫漫 = 第 12 层")
    eq(RC.challenge_goal_done(s), False, "goal/depth 1 层未达成")
    s["depth"] = 12
    eq(RC.challenge_goal_done(s), True, "goal/depth 12 层达成")
    s["depth"] = 11
    eq(RC.challenge_goal_done(s), False, "goal/depth 11 层未达成")
    # clear3：普通目标挂在 cleared3 标记上（play_hand ante3 Boss 清已有该标记）
    s2 = mk_ch("cruelty")
    eq(RC.challenge_goal_done(s2), False, "goal/clear3 未通关 False")
    s2["cleared3"] = True
    eq(RC.challenge_goal_done(s2), True, "goal/clear3 打穿三章达成")
    # hand_score：读本局最高一手
    hs = mk_syn_challenge({}, goal={"type": "hand_score", "n": 100})
    s3 = mk_ch("synch", chcfg=hs)
    s3["maxHand"] = 99
    eq(RC.challenge_goal_done(s3), False, "goal/hand_score 99 未达")
    s3["maxHand"] = 150
    eq(RC.challenge_goal_done(s3), True, "goal/hand_score 150 达成")
    # 没配目标：恒 False（不误报）
    ng = mk_syn_challenge({})
    s4 = mk_ch("synch", chcfg=ng)
    s4["depth"] = 99
    eq(RC.challenge_goal(s4), {}, "goal/没配目标 = 空")
    eq(RC.challenge_goal_done(s4), False, "goal/没配目标恒 False")
    # public_state 下发（路由层形状）
    st = RG.public_state(mk_ch("long_night"))
    eq((st.get("challenge") or {}).get("id"), "long_night",
       "goal/state.challenge 下发选中挑战")
    eq(st.get("chWon"), False, "goal/state.chWon 未达成 False")
    st2 = RG.public_state(RC.new_session(42, "t", CFG))
    eq(st2.get("challenge"), None, "goal/没选挑战 state.challenge=None")
    eq(st2.get("chWon"), False, "goal/没选挑战 state.chWon=False")


def t_challenge_compat():
    """旧会话兼容（上线前开的局无 chDefs/challengeId）：全部挂点原样、
    state.challenge=None、池过滤/出牌/商店全部零漂移。"""
    s = RC.new_session(42, "t", JCFG, ccfg=CCFG)
    s.pop("chDefs", None)
    s.pop("challengeId", None)
    eq(RC.challenge_info(s), None, "compat/无字段 = 无挑战")
    eq((RC.effective_hands(s, JCFG), RC.effective_discards(s, JCFG),
        RC.effective_hand_size(s, JCFG), RC.effective_joker_slots(s)),
       (4, 3, 8, 5), "compat/有效值全部无漂移")
    eq(RC._payout(s)["base"], 3, "compat/小盲奖励口径不变")
    eq(RC._payout(s)["interest"], min(s["money"] // 5, 5),
       "compat/利息口径不变")
    eq(RC.can_skip(s), True, "compat/跳关可用性不变")
    eq(RC.reroll_base_cost(s), 5, "compat/重掷起价不变")
    rec("compat/小丑池不被禁用过滤（rg_juggler 照常在池）",
        "rg_juggler" in RC.joker_pool_ids(s, JCFG))
    eq(RC._eligible_vouchers(s), [], "compat/无 vdefs 快照 = 无信物位（旧口径）")
    st = RG.public_state(s)
    eq(st.get("challenge"), None, "compat/state.challenge 兜底 None")
    eq(st.get("chWon"), False, "compat/state.chWon 兜底 False")
    # 玩家已持有的挑战局断线恢复：chDefs 快照在会话里，重新载入照常生效
    s2 = mk_ch("five_card_draw")
    data = {"rogue": {"sessions": {"ctok": s2}}}
    save_state(data)
    from gq.store import load_state as _ls
    s3 = _ls()["rogue"]["sessions"]["ctok"]
    eq((s3.get("challengeId"), (s3.get("chDefs") or {}).get("five_card_draw", {}).get("name")),
       ("five_card_draw", "五张抽牌"), "compat/挑战会话随 state 续存")


def t_challenge_route():
    """服务端编排层：/api/rogue/new 带 challenge（state.challenge/chWon/deck/
    stake 覆盖）、未知 id 400、/api/rogue/challenges 列表、门槛照旧先挡。"""
    _write_gate_state("ch1", _sticker_ids()[:40])
    h = _FakeHandler()
    RG.rogue_new(h, {"pass": "ch1", "sig": sign("ch1"), "challenge": "blast_off"})
    eq(h.code, 200, "route/挑战开局 200")
    st = (h.body or {}).get("state") or {}
    eq((st.get("challenge") or {}).get("id"), "blast_off", "route/state.challenge 下发")
    eq((st.get("challenge") or {}).get("name"), "冲出大气层", "route/state 下发挑战名")
    eq(st.get("chWon"), False, "route/state.chWon False")
    eq([j.get("id") for j in st.get("jokers") or []], ["rg_constellation"],
       "route/起始小丑随 state 下发")
    eq([v.get("id") for v in st.get("vouchers") or []],
       ["planet_merchant", "planet_tycoon"], "route/起始信物随 state 下发")
    # 挑战数据指定 deck 时覆盖玩家选择（long_night 自带蓝牌组）
    h2 = _FakeHandler()
    RG.rogue_new(h2, {"pass": "ch1", "sig": sign("ch1"), "challenge": "long_night",
                      "deck": "red"})
    st2 = ((h2.body or {}).get("state") or {})
    eq((st2.get("deck") or {}).get("id"), "blue", "route/挑战自带牌组覆盖玩家选择")
    eq((st2.get("bossNext") or {}).get("id"), "the_wall", "route/强制 Boss 随 state 下发")
    eq(st2.get("canSkip"), False, "route/no_skip 经 canSkip 下发")
    token = h2.body["token"]
    before = load_state()["rogue"]["sessions"][token]
    denied = _FakeHandler()
    RG.rogue_skip(denied, {"token": token})
    eq((denied.code, denied.body.get("error")), (400, "本挑战不能跳过盲注"),
       "route/no_skip 服务端拒绝跳过")
    eq(load_state()["rogue"]["sessions"][token], before,
       "route/no_skip 拒绝后盲注、标签、余额均不变")
    h3 = _FakeHandler()
    RG.rogue_new(h3, {"pass": "ch1", "sig": sign("ch1"), "challenge": "bogus"})
    eq(h3.code, 400, "route/未知挑战 400")
    rec("route/未知挑战文案", "未知挑战" in str((h3.body or {}).get("error")),
        repr(h3.body))
    # 缺省 = 普通开局（challenge 字段缺省零漂移）
    h4 = _FakeHandler()
    RG.rogue_new(h4, {"pass": "ch1", "sig": sign("ch1")})
    eq(((h4.body or {}).get("state") or {}).get("challenge"), None,
       "route/缺省无挑战")
    hd = _FakeHandler()
    RG.rogue_challenges(hd, {})
    eq(hd.code, 200, "route/挑战列表 200")
    rows = (hd.body or {}).get("challenges") or []
    eq([r.get("id") for r in rows], CH_IDS, "route/列表按文件顺序四行")
    rec("route/列表行带展示与规则字段",
        all(r.get("name") and r.get("icon") and "rules" in r and "goal" in r
            and "start" in r for r in rows))
    # 门槛照旧：不足 40 张先 403（挑战不绕过 P7-6 门槛）
    _write_gate_state("ch39", _sticker_ids()[:39])
    h5 = _FakeHandler()
    RG.rogue_new(h5, {"pass": "ch39", "sig": sign("ch39"), "challenge": "cruelty"})
    eq(h5.code, 403, "route/挑战不绕过进场门槛")


def t_challenge_ui():
    """前端最小入口的静态检查（同 t_stake_ui/t_packs_ui 纪律）：开局页挑战
    入口/弹层/局内徽章/终局行/new 提交带 challenge/锁定态/禁牌型预览挡/CSS。"""
    if _need_challenges():
        return
    src = open(os.path.join(ROOT, "js", "rogue.js"), encoding="utf-8").read()
    rec("ui 开局页挑战入口（pick + 弹层）",
        "act:'challengepick'" in src and "data-rgch=" in src
        and "rgPaintChallenges(" in src)
    rec("ui 局内挑战徽章 + 达成章 + 终局行",
        "rgChallengeBadge(" in src and "rg2-chwon" in src
        and "st.challenge&&st.challenge.name" in src)
    rec("ui new 提交带 challenge",
        "challenge:RG.challengeSel||''" in src)
    rec("ui 挑战列表缓存加载", "rgLoadChallenges(" in src
        and "gq-rogue-challenge" in src)
    rec("ui 挑战自带牌组/难度时锁定入口",
        "rgDeckPickHtml(!!(chd&&chd.deck))" in src
        and "rgStakePickHtml(!!(chd&&chd.stake))" in src
        and "lockTip:'挑战自带牌组" in src)
    rec("ui 禁用牌型选牌即挡（rg2Blocked）",
        "ban_hand_types" in src and "rgBossBlocked(RG.st,rgSelIdxs())" in src)
    html = open(os.path.join(ROOT, "index.html"), encoding="utf-8").read()
    rec("css 挑战图标/达成章/禁用态样式",
        ".rg2-chicon" in html and ".rg2-chwon" in html
        and ".rg2-deckpick:disabled" in html)



# ==================== S2 幻灵全量（2026-11-17） ====================

def mk_s2(hand, ids=("familiar",), jokers=(), seed=12345, jcfg=None,
          ccfg=None, ecfg=None, **over):
    """S2 受控会话：默认带全量消耗品/增强池，槽里放指定幻灵（uid 1 起）。"""
    s = mk(hand, jokers=jokers, seed=seed,
           jcfg=jcfg if jcfg is not None else CFG,
           ccfg=ccfg if ccfg is not None else CCFG,
           ecfg=ecfg if ecfg is not None else ECFG, **over)
    s["consumables"] = [{"uid": i + 1, "id": x} for i, x in enumerate(ids)]
    s["consumableSeq"] = len(ids) + 1
    return s


def t_s2_file():
    """S2 数据表：19 行幻灵（Balatro 18 + mute）、weight/requires 字段、
    The Soul 休眠条件、Black Hole/ Soul 0.3% 权重。"""
    if _need_cons("S2 幻灵全表"):
        return
    raw = json.load(open(os.path.join(ROOT, "data", "rogue_consumables.json"),
                         encoding="utf-8"))
    rows = {r.get("id"): r for r in raw.get("spectrals") or []}
    eq(len(rows), 19, "S2/幻灵表 19 行（Balatro 18 + mute）")
    eq(sorted(rows), sorted(SPECTRAL_SPEC), "S2/幻灵 id 全表")
    rec("S2/每张幻灵 kind=spectral 且有 weight",
        all(r.get("kind") == "spectral"
            and isinstance(r.get("weight"), int) for r in rows.values()))
    eq(rows["the_soul"].get("requires"), {"joker_rarity": "legendary"},
       "S2/The Soul requires.legendary")
    eq((rows["black_hole"].get("weight"), rows["the_soul"].get("weight"),
        rows["familiar"].get("weight")), (3, 3, 62),
       "S2/Spectral 包权重照 wiki（Soul/Black Hole 0.3%，其余等权）")
    snap = RC.consumable_defs(raw)
    eq(snap["the_soul"].get("requires"), {"joker_rarity": "legendary"},
       "S2/快照保留 requires")
    eq(snap["black_hole"].get("weight"), 3, "S2/快照保留 weight")


def t_s2_random_enhanced():
    """Familiar/Grim/Incantation：销毁 1 张 + 随机增强牌（人头/A/数字），
    造牌进手牌与 extraCards，同 seed 确定性，商店阶段拒绝。"""
    if _need_cons("S2 增强造牌"):
        return
    hand = [C(2, 0), C(5, 1), C(9, 2), C(11, 3), C(14, 0)]
    s = mk_s2(hand, ids=("familiar",))
    total0 = RC.deck_total(s)
    r = RC.use_consumable(s, JCFG, 1)
    eq(r["detail"]["destroyed"], [2], "S2/familiar 销毁随机下标 2")
    eq(r["detail"]["destroyN"], 1, "S2/familiar 销毁 1 张")
    eq(len(s["hand"]), 7, "S2/familiar 5→4→7")
    eq(len(r["detail"]["added"]), 3, "S2/familiar 加入 3 张")
    eq([a["r"] for a in r["detail"]["added"]], [12, 13, 13],
       "S2/familiar 三张人头牌点数")
    eq(all(a["enh"] in (EDEF["enhancements"] or {}) for a in r["detail"]["added"]),
       True, "S2/familiar 增强 id 全合法")
    eq(RC.deck_total(s), total0 + 2, "S2/familiar 销毁 1 + 造 3 = 牌组净 +2")
    eq(len(s["extraCards"]), 3, "S2/familiar 造牌记入 extraCards")

    s2 = mk_s2(hand, ids=("familiar",))
    r2 = RC.use_consumable(s2, JCFG, 1)
    eq(r2["detail"]["added"], r["detail"]["added"], "S2/familiar 同 seed 确定性")

    s3 = mk_s2([C(2, 0), C(5, 1)], ids=("grim",))
    r3 = RC.use_consumable(s3, JCFG, 1)
    eq([a["r"] for a in r3["detail"]["added"]], [14, 14],
       "S2/grim 两张 A")
    eq(len(s3["hand"]), 3, "S2/grim 2→1→3")

    s4 = mk_s2([C(2, 0), C(5, 1)], ids=("incantation",))
    r4 = RC.use_consumable(s4, JCFG, 1)
    eq(len(r4["detail"]["added"]), 4, "S2/incantation 加入 4 张")
    rec("S2/incantation 全是数字牌 2–10",
        all(2 <= a["r"] <= 10 for a in r4["detail"]["added"]),
        repr([a["r"] for a in r4["detail"]["added"]]))
    eq(len(s4["hand"]), 5, "S2/incantation 2→1→5")

    s5 = mk_s2(hand, ids=("familiar",), phase="shop")
    try:
        RC.use_consumable(s5, JCFG, 1)
        rec("S2/familiar 商店阶段拒绝", False, "未抛错")
    except ValueError as e:
        rec("S2/familiar 商店阶段拒绝", "盲注" in str(e), str(e))


def t_s2_seals_aura():
    """Talisman/Deja Vu/Trance/Medium 幻灵版四种蜡封 + Aura 版本卡。"""
    if _need_cons("S2 蜡封/版本"):
        return
    for cid, seal in (("sp_talisman", "gold"), ("sp_deja_vu", "red"),
                      ("sp_trance", "blue"), ("sp_medium", "purple")):
        s = mk_s2([C(7, 0), C(8, 1)], ids=(cid,))
        r = RC.use_consumable(s, JCFG, 1, [1])
        eq(s["hand"][1].get("seal"), seal, "S2/%s 加 %s 封" % (cid, seal))
        eq(r["detail"]["cards"], [1], "S2/%s 只作用选中牌" % cid)
        rec("S2/%s 蜡封持久化" % cid,
            RC._set_card_mod is not None
            and (s.get("cardMods") or {}).get(s["hand"][1]["cid"], {}).get("seal") == seal)

    s = mk_s2([C(7, 0), C(8, 1)], ids=("aura",))
    r = RC.use_consumable(s, JCFG, 1, [0])
    eq(r["detail"]["ed"], "holo", "S2/aura seed 12345 = 全息")
    eq(s["hand"][0].get("ed"), "holo", "S2/aura 写入手牌版本")
    eq((s.get("cardMods") or {}).get(s["hand"][0]["cid"], {}).get("ed"), "holo",
       "S2/aura 版本持久化")

    s2 = mk_s2([C(7, 0)], ids=("aura",), phase="shop")
    try:
        RC.use_consumable(s2, JCFG, 1, [0])
        rec("S2/aura 商店阶段拒绝", False, "未抛错")
    except ValueError as e:
        rec("S2/aura 商店阶段拒绝", "盲注" in str(e), str(e))
    s3 = mk_s2([C(7, 0)], ids=("aura",))
    try:
        RC.use_consumable(s3, JCFG, 1, [9])
        rec("S2/aura 非法下标拒绝", False, "未抛错")
    except ValueError as e:
        rec("S2/aura 非法下标拒绝", "下标" in str(e), str(e))


def t_s2_ouija_ectoplasm():
    """Ouija 全手同点 + 永久 -1 手牌；Ectoplasm 随机小丑负片 + 永久 -1。"""
    if _need_cons("S2 点数/负片"):
        return
    stone = {"r": 2, "s": 0, "enh": "stone"}
    s = mk_s2([C(2, 0), C(5, 1), stone], ids=("ouija",))
    r = RC.use_consumable(s, JCFG, 1)
    eq(r["detail"]["rank"], 3, "S2/ouija seed 12345 转 3")
    eq([c["r"] for c in s["hand"]], [3, 3, 2], "S2/ouija 石头牌点数不变")
    eq(r["detail"]["cards"], [0, 1], "S2/ouija 只列非石头牌")
    eq(s["handSizeMod"], -1, "S2/ouija handSizeMod -1")
    eq(RC.effective_hand_size(s, JCFG), 7, "S2/ouija 手牌上限 8→7")

    s2 = mk_s2([C(2, 0)], ids=("ouija",), phase="shop")
    try:
        RC.use_consumable(s2, JCFG, 1)
        rec("S2/ouija 商店阶段拒绝", False, "未抛错")
    except ValueError as e:
        rec("S2/ouija 商店阶段拒绝", "盲注" in str(e), str(e))

    s3 = mk_s2([C(2, 0)], ids=("ectoplasm",),
               jokers=("rg_joker", "rg_cavendish"))
    r3 = RC.use_consumable(s3, JCFG, 1)
    eq(r3["detail"]["slot"], 1, "S2/ectoplasm seed 12345 选槽 1")
    eq(s3["jokers"][1].get("ed"), "negative", "S2/ectoplasm 槽 1 变负片")
    eq(RC.effective_joker_slots(s3), 6, "S2/ectoplasm 负片 +1 槽")
    eq(RC.effective_hand_size(s3, JCFG), 7, "S2/ectoplasm 手牌上限 8→7")

    s4 = mk_s2([C(2, 0)], ids=("ectoplasm",))
    try:
        RC.use_consumable(s4, JCFG, 1)
        rec("S2/ectoplasm 无小丑拒绝", False, "未抛错")
    except ValueError as e:
        rec("S2/ectoplasm 无小丑拒绝", "小丑" in str(e), str(e))


def t_s2_ankh_hex():
    """Ankh 复制随机小丑并销毁**其余**（副本去负片；2026-11-18 用户实报修复：
    源卡不能被一起销毁，否则结算后只剩 1 张，看起来像「复制的那张也没了」）；
    Hex 随机小丑多彩并销毁其余。"""
    if _need_cons("S2 复制/多彩"):
        return
    s = mk_s2([C(2, 0)], ids=("ankh",),
              jokers=("rg_joker", "rg_cavendish", "rg_baron"))
    r = RC.use_consumable(s, JCFG, 1)
    eq(r["detail"]["copied"], "rg_cavendish", "S2/ankh seed 12345 复制 cavendish")
    eq(r["detail"]["destroyed"], 2, "S2/ankh 销毁其余 2 张")
    eq([j["id"] for j in s["jokers"]], ["rg_cavendish", "rg_cavendish"],
       "S2/ankh 源卡与副本都留下")
    eq([j["uid"] for j in s["jokers"]], [2, 4],
       "S2/ankh 副本紧挨源卡、uid 续接")

    s2 = mk_s2([C(2, 0)], ids=("ankh",),
               jokers=(dict({"id": "rg_joker"}, uid=1),
                       dict({"id": "rg_cavendish", "ed": "negative"}, uid=2)))
    RC.use_consumable(s2, JCFG, 1)
    eq([j["id"] for j in s2["jokers"]], ["rg_cavendish", "rg_cavendish"],
       "S2/ankh 负片源也留下 + 副本")
    eq(s2["jokers"][0].get("ed"), "negative", "S2/ankh 源卡保持负片")
    eq(s2["jokers"][1].get("ed"), None, "S2/ankh 副本去除负片")

    s3 = mk_s2([C(2, 0)], ids=("ankh",))
    try:
        RC.use_consumable(s3, JCFG, 1)
        rec("S2/ankh 无小丑拒绝", False, "未抛错")
    except ValueError as e:
        rec("S2/ankh 无小丑拒绝", "小丑" in str(e), str(e))

    s4 = mk_s2([C(2, 0)], ids=("hex",),
               jokers=("rg_joker", "rg_cavendish"))
    r4 = RC.use_consumable(s4, JCFG, 1)
    eq(r4["detail"]["joker"], "rg_cavendish", "S2/hex seed 12345 选 cavendish")
    eq(r4["detail"]["ed"], "poly", "S2/hex 多彩")
    eq(len(s4["jokers"]), 1, "S2/hex 只留 1 张")
    eq(s4["jokers"][0].get("ed"), "poly", "S2/hex 存活小丑多彩")

    s5 = mk_s2([C(2, 0)], ids=("hex",))
    try:
        RC.use_consumable(s5, JCFG, 1)
        rec("S2/hex 无小丑拒绝", False, "未抛错")
    except ValueError as e:
        rec("S2/hex 无小丑拒绝", "小丑" in str(e), str(e))

    # Eternal 贴纸保护（S1）：Ankh/Hex 不销毁永恒小丑（Non-Perishable 同款）
    s6 = mk_s2([C(2, 0)], ids=("ankh",), jokers=(
        dict({"id": "rg_joker", "stk": ["eternal"]}, uid=1),
        dict({"id": "rg_cavendish", "stk": ["eternal"]}, uid=2),
        dict({"id": "rg_baron"}, uid=3)))
    r6 = RC.use_consumable(s6, JCFG, 1)
    eq(r6["detail"]["destroyed"], 1, "S2/ankh 只销毁非永恒 1 张")
    eq(sorted(j["id"] for j in s6["jokers"]),
       ["rg_cavendish", "rg_cavendish", "rg_joker"],
       "S2/ankh 源卡+副本+永恒都保留")

    # 2026-11-18：源卡保留后副本要再占 1 格 —— 全场永恒（Non-Perishable）
    # 且牌满时一张都销毁不掉，必须拒绝（否则 jokers 会超出 jokerCap，
    # 前端按 cap 画格子 → 多出来的那张隐身但照样生效）。
    s8 = mk_s2([C(2, 0)], ids=("ankh",), jokers=tuple(
        dict({"id": "rg_joker", "stk": ["eternal"]}, uid=n) for n in range(1, 6)))
    try:
        RC.use_consumable(s8, JCFG, 1)
        rec("S2/ankh 全场永恒+牌满时拒绝", False, "未抛错")
    except ValueError as e:
        rec("S2/ankh 全场永恒+牌满时拒绝", "放不下" in str(e), str(e))
    eq(len(s8["jokers"]), 5, "S2/ankh 拒绝后小丑不变")
    eq(len(s8.get("consumables") or []), 1, "S2/ankh 拒绝后安卡还在槽里")

    s7 = mk_s2([C(2, 0)], ids=("hex",), jokers=(
        dict({"id": "rg_joker", "stk": ["eternal"]}, uid=1),
        dict({"id": "rg_cavendish"}, uid=2)))
    r7 = RC.use_consumable(s7, JCFG, 1)
    eq(r7["detail"]["destroyed"], 0, "S2/hex 非被选中的永恒小丑保留")
    eq(len(s7["jokers"]), 2, "S2/hex 永恒保护后仍 2 张")


def t_s2_wraith_soul():
    """Wraith 稀有 + 清零；The Soul 有传奇池即点亮（J2 起 5 张传奇落库）、
    造出传奇、must_have_room 无空槽拒绝。"""
    if _need_cons("S2 稀有/传奇"):
        return
    s = mk_s2([C(2, 0)], ids=("wraith",), money=30)
    r = RC.use_consumable(s, JCFG, 1)
    eq(r["detail"]["created"], True, "S2/wraith 造出稀有")
    eq(RC._rarity_of(JCFG[s["jokers"][-1]["id"]]), "rare",
       "S2/wraith 造的是 Rare")
    eq(s["money"], 0, "S2/wraith 金钱清零")

    s2 = mk_s2([C(2, 0)], ids=("wraith",), money=30,
               jokers=("rg_joker", "rg_cavendish", "rg_baron",
                       "rg_the_tribe", "rg_campfire"))
    r2 = RC.use_consumable(s2, JCFG, 1)
    eq(r2["detail"]["created"], False, "S2/wraith 槽满不造卡")
    eq(s2["money"], 0, "S2/wraith 槽满仍清零")

    base = mk_s2([C(2, 0)], ids=("the_soul",))
    eq(RC._cons_available(base, "the_soul"), True,
       "S2/J2 有传奇池 the_soul 点亮")
    eq(len(RC._kind_pool(base, "spectral")), 19,
       "S2/点亮后幻灵池 19")

    lit = mk_s2([C(2, 0)], ids=("the_soul",), money=10)
    r3 = RC.use_consumable(lit, JCFG, 1)
    eq(RC._rarity_of(JCFG[r3["detail"]["joker"]]), "legendary",
       "S2/the_soul 造出传奇（5 张真卡）")
    eq(lit["money"], 10, "S2/the_soul 不动现金")

    full = mk_s2([C(2, 0)], ids=("the_soul",), jcfg=JCFG,
                 jokers=("rg_joker", "rg_cavendish", "rg_baron",
                         "rg_the_tribe", "rg_campfire"))
    try:
        RC.use_consumable(full, JCFG, 1)
        rec("S2/the_soul 无空槽拒绝", False, "未抛错")
    except ValueError as e:
        rec("S2/the_soul 无空槽拒绝", "槽" in str(e), str(e))


def t_s2_pool_weight_sell():
    """幻灵池不进 $3 货架、权重字段、卖价 $2、lastConsumable 不记录幻灵、
    旧会话缺新字段兼容。"""
    if _need_cons("S2 池/卖价"):
        return
    s = mk_s2([C(2, 0)])
    eq(len(RC._shelf_pool(s)), 31, "S2/$3 货架池仍 31（幻灵不进单张货架）")
    eq(len(RC._kind_pool(s, "spectral")), 19,
       "S2/J2 幻灵可用池 19（传奇池点亮 Soul）")
    eq(RC._cpool(s), sorted(RC._cdefs(s)), "S2/存在性池含休眠卡")
    eq(RC._pack_item_weight(s, {"cid": "black_hole"}), 3,
       "S2/Black Hole 包权重 3")
    eq(RC._pack_item_weight(s, {"cid": "familiar"}), 62, "S2/普通幻灵权重 62")
    eq(RC._pack_item_weight(s, {"cid": "mercury"}), 1, "S2/星球权重缺省 1")
    eq(RC.consumable_sell_value(CCFG["immolate"]), 2, "S2/幻灵卖价 $2")
    eq(RC.consumable_sell_value(CCFG["mercury"]), 1, "S2/星球卖价 $1")

    s2 = mk_s2([C(2, 0), C(5, 1)], ids=("familiar", "mercury"))
    RC.use_consumable(s2, JCFG, 1)
    eq(s2.get("lastConsumable") or "", "", "S2/幻灵不覆盖 lastConsumable")
    RC.use_consumable(s2, JCFG, 2)
    eq(s2.get("lastConsumable"), "mercury", "S2/塔罗仍记录 lastConsumable")

    old = mk_s2([C(2, 0)], ids=("ouija",))
    for k in ("handSizeMod", "priceStep", "jokerLocked", "jokerRarities"):
        old.pop(k, None)
    RC.use_consumable(old, JCFG, 1)
    eq(old.get("handSizeMod"), -1, "S2/旧会话缺字段仍可 -1 手牌")
    eq(RC._cons_available(old, "the_soul"), False,
       "S2/旧会话无 jokerRarities = Soul 休眠")


def t_s2_pack_weight_zero():
    """权重 0 的消耗品永不进包（数据驱动加权）；全 1 时与旧均匀抽取一致。"""
    ccfg = {"spectrals": [
        {"id": "sa", "name": "A", "kind": "spectral",
         "effect": "suit_random", "param": {}, "weight": 0},
        {"id": "sb", "name": "B", "kind": "spectral",
         "effect": "suit_random", "param": {}, "weight": 1},
    ]}
    for sd in range(20):
        s = mk([C(2, 0)], ccfg=ccfg, seed=sd)
        items = RC._pack_items(s, "spectral", 0, JCFG)
        rec("S2/weight0 seed%d 不进包" % sd,
            all(x.get("cid") != "sa" for x in items), repr(items))


# ==================== C2 挑战 20 全量（2026-11-17） ====================

def raw_ch(chid, seed=12345, jcfg=None, **kw):
    """真开局（不接管手牌/小丑）：检查起始注入、牌堆构成与首关发牌。
    mk_ch 会覆盖 hand/deck/jokers，只适合做黄金向量；需要看真实开局用本函数。"""
    return RC.new_session(seed, "t", jcfg if jcfg is not None else CFG,
                          chcfg=CHCFG, challenge=chid, **kw)


def t_c2_file():
    """C2 数据表：21 行、20 wiki id 齐、全部规则键至少有一条挑战使用、
    note 全非空、目标只有 long_night 是 depth。"""
    if not FILE_CH:
        return
    eq(len(FILE_CH), 21, "C2/挑战表 21 行（wiki 20 + long_night）")
    wiki = [x for x in CH_IDS if x != "long_night"]
    eq(len(wiki), 20, "C2/wiki 20 个挑战 id 齐")
    used = set()
    for c in FILE_CH:
        used |= set((c.get("rules") or {}).keys())
        rec("C2/challenge/%s note 非空" % c.get("id"),
            bool(str(c.get("note") or "").strip()))
    rec("C2/数据里的 rules 键都在引擎词表内",
        used <= _CH_RULE_VOCAB, repr(sorted(used - _CH_RULE_VOCAB)))
    c2_keys = {"hand_size_base", "hand_size_money_div", "hand_size_money_step",
               "discard_cost", "price_step", "face_down_chance",
               "joker_lock_ante", "no_hand_money", "no_shop_jokers",
               "all_jokers_eternal", "debuff_played", "chips_cap_money",
               "ban_bosses", "ban_tags", "ban_packs", "ban_consumables",
               "card_enh", "card_seal", "card_enh_face"}
    rec("C2/19 个新规则键每条都至少一条挑战使用",
        c2_keys <= used, repr(sorted(c2_keys - used)))
    eq([c["id"] for c in FILE_CH if (c.get("goal") or {}).get("type") == "depth"],
       ["long_night"], "C2/只有 long_night 用 depth 目标")
    rec("C2/其余挑战 goal=clear3",
        all((c.get("goal") or {}).get("type") == "clear3"
            for c in FILE_CH if c["id"] != "long_night"))


def t_c2_economy():
    """经济/手牌类挑战：Omelette 无钱、Cruelty Boss 仍给钱、Rich 筹码≤现金、
    Luxury 手牌随钱缩、Inflation 逐次涨价、Golden Needle 弃牌付费。"""
    mk = mk_ch
    s = mk("the_omelette")
    s["blindNo"], s["hands"], s["money"] = 0, 2, 20
    eq(RC._payout(s)["total"], 0, "C2/omelette 小盲无奖励无剩手钱无利息")

    s = mk("cruelty")
    s["blindNo"], s["hands"], s["money"] = 0, 2, 4
    p = RC._payout(s)
    eq((p["base"], p["total"]), (0, 2),
       "C2/cruelty 小盲 0 奖励但剩手仍每手 $1")
    s["blindNo"], s["hands"], s["money"] = 2, 0, 4
    eq(RC._payout(s)["base"], 5, "C2/cruelty Boss 奖励照旧 $5")

    s = mk("rich_get_richer", hand=[C(14, 0)], money=5)
    res = RC.play_hand(s, JCFG, [0])
    eq(res["score"], 5, "C2/rich 筹码被现金 5 夹住")
    eq([e["ref"] for e in res["breakdown"] if e.get("kind") == "challenge"],
       ["chips_cap_money"], "C2/rich 夹筹码事件")

    s = mk("luxury_tax")
    eq(RC.effective_hand_size(s, JCFG), 10, "C2/luxury $4 起手 10")
    s["money"] = 5
    eq(RC.effective_hand_size(s, JCFG), 9, "C2/luxury $5 起手 9")
    s["money"] = 25
    eq(RC.effective_hand_size(s, JCFG), 5, "C2/luxury $25 起手 5")
    s["money"] = 10 ** 6
    eq(RC.effective_hand_size(s, JCFG), 1, "C2/luxury 手牌下限 1")

    s = mk("inflation", ccfg=CCFG, vcfg=VCFG, pcfg=PCFG, money=100)
    s["phase"] = "shop"
    RC._open_shop(s, JCFG)
    eq(s.get("priceStep"), 0, "C2/inflation 开局未涨价")
    eq(RC.discounted_cost(s, 4), 4, "C2/inflation 初始价不变")
    if s.get("shopJokers"):
        RC.shop_action(s, JCFG, "buy", s["shopJokers"][0])
        eq(s.get("priceStep"), 1, "C2/inflation 买一件后 +1")
        eq(RC.discounted_cost(s, 4), 5, "C2/inflation 下一件 +$1")
        eq(RC.sell_value_for(s, {"cost": 6}), 3, "C2/inflation 卖价吃涨价")
    else:
        rec("C2/inflation 商店有小丑", False, "shopJokers 空")

    s = mk("golden_needle", ccfg=CCFG)
    eq((s["hands"], s["discards"], s["money"]), (1, 6, 10),
       "C2/golden_needle 1 手 6 弃 $10")
    s["hand"] = [C(2, 0), C(3, 0), C(4, 0)]
    s["deck"] = [C(9, 1)]
    RC.discard_cards(s, JCFG, [0])
    eq(s["money"], 9, "C2/golden_needle 弃一次 -$1")
    s["money"] = 0
    try:
        RC.discard_cards(s, JCFG, [0])
        rec("C2/golden_needle 没钱拒绝弃牌", False, "未抛错")
    except ValueError as e:
        rec("C2/golden_needle 没钱拒绝弃牌", "$" in str(e), str(e))


def t_c2_cards():
    """牌面类挑战：Medusa 人头石头、Double or Nothing 红封+打过削弱、
    X-ray 抽牌面朝下、Fragile 全玻璃 + 禁用池。"""
    s = raw_ch("medusa")
    allc = list(s["hand"]) + list(s["deck"])
    # v4 起始大理石小丑会先塞 1 张石头牌进牌堆（x:cid 隐生副本口径）——
    # 石头化断言只看基础 52 张（extraCards 之外）
    allc = [c for c in allc if not str(c.get("cid") or "").startswith("x:")]
    faces = [c for c in allc if 11 <= c["r"] <= 13]
    others = [c for c in allc if not (11 <= c["r"] <= 13)]
    eq(len(faces), 12, "C2/medusa 12 张人头")
    rec("C2/medusa 人头全石头", all(c.get("enh") == "stone" for c in faces))
    rec("C2/medusa 非人头不是石头",
        all(c.get("enh") != "stone" for c in others))
    eq([j["id"] for j in s["jokers"]], ["rg_marble_joker"],
       "C2/medusa 开局大理石小丑（v4 补齐）")

    s = raw_ch("double_or_nothing")
    allc = list(s["hand"]) + list(s["deck"])
    eq(sum(1 for c in allc if c.get("seal") == "red"), 52,
       "C2/double 52 张全红封")
    s["hand"] = [C(2, 0), C(3, 0), C(4, 0), C(5, 0), C(6, 0)]
    s["deck"] = [C(9, 1), C(10, 1)]
    RC.ensure_card_ids(s)
    played_cids = [c["cid"] for c in s["hand"][:5]]
    RC.play_hand(s, JCFG, [0, 1, 2, 3, 4])
    mods = s.get("cardMods") or {}
    eq(sum(1 for m in mods.values() if m.get("debuff")), 5,
       "C2/double 打过的 5 张写 debuff")
    rec("C2/double 削弱跨重洗保留",
        all((mods.get(c) or {}).get("debuff") for c in played_cids))

    s = raw_ch("x_ray_vision", seed=0)
    eq(s.get("fdSeq"), 8, "C2/xray 首关 8 次抽牌各掷一次")
    eq(sum(1 for c in s["hand"] if c.get("fd")), 3,
       "C2/xray seed0 首关 3 张面朝下")
    hits = 0
    for sd in range(20):
        sx = raw_ch("x_ray_vision", seed=sd)
        hits += sum(1 for c in sx["hand"] if c.get("fd"))
    rec("C2/xray 20 seed 至少翻出 1 张", hits > 0, "hits=%d" % hits)

    s = raw_ch("fragile", ccfg=CCFG, vcfg=VCFG, pcfg=PCFG)
    allc = list(s["hand"]) + list(s["deck"])
    eq(sum(1 for c in allc if c.get("enh") == "glass"), 52,
       "C2/fragile 52 张全玻璃")
    eq([j["id"] for j in s["jokers"]], ["rg_oops_all_6s", "rg_oops_all_6s"],
       "C2/fragile 两张 Oops")
    rec("C2/fragile 两张 Oops 都永恒负片",
        all(j.get("ed") == "negative" and "eternal" in (j.get("stk") or [])
            for j in s["jokers"]))
    s["phase"], s["money"] = "shop", 100
    RC._open_shop(s, JCFG)
    packs = [p for p, _ in RC._eligible_packs(s, JCFG)]
    rec("C2/fragile Standard 包全下架",
        not any(p.startswith("standard") for p in packs), repr(packs))
    rec("C2/fragile Buffoon 包仍在", "buffoon" in packs, repr(packs))
    banned = set(CHCFG["fragile"]["rules"]["ban_consumables"])
    present = set(RC._kind_pool(s, "tarot")) | set(RC._kind_pool(s, "spectral"))
    eq(sorted(banned & present), [], "C2/fragile 禁用的塔罗/幻灵全下架")
    eq("standard" in [t for t, _ in RC.tag_pool(s)], False,
       "C2/fragile Standard 标签下架")


def t_c2_jokers():
    """小丑类挑战：Non-Perishable 全永恒、Typecast Ante4 锁槽、Jokerless 0 槽、
    Bram 商店无小丑、Five-Card Draw 参数、Blast Off / Mad World / 15 Minute 起始。"""
    s = raw_ch("non_perishable", ccfg=CCFG, vcfg=VCFG, pcfg=PCFG)
    s["money"], s["phase"] = 100, "shop"
    RC._open_shop(s, JCFG)
    if s.get("shopJokers"):
        jid = s["shopJokers"][0]
        RC.shop_action(s, JCFG, "buy", jid)
        rec("C2/non_perishable 买入即永恒",
            "eternal" in (s["jokers"][-1].get("stk") or []))
        try:
            RC.shop_action(s, JCFG, "sell", s["jokers"][-1]["uid"])
            rec("C2/non_perishable 永恒不可卖", False, "未抛错")
        except ValueError as e:
            rec("C2/non_perishable 永恒不可卖", "永恒" in str(e), str(e))
    banned = ("rg_gros_michel", "rg_cavendish", "rg_ice_cream", "rg_popcorn")
    eq([x for x in banned if x in RC.joker_pool_ids(s, JCFG)], [],
       "C2/non_perishable 自毁系全下架")
    leaf = []
    for a in range(1, 9):
        for sd in range(20):
            p = dict(s)
            p["seed"], p["ante"], p["blindIndex"] = sd, a, (a - 1) * 3 + 1
            leaf.append(RC._pick_boss(p))
    eq("verdant_leaf" in leaf, False, "C2/non_perishable Verdant Leaf 永不出现")

    s = mk_ch("typecast", bcfg=BCFG_T, jokers=("rg_joker", "rg_cavendish"))
    s["ante"], s["blindNo"], s["blindIndex"] = 4, 2, 12
    RC._settle_blind(s, JCFG)
    eq(s.get("jokerLocked"), True, "C2/typecast Ante4 Boss 后锁槽")
    eq(RC.effective_joker_slots(s), 0, "C2/typecast 槽位 0")
    rec("C2/typecast 现有小丑全永恒",
        all("eternal" in (j.get("stk") or []) for j in s["jokers"]))
    eq(RC._can_add_joker(s), False, "C2/typecast 不能再收小丑")

    s = raw_ch("jokerless", ccfg=CCFG, tcfg=TCFG, pcfg=PCFG, vcfg=VCFG)
    eq(RC.effective_joker_slots(s), 0, "C2/jokerless 0 槽")
    eq(RC._can_add_joker(s), False, "C2/jokerless 负片也收不进")
    eq(RC._shop_pair(s, JCFG), [], "C2/jokerless 商店无小丑")
    packs = [p for p, _ in RC._eligible_packs(s, JCFG)]
    rec("C2/jokerless Buffoon 包全下架",
        not any(p.startswith("buffoon") for p in packs), repr(packs))
    tags = [t for t, _ in RC.tag_pool(s)]
    rec("C2/jokerless 造小丑标签全下架",
        not any(t in tags for t in ("uncommon", "rare", "negative", "foil",
                                    "holo", "poly", "buffoon", "topup")),
        repr(tags))
    sp = set(RC._kind_pool(s, "spectral"))
    eq(sorted({"wraith", "the_soul"} & sp), [],
       "C2/jokerless Wraith/Soul 下架")

    s = raw_ch("bram_poker", ccfg=CCFG, vcfg=VCFG, pcfg=PCFG)
    s["phase"], s["money"] = "shop", 100
    RC._open_shop(s, JCFG)
    eq(s.get("shopJokers"), [], "C2/bram 商店无小丑")
    eq([c["id"] for c in s["consumables"]], ["the_empress"],
       "C2/bram 起始女皇塔罗")
    eq(sorted(s.get("vouchers") or []), ["illusion", "magic_trick"],
       "C2/bram 起始两张信物")

    s = raw_ch("five_card_draw", ccfg=CCFG)
    eq((s["hands"], s["discards"], RC.effective_hand_size(s, JCFG),
        RC.effective_joker_slots(s)), (4, 6, 5, 7),
       "C2/five_card_draw 4 手 6 弃 5 起手 7 槽")
    eq([j["id"] for j in s["jokers"]], ["rg_joker"], "C2/five_card_draw 起始 Joker")
    eq([x for x in ("rg_juggler", "rg_troubadour")
        if x in RC.joker_pool_ids(s, JCFG)], [],
       "C2/five_card_draw 禁 Juggler/Troubadour")

    s = raw_ch("blast_off", ccfg=CCFG, vcfg=VCFG)
    eq((s["hands"], s["discards"], RC.effective_joker_slots(s)), (2, 2, 4),
       "C2/blast_off 2 手 2 弃 4 槽")
    rec("C2/blast_off 永恒星座",
        s["jokers"][0]["id"] == "rg_constellation"
        and "eternal" in (s["jokers"][0].get("stk") or []))
    eq(sorted(s.get("vouchers") or []), ["planet_merchant", "planet_tycoon"],
       "C2/blast_off 起始星球信物")

    s = raw_ch("mad_world", ccfg=CCFG)
    eq([j["id"] for j in s["jokers"]], ["rg_pareidolia", "rg_business_card"],
       "C2/mad_world 起始双小丑")
    eq(s["jokers"][0].get("ed"), "negative", "C2/mad_world Pareidolia 负片")
    p = RC._payout(dict(s, blindNo=0, hands=2, money=20))
    eq((p["hands"], p["interest"]), (0, 0),
       "C2/mad_world 剩手无钱、无利息（盲注奖励照给）")

    s = raw_ch("fifteen_minute_city")
    eq([(j["id"], j.get("stk")) for j in s["jokers"]],
       [("rg_ride_the_bus", ["eternal"]), ("rg_shortcut", ["eternal"])],
       "C2/15min 永恒巴士 + 永恒第一个到")


def t_c2_misc():
    """原空壳挑战补齐后的落点（v4 挑战机制批 2026-11-18）：On a Knife's Edge
    开局永恒 Pinned 匕首、Monolith 开局永恒方尖碑 + 永恒负片大理石小丑；
    Long Night 本站样例保持原语义。"""
    e0 = (CHCFG.get("on_a_knifes_edge") or {}).get("start", {}).get("jokers", [])
    rec("C2/on_a_knifes_edge 开局永恒 Pinned 匕首（v4 补齐）",
        e0 and e0[0].get("id") == "rg_ceremonial_dagger"
        and e0[0].get("pinned") is True
        and "eternal" in (e0[0].get("stk") or []), repr(e0))
    m0 = (CHCFG.get("monolith") or {}).get("start", {}).get("jokers", [])
    rec("C2/monolith 开局永恒方尖碑 + 永恒负片大理石（v4 补齐）",
        len(m0) == 2 and m0[0].get("id") == "rg_obelisk"
        and "eternal" in (m0[0].get("stk") or [])
        and m0[1].get("id") == "rg_marble_joker"
        and m0[1].get("ed") == "negative"
        and "eternal" in (m0[1].get("stk") or []), repr(m0))
    s = raw_ch("long_night", ccfg=CCFG, dcfg=DCFG)
    eq((s.get("deckDef") or {}).get("id"), "blue", "C2/long_night 蓝牌组")
    eq(RC.challenge_force_boss(s), "the_wall", "C2/long_night 强制 The Wall")
    eq(RC.can_skip(s), False, "C2/long_night 禁跳关")
    eq(RC.challenge_goal(s), {"type": "depth", "n": 12},
       "C2/long_night 第 12 层目标")


def t_c2_bad_refs():
    """坏引用容错：未知 deck/stake/小丑/信物/消耗品/Boss/标签/包 id 注入时
    静默忽略，词表外 rules 键归一化时丢弃，不抛错、不影响开局。"""
    bad = {
        "bad": {
            "id": "bad", "name": "坏引用", "desc": "测试", "icon": "x",
            "color": "#000000",
            "deck": "no_such_deck", "stake": "no_such_stake",
            "start": {"jokers": [{"id": "no_such_joker"}],
                      "vouchers": ["no_such_voucher"],
                      "consumables": ["no_such_consumable"]},
            "rules": {"hands": 1, "bogus_key": 9,
                      "ban_jokers": ["no_such_joker"],
                      "ban_vouchers": ["no_such_voucher"],
                      "ban_bosses": ["no_such_boss"],
                      "ban_tags": ["no_such_tag"],
                      "ban_packs": ["no_such_pack"],
                      "ban_consumables": ["no_such_consumable"],
                      "force_boss": "no_such_boss",
                      "card_enh": "no_such_enh", "card_seal": "no_such_seal"},
            "goal": {"type": "clear3"},
        }
    }
    snap = RC.challenge_defs(bad)
    eq("bogus_key" in (snap["bad"].get("rules") or {}), False,
       "C2/坏 rules 键归一化丢弃")
    s = RC.new_session(1, "t", JCFG, bcfg=BCFG_T, chcfg=bad, challenge="bad")
    eq((s.get("deckDef") or {}).get("id"), "normal", "C2/坏牌组回落 normal")
    eq(s.get("stakeId"), "white", "C2/坏赌注回落 white")
    eq(s.get("jokers"), [], "C2/坏起始小丑忽略")
    eq(s.get("consumables"), [], "C2/坏起始消耗品忽略")
    eq(s.get("vouchers"), [], "C2/坏起始信物忽略")
    eq(s.get("hands"), RC.effective_hands(s, JCFG), "C2/坏挑战仍能开局")
    eq(RC.challenge_force_boss(s), "no_such_boss", "C2/坏 force_boss 原样保留")
    eq(RC._pick_boss(dict(s, seed=1, ante=1, blindIndex=1)) in BOSS_IDS, True,
       "C2/坏 force_boss 不生效（_pick_boss 忽略未知 id）")
    eq(RC.joker_pool_left(s, JCFG) >= 0, True, "C2/坏 ban 列表不炸池查询")
    s["phase"], s["money"] = "shop", 100
    RC._open_shop(s, JCFG)          # 坏 ban 列表不应阻断开店
    rec("C2/坏 ban 列表不影响开店", s.get("phase") == "shop")
    rows = RC.challenge_defs(CHCFG)
    eq(len(rows), 21, "C2/正常文件仍 21 行")


def t_c2_ui():
    """前端静态检查：21 行挑战弹层复用滚动容器、新幻灵效果进目标/盲注清单、
    挑战摘要覆盖 C2 新规则键。"""
    src = open(os.path.join(ROOT, "js", "rogue.js"), encoding="utf-8").read()
    rec("C2/ui Aura 进目标类清单",
        "apply_edition" in src and "RG_TARGET_FX" in src)
    rec("C2/ui 造牌/改点数进盲注清单",
        "random_enhanced" in src and "rank_random" in src
        and "RG_BLIND_FX" in src)
    rec("C2/ui 挑战摘要覆盖新规则键",
        all(k in src for k in ("no_hand_money", "no_shop_jokers",
                               "card_enh", "face_down_chance",
                               "joker_lock_ante", "ban_bosses")))
    rec("C2/ui 挑战弹层仍用 2 列网格渲染全列表",
        ".rg2-deckgrid" in open(os.path.join(ROOT, "index.html"),
                                encoding="utf-8").read()
        and "rg2-deckgrid" in src)
    html = open(os.path.join(ROOT, "index.html"), encoding="utf-8").read()
    rec("C2/ui 弹层内容超高时内部滚动（21 行不溢出）",
        ".rg-modal-card{" in html and "overflow-y:auto" in html
        and "max-height:calc(100dvh - 32px)" in html)
    rec("C2/ui 挑战列表按文件行序渲染（不重排）",
        "RG.challenges=(!err&&d&&d.challenges" in src)


# ==================== CC 危机合约（2026-11-17） ====================

def mk_cc(cc, hand=None, jokers=(), seed=12345, jcfg=None, kcfg=None,
          dcfg=None, deck=None, vcfg=None, scfg=None, stake=None, pcfg=None,
          tcfg=None, ecfg=None, **over):
    """带危机合约的受控会话（CC 组）：new_session(kcfg=…, cc=…) 真开局
    （快照/起始注入/全部挂点生效），再按 mk 口径接管手牌/牌堆/槽位做黄金向量。
    over 默认补 blindReq=10**9 隔离（同 mk 纪律）。其余开局参数（牌组/赌注/
    信物/包池）照 mk_ch 口径透传。"""
    s = RC.new_session(seed, "t", jcfg if jcfg is not None else CFG,
                       bcfg=None, ccfg=None, ecfg=ecfg, pool=None,
                       dcfg=dcfg, deck=deck, vcfg=vcfg, scfg=scfg, stake=stake,
                       pcfg=pcfg, tcfg=tcfg,
                       kcfg=kcfg if kcfg is not None else KCFG, cc=cc)
    s["hand"] = [dict(c) for c in (hand if hand is not None else [C(7, 0)])]
    s["deck"] = []
    js = []
    for n, j in enumerate(jokers, 1):
        if isinstance(j, str):
            g_n = len((jcfg or CFG).get(j, {}).get("growth") or [])
            js.append({"uid": n, "id": j, "g": [0] * g_n})
        else:
            d = dict(j)
            d.setdefault("uid", n)
            js.append(d)
    s["jokers"] = js
    s["jokerSeq"] = len(js) + 1
    over.setdefault("blindReq", 10 ** 9)
    for k, v in over.items():
        s[k] = v
    for n, c in enumerate(s.get("extraCards") or [], 1):
        c["cid"] = "x:%d" % n
    return s


def mk_syn_cc(debuffs=(), buffs=(), sid="syncc"):
    """合成 CC 定义（挂点/扩展性测试用）：raw 整包形状，走真实数据同一条词表。
    行元素 = (id, effect, param, 点数/花费) 元组，kind 由归属列表决定。"""
    dd = [{"id": i, "name": n, "desc": "测试", "icon": "▼", "axis": a,
           "category": c, "points": p, "effect": e, "param": dict(pr or {})}
          for (i, n, a, c, p, e, pr) in debuffs]
    bb = [{"id": i, "name": n, "desc": "测试", "icon": "▲", "axis": a,
           "category": c, "cost": p, "effect": e, "param": dict(pr or {})}
          for (i, n, a, c, p, e, pr) in buffs]
    return {"meta": {"limits": {"debuffs": 3, "buffs": 2}},
            "debuffs": dd, "buffs": bb}


def _need_cc():
    if not KCFG or not KCFG.get("debuffs") or not KCFG.get("buffs"):
        skip("危机合约组", "data/rogue_cc.json 尚未产出")
        return True
    return False


def t_cc_file():
    """数据表（data/rogue_cc.json）：26 debuff + 22 buff（CC1 + CC2 + CC3 替换 5 条，行数不变）
    行序锁死、展示字段齐、effect 全在引擎词表内、点数与拍板表逐条一致、
    axis/category 非空、同轴反向对的价格纪律（直接反向对必须 buff 花费 ≥
    debuff 收益 + 同轴互斥；CC2 例外见下方 white-list 注释）。"""
    if _need_cc():
        return
    rec("cc 文件可读", True)
    eq([d.get("id") for d in KCFG.get("debuffs") or []], CC_DEBUFF_IDS,
       "cc debuffs 26 行 ID 与顺序")
    eq([b.get("id") for b in KCFG.get("buffs") or []], CC_BUFF_IDS,
       "cc buffs 22 行 ID 与顺序")
    pts = {"cc_blind_small_zero": 1, "cc_money_zero": 1, "cc_discard_down": 2,
           "cc_hand_down": 2, "cc_shop_up": 2, "cc_boss_up": 3,
           "cc_hand_play_down": 4, "cc_joker_slot_down": 4, "cc_bias_tax": 3,
           "cc_pair_tax": 2, "cc_flush_tax": 2,
           "cc_cons_slot_down": 2, "cc_reroll_up": 1, "cc_interest_down": 1,
           "cc_reward_down": 1, "cc_pack_up25": 1, "cc_cons_up40": 1,
           "cc_fd_start": 1, "cc_blind_tax": 2, "cc_stone5": 3,
           "cc_straight_tax": 2, "cc_full_house_tax": 2, "cc_trips_tax": 2,
           "cc_hands_down2": 7, "cc_boss_up30": 6, "cc_pack_clear": 4}
    cost = {"cc_start_money": 3, "cc_interest_up": 2, "cc_love_all": 2,
            "cc_discard_up": 3, "cc_hand_up": 3, "cc_random_common": 5,
            "cc_consumable_slot": 3, "cc_joker_slot_up": 4, "cc_specialty": 4,
            "cc_start_cons": 2, "cc_pack_choose": 3, "cc_reroll_down": 2,
            "cc_shop_down": 2, "cc_boss_money": 4, "cc_ante_money": 3,
            "cc_skip_money": 3, "cc_use_rebate": 2,
            "cc_type_reward": 3, "cc_streak_money": 3, "cc_uncommon_joker": 7,
            "cc_start_steel": 4, "cc_pack_refresh": 4}
    seen = set()
    for d in KCFG.get("debuffs") or []:
        cid = d.get("id")
        rec("cc/%s 展示字段齐（name/desc/icon/axis/category）" % cid,
            bool(d.get("name")) and bool(d.get("desc")) and bool(d.get("icon"))
            and bool(d.get("axis")) and bool(d.get("category")))
        rec("cc/%s points 是正整数且与拍板表一致" % cid,
            isinstance(d.get("points"), int) and d["points"] > 0
            and pts.get(cid) == d["points"], repr(d.get("points")))
        rec("cc/%s effect 在引擎词表内" % cid, d.get("effect") in CC_EFFECT_VOCAB,
            repr(d.get("effect")))
        rec("cc/%s param 是 dict" % cid, isinstance(d.get("param"), dict))
        rec("cc/%s id 不重复" % cid, cid not in seen)
        seen.add(cid)
    for b in KCFG.get("buffs") or []:
        bid = b.get("id")
        rec("cc/%s 展示字段齐（name/desc/icon/axis/category）" % bid,
            bool(b.get("name")) and bool(b.get("desc")) and bool(b.get("icon"))
            and bool(b.get("axis")) and bool(b.get("category")))
        rec("cc/%s cost 是正整数且与拍板表一致" % bid,
            isinstance(b.get("cost"), int) and b["cost"] > 0
            and cost.get(bid) == b["cost"], repr(b.get("cost")))
        rec("cc/%s effect 在引擎词表内" % bid, b.get("effect") in CC_EFFECT_VOCAB,
            repr(b.get("effect")))
        rec("cc/%s param 是 dict" % bid, isinstance(b.get("param"), dict))
        rec("cc/%s id 不重复" % bid, bid not in seen)
        seen.add(bid)
    # meta 数量上限与引擎常量一致
    limits = (KCFG.get("meta") or {}).get("limits") or {}
    eq(limits.get("debuffs"), RC.CC_DEBUFF_MAX, "cc meta.limits.debuffs = 3")
    eq(limits.get("buffs"), RC.CC_BUFF_MAX, "cc meta.limits.buffs = 2")
    # 直接反向对（同轴互斥已挡套利；这里校验成对存在的轴与 kind 互异）
    ndefs = RC.cc_defs(KCFG)
    for a, b in (("cc_discard_down", "cc_discard_up"),
                 ("cc_hand_down", "cc_hand_up"),
                 ("cc_joker_slot_down", "cc_joker_slot_up"),
                 ("cc_reroll_up", "cc_reroll_down"),
                 ("cc_shop_up", "cc_shop_down"),
                 ("cc_money_zero", "cc_start_money"),
                 ("cc_stone5", "cc_start_steel"),
                 ("cc_boss_up", "cc_boss_money"),
                 ("cc_pack_clear", "cc_pack_refresh")):
        rec("cc 反向对 %s/%s 同轴且互斥" % (a, b),
            ndefs[a]["axis"] == ndefs[b]["axis"]
            and ndefs[a]["kind"] != ndefs[b]["kind"])
    # 合法性抽查：正常组合必须过（点数不透支 + 无同轴 + 无同类）
    eq(RC.cc_check({"debuffs": ["cc_shop_up", "cc_boss_up", "cc_hand_play_down"],
                    "buffs": ["cc_interest_up", "cc_specialty"],
                    "specialty": "pair"}, KCFG), "",
       "cc_check 合法组合（9 点买 6 点）放行")
    eq(RC.cc_check({"debuffs": ["cc_bias_tax", "cc_shop_up", "cc_boss_up"],
                    "buffs": ["cc_specialty"], "specialty": "flush"}, KCFG), "",
       "cc_check 偏科税+专精 合法组合放行")


def t_cc_parse():
    """cc_defs 归一化：坏行忽略（无 id/effect、点数坏值/≤0）、kind 由来源列表
    决定、快照字段齐；没打合约/旧会话 cc_sum/cc_flag/cc_selected 全 0/False
    （零漂移兜底）。"""
    cfg = {
        "meta": {"limits": {"debuffs": 3, "buffs": 2}},
        "debuffs": [
            {"id": "ok", "name": "好的", "desc": "", "icon": "▼", "axis": "money",
             "category": "economy", "points": 2, "effect": "money_start",
             "param": {"n": -4}},
            {"id": "bad0", "name": "零点", "points": 0, "effect": "mod", "param": {}},
            {"id": "badp", "name": "坏点数", "points": "x", "effect": "mod", "param": {}},
            {"id": "bade", "name": "无效果", "points": 1},
            "not-a-dict",
        ],
        "buffs": [
            {"id": "okb", "name": "好buff", "desc": "", "icon": "▲", "axis": "shop",
             "category": "shop", "cost": 1, "effect": "reroll_free", "param": {"n": 1}},
            {"id": "badc", "name": "坏花费", "cost": None, "effect": "mod", "param": {}},
        ],
    }
    defs = RC.cc_defs(cfg)
    eq(sorted(defs), ["ok", "okb"], "cc_defs 坏行忽略只留两条")
    eq(defs["ok"]["kind"], "debuff", "cc_defs kind 由来源列表决定")
    eq(defs["ok"]["points"], 2, "cc_defs debuff 记 points")
    eq(defs["ok"]["cost"], 0, "cc_defs debuff cost = 0")
    eq(defs["okb"]["kind"], "buff", "cc_defs buff kind")
    eq(defs["okb"]["cost"], 1, "cc_defs buff 记 cost")
    eq(defs["okb"]["points"], 0, "cc_defs buff points = 0")
    # 旧会话（无 cc* 字段）零漂移
    s = mk([C(7, 0), C(7, 1)])
    eq(RC.cc_selected(s), False, "旧会话 cc_selected False")
    eq(RC.cc_sum(s, "mod", "discards"), 0, "旧会话 cc_sum 0")
    eq(RC.cc_flag(s, "hand_type_money"), False, "旧会话 cc_flag False")
    eq(RC.cc_risk(s), 0, "旧会话 cc_risk 0")
    eq(RC.cc_specialty(s), "", "旧会话 cc_specialty 空")
    eq(RC.cc_blind_reward(s, 0), None, "旧会话 cc_blind_reward None")
    eq(RC.cc_hand_taxes(s, "pair"), [], "旧会话无牌型税")
    eq(RC.cc_first_type_money(s, "pair"), 0, "旧会话无博爱钱")
    # 打了合约的会话快照与求值
    k = mk_syn_cc(debuffs=[("d1", "甲", "money", "economy", 2, "money_start", {"n": -4}),
                           ("d2", "乙", "handtype", "handtype", 3,
                            "hand_type_mult", {"mode": "not_specialty", "pct": 90})],
                  buffs=[("b1", "丙", "shop", "shop", 1, "reroll_free", {"n": 1})])
    s2 = mk_cc({"debuffs": ["d1", "d2"], "buffs": ["b1"], "specialty": ""},
               kcfg=k)
    eq(RC.cc_selected(s2), True, "合约会话 cc_selected True")
    eq(s2["ccDebuffs"], ["d1", "d2"], "快照 ccDebuffs 开局定格")
    eq(s2["ccBuffs"], ["b1"], "快照 ccBuffs 开局定格")
    eq(RC.cc_risk(s2), 5, "风险等级 = sum(debuff.points) = 5")
    eq(RC.cc_sum(s2, "money_start", "n"), -4, "cc_sum money_start")
    eq(RC.cc_sum(s2, "mod", "discards"), 0, "cc_sum 未命中 effect = 0")
    eq(RC.cc_flag(s2, "reroll_free"), True, "cc_flag 命中")
    eq(RC.cc_specialty(s2), "", "未选专精 = 空（kind 兜底）")
    # 未知 id / kind 混用静默兜底（服务端 400 挡住，引擎不白配）
    s3 = mk_cc({"debuffs": ["nope", "b1"], "buffs": ["d1", "zzz"]}, kcfg=k)
    eq(s3["ccDebuffs"], [], "未知/混用 id 引擎兜底剔除")
    eq(s3["ccBuffs"], [], "同上")


def t_cc_validate():
    """cc_check 全规则：未知 id / kind 混用 / 超数量 / 点数透支 / 同轴反向 /
    同类重复 / requires_buff 依赖 / 专精牌型 / start_joker 槽位 / 挑战局禁选 /
    空选择放行。"""
    if _need_cc():
        return
    K = KCFG
    eq(RC.cc_check(None, K), "", "空选择（None）放行")
    eq(RC.cc_check({"debuffs": [], "buffs": []}, K), "", "空选择放行")
    rec("未知 id 拒", "未知合约" in str(RC.cc_check(
        {"debuffs": ["cc_nope"], "buffs": []}, K)))
    rec("debuff 列表混入 buff id 拒", "未知合约" in str(RC.cc_check(
        {"debuffs": ["cc_start_money"], "buffs": []}, K)))
    rec("超 3 条 debuff 拒", "最多选 3 条" in str(RC.cc_check(
        {"debuffs": ["cc_money_zero", "cc_blind_small_zero", "cc_boss_up",
                     "cc_shop_up"], "buffs": []}, K)))
    rec("超 2 条 buff 拒", "最多选 2 条" in str(RC.cc_check(
        {"debuffs": ["cc_shop_up", "cc_boss_up", "cc_hand_play_down"],
         "buffs": ["cc_interest_up", "cc_discard_up", "cc_hand_up"]}, K)))
    rec("点数透支拒", "合约点不够" in str(RC.cc_check(
        {"debuffs": ["cc_discard_down"], "buffs": ["cc_specialty"],
         "specialty": "pair"}, K)))
    rec("点数刚好放行（9 点买 2 点）", RC.cc_check(
        {"debuffs": ["cc_shop_up", "cc_boss_up", "cc_hand_play_down"],
         "buffs": ["cc_interest_up"], "specialty": ""}, K) == "")
    rec("同轴反向拒（弃牌轴）", "同轴冲突" in str(RC.cc_check(
        {"debuffs": ["cc_discard_down"], "buffs": ["cc_discard_up"]}, K)))
    rec("同轴反向拒（小丑槽轴）", "同轴冲突" in str(RC.cc_check(
        {"debuffs": ["cc_joker_slot_down"], "buffs": ["cc_joker_slot_up"]}, K)))
    rec("同类重复拒（debuff 内）", "同类冲突" in str(RC.cc_check(
        {"debuffs": ["cc_hand_down", "cc_discard_down"], "buffs": []}, K)))
    rec("同类重复拒（debuff×buff 跨列）", "同类冲突" in str(RC.cc_check(
        {"debuffs": ["cc_blind_small_zero"], "buffs": ["cc_interest_up"]}, K)))
    rec("挑战局禁选 CC", "挑战局不能选危机合约" in str(RC.cc_check(
        {"debuffs": ["cc_discard_down"], "buffs": []}, K, challenge="cruelty")))
    rec("偏科税缺专精拒", "专精" in str(RC.cc_check(
        {"debuffs": ["cc_bias_tax"], "buffs": []}, K)))
    rec("偏科税+专精放行（点数够时）", RC.cc_check(
        {"debuffs": ["cc_bias_tax", "cc_shop_up", "cc_boss_up"],
         "buffs": ["cc_specialty"], "specialty": "pair"}, K) == "")
    rec("专精缺牌型拒", "专精需要先选" in str(RC.cc_check(
        {"debuffs": ["cc_shop_up", "cc_boss_up", "cc_hand_play_down"],
         "buffs": ["cc_specialty"], "specialty": ""}, K)))
    rec("专精牌型非法拒（高牌不在基础 8 型）", "专精需要先选" in str(RC.cc_check(
        {"debuffs": ["cc_shop_up", "cc_boss_up", "cc_hand_play_down"],
         "buffs": ["cc_specialty"], "specialty": "high_card"}, K)))
    rec("随机小丑无槽拒（slot_base=0）", "放不下随机小丑" in str(RC.cc_check(
        {"debuffs": ["cc_boss_up"], "buffs": ["cc_random_common"]},
        K, slot_base=0)))
    rec("随机小丑有槽放行", RC.cc_check(
        {"debuffs": ["cc_boss_up", "cc_shop_up"], "buffs": ["cc_random_common"]},
        K, slot_base=4) == "")
    # 结构冲突先于经济报错（玩家先修组合再谈预算）
    rec("同轴冲突优先于点数报错", "同轴冲突" in str(RC.cc_check(
        {"debuffs": ["cc_discard_down"], "buffs": ["cc_discard_up"]}, K)))
    # meta.limits 可覆盖引擎常量
    k2 = mk_syn_cc(debuffs=[("d1", "甲", "money", "economy", 2, "money_start", {"n": -4}),
                            ("d2", "乙", "shop", "shop", 2, "shop_price_pct", {"pct": 20})],
                   buffs=[("b1", "丙", "shop", "shop", 1, "reroll_free", {})])
    k2["meta"]["limits"] = {"debuffs": 1, "buffs": 1}
    rec("meta.limits 覆盖数量上限", "最多选 1 条" in str(RC.cc_check(
        {"debuffs": ["d1", "d2"], "buffs": []}, k2)))


def t_cc_specialty():
    """专精：开局指定基础牌型 +1 级（步长走星球卡，与商店升级同源）；非法牌型
    兜底为无专精；偏科税对非专精牌型 ×0.9、专精牌型不收税。"""
    if _need_cc():
        return
    s = RC.new_session(12345, "t", {}, kcfg=KCFG,
                       cc={"debuffs": [], "buffs": ["cc_specialty"],
                           "specialty": "pair"})
    eq(s["ccSpecialty"], "pair", "快照 ccSpecialty 定格")
    eq(s["handLevelNums"]["pair"], 2, "专精开局 pair +1 级（等级号）")
    eq((s["handLevels"]["pair"]["chips"], s["handLevels"]["pair"]["mult"]),
       (20, 3), "专精开局 pair 20×3（无星球配置步长 +10/+1）")
    eq(s["handLevelNums"]["flush"], 1, "其他牌型不受影响")
    # 非法专精兜底（服务端 400 挡，引擎不白配）
    s2 = RC.new_session(12345, "t", {}, kcfg=KCFG,
                        cc={"debuffs": [], "buffs": ["cc_specialty"],
                            "specialty": "high_card"})
    eq(s2["ccSpecialty"], "", "非法专精（高牌）引擎兜底清空")
    eq(s2["handLevelNums"]["pair"], 1, "非法专精不升级")
    # 偏科税：非专精牌型 ×0.9，专精牌型不收税（黄金向量，全整数向下取整）
    k = mk_syn_cc(debuffs=[("tax", "偏科", "handtype", "handtype", 3,
                            "hand_type_mult",
                            {"mode": "not_specialty", "pct": 90})],
                  buffs=[("sp", "专精", "specialty", "specialty", 4,
                          "start_hand_level", {"levels": 1})])
    s3 = mk_cc({"debuffs": ["tax"], "buffs": ["sp"], "specialty": "flush"},
               hand=[C(7, 0), C(7, 1)], kcfg=k)
    res = RC.play_hand(s3, {}, [0, 1])
    eq(res["handType"], "pair", "偏科税：打对子")
    eq(res["score"], 43, "偏科税对子 48 × 0.9 = 43（48×9000//10000）")
    rec("breakdown 带 cc 税事件",
        any(ev.get("kind") == "cc" and ev.get("ref") == "tax"
            for ev in res["breakdown"]),
        repr([ev for ev in res["breakdown"] if ev.get("kind") == "cc"]))
    # 专精牌型（flush）本手不收税：5 张同花（2-3-4-5-7，避免凑成同花顺）。
    # 专精开局已把 flush +1 级（35→45 / 4→5），黄金值按升级后算。
    s4 = mk_cc({"debuffs": ["tax"], "buffs": ["sp"], "specialty": "flush"},
               hand=[C(2, 1), C(3, 1), C(4, 1), C(5, 1), C(7, 1)], kcfg=k)
    res4 = RC.play_hand(s4, {}, [0, 1, 2, 3, 4])
    eq(res4["handType"], "flush", "偏科税：打同花（专精牌型）")
    eq(res4["score"], 330, "专精同花 (45+21)×5 = 330，不收税")


def t_cc_taxes():
    """对子税 / 同花税：命中牌型 ×0.85（黄金向量）；其他牌型不收税。"""
    if _need_cc():
        return
    s = mk_cc({"debuffs": ["cc_pair_tax"], "buffs": [], "specialty": ""},
              hand=[C(7, 0), C(7, 1)])
    res = RC.play_hand(s, {}, [0, 1])
    eq(res["handType"], "pair", "对子税：打对子")
    eq(res["score"], 40, "对子税 48 × 0.85 = 40（48×8500//10000）")
    s2 = mk_cc({"debuffs": ["cc_flush_tax"], "buffs": [], "specialty": ""},
               hand=[C(2, 1), C(3, 1), C(4, 1), C(5, 1), C(7, 1)])
    res2 = RC.play_hand(s2, {}, [0, 1, 2, 3, 4])
    eq(res2["handType"], "flush", "同花税：打同花")
    eq(res2["score"], 190, "同花税 224 × 0.85 = 190（224×8500//10000）")
    # 非命中牌型不收税：对子税下打高牌原分
    s3 = mk_cc({"debuffs": ["cc_pair_tax"], "buffs": [], "specialty": ""},
               hand=[C(3, 0), C(9, 1)])
    res3 = RC.play_hand(s3, {}, [0, 1])
    eq(res3["handType"], "high_card", "对子税：打高牌")
    eq(res3["score"], 14, "高牌只计最大单张 (5+9)×1 = 14，不收税")


def t_cc_love_all():
    """博爱：每种牌型首次打出 +$3，重复牌型不再给；ccLovePaid 去重持久。"""
    if _need_cc():
        return
    s = mk_cc({"debuffs": ["cc_shop_up"], "buffs": ["cc_love_all"],
               "specialty": ""},
              hand=[C(7, 0), C(7, 1), C(2, 0), C(3, 1), C(5, 2), C(9, 3)],
              money=10)
    r1 = RC.play_hand(s, {}, [0, 1])               # 对子（7♠7♥）
    eq(r1["handType"], "pair", "博爱：第一手对子")
    eq(s["money"], 13, "博爱首打对子 +$3")
    r2 = RC.play_hand(s, {}, [0, 1])               # 高牌（2♣3♥）
    eq(r2["handType"], "high_card", "博爱：第二手高牌")
    eq(s["money"], 16, "博爱首打高牌 +$3")
    r3 = RC.play_hand(s, {}, [0, 1])               # 高牌（5♣9♦）重复牌型
    eq(r3["handType"], "high_card", "博爱：第三手还是高牌")
    eq(s["money"], 16, "博爱重复牌型不再给钱")
    eq(s["ccLovePaid"], ["pair", "high_card"], "ccLovePaid 去重持久")


def t_cc_random_common():
    """路人小丑：开局从本局池随机注入 1 张 Common（占正常槽位、进 jokerSeen）；
    槽满即停不报错；池空静默兜底。"""
    if _need_cc():
        return
    s = RC.new_session(12345, "t", CFG, kcfg=KCFG,
                       cc={"debuffs": [], "buffs": ["cc_random_common"]})
    eq(len(s["jokers"]), 1, "开局注入 1 张小丑")
    jd = CFG.get(s["jokers"][0]["id"], {})
    eq(RC._rarity_of(jd), "common", "注入的是 Common 档")
    rec("注入的小丑记入 jokerSeen（无放回口径）",
        s["jokers"][0]["id"] in (s.get("jokerSeen") or []))
    # 槽满即停：预填满 5 槽再手动触发起始注入
    s2 = mk_cc({"debuffs": [], "buffs": ["cc_random_common"]},
               jokers=["joker4", "joker5", "mult10", "cav", "cav2"])
    s2["ccDefs"] = RC.cc_defs(KCFG)
    s2["ccBuffs"] = ["cc_random_common"]
    RC._cc_start_inject(s2, CFG)
    eq(len(s2["jokers"]), 5, "槽满注入即停，不硬塞不报错")
    # 池空（空 jcfg）静默兜底
    s3 = RC.new_session(12345, "t", {}, kcfg=KCFG,
                        cc={"debuffs": [], "buffs": ["cc_random_common"]})
    eq(s3["jokers"], [], "空池静默兜底（不报错不塞垃圾）")


def t_cc3_start_money():
    """启动资金（CC3，替换免费重掷）：开局现金 +$6，直接进本局钱包。"""
    if _need_cc():
        return
    s = RC.new_session(12345, "t", {}, kcfg=KCFG,
                       cc={"debuffs": [], "buffs": ["cc_start_money"],
                           "specialty": ""})
    eq(s["money"], RC.START_MONEY + 6, "开局现金 4 + 6 = $10")
    eq(s["ccBuffs"], ["cc_start_money"], "buff 快照正确")
    s0 = RC.new_session(12345, "t", {}, kcfg=KCFG, cc=None)
    eq(s0["money"], RC.START_MONEY, "无合约零漂移")


def t_cc_pack_reroll():
    """CC pack_reroll：refresh 重掷刷新未售出包位、已售出保持空；
    none（空架）本局商店完全不上架补充包，重掷也不补。"""
    if _need_cc() or _need_cons("CC pack_reroll"):
        return
    s = mk_cc({"debuffs": [], "buffs": ["cc_pack_refresh"], "specialty": ""},
              pcfg=PCFG)
    force_shop(s, JCFG)
    s["money"] = 100
    s["shopPacks"][1] = {"key": "__old__", "items": [{"cid": "__old__"}]}
    RC.shop_action(s, JCFG, "buy_pack", 0)
    RC.shop_action(s, JCFG, "reroll")
    eq(s["shopPacks"][0], {"key": "", "items": []},
       "CC refresh：已售出的包位保持空")
    rec("CC refresh：未售出的包位被刷新",
        s["shopPacks"][1].get("key") != "__old__",
        repr(s["shopPacks"][1]))
    s2 = mk_cc({"debuffs": ["cc_pack_clear"], "buffs": [], "specialty": ""},
               pcfg=PCFG)
    force_shop(s2, JCFG)
    s2["money"] = 100
    eq(s2["shopPacks"], [], "CC 空架：开店就没有包位")
    RC.shop_action(s2, JCFG, "reroll")
    eq(s2["shopPacks"], [], "CC 空架：重掷后仍然没有包位")
    try:
        RC.shop_action(s2, JCFG, "buy_pack", 0)
        rec("CC 空架：买包被拒绝", False, "本应 ValueError")
    except ValueError as e:
        rec("CC 空架：买包被拒绝", "本店没有补充包" in str(e), str(e))


def t_cc_shop_price():
    """商店加价：购入价 +20%（与赌注 shop_price_pct 加算后同乘一次）；卖价不吃
    加价；重掷价不受影响。"""
    if _need_cc():
        return
    s = mk_cc({"debuffs": ["cc_shop_up"], "buffs": [], "specialty": ""})
    eq(RC.discounted_cost(s, 10), 12, "商店加价 10 → 12（×120//100）")
    eq(RC.discounted_cost(s, 5), 6, "商店加价 5 → 6")
    eq(RC.sell_value_for(s, {"cost": 10}), 5, "卖价不吃加价（10//2 = 5）")
    eq(RC.reroll_base_cost(s), RC.REROLL_BASE, "重掷起价不受加价影响")
    # 与赌注加价同乘一次（合成赌注 shop_price_pct 30 + 合约 20 = 加算后一次乘）
    syn = {"synth": {"id": "synth", "num": 8, "name": "合成", "desc": "",
                     "effect": "stake_mods", "param": {"shop_price_pct": 30},
                     "color": "#FF00FF"}}
    s3 = mk_cc({"debuffs": ["cc_shop_up"], "buffs": [], "specialty": ""},
               scfg=syn, stake="synth")
    eq(RC.discounted_cost(s3, 100), 150,
       "赌注 30% + 合约 20% 加算后同乘一次（100 → 150）")


def t_cc_boss_up():
    """Boss 加压：Boss 关目标分 ×1.15（全整数 //），小盲/大盲不受影响；
    与赌注 blind_scale 累积相乘。"""
    if _need_cc():
        return
    s = mk_cc({"debuffs": ["cc_boss_up"], "buffs": [], "specialty": ""})
    eq(RC.stake_blind_req(s, 1, 0), 240, "Ante1 小盲 300×0.8 不加压")
    eq(RC.stake_blind_req(s, 1, 2), 552, "Ante1 Boss 480×1.15 = 552")
    s2 = mk([C(7, 0)])
    eq(RC.stake_blind_req(s2, 1, 2), 480, "无合约 Boss 480（零漂移对照）")
    syn = {"synth": {"id": "synth", "num": 8, "name": "合成", "desc": "",
                     "effect": "stake_mods",
                     "param": {"blind_scale": {"1": [2, 1]}},
                     "color": "#FF00FF"}}
    s3 = mk_cc({"debuffs": ["cc_boss_up"], "buffs": [], "specialty": ""},
               scfg=syn, stake="synth")
    eq(RC.stake_blind_req(s3, 1, 2), 1104,
       "赌注 ×2 与合约 ×1.15 累积相乘（480×2×1.15）")


def t_cc_blind_reward():
    """小盲无奖励：过关奖励 base 覆盖为 0（小盲），大盲/Boss 不受影响；
    利息与剩手钱不受影响。"""
    if _need_cc():
        return
    s = mk_cc({"debuffs": ["cc_blind_small_zero"], "buffs": [], "specialty": ""},
              money=20, blindNo=0)
    g = RC._payout(s, {})
    eq(g["base"], 0, "小盲过关奖励 0（合约覆盖）")
    eq(g["interest"], 4, "利息照常（20//5 = 4）")
    eq(g["hands"], 4, "剩手钱照常")
    s2 = mk_cc({"debuffs": ["cc_blind_small_zero"], "buffs": [], "specialty": ""},
               money=20, blindNo=1)
    eq(RC._payout(s2, {})["base"], 4, "大盲过关奖励 $4 不受影响")
    s3 = mk([C(7, 0)], blindNo=0, money=20)
    eq(RC._payout(s3, {})["base"], 3, "无合约小盲 $3（零漂移对照）")


def t_cc_money_start():
    """手头紧：开局 $0（money_start -4）；无合约开局 $4。"""
    if _need_cc():
        return
    s = RC.new_session(12345, "t", {}, kcfg=KCFG,
                       cc={"debuffs": ["cc_money_zero"], "buffs": [],
                           "specialty": ""})
    eq(s["money"], 0, "手头紧开局 $0")
    s2 = RC.new_session(12345, "t", {}, kcfg=KCFG, cc=None)
    eq(s2["money"], 4, "无合约开局 $4（零漂移）")


def t_cc_mods():
    """mod 加算链：hands/discards/hand_size/joker_slots/consumable_slots 全挂点，
    与牌组/赌注/挑战同一条加算链（同键相加、互相抵消）。"""
    if _need_cc():
        return
    s = RC.new_session(12345, "t", {}, kcfg=KCFG,
                       cc={"debuffs": ["cc_hand_play_down"], "buffs": [],
                           "specialty": ""})
    eq(s["hands"], 3, "少一次出牌：每关 3 手")
    s2 = RC.new_session(12345, "t", {}, kcfg=KCFG,
                        cc={"debuffs": ["cc_discard_down"], "buffs": [],
                            "specialty": ""})
    eq(s2["discards"], 2, "少一次弃牌：每关 2 次")
    s3 = RC.new_session(12345, "t", {}, kcfg=KCFG,
                        cc={"debuffs": ["cc_joker_slot_down"], "buffs": [],
                            "specialty": ""})
    eq(RC.effective_joker_slots(s3), 4, "尺寸紧凑：4 槽")
    eq(RC._can_add_joker(s3), True, "0 持有时仍可加（base 4）")
    s4 = RC.new_session(12345, "t", {}, kcfg=KCFG,
                        cc={"debuffs": [], "buffs": ["cc_hand_up"],
                            "specialty": ""})
    eq(RC.effective_hand_size(s4, {}), 9, "手牌 +1：起手 9 张")
    s5 = RC.new_session(12345, "t", {}, kcfg=KCFG,
                        cc={"debuffs": [], "buffs": ["cc_consumable_slot"],
                            "specialty": ""})
    eq(RC.effective_consumable_slots(s5), 3, "多一格：消耗品槽 3")
    # 同键相加互相抵消（引擎加算链；同轴组合由服务端 400 挡，这里只验算术）
    s6 = RC.new_session(12345, "t", {}, kcfg=KCFG,
                        cc={"debuffs": ["cc_joker_slot_down"],
                            "buffs": ["cc_joker_slot_up"], "specialty": ""})
    eq(RC.effective_joker_slots(s6), 5, "-1/+1 同键相加 = 5（加算链算术）")


def t_cc_interest():
    """利息上限 +2：interest_cap 加算（晚于赌注/挑战 min 覆盖生效），
    _payout 利息吃到新上限。"""
    if _need_cc():
        return
    s = mk_cc({"debuffs": ["cc_shop_up"], "buffs": ["cc_interest_up"],
               "specialty": ""}, money=60, blindNo=0)
    eq(RC.interest_cap_of(s), 7, "利息上限 $5 → $7")
    g = RC._payout(s, {})
    eq(g["interest"], 7, "利息按新上限封顶（60//5 = 12 → 7）")
    s2 = mk([C(7, 0)], money=60, blindNo=0)
    eq(RC.interest_cap_of(s2), 5, "无合约利息上限 $5（零漂移对照）")


def t_cc_challenge_ban():
    """挑战局 + CC：路由层 400（引擎侧组合校验不经过 cc_check 的静默兜底不动）。"""
    if _need_cc():
        return
    _write_gate_state("ccb1", _sticker_ids()[:40])
    h = _FakeHandler()
    RG.rogue_new(h, {"pass": "ccb1", "sig": sign("ccb1"),
                     "challenge": "cruelty",
                     "cc": {"debuffs": ["cc_discard_down"], "buffs": [],
                            "specialty": ""}})
    eq(h.code, 400, "挑战局带 CC 400")
    rec("文案说明挑战局禁选",
        "挑战局不能选危机合约" in str((h.body or {}).get("error")),
        repr(h.body))
    # 挑战局不带 CC 照常
    h2 = _FakeHandler()
    RG.rogue_new(h2, {"pass": "ccb1", "sig": sign("ccb1"), "challenge": "cruelty"})
    eq(h2.code, 200, "挑战局不带 CC 照常开局")
    eq(((h2.body or {}).get("state") or {}).get("cc"), None, "state.cc = None")


def t_cc_route():
    """路由层：/api/rogue/cc 列表、/api/rogue/new 带 cc（state.cc 快照下发）、
    非法组合 400 全家族、缺省零漂移。"""
    if _need_cc():
        return
    # 列表路由（公开只读）
    h = _FakeHandler()
    RG.rogue_cc(h, {})
    eq(h.code, 200, "route /api/rogue/cc 200")
    rows = h.body or {}
    eq([d.get("id") for d in rows.get("debuffs") or []], CC_DEBUFF_IDS,
       "route 列表 debuffs 按文件行序")
    eq([b.get("id") for b in rows.get("buffs") or []], CC_BUFF_IDS,
       "route 列表 buffs 按文件行序")
    rec("route 列表行带展示与点数字段（含 kind 标注）",
        all(d.get("name") and d.get("icon") and d.get("points")
            and d.get("kind") == "debuff"
            for d in rows.get("debuffs") or [])
        and all(b.get("name") and b.get("cost") and b.get("kind") == "buff"
                for b in rows.get("buffs") or []))
    # 正常开局：state.cc 快照 + money/mod 生效
    _write_gate_state("ccr1", _sticker_ids()[:40])
    h2 = _FakeHandler()
    RG.rogue_new(h2, {"pass": "ccr1", "sig": sign("ccr1"),
                      "cc": {"debuffs": ["cc_blind_tax", "cc_hand_play_down"],
                             "buffs": ["cc_start_money"], "specialty": ""}})
    eq(h2.code, 200, "route 合约开局 200")
    st = (h2.body or {}).get("state") or {}
    cc = st.get("cc") or {}
    eq(cc.get("risk"), 6, "state.cc.risk = 2+4 = 6（合约 Lv.6）")
    eq([d.get("id") for d in cc.get("debuffs") or []],
       ["cc_blind_tax", "cc_hand_play_down"], "state.cc.debuffs 下发")
    eq([b.get("id") for b in cc.get("buffs") or []], ["cc_start_money"],
       "state.cc.buffs 下发")
    eq(st.get("money"), RC.START_MONEY + 6, "启动资金 +$6 生效")
    eq(st.get("hands"), 3, "每关 3 手生效")
    eq(cc.get("left"), 3, "剩余合约点 left = 6 点收入 - 3 点花费 = 3")
    rec("state.cc 条目带 name/icon/kind/points",
        all(d.get("name") and d.get("icon") and d.get("kind") == "debuff"
            for d in cc.get("debuffs") or []))
    # 非法组合 400 全家族
    def err_of(payload):
        hx = _FakeHandler()
        RG.rogue_new(hx, dict({"pass": "ccr1", "sig": sign("ccr1")}, **payload))
        return hx.code, str((hx.body or {}).get("error"))
    code, msg = err_of({"cc": {"debuffs": ["cc_nope"], "buffs": []}})
    eq(code, 400, "未知 id 400")
    rec("未知 id 文案", "未知合约" in msg, msg)
    code, msg = err_of({"cc": {"debuffs": ["cc_shop_up"],
                               "buffs": ["cc_specialty"], "specialty": "pair"}})
    eq(code, 400, "点数透支 400")
    rec("透支文案", "合约点不够" in msg, msg)
    code, msg = err_of({"cc": {"debuffs": ["cc_discard_down"],
                               "buffs": ["cc_discard_up"]}})
    eq(code, 400, "同轴反向 400")
    rec("同轴文案", "同轴冲突" in msg, msg)
    code, msg = err_of({"cc": {"debuffs": ["cc_hand_down", "cc_discard_down"],
                               "buffs": []}})
    eq(code, 400, "同类重复 400")
    code, msg = err_of({"cc": {"debuffs": ["cc_bias_tax"], "buffs": []}})
    eq(code, 400, "偏科税缺专精 400")
    code, msg = err_of({"cc": {"debuffs": ["cc_shop_up", "cc_boss_up",
                                           "cc_hand_play_down"],
                               "buffs": ["cc_specialty"], "specialty": ""}})
    eq(code, 400, "专精缺牌型 400")
    code, msg = err_of({"cc": "not-a-dict"})
    eq(code, 400, "合约参数非 dict 400")
    rec("合约参数文案", "合约参数不合法" in msg, msg)
    # cc 参数缺省 = 普通开局零漂移
    h3 = _FakeHandler()
    RG.rogue_new(h3, {"pass": "ccr1", "sig": sign("ccr1")})
    st3 = (h3.body or {}).get("state") or {}
    eq(st3.get("cc"), None, "缺省无 cc → state.cc None")
    eq(st3.get("money"), 4, "缺省开局 $4")


def t_cc_over_marks():
    """合约局标记：终局战报带「合约 Lv.X」、log_play extra 带 cc_risk/
    cc_specialty；非合约局不带标记。"""
    if _need_cc():
        return
    playlog_path = os.environ.get("GQ_PLAYLOG") or ""
    _write_gate_state("cco1", _sticker_ids()[:40])
    h = _FakeHandler()
    RG.rogue_new(h, {"pass": "cco1", "sig": sign("cco1"),
                     "cc": {"debuffs": ["cc_money_zero", "cc_boss_up"],
                            "buffs": [], "specialty": ""}})
    st = (h.body or {}).get("state") or {}
    tok = st.get("token")
    eq(st.get("cc", {}).get("risk"), 4, "合约 Lv.4 开局下发")
    with LOCK:
        data = load_state()
        s = RG._sessions(data).get(tok)
        s["phase"] = "over"
        s["over"] = True
        RG._settle_over(data, s)
        save_state(data)
    rec("终局战报带合约标记",
        any(r.get("pid") == "cco1" and "合约 Lv.4" in str(r.get("txt") or "")
            for r in load_state().get("reports", [])),
        repr([r.get("txt") for r in load_state().get("reports", [])
              if r.get("pid") == "cco1"]))
    rec("log_play extra 带 cc_risk/cc_specialty（合约局）",
        _plays_row_has(playlog_path, "cco1", "cc_risk", 4)
        and _plays_row_has(playlog_path, "cco1", "cc_specialty", ""))
    # 非合约局：战报与 log 都不带合约标记
    _write_gate_state("cco2", _sticker_ids()[:40])
    h2 = _FakeHandler()
    RG.rogue_new(h2, {"pass": "cco2", "sig": sign("cco2")})
    tok2 = ((h2.body or {}).get("state") or {}).get("token")
    with LOCK:
        data = load_state()
        s2 = RG._sessions(data).get(tok2)
        s2["phase"] = "over"
        s2["over"] = True
        RG._settle_over(data, s2)
        save_state(data)
    rec("非合约战报无合约标记",
        all("合约 Lv" not in str(r.get("txt") or "")
            for r in load_state().get("reports", []) if r.get("pid") == "cco2"),
        repr([r.get("txt") for r in load_state().get("reports", [])
              if r.get("pid") == "cco2"]))
    rec("log_play 非合约局 cc_risk = 0",
        _plays_row_has(playlog_path, "cco2", "cc_risk", 0))


def _plays_row_has(db_path, pid, key, val):
    """读隔离 plays.db 的最后一条该 pid 记录，检查 extra JSON 里 key == val。
    DB 打不开 / 无记录 = False（让断言失败而不是静默跳过）。"""
    if not db_path or not os.path.exists(db_path):
        return False
    try:
        conn = sqlite3.connect(db_path)
        try:
            cur = conn.execute(
                "SELECT extra FROM plays WHERE pid=? ORDER BY rowid DESC LIMIT 1",
                (pid,))
            row = cur.fetchone()
        finally:
            conn.close()
    except Exception:
        return False
    if not row or not row[0]:
        return False
    try:
        extra = json.loads(row[0])
    except ValueError:
        return False
    return extra.get(key) == val


def t_cc_compat():
    """旧会话零漂移：无 cc* 字段的会话（存量存档形状）所有挂点原样；打分
    黄金值与无 CC 完全一致。"""
    if _need_cc():
        return
    s = mk([C(7, 0), C(7, 1)])
    for k in ("ccDefs", "ccDebuffs", "ccBuffs", "ccRisk", "ccSpecialty",
              "ccRerollFree", "ccLovePaid"):
        s.pop(k, None)                            # 旧会话形状：连空字段都没有
    res = RC.play_hand(s, {}, [0, 1])
    eq(res["score"], 48, "旧会话对子 48 分（无税零漂移）")
    eq(RC.effective_discards(s, {}), 3, "旧会话 3 弃牌")
    eq(RC.effective_hands(s, {}), 4, "旧会话 4 手")
    eq(RC.effective_joker_slots(s), 5, "旧会话 5 槽")
    eq(RC.interest_cap_of(s), 5, "旧会话利息上限 $5")
    eq(RC.discounted_cost(s, 10), 10, "旧会话无加价")
    eq(RC.stake_blind_req(s, 1, 2), 480, "旧会话 Boss 目标分不变")
    eq(RC.cc_risk(s), 0, "旧会话风险等级 0")
    # 商店免费重掷计数缺字段也兜底
    s["phase"] = "shop"
    s["rerollCost"] = 5
    s["money"] = 20
    s["shopJokers"] = ["joker4"]
    RC.shop_action(s, {}, "reroll")
    eq(s["money"], 15, "旧会话重掷照常付费")


def t_cc2_price_hooks():
    """CC2 价格族挂点：重掷价 ±$（与 Stake 同一条链、夹 ≥0）、商店折扣（负
    shop_price_pct，最低 $1）、补充包 ±%、货架消耗品 +%。"""
    if _need_cc():
        return
    # 重掷税 +$2：起价 5 → 7；重掷降价 -$1：5 → 4（与挑战/Stake 同一条 max(0,…) 链）
    s = mk_cc({"debuffs": ["cc_reroll_up"], "buffs": [], "specialty": ""})
    eq(RC.reroll_base_cost(s), 7, "重掷税起价 $7")
    s["rerollCost"] = RC.reroll_base_cost(s)
    s["phase"] = "shop"
    s["money"] = 20
    s["shopJokers"] = ["joker4"]
    RC.shop_action(s, {}, "reroll")
    eq(s["money"], 13, "重掷税后重掷付 $7")
    eq(s["rerollCost"], 8, "重掷步进仍 +$1")
    s2 = mk_cc({"debuffs": [], "buffs": ["cc_reroll_down"], "specialty": ""})
    eq(RC.reroll_base_cost(s2), 4, "重掷降价起价 $4")
    # 商店折扣 -10%：$5 → $4、$3 → $2、$1 夹底 $1
    s3 = mk_cc({"debuffs": [], "buffs": ["cc_shop_down"], "specialty": ""})
    eq(RC.discounted_cost(s3, 5), 4, "商店折扣 5 → 4")
    eq(RC.discounted_cost(s3, 3), 2, "商店折扣 3 → 2")
    eq(RC.discounted_cost(s3, 1), 1, "折扣后夹 $1")
    eq(RC.cc_shop_price_pct(s3), -10, "cc_shop_price_pct 可为负")
    # 补充包 +25%：$4 → $5；货架消耗品 +40%：$3 → $4（整数取整后仍真实加价）
    s4 = mk_cc({"debuffs": ["cc_pack_up25", "cc_cons_up40"], "buffs": [],
                "specialty": ""})
    eq(RC._pack_price(s4, {}, {"kind": "tarot", "cost": 4}), 5,
       "补充包 4 → 5（+25%）")
    eq(RC._consumable_price(s4, {}, "pluto"), 4,
       "货架消耗品 3 → 4（+40%）")
    # 两者都不能是负价/零价
    rec("补充包/货架加价后价格 ≥1", RC._pack_price(s4, {}, {"cost": 1}) >= 1
        and RC._consumable_price(s4, {}, "pluto") >= 1)


def t_cc3_pack_choose():
    """开包多选（CC3，替换首包半价）：所有补充包 choose +1，真实开包能多拿 1 张。"""
    if _need_cc():
        return
    s = mk_cc({"debuffs": [], "buffs": ["cc_pack_choose"], "specialty": ""},
              pcfg=PCFG)
    eq(RC.cc_pack_choose_bonus(s), 1, "开包多选加算 = 1")
    s0 = mk_cc({"debuffs": [], "buffs": [], "specialty": ""}, pcfg=PCFG)
    eq(RC.cc_pack_choose_bonus(s0), 0, "无合约零漂移")
    force_shop(s, JCFG)
    s["money"] = 100
    view = RC.shop_view(s, JCFG) or {}
    packs = [p for p in view.get("packs") or [] if p.get("size", 0) >= 2]
    if not packs:
        skip("CC3 开包多选", "商店没有 ≥2 张的补充包")
        return
    p = packs[0]
    rec("开包多选：展示 choose ≥ 2 且不超过包内容张数",
        p.get("choose") >= 2 and p.get("choose") <= p.get("size"),
        repr(p))
    base = mk_cc({"debuffs": [], "buffs": [], "specialty": ""}, pcfg=PCFG)
    force_shop(base, JCFG)
    base["money"] = 100
    bview = RC.shop_view(base, JCFG) or {}
    bp = next((x for x in bview.get("packs") or []
               if x.get("slot") == p.get("slot")), None)
    rec("无合约同包位 choose 少 1", bp and p["choose"] == bp["choose"] + 1,
        "cc=%r base=%r" % (p.get("choose"), bp and bp.get("choose")))
    RC.shop_action(s, JCFG, "buy_pack", p["slot"])
    res = RC.open_pack(s, [0, 1], JCFG)
    eq(len(res.get("picked") or []), 2, "普通包（基础 choose 1）实际拿到 2 张")


def t_cc2_start_enh():
    """磐石/钢铁开局：整副牌随机 N 张贴增强（cardMods 持久化、重洗仍在）；
    数量精确；无合约零漂移。"""
    if _need_cc():
        return
    s = RC.new_session(12345, "t", {}, kcfg=KCFG,
                       cc={"debuffs": ["cc_stone5"], "buffs": [],
                           "specialty": ""})
    n_stone = sum(1 for c in (s.get("deck") or []) + (s.get("hand") or [])
                  if (c.get("enh") or "") == "stone")
    eq(n_stone, 5, "开局恰 5 张石头（牌组+手牌合计）")
    n_mod = sum(1 for m in (s.get("cardMods") or {}).values()
                if (m.get("enh") or "") == "stone")
    eq(n_mod, 5, "cardMods 记 5 张（跨关持久）")
    eq(len(s["deck"]) + len(s["hand"]), 52, "牌组组成不变（只动牌面与顺序）")
    s2 = RC.new_session(12345, "t", {}, kcfg=KCFG,
                        cc={"debuffs": [], "buffs": ["cc_start_steel"],
                            "specialty": ""})
    n_steel = sum(1 for c in (s2.get("deck") or []) + (s2.get("hand") or [])
                  if (c.get("enh") or "") == "steel")
    eq(n_steel, 2, "开局恰 2 张钢铁（牌组+手牌合计）")
    # 同 seed 同配置可重放（同一批牌被改造）
    s3 = RC.new_session(12345, "t", {}, kcfg=KCFG,
                        cc={"debuffs": ["cc_stone5"], "buffs": [],
                            "specialty": ""})
    eq(sorted(c["cid"] for c in (s3["deck"] + s3["hand"])
              if (c.get("enh") or "") == "stone"),
       sorted(c["cid"] for c in (s["deck"] + s["hand"])
              if (c.get("enh") or "") == "stone"),
       "同 seed 选牌逐位一致（可重放）")
    s4 = RC.new_session(12345, "t", {}, kcfg=KCFG, cc=None)
    eq(sum(1 for c in s4["deck"] if c.get("enh")), 0, "无合约开局无增强（零漂移）")


def t_cc2_start_consumable():
    """开局补给：随机 1 张消耗品进槽（塔罗/星球池；幻灵不进 any 池）；
    槽满/池空静默兜底。"""
    if _need_cc() or not CCFG:
        skip("CC2 开局补给", "消耗品池缺失")
        return
    s = RC.new_session(12345, "t", CFG, ccfg=CCFG, kcfg=KCFG,
                       cc={"debuffs": [], "buffs": ["cc_start_cons"],
                           "specialty": ""})
    eq(len(s.get("consumables") or []), 1, "开局注入 1 张消耗品")
    kind = (RC._cdefs(s).get(s["consumables"][0]["id"]) or {}).get("kind")
    rec("注入的是塔罗或星球（any 池不含幻灵）", kind in ("tarot", "planet"),
        "kind=%r" % kind)
    # 同 seed 可重放
    s2 = RC.new_session(12345, "t", CFG, ccfg=CCFG, kcfg=KCFG,
                        cc={"debuffs": [], "buffs": ["cc_start_cons"],
                            "specialty": ""})
    eq([c["id"] for c in s2["consumables"]],
       [c["id"] for c in s["consumables"]], "同 seed 注入同一张（可重放）")
    # 槽满即停：预填消耗品槽
    s3 = RC.new_session(12345, "t", CFG, ccfg=CCFG, kcfg=KCFG,
                        cc={"debuffs": [], "buffs": ["cc_start_cons"],
                            "specialty": ""})
    s3["consumables"] = [{"uid": 1, "id": "pluto"}, {"uid": 2, "id": "mercury"}]
    s3["consumableSeq"] = 3
    RC._cc_start_inject(s3, CFG)
    eq(len(s3["consumables"]), 2, "槽满注入即停")
    # 显式 kind=spectral 才会出幻灵
    k = RC.cc_defs(KCFG)
    syn = {"meta": {"limits": {"debuffs": 3, "buffs": 2}},
           "debuffs": [],
           "buffs": [dict(k["cc_start_cons"], id="sc2", effect="start_consumable",
                          param={"kind": "spectral", "count": 1})]}
    s4 = RC.new_session(12345, "t", CFG, ccfg=CCFG, kcfg=syn,
                        cc={"debuffs": [], "buffs": ["sc2"], "specialty": ""})
    eq(len(s4.get("consumables") or []), 1, "显式 kind=spectral 注入 1 张")
    kind4 = (RC._cdefs(s4).get(s4["consumables"][0]["id"]) or {}).get("kind")
    eq(kind4, "spectral", "显式 spectral 注入的是幻灵")


def t_cc2_fd_start():
    """迷眼：每关开始随机 n 张手牌面朝下（fd 标记；信息税不改计分）；
    每关重掷；无合约零漂移。"""
    if _need_cc():
        return
    s = RC.new_session(12345, "t", {}, kcfg=KCFG,
                       cc={"debuffs": ["cc_fd_start"], "buffs": [],
                           "specialty": ""})
    eq(sum(1 for c in s["hand"] if c.get("fd")), 1, "开局手牌 1 张面朝下")
    # 同 seed 可重放
    s2 = RC.new_session(12345, "t", {}, kcfg=KCFG,
                        cc={"debuffs": ["cc_fd_start"], "buffs": [],
                            "specialty": ""})
    eq([i for i, c in enumerate(s2["hand"]) if c.get("fd")],
       [i for i, c in enumerate(s["hand"]) if c.get("fd")],
       "同 seed 同一张面朝下（可重放）")
    # 每关重掷：推进下一关后仍然恰 1 张 fd（锚点换 blindIndex）
    s3 = RC.new_session(12345, "t", {}, kcfg=KCFG,
                        cc={"debuffs": ["cc_fd_start"], "buffs": [],
                            "specialty": ""})
    s3["money"] = 10 ** 6
    s3["blindReq"] = 1                       # 打一手必过，只为推进关卡
    RC.play_hand(s3, {}, list(range(5)))
    eq(s3.get("phase"), "shop", "过关进店")
    RC._advance_blind(s3, {})
    eq(sum(1 for c in s3["hand"] if c.get("fd")), 1, "下一关开始仍 1 张面朝下")
    # 面朝下不改计分：fd 牌照常算分（与 Boss fd 词条同语义）
    s4 = RC.new_session(12345, "t", {}, kcfg=KCFG,
                        cc={"debuffs": ["cc_fd_start"], "buffs": [],
                            "specialty": ""})
    fd_idx = next(i for i, c in enumerate(s4["hand"]) if c.get("fd"))
    s5 = RC.new_session(12345, "t", {}, kcfg=KCFG, cc=None)
    hand5 = [dict(c) for c in s5["hand"]]
    sc_fd, _, _, _ = RC.score_play(s4, {}, [s4["hand"][fd_idx]], {0})
    sc_plain, _, _, _ = RC.score_play(s5, {}, [hand5[fd_idx]], {0})
    eq(sc_fd, sc_plain, "面朝下只藏牌面，计分逐位一致")
    s6 = RC.new_session(12345, "t", {}, kcfg=KCFG, cc=None)
    eq(sum(1 for c in s6["hand"] if c.get("fd")), 0, "无合约无面朝下（零漂移）")


def t_cc3_blind_tax():
    """盲注加码（CC3，替换首手失手）：小盲/大盲/Boss 目标分全 +8%，
    与 Boss 加压（+15%）可叠乘；无合约零漂移。"""
    if _need_cc():
        return
    s = mk_cc({"debuffs": ["cc_blind_tax"], "buffs": [], "specialty": ""})
    base = mk([])
    for bn in (0, 1, 2):
        eq(RC.stake_blind_req(s, 1, bn), RC.stake_blind_req(base, 1, bn) * 108 // 100,
           "盲注 %d 目标分 ×1.08" % bn)
    # 与 Boss 加压可叠乘（顺序：基础 → 赌注/牌组 → boss_scale → all_blind_scale）
    s2 = mk_cc({"debuffs": ["cc_blind_tax", "cc_boss_up"],
                "buffs": [], "specialty": ""})
    want = RC.stake_blind_req(base, 1, 2) * 115 // 100 * 108 // 100
    eq(RC.stake_blind_req(s2, 1, 2), want, "Boss 关 ×1.15×1.08 叠乘")
    eq(RC.stake_blind_req(s2, 1, 0), RC.stake_blind_req(base, 1, 0) * 108 // 100,
       "小盲只吃 8% 加码")
    s0 = mk_cc({"debuffs": [], "buffs": [], "specialty": ""})
    for bn in (0, 1, 2):
        eq(RC.stake_blind_req(s0, 1, bn), RC.stake_blind_req(base, 1, bn),
           "无合约零漂移（盲注 %d）" % bn)


def t_cc2_money_buffs():
    """CC2 奖金族：击破赏金（Boss 结算）/ 里程碑（每 3 关）/ 首跳 / 首用 /
    专型过关奖 / 连击。"""
    if _need_cc():
        return
    # 击破赏金：Boss 关结算 +$3；非 Boss 关不发
    s = mk_cc({"debuffs": [], "buffs": ["cc_boss_money"], "specialty": ""},
              money=0, blindNo=2, hands=0)
    g = RC._settle_blind(s, {})
    eq(s["lastGain"].get("ccBoss"), 3, "Boss 结算 gain.ccBoss = 3")
    eq(s["lastGain"]["total"], 5 + 3, "Boss 过关 $5 + 赏金 $3 = $8")
    s2 = mk_cc({"debuffs": [], "buffs": ["cc_boss_money"], "specialty": ""},
               money=0, blindNo=0)
    RC._settle_blind(s2, {})
    eq(s2["lastGain"].get("ccBoss"), None, "小盲结算无击破赏金")
    # 里程碑：第 3/6 关打完各 +$5，其余关不发
    s3 = mk_cc({"debuffs": [], "buffs": ["cc_ante_money"], "specialty": ""},
               money=0, blindNo=2, blindIndex=3)
    RC._settle_blind(s3, {})
    eq(s3["lastGain"].get("ccAnte"), 5, "第 3 关打完 +$5")
    s4 = mk_cc({"debuffs": [], "buffs": ["cc_ante_money"], "specialty": ""},
               money=0, blindNo=0, blindIndex=4)
    RC._settle_blind(s4, {})
    eq(s4["lastGain"].get("ccAnte"), None, "第 4 关不发")
    # 专型过关奖：过关牌型 ∈ types → 本关 +$2
    s5 = mk_cc({"debuffs": [], "buffs": ["cc_type_reward"], "specialty": ""},
               money=0, blindNo=0, hands=0, lastHandType="pair")
    g5 = RC._payout(s5, {})
    eq(g5.get("ccTypeReward"), 2, "对子过关 +$2")
    eq(g5["total"], 3 + 2, "小盲 $3 + 专型奖 $2")
    s6 = mk_cc({"debuffs": [], "buffs": ["cc_type_reward"], "specialty": ""},
               money=0, blindNo=0, lastHandType="flush")
    eq(RC._payout(s6, {}).get("ccTypeReward"), 0, "同花过关不发")
    # 消耗品回扣（CC3）：每次成功使用都 +$2（不是只第一次）
    if CCFG:
        s7 = mk_cc({"debuffs": [], "buffs": ["cc_use_rebate"],
                    "specialty": ""}, money=0)
        s7["cdefs"] = RC.consumable_defs(CCFG)   # mk_cc 不带 ccfg，手动定格池
        s7["consumables"] = [{"uid": 1, "id": "mercury"}]
        s7["hand"] = [C(7, 0)]
        RC.use_consumable(s7, {}, 1)
        eq(s7["money"], 2, "第一次使用 +$2")
        s7["consumables"] = [{"uid": 2, "id": "mercury"}]
        RC.use_consumable(s7, {}, 2)
        eq(s7["money"], 4, "第二次使用继续 +$2（回扣不是一次性）")
    # 连击奖金：连续两手同牌型 +$2，换牌型不发
    cards = [C(7, 0), C(7, 1), C(8, 0), C(8, 1), C(9, 2), C(10, 3)]
    s8 = mk_cc({"debuffs": [], "buffs": ["cc_streak_money"], "specialty": ""},
               hand=cards, hands=4, money=0)
    RC.play_hand(s8, {}, [0, 1])            # 第一手：对子 7
    eq(s8["money"], 0, "第一手无连击（没有上一手）")
    eq(s8.get("ccLastType"), "pair", "ccLastType 记对子")
    s8["hand"] = [C(8, 0), C(8, 1)]
    RC.play_hand(s8, {}, [0, 1])            # 第二手：对子 8 → 连击
    eq(s8["money"], 2, "连续两手同牌型 +$2")
    s8["hand"] = [C(9, 2), C(10, 3), C(11, 0), C(12, 1), C(13, 2)]
    RC.play_hand(s8, {}, [0, 1, 2, 3, 4])   # 第三手：顺子 → 换型不发
    eq(s8["money"], 2, "换牌型不发")
    eq(s8.get("ccLastType"), "straight", "ccLastType 更新")


def t_cc3_skip_money():
    """跳关津贴（CC3，替换首跳）：每次跳关都 +$4；无标签池拒绝照旧。"""
    if _need_cc() or not TCFG:
        skip("CC3 跳关津贴", "标签池缺失")
        return
    s = mk_cc({"debuffs": [], "buffs": ["cc_skip_money"],
               "specialty": ""}, money=0, tcfg=TCFG)
    s["phase"] = "blind"
    s["blindNo"] = 0
    res = RC.skip_blind(s, {}, None)
    eq(s["money"], 4, "首跳 +$4")
    eq(len(res["tags"]), 1, "跳关照常抽标签")
    s["phase"] = "blind"
    s["blindNo"] = 0
    RC.skip_blind(s, {}, None)
    eq(s["money"], 8, "第二次跳关继续 +$4（津贴不是一次性）")


def t_cc2_high_risk():
    """高档风险：出牌 -2 / Boss +30% / 低息 / 过关缩水 / 消耗品槽 -1 的挂点
    与数值。"""
    if _need_cc():
        return
    s = RC.new_session(12345, "t", {}, kcfg=KCFG,
                       cc={"debuffs": ["cc_hands_down2"], "buffs": [],
                           "specialty": ""})
    eq(s["hands"], 2, "高压双锁：每关 2 手")
    s2 = mk_cc({"debuffs": ["cc_boss_up30"], "buffs": [], "specialty": ""})
    eq(RC.stake_blind_req(s2, 1, 2), 624, "Ante1 Boss 480×1.30 = 624")
    eq(RC.stake_blind_req(s2, 1, 0), 240, "小盲不加压")
    s3 = mk_cc({"debuffs": ["cc_interest_down"], "buffs": [], "specialty": ""},
               money=20)
    eq(RC.interest_cap_of(s3), 4, "低息：利息上限 $4")
    g3 = RC._payout(s3, {})
    eq(g3["interest"], 4, "利息照每 $5 $1 算，封顶 $4")
    s4 = mk_cc({"debuffs": ["cc_reward_down"], "buffs": [], "specialty": ""},
               money=20, blindNo=0)
    eq(RC._payout(s4, {})["base"], 2, "过关缩水：小盲 $2")
    s4b = mk_cc({"debuffs": ["cc_reward_down"], "buffs": [], "specialty": ""},
                money=20, blindNo=2)
    eq(RC._payout(s4b, {})["base"], 4, "过关缩水：Boss $4")
    s5 = RC.new_session(12345, "t", {}, kcfg=KCFG,
                        cc={"debuffs": ["cc_cons_slot_down"], "buffs": [],
                            "specialty": ""})
    eq(RC.effective_consumable_slots(s5), 1, "消耗品槽 -1：1 格")


def t_cc2_validate_cc2():
    """CC2 冲突面：新同轴反向对全部 400；新同类槽互斥；合法新组合放行；
    重掷税可与商店加价/免费重掷同选（不同类）。"""
    if _need_cc():
        return
    K = KCFG
    pairs = [("cc_reroll_up", "cc_reroll_down"),
             ("cc_shop_up", "cc_shop_down"),
             ("cc_money_zero", "cc_start_money"),
             ("cc_stone5", "cc_start_steel"),
             ("cc_boss_up", "cc_boss_money")]
    for d, b in pairs:
        rec("同轴反向拒（%s × %s）" % (d, b),
            "同轴冲突" in str(RC.cc_check(
                {"debuffs": [d], "buffs": [b]}, K)))
    # 新同类槽互斥
    rec("同类拒（slots：消耗品槽-1 × 小丑槽-1）",
        "同类冲突" in str(RC.cc_check(
            {"debuffs": ["cc_cons_slot_down", "cc_joker_slot_down"],
             "buffs": []}, K)))
    rec("同类拒（cards：双锁 × 少一次出牌）",
        "同类冲突" in str(RC.cc_check(
            {"debuffs": ["cc_hands_down2", "cc_hand_play_down"],
             "buffs": []}, K)))
    rec("同类拒（boss：重压 × 加压）",
        "同类冲突" in str(RC.cc_check(
            {"debuffs": ["cc_boss_up30", "cc_boss_up"], "buffs": []}, K)))
    rec("同类拒（handtype：连击 × 博爱）",
        "同类冲突" in str(RC.cc_check(
            {"debuffs": [], "buffs": ["cc_streak_money", "cc_love_all"]}, K)))
    rec("同类拒（pack：包价上浮 × 整架重排）",
        "同类冲突" in str(RC.cc_check(
            {"debuffs": ["cc_pack_up25"],
             "buffs": ["cc_pack_refresh"]}, K)))
    # 包价上浮 × 开包多选可同选（不同轴不同类：tax vs 内容质量）
    eq(RC.cc_check({"debuffs": ["cc_pack_up25", "cc_boss_up"],
                    "buffs": ["cc_pack_choose"], "specialty": ""}, K), "",
       "包价上浮+开包多选放行（4 点买 3 点）")
    # 合法新组合放行（节奏危机包：迷眼 + 盲注加码 + 磐石 + 里程碑）
    eq(RC.cc_check({"debuffs": ["cc_fd_start", "cc_blind_tax",
                                "cc_stone5"],
                    "buffs": ["cc_ante_money"], "specialty": ""}, K), "",
       "节奏危机包（6 点买 3 点）放行")
    # 重掷税与启动资金同选合法（category 分槽：reroll vs economy；轴也不同）
    eq(RC.cc_check({"debuffs": ["cc_reroll_up", "cc_pack_up25", "cc_boss_up"],
                    "buffs": ["cc_start_money"], "specialty": ""}, K), "",
       "重掷税+包价上浮+Boss加压+启动资金放行（不同类不同轴）")
    # 重掷税可与过关缩水同选（不同类不同轴）
    eq(RC.cc_check({"debuffs": ["cc_reroll_up", "cc_reward_down"],
                    "buffs": [], "specialty": ""}, K), "",
       "重掷税+过关缩水放行")
    # 稀客小丑与路人小丑同类 slots 互斥
    rec("同类拒（slots buff：稀客 × 路人）",
        "同类冲突" in str(RC.cc_check(
            {"debuffs": ["cc_shop_up", "cc_boss_up", "cc_boss_up30"],
             "buffs": ["cc_uncommon_joker", "cc_random_common"]}, K)))
    # 稀客小丑合法组合放行（boss_up30 6 + reroll_up 1 = 7 点买 7 点）
    eq(RC.cc_check({"debuffs": ["cc_boss_up30", "cc_reroll_up"],
                    "buffs": ["cc_uncommon_joker"], "specialty": ""}, K), "",
       "7 点买 7 点（稀客）放行")
    # 稀客小丑开局注入规格走 start_joker 词表（uncommon ×1）
    s_u = mk_cc({"debuffs": [], "buffs": ["cc_uncommon_joker"],
                 "specialty": ""})
    eq(RC.cc_start_spec(s_u), [("uncommon", 1)], "稀客注入规格 = uncommon ×1")


def t_cc2_uncommon_joker():
    """稀客小丑：开局注入 1 张 Uncommon；槽满/池空静默兜底（与路人小丑同管线）。"""
    if _need_cc():
        return
    s = RC.new_session(12345, "t", CFG, kcfg=KCFG,
                       cc={"debuffs": [], "buffs": ["cc_uncommon_joker"],
                           "specialty": ""})
    eq(len(s["jokers"]), 1, "开局注入 1 张小丑")
    jd = CFG.get(s["jokers"][0]["id"], {})
    eq(RC._rarity_of(jd), "uncommon", "注入的是 Uncommon 档")
    s2 = RC.new_session(12345, "t", {}, kcfg=KCFG,
                        cc={"debuffs": [], "buffs": ["cc_uncommon_joker"],
                            "specialty": ""})
    eq(s2["jokers"], [], "空池静默兜底")


def t_cc2_compat_zero_drift():
    """旧会话（无 cc* 字段）对新挂点全部中性：打分/商店价/结算/连击字段缺省
    兜底，黄金值与无 CC 一致。"""
    s = mk([C(7, 0), C(7, 1)])
    for k in ("ccDefs", "ccDebuffs", "ccBuffs", "ccRisk", "ccSpecialty",
              "ccRerollFree", "ccLovePaid", "ccFirstPlayed",
              "ccPackHalfUsed", "ccSkipPaid", "ccUsePaid", "ccLastType"):
        s.pop(k, None)
    res = RC.play_hand(s, {}, [0, 1])
    eq(res["score"], 48, "旧会话对子 48 分（新乘区不命中）")
    eq(RC.reroll_base_cost(s), RC.REROLL_BASE, "旧会话重掷起价不变")
    eq(RC._pack_price(s, {}, {"kind": "tarot", "cost": 4}), 4,
       "旧会话包价不变")
    eq(RC._consumable_price(s, {}, "pluto"), RC.CONSUMABLE_COST,
       "旧会话货架价不变")
    eq(RC.cc_pack_half_pct(s), 0, "旧会话无首包折扣")
    eq(RC.cc_first_play_taxes(s), [], "旧会话无首手乘区")
    eq(RC.cc_start_fd_n(s), 0, "旧会话无迷眼")
    eq(RC.cc_start_enh_specs(s), [], "旧会话无牌面改造")
    eq(RC.cc_start_cons_specs(s), [], "旧会话无开局补给")
    eq(RC.cc_type_reward_money(s, "pair"), 0, "旧会话无专型奖")
    eq(RC.cc_streak_money_pay(s, "pair"), 0, "旧会话无连击奖")
    eq(RC.cc_ante_money_specs(s), [], "旧会话无里程碑")
    eq(RC.cc_one_shot_money_sum(s, "first_skip_money"), 0, "旧会话无首跳奖")
    g = RC._payout(s, {})
    rec("旧会话结算形状兼容（ccTypeReward 键恒在且为 0）",
        g.get("ccTypeReward") == 0, "gain=%r" % g)


def t_cc_ui():
    """前端最小入口的静态检查（同 t_challenge_ui 纪律）：开局页入口/弹层/
    局内徽章/终局行/new 提交带 cc/挑战锁定/CSS。"""
    if _need_cc():
        return
    src = open(os.path.join(ROOT, "js", "rogue.js"), encoding="utf-8").read()
    rec("ui 开局页 CC 入口（pick + 弹层 + 列表加载）",
        "act:'ccpick'" in src and "data-rgcc=" in src
        and "rgPaintCC(" in src and "rgLoadCC(" in src)
    rec("ui 弹层两列 + 预算条 + 专精 chips",
        "cc-grid" in src and "cc-budget" in src
        and "data-rgccsp=" in src and "rgCCProblem(" in src)
    rec("ui 局内合约徽章 + 终局行",
        "rgCCBadge(" in src and "合约 Lv." in src)
    rec("ui 局内本局规则（左轨 + 弹层）：牌组/赌注/挑战/合约/道具词条",
        "function rgRunConfHtml(" in src and "rgRunConfRows(" in src
        and 'data-rgact="runconf"' in src and "本局规则" in src)
    rec("ui new 提交带 cc 整包",
        "specialty:ccs.specialty" in src and "debuffs:(ccs.debuffs||[]).slice()" in src)
    rec("ui 选择存本地（gq-rogue-cc）", "gq-rogue-cc" in src)
    rec("ui 挑战选中锁定 CC 入口", "lockTip:'挑战局不能选危机合约" in src
        and "rgCCPickHtml(!!chd)" in src)
    rec("ui 挑战选中 CC 卡显示「挑战局禁用」且不提交旧选择",
        "value:'挑战局禁用'" in src and "cc:(RG.challengeSel?null:cc)" in src)
    rec("ui CC2 提现屏合约奖金行（击破赏金/里程碑/专型过关奖，非零才显示）",
        "合约 · 击破赏金" in src and "合约 · 里程碑" in src
        and "合约 · 专型过关奖" in src and "g.ccTypeReward?" in src)
    rec("ui 弹层点击白名单含 CC 卡片",
        "[data-rgcc],[data-rgccsp]" in src)
    rec("ui 互斥卡片提前灰化并写明原因",
        "rgCCBlock(" in src and "is-locked" in src)
    html = open(os.path.join(ROOT, "index.html"), encoding="utf-8").read()
    rec("css CC 弹层样式",
        ".cc-grid" in html and ".cc-budget" in html
        and ".cc-spchip" in html and ".cc-warn" in html)


# ==================== ITEM 道具系统（2026-11-18） ====================

def mk_it(item, hand=None, jokers=(), seed=12345, jcfg=None, icfg=None,
          kcfg=None, cc=None, dcfg=None, deck=None, **over):
    """带道具的受控会话（ITEM 组）：new_session(icfg=…, item=…) 真开局
    （快照/起始注入/全部挂点生效），再按 mk_cc 口径接管手牌/牌堆/槽位。
    over 默认补 blindReq=10**9 隔离。cc/kcfg 可同时传（道具与 CC 独立计数用）。"""
    s = RC.new_session(seed, "t", jcfg if jcfg is not None else CFG,
                       bcfg=None, ccfg=None, ecfg=None, pool=None,
                       dcfg=dcfg, deck=deck, vcfg=None, scfg=None, stake=None,
                       pcfg=None, tcfg=None, kcfg=kcfg, cc=cc,
                       icfg=icfg if icfg is not None else ICFG, item=item)
    s["hand"] = [dict(c) for c in (hand if hand is not None else [C(7, 0)])]
    s["deck"] = []
    js = []
    for n, j in enumerate(jokers, 1):
        if isinstance(j, str):
            g_n = len((jcfg or CFG).get(j, {}).get("growth") or [])
            js.append({"uid": n, "id": j, "g": [0] * g_n})
        else:
            d = dict(j)
            d.setdefault("uid", n)
            js.append(d)
    s["jokers"] = js
    s["jokerSeq"] = len(js) + 1
    over.setdefault("blindReq", 10 ** 9)
    for k, v in over.items():
        s[k] = v
    for n, c in enumerate(s.get("extraCards") or [], 1):
        c["cid"] = "x:%d" % n
    return s


def _need_it():
    if not ICFG or not ICFG.get("items"):
        skip("道具系统组", "data/rogue_items.json 尚未产出")
        return True
    return False


# 任务拍板表（价格/掉落/稀有度逐条锁死）
ITEM_SPEC = {
    "item_recycle_bag":   {"price": 100, "droppable": True,  "rarity": "common",
                           "effect": "sell_bonus",  "param": {"money": 4}},
    "item_extra_discard": {"price": 80,  "droppable": True,  "rarity": "common",
                           "effect": "mod",         "param": {"discards": 1}},
    "item_free_reroll":   {"price": 100, "droppable": True,  "rarity": "common",
                           "effect": "reroll_free_shop",
                           "param": {"per_shop": 1}},
    "item_random_common": {"price": 150, "droppable": True,  "rarity": "uncommon",
                           "effect": "start_joker", "param": {"rarity": "common",
                                                              "count": 1}},
    "item_hand_size":     {"price": 180, "droppable": False, "rarity": "uncommon",
                           "effect": "mod",         "param": {"hand_size": 1}},
}


def t_item_file():
    """数据表（data/rogue_items.json）：5 行行序锁死、展示字段齐、effect 全在
    引擎词表内、价格/掉落/稀有度与任务拍板表逐条一致、meta.cap=9 与引擎常量
    互证、id 不与 CC 条目撞。"""
    if _need_it():
        return
    rec("item 文件可读", True)
    eq([d.get("id") for d in ICFG.get("items") or []], ITEM_IDS,
       "items 5 行 ID 与顺序")
    seen = set()
    for d in ICFG.get("items") or []:
        iid = d.get("id")
        spec = ITEM_SPEC.get(iid) or {}
        rec("item/%s 展示字段齐（name/desc/icon/rarity）" % iid,
            bool(d.get("name")) and bool(d.get("desc")) and bool(d.get("icon"))
            and d.get("rarity") in ("common", "uncommon"))
        rec("item/%s price 是正整数且与拍板表一致" % iid,
            isinstance(d.get("price"), int) and d["price"] > 0
            and spec.get("price") == d["price"], repr(d.get("price")))
        rec("item/%s effect 在引擎词表内" % iid,
            d.get("effect") in ITEM_EFFECT_VOCAB, repr(d.get("effect")))
        rec("item/%s effect/param 与拍板表一致" % iid,
            d.get("effect") == spec.get("effect")
            and dict(d.get("param") or {}) == dict(spec.get("param") or {}),
            repr((d.get("effect"), d.get("param"))))
        rec("item/%s droppable 与拍板表一致" % iid,
            bool(d.get("droppable")) == spec.get("droppable"))
        rec("item/%s id 不重复" % iid, iid not in seen)
        seen.add(iid)
    # meta.cap = 9 = 引擎侧 ITEM_CAP（rogue.py 唯一权威口径）
    cap = (ICFG.get("meta") or {}).get("cap")
    eq(cap, 9, "item meta.cap = 9")
    eq(RG.ITEM_CAP, 9, "rogue.ITEM_CAP = 9（与 meta.cap 一致）")
    rec("item id 与 CC 条目不撞",
        not (set(ITEM_IDS) & (set(CC_DEBUFF_IDS) | set(CC_BUFF_IDS))))


def t_item_parse():
    """item_defs 归一化：坏行忽略（无 id/effect、非 dict）；快照字段齐。
    旧会话（无 item* 字段）item_flag/item_sum/item_selected/item_reroll_spec/
    item_start_spec/item_sell_bonus/item_drop_pick 全部中性（零漂移兜底）。"""
    if _need_it():
        return
    cfg = {
        "items": [
            {"id": "ok", "name": "好的", "desc": "", "icon": "✦",
             "rarity": "common", "price": 100, "effect": "mod",
             "param": {"discards": 1}, "droppable": True},
            {"id": "bad", "name": "无效果", "price": 1},
            {"id": "badp", "name": "坏价格", "effect": "mod", "param": {},
             "price": "x"},
            "not-a-dict",
        ],
    }
    defs = RC.item_defs(cfg)
    eq(sorted(defs), ["badp", "ok"], "item_defs 坏行忽略（无 effect 的删）")
    eq(defs["ok"]["price"], 100, "item_defs price 原样")
    eq(defs["badp"]["price"], 0, "item_defs 坏价格兜 0")
    eq(defs["ok"]["droppable"], True, "item_defs droppable 布尔化")
    # 旧会话零漂移
    s = mk([C(7, 0), C(7, 1)])
    eq(RC.item_selected(s), False, "旧会话 item_selected False")
    eq(RC.item_flag(s, "mod"), False, "旧会话 item_flag False")
    eq(RC.item_sum(s, "discards"), 0, "旧会话 item_sum 0")
    eq(RC.item_reroll_spec(s), 0, "旧会话 item_reroll_spec 0")
    eq(RC.item_start_spec(s), ("", 0), "旧会话 item_start_spec 空")
    eq(RC.item_sell_bonus(s), 0, "旧会话 item_sell_bonus 0")
    eq(RC.item_drop_pick(s, defs), "", "旧会话无 seed 不掉落")
    # 求值入口口径：flag=effect 命中、sum=param 键求和
    s2 = mk_it("item_extra_discard", jcfg=CFG)
    eq(RC.item_selected(s2), True, "带道具会话 item_selected True")
    eq(s2["itemId"], "item_extra_discard", "快照 itemId 开局定格")
    eq(RC.item_flag(s2, "mod"), True, "item_flag 命中 mod")
    eq(RC.item_flag(s2, "reroll_free"), False, "item_flag 未命中 effect")
    eq(RC.item_sum(s2, "discards"), 1, "item_sum discards")
    eq(RC.item_sum(s2, "hand_size"), 0, "item_sum 未带键 = 0")


def t_item_mods():
    """备用计划 +1 弃牌 / 手牌夹 +1 手牌：走与牌组/赌注/挑战/CC 同一条加算链，
    开局首关即生效（起手 9 张 / 每关 4 弃）。"""
    if _need_it():
        return
    s = RC.new_session(12345, "t", CFG, icfg=ICFG, item="item_extra_discard")
    eq(s["discards"], 4, "备用计划：开局 4 弃")
    eq(RC.effective_discards(s, CFG), 4, "备用计划：effective_discards 4")
    s2 = RC.new_session(12345, "t", CFG, icfg=ICFG, item="item_hand_size")
    eq(RC.effective_hand_size(s2, CFG), 9, "手牌夹：手牌上限 9")
    eq(len(s2["hand"]), 9, "手牌夹：开局起手 9 张")
    # 无道具对照（同 seed）：零漂移
    s3 = RC.new_session(12345, "t", CFG)
    eq(s3["discards"], 3, "无道具开局 3 弃（对照）")
    eq(len(s3["hand"]), 8, "无道具起手 8 张（对照）")
    # 与 CC 同链叠加（手牌夹 + CC 手牌+1 = +2）
    if KCFG and KCFG.get("buffs"):
        s4 = RC.new_session(12345, "t", CFG, icfg=ICFG, item="item_hand_size",
                            kcfg=KCFG,
                            cc={"debuffs": [], "buffs": ["cc_hand_up"],
                                "specialty": ""})
        eq(RC.effective_hand_size(s4, CFG), 10, "手牌夹 + CC 手牌+1 = 10（同链加算）")


def t_item_reroll_free():
    """每店免单券（2026-11-18 由「全局一次」改为「每个商店第一次」）：
    本店首掷免费且不推高价、第二掷照常付费；换店后额度重置为 1。"""
    if _need_it():
        return
    s = mk_it("item_free_reroll", hand=[C(7, 0)])
    force_shop(s, CFG)
    s["money"] = 50
    eq(s["itemRerollFree"], 1, "开店补给免费次数 1")
    RC.shop_action(s, CFG, "reroll")
    eq(s["money"], 50, "本店第一次重掷免费（不扣钱）")
    eq(s["rerollCost"], RC.REROLL_BASE, "免费重掷不推高重掷价")
    eq(s["itemRerollFree"], 0, "本店免费额度扣减")
    RC.shop_action(s, CFG, "reroll")
    eq(s["money"], 50 - RC.REROLL_BASE, "本店第二次重掷照常付费 $5")
    eq(s["rerollCost"], RC.REROLL_BASE + RC.REROLL_STEP, "付费重掷照常 +$1")
    # 换店重置：下一次开店又给 1 次免费
    RC._open_shop(s, CFG)
    eq(s["itemRerollFree"], 1, "换店后额度重置为 1")
    s["money"] = 50
    RC.shop_action(s, CFG, "reroll")
    eq(s["money"], 50, "新店第一次重掷免费")


def t_item_recycle_bag():
    """回收购物袋（2026-11-18 由「首卖 +$8」改为「每次卖 +$4」）：每次卖出
    都在卖价外多拿 $4；无道具对照零漂移。"""
    if _need_it():
        return
    s = mk_it("item_recycle_bag", hand=[C(7, 0)],
              jokers=[{"uid": 1, "id": "rg_jolly"}, {"uid": 2, "id": "rg_sly"}])
    force_shop(s, CFG)
    s["money"] = 10
    jk1 = s["jokers"][0]
    v1 = RC.sell_value_for(s, CFG.get(jk1["id"], {}), jk1)
    RC.shop_action(s, CFG, "sell", jk1["uid"])
    eq(s["money"], 10 + v1 + 4, "第一次卖小丑额外 +$4")
    jk2 = s["jokers"][0]
    v2 = RC.sell_value_for(s, CFG.get(jk2["id"], {}), jk2)
    RC.shop_action(s, CFG, "sell", jk2["uid"])
    eq(s["money"], 10 + v1 + 4 + v2 + 4, "第二次卖小丑继续 +$4（不是一次性）")
    # Campfire 口径：jokersSold 清零不影响「每次 +$4」的新语义
    s["jokersSold"] = 0
    s["jokers"] = [{"uid": 3, "id": "rg_jolly"}]
    v3 = RC.sell_value_for(s, CFG.get("rg_jolly", {}), s["jokers"][0])
    RC.shop_action(s, CFG, "sell", 3)
    eq(s["money"], 10 + v1 + 4 + v2 + 4 + v3 + 4, "jokersSold 清零后照常 +$4")
    # 无道具对照：卖小丑只拿卖价
    s2 = mk(hand=[C(7, 0)], jokers=[{"uid": 1, "id": "rg_jolly"}])
    force_shop(s2, CFG)
    s2["money"] = 10
    v0 = RC.sell_value_for(s2, CFG.get("rg_jolly", {}), s2["jokers"][0])
    RC.shop_action(s2, CFG, "sell", 1)
    eq(s2["money"], 10 + v0, "无道具卖小丑只拿卖价（零漂移对照）")


def t_item_random_common():
    """路人小丑：开局随机注入 1 张 Common 小丑（占正常槽位、走本局池同一管线；
    槽满/池空即停不报错）。"""
    if _need_it():
        return
    s = RC.new_session(12345, "t", CFG, icfg=ICFG, item="item_random_common")
    eq(len(s["jokers"]), 1, "路人小丑：开局 1 张小丑")
    eq(RC._rarity_of(CFG.get(s["jokers"][0]["id"], {})), "common",
       "注入的是 Common 档")
    # 池空：不注入不报错
    s2 = RC.new_session(12345, "t", CFG, icfg=ICFG, item="item_random_common",
                        pool=[])
    eq(s2["jokers"], [], "池空开局不注入")
    # 槽满：不硬塞（引擎 _item_start_inject 走 _can_add_joker 同一口径）
    s3 = RC.new_session(12345, "t", CFG)
    s3["itemId"] = "item_random_common"
    s3["itemDefs"] = RC.item_defs(ICFG)
    for n in range(RC.MAX_JOKERS):
        s3["jokers"].append({"uid": n + 1, "id": "rg_jolly", "g": [0] * 0})
        s3["jokerSeq"] = n + 2
    RC._item_start_inject(s3, CFG)
    eq(len(s3["jokers"]), RC.MAX_JOKERS, "槽满不注入")


def t_item_route():
    """路由层：/api/rogue/items 列表（匿名 403）、/api/rogue/items/buy 全家族
    （成功 / 积分不足 / 未知道具 / 库存满，扣分与库存同事务）、/api/rogue/new
    带 item（携带成功消耗库存 / 库存不够 400 / 挑战局禁带 400 / 缺省零漂移）。"""
    if _need_it():
        return
    # 列表（匿名 403 + 正常 200）
    h0 = _FakeHandler()
    RG.rogue_items(h0, {})
    eq(h0.code, 403, "items 匿名 403")
    _write_gate_state("itr1", _sticker_ids()[:40])
    with LOCK:
        data = load_state()
        data["passes"]["itr1"]["pts"] = 500
        save_state(data)
    h = _FakeHandler()
    RG.rogue_items(h, {"pass": "itr1", "sig": sign("itr1")})
    eq(h.code, 200, "route /api/rogue/items 200")
    eq([x.get("id") for x in h.body.get("items") or []], ITEM_IDS,
       "route 列表按文件行序")
    rec("route 列表行带展示字段（name/price/rarity/droppable/kind）",
        all(x.get("name") and isinstance(x.get("price"), int)
            and x.get("rarity") in ("common", "uncommon")
            and isinstance(x.get("droppable"), bool) and x.get("kind") == "item"
            for x in h.body.get("items") or []))
    eq(h.body.get("owned"), {}, "route owned 初始空")
    eq(h.body.get("pts"), 500, "route pts 下发")
    # 购买成功：扣分 + 库存 +1 同事务（economyLedger 同步记账）
    hb = _FakeHandler()
    RG.rogue_items_buy(hb, {"pass": "itr1", "sig": sign("itr1"),
                            "id": "item_extra_discard"})
    eq(hb.code, 200, "buy 成功 200")
    eq((hb.body or {}).get("owned"), {"item_extra_discard": 1}, "buy 库存 +1")
    eq((hb.body or {}).get("pts"), 420, "buy 扣分 500-80=420")
    eq((hb.body or {}).get("count"), 1, "buy count 回包")
    from gq.store import today
    led = load_state().get("economyLedger", {}).get("Days", {}).get(today(), {})
    eq(led.get("rogue_items", {}).get("Recovered"), 80,
       "economyLedger rogue_items Recovered=80")
    # 积分不足 / 未知道具 / 库存满
    def buy_err(iid, pts=None):
        if pts is not None:
            with LOCK:
                d2 = load_state()
                d2["passes"]["itr1"]["pts"] = pts
                save_state(d2)
        hx = _FakeHandler()
        RG.rogue_items_buy(hx, {"pass": "itr1", "sig": sign("itr1"), "id": iid})
        return hx.code, str((hx.body or {}).get("error"))
    code, msg = buy_err("item_hand_size", pts=10)
    eq(code, 400, "积分不足 400")
    rec("积分不足文案带价格", "积分不够" in msg and "180" in msg, msg)
    code, msg = buy_err("item_nope")
    eq(code, 400, "未知道具 400")
    rec("未知道具文案", "未知道具" in msg, msg)
    with LOCK:
        d3 = load_state()
        d3["passes"]["itr1"]["pts"] = 5000
        d3["passes"]["itr1"]["rogue_items"] = {"item_hand_size": 9}
        save_state(d3)
    code, msg = buy_err("item_hand_size")
    eq(code, 400, "库存满 400")
    rec("库存满文案带上限", "库存已满" in msg and "9" in msg, msg)
    rec("库存满不扣分", load_state()["passes"]["itr1"]["pts"] == 5000)
    # 开局携带：成功消耗库存（2→1→0→400）
    with LOCK:
        d4 = load_state()
        d4["passes"]["itr1"]["pts"] = 500
        d4["passes"]["itr1"]["rogue_items"] = {"item_free_reroll": 2}
        save_state(d4)
    h4 = _FakeHandler()
    RG.rogue_new(h4, {"pass": "itr1", "sig": sign("itr1"),
                      "item": "item_free_reroll"})
    eq(h4.code, 200, "携带开局 200")
    st = (h4.body or {}).get("state") or {}
    eq((st.get("item") or {}).get("id"), "item_free_reroll", "state.item 下发")
    rec("state.item 带展示字段",
        bool((st.get("item") or {}).get("name"))
        and bool((st.get("item") or {}).get("icon")))
    eq(st.get("drop"), None, "state.drop 初始 None")
    eq(load_state()["passes"]["itr1"]["rogue_items"], {"item_free_reroll": 1},
       "开局成功库存 -1（2→1）")
    h5 = _FakeHandler()
    RG.rogue_new(h5, {"pass": "itr1", "sig": sign("itr1"),
                      "item": "item_free_reroll"})
    eq(h5.code, 200, "携带开局 200（1→0）")
    eq(load_state()["passes"]["itr1"]["rogue_items"], {"item_free_reroll": 0},
       "开局成功库存 -1（1→0）")
    h6 = _FakeHandler()
    RG.rogue_new(h6, {"pass": "itr1", "sig": sign("itr1"),
                      "item": "item_free_reroll"})
    eq(h6.code, 400, "库存不够 400")
    rec("库存不够文案", "库存不够" in str((h6.body or {}).get("error")),
        repr(h6.body))
    # 挑战局禁带 / 未知道具开局
    h7 = _FakeHandler()
    RG.rogue_new(h7, {"pass": "itr1", "sig": sign("itr1"),
                      "challenge": "cruelty", "item": "item_free_reroll"})
    eq(h7.code, 400, "挑战局带道具 400")
    rec("挑战局文案", "挑战局不能携带道具" in str((h7.body or {}).get("error")),
        repr(h7.body))
    h8 = _FakeHandler()
    RG.rogue_new(h8, {"pass": "itr1", "sig": sign("itr1"), "item": "item_nope"})
    eq(h8.code, 400, "开局未知道具 400")
    # 缺省开局零漂移
    h9 = _FakeHandler()
    RG.rogue_new(h9, {"pass": "itr1", "sig": sign("itr1")})
    st9 = (h9.body or {}).get("state") or {}
    eq(h9.code, 200, "缺省开局 200")
    eq(st9.get("item"), None, "缺省开局 state.item None")
    eq(st9.get("drop"), None, "缺省开局 state.drop None")


def t_item_drop():
    """掉落：确定性（seed 派生、同局重算一致）、掉落池只含 droppable、
    主局掉率高于普通局、终局结算写入库存 + 战报「掉落：xxx」+ log extra、
    认输不掉落、库存满不掉、弃局（不结算）不掉。"""
    if _need_it():
        return
    defs = RC.item_defs(ICFG)
    droppable = {i for i, d in defs.items() if d.get("droppable")}
    # 确定性
    sd = 424242
    eq(RC.item_drop_pick({"seed": sd}, defs),
       RC.item_drop_pick({"seed": sd}, defs), "同 seed 重算一致（确定性）")
    eq(RC.item_drop_pick({"seed": sd, "cleared3": True}, defs),
       RC.item_drop_pick({"seed": sd, "cleared3": True}, defs),
       "cleared3 同 seed 重算一致")
    # 掉落池只含 droppable（手牌夹不掉）；无 seed / 空池不掉
    got = {RC.item_drop_pick({"seed": x}, defs) for x in range(1, 4001)}
    rec("掉落池 = droppable 集合（手牌夹不掉）",
        got - {""} and (got - {""}) <= droppable, repr(got - {""}))
    eq(RC.item_drop_pick({"seed": sd}, {}), "", "空池不掉")
    # 主局掉率更高：存在「普通不掉、打穿掉」的 seed，且 4000 seed 统计掉率
    # 明显高于 15% 档（派生 35% 档）
    sd2 = _scan_seed(lambda x: not RC.item_drop_pick({"seed": x}, defs)
                     and RC.item_drop_pick({"seed": x, "cleared3": True}, defs))
    rec("存在普通不掉 / 打穿掉的 seed（sd=%d）" % sd2, True)
    plain = sum(1 for x in range(1, 4001) if RC.item_drop_pick({"seed": x}, defs))
    clear = sum(1 for x in range(1, 4001)
                if RC.item_drop_pick({"seed": x, "cleared3": True}, defs))
    rec("打穿主局掉率显著更高（%d/4000 vs %d/4000）" % (clear, plain),
        clear > plain and plain > 400 and clear > plain * 1.8,
        "plain=%.1f%% clear=%.1f%%" % (plain / 40.0, clear / 40.0))
    # 终局结算（play over 路径）：掉落写库存 + 战报 + log extra
    playlog_path = os.environ.get("GQ_PLAYLOG") or ""
    drop_sd = _scan_seed(lambda x: RC.item_drop_pick({"seed": x}, defs)
                         == "item_recycle_bag")
    _write_gate_state("itd1", _sticker_ids()[:40])
    h1 = _call_new("itd1")
    tok1 = (h1.body or {}).get("token")
    with LOCK:
        data = load_state()
        s = RG._sessions(data).get(tok1)
        s["seed"] = drop_sd
        s["phase"] = "over"
        s["over"] = True
        RG._settle_over(data, s)
        save_state(data)
    data = load_state()
    eq((data["passes"]["itd1"].get("rogue_items") or {})
       .get("item_recycle_bag"), 1, "终局掉落写入账号库存")
    rec("战报带「掉落：回收购物袋」",
        any(r.get("pid") == "itd1" and "掉落：回收购物袋" in str(r.get("txt") or "")
            for r in data.get("reports", [])),
        repr([r.get("txt") for r in data.get("reports", [])
              if r.get("pid") == "itd1"]))
    rec("log_play extra drop=item_recycle_bag",
        _plays_row_has(playlog_path, "itd1", "drop", "item_recycle_bag"))
    # 终局回包形状：public_state.drop 下发（断线恢复可重画掉落行）
    with LOCK:
        data = load_state()
        st = RG.public_state(RG._sessions(data).get(tok1))
    eq((st.get("drop") or {}).get("name"), "回收购物袋",
       "public_state.drop 终局掉落行下发")
    eq((st.get("item")), None, "public_state.item 没带道具 = None")
    # 幂等：重复结算不再掉（settled 护栏）
    n_before = (load_state()["passes"]["itd1"].get("rogue_items") or {}) \
        .get("item_recycle_bag")
    with LOCK:
        data = load_state()
        s = RG._sessions(data).get(tok1)
        RG._settle_over(data, s)
        save_state(data)
    eq((load_state()["passes"]["itd1"].get("rogue_items") or {})
       .get("item_recycle_bag"), n_before, "重复结算不掉（幂等护栏）")
    # 认输不掉落：同一个必掉 seed，conceded=True 无库存无 drop 标记
    _write_gate_state("itd2", _sticker_ids()[:40])
    h2 = _call_new("itd2")
    tok2 = (h2.body or {}).get("token")
    with LOCK:
        data = load_state()
        s2 = RG._sessions(data).get(tok2)
        s2["seed"] = drop_sd
        s2["phase"] = "over"
        s2["over"] = True
        RG._settle_over(data, s2, conceded=True)
        save_state(data)
    eq(load_state()["passes"]["itd2"].get("rogue_items"), None,
       "认输不掉落（库存不动）")
    rec("log_play 认输局 drop 为空",
        _plays_row_has(playlog_path, "itd2", "drop", ""))
    # 主局掉率更高（走真实结算路径）：普通局必不掉的 seed，cleared3 后必掉
    _write_gate_state("itd3", _sticker_ids()[:40])
    h3 = _call_new("itd3")
    tok3 = (h3.body or {}).get("token")
    with LOCK:
        data = load_state()
        s3 = RG._sessions(data).get(tok3)
        s3["seed"] = sd2                     # 普通不掉 / cleared3 掉
        s3["phase"] = "over"
        s3["over"] = True
        RG._settle_over(data, s3)            # 未打穿 → 不掉
        save_state(data)
    eq(load_state()["passes"]["itd3"].get("rogue_items"), None,
       "同 seed 未打穿主局不掉")
    with LOCK:
        data = load_state()
        s3 = RG._sessions(data).get(tok3)
        s3["settled"] = False                # 重开结算（仅测试推演 cleared3 分支）
        s3["cleared3"] = True
        RG._settle_over(data, s3)
        save_state(data)
    rec("打穿主局后结算掉落（35% 档）",
        any(n for n in (load_state()["passes"]["itd3"].get("rogue_items")
                        or {}).values()),
        repr(load_state()["passes"]["itd3"].get("rogue_items")))
    # 库存满不掉：9 个同类道具占满后结算不超上限
    drop_sd2 = _scan_seed(lambda x: RC.item_drop_pick({"seed": x}, defs)
                          == "item_extra_discard")
    _write_gate_state("itd4", _sticker_ids()[:40])
    h4 = _call_new("itd4")
    tok4 = (h4.body or {}).get("token")
    with LOCK:
        data = load_state()
        d4 = data["passes"]["itd4"]
        d4["rogue_items"] = {"item_extra_discard": 9}
        s4 = RG._sessions(data).get(tok4)
        s4["seed"] = drop_sd2
        s4["phase"] = "over"
        s4["over"] = True
        RG._settle_over(data, s4)
        save_state(data)
    eq(load_state()["passes"]["itd4"].get("rogue_items"),
       {"item_extra_discard": 9}, "库存满不掉（不超上限）")
    # 路由级：play 打到自然终局，回包 state 直接带 drop（2026-11-18 实测修复：
    # 终局回包 state 若是结算前快照会漏掉落行，前端终局屏拿不到）
    _write_gate_state("itd5", _sticker_ids()[:40])
    h5 = _call_new("itd5")
    tok5 = (h5.body or {}).get("token")
    with LOCK:
        data = load_state()
        s5 = RG._sessions(data).get(tok5)
        s5["seed"] = drop_sd                   # 普通局必掉 seed
        s5["blindReq"] = 10 ** 12              # 打不穿：4 手用完即终局
        save_state(data)
    last = None
    for _ in range(4):
        last = _FakeHandler()
        RG.rogue_play(last, {"token": tok5, "cards": [0, 1, 2, 3, 4]})
        if (last.body or {}).get("over"):
            break
    eq(last.code, 200, "play 打到终局 200")
    drop_pub = ((last.body or {}).get("state") or {}).get("drop") or {}
    eq(drop_pub.get("name"), "回收购物袋",
       "终局 play 回包 state.drop 下发（结算后重算）")
    rec("终局回包 top-level over=true",
        bool((last.body or {}).get("over")))


def t_item_compat():
    """旧会话零漂移：无 item* 字段的会话全部挂点原样；带道具会话与同 seed
    无道具会话只差挂点。"""
    if _need_it():
        return
    s = mk([C(7, 0)])
    eq(RC.effective_discards(s, CFG), 3, "旧会话弃牌 3（零漂移）")
    eq(RC.effective_hand_size(s, CFG), 8, "旧会话手牌 8（零漂移）")
    eq(RC.item_sell_bonus(s), 0, "旧会话卖小丑无加成")
    s2 = RC.new_session(12345, "t", CFG)   # 引擎单测口径（不传 icfg）
    eq(s2.get("itemId"), "", "引擎单测开局 itemId 空")
    eq(s2["discards"], 3, "引擎单测开局弃牌 3")
    eq(RC.item_reroll_spec(s2), 0, "引擎单测无免费重掷")
    s2["itemRerollFree"] = 0               # 与 shop_action 读法一致兜底
    force_shop(s2, CFG)
    s2["money"] = 50
    RC.shop_action(s2, CFG, "reroll")
    eq(s2["money"], 50 - RC.REROLL_BASE, "旧会话重掷照常付费")


def t_item_ui():
    """前端最小入口的静态检查（同 t_cc_ui 纪律）：开局页入口/商城弹层/购买
    loading/局内徽章/终局掉落行/new 提交带 item/挑战锁定/CSS。"""
    if _need_it():
        return
    src = open(os.path.join(ROOT, "js", "rogue.js"), encoding="utf-8").read()
    rec("ui 开局页道具入口（pick + 商城弹层 + 列表加载）",
        "act:'itempick'" in src and "rgPaintItems(" in src
        and "rgLoadItems(" in src and "rgItemPickHtml(!!chd)" in src)
    rec("ui 商城弹层（购买/携带/取消携带/库存上限）",
        'data-rgact="itembuy"' in src and 'data-rgact="itemtake"' in src
        and "取消携带" in src and "RG_ITEM_CAP" in src)
    rec("ui 购买 loading/禁用态（itemBusy 防连点重复扣分）",
        "itemBusy" in src and "购买中…" in src)
    rec("ui 局内徽章 + 终局掉落行",
        "rgItemBadge(st.item)" in src and "st.drop" in src and "掉落" in src)
    rec("ui new 提交带 item（挑战选中不传）",
        "item:(RG.challengeSel?'':(RG.itemSel||''))" in src)
    rec("ui 携带选择存本地（gq-rogue-item）", "gq-rogue-item" in src)
    rec("ui 挑战选中锁定道具入口", "lockTip:'挑战局不能携带道具" in src
        and "挑战局不能携带道具" in src)
    rec("ui mock 商城离线可用", "MOCK_ITEMS" in src and "items/buy" in src)
    html = open(os.path.join(ROOT, "index.html"), encoding="utf-8").read()
    rec("css 道具商城样式",
        ".rg2-itemgrid" in html and ".rg2-itemcard" in html
        and ".rg2-itemops" in html and ".rg2-itemrar" in html)


# ---------- RW 难度奖励层（2026-11-18）：首通积分 / 成就 / 掉落稀有度权重 /
# 纯净局标记。口径：首通只在自然终局（非认输）结算，一次性不进曲线；发放与
# 记 key（passes.pid.rogue_rewards）同一事务；重复通关只展示不发。 ----------

RW_TIER = {"the_omelette": 150, "fifteen_minute_city": 60, "rich_get_richer": 100,
           "on_a_knifes_edge": 60, "x_ray_vision": 60, "mad_world": 100,
           "luxury_tax": 60, "non_perishable": 100, "medusa": 100,
           "double_or_nothing": 100, "typecast": 150, "inflation": 100,
           "bram_poker": 100, "fragile": 100, "monolith": 60, "blast_off": 150,
           "five_card_draw": 60, "golden_needle": 150, "cruelty": 100,
           "jokerless": 150, "long_night": 150}
RW_STAKE_PTS = {1: 20, 2: 50, 3: 70, 4: 90, 5: 120, 6: 160, 7: 220}


def _rw_settle(pid, token, conceded=False, **over):
    """取会话 → 按 over 补字段 → 走真实 _settle_over（与线上同一结算路径）。
    返回结算后的 session（锁内已结算，state 需重开锁读）。"""
    with LOCK:
        data = load_state()
        s = RG._sessions(data).get(token)
        s["phase"] = "over"
        s["over"] = True
        for k, v in over.items():
            s[k] = v
        gain = RG._settle_over(data, s, conceded=conceded)
        save_state(data)
    return s, gain


def _rw_pub(token):
    with LOCK:
        data = load_state()
        return RG.public_state(RG._sessions(data).get(token))


def _rw_ledger_issued(cat="rogue_rewards"):
    """当日 economyLedger 指定分类 Issued（无记账 = 0；v4 增 rogue_bounty）。"""
    from gq.store import today
    with LOCK:
        data = load_state()
    days = (data.get("economyLedger") or {}).get("Days") or {}
    row = (days.get(today()) or {}).get(cat) or {}
    return int(row.get("Issued") or 0)


def _need_rw():
    if not FILE_CH or not any("reward_pts" in c for c in FILE_CH):
        skip("难度奖励层组", "data/rogue_challenges.json 尚无 reward_pts")
        return True
    return False


def t_rw_data():
    """RW 数据口径：21 个挑战全部带 reward_pts ∈ {60,100,150}（分档 6/9/6，
    与任务拍板表一致）、challenge_defs 快照透传、/api/rogue/challenges 行带
    reward_pts（开局页「首通 +N」的数据源）。"""
    if _need_rw():
        return
    eq([c.get("id") for c in FILE_CH], CH_IDS, "RW/挑战 21 行 id 顺序不变")
    for c in FILE_CH:
        eq(c.get("reward_pts"), RW_TIER[c["id"]],
           "RW/challenge %s reward_pts=%s" % (c["id"], RW_TIER[c["id"]]))
    dist = {p: sum(1 for c in FILE_CH if c.get("reward_pts") == p)
            for p in (60, 100, 150)}
    eq(dist, {60: 6, 100: 9, 150: 6}, "RW/分档 6 简单 / 9 中等 / 6 高难")
    # 引擎快照透传（reward_pts 不在 rules 词表内，走独立键）
    snap = RC.challenge_defs(CHCFG)
    for cid, pts in RW_TIER.items():
        eq(snap[cid].get("reward_pts"), pts,
           "RW/challenge_defs 快照透传 %s" % cid)
    # 坏值兜 0（宁缺勿假，不给首通分）
    bad = RC.challenge_defs({"x": {"id": "x", "reward_pts": "bad"}})
    eq(bad["x"]["reward_pts"], 0, "RW/reward_pts 坏值兜 0")
    # 会话快照与 route 列表
    s = RC.new_session(42, "t", CFG, chcfg=CHCFG, challenge="blast_off")
    eq(RC.challenge_info(s).get("reward_pts"), 150, "RW/会话 challenge_info 带 reward_pts")
    h = _FakeHandler()
    RG.rogue_challenges(h, {})
    rows = (h.body or {}).get("challenges") or []
    eq(len(rows), len(CH_IDS), "RW/route 列表 21 行")
    rec("RW/route 行带 reward_pts",
        all(r.get("reward_pts") == RW_TIER[r.get("id")] for r in rows))


def t_rw_stake_first():
    """赌注首通（真实结算路径）：红/绿/紫/金一次性 +20/+50/+120/+220 + 记
    key + economyLedger；白色不发不建账；重复通关只展示（first=False）不发；
    认输不发不记 st；st rogue_stake_clear 只认打穿主局且认输不写。"""
    if _need_rw():
        return
    _write_gate_state("rw1", _sticker_ids()[:40])
    led0 = _rw_ledger_issued()
    led_b0 = _rw_ledger_issued("rogue_bounty")   # v4 直接发分类基线
    got = {}
    for sid, num in (("red", 1), ("green", 2), ("purple", 5), ("gold", 7)):
        h = _FakeHandler()
        RG.rogue_new(h, {"pass": "rw1", "sig": sign("rw1"), "stake": sid})
        eq(h.code, 200, "RW/stake %s 开局 200" % sid)
        tok = ((h.body or {}).get("state") or {}).get("token")
        s, gain = _rw_settle("rw1", tok, cleared3=True, ante=8, blindNo=2)
        key = "stake:%d" % num
        got[key] = 1
        # v4 奖励批：首通行带 kind="first"；首个打穿主局的牌组再发精通 +30
        # （kind="mastery"）；金赌注局另发重复津贴 +150（kind="bounty"）
        want = [{"key": key, "pts": RW_STAKE_PTS[num], "first": True, "kind": "first"}]
        if num == 1:
            want.append({"key": "deck:normal", "pts": 30, "first": True,
                         "kind": "mastery"})
        if num == 7:
            want.append({"key": "bounty:stake:7", "pts": 150, "first": True,
                         "kind": "bounty"})
        eq((s.get("rewards") or []), want,
           "RW/stake %s 首通行 first=True" % sid)
        rec("RW/stake %s 战报带「首通+%d」" % (sid, RW_STAKE_PTS[num]),
            any(r.get("pid") == "rw1" and ("首通+%d" % RW_STAKE_PTS[num]) in str(r.get("txt") or "")
                for r in load_state().get("reports", [])))
        rec("RW/stake %s 战报带高难局标记[赌注]" % sid,
            any(r.get("pid") == "rw1" and "高难局[赌注%s]" % RC.stake_short_name(num)
                in str(r.get("txt") or "")
                for r in load_state().get("reports", [])))
    with LOCK:
        data = load_state()
        rec1 = data["passes"]["rw1"]
    got["deck:normal"] = 1                # v4 牌组精通（首个打穿主局的牌组）
    eq(rec1.get("rogue_rewards"), got, "RW/首通 key 全记账（stake:1/2/5/7+deck）")
    eq(rec1.get("pts"), 410 + 30 + 150, "RW/首通积分一次性到账（410+精通30+津贴150）")
    eq(_rw_ledger_issued() - led0, 410,
       "RW/economyLedger rogue_rewards Issued 同步记账")
    eq(_rw_ledger_issued("rogue_bounty") - led_b0, 180,
       "RW/economyLedger rogue_bounty Issued（津贴150+精通30）")
    st1 = rec1.get("st") or {}
    eq(st1.get("rogue_stake_clear"), 7, "RW/st rogue_stake_clear=7（打穿主局最高赌注）")
    eq(st1.get("rogue_max_hand_pure"), None, "RW/高难局不写 rogue_max_hand_pure")
    # 重复通关（同 key 再结算）：只展示不发
    led1 = _rw_ledger_issued()
    h = _FakeHandler()
    RG.rogue_new(h, {"pass": "rw1", "sig": sign("rw1"), "stake": "gold"})
    tok = ((h.body or {}).get("state") or {}).get("token")
    s, _g = _rw_settle("rw1", tok, cleared3=True, ante=8, blindNo=2)
    eq((s.get("rewards") or []),
       [{"key": "stake:7", "pts": 220, "first": False, "kind": "first"},
        {"key": "bounty:stake:7", "pts": 150, "first": True, "kind": "bounty"}],
       "RW/重复通关 first=False 只展示（津贴照发）")
    eq(_rw_ledger_issued() - led1, 0, "RW/重复通关不发首通分（账本不动）")
    eq(_rw_ledger_issued("rogue_bounty") - led_b0, 330,
       "RW/重复局 rogue_bounty 累计（180+150）")
    eq(_rw_pub(tok).get("rewards"), s.get("rewards"), "RW/state.rewards 下发")
    # 白色赌注：打穿也不发、不建 rogue_rewards、纯净局标记
    _write_gate_state("rw0", _sticker_ids()[:40])
    h = _FakeHandler()
    RG.rogue_new(h, {"pass": "rw0", "sig": sign("rw0")})
    tok0 = ((h.body or {}).get("state") or {}).get("token")
    eq(_rw_pub(tok0).get("pure"), True, "RW/白赌注+无挑战+无合约+无道具 = 纯净局")
    s0, _ = _rw_settle("rw0", tok0, cleared3=True, ante=8, blindNo=2, maxHand=99999)
    with LOCK:
        data = load_state()
        rec0 = data["passes"]["rw0"]
    eq(s0.get("rewards") or [],
       [{"key": "deck:normal", "pts": 30, "first": True, "kind": "mastery"},
        {"key": "pure", "pts": 100, "first": True, "kind": "pure"}],
       "RW/白色无首通行（但发牌组精通 + 纯净局奖励）")
    rec("RW/白色 rogue_rewards 只记 deck/pure（无赌注/挑战/合约 key）",
        rec0.get("rogue_rewards") == {"deck:normal": 1, "pure": 1},
        repr(rec0.get("rogue_rewards")))
    rec("RW/白色战报无高难标记、无首通字样",
        all("高难局" not in str(r.get("txt") or "") and "首通" not in str(r.get("txt") or "")
            for r in data.get("reports", []) if r.get("pid") == "rw0"))
    eq((rec0.get("st") or {}).get("rogue_max_hand_pure"), 99999,
       "RW/纯净局写 rogue_max_hand_pure")
    eq((rec0.get("st") or {}).get("rogue_stake_clear"), 0,
       "RW/白色打穿 rogue_stake_clear=0（真实记录，成就判定 >=2 不触发）")
    # 认输：金色打穿 + 认输 → 不发不记（separate pid 保证账面干净）
    _write_gate_state("rw1c", _sticker_ids()[:40])
    h = _FakeHandler()
    RG.rogue_new(h, {"pass": "rw1c", "sig": sign("rw1c"), "stake": "gold"})
    tokc = ((h.body or {}).get("state") or {}).get("token")
    sc, _ = _rw_settle("rw1c", tokc, conceded=True, cleared3=True, ante=8, blindNo=2)
    with LOCK:
        data = load_state()
        recc = data["passes"]["rw1c"]
    eq(sc.get("rewards") or [], [], "RW/认输无首通行")
    rec("RW/认输不建 rogue_rewards", "rogue_rewards" not in recc)
    eq((recc.get("st") or {}).get("rogue_stake_clear"), None,
       "RW/认输不写 rogue_stake_clear（认输不算打穿）")


def t_rw_challenge_first():
    """挑战首通：blast_off（clear3 目标 150）达成发 +150 + key + done 统计；
    重复只发津贴；未达成（目标没到）不发；depth 目标（long_night）同口径；
    认输不发。v4：blast_off/long_night 数据档位为 gold → 首通取消、只发津贴
    +200/次（bounty 每次达标局都发）。"""
    if _need_rw():
        return
    _write_gate_state("rw2", _sticker_ids()[:40])
    led0 = _rw_ledger_issued()
    led_b0 = _rw_ledger_issued("rogue_bounty")
    h = _FakeHandler()
    RG.rogue_new(h, {"pass": "rw2", "sig": sign("rw2"), "challenge": "blast_off"})
    eq(h.code, 200, "RW/challenge 开局 200")
    tok = ((h.body or {}).get("state") or {}).get("token")
    s, _ = _rw_settle("rw2", tok, cleared3=True, ante=8, blindNo=2)
    eq((s.get("rewards") or []),
       [{"key": "bounty:challenge:blast_off", "pts": 200, "first": True,
         "kind": "bounty"},
        {"key": "deck:normal", "pts": 30, "first": True, "kind": "mastery"}],
       "RW/blast_off 金档只有津贴 +200（首通取消，精通照发）")
    with LOCK:
        data = load_state()
        rec2 = data["passes"]["rw2"]
    eq(rec2.get("rogue_rewards"), {"deck:normal": 1}, "RW/金档挑战不记首通 key")
    eq(_rw_ledger_issued() - led0, 0, "RW/金档挑战无首通积分（rogue_rewards 不动）")
    eq(_rw_ledger_issued("rogue_bounty") - led_b0, 200 + 30,
       "RW/金档挑战津贴+精通入 rogue_bounty")
    st2 = rec2.get("st") or {}
    eq(st2.get("rogue_challenge_done"), ["blast_off"], "RW/done 列表记 blast_off")
    eq(st2.get("rogue_challenge_done_n"), 1, "RW/done_n=1")
    rec("RW/挑战首通战报带高难标记[挑战·名]",
        any("高难局[挑战·冲出大气层]" in str(r.get("txt") or "")
            for r in data.get("reports", []) if r.get("pid") == "rw2"))
    # depth 目标：long_night depth>=12 算赢（目标达成即可，无需打穿主局）
    h = _FakeHandler()
    RG.rogue_new(h, {"pass": "rw2", "sig": sign("rw2"), "challenge": "long_night"})
    tok = ((h.body or {}).get("state") or {}).get("token")
    s, _ = _rw_settle("rw2", tok, depth=12)
    eq((s.get("rewards") or []),
       [{"key": "bounty:challenge:long_night", "pts": 200, "first": True,
         "kind": "bounty"}],
       "RW/long_night depth 目标达成（金档只发津贴 200）")
    with LOCK:
        data = load_state()
        st2 = data["passes"]["rw2"].get("st") or {}
    eq(st2.get("rogue_challenge_done"), ["blast_off", "long_night"],
       "RW/done 列表去重并集")
    eq(st2.get("rogue_challenge_done_n"), 2, "RW/done_n=2")
    # 未达成不发（blast_off 没打穿主局）
    h = _FakeHandler()
    RG.rogue_new(h, {"pass": "rw2", "sig": sign("rw2"), "challenge": "blast_off"})
    tok = ((h.body or {}).get("state") or {}).get("token")
    s, _ = _rw_settle("rw2", tok)          # 自然终局但 cleared3=False → chWon=False
    eq(s.get("rewards") or [], [], "RW/挑战未达成无首通行")
    eq(_rw_pub(tok).get("chWon"), False, "RW/未达成 chWon=False")
    # depth 没到也不发
    h = _FakeHandler()
    RG.rogue_new(h, {"pass": "rw2", "sig": sign("rw2"), "challenge": "long_night"})
    tok = ((h.body or {}).get("state") or {}).get("token")
    s, _ = _rw_settle("rw2", tok, depth=11)
    eq(s.get("rewards") or [], [], "RW/depth 目标未到不发")
    # 重复完成同挑战：done 列表不重复、首通不发（金档已取消）、津贴照发
    h = _FakeHandler()
    RG.rogue_new(h, {"pass": "rw2", "sig": sign("rw2"), "challenge": "blast_off"})
    tok = ((h.body or {}).get("state") or {}).get("token")
    led1 = _rw_ledger_issued()
    s, _ = _rw_settle("rw2", tok, cleared3=True, ante=8, blindNo=2)
    eq((s.get("rewards") or []),
       [{"key": "bounty:challenge:blast_off", "pts": 200, "first": True,
         "kind": "bounty"}],
       "RW/重复挑战只发津贴（无首通行）")
    eq(_rw_ledger_issued() - led1, 0, "RW/重复挑战不发首通分")
    with LOCK:
        data = load_state()
        st2 = data["passes"]["rw2"].get("st") or {}
    eq((st2.get("rogue_challenge_done"), st2.get("rogue_challenge_done_n")),
       (["blast_off", "long_night"], 2), "RW/done 列表去重不涨")
    # 认输不发
    _write_gate_state("rw2c", _sticker_ids()[:40])
    h = _FakeHandler()
    RG.rogue_new(h, {"pass": "rw2c", "sig": sign("rw2c"), "challenge": "blast_off"})
    tok = ((h.body or {}).get("state") or {}).get("token")
    sc, _ = _rw_settle("rw2c", tok, conceded=True, cleared3=True, ante=8, blindNo=2)
    with LOCK:
        data = load_state()
        recc = data["passes"]["rw2c"]
    eq(sc.get("rewards") or [], [], "RW/认输无挑战首通")
    rec("RW/认输不建 rogue_rewards / 不写 done",
        "rogue_rewards" not in recc
        and not ((recc.get("st") or {}).get("rogue_challenge_done_n")))


def t_rw_cc_first():
    """合约首通：Lv3 +80（depth>=4）；Lv4 +120；Lv6+ 首通取消改津贴 +20×风险；
    Lv5 首通 +200（key cc:5 未被 Lv6 占用）；depth<4 不发；认输不发；
    st rogue_cc_risk_best 只认自然终局。"""
    if _need_rw():
        return
    _write_gate_state("rw3", _sticker_ids()[:40])
    led0 = _rw_ledger_issued()
    led_b0 = _rw_ledger_issued("rogue_bounty")
    # Lv3（cc_money_zero 1 + cc_discard_down 2）depth=4 → +80, key cc:3
    h = _FakeHandler()
    RG.rogue_new(h, {"pass": "rw3", "sig": sign("rw3"),
                     "cc": {"debuffs": ["cc_money_zero", "cc_discard_down"],
                            "buffs": [], "specialty": ""}})
    eq(((h.body or {}).get("state") or {}).get("cc", {}).get("risk"), 3,
       "RW/合约 Lv.3 开局")
    tok = ((h.body or {}).get("state") or {}).get("token")
    s, _ = _rw_settle("rw3", tok, depth=4)
    eq((s.get("rewards") or []),
       [{"key": "cc:3", "pts": 80, "first": True, "kind": "first"}],
       "RW/Lv3 首通 +80")
    # depth<4 不发（同 pid 新局 Lv4 depth=3）
    h = _FakeHandler()
    RG.rogue_new(h, {"pass": "rw3", "sig": sign("rw3"),
                     "cc": {"debuffs": ["cc_money_zero", "cc_boss_up"],
                            "buffs": [], "specialty": ""}})
    tok = ((h.body or {}).get("state") or {}).get("token")
    s, _ = _rw_settle("rw3", tok, depth=3)
    eq(s.get("rewards") or [], [], "RW/depth<4 不发（Lv4 depth3）")
    # Lv4 depth=4 → +120, key cc:4
    h = _FakeHandler()
    RG.rogue_new(h, {"pass": "rw3", "sig": sign("rw3"),
                     "cc": {"debuffs": ["cc_money_zero", "cc_boss_up"],
                            "buffs": [], "specialty": ""}})
    tok = ((h.body or {}).get("state") or {}).get("token")
    s, _ = _rw_settle("rw3", tok, depth=4)
    eq((s.get("rewards") or []),
       [{"key": "cc:4", "pts": 120, "first": True, "kind": "first"}],
       "RW/Lv4 首通 +120")
    # Lv6 → 首通取消（v4 §5.2），只发津贴 20×6=120
    h = _FakeHandler()
    RG.rogue_new(h, {"pass": "rw3", "sig": sign("rw3"),
                     "cc": {"debuffs": ["cc_joker_slot_down", "cc_discard_down"],
                            "buffs": [], "specialty": ""}})
    tok = ((h.body or {}).get("state") or {}).get("token")
    s, _ = _rw_settle("rw3", tok, depth=6)
    eq((s.get("rewards") or []),
       [{"key": "bounty:cc:6", "pts": 120, "first": True, "kind": "bounty"}],
       "RW/Lv6 只有津贴 +120（首通取消）")
    # Lv5 再来：key cc:5 未被 Lv6 占用 → 首通 +200 照发（无津贴，risk<6）；
    # depth 7 = 过首通 depth 线但不到里程碑（<8），避免混入保底道具记账
    h = _FakeHandler()
    RG.rogue_new(h, {"pass": "rw3", "sig": sign("rw3"),
                     "cc": {"debuffs": ["cc_boss_up", "cc_discard_down"],
                            "buffs": [], "specialty": ""}})
    tok = ((h.body or {}).get("state") or {}).get("token")
    led1 = _rw_ledger_issued()
    s, _ = _rw_settle("rw3", tok, depth=7)
    eq((s.get("rewards") or []),
       [{"key": "cc:5", "pts": 200, "first": True, "kind": "first"}],
       "RW/Lv5 首通 +200 保留（cc:5 未被 Lv6 占用）")
    eq(_rw_ledger_issued() - led1, 200, "RW/Lv5 首通发放")
    with LOCK:
        data = load_state()
        rec3 = data["passes"]["rw3"]
        st3 = rec3.get("st") or {}
    eq(rec3.get("rogue_rewards"),
       {"cc:3": 1, "cc:4": 1, "cc:5": 1}, "RW/合约首通 key 记账（3/4/5）")
    eq(_rw_ledger_issued() - led0, 80 + 120 + 200, "RW/合约首通积分合计 +400")
    eq(_rw_ledger_issued("rogue_bounty") - led_b0, 120,
       "RW/合约津贴入 rogue_bounty（Lv6 120）")
    eq(st3.get("rogue_cc_risk_best"), 6, "RW/st rogue_cc_risk_best=6")
    # 认输：不发不记、不写 risk_best
    _write_gate_state("rw3c", _sticker_ids()[:40])
    h = _FakeHandler()
    RG.rogue_new(h, {"pass": "rw3c", "sig": sign("rw3c"),
                     "cc": {"debuffs": ["cc_boss_up", "cc_discard_down"],
                            "buffs": [], "specialty": ""}})
    tok = ((h.body or {}).get("state") or {}).get("token")
    sc, _ = _rw_settle("rw3c", tok, conceded=True, depth=9)
    with LOCK:
        data = load_state()
        recc = data["passes"]["rw3c"]
    eq(sc.get("rewards") or [], [], "RW/认输无合约首通")
    rec("RW/认输不建 rogue_rewards / 不写 risk_best",
        "rogue_rewards" not in recc
        and (recc.get("st") or {}).get("rogue_cc_risk_best") is None)


def t_rw_stake_combo():
    """组合局：金色赌注 + 金档挑战（blast_off 自带 clear3 目标）——赌注首通
    220 + 金赌注津贴 150 + 金档挑战津贴 200（首通取消）+ 牌组精通 30；
    战报「首通+220，津贴+350」；掉落与首通互不干扰。"""
    if _need_rw():
        return
    _write_gate_state("rw4", _sticker_ids()[:40])
    led0 = _rw_ledger_issued()
    led_b0 = _rw_ledger_issued("rogue_bounty")
    h = _FakeHandler()
    RG.rogue_new(h, {"pass": "rw4", "sig": sign("rw4"),
                     "stake": "gold", "challenge": "blast_off"})
    eq(h.code, 200, "RW/赌注+挑战组合开局 200")
    tok = ((h.body or {}).get("state") or {}).get("token")
    s, _ = _rw_settle("rw4", tok, cleared3=True, ante=8, blindNo=2)
    eq([x["key"] for x in (s.get("rewards") or [])],
       ["stake:7", "bounty:stake:7", "bounty:challenge:blast_off",
        "deck:normal"], "RW/组合局行序（首通→津贴→精通）")
    eq(sum(x["pts"] for x in (s.get("rewards") or [])), 220 + 150 + 200 + 30,
       "RW/组合局直发合计 +600")
    rec("RW/组合局战报带「首通+220，津贴+380」与高难标记",
        any("首通+220" in str(r.get("txt") or "")
            and "津贴+380" in str(r.get("txt") or "")
            and "高难局[赌注金·挑战·冲出大气层]" in str(r.get("txt") or "")
            for r in load_state().get("reports", []) if r.get("pid") == "rw4"))
    eq(_rw_ledger_issued() - led0, 220, "RW/组合局首通记账")
    eq(_rw_ledger_issued("rogue_bounty") - led_b0, 150 + 200 + 30,
       "RW/组合局直接发记账（津贴350+精通30）")
    rec("RW/log_play extra 带 stake/challenge/pure",
        _plays_row_has(os.environ.get("GQ_PLAYLOG") or "", "rw4", "challenge", "blast_off")
        and _plays_row_has(os.environ.get("GQ_PLAYLOG") or "", "rw4", "stake", 7)
        and _plays_row_has(os.environ.get("GQ_PLAYLOG") or "", "rw4", "pure", False))


def t_rw_achievements():
    """成就触发：赌注绿/紫/金（rogue_stake_clear ≥2/5/7）、挑战 5/10/20
    （done_n）、合约 3/5（risk_best）；低阈值不提前触发、check_ach 幂等。"""
    if _need_rw():
        return
    data = {"users": {"u_rwa": {"pass": "rwa"}}}
    rec_a = pass_record(data, "rwa")

    def unlocked(st_over):
        rec_a.setdefault("st", {}).update(st_over)
        got = check_ach(data, "rwa", rec_a)
        return got

    # 里程碑精确触发（一次把三个 st 全拉到顶 → 8 枚全开）
    got = unlocked({"rogue_stake_clear": 7, "rogue_challenge_done_n": 20,
                    "rogue_cc_risk_best": 5})
    for name in ("加档起步", "紫到发光", "金光护体", "挑战常客", "挑战专业户",
                 "挑战全制霸", "合约接单", "合约顶配"):
        rec("RW/成就「%s」触发" % name, name in got, repr(got))
    # 幂等：再跑不重复播报
    eq(unlocked({}), [], "RW/成就幂等（重复 check 不再播报）")
    # 低阈值不提前：只到绿（2）不触发紫/金
    data2 = {"users": {"u_rwb": {"pass": "rwb"}}}
    rec_b = pass_record(data2, "rwb")
    rec_b.setdefault("st", {}).update({"rogue_stake_clear": 2,
                                       "rogue_challenge_done_n": 4,
                                       "rogue_cc_risk_best": 2})
    got = check_ach(data2, "rwb", rec_b)
    eq(got, ["加档起步"], "RW/绿赌注只触发「加档起步」")
    # 边界：恰在阈值上触发（挑战 5 / 合约 3）
    rec_b.setdefault("st", {}).update({"rogue_challenge_done_n": 5,
                                       "rogue_cc_risk_best": 3})
    got = check_ach(data2, "rwb", rec_b)
    eq(got, ["挑战常客", "合约接单"], "RW/挑战 5 与合约 3 边界触发")


def t_rw_drop_weight():
    """掉落稀有度权重：难度 0 = 旧等权 uncommon≈25%（零漂移）；难度升 →
    uncommon 占比升（gold stake+合约 → 65% 封顶）；掉「率」不随难度变；
    两级抽取确定性（同 seed 重算一致）。"""
    if _need_rw():
        return
    defs = RC.item_defs(ICFG)
    s0 = RC.new_session(7, "w0", CFG, scfg=SCFG, stake="white")
    s7 = RC.new_session(7, "w7", CFG, scfg=SCFG, stake="gold")
    eq(RC.difficulty_of(s0), 0, "RW/白赌注 difficulty=0")
    eq(RC.difficulty_of(s7), 7, "RW/金赌注 difficulty=7")
    # 挑战局按 reward_pts 档位折算（blast_off 150 → 3）
    sch = RC.new_session(7, "wc", CFG, chcfg=CHCFG, challenge="blast_off")
    eq(RC.difficulty_of(sch), 3, "RW/挑战局 difficulty=reward_pts 档位")
    eq(RC.drop_uncommon_pct(0), 25, "RW/难度 0 uncommon 占比 25%（旧等权口径）")
    eq(RC.drop_uncommon_pct(7), 65, "RW/难度 7 uncommon 占比 65（封顶）")
    # 确定性：同 seed 同会话形状重算一致
    probe0 = dict(s0, seed=424242)
    eq(RC.item_drop_pick(probe0, defs), RC.item_drop_pick(probe0, defs),
       "RW/稀有度抽取确定性（同 seed 重算一致）")
    # 统计：4000 seed 内掉落总数与难度无关（率不变）；uncommon 占比随难度升
    def stats(sess):
        unc = com = 0
        for x in range(1, 4001):
            d = RC.item_drop_pick(dict(sess, seed=x), defs)
            if not d:
                continue
            if (defs.get(d) or {}).get("rarity") == "uncommon":
                unc += 1
            else:
                com += 1
        return com + unc, unc
    n0, u0 = stats(s0)
    n7, u7 = stats(s7)
    rec("RW/掉落总数不随难度变（率不变）", n0 == n7,
        "n0=%d n7=%d" % (n0, n7))
    p0 = u0 / max(1, n0)
    p7 = u7 / max(1, n7)
    rec("RW/难度 0 uncommon 占比 ≈25%%（旧等权零漂移）", 0.20 <= p0 <= 0.30,
        "p0=%.3f" % p0)
    rec("RW/难度 7 uncommon 占比 ≈65%%（封顶）", 0.58 <= p7 <= 0.72,
        "p7=%.3f" % p7)
    rec("RW/难度升 → uncommon 占比单调升", p7 > p0 + 0.2,
        "p0=%.3f p7=%.3f" % (p0, p7))
    # 挑战局（difficulty 3 → 49%）介于两者之间
    nc, uc = stats(sch)
    pc = uc / max(1, nc)
    rec("RW/挑战局（档位 3）uncommon 占比 ≈49%%", 0.40 <= pc <= 0.58,
        "pc=%.3f" % pc)


def t_rw_compat():
    """旧档零漂移：旧会话（无 rewards/pure 字段、旧 chDefs 快照无 reward_pts）
    求值中性；旧档案结算纯白局不建 rogue_rewards、不写 RW st 键；
    points/st 成就判定对旧档（无 RW 键）恒不触发。"""
    if _need_rw():
        return
    # 旧 chDefs 快照无 reward_pts：挑战达成也不发（pts 0 不进表）
    s = RC.new_session(42, "old", CFG, chcfg=CHCFG, challenge="blast_off")
    s["chDefs"]["blast_off"].pop("reward_pts", None)
    s["cleared3"] = True
    eq(RC.challenge_reward_pts_of(s), 0, "RW/旧快照 reward_pts 兜 0")
    eq(RC.difficulty_of(s), 0, "RW/旧快照 difficulty=0（挑战档位 0）")
    eq(RC.difficulty_reward_keys(s), [], "RW/旧快照挑战达成无首通 key")
    # 旧会话形状：无 rewards/pure → public_state 兜底
    _write_gate_state("rwold", _sticker_ids()[:40])
    h = _FakeHandler()
    RG.rogue_new(h, {"pass": "rwold", "sig": sign("rwold")})
    tok = ((h.body or {}).get("state") or {}).get("token")
    with LOCK:
        data = load_state()
        sold = RG._sessions(data).get(tok)
        sold.pop("rewards", None)
        save_state(data)
    pub = _rw_pub(tok)
    eq(pub.get("rewards"), [], "RW/旧会话 public_state.rewards 兜空表")
    eq(pub.get("pure"), True, "RW/旧会话 pure 兜底按字段现值")
    # 旧档案（无 rogue_rewards / 无 RW st 键）：纯白局结算零漂移
    with LOCK:
        data = load_state()
        data["passes"]["rwold"].pop("rogue_rewards", None)
        data["passes"]["rwold"]["st"] = {"rogue_best_depth": 3}
        save_state(data)
    _rw_settle("rwold", tok, maxHand=50)
    with LOCK:
        data = load_state()
        recold = data["passes"]["rwold"]
    rec("RW/旧档案纯白局结算不建 rogue_rewards", "rogue_rewards" not in recold)
    eq((recold.get("st") or {}).get("rogue_challenge_done_n"), None,
       "RW/旧档案不写挑战 done_n")
    # 旧 st 键不触发新成就（全 0/缺失 = 无解锁）
    from gq.points import check_ach as _ck
    recold["st"]["rogue_max_hand"] = 50
    eq(_ck(data, "rwold", recold), [], "RW/旧档无 RW st 键不触发新成就")


def t_rw_ui():
    """前端静态检查（同 t_cc_ui/t_item_ui 纪律）：终局首通行 + 纯净局行 +
    挑战卡「首通 +N」展示。"""
    if _need_rw():
        return
    src = open(os.path.join(ROOT, "js", "rogue.js"), encoding="utf-8").read()
    rec("ui 终局首通行（rewards 渲染 + first 已领标注）",
        "rgRewardLabel(" in src and "st.rewards" in src
        and "首通奖励" in src and "（已领）" in src)
    rec("ui 纯净局标记", "st.pure" in src and "纯净局" in src)
    rec("ui 挑战卡首通展示（选择弹层 + 入口卡）",
        src.count("首通 +") >= 2 and "d.first_pts" in src)


def t_engine_purity():
    src = open(RC.__file__, encoding="utf-8").read()
    imports = [l.strip() for l in src.splitlines()
               if l.startswith("import ") or l.startswith("from ")]
    eq(imports, [], "purity 引擎零 import（纯标准库内建）")


def t_rogue_concede():
    """2026-11-15：认输按当前深度正常终局结算；非盲注/重复认输拒绝。"""
    _write_gate_state("conc1", _sticker_ids()[:40])
    h = _call_new("conc1")
    eq(h.code, 200, "concede 准备：开局 200")
    tok = (h.body or {}).get("token")
    data = load_state()
    s = data["rogue"]["sessions"][tok]
    s["earned"] = 15
    save_state(data)
    h2 = _FakeHandler()
    RG.rogue_concede(h2, {"token": tok})
    body = h2.body or {}
    eq(h2.code, 200, "concede 盲注中 200")
    eq(body.get("over"), True, "concede 回包 over=true")
    eq((body.get("state") or {}).get("phase"), "over", "concede 后 phase=over")
    data = load_state()
    rec_ = data["passes"]["conc1"]
    eq((rec_.get("st") or {}).get("rogue_best_depth"), 1,
       "concede 记最深抵达")
    rec("concede 返回实际到账（int）", isinstance(body.get("gain"), int),
        "gain=%r" % body.get("gain"))
    rec("低分局不误解锁肉鸽成就",
        not any(str(k).startswith("rg_") for k in (rec_.get("ach") or [])),
        "ach=%r" % (rec_.get("ach"),))
    h3 = _FakeHandler()
    RG.rogue_concede(h3, {"token": tok})
    rec("concede 重复调用拒绝（已终局）",
        h3.code == 400 and "不能认输" in str((h3.body or {}).get("error")),
        repr(h3.body))
    # 高局：深度 18 + 单手 6000 + 清三章 → 三枚 rg_ 成就
    _write_gate_state("conc2", _sticker_ids()[:40])
    h4 = _call_new("conc2")
    tok2 = (h4.body or {}).get("token")
    data = load_state()
    s2 = data["rogue"]["sessions"][tok2]
    s2["depth"] = 18
    s2["maxHand"] = 100_000_000_000_000
    s2["cleared3"] = True
    s2["earned"] = 50
    save_state(data)
    h5 = _FakeHandler()
    RG.rogue_concede(h5, {"token": tok2})
    data = load_state()
    ach = set((data["passes"]["conc2"].get("ach") or []))
    rec("高局终局解锁四枚肉鸽成就（含金铭牌；v4：endless5 重标 27 不再被 18 层触发，"
        "1e10 铜铭牌随 1e14 一并解锁）",
        {"rg_clear3", "rg_hand5000", "rg_hand1e10", "rg_hand1e14"} <= ach,
        "ach=%r" % sorted(ach))
    eq((data["passes"]["conc2"].get("st") or {}).get("rogue_max_hand"),
       100_000_000_000_000, "终局落 st 单手最高分")


def t_rogue_hand_highlight():
    """单次最高伤害快照：抓出牌前小丑/等级/牌组 + 本手牌 + breakdown；
    终局随 rogue_max_hand 落到档案，旧记录无快照时返回 None。"""
    _write_gate_state("hl1", _sticker_ids()[:40])
    h = _call_new("hl1")
    tok = (h.body or {}).get("token")
    data = load_state()
    s = data["rogue"]["sessions"][tok]
    s["hand"] = [C(7, 0), C(7, 1), C(3, 2), C(5, 3), C(9, 0)]
    s["jokers"] = [{"uid": 1, "id": "rg_jolly", "g": []}]
    s["blindReq"] = 10 ** 9
    s["maxHand"] = 0
    s.pop("maxHandHl", None)
    # 2026-11-19：快照要带上赌注/挑战/合约/道具（榜单展示用）
    s["stakeId"] = "gold"
    s["chDefs"] = {"chx": {"id": "chx", "name": "测试挑战", "icon": "C",
                           "color": "#ffffff", "rules": {}, "goal": {"type": "clear3"}}}
    s["challengeId"] = "chx"
    s["ccDefs"] = {"ccx": {"id": "ccx", "name": "测试合约", "icon": "X",
                           "kind": "debuff", "points": 2, "effect": "mod",
                           "param": {}}}
    s["ccDebuffs"] = ["ccx"]
    s["ccBuffs"] = []
    s["ccRisk"] = 2
    s["itemDefs"] = {"itx": {"id": "itx", "name": "测试道具", "icon": "I",
                             "rarity": "common", "desc": "测试用"}}
    s["itemId"] = "itx"
    save_state(data)
    h2 = _FakeHandler()
    RG.rogue_play(h2, {"token": tok, "cards": [0, 1]})
    eq(h2.code, 200, "highlight 出牌 200")
    data = load_state()
    s = data["rogue"]["sessions"][tok]
    hl = s.get("maxHandHl") or {}
    eq((hl.get("handType"), hl.get("score"), len(hl.get("cards") or [])),
       ("pair", 240, 2), "highlight 牌型/分数/出牌张数")
    eq([(j.get("id"), j.get("name")) for j in hl.get("jokers") or []],
       [("rg_jolly", "红翼双子")], "highlight 抓出牌前小丑构筑")
    eq((hl.get("deck") or {}).get("id"), "normal", "highlight 带牌组")
    eq((hl.get("level") or {}).get("num"), 1, "highlight 带牌型等级")
    rec("highlight 带 breakdown", bool(hl.get("breakdown")))
    rec("highlight 不泄露 seed", "seed" not in json.dumps(hl, ensure_ascii=False))
    # v4.1：赌注 / 挑战 / 合约 / 道具快照
    stk = hl.get("stake") or {}
    eq((stk.get("id"), stk.get("num"), stk.get("short")), ("gold", 7, "金"),
       "highlight 带赌注（金/num7）")
    eq((hl.get("challenge") or {}).get("name"), "测试挑战", "highlight 带挑战")
    cc = hl.get("cc") or {}
    eq((cc.get("risk"), [d.get("name") for d in cc.get("debuffs") or []]),
       (2, ["测试合约"]), "highlight 带合约风险与条目")
    eq((hl.get("item") or {}).get("name"), "测试道具", "highlight 带携带道具")
    rec("highlight 非纯净局标记", hl.get("pure") is False)
    h3 = _FakeHandler()
    RG.rogue_concede(h3, {"token": tok})
    rec("highlight 终局落档案", h3.code == 200 and
        ((load_state()["passes"]["hl1"].get("st") or {}).get("rogue_max_hand_hl") or {}).get("score") == 240)
    # 旧记录只有分数没有快照：dex.me.bestHandHl = None
    data = load_state()
    rec_ = data["passes"].setdefault("oldhl", {"name": "OldHl", "st": {"rogue_max_hand": 999}})
    save_state(data)
    hd = _FakeHandler()
    RG.rogue_dex(hd, {"pass": "oldhl", "sig": sign("oldhl")})
    me = (hd.body or {}).get("me") or {}
    eq((me.get("bestHand"), me.get("bestHandHl")), (999, None),
       "dex 旧最佳一手无快照返回 None")


def t_rogue_achievements():
    """2026-11-15：主局末章 Boss 打穿置 cleared3（终局成就「第一次掀桌」）。
    B8：主局口径从「第 3 章」顺延为「第 8 章（Ante 8 终局 Boss）」。"""
    s = mk(H_PAIR7, boss="the_mouth", bossDefs=BOS)
    s["ante"] = 8
    s["blindNo"] = 2
    s["blindReq"] = 1
    s["roundScore"] = 0
    play(s, [0, 1])
    rec("成就：打穿主局末章（Ante 8）Boss 置 cleared3", s.get("cleared3") is True,
        "cleared3=%r phase=%r" % (s.get("cleared3"), s.get("phase")))


def t_physical_card_persistence():
    """R13：改牌/强化/销毁跟随物理身份，复制品互不连带"""
    def fresh(faces):
        s = RC.new_session(12345, "physical", JCFG, ccfg=CCFG, ecfg=ECFG)
        all_cards = s["hand"] + s["deck"]
        s["hand"] = [next(c for c in all_cards if (c["r"], c["s"]) == f)
                     for f in faces]
        ids = {c["cid"] for c in s["hand"]}
        s["deck"] = [c for c in all_cards if c["cid"] not in ids]
        return s

    def use(s, cid, cards):
        uid = s["consumableSeq"]
        s["consumableSeq"] += 1
        s["consumables"].append({"uid": uid, "id": cid})
        return RC.use_consumable(s, JCFG, uid, cards)

    def rebuild(s):
        s = json.loads(json.dumps(s))
        return {c["cid"]: c for c in RC._new_deck(s, 2)}

    s = fresh([(7, 0), (8, 0)])
    use(s, "the_devil", [0])
    use(s, "trance", [0])
    use(s, "strength", [0])
    use(s, "the_star", [0])
    nd = rebuild(s)
    eq((nd["7:0"]["r"], nd["7:0"]["s"], nd["7:0"]["enh"], nd["7:0"]["seal"]),
       (8, 3, "gold", "blue"), "R13 改点改色后强化跨关与 JSON 往返持久")
    eq((nd["8:0"]["r"], nd["8:0"]["s"], nd["8:0"].get("enh")),
       (8, 0, None), "R13 原生同点牌不受改牌污染")
    use(s, "the_hanged_man", [0])
    nd = rebuild(s)
    rec("R13 销毁改造牌只移除来源身份", "7:0" not in nd and "8:0" in nd)
    eq((len(nd), RC.deck_total(s), RC.cards_removed(s)), (51, 51, 1),
       "R13 销毁改造牌的数量准确")

    s = fresh([(7, 0)])
    use(s, "the_devil", [0])
    use(s, "trance", [0])
    s["hand"][0]["ed"] = "poly"
    RC._set_card_mod(s, s["hand"][0], "ed", "poly")
    use(s, "cryptid", [0])
    eq(len({c["cid"] for c in s["hand"]}), 3, "R13 隐生三个同点同花有独立身份")
    eq([c.get("ed") for c in rebuild(s).values() if c["r"] == 7 and c["s"] == 0],
       ["poly", "poly", "poly"], "R13 隐生完整复制版本且跨关保留")
    use(s, "the_empress", [1])
    use(s, "strength", [1])
    use(s, "the_hanged_man", [2])
    nd = rebuild(s)
    eq((nd["7:0"]["r"], nd["7:0"]["enh"], nd["7:0"]["seal"]),
       (7, "gold", "blue"), "R13 复制品改造不改变原牌")
    eq((nd["x:1"]["r"], nd["x:1"]["enh"], nd["x:1"]["seal"]),
       (8, "mult", "blue"), "R13 单个复制品跨关保持独立牌面")
    rec("R13 销毁单个复制品不连带", "x:2" not in nd and len(nd) == 53)
    s["hand"] = []
    s["deck"] = []
    s["discardPile"] = [dict(nd["7:0"]), dict(nd["x:1"])]
    RC._deal(s, JCFG)
    eq({c["cid"]: (c["r"], c["enh"]) for c in s["hand"]},
       {"7:0": (7, "gold"), "x:1": (8, "mult")},
       "R13 抽空洗回保留独立身份、改点与强化")

    for legacy_mod, left, removed in (({"enh": "glass", "removed_n": 2}, 1, 2),
                                      ({"removed": True}, 0, 3)):
        old = fresh([(14, 1)])
        old.pop("cardIds", None)
        for c in old["hand"] + old["deck"]:
            c.pop("cid", None)
        old["extraCards"] = [C(14, 1), C(14, 1)]
        old["cardMods"] = {"14:1": legacy_mod}
        old["hand"] = [EC(14, 1, enh="glass") for _ in range(left)]
        old["deck"] = [c for c in old["deck"] if (c["r"], c["s"]) != (14, 1)]
        nd = rebuild(old)
        remain = [c for c in nd.values() if (c["r"], c["s"]) == (14, 1)]
        eq((len(remain), len(nd), RC.cards_removed(old)), (left, 54 - removed, removed),
           "R13 旧 removed_n/removed 存档迁移保持销毁数量 %s" % legacy_mod)
        rec("R13 旧共享强化展开到存活副本", all(c.get("enh") == "glass" for c in remain))

    s = fresh([(7, 1), (8, 2)])
    use(s, "the_world", [0])
    eq((rebuild(s)["7:1"]["s"], RC.deck_total(s)), (0, 52),
       "R13 零号花色同样持久保存")
    use(s, "sigil", None)
    nd = rebuild(s)
    eq([nd[c["cid"]]["s"] for c in s["hand"]], [c["s"] for c in s["hand"]],
       "R13 印记随机改花色跨关保存")

    old = fresh([(7, 0), (8, 0)])
    old.pop("cardIds", None)
    for c in old["hand"] + old["deck"]:
        c.pop("cid", None)
    old["hand"][0]["r"] = 8
    nd = rebuild(old)
    eq((sum(c["r"] == 8 and c["s"] == 0 for c in nd.values()),
        sum(c["r"] == 7 and c["s"] == 0 for c in nd.values()), len(nd)),
       (2, 0, 52), "R13 旧局已改牌缺来源时保留现有牌组多重集")


def t_legacy_card_inventory():
    """旧局按存续牌迁移，改点销毁后新增的同面副本仍有独立身份"""
    def use(s, cid, cards):
        uid = s["consumableSeq"]
        s["consumableSeq"] += 1
        s["consumables"].append({"uid": uid, "id": cid})
        return RC.use_consumable(s, JCFG, uid, cards)

    def snapshot(cards):
        return sorted((c["r"], c["s"], c.get("enh", ""),
                       c.get("seal", ""), c.get("ed", "")) for c in cards)

    def inventory(s):
        return [c for k in ("hand", "deck", "discardPile") for c in s[k]]

    def legacy(s, mods):
        s = json.loads(json.dumps(s))
        s.pop("cardIds")
        for c in inventory(s) + s["extraCards"]:
            c.pop("cid", None)
        s["cardMods"] = mods
        return s

    s = RC.new_session(10, "legacy", JCFG, ccfg=CCFG, ecfg=ECFG)
    idx = next(i for i, c in enumerate(s["hand"]) if (c["r"], c["s"]) == (7, 0))
    use(s, "strength", [idx])
    use(s, "the_hanged_man", [idx])
    idx = next(i for i, c in enumerate(s["hand"]) if (c["r"], c["s"]) == (8, 0))
    use(s, "cryptid", [idx])
    # 旧版按销毁时的牌面记整组 removed，之后复制的两张 8 仍在手牌
    old = legacy(s, {"8:0": {"removed": True, "removed_n": 1}})
    expected = snapshot([C(r, suit) for suit in range(4) for r in range(2, 15)
                         if (r, suit) != (7, 0)] + [C(8, 0), C(8, 0)])
    eq(snapshot(inventory(old)), expected, "旧局 strength→hanged_man→cryptid 保留 53 张")
    piles = {k: snapshot(old[k]) for k in ("hand", "deck", "discardPile")}
    RC.ensure_card_ids(old)
    eq({k: snapshot(old[k]) for k in piles}, piles, "旧局迁移不改变各牌区多重集")
    eq((len({c["cid"] for c in inventory(old)}), RC.deck_total(old), RC.cards_removed(old)),
       (53, 53, 1), "旧局同面复制牌独立，销毁仍只计一张")
    eq(snapshot(RC._new_deck(old, 2)), expected, "旧局跨关重建不复活 7 或丢失 8 副本")
    saved = json.loads(json.dumps(old))
    RC.ensure_card_ids(old)
    eq(old, saved, "旧局身份迁移幂等")
    for blind in (2, 3):
        old = json.loads(json.dumps(old))
        RC._advance_blind(old, JCFG)
        eq((old["blindIndex"], snapshot(inventory(old))), (blind, expected),
           "旧局连续推进盲注 %d 保持整副牌" % blind)

    for expired in (False, True):
        other = RC.new_session(1, "unrelated", JCFG)
        other["activity"] = RG.time.time()
        old = legacy(s, {"8:0": {"removed": True, "removed_n": 1}})
        old["activity"] = other["activity"] - (RG.ROGUE_TTL + 1 if expired else 0)
        data = {"rogue": {"sessions": {"legacy": old, "unrelated": other}}}
        sessions = RG._sessions(json.loads(json.dumps(data)))
        eq(sessions.get("unrelated"), other,
           "旧局 expired=%s 不阻断 unrelated token 的 _sessions" % expired)
        RG._sweep(sessions)
        eq(("legacy" in sessions, "unrelated" in sessions), (not expired, True),
           "旧局 expired=%s 在迁移后正常清理过期会话" % expired)

    s = RC.new_session(10, "legacy-copies", JCFG, ccfg=CCFG, ecfg=ECFG)
    rest = [c for c in inventory(s) if (c["r"], c["s"]) != (14, 1)]
    s["hand"] = [EC(14, 1, enh="glass", seal="blue", ed="poly") for _ in range(2)]
    s["deck"] = rest
    s["extraCards"] = [C(14, 1) for _ in range(4)]
    s = legacy(s, {"14:1": {"enh": "glass", "seal": "blue", "ed": "poly", "removed_n": 3}})
    expected = snapshot(inventory(s))
    RC.ensure_card_ids(s)
    eq((RC.deck_total(s), RC.cards_removed(s), snapshot(RC._new_deck(s, 2))),
       (53, 3, expected), "旧局 removed_n=3 保留两个强化副本，跨关不复活已销毁副本")
    keep, destroy = [c["cid"] for c in s["hand"]]
    use(s, "strength", [0])
    use(s, "the_empress", [0])
    use(s, "the_hanged_man", [1])
    eq((RC.deck_total(s), RC.cards_removed(s)), (52, 4), "旧局迁移后单独销毁副本不连带")
    for blind in (2, 3):
        s = json.loads(json.dumps(s))
        RC._advance_blind(s, JCFG)
        cards = {c["cid"]: c for c in inventory(s)}
        eq((len(cards), cards[keep]["r"], cards[keep]["enh"],
            cards[keep]["seal"], cards[keep]["ed"], destroy in cards),
           (52, 2, "mult", "blue", "poly", False),
           "旧局副本改点/强化/销毁在盲注 %d 独立持久" % blind)


def t_clear3_reward_actions():
    """R14：next/cashout 同样记三章奖励，重复离店不重复发"""
    for action in ("next", "cashout"):
        s = RC.new_session(12345, action, JCFG)
        s.update(phase="shop", ante=8, blindNo=2, blindIndex=24, earned=45)
        RC._open_shop(s, JCFG)
        save_state({"rogue": {"sessions": {action: s}}})
        h = _FakeHandler()
        RG.rogue_shop(h, {"token": action, "action": action})
        saved = load_state()["rogue"]["sessions"][action]
        eq((h.code, h.body.get("gain"), saved["earned"], saved["endless"]),
           (200, 25, 70, True), "R14 %s 打穿主局（Ante 8 Boss）进无尽层补发 25" % action)
        h2 = _FakeHandler()
        RG.rogue_shop(h2, {"token": action, "action": action})
        eq((h2.code, load_state()["rogue"]["sessions"][action]["earned"]),
           (400, 70), "R14 %s 重复离店不会再发奖励" % action)
        data = load_state()
        data["rogue"]["sessions"][action]["phase"] = "shop"
        save_state(data)
        h3 = _FakeHandler()
        RG.rogue_shop(h3, {"token": action, "action": action})
        eq((h3.code, h3.body.get("gain"), load_state()["rogue"]["sessions"][action]["earned"]),
           (200, None, 70), "R14 %s 后续无尽关不重复发主局通关奖励" % action)


def t_round_end_without_refill():
    """R15：通关与末手失败不补牌，继续本关才补"""
    def round_with_top(**top_mod):
        s = RC.new_session(12345, "round", JCFG, ccfg=CCFG, ecfg=ECFG)
        all_cards = s["hand"] + s["deck"]
        faces = [(7, 0), (7, 1), (2, 0), (3, 1), (4, 2), (5, 3), (9, 0), (10, 1)]
        s["hand"] = [next(c for c in all_cards if (c["r"], c["s"]) == f) for f in faces]
        ids = {c["cid"] for c in s["hand"]}
        s["deck"] = [c for c in all_cards if c["cid"] not in ids]
        s["deck"][0].update(top_mod)
        s["money"] = 10
        s["blindReq"] = 1
        return s

    for top in ({"enh": "gold"}, {"seal": "blue"}):
        s = round_with_top(**top)
        before = json.loads(json.dumps(s["deck"]))
        out = RC.play_hand(s, JCFG, [0, 1])
        eq((out["blindCleared"], s["money"], s["consumables"], len(s["hand"])),
           (True, 18, [], 6), "R15 通关不让牌堆顶部 %s 参与关底持有效果" % top)
        eq(s["deck"], before, "R15 通关后未抽取下一张牌 %s" % top)
    s = round_with_top(enh="gold")
    s.update(blindReq=10 ** 9, hands=1)
    out = RC.play_hand(s, JCFG, [0, 1])
    eq((out["over"], len(s["hand"]), len(s["deck"]), s["money"]),
       (True, 6, 44, 10), "R15 末手失败不再补牌")
    s = round_with_top(enh="gold")
    s["blindReq"] = 10 ** 9
    out = RC.play_hand(s, JCFG, [0, 1])
    eq((out["blindCleared"], out["over"], len(s["hand"]), len(s["deck"])),
       (False, False, 8, 42), "R15 本关继续时仍正常补满手牌")


def t_rogue_gold_nameplate():
    """铭牌三处清单一致：points NAMEPLATE_IDS / boot.js NP_ACH / achfx.js NP；
    2026-11-17 四档化后再锁：每枚铭牌必须有 tier，且 rg 三档 = 银/金/彩虹。"""
    from gq.points import NAMEPLATE_IDS, ACH_TIERS
    boot = open(os.path.join(ROOT, "js", "boot.js"), encoding="utf-8").read()
    fx = open(os.path.join(ROOT, "js", "achfx.js"), encoding="utf-8").read()
    for key in ("rg_hand1e14", "rg_hand1e20", "rg_hand1e24"):
        rec("%s 三处清单一致" % key,
            key in NAMEPLATE_IDS and ("'%s'" % key) in boot and ("'%s'" % key) in fx)
    eq(ACH_TIERS.get("rg_hand1e14"), "silver", "1e14 铭牌 = 银档")
    eq(ACH_TIERS.get("rg_hand1e20"), "gold", "1e20 铭牌 = 金档")
    eq(ACH_TIERS.get("rg_hand1e24"), "rainbow", "1e24 铭牌 = 彩虹档")
    eq(ACH_TIERS.get("gkai_d5_white"), "bronze", "执白传说降为铜档")
    eq(ACH_TIERS.get("mj_kokushi"), "gold", "麻将稀有役保持金档")
    missing = [k for k in NAMEPLATE_IDS if k not in ACH_TIERS]
    rec("每枚铭牌都有档位", not missing, repr(missing))
    from gq.points import check_ach
    for val, want in ((10 ** 14, {"rg_hand1e14"}),
                      (10 ** 20, {"rg_hand1e14", "rg_hand1e20"}),
                      (10 ** 24, {"rg_hand1e14", "rg_hand1e20", "rg_hand1e24"})):
        d = {"passes": {"p": {"ach": [], "st": {"rogue_max_hand": val}}}, "reports": []}
        check_ach(d, "p", d["passes"]["p"])
        got = set(d["passes"]["p"]["ach"])
        rec("单手 %s 解锁档位" % val, want <= got, repr(sorted(got)))


def t_rogue_tarot_targets():
    """2026-11-15 用户实报「塔罗点了使用没反应」：前端目标词表漏 apply_enh/
    apply_seal，导致增强/蜡封塔罗不进选牌模式；愚者 copy_last 也要按有效效果判定。"""
    src = open(os.path.join(ROOT, "js", "rogue.js"), encoding="utf-8").read()
    rec("消耗品目标词表含 apply_enh/apply_seal",
        "RG_TARGET_FX" in src and "'apply_enh'" in src and "'apply_seal'" in src)
    rec("愚者不作为目标类消耗品（copy_last 只复制牌）",
        "function rgConsEff" not in src and "lastConsumable" in src)



# 6.5b Boss 决策权（2026-11-16）：预告 / 花钱重骰 / 免疫幻灵
MUTE_CCFG = {"mute": {"id": "mute", "name": "静音键", "kind": "spectral",
                      "effect": "boss_null", "param": {}}}


def _to_boss(s, jcfg=None):
    """把会话推进到 Boss 关（blindNo==2）。"""
    jcfg = jcfg or {}
    while int(s.get("blindNo") or 0) != 2:
        RC._advance_blind(s, jcfg)
    return s


def t_boss_decisions():
    def _r(name, ok, extra=""):
        """本批用例常带 dict 明细，统一转字符串（rec 只收字符串）。"""
        rec(name, ok, "" if extra == "" else str(extra))

    # ① 预告：进 Ante 就定下 Boss，小盲/大盲关一直可读，进 Boss 关直接消费
    a = RC.new_session(1234, "t", {}, bcfg=BOS)
    nxt = a.get("bossNext") or ""
    _r("新局开在 Ante1 小盲就有 Boss 预告", nxt in BOS,
        {"bossNext": nxt, "boss": a.get("boss")})
    RC._advance_blind(a, {})                      # 小盲 → 大盲
    _r("大盲关预告不变、当前无词条",
        a.get("bossNext") == nxt and not a.get("boss"),
        {"next": a.get("bossNext"), "boss": a.get("boss")})
    RC._advance_blind(a, {})                      # 大盲 → Boss
    _r("进 Boss 关时消费预告（boss == 之前的 bossNext）",
        a.get("boss") == nxt and not a.get("bossNext"),
        {"boss": a.get("boss"), "next": a.get("bossNext")})
    RC._advance_blind(a, {})                      # Boss → 下一 Ante 小盲
    _r("进下一 Ante 重新抽预告且换了新词条",
        bool(a.get("bossNext")) and a.get("bossNext") != nxt and a.get("ante") == 2,
        {"ante": a.get("ante"), "next": a.get("bossNext")})
    _r("换 Ante 重骰次数清零", int(a.get("bossRerolls") or 0) == 0, a.get("bossRerolls"))

    # ② 重骰：$15 起、每次 +$10、每 Ante 2 次、钱不够 / 已进关 / 非 Boss 关拒绝
    # 2026-11-17 用户拍板：重骰只能在**进 Boss 关之前**（打完大盲的商店）。
    # 关内重骰只重算目标分，手数/弃牌/已发手牌是旧词条定格的 → 两个词条都生效。
    s = _to_boss(RC.new_session(777, "t", {}, bcfg=BOS))
    old = s.get("boss")
    s["money"] = 100
    s["phase"] = "blind"
    _r("进了 Boss 关就不能重骰（双词条 bug 的根）", not RC.can_reroll_boss(s),
        {"phase": s.get("phase"), "blindNo": s.get("blindNo")})
    msg_in = raises_ve(RC.reroll_boss, s)
    _r("关内重骰被拒且文案指向「进关前」",
        msg_in is not None and "进关前" in msg_in, msg_in)
    # 进关前的商店：换的是**预告** bossNext（小盲/大盲关的商店都有）
    sp = RC.new_session(888, "t", {}, bcfg=BOS)
    RC._advance_blind(sp, {})                 # → 大盲关（bossNext 已定，blindNo=1）
    sp["phase"] = "shop"
    sp["money"] = 60
    prev = sp.get("bossNext")
    _r("商店（进关前）可以重骰预告", RC.can_reroll_boss(sp),
        {"phase": sp.get("phase"), "blindNo": sp.get("blindNo"), "next": prev})
    _r("首次重骰价格 $15", RC.boss_reroll_cost(sp) == 15, RC.boss_reroll_cost(sp))
    res_sp = RC.reroll_boss(sp)
    _r("商店里重骰：扣 $15、换掉预告、余额对得上",
        res_sp["cost"] == 15 and sp["money"] == 45 and res_sp["from"] == prev
        and res_sp["to"] != prev and sp.get("bossNext") == res_sp["to"],
        {"res": res_sp, "money": sp.get("money")})
    _r("重骰后词条进 bossSeen（不会无限刷同一张）",
        res_sp["to"] in (sp.get("bossSeen") or []), sp.get("bossSeen"))
    _r("第二次价格涨到 $25", RC.boss_reroll_cost(sp) == 25, RC.boss_reroll_cost(sp))
    RC.reroll_boss(sp)
    _r("第二次重骰后次数用完", not RC.can_reroll_boss(sp), sp.get("bossRerolls"))
    msg = raises_ve(RC.reroll_boss, sp)
    _r("次数用完再重骰被拒", msg is not None and "只能重骰" in msg, msg)
    # 关键回归：商店里换完预告再进关，手数/弃牌按**新**词条一次性定格
    # （旧 bug：关内换骰只重算目标分，The Water 换走后弃牌仍是 0）
    last_next = sp.get("bossNext")
    RC._advance_blind(sp, {})                 # 进 Boss 关
    _r("换完再进关：boss 就是换来的那张预告", sp.get("boss") == last_next,
        {"next": last_next, "boss": sp.get("boss")})
    # 确定性反例：商店预告是 The Water（0 弃牌），换走它再进关 → 弃牌回到基础值；
    # 若沿用旧口径（关内换骰不动 hands/discards），这里会拿到 0。
    sw = RC.new_session(889, "t", {}, bcfg=BOS)
    RC._advance_blind(sw, {})                 # 大盲关（bossNext 已定）
    sw["phase"] = "shop"
    sw["money"] = 100
    sw["bossNext"] = "the_water"
    wres = RC.reroll_boss(sw)
    _r("换掉 The Water 后预告不再是 water", wres["to"] != "the_water", wres["to"])
    RC._advance_blind(sw, {})                 # 进 Boss 关
    _r("换走 water 后进关弃牌按新词条（≥1）",
        sw.get("boss") == "the_water" or int(sw.get("discards") or 0) >= 1,
        {"boss": sw.get("boss"), "discards": sw.get("discards")})
    sp1 = RC.new_session(888, "t", {}, bcfg=BOS)
    RC._advance_blind(sp1, {})
    sp1["phase"] = "shop"
    sp1["bossNext"] = ""
    _r("打完 Boss 的商店（无预告）不能重骰", not RC.can_reroll_boss(sp1),
        {"blindNo": sp1.get("blindNo")})

    s2 = RC.new_session(777, "t", {}, bcfg=BOS)
    RC._advance_blind(s2, {})
    s2["money"] = 5
    s2["phase"] = "shop"
    msg = raises_ve(RC.reroll_boss, s2)
    _r("钱不够重骰被拒（文案带价格与余额）",
        msg is not None and "钱不够" in msg and "15" in msg and "5" in msg, msg)

    s3 = _to_boss(RC.new_session(777, "t", {}, bcfg=BOS))
    s3["money"] = 100
    s3["phase"] = "blind"
    s3["roundScore"] = 50
    msg = raises_ve(RC.reroll_boss, s3)
    _r("进了 Boss 关（已出过牌）不能重骰", msg is not None and "进关前" in msg, msg)

    s4 = RC.new_session(777, "t", {}, bcfg=BOS)     # 小盲关（盲注阶段）
    s4["money"] = 100
    s4["phase"] = "blind"
    msg = raises_ve(RC.reroll_boss, s4)
    _r("盲注阶段不能重骰（只能在商店换预告）",
        msg is not None and "进关前" in msg, msg)

    # ③ 免疫幻灵：Boss 关开局前用，词条失效、目标分回到无词条基准
    s5 = _to_boss(RC.new_session(2025, "t", {}, bcfg=BOS, ccfg=MUTE_CCFG))
    s5["boss"] = "the_wall"                        # 固定一个带血量系数的词条
    s5["blindReq"] = RC.blind_req(s5["ante"], 2, 4)
    s5["phase"] = "blind"
    s5["consumables"] = [{"uid": 1, "id": "mute"}]
    s5["consumableSeq"] = 2
    base_req = RC.blind_req(s5["ante"], 2, None)
    RC.use_consumable(s5, {}, 1)
    _r("静音键用掉后本关词条失效（_boss_fx 为空）", RC._boss_fx(s5) == {}, RC._boss_fx(s5))
    _r("免疫后目标分回到无词条基准",
        s5.get("blindReq") == base_req
        and s5["blindReq"] < RC.blind_req(s5["ante"], 2, 4),
        {"now": s5.get("blindReq"), "base": base_req})
    s5["consumables"] = [{"uid": 3, "id": "mute"}]
    msg = raises_ve(RC.use_consumable, s5, {}, 3)
    _r("同一关重复免疫被拒", msg is not None and "已经失效" in msg, msg)

    s6 = RC.new_session(2025, "t", {}, bcfg=BOS, ccfg=MUTE_CCFG)   # 小盲关
    s6["phase"] = "blind"
    s6["consumables"] = [{"uid": 1, "id": "mute"}]
    msg = raises_ve(RC.use_consumable, s6, {}, 1)
    _r("非 Boss 关用静音键被拒", msg is not None and "不是 Boss" in msg, msg)

    s7 = _to_boss(RC.new_session(2025, "t", {}, bcfg=BOS, ccfg=MUTE_CCFG))
    s7["phase"] = "blind"
    s7["roundScore"] = 30
    s7["consumables"] = [{"uid": 1, "id": "mute"}]
    msg = raises_ve(RC.use_consumable, s7, {}, 1)
    _r("出过牌再用静音键被拒（免疫要提前）", msg is not None and "开局前" in msg, msg)



# ================================================================
# 12. B8 Boss / Ante 终局结构（2026-11-17：28 Boss 全量 + Ante 1~8 主局 +
#     无尽层每 8 章终局 Boss；机制测试直接挂真实 data/rogue_bosses.json 词条）
# ================================================================

def _b8_sess(boss, seed=20241117, jokers=(), **over):
    """B8 受控会话：真实开局（bcfg=全量文件）后挂指定 Boss 词条做机制测试。
    over 直传会话字段（blindReq / hand / deck / ante / blindNo …）。"""
    s = RC.new_session(seed, "t", CFG, bcfg=BCFG_T)
    if boss:
        s["boss"] = boss
    s["blindReq"] = 10 ** 9
    js = []
    for n, j in enumerate(jokers, 1):
        g_n = len((CFG.get(j) or {}).get("growth") or [])
        js.append({"uid": n, "id": j, "g": [0] * g_n})
    s["jokers"] = js
    s["jokerSeq"] = len(js) + 1
    for k, v in over.items():
        s[k] = v
    return s


def _b8_inventory(s):
    return s["hand"] + s["deck"]


def t_b8_blind_curve():
    """B8 八章全表（Balatro A1-A8 真实值 ×0.8）+ 无尽层锚点迁移。"""
    want = [240, 360, 480, 640, 960, 1280, 1600, 2400, 3200,
            4000, 6000, 8000, 8800, 13200, 17600, 16000, 24000, 32000,
            28000, 42000, 56000, 40000, 60000, 80000]
    eq([RC.blind_req(a, b) for a in range(1, 9) for b in (0, 1, 2)], want,
       "B8 主局 Ante 1~8 全表（24 关，Balatro 真实值 ×BLIND_MULT）")
    eq([RC.blind_req(a, 0) for a in (9, 10, 11)],
       [88000, 448000, 5760000],
       "v4 无尽层 Ante 9+ = 原版公式 round2sig(50000·f^n)×0.8（110000/560000/7200000）")
    eq(RC.is_showdown_ante(8) and RC.is_showdown_ante(16)
       and RC.is_showdown_ante(24) and not RC.is_showdown_ante(7)
       and not RC.is_showdown_ante(9) and not RC.is_showdown_ante(15),
       True, "B8 终局位 = Ante 8 与此后每 8 章（16/24…）")


def t_b8_pool_split():
    """普通词条与终局词条分池：终局位只抽 showdown 池、其余位只抽普通池；
    min_ante 照 wiki 过滤（Any 的普通词条 8 个）。"""
    a = RC.new_session(20241117, "t", CFG, bcfg=BCFG_T)
    b = RC.new_session(20241117, "t", CFG, bcfg=BCFG_T)
    eq(RC._pick_boss(a, salt="probe"), RC._pick_boss(b, salt="probe"),
       "B8 抽取确定性不变（同 seed 同状态两会话对拍）")
    s = RC.new_session(20241117, "t", CFG, bcfg=BCFG_T)
    # Ante 1 池：只含 min_ante<=1 的普通词条（wiki 标 Any 的 8 个）
    s["ante"] = 1
    normal1 = {b for b in BCFG_T
               if not BCFG_T[b].get("showdown")
               and int((BCFG_T[b].get("param") or {}).get("min_ante") or 0) <= 1}
    eq(len(normal1), 8, "B8 wiki min_ante=Any 的普通词条恰 8 个")
    for _ in range(40):
        bid = RC._pick_boss(s, salt="p1")
        rec("B8 Ante 1 只出 min_ante<=1 的普通词条", bid in normal1, bid)
        s["blindIndex"] += 1
    # Ante 8（终局位）：只出终局词条；Ante 7 只出普通词条
    s["ante"] = 8
    s["bossSeen"] = []
    for _ in range(10):
        bid = RC._pick_boss(s, salt="p8")
        rec("B8 Ante 8 只出终局词条", bid in SHOWDOWN_IDS, bid)
        s["blindIndex"] += 1
    s["ante"] = 7
    for _ in range(10):
        bid = RC._pick_boss(s, salt="p7")
        rec("B8 Ante 7 不出终局词条", not (BCFG_T.get(bid) or {}).get("showdown"), bid)
        s["blindIndex"] += 1
    # min_ante 限制照 wiki：Ante 5 不出 The Ox(6)
    s["ante"] = 5
    for _ in range(10):
        bid = RC._pick_boss(s, salt="p5")
        rec("B8 Ante 5 不出 The Ox（min_ante 6）", bid != "the_ox", bid)
        s["blindIndex"] += 1


def t_b8_hook():
    """The Hook：每打过一手，随机弃掉手里 2 张（进弃牌堆、不打分）再常规补牌。"""
    s = _b8_sess("the_hook")
    full = _b8_inventory(s)
    s["hand"] = [dict(c) for c in full[:8]]
    s["deck"] = [dict(c) for c in full[8:]]
    s["discardPile"] = []
    r = play(s, [0, 1])                      # 打 2 张，blindReq=1e9 不击破
    eq(len(s["hand"]), 8, "hook 打 2 弃 2 后补回上限（手牌 8）")
    eq(len(s["discardPile"]), 4, "hook 弃牌堆 = 出牌 2 + 钩子 2")
    eq(len(r["played"]), 2, "hook 出牌回包只有实际打出的 2 张")


def t_b8_ox():
    """The Ox：打出「最常打牌型」（关初定格）→ 钱包清零；其它牌型不动钱。"""
    s = _b8_sess("the_ox", mostPlayed="pair", money=7)
    s["handTypeCounts"] = {"pair": 5}
    s["hand"] = [dict(c) for c in H_PAIR7]
    s["deck"] = [dict(c) for c in FILL]
    play(s, [0, 1])
    eq(s["money"], 0, "ox 打出最常打的对子 → $7 清零")
    s2 = _b8_sess("the_ox", mostPlayed="pair", money=7)
    s2["handTypeCounts"] = {"pair": 5}
    s2["hand"] = [dict(c) for c in H_TWOPAIR]
    s2["deck"] = [dict(c) for c in FILL]
    play(s2, [0, 1, 2, 3])
    eq(s2["money"], 7, "ox 打两对（非最常打）不动钱")
    # mostPlayed 在关初定格：进新关重算，本关打出不改变判定
    s3 = _b8_sess("the_ox", handTypeCounts={"pair": 9})
    s3["blindNo"] = 2
    RC._advance_blind(s3, CFG)
    eq(s3["mostPlayed"], "pair", "ox mostPlayed 在关初定格（本关打出不改）")


def t_b8_house():
    """The House：本关首手全部面朝下；之后的补牌不再翻（fd 只是藏面）。"""
    s = _b8_sess("the_house")
    full = _b8_inventory(s)
    s["hand"] = []
    s["deck"] = [dict(c) for c in full]
    s["fdFirstPending"] = True
    RC._deal(s, CFG)
    rec("house 首手 8 张全部面朝下", all(c.get("fd") for c in s["hand"]),
        repr([c.get("fd") for c in s["hand"]]))
    s["fdFirstPending"] = False
    s["hand"] = []
    RC._deal(s, CFG)
    rec("house 首手之后不再翻", not any(c.get("fd") for c in s["hand"]))
    # 面朝下的牌照样能出、照常计分（对子分数与无词条对照一致）
    s2 = _b8_sess(None)
    s2["hand"] = [dict(c) for c in H_PAIR7]
    s2["deck"] = [dict(c) for c in FILL]
    base = play(s2, [0, 1])["score"]
    s3 = _b8_sess("the_house")
    s3["hand"] = [dict(c) for c in H_PAIR7]
    s3["deck"] = [dict(c) for c in FILL]
    for c in s3["hand"]:
        c["fd"] = True
    got = play(s3, [0, 1])["score"]
    eq(got, base, "house 面朝下的牌照常计分（对子 %d）" % base)


def t_b8_wheel():
    """The Wheel：每张抽到的牌独立掷 1/7（锚点 blindIndex + 每关抽牌序）。"""
    sd = 20241117
    s = _b8_sess("the_wheel", seed=sd)
    full = _b8_inventory(s)
    s["hand"] = []
    s["deck"] = [dict(c) for c in full]
    s["fdSeq"] = 0
    RC._deal(s, CFG)
    want = [RC.rand(sd, "fddown", s["blindIndex"], k) % 7 == 0
            for k in range(1, len(s["hand"]) + 1)]
    got = [bool(c.get("fd")) for c in s["hand"]]
    eq(got, want, "wheel 面朝下分布 = 逐张 1/7 掷骰（seed 派生可重放）")


def t_b8_fish():
    """The Fish：打过一手之后补来的牌全部面朝下；弃牌补牌不翻。"""
    s = _b8_sess("the_fish")
    full = _b8_inventory(s)
    s["hand"] = [dict(c) for c in full[:8]]
    s["deck"] = [dict(c) for c in full[8:]]
    play(s, [0, 1, 2, 3, 4])                 # 打 5 张 → 补 5 张
    eq(len(s["hand"]), 8, "fish 打 5 补 5")
    rec("fish 出牌后的补牌全翻", all(c.get("fd") for c in s["hand"][3:]),
        repr([bool(c.get("fd")) for c in s["hand"]]))
    rec("fish 没被打出的旧牌不翻", not any(c.get("fd") for c in s["hand"][:3]))
    n_before = len(s["discardPile"])
    discard(s, [0])
    rec("fish 弃牌补牌不翻（词条只认出牌后，手里旧 fd 牌不回收）",
        not s["hand"][-1].get("fd") and len(s["discardPile"]) == n_before + 1)


def t_b8_mark():
    """The Mark：人头牌(J/Q/K)抽到时面朝下；非人头不翻。"""
    s = _b8_sess("the_mark")
    full = _b8_inventory(s)
    s["hand"] = []
    s["deck"] = [dict(c) for c in full]
    RC._deal(s, CFG)
    got = [bool(c.get("fd")) for c in s["hand"]]
    want = [11 <= c["r"] <= 13 for c in s["hand"]]
    eq(got, want, "mark 只翻人头牌（J/Q/K；A 不算人头）")


def t_b8_window_club():
    """The Window / The Club：花色削弱词条补齐到全四花色（♦3 / ♣2）。"""
    s = _b8_sess("the_window")
    eq(RC._is_debuffed(s, {"r": 5, "s": 3}, CFG), True, "window ♦下班被削")
    eq(RC._is_debuffed(s, {"r": 5, "s": 0}, CFG), False, "window ♠不削")
    s2 = _b8_sess("the_club")
    eq(RC._is_debuffed(s2, {"r": 5, "s": 2}, CFG), True, "club ♣复读被削")
    eq(RC._is_debuffed(s2, {"r": 5, "s": 1}, CFG), False, "club ♥不削")


def t_b8_pillar():
    """The Pillar 跨盲注记出牌，按物理牌削弱，进新章清零"""
    s = _b8_sess(None)

    def deal_ids(*ids):
        pool = {c["cid"]: c for c in _b8_inventory(s)}
        s["hand"] = [pool.pop(cid) for cid in ids]
        s["deck"] = list(pool.values())
        s["blindReq"] = 10 ** 9

    deal_ids("7:0", "7:3")
    play(s, [0])
    discard(s, [0])
    RC._advance_blind(s, CFG)
    deal_ids("7:1")
    play(s, [0])
    eq(s["antePlayed"], ["7:0", "7:1"], "pillar 记小盲和大盲出牌，不记弃牌")

    s["bossNext"] = "the_pillar"
    RC._advance_blind(s, CFG)
    deal_ids("7:0", "7:1", "7:2", "7:3")
    st = RG.public_state(s)
    eq([bool(c.get("Debuffed")) for c in st["hand"]], [True, True, False, False],
       "pillar Boss 发牌只削此前打过的牌")
    eq(play(s, [2])["score"], 12, "pillar Boss 首手打新牌，牌面照常计分")
    eq(play(s, [0, 1])["score"], 20, "pillar 两张旧牌保留牌型分，牌面不计分")
    eq(s["antePlayed"], ["7:0", "7:1", "7:2"], "pillar 计分后记新牌且不重复记录")
    RC._advance_blind(s, CFG)
    eq((s["blindNo"], s["antePlayed"]), (0, []), "pillar 进新 Ante 清零")


def t_b8_serpent():
    """The Serpent：出牌/弃牌后恒抽 3 张（不再补到上限，手牌可超上限）。"""
    s = _b8_sess("the_serpent")
    full = _b8_inventory(s)
    s["hand"] = [dict(c) for c in full[:8]]
    s["deck"] = [dict(c) for c in full[8:]]
    play(s, [0])                             # 打 1 张：8-1+3 = 10
    eq(len(s["hand"]), 10, "serpent 打 1 张后手牌 10（超上限，wiki 口径）")
    discard(s, [0])                          # 弃 1 张：10-1+3 = 12
    eq(len(s["hand"]), 12, "serpent 弃 1 张后手牌 12")


def t_b8_acorn():
    """Amber Acorn（终局）：关初全部小丑翻面朝下并洗牌序；效果照常触发。"""
    s = _b8_sess("amber_acorn", jokers=("joker4", "joker5", "mult10"))
    uids_before = [j["uid"] for j in s["jokers"]]
    RC._blind_start_apply(s, CFG)
    rec("acorn 全部小丑面朝下", all(j.get("fd") for j in s["jokers"]))
    eq(sorted(j["uid"] for j in s["jokers"]), sorted(uids_before),
       "acorn 洗牌只换序不丢卡（同一组 uid）")
    # 面朝下的小丑效果照常：对子 + joker4(+4) 与无词条对照同分
    s2 = _b8_sess(None, jokers=("joker4",))
    s2["hand"] = [dict(c) for c in H_PAIR7]
    s2["deck"] = [dict(c) for c in FILL]
    base = play(s2, [0, 1])["score"]
    s3 = _b8_sess("amber_acorn", jokers=("joker4",))
    RC._blind_start_apply(s3, CFG)
    s3["hand"] = [dict(c) for c in H_PAIR7]
    s3["deck"] = [dict(c) for c in FILL]
    eq(play(s3, [0, 1])["score"], base,
       "acorn 面朝下小丑照常触发（对子+%d）" % base)
    # 关底翻回：击破进店（play_hand → _settle_blind）后 fd 清空
    s3["blindReq"] = 1
    s3["roundScore"] = 10 ** 9
    s3["hand"] = [dict(c) for c in H_PAIR7]
    s3["deck"] = [dict(c) for c in FILL]
    play(s3, [0, 1])
    rec("acorn 关底翻回（进店后 fd 清空）",
        not any(j.get("fd") for j in s3["jokers"]))


def t_b8_leaf():
    """Verdant Leaf（终局）：全牌削弱直到本关卖 1 张小丑（盲注中可卖）。"""
    s = _b8_sess("verdant_leaf", jokers=("joker4", "joker5"), money=10)
    s["hand"] = [dict(c) for c in H_PAIR7]
    s["deck"] = [dict(c) for c in FILL]
    eq(play(s, [0, 1])["score"], 10 * (2 + 4 + 5),
       "leaf 全削牌面 = 10×11=110（面值全关，小丑不在削弱范围）")
    # 盲注阶段卖掉任意 1 张小丑（dummy joker5，合成卡无 cost → 卖价 $1）→ 解除
    eq(RC.shop_action(s, CFG, "sell", 2)["state"]["money"], 10 + 1,
       "leaf 盲注中可卖小丑（卖价 $1 入账）")
    s["hand"] = [dict(c) for c in H_PAIR7]
    s["deck"] = [dict(c) for c in FILL]
    eq(play(s, [0, 1])["score"], (10 + 14) * (2 + 4),
       "leaf 卖 1 张后解除：对子含面值与小丑 = 144")
    # 挑战 no_sell 也管住盲注卖（同一 sell 入口）
    syn = mk_syn_challenge({"no_sell": True})
    s2 = _b8_sess("verdant_leaf", jokers=("joker4",),
                  chDefs=RC.challenge_defs(syn), challengeId="synch")
    msg = raises_ve(RC.shop_action, s2, CFG, "sell", 1)
    rec("leaf 盲注卖被挑战 no_sell 拦截",
        msg is not None and "禁止卖出" in msg, repr(msg))


def t_b8_violet_vessel():
    """Violet Vessel（终局）：6× 血量；终局奖励 $8；静音键回落默认 2×。"""
    eq(RC.blind_req(8, 2, 6), 240000, "vessel Ante 8 = 50000×6×0.8 = 240000")
    s = _b8_sess("violet_vessel", blindNo=2, blindReq=240000)
    s["phase"] = "shop"
    RC._settle_blind(s, CFG)
    eq((s.get("lastGain") or {}).get("base"), 8,
       "vessel 过关奖励 $8（wiki Showdown）")
    s2 = _b8_sess("the_eye", blindNo=2)
    s2["phase"] = "shop"
    RC._settle_blind(s2, CFG)
    eq((s2.get("lastGain") or {}).get("base"), 5, "普通 Boss 奖励 $5 不变")
    # 静音键：词条失效 → 血量回落默认 2×
    s3 = _b8_sess("violet_vessel", blindNo=2)
    s3["bossMuted"] = True
    eq(RC._boss_fx(s3), {}, "静音键下终局词条失效")
    eq(RC.stake_blind_req(s3, 8, 2, None), 80000,
       "静音后 Ante 8 Boss 回默认 2×（80000）")


def t_b8_crimson():
    """Crimson Heart（终局）：每手由 seed 禁用一个随机小丑（下一手换）。"""
    sd = 20241117
    s = _b8_sess("crimson_heart", seed=sd, jokers=("joker4", "mult10"))
    s["hand"] = [dict(c) for c in H_PAIR7]
    s["deck"] = [dict(c) for c in FILL]
    res = play(s, [0, 1])
    skip_uid = [1, 2][RC.rand(sd, "crimson", s["blindIndex"], 1) % 2]
    want_mult = 12 if skip_uid == 1 else 6       # 禁 joker4 → 只剩 mult10；反之
    eq(res["score"], (10 + 14) * want_mult,
       "crimson 本手禁用 uid=%d → 倍率 %d（每手重掷）" % (skip_uid, want_mult))
    slots = sorted({e["ref"] for e in res["breakdown"] if e["kind"] == "joker"})
    disabled_slot = 0 if skip_uid == 1 else 1
    rec("crimson 被禁小丑的槽位无任何事件",
        disabled_slot not in slots, repr(slots))
    # 下一手重掷：playCount 变化 → 逐手独立判定
    s["hand"] = [dict(c) for c in H_PAIR7]
    s["deck"] = [dict(c) for c in FILL]
    res2 = play(s, [0, 1])
    skip2 = [1, 2][RC.rand(sd, "crimson", s["blindIndex"], 2) % 2]
    want2 = 12 if skip2 == 1 else 6
    eq(res2["score"], (10 + 14) * want2, "crimson 第二手独立判定（uid=%d）" % skip2)


def t_b8_bell():
    """Cerulean Bell（终局）：强制选中 1 张手牌——出牌必带、弃牌必带、离手重指。"""
    s = _b8_sess("cerulean_bell")
    full = _b8_inventory(s)
    s["hand"] = [dict(c) for c in full[:8]]
    s["deck"] = [dict(c) for c in full[8:]]
    RC._bell_ensure(s)
    bells = [i for i, c in enumerate(s["hand"]) if c.get("bell")]
    eq(len(bells), 1, "bell 恰指认 1 张手牌")
    bi = bells[0]
    others = [i for i in range(len(s["hand"])) if i != bi][:2]
    msg = raises_ve(RC.play_hand, s, CFG, others)
    rec("bell 不带强制牌出牌被拒", msg is not None and "强制选中" in msg, repr(msg))
    r = play(s, others + [bi])
    rec("bell 带强制牌可出", r["handType"] is not None)
    rec("bell 牌离手后重新指认（手牌仍有恰 1 张 bell）",
        len([c for c in s["hand"] if c.get("bell")]) == 1)
    # 弃牌必带铃牌：选 1 张弃 → 实际弃 2 张（含铃牌）
    s["discardPile"] = []
    bi2 = [i for i, c in enumerate(s["hand"]) if c.get("bell")][0]
    other = [i for i in range(len(s["hand"])) if i != bi2][0]
    RC.discard_cards(s, CFG, [other])
    eq(len(s["discardPile"]), 2, "bell 弃牌连带强制牌（选 1 弃 → 2 张进弃牌堆）")
    # 选满 5 张不含铃牌 → 拒绝（不许悄悄弃 6 张）
    s["hand"] = [dict(c) for c in full[:8]]
    s["deck"] = []
    RC._bell_ensure(s)
    bi3 = [i for i, c in enumerate(s["hand"]) if c.get("bell")][0]
    five = [i for i in range(len(s["hand"])) if i != bi3][:5]
    msg3 = raises_ve(RC.discard_cards, s, CFG, five)
    rec("bell 选满 5 张不含强制牌被拒",
        msg3 is not None and "最多弃 5 张" in msg3, repr(msg3))


def t_b8_bones_clear():
    """骨头保命和正常达标同样记录主线通关，含 0 分空过路径"""
    for voided in (False, True):
        extra = {"boss": "the_eye", "bossDefs": BCFG_T,
                 "blindTypes": ["high_card"], "roundScore": 12} if voided else {}
        s = mk([C(7, 0)], jokers=("rg_mr_bones",), jcfg=JCFG, ante=8,
               blindNo=2, hands=1, blindReq=48, **extra)
        r = play(s, [0], jcfg=JCFG)
        eq((r["blindCleared"], r["over"], s["phase"], s["cleared3"], s["jokers"]),
           (True, False, "shop", True, []), "bones 保命过主线末关（空过=%r）" % voided)
    beaten = mk([C(7, 0)], jokers=("rg_mr_bones",), jcfg=JCFG, ante=8,
                blindNo=2, hands=1, blindReq=12)
    play(beaten, [0], jcfg=JCFG)
    eq((beaten["cleared3"], len(beaten["jokers"])), (True, 1),
       "bones 正常达标不消耗小丑")
    before_finale = mk([C(7, 0)], jokers=("rg_mr_bones",), jcfg=JCFG, ante=7,
                       blindNo=2, hands=1, blindReq=48)
    eq((play(before_finale, [0], jcfg=JCFG)["blindCleared"], bool(before_finale.get("cleared3"))),
       (True, False), "bones 保命过普通 Boss 不记主线通关")


def t_b8_showdown_ante():
    """Ante 8 终局 Boss（真实推进）：预告 / Boss 关词条 / 重骰不出终局池。"""
    s = RC.new_session(20241117, "t", CFG, bcfg=BCFG_T)
    for _ in range(21):
        RC._advance_blind(s, CFG)
    eq((s["ante"], s["blindNo"]), (8, 0), "B8 推进到 Ante 8 小盲")
    nxt = s.get("bossNext") or ""
    rec("B8 Ante 8 预告 = 终局词条", nxt in SHOWDOWN_IDS, nxt)
    for _ in range(2):
        RC._advance_blind(s, CFG)
    eq((s["ante"], s["blindNo"]), (8, 2), "B8 Ante 8 Boss 关")
    rec("B8 Ante 8 Boss = 终局词条", s["boss"] in SHOWDOWN_IDS, s["boss"])
    eq(s["blindReq"] in (80000, 240000), True,
       "B8 Ante 8 终局血量 = 2×（80000）或 Vessel 6×（240000）")
    # 2026-11-17：重骰只在进关前（商店里换的是预告 bossNext）。回到「进 Boss 关
    # 之前」的商店位（blindNo=2 且预告还在时只有进关瞬间，这里直接构造）。
    s["money"] = 100
    s["phase"] = "shop"
    s["bossNext"] = s["boss"]
    s["boss"] = ""
    s["bossRerolls"] = 0
    r = RC.reroll_boss(s)
    rec("B8 终局位重骰仍出终局词条", r["to"] in SHOWDOWN_IDS, r["to"])


def t_b8_endless_loop():
    """无尽层循环：Ante 9 起每 8 章一个终局 Boss，其余 Boss 关全普通词条。"""
    s = RC.new_session(20241117, "t", CFG, bcfg=BCFG_T)
    hits = []
    for _ in range(75):
        if s["blindNo"] == 2:
            hits.append((s["ante"], s["boss"],
                         bool((BCFG_T.get(s["boss"]) or {}).get("showdown"))))
        RC._advance_blind(s, CFG)
    sd_antes = [a for a, b, sd in hits if sd]
    eq(sd_antes, [8, 16, 24], "B8 终局 Boss 落在 Ante 8/16/24（每 8 章循环）")
    rec("B8 其余 Boss 关全为普通词条",
        all(not sd for a, b, sd in hits if a not in (8, 16, 24)),
        repr([a for a, b, sd in hits if sd and a not in (8, 16, 24)]))
    eq(len(set(b for a, b, sd in hits if sd)), 3,
       "B8 终局池 exhaustion（3 抽全异）")
    rec("B8 Ante 9+ 普通词条照常轮换",
        len(set(b for a, b, sd in hits if not sd and a >= 9)) >= 5,
        repr(sorted(set(b for a, b, sd in hits if not sd and a >= 9))))


def t_b8_no_conflict():
    """与挑战 / Stake / Voucher / 商店系统不冲突。"""
    # 挑战 force_boss 不分池：Ante 8 终局位也让 The Wall 生效，重骰随之关闭
    s = RC.new_session(42, "t", CFG, bcfg=BCFG_T, dcfg=DCFG,
                       chcfg=CHCFG, challenge="long_night")
    for _ in range(23):
        RC._advance_blind(s, CFG)
    eq((s["ante"], s["blindNo"], s["boss"]), (8, 2, "the_wall"),
       "B8 挑战 force_boss 覆盖终局位（数据承诺优先）")
    eq(RC.can_reroll_boss(s), False, "B8 挑战强制下终局 Boss 重骰同样关闭")
    # Stake green × 终局血量：6× 再乘 2/1
    s2 = mk_st("green", boss="violet_vessel")
    s2["ante"] = 8
    s2["blindNo"] = 2
    eq(RC.stake_blind_req(s2, 8, 2, 6), 480000,
       "B8 Stake green × Vessel = 240000×2 = 480000")
    # Voucher boss_reroll（Director's Cut $10）在终局位照常生效
    s3 = mk_v(vouchers=["directors_cut"], boss="amber_acorn")
    s3["ante"] = 8
    s3["blindNo"] = 2
    s3["phase"] = "blind"
    eq(RC.boss_reroll_cost(s3), 10, "B8 Voucher 重骰减价在终局位照常（$10）")
    # 无挑战时终局位可正常重骰（决策权批口径不变，2026-11-17 起换的是商店预告）
    s3b = mk_v(boss="amber_acorn")
    s3b["ante"] = 8
    s3b["blindNo"] = 1
    s3b["phase"] = "shop"
    s3b["bossNext"] = "amber_acorn"
    eq(RC.can_reroll_boss(s3b), True, "B8 终局 Boss 预告可重骰（决策权批口径不变）")
    # 补充包/商店：终局 Boss 关击破进店一切照旧（面朝下翻回 + 货架生成）
    s4 = _b8_sess("amber_acorn", jokers=("joker4",))
    RC._blind_start_apply(s4, CFG)
    s4["blindReq"] = 1
    s4["roundScore"] = 10 ** 9
    s4["hand"] = [dict(c) for c in H_PAIR7]
    s4["deck"] = [dict(c) for c in FILL]
    play(s4, [0, 1])
    eq(s4["phase"], "shop", "B8 终局关击破照常进店")
    rec("B8 进店后小丑翻回（无 fd）", not any(j.get("fd") for j in s4["jokers"]))
    RC._open_shop(s4, CFG)
    rec("B8 终局后商店货架照常", isinstance(s4.get("shopJokers"), list))
    # 静音键（幻灵）对终局词条同样可用
    s5 = _b8_sess("verdant_leaf")
    s5["blindNo"] = 2
    s5["bossMuted"] = True
    eq(RC._boss_fx(s5), {}, "B8 静音键对终局词条同样失效化")
    # 跳关：终局前的小盲照常可跳（Boss 关不可跳的口径不变）
    s6 = _b8_sess("the_hook")
    s6["blindNo"] = 0
    eq(RC.can_skip(s6), True, "B8 终局结构不改跳关口径（小盲可跳）")
    s6["blindNo"] = 2
    eq(RC.can_skip(s6), False, "B8 终局 Boss 关不可跳")


def t_b8_compat():
    """旧会话兼容：bossDefs 旧快照重定格 / bossNext 撞终局位清空 / 缺新字段推进不炸。"""
    old = RC.new_session(9, "t", CFG, bcfg={k: dict(v) for k, v in BOS.items()})
    rec("旧快照无 showdown 字段",
        not any(d.get("showdown") for d in old["bossDefs"].values()))
    old["ante"] = 8
    old["blindNo"] = 1
    old["blindIndex"] = 23
    old["bossNext"] = "the_eye"
    RC.migrate_boss_ante(old, BCFG_T)
    rec("migrate bossDefs 用现行文件重定格（含终局标记）",
        any(d.get("showdown") for d in old["bossDefs"].values()))
    eq(old.get("bossNext"), "", "migrate bossNext 撞终局位清空")
    RC._advance_blind(old, CFG)
    eq((old["ante"], old["blindNo"]), (8, 2), "migrate 推进到 Ante 8 Boss 关")
    rec("migrate 后 Ante 8 Boss 抽到终局词条", old["boss"] in SHOWDOWN_IDS,
        old["boss"])
    # Ante 7 的旧 bossNext（普通词条）匹配池位 → 保留不清
    old["ante"] = 7
    old["blindNo"] = 0
    old["bossNext"] = "the_eye"
    RC.migrate_boss_ante(old, BCFG_T)
    eq(old.get("bossNext"), "the_eye", "migrate 池位匹配的 bossNext 保留")
    # 极简旧会话（缺 B8 全部新字段）直接推进不炸
    old2 = {"v": 1, "seed": 5, "blindIndex": 9, "ante": 3, "blindNo": 2,
            "phase": "blind", "blindReq": 99999, "roundScore": 0, "money": 10,
            "hands": 4, "discards": 3, "depth": 9, "over": False,
            "hand": [], "deck": [], "jokers": [], "discardPile": [],
            "handLevels": RC.hand_levels_initial(), "handTypeCounts": {},
            "playCount": 0, "jokerSeq": 1, "shopJokers": []}
    RC._advance_blind(old2, CFG)
    eq((old2["ante"], old2["endless"], old2["blindReq"]),
       (4, False, 4000), "旧会话推进用 B8 曲线（Ante 4 小盲 4000）")
    eq(old2["mostPlayed"], "", "旧会话缺字段按兜底值补齐")
    eq(old2["antePlayed"], [], "旧会话缺字段按兜底值补齐")
    # Ante 8+ 的旧会话（旧无尽口径）继续推进：endless 翻转点自然迁移
    old3 = dict(old2)
    old3.update({"blindIndex": 24, "ante": 8, "blindNo": 2})
    RC._advance_blind(old3, CFG)
    eq((old3["ante"], old3["endless"]), (9, True),
       "旧会话 Ante 8 Boss 后推进进无尽层（新口径）")


def t_b8_engine_vocab():
    """引擎词表覆盖全量 28 词条（数据先行底线：文件里的 effect 引擎全认得）。"""
    s = RC.new_session(1, "t", CFG, bcfg=BCFG_T)
    miss = []
    for bid, d in BCFG_T.items():
        probe = dict(s)
        probe["boss"] = bid
        probe["bossMuted"] = False
        if not RC._boss_fx(probe).get("effect"):
            miss.append(bid)
    eq(miss, [], "B8 全量 28 词条 _boss_fx 全部可解析")


def _syn(jid, **kw):
    d = {"id": jid, "name": jid, "desc": "", "cost": 4, "rarity": "common"}
    d.update(kw)
    return d


def _syn_mk(hand, defs, extra=None, ccfg=None, seed=12345):
    """J1/J2 合成小丑会话：只含给定 defs（与生产 84 张隔离），手牌/牌堆受控。"""
    cfg = {d["id"]: d for d in defs}
    s = RC.new_session(seed, "t", cfg, ccfg=ccfg)
    s["hand"] = [dict(c) for c in hand]
    s["deck"] = []
    s["jokers"] = [RC._new_joker(d["id"], d, i + 1)
                   for i, d in enumerate(defs)]
    s["jokerSeq"] = len(defs) + 1
    s["blindReq"] = 10 ** 9
    for k, v in (extra or {}).items():
        s[k] = v
    return s, cfg


def _syn_score(hand, defs, cards=None, extra=None, ccfg=None):
    s, cfg = _syn_mk(hand, defs, extra, ccfg)
    r = RC.play_hand(s, cfg, cards if cards is not None else list(range(len(hand))))
    return r["score"], s, cfg


def t_j1_file_weights():
    import json as _json
    p = os.path.join(ROOT, "data", "rogue_jokers.json")
    with open(p, encoding="utf-8") as f:
        raw = _json.load(f)
    eq(raw["meta"].get("rarityWeights"),
       {"common": 70, "uncommon": 25, "rare": 5, "legendary": 0},
       "J1 数据文件 meta.rarityWeights = 70/25/5/0")
    eq(RC.rarity_weights(None), RC.DEFAULT_RARITY_WEIGHTS,
       "J1 缺省权重 = 引擎默认")
    w = RC.rarity_weights({"rare": 12, "legendary": -3, "bogus": 9})
    eq((w["common"], w["uncommon"], w["rare"], w["legendary"]),
       (70, 25, 12, 0), "J1 配置覆盖/坏键忽略/负值夹 0")
    s, _ = _syn_mk([], [])
    eq(s.get("rarityW"), RC.DEFAULT_RARITY_WEIGHTS, "J1 新局定格权重快照")
    old = {"jokers": [], "seed": 1}
    eq(RC._rarity_weights_of(old), RC.DEFAULT_RARITY_WEIGHTS,
       "J1 旧会话无快照 = 默认权重")


def t_j1_distribution():
    cfg = {}
    for r, n in (("common", 20), ("uncommon", 20), ("rare", 20),
                 ("legendary", 1)):
        for i in range(n):
            jid = "%s%d" % (r[0], i)
            cfg[jid] = {"id": jid, "rarity": r}
    ids = sorted(cfg)
    s = {"seed": 1, "rarityW": RC.DEFAULT_RARITY_WEIGHTS}
    from collections import Counter
    cnt = Counter()
    n = 6000
    for k in range(n):
        s["seed"] = 1000 + k
        jid = RC._pick_joker_weighted(s, cfg, ids, ("dist",), k)
        cnt[cfg[jid]["rarity"]] += 1
    c = cnt["common"] / n
    u = cnt["uncommon"] / n
    r = cnt["rare"] / n
    rec("J1 大样本 common 落在 70%±6", 0.64 <= c <= 0.76, "%.3f" % c)
    rec("J1 大样本 uncommon 落在 25%±6", 0.19 <= u <= 0.31, "%.3f" % u)
    rec("J1 大样本 rare 落在 5%±3", 0.02 <= r <= 0.08, "%.3f" % r)
    eq(cnt["legendary"], 0, "J1 传奇默认权重 0 = 不出")
    # 商店货架同口径：传奇 0 不出
    leg = 0
    for sd in range(1, 301):
        s2 = {"seed": sd, "shopNo": 1, "jokers": [], "jokerSeen": [],
              "rarityW": RC.DEFAULT_RARITY_WEIGHTS}
        for jid in RC._shop_pair(s2, cfg):
            if cfg[jid]["rarity"] == "legendary":
                leg += 1
    eq(leg, 0, "J1 商店 300 局无传奇")


def t_j1_stable_and_specified():
    cfg = {}
    for r in ("common", "uncommon", "rare"):
        for i in range(10):
            jid = "%s_%d" % (r, i)
            cfg[jid] = {"id": jid, "rarity": r}
    cfg["leg0"] = {"id": "leg0", "rarity": "legendary"}
    ids = sorted(cfg)

    def shop(seed):
        s = {"seed": seed, "shopNo": 3, "jokers": [], "jokerSeen": [],
             "rarityW": RC.DEFAULT_RARITY_WEIGHTS}
        return RC._shop_pair(s, cfg)

    a = shop(4242)
    b = shop(4242)
    eq(a, b, "J1 同 seed/同店货架完全稳定")
    rec("J1 不同 seed 货架可不同", shop(4242) != shop(4243), repr((a, shop(4243))))
    s = {"seed": 7, "shopNo": 1, "jokers": [], "jokerSeen": [],
         "rarityW": {"common": 0, "uncommon": 100, "rare": 0, "legendary": 0}}
    picks = []
    for k in range(20):
        s["seed"] = 700 + k
        s["shopNo"] = k + 1
        picks.extend(RC._shop_pair(s, cfg))
    eq(sorted({cfg[x]["rarity"] for x in picks}), ["uncommon"],
       "J1 自定义权重 100% uncommon 生效")

    # 指定稀有度：不走全局档位权重（传奇全局 0 也能生成）
    def gen(rarity):
        s2, cfg2 = _syn_mk([], [cfg["rare_0"], cfg["leg0"]])
        s2["jokers"] = []
        s2["jokerSeq"] = 1
        ok = RC._give_random_joker(s2, cfg2, rarity)
        return ok, (s2["jokers"][-1]["id"] if ok else "")

    legend_ok = 0
    for _ in range(10):
        ok, jid = gen("legendary")
        legend_ok += 1 if (ok and jid == "leg0") else 0
    eq(legend_ok, 10, "J1 指定传奇可生成")
    ok, jid = gen("rare")
    rec("J1 指定 rare 只出 rare", ok and jid == "rare_0", repr((ok, jid)))


def t_j1_empty_and_pack():
    s = {"seed": 1, "rarityW": {"common": 0, "uncommon": 0, "rare": 0,
                                "legendary": 0}}
    eq(RC._pick_joker_weighted(s, {}, [], ("x",), 0), "", "J1 空池返回空串")
    eq(RC._pick_joker_weighted(s, {"a": {"id": "a", "rarity": "common"}},
                               ["a"], ("x",), 0), "",
       "J1 权重全 0 返回空串")
    s["jokers"] = []
    s["jokerSeen"] = []
    s["shopNo"] = 1
    eq(RC._shop_pair(s, {"a": {"id": "a", "rarity": "common"}}), [],
       "J1 权重全 0 商店空货架不抛异常")

    cfg = {}
    for r, n in (("common", 8), ("uncommon", 8), ("rare", 8)):
        for i in range(n):
            jid = "%s%d" % (r[0], i)
            cfg[jid] = {"id": jid, "rarity": r}
    cfg["leg0"] = {"id": "leg0", "rarity": "legendary"}
    pcfg = {"packs": [{"id": "buffoon", "name": "小丑包", "cost": 4,
                       "size": 4, "choose": 1, "kind": "joker",
                       "weight": 1, "family": "buffoon"}]}
    s2, cfg2 = _syn_mk([], [])
    cfg2.update(cfg)
    s2["pdefs"] = RC.pack_defs(pcfg)
    s2["shopNo"] = 1
    got = []
    for k in range(400):
        s2["shopNo"] = k + 1
        got.extend(x["cid"] for x in RC._pack_items(s2, "buffoon", 0, cfg2))
    eq(len(got) % 4, 0, "J1 小丑包张数稳定")
    eq(sum(1 for x in got if cfg[x]["rarity"] == "legendary"), 0,
       "J1 Buffoon 包不刷传奇")

    # 免费小丑标签（指定 rare）→ 只上 rare
    s3, cfg3 = _syn_mk([], [cfg["r0"], cfg["leg0"]])
    s3["jokers"] = []
    s3["jokerSeq"] = 1
    s3["tagFreeJokers"] = [{"rarity": "rare", "ed": ""}]
    s3["shopJokers"] = []
    s3["shopFreeIds"] = []
    RC._apply_tag_shop(s3, cfg3)
    eq([cfg3[x]["rarity"] for x in s3["shopJokers"]], ["rare"],
       "J1 免费 rare 标签只上 rare")


def t_j1_soul_legendary():
    if "the_soul" not in CCFG:
        skip("J1 The Soul 传奇", "无幻灵数据")
        return
    J = dict(JCFG)
    J["syn_legend"] = {"id": "syn_legend", "name": "合成传奇", "desc": "",
                       "rarity": "legendary", "cost": 20}
    s = mk_s2([C(2, 0)], ids=("the_soul",), jcfg=J, money=10)
    s["rarityW"] = {"common": 0, "uncommon": 0, "rare": 0, "legendary": 0}
    RC.use_consumable(s, J, 1)
    eq(RC._rarity_of(J[s["jokers"][-1]["id"]]), "legendary",
       "J1 全局权重全 0 时 The Soul 仍出传奇")


def t_j2_retrigger_chance():
    base = [ _syn("bonus", trigger="card_scored", cond="rank:7",
                  ops=[["chips", 10]]) ]
    plain, _, _ = _syn_score([C(7, 0), C(7, 1)], base)
    dusk, _, _ = _syn_score([C(7, 0), C(7, 1)],
                            base + [_syn("dusk", retrigger={"on": "final_hand",
                                                            "times": 1})],
                            extra={"hands": 1})
    eq((plain, dusk), (88, 156), "J2 Dusk 最后一手全牌复跑")

    s, cfg = _syn_mk([C(7, 0), C(7, 1)],
                     base + [_syn("seltzer", retrigger={
                         "on": "all_scored", "times": 1, "expire_hands": 1})],
                     {"hands": 2})
    first = RC.play_hand(s, cfg, [0, 1])["score"]
    s["hand"] = [C(7, 0), C(7, 1)]
    second = RC.play_hand(s, cfg, [0, 1])["score"]
    eq((first, second, s["jokers"][-1].get("rh")), (156, 88, 0),
       "J2 Seltzer 限次复跑到期停摆")

    blood, _, _ = _syn_score([C(5, 1)], [_syn(
        "blood", chance={"denom": 1, "xmult": 1.5, "cond": "suit:1"})])
    plain2, _, _ = _syn_score([C(5, 1)], [])
    eq((plain2, blood), (10, 15), "J2 Bloodstone 命中 ×1.5")


def t_j2_conditionals():
    plain = _syn_score([C(5, 0)], [])[0]
    acro = _syn_score([C(5, 0)], [_syn("acro", xmult_if="final_hand",
                                       xmult=3)], extra={"hands": 1})[0]
    eq((plain, acro), (10, 30), "J2 Acrobat 最后一手 ×3")

    s, cfg = _syn_mk([C(7, 0), C(7, 1)],
                     [_syn("sharp", xmult_if="hand_type_repeated", xmult=3)],
                     {"hands": 4})
    first = RC.play_hand(s, cfg, [0, 1])["score"]
    s["hand"] = [C(7, 0), C(7, 1)]
    second = RC.play_hand(s, cfg, [0, 1])["score"]
    eq((first, second), (48, 144), "J2 Card Sharp 同关重复牌型 ×3")

    lic = _syn_score([C(5, 0)],
                     [_syn("lic", xmult_if="enhanced_deck_ge:1", xmult=3)],
                     extra={"extraCards": [{"r": 2, "s": 0, "enh": "bonus",
                                            "cid": "x:1"}]})[0]
    eq((plain, lic), (10, 30), "J2 Driver's License 增强牌数门槛")

    stencil = _syn_score([C(5, 0)], [_syn(
        "stencil", xmult_empty={"base": 1, "per": 1})])[0]
    eq((plain, stencil), (10, 50), "J2 Joker Stencil 空槽 ×5")

    base = _syn("base", rarity="rare", xmult_per_rarity={
        "rarity": "uncommon", "xmult": 1.5})
    bb = _syn_score([C(5, 0)], [base,
                                _syn("u1", rarity="uncommon"),
                                _syn("u2", rarity="uncommon")])[0]
    eq((plain, bb), (10, 22), "J2 Baseball 每个 Uncommon ×1.5")

    loy = _syn_score([C(5, 0)], [_syn(
        "loyal", xmult_cycle={"every": 6, "xmult": 4})],
        extra={"playCount": 5})[0]
    eq((plain, loy), (10, 40), "J2 Loyalty Card 每 6 手 ×4（wiki）")

    ramen = _syn_score([C(5, 0)], [_syn(
        "ramen", xmult_decay={"base": 2, "step": 0.01})],
        extra={"discardsUsed": 10})[0]
    eq((plain, ramen), (10, 19), "J2 Ramen 每弃一次衰减")


def t_j2_targets():
    s, _ = _syn_mk([], [])
    suit = RC._target_suit(s)
    anc = _syn_score([C(5, suit)], [_syn(
        "anc", xmult_target={"kind": "suit", "xmult": 1.5})])[0]
    eq(anc, 15, "J2 Ancient 目标花色 ×1.5")
    r, ss = RC._target_card(s)
    plain_idol = _syn_score([C(r, ss)], [])[0]
    idol = _syn_score([C(r, ss)], [_syn(
        "idol", xmult_target={"kind": "card", "xmult": 2})])[0]
    eq(idol, plain_idol * 2, "J2 The Idol 目标牌 ×2")


def t_j2_growth():
    s, cfg = _syn_mk([C(2, 0), C(2, 1)], [_syn(
        "wee", growth=[{"on": "card_scored", "cond": "rank:2",
                        "op": ["chips", 8]}])], {"hands": 4})
    RC.play_hand(s, cfg, [0, 1])
    eq(s["jokers"][0]["g"], [16], "J2 Wee 两张 2 计分 +16")
    s["hand"] = [C(2, 0), C(2, 1)]
    eq(RC.play_hand(s, cfg, [0, 1])["score"], 60, "J2 Wee 成长下一手生效")

    vamp = _syn("vamp", strip_enh=True,
                xgrowth={"on": "enhanced_scored", "bp": 10})
    s2, cfg2 = _syn_mk([EC(5, 0, enh="bonus")], [vamp], {"hands": 3})
    RC.play_hand(s2, cfg2, [0])
    eq(s2.get("enhScored"), 1, "J2 Vampire 增强牌计分计数")
    eq((s2["hand"][0].get("enh"), _card_mod_enh(s2, 5, 0)), (None, ""),
       "J2 Vampire 剥掉增强")
    s2["hand"] = [C(5, 0)]
    eq(RC.play_hand(s2, cfg2, [0])["score"], 11, "J2 Vampire ×1.1")

    eq(_syn_score([C(5, 0)], [_syn(
        "holo", xgrowth={"on": "cards_added", "bp": 25})],
        extra={"extraCards": [{"r": 2, "s": 0, "cid": "x:1"},
                              {"r": 3, "s": 0, "cid": "x:2"},
                              {"r": 4, "s": 0, "cid": "x:3"},
                              {"r": 5, "s": 0, "cid": "x:4"}]})[0], 20,
       "J2 Hologram 每张新增牌 ×1.25")
    eq(_syn_score([C(5, 0)], [_syn(
        "hitr", xgrowth={"on": "discarded_jacks", "bp": 50})],
        extra={"discardedJacks": 2})[0], 20,
       "J2 Hit the Road 每张弃掉的 J ×1.5")
    eq(_syn_score([C(5, 0)], [_syn(
        "steel", xgrowth={"on": "steel_cards", "bp": 20})],
        extra={"extraCards": [{"r": 2, "s": 0, "enh": "steel",
                               "cid": "x:1"}]})[0], 12,
       "J2 Steel Joker 每张钢铁牌 ×1.2")
    eq(_syn_score([C(5, 0)], [_syn(
        "stone", trigger="scaler", key="stone_cards",
        ops=[["chips", 25]])],
        extra={"extraCards": [{"r": 2, "s": 0, "enh": "stone",
                               "cid": "x:1"}]})[0], 35,
       "J2 Stone Joker 每张石头牌 +25 筹码")
    eq(_syn_score([C(5, 0)], [_syn(
        "throw", xgrowth={"on": "blinds_skipped", "bp": 25})],
        extra={"skipCount": 2})[0], 15,
       "J2 Throwback 每跳过一关 ×1.25")
    eq(_syn_score([C(5, 0)], [_syn(
        "yor", xgrowth={"on": "discards", "bp": 100, "div": 23})],
        extra={"discardedCards": 46})[0], 30,
       "J2 Yorick 每 23 张弃牌 +1")

    s3, cfg3 = _syn_mk([C(5, 0)], [_syn(
        "canio", xgrowth={"on": "destroyed_faces", "bp": 100})])
    RC._remove_card_forever(s3, C(11, 0))
    RC._remove_card_forever(s3, C(12, 1))
    eq(RC.play_hand(s3, cfg3, [0])["score"], 30, "J2 Canio 每销毁人头 +1")

    s4, cfg4 = _syn_mk([C(5, 0)], [_syn(
        "obelisk", obelisk=True, xgrowth={"on": "obelisk", "bp": 20})],
        {"mostPlayed": "pair", "hands": 3})
    s4["jokers"][0]["ob"] = 3
    eq(RC.play_hand(s4, cfg4, [0])["score"], 16, "J2 Obelisk ×1.6")
    eq(s4["jokers"][0]["ob"], 4, "J2 Obelisk 未打最常牌型累积")
    s4["hand"] = [C(7, 0), C(7, 1)]
    RC.play_hand(s4, cfg4, [0, 1])
    eq(s4["jokers"][0]["ob"], 0, "J2 Obelisk 打到最常牌型清零")


def _card_mod_enh(sess, r, s):
    return (sess.get("cardMods") or {}).get("%d:%d" % (r, s), {}).get("enh", "")


def t_j2_cardmods():
    s, cfg = _syn_mk([C(11, 0)], [_syn(
        "midas", convert_played={"cond": "face", "enh": "gold"})],
        {"hands": 3})
    RC.play_hand(s, cfg, [0])
    eq(_card_mod_enh(s, 11, 0), "gold", "J2 Midas Mask 计分人头变金")

    s, cfg = _syn_mk([C(5, 0)], [_syn(
        "hiker", card_growth={"chips": 5, "cond": "rank:5"})],
        {"hands": 3})
    RC.play_hand(s, cfg, [0])
    eq((s.get("cardMods") or {}).get("5:0", {}).get("chip"), 5,
       "J2 Hiker 永久 +5 筹码落 cardMods")
    s["hand"] = [C(5, 0)]
    eq(RC.play_hand(s, cfg, [0])["score"], 15,
       "J2 Hiker 永久筹码下一手计入")


def t_j2_blind_start():
    s, cfg = _syn_mk([], [_syn("burglar", blind_start={
        "mod": {"hands": 3}, "discards_zero": True})],
        {"hands": 4, "discards": 3})
    RC._blind_start_apply(s, cfg)
    eq((s["hands"], s["discards"]), (7, 0), "J2 Burglar +3 手/弃牌清零")

    s, cfg = _syn_mk([], [_syn("marble", blind_start={
        "add_card": {"enh": "stone"}})])
    RC._blind_start_apply(s, cfg)
    eq((len(s["extraCards"]), s["extraCards"][0].get("enh")), (1, "stone"),
       "J2 Marble 加一张石头牌")

    s, cfg = _syn_mk([], [_syn("cert", blind_start={
        "add_card": {"random": True, "seal": True}})])
    RC._blind_start_apply(s, cfg)
    rec("J2 Certificate 加一张带蜡封的随机牌", bool(s["extraCards"][0].get("seal")),
        repr(s["extraCards"]))

    s, cfg = _syn_mk([], [
        _syn("cer", blind_start={"destroy_right": True},
             growth=[{"on": "neighbor_sell", "op": ["mult", 2]}]),
        _syn("victim", cost=6)])
    RC._blind_start_apply(s, cfg)
    eq(([j["id"] for j in s["jokers"]], s["jokers"][0]["g"]),
       (["cer"], [6]), "J2 Ceremonial Dagger 销毁右邻并 +2×卖价")

    s, cfg = _syn_mk([C(5, 0)], [
        _syn("mad", blind_start={"destroy_random": True},
             per_blind_xmult=0.5),
        _syn("dummy")])
    RC._blind_start_apply(s, cfg)
    eq([j["id"] for j in s["jokers"]], ["mad"], "J2 Madness 销毁随机小丑")
    s["hand"] = [C(5, 0)]
    eq(RC.play_hand(s, cfg, [0])["score"], 15, "J2 Madness 每次选盲注 ×0.5")

    s, cfg = _syn_mk([], [_syn("chicot", boss_mute=True)])
    s["blindNo"] = 2
    s["bossDefs"] = {"bwall": {"id": "bwall", "effect": "wall",
                               "param": {"hp_mult": 4}}}
    s["boss"] = "bwall"
    s["ante"] = 1
    RC._blind_start_apply(s, cfg)
    eq((s.get("bossMuted"), RC._boss_fx(s)), (True, {}),
       "J2 Chicot 常驻禁用 Boss 词条")


def t_j2_round_end():
    s, cfg = _syn_mk([], [_syn("egg", growth=[
        {"on": "round_end", "op": ["sell_value", 3]}])])
    RC._round_end(s, cfg)
    eq(s["jokers"][0].get("sv"), 3, "J2 Egg 每关自身卖价 +$3")

    s, cfg = _syn_mk([], [_syn("gift", jokers_sell_value=True),
                          _syn("other", cost=6)])
    RC._round_end(s, cfg)
    eq(s["jokers"][1].get("sv"), 1, "J2 Gift Card 其他小丑卖价 +$1")

    s, cfg = _syn_mk([], [_syn("rocket", round_end_money=1)])
    s["money"] = 10
    RC._round_end(s, cfg)
    eq(s["money"], 11, "J2 Rocket 每关 +$1")

    s, cfg = _syn_mk([], [_syn("vag", round_end_make={
        "cond": "money_le:4", "kind": "tarot"})], ccfg=CCFG)
    s["money"] = 4
    n0 = len(s["consumables"])
    RC._round_end(s, cfg)
    eq(len(s["consumables"]), n0 + 1, "J2 Vagabond 钱 ≤$4 关底造塔罗")

    s, cfg = _syn_mk([], [_syn(
        "sat", trigger="round_end", ops=[["money", 1]],
        per="planets_used")])
    s["money"] = 10
    s["planetsUsed"] = 3
    RC._round_end(s, cfg)
    eq(s["money"], 13, "J2 Satellite 每张星球 +$1")

    s, cfg = _syn_mk([], [_syn("turtle", mod_decay={
        "hand_size": 5, "start": 5, "per_round": -1})])
    eq(RC.effective_hand_size(s, cfg), 13, "J2 Turtle Bean 起手 +5")
    RC._round_end(s, cfg)
    eq((s["jokers"][0].get("md"), RC.effective_hand_size(s, cfg)), (4, 12),
       "J2 Turtle Bean 每关 -1 手牌")

    s, cfg = _syn_mk([], [_syn("moon", extra_interest=1)])
    s["money"] = 10
    eq(RC._payout(s, cfg)["interest"], 4, "J2 To the Moon 额外一份利息")

    s, cfg = _syn_mk([], [_syn("rocket2", boss_kill_money=2)],
                     {"blindNo": 2, "ante": 1, "money": 0, "hands": 0,
                      "discards": 0, "roundScore": 0, "blindReq": 0})
    RC._settle_blind(s, cfg)
    eq(s["money"], 7, "J2 Rocket 击败 Boss 额外 +$2")

    s, cfg = _syn_mk([], [_syn("perkeo", shop_exit_negative=True)],
                     ccfg=CCFG, extra={"phase": "shop",
                                       "consumables": [
                                           {"uid": 1, "id": "mercury"}]})
    RC._shop_exit_jokers(s, cfg)
    eq((len(s["consumables"]), s["consumables"][-1].get("neg")), (2, True),
       "J2 Perkeo 离店复制负片消耗品")


def t_j2_economy():
    s, cfg = _syn_mk([], [_syn("cc", debt_limit=20),
                          _syn("stuff", cost=10)],
                     {"money": 0, "phase": "shop", "shopJokers": ["stuff"],
                      "shopEds": {}, "shopStickers": {}, "consumables": []})
    RC.shop_action(s, cfg, "buy", "stuff")
    eq(s["money"], -10, "J2 Credit Card 可买到 -$10")

    other = _syn("other", cost=6)
    sw = _syn_score([C(5, 0)], [_syn("swash", sell_sum_mult=True), other])[0]
    eq(sw, 40, "J2 Swashbuckler 其他小丑卖价进倍率")

    s, cfg = _syn_mk([], [_syn("astro", free_planets=True)], ccfg=CCFG)
    eq(RC._consumable_price(s, cfg, "mercury"), 0,
       "J2 Astronomer 星球卡免费")
    eq(RC._pack_price(s, cfg, {"kind": "planet", "cost": 6}), 0,
       "J2 Astronomer 天界包免费")

    s, cfg = _syn_mk([], [_syn("show", allow_dupes=True),
                          _syn("owned")], {"jokerSeen": ["show", "owned"]})
    eq(len(RC._shop_pair(s, cfg)), 2, "J2 Showman 允许重复上架已持有")


def t_j2_discard_play():
    s, cfg = _syn_mk([C(5, 0), C(6, 1)], [_syn(
        "trade", discard_hook={"once_per_blind": True, "single": True,
                               "destroy": True, "money": 3})],
        {"discards": 3, "money": 10})
    RC.discard_cards(s, cfg, [0])
    eq((s["money"], RC.cards_removed(s)), (13, 1),
       "J2 Trading Card 单弃销毁 +$3")

    s, cfg = _syn_mk([C(7, 0), C(7, 1), C(2, 2)], [
        _syn("burnt", discard_hook={"once_per_blind": True,
                                    "upgrade_hand_type": True})],
        {"discards": 3})
    before = s["handLevels"]["pair"]["chips"]
    RC.discard_cards(s, cfg, [0, 1])
    eq(s["handLevels"]["pair"]["chips"], before + 10,
       "J2 Burnt Joker 首次弃牌升级牌型")

    s, cfg = _syn_mk([], [_syn("castle", growth=[
        {"on": "discard", "cond": "suit_target", "op": ["chips", 3]}])],
        {"discards": 3})
    want = RC._target_suit(s)
    s["hand"] = [C(5, want)]
    RC.discard_cards(s, cfg, [0])
    eq(s["jokers"][0]["g"], [3], "J2 Castle 目标花色弃牌 +3 筹码")

    s, cfg = _syn_mk([C(6, 0)], [_syn("sixth", play_once={
        "once_per_blind": True, "single": True, "rank": 6,
        "destroy": True, "make": "spectral"})], ccfg=CCFG,
        extra={"hands": 3})
    n0 = len(s["consumables"])
    RC.play_hand(s, cfg, [0])
    eq((RC.cards_removed(s), len(s["consumables"])), (1, n0 + 1),
       "J2 Sixth Sense 销毁单张 6 并造幻灵")

    s, cfg = _syn_mk([C(9, 0)], [_syn("dna", play_once={
        "once_per_blind": True, "single": True, "copy_card": True})],
        {"hands": 3})
    RC.play_hand(s, cfg, [0])
    eq([(c["r"], c["s"]) for c in s["extraCards"]], [(9, 0)],
       "J2 DNA 首手单牌复制进牌组")

    s, cfg = _syn_mk([C(5, 1), C(6, 1), C(7, 1), C(8, 1), C(9, 1)],
                     [_syn("seance", trigger="hand_contains", cond="flush",
                           make="spectral")], ccfg=CCFG, extra={"hands": 3})
    n0 = len(s["consumables"])
    RC.play_hand(s, cfg, [0, 1, 2, 3, 4])
    eq(len(s["consumables"]), n0 + 1, "J2 Séance 同花造幻灵")


def t_j2_on_sell():
    s, cfg = _syn_mk([], [_syn("luch", on_sell="boss_mute")],
                     {"phase": "blind", "blindNo": 2, "ante": 1,
                      "boss": "bwall",
                      "bossDefs": {"bwall": {"id": "bwall",
                                             "effect": "wall",
                                             "param": {"hp_mult": 4}}}})
    RC.shop_action(s, cfg, "sell", 1)
    eq(s.get("bossMuted"), True, "J2 Luchador 卖出禁用本关 Boss")

    s, cfg = _syn_mk([], [_syn("cola", on_sell="double_tag")],
                     {"phase": "blind"})
    RC.shop_action(s, cfg, "sell", 1)
    eq(s.get("doubleTag"), True, "J2 Diet Cola 卖出获得双倍标签")

    s, cfg = _syn_mk([], [
        _syn("invis", on_sell={"kind": "duplicate_joker", "rounds": 2}),
        _syn("target", cost=6)], {"phase": "blind"})
    s["jokers"][0]["ra"] = 2
    RC.shop_action(s, cfg, "sell", 1)
    eq([(j["id"], j["uid"]) for j in s["jokers"]],
       [("target", 2), ("target", 3)],
       "J2 Invisible Joker 满 2 关卖出复制随机小丑")


def t_j2_copy():
    jok = _syn("plain", trigger="static", ops=[["mult", 4]])
    bp = _syn("bp", copy=1)
    eq(_syn_score([C(5, 0)], [jok])[0], 50, "J2 基准：单张 Joker +4")
    eq(_syn_score([C(5, 0)], [bp, jok])[0], 90,
       "J2 Blueprint 复制右侧（本体+复制各触发一次）")
    bs = _syn("bs", copy=-1)
    eq(_syn_score([C(5, 0)], [jok, bs])[0], 90,
       "J2 Brainstorm 复制左侧（本体+复制各触发一次）")

    s, cfg = _syn_mk([C(5, 0), C(6, 0), C(7, 0), C(8, 0)],
                     [bp, _syn("ff", four_fingers=True)])
    eq(RC.play_hand(s, cfg, [0, 1, 2, 3])["handType"], "straight_flush",
       "J2 Blueprint 复制 Four Fingers（4 张同花顺）")

    dead = _syn("dead", trigger="static", ops=[["mult", 4]],
                stk=None)
    s, cfg = _syn_mk([C(5, 0)], [bp, dead])
    s["jokers"][1]["stk"] = ["perishable"]
    s["jokers"][1]["pr"] = 0
    eq(RC.play_hand(s, cfg, [0])["score"], 10,
       "J2 复制到的易逝失效小丑不生效")


# J2 补卡 66 张：id ↔ balatrowiki 英文名（数据行 note 必须以「英文名=」开头）
NEW_J2 = {
    "rg_credit_card": "Credit Card", "rg_egg": "Egg",
    "rg_swashbuckler": "Swashbuckler", "rg_joker_stencil": "Joker Stencil",
    "rg_ceremonial_dagger": "Ceremonial Dagger", "rg_marble_joker": "Marble Joker",
    "rg_loyalty_card": "Loyalty Card", "rg_dusk": "Dusk",
    "rg_fibonacci": "Fibonacci", "rg_steel_joker": "Steel Joker",
    "rg_burglar": "Burglar", "rg_sixth_sense": "Sixth Sense",
    "rg_hiker": "Hiker", "rg_card_sharp": "Card Sharp",
    "rg_madness": "Madness", "rg_seance": "Séance",
    "rg_vampire": "Vampire", "rg_hologram": "Hologram",
    "rg_rocket": "Rocket", "rg_midas_mask": "Midas Mask",
    "rg_luchador": "Luchador", "rg_gift_card": "Gift Card",
    "rg_turtle_bean": "Turtle Bean", "rg_to_the_moon": "To the Moon",
    "rg_stone_joker": "Stone Joker", "rg_bull": "Bull",
    "rg_diet_cola": "Diet Cola", "rg_trading_card": "Trading Card",
    "rg_spare_trousers": "Spare Trousers", "rg_ramen": "Ramen",
    "rg_seltzer": "Seltzer", "rg_castle": "Castle",
    "rg_mr_bones": "Mr. Bones", "rg_acrobat": "Acrobat",
    "rg_sock_and_buskin": "Sock and Buskin", "rg_certificate": "Certificate",
    "rg_throwback": "Throwback", "rg_rough_gem": "Rough Gem",
    "rg_bloodstone": "Bloodstone", "rg_arrowhead": "Arrowhead",
    "rg_onyx_agate": "Onyx Agate", "rg_showman": "Showman",
    "rg_the_idol": "The Idol", "rg_satellite": "Satellite",
    "rg_astronomer": "Astronomer", "rg_dna": "DNA",
    "rg_vagabond": "Vagabond", "rg_obelisk": "Obelisk",
    "rg_baseball_card": "Baseball Card", "rg_ancient_joker": "Ancient Joker",
    "rg_blueprint": "Blueprint", "rg_wee_joker": "Wee Joker",
    "rg_hit_the_road": "Hit the Road", "rg_the_duo": "The Duo",
    "rg_the_trio": "The Trio", "rg_the_family": "The Family",
    "rg_the_order": "The Order", "rg_invisible_joker": "Invisible Joker",
    "rg_brainstorm": "Brainstorm", "rg_drivers_license": "Driver's License",
    "rg_burnt_joker": "Burnt Joker", "rg_canio": "Canio",
    "rg_triboulet": "Triboulet", "rg_yorick": "Yorick",
    "rg_chicot": "Chicot", "rg_perkeo": "Perkeo",
}


def t_j2_data():
    """J2 落地数据完整性：150 张、稀有度 61/64/20/5、贴纸唯一且存在、
    66 张新卡 id/EnglishName/note 对应、前端稀有度档不硬编码三档。"""
    eq(len(JCFG), 150, "J2 数据文件小丑总数 = 150")
    eq(sorted(x for x in JCFG if x.startswith("syn_")), [],
       "J2 无合成卡混入数据文件")
    eq((JCFG.get("rg_stuntman") or {}).get("rarity"), "rare",
       "J2 Stuntman 稀有度按 wiki 修正为 Rare")
    from collections import Counter
    cnt = Counter(r.get("rarity") for r in JCFG.values())
    eq((cnt["common"], cnt["uncommon"], cnt["rare"], cnt["legendary"]),
       (61, 64, 20, 5), "J2 稀有度分布 61/64/20/5")

    # 66 张新卡全部落库；note 以 balatrowiki 英文名开头（梗名在 name）
    miss = sorted(set(NEW_J2) - set(JCFG))
    eq(miss, [], "J2 66 张新卡 id 全部落库")
    bade = []
    for jid, en in NEW_J2.items():
        r = JCFG.get(jid) or {}
        if not str(r.get("note") or "").startswith(en + "="):
            bade.append("%s note 未以 %r 开头" % (jid, en + "="))
        if r.get("id") != jid or not r.get("name"):
            bade.append("%s 行缺 id/name" % jid)
    eq(bade, [], "J2 66 张新卡 note 的 EnglishName 与 wiki 对应")

    # 贴纸：全 150 唯一、全部存在；66 张新卡只用闲置池（旧 84 不重复另测）
    sp = os.path.join(ROOT, "data", "stickers.json")
    with open(sp, encoding="utf-8") as f:
        sticker_ids = {x["id"] for x in json.load(f)}
    all_stk = [str(r.get("sticker")) for r in JCFG.values()]
    eq(len(all_stk), len(set(all_stk)), "J2 150 张贴纸无重复")
    eq([s for s in all_stk if s not in sticker_ids], [],
       "J2 全部贴纸存在于 data/stickers.json")
    pool = set("01,15,31,47,49,70,72,73,76,84,86,88,89,90,98,99,100,102,103,"
               "105".split(",")) | {str(i) for i in range(106, 153)}
    new_stk = [str(JCFG[j].get("sticker")) for j in NEW_J2]
    eq(sorted(set(new_stk) - pool), [], "J2 新卡贴纸全部来自指定闲置池")
    eq(len(set(new_stk)), 66, "J2 新卡 66 张贴纸各不相同")

    # 前端图鉴/卡面稀有度档：数据里有的档位必须在 RG_RARITY 里有中文/class，
    # 不许再把 84 张三档写死（否则 Legendary 全部回落 common）。
    js = os.path.join(ROOT, "js", "rogue.js")
    with open(js, encoding="utf-8") as f:
        src = f.read()
    blk = src.split("var RG_RARITY = {", 1)[-1].split("};", 1)[0]
    for rar in sorted(cnt):
        rec("J2 前端 RG_RARITY 含 %s" % rar, ("%s:" % rar) in blk,
            blk[:120])


def t_j2_landing_effects():
    """J2 落地卡实测：直接拿 data/rogue_jokers.json 的真行，数值按 wiki 手算
    （基准：单张 5 高牌 = 5+5=10 筹码 ×1；对子 5+5 = 20 筹码 ×2 = 40）。"""
    eq(_syn_score([C(5, 0)], [])[0], 10, "J2 落地基准 单张 5 = 10")

    # Credit Card：可负 $20；买 $15 的小丑后钱包 -15
    s, cfg = _syn_mk([], [JCFG["rg_credit_card"], _syn("buy", cost=15)],
                     {"money": 0, "phase": "shop", "shopJokers": ["buy"],
                      "shopEds": {}, "shopStickers": {}, "consumables": []})
    eq(RC._debt_floor(s, cfg), 20, "J2 落地 Credit Card debt_limit=20")
    RC.shop_action(s, cfg, "buy", "buy")
    eq(s["money"], -15, "J2 落地 Credit Card 买到 -$15")

    # Swashbuckler：另一张 $8 小丑卖价 4 → +4 倍率 → 10×(1+4)=50
    eq(_syn_score([C(5, 0)], [JCFG["rg_swashbuckler"],
                              _syn("other", cost=8)])[0], 50,
       "J2 落地 Swashbuckler 卖价进倍率 50")

    # Joker Stencil：5 槽只放它 = 1+1×4 = ×5；放满 5 张 = ×1
    eq(_syn_score([C(5, 0)], [JCFG["rg_joker_stencil"]])[0], 50,
       "J2 落地 Joker Stencil 4 空槽 ×5 = 50")
    full = [JCFG["rg_joker_stencil"]] + [_syn("d%d" % i) for i in range(4)]
    eq(_syn_score([C(5, 0)], full)[0], 10,
       "J2 落地 Joker Stencil 槽满 ×1 = 10")

    # Blueprint / Brainstorm：复制 +4 倍率 Joker → 10×(1+4+4)=90
    eq(_syn_score([C(5, 0)], [JCFG["rg_blueprint"],
                              JCFG["rg_joker"]])[0], 90,
       "J2 落地 Blueprint 复制右侧 +4 → 90")
    eq(_syn_score([C(5, 0)], [JCFG["rg_joker"],
                              JCFG["rg_brainstorm"]])[0], 90,
       "J2 落地 Brainstorm 复制左侧 +4 → 90")

    # Canio：销毁 2 张人头 → ×3；单张 5 = 10×3=30
    s, cfg = _syn_mk([C(5, 0)], [JCFG["rg_canio"]])
    RC._remove_card_forever(s, C(11, 0))
    RC._remove_card_forever(s, C(12, 1))
    eq(RC.play_hand(s, cfg, [0])["score"], 30, "J2 落地 Canio 销毁 2 人头 ×3 = 30")

    # Yorick：弃 46 张 = 46//23 = 2 → ×3；10×3=30
    eq(_syn_score([C(5, 0)], [JCFG["rg_yorick"]],
                  extra={"discardedCards": 46})[0], 30,
       "J2 落地 Yorick 46 弃牌 ×3 = 30")

    # Triboulet：K 单张 = 5+10=15 筹码，×2 = 30
    eq(_syn_score([C(13, 0)], [JCFG["rg_triboulet"]])[0], 30,
       "J2 落地 Triboulet K 计分 ×2 = 30")

    # Driver's License：16 张增强牌 ×3；15 张不够 = ×1
    enh16 = [{"r": 2, "s": 0, "enh": "bonus", "cid": "x:%d" % i}
             for i in range(1, 17)]
    eq(_syn_score([C(5, 0)], [JCFG["rg_drivers_license"]],
                  extra={"extraCards": enh16})[0], 30,
       "J2 落地 Driver's License 16 增强 ×3 = 30")
    eq(_syn_score([C(5, 0)], [JCFG["rg_drivers_license"]],
                  extra={"extraCards": enh16[:15]})[0], 10,
       "J2 落地 Driver's License 15 增强不触发 = 10")

    # Burglar：+3 手、弃牌清零
    s, cfg = _syn_mk([], [JCFG["rg_burglar"]], {"hands": 4, "discards": 3})
    RC._blind_start_apply(s, cfg)
    eq((s["hands"], s["discards"]), (7, 0),
       "J2 落地 Burglar +3 手/弃牌清零")

    # Trading Card：本关首次单弃销毁 +$3
    s, cfg = _syn_mk([C(5, 0), C(6, 1)], [JCFG["rg_trading_card"]],
                     {"discards": 3, "money": 10})
    RC.discard_cards(s, cfg, [0])
    eq((s["money"], RC.cards_removed(s)), (13, 1),
       "J2 落地 Trading Card 单弃销毁 +$3")

    # Egg：每关自身卖价 +$3，卖价 4//2=2 → (4+3)//2=3
    s, cfg = _syn_mk([], [JCFG["rg_egg"]])
    before = RC.sell_value_for(s, cfg["rg_egg"], s["jokers"][0])
    RC._round_end(s, cfg)
    after = RC.sell_value_for(s, cfg["rg_egg"], s["jokers"][0])
    eq((before, s["jokers"][0].get("sv"), after), (2, 3, 3),
       "J2 落地 Egg 每关卖价 +$3（2→3）")

    # The Duo：对子 20 筹码×2=40，再 ×2 = 80
    eq(_syn_score([C(5, 0), C(5, 1)], [])[0], 40, "J2 落地基准 对子 5 = 40")
    eq(_syn_score([C(5, 0), C(5, 1)], [JCFG["rg_the_duo"]])[0], 80,
       "J2 落地 The Duo 对子 ×2 = 80")

    # Hit the Road：每张弃 J ×0.5；2 张 → ×2 = 20；新盲注清零
    s, cfg = _syn_mk([C(5, 0)], [JCFG["rg_hit_the_road"]],
                     {"discardedJacks": 2})
    eq(RC.play_hand(s, cfg, [0])["score"], 20,
       "J2 落地 Hit the Road 弃 2 张 J ×2 = 20")
    RC._blind_start_apply(s, cfg)
    eq(s.get("discardedJacks"), 0, "J2 落地 Hit the Road 新盲注计数清零")

    # Madness：wiki 只在小/大盲成长；Boss 关不叠 bx、不毁卡
    s, cfg = _syn_mk([], [JCFG["rg_madness"], _syn("dummy")], {"blindNo": 2})
    RC._blind_start_apply(s, cfg)
    eq((len(s["jokers"]), s["jokers"][0].get("bx")), (2, 0),
       "J2 落地 Madness Boss 关不叠不毁")
    s["blindNo"] = 0
    RC._blind_start_apply(s, cfg)
    eq((len(s["jokers"]), s["jokers"][0].get("bx")), (1, 1),
       "J2 落地 Madness 小盲叠 +0.5 并毁随机")

    # Obelisk：实例连续 3 次 → ×1.6 = 16（未打最常牌型再 +1）
    s, cfg = _syn_mk([C(5, 0)], [JCFG["rg_obelisk"]],
                     {"mostPlayed": "pair", "hands": 3})
    s["jokers"][0]["ob"] = 3
    eq(RC.play_hand(s, cfg, [0])["score"], 16,
       "J2 落地 Obelisk 3 连 ×1.6 = 16")
    eq(s["jokers"][0]["ob"], 4, "J2 落地 Obelisk 未打最常牌型 +1")

    # Ancient Joker：本关目标花色 ×1.5（10→15）
    base, _ = _syn_mk([], [])
    suit = RC._target_suit(base)
    eq(_syn_score([C(5, suit)], [JCFG["rg_ancient_joker"]])[0], 15,
       "J2 落地 Ancient 目标花色 ×1.5 = 15")

    # The Idol：命中目标点数+花色 ×2（基准 5+rank）
    r, ss = RC._target_card(base)
    plain = _syn_score([C(r, ss)], [])[0]
    eq(_syn_score([C(r, ss)], [JCFG["rg_the_idol"]])[0], plain * 2,
       "J2 落地 The Idol 目标牌 ×2")

    # Astronomer：星球卡 / 天界包 0 元
    s, cfg = _syn_mk([], [JCFG["rg_astronomer"]], ccfg=CCFG)
    eq((RC._consumable_price(s, cfg, "mercury"),
        RC._pack_price(s, cfg, {"kind": "planet", "cost": 6})), (0, 0),
       "J2 落地 Astronomer 星球/天界包免费")

    # Perkeo：离店复制一张负片消耗品
    s, cfg = _syn_mk([], [JCFG["rg_perkeo"]], ccfg=CCFG,
                     extra={"phase": "shop",
                            "consumables": [{"uid": 1, "id": "mercury"}]})
    RC._shop_exit_jokers(s, cfg)
    eq((len(s["consumables"]), s["consumables"][-1].get("neg")), (2, True),
       "J2 落地 Perkeo 离店复制负片")

    # Chicot：常驻禁用 Boss 词条
    s, cfg = _syn_mk([], [JCFG["rg_chicot"]])
    s["blindNo"] = 2
    s["bossDefs"] = {"bwall": {"id": "bwall", "effect": "wall",
                               "param": {"hp_mult": 4}}}
    s["boss"] = "bwall"
    s["ante"] = 1
    RC._blind_start_apply(s, cfg)
    eq((s.get("bossMuted"), RC._boss_fx(s)), (True, {}),
       "J2 落地 Chicot 禁用 Boss 词条")



def t_v3_decor_ui():
    """v4：5 张设置卡各带一枚 64×90 装饰牌背 + 动词按状态分化（静态契约检查）。"""
    src = open(os.path.join(ROOT, "js", "rogue.js"), encoding="utf-8").read()
    html = open(os.path.join(ROOT, "index.html"), encoding="utf-8").read()
    keys = ("flag", "cards", "steps", "stamp", "bag")
    rec("v4 5 张卡各配一枚装饰（decor key 齐全）",
        all(("decor:'%s'" % k) in src for k in keys)
        and src.count("setup-card--decor") >= 1)
    rec("v4 sprite 含 5 枚 decor-* 纹章（80×112，独立不复用 20×20）",
        all(('id="decor-%s"' % k) in html for k in keys)
        and html.count('viewBox="0 0 80 112"') >= 5
        and "icon-deck-decor" not in html)
    rec("v4 装饰不参与交互（aria-hidden + pointer-events:none + opacity .20）",
        "pointer-events:none" in html and "opacity:.20" in html
        and 'class="decor" aria-hidden="true"' in src)
    rec("v4 装饰几何避开动词列（right:120 + 单层 mask，无双层 intersect）",
        "right:120px" in html and "mask-composite" not in html.split("setup-card--decor")[1][:1200])
    rec("v4 移动端 5 张统一隐藏装饰",
        "@media(max-width:767px){.setup-card--decor .decor{display:none}}" in html)
    rec("v4 动词按状态分化（idle=选择 / 已配置=更换）",
        "(st==='idle')?'选择':'更换'" in src)

    # v5：身份色（data-tone 五色）+ 明确不染色的三处
    tones = {"flag": "#5B9CF0", "cards": "#9AAFA2", "steps": "#E6EFE9",
             "stamp": "#E5645C", "bag": "#E8C24A"}
    rec("v5 5 个 data-tone 齐全且色值与赌注色阶同源",
        all(('data-tone="%s"' % k) in html and ('--tone:%s;' % v) in html
            for k, v in tones.items()))
    rec("v5 动词未被身份色染色（仍是 accent）",
        ".setup-card--decor .action { color:var(--rgp-accent); }" in html)
    rec("v5 纹章未被身份色染色（仍是 muted + opacity .20）",
        ".setup-card--decor .decor  { color:var(--rgp-muted); opacity:.20; }" in html)
    rec("v5 data-state 不再给图标容器/左边框改色相",
        '[data-state="done"] .setup-ico' not in html
        and '[data-state="risk"] .setup-ico' not in html
        and '[data-state="done"]{border-left:3px solid' not in html)
    rec("竖屏配置卡沿用 112px 等高和 20px 主值",
        '.rg2-start .setup-card{min-height:112px;' in html
        and '.rg2-start .setup-card .value{font-size:20px}' in html)
    rec("合约预算和标签在滚动区之前，确认条在滚动区之后",
        "+budget+tabs+'</div><div class=\"cc-body\">'" in src
        and "+'</div>'+foot+'</div></div>'" in src)
    rec("竖屏选牌和结算共用同一个计分区",
        src.count('id="rgCount"') == 1 and 'calcHome.appendChild(calc)' in src
        and '.rg2-stage:not(:has(.rg-pcard,.rg2-usepv)){display:none}' in html)


def main():
    t_hand_types()
    t_order()
    t_growth()
    t_destroy()
    t_chance()
    t_target()
    t_random()
    t_score_all()
    t_free_rerolls()
    t_mod()
    t_held_family()
    t_scalers()
    t_appendix_a()
    t_shuffle()
    t_shop()
    t_reorder()
    t_economy()
    t_shop_settle()
    t_endless()
    t_flow()
    t_bosses()
    t_bosses_file()
    t_b8_blind_curve()
    t_b8_pool_split()
    t_b8_hook()
    t_b8_ox()
    t_b8_house()
    t_b8_wheel()
    t_b8_fish()
    t_b8_mark()
    t_b8_window_club()
    t_b8_pillar()
    t_b8_serpent()
    t_b8_acorn()
    t_b8_leaf()
    t_b8_violet_vessel()
    t_b8_crimson()
    t_b8_bell()
    t_b8_showdown_ante()
    t_b8_bones_clear()
    t_b8_endless_loop()
    t_b8_no_conflict()
    t_b8_compat()
    t_b8_engine_vocab()
    t_skip_gate()
    t_tag_investment()
    t_tag_coupon()
    t_tag_juggler()
    t_tag_d6()
    t_tag_orbital()
    t_tag_economy()
    t_tag_double()
    t_tag_speed()
    t_tags_file()
    t_decks_file()
    t_decks()
    # D2 牌组全量 / T2 标签全量
    t_deck_d2_data()
    t_deck_d2_start()
    t_deck_d2_build()
    t_deck_d2_economy()
    t_deck_d2_plasma()
    t_deck_d2_compat()
    t_tag_d2_pool()
    t_tag_d2_packs()
    t_tag_d2_jokers()
    t_tag_d2_voucher_boss()
    t_tag_d2_money()
    t_tag_d2_compat()
    t_consumables_file()
    t_consumable_sell()
    t_planet_cards()
    t_tarot_suits()
    t_tarot_strength()
    t_tarot_money()
    t_tarot_fool()
    t_tarot_hanged_man()
    t_consumable_slots()
    t_pack()
    t_reroll_keeps_pack()
    t_spectrals()
    t_immolate_repeat()
    t_glass_copies()
    t_pack_kinds()
    t_joker_pool()
    t_shop_joker_weighted_exhaustion()
    t_rogue_gate()
    t_rogue_concede()
    t_rogue_hand_highlight()
    t_rogue_achievements()
    t_physical_card_persistence()
    t_legacy_card_inventory()
    t_clear3_reward_actions()
    t_round_end_without_refill()
    t_rogue_gold_nameplate()
    t_rogue_tarot_targets()
    t_boss_decisions()
    t_v3_decor_ui()
    t_owned_filter()
    t_shop_chrome()
    t_sell_confirm()
    t_hand_levels_compat()
    t_consumable_compat()
    t_enhancements()
    t_editions()
    t_seals()
    t_stone_wild_boundary()
    t_enhancements_file()
    t_tarot_enhancements()
    t_shop_editions()
    t_p8_jokers()
    t_p8_bosses()
    t_p9_jokers()
    t_p10a_jokers()
    t_p10b_jokers()
    t_jokers_file()
    t_vouchers_file()
    t_voucher_mod()
    t_voucher_economy()
    t_voucher_shop()
    t_voucher_hone()
    t_voucher_merchant()
    t_voucher_pack()
    t_voucher_observatory()
    t_voucher_boss()
    t_voucher_eligible_buy()
    t_voucher_route_state()
    t_voucher_compat()
    t_voucher_ui()
    t_stakes_file()
    t_stake_white()
    t_stake_red()
    t_stake_green()
    t_stake_black()
    t_stake_blue()
    t_stake_purple()
    t_stake_orange()
    t_stake_gold()
    t_stake_flow()
    t_stake_no_conflict()
    t_stake_compat()
    t_stake_ui()
    t_packs_file()
    t_pack_slots()
    t_pack_choose()
    t_pack_standard()
    t_pack_buffoon()
    t_pack_first_run()
    t_pack_hooks()
    t_packs_compat()
    t_packs_route()
    t_packs_ui()
    t_challenges_file()
    t_challenge_parse()
    t_challenge_start()
    t_challenge_rules()
    t_challenge_no_conflict()
    t_challenge_goal()
    t_challenge_compat()
    t_challenge_route()
    t_challenge_ui()
    # S2 幻灵全量 / C2 挑战 20 全量
    t_s2_file()
    t_s2_random_enhanced()
    t_s2_seals_aura()
    t_s2_ouija_ectoplasm()
    t_s2_ankh_hex()
    t_s2_wraith_soul()
    t_s2_pool_weight_sell()
    t_s2_pack_weight_zero()
    t_c2_file()
    t_c2_economy()
    t_c2_cards()
    t_c2_jokers()
    t_c2_misc()
    t_c2_bad_refs()
    t_c2_ui()
    t_engine_purity()
    # J1 稀有度权重 / J2 机制预埋（2026-11-17）
    t_j1_file_weights()
    t_j1_distribution()
    t_j1_stable_and_specified()
    t_j1_empty_and_pack()
    t_j1_soul_legendary()
    t_j2_retrigger_chance()
    t_j2_conditionals()
    t_j2_targets()
    t_j2_growth()
    t_j2_cardmods()
    t_j2_blind_start()
    t_j2_round_end()
    t_j2_economy()
    t_j2_discard_play()
    t_j2_on_sell()
    t_j2_copy()
    t_j2_data()
    t_j2_landing_effects()
    # CC 危机合约（2026-11-17）
    t_cc_file()
    t_cc_parse()
    t_cc_validate()
    t_cc_specialty()
    t_cc_taxes()
    t_cc_love_all()
    t_cc_random_common()
    t_cc3_start_money()
    t_cc_pack_reroll()
    t_cc_shop_price()
    t_cc_boss_up()
    t_cc_blind_reward()
    t_cc_money_start()
    t_cc_mods()
    t_cc_interest()
    t_cc_challenge_ban()
    t_cc_route()
    t_cc_over_marks()
    t_cc_compat()
    # CC2 第二批词条（2026-11-18）
    t_cc2_price_hooks()
    t_cc3_pack_choose()
    t_cc2_start_enh()
    t_cc2_start_consumable()
    t_cc2_fd_start()
    t_cc3_blind_tax()
    t_cc2_money_buffs()
    t_cc3_skip_money()
    t_cc2_high_risk()
    t_cc2_validate_cc2()
    t_cc2_uncommon_joker()
    t_cc2_compat_zero_drift()
    t_cc_ui()
    # ITEM 道具系统（2026-11-18）
    t_item_file()
    t_item_parse()
    t_item_mods()
    t_item_reroll_free()
    t_item_recycle_bag()
    t_item_random_common()
    t_item_route()
    t_item_drop()
    t_item_compat()
    t_item_ui()
    # RW 难度奖励层（2026-11-18）：赌注/挑战/合约首通积分 + 成就 + 掉落稀有度
    t_rw_data()
    t_rw_stake_first()
    t_rw_challenge_first()
    t_rw_cc_first()
    t_rw_stake_combo()
    t_rw_achievements()
    t_rw_drop_weight()
    t_rw_compat()
    t_rw_ui()
    n_pass = sum(1 for _, ok in RESULTS if ok)
    n_fail = len(RESULTS) - n_pass
    print("\n==== rogue_tests: PASS %d / FAIL %d / total %d ====" % (
        n_pass, n_fail, len(RESULTS)))
    sys.exit(1 if n_fail else 0)


if __name__ == "__main__":
    main()
