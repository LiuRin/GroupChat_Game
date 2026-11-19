# -*- coding: utf-8 -*-
"""tools/deck_sim.py -- 「肉鸽牌局」离线 Monte Carlo（P1-3 / P1-4 数值标定）

只 import gq.games.rogue_core + 标准库 + json（零其他依赖、零 I/O 写盘，
结果只打印）。复用引擎纯函数跑完整会话，玩家是贪心策略 bot：

  出牌：手牌全部 1–5 张组合先过「廉价估计分」（quick：牌型基础 + 计分牌
        面值 + 小丑 static/hand_contains/scaler/growth/card_scored/held 的
        无 breakdown 近似），剪到 top10 再用引擎 score_play 精确分定胜手；
  弃牌：最佳手精确分 < ⌈剩余需求 ÷ 剩余手数⌉（跟不上一关节奏）时弃掉
        权重最低的非最佳组合牌（保留最佳组合，弃至多 5 张）；
  商店：钱 > 2×件价格才考虑买；件强度 = 「装上后当前手 top5 组合的精确
        最高分提升」+ 经济类小丑的折算强度（$1/关 ≈ 8 强度，mod 类给固定
        加成）；小丑与升级牌型同台比价，买强度最大者；钱充裕（付完重掷
        还剩 ≥$10）且店里没有强度 ≥30 的件才重掷（每店至多 6 次）。

用法：
  python tools/deck_sim.py --runs 1000     # 默认 1000 局
  python tools/deck_sim.py --quick         # 同 1000 局（质量门 G4 口径）
  python tools/deck_sim.py --full          # 10000 局
  python tools/deck_sim.py --mult 0.9     # P1-4 标定：临时覆盖 BLIND_MULT

输出六类指标：三章通过率 / 小丑选取率 / 单手伤害分布(分 Ante) / 单关收入
/ 局时长与破产率 / 最强 build。末行 CALIB 是 P1-4 迭代记录行（抄进
ROGUE-PLAN 附录 C 用）。
"""
import argparse
import json
import os
import sys
import time
from collections import Counter
from itertools import combinations

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from gq.games import rogue_core as RC  # noqa: E402

# ---------- 贪心 bot 调参（拍脑袋档，来源见附录 C 迭代记录） ----------
TOP_EXACT = 10          # 廉价估计剪枝后精确算分组合数
TOP_KEEP = 40           # 弃牌权重累计参考的组合数
WANT_STRENGTH = 30.0    # 店里最强件低于此强度才考虑重掷
REROLL_RESERVE = 10     # 付完重掷价后至少剩这么多钱才重掷
REROLL_CAP = 6          # 每店重掷次数上限
MONEY_WEIGHT = 8.0      # $1/关 收入折算强度
MOD_BONUS = {"hand_size": 35.0, "discards": 30.0}
FIXED_BONUS = {"free_rerolls": 10.0}
MAX_BLINDS = 40         # 单局盲注安全上限（无尽层 ×2.5 必死，兜底防挂死）

_CV = {r: RC.chip_value(r) for r in range(2, 15)}


def load_jcfg():
    p = os.path.join(ROOT, "data", "rogue_jokers.json")
    with open(p, encoding="utf-8") as f:
        raw = json.load(f)
    rows = raw["jokers"] if isinstance(raw, dict) and "jokers" in raw else raw
    return {r["id"]: r for r in rows if isinstance(r, dict) and r.get("id")}


def load_bcfg():
    """读 data/rogue_bosses.json（P7-2 Boss 词条，{meta, bosses:[...]}）→
    {id: def}。与 rogue.py 同纪律：import 期读一次，坏文件回落空表（引擎
    无池 = 无 Boss）。--noboss 可关（对照「词条落地前」口径）。"""
    path = os.path.join(ROOT, "data", "rogue_bosses.json")
    try:
        with open(path, encoding="utf-8") as f:
            raw = json.load(f)
        rows = raw["bosses"] if isinstance(raw, dict) and "bosses" in raw else raw
        return {r["id"]: r for r in rows if isinstance(r, dict) and r.get("id")}
    except (ValueError, OSError, KeyError):
        return {}


# ---------- 廉价估计分（无 breakdown 近似，只用于组合剪枝排序） ----------

def _splash(sess, jcfg):
    for j in sess["jokers"]:
        d = jcfg.get(j["id"])
        if d and d.get("score_all"):
            return True
    return False


def _quick_score(sess, jcfg, hand, idxs, splash):
    played = [hand[i] for i in idxs]
    htype, sidx = RC.hand_type(played)
    lvl = sess["handLevels"][htype]
    chips = lvl["chips"]
    mult = lvl["mult"]
    order = range(len(played)) if splash else sorted(sidx)
    for i in order:
        chips += _CV[played[i]["r"]]
    order = list(order)
    first_face = None
    for i in order:
        if 11 <= played[i]["r"] <= 13:
            first_face = i
            break
    has_face = first_face is not None

    def card_ev(i):
        """第 i 张计分牌的面值 + card_scored 小丑贡献（近似，xmult 连乘）。"""
        c = _CV[played[i]["r"]]
        m = 0.0
        x = 1.0
        for jk in sess["jokers"]:
            d = jcfg.get(jk["id"]) or {}
            if d.get("trigger") != "card_scored":
                continue
            cond = d.get("cond")
            if cond == "face_first":
                if i != first_face:
                    continue
            elif not RC.card_match(played[i], cond):
                continue
            for op in d.get("ops") or ():
                if op[0] == "chips":
                    c += op[1]
                elif op[0] == "mult":
                    m += op[1]
                elif op[0] == "xmult":
                    x *= op[1]
        return c, m, x

    rt = None
    for jk in sess["jokers"]:
        d = jcfg.get(jk["id"]) or {}
        if d.get("retrigger"):
            rt = d["retrigger"]
    if rt and order:
        i0 = order[0] if rt.get("on", "first_scored") == "first_scored" else first_face
        if i0 is not None:
            t = rt.get("times", 1)
            c, m, x = card_ev(i0)
            chips += c * t
            mult = (mult + m * t) * (x ** t)
    for i in order:
        c, m, x = card_ev(i)
        chips += c
        mult = (mult + m) * x

    def apply(ops, f=1):
        nonlocal chips, mult
        for op in ops or ():
            k = op[0]
            if k == "chips":
                chips += op[1] * f
            elif k == "mult":
                mult += op[1] * f
            elif k == "xmult":
                mult *= op[1]

    pset = set(idxs)
    held = [hand[i] for i in range(len(hand)) if i not in pset]
    for jk in sess["jokers"]:
        d = jcfg.get(jk["id"]) or {}
        trig = d.get("trigger")
        if trig == "static":
            cond = d.get("cond")
            ok = True
            if cond == "discards_zero":
                ok = sess["discards"] == 0
            elif cond is not None:
                if cond.startswith("cards_le:"):
                    ok = len(played) <= int(cond.split(":", 1)[1])
                else:
                    ok = RC.contains(played, cond)
            if ok:
                apply(d.get("ops"))
        elif trig == "hand_contains":
            if RC.contains(played, d.get("cond")):
                apply(d.get("ops"))
        elif trig == "scaler":
            key = d.get("key")
            if key == "hands_left":
                v = sess["hands"] - 1        # 近似：真实结算先扣手数
            elif key == "discards_left":
                v = sess["discards"]
            elif key == "money":
                v = sess["money"]
            elif key == "joker_count":
                v = len(sess["jokers"])
            elif key == "deck_left":
                v = len(sess["deck"])
            elif key == "hand_type_plays":
                v = sess["handTypeCounts"].get(htype, 0) + 1
            else:
                v = 0
            if d.get("cond") == "discards_zero":
                if v == 0:
                    apply(d.get("ops"))
            else:
                f = max(v, 0) // d.get("div", 1)
                if f:
                    apply(d.get("ops"), f)
        g = d.get("growth")
        if g:
            resets = any(it.get("reset_on") == "face_scored" for it in g)
            if not (resets and has_face):
                gv = RC._growth_contrib(jk, d)
                if gv:
                    if gv[0] == "chips":
                        chips += gv[1]
                    else:
                        mult += gv[1]
        rnd = d.get("random")
        if rnd:
            mult += (rnd.get("lo", 0) + rnd.get("hi", 0)) / 2.0
        if d.get("trigger") == "held_card":
            cond = d.get("cond")
            for c in held:
                if RC.card_match(c, cond):
                    apply(d.get("ops"))
        if "held_lowest_mult" in d and held:
            mi = min(range(len(held)), key=lambda i: (held[i]["r"], i))
            mult += d["held_lowest_mult"] * held[mi]["r"]
    return chips * mult


def _all_combos(n):
    out = []
    for k in range(1, min(5, n) + 1):
        out.extend(combinations(range(n), k))
    return out


def plan_hand(sess, jcfg):
    """返回 (best_exact, best_idxs, est)：est 为 [(quick分, idxs)...] 降序。"""
    hand = sess["hand"]
    splash = _splash(sess, jcfg)
    est = [(_quick_score(sess, jcfg, hand, idxs, splash), idxs)
           for idxs in _all_combos(len(hand))]
    est.sort(key=lambda t: -t[0])
    m0 = sess["money"]
    best_sc, best_ix = -1, None
    for _, idxs in est[:TOP_EXACT]:
        sc = RC.score_play(sess, jcfg, [hand[i] for i in idxs], set(idxs))[0]
        if sc > best_sc:
            best_sc, best_ix = sc, idxs
    sess["money"] = m0          # score_play 的 chance 会进钱，投机结算要还原
    return best_sc, best_ix, est


def discard_candidates(sess, est):
    """弃掉权重最低的非最佳组合牌（保留最佳组合，至多 5 张）。"""
    hand_n = len(sess["hand"])
    w = [0.0] * hand_n
    for q, idxs in est[:TOP_KEEP]:
        q = max(q, 0.0)
        for i in idxs:
            w[i] += q
    keep = set(est[0][1])
    cand = [i for i in range(hand_n) if i not in keep]
    cand.sort(key=lambda i: w[i])
    k = min(5, sess["discards"], len(cand))
    return cand[:k] if k > 0 else None


# ---------- 商店：快速强度评估 + 贪心购买 ----------

def _money_rate(jdef):
    """经济类小丑的 $/关 折算（粗估，供强度合成）。"""
    r = 0.0
    cond = jdef.get("cond")
    gate = 1.0 if cond is None else 0.3      # 有门槛的钱打折
    if jdef.get("trigger") == "round_end":
        for op in jdef.get("ops") or ():
            if op[0] == "money":
                n = op[1]
                if jdef.get("per") == "discards":
                    n *= 2.5                  # 平均每关剩 2–3 次弃牌
                r += n * gate
    ch = jdef.get("chance")
    if ch:
        per = ch.get("money", 0) / float(ch.get("denom", 1))
        r += per * (5.0 if ch.get("on") == "card_scored" else 2.0)
    if jdef.get("target"):
        r += jdef["target"].get("money", 0) * 0.4
    return r


def _mod_bonus(jdef):
    b = 0.0
    m = jdef.get("mod") or {}
    for k, v in m.items():
        b += MOD_BONUS.get(k, 0.0) * v
    b += FIXED_BONUS.get("free_rerolls", 0.0) * jdef.get("free_rerolls", 0)
    return b


def _spec_best(sess, jcfg, combos):
    """对给定组合逐个精确算分取最大（score_play 的 chance 进钱要还原）。"""
    m0 = sess["money"]
    best = 0
    for idxs in combos:
        sc = RC.score_play(sess, jcfg, [sess["hand"][i] for i in idxs],
                           set(idxs))[0]
        if sc > best:
            best = sc
    sess["money"] = m0
    return best


def shop_phase(sess, jcfg, st):
    """买/重掷决策循环，最后 cashout。返回本店买入的小丑 id 列表。"""
    bought = []
    rerolls = 0
    while True:
        sv = RC.shop_view(sess, jcfg)
        if sv is None:
            break
        # 每次动作后重估当前手 top5（买入会改变算分）
        _, best_ix, est = plan_hand(sess, jcfg)
        top5 = [idxs for _, idxs in est[:5]]
        base = _spec_best(sess, jcfg, top5)
        best_type = RC.hand_type([sess["hand"][i] for i in best_ix])[0]
        played_type = max(sess["handTypeCounts"],
                          key=sess["handTypeCounts"].get) \
            if sess["handTypeCounts"] else best_type
        money = sess["money"]
        slots_full = len(sess["jokers"]) >= RC.effective_joker_slots(sess)
        best = None      # (strength, cost, action, arg)
        for j in sv["jokers"]:
            d = jcfg.get(j["id"]) or {}
            price = d.get("cost", 0)
            if slots_full or not (money > 2 * price):
                continue
            sess["jokers"].append({"uid": -1, "id": j["id"],
                                   "g": [0] * len(d.get("growth") or [])})
            s = _spec_best(sess, jcfg, top5) - base
            sess["jokers"].pop()
            s += _money_rate(d) * MONEY_WEIGHT + _mod_bonus(d)
            if best is None or s > best[0]:
                best = (s, price, "buy", j["id"])
        if not slots_full:
            for t in {best_type, played_type}:
                cost = sv["upgradeCost"][t]
                if not (money > 2 * cost):
                    continue
                lvl = sess["handLevels"][t]
                old = (lvl["chips"], lvl["mult"])
                lvl["chips"] += RC.UPGRADE_CHIPS
                lvl["mult"] += RC.UPGRADE_MULT
                s = _spec_best(sess, jcfg, top5) - base
                lvl["chips"], lvl["mult"] = old
                if best is None or s > best[0]:
                    best = (s, cost, "upgrade", t)
        if best and best[0] > 0:
            RC.shop_action(sess, jcfg, best[2], best[3])
            if best[2] == "buy":
                bought.append(best[3])
                st["buys"][best[3]] += 1
            continue
        # 重掷：店里没有值得买的件且钱充裕
        if not slots_full and (best is None or best[0] < WANT_STRENGTH):
            if sess["freeRerolls"] > 0:
                RC.shop_action(sess, jcfg, "reroll")
                rerolls += 1
                continue
            rc = sess["rerollCost"]
            if (money >= rc and money - rc >= REROLL_RESERVE
                    and rerolls < REROLL_CAP):
                RC.shop_action(sess, jcfg, "reroll")
                rerolls += 1
                continue
        break
    return bought


# ---------- 单局 ----------

def run_one(seed, jcfg, cc=None, kcfg=None):
    """cc = 危机合约选择 {debuffs,buffs,specialty}（CC2，2026-11-18 加参）：
    传入即开局定格（组合合法性由调用方 cc_check 把关）；缺省 None = 没打合约
    零漂移。kcfg = data/rogue_cc.json 整包；同时挂消耗品池（开局补给/货架语义
    完整）。CC 特有的提现行（ccBoss/ccAnte/ccTypeReward）已含在 lastGain.total，
    income 口径自动涵盖，无需特殊处理。"""
    sess = RC.new_session(seed, "sim", jcfg,
                          bcfg=None if _NOBOSS else _BCFG,
                          ccfg=_CCFG if (cc or _SIM_LOAD_CONS) else None,
                          kcfg=kcfg, cc=cc)
    st = {
        "buys": Counter(),
        "hands": 0,
        "damage": {1: [], 2: [], 3: [], 4: []},
        "income": 0,
        "blinds": 0,
        "score": 0,
        "crisis": False,
        "m_blind0": sess["money"],   # 过关前 money 快照（income 口径见下）
    }
    last_clear_hands = None
    while not sess["over"] and sess["blindIndex"] <= MAX_BLINDS:
        if sess["phase"] == "blind":
            best, best_ix, est = plan_hand(sess, jcfg)
            need = sess["blindReq"] - sess["roundScore"]
            pace = -(-need // max(sess["hands"], 1))
            if best < pace and sess["discards"] > 0:
                cand = discard_candidates(sess, est)
                if cand:
                    RC.discard_cards(sess, jcfg, cand)
                    continue
            # P7-2 Boss 词条（Eye/Mouth/Psychic）会在 play 入口拒绝非法出牌：
            # 按估计分从高到低逐候选回退，全被拒则弃牌续命，弃牌也没了就判负
            # （如 Mouth 锁死一个后续凑不出的牌型——避免死循环）。
            r = None
            for _, idxs in est:
                try:
                    r = RC.play_hand(sess, jcfg, list(idxs))
                    break
                except ValueError:
                    continue
            if r is None:
                cand = discard_candidates(sess, est)
                if cand and sess["discards"] > 0:
                    RC.discard_cards(sess, jcfg, cand)
                    continue
                break
            st["hands"] += 1
            st["score"] += r["score"]
            st["damage"].get(sess["ante"], st["damage"][4]).append(r["score"])
            if r["blindCleared"]:
                last_clear_hands = sess["hands"]
        elif sess["phase"] == "shop":
            # 2026-11-14 经济流重构（P6.5）：过关即入账——_settle_blind 在
            # play_hand 清关时就把钱进账，shop.cashout 只推进不发钱（兼容
            # 别名）→ 旧「cashout 前后 money 增量」恒 0（income=$0 的根因）。
            # 新口径：单关收入 = 进店时 money − 过关前 money 快照（盲注
            # 开局时记；含本关 chance/target 小丑入账 + round_end + 过关奖
            # 励 + 剩手 + 利息，与真实玩家每关到手金额同口径）。
            st["income"] += sess["money"] - st["m_blind0"]
            st["blinds"] += 1
            # crisis 判定同步：旧口径测的是「过关前」的钱（重构前 payout 在
            # cashout 才发，进店时还没到账）→ 新管线减去本次入账 lastGain
            # 还原同一口径，否则 payout 垫底后该指标恒 0 失效。
            pre_payout = sess["money"] - \
                (sess.get("lastGain") or {}).get("total", 0)
            if (pre_payout < sess["rerollCost"]
                    and last_clear_hands == 0):
                st["crisis"] = True      # 钱 < 重掷价 + 上一关 0 手余量险胜
            shop_phase(sess, jcfg, st)
            RC.shop_action(sess, jcfg, "cashout")
            st["m_blind0"] = sess["money"]   # 下一关的过关前 money 快照
        else:
            break
    depth = sess["depth"]
    st["depth"] = depth
    st["clear"] = (depth >= 4, depth >= 7, depth >= 10)
    st["reach"] = (depth >= 3, depth >= 6, depth >= 9)
    st["final_jokers"] = [j["id"] for j in sess["jokers"]]
    return st


# ---------- 汇总与报告 ----------

def _pctl(sorted_xs, p):
    if not sorted_xs:
        return 0
    i = min(len(sorted_xs) - 1, int(round(p * (len(sorted_xs) - 1))))
    return sorted_xs[i]


def aggregate(runs, elapsed, mult):
    n = len(runs)
    clear = [sum(1 for r in runs if r["clear"][i]) / float(n) * 100
             for i in range(3)]
    reach = [sum(1 for r in runs if r["reach"][i]) / float(n) * 100
             for i in range(3)]
    buys = Counter()
    for r in runs:
        buys.update(r["buys"])
    total_buys = sum(buys.values())
    jk_count = len(_JCFG)
    mean_buys = total_buys / float(jk_count) if jk_count else 0.0
    max_buys = max(buys.values()) if buys else 0
    sel_ratio = (max_buys / mean_buys) if mean_buys else 0.0
    dmg = {}
    for a in (1, 2, 3, 4):
        xs = sorted(v for r in runs for v in r["damage"][a])
        if xs:
            dmg[a] = (_pctl(xs, 0.5), _pctl(xs, 0.9), xs[-1], len(xs))
    income_mean = sum(r["income"] for r in runs) / \
        float(max(1, sum(r["blinds"] for r in runs)))
    hands_mean = sum(r["hands"] for r in runs) / float(n)
    mins_mean = hands_mean * 20.0 / 60.0
    mins_list = sorted(r["hands"] * 20.0 / 60.0 for r in runs)
    mins_med = _pctl(mins_list, 0.5)
    crisis = sum(1 for r in runs if r["crisis"]) / float(n) * 100
    depth_mean = sum(r["depth"] for r in runs) / float(n)
    top = sorted(runs, key=lambda r: (r["depth"], r["score"]), reverse=True)[:3]

    print("=" * 64)
    print("deck_sim 肉鸽牌局 Monte Carlo | runs=%d | BLIND_MULT=%.3f | 耗时 %.1fs"
          % (n, mult, elapsed))
    print("-" * 64)
    print("1) 三章通过率（打到关尾=通关该章）:")
    print("   章1 %.1f%% (目标85)  章2 %.1f%% (目标55)  章3 %.1f%% (目标30)"
          % (clear[0], clear[1], clear[2]))
    print("   （到达章末 Boss 含败北: %.1f%% / %.1f%% / %.1f%%）"
          % (reach[0], reach[1], reach[2]))
    print("   平均深度 %.2f 关" % depth_mean)
    print("2) 小丑选取率: 总买入 %d 次 | 最高/均值 = %.2f (目标 <2)"
          % (total_buys, sel_ratio))
    for jid, c in buys.most_common(8):
        print("   %-24s %4d  %5.1f%%" % (jid, c, c * 100.0 / max(1, total_buys)))
    print("   零买入 %d 张 / %d" % (jk_count - len(buys), jk_count))
    print("3) 单手伤害分布 (中位 / P90 / max, 样本数):")
    for a in (1, 2, 3, 4):
        if a in dmg:
            md, p9, mx, cnt = dmg[a]
            req = [RC.blind_req(a, b) for b in (0, 1, 2)]
            print("   Ante%d%s: %7d / %7d / %8d  (n=%d, blindReq %s)"
                  % (a, "+" if a == 4 else " ", md, p9, mx, cnt,
                     "/".join(str(x) for x in req)))
    warn = "预警!" if income_mean > 25 else "OK"
    print("4) 平均单关收入 $%.2f （红队监控线 $25 → %s）" % (income_mean, warn))
    print("5) 平均一局时长 %.1f 分钟 (中位 %.1f; 每手 20s, 平均 %.1f 手/局)"
          % (mins_mean, mins_med, hands_mean))
    print("   破产率 %.1f%% （商店时 钱<重掷价 且上一关 0 手余量险胜）" % crisis)
    print("6) 最强 build（按深度与总分前三；三章通关=打完第 9 关）:")
    jcfg = _JCFG
    for i, r in enumerate(top, 1):
        names = " ".join(jcfg.get(j, {}).get("name", j) for j in r["final_jokers"])
        tag = "通关" if r["clear"][2] else "未通关"
        print("   #%d depth=%d %s score=%d hands=%d [%s]"
              % (i, r["depth"], tag, r["score"], r["hands"], names))
    print("-" * 64)
    d3 = dmg.get(3, (0, 0, 0, 0))
    print("CALIB | mult=%.2f | pass=%.1f/%.1f/%.1f | reach=%.1f/%.1f/%.1f | "
          "selMaxMean=%.2f | dmgMed=%d/%d/%d | income=$%.1f | mins=%.1f | "
          "crisis=%.1f%%"
          % (mult, clear[0], clear[1], clear[2],
             reach[0], reach[1], reach[2], sel_ratio,
             dmg.get(1, (0,))[0], dmg.get(2, (0,))[0], d3[0],
             income_mean, mins_mean, crisis))
    return {"clear": clear, "sel_ratio": sel_ratio, "income": income_mean,
            "dmg": dmg, "mins": mins_mean}


_JCFG = load_jcfg()  # 模块级单次加载，aggregate/run_one 共用
_BCFG = load_bcfg()  # P7-2 Boss 词条池（P7-0 起默认生效；--noboss 关）
_NOBOSS = False
_KCFG = None         # CC2：data/rogue_cc.json 整包（--cc 时加载）
_CCFG = None         # CC2：消耗品池（--cc 时加载，start_consumable/货架需要）
_SIM_LOAD_CONS = False


def main():
    ap = argparse.ArgumentParser(description="肉鸽牌局 Monte Carlo 模拟器")
    g = ap.add_mutually_exclusive_group()
    g.add_argument("--runs", type=int, default=1000, help="局数（默认 1000）")
    g.add_argument("--quick", action="store_true", help="= --runs 1000（G4 门）")
    g.add_argument("--full", action="store_true", help="= --runs 10000")
    ap.add_argument("--mult", type=float, default=None,
                    help="临时覆盖 RC.BLIND_MULT（P1-4 标定用）")
    ap.add_argument("--seed0", type=int, default=20261114, help="起始 seed")
    ap.add_argument("--noboss", action="store_true",
                    help="不挂 P7-2 Boss 词条（对照「落地前」口径）")
    ap.add_argument("--cc", default=None,
                    help="危机合约组合（CC2）：'d1,d2+b1,b2'（与 cc_audit --combo "
                         "同语法，'+' 前 debuff 后 buff；专精自动 pair）")
    args = ap.parse_args()
    if args.quick:
        args.runs = 1000
    if args.full:
        args.runs = 10000
    global _NOBOSS, _KCFG, _CCFG, _SIM_LOAD_CONS
    _NOBOSS = args.noboss
    cc = None
    if args.cc:
        sys.path.insert(0, os.path.join(ROOT, "tools"))
        import cc_audit as _CA
        _KCFG = _CA.load_kcfg()
        _CCFG = _CA.load_json(os.path.join(ROOT, "data",
                                           "rogue_consumables.json"))
        _SIM_LOAD_CONS = True
        cc = _CA.parse_combo(args.cc)
        cc["specialty"] = "pair"       # 模拟统一专精对子（组合不含专精则无谓）
        err = RC.cc_check(cc, _KCFG)
        if err:
            raise SystemExit("合约组合非法：%s" % err)
        print("CC 组合：%s（Lv.%d，花 %d 点）"
              % (args.cc,
                 sum(int((_CA.kdefs_of(_KCFG).get(d) or {}).get("points") or 0)
                     for d in cc["debuffs"]),
                 sum(int((_CA.kdefs_of(_KCFG).get(b) or {}).get("cost") or 0)
                     for b in cc["buffs"])))
    mult = RC.BLIND_MULT
    if args.mult is not None:
        RC.BLIND_MULT = args.mult
        mult = args.mult
    t0 = time.time()
    runs = [run_one(args.seed0 + i * 7919, _JCFG, cc=cc, kcfg=_KCFG)
            for i in range(args.runs)]
    aggregate(runs, time.time() - t0, mult)


if __name__ == "__main__":
    main()
