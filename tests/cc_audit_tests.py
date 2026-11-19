# -*- coding: utf-8 -*-
"""cc_audit_tests.py -- 危机合约组合审计工具（tools/cc_audit.py）自测

覆盖：
  合法组合枚举数量稳定（两次调用逐位一致 + 数量锚定当前数据表）；
  非法组合被排除（同类超限 / 同轴冲突 / 点数透支 / 偏科税缺专精依赖）；
  每个流派能产出基础分（9 流派 base > 0 且牌型命中核心）；
  组合后分数可计算（税命中流派掉分、未命中流派持平、CC 挂点正确）；
  白送点数 / 统治组合 / 高频组合 / 点数经济检测函数（合成数据驱动）；
  --combo 查询路径（合法组合出逐流派表、非法组合出 400 文案、解析器）；
  --json 摘要结构。

用法：python tests/cc_audit_tests.py   全绿退出码 0。
只 import 引擎纯函数与 tools/cc_audit（不 import 服务端，零 I/O 写盘）。
"""
import contextlib
import io
import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))  # 项目根
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "tools"))

from gq.games import rogue_core as RC  # noqa: E402
import cc_audit as CA  # noqa: E402

RESULTS = []


def rec(name, ok, detail=""):
    RESULTS.append((name, bool(ok)))
    print(("PASS " if ok else "FAIL ") + name + (("  :: " + detail) if detail else ""))


def eq(got, want, name):
    rec(name, got == want, "got=%r want=%r" % (got, want))


# ---------- 全局只加载一次（数据与配置） ----------

KCFG = CA.load_kcfg()
JCFG = CA.load_jcfg()
KDEFS = CA.kdefs_of(KCFG)
COMBOS = CA.enumerate_combos(KCFG)


def _key(c):
    return (tuple(c["debuffs"]), tuple(c["buffs"]))


# ---------- 枚举 ----------

def t_enum_stable():
    again = CA.enumerate_combos(KCFG)
    eq(len(COMBOS), len(again), "enum: 两次调用数量一致")
    eq([_key(c) for c in COMBOS], [_key(c) for c in again],
       "enum: 两次调用逐位一致")
    # 锚定当前数据表（debuff 25 / buff 21）的合法组合数；改数据表需同步改这里
    eq(len(COMBOS), 174500,
       "enum: 合法组合数 = 174500（26+22 数据表口径，CC3 替换 5 条后）")
    eq(len(KDEFS), 48, "enum: 数据表 48 条（26 debuff + 22 buff）")


def t_enum_legal():
    bad = []
    for c in COMBOS:
        spec = {"debuffs": c["debuffs"], "buffs": c["buffs"],
                "specialty": "pair"}
        if RC.cc_check(spec, KCFG):
            bad.append(c)
        earn = sum(int((KDEFS.get(d) or {}).get("points") or 0)
                   for d in c["debuffs"])
        cost = sum(int((KDEFS.get(b) or {}).get("cost") or 0)
                   for b in c["buffs"])
        if cost > earn:
            bad.append(c)
    rec("enum: 全部合法组合过 cc_check 且不透支", not bad,
        "bad=%r" % bad[:3])


def t_enum_excludes_illegal():
    keys = {_key(c) for c in COMBOS}
    # 同类超限：三条 cards 类 debuff（少弃牌/牌少两张/少出牌）同 category 互斥
    same_cat = ["cc_discard_down", "cc_hand_down", "cc_hand_play_down"]
    rec("enum: 同类超限组合被排除", _key({"debuffs": same_cat, "buffs": []})
        not in keys)
    err = RC.cc_check({"debuffs": same_cat, "buffs": [], "specialty": ""},
                      KCFG)
    rec("cc_check: 同类超限报错", bool(err), err)
    # 同轴冲突：手头紧(money 轴) × 启动资金(money 轴)
    axis = {"debuffs": ["cc_money_zero"], "buffs": ["cc_start_money"],
            "specialty": ""}
    rec("enum: 同轴冲突组合被排除", _key({"debuffs": ["cc_money_zero"],
                                          "buffs": ["cc_start_money"]})
        not in keys)
    rec("cc_check: 同轴冲突报错", bool(RC.cc_check(axis, KCFG)),
        RC.cc_check(axis, KCFG) or "")
    # 点数透支：2 点 debuff 买 4 点 buff
    overdraft = {"debuffs": ["cc_pair_tax"], "buffs": ["cc_specialty"],
                 "specialty": "pair"}
    rec("enum: 透支组合被排除",
        _key({"debuffs": ["cc_pair_tax"], "buffs": ["cc_specialty"]})
        not in keys)
    rec("cc_check: 透支报错", bool(RC.cc_check(overdraft, KCFG)),
        RC.cc_check(overdraft, KCFG) or "")
    # 偏科税缺专精依赖
    nodep = {"debuffs": ["cc_bias_tax"], "buffs": [], "specialty": "pair"}
    rec("enum: 偏科税缺专精被排除",
        _key({"debuffs": ["cc_bias_tax"], "buffs": []}) not in keys)
    rec("cc_check: 依赖缺失报错", bool(RC.cc_check(nodep, KCFG)),
        RC.cc_check(nodep, KCFG) or "")


# ---------- 流派基线与组合评估 ----------

def t_baselines():
    for arc in CA.ARCHETYPES:
        b = CA.baseline(arc, JCFG)
        rec("baseline: %s 产出基础分" % arc["id"],
            b["score"] > 0 and b["hand_type"] == arc["core"],
            "score=%r type=%r" % (b["score"], b["hand_type"]))
    econ = [a for a in CA.ARCHETYPES if a["id"] == "econ"][0]
    b = CA.baseline(econ, JCFG)
    eq(b["economy"]["money"], 44, "baseline: 经济流现金 = $4 + 囤 $40")


def t_combo_score():
    arc = [a for a in CA.ARCHETYPES if a["id"] == "flush"][0]
    base = CA.baseline(arc, JCFG)
    # 同花税打同花流派：命中 → 掉 15%
    row = CA.evaluate_combo({"debuffs": ["cc_flush_tax"], "buffs": []},
                            arc, KCFG, JCFG, base)
    eq(row["hand_type"], "flush", "combo: 同花流出牌牌型 = flush")
    rec("combo: 同花税命中同花流 → 约 -15%",
        -16.0 <= row["delta_pct"] <= -14.0, "delta=%r" % row["delta_pct"])
    eq(row["risk"], 2, "combo: 同花税单独 = 合约 Lv.2")
    # 未命中税的同花流派：分数持平、挂点照常
    row2 = CA.evaluate_combo({"debuffs": ["cc_pair_tax"], "buffs": []},
                             arc, KCFG, JCFG, base)
    eq(row2["delta_pct"], 0.0, "combo: 对子税不命中同花流 → 分数持平")
    eq(row2["points_left"], 2, "combo: 无 buff → 剩余点数 = 2")
    # 小盲无奖励：不动分数，只动过关奖励
    row3 = CA.evaluate_combo({"debuffs": ["cc_blind_small_zero"], "buffs": []},
                             arc, KCFG, JCFG, base)
    eq(row3["delta_pct"], 0.0, "combo: 小盲无奖励 → 分数持平")
    eq(row3["economy"]["reward_small"], 0, "combo: 小盲无奖励 → 小盲奖 $0")
    eq(row3["economy"]["reward_big"], 4, "combo: 大盲奖励不受影响")
    # mod 链：少一次出牌 + 多一次弃牌 buff 不能同选（同轴），改用 手牌+1
    arc_pair = [a for a in CA.ARCHETYPES if a["id"] == "pair"][0]
    base_pair = CA.baseline(arc_pair, JCFG)
    row4 = CA.evaluate_combo(
        {"debuffs": ["cc_hand_play_down"], "buffs": ["cc_hand_up"]},
        arc_pair, KCFG, JCFG, base_pair)
    eq(row4["resources"]["hands"], 3, "combo: 少一次出牌 → 3 手")
    eq(row4["resources"]["hand_size"], 9, "combo: 手牌+1 → 9 张")
    # Boss 加压：目标分乘区进经济快照
    row5 = CA.evaluate_combo({"debuffs": ["cc_boss_up"], "buffs": []},
                             arc_pair, KCFG, JCFG, base_pair)
    eq(row5["economy"]["boss_scale_pct"], 15, "combo: Boss 加压 → +15%")
    rec("combo: Boss 加压不减少单手分", row5["delta_pct"] == 0.0)


def t_combo_score_cc2():
    """CC2 第二批词条的组合评估挂点：重掷价/商店折扣/首手失手/磐石/顺子税。"""
    arc_pair = [a for a in CA.ARCHETYPES if a["id"] == "pair"][0]
    base = CA.baseline(arc_pair, JCFG)
    # 重掷税：起价 +$2 进经济快照与压力分（2×3 = 6）
    row = CA.evaluate_combo({"debuffs": ["cc_reroll_up"], "buffs": []},
                            arc_pair, KCFG, JCFG, base)
    eq(row["economy"]["reroll_price"], 2, "cc2: 重掷税 → 快照 +$2")
    eq(row["pressure"], 6.0, "cc2: 重掷税压力分 = 2×3")
    eq(row["risk"], 1, "cc2: 重掷税单独 = 合约 Lv.1")
    # 重掷降价（buff）：增益分 = 1×3
    row2 = CA.evaluate_combo({"debuffs": [], "buffs": ["cc_reroll_down"]},
                             arc_pair, KCFG, JCFG, base)
    eq(row2["economy"]["reroll_price"], -1, "cc2: 重掷降价 → 快照 -$1")
    eq(row2["benefit"], 3.0, "cc2: 重掷降价增益分 = 1×3")
    # 商店折扣（负 shop_price_pct）：增益分 = 10×0.4 = 4，分数不变
    row3 = CA.evaluate_combo({"debuffs": [], "buffs": ["cc_shop_down"]},
                             arc_pair, KCFG, JCFG, base)
    eq(row3["economy"]["shop_price_pct"], -10, "cc2: 商店折扣 → 快照 -10%")
    eq(row3["benefit"], 4.0, "cc2: 商店折扣增益分 = 10×0.4")
    eq(row3["delta_pct"], 0.0, "cc2: 商店折扣不动分数")
    # 盲注加码：不改单手的分数，只加目标分 → 全走压力折算（8×1.2 = 9.6）
    row4 = CA.evaluate_combo({"debuffs": ["cc_blind_tax"], "buffs": []},
                             arc_pair, KCFG, JCFG, base)
    eq(row4["delta_pct"], 0.0, "cc3: 盲注加码不动单手指分数")
    eq(row4["pressure"], 9.6, "cc3: 盲注加码压力分 = 8×1.2")
    # 磐石开局：固定场分数看不见 → 全走压力折算（5×3 = 15）
    row5 = CA.evaluate_combo({"debuffs": ["cc_stone5"], "buffs": []},
                             arc_pair, KCFG, JCFG, base)
    eq(row5["economy"]["start_enh"], {"stone": 5}, "cc2: 磐石 → 快照 5 张石头")
    eq(row5["pressure"], 15.0, "cc2: 磐石压力分 = 5×3")
    # 顺子税：对子流派不命中 → 分数持平（定向税口径）
    row6 = CA.evaluate_combo({"debuffs": ["cc_straight_tax"], "buffs": []},
                             arc_pair, KCFG, JCFG, base)
    eq(row6["delta_pct"], 0.0, "cc2: 顺子税不命中对子流 → 分数持平")
    # 顺子流命中 → 掉 15%
    arc_st = [a for a in CA.ARCHETYPES if a["id"] == "straight"][0]
    base_st = CA.baseline(arc_st, JCFG)
    row7 = CA.evaluate_combo({"debuffs": ["cc_straight_tax"], "buffs": []},
                             arc_st, KCFG, JCFG, base_st)
    rec("cc2: 顺子税命中顺子流 → 约 -15%",
        -16.0 <= row7["delta_pct"] <= -14.0, "delta=%r" % row7["delta_pct"])
    # 高档风险：出牌 -2 与 Boss +30%
    row8 = CA.evaluate_combo({"debuffs": ["cc_hands_down2"], "buffs": []},
                             arc_pair, KCFG, JCFG, base)
    eq(row8["resources"]["hands"], 2, "cc2: 高压双锁 → 2 手")
    eq(row8["risk"], 7, "cc2: 高压双锁 = 合约 Lv.7")
    row9 = CA.evaluate_combo({"debuffs": ["cc_boss_up30"], "buffs": []},
                             arc_pair, KCFG, JCFG, base)
    eq(row9["economy"]["boss_scale_pct"], 30, "cc2: Boss 重压 → +30%")
    # 增益族：里程碑 / 跳关津贴（需要点数——用两条高档 debuff 支付）
    row11 = CA.evaluate_combo(
        {"debuffs": ["cc_boss_up30", "cc_hands_down2"],
         "buffs": ["cc_ante_money", "cc_skip_money"]},
        arc_pair, KCFG, JCFG, base)
    eq(row11["economy"]["ante_money"], 5, "cc2: 里程碑 → 面值 $5")
    eq(row11["economy"]["skip_money_each"], 4, "cc3: 跳关津贴 → 每次 $4")
    eq(row11["risk"], 13, "cc2: 13 点合约（7+6）")
    eq(row11["buff_cost"], 6, "cc3: 里程碑(3)+跳关津贴(3)花 6 点")
    rec("cc2: 同类 boss 限 1 → 组合非法",
        RC.cc_check({"debuffs": ["cc_boss_up", "cc_boss_up30"], "buffs": [],
                     "specialty": "pair"}, KCFG) != "")


def t_pressure_cc2_weights():
    """CC2 压力/增益权重表：pack_price_pct / consumable_price_pct / start_fd /
    start_consumable / pack_discount_once / boss_kill_money 面值折算。"""
    arc = [a for a in CA.ARCHETYPES if a["id"] == "econ"][0]
    base = CA.baseline(arc, JCFG)
    row = CA.evaluate_combo(
        {"debuffs": ["cc_pack_up25", "cc_cons_up40", "cc_fd_start"],
         "buffs": []}, arc, KCFG, JCFG, base)
    eq(row["pressure"],
       round(25 * 0.12 + 40 * 0.15 + 1 * 4.0, 2),
       "cc2: 包25%+货架40%+迷眼 压力分逐项折算")
    eq(row["risk"], 3, "cc2: 三条 1 点 debuff = 合约 Lv.3")
    row2 = CA.evaluate_combo(
        {"debuffs": [], "buffs": ["cc_start_money"]}, arc, KCFG, JCFG, base)
    eq(row2["economy"]["start_money"], 6, "cc3: 启动资金 → 快照 +$6")
    eq(row2["benefit"], 9.0, "cc3: 启动资金增益分 = 6×1.5")
    row3 = CA.evaluate_combo(
        {"debuffs": [], "buffs": ["cc_start_cons"]}, arc, KCFG, JCFG, base)
    eq(row3["economy"]["start_consumable"], 1, "cc2: 开局补给 → 快照 1 张")
    eq(row3["benefit"], 4.0, "cc2: 开局补给增益分 = 1×4")
    row4 = CA.evaluate_combo(
        {"debuffs": ["cc_reward_down", "cc_interest_down"], "buffs": []},
        arc, KCFG, JCFG, base)
    eq(row4["economy"]["reward_small"], 2, "cc2: 过关缩水 → 小盲 $2")
    eq(row4["economy"]["interest_cap"], 4, "cc2: 低息 → 利息上限 $4")
    # 同类 economy 限 1：过关缩水 + 低息不能同选 → 上面组合应非法
    rec("cc2: economy 类两条 debuff 互斥",
        RC.cc_check({"debuffs": ["cc_reward_down", "cc_interest_down"],
                     "buffs": [], "specialty": "pair"}, KCFG) != "")
    # 空架 / 整架重排（CC3 调价后）：clear 进压力、refresh 进增益
    row5 = CA.evaluate_combo({"debuffs": ["cc_pack_clear"], "buffs": []},
                             arc, KCFG, JCFG, base)
    eq(row5["economy"]["pack_reroll"], "none", "空架 → 快照 none")
    eq(row5["pressure"], 8.0, "空架压力分 = 8（本局无补充包）")
    row6 = CA.evaluate_combo({"debuffs": [], "buffs": ["cc_pack_refresh"]},
                             arc, KCFG, JCFG, base)
    eq(row6["economy"]["pack_reroll"], "refresh", "整架重排 → 快照 refresh")
    eq(row6["benefit"], 6.0, "整架重排增益分 = 6")


# ---------- 审计结论函数（合成数据驱动） ----------

def _row(arc, deb, buf, value):
    return {"archetype": arc, "debuffs": deb, "buffs": buf, "value": value,
            "delta_pct": 0.0, "pressure": 0.0, "benefit": 0.0, "risk": 1,
            "buff_cost": 0, "points_left": 0, "score": 1, "score_base": 1,
            "resources": {}, "economy": {}}


def t_free_lunch():
    marg = {
        "cc_x": {"a": 0.0, "b": 0.5, "c": 1.0, "d": 0.2, "e": 0.0,
                 "f": 20.0, "g": 30.0, "h": 15.0, "i": 0.0},
        "cc_y": {"a": 20.0, "b": 18.0, "c": 22.0, "d": 19.0, "e": 21.0,
                 "f": 20.0, "g": 30.0, "h": 15.0, "i": 18.0},
        "cc_z": {"a": 0.0, "b": 30.0, "c": 28.0, "d": 26.0, "e": 24.0,
                 "f": 20.0, "g": 30.0, "h": 15.0, "i": 22.0},
    }
    out = {f["id"]: f["verdict"] for f in CA.free_lunch_check(marg)}
    eq(out["cc_x"], "free", "free-lunch: 5 流派白送 → free")
    eq(out["cc_y"], "ok", "free-lunch: 全流派有损失 → ok")
    eq(out["cc_z"], "partial", "free-lunch: 仅 1 流派白送 → partial")
    eq(out["cc_x"] and CA.free_lunch_check(marg)[0]["free_arcs"],
       ["a", "b", "c", "d", "e", "i"], "free-lunch: 白送流派清单正确")


def t_dominant_and_frequent():
    arcs = ["a", "b", "c", "d", "e", "f"]
    rows = []
    # combo X 进 a/b/c/d 的 Top2（4/6 = 67% ≥ 60% → 统治级）；Top3 高频 ≥3 票
    for i, arc in enumerate(arcs):
        rows.append(_row(arc, ["cc_x"], [], 30.0 if i < 4 else 1.0))
        rows.append(_row(arc, ["cc_y"], [], 10.0 if i < 2 else -10.0))
        # 每流派独有的填充组合（不同 key、分数错开，避免平票互相干扰）
        for j, v in enumerate((12.0, -3.0, -6.0) if i < 4 else (20.0, 5.0, 2.0)):
            rows.append(_row(arc, ["cc_f%d_%d" % (i, j)], [], v))
    dom = CA.dominant_check(rows, arcs, top=2)
    eq(len(dom), 1, "dominant: 恰好 1 个统治级组合")
    eq(dom[0]["debuffs"], ["cc_x"], "dominant: 识别出 cc_x")
    eq(dom[0]["votes"], 4, "dominant: cc_x 得 4 票（4/6 = 67%）")
    freq = CA.frequent_check(rows, arcs, top_n=3)
    eq([f["debuffs"] for f in freq], [["cc_x"]],
       "frequent: 只有 cc_x 过 ≥3 票")
    eq(freq[0]["votes"], 4, "frequent: cc_x 高频票数 = 4")
    # 每流派各选各的 → 无组合过 60% / 无 ≥3 票
    rows2 = []
    for i, arc in enumerate(arcs):
        for j, v in enumerate((30.0, 20.0, 10.0, 5.0)):
            rows2.append(_row(arc, ["cc_u%d_%d" % (i, j)], [], v))
    eq(CA.dominant_check(rows2, arcs, top=2), [], "dominant: 无组合过 60%")
    eq(CA.frequent_check(rows2, arcs, top_n=3), [], "frequent: 无 ≥3 票组合")


def t_loose_economy():
    rows = [
        {"risk": 3, "value": 20.0, "delta_pct": 0.0, "debuffs": ["cc_a"],
         "buffs": ["cc_b"]},
        {"risk": 5, "value": 20.0, "delta_pct": 0.0, "debuffs": ["cc_c"],
         "buffs": []},                                  # 风险过高 → 排除
        {"risk": 2, "value": 5.0, "delta_pct": 0.0, "debuffs": ["cc_d"],
         "buffs": []},                                  # 净值不够 → 排除
        {"risk": 2, "value": 20.0, "delta_pct": -30.0, "debuffs": ["cc_e"],
         "buffs": []},                                  # 分数大损 → 排除
    ]
    hit = CA.loose_economy_check(rows)
    eq([r["debuffs"] for r in hit], [["cc_a"]],
       "loose: 只有低风险高净值低损失组合入选")


def t_marginal_real():
    """真实数据冒烟：三条税类 debuff 的白送判定与手算一致。"""
    arc = [a for a in CA.ARCHETYPES if a["id"] == "straight"][0]
    base = CA.baseline(arc, JCFG)
    loss, row = CA.debuff_marginal("cc_pair_tax", arc, KCFG, JCFG, base, 0.0)
    eq(loss, 0.0, "marginal: 顺子流上对子税 → 损失 0（白送）")
    eq(row["delta_pct"], 0.0, "marginal: 顺子流对子税分数持平")
    arc_hc = [a for a in CA.ARCHETYPES if a["id"] == "high_card"][0]
    base_hc = CA.baseline(arc_hc, JCFG)
    # 偏科税在专精=pair 的高牌流：高牌被 ×0.9 → 损失 ≈ 10
    loss2, row2 = CA.debuff_marginal("cc_bias_tax", arc_hc, KCFG, JCFG,
                                     base_hc,
                                     CA.spec_buff_alone_delta(
                                         arc_hc, KCFG, JCFG, base_hc))
    rec("marginal: 高牌流偏科税损失 ≈ 10（专精保不了高牌）",
        8.0 <= loss2 <= 12.0, "loss=%r" % loss2)


# ---------- CLI 路径 ----------

def t_parse_combo():
    eq(CA.parse_combo("cc_a,cc_b+cc_c,cc_d"),
       {"debuffs": ["cc_a", "cc_b"], "buffs": ["cc_c", "cc_d"]},
       "parse: '+' 分隔 debuff/buff")
    eq(CA.parse_combo("cc_a, cc_b"),
       {"debuffs": ["cc_a", "cc_b"], "buffs": []},
       "parse: 无 '+' 全算 debuff（容忍空格）")
    eq(CA.parse_combo("+cc_specialty"),
       {"debuffs": [], "buffs": ["cc_specialty"]}, "parse: 空段忽略")


def _run_main(argv):
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        code = CA.main(argv)
    return code, buf.getvalue()


def t_combo_query():
    code, out = _run_main(["--combo",
                           "cc_boss_up,cc_pair_tax+cc_start_money,cc_reroll_down"])
    eq(code, 0, "combo 查询: 退出码 0")
    rec("combo 查询: 合法组合出合法性行", "合约 Lv.5" in out, out[:120])
    rec("combo 查询: 逐流派影响表齐全", all(
        ("%s" % arc["name"]) in out for arc in CA.ARCHETYPES))
    rec("combo 查询: 对子流派掉分可见", "-15.0%" in out)
    code2, out2 = _run_main(["--combo", "cc_shop_up,cc_boss_up+cc_hand_up,cc_specialty"])
    rec("combo 查询: 非法组合报 400 文案",
        code2 == 0 and "合约点不够" in out2, out2[:160])


def t_json_and_report():
    res = CA.run_audit(
        arcs=CA.ARCHETYPES[:2], combos=COMBOS[:3], cc_raw=KCFG, jcfg=JCFG)
    summary = CA.json_summary(res)
    for key in ("combos_n", "arcs_n", "tops", "free_lunch", "dominant",
                "frequent", "loose_economy", "thresholds"):
        rec("json: 摘要带 %s" % key, key in summary)
    eq(summary["combos_n"], 3, "json: 组合数透传")
    eq(summary["arcs_n"], 2, "json: 流派数透传")
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        CA.print_report(res, top_n=3)
    report = buf.getvalue()
    rec("report: 人类可读报告含流派基线/Top3/边际损失/经济检查",
        all(k in report for k in ("【流派基线】", "【每流派最优组合 Top3】",
                                  "【单条 debuff 边际损失】",
                                  "【点数经济检查】")))


def main():
    t_enum_stable()
    t_enum_legal()
    t_enum_excludes_illegal()
    t_baselines()
    t_combo_score()
    t_combo_score_cc2()
    t_pressure_cc2_weights()
    t_free_lunch()
    t_dominant_and_frequent()
    t_loose_economy()
    t_marginal_real()
    t_parse_combo()
    t_combo_query()
    t_json_and_report()
    n_pass = sum(1 for _, ok in RESULTS if ok)
    n_fail = len(RESULTS) - n_pass
    print("\n==== cc_audit_tests: PASS %d / FAIL %d / total %d ====" % (
        n_pass, n_fail, len(RESULTS)))
    sys.exit(1 if n_fail else 0)


if __name__ == "__main__":
    main()
