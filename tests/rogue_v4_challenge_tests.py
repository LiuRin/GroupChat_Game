# -*- coding: utf-8 -*-
"""rogue_v4_challenge_tests.py -- 肉鸽 v4 挑战机制批回归（2026-11-18 ROGUE-CC-V4 §3）

覆盖（引擎侧 = gq/games/rogue_core.py + data/rogue_challenges.json）：
  ① tier 分档表（§3.1）：21 行 tier 与拍板表逐行一致 + challenge_defs 归一化
     保真 + 词表外档位回落 normal；
  ② rules.deck_ranks 牌堆构成（新规则键）：fifteen_minute_city 52 张
     （无 A/2/3、J/Q/K 各 8 张/4 suit×2）、mad_world 32 张（只留 2–9）、
     坏参归一、副本独立物理身份可单独销毁、旧快照零漂移；
  ③ on_a_knifes_edge pinned：开局钉死最左槽（恒 jokers[0]）、不可卖出/
     不可移动/不可被销毁类效果选中（destroy_right/destroy_random/Ankh/Hex/
     橡果洗牌全挡点）+ destroy_right 对非 pinned 照常生效；
  ④ monolith：方尖碑 ob 计数（非最常 +1 / 最常清零 / 第二手吃 ×1.2）+
     负片大理石小丑开局加 1 张石头牌；
  ⑤ medusa：开局大理石小丑 + 人头全石头、非人头不石头；
  ⑥ golden_needle：money_start=$10（$4+$6 同链）与弃牌扣 $1（钱不够拒绝）；
  ⑦ typecast：Boss 结算双件事（现有小丑全部补永恒 + 槽位锁 0 收不进新小丑）；
  ⑧ jokerless / fragile 的 ban 全家桶抽查（信物/标签/包/消耗品/Boss 各一路）。

用法：python tests/rogue_v4_challenge_tests.py   全绿退出码 0。
帮手直接 import tests/rogue_tests.py 的受控会话/数据 cfg（同一隔离环境：
GQ_PLAYLOG / GQ_STATE 指向临时目录，不污染生产 plays.db 与 state.json）。
"""
import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "tests"))

from gq.games import rogue_core as RC  # noqa: E402
from rogue_tests import (  # noqa: E402  公共底座（受控会话/全量数据 cfg）
    C, CHCFG, JCFG, BCFG_T, DCFG, VCFG, TCFG, PCFG,
    mk, play, raises_ve)

RESULTS = []


def rec(name, ok, detail=""):
    RESULTS.append((name, bool(ok)))
    print(("PASS " if ok else "FAIL ") + name + (("  :: " + detail) if detail else ""))


def eq(got, want, name):
    rec(name, got == want, "got=%r want=%r" % (got, want))


def skip(name, why):
    RESULTS.append((name, True))
    print("SKIP " + name + "  :: " + why)


def _need_challenges():
    if not CHCFG:
        skip("v4 挑战全组", "data/rogue_challenges.json 尚未产出")
        return True
    return False


def _new_ch(chid, seed=42):
    """真实开局（全量数据池）：起始注入/规则管线/盲注开局应用全生效。"""
    return RC.new_session(seed, "t", JCFG, bcfg=BCFG_T, dcfg=DCFG, vcfg=VCFG,
                          tcfg=TCFG, pcfg=PCFG,
                          chcfg=CHCFG, challenge=chid)


def _mk_joker(jid, uid, **extra):
    """手工造小丑槽位（growth 数组按数据定义对齐；pinned/ed 由 extra 传）。"""
    g_n = len((JCFG.get(jid) or {}).get("growth") or [])
    d = {"uid": uid, "id": jid, "g": [0] * g_n}
    d.update(extra)
    return d


def _boss_never(sess, banned, tries=400):
    """扫 seed：_pick_boss 在 tries 个盐下从不抽到 banned 集合里任何词条。"""
    for i in range(tries):
        if RC._pick_boss(sess, salt="v4t%d" % i) in banned:
            return False
    return True


# ================================================================
# ① tier 分档表（v4 §3.1 拍板表）
# ================================================================

V4_TIERS = {
    "fifteen_minute_city": "normal",
    "on_a_knifes_edge": "normal",
    "monolith": "normal",
    "x_ray_vision": "bronze",
    "luxury_tax": "bronze",
    "five_card_draw": "bronze",
    "mad_world": "bronze",
    "non_perishable": "bronze",
    "double_or_nothing": "bronze",
    "rich_get_richer": "silver",
    "medusa": "silver",
    "inflation": "silver",
    "cruelty": "silver",
    "bram_poker": "silver",
    "typecast": "gold",
    "fragile": "gold",
    "the_omelette": "gold",
    "blast_off": "gold",
    "long_night": "gold",
    "golden_needle": "gold",
    "jokerless": "rainbow",
}


def t_v4_tier_table():
    if _need_challenges():
        return
    raw = json.load(open(os.path.join(ROOT, "data", "rogue_challenges.json"),
                         encoding="utf-8"))
    rows = {c["id"]: c for c in raw["challenges"] if c.get("id")}
    eq(len(rows), 21, "tier/挑战表 21 行")
    eq(sorted(rows), sorted(V4_TIERS), "tier/21 个 id 全对上")
    for cid, tier in sorted(V4_TIERS.items()):
        eq(rows[cid].get("tier"), tier, "tier/%s = %s" % (cid, tier))
    # challenge_defs 归一化：tier 保真进快照（下发/难度色标同源）
    snap = RC.challenge_defs(CHCFG)
    eq({cid: snap[cid]["tier"] for cid in V4_TIERS}, V4_TIERS,
       "tier/归一化快照逐行保真")
    # 词表外档位在 challenge_tier_of 里回落 normal（快照值已被归一化丢弃）
    bad = {"synch": {"id": "synch", "name": "s", "tier": "diamond"}}
    s = mk([C(7, 0)], chDefs=RC.challenge_defs(bad), challengeId="synch")
    eq(RC.challenge_tier_of(s), "normal", "tier/词表外档位回落 normal")


# ================================================================
# ② rules.deck_ranks 牌堆构成（新规则键）
# ================================================================

def _rank_counts(cards):
    out = {}
    for c in cards:
        r = int(c["r"])
        out[r] = out.get(r, 0) + 1
    return out


def t_fifteen_minute_city_deck():
    if _need_challenges():
        return
    s = _new_ch("fifteen_minute_city")
    base = RC.base_cards(s)
    eq(len(base), 52, "15min/整副 52 张（52−12+12：wiki 同尺寸）")
    cnt = _rank_counts(base)
    rec("15min/没有 A/2/3",
        all(r not in cnt for r in (14, 2, 3)), repr(sorted(cnt)))
    rec("15min/J/Q/K 各 8 张（4 suit×2）",
        all(cnt.get(r) == 8 for r in (11, 12, 13)), repr(cnt))
    rec("15min/其余点数（4–10）各 4 张",
        all(cnt.get(r) == 4 for r in range(4, 11)), repr(cnt))
    cids = {c["cid"] for c in base}
    rec("15min/人头牌副本独立物理身份（cid d:r:s）",
        len(cids) == 52 and "d:11:0" in cids and "11:0" in cids,
        repr(sorted(x for x in cids if str(x).startswith("d:"))[:3]))
    eq(RC.deck_total(s), 52, "15min/deck_total 与牌堆一致")
    # 开局双永恒小丑照旧
    eq([(j["id"], j.get("stk")) for j in s["jokers"]],
       [("rg_ride_the_bus", ["eternal"]), ("rg_shortcut", ["eternal"])],
       "15min/起始双永恒小丑")
    # 副本可单独永久销毁：只标记一张 d:11:0，牌堆 52→51 且 J 剩 7 张
    dup = next(c for c in base if c["cid"] == "d:11:0")
    RC._remove_card_forever(s, dup)
    eq(RC.deck_total(s), 51, "15min/销毁副本 −1")
    eq(_rank_counts(RC._new_deck(s, 2)).get(11), 7, "15min/销毁副本后 J 剩 7 张")


def t_mad_world_deck():
    if _need_challenges():
        return
    s = _new_ch("mad_world")
    base = RC.base_cards(s)
    eq(len(base), 32, "mad world/整副 32 张（wiki ranks 2–9 only）")
    cnt = _rank_counts(base)
    rec("mad world/只留 2–9 且各 4 张",
        sorted(cnt) == list(range(2, 10)) and all(v == 4 for v in cnt.values()),
        repr(cnt))
    # 起始负片 Pareidolia：全牌当人头
    eq([j["id"] for j in s["jokers"]],
       ["rg_pareidolia", "rg_business_card"], "mad world/起始双永恒小丑")
    eq(s["jokers"][0].get("ed"), "negative", "mad world/Pareidolia 负片")
    eq(s["jokers"][0].get("stk"), ["eternal"], "mad world/Pareidolia 永恒")
    # ban The Plant：扫 seed 从不抽到
    rec("mad world/The Plant 出 Boss 池（400 盐扫空）",
        _boss_never(s, {"the_plant"}))


def t_deck_ranks_parse():
    """challenge_defs 归一化：点数夹 2..14、列表去重保序、坏参丢弃、两边全空
    不写键；快照无 deck_ranks = 牌堆标准 52（旧会话零漂移）。"""
    cfg = {"synch": {"id": "synch", "name": "s",
                     "rules": {"deck_ranks": {"remove": [14, 2, 3, 2, "x", 15, 0],
                                              "dup": [1, 11, 11, "y", 13]}}}}
    r = RC.challenge_defs(cfg)["synch"]["rules"]
    eq(r.get("deck_ranks"), {"remove": [14, 2, 3], "dup": [11, 13]},
       "deck_ranks/点数夹 2..14 + 去重保序 + 坏参丢弃")
    cfg2 = {"synch": {"id": "synch", "name": "s",
                      "rules": {"deck_ranks": {"remove": ["x"], "dup": 9}}}}
    r2 = RC.challenge_defs(cfg2)["synch"]["rules"]
    rec("deck_ranks/两边全空不写键", "deck_ranks" not in r2, repr(r2))
    cfg3 = {"synch": {"id": "synch", "name": "s",
                      "rules": {"deck_ranks": "bad"}}}
    rec("deck_ranks/非 dict 丢弃",
        "deck_ranks" not in RC.challenge_defs(cfg3)["synch"]["rules"])
    # 旧快照零漂移：chDefs 快照去掉 deck_ranks → 牌堆标准 52
    s = mk([C(7, 0)], chDefs=RC.challenge_defs(CHCFG),
           challengeId="fifteen_minute_city")
    s["chDefs"]["fifteen_minute_city"]["rules"].pop("deck_ranks", None)
    eq(len(RC.base_cards(s)), 52, "deck_ranks/快照无该键 = 标准 52（零漂移）")


# ================================================================
# ③ on_a_knifes_edge：pinned 钉死最左槽
# ================================================================

def t_knife_pinned():
    if _need_challenges():
        return
    # 数据 + 快照归一化
    e0 = RC.challenge_defs(CHCFG)["on_a_knifes_edge"]["start"]["jokers"][0]
    eq((e0["id"], e0["pinned"]), ("rg_ceremonial_dagger", True),
       "knife/start.jokers pinned:true 归一化保真")
    s = _new_ch("on_a_knifes_edge")
    eq([j["id"] for j in s["jokers"]], ["rg_ceremonial_dagger"],
       "knife/开局背后递茶在场")
    eq(s["jokers"][0].get("stk"), ["eternal"], "knife/永恒贴纸随卡")
    eq(bool(s["jokers"][0].get("pinned")), True, "knife/实例带 pinned 标记")
    # 恒在 jokers[0]，新小丑只能追加其后
    s["jokers"].append(_mk_joker("rg_joker", 99))
    eq(s["jokers"][0]["id"], "rg_ceremonial_dagger", "knife/pinned 占最左槽")
    # 不可卖出（pinned 挡点在 eternal 之前，文案可辨）
    uid = s["jokers"][0]["uid"]
    msg = raises_ve(RC.shop_action, s, JCFG, "sell", uid)
    rec("knife/pinned 卖出被拒（文案带钉）",
        msg is not None and "钉" in msg, repr(msg))
    # 不可移动 / 其他小丑不能插到它前面
    msg2 = raises_ve(RC.reorder_joker, s, 0, 1)
    rec("knife/pinned 自身不可移动", msg2 is not None and "钉" in msg2, repr(msg2))
    s["jokers"].append(_mk_joker("rg_business_card", 98))
    msg3 = raises_ve(RC.reorder_joker, s, 2, 0)
    rec("knife/其他小丑不能插到 pinned 前面",
        msg3 is not None and "钉" in msg3, repr(msg3))
    RC.reorder_joker(s, 2, 1)                      # 不越过 pinned 照常可排
    eq([j["id"] for j in s["jokers"]],
       ["rg_ceremonial_dagger", "rg_business_card", "rg_joker"],
       "knife/pinned 之后的小丑照常排序")
    # destroy_right：pinned 右邻豁免 / 非 pinned 照常销毁并成长
    s2 = _new_ch("on_a_knifes_edge")
    s2["jokers"].append(_mk_joker("rg_joker", 99, pinned=True))
    RC._blind_start_apply(s2, JCFG)
    eq(len(s2["jokers"]), 2, "knife/destroy_right 不毁 pinned 右邻")
    s3 = _new_ch("on_a_knifes_edge")
    s3["jokers"].append(_mk_joker("rg_joker", 99))
    RC._blind_start_apply(s3, JCFG)
    eq(len(s3["jokers"]), 1, "knife/destroy_right 照常销毁非 pinned 右邻")
    rec("knife/匕首吃到右邻卖价成长",
        s3["jokers"][0]["g"][0] > 0, repr(s3["jokers"][0]["g"]))
    # destroy_random（Madness 类）：others 排除 pinned
    s4 = _new_ch("on_a_knifes_edge")
    s4["jokers"] = [_mk_joker("rg_madness", 1, bx=0),
                    _mk_joker("rg_ceremonial_dagger", 2, pinned=True,
                              stk=["eternal"])]
    RC._blind_start_apply(s4, JCFG)
    eq([j["id"] for j in s4["jokers"]],
       ["rg_madness", "rg_ceremonial_dagger"],
       "knife/destroy_random 排除 pinned（唯一可毁目标为空不动手）")
    # Ankh：pinned 不进随机候选（只剩 pinned = 没有可复制的小丑）
    s5 = _new_ch("on_a_knifes_edge")
    s5["cdefs"] = RC.consumable_defs(
        {"ankh": {"id": "ankh", "kind": "spectral",
                  "effect": "copy_joker_wipe", "param": {}}})
    s5["consumables"] = [{"uid": 1, "id": "ankh"}]
    s5["consumableSeq"] = 2
    msg5 = raises_ve(RC.use_consumable, s5, JCFG, 1)
    rec("knife/Ankh 不选中 pinned（无可复制拒绝）",
        msg5 is not None and "复制" in msg5, repr(msg5))
    # Hex：pinned 豁免销毁，也不被随机附魔选中
    s6 = _new_ch("on_a_knifes_edge")
    s6["jokers"].append(_mk_joker("rg_joker", 99))
    s6["jokers"].append(_mk_joker("rg_business_card", 98))
    s6["cdefs"] = RC.consumable_defs(
        {"hex": {"id": "hex", "kind": "spectral",
                 "effect": "joker_edition_wipe", "param": {}}})
    s6["consumables"] = [{"uid": 1, "id": "hex"}]
    s6["consumableSeq"] = 2
    RC.use_consumable(s6, JCFG, 1)
    surv = [j["id"] for j in s6["jokers"]]
    rec("knife/Hex 销毁一张其余小丑但 pinned 豁免",
        len(surv) == 2
        and any(j.get("pinned") and j["id"] == "rg_ceremonial_dagger"
                for j in s6["jokers"])
        and len(set(surv) & {"rg_joker", "rg_business_card"}) == 1,
        repr(surv))
    # 橡果洗牌：pinned 保持最左，其余重排
    s7 = _new_ch("on_a_knifes_edge")
    s7["jokers"] = [_mk_joker("rg_joker", 1, pinned=True),
                    _mk_joker("rg_business_card", 2),
                    _mk_joker("rg_shortcut", 3)]
    s7["boss"] = "amber_acorn"
    s7["blindNo"] = 2
    RC._blind_start_apply(s7, JCFG)
    eq(s7["jokers"][0]["id"], "rg_joker", "knife/橡果洗牌 pinned 保持最左")
    eq(len(s7["jokers"]), 3, "knife/橡果洗牌不掉卡")


# ================================================================
# ④ monolith：方尖碑 + 负片大理石小丑
# ================================================================

def t_monolith():
    if _need_challenges():
        return
    s = _new_ch("monolith")
    eq([j["id"] for j in s["jokers"]], ["rg_obelisk", "rg_marble_joker"],
       "monolith/开局方尖碑 + 大理石小丑")
    eq(s["jokers"][0].get("stk"), ["eternal"], "monolith/方尖碑永恒")
    eq((s["jokers"][1].get("ed"), s["jokers"][1].get("stk")),
       ("negative", ["eternal"]), "monolith/大理石小丑永恒负片")
    # 负片自身不占槽但扩容 +1（引擎既有口径）：5 基础 + 1 负片 = 6
    eq(RC.effective_joker_slots(s), 6, "monolith/负片扩容口径照旧（5+1）")
    # marble：选盲注往牌堆加 1 张石头牌（开局应用段已跑一次）
    eq(len(s.get("extraCards") or []), 1, "monolith/开局已加 1 张石头牌")
    eq(s["extraCards"][0].get("enh"), "stone", "monolith/加的是石头牌")
    eq(RC.deck_total(s), 53, "monolith/牌堆 52+1")
    # obelisk ob 计数：非最常牌型 +1（关初 mostPlayed 空 = 每手都 +1）
    s["hand"] = [C(7, 0), C(7, 1)]
    s["deck"] = []
    base = play(mk([C(7, 0), C(7, 1)]))["score"]      # 无小丑基线
    r1 = RC.play_hand(s, JCFG, [0, 1])
    eq(s["jokers"][0].get("ob"), 1, "monolith/首手非最常 ob=1")
    eq(r1["score"], base, "monolith/成长下一手才吃（本手分不涨）")
    # 第二手吃 ×1.2（ob=1 → bp 120，最终分 floor）
    s["hand"] = [C(7, 2), C(7, 3)]
    s["deck"] = []
    r2 = RC.play_hand(s, JCFG, [0, 1])
    eq(r2["score"], base * 120 // 100, "monolith/第二手 ×1.2（bp 整数落点）")
    eq(s["jokers"][0].get("ob"), 2, "monolith/连续非最常继续滚计数")
    # 打出最常牌型清零
    s["mostPlayed"] = "pair"
    s["hand"] = [C(7, 0), C(7, 1)]
    s["deck"] = []
    RC.play_hand(s, JCFG, [0, 1])
    eq(s["jokers"][0].get("ob"), 0, "monolith/最常牌型命中清零")


# ================================================================
# ⑤ medusa：开局大理石小丑 + 人头全石头
# ================================================================

def t_medusa():
    if _need_challenges():
        return
    s = _new_ch("medusa")
    eq([j["id"] for j in s["jokers"]], ["rg_marble_joker"],
       "medusa/开局大理石小丑（wiki start Eternal Marble Joker）")
    eq(s["jokers"][0].get("stk"), ["eternal"], "medusa/永恒贴纸")
    eq(len(s.get("extraCards") or []), 1, "medusa/开局已塞 1 张石头牌")
    eq(s["extraCards"][0].get("enh"), "stone", "medusa/塞的也是石头牌")
    faces = [c for c in RC.base_cards(s) if 11 <= int(c["r"]) <= 13]
    nonfaces = [c for c in RC.base_cards(s) if int(c["r"]) < 11]
    rec("medusa/12 张人头全石头",
        len(faces) == 12 and all(c.get("enh") == "stone" for c in faces))
    rec("medusa/非人头不石头",
        all((c.get("enh") or "") != "stone" for c in nonfaces))
    # marble 每次选盲注持续加石头牌（推进到下一关再 +1）
    n0 = RC.deck_total(s)
    RC._advance_blind(s, JCFG)
    eq(len(s.get("extraCards") or []), 2, "medusa/下一关再加 1 张石头牌")
    eq(RC.deck_total(s), n0 + 1, "medusa/牌堆持续 +1")


# ================================================================
# ⑥ golden_needle：开局 $10 + 弃牌付 $1
# ================================================================

def t_golden_needle():
    if _need_challenges():
        return
    s = _new_ch("golden_needle")
    eq(s["money"], 10, "needle/开局 $10（$4 基础 + money_start 6 同链）")
    eq((RC.effective_hands(s, JCFG), RC.effective_discards(s, JCFG)), (1, 6),
       "needle/1 手 6 弃照 wiki")
    # 弃一次牌扣 $1
    s["hand"] = [C(7, 0), C(7, 1)]
    s["deck"] = []
    RC.discard_cards(s, JCFG, [0])
    eq(s["money"], 9, "needle/弃一次牌付 $1")
    # 钱不够拒绝（不白扣次数、不弃牌）
    s["money"] = 0
    n_disc, n_hand = s["discards"], len(s["hand"])
    msg = raises_ve(RC.discard_cards, s, JCFG, [0])
    rec("needle/钱不够弃牌被拒",
        msg is not None and "钱不够" in msg, repr(msg))
    eq(s["discards"], n_disc, "needle/被拒不扣次数")
    eq(len(s["hand"]), n_hand, "needle/被拒不弃牌")
    # 抓手/玉米片夹永久下架
    rec("needle/Grabber/Nacho Tong 不上架",
        not ({"grabber", "nacho_tong"} & set(RC._eligible_vouchers(s))))


# ================================================================
# ⑦ typecast：Boss 结算双件事
# ================================================================

def t_typecast_lock():
    if _need_challenges():
        return
    s = _new_ch("typecast")
    s["jokers"] = [_mk_joker("rg_joker", 1), _mk_joker("rg_joker", 2)]
    s["ante"] = 4
    s["blindNo"] = 2
    RC._settle_blind(s, JCFG)
    eq(bool(s.get("jokerLocked")), True, "typecast/击败 Ante4 Boss 触发槽位锁")
    rec("typecast/现有小丑全部补永恒",
        all("eternal" in (j.get("stk") or []) for j in s["jokers"]),
        repr([j.get("stk") for j in s["jokers"]]))
    eq(RC.effective_joker_slots(s), 0, "typecast/槽位 0")
    eq(RC._can_add_joker(s), False, "typecast/新小丑收不进来")
    eq(RC._can_add_joker(s, "negative"), False, "typecast/负片也收不进来")
    # 未到 Ante 4 不触发
    s2 = _new_ch("typecast")
    s2["ante"] = 3
    s2["blindNo"] = 2
    RC._settle_blind(s2, JCFG)
    eq(bool(s2.get("jokerLocked")), False, "typecast/Ante<4 不锁")
    # Boss 词条禁 Verdant Leaf（400 盐扫空）
    rec("typecast/Verdant Leaf 出 Boss 池", _boss_never(s2, {"verdant_leaf"}))


# ================================================================
# ⑧ jokerless / fragile 的 ban 全家桶抽查
# ================================================================

def t_jokerless_bans():
    if _need_challenges():
        return
    s = _new_ch("jokerless")
    eq(RC.effective_joker_slots(s), 0, "jokerless/0 槽")
    eq(RC._can_add_joker(s), False, "jokerless/普通小丑收不进")
    eq(RC._can_add_joker(s, "negative"), False, "jokerless/负片也收不进（0 槽口径）")
    s["shopNo"] = 1
    RC._open_shop(s, JCFG)
    eq(s.get("shopJokers"), [], "jokerless/商店不卖小丑")
    packs = [x.get("key") for x in RC._shop_pack_slots(s)]
    rec("jokerless/Buffoon 包全下架",
        packs and not ({"buffoon", "buffoon_jumbo", "buffoon_mega"} & set(packs)),
        repr(packs))
    tags = [t for t, _ in RC.tag_pool(s)]
    banned_tags = {"uncommon", "rare", "negative", "foil", "holo", "poly",
                   "buffoon", "topup"}
    rec("jokerless/造小丑标签全出抽签池",
        tags and not (set(tags) & banned_tags), repr(tags[:8]))
    rec("jokerless/Wraith/The Soul 出消耗品生成池",
        "wraith" not in RC._kind_pool(s, "spectral")
        and "the_soul" not in RC._kind_pool(s, "spectral"))
    rec("jokerless/Antimatter 不上架",
        "antimatter" not in RC._eligible_vouchers(s))
    rec("jokerless/三张小丑 Boss 出池（400 盐扫空）",
        _boss_never(s, {"crimson_heart", "verdant_leaf", "amber_acorn"}))


def t_fragile_bans():
    if _need_challenges():
        return
    s = _new_ch("fragile")
    rec("fragile/整副玻璃",
        all(c.get("enh") == "glass" for c in RC.base_cards(s)))
    eq([j["id"] for j in s["jokers"]], ["rg_oops_all_6s", "rg_oops_all_6s"],
       "fragile/开局两张 Oops! All 6s")
    rec("fragile/双永恒负片",
        all(j.get("ed") == "negative" and j.get("stk") == ["eternal"]
            for j in s["jokers"]))
    rec("fragile/增强塔罗全禁（消耗品生成池）",
        not ({"the_magician", "the_empress", "the_hierophant", "the_chariot",
              "the_devil", "the_tower", "the_lovers", "incantation", "grim",
              "familiar"} & set(RC._kind_pool(s, "tarot"))),
        repr([x for x in RC._kind_pool(s, "tarot")
              if x in ("the_magician", "grim", "familiar")]))
    packs = {pid for pid, _ in RC._eligible_packs(s, JCFG)}
    rec("fragile/Standard 包全下架",
        packs and not ({"standard", "standard_jumbo", "standard_mega"} & packs),
        repr(sorted(packs)))
    rec("fragile/Standard 标签出池",
        "standard" not in [t for t, _ in RC.tag_pool(s)])
    rec("fragile/Magic Trick/Illusion 不上架",
        not ({"magic_trick", "illusion"} & set(RC._eligible_vouchers(s))))


def main():
    t_v4_tier_table()
    t_deck_ranks_parse()
    t_fifteen_minute_city_deck()
    t_mad_world_deck()
    t_knife_pinned()
    t_monolith()
    t_medusa()
    t_golden_needle()
    t_typecast_lock()
    t_jokerless_bans()
    t_fragile_bans()
    n_pass = sum(1 for _, ok in RESULTS if ok)
    n_fail = len(RESULTS) - n_pass
    print("\n==== rogue_v4_challenge_tests: PASS %d / FAIL %d / total %d ====" % (
        n_pass, n_fail, len(RESULTS)))
    sys.exit(1 if n_fail else 0)


if __name__ == "__main__":
    main()
