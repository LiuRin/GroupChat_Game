# ROGUE-PLAN · 「肉鸽牌局」立项与过夜施工清单

> 2026-11-13 立项（游戏冻结已解除，见 `docs/ISSUES.md` 第六节同日条目）。
> **施工全程在 `rogue-dev` 分支**；main 只进本文档与 ISSUES 登记。不合并不部署，等用户验收。
> 本文是唯一施工依据：规格在此冻结。**改规格 = 先改本文 + 复跑 `tools/deck_sim.py`**，子 agent 不得临场重开设计讨论。
> 定位：一夜无人监督跑完 P0–P5，产出**可玩、可测、数值自洽的垂直切片**。打磨项标 ⏳（时间富余才做）。

---

## 0. 已冻结的设计决定（全体 agent 必读，不得重开）

| 决定 | 内容 | 依据 |
|---|---|---|
| 玩法骨架 | 扑克牌型 roguelike（Balatro 式）：抽 8 出 4 弃 3、每关 4 手出牌、5 个小丑槽、伤害 =（牌型筹码+牌面筹码+加成）×（牌型倍率+加成）×乘倍率 | 对话拍板 2026-11-13 |
| 牌型表 | 高牌 5×1 / 对子 10×2 / 两对 20×2 / 三条 30×3 / 顺子 30×4 / 同花 35×4 / 葫芦 40×4 / 四条 60×7 / 同花顺 100×8；牌面筹码 2–10 面值、JQK=10、A=11 | balatrowiki.org 真实值 |
| 关卡曲线 | 9 关三章 = Ante1–3 真实值：`300/450/600、800/1200/1600、2000/3000/4000`；通关后无尽层每章基数 ×2.5 | 同上 |
| 经济 | 起始 $4；过关奖励 $3/$4/$5 + 剩余出牌每手 $1；利息每 $5 得 $1、单关上限 $5；重掷 $5 起每次 +$1 换店重置；小丑定价 Common $2–6 | 同上（弃牌基础不返钱） |
| 星球卡替身 | **不做塔罗/星球牌面**；商店放一个「升级牌型」按钮：花钱给某牌型 +10 筹码 +1 倍率（价格 $6，每级 +$2）。成长轴全靠它 + 小丑 | 本会话拍板（功能牌后置） |
| 防伪架构 | **服务端逐手权威判定**：牌堆 seed 在服务端、出牌/弃牌/买牌全部服务端结算，前端纯渲染。**不做前端模拟 + 提交重放**（回合制算分是微秒级，无延迟压力） | 本会话架构拍板 |
| 内容 | v1 = **52 张小丑**（附录 A 61 张 Common 排除 9 张依赖未实现机制的 ✂ 卡 + Fortune Teller），**数值逐字照抄**、不得自创；75 张群友表情包按梗映射（P0-1 产出）。**75 张全覆盖路线**：SSR（约 12–15 张）= v2 从 wiki 拉 Uncommon/Rare 真实数值补齐 + 信物位 | 用户拍板（2026-11-13 追问后由 20 扩为 52） |
| 命名 | 注册名 `rogue` 已定；**游戏中文名与四花色阵营名 = P0-1 agent 出 3 套候选，用户明早挑**。施工期间用占位「肉鸽牌局」+ 摸鱼♠/加班♥/整活♣/潜水♦，换名 = 数据与文档全局替换一次 | 用户拍板 2026-11-13 |
| 范围红线 | 不动股票、不动现有游戏的行为、不合 main、不部署服务器；`js/boot.js` 只许加 import 行 + showView 分支；`js/store.js` 尽量不碰 | 用户拍板 + ARCHITECTURE 守则 |
| 积分口径 | **已拍（2026-11-13 用户选默认档）**：每过一关 +5（走 `grant_solo` 共享日预算与曲线）、通关三章一次性 +25、无尽层每层 +10；`st_max rogue_best_depth` 记最深层数；`board=rogue` 榜单按最深层数。数值进代码常量 | 用户拍板 |

## 1. 编排模型（本会话 = 主 agent）

- 主 agent 负责派发、验收、跑质量门、按阶段 commit。**子 agent 并发上限 2**，按流水线分批（见 §3 依赖图）。
- 子 agent 类型：`general-purpose`（开发/调研）、`Explore`（只读审查）。
- **每个子任务提示词必须自包含**：分支名、涉及文件、验收命令、本文相关章节原文、范围红线。不依赖子 agent 自己去读会话上下文。
- 子 agent 产出一律由主 agent 亲自验收（跑命令 + 抽读 diff）后才算完成；验收不过就地返工一次，再不过主 agent 接手自己做。
- 任何 agent 卡死 >20 分钟：主 agent 换个提示词重派一次，仍不行就自己接手。

## 2. 质量门（每阶段收尾主 agent 亲自跑，全绿才进下一阶段）

| 门 | 命令 | 说明 |
|---|---|---|
| G1 | `python -m py_compile` 全部新/改 py | 语法 |
| G2 | `python validate.py` | 架构卫生（游戏层 import 白名单） |
| G3 | `python tests/rogue_tests.py` | 引擎黄金向量 + 会话路由测试，全绿 |
| G4 | `python tools/deck_sim.py --quick` | 模拟指标达标（P1 起适用） |
| G5 | `python regress.py --check` | 新增路由会使基线漂移：分支上 `--save --force` 重存并在晨报记录 |
| G6 | 浏览器冒烟（隔离实例 8899，视口 390×844） | 手机竖屏可玩一整关 |

测试纪律：一切测试跑 `GQ_PLAYLOG` 临时库（历史上两次生产 plays.db 被测试数据污染的教训，见 ISSUES §八）。

## 3. 阶段清单

依赖图：`P0 → [P1 引擎] ∥ [P3 前端脚手架（对冻结 API 契约开发，用 mock 数据）] → P2 服务端 → 联调 → P4 → P5`

### P0 设计收敛（≈1h，2 agent 并行）

- [ ] **P0-1 小丑映射表**：附录 A 61 张里**全量落地 52 张**（排除 9 张 ✂：8 Ball、Superposition、Hallucination、Red Card、Credit Card、Egg、Swashbuckler、Golden Ticket、Riff-Raff，外加 Fortune Teller）。每张绑定一个表情包编号（`data/stickers.json`，75 张），梗名与描述用群内语境，尽量把非 SSR 表情包用满。**数值与触发条件逐字照抄附录 A，只换名字和牌面**。
      产出：`data/rogue_jokers.json`（schema 见 §5 扩展词表）+ 映射理由写进文件 `note` 字段。验收：逐条与附录 A 对得上 + 效果能被 §5 词表表达，表达不了就在报告里列出来给替换建议，**不许硬造机制**。
- [ ] **P0-2 红队审查**（Explore，只读）：拿 P0-1 产物找——无限叠乘 combo、触发顺序歧义、经济失控（钱小丑 + 利息）、依赖未实现机制。裁决规则 = **砍数值或换卡，不加新机制**。修改后回写 jokers.json。
- [ ] **P0-3 UI/交互规格**：竖屏三区（上：关卡血条与分数；中：小丑槽与已出牌；下：手牌 + 出牌/弃牌大按钮）、点选/再点取消、无 hover 依赖、动效清单（伤害飘字、倍率滚动、震屏、顿帧、商店入场）。回填本文 **附录 B**。

### P1 引擎与数值（≈2.5h；core 先行，sim 随后；同时 P3 脚手架并行开工）

- [ ] **P1-1 `gq/games/rogue_core.py`**：纯函数模块，**零 I/O 零路由**（白名单只许标准库）。内容：seed 洗牌（服务端 SECRET 参与派生，玩家不可预测）、发牌、牌型判定、算分（**全整数**）、小丑触发（固定顺序见 §5）、商店生成（2 小丑 + 重掷价，seed 派生）、无尽层基数推进。
- [ ] **P1-2 `tests/rogue_tests.py`**：黄金向量——**52 张小丑每张至少 1 条** + 触发顺序专项 ≥10 条 + 牌型判定全表 + 洗牌确定性（同 seed 同序）+ jokers.json 词表合法性校验。开头 `sys.path.insert(0, 项目根)`，跑临时 `GQ_PLAYLOG`。
- [ ] **P1-3 `tools/deck_sim.py`**：离线 Monte Carlo（复用 rogue_core），贪心策略玩家（出当前最高分手、弃牌拉向高分手、钱够才重掷、买强度提升最大的件）。`--quick`（1000 局）/ `--full`（10000 局）。输出：三章通过率、小丑选取率、单关伤害分布、平均时长、破产率。
- [ ] **P1-4 数值标定**：调血量乘数（唯一精调旋钮）使三章通过率 ≈ 85%/55%/30%，选取率最高/均值 <2。结果回填 **附录 C**。**6h 时仍未收敛 → 触发 §6 降级**。

### P2 服务端（≈1.5h）

- [ ] **P2-1 `gq/games/rogue.py`**：会话存 `data["rogue"]["sessions"]`（TTL 3h、MAX_SESSIONS 上限最久淘汰，照 `gomokuai` 惯例；**不塞大日志进 state.json**，state 只存紧凑局面）。路由按 §5 API 契约实现，模块底部 `register("rogue", routes=…, state_fn=…)`（单人游戏，不进 ROOM_GAMES）。
- [ ] **P2-2 结算接入**：`grant_solo`（`rogue` 渠道）、`st_max rogue_best_depth`、`check_ach`、`add_report`、`log_play`；门禁：匿名只读看榜、开局/操作需注册（对齐 `REG_ONLY_POSTS` 口径，在 app.py 加一行）。
- [ ] **P2-3 榜单**：`app.py` leaderboard 链加 `board=rogue` 分支（最深层数）；`/api/rooms` caps 表**不加**（非房间游戏）。
- [ ] **P2-4 `regress.py`**：`COPY_FILES` 补 `data/rogue_jokers.json`；分支上重存基线。

### P3 前端（≈3h，最大不确定性；保可玩再保好看）

- [ ] **P3-1 `js/rogue.js`** + `index.html` 加 `<section id="view-rogue">`：手牌点选/出牌/弃牌、小丑槽、商店（买/升级/重掷）、战况数字。对 §5 API 契约开发，P0 期间用内嵌 mock 数据先行。
- [ ] **P3-2 卡面**：小丑 = `stickers/NN.webp` + 名字 + 效果一句话；扑克牌 = 纯 CSS 卡片（花色用文字/符号，**不用 canvas**）。
- [ ] **P3-3 `js/boot.js` 接线**：只加一行 import + showView 一个分支；**首页入口卡今晚就上（已拍板）**——按 INDEX「首页配色 v3」注释块的推导光谱规程补 nth-child 梯子（加卡必读，卡色是推导的不是手挑的）。
- [ ] **P3-4 动效** ⏳：伤害飘字、分数滚动（rAF 计数器）、暴击顿帧、震屏、死亡/通关过场。全部 CSS transform + JS 计数，不引库。服务端 `play` 回包带 `breakdown`（逐张加成明细）供动画驱动。
- [ ] **P3-5 手机**：390 宽竖屏实测；局内**不轮询** `/api/state`（回合制，每次操作回包即最新状态）；音效 ⏳ 复用 `core.js` AudioContext 振荡器（出牌/暴击/爆杀三档）。

### P4 测试与验收（≈1.5h）

- [ ] **P4-1 HTTP E2E**（隔离实例 + 临时日志库）：注册 → 开局 → 打两手 → 弃牌 → 进商店买小丑 → 升级牌型 → 打完一关 → 通关三章 → 结算积分入账逐分核对 → 匿名开局 403。
- [ ] **P4-2 浏览器实测**（G6）：手机视口真渲染一整关；信任级点击被拦截时用合成事件/`el.click()`（麻将批教训）。
- [ ] **P4-3 质量门 G1–G6 全绿**；`validate.py` 架构卫生确认 rogue 层 import 合法。
- [ ] **P4-4 成就** ⚖：3 枚（首胜 / 无尽 5 层 / 单手伤害 ≥5000），id 前缀 `rg_`。
- [ ] **P4-5 段位** ⏳：`tier_fn` 可延后，不留半成品（要么做完要么不注册）。

### P5 交付（≈0.5h）

- [ ] **P5-1 分阶段 commit**（P1/P2/P3/P4 各至少一个，信息 `rogue: …` 前缀），推 `rogue-dev` 到 origin。
- [ ] **P5-2 晨报**：按 §7 模板回填 `docs/ISSUES.md` 本批次条目下（完成项/降级项/模拟器指标/复现命令/遗留清单）。
- [ ] **P5-3 不合并 main、不部署**。等用户验收后再议。

## 4. 并发与排程（一夜 ≈10h 的依据）

| 时段 | 在跑 |
|---|---|
| H0–H1 | P0 两 agent（映射 + UI 规格）→ 红队审查 |
| H1–H4 | P1 core+tests（agent A，词表含扩展机制）∥ P3 脚手架（agent B，对冻结 API 用 mock） |
| H4–H5.5 | P1 sim + 标定（agent A）∥ P2 服务端（agent B） |
| H5.5–H8 | P3 完成 + 联调（前端接真接口） |
| H8–H9.5 | P4 全量验收 |
| H9.5–H10 | P5 commit + 晨报 |

## 5. 冻结的 API 契约与数据 schema

**牌**：`{r: 2..14, s: 0..3}`（r=14 是 A；s：0♠摸鱼 1♥加班 2♣整活 3♦潜水——花色只影响触发条件，v1 无同花加成差异）。

**路由**（注册表分发，app.py 仅 REG_ONLY_POSTS 加一行）：

```
POST /api/rogue/new                 → {token, state}           开新局（含 seed）
POST /api/rogue/play  {token,cards} → {score, handType, breakdown, state, blindCleared?, over?}
POST /api/rogue/discard{token,cards}→ {state}
POST /api/rogue/shop  {token,action,arg} → {state, shop?}      action: buy|upgrade|reroll|cashout
GET  /api/rogue/state?token         → {state, shop?}           断线恢复；不轮询
```

`breakdown`：`[{kind:"hand"|"card"|"joker"|"held", ref, chips?, mult?, xmult?, after:{chips,mult}}]` 逐事件快照，供前端动画。

**jokers.json schema**（词表封死，超纲换卡）：

```json
{"id":"rg_jolly","sticker":"09","cost":3,"name":"…梗名…","desc":"…",
 "trigger":"hand_contains","cond":"pair","ops":[["mult",8]],"note":"…映射理由…"}
```

- `trigger` 词表：`static` / `hand_contains`（cond: pair|two_pair|trips|straight|flush|full_house|quads|straight_flush）/ `card_scored`（cond: rank:N | face | even | odd | suit:k）/ `held_card`（同 card_scored）/ `round_end` / `scaler`（key: hands_left | discards_left | money | joker_count | deck_left；可带 cond 如 `discards_zero`）
- `ops` 词表：`["chips",n]` / `["mult",n]` / `["xmult",n]` / `["money",n]`（仅 round_end）
- **扩展机制位**（可选字段，52 张全量覆盖所需）：
  - `growth: {on: "hand_played"|"hand_contains"|"round_end", cond?, op:["chips"|"mult",n], decay?: n}` —— 小丑自带计数器（Runner / Square Joker / Ride the Bus / Green Joker / Supernova / Popcorn / Ice Cream）
  - `mod: {hand_size?: 1, discards?: 1}`（Juggler / Drunkard）
  - `chance: {denom: 2, money: 2, on: "card_scored"|"held", cond?}`（Business Card / Reserved Parking）
  - `target: {kind: "hand_type"|"rank", money: 4}`（To Do List / Mail-In Rebate，目标每关由 seed 换）
  - `random: {op: "mult", lo: 0, hi: 23}`（Misprint，每手由 seed 派生）
  - `score_all: true`（Splash：出牌不满 5 张也计全部牌面筹码）
  - `free_rerolls: 1`（Chaos the Clown）
  - `destroy: {denom: 6, when: "round_end"}`（Gros Michel / Cavendish：1/denom 概率自毁）
  - `retrigger: {on: "first_scored"|"face_scored", times: 2}`（Hanging Chad）
  - held 特例：`held_lowest_mult: 2`（Raised Fist：手中最小点数 ×2 计入倍率）；Shoot the Moon 用 held_card cond rank:12
- 算分顺序（冻结）：牌型基础 → 出牌牌面左→右（+chips 与 card_scored 触发）→ 小丑槽左→右（含各自 growth 现值）→ 手牌持有类（held_card / held_lowest_mult / retrigger）→ round_end（钱与计数）。**全整数**；概率类全部用局内 seed 派生，不读系统随机。

## 6. 停损与降级（预授权，无需再问）

1. **H6 时 P1 未收敛**（黄金向量不过或 sim 指标调不齐）→ **小丑池 JSON 裁剪回 24 张（引擎与词表不动，只删数据）**、9 关砍到 6 关复跑；仍不行 → **去死门改纯分数追逐**（血量曲线改成无尽爬升，榜单按总分）——这是对话里已拍板的兜底，照做不犹豫。
2. **P3 超 4h** → 砍掉全部动效（P3-4）与音效，保可玩与手机适配。
3. **P4 发现阻塞性 bug 且 2 次修复失败** → 该功能项降级为「已知问题」写进晨报，不带病交付。
4. 任何时刻与红线冲突（改了别的游戏/动了股票/要合 main）→ 停手写进晨报。

## 7. 晨报模板（回填 ISSUES.md 本条目下）

```
### 肉鸽牌局过夜施工报告（<日期>）
- 完成：P0–P5 勾选状态（逐条）
- 降级/未做：哪些 ⏳ 被裁、哪些触发 §6
- 模拟器指标：三章通过率 x%/y%/z%（目标 85/55/30）、选取率极值、时长中位
- 验收：G1–G6 结果、E2E 覆盖点
- 复现：git checkout rogue-dev → python app.py（测试实例）→ 入口在哪
- 遗留与建议
```

---

## 附录 A · Balatro Common 小丑全 61 张（balatrowiki.org，2026-11-13 拉取；施工前抽查复核）

> ✂ = v1 不选（依赖塔罗/补充包/卖价/负债/造卡/金币牌等未实现机制）。

| 卡 | 价格 | 效果 |
|---|---|---|
| Joker | $2 | +4 倍率 |
| Greedy Joker | $5 | 打出的 ♦ 每张 +3 倍率 |
| Lusty Joker | $5 | ♥ 每张 +3 倍率 |
| Wrathful Joker | $5 | ♠ 每张 +3 倍率 |
| Gluttonous Joker | $5 | ♣ 每张 +3 倍率 |
| Jolly Joker | $3 | 手牌含对子 +8 倍率 |
| Zany Joker | $4 | 含三条 +12 倍率 |
| Mad Joker | $4 | 含两对 +10 倍率 |
| Crazy Joker | $4 | 含顺子 +12 倍率 |
| Droll Joker | $4 | 含同花 +10 倍率 |
| Sly Joker | $3 | 含对子 +50 筹码 |
| Wily Joker | $4 | 含三条 +100 筹码 |
| Clever Joker | $4 | 含两对 +80 筹码 |
| Devious Joker | $4 | 含顺子 +100 筹码 |
| Crafty Joker | $4 | 含同花 +80 筹码 |
| Half Joker | $5 | 出牌 ≤3 张时 +20 倍率 |
| Credit Card ✂ | $1 | 可以欠债到 -$20 |
| Banner | $5 | 每剩 1 次弃牌 +30 筹码 |
| Mystic Summit | $5 | 弃牌用完时 +15 倍率 |
| 8 Ball ✂ | $5 | 打出的 8 有 1/4 生成塔罗牌 |
| Misprint | $4 | +0~23 倍率（随机） |
| Raised Fist | $5 | 手中点数最小的牌，双倍点数计入倍率 |
| Chaos the Clown | $4 | 每店 1 次免费重掷 |
| Scary Face | $4 | 人头牌每张 +30 筹码 |
| Abstract Joker | $4 | 每有 1 张小丑 +3 倍率 |
| Delayed Gratification | $4 | 本关没用过弃牌 → 结算每弃 +$2 |
| Gros Michel | $5 | +15 倍率；每关结束 1/6 自毁 |
| Even Steven | $4 | 偶数牌（10/8/6/4/2）每张 +4 倍率 |
| Odd Todd | $4 | 奇数牌（A/9/7/5/3）每张 +31 筹码 |
| Scholar | $4 | A 每张 +20 筹码 +4 倍率 |
| Business Card | $4 | 人头牌 1/2 概率 +$2 |
| Supernova | $5 | 本局该牌型每打过一次 +1 倍率 |
| Ride the Bus | $6 | 连续不出人头牌每手 +1 倍率（出头牌清零） |
| Egg ✂ | $4 | 每关结束卖价 +$3 |
| Runner | $5 | 含顺子的手打完后 +15 筹码（永久成长） |
| Ice Cream | $5 | +100 筹码；每打一手 -5 |
| Splash | $3 | 所有出牌都计分（不满 5 张也算全部牌面筹码） |
| Blue Joker | $5 | 牌堆每剩 2 张 +2 筹码 |
| Faceless Joker | $4 | 一次弃 3+ 张人头牌 → $5 |
| Green Joker | $4 | 每打一手 +1 倍率；每弃一次 -1 |
| Superposition ✂ | $4 | A+顺子生成塔罗牌 |
| To Do List | $4 | 打出指定牌型 → $4（每关换目标） |
| Cavendish | $4 | ×3 倍率；每关结束 1/1000 自毁 |
| Red Card ✂ | $5 | 每跳过一个补充包 +3 倍率 |
| Square Joker | $4 | 打出恰好 4 张的手 +4 筹码（永久成长） |
| Riff-Raff ✂ | $6 | 选盲注时生成 2 张 Common 小丑 |
| Photograph | $5 | 首个计分人头牌 ×2 倍率 |
| Reserved Parking | $6 | 手中每张人头牌 1/2 概率 +$1 |
| Mail-In Rebate | $4 | 弃掉指定点数的牌每张 $5（每关换点数） |
| Hallucination ✂ | $4 | 开补充包 1/2 概率给塔罗 |
| Fortune Teller | $6 | 本局每用过 1 张塔罗 +1 倍率（v1 恒 0，不选） |
| Juggler | $4 | 手牌上限 +1 |
| Drunkard | $4 | 每关弃牌次数 +1 |
| Golden Joker | $6 | 每关结束 +$4 |
| Popcorn | $5 | +20 倍率；每过一关 -4 |
| Walkie Talkie | $4 | 打出的 10 或 4 每张 +10 筹码 +4 倍率 |
| Smiley Face | $4 | 人头牌每张 +5 倍率 |
| Golden Ticket ✂ | $5 | 金牌每张计分 +$4 |
| Swashbuckler ✂ | $4 | 其他小丑卖价计入倍率 |
| Hanging Chad | $4 | 首个计分牌额外触发 2 次 |
| Shoot the Moon | $5 | 手中每张 Q +13 倍率 |

> ✂ 9 张 + Fortune Teller 不入 v1，其余 **52 张全量入池**（§5 词表已含 growth / destroy / retrigger / chance / target / random 等机制位）。SSR 档（约 12–15 张）v2 从 wiki 拉 Uncommon/Rare 真实数值补齐，达成 75 张全覆盖。

## 附录 B · UI/交互规格（P0-3 产出后回填）

（待回填）

## 附录 C · 数值标定记录（P1-4 回填）

（待回填：血量乘数、三章通过率、选取率极值、时长中位、每轮迭代记录）
