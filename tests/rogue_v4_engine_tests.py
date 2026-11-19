# -*- coding: utf-8 -*-
"""rogue_v4_engine_tests.py -- 肉鸽 v4 引擎批回归（2026-11-18 ROGUE-CC-V4）

覆盖（引擎侧 = gq/games/rogue_core.py；发放/记账/前端由后续批次接）：
  ① 无尽层原版 Balatro 曲线（§8）：round2sig 口径、Ante 9/12/16 golden、
     主局 Ante 1~8 逐位不变、Ante 39 溢出封顶；
  ② 多阶段 Boss 词条 phases（§9）：盲注开始拆段、每手一段、溢出浪费、
     跨段不回满、最后一段才过关、中途手数耗尽败北、战前放弃（skip）、
     phaseClears 计数、hands 不足缩段、CC/Stake 加压乘在总目标再拆段、
     重骰换 Boss 段字段重算；
  ③ v4 契约函数（§5/§11）：challenge_tier_of / difficulty_bounty_keys /
     deck_mastery_key / pure_reward_key / milestone_drop_keys /
     item_drop_pick(force)。

用法：python tests/rogue_v4_engine_tests.py   全绿退出码 0。
帮手直接 import tests/rogue_tests.py 的 mk/play/rehand（同一隔离环境：
GQ_PLAYLOG / GQ_STATE 指向临时目录，不污染生产 plays.db 与 state.json）。
"""
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "tests"))

from gq.games import rogue_core as RC  # noqa: E402
from rogue_tests import (  # noqa: E402  公共底座（Srv 隔离/受控会话帮手）
    C, H_PAIR7, H_QUADS, mk, play, rehand, raises_ve)

RESULTS = []


def rec(name, ok, detail=""):
    RESULTS.append((name, bool(ok)))
    print(("PASS " if ok else "FAIL ") + name + (("  :: " + detail) if detail else ""))


def eq(got, want, name):
    rec(name, got == want, "got=%r want=%r" % (got, want))


def _ceil_div(a, b):
    return (a + b - 1) // b


# 合成 Boss 池：只含多阶段词条（真实文件口径在 rogue_tests.t_bosses_file）。
# 池用原始行形状（带 id）——new_session(bcfg=…) 内部自己调 boss_defs 归一
HYDRA = {"the_hydra": {"id": "the_hydra", "name": "三头蛇", "effect": "phases",
                       "param": {"n": 3, "min_ante": 9}}}
HYDRA_WALL = dict(HYDRA)
HYDRA_WALL["the_wall"] = {"id": "the_wall", "name": "The Wall", "effect": "hp",
                          "param": {"hp_mult": 4, "min_ante": 2}}
HP2 = dict(HYDRA)
HP2W = dict(HYDRA_WALL)

# 受控手牌分（无小丑、1 级牌型，引擎实测写死）
SCORE_PAIR7 = 48     # 对 7：(7+7+20)×2
SCORE_QUADS = 616    # 四条 7：(7×4+60)×12


def _mk_fight(hand=None, blind_req=10 ** 9, seed=12345, pool=HP2, **over):
    """受控多阶段战场：普通受控会话挂三头蛇 + 指定总目标，段字段手动同步
    （等价 _advance_blind 里的盲注开始调用）。"""
    s = mk(hand if hand is not None else H_PAIR7, seed=seed)
    s["bossDefs"] = RC.boss_defs(pool)
    s["boss"] = "the_hydra"
    s["ante"] = 9                      # 三头蛇 min_ante=9：重骰/抽池只在无尽层
    s["endless"] = True
    s["blindNo"] = 2
    s["bossMuted"] = False
    s["blindReq"] = blind_req
    for k, v in over.items():
        s[k] = v
    RC._sync_boss_phases(s)
    return s


# ================================================================
# ① 无尽层原版曲线（v4 §8）
# ================================================================

def t_curve_golden():
    # 主局 Ante 1~8 逐位不变（B8 真实表 ×0.8，24 关全表）
    want_main = [240, 360, 480, 640, 960, 1280, 1600, 2400, 3200,
                 4000, 6000, 8000, 8800, 13200, 17600, 16000, 24000, 32000,
                 28000, 42000, 56000, 40000, 60000, 80000]
    eq([RC.blind_req(a, b) for a in range(1, 9) for b in (0, 1, 2)], want_main,
       "v4 主局 Ante 1~8 全表逐位不变（Balatro 真实值 ×BLIND_MULT）")
    # Ante 9：small=round2sig(115403)=110000；big=round2sig(165000)=160000；
    # boss=round2sig(220000)=220000；全部 ×0.8
    eq([RC.blind_req(9, b) for b in (0, 1, 2)], [88000, 128000, 176000],
       "v4 Ante 9 golden：110000/160000/220000 ×0.8（brief 锚 small=110000）")
    eq([RC.blind_req(10, b) for b in (0, 1, 2)], [448000, 672000, 880000],
       "v4 Ante 10 golden：560000/840000/1100000 ×0.8（wiki 表 560000 对齐）")
    eq([RC.blind_req(12, b) for b in (0, 1, 2)],
       [240000000, 360000000, 480000000],
       "v4 Ante 12 golden：3.0e8/4.5e8/6.0e8 ×0.8（brief 锚 small=3e8）")
    eq([RC.blind_req(16, b) for b in (0, 1, 2)],
       [688000000000000000000, 960000000000000000000,
        1360000000000000000000],
       "v4 Ante 16 golden：8.6e20/1.2e21/1.7e21 ×0.8（brief 锚 small=8.6e20）")
    # round2sig 口径：wiki 表 8 档只有下取整逐位对齐（115403→110000，
    # 四舍五入会得 120000——与 wiki 表矛盾，故按下取整实现）
    eq(RC._round2sig(115403.28167355883), 110000, "round2sig 115403→110000")
    eq(RC._round2sig(565865.0), 560000, "round2sig 565865→560000")
    eq(RC._round2sig(165000), 160000, "round2sig 165000→160000（下取整口径）")
    eq(RC._round2sig(220000), 220000, "round2sig 整值原样")
    eq([RC._endless_base(a) for a in range(9, 17)],
       [110000, 560000, 7200000, 300000000, 47000000000,
        29000000000000, 77000000000000000, 860000000000000000000],
       "round2sig 与 wiki 表 Ante 9~16 八档逐位对齐")
    # Ante 39 起 50000·f^n 溢出 double（wiki：naneinf）→ 封顶 10^300
    eq(RC._endless_base(39), RC._ENDLESS_REQ_CAP, "Ante 39 溢出封顶 10^300")
    eq(RC._endless_base(45), RC._ENDLESS_REQ_CAP, "Ante 45 仍封顶（不造 NaN）")
    eq(RC.blind_req(39, 0), RC.blind_req(45, 0), "封顶后曲线走平（可玩不崩）")
    rec("封顶值 ≥ 1e299（远超现实构筑天花板）", RC._endless_base(39) >= 10 ** 299)
    # boss_x 覆盖语义不变（基数×boss_x×0.8，不再 round2sig——原口径如此）
    eq(RC.blind_req(9, 2, 4), 352000, "v4 wall 无尽层 4×（110000×4×0.8）")
    eq(RC.blind_req(16, 2, 6), 4128000000000000000000,
       "v4 vessel Ante 16 = 8.6e20×6×0.8")
    eq(RC.blind_req(8, 2, 6), 240000, "vessel Ante 8 主局不变（50000×6×0.8）")


# ================================================================
# ② 多阶段 Boss（v4 §9）
# ================================================================

def t_phase_init():
    """盲注开始拆段：真实推进到 Ante 9 Boss（无尽普通池），段字段初始化；
    进下一关（非 Boss 位）段字段清掉（零漂移）。"""
    s = RC.new_session(20241118, "t", {}, bcfg=HP2)
    for _ in range(26):
        RC._advance_blind(s, {})
    eq((s["ante"], s["blindNo"], s["boss"]), (9, 2, "the_hydra"),
       "v4 Ante 9 Boss 抽到三头蛇（min_ante=9 只进无尽普通池）")
    eq(s["blindReq"], 176000, "v4 Ante 9 Boss 总目标 220000×0.8")
    eq((s.get("bossPhases"), s.get("bossPhase"), s.get("bossPhaseSkipped")),
       (3, 1, False), "v4 盲注开始拆 3 段")
    eq(s.get("bossPhaseLeft"), _ceil_div(176000, 3),
       "v4 每段目标 = ceil(总目标/n)（加压后总值均分）")
    eq(s["phase"], "blind", "v4 拆段后仍是盲注阶段")
    for _ in range(1):
        RC._advance_blind(s, {})
    eq((s["ante"], s["blindNo"]), (10, 0), "v4 推进到 Ante 10 小盲")
    rec("v4 非 Boss 位段字段清空（旧会话零漂移口径）",
        all(s.get(k) is None for k in
            ("bossPhases", "bossPhase", "bossPhaseLeft", "bossPhaseSkipped")),
        repr({k: s.get(k) for k in ("bossPhases", "bossPhase",
                                    "bossPhaseLeft", "bossPhaseSkipped")}))


def t_phase_fight_one_per_hand():
    """每手一段：段分打满才进下一段，最后一段清空才过关。"""
    # 总目标 144 = 3×48：一手对 7（48 分）恰好打掉一段
    s = _mk_fight(blind_req=144)
    eq((s["bossPhases"], s["bossPhase"], s["bossPhaseLeft"]), (3, 1, 48),
       "fight 拆段 3×48")
    r1 = play(s)
    eq((r1["blindCleared"], s["phase"]), (False, "blind"),
       "fight 第 1 段打掉不进店")
    eq((s["bossPhase"], s["bossPhaseLeft"]), (2, 48),
       "fight 进第 2 段且段剩余重置（新段才回满）")
    eq(s["hands"], 3, "fight hands 正常扣（本关不结束）")
    r2 = play(s)
    eq((r2["blindCleared"], s["bossPhase"]), (False, 3), "fight 进第 3 段")
    rec("fight 中途 roundScore=96 仍未过关（roundScore 不作过关判据）",
        s["roundScore"] == 96 and s["phase"] == "blind")
    rehand(s, H_PAIR7)
    r3 = play(s)
    eq((r3["blindCleared"], s["phase"]), (True, "shop"),
       "fight 最后一段清空才走现有过关流程（进店）")
    eq(s.get("phaseClears"), 1, "fight 迎战完整打完 phaseClears=1")
    eq((s.get("bossPhase"), s.get("bossPhaseLeft")), (3, 0),
       "fight 关底段状态停在最后一段清零")


def t_phase_overflow_waste():
    """溢出浪费不结转：单手分数远超段剩余时只掉一段。"""
    # 每段 300，四条 7（616）一发打掉一段、溢出 316 浪费
    s = _mk_fight(hand=H_QUADS, blind_req=900)
    eq((s["bossPhases"], s["bossPhaseLeft"]), (3, 300), "overflow 拆 3×300")
    play(s)
    eq((s["bossPhase"], s["bossPhaseLeft"]), (2, 300),
       "overflow 溢出浪费：只进 1 段，段剩余回满为新段值")
    eq(s["roundScore"], SCORE_QUADS, "overflow roundScore 照常累计（展示用）")
    rec("overflow roundScore 316<600 未到总目标不误导过关", s["roundScore"] < 900)
    play(s)                                # 第 2 段同样一发
    eq((s["bossPhase"], s["bossPhaseLeft"], s["phase"]), (3, 300, "blind"),
       "overflow 两段打掉仍在本关")
    play(s)                                # 第 3 段 → 过关
    eq((s["phase"], s.get("phaseClears")), ("shop", 1),
       "overflow 最后一段清空过关并计数")
    eq(s["roundScore"], SCORE_QUADS * 3, "overflow roundScore 累计含溢出分")


def t_phase_partial_retained():
    """部分伤害保留在段剩余里（下一手继续打同一段）；中途手数耗尽按现有
    败北流程。"""
    # 每段 700（总 2100）：四条 7（616）不足一段 → 段剩余 84；对 7（48）→ 36；
    # 再一手中段收尾溢出浪费，第 4 手打不掉 700 → 手数耗尽败北
    s = _mk_fight(hand=H_QUADS, blind_req=2100)
    eq(s["bossPhaseLeft"], 700, "partial 每段 700")
    play(s)
    eq((s["bossPhase"], s["bossPhaseLeft"], s["phase"]), (1, 84, "blind"),
       "partial 616<700：段剩余保留 84（不跨段累计、不回满）")
    rehand(s, H_PAIR7)
    play(s)
    eq(s["bossPhaseLeft"], 36, "partial 段内继续扣（36）")
    rehand(s, H_QUADS)
    play(s)
    eq((s["bossPhase"], s["bossPhaseLeft"]), (2, 700),
       "partial 段清空溢出浪费，进新段回满 700")
    rehand(s, H_PAIR7)
    r = play(s)
    eq((s["phase"], s.get("over"), r["over"]), ("over", True, True),
       "partial 手数耗尽按现有败北流程（不打折段进度）")
    eq((s["bossPhases"], s["bossPhase"], s["bossPhaseLeft"]), (3, 2, 652),
       "partial 败北时段进度原样保留（可复盘）")
    rec("partial 败北不计 phaseClears", not s.get("phaseClears"))


def t_phase_skip():
    """战前放弃分段（boss_phase_skip）：按普通 Boss 打、不拿迎战计数；
    门禁：非多阶段 / 已放弃 / 已出牌 / 非 blind 全部拒绝。"""
    # 总目标 180：普通口径 4 手对 7 累计 192 ≥ 180 过关
    s = _mk_fight(blind_req=180)
    eq(s["bossPhaseLeft"], 60, "skip 前拆段 3×60")
    RC.boss_phase_skip(s, {})
    eq((s.get("bossPhases"), s.get("bossPhaseSkipped")), (0, True),
       "skip 后 bossPhases=0 / bossPhaseSkipped=True")
    rec("skip 后段进度字段清掉",
        s.get("bossPhase") is None and s.get("bossPhaseLeft") is None,
        repr((s.get("bossPhase"), s.get("bossPhaseLeft"))))
    r1 = play(s)
    eq((r1["blindCleared"], s["roundScore"]), (False, 48),
       "skip 后按普通 Boss：48<180 照常累计不过关")
    for _ in range(2):
        rehand(s, H_PAIR7)
        play(s)
    rehand(s, H_PAIR7)
    r4 = play(s)
    eq((r4["blindCleared"], s["phase"]), (True, "shop"),
       "skip 后累计 roundScore 过关走现有流程")
    rec("skip 过关不计 phaseClears", not s.get("phaseClears"),
        repr(s.get("phaseClears")))
    # 门禁：出过牌不能再放弃；已放弃过不能重复放弃
    msg = raises_ve(RC.boss_phase_skip, s, {})
    rec("skip 非 blind 阶段拒绝（进店后）", msg is not None
        and "盲注" in msg, msg)
    s2 = _mk_fight(blind_req=180)
    play(s2)                               # 已出牌
    msg2 = raises_ve(RC.boss_phase_skip, s2, {})
    rec("skip 已出牌拒绝", msg2 is not None and "出过牌" in msg2, msg2)
    s3 = _mk_fight(blind_req=180)
    RC.boss_phase_skip(s3, {})
    msg3 = raises_ve(RC.boss_phase_skip, s3, {})
    rec("skip 重复放弃拒绝", msg3 is not None and "放弃" in msg3, msg3)
    s4 = _mk_fight(blind_req=180, boss="the_wall")
    RC._sync_boss_phases(s4)
    msg4 = raises_ve(RC.boss_phase_skip, s4, {})
    rec("skip 非多阶段 Boss 拒绝", msg4 is not None and "多阶段" in msg4, msg4)


def t_phase_clamp_hands():
    """手数不足时段数收缩（夹在 2..max(2, effective_hands)），不允许不可打
    局面；收缩后仍按段数打。"""
    ch_syn = {"synch": {"id": "synch", "name": "synch", "rules": {"hands": -2}}}
    s = _mk_fight(chDefs=ch_syn, challengeId="synch", blind_req=96)
    eq(RC.boss_phases(s), 2, "clamp hands=2 → 段数收缩为 2")
    eq((s["bossPhases"], s["bossPhaseLeft"]), (2, 48),
       "clamp 拆 2×48（总目标不变）")
    ch_syn3 = {"synch": {"id": "synch", "name": "synch", "rules": {"hands": -3}}}
    s1 = _mk_fight(chDefs=ch_syn3, challengeId="synch")
    eq(RC.boss_phases(s1), 2, "clamp hands=1 → 段数下限仍 2（brief 口径）")
    # 收缩后 2 手打完：每段 48
    s2 = _mk_fight(chDefs=ch_syn, challengeId="synch", blind_req=96, hands=2)
    r1 = play(s2)
    eq((r1["blindCleared"], s2["bossPhase"]), (False, 2), "clamp 第 1 段打掉")
    rehand(s2, H_PAIR7)
    r2 = play(s2)
    eq((r2["blindCleared"], s2["phase"]), (True, "shop"), "clamp 第 2 段过关")
    eq(s2.get("phaseClears"), 1, "clamp 迎战计数照发")
    # 坏参/非当前词条/被免疫 = 0（零漂移）
    s5 = _mk_fight()
    s5["bossDefs"] = dict(s5["bossDefs"])
    s5["bossDefs"]["the_hydra"]["param"] = {"n": 1, "min_ante": 9}
    eq(RC.boss_phases(s5), 0, "guard n=1 = 0（单段不是多阶段）")
    s5["bossDefs"]["the_hydra"]["param"] = {"n": "x"}
    eq(RC.boss_phases(s5), 0, "guard n 坏参 = 0")
    s5["bossDefs"]["the_hydra"]["param"] = {}
    eq(RC.boss_phases(s5), 0, "guard n 缺失 = 0")
    s6 = _mk_fight()
    s6["bossMuted"] = True
    eq(RC.boss_phases(s6), 0, "guard 被免疫（静音键/Chicot）= 0")
    s7 = _mk_fight()
    s7["boss"] = ""
    eq(RC.boss_phases(s7), 0, "guard 非 Boss 关 = 0")


def t_phase_cc_scale_total():
    """CC 乘区顺序：boss_scale 先乘总目标再拆段（每段 = ceil(加压后总值/n)）。
    走真实盲注开始路径（_advance_blind 里 stake_blind_req 先算总值）。"""
    kcfg = {"syncc": {"id": "syncc", "kind": "debuff", "points": 1,
                      "effect": "boss_scale", "param": {"pct": 50}}}
    s = RC.new_session(20241118, "t", {}, bcfg=HP2)
    s.update(ccDefs=kcfg, ccDebuffs=["syncc"], ccRisk=1)
    for _ in range(26):
        RC._advance_blind(s, {})
    eq((s["ante"], s["blindNo"], s["boss"]), (9, 2, "the_hydra"),
       "CC 用例推进到 Ante 9 三头蛇")
    eq(s["blindReq"], 264000, "CC boss_scale 乘在总目标上（176000×1.5）")
    eq((s["bossPhases"], s["bossPhaseLeft"]), (3, _ceil_div(264000, 3)),
       "CC 加压后均分 3 段（88000/段，不是先拆再加压）")
    # all_blind_scale 同口径（小盲/大盲/Boss 全乘）
    kcfg2 = {"syncc2": {"id": "syncc2", "kind": "debuff", "points": 1,
                        "effect": "all_blind_scale", "param": {"pct": 100}}}
    s2 = RC.new_session(20241118, "t", {}, bcfg=HP2)
    s2.update(ccDefs=kcfg2, ccDebuffs=["syncc2"], ccRisk=1)
    for _ in range(26):
        RC._advance_blind(s2, {})
    eq(s2["blindReq"], 352000, "CC all_blind_scale 乘总目标（176000×2）")
    eq(s2["bossPhaseLeft"], _ceil_div(352000, 3), "all_blind_scale 后拆段")


def t_phase_reroll_and_mute():
    """重骰换 Boss（2026-11-17 口径：商店只换预告 bossNext，进关才拆段）/
    词条免疫：段字段按当前 Boss 重算；普通 Boss 清段。"""
    s = _mk_fight(pool=HP2W, boss="the_wall", blind_req=10 ** 9, money=100)
    RC._sync_boss_phases(s)
    rec("the_wall 不是多阶段：段字段缺省",
        all(s.get(k) is None for k in
            ("bossPhases", "bossPhase", "bossPhaseLeft")), repr(s.get("bossPhases")))
    # 商店里换的是预告，不碰当前 blindReq/段字段
    s["phase"] = "shop"
    s["bossNext"] = "the_wall"
    s["boss"] = ""
    s["bossRerolls"] = 0
    out = RC.reroll_boss(s)                # 排除 the_wall → 三头蛇必中
    eq(out["to"], "the_hydra", "reroll 排除后换到三头蛇（预告）")
    eq(s.get("bossPhases"), None, "重骰预告不提前拆段")
    s["blindIndex"] = 26                   # +1 → 27 = Ante9 Boss 位
    RC._advance_blind(s, {})
    eq(s.get("boss"), "the_hydra", "进 Boss 关消费预告")
    eq((s.get("bossPhases"), s.get("bossPhase"), s.get("bossPhaseLeft")),
       (3, 1, _ceil_div(s["blindReq"], 3)), "进关后段字段按新词条拆段")
    eq(s["blindReq"], 176000, "新词条目标分按原版曲线算（110000×2×0.8）")
    s2 = _mk_fight(pool=HP2W, blind_req=10 ** 9, money=100)
    s2["phase"] = "shop"
    s2["bossNext"] = "the_hydra"
    s2["boss"] = ""
    s2["bossRerolls"] = 0
    out2 = RC.reroll_boss(s2)              # 排除 the_hydra → the_wall 必中
    eq(out2["to"], "the_wall", "reroll 从三头蛇换到普通词条")
    s2["blindIndex"] = 26
    RC._advance_blind(s2, {})
    rec("进关到普通词条后段字段清掉",
        all(s2.get(k) is None for k in
            ("bossPhases", "bossPhase", "bossPhaseLeft", "bossPhaseSkipped")),
        repr(s2.get("bossPhases")))
    # 静音键（免疫幻灵）：多阶段词条失效 = 按普通 Boss 打（清段）
    s3 = _mk_fight(blind_req=10 ** 9)
    s3["consumables"] = [{"uid": 1, "id": "mute"}]
    s3["consumableSeq"] = 2
    icfg = {"mute": {"id": "mute", "name": "mute", "kind": "spectral",
                     "effect": "boss_null", "param": {}}}
    s3["itemDefs"] = {}
    s3["cdefs"] = icfg
    RC.use_consumable(s3, {}, 1)
    eq(s3.get("bossMuted"), True, "mute 静音键生效")
    rec("mute 后段字段清掉（本关按普通 Boss 打）",
        all(s3.get(k) is None for k in
            ("bossPhases", "bossPhase", "bossPhaseLeft")), repr(s3.get("bossPhases")))

# ================================================================
# ③ v4 契约函数（发放/记账在编排层）
# ================================================================

def _stake_snapshot(num, sid="synst"):
    return {sid: {"id": sid, "num": num, "name": "S", "desc": "",
                  "effect": "stake_mods", "param": {}, "color": "#fff"}}


def _ch_snapshot(tier, chid="synch", goal=None):
    d = {"id": chid, "name": "C", "tier": tier}
    if goal:
        d["goal"] = goal
    return {chid: d}


def t_contract_tier_of():
    eq(RC.challenge_tier_of({}), "normal", "tier_of 无挑战 = normal")
    eq(RC.challenge_tier_of({"chDefs": _ch_snapshot("gold"),
                             "challengeId": "synch"}), "gold",
       "tier_of 读 chDefs 快照 tier 字段")
    eq(RC.challenge_tier_of({"chDefs": _ch_snapshot("bronze"),
                             "challengeId": "synch"}), "bronze",
       "tier_of bronze 档")
    eq(RC.challenge_tier_of({"chDefs": _ch_snapshot("rainbow"),
                             "challengeId": "synch"}), "rainbow",
       "tier_of rainbow 档")
    eq(RC.challenge_tier_of({"chDefs": _ch_snapshot(""),
                             "challengeId": "synch"}), "normal",
       "tier_of 无 tier 字段 = normal（旧快照零漂移）")
    eq(RC.challenge_tier_of({"chDefs": _ch_snapshot("diamond"),
                             "challengeId": "synch"}), "normal",
       "tier_of 词表外档位 = normal")


def t_contract_bounty():
    # ① 金赌注重复津贴：cleared3 且 num==7；非金赌注 / 未打穿不发
    s = mk([C(7, 0)], stakeDefs=_stake_snapshot(7, "gold"), stakeId="gold",
           cleared3=True)
    eq(RC.difficulty_bounty_keys(s), [("bounty:stake:7", 150)],
       "bounty 金赌注 +150/次")
    s_red = mk([C(7, 0)], stakeDefs=_stake_snapshot(1, "red"), stakeId="red",
               cleared3=True)
    eq(RC.difficulty_bounty_keys(s_red), [], "bounty 非金赌注不发")
    s_nc = mk([C(7, 0)], stakeDefs=_stake_snapshot(7, "gold"), stakeId="gold")
    eq(RC.difficulty_bounty_keys(s_nc), [], "bounty 未打穿主局不发")
    # ② 挑战档位津贴（clear3 目标达成 = cleared3）
    for tier, pts in (("silver", 80), ("gold", 200), ("rainbow", 400)):
        sc = mk([C(7, 0)], chDefs=_ch_snapshot(tier, goal={"type": "clear3"}),
                challengeId="synch", cleared3=True)
        eq(RC.difficulty_bounty_keys(sc),
           [("bounty:challenge:synch", pts)], "bounty 挑战 %s +%d/次" % (tier, pts))
    sc_bronze = mk([C(7, 0)], chDefs=_ch_snapshot("bronze",
                                                goal={"type": "clear3"}),
                   challengeId="synch", cleared3=True)
    eq(RC.difficulty_bounty_keys(sc_bronze), [],
       "bounty 铜/普通档挑战无津贴（首通层管）")
    sc_undone = mk([C(7, 0)], chDefs=_ch_snapshot("gold", goal={"type": "clear3"}),
                   challengeId="synch")
    eq(RC.difficulty_bounty_keys(sc_undone), [],
       "bounty 挑战目标未达成不发")
    # ③ 合约津贴：cc_risk>=6 且 depth>=4，+20×risk/次
    def _cc_sess(risk, depth):
        return mk([C(7, 0)], ccRisk=risk, depth=depth,
                  ccDebuffs=["a", "b"], ccDefs={})
    eq(RC.difficulty_bounty_keys(_cc_sess(6, 4)), [("bounty:cc:6", 120)],
       "bounty 合约 Lv6 +120/次")
    eq(RC.difficulty_bounty_keys(_cc_sess(9, 4)), [("bounty:cc:9", 180)],
       "bounty 合约 Lv9 +180/次")
    eq(RC.difficulty_bounty_keys(_cc_sess(13, 10)), [("bounty:cc:13", 260)],
       "bounty 合约 Lv13 +260/次")
    eq(RC.difficulty_bounty_keys(_cc_sess(5, 4)), [],
       "bounty 合约 Lv5 不发（首通层管）")
    eq(RC.difficulty_bounty_keys(_cc_sess(6, 3)), [],
       "bounty 合约 depth<4 不发（与首通同一条深度线）")
    # ④ 组合：三来源同时命中全部返回；认输恒空表
    s_all = mk([C(7, 0)], stakeDefs=_stake_snapshot(7, "gold"), stakeId="gold",
               chDefs=_ch_snapshot("gold", goal={"type": "clear3"}),
               challengeId="synch", cleared3=True,
               ccRisk=6, depth=9, ccDebuffs=["a"], ccDefs={})
    eq(RC.difficulty_bounty_keys(s_all),
       [("bounty:stake:7", 150), ("bounty:challenge:synch", 200),
        ("bounty:cc:6", 120)], "bounty 三来源叠加全部返回")
    eq(RC.difficulty_bounty_keys(s_all, conceded=True), [],
       "bounty 认输恒空表")


def t_contract_deck_pure_milestone():
    # 牌组精通
    eq(RC.deck_mastery_key({"cleared3": True, "deckId": "blue"}),
       "deck:blue", "deck_mastery 打穿主局按开局牌组发 key")
    eq(RC.deck_mastery_key({"deckId": "blue"}), "",
       "deck_mastery 未打穿 = 空")
    eq(RC.deck_mastery_key({"cleared3": True}), "",
       "deck_mastery 无 deckId（旧会话）= 空")
    eq(RC.DECK_MASTERY_PTS, 30, "DECK_MASTERY_PTS=30（契约常量）")
    # 纯净局
    eq(RC.pure_reward_key({"cleared3": True}), "pure",
       "pure_reward 白赌注+无挑战+无合约+无道具 = pure")
    eq(RC.pure_reward_key({}), "", "pure_reward 未打穿 = 空")
    s_ch = mk([C(7, 0)], chDefs=_ch_snapshot("normal"), challengeId="synch",
              cleared3=True)
    eq(RC.pure_reward_key(s_ch), "", "pure_reward 带挑战 = 非纯净")
    s_cc = mk([C(7, 0)], ccDebuffs=["a"], ccDefs={}, cleared3=True)
    eq(RC.pure_reward_key(s_cc), "", "pure_reward 带合约 = 非纯净")
    s_item = mk([C(7, 0)], cleared3=True, itemId="it1",
                itemDefs={"it1": {"id": "it1", "effect": "hand_size",
                                  "param": {}}})
    eq(RC.pure_reward_key(s_item), "", "pure_reward 带道具 = 非纯净")
    s_stake = mk([C(7, 0)], stakeDefs=_stake_snapshot(1, "red"),
                 stakeId="red", cleared3=True)
    eq(RC.pure_reward_key(s_stake), "", "pure_reward 非白赌注 = 非纯净")
    eq(RC.PURE_REWARD_PTS, 100, "PURE_REWARD_PTS=100（契约常量）")
    # 深度里程碑
    eq(RC.milestone_drop_keys({"depth": 7}), [], "milestone depth<8 空")
    eq(RC.milestone_drop_keys({"depth": 8}), [("drop:8", 8)],
       "milestone depth=8 → drop:8")
    eq(RC.milestone_drop_keys({"depth": 13}), [("drop:8", 8), ("drop:12", 12)],
       "milestone depth=13 → 8+12")
    eq(RC.milestone_drop_keys({"depth": 16}),
       [("drop:8", 8), ("drop:12", 12), ("drop:16", 16)],
       "milestone depth≥16 → 三档全给（去重由编排层查 rogue_rewards）")


def t_contract_force_drop():
    """item_drop_pick(force=True)：不掷掉落率直接出道具；force=False 维持
    原掉落率口径。"""
    table = {"i1": {"id": "i1", "name": "i1", "effect": "hand_size",
                    "param": {}, "rarity": "common", "droppable": True},
             "i2": {"id": "i2", "name": "i2", "effect": "discards",
                    "param": {}, "rarity": "uncommon", "droppable": True}}
    miss = [sd for sd in range(1, 201)
            if not RC.item_drop_pick({"seed": sd}, table, force=True)]
    eq(miss, [], "force=True 连续 200 个 seed 必出道具（不掷掉落率）")
    eq(RC.item_drop_pick({"seed": 1}, {"i0": {"id": "i0", "droppable": False}},
                         force=True), "",
       "force=True 池空仍返回空串（编排层兜底）")
    # force=False：找一个过不了掉落率的 seed——同一 seed force=True 出道具
    s_no = None
    for sd in range(1, 201):
        if not RC.item_drop_pick({"seed": sd}, table):
            s_no = sd
            break
    rec("force=False 掉落率口径仍在（200 seed 内有未掉样本）", s_no is not None,
        repr(s_no))
    if s_no is not None:
        got = RC.item_drop_pick({"seed": s_no}, table, force=True)
        rec("同一 seed force=True 直接出道具（skip 掉落率）", got in ("i1", "i2"),
            repr(got))
    # 掉落率本身不变：force=False 命中率 ≈ 15%（普通局，±10% 容差）
    hits = sum(1 for sd in range(1000) if RC.item_drop_pick({"seed": sd}, table))
    rec("force=False 普通局掉落率仍 ~15%（旧口径零漂移）",
        50 <= hits <= 250, "%d/1000" % hits)


def main():
    t_curve_golden()
    t_phase_init()
    t_phase_fight_one_per_hand()
    t_phase_overflow_waste()
    t_phase_partial_retained()
    t_phase_skip()
    t_phase_clamp_hands()
    t_phase_cc_scale_total()
    t_phase_reroll_and_mute()
    t_contract_tier_of()
    t_contract_bounty()
    t_contract_deck_pure_milestone()
    t_contract_force_drop()
    n_pass = sum(1 for _, ok in RESULTS if ok)
    n_fail = len(RESULTS) - n_pass
    print("\n==== rogue_v4_engine_tests: PASS %d / FAIL %d / total %d ====" % (
        n_pass, n_fail, len(RESULTS)))
    sys.exit(1 if n_fail else 0)


if __name__ == "__main__":
    main()
