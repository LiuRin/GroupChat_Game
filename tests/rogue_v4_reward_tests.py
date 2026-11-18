# -*- coding: utf-8 -*-
"""rogue_v4_reward_tests.py -- 肉鸽 v4 奖励/成就批回归（2026-11-18，ROGUE-CC-V4
§2 成就五档 / §5 首通与重复 / §6 状态 API / §9 多阶段 Boss 编排 / §11 其他奖励）

覆盖：
  发放矩阵：金赌注局 = 首通 220 + bounty 150；银挑战局 = 首通 + bounty 80；
  金/彩虹挑战 = 只有 bounty（首通取消）；CC Lv6 局 = 20×risk（首通取消）；
  重复通关首通不再发但 bounty 照发；认输全无。
  牌组精通 / 纯净局：首次发、二次不发；非 cleared3 不发。
  多阶段迎战 bonus：phaseClears=2 → +60（kind=phase）。
  深度里程碑保底道具：只发第一个未领里程碑、记 drop:8 与库存 +1；普通掉落
  已出则本局不再保底。
  成就五档：构造 st 触发 rg_hand1e10 / rg_chal_bronze / rg_cc_risk9 /
  rg_endless10 / rg_deck_all / rg_pure / rg_stake_crown；铜以上 id 全在
  NAMEPLATE_IDS。
  状态 API：/api/rogue/rewards 匿名 403 + 登录形状；challenges/stakes 行带
  tier/first_pts/repeat_pts；bossphase 非多阶段 Boss 400。

用法：python tests/rogue_v4_reward_tests.py   全绿退出码 0。
帮手复用 tests/rogue_tests.py 的隔离环境（GQ_STATE/GQ_PLAYLOG 指临时目录）与
_FakeHandler/_sticker_ids/_write_gate_state——import 它即完成隔离，不复制一份。
"""
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))  # 项目根
sys.path.insert(0, ROOT)

# 先隔离再 import（rogue_tests 在 import 期把 env 指到它自己的临时目录，
# 一切 gq.* 都在那之后加载——本套件不另设 env，避免两份临时目录打架）。
sys.path.insert(0, os.path.join(ROOT, "tests"))
import rogue_tests as RT  # noqa: E402  隔离 env + 帮手（见模块 docstring）

from gq.points import (ACH_TIERS, NAMEPLATE_IDS, check_ach,  # noqa: E402
                       pass_record)

RC = RT.RC
RG = RT.RG

RESULTS = []


def rec(name, ok, detail=""):
    RESULTS.append((name, bool(ok)))
    print(("PASS " if ok else "FAIL ") + name + (("  :: " + detail) if detail else ""))


def eq(got, want, name):
    rec(name, got == want, "got=%r want=%r" % (got, want))


# ---------- 帮手 ----------

def _gate(pid):
    """给现有隔离 state 增加一个注册通行证（幂等：已存在不覆盖——多次开局
    复用同一 pid 时不得清掉已发放的 rogue_rewards/pts/st；owned 给满 40 张
    真实贴纸过开局门槛）。"""
    with RT.LOCK:
        data = RT.load_state()
        data.setdefault("users", {})["u_" + pid] = {"pass": pid}
        passes = data.setdefault("passes", {})
        if pid not in passes or not isinstance(passes[pid], dict):
            passes[pid] = {"pts": 0, "owned": RT._sticker_ids()[:40], "st": {}}
        passes[pid].setdefault("owned", RT._sticker_ids()[:40])
        RT.save_state(data)


def _rec_of(pid):
    with RT.LOCK:
        data = RT.load_state()
        return dict(data["passes"][pid])


def _ledger(cat):
    from gq.store import today
    with RT.LOCK:
        data = RT.load_state()
    days = (data.get("economyLedger") or {}).get("Days") or {}
    row = (days.get(today()) or {}).get(cat) or {}
    return int(row.get("Issued") or 0)


def _route_sess(pid, **payload):
    """走真实 rogue_new 开局（门槛/池/会话注册全走线上路径），返回会话。"""
    _gate(pid)
    h = RT._FakeHandler()
    RG.rogue_new(h, dict({"pass": pid, "sig": RT.sign(pid)}, **payload))
    eq(h.code, 200, "route 开局 200（%s %s）" % (pid, payload))
    tok = (h.body or {}).get("token")
    with RT.LOCK:
        data = RT.load_state()
        s = RG._sessions(data).get(tok)
        RT.save_state(data)
    return s


def _mk_sess(pid, seed=42, **kw):
    """直接构造引擎会话（绕开局路由，便于注入自定义 tier 挑战/字段）。"""
    s = RC.new_session(seed, "tok-" + pid, RT.CFG, **kw)
    s["pid"] = pid
    return s


def _settle(s, conceded=False):
    """真实结算路径（与线上 _settle_over 同一入口；返回 gain）。"""
    with RT.LOCK:
        data = RT.load_state()
        s["phase"] = "over"
        s["over"] = True
        gain = RG._settle_over(data, s, conceded=conceded)
        RT.save_state(data)
    return gain


def _tier_chcfg(tier, pts=100):
    """带 tier 的自定义挑战配置（数据文件的 tier 由并行批补，测试用注入的
    chDefs 快照先行验证 bounty 分档——challenge_tier_of 读快照，不写死映射）。"""
    cid = "ch_t_" + tier
    return {cid: {"id": cid, "name": "测试·%s" % tier, "desc": "",
                  "reward_pts": pts, "tier": tier,
                  "goal": {"type": "clear3"}}}


def _lines(s):
    return s.get("rewards") or []


# ---------- 发放矩阵 ----------

def t_bounty_stake_gold():
    """金赌注局：首通 220（kind=first）+ bounty 150（kind=bounty）+ 牌组精通
    30（kind=mastery）；账本 rogue_rewards=220 / rogue_bounty=180 分开对账。"""
    _gate("rv1")
    led_rw, led_bt = _ledger("rogue_rewards"), _ledger("rogue_bounty")
    s = _route_sess("rv1", stake="gold")
    s["cleared3"] = True                     # 打穿主局（Ante 8 Boss 击破口径）
    s["ante"] = 8
    s["blindNo"] = 2
    _settle(s)
    eq(_lines(s), [
        {"key": "stake:7", "pts": 220, "first": True, "kind": "first"},
        {"key": "bounty:stake:7", "pts": 150, "first": True, "kind": "bounty"},
        {"key": "deck:normal", "pts": 30, "first": True, "kind": "mastery"},
    ], "金赌注局 rewards 行形状（first+bounty+mastery）")
    r = _rec_of("rv1")
    eq(r.get("rogue_rewards"),
       {"stake:7": 1, "deck:normal": 1}, "金赌注局 rogue_rewards 记 key（bounty 不记）")
    eq(r.get("pts"), 400, "金赌注局积分直发合计 220+150+30")
    eq(_ledger("rogue_rewards") - led_rw, 220, "账本 rogue_rewards 只记首通")
    eq(_ledger("rogue_bounty") - led_bt, 180, "账本 rogue_bounty 记津贴+精通")


def t_bounty_challenge_tiers():
    """银挑战局 = 首通 + 80；金/彩虹挑战 = 只有 bounty（首通取消、key 不记）。"""
    _gate("rv2")
    # silver：首通 100（kind=first）+ bounty 80 + 精通 30
    s = _mk_sess("rv2", chcfg=_tier_chcfg("silver"), challenge="ch_t_silver")
    s["cleared3"] = True
    _settle(s)
    eq(_lines(s), [
        {"key": "challenge:ch_t_silver", "pts": 100, "first": True, "kind": "first"},
        {"key": "bounty:challenge:ch_t_silver", "pts": 80, "first": True,
         "kind": "bounty"},
        {"key": "deck:normal", "pts": 30, "first": True, "kind": "mastery"},
    ], "银挑战局 rewards 行形状（首通+80 津贴）")
    eq(_rec_of("rv2").get("rogue_rewards"),
       {"challenge:ch_t_silver": 1, "deck:normal": 1}, "银挑战局记首通 key")
    # gold：只有 bounty 200（首通取消，challenge key 不记）
    s = _mk_sess("rv2", chcfg=_tier_chcfg("gold", pts=150),
                 challenge="ch_t_gold")
    s["cleared3"] = True
    _settle(s)
    eq(_lines(s), [
        {"key": "bounty:challenge:ch_t_gold", "pts": 200, "first": True,
         "kind": "bounty"},
    ], "金挑战局只有 bounty（无首通行）")
    eq("challenge:ch_t_gold" in (_rec_of("rv2").get("rogue_rewards") or {}),
       False, "金挑战局不记首通 key（之后补数据降档仍可领）")
    # rainbow：只有 bounty 400
    s = _mk_sess("rv2", chcfg=_tier_chcfg("rainbow", pts=150),
                 challenge="ch_t_rainbow")
    s["cleared3"] = True
    _settle(s)
    eq(_lines(s), [
        {"key": "bounty:challenge:ch_t_rainbow", "pts": 400, "first": True,
         "kind": "bounty"},
    ], "彩虹挑战局只有 bounty 400")


def t_bounty_cc_lv6():
    """CC Lv6 局 = 20×risk（120），首通取消（cc:5 key 不占）；Lv5 局仍可领
    首通 200（key 未被 Lv6 占用）。"""
    _gate("rv3")
    led_bt = _ledger("rogue_bounty")
    s = _route_sess("rv3", cc={"debuffs": ["cc_joker_slot_down",
                                            "cc_discard_down"],
                               "buffs": [], "specialty": ""})
    with RT.LOCK:
        data = RT.load_state()
        eq(RC.cc_risk(s), 6, "合约 Lv.6 开局")
        RT.save_state(data)
    s["depth"] = 6
    _settle(s)
    eq(_lines(s), [
        {"key": "bounty:cc:6", "pts": 120, "first": True, "kind": "bounty"},
    ], "CC Lv6 局只有津贴 20×6（首通取消）")
    eq(_rec_of("rv3").get("rogue_rewards") or {}, {}, "Lv6 局不记 cc:5 首通 key")
    eq(_ledger("rogue_bounty") - led_bt, 120, "Lv6 津贴入 rogue_bounty")
    # Lv5：首通保留（+200 记 cc:5），无津贴（risk<6）
    s = _route_sess("rv3", cc={"debuffs": ["cc_boss_up", "cc_discard_down"],
                               "buffs": [], "specialty": ""})
    s["depth"] = 9
    _settle(s)
    eq(_lines(s), [
        {"key": "cc:5", "pts": 200, "first": True, "kind": "first"},
    ], "Lv5 局首通 200 保留（无津贴）")
    eq((_rec_of("rv3").get("st") or {}).get("rogue_cc_risk_best"), 6,
       "st rogue_cc_risk_best=6")


def t_repeat_first_not_reissued():
    """重复通关：首通行 first=False 只展示不发，bounty 照发。"""
    _gate("rv4")
    led_rw, led_bt = _ledger("rogue_rewards"), _ledger("rogue_bounty")
    s = _route_sess("rv4", stake="gold")
    s["cleared3"] = True
    s["ante"] = 8
    s["blindNo"] = 2
    _settle(s)                                  # 首通：220 + 150 + 精通 30
    s = _route_sess("rv4", stake="gold")
    s["cleared3"] = True
    s["ante"] = 8
    s["blindNo"] = 2
    _settle(s)                                  # 重复：只 bounty 150
    eq(_lines(s), [
        {"key": "stake:7", "pts": 220, "first": False, "kind": "first"},
        {"key": "bounty:stake:7", "pts": 150, "first": True, "kind": "bounty"},
    ], "重复通关 rewards 行形状（first=False + bounty 照发）")
    eq(_ledger("rogue_rewards") - led_rw, 220, "重复局 rogue_rewards 不再发")
    eq(_ledger("rogue_bounty") - led_bt, 150 + 30 + 150,
       "重复局 rogue_bounty：首局 150+30 + 重复局 150")


def t_concede_nothing():
    """认输：无首通、无 bounty、无精通/纯净、不记 key 不写 st。"""
    _gate("rv5")
    led_rw, led_bt = _ledger("rogue_rewards"), _ledger("rogue_bounty")
    s = _route_sess("rv5", stake="gold")
    _settle(s, conceded=True)
    eq(_lines(s), [], "认输无 rewards 行")
    r = _rec_of("rv5")
    rec("认输不建 rogue_rewards", "rogue_rewards" not in r)
    eq(_ledger("rogue_rewards") - led_rw, 0, "认输 rogue_rewards 账本不动")
    eq(_ledger("rogue_bounty") - led_bt, 0, "认输 rogue_bounty 账本不动")
    st = r.get("st") or {}
    rec("认输不写 RW/v4 st 键（best_depth/max_hand 基础埋点除外）",
        not any(k for k in st
                if k not in ("rogue_best_depth", "rogue_max_hand")), repr(st))


# ---------- 牌组精通 / 纯净局 ----------

def t_mastery_and_pure():
    """纯净局（白赌注）打穿主局：精通 +30 与纯净 +100 首次发、二次不发；
    非 cleared3 不发。"""
    _gate("rv6")
    s = _route_sess("rv6")                      # 白赌注 + 无挑战/合约/道具
    s["cleared3"] = True
    _settle(s)
    eq(_lines(s), [
        {"key": "deck:normal", "pts": 30, "first": True, "kind": "mastery"},
        {"key": "pure", "pts": 100, "first": True, "kind": "pure"},
    ], "纯净局精通+纯净首发行")
    eq(_rec_of("rv6").get("rogue_rewards"),
       {"deck:normal": 1, "pure": 1}, "精通/纯净记 key")
    eq((_rec_of("rv6").get("st") or {}).get("rogue_pure_clear"), 1,
       "st rogue_pure_clear=1")
    # 二次通关：精通/纯净都不再发
    s = _route_sess("rv6")
    s["cleared3"] = True
    _settle(s)
    eq(_lines(s), [], "二次通关无精通/纯净行")
    # 非 cleared3：都不发
    s = _route_sess("rv6")
    s["depth"] = 5
    _settle(s)
    eq(_lines(s), [], "非 cleared3 无精通/纯净行")
    eq((_rec_of("rv6").get("st") or {}).get("rogue_deck_clear_n"), 1,
       "st rogue_deck_clear_n 只算打穿主局")


# ---------- 多阶段迎战 bonus ----------

def t_phase_clears_bonus():
    """多阶段迎战：phaseClears=2 → +60，行 kind=phase；0 → 无行。"""
    _gate("rv7")
    led_bt = _ledger("rogue_bounty")
    s = _route_sess("rv7", stake="gold")
    s["cleared3"] = True
    s["phaseClears"] = 2
    _settle(s)
    eq([x for x in _lines(s) if x.get("kind") == "phase"],
       [{"key": "phase", "pts": 60, "first": True, "kind": "phase"}],
       "phaseClears=2 → +60 行")
    eq(_ledger("rogue_bounty") - led_bt, 150 + 30 + 60,
       "迎战奖励入 rogue_bounty（津贴150+精通30+迎战60）")
    # phaseClears=0：无 phase 行
    s = _route_sess("rv7", stake="gold")
    s["cleared3"] = True
    _settle(s)
    eq([x for x in _lines(s) if x.get("kind") == "phase"], [],
       "phaseClears=0 无 phase 行")
    eq(_ledger("rogue_bounty") - led_bt, 150 + 30 + 60 + 150,
       "两局 bounty 合计（首局 150+30+60 + 重复局 150）")


def t_crown_stake_cc_st():
    """金赌注 + 合约 Lv5 同局打穿 → rogue_crown_stake_cc=1；差一档不触发。"""
    _gate("rv8")
    s = _route_sess("rv8", stake="gold",
                    cc={"debuffs": ["cc_boss_up", "cc_discard_down"],
                        "buffs": [], "specialty": ""})
    eq(RC.cc_risk(s), 5, "合约 Lv.5 + 金赌注开局")
    s["cleared3"] = True
    _settle(s)
    eq((_rec_of("rv8").get("st") or {}).get("rogue_crown_stake_cc"), 1,
       "金赌注+Lv5 同局打穿 → crown 埋点")
    # 蓝赌注 + Lv5：不触发
    s = _route_sess("rv8", stake="blue",
                    cc={"debuffs": ["cc_boss_up", "cc_discard_down"],
                        "buffs": [], "specialty": ""})
    s["cleared3"] = True
    _settle(s)
    eq((_rec_of("rv8").get("st") or {}).get("rogue_crown_stake_cc"), 1,
       "蓝赌注不追加（值不变）")


# ---------- 深度里程碑保底道具 ----------

def t_milestone_drop():
    """depth 20 的局：只发第一个未领里程碑（drop:8），记 key + 库存 +1；
    drop:12/16 不动；普通随机掉落已出则本局不再保底；下一局轮到 drop:12。"""
    _gate("rv9")
    defs = RC.item_defs(RG._ICFG or {})
    # 普通 15% 掉率不出的 seed（探针与会话同一 rand 流：白赌注 difficulty 0；
    # seed 0 是 falsy 值，引擎 item_drop_pick 视为无种子，扫描时跳过）
    seed = RT._scan_seed(lambda x: x and not RC.item_drop_pick({"seed": x}, defs))
    s = _mk_sess("rv9", seed=seed)
    s["depth"] = 20
    _settle(s)
    inv = _rec_of("rv9").get("rogue_items") or {}
    eq(sum(inv.values()), 1, "里程碑保底库存 +1")
    rec("掉的是现行表内 droppable 道具",
        s.get("dropId") in defs and defs[s["dropId"]].get("droppable"),
        repr(s.get("dropId")))
    claimed = _rec_of("rv9").get("rogue_rewards") or {}
    eq(claimed.get("drop:8"), 1, "drop:8 记 key（到达即领）")
    rec("drop:12/16 不提前记", "drop:12" not in claimed and "drop:16" not in claimed,
        repr(claimed))
    eq([x for x in _lines(s) if x.get("kind")], [], "里程碑不进 rewards 行（走 drop）")
    # 普通掉落已出：本局不再保底、不记 key
    seed2 = RT._scan_seed(lambda x: x and bool(RC.item_drop_pick({"seed": x}, defs)))
    s = _mk_sess("rv9", seed=seed2)
    s["depth"] = 20
    _settle(s)
    claimed2 = _rec_of("rv9").get("rogue_rewards") or {}
    rec("普通掉落已出则不保底（drop:12 不记）", "drop:12" not in claimed2,
        repr(claimed2))
    rec("普通掉落进库存（总数 +1）", sum((_rec_of("rv9").get("rogue_items") or {}).values()) == 2)
    # 下一局（普通不出）：轮到 drop:12
    s = _mk_sess("rv9", seed=seed)
    s["depth"] = 20
    _settle(s)
    claimed3 = _rec_of("rv9").get("rogue_rewards") or {}
    eq(claimed3.get("drop:12"), 1, "下一局轮到 drop:12")
    rec("drop:16 仍未领", "drop:16" not in claimed3, repr(claimed3))


# ---------- 成就五档 ----------

def t_achievements_five_tiers():
    """构造 st 触发新成就；铜以上 id 全在 NAMEPLATE_IDS；幂等。"""
    data = {"users": {"u_rv10": {"pass": "rv10"}}}
    r = pass_record(data, "rv10")

    def unlocked(st_over):
        r.setdefault("st", {}).update(st_over)
        return check_ach(data, "rv10", r)

    got = unlocked({"rogue_max_hand": 10 ** 10,
                    "rogue_chal_tier_n": {"bronze": 6},
                    "rogue_cc_risk_best": 9,
                    "rogue_best_depth": 30,
                    "rogue_deck_clear_n": 16,
                    "rogue_pure_clear": 1,
                    "rogue_crown_stake_cc": 1})
    for name in ("百亿俱乐部", "青铜挑战赛", "风险鉴赏家", "加班狂魔",
                 "全牌组制霸", "纯净主义者", "戴冠上桌"):
        rec("成就「%s」触发" % name, name in got, repr(got))
    # 边界：差一格不出新成就（旧低阈值成就照常触发，只断言本批 7 枚不在列）
    data2 = {"users": {"u_rv10b": {"pass": "rv10b"}}}
    r2 = pass_record(data2, "rv10b")
    r2.setdefault("st", {}).update({"rogue_max_hand": 10 ** 10 - 1,
                                    "rogue_chal_tier_n": {"bronze": 5},
                                    "rogue_cc_risk_best": 8,
                                    "rogue_best_depth": 29,
                                    "rogue_deck_clear_n": 15,
                                    "rogue_pure_clear": 0,
                                    "rogue_crown_stake_cc": 0})
    got2 = check_ach(data2, "rv10b", r2)
    for name in ("百亿俱乐部", "青铜挑战赛", "风险鉴赏家", "加班狂魔",
                 "全牌组制霸", "纯净主义者", "戴冠上桌"):
        rec("边界差一格不出「%s」" % name, name not in got2, repr(got2))
    # 幂等：重复 check 不再播报
    eq(check_ach(data, "rv10", r), [], "成就幂等")
    # 档位映射：铜以上 id 全部在 NAMEPLATE_IDS 且 ACH_TIERS 有档
    ids = ["rg_hand1e10", "rg_stake_green", "rg_stake_purple", "rg_stake_gold",
           "rg_stake_crown", "rg_chal_bronze", "rg_chal_silver", "rg_chal_gold",
           "rg_chal_rainbow", "rg_cc_risk3", "rg_cc_risk5", "rg_cc_risk9",
           "rg_cc_risk13", "rg_endless5", "rg_endless10", "rg_endless11",
           "rg_endless12", "rg_deck_all", "rg_pure",
           "rg_hand1e14", "rg_hand1e20", "rg_hand1e24"]
    for i in ids:
        rec("铭牌表含 %s（铜以上可佩戴）" % i, i in NAMEPLATE_IDS)
        rec("档位表含 %s" % i, i in ACH_TIERS)
    eq(ACH_TIERS["rg_hand1e10"], "bronze", "1e10 档位铜")
    eq(ACH_TIERS["rg_stake_crown"], "rainbow", "crown 档位彩虹")
    eq(ACH_TIERS["rg_endless12"], "rainbow", "endless12 档位彩虹")
    eq(ACH_TIERS["rg_pure"], "silver", "pure 档位银")
    eq(ACH_TIERS["rg_deck_all"], "gold", "deck_all 档位金")
    eq(ACH_TIERS["rg_hand1e14"], "silver", "1e14 维持银（不动）")


# ---------- 状态 API ----------

def t_api_rewards():
    """/api/rogue/rewards：匿名 403；登录后 claimed 原样展开 + progress 池统计
    （池动态：当前数据 tier 缺失 = 33，补完金/彩虹后 = 26）。"""
    h = RT._FakeHandler()
    RG.rogue_rewards(h, {})
    eq(h.code, 403, "rewards 匿名 403")
    rec("403 文案带身份引导", "通行证" in str((h.body or {}).get("error")),
        repr(h.body))
    _gate("rv11")
    with RT.LOCK:
        data = RT.load_state()
        data["passes"]["rv11"]["rogue_rewards"] = {
            "stake:1": 1, "challenge:the_omelette": 1, "cc:5": 1,
            "drop:8": 1, "pure": 1, "deck:normal": 1, "bogus:key": 1}
        data["passes"]["rv11"]["pts"] = 777
        RT.save_state(data)
    h = RT._FakeHandler()
    RG.rogue_rewards(h, {"pass": "rv11", "sig": RT.sign("rv11")})
    eq(h.code, 200, "rewards 登录 200")
    b = h.body or {}
    eq(b.get("claimed"), {"stake:1": 1, "challenge:the_omelette": 1, "cc:5": 1,
                          "drop:8": 1, "pure": 1, "deck:normal": 1, "bogus:key": 1},
       "claimed 原样展开（drop/pure/deck 都带）")
    pool = RG._first_pool()
    got = sum(1 for k in pool if b["claimed"].get(k))
    eq(b.get("progress"), {"got": got, "total": len(pool), "left": len(pool) - got},
       "progress 按首通池统计（drop/pure/deck 不进池）")
    rec("池大小在 26/33 之间（并行批补 tier 前后都兼容）",
        b["progress"]["total"] in (26, 33), repr(b["progress"]))
    rec("got 只数池内 key", got >= 1 and got <= 5, repr(got))
    eq(b.get("pts"), 777, "pts 下发")
    # tier 分档：金/彩虹挑战不进池（注入临时 _CHCFG 验证）
    old = RG._CHCFG
    try:
        RG._CHCFG = {"ch_gold_x": {"id": "ch_gold_x", "name": "金挑战",
                                   "reward_pts": 150, "tier": "gold"},
                     "ch_norm_x": {"id": "ch_norm_x", "name": "普通挑战",
                                   "reward_pts": 60}}
        h = RT._FakeHandler()
        RG.rogue_rewards(h, {"pass": "rv11", "sig": RT.sign("rv11")})
        b = h.body or {}
        eq(b["progress"]["total"], 7 + 1 + 5, "金档挑战不进首通池（7 赌注+1 挑战+5 合约）")
        eq(b["progress"]["got"], 2, "got = stake:1 + cc:5（ch_norm 未领）")
    finally:
        RG._CHCFG = old


def t_api_challenges_stakes_rows():
    """challenges 行带 tier/first_pts/repeat_pts；stakes 行带 first_pts/
    repeat_pts。tier 注入金档验证 first_pts=0；缺失按 normal。"""
    h = RT._FakeHandler()
    RG.rogue_challenges(h, {})
    rows = (h.body or {}).get("challenges") or []
    rec("challenges 行数不变", len(rows) == len(RT.CHCFG or {}), repr(len(rows)))
    rec("challenges 现行数据行带三字段（缺失 tier 兜 normal）",
        all("tier" in r and "first_pts" in r and "repeat_pts" in r for r in rows))
    vocab = ("normal", "bronze", "silver", "gold", "rainbow")
    rec("challenges tier 全在五档词表内",
        all(r["tier"] in vocab for r in rows),
        repr(sorted({r["tier"] for r in rows})))
    rec("challenges first_pts/repeat_pts 与档位一致",
        all(r["first_pts"] == (0 if r["tier"] in ("gold", "rainbow")
                               else r.get("reward_pts", 0))
            and r["repeat_pts"] == {"silver": 80, "gold": 200,
                                    "rainbow": 400}.get(r["tier"], 0)
            for r in rows),
        repr([(r["id"], r["tier"], r["first_pts"], r["repeat_pts"]) for r in rows]))
    old = RG._CHCFG
    try:
        RG._CHCFG = {"ch_gold_x": {"id": "ch_gold_x", "name": "金挑战",
                                   "reward_pts": 150, "tier": "gold"},
                     "ch_sil_x": {"id": "ch_sil_x", "name": "银挑战",
                                  "reward_pts": 100, "tier": "silver"},
                     "ch_rb_x": {"id": "ch_rb_x", "name": "彩虹挑战",
                                 "reward_pts": 150, "tier": "rainbow"}}
        h = RT._FakeHandler()
        RG.rogue_challenges(h, {})
        rows = {r["id"]: r for r in (h.body or {}).get("challenges") or []}
        eq((rows["ch_gold_x"]["tier"], rows["ch_gold_x"]["first_pts"],
            rows["ch_gold_x"]["repeat_pts"]), ("gold", 0, 200), "金档：首通 0 / 津贴 200")
        eq((rows["ch_rb_x"]["tier"], rows["ch_rb_x"]["first_pts"],
            rows["ch_rb_x"]["repeat_pts"]), ("rainbow", 0, 400), "彩虹档：首通 0 / 津贴 400")
        eq((rows["ch_sil_x"]["tier"], rows["ch_sil_x"]["first_pts"],
            rows["ch_sil_x"]["repeat_pts"]), ("silver", 100, 80), "银档：首通 100 / 津贴 80")
    finally:
        RG._CHCFG = old
    # stakes：first_pts / repeat_pts
    h = RT._FakeHandler()
    RG.rogue_stakes(h, {})
    rows = (h.body or {}).get("stakes") or []
    rec("stakes 行带双字段",
        all("first_pts" in r and "repeat_pts" in r for r in rows) and len(rows) >= 8)
    by_num = {int(r.get("num") or 0): r for r in rows}
    eq([by_num[n]["first_pts"] for n in range(0, 8)],
       [0, 20, 50, 70, 90, 120, 160, 220], "stakes first_pts 全表")
    eq([by_num[n]["repeat_pts"] for n in range(0, 8)],
       [0, 0, 0, 0, 0, 0, 0, 150], "stakes repeat_pts 仅金档 150")


def t_api_bossphase():
    """bossphase：匿名 403 / 未知局 404 / 非本人局 403 / 非多阶段 Boss 400 /
    多阶段会话放弃成功（state.bossPhaseSkipped 透传）。"""
    h = RT._FakeHandler()
    RG.rogue_bossphase(h, {"token": "nope"})
    eq(h.code, 403, "bossphase 匿名 403")
    _gate("rv12")
    s = _route_sess("rv12")
    tok = s["token"]
    h = RT._FakeHandler()
    RG.rogue_bossphase(h, {"token": "nope", "pass": "rv12", "sig": RT.sign("rv12")})
    eq(h.code, 404, "未知 token 404")
    _gate("rv12b")
    h = RT._FakeHandler()
    RG.rogue_bossphase(h, {"token": tok, "pass": "rv12b", "sig": RT.sign("rv12b")})
    eq(h.code, 403, "非本人局 403")
    rec("非本人局文案", "这不是你的局" in str((h.body or {}).get("error")))
    # Ante 1 Boss 非多阶段 → 400
    h = RT._FakeHandler()
    RG.rogue_bossphase(h, {"token": tok, "pass": "rv12", "sig": RT.sign("rv12")})
    eq(h.code, 400, "非多阶段 Boss 400")
    rec("400 文案带「多阶段」", "多阶段" in str((h.body or {}).get("error")),
        repr(h.body))
    # 多阶段会话（引擎 boss_phase_skip 直接驱动）：放弃成功 + state 透传
    s["phase"] = "blind"
    s["boss"] = "ph_test"
    s["bossDefs"] = dict(s.get("bossDefs") or {},
                         **{"ph_test": {"id": "ph_test", "name": "分段测试",
                                        "effect": "phases", "param": {"n": 2}}})
    s["bossPhases"] = 2
    s["bossPhase"] = 1
    s["bossPhaseLeft"] = 100
    with RT.LOCK:
        data = RT.load_state()
        RG._sessions(data)[tok].update(s)
        RT.save_state(data)
    h = RT._FakeHandler()
    RG.rogue_bossphase(h, {"token": tok, "pass": "rv12", "sig": RT.sign("rv12")})
    eq(h.code, 200, "多阶段放弃 200")
    st = (h.body or {}).get("state") or {}
    eq((st.get("bossPhases"), st.get("bossPhaseSkipped")), (0, True),
       "state.bossPhases/bossPhaseSkipped 透传")
    eq([k for k in ("bossPhase", "bossPhaseLeft") if st.get(k)], [],
       "放弃后无当前段字段")
    # state 默认形状：新会话 bossPhases=0（public_state 兜底）
    s2 = _route_sess("rv12")
    with RT.LOCK:
        data = RT.load_state()
        pub = RG.public_state(RG._sessions(data).get(s2["token"]))
        RT.save_state(data)
    eq((pub.get("bossPhases"), pub.get("bossPhase"), pub.get("bossPhaseLeft"),
        pub.get("bossPhaseSkipped")), (0, 0, 0, False), "state 多阶段字段兜底")


def main():
    t_bounty_stake_gold()
    t_bounty_challenge_tiers()
    t_bounty_cc_lv6()
    t_repeat_first_not_reissued()
    t_concede_nothing()
    t_mastery_and_pure()
    t_phase_clears_bonus()
    t_crown_stake_cc_st()
    t_milestone_drop()
    t_achievements_five_tiers()
    t_api_rewards()
    t_api_challenges_stakes_rows()
    t_api_bossphase()
    n_pass = sum(1 for _, ok in RESULTS if ok)
    n_fail = len(RESULTS) - n_pass
    print("\n==== rogue_v4_reward_tests: PASS %d / FAIL %d / total %d ====" % (
        n_pass, n_fail, len(RESULTS)))
    sys.exit(1 if n_fail else 0)


if __name__ == "__main__":
    main()
