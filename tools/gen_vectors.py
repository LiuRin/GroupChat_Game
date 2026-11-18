# -*- coding: utf-8 -*-
"""tools/gen_vectors.py — G7 黄金向量生成器（P6-1，ROGUE-PLAN §2 质量门）

import gq.games.rogue_core + data/rogue_jokers.json，生成 tools/preview_vectors.json，
覆盖：data/rogue_jokers.json 每张 ≥1 条 + 触发顺序专项 ≥10 条 + 牌型判定全表（9 型 + A 低顺）。

期望值全部由 rogue_core.score_play 算出（全整数）。与 js/rogue_preview.js 的近似契约
对齐的两点（ROGUE-PLAN P6-1：chance→期望、random→区间，均不进分数）：
  - Misprint 的 random 项：生成时剥掉该字段（预览口径 = 下界精确 + notes 标区间）；
  - chance / target / round_end 的 money 项不进本手分，天然不影响 want。

向量格式（预览的调用形状）：
  {"name": str, "hand":[{r,s}...], "sel":[手牌下标...],
   "jokers":[{"id","g":[...]}], "handLevels"?:{...}, "hands":int, "discards":int,
   "money":int, "deckLeft":int, "handTypeCounts"?:{...}, "curTarget"?:str|int,
   "boss"?:{id,name,desc,effect,param}, "blindTypes"?:[type...],
   "want":{"handType","level"?:{chips,mult},"chips","mult","bp","score"} | {"blocked":bool}}

hands 字段 = 出牌前的剩余手数（服务端 play_hand 先扣 1 再算分，生成器内部同步扣）；
handTypeCounts 不含本手（生成器内部对当前牌型 +1，与 rogue_core.play_hand 同序）。
P7-2：带 boss 的 score 向量——预览（rgPreview/rgPreviewBase）要吃词条修正
（The Arm 降 1 级 / The Flint 减半），want 由 rogue_core.score_play 的同款
分支算出；blocked 向量不算分，对拍 rgBossBlocked（The Eye/Mouth/Psychic
入口拒绝；Wall/Needle/Tooth/Water/Manacle 不碰本手分，只出 score 向量证明
分数不受词条污染）。

用法：python tools/gen_vectors.py    （可重复生成，输出写 tools/preview_vectors.json）
"""
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from gq.games import rogue_core as RC  # noqa: E402

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT = os.path.join(ROOT, "tools", "preview_vectors.json")

with open(os.path.join(ROOT, "data", "rogue_jokers.json"), encoding="utf-8") as f:
    _JDATA = json.load(f)
JCFG = {j["id"]: j for j in _JDATA["jokers"]}

with open(os.path.join(ROOT, "data", "rogue_tags.json"), encoding="utf-8") as f:
    _TDATA = json.load(f)
TCFG = {t["id"]: t for t in _TDATA["tags"]}
TAG_DEFS = RC.tag_defs(TCFG)

with open(os.path.join(ROOT, "data", "rogue_consumables.json"), encoding="utf-8") as f:
    _CDATA = json.load(f)
CCFG = {c["id"]: c for c in ((_CDATA.get("planets") or [])
                             + (_CDATA.get("tarots") or [])
                             + (_CDATA.get("spectrals") or []))}

with open(os.path.join(ROOT, "data", "rogue_enhancements.json"), encoding="utf-8") as f:
    _EDATA = json.load(f)
EDEFS = RC.enhancement_defs(_EDATA)


def C(r, s, enh=None, seal=None, ed=None):
    d = {"r": r, "s": s}
    if enh:
        d["enh"] = enh
    if seal:
        d["seal"] = seal
    if ed:
        d["ed"] = ed
    return d


def mk_jk(jid, g=None, ed=None):
    d = {"id": jid, "g": list(g or [])}
    if ed:
        d["ed"] = ed
    return d


def strip_random(jid):
    """Misprint 专项：剥掉 random 字段的 jdef 拷贝（预览口径 = 下界）。"""
    d = dict(JCFG[jid])
    d.pop("random", None)
    return d


def mk_sess(hand, jokers, hands, discards, money, deckLeft,
            counts=None, levels=None, boss=None, blind_types=None,
            rerolls=0, glass_broken=0, jokers_sold=0,
            blind_no=0, cards_removed=0, lucky_hits=0, seed=0,
            packs_skipped=0, tarots_used=0, planets_used=0):
    sess = {
        "seed": int(seed),
        "phase": "blind",
        # 服务端 play_hand 先扣 1 再算分（hands_left scaler 口径）
        "hands": max(0, hands - 1),
        "discards": discards,
        "money": money,
        # P8 会话累计计数（Flash Card / Glass Joker / Campfire）
        "rerolls": rerolls,
        "glassBroken": glass_broken,
        "jokersSold": jokers_sold,
        # P9 会话累计计数（Lucky Cat / Erosion 同口径）
        "luckyTriggers": lucky_hits,
        # P10a 会话累计计数（Red Card / Fortune Teller 同口径）
        "packsSkipped": packs_skipped,
        "tarotsUsed": tarots_used,
        # P10b 会话累计计数（Constellation 同口径）
        "planetsUsed": planets_used,
        "cardMods": {"%d:0" % (2 + i): {"removed": True}
                     for i in range(int(cards_removed))},
        "cardIds": True,  # 裁剪牌堆的算分向量不走完整旧存档迁移
        "blindNo": int(blind_no),
        "hand": [dict(c) for c in hand],
        "deck": [{"r": 0, "s": 0}] * deckLeft,   # 只取 len（deck_left scaler）
        "jokers": [dict({"uid": i + 1, "id": j["id"], "g": list(j.get("g") or [])},
                        **({"ed": j["ed"]} if j.get("ed") else {}))
                   for i, j in enumerate(jokers)],
        "handLevels": levels or RC.hand_levels_initial(),
        "handTypeCounts": dict(counts or {}),
        "playCount": 0,
        "blindIndex": 1,
        # P7-2 Boss 词条：score_play 只认 boss/bossDefs（arm/flint 修正）
        "boss": boss["id"] if boss else "",
        "bossDefs": {boss["id"]: boss} if boss else {},
        "blindTypes": list(blind_types or []),
        # P7-4 增强/版本/蜡封定义（score_play 的数值从这里读）
        "edefs": EDEFS,
    }
    return sess


def run_case(name, hand, sel, jokers=None, hands=4, discards=3, money=10,
             deckLeft=30, counts=None, levels=None, cur_target=None,
             no_random=False, boss=None, blind_types=None,
             rerolls=0, glass_broken=0, jokers_sold=0,
             blind_no=0, cards_removed=0, lucky_hits=0, seed=0,
             packs_skipped=0, tarots_used=0, planets_used=0):
    jokers = jokers or []
    played = [hand[i] for i in sel]
    # P8 Four Fingers / P9 Smeared / Shortcut：生成器判型与服务端同口径
    ff = any((JCFG.get(j["id"]) or {}).get("four_fingers") for j in jokers)
    sm = any((JCFG.get(j["id"]) or {}).get("smeared") for j in jokers)
    sc = any((JCFG.get(j["id"]) or {}).get("shortcut") for j in jokers)
    htype = RC.hand_type(played, ff, sm, sc)[0]
    sess = mk_sess(hand, jokers, hands, discards, money, deckLeft,
                   counts=counts, levels=levels, boss=boss,
                   blind_types=blind_types, rerolls=rerolls,
                   glass_broken=glass_broken, jokers_sold=jokers_sold,
                   blind_no=blind_no, cards_removed=cards_removed,
                   lucky_hits=lucky_hits, seed=seed,
                   packs_skipped=packs_skipped, tarots_used=tarots_used,
                   planets_used=planets_used)
    # 服务端先计数再算分：当前牌型 +1（Supernova scaler 口径）
    sess["handTypeCounts"][htype] = sess["handTypeCounts"].get(htype, 0) + 1
    jcfg = dict(JCFG)
    if no_random:
        jcfg = {k: (strip_random(k) if k in (j["id"] for j in jokers) else v)
                for k, v in jcfg.items()}
    score, br, htype2, _scoring = RC.score_play(sess, jcfg, played, set(sel))
    assert htype2 == htype
    final = br[-1]["after"]
    # P8 分数级乘区不变式：最终分 = chips × mult × score_bp // 10000（一次取整）
    assert score == final["chips"] * final["mult"] * final["bp"] // 10000
    # T1 分解式（2026-11-14）：base = 牌型基础筹码（breakdown[0] hand 事件的 chips，
    # 含等级加成）；cardChips = 终态 chips − base（口径就是差值，小丑 chips 也落这里）。
    assert br[0]["kind"] == "hand"
    vec = {
        "name": name,
        "hand": hand,
        "sel": list(sel),
        "jokers": [dict({"id": j["id"], "g": list(j.get("g") or [])},
                        **({"ed": j["ed"]} if j.get("ed") else {}))
                   for j in jokers],
        "hands": hands, "discards": discards, "money": money,
        "deckLeft": deckLeft,
        # P8：预览要吃会话累计计数（Flash Card / Glass Joker / Campfire）
        "rerolls": rerolls, "glassBroken": glass_broken,
        "jokersSold": jokers_sold,
        # P9：预览要吃会话累计计数与新 state（Erosion / Lucky Cat / Matador）
        "blindNo": blind_no, "cardsRemoved": cards_removed,
        "luckyTriggers": lucky_hits,
        # P10a：预览要吃会话累计计数（Red Card / Fortune Teller）
        "packsSkipped": packs_skipped, "tarotsUsed": tarots_used,
        # P10b：预览要吃会话累计计数（Constellation）
        "planetsUsed": planets_used,
        "want": {"handType": htype, "chips": final["chips"],
                 "mult": final["mult"], "bp": final["bp"], "score": score,
                 "base": br[0]["chips"],
                 "cardChips": final["chips"] - br[0]["chips"]},
    }
    if counts:
        vec["handTypeCounts"] = dict(counts)
    if levels:
        vec["handLevels"] = levels
        # level = 预览/引擎实际用的本手等级（P7-2：The Arm/Flint 修正后的值，
        # 与 breakdown[0] hand 事件一致；无词条时即 levels 原值）
        vec["want"]["level"] = {"chips": br[0]["chips"], "mult": br[0]["mult"]}
    if cur_target is not None:
        vec["curTarget"] = cur_target
    if boss:
        vec["boss"] = dict(boss)                  # P7-2：预览要吃词条修正
        vec["blindTypes"] = list(blind_types or [])
    return vec


def run_gate_case(name, hand, sel, boss, blind_types, expected):
    """对拍真实出牌入口的三种结果：拒绝、0 分空过、正常计分"""
    sess = RC.new_session(99, "g7", JCFG, bcfg={boss["id"]: boss})
    sess.update(hand=[dict(c, cid="g7:%d" % i) for i, c in enumerate(hand)],
                boss=boss["id"], blindNo=2, blindReq=100000,
                blindTypes=list(blind_types))
    try:
        reply = RC.play_hand(sess, JCFG, sel)
    except ValueError as exc:
        assert expected == "blocked", str(exc)
        gate = {"blocked": str(exc), "voidReason": None}
    else:
        assert expected == ("void" if reply.get("voided") else "normal"), name
        gate = {"blocked": None, "voidReason": reply.get("voidReason")}
        if reply.get("voided"):
            assert reply["score"] == 0
            gate["handType"] = reply["handType"]
    return {"name": name, "hand": hand, "sel": list(sel), "jokers": [],
            "hands": 4, "discards": 3, "money": 10, "deckLeft": 30,
            "boss": dict(boss), "blindTypes": list(blind_types),
            "want": {"gate": gate}}


def tag_seed(tid, htype, limit=500000):
    """扫 seed：跳过时抽到 tid，且轨道随机到 htype（全部走引擎同一 rand 流）。"""
    want_type = RC.BASE_TYPE_KEYS.index(htype)
    for sd in range(limit):
        if (RC.draw_tag(sd, 1, 1, TAG_DEFS) == tid
                and RC.rand(sd, "tag_level", 1, 0) % len(RC.BASE_TYPE_KEYS) == want_type):
            return sd
    raise AssertionError("tag_seed: %d 个 seed 内没找到 %s/%s" % (limit, tid, htype))


def run_tag_case(name, tid, htype, hand, sel):
    """P7-1 标签后状态向量：真引擎 skip_blind 抽到 tid（轨道 +3 级），
    把生成后的 handLevels 原样喂给预览对拍——证明标签改的牌型等级影响预览。"""
    sess = RC.new_session(tag_seed(tid, htype), "g7", JCFG, tcfg=TCFG)
    assert RC.skip_blind(sess, JCFG)["tags"] == [tid]
    levels = {t: dict(v) for t, v in sess["handLevels"].items()}
    assert levels[htype] != RC.hand_levels_initial()[htype]
    vec = run_case(name, hand, sel, [], levels=levels)
    vec["tagState"] = {"tag": tid, "tags": list(sess["tags"]),
                       "skipCount": sess["skipCount"]}
    return vec


def run_planet_case(name, cid, hand, sel):
    """P7-3 星球后状态向量：真引擎 use_consumable 升级 handLevels，原样喂预览对拍。"""
    sess = RC.new_session(99, "g7", JCFG, ccfg=CCFG)
    sess["consumables"] = [{"uid": 1, "id": cid}]
    RC.use_consumable(sess, JCFG, 1)
    levels = {t: dict(v) for t, v in sess["handLevels"].items()}
    vec = run_case(name, hand, sel, [], levels=levels)
    vec["consumableState"] = {"used": cid, "handLevels": levels}
    return vec


def run_tarot_case(name, cid, hand, use_cards, sel):
    """P7-3 塔罗改牌后状态向量：真引擎 use_consumable 改手牌，改后的手牌喂预览。"""
    sess = RC.new_session(99, "g7", JCFG, ccfg=CCFG)
    sess["hand"] = [dict(c) for c in hand]
    sess["consumables"] = [{"uid": 1, "id": cid}]
    RC.use_consumable(sess, JCFG, 1, use_cards)
    newhand = [dict(c) for c in sess["hand"]]
    vec = run_case(name, newhand, sel, [])
    vec["consumableState"] = {"used": cid, "hand": newhand}
    return vec


def run_spectral_case(name, cid, hand, use_cards=None, sel=None):
    """P7-5 幻灵后状态向量：真引擎 use_consumable 改手牌/牌型等级，结果喂预览。
    Immolate 随机毁牌与 Sigil 随机花色同样由引擎 seed 派生，向量可重放。"""
    sess = RC.new_session(99, "g7", JCFG, ccfg=CCFG)
    sess["hand"] = [dict(c) for c in hand]
    sess["consumables"] = [{"uid": 1, "id": cid}]
    RC.use_consumable(sess, JCFG, 1, use_cards)
    newhand = [dict(c) for c in sess["hand"]]
    if sel is None:
        sel = [0] if newhand else []
    if cid == "black_hole":
        levels = {t: dict(v) for t, v in sess["handLevels"].items()}
        vec = run_case(name, newhand, sel, levels=levels)
        vec["consumableState"] = {"used": cid, "handLevels": levels,
                                  "handLevelNums": dict(sess["handLevelNums"])}
    else:
        vec = run_case(name, newhand, sel, [])
        vec["consumableState"] = {"used": cid, "hand": newhand}
    return vec


def run_space_case(name, hand, sel):
    """P10b Space Joker：用真引擎打一手（seed 扫到 1/4 命中）→ 牌型升级，
    把升级后的 handLevels 喂给下一手的预览向量（证明升级结果可被预览读取）。"""
    sd = None
    for cand in range(20000):
        if RC.rand(cand, "handup", 1, 1, 0) % 4 == 0:
            sd = cand
            break
    if sd is None:
        raise AssertionError("run_space_case: 20000 个 seed 内没找到升级命中")
    sess = RC.new_session(sd, "g7", JCFG, ccfg=CCFG)
    sess["hand"] = [dict(c) for c in hand]
    sess["deck"] = []
    sess["jokers"] = [{"uid": 1, "id": "rg_space_joker", "g": []}]
    sess["blindReq"] = 10 ** 9
    RC.play_hand(sess, JCFG, sel)
    levels = {t: dict(v) for t, v in sess["handLevels"].items()}
    vec = run_case(name, hand, sel, [mk_jk("rg_space_joker")], levels=levels)
    vec["spaceState"] = {"handLevels": levels}
    return vec


def main():
    V = []

    # ---------- 一、51 张每张 ≥1 条 ----------
    junk5 = [C(9, 0), C(7, 1), C(5, 2), C(3, 3), C(2, 0)]      # 无牌型
    pair_h = [C(6, 0), C(6, 1), C(10, 2), C(3, 3), C(2, 0)]
    twopair_h = [C(6, 0), C(6, 1), C(10, 2), C(10, 3), C(2, 0)]
    trips_h = [C(8, 0), C(8, 1), C(8, 2), C(3, 3), C(2, 0)]
    straight_h = [C(5, 0), C(6, 1), C(7, 2), C(8, 3), C(9, 0)]
    flush_h = [C(5, 1), C(7, 1), C(9, 1), C(11, 1), C(13, 1)]
    alow_h = [C(14, 0), C(2, 1), C(3, 2), C(4, 3), C(5, 0)]    # A 低顺
    fullh_h = [C(9, 0), C(9, 1), C(9, 2), C(4, 3), C(4, 0)]
    quads_h = [C(11, 0), C(11, 1), C(11, 2), C(11, 3), C(2, 0)]
    sf_h = [C(5, 2), C(6, 2), C(7, 2), C(8, 2), C(9, 2)]

    # static / 万金油
    V.append(run_case("rg_joker 基础 +4 倍率", junk5, [0, 2], [mk_jk("rg_joker")]))
    V.append(run_case("rg_wrathful ♠每张 +3 倍率",
                      [C(12, 0), C(7, 0), C(5, 1), C(3, 2)], [0, 1, 2],
                      [mk_jk("rg_wrathful")]))
    V.append(run_case("rg_lusty ♥每张 +3 倍率",
                      [C(12, 1), C(7, 1), C(5, 0), C(3, 2)], [0, 1],
                      [mk_jk("rg_lusty")]))
    V.append(run_case("rg_gluttonous ♣每张 +3 倍率",
                      [C(12, 2), C(7, 2), C(5, 0), C(3, 1)], [0, 1],
                      [mk_jk("rg_gluttonous")]))
    V.append(run_case("rg_greedy ♦每张 +3 倍率",
                      [C(12, 3), C(7, 3), C(5, 0), C(3, 1)], [0, 1],
                      [mk_jk("rg_greedy")]))
    V.append(run_case("rg_jolly 含对子 +8 倍率", pair_h, [0, 1], [mk_jk("rg_jolly")]))
    V.append(run_case("rg_mad 含两对 +10 倍率", twopair_h, [0, 1, 2, 3],
                      [mk_jk("rg_mad")]))
    V.append(run_case("rg_sly 含对子 +50 筹码", pair_h, [0, 1], [mk_jk("rg_sly")]))
    V.append(run_case("rg_clever 含两对 +80 筹码", twopair_h, [0, 1, 2, 3],
                      [mk_jk("rg_clever")]))
    V.append(run_case("rg_zany 含三条 +12 倍率", trips_h, [0, 1, 2],
                      [mk_jk("rg_zany")]))
    V.append(run_case("rg_wily 含三条 +100 筹码", trips_h, [0, 1, 2],
                      [mk_jk("rg_wily")]))
    V.append(run_case("rg_crazy 含顺子 +12 倍率", straight_h, [0, 1, 2, 3, 4],
                      [mk_jk("rg_crazy")]))
    V.append(run_case("rg_devious 含顺子 +100 筹码", straight_h, [0, 1, 2, 3, 4],
                      [mk_jk("rg_devious")]))
    V.append(run_case("rg_droll 含同花 +10 倍率", flush_h, [0, 1, 2, 3, 4],
                      [mk_jk("rg_droll")]))
    V.append(run_case("rg_crafty 含同花 +80 筹码", flush_h, [0, 1, 2, 3, 4],
                      [mk_jk("rg_crafty")]))
    V.append(run_case("rg_half ≤3 张 +20 倍率（cards_le:3）", junk5, [0, 1, 3],
                      [mk_jk("rg_half")]))
    V.append(run_case("rg_half 4 张不触发（cards_le:3 边界）", junk5, [0, 1, 3, 4],
                      [mk_jk("rg_half")]))
    V.append(run_case("rg_banner 每剩 1 弃 +30（discards_left=2）", junk5, [0, 1],
                      [mk_jk("rg_banner")], discards=2))
    V.append(run_case("rg_mystic_summit 弃牌用完 +15 倍率（discards_zero）",
                      junk5, [0, 1], [mk_jk("rg_mystic_summit")], discards=0))
    V.append(run_case("rg_misprint random 剥离后零贡献（下界口径）",
                      junk5, [0, 1], [mk_jk("rg_misprint")], no_random=True))
    V.append(run_case("rg_raised_fist held 最小点 ×2（held 5→+10 倍率）",
                      [C(6, 0), C(6, 1), C(5, 2), C(13, 3), C(2, 0)], [0, 1],
                      [mk_jk("rg_raised_fist")]))
    V.append(run_case("rg_chaos_the_clown 免费重掷不进分", junk5, [0, 1],
                      [mk_jk("rg_chaos_the_clown")]))
    V.append(run_case("rg_scary_face 人头每张 +30 筹码",
                      [C(11, 0), C(12, 1), C(5, 2), C(3, 3)], [0, 1, 2],
                      [mk_jk("rg_scary_face")]))
    V.append(run_case("rg_abstract 2 张小丑（含自身）+6 倍率", junk5, [0, 1],
                      [mk_jk("rg_abstract"), mk_jk("rg_joker")]))
    V.append(run_case("rg_delayed_gratification round_end 钱不进分", junk5, [0, 1],
                      [mk_jk("rg_delayed_gratification")], discards=3))
    V.append(run_case("rg_gros_michel +15 倍率", junk5, [0, 1],
                      [mk_jk("rg_gros_michel")]))
    V.append(run_case("rg_even_steven 偶数每张 +4 倍率",
                      [C(10, 0), C(8, 1), C(7, 2), C(3, 3)], [0, 1, 2, 3],
                      [mk_jk("rg_even_steven")]))
    V.append(run_case("rg_odd_todd 奇数每张 +31 筹码（A 记奇）",
                      [C(14, 0), C(9, 1), C(6, 2), C(4, 3)], [0, 1, 2, 3],
                      [mk_jk("rg_odd_todd")]))
    V.append(run_case("rg_scholar A 每张 +20 筹码 +4 倍率",
                      [C(14, 0), C(14, 1), C(5, 2), C(3, 3)], [0, 1, 2, 3],
                      [mk_jk("rg_scholar")]))
    V.append(run_case("rg_business_card chance 只进钱不进分",
                      [C(11, 0), C(12, 1), C(5, 2), C(3, 3)], [0, 1, 2],
                      [mk_jk("rg_business_card")]))
    V.append(run_case("rg_supernova 本局第 3 次对子 +3 倍率（含本手）",
                      pair_h, [0, 1], [mk_jk("rg_supernova")],
                      counts={"pair": 2}))
    V.append(run_case("rg_ride_the_bus g=3 无人头 → +3 倍率",
                      [C(10, 0), C(9, 1), C(2, 2), C(3, 3)], [0, 1, 2, 3],
                      [mk_jk("rg_ride_the_bus", [3])]))
    V.append(run_case("rg_ride_the_bus 本手出人头 → 清零不贡献",
                      [C(11, 0), C(9, 1), C(2, 2), C(3, 3)], [0, 1, 2, 3],
                      [mk_jk("rg_ride_the_bus", [3])]))
    V.append(run_case("rg_runner g=30 +30 筹码", straight_h, [0, 1, 2, 3, 4],
                      [mk_jk("rg_runner", [30])]))
    V.append(run_case("rg_ice_cream 100-5×8=60", junk5, [0, 1],
                      [mk_jk("rg_ice_cream", [-40])]))
    V.append(run_case("rg_ice_cream clamp 归零（-105 封底到 -100）", junk5, [0, 1],
                      [mk_jk("rg_ice_cream", [-105])]))
    V.append(run_case("rg_splash 不满 5 张也全计分", [C(11, 0), C(11, 1), C(7, 2)],
                      [0, 1, 2], [mk_jk("rg_splash")]))
    V.append(run_case("rg_blue_joker deckLeft=31 → 15 档 +30 筹码", junk5, [0, 1],
                      [mk_jk("rg_blue_joker")], deckLeft=31))
    V.append(run_case("rg_faceless round_end 门不进分", junk5, [0, 1],
                      [mk_jk("rg_faceless")]))
    V.append(run_case("rg_green_joker g=[2,-1] → +1 倍率", junk5, [0, 1],
                      [mk_jk("rg_green_joker", [2, -1])]))
    V.append(run_case("rg_green_joker g=[0,-3] clamp 归零", junk5, [0, 1],
                      [mk_jk("rg_green_joker", [0, -3])]))
    V.append(run_case("rg_to_do_list target 命中只进钱", pair_h, [0, 1],
                      [mk_jk("rg_to_do_list")],
                      cur_target={"handType": "pair", "rank": 6}))
    V.append(run_case("rg_cavendish ×3 倍率", junk5, [0, 1],
                      [mk_jk("rg_cavendish")]))
    V.append(run_case("rg_square_joker g=12（cards_eq:4 只管增长）", junk5, [0, 1],
                      [mk_jk("rg_square_joker", [12])]))
    V.append(run_case("rg_photograph 首个计分人头 ×2", flush_h, [0, 1, 2, 3, 4],
                      [mk_jk("rg_photograph")]))
    V.append(run_case("rg_photograph 首张非人头不触发",
                      [C(7, 0), C(12, 1), C(5, 2), C(3, 3)], [0, 1, 2, 3],
                      [mk_jk("rg_photograph")]))
    V.append(run_case("rg_reserved_parking chance on held 只进钱",
                      [C(11, 0), C(7, 1), C(5, 2), C(3, 3)], [0, 1],
                      [mk_jk("rg_reserved_parking")]))
    V.append(run_case("rg_mail_in_rebate target rank 弃牌才进钱", pair_h, [0, 1],
                      [mk_jk("rg_mail_in_rebate")],
                      cur_target={"handType": "flush", "rank": 6}))
    V.append(run_case("rg_juggler mod 不进分", junk5, [0, 1], [mk_jk("rg_juggler")]))
    V.append(run_case("rg_drunkard mod 不进分", junk5, [0, 1], [mk_jk("rg_drunkard")]))
    V.append(run_case("rg_golden_joker round_end 钱不进分", junk5, [0, 1],
                      [mk_jk("rg_golden_joker")]))
    V.append(run_case("rg_popcorn 20-4×2=12 倍率", junk5, [0, 1],
                      [mk_jk("rg_popcorn", [-8])]))
    V.append(run_case("rg_walkie_talkie 10/4 每张 +10 筹码 +4 倍率",
                      [C(10, 0), C(4, 1), C(5, 2), C(3, 3)], [0, 1, 2, 3],
                      [mk_jk("rg_walkie_talkie")]))
    V.append(run_case("rg_smiley_face 人头每张 +5 倍率",
                      [C(11, 0), C(13, 1), C(5, 2), C(3, 3)], [0, 1, 2, 3],
                      [mk_jk("rg_smiley_face")]))
    V.append(run_case("rg_hanging_chad 首张复跑 2 次（面值 ×3）",
                      [C(9, 0), C(7, 1), C(5, 2), C(3, 3)], [0, 1, 2, 3],
                      [mk_jk("rg_hanging_chad")]))
    V.append(run_case("rg_shoot_the_moon held 两张 Q +26 倍率",
                      [C(6, 0), C(6, 1), C(12, 2), C(12, 3)], [0, 1],
                      [mk_jk("rg_shoot_the_moon")]))

    # ---------- 二、触发顺序专项（≥10） ----------
    # 1) Hanging Chad × Scary Face：首张人头面值与 +30 各跑 3 遍
    V.append(run_case("顺序① 复跑含 card_scored 小丑（Chad+ScaryFace ×3）",
                      [C(11, 0), C(7, 1), C(5, 2), C(3, 3)], [0, 1, 2, 3],
                      [mk_jk("rg_hanging_chad"), mk_jk("rg_scary_face")]))
    # 2) Hanging Chad × Photograph：首张人头复跑时 face_first 照常匹配（×2 三次）
    V.append(run_case("顺序② 复跑 face_first 照常匹配（Chad+Photograph）",
                      [C(12, 0), C(7, 1), C(5, 2), C(3, 3)], [0, 1, 2, 3],
                      [mk_jk("rg_hanging_chad"), mk_jk("rg_photograph")]))
    # 3) Photograph 在 Cavendish 之前（card 段 xmult 先于 joker 段 xmult）
    V.append(run_case("顺序③ card 段 xmult 先于 joker 段 xmult",
                      [C(12, 0), C(7, 1), C(5, 2), C(3, 3)], [0, 1, 2, 3],
                      [mk_jk("rg_photograph"), mk_jk("rg_cavendish")]))
    # 4) 槽序冻结：joker 段内加法 mult 与 xmult 的先后影响结果（Jolly 先 × Cavendish 后）
    V.append(run_case("顺序④ joker 段槽序敏感（Jolly 先 Cavendish 后）",
                      pair_h, [0, 1],
                      [mk_jk("rg_jolly"), mk_jk("rg_cavendish")]))
    V.append(run_case("顺序④b 反序（Cavendish 先 Jolly 后，结果不同）",
                      pair_h, [0, 1],
                      [mk_jk("rg_cavendish"), mk_jk("rg_jolly")]))
    # 5) Splash + 三张不成型：全部计面值
    V.append(run_case("顺序⑤ Splash 全计分（含非牌型牌）",
                      [C(10, 0), C(10, 1), C(7, 2)], [0, 1, 2],
                      [mk_jk("rg_splash")]))
    # 6) 两对只计 4 张（kicker 不计面值不加 card_scored）
    V.append(run_case("顺序⑥ 两对 kicker 不计分",
                      [C(6, 0), C(6, 1), C(10, 2), C(10, 3), C(7, 0)], [0, 1, 2, 3, 4],
                      [mk_jk("rg_even_steven")]))
    # 7) Supernova：hand_type_plays 含本手（第 1 次打也有 +1）
    V.append(run_case("顺序⑦ Supernova 含本手第 1 次",
                      pair_h, [0, 1], [mk_jk("rg_supernova")], counts={}))
    # 8) growth 加法在 xmult 之前同槽完成（Ice Cream 筹码先于 Cavendish 乘）
    V.append(run_case("顺序⑧ growth 筹码先于 joker 段 xmult",
                      junk5, [0, 1],
                      [mk_jk("rg_ice_cream", [-40]), mk_jk("rg_cavendish")]))
    # 9) Banner hands_left：出牌先扣手（4 手剩 3 → 只按 2 计？hands 字段=4 → val=3）
    V.append(run_case("顺序⑨ hands_left 出牌先扣（hands=4 → 3 弃牌当量）",
                      junk5, [0, 1], [mk_jk("rg_banner")], hands=4))
    # 10) Raised Fist + Shoot the Moon 同为 held，槽序左→右
    V.append(run_case("顺序⑩ held 类按小丑槽序（Fist 先 Moon 后）",
                      [C(5, 0), C(12, 1), C(12, 2), C(9, 3)], [0, 3],
                      [mk_jk("rg_raised_fist"), mk_jk("rg_shoot_the_moon")]))
    # 11) A 低顺 + Crazy（A2345 判顺，A 计 11 筹码）
    V.append(run_case("顺序⑪ A 低顺判顺（Crazy +12 倍率）",
                      alow_h, [0, 1, 2, 3, 4], [mk_jk("rg_crazy")]))
    # 12) 多 joker 全家桶：static → hand_contains → card_scored → held 全链
    V.append(run_case("顺序⑫ 四段全家桶（joker+sly+scholar+moon）",
                      [C(14, 0), C(14, 1), C(12, 2), C(12, 3), C(2, 0)],
                      [0, 1, 4],
                      [mk_jk("rg_joker"), mk_jk("rg_sly"), mk_jk("rg_scholar"),
                       mk_jk("rg_shoot_the_moon")]))

    # ---------- 三、牌型判定全表（9 型 + 升级等级） ----------
    V.append(run_case("牌型·高牌（单张）", [C(13, 0), C(7, 1), C(5, 2)], [1],
                      [mk_jk("rg_joker")]))
    V.append(run_case("牌型·对子", pair_h, [0, 1]))
    V.append(run_case("牌型·两对", twopair_h, [0, 1, 2, 3]))
    V.append(run_case("牌型·三条", trips_h, [0, 1, 2]))
    V.append(run_case("牌型·顺子", straight_h, [0, 1, 2, 3, 4]))
    V.append(run_case("牌型·顺子 A 低顺", alow_h, [0, 1, 2, 3, 4]))
    V.append(run_case("牌型·同花", flush_h, [0, 1, 2, 3, 4]))
    V.append(run_case("牌型·葫芦", fullh_h, [0, 1, 2, 3, 4]))
    V.append(run_case("牌型·四条", quads_h, [0, 1, 2, 3, 4]))
    V.append(run_case("牌型·同花顺", sf_h, [0, 1, 2, 3, 4]))
    V.append(run_case("牌型·五条", [C(9, 0), C(9, 1), C(9, 2), C(9, 3), C(9, 0)],
                      [0, 1, 2, 3, 4]))
    V.append(run_case("牌型·同花葫芦", [C(9, 0), C(9, 0), C(9, 0), C(4, 0), C(4, 0)],
                      [0, 1, 2, 3, 4]))
    V.append(run_case("牌型·同花五条", [C(12, 0), C(12, 0), C(12, 0), C(12, 0), C(12, 0)],
                      [0, 1, 2, 3, 4]))
    lv = RC.hand_levels_initial()
    lv["pair"] = {"chips": 40, "mult": 5}          # 升 3 级 +2 倍率
    V.append(run_case("牌型·对子升级 L4（40×5）", pair_h, [0, 1],
                      [mk_jk("rg_joker")], levels=lv))
    V.append(run_case("牌型·10JQKA 大顺（A 作 14）",
                      [C(10, 0), C(11, 1), C(12, 2), C(13, 3), C(14, 0)],
                      [0, 1, 2, 3, 4]))

    # ---------- 四、P7-2 Boss 词条修正组（≥6 条，task 拍板口径） ----------
    # 生效组（score 向量：预览吃词条修正，want 与服务端 score_play 一致）
    V.append(run_case("Boss·Flint 基础筹码倍率减半（10×2→5×1）",
                      pair_h, [0, 1], None,
                      boss={"id": "the_flint", "name": "The Flint",
                            "desc": "", "effect": "flint", "param": {}}))
    lv3 = RC.hand_levels_initial()
    lv3["pair"] = {"chips": 30, "mult": 4}         # L3
    V.append(run_case("Boss·Arm 升级牌型本手降 1 级（30×4→20×3）",
                      pair_h, [0, 1], None, levels=lv3,
                      boss={"id": "the_arm", "name": "The Arm",
                            "desc": "", "effect": "arm", "param": {}}))
    V.append(run_case("Boss·Arm L1 不再降（基础档地板）",
                      pair_h, [0, 1], None,
                      boss={"id": "the_arm", "name": "The Arm",
                            "desc": "", "effect": "arm", "param": {}}))
    V.append(run_case("Boss·Wall 血量 4× 不碰本手分（与无词条同分）",
                      junk5, [0, 1], None,
                      boss={"id": "the_wall", "name": "The Wall",
                            "desc": "", "effect": "hp",
                            "param": {"hp_mult": 4}}))
    V.append(run_case("Boss·Tooth 扣钱不进本手分（钱在 play 结算，分不变）",
                      junk5, [0, 1], None,
                      boss={"id": "the_tooth", "name": "The Tooth",
                            "desc": "", "effect": "tooth", "param": {}}))
    V.append(run_case("Boss·Psychic 满 5 张可出（分照算）",
                      pair_h + [C(7, 0)], [0, 1, 2, 3, 4], None,
                      boss={"id": "the_psychic", "name": "The Psychic",
                            "desc": "", "effect": "psychic", "param": {}}))
    # 拒绝组（block 向量：rgBossBlocked 判定，want.blocked）
    boss_eye = {"id": "the_eye", "name": "The Eye", "desc": "",
                "effect": "eye", "param": {}}
    boss_mouth = {"id": "the_mouth", "name": "The Mouth", "desc": "",
                  "effect": "mouth", "param": {}}
    boss_psy = {"id": "the_psychic", "name": "The Psychic", "desc": "",
                "effect": "psychic", "param": {}}
    V.append(run_gate_case("Boss·Eye 重复对子空过 0 分",
                           pair_h, [0, 1], boss_eye, ["pair", "high_card"], "void"))
    V.append(run_gate_case("Boss·Eye 异型可出（两对未打过）",
                           twopair_h, [0, 1, 2, 3], boss_eye, ["pair"], "normal"))
    V.append(run_gate_case("Boss·Psychic 拒绝（只选 2 张）",
                           pair_h, [0, 1], boss_psy, [], "blocked"))
    V.append(run_gate_case("Boss·Mouth 已定对子，三条空过 0 分",
                           trips_h, [0, 1, 2], boss_mouth, ["pair"], "void"))
    V.append(run_gate_case("Boss·Mouth 同型可出",
                           pair_h, [0, 1], boss_mouth, ["pair"], "normal"))

    # ---------- 五、P7-1 标签后状态向量（≥2 条；轨道 +3 级改 handLevels） ----------
    V.append(run_tag_case("标签后·轨道把对子升到 L4（40×5）预览",
                          "orbital", "pair", pair_h, [0, 1]))
    V.append(run_tag_case("标签后·轨道把同花升到 L4（65×7）预览",
                          "orbital", "flush", flush_h, [0, 1, 2, 3, 4]))

    # ---------- 六、P7-3 星球升级后预览（≥2 条；真引擎 use_consumable 生成等级） ----------
    V.append(run_planet_case("星球后·水星对子 L2（25×3）预览",
                             "mercury", pair_h, [0, 1]))
    V.append(run_planet_case("星球后·冥王星高牌 L2（15×2）预览",
                             "pluto", junk5, [1]))
    V.append(run_planet_case("星球后·金星三条 L2（50×5）预览",
                             "venus", trips_h, [0, 1, 2]))
    V.append(run_planet_case("星球后·海王星同花顺 L2（140×12）预览",
                             "neptune", sf_h, [0, 1, 2, 3, 4]))

    # ---------- 七、P7-3 塔罗改牌后预览（≥2 条；真引擎改手牌再对拍） ----------
    V.append(run_tarot_case("塔罗后·太阳把 2 张转 ♥ 凑同花预览", "the_sun",
                            [C(5, 1), C(7, 1), C(9, 1), C(11, 2), C(13, 3)],
                            [3, 4], [0, 1, 2, 3, 4]))
    V.append(run_tarot_case("塔罗后·星星把 2 张转 ♦ 凑同花预览", "the_star",
                            [C(5, 3), C(7, 3), C(9, 3), C(11, 2), C(13, 1)],
                            [3, 4], [0, 1, 2, 3, 4]))
    V.append(run_tarot_case("塔罗后·力量 6→7 成对子预览", "strength",
                            [C(6, 0), C(6, 1), C(10, 2), C(3, 3), C(2, 0)],
                            [0, 1], [0, 1]))
    V.append(run_tarot_case("塔罗后·倒吊人销毁 2 张后对子预览", "the_hanged_man",
                            [C(3, 0), C(4, 1), C(7, 2), C(7, 3), C(9, 0),
                             C(10, 1), C(2, 2), C(5, 3)],
                            [0, 1], [0, 1]))

    # ---------- 八、P7-4 增强/版本/蜡封预览向量（≥10 条；含 Red 重触发、
    # Steel held、Glass ×2；概率类 Lucky/破碎只进 notes 不出分向量） ----------
    V.append(run_case("强化·Bonus 计分 +30 筹码",
                      [C(6, 0, enh="bonus"), C(6, 1), C(10, 2), C(3, 3)], [0, 1]))
    V.append(run_case("强化·Mult 计分 +4 倍率",
                      [C(6, 0, enh="mult"), C(6, 1), C(10, 2), C(3, 3)], [0, 1]))
    V.append(run_case("强化·Glass 计分 ×2 倍率",
                      [C(6, 0, enh="glass"), C(6, 1), C(10, 2), C(3, 3)], [0, 1]))
    V.append(run_case("强化·Steel 持有 ×1.5 倍率（不打出）",
                      [C(6, 0), C(6, 1), C(5, 2, enh="steel"), C(3, 3), C(2, 0)],
                      [0, 1]))
    V.append(run_case("强化·Stone +50 且不参与对子",
                      [C(6, 0), C(6, 1), C(4, 2, enh="stone"), C(3, 3), C(2, 0)],
                      [0, 1, 2]))
    V.append(run_case("强化·Stone 全石头=高牌 5+100",
                      [C(3, 0, enh="stone"), C(9, 1, enh="stone")], [0, 1]))
    V.append(run_case("强化·Wild 万能凑同花（♥♥♥♥+W）",
                      [C(5, 1), C(7, 1), C(9, 1), C(11, 1), C(2, 2, enh="wild")],
                      [0, 1, 2, 3, 4]))
    V.append(run_case("强化·Wild 全吃 ♠ 花色小丑",
                      [C(4, 0), C(5, 0), C(9, 0), C(11, 0), C(2, 1, enh="wild")],
                      [0, 1, 2, 3, 4], [mk_jk("rg_wrathful")]))
    V.append(run_case("强化·Red 蜡封重触发含 Scholar",
                      [C(14, 0, seal="red"), C(14, 1)], [0, 1],
                      [mk_jk("rg_scholar")]))
    V.append(run_case("强化·Red 蜡封 + Chad 首牌 4 次",
                      [C(6, 0, seal="red"), C(6, 1)], [0, 1],
                      [mk_jk("rg_hanging_chad")]))
    V.append(run_case("强化·Gold 蜡封只进钱不计分",
                      [C(6, 0, seal="gold"), C(6, 1)], [0, 1]))
    V.append(run_case("强化·Foil 小丑 +50 筹码", pair_h, [0, 1],
                      [mk_jk("rg_joker", ed="foil")]))
    V.append(run_case("强化·Holo 小丑 +10 倍率", pair_h, [0, 1],
                      [mk_jk("rg_joker", ed="holo")]))
    V.append(run_case("强化·Poly 小丑 ×1.5 先于自身效果", pair_h, [0, 1],
                      [mk_jk("rg_joker", ed="poly")]))
    V.append(run_case("强化·Negative 小丑不占槽且不计分", pair_h, [0, 1],
                      [mk_jk("rg_joker", ed="negative")]))
    V.append(run_case("强化·牌版本 Foil +50 筹码",
                      [C(6, 0, ed="foil"), C(6, 1), C(10, 2), C(3, 3)], [0, 1]))

    # ---------- 九、P7-5 幻灵后状态向量（4 张各 ≥1 条；真引擎 use_consumable） ----------
    V.append(run_spectral_case("幻灵后·献祭余牌高牌预览", "immolate",
                               [C(9, 0), C(7, 1), C(5, 2), C(3, 3), C(2, 0),
                                C(10, 1), C(6, 2), C(4, 3)], sel=[0]))
    V.append(run_spectral_case("幻灵后·印记全手同花（同花 L1）预览", "sigil",
                               [C(2, 0), C(4, 1), C(6, 2), C(8, 3), C(10, 0)],
                               sel=[0, 1, 2, 3, 4]))
    V.append(run_spectral_case("幻灵后·隐生四张 7 四条预览", "cryptid",
                               [C(7, 0), C(7, 1), C(3, 2)], use_cards=[0],
                               sel=[0, 1, 3, 4]))
    V.append(run_spectral_case("幻灵后·黑洞对子 L2（25×3）预览", "black_hole",
                               [C(6, 0), C(6, 1), C(10, 2), C(3, 3), C(2, 0)],
                               sel=[0, 1]))

    # ---------- 十、P8 八张新卡（每张 ≥1 条；成长计数/4 张判定/Mime 重触发） ----------
    V.append(run_case("P8·Bootstraps 每 $5 +2 倍率（$10 → +4）",
                      junk5, [0, 2], [mk_jk("rg_bootstraps")], money=10))
    V.append(run_case("P8·Flash Card 每重掷 +2 倍率（3 次 → +6）",
                      junk5, [0, 2], [mk_jk("rg_flash_card")], rerolls=3))
    V.append(run_case("P8·Glass Joker 碎 2 张 ×2.5 倍率",
                      pair_h, [0, 1], [mk_jk("rg_glass_joker")],
                      glass_broken=2))
    V.append(run_case("P8·Campfire 卖 1 张 ×1.5 倍率",
                      pair_h, [0, 1], [mk_jk("rg_campfire")], jokers_sold=1))
    V.append(run_case("P8·Four Fingers 4 张同花（非 5 张）成立",
                      [C(4, 1), C(7, 1), C(9, 1), C(11, 1), C(2, 0)],
                      [0, 1, 2, 3], [mk_jk("rg_four_fingers")]))
    V.append(run_case("P8·Four Fingers 4 张顺子成立",
                      [C(5, 0), C(6, 1), C(7, 2), C(8, 3), C(2, 0)],
                      [0, 1, 2, 3], [mk_jk("rg_four_fingers")]))
    V.append(run_case("P8·Four Fingers 4 张同花顺成立",
                      [C(5, 1), C(6, 1), C(7, 1), C(8, 1), C(2, 0)],
                      [0, 1, 2, 3], [mk_jk("rg_four_fingers")]))
    V.append(run_case("P8·The Tribe 同花 ×2 倍率",
                      flush_h, [0, 1, 2, 3, 4], [mk_jk("rg_the_tribe")]))
    V.append(run_case("P8·Baron 手中 2 张 K 逐张 ×1.5",
                      [C(6, 0), C(6, 1), C(13, 2), C(13, 3), C(2, 0)],
                      [0, 1], [mk_jk("rg_baron")]))
    V.append(run_case("P8·Mime 重触发 Shoot the Moon（2 Q 各两次）",
                      [C(6, 0), C(6, 1), C(12, 2), C(12, 3), C(2, 0)],
                      [0, 1],
                      [mk_jk("rg_shoot_the_moon"), mk_jk("rg_mime")]))
    V.append(run_case("P8·Mime 重触发 Baron（2 K → mult 9）",
                      [C(6, 0), C(6, 1), C(13, 2), C(13, 3), C(2, 0)],
                      [0, 1], [mk_jk("rg_baron"), mk_jk("rg_mime")]))
    V.append(run_case("P8·Mime 重触发 Steel（×1.5 两次）",
                      [C(6, 0), C(6, 1), C(5, 2, enh="steel"), C(3, 3),
                       C(2, 0)], [0, 1], [mk_jk("rg_mime")]))

    # ---------- 十一、P8 反制 Boss 削弱（Goad/Head/Plant，≥3 条） ----------
    boss_goad = {"id": "the_goad", "name": "The Goad", "desc": "",
                 "effect": "debuff_suit", "param": {"suit": 0}}
    boss_head = {"id": "the_head", "name": "The Head", "desc": "",
                 "effect": "debuff_suit", "param": {"suit": 1}}
    boss_plant = {"id": "the_plant", "name": "The Plant", "desc": "",
                  "effect": "debuff_face", "param": {"min_ante": 4}}
    spade_flush = [C(4, 0), C(5, 0), C(9, 0), C(11, 0), C(2, 0)]
    heart_flush2 = [C(4, 1), C(5, 1), C(9, 1), C(11, 1), C(2, 1)]
    V.append(run_case("P8·Goad ♠同花仍判同花但五张不计分",
                      spade_flush, [0, 1, 2, 3, 4], None, boss=boss_goad))
    V.append(run_case("P8·Goad 削弱牌不触发 card_scored（Wrathful 失效）",
                      spade_flush, [0, 1, 2, 3, 4],
                      [mk_jk("rg_wrathful")], boss=boss_goad))
    V.append(run_case("P8·Head ♥同花仍判同花但五张不计分",
                      heart_flush2, [0, 1, 2, 3, 4], None, boss=boss_head))
    V.append(run_case("P8·Head 非目标 ♠同花正常计分",
                      spade_flush, [0, 1, 2, 3, 4], None, boss=boss_head))
    V.append(run_case("P8·Plant 人头牌削弱（同花里非人头照常）",
                      [C(13, 1), C(12, 1), C(11, 1), C(4, 1), C(6, 1)],
                      [0, 1, 2, 3, 4], None, boss=boss_plant))

    # ---------- 十二、P9 九张新卡（每张 ≥1 条；含 Smeared 跨组同花 /
    # Shortcut 跳点顺子 / Flower Pot 四花色 / Erosion 销毁计数） ----------
    four_suit_2p = [C(7, 0), C(7, 1), C(3, 2), C(3, 3)]
    three_suit_2p = [C(7, 0), C(7, 1), C(3, 2), C(3, 0)]
    gap_straight = [C(2, 0), C(4, 1), C(6, 2), C(8, 3), C(10, 0)]
    alow_gap = [C(14, 0), C(3, 1), C(5, 2), C(7, 3), C(9, 0)]
    smear_hd = [C(4, 1), C(5, 3), C(9, 1), C(11, 3), C(2, 1)]   # ♥♦ 混色
    smear_sc = [C(4, 0), C(5, 2), C(9, 0), C(11, 2), C(2, 0)]   # ♠♣ 混色
    V.append(run_case("P9·Matador Boss 关 +8 倍率",
                      pair_h, [0, 1], [mk_jk("rg_matador")], blind_no=2))
    V.append(run_case("P9·Matador 非 Boss 关不触发",
                      pair_h, [0, 1], [mk_jk("rg_matador")]))
    V.append(run_case("P9·Erosion 已销毁 2 张 +8 倍率",
                      pair_h, [0, 1], [mk_jk("rg_erosion")], cards_removed=2))
    V.append(run_case("P9·Erosion 零销毁不触发",
                      pair_h, [0, 1], [mk_jk("rg_erosion")]))
    V.append(run_case("P9·Lucky Cat 已触发 2 次 ×1.5",
                      pair_h, [0, 1], [mk_jk("rg_lucky_cat")], lucky_hits=2))
    V.append(run_case("P9·Lucky Cat 零触发不乘",
                      pair_h, [0, 1], [mk_jk("rg_lucky_cat")]))
    V.append(run_case("P9·Stuntman +250 筹码（手牌 -2 不进分）",
                      pair_h, [0, 1], [mk_jk("rg_stuntman")]))
    V.append(run_case("P9·Flower Pot 四花色 ×3",
                      four_suit_2p, [0, 1, 2, 3], [mk_jk("rg_flower_pot")]))
    V.append(run_case("P9·Flower Pot 三花色不触发",
                      three_suit_2p, [0, 1, 2, 3], [mk_jk("rg_flower_pot")]))
    V.append(run_case("P9·Cloud 9 round_end 钱不进本手分",
                      pair_h, [0, 1], [mk_jk("rg_cloud_9")]))
    V.append(run_case("P9·Merry Andy mod 不进本手分",
                      pair_h, [0, 1], [mk_jk("rg_merry_andy")]))
    V.append(run_case("P9·Smeared ♥♦ 跨组同花",
                      smear_hd, [0, 1, 2, 3, 4], [mk_jk("rg_smeared")]))
    V.append(run_case("P9·Smeared 无卡对照不判同花",
                      smear_hd, [0, 1, 2, 3, 4]))
    V.append(run_case("P9·Smeared ♠♣ 跨组同花",
                      smear_sc, [0, 1, 2, 3, 4], [mk_jk("rg_smeared")]))
    V.append(run_case("P9·Shortcut 2-4-6-8-10 跳点顺子",
                      gap_straight, [0, 1, 2, 3, 4], [mk_jk("rg_shortcut")]))
    V.append(run_case("P9·Shortcut 无卡对照判高牌",
                      gap_straight, [0, 1, 2, 3, 4]))
    V.append(run_case("P9·Shortcut A-3-5-7-9 A 低跳点顺",
                      alow_gap, [0, 1, 2, 3, 4], [mk_jk("rg_shortcut")]))

    # ---------- 十三、P10a 八张补卡（每张 ≥1 条；含 Red Card 成长 /
    # Fortune Teller / Golden Ticket；造塔罗/造卡类向量证明本手分不受污染） ----------
    V.append(run_case("P10a·8 Ball 计分的 8 造塔罗（本手高牌 13 不变）",
                      [C(8, 0), C(3, 1), C(5, 2)], [0],
                      [mk_jk("rg_8_ball")]))
    V.append(run_case("P10a·Superposition 顺子 + 手中 A（造塔罗，260 不变）",
                      [C(14, 0), C(5, 1), C(6, 2), C(7, 3), C(8, 0),
                       C(9, 1), C(2, 2), C(3, 3)], [1, 2, 3, 4, 5],
                      [mk_jk("rg_superposition")]))
    V.append(run_case("P10a·Superposition 无 A 对照（260 不变，不造）",
                      [C(2, 0), C(5, 1), C(6, 2), C(7, 3), C(8, 0),
                       C(9, 1), C(3, 2), C(4, 3)], [1, 2, 3, 4, 5],
                      [mk_jk("rg_superposition")]))
    V.append(run_case("P10a·Hallucination 开包类不进本手分（对子 48）",
                      pair_h, [0, 1], [mk_jk("rg_hallucination")]))
    V.append(run_case("P10a·Red Card 跳过 3 个补充包 +9 倍率（264）",
                      pair_h, [0, 1], [mk_jk("rg_red_card")],
                      packs_skipped=3))
    V.append(run_case("P10a·Red Card 跳过 0 次对照（48）",
                      pair_h, [0, 1], [mk_jk("rg_red_card")]))
    V.append(run_case("P10a·Golden Ticket 金增强计分（分 48，+$4 到账）",
                      [C(7, 0, enh="gold"), C(7, 1)], [0, 1],
                      [mk_jk("rg_golden_ticket")], money=10))
    V.append(run_case("P10a·Golden Ticket 非金增强对照（分 48，不给钱）",
                      pair_h, [0, 1], [mk_jk("rg_golden_ticket")], money=10))
    V.append(run_case("P10a·Riff-Raff 选盲注造卡类不进本手分（对子 48）",
                      pair_h, [0, 1], [mk_jk("rg_riff_raff")]))
    V.append(run_case("P10a·Fortune Teller 用过 2 张塔罗 +2 倍率（96）",
                      pair_h, [0, 1], [mk_jk("rg_fortune_teller")],
                      tarots_used=2))
    V.append(run_case("P10a·Fortune Teller 未用塔罗对照（48）",
                      pair_h, [0, 1], [mk_jk("rg_fortune_teller")]))
    V.append(run_case("P10a·Cartomancer 选盲注造塔罗类不进本手分（对子 48）",
                      pair_h, [0, 1], [mk_jk("rg_cartomancer")]))

    # ---------- 十四、P10b 八张补卡（每张 ≥1 条；含 Blackboard held /
    # Hack 重触发 / Oops 概率（期望口径不进分）/ Pareidolia face 加成） ----------
    black_hand = [C(7, 0), C(7, 2), C(9, 0), C(10, 2), C(2, 0)]
    black_heart = [C(7, 0), C(7, 2), C(9, 0), C(10, 2), C(2, 1)]
    V.append(run_case("P10b·Blackboard 手中全 ♠♣ ×3（对子 144）",
                      black_hand, [0, 1], [mk_jk("rg_blackboard")]))
    V.append(run_case("P10b·Blackboard 手中含 ♥ 不触发（对子 48）",
                      black_heart, [0, 1], [mk_jk("rg_blackboard")]))
    V.append(run_case("P10b·Blackboard 手中 Wild 算任意花色（144）",
                      [C(7, 0), C(7, 2), C(9, 0), C(10, 2),
                       C(2, 3, enh="wild")], [0, 1], [mk_jk("rg_blackboard")]))
    V.append(run_case("P10b·Blackboard 手中 Stone 无花色不计（144）",
                      [C(7, 0), C(7, 2), C(9, 0), C(10, 2),
                       C(2, 3, enh="stone")], [0, 1], [mk_jk("rg_blackboard")]))
    hack_straight = [C(2, 0), C(3, 1), C(4, 2), C(5, 3), C(6, 0)]
    V.append(run_case("P10b·Hack 重触发 2/3/4/5 各一次（顺子 256）",
                      hack_straight, [0, 1, 2, 3, 4], [mk_jk("rg_hack")]))
    V.append(run_case("P10b·Hack 无 2-5 对照（7-J 顺子 296）",
                      [C(7, 0), C(8, 1), C(9, 2), C(10, 3), C(11, 0)],
                      [0, 1, 2, 3, 4], [mk_jk("rg_hack")]))
    V.append(run_case("P10b·Hack + Chad 首张 2 复跑 4 次（272）",
                      hack_straight, [0, 1, 2, 3, 4],
                      [mk_jk("rg_hanging_chad"), mk_jk("rg_hack")]))
    V.append(run_case("P10b·Oops 概率翻倍不进本手分（Business Card 对子 44）",
                      pair_h, [0, 1],
                      [mk_jk("rg_oops_all_6s"), mk_jk("rg_business_card")]))
    V.append(run_case("P10b·Oops 下玻璃仍 ×2 定值（对子 96）",
                      [C(7, 0, enh="glass"), C(7, 1)], [0, 1],
                      [mk_jk("rg_oops_all_6s")]))
    V.append(run_case("P10b·Pareidolia 让 Scary Face 对所有牌生效（168）",
                      [C(7, 0), C(7, 1), C(3, 2), C(5, 3), C(9, 0)], [0, 1],
                      [mk_jk("rg_pareidolia"), mk_jk("rg_scary_face")]))
    V.append(run_case("P10b·Pareidolia 无卡对照 Scary Face 不触发（48）",
                      [C(7, 0), C(7, 1), C(3, 2), C(5, 3), C(9, 0)], [0, 1],
                      [mk_jk("rg_scary_face")]))
    V.append(run_case("P10b·Pareidolia 让 Smiley Face 对所有人头 +5（288）",
                      [C(7, 0), C(7, 1), C(3, 2), C(5, 3), C(9, 0)], [0, 1],
                      [mk_jk("rg_pareidolia"), mk_jk("rg_smiley_face")]))
    V.append(run_case("P10b·Pareidolia 让 Photograph 首张非人头也 ×2（96）",
                      [C(7, 0), C(7, 1), C(3, 2), C(5, 3), C(9, 0)], [0, 1],
                      [mk_jk("rg_pareidolia"), mk_jk("rg_photograph")]))
    V.append(run_case("P10b·Pareidolia 让 Ride the Bus 每手清零（48）",
                      [C(7, 0), C(7, 1), C(3, 2), C(5, 3), C(9, 0)], [0, 1],
                      [mk_jk("rg_ride_the_bus", [3]), mk_jk("rg_pareidolia")]))
    V.append(run_case("P10b·Space Joker 本手分不提前升（对子 44）",
                      pair_h, [0, 1], [mk_jk("rg_space_joker")]))
    V.append(run_space_case("P10b·Space Joker 命中升级后预览（对子 L2 111）",
                            pair_h, [0, 1]))
    V.append(run_case("P10b·Troubadour mod 不进本手分（对子 44）",
                      pair_h, [0, 1], [mk_jk("rg_troubadour")]))
    V.append(run_case("P10b·Seeing Double 打出含 ♣ ×2（对子 96）",
                      [C(7, 2), C(7, 1)], [0, 1],
                      [mk_jk("rg_seeing_double")]))
    V.append(run_case("P10b·Seeing Double 无 ♣ 对照（48）",
                      [C(7, 0), C(7, 1)], [0, 1],
                      [mk_jk("rg_seeing_double")]))
    V.append(run_case("P10b·Seeing Double Wild 算 ♣（96）",
                      [C(7, 0, enh="wild"), C(7, 1)], [0, 1],
                      [mk_jk("rg_seeing_double")]))
    V.append(run_case("P10b·Constellation 用 3 张星球 ×1.3（57）",
                      pair_h, [0, 1], [mk_jk("rg_constellation")],
                      planets_used=3))
    V.append(run_case("P10b·Constellation 未用星球对照（44）",
                      pair_h, [0, 1], [mk_jk("rg_constellation")]))
    V.append(run_case("P10b·Constellation 用 10 张星球 ×2（88）",
                      pair_h, [0, 1], [mk_jk("rg_constellation")],
                      planets_used=10))

    with open(OUT, "w", encoding="utf-8") as f:
        json.dump({"meta": {
            "source": "tools/gen_vectors.py（rogue_core.score_play 黄金值，P6-1 G7）",
            "contract": "hands=出牌前手数（算分先扣1）；handTypeCounts 不含本手（算分先+1）；"
                        "rg_misprint 向量按 no_random 下界口径，预览 notes 标区间；"
                        "P7-2：boss 向量带 boss/blindTypes 字段，want.blocked=true 的走 "
                        "rgBossBlocked 对拍（入口拒绝），其余照常对拍 rgPreview 分数；"
                        "P7-1：tagState 向量由真引擎 skip_blind 抽到轨道标签后生成，"
                        "handLevels 带 +30/+3 升级值，预览照常对拍；"
                        "P7-3：consumableState 向量由真引擎 use_consumable 生成——"
                        "星球组把升级后的 handLevels 喂预览，塔罗组把改后的手牌喂预览；"
                        "P7-5：幻灵组同样由真引擎生成（献祭余牌 / 印记同花 / 隐生复制 / "
                        "黑洞全牌型 L2），预览照常对拍；"
                        "P8：新卡组带 rerolls/glassBroken/jokersSold 会话计数，"
                        "Four Fingers 4 张判定、Baron/Mime held、Goad/Head/Plant "
                        "削弱向量均由 rogue_core.score_play 生成；want.bp 为终态"
                        "分数级乘区基点（初始 10000），score = chips×mult×bp//10000；"
                        "P9：新卡组带 blindNo/cardsRemoved/luckyTriggers 状态，"
                        "Smeared 跨组同花 / Shortcut 跳点顺子 / Flower Pot 四花色 / "
                        "Erosion 销毁计数均由 rogue_core.score_play 生成；"
                        "P10a：新卡组带 packsSkipped/tarotsUsed 状态，"
                        "Red Card 成长 / Fortune Teller / Golden Ticket 与造塔罗、"
                        "选盲注造卡类向量均由 rogue_core.score_play 生成；"
                        "P10b：新卡组带 planetsUsed 状态，Blackboard 手中花色门 / "
                        "Hack card_match 重触发 / Pareidolia 全局人头 / "
                        "Seeing Double 含 ♣ / Constellation 星球成长均由 "
                        "rogue_core.score_play 生成；Oops 概率类只进 notes 不进分、"
                        "Space Joker 升级在算分后（spaceState 带升级后的 handLevels）",
            "count": len(V)}, "vectors": V}, f, ensure_ascii=False, indent=1)
    print("preview_vectors.json: %d vectors -> %s" % (len(V), OUT))


if __name__ == "__main__":
    main()
