# -*- coding: utf-8 -*-
"""tools/rogue_math.py -- 「肉鸽牌局」P7-0 数学解算（用户拍板「从数学上解出
最高值与概率，反推关卡与 Boss 数量」）。

三个子命令（默认 all 顺序全跑）：

  maxhand  单手理论最高分：当前 51 张池 + 满级牌型 + 最优 5 槽小丑组合的
           闭式上限。构型×小丑组合全枚举（闭式快评），冠军组合再用引擎
           score_play 逐分对拍验证。输出：chips/mult 分解、乘区链、达到
           条件（哪些卡/多少钱/什么 seed）、成长轴外推公式。
  curve    无尽生存曲线：deck_sim 同款 bot 跑 N 局，输出「深度 n 通过概率」
           表并拟合降到 20%/5%/1% 的深度阈值。
  advice   主局关数建议依据：主局各关条件通过率 + 曲线阈值汇总。**只出
           依据不拍板**，最终由用户定。

口径声明（maxhand）：
  * 池 = 51 张去掉 10 张纯经济/机制位卡（chaos/juggler/drunkard/business/
    reserved/to_do/mail/delayed/golden/faceless——它们不进单手得分），
    剩 41 张选 5 槽；**无放回**（同卡不重复，P7-6 拍板方向；当前引擎
    尚可有放回，--dups 给过渡态对照数）。
  * 场景旋钮（「新鲜组合首手」）：deck_left=44（Blue +88）、joker_count=5
    （Abstract +15）、Supernova k=1、growth 全 0（Bus/Runner/Square/Green
    为 0；Ice Cream 满值 100、Popcorn 满值 20）、Misprint 取最优 seed
    +23（期望 11.5 另注）、Gros Michel/Cavendish 假设存活。
  * 牌型等级 L = 升级次数（每级 +10 筹码 +1 倍率，第 k 级价 $6+2k，
    升到 L 级累计 $L^2+5L）；引擎无上限，故按 L 分档出表 + 闭式公式。
  * 出牌段精确模型（引擎逐事件对拍校准）：槽序自由变量取「全部出牌段
    小丑在 Photograph 左、Cavendish 最右」；首计分牌 f 是自由变量——
      情形 A（f 为人头）：score_one(f) 复跑 runs=1+2xChad 次，每次
        「加算 -> Photograph x2」交错：cardpass = MC0x2^runs +
        S_f x(2^(runs+1)-2) + S_rest（其余牌加算在照片之后、不被放大）；
      情形 B（f 非人头，组合含 Photograph 且计分含人头）：其余非人头
        加算牌排到第一个人头牌之前，x2 一次性放大全部前置加算：
        cardpass = (MC0 + runs x S_f + S_非人头 + S_首人头)x2 + S_余人头；
      无 Photograph：全线性。held 段（Moon/Fist）在 Cavendish 之后结算、
        不吃任何乘区（引擎实测确认）。
  * 引擎对拍：冠军组合注入真实 session（等级/growth/手牌/seed 扫描
    misprint=23 与 destroy 存活），score_play 复算必须逐分相等。

零第三方依赖：只 import gq.games.rogue_core + tools/deck_sim（同款 bot）
+ 标准库；结果只打印不写盘。
"""
import argparse
import os
import sys
import time
from itertools import combinations, combinations_with_replacement

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "tools"))

from gq.games import rogue_core as RC      # noqa: E402
import deck_sim as DS                      # noqa: E402  （复用同款 bot）

JCFG = DS._JCFG

# ---------- 池定义 ----------

EXCLUDE = {
    "rg_chaos_the_clown", "rg_juggler", "rg_drunkard",
    "rg_business_card", "rg_reserved_parking", "rg_to_do_list",
    "rg_mail_in_rebate", "rg_delayed_gratification", "rg_golden_joker",
    "rg_faceless",
}
CAV, PHOTO, CHAD = "rg_cavendish", "rg_photograph", "rg_hanging_chad"
SPL, BAN, MYS = "rg_splash", "rg_banner", "rg_mystic_summit"
MOON, FIST = "rg_shoot_the_moon", "rg_raised_fist"
POOL = [jid for jid in sorted(JCFG) if jid not in EXCLUDE]
IDX = {jid: i for i, jid in enumerate(POOL)}
NP = len(POOL)
I_CAV, I_PHOTO = IDX[CAV], IDX[PHOTO]
I_CHAD, I_SPL = IDX[CHAD], IDX[SPL]
I_BAN, I_MYS = IDX[BAN], IDX[MYS]
I_MOON, I_FIST = IDX[MOON], IDX[FIST]

# card_scored 小丑（photograph 单列走乘区）：
#   (idx, cond, opc, opm, suit|None)
PERCARD = []
for _jid in POOL:
    _d = JCFG[_jid]
    if _d.get("trigger") == "card_scored" and _jid != PHOTO:
        _cond = _d.get("cond")
        _opc = sum(op[1] for op in _d.get("ops") or [] if op[0] == "chips")
        _opm = sum(op[1] for op in _d.get("ops") or [] if op[0] == "mult")
        _suit = int(_cond.split(":", 1)[1]) if _cond and _cond.startswith("suit:") else None
        PERCARD.append((IDX[_jid], _cond, _opc, _opm, _suit))
PERCARD_IDX = {t[0]: t for t in PERCARD}


def _match1(card, cond):
    if cond is None:
        return True
    if cond == "face_first":
        return card["r"] in RC.FACE_RANKS
    return RC.card_match(card, cond)


# ---------- 构型生成（牌型 × 出牌张数） ----------

def _seq_sets():
    out = [(14, 2, 3, 4, 5)]
    for a in range(2, 11):
        out.append(tuple(range(a, a + 5)))
    return out


def gen_configs():
    """全部候选出牌构型。straight / high_card 不生成：同 rank 集 SF 全面
    占优（straight）；带 Splash 的空隙由 quads+kicker 覆盖（high_card）。"""
    cfgs = []
    seqset = {frozenset(rs) for rs in _seq_sets()}
    for rs in _seq_sets():
        cfgs.append({"type": "straight_flush", "k": 5, "ranks": list(rs),
                     "suited": True})
    for rs in combinations(range(2, 15), 5):
        if frozenset(rs) in seqset:
            continue
        cfgs.append({"type": "flush", "k": 5, "ranks": list(rs),
                     "suited": True})
    rr = range(2, 15)
    for q in rr:
        for kk in rr:
            if kk != q:
                cfgs.append({"type": "quads", "k": 5, "ranks": [q] * 4 + [kk]})
    for q in rr:
        cfgs.append({"type": "quads", "k": 4, "ranks": [q] * 4})
    for t in rr:
        for p in rr:
            if p != t:
                cfgs.append({"type": "full_house", "k": 5,
                             "ranks": [t] * 3 + [p] * 2})
    for t in rr:
        cfgs.append({"type": "trips", "k": 3, "ranks": [t] * 3})
        for a, b in combinations([r for r in rr if r != t], 2):
            cfgs.append({"type": "trips", "k": 5, "ranks": [t] * 3 + [a, b]})
    for a, b in combinations(rr, 2):
        cfgs.append({"type": "two_pair", "k": 4, "ranks": [a, a, b, b]})
        for c in rr:
            if c not in (a, b):
                cfgs.append({"type": "two_pair", "k": 5,
                             "ranks": [a, a, b, b, c]})
    for p in rr:
        cfgs.append({"type": "pair", "k": 2, "ranks": [p, p]})
        for c in rr:
            if c != p:
                cfgs.append({"type": "pair", "k": 3, "ranks": [p, p, c]})
        for k3 in combinations([r for r in rr if r != p], 3):
            cfgs.append({"type": "pair", "k": 5, "ranks": [p, p] + list(k3)})
    return cfgs


def _cards_of(cfg):
    """构造 played 牌。花色：suited 全 0（同花/SF 强制）；其余同点异花
    （一副牌同点最多 4 张、每张花色不同）。"""
    used = {}
    cards = []
    for r in cfg["ranks"]:
        s = 0 if cfg.get("suited") else used.get(r, 0)
        used[r] = used.get(r, 0) + 1
        cards.append({"r": r, "s": s})
    return cards


def _held_scene(cfg):
    """held 场景：手上剩余 8-k 张全填 Q（不足补 K/A），Moon/Fist 最大值。"""
    k = cfg["k"]
    nq = sum(1 for r in cfg["ranks"] if r == 12)
    nk = sum(1 for r in cfg["ranks"] if r == 13)
    q = max(0, min(4 - nq, 8 - k))
    rem = (8 - k) - q
    if q >= 1:
        fist = 24                       # held 最小点 = Q(12) x2
    elif rem >= 1 and 4 - nk >= 1:
        fist = 26                       # 全 K，最小 13 x2
    elif rem >= 1:
        fist = 28                       # Q/K 都不够 -> 全 A（理论值）
    else:
        fist = 0
    return q * 13, fist


def _ub(cfg, L):
    """构型上界（与小丑组合无关的宽松上界，仅用于剪枝排序）。"""
    cards = _cards_of(cfg)
    t, _ = RC.hand_type(cards)
    sr = [c["r"] for c in cards]        # 上界按 splash 全计
    base_c, base_m = RC.HAND_TABLE[t]
    nA = sum(1 for r in sr if r == 14)
    nF = sum(1 for r in sr if r in RC.FACE_RANKS)
    nE = sum(1 for r in sr if r in RC.EVEN_RANKS)
    nO = sum(1 for r in sr if r in RC.ODD_RANKS)
    nW = sum(1 for r in sr if r in (10, 4))
    ch = (base_c + 10 * L + sum(RC.chip_value(r) for r in sr)
          + 100 + 88 + 90
          # per-card 筹码乘 3：Chad 复跑会把首牌的 per-card 筹码放大 ~3x
          + 3 * (31 * nO + 30 * nF + 20 * nA + 10 * nW))
    moon, fist = _held_scene(cfg)
    mcp = (base_m + L) + 4 * (4 * nE + 4 * nA + 5 * nF
                              + 3 * len(set(sr)) + 4 * nW)
    mjk = 23 + 15 + 20 + 15 + moon + fist + 164
    return ch * (mcp * 8 + mjk) * 3


KEEP = 40


def select_configs(L_list):
    cfgs = gen_configs()
    for c in cfgs:
        cards = _cards_of(c)
        t, _ = RC.hand_type(cards)
        if t != c["type"]:
            raise AssertionError("config type mismatch: %s" % c)
        c["ub"] = max(_ub(c, L) for L in L_list)
    cfgs.sort(key=lambda c: -c["ub"])
    kept, seen = [], {}
    for c in cfgs:
        if len(kept) < KEEP or seen.get(c["type"], 0) < 2:
            kept.append(c)
            seen[c["type"]] = seen.get(c["type"], 0) + 1
        if len(kept) >= KEEP + 9:
            break
    return kept


# ---------- 构型 → 常数表（V0 无 Splash / V1 有 Splash） ----------

def build_variants(cfg, L):
    cards = _cards_of(cfg)
    t, sidx = RC.hand_type(cards)
    base_c, base_m = RC.HAND_TABLE[t]
    moon, fist = _held_scene(cfg)
    out = []
    for spl in (0, 1):
        scored = list(range(cfg["k"])) if spl else sorted(sidx)
        sr = [cards[i]["r"] for i in scored]
        cs = [0.0] * NP
        mcp = [0.0] * NP
        mjk = [0.0] * NP
        C0 = base_c + 10 * L + sum(RC.chip_value(r) for r in sr)
        MC0 = float(base_m + L)
        pcinfo = {}
        for (idx, cond, opc, opm, suit) in PERCARD:
            if suit is not None:
                # 花色小丑上界：非同花构型可给每个不同点数指派一张该花色
                # （单张花色小丑恰可达）；同花构型只有对应花色的小丑有效。
                # 多张花色小丑并存时会高估（冠军引擎对拍兜底）。
                if cfg.get("suited"):
                    n_f = sum(1 for r in sr
                              if r in RC.FACE_RANKS) if suit == 0 else 0
                    n_nf = (len(sr) - n_f) if suit == 0 else 0
                else:
                    n_f = sum(1 for r in sr if r in RC.FACE_RANKS)
                    n_nf = len(sr) - n_f
            else:
                n_f = sum(1 for r in sr
                          if r in RC.FACE_RANKS
                          and RC.card_match({"r": r, "s": 0}, cond))
                n_nf = sum(1 for r in sr
                           if r not in RC.FACE_RANKS
                           and RC.card_match({"r": r, "s": 0}, cond))
            cs[idx] += opc * (n_f + n_nf)
            mcp[idx] += opm * (n_f + n_nf)
            pcinfo[idx] = (opc, opm, n_f, n_nf)
        for jid in POOL:
            d = JCFG[jid]
            i = IDX[jid]
            trig = d.get("trigger")
            if trig == "static":
                cond = d.get("cond")
                if cond == "cards_le:3":
                    ok = cfg["k"] <= 3
                elif cond == "discards_zero":
                    ok = False                 # mystic 走 d 场景
                else:
                    ok = RC.contains(cards, cond)
                if ok:
                    for op in d.get("ops") or ():
                        if op[0] == "chips":
                            cs[i] += op[1]
                        elif op[0] == "mult":
                            mjk[i] += op[1]
            elif trig == "hand_contains":
                if RC.contains(cards, d.get("cond")):
                    for op in d.get("ops") or ():
                        if op[0] == "chips":
                            cs[i] += op[1]
                        elif op[0] == "mult":
                            mjk[i] += op[1]
            elif trig == "scaler":
                key = d.get("key")
                if key == "deck_left":
                    cs[i] += 2 * 44            # 新鲜首手 deck_left = 52-8
                elif key == "joker_count":
                    mjk[i] += 3 * 5            # 5 槽含自身
                elif key == "hand_type_plays":
                    mjk[i] += 1                # k=1：本局该牌型首手
                # discards_left（banner）走 d 场景；池内无 money scaler
            rnd = d.get("random")
            if rnd:
                mjk[i] += rnd.get("hi", 0)     # Misprint 最优 +23（期望 11.5）
        has_face = any(r in RC.FACE_RANKS for r in sr)
        f_cands, seen = [], set()
        for r in sr:
            key = (r in RC.FACE_RANKS, RC.chip_value(r),
                   r in RC.EVEN_RANKS, r in RC.ODD_RANKS)
            if key in seen:
                continue
            seen.add(key)
            f = {"r": r, "cv": RC.chip_value(r),
                 "face": r in RC.FACE_RANKS}
            m1 = {}
            for (idx, cond, opc, opm, suit) in PERCARD:
                if suit is not None:
                    m1[idx] = 0 if (cfg.get("suited") and suit != 0) else 1
                else:
                    m1[idx] = 1 if _match1(f, cond) else 0
            f["m1"] = m1
            f_cands.append(f)
        out.append({"C0": C0, "MC0": MC0, "cs": cs, "mcp": mcp, "mjk": mjk,
                    "has_face": has_face, "f_cands": f_cands, "pcinfo": pcinfo,
                    "moon": moon, "fist": fist, "sr": sr, "type": t,
                    "cards": cards, "sidx": sorted(sidx), "L": L})
    return out


# ---------- 闭式评分（出牌段精确模型，见模块 docstring） ----------

def _eval_one(v, cb, fi, d):
    chips = v["C0"]
    mjk = 0.0
    for i in cb:
        chips += v["cs"][i]              # 平面筹码（Blue/Ice/per-card chips…）
        mjk += v["mjk"][i]
    nchad = cb.count(I_CHAD)
    ncav = cb.count(I_CAV)
    nphoto = cb.count(I_PHOTO)
    nban = cb.count(I_BAN)
    nmys = cb.count(I_MYS)
    nmoon = cb.count(I_MOON)
    nfist = cb.count(I_FIST)
    mh = v["moon"] * nmoon + v["fist"] * nfist
    runs = 1 + 2 * nchad                 # 首计分牌 score_one 复跑次数
    f = v["f_cands"][fi]
    # 逐张分解：S_f（f 上的加算）、S_rest 等
    S_f_m = S_f_c = 0
    S_rest_m = S_nf2_m = S_face1_m = S_face_rest_m = 0
    for i in cb:
        pc = v["pcinfo"].get(i)
        if pc is None:
            continue
        opc, opm, n_f, n_nf = pc
        m1 = f["m1"].get(i, 0)
        S_f_m += opm * m1
        S_f_c += opc * m1
        if f["face"]:
            S_rest_m += opm * (n_f + n_nf - m1)
        else:
            S_nf2_m += opm * (n_nf - m1)
            has1 = 1 if n_f else 0
            S_face1_m += opm * has1
            S_face_rest_m += opm * (n_f - has1)
    chips += (runs - 1) * (f["cv"] + S_f_c)
    if nphoto and f["face"]:
        a = runs
        cardpass = v["MC0"] * (2 ** a) + S_f_m * (2 ** (a + 1) - 2) + S_rest_m
        case = "A"
    elif nphoto and v["has_face"]:
        a = 1
        cardpass = (v["MC0"] + runs * S_f_m + S_nf2_m + S_face1_m) * 2 \
            + S_face_rest_m
        case = "B"
    elif f["face"]:
        a = 0
        cardpass = v["MC0"] + runs * S_f_m + S_rest_m
        case = "A0"
    else:
        a = 0
        cardpass = v["MC0"] + runs * S_f_m + S_nf2_m + S_face1_m \
            + S_face_rest_m
        case = "B0"
    if nmys and d == 0:
        mjk += 15 * nmys
    if nban:
        chips += 30 * d * nban
    mult = (cardpass + mjk) * (3 ** ncav) + mh
    comp = {"chips": chips, "cardpass": cardpass, "mjk": mjk, "case": case,
            "runs": runs, "a": a, "S_f_m": S_f_m, "S_rest_m": S_rest_m,
            "S_nf2_m": S_nf2_m, "S_face1_m": S_face1_m,
            "S_face_rest_m": S_face_rest_m, "cav": 3 ** ncav, "mh": mh,
            "d": d, "fi": fi, "nchad": nchad, "nphoto": nphoto, "L": v["L"]}
    return chips * mult, comp


def enum_config(cfg, L, dups=False):
    """该构型最优 (score, cb, spl, fi, d, comp)。"""
    v0, v1 = build_variants(cfg, L)
    idxs = [i for i in range(NP) if i != I_SPL]
    best = None

    def feed(v, cb, spl):
        nonlocal best
        ds = (3, 0) if (cb.count(I_BAN) or cb.count(I_MYS)) else (3,)
        interactive = cb.count(I_CHAD) or cb.count(I_PHOTO)
        fis = range(len(v["f_cands"])) if interactive else (0,)
        for fi in fis:
            for d in ds:
                sc, comp = _eval_one(v, cb, fi, d)
                if best is None or sc > best[0]:
                    best = (sc, cb, spl, fi, d, comp)

    comb5 = (combinations_with_replacement(idxs, 5) if dups
             else combinations(idxs, 5))
    for cb in comb5:
        feed(v0, cb, 0)
    rest4 = (combinations_with_replacement(idxs, 4) if dups
             else combinations(idxs, 4))
    for rest in rest4:
        feed(v1, (I_SPL,) + rest, 1)
    return best


# ---------- 冠军引擎对拍 ----------

def _slot_order(jids):
    """最优槽序：Chad 任意 -> 出牌段加算小丑 -> 其余 -> Photograph -> Cavendish
    （Cavendish 最后吃满；Photograph 在所有出牌段加算小丑之后）。
    重复卡（--dups）保Multiplicity：各段列表推导天然保序保重复。"""
    per = [j for j in jids if IDX[j] in PERCARD_IDX]
    mid = [j for j in jids
           if IDX[j] not in PERCARD_IDX and j not in (PHOTO, CAV, CHAD)]
    order = [CHAD] * jids.count(CHAD) + per + mid \
        + [PHOTO] * jids.count(PHOTO) + [CAV] * jids.count(CAV)
    return order


def _pick_seed(jids, hint=1):
    """扫 seed：misprint 在组合则需该手抽中 23；destroy 卡需全部存活。
    （blindIndex=1 首关；playCount 0->1，锚点=1。）"""
    need_mis = "rg_misprint" in jids
    order = _slot_order(jids)
    for s0 in range(hint, hint + 500000):
        if need_mis and RC.rand(s0, "misprint", 1, 0) % 24 != 23:
            continue
        ok = True
        for slot, jid in enumerate(order):
            dd = JCFG[jid].get("destroy")
            if dd and RC.rand(s0, "destroy", 1, slot) % dd["denom"] == 0:
                ok = False
                break
        if ok:
            return s0
    return hint


def verify_champion(cfg, L, cb, spl, fi, d, comp, expected, hint=1):
    """冠军注入真实 session，引擎 score 复算对拍。返回 (ok, engine, seed)。"""
    cards = _cards_of(cfg)
    t, sidx = RC.hand_type(cards)
    v = build_variants(cfg, L)[1 if spl else 0]
    f = v["f_cands"][fi]
    # 出牌序：情形 A/B 都把首计分牌 f 排最前；情形 B 再把其余非人头排在
    # 人头牌之前（引擎 Photograph 打在第一个人头牌上，放大全部前置加算）。
    played = list(cards)

    def key(c):
        if c["r"] == f["r"]:
            return 0
        return 1 if c["r"] not in RC.FACE_RANKS else 2

    played.sort(key=key)
    # held：Q 优先、补 K（与 _held_scene 一致）
    nq = sum(1 for c in played if c["r"] == 12)
    held = []
    for r, cap in ((12, 4 - nq), (13, 4), (14, 4)):
        while len(held) < 8 - cfg["k"] and cap > 0:
            held.append({"r": r, "s": 0})
            cap -= 1
    jids = [POOL[i] for i in cb]
    order = _slot_order(jids)
    seed = _pick_seed(jids)
    sess = RC.new_session(seed, "math", JCFG)
    sess["jokers"] = [{"uid": i + 1, "id": j,
                       "g": [0] * len((JCFG[j].get("growth") or []))}
                      for i, j in enumerate(order)]
    sess["handLevels"][t]["chips"] += 10 * L
    sess["handLevels"][t]["mult"] += L
    sess["discards"] = d
    sess["hand"] = played + held
    r = RC.play_hand(sess, JCFG, [dict(c) for c in played])
    return r["score"] == expected, r["score"], seed


# ---------- maxhand 主流程 ----------

def _growth_formula(cfg, cb, spl, fi, d, comp):
    """成长轴闭式外推公式（仅列组合内含有的成长/计数卡）。"""
    have = set(POOL[i] for i in cb)
    L = comp["L"]
    chips0 = comp["chips"] - 10 * L
    v = build_variants(cfg, 0)[1 if spl else 0]
    runs = comp["runs"]
    if comp["case"] == "A" and comp["nphoto"]:
        a = runs
        mc_expr = "(%g + L)*2^%d + %g*(2^%d-2) + %g" % (
            v["MC0"], a, comp["S_f_m"], a + 1, comp["S_rest_m"])
    elif comp["case"] == "B":
        mc_expr = "((%g + L) + %g*%d + %g + %g)*2 + %g" % (
            v["MC0"], comp["S_f_m"], runs, comp["S_nf2_m"],
            comp["S_face1_m"], comp["S_face_rest_m"])
    else:
        mc_expr = "%g + L + %g*%d + %g" % (
            v["MC0"], comp["S_f_m"], runs,
            comp["S_rest_m"] + comp["S_nf2_m"] + comp["S_face1_m"]
            + comp["S_face_rest_m"])
    mjk = comp["mjk"]
    sn = "rg_supernova" in have
    if sn:
        mjk -= 1
    parts_c, parts_m = [], []
    if "rg_runner" in have:
        parts_c.append("15*G_runner")
    if "rg_square_joker" in have:
        parts_c.append("4*G_square")
    if "rg_ride_the_bus" in have:
        parts_m.append("G_bus")
    if "rg_green_joker" in have:
        parts_m.append("G_green")
    ch_expr = "%g + 10L" % chips0
    if parts_c:
        ch_expr += " + " + " + ".join(parts_c)
    mjk_expr = "%g" % mjk
    if parts_m:
        mjk_expr += " + " + " + ".join(parts_m)
    if sn:
        mjk_expr += " - 1 + k_sn"
    m_expr = "(" + mc_expr + " + " + mjk_expr + ")*%d + %g" % (
        comp["cav"], comp["mh"])
    return ["score(L, k_sn, G_*) = (%s) x (%s)" % (ch_expr, m_expr)]


def cmd_maxhand(args):
    levels = [int(x) for x in args.levels.split(",")]
    print("=" * 72)
    print("maxhand 单手理论最高分 | 池 51-10 经济卡=41 张 | 5 槽 | %s"
          % ("有放回（当前引擎过渡态）" if args.dups else "无放回（P7-6 口径）"))
    print("场景：新鲜组合首手（growth=0、deck_left=44、Supernova k=1、")
    print("      Misprint 最优 seed +23、Ice Cream/Popcorn 满值、Gros/Cav 存活）")
    print("=" * 72)
    summary = []
    for L in levels:
        cfgs = select_configs([L])
        t0 = time.time()
        best = None
        best_cfg = None
        per_type = {}
        for cfg in cfgs:
            hit = enum_config(cfg, L, args.dups)
            if hit is None:
                continue
            if best is None or hit[0] > best[0]:
                best = hit
                best_cfg = cfg
            tb = per_type.get(cfg["type"])
            if tb is None or hit[0] > tb[0]:
                per_type[cfg["type"]] = (hit[0], cfg, hit)
        dt = time.time() - t0
        if best is None:
            raise SystemExit("maxhand: 枚举无结果")
        sc, cb, spl, fi, d, comp = best
        jids = [POOL[i] for i in cb]
        cfg = best_cfg
        cards = _cards_of(cfg)
        t, sidx = RC.hand_type(cards)
        v = build_variants(cfg, L)[1 if spl else 0]
        fr = v["f_cands"][fi]["r"] if (comp["nchad"] or comp["nphoto"]) else None
        ok, eng, seed = verify_champion(cfg, L, cb, spl, fi, d, comp, sc)
        cost = sum(JCFG[j].get("cost", 0) for j in jids)
        up_cost = L * L + 5 * L
        print("-" * 72)
        print("【L=%d 等级档】枚举耗时 %.1fs" % (L, dt))
        for tname, (tsc, tcfg, thit) in sorted(per_type.items(),
                                               key=lambda kv: -kv[1][0]):
            tj = [POOL[i] for i in thit[1]]
            print("  %-14s %14.0f  [%s]" % (tname, tsc, " ".join(tj)))
        print("  冠军构型: %s 出%d张 ranks=%s%s 首计分=%s 弃牌场景 d=%d 情形=%s"
              % (t, cfg["k"], cfg["ranks"],
                 "(同花)" if cfg.get("suited") else "",
                 fr if fr is not None else "(无关)", d, comp["case"]))
        print("  冠军组合(5槽): %s" % " | ".join(jids))
        c = comp
        multv = (c["cardpass"] + c["mjk"]) * c["cav"] + c["mh"]
        print("  chips = %.0f（牌型基础+升级+牌面+小丑加成）" % c["chips"])
        print("  mult  = (%.0f 出牌段 + %.0f joker段) x %d + %.0f held = %.0f"
              % (c["cardpass"], c["mjk"], c["cav"], c["mh"], multv))
        print("    出牌段明细: 情形%s runs=%d(Chad复跑) 照片乘区=%s"
              % (c["case"], c["runs"],
                 ("2^%d" % c["a"]) if c["a"] else
                 ("2(情形B)" if c["case"] == "B" else "无")))
        print("  score = chips x mult = %.0f" % sc)
        print("  引擎对拍: score_play=%d %s (seed=%d, 槽序=%s)"
              % (eng, "OK 一致" if ok else "XX 不一致!", seed,
                 ",".join(_slot_order(jids))))
        print("  达到条件: 小丑买入 $%d + 牌型升级 %d 级 $%d = 合计 $%d"
              % (cost, L, up_cost, cost + up_cost))
        print("    手牌需同时凑齐: 出牌 %s%s + 手留 Qx%d"
              % (cfg["ranks"], "(同花)" if cfg.get("suited") else "",
                 max(0, min(4, 8 - cfg["k"]))))
        if "rg_misprint" in jids:
            print("    seed 条件: Misprint 该手抽中 +23（1/24 每手；期望档更低）")
        if any(JCFG[j].get("destroy") for j in jids):
            print("    seed 条件: Gros Michel/Cavendish 本关不自毁（5/6、999/1000）")
        for line in _growth_formula(cfg, cb, spl, fi, d, comp):
            print("  成长轴: %s" % line)
        summary.append((L, sc, ok, cost + up_cost))
    print("=" * 72)
    print("maxhand 汇总（score 随等级 L 的闭式曲线；对拍全部一致才有效）:")
    for L, sc, ok, money in summary:
        print("  L=%-3d score=%.0f  支撑资金~$%d  对拍=%s"
              % (L, sc, money, "OK" if ok else "FAIL"))
    if not all(s[2] for s in summary):
        raise SystemExit("maxhand: 引擎对拍不一致，闭式有误——禁止引用")
    return summary


# ---------- 无尽生存曲线 ----------

def collect_depths(runs, seed0, mult=None):
    if mult is not None:
        RC.BLIND_MULT = mult
    depths = []
    t0 = time.time()
    for i in range(runs):
        r = DS.run_one(seed0 + i * 7919, DS._JCFG)
        depths.append(r["depth"])
    return depths, time.time() - t0


def _reach(depths, b):
    n = len(depths)
    return sum(1 for x in depths if x >= b) * 100.0 / n


def _crossing(depths, th):
    """打穿概率降到 th% 的深度（相邻深度线性插值）。"""
    b = 1
    while b < 60 and _reach(depths, b + 1) >= th:
        b += 1
    if b == 1:
        return 1.0
    hi = _reach(depths, b)
    lo = _reach(depths, b + 1)
    if lo >= th:
        return float(b)
    frac = (hi - th) / max(hi - lo, 1e-9)
    return (b - 1) + frac


def cmd_curve(depths, mult, elapsed):
    n = len(depths)
    print("=" * 72)
    print("curve 无尽生存曲线 | runs=%d | BLIND_MULT=%.2f | bot=deck_sim 贪心"
          " | 耗时 %.0fs" % (n, mult, elapsed))
    print("口径：到达 n = 打到第 n 关（含败北）；打穿 n = 通过第 n 关")
    print("-" * 72)
    print("  深度n |  到达n% |  打穿n% | 本关条件通过率")
    for b in range(9, 31):
        r1 = _reach(depths, b)
        c1 = _reach(depths, b + 1)
        cond = c1 / r1 if r1 > 0 else 0.0
        print("  %5d | %6.1f | %6.1f | %5.1f%%" % (b, r1, c1, cond * 100))
    ths = {th: _crossing(depths, th) for th in (20, 5, 1)}
    print("  阈值：打穿概率降到 20%% 的深度 ~ %.1f；5%% ~ %.1f；1%% ~ %.1f"
          % (ths[20], ths[5], ths[1]))
    print("  （主局 9 关 = depth 1..9；depth>=10 起为无尽层 ante4+）")
    return ths


# ---------- 主局关数建议（只出依据，不拍板） ----------

def _band_depth(depths, bonus_pp):
    """通过率曲线上加 bonus_pp 个百分点后，掉出 20~40% band 的深度。"""
    for b in range(9, 40):
        c = min(100.0, _reach(depths, b + 1) + bonus_pp)
        if c < 40.0:
            return float(b)
    return 40.0


def cmd_advice(depths, mult, ths):
    n = len(depths)
    print("=" * 72)
    print("advice 主局关数建议依据 | runs=%d | BLIND_MULT=%.2f" % (n, mult))
    print("注意：bot 是下界玩家（附录 C 口径：弱于真人，尤其 ante1 钓鱼），")
    print("真人优秀构筑通过率 >= bot 同关数值；以下只列依据，拍板权在用户。")
    print("-" * 72)
    print("  主局逐关条件通过率（bot 口径，到达该关者中通过的比例）:")
    row = []
    for b in range(1, 10):
        r1 = _reach(depths, b)
        c1 = _reach(depths, b + 1)
        cond = c1 / r1 if r1 > 0 else 0.0
        row.append("第%d关 %.0f%%" % (b, cond * 100))
    print("    " + "  ".join(row))
    for i, name in ((4, "章1"), (7, "章2"), (10, "章3")):
        print("    %s通关（打穿第 %d 关）bot = %.1f%%"
              % (name, i - 1, _reach(depths, i)))
    r9 = _reach(depths, 9)
    b9 = _reach(depths, 10) / r9 if r9 > 0 else 0.0
    print("  主局末关（第 9 关）bot 条件通过率 ~ %.0f%%" % (b9 * 100))
    print("  优秀构筑 20~40%% band 对照：bot+0pp -> 第 %.1f 关掉出 band；"
          "bot+15pp（敏感性）-> 第 %.1f 关掉出 band"
          % (_band_depth(depths, 0), _band_depth(depths, 15)))
    print("  无尽生存阈值（见 curve）：20%%~%.1f / 5%%~%.1f / 1%%~%.1f"
          % (ths[20], ths[5], ths[1]))
    print("-" * 72)
    print("  建议（非拍板）:")
    print("  1) 主局维持 9 关/3 章：bot 末关 %.0f%% -> 优秀真人构筑大概率"
          % (b9 * 100))
    print("     >50%，偏松；但 P7-1 跳关与 P7-2 Boss 词条会压 Boss/大盲")
    print("     通过率，建议等 P7 全部落地后按本表复测再决定是否拉长到")
    print("     12 关/4 章。")
    print("  2) 无尽衔接维持 ante4（第 10 关）起步：主局与无尽之间无空档，")
    print("     且 20%% 阈值深度 ~ %.1f，衔接后玩家还有 %d~%d 关的上升体验。"
          % (ths[20], max(0, int(ths[20]) - 9), max(1, int(ths[5]) - 9)))
    print("  3) Boss 词条池：主局每局遇 3 个 Boss，池 10（P7-2 v1）在无放回")
    print("     轮换下约 3.3 局一轮换、同局 3 连抽必不重复——主局够用；")
    print("     若无尽层长跑成为主流（20+ Boss/局），建议扩到 15+ 再评估。")


# ---------- 入口 ----------

def main():
    ap = argparse.ArgumentParser(description="肉鸽牌局 P7-0 数学解算")
    g = ap.add_mutually_exclusive_group()
    g.add_argument("--maxhand", action="store_true", help="单手理论最高分")
    ap.add_argument("--curve", action="store_true", help="无尽生存曲线")
    ap.add_argument("--advice", action="store_true",
                    help="主局关数建议依据（自动带 curve）")
    ap.add_argument("--levels", default="0,10,20,50",
                    help="maxhand 牌型升级档（逗号分隔）")
    ap.add_argument("--dups", action="store_true",
                    help="maxhand 允许同卡重复（当前引擎过渡态对照）")
    ap.add_argument("--runs", type=int, default=2000, help="curve 局数")
    ap.add_argument("--mult", type=float, default=None,
                    help="curve/advice 临时覆盖 BLIND_MULT")
    ap.add_argument("--seed0", type=int, default=20261114)
    args = ap.parse_args()
    which = (args.maxhand, args.curve, args.advice)
    if not any(which):
        args.maxhand = args.curve = args.advice = True
    if args.maxhand:
        cmd_maxhand(args)
    if args.curve or args.advice:
        mult = RC.BLIND_MULT if args.mult is None else args.mult
        depths, el = collect_depths(args.runs, args.seed0, args.mult)
        ths = cmd_curve(depths, mult, el)
        if args.advice:
            cmd_advice(depths, mult, ths)


if __name__ == "__main__":
    main()
