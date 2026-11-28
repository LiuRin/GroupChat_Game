# ROGUE-SCHEMA · 肉鸽牌局数据与词表契约

> 本文件 = 原 docs/ROGUE-PLAN.md §5（冻结契约与 schema）独立抽出（2026-11-28 docs 瘦身批）。
> 规划/施工记录部分已随开源瘦身下架；机制实现细节以 `gq/games/rogue_core.py` 各「词表」段为准。

## 5. 冻结的 API 契约与数据 schema

**牌**：`{r: 2..14, s: 0..3}`（r=14 是 A；s：0♠摸鱼 1♥电动 2♣复读 3♦下班——花色只影响触发条件，v1 无同花加成差异）。

**路由**（注册表分发，app.py 仅 REG_ONLY_POSTS 加一行）：

```
POST /api/rogue/new {deck?}         → {token, state}           开新局（deck 缺省 normal）
POST /api/rogue/decks               → {decks:[...]}            开局页牌组列表（公开只读）
POST /api/rogue/play  {token,cards} → {score, handType, breakdown, state, blindCleared?, over?}
POST /api/rogue/discard{token,cards}→ {state}
POST /api/rogue/shop  {token,action,arg} → {state, shop?}      action: buy|upgrade|reroll|cashout
POST /api/rogue/skip  {token}       → {state, gained, skipped} 跳过小/大盲换标签
POST /api/rogue/use   {token,uid,cards?} → {state, shop?, used, detail} 消耗品
POST /api/rogue/use   {token,uid,sell:true} → {state, shop?, sold, detail} 卖出消耗品
POST /api/rogue/open_pack {token,arg|skip} → {state, shop?}    补充包 3 选 1 / 跳过
POST /api/rogue/reorder {token,from,to} → {state}              小丑槽排序
POST /api/rogue/concede {token}     → {state, over:true, gain} 认输（仅盲注；按当前深度终局结算）
GET  /api/rogue/state?token         → {state, shop?}           断线恢复；不轮询
POST /api/rogue/dex                 → {dex, all, me}           收藏图鉴（pass/sig）
```

`cards` 可以是手牌下标 int（推荐，重复牌/隐生副本不会错位）或 `{r,s}` 牌面对象；1–5 张，出牌顺序 = 数组顺序。

`breakdown`：`[{kind:"hand"|"card"|"joker"|"held", ref, chips?, mult?, xmult?, after:{chips,mult,bp,score}}]` 逐事件快照，供前端动画。P8 起 `after.bp` 为分数级乘区基点（初始 10000），`after.score = chips×mult×bp//10000` 当前值；`after.mult` 只含整数倍率（×2/×3），×1.5/×1.25 类在 bp 里累积。

**jokers.json schema**（词表封死，超纲换卡）：

```json
{"id":"rg_jolly","sticker":"09","cost":3,"name":"…梗名…","desc":"…",
 "trigger":"hand_contains","cond":"pair","ops":[["mult",8]],"note":"…映射理由…"}
```

- `trigger` 词表：`static`（可带 cond：`cards_le:3`、`discards_zero`）/ `hand_contains`（cond: pair|two_pair|trips|straight|flush|full_house|quads|straight_flush）/ `card_scored`（cond: rank:N | `rank_any:10,4` | face | `face_first` | even | odd | suit:k）/ `held_card`（同 card_scored）/ `round_end`（可带 cond：`no_discards_used`、`discarded_face_ge:3`；可带 `per`，如 `per:"discards"` = money 按单位计）/ `scaler`（key: hands_left | discards_left | money | joker_count | hand_type_plays | deck_left；可带 `div` = 每 div 个单位计一次）
- `ops` 词表：`["chips",n]` / `["mult",n]` / `["xmult",n]` / `["money",n]`（仅 round_end）
- **扩展机制位**（可选字段，51 张全量覆盖所需；2026-11-14 随主 agent 落数据定稿）：
  - `growth`：**数组**，每项 `{on: "hand_played"|"discard"|"round_end"|"hand_contains", cond?, op:["chips"|"mult",n], reset_on?: "face"}`，n 可为负（衰减）——Runner / Square Joker（cond `cards_eq:4`）/ Ride the Bus（`reset_on:"face"`）/ Green Joker / Popcorn / Ice Cream；Supernova 走 scaler `hand_type_plays`
  - `mod: {hand_size?: 1, discards?: 1}`（Juggler / Drunkard）
  - `chance: {denom, money, on: "card_scored"|"held", cond?}`（Business Card / Reserved Parking）
  - `target: {kind: "hand_type"|"rank", money, per?: "discarded"}`（To Do List / Mail-In Rebate，目标每关由 seed 换）
  - `random: {op: "mult", lo: 0, hi: 23}`（Misprint，每手由 seed 派生）
  - `score_all: true`（Splash：出牌不满 5 张也计全部牌面筹码）
  - `free_rerolls: 1`（Chaos the Clown）
  - `destroy: {denom: 6|1000, when: "round_end"}`（Gros Michel / Cavendish）
  - `retrigger: {on: "first_scored", times: 2}`（Hanging Chad）
  - `held_lowest_mult: 2`（Raised Fist：手中最小点数 ×2 计入倍率）；Shoot the Moon 用 held_card cond rank:12
- **P9 扩展（2026-11-15 卡池3 新卡 9 张，数值仍照 wiki 原表）**：`cond` 增 `boss_blind`（static 门：当前是 Boss 关 → Matador +8 倍率）与 `four_suits`（打出的牌覆盖 ♠♥♣♦ 四色，wild 算任意、stone 不计 → Flower Pot ×3）；`scaler.key` 增 `cards_removed`（本局已永久销毁牌数 → Erosion 每张 +4 倍率）；`xgrowth.on` 增 `lucky_triggers`（会话累计 Lucky 成功触发次数，+倍率/+$ 各算一次 → Lucky Cat ×0.25）；`round_end` 的 `per` 增 `nines`（关底按手牌+牌堆+弃牌堆现存 9 计数 → Cloud 9 每张 $1）；小丑 flag 增 `smeared`（♥♦/♠♣ 同花合并）与 `shortcut`（顺子可跳点；5 张仍需 5 张，配 Four Fingers 时 4 张跳点顺也成立）；`mod` 支持负值（Stuntman hand_size:-2 / Merry Andy discards:+3,hand_size:-1）。**Smeared 本批只改同花判定**，花色类小丑/词条触发不变（与 wiki 全量语义的偏离，按任务批口径）。
- **P10a 扩展（2026-11-15 补卡 8 张，数值仍照 wiki 原表）**：`cond` 增 `enh:<id>`（牌面增强 id 匹配 → Golden Ticket 金增强计分每张 +$4）；`scaler.key` 增 `packs_skipped`（本局跳过补充包次数 → Red Card 每次 +3 倍率）与 `tarots_used`（本局使用塔罗次数 → Fortune Teller 每张 +1 倍率）；`chance` 增 `make:"tarot"`（命中生成随机塔罗，槽满不生成 → 8 Ball 1/4）；新增 `held_cond`（hand_contains 触发时手中剩余牌须满足，→ Superposition 留 A + 顺子）、`make:"tarot"`（hand_contains 命中生成塔罗）、`pack_chance:{denom,make:"tarot"}`（开补充包掷骰 → Hallucination 1/2）、`blind_start:{tarot?,jokers?,rarity?}`（选盲注时造卡 → Cartomancer 造 1 塔罗 / Riff-Raff 造 2 张 Common 小丑）与 `rarity`（造卡选池；现有 84 张已全量标注）。**跳过补充包 = 已购 3 选 1 界面的「跳过这包」**：`open_pack(idx=None)` 清 pending、`packsSkipped+1`，槽满也可跳；仍算开包（Hallucination 照掷）。
- **P10b 扩展（2026-11-15 补卡 8 张，数值仍照 wiki 原表）**：`cond` 增 `held_suits:0,2`（static 门：手中剩余牌全为指定花色之一；wild 算任意、stone 无花色不计 → Blackboard ×3）；`contains` 的 `suit:<k>` 支持 hand_contains「打出的牌含该花色」（wild 算任意 → Seeing Double ×2）；`retrigger.on` 增 `card_match` + `cond`（每张计分匹配牌额外触发 times 次、槽序/Chad 同序、chance 不重掷 → Hack rank_any:2,3,4,5）；小丑 flag 增 `pareidolia`（全局开关：所有非石头牌视为人头——face cond/face_first/Scary·Smiley/Ride the Bus 清零/The Plant 削弱全部按「所有人头」）与 `double_odds`（全局开关：所有概率翻倍——chance/pack_chance/lucky/玻璃/命运之轮/自毁/商店版本，统一走 `_odds` 入口，1/5→2/5）；新增 `hand_upgrade_chance:{denom}`（算分后 1/denom 概率把打出的牌型升 1 级，步长取该型星球 param → Space Joker）；`mod` 增 `hands`（→ Troubadour hand_size:+2/hands:-1）；`xgrowth.on` 增 `planets_used`（本局用掉的星球张数 → Constellation ×0.1/张）。**stone 不纳入 Pareidolia 人头**（沿用既有 stone pin：无点数无花色）；**Needle + Troubadour 出牌手数夹到 ≥1**。
- **J2 扩展（2026-11-17 落 66 张，数值照 wiki）**：词表全量见 J2 段，摘要：新增乘区 `xmult/xmult_if/xmult_empty/xmult_per_rarity/xmult_target/xmult_cycle/xmult_decay/per_blind_xmult/sell_sum_mult`；成长 `growth.on` 增 `card_scored`/`neighbor_sell`，`xgrowth.on` 增 10 个计数（可带 `div`）；触发 `retrigger.on` 增 `final_hand`/`all_scored` + `expire_hands`，`play_once`/`card_growth`/`convert_played`/`strip_enh`/`chance.xmult`/`make:"spectral"`；盲注/关底/弃牌/卖出 `blind_start` 扩 `mod/discards_zero/add_card/destroy_right/destroy_random`、`discard_hook`、`death_save`、`round_end_make`、`round_end_money`、`boss_kill_money`、`jokers_sell_value`、`mod_decay`、`on_sell`、`shop_exit_negative`、`boss_mute`；经济/全局 `debt_limit/free_planets/allow_dupes/copy/extra_interest/obelisk`。旧 84 行不写新字段 = 零行为变化。
- 算分顺序（冻结；**红队 2026-11-14 定稿**，retrigger 归入出牌段）：牌型基础 → **出牌牌面左→右：每张先加面值筹码，再按小丑槽左→右触发满足条件的 card_scored 小丑；首张计分牌结算完立即按 retrigger 次数同序复跑（含其 card_scored 小丑）** → 小丑槽左→右（含各自 growth 现值）→ 手牌持有类（held_card / held_lowest_mult，每手结算）→ round_end（钱与计数）。**全整数**；概率类全部用局内 seed 派生，不读系统随机。
- **语义 pin（红队 2026-11-14，实现不得另解）**：
  - `even` = {2,4,6,8,10}；`odd` = {3,5,7,9,14}（A 算奇数，与 Scholar rank:14 并存）
  - growth 现值 **clamp ≥0**，归零后卡仍占槽位（Ice Cream / Popcorn / Green Joker 不产生负加成）
  - `reset_on` 枚举统一 `face_scored`，对应 cond `no_face_scored`，按「**计分**」判定（不是打出）
  - `joker_count` **含自身**（Abstract：5 槽 = +15）
  - `held_lowest_mult` 指牌面点数 r（2..14，A=14→+28），同点取最左
  - `discarded_face_ge:3` = **单次弃牌动作内** ≥3 张人头（不是全关累计）
  - `chance.on:"held"` = **关底结算时对手牌判定一次**（Reserved Parking ≈$1–2/关，不得复用 held_card 的每手路径）
  - 免费重掷（Chaos）**不推高** rerollCost；Misprint 随机 0..23 **闭区间**均匀
  - growth 计数器是**小丑实例私有**：会话内小丑槽存 `[{uid,id,g:[各growth项现值]}...]`，同 id 两张计数独立（附录 B.1 的 `[id...]` 仅为 UI 展开层）；`popcorn` 衰减从**买入关**起算
  - 停损预案（P1-4 用）：若 sim 显示 Ante2/3 通过率 >95% 且单手伤害中位 > blindReq×3，先砍 rg_hanging_chad `times:2→1`（乘区 ×24→×12），不动 Cavendish/Photograph，晨报登记
