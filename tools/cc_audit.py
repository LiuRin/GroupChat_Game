# -*- coding: utf-8 -*-
"""tools/cc_audit.py -- 「肉鸽牌局」危机合约（CC）组合平衡审计工具

只 import gq.games.rogue_core + 标准库（零 I/O 写盘除 --out；结果只打印）。
回答四个问题：
  1. 哪些组合是「固定最优解」——每个流派各自的最优组合 Top3 + 多流派共选；
  2. 哪些 debuff 对某些流派几乎无损失，等于「白送点数」——单条 debuff 边际损失表；
  3. 哪些组合在多个流派下都明显过强——「统治级组合」（≥60% 流派 Top2）；
  4. 给定具体组合时对各流派的影响——--combo 单组合查询。

口径（重要，都是审计口径不是强度口径）：
  * 每个流派 = 一段可复现构造会话：固定 seed + 固定 8 张手牌（按手牌上限截断，
    核心牌型排在前 5 张，手牌上限 -2 后核心仍在）+ 固定小丑（带 growth 计数器，
    超出有效槽位截断）+ 固定核心牌型等级（专精 buff 的 +1 级在此之上另加）。
    流派只求「同流派在无合约 vs 各组合下可稳定比较」，不求绝对强度完美。
  * 单手分：引擎 score_play 对流派核心牌型打一手（CC 税/专精升档/注入小丑
    等分数级效果全部真实生效）。
  * 压力分/增益分：只覆盖**不进计分公式**的资源/经济效果（mod/money_start/
    blind_reward/shop_price_pct/boss_scale/reroll_free/interest_cap/
    hand_type_money；CC2 追加：reroll_price/pack_price_pct/
    consumable_price_pct/start_fd/start_enh/start_consumable/
    pack_discount_once/boss_kill_money/ante_money/first_skip_money/
    first_use_money/hand_type_reward/streak_type_money）；进分数的效果
    （hand_type_mult 税/first_play_mult/start_hand_level/start_joker）由
    分数变化率体现，**不重复折算**。单位是「等价难度点」，
    尺度粗对标一次星球升级（+10/+1）≈ 10 点：
      mod.hands ±1 → 30 | mod.discards ±1 → 12 | mod.hand_size ±1 → 8 |
      mod.joker_slots ±1 → 25 | mod.consumable_slots ±1 → 6 |
      money_start 每 $1 → 1.5 | blind_reward 每少 $1 → 2 |
      shop_price_pct 每 1% → 0.4 | boss_scale 每 1% → 0.6 |
      reroll_free 每 1 次 → 5 | interest_cap 每 $1 → 3 |
      hand_type_money 每 $1 → 1.2 | reroll_price 每 $1 → 3 |
      pack_price_pct 每 1% → 0.12 | consumable_price_pct 每 1% → 0.15 |
      start_fd 每张 → 4 | start_enh 石头每张 → 3 / 钢铁每张 → 6 |
      start_consumable 每张 → 4 | pack_discount_once 每 1% → 0.06 |
      触发型奖金（boss_kill/ante/first_skip/first_use/type_reward/streak）
      每 $1 → 1.2（按 param 面值折算，不含触发次数——复发性收益被低估，
      是本工具的已知口径盲区，见 ROGUE-PLAN §8.2.3）
  * 综合净值 = 分数变化率(%) + 增益分 − 压力分。流派 Top3 / 统治级 / 高频
    组合都按它排序；它只是排序启发，勿当强度结论（分数变化率与点数分纲不同，
    混排是有意的「值不值」口径）。

结论阈值（改行为前先看 ROGUE-PLAN §8.2.3 的审计结论怎么引用）：
  * 白送点数 debuff：单条边际损失 ≤ FREE_LOSS 的流派 ≥ FREE_MIN_ARCS 个；
  * 统治级组合：进流派 Top2 的流派占比 ≥ DOMINANT_FRAC；
  * 低风险高收益：风险 ≤ LOW_RISK_MAX 且 综合净值 ≥ LOW_RISK_VALUE 且
    分数变化率 ≥ LOW_RISK_DELTA。

用法：
  python tools/cc_audit.py                 # 全量审计（默认人类可读）
  python tools/cc_audit.py --json          # 机器可读结论（stdout）
  python tools/cc_audit.py --out audit.json # 保留行落盘（CC2 起评估为流式：
                                            #   低风险全量行 + 每流派 Top3，
                                            #   不再是全组合矩阵）
  python tools/cc_audit.py --top 5         # 每流派 Top3 改 Top5
  python tools/cc_audit.py --combo cc_shop_up,cc_boss_up+cc_hand_up,cc_specialty
                                           # 单组合查询：'+' 前 debuff 后 buff
"""
import argparse
import json
import os
import sys
from itertools import combinations

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from gq.games import rogue_core as RC  # noqa: E402

CC_PATH = os.path.join(ROOT, "data", "rogue_cc.json")
JOKERS_PATH = os.path.join(ROOT, "data", "rogue_jokers.json")

SEED = 20261118                # 全流派统一 seed（可复现；换 seed 结论可能微动，
                               # --seed 可覆盖做稳健性对照）

# ---------- 压力/增益权重（口径见文件头注释；改这里 = 换审计口径） ----------
PRESSURE_MOD = {"hands": 30.0, "discards": 12.0, "hand_size": 8.0,
                "joker_slots": 25.0, "consumable_slots": 6.0}
PRESSURE_MONEY = 1.5           # money_start 每 $1
PRESSURE_REWARD = 2.0          # blind_reward 每少 $1
PRESSURE_SHOP = 0.4            # shop_price_pct 每 1%（负值 = 折扣进增益）
PRESSURE_BOSS = 0.6            # boss_scale 每 1%
PRESSURE_REROLL_PRICE = 3.0    # reroll_price 每 ±$1（正=压力/负=增益）
PRESSURE_PACK = 0.12           # pack_price_pct 每 1%
PRESSURE_CONS_PRICE = 0.15     # consumable_price_pct 每 1%
PRESSURE_START_FD = 4.0        # start_fd 每张（信息税，分数口径看不见）
PRESSURE_START_ENH = {"stone": 3.0}   # start_enh 每张（debuff 侧增强）
BENEFIT_REROLL = 5.0           # reroll_free 每 1 次
BENEFIT_INTEREST = 3.0         # interest_cap 每 $1
BENEFIT_LOVE = 1.2             # hand_type_money 每 $1
BENEFIT_REROLL_PRICE = 3.0     # reroll_price 每 -$1（重掷降价）
BENEFIT_START_ENH = {"steel": 6.0}    # start_enh 每张（buff 侧增强）
BENEFIT_START_CONS = 4.0       # start_consumable 每张（≈$3 货价 + 节奏）
BENEFIT_PACK_HALF = 0.06       # pack_discount_once 每 1%（50% ≈ 省 $2×1.5；旧词条）
BENEFIT_CASH = 1.2             # 各类过关/触发型奖金（boss_kill/ante/first_skip/
                               # first_use/hand_type_reward/streak）每 $1
# ---- CC3 一次性词条替换批（2026-11-18）----
PRESSURE_ALL_BLIND = 1.2       # all_blind_scale 每 1%（全盲注，权重 = Boss 的 2 倍）
BENEFIT_START_MONEY = 1.5      # 正向 money_start 每 $1（与压力同价，即时到账）
BENEFIT_PACK_CHOOSE = 6.0      # pack_choose_plus 每 +1 张/包（整局灵活度，按包数折算）
BENEFIT_SKIP_EACH = 1.8        # skip_money_each 每 $1 × 预期 1.5 次跳关 × 1.2
BENEFIT_USE_EACH = 4.8         # use_money_each 每 $1 × 预期 4 次消耗品 × 1.2
PRESSURE_PACK_CLEAR = 4.0      # pack_reroll=clear：重掷清空未售出包位（旧词条保留）
PRESSURE_PACK_NONE = 8.0       # pack_reroll=none（空架）：本局商店无补充包，全流派失去包资源
BENEFIT_PACK_REFRESH = 6.0     # pack_reroll=refresh：重掷刷新未售出包位（可反复刷包）

# ---------- 结论阈值 ----------
FREE_LOSS = 1.0                # 单条 debuff 流派损失 ≤ 此值 = 该流派「白送」
FREE_MIN_ARCS = 3              # 白送流派数 ≥ 此值 = 疑似全局白送
DOMINANT_FRAC = 0.6            # Top2 流派占比 ≥ 此值 = 统治级组合
LOW_RISK_MAX = 3               # 低风险：合约 Lv ≤ 3
LOW_RISK_VALUE = 8.0           # 高收益：综合净值 ≥ 此值
LOW_RISK_DELTA = -2.0          # 且分数变化率 ≥ 此值（损失可忽略）


# ---------- 代表流派（固定构造会话；suit: 0♠ 1♥ 2♣ 3♦） ----------

def _c(r, s, enh=None):
    """构造一张固定手牌（plain dict，引擎算分直接吃）。"""
    c = {"r": r, "s": s}
    if enh:
        c["enh"] = enh
    return c


# 每流派：core=核心牌型 / specialty=带 cc_specialty 时选的专精型（基础 8 型）/ 专精
# 不合法的流派（核心不在 8 型内）选次核心；played=出手牌数（排在手牌最前）；
# levels=核心牌型固定等级；jokers=固定小丑（顺序即触发序）；hand=固定 8 张。
ARCHETYPES = [
    {"id": "pair", "name": "对子流", "core": "pair", "specialty": "pair",
     "played": 5, "levels": {"pair": (40, 5, 3)},
     "jokers": ["rg_jolly", "rg_sly", "rg_the_duo"],
     "hand": [_c(5, 0), _c(5, 1), _c(13, 0), _c(12, 3), _c(11, 2),
              _c(14, 2), _c(3, 3), _c(9, 1)]},
    {"id": "trips", "name": "三条/四条流", "core": "trips", "specialty": "trips",
     "played": 5, "levels": {"trips": (60, 6, 3)},
     "jokers": ["rg_zany", "rg_wily", "rg_the_trio"],
     "hand": [_c(7, 0), _c(7, 1), _c(7, 3), _c(13, 0), _c(12, 3),
              _c(14, 2), _c(3, 3), _c(9, 1)]},
    {"id": "straight", "name": "顺子流", "core": "straight", "specialty": "straight",
     "played": 5, "levels": {"straight": (60, 7, 3)},
     "jokers": ["rg_crazy", "rg_devious", "rg_the_order"],
     "hand": [_c(4, 0), _c(5, 1), _c(6, 3), _c(7, 2), _c(8, 0),
              _c(14, 2), _c(3, 3), _c(9, 1)]},
    {"id": "flush", "name": "同花流", "core": "flush", "specialty": "flush",
     "played": 5, "levels": {"flush": (65, 7, 3)},
     "jokers": ["rg_droll", "rg_crafty", "rg_the_tribe"],
     "hand": [_c(2, 1), _c(5, 1), _c(7, 1), _c(9, 1), _c(13, 1),
              _c(3, 0), _c(3, 2), _c(4, 3)]},
    {"id": "straight_flush", "name": "同花顺流", "core": "straight_flush",
     "specialty": "straight_flush",
     "played": 5, "levels": {"straight_flush": (130, 11, 3)},
     "jokers": ["rg_crazy", "rg_devious", "rg_the_order"],
     "hand": [_c(5, 0), _c(6, 0), _c(7, 0), _c(8, 0), _c(9, 0),
              _c(14, 2), _c(3, 3), _c(9, 1)]},
    {"id": "full_house", "name": "葫芦流", "core": "full_house",
     "specialty": "full_house",
     "played": 5, "levels": {"full_house": (70, 7, 3)},
     "jokers": ["rg_abstract", "rg_smiley_face", "rg_gros_michel"],
     "hand": [_c(8, 0), _c(8, 1), _c(13, 0), _c(13, 3), _c(13, 2),
              _c(14, 2), _c(3, 3), _c(9, 1)]},
    {"id": "high_card", "name": "高牌/钢铁流", "core": "high_card",
     "specialty": "pair",
     "played": 1, "levels": {"high_card": (15, 4, 3), "pair": (40, 5, 3)},
     "jokers": ["rg_half", "rg_blackboard", "rg_stuntman"],
     "hand": [_c(14, 0), _c(13, 2, "steel"), _c(12, 0), _c(2, 2, "steel"),
              _c(7, 0), _c(9, 2), _c(10, 0), _c(4, 2)]},
    {"id": "burst", "name": "玻璃/多彩爆发流", "core": "high_card",
     "specialty": "pair",
     "played": 5, "levels": {"high_card": (15, 4, 3), "pair": (40, 5, 3)},
     "jokers": ["rg_flower_pot", "rg_misprint", "rg_gros_michel"],
     "hand": [_c(14, 0, "glass"), _c(13, 1), _c(12, 3), _c(11, 2),
              _c(9, 0, "glass"), _c(5, 1), _c(3, 2), _c(4, 0)]},
    {"id": "econ", "name": "经济流", "core": "pair", "specialty": "pair",
     "played": 5, "levels": {"pair": (50, 8, 4)}, "money_extra": 40,
     "jokers": ["rg_golden_joker", "rg_delayed_gratification", "rg_bootstraps"],
     "hand": [_c(5, 0), _c(5, 1), _c(13, 0), _c(12, 3), _c(11, 2),
              _c(14, 2), _c(3, 3), _c(9, 1)]},
]


# ---------- 数据加载与组合枚举 ----------

def load_json(path):
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def load_kcfg():
    return load_json(CC_PATH)


def load_jcfg():
    raw = load_json(JOKERS_PATH)
    rows = raw["jokers"] if isinstance(raw, dict) and "jokers" in raw else raw
    return {r["id"]: r for r in rows if isinstance(r, dict) and r.get("id")}


def enumerate_combos(kcfg):
    """按 cc_check 同一规则枚举全部合法组合（不打印非法项）。
    返回 [{"debuffs":[id...], "buffs":[id...]}...]，顺序 = 数据序的子集序
    （先按 debuff 子集再按 buff 子集），两次调用结果逐位一致。
    CC2 起组合空间到 14 万级：先用 category/axis/点数做增量剪枝（与 cc_check
    同规则的快速前筛），幸余候选再过一遍 cc_check 双保险——枚举结果与「逐个
    cc_check」逐位一致，只是把 O(全笛卡尔积) 次校验压到 O(合法数) 次。"""
    meta = kcfg.get("meta") or {}
    limits = meta.get("limits") or {}
    try:
        dmax = max(1, int(limits.get("debuffs") or RC.CC_DEBUFF_MAX))
    except (TypeError, ValueError):
        dmax = RC.CC_DEBUFF_MAX
    try:
        bmax = max(1, int(limits.get("buffs") or RC.CC_BUFF_MAX))
    except (TypeError, ValueError):
        bmax = RC.CC_BUFF_MAX
    debuffs = [d for d in kcfg.get("debuffs") or [] if d.get("id")]
    buffs = [b for b in kcfg.get("buffs") or [] if b.get("id")]
    out = []
    dsubs = []

    def rec_ds(i, picked, cats):
        if picked:
            dsubs.append(list(picked))
        if len(picked) >= min(dmax, len(debuffs)):
            return
        for j in range(i, len(debuffs)):
            d = debuffs[j]
            cat = str(d.get("category") or "")
            if cat and cat in cats:
                continue                      # 同类限 1：增量剪枝
            picked.append(d)
            if cat:
                cats.add(cat)
            rec_ds(j + 1, picked, cats)
            picked.pop()
            if cat:
                cats.discard(cat)

    rec_ds(0, [], set())
    for dsub in dsubs:
        earn = sum(int(d.get("points") or 0) for d in dsub)
        daxes = {str(d.get("axis") or "") for d in dsub if d.get("axis")}
        dcats = {str(d.get("category") or "") for d in dsub
                 if d.get("category")}
        dbuffs = [b for b in buffs
                  if int(b.get("cost") or 0) <= earn
                  and str(b.get("axis") or "") not in daxes
                  and str(b.get("category") or "") not in dcats]
        for bn in range(0, min(bmax, len(dbuffs)) + 1):
            for bsub in combinations(dbuffs, bn):
                cost = sum(int(b.get("cost") or 0) for b in bsub)
                if cost > earn:
                    continue                  # 点数透支
                bcats = {str(b.get("category") or "") for b in bsub
                         if b.get("category")}
                if len(bcats) < len(bsub):
                    continue                  # buff 间同类限 1
                spec = {"debuffs": [d["id"] for d in dsub],
                        "buffs": [b["id"] for b in bsub],
                        "specialty": "pair"}
                # 专精类型由流派在评估时各自实例化；这里用合法占位值校验
                if RC.cc_check(spec, kcfg):
                    continue
                out.append({"debuffs": spec["debuffs"],
                            "buffs": spec["buffs"]})
    return out


def combo_key(combo):
    """组合的稳定排序键（报告与 JSON 里顺序确定）。"""
    return (len(combo["debuffs"]), ",".join(combo["debuffs"]),
            ",".join(combo["buffs"]))


def combo_label(combo, kdefs):
    """给人看的组合名：'偏科税+对子税 + 专精/博爱'。"""
    names = lambda ids: "+".join((kdefs.get(i) or {}).get("name") or i
                                 for i in ids)
    d, b = names(combo["debuffs"]), names(combo["buffs"])
    return d + ((" + " + b) if b else "")


# ---------- 会话构造（流派固定场 + CC 注入） ----------

def build_session(seed, jcfg, cc_raw, combo, arc):
    """开一个「流派固定场」会话并注入 CC：
      new_session(cc=组合+流派专精) → 固定牌型等级 → 补上专精 buff 的开局
      升档（new_session 的注入发生在等级覆写前，这里重放一次）→ 现金加成
      （econ 流派的囤钱口径）→ 固定小丑（CC 随机注入的排后面，超出有效槽位
      截断）→ 固定手牌（按有效手牌上限截断，核心牌型排最前）。"""
    cc = {"debuffs": list(combo["debuffs"]), "buffs": list(combo["buffs"]),
          "specialty": arc["specialty"] if (
              combo["debuffs"] or combo["buffs"]) else ""}
    sess = RC.new_session(seed, "ccaudit", jcfg, kcfg=cc_raw, cc=cc)
    for t, (chips, mult, num) in (arc.get("levels") or {}).items():
        sess["handLevels"][t] = {"chips": chips, "mult": mult}
        sess["handLevelNums"][t] = num
    lv_t, lv_n = RC.cc_hand_level_spec(sess)     # 专精 buff 的开局升档重放
    if lv_t and lv_n > 0:
        chips, mult = RC._planet_step(sess, lv_t)
        RC._gain_hand_level(sess, lv_t, chips, mult, lv_n)
    sess["money"] += int(arc.get("money_extra") or 0)
    fixed_ids = list(arc["jokers"])
    injected = [j for j in (sess.get("jokers") or [])
                if j.get("id") not in fixed_ids]
    sess["jokers"] = [{"uid": -(i + 1), "id": jid,
                       "g": [0] * len((jcfg.get(jid) or {}).get("growth") or [])}
                      for i, jid in enumerate(fixed_ids)] + injected
    cap = RC.effective_joker_slots(sess)
    if cap >= 0:
        sess["jokers"] = sess["jokers"][:max(0, cap)]
    n = max(1, RC.effective_hand_size(sess, jcfg))
    sess["hand"] = [dict(c) for c in arc["hand"][:n]]
    return sess


def score_fixed_hand(sess, jcfg, arc):
    """按流派出手牌数打一手，返回 (分数, 牌型)；score_play 的 chance 进钱
    要还原，保证经济指标口径纯净。"""
    played_n = min(int(arc["played"]), len(sess["hand"]))
    money0 = sess["money"]
    sc, _br, htype, _sc = RC.score_play(
        sess, jcfg, sess["hand"][:played_n], set(range(played_n)))
    sess["money"] = money0
    return sc, htype


# ---------- 压力 / 增益 / 经济快照 ----------

def pressure_benefit(combo, kdefs, sess):
    """(压力分, 增益分, 经济快照 dict)。只覆盖不进计分公式的效果（口径见
    文件头）；分数级效果（税/首手失手/专精/注入小丑）由分数变化率体现，
    不重复折算。"""
    pressure = 0.0
    benefit = 0.0
    for key, w in PRESSURE_MOD.items():
        v = RC.cc_sum(sess, "mod", key)
        if v < 0:
            pressure += -v * w
        elif v > 0:
            benefit += v * w
    money_cut = 0
    for d in RC.cc_defs_of_effect(sess, "money_start"):
        try:
            money_cut += max(0, -int((d.get("param") or {}).get("n", 0)))
        except (TypeError, ValueError):
            pass
    pressure += money_cut * PRESSURE_MONEY
    money_gain = max(0, RC.cc_sum(sess, "money_start", "n"))
    benefit += money_gain * BENEFIT_START_MONEY          # CC3 启动资金
    rewards = {}
    for i, key in enumerate(RC._STAKE_BLIND_KEYS):
        base = RC.BLIND_REWARD[i]
        val = RC.cc_blind_reward(sess, i)
        if val is None:
            rewards[key] = base
        else:
            rewards[key] = val
            pressure += max(0, base - val) * PRESSURE_REWARD
    shop_pct = RC.cc_shop_price_pct(sess)
    if shop_pct > 0:
        pressure += shop_pct * PRESSURE_SHOP
    elif shop_pct < 0:
        benefit += -shop_pct * PRESSURE_SHOP      # CC2 商店折扣 buff
    boss_pct = RC.cc_sum(sess, "boss_scale", "pct")
    pressure += max(0, boss_pct) * PRESSURE_BOSS
    blind_pct = RC.cc_sum(sess, "all_blind_scale", "pct")
    pressure += max(0, blind_pct) * PRESSURE_ALL_BLIND   # CC3 盲注加码
    reroll = RC.cc_sum(sess, "reroll_free", "n")
    benefit += max(0, reroll) * BENEFIT_REROLL
    icap = RC.cc_sum(sess, "interest_cap", "n")
    if icap > 0:
        benefit += icap * BENEFIT_INTEREST
    elif icap < 0:
        pressure += -icap * BENEFIT_INTEREST      # CC2 低息 debuff
    love = RC.cc_sum(sess, "hand_type_money", "money")
    benefit += max(0, love) * BENEFIT_LOVE
    # ---- CC2 第二批词条 ----
    rp = RC.cc_sum(sess, "reroll_price", "n")
    if rp > 0:
        pressure += rp * PRESSURE_REROLL_PRICE
    elif rp < 0:
        benefit += -rp * BENEFIT_REROLL_PRICE
    pack_pct = RC.cc_sum(sess, "pack_price_pct", "pct")
    if pack_pct > 0:
        pressure += pack_pct * PRESSURE_PACK
    elif pack_pct < 0:
        benefit += -pack_pct * PRESSURE_PACK
    cons_pct = RC.cc_sum(sess, "consumable_price_pct", "pct")
    if cons_pct > 0:
        pressure += cons_pct * PRESSURE_CONS_PRICE
    elif cons_pct < 0:
        benefit += -cons_pct * PRESSURE_CONS_PRICE
    fd_n = RC.cc_start_fd_n(sess)
    pressure += fd_n * PRESSURE_START_FD
    enh_counts = {}
    for enh, count in RC.cc_start_enh_specs(sess):
        enh_counts[enh] = enh_counts.get(enh, 0) + count
        pressure += count * PRESSURE_START_ENH.get(enh, 0.0)
        benefit += count * BENEFIT_START_ENH.get(enh, 0.0)
    cons_specs = RC.cc_start_cons_specs(sess)
    cons_n = sum(c for _, c in cons_specs)
    benefit += cons_n * BENEFIT_START_CONS
    half = RC.cc_pack_half_pct(sess) or 0
    benefit += half * BENEFIT_PACK_HALF
    choose = RC.cc_pack_choose_bonus(sess)               # CC3 开包多选
    benefit += choose * BENEFIT_PACK_CHOOSE
    skip_each = RC.cc_sum(sess, "skip_money_each", "money")   # CC3 跳关津贴
    benefit += max(0, skip_each) * BENEFIT_SKIP_EACH
    use_each = RC.cc_sum(sess, "use_money_each", "money")     # CC3 消耗品回扣
    benefit += max(0, use_each) * BENEFIT_USE_EACH
    pr_mode = RC.cc_pack_reroll_mode(sess)               # 空架 / 整架重排
    if pr_mode == "clear":
        pressure += PRESSURE_PACK_CLEAR
    elif pr_mode == "none":
        pressure += PRESSURE_PACK_NONE
    elif pr_mode == "refresh":
        benefit += BENEFIT_PACK_REFRESH
    boss_money = RC.cc_sum(sess, "boss_kill_money", "money")
    benefit += max(0, boss_money) * BENEFIT_CASH
    ante_money = sum(m for _, m in RC.cc_ante_money_specs(sess))
    benefit += ante_money * BENEFIT_CASH
    fs = RC.cc_one_shot_money_sum(sess, "first_skip_money")
    benefit += fs * BENEFIT_CASH
    fu = RC.cc_one_shot_money_sum(sess, "first_use_money")
    benefit += fu * BENEFIT_CASH
    # type_reward / streak 是「每次触发 +$」的面值——会话级求值带状态门
    # （ccLastType/过关牌型），审计固定场里永远不触发，这里直接按 param 面
    # 值折算（与 hand_type_money 同口径：面值 × 1.2，不含触发次数）。
    tr = sum(max(0, int((d.get("param") or {}).get("money", 0)))
             for d in RC.cc_defs_of_effect(sess, "hand_type_reward"))
    benefit += tr * BENEFIT_CASH
    streak = sum(max(0, int((d.get("param") or {}).get("money", 0)))
                 for d in RC.cc_defs_of_effect(sess, "streak_type_money"))
    benefit += streak * BENEFIT_CASH
    econ = {"money": sess["money"], "interest_cap": RC.interest_cap_of(sess),
            "reward_small": rewards["small"], "reward_big": rewards["big"],
            "reward_boss": rewards["boss"], "shop_price_pct": shop_pct,
            "boss_scale_pct": boss_pct, "reroll_free": reroll,
            "hand_type_money": love, "reroll_price": rp,
            "pack_price_pct": pack_pct, "consumable_price_pct": cons_pct,
            "start_fd": fd_n, "start_enh": enh_counts,
            "start_consumable": cons_n, "pack_half_pct": half,
            "boss_kill_money": boss_money, "ante_money": ante_money,
            "first_skip_money": fs, "first_use_money": fu,
            "type_reward_money": tr, "streak_money": streak,
            "start_money": money_gain, "all_blind_scale_pct": blind_pct,
            "pack_choose": choose, "skip_money_each": skip_each,
            "use_money_each": use_each, "pack_reroll": pr_mode}
    return round(pressure, 2), round(benefit, 2), econ


def evaluate_combo(combo, arc, cc_raw, jcfg, base):
    """评估一个组合在某流派下的全部指标（base = 该流派无合约基线 dict）。"""
    sess = build_session(SEED, jcfg, cc_raw, combo, arc)
    risk = RC.cc_risk(sess)
    cost = sum(int((kdefs_of(cc_raw).get(b) or {}).get("cost") or 0)
               for b in combo["buffs"])
    res = {"hands": RC.effective_hands(sess, jcfg),
           "discards": RC.effective_discards(sess, jcfg),
           "hand_size": RC.effective_hand_size(sess, jcfg),
           "joker_slots": RC.effective_joker_slots(sess),
           "consumable_slots": RC.effective_consumable_slots(sess)}
    pressure, benefit, econ = pressure_benefit(combo, kdefs_of(cc_raw), sess)
    sc, htype = score_fixed_hand(sess, jcfg, arc)
    delta_pct = round((sc - base["score"]) * 100.0 / max(1, base["score"]), 2)
    value = round(delta_pct + benefit - pressure, 2)
    return {"archetype": arc["id"], "debuffs": list(combo["debuffs"]),
            "buffs": list(combo["buffs"]), "score": sc, "hand_type": htype,
            "score_base": base["score"], "delta_pct": delta_pct,
            "resources": res, "economy": econ, "pressure": pressure,
            "benefit": benefit, "value": value, "risk": risk,
            "buff_cost": cost, "points_left": risk - cost}


def baseline(arc, jcfg):
    """流派无合约基线（分数 + 资源 + 经济）。"""
    sess = build_session(SEED, jcfg, {}, {"debuffs": [], "buffs": []}, arc)
    res = {"hands": RC.effective_hands(sess, jcfg),
           "discards": RC.effective_discards(sess, jcfg),
           "hand_size": RC.effective_hand_size(sess, jcfg),
           "joker_slots": RC.effective_joker_slots(sess),
           "consumable_slots": RC.effective_consumable_slots(sess)}
    sc, htype = score_fixed_hand(sess, jcfg, arc)
    econ = {"money": sess["money"], "interest_cap": RC.interest_cap_of(sess),
            "reward_small": RC.BLIND_REWARD[0], "reward_big": RC.BLIND_REWARD[1],
            "reward_boss": RC.BLIND_REWARD[2], "shop_price_pct": 0,
            "boss_scale_pct": 0, "reroll_free": 0, "hand_type_money": 0,
            "reroll_price": 0, "pack_price_pct": 0, "consumable_price_pct": 0,
            "start_fd": 0, "start_enh": {}, "start_consumable": 0,
            "pack_half_pct": 0, "boss_kill_money": 0, "ante_money": 0,
            "first_skip_money": 0, "first_use_money": 0,
            "type_reward_money": 0, "streak_money": 0,
            "start_money": 0, "all_blind_scale_pct": 0, "pack_choose": 0,
            "skip_money_each": 0, "use_money_each": 0, "pack_reroll": ""}
    return {"score": sc, "hand_type": htype, "resources": res, "economy": econ}


_KDEFS = {}


def kdefs_of(cc_raw):
    """kcfg → {id: def}（带缓存的引擎口径，评估与展示同源）。"""
    key = id(cc_raw)
    if key not in _KDEFS:
        _KDEFS[key] = RC.cc_defs(cc_raw)
    return _KDEFS[key]


# ---------- 单条 debuff 边际损失（白送点数检测） ----------

def debuff_marginal(deb, arc, cc_raw, jcfg, base, spec_alone_delta):
    """单条 debuff 在某流派下的边际损失分。
    loss = max(0, -分数变化率) + 压力分 − 增益分；requires_buff 的 debuff
    （偏科税）带上必选 buff 评估，其分数变化率先扣掉「必选 buff 单独上」的
    分数增益（spec_alone_delta，假设性评估——专精 buff 单独不合法，这里只做
    边际归因），使损失归因到 debuff 自身。"""
    ddef = (kdefs_of(cc_raw).get(deb) or {})
    combo = {"debuffs": [deb], "buffs": []}
    req = str((ddef.get("param") or {}).get("requires_buff") or "")
    if req:
        combo["buffs"] = [req]
    row = evaluate_combo(combo, arc, cc_raw, jcfg, base)
    delta = row["delta_pct"] - (spec_alone_delta or 0.0)
    loss = max(0.0, -delta) + row["pressure"] - row["benefit"]
    return round(loss, 2), row


def spec_buff_alone_delta(arc, cc_raw, jcfg, base):
    """「专精」buff 单独上的分数变化率（假设性边际归因基准，见上）。"""
    row = evaluate_combo({"debuffs": [], "buffs": ["cc_specialty"]},
                         arc, cc_raw, jcfg, base)
    return row["delta_pct"]


def free_lunch_check(marginals):
    """白送点数 debuff 检测。marginals = {debuff_id: {arc_id: loss}}。
    返回 [{"id", "loss_min", "loss_max", "free_arcs", "verdict"}]，
    verdict ∈ {"free", "partial", "ok"}：free = 白送流派数 ≥ FREE_MIN_ARCS；
    partial = 存在个别流派白送（对特定流派白送）；ok = 正常。"""
    out = []
    for deb, per in marginals.items():
        free = [a for a, loss in per.items() if loss <= FREE_LOSS]
        verdict = "ok"
        if len(free) >= FREE_MIN_ARCS:
            verdict = "free"
        elif free:
            verdict = "partial"
        out.append({"id": deb, "loss_min": round(min(per.values()), 2),
                    "loss_max": round(max(per.values()), 2),
                    "free_arcs": free, "verdict": verdict})
    return out


def _vote_top(rows, top):
    """各流派 TopN 投票：返回 {(debuffs, buffs): {arc_id...}}（内部共用）。"""
    by_arc = {}
    for r in rows:
        by_arc.setdefault(r["archetype"], []).append(r)
    votes = {}
    for arc_id, rs in by_arc.items():
        rs.sort(key=lambda r: (-r["value"], combo_key(r)))
        for r in rs[:top]:
            key = (tuple(r["debuffs"]), tuple(r["buffs"]))
            votes.setdefault(key, set()).add(arc_id)
    return votes


def dominant_check(rows, arcs, top=2):
    """统治级组合检测。rows = 全部评估行；返回按「进 Top2 流派数」降序的
    [{"combo", "label", "arcs", "frac"}]，只留 frac ≥ DOMINANT_FRAC 的。"""
    votes = _vote_top(rows, top)
    out = []
    for (d, b), arc_ids in votes.items():
        frac = len(arc_ids) / float(len(arcs))
        if frac >= DOMINANT_FRAC:
            out.append({"debuffs": list(d), "buffs": list(b),
                        "arcs": sorted(arc_ids),
                        "frac": round(frac, 2), "votes": len(arc_ids)})
    out.sort(key=lambda x: (-x["votes"], combo_key(
        {"debuffs": x["debuffs"], "buffs": x["buffs"]})))
    return out


def frequent_check(rows, arcs, top_n=3):
    """高频组合：被 ≥3 个流派选进 Top3 的组合（跨流派共同选择 = 固定最优解
    的强信号）。不设占比门槛（统治级才设 60%）。返回按票数降序。"""
    votes = _vote_top(rows, top_n)
    out = [{"debuffs": list(d), "buffs": list(b), "arcs": sorted(ids),
            "votes": len(ids)}
           for (d, b), ids in votes.items() if len(ids) >= 3]
    out.sort(key=lambda x: (-x["votes"], combo_key(x)))
    return out


def loose_economy_check(rows):
    """点数经济是否过松：低风险（Lv ≤ LOW_RISK_MAX）且综合净值高
    （≥ LOW_RISK_VALUE）且分数几乎无损（≥ LOW_RISK_DELTA%）的组合 =
    「低风险高收益」疑似口子。返回按净值降序的行。"""
    hit = [r for r in rows if r["risk"] <= LOW_RISK_MAX
           and r["value"] >= LOW_RISK_VALUE
           and r["delta_pct"] >= LOW_RISK_DELTA]
    hit.sort(key=lambda r: (-r["value"], combo_key(r)))
    return hit


# ---------- 全量审计 ----------

def _slim_row(row):
    """评估行瘦身：审计检测只需要标量字段；resources/economy 全 dict 只在
    --combo 单组合查询里用（那条路径直接调 evaluate_combo，不过这里）。
    CC2 组合空间 14 万级，全量保留嵌套 dict 会吃 ~2GB 内存，瘦身是硬要求。"""
    return {k: v for k, v in row.items()
            if k not in ("resources", "economy", "hand_type")}


def run_audit(arcs=None, combos=None, cc_raw=None, jcfg=None):
    """跑全量评估，返回审计结果 dict（人类输出与 --json 共用同一份）。
    CC2 组合空间 14 万级：评估改为**流式**——每流派只保留 Top3 堆、低风险
    （risk ≤ LOW_RISK_MAX）行全留；统治级/高频投票与低风险经济检查的输入与
    全量排序口径逐位一致（投票只看每流派 Top2/Top3，低风险检查只看低风险行），
    内存从 O(全矩阵) 降到 O(Top3 + 低风险行)。res["rows"] = 保留的行
    （低风险 + 各流派 Top3），仅供 --out 落盘复核，不再宣称全矩阵。"""
    cc_raw = cc_raw if cc_raw is not None else load_kcfg()
    jcfg = jcfg if jcfg is not None else load_jcfg()
    arcs = arcs if arcs is not None else ARCHETYPES
    combos = combos if combos is not None else enumerate_combos(cc_raw)
    kdefs = kdefs_of(cc_raw)
    bases = {}
    for arc in arcs:
        bases[arc["id"]] = baseline(arc, jcfg)
    heap = {arc["id"]: [] for arc in arcs}
    loose_rows = []
    for combo in combos:
        risk = sum(int((kdefs.get(d) or {}).get("points") or 0)
                   for d in combo["debuffs"])
        for arc in arcs:
            row = evaluate_combo(combo, arc, cc_raw, jcfg, bases[arc["id"]])
            slim = _slim_row(row)
            hs = heap[arc["id"]]
            hs.append(slim)
            if len(hs) > 3:
                hs.sort(key=lambda r: (-r["value"], combo_key(r)))
                del hs[3:]
            if risk <= LOW_RISK_MAX:
                loose_rows.append(slim)
    tops = {arc_id: sorted(rs, key=lambda r: (-r["value"], combo_key(r)))
            for arc_id, rs in heap.items()}
    # 单条 debuff 边际损失（白送检测）：先求「专精单独」的归因基准
    marginals = {}
    for deb in [d["id"] for d in cc_raw.get("debuffs") or []]:
        per = {}
        for arc in arcs:
            spec_alone = spec_buff_alone_delta(arc, cc_raw, jcfg,
                                               bases[arc["id"]]) \
                if (kdefs.get(deb) or {}).get("param", {}).get(
                    "requires_buff") else 0.0
            per[arc["id"]], _ = debuff_marginal(deb, arc, cc_raw, jcfg,
                                                bases[arc["id"]], spec_alone)
        marginals[deb] = per
    free = free_lunch_check(marginals)
    vote_rows = [r for rs in tops.values() for r in rs]
    dom = dominant_check(vote_rows, arcs, top=2)
    freq = frequent_check(vote_rows, arcs, top_n=3)
    loose = loose_economy_check(loose_rows)
    return {"combos_n": len(combos), "arcs_n": len(arcs),
            "tops": tops, "marginals": marginals, "free_lunch": free,
            "dominant": dom, "frequent": freq, "loose": loose,
            "rows": loose_rows + vote_rows, "bases": bases,
            "kdefs": {k: v for k, v in kdefs.items()}}


# ---------- 输出 ----------

def _fmt_combo(row, kdefs):
    return combo_label({"debuffs": row["debuffs"], "buffs": row["buffs"]},
                       kdefs)


def print_report(res, top_n=3):
    kdefs = res["kdefs"]
    bases = res["bases"]
    arc_names = {a["id"]: a["name"] for a in ARCHETYPES}
    # 只报实际评估过的流派（顺序沿用全局定义；局部评估时自动收缩）
    arcs = [a for a in ARCHETYPES if a["id"] in bases]
    n_arcs = len(arcs)
    line = "-" * 66
    print("=" * 66)
    print(" 危机合约（CC）组合审计 | 合法组合 %d × 流派 %d | seed=%d"
          % (res["combos_n"], res["arcs_n"], SEED))
    print(" 规则：≤3 debuff + ≤2 buff | 点数不透支 | 同轴反向禁止 | 同类限 1")
    print(line)
    print("【流派基线】（无合约固定场：单手分 / 出牌牌型 / 手数-弃-手牌-槽）")
    for arc in arcs:
        b = bases[arc["id"]]
        r = b["resources"]
        print("  %-8s base=%7d (%s)  %d手-%d弃-%d牌 小丑%d/消耗%d  $%d"
              % (arc["name"], b["score"], b["hand_type"], r["hands"],
                 r["discards"], r["hand_size"], r["joker_slots"],
                 r["consumable_slots"], b["economy"]["money"]))
    print(line)
    print("【每流派最优组合 Top%d】（按综合净值 = 分数变化%% + 增益 − 压力）"
          % top_n)
    for arc_id, rs in res["tops"].items():
        print("  ◆ %s" % arc_names.get(arc_id, arc_id))
        for i, r in enumerate(rs, 1):
            print("    %d. %s" % (i, _fmt_combo(r, kdefs)))
            print("       净值 %+.1f | 分数 %+.1f%% | 压力 %.1f 增益 %.1f | "
                  "Lv.%d 花%d 剩%d"
                  % (r["value"], r["delta_pct"], r["pressure"],
                     r["benefit"], r["risk"], r["buff_cost"],
                     r["points_left"]))
    print(line)
    print("【高频组合】（被 ≥3 流派选进 Top3 = 固定最优解强信号）")
    if not res["frequent"]:
        print("  （无——各流派最优解分化，无单一统治组合）")
    for f in res["frequent"]:
        print("  %d/%d 流派: %s  ←  %s"
              % (f["votes"], n_arcs, _fmt_combo(f, kdefs),
                 "、".join(arc_names.get(a, a) for a in f["arcs"])))
    print(line)
    print("【统治级组合】（≥60%% 流派的 Top2；%.0f%% 阈值）"
          % (DOMINANT_FRAC * 100))
    if not res["dominant"]:
        print("  （无）")
    for d in res["dominant"]:
        print("  %d/%d (%.0f%%): %s  ←  %s"
              % (d["votes"], n_arcs, d["frac"] * 100, _fmt_combo(d, kdefs),
                 "、".join(arc_names.get(a, a) for a in d["arcs"])))
    print(line)
    print("【单条 debuff 边际损失】（单独上该条；损失 = −分数变化%% + 压力 − 增益；"
          "≤%.1f = 该流派白送）" % FREE_LOSS)
    header = "  %-14s" % "debuff"
    for arc in arcs:
        header += " %6s" % arc["name"][:6]
    print(header + "  判定")
    for f in res["free_lunch"]:
        name = (kdefs.get(f["id"]) or {}).get("name") or f["id"]
        row = "  %-14s" % name[:14]
        for arc in arcs:
            row += " %6.1f" % res["marginals"][f["id"]][arc["id"]]
        verdict = {"free": "疑似全局白送", "partial": "对特定流派白送",
                   "ok": "正常"}[f["verdict"]]
        print(row + "  " + verdict)
    print(line)
    print("【点数经济检查】（低风险高收益：Lv≤%d 且净值≥%.0f 且分数≥%.0f%%）"
          % (LOW_RISK_MAX, LOW_RISK_VALUE, LOW_RISK_DELTA))
    if not res["loose"]:
        print("  （无低风险高收益组合——点数经济没有明显口子）")
    for r in res["loose"][:8]:
        print("  Lv.%d 净值 %+.1f 分数 %+.1f%%: %s"
              % (r["risk"], r["value"], r["delta_pct"], _fmt_combo(r, kdefs)))
    print("=" * 66)


def print_combo_query(combo, cc_raw, jcfg, arcs=None):
    """--combo 单组合查询：逐流派展示该组合的影响。"""
    arcs = arcs if arcs is not None else ARCHETYPES
    kdefs = kdefs_of(cc_raw)
    spec = {"debuffs": combo["debuffs"], "buffs": combo["buffs"],
            "specialty": "pair"}
    err = RC.cc_check(spec, cc_raw)
    line = "-" * 66
    print("=" * 66)
    print(" 单组合查询：%s" % combo_label(combo, kdefs))
    if err:
        print(" 合法性：✗ %s" % err)
        print("=" * 66)
        return
    risk = sum(int((kdefs.get(d) or {}).get("points") or 0)
               for d in combo["debuffs"])
    cost = sum(int((kdefs.get(b) or {}).get("cost") or 0)
               for b in combo["buffs"])
    print(" 合法性：✓  合约 Lv.%d | buff 花 %d 点 | 剩余 %d 点"
          % (risk, cost, risk - cost))
    print(line)
    print("  %-10s %9s %9s %7s %6s %5s | %s"
          % ("流派", "基础分", "组合后", "变化%", "压力", "增益", "资源/经济"))
    for arc in arcs:
        base = baseline(arc, jcfg)
        row = evaluate_combo(combo, arc, cc_raw, jcfg, base)
        r, e = row["resources"], row["economy"]
        extra = ("%d手-%d弃-%d牌 小丑%d/消耗%d $%d 利息$%d "
                 "奖%s/%s/%s 店%+d%% 重掷$%+d" %
                 (r["hands"], r["discards"], r["hand_size"],
                  r["joker_slots"], r["consumable_slots"], e["money"],
                  e["interest_cap"], e["reward_small"], e["reward_big"],
                  e["reward_boss"], e["shop_price_pct"], e["reroll_price"]))
        if e["boss_scale_pct"]:
            extra += " Boss+%d%%" % e["boss_scale_pct"]
        if e["pack_price_pct"]:
            extra += " 包%+d%%" % e["pack_price_pct"]
        if e["consumable_price_pct"]:
            extra += " 货架%+d%%" % e["consumable_price_pct"]
        if e["start_fd"]:
            extra += " 面朝下%d" % e["start_fd"]
        if e["start_enh"]:
            extra += " enh=%s" % e["start_enh"]
        if e["start_consumable"]:
            extra += " 开局消耗品%d" % e["start_consumable"]
        print("  %-10s %9d %9d %+6.1f%% %5.1f %5.1f | %s"
              % (arc["name"], base["score"], row["score"],
                 row["delta_pct"], row["pressure"], row["benefit"], extra))
    print(line)
    print("  综合净值（分数变化% + 增益 − 压力）按流派：")
    for arc in arcs:
        base = baseline(arc, jcfg)
        row = evaluate_combo(combo, arc, cc_raw, jcfg, base)
        print("    %-10s %+.1f" % (arc["name"], row["value"]))
    print("=" * 66)


def parse_combo(s):
    """'cc_a,cc_b+cc_c,cc_d' → {debuffs:[a,b], buffs:[c,d]}；'+' 可省
    （无 buff）。空段忽略。"""
    left, _, right = (s or "").partition("+")
    deb = [x.strip() for x in left.split(",") if x.strip()]
    buf = [x.strip() for x in right.split(",") if x.strip()]
    return {"debuffs": deb, "buffs": buf}


def json_summary(res):
    """--json 机器可读结论（全量矩阵走 --out）。"""
    tops = {}
    for arc_id, rs in res["tops"].items():
        tops[arc_id] = [{k: r[k] for k in ("debuffs", "buffs", "score",
                                           "delta_pct", "pressure",
                                           "benefit", "value", "risk",
                                           "buff_cost", "points_left")}
                        for r in rs]
    return {"combos_n": res["combos_n"], "arcs_n": res["arcs_n"],
            "tops": tops, "free_lunch": res["free_lunch"],
            "dominant": res["dominant"], "frequent": res["frequent"],
            "loose_economy": [{"debuffs": r["debuffs"], "buffs": r["buffs"],
                               "risk": r["risk"], "value": r["value"],
                               "delta_pct": r["delta_pct"]}
                              for r in res["loose"]],
            "thresholds": {"free_loss": FREE_LOSS,
                           "free_min_arcs": FREE_MIN_ARCS,
                           "dominant_frac": DOMINANT_FRAC,
                           "low_risk_max": LOW_RISK_MAX,
                           "low_risk_value": LOW_RISK_VALUE,
                           "low_risk_delta": LOW_RISK_DELTA}}


def main(argv=None):
    ap = argparse.ArgumentParser(description="危机合约组合平衡审计")
    ap.add_argument("--combo", default=None,
                    help="单组合查询：'debuff1,debuff2+buff1,buff2'")
    ap.add_argument("--json", action="store_true", help="机器可读 JSON 输出")
    ap.add_argument("--out", default=None,
                    help="全组合×全流派矩阵 JSON 落盘路径")
    ap.add_argument("--top", type=int, default=3,
                    help="每流派展示最优组合数（默认 3）")
    ap.add_argument("--seed", type=int, default=None,
                    help="覆盖审计 seed（默认 20261118；换 seed 做稳健性对照）")
    args = ap.parse_args(argv)
    global SEED
    if args.seed is not None:
        SEED = args.seed
    cc_raw = load_kcfg()
    jcfg = load_jcfg()
    if args.combo:
        combo = parse_combo(args.combo)
        print_combo_query(combo, cc_raw, jcfg)
        if args.json:
            arcs = ARCHETYPES
            bases = {a["id"]: baseline(a, jcfg) for a in arcs}
            rows = [evaluate_combo(combo, a, cc_raw, jcfg, bases[a["id"]])
                    for a in arcs]
            print(json.dumps({"combo": combo, "rows": rows},
                             ensure_ascii=False, indent=2))
        return 0
    res = run_audit(cc_raw=cc_raw, jcfg=jcfg)
    if args.out:
        slim = {k: v for k, v in res.items() if k != "kdefs"}
        with open(args.out, "w", encoding="utf-8") as f:
            json.dump(slim, f, ensure_ascii=False)
        print("全量矩阵已写入 %s（%d 组合 × %d 流派）"
              % (args.out, res["combos_n"], res["arcs_n"]))
    if args.json:
        print(json.dumps(json_summary(res), ensure_ascii=False, indent=2))
    else:
        print_report(res, top_n=max(1, args.top))
    return 0


if __name__ == "__main__":
    sys.exit(main())
