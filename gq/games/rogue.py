# -*- coding: utf-8 -*-
"""gq.games.rogue -- 「肉鸽牌局」服务端编排（P2，ROGUE-PLAN §3 P2 / §5 契约）

纯函数引擎在 gq.games.rogue_core（P1-1 交付，零 I/O 零路由）；本文件只做
HTTP 编排：会话存取、参数校验、回包形状、终局结算。**不改引擎**。

会话存 data["rogue"]["sessions"]（token → session），session 是 rogue_core
形状（docstring 见 rogue_core 头）+ 四个编排层字段：
  pid        str   通行证 id（开局人；结算发分对象）
  activity   float 最后活动 ts（TTL 回收）
  earned     int   本局累计名义积分（每过一关 +5 / 无尽每层 +10 / 通关三章 +25）
  settled    bool  终局结算已做过（幂等护栏；重启后靠 state.json 里的标记续存）

路由（注册表分发，app.py 仅 REG_ONLY_POSTS 加一行门禁）：
  POST /api/rogue/new {deck?,stake?,challenge?,cc?} → {token, state}
                                                            开新局（deck 缺省 normal，
                                                            stake 缺省 white；cc =
                                                            危机合约选择，见 CC 段）
  POST /api/rogue/decks           → {decks:[...]}           开局页牌组列表（公开只读）
  POST /api/rogue/stakes          → {stakes:[...]}          开局页赌注难度列表（公开只读，S1）
  POST /api/rogue/packs           → {packs:[...]}           补充包一览（公开只读，PC）
  POST /api/rogue/cc              → {debuffs:[...], buffs:[...]}
                                                            危机合约列表（公开只读，CC）
  POST /api/rogue/items           → {items:[...], owned:{id:count}, pts}
                                                            道具商城列表（ITEM，按通行证身份；匿名 403）
  POST /api/rogue/rewards         → {claimed, progress, pts} 首通奖励状态（v4，按通行证身份；匿名 403）
  POST /api/rogue/bossphase       → {state}                  多阶段 Boss 战前放弃分段（v4，需 token+身份）
  POST /api/rogue/items/buy       → {id, owned, pts, count}
                                                            道具购买（扣积分+库存+1 同事务；积分不足/
                                                            未知 id/库存满 400）
  POST /api/rogue/play           → {score, handType, breakdown, state, blindCleared?, over?, gain?}
  POST /api/rogue/discard        → {state}
  POST /api/rogue/skip           → {state, gained?, skipped?}   跳过小盲/大盲换标签（P7-1）
  POST /api/rogue/reroll_boss    → {state, bossReroll}         商店里换下一关 Boss 预告（2026-11-17 收紧：进关后不可换）
  POST /api/rogue/shop           → {state, shop?, gain?, pack?}   action: buy|buy_pack|upgrade|reroll|sell|next(cashout=兼容别名)
  POST /api/rogue/use            → {state, shop?, used|sold, detail}  使用/卖出消耗品（P7-3；sell:true 卖出）
  POST /api/rogue/open_pack      → {state, shop?, picked?, skipped?}  补充包 3 选 1 / 跳过（P7-3/P10a）
  GET  /api/rogue/state?token=   → {state, shop?}          断线恢复；rogue 无轮询，进视图拉一次
  dex  /api/rogue/dex?pass&sig   → {dex, all, me}          收藏图鉴（P6-3，见下「动词注」）

P6 增量（ROGUE-PLAN §3 P6「服务端契约」，2026-11-14）：
  state 三字段——handTypeCounts（本局各牌型已打次数，牌型面板 #N 列）/ 
  curTarget（{handType, rank}：当前盲注 seed 派生的 To Do List / Mail-In
  目标，两个 kind 同一 rand 流派生、与 blindIndex 对齐；不做 target 小丑
  持有判定，恒下发，前端自行决定何时展示）/ deckMx（牌组矩阵 4×13，
  **行=花色 s 0..3、列=点数 r-2 0..12（2→0 … A=14→12）**，只聚合 session.deck
  即「牌堆还没摸到的牌」——手牌 UI 本来可见，B 档高亮（同花→行/顺子→列/
  对子→列）按此口径联动；每关 cashout 重洗后自然刷新）。
  jokers 展开加 eff：该卡 data/rogue_jokers.json 结构化条目原样（去掉
  id/sticker/cost/name/desc/note 元字段，trigger/cond/ops/growth/... 全带），
  供 JS 选牌预览（P6-1）机器读取；desc 是给人看的。shop 商品展开同样补
  eff（加法不破 B.1 冻结形状，前端不读即忽略）。
  收藏图鉴 dex：data["rogue"]["dex"] = {pid: [jokerId,...]}（买过即解锁）。
  shop buy 成功即在 LOCK 内并集去重写入 + save_state。dex 路由验签返回
  {dex:[该 pid 的 id 列表], all:[全部 {id,sticker,name,desc}]（前端自己按
  dex 点亮）, me:{bestDepth: st.rogue_best_depth||0}}。

P7-2 增量（Boss 词条，2026-11-14）：
  开局 new_session(bcfg=_BCFG) 把 data/rogue_bosses.json 整包传给引擎（引擎
  快照 {name,effect,param} 进会话）；每 ante 的 Boss 关（blindNo==2）由
  seed+blindIndex 派生抽 1 个词条，同一词条不重复出现直到池内其他词条都出过
  （Balatro exhaustion，session.bossSeen）。state 三字段——boss（{id,name,
  desc,effect,param}，effect+param 给前端预览机器读，非 Boss 关 None）/
  blindTypes（本关已打牌型，The Eye / The Mouth 前端判定用）/ canSkip（跳过
  可用性，Boss 关恒 false）。play/discard 的词条拒绝（The Eye / The Mouth /
  The Psychic）raise ValueError → 400 error 文案自带词条名（引擎 _boss_msg），
  前端 rgMsg 原样显示。

P7-1 增量（跳关 + 标签，2026-11-14）：
  开局 new_session(tcfg=_TCFG) 把 data/rogue_tags.json 整包传给引擎（标签池
  {name,desc,effect,param} 开局定格进 session.tagDefs）。POST /api/rogue/skip
  {token} → 跳过当前小盲/大盲（Boss 不可跳、本关出/弃过牌不可跳，门禁在引擎
  rogue_core.can_skip/skip_blind），抽 1 个标签（seed 派生，双倍标签额外
  再抽 1 个）并直接推进盲注；**不结算、不拿过关奖励、不加 earned**。回包
  {state, gained:[标签...], skipped:{ante,blindNo,blindIndex}}。
  state 补 tags（持有中，[{id,name,desc,effect,icon}]——id/name/desc 是契约
  字段，effect/icon 供前端图标与提示机器读）与 skipCount；canSkip 改为
  「phase=='blind' 且 blindNo<2 且本关未出/弃过牌」。shop 对象补 free（优惠券
  生效，本店小丑免费）——商品 cost 已按 0 下发。
  旧会话（无 tagDefs）第一次 skip 时用 _TCFG 补快照，断线旧局也能跳。

P7-3 增量（消耗品 ×2 槽 + 星球/塔罗 + 补充包，2026-11-14）：
  开局 new_session(ccfg=_CCFG) 把 data/rogue_consumables.json 整包定格进会话
  cdefs；商店货架改成 2 小丑 + 1 消耗品（$3）+ 1 补充包（$4，3 选 1），
  **已拥有小丑从小丑池移除**（用户实报修复，Balatro 原版口径；重掷同样过滤）。
  POST /api/rogue/use {token,uid,cards?}：星球立即升级 handLevels；钱类塔罗随时
  可用；目标类塔罗（改花色/升点/销毁）仅 blind 阶段、cards=手牌下标（≤max，
  服务端校验）；愚者复制 lastConsumable。**2026-11-15 用户问「塔罗能卖么」：
  同一路由 {token,uid,sell:true} 卖出（盲注/商店随时可卖，塔罗/星球 $1、幻灵 $2），
  只腾槽换钱、不触发效果、不记使用计数**。POST /api/rogue/open_pack {token,arg}
  从已购补充包 3 张里选 1（其余弃掉）。state 补 consumables（槽内展开
  {uid,id,name,desc,kind,icon,effect,param}）与 handLevelNums（星球逐型步长不同，
  等级号不能由 chips 反推）；shop 补 consumables / pack / pendingPack（断线恢复
  后前端据此重开 3 选 1）。买补充包回包带 pack:[3 张展开消耗品]；待选期间
  next/cashout 拒绝离店。

P7-4 增量（牌面增强 / 版本 / 蜡封，2026-11-14）：
  开局 new_session(ecfg=_ECFG) 把 data/rogue_enhancements.json 整包定格进会话
  edefs（8 增强 / 4 版本 / 4 蜡封，effect+param 数据驱动）；牌结构扩为
  {cid,r,s,enh?,seal?,ed?}，cardMods 按稳定 cid 保存改点/改色/强化与单张销毁
  （基础牌 cid=原始 r:s，隐生副本 cid=x:N；旧共享强化/removed_n 载入时迁移）。商店小丑按 shopEds 带版本（Foil/
  Holo/Poly 各 1.5%、Negative 0.5%，rate 在 JSON 可调），负片不占槽（有效槽位
  = 5+负片数，state.jokerCap）。塔罗补 13 张（魔术师/女皇/教皇/恋人/战车/
  正义/恶魔/塔/命运之轮 + 护符/既视感/出神/灵媒），effect 走 apply_enh /
  apply_seal / wheel_edition；补充包池自动纳入。state 增量：jokerCap /
  deckTotal / edefs，jokers 展开带 ed，hand 原样带 enh/seal/ed（前端角标）。

P7-5 增量（幻灵 4 张 + 补充包三类型，2026-11-15）：
  data/rogue_consumables.json 增 spectrals 段（Immolate 献祭 / Sigil 印记 /
  Cryptid 隐生 / Black Hole 黑洞，kind='spectral'），consumable_defs 快照一并
  纳入 cdefs；effect 词表扩 destroy_random / suit_random / copy_card /
  hand_level_all。商店 $3 单张货架只出星球/塔罗；$4 补充包改为三类型随机
  （奥术包=塔罗 / 天界包=星球 / 幻灵包=幻灵，seed+shopNo 派生，3 选 1），
  **幻灵只从幻灵包出**。shop 下发 pack.{kind,name,key} 与 pendingPackKind/
  pendingPackName；state.deckTotal 允许 >52（隐生副本跨关并回牌组）。

P7-6 增量（抽卡联动，2026-11-15；用户拍板 X=40 / 池=已拥有 / 无放回）：
  **进场门槛**：/api/rogue/new 先读通行证档案 passes[pid].owned（gacha 的
  拥有贴纸集合），不足 ROGUE_MIN_OWNED=40 张回 403「肉鸽牌局需要至少 40 张
  表情包，你已有 N 张，还差 M 张——去图鉴抽卡」。环境变量 GQ_ROGUE_GATE=0
  可关门槛（仅测试/开发用，生产默认开）。门槛判定在 rogue_new 里，app.py 的
  匿名门禁不变。
  **局内池 = 已拥有贴纸 ∩ 51 张 joker 映射**：按 data/rogue_jokers.json 每张
  小丑的 sticker 字段与 owned 求交，开局算好后 new_session(pool=…) 定格进
  session.jokerPool；_shop_pair 只从池内取（未拥有的贴纸对应小丑本局不出现）。
  补充包/消耗品不受此限（只限小丑货架）。
  **无放回**：session.jokerSeen 记录本局商店上架过的小丑（买没买、含重掷都
  算；卖出不回收），_shop_pair 先取池内未见且未持有的；池耗尽回退「池内未
  持有」允许重复（避免空货架）。state 补 poolLeft（池内未见且未持有数）；
  开局页 rgPaintHome 从 dex 回包的 me.owned/need/gate 显示拥有数/门槛提示
  （选轻量扩展 dex 回包，不新增接口）。

P8 增量（2026-11-15；8 张新卡 + 3 个反制 Boss + 乘区成长引擎）：
  data/rogue_jokers.json 追加 Bootstraps/Flash Card/Glass Joker/Campfire/
  Four Fingers/The Tribe/Baron/Mime（sticker 51/52/55/60/61/65/53/74，全部
  up2 未用 SSR）。引擎新增 xgrowth（乘区基点数成长）/ four_fingers /
  retrigger_held / scaler.key='rerolls'；xmult 按基点归类——pct%100==0
  的整数倍率进 st["mult"]，×1.5/×1.25 类分数级乘区累积 st["score_bp"]
  （初始 10000，最终 chips×mult×bp//10000 一次取整）；
  会话累计 rerolls / glassBroken / jokersSold 随 public_state 下发（预览同
  口径）。data/rogue_bosses.json 追加 The Goad / The Head / The Plant
  （debuff_suit/debuff_face；Plant param.min_ante=4），削弱牌不计值不触发
  但仍参与牌型判定。

P9 增量（2026-11-15；卡池3 新卡 9 张）：
  data/rogue_jokers.json 追加 Matador/Erosion/Lucky Cat/Stuntman/Flower Pot/
  Cloud 9/Merry Andy/Smeared Joker/Shortcut（sticker 92/96/87/82/79/81/85/
  83/95，全部卡池3 新贴纸）。引擎新增 cond boss_blind / four_suits、
  scaler.key='cards_removed'、xgrowth.on='lucky_triggers'、round_end 的
  per='nines'，小丑 flag smeared / shortcut，mod 支持负值（hand_size -1/-2）；
  会话累计 luckyTriggers 与已销毁牌数 cardsRemoved 随 public_state 下发
  （预览同口径）。

  动词注（契约偏离，已自定口径）：ROGUE-PLAN P6-3 写的是 GET /api/rogue/dex，
  但 app.py 的 do_GET 只把 /api/{game}/state 分发给 state_fn，其余 GET
  /api/* 一律 404（app.py:959）——红线不许改 app.py，所以 dex 注册成注册表
  action（POST /api/rogue/dex 即通），handler 同时接受 query 与 body 两种
  pass/sig 传法：将来 app.py 若把 GET 分发补上，直接调 routes["dex"] 零改动
  兼容；前端现状用 apiPost('{pass,sig}') 即可。

D1 牌组选择（2026-11-15 用户拍板六套）：
  data/rogue_decks.json 的 decks[]（普通/红/黄/蓝/黑/彩绘）；`POST
  /api/rogue/new {deck}` 选定后由引擎 new_session(dcfg=..., deck=id) 定格
  deckId/deckDef，param 只认 hands/discards/hand_size/joker_slots/money_start。
  `POST /api/rogue/decks` 回列表给开局页（公开只读）；state 补 deck 对象。
  未知 id 400；缺省/旧会话 = 普通牌组（所有 deck_param=0）。

V1 Voucher 信物（2026-11-16，Balatro 32 张全表数据驱动）：
  data/rogue_vouchers.json 的 vouchers[]（16 对基础+升级，全 $10——Balatro
  1.0.0h 口径）。开局 new_session(vcfg=_VCFG) 整包定格进会话 vdefs；商店每家
  店固定 1 个 Voucher 位（seed+vouchNo 派生，付费重掷不换；升级版要求基础版
  已持有才上架；引擎词表外的 effect 不上架）。**购买复用 POST /api/rogue/shop
  {action:"buy", arg:<voucherId>，无新路由**：扣钱（含清仓/清算折扣）进
  session.vouchers，买了本局永久生效（无槽位、不可卖、持有即出池）。
  state 增量：vouchers（已持有展开 [{id,name,desc,effect,param,cost,tier]}）+
  consCap（消耗品槽容量，水晶球扩容后前端显示 N/3）；shop 增量：voucher
  （在售信物 {id,name,desc,effect,param,cost,tier}）+ rerollBase（重掷起价，
  Reroll 家族降过之后）+ 全场商品价格已按折扣折算（服务端算好，前端不复算）；
  jokers 展开的 sellV 同步吃 Liquidation 折扣。旧会话载入时补 vdefs 快照
  （_sessions），下次进店即有 Voucher 位，已持有为空。

S1 Stake 赌注难度（2026-11-17，Balatro 8 档全表数据驱动）：
  data/rogue_stakes.json 的 stakes[]（White/Red/Green/Black/Blue/Purple/Orange/
  Gold，累积式——选第 N 档 = num≤N 的全部修饰符生效；数值照 balatrowiki.org
  原表，乘比分数详见数据文件 meta）。开局 POST /api/rogue/new {deck, stake}：
  stake 未知 id 400、缺省 white；new_session(scfg=_SCFG, stake=…) 定格
  stakeDefs/stakeId 进会话，本局不可换。POST /api/rogue/stakes（公开只读，
  同 decks 口径）给开局页八宫格。state 增量：stake（当前档展开
  {id,num,name,desc,effect,param,color}，旧会话兜底白色）；jokers 展开增量
  stk（贴纸 eternal/perishable/rental）与 pr（易逝倒计时）。商店增量：货架
  小丑卡带 stk，租借贴纸买入价钉 $1（服务端算好）；引擎挂点全文见
  rogue_core「Stake 赌注难度」段。旧会话不补快照——stake_info/阶梯全部
  兜底白色档，零漂移。

PC 补充包完整化（2026-11-17，Balatro 15 包全表数据驱动；ROGUE-PLAN §8.1 缺口 #4）：
  data/rogue_packs.json 的 packs[]（Arcana/Celestial/Standard/Buffoon/Spectral ×
  Normal/Jumbo/Mega，cost $4/$6/$8、内容张数与货架权重照 balatrowiki.org 原表
  ×100 整数化；Mega 选 2）。开局 new_session(pcfg=_PCFG) 整包定格进会话 pdefs。
  商店货架 2 个补充包位（引擎 pack_slots_of = 2 + Voucher pack_slots 引擎位），
  各位独立抽包（weight × kind_weight 加权；每局第一家商店包位 0 必出小丑包，
  wiki first-pack 规则）；**重掷不刷新补充包**（Balatro 同款，既有口径不变）。
  购买复用 POST /api/rogue/shop {action:"buy_pack", arg:<包位下标>}，回包 pack =
  内容条目展开列表 + packChoose；开包 POST /api/rogue/open_pack {token, arg}，
  arg = 单下标（选 1，旧口径）或下标数组（Mega 选 2，去重 ≤choose）或 skip:true。
  内容落位按 kind：塔罗/星球/幻灵进消耗品槽、小丑直接进小丑槽（走本局池、排除
  已持有）、扑克牌经 extraCards 加入本局牌组（下一关洗入，与隐生副本同一管线）。
  拿的张数 < choose 也计一次 packsSkipped（wiki Red Card 口径）。
  新路由 POST /api/rogue/packs（公开只读，同 decks/stakes 口径）。
  兼容：旧会话载入时 _migrate_packs 补 pdefs 快照并把 shopPackKind/shopPack
  迁移成 shopPacks 单包位（正在逛的店不重生成）；pendingPack 纯 cid 列表规范
  化成条目 dict；引擎读取全部容忍旧形状。shop 对象增量：packs 数组（2 包位）
  + pendingPackChoose；pack 保留为第一个在售包位的旧形状镜像。

C1 挑战牌组（2026-11-17，Balatro 20 挑战框架落地；ROGUE-PLAN §8.2 第二梯队）：
  data/rogue_challenges.json 的 challenges[]（本批 4 个样例：cruelty /
  five_card_draw / blast_off 照 wiki 表可表达部分 + long_night 本站样例演示
  force_boss/no_skip/ban_hand_types/depth 目标）。开局 POST /api/rogue/new
  {deck, stake, challenge}：challenge 未知 id 400、缺省 = 普通开局；挑战定义里
  的 deck/stake 覆盖玩家选择（数据指定才覆盖），new_session(chcfg=_CHCFG,
  challenge=…) 定格 chDefs/challengeId 并注入起始构筑（信物→小丑→消耗品，
  全部按既有槽容量口径校验）。规则修饰词表与挂点全文见 rogue_core
  「Challenge 挑战牌组」段；state 增量：challenge（当前挑战快照，无 = None）
  + chWon（目标达成，纯派生不写会话）。新路由 POST /api/rogue/challenges
  （公开只读，同 decks/stakes/packs 口径）。旧会话零迁移：无 chDefs/
  challengeId 字段 = 全部挑战挂点原样、state.challenge = None。

S2 幻灵全量（2026-11-17；Balatro 18 张 + 本站静音键 = 19 行）：
  data/rogue_consumables.json 的 spectrals[] 补齐 Familiar / Grim / Incantation /
  Talisman / Aura / Wraith / Ouija / Ectoplasm / Ankh / Deja Vu / Hex / Trance /
  Medium / The Soul（Talisman/Deja Vu/Trance/Medium 因塔罗表已有同名本地卡，
  幻灵版用 sp_ 前缀 id）。新 effect 词表（全部服务端权威，见 rogue_core
  「消耗品」段）：random_enhanced / apply_edition / rank_random / joker_negative /
  copy_joker_wipe / joker_edition_wipe / create_joker。Spectral 包内容按
  weight 加权（The Soul / Black Hole 0.3%，其余等权）；The Soul 以
  requires.joker_rarity=legendary 休眠（当前无传奇小丑池，补卡自动点亮）。
  state 无需新增字段（手牌上限修正走引擎 effective_hand_size，卖价走卖价公式）。

C2 挑战 20 全量（2026-11-17；wiki 20 + 本站 long_night = 21 行）：
  data/rogue_challenges.json 补齐 Balatro 全 20 个挑战；C2 新增数据驱动规则键
  （no_hand_money / no_shop_jokers / all_jokers_eternal / debuff_played /
  chips_cap_money / card_enh / card_seal / card_enh_face / hand_size_base /
  hand_size_money_* / discard_cost / price_step / face_down_chance /
  joker_lock_ante / ban_bosses / ban_tags / ban_packs / ban_consumables）全部在
  rogue_core 「Challenge 挑战牌组」段归一化并有挂点。依赖未实现小丑/机制的
  挑战保留在表内，缺项写 note（不写坏引用）；补卡后只改 JSON。

CC 危机合约（2026-11-17，用户拍板设计落地；ROGUE-PLAN §8.2.2）：
  data/rogue_cc.json 的 debuffs[]（11 条）+ buffs[]（9 条）数据驱动（点数经济与
  冲突规则见文件 meta；引擎只认 kind/effect/param，词表全文见 rogue_core
  「危机合约 CC」段）。开局 POST /api/rogue/new {cc:{debuffs,buffs,specialty}}：
  组合合法性由引擎 cc_check 统一 400（未知 id / 超 3 debuff 超 2 buff / 点数透支 /
  同轴反向 / 同类重复 / requires_buff 依赖（偏科税 → 专精）/ 专精
  牌型不在基础 8 型 / start_joker 无空槽 / 挑战局禁选）；new_session(kcfg=_KCFG,
  cc=…) 定格 ccDefs/ccDebuffs/ccBuffs/ccRisk/ccSpecialty 进会话，本局不可换。
  风险等级 risk = sum(debuff.points) =「合约 Lv.X」。剩余合约点不返还、不换钱，
  state.cc.left 只做展示。新路由 POST /api/rogue/cc（公开只读，同 decks/stakes
  口径）。state 增量：cc（{risk,debuffs,buffs,specialty,left}，没打合约/旧会话
  = None）——局内左栏「合约 Lv.X」徽章与终局行「危机合约」读它。终局战报与
  log_play extra 带合约标记（cc_risk/cc_specialty）。旧会话零迁移：无 cc* 字段
  = 全部合约挂点原样、state.cc = None。

IT 道具系统（2026-11-18，ROGUE-PLAN §8.2.1 首批 5 条落地）：
  data/rogue_items.json 的 items[]（5 条：回收购物袋/备用计划/免费重掷券/
  路人小丑/手牌夹）数据驱动；引擎只认 effect/param，词表全文见 rogue_core
  「道具 ITEM」段（mod/sell_bonus/reroll_free/start_joker；与 CC 的免费重掷
  各自独立计数，不共享运行时状态）。账号库存 passes[pid]["rogue_items"] =
  {item_id: count}，每种上限 ITEM_CAP=9（meta.cap）；不可交易不可赠送。
  **POST /api/rogue/items**（按通行证身份，匿名 403）：商城列表 {items, owned,
  pts}；**POST /api/rogue/items/buy {id}**：扣积分（现有积分账本语义，pts 直接
  扣 + economyLedger 'rogue_items' Recovered）+ 库存 +1，同一 LOCK+save_state
  事务；积分不足 / 未知 id / 库存满 400。开局 POST /api/rogue/new {item:<id>}：
  单次最多携带 1 个，未知 id / 挑战局带道具 / 库存 0 一律 400；开局成功时库存
  -1（同一事务）并把效果定格进会话（new_session icfg=_ICFG, item=…）。
  state 增量：item（携带道具展开，没带/旧会话 = None）、drop（终局掉落展开，
  没掉 = None）。掉落：终局结算 _settle_over 服务端在本局 seed 上派生判定——
  打穿主局（cleared3）35% / 普通打完一局（手牌耗尽自然终局）15%；认输
  （conceded=True）与弃局（TTL 不结算）不掉；掉落写库存（满则跳过）+ 战报
  带「掉落：xxx」+ log_play extra 增 item/drop。旧会话零迁移：无 itemId 字段
  = 全部道具挂点原样、state.item/state.drop = None。

RW 难度奖励层（2026-11-18，ROGUE-PLAN §8.2.5）：赌注/挑战/危机合约的首通积分、
  成就与掉落稀有度权重的统一一层。首通口径（全部只在自然终局即非认输时结算；
  弃局不结算天然不发）：
    赌注     打穿主局（cleared3）且 stake num ≥ 1：红 +20 / 绿 +50 / 黑 +70 /
             蓝 +90 / 紫 +120 / 橙 +160 / 金 +220（白色不发）；key `stake:<num>`
    挑战     目标达成（chWon）：按 data/rogue_challenges.json 每行 reward_pts
             发放（60/100/150 三档）；key `challenge:<id>`
    危机合约 ccRisk ≥ 1 且 depth ≥ 4：Lv1 +20 / Lv2 +40 / Lv3 +80 / Lv4 +120 /
             Lv5+ 统一 +200 记 `cc:5`；key `cc:<risk>`
  首通 = 一次性积分，**不进收益曲线**（同「迎新 +180」一次性口径；R1 匿名不发
  由 registered_pass 兜住）；账本 passes[pid]["rogue_rewards"] = {key:1}，发放与
  记 key 同一事务；重复通关只展示不发（state.rewards 该行 first=false）。
  掉落稀有度：掉率不变（15%/35%、认输不掉），uncommon 占比 = 25% + difficulty
  × 8%（封顶 65%）；difficulty = stake_num + cc_risk（挑战局按 reward_pts 档位
  60→1/100→2/150→3）。统计/成就 st 键：rogue_stake_clear（打穿主局的最高赌注
  num）/ rogue_challenge_done(_n)（已完成挑战去重）/ rogue_cc_risk_best（自然
  终局最高风险）/ rogue_max_hand_pure（纯净局最高一手，为 1e14 系成就预留的
  「可排除非纯净局」口径——当前成就判定不变）。state 增量：rewards
  （[{key,pts,first}]，空 = 没达成）、pure（纯净局：白赌注+无挑战+无合约+无
  道具）。战报：高难局带「高难局[赌注X·挑战·名·道具]」标记 +「首通+N /
  首通已领」，纯净局不带标记；log_play extra 增 stake/challenge/pure。

v4 奖励/成就批（2026-11-18，ROGUE-CC-V4 §2/§5/§6/§9/§11）：在 RW 首通层之上
并行四类「直接发」（全部只认自然终局，认输/弃局一律不发不写 st；不走 earned
曲线，与首通同一发放入口）：
  bounty   高难重复津贴（每次达标局都发、不去重）：金赌注 +150 / 金·彩虹挑战
           +200·+400 / 合约 Lv6+ +20×风险；key 带 bounty: 前缀只进战报行不进
           rogue_rewards（可重复）
  mastery  牌组精通：打穿主局按开局牌组 +30，key `deck:<deckId>` 记
           rogue_rewards（16 套各一次）
  pure     纯净局：白赌注+无挑战+无合约+无道具首次打穿主局 +100，key `pure`
  phase    多阶段 Boss 迎战：引擎 phaseClears 计数 ×30 直接发，不记 key
  合计走新账本分类 economy_record(data,"rogue_bounty",Issued=...) 与首通
  （rogue_rewards）分开对账；state.rewards 行补 kind（first/bounty/mastery/
  pure/phase）透传给终局屏分流。深度里程碑保底道具：depth ≥8/12/16 首次各
  掉 1 个（key `drop:<n>` 记 rogue_rewards 防反复；每局限 1 个，普通随机掉落
  已出则本局不再保底；到达即领，无论是否拿到道具都记 key）。
  五档成就 st 埋点（自然终局才写）：rogue_chal_tier_n（{bronze,silver,gold:
  档内完成数，tier 读 chDefs 快照、缺失按 normal，不写死映射}）/
  rogue_challenge_all / rogue_crown_stake_cc（金赌注+Lv5 合约同局打穿）/
  rogue_deck_clear(_n) / rogue_pure_clear；判定在 gq/points.py（rg_chal_*、
  rg_stake_crown、rg_deck_all、rg_pure、rg_endless5 重标 depth 27 等五档全表）。
  首通状态 API：POST /api/rogue/rewards（claimed 原样展开 + progress 首通池
  7 赌注+非金彩虹挑战+cc:1..5 统计 + pts）；/api/rogue/challenges 行加
  tier/first_pts/repeat_pts；/api/rogue/stakes 行加 first_pts/repeat_pts；
  POST /api/rogue/bossphase（引擎 boss_phase_skip 包进现有锁/save 流程）。
  state 增量：bossPhases/bossPhase/bossPhaseLeft/bossPhaseSkipped（引擎写会话，
  旧会话/普通 Boss 兜底 0/False 零漂移）。

B8 Boss / Ante 终局结构（2026-11-17，ROGUE-PLAN §8.1 缺口 #5 落地）：
  data/rogue_bosses.json 扩到 Balatro 全量 28 个（23 普通 + 5 终局 showdown）；
  主局结构改 Balatro 口径——Ante 1~8（每章 3 关），Ante 8 的 Boss 关打终局
  Boss，无尽层 Ante 9 起、之后每 8 个 Ante（16/24/32…）再出终局 Boss；普通与
  终局词条分池抽取（引擎 _pick_boss 按当前 Ante 的池位过滤 + exhaustion 独立）。
  新增机制位（全部数据驱动，effect 词表见 rogue_core「Boss 词条」段）：
  hook（每手随机弃 2）/ ox（最常打牌型清钱包）/ facedown 家族（House/Wheel/
  Fish/Mark，面朝下只藏牌面照样能出）/ pillar（本 Ante 打过的牌全削）/
  serpent（出牌/弃牌后恒抽 3）/ acorn（小丑翻面洗牌）/ leaf（全牌削弱直到
  卖 1 张小丑）/ crimson（每手禁用 1 个随机小丑）/ bell（强制选中 1 张手牌）。
  终局奖励 $8 走数据 param.reward（blind_reward_of，Stake/挑战覆盖在其后）。
  state 增量：boss/bossNext 的 showdown 标记（终局徽章）；hand 的 fd 卡只发
  {fd:true}（隐藏牌面）、jokers 的 fd 槽只发 {uid,fd}（卖/移动按 uid，效果
  照常在服务端触发）；bell 标记随手牌原样下发（前端锁定选中）。
  兼容：旧会话载入时 migrate_boss_ante —— bossDefs 快照缺终局标记 → 用现行
  文件重定格（同 vdefs 兜底口径）；bossNext 撞上新终局位 → 清空重抽；ante/
  blindIndex/盲注公式自洽（(bi-1)//3+1 不变），无字段迁移；旧会话 cleared3
  与三章通关奖励的历史入账保持不变，新局在 Ante 8 Boss 击破时记主局通关。

gain 口径（附录 B.7.3 可选字段，toastGrant 用）：
  play blindCleared → gain = 5 / 无尽 10（本关名义入账，与终局一次性结算分开记）
  shop cashout（ante3 Boss 清 → 进无尽层那一刻）→ gain = 25（通关三章一次性）
  play over（终局）→ gain = grant_solo 实际到账（过曲线 + R2 系数后的真数）

结算（§0 积分口径拍板）：**终局一次性 grant_solo**（名义 = earned 累计，走
单人曲线与 R2 系数）+ st_max rogue_best_depth + check_ach + add_report（终局
一条）+ log_play（终局一条，score=depth）。中途弃局不结算——会话靠 TTL 3h
自然回收（与 gomokuai 同口径），未入账的 earned 随会话消失，这是有意的：
rogue 局可断线恢复（B.7.1），没有「离开即结算」的锚点。
"""
import copy
import hashlib
import json
import os
import time
import uuid
from urllib.parse import parse_qs, urlparse

from gq.auth import SECRET, pass_id
from gq.economy import record as economy_record
from gq.playlog import log_play
from gq.points import (add_report, check_ach, grant_solo, pass_display,
                       pass_record, st_max)
from gq.registry import register
from gq.store import LOCK, ROOT, load_state, registered_pass, save_state
from gq.games import rogue_core

ROGUE_TTL = 3 * 3600     # 会话回收（照 gomokuai：turn-based 可续局）
MAX_SESSIONS = 64        # 单人局没有房号竞争，纯防内存堆积（gomokuai 同款）

BLIND_NAMES = ("小盲注", "大盲注", "Boss 盲注")
# 积分口径（ROGUE-PLAN §0 冻结，2026-11-13 用户选默认档；数值是拍板常量）
# B8： PTS_CLEAR_CH3 的语义从「通关三章」变为「打穿主局（Ante 8 Boss）」——
# 触发点由 endless 标志的翻转自然迁移（Ante 8 → 9 进店那次 cashout），常量名
# 与旧会话历史入账保持不变。
PTS_PER_BLIND = 5        # 每过一关
PTS_CLEAR_CH3 = 25       # 打穿主局一次性（B8：原「通关三章」口径顺延）
PTS_ENDLESS_BLIND = 10   # 无尽层每层
# P7-6 进场门槛（用户拍板 X=40，可调）：拥有表情包 <40 不开局。
ROGUE_MIN_OWNED = 40


def _gate_enabled():
    """门槛开关：GQ_ROGUE_GATE=0 关闭（仅测试/开发；生产默认开）。
    读环境变量发生在请求时，测试可在进程内切换、不必重启。"""
    return os.environ.get("GQ_ROGUE_GATE", "1") != "0"


def _owned_stickers(data, pid):
    """该通行证拥有的表情包 id 集合（gacha 的 passes[pid].owned，字符串去重）。"""
    rec = (data.get("passes") or {}).get(pid) or {}
    return sorted({str(x) for x in (rec.get("owned") or [])})


def _joker_pool_for(owned):
    """拥有贴纸 ∩ 51 张 joker 映射（data/rogue_jokers.json 的 sticker 字段）。"""
    ids = {str(x) for x in (owned or [])}
    return sorted(jid for jid, jd in _JCFG.items()
                  if str(jd.get("sticker") or "") in ids)


def _gate_error(owned_n):
    """门槛拒绝文案（用户拍板口径，含「还差 N 张」引导去图鉴抽卡）。"""
    gap = max(0, ROGUE_MIN_OWNED - owned_n)
    return ("肉鸽牌局需要至少 %d 张表情包，你已有 %d 张，还差 %d 张——去图鉴抽卡"
            % (ROGUE_MIN_OWNED, owned_n, gap))


def _load_jcfg():
    """读 data/rogue_jokers.json（{meta, jokers:[...]}）→ {id: def}。
    import 期读一次（改词库须重启，同 store 的 data 缓存惯例）；坏文件回落空表，
    引擎 jcfg.get 全部兜底，游戏可开只是商店空转。"""
    path = os.path.join(ROOT, "data", "rogue_jokers.json")
    try:
        with open(path, encoding="utf-8") as f:
            raw = json.load(f)
        rows = raw["jokers"] if isinstance(raw, dict) and "jokers" in raw else raw
        return {r["id"]: r for r in rows if isinstance(r, dict) and r.get("id")}
    except (ValueError, OSError, KeyError):
        return {}


_JCFG = _load_jcfg()


def _load_jmeta():
    """读 data/rogue_jokers.json 的 meta（J1 稀有度权重等）；坏文件回落 {}。"""
    path = os.path.join(ROOT, "data", "rogue_jokers.json")
    try:
        with open(path, encoding="utf-8") as f:
            raw = json.load(f)
        meta = raw.get("meta") if isinstance(raw, dict) else None
        return meta if isinstance(meta, dict) else {}
    except (ValueError, OSError, KeyError):
        return {}


_JCFG_META = _load_jmeta()


def _load_bcfg():
    """读 data/rogue_bosses.json（P7-2 Boss 词条，{meta, bosses:[...]}）→ {id: def}。
    与 _load_jcfg 同纪律：import 期读一次，坏文件回落空表（引擎无池 = 无 Boss，
    游戏可玩只是 Boss 关没有词条压制）。"""
    path = os.path.join(ROOT, "data", "rogue_bosses.json")
    try:
        with open(path, encoding="utf-8") as f:
            raw = json.load(f)
        rows = raw["bosses"] if isinstance(raw, dict) and "bosses" in raw else raw
        return {r["id"]: r for r in rows if isinstance(r, dict) and r.get("id")}
    except (ValueError, OSError, KeyError):
        return {}


_BCFG = _load_bcfg()


def _load_tcfg():
    """读 data/rogue_tags.json（P7-1，{meta, tags:[...]}）→ {id: def}。
    与 _load_jcfg/_load_bcfg 同纪律：import 期读一次，坏文件回落空表
    （引擎池空 = 跳过明确报错，其余玩法不受影响）。"""
    path = os.path.join(ROOT, "data", "rogue_tags.json")
    try:
        with open(path, encoding="utf-8") as f:
            raw = json.load(f)
        rows = raw["tags"] if isinstance(raw, dict) and "tags" in raw else raw
        return {r["id"]: r for r in rows if isinstance(r, dict) and r.get("id")}
    except (ValueError, OSError, KeyError):
        return {}


_TCFG = _load_tcfg()


def _load_ccfg():
    """读 data/rogue_consumables.json（P7-3/P7-5，{meta, planets:[...],
    tarots:[...], spectrals:[...]}）→ {id: def}。与 _load_jcfg/_load_bcfg/
    _load_tcfg 同纪律：import 期读一次，坏文件回落空表（引擎池空 = 商店不卖
    消耗品，其余玩法不受影响）。"""
    path = os.path.join(ROOT, "data", "rogue_consumables.json")
    try:
        with open(path, encoding="utf-8") as f:
            raw = json.load(f)
        rows = []
        if isinstance(raw, dict):
            rows = (list(raw.get("planets") or []) + list(raw.get("tarots") or [])
                    + list(raw.get("spectrals") or []))
        elif isinstance(raw, list):
            rows = raw
        return {r["id"]: r for r in rows if isinstance(r, dict) and r.get("id")}
    except (ValueError, OSError, KeyError):
        return {}


_CCFG = _load_ccfg()


def _load_ecfg():
    """读 data/rogue_enhancements.json（P7-4，{meta, enhancements, editions, seals}）
    → 原始整包（引擎 enhancement_defs 负责归一/兜底）。与 _load_jcfg 同纪律：
    import 期读一次，坏文件回落 None（引擎用内建 ENH_DEFAULTS，游戏可玩）。"""
    path = os.path.join(ROOT, "data", "rogue_enhancements.json")
    try:
        with open(path, encoding="utf-8") as f:
            raw = json.load(f)
        return raw if isinstance(raw, dict) else None
    except (ValueError, OSError):
        return None


_ECFG = _load_ecfg()


def _load_dcfg():
    """读 data/rogue_decks.json（D1，{meta, decks:[...]}）→ {id: def}。
    与 _load_jcfg/_load_bcfg 同纪律：import 期读一次，坏文件回落空表
    （空表 = 只有普通牌组，游戏仍可开）。"""
    path = os.path.join(ROOT, "data", "rogue_decks.json")
    try:
        with open(path, encoding="utf-8") as f:
            raw = json.load(f)
        rows = raw["decks"] if isinstance(raw, dict) and "decks" in raw else raw
        return {r["id"]: r for r in rows if isinstance(r, dict) and r.get("id")}
    except (ValueError, OSError, KeyError):
        return {}


_DCFG = _load_dcfg()


def _load_vcfg():
    """读 data/rogue_vouchers.json（Voucher 信物，{meta, vouchers:[...]}）
    → {id: def}。与 _load_jcfg/_load_tcfg 同纪律：import 期读一次，坏文件回落
    空表（池空 = 商店无 Voucher 位，其余玩法不受影响）。"""
    path = os.path.join(ROOT, "data", "rogue_vouchers.json")
    try:
        with open(path, encoding="utf-8") as f:
            raw = json.load(f)
        rows = raw["vouchers"] if isinstance(raw, dict) and "vouchers" in raw else raw
        return {r["id"]: r for r in rows if isinstance(r, dict) and r.get("id")}
    except (ValueError, OSError, KeyError):
        return {}


_VCFG = _load_vcfg()


def _load_scfg():
    """读 data/rogue_stakes.json（S1 赌注难度，{meta, stakes:[...]}）→ {id: def}。
    与 _load_jcfg/_load_dcfg 同纪律：import 期读一次，坏文件回落空表
    （空表 = 全部白色档，游戏可玩只是没有难度选项）。"""
    path = os.path.join(ROOT, "data", "rogue_stakes.json")
    try:
        with open(path, encoding="utf-8") as f:
            raw = json.load(f)
        rows = raw["stakes"] if isinstance(raw, dict) and "stakes" in raw else raw
        return {r["id"]: r for r in rows if isinstance(r, dict) and r.get("id")}
    except (ValueError, OSError, KeyError):
        return {}


_SCFG = _load_scfg()


def _load_pcfg():
    """读 data/rogue_packs.json（PC 补充包，{meta, packs:[...]}）→ {id: def}。
    与 _load_jcfg/_load_vcfg 同纪律：import 期读一次，坏文件回落空表
    （空表 = 引擎内建三包兜底，均匀三选一零漂移）。"""
    path = os.path.join(ROOT, "data", "rogue_packs.json")
    try:
        with open(path, encoding="utf-8") as f:
            raw = json.load(f)
        rows = raw["packs"] if isinstance(raw, dict) and "packs" in raw else raw
        return {r["id"]: r for r in rows if isinstance(r, dict) and r.get("id")}
    except (ValueError, OSError, KeyError):
        return {}


_PCFG = _load_pcfg()


def _load_chcfg():
    """读 data/rogue_challenges.json（C1 挑战牌组，{meta, challenges:[...]}）
    → {id: def}。与 _load_dcfg/_load_scfg 同纪律：import 期读一次，坏文件回落
    空表（空表 = 没有挑战入口，普通开局不受影响；引用坏 id 由引擎注入时忽略）。"""
    path = os.path.join(ROOT, "data", "rogue_challenges.json")
    try:
        with open(path, encoding="utf-8") as f:
            raw = json.load(f)
        rows = raw["challenges"] if isinstance(raw, dict) and "challenges" in raw else raw
        return {r["id"]: r for r in rows if isinstance(r, dict) and r.get("id")}
    except (ValueError, OSError, KeyError):
        return {}


_CHCFG = _load_chcfg()


def _load_kcfg():
    """读 data/rogue_cc.json（CC 危机合约，{meta, debuffs:[...], buffs:[...]},）
    → 原始整包（引擎 cc_defs 负责归一，meta.limits 提供数量上限）。与 _load_*
    同纪律：import 期读一次，坏文件回落 None（无合约可选，开局页没有 CC 入口
    数据，普通开局不受影响）。"""
    path = os.path.join(ROOT, "data", "rogue_cc.json")
    try:
        with open(path, encoding="utf-8") as f:
            raw = json.load(f)
        return raw if isinstance(raw, dict) else None
    except (ValueError, OSError):
        return None


_KCFG = _load_kcfg()


def _load_icfg():
    """读 data/rogue_items.json（ITEM 道具，{meta, items:[...]})→ 原始整包
    （引擎 item_defs 负责归一）。与 _load_kcfg 同纪律：import 期读一次，坏文件
    回落 None（无道具可选，商城/开局页没有道具入口数据，普通开局不受影响）。"""
    path = os.path.join(ROOT, "data", "rogue_items.json")
    try:
        with open(path, encoding="utf-8") as f:
            raw = json.load(f)
        return raw if isinstance(raw, dict) else None
    except (ValueError, OSError):
        return None


_ICFG = _load_icfg()

# 道具库存上限（每种；meta.cap 可覆盖——引擎不管账，这里是唯一权威口径）
try:
    ITEM_CAP = max(1, int((_ICFG or {}).get("meta", {}).get("cap") or 9))
except (TypeError, ValueError, AttributeError):
    ITEM_CAP = 9


def _item_inventory(rec):
    """通行证的道具库存（{item_id: count}）；脏形状兜成空表（老记录无该字段
    = 没买过任何道具，兼容）。调用方持 LOCK。"""
    inv = rec.get("rogue_items")
    return inv if isinstance(inv, dict) else {}


def _items_owned_map(rec):
    """下发形状：只含现行数据表里存在的 id（历史遗留 id 不出门），int 化。"""
    out = {}
    for iid in _itemdefs_ids():
        n = _item_inventory(rec).get(iid)
        try:
            n = int(n or 0)
        except (TypeError, ValueError):
            n = 0
        if n > 0:
            out[iid] = min(n, ITEM_CAP)
    return out


def _itemdefs_ids():
    """现行道具表 id 列表（文件行序）。"""
    rows = (_ICFG or {}).get("items") or []
    return [str(d.get("id")) for d in rows
            if isinstance(d, dict) and d.get("id")]


def _seed():
    """本局主种子：blake2b(SECRET + uuid) 派生 int——玩家不可预测（§0 防伪架构：
    牌堆 seed 在服务端，SECRET 掺过，前端纯渲染）。"""
    h = hashlib.blake2b((SECRET + uuid.uuid4().hex).encode("utf-8"), digest_size=16)
    return int(h.hexdigest(), 16)


def _sessions(data):
    """取（必要时建）data["rogue"]["sessions"]，返回活引用。调用方必须持 LOCK。
    2026-11-15：每次载入补齐 handLevels 的新牌型键——f690ddb 加秘密牌型后，
    旧会话只有 9 键，打出五条/星球升级会直接下标 KeyError 500（线上实测）。"""
    store = data.setdefault("rogue", {})
    if not isinstance(store, dict):
        store = data["rogue"] = {}
    sessions = store.setdefault("sessions", {})
    if not isinstance(sessions, dict):
        sessions = store["sessions"] = {}
    for s in sessions.values():
        if isinstance(s, dict):
            rogue_core.ensure_hand_levels(s)
            rogue_core.ensure_card_ids(s)
            # Voucher 兼容（2026-11-16）：上线前开的旧会话没有 vdefs 快照，
            # 载入时补一份——下次进店即有 Voucher 位，已持有列表不受影响。
            if not isinstance(s.get("vdefs"), dict):
                s["vdefs"] = rogue_core.voucher_defs(_VCFG)
            s.setdefault("vouchers", [])
            _migrate_packs(s)
            # B8 兼容（2026-11-17）：旧会话 bossDefs 快照没有终局标记 → 用现行
            # 数据文件重定格；bossNext 撞上新终局位 → 清空（推进时按现行分池
            # 重抽）。已在打的 Boss 关不动。
            rogue_core.migrate_boss_ante(s, _BCFG)
    return sessions


def _migrate_packs(s):
    """补充包兼容（PC 2026-11-17）：上线前开的旧会话没有 pdefs/shopPacks——
    ① 补包池快照（下次进店即用 15 包表，同 vdefs 兜底口径）；
    ② 旧双字段 shopPackKind/shopPack（str + [cid…]）迁移成 shopPacks 单包位
    （正在逛的店不重生成，保持玩家所见不变），并按包位数补齐空位；
    ③ 旧 pendingPack 纯 cid 字符串列表规范化成 item dict。"""
    if not isinstance(s.get("pdefs"), dict) or not s.get("pdefs"):
        s["pdefs"] = rogue_core.pack_defs(_PCFG)
    if not isinstance(s.get("shopPacks"), list) or not s.get("shopPacks"):
        kind = str(s.get("shopPackKind") or "")
        items = s.get("shopPack") or []
        if kind or items:
            slots = [{"key": kind,
                      "items": rogue_core._norm_pack_items(items)}]
        else:
            slots = []
        if slots:
            s["shopPacks"] = slots + [{"key": "", "items": []}] * max(
                0, rogue_core.pack_slots_of(s) - len(slots))
    if s.get("pendingPack") and any(not isinstance(x, dict)
                                    for x in (s.get("pendingPack") or [])):
        s["pendingPack"] = rogue_core._norm_pack_items(s.get("pendingPack"))


def _sweep(sessions):
    """惰性回收过期会话（只在 new/state 里扫）。未结算的局随会话消失不补结算
    （本模块头注释「中途弃局不结算」口径）；这里只删，不写盘（写盘由调用方做）。"""
    now = time.time()
    for k in [k for k, s in sessions.items() if now - s.get("activity", 0) > ROGUE_TTL]:
        del sessions[k]


# ---------- 回包展开（附录 B.1 读集 + P6 三字段；服务端权威字段不出门） ----------

# eff 摘掉的字段：元信息（前端已有 id/sticker/name/desc 专列），其余结构化
# 效果字段（trigger/cond/ops/growth/mod/chance/target/random/score_all/
# free_rerolls/destroy/retrigger/held_lowest_mult 及 key/div/per）全部原样带
_EFF_META = ("id", "sticker", "cost", "name", "desc", "note")


def _eff_of(jdef):
    """jokers.json 条目 → 机器可读效果包（P6 契约：desc 不够用，预览要词表）。"""
    return {k: v for k, v in jdef.items() if k not in _EFF_META}


def _cur_target(s):
    """当前盲注的 target 双值 {handType, rank}（To Do List / Mail-In 用）。

    core current_target 的派生只吃 (seed, blindIndex, kind)：两类目标共用同
    一 rand 流（rogue_core.current_target 里 i 同源），这里拿探针 jdef 各取
    一值，与引擎对真卡的判定逐字一致（handType ∈ 9 型串 / rank ∈ 2..14）。
    不判「手里有没有 target 小丑」——恒下发，前端自行决定何时展示。"""
    return {"handType": rogue_core.current_target(s, {"target": {"kind": "hand_type"}}),
            "rank": rogue_core.current_target(s, {"target": {"kind": "rank"}})}


def _deck_mx(s):
    """牌组矩阵 4×13：**行 = 花色 s 0..3（♠摸鱼/♥电动/♣复读/♦下班），
    列 = 点数序 r-2 0..12（2→0 … A=14→12）**，即 deckMx[s][r-2] = 该花色该点
    在牌堆里的剩余张数。只聚合 session.deck（未摸到的牌）——手牌 UI 可见，
    不进矩阵；每关重洗后自然等于「本关完整 52 张减去起手 8」。"""
    mx = [[0] * 13 for _ in range(4)]
    for c in s["deck"]:
        mx[c["s"]][c["r"] - 2] += 1
    return mx


def _hand_pub(s):
    """手牌下发（B8）：面朝下的牌只发 {fd:true}——隐藏点数/花色/增强/版本/
    蜡封与 cid，防止从角标或身份倒推；Cerulean Bell 的 bell 标记原样带
    （前端锁定选中）。The Pillar 额外下发当关削弱状态。"""
    out = []
    pillar = rogue_core._boss_fx(s).get("effect") == "pillar"
    for c in (s.get("hand") or []):
        if isinstance(c, dict) and c.get("fd"):
            out.append({"fd": True})
        else:
            card = dict(c)
            if pillar and rogue_core._is_debuffed(s, c):
                card["Debuffed"] = True
            out.append(card)
    return out


def _boss_pub(s, bid=None):
    """Boss 词条下发（P7-2）：{id,name,desc,effect,param,showdown}。
    name 取会话快照（开局定格），desc/effect/param 取现行 _BCFG（改词条文案
    重启即生效，无需弃局）；非 Boss 关 / 无池 → None。effect+param 是机器读集
    （前端预览判定用，同 P6 jokers.eff 纪律），name/desc 是给人看的。
    B8：showdown = 终局 Boss 标记（前端终局徽章/预告提示用）。

    2026-11-16：bid 可显式指定 → 同一个函数也能下发「下一关 Boss 预告」；
    muted 表示本关已用免疫道具（前端据此显示「词条已失效」）。"""
    bid = bid if bid is not None else (s.get("boss") or "")
    if not bid:
        return None
    jd = _BCFG.get(bid) or {}
    snap = (s.get("bossDefs") or {}).get(bid) or {}
    return {"id": bid,
            "name": snap.get("name") or jd.get("name") or bid,
            "desc": jd.get("desc", ""),
            "effect": jd.get("effect") or snap.get("effect") or "",
            "param": jd.get("param") or snap.get("param") or {},
            "showdown": bool(jd.get("showdown") or snap.get("showdown")),
            "muted": bool(s.get("bossMuted")) and bid == (s.get("boss") or "")}


def _tag_pub(s, tid):
    """一个标签的下发展开（P7-1）：{id,name,desc,effect,icon}。
    name/desc 优先会话快照（开局定格，旧局文案不随文件改），effect 同；
    icon 只存在现行 _TCFG（纯展示字段，改了重启即生效）。"""
    snap = (s.get("tagDefs") or {}).get(tid) or {}
    jd = _TCFG.get(tid) or {}
    return {"id": tid,
            "name": snap.get("name") or jd.get("name") or tid,
            "desc": snap.get("desc") or jd.get("desc") or "",
            "effect": snap.get("effect") or jd.get("effect") or "",
            "icon": jd.get("icon") or ""}


def _voucher_pub(s, vid):
    """一个 Voucher 的下发展开：{id,name,desc,effect,param,cost,tier}。
    name/desc 优先会话快照（开局定格），effect/param 是机器读集（前端提示与
    预览用，同 jokers.eff 纪律）；纯展示字段 note 不下发。"""
    snap = (s.get("vdefs") or {}).get(vid) or {}
    return {"id": vid,
            "name": snap.get("name") or vid,
            "desc": snap.get("desc") or "",
            "effect": snap.get("effect") or "",
            "param": dict(snap.get("param") or {}),
            "cost": int(snap.get("cost") or 10),
            "tier": int(snap.get("tier") or 1)}


def _consumable_pub(s, item):
    """消耗品下发展开（P7-3）：{uid,id,name,desc,kind,icon,effect,param,sellV}。
    uid 只对槽内实例有意义（补充包待选 3 张无 uid）；effect/param 是机器读集
    （前端据此决定进「选牌模式」），sellV 是卖出价（服务端权威，前端不另建表），
    其余是给人看的。名称优先会话快照 cdefs。"""
    cid = str(item.get("id") or "")
    d = (s.get("cdefs") or {}).get(cid) or _CCFG.get(cid) or {}
    out = {"uid": item.get("uid"), "id": cid,
           "name": d.get("name") or cid,
           "desc": d.get("desc") or "",
           "kind": d.get("kind") or "tarot",
           "icon": d.get("icon") or "",
           "effect": d.get("effect") or "",
           "param": dict(d.get("param") or {}),
           # 2026-11-15 用户问「塔罗能卖吗」：卖价服务端算好下发，前端不另建表
           "sellV": rogue_core.consumable_sell_value(d)}
    if out["uid"] is None:
        out.pop("uid")
    return out


def _last_cons_pub(s):
    """愚者可复制的上一张牌（只认塔罗/星球；幻灵与旧会话脏值返回 None）。"""
    cid = str(s.get("lastConsumable") or "")
    if not cid:
        return None
    d = (s.get("cdefs") or {}).get(cid) or _CCFG.get(cid) or {}
    if (d.get("kind") or "") not in ("tarot", "planet"):
        return None
    return _consumable_pub(s, {"id": cid})


def _pack_item_pub(s, item):
    """补充包内容条目下发展开（PC）：{cid} → 消耗品条目（_consumable_pub 形状）
    或小丑条目（含 sticker，前端画牌面）；{card} → 扑克牌条目（kind=card，
    card={r,s} 供前端复用手牌渲染）。坏条目返回 None（路由层过滤）。"""
    item = rogue_core._norm_pack_item(item)
    if not item:
        return None
    if "card" in item:
        c = item["card"]
        sym = rogue_core._PACK_SUIT_CHARS[c["s"]] \
            if 0 <= c["s"] < len(rogue_core._PACK_SUIT_CHARS) else "?"
        lab = {11: "J", 12: "Q", 13: "K", 14: "A"}.get(c["r"], str(c["r"]))
        return {"card": dict(c), "kind": "card", "icon": sym,
                "name": "%s%s" % (sym, lab),
                "desc": "加入本局牌组（下一关洗入）"}
    cid = str(item["cid"])
    if cid in (s.get("cdefs") or {}) or cid in _CCFG:
        return _consumable_pub(s, {"id": cid})
    jd = _JCFG.get(cid) or {}
    if jd:
        return {"id": cid, "kind": "joker", "icon": "🃏",
                "name": jd.get("name", cid), "desc": jd.get("desc", ""),
                "sticker": jd.get("sticker", ""), "cost": jd.get("cost", 0)}
    return None


def _cc_item_pub(s, cid):
    """一条合约条目的下发展开（CC）：{id,name,desc,icon,kind,axis,category,
    points|cost}。name/desc 优先会话快照（开局定格，旧局文案不随文件改）。"""
    d = (s.get("ccDefs") or {}).get(cid) or {}
    out = {"id": cid,
           "name": d.get("name") or cid,
           "desc": d.get("desc") or "",
           "icon": d.get("icon") or "",
           "kind": d.get("kind") or "",
           "axis": d.get("axis") or "",
           "category": d.get("category") or ""}
    if d.get("kind") == "debuff":
        out["points"] = int(d.get("points") or 0)
    elif d.get("kind") == "buff":
        out["cost"] = int(d.get("cost") or 0)
    return out


def _cc_pub(s):
    """当前合约快照（CC）：{risk, debuffs, buffs, specialty, left}。没打合约 /
    旧会话 = None（前端不渲染徽章与终局行）。risk = 「合约 Lv.X」的 X（风险
    等级 = sum(debuff.points)）；left = 剩余合约点（不返还、不换钱，只展示）。"""
    deb = [str(x) for x in (s.get("ccDebuffs") or [])]
    buf = [str(x) for x in (s.get("ccBuffs") or [])]
    if not deb and not buf:
        return None
    defs = s.get("ccDefs") or {}
    spend = 0
    for x in buf:
        try:
            spend += int((defs.get(x) or {}).get("cost") or 0)
        except (TypeError, ValueError):
            pass
    risk = int(s.get("ccRisk") or 0)
    return {"risk": risk,
            "debuffs": [_cc_item_pub(s, x) for x in deb],
            "buffs": [_cc_item_pub(s, x) for x in buf],
            "specialty": str(s.get("ccSpecialty") or ""),
            "left": max(0, risk - spend)}


def _item_pub(s, iid=None):
    """一条道具的下发展开（ITEM）：{id,name,desc,icon,rarity}。
    iid 缺省下发当前携带道具（state.item；没带/旧会话 = None）；传 id 时下发
    指定条目（state.drop 终局掉落用）。name/desc 优先会话快照（开局定格，
    旧局文案不随文件改），快照没有的 id 回落现行 _ICFG（掉落判定晚于快照也可能
    命中现行表条目）。effect/param 不下发——道具效果全部服务端权威，前端只需展示。"""
    cid = str(iid if iid is not None else s.get("itemId") or "")
    if not cid:
        return None
    d = (s.get("itemDefs") or {}).get(cid) or {}
    if not d:
        rows = (_ICFG or {}).get("items") or []
        d = next((x for x in rows if isinstance(x, dict)
                  and str(x.get("id")) == cid), {})
    if not d:
        return None
    return {"id": cid,
            "name": d.get("name") or cid,
            "desc": d.get("desc") or "",
            "icon": d.get("icon") or "✦",
            "rarity": d.get("rarity") or "common"}


def public_state(s):
    """session → B.1 冻结读集 + P6 三字段（handTypeCounts/curTarget/deckMx）
    + P7-2 三字段（boss/blindTypes/canSkip）。
    jokers 会话内是 [{uid,id,g}]，展开成 {uid,id,sticker,name,desc,eff?,g?}
    （g 有非零项才带：growth 现值，UI 可显示；eff=结构化效果，P6 预览用）。
    P8：补 rerolls/glassBroken/jokersSold（会话累计，预览数值同口径）。"""
    js = []
    for jk in s["jokers"]:
        # B8 Amber Acorn：面朝下的小丑只发 {uid, fd}——名字/贴图/效果/卖价全部
        # 隐藏（防从任何字段倒推身份），效果照常在服务端触发；卖/移动按 uid。
        if jk.get("fd"):
            js.append({"uid": jk["uid"], "fd": True})
            continue
        jd = _JCFG.get(jk["id"], {})
        out = {"uid": jk["uid"], "id": jk["id"],
               "sticker": jd.get("sticker", ""),
               "name": jd.get("name", jk["id"]),
               "desc": jd.get("desc", "")}
        if jd:
            out["eff"] = _eff_of(jd)
            # Liquidation 全场折扣同步压低卖价（无折扣时 = 旧 sell_value 口径）
            out["sellV"] = rogue_core.sell_value_for(s, jd, jk)
        if jk.get("ed"):
            out["ed"] = jk["ed"]              # P7-4 版本（前端描边/标签）
        if jk.get("stk"):
            out["stk"] = list(jk["stk"])      # S1 贴纸（前端角标：永恒/易逝/租借）
            if "perishable" in out["stk"]:
                out["pr"] = int(jk.get("pr") or 0)   # 易逝倒计时（UI 显示剩余回合）
        g = jk.get("g") or []
        if any(x for x in g):
            out["g"] = [int(x) for x in g]
        js.append(out)
    return {
        "token": s["token"],
        "phase": s["phase"],
        "deck": rogue_core.deck_info(s),
        # S1 当前赌注（开局选定本局固定；旧会话无 stakeId = 白色档兜底）
        "stake": rogue_core.stake_info(s),
        # C1 当前挑战（没选/旧会话 = None）与目标达成（纯派生：clear3 读
        # cleared3 / depth 读 depth / hand_score 读 maxHand；前端徽章与终局行用）
        "challenge": rogue_core.challenge_info(s),
        "chWon": rogue_core.challenge_goal_done(s),
        # CC 危机合约快照（没打合约/旧会话 = None）：risk =「合约 Lv.X」的 X，
        # debuffs/buffs 为选中条目展开，left = 剩余合约点（只展示不结算）
        "cc": _cc_pub(s),
        # ITEM 携带道具（没带/旧会话 = None）：局内左栏徽章与终局行读它
        "item": _item_pub(s),
        # ITEM 终局掉落（本局没掉/还没结算 = None）：终局屏「掉落」行读它
        "drop": _item_pub(s, s.get("dropId")) if s.get("dropId") else None,
        # RW 难度奖励层（2026-11-18）：rewards = 本局达成的首通行
        # [{key,pts,first}]（first=False = 重复通关只展示不发；没达成/旧会话 =
        # 空表）；pure = 纯净局标记（白赌注+无挑战+无合约+无道具）
        "rewards": [dict(x) for x in (s.get("rewards") or [])],
        "pure": rogue_core.is_pure_run(s),
        "ante": s["ante"],
        "endless": bool(s["endless"]),
        "blindNo": s["blindNo"],
        "blindName": BLIND_NAMES[s["blindNo"]] if 0 <= s["blindNo"] < len(BLIND_NAMES) else "",
        "blindReq": s["blindReq"],
        "BlindReward": rogue_core.effective_blind_reward(s),
        "roundScore": s["roundScore"],
        "money": s["money"],
        # J2 Credit Card：允许买到 -n（0 = 不许负债；前端据此不禁用买入）
        "debtFloor": rogue_core._debt_floor(s, _JCFG),
        "hands": s["hands"],
        "discards": s["discards"],
        "hand": _hand_pub(s),
        "jokers": js,
        "jokerCap": rogue_core.effective_joker_slots(s),   # P7-4 负片槽位
        "handLevels": {t: dict(lv) for t, lv in s["handLevels"].items()},
        "deckLeft": len(s["deck"]),
        "deckTotal": rogue_core.deck_total(s),   # P7-4 永久移除后牌组总数（≤52）；P7-5 隐生副本可 >52
        "poolLeft": rogue_core.joker_pool_left(s, _JCFG),   # P7-6 池内未见且未持有
        "depth": s["depth"],
        # 2026-11-16 终局战报：本局累计名义积分与最高一手。原先这两个值只写进
        # 结算日志和档案记录，前端终局屏拿不到，只能展示积分规则文案；只读下发，
        # 不参与任何判定（权威仍在服务端 earned/maxHand）。
        "earned": int(s.get("earned") or 0),
        "maxHand": int(s.get("maxHand") or 0),
        # P6 三字段（B.1 扩展读集）
        "handTypeCounts": dict(s["handTypeCounts"]),
        "curTarget": _cur_target(s),
        "deckMx": _deck_mx(s),
        # P7-2 三字段：boss=当前词条（非 Boss 关 None）；blindTypes=本关已打
        # 牌型（The Eye / The Mouth 前端判定用）；canSkip=P7-1 跳过可用性
        # （blind 阶段 + 小盲/大盲 + 本关未出/弃过牌，引擎 can_skip 唯一口径）
        "boss": _boss_pub(s),
        # 2026-11-16 决策权批：bossNext = 本 Ante 的 Boss 预告（小盲/大盲关有值，
        # 进 Boss 关即消费成 boss）；bossReroll = 商店里换预告的价格/剩余/可用性。
        # 2026-11-17 用户拍板：重骰只在**进 Boss 关之前**（商店）可用，关内 can=False
        # —— 关内换只重算目标分，手数/弃牌/发牌是旧词条定格的（双词条 bug）。
        "bossNext": _boss_pub(s, s.get("bossNext")),
        # v4 多阶段 Boss（ROGUE-CC-V4 §9，引擎写会话）：分段数/当前段/当前段剩余
        # 目标/战前放弃标记。旧会话与普通 Boss 无这些键 = 0/False 兜底（零漂移）；
        # bossPhases>=2 才是多阶段，前端据此分段显示血条与「放弃分段」入口。
        "bossPhases": int(s.get("bossPhases") or 0),
        "bossPhase": int(s.get("bossPhase") or 0),
        "bossPhaseLeft": int(s.get("bossPhaseLeft") or 0),
        "bossPhaseSkipped": bool(s.get("bossPhaseSkipped")),
        "bossReroll": {"cost": rogue_core.boss_reroll_cost(s),
                       "left": max(0, rogue_core.REROLL_BOSS_MAX
                                   - int(s.get("bossRerolls") or 0)),
                       "can": rogue_core.can_reroll_boss(s)},
        "blindTypes": list(s.get("blindTypes") or []),
        "canSkip": rogue_core.can_skip(s),
        # 2026-11-15：出牌限制死局提示（The Eye/Mouth/Psychic 下已无合法出牌；
        # 不把消耗品算进来，前端提示可改牌/认输）
        "noPlay": rogue_core.no_legal_play(s, _JCFG),
        # P7-1 标签持有队列（按获得顺序，同 id 可重复）与跳过计数
        "tags": [_tag_pub(s, tid) for tid in (s.get("tags") or [])],
        "skipCount": int(s.get("skipCount") or 0),
        # P8 会话累计计数（预览同口径；Flash Card/Glass Joker/Campfire 用）
        "rerolls": int(s.get("rerolls") or 0),
        "glassBroken": int(s.get("glassBroken") or 0),
        "jokersSold": int(s.get("jokersSold") or 0),
        # P9 会话累计计数（预览同口径；Erosion / Lucky Cat 用）
        "cardsRemoved": rogue_core.cards_removed(s),
        "luckyTriggers": int(s.get("luckyTriggers") or 0),
        # P10a 会话累计计数（预览同口径；Red Card / Fortune Teller 用）
        "packsSkipped": int(s.get("packsSkipped") or 0),
        "tarotsUsed": int(s.get("tarotsUsed") or 0),
        # P10b 会话累计计数（预览同口径；Constellation 用）
        "planetsUsed": int(s.get("planetsUsed") or 0),
        # 2026-11-17：牌组新增张数（Hologram xgrowth 的 cards_added 口径；
        # 前端小丑气泡「本局 · 牌组新增 N」只读，不参与算分）
        "cardsAdded": len(s.get("extraCards") or []),
        # P7-3 消耗品槽（≤2；Voucher 水晶球可扩）与牌型等级号（星球逐型步长
        # 不同，等级不能由 chips 反推；handLevelNums 是服务端权威等级，
        # rgLevelNum 只做旧数据兜底）
        "consumables": [_consumable_pub(s, x) for x in (s.get("consumables") or [])],
        "consCap": rogue_core.effective_consumable_slots(s),
        # Voucher 信物（已持有，买了本局永久生效；商店在售位走 shop.voucher）
        "vouchers": [_voucher_pub(s, vid) for vid in (s.get("vouchers") or [])],
        # 上一张可复制的塔罗/星球（愚者 copy_last 用；幻灵不覆盖/不下发）
        "lastConsumable": _last_cons_pub(s),
        "handLevelNums": {t: int(v) for t, v in rogue_core._level_nums(s).items()},
        # P7-4 增强/版本/蜡封定义（前端角标文案与预览数值同口径；旧会话无
        # edefs 时用现行文件兜底，保证空定义也能渲染）
        "edefs": s.get("edefs") or rogue_core.enhancement_defs(_ECFG),
    }


def _shop_obj(s):
    """商店对象（B.1 冻结形状，cashout 服务端算好）；非商店阶段 None。
    商品展开补 eff（P6：加法字段，前端不读即忽略，不破冻结形状）。"""
    sv = rogue_core.shop_view(s, _JCFG)
    if sv:
        for j in sv["jokers"]:
            jd = _JCFG.get(j["id"])
            if jd:
                j["eff"] = _eff_of(jd)
    return sv


# ---------- 终局结算（LOCK 内调用；settled 幂等） ----------

def _settle_over(data, s, conceded=False):
    """手牌耗尽终局：一次性结算。返回 grant_solo 实际到账（回包 gain 用）。
    conceded=True = 认输路径（rogue_concede）：不参与道具掉落（掉落只认自然
    终局；弃局 = 会话 TTL 过期不结算，天然不掉）。匿名（理论上被门禁挡住，
    防御式兜底）记 log 不发分不掉落。"""
    if s.get("settled"):
        return 0
    s["settled"] = True
    pid = s.get("pid")
    name = pass_display(data, pid) if pid else None
    depth = int(s.get("depth", 1))
    gain = 0
    drop_id = ""
    if pid and registered_pass(data, pid):
        rec = pass_record(data, pid)
        gain = grant_solo(data, pid, int(s.get("earned", 0)))
        mx_hand = int(s.get("maxHand") or 0)
        old_hand = int((rec.get("st") or {}).get("rogue_max_hand") or 0)
        if mx_hand > old_hand and s.get("maxHandHl"):
            rec.setdefault("st", {})["rogue_max_hand_hl"] = s["maxHandHl"]
        st_max(rec, "rogue_best_depth", depth)
        st_max(rec, "rogue_max_hand", mx_hand)
        if s.get("cleared3"):
            st_max(rec, "rogue_clear3", 1)
        # RW 难度奖励层（2026-11-18）：首通积分一次性发放——不进收益曲线（同
        # 「迎新 +180」的一次性口径），发放与记 key 在同一 LOCK+save_state 事务，
        # 不存在「分发了 key 没记」或「key 记了分没发」。认输不发
        # （difficulty_reward_keys 认输恒空表）；重复通关只展示（first=False）
        # 不再发；白色赌注 / 0 分项不进表（没有 stake:0 这种占位 key）。
        # v4 奖励批（2026-11-18 ROGUE-CC-V4 §5/§11）：首通行补 kind:"first"；
        # 其后并行四类「直接发」项（bounty 津贴 / mastery 牌组精通 / pure 纯净局 /
        # phase 多阶段迎战）不走 rogue_rewards 查重（除精通/纯净记 key 防重复），
        # 合计走新账本分类 rogue_bounty 与首通分开对账。state.rewards 行带 kind
        # 透传（前端终局屏分流展示）。
        claimed = rec.get("rogue_rewards")
        if not isinstance(claimed, dict):
            claimed = {}
        claimed_dirty = False
        rw_lines = []
        rw_total = 0                        # 首通合计（economy rogue_rewards）
        # v4 §5.2：金/彩虹挑战与合约 Lv6+ 取消首通（改重复津贴）——引擎
        # difficulty_reward_keys 不分档，这里按档位拦下：不发、不记 key（之后
        # 降到可首通档仍可领；key 没被占用，首通池不受污染）。
        ch_tier = rogue_core.challenge_tier_of(s)
        cc_no_first = rogue_core.cc_risk(s) >= rogue_core.RW_BOUNTY_CC_MIN_RISK
        for key, pts in rogue_core.difficulty_reward_keys(s, conceded=conceded):
            pts = int(pts)
            if pts <= 0:
                continue
            if key.startswith("challenge:") and ch_tier in ("gold", "rainbow"):
                continue
            if key.startswith("cc:") and cc_no_first:
                continue
            first = not claimed.get(key)
            rw_lines.append({"key": key, "pts": pts, "first": bool(first),
                             "kind": "first"})
            if first:
                claimed[key] = 1
                claimed_dirty = True
                rw_total += pts
        bounty_total = 0                    # 直接发合计（economy rogue_bounty）
        if not conceded:
            # v4 §5.2 高难重复津贴：金赌注 / 金彩虹挑战 / 合约 Lv6+，每次达标局
            # 都发、不做去重（引擎 difficulty_bounty_keys 每次达标局都返回）。
            for key, pts in rogue_core.difficulty_bounty_keys(s, conceded=conceded):
                pts = int(pts)
                if pts <= 0:
                    continue
                bounty_total += pts
                rw_lines.append({"key": key, "pts": pts, "first": True,
                                 "kind": "bounty"})
            # v4 §11.1 牌组精通：16 牌组各首次打穿主局 +30（rogue_rewards 记 key）
            mkey = rogue_core.deck_mastery_key(s)
            if mkey and not claimed.get(mkey):
                claimed[mkey] = 1
                claimed_dirty = True
                bounty_total += rogue_core.DECK_MASTERY_PTS
                rw_lines.append({"key": mkey, "pts": rogue_core.DECK_MASTERY_PTS,
                                 "first": True, "kind": "mastery"})
            # v4 §11.2 纯净局：白赌注+无挑战+无合约+无道具首次打穿主局 +100
            pkey = rogue_core.pure_reward_key(s)
            if pkey and not claimed.get(pkey):
                claimed[pkey] = 1
                claimed_dirty = True
                bounty_total += rogue_core.PURE_REWARD_PTS
                rw_lines.append({"key": pkey, "pts": rogue_core.PURE_REWARD_PTS,
                                 "first": True, "kind": "pure"})
            # v4 §9.3 多阶段 Boss 迎战奖励：完整打完全部段 +30/个（引擎
            # phaseClears 计数；放弃分段的不计），直接发不记 key
            phase_pts = 30 * int(s.get("phaseClears") or 0)
            if phase_pts > 0:
                bounty_total += phase_pts
                rw_lines.append({"key": "phase", "pts": phase_pts,
                                 "first": True, "kind": "phase"})
        if claimed_dirty or rw_total:
            rec["rogue_rewards"] = claimed
        if rw_total or bounty_total:
            rec["pts"] = int(rec.get("pts") or 0) + rw_total + bounty_total
        if rw_total:
            economy_record(data, "rogue_rewards", Issued=rw_total)
        if bounty_total:
            economy_record(data, "rogue_bounty", Issued=bounty_total)
        if rw_lines:
            s["rewards"] = rw_lines            # 终局屏「首通奖励」行（state.rewards）
        # RW 统计支撑（成就判定的埋点；认输一律不写——「认输不算打穿/完成」
        # 与首通同一口径；旧档无这些 st 键 = 0/空表，成就判定稳定兼容）
        if not conceded:
            if s.get("cleared3"):
                st_max(rec, "rogue_stake_clear", rogue_core.stake_num(s))
            if str(s.get("challengeId") or "") \
                    and rogue_core.challenge_goal_done(s):
                st = rec.setdefault("st", {})
                done = st.setdefault("rogue_challenge_done", [])
                if not isinstance(done, list):
                    done = []
                    st["rogue_challenge_done"] = done
                cid = str(s.get("challengeId"))
                if cid not in done:
                    done.append(cid)
                st["rogue_challenge_done_n"] = len(done)
            risk = rogue_core.cc_risk(s)
            if risk > 0:
                st_max(rec, "rogue_cc_risk_best", risk)
            # v4 五档成就埋点（ROGUE-CC-V4 §2/§3/§4/§11；全部只认自然终局）：
            # 挑战按档位全清计数 / 全清标记 / 金赌注×Lv5 合约 / 牌组全通 /
            # 纯净局通关。chDefs 快照缺 tier（并行挑战批未补数据）按 normal
            # 计数——不写死映射，数据补上即自动点亮。
            st = rec.setdefault("st", {})
            done = st.get("rogue_challenge_done")
            if not isinstance(done, list):
                done = []
            chdefs = s.get("chDefs") if isinstance(s.get("chDefs"), dict) \
                and s.get("chDefs") else rogue_core.challenge_defs(_CHCFG)
            tier_n = {"bronze": 0, "silver": 0, "gold": 0}
            for cid in done:
                tier = str((chdefs.get(str(cid)) or {}).get("tier") or "normal")
                if tier in tier_n:
                    tier_n[tier] += 1
            st["rogue_chal_tier_n"] = tier_n
            if chdefs and {str(x) for x in chdefs} <= {str(x) for x in done}:
                st["rogue_challenge_all"] = 1
            if s.get("cleared3") and rogue_core.stake_num(s) >= 7 \
                    and rogue_core.cc_risk(s) >= 5:
                st["rogue_crown_stake_cc"] = 1
            if s.get("cleared3"):
                deck_id = str(s.get("deckId") or "")
                if deck_id:
                    decks = st.setdefault("rogue_deck_clear", [])
                    if not isinstance(decks, list):
                        decks = []
                        st["rogue_deck_clear"] = decks
                    if deck_id not in decks:
                        decks.append(deck_id)
                    st["rogue_deck_clear_n"] = len(decks)
                if rogue_core.is_pure_run(s):
                    st["rogue_pure_clear"] = 1
        # 纯净局最高一手：为 1e14/1e20/1e24 成就预留的「非纯净局可排除」口径
        # （当前三枚成就仍读 rogue_max_hand 不改逻辑；切换时只改 points.py 一行）
        if rogue_core.is_pure_run(s):
            st_max(rec, "rogue_max_hand_pure", mx_hand)
        # ITEM 掉落（2026-11-18）：打穿主局（cleared3）35% / 普通打完一局 15%，
        # 服务端在本局 seed 上派生判定（确定性，不读系统随机）；掉落写账号库存
        # （passes.pid.rogue_items），与本局结算同一 LOCK+save_state 事务。
        # 库存已满（ITEM_CAP）不掉（防御：道具上限是购买口径，满库少拿一次不补发）。
        # RW：掉「率」不随难度变，稀有度权重在 item_drop_pick 内按 difficulty 调。
        if not conceded:
            drop_id = rogue_core.item_drop_pick(s, _ICFG or {})
            if not drop_id:
                # v4 §11.3 深度里程碑保底道具（第 8/12/16 层各一个，到达即领）：
                # 本局普通随机掉落已出则不再保底（每局限 1 个保底）；取第一个
                # rogue_rewards 未记的里程碑 key，force=True 跳掉落率直接走稀有度
                # 抽取；无论是否拿到道具都记 claimed[key]=1（防反复触发），拿到
                # 则走与普通掉落同一的库存/战报入账路径。
                for mkey, _n in rogue_core.milestone_drop_keys(s):
                    if not claimed.get(mkey):
                        claimed[mkey] = 1
                        claimed_dirty = True
                        rec["rogue_rewards"] = claimed
                        drop_id = rogue_core.item_drop_pick(s, _ICFG or {},
                                                            force=True)
                        break
            if drop_id:
                inv = _item_inventory(rec)
                try:
                    cur = int(inv.get(drop_id) or 0)
                except (TypeError, ValueError):
                    cur = 0
                if cur >= ITEM_CAP:
                    drop_id = ""
                else:
                    inv[drop_id] = cur + 1
                    rec["rogue_items"] = inv   # 老记录没有该字段时写回（_item_inventory 可能返回新表）
                    s["dropId"] = drop_id
        check_ach(data, pid, rec)          # rg_ 三枚：掀桌 / 不下班 / 爆分 + RW 八枚
        # 战报包 try/except（7aa6585 教训）：播报出错不许连累结算。
        # CC：合约局在战报里标记「合约 Lv.X」（X = 风险等级 = ccRisk）。
        # RW：高难局（赌注/挑战/道具任一）带「高难局[…]」标记，纯净局不带
        # 标记（不标 = 纯净，一眼可分）；有首通行时带「首通+N」或「首通已领」。
        # ITEM：掉落局在战报里带「掉落：xxx」。
        try:
            ccsfx = ("（合约 Lv.%d）" % rogue_core.cc_risk(s)
                     if rogue_core.cc_selected(s) else "")
            bits = []
            sn = rogue_core.stake_num(s)
            if sn > 0:
                bits.append("赌注%s" % rogue_core.stake_short_name(sn))
            chd = rogue_core.challenge_info(s)
            if chd:
                bits.append("挑战·%s" % (chd.get("name") or s.get("challengeId")))
            if rogue_core.item_selected(s):
                bits.append("道具")
            modesfx = ("，高难局[%s]" % "·".join(bits)) if bits else ""
            rwsfx = ""
            first_lines = [x for x in rw_lines if x.get("kind") == "first"]
            if first_lines:
                rwsfx = ("，首通+%d" % rw_total) if rw_total else "，首通已领"
            if bounty_total:
                rwsfx += "，津贴+%d" % bounty_total   # v4：高难重复/精通/纯净/迎战直接发
            dropsfx = ""
            if drop_id:
                dpub = _item_pub(s, drop_id) or {}
                dropsfx = "，掉落：{}".format(dpub.get("name") or drop_id)
            add_report(data, "{} 肉鸽牌局终局，最深打到第 {} 层{}{}{}{}".format(
                name, depth, ccsfx, modesfx, rwsfx, dropsfx), pid)
        except Exception:
            pass
    log_play("rogue", pid, name, "over", depth,
             extra={"ante": s.get("ante", 1), "endless": bool(s.get("endless")),
                    "depth": depth, "earned": int(s.get("earned", 0)),
                    "clear3": bool(s.get("cleared3") or s.get("endless")),
                    "max_hand": int(s.get("maxHand") or 0),
                    "stake": rogue_core.stake_num(s),
                    "challenge": str(s.get("challengeId") or ""),
                    "pure": rogue_core.is_pure_run(s),
                    "cc_risk": rogue_core.cc_risk(s) if rogue_core.cc_selected(s) else 0,
                    "cc_specialty": str(s.get("ccSpecialty") or ""),
                    "item": str(s.get("itemId") or ""),
                    "drop": drop_id})
    return gain


# ---------- 路由 ----------

def rogue_decks(h, payload):
    """开局页牌组列表（公开只读）：{decks:[{id,name,desc,effect,param,color}]}。
    数据文件缺失时至少回普通牌组，保证开局页永远可选。"""
    rows = [dict(d) for d in _DCFG.values()]
    if not any(str(d.get("id") or "") == "normal" for d in rows):
        rows.insert(0, dict(rogue_core.DEFAULT_DECK))
    h._json({"decks": rows})
    return


def rogue_stakes(h, payload):
    """开局页赌注难度列表（公开只读，S1；v4 首通状态批加双字段）：{stakes:
    [{id,num,name,desc,effect,param,color,first_pts,repeat_pts}]}，按 num 升序
    （白色在前）。数据文件缺失时至少回白色赌注，保证开局页永远可选。
    v4（ROGUE-CC-V4 §5/§6）：first_pts = 该档首通积分（白=0，红~金 20/50/70/
    90/120/160/220）；repeat_pts = 重复通关津贴（仅金档 +150/次，其余 0）——
    开局页「首通 +N / 已领」chip 与「每次通关 +150」展示的数据源。"""
    rows = [dict(d) for d in _SCFG.values()]
    try:
        rows.sort(key=lambda d: int(d.get("num") or 0))
    except (TypeError, ValueError):
        pass
    if not any(str(d.get("id") or "") == "white" for d in rows):
        rows.insert(0, dict(rogue_core.DEFAULT_STAKE))
    for d in rows:
        try:
            num = int(d.get("num") or 0)
        except (TypeError, ValueError):
            num = 0
        d["first_pts"] = rogue_core.stake_first_reward(num)
        d["repeat_pts"] = rogue_core.RW_BOUNTY_STAKE7_PTS if num == 7 else 0
    h._json({"stakes": rows})
    return


def rogue_packs(h, payload):
    """补充包一览（公开只读，PC）：{packs:[{id,name,desc,cost,size,choose,kind,
    weight,family,icon}]}，按 id 排序（与引擎快照同序）。数据文件缺失时回引擎
    内建三包兜底，保证展示面永远可用。纯展示（商店在售位随 shop 对象下发）。"""
    snap = rogue_core.pack_defs(_PCFG)
    rows = [dict(d) for _, d in sorted(snap.items())]
    h._json({"packs": rows})
    return


def rogue_challenges(h, payload):
    """挑战牌组列表（公开只读，C1/RW；v4 首通状态批加三字段）：{challenges:
    [{id,name,desc,icon,color,deck,stake,start,rules,goal,reward_pts,tier,
    first_pts,repeat_pts}]}，按数据文件顺序（dict 保序 = 难度递进由文件行序
    决定）。reward_pts = 数据表首通积分原值；v4（ROGUE-CC-V4 §3/§5/§6）：
    tier = 五档档位（数据缺失 = "normal"，并行挑战批补数据前全部 normal）；
    first_pts = 金/彩虹档取消首通（0），其余 = reward_pts；repeat_pts = 重复
    通关津贴（silver 80 / gold 200 / rainbow 400，其余 0）。数据文件缺失回
    空列表，开局页显示「暂无挑战」。"""
    rows = []
    for d in rogue_core.challenge_defs(_CHCFG).values():
        r = dict(d)
        tier = str(r.get("tier") or "") or "normal"
        r["tier"] = tier
        r["first_pts"] = 0 if tier in ("gold", "rainbow") \
            else max(0, int(r.get("reward_pts") or 0))
        r["repeat_pts"] = rogue_core.RW_BOUNTY_CHALLENGE_PTS.get(tier, 0)
        rows.append(r)
    h._json({"challenges": rows})
    return


def _first_pool():
    """首通可领池 key 列表（v4 §6 首页进度）：7 个赌注（stake:1..7）+
    「tier 不属于 gold/rainbow 的挑战」×各 1 + 合约 cc:1..cc:5。tier 从挑战
    配置读（缺失按 normal——并行挑战批补数据前 21 个全算，池 = 33；补完后
    金/彩虹不再占首通，池 = 26）。total 动态随配置走，前端不写死。"""
    pool = ["stake:%d" % n for n in range(1, 8)]
    for d in rogue_core.challenge_defs(_CHCFG).values():
        if (str(d.get("tier") or "") or "normal") not in ("gold", "rainbow"):
            pool.append("challenge:%s" % d["id"])
    pool.extend("cc:%d" % n for n in range(1, 6))
    return pool


def rogue_rewards(h, payload):
    """首通奖励状态（v4，ROGUE-CC-V4 §6，需通行证身份，匿名 403——同
    /api/rogue/items 口径）：{claimed, progress, pts}。
      claimed   = passes[pid].rogue_rewards 原样展开（{key:1}，key 形如
                  stake:<num> / challenge:<id> / cc:<risk> / deck:<id> / pure /
                  drop:<n>——drop:* 只用于防重复发放，前端进度不统计它）
      progress  = 首通可领池统计 {got, total, left}（池 = 7 赌注 + 非 gold/
                  rainbow 挑战 + cc:1..5，动态见 _first_pool）
      pts       = 当前积分（设置页「还剩 N 分」估算用）
    只读不落盘（不碰 pass_record，不建档）；LOCK 内读账本保证与结算/购买
    看到同一份。未登录不返回个人状态（前端显示「登录后可领首通」）。"""
    pid = pass_id(payload)
    if not pid:
        h._json({"error": "首通进度要通行证身份，先注册或登录再看"}, 403)
        return
    with LOCK:
        data = load_state()
        rec = (data.get("passes") or {}).get(pid) or {}
        claimed = rec.get("rogue_rewards")
        if not isinstance(claimed, dict):
            claimed = {}
        pool = _first_pool()
        got = sum(1 for k in pool if claimed.get(k))
        h._json({"claimed": dict(claimed),
                 "progress": {"got": got, "total": len(pool),
                              "left": max(0, len(pool) - got)},
                 "pts": int(rec.get("pts") or 0)})
    return


def rogue_bossphase(h, payload):
    """v4 多阶段 Boss 战前二选一：放弃分段按普通 Boss 打（ROGUE-CC-V4 §9.3，
    POST /api/rogue/bossphase {token}）。门禁全在引擎 boss_phase_skip：非盲注
    阶段 / 当前 Boss 不是多阶段词条 / 本关已放弃过 / 本关已出过牌或弃过牌
    一律 ValueError → 400（文案给人看，同现有动作口径）。Boss 盲注本身仍不可
    跳过（skip_blind 口径不变）——这里只把分段规则退回普通血条，不白嫖进度。
    需通行证身份 + 本人会话（同 reorder 口径）；锁内改 + save_state 一次落盘。"""
    pid = pass_id(payload)
    if not pid:
        h._json({"error": "先登录再操作"}, 403)
        return
    token = str(payload.get("token", ""))
    with LOCK:
        data = load_state()
        s = _sessions(data).get(token)
        if s is None:
            h._json({"error": "这一局已经过期，重新开一局吧"}, 404)
            return
        if s.get("pid") != pid:
            h._json({"error": "这不是你的局"}, 403)
            return
        s["activity"] = time.time()
        try:
            rogue_core.boss_phase_skip(s, _JCFG)
        except ValueError as e:
            h._json({"error": str(e)}, 400)
            return
        save_state(data)
        h._json({"state": public_state(s)})
    return


def rogue_cc(h, payload):
    """危机合约列表（公开只读，CC）：{debuffs:[...], buffs:[...]}，按数据文件
    行序（dict 保序）。行内字段 id/name/desc/icon/axis/category/points|cost/
    effect/param/kind 原样下发（points 是 debuff 给的合约点、cost 是 buff 花
    的合约点；kind = 来源列标注，前端弹层按它分流；数量上限与冲突规则在
    meta.limits/数据文件 conflicts 注释里，前端据此做选择约束，服务端开局
    仍以 cc_check 权威校验）。数据文件缺失回空列表。"""
    kcfg = _KCFG or {}
    h._json({"debuffs": [dict(d, kind="debuff")
                          for d in (kcfg.get("debuffs") or [])
                          if isinstance(d, dict) and d.get("id")],
             "buffs": [dict(d, kind="buff")
                       for d in (kcfg.get("buffs") or [])
                       if isinstance(d, dict) and d.get("id")]})
    return


def rogue_items(h, payload):
    """道具商城列表（ITEM，2026-11-18）：{items:[...], owned:{id:count}, pts}。
    items = data/rogue_items.json 全表（id/name/desc/icon/rarity/price/droppable，
    effect/param 不下发——效果全部服务端权威，前端只展示）；owned = 该通行证
    的道具库存（只含现行表内 id）；pts = 当前积分（商城按钮的够不够预判用）。
    按通行证身份记账，匿名 403（同 dex 口径）；只读不落盘（不碰 pass_record，
    不建档）；LOCK 内读账本保证与购买/结算看到同一份。"""
    pid = pass_id(payload)
    if not pid:
        h._json({"error": "道具商城要通行证身份，先注册或登录再看"}, 403)
        return
    with LOCK:
        data = load_state()
        rec = (data.get("passes") or {}).get(pid) or {}
        h._json({"items": [dict(d, kind="item")
                           for d in (_ICFG or {}).get("items") or []
                           if isinstance(d, dict) and d.get("id")],
                 "owned": _items_owned_map(rec),
                 "pts": int(rec.get("pts") or 0)})
    return


def rogue_items_buy(h, payload):
    """道具购买（ITEM）：{id} → 扣积分、库存 +1，同一 LOCK+save_state 事务
    （不会出现扣分成功但库存没加）。积分不足 / 未知 id / 库存满（每种上限
    ITEM_CAP，meta.cap）一律 400；匿名 403。扣分走现有积分账本语义（pts 直接
    扣 + economyLedger 'rogue_items' Recovered 记账），不允许负积分。回包
    {id, owned, pts, count} 给前端即时刷新，不重拉商城。"""
    pid = pass_id(payload)
    if not pid:
        h._json({"error": "道具商城要通行证身份，先注册或登录再买"}, 403)
        return
    iid = str(payload.get("id") or "")
    d = next((x for x in (_ICFG or {}).get("items") or []
              if isinstance(x, dict) and str(x.get("id")) == iid), None)
    if not d:
        h._json({"error": "未知道具"}, 400)
        return
    try:
        price = max(0, int(d.get("price") or 0))
    except (TypeError, ValueError):
        price = 0
    dname = str(d.get("name") or iid)
    with LOCK:
        data = load_state()
        rec = pass_record(data, pid)
        pts = int(rec.get("pts") or 0)
        inv = _item_inventory(rec)
        try:
            cur = int(inv.get(iid) or 0)
        except (TypeError, ValueError):
            cur = 0
        if cur >= ITEM_CAP:
            h._json({"error": "「%s」库存已满（每种最多 %d 个）"
                     % (dname, ITEM_CAP)}, 400)
            return
        if pts < price:
            h._json({"error": "积分不够：买「%s」要 %d 分，你还有 %d 分"
                     % (dname, price, pts)}, 400)
            return
        rec["pts"] = pts - price
        economy_record(data, "rogue_items", Recovered=price)   # price=0 自动跳过
        inv[iid] = cur + 1
        rec["rogue_items"] = inv
        save_state(data)
    h._json({"id": iid, "count": cur + 1,
             "owned": _items_owned_map(rec), "pts": int(rec.get("pts") or 0)})
    return


def rogue_new(h, payload):
    """开新局。匿名 403 needRegister 由 app.py REG_ONLY_POSTS 门禁统一拒（R1 唯一口径）。
    P7-6：已拥有表情包 <ROGUE_MIN_OWNED 时 403（文案带还差几张）；放行后按
    「拥有贴纸 ∩ joker 映射」定格本局小丑池。GQ_ROGUE_GATE=0 仅测试/开发关门槛
    （池过滤仍按 owned 生效）。
    S1：{deck, stake} 开局双选——stake 未知 id 400，缺省 = 白色赌注；选中档
    定格进会话（stakeDefs/stakeId），本局不可换（Balatro 同款）。
    C1：{challenge} 选挑战开局——未知 id 400，缺省 = 普通开局；挑战定义里的
    deck/stake 覆盖玩家的开局选择（数据指定才覆盖），起始构筑与规则修饰由
    引擎 new_session(chcfg=…, challenge=…) 统一注入。
    CC：{cc:{debuffs,buffs,specialty}} 选危机合约开局——组合合法性由引擎
    cc_check 统一校验（未知 id / 超数量 / 点数透支 / 同轴反向 / 同类重复 /
    偏科税依赖专精 / 专精牌型非法 / 随机小丑无槽），违规 400；挑战局禁选 CC。
    缺省 / 空选择 = 没打合约（零漂移）。
    ITEM：{item:<道具 id>} 携带道具开局——单次最多 1 个；未知 id / 挑战局带道具 /
    库存为 0 一律 400；开局成功（过门槛、会话建立）时库存 -1（同一 LOCK+
    save_state 事务，与开局要么都成要么都不成）；道具效果由引擎 new_session
    (icfg=…, item=…) 定格进会话。缺省 = 不带道具（零漂移）。"""
    pid = pass_id(payload)
    token = uuid.uuid4().hex
    ch = str(payload.get("challenge") or "")
    if ch and ch not in _CHCFG:
        h._json({"error": "未知挑战"}, 400)
        return
    item = str(payload.get("item") or "")
    if item and item not in _itemdefs_ids():
        h._json({"error": "未知道具"}, 400)
        return
    if item and ch:
        h._json({"error": "挑战局不能携带道具"}, 400)
        return
    deck = str(payload.get("deck") or "normal")
    if deck != "normal" and deck not in _DCFG:
        h._json({"error": "未知牌组"}, 400)
        return
    stake = str(payload.get("stake") or "white")
    if stake != "white" and stake not in _SCFG:
        h._json({"error": "未知赌注难度"}, 400)
        return
    cc = payload.get("cc")
    if cc is not None and not isinstance(cc, dict):
        h._json({"error": "合约参数不合法"}, 400)
        return
    if isinstance(cc, dict) and (cc.get("debuffs") or cc.get("buffs")):
        # 空槽基座 = MAX_JOKERS + 牌组修正 + CC mod（与引擎 _can_add_joker 同一
        # 表达式；挑战局禁选 CC 在 cc_check 内一并拦）。坏牌组已在上面 400。
        dpar = (_DCFG.get(deck) or {}).get("param") or {}
        try:
            dmod = int(dpar.get("joker_slots") or 0)
        except (TypeError, ValueError):
            dmod = 0
        ccmod = 0
        kdefs = rogue_core.cc_defs(_KCFG)
        for x in (cc.get("debuffs") or []) + (cc.get("buffs") or []):
            d = kdefs.get(str(x or "")) or {}
            if d.get("effect") == "mod":
                try:
                    ccmod += int((d.get("param") or {}).get("joker_slots", 0))
                except (TypeError, ValueError):
                    pass
        slot_base = rogue_core.MAX_JOKERS + dmod + ccmod
        err = rogue_core.cc_check(cc, _KCFG or {}, challenge=ch, slot_base=slot_base)
        if err:
            h._json({"error": err}, 400)
            return
    with LOCK:
        data = load_state()
        owned = _owned_stickers(data, pid)
        if _gate_enabled() and len(owned) < ROGUE_MIN_OWNED:
            h._json({"error": _gate_error(len(owned)),
                     "owned": len(owned), "need": ROGUE_MIN_OWNED}, 403)
            return
        sessions = _sessions(data)
        _sweep(sessions)
        while len(sessions) >= MAX_SESSIONS:      # 淘汰最久没动的（gomokuai 同款）
            oldest = min(sessions, key=lambda k: sessions[k].get("activity", 0))
            del sessions[oldest]
        # ITEM：开局成功才消耗库存（校验 + 扣减 + 建会话同一 LOCK 块，
        # save_state 一次落盘——不会出现会话开了但库存没扣，或反过来）。
        if item:
            rec = pass_record(data, pid)
            inv = _item_inventory(rec)
            try:
                have = int(inv.get(item) or 0)
            except (TypeError, ValueError):
                have = 0
            if have <= 0:
                h._json({"error": "「%s」库存不够，先去道具商城买"
                         % (rogue_core.item_defs(_ICFG).get(item, {})
                            .get("name") or item)}, 400)
                return
            inv[item] = have - 1
            rec["rogue_items"] = inv
        s = rogue_core.new_session(_seed(), token=token, jcfg=_JCFG, bcfg=_BCFG,
                                   tcfg=_TCFG, ccfg=_CCFG, ecfg=_ECFG,
                                   pool=_joker_pool_for(owned),
                                   dcfg=_DCFG, deck=deck, vcfg=_VCFG,
                                   scfg=_SCFG, stake=stake, pcfg=_PCFG,
                                   chcfg=_CHCFG, challenge=ch,
                                   rcfg=_JCFG_META.get("rarityWeights"),
                                   kcfg=_KCFG, cc=cc,
                                   icfg=_ICFG, item=item)
        s["pid"] = pid
        s["activity"] = time.time()
        s["earned"] = 0
        s["settled"] = False
        sessions[token] = s
        save_state(data)
    h._json({"token": token, "state": public_state(s)})
    return


def _cc_snapshot(s):
    """CC 展示快照（精彩一手用）：risk + 专精 + 逐条 name/icon/点数。
    没打合约 = None（旧记录零漂移）。"""
    if not rogue_core.cc_selected(s):
        return None
    defs = s.get("ccDefs") or {}

    def one(cid, kind):
        d = defs.get(str(cid)) or {}
        return {"id": str(cid),
                "name": d.get("name") or str(cid),
                "icon": str(d.get("icon") or ""),
                "kind": kind,
                "points": int(d.get("points") or 0) if kind == "debuff" else 0,
                "cost": int(d.get("cost") or 0) if kind == "buff" else 0}

    return {"risk": rogue_core.cc_risk(s),
            "specialty": rogue_core.cc_specialty(s),
            "debuffs": [one(x, "debuff") for x in (s.get("ccDebuffs") or [])],
            "buffs": [one(x, "buff") for x in (s.get("ccBuffs") or [])]}


def _item_snapshot(s):
    """携带道具展示快照；没带 = None。"""
    iid = str(s.get("itemId") or "")
    d = (s.get("itemDefs") or {}).get(iid) or {}
    if not iid or not d:
        return None
    return {"id": iid,
            "name": d.get("name") or iid,
            "icon": d.get("icon") or "",
            "rarity": str(d.get("rarity") or ""),
            "desc": str(d.get("desc") or "")}


def enrich_hand_highlight(hl):
    """旧快照读取时补全（2026-11-19）：按当前小丑表补齐 name/desc/sticker。
    只用于展示回包，不写回 state；新快照已自带这些字段时原样返回。"""
    if not isinstance(hl, dict):
        return hl
    out = dict(hl)
    js = []
    for j in (hl.get("jokers") or []):
        if not isinstance(j, dict):
            js.append(j)
            continue
        jj = dict(j)
        jid = str(jj.get("id") or "")
        jd = _JCFG.get(jid) or {}
        if not jj.get("name"):
            jj["name"] = jd.get("name") or jid
        if not jj.get("desc"):
            jj["desc"] = str(jd.get("desc") or "")
        if not jj.get("sticker"):
            jj["sticker"] = str(jd.get("sticker") or "")
        js.append(jj)
    out["jokers"] = js
    return out


def _make_hand_highlight(s, res, pre):
    """一手「精彩操作」快照（单次出牌最高分用）：出牌前的小丑/等级/牌组
    + 赌注/挑战/合约/道具/纯净标记 + 本手实际打出的牌 + 服务端 breakdown。
    只存展示所需字段，不存 seed。"""
    htype = str(res.get("handType") or "")
    lv = (pre.get("levels") or {}).get(htype) or {}
    base = rogue_core.HAND_TABLE.get(htype, (0, 0))
    nums = pre.get("nums") or {}
    jokers = []
    for j in (pre.get("jokers") or []):
        jid = str(j.get("id") or "")
        jd = _JCFG.get(jid) or {}
        jokers.append({"id": jid,
                       "name": jd.get("name") or jid,
                       "desc": str(jd.get("desc") or ""),
                       "sticker": str(jd.get("sticker") or ""),
                       "ed": str(j.get("ed") or ""),
                       "stk": [str(x) for x in (j.get("stk") or [])],
                       "g": [int(x) for x in (j.get("g") or [])]})
    deck = pre.get("deck") or {}
    br = list(res.get("breakdown") or [])
    if len(br) > 40:                       # 极端触发链只留前 39 + 最后一笔
        br = br[:39] + [br[-1]]
    return {"score": int(res.get("score") or 0),
            "handType": htype,
            "cards": [dict(c) for c in (res.get("played") or [])],
            "jokers": jokers,
            "deck": {"id": str(deck.get("id") or "normal"),
                     "name": str(deck.get("name") or "普通牌组"),
                     "desc": str(deck.get("desc") or ""),
                     "color": str(deck.get("color") or "#8B998F")},
            "level": {"num": int(nums.get(htype, 1)),
                      "chips": int(lv.get("chips", base[0])),
                      "mult": int(lv.get("mult", base[1]))},
            "ante": int(pre.get("ante") or 1),
            "blindNo": int(pre.get("blindNo") or 0),
            "depth": int(pre.get("depth") or 0),
            # 本手时的局外/局内配置（2026-11-19 用户拍板：榜单要能看出赌注/
            # 合约/挑战/道具，不能只看到牌组和小丑）
            "stake": pre.get("stake") or None,
            "challenge": pre.get("challenge") or None,
            "cc": pre.get("cc") or None,
            "item": pre.get("item") or None,
            "pure": bool(pre.get("pure")),
            "breakdown": br,
            "ts": int(time.time())}


def rogue_play(h, payload):
    """打一手（1–5 张，手牌下标 0 起）。服务端权威结算；过关/终局在此结算 gain。"""
    token = str(payload.get("token", ""))
    with LOCK:
        data = load_state()
        s = _sessions(data).get(token)
        if s is None:
            h._json({"error": "这一局已经过期，重新开一局吧"}, 404)
            return
        s["activity"] = time.time()
        st_info = rogue_core.stake_info(s)
        pre = {"jokers": copy.deepcopy(s.get("jokers") or []),
               "levels": copy.deepcopy(s.get("handLevels") or {}),
               "nums": dict(s.get("handLevelNums") or {}),
               "deck": copy.deepcopy(rogue_core.deck_info(s)),
               "ante": int(s.get("ante") or 1),
               "blindNo": int(s.get("blindNo") or 0),
               "depth": int(s.get("depth") or 0),
               "stake": {"id": str(st_info.get("id") or "white"),
                         "num": int(st_info.get("num") or 0),
                         "name": str(st_info.get("name") or "白色赌注"),
                         "short": rogue_core.stake_short_name(
                             int(st_info.get("num") or 0)),
                         "color": str(st_info.get("color") or "#EDE7D8")},
               "challenge": rogue_core.challenge_info(s),
               "cc": _cc_snapshot(s),
               "item": _item_snapshot(s),
               "pure": rogue_core.is_pure_run(s)}
        try:
            res = rogue_core.play_hand(s, _JCFG, payload.get("cards"))
        except ValueError as e:
            h._json({"error": str(e)}, 400)
            return
        # 成就「爆分选手」：记录本局单次出牌最高分；同时留一手构筑快照
        score = int(res.get("score") or 0)
        if score > int(s.get("maxHand") or 0):
            s["maxHand"] = score
            try:
                s["maxHandHl"] = _make_hand_highlight(s, res, pre)
            except Exception:
                pass                       # 快照失败不许影响出牌回包
        out = {"score": res["score"], "handType": res["handType"],
               "breakdown": res["breakdown"], "state": public_state(s)}
        if res.get("voided"):
            # 2026-11-17 用户拍板：出牌限制（The Eye/Mouth）打出异型/重复牌型
            # = 0 分空过。回包明确告诉前端「这手没算分」，前端据此跳过结算动画、
            # 只弹提示（voidReason 里带词条名与原因）。
            out["voided"] = True
            out["voidReason"] = str(res.get("voidReason") or "")
        if res["blindCleared"]:
            # 本关名义入账（§0：每过一关 +5 / 无尽每层 +10）；真发分在终局一次性做
            pts = PTS_ENDLESS_BLIND if s["endless"] else PTS_PER_BLIND
            s["earned"] = s.get("earned", 0) + pts
            out["blindCleared"] = True
            out["gain"] = pts
        if res["over"]:
            out["over"] = True
            out["gain"] = _settle_over(data, s)   # 终局：实际到账覆盖 gain
            # 终局重算 state：掉落（dropId）在结算里才写进会话，终局回包必须带上
            # 「掉落：xxx」（ITEM，2026-11-18；非终局路径 state 仍是结算前快照不变）
            out["state"] = public_state(s)
        save_state(data)
    h._json(out)
    return


def rogue_concede(h, payload):
    """认输并结算（2026-11-15 用户反馈：The Mouth 等出牌限制可能让剩余手牌
    无解，玩家没有投降入口）。仅盲注阶段；按当前深度走正常终局结算（等同失败），
    已过节点的名义积分照常入账，幂等由 settled 护栏保证。"""
    token = str(payload.get("token", ""))
    with LOCK:
        data = load_state()
        s = _sessions(data).get(token)
        if s is None:
            h._json({"error": "这一局已经过期，重新开一局吧"}, 404)
            return
        s["activity"] = time.time()
        if s.get("phase") != "blind":
            h._json({"error": "现在不在盲注阶段，不能认输"}, 400)
            return
        s["phase"] = "over"
        s["over"] = True
        gain = _settle_over(data, s, conceded=True)   # 认输不参与道具掉落
        out = {"state": public_state(s), "over": True, "gain": gain}
        save_state(data)
    h._json(out)
    return


def rogue_discard(h, payload):
    """弃一次牌（1–5 张，消耗 1 次弃牌机会）。回包只有 state（无 breakdown）。"""
    token = str(payload.get("token", ""))
    with LOCK:
        data = load_state()
        s = _sessions(data).get(token)
        if s is None:
            h._json({"error": "这一局已经过期，重新开一局吧"}, 404)
            return
        s["activity"] = time.time()
        try:
            rogue_core.discard_cards(s, _JCFG, payload.get("cards"))
        except ValueError as e:
            h._json({"error": str(e)}, 400)
            return
        save_state(data)
        h._json({"state": public_state(s)})
    return


def rogue_reorder(h, payload):
    """盲注和商店都可移动单张（from/to）或一次保存全部小丑槽顺序（Order）"""
    pid = pass_id(payload)
    if not pid:
        h._json({"error": "先登录再操作"}, 403)
        return
    tok = str(payload.get("token", ""))
    batch = "Order" in payload
    if not batch:
        try:
            frm = int(payload.get("from"))
            to = int(payload.get("to"))
        except (TypeError, ValueError):
            h._json({"error": "位置必须是整数"}, 400)
            return
    with LOCK:
        data = load_state()
        sess = _sessions(data).get(tok)
        if sess is None:
            h._json({"error": "这一局不存在，或已经过期"}, 404)
            return
        if sess.get("pid") != pid:
            h._json({"error": "这不是你的局"}, 403)
            return
        sess["activity"] = time.time()
        if sess.get("phase") not in ("blind", "shop"):
            h._json({"error": "当前阶段不能调整小丑"}, 400)
            return
        try:
            if batch:
                rogue_core.reorder_jokers(sess, payload["Order"])
            else:
                rogue_core.reorder_joker(sess, frm, to)
        except ValueError as e:
            h._json({"error": str(e)}, 400)
            return
        save_state(data)
        h._json({"state": public_state(sess), "shop": _shop_obj(sess)})
    return


def rogue_skip(h, payload):
    """跳过当前小盲/大盲换一个标签（P7-1）。门禁全在引擎 can_skip/skip_blind：
    Boss 关、已出/弃过牌、非盲注阶段一律 ValueError → 400。跳过不结算、不拿
    过关奖励（不碰 earned / money 入账），只推进盲注与发标签。"""
    token = str(payload.get("token", ""))
    with LOCK:
        data = load_state()
        s = _sessions(data).get(token)
        if s is None:
            h._json({"error": "这一局已经过期，重新开一局吧"}, 404)
            return
        s["activity"] = time.time()
        if not isinstance(s.get("tagDefs"), dict) or not s.get("tagDefs"):
            # 旧会话（P7-1 上线前开的局）补一次池快照，断线旧局也能跳
            s["tagDefs"] = rogue_core.tag_defs(_TCFG)
        try:
            res = rogue_core.skip_blind(s, _JCFG, _BCFG)
        except ValueError as e:
            h._json({"error": str(e)}, 400)
            return
        out = {"state": public_state(s),
               "gained": [_tag_pub(s, tid) for tid in res.get("tags") or []],
               "skipped": dict(res.get("skipped") or {})}
        save_state(data)
    h._json(out)
    return


def rogue_reroll_boss(h, payload):
    """花钱重骰**下一关**的 Boss 预告（2026-11-16 决策权批；2026-11-17 收紧口径）。

    门禁全在引擎 can_reroll_boss/reroll_boss：只在商店（进 Boss 关之前）、有预告、
    次数没用完、钱不够一律 ValueError → 400。换的是 session.bossNext（进关时由
    _advance_blind 消费并一次性算好手数/弃牌/目标分），**不碰本关任何数值**——
    关内重骰会留下旧词条定格的手数/弃牌/发牌，导致两个词条都生效（用户实报）。"""
    token = str(payload.get("token", ""))
    with LOCK:
        data = load_state()
        s = _sessions(data).get(token)
        if s is None:
            h._json({"error": "这一局已经过期，重新开一局吧"}, 404)
            return
        s["activity"] = time.time()
        try:
            res = rogue_core.reroll_boss(s)
        except ValueError as e:
            h._json({"error": str(e)}, 400)
            return
        out = {"state": public_state(s),
               "bossReroll": {"cost": res["cost"], "from": res["from"],
                              "to": res["to"], "left": res["left"]}}
        save_state(data)
    h._json(out)
    return


def rogue_use(h, payload):
    """使用/卖出消耗品（P7-3）：{token, uid, cards?} 使用；{token, uid, sell:true}
    卖出（Balatro 同款：盲注/商店随时可卖，塔罗/星球 $1、幻灵 $2）。
    使用：星球/钱类随时可用；目标类塔罗仅盲注阶段且 cards=手牌下标 1..max
    （服务端校验）。愚者复制上一张塔罗/星球卡到消耗品槽（不立即执行效果，
    不能复制幻灵）。卖出：只腾槽换钱，不触发效果、不记使用计数。"""
    token = str(payload.get("token", ""))
    uid = payload.get("uid")
    cards = payload.get("cards")
    sell = bool(payload.get("sell"))
    with LOCK:
        data = load_state()
        s = _sessions(data).get(token)
        if s is None:
            h._json({"error": "这一局已经过期，重新开一局吧"}, 404)
            return
        s["activity"] = time.time()
        try:
            if sell:
                res = rogue_core.sell_consumable(s, uid)
            else:
                res = rogue_core.use_consumable(s, _JCFG, uid, cards)
        except ValueError as e:
            h._json({"error": str(e)}, 400)
            return
        if sell:
            out = {"state": public_state(s),
                   "sold": _consumable_pub(s, {"id": res["id"]}),
                   "detail": res}
        else:
            out = {"state": public_state(s),
                   "used": _consumable_pub(s, {"uid": uid, "id": res["id"]}),
                   "detail": res["detail"]}
        if s["phase"] == "shop":
            out["shop"] = _shop_obj(s)
        save_state(data)
    h._json(out)
    return


def rogue_open_pack(h, payload):
    """补充包开包（P7-3 起，PC 扩展）：{token, arg} → {state, shop?, picked?}。
    arg = 单个下标（0..len-1，选 1 张，旧口径）或下标数组（Mega 选 2：
    去重、张数 ≤ 包 choose）；{token, skip:true}（或 arg="skip"/null）= 跳过
    这包（Red Card 计数，槽满也能跳）。拿的张数 < choose 也计一次跳包
    （wiki Red Card 口径）。选中的内容按 kind 落位：消耗品进槽、小丑进小丑
    槽、扑克牌加入本局牌组。回包 picked = 选中条目展开列表（旧口径单条）。
    待选包不存在/下标非法/槽满 → 400。"""
    token = str(payload.get("token", ""))
    idx = payload.get("arg", payload.get("idx"))
    if payload.get("skip") or idx in (None, "skip", "skip_pack"):
        idx = None
    with LOCK:
        data = load_state()
        s = _sessions(data).get(token)
        if s is None:
            h._json({"error": "这一局已经过期，重新开一局吧"}, 404)
            return
        s["activity"] = time.time()
        try:
            res = rogue_core.open_pack(s, idx, _JCFG)
        except ValueError as e:
            h._json({"error": str(e)}, 400)
            return
        out = {"state": public_state(s)}
        picked = [_pack_item_pub(s, it) for it in (res.get("picked") or [])]
        picked = [p for p in picked if p]
        if res.get("skipped"):
            out["skipped"] = True
        else:
            out["picked"] = picked
            if picked:
                out["pickedId"] = str(picked[0].get("id") or "")
        if s["phase"] == "shop":
            out["shop"] = _shop_obj(s)
        save_state(data)
    h._json(out)
    return


def rogue_shop(h, payload):
    """商店动作 buy|upgrade|reroll|next（cashout 为兼容别名）
    引擎推进盲注，这里按进入无尽层的状态转换记录通关三章 +25 与 gain
    """
    token = str(payload.get("token", ""))
    action = str(payload.get("action", ""))
    arg = payload.get("arg")
    with LOCK:
        data = load_state()
        s = _sessions(data).get(token)
        if s is None:
            h._json({"error": "这一局已经过期，重新开一局吧"}, 404)
            return
        s["activity"] = time.time()
        was_endless = bool(s["endless"])          # 离店前的状态，判通关三章用
        was_ante = int(s["ante"])
        try:
            res = rogue_core.shop_action(s, _JCFG, action, arg)
        except ValueError as e:
            h._json({"error": str(e)}, 400)
            return
        if action == "buy" and isinstance(arg, str) and arg in _JCFG and s.get("pid"):
            # 收藏图鉴（P6-3，拍板口径「买过即解锁」）：买成功才记，去重并集；
            # 挂 data["rogue"]["dex"]（与 sessions 平级，契约形状）；
            # 在本 with LOCK 块内改 + 底部统一 save_state
            # P7-3：buy 也卖消耗品，只有小丑进图鉴（arg in _JCFG 判定）
            store = data.setdefault("rogue", {})
            if not isinstance(store, dict):     # 脏数据兜底，同 _sessions 口径
                store = data["rogue"] = {}
            dex = store.setdefault("dex", {})
            lst = dex.setdefault(s["pid"], [])
            if arg not in lst:
                lst.append(str(arg))
        gain = 0
        if not was_endless and was_ante >= 3 and s["endless"]:
            # next/cashout 进入无尽层的同一次状态转换，只记一次三章通关奖励
            gain = PTS_CLEAR_CH3
            s["earned"] = s.get("earned", 0) + gain
        out = {"state": public_state(s)}
        if gain:
            out["gain"] = gain
        if res.get("pack") is not None:
            # buy_pack：包内容展开下发（PC：条目 = {cid}/{card}，选 1~2 张走
            # open_pack；旧口径单条消耗品展开已由 picked 列表承接）
            out["pack"] = [p for p in (_pack_item_pub(s, it)
                                       for it in res["pack"]) if p]
            out["packChoose"] = max(1, int((rogue_core._pack_def_of(
                s, str(s.get("pendingPackKind") or "")).get("choose")) or 1))
        if s["phase"] == "shop":                  # 离店动作后 phase=blind，不带 shop
            out["shop"] = _shop_obj(s)
        save_state(data)
    h._json(out)
    return


def rogue_state(h):
    """断线恢复（B.3.5）：进视图一次性 GET，按 phase 分支整卡重建；rogue 无轮询。"""
    qs = parse_qs(urlparse(h.path).query)
    token = qs.get("token", [""])[0]
    with LOCK:
        data = load_state()
        sessions = _sessions(data)
        _sweep(sessions)
        s = sessions.get(token)
        if s is None:
            h._json({"error": "这一局不存在，或已经过期"}, 404)
            return
        s["activity"] = time.time()
        save_state(data)
        out = {"state": public_state(s)}
        if s["phase"] == "shop":
            out["shop"] = _shop_obj(s)
    h._json(out)
    return


def rogue_dex(h, payload=None):
    """收藏图鉴（P6-3）：验签 pass/sig（query 优先，body 兜底——两种动词传法
    都接，见模块头「动词注」）→ {dex, all, me}。

      dex  该 pid 买过的 joker id 列表（data["rogue"]["dex"][pid]）
      all  全量 51 张 {id,sticker,name,desc}——无 dex 也下发，前端自己按 dex
           点亮（未解锁=灰?），进度 N/51 前端算
      me   {bestDepth: st.rogue_best_depth||0} 局外战绩（终局 st_max 写入）

    匿名 403（图鉴按 pid 记账，匿名没有身份；进站口令门禁照旧由 app.py 在前）。
    只读不落盘：不碰 pass_record（它有建档副作用），直接读 passes[pid].st。"""
    qs = parse_qs(urlparse(h.path).query)
    creds = {"pass": qs.get("pass", [""])[0], "sig": qs.get("sig", [""])[0]}
    if not creds["pass"] or not creds["sig"]:
        p = payload if isinstance(payload, dict) else {}
        creds = {"pass": str(p.get("pass", "")), "sig": str(p.get("sig", ""))}
    pid = pass_id(creds)
    if not pid:
        h._json({"error": "收藏图鉴要通行证身份，先注册或登录再看"}, 403)
        return
    with LOCK:
        data = load_state()
        dex = [str(x) for x in (data.get("rogue", {}).get("dex", {}).get(pid) or [])]
        rec = data.get("passes", {}).get(pid) or {}
        st = rec.get("st") or {}
        best = int(st.get("rogue_best_depth") or 0)
        owned = sorted({str(x) for x in (rec.get("owned") or [])})
        all_cards = [{"id": jd["id"], "sticker": jd.get("sticker", ""),
                      "name": jd.get("name", jd["id"]),
                      "desc": jd.get("desc", ""),
                      # P11 图鉴按档位分色/筛选：rarity 由配置权威下发，
                      # 前端不另建映射表（state/shop 的 jokers 走 eff 里同字段）。
                      "rarity": jd.get("rarity", "common")}
                     for jd in _JCFG.values()]
        # 2026-11-17 图鉴补全：小丑之外的效果百科（消耗品/强化/版本/蜡封/信物/标签）。
        # 这些没有跨局收藏记账，全部公开；前端按 tab 展示 desc，服务端不另做接口。
        ed = _ECFG or {}
        catalog = {
            "consumables": [{"id": d.get("id"), "name": d.get("name", ""),
                             "desc": d.get("desc", ""), "kind": d.get("kind", ""),
                             "icon": d.get("icon", "")}
                            for d in _CCFG.values()],
            "enhancements": [{"id": d.get("id"), "name": d.get("name", ""),
                              "desc": d.get("desc", ""), "icon": d.get("icon", "")}
                             for d in (ed.get("enhancements") or [])],
            "editions": [{"id": d.get("id"), "name": d.get("name", ""),
                          "desc": d.get("desc", ""), "icon": d.get("icon", "")}
                         for d in (ed.get("editions") or [])],
            "seals": [{"id": d.get("id"), "name": d.get("name", ""),
                       "desc": d.get("desc", ""), "icon": d.get("icon", "")}
                      for d in (ed.get("seals") or [])],
            "vouchers": [{"id": d.get("id"), "name": d.get("name", ""),
                          "desc": d.get("desc", ""), "cost": d.get("cost", 0),
                          "tier": d.get("tier", 1), "icon": "◈"}
                         for d in _VCFG.values()],
            "tags": [{"id": d.get("id"), "name": d.get("name", ""),
                      "desc": d.get("desc", ""), "icon": d.get("icon", "")}
                     for d in _TCFG.values()],
        }
        # P7-6：入口页门槛提示走本回包（owned/need/gate/poolN），不新增轻量接口
        me = {"bestDepth": best,
              "bestHand": int(st.get("rogue_max_hand") or 0),
              "bestHandHl": enrich_hand_highlight(st.get("rogue_max_hand_hl"))
                             or None,
              "owned": len(owned),
              "need": ROGUE_MIN_OWNED, "gate": _gate_enabled(),
              "poolN": len(_joker_pool_for(owned))}
        h._json({"dex": dex, "all": all_cards, "catalog": catalog, "me": me})
    return


_routes = {"new": rogue_new, "play": rogue_play, "discard": rogue_discard,
           "skip": rogue_skip, "reorder": rogue_reorder, "shop": rogue_shop, "dex": rogue_dex,
           "reroll_boss": rogue_reroll_boss,
           "decks": rogue_decks, "stakes": rogue_stakes, "packs": rogue_packs,
           "challenges": rogue_challenges, "cc": rogue_cc,
           "items": rogue_items, "items/buy": rogue_items_buy,
           "use": rogue_use, "open_pack": rogue_open_pack, "concede": rogue_concede,
           "rewards": rogue_rewards, "bossphase": rogue_bossphase}

register("rogue", routes=_routes, state_fn=rogue_state)
# 不是 room_game（单人局，无房号/大厅概念，gomokuai 同款不进 ROOM_GAMES）
