# -*- coding: utf-8 -*-
"""gq.games.rogue_core -- 「肉鸽牌局」纯函数引擎（P1-1，2026-11-14 红队定稿版）

纪律同 gq.games.gomoku_ai / mj_ai：**纯决策模块，零 I/O 零路由**。
本文件不读文件、不碰 state.json / plays.db、不注册路由、不 import 任何
第三方（实际 import 列表为空，纯标准库内建）；51 张小丑的配置（jokers
schema，data/rogue_jokers.json + ROGUE-PLAN §5 定稿词表）由调用方整包
传入，引擎对具体卡名零知识。

一切随机由 seed 派生（splitmix64 + 标签哈希），**不读系统随机**；服务端
SECRET 由调用方掺进 seed。牌 {r:2..14, s:0..3}（s：0♠摸鱼 1♥加班 2♣整活
3♦潜水）。数值冻结于 ROGUE-PLAN §0/§5/附录 A，改数值先改计划文档。

算分顺序（红队定稿）：每手出 1–5 张——
  牌型基础 → 出牌牌面左→右（每张：先加面值筹码，再按小丑槽左→右触发
  card_scored；首张计分牌结算完立即按 retrigger 次数同序复跑，复跑含其
  card_scored 小丑，chance 不重掷）→ 小丑槽左→右（growth 现值）→ held 类
  （held_card / held_lowest_mult，每手）→ round_end（钱与计数、chance:on
  held 关底一次、destroy 自毁；发生在 cashout，不进 breakdown）。

------------------------------------------------------------------------
会话局面 session dict（紧凑可 JSON 化；P2 整包塞 state.json，TTL 3h）：

  v                 int    schema 版本，当前 1
  token             str    会话句柄（P2 生成后传入 new_session）
  seed              int    本局主种子（服务端 SECRET 掺过）
  phase             str    "blind" | "shop" | "over"
  ante              int    1..n；≥4 即无尽层
  blindNo           int    0 小盲注 / 1 大盲注 / 2 Boss 盲注
  endless           bool   ante>=4 时 True
  blindIndex        int    全局盲注序号（1 起）＝seed 派生锚点＝depth 口径
  blindReq          int    本关目标分（血条满值）
  roundScore        int    本关已累计分
  money             int    现金 $
  hands             int    本关剩余出牌手数（每关 4）
  discards          int    本关剩余弃牌次数（基础 3 + Drunkard 类 mod）
  discardsUsed      int    本关已用弃牌次数（no_discards_used 判定用）
  maxDiscardFaces   int    本关单次弃牌动作内人头牌最大张数
                           （discarded_face_ge:3 判定用，红队 pin）
  hand              [{r,s}...]  手牌（基础 8 张 + Juggler 类 mod）
  deck              [{r,s}...]  牌堆（顶在首；出牌/弃牌压回底，同盲注重抽）
  jokers            [{"uid":int, "id":str, "g":[int...]}...]  小丑槽（≤5，
                    序即左右序）；uid 实例号（同 id 两张计数独立）；g =
                    各 growth 项现值（无 growth 的卡为 []）
  jokerSeq          int    下一个 uid（买入自增）
  handLevels        {type:{chips,mult}}  9 牌型现值（含升级加成）
  handTypeCounts    {type:int}  本局各牌型已打次数（hand_type_plays 用）
  playCount         int    全局出牌序号（chance/misprint 随机流锚点）
  shopJokers        [id..] 当前商店在售小丑 id（≤2；买走即移除）
  shopNo            int    商店实例序号（每次进店/重掷 +1，商店随机锚点）
  rerollCost        int    本店当前重掷价（$5 起，付费重掷每次 +$1；免费
                           重掷不推高价，换店重置）
  freeRerolls       int    本店剩余免费重掷次数（Chaos the Clown）
  depth             int    已达最深盲注序号（与 st_max rogue_best_depth 同口径）
  over              bool   True = 手牌耗尽未击破，终局
  blindTouched      bool   本关已出过牌/弃过牌（P7-1：跳过只允许在未操作时；
                           play/discard 置 True，_advance_blind 清零）

P7-1 标签（跳过小盲/大盲换奖励；定义在 data/rogue_tags.json，服务端开局整包
传入 new_session(tcfg=…)——引擎只认 effect 词表，对具体标签名零知识）：
  tagDefs           {id:{name,desc,effect,param}}  标签池快照（开局定格；旧存档
                    无此字段 = 无标签池，跳过会明确报错）
  tags              [id...]  已获得/生效中的标签（按获得顺序；同 id 可重复）
  skipCount         int   本局已跳过关数（速度标签按此计价）
  handBonus         int   本关手牌加值（杂耍标签：进入下一关时 +3，整关有效，
                    再下一关清零）
  shopFree          bool  本店小丑全部免费（优惠券标签在 _open_shop 消费后置位，
                    下次开店重置；只影响 buy，不影响升级/重掷）
  doubleTag         bool  双倍标签生效中（下一次获得标签时额外再抽 1 个）

标签 effect 词表（引擎全部认得的具体语义就这些）：
  money_boss    Boss 关 _settle_blind 时 +param.money（持久，不消耗）
  shop_free     下一次 _open_shop 消费，本店买小丑 cost=0（一次性）
  hand_size     下一次 _advance_blind 消费，本关 effective_hand_size +param.amount（一次性）
  reroll_free   下一次 _open_shop 消费，本店 rerollCost 从 0 起（一次性）
  hand_level    立即：seed 派生随机牌型 +param.chips/+param.mult（默认 +30/+3）
  money_double  立即：money=min(money×2, param.cap)
  double_tag    立即：doubleTag=True（下一次获得标签额外抽 1 个）
  money_speed   立即：+max(param.min, param.per × skipCount)
跳过动作：仅 phase=='blind' 且 blindNo∈{0,1} 且未出/弃过牌；不跑
_settle_blind（不结算、不拿过关奖励），抽标签后直接 _advance_blind。抽取用
rand(seed,'tag',blindIndex,0) 等概率取池（无 exhaustion）；双倍的额外标签用
同一流序号 1。

Boss 词条（P7-2，数据驱动；定义在 data/rogue_bosses.json，服务端开局整包
传入 new_session(bcfg=…)——引擎对具体词条名零知识，只认 effect 词表）：
  bossDefs          {id:{name,effect,param}}  词条池快照（开局定格，旧存档无此
                    字段 = 无 Boss，兼容）；抽取/生效全程只读会话，断线可复现
  bossSeen          [id...]  本局已出词条（exhaustion 规则：同一词条不重复出现
                    直到池内其他词条都出过，池轮完清空重抽，Balatro 同款）
  boss              str     当前盲注挂的词条 id；小盲/大盲/无池 = ""
  blindTypes        [type...]  本关已打过的牌型（The Eye / The Mouth 判定，
                    每关推进时清零）

Boss effect 词表（引擎全部认得的具体语义就这些，同小丑 trigger 纪律）：
  eye      本关每种牌型只许打一次（play 入口拒绝，文案带词条名）
  mouth    本关只许打一种牌型（首手登记后异型拒绝）
  psychic  必须打满 5 张（play 入口拒绝）
  arm      打出的牌型本手降 1 级计分（score_play 临时降档，不落盘；已在
           基础档则不变）
  flint    本关基础筹码与倍率减半（hand 基础事件 ×0.5 向下取整，不落盘）
  water    本关 0 弃牌（effective_discards 直接清零）
  manacle  本关手牌上限 -1（effective_hand_size -1）
  tooth    每打出 1 张牌 -$1（夹到 0，不可为负）
  param.hp_mult  血量系数（默认 Boss=2× 已烘进曲线值；The Wall=4、
                 The Needle=1 整体替换后再乘 BLIND_MULT）
  param.hands    本关出牌手数（The Needle=1）

P7-3 消耗品（星球/塔罗 ×2 槽 + 商店补充包；定义在 data/rogue_consumables.json，
服务端开局整包传入 new_session(ccfg=…)，引擎只认 effect 词表与 param 键）：
  cdefs           {id:{name,desc,kind,effect,param,icon}}  开局定格快照
  consumables     [{"uid":int,"id":str}...]  持有槽（≤2，满则拒绝购买/开包）
  consumableSeq   int   下一个实例 uid
  lastConsumable  str   上一张真正生效的消耗品 id（愚者复制用；愚者自身不覆盖）
  shopConsumable  str   本店 1 张消耗品 id（seed 派生；买走置 ""）
  shopPack        [id×3] 本店补充包内容（未购前内容不下发；买走置 []）
  pendingPack     [id×3] 已购未选的补充包（open_pack 选 1，其余弃掉；待选期间
                 不许 next/cashout 离店）
effect 词表：
  hand_level     param={handType,chips,mult}：对应牌型 +chips/+mult、等级 +1
                 （星球，立即生效，盲注/商店都可）
  suit_convert   param={suit,max}：最多 max 张选中手牌转成花色 suit（仅盲注）
  rank_up        param={max}：最多 max 张选中手牌点数 +1（K→A、A→2；仅盲注）
  destroy_cards  param={max}：销毁最多 max 张选中手牌（不回牌堆，仅盲注）
  money_double   param={cap}：钱翻倍，增量封顶 cap（任何非终局阶段）
  sell_value     param={cap}：获得全部小丑卖价总和，封顶 cap（任何非终局阶段）
  copy_last      复制 lastConsumable 的效果（愚者；同样走目标校验）
入口：use_consumable(sess, jcfg, uid, cards=None) / open_pack(sess, idx)。

jokers schema（定稿词表，超纲字段忽略）：
  id/sticker/cost/name/desc/note           元信息（引擎只用 id/cost）
  trigger  static|hand_contains|card_scored|held_card|round_end|scaler
           （可缺省：纯机制位卡 chance/growth/retrigger 可无 trigger）
  cond     hand 类型（pair|two_pair|trips|straight|flush|full_house|quads|
           straight_flush）| rank:N[,M] | rank_any:N,M | face | face_first
           （首个计分人头）| even={2,4,6,8,10} | odd={3,5,7,9,14} | suit:k |
           cards_le:N（出牌 ≤N 张）| cards_eq:N（出牌恰 N 张，growth 用）|
           no_face_scored（本手计分无人头，growth 用）| discards_zero
           （static 门）| no_discards_used（round_end 门）|
           discarded_face_ge:N（round_end 门，单次弃牌动作内）
  ops      [["chips",n]|["mult",n]|["xmult",n]|["money",n], ...]
  growth   数组，每项 {on:"hand_played"|"hand_contains"|"discard"|
           "round_end", cond?, op:["chips"|"mult",n], reset_on?:"face_scored"}
           —— 同一小丑的各 item 独立计数（g 数组逐项），同 id 两张实例独立；
           on 事件发生且 cond 通过时该项 g += op[1]（op 可负）；增长发生在
           计分之后（下一手/下一关才吃到）；reset_on:"face_scored" = 本手
           计分含人头牌时该项清零且当手不贡献（Ride the Bus）。贡献 =
           Σg（kind 取首项 op[0]），红队 pin：贡献 clamp ≥ 0（即 static
           ops 同 kind 之和 + Σg ≥ 0，Ice Cream/Popcorn 衰到 0 为止），
           归零占槽不消失；popcorn 衰减从买入后的下一个关底起算。
  mod      {hand_size?:n, discards?:n}
  chance   {denom:n, money:n, on:"card_scored"|"held", cond?}（无需 trigger）
           —— on:"card_scored" 每张计分匹配牌掷一次（复跑不重掷）；
              on:"held" 关底一次：cashout 时对当时手中每张匹配牌掷一次
              （红队 pin：不做每手）。
  target   {kind:"hand_type"|"rank", money:n, per?:"discarded"}（每关 seed 换）
  random   {op:"mult", lo:n, hi:n}（每手由 seed 派生，闭区间，Misprint）
  score_all true（Splash）
  free_rerolls n（Chaos the Clown，每店 n 次，不推高 rerollCost）
  destroy  {denom:n, when:"round_end"}（1/denom 自毁，Gros Michel）
  retrigger {on:"first_scored"|"face_scored", times:n}（Hanging Chad）——
           归出牌段：首张（计分）牌结算完立即同序复跑 n 次，含其 card_scored
           小丑（face_first 照常匹配），chance 不重掷
  held_lowest_mult n（Raised Fist：手中最小点数 r ×n 计入倍率，A=14→+28，
           同点取最左）
  key      scaler 取值键：hands_left|discards_left|money|joker_count（含自身）|
           deck_left|hand_type_plays（本局当前牌型已打次数，Supernova）
  div      scaler 步长（Blue Joker div:2 → 每 2 张计一次）
  per      round_end money 按剩余弃牌数计（Delayed Gratification per:"discards"）
"""
# 零 import：全部逻辑用内建完成（随机为自实现 splitmix64，非系统随机）。

_M64 = (1 << 64) - 1
_GOLD = 0x9E3779B97F4A7C15

# ---------- 冻结数值表（ROGUE-PLAN §0） ----------

HAND_TABLE = {
    "high_card":      (5, 1),
    "pair":           (10, 2),
    "two_pair":       (20, 2),
    "trips":          (30, 3),
    "straight":       (30, 4),
    "flush":          (35, 4),
    "full_house":     (40, 4),
    "quads":          (60, 7),
    "straight_flush": (100, 8),
}
TYPE_KEYS = ("high_card", "pair", "two_pair", "trips", "straight", "flush",
             "full_house", "quads", "straight_flush")

# 三章真实值：300/450/600、800/1200/1600、2000/3000/4000；无尽层每章基数 ×2.5
_BASE_BLINDS = ((300, 450, 600), (800, 1200, 1600), (2000, 3000, 4000))
_ENDLESS_RATIO = 2.5
# P1-4 唯一精调旋钮：乘在 blind_req 全部结果上（三章与无尽层同乘）。
# 当前 1.0 = 附录 A 真实值口径（tests/rogue_tests.py 黄金值按 1.0 写死）。
# P1-4 标定结论（tools/deck_sim.py 1000 局×6 档扫描，迭代记录见附录 C）：
# 推荐值 0.8（三章通过率通关口径 69/54/49、到达口径 87/56/52，目标
# 85/55/30；第三章条件通过率因小丑滚雪球结构性偏高，单旋钮压不到 30）。
# 落地 0.8 须同批同步测试：mk() 补 blindReq 隔离 + t_endless 黄金值
# （清单见附录 C），否则套件会在多手测试处崩（blindReq 变小被误击破）。
BLIND_MULT = 0.8
START_MONEY = 4
HANDS_PER_BLIND = 4
BASE_DISCARDS = 3
BASE_HAND_SIZE = 8
BLIND_REWARD = (3, 4, 5)     # 小盲注/大盲注/Boss 过关奖励
INTEREST_STEP = 5            # 每 $5 得 $1
INTEREST_CAP = 5             # 单关利息上限 $5
REROLL_BASE = 5              # 重掷 $5 起
REROLL_STEP = 1
SELL_DIV = 2               # 卖价 = 买入价 ÷ 2（向下取整，最低 $1）              # 每次 +$1
UPGRADE_BASE = 6             # 升级牌型 $6 起
UPGRADE_STEP = 2             # 每级 +$2
UPGRADE_CHIPS = 10           # 每级 +10 筹码
UPGRADE_MULT = 1             # 每级 +1 倍率
MAX_JOKERS = 5
MAX_CONSUMABLES = 2          # P7-3：消耗品槽 ×2（用户拍板默认 2）
CONSUMABLE_COST = 3          # 商店单张消耗品（星球/塔罗）定价
PACK_COST = 4                # 补充包定价（开启后 3 选 1）
PACK_SIZE = 3                # 补充包内容张数
FACE_RANKS = (11, 12, 13)
EVEN_RANKS = (10, 8, 6, 4, 2)   # 红队 pin：even={2,4,6,8,10}
ODD_RANKS = (14, 9, 7, 5, 3)    # 红队 pin：odd={3,5,7,9,14}（A 记奇数）


def chip_value(r):
    """牌面筹码：2–10 面值、JQK=10、A=11（§0 冻结）。"""
    if r <= 10:
        return r
    if r <= 13:
        return 10
    return 11


def blind_req(ante, blind_no, boss_x=None):
    """本关目标分：三章真实值；ante>3 无尽层 = ante3 同位基数 ×2.5^(ante-3)。
    全部结果再乘 BLIND_MULT（P1-4 血量标定旋钮，1.0=真实值）。
    boss_x = Boss 词条血量系数（P7-2）：给定则以本章基础值（小盲=1×）整体
    替换 Boss 段系数——默认 Boss 是 2×（已烘进曲线值 600/1600/4000…），
    The Wall=4、The Needle=1；None（小盲/大盲/无词条 Boss）走原曲线。"""
    if boss_x is None:
        if ante <= 3:
            return int(_BASE_BLINDS[ante - 1][blind_no] * BLIND_MULT)
        mult = _ENDLESS_RATIO ** (ante - 3)
        return int(_BASE_BLINDS[2][blind_no] * mult * BLIND_MULT)
    base = (_BASE_BLINDS[ante - 1][0] if ante <= 3
            else _BASE_BLINDS[2][0] * _ENDLESS_RATIO ** (ante - 3))
    return int(base * boss_x * BLIND_MULT)


def hand_levels_initial():
    return {t: {"chips": c, "mult": m} for t, (c, m) in HAND_TABLE.items()}


# ---------- seed 派生随机（splitmix64 + 标签哈希；非系统随机） ----------

def _mix64(x):
    x = (x + _GOLD) & _M64
    z = x
    z = ((z ^ (z >> 30)) * 0xBF58476D1CE4E5B9) & _M64
    z = ((z ^ (z >> 27)) * 0x94D049BB133111EB) & _M64
    return z ^ (z >> 31)


def _key(seed, *parts):
    h = 0x243F6A8885A308D3
    for p in (seed,) + tuple(parts):
        if isinstance(p, str):
            for b in p.encode("utf-8"):
                h = _mix64(h ^ b)
        else:
            h = _mix64(h ^ (int(p) & _M64))
    return h


class _Rng(object):
    """一次结算内的顺序派生流；流锚点全部落在 session 字段上，断线可复现。"""
    __slots__ = ("_k", "_i")

    def __init__(self, seed, *parts):
        self._k = _key(seed, *parts)
        self._i = 0

    def draw(self):
        self._i += 1
        return _mix64((self._k + _GOLD * self._i) & _M64)


def rand(seed, *parts):
    """派生随机数：parts[:-1] 为键位（label / blindIndex / playCount…），
    parts[-1] 为流内序号（0 起）。等价于 _Rng(seed, *parts[:-1]) 的第
    parts[-1]+1 次取值——P2 与测试复用同一 derivation。"""
    return _mix64((_key(seed, *parts[:-1]) + _GOLD * (parts[-1] + 1)) & _M64)


def shuffle_deck(seed, extra):
    """确定性洗牌：seed + 盲注序号（extra）派生，Fisher-Yates，52 张全副。"""
    rng = _Rng(seed, "deck", extra)
    deck = [{"r": r, "s": s} for s in range(4) for r in range(2, 15)]
    for i in range(51, 0, -1):
        j = rng.draw() % (i + 1)
        deck[i], deck[j] = deck[j], deck[i]
    return deck


# ---------- Boss 词条（P7-2：数据驱动，引擎只认 effect 词表与 param 键） ----------

_TYPE_CN = {"high_card": "高牌", "pair": "对子", "two_pair": "两对",
            "trips": "三条", "straight": "顺子", "flush": "同花",
            "full_house": "葫芦", "quads": "四条", "straight_flush": "同花顺"}


def _boss_fx(sess):
    """当前盲注的 Boss 词条定义（非 Boss 关 / 池空 / 旧会话返回 {}）。"""
    bid = sess.get("boss") or ""
    if not bid:
        return {}
    d = (sess.get("bossDefs") or {}).get(bid) or {}
    return d if d.get("effect") else {}


def _boss_msg(fx, text):
    """词条拒绝文案：带词条名（服务端原样回给前端，玩家要看得懂）。"""
    return "%s：%s" % (fx.get("name") or "Boss 词条", text)


def _pick_boss(sess):
    """抽本 ante 的 Boss 词条：seed + blindIndex 派生（不读系统随机）；
    同一词条不重复出现直到池内其他词条都出过（exhaustion，bossSeen 记已出
    列表，池轮完清空重抽）。无池（bcfg 未传 / 旧会话）返回 ""。"""
    pool = sorted((sess.get("bossDefs") or {}).keys())
    if not pool:
        return ""
    seen = [b for b in (sess.get("bossSeen") or []) if b in pool]
    avail = [b for b in pool if b not in seen]
    if not avail:
        seen = []
        avail = list(pool)
    bid = avail[rand(sess["seed"], "boss", sess["blindIndex"], 0) % len(avail)]
    sess["bossSeen"] = seen + [bid]
    return bid


# ---------- 标签（P7-1：数据驱动，引擎只认 effect 词表与 param 键） ----------

def tag_defs(tcfg):
    """data/rogue_tags.json 的 {id: def} 整包 → 会话快照 {id:{name,desc,effect,param}}。
    与 rogue.py 的 _load_tcfg 同纪律：坏行忽略，池空 = 无标签可抽。"""
    out = {}
    for d in (tcfg or {}).values():
        if isinstance(d, dict) and d.get("id") and d.get("effect"):
            out[str(d["id"])] = {"name": str(d.get("name") or d["id"]),
                                 "desc": str(d.get("desc") or ""),
                                 "effect": str(d["effect"]),
                                 "param": dict(d.get("param") or {})}
    return out


def _tag_def(sess, tid):
    return (sess.get("tagDefs") or {}).get(tid) or {}


def _tags(sess):
    return sess.get("tags") or []


def _tag_effect(sess, tid):
    return _tag_def(sess, tid).get("effect") or ""


# ---------- 消耗品（P7-3：星球/塔罗；数据驱动，引擎只认 effect 词表） ----------

def consumable_defs(ccfg):
    """data/rogue_consumables.json（{meta, planets:[...], tarots:[...]}）或平铺
    列表 → 会话快照 {id:{name,desc,kind,effect,param,icon}}。坏行忽略（同
    tag_defs 纪律）；池空 = 商店不卖消耗品、补充包不开。"""
    rows = []
    if isinstance(ccfg, dict):
        if "planets" in ccfg or "tarots" in ccfg:
            rows.extend(ccfg.get("planets") or [])
            rows.extend(ccfg.get("tarots") or [])
        elif "id" in ccfg and "effect" in ccfg:       # 单条定义
            rows.append(ccfg)
        else:                                        # 已归一 {id: def}
            rows.extend(v for v in ccfg.values() if isinstance(v, dict))
    elif isinstance(ccfg, (list, tuple)):
        rows = list(ccfg)
    out = {}
    for d in rows:
        if isinstance(d, dict) and d.get("id") and d.get("effect"):
            out[str(d["id"])] = {"name": str(d.get("name") or d["id"]),
                                 "desc": str(d.get("desc") or ""),
                                 "kind": str(d.get("kind") or "tarot"),
                                 "effect": str(d["effect"]),
                                 "param": dict(d.get("param") or {}),
                                 "icon": str(d.get("icon") or "")}
    return out


def _cdefs(sess):
    d = sess.get("cdefs")
    return d if isinstance(d, dict) else {}


def _cpool(sess):
    """本局消耗品池（按 id 排序，与文件行序无关）；旧会话无 cdefs = 空池。"""
    return sorted(_cdefs(sess).keys())


def _level_nums(sess):
    """牌型等级号表（P7-3：星球升级幅度逐型不同，不能再用 chips 反推等级）。
    旧会话无该字段时按各型星球步长反推一次，尽量贴近真实等级。"""
    nums = sess.get("handLevelNums")
    if not isinstance(nums, dict):
        nums = {}
        for t in TYPE_KEYS:
            step = UPGRADE_CHIPS
            for cd in _cdefs(sess).values():
                p = cd.get("param") or {}
                if cd.get("effect") == "hand_level" and p.get("handType") == t:
                    try:
                        step = max(1, int(p.get("chips", UPGRADE_CHIPS)))
                    except (TypeError, ValueError):
                        step = UPGRADE_CHIPS
                    break
            lv = sess["handLevels"].get(t) or {"chips": HAND_TABLE[t][0]}
            nums[t] = 1 + max(0, (int(lv.get("chips", HAND_TABLE[t][0]))
                                  - HAND_TABLE[t][0]) // step)
        sess["handLevelNums"] = nums
    return nums


def _planet_step(sess, t):
    """该牌型的星球升级幅度 (chips, mult)；无配置回落旧 +10/+1（兼容）。"""
    for cd in _cdefs(sess).values():
        p = cd.get("param") or {}
        if cd.get("effect") == "hand_level" and p.get("handType") == t:
            try:
                return int(p.get("chips", UPGRADE_CHIPS)), int(p.get("mult", UPGRADE_MULT))
            except (TypeError, ValueError):
                break
    return UPGRADE_CHIPS, UPGRADE_MULT


def _gain_hand_level(sess, t, chips, mult, levels=1):
    """升 t 牌型 levels 级：handLevels 加数值、handLevelNums 加 levels
    （等级号权威；星球逐型步长不同，不能再用 chips 反推）。"""
    sess["handLevels"][t]["chips"] += chips
    sess["handLevels"][t]["mult"] += mult
    nums = _level_nums(sess)
    nums[t] = int(nums.get(t, 1)) + levels


def _consume_tag_effect(sess, effect):
    """消耗第一个该 effect 的标签并返回 (id, def)；没有返回 ("", {})。
    一次性标签（优惠券/D6/杂耍）在真正生效的时点移出持有列表。"""
    for i, tid in enumerate(_tags(sess)):
        if _tag_effect(sess, tid) == effect:
            sess["tags"].pop(i)
            return tid, _tag_def(sess, tid)
    return "", {}


def _blind_touched(sess):
    """本关是否已出/弃过牌。新会话直接读 blindTouched；P7-1 上线前的旧会话
    没有该字段，用 roundScore / discardsUsed 近似兜底（避免旧局在局中被跳过）。"""
    v = sess.get("blindTouched")
    if v is None:
        v = bool(sess.get("roundScore") or 0) or bool(sess.get("discardsUsed") or 0)
    return bool(v)


def can_skip(sess):
    """跳过可用性（P7-1 唯一口径）：盲注阶段、小盲/大盲、本关还没出/弃过牌。
    Boss 关不可跳（Balatro 原版），已操作也不可跳（盲注开始前才给选择）。"""
    return (sess.get("phase") == "blind"
            and sess.get("blindNo") in (0, 1)
            and not _blind_touched(sess))


def _tag_param(sess, tid, key, default):
    p = _tag_def(sess, tid).get("param") or {}
    try:
        return int(p.get(key, default))
    except (TypeError, ValueError):
        return default


def _draw_tag(sess, salt=0):
    """seed 派生抽标签：rand(seed,'tag',blindIndex,salt) % 池大小。
    等概率、不做 exhaustion（Balatro 原版标签同款）；池按 id 排序保证
    与文件行序无关。汇空返回 ""。"""
    pool = sorted((sess.get("tagDefs") or {}).keys())
    if not pool:
        return ""
    return pool[rand(sess["seed"], "tag", sess["blindIndex"], salt) % len(pool)]


def gain_tag(sess, tid, salt=0):
    """获得一个标签并立即结算即时效果（不抽签；skip_blind/测试/G7 用）。
    返回 tid；未知标签 raise ValueError。双倍的「额外再抽一个」由 skip_blind
    的抽取流程处理，这里不递归。"""
    if not _tag_def(sess, tid):
        raise ValueError("未知标签：%s" % tid)
    sess.setdefault("tags", []).append(tid)
    eff = _tag_effect(sess, tid)
    if eff == "hand_level":
        i = rand(sess["seed"], "tag_level", sess["blindIndex"], salt) % len(TYPE_KEYS)
        t = TYPE_KEYS[i]
        chips = _tag_param(sess, tid, "chips", UPGRADE_CHIPS * 3)
        mult = _tag_param(sess, tid, "mult", UPGRADE_MULT * 3)
        _gain_hand_level(sess, t, chips, mult, 3)   # 轨道 = 升 3 级（P7-1 契约）
    elif eff == "money_double":
        sess["money"] = min(sess["money"] * 2, _tag_param(sess, tid, "cap", 40))
    elif eff == "money_speed":
        n = _tag_param(sess, tid, "per", 5) * int(sess.get("skipCount") or 0)
        sess["money"] += max(_tag_param(sess, tid, "min", 5), n)
    elif eff == "double_tag":
        sess["doubleTag"] = True
    # money_boss / shop_free / hand_size / reroll_free 为延迟效果：
    # 各自在 _settle_blind / _open_shop / _advance_blind 的时点生效。
    return tid


def hand_type(cards):
    """判定出牌牌型。返回 (type, scoring 索引列表)：只有组成牌型的牌计牌面
    筹码与 card_scored 触发（Splash 在算分层另行放开为全部）。
    A 可作 14 或顺子里的 1（10JQKA 与 A2345 都判顺）。"""
    n = len(cards)
    rs = sorted(c["r"] for c in cards)
    is_flush = n == 5 and len({c["s"] for c in cards}) == 1
    is_straight = False
    if n == 5 and len(set(rs)) == 5:
        if rs[-1] - rs[0] == 4:
            is_straight = True
        elif rs == [2, 3, 4, 5, 14]:      # A 低顺
            is_straight = True
    counts = {}
    for c in cards:
        counts[c["r"]] = counts.get(c["r"], 0) + 1
    groups = sorted(counts.values(), reverse=True)
    by_rank = {}
    for i, c in enumerate(cards):
        by_rank.setdefault(c["r"], []).append(i)

    if is_straight and is_flush:
        return "straight_flush", list(range(5))
    if groups and groups[0] == 4:
        return "quads", by_rank[[r for r, v in counts.items() if v == 4][0]]
    if groups == [3, 2]:
        return "full_house", list(range(5))
    if is_flush:
        return "flush", list(range(5))
    if is_straight:
        return "straight", list(range(5))
    if groups and groups[0] == 3:
        return "trips", by_rank[[r for r, v in counts.items() if v == 3][0]]
    if sum(1 for v in counts.values() if v >= 2) >= 2:   # 两对（5 张时 groups=[2,2,1]）
        idx = []
        for r, v in counts.items():
            if v == 2:
                idx.extend(by_rank[r])
        return "two_pair", sorted(idx)
    if groups and groups[0] == 2:
        return "pair", by_rank[[r for r, v in counts.items() if v == 2][0]]
    hi = 0
    for i, c in enumerate(cards):        # 高牌取最大点数，同点取靠左
        if c["r"] > cards[hi]["r"]:
            hi = i
    return "high_card", [hi]


def _is_face(c):
    return c["r"] in FACE_RANKS


def card_match(c, cond):
    """card_scored / held_card / chance 的单牌条件。"""
    if cond is None:
        return True
    r = c["r"]
    if cond == "face":
        return r in FACE_RANKS
    if cond == "even":
        return r in EVEN_RANKS
    if cond == "odd":
        return r in ODD_RANKS
    if cond.startswith("rank_any:"):
        return r in tuple(int(x) for x in cond[9:].split(",") if x != "")
    if cond.startswith("rank:"):
        return r in tuple(int(x) for x in cond[5:].split(",") if x != "")
    if cond.startswith("suit:"):
        return c["s"] == int(cond[5:])
    return False


def contains(cards, cond):
    """hand_contains / static cond：出的牌里是否含该牌型（≤5 张口）。"""
    if cond is None:
        return True
    if cond.startswith("cards_le:"):
        return len(cards) <= int(cond.split(":", 1)[1])
    counts = {}
    for c in cards:
        counts[c["r"]] = counts.get(c["r"], 0) + 1
    if cond == "pair":
        return any(v >= 2 for v in counts.values())
    if cond == "two_pair":
        return sum(1 for v in counts.values() if v >= 2) >= 2
    if cond == "trips":
        return any(v >= 3 for v in counts.values())
    if cond == "quads":
        return any(v >= 4 for v in counts.values())
    if cond in ("straight", "flush", "full_house", "straight_flush"):
        if len(cards) < 5:
            return False
        t, _ = hand_type(cards)
        return t == cond or (cond in ("straight", "flush") and t == "straight_flush")
    return False


# ---------- 会话构造与派生值 ----------

def effective_hand_size(sess, jcfg):
    n = (BASE_HAND_SIZE
         + int(sess.get("handBonus") or 0)
         + sum(
             (jcfg.get(j["id"], {}).get("mod") or {}).get("hand_size", 0)
             for j in sess["jokers"]))
    if _boss_fx(sess).get("effect") == "manacle":
        n -= 1                       # The Manacle：本关手牌 -1
    return max(1, n)


def effective_discards(sess, jcfg):
    if _boss_fx(sess).get("effect") == "water":
        return 0                     # The Water：本关 0 弃牌（mod 加成一并无效）
    return BASE_DISCARDS + sum(
        (jcfg.get(j["id"], {}).get("mod") or {}).get("discards", 0)
        for j in sess["jokers"])


def _new_joker(jid, jdef, uid):
    return {"uid": uid, "id": jid,
            "g": [0] * len(jdef.get("growth") or [])}


def new_session(seed, token="", jcfg=None, bcfg=None, tcfg=None, ccfg=None):
    """开新局：ante1 小盲注起步，起始 $4，4 手 3 弃 8 手牌。
    bcfg = data/rogue_bosses.json 的 {id: def} 整包（P7-2，可选）：开局定格
    {name,effect,param} 快照进会话（旧存档无此字段 = 无 Boss，兼容）。
    tcfg = data/rogue_tags.json 的 {id: def} 整包（P7-1，可选）：同上定格标签池。
    ccfg = data/rogue_consumables.json 整包或平铺列表（P7-3，可选）：定格消耗品
    池（{id:{name,desc,kind,effect,param,icon}}）；旧存档无此字段 = 商店不卖消耗品。"""
    jcfg = jcfg or {}
    bdefs = {}
    for d in (bcfg or {}).values():
        if isinstance(d, dict) and d.get("id") and d.get("effect"):
            bdefs[str(d["id"])] = {"name": str(d.get("name") or d["id"]),
                                   "effect": str(d["effect"]),
                                   "param": dict(d.get("param") or {})}
    sess = {
        "v": 1,
        "token": token,
        "seed": int(seed),
        "phase": "blind",
        "ante": 1,
        "blindNo": 0,
        "endless": False,
        "blindIndex": 1,
        "blindReq": blind_req(1, 0),
        "roundScore": 0,
        "money": START_MONEY,
        "hands": HANDS_PER_BLIND,
        "discards": BASE_DISCARDS,          # 起步无小丑；进新关时按 mod 重算
        "discardsUsed": 0,
        "maxDiscardFaces": 0,
        "hand": [],
        "deck": shuffle_deck(seed, 1),
        "discardPile": [],
        "reshuffleNo": 0,
        "jokers": [],
        "jokerSeq": 1,
        "handLevels": hand_levels_initial(),
        "handLevelNums": {t: 1 for t in TYPE_KEYS},
        "handTypeCounts": {},
        "playCount": 0,
        "shopJokers": [],
        "shopNo": 0,
        "rerollCost": REROLL_BASE,
        "freeRerolls": 0,
        "depth": 1,
        "over": False,
        # P7-2 Boss 词条（会话快照；旧客户端/存档不读即忽略）
        "bossDefs": bdefs,
        "bossSeen": [],
        "boss": "",
        "blindTypes": [],
        # P7-1 标签（会话快照 + 持有队列；旧存档无 tagDefs = 无标签池）
        "tagDefs": tag_defs(tcfg),
        "tags": [],
        "skipCount": 0,
        "blindTouched": False,
        "handBonus": 0,
        "shopFree": False,
        "doubleTag": False,
        # P7-3 消耗品（星球/塔罗 ×2 槽）+ 商店消耗品/补充包（旧存档无 = 空，
        # 全部消费入口都走 .get，兼容）
        "cdefs": consumable_defs(ccfg),
        "consumables": [],
        "consumableSeq": 1,
        "lastConsumable": "",
        "shopConsumable": "",
        "shopPack": [],
        "pendingPack": [],
    }
    _deal(sess, jcfg)
    return sess


def _deal(sess, jcfg):
    """补手牌。P7-3.5：牌堆抽空时把弃牌堆按 seed 洗回（Balatro 同款——
    出牌/弃牌进弃牌堆，不立刻回堆，抽空才洗回）。洗回序号进 RNG 锚点，
    同 seed 序列可重放。"""
    want = effective_hand_size(sess, jcfg)
    while len(sess["hand"]) < want:
        if not sess["deck"]:
            pile = sess.get("discardPile") or []
            if not pile:
                break                      # 牌堆与弃牌堆都空：不补
            sess["reshuffleNo"] = sess.get("reshuffleNo", 0) + 1
            sess["deck"] = shuffle_deck(sess["seed"],
                                        "reshuffle-%d" % sess["reshuffleNo"])
            # shuffle_deck 产 52 张全副，按弃牌堆多重集裁剪（弃牌堆是牌堆的子集）
            want_n = {}
            for c in pile:
                want_n[(c["r"], c["s"])] = want_n.get((c["r"], c["s"]), 0) + 1
            kept = []
            for c in sess["deck"]:
                k = (c["r"], c["s"])
                if want_n.get(k, 0) > 0:
                    want_n[k] -= 1
                    kept.append(c)
            sess["deck"] = kept
            sess["discardPile"] = []
        sess["hand"].append(sess["deck"].pop(0))


def _push_bottom(sess, cards):
    """P7-3.5：出牌/弃牌进弃牌堆（不再立刻回牌堆底；牌堆抽空由 _deal 洗回）。"""
    sess.setdefault("discardPile", []).extend(cards)


def _resolve_cards(sess, cards):
    """出牌/弃牌参数归一：int = 手牌下标；{r,s} = 按牌找。返回升序下标
    （出牌序 = 手牌左→右序，与 B.3 冻结一致）。"""
    hand = sess["hand"]
    if not isinstance(cards, (list, tuple)) or not (1 <= len(cards) <= 5):
        raise ValueError("cards 必须是 1~5 张")
    used = set()
    idxs = []
    for c in cards:
        if isinstance(c, int) and not isinstance(c, bool):
            i = c
            if not (0 <= i < len(hand)) or i in used:
                raise ValueError("手牌下标非法")
        elif isinstance(c, dict):
            i = None
            for k in range(len(hand)):
                if k in used:
                    continue
                if hand[k]["r"] == c.get("r") and hand[k]["s"] == c.get("s"):
                    i = k
                    break
            if i is None:
                raise ValueError("所选牌不在手牌中")
        else:
            raise ValueError("cards 元素非法")
        used.add(i)
        idxs.append(i)
    # P6.9（用户拍板）：计分/事件序 = 玩家理牌后的显示序（左→右），不再重排成
    # 手牌数组序——Balatro 同款（结算跟着摆放顺序走），前端飘字才能从左到右跳。
    return idxs


# ---------- 算分 ----------

def _emit(br, st, kind, ref, **fx):
    ev = {"kind": kind, "ref": ref}
    ev.update(fx)
    ev["after"] = {"chips": st["chips"], "mult": st["mult"]}
    br.append(ev)


def _fire_ops(ops, sess, st, br, kind, ref, factor=1):
    """应用一组 ops（chips/mult/xmult 进分并发事件；money 只进钱不发事件）。"""
    for op in ops or []:
        k, n = op[0], op[1] * factor
        if k == "chips":
            st["chips"] += n
            _emit(br, st, kind, ref, chips=n)
        elif k == "mult":
            st["mult"] += n
            _emit(br, st, kind, ref, mult=n)
        elif k == "xmult":
            st["mult"] *= n
            _emit(br, st, kind, ref, xmult=op[1])
        elif k == "money":
            sess["money"] += n


def _scaler_val(sess, jdef, htype):
    key = jdef.get("key")
    if key == "hands_left":
        return sess["hands"]
    if key == "discards_left":
        return sess["discards"]
    if key == "money":
        return sess["money"]
    if key == "joker_count":
        return len(sess["jokers"])            # 红队 pin：含自身
    if key == "deck_left":
        return len(sess["deck"])
    if key == "hand_type_plays":
        return sess["handTypeCounts"].get(htype, 0)
    return 0


def _static_sum(jdef, kind):
    return sum(op[1] for op in (jdef.get("ops") or []) if op[0] == kind)


def _growth_contrib(jk, jdef):
    """growth 现值贡献：Σg，clamp ≥ 0（红队 pin：static 同 kind 之和 + Σg
    ≥ 0，衰到 0 为止、归零占槽不消失）。返回 (kind, value) 或 None。"""
    g = jdef.get("growth")
    if not g:
        return None
    v = sum(jk.get("g", []))
    floor = -_static_sum(jdef, g[0]["op"][0])
    if v <= floor:
        return None if floor >= 0 else (g[0]["op"][0], floor)
    return (g[0]["op"][0], v) if v else None


def _has_scored_face(played, scoring):
    return any(played[i]["r"] in FACE_RANKS for i in scoring)


def _growth_cond_ok(played, scoring, cond):
    if cond is None:
        return True
    if cond == "cards_eq:4":
        return len(played) == 4
    if cond == "no_face_scored":
        return not _has_scored_face(played, scoring)
    return contains(played, cond)


def _growth_resets_this_hand(jdef, played, scoring):
    """reset_on 触发：本手计分含人头牌 → 该项清零且当手不贡献（Ride the Bus）。"""
    g = jdef.get("growth") or []
    return (any(item.get("reset_on") == "face_scored" for item in g)
            and _has_scored_face(played, scoring))


def _static_cond_ok(sess, played, cond):
    """static 触发的 cond 门：cards_le:N / discards_zero / 牌型 contains。"""
    if cond is None:
        return True
    if cond == "discards_zero":
        return sess["discards"] == 0
    return contains(played, cond)


def _card_pass(sess, jcfg, played, scoring, st, br, rng_c):
    """出牌牌面左→右：每张先加面值筹码，再按小丑槽左→右触发 card_scored；
    首张计分牌（retrigger.on 定位）结算完立即按次数同序复跑（含其
    card_scored 小丑，chance 不重掷）。"""
    order = sorted(scoring)
    first_face = None                     # face_first：首个计分人头牌
    for i in order:
        if played[i]["r"] in FACE_RANKS:
            first_face = i
            break
    rts = []                              # (slot, times, on) 保槽序
    for slot, jk in enumerate(sess["jokers"]):
        rt = jcfg.get(jk["id"], {}).get("retrigger")
        if rt:
            rts.append((slot, rt.get("times", 1), rt.get("on", "first_scored")))

    def score_one(i, allow_first):
        cv = chip_value(played[i]["r"])
        st["chips"] += cv
        _emit(br, st, "card", i, chips=cv)
        for slot, jk in enumerate(sess["jokers"]):
            jdef = jcfg.get(jk["id"], {})
            if jdef.get("trigger") != "card_scored":
                continue
            cond = jdef.get("cond")
            if cond == "face_first":
                if played[i]["r"] not in FACE_RANKS:
                    continue
                if i != first_face or not allow_first:
                    continue
            elif not card_match(played[i], cond):
                continue
            _fire_ops(jdef.get("ops"), sess, st, br, "joker", slot)

    tgt_first = order[0] if order else None
    tgt_face = first_face
    for i, c in enumerate(played):
        if i not in scoring:
            continue
        score_one(i, True)
        for slot, times, on in rts:       # 红队定稿：retrigger 归出牌段
            if i == (tgt_first if on == "first_scored" else tgt_face):
                for _ in range(times):
                    score_one(i, True)    # 复跑同序含 card_scored 小丑
        for slot, jk in enumerate(sess["jokers"]):
            ch = jcfg.get(jk["id"], {}).get("chance")
            if ch and ch.get("on", "card_scored") == "card_scored":
                if ch.get("cond") and not card_match(c, ch["cond"]):
                    continue
                if rng_c.draw() % ch["denom"] == 0:
                    sess["money"] += ch["money"]


def _joker_pass(sess, jcfg, played, scoring, htype, st, br, rng_m):
    """小丑槽左→右：static / hand_contains / scaler / growth 现值 / random。
    无 trigger 的机制位卡（growth-only）也在此贡献 growth。"""
    for slot, jk in enumerate(sess["jokers"]):
        jdef = jcfg.get(jk["id"], {})
        trig = jdef.get("trigger")
        if trig == "static":
            if _static_cond_ok(sess, played, jdef.get("cond")):
                _fire_ops(jdef.get("ops"), sess, st, br, "joker", slot)
        elif trig == "hand_contains":
            if contains(played, jdef.get("cond")):
                _fire_ops(jdef.get("ops"), sess, st, br, "joker", slot)
        elif trig == "scaler":
            val = _scaler_val(sess, jdef, htype)
            if jdef.get("cond") == "discards_zero":
                if val == 0:
                    _fire_ops(jdef.get("ops"), sess, st, br, "joker", slot)
            else:
                factor = max(val, 0) // jdef.get("div", 1)
                if factor:
                    _fire_ops(jdef.get("ops"), sess, st, br, "joker", slot, factor)
        gc = jdef.get("growth")
        if gc and not _growth_resets_this_hand(jdef, played, scoring):
            gv = _growth_contrib(jk, jdef)
            if gv:
                k, v = gv
                if k == "chips":
                    st["chips"] += v
                    _emit(br, st, "joker", slot, chips=v)
                else:
                    st["mult"] += v
                    _emit(br, st, "joker", slot, mult=v)
        rnd = jdef.get("random")
        if rnd:
            lo, hi = rnd.get("lo", 0), rnd.get("hi", 0)
            if hi >= lo:
                v = lo + rng_m.draw() % (hi - lo + 1)   # 闭区间
                k = rnd.get("op", "mult")
                if k == "chips":
                    st["chips"] += v
                    _emit(br, st, "joker", slot, chips=v)
                else:
                    st["mult"] += v
                    _emit(br, st, "joker", slot, mult=v)


def _held_pass(sess, jcfg, played, scoring, played_hand_idx, st, br):
    """held 类（每手，红队定稿在 joker 段之后）：held_card / held_lowest_mult，
    按小丑槽左→右。（retrigger 归出牌段；chance:on held 归关底。）"""
    hand = sess["hand"]
    held = [i for i in range(len(hand)) if i not in played_hand_idx]
    for slot, jk in enumerate(sess["jokers"]):
        jdef = jcfg.get(jk["id"], {})
        if jdef.get("trigger") == "held_card":
            for i in held:
                if card_match(hand[i], jdef.get("cond")):
                    _fire_ops(jdef.get("ops"), sess, st, br, "held", i)
        if "held_lowest_mult" in jdef:
            if held:
                mi = min(held, key=lambda i: (hand[i]["r"], i))
                v = jdef["held_lowest_mult"] * hand[mi]["r"]   # 点数 r，A=14→+28
                st["mult"] += v
                _emit(br, st, "held", mi, mult=v)


def score_play(sess, jcfg, played, played_hand_idx):
    """§5 冻结顺序算一手。返回 (score, breakdown, htype, scoring集合)。全整数。
    played_hand_idx = 出的牌在手牌里的下标集合（held 段判定手中剩余牌用）。"""
    st = {"chips": 0, "mult": 0}
    br = []
    htype, scoring_idx = hand_type(played)
    lvl = dict(sess["handLevels"][htype])
    eff = _boss_fx(sess).get("effect")
    if eff == "arm":
        # The Arm：本手降 1 级计分（临时降档不落盘；已在本型基础档则不再降）
        base = HAND_TABLE[htype]
        lvl["chips"] = max(base[0], lvl["chips"] - UPGRADE_CHIPS)
        lvl["mult"] = max(base[1], lvl["mult"] - UPGRADE_MULT)
    elif eff == "flint":
        # The Flint：基础筹码与倍率减半（整数向下取整，不落盘）
        lvl["chips"] //= 2
        lvl["mult"] //= 2
    st["chips"] += lvl["chips"]
    st["mult"] += lvl["mult"]
    _emit(br, st, "hand", htype, chips=lvl["chips"], mult=lvl["mult"])
    scoring = set(scoring_idx)
    if any(jcfg.get(j["id"], {}).get("score_all") for j in sess["jokers"]):
        scoring = set(range(len(played)))
    rng_c = _Rng(sess["seed"], "chance", sess["playCount"])
    rng_m = _Rng(sess["seed"], "misprint", sess["playCount"])
    _card_pass(sess, jcfg, played, scoring, st, br, rng_c)
    _joker_pass(sess, jcfg, played, scoring, htype, st, br, rng_m)
    _held_pass(sess, jcfg, played, scoring, played_hand_idx, st, br)
    return st["chips"] * st["mult"], br, htype, scoring


# ---------- 目标（To Do List / Mail-In Rebate：每关由 seed 换） ----------

def current_target(sess, jdef):
    t = jdef.get("target") or {}
    i = rand(sess["seed"], "target", sess["blindIndex"], 0)
    if t.get("kind") == "rank":
        return 2 + i % 13
    return TYPE_KEYS[i % len(TYPE_KEYS)]


# ---------- 出牌 / 弃牌 ----------

def reorder_joker(sess, frm, to):
    """P7-3.6：小丑槽排序（触发序 = 槽序左→右，乘区位置影响总分——Balatro 同款）。
    在现有小丑列表内移动（空槽在尾部，不参与）；growth 计数器随实例移动。"""
    js = sess.get("jokers") or []
    if not (isinstance(frm, int) and isinstance(to, int)):
        raise ValueError("位置必须是整数")
    if not (0 <= frm < len(js) and 0 <= to < len(js)):
        raise ValueError("小丑位置非法")
    if frm == to:
        return
    j = js.pop(frm)
    js.insert(to, j)


def play_hand(sess, jcfg, cards):
    """打一手（服务端权威结算，1–5 张）。返回 {score, handType, breakdown,
    state, blindCleared, over}；非法操作 raise ValueError（Boss 词条拒绝的
    文案带词条名，服务端原样回给前端）。"""
    if sess["phase"] != "blind":
        raise ValueError("当前不在盲注阶段")
    if sess["hands"] <= 0:
        raise ValueError("没有剩余出牌手数")
    fx = _boss_fx(sess)
    eff = fx.get("effect")
    if eff == "psychic" and len(cards) != 5:      # The Psychic：必须打满 5 张
        raise ValueError(_boss_msg(fx, "必须打满 5 张牌"))
    idxs = _resolve_cards(sess, cards)
    played_hand_idx = set(idxs)
    played = [sess["hand"][i] for i in idxs]
    htype, _ = hand_type(played)
    blind_types = sess.setdefault("blindTypes", [])
    if eff == "eye" and htype in blind_types:     # The Eye：每种牌型只许一次
        raise ValueError(_boss_msg(fx, "本关每种牌型只能打一次（%s 已打过）"
                                   % _TYPE_CN.get(htype, htype)))
    if eff == "mouth" and blind_types and htype != blind_types[0]:
        raise ValueError(_boss_msg(fx, "本关只许打一种牌型（已定 %s）"
                                   % _TYPE_CN.get(blind_types[0], blind_types[0])))

    sess["hands"] -= 1                       # 手数先扣（hands_left scaler 口径）
    sess["playCount"] += 1
    sess["blindTouched"] = True              # P7-1：本关已操作，跳过不可用
    sess["handTypeCounts"][htype] = sess["handTypeCounts"].get(htype, 0) + 1
    blind_types.append(htype)

    score, br, htype, scoring = score_play(sess, jcfg, played, played_hand_idx)
    sess["roundScore"] += score

    # 出牌后的成长与目标（不影响本手得分，影响下一手与钱）
    _after_play(sess, jcfg, played, scoring, htype)
    if eff == "tooth":                       # The Tooth：每打出 1 张牌 -$1（夹 0）
        sess["money"] = max(0, sess["money"] - len(played))

    # 牌回牌堆底，补手牌
    for i in sorted(played_hand_idx, reverse=True):
        sess["hand"].pop(i)
    _push_bottom(sess, played)
    _deal(sess, jcfg)

    cleared = sess["roundScore"] >= sess["blindReq"]
    over = False
    if cleared:
        sess["phase"] = "shop"
        _settle_blind(sess, jcfg)          # 领钱再开商店（用户拍板 2026-11-14）
        _open_shop(sess, jcfg)
    elif sess["hands"] <= 0:
        sess["phase"] = "over"
        sess["over"] = True
        over = True
    return {"score": score, "handType": htype, "breakdown": br,
            "state": sess, "blindCleared": cleared, "over": over}


def _after_play(sess, jcfg, played, scoring, htype):
    """本手结算后的计数器推进（growth on:hand_played / hand_contains /
    reset_on）与目标钱（To Do List）。增长发生在计分之后，下一手才吃到。"""
    for jk in sess["jokers"]:
        jdef = jcfg.get(jk["id"], {})
        g = jdef.get("growth") or []
        for gi, item in enumerate(g):
            if item.get("on") in ("hand_played", "hand_contains"):
                if _growth_cond_ok(played, scoring, item.get("cond")):
                    jk["g"][gi] += item["op"][1]
            if item.get("reset_on") == "face_scored" and _has_scored_face(played, scoring):
                jk["g"][gi] = 0
        t = jdef.get("target")
        if t and t.get("kind") == "hand_type":
            if current_target(sess, jdef) == htype:
                sess["money"] += t.get("money", 0)


def discard_cards(sess, jcfg, cards):
    """弃一次牌（1~5 张）。弃掉的牌回牌堆底并补手牌；触发
    target(rank) 钱与 growth on:discard。返回 state。"""
    if sess["phase"] != "blind":
        raise ValueError("当前不在盲注阶段")
    if sess["discards"] <= 0:
        raise ValueError("没有剩余弃牌次数")
    idxs = _resolve_cards(sess, cards)
    dropped = [sess["hand"][i] for i in idxs]
    sess["blindTouched"] = True              # P7-1：本关已操作，跳过不可用
    faces = sum(1 for c in dropped if _is_face(c))
    sess["maxDiscardFaces"] = max(sess["maxDiscardFaces"], faces)

    for jk in sess["jokers"]:
        jdef = jcfg.get(jk["id"], {})
        # Mail-In Rebate：弃掉指定点数的牌每张 +$N（per:"discarded"）
        t = jdef.get("target")
        if t and t.get("kind") == "rank":
            tgt = current_target(sess, jdef)
            for c in dropped:
                if c["r"] == tgt:
                    sess["money"] += t.get("money", 0)
        g = jdef.get("growth") or []
        for gi, item in enumerate(g):
            if item.get("on") == "discard":
                jk["g"][gi] += item["op"][1]

    sess["discards"] -= 1
    sess["discardsUsed"] += 1
    for i in sorted(idxs, reverse=True):
        sess["hand"].pop(i)
    _push_bottom(sess, dropped)
    _deal(sess, jcfg)
    return sess


# ---------- 商店 ----------

def _shop_pair(sess, jcfg):
    """seed + shopNo 派生 2 张候选（池内均匀；**已拥有小丑移出池**——用户实报
    买过的小丑仍上架、可买两张同名；Balatro 原版买过即移出商店池，P7-3 修）。"""
    owned = {j["id"] for j in sess["jokers"]}
    ids = sorted(k for k in jcfg.keys() if k not in owned)
    if len(ids) < 2:
        return list(ids)
    i = rand(sess["seed"], "shop", sess["shopNo"], 0) % len(ids)
    j = rand(sess["seed"], "shop", sess["shopNo"], 1) % (len(ids) - 1)
    if j >= i:
        j += 1
    return [ids[i], ids[j]]


def _shop_consumable(sess):
    """本店货架上的 1 张消耗品（星球/塔罗同池均匀，seed + shopNo 派生）。
    无消耗品池（旧会话 / 数据坏）返回 ""。"""
    pool = _cpool(sess)
    if not pool:
        return ""
    return pool[rand(sess["seed"], "shopc", sess["shopNo"], 0) % len(pool)]


def _shop_pack(sess):
    """本店补充包内容（PACK_SIZE 张互不相同的消耗品，seed + shopNo 派生）；
    未购前内容不下发（B.1 形状只给价），买后回包/待选态才展开。"""
    pool = _cpool(sess)
    if len(pool) < PACK_SIZE:
        return []
    picks = []
    for k in range(PACK_SIZE):
        cand = [x for x in pool if x not in picks]
        if not cand:
            break
        picks.append(cand[rand(sess["seed"], "shoppack", sess["shopNo"], k) % len(cand)])
    return picks


def _free_rerolls_of(sess, jcfg):
    return sum(jcfg.get(j["id"], {}).get("free_rerolls", 0)
               for j in sess["jokers"])


def _open_shop(sess, jcfg):
    # P7-1 一次性商店标签：优惠券（全店小丑免费）/ D6（重掷从 $0 起）。
    # 每次开店先重置上一店的标记，再消费本店生效的标签（同 effect 多张一次
    # 只消费一张，剩下的留给之后的店）。
    sess["shopFree"] = False
    tid, _ = _consume_tag_effect(sess, "shop_free")
    if tid:
        sess["shopFree"] = True
    sess["shopNo"] += 1
    sess["shopJokers"] = _shop_pair(sess, jcfg)
    sess["shopConsumable"] = _shop_consumable(sess)
    sess["shopPack"] = _shop_pack(sess)
    sess["pendingPack"] = []             # 上一店没选完的补充包作废（防御；next 已拦）
    sess["rerollCost"] = REROLL_BASE
    tid, _ = _consume_tag_effect(sess, "reroll_free")
    if tid:
        sess["rerollCost"] = 0               # D6：首次重掷免费，之后每次 +$1
    sess["freeRerolls"] = _free_rerolls_of(sess, jcfg)


def _cons_entry(sess, cid):
    """消耗品展示条目（state/shop/pack 共用）：{id,name,desc,kind,effect,param,icon}。
    effect/param 是机器读集（前端判「目标类塔罗」进选牌模式），其余给人看。"""
    d = _cdefs(sess).get(cid) or {}
    return {"id": cid,
            "name": d.get("name") or cid,
            "desc": d.get("desc") or "",
            "kind": d.get("kind") or "tarot",
            "effect": d.get("effect") or "",
            "param": dict(d.get("param") or {}),
            "icon": d.get("icon") or ""}


def shop_view(sess, jcfg):
    """商店对象（B.1 冻结形状）：jokers 展开 + rerollCost + upgradeCost +
    cashout（服务端算好一个数）。phase != shop 返回 None。
    P7-1：带 free（优惠券生效，本店小丑全免费，商品 cost 按 0 下发）。
    P7-3：货架加 consumables（1 张 $3 星球/塔罗）与 pack（$4，内容买后展开）；
    pendingPack = 已买未选的补充包 3 张（断线恢复后前端据此重开 3 选 1）。"""
    if sess["phase"] != "shop":
        return None
    free = bool(sess.get("shopFree"))
    js = []
    for jid in sess["shopJokers"]:
        jdef = jcfg.get(jid, {})
        js.append({"id": jid, "name": jdef.get("name", jid),
                   "desc": jdef.get("desc", ""),
                   "cost": 0 if free else jdef.get("cost", 0),
                   "sticker": jdef.get("sticker", "")})
    cons = []
    cid = sess.get("shopConsumable") or ""
    if cid and cid in _cdefs(sess):
        e = _cons_entry(sess, cid)
        e["cost"] = CONSUMABLE_COST
        cons.append(e)
    pack = None
    if sess.get("shopPack"):
        pack = {"cost": PACK_COST, "size": len(sess["shopPack"])}
    pending = [_cons_entry(sess, x) for x in (sess.get("pendingPack") or [])]
    nums = _level_nums(sess)
    upgrade = {}
    for t in TYPE_KEYS:
        lvl = int(nums.get(t, 1)) - 1
        upgrade[t] = UPGRADE_BASE + UPGRADE_STEP * lvl
    gain = sess.get("lastGain") or {"base": 0, "hands": 0, "interest": 0, "total": 0}
    return {"jokers": js, "consumables": cons, "pack": pack,
            "pendingPack": pending, "rerollCost": sess["rerollCost"],
            "upgradeCost": upgrade, "gain": dict(gain), "free": free}


def _payout(sess):
    """本关入账明细：过关奖励 + 剩余出牌每手 $1 + 利息（每 $5 得 $1、上限 $5）。
    利息按结账当时手上的钱计（含 round_end 小丑刚进的钱，与 Balatro 同序）。"""
    base = BLIND_REWARD[sess["blindNo"]]
    hands_pay = sess["hands"]
    interest = min(sess["money"] // INTEREST_STEP, INTEREST_CAP)
    return {"base": base, "hands": hands_pay, "interest": interest,
            "total": base + hands_pay + interest}


def sell_value(jdef):
    """卖价 = 买入价一半向下取整、最低 $1（Balatro 同款；卖出不影响收藏图鉴——买过即解锁）。"""
    return max(1, jdef.get("cost", 0) // SELL_DIV)


def _settle_blind(sess, jcfg):
    """过关即结账（2026-11-14 用户拍板「领钱再开商店」）：round_end 钱/计数 +
    chance held + destroy → 本关入账当场进钱并记 lastGain 明细。进商店时钱已到账。
    P7-1：Boss 关结算时投资标签每张 +param.money（持久标签，不消耗；在入账
    之后加，不参与本关利息计算）。"""
    _round_end(sess, jcfg)
    gain = _payout(sess)
    sess["money"] += gain["total"]
    sess["lastGain"] = gain
    if sess.get("blindNo") == 2:
        for tid in list(_tags(sess)):
            if _tag_effect(sess, tid) == "money_boss":
                sess["money"] += _tag_param(sess, tid, "money", 25)


def shop_action(sess, jcfg, action, arg=None):
    """商店动作：buy | buy_pack | upgrade | reroll | sell | next（cashout=兼容别名，
    只推进不发钱）。返回 {state, shop?, pack?}（phase 仍为 shop 时带 shop；
    buy_pack 带 pack=[3 张消耗品 id]，服务端展开下发 3 选 1）。

    P7-3：buy 支持小丑与消耗品两种货架商品（arg 命中哪个就买哪个）；补充包
    buy_pack 买下后内容存 pendingPack，open_pack 选 1 进槽；待选期间不许离店
    （next/cashout 拒绝），避免玩家花钱买包又空手走。"""
    if sess["phase"] != "shop":
        raise ValueError("当前不在商店阶段")
    pack_bought = None
    if action == "buy":
        if arg in sess["shopJokers"]:
            jdef = jcfg.get(arg)
            if not jdef:
                raise ValueError("未知小丑")
            if len(sess["jokers"]) >= MAX_JOKERS:
                raise ValueError("小丑槽已满")
            cost = 0 if sess.get("shopFree") else jdef.get("cost", 0)  # 优惠券：全店免费
            if sess["money"] < cost:
                raise ValueError("钱不够")
            sess["money"] -= cost
            sess["jokers"].append(_new_joker(arg, jdef, sess["jokerSeq"]))
            sess["jokerSeq"] += 1
            sess["shopJokers"].remove(arg)
        elif arg and arg == (sess.get("shopConsumable") or ""):
            if len(sess.get("consumables") or []) >= MAX_CONSUMABLES:
                raise ValueError("消耗品槽已满")
            if sess["money"] < CONSUMABLE_COST:
                raise ValueError("钱不够")
            sess["money"] -= CONSUMABLE_COST
            sess.setdefault("consumables", []).append(
                {"uid": sess.get("consumableSeq", 1), "id": arg})
            sess["consumableSeq"] = sess.get("consumableSeq", 1) + 1
            sess["shopConsumable"] = ""
        else:
            raise ValueError("该商品不在售")
    elif action == "buy_pack":
        if not sess.get("shopPack"):
            raise ValueError("补充包已售出")
        if len(sess.get("consumables") or []) >= MAX_CONSUMABLES:
            raise ValueError("消耗品槽已满")
        if sess.get("pendingPack"):
            raise ValueError("先把上一包选完")
        if sess["money"] < PACK_COST:
            raise ValueError("钱不够")
        sess["money"] -= PACK_COST
        pack_bought = list(sess["shopPack"])
        sess["pendingPack"] = list(pack_bought)
        sess["shopPack"] = []
    elif action == "upgrade":
        if arg not in HAND_TABLE:
            raise ValueError("未知牌型")
        lvl = int(_level_nums(sess).get(arg, 1)) - 1
        cost = UPGRADE_BASE + UPGRADE_STEP * lvl
        if sess["money"] < cost:
            raise ValueError("钱不够")
        sess["money"] -= cost
        chips, mult = _planet_step(sess, arg)
        _gain_hand_level(sess, arg, chips, mult, 1)
    elif action == "reroll":
        if sess["freeRerolls"] > 0:
            sess["freeRerolls"] -= 1          # Chaos the Clown：免费，不推高价
        else:
            if sess["money"] < sess["rerollCost"]:
                raise ValueError("钱不够")
            sess["money"] -= sess["rerollCost"]
            sess["rerollCost"] += REROLL_STEP
        sess["shopNo"] += 1
        sess["shopJokers"] = _shop_pair(sess, jcfg)
        sess["shopConsumable"] = _shop_consumable(sess)
        sess["shopPack"] = _shop_pack(sess)
    elif action == "sell":
        slot = next((j for j in sess["jokers"] if str(j.get("uid")) == str(arg)), None)
        if slot is None:
            raise ValueError("没有这张小丑")
        sess["money"] += sell_value(jcfg.get(slot["id"], {}))
        sess["jokers"].remove(slot)
    elif action in ("next", "cashout"):
        # next = 旧「兑现」动词（2026-11-14 重构）：钱已在进店时结清，这里只推进。
        # cashout 保留为兼容别名（不再发钱）。P7-3：补充包买了必须选完才能走。
        if sess.get("pendingPack"):
            raise ValueError("补充包还没选，先开包")
        _advance_blind(sess, jcfg)
    else:
        raise ValueError("未知商店动作")
    out = {"state": sess}
    if pack_bought is not None:
        out["pack"] = pack_bought
    if sess["phase"] == "shop":
        out["shop"] = shop_view(sess, jcfg)
    return out


# ---------- 消耗品使用 / 补充包开启（P7-3） ----------

_TARGET_EFFECTS = ("suit_convert", "rank_up", "destroy_cards")


def _resolve_use_cards(sess, cards, maxn):
    """消耗品选牌参数归一：1..maxn 张手牌下标（去重、0 起，出牌序 = 升序）。
    目标类塔罗专用；planet / 钱类不需要 cards。"""
    hand = sess["hand"]
    if not isinstance(cards, (list, tuple)) or not (1 <= len(cards) <= maxn):
        raise ValueError("选 1~%d 张手牌" % maxn)
    used, idxs = set(), []
    for c in cards:
        if isinstance(c, bool) or not isinstance(c, int):
            raise ValueError("手牌下标非法")
        if not (0 <= c < len(hand)) or c in used:
            raise ValueError("手牌下标非法")
        used.add(c)
        idxs.append(c)
    return sorted(idxs)


def use_consumable(sess, jcfg, uid, cards=None):
    """使用一个消耗品（星球/塔罗）。返回 {id, effect, source, detail, cards}；
    非法操作 raise ValueError（服务端原样回前端）。

    规则（P7-3 拍板）：
      - 星球 hand_level 立即生效（盲注/商店都可）；钱类塔罗（Hermit/Temperance）
        随时可用；目标类塔罗（改花色/升点/销毁）**仅盲注阶段**且必须选 1~max 张。
      - 愚者 copy_last 复制上一张用过的消耗品（自身除外），同样走目标校验；
        使用愚者不更新 lastConsumable（否则连用两张愚者会自我复制）。
      - 用后消耗品离槽；lastConsumable 只记真正生效的消耗品 id。"""
    phase = sess.get("phase")
    if phase not in ("blind", "shop"):
        raise ValueError("本局已经结束")
    slots = sess.setdefault("consumables", [])
    slot = next((x for x in slots if str(x.get("uid")) == str(uid)), None)
    if slot is None:
        raise ValueError("没有这张消耗品")
    cid = str(slot.get("id") or "")
    d0 = _cdefs(sess).get(cid)
    if not d0:
        raise ValueError("未知消耗品")
    eff0 = d0.get("effect") or ""
    eff, param, source = eff0, dict(d0.get("param") or {}), cid
    if eff0 == "copy_last":
        last = str(sess.get("lastConsumable") or "")
        d2 = _cdefs(sess).get(last) if last else None
        if not last or last == cid or not d2 or d2.get("effect") == "copy_last":
            raise ValueError("没有可复制的消耗品（先使用一张别的）")
        eff = d2.get("effect") or ""
        param = dict(d2.get("param") or {})
        source = last
    idxs = []
    if eff in _TARGET_EFFECTS:
        if phase != "blind":
            raise ValueError("目标类塔罗只能在盲注阶段使用")
        maxn = int(param.get("max", 3))
        idxs = _resolve_use_cards(sess, cards, maxn)
    detail = {}
    if eff == "hand_level":
        t = str(param.get("handType") or "")
        if t not in HAND_TABLE:
            raise ValueError("未知牌型")
        chips = int(param.get("chips", UPGRADE_CHIPS))
        mult = int(param.get("mult", UPGRADE_MULT))
        _gain_hand_level(sess, t, chips, mult, 1)
        detail = {"handType": t, "chips": chips, "mult": mult,
                  "level": _level_nums(sess)[t],
                  "now": dict(sess["handLevels"][t])}
    elif eff == "suit_convert":
        s = int(param.get("suit", 0))
        if s not in (0, 1, 2, 3):
            raise ValueError("未知花色")
        for i in idxs:
            sess["hand"][i]["s"] = s
        detail = {"suit": s, "cards": list(idxs)}
    elif eff == "rank_up":
        for i in idxs:
            r = int(sess["hand"][i]["r"]) + 1
            sess["hand"][i]["r"] = 2 if r > 14 else r     # K→A、A→2 回绕
        detail = {"cards": list(idxs)}
    elif eff == "destroy_cards":
        for i in sorted(idxs, reverse=True):
            sess["hand"].pop(i)                           # 手牌变少，牌堆不回收
        detail = {"cards": list(idxs), "handLeft": len(sess["hand"])}
    elif eff == "money_double":
        cap = int(param.get("cap", 20))
        before = int(sess["money"])
        gain = min(before, cap)                    # 翻倍，增量封顶 $20（Balatro 原表口径）
        sess["money"] = before + gain
        detail = {"money": sess["money"], "gain": gain, "cap": cap}
    elif eff == "sell_value":
        cap = int(param.get("cap", 50))
        total = sum(sell_value(jcfg.get(j["id"], {})) for j in sess["jokers"])
        gain = min(total, cap)
        sess["money"] += gain
        detail = {"money": sess["money"], "gain": gain, "cap": cap}
    else:
        raise ValueError("消耗品效果未知：%s" % eff)
    slots.remove(slot)
    if eff0 != "copy_last":                               # 愚者不覆盖上张记录
        sess["lastConsumable"] = cid
    return {"id": cid, "effect": eff, "source": source,
            "detail": detail, "cards": idxs}


def open_pack(sess, idx):
    """从已购补充包 3 张里选 1 进消耗品槽（其余弃掉，不留存）。
    返回 {id}；idx = 0..len-1（服务端校验）。"""
    if sess.get("phase") != "shop":
        raise ValueError("当前不在商店阶段")
    pending = list(sess.get("pendingPack") or [])
    if not pending:
        raise ValueError("没有待选的补充包")
    if isinstance(idx, bool) or not isinstance(idx, int) or not (0 <= idx < len(pending)):
        raise ValueError("选择补充包里的哪一张？")
    if len(sess.get("consumables") or []) >= MAX_CONSUMABLES:
        raise ValueError("消耗品槽已满")
    cid = pending[idx]
    if cid not in _cdefs(sess):
        raise ValueError("补充包内容损坏")
    sess.setdefault("consumables", []).append(
        {"uid": sess.get("consumableSeq", 1), "id": cid})
    sess["consumableSeq"] = sess.get("consumableSeq", 1) + 1
    sess["pendingPack"] = []                              # 其余弃掉
    return {"id": cid}


def _round_end(sess, jcfg):
    """关底结算：round_end 钱（Golden / Delayed Gratification / Faceless）→
    chance on:held 关底一次（红队 pin）→ growth on:round_end（Popcorn，
    从买入后的下一个关底起算）→ destroy 1/denom 自毁。"""
    for jk in sess["jokers"]:
        jdef = jcfg.get(jk["id"], {})
        if jdef.get("trigger") == "round_end":
            cond = jdef.get("cond")
            if cond == "no_discards_used":
                if sess["discardsUsed"] != 0:
                    continue
            elif cond is not None and cond.startswith("discarded_face_ge:"):
                if sess["maxDiscardFaces"] < int(cond.split(":", 1)[1]):
                    continue
            for op in jdef.get("ops") or []:
                if op[0] == "money":
                    n = op[1]
                    if jdef.get("per") == "discards":
                        n *= sess["discards"]
                    sess["money"] += n
        ch = jdef.get("chance")
        if ch and ch.get("on") == "held":     # 关底一次：对当时手中匹配牌掷
            rng = _Rng(sess["seed"], "heldchance", sess["blindIndex"], jk["uid"])
            for c in sess["hand"]:
                if ch.get("cond") and not card_match(c, ch["cond"]):
                    continue
                if rng.draw() % ch["denom"] == 0:
                    sess["money"] += ch["money"]
        g = jdef.get("growth") or []
        for gi, item in enumerate(g):
            if item.get("on") == "round_end":
                jk["g"][gi] += item["op"][1]
    keep = []
    for slot, jk in enumerate(sess["jokers"]):
        d = jcfg.get(jk["id"], {}).get("destroy")
        if d and rand(sess["seed"], "destroy", sess["blindIndex"], slot) % d["denom"] == 0:
            continue                           # 自毁
        keep.append(jk)
    sess["jokers"] = keep


def _advance_blind(sess, jcfg):
    """兑现后推进：盲注序号 +1；blindIndex 10 起自动进无尽层（基数 ×2.5）。
    Boss 关（blindNo==2）在此时抽词条（P7-2）：词条只挂 Boss 关，小盲/大盲
    无词条；param.hp_mult / param.hands 在开盲注瞬间生效。"""
    sess["blindIndex"] += 1
    bi = sess["blindIndex"]
    sess["ante"] = (bi - 1) // 3 + 1
    sess["blindNo"] = (bi - 1) % 3
    sess["endless"] = sess["ante"] >= 4
    sess["boss"] = _pick_boss(sess) if sess["blindNo"] == 2 else ""
    px = _boss_fx(sess).get("param") or {}
    sess["blindReq"] = blind_req(sess["ante"], sess["blindNo"], px.get("hp_mult"))
    sess["roundScore"] = 0
    sess["discardsUsed"] = 0
    sess["maxDiscardFaces"] = 0
    sess["hands"] = px.get("hands") or HANDS_PER_BLIND   # The Needle：只有 1 手
    sess["discards"] = effective_discards(sess, jcfg)    # The Water 在此清零
    sess["blindTypes"] = []
    sess["blindTouched"] = False             # P7-1：新关重新可用跳过
    # P7-1 杂耍标签：进入下一关时消费，整关有效（handBonus 只活这一关）
    sess["handBonus"] = 0
    tid, _ = _consume_tag_effect(sess, "hand_size")
    if tid:
        sess["handBonus"] = _tag_param(sess, tid, "amount", 3)
    sess["deck"] = shuffle_deck(sess["seed"], bi)
    sess["discardPile"] = []          # P7-3.5：弃牌堆随盲注重置
    sess["reshuffleNo"] = 0
    sess["hand"] = []
    _deal(sess, jcfg)
    sess["depth"] = max(sess["depth"], bi)
    sess["phase"] = "blind"


# ---------- 跳过盲注（P7-1：小盲/大盲可跳，换一个标签） ----------

def skip_blind(sess, jcfg, bcfg=None):
    """跳过当前小盲/大盲：不结算、不打牌、不拿过关奖励，抽一个标签并直接
    推进到下一关。门禁（can_skip）：phase=='blind'、blindNo∈{0,1}、本关未出/
    弃过牌；Boss 关拒绝。

    返回 {"tags":[本次获得的标签 id...], "skipped":{ante,blindNo,blindIndex},
          "state": sess}。bcfg 参数保留与 _advance_blind 同签名（当前不用：
    Boss 词条池已在会话 bossDefs 快照里）。"""
    if sess.get("phase") != "blind":
        raise ValueError("当前不在盲注阶段")
    if sess.get("blindNo") not in (0, 1):
        raise ValueError("Boss 盲注不能跳过")
    if _blind_touched(sess):
        raise ValueError("本关已经出过牌或弃过牌，不能跳过")
    tid = _draw_tag(sess, 0)
    if not tid:
        raise ValueError("本局没有可用的标签池")
    skipped = {"ante": sess.get("ante"), "blindNo": sess.get("blindNo"),
               "blindIndex": sess.get("blindIndex")}
    sess["skipCount"] = int(sess.get("skipCount") or 0) + 1   # 速度标签按含本次计
    was_double = bool(sess.get("doubleTag"))
    if was_double:
        sess["doubleTag"] = False
    gained = [gain_tag(sess, tid, 0)]
    if was_double:
        extra = _draw_tag(sess, 1)
        if extra:
            gained.append(gain_tag(sess, extra, 1))
    _advance_blind(sess, jcfg)               # 只推进，不跑 _settle_blind
    return {"tags": gained, "skipped": skipped, "state": sess}
