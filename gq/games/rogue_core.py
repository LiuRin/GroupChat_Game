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
  ante              int    1..n；1~8 主局（B8 八章口径），≥9 即无尽层
  blindNo           int    0 小盲注 / 1 大盲注 / 2 Boss 盲注
  endless           bool   ante>8（Ante 9+）时 True；Ante 8 的 Boss 是终局 Boss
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
  handLevels        {type:{chips,mult}}  12 牌型现值（含升级加成；旧会话载入时补齐）
  handTypeCounts    {type:int}  本局各牌型已打次数（hand_type_plays 用）
  playCount         int    全局出牌序号（chance/misprint 随机流锚点）
  shopJokers        [id..] 当前商店在售小丑 id（≤2；买走即移除）
  shopNo            int    商店实例序号（每次进店/重掷 +1，商店随机锚点）
  jokerPool         [id..] | None  P7-6 本局小丑池（= 已拥有贴纸 ∩ 映射表；
                    None/缺失 = 旧会话/测试直开，按 jcfg 全池）
  jokerSeen         [id..]  P7-6 本局商店已出现过的小丑（无放回；买没买/重掷
                    都算，卖出也不回收；池耗尽回退全池并允许重复）
  pdefs             {id:包定义快照}  PC 补充包池（data/rogue_packs.json 开局定格；
                    旧存档无此字段 = 内建三包兜底，均匀三选一零漂移）
  shopPacks         [{key:包id, items:[{cid}|{card}]}...]  本店补充包位（基础 2 位
                    + Voucher pack_slots；重掷不刷新；买走的位清空）
  pendingPackKind   str    已购待选补充包的包 id（open_pack 后清空；旧会话历史值
                    arcane/celestial/spectral 仍是合法 id）
  extraCards        [{cid,r,s,enh?,seal?,ed?}..] 隐生副本 + 标准包新牌，保留完整
                    牌面，每关重洗并回牌组，允许 >52；销毁按独立 cid 逐张移除
  rerollCost        int    本店当前重掷价（$5 起，付费重掷每次 +$1；免费
                           重掷不推高价，换店重置）
  freeRerolls       int    本店剩余免费重掷次数（Chaos the Clown）
  rerolls           int    P8 本局累计商店重掷次数（Flash Card scaler；免费
                           重掷也计，随会话持久化）
  glassBroken       int    P8 本局累计碎掉的玻璃牌张数（Glass Joker 乘区成长）
  jokersSold        int    P8 本局累计卖出的小丑张数（Campfire 乘区成长）
  luckyTriggers     int    P9 本局累计 Lucky 增强成功触发次数（Lucky Cat 乘区成长；
                           +倍率与 +$ 各算一次，跨关累计）
  packsSkipped      int    P10a 本局跳过补充包次数（Red Card scaler）
  tarotsUsed        int    P10a 本局使用塔罗次数（Fortune Teller scaler；
                           按消耗品自身 kind='tarot' 计数，愚者也计）
  planetsUsed       int    P10b 本局使用星球次数（Constellation xgrowth；
                           按消耗品自身 kind='planet' 计数）
  makeSeq           int    P10a 造卡随机流序号（8 Ball/Superposition/
                           Hallucination/Riff-Raff/Cartomancer 共用；只有真正
                           生成成功才 +1，槽满不消耗随机流）
  depth             int    已达最深盲注序号（与 st_max rogue_best_depth 同口径）
  over              bool   True = 手牌耗尽未击破，终局
  blindTouched      bool   本关已出过牌/弃过牌（P7-1：跳过只允许在未操作时；
                           play/discard 置 True，_advance_blind 清零）

P7-1 标签（跳过小盲/大盲换奖励；定义在 data/rogue_tags.json，服务端开局整包
传入 new_session(tcfg=…)——引擎只认 effect 词表，对具体标签名零知识）：
  tagDefs           {id:{name,desc,effect,param,min_ante,weight}}  标签池快照
                    （开局定格；min_ante/weight 是 T2 抽取规则；旧存档无此字段 =
                    无标签池，跳过会明确报错）
  tags              [id...]  已获得/生效中的标签（按获得顺序；同 id 可重复）
  skipCount         int   本局已跳过关数（速度标签按此计价）
  handBonus         int   本关手牌加值（杂耍标签：进入下一关时 +3，整关有效，
                    再下一关清零）
  shopFree          bool  本店小丑全部免费（优惠券标签在 _open_shop 消费后置位，
                    下次开店重置；只影响 buy，不影响升级/重掷）
  shopFreeIds       [jid..]  本店指定免费小丑（T2 稀有/版本标签）
  doubleTag         bool  双倍标签生效中（下一次获得标签时额外再抽 1 个）
  tagFreePacks      [{kind,mega}]  下一店免费补充包（_open_shop 消费）
  tagFreeJokers     [{rarity,ed}]  下一店免费小丑/版本（_open_shop 消费）
  tagVoucherExtra   int   下一店额外信物数（_open_shop 每次消费 1）
  bossFreeRerolls   int   Boss 免费重骰次数（不占 bossRerolls 上限）
  unusedDiscards    int   本局结算累计未用弃牌（废料标签计价）

标签 effect 词表（引擎全部认得的具体语义就这些）：
  money_boss    Boss 关 _settle_blind 时 +param.money（持久，不消耗）
  shop_free     下一次 _open_shop 消费，本店买小丑 cost=0（一次性）
  hand_size     下一次 _advance_blind 消费，本关 effective_hand_size +param.amount（一次性）
  reroll_free   下一次 _open_shop 消费，本店 rerollCost 从 0 起（一次性）
  hand_level    立即：seed 派生随机牌型 +param.chips/+param.mult（默认 +30/+3）
  money_double  立即：money=min(money×2, param.cap)
  double_tag    立即：doubleTag=True（下一次获得标签额外抽 1 个）
  money_speed   立即：+max(param.min, param.per × skipCount)
  voucher_extra 立即挂账：下一店 _open_shop 额外一张 Voucher（shopVoucher2）
  boss_free_reroll 立即挂账：Boss 关免费重骰 1 次（不占次数）
  free_pack     立即挂账：下一店免费包位 {kind: card|tarot|planet|joker|spectral, mega}
  free_joker    立即挂账：下一店免费小丑 {rarity}
  free_edition  立即挂账：下一店第一张基础小丑免费并附版本 {ed}
  money_per_played        立即：+param.per × playCount
  money_per_unused_discard 立即：+param.per × unusedDiscards
  topup         立即：最多 param.n 张 param.rarity 小丑（槽位不足即停）
跳过动作：仅 phase=='blind' 且 blindNo∈{0,1} 且未出/弃过牌；不跑
_settle_blind（不结算、不拿过关奖励），抽标签后直接 _advance_blind。抽取用
draw_tag（按 min_ante 过滤 + weight 加权）等概率取池（无 exhaustion）；
双倍的额外标签用同一流序号 1。

Boss 词条（P7-2 起数据驱动；B8（2026-11-17）扩到 Balatro 全量 28 个并引入
终局结构。定义在 data/rogue_bosses.json，服务端开局整包传入
new_session(bcfg=…)——引擎对具体词条名零知识，只认 effect 词表）：
  bossDefs          {id:{name,effect,param,showdown}}  词条池快照（开局定格，
                    旧存档无此字段 = 无 Boss，兼容）；抽取/生效全程只读会话
  bossSeen          [id...]  本局已出词条（exhaustion 规则：同一词条不重复出现
                    直到池内其他词条都出过，池轮完清空重抽，Balatro 同款）
  boss              str     当前盲注挂的词条 id；小盲/大盲/无池 = ""
  bossPhases        int     当前 Boss 的分段数（v4 多阶段词条 phases；≥2 = 多阶段
                            进行中，0/缺键 = 普通 Boss，旧会话零漂移）
  bossPhase         int     当前第几段（1 起；仅 bossPhases≥2 时存在）
  bossPhaseLeft     int     当前段剩余目标分（= ceil(总目标/n)；每手伤害先扣它，
                            溢出不结转；进新段才重置）
  bossPhaseSkipped  bool    战前放弃分段（boss_phase_skip）：按普通 Boss 打，
                            不拿迎战奖励
  phaseClears       int     本局完整迎战打完全部段的 Boss 数（引擎只计数；
                            迎战额外积分发放由编排层做）
  blindTypes        [type...]  本关已打过的牌型（The Eye / The Mouth 判定，
                    每关推进时清零）
  mostPlayed        str     关初定格的「最常打牌型」（The Ox 判定源；本关出牌
                    不改变它，Balatro 同款）
  antePlayed        [cid...] 本 Ante 已打过的物理牌（The Pillar 削弱判定；
                    进新 Ante 清零）
  soldAtBlind       int     本关开始时的 jokersSold 基线（Verdant Leaf 解除判定：
                    本关卖过 1 张小丑 → jokersSold > soldAtBlind → 全削解除）
  fdSeq/bellSeq     int     每关随机流序号（面朝下抽牌骰 / 铃指认骰，推进清零）
  fdFirstPending    bool    The House「只翻本关首手」开关（首关发牌后复位）

主局结构（B8）：Ante 1~8 = 主局（每章 3 关共 24 关），Ante 8 的 Boss 关打
「终局 Boss」（数据 showdown=true 的 5 个：Amber Acorn / Verdant Leaf /
Violet Vessel / Crimson Heart / Cerulean Bell）；Ante 9 起进无尽层，之后每
8 个 Ante（16/24/32…）的 Boss 关再出终局 Boss。普通词条与终局词条分池抽取
（互不串池）；挑战 force_boss 不分池（「每个 Ante 同词条」优先于终局结构，
已在 bossDefs 且过 min_ante 即生效）。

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
  debuff_suit   指定花色的牌被削弱（param.suit 0..3；The Goad ♠0 /
                 The Head ♥1 / The Club ♣2 / The Window ♦3）。万能牌视为
                 任意花色一并被削弱
  debuff_face   人头牌被削弱（The Plant；param.min_ante=4 最低 Ante 限制）
  hook     The Hook：每打过一手，随机把手里 2 张弃进弃牌堆（不足 2 弃光），
           之后按常规补牌；随机由 seed 派生（锚点 blindIndex+playCount）
  ox       The Ox：打出「最常打牌型」（mostPlayed，关初定格）→ 钱包清零
           （param.min_ante=6）
  facedown 面朝下家族（param.fd 规则 + 手牌 fd 标记；面朝下只是看不见，
           照样能出、照常计分不削弱）：fd="first"（The House 本关首手全翻）/
           fd="chance"+denom=7（The Wheel 每张抽牌 1/7）/
           fd="face"（The Mark 人头牌）/ fd="after_play"（The Fish 出牌后
           补牌全翻）；fd 序锚点 = blindIndex + 每关抽牌序 fdSeq
  pillar   The Pillar：本 Ante 打过的牌（cid 粒度）全部削弱（进新 Ante 清零）
  serpent  The Serpent：出牌/弃牌后恒抽 3 张（不再补到手牌上限，手牌可超
           上限；牌堆空则抽多少算多少）
  acorn    Amber Acorn（终局）：关初全部小丑翻面朝下并按 seed 洗牌序重排——
           面朝下只是隐藏身份，效果照常触发；关底翻回
  leaf     Verdant Leaf（终局）：本关全部牌被削弱，直到本关卖掉 1 张小丑
           （卖出需盲注阶段可用——shop_action sell 已放宽到 blind）
  crimson  Crimson Heart（终局）：每手由 seed 禁用一个随机小丑（本手出牌段/
           小丑段/held 段全跳，每手换一个）
  bell     Cerulean Bell（终局）：指认 1 张手牌强制选中——出牌必须含它，
           弃牌必带它（选满 5 张不含铃牌拒绝）；铃牌离手后重新随机指认
  phases   多阶段 Boss（v4 无尽专属，2026-11-18；param.n 段 + param.min_ante=9，
           只进普通池——终局位不抽）：总血量 = blindReq（Stake/挑战/CC 的
           boss_scale / all_blind_scale 先乘总目标再拆段），ceil 均分 n 段；
           每手伤害先扣当前段剩余（bossPhaseLeft），溢出浪费不结转；当前段
           清空且还有剩余段 → 进下一段（本关不结束、不进店、不发过关奖励，
           hands 正常扣）；最后一段清空才走过关流程。战前（未出牌）可用
           boss_phase_skip 放弃分段按普通 Boss 打。段数夹在
           2..max(2, effective_hands)——手数不够缩段，不允许不可打局面。
           与 param.hands 限制词条互斥（数据侧不叠加）
  param.hp_mult  血量系数（默认 Boss=2× 已烘进曲线值；The Wall=4、
                 The Needle=1、终局 The Violet Vessel=6 整体替换后再乘
                 BLIND_MULT）
  param.hands    本关出牌手数（The Needle=1）
  param.min_ante 词条最早出现的 Ante（照 wiki：Ox=6/Serpent=5/Plant=4/
                 Eye=Tooth=3/House 等=2；_pick_boss 过滤，未到 Ante 不进池）
  param.reward   本关过关奖励覆盖（终局词条 = 8，wiki：Showdown reward $8；
                 普通 Boss 缺省 $5；Stake/挑战 blind_reward 覆盖在其后生效）

「削弱」语义（P8 定稿，Balatro 同款）：debuffed 牌在出牌段与 held 段都
不产生任何数值/触发——不加面值筹码、不触发版本/增强/蜡封/card_scored/
chance，也不作为 held 类触发源（Steel/held_card/held_lowest_mult/关底
黄金/蓝封都跳过）；但**仍计入牌型判定与 contains 条件**（The Goad 下
♠ 同花仍是同花，只是五张都不计分）。

P7-3 消耗品（星球/塔罗 ×2 槽 + 商店补充包；定义在 data/rogue_consumables.json，
服务端开局整包传入 new_session(ccfg=…)，引擎只认 effect 词表与 param 键）：
  cdefs           {id:{name,desc,kind,effect,param,icon}}  开局定格快照
  consumables     [{"uid":int,"id":str}...]  持有槽（≤2，满则拒绝购买/开包）
  consumableSeq   int   下一个实例 uid
  lastConsumable  str   上一张真正生效的消耗品 id（愚者复制用；愚者自身不覆盖）
  shopConsumable  str   本店 1 张消耗品 id（seed 派生；买走置 ""）
  pendingPack     [item...]  已购未选的补充包内容（item = {"cid"} 或 {"card"}；
                 open_pack 选 1/2 张，其余弃掉；待选期间不许 next/cashout 离店；
                 本店货架包位统一在 shopPacks，见「Pack 补充包」段）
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

P7-4 牌面增强 / 版本 / 蜡封（数据驱动；定义在 data/rogue_enhancements.json，
服务端开局整包传入 new_session(ecfg=…)，引擎只认 effect 词表与 param 键）：
  牌结构 {cid,r,s,enh?,seal?,ed?}，cid 不随牌面改变；基础牌为原始 r:s，副本 x:N
  edefs      {enhancements:{}, editions:{}, seals:{}}  开局定格快照（旧会话
             无此字段回落引擎内建 ENH_DEFAULTS，数值与数据文件一致）
  cardMods   {cid: {r?,s?,enh?,seal?,ed?,removed?,removed_n?}} 单张牌的持久改造
             每关重洗后由 _new_deck 重新贴上；removed=true/removed_n=1 只移除该张
  cardIds    物理身份迁移标志；旧 r:s 共享强化与 removed_n 首次载入按副本展开
  lastHandType str  本关最终出牌的牌型（蓝封关底生成星球用；每关推进不清，
             蓝封只在关底读）
  consUseNo  int   已用消耗品次数（Wheel of Fortune 概率流锚点）
  shopEds    {jid: ed}  本店在售小丑的版本（seed + shopNo 派生）
effect 词表（增强）：chips{n} / mult{n} / xmult{n} / wild / glass{xmult,destroy} /
  steel{xmult} / stone{chips} / gold_held{money} / lucky{mult,mult_denom,money,
  money_denom}
effect 词表（版本）：chips{n} / mult{n} / xmult{n} / negative
effect 词表（蜡封）：seal_gold{money} / seal_red{times} / seal_blue / seal_purple
算分整合（§5 顺序不变，均在「该牌的一次触发」内）：
  面值筹码（石头牌无面值）→ 版本 chips/mult/xmult → 增强 chips/mult/xmult/
  lucky → 金封 +$（每次触发都算）→ 小丑槽 card_scored（左→右）→ 小丑 chance。
  红封在首轮后立即额外触发 1 次（与 Hanging Chad 同序，复跑含上述全部效果与
  card_scored；chance 不重掷）。玻璃破碎在整手算完后掷一次 1/4（只对计分牌）。
  持有段（joker 段之后）：钢铁牌逐张 ×1.5 倍率（向下取整），再跑 held_card 类。
  关底：黄金增强（仍在手）每张 +$3；蓝封逐张生成本关最终牌型星球（槽满则弃）。
  弃牌：紫封逐张生成随机塔罗（槽满则弃）。
  概率全部 seed 派生：lucky = rand(seed,'lucky',blindIndex,playCount,cardIdx,
  step,0|1)；玻璃 = rand(seed,'glass',blindIndex,playCount,cardIdx)；
  紫封 = rand(seed,'seal',blindIndex,discardsUsed,pos)；轮盘 =
  rand(seed,'wheel',consUseNo,0|1|2)；商店版本 = rand(seed,'shoped',shopNo,slot)。
  全整数：×1.5 一律 int(mult * 1.5)（向下取整），逐次乘。
  负片小丑：有效槽位 = 5 + 负片数量（effective_joker_slots），负片自身不占槽。
  石头牌：无点数无花色——不参与顺子/同花/对子组合，打出必计分 +param.chips。
  万能牌：参与同花与 suit 条件（视为任意花色），点数照常参与组合。

P7-5 幻灵（高风险高回报；同样定义在 data/rogue_consumables.json 的
spectrals 段，kind='spectral'，服务端整包传 ccfg，引擎只认 effect 词表）：
  destroy_random  param={count,money}：随机销毁手牌 count 张（seed 派生、不放回
                  抽取；每张 _remove_card_forever 永久移出牌组）并 +money；
                  仅盲注阶段，手牌为空拒绝（献祭）
  suit_random     全部手牌转成一种 seed 派生随机花色（石头牌跳过）；仅盲注（印记）
  copy_card       param={copies,max}：选 1 张手牌复制 copies 份追加到手牌尾部；
                  副本同时记入 extraCards，重洗后仍在本局牌组里（牌组 >52 合法）；
                  副本销毁按张数计，不连带同 r:s 的其它副本；仅盲注阶段、需选牌（隐生）
  hand_level_all  param={levels}：TYPE_KEYS 全 12 型（含秘密牌型）各升 levels 级，步长取各型
                  星球 param（无星球配置回落 +10/+1）；随时可用（黑洞）
  随机流锚点：rand(seed,'spectral',blindIndex,consUseNo,k)——consUseNo 是本次
  使用序号（成功使用才推进），同一局面可重放；Immolate 第 k 张 = 余下下标里
  取 rand % len，Sigil 取 rand % 4。
  补充包改为三类型随机（P7-5）：奥术包=塔罗 / 天界包=星球 / 幻灵包=幻灵
  （seed + shopNo 派生）；商店 $3 单张货架只出星球/塔罗，**幻灵只从幻灵包出**。
  PC（2026-11-17）补充包完整化为数据驱动框架（data/rogue_packs.json，5 类 ×
  3 尺寸 = 15 包，挂点全文见「Pack 补充包」实现段）：包位 2 个、尺寸
  Normal/Jumbo/Mega（cost $4/$6/$8、内容张数照 wiki 原表）、Mega 选 2、
  新增 Standard 包（扑克牌加入牌组）与 Buffoon 包（小丑直接进槽）、每局第
  一家店包位 0 必出小丑包（first_run，wiki 原文）。

P7-6 抽卡联动（服务端编排层做门槛与池计算，引擎只认会话里的池快照）：
  jokerPool  开局由 rogue.py 按「拥有贴纸 ∩ data/rogue_jokers.json sticker
             映射」计算后传入 new_session(pool=…)；_shop_pair 只从池内取。
  jokerSeen  每次 _shop_pair（进店/重掷）把上架过的 id 追加进来；候选先取
             「池内 - seen - 当前持有」，池耗尽回退「池内 - 当前持有」并允许
             重复（避免空货架）；seen 只增不减（卖出不回收）。
  joker_pool_left(sess,jcfg) = 池内既未见过也未持有的张数（state.poolLeft）。
  
P10b 扩展（2026-11-15 补卡 8 张，数值仍照 wiki 原表）：
  cond 增 `held_suits:0,2`（static 门：手中未打出的牌全部为指定花色之一；
           wild 算任意花色、stone 无花色不计 → Blackboard）；`contains` 增
           `suit:k`（hand_contains：打出的牌里至少一张该花色，wild 算任意 →
           Seeing Double）。
  retrigger 的 on 增 `card_match` + `cond`（每张计分匹配牌各额外触发 times 次，
           与小丑槽序/Chad 同序、chance 不重掷 → Hack rank_any:2,3,4,5）。
  flag 增 `pareidolia`（全局开关：所有非石头牌视为人头牌——face cond /
           face_first / Scary Face / Smiley Face / held face / Ride the Bus
           清零 / The Plant 削弱全部按「所有人头」；stone 无点数故不在此列）
           与 `double_odds`（全局开关：所有概率翻倍——chance / pack_chance /
           lucky / 玻璃破碎 / 命运之轮 / destroy 自毁 / 商店版本千分比；
           统一走 _odds(raw, num, den, double) 与 _odds_hit(...)，1/5→2/5）。
  新增 `hand_upgrade_chance:{denom:n}`（打出牌型后 1/n 概率把该牌型升 1 级，
           步长取该型星球卡 param / 旧 +10/+1；seed 派生、算分之后生效，本手
           不加分 → Space Joker）。
  `mod` 增 `hands`（每关出牌手数，可为负 → Troubadour hands:-1）。
  xgrowth.on 增 `planets_used`（本局用掉的星球张数，+bp 基点 ×n → Constellation）。

Voucher（2026-11-16，数据驱动；定义在 data/rogue_vouchers.json，服务端开局整包
传入 new_session(vcfg=…)，引擎只认 effect 词表与 param 键——词表全文见
「Voucher」实现段注释）：
  vdefs             {id:{name,desc,effect,param,cost,tier,up,req}}  信物池快照
                    （开局定格；旧存档无此字段 = 无 Voucher 系统，商店位恒空）
  vouchers          [id...]  已持有（买了就本局永久生效；无槽位、不可卖、
                    一局至多一张——持有即出池）
  vouchNo           int   商店实例序号（只在 _open_shop +1；付费重掷不换
                    Voucher，Balatro 同款）
  shopVoucher       str   本店在售 Voucher id（"" = 无）
  购买走 shop_action("buy", arg=vid)；升级版（tier=2）要求基础版（req）已持有；
  effect 不在引擎词表里的卡不上架（数据先行，补词表即亮）。
  挂点：effective_hands/hand_size/discards/joker_slots/_can_add_joker（mod）、
  effective_consumable_slots（mod.consumable_slots，购买/开包/造卡统一走它）、
  _payout 利息上限（interest_cap）、_open_shop 重掷起价（reroll_base）、
  _shop_pair 货架位数（shop_slots）、discounted_cost 全场折扣（shop_discount，
  含小丑/消耗品/补充包/Voucher 自身与卖价）、_shop_ed 版本频率（edition_rate）、
  _shop_consumable/_pick_pack_id 频率权重（kind_weight）、_pack_pool_for 内容池/
  首张钉牌（pack_mix/pack_planet_first）、boss_reroll_cost/can_reroll_boss
  （boss_reroll）、score_play 星球持有望倍（planet_held_xmult）。

Stake 赌注难度（S1，2026-11-17，数据驱动；定义在 data/rogue_stakes.json，服务端
开局整包传入 new_session(scfg=…, stake=id)，引擎只认 effect=stake_mods 与 param
词表——词表全文见「Stake 赌注难度」实现段注释）：
  stakeDefs         {id:{id,num,name,desc,effect,param,color}}  档位池快照
                    （开局定格；旧存档无此字段 = 白色档，全部挂点原样）
  stakeId           str  选中的档 id（"white" 起步；开局选定后本局不可换）
  求值（统一入口）：_stake_ladder 按 num 升序取「num ≤ 当前档」的全部定义
  （Balatro「Stakes stack」累积式），加算键求和（stake_sum）、乘算键相乘
  （stake_blind_scale）、覆盖键后者生效（blind_reward/interest_cap）、pct 取最大
  （shop_price_pct/stickers）。
  挂点：stake_blind_req 目标分（乘比，含 Boss hp_mult 之后的最终乘）→
  new_session/_advance_blind/reroll_boss/boss_null 四处；_payout 过关奖励
  （blind_reward 覆盖）与利息上限（interest_cap 取 min）；effective_hands/
  hand_size/discards/joker_slots/_can_add_joker（加算，与牌组/Voucher 同源）；
  reroll_base_cost（reroll_base）；discounted_cost 购入价加价（shop_price_pct，
  先加价后折扣；卖价 sell_value_for 不吃加价）；new_session 起始金（money_start）。
  小丑贴纸（挂在商店与槽位上）：_open_shop/重掷定格 shopStickers {jid:[stk..]}
  （_shop_stickers 逐类掷 rand%100<pct，Eternal/Perishable 互斥、Rental 叠加）；
  购买随卡进槽（slot["stk"]，perishable 另带 slot["pr"] 倒计时）；eternal 卖出
  与自毁双豁免、rental 买入钉 $1 + 关底每张 -$3、perishable 倒计时归零后
  _joker_perished 在全部小丑评估点挡效果（仍占槽/可卖可毁/负片扩容照旧）。

危机合约 CC（2026-11-17，数据驱动；定义在 data/rogue_cc.json，服务端开局整包
传入 new_session(kcfg=…, cc={debuffs,buffs,specialty})——引擎对具体条目零知识，
只认 kind 与 effect 词表；全文见「危机合约 CC」实现段注释）：
  ccDefs/ccDebuffs/ccBuffs/ccRisk/ccSpecialty  开局定格快照 + 选择 + 风险等级
                （「合约 Lv.X」的 X = ccRisk = sum(debuff.points)；旧会话无这些
                字段 = 没打合约，全部挂点原样零漂移）
  ccRerollFree  reroll_free buff 的剩余免费重掷次数（重掷时扣减，不推高价）
  ccLovePaid    博爱已发钱的牌型（hand_type_money 去重）
  求值（统一入口）：cc_sum(sess, effect, key) 加算家族（mod/money_start/
  interest_cap/shop_price_pct）、cc_flag/cc_defs_of_effect（开关与逐条读参）、
  cc_blind_reward（过关奖励绝对覆盖，晚于 Stake/挑战）、cc_hand_taxes（牌型税，
  score_play 分数级乘区）、cc_check（服务端 400 唯一口径：未知 id/超数量/透支/
  同轴反向/同类重复/requires_buff 依赖/专精牌型/start_joker 槽位/挑战局禁选）。
  挂点：effective_hands/hand_size/discards/joker_slots/_can_add_joker/
  effective_consumable_slots（mod 加算，与牌组/赌注/挑战/Voucher 同一条链）；
  new_session 起始金（money_start）与 _cc_start_inject（专精 +levels 级 →
  start_joker 随机小丑）；interest_cap_of（interest_cap 加算，晚于 min 覆盖）；
  discounted_cost（shop_price_pct 加价）；stake_blind_req（boss_scale，仅
  blindNo==2）；_payout（blind_reward 覆盖）；score_play（hand_type_mult 牌型税）；
  play_hand（hand_type_money 博爱首打给钱）；shop_action reroll（reroll_free）。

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
           discarded_face_ge:N（round_end 门，单次弃牌动作内）|
           boss_blind（P9 static 门：当前盲注是 Boss 关）|
           four_suits（P9：打出的牌含 ♠♥♣♦ 四种花色；wild 算任意、stone
           无花色不计）| enh:<id>（P10a：牌面增强 id 匹配，如 enh:gold）|
           held_suits:0,2（P10b static 门：手中剩余牌全部为指定花色之一；
           wild 算任意、stone 无花色不计）
  ops      [["chips",n]|["mult",n]|["xmult",n]|["money",n], ...]
           —— P8：xmult 的 n 可为小数（Baron ×1.5）；换算成基点数（n×100）
           后按分数级/整数级归类：100 的整数倍进 st["mult"]（×2/×3），
           其余累积进 st["score_bp"]（×1.25/×1.5/×1.75…）
  xgrowth  乘区成长（P8）：{on:"glass_broken"|"joker_sold"|"lucky_triggers"|
           "planets_used", bp:n}——按会话累计计数 n 把当前倍率乘 (100+bp*n)
           基点；n=0 时 ×1 不发事件（Constellation：planets_used bp:10 = ×0.1/张）
  four_fingers true（P8 Four Fingers）：同花/顺子/同花顺可用 4 张成立；
           4 张同花顺仍判同花顺；5 张判定不变
  smeared  true（P9 Smeared Joker）：同花判定把 ♥♦ 并为一组、♠♣ 并为一组
           （hand_type 扩展；花色类小丑/词条触发不随之改变）
  shortcut true（P9 Shortcut）：顺子可跳点（相邻点数差 1~2，5 张仍需 5 张，
           A 高低语义照旧；与 four_fingers 同场时 4 张跳点顺子也成立）
  retrigger_held n（P8 Mime）：手中牌效果额外触发 n 次（Steel/held_card/
           held_lowest_mult/关底黄金增强/蓝封都吃；多张 Mime 累加）
  growth   数组，每项 {on:"hand_played"|"hand_contains"|"discard"|
           "round_end", cond?, op:["chips"|"mult",n], reset_on?:"face_scored"}
           —— 同一小丑的各 item 独立计数（g 数组逐项），同 id 两张实例独立；
           on 事件发生且 cond 通过时该项 g += op[1]（op 可负）；增长发生在
           计分之后（下一手/下一关才吃到）；reset_on:"face_scored" = 本手
           计分含人头牌时该项清零且当手不贡献（Ride the Bus）。贡献 =
           Σg（kind 取首项 op[0]），红队 pin：贡献 clamp ≥ 0（即 static
           ops 同 kind 之和 + Σg ≥ 0，Ice Cream/Popcorn 衰到 0 为止），
           归零占槽不消失；popcorn 衰减从买入后的下一个关底起算。
  mod      {hand_size?:n, discards?:n, hands?:n}（hands 可为负 → Troubadour）
  chance   {denom:n, money:n?, on:"card_scored"|"held", cond?, make?}（无需 trigger）
           —— on:"card_scored" 每张计分匹配牌掷一次（复跑不重掷）；
              on:"held" 关底一次：cashout 时对当时手中每张匹配牌掷一次
              （红队 pin：不做每手）。P10a：make:"tarot" = 命中时生成一张随机
              塔罗进消耗品槽（槽满不生成）；money 仍可同时给（8 Ball）。
              P10b：denom 是分母，命中口径 num/denom（原始 num=1）；
              Oops! All 6s（double_odds）在场时 num ×2（1/5→2/5）。
  hand_upgrade_chance {denom:n}（P10b Space Joker）：本手算完后 1/n 概率把
           打出的牌型升 1 级（步长取该型星球卡 param / 旧 +10/+1；本手不加分）
  pareidolia true（P10b Pareidolia）：全局开关，所有非石头牌视为人头牌
  double_odds true（P10b Oops! All 6s）：全局开关，所有概率翻倍
  held_cond cond（P10a Superposition）：hand_contains 触发时，手中剩余牌必须
           至少一张满足该条件才生效（A 持在手里才造塔罗）
  make     "tarot"（P10a）：hand_contains 类触发命中后生成一张随机塔罗
  pack_chance {denom:n, make:"tarot"}（P10a Hallucination）：open_pack 时每张
           该小丑掷一次，命中生成一张塔罗（槽满不生成；选牌与跳过都算开包）
  blind_start {tarot?:n, jokers?:n, rarity?:"common"|"uncommon"|"rare"}
           （P10a）：新盲注开始（new_session/_advance_blind）时造卡——
           tarot=n 生成 n 张塔罗；jokers=n 从该稀有度池随机造 n 张小丑
           （槽满即停；已拥有/本局池过滤，造出的卡记入 jokerSeen 无放回）
  rarity   "common"|"uncommon"|"rare"（P10a，仅 Riff-Raff 造卡选池用）
  target   {kind:"hand_type"|"rank", money:n, per?:"discarded"}（每关 seed 换）
  random   {op:"mult", lo:n, hi:n}（每手由 seed 派生，闭区间，Misprint）
  score_all true（Splash）
  free_rerolls n（Chaos the Clown，每店 n 次，不推高 rerollCost）
  destroy  {denom:n, when:"round_end"}（1/denom 自毁，Gros Michel）
  retrigger {on:"first_scored"|"face_scored"|"card_match", cond?, times:n}
           （Hanging Chad / P10b Hack）——归出牌段：first_scored/face_scored
           按定位牌结算完立即同序复跑 n 次；card_match 按 cond 逐张匹配复跑
           （rank_any:2,3,4,5 = Hack）；含其 card_scored 小丑（face_first 照常
           匹配），chance 不重掷
  held_lowest_mult n（Raised Fist：手中最小点数 r ×n 计入倍率，A=14→+28，
           同点取最左）
  key      scaler 取值键：hands_left|discards_left|money|joker_count（含自身）|
           deck_left|hand_type_plays（本局当前牌型已打次数，Supernova）|
           rerolls（P8 本局累计商店重掷次数，Flash Card）|
           cards_removed（P9 已永久销毁的牌张数，Erosion）|
           packs_skipped（P10a 本局跳过补充包次数，Red Card）|
           tarots_used（P10a 本局使用塔罗次数，Fortune Teller）
  div      scaler 步长（Blue Joker div:2 → 每 2 张计一次）
  per      round_end money 按剩余弃牌数计（Delayed Gratification per:"discards"）
           或按全牌组现存 9 的张数计（P9 Cloud 9 per:"nines"）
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
    "five_of_a_kind": (120, 12),
    "flush_house":    (140, 14),
    "flush_five":     (160, 16),
}
TYPE_KEYS = ("high_card", "pair", "two_pair", "trips", "straight", "flush",
             "full_house", "quads", "straight_flush",
             "five_of_a_kind", "flush_house", "flush_five")
# 随机目标/标签只取基础 9 型：秘密牌型（五条/同花五条/同花葫芦）不该在前期
# 变成 To Do List / 轨道标签的必做目标；黑店/黑洞/等级表仍覆盖全部 12 型。
BASE_TYPE_KEYS = TYPE_KEYS[:9]

# B8 主局结构（2026-11-17）：Ante 1~8 = Balatro 真实表逐章照抄（小盲=1× 基数、
# 大盲=1.5×、Boss=2× 已烘进行值）；Ante 8 的 Boss 关打「终局 Boss」（数据
# showdown=true 的 5 个）；无尽层 Ante 9 起、之后每 8 个 Ante（16/24/32…）
# 再来一个终局 Boss。
# v4（2026-11-18 ROGUE-CC-V4 §8 拍板）：无尽层 Ante 9+ 弃用本站旧 ×2.5/章
# 口径，改用原版 Balatro 无尽公式（balatrowiki Blinds 页；2.5× 旧口径废弃）：
#   n = ante-8；f = 1.6 + (0.75·n)^(1+0.2·n)
#   小盲基数 = 保留 2 位有效数字(50000 × f^n)，大盲 = round2sig(1.5×小盲)，
#   Boss = round2sig(2×小盲)（默认 2×；boss_x 覆盖语义不变）。全部结果再乘
#   BLIND_MULT，与主局同一标定。Ante 1~8 完全不动。
_BASE_BLINDS = ((300, 450, 600), (800, 1200, 1600), (2000, 3000, 4000),
                (5000, 7500, 10000), (11000, 16500, 22000),
                (20000, 30000, 40000), (35000, 52500, 70000),
                (50000, 75000, 100000))
MAIN_ANTES = 8                # 主局章数（Ante 8 的 Boss = 终局 Boss）
SHOWDOWN_EVERY = 8            # 无尽层每 8 个 Ante 一个终局 Boss
# 无尽曲线封顶（Ante 39 起 50000·f^n 超出 double 上限，wiki：overflow to
# naneinf；原版就此止步。本站不造 NaN，封顶 10**300 继续可玩、数值可控）。
_ENDLESS_REQ_CAP = 10 ** 300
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
# Boss 重骰（2026-11-16 「决策权还给玩家」批）：把「碰到必死词条」从运气问题
# 变成花钱决策——价格按本 Ante 已用次数递增，每 Ante 限 2 次，重骰是盲掷
# （掷完立刻显示新词条，不满意可以再花一次）。不动任何计分数值。
REROLL_BOSS_BASE = 15
REROLL_BOSS_STEP = 10
REROLL_BOSS_MAX = 2
SELL_DIV = 2               # 卖价 = 买入价 ÷ 2（向下取整，最低 $1）              # 每次 +$1
UPGRADE_BASE = 6             # 升级牌型 $6 起
UPGRADE_STEP = 2             # 每级 +$2
UPGRADE_CHIPS = 10           # 每级 +10 筹码
UPGRADE_MULT = 1             # 每级 +1 倍率
MAX_JOKERS = 5
# J1 稀有度权重（2026-11-17）：商店/小丑包/造卡按 Balatro 原版口径两级抽取——
# 先按稀有度权重掷档（Common 70 / Uncommon 25 / Rare 5 / Legendary 0），再在
# 该档内按卡级 weight（缺省 1）加权。Legendary 默认 0 = 不可随机出（只从
# The Soul 幻灵指定稀有度生成）。权重可在 data/rogue_jokers.json 的
# meta.rarityWeights 覆盖；旧数据/旧会话缺字段 = 本默认值（零迁移）。
DEFAULT_RARITY_WEIGHTS = {"common": 70, "uncommon": 25, "rare": 5,
                          "legendary": 0}
MAX_CONSUMABLES = 2          # P7-3：消耗品槽 ×2（用户拍板默认 2）
CONSUMABLE_COST = 3          # 商店单张消耗品（星球/塔罗）定价
SPECTRAL_COST = 4             # 幻灵基础价（Balatro 同款；卖价 = 基础价÷2）
# 补充包价格/张数 PC 起数据驱动（data/rogue_packs.json cost/size 字段）；
# 内建兜底见 PACK_DEF_FALLBACK。
# 牌组选择（D1 2026-11-15 六套 → D2 2026-11-17 全量）：normal + Balatro 15 套
# 定义在 data/rogue_decks.json，引擎只认 effect=deck_stats、param 数值键与
# 可选字段 start_vouchers/start_consumables/start_tags/boss_tag/build/
# no_interest/round_end_hand_money/round_end_discard_money/plasma/
# shop_spectral/blind_scale；普通牌组是旧会话/未选牌组的兜底。
DEFAULT_DECK = {"id": "normal", "name": "普通牌组",
                "desc": "标准 52 张，无额外效果", "effect": "deck_stats",
                "param": {}, "color": "#8B998F"}


def deck_param(sess, key, default=0):
    """当前牌组的数值修正（hands/discards/hand_size/joker_slots/money_start/
    consumable_slots）。旧会话无 deckDef = 普通牌组 = 全 0。"""
    d = sess.get("deckDef")
    if not isinstance(d, dict):
        return default
    try:
        return int((d.get("param") or {}).get(key, default))
    except (TypeError, ValueError):
        return default


def deck_field(sess, key, default=None):
    """当前牌组的可选字段（D2 词表：start_vouchers/start_consumables/
    start_tags/boss_tag/build/plasma/shop_spectral/blind_scale/
    round_end_hand_money/round_end_discard_money）。旧会话 = 缺省。"""
    d = sess.get("deckDef")
    if not isinstance(d, dict):
        return default
    return d.get(key, default)


def deck_flag(sess, key):
    """牌组布尔开关（no_interest/plasma/shop_spectral）。"""
    return bool(deck_field(sess, key, False))


def deck_int(sess, key, default=0):
    try:
        return int(deck_field(sess, key, default))
    except (TypeError, ValueError):
        return default


def deck_info(sess):
    """下发/展示用牌组快照；旧会话没有 deckDef 时回普通牌组。"""
    d = sess.get("deckDef")
    if not isinstance(d, dict):
        return dict(DEFAULT_DECK)
    out = dict(DEFAULT_DECK)
    out.update(d)
    out["param"] = dict(d.get("param") or {})
    return out


def _deck_build_kind(sess):
    """牌堆构成改造（D2）：normal / abandoned / checkered / erratic。
    词表外/旧会话 = normal（零漂移）。"""
    b = str(deck_field(sess, "build", "normal") or "normal")
    return b if b in ("abandoned", "checkered", "erratic") else "normal"


def base_cards(sess):
    """本局基础物理牌（cid 稳定）：普通/废弃沿用 r:s 身份，棋盘/混沌用 bN
    身份（允许同面多张）。混沌牌面由 seed 派生，跨关稳定。
    C2：挑战可给整副牌打增强/蜡封（Medusa 人头全石头 / Double or Nothing
    全员红封 / Fragile 全员玻璃）——每次重建都重新贴，玩家后来改过的牌面由
    cardMods 覆盖（与既有持久化口径一致）。"""
    kind = _deck_build_kind(sess)
    if kind == "abandoned":
        ranks = [r for r in range(2, 15) if r not in (11, 12, 13)]
        cards = [{"r": r, "s": s, "cid": "%d:%d" % (r, s)}
                 for s in range(4) for r in ranks]
    elif kind == "checkered":
        cards = []
        n = 0
        for s in (0, 1):
            for r in range(2, 15):
                for _ in range(2):
                    cards.append({"r": r, "s": s, "cid": "b%d" % n})
                    n += 1
    elif kind == "erratic":
        cards = []
        seed = int(sess.get("seed") or 0)
        for i in range(52):
            cards.append({"r": 2 + rand(seed, "erratic", i, 0) % 13,
                          "s": rand(seed, "erratic", i, 1) % 4,
                          "cid": "b%d" % i})
    else:
        cards = [{"r": r, "s": s, "cid": "%d:%d" % (r, s)}
                 for s in range(4) for r in range(2, 15)]
    crules = challenge_rules(sess)
    # v4 deck_ranks：牌堆构成按点数改造（15 Minute City / Mad World）。remove
    # = 整点数移除（每花色都删）；dup = 每花色补 1 张副本，副本用独立物理身份
    # cid "d:r:s"（同面可分别销毁/改造，cardMods 按 cid 落账、跨关稳定）。
    # 必须在 enh/seal 贴面前应用——副本与本体吃同一套挑战增强/蜡封。
    dr = crules.get("deck_ranks")
    if isinstance(dr, dict):
        rm = {int(x) for x in (dr.get("remove") or [])
              if str(x).lstrip("-").isdigit()}
        dp = [int(x) for x in (dr.get("dup") or [])
              if str(x).lstrip("-").isdigit()]
        if rm:
            cards = [c for c in cards if int(c["r"]) not in rm]
        if dp:
            cards = cards + [{"r": r, "s": s, "cid": "d:%d:%d" % (r, s)}
                             for s in range(4) for r in dp]
    enh = str(crules.get("card_enh") or "")
    seal = str(crules.get("card_seal") or "")
    enh_face = str(crules.get("card_enh_face") or "")
    if enh or seal or enh_face:
        for c in cards:
            if enh:
                c["enh"] = enh
            if enh_face and 11 <= int(c["r"]) <= 13:
                c["enh"] = enh_face
            if seal:
                c["seal"] = seal
    return cards


# ---------- Voucher（数据驱动；定义在 data/rogue_vouchers.json，服务端开局
# 整包传入 new_session(vcfg=…)——引擎对具体 Voucher 名零知识，只认 effect 词表） ----------
#
# Voucher = 本局永久信物：买了就一直在（无槽位、不可卖、一局至多一张，买了即
# 出池）。商店每家店固定 1 个 Voucher 位；vouchNo 只在开店时 +1——付费重掷
# 不换 Voucher（Balatro 同款）。升级版（tier=2）要求基础版（req）已持有才上架。
#
# effect 词表（引擎全部认得的具体语义就这些；数据里出现词表外的 effect 时该卡
# **不上架**——「数据先行，引擎补词表即亮」，超纲卡不会白买）：
#   mod                 param={hands?/discards?/hand_size?/joker_slots?/
#                         consumable_slots?:n}  数值修正（加算，可为负；
#                         Grabber/Wasteful/Paint Brush/Crystal Ball/Antimatter）
#   interest_cap        param={cap}   每关利息上限（取持有最大，Seed Money 10/
#                         Money Tree 20）
#   reroll_base         param={n}     商店重掷起价 REROLL_BASE+n（加算可负）
#   shop_slots          param={n}     商店小丑货架位 2+n（加算，Overstock）
#   shop_discount       param={pct}   全场折扣 pct%（取持有最大；作用于小丑/
#                         消耗品/补充包/Voucher 自身与卖价，Clearance Sale）
#   edition_rate        param={mult}  商店小丑版本（箔/全息/多彩/负片）出现
#                         频率 ×mult（取最大，Hone 2 / Glow Up 4）
#   kind_weight         param={kind, mult}  某类消耗品（tarot/planet/spectral）
#                         在 $3 货架与对应补充包类型的出现权重 ×mult（取最大，
#                         Tarot/Planet Merchant/Tycoon）
#   pack_mix            param={pack, add}   某类型补充包内容池并入 add 类
#                         （Omen Globe：奥术包并入幻灵）
#   pack_planet_first   param={pack}  该类型补充包第一张固定 = 本局最常打
#                         牌型的星球卡（Telescope）
#   planet_held_xmult   param={xmult} 消耗品槽里的星球卡给对应牌型每手
#                         ×xmult（Observatory 1.5；多张可叠，分数级乘区）
#   boss_reroll         param={cost?, extra?}  Boss 重骰价格钉到 cost（取更低）
#                         / 本 Ante 重骰次数上限 +extra（Director's Cut/Retcon）
#   pack_cost / pack_size / pack_slots  param={n}   补充包价格 +n / 内容张数 +n /
#                         商店包位数 +n（加算；PC 起按包定义 cost/size 为基座，
#                         当前 32 张正式表无此需求，留引擎位）
#   none                Blank：什么都不做（Balatro 原版玩笑卡）
# 加算 vs 取最大：mod/reroll_base/shop_slots/pack_cost/pack_size/pack_slots 是
# **加算**（基础+升级同持逐张累加）；interest_cap/shop_discount/edition_rate/
# kind_weight 是**取最大**（升级版覆盖基础版，与 Balatro「升级版效果替换」口径一致）。

VOUCHER_BASE_COST = 10       # Balatro 1.0.0h 起：基础与升级 Voucher 都是 $10

_VOUCH_EFFECTS = ("mod", "interest_cap", "reroll_base", "shop_slots",
                  "shop_discount", "edition_rate", "kind_weight", "pack_mix",
                  "pack_planet_first", "planet_held_xmult", "boss_reroll",
                  "pack_cost", "pack_size", "pack_slots", "none")


def voucher_defs(vcfg):
    """data/rogue_vouchers.json 的 {id: def} 整包 → 会话快照 {id: def}。
    坏行忽略（同 tag_defs/consumable_defs 纪律）；池空 = 商店无 Voucher 位、
    其余玩法不受影响。快照只留引擎/展示所需字段，note 等纯注释不进会话。"""
    out = {}
    for d in (vcfg or {}).values():
        if isinstance(d, dict) and d.get("id") and d.get("effect"):
            try:
                cost = max(1, int(d.get("cost") or VOUCHER_BASE_COST))
            except (TypeError, ValueError):
                cost = VOUCHER_BASE_COST
            try:
                tier = max(1, int(d.get("tier") or 1))
            except (TypeError, ValueError):
                tier = 1
            out[str(d["id"])] = {
                "id": str(d["id"]),
                "name": str(d.get("name") or d["id"]),
                "desc": str(d.get("desc") or ""),
                "effect": str(d["effect"]),
                "param": dict(d.get("param") or {}),
                "cost": cost,
                "tier": tier,
                "up": str(d.get("up") or ""),
                "req": str(d.get("req") or ""),
            }
    return out


def _vdefs(sess):
    d = sess.get("vdefs")
    return d if isinstance(d, dict) else {}


def _vouchers(sess):
    v = sess.get("vouchers")
    return v if isinstance(v, list) else []


def voucher_sum(sess, effect, key):
    """加算家族：已持有 Voucher 的 param[key] 求和（mod/reroll_base/shop_slots/
    pack_cost/pack_size/boss_reroll.extra）。旧会话无字段 = 全 0（零漂移）。"""
    n = 0
    for vid in _vouchers(sess):
        d = _vdefs(sess).get(vid) or {}
        if d.get("effect") != effect:
            continue
        try:
            n += int((d.get("param") or {}).get(key, 0))
        except (TypeError, ValueError):
            pass
    return n


def voucher_best(sess, effect, key, default=0):
    """取最大家族：升级版覆盖基础版的旋钮（interest_cap/shop_discount/
    edition_rate）。无命中返回 default。"""
    best = None
    for vid in _vouchers(sess):
        d = _vdefs(sess).get(vid) or {}
        if d.get("effect") != effect:
            continue
        try:
            v = int((d.get("param") or {}).get(key, default))
        except (TypeError, ValueError):
            continue
        if best is None or v > best:
            best = v
    return default if best is None else best


def voucher_x(sess, effect, key, default):
    """浮点参数取值（分数倍率 xmult=1.5 这类）：持有该 effect 的卡里取最大；
    无命中返回 default。与 voucher_best 的区别只是不做 int 归整。"""
    best = None
    for vid in _vouchers(sess):
        d = _vdefs(sess).get(vid) or {}
        if d.get("effect") != effect:
            continue
        try:
            v = float((d.get("param") or {}).get(key, default))
        except (TypeError, ValueError):
            continue
        if best is None or v > best:
            best = v
    return default if best is None else best


def _discount_pct(sess):
    return max(0, voucher_best(sess, "shop_discount", "pct", 0))


def discounted_cost(sess, cost):
    """商店购入价统一口径：Stake 加价（shop_price_pct，先加价）→ Clearance
    Sale / Liquidation 打 (100-pct)% 折（整数向下取整、最低 $1；wiki 口径：
    折扣「描述没写但同样作用于 Voucher 本身」）。作用于小丑/消耗品/补充包/
    Voucher 自身；卖价方向走 sell_value_for（不吃加价）。无赌注无折扣 = 原价，
    旧会话零漂移。CC 的 shop_price_pct 与 Stake 加算后同乘一次；CC2 起合约
    侧可为负（「商店折扣」buff），负值 = 打折、结果夹 ≥$1（正负共用一条
    公式：cost×(100+pct)//100）。"""
    cost = max(0, int(cost or 0))
    # C2 Inflation：每次购买后永久涨价的累计额（priceStep，只有花钱买商品
    # 才涨；重掷不涨——wiki 原文）。先加价，再吃百分比折扣/加价。
    cost += max(0, int(sess.get("priceStep") or 0))
    pct = stake_price_pct(sess) + cc_sum(sess, "shop_price_pct", "pct")
    if pct > 0 and cost > 0:
        cost = cost * (100 + pct) // 100
    elif pct < 0 and cost > 0:
        cost = max(1, cost * (100 + pct) // 100)
    dpct = _discount_pct(sess)
    if dpct <= 0 or cost <= 0:
        return cost
    return max(1, cost * (100 - dpct) // 100)


def _bump_price_step(sess):
    """C2 Inflation：成功买下一件商品后累加挑战 price_step（缺省 0 = 零漂移）。"""
    step = challenge_sum(sess, "price_step")
    if step:
        sess["priceStep"] = max(0, int(sess.get("priceStep") or 0) + step)


def voucher_cost(sess, vid):
    """一个 Voucher 的现价（基础价 × 全场折扣）。"""
    d = _vdefs(sess).get(vid) or {}
    return discounted_cost(sess, int(d.get("cost") or VOUCHER_BASE_COST))


def interest_cap_of(sess):
    """每关利息上限：Seed Money $10 / Money Tree $20（取持有最大）；Stake 的
    interest_cap 是绝对覆盖，与 Voucher 取 min（赌注压过信物，Balatro 同款——
    高难度下没有「买信物找回利息」的口子）；挑战 rules.interest_cap 同语义再
    取一次 min（The Omelette 类「无利息」挑战用）；CC interest_cap 是加算 buff
    （晚于覆盖层生效）。无赌注无挑战无合约 = 旧口径逐位一致。"""
    cap = max(INTEREST_CAP, voucher_best(sess, "interest_cap", "cap", 0))
    s = stake_interest_cap(sess)
    if s is not None:
        cap = min(cap, s)
    c = challenge_interest_cap(sess)
    if c is not None:
        cap = min(cap, c)
    cap += cc_sum(sess, "interest_cap", "n")
    return max(0, cap)


def reroll_base_cost(sess):
    """商店重掷起价：Reroll Surplus -$2 / Reroll Glut 再 -$2（加算）+ Stake
    reroll_base 加算 + 挑战 rules 加算 + CC reroll_price 加算（CC2：重掷价
    +$2 / -$1，可负），夹 ≥0。CC 命中在开店定格（_open_shop）与重掷步进
    之外——只改起价，每次重掷仍 +REROLL_STEP。"""
    return max(0, REROLL_BASE + voucher_sum(sess, "reroll_base", "n")
               + stake_sum(sess, "reroll_base")
               + challenge_sum(sess, "reroll_base")
               + cc_sum(sess, "reroll_price", "n"))


def shop_joker_slots(sess):
    """商店小丑货架位：基础 2 + Overstock 家族加算。"""
    return max(1, 2 + voucher_sum(sess, "shop_slots", "n"))


def pack_cost_of(sess, pdef=None):
    """补充包价格：包定义 cost + Voucher pack_cost 加算（32 张正式表没有这张卡，
    引擎位留给后续 JSON）。pdef 缺省按 $4 兜底（旧调用口径）。"""
    base = PACK_FALLBACK_COST
    if isinstance(pdef, dict):
        try:
            base = int(pdef.get("cost") or PACK_FALLBACK_COST)
        except (TypeError, ValueError):
            base = PACK_FALLBACK_COST
    return max(1, base + voucher_sum(sess, "pack_cost", "n"))


def pack_size_of(sess, pdef=None):
    """补充包内容张数：包定义 size + Voucher pack_size 加算（同上，引擎位）。"""
    base = PACK_FALLBACK_SIZE
    if isinstance(pdef, dict):
        try:
            base = int(pdef.get("size") or PACK_FALLBACK_SIZE)
        except (TypeError, ValueError):
            base = PACK_FALLBACK_SIZE
    return max(1, base + voucher_sum(sess, "pack_size", "n"))


def pack_slots_of(sess):
    """商店补充包位：基础 2（Balatro 同款）+ Voucher pack_slots 加算（引擎位）。"""
    return max(1, PACK_SLOTS + voucher_sum(sess, "pack_slots", "n"))


def effective_consumable_slots(sess):
    """消耗品槽：基础 2 + 牌组修正（星云 -1）+ Crystal Ball 加算（容量修正
    单一口径：购买/开包/造卡全部走这里，前端只读 state.consCap 显示）
    + CC mod（「多一格」合约 +1）。"""
    return max(1, MAX_CONSUMABLES + deck_param(sess, "consumable_slots")
               + voucher_sum(sess, "mod", "consumable_slots")
               + cc_sum(sess, "mod", "consumable_slots"))


def _kind_weight(sess, kind):
    """Merchant/Tycoon 家族：某类消耗品的出现权重（$3 货架与对应补充包类型
    同吃；升级版覆盖基础版 → 取最大）。无卡 = 1。"""
    w = 1
    for vid in _vouchers(sess):
        d = _vdefs(sess).get(vid) or {}
        if d.get("effect") != "kind_weight":
            continue
        if str((d.get("param") or {}).get("kind") or "") != str(kind or ""):
            continue
        try:
            w = max(w, int((d.get("param") or {}).get("mult", 1)))
        except (TypeError, ValueError):
            pass
    return max(1, w)


def _most_played_type(sess):
    """本局已打过次数最多的牌型（平局取 TYPE_KEYS 靠前；一次没打 = 高牌）。
    Telescope 的「最常打牌型的星球」数据源。"""
    counts = sess.get("handTypeCounts") or {}
    best_t, best_n = TYPE_KEYS[0], -1
    for t in TYPE_KEYS:
        try:
            n = int(counts.get(t) or 0)
        except (TypeError, ValueError):
            n = 0
        if n > best_n:
            best_t, best_n = t, n
    return best_t


def _eligible_vouchers(sess):
    """当前可上架的 Voucher：未持有 + 升级版要求基础版已持有 + effect 在引擎
    词表内（数据先行：引擎没实现的 effect 不上架，后续补词表即亮）+ C1 挑战
    ban_vouchers 过滤（Blast Off 类「某信物永久下架」）。"""
    vdefs = _vdefs(sess)
    owned = set(_vouchers(sess))
    banned = _challenge_banned(sess, "ban_vouchers")
    out = []
    for vid in sorted(vdefs):
        d = vdefs[vid]
        if vid in owned or d.get("effect") not in _VOUCH_EFFECTS:
            continue
        if vid in banned:
            continue
        req = str(d.get("req") or "")
        if req and req not in owned:
            continue
        out.append(vid)
    return out


def _pick_voucher(sess):
    """seed + vouchNo 派生取 1 个上架 Voucher（等概率；没买过的之后还会再出，
    Balatro 同款）。池空返回 ""。"""
    pool = _eligible_vouchers(sess)
    if not pool:
        return ""
    return pool[rand(sess["seed"], "vouch", int(sess.get("vouchNo") or 1), 0)
                % len(pool)]


def sell_value_for(sess, jdef, jk=None):
    """小丑卖价（考虑 Liquidation 全场折扣；**不吃赌注加价**——卖价跟原价折算走，
    S1 stake_price_pct 只作用于购入方向）：折后价 ÷2 向下取整、最低 $1。
    J2：实例卖价加成 `jk["sv"]`（Egg 每关 +$3 / Gift Card 给其他小丑 +$1）先
    加到原价再折算。无折扣无加成时与 sell_value() 逐位一致（旧会话零漂移）。"""
    cost = max(0, int((jdef or {}).get("cost") or 0))
    if isinstance(jk, dict):
        try:
            cost += max(0, int(jk.get("sv") or 0))
        except (TypeError, ValueError):
            pass
    # C2 Inflation：涨价同时抬高持有小丑的卖价（wiki 原表）；普通局为 0。
    cost += max(0, int(sess.get("priceStep") or 0))
    dpct = _discount_pct(sess)
    if dpct > 0 and cost > 0:
        cost = max(1, cost * (100 - dpct) // 100)
    return max(1, cost // SELL_DIV)

# ---------- Stake 赌注难度（数据驱动；定义在 data/rogue_stakes.json，服务端
# 开局整包传入 new_session(scfg=…, stake=id)——引擎对具体档名零知识，只认
# effect=stake_mods 与 param 词表） ----------
#
# Stake = 开局选定、本局固定（不可换）的累积式难度：选第 N 档 = num≤N 的全部
# 档位修饰符一起生效（Balatro 同款「Stakes stack」）。每档数据只写自己的增量，
# 求值时按 num 升序走阶梯：加算键求和、乘算键相乘、覆盖键后者生效、pct 取最大。
# 阶梯空（旧会话无 stakeDefs / 未传 scfg）= 全部挂点原样 = 零漂移。
#
# param 词表（引擎全部认得的具体语义就这些；词表外键忽略——数据先行，补词表即亮）：
#   blind_reward    {small?:n, big?:n, boss?:n}  过关奖励绝对覆盖（键序对应
#                   blindNo 0/1/2；阶梯序后面给值的档覆盖前面）——Red: small=0
#   blind_scale     {"<ante>":[num,den]}  目标分乘比（按 Ante 乘算、阶梯累积
#                   相乘；ante>8 沿用 8）——Green/Purple 曲线加压
#   discards / hands / hand_size / joker_slots / money_start   加算数值（可负）
#   reroll_base     n   商店重掷起价加算（可负）
#   shop_price_pct  n   商店购入价加价 %（取最大；先加价后吃 Voucher 折扣；
#                       作用于小丑/消耗品/补充包/Voucher 自身，卖价不吃）
#   interest_cap    n   每关利息上限绝对覆盖（与 Voucher 取 min；阶梯序最后
#                       给值的档生效）
#   stickers        {eternal|perishable|rental: {pct:n, rounds?:n}}  商店小丑
#                   贴纸出现率 %（取最大）与参数（perishable 的 rounds=倒计时
#                   起值，缺省 5）
#
# 小丑贴纸（S1 挂点；数值照 balatrowiki.org 原表）：
#   eternal     永恒：不能卖出、不能被销毁（Cavendish 类自毁一并豁免）——Black 30%
#   perishable  易逝：倒计时 pr 每关结束 -1，归零后效果永久失效（仍占槽、仍算
#               持有、可卖可毁；负片扩容例外照旧）——Orange 30%，rounds=5
#   rental      租借：买入价钉 $1，持有期间每关结束 -$3（先扣租费再算利息，
#               与 Balatro「关底结账」同序）——Gold 30%
#   掷骰规则：引擎词表内（STICKER_ORDER）且当前阶梯给了出现率的贴纸，对每张
#   商店小丑逐类掷 rand%100<pct；Eternal 与 Perishable 互斥（Balatro 同款），
#   Rental 可与任意叠加。会话字段：shopStickers {jid:[stk..]}（本店定格）；
#   购买后贴纸随卡进槽（slot["stk"]，perishable 另带 slot["pr"] 倒计时）。

DEFAULT_STAKE = {"id": "white", "num": 0, "name": "白色赌注",
                 "desc": "标准难度，没有任何额外限制", "effect": "stake_mods",
                 "param": {}, "color": "#EDE7D8"}

STICKER_ORDER = ("eternal", "perishable", "rental")   # 掷骰顺序固定，锚点稳定
RENTAL_COST = 1              # 租借贴纸买入价（wiki：价格钉 $1）
RENTAL_FEE = 3               # 租借贴纸每关结束扣 $3（wiki：Lose $3 at end of round）
PERISH_ROUNDS = 5            # 易逝倒计时缺省（wiki：Debuffed after 5 Rounds）

_STAKE_BLIND_KEYS = ("small", "big", "boss")


def boss_defs(bcfg):
    """data/rogue_bosses.json 的 {id: def} 整包 → 会话快照 {id: def}（B8 起接手
    此前内联在 new_session 里的归一化）。坏行忽略（无 id / 无 effect）；
    快照字段 = name/effect/param/showdown——showdown 是终局 Boss 标记（Ante 8
    与无尽层每 8 章的 Boss 只从这个子池抽），param 里 min_ante/hp_mult/hands/
    reward/fd/suit 全部原样保留（引擎按词表读）。"""
    out = {}
    for d in (bcfg or {}).values():
        if not (isinstance(d, dict) and d.get("id") and d.get("effect")):
            continue
        out[str(d["id"])] = {
            "name": str(d.get("name") or d["id"]),
            "effect": str(d.get("effect")),
            "param": dict(d.get("param") or {}),
            "showdown": bool(d.get("showdown")),
        }
    return out


def _boss_bdef(sess, bid):
    """词条定义快照（无池/未知 id = {}）。"""
    d = (sess.get("bossDefs") or {}).get(str(bid or ""))
    return d if isinstance(d, dict) else {}


def _boss_min_ante(d):
    """词条最早出现 Ante（param.min_ante，坏值 = 0 即不限）。"""
    try:
        return int((d.get("param") or {}).get("min_ante", 0) or 0)
    except (TypeError, ValueError, AttributeError):
        return 0


def _boss_ok_for_ante(sess, bid):
    """词条是否适配当前 Ante 的池位（终局位只认 showdown 池 + min_ante）。
    旧会话迁移 / bossNext 消费时的合法性校验用。"""
    d = _boss_bdef(sess, bid)
    if not d.get("effect"):
        return False
    ante = int(sess.get("ante") or 1)
    return bool(d.get("showdown")) == is_showdown_ante(ante) \
        and ante >= _boss_min_ante(d)


def stake_defs(scfg):
    """data/rogue_stakes.json 的 {id: def} 整包 → 会话快照 {id: def}。
    坏行忽略（同 voucher_defs/tag_defs 纪律）；只收 effect=stake_mods 的档
    （词表外 effect = 休眠不上）。快照只留引擎/展示所需字段。"""
    out = {}
    for d in (scfg or {}).values():
        if not (isinstance(d, dict) and d.get("id")
                and d.get("effect") == "stake_mods"):
            continue
        try:
            num = max(0, int(d.get("num") or 0))
        except (TypeError, ValueError):
            num = 0
        out[str(d["id"])] = {
            "id": str(d["id"]),
            "num": num,
            "name": str(d.get("name") or d["id"]),
            "desc": str(d.get("desc") or ""),
            "effect": "stake_mods",
            "param": dict(d.get("param") or {}),
            "color": str(d.get("color") or DEFAULT_STAKE["color"]),
        }
    return out


def _sdefs(sess):
    d = sess.get("stakeDefs")
    return d if isinstance(d, dict) else {}


def stake_info(sess):
    """当前赌注的下发/展示快照（{id,num,name,desc,effect,param,color}）；
    旧会话无 stakeId = 白色赌注（零漂移兜底，同 deck_info 口径）。"""
    out = dict(DEFAULT_STAKE)
    out["param"] = dict(DEFAULT_STAKE.get("param") or {})
    d = _sdefs(sess).get(str(sess.get("stakeId") or ""))
    if isinstance(d, dict) and d.get("id"):
        out.update(d)
        out["param"] = dict(d.get("param") or {})
    return out


def stake_num(sess):
    return int(stake_info(sess).get("num") or 0)


def _stake_ladder(sess):
    """累积阶梯：num ≤ 当前赌注 num 的全部定义，按 num 升序（Balatro「Stakes
    stack」的求值载体）。旧会话无快照 / 白色赌注 = 空阶梯（或只含白档，白档
    param 为空，全部挂点原样）。"""
    cur = stake_num(sess)
    out = []
    for d in _sdefs(sess).values():
        try:
            if int(d.get("num") or 0) <= cur:
                out.append(d)
        except (TypeError, ValueError):
            pass
    out.sort(key=lambda d: int(d.get("num") or 0))
    return out


def stake_sum(sess, key):
    """加算家族：阶梯内 param[key] 求和（discards/hands/hand_size/joker_slots/
    money_start/reroll_base）。阶梯空 = 0（零漂移）。"""
    n = 0
    for d in _stake_ladder(sess):
        try:
            n += int((d.get("param") or {}).get(key, 0))
        except (TypeError, ValueError):
            pass
    return n


def blind_reward_of(sess, blind_no):
    """本关基础过关奖励（B8）：终局 Boss 数据 param.reward 覆盖常量（wiki：
    Showdown $8、普通 Boss $5）；静音键下 / 非 Boss 关 / 坏值回落 BLIND_REWARD。
    Stake/挑战的 blind_reward 覆盖在其后照旧生效（见 _payout）。"""
    if blind_no == 2:
        p = _boss_fx(sess).get("param") or {}
        try:
            v = int(p.get("reward") or 0)
        except (TypeError, ValueError):
            v = 0
        if v > 0:
            return v
    return BLIND_REWARD[blind_no] if 0 <= blind_no < len(BLIND_REWARD) else 0


def stake_blind_reward(sess, blind_no, base=None):
    """过关奖励：基础值（B8 起可由终局 Boss param.reward 给 $8）再走阶梯覆盖
    （blind_reward 键 small/big/boss 按 blindNo 0/1/2 对应；阶梯序后面给值的
    档覆盖前面）。红色赌注 small=0。"""
    val = base if base is not None else (
        BLIND_REWARD[blind_no] if 0 <= blind_no < len(BLIND_REWARD) else 0)
    key = _STAKE_BLIND_KEYS[blind_no] if 0 <= blind_no < len(_STAKE_BLIND_KEYS) else None
    if not key:
        return val
    for d in _stake_ladder(sess):
        p = (d.get("param") or {}).get("blind_reward") or {}
        if key in p:
            try:
                val = int(p[key])
            except (TypeError, ValueError):
                pass
    return val


def stake_blind_scale(sess, ante):
    """目标分乘比 [(num,den)...]：阶梯序累积（Green 再乘 Purple 的增量比）；
    ante>8 沿用 Ante 8（meta 偏离②：无尽层同受加压）。坏行忽略。"""
    a = str(int(ante) if int(ante) <= 8 else 8)
    out = []
    for d in _stake_ladder(sess):
        sc = (d.get("param") or {}).get("blind_scale") or {}
        v = sc.get(a) or sc.get(str(int(ante)))
        if isinstance(v, (list, tuple)) and len(v) == 2:
            try:
                num, den = int(v[0]), int(v[1])
            except (TypeError, ValueError):
                continue
            if num > 0 and den > 0:
                out.append((num, den))
    return out


def stake_blind_req(sess, ante, blind_no, boss_x=None):
    """本关目标分（Stake 全量口径）：blind_req 基础曲线 → 阶梯乘比逐档相乘
    （全整数 //，与旧口径在空阶梯时逐位一致）。Boss 词条 hp_mult 语义不变。
    D2：等离子牌组 blind_scale（wiki X2 基础盲注）在此统一相乘。CC 的
    boss_scale（Boss 加压合约）只对 Boss 关（blind_no==2）再乘 (100+pct)/100。"""
    req = blind_req(ante, blind_no, boss_x)
    for num, den in stake_blind_scale(sess, ante):
        req = req * num // den
    req = req * max(1, deck_int(sess, "blind_scale", 1))
    bpct = cc_sum(sess, "boss_scale", "pct")
    if bpct and blind_no == 2:
        req = req * (100 + bpct) // 100
    # CC3「盲注加码」：所有盲注（小盲/大盲/Boss）目标分统一加码，与 Boss 加压可叠乘
    apct = cc_sum(sess, "all_blind_scale", "pct")
    if apct:
        req = req * (100 + apct) // 100
    return req


def stake_price_pct(sess):
    """商店购入价加价 %（阶梯取最大）。先加价后吃 Voucher 折扣（见
    discounted_cost）；卖价方向不走这里。"""
    best = 0
    for d in _stake_ladder(sess):
        try:
            best = max(best, int((d.get("param") or {}).get("shop_price_pct", 0)))
        except (TypeError, ValueError):
            pass
    return max(0, best)


def stake_interest_cap(sess):
    """利息上限绝对覆盖（阶梯序最后给值的档生效）；None = 不干预（Voucher
    口径照旧）。测试用合成赌注验证「stake 压过 Voucher」语义。"""
    val = None
    for d in _stake_ladder(sess):
        p = d.get("param") or {}
        if "interest_cap" in p:
            try:
                val = max(0, int(p["interest_cap"]))
            except (TypeError, ValueError):
                val = 0
    return val


def _sticker_pct(sess, name):
    """贴纸出现率 %（阶梯取最大）。"""
    best = 0
    for d in _stake_ladder(sess):
        v = ((d.get("param") or {}).get("stickers") or {}).get(name) or {}
        try:
            best = max(best, int(v.get("pct", 0)))
        except (TypeError, ValueError):
            pass
    return max(0, best)


def _sticker_rounds(sess, name):
    """贴纸参数（perishable 的 rounds=倒计时起值；阶梯序最后给值的档生效，
    缺省 PERISH_ROUNDS=5）。"""
    val = None
    for d in _stake_ladder(sess):
        v = ((d.get("param") or {}).get("stickers") or {}).get(name) or {}
        if "rounds" in v:
            try:
                val = max(1, int(v["rounds"]))
            except (TypeError, ValueError):
                val = PERISH_ROUNDS
    return PERISH_ROUNDS if val is None else val


def _shop_stickers(sess):
    """本店小丑贴纸表 {jid:[stk..]}（_open_shop/重掷时定格）：对每张在售小丑
    逐类掷 rand(seed,'stk',shopNo,槽位,贴纸序) % 100 < pct；Eternal 与
    Perishable 互斥（Balatro 同款），Rental 可叠加。阶梯没给率的贴纸不掷
    （含旧会话无阶梯 = 恒空表，零漂移）。"""
    rates = {name: _sticker_pct(sess, name) for name in STICKER_ORDER}
    if not any(rates.values()):
        return {}
    out = {}
    for k, jid in enumerate(sess.get("shopJokers") or []):
        stks = []
        for i, name in enumerate(STICKER_ORDER):
            if rates[name] <= 0:
                continue
            if name == "perishable" and "eternal" in stks:
                continue                       # 互斥：永恒与易逝不共存
            if rand(sess["seed"], "stk", int(sess.get("shopNo") or 0), k, i) % 100 < rates[name]:
                stks.append(name)
        if stks:
            out[jid] = stks
    return out


def _joker_perished(sess, jk):
    """Perishable 贴纸效果挡点（全部小丑评估点统一用它）：倒计时归零 = 效果
    永久失效。没有贴纸 = 恒 False（全部现有挂点零漂移）；仍占槽、仍算持有、
    可卖可毁、joker_count 照数、负片扩容照旧（wiki：debuff 只关效果）。"""
    if "perishable" not in (jk.get("stk") or []):
        return False
    return int(jk.get("pr") or 0) <= 0

# ---------- Challenge 挑战牌组（C1，2026-11-17，数据驱动；定义在
# data/rogue_challenges.json，服务端开局整包传入 new_session(chcfg=…,
# challenge=id)——引擎对具体挑战零知识，只认下面的词表） ----------
#
# 挑战 = 一个自带「起始构筑 + 规则修饰 + 目标」的特殊开局入口：后续新增/调整
# 挑战只改数据文件，不改引擎/路由/前端逻辑（同 V1/S1/PC 纪律）。没选挑战 =
# 全部挂点原样 = 零漂移（旧会话无 chDefs/challengeId 同口径兜底）。
#
# 会话字段：
#   chDefs        {id: 挑战快照}  开局定格全量快照（供 challenge_info 与列表下发）
#   challengeId   str             选中的挑战 id（"" = 普通开局）
#
# 数据 schema（meta.vocab 全文见数据文件；引擎词表在这里）：
#   deck / stake    开局锁定牌组/赌注 id（new_session 内覆盖玩家选择；id 无效
#                   回落 normal/white；空 = 用玩家的选择）
#   start.jokers    [{id,ed?,stk?,pr?,pinned?}]  起始小丑（id 须在 jcfg；贴纸
#                   固定生效不走赌注掷骰；槽容量按 _can_add_joker 同一口径校验。
#                   v4 pinned:true = 永久钉死最左槽：注入恒插 jokers[0]、不可
#                   移动/卖出/被任何销毁类效果选中——On a Knife's Edge 用）
#   start.consumables  [cid..]  起始消耗品（按 effective_consumable_slots 夹紧）
#   start.vouchers  [vid..]  起始 Voucher id 列表（买了即持有语义；先于起始小丑
#                   注入，mod 类修正随首关 effective_* 一起生效）
#   rules.deck_ranks  {remove:[r..], dup:[r..]}  牌堆构成按点数改造（v4）：
#                   remove = 整点数移除（每花色都删）；dup = 每花色补 1 张副本
#                   （独立物理身份 cid "d:r:s"，可单独销毁/改造）。在 base_cards
#                   生成段应用，deck_total/销毁/重洗全部自动一致——15 Minute
#                   City（去 A/2/3、双人头）与 Mad World（只留 2–9）用
#   rules 加算      hands / discards / hand_size / joker_slots / money_start /
#                   reroll_base（与牌组/赌注/Voucher 同一条加算链，D1 门票纪律）
#   rules.interest_cap  每关利息上限绝对覆盖（与 Voucher/Stake 取 min）
#   rules.blind_reward  {small/big/boss} 过关奖励绝对覆盖（晚于 Stake 阶梯生效：
#                   挑战压过赌注——挑战是整套规则包，不该被难度档稀释）
#   rules.ban_hand_types  禁用牌型（play_hand 入口拒绝；no_legal_play 一并计入，
#                   防止「只剩禁用牌型 + 0 弃牌」卡死没有提示）
#   rules.ban_jokers    禁用小丑（joker_pool_ids 单点过滤：商店货架/补充包/
#                   Riff-Raff 造卡/池剩余数全部生效）
#   rules.ban_vouchers  禁用信物（_eligible_vouchers 过滤 = 商店位不上架）
#   rules.force_boss    强制每个 Ante 的 Boss 词条（须在 bossDefs 池内；重骰关闭）
#   rules.no_skip / no_sell / no_reroll   禁跳关 / 禁卖小丑 / 禁重掷
#   goal            {type:"clear3"|"depth"|"hand_score", n?}  目标/胜利条件：
#                   纯派生（challenge_goal_done 读 cleared3/depth/maxHand 现值，
#                   不写会话字段），前端读 state.chWon 展示
# 词表外键在 challenge_defs 归一化时直接丢弃（数据先行：补词表即亮，不会白配）。

_CH_ADDITIVE = ("hands", "discards", "hand_size", "joker_slots",
                "money_start", "reroll_base",
                # C2：挑战专用数值键（与加算家族同一条链；旧引擎缺键 = 0）
                "hand_size_base", "hand_size_money_div", "hand_size_money_step",
                "discard_cost", "price_step", "face_down_chance",
                "joker_lock_ante")
_CH_FLAGS = ("no_skip", "no_sell", "no_reroll",
             # C2：规则开关（词表外键归一化时丢弃）
             "no_hand_money", "no_shop_jokers", "all_jokers_eternal",
             "debuff_played", "chips_cap_money")
_CH_BAN_KEYS = ("ban_hand_types", "ban_jokers", "ban_vouchers",
                "ban_bosses", "ban_tags", "ban_packs", "ban_consumables")
_CH_STR_KEYS = ("card_enh", "card_seal", "card_enh_face")
_CH_GOAL_TYPES = ("clear3", "depth", "hand_score")
# v4 挑战五档（ROGUE-CC-V4 §3）：难度色标/重复津贴按此档位；词表外值丢弃
_CH_TIERS = ("normal", "bronze", "silver", "gold", "rainbow")


def _ch_tier_of(d):
    """挑战数据的 tier 字段 → 词表内档位（坏值/缺失 = ""，读侧回落 normal）。"""
    t = str((d or {}).get("tier") or "")
    return t if t in _CH_TIERS else ""


def challenge_defs(chcfg):
    """data/rogue_challenges.json 的 {id: def} 整包 → 会话快照 {id: def}。
    坏行忽略（无 id）；rules/goal/start 只留引擎词表内的键并归一（禁用列表去
    重保序、加算 int 化、goal 非法即整个丢弃——目标宁缺勿假）。快照带
    deck/stake/start/rules/goal 全量：局内徽章与开局页列表共用同一条。"""
    out = {}
    for d in (chcfg or {}).values():
        if not (isinstance(d, dict) and d.get("id")):
            continue
        cid = str(d["id"])
        rules = {}
        r = d.get("rules") if isinstance(d.get("rules"), dict) else {}
        for k in _CH_ADDITIVE:
            if k in r:
                try:
                    rules[k] = int(r[k])
                except (TypeError, ValueError):
                    pass
        for k in _CH_FLAGS:
            if r.get(k):
                rules[k] = True
        if "interest_cap" in r:
            try:
                rules["interest_cap"] = max(0, int(r["interest_cap"]))
            except (TypeError, ValueError):
                pass
        br = r.get("blind_reward")
        if isinstance(br, dict):
            bb = {}
            for k in _STAKE_BLIND_KEYS:
                if k in br:
                    try:
                        bb[k] = int(br[k])
                    except (TypeError, ValueError):
                        pass
            if bb:
                rules["blind_reward"] = bb
        for k in _CH_BAN_KEYS:
            v = r.get(k)
            if isinstance(v, (list, tuple)):
                seen = []
                for x in v:
                    s = str(x)
                    if s and s not in seen:
                        seen.append(s)
                if seen:
                    rules[k] = seen
        for k in _CH_STR_KEYS:
            s = str(r.get(k) or "")
            if s:
                rules[k] = s
        fb = str(r.get("force_boss") or "")
        if fb:
            rules["force_boss"] = fb
        # v4 deck_ranks：牌堆构成改造（remove 整点数 / dup 每花色一张副本）。
        # 点数夹在 2..14（本站 A=14），列表去重保序；两边都空 = 不写（零漂移）。
        dr = r.get("deck_ranks")
        if isinstance(dr, dict):
            drr = {}
            for k in ("remove", "dup"):
                v = dr.get(k)
                if isinstance(v, (list, tuple)):
                    xs = []
                    for x in v:
                        try:
                            n = int(x)
                        except (TypeError, ValueError):
                            continue
                        if 2 <= n <= 14 and n not in xs:
                            xs.append(n)
                    if xs:
                        drr[k] = xs
            if drr:
                rules["deck_ranks"] = drr
        goal = {}
        g = d.get("goal") if isinstance(d.get("goal"), dict) else {}
        gt = str(g.get("type") or "")
        if gt in _CH_GOAL_TYPES:
            goal = {"type": gt}
            if gt in ("depth", "hand_score"):
                try:
                    n = int(g.get("n") or 0)
                except (TypeError, ValueError):
                    n = 0
                if n > 0:
                    goal["n"] = n
                else:
                    goal = {}          # depth/hand_score 缺有效 n = 目标无效
        start = {}
        st = d.get("start") if isinstance(d.get("start"), dict) else {}
        js = []
        for e in (st.get("jokers") or []):
            if isinstance(e, dict) and e.get("id"):
                try:
                    pr = int(e.get("pr") or 0)
                except (TypeError, ValueError):
                    pr = 0
                js.append({"id": str(e["id"]),
                           "ed": str(e.get("ed") or ""),
                           "stk": [str(x) for x in (e.get("stk") or [])],
                           "pr": pr,
                           # v4 pinned：钉死最左槽（On a Knife's Edge）；旧快照
                           # 无该键 = False（零漂移）
                           "pinned": bool(e.get("pinned"))})
        if js:
            start["jokers"] = js
        cons = [str(x) for x in (st.get("consumables") or []) if str(x)]
        if cons:
            start["consumables"] = cons
        vchs = [str(x) for x in (st.get("vouchers") or []) if str(x)]
        if vchs:
            start["vouchers"] = vchs
        out[cid] = {
            "id": cid,
            "name": str(d.get("name") or cid),
            "desc": str(d.get("desc") or ""),
            "icon": str(d.get("icon") or "◆"),
            "color": str(d.get("color") or "#8B998F"),
            "deck": str(d.get("deck") or ""),
            "stake": str(d.get("stake") or ""),
            "start": start,
            "rules": rules,
            "goal": goal,
            # RW 难度奖励层（2026-11-18）：首通积分（60/100/150 三档，分档口径
            # 见 data/rogue_challenges.json meta.reward）。旧会话快照没有该字段
            # = 0 = 没有首通积分可发（零漂移）。
            "reward_pts": max(0, _int_or(d.get("reward_pts"), 0)),
            # v4 挑战五档（2026-11-18 ROGUE-CC-V4 §3；normal/bronze/silver/
            # gold/rainbow，词表外值丢弃 = challenge_tier_of 回落 "normal"）。
            # 旧会话快照无 tier 字段 = "normal"（零漂移）。
            "tier": _ch_tier_of(d),
        }
    return out


def _chdefs(sess):
    d = sess.get("chDefs")
    return d if isinstance(d, dict) else {}


def challenge_info(sess):
    """当前挑战的下发/展示快照（chDefs 里选中那条原样）；没选/未知 = None。
    旧会话无 chDefs/challengeId → None（零漂移兜底，同 deck_info 口径方向）。"""
    d = _chdefs(sess).get(str(sess.get("challengeId") or ""))
    return dict(d) if isinstance(d, dict) and d.get("id") else None


def challenge_rules(sess):
    """当前挑战的规则修饰 dict（归一化后）；没选 = {}（全部挂点零漂移）。"""
    d = challenge_info(sess)
    return dict(d.get("rules") or {}) if d else {}


def challenge_sum(sess, key):
    """加算家族：rules[key]（hands/discards/hand_size/joker_slots/money_start/
    reroll_base）。没选挑战 / 键缺失 = 0。"""
    try:
        return int(challenge_rules(sess).get(key, 0))
    except (TypeError, ValueError):
        return 0


def challenge_flag(sess, key):
    """布尔开关（no_skip/no_sell/no_reroll）。"""
    return bool(challenge_rules(sess).get(key))


def challenge_interest_cap(sess):
    """利息上限绝对覆盖；None = 不干预（Voucher/Stake 口径照旧）。"""
    v = challenge_rules(sess).get("interest_cap")
    if v is None:
        return None
    try:
        return max(0, int(v))
    except (TypeError, ValueError):
        return None


def challenge_blind_reward(sess, blind_no):
    """过关奖励覆盖：rules.blind_reward[key]（阶梯序挑战晚于 Stake 生效）。
    None = 不干预。"""
    p = challenge_rules(sess).get("blind_reward")
    if not isinstance(p, dict):
        return None
    key = _STAKE_BLIND_KEYS[blind_no] if 0 <= blind_no < len(_STAKE_BLIND_KEYS) else None
    if key and key in p:
        try:
            return int(p[key])
        except (TypeError, ValueError):
            return None
    return None


def _challenge_banned(sess, key):
    """禁用集合（ban_hand_types/ban_jokers/ban_vouchers）；没配 = 空集。"""
    v = challenge_rules(sess).get(key)
    return {str(x) for x in v} if isinstance(v, (list, tuple)) else set()


def challenge_force_boss(sess):
    """强制的 Boss 词条 id（"" = 不强制）。"""
    return str(challenge_rules(sess).get("force_boss") or "")


def challenge_goal(sess):
    """目标定义 {type, n?}；没配 = {}（缺省语义 = 打穿三章，与普通局相同）。"""
    d = challenge_info(sess)
    g = dict(d.get("goal") or {}) if d else {}
    return g if g.get("type") in _CH_GOAL_TYPES else {}


def challenge_goal_done(sess):
    """目标是否达成（纯派生，不写会话）：clear3 读 cleared3 标记 / depth 读
    depth / hand_score 读 maxHand。没配目标恒 False。"""
    g = challenge_goal(sess)
    t = g.get("type")
    if t == "clear3":
        return bool(sess.get("cleared3"))
    if t == "depth":
        try:
            n = int(g.get("n") or 0)
        except (TypeError, ValueError):
            return False
        return n > 0 and int(sess.get("depth") or 0) >= n
    if t == "hand_score":
        try:
            n = int(g.get("n") or 0)
        except (TypeError, ValueError):
            return False
        return n > 0 and int(sess.get("maxHand") or 0) >= n
    return False


def _ch_start_inject(sess, jcfg):
    """挑战起始注入（new_session 首关发牌前调用，顺序固定）：
    vouchers → jokers → consumables。信物先进（mod 类修正随首关 effective_*
    一起生效）；小丑按 _can_add_joker 同一口径校验（D1 门票纪律）；消耗品按
    effective_consumable_slots 夹紧。坏 id / 放不下静默忽略（数据先行不白配）。"""
    d = challenge_info(sess)
    if not d:
        return
    start = d.get("start") or {}
    for vid in (start.get("vouchers") or []):
        if vid in _vdefs(sess) and vid not in _vouchers(sess):
            sess.setdefault("vouchers", []).append(vid)
    for ent in (start.get("jokers") or []):
        jid = str((ent or {}).get("id") or "")
        jd = (jcfg or {}).get(jid)
        if not jd or not _can_add_joker(sess, str((ent or {}).get("ed") or "")):
            continue
        stk = [str(x) for x in (ent.get("stk") or [])]
        if (challenge_flag(sess, "all_jokers_eternal")
                and "eternal" not in stk):
            stk.append("eternal")      # C2 Non-Perishable：起始小丑同样永恒
        pr = int(ent.get("pr") or 0)
        if "perishable" in stk and pr <= 0:
            pr = _sticker_rounds(sess, "perishable")   # 数据没写 pr = 赌注/缺省倒计时
        jk = _new_joker(jid, jd, sess.get("jokerSeq", 1),
                        str(ent.get("ed") or ""), stk, pr)
        if ent.get("pinned"):
            # v4 pinned：钉死最左槽——恒插 jokers[0]（牌组/其他起始物先注入也
            # 不挤掉它）；此后新小丑只能追加其后（买入/造卡全走 append）
            jk["pinned"] = True
            sess["jokers"].insert(0, jk)
        else:
            sess["jokers"].append(jk)
        sess["jokerSeq"] = int(sess.get("jokerSeq") or 1) + 1
    for cid in (start.get("consumables") or []):
        _give_consumable(sess, cid)

# ---------- 危机合约 CC（2026-11-17，数据驱动；定义在 data/rogue_cc.json，服务端
# 开局整包传入 new_session(kcfg=…, cc={debuffs,buffs,specialty})——引擎对具体
# 条目零知识，只认 kind 与 effect 词表） ----------
#
# CC = 开局前的独立配置层：选 debuff 挣「合约点」，再花合约点买 buff；与牌组/
# 赌注/挑战/Voucher 并列，不消耗库存、不改它们的既有语义。挑战局禁选（服务端
# 400）。没打合约 = 会话无 ccDebuffs/ccBuffs 字段（或为空）= 全部挂点原样 = 零漂移。
#
# 会话字段：
#   ccDefs        {id: 条目快照}  开局定格全量快照（debuff+buff 合一，求值与展示同源）
#   ccDebuffs     [id...]         选中的 debuff（开局选定，本局不可换）
#   ccBuffs       [id...]         选中的 buff
#   ccRisk        int             风险等级 = sum(debuff.points) =「合约 Lv.X」
#   ccSpecialty   str             专精牌型（cc_specialty 的玩家选择；仅基础 8 型）
#   ccRerollFree  int             剩余免费重掷次数（reroll_free；重掷时扣减）
#   ccLovePaid    [type...]       博爱已发过钱的牌型（hand_type_money 去重）
#  —— CC2 运行时字段（旧会话缺省走 .get 兜底，效果未选中时永不写）——
#   ccFirstPlayed bool            首手失手：本关首手已打完（每关重置）
#   ccPackHalfUsed bool           首包半价已消费（本局一次）
#   ccSkipPaid    bool            首跳奖金已发（本局一次）
#   ccUsePaid     bool            首用消耗品奖金已发（本局一次）
#   ccLastType    str             连击奖金：上一手打出的牌型（play_hand 每手写）
#
# effect 词表（引擎全部认得的具体语义就这些；词表外 effect 的条目照常入选、
# 挂点全部忽略——数据先行，补词表即亮）：
#   mod                 param={hands?/discards?/hand_size?/joker_slots?/
#                         consumable_slots?:n}  数值修正（加算，可为负；与牌组/
#                         赌注/挑战/Voucher 同一条加算链）
#   money_start         param={n}    开局现金加算（可负）
#   blind_reward        param={small?/big?/boss?:n}  过关奖励绝对覆盖（晚于
#                         Stake 阶梯与挑战 rules 生效——CC 是玩家自选的最后层）
#   shop_price_pct      param={pct}  商店购入价加价 %（与 Stake 加算后同乘一次；
#                         先加价后吃 Voucher 折扣；卖价不吃。CC2 起支持负值 =
#                         折扣 buff，与正加价共用同一条公式，结果夹 ≥$1）
#   boss_scale          param={pct}  Boss 关（blindNo==2）目标分 ×(100+pct)/100
#   hand_type_mult      param={types?:[...], mode?:"not_specialty", pct}
#                         命中牌型的本手得分 ×pct/100（分数级乘区；mode=
#                         not_specialty = 牌型 ≠ ccSpecialty 时命中）
#   reroll_free         param={n}    本局免费重掷 n 次（不推高重掷价）
#   interest_cap        param={n}    每关利息上限加算（晚于 Stake/挑战 min 覆盖，
#                         可负 = 削利息 debuff；总上限夹 ≥0）
#   hand_type_money     param={money} 本局每种牌型首次打出 +$（ccLovePaid 去重）
#   start_joker         param={rarity, count}  开局从本局池随机注入小丑
#                         （槽满/池空即停，不报错；与 Riff-Raff 同一管线）
#   start_hand_level    param={levels}  开局给 ccSpecialty 牌型 +levels 级
#                         （步长走 _planet_step，与商店升级同源）
#  —— CC2（2026-11-18 第二批词条）新增 effect ——
#   reroll_price        param={n}    商店重掷起价加算（可负；进 reroll_base_cost
#                         与 Stake/挑战同一条 max(0,…) 链，先于重掷步进）
#   pack_price_pct      param={pct}  补充包购入价 ×(100+pct)/100（可负；夹 ≥$1，
#                         在 discounted_cost 之后二次乘）
#   consumable_price_pct param={pct} 货架消耗品购入价 ×(100+pct)/100（可负；夹
#                         ≥$1，在 discounted_cost 之后二次乘）
#   start_fd            param={n}    每关开始随机 n 张手牌面朝下（信息税：看不见
#                         牌面，出牌/计分不削弱；fd 语义与 Boss 词条同源）
#   first_play_mult     param={pct}  每关首次出牌得分 ×pct/100（分数级乘区，
#                         breakdown kind="cc"；ccFirstPlayed 每关重置）
#   start_enh           param={enh, count}  开局整副牌随机 count 张贴增强 enh
#                         （cardMods 持久化，跨关重洗仍在；seed 派生选牌）
#   start_consumable    param={kind, count}  开局随机注入消耗品（kind ∈
#                         tarot/planet/spectral/any，any = 塔罗+星球等权；走
#                         _give_consumable 同一管线：槽满/池空/休眠即停）
#   pack_discount_once  param={pct}  本局第一次买补充包打 (100-pct)% 折
#                         （ccPackHalfUsed 去重；免费包不消耗次数）
#   boss_kill_money     param={money} 每击败一个 Boss +$（_settle_blind，不参与
#                         本关利息）
#   ante_money          param={every, money}  每打通 every 关 +$（按 blindIndex
#                         取模；every=3 = 每个 Boss 关打完各一次）
#   first_skip_money    param={money} 本局首次跳关额外 +$（ccSkipPaid 去重）
#   first_use_money     param={money} 本局首次使用消耗品 +$（ccUsePaid 去重；
#                         愚者复制也算「用过」）
#   hand_type_reward    param={types, money}  用指定牌型过关 → 本关过关奖励
#                         额外 +$（_payout 读 lastHandType = 过关那一手）
#   streak_type_money   param={money} 连续两手打出同牌型 +$（跨关也算连续；
#                         ccLastType 由 play_hand 每手更新）
#   ---- CC3（2026-11-18，替换一次性词条）----
#   all_blind_scale     param={pct}  所有盲注目标分 ×(100+pct)/100（排 boss_scale
#                         之后，Boss 关两者叠乘）
#   pack_choose_plus    param={n}    所有补充包可选张数 +n（展示/开包校验同源，
#                         不超过包内容张数）
#   skip_money_each     param={money} 每次跳关 +$（直发，不参与利息）
#   use_money_each      param={money} 每次成功使用消耗品 +$（愚者复制也算用过）
#   money_start 的正值 = 开局现金 buff（CC3 启动资金；与旧 debuff 负值同一条链）
#
# 校验（服务端 400 的唯一口径在 cc_check；引擎 new_session 对坏选择静默兜底）：
#   未知 id / debuff-buff kind 混用 / 超数量（meta.limits，缺省 3 debuff + 2 buff）/
#   点数透支（sum(cost) > sum(points)）/ 同 axis 反向互斥 / 同 category 重复 /
#   param.requires_buff 依赖缺失（偏科税 → 专精）/ 专精未选合法牌型 /
#   start_joker 无空槽（slot_base ≤ 0）/ 挑战局禁选。

CC_DEBUFF_MAX = 3            # 一局最多 3 条 debuff（meta.limits 可覆盖）
CC_BUFF_MAX = 2              # 一局最多 2 条 buff
CC_SPECIALTY_TYPES = ("pair", "two_pair", "trips", "straight", "flush",
                      "full_house", "quads", "straight_flush")


def cc_defs(kcfg):
    """data/rogue_cc.json 的原始整包 {meta, debuffs:[...], buffs:[...]} → 会话
    快照 {id: def}。坏行忽略（无 id/effect、点数坏值或 ≤0 = 条目无意义直接丢）；
    kind 由来源列表决定。快照只留引擎/校验/展示所需字段。"""
    out = {}
    if not isinstance(kcfg, dict):
        return out
    for kind, key in (("debuff", "debuffs"), ("buff", "buffs")):
        rows = kcfg.get(key) or []
        if isinstance(rows, dict):
            rows = list(rows.values())
        for d in rows:
            if not (isinstance(d, dict) and d.get("id") and d.get("effect")):
                continue
            try:
                n = int(d.get("points") if kind == "debuff" else d.get("cost"))
            except (TypeError, ValueError):
                continue
            if n <= 0:
                continue
            out[str(d["id"])] = {
                "id": str(d["id"]),
                "kind": kind,
                "name": str(d.get("name") or d["id"]),
                "desc": str(d.get("desc") or ""),
                "icon": str(d.get("icon") or ("▼" if kind == "debuff" else "▲")),
                "axis": str(d.get("axis") or ""),
                "category": str(d.get("category") or ""),
                "points": n if kind == "debuff" else 0,
                "cost": n if kind == "buff" else 0,
                "effect": str(d["effect"]),
                "param": dict(d.get("param") or {}),
            }
    return out


def _ccdefs(sess):
    d = sess.get("ccDefs")
    return d if isinstance(d, dict) else {}


def _cc_ids(sess, key):
    """选中的合约 id 列表（key = "ccDebuffs"/"ccBuffs"）；旧会话无字段 = 空。"""
    v = sess.get(key)
    return [str(x) for x in v] if isinstance(v, list) else []


def cc_selected(sess):
    """本局是否打了合约（有任一选中条目）。旧会话恒 False（零漂移）。"""
    return bool(_cc_ids(sess, "ccDebuffs") or _cc_ids(sess, "ccBuffs"))


def cc_risk(sess):
    """风险等级 = sum(debuff.points)（「合约 Lv.X」的 X）；开局定格快照优先，
    旧会话现算兜底。"""
    if sess.get("ccRisk") is not None:
        try:
            return int(sess["ccRisk"])
        except (TypeError, ValueError):
            pass
    n = 0
    for cid in _cc_ids(sess, "ccDebuffs"):
        try:
            n += int((_ccdefs(sess).get(cid) or {}).get("points") or 0)
        except (TypeError, ValueError):
            pass
    return n


def cc_specialty(sess):
    """专精牌型（基础 8 型之一；没选/非法 = ""）。"""
    v = str(sess.get("ccSpecialty") or "")
    return v if v in CC_SPECIALTY_TYPES else ""


def cc_sum(sess, effect, key):
    """统一求值入口（加算家族）：选中的 CC 条目（debuff+buff）param[key] 求和。
    没打合约/旧会话 = 0（零漂移）；effect 不在引擎词表时本函数自然不命中。"""
    n = 0
    for cid in _cc_ids(sess, "ccDebuffs") + _cc_ids(sess, "ccBuffs"):
        d = _ccdefs(sess).get(cid) or {}
        if d.get("effect") != effect:
            continue
        try:
            n += int((d.get("param") or {}).get(key, 0))
        except (TypeError, ValueError):
            pass
    return n


def cc_defs_of_effect(sess, effect):
    """选中且 effect 命中的条目定义列表（debuff+buff 合一，按选中序）。"""
    out = []
    for cid in _cc_ids(sess, "ccDebuffs") + _cc_ids(sess, "ccBuffs"):
        d = _ccdefs(sess).get(cid) or {}
        if d.get("effect") == effect:
            out.append(d)
    return out


def cc_flag(sess, effect):
    """开关家族：是否有选中的条目带该 effect（布尔）。"""
    return bool(cc_defs_of_effect(sess, effect))


def cc_pack_reroll_mode(sess):
    """CC pack_reroll：补充包位的行为。
    refresh = 重掷时刷新未售出的包位（已售出的 key="" 保持空）；
    clear   = 重掷时把未售出的包位直接下架（已售出的保持空）；
    none    = 本局商店完全不上架补充包（开店即空，重掷也不补）。
    无该词条返回 ""（Balatro 原版：重掷不刷新包位）。"""
    for d in cc_defs_of_effect(sess, "pack_reroll"):
        mode = str((d.get("param") or {}).get("mode") or "")
        if mode in ("refresh", "clear", "none"):
            return mode
    return ""


def cc_blind_reward(sess, blind_no):
    """CC 过关奖励绝对覆盖（blind_reward {small/big/boss}，晚于 Stake/挑战生效
    ——CC 是玩家自选的最后覆盖层）；None = 不干预。多张命中后者生效。"""
    key = _STAKE_BLIND_KEYS[blind_no] if 0 <= blind_no < len(_STAKE_BLIND_KEYS) else None
    if not key:
        return None
    val = None
    for d in cc_defs_of_effect(sess, "blind_reward"):
        p = d.get("param") or {}
        if key in p:
            try:
                val = max(0, int(p[key]))
            except (TypeError, ValueError):
                val = 0
    return val


def cc_shop_price_pct(sess):
    """商店购入价加价 %（与 Stake 加算后同乘一次；见 discounted_cost）。
    CC2 起可为负 = 折扣 buff（「商店折扣」），正负同一条公式。"""
    return cc_sum(sess, "shop_price_pct", "pct")


def cc_hand_taxes(sess, htype):
    """命中本手牌型的 CC 税 [(条目 id, pct)...]（pct=90 → ×0.9）。mode=
    not_specialty 时牌型 ≠ 专精才命中（没选专精 = 全部牌型命中，引擎兜底口径，
    服务端 400 挡住这种组合）；param.types 给了列表则牌型须在列表内。pct 落在
    (0,100) 开区间才生效（=100 无税，越界 = 坏行忽略）。"""
    out = []
    spec = cc_specialty(sess)
    for d in cc_defs_of_effect(sess, "hand_type_mult"):
        p = d.get("param") or {}
        try:
            pct = int(p.get("pct", 100))
        except (TypeError, ValueError):
            continue
        if not 0 < pct < 100:
            continue
        if str(p.get("mode") or "") == "not_specialty":
            if spec and htype == spec:
                continue
        else:
            types = p.get("types")
            if isinstance(types, (list, tuple)):
                if htype not in [str(x) for x in types]:
                    continue
        out.append((d["id"], pct))
    return out


def cc_first_type_money(sess, htype):
    """博爱：本局该牌型首次打出 +$（ccLovePaid 去重，重复打出返回 0）。
    返回本次该加的钱（调用方直接进 money）。"""
    money = 0
    for d in cc_defs_of_effect(sess, "hand_type_money"):
        try:
            money += max(0, int((d.get("param") or {}).get("money", 0)))
        except (TypeError, ValueError):
            pass
    if not money:
        return 0
    paid = sess.setdefault("ccLovePaid", [])
    if htype in paid:
        return 0
    paid.append(htype)
    return money


def cc_start_spec(sess):
    """开局注入小丑的规格 [(rarity, count)...]（start_joker 词表；坏行忽略）。"""
    out = []
    for d in cc_defs_of_effect(sess, "start_joker"):
        p = d.get("param") or {}
        try:
            n = max(1, int(p.get("count", 1)))
        except (TypeError, ValueError):
            n = 1
        out.append((str(p.get("rarity") or "common"), n))
    return out


def cc_hand_level_spec(sess):
    """专精开局升级 (牌型, levels)；没选专精 / 牌型非法 / levels 全坏 = ("", 0)。"""
    spec = cc_specialty(sess)
    if not spec:
        return "", 0
    levels = 0
    for d in cc_defs_of_effect(sess, "start_hand_level"):
        try:
            levels += max(1, int((d.get("param") or {}).get("levels", 1)))
        except (TypeError, ValueError):
            pass
    return (spec, levels) if levels else ("", 0)


# ---- CC2（2026-11-18 第二批词条）求值入口：新 effect 一律「数据先行」——
# 词表外 effect 照常入选、挂点全部忽略；本段每个函数都带旧会话/坏参兜底 ----

def cc_start_enh_specs(sess):
    """开局牌面改造规格 [(enh, count)...]（start_enh 词表；enh 必须在增强池里
    才生效，count 坏值忽略）。"""
    out = []
    ok_enh = _defs(sess).get("enhancements") or {}
    for d in cc_defs_of_effect(sess, "start_enh"):
        p = d.get("param") or {}
        enh = str(p.get("enh") or "")
        if not enh or enh not in ok_enh:
            continue
        try:
            count = max(1, int(p.get("count", 1)))
        except (TypeError, ValueError):
            continue
        out.append((enh, count))
    return out


def cc_start_cons_specs(sess):
    """开局随机消耗品规格 [(kind, count)...]（start_consumable 词表；kind ∈
    tarot/planet/spectral/any，其他 kind 视作 any 兜底）。"""
    out = []
    for d in cc_defs_of_effect(sess, "start_consumable"):
        p = d.get("param") or {}
        kind = str(p.get("kind") or "any").lower()
        if kind not in ("tarot", "planet", "spectral", "any"):
            kind = "any"
        try:
            count = max(1, int(p.get("count", 1)))
        except (TypeError, ValueError):
            continue
        out.append((kind, count))
    return out


def cc_start_fd_n(sess):
    """每关开始面朝下的手牌数 n（start_fd 词表求和；负数视为 0）。"""
    return max(0, cc_sum(sess, "start_fd", "n"))


def cc_first_play_taxes(sess):
    """首手失手：本关首次出牌的得分乘区 [(条目 id, pct)...]。本关首手已打完
    （ccFirstPlayed）= 空列表；多张命中取最强（pct 最小）只发一条事件；
    pct 落在 (0,100) 开区间才生效（坏行忽略）。"""
    if sess.get("ccFirstPlayed"):
        return []
    best = None
    for d in cc_defs_of_effect(sess, "first_play_mult"):
        p = d.get("param") or {}
        try:
            pct = int(p.get("pct", 100))
        except (TypeError, ValueError):
            continue
        if not 0 < pct < 100:
            continue
        if best is None or pct < best[1]:
            best = (d["id"], pct)
    return [best] if best else []


def cc_pack_choose_bonus(sess):
    """CC3「开包多选」：所有补充包可选张数加算（pack_choose_plus param.n 求和，
    负数夹 0）。每个包独立生效，不消耗次数。"""
    return max(0, cc_sum(sess, "pack_choose_plus", "n"))


def cc_pack_half_pct(sess):
    """首包半价折扣 %（pack_discount_once 词表取最大；本局已消费过 = 0）。
    0 = 不打折。旧词条，保留给旧会话快照。"""
    if sess.get("ccPackHalfUsed"):
        return 0
    best = 0
    for d in cc_defs_of_effect(sess, "pack_discount_once"):
        p = d.get("param") or {}
        try:
            pct = int(p.get("pct", 0))
        except (TypeError, ValueError):
            continue
        if 0 < pct < 100:
            best = max(best, pct)
    return best


def cc_type_reward_money(sess, htype):
    """专型过关奖：过关牌型 ∈ param.types → 本关 +$ 求和（_payout 调用；
    未给 types = 任意牌型都算）。htype 空 = 0。"""
    if not htype:
        return 0
    money = 0
    for d in cc_defs_of_effect(sess, "hand_type_reward"):
        p = d.get("param") or {}
        types = p.get("types")
        if isinstance(types, (list, tuple)) \
                and htype not in [str(x) for x in types]:
            continue
        try:
            money += max(0, int(p.get("money", 0)))
        except (TypeError, ValueError):
            pass
    return money


def cc_streak_money_pay(sess, htype):
    """连击奖金：本次牌型与上一手相同（跨关也算连续）→ +$ 求和；否则 0。
    调用方（play_hand）负责结算后写 ccLastType = htype。"""
    if not htype or str(sess.get("ccLastType") or "") != htype:
        return 0
    money = 0
    for d in cc_defs_of_effect(sess, "streak_type_money"):
        try:
            money += max(0, int((d.get("param") or {}).get("money", 0)))
        except (TypeError, ValueError):
            pass
    return money


def cc_ante_money_specs(sess):
    """每 N 关奖金规格 [(every, money)...]（ante_money 词表；every 夹 ≥1，
    money ≤0 忽略）。"""
    out = []
    for d in cc_defs_of_effect(sess, "ante_money"):
        p = d.get("param") or {}
        try:
            every = max(1, int(p.get("every", 3)))
            money = max(0, int(p.get("money", 0)))
        except (TypeError, ValueError):
            continue
        if money:
            out.append((every, money))
    return out


def cc_one_shot_money_sum(sess, effect):
    """一次性奖金求和（first_skip_money / first_use_money 共用形状；
    param.money 求和，负值忽略）。"""
    money = 0
    for d in cc_defs_of_effect(sess, effect):
        try:
            money += max(0, int((d.get("param") or {}).get("money", 0)))
        except (TypeError, ValueError):
            pass
    return money


def _cc_first_use_pay(sess):
    """消耗品使用奖金：旧词条 first_use_money（本局第一次，ccUsePaid 去重）
    + CC3 新词条 use_money_each（每次成功使用都发）。由 use_consumable 两条
    成功路径调用；愚者复制也算用过。"""
    pay = cc_one_shot_money_sum(sess, "first_use_money")
    if pay and not sess.get("ccUsePaid"):
        sess["money"] += pay
        sess["ccUsePaid"] = True
    each = max(0, cc_sum(sess, "use_money_each", "money"))
    if each:
        sess["money"] += each


def _cc_start_inject(sess, jcfg):
    """CC 起始注入（new_session 首关发牌前调用，顺序固定）：专精牌型升级 →
    随机小丑注入（_give_random_joker 同一管线：本局池内、稀有度档加权、槽满
    即停）→ 随机消耗品注入（_give_random_kind 同一管线）。没打合约直接返回；
    坏参数静默忽略（服务端已 400 校验，引擎不白配）。"""
    if not cc_selected(sess):
        return
    lv_t, lv_n = cc_hand_level_spec(sess)
    if lv_t and lv_n > 0:
        chips, mult = _planet_step(sess, lv_t)
        _gain_hand_level(sess, lv_t, chips, mult, lv_n)
    for rarity, count in cc_start_spec(sess):
        for _ in range(count):
            if not _give_random_joker(sess, jcfg, rarity=rarity):
                break                      # 槽满/池空即停，不硬塞
    for kind, count in cc_start_cons_specs(sess):
        for _ in range(count):
            if not _give_random_kind(sess, kind):
                break                      # 槽满/池空即停，不硬塞


def _cc_start_deck_mods(sess):
    """CC 开局牌面改造（start_enh，磐石/钢铁开局）：从整副牌随机挑 count 张
    贴增强（cardMods 持久化，跨关重洗仍在；同时改当前牌对象，本关立即生效）。
    必须在 _new_deck 之后、_deal 之前调用（此刻整副牌都在 deck 里）。seed 派生
    选牌（锚点 "ccenh"），同一局面可重放；被选牌弹出后压回牌尾（牌组组成不变，
    只动顺序——同一张牌不会被选两次）。没打合约 / 无合法规格不动。"""
    specs = cc_start_enh_specs(sess)
    if not specs:
        return
    deck = sess.get("deck") or []
    seq = 0
    for enh, count in specs:
        taken = []
        for _ in range(count):
            if not deck:
                break
            seq += 1
            i = rand(sess["seed"], "ccenh", seq) % len(deck)
            taken.append(deck.pop(i))    # 先离池再选：同一张不会被选两次
        for c in taken:
            c["enh"] = enh
            _set_card_mod(sess, c, "enh", enh)
        deck.extend(taken)               # 压回牌尾：牌组组成不变，只动顺序


def cc_check(spec, kcfg, challenge="", slot_base=None):
    """开局合约选择校验（rogue_new 的 400 唯一口径；引擎 new_session 不再报错）。
    返回 "" = 合法；否则是给人看的错误文案。
    spec = {debuffs:[id...], buffs:[id...], specialty:str}；kcfg = data/rogue_cc.json
    原始整包（meta.limits 提供数量上限，缺省 CC_DEBUFF_MAX/CC_BUFF_MAX）；
    challenge 非空 = 本局选了挑战（挑战局禁选 CC）；slot_base = 放随机小丑的
    空槽基座（MAX_JOKERS + 牌组修正 + CC mod，服务端算好传入；None = 不检查）。"""
    if not isinstance(spec, dict):
        if spec in (None, "", [], {}):
            return ""
        return "合约参数不合法"
    deb = spec.get("debuffs") or []
    buf = spec.get("buffs") or []
    if not isinstance(deb, (list, tuple)) or not isinstance(buf, (list, tuple)):
        return "合约参数不合法"
    if not deb and not buf:
        return ""
    if str(challenge or ""):
        return "挑战局不能选危机合约"
    kdefs = cc_defs(kcfg)
    meta = kcfg.get("meta") if isinstance(kcfg, dict) else None
    limits = meta.get("limits") if isinstance(meta, dict) else None
    limits = limits if isinstance(limits, dict) else {}
    try:
        dmax = max(1, int(limits.get("debuffs") or CC_DEBUFF_MAX))
    except (TypeError, ValueError):
        dmax = CC_DEBUFF_MAX
    try:
        bmax = max(1, int(limits.get("buffs") or CC_BUFF_MAX))
    except (TypeError, ValueError):
        bmax = CC_BUFF_MAX
    dsel, bsel = [], []
    for x in deb:
        d = kdefs.get(str(x or "")) or {}
        if d.get("kind") != "debuff":
            return "未知合约：%s" % (str(x or "") or "?")
        if d not in dsel:
            dsel.append(d)
    for x in buf:
        d = kdefs.get(str(x or "")) or {}
        if d.get("kind") != "buff":
            return "未知合约：%s" % (str(x or "") or "?")
        if d not in bsel:
            bsel.append(d)
    if len(dsel) > dmax:
        return "危机合约最多选 %d 条 debuff" % dmax
    if len(bsel) > bmax:
        return "危机合约最多选 %d 条 buff" % bmax
    # 结构冲突先报（同轴/同类/依赖/专精/槽位），点数经济最后报——玩家先修组合
    # 再谈预算，错误信息更有指向性。
    for d in dsel:
        for b in bsel:
            if d.get("axis") and d.get("axis") == b.get("axis"):
                return "同轴冲突：「%s」与「%s」不能同选（%s 轴）" % (
                    d.get("name"), b.get("name"), d.get("axis"))
    catmap = {}
    for d in dsel + bsel:
        cat = str(d.get("category") or "")
        if not cat:
            continue
        if cat in catmap:
            return "同类冲突：「%s」与「%s」同为 %s 类，只选一条" % (
                catmap[cat], d.get("name"), cat)
        catmap[cat] = d.get("name")
    bset = {b.get("id") for b in bsel}
    for d in dsel + bsel:
        req = str((d.get("param") or {}).get("requires_buff") or "")
        if req and req not in bset:
            return "「%s」需要同时选择「%s」" % (
                d.get("name"), (kdefs.get(req) or {}).get("name") or req)
    if any(b.get("effect") == "start_hand_level" for b in bsel):
        if str(spec.get("specialty") or "") not in CC_SPECIALTY_TYPES:
            return "专精需要先选一种基础牌型（对子/两对/三条/顺子/同花/葫芦/四条/同花顺）"
    if slot_base is not None and slot_base <= 0 \
            and (any(d.get("effect") == "start_joker" for d in dsel)
                 or any(b.get("effect") == "start_joker" for b in bsel)):
        return "小丑槽已经放不下随机小丑了"
    earn = sum(int(d.get("points") or 0) for d in dsel)
    spend = sum(int(b.get("cost") or 0) for b in bsel)
    if spend > earn:
        return "合约点不够：buff 要 %d 点，debuff 只有 %d 点" % (spend, earn)
    return ""


# ---------- 道具 ITEM（2026-11-18，数据驱动；定义在 data/rogue_items.json，服务端
# 开局整包传入 new_session(icfg=…, item=<id>)——引擎对具体条目零知识，只认
# effect 词表与 param 键） ----------
#
# ITEM = 账号层的「一次性消耗品」：积分商城买（/api/rogue/items/buy）、局后随机
# 掉落、开局前最多携带 1 个（服务端 rogue_new 校验库存并在开局成功时扣减）；
# 与牌组/赌注/挑战/CC 并列，不碰计分公式、不加倍率，只影响节奏/资源。
# 挑战局禁带道具（服务端 400）。没带道具 = 会话无 itemId 字段（或为空）=
# 全部挂点原样 = 零漂移。
#
# 与 CC 的边界：cc_free_reroll 与 item_free_reroll 是**两套独立实现**，各有
# 自己的会话计数（ccRerollFree / itemRerollFree），不共享运行时状态——同时
# 携带也各自消耗（重掷一次只吃一个计数，先后顺序见 shop_action reroll）。
#
# 会话字段：
#   itemId        str             携带的道具 id（"" = 没带；开局定格，本局不可换）
#   itemDefs      {id: 条目快照}  开局定格全量快照（求值与展示同源）
#   itemRerollFree int            剩余免费重掷次数（reroll_free；重掷时扣减）
#   itemSellPaid  bool            回收购物袋的首卖加成是否已发（sell_bonus 去重）
#
# effect 词表（引擎全部认得的具体语义就这些；词表外 effect 的条目照常入选、
# 挂点全部忽略——数据先行，补词表即亮）：
#   mod                 param={discards?/hand_size?:n}  数值修正（加算，与牌组/
#                         赌注/挑战/CC 同一条加算链；joker_slots 等其余 mod 键
#                         留给后续道具，引擎读取侧同函数自然支持）
#   sell_bonus          param={money}  本局第一次卖小丑额外 +$（itemSellPaid 去重）
#   reroll_free         param={n}      本局商店免费重掷 n 次（不推高价）
#   start_joker         param={rarity, count}  开局从本局池随机注入小丑
#                         （槽满/池空即停，不报错；与 CC start_joker 同一管线）
#
# 求值统一入口（规格拍板口径）：
#   item_flag(sess, effect)  开关家族：携带道具的 effect == effect（布尔）
#   item_sum(sess, key)      数值家族：携带道具 param[key] 求和（int 兜底 0）
#   ——开局最多带 1 个，sum 即单值；代码按多带形状写，后续放开槽位零改动。
#
# 掉落（终局结算 rogue.py _settle_over 调 item_drop_pick）：普通打完一局（手牌
# 耗尽自然终局）15%、打穿主局（cleared3）35%；认输/弃局不掉落。判定用本局
# seed 派生（seed 派生随机，不读系统随机），掉落池 = droppable 条目；RW 难度
# 奖励层（2026-11-18）起 rarity 参与「uncommon 占比」两级抽取（25% + difficulty
# × 8%，封顶 65%；难度 0 = 旧等权口径零漂移），详见「难度奖励层 RW」段。

ITEM_DROP_RATE_PCT = 15          # 普通打完一局（手牌耗尽自然终局）掉落概率 %
ITEM_DROP_RATE_CLEAR_PCT = 35    # 打穿主局（cleared3）掉落概率 %


def item_defs(icfg):
    """data/rogue_items.json 的原始整包 {meta, items:[...]} → 会话快照 {id: def}。
    坏行忽略（无 id/effect）；快照只留引擎/校验/展示所需字段。"""
    out = {}
    if not isinstance(icfg, dict):
        return out
    rows = icfg.get("items") or []
    if isinstance(rows, dict):
        rows = list(rows.values())
    for d in rows:
        if not (isinstance(d, dict) and d.get("id") and d.get("effect")):
            continue
        out[str(d["id"])] = {
            "id": str(d["id"]),
            "name": str(d.get("name") or d["id"]),
            "desc": str(d.get("desc") or ""),
            "icon": str(d.get("icon") or "✦"),
            "rarity": str(d.get("rarity") or "common"),
            "price": max(0, _int_or(d.get("price"), 0)),
            "effect": str(d["effect"]),
            "param": dict(d.get("param") or {}),
            "droppable": bool(d.get("droppable")),
        }
    return out


def _int_or(v, default=0):
    """宽松取整（坏值回落 default；item_defs/param 读取共用）。"""
    try:
        return int(v)
    except (TypeError, ValueError):
        return default


def _itemdefs(sess):
    d = sess.get("itemDefs")
    return d if isinstance(d, dict) else {}


def item_selected(sess):
    """本局是否带了道具（itemId 非空且在快照内）。旧会话恒 False（零漂移）。"""
    return bool(str(sess.get("itemId") or "") in _itemdefs(sess))


def _item_carried(sess):
    """携带道具的快照定义；没带/旧会话 = None。"""
    return _itemdefs(sess).get(str(sess.get("itemId") or "")) or None


def item_flag(sess, effect):
    """开关家族：携带道具的 effect == effect（布尔；没带/旧会话 = False）。"""
    d = _item_carried(sess)
    return bool(d) and d.get("effect") == effect


def item_sum(sess, key):
    """数值家族：携带道具 param[key] 求和（int 兜底 0；开局最多 1 个 = 单值，
    代码按多带形状写，后续放开携带槽位零改动）。"""
    n = 0
    d = _item_carried(sess)
    if d:
        n += max(0, _int_or((d.get("param") or {}).get(key), 0))
    return n


def item_reroll_spec(sess):
    """本局免费重掷次数（reroll_free 词表；坏值兜 0）。"""
    if not item_flag(sess, "reroll_free"):
        return 0
    return max(0, _int_or((_item_carried(sess).get("param") or {}).get("n"), 0))


def item_start_spec(sess):
    """开局注入小丑的规格 (rarity, count)（start_joker 词表；没带 = ("", 0)）。"""
    if not item_flag(sess, "start_joker"):
        return "", 0
    p = _item_carried(sess).get("param") or {}
    try:
        n = max(1, int(p.get("count", 1)))
    except (TypeError, ValueError):
        n = 1
    return str(p.get("rarity") or "common"), n


def item_sell_bonus(sess):
    """回收购物袋：本局每次卖小丑都额外 +$（sell_bonus 词表 param.money）。
    2026-11-18 CC3 批：由「仅第一次」改为每次（旧道具快照一并生效，旧会话
    itemSellPaid 字段不再读取/写入，兼容保留）。"""
    if not item_flag(sess, "sell_bonus"):
        return 0
    return max(0, _int_or((_item_carried(sess).get("param") or {}).get("money"), 0))


def item_shop_reroll_free(sess):
    """每店免单券（reroll_free_shop）：每个商店第一次重掷免费。开店时由
    _open_shop 把 itemRerollFree 重置为 1；这里只做开关判断。"""
    return item_flag(sess, "reroll_free_shop")


def _item_start_inject(sess, jcfg):
    """道具起始注入（new_session 首关发牌前调用，排在 CC 注入之后）：
    start_joker 词表 → _give_random_joker 同一管线（本局池内、稀有度档加权、
    槽满即停）。没带道具直接返回；坏参数静默忽略（服务端已校验）。"""
    rarity, count = item_start_spec(sess)
    for _ in range(count):
        if not _give_random_joker(sess, jcfg, rarity=rarity):
            break                      # 槽满/池空即停，不硬塞


def item_drop_pick(sess, defs, force=False):
    """终局掉落判定（服务端在 _settle_over 里调用；确定性：seed 派生，同一局
    重算结果一致，不读系统随机）。defs = item_defs 快照或原始整包（内部归一）。
    返回掉落道具 id（"" = 不掉）。掉落率：cleared3（打穿主局）35%、其余 15%
    （RW：率不随难度变，只有稀有度权重变）。
    force=True（v4 深度里程碑保底，2026-11-18）：不掷掉落率直接走稀有度抽取
    （是否保底、已领去重由编排层查 rogue_rewards；池空仍返回 ""）。
    掉落池 = droppable 条目按 id 序；RW 难度奖励层（2026-11-18）加两级抽取：
    先按「uncommon 占比」掷稀有度档（占比 = base 25% + difficulty × 8%，
    封顶 65%——difficulty 0 时恰好等于旧等权池 3 common + 1 uncommon 的 25%，
    零漂移），档内按 id 序等权取一条。不保证必出稀有，只调权重。"""
    table = defs if (isinstance(defs, dict) and defs
                     and all(isinstance(v, dict) for v in defs.values())) \
        else item_defs(defs)
    ids = sorted(i for i, d in table.items() if d.get("droppable"))
    if not ids or not sess.get("seed"):
        return ""
    if not force:
        rate = ITEM_DROP_RATE_CLEAR_PCT if sess.get("cleared3") \
            else ITEM_DROP_RATE_PCT
        if rand(sess["seed"], "itemdrop", 0) % 100 >= rate:
            return ""
    # RW：稀有度档抽取（无 uncommon 条目 / 无 common 条目时退化为整池等权）
    unc = [i for i in ids if str(table[i].get("rarity") or "") == "uncommon"]
    com = [i for i in ids if i not in unc]
    if unc and com:
        pct = drop_uncommon_pct(difficulty_of(sess))
        pool = unc if rand(sess["seed"], "itemdrop_rarity", 0) % 100 < pct else com
    else:
        pool = ids
    return pool[rand(sess["seed"], "itemdrop_pick", 0) % len(pool)]


# ---------- 难度奖励层 RW（2026-11-18；把赌注/挑战/危机合约从「纯自虐」变成
# 有 meta 回报的统一一层。纯派生 + 纯常量，引擎零 I/O；发放与记账在编排层
# rogue.py _settle_over 的同一 LOCK+save_state 事务里做） ----------
#
# 三类首通（一次性积分，**不进收益曲线**——同「迎新 +180」的一次性口径；重复
# 通关只拿基础的 earned 曲线结算，不再发首通）：
#   赌注     打穿主局（cleared3，Ante 8 Boss 击破后的局）且自然终局（非认输）
#   挑战     目标达成（chWon）且自然终局（非认输）
#   危机合约 自然终局（非认输）且 depth >= RW_CC_DEPTH_MIN
# 认输（concede）与弃局（TTL 不结算）一律不发、不记 key、不写 st。首通 key：
#   stake:<num>          白色（num=0）没有 key 也没有积分
#   challenge:<id>
#   cc:<risk_level>      Lv5+ 统一记 cc:5（奖励也统一 200）
# 首通账本：passes[pid]["rogue_rewards"] = {key: 1}（发放与记 key 同一事务，
# 不存在「分发了 key 没记」或「key 记了分没发」）。
#
# 统计支撑（成就判定与后续扩展，全部只认这里写好的 st 字段）：
#   rogue_stake_clear        打穿主局时的最高赌注 num（st_max，认输不算）
#   rogue_challenge_done     已完成挑战 id 列表（去重并集，认输不算）
#   rogue_challenge_done_n   去重数量（成就判定用，稳定）
#   rogue_cc_risk_best       历史最高合约风险（st_max，自然终局才写）
#   rogue_max_hand_pure      纯净局的最高一手（st_max）——为 1e14/1e20/1e24
#                            成就预留的「非纯净局可排除」口径：当前三枚成就
#                            仍读 rogue_max_hand（暂不改逻辑），后续切到
#                            rogue_max_hand_pure 只改 points.py 一行。
#
# 掉落稀有度权重：掉**率**不变（普通局 15% / 打穿主局 35%，认输不掉不变），
# 只调「掉哪一档」——uncommon 占比 = 25% + difficulty × 8%（封顶 65%）。
# difficulty 0 = 25% 恰好是旧等权池（3 common + 1 uncommon）的 uncommon 份额，
# 旧口径零漂移；difficulty 越高 uncommon 越多，但不保证必出稀有。
#
# difficulty 折算：普通局 = stake_num + cc_risk；挑战局 = reward_pts 档位
# （60→1 / 100→2 / 150→3，挑战局禁 CC、赌注被挑战数据锁定，单独口径）。

# 赌注首通积分表（num → pts；白色 0 分 = 无首通；>7 预留给未来档位按 200/档自推）
RW_STAKE_FIRST_PTS = {0: 0, 1: 20, 2: 50, 3: 70, 4: 90, 5: 120, 6: 160, 7: 220}
RW_STAKE_FIRST_TOP = 220            # num 超表的兜底口径（按最高档发放）
RW_CC_FIRST_PTS = {1: 20, 2: 40, 3: 80, 4: 120}
RW_CC_FIRST_TOP_PTS = 200           # Lv5+ 统一 200
RW_CC_DEPTH_MIN = 4                 # 合约首通的最低深度（第 4 关 = Ante 2 Boss）
RW_CC_FIRST_KEY_TOP = 5             # Lv5+ 统一记 cc:5
# 挑战 reward_pts → difficulty 档位（≥150=3，≥100=2，≥60=1，其余 0）
RW_CHALLENGE_TIER_PTS = (60, 100, 150)
# 掉落稀有度权重（uncommon 占比 %）
RW_DROP_UNCOMMON_BASE = 25
RW_DROP_UNCOMMON_STEP = 8
RW_DROP_UNCOMMON_CAP = 65
# 赌注短名（战报/展示用；与 rogue_stakes.json 八档一一对应）
RW_STAKE_CN = ("白", "红", "绿", "黑", "蓝", "紫", "橙", "金")


def stake_short_name(num):
    """赌注 num → 短名（白/红/绿/…；超出八档的按 N<n> 兜底）。"""
    try:
        num = int(num)
    except (TypeError, ValueError):
        return "白"
    return RW_STAKE_CN[num] if 0 <= num < len(RW_STAKE_CN) else "N%d" % num


def stake_first_reward(num):
    """赌注首通积分（白色/负数/坏值 = 0；超表档位按顶档兜底）。"""
    try:
        num = int(num)
    except (TypeError, ValueError):
        return 0
    if num <= 0:
        return 0
    if num in RW_STAKE_FIRST_PTS:
        return RW_STAKE_FIRST_PTS[num]
    return RW_STAKE_FIRST_TOP


def challenge_tier(reward_pts):
    """挑战 reward_pts → difficulty 档位（0/1/2/3；坏值 = 0）。"""
    p = _int_or(reward_pts, 0)
    if p >= RW_CHALLENGE_TIER_PTS[2]:
        return 3
    if p >= RW_CHALLENGE_TIER_PTS[1]:
        return 2
    if p >= RW_CHALLENGE_TIER_PTS[0]:
        return 1
    return 0


def challenge_reward_pts_of(sess):
    """本局挑战的首通积分（chDefs 快照 reward_pts；没选挑战/旧会话 = 0）。"""
    d = challenge_info(sess)
    return max(0, _int_or((d or {}).get("reward_pts"), 0)) if d else 0


def cc_first_reward(risk):
    """合约风险等级 → 首通积分（Lv5+ 统一 200；risk<=0 = 0）。"""
    try:
        risk = int(risk)
    except (TypeError, ValueError):
        return 0
    if risk <= 0:
        return 0
    return RW_CC_FIRST_PTS.get(risk, RW_CC_FIRST_TOP_PTS) \
        if risk < RW_CC_FIRST_KEY_TOP else RW_CC_FIRST_TOP_PTS


def cc_first_key(risk):
    """合约首通 key：Lv1..5 各一个 key，Lv5+ 统一 cc:5。"""
    try:
        risk = int(risk)
    except (TypeError, ValueError):
        risk = 1
    return "cc:%d" % max(1, min(risk, RW_CC_FIRST_KEY_TOP))


def difficulty_of(sess):
    """本局难度折算（掉落稀有度权重用）：挑战局 = reward_pts 档位；普通局 =
    stake_num + cc_risk（白色无合约 = 0 = 旧等权口径）。旧会话全字段兜底。"""
    cid = str(sess.get("challengeId") or "")
    if cid and challenge_info(sess):
        return challenge_tier(challenge_reward_pts_of(sess))
    return stake_num(sess) + cc_risk(sess)


def drop_uncommon_pct(difficulty):
    """难度 → 掉落 uncommon 占比 %（base + step × difficulty，封顶 cap）。"""
    try:
        difficulty = max(0, int(difficulty))
    except (TypeError, ValueError):
        difficulty = 0
    return min(RW_DROP_UNCOMMON_CAP,
               RW_DROP_UNCOMMON_BASE + RW_DROP_UNCOMMON_STEP * difficulty)


def is_pure_run(sess):
    """纯净局判定：白色赌注 + 无挑战 + 无合约 + 无道具。高难局 = 非纯净
    （state.pure / 战报标记用；旧会话全字段兜底）。"""
    return (stake_num(sess) == 0 and not challenge_info(sess)
            and not cc_selected(sess) and not item_selected(sess))


def difficulty_reward_keys(sess, conceded=False):
    """本局达成的首通 (key, pts) 列表（纯派生；编排层负责查重发放）。
    认输一律空表。pts<=0 的项不进表（白色赌注没有 key，也不给 stake:0 占位）。"""
    out = []
    if conceded:
        return out
    if sess.get("cleared3"):
        num = stake_num(sess)
        pts = stake_first_reward(num)
        if pts > 0:
            out.append(("stake:%d" % num, pts))
    if str(sess.get("challengeId") or "") and challenge_goal_done(sess):
        pts = challenge_reward_pts_of(sess)
        if pts > 0:
            out.append(("challenge:%s" % sess["challengeId"], pts))
    risk = cc_risk(sess)
    if risk > 0 and int(sess.get("depth") or 0) >= RW_CC_DEPTH_MIN:
        pts = cc_first_reward(risk)
        if pts > 0:
            out.append((cc_first_key(risk), pts))
    return out


# ---------- v4 契约函数（2026-11-18 ROGUE-CC-V4 §5/§11；另一个批次的编排层
# rogue.py _settle_over 按下面的签名调用：这里只定 key 与分值（纯派生 + 纯
# 常量，引擎零 I/O），去重与入账在编排层同一 LOCK+save_state 事务里做） ----------
#
# 重复津贴（bounty）与首通（difficulty_reward_keys）并行：首通查
# rogue_rewards 去重只发一次；bounty **每次达标局都发**（v4 §5.2「高难可刷
# 但不可无脑刷」——只对高难档开放，认输/弃局不发），key 带 bounty: 前缀与
# 首通分开对账。

RW_BOUNTY_STAKE_TOP = 7            # 金赌注 num（重复津贴唯一的赌注档）
RW_BOUNTY_STAKE7_PTS = 150         # 金赌注 +150/次
RW_BOUNTY_CHALLENGE_PTS = {"silver": 80, "gold": 200, "rainbow": 400}
RW_BOUNTY_CC_MIN_RISK = 6          # Lv6 起取消首通改津贴（首通 Lv5 封顶）
RW_BOUNTY_CC_DEPTH_MIN = RW_CC_DEPTH_MIN   # 与首通同一条 depth 线（=4）
RW_BOUNTY_CC_STEP = 20             # +20×风险/次

DECK_MASTERY_PTS = 30              # 牌组精通：16 牌组各首次打穿主局 +30
PURE_REWARD_PTS = 100              # 纯净局首次通关 +100
RW_MILESTONE_DEPTHS = (8, 12, 16)  # 深度里程碑保底道具层（drop:8/12/16）


def challenge_tier_of(sess):
    """当前挑战的 v4 五档档位（normal/bronze/silver/gold/rainbow）：读 chDefs
    快照里当前挑战的 tier 字段（data/rogue_challenges.json 由 v4 挑战批补上；
    challenge_defs 归一化只放行词表内值）。没选挑战 / 快照无 tier / 坏值 =
    "normal"（旧会话零漂移）。"""
    d = challenge_info(sess)
    t = str((d or {}).get("tier") or "") if d else ""
    return t if t in _CH_TIERS else "normal"


def difficulty_bounty_keys(sess, conceded=False):
    """高难重复津贴 (key, pts) 列表（v4 §5.2）：**每次达标局都发，不做引擎
    侧去重**（编排层直接发分，不走 rogue_rewards 查重）。认输恒空表。多个
    来源可同时命中，全部返回：
      cleared3 且金赌注(num==7)   -> ("bounty:stake:7", 150)
      挑战目标达成（chWon 同口径）按档位 -> ("bounty:challenge:<id>", 80/200/400)
      cc_risk>=6 且 depth>=4      -> ("bounty:cc:<risk>", 20×risk)
    """
    out = []
    if conceded:
        return out
    if sess.get("cleared3") and stake_num(sess) == RW_BOUNTY_STAKE_TOP:
        out.append(("bounty:stake:%d" % RW_BOUNTY_STAKE_TOP,
                    RW_BOUNTY_STAKE7_PTS))
    if str(sess.get("challengeId") or "") and challenge_goal_done(sess):
        pts = RW_BOUNTY_CHALLENGE_PTS.get(challenge_tier_of(sess))
        if pts:
            out.append(("bounty:challenge:%s" % sess["challengeId"], pts))
    risk = cc_risk(sess)
    if risk >= RW_BOUNTY_CC_MIN_RISK \
            and int(sess.get("depth") or 0) >= RW_BOUNTY_CC_DEPTH_MIN:
        out.append(("bounty:cc:%d" % risk, RW_BOUNTY_CC_STEP * risk))
    return out


def deck_mastery_key(sess):
    """牌组精通 key（v4 §11.1）：打穿主局（cleared3）的局按开局牌组发
    "deck:<deckId>"（16 牌组各一次，去重由编排层查 rogue_rewards）；
    未打穿 / 旧会话无 deckId = ""。"""
    if not sess.get("cleared3"):
        return ""
    deck_id = str(sess.get("deckId") or "")
    return "deck:%s" % deck_id if deck_id else ""


def pure_reward_key(sess):
    """纯净局奖励 key（v4 §11.2）：cleared3 且纯净局（白赌注+无挑战+无合约
    +无道具，is_pure_run 同一口径）发 "pure"；其余 ""。"""
    return "pure" if sess.get("cleared3") and is_pure_run(sess) else ""


def milestone_drop_keys(sess):
    """深度里程碑保底道具 key 列表（v4 §11.3）：depth ≥ 8/12/16 的层各一个
    ("drop:<n>", n)；不管是否已领——去重由编排层查 rogue_rewards。"""
    depth = int(sess.get("depth") or 0)
    return [("drop:%d" % n, n) for n in RW_MILESTONE_DEPTHS if depth >= n]


# PC 补充包完整化（2026-11-17）：包定义数据驱动（data/rogue_packs.json，15 包 =
# 5 类 × 3 尺寸）。引擎只认字段词表，对具体包名零知识——挂点全文见
# 「Pack 补充包」实现段注释。旧会话/引擎单测（没传 pcfg）回落这套内建三包
# （等权重 400 = P7-5 的均匀三选一口径，零漂移）。
PACK_KIND_VOCAB = ("tarot", "planet", "spectral", "joker", "card")
PACK_SLOTS = 2                 # 每家店的补充包位（Balatro 同款 2 位；Voucher 可加）
PACK_FALLBACK_COST = 4
PACK_FALLBACK_SIZE = 3
PACK_DEF_FALLBACK = {
    "arcane": {"id": "arcane", "name": "奥术包", "desc": "开启后从 3 张塔罗里选 1 张",
               "cost": PACK_FALLBACK_COST, "size": PACK_FALLBACK_SIZE, "choose": 1,
               "kind": "tarot", "weight": 400, "family": "arcane", "icon": "🔮"},
    "celestial": {"id": "celestial", "name": "天界包", "desc": "开启后从 3 张星球里选 1 张",
                  "cost": PACK_FALLBACK_COST, "size": PACK_FALLBACK_SIZE, "choose": 1,
                  "kind": "planet", "weight": 400, "family": "celestial", "icon": "🪐"},
    "spectral": {"id": "spectral", "name": "幻灵包", "desc": "开启后从 2 张幻灵里选 1 张",
                 "cost": PACK_FALLBACK_COST, "size": 2, "choose": 1,
                 "kind": "spectral", "weight": 400, "family": "spectral", "icon": "👻"},
}
FACE_RANKS = (11, 12, 13)
EVEN_RANKS = (10, 8, 6, 4, 2)   # 红队 pin：even={2,4,6,8,10}
ODD_RANKS = (14, 9, 7, 5, 3)    # 红队 pin：odd={3,5,7,9,14}（A 记奇数）

# ---------- P7-4 增强 / 版本 / 蜡封内建兜底（data/rogue_enhancements.json 权威） ----------
# 旧会话（P7-4 上线前开的局）没有 edefs 快照，或数据文件坏行时用这套兜底；数值
# 与 data/rogue_enhancements.json 逐字一致（tests 有漂移校验）。真正新局由
# rogue.py 读文件整包传入，引擎只认 effect/param。
ENH_DEFAULTS = {
    "enhancements": {
        "bonus": {"name": "奖励", "desc": "计分时 +30 筹码",
                  "effect": "chips", "param": {"chips": 30}, "icon": "+"},
        "mult": {"name": "倍率", "desc": "计分时 +4 倍率",
                 "effect": "mult", "param": {"mult": 4}, "icon": "×"},
        "wild": {"name": "万能", "desc": "视为任意花色",
                 "effect": "wild", "param": {}, "icon": "W"},
        "glass": {"name": "玻璃", "desc": "计分时 ×2 倍率；计分后 1/4 概率破碎",
                  "effect": "glass", "param": {"xmult": 2, "destroy": 4}, "icon": "◇"},
        "steel": {"name": "钢铁", "desc": "持有在手时 ×1.5 倍率",
                  "effect": "steel", "param": {"xmult": 1.5}, "icon": "▣"},
        "stone": {"name": "石头", "desc": "+50 筹码；无点数无花色",
                  "effect": "stone", "param": {"chips": 50}, "icon": "石"},
        "gold": {"name": "黄金", "desc": "关底仍在手时 +$3",
                 "effect": "gold_held", "param": {"money": 3}, "icon": "$"},
        "lucky": {"name": "幸运", "desc": "计分时 1/5 概率 +20 倍率、1/15 概率 +$20",
                  "effect": "lucky",
                  "param": {"mult": 20, "mult_denom": 5,
                            "money": 20, "money_denom": 15}, "icon": "?"},
    },
    "editions": {
        "foil": {"name": "闪箔", "desc": "计分时 +50 筹码",
                 "effect": "chips", "param": {"chips": 50}, "rate": 15,
                 "wheel": True, "icon": "F"},
        "holo": {"name": "全息", "desc": "计分时 +10 倍率",
                 "effect": "mult", "param": {"mult": 10}, "rate": 15,
                 "wheel": True, "icon": "H"},
        "poly": {"name": "多彩", "desc": "计分时 ×1.5 倍率",
                 "effect": "xmult", "param": {"xmult": 1.5}, "rate": 15,
                 "wheel": True, "icon": "P"},
        "negative": {"name": "负片", "desc": "不占小丑槽（有效槽位 +1）",
                     "effect": "negative", "param": {}, "rate": 5,
                     "wheel": False, "icon": "N"},
    },
    "seals": {
        "gold": {"name": "金封", "desc": "计分时 +$3",
                 "effect": "seal_gold", "param": {"money": 3}, "icon": "G"},
        "red": {"name": "红封", "desc": "该牌额外重触发 1 次",
                "effect": "seal_red", "param": {"times": 1}, "icon": "R"},
        "blue": {"name": "蓝封", "desc": "关底仍在手时生成最终牌型星球卡",
                 "effect": "seal_blue", "param": {}, "icon": "B"},
        "purple": {"name": "紫封", "desc": "被弃掉时生成一张塔罗",
                   "effect": "seal_purple", "param": {}, "icon": "P"},
    },
}
_SHOP_ED_ORDER = ("foil", "holo", "poly", "negative")
_SHOP_ED_MILLES = 1000          # 商店版本概率分母（千分比，定义见 data 文件）


def enhancement_defs(ecfg):
    """data/rogue_enhancements.json → {enhancements:{}, editions:{}, seals:{}}。
    与 tag_defs/consumable_defs 同纪律：坏行忽略；文件缺项用 ENH_DEFAULTS 兜底
    （数据文件是权威，缺项不会让新局失去该增强语义）。"""
    out = {"enhancements": {}, "editions": {}, "seals": {}}
    if isinstance(ecfg, dict):
        for kind in out:
            rows = ecfg.get(kind) or []
            if isinstance(rows, dict):
                rows = list(rows.values())
            for d in rows:
                if isinstance(d, dict) and d.get("id") and d.get("effect"):
                    out[kind][str(d["id"])] = {
                        "name": str(d.get("name") or d["id"]),
                        "desc": str(d.get("desc") or ""),
                        "effect": str(d["effect"]),
                        "param": dict(d.get("param") or {}),
                        "icon": str(d.get("icon") or ""),
                        "rate": int(d.get("rate") or 0),
                        "wheel": bool(d.get("wheel")),
                    }
    for kind in out:
        for eid, d in ENH_DEFAULTS[kind].items():
            out[kind].setdefault(eid, dict(d))
    return out


def _defs(sess):
    d = sess.get("edefs")
    return d if isinstance(d, dict) and d else ENH_DEFAULTS


def _edef(sess, kind, eid):
    """取一张增强/版本/蜡封定义（旧会话回落内建兜底）。"""
    return ((_defs(sess).get(kind) or {}).get(eid)) or {}


def _eparam(sess, kind, eid, key, default):
    try:
        return int((_edef(sess, kind, eid).get("param") or {}).get(key, default))
    except (TypeError, ValueError):
        return default


def _exmult(sess, kind, eid, default=1.0):
    try:
        return float((_edef(sess, kind, eid).get("param") or {}).get("xmult", default))
    except (TypeError, ValueError):
        return default


def _xmul_bp(mult, pct):
    """P8 乘区基点数整数运算：mult × pct/100，向下取整。
    例：_xmul_bp(2, 175) = 2×175//100 = 3（×1.75）；_xmul_bp(15000, 150) = 22500。
    分数级乘区用它累积 st["score_bp"]（全整数不变量）。"""
    return int(mult) * int(pct) // 100


def _xmul_pct(x):
    """倍率 → 基点数（1.5 → 150，2 → 200）；小数统一四舍五入到整数基点。"""
    return int(round(float(x) * 100))


def _apply_xmult(st, pct):
    """P8 乘区落点（全整数）：
    - pct % 100 == 0（×2/×3 这类整数倍率）→ st["mult"] *= pct // 100，
      显示口径仍是整数倍率；
    - 其余分数级倍率（×1.5/×1.25/×1.75…）→ 累积进 st["score_bp"]
      （初始 10000 = ×1.0），最终分只取整一次。
    返回 "mult"/"bp" 表示落在哪一侧（调用方发事件用，可选）。"""
    pct = int(pct)
    if pct % 100 == 0:
        st["mult"] *= pct // 100
        return "mult"
    st["score_bp"] = _xmul_bp(st.setdefault("score_bp", 10000), pct)
    return "bp"


def _xmult_int(mult, x):
    """整数倍率乘 ×x（1.5 类浮点换算成基点后向下取整），保持全整数不变量。"""
    return _xmul_bp(mult, _xmul_pct(x))



def chip_value(r):
    """牌面筹码：2–10 面值、JQK=10、A=11（§0 冻结）。"""
    if r <= 10:
        return r
    if r <= 13:
        return 10
    return 11


def is_showdown_ante(ante):
    """终局 Boss 位：主局末章（Ante 8）+ 无尽层每 8 章（16/24/32…）。"""
    return ante >= MAIN_ANTES and ante % SHOWDOWN_EVERY == 0


def _round2sig(x):
    """wiki 口径的「保留 2 位有效数字」（返回 int）。实测 wiki 表 Ante 9–16
    八档（110000/560000/7200000/3.0e8/4.7e10/2.9e13/7.7e16/8.6e20）只有
    **向下取整**能逐位对齐（115403→110000 / 565865→560000 / 7.277e6→7200000），
    四舍五入会得 120000/570000/7300000——故按下取整实现，与原版游戏一致。
    引擎零 import：不用 math.log10，按十进制位数缩放。x 非（正有限 float）
    时原样返回（封顶在 _endless_base 做）。"""
    if not (x > 0) or x != x or x == float("inf") or x == float("-inf"):
        return x
    m = x
    e = 0
    while m >= 10.0:
        m /= 10.0
        e += 1
    while m < 1.0:
        m *= 10.0
        e -= 1
    return int(m * 10.0) * 10 ** (e - 1)


def _endless_base(ante):
    """原版无尽曲线的小盲基数（balatrowiki Blinds 页公式，2026-11-18 v4 起
    启用）：50000 × f^n，n = ante-8，f = 1.6 + (0.75·n)^(1+0.2·n)，保留
    2 位有效数字。Ante 39 起 50000·f^n 超出 double 上限（wiki：Ante 39 溢出
    naneinf、原版就此到顶），float 计算包 OverflowError、inf/nan 一并封顶
    _ENDLESS_REQ_CAP，本站继续可玩但不造 NaN。"""
    n = ante - MAIN_ANTES
    try:
        f = 1.6 + (0.75 * n) ** (1 + 0.2 * n)
        raw = 50000.0 * f ** n
    except OverflowError:
        raw = 0.0
    if not (raw > 0) or raw != raw or raw == float("inf"):
        return _ENDLESS_REQ_CAP
    return _round2sig(raw)


def blind_req(ante, blind_no, boss_x=None):
    """本关目标分：主局 Ante 1~8 = Balatro 真实表；Ante 9+ 无尽层 = 原版
    无尽公式（见 _BASE_BLINDS 注 / _endless_base；v4 起 2.5× 旧口径废弃）：
    小盲基数 round2sig(50000·f^n)，大盲 round2sig(1.5×基数)、Boss
    round2sig(2×基数)。全部结果再乘 BLIND_MULT（P1-4 血量标定旋钮）。
    boss_x = Boss 词条血量系数（P7-2）：给定则以本章基础值（小盲=1×）整体
    替换 Boss 段系数——默认 Boss 是 2×（已烘进曲线值 600/1600/4000/10000…），
    The Wall=4、The Needle=1、The Violet Vessel=6；None 走原曲线。boss_x
    覆盖语义不变（基数×boss_x×BLIND_MULT，不再 round2sig——原口径如此）。"""
    if boss_x is None:
        if ante <= MAIN_ANTES:
            return int(_BASE_BLINDS[ante - 1][blind_no] * BLIND_MULT)
        base = _endless_base(ante)
        mult = (1.0, 1.5, 2.0)[blind_no] if 0 <= blind_no <= 2 else 1.0
        if mult != 1.0:
            base = _round2sig(base * mult)
        return int(base * BLIND_MULT)
    base = (_BASE_BLINDS[ante - 1][0] if ante <= MAIN_ANTES
            else _endless_base(ante))
    return int(base * boss_x * BLIND_MULT)


def hand_levels_initial():
    return {t: {"chips": c, "mult": m} for t, (c, m) in HAND_TABLE.items()}


def ensure_hand_levels(sess):
    """旧会话兼容：HAND_TABLE 扩牌型后，老会话的 handLevels/handLevelNums
    只有旧键（2026-11-15 线上实测：f690ddb 加五条等秘密牌型后，旧会话打出
    五条/用星球升级会 KeyError 500）。会话载入时补缺失键——现值=基础值、
    等级号=1——保证所有直接下标访问都有兜底。返回 sess 便于链式调用。"""
    levels = sess.get("handLevels")
    if not isinstance(levels, dict):
        levels = sess["handLevels"] = hand_levels_initial()
    for t, lv in hand_levels_initial().items():
        if not isinstance(levels.get(t), dict):
            levels[t] = dict(lv)
    nums = sess.get("handLevelNums")
    if isinstance(nums, dict):
        for t in TYPE_KEYS:
            nums.setdefault(t, 1)
    return sess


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


# ---------- 物理牌身份与牌面持久化 ----------

def _card_key(c):
    return c.get("cid") or "%d:%d" % (int(c["r"]), int(c["s"]))


def _removed_n(m):
    """兼容旧存档按同点同花累计的销毁数，新存档每个 cid 只销毁一张"""
    if not isinstance(m, dict):
        return 0
    return max(int(m.get("removed_n") or 0), int(bool(m.get("removed"))))


def _card_bases(sess):
    return [dict(c) for c in base_cards(sess)] + list(sess.get("extraCards") or [])


def ensure_card_ids(sess):
    """旧局按存续牌分配独立身份，未分配的身份才是永久销毁牌

    老版本销毁记在可变牌面上，removed/removed_n 不能直接对应物理身份；
    先匹配手牌、牌堆和弃牌堆的牌面，剩余身份对应改过牌面的牌
    """
    legacy = not sess.get("cardIds")
    if legacy:
        old = sess.get("cardMods") or {}
        for n, c in enumerate(sess.get("extraCards") or [], 1):
            c["cid"] = "x:%d" % n
        mods = {}
        for c in _card_bases(sess):
            face = "%d:%d" % (int(c["r"]), int(c["s"]))
            m = dict(old.get(face) or {})
            m.pop("removed_n", None)
            m.pop("removed", None)
            if m:
                mods[c["cid"]] = m
        sess["cardMods"] = mods
    cards = [c for key in ("hand", "deck", "discardPile")
             for c in (sess.get(key) or [])]
    missing = [c for c in cards if not c.get("cid")]
    if not legacy and not missing:
        return
    mods = sess["cardMods"]
    used = {c["cid"] for c in cards if c.get("cid")}
    available = [c for c in _card_bases(sess)
                 if c["cid"] not in used and not (mods.get(c["cid"]) or {}).get("removed")]
    pending = []
    for c in missing:
        match = next((i for i, base in enumerate(available)
                      if (base["r"], base["s"]) == (c["r"], c["s"])), None)
        if match is None:
            pending.append(c)
        else:
            c["cid"] = available.pop(match)["cid"]
    for c in pending:
        c["cid"] = available.pop(0)["cid"]
    bases = {c["cid"]: c for c in _card_bases(sess)}
    for c in missing:
        m = dict(mods.get(c["cid"]) or {})
        base = bases[c["cid"]]
        for k in ("r", "s"):
            if c[k] != base[k]:
                m[k] = c[k]
        for k in ("enh", "seal", "ed", "debuff"):
            if c.get(k):
                m[k] = c[k]
            elif m.get(k):
                c[k] = m[k]
        if m:
            mods[c["cid"]] = m
    if legacy:
        for c in available:
            mods[c["cid"]] = {"removed": True, "removed_n": 1}
        sess["cardIds"] = True


def _card_mod(sess, c):
    return (sess.get("cardMods") or {}).get(_card_key(c)) or {}


def _apply_card_mods(sess, c):
    """把当前牌面贴到稳定身份上，销毁牌由调用方过滤"""
    m = _card_mod(sess, c)
    for k in ("r", "s", "enh", "seal", "ed", "debuff"):
        if k in m:
            c[k] = m[k]
    return c


def _set_card_mod(sess, c, key, val):
    """写单张物理牌的牌面，花色 0 也是有效值"""
    k = _card_key(c)
    mods = sess.setdefault("cardMods", {})
    m = dict(mods.get(k) or {})
    if val or key in ("r", "s"):
        m[key] = val
    else:
        m.pop(key, None)
    if m:
        mods[k] = m
    else:
        mods.pop(k, None)


def _remove_card_forever(sess, c):
    """永久销毁这一张物理牌，不连带同点同花副本。
    J2 Canio：人头牌销毁计入 destroyedFaces（Pareidolia 不参与——销毁的是
    实际人头牌）。"""
    sess.setdefault("cardMods", {})[_card_key(c)] = {"removed": True, "removed_n": 1}
    try:
        if _is_face(c, False):
            sess["destroyedFaces"] = int(sess.get("destroyedFaces") or 0) + 1
    except (KeyError, TypeError):
        pass
    pile = sess.get("discardPile")
    if pile:
        for i, x in enumerate(pile):
            if _card_key(x) == _card_key(c):
                del pile[i]
                break


def deck_total(sess):
    """本局基础牌（普通 52 / 废弃 40 / 棋盘 52 / 混沌 52）+ 隐生副本
    − 已永久销毁的物理牌。旧会话无 deckBuild = 52（零漂移）。"""
    ensure_card_ids(sess)
    return (len(base_cards(sess)) + len(sess.get("extraCards") or [])
            - cards_removed(sess))


def cards_removed(sess):
    """P9 Erosion：本局已永久销毁的牌张数"""
    ensure_card_ids(sess)
    return sum(_removed_n(m) for m in (sess.get("cardMods") or {}).values())


def _new_deck(sess, extra):
    """按稳定身份重建整副牌，牌面改造与副本跨关持久。D2 起基础牌由
    base_cards(sess) 生成（牌堆构成改造），普通牌组与旧口径逐位一致。"""
    ensure_card_ids(sess)
    out = []
    cards = [dict(c) for c in base_cards(sess)]
    rng = _Rng(sess["seed"], "deck", extra)
    for i in range(len(cards) - 1, 0, -1):
        j = rng.draw() % (i + 1)
        cards[i], cards[j] = cards[j], cards[i]
    for c in cards:
        c["cid"] = _card_key(c)
        if not _card_mod(sess, c).get("removed"):
            out.append(_apply_card_mods(sess, c))
    taken = sess.get("extraCards") or []
    if taken:
        for c in taken:
            if not _card_mod(sess, c).get("removed"):
                out.append(_apply_card_mods(sess, dict(c)))
        rng = _Rng(sess["seed"], "deckextra", extra)
        for i in range(len(out) - 1, 0, -1):
            j = rng.draw() % (i + 1)
            out[i], out[j] = out[j], out[i]
    return out


def _is_stone(c):
    return (c.get("enh") or "") == "stone"


def _is_wild(c):
    return (c.get("enh") or "") == "wild"


def _card_suits(c, smeared=False):
    """牌的有效花色集合：石头 = 无；万能 = 四色皆可；普通 = 本身花色。
    P9 Smeared Joker（smeared=True）：♥(1)/♦(3) 并为一组 1，♠(0)/♣(2)
    并为一组 0；万能视为两组皆可。只用于同花/四花色判定。"""
    if _is_stone(c):
        return ()
    if _is_wild(c):
        return (0, 1) if smeared else (0, 1, 2, 3)
    s = int(c["s"])
    return ((s % 2,) if smeared else (s,))


def _gap_straight(rs):
    """P9 Shortcut：跳点顺子判定。rs = 升序点数列表。
    相邻差 1~2 即成立；A 可作 14 或 1（含 A 时两种解释都试）。
    去重后长度必须与输入一致（顺子不允许重复点数）。"""
    if len(set(rs)) != len(rs):
        return False

    def ok(v):
        return all(1 <= v[i + 1] - v[i] <= 2 for i in range(len(v) - 1))

    if ok(rs):
        return True
    if 14 in rs:
        low = sorted(1 if x == 14 else x for x in rs)
        return ok(low)
    return False



# ---------- Boss 词条（P7-2：数据驱动，引擎只认 effect 词表与 param 键） ----------

_TYPE_CN = {"high_card": "高牌", "pair": "对子", "two_pair": "两对",
            "trips": "三条", "straight": "顺子", "flush": "同花",
            "full_house": "葫芦", "quads": "四条", "straight_flush": "同花顺"}


def _boss_fx(sess):
    """当前盲注的 Boss 词条定义（非 Boss 关 / 池空 / 旧会话 / 已用免疫道具返回 {}）。"""
    if sess.get("bossMuted"):
        return {}
    bid = sess.get("boss") or ""
    if not bid:
        return {}
    d = (sess.get("bossDefs") or {}).get(bid) or {}
    return d if d.get("effect") else {}


def _boss_msg(fx, text):
    """词条拒绝文案：带词条名（服务端原样回给前端，玩家要看得懂）。"""
    return "%s：%s" % (fx.get("name") or "Boss 词条", text)


# ---------- 多阶段 Boss（v4，2026-11-18 ROGUE-CC-V4 §9；无尽专属词条 phases） ----------
#
# 规则（§9.2 拍板）：总血量 = 当前 Boss 目标分（blindReq，原版无尽曲线 ×
# Stake/挑战/CC 加压后的总值），不额外膨胀；ceil 均分 n 段；每手最多打掉
# 当前一段、溢出伤害不结转；打完一段进下一段（Boss 词条效果不变）；CC 的
# boss_scale / all_blind_scale 在拆分前乘总算（stake_blind_req 先算总目标，
# _sync_boss_phases 在其后拆段）。战前二选一（§9.3）：迎战多阶段（打 n 段，
# phaseClears 计数由引擎记，额外奖励发放由编排层做）或放弃分段按普通 Boss
# 打（boss_phase_skip）。Boss 盲注本身不可跳过（skip_blind 口径不变）。

def boss_phases(sess):
    """当前 Boss 的分段数（v4 词条 phases）：词条缺失/坏参/被免疫（静音键、
    Chicot 等）/非 Boss 关/非当前词条 = 0。段数夹在 2..max(2,
    effective_hands(sess))——手数不够时缩段数，不允许不可打局面（The Needle
    等 hands=1 词条与多阶段互斥不进池，但挑战/CC/小丑仍可能把手数压低，
    这里兜底；jcfg 不可得，手数上限不含小丑 mod.hands 一项）。"""
    if sess.get("bossMuted"):
        return 0
    d = _boss_bdef(sess, sess.get("boss") or "")
    if d.get("effect") != "phases":
        return 0
    try:
        n = int((d.get("param") or {}).get("n", 0))
    except (TypeError, ValueError):
        return 0
    if n < 2:
        return 0
    return max(2, min(n, max(2, effective_hands(sess, None))))


def _per_phase_req(sess):
    """多阶段 Boss 的每段目标 = 总目标 ceil 均分（Stake/挑战/CC 加压已乘在
    sess.blindReq 总值上，拆段在其后——加压只放大总目标，不改分段方式）。"""
    req = max(0, int(sess.get("blindReq") or 0))
    n = max(1, int(sess.get("bossPhases") or 1))
    return (req + n - 1) // n


def _sync_boss_phases(sess):
    """多阶段 Boss 的会话字段同步（盲注开始 / 重骰换 Boss / 词条免疫失效后
    调用，均在本关出牌前）：当前 Boss 带 phases 词条且未被免疫 → 初始化
    bossPhases/bossPhase/bossPhaseLeft/bossPhaseSkipped；否则清掉全部段字段
    （旧会话/普通 Boss/小盲大盲无这些键 = 零漂移）。返回 sess 便于链式调用。"""
    n = boss_phases(sess)
    if n >= 2:
        sess["bossPhases"] = n
        sess["bossPhase"] = 1
        sess["bossPhaseLeft"] = _per_phase_req(sess)
        sess["bossPhaseSkipped"] = False
    else:
        for k in ("bossPhases", "bossPhase", "bossPhaseLeft",
                  "bossPhaseSkipped"):
            sess.pop(k, None)
    return sess


def _count_phase_clear(sess):
    """v4 多阶段 Boss 迎战计数：完整打完全部段且非放弃时 phaseClears +1
    （Mr. Bones 保命过关也算打赢；放弃/被免疫清段后走普通判定的不算）。
    旧会话/普通 Boss 无键零漂移。"""
    if int(sess.get("bossPhases") or 0) >= 2 \
            and not sess.get("bossPhaseSkipped"):
        sess["phaseClears"] = int(sess.get("phaseClears") or 0) + 1


def boss_phase_skip(sess, jcfg=None):
    """v4 多阶段 Boss 战前二选一：放弃分段，本关按普通 Boss 打（roundScore
    ≥ blindReq 判定；不拿迎战额外奖励）。门禁：phase=='blind'、当前 Boss
    是多阶段且没放弃过、本关还没出/弃过牌；否则 raise ValueError（文案给
    人看）。Boss 盲注整体仍不可跳过（skip_blind 口径不变）——这里只是把
    分段规则退回普通血条，进度不白嫖。jcfg 保留同签名（当前不用）。"""
    if sess.get("phase") != "blind":
        raise ValueError("当前不在盲注阶段")
    if int(sess.get("bossPhases") or 0) < 2:
        raise ValueError("当前 Boss 不是多阶段词条，没有分段可放弃")
    if sess.get("bossPhaseSkipped"):
        raise ValueError("本关已经放弃过分段了")
    if _blind_touched(sess):
        raise ValueError("本关已经出过牌或弃过牌，不能再放弃分段")
    sess["bossPhases"] = 0
    sess["bossPhaseSkipped"] = True
    sess.pop("bossPhase", None)
    sess.pop("bossPhaseLeft", None)
    return sess


def _play_combos(n, cap=5):
    """生成 1..cap 张的全部出牌下标组合（升序）。手牌可能被 The Serpent 垫大
    （恒抽 3 张可超上限），旧的 2^n 掩码全枚举会爆炸——改按组合数枚举，
    语义不变（每手仍只许出 ≤5 张）。"""
    for k in range(1, min(cap, n) + 1):
        idx = list(range(k))
        while True:
            yield tuple(idx)
            i = k - 1
            while i >= 0 and idx[i] == i + n - k:
                i -= 1
            if i < 0:
                break
            idx[i] += 1
            for j in range(i + 1, k):
                idx[j] = idx[j - 1] + 1


def no_legal_play(sess, jcfg):
    """当前手牌是否**真的**一手都打不出去（给前端「认输并结算」的提示用）。

    2026-11-17 用户拍板后口径变了：The Eye/Mouth 的异型/重复牌型不再硬拒绝，
    改成「打出＝0 分空过」（play_hand → _void_hand），所以这两种词条永远有牌可出，
    不再算死局。剩下会真卡的只有两处：
      · The Psychic：每手必须正好 5 张，手牌 <5 张就一手都打不了；
      · C1 挑战 ban_hand_types：禁用牌型仍硬拒绝，剩下的组合全是禁用型才卡死。
    外加「手牌被销毁类效果清空」（无牌可出）。
    2026-11-15 的老口径（The Mouth 锁型 + 弃牌用完 → 服务端拒绝一切出牌）已随
    0 分空过上线而消失。不把消耗品算进来——塔罗/幻灵仍可能改牌（只影响提示，
    现在提示也只在这种真死局时出现）。"""
    if sess.get("phase") != "blind" or int(sess.get("hands") or 0) <= 0:
        return False
    if not (sess.get("hand") or []):
        return True                       # 手牌被销毁类效果清空（无牌可出）
    if int(sess.get("discards") or 0) > 0:
        return False                      # 还有弃牌可换牌，不算死局
    banned = _challenge_banned(sess, "ban_hand_types")
    eff = _boss_fx(sess).get("effect")
    if eff != "psychic" and not banned:
        return False                      # 其余词条：想打就能打（最差 0 分空过）
    hand = sess.get("hand") or []
    ff = _four_fingers(sess, jcfg)
    sm = _smeared(sess, jcfg)
    sc = _shortcut(sess, jcfg)
    n = len(hand)
    for combo in _play_combos(n):
        played = [hand[i] for i in combo]
        if eff == "psychic" and len(played) != 5:
            continue
        htype, _ = hand_type(played, ff, sm, sc)
        if htype in banned:
            continue                      # C1：禁用牌型不算合法出牌
        return False
    return True


def _leaf_active(sess):
    """Verdant Leaf 的「全牌削弱」当前是否生效：本关卖掉 1 张小丑即解除
    （wiki 原文 until 1 Joker sold；soldAtBlind = 本关开始时的 jokersSold
    基线，_advance_blind/new_session 记录）。静音键下的词条视为不生效。"""
    fx = _boss_fx(sess)
    if fx.get("effect") != "leaf":
        return False
    return int(sess.get("jokersSold") or 0) <= int(sess.get("soldAtBlind") or 0)


def _is_debuffed(sess, c, jcfg=None):
    """P8 削弱判定（Balatro 语义）：Goad/Head/Window/Club 按花色、Plant 按
    人头牌；B8 增 The Pillar（本 Ante 已打过的牌）与 Verdant Leaf（全牌削弱
    直到卖 1 张小丑）。石头牌无点数无花色 = 永不被花色/人头词条削（Leaf 全削
    不豁免——wiki 原文 all cards）；万能牌视为任意花色 → 被任一花色词条削。
    削弱只影响数值/触发，不影响牌型判定（hand_type 不看本函数）。
    P10b：Pareidolia 在场时 The Plant 按「所有人头」削（所有非石头牌）。"""
    fx = _boss_fx(sess)
    eff = fx.get("effect")
    # C2 Double or Nothing：打过的牌永久削弱（cardMods[cid].debuff，跨关持久）
    if bool(c.get("debuff")) or bool(_card_mod(sess, c).get("debuff")):
        return True
    if eff == "debuff_face":
        return (not _is_stone(c)) and _is_face(
            c, _pareidolia(sess, jcfg) if jcfg is not None else False)
    if eff == "debuff_suit":
        if _is_stone(c):
            return False
        try:
            suit = int((fx.get("param") or {}).get("suit", -1))
        except (TypeError, ValueError):
            return False
        return _is_wild(c) or int(c["s"]) == suit
    if eff == "leaf":
        return _leaf_active(sess)
    if eff == "pillar":
        # 只削弱本 Ante 此前打过的物理牌，同面副本各有 cid
        return str(c.get("cid") or "") in set(sess.get("antePlayed") or [])
    return False


def _pick_boss(sess, exclude="", salt="boss"):
    """抽本 ante 的 Boss 词条：seed + blindIndex 派生（不读系统随机）；
    同一词条不重复出现直到池内其他词条都出过（exhaustion，bossSeen 记已出
    列表，池轮完清空重抽）。P8：param.min_ante 限制词条最早出现的 Ante
    （未到 Ante 时该词条不进候选，也不进 exhaustion 计数）。
    B8（2026-11-17）：普通词条与终局词条（showdown=true）分池——终局位
    （Ante 8 与无尽层每 8 章）只在终局池里抽，其余 Ante 只在普通池里抽。
    无池（bcfg 未传 / 旧会话）或该池位为空（旧快照无终局词条）返回 ""。

    2026-11-16：exclude = 重骰时排除当前词条（保证换一张，池只剩它时除外）；
    salt 区分随机流——"bossnext" 是进 Ante 时的预告抽取，"bossrr" 是花钱重骰。
    C1：force_boss 强制词条（在 bossDefs 且已过 min_ante 即生效，不分池——
    挑战是整套规则包，「每个 Ante 都出同一条」的承诺优先于终局结构）。"""
    defs = sess.get("bossDefs") or {}
    ante = int(sess.get("ante") or 1)
    showdown = is_showdown_ante(ante)
    banned = _challenge_banned(sess, "ban_bosses")     # C2：挑战禁 Boss 词条
    pool = []
    for bid in sorted(defs):
        d = defs[bid] if isinstance(defs[bid], dict) else {}
        if bool(d.get("showdown")) != showdown:
            continue                    # B8：终局/普通分池，互不串池
        if bid in banned:
            continue                    # C2：本局禁抽的词条（Mad World 等）
        if ante >= _boss_min_ante(d):
            pool.append(bid)
    if not pool:
        return ""
    # C1 挑战：force_boss 强制每个 Ante 都出同一条词条（id 在 bossDefs 即生效，
    # 不分池也不吃 min_ante——挑战数据自己决定要不要压低出现的 Ante；不进
    # exhaustion、不消耗随机流——重骰已随之关闭，见 can_reroll_boss）。
    forced = challenge_force_boss(sess)
    if forced and forced in defs and forced not in banned:
        return forced
    seen = [b for b in (sess.get("bossSeen") or []) if b in pool]
    avail = [b for b in pool if b not in seen]
    if not avail:
        seen = []
        avail = list(pool)
    if exclude:
        cand = [b for b in avail if b != exclude]
        if cand:
            avail = cand
    bid = avail[rand(sess["seed"], salt, sess["blindIndex"], 0) % len(avail)]
    if bid not in seen:
        seen = seen + [bid]
    sess["bossSeen"] = seen
    return bid


# ---------- Boss 重骰 / 免疫（2026-11-16「把决策权还给玩家」批） ----------
# 背景：玩家反馈「能玩多久取决于多久碰到失效词条」，因为词条既看不到也动不了。
# 这三件事都不碰计分数值，只把「带什么牌进 Boss、要不要花钱换一张」变成决策：
#   ① 进 Ante 就预告本 Ante 的 Boss（_advance_blind / new_session 里的 bossNext）
#   ② 花钱重骰（下面两个函数） ③ 幻灵「静音键」让本关词条失效（use_consumable）

def boss_reroll_cost(sess):
    """本 Ante 下一次重骰的价格：$15 起，每用一次 +$10；持有 Director's Cut/
    Retcon（boss_reroll param.cost）时取更低者（Balatro：每次 $10 钉死）。
    T2 Boss 标签的免费重骰（bossFreeRerolls）优先，价格 $0。"""
    if int(sess.get("bossFreeRerolls") or 0) > 0:
        return 0
    base = REROLL_BOSS_BASE + REROLL_BOSS_STEP * int(sess.get("bossRerolls") or 0)
    for vid in _vouchers(sess):
        d = _vdefs(sess).get(vid) or {}
        if d.get("effect") != "boss_reroll":
            continue
        try:
            c = int((d.get("param") or {}).get("cost", 0))
        except (TypeError, ValueError):
            continue
        if c > 0:
            base = min(base, c)
    return base


def can_reroll_boss(sess):
    """重骰「下一关 Boss」的可用性（单一口径，前端只读这个布尔）。

    **只能在商店里、进 Boss 关之前换**（2026-11-17 用户拍板）：原来 phase='blind'
    也允许，但 Boss 关一进去，手数/弃牌数/已发手牌都按**旧词条**定格在会话里
    （_advance_blind 一次算好），关内重骰只重算目标分 → 旧词条的手数/弃牌/发牌
    残留 + 新词条效果同时生效（实测 The Needle 换掉后仍只剩 1 手、The Water
    换掉后弃牌还是 0、The Manacle 换掉后手牌上限 8 却只发 7 张）。
    商店里换的是**预告** bossNext（小盲/大盲关的商店都看得见），进关时
    _advance_blind 消费它并一次性算好手数/弃牌/发牌，零残留。Balatro 同款。
    挑战 force_boss 固定词条 → 恒 False；没预告（打完 Boss 的商店）→ 无可换。"""
    if sess.get("phase") != "shop":
        return False
    if challenge_force_boss(sess):
        return False
    if not str(sess.get("bossNext") or ""):
        return False                  # 没有待打的 Boss（如打完 Boss 的商店）
    if int(sess.get("bossFreeRerolls") or 0) > 0:
        return True                  # T2 Boss 标签：免费额外重骰
    return int(sess.get("bossRerolls") or 0) < (
        REROLL_BOSS_MAX + voucher_sum(sess, "boss_reroll", "extra"))


def reroll_boss(sess):
    """花钱重骰**下一关**的 Boss 预告（bossNext）→ {cost,from,to,left}。

    盲掷：换完立刻下发新词条，不满意可以再花一次（价格递增）。新词条不含当前
    那张（池里只剩它时除外）。**只改 bossNext**，不碰 blindReq / hands / discards
    —— 那些在进关时（_advance_blind）按新词条一次性算，所以不会「两个词条都生效」
    （2026-11-17 用户拍板；关内重骰的旧口径已废，见 can_reroll_boss 注）。"""
    if sess.get("phase") != "shop":
        raise ValueError("Boss 词条只能在进关前换（打完小盲/大盲的商店里）")
    if challenge_force_boss(sess):
        raise ValueError("挑战已固定本局 Boss，不能重骰")
    old = str(sess.get("bossNext") or "")
    if not old:
        raise ValueError("现在没有待打的 Boss 预告可以换")
    used = int(sess.get("bossRerolls") or 0)
    free = int(sess.get("bossFreeRerolls") or 0)
    limit = REROLL_BOSS_MAX + voucher_sum(sess, "boss_reroll", "extra")
    if free <= 0 and used >= limit:
        raise ValueError("本 Ante 只能重骰 %d 次，已经用完了" % limit)
    cost = boss_reroll_cost(sess)
    have = int(sess.get("money") or 0)
    if have < cost:
        raise ValueError("钱不够：重骰 Boss 要 $%d（现有 $%d）" % (cost, have))
    sess["money"] = have - cost
    if free > 0:
        sess["bossFreeRerolls"] = free - 1   # T2 Boss 标签：免费重骰不占次数
    else:
        sess["bossRerolls"] = used + 1
    sess["bossNext"] = _pick_boss(sess, exclude=old, salt="bossrr")
    return {"cost": cost, "from": old, "to": sess["bossNext"],
            "left": max(0, limit - int(sess.get("bossRerolls") or 0))}


# ---------- 标签（P7-1：数据驱动，引擎只认 effect 词表与 param 键） ----------

def tag_defs(tcfg):
    """data/rogue_tags.json 的 {id: def} 整包 → 会话快照 {id:{name,desc,effect,
    param,min_ante,weight}}。与 rogue.py 的 _load_tcfg 同纪律：坏行忽略，池空 =
    无标签可抽。min_ante/weight 是抽取规则字段（T2），param 是效果参数。"""
    out = {}
    for d in (tcfg or {}).values():
        if isinstance(d, dict) and d.get("id") and d.get("effect"):
            try:
                min_ante = max(1, int(d.get("min_ante") or 1))
            except (TypeError, ValueError):
                min_ante = 1
            try:
                weight = int(d.get("weight"))
            except (TypeError, ValueError):
                weight = 1
            weight = max(0, weight)
            out[str(d["id"])] = {"name": str(d.get("name") or d["id"]),
                                 "desc": str(d.get("desc") or ""),
                                 "effect": str(d["effect"]),
                                 "param": dict(d.get("param") or {}),
                                 "min_ante": min_ante,
                                 "weight": weight}
    return out


def _tag_def(sess, tid):
    return (sess.get("tagDefs") or {}).get(tid) or {}


def _tags(sess):
    return sess.get("tags") or []


def _tag_effect(sess, tid):
    return _tag_def(sess, tid).get("effect") or ""


# ---------- 消耗品（P7-3：星球/塔罗；数据驱动，引擎只认 effect 词表） ----------

def consumable_defs(ccfg):
    """data/rogue_consumables.json（{meta, planets:[...], tarots:[...],
    spectrals:[...]}）或平铺列表 → 会话快照 {id:{name,desc,kind,effect,param,
    icon,weight,requires}}。坏行忽略（同 tag_defs 纪律）；池空 = 商店不卖
    消耗品、补充包不开。

    S2 新增两个可选字段（数据驱动，服务端权威）：
      weight   补充包内容池出现权重（缺省 1；Spectral 包里 The Soul / Black
               Hole 照 wiki 0.3% 标 3，其余幻灵 62——见数据文件 meta）
      requires {joker_rarity:"legendary"} 池依赖：该稀有度小丑池为空时本卡
               休眠（不进商店/补充包/起始注入，见 _cons_available）"""
    rows = []
    if isinstance(ccfg, dict):
        if "planets" in ccfg or "tarots" in ccfg or "spectrals" in ccfg:
            rows.extend(ccfg.get("planets") or [])
            rows.extend(ccfg.get("tarots") or [])
            rows.extend(ccfg.get("spectrals") or [])
        elif "id" in ccfg and "effect" in ccfg:       # 单条定义
            rows.append(ccfg)
        else:                                        # 已归一 {id: def}
            rows.extend(v for v in ccfg.values() if isinstance(v, dict))
    elif isinstance(ccfg, (list, tuple)):
        rows = list(ccfg)
    out = {}
    for d in rows:
        if isinstance(d, dict) and d.get("id") and d.get("effect"):
            w = d.get("weight")
            try:
                weight = 1 if w is None else max(0, int(w))
            except (TypeError, ValueError):
                weight = 1
            req = d.get("requires")
            out[str(d["id"])] = {"name": str(d.get("name") or d["id"]),
                                 "desc": str(d.get("desc") or ""),
                                 "kind": str(d.get("kind") or "tarot"),
                                 "effect": str(d["effect"]),
                                 "param": dict(d.get("param") or {}),
                                 "icon": str(d.get("icon") or ""),
                                 "weight": weight,
                                 "requires": dict(req)
                                 if isinstance(req, dict) else {}}
    return out


def _cdefs(sess):
    d = sess.get("cdefs")
    return d if isinstance(d, dict) else {}


def _cpool(sess):
    """本局消耗品池（按 id 排序，与文件行序无关）；旧会话无 cdefs = 空池。
    注意：这是「存在性」池（含休眠卡）；可生成池走 _kind_pool/_shelf_pool。"""
    return sorted(_cdefs(sess).keys())


def _cons_available(sess, cid):
    """消耗品当前是否可生成（S2 数据驱动 requires）：
    requires.joker_rarity 指定的稀有度小丑池为空 → 休眠（不进包/货架/注入）。
    未知 requires 键忽略（词表外不拦，数据先行）；无 jokerRarities 字段的
    旧会话按「空池」处理——现网无传奇卡，The Soul 的正确表现就是休眠。"""
    req = (_cdefs(sess).get(str(cid or "")) or {}).get("requires") or {}
    rarity = str(req.get("joker_rarity") or "")
    if rarity:
        if effective_joker_slots(sess) <= 0:   # Jokerless 等 0 槽挑战：不生成
            return False
        counts = sess.get("jokerRarities") or {}
        try:
            return int(counts.get(rarity) or 0) > 0
        except (TypeError, ValueError):
            return False
    return True


def _cons_banned(sess, cid):
    return str(cid or "") in _challenge_banned(sess, "ban_consumables")


def _kind_pool(sess, kind):
    """某一 kind 的**可生成**消耗品 id 池（P7-5 补充包分类型用；S2 起过滤
    休眠卡与挑战 ban_consumables）；kind 空 = 全部。"""
    ids = _cpool(sess) if not kind else sorted(
        cid for cid, d in _cdefs(sess).items() if (d.get("kind") or "") == kind)
    return [cid for cid in ids
            if _cons_available(sess, cid) and not _cons_banned(sess, cid)]


def _shelf_pool(sess):
    """$3 单张货架池：只出星球/塔罗，幻灵只从幻灵包出（P7-5）。
    D2 幽灵牌组（shop_spectral）：幻灵卡也可出现在单张货架。
    S2：休眠卡（requires 未满足）与挑战 ban_consumables 一并过滤。"""
    kinds = ("planet", "tarot", "spectral") if deck_flag(sess, "shop_spectral") \
        else ("planet", "tarot")
    return sorted(cid for cid, d in _cdefs(sess).items()
                  if (d.get("kind") or "") in kinds
                  and _cons_available(sess, cid)
                  and not _cons_banned(sess, cid))


# ---------- Pack 补充包（PC，2026-11-17；数据驱动，定义在 data/rogue_packs.json，
# 服务端开局整包传入 new_session(pcfg=…)——引擎对具体包名零知识，只认字段词表） ----------
#
# 包定义字段词表（引擎全部认得的具体语义就这些；词表外字段忽略）：
#   id/name/desc/icon    元信息（id 是会话内引用键；name/desc/icon 给人看）
#   cost                 购入价 $（走 discounted_cost 全场折扣/赌注加价 +
#                        Voucher pack_cost 加算）
#   size                 开包含张数（必满额 + Voucher pack_size 加算）
#   choose               最多可选张数（Normal/Jumbo=1、Mega=2；可以少拿，
#                        拿的张数 < choose 也计一次 packsSkipped——wiki Red
#                        Card 口径「skipping a Mega pack after having chosen」）
#   kind                 内容池类型 tarot|planet|spectral|joker|card（词表外
#                        kind 的包不上架——数据先行，补词表即亮）
#   weight               货架出现权重（整数；0 = 不上架；与 Voucher kind_weight
#                        按内容 kind 相乘）
#   family               Voucher pack_mix/pack_planet_first 的匹配键（尺寸变体
#                        与基础版同 family，Omen Globe 对全系生效）
#   first_run            true = 每局第一家商店（shopNo==1）的包位 0 必出本包
#                        （wiki：first pack in each run is always a Normal
#                        Buffoon Pack；池不足时自动跳过）
#
# 会话字段（PC 规范化；旧会话字段由 rogue._sessions 载入时迁移，引擎读取全部
# 兼容旧形状）：
#   pdefs             {id:{id,name,desc,cost,size,choose,kind,weight,family,
#                     icon,first_run?}}  包池快照（开局定格；旧存档无此字段 =
#                     内建三包兜底 PACK_DEF_FALLBACK，均匀三选一零漂移）
#   shopPacks         [{key:包id, items:[{cid}|{card}]}...]  本店包位（基础 2 位
#                     + Voucher pack_slots；key 空 = 该位没刷出包）；重掷不刷新
#                     （Balatro 同款），买走的位 items 清空、本店不再补
#   pendingPack       [item...]  已购未选的包内容（item = {"cid":消耗品id} 或
#                     {"card":{r,s}}）；待选期间不许离店（next/cashout 拒绝）
#   pendingPackKind   str  待选包的包 id（旧会话历史值 arcane/celestial/spectral
#                     仍是合法 id，直接沿用）
# 内容池：kind=card → 52 张基础牌去重抽取；kind=joker → 本局小丑池（P7-6 拥有
# ∩映射）排除已持有、不记 jokerSeen（包内随机与货架无放回是两条流）；其余
# kind → 对应消耗品池 + Omen Globe pack_mix 并池（按 family 匹配）。

PACK_RNG_SALTS = {"card": "packcard", "joker": "packjoker"}


def pack_defs(pcfg):
    """data/rogue_packs.json 的 {id: def} 整包 → 会话快照 {id: def}。坏行忽略
    （同 voucher_defs/stake_defs 纪律）；池空 = 用内建三包兜底（引擎单测/旧
    会话零漂移）。快照只留引擎/展示所需字段，note 等纯注释不进会话。"""
    out = {}
    rows = []
    if isinstance(pcfg, dict):
        if "packs" in pcfg and isinstance(pcfg.get("packs"), list):
            rows = pcfg["packs"]                    # 原始文件整包
        else:
            rows = [v for v in pcfg.values() if isinstance(v, dict)]
    elif isinstance(pcfg, (list, tuple)):
        rows = list(pcfg)
    for d in rows:
        if not (isinstance(d, dict) and d.get("id") and d.get("kind")):
            continue
        try:
            cost = max(1, int(d.get("cost") or PACK_FALLBACK_COST))
        except (TypeError, ValueError):
            cost = PACK_FALLBACK_COST
        try:
            size = max(1, int(d.get("size") or PACK_FALLBACK_SIZE))
        except (TypeError, ValueError):
            size = PACK_FALLBACK_SIZE
        try:
            choose = max(1, int(d.get("choose") or 1))
        except (TypeError, ValueError):
            choose = 1
        try:
            weight = max(0, int(d.get("weight") or 0))
        except (TypeError, ValueError):
            weight = 0
        pid = str(d["id"])
        out[pid] = {
            "id": pid,
            "name": str(d.get("name") or pid),
            "desc": str(d.get("desc") or ""),
            "cost": cost,
            "size": size,
            "choose": choose,
            "kind": str(d.get("kind") or "tarot"),
            "weight": weight,
            "family": str(d.get("family") or pid),
            "icon": str(d.get("icon") or "🎁"),
        }
        if d.get("first_run"):
            out[pid]["first_run"] = True
    return out or {k: dict(v) for k, v in PACK_DEF_FALLBACK.items()}


def _pdefs(sess):
    """包池快照；旧会话无 pdefs = 内建三包兜底（零漂移）。"""
    d = sess.get("pdefs")
    if isinstance(d, dict) and d:
        return d
    return {k: dict(v) for k, v in PACK_DEF_FALLBACK.items()}


def _pack_def_of(sess, pid):
    return _pdefs(sess).get(str(pid or "")) or {}


def _pack_family_of(sess, pid):
    """包的 family（尺寸变体与基础版同族；缺省 = 包 id 自身）。"""
    d = _pack_def_of(sess, pid)
    return str(d.get("family") or pid or "")


def _norm_pack_item(x):
    """包内容条目规范化：{"cid": str} 或 {"card": {r,s}}；坏条目返回 None。
    兼容旧会话的纯 cid 字符串。"""
    if isinstance(x, str):
        return {"cid": x} if x else None
    if not isinstance(x, dict):
        return None
    if x.get("card") and isinstance(x["card"], dict):
        try:
            return {"card": {"r": int(x["card"]["r"]), "s": int(x["card"]["s"])}}
        except (KeyError, TypeError, ValueError):
            return None
    cid = str(x.get("cid") or "")
    return {"cid": cid} if cid else None


def _norm_pack_items(items):
    out = []
    for x in (items or []):
        it = _norm_pack_item(x)
        if it:
            out.append(it)
    return out


def _shop_pack_slots(sess):
    """本店包位（规范化读取）：新形状 shopPacks 优先；旧会话回落 legacy 双字段
    （shopPackKind/shopPack → 单包位）。返回 [{key, items}] 列表。"""
    sp = sess.get("shopPacks")
    if isinstance(sp, list):
        return [x for x in sp if isinstance(x, dict)]
    kind = str(sess.get("shopPackKind") or "")
    items = sess.get("shopPack") or []
    if kind or items:
        return [{"key": kind, "items": _norm_pack_items(items)}]
    return []


def _pending_pack_items(sess):
    """待选包内容（规范化读取）：新形状 item dict；旧会话纯 cid 字符串兼容。"""
    return _norm_pack_items(sess.get("pendingPack") or [])


def _pack_pool_for(sess, pid, jcfg=None):
    """某包的内容池：card → 52 张基础牌；joker → 本局小丑池排除已持有；其余
    kind → 对应消耗品池 + Omen Globe（pack_mix 按 family 匹配）并池。"""
    d = _pack_def_of(sess, pid)
    kind = str(d.get("kind") or "tarot")
    if kind == "card":
        return [{"card": {"r": r, "s": s}} for s in range(4) for r in range(2, 15)]
    if kind == "joker":
        owned = {j["id"] for j in (sess.get("jokers") or [])}
        dupe = _allow_dupes(sess, jcfg or {})
        return [{"cid": x} for x in joker_pool_ids(sess, jcfg or {})
                if dupe or x not in owned]
    family = _pack_family_of(sess, pid)
    pool = _kind_pool(sess, kind)
    extra = set()
    for vid in _vouchers(sess):
        vd = _vdefs(sess).get(vid) or {}
        if vd.get("effect") != "pack_mix":
            continue
        p = vd.get("param") or {}
        if str(p.get("pack") or "") == family:
            extra |= set(_kind_pool(sess, str(p.get("add") or "")))
    out = sorted(set(pool) | extra) if extra else pool
    return [{"cid": x} for x in out]


def _eligible_packs(sess, jcfg=None):
    """当前可上架的包：weight>0 + kind 在词表内（数据先行）+ 内容池 ≥ 张数
    （Voucher pack_size 加算后不足也下架）。返回 [(pid, def)]。"""
    out = []
    banned = _challenge_banned(sess, "ban_packs")   # C2：挑战禁上架的包
    for pid in sorted(_pdefs(sess)):
        d = _pdefs(sess)[pid]
        if pid in banned:
            continue
        kind = str(d.get("kind") or "")
        if kind not in PACK_KIND_VOCAB or int(d.get("weight") or 0) <= 0:
            continue
        size = pack_size_of(sess, d)
        if kind == "joker":
            owned = {j["id"] for j in (sess.get("jokers") or [])}
            dupe = _allow_dupes(sess, jcfg or {})
            n = len([x for x in joker_pool_ids(sess, jcfg or {})
                     if dupe or x not in owned])
        elif kind == "card":
            n = 52
        else:
            family = _pack_family_of(sess, pid)
            pool = _kind_pool(sess, kind)
            extra = set()
            for vid in _vouchers(sess):
                vd = _vdefs(sess).get(vid) or {}
                if vd.get("effect") != "pack_mix":
                    continue
                p = vd.get("param") or {}
                if str(p.get("pack") or "") == family:
                    extra |= set(_kind_pool(sess, str(p.get("add") or "")))
            n = len(set(pool) | extra) if extra else len(pool)
        if n < size:
            continue
        out.append((pid, d))
    return out


def _pick_pack_id(sess, slot, jcfg=None):
    """包位 slot 的包 id（seed + shopNo + slot 派生，加权）：weight × kind_weight
    （Merchant/Tycoon 家族）。wiki 规则：每局第一家商店（shopNo==1）的包位 0
    必出 first_run 的包（池不足自动跳过，正常加权）。无可上架包返回 ""。"""
    pairs = _eligible_packs(sess, jcfg)
    if not pairs:
        return ""
    if int(sess.get("shopNo") or 0) == 1 and slot == 0:
        firsts = [pid for pid, d in pairs if d.get("first_run")]
        if firsts:
            return firsts[0]
    weights = [max(1, int(d.get("weight") or 0))
               * _kind_weight(sess, str(d.get("kind") or "")) for _, d in pairs]
    total = sum(weights)
    r = rand(sess["seed"], "packkind", int(sess.get("shopNo") or 0), slot) % total
    for (pid, _), w in zip(pairs, weights):
        if r < w:
            return pid
        r -= w
    return pairs[-1][0]


def _pack_item_weight(sess, item):
    """包内容条目的抽取权重（S2）：消耗品读 cdefs.weight（缺省 1），
    扑克牌/小丑固定 1。全 1 时与旧的均匀抽取逐位一致（零漂移）。"""
    if isinstance(item, dict) and "cid" in item:
        d = _cdefs(sess).get(str(item.get("cid") or "")) or {}
        w = d.get("weight")
        try:
            return 1 if w is None else max(0, int(w))
        except (TypeError, ValueError):
            return 1
    return 1


def _pack_items(sess, pid, slot, jcfg=None):
    """一个包位的内容（包定义 size + Voucher pack_size 张，互不重复，seed +
    shopNo + slot 派生）：card → 52 张去重抽；joker → 本局池去重抽；其余 →
    对应消耗品池去重抽（Omen Globe 并池、Telescope 按 family 钉首张）。
    S2：消耗品条目按 weight 加权（Spectral 包 The Soul/Black Hole 0.3%；
    其余全 1 时与旧均匀口径逐位一致）。"""
    d = _pack_def_of(sess, pid)
    if not d:
        return []
    kind = str(d.get("kind") or "tarot")
    size = pack_size_of(sess, d)
    pool = _pack_pool_for(sess, pid, jcfg)
    picks = []
    if kind == "planet":
        # Telescope（pack_planet_first 按 family 匹配）：第一张固定 = 本局最常
        # 打牌型的星球（不在池里则不固定）。
        for vid in _vouchers(sess):
            vd = _vdefs(sess).get(vid) or {}
            if (vd.get("effect") == "pack_planet_first"
                    and str((vd.get("param") or {}).get("pack") or "") == _pack_family_of(sess, pid)):
                p = _planet_for(sess, _most_played_type(sess))
                if p and {"cid": p} in pool:
                    picks.append({"cid": p})
                break
    salt = PACK_RNG_SALTS.get(kind, "shoppack")
    if kind == "joker":
        # J1：Buffoon 包内容同样走稀有度档权重 → 档内卡级权重（去重、seed 派生）。
        # 权重全 0 / 池空 → 少给或不给，不抛异常。
        for k in range(size):
            if len(picks) >= size:
                break
            cand = [x for x in pool if x not in picks]
            if not cand:
                break
            jid = _pick_joker_weighted(
                sess, jcfg or {},
                [str(x.get("cid") or "") for x in cand], ("packjoker",),
                int(sess.get("shopNo") or 0), slot, k)
            if not jid:
                break
            picks.append({"cid": jid})
        return picks
    for k in range(size):
        if len(picks) >= size:
            break
        cand = [x for x in pool if x not in picks]
        if not cand:
            break
        weights = [_pack_item_weight(sess, x) for x in cand]
        total = sum(weights)
        if total <= 0:
            break
        r = rand(sess["seed"], salt, int(sess.get("shopNo") or 0),
                 slot, k) % total
        pick = cand[-1]
        for it, w in zip(cand, weights):
            if r < w:
                pick = it
                break
            r -= w
        picks.append(pick)
    return picks


def _give_extra_card(sess, face):
    """Standard 包：选中的扑克牌作为新物理牌加入本局牌组（记 extraCards，
    与隐生副本同一管线——每关重洗并回牌组，牌组允许 >52；cid 续接 x:N 序列）。
    商店阶段买入不进当前手牌，下一关 _new_deck 自然洗入。"""
    if not isinstance(face, dict):
        return False
    try:
        card = {"r": int(face.get("r")), "s": int(face.get("s"))}
    except (TypeError, ValueError):
        return False
    if not (2 <= card["r"] <= 14 and 0 <= card["s"] <= 3):
        return False
    extra = sess.setdefault("extraCards", [])
    card["cid"] = "x:%d" % (len(extra) + 1)
    extra.append(dict(card))
    return True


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


def _planet_for(sess, htype):
    """某牌型对应的星球卡 id（蓝封关底生成用）；无配置返回 ""。"""
    for cid in sorted(_cdefs(sess)):
        d = _cdefs(sess)[cid]
        p = d.get("param") or {}
        if d.get("effect") == "hand_level" and p.get("handType") == htype:
            return cid
    return ""


def _tarot_pool(sess):
    return sorted(cid for cid, d in _cdefs(sess).items()
                  if (d.get("kind") or "") == "tarot")


def _random_tarot(sess, salt):
    """紫封：seed 派生一张塔罗 id（池内均匀）；无塔罗池返回 ""。"""
    pool = _tarot_pool(sess)
    if not pool:
        return ""
    return pool[rand(sess["seed"], "seal", sess["blindIndex"],
                     int(sess.get("discardsUsed") or 0), salt) % len(pool)]


def _give_consumable(sess, cid):
    """往消耗品槽放一张（满槽则丢弃/不生成）。返回是否放入。
    S2：休眠卡（requires 未满足）与挑战 ban_consumables 一并拒绝。"""
    if not cid or cid not in _cdefs(sess):
        return False
    if not _cons_available(sess, cid) or _cons_banned(sess, cid):
        return False
    if len(sess.get("consumables") or []) >= effective_consumable_slots(sess):
        return False
    sess.setdefault("consumables", []).append(
        {"uid": sess.get("consumableSeq", 1), "id": cid})
    sess["consumableSeq"] = sess.get("consumableSeq", 1) + 1
    return True


def _give_random_tarot(sess):
    """P10a：seed 派生一张随机塔罗进消耗品槽。槽满 / 无塔罗池 → 不生成。
    只有真正生成成功才推进 makeSeq（槽满不消耗随机流，同局面可重放）。"""
    if len(sess.get("consumables") or []) >= effective_consumable_slots(sess):
        return False
    pool = _tarot_pool(sess)
    if not pool:
        return False
    sess["makeSeq"] = int(sess.get("makeSeq") or 0) + 1
    cid = pool[rand(sess["seed"], "make_tarot", sess["makeSeq"], 0) % len(pool)]
    return _give_consumable(sess, cid)


def _give_random_spectral(sess):
    """J2：seed 派生一张随机幻灵进消耗品槽（Séance/Sixth Sense 用）。
    槽满 / 无可用幻灵（requires 休眠 / 挑战禁）→ 不生成，不推进随机流。"""
    if len(sess.get("consumables") or []) >= effective_consumable_slots(sess):
        return False
    pool = [cid for cid in sorted(_cdefs(sess))
            if (_cdefs(sess)[cid].get("kind") or "") == "spectral"
            and _cons_available(sess, cid) and not _cons_banned(sess, cid)]
    if not pool:
        return False
    sess["makeSeq"] = int(sess.get("makeSeq") or 0) + 1
    cid = pool[rand(sess["seed"], "make_spectral", sess["makeSeq"], 0)
               % len(pool)]
    return _give_consumable(sess, cid)


def _give_random_kind(sess, kind):
    """CC2 起始注入：从指定类型消耗品池随机给一张进槽（seed 派生，锚点
    "make_cons"）。kind ∈ tarot/planet/spectral/any（any = 塔罗+星球等权，
    幻灵只走显式 kind——幻灵偏强且含一次性大额效果，开局不白送）。槽满 /
    池空 / 全部休眠 → False，不推进随机流（同局面可重放）。"""
    kind = str(kind or "any").lower()
    want = ("tarot", "planet") if kind == "any" else (kind,)
    pool = [cid for cid in sorted(_cdefs(sess))
            if (_cdefs(sess)[cid].get("kind") or "") in want
            and _cons_available(sess, cid) and not _cons_banned(sess, cid)]
    if not pool or len(sess.get("consumables") or []) \
            >= effective_consumable_slots(sess):
        return False
    sess["makeSeq"] = int(sess.get("makeSeq") or 0) + 1
    cid = pool[rand(sess["seed"], "make_cons", sess["makeSeq"], 0) % len(pool)]
    return _give_consumable(sess, cid)


def _gain_hand_level(sess, t, chips, mult, levels=1):
    """升 t 牌型 levels 级：handLevels 加数值、handLevelNums 加 levels
    （等级号权威；星球逐型步长不同，不能再用 chips 反推）。"""
    ensure_hand_levels(sess)                 # 旧会话缺新牌型键时先补齐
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


def _skip_block(sess):
    if sess.get("phase") != "blind":
        return "当前不在盲注阶段"
    if sess.get("blindNo") not in (0, 1):
        return "Boss 盲注不能跳过"
    if _blind_touched(sess):
        return "本关已经出过牌或弃过牌，不能跳过"
    if challenge_flag(sess, "no_skip"):
        return "本挑战不能跳过盲注"
    return ""


def can_skip(sess):
    """牌桌与跳过动作共用门禁"""
    return not _skip_block(sess)


def _tag_param(sess, tid, key, default):
    p = _tag_def(sess, tid).get("param") or {}
    try:
        return int(p.get(key, default))
    except (TypeError, ValueError):
        return default


def tag_pool(sess):
    """当前 Ante 可抽标签（T2）：min_ante ≤ 当前 Ante 且 weight>0；按 id 排序
    保证与文件行序无关。旧会话快照缺 min_ante/weight = 全可用/权重 1。
    C2：挑战 ban_tags 在此单点过滤（抽签/展示/测试同源）。"""
    ante = int(sess.get("ante") or 1)
    banned = _challenge_banned(sess, "ban_tags")
    out = []
    for tid in sorted((sess.get("tagDefs") or {}).keys()):
        if tid in banned:
            continue
        d = _tag_def(sess, tid)
        try:
            min_ante = int(d.get("min_ante") or 1)
        except (TypeError, ValueError):
            min_ante = 1
        try:
            weight = int(d.get("weight"))
        except (TypeError, ValueError):
            weight = 1
        weight = max(0, weight)
        if min_ante <= ante and weight > 0:
            out.append((tid, weight))
    return out


def draw_tag(seed, ante, blind_index, tag_defs_map, salt=0):
    """纯函数版标签抽取（T2，跳过动作/测试/G7 共用）：按 Ante 过滤 + 权重
    加权，锚点 rand(seed,'tag',blindIndex,salt)。无可用标签返回 ""。"""
    pool = []
    for tid in sorted((tag_defs_map or {}).keys()):
        d = tag_defs_map.get(tid) or {}
        try:
            min_ante = int(d.get("min_ante") or 1)
        except (TypeError, ValueError):
            min_ante = 1
        try:
            weight = int(d.get("weight"))
        except (TypeError, ValueError):
            weight = 1
        weight = max(0, weight)
        if min_ante <= int(ante or 1) and weight > 0:
            pool.append((tid, weight))
    if not pool:
        return ""
    total = sum(w for _, w in pool)
    r = rand(seed, "tag", blind_index, salt) % total
    for tid, w in pool:
        if r < w:
            return tid
        r -= w
    return pool[-1][0]


def _draw_tag(sess, salt=0):
    """seed 派生抽标签：在当前 Ante 可用池上按权重抽取（见 draw_tag）。
    等权时与原等概率口径同分布；不做 exhaustion（Balatro 原版标签同款）。
    C2：挑战 ban_tags 在传入纯函数前先过滤（draw_tag 保持零知识）。"""
    banned = _challenge_banned(sess, "ban_tags")
    defs = sess.get("tagDefs") or {}
    if banned:
        defs = {k: v for k, v in defs.items() if k not in banned}
    return draw_tag(sess["seed"], int(sess.get("ante") or 1),
                    sess["blindIndex"], defs, salt)


def gain_tag(sess, tid, salt=0, jcfg=None):
    """获得一个标签并立即结算即时效果（不抽签；skip_blind/测试/G7 用）。
    返回 tid；未知标签 raise ValueError。双倍的「额外再抽一个」由 skip_blind
    的抽取流程处理，这里不递归。jcfg 只给 Top-up（造普通小丑）用，缺省 = 跳过
    造卡（引擎单测/旧调用零漂移）。"""
    if not _tag_def(sess, tid):
        raise ValueError("未知标签：%s" % tid)
    sess.setdefault("tags", []).append(tid)
    eff = _tag_effect(sess, tid)
    if eff == "hand_level":
        i = rand(sess["seed"], "tag_level", sess["blindIndex"], salt) % len(BASE_TYPE_KEYS)
        t = BASE_TYPE_KEYS[i]
        chips = _tag_param(sess, tid, "chips", UPGRADE_CHIPS * 3)
        mult = _tag_param(sess, tid, "mult", UPGRADE_MULT * 3)
        _gain_hand_level(sess, t, chips, mult, 3)   # 轨道 = 升 3 级（P7-1 契约）
    elif eff == "money_double":
        money = sess["money"]
        sess["money"] = max(money, min(money * 2, _tag_param(sess, tid, "cap", 40)))
    elif eff == "money_speed":
        n = _tag_param(sess, tid, "per", 5) * int(sess.get("skipCount") or 0)
        sess["money"] += max(_tag_param(sess, tid, "min", 5), n)
    elif eff == "double_tag":
        sess["doubleTag"] = True
    elif eff == "money_per_played":
        sess["money"] += (_tag_param(sess, tid, "per", 1)
                          * int(sess.get("playCount") or 0))
    elif eff == "money_per_unused_discard":
        sess["money"] += (_tag_param(sess, tid, "per", 1)
                          * int(sess.get("unusedDiscards") or 0))
    elif eff == "topup":
        jc = jcfg or {}
        rarity = str((_tag_def(sess, tid).get("param") or {}).get("rarity")
                     or "common")
        for _ in range(max(0, _tag_param(sess, tid, "n", 2))):
            if not _give_random_joker(sess, jc, rarity):
                break
    elif eff == "free_pack":
        p = _tag_def(sess, tid).get("param") or {}
        sess.setdefault("tagFreePacks", []).append(
            {"kind": str(p.get("kind") or "tarot"), "mega": bool(p.get("mega"))})
    elif eff == "free_joker":
        p = _tag_def(sess, tid).get("param") or {}
        sess.setdefault("tagFreeJokers", []).append(
            {"rarity": str(p.get("rarity") or "common"), "ed": ""})
    elif eff == "free_edition":
        p = _tag_def(sess, tid).get("param") or {}
        sess.setdefault("tagFreeJokers", []).append(
            {"rarity": "", "ed": str(p.get("ed") or "")})
    elif eff == "voucher_extra":
        sess["tagVoucherExtra"] = int(sess.get("tagVoucherExtra") or 0) + 1
    elif eff == "boss_free_reroll":
        sess["bossFreeRerolls"] = int(sess.get("bossFreeRerolls") or 0) + 1
    # money_boss / shop_free / hand_size / reroll_free 为延迟效果：
    # 各自在 _settle_blind / _open_shop / _advance_blind 的时点生效。
    return tid


def hand_type(cards, four_fingers=False, smeared=False, shortcut=False):
    """判定出牌牌型。返回 (type, scoring 索引列表)：只有组成牌型的牌计牌面
    筹码与 card_scored 触发（Splash 在算分层另行放开为全部）。**石头牌
    (enh=stone) 无点数无花色，不参与任何组合**（顺子/同花/对子/三条…），
    但打出必计分 +50 筹码（算分层把它的下标并入 scoring）。万能牌
    (enh=wild) 视为任意花色：参与同花判定与花色条件，点数照常参与组合。
    A 可作 14 或顺子里的 1（10JQKA 与 A2345 都判顺）。

    P8 Four Fingers（four_fingers=True）：恰好 4 张时，同花/顺子/同花顺
    也可成立（4 张同花顺判同花顺）；4 张 A234 记 A 低顺。5 张判定完全不变
    （5 张仍按原规则；4 张 + 石头不成立——石头不参与组合）。
    P9 Smeared（smeared=True）：♥♦ 同组、♠♣ 同组参与同花判定。
    P9 Shortcut（shortcut=True）：顺子允许相邻点数差 1~2（跳点）；5 张仍需
    5 张，A 高低照旧；与 four_fingers 同场时 4 张跳点顺子也成立。
    2026-11-15 秘密牌型（Balatro 原表）：五条 120×12 / 同花葫芦 140×14 /
    同花五条 160×16；五条同花时判同花五条，葫芦同花时判同花葫芦。"""
    n = len(cards)
    live_pos = [i for i, c in enumerate(cards) if not _is_stone(c)]
    live = [cards[i] for i in live_pos]
    nlive = len(live)
    four = bool(four_fingers and n == 4 and nlive == 4)
    is_flush = False
    if (n == 5 and nlive == 5) or four:
        common = set(_card_suits(live[0], smeared))
        for c in live[1:]:
            common &= set(_card_suits(c, smeared))
        is_flush = bool(common)          # 万能可补任意花色，石头直接破同花
    rs = sorted(c["r"] for c in live)
    is_straight = False
    if n == 5 and nlive == 5 and len(set(rs)) == 5:
        if rs[-1] - rs[0] == 4 or rs == [2, 3, 4, 5, 14]:
            is_straight = True
        elif shortcut and _gap_straight(rs):
            is_straight = True            # Shortcut：2-4-6-8-10 / A-3-5-7-9
    elif four and len(set(rs)) == 4:
        if rs[-1] - rs[0] == 3 or rs == [2, 3, 4, 14]:
            is_straight = True            # A 低顺（4 张 A234 同样成立）
        elif shortcut and _gap_straight(rs):
            is_straight = True            # Four Fingers + Shortcut：4 张跳点顺
    counts = {}
    for c in live:
        counts[c["r"]] = counts.get(c["r"], 0) + 1
    groups = sorted(counts.values(), reverse=True)
    by_rank = {}
    for pos, c in zip(live_pos, live):
        by_rank.setdefault(c["r"], []).append(pos)
    all_idx = list(range(n))

    if is_straight and is_flush:
        return "straight_flush", all_idx
    if groups and groups[0] == 5:
        return ("flush_five" if is_flush else "five_of_a_kind"), all_idx
    if groups == [3, 2] and is_flush:
        return "flush_house", all_idx
    if groups and groups[0] == 4:
        return "quads", by_rank[[r for r, v in counts.items() if v == 4][0]]
    if groups == [3, 2]:
        return "full_house", all_idx
    if is_flush:
        return "flush", all_idx
    if is_straight:
        return "straight", all_idx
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
    if not live:                          # 全是石头牌：无组合，但石头牌仍计分
        return "high_card", []
    hi = 0
    for i, c in enumerate(live):         # 高牌取最大点数，同点取靠左
        if c["r"] > live[hi]["r"]:
            hi = i
    return "high_card", [live_pos[hi]]



def _is_face(c, face_all=False):
    """人头牌判定（P10b Pareidolia：face_all=True 时所有非石头牌都是人头）。
    石头牌无点数，不在「所有人头」范围内（与既有 stone pin 一致）。"""
    if face_all and not _is_stone(c):
        return True
    return c["r"] in FACE_RANKS


def card_match(c, cond, face_all=False):
    """card_scored / held_card / chance 的单牌条件。
    P7-4：石头牌无点数无花色 → 任何具名条件都不匹配；万能牌匹配任意花色。
    P10b：face_all=True（Pareidolia）时 cond="face" 对所有非石头牌成立。"""
    if cond is None:
        return True
    if _is_stone(c):
        return False
    r = c["r"]
    if cond == "face":
        return _is_face(c, face_all)
    if cond == "even":
        return r in EVEN_RANKS
    if cond == "odd":
        return r in ODD_RANKS
    if cond.startswith("rank_any:"):
        return r in tuple(int(x) for x in cond[9:].split(",") if x != "")
    if cond.startswith("rank:"):
        return r in tuple(int(x) for x in cond[5:].split(",") if x != "")
    if cond.startswith("suit:"):
        return _is_wild(c) or c["s"] == int(cond[5:])
    if cond.startswith("enh:"):              # P10a Golden Ticket：增强 id 匹配
        return (c.get("enh") or "") == cond[4:]
    return False


def contains(cards, cond, four_fingers=False, smeared=False, shortcut=False):
    """hand_contains / static cond：出的牌里是否含该牌型（≤5 张口）。
    P7-4：石头牌不参与点数组合（cards_le 仍按打出张数算）。
    P8：four_fingers=True 时 4 张同花/顺子/同花顺也算含该牌型（与
    hand_type(cards, True) 同一口径；full_house 仍要 5 张）。
    P9：smeared/shortcut 透传给 hand_type；four_suits = 打出的牌覆盖
    ♠♥♣♦ 四色（wild 算任意花色，stone 无花色不计）。"""
    if cond is None:
        return True
    if cond.startswith("cards_le:"):
        return len(cards) <= int(cond.split(":", 1)[1])
    live = [c for c in cards if not _is_stone(c)]
    if cond == "four_suits":
        got = set()
        for c in live:
            got.update(_card_suits(c, smeared))
        return {0, 1, 2, 3} <= got
    if cond.startswith("suit:"):
        # P10b Seeing Double：hand_contains 的「打出的牌里有该花色」
        # （wild 任意花色算有，stone 无花色已在 live 里剔除）。
        return any(card_match(c, cond) for c in live)
    counts = {}
    for c in live:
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
        t, _ = hand_type(cards, four_fingers, smeared, shortcut)
        return t == cond or (cond in ("straight", "flush") and t == "straight_flush")
    return False


# ---------- 会话构造与派生值 ----------

def _eff_joker(sess, jcfg, slot):
    """J2 复制类小丑（Blueprint/Brainstorm 词表位 `copy`：1=复制右侧、-1=复制
    左侧）：返回 (effective_jdef, effective_jk)。复制链遇到下一个复制卡继续
    顺延（Blueprint → Blueprint → 实体卡），防环。无 copy 字段 = 实体卡本身，
    旧卡零影响。复制的是效果（含 growth/xgrowth 现值），槽位/版本/贴纸仍属于
    复制者自身——事件 ref 用复制者槽位。"""
    js = sess.get("jokers") or []
    if not (isinstance(slot, int) and 0 <= slot < len(js)):
        return {}, {}
    jk = js[slot]
    jdef = (jcfg.get(jk.get("id")) or {}) if jcfg else {}
    step = jdef.get("copy")
    if step not in (1, -1):
        return jdef, jk
    seen = {slot}
    i = slot
    while True:
        i += step
        if not (0 <= i < len(js)) or i in seen:
            return jdef, jk
        seen.add(i)
        njk = js[i]
        nd = (jcfg.get(njk.get("id")) or {}) if jcfg else {}
        if nd.get("copy") in (1, -1):
            continue                    # 连到另一张复制卡：继续顺延
        return nd, njk


def _eff_defs(sess, jcfg):
    """[(slot, jdef_eff, jk_eff)]：全场小丑的有效定义（复制卡已解引用）。
    易逝失效由调用方按 jk_eff 判定（复制者失效 = 整条复制不生效）。"""
    out = []
    for slot in range(len(sess.get("jokers") or [])):
        d, jk = _eff_joker(sess, jcfg or {}, slot)
        if d:
            out.append((slot, d, jk))
    return out


def _pareidolia(sess, jcfg):
    """P10b Pareidolia 全局开关：任一在场小丑带 pareidolia=true（S1：易逝
    贴纸失效的小丑不算——效果挡点统一走 _joker_perished；J2：Blueprint 复制
    到的也生效）。
    不出现在会话里就是 False——无该卡的局零影响（隔离性靠纯函数派生）。"""
    return any(d.get("pareidolia")
               for _, d, jk in _eff_defs(sess, jcfg)
               if not _joker_perished(sess, jk))


def _double_odds(sess, jcfg):
    """P10b Oops! All 6s 全局开关：任一在场小丑带 double_odds=true（易逝失效
    的不算）。所有概率入口统一走 _odds/_odds_hit，未带卡时与旧口径逐位一致。"""
    return any(d.get("double_odds")
               for _, d, jk in _eff_defs(sess, jcfg)
               if not _joker_perished(sess, jk))


def _odds(raw, num, den, double=False):
    """概率命中判定（P10b 统一入口）：raw 为 rand/_Rng 的一次取值，
    命中 = raw % den < num（原始 num=1，与旧 `% denom == 0` 逐位等价）。
    double=True（Oops! All 6s）时 num 翻倍：1/5→2/5、1/4→2/4、1/15→2/15。
    den 至少 1；num 至少 1（概率类卡不存在 0 概率）。"""
    den = max(1, int(den))
    num = max(1, int(num)) * (2 if double else 1)
    return int(raw) % den < num


def _odds_hit(sess, jcfg, num, den, seed, *parts):
    """带 seed 锚点的概率判定（lucky/玻璃/轮盘/自毁/开包/商店版本用）。
    parts 语义与 rand 相同（末位为流内序号）。"""
    return _odds(rand(seed, *parts), num, den, _double_odds(sess, jcfg))


def _hands_mod(sess, jcfg):
    """mod.hands 合计（Troubadour -1；可负；易逝失效的小丑不计——S1）。
    jcfg=None（boss_phases 估手数上限用）按空表兜底 = 不含小丑 mod 一项。"""
    n = 0
    for j in (sess.get("jokers") or []):
        if _joker_perished(sess, j):
            continue
        try:
            n += int(((jcfg or {}).get(j["id"], {}).get("mod") or {})
                     .get("hands", 0))
        except (TypeError, ValueError):
            pass
    return n


def effective_hands(sess, jcfg):
    """本关出牌手数 = 基础 4 + 牌组修正 + mod.hands + Voucher（Grabber 家族）
    + Stake 加算 + 挑战 rules 加算 + CC mod（「少一次出牌」-1）；The Needle 的
    param.hands 整体替换基础值后再叠加牌组/小丑/Voucher/赌注/挑战/CC 修正，
    夹到 ≥1（0 手无法开局，取保底 1）。"""
    px = _boss_fx(sess).get("param") or {}
    try:
        base = int(px.get("hands") or HANDS_PER_BLIND)
    except (TypeError, ValueError):
        base = HANDS_PER_BLIND
    return max(1, base + deck_param(sess, "hands") + _hands_mod(sess, jcfg)
               + voucher_sum(sess, "mod", "hands") + stake_sum(sess, "hands")
               + challenge_sum(sess, "hands")
               + cc_sum(sess, "mod", "hands"))


def effective_hand_size(sess, jcfg):
    """手牌上限 = 基础 8（挑战可覆写 hand_size_base）+ 牌组 + 手牌加成标签
    + Voucher/Stake/挑战/CC/道具 加算 + 小丑 mod + 幻灵永久修正（Ouija/Ectoplasm）
    + Luxury Tax 的「每 $5 -1 手牌」（hand_size_money_div/step）。"""
    base = BASE_HAND_SIZE
    crules = challenge_rules(sess)
    try:
        if "hand_size_base" in crules:
            base = int(crules.get("hand_size_base"))
    except (TypeError, ValueError):
        base = BASE_HAND_SIZE
    n = (base
         + deck_param(sess, "hand_size")
         + int(sess.get("handBonus") or 0)
         + int(sess.get("handSizeMod") or 0)
         + voucher_sum(sess, "mod", "hand_size")
         + stake_sum(sess, "hand_size")
         + challenge_sum(sess, "hand_size")
         + cc_sum(sess, "mod", "hand_size")
         + item_sum(sess, "hand_size")
         + sum(
             (d.get("mod") or {}).get("hand_size", 0)
             for _, d, jk in _eff_defs(sess, jcfg)
             if not _joker_perished(sess, jk))
         + sum(
             max(0, int(jk.get("md", (d.get("mod_decay") or {}).get("start", 0)) or 0))
             for _, d, jk in _eff_defs(sess, jcfg)
             if not _joker_perished(sess, jk)))
    try:
        div = int(crules.get("hand_size_money_div") or 0)
        step = int(crules.get("hand_size_money_step") or 0)
    except (TypeError, ValueError):
        div, step = 0, 0
    if div > 0 and step:
        n += (max(0, int(sess.get("money") or 0)) // div) * step
    if _boss_fx(sess).get("effect") == "manacle":
        n -= 1                       # The Manacle：本关手牌 -1
    return max(1, n)


def effective_discards(sess, jcfg):
    if _boss_fx(sess).get("effect") == "water":
        return 0                     # The Water：本关 0 弃牌（mod 加成一并无效）
    return (BASE_DISCARDS
            + deck_param(sess, "discards")
            + voucher_sum(sess, "mod", "discards")
            + stake_sum(sess, "discards")
            + challenge_sum(sess, "discards")
            + cc_sum(sess, "mod", "discards")
            + item_sum(sess, "discards")
            + sum(
                (jcfg.get(j["id"], {}).get("mod") or {}).get("discards", 0)
                for j in sess["jokers"] if not _joker_perished(sess, j)))


def effective_joker_slots(sess):
    """P7-4 负片：有效小丑槽 = 5 + 牌组修正 + Voucher（反物质）+ Stake 加算
    + 挑战 rules 加算 + CC mod（「尺寸紧凑」-1 /「小丑槽 +1」）+ 负片小丑数量。
    负片自身不占槽（len 含它、capacity 也 +1，等价于它白占一格容量）；易逝
    失效的负片扩容照旧（wiki：debuff 只关效果，Negative 例外）。C2：
    joker_lock_ante 触发后槽位锁 0。"""
    if sess.get("jokerLocked"):
        return 0
    return (MAX_JOKERS + deck_param(sess, "joker_slots")
            + voucher_sum(sess, "mod", "joker_slots")
            + stake_sum(sess, "joker_slots")
            + challenge_sum(sess, "joker_slots")
            + cc_sum(sess, "mod", "joker_slots")
            + sum(1 for j in sess.get("jokers") or []
                  if j.get("ed") == "negative"))


def _negative_count(sess):
    return sum(1 for j in sess.get("jokers") or [] if j.get("ed") == "negative")


def _can_add_joker(sess, ed=""):
    """能否再收一张小丑：负片自身不占槽，所以槽满时仍可买负片。
    牌组可改基础槽数（黑 +1 / 彩绘 -1）；Voucher（反物质）、Stake、挑战 rules
    与 CC mod 加算同源叠加——与 effective_joker_slots 共用同一个 base 表达式
    （D1 门票纪律；挑战/CC 起始注入也走这里校验容量）。C2：jokerLocked 后
    任何小丑都收不进来（Typecast/Jokerless 的 0 槽口径）。"""
    if sess.get("jokerLocked"):
        return False
    base = (MAX_JOKERS + deck_param(sess, "joker_slots")
            + voucher_sum(sess, "mod", "joker_slots")
            + stake_sum(sess, "joker_slots")
            + challenge_sum(sess, "joker_slots")
            + cc_sum(sess, "mod", "joker_slots"))
    if base <= 0:
        return False               # C2 Jokerless：0 槽连负片也收不进来
    occupied = len(sess.get("jokers") or []) - _negative_count(sess)
    return occupied <= (base if ed == "negative" else base - 1)


def _four_fingers(sess, jcfg):
    """P8 Four Fingers 是否在场（4 张同花/顺子/同花顺成立；易逝失效的不算）。
    J2：Blueprint/Brainstorm 复制到的同样生效。"""
    return any(d.get("four_fingers")
               for _, d, jk in _eff_defs(sess, jcfg)
               if not _joker_perished(sess, jk))


def _smeared(sess, jcfg):
    """P9 Smeared Joker 是否在场（♥♦ 同组、♠♣ 同组的同花判定；易逝失效不算）。"""
    return any(d.get("smeared")
               for _, d, jk in _eff_defs(sess, jcfg)
               if not _joker_perished(sess, jk))


def _shortcut(sess, jcfg):
    """P9 Shortcut 是否在场（顺子可跳点；易逝失效不算）。"""
    return any(d.get("shortcut")
               for _, d, jk in _eff_defs(sess, jcfg)
               if not _joker_perished(sess, jk))


def _held_retrigger(sess, jcfg):
    """P8 Mime：手中牌效果额外触发次数（多张累加；易逝失效的不计）。"""
    n = 0
    for _, d, jk in _eff_defs(sess, jcfg):
        if _joker_perished(sess, jk):
            continue
        try:
            n += int(d.get("retrigger_held") or 0)
        except (TypeError, ValueError):
            pass
    return max(0, n)


def _xgrowth_count(sess, xg, jk=None):
    """P8/P9/P10/J2 乘区成长计数：读会话累计值（玻璃碎 / 卖小丑 / Lucky 触发 /
    用掉的星球 / 增强牌计分 / 牌组新增牌 / 弃掉的人头牌 / 销毁的人头牌 /
    弃牌总数 / Obelisk 实例连续计数）。`div` 由调用方按词表取整。"""
    on = (xg or {}).get("on")
    if on == "glass_broken":
        return int(sess.get("glassBroken") or 0)
    if on == "joker_sold":
        return int(sess.get("jokersSold") or 0)
    if on == "lucky_triggers":
        return int(sess.get("luckyTriggers") or 0)
    if on == "planets_used":              # P10b Constellation
        return int(sess.get("planetsUsed") or 0)
    if on == "enhanced_scored":           # J2 Vampire
        return int(sess.get("enhScored") or 0)
    if on == "cards_added":               # J2 Hologram（隐生副本/额外牌）
        return len(sess.get("extraCards") or [])
    if on == "discarded_jacks":           # J2 Hit the Road
        return int(sess.get("discardedJacks") or 0)
    if on == "destroyed_faces":           # J2 Canio
        return int(sess.get("destroyedFaces") or 0)
    if on == "discards":                  # J2 Yorick（按弃掉的牌张数）
        return int(sess.get("discardedCards") or 0)
    if on == "obelisk":                   # J2 Obelisk（实例连续计数）
        return int((jk or {}).get("ob") or 0)
    if on == "steel_cards":               # J2 Steel Joker
        return _deck_enh_count(sess, "steel")
    if on == "stone_cards":               # J2 Stone Joker（xgrowth 版备用）
        return _deck_enh_count(sess, "stone")
    if on == "enhanced_cards":            # J2 Driver's License（xgrowth 版备用）
        return _deck_enh_count(sess)
    if on == "blinds_skipped":            # J2 Throwback
        return int(sess.get("skipCount") or 0)
    return 0


def _new_joker(jid, jdef, uid, ed="", stk=None, pr=0):
    """新小丑实例：uid/g 必带；ed=版本；stk=S1 贴纸（eternal/perishable/rental），
    perishable 另带 pr 倒计时（rounds 起值，每关结束 -1，归零失效）。"""
    j = {"uid": uid, "id": jid,
         "g": [0] * len((jdef or {}).get("growth") or [])}
    rt = ((jdef or {}).get("retrigger") or {})
    if rt.get("expire_hands"):
        try:
            j["rh"] = max(0, int(rt["expire_hands"]))
        except (TypeError, ValueError):
            pass
    if (jdef or {}).get("per_blind_xmult"):
        j["bx"] = 0
    md = (jdef or {}).get("mod_decay") or {}
    if md:
        try:
            j["md"] = int(md.get("start", 0))
        except (TypeError, ValueError):
            j["md"] = 0
    if ed:
        j["ed"] = ed
    if stk:
        j["stk"] = [str(x) for x in stk]
        if pr:
            j["pr"] = int(pr)
    return j


def _force_eternal(sess, slot):
    """C2 Non-Perishable：挑战要求所有小丑永恒——新进槽的卡补 eternal 贴纸。
    非挑战局恒不触发（零漂移）。"""
    if not challenge_flag(sess, "all_jokers_eternal") or not isinstance(slot, dict):
        return slot
    stk = slot.setdefault("stk", [])
    if "eternal" not in stk:
        stk.append("eternal")
    return slot


def _deck_start_inject(sess, jcfg):
    """D2 牌组起始物注入（数据先行）：start_vouchers（买了即持有语义）→
    start_consumables（按消耗品槽夹紧）→ start_tags（立即结算/挂延迟效果）。
    引用不存在的 id 静默忽略（坏数据不阻塞开局）。"""
    d = sess.get("deckDef") or {}
    vdefs = _vdefs(sess)
    vouchers = sess.setdefault("vouchers", [])
    for vid in (d.get("start_vouchers") or []):
        vid = str(vid)
        if vid in vdefs and vid not in vouchers:
            vouchers.append(vid)
    for cid in (d.get("start_consumables") or []):
        _give_consumable(sess, str(cid))
    for tid in (d.get("start_tags") or []):
        try:
            gain_tag(sess, str(tid), 0, jcfg)
        except ValueError:
            pass


def new_session(seed, token="", jcfg=None, bcfg=None, tcfg=None, ccfg=None,
                ecfg=None, pool=None, dcfg=None, deck=None, vcfg=None,
                scfg=None, stake=None, pcfg=None, chcfg=None, challenge=None,
                rcfg=None, kcfg=None, cc=None, icfg=None, item=None):
    """开新局：ante1 小盲注起步，起始 $4，4 手 3 弃 8 手牌（牌组可修正）。
    bcfg = data/rogue_bosses.json 的 {id: def} 整包（P7-2，可选）：开局定格
    {name,effect,param} 快照进会话（旧存档无此字段 = 无 Boss，兼容）。
    tcfg = data/rogue_tags.json 的 {id: def} 整包（P7-1，可选）：同上定格标签池。
    ccfg = data/rogue_consumables.json 整包或平铺列表（P7-3，可选）：定格消耗品
    池（{id:{name,desc,kind,effect,param,icon}}）；旧存档无该字段 = 商店不卖消耗品。
    ecfg = data/rogue_enhancements.json 整包（P7-4，可选）：定格增强/版本/蜡封池
    （{enhancements,editions,seals}）；None = 引擎内建 ENH_DEFAULTS 兜底。
    pool = P7-6 本局小丑池 id 列表（服务端按「拥有贴纸 ∩ 映射表」算好传入）；
    None/缺省 = 不限制（引擎单测/旧会话），空列表 = 池空、商店无小丑。
    dcfg/deck = 牌组选择（2026-11-15）：dcfg={id:def}，deck=选中的 id；
    缺省/未知 = 普通牌组（旧客户端兼容）。
    vcfg = data/rogue_vouchers.json 的 {id: def} 整包（Voucher，可选）：定格
    信物池 {id:{name,desc,effect,param,cost,tier,up,req}}；旧存档无该字段 =
    商店无 Voucher 位，其余玩法不受影响。
    scfg/stake = 赌注难度（S1，可选）：scfg=data/rogue_stakes.json 的 {id: def}
    整包，stake=选中的档 id（缺省/未知 = 白色赌注，引擎单测/模拟器零漂移）；
    开局定格 stakeDefs 快照进会话，选中档不可中途更换（Balatro 同款）。
    pcfg = data/rogue_packs.json 整包（PC 补充包，可选）：定格包池
    {id:{name,desc,cost,size,choose,kind,weight,family,icon}}；None = 引擎内建
    三包兜底（旧会话/单测零漂移），池坏行忽略、全坏 = 同兜底。
    chcfg/challenge = 挑战牌组（C1，2026-11-17，可选）：chcfg=data/
    rogue_challenges.json 的 {id: def} 整包，challenge=选中的挑战 id（缺省/
    未知 = 普通开局零漂移）。挑战定义里的 deck/stake 直接覆盖玩家的开局选择
    （数据指定才覆盖，空 = 用玩家的）；起始构筑（小丑/消耗品/信物/起始金）与
    规则修饰见「Challenge 挑战牌组」段词表。
    rcfg = J1 稀有度权重配置（data/rogue_jokers.json 的 meta.rarityWeights）；
    缺省/坏值 = 引擎默认 70/25/5/0（传奇 0 = 不可随机出）。开局定格进
    sess.rarityW，旧会话无该字段按同一默认兜底。
    kcfg/cc = 危机合约（CC，2026-11-17，可选）：kcfg=data/rogue_cc.json 原始
    整包 {meta,debuffs,buffs}，cc={debuffs:[...], buffs:[...], specialty:str}
    玩家选择（组合合法性由服务端 cc_check 400 校验，引擎对未知 id / kind 混用 /
    非法专精静默兜底）；开局定格 ccDefs/ccDebuffs/ccBuffs/ccRisk/ccSpecialty 进
    会话，本局不可换。没传 cc = 没打合约，全部挂点原样（旧会话零漂移）。词表
    与挂点全文见「危机合约 CC」段注释。
    icfg/item = 道具（ITEM，2026-11-18，可选）：icfg=data/rogue_items.json 原始
    整包 {meta,items:[...]}，item=携带的道具 id（开局最多 1 个；库存扣减由
    服务端在开局成功时做，引擎只定格）。开局定格 itemDefs/itemId/itemRerollFree
    进会话，本局不可换。没传 item = 没带道具，全部挂点原样（旧会话零漂移）。
    词表与挂点全文见「道具 ITEM」段注释。"""
    jcfg = jcfg or {}
    # CC 危机合约：先定格（未知 id / kind 混用 / 非法专精静默兜底——服务端已做
    # cc_check 400 校验，引擎不再报错；空选择 = 没打合约零漂移）
    kdefs = cc_defs(kcfg)
    cc_debuffs, cc_buffs, cc_spec = [], [], ""
    if isinstance(cc, dict):
        for x in (cc.get("debuffs") or []):
            x = str(x or "")
            if x in kdefs and kdefs[x].get("kind") == "debuff" and x not in cc_debuffs:
                cc_debuffs.append(x)
        for x in (cc.get("buffs") or []):
            x = str(x or "")
            if x in kdefs and kdefs[x].get("kind") == "buff" and x not in cc_buffs:
                cc_buffs.append(x)
        cc_spec = str(cc.get("specialty") or "")
    if not any((kdefs.get(x) or {}).get("effect") == "start_hand_level"
               for x in cc_buffs):
        cc_spec = ""                    # 专精等级必须配 cc_specialty buff
    elif cc_spec not in CC_SPECIALTY_TYPES:
        cc_spec = ""                    # 牌型不在基础 8 型 = 没有专精
    # C1 挑战：先定格（牌组/赌注可能被挑战数据覆盖；未知 id = 普通开局兜底，
    # 服务端已做 400 校验，引擎不再报错）
    chdefs = challenge_defs(chcfg)
    ch_id = str(challenge or "")
    if ch_id and ch_id not in chdefs:
        ch_id = ""
    chdef = chdefs.get(ch_id)
    deck_id = str(deck or "normal")
    if chdef and chdef.get("deck"):
        deck_id = str(chdef["deck"])
    d0 = (dcfg or {}).get(deck_id) if isinstance(dcfg, dict) else None
    if not isinstance(d0, dict):
        d0 = dict(DEFAULT_DECK)
    ddef = {"id": str(d0.get("id") or "normal"),
            "name": str(d0.get("name") or "普通牌组"),
            "desc": str(d0.get("desc") or ""),
            "effect": str(d0.get("effect") or "deck_stats"),
            "param": dict(d0.get("param") or {}),
            "color": str(d0.get("color") or DEFAULT_DECK["color"])}
    # D2 牌组可选字段（只拷引擎词表里的键；坏行/缺省在读取侧兜底）
    for k in ("start_vouchers", "start_consumables", "start_tags"):
        if isinstance(d0.get(k), (list, tuple)):
            ddef[k] = [str(x) for x in d0.get(k) if x]
    for k in ("boss_tag", "build"):
        if d0.get(k):
            ddef[k] = str(d0.get(k))
    for k in ("no_interest", "plasma", "shop_spectral"):
        if d0.get(k):
            ddef[k] = True
    try:
        bs = int(d0.get("blind_scale") or 1)
    except (TypeError, ValueError):
        bs = 1
    if bs != 1:
        ddef["blind_scale"] = max(1, bs)
    for k in ("round_end_hand_money", "round_end_discard_money"):
        try:
            n = int(d0.get(k) or 0)
        except (TypeError, ValueError):
            n = 0
        if n:
            ddef[k] = n
    try:
        start_extra = int((ddef.get("param") or {}).get("money_start") or 0)
    except (TypeError, ValueError):
        start_extra = 0
    bdefs = boss_defs(bcfg)
    # S1 赌注难度：未知/缺省 = 白色档（服务端已做 400 校验，引擎兜底回落）
    sdefs = stake_defs(scfg)
    stake_id = str(stake or "white")
    if chdef and chdef.get("stake"):
        stake_id = str(chdef["stake"])
    if stake_id != "white" and not (
            isinstance(sdefs.get(stake_id), dict)
            and sdefs[stake_id].get("effect") == "stake_mods"):
        stake_id = "white"
    # ITEM 道具快照（未知 id 兜底 = 没带；服务端已校验库存与挑战禁带）
    idefs = item_defs(icfg)
    item_id = str(item or "")
    if item_id and item_id not in idefs:
        item_id = ""
    sess = {
        "v": 1,
        "token": token,
        "seed": int(seed),
        "deckId": ddef["id"],
        "deckDef": ddef,
        # S1 赌注难度（开局定格；旧会话无这两个字段 = 白色档，全部挂点原样）
        "stakeDefs": sdefs,
        "stakeId": stake_id,
        # C1 挑战牌组（开局定格全量快照 + 选中 id；旧会话无这两个字段 = 普通开局）
        "chDefs": chdefs,
        "challengeId": ch_id,
        # CC 危机合约（开局定格；旧会话无这些字段 = 没打合约，全部挂点原样）。
        # ccRerollFree = reroll_free buff 的剩余次数（重掷时扣减）；
        # ccLovePaid = 博爱已发钱的牌型（去重）。
        "ccDefs": kdefs,
        "ccDebuffs": cc_debuffs,
        "ccBuffs": cc_buffs,
        "ccRisk": sum(int(kdefs[x].get("points") or 0) for x in cc_debuffs),
        "ccSpecialty": cc_spec,
        "ccRerollFree": sum(int((kdefs[x].get("param") or {}).get("n", 0))
                            for x in cc_buffs
                            if kdefs[x].get("effect") == "reroll_free"),
        "ccLovePaid": [],
        # CC2 运行时字段（旧会话缺字段全走 .get 兜底；效果未选中时值无意义）
        "ccFirstPlayed": False,     # 首手失手：本关首手已打完（每关重置）
        "ccPackHalfUsed": False,    # 首包半价已消费（本局一次）
        "ccSkipPaid": False,        # 首跳奖金已发（本局一次）
        "ccUsePaid": False,         # 首用消耗品奖金已发（本局一次）
        "ccLastType": "",           # 连击奖金：上一手牌型（play_hand 每手写）
        # ITEM 道具（开局定格；旧会话无这些字段 = 没带道具，全部挂点原样）。
        # itemRerollFree = reroll_free 道具的剩余免费重掷次数（重掷时扣减，
        # 与 ccRerollFree 各自独立）；itemSellPaid = 回收购物袋首卖加成已发。
        "itemDefs": idefs,
        "itemId": item_id,
        # J1 稀有度权重（开局定格快照；旧会话无该字段 = DEFAULT_RARITY_WEIGHTS）
        "rarityW": rarity_weights(rcfg),
        "phase": "blind",
        "ante": 1,
        "blindNo": 0,
        "endless": False,
        "blindIndex": 1,
        "blindReq": blind_req(1, 0),
        "roundScore": 0,
        "money": START_MONEY + start_extra,
        "hands": HANDS_PER_BLIND,
        "discards": BASE_DISCARDS,          # 起步无小丑；进新关时按 mod 重算
        "discardsUsed": 0,
        "maxDiscardFaces": 0,
        "hand": [],
        "deck": [],
        "discardPile": [],
        "reshuffleNo": 0,
        "jokers": [],
        "jokerSeq": 1,
        "handLevels": hand_levels_initial(),
        "handLevelNums": {t: 1 for t in TYPE_KEYS},
        "handTypeCounts": {},
        # S2 幻灵永久手牌上限修正（Ouija/Ectoplasm -1；旧会话缺 = 0）
        "handSizeMod": 0,
        # C2 挑战会话字段：priceStep = Inflation 累计涨价；jokerLocked =
        # Typecast/Jokerless 的 0 槽锁；jokerRarities = 本局可生成小丑池的
        # 稀有度计数（The Soul 的 requires 判定用，见 _cons_available）
        "priceStep": 0,
        "jokerLocked": False,
        "jokerRarities": {},
        "playCount": 0,
        "shopJokers": [],
        "shopNo": 0,
        # P7-6 抽卡联动：池快照（None=不限）+ 本局已上架集合（无放回）
        "jokerPool": None if pool is None else [str(x) for x in pool],
        "jokerSeen": [],
        # P7-5/PC 补充包（pdefs=包池快照，旧存档无 = 内建三包兜底；
        # shopPacks=本店包位 [{key,items}]；pendingPackKind=已购待选包 id；
        # extraCards=隐生副本/标准包新牌，重洗并回牌组）
        "pdefs": pack_defs(pcfg),
        "shopPacks": [],
        "pendingPackKind": "",
        "extraCards": [],
        # S1 本店贴纸表 {jid:[stk..]}（_open_shop/重掷时定格；空表 = 无贴纸）
        "shopStickers": {},
        "rerollCost": REROLL_BASE,
        "freeRerolls": 0,
        # ITEM：免费重掷券剩余次数（reroll_free；与 ccRerollFree 独立计数）+
        # 回收购物袋首卖加成已发标记（sell_bonus 去重）
        "itemRerollFree": max(0, _int_or(((idefs.get(item_id) or {}).get("param") or {}).get("n"), 0))
                          if item_id and (idefs.get(item_id) or {}).get("effect") == "reroll_free" else 0,
        "itemSellPaid": False,
        # P8 会话累计计数（Flash Card / Glass Joker / Campfire 成长；跨关持久）
        "rerolls": 0,
        "glassBroken": 0,
        "jokersSold": 0,
        # P9 会话累计计数（Lucky Cat 乘区成长；跨关持久）
        "luckyTriggers": 0,
        # P10a 会话累计计数（Red Card / Fortune Teller）与造卡随机流序号
        "packsSkipped": 0,
        "tarotsUsed": 0,
        # P10b 会话累计计数（Constellation：用掉的星球张数）
        "planetsUsed": 0,
        "makeSeq": 0,
        "depth": 1,
        "over": False,
        # P7-2 Boss 词条（会话快照；旧客户端/存档不读即忽略）。B8：快照带
        # showdown 终局标记，Ante 8 与无尽层每 8 章只从 showdown 子池抽。
        "bossDefs": bdefs,
        "bossSeen": [],
        "boss": "",
        # B8 新增计数（旧会话缺字段全部 .get 兜底）：mostPlayed = Ox 在关初
        # 定格的「最常打牌型」；antePlayed = The Pillar 本 Ante 已打过的 cid；
        # soldAtBlind = Verdant Leaf 解除判定的卖小丑基线；fdSeq/bellSeq =
        # 抽牌面朝下 / 铃指认的每关随机流序号；fdFirstPending = The House
        # 「只翻本关首手」开关（首关发牌后复位）。
        "mostPlayed": "",
        "antePlayed": [],
        "soldAtBlind": 0,
        "fdSeq": 0,
        "bellSeq": 0,
        "fdFirstPending": False,
        # 2026-11-16 决策权批：bossNext = 本 Ante 的 Boss 预告（进 Ante 即定下，
        # 小盲/大盲关就能看到）；bossMuted = 免疫道具已用（本关词条失效）；
        # bossRerolls = 本 Ante 已花钱重骰次数（换 Ante 清零）。
        "bossNext": "",
        "bossMuted": False,
        "bossRerolls": 0,
        "blindTypes": [],
        # P7-1 标签（会话快照 + 持有队列；旧存档无 tagDefs = 无标签池）
        "tagDefs": tag_defs(tcfg),
        "tags": [],
        "skipCount": 0,
        "blindTouched": False,
        "handBonus": 0,
        "shopFree": False,
        "doubleTag": False,
        # T2 标签延迟挂点：下一店免费包/免费小丑/额外信物；Boss 免费重骰；
        # 本局累计未用弃牌（废料标签计价）
        "tagFreePacks": [],
        "tagFreeJokers": [],
        "tagVoucherExtra": 0,
        "bossFreeRerolls": 0,
        "unusedDiscards": 0,
        # P7-3 消耗品（星球/塔罗 ×2 槽）+ 商店消耗品/补充包（旧存档无 = 空，
        # 全部消费入口都走 .get，兼容）
        "cdefs": consumable_defs(ccfg),
        "consumables": [],
        "consumableSeq": 1,
        "lastConsumable": "",
        "shopConsumable": "",
        "pendingPack": [],
        # Voucher（数据驱动；旧存档无 vdefs = 无 Voucher 系统，商店位恒空，兼容）
        "vdefs": voucher_defs(vcfg),
        "vouchers": [],
        "vouchNo": 0,
        "shopVoucher": "",
        "shopVoucher2": "",
        # 下一店免费小丑（T2 标签：稀有/版本/免费货位）
        "shopFreeIds": [],
        # P7-4 增强/版本/蜡封（开局定格；旧存档无 edefs = 内建兜底）
        "edefs": enhancement_defs(ecfg),
        "cardMods": {},
        "cardIds": True,
        "lastHandType": "",
        "consUseNo": 0,
        "shopEds": {},
    }
    # C2：本局可生成小丑池的稀有度计数（The Soul requires.legendary 判定）。
    # 必须在 jokerPool/chDefs 就位之后算；旧会话无该字段 = 空池（休眠兜底）。
    sess["jokerRarities"] = _joker_rarity_counts(sess, jcfg)
    # C1 挑战起始注入（信物/小丑/消耗品）：必须在首关 effective_* 之前——
    # 信物 mod（抓手类 +1 手）与起始小丑 mod（Juggler 手牌 +1）都吃同一条加算链
    # D2：牌组起始物先于挑战注入（挑战可继续叠加；槽位/持有判定同源）
    # CC：起始注入（专精开局升级 → 随机小丑占正常槽位，走 _can_add_joker 同一口径）
    # ITEM：道具起始注入最后（路人小丑占正常槽位，同一管线；服务端已拦挑战局带道具）
    _deck_start_inject(sess, jcfg)
    _ch_start_inject(sess, jcfg)
    _cc_start_inject(sess, jcfg)
    _item_start_inject(sess, jcfg)
    # 牌组修正要在首关发牌前生效（红/蓝/黑的手数/弃牌、彩绘的手牌上限）；
    # S1 赌注修正同批生效（蓝 -1 弃牌 / money_start / 目标分乘比）；
    # C1 挑战 rules 加算（money_start/hands/...）同一条链；CC 同链
    #（「手头紧」money_start -4 → 开局 $0）
    sess["hands"] = effective_hands(sess, jcfg)
    sess["discards"] = effective_discards(sess, jcfg)
    sess["money"] += stake_sum(sess, "money_start") \
        + challenge_sum(sess, "money_start") \
        + cc_sum(sess, "money_start", "n")
    sess["blindReq"] = stake_blind_req(sess, 1, 0)
    sess["deck"] = _new_deck(sess, 1)
    if cc_selected(sess):
        _cc_start_deck_mods(sess)   # CC2 磐石/钢铁开局：整副牌随机 N 张贴 enh
                                    # （cardMods 持久化；必须在发牌前——此刻
                                    # 整副牌都在 deck 里，随机覆盖全牌组）
    _deal(sess, jcfg)
    sess["fdFirstPending"] = False
    _blind_start_make(sess, jcfg)        # P10a：Riff-Raff/Cartomancer 开局造卡
    # 2026-11-16 决策权批：进 Ante 1 就把本 Ante 的 Boss 定下来（预告口径），
    # 玩家在小盲/大盲关的商店里就能照着买对策；不在 Boss 关现抽。
    sess["bossNext"] = _pick_boss(sess, salt="bossnext")
    # B8：开局盲注应用段（Ante 1 无橡果/铃词条，但保持与 _advance_blind 同构）
    _blind_start_apply(sess, jcfg)
    return sess


def _draw_one(sess):
    """从牌堆抽 1 张（牌堆空时把弃牌堆按 seed 洗回，P7-3.5 同款）；两堆全空
    返回 None。抽出的牌先剥掉上一轮遗留的 fd/bell 临时标记（弃牌堆里的物理
    牌原样进堆，重抽必须还原成「明牌、无强制」）。"""
    if not sess["deck"]:
        pile = list(sess.get("discardPile") or [])
        if not pile:
            return None
        sess["reshuffleNo"] = sess.get("reshuffleNo", 0) + 1
        rng = _Rng(sess["seed"], "discard", sess["reshuffleNo"])
        for i in range(len(pile) - 1, 0, -1):
            j = rng.draw() % (i + 1)
            pile[i], pile[j] = pile[j], pile[i]
        sess["deck"] = pile
        sess["discardPile"] = []
    c = _apply_card_mods(sess, sess["deck"].pop(0))
    c.pop("fd", None)
    c.pop("bell", None)
    return c


def _fd_rule(sess):
    """当前盲注的面朝下规则（数据 param.fd：first=首手 / chance=1/N 掷骰 /
    after_play=出牌后补牌 / face=人头牌）；非 face-down 词条 = None。"""
    fx = _boss_fx(sess)
    if fx.get("effect") != "facedown":
        return None
    return fx.get("param") or {}


def _mark_facedown(sess, c, jcfg, after_play=False):
    """抽牌时按词条规则打 fd 标记（Balatro：面朝下的牌只是看不见，照样能出、
    照常计分不削弱）。chance 规则每张掷一次 1/denom（锚点 = blindIndex + 本关
    抽牌序 fdSeq，_advance_blind 清零）；face 规则认 Pareidolia 全局人头。
    C2 X-ray Vision 的 face_down_chance 与 Boss 词条独立叠加：每张抽牌都掷
    1/N（独立盐 "cfddown"，同一次抽牌只推进一次 fdSeq）。"""
    p = _fd_rule(sess)
    seq = int(sess.get("fdSeq") or 0)
    boss_chance = False
    if p:
        kind = str(p.get("fd") or "")
        if kind == "first":
            if sess.get("fdFirstPending"):
                c["fd"] = True              # The House：本关首手全部面朝下
        elif kind == "chance":
            try:
                denom = int(p.get("denom", 7))
            except (TypeError, ValueError):
                denom = 7
            seq += 1
            boss_chance = True
            if denom > 0 and rand(sess["seed"], "fddown", sess["blindIndex"],
                                  seq) % denom == 0:
                c["fd"] = True             # The Wheel：1/7 抽到面朝下
        elif kind == "face":
            face_all = _pareidolia(sess, jcfg) if jcfg is not None else False
            if _is_face(c, face_all):
                c["fd"] = True             # The Mark：人头牌面朝下
        elif kind == "after_play":
            if after_play:
                c["fd"] = True             # The Fish：出牌后的补牌面朝下
    try:
        cdenom = int(challenge_rules(sess).get("face_down_chance") or 0)
    except (TypeError, ValueError):
        cdenom = 0
    if cdenom > 0:
        if not boss_chance:
            seq += 1
        sess["fdSeq"] = seq
        if rand(sess["seed"], "cfddown", sess["blindIndex"], seq) % cdenom == 0:
            c["fd"] = True                 # X-ray Vision：1/N 抽牌面朝下
    elif boss_chance:
        sess["fdSeq"] = seq


def _deal(sess, jcfg, after_play=False):
    """补手牌到上限。P7-3.5：牌堆抽空时把弃牌堆按 seed 洗回（Balatro 同款——
    出牌/弃牌进弃牌堆，不立刻回堆，抽空才洗回）。洗回序号进 RNG 锚点，
    同 seed 序列可重放。直接洗回弃牌堆里的物理牌，保留副本身份与独立牌面。
    B8：抽牌统一走 _draw_one（剥临时标记），并按词条规则打 fd 标记
    （after_play 透传给 The Fish 的「出牌后补牌全翻」）。"""
    ensure_card_ids(sess)
    want = effective_hand_size(sess, jcfg)
    while len(sess["hand"]) < want:
        c = _draw_one(sess)
        if c is None:
            break                      # 牌堆与弃牌堆都空：不补
        _mark_facedown(sess, c, jcfg, after_play=after_play)
        sess["hand"].append(c)


def _refill(sess, jcfg, after_play=False):
    """出牌/弃牌后的补牌（B8）：The Serpent 恒抽 3 张（手牌可以超上限，wiki
    原文 always draw 3 cards；牌堆空则抽多少算多少）；其余词条补到手牌上限。
    after_play 供 The Fish 判定「出牌后的补牌面朝下」（弃牌补牌不算）。"""
    if _boss_fx(sess).get("effect") == "serpent":
        ensure_card_ids(sess)
        for _ in range(3):
            c = _draw_one(sess)
            if c is None:
                break
            _mark_facedown(sess, c, jcfg, after_play=after_play)
            sess["hand"].append(c)
    else:
        _deal(sess, jcfg, after_play=after_play)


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
    bp = st["score_bp"]
    ev["after"] = {"chips": st["chips"], "mult": st["mult"], "bp": bp,
                   "score": st["chips"] * st["mult"] * bp // 10000}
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
            # P8：xmult 走基点数整数运算（1.5 → 150bp；2 → 200bp），
            # factor 复跑语义保持不变（n 已乘 factor，再换算基点）。
            _apply_xmult(st, _xmul_pct(n))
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
    if key == "rerolls":                      # P8 Flash Card：本局累计重掷
        return int(sess.get("rerolls") or 0)
    if key == "cards_removed":                # P9 Erosion：本局累计销毁牌数
        return cards_removed(sess)
    if key == "packs_skipped":                # P10a Red Card：本局跳过补充包次数
        return int(sess.get("packsSkipped") or 0)
    if key == "tarots_used":                  # P10a Fortune Teller：本局用塔罗次数
        return int(sess.get("tarotsUsed") or 0)
    if key == "steel_cards":                  # J2 Steel Joker：全牌组钢铁牌数
        return _deck_enh_count(sess, "steel")
    if key == "stone_cards":                  # J2 Stone Joker：全牌组石头牌数
        return _deck_enh_count(sess, "stone")
    if key == "enhanced_cards":               # J2 Driver's License 类
        return _deck_enh_count(sess)
    if key == "blinds_skipped":               # J2 Throwback：本局跳关次数
        return int(sess.get("skipCount") or 0)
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


def _has_scored_face(played, scoring, face_all=False):
    return any((not _is_stone(played[i])) and _is_face(played[i], face_all)
               for i in scoring)


def _growth_cond_ok(played, scoring, cond, four_fingers=False,
                    smeared=False, shortcut=False, face_all=False):
    if cond is None:
        return True
    if cond == "cards_eq:4":
        return len(played) == 4
    if cond == "no_face_scored":
        return not _has_scored_face(played, scoring, face_all)
    return contains(played, cond, four_fingers, smeared, shortcut)


def _growth_resets_this_hand(jdef, played, scoring, face_all=False):
    """reset_on 触发：本手计分含人头牌 → 该项清零且当手不贡献（Ride the Bus）。
    P10b：Pareidolia 下所有非石头计分牌都算人头 → 每手都清零。"""
    g = jdef.get("growth") or []
    return (any(item.get("reset_on") == "face_scored" for item in g)
            and _has_scored_face(played, scoring, face_all))


def _static_cond_ok(sess, played, cond, four_fingers=False,
                    smeared=False, shortcut=False, held_cards=None,
                    face_all=False):
    """static 触发的 cond 门：cards_le:N / discards_zero / boss_blind /
    held_suits:0,2（P10b Blackboard：手中剩余牌全为指定花色）/ 牌型 contains。"""
    if cond is None:
        return True
    if cond == "discards_zero":
        return sess["discards"] == 0
    if cond == "boss_blind":                  # P9 Matador：本关是 Boss 关
        return int(sess.get("blindNo") or 0) == 2
    if cond.startswith("held_suits:"):
        # P10b Blackboard：wild 算任意花色（跳过），stone 无花色不计（跳过）；
        # 其余每张都必须在集合里。空手牌 = 全称命题空真。
        want = {int(x) for x in cond.split(":", 1)[1].split(",") if x != ""}
        for c in (held_cards or []):
            if _is_stone(c) or _is_wild(c):
                continue
            if int(c["s"]) not in want:
                return False
        return True
    return contains(played, cond, four_fingers, smeared, shortcut)


def _all_cards(sess):
    """手里 + 牌堆 + 弃牌堆 + 隐生/额外牌（牌组构成统计用，J2）。
    同一物理牌按 cid 去重（extraCards 与牌堆里的副本共享 cid，避免双计）。"""
    out, seen = [], set()
    for c in (list(sess.get("hand") or []) + list(sess.get("deck") or [])
              + list(sess.get("discardPile") or [])
              + list(sess.get("extraCards") or [])):
        cid = c.get("cid")
        if cid:
            if cid in seen:
                continue
            seen.add(cid)
        out.append(c)
    return out


def _deck_enh_count(sess, enh=""):
    if enh:
        return sum(1 for c in _all_cards(sess) if (c.get("enh") or "") == enh)
    return sum(1 for c in _all_cards(sess) if c.get("enh"))


def _target_suit(sess):
    """J2 每关轮换目标花色（Ancient Joker / Castle）：seed + blindIndex 派生。"""
    return rand(sess["seed"], "target_suit", sess.get("blindIndex", 1), 0) % 4


def _target_card(sess):
    """J2 每关轮换目标牌（The Idol）：返回 (rank, suit)。"""
    i = rand(sess["seed"], "target_card", sess.get("blindIndex", 1), 0) % 52
    return 2 + i % 13, i // 13


def _joker_expired(sess, jk, jdef):
    """J2 限次小丑（Seltzer）：`retrigger.expire_hands` 用尽后效果停摆。
    旧会话无计数器 = 赋予起值（不改存档，读取侧兜底）。"""
    n = (jdef or {}).get("retrigger", {}).get("expire_hands")
    if not n:
        return False
    try:
        n = int(n)
    except (TypeError, ValueError):
        return False
    return int(jk.get("rh", n) or 0) <= 0


def _j2_xmult_events(sess, jcfg, jdef, jk, htype, played, scoring, st, br,
                     slot):
    """J2 新增乘区词表（全部可选、旧卡零影响）：
      xmult_if          "final_hand" / "hand_type_repeated" / "enhanced_deck_ge:N"
      xmult_empty       {base, per}  每空槽 ×per（Joker Stencil）
      xmult_per_rarity  {rarity, xmult}  其他每张该稀有度 ×xmult（Baseball Card）
      xmult_target      {kind:"suit"|"card", xmult}  每张命中计分牌 ×xmult
                        （Ancient Joker / The Idol，目标每关 seed 轮换）
      xmult_cycle       {every, xmult}  每 every 手触发一次（Loyalty Card）
      xmult_decay       {base, step}    本关每弃一次 -step（Ramen）
      per_blind_xmult   n               每次选盲注 +n（Madness）
      sell_sum_mult     true            其他小丑卖价总和加进倍率（Swashbuckler）
    """
    d = jdef or {}

    def emit_x(pct, tag):
        if pct <= 0:
            return
        _apply_xmult(st, pct)
        _emit(br, st, "joker", slot, xmult=pct / 100.0, j2=tag)

    cond = str(d.get("xmult_if") or "")
    try:
        xv = float(d.get("xmult") or 0)
    except (TypeError, ValueError):
        xv = 0
    if cond and xv:
        ok = False
        if cond == "final_hand":
            ok = int(sess.get("hands") or 0) <= 0
        elif cond == "hand_type_repeated":
            ok = (sess.get("blindTypes") or []).count(htype) > 1
        elif cond.startswith("enhanced_deck_ge:"):
            try:
                ok = _deck_enh_count(sess) >= int(cond.split(":", 1)[1])
            except ValueError:
                ok = False
        elif cond == "boss_blind":
            ok = int(sess.get("blindNo") or 0) == 2
        if ok:
            emit_x(_xmul_pct(xv), "xmult_if")

    emp = d.get("xmult_empty") or {}
    if emp:
        try:
            base = float(emp.get("base", 1) or 0)
            per = float(emp.get("per", 1) or 0)
        except (TypeError, ValueError):
            base = per = 0
        empty = max(0, effective_joker_slots(sess) - len(sess.get("jokers") or []))
        pct = _xmul_pct((base + per * empty) if (base or per) else 0)
        if pct > 100:
            emit_x(pct, "xmult_empty")

    pr = d.get("xmult_per_rarity") or {}
    if pr:
        want = str(pr.get("rarity") or "")
        try:
            px = float(pr.get("xmult") or 1)
        except (TypeError, ValueError):
            px = 1
        n = 0
        for _, nd, njk in _eff_defs(sess, jcfg):
            if njk is jk:
                continue
            if not _joker_perished(sess, njk) and _rarity_of(nd) == want:
                n += 1
        if n and px > 1:
            for _ in range(n):
                emit_x(_xmul_pct(px), "xmult_per_rarity")

    tg = d.get("xmult_target") or {}
    if tg:
        kind = str(tg.get("kind") or "")
        try:
            tx = float(tg.get("xmult") or 1)
        except (TypeError, ValueError):
            tx = 1
        if tx > 1 and kind:
            hits = 0
            if kind == "suit":
                suit = _target_suit(sess)
                hits = sum(1 for i in scoring
                           if not _is_stone(played[i])
                           and (_is_wild(played[i]) or int(played[i]["s"]) == suit))
            elif kind == "card":
                tr, ts = _target_card(sess)
                hits = sum(1 for i in scoring
                           if int(played[i]["r"]) == tr
                           and int(played[i]["s"]) == ts)
            for _ in range(hits):
                emit_x(_xmul_pct(tx), "xmult_target")

    cyc = d.get("xmult_cycle") or {}
    if cyc:
        try:
            every = max(1, int(cyc.get("every") or 1))
            cx = float(cyc.get("xmult") or 1)
        except (TypeError, ValueError):
            every, cx = 1, 1
        if cx > 1 and int(sess.get("playCount") or 0) % every == 0:
            emit_x(_xmul_pct(cx), "xmult_cycle")

    dec = d.get("xmult_decay") or {}
    if dec:
        try:
            base = float(dec.get("base") or 1)
            step = float(dec.get("step") or 0)
        except (TypeError, ValueError):
            base, step = 1, 0
        pct = _xmul_pct(base) - int(round(step * 100)) * int(
            sess.get("discardsUsed") or 0)
        if pct > 100:
            emit_x(pct, "xmult_decay")

    try:
        pb = float(d.get("per_blind_xmult") or 0)
    except (TypeError, ValueError):
        pb = 0
    n = int(jk.get("bx") or 0) if isinstance(jk, dict) else 0
    if pb > 0 and n > 0:
        pct = _xmul_pct(1 + pb * n)
        if pct > 100:
            emit_x(pct, "per_blind_xmult")

    if d.get("sell_sum_mult"):
        total = sum(sell_value_for(sess, (jcfg.get(j.get("id")) or {}), j)
                    for j in (sess.get("jokers") or []) if j is not jk)
        if total:
            st["mult"] += total
            _emit(br, st, "joker", slot, mult=total, j2="sell_sum_mult")


def _card_pass(sess, jcfg, played, scoring, st, br, rng_c, skip_uid=None):

    """出牌牌面左→右：每张先加面值筹码（石头牌无面值），再按「版本 → 增强
    → 蜡封 → 小丑槽左→右 card_scored」的同一次触发结算；首张计分牌（retrigger.
    on 定位）与红封复跑都按次数同序复跑（含其 card_scored 小丑，chance 不重掷）。
    P7-4：增强/蜡封/版本都在这张牌的触发序列内，每张牌每次触发独立掷 Lucky。
    P10b：Pareidolia 下人头判定全局放开；Hack（retrigger.on=card_match）按
    条件逐张复跑；所有概率走 _odds（Oops! All 6s 翻倍）。
    B8：skip_uid = Crimson Heart 本手禁用的小丑（card_scored / chance 全跳）。"""
    order = sorted(scoring)
    face_all = _pareidolia(sess, jcfg)
    dbl = _double_odds(sess, jcfg)
    first_face = None                     # face_first：首个计分人头牌（石头/削弱不算）
    for i in order:
        if _is_debuffed(sess, played[i], jcfg):
            continue
        if not _is_stone(played[i]) and _is_face(played[i], face_all):
            first_face = i
            break
    rts = []                              # (slot, times, on, cond) 保槽序
    for slot, jk in enumerate(sess["jokers"]):
        if _joker_perished(sess, jk):
            continue                      # S1 易逝失效：复跑来源一并失效
        jdef_r, jk_r = _eff_joker(sess, jcfg, slot)
        if jdef_r and jk_r is not jk and _joker_perished(sess, jk_r):
            continue                      # J2：复制到的卡失效
        rt = (jdef_r or {}).get("retrigger")
        if rt and not _joker_expired(sess, jk_r, jdef_r):
            rts.append((slot, rt.get("times", 1), rt.get("on", "first_scored"),
                        rt.get("cond")))

    def fire_effect(ci, prefix, eid, kind, step):
        """按数据文件的 effect/param 应用一次增强或版本（发 card 事件）。"""
        d = _edef(sess, kind, eid)
        eff = d.get("effect") or ""
        p = d.get("param") or {}
        if eff == "chips":
            n = int(p.get("chips", 0))
            if n:
                st["chips"] += n
                _emit(br, st, "card", ci, chips=n, src=prefix, enh=eid)
        elif eff == "mult":
            n = int(p.get("mult", 0))
            if n:
                st["mult"] += n
                _emit(br, st, "card", ci, mult=n, src=prefix, enh=eid)
        elif eff in ("xmult", "glass"):
            x = float(p.get("xmult", 1))
            if x != 1:
                # 增强 Glass ×2 / 牌版本 Poly ×1.5 等统一按 pct 归类
                _apply_xmult(st, _xmul_pct(x))
                _emit(br, st, "card", ci, xmult=p.get("xmult", x),
                      src=prefix, enh=eid)
        elif eff == "stone":
            n = int(p.get("chips", 0))
            if n:
                st["chips"] += n
                _emit(br, st, "card", ci, chips=n, src=prefix, enh=eid)
        elif eff == "lucky":
            # 每次触发（含红封/Chad 复跑）独立掷；money 只进钱，mult 进分
            # P10b：概率走 _odds（Oops! All 6s 下 1/5→2/5、1/15→2/15）
            md = int(p.get("mult_denom", 5)) or 5
            if _odds(rand(sess["seed"], "lucky", sess["blindIndex"],
                          sess["playCount"], ci, step, 0), 1, md, dbl):
                n = int(p.get("mult", 20))
                st["mult"] += n
                # P9 Lucky Cat：每次幸运成功触发计数（+倍率与 +$ 各算一次）
                sess["luckyTriggers"] = int(sess.get("luckyTriggers") or 0) + 1
                _emit(br, st, "card", ci, mult=n, src=prefix, enh=eid, lucky="mult")
            yd = int(p.get("money_denom", 15)) or 15
            if _odds(rand(sess["seed"], "lucky", sess["blindIndex"],
                          sess["playCount"], ci, step, 1), 1, yd, dbl):
                n = int(p.get("money", 20))
                sess["money"] += n
                sess["luckyTriggers"] = int(sess.get("luckyTriggers") or 0) + 1
                _emit(br, st, "card", ci, money=n, src=prefix, enh=eid, lucky="money")
        # wild / steel / gold_held：非计分段效果

    def score_one(i, allow_first, step):
        c = played[i]
        if _is_debuffed(sess, c, jcfg):
            return                        # P8 削弱：无面值/无增强/无触发
        if not _is_stone(c):              # 石头无面值，只吃增强 +50
            cv = chip_value(c["r"])
            st["chips"] += cv
            _emit(br, st, "card", i, chips=cv)
        bonus = int(_card_mod(sess, c).get("chip") or 0)   # J2 Hiker 永久 +chips
        if bonus:
            st["chips"] += bonus
            _emit(br, st, "card", i, chips=bonus, src="cardmod")
        bm = int(_card_mod(sess, c).get("mult") or 0)
        if bm:
            st["mult"] += bm
            _emit(br, st, "card", i, mult=bm, src="cardmod")
        ed = c.get("ed") or ""
        if ed:
            fire_effect(i, "ed", ed, "editions", step)
        enh = c.get("enh") or ""
        if enh:
            fire_effect(i, "enh", enh, "enhancements", step)
        seal = c.get("seal") or ""
        if seal:
            sd = _edef(sess, "seals", seal)
            if (sd.get("effect") or "") == "seal_gold":
                n = int((sd.get("param") or {}).get("money", 3))
                if n:
                    sess["money"] += n
                    _emit(br, st, "card", i, money=n, src="seal", seal=seal)
        for slot, jk in enumerate(sess["jokers"]):
            if _joker_perished(sess, jk):
                continue                  # S1 易逝失效：card_scored 不触发
            if skip_uid is not None and jk.get("uid") == skip_uid:
                continue                  # B8 Crimson Heart：本手被禁用
            jdef, jk_e = _eff_joker(sess, jcfg, slot)
            if not jdef or (jk_e is not jk and _joker_perished(sess, jk_e)):
                continue
            if _joker_expired(sess, jk_e, jdef):
                continue
            if jdef.get("trigger") != "card_scored":
                continue
            cond = jdef.get("cond")
            if cond == "face_first":
                if _is_stone(played[i]) or not _is_face(played[i], face_all):
                    continue
                if i != first_face or not allow_first:
                    continue
            elif not card_match(played[i], cond, face_all):
                continue
            _fire_ops(jdef.get("ops"), sess, st, br, "joker", slot)

    tgt_first = next((i for i in order
                      if not _is_debuffed(sess, played[i], jcfg)), None)
    tgt_face = first_face
    for i, c in enumerate(played):
        if i not in scoring:
            continue
        if _is_debuffed(sess, c, jcfg):
            continue                      # 削弱牌不触发红封/复跑/chance
        step = 0
        score_one(i, True, step)
        step += 1
        # 红封：该牌额外重触发 times 次（与 Chad 同序；复跑含增强/版本/蜡封/
        # card_scored 小丑，Lucky 逐次重掷，小丑 chance 不重掷）
        red = _edef(sess, "seals", c.get("seal") or "")
        red_times = 0
        if (red.get("effect") or "") == "seal_red":
            red_times = max(0, int((red.get("param") or {}).get("times", 1)))
        for _ in range(red_times):
            score_one(i, True, step)
            step += 1
        for slot, times, on, rcond in rts:   # 红队定稿：retrigger 归出牌段
            if on == "card_match":
                # P10b Hack：每张计分匹配牌都复跑（rank_any:2,3,4,5）
                if not card_match(played[i], rcond, face_all):
                    continue
            elif on == "all_scored":
                pass                      # J2 Seltzer：每张计分牌复跑
            elif on == "final_hand":
                if int(sess.get("hands") or 0) > 0:
                    continue              # J2 Dusk：仅本关最后一手
            elif i != (tgt_first if on == "first_scored" else tgt_face):
                continue
            for _ in range(times):
                score_one(i, True, step)    # 复跑同序含 card_scored 小丑
                step += 1
        for slot, jk in enumerate(sess["jokers"]):
            if _joker_perished(sess, jk):
                continue                  # S1 易逝失效：chance 不掷
            if skip_uid is not None and jk.get("uid") == skip_uid:
                continue                  # B8 Crimson Heart：本手被禁用
            jdef, jk_e = _eff_joker(sess, jcfg, slot)
            if not jdef or (jk_e is not jk and _joker_perished(sess, jk_e)):
                continue
            if _joker_expired(sess, jk_e, jdef):
                continue
            ch = jdef.get("chance")
            if ch and ch.get("on", "card_scored") == "card_scored":
                if ch.get("cond") and not card_match(c, ch["cond"], face_all):
                    continue
                if _odds(rng_c.draw(), 1, ch["denom"], dbl):
                    if ch.get("make") == "tarot":     # P10a 8 Ball
                        _give_random_tarot(sess)
                    elif ch.get("make") == "spectral":
                        _give_random_spectral(sess)
                    money = int(ch.get("money") or 0)
                    if money:
                        sess["money"] += money
                    try:
                        cx = float(ch.get("xmult") or 0)
                    except (TypeError, ValueError):
                        cx = 0
                    if cx > 1:                # J2 Bloodstone：命中 ×xmult
                        _apply_xmult(st, _xmul_pct(cx))
                        _emit(br, st, "card", i, xmult=cx, src="chance")



def _joker_pass(sess, jcfg, played, scoring, htype, st, br, rng_m,
                four_fingers=False, smeared=False, shortcut=False,
                held_cards=None, skip_uid=None):
    """小丑槽左→右：static / hand_contains / scaler / growth 现值 / random /
    xgrowth。无 trigger 的机制位卡（growth-only/xgrowth-only）也在此贡献。
    P7-4：小丑携带的版本（foil/holo/poly）在它自己的槽位先结算，再跑该卡
    自身效果（Negative 只改槽位容量，无计分效果）。
    P9：smeared/shortcut 透传给 contains（Smeared 同花 / Shortcut 跳点顺子）。
    P10a：held_cards = 本手未打出的手牌；hand_contains 卡可带 held_cond 门
    （Superposition：手里留 A）+ make:"tarot" 造塔罗。
    P10b：Pareidolia 全局人头（static held_suits 门 / held_cond face）。
    B8：skip_uid = Crimson Heart 本手禁用的小丑（版本加成一并跳过）。"""
    face_all = _pareidolia(sess, jcfg)
    for slot, jk_self in enumerate(sess["jokers"]):
        if _joker_perished(sess, jk_self):
            continue                      # S1 易逝失效：版本加成与全部效果停摆
        if skip_uid is not None and jk_self.get("uid") == skip_uid:
            continue                      # B8 Crimson Heart：本手被禁用
        jdef, jk = _eff_joker(sess, jcfg, slot)
        if not jdef:
            continue
        if jk is not jk_self and _joker_perished(sess, jk):
            continue                      # J2 复制到的卡失效 = 复制不生效
        if _joker_expired(sess, jk, jdef):
            continue                      # J2 限次卡（Seltzer）次数用尽
        ed = jk_self.get("ed") or ""
        if ed:
            d = _edef(sess, "editions", ed)
            eff = d.get("effect") or ""
            p = d.get("param") or {}
            if eff == "chips":
                n = int(p.get("chips", 0))
                if n:
                    st["chips"] += n
                    _emit(br, st, "joker", slot, chips=n, src="ed", ed=ed)
            elif eff == "mult":
                n = int(p.get("mult", 0))
                if n:
                    st["mult"] += n
                    _emit(br, st, "joker", slot, mult=n, src="ed", ed=ed)
            elif eff == "xmult":
                x = float(p.get("xmult", 1))
                if x != 1:
                    _apply_xmult(st, _xmul_pct(x))
                    _emit(br, st, "joker", slot, xmult=p.get("xmult", x),
                          src="ed", ed=ed)
        trig = jdef.get("trigger")
        if trig == "static":
            if _static_cond_ok(sess, played, jdef.get("cond"), four_fingers,
                               smeared, shortcut, held_cards, face_all):
                _fire_ops(jdef.get("ops"), sess, st, br, "joker", slot)
        elif trig == "hand_contains":
            if contains(played, jdef.get("cond"), four_fingers, smeared,
                        shortcut):
                hc = jdef.get("held_cond")
                if hc is None or any(card_match(c, hc, face_all)
                                     for c in (held_cards or [])):
                    _fire_ops(jdef.get("ops"), sess, st, br, "joker", slot)
                    if jdef.get("make") == "tarot":  # P10a：造塔罗（槽满不生成）
                        _give_random_tarot(sess)
                    elif jdef.get("make") == "spectral":  # J2 Séance
                        _give_random_spectral(sess)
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
        if gc and not _growth_resets_this_hand(jdef, played, scoring, face_all):
            gv = _growth_contrib(jk, jdef)
            if gv:
                k, v = gv
                if k == "chips":
                    st["chips"] += v
                    _emit(br, st, "joker", slot, chips=v)
                else:
                    st["mult"] += v
                    _emit(br, st, "joker", slot, mult=v)
        xg = jdef.get("xgrowth")
        if xg:
            # P8 乘区成长：分数级倍率累积进 score_bp（整数倍时落回 mult）。
            # J2：计数可带 div（Yorick 每 23 次弃牌 +1）与实例计数（Obelisk）。
            n = _xgrowth_count(sess, xg, jk)
            try:
                div = max(1, int(xg.get("div") or 1))
            except (TypeError, ValueError):
                div = 1
            n //= div
            try:
                bp = int(xg.get("bp") or 0)
            except (TypeError, ValueError):
                bp = 0
            pct = 100 + bp * n
            if pct > 100:
                _apply_xmult(st, pct)
                _emit(br, st, "joker", slot, xmult=pct / 100.0, xgrowth=n)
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
        _j2_xmult_events(sess, jcfg, jdef, jk, htype, played, scoring,
                         st, br, slot)


def _held_pass(sess, jcfg, played, scoring, played_hand_idx, st, br,
               skip_uid=None):
    """held 类（每手，红队定稿在 joker 段之后）：先结算钢铁增强（持有牌逐张
    ×1.5 倍率，手牌左→右），再 held_card / held_lowest_mult 按小丑槽左→右。
    P8：削弱牌在 held 段完全不触发（Steel/held_card/held_lowest_mult 都跳过）；
    Mime（retrigger_held）让每个 held 触发额外执行 n 次（多张累加）。
    （retrigger 归出牌段；chance:on held 归关底。）
    B8：skip_uid = Crimson Heart 本手禁用的小丑（held_card/held_lowest_mult 跳）。
    （Steel 是牌面增强不是小丑，不吃小丑禁用。）"""
    hand = sess["hand"]
    face_all = _pareidolia(sess, jcfg)
    held = [i for i in range(len(hand)) if i not in played_hand_idx]
    held_live = [i for i in held if not _is_debuffed(sess, hand[i], jcfg)]
    times = 1 + _held_retrigger(sess, jcfg)
    for i in held_live:                   # P7-4：钢铁牌持有 ×1.5（向下取整）
        c = hand[i]
        if (c.get("enh") or "") != "steel":
            continue
        x = _exmult(sess, "enhancements", "steel", 1.5)
        if x != 1:
            for _ in range(times):        # P8 Mime：额外触发
                _apply_xmult(st, _xmul_pct(x))
                _emit(br, st, "held", i, xmult=x, src="enh", enh="steel")
    for slot, jk in enumerate(sess["jokers"]):
        if _joker_perished(sess, jk):
            continue                      # S1 易逝失效：held 类停摆
        if skip_uid is not None and jk.get("uid") == skip_uid:
            continue                      # B8 Crimson Heart：本手被禁用
        jdef, jk_e = _eff_joker(sess, jcfg, slot)
        if not jdef or (jk_e is not jk and _joker_perished(sess, jk_e)):
            continue
        if _joker_expired(sess, jk_e, jdef):
            continue
        if jdef.get("trigger") == "held_card":
            for i in held_live:
                if card_match(hand[i], jdef.get("cond"), face_all):
                    for _ in range(times):
                        _fire_ops(jdef.get("ops"), sess, st, br, "held", i)
        if "held_lowest_mult" in jdef:
            if held_live:
                mi = min(held_live, key=lambda i: (hand[i]["r"], i))
                v = jdef["held_lowest_mult"] * hand[mi]["r"]   # 点数 r，A=14→+28
                for _ in range(times):
                    st["mult"] += v
                    _emit(br, st, "held", mi, mult=v)


def _crimson_uid(sess):
    """B8 Crimson Heart：本手被禁用的随机小丑 uid（每手由 seed 重掷一个、
    整手结算期间保持——出牌段/小丑段/held 段都跳过它；关底 round_end 结算
    不是「一手」，不受影响，本站口径）。无小丑 / 词条不在 / 已静音 = None。"""
    if _boss_fx(sess).get("effect") != "crimson":
        return None
    js = sess.get("jokers") or []
    if not js:
        return None
    return js[rand(sess["seed"], "crimson", sess.get("blindIndex", 1),
                   sess.get("playCount", 0)) % len(js)].get("uid")


def score_play(sess, jcfg, played, played_hand_idx):
    """§5 冻结顺序算一手。返回 (score, breakdown, htype, scoring集合)。全整数。
    played_hand_idx = 出的牌在手牌里的下标集合（held 段判定手中剩余牌用）。
    P8 分数级乘区：st["score_bp"] 从 10000（×1.0）起累积，最终
    chips × mult × bp // 10000 只取整一次。
    B8：Crimson Heart 在场时按 _crimson_uid 禁用一个小丑（三段全跳）。"""
    st = {"chips": 0, "mult": 0, "score_bp": 10000}
    br = []
    ff = _four_fingers(sess, jcfg)
    sm = _smeared(sess, jcfg)
    sc = _shortcut(sess, jcfg)
    htype, scoring_idx = hand_type(played, ff, sm, sc)
    ensure_hand_levels(sess)                 # 旧会话缺秘密牌型键时先补齐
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
    for i, c in enumerate(played):
        if _is_stone(c):
            scoring.add(i)               # P7-4：石头牌不参与组合，但打出必计分
    if any(jcfg.get(j["id"], {}).get("score_all") for j in sess["jokers"]
           if not _joker_perished(sess, j)):
        scoring = set(range(len(played)))
    rng_c = _Rng(sess["seed"], "chance", sess["playCount"])
    rng_m = _Rng(sess["seed"], "misprint", sess["playCount"])
    held_cards = [c for i, c in enumerate(sess["hand"])
                  if i not in played_hand_idx]
    _card_pass(sess, jcfg, played, scoring, st, br, rng_c,
               skip_uid=_crimson_uid(sess))
    _joker_pass(sess, jcfg, played, scoring, htype, st, br, rng_m, ff, sm, sc,
                held_cards, skip_uid=_crimson_uid(sess))
    _held_pass(sess, jcfg, played, scoring, played_hand_idx, st, br,
               skip_uid=_crimson_uid(sess))
    # CC 牌型税（偏科税/对子税/同花税…）：命中牌型的本手得分 ×pct%（分数级
    # 乘区，全整数；逐条相乘——category 限制下当前最多 1 条）。breakdown 带
    # kind="cc" 事件，前端计分流水按 ×0.9/×0.85 展示。
    for tid, tpct in cc_hand_taxes(sess, htype):
        _apply_xmult(st, tpct)
        _emit(br, st, "cc", tid, xmult=tpct / 100.0)
    # CC2 首手失手：本关首次出牌得分 ×pct%（分数级乘区；ccFirstPlayed 标记
    # 由 play_hand 在本手结算后写，score_play 保持只读——审计/单测直接调
    # score_play 时同样按「首手」口径吃税）。
    for tid, fpct in cc_first_play_taxes(sess):
        _apply_xmult(st, fpct)
        _emit(br, st, "cc", tid, xmult=fpct / 100.0)
    # Observatory（Voucher）：消耗品槽里的星球卡给对应牌型每手 ×xmult（逐张
    # 结算，多张同牌型星球可叠；分数级乘区累积进 score_bp，全整数）。
    x = voucher_x(sess, "planet_held_xmult", "xmult", 0.0)
    if x and x != 1.0:
        for ck in (sess.get("consumables") or []):
            cd = _cdefs(sess).get(ck.get("id")) or {}
            if cd.get("effect") != "hand_level":
                continue
            if str((cd.get("param") or {}).get("handType") or "") != htype:
                continue
            _apply_xmult(st, _xmul_pct(x))
            _emit(br, st, "voucher", "planet_held_xmult", xmult=x)
    if deck_flag(sess, "plasma"):
        # D2 等离子牌组（wiki）：结算时筹码与倍率取平均后相乘。平均在全部
        # chips/mult 事件之后、分数级乘区 score_bp 之外进行（与 Balatro 的
        # balance 语义一致）；breakdown 追加一条可读事件。
        avg = (st["chips"] + st["mult"]) // 2
        st["chips"] = avg
        st["mult"] = avg
        _emit(br, st, "deck", "plasma", chips=avg, mult=avg)
    if challenge_flag(sess, "chips_cap_money"):
        # C2 Rich get Richer：筹码在乘倍率前不得超过当前现金（wiki 原表）。
        cap = max(0, int(sess.get("money") or 0))
        if st["chips"] > cap:
            st["chips"] = cap
            _emit(br, st, "challenge", "chips_cap_money", chips=cap)
    return st["chips"] * st["mult"] * st["score_bp"] // 10000, br, htype, scoring


# ---------- 目标（To Do List / Mail-In Rebate：每关由 seed 换） ----------

def current_target(sess, jdef):
    t = jdef.get("target") or {}
    i = rand(sess["seed"], "target", sess["blindIndex"], 0)
    if t.get("kind") == "rank":
        return 2 + i % 13
    return BASE_TYPE_KEYS[i % len(BASE_TYPE_KEYS)]


# ---------- 出牌 / 弃牌 ----------

def reorder_joker(sess, frm, to):
    """P7-3.6：小丑槽排序（触发序 = 槽序左→右，乘区位置影响总分——Balatro 同款）。
    在现有小丑列表内移动（空槽在尾部，不参与）；growth 计数器随实例移动。
    v4 pinned（On a Knife's Edge）：钉死最左槽——pinned 本身不可移动，其他
    小丑也不能插到它前面。"""
    js = sess.get("jokers") or []
    if not (isinstance(frm, int) and isinstance(to, int)):
        raise ValueError("位置必须是整数")
    if not (0 <= frm < len(js) and 0 <= to < len(js)):
        raise ValueError("小丑位置非法")
    if frm == to:
        return
    pinned = [i for i, j in enumerate(js)
              if isinstance(j, dict) and j.get("pinned")]
    if frm in pinned:
        raise ValueError("钉在最左槽的小丑不能移动")
    j = js.pop(frm)
    js.insert(to, j)
    if pinned and any(
            isinstance(j2, dict) and j2.get("pinned")
            and any(not isinstance(x, dict) or not x.get("pinned")
                    for x in js[:i])
            for i, j2 in enumerate(js)):
        js.pop(to)                       # 越过 pinned：回滚再拒绝
        js.insert(frm, j)
        raise ValueError("钉在最左槽的小丑前面不能插牌")


def reorder_jokers(sess, order):
    """按实例 uid 批量调整顺序，保留每张牌的成长、版本和贴纸"""
    by_uid = {j["uid"]: j for j in sess["jokers"]}
    if (not isinstance(order, list) or len(order) != len(by_uid)
            or any(type(uid) is not int for uid in order) or set(order) != by_uid.keys()):
        raise ValueError("小丑列表已变动或顺序无效，请重进牌局后再排序")
    sess["jokers"][:] = [by_uid[uid] for uid in order]


def _play_once_hooks(sess, jcfg, played, first_hand):
    """J2 首手触发（Sixth Sense / DNA）：
      play_once:{once_per_blind?,single?,rank?,destroy?,copy_card?,make?}
    返回被永久销毁的牌列表（调用方从 kept 里剔除）。"""
    destroyed = []
    for slot, jk_self in enumerate(list(sess.get("jokers") or [])):
        if _joker_perished(sess, jk_self):
            continue
        jdef, jk = _eff_joker(sess, jcfg, slot)
        if not jdef or (jk is not jk_self and _joker_perished(sess, jk)):
            continue
        spec = jdef.get("play_once") or {}
        if not spec:
            continue
        if spec.get("once_per_blind") and not first_hand:
            continue
        if spec.get("single") and len(played) != 1:
            continue
        if spec.get("rank") is not None:
            try:
                if int(played[0].get("r") or 0) != int(spec["rank"]):
                    continue
            except (TypeError, ValueError):
                continue
        c = played[0]
        if spec.get("destroy"):
            _remove_card_forever(sess, c)
            destroyed.append(c)
        if spec.get("copy_card"):
            cp = {"r": int(c["r"]), "s": int(c["s"])}
            for k in ("enh", "seal", "ed"):
                if c.get(k):
                    cp[k] = c[k]
            _blind_add_card(sess, cp)
        mk = str(spec.get("make") or "")
        if mk == "spectral":
            _give_random_spectral(sess)
        elif mk == "tarot":
            _give_random_tarot(sess)
    return destroyed


def play_hand(sess, jcfg, cards):
    """打一手（服务端权威结算，1–5 张）。返回 {score, handType, breakdown,
    state, blindCleared, over}；非法操作 raise ValueError（Boss 词条拒绝的
    文案带词条名，服务端原样回给前端）。"""
    if sess["phase"] != "blind":
        raise ValueError("当前不在盲注阶段")
    if sess["hands"] <= 0:
        raise ValueError("没有剩余出牌手数")
    ensure_card_ids(sess)
    fx = _boss_fx(sess)
    eff = fx.get("effect")
    if eff == "psychic" and len(cards) != 5:      # The Psychic：必须打满 5 张
        raise ValueError(_boss_msg(fx, "必须打满 5 张牌"))
    idxs = _resolve_cards(sess, cards)
    if eff == "bell":
        bi = _bell_hand_idx(sess)
        if bi is not None and bi not in idxs:
            raise ValueError(_boss_msg(fx, "被强制选中的牌必须一起打出"))
    played_hand_idx = set(idxs)
    played = [sess["hand"][i] for i in idxs]
    htype, _ = hand_type(played, _four_fingers(sess, jcfg),
                         _smeared(sess, jcfg), _shortcut(sess, jcfg))
    blind_types = sess.setdefault("blindTypes", [])
    # 2026-11-17 用户拍板：出牌限制类 Boss（The Eye 重复牌型 / The Mouth 异型）
    # 不再硬拒绝 —— **允许打出，本手 0 分**。原来硬拒绝会在「弃牌用完 + 凑不出指定
    # 牌型」时把局面彻底锁死（服务端拒绝一切出牌、手数也不消耗），只剩认输一条路；
    # 0 分空过让玩家至少能把牌打掉换牌，输赢仍由目标分决定。空过的口径见
    # _void_hand：不结算、不触发任何小丑/牌面效果、不计牌型统计与盲注视听记录
    # （否则等于白送一次弃牌 + 每手成长型小丑的成长）。
    void_why = ""
    if eff == "eye" and htype in blind_types:     # The Eye：每种牌型只许一次
        void_why = _boss_msg(fx, "本关每种牌型只能打一次（%s 已打过）—— 本手 0 分"
                             % _TYPE_CN.get(htype, htype))
    elif eff == "mouth" and blind_types and htype != blind_types[0]:
        void_why = _boss_msg(fx, "本关只许打一种牌型（已定 %s）—— 本手 0 分"
                             % _TYPE_CN.get(blind_types[0], blind_types[0]))
    # C1 挑战：禁用牌型（数据先行——ban_hand_types 在 rules 词表里即生效）
    banned_types = _challenge_banned(sess, "ban_hand_types")
    if htype in banned_types:
        chd = challenge_info(sess) or {}
        raise ValueError("挑战「%s」禁用%s" % (chd.get("name") or "本局",
                                              _TYPE_CN.get(htype, htype)))

    sess["hands"] -= 1                       # 手数先扣（hands_left scaler 口径）
    sess["playCount"] += 1
    sess["blindTouched"] = True              # P7-1：本关已操作，跳过不可用
    if void_why:                             # 0 分空过（见 _void_hand）：不走结算
        return _void_hand(sess, jcfg, played, played_hand_idx, htype, void_why)
    sess["handTypeCounts"][htype] = sess["handTypeCounts"].get(htype, 0) + 1
    blind_types.append(htype)
    score, br, htype, scoring = score_play(sess, jcfg, played, played_hand_idx)
    sess["roundScore"] += score
    sess["lastHandType"] = htype          # P7-4 蓝封：本关最终出牌牌型
    if cc_flag(sess, "first_play_mult"):
        sess["ccFirstPlayed"] = True      # CC2 首手失手：本关首手已打完
    if challenge_flag(sess, "debuff_played"):
        # C2 Double or Nothing：本手算完再永久削弱（本手照常计分，之后不再
        # 提供数值/触发；cid 粒度持久化，跨关重洗仍削弱）。
        for c in played:
            _set_card_mod(sess, c, "debuff", True)

    # 出牌后的成长与目标（不影响本手得分，影响下一手与钱）
    _after_play(sess, jcfg, played, scoring, htype)
    # CC 博爱：本局每种牌型首次打出 +$（ccLovePaid 去重；与本手得分无关）
    lm = cc_first_type_money(sess, htype)
    if lm:
        sess["money"] += lm
    # CC2 连击奖金：连续两手同牌型 +$（跨关也算连续；先判再更新 ccLastType）
    sm_pay = cc_streak_money_pay(sess, htype)
    if sm_pay:
        sess["money"] += sm_pay
    sess["ccLastType"] = htype
    j2_destroyed = _play_once_hooks(sess, jcfg, played,
                                    len(blind_types) == 1)
    if eff == "tooth":                       # The Tooth：每打出 1 张牌 -$1（夹 0）
        sess["money"] = max(0, sess["money"] - len(played))
    if eff == "ox" and htype == sess.get("mostPlayed"):
        # The Ox：打出「最常打牌型」→ 钱包清零（mostPlayed 在关初定格，本关
        # 打什么都不改变判定，Balatro 同款；min Ante 6，详见数据文件）
        sess["money"] = 0

    # P7-4 玻璃：计分后 1/4 破碎（只对计分牌掷一次；destroy 参数数据驱动）
    # P10b：概率走 _odds_hit（Oops! All 6s 下 1/4→2/4）
    broken = set()
    for i in sorted(scoring):
        c = played[i]
        if (c.get("enh") or "") != "glass":
            continue
        denom = max(1, _eparam(sess, "enhancements", "glass", "destroy", 4))
        if _odds_hit(sess, jcfg, 1, denom, sess["seed"], "glass",
                     sess["blindIndex"], sess["playCount"], i):
            broken.add(i)
            _remove_card_forever(sess, c)    # 永久移出牌组（重洗不再出现）
    if broken:                           # P8 Glass Joker：碎玻璃累计（会话持久）
        sess["glassBroken"] = int(sess.get("glassBroken") or 0) + len(broken)
    kept = [c for i, c in enumerate(played)
            if i not in broken and c not in j2_destroyed]

    # 牌进弃牌堆，只有继续本关时补手牌；关底持有效果按真实剩余手牌结算
    for i in sorted(played_hand_idx, reverse=True):
        sess["hand"].pop(i)
    _push_bottom(sess, kept)
    # The Pillar 按物理牌追踪本章的出牌，本手计分后才记入
    ante_played = sess["antePlayed"]
    for c in played:
        if c["cid"] not in ante_played:
            ante_played.append(c["cid"])

    ph_total = int(sess.get("bossPhases") or 0)
    phase_fought = ph_total >= 2 and not sess.get("bossPhaseSkipped")
    cleared = over = False
    if phase_fought:
        # v4 多阶段 Boss：本手伤害先扣当前段剩余（溢出浪费不结转；部分伤害
        # 留在段剩余里，下一手继续打同一段）。roundScore 只作展示/统计不作
        # 过关判据——溢出会让它提前越过 blindReq。当前段清空且还有剩余段 →
        # 进下一段（bossPhaseLeft 重置为 ceil(总目标/n)；本关不结束、不进店、
        # 不发过关奖励，hands 已正常扣）；最后一段清空才走过关流程。
        left = int(sess.get("bossPhaseLeft") or 0) - score
        sess["bossPhaseLeft"] = max(0, left)
        if left <= 0:
            ph = int(sess.get("bossPhase") or 1)
            if ph < ph_total:
                sess["bossPhase"] = ph + 1
                sess["bossPhaseLeft"] = _per_phase_req(sess)
            else:
                cleared = True
        if not cleared and sess["hands"] <= 0:
            if _death_save(sess, jcfg):
                cleared = True                   # J2 Mr. Bones：保命过关
                _count_phase_clear(sess)
            else:
                sess["phase"] = "over"
                sess["over"] = True
                over = True
    else:
        cleared, over = _finish_blind(sess, jcfg)
    if cleared and phase_fought:
        # 成就「第一次掀桌」：主局末章 Boss（ante8 / blindNo2，B8 八章口径）
        # 打穿即记；进商店后即使玩家不再继续，也算打穿主局（终局结算落 st）
        if sess.get("ante") == MAIN_ANTES and sess.get("blindNo") == 2:
            sess["cleared3"] = True
        _count_phase_clear(sess)           # v4 多阶段迎战计数（放弃/免疫不算）
        sess["phase"] = "shop"
        _settle_blind(sess, jcfg)          # 领钱再开商店（用户拍板 2026-11-14）
        _open_shop(sess, jcfg)
    if not cleared and not over:
        if eff == "hook":
            # The Hook：每打过一手，随机把手里 2 张弃进弃牌堆（不足 2 张弃光；
            # 之后统一补牌。弃掉的牌不打分、按弃牌堆语义可被洗回）
            n = min(2, len(sess["hand"]))
            rng_h = _Rng(sess["seed"], "hook", sess["blindIndex"], sess["playCount"])
            order_h = list(range(len(sess["hand"])))
            for i in range(len(order_h) - 1, 0, -1):
                j = rng_h.draw() % (i + 1)
                order_h[i], order_h[j] = order_h[j], order_h[i]
            for i in sorted(order_h[:n], reverse=True):
                _push_bottom(sess, [sess["hand"].pop(i)])
        _refill(sess, jcfg, after_play=True)   # B8：Serpent 恒抽 3 / Fish 补牌面朝下
        _bell_ensure(sess)                     # B8：铃牌被打出后重新指认
    return {"score": score, "handType": htype, "breakdown": br,
            "state": sess, "blindCleared": cleared, "over": over,
            # B8：打出的牌下发时剥掉 fd/bell 临时标记——面朝下的牌打出即翻面
            # （Balatro 同款，出牌区显示真实牌面供动画对账）
            "played": [{k: v for k, v in dict(c).items() if k not in ("fd", "bell")}
                       for c in played]}


def _void_hand(sess, jcfg, played, played_hand_idx, htype, why):
    """出牌限制（The Eye 重复牌型 / The Mouth 异型）下的一手：**0 分空过**。

    口径（2026-11-17 用户拍板「允许出牌但不算分」）：
      · 手数照常扣（调用方已扣）、出牌计入 playCount、本关标记已操作；
      · 打出的牌离开手牌进弃牌堆（＝一次「免费弃牌」），其余效果一律不跑：
        不结算（score_play 不跑）、不触发小丑/牌面/标签/词条（The Hook 的
        「每打一手随机弃 2 张」也不罚），不计 handTypeCounts / blindTypes /
        lastHandType —— 否则 The Eye 打同一牌型会把自己「再记一次」，等于白送成长；
      · 补牌沿用正常出牌口径（Serpent 恒抽 3 / Bell 重新指认），手数打空仍走
        Mr. Bones 保命与终局判定，结算路径与正常出牌一致。
    返回结构与 play_hand 相同，另带 voided/voidReason 供前端提示。"""
    for i in sorted(played_hand_idx, reverse=True):
        sess["hand"].pop(i)
    _push_bottom(sess, list(played))
    cleared, over = _finish_blind(sess, jcfg)
    if not cleared and not over:
        _refill(sess, jcfg, after_play=True)
        _bell_ensure(sess)
    return {"score": 0, "handType": htype, "breakdown": [], "state": sess,
            "blindCleared": cleared, "over": over,
            "voided": True, "voidReason": why,
            "played": [{k: v for k, v in dict(c).items() if k not in ("fd", "bell")}
                       for c in played]}


def _after_play(sess, jcfg, played, scoring, htype):
    """本手结算后的计数器推进（growth on:hand_played / hand_contains /
    reset_on）、目标钱（To Do List）与 P10b Space Joker 牌型升级（1/denom）。
    增长/升级发生在计分之后，下一手才吃到（本手分不受影响）。"""
    ff = _four_fingers(sess, jcfg)
    sm = _smeared(sess, jcfg)
    sc = _shortcut(sess, jcfg)
    face_all = _pareidolia(sess, jcfg)
    for slot, jk in enumerate(sess["jokers"]):
        if _joker_perished(sess, jk):
            continue                      # S1 易逝失效：growth/target 停摆
        jdef, jk_e = _eff_joker(sess, jcfg, slot)
        if not jdef or (jk_e is not jk and _joker_perished(sess, jk_e)):
            continue
        if _joker_expired(sess, jk_e, jdef):
            continue
        g = jdef.get("growth") or []
        for gi, item in enumerate(g):
            still = jk_e.get("g")
            if not isinstance(still, list) or gi >= len(still):
                continue
            if item.get("on") in ("hand_played", "hand_contains"):
                if _growth_cond_ok(played, scoring, item.get("cond"), ff,
                                   sm, sc, face_all):
                    still[gi] += item["op"][1]
            elif item.get("on") == "card_scored":
                # J2（Wee Joker 类）：本手每张命中计分牌 +op（下一手起吃现值）
                n = 0
                cond = item.get("cond")
                for i in scoring:
                    if _is_debuffed(sess, played[i], jcfg):
                        continue
                    if cond is None or card_match(played[i], cond, face_all):
                        n += 1
                if n:
                    still[gi] += item["op"][1] * n
            if (item.get("reset_on") == "face_scored"
                    and _has_scored_face(played, scoring, face_all)):
                still[gi] = 0
        t = jdef.get("target")
        if t and t.get("kind") == "hand_type":
            if current_target(sess, jdef) == htype:
                sess["money"] += t.get("money", 0)
        # J2 Hiker：命中的计分牌永久 +chips（写 cardMods，下一关重洗仍在）
        cg = jdef.get("card_growth") or {}
        if cg:
            add_chips = int(cg.get("chips") or 0)
            add_mult = int(cg.get("mult") or 0)
            for i in scoring:
                c = played[i]
                if add_chips <= 0 and add_mult <= 0:
                    break
                if _is_debuffed(sess, c, jcfg):
                    continue
                if cg.get("cond") and not card_match(c, cg["cond"], face_all):
                    continue
                if add_chips:
                    cur = int(_card_mod(sess, c).get("chip") or 0)
                    _set_card_mod(sess, c, "chip", cur + add_chips)
                if add_mult:
                    cur = int(_card_mod(sess, c).get("mult") or 0)
                    _set_card_mod(sess, c, "mult", cur + add_mult)
        # J2 Midas Mask：命中的计分牌永久变成指定增强（金）
        cp = jdef.get("convert_played") or {}
        if cp:
            want = str(cp.get("enh") or "")
            for i in scoring:
                c = played[i]
                if not want or _is_debuffed(sess, c, jcfg):
                    continue
                if cp.get("cond") and not card_match(c, cp["cond"], face_all):
                    continue
                _set_card_mod(sess, c, "enh", want)
                c["enh"] = want
        # J2 Vampire：本手每张增强牌计一次成长；可同时剥掉增强
        if jdef.get("strip_enh"):
            for i in scoring:
                c = played[i]
                if (c.get("enh") or "") and not _is_debuffed(sess, c, jcfg):
                    _set_card_mod(sess, c, "enh", "")
                    c.pop("enh", None)
                    sess["enhScored"] = int(sess.get("enhScored") or 0) + 1
        # J2 限次卡倒计时（Seltzer：retrigger.expire_hands）
        rt = jdef.get("retrigger") or {}
        if rt.get("expire_hands") and jk_e is jk:
            jk["rh"] = max(0, int(jk.get("rh", int(rt["expire_hands"]))) - 1)
        # J2 Obelisk：连续未打「最常打牌型」+1，打到则清零
        if jdef.get("obelisk"):
            pre_most = sess.get("mostPlayed") or ""
            jk["ob"] = 0 if (pre_most and htype == pre_most) else \
                int(jk.get("ob") or 0) + 1
    # P10b Space Joker：打出牌型后 1/denom 概率升 1 级（seed 派生；多张各掷，
    # 锚点 = blindIndex + playCount + 槽位；算分之后生效，本手不加分）。
    for slot, jk in enumerate(list(sess["jokers"])):
        if _joker_perished(sess, jk):
            continue                      # S1 易逝失效：升级骰不掷
        spec = jcfg.get(jk["id"], {}).get("hand_upgrade_chance") or {}
        if not spec:
            continue
        try:
            denom = max(1, int(spec.get("denom", 1)))
        except (TypeError, ValueError):
            continue
        if _odds_hit(sess, jcfg, 1, denom, sess["seed"], "handup",
                     sess["blindIndex"], sess["playCount"], slot):
            chips, mult = _planet_step(sess, htype)
            _gain_hand_level(sess, htype, chips, mult, 1)


def discard_cards(sess, jcfg, cards):
    """弃一次牌（1~5 张）。弃掉的牌回牌堆底并补手牌；触发
    target(rank) 钱与 growth on:discard。返回 state。"""
    if sess["phase"] != "blind":
        raise ValueError("当前不在盲注阶段")
    if sess["discards"] <= 0:
        raise ValueError("没有剩余弃牌次数")
    idxs = _resolve_cards(sess, cards)
    fx = _boss_fx(sess)
    if fx.get("effect") == "bell":
        # B8 The Bell：强制选中的牌一起被弃（Balatro 弃牌弃的是整个选中集，
        # 铃牌不能取消选中）；选满 5 张又不含铃牌 → 拒绝而不是悄悄弃 6 张
        b_idx = _bell_hand_idx(sess)
        if b_idx is not None and b_idx not in idxs:
            if len(idxs) >= 5:
                raise ValueError(_boss_msg(fx, "被强制选中的牌也会被弃掉，"
                                           "一次最多弃 5 张，少选一张"))
            idxs.append(b_idx)
        idxs.sort()
    try:
        dcost = int(challenge_rules(sess).get("discard_cost") or 0)
    except (TypeError, ValueError):
        dcost = 0
    if dcost > 0:
        # C2 Golden Needle：每次弃牌要付钱（钱不够拒绝，不白扣次数）
        if sess["money"] < dcost:
            raise ValueError("钱不够，弃牌要 $%d" % dcost)
        sess["money"] -= dcost
    dropped = [sess["hand"][i] for i in idxs]
    sess["blindTouched"] = True              # P7-1：本关已出/弃过牌，跳过不可用
    face_all = _pareidolia(sess, jcfg)
    faces = sum(1 for c in dropped if _is_face(c, face_all))
    sess["maxDiscardFaces"] = max(sess["maxDiscardFaces"], faces)
    # J2 弃牌累计（Yorick 每 23 次 / Hit the Road 每张 J）
    sess["discardsTotal"] = int(sess.get("discardsTotal") or 0) + 1
    sess["discardedCards"] = int(sess.get("discardedCards") or 0) + len(dropped)
    sess["discardedJacks"] = int(sess.get("discardedJacks") or 0) + \
        sum(1 for c in dropped if int(c.get("r") or 0) == 11)
    sess["blindDiscards"] = int(sess.get("blindDiscards") or 0) + 1
    # J2 弃牌触发（Trading Card / Burnt Joker）：按小丑槽序，先命中者先结算
    for slot, jk_self in enumerate(list(sess.get("jokers") or [])):
        if _joker_perished(sess, jk_self):
            continue
        jdef, jk = _eff_joker(sess, jcfg, slot)
        if not jdef or (jk is not jk_self and _joker_perished(sess, jk)):
            continue
        hook = jdef.get("discard_hook") or {}
        if not hook:
            continue
        if hook.get("once_per_blind") and int(sess.get("blindDiscards") or 0) != 1:
            continue
        if hook.get("single") and len(dropped) != 1:
            continue
        if hook.get("destroy") and dropped:
            victim = dropped[0]
            _remove_card_forever(sess, victim)
            dropped.remove(victim)
            try:
                sess["money"] += int(hook.get("money") or 0)
            except (TypeError, ValueError):
                pass
        if hook.get("upgrade_hand_type") and dropped:
            ht, _ = hand_type(dropped, _four_fingers(sess, jcfg),
                              _smeared(sess, jcfg), _shortcut(sess, jcfg))
            chips, mult = _planet_step(sess, ht)
            _gain_hand_level(sess, ht, chips, mult, 1)

    # P7-4 紫封：每张被弃掉的紫封牌生成一张塔罗（seed 派生；槽满则弃）
    for pos, c in enumerate(dropped):
        sd = _edef(sess, "seals", c.get("seal") or "")
        if (sd.get("effect") or "") == "seal_purple":
            _give_consumable(sess, _random_tarot(sess, pos))


    for slot, jk_self in enumerate(sess["jokers"]):
        if _joker_perished(sess, jk_self):
            continue                      # S1 易逝失效：弃牌 target/growth 停摆
        jdef, jk = _eff_joker(sess, jcfg, slot)
        if not jdef or (jk is not jk_self and _joker_perished(sess, jk)):
            continue
        # Mail-In Rebate：弃掉指定点数的牌每张 +$N（per:"discarded"）
        t = jdef.get("target")
        if t and t.get("kind") == "rank":
            tgt = current_target(sess, jdef)
            for c in dropped:
                if c["r"] == tgt:
                    sess["money"] += t.get("money", 0)
        g = jdef.get("growth") or []
        if not isinstance(jk.get("g"), list):
            jk["g"] = [0] * len(g)
        for gi, item in enumerate(g):
            if item.get("on") != "discard" or gi >= len(jk["g"]):
                continue
            cond = item.get("cond")
            n = 1
            if cond == "suit_target":          # J2 Castle：本关目标花色
                want = _target_suit(sess)
                n = sum(1 for c in dropped
                        if not _is_stone(c)
                        and (_is_wild(c) or int(c["s"]) == want))
            elif isinstance(cond, str) and cond.startswith("suit:"):
                want = int(cond.split(":", 1)[1])
                n = sum(1 for c in dropped
                        if not _is_stone(c)
                        and (_is_wild(c) or int(c["s"]) == want))
            if n:
                jk["g"][gi] += item["op"][1] * n

    sess["discards"] -= 1
    sess["discardsUsed"] += 1
    for i in sorted(idxs, reverse=True):
        sess["hand"].pop(i)
    _push_bottom(sess, dropped)
    _refill(sess, jcfg)                      # B8：Serpent 弃后也恒抽 3 张
    _bell_ensure(sess)                       # B8：铃牌被弃后重新指认
    return sess


# ---------- 商店 ----------

def joker_pool_ids(sess, jcfg):
    """本局小丑池 id（P7-6）：会话 jokerPool 与 jcfg 的交集，排序；C1 起挑战
    ban_jokers 一并过滤（商店货架/补充包/造卡/池剩余数全部走本函数单点生效）。
    jokerPool 缺省/None = 不限（旧会话与引擎单测）；空列表 = 池空。"""
    ids = sorted(jcfg.keys())
    banned = _challenge_banned(sess, "ban_jokers")
    if banned:
        ids = [x for x in ids if x not in banned]
    pool = sess.get("jokerPool")
    if isinstance(pool, (list, tuple, set)):
        allow = {str(x) for x in pool}
        ids = [x for x in ids if x in allow]
    return ids


def _rarity_of(jdef):
    return str((jdef or {}).get("rarity") or "common")


def rarity_weights(cfg=None):
    """稀有度权重求值（J1）：None/坏值 = 默认 70/25/5/0；显式配置按 key 覆盖，
    缺省键沿用默认。值夹到 ≥0（0 = 该档不可随机出）。键统一小写。"""
    out = dict(DEFAULT_RARITY_WEIGHTS)
    if isinstance(cfg, dict):
        for k, v in cfg.items():
            key = str(k).strip().lower()
            if key not in out:
                continue
            try:
                out[key] = max(0, int(v))
            except (TypeError, ValueError):
                continue
    return out


def _rarity_weights_of(sess):
    """会话权重快照；旧会话无 rarityW = 数据文件默认口径（零迁移）。"""
    w = (sess or {}).get("rarityW")
    return rarity_weights(w if isinstance(w, dict) else None)


def _card_pick_weight(jdef):
    """卡级权重（J1 第二级）：data 里每张小丑可选 `weight`，缺省/坏值 = 1。
    0 = 该卡不参与随机抽取（仍可被 The Soul 等指定 id 逻辑使用）。"""
    if not isinstance(jdef, dict) or jdef.get("weight") is None:
        return 1
    try:
        return max(0, int(jdef.get("weight")))
    except (TypeError, ValueError):
        return 1


def _weighted_joker_ids(jcfg, ids, weights):
    return [jid for jid in ids
            if weights.get(_rarity_of(jcfg.get(jid)), 0) > 0
            and _card_pick_weight(jcfg.get(jid)) > 0]


def _shop_joker_pool(sess, jcfg):
    if challenge_flag(sess, "no_shop_jokers"):
        return []
    return _weighted_joker_ids(jcfg, joker_pool_ids(sess, jcfg),
                               _rarity_weights_of(sess))


def joker_pool_left(sess, jcfg):
    """普通货架候选中未上架、未持有的小丑数（state.poolLeft）"""
    seen = {str(x) for x in (sess.get("jokerSeen") or [])}
    owned = {j["id"] for j in (sess.get("jokers") or [])}
    return sum(1 for jid in _shop_joker_pool(sess, jcfg)
               if jid not in seen and jid not in owned)


def _pick_weighted_ids(sess, jcfg, ids, salt, *parts):
    """池内按卡级 weight 加权取 1 个 id（seed 派生）。全 0/空池 → ""（优雅退化）。"""
    ids = [str(x) for x in (ids or []) if x]
    if not ids:
        return ""
    weights = [_card_pick_weight(jcfg.get(x) or {}) for x in ids]
    total = sum(weights)
    if total <= 0:
        return ""
    r = rand(sess["seed"], *(tuple(salt) + tuple(parts))) % total
    for x, w in zip(ids, weights):
        if r < w:
            return x
        r -= w
    return ""


def _pick_joker_weighted(sess, jcfg, ids, salt, *parts, rarity=None):
    """J1 单点加权抽取（商店 2 位 / 小丑包 / Riff-Raff·Top-up 造卡 / 免费小丑
    标签共用）。两级口径：
      - rarity=None：先按会话稀有度权重掷档（Legendary 默认 0 = 不出），再在
        该档内按卡级 weight 加权（缺省 1）；
      - rarity 指定：跳过档位权重，直接在该稀有度池内按卡级 weight 加权
        （Rare/Uncommon 标签、The Soul 的传奇生成——指定稀有度不被全局 0 挡）。
    空池 / 参与权重全 0 → ""（调用方按「不生成/货架空位」处理，不抛异常）。"""
    ids = [str(x) for x in (ids or []) if x]
    if not ids:
        return ""
    if rarity is not None:
        want = str(rarity).lower()
        pool = [x for x in ids if _rarity_of(jcfg.get(x)) == want
                and _card_pick_weight(jcfg.get(x) or {}) > 0]
        return _pick_weighted_ids(sess, jcfg, pool, salt, *parts)
    rw = _rarity_weights_of(sess)
    groups = {}
    for jid in _weighted_joker_ids(jcfg, ids, rw):
        r = _rarity_of(jcfg.get(jid))
        groups.setdefault(r, []).append(jid)
    if not groups:
        return ""
    order = sorted(groups)
    weights = [rw[r] for r in order]
    roll = rand(sess["seed"], *(tuple(salt) + tuple(parts) + (0,))) \
        % sum(weights)
    chosen = order[-1]
    for r, w in zip(order, weights):
        if roll < w:
            chosen = r
            break
        roll -= w
    return _pick_weighted_ids(sess, jcfg, groups[chosen], salt, *parts, 1)


def _joker_rarity_counts(sess, jcfg):
    """数据里的稀有度计数（S2 The Soul 的 requires 判定用）：只看 jcfg 是否
    存在该稀有度（传奇卡不走 P7-6 商店池），并尊重 ban_jokers。补 5 张传奇
    小丑进 data/rogue_jokers.json 后 The Soul 自动亮，不需要改引擎。"""
    banned = _challenge_banned(sess, "ban_jokers")
    out = {}
    for jid, jd in (jcfg or {}).items():
        if jid in banned:
            continue
        r = _rarity_of(jd)
        out[r] = out.get(r, 0) + 1
    return out


def _give_random_joker(sess, jcfg, rarity="common", ignore_pool=False):
    """P10a Riff-Raff：从本局池的指定稀有度随机造一张小丑入槽。
    槽满 / 池内无可选（已拥有、无映射）→ 不生成。造出的卡记入 jokerSeen
    （P7-6 无放回口径：卖出后也不会再出现在商店）。
    S2：ignore_pool=True 时从全部 jcfg（仍尊重 ban_jokers）取——The Soul 的
    传奇小丑不走商店拥有池，补卡后即可生成。"""
    if not _can_add_joker(sess):
        return False
    owned = {j["id"] for j in (sess.get("jokers") or [])}
    dupe = _allow_dupes(sess, jcfg)
    if ignore_pool:
        banned = _challenge_banned(sess, "ban_jokers")
        cands = [jid for jid in sorted(jcfg)
                 if jid not in banned and (dupe or jid not in owned)]
    else:
        cands = [jid for jid in joker_pool_ids(sess, jcfg)
                 if dupe or jid not in owned]
    pool = [jid for jid in cands if _rarity_of(jcfg.get(jid)) == rarity]
    if not pool:
        return False
    sess["makeSeq"] = int(sess.get("makeSeq") or 0) + 1
    # J1：指定稀有度造卡在该档内按卡级 weight 加权（缺省 1 = 旧等概率口径；
    # 全 0/无可用卡 → 不生成，不抛异常）。
    jid = _pick_joker_weighted(sess, jcfg, pool, ("make_joker",),
                               sess["makeSeq"], 0, rarity=rarity)
    if not jid:
        return False
    jdef = jcfg.get(jid, {})
    sess["jokers"].append(_force_eternal(
        sess, _new_joker(jid, jdef, sess.get("jokerSeq", 1))))
    sess["jokerSeq"] = int(sess.get("jokerSeq") or 1) + 1
    seen = sess.setdefault("jokerSeen", [])
    if jid not in seen:
        seen.append(jid)
    return True


def _blind_start_make(sess, jcfg):
    """P10a：选盲注时造卡（new_session/_advance_blind 都调）。
    按小丑槽序处理 blind_start：tarot=n 造 n 张塔罗（Cartomancer），
    jokers=n 从指定稀有度池造 n 张（Riff-Raff）。槽满即停，不报错。"""
    for jk in list(sess.get("jokers") or []):
        spec = (jcfg.get(jk["id"], {}) or {}).get("blind_start") or {}
        for _ in range(int(spec.get("tarot") or 0)):
            _give_random_tarot(sess)
        for _ in range(int(spec.get("jokers") or 0)):
            _give_random_joker(sess, jcfg, str(spec.get("rarity") or "common"))


def _pack_chance(sess, jcfg):
    """P10a Hallucination：开补充包（选牌或跳过）后逐张小丑掷一次
    pack_chance；命中生成一张塔罗（槽满不生成）。锚点 = shopNo + 槽位。"""
    if not jcfg:
        return
    for slot, jk in enumerate(sess.get("jokers") or []):
        if _joker_perished(sess, jk):
            continue                      # S1 易逝失效：开包骰不掷
        spec = (jcfg.get(jk["id"], {}) or {}).get("pack_chance") or {}
        if not spec:
            continue
        try:
            denom = max(1, int(spec.get("denom", 1)))
        except (TypeError, ValueError):
            continue
        if _odds_hit(sess, jcfg, 1, denom, sess["seed"], "packchance",
                     int(sess.get("shopNo") or 0), slot):
            if spec.get("make") == "tarot":
                _give_random_tarot(sess)


def _shop_pair(sess, jcfg):
    """seed + shopNo 派生候选（基础 2 张，Overstock 家族扩容）。P7-3：已拥有
    小丑移出池（Balatro 原版买过即移出商店池）。P7-6：只从会话 jokerPool 取；
    **本局无放回**——先取池内没见过且未持有的，池耗尽回退到「池内未持有」
    （允许重复，避免空货架）；上架即记入 jokerSeen（买没买/重掷都算，卖出不
    回收）。候选少于货架位时有多少上多少（不硬凑）。"""
    pool = _shop_joker_pool(sess, jcfg)
    if not pool:
        return []
    candidates, salt = pool, "shop"
    if not _allow_dupes(sess, jcfg):  # J2 Showman：可重复上架已持有/见过
        owned = {j["id"] for j in (sess.get("jokers") or [])}
        seen = {str(x) for x in (sess.get("jokerSeen") or [])}
        pool = [jid for jid in pool if jid not in owned]
        candidates = [jid for jid in pool if jid not in seen]
        # 按可上架牌判断是否耗尽，最后一批未见牌仍不混入重复牌
        if not candidates:
            candidates, salt = pool, "shopfb"
    picks = []
    for k in range(min(shop_joker_slots(sess), len(candidates))):
        jid = _pick_joker_weighted(sess, jcfg, candidates, (salt,),
                                   sess["shopNo"], k)
        candidates.remove(jid)
        picks.append(jid)
    seen_list = sess.setdefault("jokerSeen", [])
    for x in picks:
        if x not in seen_list:
            seen_list.append(x)
    return picks


def _shop_consumable(sess):
    """本店货架上的 1 张消耗品（星球/塔罗同池，seed + shopNo 派生；
    P7-5：幻灵只从幻灵包出，$3 货架不出幻灵。Merchant/Tycoon 家族按
    _kind_weight 加权——全 1 权重时与旧均匀口径逐位一致）。无池返回 ""。"""
    pool = _shelf_pool(sess)
    if not pool:
        return ""
    weights = [_kind_weight(sess, (_cdefs(sess).get(x) or {}).get("kind") or "")
               for x in pool]
    total = sum(weights)
    r = rand(sess["seed"], "shopc", sess["shopNo"], 0) % total
    for x, w in zip(pool, weights):
        if r < w:
            return x
        r -= w
    return pool[-1]


def _shop_packs(sess, jcfg=None):
    """本店补充包位（PC）：pack_slots_of 位，每包位独立抽包 id（_pick_pack_id
    加权 + first_run 规则）并按包定义生成内容（_pack_items）。池不足该尺寸的
    包不上架 → 该位 key=""。未购前内容不下发（shop 只给 cost/size/choose），
    买后回包/待选态才展开。旧会话（无 pdefs/shopPacks 字段）由 _sessions 迁移，
    这里只管新店生成。"""
    slots = []
    for slot in range(pack_slots_of(sess)):
        pid = _pick_pack_id(sess, slot, jcfg)
        slots.append({"key": pid,
                      "items": _pack_items(sess, pid, slot, jcfg) if pid else []})
    return slots



def _shop_ed(sess, slot, jcfg=None):
    """商店小丑版本掷骰（千分比，data 文件 editions[].rate 可调）：
    失败返回 ""；成功按 foil→holo→poly→negative 累积区间取一个。
    P10b：Oops! All 6s 下每个版本区间宽度 ×2（概率翻倍，仍按 1000 分母掷）。
    Voucher：Hone/Glow Up（edition_rate param.mult，取最大）把每个版本区间
    宽度 ×mult——无卡时 ×1 与旧口径逐位一致。"""
    dbl = _double_odds(sess, jcfg or {})
    ed_mult = max(1, voucher_best(sess, "edition_rate", "mult", 1))
    total = 0
    rates = []
    for eid in _SHOP_ED_ORDER:
        r = _edef(sess, "editions", eid).get("rate")
        try:
            r = int(r or 0)
        except (TypeError, ValueError):
            r = 0
        r *= ed_mult
        if dbl:
            r *= 2
        rates.append((eid, r))
        total += r
    if total <= 0:
        return ""
    roll = rand(sess["seed"], "shoped", sess["shopNo"], slot) % _SHOP_ED_MILLES
    cum = 0
    for eid, r in rates:
        cum += r
        if roll < cum:
            return eid
    return ""


def _shop_eds(sess, jcfg=None):
    """本店在售小丑的版本表 {jid: ed}（同店同 shopNo 确定性）。"""
    out = {}
    for k, jid in enumerate(sess.get("shopJokers") or []):
        ed = _shop_ed(sess, k, jcfg)
        if ed:
            out[jid] = ed
    return out


def _free_rerolls_of(sess, jcfg):
    return sum(jcfg.get(j["id"], {}).get("free_rerolls", 0)
               for j in sess["jokers"] if not _joker_perished(sess, j))


def _pick_voucher_extra(sess, exclude=""):
    """T2 信物标签：额外一张上架 Voucher（排除本店已占位的那张）。"""
    pool = [v for v in _eligible_vouchers(sess) if v != str(exclude or "")]
    if not pool:
        return ""
    return pool[rand(sess["seed"], "vouch2", int(sess.get("vouchNo") or 1), 0)
                % len(pool)]


def _free_pack_pid(sess, kind, mega=False):
    """T2 免费包标签：按内容 kind 找尺寸包（mega=选 2 的超级包；否则选 1 的
    基础包）。找不到返回 ""（坏数据不影响开店）。"""
    cands = []
    for pid in sorted(_pdefs(sess)):
        d = _pdefs(sess)[pid]
        if str(d.get("kind") or "") != str(kind or ""):
            continue
        try:
            choose = int(d.get("choose") or 1)
            size = int(d.get("size") or 0)
        except (TypeError, ValueError):
            continue
        if mega and choose < 2:
            continue
        if not mega and choose > 1:
            continue
        cands.append((size, pid))
    if not cands:
        return ""
    cands.sort()
    return cands[0][1]


def _apply_tag_shop(sess, jcfg):
    """T2 下一店标签挂点（_open_shop 内调用一次）：
      free_joker/free_edition → 追加免费小丑/给在售基础小丑上版本并免费；
      free_pack → 追加免费包位（cost=0）；
      voucher_extra → 额外一张信物（shopVoucher2）。
    引用池为空时静默跳过（数据先行，不改玩法）。"""
    jc = jcfg or {}
    free_ids = sess.setdefault("shopFreeIds", [])
    pending = list(sess.get("tagFreeJokers") or [])
    sess["tagFreeJokers"] = []
    for spec in pending:
        rarity = str((spec or {}).get("rarity") or "")
        ed = str((spec or {}).get("ed") or "")
        if ed:
            # 版本标签：优先给本店第一张「无版本且未免费」的基础小丑附魔
            target = next((j for j in (sess.get("shopJokers") or [])
                           if j not in free_ids
                           and not (sess.get("shopEds") or {}).get(j)), None)
            if target:
                sess.setdefault("shopEds", {})[target] = ed
                free_ids.append(target)
                continue
        owned = {j["id"] for j in (sess.get("jokers") or [])}
        dupe = _allow_dupes(sess, jc)
        pool = [x for x in joker_pool_ids(sess, jc)
                if (dupe or x not in owned)
                and x not in (sess.get("shopJokers") or [])]
        if rarity:
            pool = [x for x in pool if _rarity_of(jc.get(x)) == rarity]
        if not pool:
            continue
        jid = _pick_joker_weighted(sess, jc, pool, ("tagjoker",),
                                   int(sess.get("shopNo") or 0),
                                   len(free_ids),
                                   rarity=rarity or None)
        if not jid:
            continue
        sess.setdefault("shopJokers", []).append(jid)
        seen = sess.setdefault("jokerSeen", [])
        if jid not in seen:
            seen.append(jid)
        if ed:
            sess.setdefault("shopEds", {})[jid] = ed
        free_ids.append(jid)
    packs = list(sess.get("shopPacks") or [])
    for spec in (sess.get("tagFreePacks") or []):
        pid = _free_pack_pid(sess, str((spec or {}).get("kind") or ""),
                             bool((spec or {}).get("mega")))
        if not pid:
            continue
        packs.append({"key": pid,
                      "items": _pack_items(sess, pid, len(packs), jc),
                      "free": True})
    sess["tagFreePacks"] = []
    sess["shopPacks"] = packs
    if int(sess.get("tagVoucherExtra") or 0) > 0:
        sess["tagVoucherExtra"] = int(sess.get("tagVoucherExtra") or 0) - 1
        if not sess.get("shopVoucher"):
            sess["shopVoucher"] = _pick_voucher(sess)
        else:
            sess["shopVoucher2"] = _pick_voucher_extra(sess, sess["shopVoucher"])


def _open_shop(sess, jcfg):
    # P7-1 一次性商店标签：优惠券（全店小丑免费）/ D6（重掷从 $0 起）。
    # 每次开店先重置上一店的标记，再消费本店生效的标签（同 effect 多张一次
    # 只消费一张，剩下的留给之后的店）。
    sess["shopFree"] = False
    sess["shopFreeIds"] = []
    sess["shopVoucher2"] = ""
    tid, _ = _consume_tag_effect(sess, "shop_free")
    if tid:
        sess["shopFree"] = True
    sess["shopNo"] += 1
    sess["shopJokers"] = _shop_pair(sess, jcfg)
    sess["shopEds"] = _shop_eds(sess, jcfg)
    sess["shopStickers"] = _shop_stickers(sess)   # S1：贴纸随上架定格
    sess["shopConsumable"] = _shop_consumable(sess)
    # PC 补充包：pack_slots_of 位独立抽包（first_run 规则 + 加权），内容满额
    # 生成待购；旧字段 shopPackKind/shopPack 不再写（_sessions 负责旧会话迁移）。
    sess["shopPacks"] = _shop_packs(sess, jcfg)
    if cc_pack_reroll_mode(sess) == "none":
        sess["shopPacks"] = []           # 空架（CC3）：本局商店不上架补充包
    sess["pendingPack"] = []             # 上一店没选完的补充包作废（防御；next 已拦）
    sess["pendingPackKind"] = ""
    # Voucher 位：vouchNo 只在开店时 +1（付费重掷不换 Voucher，Balatro 同款）。
    # 旧存档无 vdefs = 池空 = 恒 ""，兼容。
    sess["vouchNo"] = int(sess.get("vouchNo") or 0) + 1
    sess["shopVoucher"] = _pick_voucher(sess)
    # T2：免费小丑/版本/补充包/额外信物在这一步挂到本店货架（cost=0）
    _apply_tag_shop(sess, jcfg)
    sess["rerollCost"] = reroll_base_cost(sess)      # Reroll Surplus/Glut 可降起价
    tid, _ = _consume_tag_effect(sess, "reroll_free")
    if tid:
        sess["rerollCost"] = 0               # D6：首次重掷免费，之后每次 +$1
    sess["freeRerolls"] = _free_rerolls_of(sess, jcfg)
    # 道具「每店免单券」：每开一家店补给 1 次免费重掷（reroll_free_shop）
    if item_shop_reroll_free(sess):
        sess["itemRerollFree"] = 1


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


_PACK_SUIT_CHARS = ("♠", "♥", "♣", "♦")


def _pack_item_entry(sess, item, jcfg=None):
    """包内容条目展示展开（shop.pendingPack 与买包回包共用基础形状）：
    {cid} → 消耗品条目（cdefs）或小丑条目（jcfg）；{card} → 扑克牌条目
    （kind=card，前端画牌面）。坏条目返回 None。"""
    item = _norm_pack_item(item)
    if not item:
        return None
    if "card" in item:
        c = item["card"]
        sym = _PACK_SUIT_CHARS[c["s"]] if 0 <= c["s"] < len(_PACK_SUIT_CHARS) else "?"
        lab = {11: "J", 12: "Q", 13: "K", 14: "A"}.get(c["r"], str(c["r"]))
        return {"card": dict(c), "kind": "card", "icon": sym,
                "name": "%s%s" % (sym, lab),
                "desc": "加入本局牌组（下一关洗入）"}
    cid = item["cid"]
    d = _cdefs(sess).get(cid)
    if d:
        return _cons_entry(sess, cid)
    jd = (jcfg or {}).get(cid)
    if jd:
        return {"id": cid, "kind": "joker", "icon": "🃏",
                "name": jd.get("name", cid), "desc": jd.get("desc", ""),
                "sticker": jd.get("sticker", "")}
    return None


def _free_planets(sess, jcfg):
    """J2 Astronomer：星球卡与天界补充包免费。"""
    return any(d.get("free_planets")
               for _, d, jk in _eff_defs(sess, jcfg or {})
               if not _joker_perished(sess, jk))


def _consumable_price(sess, jcfg, cid):
    """货架消耗品购入价：统一折扣口径后再吃 CC consumable_price_pct（CC2：
    「消耗品加价」合约 / 负值 = 折扣；夹 ≥$1）。星球免费（Astronomer）优先。"""
    d = _cdefs(sess).get(str(cid or "")) or {}
    if (d.get("kind") or "") == "planet" and _free_planets(sess, jcfg):
        return 0
    cost = discounted_cost(sess, CONSUMABLE_COST)
    pct = cc_sum(sess, "consumable_price_pct", "pct")
    if pct and cost > 0:
        cost = max(1, cost * (100 + pct) // 100)
    return cost


def _pack_price(sess, jcfg, pdef):
    """补充包购入价：统一折扣口径后再吃 CC pack_price_pct（「补充包加价」
    合约）与 pack_discount_once（CC2「首包半价」：本局第一次买包打折，已在
    ccPackHalfUsed 消费后不再打折；免费包/星球免费包 cost=0 优先，且不消耗
    半价次数——消耗点在 shop_action buy_pack 成功扣款处）。"""
    d = pdef or {}
    if (d.get("kind") or "") == "planet" and _free_planets(sess, jcfg):
        return 0
    cost = discounted_cost(sess, pack_cost_of(sess, d))
    if cost <= 0:
        return cost
    pct = cc_sum(sess, "pack_price_pct", "pct")
    if pct:
        cost = max(1, cost * (100 + pct) // 100)
    half = cc_pack_half_pct(sess)
    if half:
        cost = max(1, cost * (100 - half) // 100)
    return cost


def shop_view(sess, jcfg):
    """商店对象（B.1 冻结形状）：jokers 展开 + rerollCost + upgradeCost +
    cashout（服务端算好一个数）。phase != shop 返回 None。
    P7-1：带 free（优惠券生效，本店小丑全免费，商品 cost 按 0 下发）。
    P7-3：货架加 consumables（1 张 $3 星球/塔罗）与补充包；PC（2026-11-17）
    补充包改 packs 数组（2 包位 = pack_slots_of，各包位带 name/kind/icon/cost/
    size/choose/slot，未购前内容不下发）；pack = 第一个在售包位的旧形状镜像
    （旧前端兼容位，新前端读 packs）。pendingPack = 已买未选的包内容（断线
    恢复后前端据此重开选包），pendingPackKind/Name/Choose 是包 id/名/最多
    可选张数。
    Voucher：voucher = 本店在售信物（买走置 None；旧存档无 vdefs 恒 None）；
    全场价格已按 Clearance Sale/Liquidation 折算（服务端算好，前端不复算）；
    rerollBase = 重掷起价（Reroll 家族降过之后的基础价，展示用）。"""
    if sess["phase"] != "shop":
        return None
    free = bool(sess.get("shopFree"))
    free_ids = set(sess.get("shopFreeIds") or [])
    js = []
    for jid in sess["shopJokers"]:
        jdef = jcfg.get(jid, {})
        # S1：租借贴纸把买入价钉到 $1（优惠券免费仍优先）；贴纸随卡下发
        stks = (sess.get("shopStickers") or {}).get(jid) or []
        cost = 0 if (free or jid in free_ids) else (
            RENTAL_COST if "rental" in stks
            else discounted_cost(sess, jdef.get("cost", 0)))
        item = {"id": jid, "name": jdef.get("name", jid),
                "desc": jdef.get("desc", ""),
                "cost": cost,
                "sticker": jdef.get("sticker", "")}
        ed = (sess.get("shopEds") or {}).get(jid) or ""
        if ed:
            item["ed"] = ed
        if stks:
            item["stk"] = list(stks)
        js.append(item)
    cons = []
    cid = sess.get("shopConsumable") or ""
    if cid and cid in _cdefs(sess):
        e = _cons_entry(sess, cid)
        e["cost"] = _consumable_price(sess, jcfg, cid)
        cons.append(e)
    # PC 补充包位：packs 数组（未购前只给元信息与价格，内容买后展开）
    packs = []
    for slot, ps in enumerate(_shop_pack_slots(sess)):
        pid = str(ps.get("key") or "")
        d = _pack_def_of(sess, pid)
        if not pid or not d or not ps.get("items"):
            continue                      # 空位 / 已售出：不下发
        packs.append({"key": pid, "slot": slot,
                      "name": d.get("name") or pid,
                      "desc": d.get("desc") or "",
                      "kind": d.get("kind") or "tarot",
                      "icon": d.get("icon") or "🎁",
                      "cost": 0 if ps.get("free")
                      else _pack_price(sess, jcfg, d),
                      "size": len(ps.get("items") or []),
                      "choose": min(len(ps.get("items") or []),
                                    max(1, int(d.get("choose") or 1))
                                    + cc_pack_choose_bonus(sess))})
        if ps.get("free"):
            packs[-1]["free"] = True
    pack = dict(packs[0]) if packs else None
    vch = None
    vid = sess.get("shopVoucher") or ""
    if vid:
        d = _vdefs(sess).get(vid) or {}
        if d:
            vch = {"id": vid, "name": d.get("name") or vid,
                   "desc": d.get("desc") or "",
                   "effect": d.get("effect") or "",
                   "param": dict(d.get("param") or {}),
                   "cost": voucher_cost(sess, vid),
                   "tier": int(d.get("tier") or 1)}
    vch2 = None
    vid2 = sess.get("shopVoucher2") or ""
    if vid2:
        d = _vdefs(sess).get(vid2) or {}
        if d:
            vch2 = {"id": vid2, "name": d.get("name") or vid2,
                    "desc": d.get("desc") or "",
                    "effect": d.get("effect") or "",
                    "param": dict(d.get("param") or {}),
                    "cost": voucher_cost(sess, vid2),
                    "tier": int(d.get("tier") or 1)}
    pending = [e for e in (_pack_item_entry(sess, x, jcfg)
                           for x in _pending_pack_items(sess)) if e]
    pkey = str(sess.get("pendingPackKind") or "")
    pd = _pack_def_of(sess, pkey)
    nums = _level_nums(sess)
    upgrade = {}
    for t in TYPE_KEYS:
        lvl = int(nums.get(t, 1)) - 1
        upgrade[t] = UPGRADE_BASE + UPGRADE_STEP * lvl
    gain = sess.get("lastGain") or {"base": 0, "hands": 0, "interest": 0, "total": 0}
    return {"jokers": js, "consumables": cons, "pack": pack, "packs": packs,
            "voucher": vch, "voucher2": vch2,
            "pendingPack": pending,
            "pendingPackKind": pkey,
            "pendingPackName": (pd.get("name") or "") if pd else "",
            "pendingPackChoose": (min(len(_pending_pack_items(sess)),
                                      max(1, int(pd.get("choose") or 1))
                                      + cc_pack_choose_bonus(sess)))
                                 if pd else 1,
            "rerollCost": sess["rerollCost"],
            "rerollBase": reroll_base_cost(sess),
            "upgradeCost": upgrade, "gain": dict(gain), "free": free}


def effective_blind_reward(sess):
    """盲注基础现金依次应用 Boss、赌注、挑战、危机合约"""
    blind_no = sess["blindNo"]
    contract_reward = cc_blind_reward(sess, blind_no)
    if contract_reward is not None:
        return contract_reward
    override = challenge_blind_reward(sess, blind_no)
    if override is not None:
        return override
    return stake_blind_reward(sess, blind_no, base=blind_reward_of(sess, blind_no))


def _payout(sess, jcfg=None):
    """本关入账明细：过关奖励（S1：blind_reward 可被赌注覆盖——红档小盲 0；
    C1：挑战 blind_reward 晚于赌注生效——挑战压过赌注；CC 的 blind_reward
    晚于挑战生效——玩家自选的最后覆盖层，「小盲无奖励」合约在此生效）+
    剩余出牌每手 $1 + 利息（每 $5 得 $1、上限 $5；Seed Money/Money Tree 抬到
    $10/$20；Stake 与挑战的 interest_cap 绝对覆盖时逐层取 min，CC interest_cap
    是加算 buff 最后叠加）。
    利息按结账当时手上的钱计（含 round_end 小丑刚进的钱与已扣的租借费，
    与 Balatro 同序）。B8：终局 Boss 的过关奖励 $8（数据 param.reward），
    覆盖层级 = 词条 param → Stake 阶梯 → 挑战 rules → CC。"""
    base = effective_blind_reward(sess)
    # CC2 专型过关奖：过关那一手（lastHandType 在 play_hand 里每次出牌更新，
    # 结算时 = 过关牌型）∈ param.types → 额外 +$，单列一项便于核对。
    tr = cc_type_reward_money(sess, sess.get("lastHandType") or "")
    hands_pay = 0 if challenge_flag(sess, "no_hand_money") else sess["hands"]
    if deck_flag(sess, "no_interest"):
        # D2 绿牌组（wiki）：没有利息；每剩 1 手 +$2、每剩 1 次弃牌 +$1。
        hp = hands_pay * deck_int(sess, "round_end_hand_money", 2)
        dp = int(sess.get("discards") or 0) * deck_int(
            sess, "round_end_discard_money", 1)
        return {"base": base, "hands": hp, "discards": dp, "interest": 0,
                "ccTypeReward": tr, "total": base + hp + dp + tr}
    interest = max(0, sess["money"] // INTEREST_STEP)
    # J2 To the Moon：每有 1 张在场，额外按每 $5 +$1 计一次利息（上限不变）
    extra = sum(int((jcfg or {}).get(j["id"], {}).get("extra_interest") or 0)
                for j in (sess.get("jokers") or [])
                if not _joker_perished(sess, j)) if jcfg else 0
    if extra > 0:
        interest += max(0, sess["money"] // INTEREST_STEP) * extra
    interest = min(interest, interest_cap_of(sess))
    return {"base": base, "hands": hands_pay, "interest": interest,
            "ccTypeReward": tr, "total": base + hands_pay + interest + tr}


def sell_value(jdef):
    """卖价 = 买入价一半向下取整、最低 $1（Balatro 同款；卖出不影响收藏图鉴——买过即解锁）。"""
    return max(1, jdef.get("cost", 0) // SELL_DIV)


def consumable_sell_value(cdef):
    """消耗品卖价：与 Balatro 同一条公式（基础买价 ÷ 2 向下取整，最低 $1）。
    塔罗/星球基础价 $3 → $1；幻灵基础价 $4 → $2。定义里可显式给 cost 覆盖。"""
    cdef = cdef or {}
    kind = str(cdef.get("kind") or "tarot")
    base = int(cdef.get("cost") or
               (SPECTRAL_COST if kind == "spectral" else CONSUMABLE_COST))
    return max(1, base // SELL_DIV)


def sell_consumable(sess, uid):
    """卖出消耗品槽里的一张（Balatro：盲注/商店随时可卖，卖价见
    consumable_sell_value）。只腾槽换钱，不触发卡面效果、不记使用计数、
    不覆盖 lastConsumable（愚者仍复制上一张「用过」的塔罗/星球）。"""
    if sess.get("phase") not in ("blind", "shop"):
        raise ValueError("本局已经结束")
    slots = sess.setdefault("consumables", [])
    slot = next((x for x in slots if str(x.get("uid")) == str(uid)), None)
    if slot is None:
        raise ValueError("没有这张消耗品")
    cid = str(slot.get("id") or "")
    d = _cdefs(sess).get(cid)
    if not d:
        raise ValueError("未知消耗品")
    gain = consumable_sell_value(d)
    # C2 Inflation：消耗品卖价同步吃涨价累计（普通局 priceStep=0 零漂移）
    step = max(0, int(sess.get("priceStep") or 0))
    if step:
        kind = str(d.get("kind") or "")
        base = int(d.get("cost") or
                   (SPECTRAL_COST if kind == "spectral" else CONSUMABLE_COST))
        gain = max(1, (base + step) // SELL_DIV)
    slots.remove(slot)
    sess["money"] += gain
    return {"id": cid, "gain": gain, "money": sess["money"]}


def _clone(obj):
    """纯内建深拷贝（引擎零 import 纪律；只处理 JSON 形状）。"""
    if isinstance(obj, dict):
        return {k: _clone(v) for k, v in obj.items()}
    if isinstance(obj, list):
        return [_clone(v) for v in obj]
    return obj


def _on_sell_joker(sess, jcfg, slot):
    """J2 卖出触发（小丑离槽后调用）：
      on_sell:"boss_mute"                     Luchador：本关 Boss 词条失效
      on_sell:"double_tag"                    Diet Cola：获得双倍标签
      on_sell:{kind:"duplicate_joker",rounds:n} Invisible Joker：满 n 关后复制
                                             随机其他小丑（含成长现值/版本/贴纸）
    """
    jdef = jcfg.get(slot.get("id")) or {}
    if jdef.get("boss_mute") and sess.get("bossMutedByJoker"):
        # J2 Chicot 卖掉：其余 Chicot 继续压；没有则恢复 Boss 词条与目标分。
        # v4 多阶段：本关还没出牌才按新词条重拆段；已出牌（段字段已被压制
        # 清掉）不重建——本关剩余手数按普通 Boss 的 roundScore 判定收尾。
        still = any(d.get("boss_mute")
                    for _, d, jk in _eff_defs(sess, jcfg)
                    if not _joker_perished(sess, jk))
        sess["bossMuted"] = bool(still)
        sess["bossMutedByJoker"] = bool(still)
        if int(sess.get("blindNo") or 0) == 2:
            sess["blindReq"] = stake_blind_req(sess, sess["ante"],
                                               sess["blindNo"], None)
            if not _blind_touched(sess):
                _sync_boss_phases(sess)
    spec = jdef.get("on_sell")
    if not spec:
        return
    kind = spec if isinstance(spec, str) else str(spec.get("kind") or "")
    if kind == "boss_mute":
        if int(sess.get("blindNo") or 0) == 2 and not sess.get("bossMuted"):
            sess["bossMuted"] = True
            sess["blindReq"] = stake_blind_req(sess, sess["ante"],
                                               sess["blindNo"], None)
            _sync_boss_phases(sess)   # v4 免疫多阶段词条：清段按普通 Boss 打
    elif kind == "double_tag":
        sess["doubleTag"] = True
    elif kind == "duplicate_joker":
        rounds = 0
        if isinstance(spec, dict):
            try:
                rounds = max(0, int(spec.get("rounds") or 0))
            except (TypeError, ValueError):
                rounds = 0
        if int(slot.get("ra") or 0) < rounds:
            return                    # 还没熬够回合：只按普通卖价结算
        others = [j for j in (sess.get("jokers") or []) if j is not slot]
        if not others or not _can_add_joker(sess):
            return
        sess["makeSeq"] = int(sess.get("makeSeq") or 0) + 1
        src = others[rand(sess["seed"], "dupe_joker", sess["makeSeq"], 0)
                     % len(others)]
        dst = _clone(src)
        dst["uid"] = sess.get("jokerSeq", 1)
        sess["jokerSeq"] = int(sess.get("jokerSeq", 1)) + 1
        sess.setdefault("jokers", []).append(_force_eternal(sess, dst))


def _death_save(sess, jcfg):
    """J2 Mr. Bones：本关失败时若分数 ≥ 目标 25%，消耗该小丑并保命过关。
    返回是否触发（触发后调用方按过关进商店）。多个只消耗第一个。"""
    req = int(sess.get("blindReq") or 0)
    score = int(sess.get("roundScore") or 0)
    for slot, jk in enumerate(sess.get("jokers") or []):
        if _joker_perished(sess, jk):
            continue
        jdef, jk_e = _eff_joker(sess, jcfg, slot)
        ds = (jdef or {}).get("death_save")
        if not ds or (jk_e is not jk and _joker_perished(sess, jk_e)):
            continue
        try:
            pct = max(0, int(ds if isinstance(ds, int) else
                             (ds or {}).get("pct", 25)))
        except (TypeError, ValueError):
            pct = 25
        if req > 0 and score * 100 >= req * pct:
            (sess.get("jokers") or []).remove(jk)
            return True
    return False


def _allow_dupes(sess, jcfg):
    """J2 Showman：允许商店/补充包/造卡重复出现已持有小丑，并关闭本局无放回
    记录（Balatro 原版口径）。"""
    return any(d.get("allow_dupes")
               for _, d, jk in _eff_defs(sess, jcfg or {})
               if not _joker_perished(sess, jk))


def _debt_floor(sess, jcfg):
    """J2 Credit Card：允许现金买到 -n（取最大，缺省 0 = 不许负债）。"""
    n = 0
    for _, d, jk in _eff_defs(sess, jcfg or {}):
        if _joker_perished(sess, jk):
            continue
        try:
            n = max(n, int(d.get("debt_limit") or 0))
        except (TypeError, ValueError):
            pass
    return max(0, n)


def _can_pay(sess, jcfg, cost):
    """现金够不够（含 Credit Card 负债额度）。"""
    try:
        cost = int(cost or 0)
    except (TypeError, ValueError):
        cost = 0
    return int(sess.get("money") or 0) - cost >= -_debt_floor(sess, jcfg)


def _finish_blind(sess, jcfg):
    """正常达标与保命过关共用结算，返回 (cleared, over)"""
    cleared = sess["roundScore"] >= sess["blindReq"]
    if not cleared and sess["hands"] > 0:
        return False, False
    if cleared or _death_save(sess, jcfg):
        if sess["ante"] == MAIN_ANTES and sess["blindNo"] == 2:
            sess["cleared3"] = True
        sess["phase"] = "shop"
        _settle_blind(sess, jcfg)
        _open_shop(sess, jcfg)
        return True, False
    sess["phase"] = "over"
    sess["over"] = True
    return False, True


def _settle_blind(sess, jcfg):
    """过关即结账（2026-11-14 用户拍板「领钱再开商店」）：round_end 钱/计数 +
    chance held + destroy → 本关入账当场进钱并记 lastGain 明细。进商店时钱已到账。
    P7-1：Boss 关结算时投资标签每张 +param.money（持久标签，不消耗；在入账
    之后加，不参与本关利息计算）。"""
    if sess.get("blindNo") == 2:              # P8：Campfire 乘区成长在 Boss 击败后重置
        sess["jokersSold"] = 0
    _clear_blind_flags(sess)                  # B8：关底翻回——橡果面朝下小丑/铃
    _round_end(sess, jcfg)
    gain = _payout(sess, jcfg)
    # CC2 击破赏金 / 每 N 关奖金：过关结算直接进钱，不参与本关利息（与
    # money_boss 标签同一口径——利息已在上面的 _payout 里按现有现金算完）。
    # boss_kill_money 只在 Boss 关发；ante_money 不限关别（第 N 关打完就发）。
    bm = cc_sum(sess, "boss_kill_money", "money")
    if bm and sess.get("blindNo") == 2:
        gain["ccBoss"] = bm
        gain["total"] += bm
    am = 0
    for every, money in cc_ante_money_specs(sess):
        if int(sess.get("blindIndex") or 0) % every == 0:
            am += money
    if am:
        gain["ccAnte"] = am
        gain["total"] += am
    sess["money"] += gain["total"]
    sess["lastGain"] = gain
    # T2 废料标签计价基线：本关结算时剩余的弃牌次数累计（跳过/失败不计）。
    sess["unusedDiscards"] = (int(sess.get("unusedDiscards") or 0)
                              + int(sess.get("discards") or 0))
    if sess.get("blindNo") == 2:
        for tid in list(_tags(sess)):
            if _tag_effect(sess, tid) == "money_boss":
                sess["money"] += _tag_param(sess, tid, "money", 25)
        # J2 Rocket：击败 Boss 时额外 +boss_kill_money
        for slot, jk_self in enumerate(sess.get("jokers") or []):
            if _joker_perished(sess, jk_self):
                continue
            jdef, jk = _eff_joker(sess, jcfg, slot)
            try:
                sess["money"] += int(jdef.get("boss_kill_money") or 0)
            except (TypeError, ValueError):
                pass
        # D2 立体牌组（wiki）：每击败一个 Boss 盲注获得 1 个双倍标签。
        btag = str(deck_field(sess, "boss_tag", "") or "")
        if btag:
            try:
                gain_tag(sess, btag, 0, jcfg)
            except ValueError:
                pass
    # C2 Typecast：击败指定 Ante 的 Boss 后，现有小丑全部变永恒、槽位锁 0。
    try:
        lock_ante = int(challenge_rules(sess).get("joker_lock_ante") or 0)
    except (TypeError, ValueError):
        lock_ante = 0
    if (lock_ante and sess.get("blindNo") == 2
            and int(sess.get("ante") or 0) >= lock_ante
            and not sess.get("jokerLocked")):
        sess["jokerLocked"] = True
        for jk in sess.get("jokers") or []:
            stk = jk.setdefault("stk", [])
            if "eternal" not in stk:
                stk.append("eternal")


def shop_action(sess, jcfg, action, arg=None):
    """商店动作：buy | buy_pack | upgrade | reroll | sell | next（cashout=兼容别名，
    只推进不发钱）。返回 {state, shop?, pack?}（phase 仍为 shop 时带 shop；
    buy_pack 带 pack=[包内容条目]（{"cid"} 或 {"card"}），arg = 包位下标 0 起）。

    P7-3：buy 支持小丑与消耗品两种货架商品（arg 命中哪个就买哪个）；补充包
    buy_pack 买下后内容存 pendingPack，open_pack 选 1/2 进槽；待选期间不许
    离店（next/cashout 拒绝），避免玩家花钱买包又空手走。
    PC（2026-11-17）：商店 2 包位各自独立买入（arg=包位下标）；包内小丑/扑克
    牌按各自槽位校验（card 加牌组无槽位限制）。
    2026-11-15：reroll 只换 shopJokers/shopConsumable，**补充包不刷新**
    （Balatro 同款；旧实现重生 pack 导致同一家店无限买幻灵包）。"""
    if sess["phase"] != "shop" and action != "sell":
        raise ValueError("当前不在商店阶段")
    if action == "sell" and sess["phase"] not in ("blind", "shop"):
        raise ValueError("本局已经结束")
    # B8：卖小丑放宽到盲注阶段（Balatro 同款，盲注中随时可卖）——Verdant Leaf
    # 的「全牌削弱直到卖 1 张小丑」必须能在 Boss 关内操作；挑战 no_sell 一并
    # 管住盲注卖（同一个 sell 分支校验）。其余动作仍只在商店阶段。
    pack_bought = None
    if action == "buy":
        if arg in sess["shopJokers"]:
            jdef = jcfg.get(arg)
            if not jdef:
                raise ValueError("未知小丑")
            ed = (sess.get("shopEds") or {}).get(arg) or ""
            stks = (sess.get("shopStickers") or {}).get(arg) or []
            if not _can_add_joker(sess, ed):
                raise ValueError("小丑槽已满")
            # 优惠券：全店免费；清仓/清算：全场折扣；租借贴纸：买入价钉 $1
            #（服务端算好，前端不复算）
            cost = 0 if (sess.get("shopFree")
                         or arg in (sess.get("shopFreeIds") or [])) else (
                RENTAL_COST if "rental" in stks
                else discounted_cost(sess, jdef.get("cost", 0)))
            if not _can_pay(sess, jcfg, cost):
                raise ValueError("钱不够")
            sess["money"] -= cost
            pr = _sticker_rounds(sess, "perishable") if "perishable" in stks else 0
            sess["jokers"].append(_force_eternal(
                sess, _new_joker(arg, jdef, sess["jokerSeq"], ed, stks, pr)))
            sess["jokerSeq"] += 1
            sess["shopJokers"].remove(arg)
            (sess.get("shopEds") or {}).pop(arg, None)
            (sess.get("shopStickers") or {}).pop(arg, None)
            _bump_price_step(sess)
        elif arg and arg == (sess.get("shopVoucher") or ""):
            # Voucher：买了进本局持有列表（无槽位、不可卖、一局至多一张）；
            # 效果自下一关/下一店起按各 effect 挂点生效。
            d = _vdefs(sess).get(arg) or {}
            if not d:
                raise ValueError("未知 Voucher")
            cost = voucher_cost(sess, arg)
            if not _can_pay(sess, jcfg, cost):
                raise ValueError("钱不够")
            sess["money"] -= cost
            sess.setdefault("vouchers", []).append(arg)
            sess["shopVoucher"] = ""
            _bump_price_step(sess)
        elif arg and arg == (sess.get("shopVoucher2") or ""):
            # T2 信物标签的第二张 Voucher（同购买语义）
            d = _vdefs(sess).get(arg) or {}
            if not d:
                raise ValueError("未知 Voucher")
            cost = voucher_cost(sess, arg)
            if not _can_pay(sess, jcfg, cost):
                raise ValueError("钱不够")
            sess["money"] -= cost
            sess.setdefault("vouchers", []).append(arg)
            sess["shopVoucher2"] = ""
            _bump_price_step(sess)
        elif arg and arg == (sess.get("shopConsumable") or ""):
            if len(sess.get("consumables") or []) >= effective_consumable_slots(sess):
                raise ValueError("消耗品槽已满")
            cost = _consumable_price(sess, jcfg, arg)
            if not _can_pay(sess, jcfg, cost):
                raise ValueError("钱不够")
            sess["money"] -= cost
            sess.setdefault("consumables", []).append(
                {"uid": sess.get("consumableSeq", 1), "id": arg})
            sess["consumableSeq"] = sess.get("consumableSeq", 1) + 1
            sess["shopConsumable"] = ""
            _bump_price_step(sess)
        else:
            raise ValueError("该商品不在售")
    elif action == "buy_pack":
        # PC：arg = 包位下标（0 起；缺省 0 兼容旧调用/旧前端）。包位各自独立
        # 买入（一店 2 位），买走即空、重掷不补（Balatro 同款）；同一时刻至多
        # 一个待选包（选完才能买下一包/离店）。
        try:
            slot = int(arg) if arg is not None else 0
        except (TypeError, ValueError):
            raise ValueError("补充包位置不合法")
        slots = _shop_pack_slots(sess)
        if not slots:
            raise ValueError("本店没有补充包")   # 空架 / 本店包位全空
        if not (0 <= slot < len(slots)) or not slots[slot].get("items"):
            raise ValueError("补充包已售出")
        pid = str(slots[slot].get("key") or "")
        d = _pack_def_of(sess, pid)
        if not d:
            raise ValueError("未知补充包")
        if _pending_pack_items(sess):
            raise ValueError("先把上一包选完")
        kind = str(d.get("kind") or "tarot")
        if kind == "joker":
            if not _can_add_joker(sess):
                raise ValueError("小丑槽已满")
        elif kind != "card":           # card 加入牌组无槽位限制；其余走消耗品槽
            if len(sess.get("consumables") or []) >= effective_consumable_slots(sess):
                raise ValueError("消耗品槽已满")
        cost = 0 if slots[slot].get("free") else _pack_price(sess, jcfg, d)
        if not _can_pay(sess, jcfg, cost):
            raise ValueError("钱不够")
        sess["money"] -= cost
        # CC2 首包半价：真金白银买到（cost>0）且折扣还在 → 消费本局唯一一次；
        # 免费包（标签/星球免费）不消耗。
        if cost > 0 and cc_flag(sess, "pack_discount_once") \
                and not sess.get("ccPackHalfUsed"):
            sess["ccPackHalfUsed"] = True
        pack_bought = _norm_pack_items(slots[slot].get("items"))
        sess["pendingPack"] = [dict(x) for x in pack_bought]
        sess["pendingPackKind"] = pid
        slots[slot]["key"] = ""
        slots[slot]["items"] = []      # 本店该位售出即空（重掷也不补）
        sess["shopPacks"] = slots      # 规范化写回（旧会话 legacy 位一并迁移）
        _bump_price_step(sess)
    elif action == "upgrade":
        if arg not in HAND_TABLE:
            raise ValueError("未知牌型")
        lvl = int(_level_nums(sess).get(arg, 1)) - 1
        cost = UPGRADE_BASE + UPGRADE_STEP * lvl
        if not _can_pay(sess, jcfg, cost):
            raise ValueError("钱不够")
        sess["money"] -= cost
        chips, mult = _planet_step(sess, arg)
        _gain_hand_level(sess, arg, chips, mult, 1)
        _bump_price_step(sess)
    elif action == "reroll":
        if challenge_flag(sess, "no_reroll"):
            raise ValueError("挑战规则禁止重掷")     # C1：no_reroll
        if int(sess.get("itemRerollFree") or 0) > 0:
            sess["itemRerollFree"] -= 1        # 道具免费重掷券：免费，不推高价
            # （道具与 CC 的免费重掷各自独立计数，不共享运行时状态）
        elif int(sess.get("ccRerollFree") or 0) > 0:
            sess["ccRerollFree"] -= 1          # CC 免费重掷：免费，不推高价
        elif sess["freeRerolls"] > 0:
            sess["freeRerolls"] -= 1          # Chaos the Clown：免费，不推高价
        else:
            if not _can_pay(sess, jcfg, sess["rerollCost"]):
                raise ValueError("钱不够")
            sess["money"] -= sess["rerollCost"]
            sess["rerollCost"] += REROLL_STEP
        sess["rerolls"] = int(sess.get("rerolls") or 0) + 1   # P8 Flash Card
        sess["shopNo"] += 1
        sess["shopJokers"] = _shop_pair(sess, jcfg)
        sess["shopEds"] = _shop_eds(sess, jcfg)
        sess["shopStickers"] = _shop_stickers(sess)   # S1：贴纸随重掷重掷
        sess["shopConsumable"] = _shop_consumable(sess)
        # CC pack_reroll（2026-11-18）：refresh=未售出的包位一起刷新，
        # clear=未售出的包位直接下架；已售出的 key="" 永远保持空。
        # 免费包（标签/信物给的 free 位）不参与刷新/清空，避免吞掉既有奖励。
        pr_mode = cc_pack_reroll_mode(sess)
        if pr_mode == "none":
            sess["shopPacks"] = []           # 空架：本店根本没有包位
        elif pr_mode:
            slots = _shop_pack_slots(sess)
            for i, slot in enumerate(slots):
                if not slot.get("key") or slot.get("free"):
                    continue
                if pr_mode == "clear":
                    slot["key"] = ""
                    slot["items"] = []
                else:
                    pid = _pick_pack_id(sess, i, jcfg)
                    slot["key"] = pid
                    slot["items"] = _pack_items(sess, pid, i, jcfg) if pid else []
            sess["shopPacks"] = slots
        # Balatro 同款：重掷只换商店卡牌，补充包不刷新（买掉就是空）。
        # 旧实现把 shopPack/shopPackKind 也重生，等于同一家店无限买幻灵包。
    elif action == "sell":
        slot = next((j for j in sess["jokers"] if str(j.get("uid")) == str(arg)), None)
        if slot is None:
            raise ValueError("没有这张小丑")
        if challenge_flag(sess, "no_sell"):
            raise ValueError("挑战规则禁止卖出小丑")     # C1：no_sell
        if slot.get("pinned"):
            raise ValueError("钉在最左槽的小丑不能卖出")   # v4 On a Knife's Edge
        if "eternal" in (slot.get("stk") or []):
            raise ValueError("永恒贴纸的小丑不能卖出")   # S1 Black 档
        # Liquidation 全场折扣同步压低卖价（无折扣时 = 旧 sell_value 口径）
        # 道具回收购物袋：本局每次卖小丑都额外 +$（sell_bonus）
        gain = sell_value_for(sess, jcfg.get(slot["id"], {}), slot)
        bonus = item_sell_bonus(sess)
        sess["money"] += gain + bonus
        sess["jokers"].remove(slot)
        _on_sell_joker(sess, jcfg, slot)
        sess["jokersSold"] = int(sess.get("jokersSold") or 0) + 1   # P8 Campfire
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

_TARGET_EFFECTS = ("suit_convert", "rank_up", "destroy_cards",
                   "apply_enh", "apply_seal", "copy_card", "apply_edition")


def _enh_ids(sess):
    """可用增强 id 列表（S2 随机增强牌用）：数据文件优先，内建兜底。"""
    ids = sorted((_defs(sess).get("enhancements") or {}).keys())
    return ids or sorted(ENH_DEFAULTS["enhancements"].keys())


def _add_generated_card(sess, card):
    """S2 幻灵造牌：加入手牌 + 记入 extraCards（与隐生副本同管线——之后每关
    重洗并回牌组，牌组允许 >52）。返回带 cid 的牌。"""
    extra = sess.setdefault("extraCards", [])
    c = dict(card)
    c["cid"] = "x:%d" % (len(extra) + 1)
    extra.append(dict(c))
    sess["hand"].append(dict(c))
    return c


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

    规则（P7-3 拍板；2026-11-15 按 Balatro 原版修正愚者）：
      - 星球 hand_level 立即生效（盲注/商店都可）；钱类塔罗（Hermit/Temperance）
        随时可用；目标类塔罗（改花色/升点/销毁）**仅盲注阶段**且必须选 1~max 张。
      - 愚者 copy_last **只复制上一张用过的塔罗/星球卡到消耗品槽**（不是立即执行
        效果，也不能复制幻灵/隐生）；用愚者不更新 lastConsumable。
      - 用后消耗品离槽；lastConsumable 只记最后一张塔罗/星球（幻灵不覆盖）。"""
    phase = sess.get("phase")
    if phase not in ("blind", "shop"):
        raise ValueError("本局已经结束")
    ensure_card_ids(sess)
    slots = sess.setdefault("consumables", [])
    slot = next((x for x in slots if str(x.get("uid")) == str(uid)), None)
    if slot is None:
        raise ValueError("没有这张消耗品")
    cid = str(slot.get("id") or "")
    d0 = _cdefs(sess).get(cid)
    if not d0:
        raise ValueError("未知消耗品")
    eff0 = d0.get("effect") or ""
    if eff0 == "copy_last":
        last = str(sess.get("lastConsumable") or "")
        d2 = _cdefs(sess).get(last) if last else None
        if not last or last == cid or not d2 or d2.get("effect") == "copy_last":
            raise ValueError("没有可复制的塔罗或星球（先使用一张）")
        if (d2.get("kind") or "") not in ("tarot", "planet"):
            raise ValueError("愚者只能复制塔罗或星球牌，不能复制幻灵")
        slots.remove(slot)                         # 愚者自身离槽，腾出位置
        use_no = int(sess.get("consUseNo") or 0) + 1
        sess["consUseNo"] = use_no                 # 成功使用才推进随机流
        if (d0.get("kind") or "") == "tarot":      # 愚者本身仍算用过一张塔罗
            sess["tarotsUsed"] = int(sess.get("tarotsUsed") or 0) + 1
        uid2 = sess.get("consumableSeq", 1)
        slots.append({"uid": uid2, "id": last})
        sess["consumableSeq"] = uid2 + 1
        _cc_first_use_pay(sess)              # CC2 首用消耗品奖金（愚者也算用过）
        return {"id": cid, "effect": "copy_last", "source": last,
                "detail": {"copied": last, "uid": uid2}, "cards": []}
    eff, param, source = eff0, dict(d0.get("param") or {}), cid
    idxs = []
    if eff in _TARGET_EFFECTS:
        if phase != "blind":
            raise ValueError("目标类塔罗只能在盲注阶段使用")
        maxn = int(param.get("max", 3))
        idxs = _resolve_use_cards(sess, cards, maxn)
    detail = {}
    use_no = int(sess.get("consUseNo") or 0) + 1
    if eff == "boss_null":
        # 幻灵「静音键」：本关 Boss 词条失效（一次性）。必须在 Boss 关开局前用——
        # 出了牌再免疫就等于「打完才想起来」，那还是运气不是决策。
        if phase != "blind":
            raise ValueError("只能在盲注阶段用（Boss 关开局前）")
        if int(sess.get("blindNo") or 0) != 2:
            raise ValueError("只有 Boss 关用得上：这关不是 Boss")
        if sess.get("bossMuted"):
            raise ValueError("本关的 Boss 词条已经失效了")
        if int(sess.get("roundScore") or 0) > 0:
            raise ValueError("本关已经出过牌，免疫要在开局前用")
        sess["bossMuted"] = True
        sess["blindReq"] = stake_blind_req(sess, sess["ante"], sess["blindNo"],
                                           None)
        _sync_boss_phases(sess)   # v4 词条失效 = 按普通 Boss 打，清段字段
        detail = {"muted": True, "boss": sess.get("boss") or ""}
    elif eff == "random_enhanced":
        # S2 Familiar / Grim / Incantation：先销毁手牌随机 destroy 张，再加入
        # add 张随机增强牌（ranks = face 人头 JQK / ace A / numbered 2–10）。
        # 随机流锚点 rand(seed,'spectral',blindIndex,useNo,salt)，与献祭同族。
        if phase != "blind":
            raise ValueError("这张幻灵只能在盲注阶段使用")
        hand = sess["hand"]
        if not hand:
            raise ValueError("手牌为空，没法换牌")
        destroy = max(0, int(param.get("destroy", 1)))
        left = list(range(len(hand)))
        picks = []
        for k in range(min(destroy, len(hand))):
            j = rand(sess["seed"], "spectral", sess["blindIndex"], use_no, k) % len(left)
            picks.append(left.pop(j))
        for i in sorted(picks, reverse=True):
            _remove_card_forever(sess, hand.pop(i))
        mode = str(param.get("ranks") or "face")
        if mode == "ace":
            ranks = (14,)
        elif mode == "numbered":
            ranks = tuple(range(2, 11))
        else:
            ranks = tuple(FACE_RANKS)
        add = max(1, int(param.get("add", 3)))
        enhs = _enh_ids(sess)
        added = []
        for k in range(add):
            salt = 1000 + k * 4
            r = ranks[rand(sess["seed"], "spectral", sess["blindIndex"],
                           use_no, salt) % len(ranks)]
            s = rand(sess["seed"], "spectral", sess["blindIndex"],
                     use_no, salt + 1) % 4
            e = enhs[rand(sess["seed"], "spectral", sess["blindIndex"],
                          use_no, salt + 2) % len(enhs)]
            c = _add_generated_card(sess, {"r": r, "s": s, "enh": e})
            added.append({"r": r, "s": s, "enh": e, "cid": c["cid"]})
        detail = {"destroyed": sorted(picks), "destroyN": len(picks),
                  "added": added, "handLeft": len(hand)}
    elif eff == "apply_edition":
        # S2 Aura：给选中的 1 张手牌随机加 Foil/Holographic/Polychrome 版本。
        eds = [str(x) for x in (param.get("editions") or [])
               if str(x) in (_defs(sess).get("editions") or {})]
        if not eds:
            eds = ["foil", "holo", "poly"]
        eid = eds[rand(sess["seed"], "spectral", sess["blindIndex"],
                       use_no, 0) % len(eds)]
        for i in idxs:
            c = sess["hand"][i]
            c["ed"] = eid
            _set_card_mod(sess, c, "ed", eid)
        detail = {"ed": eid, "cards": list(idxs)}
    elif eff == "rank_random":
        # S2 Ouija：全部手牌转成同一随机点数（石头牌无点数跳过）。
        if phase != "blind":
            raise ValueError("这张幻灵只能在盲注阶段使用")
        hand = sess["hand"]
        if not hand:
            raise ValueError("手牌为空，没法转点数")
        r = 2 + rand(sess["seed"], "spectral", sess["blindIndex"],
                     use_no, 0) % 13
        changed = []
        for i, c in enumerate(hand):
            if _is_stone(c):
                continue
            c["r"] = r
            _set_card_mod(sess, c, "r", r)
            changed.append(i)
        detail = {"rank": r, "cards": changed}
    elif eff == "joker_negative":
        # S2 Ectoplasm：随机 1 张小丑变负片（+1 槽）；手牌上限永久 -1 由效果
        # 末尾的通用 param.hand_size 处理（数据里写 hand_size:-1）。
        js = sess.get("jokers") or []
        if not js:
            raise ValueError("没有小丑可以变负片")
        i = rand(sess["seed"], "spectral", sess["blindIndex"],
                 use_no, 0) % len(js)
        js[i]["ed"] = "negative"
        detail = {"slot": i, "joker": js[i]["id"], "ed": "negative"}
    elif eff == "copy_joker_wipe":
        # S2 Ankh：复制随机 1 张小丑（去掉负片），销毁其余小丑。
        # 2026-11-18 用户实报修复：原实现把副本放在源卡槽位、**源卡被当成「其余」
        # 一起销毁**，结算后只剩 1 张（玩家看到的「复制出来的那张也没了」）。
        # 本行 desc 与 wiki 都是「销毁其余」→ 源卡 + 副本都留下，副本紧挨源卡右侧
        # （槽序 = 触发顺序，跟着源卡走最可预期）。
        js = sess.get("jokers") or []
        pickable = [j for j in js
                    if not (isinstance(j, dict) and j.get("pinned"))]
        if not pickable:
            raise ValueError("没有小丑可以复制")
        src = pickable[rand(sess["seed"], "spectral", sess["blindIndex"],
                            use_no, 0) % len(pickable)]
        cp = {"uid": sess.get("jokerSeq", 1), "id": src["id"],
              "g": list(src.get("g") or [])}
        if src.get("ed") and src["ed"] != "negative":
            cp["ed"] = src["ed"]                  # 副本保留版本，去除负片
        if src.get("stk"):
            cp["stk"] = list(src["stk"])
        if src.get("pr"):
            cp["pr"] = int(src["pr"])
        # 槽位校验（2026-11-18 补）：源卡现在会被保留，副本又不是负片 → 要再占
        # 1 格。全场都是 Eternal（Non-Perishable 挑战）时一个都销毁不掉，牌满就
        # 装不下副本；此时提前拒绝（不动任何状态），别让 jokers 超出槽位——
        # 前端按 jokerCap 画格子，多出来的那张会「隐身但照样生效」。
        kept = [j for j in js
                if j is src or (isinstance(j, dict) and j.get("pinned"))
                or "eternal" in (j.get("stk") or [])]
        if sess.get("jokerLocked"):
            raise ValueError("小丑槽被锁住，安卡用不了")
        base = (MAX_JOKERS + deck_param(sess, "joker_slots")
                + voucher_sum(sess, "mod", "joker_slots")
                + stake_sum(sess, "joker_slots")
                + challenge_sum(sess, "joker_slots"))
        nonneg = sum(1 for j in kept if j.get("ed") != "negative")
        negn = len(kept) - nonneg            # 负片自身不占槽，但会给容量 +1
        if nonneg + 1 > base + negn:
            raise ValueError("小丑槽放不下副本（安卡要再占 1 格）")
        # Eternal 小丑不能被销毁（S1 贴纸语义；Non-Perishable 下全场都是
        # Eternal，Ankh 只复制不清理）。源卡保留、副本紧随其后，其余永恒保持原序。
        # v4 pinned 同豁免：钉死最左槽的小丑不可被销毁，也不可被随机选中复制。
        out = []
        for j in js:
            if j is src:
                out.append(j)                     # 源卡保留（Ankh 是复制，不是替换）
                out.append(cp)                    # 副本紧挨源卡
            elif (isinstance(j, dict) and j.get("pinned")) \
                    or "eternal" in (j.get("stk") or []):
                out.append(j)
        destroyed = len(js) - (len(out) - 1)      # 副本不算「被销毁」
        sess["jokers"][:] = out
        sess["jokerSeq"] = int(sess.get("jokerSeq") or 1) + 1
        detail = {"copied": src["id"], "destroyed": destroyed,
                  "uid": cp["uid"]}
    elif eff == "joker_edition_wipe":
        # S2 Hex：随机 1 张小丑变多彩（×1.5），销毁其余全部小丑。
        js = sess.get("jokers") or []
        pickable = [j for j in js
                    if not (isinstance(j, dict) and j.get("pinned"))]
        if not pickable:
            raise ValueError("没有小丑可以附魔")
        tgt = pickable[rand(sess["seed"], "spectral", sess["blindIndex"],
                            use_no, 0) % len(pickable)]
        eid = str(param.get("ed") or "poly")
        if eid not in (_defs(sess).get("editions") or {}):
            eid = "poly"
        tgt["ed"] = eid
        jid = tgt["id"]
        # 同 Ankh：Eternal 小丑不能被销毁，只留被附魔的那张 + 其余永恒。
        # v4 pinned 同豁免（钉死最左槽不可被销毁、不可被随机选中附魔）。
        keep = [j for j in js
                if j is tgt or (isinstance(j, dict) and j.get("pinned"))
                or "eternal" in (j.get("stk") or [])]
        destroyed = len(js) - len(keep)
        sess["jokers"][:] = keep
        detail = {"ed": eid, "joker": jid, "destroyed": destroyed}
    elif eff == "create_joker":
        # S2 Wraith / The Soul：造 1 张指定稀有度小丑。Wraith 钱清零（无论
        # 有没有空槽，wiki 同款）；The Soul must_have_room（无空槽直接拒绝）。
        rarity = str(param.get("rarity") or "rare")
        if param.get("must_have_room") and not _can_add_joker(sess):
            raise ValueError("没有空的小丑槽")
        created = _give_random_joker(
            sess, jcfg, rarity, ignore_pool=bool(param.get("ignore_pool")))
        if param.get("must_have_room") and not created:
            raise ValueError("没有可用的%s小丑" % rarity)
        if "money_set" in param:
            sess["money"] = max(0, int(param.get("money_set") or 0))
        detail = {"rarity": rarity, "created": bool(created),
                  "money": sess["money"]}
        if created:
            detail["joker"] = sess["jokers"][-1]["id"]
    elif eff == "hand_level":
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
            if _is_stone(sess["hand"][i]):
                continue                       # 石头牌无花色，改色无效
            sess["hand"][i]["s"] = s
            _set_card_mod(sess, sess["hand"][i], "s", s)
        detail = {"suit": s, "cards": list(idxs)}
    elif eff == "rank_up":
        for i in idxs:
            if _is_stone(sess["hand"][i]):
                continue                       # 石头牌无点数，升点无效
            r = int(sess["hand"][i]["r"]) + 1
            sess["hand"][i]["r"] = 2 if r > 14 else r     # K→A、A→2 回绕
            _set_card_mod(sess, sess["hand"][i], "r", sess["hand"][i]["r"])
        detail = {"cards": list(idxs)}
    elif eff == "destroy_cards":
        for i in sorted(idxs, reverse=True):
            c = sess["hand"].pop(i)                        # 手牌变少，牌组永久移除
            _remove_card_forever(sess, c)
        detail = {"cards": list(idxs), "handLeft": len(sess["hand"])}
    elif eff == "destroy_random":
        # P7-5 献祭：随机销毁手牌 count 张（seed 派生不放回抽样）+ $money。
        # 随机流锚点与文档一致：rand(seed,'spectral',blindIndex,useNo,k)。
        if phase != "blind":
            raise ValueError("献祭只能在盲注阶段使用")
        hand = sess["hand"]
        if not hand:
            raise ValueError("手牌为空，没法献祭")
        n = min(int(param.get("count", 5)), len(hand))
        left = list(range(len(hand)))
        picks = []
        for k in range(n):
            j = rand(sess["seed"], "spectral", sess["blindIndex"], use_no, k) % len(left)
            picks.append(left.pop(j))
        for i in sorted(picks, reverse=True):
            _remove_card_forever(sess, hand.pop(i))
        gain = int(param.get("money", 20))
        sess["money"] += gain
        detail = {"cards": sorted(picks), "destroyed": n, "gain": gain,
                  "money": sess["money"], "handLeft": len(hand)}
    elif eff == "suit_random":
        # P7-5 印记：全部手牌转成一种 seed 派生随机花色（石头牌无花色跳过）。
        if phase != "blind":
            raise ValueError("印记只能在盲注阶段使用")
        hand = sess["hand"]
        if not hand:
            raise ValueError("手牌为空，没法转花色")
        s = rand(sess["seed"], "spectral", sess["blindIndex"], use_no, 0) % 4
        changed = []
        for i, c in enumerate(hand):
            if _is_stone(c):
                continue
            c["s"] = s
            _set_card_mod(sess, c, "s", s)
            changed.append(i)
        detail = {"suit": s, "cards": changed}
    elif eff == "copy_card":
        # P7-5 隐生：复制选中的 1 张手牌 copies 份追加到手牌尾部；副本同时
        # 记入 extraCards，之后每关重洗都会并回牌组（牌组允许 >52）。
        src = sess["hand"][idxs[0]]
        copies = max(1, int(param.get("copies", 2)))
        for _ in range(copies):
            extra = sess.setdefault("extraCards", [])
            c = dict(src)
            c["cid"] = "x:%d" % (len(extra) + 1)
            extra.append(dict(c))
            sess["hand"].append(c)
        detail = {"card": idxs[0], "copies": copies,
                  "handLeft": len(sess["hand"]),
                  "extra": len(sess.get("extraCards") or [])}
    elif eff == "hand_level_all":
        # P7-5 黑洞：全 12 型各升 levels 级（步长按各型星球卡；秘密型无卡用 +10/+1 兜底）。
        levels = max(1, int(param.get("levels", 1)))
        for t in TYPE_KEYS:
            chips, mult = _planet_step(sess, t)
            _gain_hand_level(sess, t, chips * levels, mult * levels, levels)
        detail = {"levels": levels,
                  "handLevelNums": {t: int(_level_nums(sess).get(t, 1))
                                    for t in TYPE_KEYS}}
    elif eff == "apply_enh":
        eid = str(param.get("enh") or "")
        if eid not in (_defs(sess).get("enhancements") or {}):
            raise ValueError("未知增强")
        for i in idxs:
            c = sess["hand"][i]
            c["enh"] = eid
            _set_card_mod(sess, c, "enh", eid)             # 整局持久化
        detail = {"enh": eid, "cards": list(idxs)}
    elif eff == "apply_seal":
        sid = str(param.get("seal") or "")
        if sid not in (_defs(sess).get("seals") or {}):
            raise ValueError("未知蜡封")
        for i in idxs:
            c = sess["hand"][i]
            c["seal"] = sid
            _set_card_mod(sess, c, "seal", sid)
        detail = {"seal": sid, "cards": list(idxs)}
    elif eff == "wheel_edition":
        # 命运之轮：1/4 概率给随机小丑加 Foil/Holo/Poly 版本（seed 派生；
        # 已有版本的小丑不重复附魔；全都有版本/没小丑 = 无目标拒绝）
        cands = [k for k, j in enumerate(sess["jokers"]) if not j.get("ed")]
        if not cands:
            raise ValueError("没有可附魔的小丑（槽空或都已有版本）")
        if not _odds_hit(sess, jcfg, 1, 4, sess["seed"], "wheel", use_no, 0):
            detail = {"success": False, "ed": ""}     # P10b：Oops 下 1/4→1/2
        else:
            jslot = cands[rand(sess["seed"], "wheel", use_no, 1) % len(cands)]
            eds = [eid for eid in _SHOP_ED_ORDER
                   if eid != "negative"
                   and _edef(sess, "editions", eid).get("wheel")]
            if not eds:
                eds = ["foil", "holo", "poly"]
            eid = eds[rand(sess["seed"], "wheel", use_no, 2) % len(eds)]
            sess["jokers"][jslot]["ed"] = eid
            detail = {"success": True, "slot": jslot, "ed": eid,
                      "joker": sess["jokers"][jslot]["id"]}
    elif eff == "money_double":
        cap = int(param.get("cap", 20))
        before = int(sess["money"])
        gain = min(before, cap)                    # 翻倍，增量封顶 $20（Balatro 原表口径）
        sess["money"] = before + gain
        detail = {"money": sess["money"], "gain": gain, "cap": cap}
    elif eff == "sell_value":
        cap = int(param.get("cap", 50))
        # Liquidation 全场折扣同步压低卖价（Temperance 口径跟随现行卖价）
        total = sum(sell_value_for(sess, jcfg.get(j["id"], {}))
                    for j in sess["jokers"])
        gain = min(total, cap)
        sess["money"] += gain
        detail = {"money": sess["money"], "gain": gain, "cap": cap}
    else:
        raise ValueError("消耗品效果未知：%s" % eff)
    # S2 通用永久手牌上限修正（Ouija/Ectoplasm 的 param.hand_size=-1）：
    # 任何消耗品都能带该键，累加进 handSizeMod，effective_hand_size 同一条链。
    try:
        hs = int(param.get("hand_size") or 0)
    except (TypeError, ValueError):
        hs = 0
    if hs:
        sess["handSizeMod"] = int(sess.get("handSizeMod") or 0) + hs
        if isinstance(detail, dict):
            detail["handSizeMod"] = sess["handSizeMod"]
            detail["handSize"] = effective_hand_size(sess, jcfg)
    # Balatro 同款：销毁类效果把最后一张手牌也烧掉时，自动补回手牌；
    # 只要手里还有牌就不补（连续两张献祭不会再卡成 0 张）。
    if phase == "blind" and not (sess.get("hand") or []):
        before = len(sess.get("hand") or [])
        _deal(sess, jcfg)
        if isinstance(detail, dict) and len(sess.get("hand") or []) != before:
            detail["handLeft"] = len(sess["hand"])
            detail["refilled"] = len(sess["hand"]) - before
    slots.remove(slot)
    sess["consUseNo"] = use_no          # 成功使用才推进轮盘随机流
    if (d0.get("kind") or "") == "tarot":  # P10a Fortune Teller：按塔罗自身计数
        sess["tarotsUsed"] = int(sess.get("tarotsUsed") or 0) + 1
    elif (d0.get("kind") or "") == "planet":  # P10b Constellation：按星球计数
        sess["planetsUsed"] = int(sess.get("planetsUsed") or 0) + 1
    if (d0.get("kind") or "") in ("tarot", "planet"):
        sess["lastConsumable"] = cid            # 愚者只认最后一张塔罗/星球
    _cc_first_use_pay(sess)                     # CC2 首用消耗品奖金（成功使用才发）
    return {"id": cid, "effect": eff, "source": source,
            "detail": detail, "cards": idxs}


def open_pack(sess, idx=None, jcfg=None):
    """开已购补充包：从待选内容里选 1 张（Normal/Jumbo）或最多 2 张（Mega），
    其余弃掉（不留存）；CC3「开包多选」在基础 choose 上再加（最多不超过包内容
    张数）。idx = 内容下标：
      None / -1 / "skip"          → 跳过这包（packsSkipped+1，槽满也能跳）；
      int                         → 选 1 张（旧口径）；
      list/tuple                  → 多选（去重、0..len-1、张数 ≤ choose）。
    拿的张数 < choose 也计一次 packsSkipped（wiki Red Card 口径：Mega 只拿 1
    张再关包 = 跳包）。容量按内容 kind 校验：消耗品走消耗品槽、小丑走小丑槽、
    扑克牌加入牌组（extraCards，无槽位限制）。返回 {id, picked:[...], skipped?}。
    jcfg = 小丑配置（joker 内容展开 + P10a Hallucination 开包掷 pack_chance）。"""
    if sess.get("phase") != "shop":
        raise ValueError("当前不在商店阶段")
    pending = _pending_pack_items(sess)
    if not pending:
        raise ValueError("没有待选的补充包")
    pid = str(sess.get("pendingPackKind") or "")
    pd = _pack_def_of(sess, pid)
    choose = (min(len(pending), max(1, int(pd.get("choose") or 1))
                  + cc_pack_choose_bonus(sess))) if pd else 1
    if idx is None or idx == -1 or idx == "skip" or idx == "skip_pack" or (
            isinstance(idx, str) and idx.lower() in ("skip", "-1")):
        idxs = []
    elif isinstance(idx, bool):
        raise ValueError("选择补充包里的哪一张？")
    elif isinstance(idx, int):
        idxs = [idx]
    elif isinstance(idx, (list, tuple)):
        if any(isinstance(x, bool) or not isinstance(x, int) for x in idx):
            raise ValueError("选择补充包里的哪一张？")
        idxs = list(idx)
    else:
        raise ValueError("选择补充包里的哪一张？")
    idxs = sorted({int(x) for x in idxs})
    if len(idxs) > choose:
        raise ValueError("这包最多选 %d 张" % choose)
    for i in idxs:
        if not (0 <= i < len(pending)):
            raise ValueError("选择补充包里的哪一张？")
    # 容量校验（按内容 kind 分槽，与 _can_add_joker 同一 base 表达式——D1 门票
    # 纪律）：任何一张放不下整包拒绝（玩家可少拿或跳过）。
    items = [pending[i] for i in idxs]
    cons_n = sum(1 for it in items if "cid" in it
                 and str(it["cid"]) in _cdefs(sess))
    joker_n = sum(1 for it in items if "cid" in it
                  and str(it["cid"]) not in _cdefs(sess))
    if cons_n and (len(sess.get("consumables") or []) + cons_n
                   > effective_consumable_slots(sess)):
        raise ValueError("消耗品槽已满")
    if joker_n:
        base = (MAX_JOKERS + deck_param(sess, "joker_slots")
                + voucher_sum(sess, "mod", "joker_slots")
                + stake_sum(sess, "joker_slots")
                + challenge_sum(sess, "joker_slots"))
        occupied = len(sess.get("jokers") or []) - _negative_count(sess)
        if sess.get("jokerLocked") or base <= 0:
            raise ValueError("小丑槽已满")
        if joker_n > max(0, base - occupied):
            raise ValueError("小丑槽已满")
    for it in items:
        if "card" in it:
            if not _give_extra_card(sess, it["card"]):
                raise ValueError("补充包内容损坏")
        else:
            cid = str(it["cid"])
            if cid in _cdefs(sess):
                if not _give_consumable(sess, cid):
                    raise ValueError("消耗品槽已满")
            else:
                jd = (jcfg or {}).get(cid)
                if not jd:
                    raise ValueError("补充包内容损坏")
                sess.setdefault("jokers", []).append(_force_eternal(
                    sess, _new_joker(cid, jd, sess.get("jokerSeq", 1))))
                sess["jokerSeq"] = int(sess.get("jokerSeq") or 1) + 1
    sess["pendingPack"] = []                              # 其余弃掉
    sess["pendingPackKind"] = ""
    if len(items) < choose:                   # wiki Red Card：没拿满 = 跳包一次
        sess["packsSkipped"] = int(sess.get("packsSkipped") or 0) + 1
    _pack_chance(sess, jcfg)                  # P10a Hallucination（开包即掷）
    return {"id": next((str(it["cid"]) for it in items if "cid" in it), ""),
            "picked": [dict(it) for it in items], "skipped": not items}


def _deck_rank_count(sess, rank):
    """P9 Cloud 9：本局牌组现存某点数的张数。扫描手牌/牌堆/弃牌堆（打出的
    牌已进弃牌堆，所以关底清点即「整副牌组」）；石头牌无点数不计；已永久
    销毁的牌不在任何牌堆里，天然排除。"""
    n = 0
    for pile in ("hand", "deck", "discardPile"):
        for c in (sess.get(pile) or []):
            if (not _is_stone(c)) and int(c.get("r") or 0) == int(rank):
                n += 1
    return n


def _round_end(sess, jcfg):
    """关底结算：P7-4 黄金增强（仍在手每张 +$3）与蓝封（逐张生成本关最终
    牌型的星球卡，槽满则弃）→ round_end 钱（Golden / Delayed Gratification /
    Faceless / P9 Cloud 9 per:"nines"）→ chance on:held 关底一次（红队 pin）→
    growth on:round_end（Popcorn，从买入后的下一个关底起算）→ destroy 1/denom
    自毁。P8：削弱牌不产生关底持有效果（黄金/蓝封跳过）；Mime 让黄金/蓝封额外
    触发 n 次（retrigger_held 累加）。P10b：Pareidolia 下 held face 关底判定
    全局放开；概率走 _odds（Oops! All 6s 翻倍，含自毁）。S1：易逝失效的小丑
    round_end/chance 停摆；永恒小丑豁免自毁；末尾再跑易逝倒计时 -1 与租借
    每张 -$3（都在关底账内，先于 _payout 的利息）。"""
    hand = sess.get("hand") or []
    face_all = _pareidolia(sess, jcfg)
    dbl = _double_odds(sess, jcfg)
    times = 1 + _held_retrigger(sess, jcfg)
    for c in hand:                        # 黄金增强：关底仍在手 +$3
        if _is_debuffed(sess, c, jcfg):
            continue
        if (c.get("enh") or "") == "gold":
            gain = _eparam(sess, "enhancements", "gold", "money", 3)
            sess["money"] += gain * times
    last_ht = sess.get("lastHandType") or ""
    for c in hand:                        # 蓝封：本关最终牌型的星球卡（需槽位）
        if _is_debuffed(sess, c, jcfg):
            continue
        if (c.get("seal") or "") == "blue":
            for _ in range(times):
                _give_consumable(sess, _planet_for(sess, last_ht))
    for slot, jk_self in enumerate(sess["jokers"]):
        if _joker_perished(sess, jk_self):
            continue                      # S1 易逝失效：round_end 钱与骰停摆
        jdef, jk = _eff_joker(sess, jcfg, slot)
        if not jdef or (jk is not jk_self and _joker_perished(sess, jk)):
            continue
        if _joker_expired(sess, jk, jdef):
            continue
        if jdef.get("trigger") == "round_end":
            cond = jdef.get("cond")
            skip = False
            if cond == "no_discards_used":
                skip = sess["discardsUsed"] != 0
            elif isinstance(cond, str) and cond.startswith("discarded_face_ge:"):
                skip = sess["maxDiscardFaces"] < int(cond.split(":", 1)[1])
            elif isinstance(cond, str) and cond.startswith("money_le:"):
                skip = sess["money"] > int(cond.split(":", 1)[1])
            if not skip:
                for op in jdef.get("ops") or []:
                    if op[0] == "money":
                        n = op[1]
                        per = jdef.get("per")
                        if per == "discards":
                            n *= sess["discards"]
                        elif per == "nines":            # P9 Cloud 9：全牌组现存 9
                            n *= _deck_rank_count(sess, 9)
                        elif per == "planets_used":     # J2 Satellite
                            n *= int(sess.get("planetsUsed") or 0)
                        sess["money"] += n
        ch = jdef.get("chance")
        if ch and ch.get("on") == "held":     # 关底一次：对当时手中匹配牌掷
            rng = _Rng(sess["seed"], "heldchance", sess["blindIndex"], jk["uid"])
            for c in sess["hand"]:
                if _is_debuffed(sess, c, jcfg):
                    continue                  # P8：削弱牌不参与关底 held 判定
                if ch.get("cond") and not card_match(c, ch["cond"], face_all):
                    continue
                if _odds(rng.draw(), 1, ch["denom"], dbl):
                    sess["money"] += ch["money"]
        g = jdef.get("growth") or []
        if not isinstance(jk.get("g"), list):
            jk["g"] = [0] * len(g)
        for gi, item in enumerate(g):
            if item.get("on") == "round_end" and gi < len(jk["g"]):
                try:
                    op, n = item["op"][0], item["op"][1]
                except (KeyError, IndexError, TypeError):
                    continue
                if op == "sell_value":             # J2 Egg：每关自身卖价 +$3
                    jk["sv"] = int(jk.get("sv") or 0) + int(n)
                else:
                    jk["g"][gi] += n
        try:
            rem = int(jdef.get("round_end_money") or 0)
        except (TypeError, ValueError):
            rem = 0
        if rem:
            sess["money"] += rem              # J2 Rocket：每关 +$1
        if jdef.get("jokers_sell_value"):     # J2 Gift Card：其他小丑卖价 +$1
            for other in (sess.get("jokers") or []):
                if other is not jk:
                    other["sv"] = int(other.get("sv") or 0) + 1
        rm = jdef.get("round_end_make") or {}
        if rm:
            ok = True
            rc = str(rm.get("cond") or "")
            if rc.startswith("money_le:"):
                try:
                    ok = sess["money"] <= int(rc.split(":", 1)[1])
                except ValueError:
                    ok = False
            rkind = str(rm.get("kind") or "tarot")
            if ok:
                if rkind == "spectral":
                    _give_random_spectral(sess)
                else:
                    _give_random_tarot(sess)
        md = jdef.get("mod_decay") or {}
        if md:
            try:
                step = int(md.get("per_round") or -1)
            except (TypeError, ValueError):
                step = -1
            if jk is jk_self:
                jk["md"] = int(jk.get("md", 0)) + step
        if jdef.get("on_sell") and isinstance(jdef.get("on_sell"), dict):
            jk_self["ra"] = int(jk_self.get("ra") or 0) + 1
    keep = []
    for slot, jk in enumerate(sess["jokers"]):
        d = jcfg.get(jk["id"], {}).get("destroy")
        if (d and "eternal" not in (jk.get("stk") or [])
                and not jk.get("pinned")
                and _odds_hit(sess, jcfg, 1, d["denom"], sess["seed"], "destroy",
                              sess["blindIndex"], slot)):
            continue                           # 自毁（Oops 下概率翻倍；S1 永恒豁免；
                                               # v4 pinned 同豁免）
        keep.append(jk)
    sess["jokers"] = keep
    # S1 关底贴纸账：易逝倒计时 -1（归零后 _joker_perished 恒 True）；租借每张
    # -$3（先扣租费再算利息，与 Balatro「关底结账」同序；钱夹 ≥0）。跳过的关
    # 不跑 _round_end，也就不扣租费（没打这关不收钱）。
    for jk in sess["jokers"]:
        if "perishable" in (jk.get("stk") or []):
            pr = int(jk.get("pr") or 0)
            if pr > 0:
                jk["pr"] = pr - 1
        if "rental" in (jk.get("stk") or []):
            sess["money"] = max(0, sess["money"] - RENTAL_FEE)


# ---------- B8 盲注开局应用（终局 Boss / 铃 / 橡果 / Ox 口径） ----------

def _most_played(sess):
    """开局时点的「最常打牌型」（The Ox 判定源）：全牌局 handTypeCounts 里
    count≥1 的最大者；并列取 TYPE_KEYS 序第一个（本站口径，Balatro 用 Lua
    pairs 序不可复现，取固定序保证同局面可重放）。没打过任何牌 = ""。"""
    counts = sess.get("handTypeCounts") or {}
    best, best_n = "", 0
    for t in TYPE_KEYS:
        try:
            n = int(counts.get(t, 0) or 0)
        except (TypeError, ValueError):
            n = 0
        if n > best_n:
            best, best_n = t, n
    return best


def _clear_blind_flags(sess):
    """上一关遗留的临时标记清理：小丑 fd（橡果面朝下，关底翻回）、小丑/手牌
    bell（铃强制选中只活一关）。过关进店 / 跳关推进 / 新关开局都调用。"""
    for jk in (sess.get("jokers") or []):
        if isinstance(jk, dict):
            jk.pop("fd", None)
    for c in (sess.get("hand") or []):
        if isinstance(c, dict):
            c.pop("fd", None)
            c.pop("bell", None)


def _blind_add_card(sess, spec):
    """J2 盲注开局加牌（Marble Joker / Certificate）：加入 extraCards 与当前
    牌堆（下一关重洗仍在）。spec: {random?:bool, r?, s?, enh?, seal?, count?}。
    坏数据静默跳过。"""
    try:
        count = max(0, int(spec.get("count") or 1))
    except (TypeError, ValueError):
        count = 1
    added = 0
    for _ in range(count):
        sess["makeSeq"] = int(sess.get("makeSeq") or 0) + 1
        seq = sess["makeSeq"]
        if spec.get("random"):
            i = rand(sess["seed"], "add_card", seq, 0) % 52
            r, s = 2 + i % 13, i // 13
        else:
            try:
                r = int(spec.get("r") or 2)
                s = int(spec.get("s") or 0)
            except (TypeError, ValueError):
                break
        if not (2 <= r <= 14 and 0 <= s <= 3):
            continue
        card = {"r": r, "s": s}
        if spec.get("enh"):
            card["enh"] = str(spec["enh"])
        if spec.get("ed"):
            card["ed"] = str(spec["ed"])
        if spec.get("seal"):
            seals = sorted((_defs(sess).get("seals") or {}).keys())
            if seals:
                card["seal"] = seals[rand(sess["seed"], "add_seal", seq, 0)
                                      % len(seals)]
        extra = sess.setdefault("extraCards", [])
        card["cid"] = "x:%d" % (len(extra) + 1)
        extra.append(_clone(card))
        sess.setdefault("deck", []).append(_clone(card))
        added += 1
    return added


def _blind_start_apply(sess, jcfg):
    """新盲注开局的应用段（_advance_blind / new_session 在发牌后调用）：
    J2 新机制（数据先行，词表外字段忽略）：
      blind_start.mod {hands,discards}      本关加/减手数与弃牌（Burglar）
      blind_start.discards_zero:true       弃牌清零（Burglar 的 -3 弃）
      blind_start.add_card {..}            加牌进牌组（Marble/Certificate）
      blind_start.destroy_right:true       销毁右邻小丑并永久成长（Ceremonial）
      blind_start.destroy_random:true      销毁随机其他小丑（Madness）
      per_blind_xmult:n                    每次选盲注实例 +n（Madness）
      boss_mute:true                       常驻禁用 Boss 词条（Chicot）
    - Amber Acorn（showdown）：全部小丑翻面朝下并按 seed 洗牌序重排——面朝下
      只是隐藏身份，效果照常触发（wiki：靠触发动画辨认；卖价下发 $?）。
    - Cerulean Bell（showdown）：随机指定 1 张手牌为强制选中（bell 标记）。
    只清小丑 fd（上一关橡果遗留）；手牌 fd/bell 无需清——推进时手牌整体重建。
    都只在 Boss 关生效；旧会话缺字段全走 .get 兜底。"""
    for jk in (sess.get("jokers") or []):
        if isinstance(jk, dict):
            jk.pop("fd", None)
    sess["blindDiscards"] = 0
    sess["discardedJacks"] = 0     # J2 Hit the Road：每关重新计数（wiki 口径）
    # ---- J2 盲注开局小丑机制 ----
    if sess.get("bossMutedByJoker"):
        sess["bossMuted"] = False              # 上一关是 Chicot 压的，重算
        sess["bossMutedByJoker"] = False
    mute = False
    for slot, jk_self in enumerate(list(sess.get("jokers") or [])):
        if not any(x is jk_self for x in (sess.get("jokers") or [])):
            continue                      # 已被前序 destroy_right/destroy_random 移除
        if _joker_perished(sess, jk_self):
            continue
        jdef, jk = _eff_joker(sess, jcfg, slot)
        if not jdef or (jk is not jk_self and _joker_perished(sess, jk)):
            continue
        bs = jdef.get("blind_start") or {}
        # J2 Madness：wiki 只在小盲/大盲选定时成长；Boss 关不叠 bx/不毁卡。
        not_boss = int(sess.get("blindNo") or 0) != 2
        if not_boss and (jk_self.get("bx") is not None
                         or jdef.get("per_blind_xmult")):
            jk_self["bx"] = int(jk_self.get("bx") or 0) + 1
        if jdef.get("boss_mute") and not mute:
            mute = True
        mod = bs.get("mod") or {}
        if mod:
            for key, field in (("hands", "hands"), ("discards", "discards")):
                if key in mod:
                    try:
                        sess[field] = max(0 if key == "discards" else 1,
                                          int(sess.get(field) or 0)
                                          + int(mod.get(key) or 0))
                    except (TypeError, ValueError):
                        pass
        if bs.get("discards_zero"):
            sess["discards"] = 0
        if bs.get("add_card"):
            _blind_add_card(sess, bs.get("add_card") or {})
        if bs.get("destroy_right"):
            js = sess.get("jokers") or []
            try:
                ti = next(i for i, x in enumerate(js) if x is jk_self) + 1
            except StopIteration:
                ti = -1
            victim = js[ti] if 0 <= ti < len(js) else None
            if victim is not None and isinstance(victim, dict) \
                    and victim.get("pinned"):
                victim = None                   # v4 pinned 不可被销毁
            if victim is not None:
                vd = jcfg.get(victim.get("id")) or {}
                gain = sell_value_for(sess, vd, victim)
                js.pop(ti)
                g = jdef.get("growth") or []
                if isinstance(jk_self.get("g"), list):
                    for gi, item in enumerate(g):
                        if item.get("on") == "neighbor_sell" and gi < len(jk_self["g"]):
                            try:
                                jk_self["g"][gi] += int(item["op"][1]) * gain
                            except (KeyError, IndexError, TypeError, ValueError):
                                pass
        if bs.get("destroy_random") and not_boss:
            js = sess.get("jokers") or []
            # v4 pinned 不可被销毁类效果选中（Madness 等）
            others = [x for x in js if x is not jk_self
                      and not (isinstance(x, dict) and x.get("pinned"))]
            if others:
                sess["makeSeq"] = int(sess.get("makeSeq") or 0) + 1
                v = others[rand(sess["seed"], "blind_destroy",
                                sess.get("blindIndex", 1),
                                sess["makeSeq"]) % len(others)]
                js.remove(v)
    if mute and not sess.get("bossMuted"):
        sess["bossMuted"] = True
        sess["bossMutedByJoker"] = True
        if int(sess.get("blindNo") or 0) == 2:
            sess["blindReq"] = stake_blind_req(sess, sess["ante"],
                                               sess["blindNo"], None)
            _sync_boss_phases(sess)   # v4 Chicot 压制多阶段词条：按普通 Boss 打
    fx = _boss_fx(sess)
    eff = fx.get("effect")
    if eff == "acorn":
        js = sess.get("jokers") or []
        # v4 pinned 不参与洗牌：钉死最左槽的小丑保持原位，其余重排
        rest = [x for x in js
                if not (isinstance(x, dict) and x.get("pinned"))]
        if len(rest) > 1:
            rng = _Rng(sess["seed"], "acorn", sess.get("blindIndex", 1))
            for i in range(len(rest) - 1, 0, -1):
                j = rng.draw() % (i + 1)
                rest[i], rest[j] = rest[j], rest[i]
            it = iter(rest)
            for i, x in enumerate(js):
                if not (isinstance(x, dict) and x.get("pinned")):
                    js[i] = next(it)
        for jk in js:
            if isinstance(jk, dict):
                jk["fd"] = True
    if eff == "bell":
        _bell_ensure(sess)
    # CC2 迷眼：每关开始随机 n 张手牌面朝下（信息税：只是看不见，出牌/计分
    # 不削弱，与 Boss fd 词条同语义）。seed 派生选牌（锚点 "ccfd"），每关独立
    # 重掷；不打 Boss 关门——所有盲注关生效。
    n_fd = cc_start_fd_n(sess)
    if n_fd > 0:
        hand = sess.get("hand") or []
        k = min(n_fd, len(hand))
        if k > 0:
            rng_fd = _Rng(sess["seed"], "ccfd", sess.get("blindIndex", 1))
            order = list(range(len(hand)))
            for i in range(len(order) - 1, 0, -1):
                j = rng_fd.draw() % (i + 1)
                order[i], order[j] = order[j], order[i]
            for i in order[:k]:
                if isinstance(sess["hand"][i], dict):
                    sess["hand"][i]["fd"] = True


def _bell_ensure(sess):
    """保证「铃关手牌里恰有一张 bell 标记牌」（被打出/弃掉后重新指认）。
    指认 = seed 派生随机（bellSeq 每关从 1 起，每指认一次 +1，同局面可重放）。"""
    if _boss_fx(sess).get("effect") != "bell":
        return
    hand = sess.get("hand") or []
    if any(isinstance(c, dict) and c.get("bell") for c in hand):
        return
    if not hand:
        return
    sess["bellSeq"] = int(sess.get("bellSeq") or 0) + 1
    i = rand(sess["seed"], "bell", sess.get("blindIndex", 1),
             sess["bellSeq"]) % len(hand)
    hand[i]["bell"] = True


def _bell_hand_idx(sess):
    """当前铃标记牌的手牌下标（无 = None）。"""
    for i, c in enumerate(sess.get("hand") or []):
        if isinstance(c, dict) and c.get("bell"):
            return i
    return None


def migrate_boss_ante(s, bcfg=None):
    """旧会话结构迁移（B8，rogue.py _sessions 每次载入调用）：
    ① bossDefs 快照缺终局标记（B8 前开的局）→ 用现行数据文件重定格（同
       vdefs 兜底口径；boss/bossSeen/bossNext 都是 id，刷新安全）；
    ② bossNext 与当前 Ante 的池位不符（旧结构抽的普通词条撞上新终局位）→
       清空，让推进/消费时按现行分池重抽；
    ③ 新会话计数器字段兜底（mostPlayed/antePlayed/soldAtBlind 等）。
    返回 s 便于链式调用。"""
    if not isinstance(s, dict):
        return s
    if bcfg and isinstance(s.get("bossDefs"), dict) and s["bossDefs"]:
        if not any(isinstance(d, dict) and d.get("showdown")
                   for d in s["bossDefs"].values()):
            s["bossDefs"] = boss_defs(bcfg)
    nxt = str(s.get("bossNext") or "")
    if nxt and s.get("blindNo") != 2 and not _boss_ok_for_ante(s, nxt):
        s["bossNext"] = ""
    s.setdefault("mostPlayed", "")
    s.setdefault("antePlayed", [])
    s.setdefault("soldAtBlind", 0)
    s.setdefault("fdSeq", 0)
    s.setdefault("bellSeq", 0)
    s.setdefault("fdFirstPending", False)
    return s


def _shop_exit_jokers(sess, jcfg):
    """J2 Perkeo：离店时复制一张随机持有消耗品为负片（`neg` 标记；本站口径
    仍占消耗品槽，槽满跳过——原版 Negative 不占槽，见 ROGUE-PLAN J2 偏离）。"""
    if sess.get("phase") != "shop":
        return
    for slot, jk_self in enumerate(list(sess.get("jokers") or [])):
        if _joker_perished(sess, jk_self):
            continue
        jdef, jk = _eff_joker(sess, jcfg, slot)
        if not jdef or (jk is not jk_self and _joker_perished(sess, jk)):
            continue
        if not jdef.get("shop_exit_negative"):
            continue
        slots = sess.get("consumables") or []
        if not slots or len(slots) >= effective_consumable_slots(sess):
            continue
        sess["makeSeq"] = int(sess.get("makeSeq") or 0) + 1
        src = slots[rand(sess["seed"], "perkeo", sess["makeSeq"], 0)
                   % len(slots)]
        slots.append({"uid": sess.get("consumableSeq", 1),
                      "id": src.get("id"), "neg": True})
        sess["consumableSeq"] = int(sess.get("consumableSeq", 1)) + 1


def _advance_blind(sess, jcfg):
    """兑现后推进：盲注序号 +1；B8 主局结构 = Ante 1~8（每章 3 关共 24 关），
    Ante 9 起进无尽层（基数 ×2.5/章，锚点 Ante 8）；Ante 8 与此后每 8 章的
    Boss 关抽「终局 Boss」（showdown 池）。
    Boss 关（blindNo==2）在此时消费预告词条（P7-2）：词条只挂 Boss 关，
    小盲/大盲无词条；param.hp_mult / param.hands 在开盲注瞬间生效。"""
    _shop_exit_jokers(sess, jcfg)        # J2 Perkeo：离店复制负片消耗品
    sess["blindIndex"] += 1
    bi = sess["blindIndex"]
    sess["ante"] = (bi - 1) // 3 + 1
    sess["blindNo"] = (bi - 1) % 3
    sess["endless"] = sess["ante"] > MAIN_ANTES
    # 2026-11-16 决策权批：进 Ante（小盲）时抽本 Ante 的 Boss 预告；进 Boss 关时
    # 消费这条预告（不再现抽），重骰次数按 Ante 清零，免疫标记也按关重置。
    # B8：预告/消费都必须适配当前池位（终局位只出终局词条）——旧会话遗留的
    # bossNext 不匹配时按现行分池重抽。
    if sess["blindNo"] == 0:
        sess["bossNext"] = _pick_boss(sess, salt="bossnext")
        sess["bossRerolls"] = 0
    if sess["blindNo"] == 2:
        nxt = str(sess.get("bossNext") or "")
        if not nxt or not _boss_ok_for_ante(sess, nxt):
            nxt = _pick_boss(sess)      # 旧会话遗留 / 池位不符：按现行分池重抽
        sess["boss"] = nxt
        sess["bossNext"] = ""
        sess["bossMuted"] = False
    else:
        sess["boss"] = ""
        sess["bossMuted"] = False
    px = _boss_fx(sess).get("param") or {}
    sess["blindReq"] = stake_blind_req(sess, sess["ante"], sess["blindNo"],
                                       px.get("hp_mult"))
    _sync_boss_phases(sess)     # v4 多阶段 Boss：盲注开始按当前词条拆段/清段
    sess["roundScore"] = 0
    sess["discardsUsed"] = 0
    sess["maxDiscardFaces"] = 0
    sess["blindTypes"] = []
    sess["blindTouched"] = False             # P7-1：新关重新可用跳过
    # B8 每关重置的计数：Ox 的「最常打牌型」在关初定格（本关出牌不改判定，
    # Balatro 同款）；The Fish/Wheel 的抽牌骰、Bell 的指认骰按关归零；
    # Verdant Leaf 的卖小丑基线（本关卖过 1 张即解除全削）；The Pillar 的
    # 「本 Ante 已打过的牌」只在进新 Ante（blindNo==0）时清空。
    sess["mostPlayed"] = _most_played(sess)
    sess["soldAtBlind"] = int(sess.get("jokersSold") or 0)
    sess["fdSeq"] = 0
    sess["bellSeq"] = 0
    sess["ccFirstPlayed"] = False            # CC2 首手失手：每关重新可用
    if sess["blindNo"] == 0:
        sess["antePlayed"] = []
    # P7-1 杂耍标签：进入下一关时消费，整关有效（handBonus 只活这一关）
    sess["handBonus"] = 0
    tid, _ = _consume_tag_effect(sess, "hand_size")
    if tid:
        sess["handBonus"] = _tag_param(sess, tid, "amount", 3)
    # P10a：Riff-Raff/Cartomancer 在盲注开始造卡；先造卡再算手数/弃牌/手牌，
    # 让随机生成的 Drunkard/Juggler/Troubadour 本关立即生效。
    _blind_start_make(sess, jcfg)
    # P10b：出牌手数 = The Needle 词条值或基础 4 + mod.hands（Troubadour -1）
    sess["hands"] = effective_hands(sess, jcfg)
    sess["discards"] = effective_discards(sess, jcfg)    # The Water 在此清零
    sess["deck"] = _new_deck(sess, bi)     # P7-4：重洗后重新贴上持久化强化
    sess["discardPile"] = []          # P7-3.5：弃牌堆随盲注重置
    sess["reshuffleNo"] = 0
    sess["hand"] = []
    sess["lastHandType"] = ""         # 蓝封只认本关最终牌型
    sess["fdFirstPending"] = True           # B8：The House 只翻本关首手
    _deal(sess, jcfg)
    sess["fdFirstPending"] = False
    _blind_start_apply(sess, jcfg)          # B8：橡果翻洗 / 铃指认（发牌后）
    sess["depth"] = max(sess["depth"], bi)
    sess["phase"] = "blind"


# ---------- 跳过盲注（P7-1：小盲/大盲可跳，换一个标签） ----------

def skip_blind(sess, jcfg, bcfg=None):
    """跳过当前小盲/大盲：不结算、不打牌、不拿过关奖励，抽一个标签并直接
    推进到下一关，是否允许跳过与 can_skip 共用门禁。

    返回 {"tags":[本次获得的标签 id...], "skipped":{ante,blindNo,blindIndex},
          "state": sess}。bcfg 参数保留与 _advance_blind 同签名（当前不用：
    Boss 词条池已在会话 bossDefs 快照里）。"""
    blocked = _skip_block(sess)
    if blocked:
        raise ValueError(blocked)
    tid = _draw_tag(sess, 0)
    if not tid:
        raise ValueError("本局没有可用的标签池")
    skipped = {"ante": sess.get("ante"), "blindNo": sess.get("blindNo"),
               "blindIndex": sess.get("blindIndex")}
    sess["skipCount"] = int(sess.get("skipCount") or 0) + 1   # 速度标签按含本次计
    was_double = bool(sess.get("doubleTag"))
    if was_double:
        sess["doubleTag"] = False
    gained = [gain_tag(sess, tid, 0, jcfg)]
    if was_double:
        extra = _draw_tag(sess, 1)
        if extra:
            gained.append(gain_tag(sess, extra, 1, jcfg))
    # CC2 首跳奖金（旧词条，旧会话快照用；ccSkipPaid 去重；跳关本身没有结算
    # 流程，奖金在此直发，不参与任何利息）
    fsm = cc_one_shot_money_sum(sess, "first_skip_money")
    if fsm and not sess.get("ccSkipPaid"):
        sess["money"] += fsm
        sess["ccSkipPaid"] = True
    # CC3 跳关津贴：每次成功跳关都 +$（skip_money_each）
    sm = max(0, cc_sum(sess, "skip_money_each", "money"))
    if sm:
        sess["money"] += sm
    _advance_blind(sess, jcfg)               # 只推进，不跑 _settle_blind
    return {"tags": gained, "skipped": skipped, "state": sess}
